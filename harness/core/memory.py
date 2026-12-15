"""What the model remembers between turns: recent turns, notes and the knowledge base.

Nothing here knows about help switches. The prompt builder decides what of
this the model is shown.

``History`` keeps the last N turns (``config.prompt.history_length``), more
while an episode is going on (``episode_history_length``), and keeps the
entries that left the N-turn window, because a later summary feature will fold
them into a running summary.

``Notes`` holds the model's own notes. Each note is stamped with the turn
number and a location. The set is capped (``config.prompt.notes_cap_tokens``),
oldest dropped first, and written to ``notes.md`` after every change so that a
checkpoint reload, or a person, can read it.

The notes file, one note per line::

    # Notes
    <comment line>
    - [turn 12, Pallet Town] The door on the left is locked.
    - [turn 15] A note stamped without a location.

``KnowledgeBase`` is the stronger memory behind the ``knowledge_base``
switch (see the spec's "Knowledge base"): an ordered list of at most
``MAX_GOALS`` goals and named entries the model writes, replaces and deletes.
Nothing is dropped silently: past the entry cap a new entry is refused, and a
text past the length cap is cut, and each ``Change`` says so. It is saved to
``knowledge.json`` after every change. ``match_entries`` is the one pure
function that ranks entries against the text the model is shown; swap it to
change how entries are chosen. ``TranscriptTurn`` keeps what happened in a
turn for the reflection call.

Each entry carries the location label of the turn that wrote it (``Entry.place``, an opaque string the
core never interprets; ``knowledge.json`` has it only when known) and may carry a basis (``BASES``: saw,
told, guess), as the write said. A write
(entry or place note) that is a copy of the running status the model is shown is refused:
``restate_share`` is the share of the text's words and numbers that also occur in the shown text,
``prompt.knowledge_restate_share`` the threshold, and ``copies_status`` tells a copy of amounts that run
from something that happened or was learned (WP8.61). Place notes
(switch ``place_notes``) are short lists per place: a note is added, never replacing the list;
a rewording (``is_note_rewording``) replaces the note it rewords, and past ``prompt.place_notes_max``
the oldest is dropped. Every one of these is a ``Change`` in the log.

Past ``prompt.knowledge_max_entries`` a new entry is refused (``prompt.knowledge_full`` ``refuse``, the
default), or (``archive``, WP8.61) it is taken and the entry that has gone longest without being written,
shown in full or recalled is put away: kept in ``knowledge.json``, out of the list of names, still found by
``recall`` and by matching, which bring it back.

A goal's stamp (``GoalStamp``) may also carry ``about``: the location label the goal's own text points
at, as the adapter's ``place_of`` said when the goal was first written (or reworded), which can differ
from the place it was written in. The knowledge base also keeps the model's latest ``next``
(``NextPlan``: what it said it would do differently, with the turn), saved in ``knowledge.json``.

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

import json
import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from harness.core.claims import strip_claim_lines
from harness.core.config import KNOWLEDGE_FULL
from harness.core.interfaces import Action, ActResult, Button, GoTo, Press, WalkTo

if TYPE_CHECKING:
    from harness.core.config import Config

__all__ = [
    "BASES",
    "Change",
    "CharacterSheet",
    "clean_sheet",
    "cut_sheet",
    "sheet_over_cap",
    "sheet_words",
    "drop_name_lines",
    "sheet_from_value",
    "Entry",
    "GoalReview",
    "History",
    "HistoryEntry",
    "KnowledgeBase",
    "MAX_GOALS",
    "NextPlan",
    "Note",
    "Notes",
    "PlaceNote",
    "TranscriptTurn",
    "VERDICTS",
    "Verdict",
    "LadderRecord",
    "WaitingGoal",
    "clean_line",
    "cut_text",
    "estimate_tokens",
    "is_note_rewording",
    "is_rewording",
    "match_entries",
    "match_words",
    "name_key",
    "parse_basis",
    "resolve_review",
    "restate_share",
    "review_label",
    "SaidComment",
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
    requested: tuple[Action, ...]
    """What the model asked for, as it wrote it."""
    executed: tuple[Button | WalkTo | GoTo, ...]
    """Presses actually sent, in order. Shorter than requested after a stop."""
    stop_event: str | None
    """Why the sequence ended early, or None."""
    feedback: str
    """The one-line feedback the adapter wrote for this turn."""
    comment: str | None = None
    """The comment the model made this turn (``commentary`` switch), as kept after any cut.
    The prompt shows it in the history only when that switch is on."""
    seen_text: tuple[str, ...] = ()
    """Text that went by while the turn's presses ran (``ActResult.seen_text``), one
    string per box. The prompt shows it in the history only under ``dialog_text``."""
    episode: str | None = None
    """``Observation.episode`` of the observation this turn was decided on."""
    by_operator: bool = False
    """A human pressed these buttons (a manual turn of the operator console), not the model."""
    comment_repeat: int | None = None
    """The turn whose comment this turn's comment repeats word for word (``same_words``); the prompt
    then says so in place of the comment. None for a comment that is new, or none."""
    skipped: str | None = None
    """Set when nothing was pressed because no reply could be used: the reason (a reply reason code,
    ``model_error:<kind>`` or ``no reply``). The prompt words it with ``reply.skipped_turn_text``."""
    reasoning: str | None = None
    """The ``reasoning`` of the reply this turn played, as the model wrote it (WP8.30). The prompt shows it
    on the newest ``prompt.reasoning_turns`` lines that have one (off by default)."""

    @classmethod
    def from_act(
        cls,
        turn: int,
        requested: tuple[Action, ...] | list[Action],
        result: ActResult,
        comment: str | None = None,
        episode: str | None = None,
        comment_repeat: int | None = None,
        reasoning: str | None = None,
    ) -> "HistoryEntry":
        return cls(
            turn=turn,
            requested=tuple(requested),
            executed=tuple(result.executed),
            stop_event=result.stop_event,
            feedback=result.feedback,
            comment=comment or None,
            seen_text=tuple(t for t in result.seen_text if t),
            episode=episode,
            comment_repeat=comment_repeat if comment else None,
            reasoning=reasoning or None,
        )

    @classmethod
    def skipped_turn(cls, turn: int, reason: str, episode: str | None = None) -> "HistoryEntry":
        """A turn in which nothing was pressed because no reply could be used."""
        return cls(turn=turn, requested=(), executed=(), stop_event=None, feedback="", episode=episode, skipped=reason)


class History:
    """The last ``length`` turns, oldest first, plus the turns that fell out.

    ``entries`` is always the last ``length`` turns. To serve ``shown`` the
    object keeps up to ``max(length, episode_length)`` turns; ``evicted`` and
    ``add``'s return value still follow the ``length`` window alone.
    """

    def __init__(self, length: int, episode_length: int | None = None):
        if isinstance(length, bool) or not isinstance(length, int) or length < 1:
            raise ValueError(f"history length must be an integer of at least 1, got {length!r}")
        if episode_length is None:
            episode_length = length
        if isinstance(episode_length, bool) or not isinstance(episode_length, int) or episode_length < 1:
            raise ValueError(f"episode history length must be an integer of at least 1, got {episode_length!r}")
        self.length = length
        self.episode_length = max(length, episode_length)
        self._kept: list[HistoryEntry] = []
        self._evicted: list[HistoryEntry] = []
        self._run = 0
        """How many turns in a row, ending with the last one added, carried the same
        label (0 when the last one had none). Counts turns that were forgotten too."""

    @classmethod
    def from_config(cls, config: "Config") -> "History":
        return cls(config.prompt.history_length, config.prompt.episode_history_length)

    def add(self, entry: HistoryEntry) -> HistoryEntry | None:
        """Append ``entry``. Returns the entry pushed out of the ``length`` window, if any."""
        previous = self._kept[-1] if self._kept else None
        if entry.episode is None:
            self._run = 0
        elif previous is not None and previous.episode == entry.episode:
            self._run += 1
        else:
            self._run = 1
        self._kept.append(entry)
        pushed = self._kept[-self.length - 1] if len(self._kept) > self.length else None
        if pushed is not None:
            self._evicted.append(pushed)
        del self._kept[: -self.episode_length]
        return pushed

    @property
    def entries(self) -> tuple[HistoryEntry, ...]:
        """The last ``length`` turns, oldest first."""
        return tuple(self._kept[-self.length :])

    def shown(self, episode: str | None) -> tuple[tuple[HistoryEntry, ...], int]:
        """The turns the prompt lists, oldest first, and how many earlier turns of
        the current episode are left out.

        Without an episode this is ``entries``. With one, it is the last ``length``
        turns, reaching further back while turns carry the same label, up to
        ``episode_length`` turns in all.
        """
        base = self.entries
        if episode is None or not self._kept or self._kept[-1].episode != episode:
            return base, 0
        take = max(len(base), min(self._run, self.episode_length))
        return tuple(self._kept[-take:]), max(self._run - take, 0)

    @property
    def evicted(self) -> tuple[HistoryEntry, ...]:
        """Entries that left the ``length`` window and were not drained yet, oldest first."""
        return tuple(self._evicted)

    def drain_evicted(self) -> tuple[HistoryEntry, ...]:
        """Return the evicted entries and forget them. For the summary feature."""
        out = tuple(self._evicted)
        self._evicted.clear()
        return out

    def __len__(self) -> int:
        return min(len(self._kept), self.length)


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


# --------------------------------------------------------------------------
# Knowledge base
# --------------------------------------------------------------------------

MAX_GOALS = 5
"""The goals are a short ordered list. The reply parser refuses a longer one."""

MAX_SIDE_GOALS = 5
"""The side goals (switch ``side_goals``) are a second short list, apart from the goals."""

MAX_SET_ASIDE = 8
"""Goals the harness keeps when the model's own write leaves them out of its goals. The oldest falls off."""

MAX_PINNED = 5
"""Goals only the operator can set or clear (``pinned``)."""

PINNED_GOAL_CHARS = 600
"""The longest pinned goal kept whole, in characters (WP8.57). Pinned goals are the operator's words, so they
have a cap of their own, not ``entry_tokens`` (60 tokens, about 240 characters, cut mid-word): a coach's
route goals had read "Go through the op..." and "Confirm..." on the prompts of the GPT-6 Luna game of Dec 9
to 10, 2026 (T19973, T20177, T22628, T23256). A longer one is cut after its last whole sentence that fits
(``cut_pinned``), marked ``PINNED_CUT_MARK``, and the operator's command and its answer say so."""

PINNED_CUT_MARK = "(cut)"
"""What ends a pinned goal ``cut_pinned`` had to shorten."""

REWORDING_THRESHOLD = 0.7
"""Two goal texts are a rewording of each other when at least this share of the words of the
shorter one is in the other (see ``is_rewording``)."""

KNOWLEDGE_VERSION = 1


def name_key(name: str) -> str:
    """How entry names are compared: flattened to one line, trimmed, case-folded."""
    return clean_line(name).casefold()


def _cut(text: str, cap_tokens: int) -> tuple[str, bool]:
    """``text`` cut to about ``cap_tokens`` tokens, ending in ``...``, and whether it was cut."""
    room = cap_tokens * 4
    if len(text) <= room:
        return text, False
    return text[: max(room - 3, 1)].rstrip() + "...", True


def cut_pinned(text: str, cap: int = PINNED_GOAL_CHARS) -> tuple[str, bool]:
    """A pinned goal within ``cap`` characters (``PINNED_GOAL_CHARS``) and whether it was cut: kept whole
    when it fits, else cut after its last whole sentence that fits with the mark (at a word when no
    sentence ends in the first third), then ``PINNED_CUT_MARK``."""
    if len(text) <= cap:
        return text, False
    room = text[: max(cap - len(PINNED_CUT_MARK) - 1, 1)]
    ends = [m.end() for m in re.finditer(r"[.!?…](?=\s)", room + " ")]
    if ends and ends[-1] >= len(room) // 3:
        kept = room[: ends[-1]]
    else:
        kept = room[: room.rfind(" ")] if " " in room else room
    return f"{kept.rstrip()} {PINNED_CUT_MARK}", True


def pinned_cuts(goals: "list[str] | tuple[str, ...]") -> list[str]:
    """One line for each goal of an operator's pinned list that will be shown cut or not at all (past
    ``MAX_PINNED``): for the operator's command to answer at once (WP8.57). Empty when all are kept whole."""
    lines: list[str] = []
    flat = [g for g in (clean_goal(x) for x in goals) if g]
    for i, goal in enumerate(flat[:MAX_PINNED], 1):
        kept, cut = cut_pinned(goal)
        if cut:
            lines.append(f"pinned goal {i} is {len(goal)} characters, over the {PINNED_GOAL_CHARS} kept: it will be "
                         f"shown as {len(kept)} characters, ending \"...{kept[-60:]}\"")
    if len(flat) > MAX_PINNED:
        lines.append(f"only the first {MAX_PINNED} pinned goals are kept; {len(flat) - MAX_PINNED} more will not be shown")
    return lines


def cut_text(text: str, cap_tokens: int) -> tuple[str, bool]:
    """``text`` cut to about ``cap_tokens`` tokens (see ``estimate_tokens``), ending in ``...``,
    and whether it was cut. Used for the model's comments."""
    return _cut(text, cap_tokens)


def _short(text: str, limit: int = 80) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


# Every tag the prompt has ever put after a goal line, in round or square brackets: "(set aside on turn
# N)", "(written in <place>, turn N)", "(written on turn N: ...)", the stale tail ": M turns ago, still not
# done?", and since WP4.10 "[in <place>; written turn N]" and "[written turn N, while in <place>]". The
# last form, open and unclosed, is what a reply cut short leaves.
_TAG_HEAD = (r"(?:set aside (?:on turn )?\d|written (?:on )?turn \d|written in [^()\[\]]*?,\s*turn \d"
             r"|written (?:\d+ turns? ago|just now)|in [^()\[\];]*;\s*written turn \d)")
#: The place half of a bracket tag, copied alone ("Talk to the man at (13,17)  [in Pallet Town]"): Gemma 12B
#: sent side goals this way, and the prompt then showed them with a second, different tag.
_PLACE_TAG = re.compile(r"\s*\[in [^()\[\];]{1,60}\]\s*$", re.IGNORECASE)
_GOAL_TAG = re.compile(r"\s*(?:\(" + _TAG_HEAD + r"[^()\[\]]*\)|\[" + _TAG_HEAD + r"[^()\[\]]*\])\s*$", re.IGNORECASE)
_GOAL_TAG_OPEN = re.compile(r"\s*[(\[](?:set aside (?:on|\d)|written (?:on |in )?|in [^()\[\];]*;\s*written)[^()\[\]]*$",
                            re.IGNORECASE)
_GOAL_TOKEN = re.compile(r"[a-z0-9]+")


def strip_aside_suffix(text: str) -> str:
    """``text`` without the tags the prompt shows after a goal, however many times repeated: a set-aside
    goal's ``(set aside on turn N)`` and every form of the stamp a goal line has carried (see
    ``_GOAL_TAG``). Small models copy them into the goals they send back, the copy is shown with another
    tag, and so on: a real run (Nov 29, 2026) grew side goals to the reply's token cap that way."""
    text = _GOAL_TAG_OPEN.sub("", text)
    while True:
        stripped = _PLACE_TAG.sub("", _GOAL_TAG.sub("", text))
        if stripped == text:
            return text.strip()
        text = stripped


strip_goal_tags = strip_aside_suffix


def clean_goal(text: str) -> str:
    """A goal flattened to one line (``clean_line``) without the tags the prompt adds after a goal
    (``strip_goal_tags``) and without a claim line copied from under it (``claims.strip_claim_lines``, WP8.38)."""
    return strip_aside_suffix(strip_claim_lines(clean_line(text)))


def _goal_tokens(text: str) -> list[str]:
    return _GOAL_TOKEN.findall(text.casefold())


def rewording_share(a: str, b: str) -> float:
    """How much two goal texts say the same (see ``is_rewording``): the share of the shorter text's
    distinct tokens that the other has, 0 when either has none."""
    ta, tb = set(_goal_tokens(a)), set(_goal_tokens(b))
    if not ta or not tb:
        return 0.0
    ka, kb = ta - STOP_WORDS or ta, tb - STOP_WORDS or tb
    return len(ka & kb) / min(len(ka), len(kb))


def is_rewording(a: str, b: str, threshold: float = REWORDING_THRESHOLD) -> bool:
    """Whether two goal texts say much the same: lower-cased, punctuation removed, words and numbers
    as tokens (``STOP_WORDS`` left out unless nothing else is left); the share of the shorter
    text's distinct tokens that the other has must be at least ``threshold``. Pure; the one place
    to swap for another comparison."""
    if not _goal_tokens(a) or not _goal_tokens(b):
        return False
    return rewording_share(a, b) >= threshold


def match_goal(text: str, goals: "list[str] | tuple[str, ...]") -> int | None:
    """The index of the goal in ``goals`` that ``text`` names: one with the same words first (see
    ``same_words``, or the same text ignoring case), else the closest rewording (``is_rewording``; the
    first of equals; never one with other numbers: the sign at (16,16) is not the one at
    (5,14)), else None. Used for ``done``, where only one goal may be taken off per item."""
    for i, goal in enumerate(goals):
        if same_words(text, goal) or name_key(text) == name_key(goal):
            return i
    best, best_share = None, 0.0
    for i, goal in enumerate(goals):
        if _other_numbers(text, goal):
            continue
        share = rewording_share(text, goal)
        if share >= REWORDING_THRESHOLD and share > best_share:
            best, best_share = i, share
    return best


def _other_numbers(a: str, b: str) -> bool:
    """Whether both texts hold numbers and not all of either's numbers are in the other."""
    na, nb = ({t for t in _goal_tokens(x) if t.isdigit()} for x in (a, b))
    return bool(na and nb) and not (na <= nb or nb <= na)


def _same_goal(a: str, b: str) -> bool:
    """Whether ``a`` names the goal ``b`` in so many words (``same_words``, or the same ``name_key``)."""
    return same_words(a, b) or name_key(a) == name_key(b)


def same_words(a: str, b: str) -> bool:
    """Whether two goal texts are the same words: the same tokens in the same order, whatever the
    case and punctuation."""
    ta = _goal_tokens(a)
    return bool(ta) and ta == _goal_tokens(b)


BASES = ("saw", "told", "guess")
"""What an entry rests on: ``saw`` (it happened on screen), ``told`` (a person or a sign said it) or
``guess`` (the model's own inference). An entry written without one, or with another value, has none."""


def parse_basis(value: object) -> str | None:
    """A basis as the model wrote it, made one of ``BASES``, or None for anything else (never an error)."""
    if not isinstance(value, str):
        return None
    key = value.strip().casefold()
    return key if key in BASES else None


