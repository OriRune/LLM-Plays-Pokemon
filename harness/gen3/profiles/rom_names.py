"""Species, move, item, ability, type and nature names, read from the loaded ROM (WP8.68).

The names are the game's own text, so they are read from the person's ROM at run time and not shipped
with the harness. Where each table sits comes from the pret symbol file (the profile's ``symbols``);
the entry sizes come from pret's structs and constants, named beside each one below.

Each table comes in two forms, as the generated tables in ``firered_us_v10_data/names.py`` (a lab-only
copy, made from the pret source) have always had them:

- ``*_rom_names``: the text exactly as the game stores it (ALL CAPS), as the screen draws it;
- ``*_names``: the same made readable by ``display_case`` ("POKé BALL" -> "Poké Ball"). Types are shown
  in full (the ROM abbreviates FIGHT, ELECTR, PSYCHC to fit a menu) and TMs and HMs with their move
  ("TM01 Focus Punch"), from ``sTMHMMoves``.

A ``NameBook`` holds one ROM's tables. ``profile_for`` fills it from the bridge it is given; before that,
a lab checkout falls back to the generated copy, and a checkout without it raises ``NamesNotLoaded``.
"""
from __future__ import annotations

import importlib
import re
from dataclasses import dataclass
from typing import Callable, Iterator, Mapping, Protocol

from harness.gen3.text import decode

# Entry sizes, from pret pokefirered (include/constants/global.h, include/item.h, src/battle_main.c).
SPECIES_NAME_SIZE = 11      # POKEMON_NAME_LENGTH + 1 (gSpeciesNames)
MOVE_NAME_SIZE = 13         # MOVE_NAME_LENGTH + 1 (gMoveNames)
ABILITY_NAME_SIZE = 13      # ABILITY_NAME_LENGTH + 1 (gAbilityNames)
TYPE_NAME_SIZE = 7          # TYPE_NAME_LENGTH + 1 (gTypeNames)
ITEM_SIZE = 44              # sizeof(struct Item) (gItems)
ITEM_NAME_SIZE = 14         # struct Item: u8 name[ITEM_NAME_LENGTH], first in the struct
NATURE_NAME_READ = 16       # gNatureNamePointers point at strings ended by 0xFF; the longest is 8 bytes
ITEM_TM01 = 289             # ITEM_TM01_FOCUS_PUNCH (include/constants/items.h); sTMHMMoves[item - ITEM_TM01]

# SPECIES_EGG (include/constants/species.h) is the id right after gSpeciesNames' last entry; the ROM's
# name table has no entry for it, so its text is taken from the constant's name.
EGG_ROM_NAME = "EGG"

# The ROM's type names are cut to fit a menu; the readable names come from the TYPE_ constants
# (include/constants/pokemon.h): TYPE_FIGHTING, TYPE_ELECTRIC, TYPE_PSYCHIC, TYPE_MYSTERY.
TYPE_FULL_WORDS = {"FIGHT": "Fighting", "ELECTR": "Electric", "PSYCHC": "Psychic", "???": "Mystery"}

# Words that stay upper case when the ROM's ALL CAPS text is made readable.
_KEEP_UPPER = {"HP", "PP", "TM", "HM", "SS", "S.S.", "X", "EXP", "TV", "PC", "II", "III"}
_DOTTED_INITIALS = re.compile(r"^(?:[A-Z]\.)+$")
_TM_NUMBER = re.compile(r"^(?:TM|HM)\d+$")

TABLE_KEYS = ("species_rom_names", "species_names", "move_rom_names", "move_names", "item_rom_names",
              "item_names", "ability_rom_names", "ability_names", "type_rom_names", "type_names",
              "nature_rom_names", "nature_names")


class NamesNotLoaded(LookupError):
    """A name was asked for before any ROM was read and no lab copy of the tables exists."""


class RomReader(Protocol):
    """What reading the names needs from a bridge (a subset of harness.core.interfaces.Bridge)."""

    def read_range(self, address: int, length: int) -> bytes: ...
    def read32(self, address: int) -> int: ...


def display_case(text: str) -> str:
    """'POKé BALL' -> 'Poké Ball', 'DOUBLE-EDGE' -> 'Double-Edge', 'TM01' stays.

    Machine names like TM01, dotted initials like S.S., and the words in _KEEP_UPPER keep their case.
    Everything else is capitalised. The same rule as ``display_case`` in tools/gen_tables.py.
    """
    def word(w: str) -> str:
        if not w or w in _KEEP_UPPER or _TM_NUMBER.match(w) or _DOTTED_INITIALS.match(w):
            return w
        if not any(c.isalpha() for c in w):
            return w
        return w[0].upper() + w[1:].lower()

    return " ".join("-".join(word(w) for w in part.split("-")) for part in text.split(" "))


@dataclass(frozen=True)
class NameTables:
    species_rom_names: Mapping[int, str]
    species_names: Mapping[int, str]
    move_rom_names: Mapping[int, str]
    move_names: Mapping[int, str]
    item_rom_names: Mapping[int, str]
    item_names: Mapping[int, str]
    ability_rom_names: Mapping[int, str]
    ability_names: Mapping[int, str]
    type_rom_names: Mapping[int, str]
    type_names: Mapping[int, str]
    nature_rom_names: Mapping[int, str]
    nature_names: Mapping[int, str]


