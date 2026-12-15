"""The operator's file protocol: how a person (by hand, or through the watch window) tells a
running trial what to do. The turn loop reads these files; see ``harness.core.loop.Operator``
for what each command does and when it is applied.

Everything lives in the trial's ``operator/`` folder::

    operator/
        inbox/                  the queue: one file per command
            00001764331234567890123-4711-000001-press.txt
            ...
        hint.txt                plain files for hand use, one command each (see below)
        goals.txt, command.txt, press.txt, pause.txt, resume.txt, step.txt, release.txt,
        load_checkpoint.txt
        save.txt                a checkpoint request (read at the end of a turn, or at once while paused)
        status.json             written by the loop: paused or not, the next turn, presses so far
        NEEDS_HELP              written by the loop when the stuck detector asks for a human

The queue (``inbox/``). A command is one file named ``<time ns>-<pid>-<seq>-<kind>.txt``
holding the command's text. The writer creates it under a dot name in the same folder and
renames it into place (``write_command``), so a reader never sees half a file, and the name
sorts in the order the writer made them (nanosecond clock, then the writer's own counter). The
loop is the only reader: it lists the finished names in sorted order, reads one, removes it and
only then applies it. So no command is applied twice, and none is lost unless the process dies
between reading and applying that one command. Two writers (the window and a shell) may write at
the same time; each file is whole, and commands from both keep each writer's own order.

Plain files (for a shell). ``<kind>.txt`` in ``operator/`` is one command of that kind
(``load_checkpoint.txt`` is the kind ``checkpoint_load``). The loop claims such a file by renaming
it into the queue (a new name, ordered after everything already queued), so a file written again
later is a new command, never mixed with the old one. Write it in one go (``echo ... > hint.txt``)
or, to be safe against a half-written read, write it elsewhere and ``mv`` it in.
``python -m harness operator`` writes the queue properly.

Kinds and their text:

- ``pause``, ``resume``, ``step``, ``release`` (give the controls back): no text.
- ``press``: one or more button names (``A B UP``, also ``A,B``); each is one press.
- ``hint``: the text for the next prompt.
- ``goals``, ``side_goals``, ``set_aside``: one goal per line (at most 5; an empty text clears the list). A
  ``goals`` replacement does not move the old goals to the ``set_aside`` list; a ``set_aside`` one edits that list.
- ``hint_end``: no text. Every hint given before it, shown or waiting, is off from the next prompt on (its turns
  are cut short); a hint queued after it is shown as usual. It takes help away, so it assists nothing.
- ``pinned``: one goal per line (at most 5; an empty text clears the list). The goals only the operator can
  change: the prompt shows them before the model's own goals and nothing the model writes changes them. Each
  is shown whole up to ``memory.PINNED_GOAL_CHARS`` (600) characters; a longer one is cut after its last
  whole sentence and marked "(cut)". ``python -m harness operator ... pinned`` says so when it sends one
  (``pinned_notes``), and the loop's answer (the ``operator`` event's result) names the goal (WP8.57).
- ``command``: one line for the adapter's ``operator_command``.
- ``tip``: a tip to show from the next prompt on (WP8.29): JSON ``{"text": "...", "places": ["Mt. Moon"],
  "turns": 50}`` (places and turns optional), or plain text where lines ``places: Mt. Moon, Route 4`` and
  ``turns: 50`` set those and the other lines are the tip (``harness.core.tips.operator_tip``).
- ``tip_edit``: a tip's number, then a tip as for ``tip``: replaces that tip's text, places and turns.
- ``tip_on``, ``tip_off``: a tip's number (a tip that is off is kept but not shown). ``tip_remove``: a
  tip's number, or ``all``. Numbers are as the window and ``status.json`` list them (config tips 1, 2, ...).
- ``checkpoint_load``: the file name of a checkpoint in the trial's ``checkpoints/``.
- ``quit``: no text. At the next turn boundary (at once while paused) the loop writes a kept checkpoint
  (``manual_<turn>.state``, as ``save.txt`` does), ends the trial as ``stopped`` and the run there. It does
  not make the trial assisted; ``interventions.jsonl`` gets a ``quit`` entry.
- ``cards`` (WP8.36): no text. The loop asks the adapter for its info cards (``inspect_cards``: the party in
  full, the bag, badges, money, the place) and sends them to the observer as a ``cards`` event, at the next
  turn boundary or at once while paused. Reads only; nothing is pressed, nothing is logged as an intervention.
- ``inspect_start``, ``inspect_press`` (button names, as for ``press``), ``inspect_end`` (WP8.36, "look around"):
  ``inspect_start`` pauses the run and snapshots the game (``adapter.snapshot()``); each ``inspect_press`` is one
  press into that game, written as no turn and shown to no model; ``inspect_end`` (or any command that is not one
  of these, ``cards`` or ``pause``) puts the game back (``adapter.restore``) and checks it. ``interventions.jsonl``
  gets one ``inspect`` entry (not an assisting kind) when the game was put back exactly, else one
  ``inspect_unrestored`` entry (assisting).

``save.txt`` is not part of the queue: a save changes nothing, so its order does not matter (see
``Operator.take_save`` in the loop).
"""
from __future__ import annotations

