"""Read the player's persistent game data out of RAM: place, facing, belongings, story flags.

Read-only: nothing here steps the emulator or writes memory. Every read goes through the
save-block pointers (``gSaveBlock1Ptr``, ``gSaveBlock2Ptr``) at the moment of the read,
because FireRed moves the save blocks during play; no save-block address is ever kept.

``Reader(bridge, profile)`` gives one accessor per value and ``snapshot()``, which takes a
few bulk reads and decodes everything into a frozen ``Snapshot``. The decoders are plain
functions over bytes, so a snapshot from a RAM dump decodes exactly like one from the
emulator.

Struct layouts are FireRed's (pret ``pokefirered`` at commit e93eb12a, ``include/global.h``
unless named otherwise). Each offset below was laid out by hand from the struct, and the
ones marked "ROM" were also read back out of the compiled code in the US v1.0 ROM (the
literal or immediate the game itself uses):

========================================  =======  ===================================
field                                     offset   checked in the ROM by
========================================  =======  ===================================
SaveBlock1.money                          0x0290   GetCoins adds 0x294 (coins = money+4)
SaveBlock1.pcItems                        0x0298   follows money/coins/registeredItem
SaveBlock1.bagPocket_* (5 pockets)        0x0310.. SetBagPocketsPointers
SaveBlock1.seen1                          0x05F8   DexScreen_GetSetPokedexFlag
SaveBlock1.flags                          0x0EE0   GetFlagAddr
SaveBlock1.vars                           0x1000   GetVarPointer
SaveBlock1.seen2                          0x3A18   DexScreen_GetSetPokedexFlag
SaveBlock2.pokedex.owned / .seen          0x28/5C  DexScreen_GetSetPokedexFlag
SaveBlock2.encryptionKey                  0x0F20   GetMoney, GetBagItemQuantity
ObjectEvent.facingDirection (low nibble)  0x18     GetPlayerFacingDirection
========================================  =======  ===================================

How flag and var ids map to storage (``src/event_data.c``, GetFlagAddr / GetVarPointer):

- flag 0 is no flag (always false); flags 1..0x8FF are bits in ``SaveBlock1.flags``
  (bit ``id & 7`` of byte ``id >> 3``); this includes the temporary flags 0x00-0x1F,
  which the game clears on every map load.
- flags 0x4000..0x407F ("special flags") are in EWRAM ``sSpecialFlags``, not the save.
- vars 0x4000..0x40FF are u16s in ``SaveBlock1.vars`` at index ``id - 0x4000``; vars
  0x8000.. are the script's special vars, found through the ROM table ``gSpecialVars``.
- While the Quest Log replays (only after continuing a saved game), GetFlagAddr and
  GetVarPointer substitute replayed values; this reader reads the save block as is.
"""
from __future__ import annotations

import hashlib
import json
import struct
from dataclasses import asdict, dataclass
from typing import Any, Protocol

from harness.gen3.text import decode as decode_text

# --------------------------------------------------------------------------------------
# Layout constants (FireRed US v1.0). Struct and field are named beside each.
# --------------------------------------------------------------------------------------

# struct SaveBlock1 (include/global.h), size 0x3D68
SB1_POS = 0x0000  # struct Coords16 pos: s16 x, s16 y
SB1_LOCATION = 0x0004  # struct WarpData location: s8 mapGroup, s8 mapNum, s8 warpId, s16 x, s16 y
SB1_PLAYER_PARTY_COUNT = 0x0034  # u8; only a copy written when saving. The live count is gPlayerPartyCount
SB1_MONEY = 0x0290  # u32 money, XOR SaveBlock2.encryptionKey
SB1_COINS = 0x0294  # u16 coins, XOR low half of the key
SB1_REGISTERED_ITEM = 0x0296  # u16 registeredItem (SELECT)
SB1_PC_ITEMS = 0x0298  # struct ItemSlot pcItems[30]; quantities NOT encrypted (GetPcItemQuantity)
SB1_BAG_ITEMS = 0x0310  # struct ItemSlot bagPocket_Items[42]
SB1_BAG_KEY_ITEMS = 0x03B8  # struct ItemSlot bagPocket_KeyItems[30]
SB1_BAG_POKE_BALLS = 0x0430  # struct ItemSlot bagPocket_PokeBalls[13]
SB1_BAG_TM_CASE = 0x0464  # struct ItemSlot bagPocket_TMHM[58]
SB1_BAG_BERRY_POUCH = 0x054C  # struct ItemSlot bagPocket_Berries[43]
SB1_SEEN1 = 0x05F8  # u8 seen1[DEX_FLAGS_NO = 52], anti-cheat copy of the seen flags
SB1_FLAGS = 0x0EE0  # u8 flags[NUM_FLAG_BYTES = 0x120]
SB1_VARS = 0x1000  # u16 vars[VARS_COUNT = 0x100]
SB1_GAME_STATS = 0x1200  # u32 gameStats[NUM_GAME_STATS = 64], each XOR SaveBlock2.encryptionKey (GetGameStat)
GAME_STAT_POKEMON_CAPTURES = 11  # include/constants/game_stat.h; incremented by BattleScript_SuccessBallThrow
SB1_SEEN2 = 0x3A18  # u8 seen2[52], second anti-cheat copy
SB1_RIVAL_NAME = 0x3A4C  # u8 rivalName[PLAYER_NAME_LENGTH + 1 = 8]

