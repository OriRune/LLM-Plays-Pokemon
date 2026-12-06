"""Tips: sentences from the person running the game, shown first in every prompt (WP5.5, WP8.29).

A tip comes from the config (``[prompt] tips``, under ``help.tips``: a help level, recorded in the run's
``config.toml``) or from the operator during a run (operator kinds ``tip`` and ``tip_remove``: shown
whatever ``help.tips`` says, and they make the trial assisted). Either may be scoped to places: it is
shown only on turns whose location label (``Observation.location``) matches one of them
(``place_matches``). An operator tip may also end after a number of model turns that showed it.

Everything here is generic: a place is any label the adapter gives, compared as text.
"""
from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

SOURCES = ("config", "operator")

VOICES: dict[str, str] = {
    "operator": "Tips from the person running this game",
    "thought": "A thought comes to you",
    "voice": "A voice from the deep tells you",
    "memory": "Something your grandma told you comes back to you",
}
"""``prompt.tips_voice`` -> the title of the tips section. Any other value is used as the title verbatim."""

DEFAULT_VOICE = "operator"


def tips_title(voice: str = DEFAULT_VOICE) -> str:
    """The title of the tips section for ``prompt.tips_voice``: a named voice's title, or the value itself.
    The one place the title is chosen, so it can later follow the character (not built)."""
    voice = " ".join(str(voice or "").split())
    return VOICES.get(voice, voice) if voice else VOICES[DEFAULT_VOICE]


def _fold(text: str) -> str:
    """Case- and accent-insensitive form of a label, with runs of white space as one space."""
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(plain.casefold().split())


def place_matches(place: str, location: str | None) -> bool:
    """Whether a tip's ``place`` covers the location label ``location``: equal, or the label starts with
    the place followed by " - " (a part of the place: "Mt. Moon" covers "Mt. Moon - B1F") or " (" (a part
    of the map: "Route 4" covers "Route 4 (middle part)"). Case and accents are ignored. "Route 2" never
    covers "Route 22".

    A place that names a part ("Route 4 (west part)") also covers the place's bare label ("Route 4"): an
    adapter may name a part only once another part of the place has been seen (the Gen 3 adapter does), so
    on a first visit the label has no part. It does not cover the place's sub-places ("Route 4 - Pokémon
    Center 1F") or its other parts."""
    if not location:
        return False
    p, loc = _fold(place), _fold(location)
    if not p:
        return False
    if loc == p or loc.startswith(p + " - ") or loc.startswith(p + " ("):
        return True
    bare = _bare(p)
    return bare is not None and loc == bare


def _bare(place: str) -> str | None:
    """A folded place that ends in a part, "route 4 (west part)", without it: "route 4"; else None."""
    if not place.endswith(")") or " (" not in place:
        return None
    bare = place[:place.rindex(" (")].strip()
    return bare or None


@dataclass(frozen=True)
class Tip:
    """One tip. ``places`` empty: shown everywhere. ``turns``: an operator tip ends after it was shown on
    this many model turns (None: it stays until removed). ``added``: the turn an operator tip was given before."""

    text: str
    places: tuple[str, ...] = ()
    turns: int | None = None
    source: str = "config"
    added: int | None = None

    def shown_at(self, location: str | None) -> bool:
        return not self.places or any(place_matches(p, location) for p in self.places)

    def label(self) -> str:
        """The tip as the operator is shown it: the text, then where and for how long."""
        out = self.text
        if self.places:
            out += f" [only in: {', '.join(self.places)}]"
        if self.turns is not None:
            out += f" [for {self.turns} turns]"
        return out

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"text": self.text, "source": self.source}
        if self.places:
            out["places"] = list(self.places)
        if self.turns is not None:
            out["turns"] = self.turns
        if self.added is not None:
            out["added"] = self.added
        return out


def tip_text(label: str, v: Any) -> str:
    """One tip's text: a string, not empty, one line. Raises ValueError naming ``label``."""
    if not isinstance(v, str):
        raise ValueError(f"{label}: expected a string, got {v!r}")
    v = v.strip()
    if not v:
        raise ValueError(f"{label}: must not be empty")
    if "\n" in v or "\r" in v:
        raise ValueError(f"{label}: one tip is one line; split it into several tips")
    return v


def tip_places(label: str, v: Any) -> tuple[str, ...]:
    """A list of place names (strings, not empty, one line each). A single string is one place."""
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, (list, tuple)):
        raise ValueError(f"{label}: expected a list of place names, got {v!r}")
    out = []
    for i, place in enumerate(v):
        place = tip_text(f"{label}[{i}]", place)
        out.append(" ".join(place.split()))
    if not out:
        raise ValueError(f"{label}: an empty list; leave places out to show the tip everywhere")
    return tuple(out)


