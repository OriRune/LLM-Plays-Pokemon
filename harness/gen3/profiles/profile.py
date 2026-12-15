"""What one ROM looks like to the Gen 3 adapter: identity, addresses, timing and name tables.

A profile is data. Reader logic asks it questions ("what is species 4 called?", "what
is the address of gMain?") and never hard-codes the answers, so a second ROM is a
second profile and not a change to the readers.

Struct field offsets (where ``pos`` sits inside SaveBlock1 and so on) are not kept here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Protocol

from .rom_names import NameBook, NameView

# What a name lookup returns for an id the tables do not know, so a bad read shows up in the
# facts text instead of raising in the middle of a turn.
_UNKNOWN = "unknown {kind} {number}"


class RomMismatchError(ValueError):
    """The loaded ROM is not the one this profile describes."""


class UnsupportedRomError(ValueError):
    """No profile exists for the loaded ROM."""


class RomIdentity(Protocol):
    """The three Bridge calls that identify a ROM (a subset of harness.core.interfaces.Bridge)."""

    def game_code(self) -> str: ...
    def rom_revision(self) -> int: ...
    def rom_sha1(self) -> str: ...


@dataclass(frozen=True, eq=False)
class Profile:
    name: str
    game_code: str
    revision: int
    rom_sha1: str
    core_version: str
    """Emulator core the scenario save states were made with, e.g. ``mGBA 0.10.5``."""

    press_hold_frames: int
    press_release_frames: int
    """Frames a button is held and then released for one press. Measured, see AGENTS.md."""

    symbols: Mapping[str, tuple[int, int | None]] = field(repr=False)
    """name -> (address, size or None), from the pret symbol file."""

    names: NameBook = field(repr=False)
    """Species, move, item, ability, type and nature names: read from the loaded ROM by ``profile_for``
    (WP8.68), else from the lab-only generated copy. The ``*_names`` / ``*_rom_names`` attributes below
    read through it."""

    maps: Mapping[tuple[int, int], tuple[str, str, int, int]] = field(repr=False)
    """(group, number) -> (map constant, display name, region map section id, map type)."""
    map_sections: Mapping[int, str] = field(repr=False)
    map_types: Mapping[str, int] = field(repr=False)
    """MAP_TYPE_* constant name -> value (``MAP_TYPE_INDOOR`` is 8)."""

    flags: Mapping[str, int] = field(repr=False)
    vars: Mapping[str, int] = field(repr=False)
    status1: Mapping[str, int] = field(repr=False)
    substruct_orders: Mapping[int, tuple[int, int, int, int]] = field(repr=False)
    """personality % 24 -> slot (0..3) of the Growth, Attacks, EVs and Misc substructs."""

    fast_hold_frames: int = 4
    """Frames a direction is held while surfing toward the way the player faces, or on the bicycle: one tile
    (WP7.61; measured, see AGENTS.md). A surfer turning to a new direction keeps ``press_hold_frames``."""

    slope_tile_frames: int = 16
    """Frames a held UP, LEFT or RIGHT takes to move the bicycle one tile on a Cycling Road slope
    (``BikeTransition_Uphill``, a walk-speed step; WP7.63, measured). A press there that has not reached a new tile
    after this many frames and two more is taken as blocked."""

    states_name: str = "firered"
    """Folder under ``states/`` that holds this ROM's scenario start states."""
    rom_sha1_variants: Mapping[str, str] = field(default_factory=dict, repr=False)
    """Other dumps accepted as this ROM: SHA-1 -> how it differs from ``rom_sha1``. Only dumps whose
    differences were read byte by byte and lie outside anything the harness reads or relies on
    (WP9.1: a LeafGreen scene dump that differs in 7 bytes of IdentifyFlash)."""

    # -- identity ----------------------------------------------------------

    def check_rom(self, bridge: RomIdentity) -> None:
        """Raise RomMismatchError unless the bridge's ROM is the one this profile describes."""
        problems = []
        found_code = bridge.game_code()
        found_rev = bridge.rom_revision()
        found_sha = bridge.rom_sha1().lower()
        if found_code != self.game_code:
            problems.append(f"game code {found_code!r}, expected {self.game_code!r}")
        if found_rev != self.revision:
            problems.append(f"revision {found_rev}, expected {self.revision}")
        if found_sha != self.rom_sha1 and found_sha not in self.rom_sha1_variants:
            problems.append(f"SHA-1 {found_sha}, expected {self.rom_sha1}")
        if problems:
            raise RomMismatchError(f"the loaded ROM is not {self.name}: " + "; ".join(problems))

    def matches(self, bridge: RomIdentity) -> bool:
        sha1 = bridge.rom_sha1().lower()
        return (bridge.game_code() == self.game_code and bridge.rom_revision() == self.revision
                and (sha1 == self.rom_sha1 or sha1 in self.rom_sha1_variants))

    # -- addresses ---------------------------------------------------------

    def symbol(self, name: str) -> int:
        """Address of a pret symbol. KeyError (naming the symbol) if the profile lacks it."""
        try:
            return self.symbols[name][0]
        except KeyError:
            raise KeyError(f"{self.name} has no symbol {name!r}; add it to tools/symbols_firered.txt "
                           "and regenerate every profile's table") from None

    def symbol_size(self, name: str) -> int | None:
        self.symbol(name)
        return self.symbols[name][1]

    # -- names -------------------------------------------------------------

    def load_names(self, bridge: object) -> bool:
        """Read the name tables from the bridge's ROM if it can be read; True once they come from a ROM."""
        return self.names.try_load(bridge)

    @property
    def species_rom_names(self) -> NameView:
        return self.names.view("species_rom_names")

    @property
    def species_names(self) -> NameView:
        return self.names.view("species_names")

    @property
    def move_rom_names(self) -> NameView:
        return self.names.view("move_rom_names")

    @property
    def move_names(self) -> NameView:
        return self.names.view("move_names")

    @property
    def item_rom_names(self) -> NameView:
        return self.names.view("item_rom_names")

    @property
    def item_names(self) -> NameView:
        return self.names.view("item_names")

    @property
    def ability_rom_names(self) -> NameView:
        return self.names.view("ability_rom_names")

    @property
    def ability_names(self) -> NameView:
        return self.names.view("ability_names")

    @property
    def type_rom_names(self) -> NameView:
        return self.names.view("type_rom_names")

    @property
    def type_names(self) -> NameView:
        return self.names.view("type_names")

    @property
    def nature_rom_names(self) -> NameView:
        return self.names.view("nature_rom_names")

    @property
    def nature_names(self) -> NameView:
        return self.names.view("nature_names")

    def species_name(self, species: int) -> str:
        return self.species_names.get(species, _UNKNOWN.format(kind="species", number=species))

    def move_name(self, move: int) -> str:
        return self.move_names.get(move, _UNKNOWN.format(kind="move", number=move))

    def item_name(self, item: int) -> str:
        return self.item_names.get(item, _UNKNOWN.format(kind="item", number=item))

    def ability_name(self, ability: int) -> str:
        return self.ability_names.get(ability, _UNKNOWN.format(kind="ability", number=ability))

    def type_name(self, type_id: int) -> str:
        return self.type_names.get(type_id, _UNKNOWN.format(kind="type", number=type_id))

    def nature_name(self, nature: int) -> str:
        return self.nature_names.get(nature, _UNKNOWN.format(kind="nature", number=nature))

    def map_name(self, group: int, number: int) -> str:
        """Display name, such as ``Pallet Town`` or ``Pallet Town: Player's House 2F``."""
        entry = self.maps.get((group, number))
        return entry[1] if entry else f"unknown map {group}.{number}"

    def map_constant(self, group: int, number: int) -> str | None:
        """pret constant such as ``MAP_PALLET_TOWN``, or None for an unknown map."""
        entry = self.maps.get((group, number))
        return entry[0] if entry else None

    def map_type(self, group: int, number: int) -> int | None:
        """The map header's map type value (compare with ``map_types``), or None if unknown."""
        entry = self.maps.get((group, number))
        return entry[3] if entry else None

    # -- flags and vars ----------------------------------------------------

    def flag_id(self, name: str) -> int:
        try:
            return self.flags[name]
        except KeyError:
            raise KeyError(f"{self.name} has no flag {name!r} (names keep their FLAG_ prefix)") from None

    def var_id(self, name: str) -> int:
        try:
            return self.vars[name]
        except KeyError:
            raise KeyError(f"{self.name} has no var {name!r} (names keep their VAR_ prefix)") from None

    def status_conditions(self, status: int) -> list[str]:
        """Names of the status conditions set in a Pokemon's status field, e.g. ``['poison']``.

        Sleep (a turn counter in the low three bits) is reported as ``sleep`` when non-zero.
        """
        out = []
        if status & self.status1["STATUS1_SLEEP"]:
            out.append("sleep")
        for key, label in (("STATUS1_POISON", "poison"), ("STATUS1_BURN", "burn"),
                           ("STATUS1_FREEZE", "freeze"), ("STATUS1_PARALYSIS", "paralysis"),
                           ("STATUS1_TOXIC_POISON", "bad poison")):
            if status & self.status1[key]:
                out.append(label)
        return out
