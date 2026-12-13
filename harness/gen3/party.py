"""Party and battle Pokemon, decoded from RAM (WP2.3).

Everything here is read-only: functions take ``(bridge, profile)``, read memory and never
step the emulator. Struct layouts come from pret ``include/pokemon.h`` at the pinned
commit; every offset below names its struct and field.

Where the data lives
====================

* ``gPlayerParty`` / ``gEnemyParty``: six ``struct Pokemon`` of 100 bytes each. The first
  0x20 bytes of the ``BoxPokemon`` and the trailing battle stats (status, level, HP and the
  five stats) are plain. The 48 bytes at +0x20 (``secure``) are four 12-byte substructs
  (Growth, Attacks, EVs, Misc), XOR-encrypted with ``otId ^ personality`` one u32 at a time
  and stored in an order chosen by ``personality % 24``. The u16 at +0x1C is the sum of the
  decrypted block read as u16s; a mismatch means the data is not a Pokemon.
* ``gBattleMons``: four ``struct BattlePokemon`` of 0x58 bytes, plain, the live values
  during a battle. ``gBattlersCount`` says how many are in use, ``gBattlerPositions`` gives
  each battler's position (side = position & 1, 0 player and 1 opponent) and
  ``gBattlerPartyIndexes`` its slot in its side's party.

What the decoder refuses to invent
==================================

A slot that is all zero or has no species is ``empty``; one whose checksum fails is
``bad_checksum``; a valid checksum with an impossible species or level is ``implausible``.
For those the encrypted fields (species, moves, item, ability, nature ...) are ``None`` and
``PartyMon.line()`` says so; they are never shown as a Pokemon. The plain fields (level, HP,
stats) are kept for a ``bad_checksum`` slot, because they are not covered by the checksum
and the game itself still uses them, but ``usable`` is False.

ROM tables
==========

Base PP (for max PP) and a species' abilities and types are ROM data. They are reached
through ``RomTables``; tests without a ROM give the decoder ``StaticTables`` instead.
"""
from __future__ import annotations

import struct
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Mapping, Protocol

from harness.gen3.profiles.profile import Profile
from harness.gen3.text import decode as _decode_text


def _sym(profile: Profile, name: str) -> int:
    """An address from the generated symbol table (the only source; tests/test_party.py calls this)."""
    return profile.symbol(name)


# --------------------------------------------------------------------------
# struct Pokemon / BoxPokemon (include/pokemon.h)
# --------------------------------------------------------------------------

PARTY_SIZE = 6
POKEMON_SIZE = 100                 # sizeof(struct Pokemon)

BOX_PERSONALITY = 0x00             # BoxPokemon.personality u32
BOX_OT_ID = 0x04                   # BoxPokemon.otId u32 (low 16 bits trainer ID, high 16 secret ID)
BOX_NICKNAME = 0x08                # BoxPokemon.nickname u8[10], not always terminated
NICKNAME_LENGTH = 10               # POKEMON_NAME_LENGTH
BOX_LANGUAGE = 0x12                # BoxPokemon.language u8 (1 = Japanese)
BOX_FLAGS = 0x13                   # BoxPokemon bitfield: bit0 isBadEgg, bit1 hasSpecies, bit2 isEgg
BOX_OT_NAME = 0x14                 # BoxPokemon.otName u8[7]
OT_NAME_LENGTH = 7                 # PLAYER_NAME_LENGTH
BOX_CHECKSUM = 0x1C                # BoxPokemon.checksum u16
BOX_SECURE = 0x20                  # BoxPokemon.secure, 48 encrypted bytes
SECURE_SIZE = 48
SUBSTRUCT_SIZE = 12                # NUM_SUBSTRUCT_BYTES
MON_STATUS = 0x50                  # Pokemon.status u32
MON_LEVEL = 0x54                   # Pokemon.level u8
MON_HP = 0x56                      # Pokemon.hp u16
MON_MAX_HP = 0x58                  # Pokemon.maxHP u16
MON_ATTACK = 0x5A                  # Pokemon.attack u16
MON_DEFENSE = 0x5C                 # Pokemon.defense u16
MON_SPEED = 0x5E                   # Pokemon.speed u16
MON_SP_ATTACK = 0x60               # Pokemon.spAttack u16
MON_SP_DEFENSE = 0x62              # Pokemon.spDefense u16

FLAG_IS_BAD_EGG = 0x01
FLAG_HAS_SPECIES = 0x02

# PokemonSubstruct0 (Growth)
G_SPECIES = 0x00                   # u16
G_HELD_ITEM = 0x02                 # u16
G_EXPERIENCE = 0x04                # u32
G_PP_BONUSES = 0x08                # u8, two bits per move slot
G_FRIENDSHIP = 0x09                # u8
# PokemonSubstruct1 (Attacks)
A_MOVES = 0x00                     # u16[4]
A_PP = 0x08                        # u8[4]
# PokemonSubstruct3 (Misc); the u32 at +4 is hpIV:5 attackIV:5 defenseIV:5 speedIV:5
# spAttackIV:5 spDefenseIV:5 isEgg:1 abilityNum:1, lowest bits first
M_IV_WORD = 0x04
M_IS_EGG_BIT = 30
M_ABILITY_NUM_BIT = 31
# (PokemonSubstruct2, the EVs and contest stats, is not decoded.)

SUBSTRUCT_GROWTH, SUBSTRUCT_ATTACKS, SUBSTRUCT_EVS, SUBSTRUCT_MISC = 0, 1, 2, 3

MON_STAT_NAMES = ("attack", "defense", "speed", "sp_attack", "sp_defense")

# --------------------------------------------------------------------------
# struct BattlePokemon (include/pokemon.h), 0x58 bytes, plain
# --------------------------------------------------------------------------

