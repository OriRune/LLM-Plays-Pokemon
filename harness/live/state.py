"""What the watch window knows, built from the loop's events (live) or from a turn record (viewer).

No pygame here: this is plain data and can be tested without a display. The renderer in
``harness.live.render`` draws a ``PanelState``.

Events the loop sends are listed in ``harness.core.loop.Observer``. Events this module
does not know are ignored, so the loop can add new ones without breaking the window.
"""
from __future__ import annotations

import collections
import dataclasses
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Deque

from harness.core.interfaces import TeamMember
from harness.core.memory import aside_text
from harness.core.operator import write_command
from harness.core.story import StoryEntry, read_story
from harness.live.stream import StreamBuffer

MAX_TURN_LINES = 400
MAX_MEMORY_LINES = 40
MAX_LOG_ENTRIES = 300
MAX_MEMORY_CHANGES = 200
MAX_DIALOGUE_BOXES = 60  # boxes of the conversation on screen kept (a long battle drops its oldest)
MAX_TEXT_SEEN = 3000  # boxes kept in the detail view's record of the trial's text


def members_from_json(value: Any) -> tuple[TeamMember, ...]:
    """Team members from the dicts a ``turn_start`` event or a turn record holds; anything odd is skipped."""
    out: list[TeamMember] = []
    for d in value if isinstance(value, (list, tuple)) else []:
        if not isinstance(d, dict):
            continue
        try:
            status = d.get("status") or ()
            out.append(TeamMember(
                name=str(d.get("name") or "?"), level=int(d.get("level") or 0), hp=int(d.get("hp") or 0),
                hp_max=int(d.get("hp_max") or 0), status=tuple(str(x) for x in status),
                fainted=bool(d.get("fainted")), icon_key=str(d["icon_key"]) if d.get("icon_key") is not None else None))
        except (TypeError, ValueError):
            continue
    return tuple(out)


def join_box(boxes: list[str], text: str) -> bool:
    """Add a text box to a conversation (``boxes``, oldest first). A box that scrolled on from the
    last one (its first line is the last one's last line) is joined to it, without that line twice;
    the same box again adds nothing. Returns whether anything changed."""
    if not text:
        return False
    if boxes:
        last = boxes[-1]
        if text == last:
            return False
        lines = text.split("\n")
        if len(lines) > 1 and lines[0] == last.split("\n")[-1]:
            boxes[-1] = last + "\n" + "\n".join(lines[1:])
            return True
    boxes.append(text)
    return True


@dataclass
class TextSeen:
    """A box in the record of the text seen in a trial: the turn it was shown in, its text (a box
    that scrolled on is joined to the one before), and whether it began a conversation."""

    turn: int | None
    text: str
    new: bool = False


def add_text_seen(record: "Deque[TextSeen] | list[TextSeen]", turn: int | None, text: str, new: bool) -> None:
    """Add a box to the record, joining it to the last entry as ``join_box`` does within a conversation."""
    if not new and record:
        last = record[-1]
        joined = [last.text]
        if not join_box(joined, text):
            return
        if len(joined) == 1:
            record[-1] = TextSeen(last.turn, joined[0], last.new)  # a new entry: one handed out earlier stays as it was
            return
    record.append(TextSeen(turn, text, new or not record))


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


