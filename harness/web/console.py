"""The console's view models (WP8.35, UI phase C): a trial read from disk, turn by turn, as tabs of plain data.

The console (``/console`` in the UI server) shows one trial: the live one the server is attached to, or any
trial folder under the folders the server was given (``resolve_trial``: never a path outside them). Its turns
come from ``turns.jsonl`` on disk, not from the bus, so history older than the bus's replay buffer is there and
a finished trial opens the same way.

``TrialIndex`` reads ``turns.jsonl`` once and then only what was appended (a live trial grows by a line a turn).
It keeps, per turn, the byte range of the line and a small ``TurnInfo`` (what the turn list, the memory replay,
the call totals and the text record need); a whole record is parsed again from its range when a tab asks for it
(a few are cached). A 2,000-turn trial of 45 KB records is about 90 MB on disk and a few MB here.

Each tab is a function ``tab_<name>(index, i, record, live)`` that returns ``{"tab", "turn", "blocks"}``: a list
of blocks the page draws without deciding anything (``kind`` ``kv``, ``text``, ``pre``, ``json``, ``section``,
``table``, ``list``, ``changes``, ``image``, and the operator tab's ``tips``, ``command``, ``actions``). The
reading of records reuses the finished-trial viewer's helpers (``harness.live.records``). Nothing here imports
pygame, a game or an emulator.
"""
from __future__ import annotations

import bisect
import collections
import json
import os
import re
import statistics
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from harness.core.memory import aside_text, estimate_tokens
from harness.core.reply import action_text
from harness.core.runlog import TurnRecord
from harness.core.story import STORY_DATA_FILE, StoryEntry, follow_chain, read_story
from harness.live.records import (
    NONE_MARKER, ViewError, _read_json, _read_toml, _reasoning, apply_change, describe_actions,
    dialog_message, prompt_sections, record_calls, record_changes, resolve_trial_dir,
)
from harness.live.state import MemChange, TextSeen, add_text_seen

TABS = ("turn", "game", "memory", "model", "stuck", "text", "operator", "run", "story")
RECORD_CACHE = 8
INDEX_CACHE = 4
MAX_TRIALS_LISTED = 500
MAX_TEXT_BOXES = 400
MAX_CHANGES_SHOWN = 60
MAX_NOTICES_LISTED = 300
SMALL_EXTRA_KEYS = ("dialog_text", "seen_text", "location", "comment", "hints_shown", "operator", "escalation",
                    "goal_menu", "ladder", "explore", "walk_reminder")
"""Keys of ``extra`` whose presence or small value the turn list needs (the rest is read again on demand)."""
MEMORY_EXTRA_KEYS = ("recap", "recaps", "game_knowledge", "said_here", "stale_goals", "goal_notes", "waiting_woken",
                     "story_mark", "moment", "moment_asked", "character_sheet", "battle_record", "goal_tie",
                     "catch_facts", "remedy_record", "said_vs_pressed", "progress_record")
"""Further memory-like fields a record may carry; the Memory tab shows whichever are present."""


class ConsoleError(Exception):
    """A request the console cannot answer: ``status`` is the HTTP status to give (403 outside the runs
    folders, 404 for nothing there)."""

    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status = status


# ------------------------------------------------------------------------------------- trial folders


def _real(path: Path) -> Path:
    return Path(os.path.realpath(path))


def inside(root: Path, path: Path) -> bool:
    """Whether ``path`` (after following links) is ``root`` or lies under it."""
    root, path = _real(root), _real(path)
    return path == root or root in path.parents


def resolve_trial(root: Path | str, given: str) -> Path:
    """The trial folder ``given`` names: a path relative to ``root`` (or absolute), a trial folder or a run
    folder holding one trial. Raises ``ConsoleError`` 403 for anything outside ``root`` (links followed, so a
    link out is refused too) and 404 for a folder with no trial."""
    root = Path(root)
    text = str(given or "").strip()
    if not text or "\x00" in text:
        raise ConsoleError(404, "name a trial folder")
    candidate = Path(text) if os.path.isabs(text) else root / text
    if not inside(root, candidate):
        raise ConsoleError(403, "that folder is outside the runs this server was given")
    try:
        trial = resolve_trial_dir(_real(candidate))
    except ViewError as exc:
        raise ConsoleError(404, str(exc)) from None
    if not inside(root, trial):
        raise ConsoleError(403, "that folder is outside the runs this server was given")
    return _real(trial)


def relative_name(root: Path, trial: Path) -> str:
    """How the page names a trial: its path under ``root`` (``.`` for the root itself)."""
    try:
        rel = _real(trial).relative_to(_real(root))
    except ValueError:
        return str(trial)
    return str(rel) or "."


def list_trials(root: Path | str, limit: int = MAX_TRIALS_LISTED) -> list[dict[str, Any]]:
    """The trial folders under ``root`` (a trial, a run, a folder of runs, or one of folders of runs such as
    ``runs/bench``), newest log first: ``{"path", "run", "trial", "size", "mtime"}``."""
    root = Path(root)
    found: list[Path] = []
    if (root / "turns.jsonl").exists():
        found = [root]
    else:
        for pattern in ("trial_*/turns.jsonl", "*/trial_*/turns.jsonl", "*/*/trial_*/turns.jsonl"):
            try:
                found += [p.parent for p in root.glob(pattern)]
            except OSError:
                continue
    out = []
    for trial in found:
        if not inside(root, trial):
            continue
        try:
            st = (trial / "turns.jsonl").stat()
        except OSError:
            continue
        out.append({"path": relative_name(root, trial), "run": trial.parent.name, "trial": trial.name,
                    "size": st.st_size, "mtime": st.st_mtime})
    out.sort(key=lambda t: t["mtime"], reverse=True)
    return out[:limit]


# ------------------------------------------------------------------------------------------ the index


@dataclass
class TurnInfo:
    """What the console keeps of one turn without its prompt: enough for the turn list, the memory replay, the
    call totals and the record of text."""

    turn: int
    offset: int
    length: int
    time: str
    mode: str
    skipped: bool
    manual: bool
    actions: str
    feedback: str
    stop_event: str | None
    milestones_new: list[str]
    changes: list[MemChange]
    calls: list[dict[str, Any] | None]
    costs: list[float]
    latency_s: float | None
    prompt_tokens: int | None
    completion_tokens: int | None
    stuck_level: int
    nudge: bool
    invalid_reason: str | None
    attempts: int
    intervention: str | None
    reflection: str | None  # its trigger, when a reflection followed the turn
    extra: dict[str, Any] = field(default_factory=dict)  # SMALL_EXTRA_KEYS only
    side: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    """The calls that were not play calls (``side_calls``: reflection, goal menu, ladder), by kind (WP8.58)."""

    def marks(self) -> list[str]:
        """Short tags for the turn list."""
        out = []
        if self.skipped:
            out.append("skipped")
        elif self.attempts:
            out.append("retried")
        if self.manual:
            out.append("by hand")
        elif self.intervention:
            out.append(self.intervention)
        if self.milestones_new:
            out.append("milestone")
        if self.nudge:
            out.append("notice")
        if self.extra.get("escalation"):
            out.append("escalation")
        if self.reflection:
            out.append("reflection")
        if self.extra.get("goal_menu"):
            out.append("goal menu")
        if self.extra.get("ladder"):
            out.append("ladder")
        if self.changes:
            out.append("memory")
        return out


def _cost(record: TurnRecord) -> list[float]:
    out = []
    for call in record.extra.get("model_calls") or []:
        value = call.get("cost_usd") if isinstance(call, dict) else None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            out.append(float(value))
    return out


