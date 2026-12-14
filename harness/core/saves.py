"""Checkpoints found, copied and named: what ``--resume``, ``save`` and ``saves`` work on.

A checkpoint is a ``.state`` file the adapter wrote, plus sidecar files beside it whose
names are the state file's name, a dot and a suffix: ``turn_000200.state.adapter.json``
(the adapter's own state), ``.loop.json`` (the loop's: turn, frames, stuck detector, and
since WP5.2 ``state_sha1`` and ``game``), ``.knowledge.json`` (a copy of the knowledge
base) and ``.notes.md`` (a copy of the notes). This module reads only the loop's sidecar
and the memory copies; every other sidecar belongs to the adapter and is copied whole
without being read, so nothing here knows a game.

Where checkpoints live
----------------------
* ``<trial>/checkpoints/``: ``turn_<n>.state`` (every ``run.checkpoint_interval`` turns),
  ``milestone_<name>.state``, ``manual_<n>.state`` (the operator's ``save.txt``),
  ``event_<n>_<labels>.state`` (moments worth a test, WP5.9: ``eventsaves.py``, listed in
  ``index.jsonl``) and ``latest.state`` (rewritten at the end of every turn);
* ``<trial>/start/checkpoint.state``: in a trial resumed from a save, the copy it
  started from;
* ``<saves_dir>/<name>/checkpoint.state`` with ``save.json``: a named save.

A SOURCE (for ``run --resume`` and ``save``) is, in this order: the name of a named save
(a name with no ``/`` that is a folder of ``saves_dir`` holding ``save.json``); a
``.state`` file; a named save's folder; a trial folder (its newest checkpoint); a run
folder (its last trial's newest checkpoint). "Newest" is the highest turn; on a tie a
numbered, milestone or manual checkpoint is preferred to ``latest``, and ``latest`` to the
trial's ``start/`` copy. A ``latest`` whose state file does not match the digest in its
``.loop.json`` (the process died while it was being rewritten) is passed over.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tomllib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

LOOP_SUFFIX = ".loop.json"
KNOWLEDGE_SUFFIX = ".knowledge.json"
NOTES_SUFFIX = ".notes.md"
START_NAME = "checkpoint.state"
SAVE_FILE = "save.json"
SAVE_VERSION = 1
LATEST_NAME = "latest.state"

_NAME_OK = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,79}\Z")


class SaveError(Exception):
    """A source that is not a usable checkpoint, or a save that cannot be written."""

    exit_code = 2


# --------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------


def sidecars(state: Path) -> list[Path]:
    """The files beside ``state`` that belong to it (``<state name>.<suffix>``), sorted."""
    state = Path(state)
    prefix = state.name + "."
    if not state.parent.is_dir():
        return []
    return sorted(p for p in state.parent.iterdir() if p.is_file() and p.name.startswith(prefix))


def checkpoint_files(state: Path) -> list[Path]:
    """The state file and its sidecars."""
    return [Path(state), *sidecars(state)]


def copy_checkpoint(state: Path, dest_dir: Path, name: str = START_NAME) -> Path:
    """Copy ``state`` and its sidecars into ``dest_dir`` as ``name`` (sidecars renamed to
    match). Returns the new state path."""
    state = Path(state)
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    for f in checkpoint_files(state):
        shutil.copyfile(f, dest_dir / (name + f.name[len(state.name):]))
    return dest_dir / name


def move_checkpoint(src: Path, dst: Path) -> None:
    """Rename the checkpoint ``src`` (state and sidecars) to ``dst``, replacing what is there.
    Sidecars of ``dst`` that ``src`` lacks are removed. The state file is renamed last."""
    src, dst = Path(src), Path(dst)
    suffixes = {f.name[len(src.name):] for f in sidecars(src)}
    for old in sidecars(dst):
        if old.name[len(dst.name):] not in suffixes:
            old.unlink(missing_ok=True)
    for f in sidecars(src):
        os.replace(f, dst.with_name(dst.name + f.name[len(src.name):]))
    os.replace(src, dst)


def file_sha1(path: Path) -> str:
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()


def _read_json(path: Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------
# One checkpoint
# --------------------------------------------------------------------------


@dataclass
class Checkpoint:
    """A checkpoint on disk and what is known about where it came from."""

    state: Path
    turn: int
    """The last turn played before it; a trial resumed from it starts at ``turn + 1``."""
    frames: int
    """The trial's frame count when it was written."""
    loop: dict[str, Any]
    kind: str = "file"
    """``interval``, ``milestone``, ``manual``, ``event``, ``latest``, ``start``, ``save`` or ``file``."""
    trial_dir: Path | None = None
    run_dir: Path | None = None
    save_dir: Path | None = None
    save: dict[str, Any] | None = None
    """The named save's ``save.json``."""
    notes: list[str] = field(default_factory=list)
    """Plain remarks about how it was chosen (a damaged ``latest`` passed over ...)."""

    def sidecar(self, suffix: str) -> Path:
        return self.state.with_name(self.state.name + suffix)

    @property
    def knowledge_path(self) -> Path | None:
        path = self.sidecar(KNOWLEDGE_SUFFIX)
        return path if path.is_file() else None

    @property
    def notes_path(self) -> Path | None:
        path = self.sidecar(NOTES_SUFFIX)
        return path if path.is_file() else None

    @property
    def game(self) -> dict[str, Any]:
        """What the adapter said about the game when the checkpoint was written (``save_info``), if anything."""
        game = self.loop.get("game")
        return game if isinstance(game, dict) else {}

    def intact(self) -> bool:
        """False when the state file does not match the digest the loop recorded for it."""
        digest = self.loop.get("state_sha1")
        if not isinstance(digest, str):
            return True  # written before digests were kept
        try:
            return file_sha1(self.state) == digest
        except OSError:
            return False

    def describe(self) -> str:
        if self.save is not None:
            return f"save {self.save.get('name')!r} (turn {self.turn})"
        where = self.trial_dir if self.trial_dir is not None else self.state.parent
        run = f"{self.run_dir.name}/" if self.run_dir is not None and self.trial_dir is not None else ""
        name = self.trial_dir.name if self.trial_dir is not None else str(where)
        return f"{run}{name} at turn {self.turn} ({self.state.name})"


