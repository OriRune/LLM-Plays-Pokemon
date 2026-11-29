"""What the watch window knows, built from the loop's events (live) or from a turn record (viewer).

No pygame here: this is plain data and can be tested without a display. The renderer in
``harness.live.render`` draws a ``PanelState``.

Events the loop sends are listed in ``harness.core.loop.Observer``. Events this module
does not know are ignored, so the loop can add new ones without breaking the window.
"""
from __future__ import annotations

import collections
import time
from dataclasses import dataclass, field
from typing import Any, Deque

from harness.live.stream import StreamBuffer

MAX_TURN_LINES = 400
MAX_MEMORY_LINES = 40
MAX_LOG_ENTRIES = 300


@dataclass
class TurnLine:
    turn: int
    actions: str
    result: str
    skipped: bool = False
    stop_event: str | None = None


@dataclass(eq=False)
class ThoughtEntry:
    """One turn's (or one reflection's) place in the thought log: what the model thought,
    what it pressed, what came of it. It fills in as the run goes on."""

    turn: int
    kind: str = "turn"  # "turn", or "reflection" for a look back after ``turn``
    trigger: str = ""  # why a reflection was made
    thinking: str = ""
    comment: str = ""  # the model's own remark for the people watching (commentary switch)
    reasoning: str = ""
    actions: str = ""
    note: str | None = None
    changes: list[str] = field(default_factory=list)  # notes, goals and memory written
    result: str = ""
    stop_event: str | None = None
    skipped: bool = False
    pending: bool = True  # no result yet: the entry is still being filled in
    latency_s: float | None = None
    problems: list[str] = field(default_factory=list)  # unusable replies and model errors
    invalid_raw: str | None = None
    stream: StreamBuffer | None = None  # present while a reply is being written
    rev: int = 0  # bumped on every change, so drawing can cache what it laid out

    def touch(self) -> None:
        self.rev += 1


@dataclass
class PanelState:
    """Everything the right-hand panel and the turn list show."""

    # header
    model: str = ""
    scenario: str = ""
    preset: str = ""
    trial: int = 1
    trials: int | None = None
    turn: int = 0
    budget: int | None = None
    elapsed_s: float | None = None
    milestones: list[str] = field(default_factory=list)
    speed: float | None = None
    mode_label: str = ""  # "live", "viewing", ...

    # the model (reasoning, actions, note and thinking mirror the latest reply; the log keeps them all)
    status: str = "waiting for the run to start"
    status_kind: str = "idle"  # idle | thinking | pressing | invalid | error | done
    status_since: float | None = None  # monotonic time the status began, for a running timer
    goals: list[str] = field(default_factory=list)
    comment: str = ""
    reasoning: str = ""
    actions: str = ""
    note: str | None = None
    thinking: str | None = None
    invalid_reason: str | None = None
    invalid_raw: str | None = None
    held: list[str] = field(default_factory=list)

    # the last result
    feedback: str | None = None
    stop_event: str | None = None
    skipped: bool = False

    # what the harness reads from the game
    mode: str = ""
    location: str = ""
    dialog_text: str | None = None
    stuck_level: int = 0
    nudge: str | None = None
    hint: str | None = None

    # memory
    memory_title: str = "Memory"
    memory: list[str] = field(default_factory=list)

    turns: Deque[TurnLine] = field(default_factory=lambda: collections.deque(maxlen=MAX_TURN_LINES))
    log: Deque[ThoughtEntry] = field(default_factory=lambda: collections.deque(maxlen=MAX_LOG_ENTRIES))

    # run control
    paused: bool = False  # the person asked for a pause
    blocked: bool = False  # the run has actually stopped for it
    ended: str | None = None  # a line about how the run ended
    report: str | None = None

    def status_line(self, now: float | None = None) -> str:
        if self.status_since is not None and self.status_kind == "thinking":
            now = time.monotonic() if now is None else now
            return f"{self.status} {max(0.0, now - self.status_since):.1f} s"
        return self.status


