"""The story of a run: a few plain sentences about each stretch of play, written by the model.

A person who leaves a run going overnight wants to come back to a short account of what
happened, not to a thousand turn records. This module cuts a trial's turns into stretches,
folds each stretch into a compact digest, asks the model for one short entry about it, and
keeps the entries (``story.md`` to read, ``story.jsonl`` for programs).

Everything here works from generic things in a turn record: the turn number, ``extra.location``,
the feedback line, the text seen, the stop event, milestones, the stuck detector's events, goal
and memory changes, comments and reasoning, operator interventions and skipped turns. The core
knows nothing about the game; the digest says what happened in the words the adapter used.

The pieces
----------

``Beat``                 one turn, boiled down to what a digest needs (small, JSON-able).
``StoryTracker``         cuts beats into stretches: after ``interval_turns`` turns, or at a milestone.
``build_digest``         one stretch as text, held to a token budget; runs of similar turns are folded.
``build_story_prompt``   the system and user message for one stretch (digest plus the latest entries).
``write_entry``          the model call, with one retry for an unusable reply; never raises.
``StoryKeeper``          the live side: owns ``story.md`` / ``story.jsonl``, the open stretch, the
                         sidecar saved beside each checkpoint (see ``STORY_SUFFIX``).
``collect_beats``        the beats of a trial from its log, following ``resumed_from`` back through
                         earlier runs when they still exist (``harness story --rebuild``).

The story is never shown to the model that plays and never touches the game: a trial with the
story on has the same prompts, replies and game states as one without it. Its calls have their own
seeds (``STORY_SEED_OFFSET``), and its tokens and time are logged in ``story.jsonl``, apart from the
turns' own numbers.
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

from harness.core.config import StoryConfig
from harness.core.memory import estimate_tokens
from harness.core.model_client import ModelError
from harness.core.reply import actions_text
from harness.core.runlog import TurnRecord, read_trial

__all__ = [
    "Beat",
    "Digest",
    "STORY_DATA_FILE",
    "STORY_FILE",
    "STORY_SEED_OFFSET",
    "STORY_SUFFIX",
    "StoryEntry",
    "StoryKeeper",
    "StoryOutcome",
    "StoryTracker",
    "Stretch",
    "beat_from_record",
    "build_digest",
    "build_story_prompt",
    "clean_entry_text",
    "collect_beats",
    "cut_stretches",
    "follow_chain",
    "format_story",
    "keep_aside",
    "read_story",
    "read_story_chain",
    "rebuild_story",
    "stretch_places",
    "write_entry",
    "write_story_files",
]

STORY_FILE = "story.md"
STORY_DATA_FILE = "story.jsonl"
STORY_SUFFIX = ".story.json"
"""Beside each checkpoint: the entries so far and the turns not yet in an entry (``StoryKeeper.state``)."""
STORY_SEED_OFFSET = 200
"""A story call's seed is ``call_seed(trial_seed, last_turn, STORY_SEED_OFFSET + attempt)``: never one of
the turn calls' (attempts 0 and 1) or the reflection's (100 and 101)."""
MIN_FINAL_TURNS = 5
"""A trial that ends mid-stretch gets a last entry only when the stretch has at least this many turns."""
SCHEMA_VERSION = 1


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def _flat(text: Any) -> str:
    return " ".join(str(text).split())


def _cut(text: str, limit: int) -> str:
    text = _flat(text)
    return text if len(text) <= limit else text[: max(1, limit - 1)].rstrip() + "…"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _turns_label(first: int, last: int) -> str:
    return f"turn {first}" if first == last else f"turns {first} to {last}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name("." + path.name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(text.encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# One turn, boiled down
# --------------------------------------------------------------------------


@dataclass
class Beat:
    """One turn as the story needs it. Every text is already cut to a size a digest can afford."""

    turn: int
    place: str | None = None
    mode: str | None = None
    actions: str = ""
    stop: str | None = None
    feedback: str = ""
    seen: list[str] = field(default_factory=list)
    milestones: list[str] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    """The stuck detector's events on this turn (``nudge``, ``area``, ``rethink``, ``help``)."""
    goals: list[str] | None = None
    """The model's goals as they stand after a change on this turn; None when they did not change."""
    memory: list[str] = field(default_factory=list)
    """Notes and memory entries written, one short line each."""
    reflection: str | None = None
    comment: str | None = None
    reasoning: str | None = None
    operator: list[str] = field(default_factory=list)
    """What a person did before this turn: a hint, the goals, a command, the controls, a checkpoint load."""
    skipped: str | None = None
    """The reason the turn was skipped (no usable reply); None for a played turn."""
    team: list[list[Any]] | None = None
    """``[name, level, hp, hp_max]`` per member, when the adapter says."""

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: Any) -> "Beat | None":
        if not isinstance(data, dict) or not isinstance(data.get("turn"), int):
            return None
        known = {f for f in cls.__dataclass_fields__}
        try:
            return cls(**{k: v for k, v in data.items() if k in known})
        except TypeError:
            return None


def _reasoning_of(record: TurnRecord) -> str | None:
    if record.skipped:
        return None
    try:
        data = json.loads(record.reply_raw)
    except (ValueError, TypeError):
        return None
    if isinstance(data, dict) and isinstance(data.get("reasoning"), str) and data["reasoning"].strip():
        return _cut(data["reasoning"], 400)
    return None


def _changes(source: Any) -> list[dict[str, Any]]:
    if not isinstance(source, dict):
        return []
    return [c for c in source.get("changes") or [] if isinstance(c, dict)]


OPERATOR_COMMAND = "a person ran a testing command: "
"""How a beat starts a testing command's line (the command follows); a recap the model sees never holds it."""
OPERATOR_CHECKPOINT = "a person loaded an earlier checkpoint"
"""How a beat starts a checkpoint load's line (the file follows in brackets)."""