import itertools
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

INBOX = "inbox"
STATUS_FILE = "status.json"

KINDS: tuple[str, ...] = ("pause", "resume", "step", "release", "press", "hint", "hint_end", "goals", "side_goals", "set_aside", "pinned", "command", "checkpoint_load", "quit",
                         "tip", "tip_edit", "tip_on", "tip_off", "tip_remove",
                         "cards", "inspect_start", "inspect_press", "inspect_end")
"""Every command kind the queue carries."""

PLAIN_FILES: dict[str, str] = {
    "load_checkpoint.txt": "checkpoint_load",
    **{f"{kind}.txt": kind for kind in KINDS if kind != "checkpoint_load"},
}
"""Plain file name in ``operator/`` -> the kind it carries."""

_NAME = re.compile(r"^\d{1,25}-\d+-\d+-([a-z_]+)\.txt$")
_counter = itertools.count(1)


@dataclass(frozen=True)
class OperatorCommand:
    """One command read from the operator folder."""

    kind: str
    text: str


def pinned_notes(text: str) -> list[str]:
    """What a ``pinned`` command's text will lose when the loop applies it: one line per goal shown cut
    (over ``memory.PINNED_GOAL_CHARS``) or dropped (past ``memory.MAX_PINNED``); empty when every goal is
    kept whole. The goals are the text's lines, as the loop reads them (WP8.57)."""
    from harness.core.memory import pinned_cuts

    return pinned_cuts([" ".join(line.split()) for line in text.splitlines() if line.strip()])


def inbox_dir(operator_dir: Path | str) -> Path:
    return Path(operator_dir) / INBOX


def write_command(operator_dir: Path | str, kind: str, text: str = "") -> Path:
    """Queue one command for the trial whose operator folder is ``operator_dir`` (atomically, see
    the module docstring). Returns the file written. Raises ValueError for an unknown kind."""
    if kind not in KINDS:
        raise ValueError(f"unknown operator command {kind!r}; expected one of {', '.join(KINDS)}")
    inbox = inbox_dir(operator_dir)
    inbox.mkdir(parents=True, exist_ok=True)
    name = f"{time.time_ns():025d}-{os.getpid()}-{next(_counter):06d}-{kind}.txt"
    tmp = inbox / f".{name}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    final = inbox / name
    os.replace(tmp, final)
    return final


def quit_waiting(operator_dir: Path | str) -> bool:
    """A ``quit`` is queued and not yet taken. Reads names only; the queue is left as it is."""
    try:
        return any(p.name.endswith("-quit.txt") and not p.name.startswith(".") for p in inbox_dir(operator_dir).iterdir())
    except OSError:
        return False


def claim_plain_files(operator_dir: Path | str) -> None:
    """Move every plain ``<kind>.txt`` in ``operator_dir`` into the queue (a rename, so the file
    is claimed whole and a later write of the same name is a new command)."""
    operator_dir = Path(operator_dir)
    inbox = inbox_dir(operator_dir)
    for plain, kind in PLAIN_FILES.items():
        path = operator_dir / plain
        if not path.is_file():
            continue
        inbox.mkdir(parents=True, exist_ok=True)
        target = inbox / f"{time.time_ns():025d}-{os.getpid()}-{next(_counter):06d}-{kind}.txt"
        try:
            os.replace(path, target)
        except FileNotFoundError:
            continue  # someone else took it


def read_commands(operator_dir: Path | str) -> list[OperatorCommand]:
    """Take every finished command from the queue, oldest first, removing each file as it is read.
    Plain files are claimed first. A file whose name is not a command is removed and reported as
    kind ``unknown`` with its name as the text."""
    claim_plain_files(operator_dir)
    inbox = inbox_dir(operator_dir)
    try:
        names = sorted(n for n in os.listdir(inbox) if not n.startswith("."))
    except FileNotFoundError:
        return []
    out: list[OperatorCommand] = []
    for name in names:
        path = inbox / name
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except (FileNotFoundError, IsADirectoryError):
            continue
        path.unlink(missing_ok=True)
        match = _NAME.match(name)
        kind = match.group(1) if match else ""
        out.append(OperatorCommand(kind, text) if kind in KINDS else OperatorCommand("unknown", name))
    return out


def write_status(operator_dir: Path | str, status: dict[str, Any]) -> None:
    """``status.json``: what the loop is doing, for a person at a shell (written atomically)."""
    path = Path(operator_dir) / STATUS_FILE
    tmp = path.with_name("." + path.name + ".tmp")
    tmp.write_text(json.dumps(status) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def read_status(operator_dir: Path | str) -> dict[str, Any] | None:
    try:
        data = json.loads((Path(operator_dir) / STATUS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None
