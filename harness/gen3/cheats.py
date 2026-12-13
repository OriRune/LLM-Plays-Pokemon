"""Operator commands for testing: give and take items, set flags, vars and money, heal the party.

``Cheats(bridge, profile).run(text)`` runs one line typed by the human operator and returns plain
lines saying what changed, before and after. ``Gen3Adapter.operator_command`` is the way in. A line
it cannot run raises ``ValueError`` with a message meant for a person ("no item called PARCELL;
did you mean Oak's Parcel?"). Nothing here steps the emulator: a command reads RAM, checks, and
writes with ``bridge.write_range`` between frames.

Each write does what the game's own code does, so the game, its save and the harness's readers
agree afterwards (pret ``pokefirered`` at the pinned commit):

- ``give`` is ``AddBagItem`` (``src/item.c``): the pocket comes from the item's ``pocket`` field in
  the ROM table ``gItems``; an existing stack grows (FireRed keeps one stack per item, at most 999,
  and refuses beyond that); otherwise the first slot with item id 0 is used; a pocket with no free
  slot refuses. A first TM or HM also puts a TM Case in the Key Items pocket and a first berry a
  Berry Pouch (and sets ``FLAG_SYS_GOT_BERRY_POUCH``), as the game does. Items whose ``importance``
  is not 0 (key items and HMs) are given one at a time and only when not already held, as the
  game's scripts give them. Bag quantities are stored XORed with the low half of
  ``SaveBlock2.encryptionKey`` (``SetBagItemQuantity``).
- ``take`` is ``RemoveBagItem``: only from the one stack, refusing more than it holds; a stack
  that reaches 0 frees its slot (the bag compacts itself when it is next opened).
- ``money`` is ``SetMoney`` (``src/money.c``): ``SaveBlock1.money`` XOR the full key, at most
  ``MAX_MONEY`` 999999.
- ``flag`` is ``FlagSet`` / ``FlagClear`` and ``var`` is ``VarSet`` (``src/event_data.c``), on the
  save block's arrays, or ``sSpecialFlags`` for the special flags 0x4000..0x407F. The script's
  special vars (0x8000..) can be read but not set.
- ``heal`` is ``HealPlayerParty`` (``src/script_pokemon_util.c``): for each party slot, HP to max
  HP and status to 0 (both plain fields of ``struct Pokemon``) and each move's PP to
  ``CalculatePPWithBonus`` (in the encrypted Attacks substructure: decrypt, set, recompute the
  checksum, encrypt, the way ``SetMonData`` does).

Save-block addresses are read through ``gSaveBlock1Ptr`` / ``gSaveBlock2Ptr`` for each command and
used only within it (the game moves the blocks and renews the key between frames, never inside a
command). Changing commands run only when the player stands free in the overworld and the game is
idle (``read_mode``: overworld, ``free``, idle, so never on a lag frame): no menu or script is
holding a copy of what is written. Reading commands (``help``, ``bag``, ``flag NAME``, ``var NAME``,
``money``) run at any time.

"Previously on your quest" (the replay after Continue on a saved game) swaps a recorded copy of
the save data into the save block while the mode reader still says the player is free (seen in
the emulator: another map, an older bag), so changing commands also refuse while ``gQuestLogState``
is ``QL_STATE_PLAYBACK`` or ``QL_STATE_PLAYBACK_LAST``.

Not offered, because a RAM write cannot do them safely: changing a Pokemon's level or species
(stats, experience and moves would have to be recomputed as the game does), and moving the
player to another map (a warp is game code that loads the map, its objects and scripts; writing
the location fields alone leaves the loaded map behind).
"""
from __future__ import annotations

import difflib
import re
import struct
import unicodedata
from dataclasses import dataclass