SIDE_CALLS = (("reflection", "reflection"), ("goal_menu", "goal menu"), ("ladder", "ladder"))
"""Calls a turn's record carries besides its play calls, each logged in its own ``extra`` key with its token
counts, and added by the loop to the record's totals: ``(key, kind)``."""
_NUMBERS = ("prompt_tokens", "completion_tokens", "latency_s", "cached_tokens")


def side_calls(record: TurnRecord) -> list[tuple[str, dict[str, Any]]]:
    """``(kind, numbers)`` for each call of the turn that was not a play call (``SIDE_CALLS``), as its own
    ``extra`` entry logged it (WP8.58)."""
    out = []
    for key, kind in SIDE_CALLS:
        data = record.extra.get(key)
        if isinstance(data, dict) and (data.get("prompt_tokens") is not None or data.get("latency_s") is not None):
            out.append((kind, {k: data.get(k) for k in _NUMBERS}))
    return out


def play_calls(record: TurnRecord) -> list[dict[str, Any] | None]:
    """The turn's play calls (``records.record_calls``) with the side calls' numbers taken off the last one:
    the record's totals hold every call of the turn, a reflection's, the goal menu's and the ladder's too,
    and ``record_calls`` gives the last play call what the totals leave, so those calls were counted twice,
    once as the play call's (WP8.58)."""
    calls = record_calls(record)
    side = side_calls(record)
    if not side or not calls or calls[-1] is None:
        return calls
    last = dict(calls[-1])
    for key in ("prompt_tokens", "completion_tokens", "latency_s"):
        spent = [d[key] for _, d in side if isinstance(d.get(key), (int, float)) and not isinstance(d.get(key), bool)]
        if isinstance(last.get(key), (int, float)) and spent:
            value = last[key] - sum(spent)
            last[key] = max(0.0, value) if key == "latency_s" else max(0, value)
    logged = record.extra.get("model_calls")
    if not (isinstance(logged, list) and logged) and not any(last.get(k) for k in ("prompt_tokens", "completion_tokens")):
        return calls[:-1]   # no play call at all: the totals were only the side calls'
    return [*calls[:-1], last]


def turn_info(record: TurnRecord, offset: int, length: int) -> TurnInfo:
    manual = record.intervention is not None and record.intervention.kind == "manual"
    refl = record.extra.get("reflection")
    extra = {k: record.extra[k] for k in SMALL_EXTRA_KEYS if k in record.extra}
    for k in ("escalation", "goal_menu", "ladder", "explore"):
        if k in extra:
            extra[k] = True  # presence only: the whole value is read again from the record
    return TurnInfo(
        turn=record.turn, offset=offset, length=length, time=record.time, mode=record.mode, skipped=record.skipped,
        manual=manual, actions=("human: " if manual else "") + (describe_actions(record) or ("(skipped)" if record.skipped else "-")),
        feedback=record.feedback or "", stop_event=record.stop_event, milestones_new=list(record.milestones_new),
        changes=record_changes(record), calls=play_calls(record), costs=_cost(record), latency_s=record.latency_s,
        prompt_tokens=record.prompt_tokens, completion_tokens=record.completion_tokens, stuck_level=record.stuck_level,
        nudge=bool(record.nudge), invalid_reason=record.invalid_reason, attempts=len(record.attempts),
        intervention=None if record.intervention is None else record.intervention.kind,
        reflection=str(refl.get("trigger") or "reflection") if isinstance(refl, dict) and not refl.get("skipped") else None,
        extra=extra, side=side_calls(record),
    )