def _kind(state: Path) -> str:
    name = state.name
    if state.parent.name == "start" and name == START_NAME:
        return "start"
    if name == LATEST_NAME:
        return "latest"
    for prefix, kind in (("turn_", "interval"), ("milestone_", "milestone"), ("manual_", "manual"), ("event_", "event")):
        if name.startswith(prefix):
            return kind
    return "file"


def read_checkpoint(state: Path | str) -> Checkpoint:
    """The checkpoint at ``state``. ``SaveError`` when it is missing or has no ``.loop.json``."""
    state = Path(state)
    if not state.is_file():
        raise SaveError(f"{state}: no such checkpoint file")
    loop_path = state.with_name(state.name + LOOP_SUFFIX)
    loop = _read_json(loop_path)
    if not isinstance(loop, dict) or not isinstance(loop.get("turn"), int):
        raise SaveError(
            f"{state}: not a checkpoint of a trial ({loop_path.name} is missing or unreadable); "
            "only checkpoints written by the turn loop can be resumed"
        )
    frames = loop.get("frames")
    cp = Checkpoint(state=state, turn=int(loop["turn"]), frames=frames if isinstance(frames, int) else 0,
                    loop=loop, kind=_kind(state))
    parent = state.parent
    if parent.name in ("checkpoints", "start") and _is_trial_dir(parent.parent):
        cp.trial_dir = parent.parent
        if (cp.trial_dir.parent / "config.toml").is_file():
            cp.run_dir = cp.trial_dir.parent
    if (parent / SAVE_FILE).is_file() and state.name == START_NAME:
        save = _read_json(parent / SAVE_FILE)
        if isinstance(save, dict):
            cp.save, cp.save_dir, cp.kind = save, parent, "save"
    return cp


def _is_trial_dir(path: Path) -> bool:
    return path.is_dir() and (
        (path / "turns.jsonl").exists() or (path / "trial.json").exists() or path.name.startswith("trial_")
    )


_RANK = {"start": 0, "latest": 1}