@dataclass(frozen=True)
class Entry:
    """One named piece of knowledge."""

    name: str
    text: str
    written: int
    """Turn the entry was first written."""
    changed: int
    """Turn the entry was last changed."""
    basis: str | None = None
    """One of ``BASES``, as the last write said, or None."""
    place: str | None = None
    """The location label (``Observation.location``) of the turn that last wrote the text, or None
    (unknown, or an entry from before places were kept). The core never reads it as a place: it is only
    a label to show beside the entry, because coordinates start again in every place."""

    def render(self) -> str:
        return f"- {self.name}: {self.text}"

    def to_json(self) -> dict[str, object]:
        data: dict[str, object] = {"name": self.name, "text": self.text, "written": self.written, "changed": self.changed}
        if self.basis is not None:
            data["basis"] = self.basis  # absent without one, so files from before the basis read the same
        if self.place is not None:
            data["place"] = self.place  # likewise absent without one
        return data


@dataclass(frozen=True)
class PlaceNote:
    """One note on a place (switch ``place_notes``), and the turn it was written."""

    text: str
    turn: int

    def to_json(self) -> dict[str, object]:
        return {"text": self.text, "turn": self.turn}


# --------------------------------------------------------------------------
# Restating what is shown, and rewordings
# --------------------------------------------------------------------------

_TOKEN = re.compile(r"[^\W\d_]+|\d+")

PLACE_NOTE_SAME_SHARE = 0.7
"""A place note is a rewording of another when at least this share of the shorter one's tokens
(see ``restate_tokens``) occur in the other. The shorter must have two tokens or more; below that
only the same tokens count."""


def restate_tokens(text: str) -> frozenset[str]:
    """Lower-cased runs of letters and runs of digits (``Lv17`` gives ``lv`` and ``17``), minus ``STOP_WORDS``."""
    return frozenset(t for t in _TOKEN.findall(text.casefold()) if t not in STOP_WORDS)


def restate_share(text: str, shown: str) -> float:
    """The share of ``text``'s tokens (``restate_tokens``) that also occur in ``shown``: 0 for a text
    with no tokens. Pure; nothing here knows what ``shown`` is (the loop passes the facts block)."""
    tokens = restate_tokens(text)
    if not tokens:
        return 0.0
    return len(tokens & frozenset(_TOKEN.findall(shown.casefold()))) / len(tokens)


# Two numbers joined by a comma, as a coordinate is written: "(16,13)", "16, 13", "x=16, y=13".
# A slash ("20/26") is not a coordinate: it is how amounts out of a maximum are written.
_COORDINATE = re.compile(r"(?<![\d/])(\d+)\s*,\s*(?:[^\W\d_]\s*[=:]\s*)?(\d+)(?![\d/])")
_DIGITS = re.compile(r"\d+")
# A TM or HM item code: "TM40", "HM01" (the review of Dec 12, 2026: not "LV46" or "HP183", a status copy).
_CODE_NAME = re.compile(r"\b(?:TM|HM)\d{2}\b")


def coordinates_in(text: str) -> set[tuple[int, int]]:
    """The pairs of numbers ``text`` writes as a coordinate (two numbers joined by a comma)."""
    return {(int(a), int(b)) for a, b in _COORDINATE.findall(text.casefold())}


def unshown_numbers(text: str, shown: str) -> list[str]:
    """What ``text`` says in numbers that ``shown`` does not: each coordinate of ``text`` (two numbers
    joined by a comma, ``coordinates_in``) that ``shown`` does not write as a coordinate, and, when more
    than half of the distinct numbers of ``text`` occur nowhere in ``shown``, those numbers. Empty when
    the numbers are the ones shown. Pure.

    A write that names a coordinate the model was not shown, or is mostly numbers it was not shown, holds
    something it learned, not a copy of the facts, so it is never refused as a restatement
    (``KnowledgeBase._restates``). Until Nov 29, 2026 the note "Professor Oak's Lab is located at (16,13)
    in Pallet Town." was refused at share 0.5: its words were in the location line, its coordinate
    nowhere in the facts. A status copy with one number that went stale or was misread ("Growl (36/40)"
    while the facts say 35/40) is still refused: replayed over the logs of Nov 28 and 29, letting any
    unshown number through would have kept 11 such copies."""
    shown_coords = coordinates_in(shown)
    out = [f"({x},{y})" for x, y in sorted(coordinates_in(text) - shown_coords)]
    numbers = list(dict.fromkeys(_DIGITS.findall(text)))
    shown_numbers = set(_DIGITS.findall(shown))
    unshown = [n for n in numbers if n not in shown_numbers]
    if numbers and 2 * len(unshown) > len(numbers):
        out += unshown
    return out


# An amount out of a maximum ("26/38"): the one thing a facts block writes that always runs.
_AMOUNT = re.compile(r"(?<![\d/])(\d+)\s*/\s*(\d+)(?![\d/])")
# Words and numbers; a number with letters or "%" after it ("1F", "36%") is a name or a share, not an amount.
_STATUS_TOKEN = re.compile(r"[^\W\d_]+|\d+(?:%|[^\W\d_]+)?")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[^\W\d_a-z])|;\s+")
_HAPPENED = frozenset("""brought came caught dealt fell found gave got grew knew lost said sent taught told took used went
won""".split())
"""Past-tense words that do not end in "-ed"."""
_NOW = frozenset("am current currently now position still".split())


def _tells_what_happened(words: "list[str]", shown_words: "set[str]") -> bool:
    """Whether a past-tense word is among ``words``: an irregular one, or one in "-ed" that is not a form of a word
    shown ("paralyzed" beside "paralysis" is a condition, not an event)."""
    return any(w in _HAPPENED or (len(w) > 4 and w.endswith("ed") and not any(x.startswith(w[:5]) for x in shown_words))
               for w in words)


def copies_status(text: str, shown: str) -> bool:
    """Whether ``text`` is a copy of the running status in ``shown``: it tells of nothing that happened
    (``_tells_what_happened``), and at least half of it, counted in words, is sentences that

    - give an amount of ``shown`` again, beside the name it has there: one out of a maximum ("26/38", or "Kick has 12
      left" for "Kick 12/35"), or another number of a line that holds such amounts ("Hero Lv 17"),
    - give a coordinate shown as the place of this moment ("currently at (6,4)"), or
    - hold a number and no word that is not shown.

    A sentence with mostly numbers that are not shown is none of these. Pure; it knows nothing of what the lines mean.

    Until Dec 13, 2026 the share of words shown decided alone. Of 993 refusals in four long games (two of Terra's,
    Luna's, Qwen 4's) 799 were something that happened or was learned ("Caught the level 70 Mewtwo in Cerulean Cave B1F ...",
    "The stairs at (34,9) lead to ..."): names of places and of the party are in the facts, so are their numbers."""
    tokens = _STATUS_TOKEN.findall
    shown_words = set(tokens(shown.casefold()))
    if _tells_what_happened(tokens(text.casefold()), shown_words):
        return False
    pairs, coordinates = set(_AMOUNT.findall(shown)), coordinates_in(shown)
    named: list[tuple[set[str], str]] = []      # the first number of each item of a line with amounts, and its name
    for line in shown.casefold().split("\n"):
        for item in line.split(",") if _AMOUNT.search(line) else ():
            words = tokens(item)
            at = next((i for i, w in enumerate(words) if w.isdigit() and i and not words[i - 1].isdigit()), None)
            name = {w for w in words[:at] if not w[0].isdigit()} if at else set()
            if name:
                named.append((name, words[at]))

    def status(sentence: str) -> bool:
        words = tokens(sentence.casefold())
        if unshown_numbers(sentence, shown):
            return False
        if any(p in pairs for p in _AMOUNT.findall(sentence)):
            return True
        for i, number in enumerate(words):
            if number.isdigit():
                before, after = set(words[max(0, i - 5):i]), set(words[i + 1:i + 5])
                if any(number == n and (name <= before or name <= after) for name, n in named):
                    return True
        if coordinates_in(sentence) & coordinates and _NOW & set(words):
            return True
        return any(w.isdigit() for w in words) and restate_share(sentence, shown) == 1.0

    copied = whole = 0
    for sentence in _SENTENCE_BREAK.split(text):
        size = len(restate_tokens(sentence))
        whole += size
        copied += size if status(sentence) else 0
    return copied > 0 and 2 * copied >= whole


def is_note_rewording(a: str, b: str) -> bool:
    """Whether two place notes say the same thing: word overlap over the shorter one, at least
    ``PLACE_NOTE_SAME_SHARE``. Pure and symmetric."""
    ta, tb = restate_tokens(a), restate_tokens(b)
    short, other = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if not short:
        return clean_line(a).casefold() == clean_line(b).casefold()
    if len(short) < 2:
        return short == other
    return len(short & other) / len(short) >= PLACE_NOTE_SAME_SHARE


@dataclass(frozen=True)
class GoalStamp:
    """Where and when a goal (or side goal) was first written: the turn of the write that brought its
    text in, and the location label of that turn (None when not known, e.g. an operator's goals). A
    goal re-sent with the same words, or reworded (``is_rewording``), keeps its stamp. ``about`` is the
    location label the goal's text points at (a coordinate that matches one thing the adapter remembers;
    ``Adapter.place_of``), None when not known; a rewording asks again."""

    turn: int
    place: str | None = None
    about: str | None = None
    seen: str | None = None
    """The game's text the model was shown on the turn of that write (the text that went by and the text
    on screen), cut, kept only under ``goal_ladder`` (WP8.18: the "Not real?" question shows it); "" when
    none was shown, None when it was not recorded (written before the switch, or by the operator: the
    question is then not asked). A rewording keeps it."""

    def to_json(self) -> dict[str, object]:
        data: dict[str, object] = {"turn": self.turn}
        if self.place is not None:
            data["place"] = self.place
        if self.about is not None:
            data["about"] = self.about
        if self.seen is not None:
            data["seen"] = self.seen
        return data


AboutFn = Callable[[str], "str | None"]
"""What the knowledge base asks for a goal's ``about``: the adapter's ``place_of`` (wrapped by the loop so
that it never raises)."""


def _about(about: AboutFn | None, text: str) -> str | None:
    if about is None:
        return None
    try:
        where = about(text)
    except Exception:
        return None
    return _clean_location(where) if isinstance(where, str) else None


def carry_stamps(
    old: "list[str]", stamps: dict[str, GoalStamp], new: "list[str]", turn: int, place: str | None,
    about: AboutFn | None = None, seen: str | None = None,
) -> dict[str, GoalStamp]:
    """The stamps of a goal list after it changed from ``old`` to ``new``: a goal that was there keeps its
    stamp, then a new goal that rewords an old one (``is_rewording``, the closest first, each old goal
    once) takes that one's stamp, and any other new goal is stamped ``turn`` and ``place``. A goal whose
    text was there without a stamp (an older file) stays without one. ``about`` (the adapter's
    ``place_of``, or None) gives a new goal's ``about``, and a reworded goal's again when it is given.
    Pure apart from calling ``about``."""
    out: dict[str, GoalStamp] = {}
    unused = [g for g in old if g not in new]
    fresh = []
    for goal in new:
        if goal in out:
            continue
        if goal in old:
            if goal in stamps:
                out[goal] = stamps[goal]
            continue
        fresh.append(goal)
    for goal in fresh:
        index = match_goal(goal, unused)
        if index is not None:
            source = unused.pop(index)
            if source in stamps:
                out[goal] = stamps[source] if about is None else replace(stamps[source], about=_about(about, goal))
            continue
        out[goal] = GoalStamp(turn, place, _about(about, goal), seen)
    return out


@dataclass(frozen=True)
class NextPlan:
    """What the model said it would do differently (a reply's or a reflection's ``next``)."""

    text: str
    turn: int
    """The turn it was written on (a reflection's: the turn the reflection follows)."""
    start: int
    """The first turn whose actions came after it: ``turn`` for a reply (its own actions follow it),
    ``turn + 1`` for a reflection."""
    place: str | None = None

    def to_json(self) -> dict[str, object]:
        data: dict[str, object] = {"text": self.text, "turn": self.turn, "start": self.start}
        if self.place is not None:
            data["place"] = self.place
        return data


# --------------------------------------------------------------------------
# The character sheet (switch ``character``, WP8.21)
# --------------------------------------------------------------------------

MAX_SHEET_LINES = 12
"""A character sheet keeps at most this many lines."""


@dataclass(frozen=True)
class CharacterSheet:
    """The character the model plays (``help.character``): a short block it wrote itself, line by line
    (traits, likes, dislikes, backstory, voice), shown every turn. ``turn`` is the turn it was written for
    (the first turn of the trial, or the turn a reflection rewrote it after); ``by`` is ``start`` (the call
    before the first turn) or ``reflection``; ``place`` the location label then, when known."""

    text: str
    turn: int
    by: str = "start"
    place: str | None = None

    def to_json(self) -> dict[str, object]:
        data: dict[str, object] = {"text": self.text, "turn": self.turn, "by": self.by}
        if self.place:
            data["place"] = self.place
        return data

    @classmethod
    def from_json(cls, data: object) -> "CharacterSheet | None":
        if not isinstance(data, dict):
            return None
        text, turn, by = data.get("text"), data.get("turn", 0), data.get("by", "start")
        if not isinstance(text, str) or not clean_sheet(text) or isinstance(turn, bool) or not isinstance(turn, int):
            return None
        where = data.get("place")
        kept = drop_name_lines(clean_sheet(text))[0]   # a sheet kept before WP8.22 may hold a Name line
        if not kept:
            return None
        return cls(kept, turn, by if isinstance(by, str) else "start",
                   _clean_location(where) if isinstance(where, str) else None)


_SHEET_MARK = re.compile(r"\A(?:[-*\u2022]\s+|#+\s*)")


def clean_sheet(text: str) -> str:
    """A sheet as it is kept: each line flattened (``clean_line``) with a leading list mark or heading mark
    and Markdown emphasis taken off, empty lines dropped, at most ``MAX_SHEET_LINES`` lines. Model-written,
    so no line can hold a line break or a control character."""
    lines = []
    for raw in str(text).splitlines():
        line = clean_line(raw.replace("**", "").replace("__", ""))
        line = _SHEET_MARK.sub("", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines[:MAX_SHEET_LINES])


_SHEET_LINE_FLOOR = 48
"""``cut_sheet`` cuts no first sentence below this many characters."""


_SENTENCE_END = re.compile(r"[.!?][\"')\u201d]?(?=\s)")
_CLAUSE_END = re.compile(r"[,;:](?=\s)")
_ABBREVIATION = re.compile(r"(?:\b(?:e\.g|i\.e|etc|vs|Mr|Mrs|Ms|Dr|St)|\b[A-Z])\.[\"')\u201d]?\Z")
"""A full stop that ends an abbreviation or an initial, not a sentence ("e.g.", "Dr.", "J.")."""


def _part_head(line: str) -> int:
    """Where a sheet line's text starts: after its part's name ("Who: "), or 0 when it has none."""
    colon = line.find(": ")
    return colon + 2 if 0 < colon < 30 else 0


def _sentence_ends(line: str) -> list[int]:
    """The end of each sentence of ``line`` after its part's name, the last always ``len(line)``: a trailing
    text with no full stop is a sentence too. Abbreviations and initials end none."""
    head = _part_head(line)
    ends = [m.end() for m in _SENTENCE_END.finditer(line + " ")
            if head < m.end() and not _ABBREVIATION.search(line[: m.end()])]
    ends = [e for e in ends if e < len(line.rstrip())]
    return ends + [len(line)]


def _shorten_line(line: str, keep: int) -> str:
    """``line`` held to about ``keep`` characters: the last sentence that ends within ``keep``; failing
    that, the last clause (a comma, semicolon or colon) with ``...``; failing that, the last whole word
    with ``...``. Never shorter than the part's name and one word. ``cut_sheet`` uses it only on a first
    sentence that is alone over the cap."""
    head = _part_head(line)
    ends = [e for e in _sentence_ends(line)[:-1] if e <= keep]
    if ends:
        return line[: ends[-1]].rstrip()
    clauses = [m.start() for m in _CLAUSE_END.finditer(line) if head < m.start() <= keep - 3]
    if clauses:
        return line[: clauses[-1]].rstrip() + "..."
    room = line[: max(keep - 3, head + 1)]
    space = room.rfind(" ")
    if space > head:
        room = room[:space]
    return room.rstrip(" ,;:") + "..."


_NAME_LINE = re.compile(r"\A(?:(?:character|player|full|my|your)\s+)?(?:name|nickname|alias)\s*:", re.I)


def drop_name_lines(text: str) -> tuple[str, list[str]]:
    """``text`` (a sheet) without its lines that give the character a name (``Name: Jax``), and those
    lines. The game gives the player a name, which the facts show; a second one beside it was taken for
    another person (Gemma 4 26B, Dec 3, 2026: "Red is right in front of me"). WP8.22."""
    kept, dropped = [], []
    for line in text.split("\n") if text else []:
        (dropped if _NAME_LINE.match(line.strip()) else kept).append(line)
    return "\n".join(kept), dropped


def sheet_over_cap(text: str, cap_tokens: int) -> bool:
    """Whether ``text`` (cleaned) is longer than ``cut_sheet`` keeps."""
    return len(clean_sheet(text)) > cap_tokens * 4


def sheet_words(text: str) -> int:
    """The words of a sheet, as the sheet call counts them for the model."""
    return len(clean_line(text or "").split())


def cut_sheet(text: str, cap_tokens: int) -> tuple[str, bool]:
    """``text`` (cleaned) held to about ``cap_tokens`` tokens (``estimate_tokens``, 4 characters a token),
    fairly across its parts (WP8.23). Until then the longest lines were cut first, mid-clause, so Haiku's sheet
    of Dec 3, 2026 was shown every turn as "Who: I grew up in a mining town where the..." and "Moves: When a
    new person stands in my way...", the two parts that make the character, while the shorter parts stayed
    whole. Now every part's first sentence is kept whole, and whole later sentences are dropped, the last
    sentence of the longest part that has more than one first, until the sheet fits. Only when the first
    sentences alone are still too long: a first sentence that is alone over the cap is cut inside it (at a
    clause, else a word, with ``...``, never below ``_SHEET_LINE_FLOOR`` characters), and then whole parts
    are dropped from the end. Returns the sheet and whether anything was cut or dropped."""
    clean = clean_sheet(text)
    lines = clean.split("\n") if clean else []
    room = cap_tokens * 4

    def size() -> int:
        return len("\n".join(lines))

    if size() <= room:
        return clean, False
    ends = [_sentence_ends(line) for line in lines]
    count = [len(e) for e in ends]   # sentences kept per line
    while size() > room:
        many = [i for i in range(len(lines)) if count[i] > 1]
        if not many:
            break
        longest = max(many, key=lambda i: len(lines[i]))   # the first such line on a tie
        count[longest] -= 1
        lines[longest] = lines[longest][: ends[longest][count[longest] - 1]].rstrip()
    while size() > room:   # the first sentences alone are too long
        longest = max(range(len(lines)), key=lambda i: len(lines[i]))
        excess = size() - room
        if len(lines[longest]) > room and len(lines[longest]) > _SHEET_LINE_FLOOR:
            keep = max(_SHEET_LINE_FLOOR, len(lines[longest]) - excess)
            shorter = _shorten_line(lines[longest], keep)
            if len(shorter) >= len(lines[longest]):   # nothing to cut at
                shorter = lines[longest][: max(keep - 3, 1)].rstrip() + "..."
            lines[longest] = shorter
        elif len(lines) > 1:
            lines.pop()
        else:
            lines[0] = _cut(lines[0], cap_tokens)[0]
            break
    return "\n".join(lines), True