@dataclass
class ModelStats:
    """What the model calls so far add up to: tokens, speeds, time and problems.

    Speeds are the server's own when it reports timings (llama.cpp names ``prompt_n``,
    ``prompt_ms``, ``predicted_n``, ``predicted_ms``, or ``*_per_second``); otherwise they are
    worked out from a streamed reply's time to first token (reading) and the time after it
    (writing), or from the whole call (a rough guess), and shown with a ``~``."""

    calls: int = 0
    turns: int = 0  # turns that made at least one call
    invalid: int = 0  # replies that could not be used (including cut-off ones)
    truncated: int = 0  # of those, replies cut off by the output limit
    failed: int = 0  # calls that failed (server unreachable, timeout, ...)
    total_in: int = 0
    total_out: int = 0
    last_in: int | None = None  # the last call's prompt, in tokens
    last_out: int | None = None
    last_cached: int | None = None
    turn_in: int = 0  # the last turn's calls added up
    turn_out: int = 0
    latency_total: float = 0.0
    ttft_sum: float = 0.0
    ttft_n: int = 0
    read_server: tuple[float, float] = (0.0, 0.0)  # tokens, seconds
    read_guess: tuple[float, float] = (0.0, 0.0)
    write_server: tuple[float, float] = (0.0, 0.0)
    write_guess: tuple[float, float] = (0.0, 0.0)
    write_rough: tuple[float, float] = (0.0, 0.0)  # whole call, reading included: only when nothing better
    turn_number: int | None = None

    def _begin(self, turn: int | None) -> None:
        if turn is None or turn != self.turn_number:
            self.turn_number = turn
            self.turns += 1
            self.turn_in = self.turn_out = 0

    def add_failure(self, turn: int | None = None) -> None:
        self._begin(turn)
        self.failed += 1

    def add_call(self, turn: int | None, *, prompt_tokens: Any = None, completion_tokens: Any = None, cached_tokens: Any = None,
                 latency_s: Any = None, first_token_s: Any = None, timings: Any = None, invalid_reason: Any = None,
                 truncated: Any = False) -> None:
        self._begin(turn)
        self.calls += 1
        if invalid_reason:
            self.invalid += 1
            if truncated or invalid_reason == "truncated":
                self.truncated += 1
        p, c, lat, first = _num(prompt_tokens), _num(completion_tokens), _num(latency_s), _num(first_token_s)
        self.last_in = int(p) if p is not None else None
        self.last_out = int(c) if c is not None else None
        cached = _num(cached_tokens)
        self.last_cached = int(cached) if cached is not None else None
        if p is not None:
            self.total_in += int(p)
            self.turn_in += int(p)
        if c is not None:
            self.total_out += int(c)
            self.turn_out += int(c)
        if lat is not None:
            self.latency_total += lat
        if first is not None:
            self.ttft_sum += first
            self.ttft_n += 1
        t = timings if isinstance(timings, dict) else {}
        read = write = False
        for name, rate_key, tokens in (("prompt", "prompt_per_second", p), ("predicted", "predicted_per_second", c)):
            n, ms, rate = _num(t.get(f"{name}_n")), _num(t.get(f"{name}_ms")), _num(t.get(rate_key))
            if n is not None and ms is not None and n > 0 and ms > 0:
                pair = (n, ms / 1000.0)
            elif rate is not None and rate > 0 and (n or tokens):
                pair = ((n or tokens), (n or tokens) / rate)
            else:
                continue
            if name == "prompt":
                self.read_server = (self.read_server[0] + pair[0], self.read_server[1] + pair[1])
                read = True
            else:
                self.write_server = (self.write_server[0] + pair[0], self.write_server[1] + pair[1])
                write = True
        if not read and first is not None and p is not None and first > 0:
            n = p - (cached or 0)
            if n > 0:
                self.read_guess = (self.read_guess[0] + n, self.read_guess[1] + first)
        if not write and c is not None and lat is not None:
            if first is not None and lat - first > 0:
                self.write_guess = (self.write_guess[0] + c, self.write_guess[1] + lat - first)
            elif first is None and lat > 0:
                self.write_rough = (self.write_rough[0] + c, self.write_rough[1] + lat)

    @staticmethod
    def _rate(*pairs: tuple[float, float]) -> tuple[float, bool] | None:
        """The rate of the first pair that has data, and whether it is a guess (not the first pair)."""
        for i, (n, secs) in enumerate(pairs):
            if n > 0 and secs > 0:
                return n / secs, i > 0
        return None

    def read_rate(self) -> tuple[float, bool] | None:
        """Prompt tokens read per second, and whether that is a guess."""
        return self._rate(self.read_server, self.read_guess)

    def write_rate(self) -> tuple[float, bool] | None:
        return self._rate(self.write_server, self.write_guess, self.write_rough)

    def seconds_per_turn(self) -> float | None:
        return self.latency_total / self.turns if self.turns and self.latency_total > 0 else None

    def first_token(self) -> float | None:
        return self.ttft_sum / self.ttft_n if self.ttft_n else None

    def copy(self) -> "ModelStats":
        return dataclasses.replace(self)


def _text_of(value: Any) -> str:
    return "; ".join(str(v) for v in value) if isinstance(value, (list, tuple)) else ("" if value is None else str(value))


