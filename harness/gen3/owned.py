"""The species the player owns (party and PC boxes), and the wild foe's species: what the ``caught_new``
condition compares (WP5.10).

Read-only: functions take ``(bridge, profile)``, read memory and never step the emulator. Layouts from pret
``pokefirered`` (pinned commit):

* ``gPokemonStoragePtr`` (``src/pokemon_storage_system.c``) points at ``struct PokemonStorage``
  (``include/pokemon_storage_system.h``): ``u8 currentBox`` at +0, then ``struct BoxPokemon
  boxes[TOTAL_BOXES_COUNT][IN_BOX_COUNT]`` at +4 (14 boxes of 30, 80 bytes each; ``boxNames`` follows at
  +0x8344). pret's offset comment for ``boxes`` says 0x0001, which the struct's alignment does not allow. The block moves with the save blocks, so the pointer is read on every call (AGENTS.md, rule 3).
* ``struct BoxPokemon`` (``include/pokemon.h``) is the first 80 bytes of ``struct Pokemon``: the plain header
  (personality, otId, the flags byte at +0x13 with ``hasSpecies`` and ``isEgg``, the checksum at +0x1C) and the
  48 encrypted bytes at +0x20, decrypted and ordered as ``party.py`` does (``decrypt_secure``,
  ``substruct_offsets``); species is the Growth substruct's first u16. A slot is taken only when
  ``hasSpecies`` is set and the checksum holds; an egg (the Misc substruct's ``isEgg`` bit, or the header's) is
  not a species owned.
* The foe: ``gBattleMons`` (``struct BattlePokemon``, 0x58 bytes, species u16 at +0), the first battler whose
  ``gBattlerPositions`` entry is on the opponent's side (position & 1), among ``gBattlersCount``. The structure
  keeps the last battle's values after it ends, so the caller asks only while a battle runs.

Why not the Pokédex's caught flags: the goal the catch bench pins ("Catch a new pokemon") and the switch it
measures (``catch_facts``: "none in your party") are about what the player has, and a species once owned may have
been released or evolved; party and boxes are what the player has now.
"""
from __future__ import annotations

import struct

from harness.gen3.party import (BOX_CHECKSUM, BOX_FLAGS, BOX_PERSONALITY, BOX_SECURE, FLAG_HAS_SPECIES, G_SPECIES,
                                M_IS_EGG_BIT, M_IV_WORD, SECURE_SIZE, SPECIES_COUNT, checksum_of, decrypt_secure,
                                read_party, substruct_offsets)
from harness.gen3.profiles.profile import Profile

TOTAL_BOXES_COUNT = 14             # include/pokemon_storage_system.h
IN_BOX_COUNT = 30                  # IN_BOX_ROWS (5) * IN_BOX_COLUMNS (6)
BOX_POKEMON_SIZE = 80              # sizeof(struct BoxPokemon)
STORAGE_BOXES = 0x04               # struct PokemonStorage: boxes[][] after u8 currentBox, aligned to 4 (BoxPokemon
                                   # holds u32s); pret's comment says /*0x0001*/, but boxNames at /*0x8344*/ is
                                   # 4 + 14 * 30 * 80, and the emulator shows the first slot's nickname at +0x0C
FLAG_IS_EGG = 0x04                 # BoxPokemon bitfield at +0x13: bit2 isEgg
BATTLE_MON_SIZE = 0x58             # sizeof(struct BattlePokemon)
MAX_BATTLERS = 4                   # MAX_BATTLERS_COUNT


def box_species_id(raw: bytes, profile: Profile) -> int | None:
    """The species id of one 80-byte ``struct BoxPokemon``; None for an empty slot, an egg, or one whose
    checksum fails or whose species is impossible."""
    if len(raw) != BOX_POKEMON_SIZE:
        raise ValueError(f"a BoxPokemon is {BOX_POKEMON_SIZE} bytes, got {len(raw)}")
    flags = raw[BOX_FLAGS]
    if not flags & FLAG_HAS_SPECIES or flags & FLAG_IS_EGG:
        return None
    personality, ot_id = struct.unpack_from("<II", raw, BOX_PERSONALITY)
    secure = decrypt_secure(raw[BOX_SECURE:BOX_SECURE + SECURE_SIZE], personality, ot_id)
    if checksum_of(secure) != struct.unpack_from("<H", raw, BOX_CHECKSUM)[0]:
        return None
    g, _a, _e, m = substruct_offsets(profile, personality)
    species = struct.unpack_from("<H", secure, g + G_SPECIES)[0]
    if struct.unpack_from("<I", secure, m + M_IV_WORD)[0] >> M_IS_EGG_BIT & 1:
        return None
    return species if 0 < species < SPECIES_COUNT else None


def box_species(bridge, profile: Profile) -> list[tuple[int, int, str]]:
    """(box, slot, species name) of every Pokémon in the PC boxes (eggs left out), in box order."""
    base = bridge.read32(profile.symbol("gPokemonStoragePtr"))
    raw = bridge.read_range(base + STORAGE_BOXES, TOTAL_BOXES_COUNT * IN_BOX_COUNT * BOX_POKEMON_SIZE)
    out = []
    for i in range(TOTAL_BOXES_COUNT * IN_BOX_COUNT):
        chunk = raw[i * BOX_POKEMON_SIZE:(i + 1) * BOX_POKEMON_SIZE]
        if not chunk[BOX_FLAGS] & FLAG_HAS_SPECIES:
            continue
        sid = box_species_id(chunk, profile)
        if sid is not None:
            out.append((i // IN_BOX_COUNT, i % IN_BOX_COUNT, profile.species_name(sid)))
    return out


def owned_species(bridge, profile: Profile) -> frozenset[str]:
    """The species names in the party and the PC boxes now (eggs and unreadable slots left out)."""
    party = {m.species for m in read_party(bridge, profile)
             if m.state == "ok" and m.species and not m.is_egg}
    return frozenset(party | {name for _b, _s, name in box_species(bridge, profile)})


def foe_species(bridge, profile: Profile) -> str | None:
    """The species of the first battler on the opponent's side of ``gBattleMons``; None when there is none.
    Meaningful only while a battle runs (the structure is stale after one)."""
    count = min(bridge.read8(profile.symbol("gBattlersCount")), MAX_BATTLERS)
    if count == 0:
        return None
    positions = bridge.read_range(profile.symbol("gBattlerPositions"), count)
    raw = bridge.read_range(profile.symbol("gBattleMons"), count * BATTLE_MON_SIZE)
    for i in range(count):
        if positions[i] & 1:
            sid = struct.unpack_from("<H", raw, i * BATTLE_MON_SIZE)[0]
            if 0 < sid < SPECIES_COUNT:
                return profile.species_name(sid)
    return None