def sheet_from_value(value: object) -> str | None:
    """A sheet from what a model sent: a text, or (a common slip) an object of parts or a list of lines,
    which become ``Part: text`` lines. None when nothing usable is left."""
    if isinstance(value, str):
        return clean_sheet(value) or None
    if isinstance(value, list):
        lines = [clean_line(x) for x in value if isinstance(x, str) and clean_line(x)]
        return clean_sheet("\n".join(lines)) or None
    if isinstance(value, dict):
        lines = []
        for key, part in value.items():
            if isinstance(part, list):
                part = ", ".join(clean_line(x) for x in part if isinstance(x, str) and clean_line(x))
            if isinstance(part, str) and clean_line(part):
                name = clean_line(str(key)).replace("_", " ")
                lines.append(f"{name[:1].upper()}{name[1:]}: {clean_line(part)}")
        return clean_sheet("\n".join(lines)) or None
    return None


SHEET_CUT_NOTICE = "Your character sheet was too long and was cut short. Keep it to a few short lines."


MAX_SAID_PER_PLACE = 24
"""``KnowledgeBase.note_said`` keeps at most this many comments per place: enough that, with every turn of
the longest recent-turns list (``prompt.episode_history_length``, 20) made in the same place, a few older
ones are still left to show."""

MAX_SAID_PLACES = 30
"""...in at most this many places; the place commented in least recently is forgotten first."""


@dataclass(frozen=True)
class SaidComment:
    """A comment the model made (``help.character``): its turn and text, as kept (after the cut), and the actions
    the reply that carried it asked for (``asked``, the history's words; empty when not known), which ran right
    after it was said (WP8.66)."""

    turn: int
    text: str
    asked: str = ""

    def to_json(self) -> dict[str, object]:
        return {"turn": self.turn, "text": self.text, **({"asked": self.asked} if self.asked else {})}


@dataclass(frozen=True)
class SetAside:
    """A goal that was left out of the goals list, and the turn it was set aside."""

    text: str
    turn: int
    why: str | None = None
    """Only on a goal forced off (``KnowledgeBase.forced_off``): ``ladder`` when the goal ladder set it
    aside (the model said it did not come from the game); None for the review limit."""

    def to_json(self) -> dict[str, object]:
        data: dict[str, object] = {"text": self.text, "turn": self.turn}
        if self.why is not None:
            data["why"] = self.why
        return data


@dataclass(frozen=True)
class Parked:
    """How often a goal was set aside in this game (WP7.87, item 142), kept while it is taken up and set aside
    again, in any wording (``is_rewording`` with the same numbers), until it is done. Between T30661 and T31473
    Terra swapped "Explore the eastern part of Mt. Ember - Summit" and "Investigate the unchecked area in Icefall
    Cave - B1F (south-east part)" about every 40 turns: each time it gave one up the list offered the other as
    ``[set aside on turn N]``, and once taken up its ``written turn`` began again."""

    text: str
    times: int
    first: int
    last: int

    def to_json(self) -> dict[str, object]:
        return {"text": self.text, "times": self.times, "first": self.first, "last": self.last}


MAX_PARKED = 40
"""Goals whose count of being set aside is kept; past it the one set aside longest ago is dropped."""


@dataclass(frozen=True)
class LadderRecord:
    """What the goal ladder (switch ``goal_ladder``, WP8.18) made of one goal, kept with it through
    rewordings (as its ``GoalStamp``) and saved in ``knowledge.json``. ``ladders`` counts the ladders run on
    it, ``last`` is the turn of the latest; ``ends`` counts the times it reached the last question ("then
    what will you do differently?"), ``streak`` those in a row with the same ``mark`` (the progress mark
    the loop passes: the adapter's story mark), the mark of the latest."""

    ladders: int = 0
    last: int | None = None
    ends: int = 0
    streak: int = 0
    mark: str | None = None

    def to_json(self) -> dict[str, object]:
        data: dict[str, object] = {"ladders": self.ladders, "last": self.last}
        if self.ends:
            data.update(ends=self.ends, streak=self.streak, mark=self.mark)
        return data

    @classmethod
    def from_json(cls, data: object) -> "LadderRecord | None":
        if not isinstance(data, dict):
            return None

        def count(value: object) -> int:
            return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0

        last = data.get("last")
        mark = data.get("mark")
        return cls(count(data.get("ladders")), last if isinstance(last, int) and not isinstance(last, bool) else None,
                   count(data.get("ends")), count(data.get("streak")), mark if isinstance(mark, str) else None)


WAIT_REASONS = ("blocked", "too_early", "ladder_limit")
"""Why a goal waits (``WaitingGoal.why``): the model named what blocks it, said it is too early, or it
reached the ladder's last question ``prompt.ladder_limit`` times with the same story mark."""


@dataclass(frozen=True)
class WaitingGoal:
    """A goal the goal ladder set to wait for something in the game to change (WP8.18). It comes back to
    the goals when the story mark differs from ``mark`` (``KnowledgeBase.wake_waiting``), with its stamp
    and its ladder record, or when the model sends it again on a later turn than the one its first send
    was refused on (``refused``; ``KnowledgeBase.apply``, WP8.19)."""

    text: str
    turn: int
    why: str
    """One of ``WAIT_REASONS``."""
    reason: str
    """The sentence shown after it: the evidence line the model chose, or what it said."""
    mark: str | None = None
    stamp: GoalStamp | None = None
    ladder: LadderRecord | None = None
    block: str | None = None
    """For ``why`` "blocked": the evidence line the model chose, whole. While the record still holds it
    (``wake_waiting``'s ``holds``) the goal goes on waiting through a change of the story mark."""
    refused: int | None = None
    """The turn a write of the model's own first listed it as a goal or side goal and was refused, or None
    (WP8.19). Listed again on a later turn, it comes back (``KnowledgeBase.apply``)."""

    def to_json(self) -> dict[str, object]:
        data: dict[str, object] = {"text": self.text, "turn": self.turn, "why": self.why, "reason": self.reason,
                                   "mark": self.mark}
        if self.block is not None:
            data["block"] = self.block
        if self.refused is not None:
            data["refused"] = self.refused
        if self.stamp is not None:
            data["stamp"] = self.stamp.to_json()
        if self.ladder is not None:
            data["ladder"] = self.ladder.to_json()
        return data

    @classmethod
    def from_json(cls, data: object) -> "WaitingGoal | None":
        if not isinstance(data, dict):
            return None
        text, turn = data.get("text"), data.get("turn")
        if not (isinstance(text, str) and clean_goal(text) and isinstance(turn, int) and not isinstance(turn, bool)):
            return None
        why = data.get("why") if data.get("why") in WAIT_REASONS else "blocked"
        reason = data.get("reason") if isinstance(data.get("reason"), str) else ""
        mark = data.get("mark") if isinstance(data.get("mark"), str) else None
        stamp = _load_stamps({clean_goal(text): data.get("stamp")}, [clean_goal(text)]).get(clean_goal(text))
        block = data.get("block") if isinstance(data.get("block"), str) and data.get("block").strip() else None
        refused = data.get("refused")
        refused = refused if isinstance(refused, int) and not isinstance(refused, bool) else None
        return cls(clean_goal(text), turn, why, clean_line(reason), mark, stamp, LadderRecord.from_json(data.get("ladder")),
                   block, refused)


MAX_WAITING = 5
"""Goals waiting at most (``KnowledgeBase.waiting``); past it the oldest is set aside."""


VERDICTS = ("keep", "done", "drop")
"""What a goal review (switch ``goal_review``) may say of a goal: still worked on, finished, or set aside."""

GOAL, SIDE = "goal", "side"
"""The two kinds of goal a review goes through: goals are labelled 1, 2, ... and side goals A, B, ..."""


@dataclass(frozen=True)
class GoalReview:
    """What the goal reviews made of one goal (or side goal), kept with the goal through rewordings
    (as its ``GoalStamp``) and saved in ``knowledge.json``.

    ``kept`` counts the reviews it was kept through (an unanswered one counts: not answering must not
    reset anything), ``streak`` those of them in a row with nothing between them that counts as
    progress (the loop says: a milestone, or enough new things met); ``first`` is the turn of the
    first review it was kept through; ``plan`` the last ``next`` written while keeping it, with its turn."""

    kept: int = 0
    streak: int = 0
    first: int | None = None
    plan: str | None = None
    plan_turn: int | None = None
    since: int | None = field(default=None, compare=False)
    """The turn of the review ``streak`` counts from; None: ``first``."""

    def to_json(self) -> dict[str, object]:
        data: dict[str, object] = {"kept": self.kept, "streak": self.streak}
        if self.since is not None and self.since != self.first:
            data["since"] = self.since
        if self.first is not None:
            data["first"] = self.first
        if self.plan is not None:
            data["plan"] = self.plan
            data["plan_turn"] = self.plan_turn
        return data


@dataclass(frozen=True)
class Verdict:
    """One goal's outcome in a review. ``verdict`` is one of ``VERDICTS``, or ``unreviewed`` when no
    usable answer came (the goal is then kept, and ``why`` says what was wrong: ``no_verdict``,
    ``bad_verdict``, ``no_reason``, ``no_new_next``, ``limit_keep``), or ``forced`` when the harness set it aside
    at the review limit (``goal_review_limit`` ``drop``). ``by`` says where the answer came from: ``reply``,
    ``retry`` (the follow-up that asked for the missing ones) or ``done_field`` (the reply's ``done``)."""

    kind: str
    label: str
    goal: str
    verdict: str
    because: str | None = None
    plan: str | None = None
    why: str | None = None
    by: str | None = None
    raw: object = None

    def to_json(self) -> dict[str, object]:
        data: dict[str, object] = {"kind": self.kind, "label": self.label, "goal": self.goal, "verdict": self.verdict}
        for key in ("because", "plan", "why", "by", "raw"):
            if getattr(self, key) is not None:
                data[key] = getattr(self, key)
        return data


def review_label(kind: str, index: int) -> str:
    """The label of the ``index``-th (from 0) goal or side goal, as the prompt shows it and the reply
    sends it back: ``1``, ``2``, ... for goals, ``A``, ``B``, ... for side goals."""
    return str(index + 1) if kind == GOAL else chr(ord("A") + index)


def resolve_review(
    items, targets: "list[tuple[str, str, str]]", *, at_limit: "set[tuple[str, str]] | frozenset" = frozenset(),
    plans: "dict[tuple[str, str], str | None] | None" = None, top_next: str | None = None, by: str = "reply",
    limit_mode: str = "plan",
) -> tuple[dict[tuple[str, str], Verdict], dict[tuple[str, str], tuple[str, object]], list[dict[str, object]]]:
    """Match a review's items to the goals they answer.

    ``items`` are the parsed items (each with ``label``, ``text``, ``verdict``, ``because``, ``next``,
    ``raw``: ``reply.ReviewItem``). ``targets`` are ``(kind, label, text)`` for every goal and side goal
    reviewed. An item names its goal by label, or else by text (``match_goal``: the same words, else the
    closest rewording). ``at_limit`` holds the ``(kind, text)`` of goals where ``keep`` needs a ``next``
    (the item's own, else ``top_next``) that is not a rewording of ``plans[(kind, text)]``; with
    ``limit_mode`` ``drop`` a keep there is no answer at all (``limit_keep``).

    Returns ``(answers, problems, stray)``: the usable verdict per ``(kind, text)``; for each goal with
    no usable verdict, why and the item that came closest (``no_verdict`` when no item named it,
    ``bad_verdict``, ``no_reason`` for a keep without "because", ``no_new_next``); and the items that
    named no goal or a goal already answered. Pure."""
    by_label = {(label.upper() if kind == SIDE else label): (kind, text) for kind, label, text in targets}
    texts = [(kind, text) for kind, _, text in targets]
    plans = plans or {}
    answers: dict[tuple[str, str], Verdict] = {}
    problems: dict[tuple[str, str], tuple[str, object]] = {}
    stray: list[dict[str, object]] = []
    for item in items:
        key = None
        label = getattr(item, "label", None)
        if label is not None:
            key = by_label.get(label.upper())
        if key is None and getattr(item, "text", None):
            index = match_goal(item.text, [t for _, t in texts])
            key = texts[index] if index is not None else None
        raw = getattr(item, "raw", None)
        if key is None:
            stray.append({"raw": raw, "why": "names no goal"})
            continue
        if key in answers:
            stray.append({"raw": raw, "why": "a second item for the same goal"})
            continue
        kind, text = key
        verdict = getattr(item, "verdict", None)
        because = getattr(item, "because", None)
        plan = getattr(item, "next", None) or None
        why = None
        if verdict not in VERDICTS:
            why = "bad_verdict"
        elif verdict == "keep" and not because:
            why = "no_reason"
        elif verdict == "keep" and key in at_limit and limit_mode == "drop":
            why = "limit_keep"   # prompt.goal_review_limit "drop": at the limit only done or drop is an answer
        elif verdict == "keep" and key in at_limit:
            plan = plan or top_next
            last = plans.get(key)
            if not plan or (last and (same_words(plan, last) or is_rewording(plan, last))):
                why = "no_new_next"
        if why is not None:
            if key not in problems:
                problems[key] = (why, raw)
            continue
        label_of = next(lb for k, lb, t in targets if (k, t) == key)
        answers[key] = Verdict(kind, label_of, text, verdict, because or None,
                               plan if verdict == "keep" else None, by=by, raw=raw)
        problems.pop(key, None)
    for key in texts:
        if key not in answers and key not in problems:
            problems[key] = ("no_verdict", None)
    return answers, problems, stray


def _carry_reviews(old: "list[str]", reviews: dict[str, GoalReview], new: "list[str]") -> dict[str, GoalReview]:
    """The review records of a goal list after it changed from ``old`` to ``new``, matched as
    ``carry_stamps`` matches stamps: a goal that stayed keeps its record, a new goal that rewords an old
    one takes that one's (so rewording a goal does not start its count again), any other has none."""
    out: dict[str, GoalReview] = {}
    unused = [g for g in old if g not in new]
    for goal in new:
        if goal in old:
            if goal in reviews:
                out[goal] = reviews[goal]
            continue
        index = match_goal(goal, unused)
        if index is not None:
            source = unused.pop(index)
            if source in reviews:
                out[goal] = reviews[source]
    return out


def aside_text(item: object) -> str:
    """The text of one set-aside item as the logs carry it (``{"text", "turn"}``; a bare string also works)."""
    if isinstance(item, dict):
        return str(item.get("text", ""))
    return str(item)


