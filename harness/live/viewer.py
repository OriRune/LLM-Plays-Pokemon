"""A viewer for a finished (or crashed) trial: the same window layout, one turn at a time.

It reads ``turns.jsonl``, ``frames/`` and ``trial.json`` from a trial folder through
``harness.core.runlog``. Each turn shows the picture the model was given, its reasoning,
its actions, its note, the feedback and the facts the harness read.

``TrialView`` and ``ViewerWindow`` need no display (tests draw them on an offscreen
surface); ``run_viewer`` opens the real window.

The dialogue panel shows, for the chosen turn, the box on screen when it began (``extra.dialog_text``,
with the choices of a question left out and nothing for a menu), the boxes that went by while its
buttons were pressed (``extra.seen_text``) and the box it ended on (the next turn's
``dialog_text``); a turn in which nothing was said shows the last conversation before it, marked
with its turn. The detail view's record of text is the same, for every turn up to the chosen one.

The party row draws from ``extra["team"]`` and ``extra["opposing"]`` of each record and the icons
saved in the trial's ``icons/`` folder; a trial without them shows "not recorded". The model box
adds up the model calls the records hold (tokens, latency, first-token time, the server's timings);
the context window is not recorded in a trial, so it is shown as unknown here.

A trial resumed from a save starts at the turn after the save (``resumed_from`` in its
``trial.json`` or the run's ``run.json``); the budget shown is then the last turn it
could reach, and the memory it carried over (``start/checkpoint.state.knowledge.json``
or ``.notes.md``) is the memory shown before its first write.
"""
from __future__ import annotations

import collections
import json
import re
import time
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Any

import pygame

from harness.core.memory import Change, KnowledgeBase, Notes
from harness.core.reply import actions_text
from harness.core.runlog import TurnRecord, read_trial
from harness.core.story import StoryEntry, read_story_chain
from harness.live.render import VIEWER_HELP_LINES, LogScroll, Painter, ViewState
from harness.live.state import (
    MAX_LOG_ENTRIES, MAX_TEXT_SEEN, MAX_TURN_LINES, MemChange, ModelStats, PanelState, TextSeen, ThoughtEntry, TurnLine,
    add_text_seen, join_box, members_from_json,
)

PLAY_INTERVAL_S = 1.0
BAR_TEXTS = (
    "Left/Right turn   PgUp/PgDn x10   Space play   Tab detail view   F11 full screen   wheel scroll   F1 help",
    "Left/Right turn  Space play  Tab detail  F11 full  F1 help",
    "Left/Right turn  Tab detail  F1 help",
)
BAR_TEXT = BAR_TEXTS[0]
DETAIL_BAR_TEXTS = (
    "Tab back   Left/Right turn   wheel or Up/Down scroll the column under the pointer   [ ] column   F11 full screen   F1 help",
    "Tab back   Left/Right turn   wheel scroll   [ ] column   F11 full   F1 help",
    "Tab back   Left/Right turn   F1 help",
)
STORY_BAR_TEXTS = (
    "S back   Left/Right turn   wheel or Up/Down scroll   Home/End first / last turn   F1 help",
    "S back   Left/Right turn   wheel scroll   F1 help",
    "S back   Left/Right turn",
)
INSPECT_BAR_TEXTS = (
    "I back   Left/Right turn   wheel or Up/Down scroll the column under the pointer   [ ] column   F1 help",
    "I back   Left/Right turn   wheel scroll   [ ] column   F1 help",
    "I back   Left/Right turn",
)
WHEEL_LINES = 3
MAX_MEMORY_LINES = 40
NONE_MARKER = "(none)"  # what the prompt prints for an empty section


def prompt_sections(prompt: str) -> dict[str, str]:
    """The ``## Title`` sections of the user part of a recorded prompt, by title."""
    text = prompt.split("=== USER ===", 1)[-1]
    parts = re.split(r"^## (.+)$", text, flags=re.M)
    return {parts[i].strip(): parts[i + 1].strip("\n") for i in range(1, len(parts) - 1, 2)}


class ViewError(Exception):
    """The folder cannot be viewed."""


def resolve_trial_dir(path: Path | str) -> Path:
    """A trial folder, given either the trial itself or a run folder holding trials."""
    path = Path(path)
    if not path.is_dir():
        raise ViewError(f"{path}: not a folder")
    if (path / "turns.jsonl").exists():
        return path
    trials = sorted(p for p in path.glob("trial_*") if (p / "turns.jsonl").exists())
    if len(trials) == 1:
        return trials[0]
    if trials:
        names = ", ".join(p.name for p in trials)
        raise ViewError(f"{path} holds several trials ({names}); name one of them")
    raise ViewError(f"{path}: no turns.jsonl here or in a trial_N folder")