BATTLE_MON_SIZE = 0x58
MAX_BATTLERS = 4                   # MAX_BATTLERS_COUNT
BM_SPECIES = 0x00                  # u16
BM_ATTACK = 0x02                   # u16
BM_DEFENSE = 0x04                  # u16
BM_SPEED = 0x06                    # u16
BM_SP_ATTACK = 0x08                # u16
BM_SP_DEFENSE = 0x0A               # u16
BM_MOVES = 0x0C                    # u16[4]
BM_IV_WORD = 0x14                  # u32, same bitfield as the Misc substruct (isEgg bit 30, abilityNum bit 31)
BM_STAT_STAGES = 0x18              # s8[8], stored 0..12, 6 = no change
BM_ABILITY = 0x20                  # u8
BM_TYPE1 = 0x21                    # u8
BM_TYPE2 = 0x22                    # u8
BM_PP = 0x24                       # u8[4]
BM_HP = 0x28                       # u16
BM_LEVEL = 0x2A                    # u8
BM_FRIENDSHIP = 0x2B               # u8
BM_MAX_HP = 0x2C                   # u16
BM_ITEM = 0x2E                     # u16
BM_NICKNAME = 0x30                 # u8[11]
BM_PP_BONUSES = 0x3B               # u8
BM_OT_NAME = 0x3C                  # u8[8]
BM_EXPERIENCE = 0x44               # u32
BM_PERSONALITY = 0x48              # u32
BM_STATUS1 = 0x4C                  # u32
BM_STATUS2 = 0x50                  # u32
BM_OT_ID = 0x54                    # u32

DEFAULT_STAT_STAGE = 6             # constants/pokemon.h
# statStages index order: STAT_HP, STAT_ATK, STAT_DEF, STAT_SPEED, STAT_SPATK, STAT_SPDEF, STAT_ACC, STAT_EVASION
STAT_STAGE_NAMES = ("hp", "attack", "defense", "speed", "sp_attack", "sp_defense", "accuracy", "evasion")

# gBattleTypeFlags bits (constants/battle.h)
BATTLE_TYPE_DOUBLE = 1 << 0
BATTLE_TYPE_LINK = 1 << 1
BATTLE_TYPE_TRAINER = 1 << 3
BATTLE_TYPE_SAFARI = 1 << 7
BATTLE_TYPE_GHOST_UNVEILED = 1 << 13   # include/constants/battle.h: with BATTLE_TYPE_GHOST, the Silph Scope is held
BATTLE_TYPE_GHOST = 1 << 15            # a Pokémon Tower GHOST (DoGhostBattle, StartMarowakBattle in battle_setup.c)
GHOST_NAME = "GHOST"                   # gText_Ghost: the nickname those battles give the foe, and all the game shows

# --------------------------------------------------------------------------
# ROM tables
# --------------------------------------------------------------------------

SPECIES_INFO_SIZE = 28             # ROM stride of gSpeciesInfo (sym size 0x2D10 / 412 species)
SPECIES_COUNT = 412                # entries in gSpeciesInfo (SPECIES_NONE .. SPECIES_CHIMECHO)
SI_TYPES = 0x06                    # SpeciesInfo.types u8[2]
SI_ABILITIES = 0x16                # SpeciesInfo.abilities u8[2]
BATTLE_MOVE_SIZE = 12              # ROM stride of gBattleMoves (sym size 0x10A4 / 355 moves)
MOVES_COUNT = 355
BMV_PP = 0x04                      # BattleMove.pp u8 (BattleMove: effect, power, type, accuracy, pp, ...)

STATE_OK = "ok"
STATE_EMPTY = "empty"
STATE_BAD_CHECKSUM = "bad_checksum"
STATE_BAD_EGG = "bad_egg"
STATE_IMPLAUSIBLE = "implausible"


@dataclass(frozen=True)
class SpeciesInfo:
    types: tuple[int, int]
    abilities: tuple[int, int]


class Tables(Protocol):
    def base_pp(self, move: int) -> int | None:
        """PP of a move before PP Ups, or None for an unknown move id."""

    def species_info(self, species: int) -> SpeciesInfo | None:
        """Types and abilities of a species, or None for an unknown species id."""


class RomTables:
    """Move and species data read from the ROM through the bridge. Never cached: the ROM
    buffer is addressed through the bridge on every read."""

    def __init__(self, bridge, profile: Profile):
        self._bridge = bridge
        self._moves = _sym(profile, "gBattleMoves")
        self._species = _sym(profile, "gSpeciesInfo")

    def base_pp(self, move: int) -> int | None:
        if not 0 < move < MOVES_COUNT:
            return None
        return self._bridge.read8(self._moves + move * BATTLE_MOVE_SIZE + BMV_PP)

    def species_info(self, species: int) -> SpeciesInfo | None:
        if not 0 < species < SPECIES_COUNT:
            return None
        raw = self._bridge.read_range(self._species + species * SPECIES_INFO_SIZE, SI_ABILITIES + 2)
        return SpeciesInfo((raw[SI_TYPES], raw[SI_TYPES + 1]), (raw[SI_ABILITIES], raw[SI_ABILITIES + 1]))


class StaticTables:
    """ROM tables from plain dicts, for tests and fixtures that run without the ROM."""

    def __init__(self, base_pp: Mapping[int, int], species_info: Mapping[int, SpeciesInfo]):
        self._pp = dict(base_pp)
        self._info = dict(species_info)

    def base_pp(self, move: int) -> int | None:
        return self._pp.get(move)

    def species_info(self, species: int) -> SpeciesInfo | None:
        return self._info.get(species)


def max_pp(base_pp: int, pp_bonuses: int, slot: int) -> int:
    """``CalculatePPWithBonus``: base PP plus 20% of it per PP Up (two bits per slot)."""
    ups = (pp_bonuses >> (2 * slot)) & 3
    return base_pp + (base_pp * 20 * ups) // 100


# --------------------------------------------------------------------------
# Dataclasses
# --------------------------------------------------------------------------