@dataclass(frozen=True)
class Change:
    """One write the model asked for, as it was applied or refused.

    ``kind`` is ``goals``, ``side_goals``, ``pinned``, ``set_aside``, ``waiting`` (the goal ladder's goals
    waiting for the game to change, ``old`` and ``new`` the whole list, each item ``WaitingGoal.to_json``), ``added``, ``replaced``, ``deleted``,
    ``archived`` (an entry put away, ``reason`` ``full``) and ``restored`` (one that came back, ``reason`` ``matched``,
    ``recalled`` or ``written``; a write that rewrites or deletes one put away has ``reason`` ``archived``), both only under
    ``prompt.knowledge_full`` ``archive``, ``place_added``, ``place_replaced``, ``place_dropped``, ``next`` (``old`` and ``new`` the texts),
    ``character`` (the character sheet, ``old`` and ``new`` the whole texts, ``reason`` ``start`` or
    ``reflection``; switch ``character``) or ``refused``. For ``set_aside`` ``old`` and
    ``new`` are the whole list of goals set aside before
    and after, each item ``{"text", "turn"}``; ``reason`` ``held`` means entries were taken off because
    they are goals or side goals held (``KnowledgeBase._unlist_held``). A ``side_goals`` change with
    ``reason`` ``held_as_goal`` took off side goals that are, or reword, a goal held (``_unlist_side_held``). A refusal has ``reason`` ``full`` (the entry cap is reached), ``not_found``
    (an empty text for a name that does not exist, or a place note number that does not exist), ``no_name``,
    ``restates`` (the text is a copy of the running status the model is shown, ``copies_status``; ``share`` says how much) or
    ``no_place`` (a place note while the place is not known), and for an item of ``done`` ``no_goal`` (it
    names no goal), ``also_listed`` (the same reply lists it as a goal: kept the first time, see ``KnowledgeBase._both``), ``done_before`` (a goal taken off that way, in both fields again: not put back) or ``pinned`` (it names a goal only the operator takes off). A list change made by
    ``done`` has ``reason`` ``done``: the goals it took off are those of ``old`` missing from ``new``.
    A ``goals`` or ``set_aside`` change with ``reason`` ``menu`` was made by a pick in the goal menu
    (``KnowledgeBase.menu_replace``, switch ``goal_menu``).
    A ``goals`` or ``side_goals`` change has ``place``, the location label of the write, when known: a goal
    new to the list was stamped with it and the change's turn. ``cut`` is
    true when the stored text is shorter than what was written. ``notice`` is
    the sentence the model is shown on its next turn, or None when there is
    nothing to tell it.

    ``basis`` is the entry's basis as written (``BASES``), ``share`` the restated share of a write
    checked against what was shown, and ``place`` the place of a place-note change, or the location
    label an entry was written in (``added``, ``replaced``); each is left out of ``to_json`` while None. A ``place_dropped`` change has ``reason`` ``cap`` (the oldest note made
    room for a new one) or ``asked`` (a reflection's ``drop_place_notes``).
    """

    kind: str
    turn: int
    name: str | None = None
    old: str | list[str] | list[dict[str, object]] | None = None
    new: str | list[str] | list[dict[str, object]] | None = None
    reason: str | None = None
    cut: bool = False
    notice: str | None = None
    basis: str | None = None
    share: float | None = None
    place: str | None = None
    dropped: tuple[str, ...] = ()
    """``character``: lines taken off the sheet as written (a ``Name:`` line; ``drop_name_lines``, WP8.22).
    In ``to_json`` only when not empty."""

    @property
    def applied(self) -> bool:
        return self.kind != "refused"

    def line(self) -> str:
        """One plain line for a live watcher, such as ``wrote 'x': text``."""
        tail = " (cut short)" if self.cut else ""
        if self.reason == "done" and self.kind in ("goals", "side_goals", "set_aside"):
            after = {aside_text(x).casefold() for x in (self.new or [])}
            gone = [aside_text(x) for x in (self.old or []) if aside_text(x).casefold() not in after]
            what = {"goals": "goal", "side_goals": "side goal", "set_aside": "goal set aside"}[self.kind]
            return f"finished {what}: " + "; ".join(_short(g, 60) for g in gone)
        if self.kind == "waiting":
            before = [aside_text(x) for x in (self.old or [])]
            after = [aside_text(x) for x in (self.new or [])]
            put = [g for g in after if g.casefold() not in {b.casefold() for b in before}]
            gone = [g for g in before if g.casefold() not in {a.casefold() for a in after}]
            parts = []
            if put:
                parts.append("waiting for the game to change: " + "; ".join(_short(g, 60) for g in put))
            if gone:
                parts.append("no longer waiting: " + "; ".join(_short(g, 60) for g in gone))
            return " · ".join(parts) or "goals waiting: " + ("; ".join(_short(g, 60) for g in after) or "none")
        if self.kind == "goals" and self.reason in ("ladder_done", "ladder_unreal", "ladder_blocked",
                                                    "ladder_too_early", "ladder_limit"):
            after = {g.casefold() for g in (self.new or [])}
            gone = [g for g in (self.old or []) if str(g).casefold() not in after]
            what = {"ladder_done": "finished goal", "ladder_unreal": "goal set aside as not from the game"}.get(
                self.reason, "goal now waiting")
            return f"{what}: " + "; ".join(_short(str(g), 60) for g in gone)
        if self.kind == "goals":
            goals = list(self.new or [])
            return ("goals: " + "; ".join(_short(g, 60) for g in goals) if goals else "goals cleared") + tail
        if self.kind == "side_goals":
            goals = list(self.new or [])
            return ("side goals: " + "; ".join(_short(g, 60) for g in goals) if goals else "side goals cleared") + tail
        if self.kind == "next":
            return f"next: {_short(str(self.new))}{tail}"
        if self.kind == "character":
            verb = "character sheet written" if self.old is None else "character sheet rewritten"
            return f"{verb}: {_short(clean_line(str(self.new or '')), 120)}{tail}"
        if self.kind == "pinned":
            goals = list(self.new or [])
            what = "pinned goals: " + "; ".join(_short(g, 60) for g in goals) if goals else "pinned goals cleared"
            return what + (f" ({self.notice})" if self.cut and self.notice else tail)   # which one, and why (WP8.57)
        if self.kind == "set_aside":
            before = [aside_text(x) for x in (self.old or [])]
            after = [aside_text(x) for x in (self.new or [])]
            put = [g for g in after if g.casefold() not in {b.casefold() for b in before}]
            gone = [g for g in before if g.casefold() not in {a.casefold() for a in after}]
            parts = []
            if put:
                parts.append("set aside: " + "; ".join(_short(g, 60) for g in put))
            if gone:
                parts.append("no longer set aside: " + "; ".join(_short(g, 60) for g in gone))
            return " · ".join(parts) or "goals set aside: " + ("; ".join(_short(g, 60) for g in after) or "none")
        guess = " (a guess)" if self.basis == "guess" else ""
        if self.kind == "added":
            return f"wrote '{self.name}'{guess}: {_short(str(self.new))}{tail}"
        if self.kind == "replaced":
            return f"rewrote '{self.name}'{guess}: {_short(str(self.new))} (was: {_short(str(self.old), 60)}){tail}"
        if self.kind == "deleted":
            return f"deleted '{self.name}'"
        if self.kind == "place_added":
            return f"noted on {self.place}: {_short(str(self.new))}{tail}"
        if self.kind == "place_replaced":
            return f"renoted on {self.place}: {_short(str(self.new))} (was: {_short(str(self.old), 60)}){tail}"
        if self.kind == "place_dropped":
            why = " (the oldest, to make room)" if self.reason == "cap" else ""
            return f"dropped a note on {self.place}: {_short(str(self.old))}{why}"
        what = f"a note on {self.place}" if self.name is None and self.place else f"'{self.name or ''}'"
        if self.kind == "archived":
            return f"put away '{self.name}' (memory full): {_short(str(self.old), 60)}"
        if self.kind == "restored":
            return f"brought back '{self.name}' ({self.reason}): {_short(str(self.new), 60)}"
        if self.reason == "restates":
            share = f" ({self.share:.0%})" if isinstance(self.share, (int, float)) else ""
            return f"refused {what}: a copy of the status shown now{share}: {_short(str(self.new), 60)}"
        reason = {"full": "full", "not_found": "no such entry to delete", "no_name": "no name",
                  "copied": "only a line the harness writes, so the entry is kept as it was",
                  "no_place": "the place is not known", "no_goal": "not one of the goals, so nothing taken off",
                  "pinned": "a pinned goal, which only the person running the game takes off"}.get(self.reason or "", self.reason)
        return f"refused {what}: {reason}"

    def to_json(self) -> dict[str, object]:
        data: dict[str, object] = {
            "kind": self.kind,
            "turn": self.turn,
            "name": self.name,
            "old": self.old,
            "new": self.new,
            "reason": self.reason,
            "cut": self.cut,
        }
        for key in ("basis", "share", "place"):
            if getattr(self, key) is not None:
                data[key] = getattr(self, key)
        if self.dropped:
            data["dropped"] = list(self.dropped)
        return data


def _copied_notice(name: str, existing: Entry | None) -> str:
    """What the model is told when a write held nothing but a line the harness writes under the memory (a
    claim's evidence, stripped by ``claims.strip_claim_lines``): nothing is saved, nothing deleted (WP8.58)."""
    notice = f'"{name}" was not kept: it held only a line the harness writes under your memory, nothing of your own.'
    if existing is not None:
        notice += (
            f' The old entry "{existing.name}" is still in your memory, unchanged. '
            f'To remove it, write "{existing.name}" with an empty text.'
        )
    return notice


STATUS_COPY_TEXT = "it only says how things stand right now, and the facts show you that. What happened and what you learned are kept."
"""Why a write was refused (reason ``restates``). Until WP8.61 "it repeats what you are shown every turn.", which is
false of an amount the facts hold only now."""


def _restate_notice(name: str, existing: Entry | None) -> str:
    """What the model is told when a write was refused as a copy of the running status. When an entry
    of that name exists, the notice says its old text is still in the memory (nothing is deleted
    automatically) and how to remove it: a write with an empty text."""
    notice = f'"{name}" was not kept: {STATUS_COPY_TEXT}'
    if existing is not None:
        notice += (
            f' The old entry "{existing.name}" is still in your memory, unchanged: "{_short(existing.text, 100)}". '
            f'If it is out of date, remove it by writing "{existing.name}" with an empty text.'
        )
    return notice