class TrialIndex:
    """One trial folder's ``turns.jsonl``, read incrementally (``refresh``), with whole records on demand.

    ``root``: the folder every file it reads must lie under once links are followed (WP8.42: a ``frames`` link
    or a ``start`` path in the metadata must not read outside the runs); None: the folder holding the trial's
    run. The root's own links are followed too, so a ``runs`` that is a link to another checkout's still works."""

    def __init__(self, trial_dir: Path | str, root: Path | str | None = None):
        self.dir = resolve_trial_dir(trial_dir)
        self.root = _real(Path(root)) if root is not None else _real(self.dir).parent.parent
        self.path = self.dir / "turns.jsonl"
        self.infos: list[TurnInfo] = []
        self.turns: list[int] = []
        self.offset = 0
        self.bad_lines = 0
        self.lock = threading.RLock()
        self._cache: collections.OrderedDict[int, TurnRecord] = collections.OrderedDict()
        self._inode: int | None = None
        self.run_dir = self.dir.parent
        self.config = self.read_toml(self.run_dir / "config.toml")
        self.run_info = self.read_json(self.run_dir / "run.json")
        self.trial_info: dict[str, Any] = {}
        self.carried = self._carried()
        self.refresh()

    # -------------------------------------------------------------- the boundary

    def safe(self, path: Path | str) -> Path | None:
        """``path`` with its links followed when that lies under ``root``, else None."""
        real = _real(Path(path))
        return real if real == self.root or self.root in real.parents else None

    def file(self, path: Path | str) -> Path:
        """``safe(path)``, or ``ConsoleError`` 403."""
        real = self.safe(path)
        if real is None:
            raise ConsoleError(403, "that file is outside the runs this server was given")
        return real

    def read_json(self, path: Path | str) -> dict[str, Any]:
        """``_read_json`` of a file under ``root``; ``{}`` for one outside it."""
        real = self.safe(path)
        return _read_json(real) if real is not None else {}

    def read_toml(self, path: Path | str) -> dict[str, Any]:
        real = self.safe(path)
        return _read_toml(real) if real is not None else {}

    def read_text(self, path: Path | str) -> str:
        """The text of a file under ``root``; raises ``OSError`` for one outside it or missing."""
        real = self.safe(path)
        if real is None:
            raise PermissionError(f"{path}: outside the runs this server was given")
        return real.read_text(encoding="utf-8")

    # -------------------------------------------------------------- reading

    def refresh(self) -> int:
        """Read what was appended since the last call; how many new turns. A file that shrank or was replaced
        is read again from the start."""
        with self.lock:
            self.trial_info = self.read_json(self.dir / "trial.json")
            log = self.safe(self.path)
            if log is None:
                return 0                   # a turns.jsonl that links out of the runs is not read
            try:
                st = log.stat()
            except OSError:
                return 0
            if st.st_size < self.offset or (self._inode is not None and st.st_ino != self._inode):
                self.infos, self.turns, self.offset, self.bad_lines = [], [], 0, 0
                self._cache.clear()
            self._inode = st.st_ino
            if st.st_size == self.offset:
                return 0
            with open(log, "rb") as fh:
                fh.seek(self.offset)
                data = fh.read(st.st_size - self.offset)
            end = data.rfind(b"\n")
            if end < 0:
                return 0  # a line still being written
            added = 0
            pos = 0
            for chunk in data[: end + 1].split(b"\n")[:-1]:
                start = self.offset + pos
                pos += len(chunk) + 1
                if not chunk.strip():
                    continue
                try:
                    record = TurnRecord.from_json(json.loads(chunk.decode("utf-8")))
                except (UnicodeDecodeError, ValueError):
                    self.bad_lines += 1
                    continue
                if self.turns and record.turn <= self.turns[-1]:
                    self.bad_lines += 1  # out of order: never expected; kept out so the turn search stays sorted
                    continue
                self.infos.append(turn_info(record, start, len(chunk)))
                self.turns.append(record.turn)
                added += 1
            self.offset += end + 1
            return added

    def __len__(self) -> int:
        return len(self.infos)

    def record(self, i: int) -> TurnRecord:
        with self.lock:
            if i in self._cache:
                self._cache.move_to_end(i)
                return self._cache[i]
            info = self.infos[i]
            with open(self.file(self.path), "rb") as fh:
                fh.seek(info.offset)
                chunk = fh.read(info.length)
            record = TurnRecord.from_json(json.loads(chunk.decode("utf-8")))
            self._cache[i] = record
            while len(self._cache) > RECORD_CACHE:
                self._cache.popitem(last=False)
            return record

    def index_of_turn(self, turn: int) -> int:
        """The index of the turn numbered ``turn``, or of the nearest one before it (the first when none)."""
        if not self.turns:
            raise ConsoleError(404, "no turns yet")
        k = bisect.bisect_right(self.turns, turn) - 1
        return max(0, k)

    # -------------------------------------------------------------- what the trial started with

    @property
    def resumed_from(self) -> dict[str, Any] | None:
        r = self.trial_info.get("resumed_from") if isinstance(self.trial_info.get("resumed_from"), dict) else self.run_info.get("resumed_from")
        return r if isinstance(r, dict) else None

    def _carried(self) -> dict[str, Any]:
        """The memory a resumed trial started with, as the knowledge file holds it (empty lists otherwise)."""
        out: dict[str, Any] = {"goals": [], "side_goals": [], "set_aside": [], "pinned": [], "entries": {}, "character": None,
                               "places": {}}
        info = self.read_json(self.dir / "trial.json").get("resumed_from") or self.run_info.get("resumed_from")
        if not isinstance(info, dict):
            return out
        carried = info.get("memory_carried") if isinstance(info.get("memory_carried"), dict) else {}
        start = self.dir / str(info.get("start") or "start/checkpoint.state")
        if not carried.get("knowledge"):
            return out
        data = self.read_json(start.with_name(start.name + ".knowledge.json"))     # {} when it lies outside the runs
        out["goals"] = [str(g) for g in data.get("goals") or []]
        out["side_goals"] = [str(g) for g in data.get("side_goals") or []]
        out["set_aside"] = [dict(a) for a in data.get("set_aside") or [] if isinstance(a, dict)]
        out["pinned"] = [str(g) for g in data.get("pinned") or []]
        out["entries"] = {str(e.get("name")): str(e.get("text") or "") for e in data.get("entries") or [] if isinstance(e, dict)}
        sheet = data.get("character")
        out["character"] = sheet.get("text") if isinstance(sheet, dict) else None
        places = data.get("places") if isinstance(data.get("places"), dict) else {}
        out["places"] = {str(p): [str(n.get("text") if isinstance(n, dict) else n) for n in notes or []] for p, notes in places.items()}
        return out

    def memory_at(self, i: int) -> dict[str, Any]:
        """The memory as it stood after turn ``i``, replayed from the recorded writes onto what the trial
        started with: goals, side goals, set aside, pinned, entries, character sheet, place notes."""
        c = self.carried
        goals, side, aside, pinned = list(c["goals"]), list(c["side_goals"]), [dict(a) for a in c["set_aside"]], list(c["pinned"])
        entries = dict(c["entries"])
        character = c["character"]
        places = {p: list(n) for p, n in c["places"].items()}
        for info in self.infos[: i + 1]:
            for change in info.changes:
                apply_change(goals, entries, change, side, aside, pinned)
                if change.kind == "character" and isinstance(change.new, str):
                    character = change.new
                elif change.kind in ("place_added", "place_replaced", "place_dropped") and change.place:
                    notes = places.setdefault(change.place, [])
                    if change.kind in ("place_replaced", "place_dropped") and change.old in notes:
                        notes.remove(change.old)
                    if change.kind in ("place_added", "place_replaced") and change.new is not None:
                        notes.append(str(change.new))
        return {"goals": goals, "side_goals": side, "set_aside": aside, "pinned": pinned, "entries": entries,
                "character": character, "places": {p: n for p, n in places.items() if n}}

    # -------------------------------------------------------------- the list

    def header(self) -> dict[str, Any]:
        model = (self.config.get("model") or {}).get("name") or self.run_dir.name
        scenario = self.run_info.get("scenario") if isinstance(self.run_info.get("scenario"), dict) else {}
        return {"run": self.run_dir.name, "trial": self.dir.name, "model": str(model),
                "preset": str((self.config.get("help") or {}).get("preset") or ""),
                "scenario": str(scenario.get("name") or (self.config.get("run") or {}).get("scenario") or ""),
                "finished": bool(self.trial_info), "end_reason": self.trial_info.get("end_reason"),
                "turns": len(self.infos), "first": self.turns[0] if self.turns else None,
                "last": self.turns[-1] if self.turns else None, "bad_lines": self.bad_lines}

    def turn_rows(self, since: int = 0) -> list[dict[str, Any]]:
        return [{"turn": t.turn, "actions": t.actions, "feedback": t.feedback[:160], "stop": t.stop_event,
                 "marks": t.marks(), "skipped": t.skipped} for t in self.infos[since:]]


class IndexBook:
    """The trial indexes a server keeps open (the newest few)."""

    def __init__(self, size: int = INDEX_CACHE):
        self.size = size
        self.lock = threading.Lock()
        self._open: collections.OrderedDict[str, TrialIndex] = collections.OrderedDict()

    def get(self, trial_dir: Path, root: Path | str | None = None) -> TrialIndex:
        """The index of ``trial_dir``, reading only files under ``root`` (``TrialIndex``)."""
        key = str(_real(trial_dir)) + "\x00" + (str(_real(Path(root))) if root is not None else "")
        with self.lock:
            index = self._open.get(key)
            if index is None:
                index = TrialIndex(trial_dir, root)
                self._open[key] = index
                while len(self._open) > self.size:
                    self._open.popitem(last=False)
            self._open.move_to_end(key)
        index.refresh()
        return index


# --------------------------------------------------------------------------------------- the blocks


def kv(title: str, rows: list[tuple[str, Any]]) -> dict[str, Any]:
    return {"kind": "kv", "title": title, "rows": [[k, "" if v is None else str(v)] for k, v in rows if v not in (None, "")]}


def text(title: str, body: Any, tone: str = "") -> dict[str, Any]:
    return {"kind": "text", "title": title, "text": "" if body is None else str(body), "tone": tone}


def pre(title: str, body: Any, note: str = "") -> dict[str, Any]:
    return {"kind": "pre", "title": title, "text": "" if body is None else str(body), "note": note}


def jsonb(title: str, value: Any, open_: bool = True) -> dict[str, Any]:
    return {"kind": "json", "title": title, "value": value, "open": open_}


def table(title: str, columns: list[str], rows: list[list[Any]], turns: list[int] | None = None, note: str = "") -> dict[str, Any]:
    out = {"kind": "table", "title": title, "columns": columns, "rows": [["" if v is None else str(v) for v in r] for r in rows],
           "note": note}
    if turns is not None:
        out["turns"] = turns
    return out


def listb(title: str, items: list[Any], ordered: bool = False, tone: str = "", empty: str = "(none)") -> dict[str, Any]:
    return {"kind": "list", "title": title, "items": [str(x) for x in items], "ordered": ordered, "tone": tone, "empty": empty}


def _round(x: Any, digits: int = 2) -> Any:
    return round(x, digits) if isinstance(x, float) else x


def _text_of(value: Any) -> str:
    if isinstance(value, list):
        return "\n".join(f"{i}. {aside_text(v) if isinstance(v, dict) else v}" for i, v in enumerate(value, 1)) or "(none)"
    return "" if value is None else str(value)


