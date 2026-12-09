"""Checkpoints at moments a later test could start from, and the index of a trial's checkpoints (WP5.9).

Until WP5.9 checkpoints came every ``run.checkpoint_interval`` turns and at the early milestones, and the
audits that pick bench starts found the useful moment between two saves, or a save in the middle of a
battle (which does not replay faithfully). With ``run.event_checkpoints`` on (the default) the loop also
saves at moments: the adapter's (its optional ``save_moments``: a new map, a new part of a place, the last
free turn before a battle with a gym leader or the rival, a badge, a key item, HM or TM, a field move
learned, a white-out) and the core's own (a stall: the stuck detector's area notice or escalation).

When. A moment is ``now`` (the game after this turn) or ``before`` (the last free game before this turn
began). A ``now`` moment is saved at the first turn end the adapter calls free (no battle, menu, text or
scene), within ``run.event_checkpoint_wait`` turns, else given up. A ``before`` moment is saved from the
rolling ``latest.state`` the loop wrote after the previous turn, when that was free, else from
``.lastfree.state``: the loop keeps the last free ``latest.state`` there (hard links, so it costs nothing
on disk until ``latest.state`` moves on; a copy where links cannot be made) whenever a turn ends not free.
A battle trigger therefore never saves inside the battle. A ``before`` moment needs the rolling
checkpoint (``run_trial(rolling_checkpoint=True)``, the default); without one, or in a trial's first turn,
it is listed as not saved.

How many. A common moment (``SaveMoment.limited``: a new map, a new part, a stall) is saved at most once
per ``run.event_checkpoint_gap`` turns for each label, and at most ``run.event_checkpoint_max`` such saves
in a trial; a rare one (a badge, a boss battle, a key item) always. Several moments of one turn end share
one save; a common moment held back rides along in a save made anyway. When the save would be of a turn
end that already has a checkpoint (an interval, milestone or manual one), no new file is written: the
index names that one with the moment's labels.

Files. ``checkpoints/event_<turn>_<labels>.state`` with the usual sidecars (``.adapter.json``,
``.loop.json``, ``.knowledge.json``, ...), where ``<turn>`` is the last turn played before it, as in
``turn_<n>.state``: a trial resumed from it starts at the next turn. ``saves.trial_checkpoints`` lists
them as kind ``event``.

The index. ``checkpoints/index.jsonl``, one JSON line per checkpoint saved (interval, milestone, manual
and event; never ``latest``) and per moment not saved, written as saves happen: ``v``, ``turn`` (the last
turn played before the checkpoint), ``file`` (the state file's name; null for a moment not saved, with
``why``: ``gap``, ``cap``, ``no_free_state``, ``not_free_in_time``), ``kind`` (``interval``, ``milestone``,
``manual``, ``event``), ``labels``, ``moments`` (each ``{label, detail, when, limited, turn}`` with the
turn it happened in), ``milestone`` (for a milestone checkpoint), ``place`` and ``game`` (the adapter's
``save_info`` as the checkpoint's ``.loop.json`` holds it: location, party, badges, money, milestones)
and ``time``. One file may appear on several lines (a moment that was added to an interval checkpoint);
``read_index`` joins them. ``python -m harness checkpoints RUN_OR_TRIAL [--label X]`` lists the index
across a chain of resumed runs; a trial with no index (made before WP5.9) is listed from its checkpoint
files, or with ``--backfill`` from what ``backfill`` (below) finds in its log through the adapter's rules
(Gen 3: ``harness.gen3.backfill.log_moments``): the checkpoints on disk labelled, and the turns an event
checkpoint would have been saved at (``file`` null, ``would_be``). ``tools/backfill_checkpoint_index.py``
writes such an index into the trial with ``--write``.

Nothing here steps the emulator or changes what the model sees: a trial plays the same with event saves
on or off (``tests/test_wp59.py``).
"""
from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from harness.core.interfaces import SaveMoment
from harness.core.saves import LOOP_SUFFIX, checkpoint_files, sidecars