ITEM_SLOT_SIZE = 4  # struct ItemSlot: u16 itemId, u16 quantity
PC_ITEMS_COUNT = 30  # include/constants/global.h
# (pocket name as the bag shows it, SaveBlock1 offset, capacity); order is enum POCKET_*
# in include/constants/items.h. The bag screen shows the first three; the TM Case and
# Berry Pouch are key items with their own screens.
POCKETS = (
    ("Items", SB1_BAG_ITEMS, 42),  # BAG_ITEMS_COUNT
    ("Key Items", SB1_BAG_KEY_ITEMS, 30),  # BAG_KEYITEMS_COUNT
    ("Poké Balls", SB1_BAG_POKE_BALLS, 13),  # BAG_POKEBALLS_COUNT
    ("TM Case", SB1_BAG_TM_CASE, 58),  # BAG_TMHM_COUNT
    ("Berry Pouch", SB1_BAG_BERRY_POUCH, 43),  # BAG_BERRIES_COUNT
)

DEX_FLAGS_NO = 52  # ROUND_BITS_TO_BYTES(NUM_SPECIES = 412)
NUM_FLAG_BYTES = 0x120  # ROUND_BITS_TO_BYTES(FLAGS_COUNT = 0x900)
VARS_COUNT = 0x100  # VARS_END - VARS_START + 1

# struct SaveBlock2 (include/global.h), size 0xF24
SB2_PLAYER_NAME = 0x00  # u8 playerName[8]
SB2_PLAYER_GENDER = 0x08  # u8 playerGender: MALE 0, FEMALE 1
SB2_TRAINER_ID = 0x0A  # u8 playerTrainerId[4]: public id = bytes 0-1, secret id = bytes 2-3
SB2_PLAY_TIME_HOURS = 0x0E  # u16 playTimeHours
SB2_PLAY_TIME_MINUTES = 0x10  # u8 playTimeMinutes; +0x11 seconds, +0x12 vblanks (frames)
SB2_OPTIONS_BUTTON_MODE = 0x13  # u8 optionsButtonMode
SB2_OPTIONS = 0x14  # u16: textSpeed:3, windowFrameType:5, sound:1, battleStyle:1, battleSceneOff:1
SB2_POKEDEX = 0x18  # struct Pokedex (0x78 bytes): +3 nationalMagic, +0x10 owned[52], +0x44 seen[52]
SB2_DEX_NATIONAL_MAGIC = SB2_POKEDEX + 0x03  # 0xB9 once the National Dex is enabled
SB2_DEX_OWNED = SB2_POKEDEX + 0x10
SB2_DEX_SEEN = SB2_POKEDEX + 0x44
SB2_ENCRYPTION_KEY = 0xF20  # u32 encryptionKey

# struct ObjectEvent (include/global.fieldmap.h), 0x24 bytes; gObjectEvents[16]
OBJECT_EVENT_SIZE = 0x24
OBJECT_EVENT_FACING = 0x18  # u8 facingDirection:4 (low nibble), movementDirection:4
# struct PlayerAvatar (include/global.fieldmap.h)
PLAYER_AVATAR_OBJECT_EVENT_ID = 0x05  # u8 objectEventId: the player's index in gObjectEvents

# Ids (include/constants/flags.h, vars.h, global.h)
SPECIAL_FLAGS_START = 0x4000
SPECIAL_FLAGS_END = 0x407F
VARS_START = 0x4000
SPECIAL_VARS_START = 0x8000
SPECIAL_VARS_COUNT = 0x15  # VAR_0x8000 .. VAR_0x8014
TEMP_FLAGS_END = 0x1F  # FLAG_TEMP_1F; flags 0x00-0x1F are cleared on every map load
NATIONAL_DEX_COUNT = 386  # NATIONAL_DEX_DEOXYS
KANTO_DEX_COUNT = 151  # NATIONAL_DEX_MEW
NATIONAL_DEX_MAGIC = 0xB9  # EnableNationalPokedex (src/event_data.c)
NATIONAL_DEX_VAR_MAGIC = 0x6258
ITEM_OAKS_PARCEL = 349  # include/constants/items.h

