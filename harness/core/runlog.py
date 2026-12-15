"""Run and trial logs: the only record of what happened in a run.

Layout (see the spec's "Runs, trials, milestones and logging")::

    <runs_dir>/<YYYYMMDD-HHMMSS>_<model>_<scenario>_<preset>/
        config.toml
        trial_<n>/
            turns.jsonl         one TurnRecord per line, appended and fsynced per turn
            frames/000001.png   the native frame of each turn, as the adapter gave it
            checkpoints/        paths only; the adapter writes the files (and the loop a
                                .loop.json and, with the knowledge base, a .knowledge.json beside each,
                                and with notes a .notes.md). turn_<n>.state every checkpoint_interval
                                turns, milestone_<name>.state, manual_<n>.state (operator save.txt),
                                latest.state (rewritten at the end of every turn)
            start/              only in a trial resumed from a save: checkpoint.state and its sidecars,
                                the copy the trial started from (see ``harness.core.saves``)
            notes.md            path only; the memory module writes it
            knowledge.json      path only; the knowledge base writes it (knowledge_base switch)
            story.md, story.jsonl  the story of the run (``[story] enabled``; harness.core.story writes them)
            interventions.jsonl one line per operator action (hint, checkpoint_load, save, manual, goals, command)
            trial.json          written at the end, atomically

``summary.json`` is not written here; a later package aggregates trials with
``read_trial``.

Rules this module keeps:

* A crash loses at most the turn in progress: each turn is written with one
  ``write`` call, flushed and fsynced, and the frame is written before the
  line that refers to it.
* Nothing is ever overwritten. An existing run folder is not reused (the new
  one gets a ``-2``, ``-3`` ... suffix, see ``RunLog.disambiguated``), an
  existing trial folder is an error, and turn numbers must increase.
* The ROM is never copied and no absolute home-directory path is written by
  this module (``scrub_home`` turns the home directory into ``~``).
* JSON is written without ``default=str``: everything must already be plain
  dicts, lists, strings, numbers, booleans and None.

Standard library plus Pillow only (a PIL image may be passed as a frame).
"""
from __future__ import annotations

import io
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from PIL import Image

from harness.core.config import Config, write_config
from harness.core.interfaces import WALKS, Action, Button, GoTo, Press, WalkTo
from harness.core.reply import action_from_json, action_json

__all__ = [
    "Attempt",
    "END_REASONS",
    "ASSISTING_KINDS",
    "INTERVENTION_KINDS",
    "Intervention",
    "RunLog",
    "TRIAL_KEYS",
    "TURN_KEYS",
    "TrialData",
    "TrialLog",
    "TurnRecord",
    "TurnsRead",
    "now_iso",
    "read_trial",
    "read_turns",
    "sanitize_component",
    "scrub_home",
]

SCHEMA_VERSION = 1

INTERVENTION_KINDS: tuple[str, ...] = ("hint", "checkpoint_load", "save", "manual", "goals", "side_goals", "set_aside", "pinned", "command", "quit",
                                       "tip", "tip_edit", "tip_on", "tip_off", "tip_remove", "tip_ended", "hint_end",
                                       "inspect", "inspect_unrestored")
#: The kinds that help the model, so a trial with one of them is assisted. A ``save``
#: (a checkpoint made on the operator's request) changes nothing in the game or the prompt.
#: ``manual``: the operator pressed buttons (a turn with no model call); ``goals``: the operator
#: replaced the model's goals; ``command``: the operator ran an adapter command (a cheat).
#: Pausing and stepping are not interventions: they change nothing the model sees. ``quit`` (the operator
#: ended the run after a save) is logged but changes nothing the model sees either. The ``tip*`` kinds
#: (WP8.29) change the trial's tips, so they help; ``tip_ended`` (a tip's turns ran out) is logged only,
#: and so is ``hint_end`` (the operator took the hints still on show off again).
#: ``inspect`` (WP8.36): a person looked around in a snapshot of the game while paused and the game was put back
#: exactly (memory, picture and the adapter's memories checked), so the model's game is untouched (the user's
#: decision of Dec 6, 2026); ``inspect_unrestored``: that check failed, so the trial counts as assisted.
ASSISTING_KINDS: tuple[str, ...] = ("hint", "checkpoint_load", "manual", "goals", "side_goals", "set_aside", "pinned", "command",
                                    "tip", "tip_edit", "tip_on", "tip_off", "tip_remove", "inspect_unrestored")