INDEX_NAME = "index.jsonl"
INDEX_VERSION = 1
LASTFREE_NAME = ".lastfree.state"
"""The last free ``latest.state``, kept while the newer ones are not free (a leading dot: never listed)."""
EVENT_PREFIX = "event_"
STALL = "stall"
"""The core's own moment: the stuck detector's area notice or escalation (a ``before`` moment)."""

_LABEL_OK = re.compile(r"[^a-z0-9_]+")


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean_label(label: str) -> str:
    """A label as used in file names: lower case letters, digits and ``_``."""
    return _LABEL_OK.sub("_", str(label).lower()).strip("_") or "moment"


def event_name(turn: int, labels: Iterable[str]) -> str:
    """``event_000123_badge+key_item.state``."""
    words = "+".join(dict.fromkeys(clean_label(x) for x in labels)) or "moment"
    return f"{EVENT_PREFIX}{turn:06d}_{words[:60]}.state"


def link_checkpoint(src: Path, dst: Path) -> None:
    """Make ``dst`` (state and sidecars) the same files as ``src``: hard links where the file system allows,
    copies otherwise. What was at ``dst`` is removed first. The state file goes last, so a half-made ``dst``
    is never a readable checkpoint."""
    src, dst = Path(src), Path(dst)
    for old in checkpoint_files(dst):
        if old.exists():
            old.unlink()
    for f in [*sidecars(src), src]:
        target = dst.with_name(dst.name + f.name[len(src.name):])
        try:
            os.link(f, target)
        except OSError:
            shutil.copyfile(f, target)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def checkpoint_game(state: Path) -> dict[str, Any]:
    """What the adapter said about the game when ``state`` was written (``.loop.json``'s ``game``)."""
    loop = _read_json(Path(state).with_name(Path(state).name + LOOP_SUFFIX))
    game = loop.get("game") if isinstance(loop, dict) else None
    return dict(game) if isinstance(game, dict) else {}


def moment_from(data: Any) -> SaveMoment | None:
    """A ``SaveMoment`` from an adapter's answer (the dataclass, or a dict with its fields); None if unusable."""
    if isinstance(data, SaveMoment):
        return data
    if isinstance(data, dict) and isinstance(data.get("label"), str):
        return SaveMoment(str(data["label"]), str(data.get("detail") or ""),
                          "before" if data.get("when") == "before" else "now", bool(data.get("limited")))
    return None


@dataclass
class _Waiting:
    turn: int
    moment: SaveMoment