class KnowledgeBase:
    """Goals and named entries written by the model, saved to ``knowledge.json``.

    Names are compared with ``name_key`` (trimmed, case-insensitive). Writing
    a name that exists replaces its text (the new spelling of the name is
    kept); an empty text deletes the entry; a new entry past ``max_entries``
    is refused. Texts and goals longer than ``entry_tokens`` (estimated, see
    ``estimate_tokens``) are cut and the change says so. Nothing here knows
    about help switches or the game.

    The file::

        {"v": 1, "goals": ["..."], "entries": [{"name", "text", "written", "changed"}, ...]}

    With side goals (``side_goals`` switch) the file also has ``"side_goals": ["..."]``, written
    only while the list is not empty; a file without the key loads with none. The same goes for
    ``"set_aside": [{"text", "turn"}, ...]``: the goals the model's own writes left out of its goals
    (at most ``MAX_SET_ASIDE``, newest last), kept so that they are not lost. ``"pinned": ["..."]``
    (at most ``MAX_PINNED``) is the list only the operator sets: no reply of the model changes it,
    and a goal of the model's that has the same words is left out of its own list.

    ``"goals_written"`` and ``"side_goals_written"`` (``{"<goal>": {"turn", "place"?, "about"?}}``, only for
    the goals that have one, only while not empty) hold each goal's ``GoalStamp``; a file without them loads
    with no stamps, and those goals stay unstamped while they are re-sent unchanged.

    ``"goals_reviewed"`` and ``"side_goals_reviewed"`` (``{"<goal>": {"kept", "streak", "first"?, "plan"?,
    "plan_turn"?}}``, only while not empty) hold what the goal reviews made of each goal (``GoalReview``,
    switch ``goal_review``), carried through rewordings like the stamps; older files load without them.

    ``"next": {"text", "turn", "start", "place"?}`` is the model's latest ``next`` (``NextPlan``), only
    while there is one; it is cut past ``next_tokens``.

    ``"step"`` is the state of the model's current step (``help.intent``, WP8.37; ``intent.StepKeeper``), only
    while there is any; older files load without it.

    An entry may carry ``"basis"`` (see ``BASES``) and ``"place"``, the location label of the turn that
    wrote it (absent in files from before; they load without one). Place notes (switch ``place_notes``) are kept
    under ``"places": {"<place>": [{"text", "turn"}, ...]}``, oldest first, only while there are any.

    ``"character": {"text", "turn", "by", "place"?}`` is the character sheet the model plays (``help.character``,
    ``CharacterSheet``), only while there is one; older files load without it. ``"said": {"<place>": [{"turn",
    "text"}, ...]}`` holds the model's own comments by the place it made them (``note_said``, ``help.character``,
    WP8.22), oldest first, only while there are any; older files load without it.

    A write that is a copy of the running status the model is shown (``shown``, the loop passes the facts
    block, see ``copies_status``) is refused when its share (``restate_share``) is at or above
    ``restate_share`` (0 turns that off).

    ``when_full`` (``prompt.knowledge_full``) ``archive`` (WP8.61): past ``max_entries`` the entry unused longest
    is put away (``_put_away``) into ``"archived"``, entries as in ``"entries"``, only while there are any. An
    entry (there or in ``"entries"``) has ``"used"``, the turn it was last shown in full or recalled, once that is
    later than ``"changed"``; kept only under ``archive``. Older files load without both, and a file with them
    keeps them under ``refuse``, where nothing is put away and nothing comes back but by a write.
    """

    def __init__(
        self, max_entries: int = 200, entry_tokens: int = 60, path: Path | str | None = None, *,
        restate_share: float = 0.0, place_notes_max: int = 10, place_note_tokens: int = 40, next_tokens: int = 40,
        when_full: str = "refuse",
    ):
        for label, value in (("max_entries", max_entries), ("entry_tokens", entry_tokens),
                             ("place_notes_max", place_notes_max), ("place_note_tokens", place_note_tokens),
                             ("next_tokens", next_tokens)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"knowledge base {label} must be an integer of at least 1, got {value!r}")
        if isinstance(restate_share, bool) or not isinstance(restate_share, (int, float)) or not 0 <= restate_share <= 1:
            raise ValueError(f"knowledge base restate_share must be a number from 0 to 1, got {restate_share!r}")
        if when_full not in KNOWLEDGE_FULL:
            raise ValueError(f"knowledge base when_full must be one of {', '.join(KNOWLEDGE_FULL)}, got {when_full!r}")
        self.max_entries = max_entries
        self.when_full = when_full
        self.entry_tokens = entry_tokens
        self.restate_share = float(restate_share)
        self.place_notes_max = place_notes_max
        self.place_note_tokens = place_note_tokens
        self.next_tokens = next_tokens
        self.path = Path(path) if path is not None else None
        self._goals: list[str] = []
        self._side_goals: list[str] = []
        self._goal_stamps: dict[str, GoalStamp] = {}
        self._side_stamps: dict[str, GoalStamp] = {}
        self._pinned: list[str] = []
        self._set_aside: list[SetAside] = []
        self._parked: list[Parked] = []          # how often each goal was set aside, the latest last (WP7.87)
        self._entries: dict[str, Entry] = {}
        self._archive: dict[str, Entry] = {}     # entries put away (``when_full`` "archive", WP8.61)
        self._used: dict[str, int] = {}          # turn an entry was last shown in full or recalled, by key
        self._places: dict[str, list[PlaceNote]] = {}
        self._next: NextPlan | None = None
        self._goal_reviews: dict[str, GoalReview] = {}
        self._side_reviews: dict[str, GoalReview] = {}
        self._forced: list[SetAside] = []
        self._done_asked: list[SetAside] = []    # goals kept once although "done" named them (see ``_both``)
        self._done_twice: list[SetAside] = []    # goals taken off the second time, newest last
        self._goal_ladders: dict[str, LadderRecord] = {}   # goal_ladder (WP8.18), carried like the reviews
        self._waiting: list[WaitingGoal] = []
        self._character: CharacterSheet | None = None   # help.character (WP8.21)
        self._said: dict[str, list[SaidComment]] = {}   # help.character (WP8.22): comments by place
        self._step_state: dict[str, object] | None = None   # help.intent (WP8.37): ``intent.StepKeeper``'s state

    @classmethod
    def from_config(cls, config: "Config", path: Path | str | None = None) -> "KnowledgeBase":
        """The knowledge base for a trial. Loads ``path`` if it already exists."""
        p = config.prompt
        limits = dict(restate_share=p.knowledge_restate_share, place_notes_max=p.place_notes_max,
                      place_note_tokens=p.place_note_tokens, next_tokens=p.next_tokens, when_full=p.knowledge_full)
        if path is not None and Path(path).is_file():
            return cls.load(path, p.knowledge_max_entries, p.knowledge_entry_tokens, **limits)
        return cls(p.knowledge_max_entries, p.knowledge_entry_tokens, path, **limits)

    # --- reading ---------------------------------------------------------

    @property
    def goals(self) -> tuple[str, ...]:
        return tuple(self._goals)

    @property
    def side_goals(self) -> tuple[str, ...]:
        return tuple(self._side_goals)

    def goal_stamp(self, goal: str) -> GoalStamp | None:
        """Where and when the goal with this text was first written, or None when not known."""
        return self._goal_stamps.get(goal)

    def side_goal_stamp(self, goal: str) -> GoalStamp | None:
        """As ``goal_stamp``, for a side goal."""
        return self._side_stamps.get(goal)

    def goal_review(self, kind: str, goal: str) -> GoalReview | None:
        """What the reviews made of this goal (``kind`` ``GOAL``) or side goal (``SIDE``) so far, or None."""
        return (self._goal_reviews if kind == GOAL else self._side_reviews).get(goal)

    def goal_ladder(self, goal: str) -> LadderRecord | None:
        """What the goal ladder made of this goal so far, or None (WP8.18)."""
        return self._goal_ladders.get(goal)

    @property
    def waiting(self) -> tuple[WaitingGoal, ...]:
        """The goals waiting for something in the game to change, oldest first (WP8.18)."""
        return tuple(self._waiting)

    def waiting_match(self, text: str) -> WaitingGoal | None:
        """The waiting goal that ``text`` is (the same words) or rewords, or None."""
        index = match_goal(clean_goal(text), [w.text for w in self._waiting])
        return None if index is None else self._waiting[index]

    def review_targets(self, side_goals: bool = False) -> list[tuple[str, str, str]]:
        """``(kind, label, text)`` of every goal a review goes through: the goals labelled 1, 2, ... and,
        with ``side_goals``, the side goals labelled A, B, ... Pinned goals are never reviewed, nor the
        model's copy of one (WP8.30; its label is skipped, the others keep their positions)."""
        out = [(GOAL, review_label(GOAL, i), g) for i, g in enumerate(self._goals) if not self._is_pinned(g)]
        if side_goals:
            out += [(SIDE, review_label(SIDE, i), g) for i, g in enumerate(self._side_goals) if not self._is_pinned(g)]
        return out

    def at_review_limit(self, kind: str, goal: str, limit: int, progressed: bool,
                        now: int | None = None, min_turns: int = 0) -> bool:
        """Whether this review may keep the goal only with a new plan: it was kept through ``limit``
        reviews in a row (0: no limit) and nothing since the last one counts as progress. With
        ``min_turns`` (``prompt.goal_review_turns``) those reviews must also reach back that many turns:
        notices can bring several reviews within a few turns."""
        record = self.goal_review(kind, goal)
        if limit <= 0 or progressed or record is None or record.streak < limit:
            return False
        since = record.since if record.since is not None else record.first
        return not (min_turns and now is not None and since is not None and now - since < min_turns)

    def apply_review(
        self, verdicts: "list[Verdict]", turn: int, *, progressed: bool,
        add_goals: "list[str] | tuple[str, ...] | None" = None, add_side: "list[str] | tuple[str, ...] | None" = None,
        place: str | None = None, about: AboutFn | None = None,
    ) -> tuple[list[Change], list[dict[str, object]]]:
        """Apply a goal review (switch ``goal_review``): each reviewed goal's record counts this review
        (``kept`` + 1; ``streak`` + 1, or 1 when ``progressed``; a plan given with a keep becomes its
        ``plan``); ``done`` takes a goal off for good, ``drop`` sets it aside (side goals too), ``keep``
        and ``unreviewed`` leave it. ``forced`` (``prompt.goal_review_limit`` ``drop``: a goal at the limit
        the model did not finish or drop) is set aside by the harness first, as changes of their own with
        ``reason`` ``review_limit``, and its text goes on the list of goals forced off (``forced_off``): a
        goal that is it, or a rewording of it, is not taken back until ``clear_forced`` (progress). With
        ``progressed`` that list is cleared first.

        Then ``add_goals`` / ``add_side`` (the reflection's ``goals`` and ``side_goals``) only add: an item
        with the words of a goal still held, or a rewording of one (``match_goal``), is ignored, and so is
        one past the list's cap or one forced off (one with a pinned goal's words is added as the model's
        copy, WP8.30). A new goal that rewords a goal this review took off takes that goal's stamp and
        record (as any rewording does), so dropping a goal and writing it again does not start its count
        again.

        Returns the list changes (``reason`` ``review_limit``, then ``review``) and the ignored items
        (``{"goal", "why", "as"?}``, ``why`` one of ``already_held``, ``full``, ``forced_off``).
        Saves."""
        if progressed:
            self._forced = []
        by_key = {(v.kind, v.goal): v for v in verdicts}
        for kind, goals, reviews in ((GOAL, self._goals, self._goal_reviews), (SIDE, self._side_goals, self._side_reviews)):
            for goal in goals:
                v = by_key.get((kind, goal))
                if v is None:
                    continue
                rec = reviews.get(goal) or GoalReview()
                plan, plan_turn = (_cut(clean_line(v.plan), self.next_tokens)[0], turn) if v.plan else (rec.plan, rec.plan_turn)
                reviews[goal] = GoalReview(rec.kept + 1, 1 if progressed else rec.streak + 1,
                                           turn if rec.first is None else rec.first, plan, plan_turn,
                                           turn if progressed or not rec.streak else rec.since)

        changes: list[Change] = []
        forced = [v for v in verdicts if v.verdict == "forced"]
        if forced:   # the harness sets these aside before anything the model asked for
            gone = {(v.kind, v.goal) for v in forced}
            for kind, setter, goals in ((GOAL, self.set_goals, list(self._goals)), (SIDE, self.set_side_goals, list(self._side_goals))):
                change = setter([g for g in goals if (kind, g) not in gone], turn, place, about)
                if change is not None:
                    changes.append(replace(change, reason="review_limit"))
            moved = self._update_set_aside([v.goal for v in forced], turn, park_old=True)
            if moved is not None:
                changes.append(replace(moved, reason="review_limit"))
            for v in forced:
                if not any(same_words(v.goal, f.text) for f in self._forced):
                    self._forced.append(SetAside(v.goal, turn))

        def stays(kind: str, goal: str) -> bool:
            v = by_key.get((kind, goal))
            return v is None or v.verdict not in ("done", "drop", "forced")

        old_goals, old_side = list(self._goals), list(self._side_goals)
        new_goals = [g for g in old_goals if stays(GOAL, g)]
        new_side = [g for g in old_side if stays(SIDE, g)]
        held = [(GOAL, review_label(GOAL, i), g) for i, g in enumerate(old_goals) if stays(GOAL, g)]
        held += [(SIDE, review_label(SIDE, i), g) for i, g in enumerate(old_side) if stays(SIDE, g)]
        ignored: list[dict[str, object]] = []
        for kind, add, target, cap in ((GOAL, add_goals, new_goals, MAX_GOALS), (SIDE, add_side, new_side, MAX_SIDE_GOALS)):
            for raw in add or ():
                text = clean_goal(raw)
                if not text:
                    continue
                off = self.forced_match(text)
                if off is not None:
                    ignored.append({"goal": text, "why": "forced_off", "as": off.text})
                    continue
                index = match_goal(text, [g for _, _, g in held])
                if index is not None:
                    k, label, _ = held[index]
                    ignored.append({"goal": text, "why": "already_held", "as": ("goal " if k == GOAL else "side goal ") + label})
                    continue
                if any(same_words(text, g) for g in target):
                    continue
                if len(target) >= cap:
                    ignored.append({"goal": text, "why": "full"})
                    continue
                target.append(text)

        change = self.set_goals(new_goals, turn, place, about)
        if change is not None:
            changes.append(replace(change, reason="review"))
        change = self.set_side_goals(new_side, turn, place, about)
        if change is not None:
            changes.append(replace(change, reason="review"))
        dropped = [v.goal for v in verdicts if v.verdict == "drop"]
        if dropped:
            moved = self._update_set_aside(dropped, turn, park_old=True)
        else:
            moved = self._update_set_aside([], turn, park_old=False)   # a new goal may take one up again
        if moved is not None:
            changes.append(replace(moved, reason="review"))
        changes += self._unlist_doubles(turn)
        self.save()
        return changes, ignored

    @property
    def forced_off(self) -> tuple[SetAside, ...]:
        """Goals the harness set aside at the review limit (``goal_review_limit`` ``drop``), with the turn:
        none of them, nor a rewording, is taken back until ``clear_forced``."""
        return tuple(self._forced)

    def forced_match(self, text: str) -> SetAside | None:
        """The goal forced off that ``text`` is (the same words) or rewords, or None."""
        index = match_goal(clean_goal(text), [f.text for f in self._forced])
        return None if index is None else self._forced[index]

    def clear_forced(self) -> list[str]:
        """Forget the goals forced off (there was progress): they may be taken up again. Returns their
        texts; saves when there were any."""
        texts = [f.text for f in self._forced]
        if texts:
            self._forced = []
            self.save()
        return texts

    # --- the goal ladder (switch goal_ladder, WP8.18) ---------------------------------------

    def ladder_ran(self, goal: str, turn: int) -> LadderRecord:
        """Count a ladder on ``goal``: ``ladders`` + 1, ``last`` = ``turn``. Returns the new record. Does not save."""
        rec = self._goal_ladders.get(goal) or LadderRecord()
        rec = replace(rec, ladders=rec.ladders + 1, last=turn)
        if goal in self._goals:
            self._goal_ladders[goal] = rec
        return rec

    def ladder_end_streak(self, goal: str, mark: str | None) -> int:
        """How many times in a row ``goal`` will have reached the ladder's last question, counting this one:
        the record's ``streak`` + 1 when its ``mark`` is ``mark``, else 1."""
        rec = self._goal_ladders.get(goal)
        return rec.streak + 1 if rec is not None and rec.ends and rec.mark == mark else 1

    def ladder_reached_end(self, goal: str, mark: str | None) -> LadderRecord:
        """``goal`` reached the ladder's last question: ``ends`` + 1, ``streak`` as ``ladder_end_streak``,
        ``mark`` = ``mark``. Returns the new record. Does not save."""
        rec = self._goal_ladders.get(goal) or LadderRecord()
        rec = replace(rec, ends=rec.ends + 1, streak=self.ladder_end_streak(goal, mark), mark=mark)
        if goal in self._goals:
            self._goal_ladders[goal] = rec
        return rec

    def _drop_goal(self, goal: str, turn: int, reason: str) -> Change | None:
        """Take ``goal`` off the goals (no set aside), its stamp and records with it."""
        if goal not in self._goals:
            return None
        old = list(self._goals)
        self._goals = [g for g in self._goals if g != goal]
        self._goal_stamps.pop(goal, None)
        self._goal_reviews.pop(goal, None)
        self._goal_ladders.pop(goal, None)
        return Change("goals", turn, old=old, new=list(self._goals), reason=reason)

    def ladder_done(self, goal: str, turn: int) -> list[Change]:
        """The model chose an event that finished ``goal``: it is taken off for good (``reason``
        ``ladder_done``), not set aside. Saves."""
        change = self._drop_goal(goal, turn, "ladder_done")
        self.save()
        return [change] if change is not None else []

    def ladder_wait(self, goal: str, turn: int, why: str, reason: str, mark: str | None,
                    record: LadderRecord | None = None, block: str | None = None) -> list[Change]:
        """``goal`` leaves the goals to wait for the game to change (``why`` one of ``WAIT_REASONS``, ``reason``
        the sentence shown with it, ``mark`` the story mark now), keeping its stamp and ladder record (or
        ``record``). Past ``MAX_WAITING`` the oldest waiting goal is set aside. Saves."""
        if goal not in self._goals:
            return []
        stamp, ladder = self._goal_stamps.get(goal), record or self._goal_ladders.get(goal)
        change = self._drop_goal(goal, turn, why if why.startswith("ladder") else f"ladder_{why}")
        before = list(self._waiting)
        self._waiting = [w for w in self._waiting if not same_words(w.text, goal)]
        self._waiting.append(WaitingGoal(goal, turn, why, clean_line(reason), mark, stamp, ladder, block))
        changes = [c for c in (change,) if c is not None]
        if len(self._waiting) > MAX_WAITING:
            oldest = self._waiting[: len(self._waiting) - MAX_WAITING]
            self._waiting = self._waiting[len(self._waiting) - MAX_WAITING:]
            moved = self._update_set_aside([w.text for w in oldest], turn, park_old=True)
            if moved is not None:
                changes.append(replace(moved, reason="waiting_full"))
        waited = self._waiting_change(before, turn, reason=why)
        if waited is not None:
            changes.append(waited)
        self.save()
        return changes

    def ladder_first(self, goal: str, text: str, turn: int, place: str | None = None, about: AboutFn | None = None,
                     seen: str | None = None) -> list[Change]:
        """The model named a step missing before ``goal``: ``text`` becomes the first goal, the others keep
        their order behind it (a goal already held that it is, or rewords, is moved first instead). Past
        ``MAX_GOALS`` the last goal other than ``goal`` is set aside. Refused (one ``refused`` change) when the
        text is ``goal`` itself, a goal waiting, or one forced off. Saves."""
        flat = clean_goal(text)
        if not flat:
            return [Change("refused", turn, name="", reason="no_goal")]
        held = match_goal(flat, self._goals)
        if held is not None and self._goals[held] == goal or same_words(flat, goal):
            return [Change("refused", turn, name=flat, reason="same_goal")]
        if self.waiting_match(flat) is not None:
            return [Change("refused", turn, name=flat, reason="waiting")]
        if self.forced_match(flat) is not None or self._is_pinned(flat):
            return [Change("refused", turn, name=flat, reason="forced_off" if self.forced_match(flat) else "pinned")]
        if held is not None:
            first = self._goals[held]
            new = [first] + [g for g in self._goals if g != first]
        else:
            new = [flat] + list(self._goals)
            while len(new) > MAX_GOALS:
                drop = next(g for g in reversed(new) if g not in (goal, flat))
                new.remove(drop)
        old = list(self._goals)
        change = self.set_goals(new, turn, place, about, seen)
        changes = [replace(change, reason="ladder_step")] if change is not None else []
        moved = self._update_set_aside(old, turn, park_old=True)
        if moved is not None:
            changes.append(replace(moved, reason="ladder_step"))
        changes += self._unlist_doubles(turn)
        self.save()
        return changes

    def ladder_reword(self, goal: str, text: str, turn: int, about: AboutFn | None = None) -> list[Change]:
        """The model said ``goal`` was worded wrong: ``text`` takes its place, in the same position, with its
        stamp (``about`` asked again), review and ladder records. Refused when the text is empty, the same
        words, another goal held, a waiting goal or one forced off. Saves."""
        flat = clean_goal(text)
        if not flat or same_words(flat, goal) or goal not in self._goals:
            return [Change("refused", turn, name=flat, reason="same_goal")]
        if any(same_words(flat, g) for g in self._goals if g != goal) or self.waiting_match(flat) is not None \
                or self.forced_match(flat) is not None or self._is_pinned(flat):
            return [Change("refused", turn, name=flat, reason="already_held")]
        flat, _ = _cut(flat, self.entry_tokens)
        old = list(self._goals)
        self._goals = [flat if g == goal else g for g in self._goals]
        for table in (self._goal_stamps, self._goal_reviews, self._goal_ladders):
            if goal in table:
                table[flat] = table.pop(goal)
        stamp = self._goal_stamps.get(flat)
        if stamp is not None and about is not None:
            self._goal_stamps[flat] = replace(stamp, about=_about(about, flat))
        changes = [Change("goals", turn, old=old, new=list(self._goals), reason="ladder_reword")]
        changes += self._unlist_doubles(turn)
        self.save()
        return changes

    def ladder_unreal(self, goal: str, turn: int) -> list[Change]:
        """The model said ``goal`` did not come from the game: it is set aside and forced off (``why``
        ``ladder``): neither it nor a rewording is taken back until ``clear_forced``. Saves."""
        change = self._drop_goal(goal, turn, "ladder_unreal")
        if change is None:
            return []
        changes = [change]
        moved = self._update_set_aside([goal], turn, park_old=True)
        if moved is not None:
            changes.append(replace(moved, reason="ladder_unreal"))
        if not any(same_words(goal, f.text) for f in self._forced):
            self._forced.append(SetAside(goal, turn, "ladder"))
        self.save()
        return changes

    # --- the goal menu (switch goal_menu, WP8.28) -------------------------------------------

    def menu_replace(self, goal: str, text: str, turn: int, place: str | None = None,
                     about: AboutFn | None = None) -> list[Change]:
        """The model picked ``text`` in the goal menu in place of ``goal``: ``text`` becomes the first goal
        (stamped with ``turn`` and ``place``; a goal already held that it is, or rewords, is moved first
        instead), ``goal`` leaves the goals and is set aside, so that writing it again takes it back. The
        changes have ``reason`` ``menu``. Refused (one ``refused`` change, nothing changed) when ``goal`` is
        not a goal, or the text is empty, ``goal`` itself, a goal waiting or one forced off. A pinned goal's
        words become the model's copy, first (WP8.30). Saves."""
        flat = clean_goal(text)
        if goal not in self._goals:
            return [Change("refused", turn, name=flat, reason="not_a_goal")]
        if not flat:
            return [Change("refused", turn, name="", reason="no_goal")]
        held = match_goal(flat, self._goals)
        if held is not None and self._goals[held] == goal or same_words(flat, goal):
            return [Change("refused", turn, name=flat, reason="same_goal")]
        if self.waiting_match(flat) is not None:
            return [Change("refused", turn, name=flat, reason="waiting")]
        if self.forced_match(flat) is not None:
            return [Change("refused", turn, name=flat, reason="forced_off")]
        rest = [g for g in self._goals if g != goal]
        if held is not None:
            first = self._goals[held]
            new = [first] + [g for g in rest if g != first]
        else:
            new = [flat] + rest
        old = list(self._goals)
        change = self.set_goals(new, turn, place, about)
        changes = [replace(change, reason="menu")] if change is not None else []
        moved = self._update_set_aside(old, turn, park_old=True)
        if moved is not None:
            changes.append(replace(moved, reason="menu"))
        changes += self._unlist_doubles(turn)
        self.save()
        return changes

    def wake_waiting(self, mark: str | None, turn: int,
                     holds: Callable[[WaitingGoal], bool] | None = None) -> tuple[list[Change], list[WaitingGoal]]:
        """Every waiting goal set to wait under another mark than ``mark`` comes back to the end of the
        goals, with its stamp and ladder record (one that no longer fits, past ``MAX_GOALS``, is set aside).
        A goal that waits for a block (``WaitingGoal.block``) of which ``holds`` says it is still so goes
        on waiting under the new mark: something else in the game changed, not what stops it (on Dec 2,
        2026 a Potion handed over on Route 1 brought back the goal about a boy who had left, and the 12B
        walked back to the lab for it). None changes nothing. Returns the changes and the goals woken.
        Saves when any woke or was kept."""
        if mark is None or not self._waiting:
            return [], []
        due = [w for w in self._waiting if w.mark != mark]
        if not due:
            return [], []
        kept: list[WaitingGoal] = []
        if holds is not None:
            for w in due:
                try:
                    still = w.why == "blocked" and w.block is not None and bool(holds(w))
                except Exception:
                    still = False
                if still:
                    kept.append(w)
        woken = [w for w in due if w not in kept]
        before = list(self._waiting)
        self._waiting = [replace(w, mark=mark) if w in kept else w for w in self._waiting if w.mark == mark or w in kept]
        if not woken:
            self.save()
            return [], []
        old = list(self._goals)
        back = [w for w in woken if not any(same_words(w.text, g) for g in old)]
        room = max(0, MAX_GOALS - len(old))
        fits, rest = back[:room], back[room:]
        changes: list[Change] = []
        if fits:
            self._goals = old + [w.text for w in fits]
            for w in fits:
                if w.stamp is not None:
                    self._goal_stamps[w.text] = w.stamp
                if w.ladder is not None:
                    self._goal_ladders[w.text] = w.ladder
            changes.append(Change("goals", turn, old=old, new=list(self._goals), reason="woken"))
        if rest:
            moved = self._update_set_aside([w.text for w in rest], turn, park_old=True)
            if moved is not None:
                changes.append(replace(moved, reason="woken"))
        waited = self._waiting_change(before, turn, reason="woken")
        if waited is not None:
            changes.append(waited)
        changes += self._unlist_doubles(turn)
        self.save()
        return changes, woken

    @property
    def next_plan(self) -> NextPlan | None:
        """The model's latest ``next``, or None."""
        return self._next

    @property
    def step_state(self) -> dict[str, object] | None:
        """The state of the model's current step (``help.intent``, WP8.37), as ``intent.StepKeeper`` keeps it
        (opaque here), or None. Saved as ``"step"`` in ``knowledge.json``, so checkpoints and resumes carry it."""
        return self._step_state

    @step_state.setter
    def step_state(self, value: dict[str, object] | None) -> None:
        self._step_state = dict(value) if isinstance(value, dict) else None

    @property
    def character(self) -> CharacterSheet | None:
        """The character sheet the model plays (``help.character``), or None while it has none."""
        return self._character

    def set_character(self, text: object, turn: int, cap_tokens: int, by: str = "start",
                      place: str | None = None) -> Change | None:
        """Keep ``text`` (a text, or an object or list ``sheet_from_value`` reads) as the character sheet, cut
        to ``cap_tokens`` (``cut_sheet``). ``by`` is ``start`` or ``reflection``. Nothing usable, or the same
        sheet again, changes nothing (None). A sheet a reflection sent that was cut carries
        ``SHEET_CUT_NOTICE``. Saves."""
        sheet = sheet_from_value(text)
        if not sheet:
            return None
        sheet, dropped = drop_name_lines(sheet)   # the game names the player (WP8.22)
        if not sheet:
            return None
        kept, cut = cut_sheet(sheet, cap_tokens)
        old = self._character
        if old is not None and old.text == kept:
            return None
        where = _clean_location(place)
        self._character = CharacterSheet(kept, turn, by, where)
        self.save()
        return Change("character", turn, old=None if old is None else old.text, new=kept, reason=by, cut=cut,
                      notice=SHEET_CUT_NOTICE if cut and by != "start" else None, place=where,
                      dropped=tuple(dropped))

    def note_said(self, turn: int, place: str | None, text: str, asked: str = "") -> bool:
        """Keep a comment the model made on ``turn`` in ``place`` (``help.character``), with the actions its reply
        asked for (``asked``). A comment with the same words as the place's newest is not kept again. Saves when
        something was kept; returns whether it was."""
        where = _clean_location(place)
        words = clean_line(text or "")
        if not where or not words:
            return False
        said = self._said.pop(where, [])
        self._said[where] = said   # the place commented in last goes last
        if said and same_words(said[-1].text, words):
            return False
        said.append(SaidComment(turn, words, clean_line(asked or "")))
        del said[:-MAX_SAID_PER_PLACE]
        while len(self._said) > MAX_SAID_PLACES:
            del self._said[next(iter(self._said))]
        self.save()
        return True

    def said_in(self, place: str | None) -> tuple[SaidComment, ...]:
        """The comments kept for ``place``, oldest first (``note_said``)."""
        where = _clean_location(place)
        return tuple(self._said.get(where, ())) if where else ()

    @property
    def pinned(self) -> tuple[str, ...]:
        """The goals the operator set; only the operator changes them."""
        return tuple(self._pinned)

    @property
    def set_aside(self) -> tuple[SetAside, ...]:
        """The goals set aside, oldest first."""
        return tuple(self._set_aside)

    @property
    def entries(self) -> tuple[Entry, ...]:
        """All entries, in the order they were first written."""
        return tuple(self._entries.values())

    @property
    def archived(self) -> tuple[Entry, ...]:
        """The entries put away (WP8.61), in no list of names but still matched and recalled."""
        return tuple(self._archive.values())

    def __len__(self) -> int:
        return len(self._entries)

    def get(self, name: str) -> Entry | None:
        """The entry of that name, also one put away."""
        key = name_key(name)
        return self._entries.get(key) or self._archive.get(key)

    def place_notes(self, place: str | None) -> tuple[PlaceNote, ...]:
        """The notes on ``place``, oldest first (none for an unknown place or None)."""
        return tuple(self._places.get(clean_line(place), ())) if place else ()

    @property
    def places(self) -> dict[str, tuple[PlaceNote, ...]]:
        """Every place with notes, in the order the first note was written."""
        return {place: tuple(notes) for place, notes in self._places.items()}

    # --- writing ---------------------------------------------------------

    def set_goals(
        self, goals: "list[str] | tuple[str, ...]", turn: int, place: str | None = None, about: AboutFn | None = None,
        seen: str | None = None,
    ) -> Change | None:
        """Replace the whole goal list. Returns None when nothing changed. ``place`` is the location label
        of this turn: a goal new to the list is stamped with it and ``turn`` (``carry_stamps``), and with
        what ``about`` says its text points at. A goal with a pinned goal's words stays where the list puts
        it: the model's order is its priority (WP8.30; until Dec 6, 2026 it was left out, unsaid, and Qwen 4
        35B's own list stayed Gym-first under three pinned catch goals it had listed first)."""
        new: list[str] = []
        cut = False
        for goal in goals:
            flat = clean_goal(goal)
            if flat:
                flat, was_cut = _cut(flat, self.entry_tokens)
                cut = cut or was_cut
                if flat not in new:   # an echoed tag stripped can make two items one
                    new.append(flat)
        if len(new) > MAX_GOALS:
            new, cut = new[:MAX_GOALS], True
        if new == self._goals:
            return None
        place = _clean_location(place)
        old, self._goals = list(self._goals), new
        self._goal_stamps = carry_stamps(old, self._goal_stamps, new, turn, place, about, seen)
        self._goal_reviews = _carry_reviews(old, self._goal_reviews, new)
        self._goal_ladders = _carry_reviews(old, self._goal_ladders, new)
        notice = "Some of your goals were too long or too many and were cut short." if cut else None
        return Change("goals", turn, old=old, new=list(new), cut=cut, notice=notice, place=place)

    def set_side_goals(
        self, goals: "list[str] | tuple[str, ...]", turn: int, place: str | None = None, about: AboutFn | None = None,
    ) -> Change | None:
        """Replace the whole side-goal list, as ``set_goals`` does the goals (stamps included)."""
        new: list[str] = []
        cut = False
        for goal in goals:
            flat = clean_goal(goal)
            if flat:
                flat, was_cut = _cut(flat, self.entry_tokens)
                cut = cut or was_cut
                if flat not in new:
                    new.append(flat)
        if len(new) > MAX_SIDE_GOALS:
            new, cut = new[:MAX_SIDE_GOALS], True
        if new == self._side_goals:
            return None
        place = _clean_location(place)
        old, self._side_goals = list(self._side_goals), new
        self._side_stamps = carry_stamps(old, self._side_stamps, new, turn, place, about)
        self._side_reviews = _carry_reviews(old, self._side_reviews, new)
        notice = "Some of your side goals were too long or too many and were cut short." if cut else None
        return Change("side_goals", turn, old=old, new=list(new), cut=cut, notice=notice, place=place)

    def _without_forced(self, goals, turn: int) -> "tuple[list[str] | None, list[Change]]":
        """``goals`` without the items that are, or reword, a goal forced off, and a refusal for each."""
        if goals is None:
            return None, []
        kept, refused = [], []
        for goal in goals:
            hit = self.forced_match(goal) if clean_goal(goal) else None
            if hit is None:
                kept.append(goal)
                continue
            if hit.why == "ladder":
                notice = (f'"{_short(clean_goal(goal), 80)}" was not taken up again: on turn {hit.turn} you said it did '
                          'not come from the game, and it stays aside until something in the game changes.')
            else:
                notice = (f'"{_short(clean_goal(goal), 80)}" was not taken up again: it was set aside at the review limit on '
                          f'turn {hit.turn}, and stays aside until a milestone or more that is new.')
            refused.append(Change("refused", turn, name=clean_goal(goal), reason="forced_off", notice=notice))
        return kept, refused

    def _without_waiting(self, goals, turn: int,
                         back: list[WaitingGoal] | None = None) -> "tuple[list[str] | None, list[Change]]":
        """``goals`` without the items that are, or reword, a waiting goal, and a refusal for each; the
        first refusal of a waiting goal is noted on it (``WaitingGoal.refused``). An item that is a waiting
        goal refused on an earlier turn stays in the list and its waiting goal is added to ``back``: the
        model sent it again, so it comes back (``apply``; WP8.19)."""
        if goals is None:
            return None, []
        kept, refused = [], []
        for goal in goals:
            hit = self.waiting_match(goal) if clean_goal(goal) else None
            if hit is None:
                kept.append(goal)
                continue
            if back is not None and hit.refused is not None and turn > hit.refused:
                kept.append(goal)
                if hit not in back:
                    back.append(hit)
                continue
            if hit.refused is None:
                self._waiting = [replace(w, refused=turn) if w is hit else w for w in self._waiting]
            refused.append(Change("refused", turn, name=clean_goal(goal), reason="waiting", notice=(
                f'"{_short(clean_goal(goal), 80)}" is waiting for something in the game to change (since turn '
                f'{hit.turn}) and was not taken back; it comes back to your goals by itself when that happens. '
                'If you want it back now, send it again on a later turn: the second time it comes back.')))
        return kept, refused

    def _taken_back(self, back: list[WaitingGoal], turn: int) -> list[Change]:
        """The waiting goals in ``back`` (``_without_waiting``) leave the waiting list: a ``waiting`` change
        with reason ``sent_again`` and one notice per goal."""
        if not back:
            return []
        before = list(self._waiting)
        self._waiting = [w for w in self._waiting if w not in back]
        change = self._waiting_change(before, turn, reason="sent_again")
        if change is None:
            return []
        notice = " ".join(f'"{_short(w.text, 80)}" was waiting since turn {w.turn}; you sent it again, so it is '
                          'one of your goals again.' for w in back)
        return [replace(change, notice=notice)]

    def _restore_taken_back(self, back: list[WaitingGoal], turn: int) -> None:
        """A goal taken back from waiting keeps the stamp it had (its turn and place written) and its
        ladder record, the latest ladder counted from ``turn`` so that ``prompt.ladder_gap`` turns pass
        before the ladder asks about it again."""
        for w in back:
            for held, stamps in ((self._goals, self._goal_stamps), (self._side_goals, self._side_stamps)):
                index = match_goal(w.text, list(held))
                if index is None:
                    continue
                text = held[index]
                if w.stamp is not None:
                    stamps[text] = w.stamp
                if held is self._goals and w.ladder is not None:
                    self._goal_ladders[text] = replace(w.ladder, last=turn)

    def _take_back_waiting(self, goals, turn: int) -> Change | None:
        """An operator's goals: a waiting goal they list is no longer waiting (the list change)."""
        if not self._waiting or not goals:
            return None
        before = list(self._waiting)
        self._waiting = [w for w in self._waiting if not any(clean_goal(g) and match_goal(clean_goal(g), [w.text]) is not None
                                                             for g in goals)]
        return self._waiting_change(before, turn)

    def _waiting_change(self, before: list[WaitingGoal], turn: int, reason: str | None = None) -> Change | None:
        if before == self._waiting:
            return None
        return Change("waiting", turn, old=[w.to_json() for w in before], new=[w.to_json() for w in self._waiting],
                      reason=reason)

    def _is_pinned(self, text: str) -> bool:
        return any(same_words(text, p) for p in self._pinned)

    def set_pinned(self, goals: "list[str] | tuple[str, ...]", turn: int) -> Change | None:
        """Replace the whole list of pinned goals (the operator's; an empty list clears it). Returns None
        when nothing changed."""
        new: list[str] = []
        cut = False
        notes: list[str] = []
        for goal in goals:
            flat = clean_goal(goal)
            if flat:
                flat, was_cut = cut_pinned(flat)    # the operator's words: a cap of their own (WP8.57)
                cut = cut or was_cut
                if was_cut:
                    notes.append(f"goal {len(new) + 1} was over {PINNED_GOAL_CHARS} characters and is shown cut "
                                 f"after its last whole sentence, marked {PINNED_CUT_MARK}")
                new.append(flat)
        if len(new) > MAX_PINNED:
            notes.append(f"only the first {MAX_PINNED} of {len(new)} were kept")
            new, cut = new[:MAX_PINNED], True
        if new == self._pinned:
            return None
        old, self._pinned = list(self._pinned), new
        return Change("pinned", turn, old=old, new=list(new), cut=cut, notice="; ".join(notes) or None)

    def _aside_change(self, before: list[SetAside], turn: int) -> Change | None:
        if before == self._set_aside:
            return None
        return Change("set_aside", turn, old=[a.to_json() for a in before], new=[a.to_json() for a in self._set_aside])

    def set_set_aside(self, goals: "list[str] | tuple[str, ...]", turn: int) -> Change | None:
        """Replace the whole list of goals set aside. A text already in the list keeps its turn;
        a new one gets ``turn``. Returns None when nothing changed."""
        before = list(self._set_aside)
        old_turns = {name_key(a.text): a.turn for a in before}
        new: list[SetAside] = []
        for goal in goals:
            flat = clean_goal(goal)
            if not flat or self._is_pinned(flat):
                continue
            flat, _ = _cut(flat, self.entry_tokens)
            key = name_key(flat)
            if any(name_key(a.text) == key for a in new):
                continue
            new.append(SetAside(flat, old_turns.get(key, turn)))
        self._set_aside = new[-MAX_SET_ASIDE:]
        return self._aside_change(before, turn)

    def _update_set_aside(self, old_goals: list[str], turn: int, park_old: bool) -> Change | None:
        """After the goals changed: take a goal that is set aside out when it is back in the goals (or a
        rewording of one is) and, with ``park_old``, put every old goal that is no longer in the goals
        on the list, newest last. An old goal that a new goal rewords is not set aside, and one that
        rewords an entry already on the list replaces that entry (with the newer turn)."""
        before = list(self._set_aside)
        now = [*self._goals, *self._side_goals]   # a goal moved to the side goals is still held
        kept = [a for a in before if not any(is_rewording(a.text, g) for g in now)]
        if park_old:
            for goal in old_goals:
                if any(name_key(goal) == name_key(g) or is_rewording(goal, g) for g in now) or self._is_pinned(goal):
                    continue
                kept = [a for a in kept if not is_rewording(a.text, goal)]
                kept.append(SetAside(goal, turn))
                self._count_parked(goal, turn)
        self._set_aside = kept[-MAX_SET_ASIDE:]
        return self._aside_change(before, turn)

    def _count_parked(self, goal: str, turn: int) -> None:
        old = self.parked(goal)
        self._parked = [p for p in self._parked if p is not old]
        self._parked.append(Parked(goal, old.times + 1 if old else 1, old.first if old else turn, turn))
        self._parked = self._parked[-MAX_PARKED:]

    def parked(self, goal: str) -> Parked | None:
        """How often ``goal`` was set aside so far, or None: never, or not since it was last done."""
        numbers = re.findall(r"\d+", goal)
        for p in reversed(self._parked):
            if _same_goal(p.text, goal) or (re.findall(r"\d+", p.text) == numbers and is_rewording(p.text, goal)):
                return p
        return None

    def _unlist_held(self, turn: int) -> Change | None:
        """Take off the list of goals set aside every entry that is a goal or side goal held now
        (``_same_goal``), so that no goal is shown in both (a change with ``reason`` ``held``, or None).
        Run after every write to the lists: on Dec 2, 2026 a reflection's ``set_aside`` named a side goal it
        kept, and the 12B was shown it as both for 28 turns, the set-aside copy outliving a ``done``."""
        held = (*self._goals, *self._side_goals)
        kept = [a for a in self._set_aside if not any(_same_goal(a.text, g) for g in held)]
        if len(kept) == len(self._set_aside):
            return None
        before, self._set_aside = list(self._set_aside), kept
        return replace(self._aside_change(before, turn), reason="held")

    def _unlist_side_held(self, turn: int) -> Change | None:
        """Take off the side goals every one that is a goal held now, or rewords one: the main goals win
        (WP8.26). A rewording here is ``is_rewording`` of the whole texts and of their words without the
        numbers, never across other numbers: the man at (5,4) is not the one at (6,4), and "Look at (5,14)
        again" does not reword "Read the sign at (5,14)" (alone the shared coordinate would make it one; the
        model is not told of this change, so a loose match would lose a side goal unseen). A ``side_goals``
        change with ``reason`` ``held_as_goal`` and no notice (bookkeeping), or None. The skills bench saves
        held "Check the item ball at (24,6)" as both, so the model was shown it, and its goal note, twice."""
        def words(text: str) -> str:
            return re.sub(r"\d+", " ", text)

        def doubled(side: str) -> bool:
            return any(_same_goal(side, g) or (is_rewording(side, g) and not _other_numbers(side, g)
                                               and is_rewording(words(side), words(g)))
                       for g in self._goals)
        kept = [s for s in self._side_goals if not doubled(s)]
        if len(kept) == len(self._side_goals):
            return None
        old, self._side_goals = list(self._side_goals), kept
        self._side_stamps = {g: s for g, s in self._side_stamps.items() if g in kept}
        self._side_reviews = {g: r for g, r in self._side_reviews.items() if g in kept}
        return Change("side_goals", turn, old=old, new=list(kept), reason="held_as_goal")

    def _unlist_doubles(self, turn: int) -> list[Change]:
        """After every write to the lists: no goal is both a goal and a side goal (``_unlist_side_held``),
        nor held and set aside (``_unlist_held``). The changes made, in that order."""
        return [c for c in (self._unlist_side_held(turn), self._unlist_held(turn)) if c is not None]

    def finish(self, done: "list[str] | tuple[str, ...]", turn: int,
               protect: "list[str] | tuple[str, ...]" = (),
               left_out: "list[str] | tuple[str, ...]" = ()) -> list[Change]:
        """Take the goals a reply says are finished (``done``) off for good: each item names one goal, side
        goal or goal set aside (``match_goal``: the same words, else the closest rewording), looked for in
        that order; the goal is removed without being set aside. An item that names a pinned goal takes
        off the model's own copy of it (a goal or side goal; WP8.30), with a notice that the pinned goal
        stays; with no copy, it is refused with a notice, as is an item that names nothing. Returns the
        list changes (kind ``goals``, ``side_goals`` or ``set_aside`` with ``reason`` ``done``, so that a
        replay of the lists stays right) and the
        refusals. A goal in ``protect`` (one the same reply has just written) is never taken off: an
        item that names only such a goal changes nothing and is not refused. Nor is an item that names a
        goal in ``left_out`` (one the same reply's own lists just took off, so it is already gone; WP7.48).
        Does not save."""
        goals, side, aside = list(self._goals), list(self._side_goals), list(self._set_aside)
        waiting = list(self._waiting)
        guarded = set(protect)
        finished: list[str] = []
        refused: list[Change] = []
        copies: list[str] = []     # pinned goals whose model copy was taken off
        for raw in done:
            text = clean_goal(raw)
            if not text:
                continue
            if self._is_pinned(text):
                # The model's own copy only (the same words, never a rewording: "Catch a new pokemon" is not
                # "catch pokemon until you have a full party", another pinned goal's copy); the pinned goal stays.
                for items in (goals, side):
                    index = next((i for i, x in enumerate(items) if x not in guarded and _same_goal(text, x)), None)
                    if index is not None:
                        finished.append(items.pop(index))
                        copies.append(text)
                        break
                else:
                    if guarded and match_goal(text, list(guarded)) is not None:
                        continue
                    if left_out and match_goal(text, list(left_out)) is not None:   # the reply's lists took it off
                        continue
                    refused.append(Change("refused", turn, name=text, reason="pinned",
                                          notice=f'"{_short(text, 80)}" was set by the person running this game; only they can take it off.'))
                continue
            for items, get in ((goals, str), (side, str), (aside, lambda a: a.text), (waiting, lambda w: w.text)):
                open_ = [i for i, x in enumerate(items) if get(x) not in guarded]
                index = match_goal(text, [get(items[i]) for i in open_])
                if index is not None:
                    gone = get(items.pop(open_[index]))
                    finished.append(gone)
                    if items is not aside:   # finished for good: a copy set aside goes with it
                        aside[:] = [a for a in aside if not (_same_goal(a.text, gone) or _same_goal(a.text, text))]
                    break
            else:
                if guarded and match_goal(text, list(guarded)) is not None:
                    continue
                if left_out and match_goal(text, list(left_out)) is not None:
                    continue
                if any(match_goal(text, [f]) is not None for f in finished):
                    continue
                pin = match_goal(text, self._pinned)
                if pin is not None:
                    # a rewording of a pinned goal ("Defeat Sabrina ... and earn the Marsh Badge" for the pinned
                    # "Defeat Sabrina at Saffron City Gym, just east of the Fighting Dojo ..."): not "not one of
                    # your goals", which the model can read under the pinned goals (WP8.57, LUNA T17335)
                    refused.append(Change("refused", turn, name=text, reason="pinned", notice=(
                        f'"{_short(text, 80)}" is a goal the person running this game set ("{_short(self._pinned[pin], 80)}"); '
                        "only they take it off.")))
                    continue
                refused.append(Change("refused", turn, name=text, reason="no_goal",
                                      notice=f'Nothing taken off for "{_short(text, 80)}": it is not one of your goals.'))
        for text in finished:       # done: written again later, it is a new goal (WP7.87)
            ended = self.parked(text)
            self._parked = [p for p in self._parked if p is not ended]
        changes: list[Change] = []
        stays = " ".join(f'"{_short(t, 80)}" is still under the goals set by the person running this game; only they '
                         'take it off.' for t in dict.fromkeys(copies)) or None
        if goals != self._goals:
            old, self._goals = list(self._goals), goals
            self._goal_stamps = {g: s for g, s in self._goal_stamps.items() if g in goals}
            self._goal_reviews = {g: r for g, r in self._goal_reviews.items() if g in goals}
            self._goal_ladders = {g: r for g, r in self._goal_ladders.items() if g in goals}
            changes.append(Change("goals", turn, old=old, new=list(goals), reason="done", notice=stays))
            stays = None
        if side != self._side_goals:
            old, self._side_goals = list(self._side_goals), side
            self._side_stamps = {g: s for g, s in self._side_stamps.items() if g in side}
            self._side_reviews = {g: r for g, r in self._side_reviews.items() if g in side}
            changes.append(Change("side_goals", turn, old=old, new=list(side), reason="done", notice=stays))
        if aside != self._set_aside:
            before, self._set_aside = list(self._set_aside), aside
            changes.append(Change("set_aside", turn, old=[a.to_json() for a in before],
                                  new=[a.to_json() for a in aside], reason="done"))
        if waiting != self._waiting:
            before_w, self._waiting = list(self._waiting), waiting
            changes.append(self._waiting_change(before_w, turn, reason="done"))
        return changes + refused

    def set_next(self, text: str | None, turn: int, start: int | None = None, place: str | None = None) -> Change | None:
        """Keep ``text`` as the model's latest ``next`` (cut past ``next_tokens``; the change's notice says
        so). ``start`` is the first turn whose actions follow it (default ``turn``). None or blank text
        changes nothing; the same text again is a change too (its turn is the new one: the model said it
        again, and the next escalation counts from there). Does not save."""
        flat = clean_line(text or "")
        if not flat:
            return None
        flat, cut = _cut(flat, self.next_tokens)
        old = self._next
        place = _clean_location(place)
        self._next = NextPlan(flat, turn, turn if start is None else start, place)
        notice = 'What you wrote in "next" was too long and was cut short. Keep it to one sentence.' if cut else None
        return Change("next", turn, old=None if old is None else old.text, new=flat, cut=cut, notice=notice, place=place)

    def _restates(self, text: str, shown: str) -> float | None:
        """The restated share of ``text`` when the write is to be refused for it, else None. A text with
        a number or a coordinate the facts do not have (``unshown_numbers``) is never refused."""
        if self.restate_share <= 0 or not shown.strip():
            return None
        if unshown_numbers(text, shown):
            return None
        # A copy of the facts carries their numbers (a position, HP, a level, money). A text with no number
        # is a statement about names the facts also happen to hold: of 20 such refusals in the Gemma runs
        # of Nov 29 to 30, 2026 none was a status copy, and two were what the Mart clerk had just asked.
        #
        # The number of a code name ("TM40", "HM01") names a thing and says nothing of the game's state
        # (WP7.74): until Dec 12, 2026 "Venusaur and Lapras cannot learn TM31 Brick Break; Beedrill
        # can." was refused at share 0.78 (Terra T12946, and six more TM compatibility notes from T12865
        # on, about 25 turns of re-checking): the party and the bag's TMs are in the facts, which of
        # them can learn a TM only on the teach screen.
        if not _DIGITS.search(_CODE_NAME.sub(" ", text)):
            return None
        share = restate_share(text, shown)
        if share < self.restate_share or not copies_status(text, shown):
            return None
        return round(share, 2)

    def write(
        self, name: str, text: str | None, turn: int, basis: str | None = None, shown: str = "",
        place: str | None = None,
    ) -> Change | None:
        """Add, replace or delete one entry (``text`` empty or None deletes). ``basis`` is one of
        ``BASES`` or None; ``shown`` is what the model is shown every turn (see ``restate_share``);
        ``place`` is the location label of this turn, stored on the entry the write adds or rewrites.
        Returns None when the write changes nothing."""
        clean_name = clean_line(name or "")
        place = _clean_location(place)
        key = clean_name.casefold()
        sent = clean_line(text or "")
        flat = strip_claim_lines(sent)   # a claim line copied from under an entry (WP8.38)
        basis = parse_basis(basis)
        existing = self._entries.get(key) or self._archive.get(key)
        if not key:
            return Change("refused", turn, name="", new=flat, reason="no_name",
                          notice="Not saved: an entry needs a name.")
        if sent and not flat:
            # Only a copied claim line: empty once it is stripped, but not a delete (WP8.58).
            return Change("refused", turn, name=clean_name, old=existing.text if existing else None, new=sent,
                          reason="copied", basis=basis, notice=_copied_notice(clean_name, existing))
        if not flat:
            if existing is None:
                return Change("refused", turn, name=clean_name, reason="not_found",
                              notice=f'Nothing deleted: you have no entry named "{clean_name}".')
            self._entries.pop(key, None)
            self._used.pop(key, None)
            away = self._archive.pop(key, None) is not None
            return Change("deleted", turn, name=existing.name, old=existing.text, reason="archived" if away else None)
        flat, cut = _cut(flat, self.entry_tokens)
        share = self._restates(flat, shown)
        if share is not None:
            return Change("refused", turn, name=clean_name, old=existing.text if existing else None, new=flat,
                          reason="restates", basis=basis, share=share, notice=_restate_notice(clean_name, existing))
        notice = f'"{clean_name}" was too long and was cut short. Keep an entry to a sentence or two.' if cut else None
        if existing is not None:
            away = self._archive.pop(key, None) is not None   # a write brings back an entry put away
            if existing.text == flat and existing.name == clean_name and existing.basis == basis:
                if not away:
                    return None
                self._entries[key] = existing
                self._used[key] = turn
                return Change("restored", turn, name=existing.name, new=existing.text, reason="written")
            self._entries[key] = Entry(clean_name, flat, existing.written, turn, basis, place)
            return Change("replaced", turn, name=clean_name, old=existing.text, new=flat, cut=cut, notice=notice, basis=basis,
                          place=place, reason="archived" if away else None)
        if len(self._entries) >= self.max_entries and (self.when_full == "refuse" or self._oldest_unused(turn) is None):
            return Change(
                "refused", turn, name=clean_name, new=flat, reason="full", basis=basis,
                notice=(f'Not saved: "{clean_name}". Your memory is full ({self.max_entries} entries). '
                        "Delete an entry you no longer need by writing its name with an empty text."),
            )
        self._entries[key] = Entry(clean_name, flat, turn, turn, basis, place)
        return Change("added", turn, name=clean_name, new=flat, cut=cut, notice=notice, basis=basis, place=place)

    def _last_used(self, key: str, entry: Entry) -> int:
        return max(entry.changed, self._used.get(key, 0))

    def _oldest_unused(self, turn: int) -> str | None:
        """The key of the entry that has gone longest without being written, shown in full or recalled; never one
        used on ``turn`` nor one a goal names (all the name's words stand in one goal). None when there is none."""
        goals = [match_words(g) for g in (*self._goals, *self._side_goals, *self._pinned, *(w.text for w in self._waiting))]
        order = sorted((self._last_used(k, e), e.written, k) for k, e in self._entries.items())
        for used, _, key in order:
            if used >= turn:
                return None
            name = match_words(self._entries[key].name)
            if not (name and any(name <= g for g in goals)):
                return key
        return None

    def _put_away(self, turn: int, tell: bool) -> list[Change]:
        """``when_full`` "archive": entries over ``max_entries`` move to the archive, the one unused longest
        first. With ``tell`` (after a write of the model's) the first change carries the one line the model is told."""
        changes: list[Change] = []
        while self.when_full == "archive" and len(self._entries) > self.max_entries:
            key = self._oldest_unused(turn)
            if key is None:
                break
            entry = self._archive[key] = self._entries.pop(key)
            changes.append(Change("archived", turn, name=entry.name, old=entry.text, reason="full"))
        if changes and tell:
            more = f" and {len(changes) - 1} more were" if len(changes) > 1 else " was"
            changes[0] = replace(changes[0], notice=(
                f'Your memory is full ({self.max_entries} entries), so "{changes[0].name}"{more} put away. What is put '
                "away comes back when it matches what you see or when you recall it by name."))
        return changes

    def note_shown(self, names: "list[str] | tuple[str, ...]", turn: int,
                   recalled: "list[str] | tuple[str, ...]" = ()) -> list[Change]:
        """The entries a prompt of ``turn`` showed in full. Under ``when_full`` "archive" they count as used now, and
        one put away comes back (a ``restored`` change, ``reason`` ``matched`` or ``recalled``), for which another may
        be put away. Saves when something moved. Nothing under "refuse"."""
        if self.when_full != "archive":
            return []
        changes: list[Change] = []
        asked = {name_key(n) for n in recalled}
        for key in map(name_key, names):
            entry = self._archive.pop(key, None)
            if entry is not None:
                self._entries[key] = entry
                changes.append(Change("restored", turn, name=entry.name, new=entry.text,
                                      reason="recalled" if key in asked else "matched"))
            if key in self._entries:
                self._used[key] = turn
        if changes:
            changes += self._put_away(turn, tell=False)
            self.save()
        return changes

    def add_place_note(self, place: str | None, text: str | None, turn: int, shown: str = "") -> list[Change]:
        """Add one note to ``place``'s list (never replacing the list). A note that rewords one already
        there (``is_note_rewording``) replaces it and becomes the newest; at ``place_notes_max`` the oldest is
        dropped. Refused when the place is not known or the note restates ``shown``. Does not save."""
        flat = strip_claim_lines(clean_line(text or ""))   # a claim line copied from under a note (WP8.38)
        if not flat:
            return []
        where = clean_line(place or "")
        if not where:
            return [Change("refused", turn, new=flat, reason="no_place",
                           notice="Your place note was not kept: the place you are in is not known.")]
        flat, cut = _cut(flat, self.place_note_tokens)
        share = self._restates(flat, shown)
        if share is not None:
            return [Change("refused", turn, new=flat, reason="restates", share=share, place=where,
                           notice=f"Your place note was not kept: {STATUS_COPY_TEXT}")]
        notice = "Your place note was too long and was cut short. Keep a note to one sentence." if cut else None
        notes = self._places.setdefault(where, [])
        same = next((i for i, n in enumerate(notes) if is_note_rewording(flat, n.text)), None)
        if same is not None:
            if notes[same].text == flat:
                return []  # the same note again: nothing changes
            old = notes.pop(same)
            notes.append(PlaceNote(flat, turn))
            return [Change("place_replaced", turn, old=old.text, new=flat, cut=cut, notice=notice, place=where)]
        changes: list[Change] = []
        while len(notes) >= self.place_notes_max:
            gone = notes.pop(0)
            changes.append(Change("place_dropped", turn, old=gone.text, reason="cap", place=where))
        notes.append(PlaceNote(flat, turn))
        changes.insert(0, Change("place_added", turn, new=flat, cut=cut, notice=notice, place=where))
        return changes

    def drop_place_notes(self, place: str | None, numbers, turn: int) -> list[Change]:
        """Delete the notes with these numbers (1 for the oldest, as the prompt numbers them) from
        ``place``. A number that is not there is refused (``not_found``). Does not save."""
        where = clean_line(place or "")
        notes = self._places.get(where, [])
        changes: list[Change] = []
        drop: set[int] = set()
        for number in numbers:
            if isinstance(number, int) and not isinstance(number, bool) and 1 <= number <= len(notes):
                drop.add(number - 1)
            else:
                changes.append(Change("refused", turn, name=f"note {number}", reason="not_found", place=where or None,
                                      notice=f"Nothing dropped: there is no note number {number} on this place."))
        for index in sorted(drop):
            changes.append(Change("place_dropped", turn, old=notes[index].text, reason="asked", place=where))
        if drop:
            self._places[where] = [n for i, n in enumerate(notes) if i not in drop]
        if where in self._places and not self._places[where]:
            del self._places[where]
        return changes

    def apply_place(
        self, place: str | None, note: str | None, turn: int, drop: "list[int] | tuple[int, ...]" = (), shown: str = ""
    ) -> list[Change]:
        """Apply a reply's ``drop_place_notes`` (first: the numbers are those the prompt showed) and
        ``place_note`` for ``place``. Saves once if anything changed."""
        changes = self.drop_place_notes(place, drop, turn) if drop else []
        changes += self.add_place_note(place, note, turn, shown)
        if any(c.applied for c in changes):
            self.save()
        return changes

    def apply(
        self, goals: "list[str] | tuple[str, ...] | None", writes, turn: int,
        side_goals: "list[str] | tuple[str, ...] | None" = None,
        set_aside: "list[str] | tuple[str, ...] | None" = None, park_old: bool = True,
        pinned: "list[str] | tuple[str, ...] | None" = None,
        shown: str = "", place: str | None = None,
        done: "list[str] | tuple[str, ...] | None" = None,
        about: AboutFn | None = None,
        next_text: str | None = None,
        next_start: int | None = None,
        seen: str | None = None,
    ) -> list[Change]:
        """Apply a reply's ``goals``, ``side_goals`` and ``set_aside`` (None: unchanged) and ``writes``
        (items with ``name``, ``text`` and optionally ``basis``, in order). Saves once if anything changed.
        ``shown`` is what the model is shown every turn; a write that mostly restates it is refused.
        ``place`` is the location label of this turn; each entry written, and each goal or side goal new
        to its list, is stamped with it.

        ``done`` (None or empty: nothing) names goals that are finished; they are taken off for good
        after the lists are set (``finish``), so a goal both left out of ``goals`` and named in ``done``
        is not left on the list of goals set aside.

        ``set_aside`` (a reflection's) replaces the list of goals set aside first; then, when the goals
        change, a new goal that is on that list takes its entry off it and, with ``park_old`` (the
        model's own writes; an operator's replacement passes False), each old goal missing from the
        new goals goes on it.

        ``pinned`` (None: unchanged) is the operator's list only; no reply of the model passes it.
        Setting it comes first. A goal or side goal of the model's with a pinned goal's words is the
        model's copy and stays in its list (WP8.30); a ``done`` takes off that copy only.

        ``about`` (the adapter's ``place_of``, or None) stamps each goal and side goal new to its list with
        the place its text points at. ``next_text`` (a reply's ``next``) is kept as the latest ``NextPlan``
        (``set_next``, first turn after it ``next_start``), applied last.

        ``seen`` (the loop passes it only under ``goal_ladder``) is the game's text the reply was shown; a
        goal new to the list keeps it in its stamp (``GoalStamp.seen``). A goal or side goal that is, or
        rewords, a goal waiting for the game to change (``waiting``) is refused with a notice the first time a
        write of the model's own (``park_old``) lists it, and the turn is noted on it (``WaitingGoal.refused``).
        Listed again by the model on a later turn it comes back, like a goal sent in "done" twice: it leaves
        the waiting list (a ``waiting`` change with reason ``sent_again`` and a one-sentence notice) and is a
        goal again with the stamp it had and its ladder record, the ladder's last run counted from this turn
        (WP8.19: on Dec 2, 2026 the 12B sent the waiting goal "Deliver Oak's Parcel to Professor Oak" 39
        times, each refused, and played 153 turns with no goal at all). An operator's goals take such a goal
        off the waiting list at once."""
        if isinstance(turn, bool) or not isinstance(turn, int) or turn < 0:
            raise ValueError(f"turn must be a non-negative integer, got {turn!r}")
        changes: list[Change] = []
        goals_before = [*self._goals, *self._side_goals]
        if pinned is not None:
            change = self.set_pinned(pinned, turn)
            if change is not None:
                changes.append(change)
        if set_aside is not None:
            change = self.set_set_aside(set_aside, turn)
            if change is not None:
                changes.append(change)
        if park_old and self._forced:   # the model's own write: a goal forced off at the review limit stays off
            goals, refused = self._without_forced(goals, turn)
            side_goals, refused_side = self._without_forced(side_goals, turn)
            changes += refused + refused_side
        back: list[WaitingGoal] = []
        waiting_before = list(self._waiting)
        if park_old and self._waiting:  # the model's own write: refused once, a waiting goal sent again comes back
            goals, refused = self._without_waiting(goals, turn, back)
            side_goals, refused_side = self._without_waiting(side_goals, turn, back)
            changes += refused + refused_side
            changes += self._taken_back(back, turn)
            # A waiting goal the same reply lists and sends in "done" goes on waiting, as the refusal
            # says: on Dec 2, 2026 the "done" took it off the waiting list on the turn of that notice,
            # and the next reply wrote it again as a new goal, its age gone.
            names = [c.name for c in refused + refused_side if c.name]
            if done and names:
                done = [d for d in done if not any(_same_goal(clean_goal(d), n) for n in names)]
        elif not park_old and self._waiting:
            taken = self._take_back_waiting(goals, turn)
            if taken is not None:
                changes.append(taken)
        asked_before = (list(self._done_asked), list(self._done_twice))
        if done and (goals is not None or side_goals is not None):
            goals, side_goals, done, both = self._both(goals, side_goals, done, turn)
            changes += both
        goals_changed, old_goals = False, list(self._goals)
        if goals is not None:
            change = self.set_goals(goals, turn, place, about, seen)
            if change is not None:
                changes.append(change)
                goals_changed = True
        if side_goals is not None:
            change = self.set_side_goals(side_goals, turn, place, about)
            if change is not None:
                changes.append(change)
        if goals_changed:   # after both lists: a goal moved to the side goals is not set aside
            moved = self._update_set_aside(old_goals, turn, park_old)
            if moved is not None:
                changes.append(moved)
        self._restore_taken_back(back, turn)
        if done:
            listed = [clean_goal(g) for g in [*(goals or ()), *(side_goals or ())]]
            # "done" speaks of the goals as they were before this reply. A goal the reply has just
            # written is never taken off by it: Qwen3.6 35B (Nov 30, 2026) sent three new goals with
            # three old ones in "done", the rewording match took two of the new ones off, and eleven
            # turns later the same thing left it with no goal for 19 turns.
            # Nor is one it lists again unchanged: what names it in so many words was dealt with above
            # (``_both``), so only a loose match is left, and Gemma 12B (Dec 1, 2026) sent "Explore the south of Route 1"
            # as done beside its goal "Explore the north of Route 1", lost the north and had no goal.
            written = [g for g in (*self._goals, *self._side_goals)
                       if any(same_words(g, l) for l in listed)
                       or not any(same_words(g, b) for b in goals_before)]
            # A goal or side goal this reply's own lists just left out, and that went nowhere (a side goal
            # is not set aside), was one of the goals: its "done" is no refusal (WP7.48: Qwen 4 35B, Dec 4,
            # 2026, sent "side_goals": [] with the three side goals in "done" and was told each was "not
            # one of your goals", against the prompt that had listed them).
            held = [*self._goals, *self._side_goals, *(a.text for a in self._set_aside)]
            left_out = [g for g in goals_before if g not in held]
            changes += self.finish(done, turn, protect=written, left_out=left_out)
        changes += self._unlist_doubles(turn)
        for item in writes:
            # An entry whose coordinates are those of something the adapter remembers in another place
            # is stamped with that place, not the one the player stands in: a reflection runs after the
            # act, and in a Nov 29, 2026 run the lab's "(3,11)" was shown as "written in Pallet Town".
            where = _about(about, f"{item.name} {item.text or ''}") or place
            change = self.write(item.name, item.text, turn, getattr(item, "basis", None), shown, where)
            if change is not None:
                changes.append(change)
                if change.applied:
                    changes += self._put_away(turn, tell=True)
        if next_text:
            change = self.set_next(next_text, turn, next_start, place)
            if change is not None:
                changes.append(change)
        held = (*self._goals, *self._side_goals)   # a goal that left the lists any other way starts again
        self._done_asked = [a for a in self._done_asked if any(_same_goal(a.text, g) for g in held)]
        self._done_twice = [a for a in self._done_twice if not any(_same_goal(a.text, g) for g in held)]
        if any(c.applied for c in changes) or asked_before != (self._done_asked, self._done_twice) \
                or waiting_before != self._waiting:
            self.save()
        return changes

    def _both(self, goals, side_goals, done, turn: int):
        """The items of ``done`` that the same reply also lists as a goal or side goal. Returns
        ``(goals, side_goals, done, changes)`` with those items dealt with and taken out of ``done``.

        The first time, the goal is kept (refusal ``also_listed``) and the model is told: Gemma 12B sent
        its one-turn-old goal "Deliver Oak's Parcel to Professor Oak" in both fields (Nov 30, 2026), the
        goal was taken off for good, and it never went back. The second time for the same goal, however
        much later, ``done`` is obeyed (the user's decision of Dec 1, 2026): in four games that rule had
        refused 18 goals 35 times, the same two goals on four turns in a row, and 8 were still listed at
        the end, one of them the goal that had stalled a game for 295 turns, on the only turn the model
        tried to retire it. The goal is taken off the lists as they were and left out of this reply's
        (a list change with ``reason`` ``done`` and a notice). A goal taken off that way which a later
        reply puts in both fields again is not put back (refusal ``done_before``); listed without
        ``done`` it comes back as any goal does."""
        listed = [clean_goal(g) for g in [*(goals or ()), *(side_goals or ())]]
        changes: list[Change] = []
        rest: list[str] = []
        out: list[str] = []        # goals this reply lists that are not written
        for d in done:
            text = clean_goal(d)
            if not text or not any(_same_goal(text, g) for g in listed):   # a pinned goal's copy too (WP8.30)
                rest.append(d)
                continue
            where = " and ".join(name for name, items in (("goals", goals), ("side goals", side_goals))
                                 if any(_same_goal(text, clean_goal(g)) for g in items or ()))
            was_off = next((a for a in self._done_twice if _same_goal(text, a.text)), None)
            if was_off is not None:
                out.append(text)
                changes.append(Change("refused", turn, name=text, reason="done_before", notice=(
                    f'"{_short(text, 80)}" was taken off on turn {was_off.turn} and is in both your {where} and '
                    '"done" again, so it was not put back.')))
            elif (any(_same_goal(text, a.text) for a in self._done_asked)
                  and any(_same_goal(text, g) for g in (*self._goals, *self._side_goals))):
                out.append(text)
                self._done_asked = [a for a in self._done_asked if not _same_goal(text, a.text)]
                notice = f'"{_short(text, 80)}" was in both your {where} and "done" a second time, so it was taken off.'
                taken = self.finish([text], turn)
                if any(c.applied for c in taken):
                    self._done_twice = [*self._done_twice, SetAside(text, turn)][-MAX_SET_ASIDE:]
                changes += [replace(c, notice=notice) if c.applied else c for c in taken]
            else:
                self._done_asked.append(SetAside(text, turn))
                changes.append(Change("refused", turn, name=text, reason="also_listed", notice=(
                    f'"{_short(text, 80)}" was in both your {where} and "done" in the same reply, so it was kept. '
                    'If it is finished, send it in "done" again: the second time it is taken off.')))
        if out:
            goals, side_goals = ([g for g in items if not any(_same_goal(clean_goal(g), t) for t in out)]
                                 if items is not None else None for items in (goals, side_goals))
        return goals, side_goals, rest, changes

    # --- files -----------------------------------------------------------

    def _entries_json(self, entries: dict[str, Entry]) -> list[dict[str, object]]:
        return [{**e.to_json(), **({"used": self._used[k]} if self._used.get(k, 0) > e.changed else {})}
                for k, e in entries.items()]

    def to_json(self) -> dict[str, object]:
        data: dict[str, object] = {
            "v": KNOWLEDGE_VERSION, "goals": list(self._goals), "entries": self._entries_json(self._entries),
        }
        if self._archive:
            data["archived"] = self._entries_json(self._archive)
        if self._side_goals:
            data["side_goals"] = list(self._side_goals)
        written = {g: self._goal_stamps[g].to_json() for g in self._goals if g in self._goal_stamps}
        if written:
            data["goals_written"] = written
        side_written = {g: self._side_stamps[g].to_json() for g in self._side_goals if g in self._side_stamps}
        if side_written:
            data["side_goals_written"] = side_written
        if self._pinned:
            data["pinned"] = list(self._pinned)
        if self._set_aside:
            data["set_aside"] = [a.to_json() for a in self._set_aside]
        if self._parked:
            data["parked"] = [p.to_json() for p in self._parked]
        places = {place: [n.to_json() for n in notes] for place, notes in self._places.items() if notes}
        if places:
            data["places"] = places
        if self._next is not None:
            data["next"] = self._next.to_json()
        for key, reviews, goals in (("goals_reviewed", self._goal_reviews, self._goals),
                                    ("side_goals_reviewed", self._side_reviews, self._side_goals)):
            kept = {g: reviews[g].to_json() for g in goals if g in reviews}
            if kept:
                data[key] = kept
        if self._forced:
            data["forced_off"] = [f.to_json() for f in self._forced]
        if self._done_asked:
            data["done_asked"] = [a.to_json() for a in self._done_asked]
        if self._done_twice:
            data["done_twice"] = [a.to_json() for a in self._done_twice]
        ladders = {g: self._goal_ladders[g].to_json() for g in self._goals if g in self._goal_ladders}
        if ladders:
            data["goals_laddered"] = ladders
        if self._waiting:
            data["waiting"] = [w.to_json() for w in self._waiting]
        if self._character is not None:
            data["character"] = self._character.to_json()
        said = {place: [c.to_json() for c in items] for place, items in self._said.items() if items}
        if said:
            data["said"] = said
        if self._step_state is not None:
            data["step"] = self._step_state
        return data

    def save(self, path: Path | str | None = None) -> None:
        """Write ``knowledge.json`` atomically, to ``path`` or to the own path
        (nothing happens when neither is set)."""
        target = Path(path) if path is not None else self.path
        if target is None:
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(json.dumps(self.to_json(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, target)

    @classmethod
    def load(
        cls, path: Path | str, max_entries: int = 200, entry_tokens: int = 60, *,
        restate_share: float = 0.0, place_notes_max: int = 10, place_note_tokens: int = 40, next_tokens: int = 40,
        when_full: str = "refuse",
    ) -> "KnowledgeBase":
        """Read a ``knowledge.json`` back. Entries and place notes are kept as stored, even past
        the caps (a cap only refuses new writes). Malformed items are skipped."""
        kb = cls(max_entries, entry_tokens, path, restate_share=restate_share, place_notes_max=place_notes_max,
                 place_note_tokens=place_note_tokens, next_tokens=next_tokens, when_full=when_full)
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"{path}: not a knowledge base")
        # Goals are cleaned of the prompt's tags (``clean_goal``): files from before WP4.10 can hold goals a
        # model sent back with their tags, doubled; cleaned, two items can become one.
        kb._goals = list(dict.fromkeys(clean_goal(g) for g in data.get("goals", []) if isinstance(g, str) and clean_goal(g)))
        side = data.get("side_goals", [])           # absent in files from before the side goals
        kb._side_goals = (list(dict.fromkeys(clean_goal(g) for g in side if isinstance(g, str) and clean_goal(g)))
                          if isinstance(side, list) else [])
        pinned = data.get("pinned", [])             # absent in files from before the pinned goals
        kb._pinned = [clean_goal(g) for g in pinned if isinstance(g, str) and clean_goal(g)][:MAX_PINNED] if isinstance(pinned, list) else []
        aside = data.get("set_aside", [])           # absent in files from before the goals set aside
        for item in aside if isinstance(aside, list) else []:
            text, turn = (item.get("text"), item.get("turn", 0)) if isinstance(item, dict) else (None, 0)
            if isinstance(text, str) and clean_goal(text) and isinstance(turn, int) and not isinstance(turn, bool):
                kb._set_aside.append(SetAside(clean_goal(text), turn))
        kb._set_aside = kb._set_aside[-MAX_SET_ASIDE:]
        parked = data.get("parked", [])             # absent in files from before WP7.87: the count begins there
        for item in parked if isinstance(parked, list) else []:
            if isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"] and all(
                    type(item.get(k)) is int for k in ("times", "first", "last")):
                kb._parked.append(Parked(item["text"], item["times"], item["first"], item["last"]))
        kb._parked = kb._parked[-MAX_PARKED:]
        kb._unlist_side_held(0)                     # files from before WP8.26 can hold a goal as a side goal too
        kb._unlist_held(0)                          # files from before Dec 2, 2026 can hold a goal in both
        kb._goal_stamps = _load_stamps(data.get("goals_written"), kb._goals)        # absent in older files
        kb._side_stamps = _load_stamps(data.get("side_goals_written"), kb._side_goals)
        kb._goal_reviews = _load_reviews(data.get("goals_reviewed"), kb._goals)    # absent before WP8.17
        kb._side_reviews = _load_reviews(data.get("side_goals_reviewed"), kb._side_goals)
        forced = data.get("forced_off", [])          # absent before goal_review_limit "drop"
        for item in forced if isinstance(forced, list) else []:
            text, turn = (item.get("text"), item.get("turn", 0)) if isinstance(item, dict) else (None, 0)
            why = item.get("why") if isinstance(item, dict) and isinstance(item.get("why"), str) else None
            if isinstance(text, str) and clean_goal(text) and isinstance(turn, int) and not isinstance(turn, bool):
                kb._forced.append(SetAside(clean_goal(text), turn, why))
        laddered = data.get("goals_laddered")         # absent before WP8.18
        for text, item in (laddered.items() if isinstance(laddered, dict) else ()):
            record = LadderRecord.from_json(item)
            if isinstance(text, str) and clean_goal(text) in kb._goals and record is not None:
                kb._goal_ladders[clean_goal(text)] = record
        waiting = data.get("waiting")                # absent before WP8.18, and while none waits
        for item in waiting if isinstance(waiting, list) else ():
            w = WaitingGoal.from_json(item)
            if w is not None:
                kb._waiting.append(w)
        for key, into in (("done_asked", kb._done_asked), ("done_twice", kb._done_twice)):   # absent before Dec 1, 2026
            items = data.get(key, [])
            for item in items if isinstance(items, list) else []:
                text, turn = (item.get("text"), item.get("turn", 0)) if isinstance(item, dict) else (None, 0)
                if isinstance(text, str) and clean_goal(text) and isinstance(turn, int) and not isinstance(turn, bool):
                    into.append(SetAside(clean_goal(text), turn))
        archived = data.get("archived")              # absent before WP8.61 and while nothing was put away
        for items, into in ((data.get("entries", []), kb._entries),
                            (archived if isinstance(archived, list) else [], kb._archive)):
            for item in items:
                if not isinstance(item, dict):
                    continue
                name, text = item.get("name"), item.get("text")
                written, changed = item.get("written", 0), item.get("changed", 0)
                if not (isinstance(name, str) and isinstance(text, str) and isinstance(written, int) and isinstance(changed, int)):
                    continue
                name, text = clean_line(name), clean_line(text)
                if name and text:
                    where = item.get("place")         # absent in files from before entries carried a place
                    into[name.casefold()] = Entry(
                        name, text, written, changed, parse_basis(item.get("basis")),
                        _clean_location(where) if isinstance(where, str) else None,
                    )
                    used = item.get("used")
                    if isinstance(used, int) and not isinstance(used, bool):
                        kb._used[name.casefold()] = used
        for key in kb._entries:                      # one place per name
            kb._archive.pop(key, None)
        places = data.get("places", {})             # absent in files from before the place notes
        for place, notes in places.items() if isinstance(places, dict) else ():
            where = clean_line(place) if isinstance(place, str) else ""
            kept = []
            for note in notes if isinstance(notes, list) else []:
                text, turn = (note.get("text"), note.get("turn", 0)) if isinstance(note, dict) else (None, 0)
                if isinstance(text, str) and clean_line(text) and isinstance(turn, int) and not isinstance(turn, bool):
                    kept.append(PlaceNote(clean_line(text), turn))
            if where and kept:
                kb._places.setdefault(where, []).extend(kept)
        kb._character = CharacterSheet.from_json(data.get("character"))   # absent before WP8.21 and without a sheet
        said = data.get("said", {})                 # absent before WP8.22 and without help.character
        for place, items in said.items() if isinstance(said, dict) else ():
            where = _clean_location(place) if isinstance(place, str) else None
            kept = []
            for item in items if isinstance(items, list) else []:
                text, turn = (item.get("text"), item.get("turn")) if isinstance(item, dict) else (None, None)
                if isinstance(text, str) and clean_line(text) and isinstance(turn, int) and not isinstance(turn, bool):
                    asked = item.get("asked")   # absent before WP8.66
                    kept.append(SaidComment(turn, clean_line(text), clean_line(asked) if isinstance(asked, str) else ""))
            if where and kept:
                kb._said[where] = kept[-MAX_SAID_PER_PLACE:]
        step = data.get("step")                     # absent before WP8.37 and without help.intent
        kb._step_state = dict(step) if isinstance(step, dict) else None
        plan = data.get("next")                     # absent in files from before ``next`` (WP4.10)
        if isinstance(plan, dict):
            text, turn, start, where = plan.get("text"), plan.get("turn"), plan.get("start", plan.get("turn")), plan.get("place")
            if (isinstance(text, str) and clean_line(text) and all(isinstance(x, int) and not isinstance(x, bool)
                                                                for x in (turn, start))):
                kb._next = NextPlan(clean_line(text), turn, start, _clean_location(where) if isinstance(where, str) else None)
        return kb