def change_item(c: MemChange) -> dict[str, Any]:
    """One memory write for the page: what it was, and the new and old text in full."""
    what = {"goals": "goals", "side_goals": "side goals", "pinned": "pinned goals", "set_aside": "goals set aside",
            "character": "character sheet", "added": f"wrote '{c.name}'", "replaced": f"rewrote '{c.name}'",
            "deleted": f"deleted '{c.name}'", "refused": f"refused '{c.name or ''}'",
            "archived": f"put away '{c.name}'", "restored": f"brought back '{c.name}'", "place_added": f"noted on {c.place}",
            "place_replaced": f"renoted on {c.place}", "place_dropped": f"dropped a note on {c.place}"}.get(c.kind, c.kind)
    if c.reason and c.kind in ("refused", "restored", "goals", "side_goals", "set_aside", "place_dropped"):
        what += f" ({c.reason})"
    now = c.new if c.kind not in ("deleted", "place_dropped", "refused") else None
    was = c.old if c.kind not in ("added", "place_added") else None
    if c.kind == "refused":
        now = c.new
    return {"turn": c.turn, "what": what, "line": c.line(), "now": None if now is None else _text_of(now),
            "was": None if was is None else _text_of(was)}


def changes_block(title: str, changes: list[MemChange], empty: str = "(nothing written)") -> dict[str, Any]:
    return {"kind": "changes", "title": title, "items": [change_item(c) for c in changes], "empty": empty}


# ----------------------------------------------------------------------------------- prompt sections


def split_prompt(record: TurnRecord) -> tuple[list[dict[str, Any]], bool]:
    """The prompt in its parts: ``{"name", "title", "switch", "tokens", "chars", "text"}`` each, and whether the
    split is the one the loop recorded (``extra["prompt_sections"]``) or worked out from the headings of an older
    record (then ``switch`` is unknown and ``tokens`` an estimate of the same kind)."""
    prompt = record.prompt or ""
    spans = record.extra.get("prompt_sections")
    if isinstance(spans, list) and spans and all(isinstance(s, dict) for s in spans):
        out = []
        for s in spans:
            start, end = s.get("start"), s.get("end")
            if not isinstance(start, int) or not isinstance(end, int):
                break
            out.append({"name": s.get("name"), "title": s.get("title") or s.get("name"), "switch": s.get("switch"),
                        "tokens": s.get("tokens"), "chars": s.get("chars"), "text": prompt[start:end].rstrip("\n")})
        else:
            return out, True
    if not prompt:
        return [], False
    out = []
    system, _, user = prompt.partition("=== USER ===")
    out.append({"name": "rules", "title": "rules", "switch": None, "text": system.rstrip("\n")})
    parts = re.split(r"^(?=## )", user.lstrip("\n"), flags=re.M)
    for part in parts:
        if not part.strip():
            continue
        title = part[3:].split("\n", 1)[0] if part.startswith("## ") else "(before the first heading)"
        out.append({"name": None, "title": title, "switch": None, "text": part.rstrip("\n")})
    for p in out:
        p["chars"] = len(p["text"])
        p["tokens"] = estimate_tokens(p["text"])
    return out, False


# --------------------------------------------------------------------------------------------- tabs