def tip_turns(label: str, v: Any) -> int | None:
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
        raise ValueError(f"{label}: expected a whole number of turns, at least 1, got {v!r}")
    return v


def operator_tip(payload: str, turn: int) -> Tip:
    """The tip of an operator ``tip`` command, added before ``turn``. The payload is either a JSON object
    ``{"text": "...", "places": ["Mt. Moon", "Route 4"], "turns": 50}`` (``places`` and ``turns`` optional),
    or plain text: lines ``places: Mt. Moon, Route 4`` and ``turns: 50`` (any case; left empty, they set
    nothing) set those, and every other line is the tip's text, joined with spaces. Raises ValueError with a
    sentence for the operator."""
    text = (payload or "").strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ValueError(f"the tip is not valid JSON: {exc}") from None
        if not isinstance(data, Mapping):
            raise ValueError("the tip's JSON must be an object")
        unknown = sorted(set(data) - {"text", "places", "turns"})
        if unknown:
            raise ValueError(f"the tip has unknown fields: {', '.join(unknown)} (known: text, places, turns)")
        places = tip_places("places", data["places"]) if data.get("places") is not None else ()
        return Tip(" ".join(tip_text("text", data.get("text")).split()), places,
                   tip_turns("turns", data.get("turns")), "operator", turn)
    words: list[str] = []
    places: tuple[str, ...] = ()
    turns: int | None = None
    for line in text.splitlines():
        key, sep, rest = line.partition(":")
        key = key.strip().lower()
        if sep and key == "places":  # an empty line ("places:") means everywhere
            names = [p for p in rest.split(",") if p.strip()]
            places = tip_places("places", names) if names else ()
        elif sep and key == "turns":  # an empty line ("turns:") means until removed
            if not rest.strip():
                turns = None
                continue
            try:
                turns = tip_turns("turns", int(rest.strip()))
            except ValueError:
                raise ValueError(f"turns: expected a whole number of turns, at least 1, got {rest.strip()!r}") from None
        elif line.strip():
            words.append(line.strip())
    return Tip(tip_text("text", " ".join(" ".join(words).split())), places, turns, "operator", turn)


def tip_payload(text: str, places: Sequence[str] = (), turns: int | None = None) -> str:
    """The inbox payload for an operator tip (the JSON form ``operator_tip`` reads)."""
    data: dict[str, Any] = {"text": text}
    if places:
        data["places"] = list(places)
    if turns is not None:
        data["turns"] = turns
    return json.dumps(data, ensure_ascii=False)


def config_tips(items: Iterable[Any]) -> list[Tip]:
    """``prompt.tips`` as ``Tip``s: a plain string is a tip shown everywhere."""
    return [t if isinstance(t, Tip) else Tip(str(t)) for t in items]


def tips_shown(config_items: Iterable[Any], operator: Iterable[Tip], location: str | None,
               config_on: bool) -> list[Tip]:
    """The tips a prompt at ``location`` shows, in order: the config's (only with ``config_on``, the
    ``help.tips`` switch), then the operator's, each only where its places allow."""
    out = [t for t in config_tips(config_items) if t.shown_at(location)] if config_on else []
    return out + [t for t in operator if t.shown_at(location)]


def config_json(items: Iterable[Any]) -> list[Any]:
    """``prompt.tips`` as plain JSON (a string, or ``{"text", "places"}``), to tell whether a checkpoint's
    tips were made under the same config tips."""
    return [{"text": t.text, "places": list(t.places)} if isinstance(t, Tip) else str(t) for t in items]


def tip_ref(text: str, allow_all: bool = False) -> int | str:
    """The tip a ``tip_on``, ``tip_off``, ``tip_edit`` or ``tip_remove`` names: its number as listed
    ("3" or "#3"), or "all" where allowed. Raises ValueError with a sentence for the operator."""
    word = (text or "").strip().lstrip("#")
    if allow_all and word.lower() == "all":
        return "all"
    if word.isdigit() and int(word) > 0:
        return int(word)
    raise ValueError(f"expected a tip's number{' or all' if allow_all else ''}, got {(text or '').strip()!r}")


def split_ref(text: str) -> tuple[str, str]:
    """``"3 rest of it"`` or ``"3\\nrest"`` -> ``("3", "rest of it")``: a ``tip_edit`` payload."""
    parts = (text or "").strip().split(None, 1)
    return (parts[0] if parts else ""), (parts[1] if len(parts) > 1 else "")