def _load_reviews(raw: object, goals: list[str]) -> dict[str, GoalReview]:
    """The review records of a ``knowledge.json`` (``{"<goal>": {"kept", "streak", "first"?, "plan"?,
    "plan_turn"?}}``) for the goals it lists; anything malformed is skipped (that goal has no record)."""
    out: dict[str, GoalReview] = {}
    if not isinstance(raw, dict):
        return out

    def count(value: object) -> int | None:
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None

    for text, item in raw.items():
        goal = clean_goal(text) if isinstance(text, str) else ""
        if goal not in goals or not isinstance(item, dict):
            continue
        kept, streak = count(item.get("kept")), count(item.get("streak", 0))
        if kept is None or streak is None:
            continue
        plan = item.get("plan")
        plan = clean_line(plan) if isinstance(plan, str) and clean_line(plan) else None
        out[goal] = GoalReview(kept, min(streak, kept), count(item.get("first")), plan,
                               count(item.get("plan_turn")) if plan else None, count(item.get("since")))
    return out


def _load_stamps(raw: object, goals: list[str]) -> dict[str, GoalStamp]:
    """The stamps of a ``knowledge.json`` (``{"<goal>": {"turn", "place"?}}``) for the goals it lists;
    anything malformed is skipped (that goal has no stamp)."""
    out: dict[str, GoalStamp] = {}
    if not isinstance(raw, dict):
        return out
    for text, item in raw.items():
        goal = clean_goal(text) if isinstance(text, str) else ""
        if goal not in goals or not isinstance(item, dict):
            continue
        turn, where, about, seen = item.get("turn"), item.get("place"), item.get("about"), item.get("seen")
        if isinstance(turn, int) and not isinstance(turn, bool) and turn >= 0:
            out[goal] = GoalStamp(turn, _clean_location(where) if isinstance(where, str) else None,
                                  _clean_location(about) if isinstance(about, str) else None,
                                  " ".join(seen.split()) if isinstance(seen, str) else None)
    return out


