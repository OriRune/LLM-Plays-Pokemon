"""What the model remembers between turns: a window of recent turns and notes.

Nothing here knows about help switches. The prompt builder decides what of
this the model is shown.

``History`` keeps the last N turns (``config.prompt.history_length``) and
keeps the entries that left the window, because a later summary feature will
fold them into a running summary.

``Notes`` holds the model's own notes. Each note is stamped with the turn
number and a location. The set is capped (``config.prompt.notes_cap_tokens``),
oldest dropped first, and written to ``notes.md`` after every change so that a
checkpoint reload, or a person, can read it.

The notes file, one note per line::

    # Notes
    <comment line>
    - [turn 12, Pallet Town] The door on the left is locked.
    - [turn 15] A note stamped without a location.

Notes are model-written, so they are untrusted. Every note is flattened to one
line when it is added (all whitespace and control characters, including line
and paragraph separators, become single spaces). A note therefore cannot start
a new line in the file, and a heading or a fake stamp inside it is only text:
on load the stamp is read from the start of the line, once, and everything
after it is the note.

Standard library only, apart from ``harness.core.interfaces`` and
``harness.core.config``.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from harness.core.interfaces import ActResult, Button, Press

if TYPE_CHECKING:
    from harness.core.config import Config

__all__ = [
    "History",
    "HistoryEntry",
    "Note",
    "Notes",
    "clean_line",
    "estimate_tokens",
]


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

_WHITESPACE_AND_CONTROL = re.compile(r"[\s\x00-\x1f\x7f-\x9f  ]+")


def clean_line(text: str) -> str:
    """Flatten ``text`` to one line: every run of whitespace or control
    characters becomes one space, and the ends are trimmed."""
    return _WHITESPACE_AND_CONTROL.sub(" ", text).strip()


def estimate_tokens(text: str) -> int:
    """Estimated token count: characters divided by 4, rounded up.

    This is an estimate only. There is no tokenizer for arbitrary local
    models, so the real count differs by model, usually by tens of percent.
    """
    return -(-len(text) // 4)


# --------------------------------------------------------------------------
# History
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class HistoryEntry:
    """One finished turn."""

    turn: int
    requested: tuple[Press, ...]
    """What the model asked for, as it wrote it."""
    executed: tuple[Button, ...]
    """Presses actually sent, in order. Shorter than requested after a stop."""
    stop_event: str | None
    """Why the sequence ended early, or None."""
    feedback: str
    """The one-line feedback the adapter wrote for this turn."""

    @classmethod
    def from_act(cls, turn: int, requested: tuple[Press, ...] | list[Press], result: ActResult) -> "HistoryEntry":
        return cls(
            turn=turn,
            requested=tuple(requested),
            executed=tuple(result.executed),
            stop_event=result.stop_event,
            feedback=result.feedback,
        )


class History:
    """The last ``length`` turns, oldest first, plus the turns that fell out."""

    def __init__(self, length: int):
        if isinstance(length, bool) or not isinstance(length, int) or length < 1:
            raise ValueError(f"history length must be an integer of at least 1, got {length!r}")
        self.length = length
        self._window: list[HistoryEntry] = []
        self._evicted: list[HistoryEntry] = []

    @classmethod
    def from_config(cls, config: "Config") -> "History":
        return cls(config.prompt.history_length)

    def add(self, entry: HistoryEntry) -> HistoryEntry | None:
        """Append ``entry``. Returns the entry pushed out of the window, if any."""
        self._window.append(entry)
        if len(self._window) > self.length:
            pushed = self._window.pop(0)
            self._evicted.append(pushed)
            return pushed
        return None

    @property
    def entries(self) -> tuple[HistoryEntry, ...]:
        """The entries inside the window, oldest first."""
        return tuple(self._window)

    @property
    def evicted(self) -> tuple[HistoryEntry, ...]:
        """Entries that left the window and were not drained yet, oldest first."""
        return tuple(self._evicted)

    def drain_evicted(self) -> tuple[HistoryEntry, ...]:
        """Return the evicted entries and forget them. For the summary feature."""
        out = tuple(self._evicted)
        self._evicted.clear()
        return out

    def __len__(self) -> int:
        return len(self._window)


# --------------------------------------------------------------------------
# Notes
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Note:
    turn: int
    location: str | None
    text: str

    def render(self, show_location: bool = True) -> str:
        """The note as one line, as it is written to the file."""
        place = f", {self.location}" if show_location and self.location else ""
        return f"- [turn {self.turn}{place}] {self.text}"


_NOTE_LINE = re.compile(r"\A- \[turn (\d+)(?:, ([^\]]*))?\] (.+)\Z")
_FILE_HEADER = (
    "# Notes\n"
    "<!-- Written by the harness, one note per line: - [turn N, place] text -->\n"
)


def _clean_location(location: str | None) -> str | None:
    if location is None:
        return None
    flat = clean_line(location).replace("[", "(").replace("]", ")")
    return flat or None


class Notes:
    """The model's persistent notes, stamped, capped and saved to ``notes.md``.

    The cap is an estimate: tokens are counted as characters / 4 (see
    ``estimate_tokens``) over the lines as written to the file, newline
    included. The cap does not depend on any help switch, so the same notes
    survive whatever the prompt shows.

    A note that alone is longer than the cap is cut and ends in ``...``;
    ``add`` returns the stored note so the caller can see that. Notes dropped
    to stay under the cap are listed in ``last_dropped`` after each ``add``.
    """

    def __init__(self, cap_tokens: int, path: Path | str | None = None):
        if isinstance(cap_tokens, bool) or not isinstance(cap_tokens, int) or cap_tokens < 1:
            raise ValueError(f"notes cap must be an integer of at least 1, got {cap_tokens!r}")
        self.cap_tokens = cap_tokens
        self.path = Path(path) if path is not None else None
        self._notes: list[Note] = []
        self.last_dropped: tuple[Note, ...] = ()

    @classmethod
    def from_config(cls, config: "Config", path: Path | str | None = None) -> "Notes":
        """Notes for a run. Loads ``path`` if it already exists."""
        cap = config.prompt.notes_cap_tokens
        if path is not None and Path(path).is_file():
            return cls.load(path, cap)
        return cls(cap, path)

    # --- reading ---------------------------------------------------------

    @property
    def notes(self) -> tuple[Note, ...]:
        """Current notes, oldest first."""
        return tuple(self._notes)

    def __len__(self) -> int:
        return len(self._notes)

    def render(self, show_location: bool = True) -> list[str]:
        """One line per note, oldest first."""
        return [n.render(show_location) for n in self._notes]

    def estimated_tokens(self) -> int:
        return self._tokens(self._notes)

    # --- writing ---------------------------------------------------------

    def add(self, text: str, turn: int, location: str | None = None) -> Note | None:
        """Stamp and store a note, apply the cap, save.

        ``text`` is flattened to one line. Returns the stored note, or None
        when nothing can be stored (the text is empty after flattening, or
        the cap is too small for even one character).
        """
        if isinstance(turn, bool) or not isinstance(turn, int) or turn < 0:
            raise ValueError(f"turn must be a non-negative integer, got {turn!r}")
        flat = clean_line(text)
        if not flat:
            return None
        note = self._fit(Note(turn=turn, location=_clean_location(location), text=flat))
        if note is None:
            return None
        self._notes.append(note)
        self.last_dropped = self._apply_cap()
        self.save()
        return note

    def save(self) -> None:
        """Write ``notes.md`` (atomically). Does nothing without a path."""
        if self.path is None:
            return
        body = _FILE_HEADER + "".join(line + "\n" for line in self.render())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, self.path)

    @classmethod
    def load(cls, path: Path | str, cap_tokens: int) -> "Notes":
        """Read notes back from ``path``.

        Only lines that start with a stamp are notes; the heading, comments
        and anything a person typed that is not in note format are ignored.
        The cap is applied, but the file is not rewritten until the next add.
        """
        notes = cls(cap_tokens, path)
        for raw in Path(path).read_text(encoding="utf-8", errors="replace").split("\n"):
            match = _NOTE_LINE.match(raw.rstrip("\r"))
            if match:
                turn, location, text = match.groups()
                notes._notes.append(Note(int(turn), _clean_location(location), clean_line(text)))
        notes._notes = [n for n in notes._notes if n.text]
        notes._apply_cap()
        return notes

    # --- internals -------------------------------------------------------

    @staticmethod
    def _tokens(notes: list[Note]) -> int:
        return estimate_tokens("".join(n.render() + "\n" for n in notes))

    def _fit(self, note: Note) -> Note | None:
        """Cut a note that could never fit under the cap on its own. Returns
        None when not even one character of text fits beside the stamp."""
        room = self.cap_tokens * 4 - len(replace(note, text="").render()) - 1
        if len(note.text) <= room:
            return note
        if room <= 3:
            cut = note.text[: max(room, 0)].rstrip()
        else:
            cut = note.text[: room - 3].rstrip() + "..."
        return replace(note, text=cut) if cut else None

    def _apply_cap(self) -> tuple[Note, ...]:
        dropped: list[Note] = []
        while self._notes and self._tokens(self._notes) > self.cap_tokens:
            dropped.append(self._notes.pop(0))
        return tuple(dropped)

