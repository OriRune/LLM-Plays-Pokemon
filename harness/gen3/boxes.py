"""The PC's Pokémon storage box screen (WP2.30): what it shows, read from RAM.

``read_boxes(bridge, profile)`` gives a ``BoxView``: the box shown with its Pokémon, the party, the cursor, what
is held in hand and, for the MOVE ITEMS screen, the item held. Read-only. Layouts from pret ``pokefirered``
(pinned commit), each checked in the emulator against the picture:

* ``gPokemonStoragePtr`` -> ``struct PokemonStorage`` (``owned.py``): ``u8 currentBox`` at +0, the 14 boxes at +4,
  ``boxNames[14][9]`` at +0x8344.
* ``gStorage`` -> ``struct PokemonStorageSystemData`` (include/pokemon_storage_system_internal.h): only while the
  screen is open. The offsets below follow from the struct.
* The cursor (src/pokemon_storage_system_data.c): ``sCursorArea`` and ``sCursorPosition``. In the box 30 slots in
  5 rows of 6; in the party column 0 to 5 and 6, the button under it; on the box's name; on the two buttons above
  (0 PARTY POKéMON, 1 CLOSE BOX).
* A boxed Pokémon has no level field: the game derives it from the experience (``GetLevelFromBoxMonExp``).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

from harness.gen3 import text as gtext
from harness.gen3.owned import BOX_POKEMON_SIZE, FLAG_IS_EGG, IN_BOX_COUNT, STORAGE_BOXES, TOTAL_BOXES_COUNT
from harness.gen3.party import (BOX_CHECKSUM, BOX_FLAGS, BOX_LANGUAGE, BOX_NICKNAME, BOX_PERSONALITY, BOX_SECURE,
                                FLAG_HAS_SPECIES, G_EXPERIENCE, G_HELD_ITEM, G_SPECIES, M_IS_EGG_BIT, M_IV_WORD,
                                MON_LEVEL, NICKNAME_LENGTH, PARTY_SIZE, POKEMON_SIZE, SECURE_SIZE, SPECIES_COUNT,
                                SPECIES_INFO_SIZE, _text, checksum_of, decrypt_secure, substruct_offsets)

BOX_NAMES = 0x8344              # struct PokemonStorage: u8 boxNames[14][BOX_NAME_LENGTH + 1]
BOX_NAME_SIZE = 9
COLUMNS, ROWS = 6, 5            # IN_BOX_COLUMNS, IN_BOX_ROWS

# struct PokemonStorageSystemData (gStorage)
S_STATE = 0x0000                # u8 state: the running task's step
S_BOX_OPTION = 0x0001           # u8 boxOption: OPTION_* below
S_MENU_ITEMS = 0x0C70           # struct StorageMenu {const u8 *text; int textId;} menuItems[7]
S_MENU_COUNT = 0x0CA8           # u8 menuItemsCount
S_DISPLAY_ITEM = 0x0CE2         # u16 displayMonItemId: the item of the Pokémon under the cursor
S_MARK_MENU = 0x0DA0            # struct MonMarkingsMenu markMenu: s8 cursorPos at +5, bool8 markingsArray[4] at +6
S_MOVING_MON = 0x20A0           # struct Pokemon movingMon: the Pokémon in hand
S_ACTION_TEXT = 0x2180          # u8 actionText[40]: the message drawn at the bottom
ACTION_TEXT_SIZE = 40
S_IN_BOX_MOVING = 0x21EF        # u8 inBoxMovingMode: 0 one, 1 choosing several, 2 moving several
S_ITEM_ICONS = 0x21F4           # struct PokeStorageItemIcon itemIcons[3]: u8 cursorArea +0xA, u8 active +0xC; 16 bytes
ITEM_ICON_SIZE = 16
S_MOVING_ITEM = 0x2224          # u16 movingItemId
CHOOSE_BOX_CUR = 0x244          # struct ChooseBoxMenu: u8 curBox

OPTION_WITHDRAW, OPTION_DEPOSIT, OPTION_MOVE_MONS, OPTION_MOVE_ITEMS = range(4)
IN_BOX, IN_PARTY, BOX_TITLE, BUTTONS = range(4)        # CURSOR_AREA_*; BOX_TITLE is also IN_HAND for an item
BUTTON_PARTY, BUTTON_CLOSE = 0, 1
MOVE_SELECTING, MOVE_GROUP = 1, 2                      # MOVE_MODE_MULTIPLE_SELECTING, MOVE_MODE_MULTIPLE_MOVING

SI_GROWTH = 0x13                # SpeciesInfo.growthRate u8
EXP_LEVELS = 101                # gExperienceTables[growth][MAX_LEVEL + 1], u32
MAX_LEVEL = 100
EGG = "EGG"


@dataclass(frozen=True)
class BoxMon:
    """One Pokémon of a box, the party or the hand. An egg is named ``EGG``, never its species."""

    personality: int
    name: str
    level: int
    egg: bool = False
    item: str | None = None
    species: str | None = None               # only when the Pokémon has another name than its species

    @property
    def text(self) -> str:
        return self.name if self.egg else f"{self.name}{f' ({self.species})' if self.species else ''} Lv{self.level}"


@dataclass(frozen=True)
class BoxView:
    """The box screen at one frame."""

    option: int                              # which entry opened it: OPTION_*
    box: int                                 # the box shown, 0 to 13
    name: str
    slots: tuple[BoxMon | None, ...]         # its 30 slots, row by row
    party: tuple[BoxMon | None, ...]         # the six party places
    party_open: bool
    area: int
    pos: int
    hand: BoxMon | None = None
    hand_from: tuple[int, int] | None = None  # (box, slot) it was picked up from; box 14 is the party
    group: int = 0                           # inBoxMovingMode: several Pokémon chosen or in hand at once
    quick: bool = False                      # SELECT: A acts at once, with no menu
    hand_item: str | None = None             # MOVE ITEMS: the item in hand
    stored: dict[int, tuple[int, int]] | None = None   # personality -> (box, slot), every box
    names: dict[int, str] | None = None      # every box's name

    @property
    def filled(self) -> int:
        return sum(1 for m in self.slots if m is not None)

    def under(self) -> BoxMon | None:
        """The Pokémon under the cursor."""
        if self.area == IN_BOX and 0 <= self.pos < IN_BOX_COUNT:
            return self.slots[self.pos]
        if self.area == IN_PARTY and 0 <= self.pos < PARTY_SIZE:
            return self.party[self.pos]
        return None

    def where(self) -> str:
        """The cursor's place in words: ``row 2, column 3 (PIKACHU Lv3)``."""
        mon = self.under()
        shown = mon.text + (f", holding {mon.item}" if mon.item else "") if mon is not None else "empty"
        if self.area == IN_BOX:
            return f"{slot_words(self.pos)} ({shown})"
        if self.area == IN_PARTY:
            if self.pos >= PARTY_SIZE:
                return "CANCEL, under the party"
            return f"party place {self.pos + 1} ({shown})"
        if self.area == BOX_TITLE:
            return f"the box's name, {self.name}"
        return "the PARTY POKéMON button" if self.pos == BUTTON_PARTY else "the CLOSE BOX button"