def _operator_lines(record: TurnRecord) -> list[str]:
    out: list[str] = []
    for op in record.extra.get("operator") or []:
        if not isinstance(op, dict) or op.get("refused"):
            continue
        kind = op.get("kind")
        if kind == "hint":
            out.append("a person gave a hint: " + _cut(str(op.get("text") or ""), 240))
        elif kind in ("goals", "side_goals", "pinned") and op.get("changed"):
            out.append("a person replaced the " + ("pinned goals" if kind == "pinned" else kind.replace("_", " ")) + ": " + _cut("; ".join(str(g) for g in op.get("goals") or []), 200))
        elif kind == "command":
            out.append(OPERATOR_COMMAND + _cut(str(op.get("text") or ""), 120))
        elif kind == "checkpoint_load":
            out.append(OPERATOR_CHECKPOINT + " (" + str(op.get("file") or "?") + ")")
    iv = record.intervention
    if iv is not None and iv.kind == "manual":
        out.append("a person took the controls and pressed " + _cut(str(iv.detail or ""), 80))
    return out


def beat_from_record(record: TurnRecord) -> Beat:
    """The beat for a turn record. Reads only generic fields; unknown or odd data is skipped."""
    extra = record.extra if isinstance(record.extra, dict) else {}
    facts = record.facts if isinstance(record.facts, dict) else {}
    place = extra.get("location") if isinstance(extra.get("location"), str) and extra.get("location") else facts.get("location")
    seen = [_cut(t, 160) for t in extra.get("seen_text") or [] if isinstance(t, str) and t.strip()]
    stuck = extra.get("stuck") if isinstance(extra.get("stuck"), dict) else {}
    events = [str(e) for e in stuck.get("events") or []]
    goals: list[str] | None = None
    memory: list[str] = []
    for source in (extra.get("knowledge"), extra.get("reflection")):
        for c in _changes(source):
            kind = c.get("kind")
            if kind == "goals" and isinstance(c.get("new"), list):
                goals = [_cut(g, 100) for g in c["new"]]
            elif kind in ("added", "replaced") and c.get("name"):
                memory.append(_cut(f"{c['name']}: {c.get('new')}", 160))
    if record.note:
        memory.append("note: " + _cut(record.note, 160))
    reflection = None
    info = extra.get("reflection")
    if isinstance(info, dict) and isinstance(info.get("reasoning"), str) and info["reasoning"].strip():
        reflection = _cut(info["reasoning"], 400)
    comment = None
    cinfo = extra.get("comment")
    if (isinstance(cinfo, dict) and not cinfo.get("repeated") and cinfo.get("held") is None   # held: WP8.23
            and isinstance(cinfo.get("text"), str) and cinfo["text"].strip()):
        comment = _cut(cinfo["text"], 200)
    team = None
    members = extra.get("team")
    if isinstance(members, list) and members:
        team = [[str(m.get("name") or "?"), m.get("level"), m.get("hp"), m.get("hp_max")] for m in members if isinstance(m, dict)]
    return Beat(
        turn=record.turn,
        place=place if isinstance(place, str) and place else None,
        mode=record.mode if isinstance(record.mode, str) else None,
        actions=_cut(actions_text(record.actions), 80),
        stop=record.stop_event,
        feedback=_cut(record.feedback or "", 400),
        seen=seen,
        milestones=list(record.milestones_new),
        events=events,
        goals=goals,
        memory=memory[:4],
        reflection=reflection,
        comment=comment,
        reasoning=_reasoning_of(record),
        operator=_operator_lines(record),
        skipped=(record.invalid_reason or "no reply") if record.skipped else None,
        team=team,
    )


# --------------------------------------------------------------------------
# Cutting a trial into stretches
# --------------------------------------------------------------------------


@dataclass
class Stretch:
    """The turns that make one entry, with what was known when it began."""

    beats: list[Beat]
    goals_before: list[str] | None = None
    team_before: list[list[Any]] | None = None

    @property
    def first_turn(self) -> int:
        return self.beats[0].turn

    @property
    def last_turn(self) -> int:
        return self.beats[-1].turn


class StoryTracker:
    """Cuts a stream of beats into stretches: one closes after ``interval`` beats, and at a
    beat that reached a milestone. ``add`` returns the stretch a beat closed, or None."""

    def __init__(self, interval: int):
        self.interval = max(1, interval)
        self.beats: list[Beat] = []
        self.goals_start: list[str] | None = None
        self.team_start: list[list[Any]] | None = None
        self._goals: list[str] | None = None
        self._team: list[list[Any]] | None = None
        self._need = self.interval

    def add(self, beat: Beat) -> Stretch | None:
        self.beats.append(beat)
        if beat.goals is not None:
            self._goals = list(beat.goals)
        if beat.team:
            self._team = beat.team
        if beat.milestones or len(self.beats) >= self._need:
            return self._close()
        return None

    def _close(self) -> Stretch:
        stretch = Stretch(self.beats, self.goals_start, self.team_start)
        self.beats = []
        self.goals_start, self.team_start = self._goals, self._team
        self._need = self.interval
        return stretch

    def take_open(self) -> Stretch | None:
        """The turns since the last close as a stretch (None when there are none); they leave the tracker."""
        return self._close() if self.beats else None

    def put_back(self, stretch: Stretch) -> None:
        """A stretch that could not be written goes back in front of the open turns; the next entry
        covers it too, and the tracker waits a whole interval more before closing again."""
        self.beats = list(stretch.beats) + self.beats
        self.goals_start, self.team_start = stretch.goals_before, stretch.team_before
        self._need = len(self.beats) + self.interval

    def reset_to(self, beats: Sequence[Beat], goals_start: list[str] | None, team_start: list[list[Any]] | None) -> None:
        """Start from turns carried over (a resumed run): they are the open stretch."""
        self.beats = list(beats)
        self.goals_start, self.team_start = goals_start, team_start
        self._goals, self._team = goals_start, team_start
        for b in self.beats:
            if b.goals is not None:
                self._goals = list(b.goals)
            if b.team:
                self._team = b.team
        self._need = self.interval


# --------------------------------------------------------------------------
# The digest
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class _Detail:
    feedback: int
    text: int
    pieces: int
    reasoning: int
    reflection: int
    memory: int
    comment: int


