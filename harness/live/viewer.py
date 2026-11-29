"""A viewer for a finished (or crashed) trial: the same window layout, one turn at a time.

It reads ``turns.jsonl``, ``frames/`` and ``trial.json`` from a trial folder through
``harness.core.runlog``. Each turn shows the picture the model was given, its reasoning,
its actions, its note, the feedback and the facts the harness read.

``TrialView`` and ``ViewerWindow`` need no display (tests draw them on an offscreen
surface); ``run_viewer`` opens the real window.
"""
from __future__ import annotations

import collections
import json
import time
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Any

import pygame

from harness.core.memory import Change
from harness.core.runlog import TurnRecord, read_trial
from harness.live.render import GAME_H, GAME_W, VIEWER_HELP_LINES, WINDOW_SIZE, LogScroll, Painter
from harness.live.state import MAX_LOG_ENTRIES, MAX_TURN_LINES, PanelState, ThoughtEntry, TurnLine

PLAY_INTERVAL_S = 1.0
BAR_TEXT = "Left/Right turn   PgUp/PgDn x10   Space play   number+Enter jump   F1 help"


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
    return ", ".join(p.button.value if p.count == 1 else f"{p.button.value} x{p.count}" for p in record.actions)


def _reasoning(record: TurnRecord) -> str:
    try:
        data = json.loads(record.reply_raw)
        if isinstance(data, dict) and isinstance(data.get("reasoning"), str):
            return data["reasoning"]
    except ValueError:
        pass
    return record.reply_raw


def _comment(record: TurnRecord) -> str:
    """The comment the model made on this turn, as kept (after any cut), or ""."""
    info = record.extra.get("comment")
    text = info.get("text") if isinstance(info, dict) else None
    return text if isinstance(text, str) else ""


def _change_lines(changes: Any) -> list[str]:
    """Plain lines for the knowledge-base changes a record holds (``Change.to_json`` dicts)."""
    lines: list[str] = []
    for c in changes if isinstance(changes, list) else []:
        try:
            lines.append(Change(**c).line())
        except (TypeError, ValueError):
            lines.append(str(c))
    return lines


def _turn_entry(r: TurnRecord) -> ThoughtEntry:
    """The thought-log entry for one recorded turn."""
    e = ThoughtEntry(r.turn, pending=False)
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
        self.n = self.trial.get("trial") or _trial_number(self.dir)
        milestones = self.trial.get("milestones")
        if not isinstance(milestones, dict):
            milestones = {}
            for r in self.records:
                for name in r.milestones_new:
                    milestones.setdefault(name, r.turn)
        self.milestones: dict[str, int] = milestones
        self._lines = [
            TurnLine(r.turn, "(skipped)" if r.skipped else describe_actions(r) or "-", r.feedback, r.skipped, r.stop_event)
            for r in self.records
        ]
        self.turn_numbers = [r.turn for r in self.records]
        # the thought log: one entry per turn, and one after it for a reflection made then
        self._entries: list[ThoughtEntry] = []
        self._entries_through: list[int] = []  # how many entries are in the log at each turn
        for r in self.records:
            self._entries.append(_turn_entry(r))
            reflection = _reflection_entry(r)
            if reflection is not None:
                self._entries.append(reflection)
            self._entries_through.append(len(self._entries))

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

        invalid_first = r.attempts[0].invalid_reason if r.attempts else None
        if r.skipped:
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
        s.memory_title = "Notes so far"
        s.memory = [f"t{x.turn}: {x.note}" for x in self.records[: index + 1] if x.note][-12:]
        s.turns = collections.deque(self._lines[max(0, index + 1 - MAX_TURN_LINES): index + 1], maxlen=MAX_TURN_LINES)
        end = self._entries_through[index]
        s.log = collections.deque(self._entries[max(0, end - MAX_LOG_ENTRIES): end], maxlen=MAX_LOG_ENTRIES)
        s.ended = None
        return s

    def index_of_turn(self, turn: int) -> int:
        """The index of the turn numbered ``turn``, or of the nearest one."""
        return min(range(len(self.records)), key=lambda i: abs(self.turn_numbers[i] - turn))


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
        self.scroll = LogScroll()
        self._played_at = 0.0
        self._pictures: collections.OrderedDict[int, pygame.Surface | None] = collections.OrderedDict()
        self.dirty = True

    def goto(self, index: int) -> None:
        index = max(0, min(len(self.view) - 1, index))
        if index != self.index:
            self.scroll.to_bottom()  # the chosen turn is the last in the log: show it
        self.index = index
        self.dirty = True

    def handle_wheel(self, dy: int) -> None:
        """The mouse wheel scrolls the thought log back (up) or forward, three lines a notch."""
        self.dirty = True
        self.scroll.scroll(3 * dy)

    def handle_key(self, key: int, now: float | None = None) -> bool:
        """React to a key. True means close the window."""
        self.dirty = True
        digits = {getattr(pygame, f"K_{d}"): str(d) for d in range(10)}
        digits.update({getattr(pygame, f"K_KP{d}"): str(d) for d in range(10)})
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
            else:
                return True
        elif key == pygame.K_UP:
            self.scroll.scroll(3)
        elif key == pygame.K_DOWN:
            self.scroll.scroll(-3)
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

    def _picture(self, index: int) -> pygame.Surface | None:
        if index not in self._pictures:
            try:
                small = pygame.image.load(str(self.view.frame_path(index)))
                self._pictures[index] = pygame.transform.scale(small, (GAME_W, GAME_H))
            except (pygame.error, FileNotFoundError):
                self._pictures[index] = None
            while len(self._pictures) > 24:
                self._pictures.popitem(last=False)
        return self._pictures[index]

    def draw(self, surface: pygame.Surface, now: float | None = None) -> None:
        state = self.view.state_at(self.index)
        if self.playing:
            state.status = "playing: " + state.status
        bar = f"go to turn: {self.typed}_   (Enter to go, Esc to cancel)" if self.typed else BAR_TEXT
        self.painter.draw(
            surface,
            state,
            self._picture(self.index),
            now=now,
            selected_turn=state.turn,
            bar=bar,
            help_lines=VIEWER_HELP_LINES if self.show_help else None,
            scroll=self.scroll,
        )
        self.dirty = False


def run_viewer(trial_dir: Path | str) -> None:
    """Open the viewer window and run it until it is closed."""
    view = TrialView(trial_dir)
    pygame.display.init()
    screen = pygame.display.set_mode(WINDOW_SIZE)
    pygame.display.set_caption(f"Viewing {view.dir.parent.name}/{view.dir.name}")
    window = ViewerWindow(view)
    clock = pygame.time.Clock()
    try:
        while True:
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    return
                if event.type == pygame.MOUSEWHEEL:
                    window.handle_wheel(event.y)
                if event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_q and event.mod & pygame.KMOD_CTRL or window.handle_key(event.key):
                        return
            window.tick(time.monotonic())
            if window.dirty:
                window.draw(screen, time.monotonic())
                pygame.display.flip()
            clock.tick(30)
    finally:
        pygame.quit()