@dataclass
class MemChange:
    """One write to the model's memory, with the old and new text in full.

    ``kind`` is ``goals``, ``side_goals``, ``pinned``, ``set_aside``, ``added``, ``replaced``, ``deleted`` or
    ``refused``; for the lists ``old`` and ``new`` are lists (``set_aside``: of ``{"text", "turn"}``),
    otherwise text."""

    turn: int
    kind: str
    name: str | None = None
    old: Any = None
    new: Any = None
    reason: str | None = None
    place: str | None = None
    """The place of a place-note change (``place_added``, ``place_replaced``, ``place_dropped``)."""

    @classmethod
    def from_json(cls, data: Any) -> "MemChange | None":
        """From a ``Change.to_json`` dict (a turn record's ``extra``); None for anything else."""
        if not isinstance(data, dict) or not isinstance(data.get("kind"), str):
            return None
        turn = data.get("turn")
        place = data.get("place") if isinstance(data.get("place"), str) else None
        return cls(int(turn) if isinstance(turn, int) else 0, data["kind"], data.get("name"), data.get("old"), data.get("new"),
                   data.get("reason"), place)

    def line(self) -> str:
        """One plain line, with nothing cut short."""
        if self.kind == "goals":
            goals = [str(g) for g in (self.new or [])]
            return "goals: " + "; ".join(goals) if goals else "goals cleared"
        if self.kind == "side_goals":
            side = [str(g) for g in (self.new or [])]
            return "side goals: " + "; ".join(side) if side else "side goals cleared"
        if self.kind == "pinned":
            pinned = [str(g) for g in (self.new or [])]
            return "pinned goals: " + "; ".join(pinned) if pinned else "pinned goals cleared"
        if self.kind == "character":
            verb = "character sheet written" if self.old is None else "character sheet rewritten"
            return f"{verb}: " + " / ".join(str(self.new or "").splitlines())
        if self.kind == "set_aside":
            before = [aside_text(x) for x in (self.old or [])]
            after = [aside_text(x) for x in (self.new or [])]
            put = [g for g in after if g.casefold() not in {b.casefold() for b in before}]
            gone = [g for g in before if g.casefold() not in {a.casefold() for a in after}]
            parts = (["set aside: " + "; ".join(put)] if put else []) + (["no longer set aside: " + "; ".join(gone)] if gone else [])
            return " · ".join(parts) or "goals set aside: " + ("; ".join(after) or "none")
        if self.kind == "added":
            return f"wrote '{self.name}': {_text_of(self.new)}"
        if self.kind == "replaced":
            return f"rewrote '{self.name}': {_text_of(self.new)} (was: {_text_of(self.old)})"
        if self.kind == "deleted":
            return f"deleted '{self.name}'"
        if self.kind == "place_added":
            return f"noted on {self.place}: {_text_of(self.new)}"
        if self.kind == "place_replaced":
            return f"renoted on {self.place}: {_text_of(self.new)} (was: {_text_of(self.old)})"
        if self.kind == "place_dropped":
            return f"dropped a note on {self.place}: {_text_of(self.old)}" + (" (the oldest, to make room)" if self.reason == "cap" else "")
        if self.kind == "archived":
            return f"put away '{self.name}' (memory full): {_text_of(self.old)}"
        if self.kind == "restored":
            return f"brought back '{self.name}' ({self.reason}): {_text_of(self.new)}"
        what = f"a note on {self.place}" if self.name is None and self.place else f"'{self.name or ''}'"
        if self.reason == "restates":
            return f"refused {what}: a copy of the status shown now: {_text_of(self.new)}"
        return f"refused {what}: {self.reason or 'no reason given'}"


def diff_knowledge(turn: int, old: dict[str, Any], new: dict[str, Any]) -> list[MemChange]:
    """The writes that turn ``old`` into ``new`` (both ``{"goals": [...], "entries": [{"name", "text"}]}``)."""
    out: list[MemChange] = []
    old_goals, new_goals = list(old.get("goals") or []), list(new.get("goals") or [])
    if old_goals != new_goals:
        out.append(MemChange(turn, "goals", None, old_goals, new_goals))
    old_side, new_side = list(old.get("side_goals") or []), list(new.get("side_goals") or [])
    if old_side != new_side:
        out.append(MemChange(turn, "side_goals", None, old_side, new_side))
    old_aside, new_aside = list(old.get("set_aside") or []), list(new.get("set_aside") or [])
    if old_aside != new_aside:
        out.append(MemChange(turn, "set_aside", None, old_aside, new_aside))
    if new.get("character") and old.get("character") != new.get("character"):   # help.character
        out.append(MemChange(turn, "character", None, old.get("character"), new.get("character")))
    before = {str(e.get("name")): str(e.get("text", "")) for e in old.get("entries") or [] if isinstance(e, dict)}
    after = {str(e.get("name")): str(e.get("text", "")) for e in new.get("entries") or [] if isinstance(e, dict)}
    for name, text in after.items():
        if name not in before:
            out.append(MemChange(turn, "added", name, None, text))
        elif before[name] != text:
            out.append(MemChange(turn, "replaced", name, before[name], text))
    out += [MemChange(turn, "deleted", name, text, None) for name, text in before.items() if name not in after]
    return out