_LEVELS = (
    _Detail(200, 100, 3, 220, 320, 120, 160),
    _Detail(140, 70, 2, 120, 200, 80, 100),
    _Detail(100, 50, 2, 0, 120, 0, 70),
    _Detail(70, 40, 1, 0, 0, 0, 0),
)


@dataclass
class Digest:
    text: str
    first_turn: int
    last_turn: int
    places: list[str]
    tokens: int
    level: int
    """0 is the fullest wording; higher numbers mean text was cut to fit the budget."""
    stats: dict[str, Any]


def _norm(text: str) -> str:
    return re.sub(r"\d+", "#", text)


def _team_text(team: list[list[Any]] | None) -> str:
    if not team:
        return ""
    return ", ".join(f"{m[0]} level {m[1]}" + (f" ({m[2]}/{m[3]} HP)" if m[2] is not None and m[3] else "") for m in team)


def _team_levels(team: list[list[Any]] | None) -> dict[str, Any]:
    return {str(m[0]): m[1] for m in team or []}


def _spans(beats: Sequence[Beat]) -> list[tuple[str, int, int, int]]:
    """Runs of consecutive turns in the same place: ``(place, first turn, last turn, turn count)``."""
    out: list[tuple[str, int, int, int]] = []
    for b in beats:
        place = b.place or "an unnamed place"
        if out and out[-1][0] == place:
            out[-1] = (place, out[-1][1], b.turn, out[-1][3] + 1)
        else:
            out.append((place, b.turn, b.turn, 1))
    return out


def stretch_places(beats: Sequence[Beat]) -> list[str]:
    seen: list[str] = []
    for b in beats:
        if b.place and b.place not in seen:
            seen.append(b.place)
    return seen


def _header(stretch: Stretch) -> tuple[list[str], dict[str, Any]]:
    beats = stretch.beats
    n = len(beats)
    first, last = beats[0].turn, beats[-1].turn
    blocked = sum(1 for b in beats if b.stop == "blocked")
    skipped = sum(1 for b in beats if b.skipped)
    nudges = [b.turn for b in beats if "nudge" in b.events]
    areas = [b.turn for b in beats if "area" in b.events]
    others = [f"{e} at turn {b.turn}" for b in beats for e in b.events if e not in ("nudge", "area")]
    lines = [f"Turns {first} to {last} ({_plural(n, 'turn')})."]
    spans = _spans(beats)
    shown = spans if len(spans) <= 8 else spans[:4] + spans[-4:]
    parts = [f"{p} (turns {a}-{z}, {_plural(c, 'turn')})" if a != z else f"{p} (turn {a})" for p, a, z, c in shown]
    if len(spans) > 8:
        parts.insert(4, f"... ({len(spans) - 8} more stays)")
    lines.append("Where the turns went: " + "; ".join(parts) + ".")
    counts = [f"{blocked} of the {n} turns ended with a blocked move"] if blocked else []
    if skipped:
        counts.append(f"{_plural(skipped, 'turn')} skipped (the model gave no usable reply)")
    if nudges:
        counts.append(f"{_plural(len(nudges), 'loop notice')} (turns {', '.join(map(str, nudges[:6]))})")
    if areas:
        counts.append(f"{_plural(len(areas), 'area notice')}: little new for a while (turns {', '.join(map(str, areas[:4]))})")
    counts += others[:3]
    if counts:
        lines.append("Of these turns: " + "; ".join(counts) + ".")
    if stretch.goals_before:
        lines.append("The model's goals at the start: " + "; ".join(stretch.goals_before) + ".")
    if stretch.team_before:
        lines.append("Team at the start: " + _team_text(stretch.team_before) + ".")
    reached = [f"{m} (turn {b.turn})" for b in beats for m in b.milestones]
    if reached:
        lines.append("Milestones reached in this stretch: " + ", ".join(reached) + ".")
    stats = {"turns": n, "blocked": blocked, "skipped": skipped, "loop_notices": len(nudges), "area_notices": len(areas)}
    return lines, stats


def _event_text(b: Beat, d: _Detail, show_place: bool, team_note: str | None, why_reasoning: bool) -> str:
    head = f"turn {b.turn}" + (f" [{b.place}]" if show_place and b.place else "")
    bits: list[str] = []
    if b.skipped:
        bits.append(f"skipped, no usable reply ({b.skipped})")
    else:
        bits.append(_cut(b.feedback, d.feedback) if b.feedback else f"pressed {b.actions}")
    if b.seen:
        pieces = [f'"{_cut(t, d.text)}"' for t in b.seen[: d.pieces]]
        more = len(b.seen) - d.pieces
        bits.append("text: " + " / ".join(pieces) + (f" (+{more} more)" if more > 0 else ""))
    if team_note:
        bits.append(team_note)
    if b.milestones:
        bits.append("MILESTONE " + ", ".join(b.milestones))
    if b.events:
        bits.append("notice: " + ", ".join(b.events))
    if b.goals is not None:
        bits.append("goals now: " + ("; ".join(b.goals) if b.goals else "(none)"))
    if d.memory:
        for m in b.memory[:2]:
            bits.append("wrote " + _cut(m, d.memory))
    for line in b.operator:
        bits.append(line)
    if b.comment and d.comment:
        bits.append("comment: " + _cut(b.comment, d.comment))
    if b.reflection and d.reflection:
        bits.append("looking back: " + _cut(b.reflection, d.reflection))
    if b.reasoning and d.reasoning and why_reasoning:
        bits.append("said: " + _cut(b.reasoning, d.reasoning))
    return f"{head}: " + " | ".join(bits)


def _is_quiet(b: Beat, team_note: str | None) -> bool:
    return not (
        b.seen or b.milestones or b.goals is not None or b.memory or b.reflection or b.operator
        or b.skipped or team_note or b.stop not in (None, "blocked")
    )


def _marked(b: Beat, team_note: str | None) -> bool:
    """A turn with something of its own to say: it is never folded into its neighbours."""
    return bool(
        b.milestones or b.goals is not None or b.operator or b.events or b.skipped or b.memory or b.reflection or team_note
    )