# DIR_SOUTH 1, DIR_NORTH 2, DIR_WEST 3, DIR_EAST 4 (include/constants/global.h)
FACING = {1: "down", 2: "up", 3: "left", 4: "right"}
TEXT_SPEEDS = ("slow", "mid", "fast")  # OPTIONS_TEXT_SPEED_*
SOUNDS = ("mono", "stereo")  # OPTIONS_SOUND_*
BATTLE_STYLES = ("shift", "set")  # OPTIONS_BATTLE_STYLE_*
BUTTON_MODES = ("help", "lr", "l=a")  # OPTIONS_BUTTON_MODE_* (shown as HELP, LR, L=A)
GENDERS = ("boy", "girl")  # MALE 0, FEMALE 1
# gBattleOutcome values, B_OUTCOME_* (include/constants/battle.h); 0 = none yet
BATTLE_OUTCOMES = {0: "none", 1: "won", 2: "lost", 3: "drew", 4: "ran", 5: "teleported",
                   6: "mon fled", 7: "caught", 8: "no safari balls", 9: "forfeited",
                   10: "mon teleported"}
B_OUTCOME_PLAYER_TELEPORTED = 5
# WP2.23: despite its name, FireRed sets outcome 5 for every wild battle a move ended by taking a
# battler out (data/battle_scripts_1.s): BattleScript_EffectTeleport, whoever used Teleport ("{attacker}
# fled from battle!"), and BattleScript_SuccessForceOut, a Roar or Whirlwind of either side.
# B_OUTCOME_MON_TELEPORTED (10) is never set. Who left is told by gBattlerAttacker and gBattlerTarget,
# which the battle keeps until the next battle starts (verified in the emulator, also after walking;
# gCurrentMove is cleared the frame after the outcome is set): Teleport's target is its user
# (MOVE_TARGET_USER), a force-out's target is the other side. Battlers 0 and 2 are the player's side
# (GetBattlerSide: battler & 1). Names by (side of the move's user, side of its target):
OUTCOME_5 = {
    (0, 0): "teleported",          # the player's Pokémon used Teleport
    (1, 1): "mon teleported",      # the wild Pokémon used Teleport (named as outcome 10)
    (1, 0): "blown away",          # the wild Pokémon's Roar or Whirlwind blew the player's Pokémon out
    (0, 1): "mon blown away",      # the player's Roar or Whirlwind blew the wild Pokémon away
}

BADGE_FLAGS = tuple(f"FLAG_BADGE0{i}_GET" for i in range(1, 9))

# Vars left out of the progress hash because they change without the story moving:
# temp vars and object graphics vars (reset on map load) and the step counters
# (include/constants/vars.h).
_NOISY_VARS = frozenset(range(0x4000, 0x4020)) | {
    0x4020,  # VAR_REPEL_STEP_COUNT
    0x4021,  # VAR_HAPPINESS_STEP_COUNTER
    0x4022,  # VAR_POISON_STEP_COUNTER
    0x4023,  # VAR_RENEWABLE_ITEM_STEP_COUNTER
    0x4025,  # VAR_MASSAGE_COOLDOWN_STEP_COUNTER
    0x4026,  # VAR_DEOXYS_INTERACTION_STEP_COUNTER
    0x4028,  # VAR_WONDER_NEWS_STEP_COUNTER
    0x4030,  # VAR_ICE_STEP_COUNT
    0x4035,  # VAR_RESORT_GOREGEOUS_STEP_COUNTER
    0x4039,  # VAR_FANCLUB_LOSE_FAN_TIMER
}


def _spans(var_ids) -> tuple[tuple[int, int], ...]:
    """Byte spans of SaveBlock1.vars covering ``var_ids``, adjacent ids merged."""
    spans: list[list[int]] = []
    for v in sorted(var_ids):
        start = (v - VARS_START) * 2
        if spans and spans[-1][1] == start:
            spans[-1][1] = start + 2
        else:
            spans.append([start, start + 2])
    return tuple((a, b) for a, b in spans)


# Byte spans of SaveBlock1.vars zeroed before hashing.
_NOISY_VAR_SPANS = _spans(_NOISY_VARS)


class Memory(Protocol):
    """The bridge calls the reader uses (a subset of harness.core.interfaces.Bridge)."""

    def read8(self, address: int) -> int: ...
    def read16(self, address: int) -> int: ...
    def read32(self, address: int) -> int: ...
    def read_range(self, address: int, length: int) -> bytes: ...