from harness.gen3.milestones import current_milestones
from harness.gen3.mode import read_mode
from harness.gen3.party import (
    BOX_CHECKSUM, BOX_SECURE, MON_HP, MON_MAX_HP, MON_STATUS, POKEMON_SIZE, SECURE_SIZE,
    G_PP_BONUSES, A_MOVES, A_PP, BATTLE_MOVE_SIZE, BMV_PP, STATE_EMPTY, STATE_OK,
    checksum_of, decode_mon, decrypt_secure, max_pp, substruct_offsets, RomTables,
)
from harness.gen3.reader import (
    ITEM_SLOT_SIZE, NUM_FLAG_BYTES, POCKETS, SB1_FLAGS, SB1_MONEY, SB1_VARS,
    SPECIAL_FLAGS_END, SPECIAL_FLAGS_START, SPECIAL_VARS_START, TEMP_FLAGS_END, VARS_COUNT,
    VARS_START, Reader,
)

# struct Item (include/item.h), 44 bytes per entry of the ROM table gItems (sym size 0x4074 / 375)
ITEM_SIZE = 44
ITEM_IMPORTANCE = 0x18             # u8 importance: 1 for key items and HMs
ITEM_POCKET = 0x1A                 # u8 pocket: POCKET_ITEMS 1 .. POCKET_BERRY_POUCH 5, 0 = none
ITEMS_COUNT = 375                  # include/constants/items.h

POCKET_KEY_ITEMS = 2               # include/constants/global.h
POCKET_TM_CASE = 4
POCKET_BERRY_POUCH = 5
ITEM_TM_CASE = 364                 # include/constants/items.h
ITEM_BERRY_POUCH = 365
ITEM_OAKS_PARCEL = 349
MAX_STACK = 999                    # AddBagItem: quantity + count <= 999
MAX_MONEY = 999999                 # src/money.c
TEMP_VARS_END = 0x400F             # VAR_TEMP_F; temp vars are cleared on every map load
UNUSED_ITEM_NAME = "????????"
QL_PLAYBACK_STATES = (2, 3)        # QL_STATE_PLAYBACK, QL_STATE_PLAYBACK_LAST (include/constants/quest_log.h)

COMMANDS = (
    ("help", "this list"),
    ("give ITEM [COUNT]", "put COUNT (default 1) of an item in its bag pocket, as the game does"),
    ("take ITEM [COUNT|all]", "remove COUNT (default 1) of an item from the bag"),
    ("bag", "list the bag, pocket by pocket"),
    ("money [N|+N|-N]", "show the money, or set it (0 to 999999)"),
    ("flag NAME [on|off]", "show a story flag, or set it (FLAG_ may be left out; ids work too)"),
    ("var NAME [VALUE]", "show a story variable, or set it to 0..65535 (VAR_ may be left out)"),
    ("heal", "the whole party to full HP and PP with no status, as a Pokemon Center does"),
)
HELP_TEXT = "Operator commands (names are not case-sensitive; ITEM, NAME and numbers as the game names them):\n" + \
    "\n".join(f"  {usage:<22} {what}" for usage, what in COMMANDS) + \
    "\nChanging commands run only while the player stands free in the overworld."