@dataclass
class TipEntry:
    """A tip in a running trial's book: its number (kept for the whole trial, never reused), whether it is
    on (a tip turned off is kept but not shown), the model turns that showed it, and the turn the operator
    last edited it."""

    id: int
    tip: Tip
    on: bool = True
    shown: int = 0
    edited: int | None = None

    @property
    def done(self) -> bool:
        return self.tip.turns is not None and self.shown >= self.tip.turns

    @property
    def turns_left(self) -> int | None:
        return None if self.tip.turns is None else max(0, self.tip.turns - self.shown)

    def line(self) -> str:
        """``#3 [operator, off, 12 turns left] text [only in: ...]``, for the operator."""
        state = [self.tip.source + (" (edited)" if self.edited is not None and self.tip.source == "config" else "")]
        if not self.on:
            state.append("off")
        if self.turns_left is not None:
            state.append(f"{self.turns_left} turns left")
        out = f"#{self.id} [{', '.join(state)}] {self.tip.text}"
        if self.tip.places:
            out += f" [only in: {', '.join(self.tip.places)}]"
        return out

    def to_json(self) -> dict[str, Any]:
        out = {"id": self.id, "on": self.on, "shown": self.shown, **self.tip.to_json()}
        if self.edited is not None:
            out["edited"] = self.edited
        return out

    def view(self, location: str | None) -> dict[str, Any]:
        """The entry for the watch window: everything, and whether a prompt at ``location`` shows it."""
        return {**self.to_json(), "places": list(self.tip.places), "turns": self.tip.turns,
                "turns_left": self.turns_left, "shown_now": self.on and self.tip.shown_at(location)}

    @classmethod
    def from_json(cls, data: Any) -> "TipEntry | None":
        if not isinstance(data, Mapping):
            return None
        try:
            ident, on, shown = data.get("id"), data.get("on", True), data.get("shown", 0)
            added, edited = data.get("added"), data.get("edited")
            source = data.get("source", "operator")
            if isinstance(ident, bool) or not isinstance(ident, int) or ident < 1 or not isinstance(on, bool):
                return None
            if isinstance(shown, bool) or not isinstance(shown, int) or shown < 0 or source not in SOURCES:
                return None
            for v in (added, edited):
                if v is not None and (isinstance(v, bool) or not isinstance(v, int)):
                    return None
            places = tip_places("places", data["places"]) if data.get("places") else ()
            tip = Tip(tip_text("text", data.get("text")), places, tip_turns("turns", data.get("turns")), source, added)
        except ValueError:
            return None
        entry = cls(ident, tip, on, shown, edited)
        return None if entry.done else entry


class TipBook:
    """The tips of a running trial (WP8.29): the config's (numbered 1, 2, ... in order, only under
    ``help.tips``) and the operator's (numbered after them as they are added). The operator may add, edit,
    turn off or on and remove any of them; ``changed`` then says the book is no longer the config's own, so
    checkpoints keep it."""

    def __init__(self, config_items: Iterable[Any] = (), config_on: bool = False):
        self.config_items = tuple(config_items) if config_on else ()
        self.entries: list[TipEntry] = []
        self.next_id = 1
        self.changed = False
        self.reset()

    def reset(self) -> None:
        """Back to the config's tips, all on; numbers already given are not given again."""
        self.entries = [TipEntry(i, t) for i, t in enumerate(config_tips(self.config_items), 1)]
        self.next_id = max(self.next_id, len(self.entries) + 1)
        self.changed = False

    def get(self, ident: int) -> TipEntry:
        for e in self.entries:
            if e.id == ident:
                return e
        have = ", ".join(f"#{e.id}" for e in self.entries) or "none"
        raise ValueError(f"no tip #{ident} (tips now: {have})")

    def add(self, tip: Tip) -> TipEntry:
        entry = TipEntry(self.next_id, tip)
        self.next_id += 1
        self.entries.append(entry)
        self.changed = True
        return entry

    def edit(self, ident: int, tip: Tip, turn: int) -> tuple[TipEntry, TipEntry]:
        """Replace tip ``ident``'s text, places and turns (whole: what is left out is cleared). The turns
        count again from now; the number, the source and on/off stay. Returns (before, after)."""
        entry = self.get(ident)
        before = TipEntry(entry.id, entry.tip, entry.on, entry.shown, entry.edited)
        entry.tip = Tip(tip.text, tip.places, tip.turns, entry.tip.source, entry.tip.added)
        entry.shown, entry.edited = 0, turn
        self.changed = True
        return before, entry

    def set_on(self, ident: int, on: bool) -> tuple[TipEntry, bool]:
        """Turn tip ``ident`` on or off: (the entry, whether that changed anything)."""
        entry = self.get(ident)
        if entry.on == on:
            return entry, False
        entry.on = on
        self.changed = True
        return entry, True

    def remove(self, ref: int | str) -> list[TipEntry]:
        gone = list(self.entries) if ref == "all" else [self.get(int(ref))]
        self.entries = [e for e in self.entries if e not in gone]
        if gone:
            self.changed = True
        return gone

    def shown_at(self, location: str | None) -> list[TipEntry]:
        """The tips a prompt at ``location`` shows: on, not ended, and in one of their places; in book order."""
        return [e for e in self.entries if e.on and not e.done and e.tip.shown_at(location)]

    def count(self, shown: Iterable[TipEntry]) -> list[TipEntry]:
        """After a model turn that showed ``shown``: each with ``turns`` counts one more show; those whose
        turns are used up end (taken out of the book) and are returned."""
        ended = []
        for e in shown:
            if e in self.entries and e.tip.turns is not None:
                e.shown += 1
                if e.done:
                    ended.append(e)
        if ended:
            self.entries = [e for e in self.entries if e not in ended]
            self.changed = True
        return ended

    def listing(self, location: str | None) -> list[dict[str, Any]]:
        return [e.view(location) for e in self.entries]

    def state(self) -> dict[str, Any]:
        return {"config": config_json(self.config_items), "next_id": self.next_id,
                "entries": [e.to_json() for e in self.entries]}

    def restore(self, data: Any) -> list[TipEntry]:
        """Take the book a checkpoint kept (``state``). When it was made under the same config tips it
        replaces this one whole; otherwise the config's tips stay as this config has them and only the
        operator's tips are carried, numbered after them. Returns the entries that differ from the
        config's own (the operator's, and config tips turned off or edited), for the log."""
        if not isinstance(data, Mapping) or not isinstance(data.get("entries"), list):
            return []
        saved = [e for e in (TipEntry.from_json(x) for x in data["entries"]) if e is not None]
        if data.get("config") == config_json(self.config_items):
            self.entries = saved
            n = data.get("next_id")
            top = max([e.id for e in saved] + [len(config_json(self.config_items))]) + 1
            self.next_id = n if isinstance(n, int) and not isinstance(n, bool) and n >= top else top
        else:
            self.reset()
            for e in saved:
                if e.tip.source == "operator":
                    e.id = self.next_id
                    self.next_id += 1
                    self.entries.append(e)
        carried = [e for e in self.entries if e.tip.source == "operator" or not e.on or e.edited is not None]
        fresh = [(i, t) for i, t in enumerate(config_tips(self.config_items), 1)]
        self.changed = bool(carried) or [(e.id, e.tip) for e in self.entries] != fresh
        return carried