def _team_notes(stretch: Stretch) -> dict[int, str]:
    """Per turn, a note when the team's levels or members changed since the turn before."""
    notes: dict[int, str] = {}
    prev = _team_levels(stretch.team_before) if stretch.team_before else None
    for b in stretch.beats:
        if not b.team:
            continue
        now = _team_levels(b.team)
        if prev is not None and now != prev:
            changed = [f"{k} level {prev[k]} to {v}" for k, v in now.items() if k in prev and prev[k] != v]
            added = [f"{k} joined" for k in now if k not in prev]
            gone = [f"{k} left" for k in prev if k not in now]
            notes[b.turn] = "team: " + ", ".join(changed + added + gone)
        prev = now
    return notes


def _body(stretch: Stretch, d: _Detail) -> list[str]:
    beats = stretch.beats
    team_notes = _team_notes(stretch)
    lines: list[str] = []
    printed_place: str | None = None
    i = 0
    while i < len(beats):
        b = beats[i]
        note = team_notes.get(b.turn)
        if _is_quiet(b, note):
            j = i
            while j + 1 < len(beats) and beats[j + 1].place == b.place and _is_quiet(beats[j + 1], team_notes.get(beats[j + 1].turn)):
                j += 1
            run = beats[i : j + 1]
            if len(run) == 1:
                lines.append(_event_text(b, d, b.place != printed_place, None, False))
            else:
                blocked = sum(1 for r in run if r.stop == "blocked")
                where = f" in {b.place}" if b.place and b.place != printed_place else ""
                text = (
                    f"turns {run[0].turn} to {run[-1].turn}{where}: {len(run)} plain turns (no text, no new place), "
                    f"{blocked} blocked and {len(run) - blocked} not blocked"
                )
                top = Counter(_cut(r.feedback, 90) for r in run if r.stop == "blocked" and r.feedback).most_common(1)
                if top and top[0][1] >= 3:
                    text += f"; the most common result, {top[0][1]} times: \"{top[0][0]}\""
                marks = [f"{e} at turn {r.turn}" for r in run for e in r.events]
                if marks:
                    text += "; " + ", ".join(marks[:4])
                voices = [(r.comment or r.reasoning) for r in run if (r.comment or r.reasoning)]
                if voices and (d.comment or d.reasoning):
                    cap = max(d.comment, d.reasoning) // 2 + 20
                    text += f'; the model said at first: "{_cut(voices[0], cap)}"'
                    if len(voices) > 1 and voices[-1] != voices[0]:
                        text += f' and at last: "{_cut(voices[-1], cap)}"'
                lines.append(text + ".")
            printed_place = b.place or printed_place
            i = j + 1
            continue
        sig = (_norm(b.feedback), tuple(_norm(t) for t in b.seen))  # not the stop event: the feedback line already says what stopped
        j = i
        while (
            j + 1 < len(beats)
            and beats[j + 1].place == b.place
            and (_norm(beats[j + 1].feedback), tuple(_norm(t) for t in beats[j + 1].seen)) == sig
            and not _marked(beats[j + 1], team_notes.get(beats[j + 1].turn))
            and not _marked(b, note)
        ):
            j += 1
        if j > i:
            line = _event_text(b, d, b.place != printed_place, note, False)
            line = line.replace(f"turn {b.turn}", f"turns {b.turn} to {beats[j].turn} ({j - i + 1} times in a row)", 1)
            lines.append(line)
        else:
            why = b.goals is not None or bool(b.events) or bool(b.milestones)
            lines.append(_event_text(b, d, b.place != printed_place, note, why))
        printed_place = b.place or printed_place
        i = j + 1
    return lines