def _jsonable(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    return value


@dataclass(frozen=True)
class MoveSlot:
    id: int
    name: str
    pp: int
    max_pp: int | None
    """None only when the move id is not in the ROM's move table."""


@dataclass(frozen=True)
class PartyMon:
    slot: int
    state: str
    """``ok``, ``empty``, ``bad_checksum``, ``bad_egg`` or ``implausible``. Only ``ok`` has
    the encrypted fields below."""
    checksum_valid: bool
    personality: int
    ot_id: int
    # plain fields (kept for bad_checksum, None/0 for empty)
    level: int
    hp: int
    max_hp: int
    status: int
    status_names: tuple[str, ...]
    sleep_turns: int | None
    stats: Mapping[str, int]
    # decrypted fields, None unless state == "ok"
    species_id: int | None = None
    species: str | None = None
    nickname: str | None = None
    ot_name: str | None = None
    trainer_id: int | None = None
    secret_id: int | None = None
    language: int | None = None
    is_egg: bool | None = None
    moves: tuple[MoveSlot, ...] = ()
    held_item_id: int | None = None
    held_item: str | None = None
    experience: int | None = None
    friendship: int | None = None
    pp_bonuses: int | None = None
    ability_slot: int | None = None
    ability_id: int | None = None
    ability: str | None = None
    nature_id: int | None = None
    nature: str | None = None
    types: tuple[str, ...] = ()
    read_while_decrypted: bool = False
    """True when the block was caught in RAM in its plain form, mid-update by the game."""

    @property
    def usable(self) -> bool:
        return self.state == STATE_OK

    def to_json(self) -> dict[str, Any]:
        return _jsonable(asdict(self))

    def line(self, *, include_item: bool = False) -> str:
        return party_line(self, include_item=include_item)


@dataclass(frozen=True)
class Battler:
    battler: int
    """Index into gBattleMons (0 = player's, 1 = opponent's in a single battle)."""
    position: int
    """gBattlerPositions: 0 player left, 1 opponent left, 2 player right, 3 opponent right."""
    side: str
    """``player`` or ``opponent`` (position & 1)."""
    party_slot: int
    """gBattlerPartyIndexes: the slot in gPlayerParty or gEnemyParty this battler came from."""
    absent: bool
    """Bit set in gAbsentBattlerFlags (an empty or gone battler)."""
    species_id: int
    species: str
    nickname: str
    level: int
    hp: int
    max_hp: int
    hp_percent: int
    status: int
    status_names: tuple[str, ...]
    sleep_turns: int | None
    status2: int
    stats: Mapping[str, int]
    stat_stages: Mapping[str, int]
    """Stage per stat, -6 to +6 (stored 0 to 12 in RAM). Includes accuracy and evasion;
    the ``hp`` entry is unused by the game."""
    types: tuple[str, ...]
    type_ids: tuple[int, int]
    moves: tuple[MoveSlot, ...]
    ability_id: int
    ability: str
    ability_slot: int
    held_item_id: int
    held_item: str | None
    experience: int
    friendship: int
    pp_bonuses: int
    personality: int
    ot_id: int
    is_egg: bool
    encored_move_id: int = 0
    """``gDisableStructs[battler].encoredMove`` (WP7.36): while not 0 the battler is under Encore, and
    FIGHT uses this move at once, with no move list (``HandleTurnActionSelectionState``)."""
    encored_move: str | None = None
    """The game's name of ``encored_move_id`` (``BUBBLE``), None when not under Encore."""
    encore_turns: int = 0
    """``encoreTimer``: the end-of-turn countdown; the move is forced on this many more turns (the game
    shows no count, as for sleep)."""
    ghost: bool = False
    """An opposing GHOST the game cannot identify (WP7.68, ``unidentified_ghost``): its species, types,
    moves, ability and held item are masked (``species`` "GHOST", ``species_id`` 0), as the game shows only
    "GHOST" and its level. In the JSON only when true, so older logs' facts still compare equal."""
    caught_mark: bool = False
    """The game draws its small ball by this wild foe's name: the species is marked caught in the Pokédex (WP2.30,
    ``read_caught_marks``). For the facts' line only, never in the JSON."""

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        if not d.get("ghost"):
            d.pop("ghost", None)
        d.pop("caught_mark", None)
        return _jsonable(d)

    def line(self, *, opponent: bool | None = None) -> str:
        """``opponent_line`` for the opponent's side, ``battler_line`` for the player's."""
        if opponent is None:
            opponent = self.side == "opponent"
        return opponent_line(self) if opponent else battler_line(self)


@dataclass(frozen=True)
class BattleState:
    """The battle structures as they are in RAM. Whether they describe a battle that is
    running is the caller's decision (see ``read_battlers``)."""

    battler_count: int
    type_flags: int
    is_trainer: bool
    is_double: bool
    battlers: tuple[Battler, ...]

    @property
    def player(self) -> tuple[Battler, ...]:
        return tuple(b for b in self.battlers if b.side == "player")

    @property
    def opponents(self) -> tuple[Battler, ...]:
        return tuple(b for b in self.battlers if b.side == "opponent")

    def to_json(self) -> dict[str, Any]:
        return {"battler_count": self.battler_count, "type_flags": self.type_flags,
                "is_trainer": self.is_trainer, "is_double": self.is_double,
                "battlers": [b.to_json() for b in self.battlers]}


# --------------------------------------------------------------------------
# Decoding
# --------------------------------------------------------------------------


def checksum_of(secure: bytes) -> int:
    """Sum of the 24 u16 words of the decrypted 48-byte block, modulo 65536."""
    return sum(struct.unpack("<24H", secure)) & 0xFFFF


def decrypt_secure(secure: bytes, personality: int, ot_id: int) -> bytes:
    """XOR every u32 of the 48-byte block with ``otId ^ personality``."""
    key = (personality ^ ot_id) & 0xFFFFFFFF
    words = struct.unpack("<12I", secure)
    return struct.pack("<12I", *(w ^ key for w in words))


def substruct_offsets(profile: Profile, personality: int) -> tuple[int, int, int, int]:
    """Byte offsets, inside the secure block, of the Growth, Attacks, EVs and Misc substructs."""
    order = profile.substruct_orders[personality % 24]
    return tuple(slot * SUBSTRUCT_SIZE for slot in order)  # type: ignore[return-value]


def _text(raw: bytes, language: int | None = None) -> str:
    return _decode_text(bytes(raw), japanese=(language == 1))


def _status_names(profile: Profile, status: int) -> tuple[str, ...]:
    names = profile.status_conditions(status)
    if "bad poison" in names and "poison" in names:
        names.remove("poison")
    return tuple(names)


def _sleep_turns(status: int) -> int | None:
    turns = status & 7  # STATUS1_SLEEP
    return turns or None


def _moves(profile: Profile, tables: Tables, ids, pps, pp_bonuses: int) -> tuple[MoveSlot, ...]:
    out = []
    for slot, (move, pp) in enumerate(zip(ids, pps)):
        if move == 0:
            continue
        base = tables.base_pp(move)
        out.append(MoveSlot(move, profile.move_name(move), pp,
                            None if base is None else max_pp(base, pp_bonuses, slot)))
    return tuple(out)


def _held_item(profile: Profile, item: int) -> str | None:
    return profile.item_name(item) if item else None


def decode_mon(raw: bytes, slot: int, profile: Profile, tables: Tables) -> PartyMon:
    """Decode one 100-byte ``struct Pokemon``."""
    if len(raw) != POKEMON_SIZE:
        raise ValueError(f"a Pokemon is {POKEMON_SIZE} bytes, got {len(raw)}")
    personality, ot_id = struct.unpack_from("<II", raw, BOX_PERSONALITY)
    status, level = struct.unpack_from("<IB", raw, MON_STATUS)
    hp, max_hp, atk, dfn, spe, spa, spd = struct.unpack_from("<7H", raw, MON_HP)
    stats = dict(zip(MON_STAT_NAMES, (atk, dfn, spe, spa, spd)))
    checksum = struct.unpack_from("<H", raw, BOX_CHECKSUM)[0]
    plain = dict(slot=slot, personality=personality, ot_id=ot_id, level=level, hp=hp, max_hp=max_hp,
                 status=status, status_names=_status_names(profile, status),
                 sleep_turns=_sleep_turns(status), stats=stats)

    if not any(raw):
        return PartyMon(state=STATE_EMPTY, checksum_valid=True, **plain)

    stored = raw[BOX_SECURE:BOX_SECURE + SECURE_SIZE]
    secure = decrypt_secure(stored, personality, ot_id)
    in_place = False
    if checksum_of(secure) != checksum:
        # The emulator stops at a frame boundary wherever the game's main loop happens to be.
        # SetMonData decrypts the block in RAM, edits it and re-encrypts it, so a read can land
        # while the block is plain. If it is plain and matches the stored checksum, it is the
        # old, consistent data: use it (seen in the emulator, one frame when experience is
        # awarded). Anything else is a real failure; a caller may re-read after one frame.
        if checksum_of(stored) != checksum:
            return PartyMon(state=STATE_BAD_CHECKSUM, checksum_valid=False, **plain)
        secure, in_place = stored, True
    if raw[BOX_FLAGS] & FLAG_IS_BAD_EGG:
        return PartyMon(state=STATE_BAD_EGG, checksum_valid=True, **plain)

    g, a, _e, m = substruct_offsets(profile, personality)
    species, item, experience, pp_bonuses, friendship = struct.unpack_from("<HHIBB", secure, g + G_SPECIES)
    moves = struct.unpack_from("<4H", secure, a + A_MOVES)
    pps = struct.unpack_from("<4B", secure, a + A_PP)
    iv_word = struct.unpack_from("<I", secure, m + M_IV_WORD)[0]
    if species == 0:
        return PartyMon(state=STATE_EMPTY, checksum_valid=True, **plain)
    if species >= SPECIES_COUNT or not 1 <= level <= 100:
        return PartyMon(state=STATE_IMPLAUSIBLE, checksum_valid=True, **plain)

    language = raw[BOX_LANGUAGE]
    ability_slot = (iv_word >> M_ABILITY_NUM_BIT) & 1
    info = tables.species_info(species)
    ability_id = info.abilities[ability_slot] if info else None  # GetAbilityBySpecies: no fall-back
    nature = personality % 25
    return PartyMon(
        state=STATE_OK, checksum_valid=True, read_while_decrypted=in_place, **plain,
        species_id=species, species=profile.species_name(species),
        nickname=_text(raw[BOX_NICKNAME:BOX_NICKNAME + NICKNAME_LENGTH], language),
        ot_name=_text(raw[BOX_OT_NAME:BOX_OT_NAME + OT_NAME_LENGTH], language),
        trainer_id=ot_id & 0xFFFF, secret_id=ot_id >> 16, language=language,
        is_egg=bool((iv_word >> M_IS_EGG_BIT) & 1),
        moves=_moves(profile, tables, moves, pps, pp_bonuses),
        held_item_id=item, held_item=_held_item(profile, item),
        experience=experience, friendship=friendship, pp_bonuses=pp_bonuses,
        ability_slot=ability_slot, ability_id=ability_id,
        ability=None if ability_id is None else profile.ability_name(ability_id),
        nature_id=nature, nature=profile.nature_name(nature),
        types=tuple(dict.fromkeys(profile.type_name(t) for t in info.types)) if info else (),
    )


def _read_party_at(bridge, profile: Profile, party_symbol: str, count: int,
                   tables: Tables | None) -> list[PartyMon]:
    count = max(0, min(count, PARTY_SIZE))
    if count == 0:
        return []
    tables = tables or RomTables(bridge, profile)
    raw = bridge.read_range(profile.symbol(party_symbol), count * POKEMON_SIZE)
    return [decode_mon(raw[i * POKEMON_SIZE:(i + 1) * POKEMON_SIZE], i, profile, tables)
            for i in range(count)]


def read_party(bridge, profile: Profile, *, tables: Tables | None = None) -> list[PartyMon]:
    """The player's party: ``gPlayerPartyCount`` entries of ``gPlayerParty``, in slot order.

    This is the array as it is in RAM. While the battle's party menu is open the game keeps it
    in the menu's order, not the party's (see ``battle_menu_order``); ``read_party_in_order``
    undoes that."""
    return _read_party_at(bridge, profile, "gPlayerParty",
                          bridge.read8(profile.symbol("gPlayerPartyCount")), tables)


# --------------------------------------------------------------------------
# The battle's party menu reorders gPlayerParty (src/party_menu.c)
# --------------------------------------------------------------------------
#
# What the game does (pret pokefirered, read in the source and seen in the emulator):
#
# * ``gBattlePartyCurrentOrder`` (u8[3]) holds one nibble per menu slot: the high nibble of
#   byte s/2 for an even slot s, the low one for an odd slot, giving the party slot shown there
#   (``GetPartyIdFromBattleSlot``). At the start of a battle ``BufferBattlePartyOrder`` puts the
#   Pokémon in battle at menu slot 0 and the others after it in party order. A switch
#   (``TrySwitchInPokemon``) swaps the active one's menu slot with the chosen one's
#   (``SwitchPartyMonSlots``), so slot 0 always shows the Pokémon in battle and the order
#   carries over from one opening of the menu to the next within a battle.
# * ``OpenPartyMenuInBattle`` (and ``EnterPartyFromItemMenuInBattle``, the Pokédude's versions)
#   call ``InitPartyMenu`` (callback2 ``CB2_InitPartyMenu``, then ``CB2_UpdatePartyMenu``) and
#   then ``UpdatePartyToBattleOrder``, which rewrites ``gPlayerParty`` itself into the menu's
#   order. ``Task_ClosePartyMenuAndSetCB2`` calls ``UpdatePartyToFieldOrder`` and sets the exit
#   callback in the same frame. The SUMMARY entry closes the menu (party back in party order)
#   and ``CB2_ShowPokemonSummaryScreen`` puts it in menu order again for the summary screen,
#   which returns through ``CB2_ReturnToPartyMenuFromSummaryScreen`` without changing it.
# * ``gBattlerPartyIndexes`` and ``gSelectedMonPartyId`` always hold party slots, never menu
#   slots. After the battle the party is in its own order: switching never reorders the party.
#
# So while the menu (or a summary opened from it) is up, ``gPlayerParty[s]`` is the Pokémon of
# party slot ``order[s]``. Outside those screens it is in party order.

PARTY_MENU_TYPE = 0x08              # struct PartyMenu gPartyMenu: u8 menuType:4 (bits 0-3) at +0x08
PARTY_MENU_TYPE_IN_BATTLE = 1       # include/constants/party_menu.h
MAIN_CALLBACK2 = 0x04               # struct Main gMain: MainCallback callback2 at +0x04
SUMMARY_SAVED_CALLBACK = 0x32F8     # struct PokemonSummaryScreenData: MainCallback savedCallback
                                    # (after struct Pokemon currentMon at 0x3290 and monList at 0x32F4)
_MENU_ORDER_CB2 = ("CB2_InitPartyMenu", "CB2_UpdatePartyMenu", "CB2_ReturnToPartyMenuFromSummaryScreen")
_SUMMARY_CB2 = ("CB2_SetUpPSS", "CB2_RunPokemonSummaryScreen")


def battle_menu_order(bridge, profile: Profile) -> tuple[int, ...] | None:
    """The party slot shown at each slot of the battle's party menu, while ``gPlayerParty`` is
    in that order (see above); None while it is in party order. Read-only."""
    menu_type = bridge.read8(_sym(profile, "gPartyMenu") + PARTY_MENU_TYPE) & 0x0F
    if menu_type != PARTY_MENU_TYPE_IN_BATTLE:
        return None
    callback2 = bridge.read32(_sym(profile, "gMain") + MAIN_CALLBACK2)
    if callback2 in tuple(_sym(profile, n) | 1 for n in _SUMMARY_CB2):
        summary = bridge.read32(_sym(profile, "sMonSummaryScreen"))
        if summary >> 24 != 0x02:
            return None
        saved = bridge.read32(summary + SUMMARY_SAVED_CALLBACK)
        if saved != _sym(profile, "CB2_ReturnToPartyMenuFromSummaryScreen") | 1:
            return None     # a summary opened by a battle script (a move to forget): party order
    elif callback2 not in tuple(_sym(profile, n) | 1 for n in _MENU_ORDER_CB2):
        return None
    raw = bridge.read_range(_sym(profile, "gBattlePartyCurrentOrder"), PARTY_SIZE // 2)
    order = tuple(raw[s // 2] >> 4 if s % 2 == 0 else raw[s // 2] & 0x0F for s in range(PARTY_SIZE))
    if sorted(order) != list(range(PARTY_SIZE)):
        return None         # not a permutation: never seen; trust the array as it is
    return order


def read_party_in_order(bridge, profile: Profile, *, tables: Tables | None = None
                        ) -> tuple[list[PartyMon], tuple[int, ...] | None]:
    """The party in its own order at every moment, and the battle menu's order when the game has
    ``gPlayerParty`` in it (``battle_menu_order``; None otherwise). Each ``PartyMon.slot`` is the
    party slot, the one the party list, ``gBattlerPartyIndexes`` and the field menu use.

    On the PC's box screen (WP2.30) the game counts the party again only as the screen closes: until then a Pokémon
    just withdrawn lies past the count, so all six places are read there, up to the last one taken."""
    if bridge.read32(_sym(profile, "gMain") + MAIN_CALLBACK2) == _sym(profile, "CB2_PokeStorage") | 1:
        party = _read_party_at(bridge, profile, "gPlayerParty", PARTY_SIZE, tables)
        while party and party[-1].state == STATE_EMPTY:
            party.pop()
        return party, None
    party = read_party(bridge, profile, tables=tables)
    order = battle_menu_order(bridge, profile) if party else None
    if order is None:
        return party, None
    by_slot: dict[int, PartyMon] = {}
    for s, mon in enumerate(party):
        slot = order[s]
        by_slot[slot] = mon if mon.slot == slot else replace(mon, slot=slot)
    if sorted(by_slot) != list(range(len(party))):
        return party, None  # the menu shows a slot past the party's end: never seen
    return [by_slot[i] for i in range(len(party))], order[:len(party)]


B_ACTION_SWITCH = 2                 # include/battle.h


def switch_chosen(bridge, profile: Profile, battlers) -> bool:
    """Whether one of ``battlers`` (player-side ``Battler``s) has POKéMON chosen as its action
    this turn: ``gChosenActionByBattler[battler] == B_ACTION_SWITCH``. The battle sets it when the
    action menu's POKéMON is chosen, before the party menu opens (``HandleTurnActionSelectionState``,
    src/battle_main.c), so the switch costs the turn. A switch the game asks for ("Will RED change
    POKéMON?" after a foe fainted, or the next Pokémon after one of the player's fainted) opens
    the menu with the last turn's action still there (``B_ACTION_USE_MOVE``, 0): no turn is used."""
    raw = bridge.read_range(_sym(profile, "gChosenActionByBattler"), 4)
    return any(raw[b.battler] == B_ACTION_SWITCH for b in battlers if 0 <= b.battler < 4)


def read_enemy_party(bridge, profile: Profile, *, tables: Tables | None = None) -> list[PartyMon]:
    """``gEnemyParty``: a trainer's team or the single wild Pokemon, in slot order.

    ``gEnemyPartyCount`` is only maintained for trades (``CalculateEnemyPartyCount`` is called
    from trade.c alone) and reads 0 in battle, so the team is taken to be the slots up to the
    last one that holds any data. The array keeps the last battle's Pokemon after the battle
    ends (see ``read_battlers``): it is only meaningful during one.
    """
    tables = tables or RomTables(bridge, profile)
    raw = bridge.read_range(profile.symbol("gEnemyParty"), PARTY_SIZE * POKEMON_SIZE)
    mons = [decode_mon(raw[i * POKEMON_SIZE:(i + 1) * POKEMON_SIZE], i, profile, tables)
            for i in range(PARTY_SIZE)]
    while mons and mons[-1].state == STATE_EMPTY:
        mons.pop()
    return mons


def party_experience_total(bridge, profile: Profile, *, tables: Tables | None = None) -> int:
    """Total experience of the player's usable party members (progress signal for the stuck
    detector). Slots that are empty or fail their checksum add nothing."""
    return sum(m.experience for m in read_party(bridge, profile, tables=tables) if m.usable)


# --------------------------------------------------------------------------
# Battle structures
# --------------------------------------------------------------------------


def hp_percent(hp: int, max_hp: int) -> int:
    """HP as a whole percent, rounded to nearest, but never 0 while alive and never 100
    unless full (the game only draws a bar, so this is the honest reading of it)."""
    if max_hp <= 0 or hp <= 0:
        return 0
    if hp >= max_hp:
        return 100
    return max(1, min(99, (hp * 100 + max_hp // 2) // max_hp))


DISABLE_STRUCT_SIZE = 0x1C        # sizeof(struct DisableStruct), include/battle.h
DS_ENCORED_MOVE = 0x06            # u16 encoredMove
DS_ENCORE_TIMER = 0x0E            # u8: encoreTimer (low nibble), encoreTimerStartValue (high nibble)


def decode_battler(raw: bytes, battler: int, position: int, party_slot: int, absent: bool,
                   profile: Profile, tables: Tables, disable: bytes | None = None) -> Battler:
    """Decode one 0x58-byte ``struct BattlePokemon``; ``disable``, its 0x1C-byte ``struct
    DisableStruct`` (``gDisableStructs[battler]``), adds Encore (WP7.36)."""
    if len(raw) != BATTLE_MON_SIZE:
        raise ValueError(f"a BattlePokemon is {BATTLE_MON_SIZE} bytes, got {len(raw)}")
    species, atk, dfn, spe, spa, spd = struct.unpack_from("<6H", raw, BM_SPECIES)
    moves = struct.unpack_from("<4H", raw, BM_MOVES)
    iv_word = struct.unpack_from("<I", raw, BM_IV_WORD)[0]
    stages = struct.unpack_from("<8b", raw, BM_STAT_STAGES)
    ability, type1, type2 = raw[BM_ABILITY], raw[BM_TYPE1], raw[BM_TYPE2]
    pps = struct.unpack_from("<4B", raw, BM_PP)
    hp = struct.unpack_from("<H", raw, BM_HP)[0]
    level, friendship = raw[BM_LEVEL], raw[BM_FRIENDSHIP]
    max_hp, item = struct.unpack_from("<HH", raw, BM_MAX_HP)
    pp_bonuses = raw[BM_PP_BONUSES]
    experience, personality, status1, status2, ot_id = struct.unpack_from("<5I", raw, BM_EXPERIENCE)
    side = "opponent" if position & 1 else "player"
    encored, timer = 0, 0
    if disable is not None and len(disable) >= DISABLE_STRUCT_SIZE:
        encored = struct.unpack_from("<H", disable, DS_ENCORED_MOVE)[0]
        timer = disable[DS_ENCORE_TIMER] & 0x0F
    encored_name = None
    if encored:
        encored_name = profile.move_rom_names.get(encored) or profile.move_name(encored).upper()
    return Battler(
        encored_move_id=encored, encored_move=encored_name, encore_turns=timer if encored else 0,
        battler=battler, position=position, side=side, party_slot=party_slot, absent=absent,
        species_id=species, species=profile.species_name(species),
        nickname=_text(raw[BM_NICKNAME:BM_NICKNAME + 11]),
        level=level, hp=hp, max_hp=max_hp, hp_percent=hp_percent(hp, max_hp),
        status=status1, status_names=_status_names(profile, status1), sleep_turns=_sleep_turns(status1),
        status2=status2,
        stats=dict(zip(MON_STAT_NAMES, (atk, dfn, spe, spa, spd))),
        stat_stages={n: s - DEFAULT_STAT_STAGE for n, s in zip(STAT_STAGE_NAMES, stages)},
        types=tuple(dict.fromkeys(profile.type_name(t) for t in (type1, type2))),
        type_ids=(type1, type2),
        moves=_moves(profile, tables, moves, pps, pp_bonuses),
        ability_id=ability, ability=profile.ability_name(ability),
        ability_slot=(iv_word >> M_ABILITY_NUM_BIT) & 1,
        held_item_id=item, held_item=_held_item(profile, item),
        experience=experience, friendship=friendship, pp_bonuses=pp_bonuses,
        personality=personality, ot_id=ot_id, is_egg=bool((iv_word >> M_IS_EGG_BIT) & 1),
    )


def unidentified_ghost(type_flags: int, b: Battler) -> bool:
    """``b`` is a GHOST the game cannot identify (WP7.68): pret's ``CheckBattleTypeGhost`` (a GHOST battle, the
    opponent's side, the nickname "GHOST") in a battle without the Silph Scope
    (``IS_BATTLE_TYPE_GHOST_WITHOUT_SCOPE``: ``BATTLE_TYPE_GHOST`` set, ``BATTLE_TYPE_GHOST_UNVEILED`` not). The
    game then shows "GHOST" and the level in the health box, the ghost picture, and "Darn! The GHOST can't be
    ID'd!"; with the scope it says "The GHOST was MAROWAK!" and the battler is read as it is."""
    return bool(type_flags & BATTLE_TYPE_GHOST) and not type_flags & BATTLE_TYPE_GHOST_UNVEILED \
        and b.side == "opponent" and b.nickname == GHOST_NAME


def mask_ghost(b: Battler) -> Battler:
    """``b`` as the screen shows it (WP7.68): "GHOST", its level, HP and status, and nothing of its kind (species,
    types, moves, ability, held item). Before, in the GPT-6 Luna game of Dec 9, 2026 (T13039 and 32 more battle
    starts in Pokémon Tower), the facts said "Opponent (wild): Gastly Lv 16" while the screen said GHOST, and the
    model reasoned about Cubone and Marowak from it."""
    return replace(b, ghost=True, species_id=0, species=GHOST_NAME, types=(), type_ids=(0, 0), moves=(),
                   ability_id=0, ability="", held_item_id=0, held_item=None)


BATTLE_TYPE_NO_CAUGHT_MARK = BATTLE_TYPE_TRAINER | 1 << 4 | 1 << 9 | 1 << 16
"""Battles in which ``TryAddPokeballIconToHealthbox`` (src/battle_interface.c) draws no ball: a trainer's, the first
battle (BATTLE_TYPE_FIRST_BATTLE), the old man's and the Pokédude's."""
SB2_DEX_OWNED = 0x28                # struct SaveBlock2: pokedex (+0x18) .owned (+0x10), a bit per National Dex number


def read_caught_marks(bridge, profile: Profile, state: BattleState) -> BattleState:
    """``state`` with ``caught_mark`` set on the wild foes whose species is marked caught in the Pokédex, as the
    game's health box shows it (WP2.30: the model threw balls at, and asked about, species it already had)."""
    if state.type_flags & BATTLE_TYPE_NO_CAUGHT_MARK:
        return state
    owned = bridge.read32(profile.symbol("gSaveBlock2Ptr")) + SB2_DEX_OWNED
    table = profile.symbol("sSpeciesToNationalPokedexNum")

    def marked(b: Battler) -> bool:
        if b.side != "opponent" or b.ghost or not b.species_id:
            return False
        bit = bridge.read16(table + 2 * (b.species_id - 1)) - 1
        return bit >= 0 and bool(bridge.read8(owned + bit // 8) >> bit % 8 & 1)

    return replace(state, battlers=tuple(replace(b, caught_mark=True) if marked(b) else b for b in state.battlers))


def read_battlers(bridge, profile: Profile, *, tables: Tables | None = None) -> BattleState:
    """The Pokemon on the field, from ``gBattleMons`` and its neighbours.

    Decodes whatever the battle structures hold and does not know whether a battle is
    running: ``gBattlersCount`` and ``gBattleMons`` keep the last battle's values after it
    ends (the structures are only rewritten by the next battle's setup), so the caller must
    decide from the game mode that a battle is in progress before showing these.
    Battlers with species 0 (nothing there) are left out.
    """
    tables = tables or RomTables(bridge, profile)
    count = min(bridge.read8(profile.symbol("gBattlersCount")), MAX_BATTLERS)
    type_flags = bridge.read32(profile.symbol("gBattleTypeFlags"))
    if count == 0:
        return BattleState(0, type_flags, bool(type_flags & BATTLE_TYPE_TRAINER),
                           bool(type_flags & BATTLE_TYPE_DOUBLE), ())
    raw = bridge.read_range(profile.symbol("gBattleMons"), count * BATTLE_MON_SIZE)
    indexes = struct.unpack("<4H", bridge.read_range(_sym(profile, "gBattlerPartyIndexes"), 8))
    positions = bridge.read_range(_sym(profile, "gBattlerPositions"), 4)
    absent_flags = bridge.read8(_sym(profile, "gAbsentBattlerFlags"))
    disable = bridge.read_range(_sym(profile, "gDisableStructs"), count * DISABLE_STRUCT_SIZE)
    battlers = []
    for i in range(count):
        chunk = raw[i * BATTLE_MON_SIZE:(i + 1) * BATTLE_MON_SIZE]
        if struct.unpack_from("<H", chunk, BM_SPECIES)[0] == 0:
            continue
        b = decode_battler(chunk, i, positions[i], indexes[i], bool(absent_flags >> i & 1), profile, tables,
                           disable[i * DISABLE_STRUCT_SIZE:(i + 1) * DISABLE_STRUCT_SIZE])
        battlers.append(mask_ghost(b) if unidentified_ghost(type_flags, b) else b)
    return BattleState(count, type_flags, bool(type_flags & BATTLE_TYPE_TRAINER),
                       bool(type_flags & BATTLE_TYPE_DOUBLE), tuple(battlers))


# --------------------------------------------------------------------------
# Text
# --------------------------------------------------------------------------


def _moves_text(moves: tuple[MoveSlot, ...]) -> str:
    return ", ".join(f"{m.name} {m.pp}/{m.max_pp if m.max_pp is not None else '?'}" for m in moves)


def _status_text(names: tuple[str, ...], sleep_turns: int | None, age: str | None = None) -> str:
    """``paralysis``, ``sleep (2 turns left)``; with ``age`` (WP2.18, ``conditions.py``) the age is in the
    parentheses: ``paralysis (since 312 turns ago)``, ``sleep (2 turns left, since 1 turn ago)``."""
    out = []
    for name in names:
        out.append(f"sleep ({sleep_turns} turns left)" if name == "sleep" and sleep_turns else name)
    text = ", ".join(out)
    if age:
        text = text[:-1] + f", {age})" if text.endswith(")") else f"{text} ({age})"
    return text


def _display_name(species: str, nickname: str | None) -> str:
    if nickname and nickname.casefold() != species.casefold():
        return f"{nickname} ({species})"
    return species


EGG_WORDS = "an Egg"


def shown_member(mon: Any) -> str:
    """A party member as a result names it: ``_display_name``, and "an Egg" for an egg, whose species the game does
    not show and whose nickname field holds "タマゴ" (WP2.30: "タマゴ (Togepi) joined the party.", Terra T19579)."""
    return EGG_WORDS if getattr(mon, "is_egg", False) else _display_name(mon.species, mon.nickname)


def party_line(mon: PartyMon, *, include_item: bool = False, status_age: str | None = None) -> str:
    """One party line, e.g. ``Charmander Lv 7, HP 9/24, Scratch 35/35, Growl 40/40``. ``status_age``
    (WP2.18): how long the status has been seen, put after it (``_status_text``)."""
    if mon.state == STATE_EMPTY:
        return f"Slot {mon.slot + 1}: empty"
    if mon.state != STATE_OK:
        why = {STATE_BAD_CHECKSUM: "checksum failed", STATE_BAD_EGG: "bad egg",
               STATE_IMPLAUSIBLE: "impossible data"}[mon.state]
        return f"Slot {mon.slot + 1}: unreadable ({why})"
    if mon.is_egg:
        return "Egg"
    parts = [f"{_display_name(mon.species, mon.nickname)} Lv {mon.level}",
             f"HP {mon.hp}/{mon.max_hp}"]
    if mon.status_names:
        parts.append(_status_text(mon.status_names, mon.sleep_turns, status_age))
    if mon.moves:
        parts.append(_moves_text(mon.moves))
    if include_item and mon.held_item:
        parts.append(f"holding {mon.held_item}")
    return ", ".join(parts)


STATUS2_CONFUSION = 0x7          # STATUS2_CONFUSION (1 << 0 | 1 << 1 | 1 << 2), include/constants/battle.h:
"""The bits of ``BattlePokemon.status2`` that count the confusion's turns left: not 0 while the battler is
confused (WP8.20). On Dec 3, 2026 the 12B's Wartortle was confused by a Zubat's Supersonic (T3445 to
3449) and the facts said only "paralysis"; the battle text "became confused!" had gone by once."""


def is_confused(b: Battler) -> bool:
    """The battler is confused (``status2 & STATUS2_CONFUSION``). Like every battle field, true only while
    a battle runs: ``gBattleMons`` keeps the last battle's values after it."""
    return bool(b.status2 & STATUS2_CONFUSION)


def opponent_line(b: Battler) -> str:
    """The opponent's line, with HP as a percent as the game's bar shows it:
    ``Opponent: Rattata Lv 3, HP 60%``; ``, confused`` after the status when it is (WP8.20)."""
    parts = [f"{b.species} Lv {b.level}", f"HP {b.hp_percent}%"]
    if b.status_names:
        parts.append(_status_text(b.status_names, b.sleep_turns))
    if is_confused(b):
        parts.append("confused")
    if b.ghost:
        parts.append(GHOST_LINE)
    elif b.caught_mark:
        parts.append(CAUGHT_LINE if not b.status_names else "already caught")     # a status hides the ball
    return "Opponent: " + ", ".join(parts)


CAUGHT_LINE = "already caught (the ball by its name)"
"""Ends a wild opponent's line when the game draws its ball icon there (WP2.30): a species caught before."""

GHOST_LINE = "the game cannot identify it"
"""Ends the opponent line of an unidentified GHOST (WP7.68): ``Opponent (wild): GHOST Lv 16, HP 100%, the game
cannot identify it`` (the game's own "Darn! The GHOST can't be ID'd!", said once at the battle's start)."""


def battler_line(b: Battler, status_age: str | None = None) -> str:
    """A player-side battler with live exact HP, moves and any stat stages that are not 0:
    ``Charmander Lv 7, HP 9/24, Scratch 34/35, Growl 40/40, Attack -1``; under Encore (WP7.36) it
    ends ``, Encore: FIGHT uses BUBBLE (3 turns left)`` (``encore_text``). Confusion (WP8.20) comes after
    the moves, with the stat stages, as something only the battle has (the party line has no such field),
    so the facts can still give the active Pokémon as "(party member 1, below), confused". ``status_age``:
    as for ``party_line`` (WP2.18), the same text as the party member's so the two lines still agree."""
    parts = [f"{_display_name(b.species, b.nickname)} Lv {b.level}", f"HP {b.hp}/{b.max_hp}"]
    if b.status_names:
        parts.append(_status_text(b.status_names, b.sleep_turns, status_age))
    if b.moves:
        parts.append(_moves_text(b.moves))
    if is_confused(b):
        parts.append("confused")
    for name, stage in b.stat_stages.items():
        if name != "hp" and stage:
            parts.append(f"{name.replace('_', ' ').title()} {stage:+d}")
    if b.encored_move:
        parts.append(encore_text(b))
    return ", ".join(parts)


def encore_text(b: Battler) -> str:
    """``Encore: FIGHT uses BUBBLE (3 turns left)`` for a battler under Encore (WP7.36)."""
    left = f" ({b.encore_turns} turn{'s' if b.encore_turns != 1 else ''} left)" if b.encore_turns else ""
    return f"Encore: FIGHT uses {b.encored_move}{left}"