class EventSaver:
    """The loop's event checkpoints and index for one trial (see the module docstring). The loop calls
    ``end_turn`` at the end of every turn, before it rewrites ``latest.state``, ``after_latest`` once it has,
    and ``indexed`` for every other checkpoint it writes."""

    def __init__(self, directory: Path, *, enabled: bool = True, gap: int = 25, cap: int = 120, wait: int = 10,
                 dry: bool = False, game_of: Callable[[int], dict[str, Any]] | None = None):
        self.dir = Path(directory)
        self.enabled = bool(enabled)
        self.gap, self.cap, self.wait = int(gap), int(cap), int(wait)
        self.dry = bool(dry)
        """Write nothing (``tools/backfill_checkpoint_index.py``): a save that would be a new file is a line with
        ``file`` null, ``why`` ``backfill`` and ``would_be`` its name; ``latest.state`` is taken to exist."""
        self.game_of = game_of
        """In a dry run: what the game was after a turn (for lines whose checkpoint is not on disk)."""
        self.latest: tuple[int, bool | None] | None = None
        """(turn, free) of the ``latest.state`` on disk; None before the trial wrote one."""
        self.lastfree: int | None = None
        """The turn of ``.lastfree.state``, when one was kept."""
        self.waiting: list[_Waiting] = []
        self.last_saved: dict[str, int] = {}
        """Common moments by label: the turn the last one was saved at."""
        self.common_saved = 0
        self.saved: list[dict[str, Any]] = []
        """Every index line written, in order (for the observer and tests)."""
        self.carry: list[dict[str, Any]] = []
        """Moments to put on the interval checkpoint the loop writes after this turn."""
        self.files: dict[int, Path] = {}
        """Checkpoints written at a turn's end (interval, milestone, manual, event), by turn: a moment of
        that same game names the file instead of writing another."""

    @property
    def index_path(self) -> Path:
        return self.dir / INDEX_NAME

    @property
    def lastfree_path(self) -> Path:
        return self.dir / LASTFREE_NAME

    # ------------------------------------------------------------------ the index

    def _line(self, turn: int, path: Path | None, kind: str | None, moments: Sequence[dict[str, Any]],
              **more: Any) -> dict[str, Any]:
        game = checkpoint_game(path) if path is not None and path.is_file() else {}
        if not game and self.game_of is not None:
            game = dict(self.game_of(turn) or {})
        line: dict[str, Any] = {
            "v": INDEX_VERSION,
            "turn": turn,
            "file": path.name if path is not None else None,
            "kind": kind,
            "labels": list(dict.fromkeys(m["label"] for m in moments)),
            "moments": list(moments),
            **more,
            "place": game.get("place") or game.get("location"),
            "game": game,
            "time": _now(),
        }
        if not self.dry:
            self.dir.mkdir(parents=True, exist_ok=True)
            with open(self.index_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(line, ensure_ascii=False) + "\n")
        self.saved.append(line)
        return line

    def indexed(self, turn: int, path: Path, kind: str, *, milestone: str | None = None) -> dict[str, Any] | None:
        """A checkpoint the loop wrote itself (``interval``, ``milestone``, ``manual``): its index line, with
        the moments carried to it when it is the interval checkpoint of a turn that had some."""
        if not self.enabled:
            return None
        moments: list[dict[str, Any]] = []
        if kind == "interval" and self.carry:
            moments, self.carry = self.carry, []
        self.files[turn] = Path(path)
        return self._line(turn, Path(path), kind, moments, **({"milestone": milestone} if milestone else {}))

    # ------------------------------------------------------------------ the rules

    def _keep(self, moments: Sequence[tuple[int, SaveMoment]], turn: int) -> tuple[list, list]:
        """(kept, held back with why) under the gap and the cap. A rare moment keeps them all."""
        if any(not m.limited for _, m in moments):
            return list(moments), []
        kept, held = [], []
        for at, m in moments:
            last = self.last_saved.get(m.label)
            if last is not None and turn - last < self.gap:
                held.append((at, m, "gap"))
            elif self.cap and self.common_saved >= self.cap:
                held.append((at, m, "cap"))
            else:
                kept.append((at, m))
        return kept, held

    def _note_saved(self, kept: Sequence[tuple[int, SaveMoment]], turn: int) -> None:
        limited = False
        for _, m in kept:
            if m.limited:
                self.last_saved[m.label] = turn
                limited = True
        if limited and not any(not m.limited for _, m in kept):
            self.common_saved += 1

    @staticmethod
    def _dicts(moments: Sequence[tuple[int, SaveMoment]]) -> list[dict[str, Any]]:
        return [{**m.to_json(), "turn": at} for at, m in moments]

    def _unsaved(self, turn: int, held: Sequence[tuple[int, SaveMoment, str]]) -> None:
        by_why: dict[str, list[tuple[int, SaveMoment]]] = {}
        for at, m, why in held:
            by_why.setdefault(why, []).append((at, m))
        for why, items in by_why.items():
            self._line(turn, None, None, self._dicts(items), why=why)

    def _save(self, turn: int, kept: Sequence[tuple[int, SaveMoment]], make: Callable[[Path], None]) -> dict[str, Any]:
        """Index ``kept`` on the checkpoint of ``turn``'s end: one already written, else a new event file
        ``make`` writes."""
        existing = self.files.get(turn)
        moments = self._dicts(kept)
        if existing is not None and existing.is_file():
            line = self._line(turn, existing, _kind(existing), moments)
        elif self.dry:
            name = event_name(turn, [m.label for _, m in kept])
            line = self._line(turn, None, "event", moments, why="backfill", would_be=name)
        else:
            path = self.dir / event_name(turn, [m.label for _, m in kept])
            make(path)
            self.files[turn] = path
            line = self._line(turn, path, "event", moments)
        self._note_saved(kept, turn)
        return line

    # ------------------------------------------------------------------ each turn

    def end_turn(self, turn: int, moments: Sequence[SaveMoment], free: bool | None, *,
                 write: Callable[[Path], None], latest_path: Path, interval_due: bool) -> list[dict[str, Any]]:
        """At the end of ``turn``, before ``latest.state`` is rewritten: save what ``moments`` (the adapter's
        and the core's) ask for (see the module docstring). ``free``: the game as it stands now is a free
        start (None: the adapter cannot tell, taken as free). ``write(path)`` writes a checkpoint of the game
        now; ``interval_due``: the loop writes the interval checkpoint of this turn after this call. Returns
        the index lines written."""
        if not self.enabled:
            return []
        before = len(self.saved)
        befores = [(turn, m) for m in moments if m.when == "before"]
        self.waiting += [_Waiting(turn, m) for m in moments if m.when != "before"]
        if befores:
            self._before(turn, befores, latest_path)
        if self.waiting:
            items = [(w.turn, w.moment) for w in self.waiting]
            if free is not False:
                self.waiting = []
                kept, held = self._keep(items, turn)
                if held:
                    self._unsaved(turn, held)
                if kept:
                    if interval_due and turn not in self.files:
                        self.carry += self._dicts(kept)
                        self._note_saved(kept, turn)
                    else:
                        self._save(turn, kept, write)
            else:
                stale = [w for w in self.waiting if turn - w.turn >= self.wait]
                if stale:
                    self.waiting = [w for w in self.waiting if w not in stale]
                    self._unsaved(turn, [(w.turn, w.moment, "not_free_in_time") for w in stale])
        # Keep the last free game while the new one is not free: ``latest.state`` is about to be replaced.
        if (self.latest is not None and self.latest[1] is not False and free is False
                and self._exists(latest_path)):
            try:
                if not self.dry:
                    link_checkpoint(Path(latest_path), self.lastfree_path)
                self.lastfree = self.latest[0]
            except OSError:
                self.lastfree = None
        for t in [t for t in self.files if t < turn - 2 and t != self.lastfree]:   # .lastfree's may be named again
            del self.files[t]
        return self.saved[before:]

    def _before(self, turn: int, befores: Sequence[tuple[int, SaveMoment]], latest_path: Path) -> None:
        kept, held = self._keep(befores, turn)
        if held:
            self._unsaved(turn, held)
        if not kept:
            return
        source: tuple[int, Path] | None = None
        if self.latest is not None and self.latest[1] is not False and self._exists(latest_path):
            source = (self.latest[0], Path(latest_path))
        elif self.lastfree is not None and self._exists(self.lastfree_path):
            source = (self.lastfree, self.lastfree_path)
        if source is None:
            self._unsaved(turn, [(at, m, "no_free_state") for at, m in kept])
            return
        source_turn, path = source
        self._save(source_turn, kept, lambda dst: link_checkpoint(path, dst))

    def _exists(self, path: Path) -> bool:
        return self.dry or Path(path).is_file()

    def after_latest(self, turn: int, free: bool | None) -> None:
        """``latest.state`` now holds the game after ``turn``; ``free`` as given to ``end_turn``."""
        self.latest = (turn, free)

    def forget(self) -> None:
        """The operator loaded a checkpoint: ``latest.state``, ``.lastfree.state`` and the moments waiting
        are of a game that is gone, so no moment is saved from them."""
        self.latest, self.lastfree, self.waiting, self.carry = None, None, [], []
        self.files = {}