END_REASONS: tuple[str, ...] = ("passed", "failed", "budget", "error", "stopped")
#: ``failed``: a fail milestone of the scenario was reached (a battle lost; ``Scenario.fail_milestones``).

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def now_iso() -> str:
    """Current UTC time as ``2026-11-23T14:03:09.123+00:00``."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def scrub_home(text: str) -> str:
    """Replace the user's home directory in ``text`` with ``~``."""
    home = str(Path.home())
    if len(home) > 1 and home in text:
        return text.replace(home, "~")
    return text


def sanitize_component(text: str, fallback: str = "unknown", max_len: int = 60) -> str:
    """Make ``text`` safe as one path component: letters, digits, ``.``, ``_``, ``-``.

    Everything else (``/``, ``:``, spaces ...) becomes ``-``; runs collapse and
    leading or trailing ``.``/``-`` are stripped, so the result can never be
    empty, hidden, or contain ``..``.
    """
    out = re.sub(r"[^A-Za-z0-9._-]+", "-", str(text))
    out = re.sub(r"\.{2,}", ".", out)
    out = re.sub(r"-{2,}", "-", out).strip(".-_")
    return out[:max_len].rstrip(".-_") or fallback


def _atomic_write(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` through a temp file and a rename."""
    tmp = path.with_name("." + path.name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _dumps(obj: Any, indent: int | None = None) -> str:
    """Strict JSON: no NaN, no ``default=``. Falls back to ASCII escapes only
    if the text holds characters UTF-8 cannot encode (lone surrogates)."""
    text = json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=indent)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        text = json.dumps(obj, ensure_ascii=True, allow_nan=False, indent=indent)
    return text


def _append_line(path: Path, obj: Any) -> None:
    """Append one JSON line with a single write, flushed and fsynced."""
    data = (_dumps(obj) + "\n").encode("utf-8")
    with open(path, "ab") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _field(obj: Mapping[str, Any], key: str, kinds: tuple[type, ...], where: str, allow_none: bool = False) -> Any:
    if key not in obj:
        raise ValueError(f"{where}: missing key {key!r}")
    v = obj[key]
    if v is None and allow_none:
        return None
    ok = isinstance(v, kinds) and not (isinstance(v, bool) and bool not in kinds)
    if not ok:
        names = "/".join(k.__name__ for k in kinds)
        raise ValueError(f"{where}: key {key!r} should be {names}{' or null' if allow_none else ''}, got {v!r}")
    return v


def _check_keys(obj: Any, keys: tuple[str, ...], where: str) -> None:
    if not isinstance(obj, dict):
        raise ValueError(f"{where}: expected an object, got {type(obj).__name__}")
    extra = sorted(set(obj) - set(keys))
    if extra:
        raise ValueError(f"{where}: unknown keys {extra}")


# --------------------------------------------------------------------------
# Turn record
# --------------------------------------------------------------------------


@dataclass
class Intervention:
    """A human intervention applied at a turn. ``detail`` is the hint text for
    a ``hint``, the checkpoint file name for a ``checkpoint_load``, the buttons
    for ``manual``, the goals joined with `` | `` for ``goals`` and the command
    line for ``command``. Paths
    are reduced to a name or ``~``-form; this never stores a home directory."""

    kind: str
    detail: str = ""

    def __post_init__(self) -> None:
        if self.kind not in INTERVENTION_KINDS:
            raise ValueError(f"intervention kind must be one of {INTERVENTION_KINDS}, got {self.kind!r}")
        if isinstance(self.detail, Path):
            self.detail = self.detail.name
        self.detail = scrub_home(str(self.detail))

    def to_json(self) -> dict[str, Any]:
        return {"kind": self.kind, "detail": self.detail}

    @classmethod
    def from_json(cls, obj: Any, where: str = "intervention") -> "Intervention":
        _check_keys(obj, ("kind", "detail"), where)
        return cls(_field(obj, "kind", (str,), where), _field(obj, "detail", (str,), where))


@dataclass
class Attempt:
    """One rejected model call that led to a retry."""

    raw: str
    invalid_reason: str
    thinking: str | None = None
    truncated: bool = False
    latency_s: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "raw": self.raw,
            "thinking": self.thinking,
            "truncated": self.truncated,
            "invalid_reason": self.invalid_reason,
            "latency_s": self.latency_s,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
        }

    @classmethod
    def from_json(cls, obj: Any, where: str = "attempt") -> "Attempt":
        _check_keys(obj, ATTEMPT_KEYS, where)
        return cls(
            raw=_field(obj, "raw", (str,), where),
            thinking=_field(obj, "thinking", (str,), where, allow_none=True),
            truncated=_field(obj, "truncated", (bool,), where),
            invalid_reason=_field(obj, "invalid_reason", (str,), where),
            latency_s=_field(obj, "latency_s", (int, float), where, allow_none=True),
            prompt_tokens=_field(obj, "prompt_tokens", (int,), where, allow_none=True),
            completion_tokens=_field(obj, "completion_tokens", (int,), where, allow_none=True),
        )


ATTEMPT_KEYS = (
    "raw",
    "thinking",
    "truncated",
    "invalid_reason",
    "latency_s",
    "prompt_tokens",
    "completion_tokens",
)

#: Exact keys of one line of turns.jsonl, in order.
TURN_KEYS: tuple[str, ...] = (
    "v",
    "turn",
    "time",
    "frame",
    "mode",
    "facts",
    "prompt",
    "reply_raw",
    "thinking",
    "truncated",
    "invalid_reason",
    "attempts",
    "actions",
    "presses_requested",
    "executed",
    "stop_event",
    "feedback",
    "latency_s",
    "prompt_tokens",
    "completion_tokens",
    "stuck_level",
    "nudge",
    "intervention",
    "note",
    "milestones_new",
    "skipped",
    "extra",
)


@dataclass
class TurnRecord:
    """Everything known about one turn. See ``to_json`` for the stored form.

    Conventions the loop must follow:

    * ``reply_raw``, ``thinking``, ``truncated`` and ``invalid_reason``
      describe the *final* model call of the turn. Earlier rejected calls go
      in ``attempts`` (so the number of calls is ``len(attempts) + 1``).
      ``invalid_reason`` is None when the final reply was accepted and a
      reason code when the turn was skipped.
    * ``latency_s``, ``prompt_tokens`` and ``completion_tokens`` are totals
      over all calls of the turn. Per-attempt figures are on the attempts.
      None means the runtime did not report it.
    * ``actions`` are the parsed model actions (empty when skipped);
      ``presses_requested`` is the expanded total, ``executed`` the buttons
      actually sent, which is shorter after a stop event. Under the pathfinder
      switch an action may be a walk (``{"walk_to": [x, y]}`` or ``{"go_to": "name"}``), and an executed
      walk is listed once, as the walk, never as the presses it made.
    * ``prompt`` is the full text sent. The image is not stored here: the
      native frame in ``frames/`` plus the config reproduces it.
    """

    turn: int
    time: str
    frame: int
    mode: str
    prompt: str
    reply_raw: str
    facts: dict[str, Any] = field(default_factory=dict)
    thinking: str | None = None
    truncated: bool = False
    invalid_reason: str | None = None
    attempts: list[Attempt] = field(default_factory=list)
    actions: tuple[Action, ...] = ()
    presses_requested: int = 0
    executed: tuple[Button | WalkTo | GoTo, ...] = ()
    stop_event: str | None = None
    feedback: str = ""
    latency_s: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    stuck_level: int = 0
    nudge: str | None = None
    intervention: Intervention | None = None
    note: str | None = None
    milestones_new: list[str] = field(default_factory=list)
    skipped: bool = False
    extra: dict[str, Any] = field(default_factory=dict)
    """Further JSON data for the turn that has no field of its own: what the
    model server reported, the stuck detector's status, text seen while acting."""

    def to_json(self) -> dict[str, Any]:
        """Plain dicts, lists, strings, numbers, booleans and None, keys as in ``TURN_KEYS``."""
        return {
            "v": SCHEMA_VERSION,
            "turn": self.turn,
            "time": self.time,
            "frame": self.frame,
            "mode": self.mode,
            "facts": self.facts,
            "prompt": self.prompt,
            "reply_raw": self.reply_raw,
            "thinking": self.thinking,
            "truncated": self.truncated,
            "invalid_reason": self.invalid_reason,
            "attempts": [a.to_json() for a in self.attempts],
            "actions": [action_json(p) for p in self.actions],
            "presses_requested": self.presses_requested,
            "executed": [action_json(b if isinstance(b, WALKS) else Button(b)) for b in self.executed],
            "stop_event": self.stop_event,
            "feedback": self.feedback,
            "latency_s": self.latency_s,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "stuck_level": self.stuck_level,
            "nudge": self.nudge,
            "intervention": None if self.intervention is None else self.intervention.to_json(),
            "note": self.note,
            "milestones_new": list(self.milestones_new),
            "skipped": self.skipped,
            "extra": self.extra,
        }

    @classmethod
    def from_json(cls, obj: Any) -> "TurnRecord":
        """Inverse of ``to_json``. Strict: a missing, unknown or mistyped key is a ValueError."""
        where = "turn record"
        _check_keys(obj, TURN_KEYS, where)
        if obj.get("v") != SCHEMA_VERSION:
            raise ValueError(f"{where}: unsupported schema version {obj.get('v')!r}")
        actions = _field(obj, "actions", (list,), where)
        presses = []
        for i, a in enumerate(actions):
            if isinstance(a, dict) and not {"button", "count"} & set(a):
                # a walk, a choice, an explore or a typed name (WP8.42: ``type`` had been read as a button)
                presses.append(action_from_json(a, f"{where}.actions[{i}]"))
                continue
            _check_keys(a, ("button", "count"), f"{where}.actions[{i}]")
            presses.append(
                Press(
                    Button(_field(a, "button", (str,), f"{where}.actions[{i}]")),
                    _field(a, "count", (int,), f"{where}.actions[{i}]"),
                )
            )
        executed = [action_from_json(b, f"{where}.executed[{i}]")
                    for i, b in enumerate(_field(obj, "executed", (list,), where))]
        if any(isinstance(b, Press) for b in executed):
            raise ValueError(f"{where}.executed: holds a button and count; expected button names and walks")
        intervention = _field(obj, "intervention", (dict,), where, allow_none=True)
        return cls(
            turn=_field(obj, "turn", (int,), where),
            time=_field(obj, "time", (str,), where),
            frame=_field(obj, "frame", (int,), where),
            mode=_field(obj, "mode", (str,), where),
            facts=_field(obj, "facts", (dict,), where),
            prompt=_field(obj, "prompt", (str,), where),
            reply_raw=_field(obj, "reply_raw", (str,), where),
            thinking=_field(obj, "thinking", (str,), where, allow_none=True),
            truncated=_field(obj, "truncated", (bool,), where),
            invalid_reason=_field(obj, "invalid_reason", (str,), where, allow_none=True),
            attempts=[
                Attempt.from_json(a, f"{where}.attempts[{i}]")
                for i, a in enumerate(_field(obj, "attempts", (list,), where))
            ],
            actions=tuple(presses),
            presses_requested=_field(obj, "presses_requested", (int,), where),
            executed=tuple(executed),
            stop_event=_field(obj, "stop_event", (str,), where, allow_none=True),
            feedback=_field(obj, "feedback", (str,), where),
            latency_s=_field(obj, "latency_s", (int, float), where, allow_none=True),
            prompt_tokens=_field(obj, "prompt_tokens", (int,), where, allow_none=True),
            completion_tokens=_field(obj, "completion_tokens", (int,), where, allow_none=True),
            stuck_level=_field(obj, "stuck_level", (int,), where),
            nudge=_field(obj, "nudge", (str,), where, allow_none=True),
            intervention=None if intervention is None else Intervention.from_json(intervention, f"{where}.intervention"),
            note=_field(obj, "note", (str,), where, allow_none=True),
            milestones_new=list(_field(obj, "milestones_new", (list,), where)),
            skipped=_field(obj, "skipped", (bool,), where),
            extra=dict(_field(obj, "extra", (dict,), where)),
        )


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------


@dataclass
class TurnsRead:
    """Result of ``read_turns``."""

    records: list[TurnRecord] = field(default_factory=list)
    torn_tail: str | None = None
    """Text of an incomplete last line (a crash during a write), else None."""
    bad_lines: list[tuple[int, str]] = field(default_factory=list)
    """``(1-based line number, reason)`` for complete lines that did not parse."""

    @property
    def clean(self) -> bool:
        return self.torn_tail is None and not self.bad_lines


def read_turns(path: Path | str) -> TurnsRead:
    """Read ``turns.jsonl``. Never raises for damaged content.

    Complete records come back in file order. A last line that was cut short
    (no trailing newline and not a whole JSON object) is reported in
    ``torn_tail``; any other line that fails to parse is listed in
    ``bad_lines`` and skipped. A missing file is an empty result. Lines are
    split on ``\\n`` only, so U+2028 and friends inside a string are safe.
    """
    result = TurnsRead()
    try:
        data = Path(path).read_bytes()
    except FileNotFoundError:
        return result
    chunks = data.split(b"\n")
    tail = chunks.pop()  # b"" when the file ends with a newline
    for lineno, chunk in enumerate(chunks, 1):
        if not chunk.strip():
            continue
        try:
            result.records.append(_parse_line(chunk))
        except ValueError as exc:
            result.bad_lines.append((lineno, str(exc)))
    if tail.strip():
        try:
            result.records.append(_parse_line(tail))  # whole object, newline lost
        except ValueError:
            result.torn_tail = tail.decode("utf-8", errors="replace")
    return result


def _parse_line(chunk: bytes) -> TurnRecord:
    try:
        return TurnRecord.from_json(json.loads(chunk.decode("utf-8")))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"not valid JSON: {exc}") from None


def _read_jsonl_dicts(path: Path) -> list[dict[str, Any]]:
    out = []
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return out
    for chunk in data.split(b"\n"):
        try:
            obj = json.loads(chunk.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue  # blank or torn line
        if isinstance(obj, dict):
            out.append(obj)
    return out


@dataclass
class TrialData:
    """Result of ``read_trial``."""

    path: Path
    trial: dict[str, Any] | None
    """The parsed trial.json, or None if the trial never finished (a crash) or
    the file is unreadable (see ``trial_error``)."""
    trial_error: str | None
    records: list[TurnRecord]
    torn_tail: str | None
    bad_lines: list[tuple[int, str]]
    interventions: list[dict[str, Any]]
    """Lines of interventions.jsonl: ``turn``, ``time``, ``kind``, ``detail``."""

    @property
    def finished(self) -> bool:
        return self.trial is not None


def read_trial(path: Path | str) -> TrialData:
    """Read a trial folder: trial.json (if written) plus every complete turn record."""
    path = Path(path)
    trial = None
    error = None
    tj = path / "trial.json"
    if tj.exists():
        try:
            trial = json.loads(tj.read_text(encoding="utf-8"))
            if not isinstance(trial, dict):
                raise ValueError("not a JSON object")
        except (ValueError, OSError) as exc:
            trial, error = None, f"trial.json unreadable: {exc}"
    turns = read_turns(path / "turns.jsonl")
    return TrialData(
        path=path,
        trial=trial,
        trial_error=error,
        records=turns.records,
        torn_tail=turns.torn_tail,
        bad_lines=turns.bad_lines,
        interventions=_read_jsonl_dicts(path / "interventions.jsonl"),
    )


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------

#: Exact keys of trial.json, in order.
TRIAL_KEYS: tuple[str, ...] = (
    "v",
    "trial",
    "seed",
    "idle_frames",
    "started_at",
    "ended_at",
    "turns_played",
    "passed",
    "end_reason",
    "error",
    "milestones",
    "assisted",
    "intervention_count",
    "resumed_from",
)


class TrialLog:
    """The folder and files of one trial. Create it with ``RunLog.trial``."""

    def __init__(self, run_path: Path, n: int, seed: int, idle_frames: int, started_at: str | None = None):
        self.n = n
        self.seed = seed
        self.idle_frames = idle_frames
        self.started_at = started_at or now_iso()
        self.path = Path(run_path) / f"trial_{n}"
        self.path.mkdir()  # refuses an existing trial folder
        self.frames_dir.mkdir()
        self.checkpoints_dir.mkdir()
        self._last_turn: int | None = None
        self._turns_logged = 0
        self._milestones: dict[str, int] = {}
        self._interventions: list[dict[str, Any]] = []
        self._logged_keys: set[tuple[int, str, str]] = set()
        self.resumed_from: dict[str, Any] | None = None
        """Set by the runner for a trial that continues from a save; written to trial.json."""

    # --- paths -----------------------------------------------------------

    @property
    def turns_path(self) -> Path:
        return self.path / "turns.jsonl"

    @property
    def frames_dir(self) -> Path:
        return self.path / "frames"

    @property
    def checkpoints_dir(self) -> Path:
        return self.path / "checkpoints"

    @property
    def icons_dir(self) -> Path:
        """Small pictures of the team's Pokémon for the viewer, one PNG per icon key (made when first needed)."""
        return self.path / "icons"

    @property
    def notes_path(self) -> Path:
        """Where the memory module writes the notes."""
        return self.path / "notes.md"

    @property
    def knowledge_path(self) -> Path:
        """Where the knowledge base is saved after every change."""
        return self.path / "knowledge.json"

    @property
    def interventions_path(self) -> Path:
        return self.path / "interventions.jsonl"

    @property
    def trial_json_path(self) -> Path:
        return self.path / "trial.json"

    @property
    def start_dir(self) -> Path:
        """Where a resumed trial keeps the copy of the save it started from."""
        return self.path / "start"

    @property
    def latest_checkpoint_path(self) -> Path:
        """The rolling checkpoint, rewritten at the end of every turn."""
        return self.checkpoints_dir / "latest.state"

    def manual_checkpoint_path(self, turn: int) -> Path:
        """A checkpoint the operator asked for (``operator/save.txt``) after ``turn``."""
        return self.checkpoints_dir / f"manual_{turn:06d}.state"

    def frame_path(self, turn: int) -> Path:
        return self.frames_dir / f"{turn:06d}.png"

    def checkpoint_path(self, *, turn: int | None = None, milestone: str | None = None) -> Path:
        """Path for a checkpoint at ``turn`` (``turn_000100.state``) or at a
        milestone (``milestone_<name>.state``). Give exactly one. The adapter
        writes the file."""
        if (turn is None) == (milestone is None):
            raise ValueError("give exactly one of turn or milestone")
        if turn is not None:
            return self.checkpoints_dir / f"turn_{turn:06d}.state"
        return self.checkpoints_dir / f"milestone_{sanitize_component(milestone, 'unnamed', 80)}.state"

    # --- turns -----------------------------------------------------------

    def write_frame(self, turn: int, frame: bytes | Image.Image) -> Path:
        """Store the native frame for ``turn``. PNG bytes are written verbatim."""
        if isinstance(frame, (bytes, bytearray)):
            data = bytes(frame)
            if not data.startswith(_PNG_MAGIC):
                raise ValueError("frame bytes are not a PNG")
        elif isinstance(frame, Image.Image):
            buf = io.BytesIO()
            frame.save(buf, format="PNG")
            data = buf.getvalue()
        else:
            raise TypeError(f"frame must be PNG bytes or a PIL image, got {type(frame).__name__}")
        path = self.frame_path(turn)
        _atomic_write(path, data)
        return path

    def save_icon(self, key: str, png: bytes) -> Path:
        """Keep the picture for an icon key under ``icons/`` (the viewer draws the party with them)."""
        if not png.startswith(_PNG_MAGIC):
            raise ValueError("icon bytes are not a PNG")
        self.icons_dir.mkdir(exist_ok=True)
        path = self.icons_dir / f"{sanitize_component(key, 'icon')}.png"
        _atomic_write(path, png)
        return path

    def log_turn(self, record: TurnRecord, frame: bytes | Image.Image | None = None) -> None:
        """Append ``record`` to turns.jsonl (flushed and fsynced) and store its frame.

        Pass the *native* frame; an upscaled copy sent to the model is not
        stored again. The frame is written first, so a line in turns.jsonl
        always has its frame. Turn numbers must increase. A milestone in
        ``milestones_new`` is recorded for trial.json at this turn, and an
        ``intervention`` on the record is written to interventions.jsonl
        unless it was already logged with ``log_intervention``.
        """
        if self._last_turn is not None and record.turn <= self._last_turn:
            raise ValueError(f"turn {record.turn} does not follow turn {self._last_turn}")
        line = record.to_json()
        _dumps(line)  # fail on non-JSON data before anything is written
        if frame is not None:
            self.write_frame(record.turn, frame)
        _append_line(self.turns_path, line)
        self._last_turn = record.turn
        self._turns_logged += 1
        for name in record.milestones_new:
            self.add_milestone(name, record.turn)
        if record.intervention is not None:
            self.log_intervention(record.turn, record.intervention.kind, record.intervention.detail)

    def add_milestone(self, name: str, turn: int) -> None:
        """Note that ``name`` was first reached at ``turn`` (later calls are ignored)."""
        self._milestones.setdefault(name, turn)

    def log_intervention(self, turn: int, kind: str, detail: str | Path = "", info: dict[str, Any] | None = None) -> None:
        """Append to interventions.jsonl. The same (turn, kind, detail) is stored once. ``info`` (JSON data, such as
        a look-around's presses and checks, WP8.36) is kept in the entry under ``info``."""
        iv = Intervention(kind, detail)
        key = (turn, iv.kind, iv.detail)
        if key in self._logged_keys:
            return
        self._logged_keys.add(key)
        entry: dict[str, Any] = {"turn": turn, "time": now_iso(), "kind": iv.kind, "detail": iv.detail}
        if info is not None:
            _dumps(info)  # fail on non-JSON data before anything is written
            entry["info"] = info
        _append_line(self.interventions_path, entry)
        self._interventions.append(entry)

    @property
    def intervention_count(self) -> int:
        """Interventions that helped the model (``ASSISTING_KINDS``); a save is not one."""
        return sum(1 for e in self._interventions if e["kind"] in ASSISTING_KINDS)

    # --- end of trial ----------------------------------------------------

    def finalize(
        self,
        end_reason: str,
        error: str | None = None,
        ended_at: str | None = None,
        turns_played: int | None = None,
        stopped_because: str | None = None,
    ) -> dict[str, Any]:
        """Write trial.json atomically and return its data. May be called again;
        the file is replaced whole each time.

        ``passed`` is true exactly when ``end_reason`` is ``"passed"``.
        ``turns_played`` defaults to the number of turns logged. ``stopped_because`` (the
        spending limit, in plain words) is a key of the file only when given.
        """
        if end_reason not in END_REASONS:
            raise ValueError(f"end_reason must be one of {END_REASONS}, got {end_reason!r}")
        data = {
            "v": SCHEMA_VERSION,
            "trial": self.n,
            "seed": self.seed,
            "idle_frames": self.idle_frames,
            "started_at": self.started_at,
            "ended_at": ended_at or now_iso(),
            "turns_played": self._turns_logged if turns_played is None else turns_played,
            "passed": end_reason == "passed",
            "end_reason": end_reason,
            "error": None if error is None else scrub_home(error),
            "milestones": dict(self._milestones),
            "assisted": self.intervention_count > 0,
            "intervention_count": self.intervention_count,
            "resumed_from": self.resumed_from,
            **({"stopped_because": stopped_because} if stopped_because else {}),
        }
        _atomic_write(self.trial_json_path, (_dumps(data, indent=2) + "\n").encode("utf-8"))
        return data


class RunLog:
    """The run folder. Created on construction; ``config.toml`` is written at once.

    The folder is ``<config.run.runs_dir>/<YYYYMMDD-HHMMSS>_<model>_<scenario>_<preset>``
    with each name part passed through ``sanitize_component``. If that folder
    already exists it is left alone and ``-2``, ``-3`` ... is appended to the
    new one; ``disambiguated`` is then true and ``requested_name`` holds the
    name that was taken.
    """

    def __init__(
        self,
        config: Config,
        provenance: Mapping[str, str] | None = None,
        now: datetime | None = None,
    ):
        self.config = config
        stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
        self.requested_name = "_".join(
            [
                stamp,
                sanitize_component(config.model.name, "model"),
                sanitize_component(config.run.scenario, "scenario"),
                sanitize_component(config.help.preset, "preset"),
            ]
        )
        runs_dir = Path(config.run.runs_dir)
        runs_dir.mkdir(parents=True, exist_ok=True)
        name, suffix = self.requested_name, 1
        while True:
            try:
                (runs_dir / name).mkdir()
                break
            except FileExistsError:
                suffix += 1
                if suffix > 1000:
                    raise
                name = f"{self.requested_name}-{suffix}"
        self.name = name
        self.disambiguated = name != self.requested_name
        self.path = runs_dir / name
        write_config(config, self.config_path, provenance)

    @property
    def config_path(self) -> Path:
        return self.path / "config.toml"

    def trial(self, n: int, seed: int, idle_frames: int) -> TrialLog:
        """Create ``trial_<n>/``. Raises ``FileExistsError`` if it already exists."""
        return TrialLog(self.path, n, seed, idle_frames)