def build_digest(stretch: Stretch, budget_tokens: int = 3000) -> Digest:
    """The stretch as text for the story prompt, within about ``budget_tokens`` (estimated).

    Runs of plain turns (no text, no new place) and of identical eventful turns are folded into one
    line; turns where something happened keep a line each. When the whole is over budget the
    wording is cut in steps, then the middle lines are dropped with a note saying how many."""
    head, stats = _header(stretch)
    last_reasoning = next((b.reasoning for b in reversed(stretch.beats) if b.reasoning), None)
    for level, detail in enumerate(_LEVELS):
        body = _body(stretch, detail)
        tail = [f"What the model last said it was doing (turn {stretch.last_turn}): {_cut(last_reasoning, detail.reasoning)}"] if last_reasoning and detail.reasoning else []
        text = "\n".join(head) + "\n\nWhat happened:\n" + "\n".join(f"- {l}" for l in body) + ("\n\n" + "\n".join(tail) if tail else "")
        if estimate_tokens(text) <= budget_tokens or level == len(_LEVELS) - 1:
            break
    if estimate_tokens(text) > budget_tokens:  # even the barest wording is too long: keep the ends
        keep_head, keep_tail = max(3, len(body) // 4), max(5, len(body) // 2)
        while estimate_tokens(text) > budget_tokens and keep_head + keep_tail > 4 and len(body) > keep_head + keep_tail:
            cut = len(body) - keep_head - keep_tail
            squeezed = body[:keep_head] + [f"(... {cut} lines in the middle left out to keep this short)"] + body[-keep_tail:]
            text = "\n".join(head) + "\n\nWhat happened:\n" + "\n".join(f"- {l}" for l in squeezed)
            keep_head, keep_tail = max(1, keep_head * 3 // 4), max(2, keep_tail * 3 // 4)
    return Digest(text, stretch.first_turn, stretch.last_turn, stretch_places(stretch.beats), estimate_tokens(text), level, stats)


# --------------------------------------------------------------------------
# Entries and their storage
# --------------------------------------------------------------------------


@dataclass
class StoryEntry:
    first_turn: int
    last_turn: int
    places: list[str]
    text: str
    written_at: str
    carried: bool = False
    """From an earlier run of the same game (a resumed run keeps the story so far)."""
    call: dict[str, Any] | None = None
    """What the call cost and said (``story.jsonl`` only): seeds, tokens, latency, the prompt and the raw reply."""

    def heading(self) -> str:
        return _turns_label(self.first_turn, self.last_turn).capitalize()

    def to_json(self, *, with_call: bool = True) -> dict[str, Any]:
        out: dict[str, Any] = {
            "v": SCHEMA_VERSION,
            "kind": "entry",
            "first_turn": self.first_turn,
            "last_turn": self.last_turn,
            "places": list(self.places),
            "text": self.text,
            "written_at": self.written_at,
            "carried": self.carried,
        }
        if with_call and self.call is not None:
            out["call"] = self.call
        elif self.call is not None:
            out["call"] = {k: v for k, v in self.call.items() if k not in ("prompt", "raw", "thinking", "attempts")}
        return out

    @classmethod
    def from_json(cls, data: Any) -> "StoryEntry | None":
        if not isinstance(data, dict) or data.get("kind", "entry") != "entry":
            return None
        try:
            return cls(
                first_turn=int(data["first_turn"]),
                last_turn=int(data["last_turn"]),
                places=[str(p) for p in data.get("places") or []],
                text=str(data["text"]),
                written_at=str(data.get("written_at") or ""),
                carried=bool(data.get("carried")),
                call=data.get("call") if isinstance(data.get("call"), dict) else None,
            )
        except (KeyError, TypeError, ValueError):
            return None


def format_story(entries: Sequence[StoryEntry], title: str | None = "The story of this run") -> str:
    """The entries as markdown: oldest first, newest last."""
    out = [f"# {title}", ""] if title else []
    if not entries:
        out += ["(nothing written yet)", ""]
    for e in entries:
        out.append(f"## {e.heading()}")
        meta = []
        if e.places:
            meta.append(", ".join(e.places))
        if e.written_at:
            meta.append("written " + e.written_at.replace("T", " ").replace("+00:00", " UTC"))
        if e.carried:
            meta.append("from an earlier run")
        if meta:
            out.append("*" + "  ·  ".join(meta) + "*")
        out += ["", e.text, ""]
    return "\n".join(out)


def read_story(path: Path | str) -> list[StoryEntry]:
    """The entries in a ``story.jsonl`` (or the trial folder that holds it), in the order written.
    A torn or odd line is skipped."""
    path = Path(path)
    if path.is_dir():
        path = path / STORY_DATA_FILE
    entries: list[StoryEntry] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return entries
    for line in lines:
        try:
            entry = StoryEntry.from_json(json.loads(line))
        except ValueError:
            continue
        if entry is not None:
            entries.append(entry)
    return entries


# --------------------------------------------------------------------------
# The prompt and the call
# --------------------------------------------------------------------------

STORY_RULES = """You are writing a short running story about how an AI player's video game session went, for a person who comes back to read it later.

You are given a digest of the latest stretch of play: the places it was in, the turns where something happened, what text came up, how many turns were lost to blocked moves, notices or skipped turns, and what the player said it was doing. You may also see the latest entries already written.

Write the entry for this stretch.
- One to four plain sentences, past tense, third person ("the player"). Nothing else: no heading, no list, no JSON, no quotation marks around the whole entry.
- Say what happened and how it came out. Use the numbers the digest gives (turns, levels, counts) where they matter.
- Be honest about time lost. If the digest shows many turns bumping into a wall or going round in circles, say about how many turns and whether it got past.
- Write only what the digest shows. Do not invent names, places, numbers or outcomes, and do not guess what happens next. If the digest does not say how something ended, say that the stretch ended before it was settled.
- If a person gave a hint, took the controls or changed the goals, say so.
- Do not repeat the earlier entries. Continue from them.

Example of the tone (about a different game):
The player left the house and crossed the square to the shop. Spent 34 turns walking into a fence before finding the gap, then reached the next town.
Talked to two people and learned that the road north is shut. Gave up on the guard after 40 turns of trying to reach him."""


RECAP_RULES = """You are writing a short recap for an AI player of a stretch of its own earlier play, so that later, when it no longer remembers those turns, it knows what it already tried and what came of it.

You are given a digest of the stretch: the places it was in, the turns where something happened, what text came up, how many turns were lost to blocked moves, notices or skipped turns, and what the player said it was doing.

Write the recap.
- One to three plain sentences, at most 60 words, past tense, speaking to the player as "you". Nothing else: no heading, no list, no JSON.
- Start with where you were. Then what you tried and what came of it: what failed again and again (with counts and the tiles or places the digest names), what worked, battles won or lost, items gained or used, people who said something useful.
- Write only what the digest shows. Do not invent names, places, numbers or outcomes, do not give advice and do not guess what to do next.

Example of the form (about a different game):
In the harbour and on the east road you tried three times to reach the tower's west side; each walk was blocked by the gate at (19,24). You won two fights on the road and bought two ropes in the shop."""


RECAP_FINAL = "Write the recap now: one to three sentences, at most 60 words, to the player as \"you\", only what the digest shows."
RECAP_RETRY = "That could not be used ({reason}). Reply with only the recap: one to three plain sentences, to the player as \"you\"."


STORY_CHARACTER = ("The player plays a character it made up for itself (help.character). The entry may let that "
                   "character's ways and tastes show, in the same plain past tense; never invent what it did.")
"""Said in the story prompt, with the sheet, when the trial has a character (WP8.21)."""


def build_story_prompt(
    stretch: Stretch, digest: Digest, previous: Sequence[StoryEntry], *, recent: int = 3,
    character: str | None = None, style: str = "story",
) -> list[dict[str, Any]]:
    """The two chat messages for one stretch: the rules, and the earlier entries plus the digest. With
    ``character`` (the sheet of ``help.character``) the user message begins with it and ``STORY_CHARACTER``.
    ``style="recap"`` (WP8.34, ``harness.core.recap``) asks for a recap the player itself is shown later:
    second person, what was tried and what came of it (``RECAP_RULES``); the earlier recaps are listed the
    same way, and no character is named."""
    if style == "recap":
        parts = []
        shown = list(previous)[-recent:] if recent > 0 else []
        if shown:
            parts.append("## The latest recaps already written (oldest first; do not repeat them)")
            parts += [f"- {e.heading()}: {e.text}" for e in shown]
            parts.append("")
        parts.append(f"## The stretch to recap: {_turns_label(stretch.first_turn, stretch.last_turn)}")
        parts += [digest.text, "", RECAP_FINAL]
        return [{"role": "system", "content": RECAP_RULES}, {"role": "user", "content": "\n".join(parts)}]
    parts: list[str] = []
    if character and character.strip():
        parts += ["## The player's character", character.strip(), STORY_CHARACTER, ""]
    shown = list(previous)[-recent:] if recent > 0 else []
    if shown:
        parts.append("## The latest entries already written (oldest first; do not repeat them)")
        parts += [f"- {e.heading()}: {e.text}" for e in shown]
        parts.append("")
    parts.append(f"## The stretch to write about: {_turns_label(stretch.first_turn, stretch.last_turn)}")
    parts.append(digest.text)
    parts.append("")
    parts.append("Write the entry now: one to four sentences, past tense, third person, only what the digest shows.")
    return [{"role": "system", "content": STORY_RULES}, {"role": "user", "content": "\n".join(parts)}]


def prompt_text(messages: Sequence[dict[str, Any]]) -> str:
    """The messages as one plain text, in the shape the turn log uses."""
    return "=== SYSTEM ===\n" + messages[0]["content"] + "\n\n=== USER ===\n" + messages[1]["content"]


_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")
_LEAD = re.compile(r"^(?:\*\*)?(?:entry|story|summary)(?:\*\*)?\s*:\s*", re.I)


def clean_entry_text(raw: str, truncated: bool = False) -> tuple[str | None, str | None]:
    """``(text, None)`` for a usable reply, else ``(None, reason)``. Layout is flattened to one paragraph;
    a reply cut off by the token cap is cut back to its last whole sentence."""
    text = _FENCE.sub("", raw.strip()).strip()
    text = _LEAD.sub("", text)
    text = _flat(text).lstrip("-* ").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    if not text:
        return None, "empty"
    if text[0] in "{[" and text[-1] in "}]":
        return None, "json"
    if truncated:
        end = max(text.rfind(". "), text.rfind("! "), text.rfind("? "))
        if text[-1] in ".!?":
            pass
        elif end > 20:
            text = text[: end + 1]
        else:
            text = text.rstrip(",;: ") + "…"
    if len(text) < 15:
        return None, "too_short"
    return text, None


@dataclass
class StoryOutcome:
    """What ``write_entry`` made of one stretch."""

    entry: StoryEntry | None
    failure: str | None
    info: dict[str, Any]
    """The call's own record: prompt, raw reply, seeds, tokens, latency. Always filled."""


def _call_numbers(response: Any) -> dict[str, Any]:
    return {
        "finish_reason": getattr(response, "finish_reason", None),
        "latency_s": getattr(response, "latency_s", None),
        "prompt_tokens": getattr(response, "prompt_tokens", None),
        "completion_tokens": getattr(response, "completion_tokens", None),
        "cached_tokens": getattr(response, "cached_tokens", None),
        "cost_usd": getattr(response, "cost_usd", None),   # a hosted model's cost of this call (WP8.41)
    }


def _add(a: int | None, b: int | None) -> int | None:
    return a if b is None else (b if a is None else a + b)


def write_entry(
    model: Any,
    cfg: StoryConfig,
    stretch: Stretch,
    previous: Sequence[StoryEntry],
    *,
    seed_for: Callable[[int], int],
    digest: Digest | None = None,
    character: str | None = None,
    style: str = "story",
) -> StoryOutcome:
    """Ask ``model`` for the entry about ``stretch``. A reply that cannot be used (empty, JSON, a few
    words) is tried once more with the reason; a server error is not retried. Never raises: the
    outcome holds the entry or the reason it failed. ``seed_for(attempt)`` gives each call's seed."""
    digest = digest or build_digest(stretch, cfg.digest_tokens)
    messages = build_story_prompt(stretch, digest, previous, recent=cfg.recent_entries, character=character, style=style)
    info: dict[str, Any] = {
        "prompt": prompt_text(messages),
        "digest_tokens": digest.tokens,
        "digest_level": digest.level,
        "raw": None,
        "thinking": None,
        "truncated": False,
        "invalid_reason": None,
        "attempts": [],
        "seeds": [],
        "calls": [],
        "latency_s": None,
        "prompt_tokens": None,
        "completion_tokens": None,
    }
    latency = 0.0
    answered = False
    failure: str | None = None
    text: str | None = None
    for attempt in range(2):
        seed = seed_for(attempt)
        info["seeds"].append(seed)
        try:
            response = model.complete(messages, seed=seed, schema=None, max_tokens=cfg.max_tokens)
        except ModelError as exc:
            info["calls"].append({"error": exc.as_record()})
            failure = f"model_error:{exc.kind}"
            break
        except Exception as exc:  # a story call must never end a trial
            info["calls"].append({"error": f"{type(exc).__name__}: {exc}"})
            failure = f"error:{type(exc).__name__}"
            break
        answered = True
        latency += float(response.latency_s or 0.0)
        info["prompt_tokens"] = _add(info["prompt_tokens"], response.prompt_tokens)
        info["completion_tokens"] = _add(info["completion_tokens"], response.completion_tokens)
        info["calls"].append(_call_numbers(response))
        info["raw"], info["thinking"], info["truncated"] = response.text, response.thinking or None, response.truncated
        text, reason = clean_entry_text(response.text, response.truncated)
        info["invalid_reason"] = reason
        if text is not None:
            failure = None
            break
        failure = reason
        if attempt == 0:
            info["attempts"].append({"raw": response.text, "invalid_reason": reason, "truncated": response.truncated})
            messages = [
                *messages,
                {"role": "assistant", "content": response.text or "(empty reply)"},
                {"role": "user", "content": RECAP_RETRY.format(reason=reason) if style == "recap" else
                 f"That could not be used ({reason}). Reply with only the entry: one to four plain sentences about this stretch."},
            ]
    if answered:
        info["latency_s"] = latency
    if text is None:
        return StoryOutcome(None, failure or "no reply", info)
    entry = StoryEntry(stretch.first_turn, stretch.last_turn, digest.places, text, _now_iso(), call=info)
    return StoryOutcome(entry, None, info)


# --------------------------------------------------------------------------
# The live side
# --------------------------------------------------------------------------


class StoryKeeper:
    """The story of one trial while it runs: cuts turn records into stretches, holds the stretches
    waiting for a call, and keeps ``story.md`` and ``story.jsonl`` in the trial folder.

    The loop calls ``add_record`` for every turn record it logs, ``next_due`` at a safe moment
    between turns, ``add_entry`` / ``add_failure`` with what the call came to, and ``state`` when it
    writes a checkpoint (the story then comes along when the run is resumed with its memory)."""

    def __init__(self, cfg: StoryConfig, trial_dir: Path | str):
        self.cfg = cfg
        self.dir = Path(trial_dir)
        self.tracker = StoryTracker(cfg.interval_turns)
        self.entries: list[StoryEntry] = []
        self.due: list[Stretch] = []
        self.failures = 0

    @property
    def md_path(self) -> Path:
        return self.dir / STORY_FILE

    @property
    def data_path(self) -> Path:
        return self.dir / STORY_DATA_FILE

    # --- feeding ----------------------------------------------------------

    def add_record(self, record: TurnRecord) -> None:
        try:
            stretch = self.tracker.add(beat_from_record(record))
        except Exception:  # the story is a nicety: a record it cannot read never touches the trial
            return
        if stretch is not None:
            self.due.append(stretch)

    def next_due(self) -> Stretch | None:
        return self.due.pop(0) if self.due else None

    def take_final(self) -> Stretch | None:
        """At the end of a trial: the stretch still open, when it has enough turns to say something."""
        open_ = sum(len(s.beats) for s in self.due) + len(self.tracker.beats)
        if open_ < MIN_FINAL_TURNS:
            return None
        while self.due:  # stretches that closed but were never written join the open one
            self.tracker.put_back(self.due.pop())
        return self.tracker.take_open()

    # --- results ----------------------------------------------------------

    def add_entry(self, entry: StoryEntry) -> None:
        self.entries.append(entry)
        with open(self.data_path, "ab") as fh:
            fh.write((json.dumps(entry.to_json(), ensure_ascii=False) + "\n").encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        self._write_md()

    def add_failure(self, stretch: Stretch, reason: str, info: dict[str, Any]) -> None:
        """The call failed: log it, and put the turns back so the next entry covers them too."""
        self.failures += 1
        line = {"v": SCHEMA_VERSION, "kind": "failed", "first_turn": stretch.first_turn, "last_turn": stretch.last_turn,
                "reason": reason, "at": _now_iso(), "call": info}
        with open(self.data_path, "ab") as fh:
            fh.write((json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        later = list(self.due)
        self.due = []
        self.tracker.put_back(Stretch([b for s in [stretch, *later] for b in s.beats], stretch.goals_before, stretch.team_before)
                              if later else stretch)

    def _write_md(self) -> None:
        _atomic_write(self.md_path, format_story(self.entries))

    # --- carrying it across a resume -------------------------------------

    def state(self) -> dict[str, Any]:
        """The entries so far (without the call logs) and every turn not yet in an entry."""
        pending = list(self.due)
        beats = [b for s in pending for b in s.beats] + list(self.tracker.beats)
        goals = pending[0].goals_before if pending else self.tracker.goals_start
        team = pending[0].team_before if pending else self.tracker.team_start
        return {
            "v": SCHEMA_VERSION,
            "entries": [e.to_json(with_call=False) for e in self.entries],
            "open": [b.to_json() for b in beats],
            "goals_start": goals,
            "team_start": team,
        }

    def save_state(self, path: Path) -> None:
        _atomic_write(path, json.dumps(self.state(), ensure_ascii=False))

    def load_carried(self, path: Path, *, up_to_turn: int | None = None) -> int:
        """Start from the story saved beside a checkpoint: its entries are written to this trial's
        files (marked as carried) and its open turns become the open stretch. Returns the entries
        carried; a missing or unreadable file carries nothing."""
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0
        if not isinstance(data, dict):
            return 0
        entries = [e for e in (StoryEntry.from_json(x) for x in data.get("entries") or []) if e is not None]
        if up_to_turn is not None:
            entries = [e for e in entries if e.last_turn <= up_to_turn]
        beats = [b for b in (Beat.from_json(x) for x in data.get("open") or []) if b is not None]
        for e in entries:
            e.carried = True
            e.call = {k: v for k, v in (e.call or {}).items() if k not in ("prompt", "raw", "thinking", "attempts")} or None
        self.entries = entries
        with open(self.data_path, "ab") as fh:
            for e in entries:
                fh.write((json.dumps(e.to_json(), ensure_ascii=False) + "\n").encode("utf-8"))
        self._write_md()
        goals = data.get("goals_start") if isinstance(data.get("goals_start"), list) else None
        team = data.get("team_start") if isinstance(data.get("team_start"), list) else None
        self.tracker.reset_to(beats, goals, team)
        return len(entries)


# --------------------------------------------------------------------------
# From the log
# --------------------------------------------------------------------------


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _resumed_from(trial_dir: Path) -> dict[str, Any] | None:
    for path, key in ((trial_dir / "trial.json", "resumed_from"), (trial_dir / "start" / "source.json", None), (trial_dir.parent / "run.json", "resumed_from")):
        data = _read_json(path)
        info = data.get(key) if isinstance(data, dict) and key else data
        if isinstance(info, dict) and info.get("turn") is not None:
            return info
    return None


def follow_chain(trial_dir: Path | str) -> tuple[list[tuple[Path, int | None]], list[str]]:
    """The trial and the trials it was resumed from, oldest first, as ``(folder, last turn to use)``
    (None: all of it). A link whose run folder is gone ends the chain with a note."""
    trial_dir = Path(trial_dir)
    chain: list[tuple[Path, int | None]] = [(trial_dir, None)]
    notes: list[str] = []
    seen = {trial_dir.resolve()}
    current = trial_dir
    while True:
        info = _resumed_from(current)
        if info is None:
            break
        run, trial, turn = info.get("run"), info.get("trial"), info.get("turn")
        if not run or not trial or not isinstance(turn, int):
            notes.append(f"{current.parent.name}/{current.name} was resumed from a save that does not name its run; the story starts at turn {turn + 1 if isinstance(turn, int) else '?'}")
            break
        earlier = current.parent.parent / str(run) / str(trial)
        if not (earlier / "turns.jsonl").is_file() or earlier.resolve() in seen:
            notes.append(f"the earlier run {run}/{trial} (turns up to {turn}) is gone; the story starts at turn {turn + 1}")
            break
        seen.add(earlier.resolve())
        chain.insert(0, (earlier, turn))
        current = earlier
    return chain, notes


def collect_beats(trial_dir: Path | str) -> tuple[list[Beat], list[str], dict[str, Any]]:
    """The beats of a trial and of the runs it was resumed from (see ``follow_chain``), in turn
    order, plus notes and ``{"seed", "finished", "trials"}``."""
    chain, notes = follow_chain(trial_dir)
    beats: list[Beat] = []
    meta: dict[str, Any] = {"seed": 0, "finished": False, "trials": [str(p) for p, _ in chain]}
    for path, limit in chain:
        data = read_trial(path)
        if data.torn_tail:
            notes.append(f"{path.parent.name}/{path.name}: the last line of turns.jsonl is torn and was left out")
        last = beats[-1].turn if beats else 0
        for r in data.records:
            if (limit is not None and r.turn > limit) or r.turn <= last:
                continue
            beats.append(beat_from_record(r))
        if isinstance(data.trial, dict):
            meta["seed"] = int(data.trial.get("seed") or meta["seed"])
        meta["finished"] = data.finished
    return beats, notes, meta


def read_story_chain(trial_dir: Path | str) -> list[StoryEntry]:
    """The story of a trial as written during its runs, with the entries of the runs it was
    resumed from in front (an entry carried into a later run is shown once)."""
    chain, _ = follow_chain(trial_dir)
    by_span: dict[tuple[int, int], StoryEntry] = {}
    for path, limit in chain:
        for e in read_story(path):
            if limit is None or e.last_turn <= limit:
                by_span[(e.first_turn, e.last_turn)] = e
    return sorted(by_span.values(), key=lambda e: (e.first_turn, e.last_turn))


def cut_stretches(beats: Sequence[Beat], interval: int, *, include_open: bool = False) -> list[Stretch]:
    """The stretches ``beats`` make: closed ones, and with ``include_open`` the last partial one
    too (when it has at least ``MIN_FINAL_TURNS`` turns, or any milestone)."""
    tracker = StoryTracker(interval)
    out: list[Stretch] = []
    for b in beats:
        stretch = tracker.add(b)
        if stretch is not None:
            out.append(stretch)
    if include_open and len(tracker.beats) >= MIN_FINAL_TURNS:
        out.append(tracker.take_open())  # type: ignore[arg-type]
    return out


def rebuild_story(
    beats: Sequence[Beat],
    model: Any,
    cfg: StoryConfig,
    *,
    seed_for: Callable[[int, int], int],
    include_open: bool = False,
    on_entry: Callable[[StoryEntry], None] | None = None,
    on_failure: Callable[[Stretch, str], None] | None = None,
) -> list[StoryEntry]:
    """Write the story of ``beats`` from the log: cut them into stretches the way a live run would, and
    ask ``model`` for each entry in turn (each sees the latest entries before it). ``seed_for(last_turn,
    attempt)`` gives a call's seed. A stretch whose call fails is folded into the next one, as live."""
    entries: list[StoryEntry] = []
    carry: list[Beat] = []
    carry_goals: list[str] | None = None
    carry_team: list[list[Any]] | None = None
    stretches = cut_stretches(beats, cfg.interval_turns, include_open=include_open)
    for stretch in stretches:
        if carry:
            stretch = Stretch(carry + stretch.beats, carry_goals, carry_team)
        outcome = write_entry(
            model, cfg, stretch, entries, seed_for=lambda attempt, last=stretch.last_turn: seed_for(last, attempt)
        )
        if outcome.entry is None:
            if on_failure is not None:
                on_failure(stretch, outcome.failure or "no reply")
            carry, carry_goals, carry_team = list(stretch.beats), stretch.goals_before, stretch.team_before
            continue
        carry = []
        entries.append(outcome.entry)
        if on_entry is not None:
            on_entry(outcome.entry)
    return entries


def keep_aside(path: Path) -> Path | None:
    """Move an existing file out of the way (``story.md`` to ``story.old-1.md``, the next free number); the new
    name, or None when there was nothing there. Nothing in a run folder is ever overwritten."""
    if not path.exists():
        return None
    n = 1
    while True:
        target = path.with_name(f"{path.stem}.old-{n}{path.suffix}")
        if not target.exists():
            os.replace(path, target)
            return target
        n += 1


def write_story_files(folder: Path, entries: Sequence[StoryEntry], title: str | None = "The story of this run") -> list[Path]:
    """``story.md`` and ``story.jsonl`` for ``entries`` in ``folder`` (created if needed); files already
    there are kept aside first."""
    folder.mkdir(parents=True, exist_ok=True)
    for name in (STORY_FILE, STORY_DATA_FILE):
        keep_aside(folder / name)
    (folder / STORY_DATA_FILE).write_text(
        "".join(json.dumps(e.to_json(), ensure_ascii=False) + "\n" for e in entries), encoding="utf-8"
    )
    _atomic_write(folder / STORY_FILE, format_story(entries, title))
    return [folder / STORY_FILE, folder / STORY_DATA_FILE]