def _kind(path: Path) -> str:
    name = Path(path).name
    for prefix, kind in (("turn_", "interval"), ("milestone_", "milestone"), ("manual_", "manual"),
                         (EVENT_PREFIX, "event")):
        if name.startswith(prefix):
            return kind
    return "file"


# ---------------------------------------------------------------------- backfilling


def _interval(trial: Path) -> int:
    import tomllib
    try:
        with open(Path(trial).parent / "config.toml", "rb") as fh:
            return int(tomllib.load(fh).get("run", {}).get("checkpoint_interval", 50))
    except (OSError, ValueError, tomllib.TOMLDecodeError):
        return 50


def backfill(trial_dir: Path | str, turns: Sequence[tuple[int, Sequence[SaveMoment], bool | None]],
             games: dict[int, dict[str, Any]] | None = None, *, gap: int = 25, cap: int = 120,
             wait: int = 10) -> list[dict[str, Any]]:
    """The index a trial played before WP5.9 would have: ``turns`` are (turn, moments, free after it) as an
    adapter finds them in the trial's log (Gen 3: ``harness.gen3.backfill.log_moments``), ``games`` what the game
    was after each turn. The rules above run in their dry mode over the checkpoints on disk: one line per
    interval, milestone and manual checkpoint, with the moments of its turn, and one per moment that had no
    checkpoint of its own (``file`` null, ``why`` ``backfill``, ``would_be`` its event file name). Every line
    has ``backfilled`` true. Reads only."""
    trial = Path(trial_dir)
    games = games or {}
    saver = EventSaver(trial / "checkpoints", gap=gap, cap=cap, wait=wait, dry=True, game_of=lambda t: games.get(t))
    from harness.core.saves import trial_checkpoints
    at: dict[int, list] = {}
    for cp in trial_checkpoints(trial):
        if cp.kind in ("interval", "milestone", "manual"):
            at.setdefault(cp.turn, []).append(cp)
    interval = _interval(trial)
    for turn, moments, free in turns:
        for cp in at.get(turn, []):
            if cp.kind != "interval":
                saver.indexed(turn, cp.state, cp.kind,
                              milestone=cp.state.stem[len("milestone_"):] if cp.kind == "milestone" else None)
        interval_cp = next((cp for cp in at.get(turn, []) if cp.kind == "interval"), None)
        saver.end_turn(turn, list(moments), free, write=lambda path: None,
                       latest_path=trial / "checkpoints" / "latest.state",
                       interval_due=interval_cp is not None and turn % interval == 0)
        if interval_cp is not None:
            saver.indexed(turn, interval_cp.state, "interval")
        saver.after_latest(turn, free)
    return [{**line, "backfilled": True} for line in saver.saved]