# --------------------------------------------------------------------------
# Matching
# --------------------------------------------------------------------------

_WORD = re.compile(r"[^\W\d_]{3,}")

#: Common English words that say nothing about a situation. No game words.
STOP_WORDS = frozenset(
    """
    the and for with you your are was were not but this that these those from has have had can could
    all its into out when then than there here what which who whom how why they them their his her
    she him our ours now will would just did does get got very more most some any also only over
    after before again each one too yes off about been being because while where shall should may
    might must let lets own same such other another use used using much many way done
    """.split()
)


def match_words(text: str) -> frozenset[str]:
    """The words used for matching: lower-cased runs of 3 or more letters, minus ``STOP_WORDS``."""
    return frozenset(w for w in _WORD.findall(text.casefold()) if w not in STOP_WORDS)


def match_entries(entries: "tuple[Entry, ...] | list[Entry]", context: str) -> list[tuple[int, Entry]]:
    """Every entry with its score, best first. Pure and deterministic.

    The score counts the distinct words of the entry that also occur in
    ``context`` (see ``match_words``): a word in the entry's name counts 2, a
    word only in its text counts 1. Ties go to the entry changed most
    recently, then the one written most recently, then the name.
    """
    ctx = match_words(context)
    scored = []
    for entry in entries:
        name_words = match_words(entry.name)
        text_words = match_words(entry.text)
        score = 2 * len(name_words & ctx) + len((text_words - name_words) & ctx)
        scored.append((score, entry))
    scored.sort(key=lambda se: (-se[0], -se[1].changed, -se[1].written, name_key(se[1].name)))
    return scored


# --------------------------------------------------------------------------
# What happened, for the reflection call
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class TranscriptTurn:
    """One finished turn as the reflection call recounts it. Raw data only;
    the prompt builder decides what of it the model is shown."""

    turn: int
    requested: tuple[Action, ...]
    executed: tuple[Button | WalkTo | GoTo, ...]
    stop_event: str | None
    feedback: str
    seen_text: tuple[str, ...] = ()
    dialog: str | None = None
    """The dialog on screen when the turn began (what its prompt showed)."""
    skipped: bool = False
    """The model's reply could not be used, so nothing was pressed."""
    skip_reason: str | None = None
    """Why (``HistoryEntry.skipped``'s reasons); None for a turn that was not skipped."""