def slot_words(slot: int) -> str:
    return f"row {slot // COLUMNS + 1}, column {slot % COLUMNS + 1}"


def box_name(bridge, profile, box: int, base: int | None = None) -> str:
    base = base or bridge.read32(profile.symbol("gPokemonStoragePtr"))
    return gtext.decode(bridge.read_range(base + BOX_NAMES + BOX_NAME_SIZE * box, BOX_NAME_SIZE)) or f"box {box + 1}"


def level_from_exp(bridge, profile, species: int, exp: int) -> int:
    """``GetLevelFromBoxMonExp`` (src/pokemon.c): the last level whose experience is reached."""
    growth = bridge.read8(profile.symbol("gSpeciesInfo") + species * SPECIES_INFO_SIZE + SI_GROWTH)
    table = struct.unpack(f"<{EXP_LEVELS}I", bridge.read_range(
        profile.symbol("gExperienceTables") + growth * EXP_LEVELS * 4, EXP_LEVELS * 4))
    level = 1
    while level <= MAX_LEVEL and table[level] <= exp:
        level += 1
    return level - 1


def decode_box_mon(bridge, profile, raw: bytes, level: int | None = None) -> BoxMon | None:
    """One ``struct BoxPokemon`` (the first 80 bytes of a ``struct Pokemon``), or None for an empty place.
    ``level``: the party's stored level; None derives it from the experience."""
    raw = raw[:BOX_POKEMON_SIZE]
    if not raw[BOX_FLAGS] & FLAG_HAS_SPECIES:
        return None
    personality, ot_id = struct.unpack_from("<II", raw, BOX_PERSONALITY)
    secure = decrypt_secure(raw[BOX_SECURE:BOX_SECURE + SECURE_SIZE], personality, ot_id)
    if checksum_of(secure) != struct.unpack_from("<H", raw, BOX_CHECKSUM)[0]:
        return None
    g, _a, _e, m = substruct_offsets(profile, personality)
    species = struct.unpack_from("<H", secure, g + G_SPECIES)[0]
    if not 0 < species < SPECIES_COUNT:
        return None
    egg = bool(raw[BOX_FLAGS] & FLAG_IS_EGG or struct.unpack_from("<I", secure, m + M_IV_WORD)[0] >> M_IS_EGG_BIT & 1)
    item = struct.unpack_from("<H", secure, g + G_HELD_ITEM)[0]
    if level is None:
        level = level_from_exp(bridge, profile, species, struct.unpack_from("<I", secure, g + G_EXPERIENCE)[0])
    name = EGG if egg else _text(raw[BOX_NICKNAME:BOX_NICKNAME + NICKNAME_LENGTH], raw[BOX_LANGUAGE])
    kind = None if egg else profile.species_name(species)
    return BoxMon(personality, name, level, egg, profile.item_name(item) if item else None,
                  kind if kind is not None and kind.casefold() != name.casefold() else None)