def describe_actions(record: TurnRecord) -> str:
    return actions_text(record.actions)


def _reasoning(record: TurnRecord) -> str:
    try:
        data = json.loads(record.reply_raw)
        if isinstance(data, dict) and isinstance(data.get("reasoning"), str):
            return data["reasoning"]
    except ValueError:
        pass
    return record.reply_raw


def _comment(record: TurnRecord) -> str:
    """The comment the model made on this turn, as kept (after any cut), or "" (also for one that only
    repeated the previous turn's words: the log keeps it, the window shows it once; and for one that
    ``[character] min_gap`` held back, WP8.23, which the live window never showed)."""
    info = record.extra.get("comment")
    shown = isinstance(info, dict) and not info.get("repeated") and info.get("held") is None
    text = info.get("text") if shown else None
    return text if isinstance(text, str) else ""


def dialog_message(text: Any) -> str | None:
    """The message part of a recorded ``dialog_text``: the choice lines (``> X``, ``  X``) of a
    question left out. None for no text, for a menu (more than three choices, counted cell by cell: a
    menu shown as a grid has several on one line) or when nothing is left."""
    if not isinstance(text, str) or not text.strip():
        return None
    lines = text.split("\n")
    choice = [line.startswith("> ") or line.startswith("  ") for line in lines]
    cells = sum(len([c for c in re.split(r" {2,}|> ", line) if c.strip()]) for line, c in zip(lines, choice) if c)
    if cells > 3:
        return None
    return "\n".join(line for line, c in zip(lines, choice) if not c).strip("\n") or None


def turn_texts(records: list[TurnRecord], index: int) -> list[str]:
    """The boxes of one recorded turn, in order: the one on screen when it began, those that went by
    while its buttons were pressed, and the one it ended on (the next turn's ``dialog_text``)."""
    r = records[index]
    out: list[str] = []
    start = dialog_message(r.extra.get("dialog_text"))
    if start:
        out.append(start)
    out += [t for t in r.extra.get("seen_text") or [] if isinstance(t, str) and t.strip()]
    if index + 1 < len(records):
        end = dialog_message(records[index + 1].extra.get("dialog_text"))
        if end:
            out.append(end)
    return out


def _change_lines(changes: Any) -> list[str]:
    """Plain lines for the knowledge-base changes a record holds (``Change.to_json`` dicts)."""
    lines: list[str] = []
    for c in changes if isinstance(changes, list) else []:
        try:
            fields = {k: v for k, v in c.items() if k != "by"}
            lines.append(("operator " if c.get("by") == "operator" else "") + Change(**fields).line())
        except (TypeError, ValueError):
            lines.append(str(c))
    return lines


def record_changes(r: TurnRecord) -> list[MemChange]:
    """The memory writes a record holds, in the order they happened: the turn's own, then the look back after it."""
    out: list[MemChange] = []
    for source in (r.extra.get("knowledge"), r.extra.get("reflection")):
        if isinstance(source, dict):
            out += [c for c in (MemChange.from_json(x) for x in source.get("changes") or []) if c is not None]
    return out


def apply_change(goals: list[str], entries: dict[str, str], change: MemChange, side_goals: list[str] | None = None,
                 set_aside: list[dict] | None = None, pinned: list[str] | None = None) -> None:
    """Replay one write onto the memory (``goals``, ``entries`` by name, the ``side_goals``, the
    ``set_aside`` list of ``{"text", "turn"}`` and the operator's ``pinned`` goals)."""
    if change.kind == "pinned":
        if pinned is not None:
            pinned[:] = [str(g) for g in (change.new or [])]
    elif change.kind == "set_aside":
        if set_aside is not None:
            set_aside[:] = [dict(a) for a in (change.new or []) if isinstance(a, dict)]
    elif change.kind == "goals":
        goals[:] = [str(g) for g in (change.new or [])]
    elif change.kind == "side_goals":
        if side_goals is not None:
            side_goals[:] = [str(g) for g in (change.new or [])]
    elif change.kind in ("added", "replaced") and change.name is not None:
        entries[change.name] = "" if change.new is None else str(change.new)
    elif change.kind == "deleted" and change.name is not None:
        entries.pop(change.name, None)