# --------------------------------------------------------------------------------------
# Values
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ItemStack:
    item_id: int
    name: str
    quantity: int


@dataclass(frozen=True)
class PlayTime:
    hours: int
    minutes: int
    seconds: int
    frames: int

    def __str__(self) -> str:
        return f"{self.hours}:{self.minutes:02d}:{self.seconds:02d}"


@dataclass(frozen=True)
class Options:
    text_speed: str  # slow / mid / fast
    battle_scene: bool  # True = animations ON (the save stores "off")
    battle_style: str  # shift / set
    sound: str  # mono / stereo
    button_mode: str  # help / lr / l=a
    frame: int  # 1..10, as the option menu shows TYPE1..TYPE10


@dataclass(frozen=True)
class Story:
    """Story progress used for milestones. All persistent save data except where noted."""

    starter_chosen: bool  # FLAG_SYS_POKEMON_GET, set when the player says YES to a starter
    rival_battle_done: bool  # FLAG_BEAT_RIVAL_IN_OAKS_LAB: set after the first rival battle,
    #                          won OR lost, once the rival has left the lab
    parcel_obtained: bool  # VAR_MAP_SCENE_VIRIDIAN_CITY_MART >= 1
    parcel_in_bag: bool  # item 349 in the Key Items pocket
    parcel_delivered: bool  # obtained and no longer in the bag (Oak's removeitem)
    has_pokedex: bool  # FLAG_SYS_POKEDEX_GET
    lab_scene: int  # VAR_MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB
    mart_scene: int  # VAR_MAP_SCENE_VIRIDIAN_CITY_MART


@dataclass(frozen=True)
class Progress:
    """Cheap values whose change means something happened (see progress_signature)."""

    money: int
    bag_hash: str
    flags_set: int
    vars_hash: str

    def tokens(self) -> frozenset[str]:
        return frozenset({f"money:{self.money}", f"bag:{self.bag_hash}",
                          f"flags:{self.flags_set}", f"vars:{self.vars_hash}"})


@dataclass(frozen=True)
class Snapshot:
    map_group: int
    map_num: int
    x: int
    y: int
    facing: str
    player_name: str
    rival_name: str
    gender: str
    trainer_id: int
    secret_id: int
    play_time: PlayTime
    options: Options
    money: int
    coins: int
    badges: tuple[bool, ...]
    badge_count: int
    bag: dict[str, tuple[ItemStack, ...]]
    pc_items: tuple[ItemStack, ...]
    party_count: int
    dex_seen: int
    dex_owned: int
    last_battle_outcome: str  # gBattleOutcome; not save data, see Reader.last_battle_outcome
    story: Story
    progress: Progress

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)


# --------------------------------------------------------------------------------------
# Decoders: plain functions over bytes
# --------------------------------------------------------------------------------------


def decode_name(data: bytes) -> str:
    return decode_text(bytes(data))


def decode_facing(byte: int) -> str:
    return FACING.get(byte & 0x0F, f"unknown {byte & 0x0F}")


def decode_options(button_mode: int, word: int) -> Options:
    def pick(names, i):
        return names[i] if i < len(names) else f"unknown {i}"
    return Options(text_speed=pick(TEXT_SPEEDS, word & 7),
                   battle_scene=not (word >> 10 & 1),
                   battle_style=pick(BATTLE_STYLES, word >> 9 & 1),
                   sound=pick(SOUNDS, word >> 8 & 1),
                   button_mode=pick(BUTTON_MODES, button_mode),
                   frame=(word >> 3 & 0x1F) + 1)


def decode_items(data: bytes, key: int, item_name) -> tuple[ItemStack, ...]:
    """Non-empty slots of an ItemSlot array; ``key`` is XORed into each u16 quantity."""
    out = []
    for item_id, quantity in struct.iter_unpack("<HH", data):
        if item_id:
            out.append(ItemStack(item_id, item_name(item_id), quantity ^ key))
    return tuple(out)


def flag_in(flags: bytes, flag_id: int) -> bool:
    return bool(flags[flag_id >> 3] >> (flag_id & 7) & 1)


def dex_counts(sb2_dex_owned: bytes, sb2_dex_seen: bytes, seen1: bytes, seen2: bytes,
               national: bool) -> tuple[int, int]:
    """(seen, owned) as the game counts them (DexScreen_GetSetPokedexFlag): a seen bit only
    counts if both anti-cheat copies agree, an owned bit only if all four agree. Kanto
    numbers 1-151 until the National Dex is enabled, then 1-386 (GetCaughtMonsCount)."""
    seen = int.from_bytes(sb2_dex_seen, "little")
    owned = int.from_bytes(sb2_dex_owned, "little")
    s1 = int.from_bytes(seen1, "little")
    s2 = int.from_bytes(seen2, "little")
    mask = (1 << (NATIONAL_DEX_COUNT if national else KANTO_DEX_COUNT)) - 1
    # bit n is national dex number n+1. Seen counts where seen == seen1 == seen2 == 1;
    # owned counts where owned == seen == seen1 == seen2 == 1.
    seen_ok = seen & s1 & s2 & mask
    owned_ok = owned & seen_ok
    return seen_ok.bit_count(), owned_ok.bit_count()