def read_boxes(bridge, profile) -> BoxView | None:
    """The box screen now, or None when it is not open (``gStorage`` or the storage pointer not set)."""
    g = bridge.read32(profile.symbol("gStorage"))
    base = bridge.read32(profile.symbol("gPokemonStoragePtr"))
    if g >> 24 != 0x02 or base >> 24 != 0x02:
        return None
    box = bridge.read8(base)
    if box >= TOTAL_BOXES_COUNT:
        return None
    raw = bridge.read_range(base + STORAGE_BOXES, TOTAL_BOXES_COUNT * IN_BOX_COUNT * BOX_POKEMON_SIZE)
    stored = {}
    for i in range(TOTAL_BOXES_COUNT * IN_BOX_COUNT):
        if raw[i * BOX_POKEMON_SIZE + BOX_FLAGS] & FLAG_HAS_SPECIES:
            stored[struct.unpack_from("<I", raw, i * BOX_POKEMON_SIZE)[0]] = divmod(i, IN_BOX_COUNT)
    first = box * IN_BOX_COUNT
    slots = tuple(decode_box_mon(bridge, profile, raw[i * BOX_POKEMON_SIZE:(i + 1) * BOX_POKEMON_SIZE])
                  for i in range(first, first + IN_BOX_COUNT))
    praw = bridge.read_range(profile.symbol("gPlayerParty"), PARTY_SIZE * POKEMON_SIZE)
    party = tuple(decode_box_mon(bridge, profile, praw[i * POKEMON_SIZE:], praw[i * POKEMON_SIZE + MON_LEVEL])
                  for i in range(PARTY_SIZE))
    option, group = bridge.read8(g + S_BOX_OPTION), bridge.read8(g + S_IN_BOX_MOVING)
    hand = origin = None
    if bridge.read8(profile.symbol("sIsMonBeingMoved")) and group != MOVE_GROUP:
        mon = bridge.read_range(g + S_MOVING_MON, POKEMON_SIZE)
        hand = decode_box_mon(bridge, profile, mon)
        origin = (bridge.read8(profile.symbol("sMovingMonOrigBoxId")), bridge.read8(profile.symbol("sMovingMonOrigBoxPos")))
    hand_item = None
    if option == OPTION_MOVE_ITEMS:
        icons = bridge.read_range(g + S_ITEM_ICONS, 3 * ITEM_ICON_SIZE)
        if any(icons[i * ITEM_ICON_SIZE + 0xC] and icons[i * ITEM_ICON_SIZE + 0xA] == BOX_TITLE for i in range(3)):
            hand_item = profile.item_name(bridge.read16(g + S_MOVING_ITEM))
    return BoxView(option, box, box_name(bridge, profile, box, base), slots, party,
                   bool(bridge.read8(profile.symbol("sInPartyMenu"))), bridge.read8(profile.symbol("sCursorArea")),
                   bridge.read8(profile.symbol("sCursorPosition")), hand, origin, group,
                   bool(bridge.read8(profile.symbol("sInMultiMoveMode"))), hand_item, stored,
                   {i: box_name(bridge, profile, i, base) for i in range(TOTAL_BOXES_COUNT)})


# --- The screen in words ---------------------------------------------------------------------------

def _listed(view: BoxView, mon: BoxMon) -> str:
    """A Pokémon in the listing; MOVE ITEMS marks those that hold something (the others are drawn faded)."""
    return mon.text + (f" holding {mon.item}" if view.option == OPTION_MOVE_ITEMS and mon.item else "")


def _empty_rows(rows: list[int]) -> str:
    words = [str(r + 1) for r in rows]
    if len(rows) > 2 and rows[-1] - rows[0] == len(rows) - 1:
        return f"Rows {words[0]} to {words[-1]} are empty."
    return f"Row {words[0]} is empty." if len(rows) == 1 else f"Rows {', '.join(words[:-1])} and {words[-1]} are empty."