def _turn_entry(r: TurnRecord) -> ThoughtEntry:
    """The thought-log entry for one recorded turn."""
    manual = r.intervention is not None and r.intervention.kind == "manual"
    e = ThoughtEntry(r.turn, kind="manual" if manual else "turn", pending=False)
    e.latency_s = r.latency_s
    e.thinking = r.thinking or ""
    for number, attempt in enumerate(r.attempts, 1):
        e.problems.append(f"reply {number} could not be used: {attempt.invalid_reason}")
    if r.skipped:
        e.problems.append(f"turn skipped: {r.invalid_reason or 'no reply'}")
        if r.reply_raw and not str(r.invalid_reason or "").startswith("model_error"):
            e.invalid_raw = r.reply_raw
    else:
        e.comment = _comment(r)
        e.reasoning = _reasoning(r)
        e.actions = describe_actions(r)
        e.note = r.note
    e.changes = _change_lines((r.extra.get("knowledge") or {}).get("changes") if isinstance(r.extra.get("knowledge"), dict) else None)
    e.result, e.stop_event, e.skipped = r.feedback or "", r.stop_event, r.skipped
    return e


def _reflection_entry(r: TurnRecord) -> ThoughtEntry | None:
    info = r.extra.get("reflection")
    if not isinstance(info, dict):
        return None
    e = ThoughtEntry(r.turn, kind="reflection", trigger=str(info.get("trigger") or ""), pending=False)
    e.latency_s = info.get("latency_s") if isinstance(info.get("latency_s"), (int, float)) else None
    e.thinking = str(info.get("thinking") or "")
    e.reasoning = str(info.get("reasoning") or "")
    e.changes = _change_lines(info.get("changes"))
    if info.get("skipped"):
        e.problems.append(f"skipped: {info['skipped']}")
    elif info.get("invalid_reason"):
        e.problems.append(f"the look back could not be used: {info['invalid_reason']}")
    return e


def _character_entries(r: TurnRecord) -> tuple[list[ThoughtEntry], list[ThoughtEntry]]:
    """The thought-log entries for a character sheet (``help.character``): one written before this turn
    (``extra["character_sheet"]``), to go before the turn's entry, and one a look back after it rewrote, to go
    after the look back's entry."""
    before: list[ThoughtEntry] = []
    info = r.extra.get("character_sheet")
    if isinstance(info, dict) and info.get("written") and isinstance(info.get("text"), str):
        e = ThoughtEntry(r.turn, kind="character", trigger="start", pending=False, sheet=info["text"])
        e.latency_s = info.get("latency_s") if isinstance(info.get("latency_s"), (int, float)) else None
        if info.get("cut"):
            e.problems.append("the sheet was longer than the cap and was cut")
        before.append(e)
    elif isinstance(info, dict):
        e = ThoughtEntry(r.turn, kind="character", trigger="start", pending=False)
        e.problems.append(f"no character sheet: {info.get('failure') or 'no reply'}")
        before.append(e)
    after: list[ThoughtEntry] = []
    reflection = r.extra.get("reflection")
    for c in (reflection.get("changes") or []) if isinstance(reflection, dict) else []:
        if isinstance(c, dict) and c.get("kind") == "character" and isinstance(c.get("new"), str):
            after.append(ThoughtEntry(r.turn, kind="character", trigger="reflection", pending=False, sheet=c["new"]))
    return before, after


def record_calls(r: TurnRecord) -> list[dict[str, Any] | None]:
    """The model calls a turn made, as ``ModelStats.add_call`` keywords (None for a call that failed).

    A record keeps its totals and the earlier, rejected calls (``attempts``); the last call's own
    numbers are what is left of the totals."""
    calls = r.extra.get("model_calls")
    if not isinstance(calls, list) or not calls:
        if r.prompt_tokens is None and r.completion_tokens is None and r.latency_s is None:
            return []
        calls = [{}]
    out: list[dict[str, Any] | None] = []
    spent_in = sum(a.prompt_tokens or 0 for a in r.attempts)
    spent_out = sum(a.completion_tokens or 0 for a in r.attempts)
    spent_s = sum(a.latency_s or 0.0 for a in r.attempts)
    for i, call in enumerate(calls):
        call = call if isinstance(call, dict) else {}
        if "error" in call:
            out.append(None)
            continue
        if i < len(r.attempts):
            a = r.attempts[i]
            numbers = dict(prompt_tokens=a.prompt_tokens, completion_tokens=a.completion_tokens, latency_s=a.latency_s,
                           invalid_reason=a.invalid_reason, truncated=a.truncated)
        else:
            reason = r.invalid_reason if r.skipped and not str(r.invalid_reason or "").startswith("model_error") else None
            numbers = dict(
                prompt_tokens=None if r.prompt_tokens is None else r.prompt_tokens - spent_in,
                completion_tokens=None if r.completion_tokens is None else r.completion_tokens - spent_out,
                latency_s=None if r.latency_s is None else max(0.0, r.latency_s - spent_s),
                invalid_reason=reason, truncated=r.truncated)
        out.append({**numbers, "cached_tokens": call.get("cached_tokens"), "first_token_s": call.get("first_token_s"),
                    "timings": call.get("server_timings")})
    return out


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _seconds_between(first: str, later: str) -> float | None:
    try:
        return (datetime.fromisoformat(later) - datetime.fromisoformat(first)).total_seconds()
    except ValueError:
        return None