def trial_checkpoints(trial_dir: Path) -> list[Checkpoint]:
    """Every readable checkpoint of a trial (``checkpoints/`` and ``start/``), oldest first."""
    trial_dir = Path(trial_dir)
    found: list[Checkpoint] = []
    paths = sorted((trial_dir / "checkpoints").glob("*.state")) if (trial_dir / "checkpoints").is_dir() else []
    start = trial_dir / "start" / START_NAME
    if start.is_file():
        paths.append(start)
    for path in paths:
        if path.name.startswith("."):
            continue  # a checkpoint being written
        try:
            found.append(read_checkpoint(path))
        except SaveError:
            continue
    return sorted(found, key=lambda c: (c.turn, _RANK.get(c.kind, 2), c.state.name))


def newest_checkpoint(trial_dir: Path) -> Checkpoint:
    """The checkpoint a trial would be resumed from (see the module docstring)."""
    passed_over: list[str] = []
    for cp in reversed(trial_checkpoints(trial_dir)):
        if cp.kind == "latest" and not cp.intact():
            passed_over.append(f"{cp.state.name} (turn {cp.turn}) does not match its digest and was passed over")
            continue
        cp.notes += passed_over
        return cp
    raise SaveError(f"{trial_dir}: the trial has no checkpoint to resume from")


def _trial_dirs(run_dir: Path) -> list[Path]:
    out = []
    for child in run_dir.iterdir():
        if child.is_dir() and child.name.startswith("trial_") and child.name[6:].isdigit():
            out.append((int(child.name[6:]), child))
    return [p for _, p in sorted(out)]


def resolve_source(source: str | Path, saves_dir: Path | str) -> Checkpoint:
    """The checkpoint SOURCE names (see the module docstring). ``SaveError`` if none."""
    text = str(source)
    named = Path(saves_dir) / text
    if text and "/" not in text and os.sep not in text and (named / SAVE_FILE).is_file():
        return read_checkpoint(named / START_NAME)
    path = Path(text).expanduser()
    if path.is_file():
        return read_checkpoint(path)
    if path.is_dir():
        if (path / SAVE_FILE).is_file():
            return read_checkpoint(path / START_NAME)
        if (path / "checkpoints").is_dir() or (path / "start").is_dir() or (path / "turns.jsonl").exists():
            return newest_checkpoint(path)
        trials = _trial_dirs(path)
        if trials:
            return newest_checkpoint(trials[-1])
        raise SaveError(f"{path}: not a save, a trial folder or a run folder")
    raise SaveError(f"{text}: no save of that name in {saves_dir}, and no such file or folder")


# --------------------------------------------------------------------------
# Provenance
# --------------------------------------------------------------------------