def _model_reply(record: TurnRecord) -> dict[str, Any]:
    try:
        data = json.loads(record.reply_raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _executed(record: TurnRecord) -> str:
    return ", ".join(action_text(b) for b in record.executed)


def tab_turn(index: TrialIndex, i: int, record: TurnRecord, live: dict[str, Any] | None = None) -> dict[str, Any]:
    info = index.infos[i]
    blocks: list[dict[str, Any]] = []
    iv = record.intervention
    blocks.append(kv("Turn", [
        ("turn", record.turn), ("time", record.time), ("mode", f"{record.mode}/{record.facts.get('mode_detail')}" if isinstance(record.facts, dict) and record.facts.get("mode_detail") else record.mode),
        ("place", record.extra.get("location")), ("frame", record.frame),
        ("skipped", f"yes: {record.invalid_reason}" if record.skipped else None),
        ("intervention", f"{iv.kind}: {iv.detail}" if iv is not None else None),
        ("milestones", ", ".join(record.milestones_new) or None),
    ]))
    frame = index.safe(index.dir / "frames" / f"{record.turn:06d}.png")
    if frame is not None and frame.exists():
        blocks.append({"kind": "image", "title": "The picture the model was given", "turn": record.turn})
    manual = info.manual
    if not manual:
        parsed = _model_reply(record)
        comment = record.extra.get("comment")
        rows = [("reasoning", _reasoning(record) if not record.skipped else None)]
        if isinstance(comment, dict) and comment.get("text"):
            flags = [k for k in ("cut", "repeated", "held") if comment.get(k)]
            rows.append(("comment", str(comment["text"]) + (f"  [{', '.join(flags)}]" if flags else "")))
        rows += [("note", record.note), ("actions asked", describe_actions(record) or None),
                 ("presses asked", record.presses_requested or None)]
        blocks.append(kv("The reply", rows))
        if record.thinking:
            blocks.append(pre("Thinking", record.thinking))
        blocks.append(pre("Raw reply", record.reply_raw or "(none)"))
        for n, a in enumerate(record.attempts, 1):
            blocks.append(pre(f"Earlier reply {n}, not used: {a.invalid_reason}", a.raw or "(none)"))
        extras = {k: parsed[k] for k in ("goals", "side_goals", "done", "remember", "recall", "next", "step", "place_note") if k in parsed}
        if extras:
            blocks.append(jsonb("Memory fields in the reply", extras))
    else:
        blocks.append(text("No model call", "A person played this turn by hand.", "warn"))
    blocks.append(kv("What happened", [
        ("executed", _executed(record) or "(nothing)"), ("stop event", record.stop_event or "none"),
        ("feedback", record.feedback or "(none)"), ("blocked", record.extra.get("blocked_note")),
        ("visit", record.extra.get("visit_note")), ("presses cut", json.dumps(record.extra["presses_cut"]) if "presses_cut" in record.extra else None),
        ("reply rescued", "yes" if record.extra.get("reply_rescued") else None),
        ("moment", record.extra.get("moment")),
    ]))
    seen = [str(t) for t in record.extra.get("seen_text") or [] if str(t).strip()]
    if seen:
        blocks.append(listb("Text that went by while pressing", seen))
    notices = []
    if record.nudge:
        notices.append(("notice shown", record.nudge))
    esc = record.extra.get("escalation")
    if isinstance(esc, dict):
        notices.append(("escalation", esc.get("text") or json.dumps(esc)))
    wr = record.extra.get("walk_reminder")
    if isinstance(wr, dict):
        notices.append(("walk reminder", f"blocked on {wr.get('blocked')} of {wr.get('of')} turns" + ("" if wr.get("shown") else " (not shown)")))
    if record.extra.get("operator_note"):
        notices.append(("change by a human", record.extra["operator_note"]))
    for h in record.extra.get("hints_shown") or []:
        if isinstance(h, dict):
            notices.append(("hint", f"{h.get('text')} (given turn {h.get('turn')}, shown {h.get('nth')} time{'s' if h.get('nth') != 1 else ''})"))
    for t in record.extra.get("tips_shown") or []:
        if isinstance(t, dict):
            notices.append(("tip", f"#{t.get('id')} {t.get('text')}"))
    known = record.extra.get("knowledge")
    if isinstance(known, dict) and known.get("notice"):
        notices.append(("memory notice", known["notice"]))
    if notices:
        blocks.append(kv("Notices and help in this prompt", notices))
    sections, measured = split_prompt(record)
    total = sum(int(s.get("tokens") or 0) for s in sections)
    note = ("parts and token estimates as the loop recorded them" if measured else
            "split by headings: this record is older than the recorded parts (estimates only)")
    if record.prompt_tokens is not None:
        note += f"; the server counted {record.prompt_tokens:,} prompt tokens over the turn's calls"
    blocks.append({"kind": "heading", "text": f"The prompt: {len(sections)} parts, about {total:,} tokens", "note": note})
    for s in sections:
        blocks.append({"kind": "section", "title": s["title"], "switch": s.get("switch"), "tokens": s.get("tokens"),
                       "chars": s.get("chars"), "text": s["text"], "open": s["title"] not in ("rules",)})
    if "act_details" in record.extra:
        blocks.append(jsonb("Press details (act_details)", record.extra["act_details"], open_=False))
    if manual and isinstance(record.extra.get("manual"), list):
        blocks.append(jsonb("Each press (the operator's)", record.extra["manual"], open_=False))
    return {"tab": "turn", "turn": record.turn, "blocks": blocks}


def _find(data: Any, key: str, depth: int = 2) -> Any:
    if not isinstance(data, dict) or depth < 0:
        return None
    if key in data:
        return data[key]
    for v in data.values():
        got = _find(v, key, depth - 1)
        if got is not None:
            return got
    return None


def _team_rows(members: Any) -> list[list[Any]]:
    rows = []
    for m in members if isinstance(members, list) else []:
        if isinstance(m, dict):
            rows.append([m.get("name"), m.get("level"), f"{m.get('hp')}/{m.get('hp_max')}", ", ".join(m.get("status") or []) or "-",
                         "fainted" if m.get("fainted") else ""])
    return rows


def tab_game(index: TrialIndex, i: int, record: TurnRecord, live: dict[str, Any] | None = None) -> dict[str, Any]:
    x = record.extra
    sections = prompt_sections(record.prompt or "")

    def shown(title: str) -> str | None:
        v = sections.get(title)
        return v if v and v != NONE_MARKER else None

    blocks: list[dict[str, Any]] = []
    hud = x.get("hud") if isinstance(x.get("hud"), dict) else None
    rows = [("place", x.get("location")), ("mode", record.mode), ("episode", x.get("episode"))]
    if hud:
        rows += [(str(c.get("label")), c.get("text")) for c in hud.get("counters") or [] if isinstance(c, dict)]
        badges = [b for b in hud.get("badges") or [] if isinstance(b, dict)]
        if badges:
            rows.append(("badges", ", ".join(str(b.get("name")) for b in badges if b.get("have")) or "none"))
    blocks.append(kv("Where", rows))
    facts = shown("Facts")
    blocks.append(pre("Facts (as the prompt showed them)", facts) if facts else
                  text("Facts", "Not in this prompt (ram_facts off); the facts as data are below.", "dim"))
    team = _team_rows(x.get("team"))
    if team:
        blocks.append(table("Party", ["name", "level", "HP", "status", ""], team))
    foe = _team_rows(x.get("opposing"))
    if foe:
        blocks.append(table("Being fought", ["name", "level", "HP", "status", ""], foe))
    dialog = x.get("dialog_text")
    if dialog:
        blocks.append(pre("Dialog on screen", dialog))
    map_memory = x.get("map_memory_text")
    screen_map = shown("Map of the screen")
    if map_memory:
        blocks.append(pre("Map with what the memory knows", map_memory,
                          "the prompt showed this one" if screen_map and screen_map.strip() == map_memory.strip() else ""))
    if screen_map and (not map_memory or screen_map.strip() != map_memory.strip()):
        blocks.append(pre("Map of the screen (as the prompt showed it)", screen_map))
    for key, title in (("explored_text", "Explored so far"), ("explored_reach_text", "Explored, with the planner's reach"),
                       ("route_text", "Places in order"), ("untried_text", "Not tried yet"),
                       ("untried_reach_text", "Not tried yet, with the planner's reach"),
                       ("events_text", "What has happened in the game"), ("asked_text", "What the game last asked")):
        if x.get(key):
            blocks.append(pre(title, x[key]))
    target = x.get("target_text")
    if target:
        in_prompt = target.strip() in (record.prompt or "")
        blocks.append(text("Exploration target", target + ("" if in_prompt else "\n(not in this prompt)"), "" if in_prompt else "dim"))
    if isinstance(x.get("goal_notes"), dict) and x["goal_notes"]:
        blocks.append(kv("What is at each goal's coordinates", list(x["goal_notes"].items())))
    facts_data = record.facts if isinstance(record.facts, dict) else {}
    party = _find(facts_data, "party", 0)
    if party:
        blocks.append(jsonb("Party in full (facts)", party, open_=False))
    bag = _find(facts_data, "bag", 2)
    if bag:
        blocks.append(jsonb("Bag (facts)", bag, open_=False))
    if facts_data:
        blocks.append(jsonb("Facts as data", {k: v for k, v in facts_data.items() if k not in ("party",)}, open_=False))
    return {"tab": "game", "turn": record.turn, "blocks": blocks}


def _knowledge_now(index: TrialIndex) -> dict[str, Any]:
    return index.read_json(index.dir / "knowledge.json")


def tab_memory(index: TrialIndex, i: int, record: TurnRecord, live: dict[str, Any] | None = None) -> dict[str, Any]:
    mem = index.memory_at(i)
    newest = i == len(index.infos) - 1
    full = _knowledge_now(index) if newest else {}
    detail = {str(e.get("name")): e for e in full.get("entries") or [] if isinstance(e, dict)}
    blocks: list[dict[str, Any]] = []
    blocks.append({"kind": "heading", "text": f"Memory after turn {record.turn}",
                   "note": "replayed from the writes the log records" + ("; entries also as knowledge.json holds them now" if detail else "")})
    if mem["character"]:
        blocks.append(text("Character (the model's own sheet)", mem["character"], "model"))
    if mem["pinned"]:
        blocks.append(listb("Pinned goals (set by the person running the game)", mem["pinned"], True, "warn"))
    written = full.get("goals_written") if isinstance(full.get("goals_written"), dict) else {}
    goal_items = []
    for g in mem["goals"]:
        stamp = written.get(g) if isinstance(written.get(g), dict) else None
        goal_items.append(g + (f"  [written turn {stamp.get('turn')}" + (f", in {stamp.get('place')}" if stamp.get("place") else "") + "]" if stamp else ""))
    blocks.append(listb("Goals", goal_items, True, empty="(none)"))
    if mem["side_goals"]:
        blocks.append(listb("Side goals", mem["side_goals"]))
    if mem["set_aside"]:
        blocks.append(listb("Goals set aside", [aside_text(a) + (f" (turn {a.get('turn')})" if a.get("turn") is not None else "") for a in mem["set_aside"]]))
    if newest and isinstance(full.get("waiting"), list) and full["waiting"]:
        blocks.append(jsonb("Goals waiting", full["waiting"]))
    blocks.append(changes_block("Written on this turn", [c for c in index.infos[i].changes]))
    rows = []
    for name, body in mem["entries"].items():
        e = detail.get(name)
        if e is not None and str(e.get("text")) == body:
            bits = [b for b in (e.get("basis"), e.get("place") and f"in {e.get('place')}", e.get("written") is not None and f"turn {e.get('written')}") if b]
            rows.append([name, body, ", ".join(bits)])
        else:
            rows.append([name, body, ""])
    blocks.append(table(f"Entries ({len(rows)})", ["name", "text", "basis, place, written"], rows))
    if mem["places"]:
        blocks.append(kv("Notes on places", [(p, "\n".join(n)) for p, n in mem["places"].items()]))
    for key in MEMORY_EXTRA_KEYS:
        if key in record.extra and record.extra[key] not in (None, [], {}):
            blocks.append(jsonb(key.replace("_", " ").capitalize(), record.extra[key], open_=key not in ("character_sheet",)))
    refl = record.extra.get("reflection")
    if isinstance(refl, dict):
        rows = [("trigger", refl.get("trigger")), ("reasoning", refl.get("reasoning")),
                ("skipped", refl.get("skipped")), ("invalid", refl.get("invalid_reason"))]
        blocks.append(kv("Looking back after this turn", rows))
    recent = [c for info in index.infos[: i + 1] for c in info.changes][-MAX_CHANGES_SHOWN:]
    blocks.append(changes_block(f"Recent writes, newest first (last {MAX_CHANGES_SHOWN})", list(reversed(recent))))
    return {"tab": "memory", "turn": record.turn, "blocks": blocks}


def _call_row(kind: str, turn: int, call: dict[str, Any] | None, extra: dict[str, Any] | None = None) -> list[Any]:
    extra = extra or {}
    if call is None:
        return [turn, kind, "failed", "", "", "", "", "", "", ""]
    t = call.get("timings") if isinstance(call.get("timings"), dict) else {}
    speed = ""
    if isinstance(t.get("prompt_per_second"), (int, float)):
        speed = f"read {t['prompt_per_second']:.0f}/s"
    if isinstance(t.get("predicted_per_second"), (int, float)):
        speed += (", " if speed else "") + f"write {t['predicted_per_second']:.0f}/s"
    thinking = extra.get("thinking_level") or ""
    if extra.get("thinking_tokens"):
        thinking += f" {extra['thinking_tokens']} tok"
    if extra.get("thinking_cut"):
        thinking += " cut" + (f" by {extra.get('thinking_cut_by')}" if extra.get("thinking_cut_by") else "")
    cost = extra.get("cost_usd")
    return [turn, kind, call.get("prompt_tokens"), call.get("cached_tokens"), call.get("completion_tokens"),
            _round(call.get("latency_s")), _round(call.get("first_token_s")), speed, thinking.strip(),
            f"${cost:.5f}" if isinstance(cost, (int, float)) and not isinstance(cost, bool) else ""]


CALL_COLUMNS = ["turn", "kind", "in", "cached", "out", "s", "first token s", "speed", "thinking", "cost"]


def _totals(infos: list[TurnInfo]) -> list[tuple[str, Any]]:
    calls = [c for t in infos for c in t.calls]
    ok = [c for c in calls if c is not None]
    lat = [t.latency_s for t in infos if isinstance(t.latency_s, (int, float)) and not t.manual]
    cost = sum(x for t in infos for x in t.costs)
    tin = sum(int(c.get("prompt_tokens") or 0) for c in ok)
    tout = sum(int(c.get("completion_tokens") or 0) for c in ok)
    invalid = sum(1 for c in ok if c.get("invalid_reason"))
    # The other calls by kind, each counted once (WP8.58: they had also been counted as the play call's).
    side: list[tuple[str, Any]] = []
    for _key, kind in SIDE_CALLS:
        made = [d for t in infos for k, d in t.side if k == kind]
        if made:
            sin = sum(int(d.get("prompt_tokens") or 0) for d in made)
            sout = sum(int(d.get("completion_tokens") or 0) for d in made)
            side.append((f"{kind} calls", f"{len(made)}, tokens in {sin:,}, out {sout:,}"))
    return [("turns", len(infos)), ("play calls", len(calls)), ("failed calls", sum(1 for c in calls if c is None) or None),
            ("unusable replies", invalid or None), ("skipped turns", sum(1 for t in infos if t.skipped) or None),
            ("tokens in" if not side else "play tokens in", f"{tin:,}"),
            ("tokens out" if not side else "play tokens out", f"{tout:,}"), *side,
            ("model time", f"{sum(lat):,.0f} s" if lat else None),
            ("median s per turn", f"{statistics.median(lat):.1f}" if lat else None),
            ("cost", f"${cost:.4f}" if any(t.costs for t in infos) else None)]


def tab_model(index: TrialIndex, i: int, record: TurnRecord, live: dict[str, Any] | None = None) -> dict[str, Any]:
    info = index.infos[i]
    raw = record.extra.get("model_calls") if isinstance(record.extra.get("model_calls"), list) else []
    rows = []
    for k, call in enumerate(info.calls):
        extra = raw[k] if k < len(raw) and isinstance(raw[k], dict) else {}
        rows.append(_call_row("play" if k == len(info.calls) - 1 else "play (not used)", record.turn, call, extra))
    for key, kind in (*SIDE_CALLS, ("character_sheet", "character")):
        data = record.extra.get(key)
        if isinstance(data, dict) and (data.get("prompt_tokens") is not None or data.get("latency_s") is not None):
            rows.append(_call_row(kind, record.turn, {k: data.get(k) for k in _NUMBERS}, data))
    blocks: list[dict[str, Any]] = [table(f"Calls on turn {record.turn}", CALL_COLUMNS, rows)]
    if record.thinking:
        blocks.append(pre("Thinking", record.thinking))
    for k, call in enumerate(raw):
        if isinstance(call, dict):
            blocks.append(jsonb(f"Call {k + 1} as logged", call, open_=False))
    blocks.append(kv(f"Up to turn {record.turn}", _totals(index.infos[: i + 1])))
    if i < len(index.infos) - 1:
        blocks.append(kv("The whole trial so far", _totals(index.infos)))
    window = [t for t in index.infos[max(0, i - 29): i + 1]]
    blocks.append(table("The last 30 turns (every call)", ["turn", "calls", "in", "out", "s", "cost"],
                        [[t.turn, len(t.calls) + len(t.side), t.prompt_tokens, t.completion_tokens, _round(t.latency_s, 1),
                          f"${sum(t.costs):.5f}" if t.costs else ""] for t in reversed(window)],
                        turns=[t.turn for t in reversed(window)]))
    return {"tab": "model", "turn": record.turn, "blocks": blocks}


def tab_stuck(index: TrialIndex, i: int, record: TurnRecord, live: dict[str, Any] | None = None) -> dict[str, Any]:
    x = record.extra
    blocks: list[dict[str, Any]] = []
    stuck = x.get("stuck")
    if isinstance(stuck, dict):
        blocks.append(kv("The stuck detector", [(k, v if isinstance(v, (str, int, float, bool)) or v is None else json.dumps(v, ensure_ascii=False))
                                                for k, v in stuck.items()]))
    else:
        blocks.append(text("The stuck detector", "Not recorded on this turn.", "dim"))
    if record.nudge:
        blocks.append(text(f"Notice shown (level {record.stuck_level})", record.nudge, "warn"))
    for key, title in (("escalation", "Escalation"), ("walk_reminder", "Walk reminder"), ("explore", "Explore action"),
                       ("claim_test", "Claim's test"), ("ladder", "Goal ladder"), ("goal_menu", "Goal menu"), ("waiting_woken", "Goals woken"),
                       ("stale_goals", "Stale goals"), ("story_mark", "Story mark")):
        if x.get(key) not in (None, [], {}):
            blocks.append(jsonb(title, x[key]))
    journey = x.get("journey")   # WP8.47: logged on every turn; shown while a journey is open or changed
    if isinstance(journey, dict) and (journey.get("open") or journey.get("ended") or journey.get("after")):
        blocks.append(jsonb("Journey", journey))
    for key, title in (("untried_text", "Not tried yet (with the notice)"), ("untried_reach_text", "Not tried yet, with reach")):
        if x.get(key):
            blocks.append(pre(title, x[key]))
    upto = index.infos[: i + 1]
    marked = [t for t in upto if t.nudge or t.extra.get("escalation") or t.extra.get("goal_menu") or t.extra.get("ladder")][-MAX_NOTICES_LISTED:]
    rows = [[t.turn, t.stuck_level, ", ".join(m for m in t.marks() if m in ("notice", "escalation", "goal menu", "ladder", "reflection")), t.actions]
            for t in reversed(marked)]
    blocks.append(table(f"Notices up to this turn ({len(marked)})", ["turn", "level", "what", "actions"], rows,
                        turns=[t.turn for t in reversed(marked)]))
    return {"tab": "stuck", "turn": record.turn, "blocks": blocks}


def text_record(infos: list[TurnInfo], i: int) -> list[dict[str, Any]]:
    """Every box of text up to turn ``i``, oldest first: ``{"turn", "text", "new"}`` (``new``: it starts a
    conversation). The finished-trial viewer's record of text, built the same way (``harness.live.records``'
    ``turn_texts`` order and ``add_text_seen``'s joining): the box on screen when a turn begins, those that go by
    while its buttons are pressed, and the one the next turn begins with; a box that scrolled on is joined."""
    flat: list[TextSeen] = []
    previous: str | None = None
    for k in range(min(i + 1, len(infos))):
        t = infos[k]
        raw = []
        start = dialog_message(t.extra.get("dialog_text"))
        if start:
            raw.append(start)
        raw += [s for s in t.extra.get("seen_text") or [] if isinstance(s, str) and s.strip()]
        if k + 1 < len(infos):
            end = dialog_message(infos[k + 1].extra.get("dialog_text"))
            if end:
                raw.append(end)
        for j, box in enumerate(raw):
            if j == 0 and box == previous:
                continue  # the box the turn before ended on: already in the record
            add_text_seen(flat, t.turn, box, new=(j == 0 or not flat))
        if raw:
            previous = raw[-1]
    return [{"turn": b.turn, "text": b.text, "new": b.new} for b in flat[-MAX_TEXT_BOXES:]]


def tab_text(index: TrialIndex, i: int, record: TurnRecord, live: dict[str, Any] | None = None) -> dict[str, Any]:
    boxes = text_record(index.infos, i)
    blocks: list[dict[str, Any]] = []
    this = [b["text"] for b in boxes if b["turn"] == record.turn]
    blocks.append(listb(f"On turn {record.turn}", this, empty="(no text on this turn)"))
    if live and live.get("dialogue") and i == len(index.infos) - 1:
        blocks.append(listb(f"On screen now ({live.get('dialogue_note') or 'live'})", live["dialogue"]))
    blocks.append(table(f"Text of this trial up to turn {record.turn} (last {MAX_TEXT_BOXES} boxes, newest first)",
                        ["turn", "text"], [[b["turn"], b["text"]] for b in reversed(boxes)], turns=[b["turn"] for b in reversed(boxes)]))
    return {"tab": "text", "turn": record.turn, "blocks": blocks}


def _interventions(index: TrialIndex) -> list[dict[str, Any]]:
    out = []
    try:
        lines = index.read_text(index.dir / "interventions.jsonl").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def checkpoints(trial_dir: Path, safe: Callable[[Path], Path | None] | None = None) -> list[dict[str, Any]]:
    """The trial's checkpoints, newest first: ``{"file", "turn", "kind", "size", "mtime"}``. ``safe``
    (``TrialIndex.safe``): a file it refuses is not listed, its sidecar not read."""
    out = []
    folder = trial_dir / "checkpoints"
    if safe is not None and safe(folder) is None:
        return out
    try:
        files = sorted(folder.glob("*.state"))
    except OSError:
        return out
    for p in files:
        if safe is not None and safe(p) is None:
            continue
        m = re.search(r"(\d{3,})", p.stem)
        side = p.with_name(p.name + ".loop.json")
        loop = _read_json(side) if safe is None or safe(side) is not None else {}
        turn = loop.get("turn") if isinstance(loop.get("turn"), int) else (int(m.group(1)) if m else None)
        try:
            st = p.stat()
        except OSError:
            continue
        out.append({"file": p.name, "turn": turn, "kind": p.stem.split("_")[0], "size": st.st_size, "mtime": st.st_mtime})
    out.sort(key=lambda c: (c["turn"] or 0, c["mtime"]), reverse=True)
    return out


def look_row(entry: dict[str, Any]) -> list[Any]:
    """One row of the look-arounds table from an ``inspect`` / ``inspect_unrestored`` intervention (WP8.36)."""
    info = entry.get("info") if isinstance(entry.get("info"), dict) else {}
    presses = [p.get("button") for p in info.get("presses") or [] if isinstance(p, dict)]
    check = info.get("check") if isinstance(info.get("check"), dict) else {}
    checks = check.get("checks") if isinstance(check.get("checks"), dict) else {}
    marks = ", ".join(f"{k} {'same' if (v or {}).get('same') else 'DIFFERENT'}" for k, v in checks.items() if isinstance(v, dict))
    if check.get("error"):
        marks = (marks + "; " if marks else "") + str(check["error"])
    return [entry.get("turn"), " ".join(str(p) for p in presses) or "(none)", info.get("why") or "",
            "yes" if entry.get("kind") == "inspect" else "NO (counts as help)", marks]


def tab_operator(index: TrialIndex, i: int, record: TurnRecord, live: dict[str, Any] | None = None) -> dict[str, Any]:
    blocks: list[dict[str, Any]] = []
    can_send = bool(live and live.get("can_send"))
    if live is not None:
        blocks.append({"kind": "actions", "can_send": can_send, "paused": bool(live.get("paused")),
                       "stepping": bool(live.get("stepping")), "quit_requested": bool(live.get("quit_requested")),
                       "notice": live.get("notice") or ""})
        hints = live.get("hints") or []
        if hints:
            blocks.append(listb("Hints in the prompt now", [
                f"{h.get('text')}" + (f"  ({h['left']} more turn{'s' if h['left'] != 1 else ''})" if isinstance(h.get("left"), int) else "")
                for h in hints], tone="warn"))
        blocks.append({"kind": "tips", "title": "Tips", "items": live.get("tips") or [], "can_send": can_send,
                       "library": live.get("library") or []})
        blocks.append({"kind": "command", "title": "Testing command", "result": live.get("command_result") or [],
                       "can_send": can_send})
        look = live.get("inspect") or {}
        blocks.append({"kind": "look", "title": "Look around", "can_send": can_send, "paused": bool(live.get("paused")),
                       "active": bool(look.get("active")), "wanted": bool(look.get("wanted")),
                       "presses": look.get("presses") or [], "count": look.get("count"), "screen": look.get("screen"),
                       "feedback": look.get("feedback"), "result": look.get("result")})
        blocks.append({"kind": "cards", "title": "Info cards", "can_send": can_send, "cards": live.get("cards")})
    else:
        shown = record.extra.get("tips_shown")
        if isinstance(shown, list) and shown:
            blocks.append(listb("Tips in this prompt", [f"#{t.get('id')} {t.get('text')}" for t in shown if isinstance(t, dict)]))
        blocks.append(text("Controls", "This trial is not the live one: nothing can be sent to it.", "dim"))
    ops = [(t.turn, o) for t in index.infos[: i + 1] for o in (t.extra.get("operator") or []) if isinstance(o, dict)]
    if ops:
        blocks.append(table("What the operator did before each turn", ["turn", "kind", "text"],
                            [[turn, o.get("kind"), o.get("text") or o.get("detail") or " ".join(str(p) for p in o.get("presses") or [])]
                             for turn, o in reversed(ops[-200:])],
                            turns=[turn for turn, _ in reversed(ops[-200:])]))
    ivs = _interventions(index)
    looks = [v for v in ivs if v.get("kind") in ("inspect", "inspect_unrestored")]
    if looks:
        blocks.append(table(f"Look-arounds ({len(looks)}; put back exactly: {sum(1 for v in looks if v.get('kind') == 'inspect')})",
                            ["before turn", "presses", "ended", "put back", "checks"],
                            [look_row(v) for v in reversed(looks)], turns=[v.get("turn") for v in reversed(looks)],
                            note="A look-around put back exactly does not count as help; one that was not does."))
    blocks.append(table(f"Interventions ({len(ivs)})", ["turn", "time", "kind", "detail"],
                        [[v.get("turn"), v.get("time"), v.get("kind"), v.get("detail")] for v in reversed(ivs)],
                        turns=[v.get("turn") for v in reversed(ivs)]))
    status = index.read_json(index.dir / "operator" / "status.json")
    if status:
        blocks.append(jsonb("operator/status.json", status, open_=False))
    try:
        waiting = sorted(p.name for p in index.file(index.dir / "operator" / "inbox").iterdir() if not p.name.startswith("."))
    except (OSError, ConsoleError):
        waiting = []
    if waiting:
        blocks.append(listb("Commands waiting in the queue", waiting))
    cps = checkpoints(index.dir, index.safe)
    blocks.append({"kind": "checkpoints", "title": f"Checkpoints ({len(cps)})", "items": cps,
                   "can_send": can_send})
    return {"tab": "operator", "turn": record.turn, "blocks": blocks}


def tab_run(index: TrialIndex, i: int, record: TurnRecord, live: dict[str, Any] | None = None) -> dict[str, Any]:
    info = dict(index.run_info)
    blocks: list[dict[str, Any]] = [kv("This trial", [
        ("run", index.run_dir.name), ("trial", index.dir.name), ("model", index.header()["model"]),
        ("preset", index.header()["preset"]), ("scenario", index.header()["scenario"]),
        ("config file", info.get("config_file")),
        ("git commit", _find(info.get("provenance"), "git_commit", 1) or _find(info.get("provenance"), "harness_git_commit", 1)),
        ("turns in the log", len(index.infos)), ("lines that did not parse", index.bad_lines or None),
        ("end", index.trial_info.get("end_reason") or ("still going" if not index.trial_info else None)),
        ("assisted", index.trial_info.get("assisted")),
    ])]
    milestones = index.trial_info.get("milestones") if isinstance(index.trial_info.get("milestones"), dict) else {}
    seen = {m: t.turn for t in index.infos for m in t.milestones_new}
    merged = {**{m: seen.get(m) for m in milestones}, **seen}
    blocks.append(table(f"Milestones ({len(merged)})", ["milestone", "turn"], [[m, t if t is not None else "before"] for m, t in merged.items()],
                        turns=[t for t in merged.values() if t is not None] if all(t is not None for t in merged.values()) else None))
    cps = checkpoints(index.dir, index.safe)
    blocks.append(table(f"Checkpoints ({len(cps)})", ["file", "turn", "size"],
                        [[c["file"], c["turn"], f"{c['size'] // 1024} KB"] for c in cps]))
    if index.trial_info:
        blocks.append(jsonb("trial.json", index.trial_info, open_=False))
    summary = index.read_json(index.run_dir / "summary.json")
    if summary:
        blocks.append(jsonb("summary.json", summary, open_=False))
    if info:
        blocks.append(jsonb("run.json", info, open_=False))
    try:
        config = index.read_text(index.run_dir / "config.toml")
    except OSError:
        config = ""
    if config:
        blocks.append(pre("config.toml", config))
    return {"tab": "run", "turn": record.turn, "blocks": blocks}


def story_chain(index: TrialIndex) -> list[StoryEntry]:
    """``read_story_chain`` of the trial, with only the trials (and story files) under ``index.root``: a
    ``resumed_from`` that names a run elsewhere ends the chain there."""
    by_span: dict[tuple[int, int], StoryEntry] = {}
    for path, limit in follow_chain(index.dir)[0]:
        data = index.safe(path / STORY_DATA_FILE)
        if data is None or index.safe(path) is None:
            continue
        for e in read_story(data):
            if limit is None or e.last_turn <= limit:
                by_span[(e.first_turn, e.last_turn)] = e
    return sorted(by_span.values(), key=lambda e: (e.first_turn, e.last_turn))


def tab_story(index: TrialIndex, i: int, record: TurnRecord, live: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        entries = story_chain(index)
    except (OSError, ValueError):
        entries = []
    shown = [e for e in entries if e.last_turn <= record.turn]
    blocks: list[dict[str, Any]] = []
    if not entries:
        blocks.append(text("The story", "No story in this trial (it is written only when the run has [story] on).", "dim"))
    for e in reversed(shown):
        head = f"Turns {e.first_turn}–{e.last_turn}" + (f" · {', '.join(e.places)}" if e.places else "") + (" (from an earlier run)" if e.carried else "")
        blocks.append(text(head, e.text))
    if len(shown) < len(entries):
        blocks.append(text("Later", f"{len(entries) - len(shown)} more entr{'y' if len(entries) - len(shown) == 1 else 'ies'} after turn {record.turn}.", "dim"))
    return {"tab": "story", "turn": record.turn, "blocks": blocks}


TAB_BUILDERS: dict[str, Callable[..., dict[str, Any]]] = {
    "turn": tab_turn, "game": tab_game, "memory": tab_memory, "model": tab_model, "stuck": tab_stuck, "text": tab_text,
    "operator": tab_operator, "run": tab_run, "story": tab_story,
}


def build_tab(index: TrialIndex, tab: str, turn: int | None, live: dict[str, Any] | None = None) -> dict[str, Any]:
    """The tab ``tab`` at turn ``turn`` (None: the newest). Raises ``ConsoleError``."""
    builder = TAB_BUILDERS.get(tab)
    if builder is None:
        raise ConsoleError(404, f"no tab {tab!r}; tabs are {', '.join(TABS)}")
    if not index.infos:
        raise ConsoleError(404, "no turns in this trial yet")
    i = len(index.infos) - 1 if turn is None else index.index_of_turn(turn)
    out = builder(index, i, index.record(i), live)
    out["index"] = i
    out["of"] = len(index.infos)
    return out


def live_extras(view: Any, tips_dir: Path | None = None, now: float | None = None) -> dict[str, Any]:
    """What only the live trial has, for the console: the turn in progress (status, the reply being written),
    pause state, hints, the tip book, the last command's answer, the conversation on screen. ``view`` is the
    server's ``ViewState``."""
    from harness.core.tips import load_library

    live = view.live
    now = time.monotonic() if now is None else now
    entry = live.log[-1] if live.log else None
    stream = entry.stream.view() if entry is not None and entry.stream is not None else None
    hints = []
    for h in view.hints:
        nth, of = h.get("nth"), h.get("of")
        hints.append({"text": h.get("text"), "left": of - nth if isinstance(nth, int) and isinstance(of, int) else None})
    library = []
    if tips_dir is not None:
        try:
            items, _ = load_library(tips_dir)
        except OSError:
            items = []
        library = [{"name": t.name, "file": t.file, "text": t.tip.text, "places": list(t.tip.places), "turns": t.tip.turns} for t in items]
    trial_dir = str(Path(live.operator_dir).parent) if live.operator_dir else None
    return {
        "link": dict(view.link), "trial_dir": trial_dir, "turn": live.turn, "status": live.status_line(now),
        "status_kind": live.status_kind, "ended": live.ended, "can_send": bool(view.operator_dir),
        "paused": bool(live.paused or live.blocked), "held": bool(live.blocked), "stepping": bool(live.stepping),
        "quit_requested": bool(live.quit_requested), "notice": live.current_save_notice(now) or "",
        "writing": None if stream is None else {"thinking": stream.thinking[-4000:], "reasoning": stream.reasoning,
                                                 "comment": stream.comment, "writing": stream.writing},
        "hints": hints, "tips": [dict(t) for t in live.tips], "library": library,
        "command_result": list(live.command_result), "dialogue": list(live.dialogue), "dialogue_note": live.dialogue_note,
        "cards": dict(view.cards) if getattr(view, "cards", None) is not None else None,
        "inspect": {**getattr(view, "look", {}), "wanted": bool(getattr(view, "look_wanted", False))},
    }