# ---------------------------------------------------------------------- reading


def read_index(trial_dir: Path | str) -> list[dict[str, Any]] | None:
    """A trial's index, one entry per checkpoint file (lines naming the same file joined: labels and moments
    added up) plus one per moment not saved, in turn order; None when the trial has no index."""
    path = Path(trial_dir) / "checkpoints" / INDEX_NAME
    if not path.is_file():
        return None
    entries: list[dict[str, Any]] = []
    by_file: dict[str, dict[str, Any]] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            line = json.loads(raw)
        except ValueError:
            continue    # a torn last line
        if not isinstance(line, dict):
            continue
        name = line.get("file")
        if name and name in by_file:
            have = by_file[name]
            have["labels"] = list(dict.fromkeys([*have.get("labels", []), *line.get("labels", [])]))
            have["moments"] = [*have.get("moments", []), *line.get("moments", [])]
            continue
        entry = dict(line)
        if name:
            by_file[name] = entry
        entries.append(entry)
    return sorted(entries, key=lambda e: (e.get("turn") or 0, e.get("file") is None))


def files_index(trial_dir: Path | str) -> list[dict[str, Any]]:
    """For a trial with no index (made before WP5.9): its checkpoint files as index entries, no labels."""
    from harness.core.saves import trial_checkpoints
    out = []
    for cp in trial_checkpoints(Path(trial_dir)):
        if cp.kind in ("latest", "start"):
            continue
        game = cp.game
        entry = {"v": INDEX_VERSION, "turn": cp.turn, "file": cp.state.name, "kind": cp.kind, "labels": [],
                 "moments": [], "place": game.get("place") or game.get("location"), "game": game}
        if cp.kind == "milestone":
            entry["milestone"] = cp.state.stem[len("milestone_"):]
        out.append(entry)
    return out