def box_lines(view: BoxView) -> list[str]:
    """The box shown: its name and count, then a line per row that holds a Pokémon, each with its column."""
    n = view.filled
    if n == 0:
        return [f"{view.name}: empty (30 free slots, 5 rows of 6)."]
    out = [f"{view.name}: {n} of 30 slots taken, 5 rows of 6. Each Pokémon is after its column's number:"]
    empty = []
    for r in range(ROWS):
        cells = [f"{c + 1} {_listed(view, view.slots[r * COLUMNS + c])}" for c in range(COLUMNS)
                 if view.slots[r * COLUMNS + c] is not None]
        if cells:
            out.append(f"Row {r + 1}: " + ", ".join(cells))
        else:
            empty.append(r)
    if empty:
        out.append(_empty_rows(empty))
    return out


def party_line(view: BoxView) -> str:
    held = [f"{i + 1} {_listed(view, m)}" for i, m in enumerate(view.party) if m is not None]
    return "Party (its column is open): " + (", ".join(held) or "nobody")


def hand_line(view: BoxView) -> str | None:
    if view.group == MOVE_GROUP:
        return "In hand: several Pokémon picked up together; the arrows move them, A puts them down."
    if view.hand is not None:
        box, slot = view.hand_from or (None, None)
        came = "" if box is None else " (picked up from the party)" if box >= TOTAL_BOXES_COUNT else ""
        return f"In hand: {view.hand.text}{came}."
    if view.hand_item:
        return f"In hand: the item {view.hand_item}."
    return None


_KEYS_BOX = ("Above row 1 is the box's name (LEFT and RIGHT there show another box, A opens the box's menu); below row 5 "
             "are the buttons PARTY POKéMON and CLOSE BOX.")
_KEYS_PARTY = "UP and DOWN go through the party; B goes back to the box."
_KEYS_DEPOSIT = "UP and DOWN go through the party."


def keys_line(view: BoxView) -> str:
    if view.area == IN_PARTY:
        return _KEYS_DEPOSIT if view.option == OPTION_DEPOSIT else _KEYS_PARTY
    return _KEYS_BOX


def screen_text(view: BoxView, title: str | None) -> str:
    """The whole box screen: what it was opened for, the box, the party when its column is open, the hand, the
    cursor and how it moves."""
    lines = [f"POKéMON storage boxes, opened for {title}." if title else "POKéMON storage boxes."]
    lines += box_lines(view)
    if view.party_open:
        lines.append(party_line(view))
    hand = hand_line(view)
    if hand:
        lines.append(hand)
    lines.append(f"The cursor is on {view.where()}.")
    if view.quick:
        lines.append("SELECT has turned on picking up at once: A acts on a Pokémon with no menu; SELECT turns it off.")
    lines.append(keys_line(view))
    return "\n".join(lines)


# --- Choosing by name --------------------------------------------------------------------------------

def entries(view: BoxView) -> list[tuple[str, str, tuple[int, int]]]:
    """(label, info, (area, position)) of everything a choose can name on the screen now: the Pokémon of the side
    the cursor is on (the box, or the party while its column is open), the buttons and the box's name."""
    out = []
    if view.area == IN_PARTY or view.party_open:
        out += [(m.name, f"{m.text[len(m.name):].strip()} (party place {i + 1})", (IN_PARTY, i))
                for i, m in enumerate(view.party) if m is not None]
        out.append(("CANCEL", "", (IN_PARTY, PARTY_SIZE)))
        return out
    out += [(m.name, f"{m.text[len(m.name):].strip()} ({slot_words(i)})", (IN_BOX, i))
            for i, m in enumerate(view.slots) if m is not None]
    out += [("PARTY POKéMON", "", (BUTTONS, BUTTON_PARTY)), ("CLOSE BOX", "", (BUTTONS, BUTTON_CLOSE)),
            (view.name, "", (BOX_TITLE, 0))]
    return out


def toward(at: tuple[int, int], to: tuple[int, int]) -> str | None:
    """The press that takes the cursor a step from ``at`` to ``to`` ((area, position) both), or None when it is
    there or no press leads there (the party and the box are two sides). HandleInput_InBox_Normal,
    HandleInput_InParty, HandleInput_OnBox and HandleInput_OnButtons."""
    (a, p), (b, q) = at, to
    if at == to:
        return None
    if a == IN_PARTY or b == IN_PARTY:
        return None if a != b else "DOWN" if q > p else "UP"
    if a == IN_BOX:
        if b != IN_BOX:
            return "START"                     # to the box's name
        (r0, c0), (r1, c1) = divmod(p, COLUMNS), divmod(q, COLUMNS)
        if r0 != r1:
            return "DOWN" if r1 > r0 else "UP"
        return "RIGHT" if c1 > c0 else "LEFT"
    if a == BOX_TITLE:
        return "UP" if b == BUTTONS else "DOWN"
    if b == BUTTONS:
        return "RIGHT" if q > p else "LEFT"
    return "DOWN"                              # from the buttons to the box's name