def _fixed(bridge: RomReader, symbols: Mapping[str, tuple[int, int | None]], name: str, stride: int,
           length: int) -> dict[int, str]:
    address, size = symbols[name]
    if not size or size % stride:
        raise ValueError(f"{name}: size {size} is not a whole number of {stride}-byte entries")
    data = bridge.read_range(address, size)
    return {i: decode(data[i * stride:i * stride + length]) for i in range(size // stride)}


def read_tables(bridge: RomReader, symbols: Mapping[str, tuple[int, int | None]]) -> NameTables:
    """Every name table, read from the ROM behind ``bridge`` at the addresses ``symbols`` gives."""
    species = _fixed(bridge, symbols, "gSpeciesNames", SPECIES_NAME_SIZE, SPECIES_NAME_SIZE)
    species[len(species)] = EGG_ROM_NAME
    moves = _fixed(bridge, symbols, "gMoveNames", MOVE_NAME_SIZE, MOVE_NAME_SIZE)
    abilities = _fixed(bridge, symbols, "gAbilityNames", ABILITY_NAME_SIZE, ABILITY_NAME_SIZE)
    types = _fixed(bridge, symbols, "gTypeNames", TYPE_NAME_SIZE, TYPE_NAME_SIZE)
    items = _fixed(bridge, symbols, "gItems", ITEM_SIZE, ITEM_NAME_SIZE)
    address, size = symbols["gNatureNamePointers"]
    natures = {i: decode(bridge.read_range(bridge.read32(address + 4 * i), NATURE_NAME_READ))
               for i in range((size or 0) // 4)}

    moves_shown = {i: display_case(n) for i, n in moves.items()}
    items_shown = {i: display_case(n) for i, n in items.items()}
    address, size = symbols["sTMHMMoves"]
    tm_moves = bridge.read_range(address, size or 0)
    for slot in range(len(tm_moves) // 2):
        move = int.from_bytes(tm_moves[2 * slot:2 * slot + 2], "little")
        item = ITEM_TM01 + slot
        if item in items and move in moves_shown:
            items_shown[item] = f"{items[item]} {moves_shown[move]}"

    tables = NameTables(
        species_rom_names=species, species_names={i: display_case(n) for i, n in species.items()},
        move_rom_names=moves, move_names=moves_shown,
        item_rom_names=items, item_names=items_shown,
        ability_rom_names=abilities, ability_names={i: display_case(n) for i, n in abilities.items()},
        type_rom_names=types, type_names={i: TYPE_FULL_WORDS.get(n) or display_case(n) for i, n in types.items()},
        nature_rom_names=natures, nature_names={i: display_case(n) for i, n in natures.items()},
    )
    _check(tables)
    return tables


def _check(tables: NameTables) -> None:
    """Refuse tables that did not come from a real ROM: an unmapped byte, or empty early names."""
    for key in TABLE_KEYS:
        bad = [(i, n) for i, n in getattr(tables, key).items() if "[?" in n]
        if bad:
            raise ValueError(f"{key}: {len(bad)} names hold bytes the character map lacks, first {bad[:3]}")
    for key in ("species_rom_names", "move_rom_names", "item_rom_names", "ability_rom_names"):
        table = getattr(tables, key)
        named = sum(1 for n in table.values() if any(c.isalpha() for c in n))
        if named < 0.8 * len(table):
            raise ValueError(f"{key}: only {named} of {len(table)} names hold a letter: is this a real ROM?")


class NameBook:
    """The name tables of one ROM: read from it once (``load``), else from a lab-only generated copy."""

    def __init__(self, symbols: Mapping[str, tuple[int, int | None]], fallback: str | None = None):
        self._symbols = symbols
        self._fallback = fallback
        self._tables: NameTables | None = None
        self._views: dict[str, NameView] = {}
        self.source: str | None = None
        """'rom' once read from a ROM, 'lab copy' when taken from the fallback module, None before."""

    def load(self, bridge: RomReader) -> None:
        """Read the tables from ``bridge``'s ROM (the bridge must hold this profile's ROM). Once per book."""
        if self.source == "rom":
            return
        self._tables = read_tables(bridge, self._symbols)
        self.source = "rom"

    def try_load(self, bridge: object) -> bool:
        """``load`` when the bridge can read memory. A failure is raised only when there is no lab copy to
        fall back to (in the lab the copy equals the ROM, entry by entry: tests/test_profile.py)."""
        if self.source == "rom" or not hasattr(bridge, "read_range") or not hasattr(bridge, "read32"):
            return self.source == "rom"
        try:
            self.load(bridge)  # type: ignore[arg-type]
        except Exception:
            if self._fallback_tables() is None:
                raise
            return False
        return True

    def _fallback_tables(self) -> NameTables | None:
        if not self._fallback:
            return None
        try:
            module = importlib.import_module(self._fallback)
        except ImportError:
            return None
        return NameTables(**{key: getattr(module, key.upper()) for key in TABLE_KEYS})

    def tables(self) -> NameTables:
        if self._tables is None:
            tables = self._fallback_tables()
            if tables is None:
                raise NamesNotLoaded("the game's names are read from the ROM: open the game through "
                                     "profile_for(bridge) (the adapter does) before asking for a name")
            self._tables, self.source = tables, "lab copy"
        return self._tables

    def view(self, key: str) -> "NameView":
        if key not in self._views:
            if key not in TABLE_KEYS:
                raise KeyError(key)
            self._views[key] = NameView(lambda: getattr(self.tables(), key))
        return self._views[key]


class NameView(Mapping[int, str]):
    """One table of a ``NameBook``, read through on every use, so a profile made at import time sees the
    names its ROM gives once it is loaded."""

    def __init__(self, table: Callable[[], Mapping[int, str]]):
        self._table = table

    def __getitem__(self, key: int) -> str:
        return self._table()[key]

    def __iter__(self) -> Iterator[int]:
        return iter(self._table())

    def __len__(self) -> int:
        return len(self._table())

    def __contains__(self, key: object) -> bool:
        return key in self._table()

    def get(self, key, default=None):
        return self._table().get(key, default)

    def __repr__(self) -> str:
        return f"NameView({len(self)} names)"