def chain_index(trial_dir: Path | str, fallback: Callable[[Path], list[dict[str, Any]]] | None = None
                ) -> tuple[list[dict[str, Any]], list[str]]:
    """The index of a trial and of the trials it was resumed from, oldest first, each entry with ``trial``
    (``run/trial_N``) and ``path`` (the state file, or None); a trial without an index is listed from
    ``fallback(trial)`` when given (an adapter's backfill from the log), else from its files
    (``files_index``), with ``indexed`` False. Returns (entries, notes)."""
    from harness.core.story import follow_chain   # here: the story module is heavy and needs nothing of this
    chain, notes = follow_chain(Path(trial_dir))
    out: list[dict[str, Any]] = []
    for path, limit in chain:
        entries = read_index(path)
        indexed = entries is not None
        if entries is None:
            entries = None
            if fallback is not None:
                try:
                    entries = sorted(fallback(path), key=lambda e: (e.get("turn") or 0, e.get("file") is None))
                except Exception as exc:  # a log that cannot be read: its files still are
                    notes.append(f"{path.parent.name}/{path.name}: no backfill ({type(exc).__name__}: {exc})")
            if entries is None:
                entries = files_index(path)
        for e in entries:
            if limit is not None and isinstance(e.get("turn"), int) and e["turn"] > limit:
                continue
            e = dict(e)
            e["trial"] = f"{path.parent.name}/{path.name}"
            e["path"] = str(path / "checkpoints" / e["file"]) if e.get("file") else None
            e["indexed"] = indexed
            out.append(e)
    return out, notes


def matches(entry: dict[str, Any], label: str) -> bool:
    """The entry carries ``label``: one of its labels, its kind, or its milestone's name."""
    want = label.lower()
    words = [*(str(x).lower() for x in entry.get("labels") or []), str(entry.get("kind") or "").lower(),
             str(entry.get("milestone") or "").lower()]
    return want in words


def format_index(entries: Sequence[dict[str, Any]], *, unsaved: bool = False) -> str:
    """A table: turn, file, labels, place, party, badges, money, what triggered it."""
    head = ["turn", "trial", "file", "labels", "place", "party", "badges", "money", "why"]
    rows = []
    for e in entries:
        if e.get("file") is None and not unsaved:
            continue
        game = e.get("game") if isinstance(e.get("game"), dict) else {}
        labels = list(e.get("labels") or [])
        if e.get("kind") == "milestone" and e.get("milestone"):
            labels.insert(0, f"milestone:{e['milestone']}")
        elif e.get("kind") in ("interval", "manual") and not labels:
            labels = [e["kind"]]
        details = "; ".join(dict.fromkeys(
            (f"{m.get('detail')}" + (f" (turn {m.get('turn')})" if m.get("turn") not in (None, e.get("turn")) else ""))
            for m in e.get("moments") or [] if m.get("detail")))
        if e.get("file") is None:
            head_words = (f"no checkpoint (event saves would have made {e['would_be']})" if e.get("would_be")
                          else f"not saved ({e.get('why')})")
            details = f"{head_words}: {details}" if details else head_words
        rows.append([str(e.get("turn")), str(e.get("trial") or ""), str(e.get("file") or "-"), ",".join(labels) or "-",
                     str(e.get("place") or "?"), str(game.get("party") or "?"), str(game.get("badges", "?")),
                     str(game.get("money", "?")), details])
    widths = [max(len(head[i]), *(len(r[i]) for r in rows)) if rows else len(head[i]) for i in range(len(head))]
    fmt = lambda row: "  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip()  # noqa: E731
    return "\n".join([fmt(head), fmt(["-" * w for w in widths]), *map(fmt, rows)])