class MemLine(str):
    """A line of the memory feed. ``tag`` marks a line that a later, fuller version replaces."""

    tag: tuple[str, int] | None = None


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
    kind: str = "turn"  # "turn", "reflection" for a look back after ``turn``, "character" for a character sheet
    trigger: str = ""  # why a reflection was made (a "character" entry: "start" or "reflection")
    sheet: str = ""  # a "character" entry: the sheet as written (help.character)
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
    milestone_turns: dict[str, int | None] = field(default_factory=dict)  # the turn each was reached; None: before the trial began
    speed: float | None = None
    mode_label: str = ""  # "live", "viewing", ...

    # the team, for the party row (None: not recorded; an empty tuple: nobody yet)
    team: tuple[TeamMember, ...] | None = None
    opposing: tuple[TeamMember, ...] | None = None
    icons: dict[str, bytes] = field(default_factory=dict)  # PNG bytes by icon key

    # the model: its numbers so far
    model_stats: ModelStats | None = None  # None: not recorded
    context_window: int | None = None  # tokens, when the server says

    # the model (reasoning, actions, note and thinking mirror the latest reply; the log keeps them all)
    status: str = "waiting for the run to start"
    status_kind: str = "idle"  # idle | thinking | pressing | invalid | error | done
    status_since: float | None = None  # monotonic time the status began, for a running timer
    goals: list[str] = field(default_factory=list)
    side_goals: list[str] = field(default_factory=list)  # the second list (side_goals switch); empty without it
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
    memory_changes: list[MemChange] = field(default_factory=list)  # the same writes, old and new text in full
    knowledge: dict[str, Any] | None = None  # the whole memory now ({"goals", "entries"}); None: not known

    # more of what the harness reads (the detail view shows all of it)
    facts_text: str | None = None
    map_text: str | None = None
    explored_text: str | None = None
    seen_text: list[str] = field(default_factory=list)  # text that went by during the last action

    # the dialogue panel: the last conversation, box by box, kept until the next one begins
    dialogue: list[str] = field(default_factory=list)
    dialogue_note: str = ""  # where it is from: "turn 12", "turns 12-14", "from turn 9" (the viewer)
    text_seen: Deque[TextSeen] = field(default_factory=lambda: collections.deque(maxlen=MAX_TEXT_SEEN))

    turns: Deque[TurnLine] = field(default_factory=lambda: collections.deque(maxlen=MAX_TURN_LINES))
    log: Deque[ThoughtEntry] = field(default_factory=lambda: collections.deque(maxlen=MAX_LOG_ENTRIES))

    # run control
    paused: bool = False  # the person asked for a pause
    blocked: bool = False  # the run has actually stopped for it (the loop is holding before the next turn)
    stepping: bool = False  # paused, but playing one turn (N)
    control: bool = False  # the person has the controls (F2): game keys go to the game
    ended: str | None = None  # a line about how the run ended
    end_banner: tuple[str, str, bool] | None = None  # (headline, text, all well) for the band over the game once the trial has ended
    quit_requested: bool = False  # Ctrl+Q sent: the run saves and stops at the next turn boundary
    report: str | None = None
    operator_dir: str | None = None  # the trial's operator folder (F5 writes save.txt there, the console its commands)
    save_notice: str | None = None  # "save requested", then "saved at turn N"
    save_notice_at: float | None = None  # monotonic time a finished save was reported, to let it fade
    command_result: list[str] = field(default_factory=list)  # what the last operator command gave back
    tips: list[dict[str, Any]] = field(default_factory=list)  # the trial's tips (``TipEntry.view``, WP8.29)

    # the story of the run (``[story]``; key S): entries oldest first, and a one-line notice for a new one
    story: list[StoryEntry] = field(default_factory=list)
    story_notice: str | None = None
    story_notice_at: float | None = None  # monotonic time the notice began, to let it fade

    def status_line(self, now: float | None = None) -> str:
        if self.status_since is not None and self.status_kind == "thinking":
            now = time.monotonic() if now is None else now
            text = f"{self.status} {max(0.0, now - self.status_since):.1f} s"
        else:
            text = self.status
        notice = self.current_save_notice(now)
        text = f"{text}  ·  {notice}" if notice else text
        story = self.current_story_notice(now)
        return f"{text}  ·  {story}" if story else text

    def current_story_notice(self, now: float | None = None) -> str | None:
        """The notice about a new story entry while it is current (``STORY_NOTICE_S`` seconds)."""
        if not self.story_notice:
            return None
        if self.story_notice_at is not None:
            now = time.monotonic() if now is None else now
            if now - self.story_notice_at > STORY_NOTICE_S:
                return None
        return self.story_notice

    def current_save_notice(self, now: float | None = None) -> str | None:
        """The save notice while it is current: a request until it is done, a result for ``SAVE_NOTICE_S``."""
        if not self.save_notice:
            return None
        if self.save_notice_at is not None:
            now = time.monotonic() if now is None else now
            if now - self.save_notice_at > SAVE_NOTICE_S:
                return None
        return self.save_notice


SAVE_NOTICE_S = 20.0
"""How long "saved at turn N" stays in the status line."""
STORY_NOTICE_S = 30.0
"""How long "story: new entry" stays in the status line."""