def _digest(data: bytes) -> str:
    return hashlib.blake2b(data, digest_size=8).hexdigest()


# --------------------------------------------------------------------------------------
# The reader
# --------------------------------------------------------------------------------------


class Reader:
    """Read-only view of the save data. Never steps the emulator, never caches an address."""

    def __init__(self, bridge: Memory, profile):
        self.bridge = bridge
        self.profile = profile
        self._sb1_ptr = profile.symbol("gSaveBlock1Ptr")
        self._sb2_ptr = profile.symbol("gSaveBlock2Ptr")
        self._objects = profile.symbol("gObjectEvents")
        self._avatar = profile.symbol("gPlayerAvatar")
        self._party_count = profile.symbol("gPlayerPartyCount")
        self._battle_outcome = profile.symbol("gBattleOutcome")
        self._battler_attacker = profile.symbol("gBattlerAttacker")
        self._battler_target = profile.symbol("gBattlerTarget")
        self._special_flags = profile.symbol("sSpecialFlags")  # u8[16], flags 0x4000..0x407F
        self._special_vars = profile.symbol("gSpecialVars")  # u16 *const[], vars 0x8000..
        self._badge_ids = tuple(profile.flag_id(name) for name in BADGE_FLAGS)
        self._flag_pokemon = profile.flag_id("FLAG_SYS_POKEMON_GET")
        self._flag_pokedex = profile.flag_id("FLAG_SYS_POKEDEX_GET")
        self._flag_rival = profile.flag_id("FLAG_BEAT_RIVAL_IN_OAKS_LAB")
        self._flag_national = profile.flag_id("FLAG_SYS_NATIONAL_DEX")
        self._var_lab = profile.var_id("VAR_MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB")
        self._var_mart = profile.var_id("VAR_MAP_SCENE_VIRIDIAN_CITY_MART")
        self._var_national = profile.var_id("VAR_NATIONAL_DEX")

    # -- save blocks ---------------------------------------------------------------

    def sb1(self) -> int:
        """Current address of SaveBlock1. Valid only until the game moves it."""
        return self.bridge.read32(self._sb1_ptr)

    def sb2(self) -> int:
        return self.bridge.read32(self._sb2_ptr)

    def _sb1(self, offset: int, length: int) -> bytes:
        return self.bridge.read_range(self.sb1() + offset, length)

    def _sb2(self, offset: int, length: int) -> bytes:
        return self.bridge.read_range(self.sb2() + offset, length)

    def encryption_key(self) -> int:
        return self.bridge.read32(self.sb2() + SB2_ENCRYPTION_KEY)

    # -- place ---------------------------------------------------------------------

    def map_id(self) -> tuple[int, int]:
        """(group, number) of the current map, from SaveBlock1.location."""
        group, num = struct.unpack("<bb", self._sb1(SB1_LOCATION, 2))
        return group, num

    def position(self) -> tuple[int, int]:
        """(x, y) tile. Jumps to the destination tile as soon as a step starts."""
        x, y = struct.unpack("<hh", self._sb1(SB1_POS, 4))
        return x, y

    def location(self) -> tuple[int, int, int, int]:
        """(group, number, x, y) in one read."""
        x, y, group, num = struct.unpack("<hhbb", self._sb1(SB1_POS, 6))
        return group, num, x, y

    def facing(self) -> str:
        """up / down / left / right, from the player's object event (as GetPlayerFacingDirection)."""
        index = self.bridge.read8(self._avatar + PLAYER_AVATAR_OBJECT_EVENT_ID)
        return decode_facing(self.bridge.read8(self._objects + index * OBJECT_EVENT_SIZE + OBJECT_EVENT_FACING))

    # -- flags and vars -------------------------------------------------------------

    def flag(self, flag: str | int) -> bool:
        """A flag by name (``FLAG_...``) or id, as FlagGet reads it."""
        fid = self.profile.flag_id(flag) if isinstance(flag, str) else flag
        if fid == 0:
            return False
        if fid < SPECIAL_FLAGS_START:
            if fid >= NUM_FLAG_BYTES * 8:
                raise ValueError(f"flag {fid:#x} is past the save block's flag array")
            return flag_in(self._sb1(SB1_FLAGS + (fid >> 3), 1), fid & 7)
        if fid <= SPECIAL_FLAGS_END:
            return bool(self.bridge.read8(self._special_flags + ((fid - SPECIAL_FLAGS_START) >> 3)) >> (fid & 7) & 1)
        raise ValueError(f"flag {fid:#x} is not a flag id")

    def var(self, var: str | int) -> int:
        """A var by name (``VAR_...``) or id, as VarGet reads it."""
        vid = self.profile.var_id(var) if isinstance(var, str) else var
        if VARS_START <= vid < VARS_START + VARS_COUNT:
            return struct.unpack("<H", self._sb1(SB1_VARS + (vid - VARS_START) * 2, 2))[0]
        if SPECIAL_VARS_START <= vid < SPECIAL_VARS_START + SPECIAL_VARS_COUNT:
            return self.bridge.read16(self.bridge.read32(self._special_vars + (vid - SPECIAL_VARS_START) * 4))
        raise ValueError(f"var {vid:#x} is not a var id")

    def flags_bytes(self) -> bytes:
        return self._sb1(SB1_FLAGS, NUM_FLAG_BYTES)

    def vars_bytes(self) -> bytes:
        return self._sb1(SB1_VARS, VARS_COUNT * 2)

    # -- belongings ----------------------------------------------------------------

    def badges(self) -> tuple[bool, ...]:
        flags = self.flags_bytes()
        return tuple(flag_in(flags, f) for f in self._badge_ids)

    def badge_count(self) -> int:
        return sum(self.badges())

    def money(self) -> int:
        return self.bridge.read32(self.sb1() + SB1_MONEY) ^ self.encryption_key()

    def coins(self) -> int:
        return self.bridge.read16(self.sb1() + SB1_COINS) ^ (self.encryption_key() & 0xFFFF)

    def bag(self) -> dict[str, tuple[ItemStack, ...]]:
        """Pocket name -> non-empty slots in order, quantities decoded."""
        key = self.encryption_key() & 0xFFFF
        first = SB1_BAG_ITEMS
        data = self._sb1(first, SB1_SEEN1 - first)
        return {name: decode_items(data[off - first:off - first + cap * ITEM_SLOT_SIZE], key,
                                   self.profile.item_name)
                for name, off, cap in POCKETS}

    def pc_items(self) -> tuple[ItemStack, ...]:
        return decode_items(self._sb1(SB1_PC_ITEMS, PC_ITEMS_COUNT * ITEM_SLOT_SIZE), 0, self.profile.item_name)

    def item_count(self, item_id: int) -> int:
        """Total quantity of an item across the bag."""
        return sum(s.quantity for pocket in self.bag().values() for s in pocket if s.item_id == item_id)

    def party_count(self) -> int:
        """gPlayerPartyCount, the live count (SaveBlock1's copy is only updated on save)."""
        return self.bridge.read8(self._party_count)

    def last_battle_outcome(self) -> str:
        """How the most recent battle ended (gBattleOutcome): ``won``, ``lost``, ``ran``...

        Not save data: an EWRAM battle global that the game zeroes when a battle starts
        and sets when it ends, so it describes the last battle until the next one begins.
        It is the only RAM value that tells a won first rival battle from a lost one;
        the story flags are set either way (see Story.rival_battle_done).

        Outcome 5 is named by whose move ended the battle (``OUTCOME_5``): ``teleported`` (the
        player's Teleport), ``mon teleported`` (the foe's), ``blown away`` (the foe's Roar or
        Whirlwind) or ``mon blown away`` (the player's)."""
        return self._outcome(self.bridge.read8(self._battle_outcome))

    def game_stat(self, stat_id: int) -> int:
        """``GetGameStat(stat_id)``: SaveBlock1.gameStats[stat_id] XOR the save key."""
        return self.bridge.read32(self.sb1() + SB1_GAME_STATS + 4 * stat_id) ^ self.encryption_key()

    def pokemon_captures(self) -> int:
        """``GAME_STAT_POKEMON_CAPTURES``: Pokémon the player has caught, ever.

        ``BattleScript_SuccessBallThrow`` increments it as its first command after the ball holds
        ("Gotcha!" is printed after), so it rises the moment a catch is certain, before the Pokédex
        page and the nickname question; ``gBattleOutcome`` becomes caught only after the nickname is
        answered. Not incremented for a Safari Ball, nor in the old man's or the Pokédude's
        demonstration (``BattleScript_OldMan_Pokedude_CaughtMessage``), nor for a failed ball."""
        return self.game_stat(GAME_STAT_POKEMON_CAPTURES)

    def _outcome(self, value: int) -> str:
        if value & 0x7F != B_OUTCOME_PLAYER_TELEPORTED:
            return _outcome(value)
        user = self.bridge.read8(self._battler_attacker)
        target = self.bridge.read8(self._battler_target)
        return OUTCOME_5.get((user & 1, target & 1), "teleported")

    # -- player ----------------------------------------------------------------------

    def player_name(self) -> str:
        return decode_name(self._sb2(SB2_PLAYER_NAME, 8))

    def rival_name(self) -> str:
        return decode_name(self._sb1(SB1_RIVAL_NAME, 8))

    def gender(self) -> str:
        g = self._sb2(SB2_PLAYER_GENDER, 1)[0]
        return GENDERS[g] if g < 2 else f"unknown {g}"

    def trainer_id(self) -> int:
        """The public id the trainer card shows as IDNo."""
        return struct.unpack("<H", self._sb2(SB2_TRAINER_ID, 2))[0]

    def secret_id(self) -> int:
        return struct.unpack("<H", self._sb2(SB2_TRAINER_ID + 2, 2))[0]

    def play_time(self) -> PlayTime:
        return PlayTime(*struct.unpack("<HBBB", self._sb2(SB2_PLAY_TIME_HOURS, 5)))

    def options(self) -> Options:
        mode, word = struct.unpack("<BH", self._sb2(SB2_OPTIONS_BUTTON_MODE, 3))
        return decode_options(mode, word)

    # -- Pokédex -----------------------------------------------------------------------

    def national_dex(self) -> bool:
        """IsNationalPokedexEnabled: magic byte, var and flag all set."""
        return (self._sb2(SB2_DEX_NATIONAL_MAGIC, 1)[0] == NATIONAL_DEX_MAGIC
                and self.var(self._var_national) == NATIONAL_DEX_VAR_MAGIC
                and self.flag(self._flag_national))

    def dex_counts(self) -> tuple[int, int]:
        """(seen, owned), as the Pokédex and trainer card count them."""
        dex = self._sb2(SB2_DEX_OWNED, 2 * DEX_FLAGS_NO)
        return dex_counts(dex[:DEX_FLAGS_NO], dex[DEX_FLAGS_NO:], self._sb1(SB1_SEEN1, DEX_FLAGS_NO),
                          self._sb1(SB1_SEEN2, DEX_FLAGS_NO), self.national_dex())

    def has_pokedex(self) -> bool:
        return self.flag(self._flag_pokedex)

    def has_pokemon(self) -> bool:
        return self.flag(self._flag_pokemon)

    # -- story ----------------------------------------------------------------------

    def story(self) -> Story:
        return self._story(self.flags_bytes(), self.vars_bytes(), self.bag())

    def _story(self, flags: bytes, var_data: bytes, bag) -> Story:
        def var(vid):
            i = (vid - VARS_START) * 2
            return var_data[i] | var_data[i + 1] << 8
        mart = var(self._var_mart)
        in_bag = any(s.item_id == ITEM_OAKS_PARCEL for s in bag["Key Items"])
        return Story(starter_chosen=flag_in(flags, self._flag_pokemon),
                     rival_battle_done=flag_in(flags, self._flag_rival),
                     parcel_obtained=mart >= 1,
                     parcel_in_bag=in_bag,
                     parcel_delivered=mart >= 1 and not in_bag,
                     has_pokedex=flag_in(flags, self._flag_pokedex),
                     lab_scene=var(self._var_lab),
                     mart_scene=mart)

    # -- progress ------------------------------------------------------------------

    def progress_signature(self) -> Progress:
        key = self.encryption_key()
        sb1 = self.sb1()
        money = self.bridge.read32(sb1 + SB1_MONEY) ^ key
        bag = self.bridge.read_range(sb1 + SB1_BAG_ITEMS, SB1_SEEN1 - SB1_BAG_ITEMS)
        flags = self.bridge.read_range(sb1 + SB1_FLAGS, NUM_FLAG_BYTES)
        var_data = self.bridge.read_range(sb1 + SB1_VARS, VARS_COUNT * 2)
        return _progress(money, bag, key, flags, var_data)

    # -- everything ------------------------------------------------------------------

    def snapshot(self) -> Snapshot:
        """Every value above from one consistent set of reads (no emulation in between)."""
        b = self.bridge
        sb1, sb2 = self.sb1(), self.sb2()
        head = b.read_range(sb1, SB1_VARS + VARS_COUNT * 2)  # pos .. vars: 0x1200 bytes
        tail = b.read_range(sb1 + SB1_SEEN2, SB1_RIVAL_NAME + 8 - SB1_SEEN2)  # seen2, rivalName
        s2 = b.read_range(sb2, SB2_POKEDEX + 0x78)
        key = b.read32(sb2 + SB2_ENCRYPTION_KEY)
        index = b.read8(self._avatar + PLAYER_AVATAR_OBJECT_EVENT_ID)
        facing = b.read8(self._objects + index * OBJECT_EVENT_SIZE + OBJECT_EVENT_FACING)
        party_count = b.read8(self._party_count)
        outcome = b.read8(self._battle_outcome)

        x, y, group, num = struct.unpack_from("<hhbb", head, SB1_POS)
        money = struct.unpack_from("<I", head, SB1_MONEY)[0] ^ key
        coins = struct.unpack_from("<H", head, SB1_COINS)[0] ^ (key & 0xFFFF)
        flags = head[SB1_FLAGS:SB1_FLAGS + NUM_FLAG_BYTES]
        var_data = head[SB1_VARS:SB1_VARS + VARS_COUNT * 2]
        item_name = self.profile.item_name
        bag = {name: decode_items(head[off:off + cap * ITEM_SLOT_SIZE], key & 0xFFFF, item_name)
               for name, off, cap in POCKETS}
        pc = decode_items(head[SB1_PC_ITEMS:SB1_PC_ITEMS + PC_ITEMS_COUNT * ITEM_SLOT_SIZE], 0, item_name)
        badges = tuple(flag_in(flags, f) for f in self._badge_ids)
        nat_var = (self._var_national - VARS_START) * 2
        national = (s2[SB2_DEX_NATIONAL_MAGIC] == NATIONAL_DEX_MAGIC
                    and (var_data[nat_var] | var_data[nat_var + 1] << 8) == NATIONAL_DEX_VAR_MAGIC
                    and flag_in(flags, self._flag_national))
        seen, owned = dex_counts(s2[SB2_DEX_OWNED:SB2_DEX_OWNED + DEX_FLAGS_NO],
                                 s2[SB2_DEX_SEEN:SB2_DEX_SEEN + DEX_FLAGS_NO],
                                 head[SB1_SEEN1:SB1_SEEN1 + DEX_FLAGS_NO], tail[:DEX_FLAGS_NO], national)
        gender = s2[SB2_PLAYER_GENDER]
        tid, sid = struct.unpack_from("<HH", s2, SB2_TRAINER_ID)
        mode, word = struct.unpack_from("<BH", s2, SB2_OPTIONS_BUTTON_MODE)
        return Snapshot(
            map_group=group, map_num=num, x=x, y=y, facing=decode_facing(facing),
            player_name=decode_name(s2[SB2_PLAYER_NAME:SB2_PLAYER_NAME + 8]),
            rival_name=decode_name(tail[SB1_RIVAL_NAME - SB1_SEEN2:]),
            gender=GENDERS[gender] if gender < 2 else f"unknown {gender}",
            trainer_id=tid, secret_id=sid,
            play_time=PlayTime(*struct.unpack_from("<HBBB", s2, SB2_PLAY_TIME_HOURS)),
            options=decode_options(mode, word),
            money=money, coins=coins, badges=badges, badge_count=sum(badges),
            bag=bag, pc_items=pc, party_count=party_count, dex_seen=seen, dex_owned=owned,
            last_battle_outcome=self._outcome(outcome),
            story=self._story(flags, var_data, bag),
            progress=_progress(money, head[SB1_BAG_ITEMS:SB1_SEEN1], key, flags, var_data),
        )