LIBRARY_DIR = "tips"
"""The tip library's folder, at the project root: TOML files of ready tips (``load_library``)."""


@dataclass(frozen=True)
class LibraryTip:
    """A ready tip from the library: a short name, the file it came from, and the tip."""

    name: str
    file: str
    tip: Tip


def load_library(folder: Any) -> tuple[list[LibraryTip], list[str]]:
    """The ready tips in ``folder``'s ``*.toml`` files, by file name then order, and the problems found
    (one sentence per file or entry that could not be read; those are skipped). A file is one tip
    (top-level ``name``, ``text``, optional ``places`` and ``turns``) or a list of them as ``[[tip]]``
    tables. ``name`` defaults to the file's name."""
    import tomllib
    from pathlib import Path

    folder = Path(folder)
    found: list[LibraryTip] = []
    problems: list[str] = []
    try:
        files = sorted(p for p in folder.glob("*.toml") if p.is_file())
    except OSError:
        return [], [f"{folder}: cannot be read"]
    for path in files:
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            problems.append(f"{path.name}: {exc}")
            continue
        items = data.get("tip") if "tip" in data else [data]
        if not isinstance(items, list):
            problems.append(f"{path.name}: tip must be a list of tables ([[tip]])")
            continue
        for i, item in enumerate(items):
            where = path.name if len(items) == 1 else f"{path.name} tip {i + 1}"
            try:
                if not isinstance(item, Mapping):
                    raise ValueError("expected a table")
                unknown = sorted(set(item) - {"name", "text", "places", "turns"})
                if unknown:
                    raise ValueError(f"unknown keys {', '.join(unknown)} (known: name, text, places, turns)")
                name = " ".join(str(item.get("name") or path.stem).split())
                places = tip_places("places", item["places"]) if item.get("places") else ()
                tip = Tip(" ".join(tip_text("text", item.get("text")).split()), places,
                          tip_turns("turns", item.get("turns")), "operator")
            except ValueError as exc:
                problems.append(f"{where}: {exc}")
                continue
            found.append(LibraryTip(name, path.name, tip))
    return found, problems


def plain_form(tip: Tip | None = None) -> str:
    """A tip as the plain text ``operator_tip`` reads back, always with its ``places:`` and ``turns:`` lines
    (empty when not set): what the window's tip editor is filled with. None: an empty form."""
    text, places, turns = (tip.text, tip.places, tip.turns) if tip is not None else ("", (), None)
    return "\n".join([text, "places: " + ", ".join(places), "turns: " + ("" if turns is None else str(turns))])
