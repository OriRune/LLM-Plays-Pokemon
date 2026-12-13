"""What an act changed that the facts do not carry (WP2.28): where an elevator's doors lead, and a Pokémon
sent to the PC because the party was full.

Read-only: ``read_watch(bridge, profile)`` reads at an act's start and end, and the sentence functions compare
two readings. Layouts from pret ``pokefirered`` (pinned commit):

* ``SaveBlock1.dynamicWarp`` (``include/global.h``, ``struct WarpData`` at +0x14: s8 mapGroup, s8 mapNum,
  s8 warpId): where a warp to MAP_DYNAMIC leads. An elevator's floor script sets it (``setdynamicwarp``) and
  ``VAR_ELEVATOR_FLOOR`` with it when the car moves (data/maps/SilphCo_Elevator/scripts.inc, and the Celadon
  Dept. Store's, the Rocket Hideout's and Trainer Tower's lifts). Entering the elevator sets the warp too, but
  not the floor var, so an act counts as a ride only when both changed and the player stayed on the same map.
  The floor's name is the one the elevator's windows show (``sFloorNamePointers``, src/field_specials.c).
* ``gPokemonStoragePtr`` (``struct PokemonStorage``, see ``owned.py``): 14 boxes of 30 ``struct BoxPokemon``
  at +4, ``boxNames[14][9]`` at +0x8344. A Pokémon the game gives while the party is full goes to the first
  free slot ("LAPRAS was transferred to BILL'S PC. It was placed in BOX "BOX1"."); before WP2.28 the result
  said nothing of it (Terra T4447, T4581).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

from harness.gen3 import text as gtext
from harness.gen3.owned import BOX_POKEMON_SIZE, IN_BOX_COUNT, STORAGE_BOXES, TOTAL_BOXES_COUNT, box_species_id
from harness.gen3.party import BOX_FLAGS, BOX_NICKNAME, FLAG_HAS_SPECIES, _display_name, read_party_in_order

SB1_DYNAMIC_WARP = 0x14          # SaveBlock1.dynamicWarp: s8 mapGroup, s8 mapNum, s8 warpId
ELEVATOR_FLOOR_VAR = "VAR_ELEVATOR_FLOOR"
FLOOR_NAMES = 16                 # sFloorNamePointers: B4F, B3F, B2F, B1F, 1F .. 11F, ROOFTOP
STORAGE_BOX_NAMES = 0x8344       # struct PokemonStorage: u8 boxNames[14][BOX_NAME_LENGTH + 1]
BOX_NAME_SIZE = 9
NICKNAME_LEN = 10


@dataclass(frozen=True)
class Watch:
    """One reading: the elevator floor var, the dynamic warp's map, the player's map, the personalities in the
    party, and the boxes' occupants as personality -> (box, slot)."""

    floor: int
    warp: tuple[int, int]
    here: tuple[int, int]
    party: frozenset[int]
    boxes: dict[int, tuple[int, int]]
    carrying: bool = False
    """A Pokémon is carried on the box screen (MOVE: ``sIsMonBeingMoved``), so it is in neither the party nor the
    boxes (WP7.75)."""


def _boxes(bridge, profile) -> dict[int, tuple[int, int]]:
    base = bridge.read32(profile.symbol("gPokemonStoragePtr"))
    if base >> 24 != 0x02:
        # WP7.74: after the end credits the game goes back to the title screen with the storage pointer cleared
        # (Terra T14438): the read had raised and ended the trial. No boxes are read then.
        return {}
    raw = bridge.read_range(base + STORAGE_BOXES, TOTAL_BOXES_COUNT * IN_BOX_COUNT * BOX_POKEMON_SIZE)
    out = {}
    for i in range(TOTAL_BOXES_COUNT * IN_BOX_COUNT):
        at = i * BOX_POKEMON_SIZE
        if raw[at + BOX_FLAGS] & FLAG_HAS_SPECIES:
            out[struct.unpack_from("<I", raw, at)[0]] = divmod(i, IN_BOX_COUNT)
    return out