def _run_config(run_dir: Path) -> dict[str, Any]:
    try:
        with open(run_dir / "config.toml", "rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def source_info(cp: Checkpoint) -> dict[str, Any]:
    """Where ``cp`` came from, as plain data for ``run.json``, ``trial.json`` and ``save.json``:
    run and trial folder names, turn, checkpoint file, the model and help switches that
    played up to it, the harness commit, and the source trial's own ``resumed_from`` (so a
    chain of resumes can be followed back). For a named save, what its ``save.json`` says
    plus the save's name."""
    if cp.save is not None:
        info = dict(cp.save.get("source") or {})
        info["save"] = cp.save.get("name")
        info["turn"] = cp.turn
        return info
    info: dict[str, Any] = {
        "run": cp.run_dir.name if cp.run_dir is not None else None,
        "trial": cp.trial_dir.name if cp.trial_dir is not None else None,
        "turn": cp.turn,
        "checkpoint": cp.state.name if cp.kind != "start" else f"start/{cp.state.name}",
        "model": None,
        "preset": None,
        "switches": None,
        "scenario": None,
        "harness_git_commit": None,
    }
    if cp.run_dir is not None:
        config = _run_config(cp.run_dir)
        model = config.get("model") if isinstance(config.get("model"), dict) else {}
        help_ = config.get("help") if isinstance(config.get("help"), dict) else {}
        info["model"] = model.get("name")
        info["preset"] = help_.get("preset")
        info["switches"] = {k: v for k, v in help_.items() if isinstance(v, bool)} or None
        run_info = _read_json(cp.run_dir / "run.json")
        if isinstance(run_info, dict):
            prov = run_info.get("provenance") if isinstance(run_info.get("provenance"), dict) else {}
            info["harness_git_commit"] = prov.get("harness_git_commit")
            sc = run_info.get("scenario") if isinstance(run_info.get("scenario"), dict) else {}
            info["scenario"] = sc.get("name")
    if cp.trial_dir is not None:
        trial = _read_json(cp.trial_dir / "trial.json")
        earlier = trial.get("resumed_from") if isinstance(trial, dict) else None
        if earlier is None:
            earlier = (_read_json(cp.trial_dir / "start" / "source.json") or None) if cp.trial_dir else None
        if isinstance(earlier, dict):
            info["resumed_from"] = earlier
    return info


def describe_source(info: dict[str, Any]) -> str:
    """One line for a ``source_info`` dict: ``save 'x' (run/trial_1, turn 200, model m)``."""
    where = "/".join(str(info[k]) for k in ("run", "trial") if info.get(k))
    bits = [where] if where else []
    bits.append(f"turn {info.get('turn')}")
    if info.get("model"):
        bits.append(f"model {info['model']}")
    if info.get("save"):
        return f"save {info['save']!r} (" + ", ".join(bits) + ")"
    return ", ".join(bits)


# --------------------------------------------------------------------------
# Notes from before checkpoints kept a copy
# --------------------------------------------------------------------------


def notes_at_checkpoint(cp: Checkpoint, dest: Path) -> tuple[int, str | None] | None:
    """Write the notes as they stood at ``cp`` to ``dest`` and return ``(count, remark)``,
    or None when there are none to be had. Uses the checkpoint's own copy; a checkpoint
    from before copies were kept falls back to the notes in its trial's ``notes.md`` stamped
    at or before its turn (notes the cap had already dropped by then may be among them, and
    notes it dropped later are lost), and ``remark`` says so."""
    from harness.core.memory import Notes  # here, so that reading a save needs nothing else

    big = 10**9
    if cp.notes_path is not None:
        notes = Notes.load(cp.notes_path, big)
        shutil.copyfile(cp.notes_path, dest)
        return len(notes), None
    if cp.trial_dir is None or not (cp.trial_dir / "notes.md").is_file():
        return None
    kept = Notes(big, dest)
    for note in Notes.load(cp.trial_dir / "notes.md", big).notes:
        if note.turn <= cp.turn:
            kept.add(note.text, note.turn, note.location)
    if not len(kept):
        return None
    return len(kept), (
        f"the checkpoint has no copy of the notes (it is older than such copies), so the "
        f"{len(kept)} notes in {cp.trial_dir.name}/notes.md stamped at or before turn {cp.turn} were taken"
    )


# --------------------------------------------------------------------------
# Named saves
# --------------------------------------------------------------------------


def check_name(name: str) -> str:
    """A save name is letters, digits, ``.``, ``_`` and ``-``, starting with a letter or digit."""
    if not _NAME_OK.match(name or ""):
        raise SaveError(
            f"{name!r} is not a usable save name: use letters, digits, '.', '_' and '-' "
            "(at most 80, starting with a letter or digit)"
        )
    return name


def write_save(
    cp: Checkpoint,
    saves_dir: Path | str,
    name: str,
    *,
    game: dict[str, Any] | None = None,
    force: bool = False,
    created_at: str | None = None,
) -> Path:
    """Copy ``cp`` into ``<saves_dir>/<name>/`` with a ``save.json`` and return that folder.

    ``save.json``: ``v``, ``name``, ``created_at``, ``turn``, ``frames``, ``source``
    (``source_info``) and ``game`` (what the adapter said about the game: location,
    party, badges, milestones ...; ``cp.game`` when not given). A name that exists is
    refused unless ``force``. The folder is built beside the target and renamed into
    place, so a save is never half written."""
    check_name(name)
    saves_dir = Path(saves_dir)
    target = saves_dir / name
    if target.exists() and not force:
        raise SaveError(f"a save named {name!r} already exists in {saves_dir} (use --force to replace it)")
    saves_dir.mkdir(parents=True, exist_ok=True)
    tmp = saves_dir / f".{name}.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    copy_checkpoint(cp.state, tmp, START_NAME)
    data = {
        "v": SAVE_VERSION,
        "name": name,
        "created_at": created_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "turn": cp.turn,
        "frames": cp.frames,
        "source": source_info(cp),
        "game": dict(game) if game else cp.game,
    }
    (tmp / SAVE_FILE).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if target.exists():
        old = saves_dir / f".{name}.old"
        if old.exists():
            shutil.rmtree(old)
        os.replace(target, old)
        os.replace(tmp, target)
        shutil.rmtree(old)
    else:
        os.replace(tmp, target)
    return target


def list_saves(saves_dir: Path | str) -> list[dict[str, Any]]:
    """Every named save's ``save.json`` (with ``path`` added), newest first."""
    saves_dir = Path(saves_dir)
    out: list[dict[str, Any]] = []
    if not saves_dir.is_dir():
        return out
    for child in saves_dir.iterdir():
        if child.name.startswith(".") or not child.is_dir():
            continue
        data = _read_json(child / SAVE_FILE)
        if isinstance(data, dict):
            out.append({**data, "path": str(child)})
    return sorted(out, key=lambda d: (str(d.get("created_at") or ""), str(d.get("name"))), reverse=True)


def format_saves(saves: list[dict[str, Any]]) -> str:
    """A table of saves: name, turn, location, party, model, date."""
    head = ["name", "turn", "location", "party", "model", "date"]
    rows = []
    for s in saves:
        game = s.get("game") if isinstance(s.get("game"), dict) else {}
        source = s.get("source") if isinstance(s.get("source"), dict) else {}
        rows.append([
            str(s.get("name")),
            str(s.get("turn")),
            str(game.get("location") or "?"),
            str(game.get("party") or "?"),
            str(source.get("model") or "?"),
            str(s.get("created_at") or "?").replace("T", " ")[:16],
        ])
    widths = [max(len(head[i]), *(len(r[i]) for r in rows)) if rows else len(head[i]) for i in range(len(head))]
    fmt = lambda row: "  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip()  # noqa: E731
    return "\n".join([fmt(head), fmt(["-" * w for w in widths]), *map(fmt, rows)])


def last_logged_turn(trial_dir: Path) -> int | None:
    """The number of the last turn in the trial's ``turns.jsonl`` (read from the end of the file), or None."""
    try:
        with open(Path(trial_dir) / "turns.jsonl", "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 4_000_000))
            chunk = fh.read()
    except OSError:
        return None
    for line in reversed(chunk.split(b"\n")):
        if not line.strip():
            continue
        try:
            turn = json.loads(line).get("turn")
        except (ValueError, AttributeError):
            continue  # a torn last line, or the cut start of the chunk
        if isinstance(turn, int) and not isinstance(turn, bool):
            return turn
    return None


def closing_lines(trial_dir: Path, command: str | None) -> list[str]:
    """What is on disk when a run ends and how to go on, read from the trial folder and never assumed:
    a "Saved through turn N (file)." line (naming the turns played after it when the newest checkpoint is
    older than the last logged turn) and, when ``command`` is given, "To continue: ..."."""
    trial_dir = Path(trial_dir)
    shown = lambda p: p.relative_to(trial_dir.parent).as_posix() if p.is_relative_to(trial_dir.parent) else str(p)  # noqa: E731
    last = last_logged_turn(trial_dir)
    trial = _read_json(trial_dir / "trial.json")
    because = trial.get("stopped_because") if isinstance(trial, dict) else None
    if because:  # the spending limit: said first
        return [f"Stopped: {because}"] + _saved_lines(trial_dir, command, shown, last)
    return _saved_lines(trial_dir, command, shown, last)


def _saved_lines(trial_dir: Path, command: str | None, shown: Callable[[Path], str], last: int | None) -> list[str]:
    try:
        cp = newest_checkpoint(trial_dir)
    except SaveError:
        return [f"Nothing was saved: {shown(trial_dir)} has no checkpoint (no turn was finished)."]
    if cp.kind == "start":
        lines = [f"No turn of this trial was saved; the game it started from is at {shown(cp.state)} (turn {cp.turn})."]
    else:
        lines = [f"Saved through turn {cp.turn} ({shown(cp.state)})."]
        if last is not None and last > cp.turn:
            lost = f"turn {cp.turn + 1}" if last == cp.turn + 1 else f"turns {cp.turn + 1} to {last}"
            lines.append(f"Lost: {lost} {'was' if last == cp.turn + 1 else 'were'} played but not saved; "
                         f"continuing plays {'it' if last == cp.turn + 1 else 'them'} again from turn {cp.turn}.")
    if command:
        lines.append(f"To continue: {command}")
    return lines