class LiveState(PanelState):
    """A ``PanelState`` that follows a run by applying the loop's events."""

    def __init__(self) -> None:
        super().__init__(mode_label="live")
        self._trial_started: float | None = None
        self._pending_actions = ""
        self._pending_skipped = False
        self._current: ThoughtEntry | None = None  # the log entry the model is working on
        self.streaming = False  # the run reads replies as a stream, so the window will get deltas
        self._knowledge_seen: dict[str, Any] | None = None  # the memory at the last turn start, to find what was written
        self._knowledge_turn = 0
        self._dialogue_turns: tuple[int | None, int | None] = (None, None)  # first and last turn of the conversation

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
        window = hello.get("context_window")
        self.context_window = window if isinstance(window, int) and not isinstance(window, bool) and window > 0 else None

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
        first = d.get("first_turn")
        first = first if isinstance(first, int) and first > 0 else 1
        if isinstance(self.budget, int):
            self.budget += first - 1  # a resumed trial: turns go on from the save, so show the last turn it may reach
        self.milestones = list(d.get("milestones") or [])
        self.milestone_turns = {name: None for name in self.milestones}
        self.team = self.opposing = ()
        self.model_stats = ModelStats()
        self.turn = first - 1
        self.operator_dir = d.get("operator_dir") if isinstance(d.get("operator_dir"), str) else None
        self.story = self._read_story()  # a resumed trial starts with the story so far
        self.story_notice = self.story_notice_at = None
        self.save_notice = self.save_notice_at = None
        self.turns.clear()
        self.log.clear()
        self._current = None
        self.memory.clear()
        self.memory_changes.clear()
        self.knowledge = self._knowledge_seen = None
        self.facts_text = self.map_text = self.explored_text = None
        self.seen_text = []
        self.dialogue = []
        self.dialogue_note = ""
        self._dialogue_turns = (None, None)
        self.text_seen.clear()
        self.ended = None
        self.end_banner = None
        self.quit_requested = False
        self.report = None
        self.blocked = self.stepping = False
        self.command_result = []
        self.tips = []
        self.feedback = self.stop_event = None
        self.reasoning = self.actions = self.comment = ""
        self.note = self.thinking = None
        self.goals = []
        self.side_goals = []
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
        if "tips" in d:
            self._take_tips(d.get("tips"))
        if "goals" in d:
            self.goals = [str(g) for g in (d.get("goals") or [])]
        if "side_goals" in d:
            self.side_goals = [str(g) for g in (d.get("side_goals") or [])]
        self.facts_text = d.get("facts_text") or None
        self.map_text = d.get("map_text") or None
        self.explored_text = d.get("explored_text") or None  # newer loops send it; absent means not available
        self._take_team(d)
        self._take_knowledge(d.get("knowledge"))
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

    def _take_team(self, d: dict[str, Any]) -> None:
        """The team from an event that carries it (a loop that does not say leaves what is there)."""
        if "team" in d:
            self.team = members_from_json(d.get("team"))
            self.opposing = members_from_json(d.get("opposing"))

    def _on_icon(self, d: dict[str, Any], now: float) -> None:
        key, png = d.get("key"), d.get("png")
        if isinstance(key, str) and isinstance(png, (bytes, bytearray)) and png:
            self.icons[key] = bytes(png)

    def _on_reply(self, d: dict[str, Any], now: float) -> None:
        self.thinking = d.get("thinking") or None
        reason = d.get("invalid_reason")
        if self.model_stats is None:
            self.model_stats = ModelStats()
        self.model_stats.add_call(
            d.get("turn"), prompt_tokens=d.get("prompt_tokens"), completion_tokens=d.get("completion_tokens"),
            cached_tokens=d.get("cached_tokens"), latency_s=d.get("latency_s"), first_token_s=d.get("first_token_s"),
            timings=d.get("server_timings"), invalid_reason=reason, truncated=d.get("truncated"))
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
        if self.model_stats is None:
            self.model_stats = ModelStats()
        self.model_stats.add_failure(d.get("turn"))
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
        seen = d.get("seen_text")
        self.seen_text = [str(t) for t in seen] if isinstance(seen, (list, tuple)) else []
        self.milestones = list(d.get("milestones") or self.milestones)
        for name in d.get("milestones_new") or []:
            self.milestone_turns.setdefault(name, turn)
        self._take_team(d)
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

    def _on_text_box(self, d: dict[str, Any], now: float) -> None:
        """A box the game shows (see ``text_box`` in ``harness.core.loop.Observer``): into the
        conversation on screen (a new one replaces it) and into the trial's record of text."""
        text = d.get("text")
        if not isinstance(text, str) or not text.strip() or d.get("inspect"):
            return  # a look-around's box (WP8.36) is in no turn and is thrown away with its game
        turn = d.get("turn") if isinstance(d.get("turn"), int) else None
        new = bool(d.get("new")) or not self.dialogue
        if new:
            self.dialogue = []
            self._dialogue_turns = (turn, turn)
        join_box(self.dialogue, text)
        del self.dialogue[:-MAX_DIALOGUE_BOXES]
        first = self._dialogue_turns[0] if self._dialogue_turns[0] is not None else turn
        self._dialogue_turns = (first, turn if turn is not None else self._dialogue_turns[1])
        a, b = self._dialogue_turns
        self.dialogue_note = "" if a is None else f"turn {a}" if b in (None, a) else f"turns {a}-{b}"
        add_text_seen(self.text_seen, turn, text, new)

    def _on_trial_end(self, d: dict[str, Any], now: float) -> None:
        text = f"trial ended: {d.get('end_reason')} after {d.get('turns')} turns"
        if d.get("error"):
            text += f" ({d['error']})"
        self.ended = text
        self.end_banner = self._end_banner(d)
        self.paused = self.blocked = self.stepping = self.control = False
        self._set_status(text, "done", now)

    @staticmethod
    def _end_banner(d: dict[str, Any]) -> tuple[str, str, bool]:
        """The band for a finished trial: what happened, whether the game is saved, and that the window may go."""
        reason = d.get("end_reason")
        turns = d.get("turns")
        last = d.get("last_turn") if isinstance(d.get("last_turn"), int) else turns
        head, what = {
            "stopped": ("STOPPED", "Stopped"),
            "passed": ("PASSED", "Passed"),
            "budget": ("BUDGET REACHED", "Budget reached"),
            "error": ("STOPPED BY AN ERROR", "Stopped by an error"),
        }.get(str(reason), ("FINISHED", "Finished"))
        text = f"{what} at turn {last}." if last is not None else f"{what}."
        because = d.get("stopped_because")
        if because:  # the spending limit (WP8.63), a cut prompt (WP8.64): why comes first, and the game is safe
            head = {"room": "STOPPED: TOO LITTLE ROOM"}.get(str(d.get("stopped_by")), "STOPPED: SPENDING LIMIT")
            text = f"{because} {text}"
        saved = d.get("saved_turn")
        ok = reason != "error"
        if "saved_turn" in d:
            if saved is None:
                text += " Nothing was saved."
                ok = False
            elif isinstance(last, int) and saved < last:
                text += f" Saved through turn {saved}; the turns after it were not saved."
                ok = False
            else:
                text += " Saved."
        return head, text + " This window can be closed.", ok

    def request_quit(self, now: float | None = None) -> bool:
        """Ctrl+Q: ask the run to save and stop (operator command ``quit``: a kept checkpoint at the next
        turn boundary, at once while paused, then the trial ends as stopped). False when it cannot be sent."""
        if self.quit_requested and self.ended is None:
            return True
        if not self.send_operator("quit", now=now):
            return False
        self.quit_requested = True
        self.save_notice, self.save_notice_at = ("Saving and stopping now…" if self.blocked else "Saving and stopping after this turn…"), None
        return True

    # the operator console (see harness.core.loop.Operator)

    def _on_paused(self, d: dict[str, Any], now: float) -> None:
        turn = d.get("turn")
        if d.get("paused"):
            self.paused, self.blocked, self.stepping = True, True, False
            self._set_status(f"paused before turn {turn}", "idle", now)
        elif d.get("why") == "step":
            self.blocked, self.stepping = False, True  # still paused: one turn, then it holds again
        else:
            self.paused = self.blocked = self.stepping = False

    def _take_tips(self, tips: Any) -> None:
        if isinstance(tips, list):
            self.tips = [dict(t) for t in tips if isinstance(t, dict)]

    def _on_tips(self, d: dict[str, Any], now: float) -> None:
        """The loop's tip book changed by itself (a tip's turns ran out)."""
        self._take_tips(d.get("tips"))
        if d.get("note"):
            self.save_notice, self.save_notice_at = str(d["note"]), now

    def _on_operator(self, d: dict[str, Any], now: float) -> None:
        kind, turn = str(d.get("kind") or ""), d.get("turn")
        if "tips" in d and not d.get("refused"):
            self._take_tips(d.get("tips"))
        refused = d.get("refused")
        lines = [str(x) for x in d.get("result") or []]
        if kind == "command":
            self.command_result = [f"refused: {refused}"] if refused else lines
        text = f"{kind}: " + (f"refused: {refused}" if refused else "; ".join(lines) or "done")
        self.save_notice, self.save_notice_at = text, now
        if kind == "hint" and not refused:
            self.hint = str(d.get("text") or "") or self.hint
        elif kind == "hint_end" and not refused:
            self.hint = None
        after = d.get("after")
        if kind in ("goals", "side_goals", "set_aside", "pinned") and not refused and isinstance(after, dict):
            # the model's own writes since the last turn start first, then the operator's change on top
            if isinstance(d.get("before"), dict):
                self._take_knowledge(d["before"])
            old = list((self.knowledge or {}).get(kind) or [])
            sheet = (self.knowledge or {}).get("character")   # help.character: an operator's edit never touches it
            self.knowledge = {"goals": [str(g) for g in after.get("goals") or []],
                              "entries": [dict(e) for e in after.get("entries") or [] if isinstance(e, dict)]}
            if sheet:
                self.knowledge["character"] = sheet
            if "side_goals" in after:
                self.knowledge["side_goals"] = [str(g) for g in after.get("side_goals") or []]
                self.side_goals = list(self.knowledge["side_goals"])
            if after.get("pinned"):
                self.knowledge["pinned"] = [str(g) for g in after["pinned"]]
            if after.get("set_aside"):
                self.knowledge["set_aside"] = [dict(a) for a in after["set_aside"] if isinstance(a, dict)]
            self.goals = list(self.knowledge["goals"])
            self._knowledge_seen = self.knowledge
            new = list(self.knowledge.get(kind) or [])
            if old != new:
                change = MemChange(int(turn) if isinstance(turn, int) else 0, kind, None, old, new)
                self.memory_changes.append(change)
                self._remember(f"t{turn}: operator {change.line()}")

    def _on_manual_press(self, d: dict[str, Any], now: float) -> None:
        self.feedback = d.get("feedback") or None
        self.stop_event = d.get("stop_event") or None
        self._set_status(f"you pressed {d.get('button')}: {self.feedback or ''}", "pressing", now)

    def _on_manual_turn(self, d: dict[str, Any], now: float) -> None:
        turn = int(d.get("turn") or self.turn + 1)
        self.turn = turn
        buttons = ", ".join(str(b) for b in d.get("buttons") or [])
        self.feedback = d.get("feedback") or None
        self.stop_event = d.get("stop_event") or None
        self.skipped = False
        seen = d.get("seen_text")
        self.seen_text = [str(t) for t in seen] if isinstance(seen, (list, tuple)) else []
        self.milestones = list(d.get("milestones") or self.milestones)
        for name in d.get("milestones_new") or []:
            self.milestone_turns.setdefault(name, turn)
            self.memory.append(f"milestone reached: {name}")
        self._take_team(d)
        self.turns.append(TurnLine(turn, f"human: {buttons}", self.feedback or "", False, self.stop_event))
        entry = ThoughtEntry(turn, kind="manual", pending=False)
        entry.actions, entry.result, entry.stop_event = buttons, self.feedback or "", self.stop_event
        self._new_entry(entry)
        self._set_status(f"turn {turn} played by you: {buttons}", "idle", now)

    def send_operator(self, kind: str, text: str = "", now: float | None = None) -> bool:
        """Queue an operator command for the running trial (``harness.core.operator``). False, with the
        reason in the status line, when there is no trial to send it to."""
        now = time.monotonic() if now is None else now
        if self.ended is not None or not self.operator_dir:
            self.save_notice, self.save_notice_at = "no trial is running", now
            return False
        try:
            write_command(self.operator_dir, kind, text)
        except (OSError, ValueError) as exc:
            self.save_notice, self.save_notice_at = f"{kind} could not be sent: {exc}", now
            return False
        return True

    def _on_checkpoint(self, d: dict[str, Any], now: float) -> None:
        if d.get("reason") != "manual":
            return
        if d.get("error"):
            self.save_notice = f"saved at turn {d.get('turn')}, but not as {d.get('save_name')!r}: {d['error']}"
        elif d.get("save_name"):
            self.save_notice = f"saved at turn {d.get('turn')} as {d.get('save_name')!r}"
        else:
            self.save_notice = f"saved at turn {d.get('turn')} ({d.get('file')})"
        self.save_notice_at = now

    def request_save(self, now: float | None = None) -> bool:
        """F5: ask the run for a checkpoint at the end of the turn by writing ``save.txt`` in the
        trial's operator folder. False (with the reason in the status line) when it cannot."""
        if self.ended is not None or not self.operator_dir:
            self.save_notice, self.save_notice_at = "nothing to save: no trial is running", time.monotonic() if now is None else now
            return False
        try:
            (Path(self.operator_dir) / "save.txt").write_text("", encoding="utf-8")
        except OSError as exc:
            self.save_notice, self.save_notice_at = f"save request failed: {exc}", time.monotonic() if now is None else now
            return False
        self.save_notice, self.save_notice_at = "save requested", None
        return True

    # knowledge-base events (sent by the loop when the knowledge base is on)

    def _on_knowledge(self, d: dict[str, Any], now: float) -> None:
        entry = self._current
        for line in d.get("changes") or []:
            self._remember(f"t{d.get('turn', '?')}: {line}", d.get("turn"))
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
                self._remember(f"t{turn}: {line}", turn)
        self._set_status("looked back over what happened", "idle", now)

    # the character sheet (help.character)

    def _on_character_call(self, d: dict[str, Any], now: float) -> None:
        self._set_status("making up a character", "thinking", now)

    def _on_character(self, d: dict[str, Any], now: float) -> None:
        """A character sheet written before the first turn, or rewritten in a look back: into the memory now,
        into the log as an entry of its own, and into the changes (the whole old and new text)."""
        text = str(d.get("text") or "").strip()
        if not text:
            return
        turn = d.get("turn") if isinstance(d.get("turn"), int) else self.turn
        old = d.get("old") if isinstance(d.get("old"), str) else None
        if self.knowledge is None:
            self.knowledge = {"goals": list(self.goals), "entries": []}
        self.knowledge["character"] = text
        if self._knowledge_seen is not None:
            self._knowledge_seen = {**self._knowledge_seen, "character": text}  # not found again as a change
        by = str(d.get("by") or "start")
        entry = ThoughtEntry(int(turn), kind="character", trigger=by, pending=False, sheet=text)
        latency = d.get("latency_s")
        entry.latency_s = latency if isinstance(latency, (int, float)) else None
        if d.get("cut"):
            entry.problems.append("the sheet was longer than the cap and was cut")
        if by == "start":
            self._new_entry(entry)
        else:  # after the look back it came from, which stays the entry being filled in
            self.log.append(entry)
        change = MemChange(int(turn), "character", None, old, text, by)
        self.memory_changes.append(change)
        del self.memory_changes[:-MAX_MEMORY_CHANGES]
        self._remember(f"t{turn}: {change.line()}")
        self._set_status("wrote a character sheet" if old is None else "rewrote the character sheet", "idle", now)

    def _on_character_failed(self, d: dict[str, Any], now: float) -> None:
        self._remember(f"t{d.get('turn', '?')}: no character sheet: {d.get('reason')}")
        self._set_status(f"no character sheet: {d.get('reason')}", "idle", now)

    # the story of the run (sent between turns when ``[story] enabled``)

    def _read_story(self) -> list[StoryEntry]:
        """The entries in the trial's ``story.jsonl`` (the keeper writes it before it tells us)."""
        return read_story(Path(self.operator_dir).parent) if self.operator_dir else []

    def _on_story_call(self, d: dict[str, Any], now: float) -> None:
        self._set_status(f"writing the story: turns {d.get('first_turn')} to {d.get('last_turn')}", "thinking", now)

    def _on_story(self, d: dict[str, Any], now: float) -> None:
        first, last = d.get("first_turn"), d.get("last_turn")
        entries = self._read_story() or list(self.story)  # the file is the whole story; without it, add to what we have
        if isinstance(first, int) and isinstance(last, int) and not any(e.first_turn == first and e.last_turn == last for e in entries):
            entries.append(StoryEntry(first, last, [str(p) for p in d.get("places") or []], str(d.get("text") or ""),
                                      str(d.get("written_at") or "")))
        self.story = entries
        self.story_notice, self.story_notice_at = f"new story entry, turns {first} to {last} (S to read)", now
        self._set_status("wrote a story entry", "idle", now)

    def _on_story_failed(self, d: dict[str, Any], now: float) -> None:
        self.story_notice = f"story entry for turns {d.get('first_turn')} to {d.get('last_turn')} skipped: {d.get('reason')}"
        self.story_notice_at = now
        self._set_status("story entry skipped", "idle", now)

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

    def _remember(self, line: str, turn: Any = None) -> None:
        item = MemLine(line)
        if isinstance(turn, int):
            item.tag = ("write", turn)
        self.memory.append(item)
        del self.memory[:-MAX_MEMORY_LINES]

    def _take_knowledge(self, snapshot: Any) -> None:
        """The whole memory at the start of a turn. What changed since the last one is what the
        model wrote in between: those writes replace the shortened lines the events gave."""
        if not isinstance(snapshot, dict):
            return
        goals = [str(g) for g in snapshot.get("goals") or []]
        entries = [{"name": str(e.get("name")), "text": str(e.get("text", ""))} for e in snapshot.get("entries") or [] if isinstance(e, dict)]
        side = [str(g) for g in snapshot.get("side_goals") or []]
        self.knowledge = {"goals": goals, "entries": entries}
        if "side_goals" in snapshot:           # only a run with the side_goals switch sends them
            self.knowledge = {"goals": goals, "side_goals": side, "entries": entries}
        aside = [{"text": str(a.get("text", "")), "turn": a.get("turn")} for a in snapshot.get("set_aside") or [] if isinstance(a, dict)]
        if snapshot.get("pinned"):             # present only while the operator has pinned goals
            self.knowledge["pinned"] = [str(g) for g in snapshot["pinned"]]
        if aside:                              # present only while the model has goals set aside
            self.knowledge["set_aside"] = aside
        if isinstance(snapshot.get("character"), str) and snapshot["character"].strip():   # help.character
            self.knowledge["character"] = snapshot["character"]
        self.goals, self.side_goals = goals, side
        previous, written_turn = self._knowledge_seen, self._knowledge_turn
        self._knowledge_seen, self._knowledge_turn = self.knowledge, self.turn
        if previous is None:
            return
        changes = diff_knowledge(written_turn, previous, self.knowledge)
        self.memory[:] = [m for m in self.memory if getattr(m, "tag", None) != ("write", written_turn)]
        self.memory += [MemLine(f"t{written_turn}: {c.line()}") for c in changes]
        self.memory_changes += changes
        del self.memory_changes[:-MAX_MEMORY_CHANGES]
        del self.memory[:-MAX_MEMORY_LINES]

    def _set_status(self, text: str, kind: str, now: float) -> None:
        self.status, self.status_kind, self.status_since = text, kind, now