def read_watch(bridge, profile) -> Watch | None:
    """The reading now, or None when the save block pointer is not set yet (the new-game intro)."""
    sb1 = bridge.read32(profile.symbol("gSaveBlock1Ptr"))
    if sb1 >> 24 != 0x02:
        return None
    from harness.gen3.mode import before_world
    if before_world(bridge, profile)[0] or bridge.read32(profile.symbol("gPokemonStoragePtr")) >> 24 != 0x02:
        # WP7.75: no world yet (the title screen and main menu after the credits' soft reset, Terra T14442): the
        # boxes are not read, so Continue's loaded boxes were not ~19 Pokémon "sent to the PC"
        return None
    from harness.gen3.reader import Reader
    reader = Reader(bridge, profile)
    head = bridge.read_range(sb1, SB1_DYNAMIC_WARP + 3)
    party = frozenset(m.personality for m in read_party_in_order(bridge, profile)[0] if m.state == "ok")
    carrying = bool(bridge.read_range(profile.symbol("sIsMonBeingMoved"), 1)[0])
    return Watch(floor=reader.var(ELEVATOR_FLOOR_VAR), warp=(head[SB1_DYNAMIC_WARP], head[SB1_DYNAMIC_WARP + 1]),
                 here=(head[4], head[5]), party=party, boxes=_boxes(bridge, profile), carrying=carrying)


def floor_name(bridge, profile, floor: int) -> str | None:
    """Floor ``floor`` as the elevator's windows name it, or None."""
    if not 0 <= floor < FLOOR_NAMES:
        return None
    ptr = bridge.read32(profile.symbol("sFloorNamePointers") + 4 * floor)
    return gtext.decode(bridge.read_range(ptr, 12)) or None


def elevator_sentence(bridge, profile, start: Watch | None, end: Watch | None, place_of) -> str | None:
    """"The elevator went to 10F: its doors now lead to Silph Co. - 10F." when the act moved an elevator: the
    floor var and the dynamic warp both changed and the player is on the map the act began on. ``place_of``
    turns (group, number) into the place label the facts use."""
    if start is None or end is None or start.here != end.here:
        return None
    if start.floor == end.floor or start.warp == end.warp:
        return None
    floor = floor_name(bridge, profile, end.floor)
    where = place_of(*end.warp)
    if not floor or not where:
        return None
    return f"The elevator went to {floor}: its doors now lead to {where}."


def pc_sentences(bridge, profile, start: Watch | None, end: Watch | None) -> list[str]:
    """"Lapras joined your Pokémon and was sent to the PC, box "BOX1", because the party is full." for each
    Pokémon in the boxes at the act's end that was in neither the party nor the boxes at its start (a deposit or
    a withdrawal moves one already held). Nothing when the act began with a Pokémon carried on the box screen
    (WP7.75: Terra T16001, PLACE after MOVE read "Pikachu joined your Pokémon and was sent to the PC, box "BOX7"").
    """
    if start is None or end is None or start.carrying:
        return []
    new = [(p, at) for p, at in end.boxes.items() if p not in start.boxes and p not in start.party]
    if not new:
        return []
    base = bridge.read32(profile.symbol("gPokemonStoragePtr"))
    out = []
    for personality, (box, slot) in sorted(new, key=lambda x: x[1]):
        raw = bridge.read_range(base + STORAGE_BOXES + (box * IN_BOX_COUNT + slot) * BOX_POKEMON_SIZE, BOX_POKEMON_SIZE)
        sid = box_species_id(raw, profile)
        if sid is None:
            continue
        species = profile.species_name(sid)
        nickname = gtext.decode(raw[BOX_NICKNAME:BOX_NICKNAME + NICKNAME_LEN])
        name = gtext.decode(bridge.read_range(base + STORAGE_BOX_NAMES + BOX_NAME_SIZE * box, BOX_NAME_SIZE))
        out.append(f"{_display_name(species, nickname)} joined your Pokémon and was sent to the PC, "
                   f"box \"{name or box + 1}\", because the party is full.")
    return out