class TrialView:
    """A trial folder read into panel states, one per turn."""

    def __init__(self, trial_dir: Path | str):
        self.dir = resolve_trial_dir(trial_dir)
        data = read_trial(self.dir)
        self.records: list[TurnRecord] = data.records
        if not self.records:
            raise ViewError(f"{self.dir}: no complete turns in turns.jsonl")
        self.trial = data.trial or {}
        run_dir = self.dir.parent
        config = _read_toml(run_dir / "config.toml")
        info = _read_json(run_dir / "run.json")
        scenario = info.get("scenario") if isinstance(info.get("scenario"), dict) else {}
        self.model = str((config.get("model") or {}).get("name") or run_dir.name)
        self.preset = str((config.get("help") or {}).get("preset") or "")
        self.scenario = str(scenario.get("name") or (config.get("run") or {}).get("scenario") or "")
        self.trials = (config.get("run") or {}).get("trials")
        self.budget = scenario.get("budget_turns") or self.trial.get("turns_played") or len(self.records)
        resumed = self.trial.get("resumed_from") if isinstance(self.trial.get("resumed_from"), dict) else info.get("resumed_from")
        self.resumed_from: dict[str, Any] | None = resumed if isinstance(resumed, dict) else None
        if self.resumed_from is not None:
            self.budget = int(self.resumed_from.get("turn") or 0) + int(self.budget)  # turns go on from the save
        self.n = self.trial.get("trial") or _trial_number(self.dir)
        self.story: list[StoryEntry] = read_story_chain(self.dir)  # the story as written, with the runs it continues
        milestones = self.trial.get("milestones")
        if not isinstance(milestones, dict):
            milestones = {}
            for r in self.records:
                for name in r.milestones_new:
                    milestones.setdefault(name, r.turn)
        self.milestones: dict[str, int] = milestones
        self._lines = [
            TurnLine(r.turn, "(skipped)" if r.skipped else ("human: " if _manual(r) else "") + (describe_actions(r) or "-"),
                     r.feedback, r.skipped, r.stop_event)
            for r in self.records
        ]
        self.turn_numbers = [r.turn for r in self.records]
        # the party's pictures, and the model's numbers as they stood after each turn
        self.icons: dict[str, bytes] = {}
        try:
            for icon in sorted((self.dir / "icons").glob("*.png")):
                self.icons[icon.stem] = icon.read_bytes()
        except OSError:
            pass
        self.has_stats = any(r.extra.get("model_calls") or r.prompt_tokens is not None for r in self.records)
        self._stats_after: list[ModelStats] = []
        stats = ModelStats()
        for r in self.records:
            for call in record_calls(r):
                if call is None:
                    stats.add_failure(r.turn)
                else:
                    stats.add_call(r.turn, **call)
            self._stats_after.append(stats.copy())
        # the thought log: one entry per turn, and one after it for a reflection made then
        self._entries: list[ThoughtEntry] = []
        self._entries_through: list[int] = []  # how many entries are in the log at each turn
        for r in self.records:
            sheet_before, sheet_after = _character_entries(r)
            self._entries += sheet_before
            self._entries.append(_turn_entry(r))
            reflection = _reflection_entry(r)
            if reflection is not None:
                self._entries.append(reflection)
            self._entries += sheet_after
            self._entries_through.append(len(self._entries))
        # the text: each turn's conversation, and the record of text up to each turn
        self._dialogue: list[list[str]] = []
        self._text_flat: list[TextSeen] = []
        self._text_marks: list[tuple[int, TextSeen | None]] = []  # entries at each turn, and the last one as it was then
        previous: str | None = None  # the last box of the turn before (it may be the first of this one)
        for i, r in enumerate(self.records):
            raw = turn_texts(self.records, i)
            boxes: list[str] = []
            for box in raw:
                join_box(boxes, box)
            self._dialogue.append(boxes)
            for j, box in enumerate(raw):
                if j == 0 and box == previous:
                    continue  # the box the turn before ended on: already in the record
                add_text_seen(self._text_flat, r.turn, box, new=(j == 0 or not self._text_flat))
            if raw:
                previous = raw[-1]
            self._text_marks.append((len(self._text_flat), self._text_flat[-1] if self._text_flat else None))
        # the memory as it stood after each turn, replayed from the recorded writes
        self.has_knowledge = any("knowledge" in r.extra or "reflection" in r.extra for r in self.records)
        self._changes: list[MemChange] = []
        self._changes_through: list[int] = []
        self._memory_after: list[tuple[list[str], list[dict[str, str]]]] = []
        self._side_after: list[list[str]] = []
        self._aside_after: list[list[dict]] = []
        self._pinned_after: list[list[str]] = []
        self._character_after: list[str | None] = []   # help.character: the sheet as it stood after each turn
        character = self._carried_character()
        goals, entries, self._carried_notes = self._carried_memory()
        side_goals = self._carried_side_goals()
        set_aside = self._carried_set_aside()
        pinned = self._carried_pinned()
        self.has_knowledge = self.has_knowledge or bool(goals or entries)
        for r in self.records:
            for change in record_changes(r):
                self._changes.append(change)
                apply_change(goals, entries, change, side_goals, set_aside, pinned)
                if change.kind == "character" and isinstance(change.new, str):
                    character = change.new
            self._character_after.append(character)
            self._pinned_after.append(list(pinned))
            self._side_after.append(list(side_goals))
            self._aside_after.append([dict(a) for a in set_aside])
            self._changes_through.append(len(self._changes))
            self._memory_after.append((list(goals), [{"name": n, "text": t} for n, t in entries.items()]))

    def _carried_character(self) -> str | None:
        """The character sheet a resumed trial started with (None otherwise)."""
        carried = (self.resumed_from or {}).get("memory_carried")
        start = self.dir / str((self.resumed_from or {}).get("start") or "start/checkpoint.state")
        try:
            if isinstance(carried, dict) and carried.get("knowledge"):
                sheet = KnowledgeBase.load(start.with_name(start.name + ".knowledge.json")).character
                return sheet.text if sheet is not None else None
        except (OSError, ValueError):
            pass
        return None

    def _carried_set_aside(self) -> list[dict]:
        """The goals set aside that a resumed trial started with (empty otherwise)."""
        carried = (self.resumed_from or {}).get("memory_carried")
        start = self.dir / str((self.resumed_from or {}).get("start") or "start/checkpoint.state")
        try:
            if isinstance(carried, dict) and carried.get("knowledge"):
                return [a.to_json() for a in KnowledgeBase.load(start.with_name(start.name + ".knowledge.json")).set_aside]
        except (OSError, ValueError):
            pass
        return []

    def _carried_pinned(self) -> list[str]:
        """The pinned goals a resumed trial started with (empty otherwise)."""
        carried = (self.resumed_from or {}).get("memory_carried")
        start = self.dir / str((self.resumed_from or {}).get("start") or "start/checkpoint.state")
        try:
            if isinstance(carried, dict) and carried.get("knowledge"):
                return list(KnowledgeBase.load(start.with_name(start.name + ".knowledge.json")).pinned)
        except (OSError, ValueError):
            pass
        return []

    def _carried_side_goals(self) -> list[str]:
        """The side goals a resumed trial started with (empty otherwise)."""
        carried = (self.resumed_from or {}).get("memory_carried")
        start = self.dir / str((self.resumed_from or {}).get("start") or "start/checkpoint.state")
        try:
            if isinstance(carried, dict) and carried.get("knowledge"):
                return list(KnowledgeBase.load(start.with_name(start.name + ".knowledge.json")).side_goals)
        except (OSError, ValueError):
            pass
        return []

    def _carried_memory(self) -> tuple[list[str], dict[str, str], list[str]]:
        """The goals, entries and note lines a resumed trial started with (empty otherwise)."""
        carried = (self.resumed_from or {}).get("memory_carried")
        carried = carried if isinstance(carried, dict) else {}
        start = self.dir / str((self.resumed_from or {}).get("start") or "start/checkpoint.state")
        goals: list[str] = []
        entries: dict[str, str] = {}
        notes: list[str] = []
        try:
            if carried.get("knowledge") and start.with_name(start.name + ".knowledge.json").is_file():
                kb = KnowledgeBase.load(start.with_name(start.name + ".knowledge.json"))
                goals = list(kb.goals)
                entries = {e.name: e.text for e in kb.entries}
            if carried.get("notes") and start.with_name(start.name + ".notes.md").is_file():
                loaded = Notes.load(start.with_name(start.name + ".notes.md"), 10**9)
                notes = [f"t{n.turn}: {n.text} (from the save)" for n in loaded.notes]
        except (OSError, ValueError):
            pass
        return goals, entries, notes

    def __len__(self) -> int:
        return len(self.records)

    def frame_path(self, index: int) -> Path:
        return self.dir / "frames" / f"{self.records[index].turn:06d}.png"

    def state_at(self, index: int) -> PanelState:
        r = self.records[index]
        facts = r.facts if isinstance(r.facts, dict) else {}
        s = PanelState(mode_label="viewing")
        s.model, s.preset, s.scenario = self.model, self.preset, self.scenario
        s.trial, s.trials, s.turn, s.budget = int(self.n), self.trials, r.turn, self.budget
        elapsed = _seconds_between(self.records[0].time, r.time)
        s.elapsed_s = elapsed
        s.milestones = [name for name, turn in self.milestones.items() if turn <= r.turn]
        s.milestone_turns = {name: turn for name, turn in self.milestones.items() if turn <= r.turn}
        s.team = members_from_json(r.extra["team"]) if "team" in r.extra else None
        s.opposing = members_from_json(r.extra["opposing"]) if "opposing" in r.extra else None
        s.icons = self.icons
        s.model_stats = self._stats_after[index] if self.has_stats else None

        invalid_first = r.attempts[0].invalid_reason if r.attempts else None
        if _manual(r):
            s.actions = describe_actions(r)
            s.status_kind = "done"
            s.status = f"a human played this turn: {s.actions}"
        elif r.skipped:
            s.status_kind = "invalid"
            s.status = f"turn skipped: {r.invalid_reason or 'no reply'}"
            s.invalid_reason, s.invalid_raw = r.invalid_reason, r.reply_raw
        else:
            s.comment = _comment(r)
            s.reasoning = _reasoning(r)
            s.actions = describe_actions(r)
            s.note = r.note
            s.status_kind = "done"
            bits = []
            if r.latency_s is not None:
                bits.append(f"replied in {r.latency_s:.1f} s")
            if r.prompt_tokens is not None and r.completion_tokens is not None:
                bits.append(f"{r.prompt_tokens} tokens in, {r.completion_tokens} out")
            if invalid_first:
                bits.append(f"first reply invalid: {invalid_first}")
            s.status = ", ".join(bits) or "replied"
        s.thinking = r.thinking
        s.feedback, s.stop_event, s.skipped = r.feedback or None, r.stop_event, r.skipped
        s.mode = f"{r.mode}/{facts.get('mode_detail')}" if facts.get("mode_detail") else r.mode
        s.location = str(r.extra.get("location") or facts.get("location") or "")
        s.dialog_text = r.extra.get("dialog_text") or None
        s.stuck_level, s.nudge = r.stuck_level, r.nudge
        if r.intervention is not None and r.intervention.kind == "hint":
            s.hint = r.intervention.detail
        goals = r.extra.get("goals")
        if isinstance(goals, list):
            s.goals = [str(g) for g in goals]
        # what the harness read, as far as the recorded prompt shows it (a switch that was off hides it)
        sections = prompt_sections(r.prompt or "")
        shown = lambda title: (sections.get(title) or None) if sections.get(title) != NONE_MARKER else None  # noqa: E731
        s.facts_text = shown("Facts")
        s.map_text = shown("Map of the screen")
        s.explored_text = r.extra.get("explored_text") or next(
            (v for k, v in sections.items() if "explored" in k.lower() and v != NONE_MARKER), None)
        before = self.records[index - 1].extra.get("seen_text") if index else None
        s.seen_text = [str(t) for t in before] if isinstance(before, list) else []
        shown = next((k for k in range(index, -1, -1) if self._dialogue[k]), None)
        if shown is not None:
            s.dialogue = list(self._dialogue[shown])
            s.dialogue_note = f"turn {self.records[shown].turn}" if shown == index else f"from turn {self.records[shown].turn}"
        count, last = self._text_marks[index]
        if count:
            s.text_seen.extend(self._text_flat[max(0, count - MAX_TEXT_SEEN):count - 1] + [last])
        if self.has_knowledge:
            s.knowledge = {"goals": self._memory_after[index][0], "side_goals": list(self._side_after[index]),
                           "entries": [dict(e) for e in self._memory_after[index][1]]}
            if self._pinned_after[index]:
                s.knowledge["pinned"] = list(self._pinned_after[index])
            if self._aside_after[index]:
                s.knowledge["set_aside"] = [dict(a) for a in self._aside_after[index]]
            if self._character_after[index]:
                s.knowledge["character"] = self._character_after[index]
            s.goals, s.side_goals = list(s.knowledge["goals"]), list(self._side_after[index])
            s.memory_changes = self._changes[: self._changes_through[index]][-MAX_MEMORY_LINES * 5:]
            s.memory_title = "Memory changes"
            s.memory = [f"t{c.turn}: {c.line()}" for c in s.memory_changes][-MAX_MEMORY_LINES:]
        else:
            s.memory_title = "Notes so far"
            s.memory = (self._carried_notes + [f"t{x.turn}: {x.note}" for x in self.records[: index + 1] if x.note])[-MAX_MEMORY_LINES:]
        s.turns = collections.deque(self._lines[max(0, index + 1 - MAX_TURN_LINES): index + 1], maxlen=MAX_TURN_LINES)
        end = self._entries_through[index]
        s.log = collections.deque(self._entries[max(0, end - MAX_LOG_ENTRIES): end], maxlen=MAX_LOG_ENTRIES)
        s.story = [e for e in self.story if e.last_turn <= r.turn]
        s.ended = None
        return s

    def index_of_turn(self, turn: int) -> int:
        """The index of the turn numbered ``turn``, or of the nearest one."""
        return min(range(len(self.records)), key=lambda i: abs(self.turn_numbers[i] - turn))