def _outcome(value: int) -> str:
    return BATTLE_OUTCOMES.get(value & 0x7F, f"unknown {value}")


def _progress(money: int, bag: bytes, key: int, flags: bytes, var_data: bytes) -> Progress:
    """Money; a hash of the bag's item ids and decoded quantities (the key changes whenever
    the save blocks move, after every battle for one, so raw quantities would change with
    it); the number of set non-temporary flags; and a hash of the vars that are neither
    map-local nor step counters."""
    k = key & 0xFFFF
    mask = (b"\0\0" + bytes((k & 0xFF, k >> 8))) * (len(bag) // ITEM_SLOT_SIZE)
    decoded = (int.from_bytes(bag, "little") ^ int.from_bytes(mask, "little")).to_bytes(len(bag), "little")
    kept = bytearray(var_data)
    for start, stop in _NOISY_VAR_SPANS:
        kept[start:stop] = bytes(stop - start)
    return Progress(money=money, bag_hash=_digest(decoded), flags_set=_count_flags(flags),
                    vars_hash=_digest(bytes(kept)))


def _count_flags(flags: bytes) -> int:
    # Flags 0x00-0x1F (the first four bytes) are temporary and cleared on every map load.
    return int.from_bytes(flags[(TEMP_FLAGS_END + 1) // 8:], "little").bit_count()