def _norm(name: str) -> str:
    """A name reduced for matching: accents gone, lower case, letters and digits only
    (so ``OAK'S PARCEL``, ``oaks parcel`` and ``ITEM_OAKS_PARCEL`` all meet)."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    plain = plain.casefold()
    if plain.startswith("item_"):
        plain = plain[5:]
    return re.sub(r"[^a-z0-9]", "", plain)


def _number(text: str, what: str, low: int, high: int) -> int:
    try:
        value = int(text, 0)
    except ValueError:
        raise ValueError(f"{what} must be a whole number, got {text!r}") from None
    if not low <= value <= high:
        raise ValueError(f"{what} must be from {low} to {high}, got {value}")
    return value


def _is_number(text: str) -> bool:
    try:
        int(text, 0)
    except ValueError:
        return False
    return True


@dataclass(frozen=True)
class _Item:
    id: int
    name: str
    pocket: int        # 1..5
    importance: int


class Cheats:
    """One per adapter. See the module docstring."""

    def __init__(self, bridge, profile):
        self.bridge = bridge
        self.profile = profile
        self.reader = Reader(bridge, profile)
        self._items = profile.symbol("gItems")
        self._moves = profile.symbol("gBattleMoves")
        self._party = profile.symbol("gPlayerParty")
        self._party_count = profile.symbol("gPlayerPartyCount")
        self._special_flags = profile.symbol("sSpecialFlags")
        self._quest_log_state = profile.symbol("gQuestLogState")
        self._item_index: dict[str, int] | None = None

    # -- entry point ----------------------------------------------------------------

    def run(self, text: str) -> str:
        words = str(text).split()
        if not words:
            raise ValueError("type a command; 'help' lists them")
        name, args = words[0].casefold(), words[1:]
        handler = {
            "help": self._help, "give": self._give, "take": self._take, "bag": self._bag,
            "money": self._money, "flag": self._flag, "var": self._var, "heal": self._heal,
        }.get(name)
        if handler is None:
            close = difflib.get_close_matches(name, [c[0].split()[0] for c in COMMANDS], n=1)
            hint = f"; did you mean {close[0]}?" if close else ""
            raise ValueError(f"no command {words[0]!r}{hint} ('help' lists them)")
        return handler(args)

    # -- safety -----------------------------------------------------------------------

    def _require_free(self, what: str) -> None:
        if self.bridge.read8(self._quest_log_state) in QL_PLAYBACK_STATES:
            # Seen in the emulator after Continue: the replay swaps its own copy into the save
            # block (another map, an older bag) and the mode reader calls it free.
            raise ValueError(f"cannot {what} now: the game is replaying 'Previously on your quest' and the "
                             "save data holds the replay's copy; press B to end the replay first.")
        state = read_mode(self.bridge, self.profile)
        if state.mode == "overworld" and state.detail == "free" and state.idle:
            return
        now = state.detail if state.detail != "free" else "free but not idle (lag frame or a step in progress)"
        raise ValueError(f"cannot {what} now: the player must be standing free in the overworld with "
                         f"the game idle (now: {state.mode}, {now}). Close menus and text first.")

    def _milestones(self) -> frozenset[str]:
        return current_milestones(self.reader.snapshot(), self.profile)

    def _milestone_lines(self, before: frozenset[str]) -> list[str]:
        after = self._milestones()
        lines = []
        if after - before:
            lines.append("Now true: " + ", ".join(sorted(after - before))
                         + " (milestones; latched as reached at the adapter's next reading).")
        if before - after:
            lines.append("No longer true: " + ", ".join(sorted(before - after))
                         + " (milestones; one already latched in this trial stays reached).")
        return lines

    # -- help -------------------------------------------------------------------------

    def _help(self, args: list[str]) -> str:
        return HELP_TEXT

    # -- items ------------------------------------------------------------------------

    def _item_entry(self, item_id: int) -> _Item:
        raw = self.bridge.read_range(self._items + item_id * ITEM_SIZE, ITEM_SIZE)
        return _Item(item_id, self.profile.item_name(item_id), raw[ITEM_POCKET], raw[ITEM_IMPORTANCE])

    def _index(self) -> dict[str, int]:
        if self._item_index is None:
            index: dict[str, int] = {}
            for table in (self.profile.item_names, self.profile.item_rom_names):
                for item_id, name in table.items():
                    if item_id and name != UNUSED_ITEM_NAME:
                        index.setdefault(_norm(name), item_id)
                        if name[:2] in ("TM", "HM") and " " in name:   # "TM01 Focus Punch" -> "TM01"
                            index.setdefault(_norm(name.split()[0]), item_id)
            self._item_index = index
        return self._item_index

    def _resolve_item(self, words: list[str]) -> _Item:
        text = " ".join(words)
        if not text:
            raise ValueError("name an item, e.g. 'give potion 3'")
        if _is_number(text):
            item_id = _number(text, "an item number", 1, ITEMS_COUNT - 1)
            if self.profile.item_name(item_id) == UNUSED_ITEM_NAME:
                raise ValueError(f"item {item_id} is an unused slot in the item table")
        else:
            index = self._index()
            key = _norm(text)
            if key not in index:
                names = {_norm(n): n for i, n in self.profile.item_names.items() if i and n != UNUSED_ITEM_NAME}
                close = difflib.get_close_matches(key, list(names), n=3, cutoff=0.6)
                hint = "; did you mean " + " or ".join(names[c] for c in close) + "?" if close else ""
                raise ValueError(f"no item called {text.upper()}{hint}")
            item_id = index[key]
        item = self._item_entry(item_id)
        if not 1 <= item.pocket <= len(POCKETS):
            raise ValueError(f"{item.name} has no bag pocket in the item table (pocket {item.pocket})")
        return item

    def _split_count(self, args: list[str], verb: str, allow_all: bool = False) -> tuple[list[str], int | None]:
        """(item words, count); None for ``all``."""
        if not args:
            raise ValueError(f"name an item, e.g. '{verb} potion 3'")
        if len(args) > 1:
            last = args[-1].casefold()
            if allow_all and last == "all":
                return args[:-1], None
            if _is_number(last) and not self._whole_is_item(args):
                return args[:-1], _number(last, "the count", 1, MAX_STACK)
        return args, 1

    def _whole_is_item(self, args: list[str]) -> bool:
        return _norm(" ".join(args)) in self._index()

    def _pocket(self, pocket: int) -> tuple[str, int, int, list[tuple[int, int]], int]:
        """(name, slots address, capacity, [(item id, quantity)], key) for a pocket 1..5, read now."""
        name, offset, capacity = POCKETS[pocket - 1]
        key = self.reader.encryption_key() & 0xFFFF
        address = self.reader.sb1() + offset
        raw = self.bridge.read_range(address, capacity * ITEM_SLOT_SIZE)
        slots = [(i, q ^ key) for i, q in struct.iter_unpack("<HH", raw)]
        return name, address, capacity, slots, key

    def _write_slot(self, address: int, index: int, item_id: int, quantity: int, key: int) -> None:
        self.bridge.write_range(address + index * ITEM_SLOT_SIZE, struct.pack("<HH", item_id, quantity ^ key))

    def _give(self, args: list[str]) -> str:
        words, count = self._split_count(args, "give")
        item = self._resolve_item(words)
        self._require_free("give an item")
        milestones = self._milestones()
        name, address, _cap, slots, key = self._pocket(item.pocket)
        lines = []
        stack = next((i for i, (sid, _q) in enumerate(slots) if sid == item.id), None)
        if item.importance:
            if count != 1:
                raise ValueError(f"{item.name} is a key item: it is given one at a time")
            if stack is not None and slots[stack][1] > 0:
                raise ValueError(f"the bag already has {item.name}")
        if stack is not None:
            before = slots[stack][1]
            if before + count > MAX_STACK:
                raise ValueError(f"{item.name}: {before} + {count} is more than {MAX_STACK}, and FireRed keeps "
                                 "one stack per item (AddBagItem refuses)")
            self._write_slot(address, stack, item.id, before + count, key)
            lines.append(f"{item.name}: {before} → {before + count} in the {name} pocket.")
        else:
            free = next((i for i, (sid, _q) in enumerate(slots) if sid == 0), None)
            if free is None:
                raise ValueError(f"the {name} pocket is full ({len(slots)} slots); take something out first")
            container = {POCKET_TM_CASE: ITEM_TM_CASE, POCKET_BERRY_POUCH: ITEM_BERRY_POUCH}.get(item.pocket)
            if container is not None:
                kname, kaddress, _kc, kslots, kkey = self._pocket(POCKET_KEY_ITEMS)
                held = next((q for sid, q in kslots if sid == container), 0)
                if held < 1:      # CheckBagHasItem(container, 1)
                    kfree = next((i for i, (sid, _q) in enumerate(kslots) if sid == 0), None)
                    if kfree is None:
                        raise ValueError(f"{item.name} needs a {self.profile.item_name(container)} and the "
                                         f"{kname} pocket is full")
                    self._write_slot(kaddress, kfree, container, 1, kkey)
                    lines.append(f"{self.profile.item_name(container)}: 0 → 1 in the {kname} pocket "
                                 "(the game adds it with the first item it holds).")
                    if container == ITEM_BERRY_POUCH:
                        lines.extend(self._set_flag_quiet("FLAG_SYS_GOT_BERRY_POUCH"))
            if item.id == ITEM_BERRY_POUCH:
                lines.extend(self._set_flag_quiet("FLAG_SYS_GOT_BERRY_POUCH"))
            self._write_slot(address, free, item.id, count, key)   # the container went to another pocket
            lines.insert(0, f"{item.name}: 0 → {count} in the {name} pocket.")
        if item.id == ITEM_OAKS_PARCEL:
            lines.append(self._parcel_note())
        lines.extend(self._milestone_lines(milestones))
        return "\n".join(lines)

    def _set_flag_quiet(self, flag_name: str) -> list[str]:
        fid = self.profile.flag_id(flag_name)
        if self.reader.flag(fid):
            return []
        self._write_flag(fid, True)
        return [f"{flag_name}: off → on (the game sets it with the Berry Pouch)."]

    def _parcel_note(self) -> str:
        var = "VAR_MAP_SCENE_VIRIDIAN_CITY_MART"
        value = self.reader.var(var)
        if value >= 1:
            return (f"Note: the story does not move with the bag. The parcel_obtained milestone follows {var}, "
                    f"which is {value}, so it was already true.")
        return (f"Note: the story does not move with the bag. The parcel_obtained milestone and the Mart "
                f"clerk's scene follow {var} (still 0), and Oak's lab scene follows "
                f"VAR_MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB (the clerk sets it to 5); "
                f"set those with 'var' to make the story count the parcel.")

    def _take(self, args: list[str]) -> str:
        words, count = self._split_count(args, "take", allow_all=True)
        item = self._resolve_item(words)
        self._require_free("take an item")
        milestones = self._milestones()
        name, address, _cap, slots, key = self._pocket(item.pocket)
        stack = next((i for i, (sid, _q) in enumerate(slots) if sid == item.id), None)
        if stack is None:
            raise ValueError(f"the bag has no {item.name}")
        before = slots[stack][1]
        count = before if count is None else count
        if count > before:
            raise ValueError(f"the bag has only {before} {item.name}")
        after = before - count
        self._write_slot(address, stack, 0 if after == 0 else item.id, after, key)
        lines = [f"{item.name}: {before} → {after} in the {name} pocket."]
        if item.id == ITEM_OAKS_PARCEL:
            lines.append(self._parcel_note())
        lines.extend(self._milestone_lines(milestones))
        return "\n".join(lines)

    def _bag(self, args: list[str]) -> str:
        if args:
            raise ValueError("'bag' takes nothing after it")
        bag = self.reader.bag()
        lines = []
        for pocket, stacks in bag.items():
            content = ", ".join(f"{s.name} x{s.quantity}" for s in stacks) or "empty"
            lines.append(f"{pocket}: {content}")
        return "\n".join(lines)

    # -- money --------------------------------------------------------------------------

    def _money(self, args: list[str]) -> str:
        if not args:
            return f"Money: {self.reader.money()}."
        if len(args) > 1:
            raise ValueError("'money' takes one number, e.g. 'money 5000' or 'money +500'")
        text = args[0]
        relative = text[:1] in "+-"
        amount = _number(text, "the money", -MAX_MONEY, MAX_MONEY) if relative else _number(text, "the money", 0, MAX_MONEY)
        self._require_free("set the money")
        before = self.reader.money()
        target = before + amount if relative else amount
        if not 0 <= target <= MAX_MONEY:
            raise ValueError(f"{before} {text[0]} {abs(amount)} is outside 0..{MAX_MONEY}")
        sb1, key = self.reader.sb1(), self.reader.encryption_key()
        self.bridge.write_range(sb1 + SB1_MONEY, struct.pack("<I", target ^ key))
        return f"Money: {before} → {target}."

    # -- flags and vars -------------------------------------------------------------------

    def _flag_id(self, text: str) -> tuple[str, int]:
        if _is_number(text):
            fid = int(text, 0)
            if not (1 <= fid < NUM_FLAG_BYTES * 8 or SPECIAL_FLAGS_START <= fid <= SPECIAL_FLAGS_END):
                raise ValueError(f"flag {text} is not a flag id (1..{NUM_FLAG_BYTES * 8 - 1:#x} or "
                                 f"{SPECIAL_FLAGS_START:#x}..{SPECIAL_FLAGS_END:#x})")
            names = [n for n, v in self.profile.flags.items() if v == fid]
            return (names[0] if names else f"flag {fid:#x}"), fid
        name = text.upper()
        if not name.startswith("FLAG_"):
            name = "FLAG_" + name
        if name not in self.profile.flags:
            close = difflib.get_close_matches(name, list(self.profile.flags), n=3, cutoff=0.7)
            hint = "; did you mean " + " or ".join(close) + "?" if close else ""
            raise ValueError(f"no flag called {name}{hint}")
        fid = self.profile.flags[name]
        if fid == 0:
            raise ValueError(f"{name} is flag 0, which the game treats as no flag")
        return name, fid

    def _write_flag(self, fid: int, on: bool) -> None:
        if fid < SPECIAL_FLAGS_START:
            address = self.reader.sb1() + SB1_FLAGS + (fid >> 3)
        else:
            address = self._special_flags + ((fid - SPECIAL_FLAGS_START) >> 3)
        byte = self.bridge.read8(address)
        byte = byte | (1 << (fid & 7)) if on else byte & ~(1 << (fid & 7)) & 0xFF
        self.bridge.write_range(address, bytes([byte]))

    def _flag(self, args: list[str]) -> str:
        if not args or len(args) > 2:
            raise ValueError("use 'flag NAME' to read a flag or 'flag NAME on|off' to set it")
        name, fid = self._flag_id(args[0])
        label = f"{name} ({fid:#x})"
        if len(args) == 1:
            return f"{label}: {'on' if self.reader.flag(fid) else 'off'}."
        value = args[1].casefold()
        if value not in ("on", "off", "1", "0", "set", "clear", "true", "false"):
            raise ValueError(f"a flag is set with 'on' or 'off', got {args[1]!r}")
        on = value in ("on", "1", "set", "true")
        self._require_free("set a flag")
        before = self.reader.flag(fid)
        milestones = self._milestones()
        self._write_flag(fid, on)
        lines = [f"{label}: {'on' if before else 'off'} → {'on' if on else 'off'}."]
        if fid <= TEMP_FLAGS_END:
            lines.append("Note: temporary flags are cleared whenever a map loads.")
        elif fid >= SPECIAL_FLAGS_START:
            lines.append("Note: special flags live outside the save data and are not saved.")
        if name.startswith("FLAG_HIDE_") or name.startswith("FLAG_HIDDEN_ITEM"):
            lines.append("Note: people and objects that a flag hides appear or vanish when the map is next loaded.")
        lines.extend(self._milestone_lines(milestones))
        return "\n".join(lines)

    def _var_id(self, text: str) -> tuple[str, int]:
        if _is_number(text):
            vid = int(text, 0)
            if not (VARS_START <= vid < VARS_START + VARS_COUNT or SPECIAL_VARS_START <= vid <= SPECIAL_VARS_START + 0x14):
                raise ValueError(f"var {text} is not a var id ({VARS_START:#x}..{VARS_START + VARS_COUNT - 1:#x})")
            names = [n for n, v in self.profile.vars.items() if v == vid]
            return (names[0] if names else f"var {vid:#x}"), vid
        name = text.upper()
        if not name.startswith("VAR_"):
            name = "VAR_" + name
        if name not in self.profile.vars:
            close = difflib.get_close_matches(name, list(self.profile.vars), n=3, cutoff=0.7)
            hint = "; did you mean " + " or ".join(close) + "?" if close else ""
            raise ValueError(f"no var called {name}{hint}")
        return name, self.profile.vars[name]

    def _var(self, args: list[str]) -> str:
        if not args or len(args) > 2:
            raise ValueError("use 'var NAME' to read a var or 'var NAME VALUE' to set it")
        name, vid = self._var_id(args[0])
        label = f"{name} ({vid:#x})"
        if len(args) == 1:
            return f"{label}: {self.reader.var(vid)}."
        value = _number(args[1], "a var's value", 0, 0xFFFF)
        if vid >= SPECIAL_VARS_START:
            raise ValueError(f"{name} is one of the script's special vars, which only mean something while a "
                             "script runs; it can be read but not set")
        self._require_free("set a var")
        before = self.reader.var(vid)
        milestones = self._milestones()
        address = self.reader.sb1() + SB1_VARS + (vid - VARS_START) * 2
        self.bridge.write_range(address, struct.pack("<H", value))
        lines = [f"{label}: {before} → {value}."]
        if vid <= TEMP_VARS_END:
            lines.append("Note: temporary vars are cleared whenever a map loads.")
        if name.startswith("VAR_MAP_SCENE_"):
            lines.append("Note: a map reads its scene var when it loads and, while it is showing, every frame, "
                         "so a scene may start as soon as the game runs.")
        lines.extend(self._milestone_lines(milestones))
        return "\n".join(lines)

    # -- party ------------------------------------------------------------------------------

    def _base_pp(self, move: int) -> int:
        """``gBattleMoves[move].pp`` as CalculatePPWithBonus reads it (move 0 gives 0)."""
        if not 0 <= move < self.profile.symbol_size("gBattleMoves") // BATTLE_MOVE_SIZE:
            return 0
        return self.bridge.read8(self._moves + move * BATTLE_MOVE_SIZE + BMV_PP)

    def _heal(self, args: list[str]) -> str:
        if args:
            raise ValueError("'heal' takes nothing after it; it heals the whole party")
        self._require_free("heal the party")
        count = min(self.bridge.read8(self._party_count), 6)
        if count == 0:
            return "The party is empty; nothing to heal."
        tables = RomTables(self.bridge, self.profile)
        raw_all = self.bridge.read_range(self._party, count * POKEMON_SIZE)
        new_all = bytearray(raw_all)
        lines = []
        for slot in range(count):
            raw = raw_all[slot * POKEMON_SIZE:(slot + 1) * POKEMON_SIZE]
            mon = decode_mon(raw, slot, self.profile, tables)
            if mon.state == STATE_EMPTY:
                continue
            if mon.state != STATE_OK or mon.read_while_decrypted:
                raise ValueError(f"party slot {slot + 1} cannot be read safely ({mon.state}); nothing was "
                                 "changed. Try again after a frame.")
            new = bytearray(raw)
            struct.pack_into("<H", new, MON_HP, mon.max_hp)
            struct.pack_into("<I", new, MON_STATUS, 0)
            secure = bytearray(decrypt_secure(raw[BOX_SECURE:BOX_SECURE + SECURE_SIZE], mon.personality, mon.ot_id))
            g, a, _e, _m = substruct_offsets(self.profile, mon.personality)
            bonuses = secure[g + G_PP_BONUSES]
            moves = struct.unpack_from("<4H", secure, a + A_MOVES)
            pp_before = list(secure[a + A_PP:a + A_PP + 4])
            pp_after = [max_pp(self._base_pp(m), bonuses, j) for j, m in enumerate(moves)]
            secure[a + A_PP:a + A_PP + 4] = bytes(pp_after)
            struct.pack_into("<H", new, BOX_CHECKSUM, checksum_of(bytes(secure)))
            new[BOX_SECURE:BOX_SECURE + SECURE_SIZE] = decrypt_secure(bytes(secure), mon.personality, mon.ot_id)
            new_all[slot * POKEMON_SIZE:(slot + 1) * POKEMON_SIZE] = new
            name = "Egg" if mon.is_egg else mon.species if not mon.nickname or mon.nickname.casefold() == mon.species.casefold() \
                else f"{mon.nickname} ({mon.species})"
            parts = [f"HP {mon.hp}/{mon.max_hp} → {mon.max_hp}/{mon.max_hp}"]
            if mon.status_names:
                parts.append(f"status {', '.join(mon.status_names)} → none")
            pp_parts = [f"{self.profile.move_name(m)} {b} → {p}" for m, b, p in zip(moves, pp_before, pp_after)
                        if m and b != p]
            if pp_parts:
                parts.append("PP " + ", ".join(pp_parts))
            else:
                parts.append("PP already full")
            lines.append(f"{name} (slot {slot + 1}): " + "; ".join(parts) + ".")
        self.bridge.write_range(self._party, bytes(new_all))
        return "\n".join(lines) or "Nothing to heal."