def _manual(r: TurnRecord) -> bool:
    """A turn the operator played (the watch window's F2), with no model call."""
    return r.intervention is not None and r.intervention.kind == "manual"


def _trial_number(path: Path) -> int:
    name = path.name
    return int(name[6:]) if name.startswith("trial_") and name[6:].isdigit() else 1


class ViewerWindow:
    def __init__(self, view: TrialView):
        self.view = view
        self.painter = Painter()
        self.index = 0
        self.playing = False
        self.show_help = False
        self.typed = ""
        self.panels = ViewState()  # which view is showing and how far each panel is scrolled
        self._played_at = 0.0
        self._pictures: collections.OrderedDict[int, pygame.Surface | None] = collections.OrderedDict()
        self.dirty = True

    @property
    def scroll(self) -> LogScroll:
        """How far the thought log is scrolled back."""
        return self.panels.scroll_of("log")

    def goto(self, index: int) -> None:
        index = max(0, min(len(self.view) - 1, index))
        if index != self.index:
            for name in ("log", "turns", "memory", "d_turns", "milestones", "dialogue", "d_text"):
                self.panels.scroll_of(name).to_bottom()  # the chosen turn is the newest line: show it
            for name in ("i_prompt", "i_details"):
                self.panels.scroll_of(name).to_top()
        self.index = index
        self.dirty = True

    def handle_wheel(self, dy: int, pos: tuple[int, int] | None = None) -> None:
        """The mouse wheel scrolls the panel under the pointer (the thought log, or the chosen column in
        the detail view, when it is over none), three lines a notch."""
        self.dirty = True
        name = self.painter.panel_at(pos) if pos is not None else None
        if name is None or not self.panels.shows(name):
            name = self.panels.target
        self.panels.scroll_of(name).scroll(WHEEL_LINES * dy)

    def handle_motion(self, pos: tuple[int, int]) -> None:
        name = self.painter.panel_at(pos)
        if self.panels.inspect and name in ("i_prompt", "i_details") and name != self.panels.inspect_focus:
            self.panels.inspect_focus = name
            self.dirty = True
        elif self.panels.detail and not self.panels.inspect and name in ("d_sees", "d_memory", "d_turns", "d_text") and name != self.panels.focus:
            self.panels.focus = name
            self.dirty = True

    def handle_key(self, key: int, now: float | None = None) -> bool:
        """React to a key. True means close the window."""
        self.dirty = True
        digits = {getattr(pygame, f"K_{d}"): str(d) for d in range(10)}
        digits.update({getattr(pygame, f"K_KP{d}"): str(d) for d in range(10)})
        target = self.panels.scroll_of(self.panels.target)
        if key in digits:
            self.typed = (self.typed + digits[key])[:6]
        elif key == pygame.K_BACKSPACE:
            self.typed = self.typed[:-1]
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            if self.typed:
                self.goto(self.view.index_of_turn(int(self.typed)))
            self.typed = ""
        elif key == pygame.K_ESCAPE:
            if self.typed:
                self.typed = ""
            elif self.panels.story:
                self.panels.toggle_story()
            elif self.panels.inspect:
                self.panels.toggle_inspect()
            else:
                return True
        elif key == pygame.K_TAB:
            self.panels.inspect = self.panels.story = False
            self.panels.detail = not self.panels.detail
        elif key == pygame.K_s:
            self.panels.toggle_story()
        elif key == pygame.K_i:
            self.panels.toggle_inspect()
        elif key == pygame.K_LEFTBRACKET and (self.panels.detail or self.panels.inspect):
            self.panels.cycle_focus(-1)
        elif key == pygame.K_RIGHTBRACKET and (self.panels.detail or self.panels.inspect):
            self.panels.cycle_focus(1)
        elif key == pygame.K_UP:
            target.scroll(WHEEL_LINES)
        elif key == pygame.K_DOWN:
            target.scroll(-WHEEL_LINES)
        elif key == pygame.K_RIGHT:
            self.goto(self.index + 1)
        elif key == pygame.K_LEFT:
            self.goto(self.index - 1)
        elif key == pygame.K_PAGEDOWN:
            self.goto(self.index + 10)
        elif key == pygame.K_PAGEUP:
            self.goto(self.index - 10)
        elif key == pygame.K_HOME:
            self.goto(0)
        elif key == pygame.K_END:
            self.goto(len(self.view) - 1)
        elif key == pygame.K_SPACE:
            self.playing = not self.playing
            self._played_at = time.monotonic() if now is None else now
        elif key == pygame.K_F1:
            self.show_help = not self.show_help
        return False

    def tick(self, now: float) -> None:
        if self.playing and now - self._played_at >= PLAY_INTERVAL_S:
            self._played_at = now
            if self.index >= len(self.view) - 1:
                self.playing = False
            else:
                self.goto(self.index + 1)

    def _record(self, index: int) -> dict:
        """The chosen turn's record as stored, for the inspector (kept, so its layout is cached)."""
        if getattr(self, "_record_cache", (None, None))[0] != index:
            self._record_cache = (index, self.view.records[index].to_json())
        return self._record_cache[1]

    def _picture(self, index: int) -> pygame.Surface | None:
        """The turn's picture at its own size (the painter scales it to the window)."""
        if index not in self._pictures:
            try:
                self._pictures[index] = pygame.image.load(str(self.view.frame_path(index)))
            except (pygame.error, FileNotFoundError):
                self._pictures[index] = None
            while len(self._pictures) > 24:
                self._pictures.popitem(last=False)
        return self._pictures[index]

    def draw(self, surface: pygame.Surface, now: float | None = None) -> None:
        state = self.view.state_at(self.index)
        if self.playing:
            state.status = "playing: " + state.status
        bars = (STORY_BAR_TEXTS if self.panels.story else INSPECT_BAR_TEXTS if self.panels.inspect
                else DETAIL_BAR_TEXTS if self.panels.detail else BAR_TEXTS)
        bar = f"go to turn: {self.typed}_   (Enter to go, Esc to cancel)" if self.typed else bars
        self.painter.draw(
            surface,
            state,
            self._picture(self.index),
            now=now,
            selected_turn=state.turn,
            bar=bar,
            help_lines=VIEWER_HELP_LINES if self.show_help else None,
            view=self.panels,
            record=self._record(self.index) if self.panels.inspect else None,
        )
        self.dirty = False


def run_viewer(trial_dir: Path | str) -> None:
    """Open the viewer window and run it until it is closed."""
    from harness.live.display import Display

    view = TrialView(trial_dir)
    display = Display(f"Viewing {view.dir.parent.name}/{view.dir.name}")  # resizable; F11 for full screen
    window = ViewerWindow(view)
    clock = pygame.time.Clock()
    try:
        while True:
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    return
                if display.handle(event):  # a resize or F11
                    window.dirty = True
                elif event.type == pygame.MOUSEWHEEL:
                    window.handle_wheel(event.y, pygame.mouse.get_pos())
                elif event.type in (pygame.MOUSEMOTION, pygame.MOUSEBUTTONDOWN):
                    window.handle_motion(event.pos)
                elif event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_q and event.mod & pygame.KMOD_CTRL or window.handle_key(event.key):
                        return
            window.tick(time.monotonic())
            if window.dirty:
                window.draw(display.surface, time.monotonic())
                pygame.display.flip()
            clock.tick(30)
    finally:
        pygame.quit()