class LiveState(PanelState):
    """A ``PanelState`` that follows a run by applying the loop's events."""

    def __init__(self) -> None:
        super().__init__(mode_label="live")
        self._trial_started: float | None = None
        self._pending_actions = ""
        self._pending_skipped = False
        self._current: ThoughtEntry | None = None  # the log entry the model is working on
        self.streaming = False  # the run reads replies as a stream, so the window will get deltas

    # ----------------------------------------------------------- dispatch

    def apply(self, name: str, data: dict[str, Any], now: float | None = None) -> None:
        handler = getattr(self, f"_on_{name}", None)
        if handler is None:
            return  # an event this window does not know
        now = time.monotonic() if now is None else now
        handler(data if isinstance(data, dict) else {}, now)

    def apply_hello(self, hello: dict[str, Any]) -> None:
        self.model = str(hello.get("model") or "")
        self.preset = str(hello.get("preset") or "")
        self.scenario = str(hello.get("scenario") or "")
        self.trials = hello.get("trials")
        self.speed = hello.get("speed")
        self.streaming = bool(hello.get("stream"))

    def tick(self, now: float | None = None) -> None:
        """Refresh the running clock."""
        now = time.monotonic() if now is None else now
        if self._trial_started is not None and self.ended is None:
            self.elapsed_s = max(0.0, now - self._trial_started)

    # ------------------------------------------------------------- events

    def _on_trial_start(self, d: dict[str, Any], now: float) -> None:
        trial = d.get("trial")
        if isinstance(trial, int):
            self.trial = trial
        self.scenario = str(d.get("scenario") or self.scenario)
        self.budget = d.get("budget_turns")
        self.milestones = list(d.get("milestones") or [])
        self.turn = 0
        self.turns.clear()
        self.log.clear()
        self._current = None
        self.memory.clear()
        self.ended = None
        self.report = None
        self.feedback = self.stop_event = None
        self.reasoning = self.actions = self.comment = ""
        self.note = self.thinking = None
        self.goals = []
        self.invalid_reason = self.invalid_raw = None
        self._trial_started = now
        self.elapsed_s = 0.0
        self._set_status("starting the trial", "idle", now)

    def _on_turn_start(self, d: dict[str, Any], now: float) -> None:
        self.turn = int(d.get("turn") or self.turn + 1)
        self.mode = str(d.get("mode") or "")
        self.location = str(d.get("location") or "")
        self.dialog_text = d.get("dialog_text") or None
        self.stuck_level = int(d.get("stuck_level") or 0)
        self.nudge = d.get("nudge") or None
        self.hint = d.get("hint") or None
        if "goals" in d:
            self.goals = [str(g) for g in (d.get("goals") or [])]
        # The last turn's reasoning, actions and note stay on screen while the model
        # works on this turn: a turn's presses take a second or two, far too short to
        # read the thought. They are replaced when the new reply arrives.
        self.invalid_reason = self.invalid_raw = None
        self._pending_actions = ""
        self._pending_skipped = False
        self.held = []
        self._new_entry(ThoughtEntry(self.turn))
        self._set_status(self._waiting_text(0), "thinking", now)

    def _on_model_call(self, d: dict[str, Any], now: float) -> None:
        attempt = int(d.get("attempt") or 0)
        entry = self._current
        if entry is not None:
            entry.stream = None  # a second try starts a fresh reply
            entry.touch()
        if entry is not None and entry.kind == "reflection":
            self._set_status(f"thinking back: {entry.trigger}", "thinking", now)
        else:
            self._set_status(self._waiting_text(attempt), "thinking", now)

    def apply_delta(self, kind: str, text: str, now: float | None = None) -> None:
        """A piece of the reply the model is writing (``kind`` is ``"thinking"`` or ``"text"``)."""
        entry = self._current
        if entry is None or not isinstance(text, str) or not text:
            return
        if entry.stream is None:
            entry.stream = StreamBuffer()
        entry.stream.feed("thinking" if kind == "thinking" else "text", text)
        entry.touch()
        if self.status_kind == "thinking":  # the timer keeps running from the start of the call
            word = "thinking…" if kind == "thinking" else "writing…"
            self.status = ("looking back: " + word) if entry.kind == "reflection" else word

    def _waiting_text(self, attempt: int) -> str:
        if self.streaming:
            return "reading the prompt again…" if attempt else "reading the prompt…"
        return "asking again…" if attempt else "thinking…"

    def _on_reply(self, d: dict[str, Any], now: float) -> None:
        self.thinking = d.get("thinking") or None
        reason = d.get("invalid_reason")
        entry = self._current
        if entry is not None and entry.kind == "turn":
            entry.stream = None
            entry.thinking = str(d.get("thinking") or "")
            latency = d.get("latency_s")
            entry.latency_s = latency if isinstance(latency, (int, float)) else None
            if reason:
                entry.problems.append(f"reply {int(d.get('attempt') or 0) + 1} could not be used: {reason}")
                entry.invalid_raw = str(d.get("raw") or "")
                entry.reasoning = entry.actions = entry.comment = ""
                entry.note = None
            else:
                entry.invalid_raw = None
                entry.comment = str(d.get("comment") or "")
                entry.reasoning = str(d.get("reasoning") or "")
                entry.actions = str(d.get("actions") or "")
                entry.note = d.get("note") or None
            entry.touch()
        if reason:
            self.invalid_reason = str(reason)
            self.invalid_raw = str(d.get("raw") or "")
            self.reasoning = self.actions = self.comment = ""
            self.note = None
            if d.get("attempt"):
                self._pending_skipped = True
                self._set_status(f"invalid reply: {reason}; turn skipped", "invalid", now)
            else:
                self._set_status(f"invalid reply: {reason}, asking again", "invalid", now)
            return
        self.invalid_reason = self.invalid_raw = None
        self.comment = str(d.get("comment") or "")
        self.reasoning = str(d.get("reasoning") or "")
        self.actions = str(d.get("actions") or "")
        self.note = d.get("note") or None
        self._pending_actions = self.actions
        self._set_status("pressing buttons", "pressing", now)

    def _on_model_error(self, d: dict[str, Any], now: float) -> None:
        self._pending_skipped = True
        if self._current is not None:
            self._current.problems.append(f"model error ({d.get('kind')}): {d.get('message')}")
            self._finish_stream(self._current)
            self._current.touch()
        self._set_status(f"model error ({d.get('kind')}): {d.get('message')}", "error", now)

    def _on_turn_end(self, d: dict[str, Any], now: float) -> None:
        turn = int(d.get("turn") or self.turn)
        skipped = bool(d.get("skipped"))
        self.skipped = skipped
        self.feedback = d.get("feedback") or None
        self.stop_event = d.get("stop_event") or None
        self.milestones = list(d.get("milestones") or self.milestones)
        self.held = []
        actions = "(skipped)" if skipped else (self._pending_actions or "-")
        self.turns.append(TurnLine(turn, actions, self.feedback or "", skipped, self.stop_event))
        entry = self._current
        if entry is not None and entry.kind == "turn" and entry.turn == turn:
            entry.result = self.feedback or ("(turn skipped)" if skipped else "")
            entry.stop_event, entry.skipped, entry.pending = self.stop_event, skipped, False
            self._finish_stream(entry)
            entry.touch()
        for name in d.get("milestones_new") or []:
            self.memory.append(f"milestone reached: {name}")
        self._set_status("turn done", "idle", now)

    def _on_trial_end(self, d: dict[str, Any], now: float) -> None:
        text = f"trial ended: {d.get('end_reason')} after {d.get('turns')} turns"
        if d.get("error"):
            text += f" ({d['error']})"
        self.ended = text
        self.paused = self.blocked = False
        self._set_status(text, "done", now)

    # knowledge-base events (sent by the loop when the knowledge base is on)

    def _on_knowledge(self, d: dict[str, Any], now: float) -> None:
        entry = self._current
        for line in d.get("changes") or []:
            self._remember(f"t{d.get('turn', '?')}: {line}")
            if entry is not None and entry.kind == "turn" and entry.turn == d.get("turn"):
                entry.changes.append(str(line))
                entry.touch()

    def _on_reflection_call(self, d: dict[str, Any], now: float) -> None:
        trigger = str(d.get("trigger") or "")
        self._new_entry(ThoughtEntry(int(d.get("turn") or self.turn), kind="reflection", trigger=trigger))
        self._set_status(f"thinking back: {trigger}", "thinking", now)

    def _on_reflection(self, d: dict[str, Any], now: float) -> None:
        turn = d.get("turn", "?")
        entry = self._current
        if entry is not None and entry.kind == "reflection":
            self._finish_stream(entry)
            entry.pending = False
            latency = d.get("latency_s")
            entry.latency_s = latency if isinstance(latency, (int, float)) else None
            entry.reasoning = str(d.get("reasoning") or "")
            entry.changes = [str(c) for c in d.get("changes") or []]
            if d.get("invalid_reason"):
                entry.problems.append(f"the look back could not be used: {d['invalid_reason']}")
            entry.touch()
        if d.get("invalid_reason"):
            self._remember(f"t{turn}: looking back ({d.get('trigger')}) gave an unusable reply: {d['invalid_reason']}")
        else:
            if d.get("reasoning"):
                self._remember(f"t{turn}: looking back ({d.get('trigger')}): {d['reasoning']}")
            for line in d.get("changes") or []:
                self._remember(f"t{turn}: {line}")
        self._set_status("looked back over what happened", "idle", now)

    # ------------------------------------------------------------- helpers

    def _new_entry(self, entry: ThoughtEntry) -> None:
        if self._current is not None:
            self._current.pending = False
            self._finish_stream(self._current)
            self._current.touch()
        self.log.append(entry)
        self._current = entry

    def _finish_stream(self, entry: ThoughtEntry) -> None:
        """The call is over: keep the thinking that streamed in (a reflection's final event does
        not carry it), drop the half-written reply."""
        if entry.stream is not None:
            view = entry.stream.view()
            if view.thinking and not entry.thinking:
                entry.thinking = view.thinking
            entry.stream = None
            entry.touch()

    def _remember(self, line: str) -> None:
        self.memory.append(str(line))
        del self.memory[:-MAX_MEMORY_LINES]

    def _set_status(self, text: str, kind: str, now: float) -> None:
        self.status, self.status_kind, self.status_since = text, kind, now
