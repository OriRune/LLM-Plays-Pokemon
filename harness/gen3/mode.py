"""Game mode, idle detection and the text on screen, read from RAM (FireRed US v1.0).

``read_mode(bridge, profile)`` returns a ``ModeState``: the coarse mode the spec
defines (``battle``, ``overworld``, ``other``), a finer ``detail`` label, whether the
game is idle (waiting for input with nothing in motion), what input it waits for, and
the text on screen. It only reads memory; it never steps the emulator.

Every signal is one the game itself uses to gate input, confirmed in the emulator (see
tests/test_mode.py and the WP2.4 report) unless marked "unverified" below:

- ``gMain.callback1`` / ``callback2`` say which screen runs; ``gMain.inBattle`` says a
  battle is running.
- In the field, ``CB1_Overworld`` processes the player's input only while
  ``sLockFieldControls`` is clear; the player can walk when, in addition, no palette
  fade runs and the avatar stands still (``gPlayerAvatar`` running and tile-transition
  states both 0, and no held movement on the player's object).
- Text printers (``sTextPrinters``, one per window) print one character per frame at
  FAST speed; a printer in the WAIT, CLEAR or SCROLL_START render state is waiting for
  A or B (with the down arrow). Field text: the printer goes inactive when done and the
  script waits in ``WaitForAorBPress`` (``waitbuttonpress``).
- Menus are tasks (``gTasks``) or main callbacks, each with its own "ready for input"
  condition taken from its input function in pret (a timer, a load state, a fade).
- In battle, the player's controller function (``gBattlerControllerFuncs``) is
  ``HandleInputChooseAction`` / ``HandleInputChooseMove`` while a menu takes input, and
  battle script commands that read keys (yes/no boxes, the level-up box) are found from
  the opcode at ``gBattlescriptCurrInstr`` and their state byte.
- ``gMain.intrCheck``: the main loop clears its VBlank flag when a frame's work is done,
  so a flag still set when a frame ends means a lag frame (RAM half-updated, keys not
  read). Nothing is idle on a lag frame.
- A free-looking field frame is not idle when the map's ON_FRAME script table matches
  (``gMapHeader.mapScripts``): ``ProcessPlayerFieldInput`` runs that script before it
  looks at the keys (seen for one frame after warping into Oak's lab).

- Menu screens built on the shared menu code: ``sMenu`` (``Menu_ProcessInput*``: yes/no
  boxes, script multichoice boxes and grids (``multichoicegrid``: the Viridian school's blackboard,
  in its three columns, WP2.17), the party and bag submenus, the Mart's BUY/SELL box) and
  list menus (``ListMenu_ProcessInput``: the bag, the Mart's list, the Pokédex lists), whose
  ``struct ListMenu`` lives in the data of a ``ListMenuDummyTask``. Labels are read from the
  game's own tables in ROM (``sMultichoiceLists``, ``sCursorOptions``,
  ``sItemMenuContextActions``, ...), so the text shows what the screen shows.
- Messages that menu screens print through ``DisplayMessageAndContinueTask`` come from
  ``gStringVar4`` only while a printer still points just past its terminator; where the game
  reuses the buffer first (the Mart's quantity box, the thank-you and sale messages) the
  message is rebuilt from its ROM template with the same values.

Verified in WP2.4b (tests/test_mode.py scenarios ``mart``, ``pokemon_center``, ``field_bag``,
``pokedex``, ``starter_nickname``, ``catch_and_name``, ``faint_and_whiteout``, ``learn_move``,
each idle frame probed with a press): the Mart's screens (buy and sell), multichoice boxes,
the bag in and out of battle with its submenu, item moving and toss/sell quantities, the
summary screen in and out of battle with the move-to-forget choice, the naming screen, the
Pokédex (lists, pages, the page a caught species gets), battle yes/no boxes (next Pokémon,
learning a move, a nickname), the forced switch after a faint, the level-up box and the white
out. The double-battle target choice is read since WP2.26 (``battle_target_menu``, idle, each
idle frame probed with a press on the Sol game's Lea & Jed battle). Anything not recognised is ``unknown`` and not idle, unless a text printer itself is
waiting for A/B.

Struct offsets come from the pret headers (vendor/pret/pokefirered/include, commit in
the symbols module) and are written below with the struct and field beside them.
"""
from __future__ import annotations

import functools
import re
import struct
from dataclasses import dataclass, field
from typing import Any

from harness.gen3 import text as gtext

# --- Modes, details and inputs ---------------------------------------------------

BATTLE, OVERWORLD, OTHER = "battle", "overworld", "other"

# waiting_for values
MOVEMENT = "movement"          # the player can walk: directions move, A interacts, START opens the menu
ADVANCE_TEXT = "advance_text"  # A or B advances or closes the text
MENU = "menu"                  # a cursor menu: directions move the cursor, A chooses, B backs out

# detail values (the full set; tests check nothing else is produced)
DETAILS = frozenset({
    "free", "walking", "dialog", "yes_no", "multichoice", "start_menu", "save_dialog",
    "party_menu", "party_submenu", "bag", "bag_submenu", "option_menu", "trainer_card", "summary", "cutscene",
    "transition", "battle_transition", "battle_action_menu", "battle_move_menu",
    "battle_move_switch", "battle_target_menu", "battle_yes_no", "battle_level_up", "battle_message",
    "battle_busy", "battle_party_menu", "battle_bag", "unknown", "party_reorder",
    "forget_move", "naming_screen", "shop_list", "quantity", "pokedex", "trainer_approach", "evolution",
    "pc_menu", "pc_item_storage", "pc_items", "pc_item_submenu", "pc_storage_menu", "pc_box",
    "pc_box_menu", "pc_which_box",                 # WP2.30
    "town_map", "tm_case", "tm_case_submenu", "item_scene", "easy_chat", "easy_chat_yes_no", "pp_move_menu",
    "fly_map", "level_up", "berry_pouch", "berry_pouch_submenu", "trade", "egg_hatch",
    "title_screen", "main_menu", "quest_log",      # WP7.75
    "hall_of_fame", "credits",                     # WP7.88
})


@dataclass(frozen=True)
class ModeState:
    """The UI state at one frame. ``debug`` holds the raw signals the decision used."""

    mode: str
    """``battle``, ``overworld`` (the overworld is showing and the player can move now)
    or ``other``, as the spec defines them."""
    detail: str
    """Finer label for logs and feedback; one of ``DETAILS``."""
    idle: bool
    """The game waits for input and nothing is in motion."""
    waiting_for: str | None
    """``movement``, ``advance_text`` or ``menu`` when idle; None when not idle."""
    text: str | None
    """The text on screen as plain text, or None (see ``read_mode`` for what is covered)."""
    text_printing: bool = False
    """``text`` is still being printed: it is the part printed so far."""
    debug: dict[str, Any] = field(default_factory=dict, compare=False)
    menu: "Menu | None" = field(default=None, compare=False)
    """The menu on screen as entries and a cursor (WP7.29), only from ``read_mode(..., menu=True)``
    and only for the screens listed under "Menus as choices"; None otherwise."""


# --- Menus as choices (WP7.29) ------------------------------------------------------------

COLUMN, GRID, MAP = "column", "grid", "map"
ROW, BOX = "row", "box"     # WP2.30: LEFT and RIGHT go from entry to entry (the PC's "which box"); the PC's box
                            # screen, each entry's ``at`` and ``Menu.spot`` an (area, position) of ``boxes.py``
"""How a menu's cursor moves: COLUMN, UP and DOWN go from entry to entry in order (a list that
scrolls too); GRID, each entry has a (row, column) on screen and all four directions move; MAP (the
Fly map, WP2.28), the cursor moves one square of a grid per press, over squares that are no entry too:
each entry's ``at`` is a (row, column) square of it and ``Menu.spot`` is the cursor's square."""


@dataclass(frozen=True)
class Choice:
    """One entry of a menu: the ``label`` a ``choose`` names, what the entry shows besides it
    (``info``: a quantity, a price, a move's PP and type, a Pokémon's level and HP), its place on a
    grid (``at``), and, for an item of a bag pocket not shown now, that pocket's index (``pocket``).
    ``about`` is the text the screen shows for the entry while the cursor is on it (WP2.19: an
    item's description in the bag, the Mart's buy list and the PC's withdraw list); it is not part
    of ``line``, which a choose is matched against."""

    label: str
    info: str = ""
    at: tuple[int, int] | None = None
    pocket: int | None = None
    about: str = ""
    names: tuple[str, ...] | None = None
    """The whole names that mean this entry besides its label and line, when nothing less may (WP7.84: a Pokédex
    list, where MEW must not mean MEWTWO); () for an entry nothing can name. None: the usual rules of a choose."""

    @property
    def line(self) -> str:
        return f"{self.label} {self.info}" if self.info else self.label


@dataclass(frozen=True)
class Menu:
    """The menu on screen (WP7.29): its entries, the one under the cursor (an index into
    ``choices``, None when it cannot be told), the question or message above it, how the cursor
    moves (``layout``, ``wraps``: UP on the first entry goes to the last). For the bag, the pocket
    shown (``pocket``, ``pocket_name``), whether LEFT and RIGHT change it (``pockets``: the names of
    all pockets, empty when they do not), and the items of the other pockets after the pocket's own
    entries (``Choice.pocket`` set). Every entry shown now comes before those."""

    choices: tuple[Choice, ...]
    cursor: int | None
    question: str | None = None
    layout: str = COLUMN
    wraps: bool = False
    pocket: int | None = None
    pocket_name: str | None = None
    pockets: tuple[str, ...] = ()
    note: str | None = field(default=None, compare=False)
    """One true sentence about the menu that its entries do not say, shown after them (WP7.39: the
    battle action menu's "FIGHT opens the move list with the cursor on X", the move an A after FIGHT
    uses)."""
    spot: tuple[int, int] | None = field(default=None, compare=False)
    """For a MAP layout: the (row, column) square the cursor is on, which may be no entry's."""
    shown_as: str | None = field(default=None, compare=False)
    """The screen's own text, which ``choice_text`` shows in place of the entries one per line (WP2.30: the PC's
    boxes, where a Pokémon's row and column matter)."""
    page: int = field(default=0, compare=False)
    """For a COLUMN: how many entries LEFT (up) and RIGHT (down) move the cursor, stopping at the ends; 0 when they
    do not (WP7.84)."""
    example: str | None = field(default=None, compare=False)
    """The name the last line of ``choice_text`` gives as its example, when not the first entry's label."""

    @property
    def shown(self) -> tuple[Choice, ...]:
        return tuple(c for c in self.choices if c.pocket is None)


_NO_PP = re.compile(r"\bPP 0/\d")
CHOOSE_LINE = 'Send {"choose": "%s"} to pick one.'
"""The last line of a menu shown as choices (``choice_text``), with the first entry's label."""
CHOOSE_LINE_POCKETS = 'Send {"choose": "%s"} to pick one; an item in another pocket can be chosen too.'


_MOVE_TYPE = re.compile(r"^(\(PP \d+/\d+), [^)]*\)$")
"""The type in a move's ``info``: the game shows it only for the move under the cursor."""


def choice_text(menu: Menu, types: bool = True) -> str:
    """The menu as the ``menu_choice`` switch shows it: the question, the entries one per line
    with what each shows (no cursor mark, no grid), the other pockets' items for the bag, and one
    line on how to pick, with the menu's ``note`` just before that line. Nothing about the d-pad. With ``types`` False a move list gives no types,
    which the screen shows only for the move under the cursor (``prompt.choice_types``). An entry
    with an ``about`` (an item's description, WP2.19) is "LINE: about"; the other pockets' items,
    when they have one, are listed one per line under a line naming their pocket."""
    def entry(c: Choice) -> str:
        line = c.line if types else f"{c.label} {_MOVE_TYPE.sub(r'\1)', c.info)}".rstrip()
        return f"{line}: {c.about}" if c.about else line

    lines = [menu.question] if menu.question else []
    if menu.pocket_name is not None:
        lines.append(f"Bag pocket: {menu.pocket_name}")
    shown = menu.shown
    lines += [entry(c) for c in shown] if menu.shown_as is None else [menu.shown_as]
    others = [c for c in menu.choices if c.pocket is not None]
    if others:
        groups: dict[int, list[Choice]] = {}
        for c in others:
            groups.setdefault(c.pocket, []).append(c)
        names = menu.pockets
        if any(c.about for c in others):
            for p, items in groups.items():
                lines.append(f"In the {names[p] if p < len(names) else '?'} pocket:")
                lines += [entry(c) for c in items]
        else:
            lines.append("Other pockets: " + " ".join(
                f"{names[p] if p < len(names) else '?'}: {', '.join(c.line for c in items)}."
                for p, items in groups.items()))
    if menu.note:
        lines.append(menu.note)
    # Item 151: the example is never a move with no PP left when another can be used.
    usable = [c for c in shown if not _NO_PP.search(c.info)]
    first = (menu.example if menu.example else usable[0].label if usable else shown[0].label if shown
             else (menu.choices[0].label if menu.choices else "NAME"))
    lines.append((CHOOSE_LINE_POCKETS if others else CHOOSE_LINE) % first)
    return "\n".join(lines)


# --- Struct layouts (pret include/, pinned commit) --------------------------------

# struct Main (include/main.h)
MAIN_CALLBACK1 = 0x000          # MainCallback callback1
MAIN_CALLBACK2 = 0x004          # MainCallback callback2
MAIN_INTR_CHECK = 0x01C         # vu16 intrCheck: VBlankIntr sets INTR_FLAG_VBLANK, WaitForVBlank clears it
INTR_FLAG_VBLANK = 0x0001       # include/gba/io_reg.h
MAIN_FLAGS = 0x439              # u8 oamLoadDisabled:1, inBattle:1, ...
MAIN_IN_BATTLE_BIT = 0x02       # inBattle is bit 1 of byte 0x439

# struct Task (include/task.h), NUM_TASKS = 16
TASK_SIZE = 0x28
NUM_TASKS = 16
TASK_FUNC = 0x00                # TaskFunc func
TASK_IS_ACTIVE = 0x04           # bool8 isActive
TASK_DATA = 0x08                # s16 data[16]

# struct TextPrinter (include/text.h), NUM_TEXT_PRINTERS = 32; printer index = window id
PRINTER_SIZE = 0x24
NUM_PRINTERS = 32
PRINTER_CURRENT_CHAR = 0x00     # printerTemplate.currentChar: next byte to print
PRINTER_ACTIVE = 0x1B           # u8 active
PRINTER_STATE = 0x1C            # u8 state (RENDER_STATE_*)
PRINTER_TEXT_SPEED = 0x1D       # u8 textSpeed (frames per character - 1)
PRINTER_DELAY = 0x1E            # u8 delayCounter

# RENDER_STATE_* (include/text.h)
RENDER_HANDLE_CHAR, RENDER_WAIT, RENDER_CLEAR, RENDER_SCROLL_START, RENDER_SCROLL, \
    RENDER_WAIT_SE, RENDER_PAUSE = range(7)
PRINTER_WAITING_STATES = (RENDER_WAIT, RENDER_CLEAR, RENDER_SCROLL_START)  # wait for A/B

# TextFlags gTextFlags (include/text.h): canABSpeedUpPrint:1, useAlternateDownArrow:1, autoScroll:1
TEXT_FLAG_AUTO_SCROLL = 0x04

# struct PaletteFadeControl (include/palette.h): u16 at +6 holds blendColor:15, active:1
FADE_WORD = 0x06
FADE_ACTIVE_BIT = 0x8000

# struct PlayerAvatar (include/global.fieldmap.h)
AVATAR_RUNNING_STATE = 0x02     # u8 runningState: 0 not moving, 1 turning, 2 moving
AVATAR_TILE_TRANSITION = 0x03   # u8 tileTransitionState: 0 on a tile, 1 between tiles, 2 centring
AVATAR_OBJECT_EVENT_ID = 0x05   # u8 objectEventId
# struct ObjectEvent (include/global.fieldmap.h), 0x24 bytes
OBJECT_EVENT_SIZE = 0x24
NUM_OBJECT_EVENTS = 16          # OBJECT_EVENTS_COUNT (include/constants/global.h)
OBJ_FLAGS0 = 0x00               # u32 bitfield, byte 0: active:1, singleMovementActive:1, ..., heldMovementActive (bit 6), heldMovementFinished (bit 7)
OBJ_HELD_ACTIVE_BIT = 0x40
OBJ_HELD_FINISHED_BIT = 0x80
OBJ_CURRENT_COORDS = 0x10       # struct Coords16 currentCoords
OBJ_FACING = 0x18               # u8 facingDirection:4 (low nibble)
OBJ_CURRENT_BEHAVIOR = 0x1E     # u8 currentMetatileBehavior
AVATAR_FLAGS = 0x00             # u8 flags
AVATAR_FLAG_BIKE = 0x02 | 0x04  # PLAYER_AVATAR_FLAG_MACH_BIKE | PLAYER_AVATAR_FLAG_ACRO_BIKE
#: MB_CYCLING_ROAD_PULL_DOWN, MB_CYCLING_ROAD_PULL_DOWN_GRASS (include/constants/metatile_behaviors.h)
PULL_DOWN_BEHAVIORS = frozenset({0xD0, 0xD1})
MAP_OFFSET = 7                  # include/fieldmap.h: object coordinates include a 7-tile border

# struct ScriptContext (include/script.h)
SCRIPT_CTX_MODE = 0x01          # u8 mode: 0 stopped, 1 bytecode, 2 native
SCRIPT_CTX_NATIVE = 0x04        # bool8 (*nativePtr)(void); stale unless mode == 2
SCRIPT_CTX_SCRIPT_PTR = 0x08    # const u8 *scriptPtr: the next command (read only for the PC's menu)
SCRIPT_MODE_NATIVE = 2
# sGlobalScriptContextStatus (src/script.c): 0 running, 1 waiting (ScriptContext_Stop), 2 shut down
CONTEXT_RUNNING, CONTEXT_WAITING, CONTEXT_SHUTDOWN = range(3)

# struct Menu sMenu (src/menu.c)
MENU_CURSOR_POS = 0x02          # s8 cursorPos
MENU_MIN_POS = 0x03             # s8 minCursorPos
MENU_MAX_POS = 0x04             # s8 maxCursorPos
MENU_WINDOW_ID = 0x05           # u8 windowId
MENU_COLUMNS = 0x09             # u8 columns (a grid menu: MultichoiceGrid_InitCursor)
MENU_ROWS = 0x0A                # u8 rows
# multichoicegrid x, y, multichoiceId, per_row, ignoreBPress (asm/macros/event.inc): opcode 0x71
# and five bytes; the script stops after it, so scriptPtr is just past them (ScrCmd_multichoicegrid)
SCR_MULTICHOICE_GRID = 0x71
SCR_MULTICHOICE_GRID_LEN = 6

# Task data indices
YES_NO_TIMER = 2                # Task_YesNoMenu_HandleInput: tTimer = data[2]; input once it is 5
YES_NO_READY = 5
START_MENU_STATE = 0            # Task_StartMenuHandleInput: data[0] == 1 runs sStartMenuCallback

# struct OptionMenu (src/option_menu.c)
OPTION_VALUES = 0x00            # u16 option[7]
OPTION_CURSOR = 0x0E            # u16 cursorPos
OPTION_LOAD_STATE = 0x10        # u8 loadState: 2 = taking input
OPTION_INPUT_STATE = 2

# struct RegionMap (src/region_map.c): u8 mapName[19] at 0 (the name the screen shows, written when
# the cursor stops on a named place); mainState at 0x47A0 (after layouts[5][600], three tilemap
# buffers, type, permissions[4], two region bytes; ALIGNED(4); the struct is 0x47C0 bytes)
REGION_MAP_NAME = 0x00
REGION_MAP_NAME_LEN = 19
REGION_MAP_MAIN_STATE = 0x47A0
REGION_MAP_INPUT_STATE = 3          # Task_RegionMap reads the keys in state 3
# struct MapCursor (src/region_map.c): s16 x, y at 0, 2; u16 moveCounter at 0x0C; u16 selectedMapsec at 0x14
MAP_CURSOR_MOVE_COUNTER = 0x0C
MAP_CURSOR_MAPSEC = 0x14
MAPSEC_NONE = 197                   # after the 197 sections of src/data/region_map/region_map_sections.json
CANCEL_BUTTON = (21, 13)            # CANCEL_BUTTON_X, CANCEL_BUTTON_Y (src/region_map.c)
TOWN_MAP_KEYS = "The arrows move the cursor; B closes the map."
# The Fly map (WP2.28): CB2_RegionMap with Task_FlyMap (src/region_map.c, CB2_OpenFlyMap). struct FlyMap:
FLY_MAP_STATE = 0x00                # u8 state: Task_FlyMap reads the keys in state 4
FLY_MAP_INPUT_STATE = 4
REGION_MAP_TYPE = 0x4796            # struct RegionMap: u8 type, after the three tilemap buffers (u16[3][0x800])
REGION_MAP_SELECTED = 0x479B        # u8 selectedRegion, after type and permissions[4]
REGION_MAP_TYPE_FLY = 2             # REGIONMAP_TYPE_FLY (include/region_map.h)
MAP_GRID_WIDTH, MAP_GRID_HEIGHT = 22, 15    # MAP_WIDTH, MAP_HEIGHT (src/region_map.c); the cursor's squares
REGION_SECTION_TABLES = ("sRegionMapSections_Kanto", "sRegionMapSections_Sevii123",
                         "sRegionMapSections_Sevii45", "sRegionMapSections_Sevii67")   # by selectedRegion
MAPSEC_KANTO_START = 88             # MAPSEC_PALLET_TOWN (region_map_sections.json); sMapNames starts here
# GetMapsecType (src/region_map.c): the map sections A flies to on the Fly map, each when its flag is set
# (MAPSECTYPE_VISITED). Ids are the sections' places in src/data/region_map/region_map_sections.json.
FLY_SECTIONS = {
    88: "FLAG_WORLD_MAP_PALLET_TOWN", 89: "FLAG_WORLD_MAP_VIRIDIAN_CITY", 90: "FLAG_WORLD_MAP_PEWTER_CITY",
    91: "FLAG_WORLD_MAP_CERULEAN_CITY", 92: "FLAG_WORLD_MAP_LAVENDER_TOWN", 93: "FLAG_WORLD_MAP_VERMILION_CITY",
    94: "FLAG_WORLD_MAP_CELADON_CITY", 95: "FLAG_WORLD_MAP_FUCHSIA_CITY", 96: "FLAG_WORLD_MAP_CINNABAR_ISLAND",
    97: "FLAG_WORLD_MAP_INDIGO_PLATEAU_EXTERIOR", 98: "FLAG_WORLD_MAP_SAFFRON_CITY",
    99: "FLAG_WORLD_MAP_ROUTE4_POKEMON_CENTER_1F", 100: "FLAG_WORLD_MAP_ROUTE10_POKEMON_CENTER_1F",
    143: "FLAG_WORLD_MAP_ONE_ISLAND", 144: "FLAG_WORLD_MAP_TWO_ISLAND", 145: "FLAG_WORLD_MAP_THREE_ISLAND",
    146: "FLAG_WORLD_MAP_FOUR_ISLAND", 147: "FLAG_WORLD_MAP_FIVE_ISLAND", 148: "FLAG_WORLD_MAP_SEVEN_ISLAND",
    149: "FLAG_WORLD_MAP_SIX_ISLAND",
}
FLY_MAP_KEYS = ("Each arrow press moves the cursor one square; A on a place you can fly to flies there; "
                "B goes back to the Pokémon list.")
REGION_MAP_HOLD_FRAMES = 4
"""How long the harness holds a direction on the town map and the Fly map: the cursor moves one square per
4 frames for as long as the key is held, so the usual 12-frame hold moved it three squares and some places
could never be reached (WP2.28; one square per press since)."""

# The Easy Chat screen (WP2.24; src/easy_chat_2.c, src/easy_chat.c): the profile the Pewter City
# Pokémon Center woman asks for, and the game's other phrases made of words. struct EasyChatScreen:
EC_TYPE = 0x00                  # u8 type: EASY_CHAT_TYPE_* (include/constants/easy_chat.h)
EC_TEMPLATE = 0x01              # u8 templateId: index into sEasyChatScreenTemplates
EC_COLUMNS = 0x02               # u8 numColumns
EC_ROWS = 0x03                  # u8 numRows
EC_STATE = 0x04                 # u8 state: what EasyChatScreen_HandleJoypad reads the keys for (EC_STATE_*)
EC_MAIN_COLUMN = 0x05           # s8 mainCursorColumn
EC_MAIN_ROW = 0x06              # s8 mainCursorRow: numRows is the footer (DEL. ALL, CANCEL, OK)
EC_NUM_WORDS = 0x07             # u8 numWords
EC_ALPHA = 0x09                 # bool8 isAlphaMode: the groups are letters (SELECT or MODE)
EC_GROUP_X = 0x0A               # s8 selectGroupCursorX: -1 is the box of MODE, DELETE, CANCEL
EC_GROUP_Y = 0x0B               # s8 selectGroupCursorY: the row on screen
EC_GROUP_ABOVE = 0x0C           # u8 selectGroupRowsAbove: rows scrolled off the top
EC_GROUP_ROWS = 0x0D            # u8 selectGroupNumRows
EC_WORD_ABOVE = 0x0E            # u8 selectWordRowsAbove
EC_WORD_ROWS = 0x0F             # u8 selectWordNumRows: the last row's index
EC_WORD_X = 0x10                # s8 selectWordCursorX
EC_WORD_Y = 0x11                # s8 selectWordCursorY
EC_SAVED = 0x14                 # u16 *words: the phrase kept in the save block, written only by OK then YES
EC_BUFFER = 0x18                # u16 ecWordBuffer[9]: the phrase on screen
EC_SIZE = 0x2A
(EC_STATE_FIELDS, EC_STATE_FOOTER, EC_STATE_GROUPS, EC_STATE_WORDS,
 EC_STATE_QUIT, EC_STATE_DELETE_ALL, EC_STATE_CONFIRM) = range(7)
EC_TASK_INPUT = 1               # Task_RunEasyChat data[0]: 1 reads keys (2 runs a command, 3 fades out)
EC_TYPE_MAIL = 4                # EASY_CHAT_TYPE_MAIL: B asks gText_StopGivingPkmnMail instead
# struct EasyChatScreenTemplate (0x18 bytes): type, numColumns, numRows, frameId, then text pointers
EC_TEMPLATE_SIZE = 0x18
EC_TEMPLATE_TITLE = 0x04
EC_TEMPLATE_INSTRUCTIONS = (0x08, 0x0C)
EC_TEMPLATE_CONFIRM = (0x10, 0x14)
EC_TEMPLATES = 10
# struct Unk203A120 (src/easy_chat.c), at sEasyChatSelectionData: u16 numGroups, u16 groups[22],
# u16 alphabeticalGroups[27], u16 alphabeticalWordsByGroup[27][270], filler[0x2C], allWords[270], totalWords
EC_SEL_GROUPS = 0x02
EC_SEL_ALL_WORDS = 0x3984
EC_SEL_TOTAL = 0x3BA0
EC_MAX_WORDS = 270
# struct EasyChatGroup (8 bytes): wordData (a u16 valueList for the species and move groups, else
# struct EasyChatWordInfo[12 bytes]: text, alphabeticalOrder, enabled), u16 numWords
EC_GROUP_SIZE = 8
EC_WORD_INFO_SIZE = 12
EC_NUM_GROUPS = 0x16
EC_SPECIES_GROUPS = (0x00, 0x15)    # EC_GROUP_POKEMON_2, EC_GROUP_POKEMON: gSpeciesNames
EC_MOVE_GROUPS = (0x12, 0x13)       # EC_GROUP_MOVE_1, EC_GROUP_MOVE_2: gMoveNames
EC_WORD_UNDEFINED = 0xFFFF
EC_VISIBLE_ROWS = 4             # rows of groups or words on screen
EC_BOX = ("MODE", "DELETE", "CANCEL")
"""The box beside the groups (selectGroupCursorX -1, rows 0 to 2): drawn as sprites with the button
names SELECT and B beside MODE and CANCEL, so the labels are read from the frames, not from RAM."""
EC_FOOTER = ("DEL. ALL", "CANCEL", "OK")
"""The buttons under the phrase (mainCursorRow == numRows): part of the screen's graphics."""
EC_ALPHABET = (("A", "B", "C", "D", "E", "F", "others"), ("G", "H", "I", "J", "K", "L"),
               ("M", "N", "O", "P", "Q", "R", "S"), ("T", "U", "V", "W", "X", "Y", "Z"))
"""The letters in alphabet mode as the screen lays them out (sAlphabetLayout and
gText_EasyChatKeyboard_*: "others" is letter group 0)."""

# struct TrainerCardData (src/trainer_card.c): u8 mainState at +0; the card reads keys in
# STATE_HANDLE_INPUT_FRONT (10) and STATE_HANDLE_INPUT_BACK (11)
TRAINER_CARD_MAIN_STATE = 0x00
TRAINER_CARD_INPUT_STATES = (10, 11)

# struct PokemonSummaryScreenData (src/pokemon_summary_screen.c): u8 state3270 at +0x3270;
# Task_InputHandler_Info reads keys in PSS_STATE3270_HANDLEINPUT (include/pokemon_summary_screen.h)
SUMMARY_STATE = 0x3270
SUMMARY_HANDLE_INPUT = 2
SUMMARY_SELECT_MOVE_STATE = 0x3288  # u8 selectMoveInputHandlerState: Task_HandleInput_SelectMove reads keys in 0

# struct PartyMenu gPartyMenu (include/party_menu.h)
PARTY_MENU_SLOT_ID = 0x09       # s8 slotId: 0..5, 6 confirm, 7 cancel
PARTY_MENU_SLOT_ID2 = 0x0A      # s8 slotId2: the cursor while two Pokémon are chosen (GetCurrentPartySlotPtr)
PARTY_MENU_ACTION = 0x0B        # u8 action: PARTY_ACTION_* (include/constants/party_menu.h)
PARTY_SLOT_CONFIRM, PARTY_SLOT_CANCEL = 6, 7
PARTY_ACTION_USE_ITEM = 3       # an item used on a Pokémon from the bag (a TM: WP2.20)
PARTY_ACTION_SWITCH = 8         # SWITCH chosen: "Move to where?", slotId is the Pokémon being moved
PARTY_ACTION_SOFTBOILED = 10    # a field move on another Pokémon: the cursor is slotId2 as well

# struct Pokemon (include/pokemon.h), 100 bytes; BoxPokemon.nickname[10] at +8 is not encrypted
POKEMON_SIZE = 100
POKEMON_NICKNAME = 0x08
POKEMON_NICKNAME_LEN = 10
BOX_FLAGS = 0x13                # struct BoxPokemon (include/pokemon.h): isBadEgg, hasSpecies, isEgg, ... bits
FLAG_IS_EGG = 0x04
POKEMON_LEVEL = 0x54            # u8 level
POKEMON_HP = 0x56               # u16 hp
POKEMON_MAX_HP = 0x58           # u16 maxHP

# struct MapHeader gMapHeader (include/global.fieldmap.h)
MAP_HEADER_SCRIPTS = 0x08       # const u8 *mapScripts: (u8 tag, u32 pointer) pairs, ended by tag 0
MAP_SCRIPT_ON_FRAME_TABLE = 2   # include/constants/map_scripts.h
# ON_FRAME table entries (src/script.c, MapHeaderCheckScriptTable): u16 var, u16 var-or-value,
# u32 script; ended by var 0. The script runs when VarGet(first) == VarGet(second).
ON_FRAME_ENTRY = 8
MAX_ON_FRAME_ENTRIES = 32
# VarGet (src/event_data.c): ids below VARS_START are values; VARS_START.. are SaveBlock1.vars;
# SPECIAL_VARS_START.. go through gSpecialVars (include/constants/vars.h)
VARS_START, VARS_END, SPECIAL_VARS_START = 0x4000, 0x40FF, 0x8000
NUM_SPECIAL_VARS = 0x1C         # SPECIAL_VARS_END (0x801B) - SPECIAL_VARS_START + 1
SB1_VARS = 0x1000               # struct SaveBlock1: u16 vars[VARS_COUNT] at 0x1000 (include/global.h)

# struct SaveBlock2 (include/global.h)
SB2_PLAYER_NAME = 0x00          # u8 playerName[8]
SB2_PLAYER_GENDER = 0x08        # u8 playerGender: MALE (0), FEMALE (1)

# Battle: gBattleBufferA is u8[4][0x200]; a CHOOSEMOVE command keeps struct ChooseMoveStruct
# (include/battle_controllers.h) at [battler][4]: u16 moves[4], u8 currentPp[4], u8 maxPp[4]
BATTLE_BUFFER_SIZE = 0x200
CHOOSE_MOVE_OFFSET = 4
# struct BattleScripting gBattleScripting (include/battle.h)
SCRIPTING_DRAW_LVLUP_STATE = 0x1E   # u8 drawlvlupboxState
SCRIPTING_LEARN_MOVE_STATE = 0x1F   # u8 learnMoveState
# gBattleCommunication indices (include/constants/battle_script_commands.h)
COMM_MULTIUSE_STATE = 0
COMM_CURSOR_POSITION = 1
# Battle script opcodes that read keys (gBattleScriptingCommandsTable, src/battle_script_commands.c)
OP_YESNOBOX_LEARN_MOVE = 0x5A       # yesnoboxlearnmove: input while learnMoveState == 1
OP_YESNOBOX_STOP_LEARNING = 0x5B    # yesnoboxstoplearningmove: input while learnMoveState == 1
OP_YESNOBOX = 0x67                  # yesnobox: input while gBattleCommunication[0] == 1
OP_DRAW_LVLUP_BOX = 0x6C            # drawlvlupbox: any key while drawlvlupboxState is 6 or 8
OP_GIVE_CAUGHT_MON_NICK = 0xF3      # trygivecaughtmonnick: input while gBattleCommunication[0] == 1
LVLUP_BOX_WAIT_STATES = (6, 8)
LVLUP_BOX_PAGE1 = 6                 # drawlvlupboxState 6: the gains (DrawLevelUpWindow1); 8: the new totals
# The level-up box: gBattleResources->beforeLvlUp (struct BattleResources +0x10, include/battle.h)
# points to struct StatsArray {u16 stats[6]} in GetMonLevelUpWindowStats order (src/pokemon_special_anim.c):
# max HP, attack, defense, speed, sp. atk, sp. def; the box lists them in LVLUP_BOX_ORDER.
BATTLE_RESOURCES_BEFORE_LVLUP = 0x10
BATTLE_STRUCT_EXP_GETTER = 0x10     # struct BattleStruct: u8 expGetterMonId
LVLUP_BOX_ORDER = ((0, "MAX. HP"), (1, "ATTACK"), (2, "DEFENSE"), (4, "SP. ATK"), (5, "SP. DEF"), (3, "SPEED"))
POKEMON_MAX_HP_STATS = 0x58         # struct Pokemon: u16 maxHP, attack, defense, speed, spAttack, spDefense

# struct ListMenu (include/list_menu.h), kept in the data[] of its ListMenuDummyTask
# (src/list_menu.c: ``struct ListMenu *list = (void *)gTasks[listTaskId].data``)
LIST_ITEMS = 0x00               # template.items: const struct ListMenuItem *
LIST_TOTAL = 0x0C               # u16 template.totalItems
LIST_MAX_SHOWED = 0x0E          # u16 template.maxShowed
LIST_SCROLL = 0x18              # u16 cursorPos: the item shown in the top row (ListMenuGetScrollAndRow)
LIST_ROW = 0x1A                 # u16 itemsAbove: the row the cursor is on
LIST_ITEM_SIZE = 8              # struct ListMenuItem: const u8 *label; u32 index
LIST_HEADER = -3                # LIST_HEADER: a heading of a list, which the cursor skips
LIST_CANCEL_INDEX = -2          # LIST_CANCEL: the index of a list's CANCEL entry
MAX_LIST_ITEMS = 512            # the national Pokédex list is the longest
# struct MenuAction (include/menu.h): const u8 *text; union func; 8 bytes
MENU_ACTION_SIZE = 8
# struct MultichoiceListStruct (src/script_menu.c): const struct MenuAction *list; u8 count; 8 bytes
MULTICHOICE_LIST_SIZE = 8
MULTICHOICE_ID = 7              # Task_MultichoiceMenu_HandleInput: tMultichoiceId = data[7]
# struct PartyMenuInternal (src/party_menu.c)
PARTY_INTERNAL_ACTIONS = 0x0F   # u8 actions[8] (after task, exitCallback, a u32 bitfield, windowId[3])
PARTY_INTERNAL_NUM_ACTIONS = 0x17   # u8 numActions
# sCursorOptions (src/data/party_menu.h): struct {const u8 *text; TaskFunc func;}, 8 bytes
CURSOR_OPTION_SIZE = 8
# struct BagStruct gBagMenuState (include/item_menu.h)
BAG_STATE_LOCATION = 0x04       # u8 location (ITEMMENULOCATION_*, include/constants/item_menu.h)
BAG_LOCATION_FIELD = 0          # ITEMMENULOCATION_FIELD
BAG_LOCATION_ITEM_PC = 3        # ITEMMENULOCATION_ITEMPC: the PC's DEPOSIT ITEM
BAG_LOCATIONS_NO_SWITCH = (3, 6)    # ITEMMENULOCATION_ITEMPC, ITEMMENULOCATION_OLD_MAN: no pocket switching
BAG_STATE_POCKET = 0x06         # u16 pocket: 0 ITEMS, 1 KEY ITEMS, 2 POKé BALLS
BAG_POCKET_NAMES = ("ITEMS", "KEY ITEMS", "POKé BALLS")   # sPocketNames (src/strings.c)
BAG_POCKET_KEY_ITEMS = 1        # POCKET_KEY_ITEMS - 1
BAG_POCKET_COUNT = 3            # the bag screen's pockets (the TM Case and Berry Pouch are their own screens)
BAG_TASK_COUNT = 8              # bag task data[8]: the quantity being tossed or sold (src/item_menu.c)
BAG_TASK_MAX = 2                # bag task data[2]: the most that can be tossed or sold (the quantity owned)
# struct BagMenuAlloc (src/item_menu.c)
BAG_ITEM_ORIGINAL_LOCATION = 0x04   # u8 itemOriginalLocation: the slot being moved (SELECT), 0xFF otherwise
# struct ShopData sShopData (src/shop.c)
SHOP_ITEM_PRICE = 0x08          # u32 itemPrice: price of the quantity chosen
SHOP_MAX_QUANTITY = 0x14        # u16 maxQuantity: what the money buys, at most 99 (Task_BuyHowManyDialogueInit)
SHOP_ITEM_COUNT = 1             # shop task: tItemCount = data[1]
SHOP_ITEM_ID = 5                # shop task: tItemId = data[5]
# struct Item gItems[] (include/item.h), 44 bytes
ITEM_SIZE = 44
ITEM_PRICE = 0x10               # u16 price
ITEM_DESCRIPTION = 0x14         # const u8 *description (ItemId_GetDescription)
ITEM_IMPORTANCE = 0x18          # u8 importance: 1 for key items and HMs
ITEM_POCKET = 0x1A              # u8 pocket: POCKET_* (include/constants/global.h)
POCKET_TM_CASE = 4              # POCKET_TM_CASE: a TM or HM
ITEM_PP_UP, ITEM_PP_MAX = 69, 71   # include/constants/items.h: "Boost PP of which?" (WP2.27)
ITEM_TM01 = 289                 # ITEM_TM01_FOCUS_PUNCH (include/constants/items.h): sTMHMMoves[item - ITEM_TM01]
TMHM_COUNT = 58                 # NUM_TECHNICAL_MACHINES + NUM_HIDDEN_MACHINES (sTMHMMoves is 0x74 bytes)
DESCRIPTION_READ = 160          # bytes read for an item description (longest in the ROM: 108)
# struct NamingScreenData (src/naming_screen.c)
NAMING_TEXT = 0x1800            # u8 textBuffer[0x10]: the name typed so far
NAMING_STATE = 0x1E10           # u8 state: STATE_HANDLE_INPUT (2) takes keys
NAMING_PAGE = 0x1E22            # u8 currentPage: KBPAGE_SYMBOLS, KBPAGE_LETTERS_UPPER, KBPAGE_LETTERS_LOWER
NAMING_CURSOR_SPRITE = 0x1E23   # u8 cursorSpriteId: gSprites[id].data[0], data[1] are the cursor's x, y
NAMING_TEMPLATE = 0x1E28        # const struct NamingScreenTemplate *template
NAMING_TEMPLATE_NUM = 0x1E2C    # u8 templateNum: NAMING_SCREEN_* (include/naming_screen.h)
NAMING_MON_TEMPLATES = (2, 3)   # NAMING_SCREEN_CAUGHT_MON, NAMING_SCREEN_NICKNAME: title follows the species name
NAMING_PLAYER = 0               # NAMING_SCREEN_PLAYER (include/naming_screen.h)
NAMING_RIVAL = 4                # NAMING_SCREEN_RIVAL
NAMING_SPECIES = 0x1E34         # u16 monSpecies
NAMING_STATE_HANDLE_INPUT = 2
NAMING_INPUT_ENABLED = 1        # Task_HandleInput: tState = data[0], INPUT_STATE_ENABLED
# struct NamingScreenTemplate: u8 copyExistingString, maxChars, iconFunction, addGenderIcon,
# initialPage; const u8 *title (aligned to +8)
NAMING_TEMPLATE_MAX_CHARS = 0x01
NAMING_TEMPLATE_TITLE = 0x08
# KBPAGE_* -> KEYBOARD_* (sPageToKeyboardId) and the page names on the swap button
NAMING_PAGE_KEYBOARD = (2, 1, 0)
NAMING_PAGE_NAMES = ("others", "UPPER", "lower")
NAMING_KEYBOARD_COLUMNS = 8     # sKeyboardChars is u8[3][4][8]
NAMING_KEYBOARD_ROWS = 4
NAMING_BUTTONS = ("page", "BACK", "OK")   # BUTTON_PAGE, BUTTON_BACK, BUTTON_OK (cursor y in the button column)
# struct PokedexScreenData (src/pokedex_screen.c)
DEX_STATE = 0x01                # u8 state
DEX_SPECIES = 0x5A              # u16 dexSpecies: the species whose page is shown
DEX_REGISTER_WAIT = 11          # Task_DexScreen_RegisterMonToPokedex: state 11 waits for A or B
# The Pokédex's screens (src/pokedex_screen.c): the task running and the states that read keys
# (CategorySubmenu: 5 a habitat's page, 17 a species' entry, 23 its area map)
DEX_INPUT_STATES = (("Task_PokedexScreen", (6,)), ("Task_DexScreen_NumericalOrder", (6,)),
                    ("Task_DexScreen_CharacteristicOrder", (6,)), ("Task_DexScreen_CategorySubmenu", (5, 17, 23)),
                    ("Task_DexScreen_ShowMonPage", (5, 9)))
DEX_AREA_STATES = (9, 23)       # ShowMonPage and CategorySubmenu: the AREA page waits for a key
DEX_UNSEEN = "-----"            # gText_5Dashes
DEX_NEW_KEYS = "A: NEXT."
DEX_LIST_KEYS = "LEFT and RIGHT move 9 entries. A opens the page of the Pokémon under the cursor, if you have seen it. B goes back."
DEX_LIST_CHOOSE = ("LEFT and RIGHT move 9 entries. B goes back. A Pokémon you have seen can be chosen by its name, also one "
                   "further up or down this list.")
DEX_HABITAT_KEYS = ("LEFT and RIGHT pick, and at the ends turn the page (past the first or the last page the habitat "
                    "closes). A: CHECK. B: CANCEL.")
# struct Sprite (include/sprite.h), 0x44 bytes; s16 data[8] at +0x2E
SPRITE_SIZE = 0x44
SPRITE_DATA = 0x2E
# struct PokemonSummaryScreenData (more fields; see SUMMARY_STATE above)
SUMMARY_MODE = 0x3208           # u8 mode: PSS_MODE_* (include/pokemon_summary_screen.h)
SUMMARY_PAGE = 0x3214           # u8 curPageIndex: PSS_PAGE_INFO, SKILLS, MOVES, MOVES_INFO
SUMMARY_MOVE_IDS = 0x3258       # u16 moveIds[5] ([4]: the move to learn). pret comments say 0x325A, but
                                # flipPagesBgHofs is an s16 at 0x324C, so moveTypes[5] starts at 0x324E
                                # and moveIds at 0x3258 (verified: the moves page shows these names)
SUMMARY_SWAPPING = 0x3268       # u8 isSwappingMoves: a move is picked up to change places (item 137)
SUMMARY_MON = 0x3290            # struct Pokemon currentMon
SUMMARY_PAGES = ("POKéMON INFO", "POKéMON SKILLS", "KNOWN MOVES", "KNOWN MOVES")
SUMMARY_FORGET_INPUT = 2        # Task_InputHandler_SelectOrForgetMove: selectMoveInputHandlerState 2 reads keys
# struct Pokemon stats (include/pokemon.h), after hp/maxHP
POKEMON_STATS = 0x5A            # u16 attack, defense, speed, spAttack, spDefense

# Start menu entries (enum in src/start_menu.c) and their labels (src/strings.c)
# --- The PC (WP2.16) ---
# The "Which PC should be accessed?" menu (CreatePCMenuWindow, src/script_menu.c) is a multichoice
# with no list (MULTICHOICE_NONE): its entries depend on three flags.
MULTICHOICE_NONE = 255
SCR_SPECIAL, SCR_WAITSTATE = 0x25, 0x27        # data/script_cmd_table.inc
FERRY_FIVE, FERRY_PLACES = 5, 8                # SEAGALLOP_FIVE_ISLAND; VERMILION CITY to SEVEN ISLAND
PC_FLAG_NOT_SOMEONES = "FLAG_SYS_NOT_SOMEONES_PC"   # BILL'S PC instead of SOMEONE'S PC
PC_FLAG_POKEDEX = "FLAG_SYS_POKEDEX_GET"            # PROF. OAK's PC
PC_FLAG_GAME_CLEAR = "FLAG_SYS_GAME_CLEAR"          # PROF. OAK's PC and HALL OF FAME
PLAYER_PC_TOP_COUNT_MAX = 4                         # sTopMenuItemCount is 3 in both callers
PLAYER_PC_MENU_SIZE = 3                             # sMenuActions_ItemPc, sItemPcSubmenuOptions
# Task_ItemPcMain's data (src/item_pc.c), kept when the task moves to its submenu and quantity steps
ITEM_PC_SLOT = 1                # data[1]: the PC slot chosen
ITEM_PC_MAX = 2                 # data[2]: its quantity, the most that can be withdrawn
ITEM_PC_COUNT = 8               # data[8]: the quantity being withdrawn
# Task_PCMainMenu (src/pokemon_storage_system_menu.c): tState data[0], tSelectedOption data[1], tInput data[2]
STORAGE_MENU_STATE, STORAGE_MENU_OPTION, STORAGE_MENU_INPUT = 0, 1, 2
STORAGE_MENU_LOADING, STORAGE_MENU_FADE_IN, STORAGE_MENU_INPUT_STATE, STORAGE_MENU_ERROR = 0, 1, 2, 3
STORAGE_OPTIONS = 5             # sMainMenuTexts: WITHDRAW, DEPOSIT, MOVE POKéMON, MOVE ITEMS, SEE YA!
STORAGE_OPTION_WITHDRAW = 0     # the error for WITHDRAW is "party full", for DEPOSIT "just one Pokémon"
STORAGE_MENU_TEXT_SIZE = 8      # struct {const u8 *text; const u8 *desc;}
# struct PokemonStorageSystemData *gStorage (include/pokemon_storage_system_internal.h)
STORAGE_STATE = 0x00            # u8 state: the running storage task's step
STORAGE_BOX_OPTION = 0x01       # u8 boxOption: which first-menu entry opened the boxes
STORAGE_YES_NO_STATE = 2        # Task_OnBPressed / Task_OnCloseBoxPressed: the yes/no box takes keys
# The box screen's steps (WP2.30; src/pokemon_storage_system_tasks.c): the task running and its ``state`` in which a
# message at the bottom waits for a key (JOY_NEW(A | B | DPAD)), and in which a yes/no box takes keys.
BOX_MESSAGE_STEPS = {
    "Task_PokeStorageMain": (3, 6), "Task_OnSelectedMon": (6,), "Task_WithdrawMon": (1,), "Task_DepositMenu": (4,),
    "Task_ReleaseMon": (4, 5, 9, 10, 12, 13), "Task_GiveMovingItemToMon": (3,), "Task_ItemToBag": (2, 3),
    "Task_SwitchSelectedItem": (3,), "Task_PrintCantStoreMail": (2,), "Task_CloseBoxWhileHoldingItem": (2,),
    "Task_OnBPressed": (1,), "Task_OnCloseBoxPressed": (1,),
}
BOX_YES_NO_STEPS = {"Task_ReleaseMon": 1, "Task_CloseBoxWhileHoldingItem": 1, "Task_OnBPressed": STORAGE_YES_NO_STATE,
                    "Task_OnCloseBoxPressed": STORAGE_YES_NO_STATE}
BOX_MENU_STEPS = {"Task_OnSelectedMon": (2,), "Task_HandleBoxOptions": (2,), "Task_HandleWallpapers": (2, 4)}
BOX_MARKS = ("circle", "square", "triangle", "heart")      # struct MonMarkingsMenu markingsArray, then OK and CANCEL
WHICH_BOX_KEYS = "LEFT and RIGHT change the box (they wrap around); A picks the one shown, B cancels."

START_MENU_LABELS = ("POKéDEX", "POKéMON", "BAG", None, "SAVE", "OPTION", "EXIT", "RETIRE", None)
START_MENU_PLAYER_ENTRIES = (3, 8)   # STARTMENU_PLAYER, STARTMENU_PLAYER2: the player's name
MAX_START_MENU_ITEMS = 9

# Option menu labels (src/option_menu.c, src/strings.c), in MENUITEM_* order
OPTION_ITEMS = (
    ("TEXT SPEED", ("SLOW", "MID", "FAST")),
    ("BATTLE SCENE", ("ON", "OFF")),
    ("BATTLE STYLE", ("SHIFT", "SET")),
    ("SOUND", ("MONO", "STEREO")),
    ("BUTTON MODE", ("HELP", "LR", "L=A")),
    ("FRAME", None),                  # TYPE 1..10
    ("CANCEL", None),
)

BATTLE_ACTIONS = ("FIGHT", "BAG", "POKéMON", "RUN")  # gActionSelectionCursor 0..3 (gText_BattleMenu)
SAFARI_ACTIONS = ("BALL", "BAIT", "ROCK", "RUN")     # gText_SafariZoneMenu (battle_controller_safari.c)
# Both are drawn as two rows of two ({CLEAR_TO 56} between the columns): cursor 0 1 / 2 3. The move
# menu has the same shape (MoveSelectionCreateCursorAt: bit 0 the column, bit 1 the row).
# struct BattleMove gBattleMoves[] (include/pokemon.h; 12 bytes in the ROM): u8 effect, power, type
# gBattleTypeFlags (include/constants/battle.h)
BATTLE_TYPE_OLD_MAN_TUTORIAL = 1 << 9
BATTLE_TYPE_POKEDUDE = 1 << 16
DEMONSTRATION_TYPES = BATTLE_TYPE_OLD_MAN_TUTORIAL | BATTLE_TYPE_POKEDUDE
# struct BattlePokemon gBattleMons[4] (include/battle.h): u16 moves[4] at +0x0C
BATTLE_MON_SIZE = 0x58
BATTLE_MON_MOVES = 0x0C
BATTLE_MON_PP = 0x24            # u8 pp[4]
STRUGGLE_LINE = "every move has 0 PP: FIGHT uses STRUGGLE at once, with no move list"
"""The action menu's line in place of "FIGHT opens the move list with the cursor on X" when every move the battler
knows has 0 PP (``AreAllMovesUnusable``: the game runs ``BattleScript_NoMovesLeft`` and Struggle, WP7.66)."""
BATTLE_MOVE_SIZE = 12
BATTLE_MOVE_TYPE = 0x02
BATTLE_MOVE_COUNT = 355
TYPE_NAME_SIZE = 7              # gTypeNames[NUMBER_OF_MON_TYPES][TYPE_NAME_LENGTH + 1]

# Constant messages the party menu prints from ROM (src/party_menu.c, DisplayPartyMenuMessage).
ROM_MESSAGES = ("gText_WontHaveEffect", "gText_CantBeUsedOnPkmn", "gText_CantUseUntilNewBadge",
                "gText_WhichMoveToForget",
                # WP2.30, the rod's texts (Fishing10, 12 and 13 in src/field_player_avatar.c). They lie one after the
                # other in the ROM, the last first here: a printer that has drawn nothing yet points at its own start,
                # which is also the end of the string before
                "gText_ItGotAway", "gText_NotEvenANibble", "gText_PokemonOnHook")
# How UP and DOWN move in the party menu (UpdatePartySelectionSingleLayout, src/party_menu.c):
# slot by slot (the first Pokémon is on the left, the others down the right column), then
# CANCEL, and from CANCEL back to the first. Said once under the list: it is not visible.
PARTY_MENU_KEYS = ("UP and DOWN go through the list in order and wrap around: "
                   "the one on the left, the right column from the top, then CANCEL.")

# Map-to-map and field-return callbacks: the screen is changing, nothing takes input.
_TRANSITION_CB2 = (
    "CB2_LoadMap", "CB2_LoadMap2", "CB2_NewGame", "CB2_WhiteOut", "CB2_ReturnToField",
    "CB2_ReturnToFieldLocal", "CB2_ReturnToFieldWithOpenMenu", "CB2_ReturnToFieldContinueScript",
    "CB2_ReturnToFieldContinueScriptPlayMapMusic", "CB2_ContinueSavedGame",
    "CB2_PartyMenuFromStartMenu", "CB2_BagMenuFromStartMenu", "CB2_OptionsMenuFromStartMenu",
    "CB2_OptionMenu", "CB2_InitPartyMenu", "CB2_DoChangeMap", "CB2_OpenBagMenu", "CB2_InitTrainerCard",
    "CB2_ShowPokemonSummaryScreen", "CB2_SetUpPSS", "CB2_ReturnToPartyMenuFromSummaryScreen",
    "CB2_InitBuyMenu", "CB2_GoToSellMenu", "CB2_OpenPokedexFromStartMenu", "CB2_ClosePokedex",
    "CB2_LoadNamingScreen", "ChangePokemonNickname_CB", "ItemPc_RunSetup", "CB2_ExitPokeStorage",
    "CB2_ReturnFromNamingScreen",
)
# Bag tasks that only run for a few frames between two input states (src/item_menu.c).
_BAG_BUSY_TASKS = (
    "Task_ItemContextMenuByLocation", "Task_ItemContext_FieldOrBattle", "Task_AnimateSwitchPockets",
    "Task_SellItem_Yes", "Task_FinalizeSaleToShop", "Task_TossItem_Yes", "Task_ItemMenuAction_BattleUse",
    "Task_TossItem_No", "Task_SellItem_No", "Task_ConfirmTossItems", "Task_ItemMenuAction_Toss",
    "Task_ItemMenuAction_Cancel", "Task_ReturnToBagFromContextMenu", "Task_RedrawArrowsAndReturnToBagMenuSelect",
    "Task_PrintSaleConfirmationText", "Task_ShowSellYesNoMenu", "Task_InitSaleQuantitySelectInterface",
    "Task_ItemContext_Sell", "Task_ItemContext_Deposit",
    # WP7.74: the Poké Flute used from the bag plays its fanfare before "... woke up!"; the bag read "bag with no known
    # input task" (unknown), the quiet rule ended the settle, and three turns went by (Terra T9144 to T9146)
    "Task_PlayPokeFlute", "Task_DisplayPokeFluteMessage",
)
# The PC's tasks and screens (src/player_pc.c, src/item_pc.c, src/pc_screen_effect.c,
# src/pokemon_storage_system_menu.c, src/pokemon_storage_system_tasks.c).
_PC_NAMES = (
    "Task_TopMenuHandleInput_PlayerPc", "Task_DrawPlayerPcTopMenu", "Task_TopMenu_ItemStorageSubmenu_HandleInput",
    "Task_ReturnToItemStorageSubmenu", "Task_WithdrawItem_WaitFadeAndGoToItemStorage",
    "Task_DepositItem_WaitFadeAndGoToBag", "CB2_ReturnFromDepositMenu", "ItemPc_MainCB", "Task_ItemPcMain",
    "Task_ItemPcMoveItemModeRun",
    "Task_ItemPcSubmenuInit", "Task_ItemPcSubmenuRun", "Task_ItemPcHandleWithdrawMultiple",
    "Task_ItemPcWaitButtonAndFinishWithdrawMultiple", "Task_ItemPcWaitButtonWithdrawMultipleFailed",
    "gTask_ItemPcWaitButtonAndExitSubmenu", "Task_ItemPcTurnOff1", "Task_ItemPcTurnOff2",
    "Task_PCScreenEffect_TurnOn", "Task_PCScreenEffect_TurnOff", "Task_ItemContext_Deposit",
    "Task_SelectQuantityToDeposit", "Task_PCMainMenu", "CB2_PokeStorage", "Task_PokeStorageMain",
    "Task_OnBPressed", "Task_OnCloseBoxPressed",
)
# WP2.30: the PC's box screens
_WP230_NAMES = (
    "Task_OnSelectedMon", "Task_WithdrawMon", "Task_DepositMenu", "Task_ReleaseMon", "Task_ShowMarkMenu",
    "Task_GiveMovingItemToMon", "Task_ItemToBag", "Task_SwitchSelectedItem", "Task_ShowItemInfo",
    "Task_CloseBoxWhileHoldingItem", "Task_PrintCantStoreMail", "Task_HandleBoxOptions", "Task_HandleWallpapers",
    "Task_JumpBox", "CB2_EggHatch_0", "CB2_EggHatch_1",
)
# WP2.29: Rare Candy's level-up boxes in the party menu, the Berry Pouch, the in-game trade
_WP229_NAMES = (
    "Task_DisplayLevelUpStatsPg1", "Task_DisplayLevelUpStatsPg2", "Task_TryLearnNewMoves",
    "CB2_BerryPouchIdle", "CB2_InitBerryPouch", "Task_BerryPouchMain", "Task_NormalContextMenu",
    "Task_NormalContextMenu_HandleInput", "Task_BerryPouchFadeToExitCallback", "Task_Toss_SelectMultiple",
    "Task_WaitButtonThenTossBerries", "Task_Sell_SelectMultiple", "Task_SellBerries_WaitButton",
    "Task_WaitButtonBeforeDialogueWindowDestruction", "CB2_InitInGameTrade", "CB2_InGameTrade",
)
# The TM Case, the party menu's move-teaching questions and the item scene (WP2.20)
_TM_NAMES = (
    "CB2_TMCaseIdle", "CB2_SetUpTMCaseUI_Blocking", "Task_TMCase_HandleListInput", "Task_SelectedTMHM_Field",
    "Task_TMCase_ContextMenu", "Task_FadeOutAndCloseTMCase", "Task_TMCase_WaitButtonAfterError",
    "Task_HandleReplaceMoveYesNoInput", "Task_HandleStopLearningMoveYesNoInput",
    "Task_HandleSwitchItemsYesNoInput", "Task_HandleSwitchItemsFromBagYesNoInput",     # WP7.74
    "CB2_PSA", "Task_UseItem_Normal", "Task_ForgetMove", "Task_UseTM_NoForget", "Task_MachineSet",
    "Task_EvoStone_CantEvolve", "Task_PSA_CleanUp", "Task_SetSacredAshCB", "Task_DoLearnedMoveFanfareAfterText",
    "Task_LearnNextMoveOrClosePartyMenu", "Task_Fanfare", "Task_TMCase_QuantitySelect", "Task_AfterSale_ReturnToList",
)
# Callbacks that run for a frame or two between the party menu, the summary, the item scene and
# the TM Case while a TM is taught (src/party_menu.c): the screen is changing.
_ITEM_USE_CB2 = (
    "CB2_ShowPartyMenuForItemUse", "CB2_ReturnToTMCaseMenu", "CB2_UseTMHMAfterForgettingMove", "CB2_UseItem",
    "CB2_ReturnToPartyMenuWhileLearningMove", "CB2_DoUseItemAnim",
)
# Field tasks that run a warp or a return to the field (src/field_fadetransition.c,
# src/field_screen_effect.c); the player has no control while one runs.
_WARP_TASKS = (
    "Task_ExitDoor", "Task_ExitNonAnimDoor", "Task_ExitNonDoor", "Task_TeleportWarpIn",
    "Task_Teleport2Warp", "Task_TeleportWarp", "Task_DoorWarp", "Task_StairWarp", "Task_ExitStairs",
    "Task_WaitFadeAndCreateStartMenuTask", "Task_ContinueScript",
    "Task_BarnDoorWipe", "Task_RushInjuredPokemonToCenter",
    # The field white-out (EventScript_FieldWhiteOutFade, data/scripts/white_out.inc) waits for the
    # music to fade before the screen goes dark: about a second in which nothing changes, which the
    # quiet rule took for a screen waiting for input (H T340, T483: "a screen the harness cannot read").
    "Task_EnableScriptAfterMusicFade",
)
# Main callbacks that only run while a battle starts, runs or ends.
_BATTLE_CB2 = (
    "CB2_InitBattle", "CB2_InitBattleInternal", "CB2_HandleStartBattle", "BattleMainCB2",
    "CB2_ReshowBattleScreenAfterMenu", "CB2_EndWildBattle", "CB2_EndScriptedWildBattle",
    "CB2_EndTrainerBattle", "CB2_EndMarowakBattle", "CB2_BagMenuFromBattle",
)
_ACTION_MENU_FUNCS = ("HandleInputChooseAction_Player", "HandleInputChooseAction_Safari",
                      "HandleInputChooseAction_OakOldMan")
# HandleInputChooseAction_Pokedude is a stub: the Pokedude's battle is played by the game.
_MOVE_MENU_FUNCS = ("HandleInputChooseMove", "OakOldManHandleInputChooseMove")

# The new-game intro (WP7.40; src/oak_speech.c): its main callback and the tasks that read keys.
_INTRO_NAMES = (
    "CB2_NewGameScene", "Task_ControlsGuide_HandleInput", "Task_PikachuIntro_HandleInput",
    "Task_OakSpeech_HandleGenderInput", "Task_OakSpeech_HandleRivalNameInput", "Task_OakSpeech_HandleConfirmNameInput",
)

# Names worth showing in debug when they appear as a task, callback or controller.
_DEBUG_NAMES = (
    _TRANSITION_CB2 + _BATTLE_CB2 + _ACTION_MENU_FUNCS + _MOVE_MENU_FUNCS + _WARP_TASKS + ("HandleMoveSwitching",) + (
        "CB1_Overworld", "CB2_Overworld", "CB2_OverworldBasic", "CB2_UpdatePartyMenu", "CB2_BagMenuRun",
        "CB2_InitOptionMenu", "CB2_RunPokemonSummaryScreen", "CB2_TrainerCard", "CB2_PokedexScreen",
        "CB2_NamingScreen", "CB2_EvolutionSceneUpdate", "CB2_TitleScreenRun", "CB2_MainMenu",
        "CB2_InitTitleScreen", "CB2_InitMainMenu", "CB2_Intro", "Task_MainMenuHandleInput",     # WP7.75
        "HandleInputChooseAction_Pokedude", "HandleInputChooseTarget",
        "Task_BattleStart", "Task_BattleTransition", "Task_StartMenuHandleInput", "task50_startmenu",
        "Task_DrawFieldMessageBox", "Task_YesNoMenu_HandleInput", "Task_MultichoiceMenu_HandleInput",
        "Hask_MultichoiceGridMenu_HandleInput", "Task_MapNamePopup", "Task_OptionMenu", "Task_HandleChooseMonInput",
        "Task_HandleSelectionMenuInput", "Task_BagMenu_HandleInput", "Task_FieldItemContextMenuHandleInput",
        "Task_AnimateWin0v", "Task_SafariZoneRanOutOfBalls", "Task_TrainerCard", "WaitForAorBPress", "IsFieldMessageBoxHidden", "WaitForMovementFinish",
        "StartCB_HandleInput", "StartCB_Save1", "StartCB_Save2", "StartMenuSaveCallback",
        "StartMenuPokemonCallback", "StartMenuBagCallback", "StartMenuPlayerCallback",
        "StartMenuOptionCallback", "StartMenuExitCallback", "Task_ClosePartyMenuAndSetCB2",
        "Task_ItemMenu_WaitFadeAndSwitchToExitCallback", "SaveDialogCB_AskSaveHandleInput",
        "SaveDialogCB_PrintAskSaveText", "Task_InputHandler_Info", "Task_PokeSum_FlipPages",
        "Task_PokeSum_SwitchDisplayedPokemon", "Task_HandleInput_SelectMove", "Task_FlipPages_FromInfo", "FieldCB_SafariZoneRanOutOfBalls",
        "SaveDialogCB_AskOverwriteOrReplacePreviousFileHandleInput",
        "ListMenuDummyTask", "Task_ContinueTaskAfterMessagePrints", "Task_CallYesOrNoCallback",
        "Task_InputHandler_SelectOrForgetMove", "Task_MoveItemInPocket_HandleInput", "Task_SelectQuantityToToss",
        "Task_SelectQuantityToSell", "Task_WaitPressAB_AfterSell", "Task_ShopMenu", "Task_BuyMenu",
        "Task_BuyHowManyDialogueHandleInput", "Task_ReturnToItemListAfterItemPurchase", "CB2_BuyMenu",
        "Task_NamingScreen", "Task_HandleInput", "Task_UpdateButtonFlash", "Task_DexScreen_RegisterMonToPokedex",
        "Task_WaitAB_RedrawAndReturnToBag", "Task_PokedexScreen", "Task_DexScreen_NumericalOrder",
        "Task_DexScreen_CharacteristicOrder", "Task_DexScreen_CategorySubmenu", "Task_DexScreen_ShowMonPage",
        "Task_ShowAreaMarkers",
        "Task_RunTrainerSeeFuncList", "Task_RevealTrainer_RunTrainerSeeFuncList", "Task_PrintAndWaitForText",
        "Task_EvolutionScene", "CB2_RegionMap", "Task_RegionMap", "Task_FlyMap", "Task_ListMenuHandleInput",
        "CB2_EasyChatScreen", "Task_InitEasyChat", "Task_RunEasyChat",
        "Task_HandleRestoreWhichMoveInput", "Task_FieldMoveExitAreaYesNo", "Task_HandleFieldMoveExitAreaYesNoInput",
        "Task_CancelAfterAorBPress",
        "Task_BattleUse_StatBooster_WaitButton_ReturnToBattle", "Task_WaitAButtonAndCloseContextMenu",
        "CB2_SetUpSeagallopScene", "MainCB2_SeaGallop",     # WP7.74
        "CB2_Credits", "CB2_HofIdle", "CB2_DoHallOfFameScreen", "CB2_DoHallOfFameScreenDontSaveData",   # WP7.88
        "Task_Hof_ExitOnKeyPressed",
    ) + _INTRO_NAMES + _PC_NAMES + _BAG_BUSY_TASKS + _TM_NAMES + _ITEM_USE_CB2 + _WP229_NAMES
    + _WP230_NAMES)


class _Addr:
    """Addresses for one profile, looked up once. Function pointers carry the Thumb bit."""

    def __init__(self, profile):
        sym = profile.symbol
        self.main = sym("gMain")
        self.tasks = sym("gTasks")
        self.printers = sym("sTextPrinters")
        self.text_flags = sym("gTextFlags")
        self.fade = sym("gPaletteFade")
        self.lock = sym("sLockFieldControls")
        self.ctx_status = sym("sGlobalScriptContextStatus")
        self.ctx = sym("sGlobalScriptContext")
        self.avatar = sym("gPlayerAvatar")
        self.objects = sym("gObjectEvents")
        self.string_var4 = (sym("gStringVar4"), profile.symbol_size("gStringVar4"))
        # gDisplayedStringBattle is 300 bytes, but a long text runs on past it (over gBattleTextBuff1 to 3
        # and sFlickerArray) and the printer reads it all: Brock's speech after his battle (6 boxes, 372
        # bytes) read as "a message the harness cannot read" (WP2.17, H T453). The span reaches
        # gBattleTypeFlags, the first variable after it whose loss would end the battle.
        string_battle = sym("gDisplayedStringBattle")
        self.battle_string = (string_battle, profile.symbol_size("gDisplayedStringBattle"))
        self.battle_string_span = (string_battle, sym("gBattleTypeFlags") - string_battle)
        self.controllers = sym("gBattlerControllerFuncs")
        self.battlers_count = sym("gBattlersCount")
        self.action_cursor = sym("gActionSelectionCursor")
        self.move_cursor = sym("gMoveSelectionCursor")
        self.multi_cursor = sym("gMultiUsePlayerCursor")
        self.battle_buffer_a = sym("gBattleBufferA")
        self.script_instr = sym("gBattlescriptCurrInstr")
        self.battle_comm = sym("gBattleCommunication")
        self.battle_scripting = sym("gBattleScripting")
        self.start_cb = sym("sStartMenuCallback")
        self.start_cursor = sym("sStartMenuCursorPos")
        self.start_count = sym("sNumStartMenuItems")
        self.start_order = sym("sStartMenuOrder")
        self.save_cb = sym("sSaveDialogCB")
        self.menu = sym("sMenu_Menu")
        self.yes_no_window = sym("sYesNoWindowId")
        self.multichoice_delay = sym("sScriptMenuDelay")
        self.option_ptr = sym("sOptionMenuPtr")
        self.party_menu = sym("gPartyMenu")
        self.party = sym("gPlayerParty")
        self.party_count = sym("gPlayerPartyCount")
        self.save_block2_ptr = sym("gSaveBlock2Ptr")
        self.save_block1_ptr = sym("gSaveBlock1Ptr")
        self.map_header = sym("gMapHeader")
        self.special_vars = sym("gSpecialVars")
        self.field_callback = sym("gFieldCallback")
        self.trainer_card_ptr = sym("sTrainerCardDataPtr")
        self.region_map_ptr = sym("sRegionMap")
        self.map_cursor_ptr = sym("sMapCursor")
        self.fly_map_ptr = sym("sFlyMap")                                    # WP2.28
        self.region_sections = tuple(sym(n) for n in REGION_SECTION_TABLES)
        self.map_names = sym("sMapNames")
        self.summary_ptr = sym("sMonSummaryScreen")
        self.summary_move_cursor = sym("sMoveSelectionCursorPos")
        self.summary_swap_cursor = sym("sMoveSwapCursorPos")
        self.message_window = sym("sMessageWindowId")
        self.multichoice_lists = sym("sMultichoiceLists")
        self.multichoice_count = (profile.symbol_size("sMultichoiceLists") or 0) // MULTICHOICE_LIST_SIZE
        self.party_internal_ptr = sym("sPartyMenuInternal")
        self.text_move_to_where = sym("gText_MoveToWhere")
        self.text_restore_which_move = sym("gText_RestoreWhichMove")      # WP2.27
        self.text_boost_pp = sym("gText_BoostPp")
        # WP7.61: DisplayPartyMenuStdMessage's messages for a field move that cannot be used (sActionStringTable)
        self.field_move_refusals = tuple(sym(n) for n in (
            "gText_NothingToCut", "gText_CantSurfHere", "gText_AlreadySurfing", "gText_CurrentIsTooFast",
            "gText_EnjoyCycling", "gText_InUseAlready_PM", "gText_CantUseHere"))
        self.cursor_options = sym("sCursorOptions")
        self.bag_state = sym("gBagMenuState")
        self.bag_display_ptr = sym("sBagMenuDisplay")
        self.pocket_names = sym("sPocketNames")
        self.context_items_ptr = sym("sContextMenuItemsPtr")
        self.context_count = sym("sContextMenuNumItems")
        self.context_actions = sym("sItemMenuContextActions")
        self.item_id_var = sym("gSpecialVar_ItemId")
        self.shop_data = sym("sShopData")
        self.shop_actions = sym("sShopMenuActions_BuySellQuit")
        self.items = sym("gItems")
        self.text_certainly_how_many = sym("gText_Var1CertainlyHowMany")
        self.text_here_you_go = sym("gText_HereYouGoThankYou")
        self.text_quit_shopping = sym("gText_QuitShopping")
        self.text_close_bag = sym("gText_CloseBag")
        self.text_return_to_pc = sym("gText_ReturnToPC")
        self.tmhm_moves = sym("sTMHMMoves")
        self.text_how_many_sell = sym("gText_HowManyWouldYouLikeToSell")
        self.text_turned_over = sym("gText_TurnedOverItemsWorthYen")
        self.text_toss_how_many = sym("gText_TossOutHowManyStrVar1s")
        self.text_throw_away = sym("gText_ThrowAwayStrVar2OfThisItemQM")
        self.text_threw_away = sym("gText_ThrewAwayStrVar2StrVar1s")
        self.naming_ptr = sym("sNamingScreen")
        self.keyboard_chars = sym("sKeyboardChars")
        self.page_columns = sym("sPageColumnCounts")
        self.sprites = sym("gSprites")
        self.pokedex_ptr = sym("sPokedexScreenData")
        self.battle_resources_ptr = sym("gBattleResources")
        self.battle_struct_ptr = sym("gBattleStruct")
        self.battle_moves = sym("gBattleMoves")
        self.battle_mons = sym("gBattleMons")
        self.battler_positions = sym("gBattlerPositions")     # u8[4]: B_POSITION_* per battler (WP2.26)
        self.absent_flags = sym("gAbsentBattlerFlags")        # u8: bit per battler with nobody in its place
        # Messages printed straight from ROM (not through gStringVar4): a printer's currentChar
        # inside one of them gives the text (DisplayPartyMenuMessage with a constant string).
        self.rom_messages = [(sym(name), profile.symbol_size(name) or 0) for name in ROM_MESSAGES]
        self.battle_type_flags = sym("gBattleTypeFlags")
        self.type_names = sym("gTypeNames")
        self.move_descriptions = sym("gMoveDescriptionPointers")   # WP7.91: index move - 1
        # The PC (WP2.16)
        self.pc_script = (sym("EventScript_PCMainMenu"), sym("EventScript_ChoosePCMenu"))
        self.pc_texts = {name: sym(name) for name in (
            "Text_AccessWhichPC", "gText_SomeoneSPc", "gText_BillSPc", "gText_SPc", "gText_ProfOakSPc",
            "gText_HallOfFame_2", "gText_LogOff", "gText_WhatWouldYouLikeToDo", "gText_WithdrawItem",
            "gText_WithdrawHowMany", "gText_WithdrewQuantItem", "gText_NoMoreRoomInBag",
            "gText_DepositHowManyStrVars1", "gText_DepositedStrVar2StrVar1s", "gText_DepositItem",
            "gText_PartyFull", "gText_JustOnePkmn", "gText_ContinueBoxOperations", "gText_ExitFromBox")}
        self.pc_top_actions = sym("sMenuActions_TopMenu")
        self.pc_item_actions = sym("sMenuActions_ItemPc")
        self.pc_item_descriptions = sym("sItemStorageActionDescriptionPtrs")
        self.pc_item_order = sym("sItemOrder")
        self.pc_top_count = sym("sTopMenuItemCount")
        self.item_pc_submenu = sym("sItemPcSubmenuOptions")
        self.storage_menu_texts = sym("sMainMenuTexts")
        self.storage_ptr = sym("gStorage")
        self.specials = sym("gSpecials")                # WP2.30: the Seagallop harbours' list
        self.ferry_menu = sym("DrawSeagallopDestinationMenu")
        self.ferry_names = sym("sSeagallopDestStrings")
        self.text_other, self.text_exit = sym("gText_Other"), sym("gOtherText_Exit")
        self.choose_box_ptr = sym("sChooseBoxMenu")     # WP2.30
        # The TM Case and the item scene (WP2.20)
        self.tm_static = sym("sTMCaseStaticResources")
        self.tm_dynamic_ptr = sym("sTMCaseDynamicResources")
        self.tm_actions = sym("sTMCaseMenuActions")
        self.tmhm_learnsets = sym("sTMHMLearnsets")
        self.tm_texts = {name: sym(name) for name in (
            "gText_TMCase", "gText_Close", "gText_TMCaseWillBePutAway", "gText_Var1IsSelected", "gText_ThreeHyphens",
            "gText_TeachWhichPokemon", "gText_Able3", "gText_NotAble2", "gText_Learned",
            "gText_Counting_1", "gText_Counting_2And", "gText_Poof")}
        # The Easy Chat screen (WP2.24)
        self.ec_ptr = sym("sEasyChatScreen")
        self.ec_selection_ptr = sym("sEasyChatSelectionData")
        self.ec_templates = sym("sEasyChatScreenTemplates")
        self.ec_groups = sym("sEasyChatGroups")
        self.ec_group_names = sym("sEasyChatGroupNamePointers")
        self.ec_texts = {name: sym(name) for name in (
            "gText_QuitEditing", "gText_StopGivingPkmnMail", "gText_AllTextBeingEditedWill",
            "gText_BeDeletedThatOkay", "gText_ThreeQuestionMarks")}
        # WP2.29: Rare Candy's level-up boxes, the Berry Pouch, an HM that cannot be forgotten, the trade
        self.fanfare_counter = sym("sFanfareCounter")
        self.berry_options_ptr = sym("sBerryPouchMenuOptions")
        self.berry_num_options = sym("sBerryPouchMenuNumOptions")
        self.berry_actions = sym("sBerryPouchMenuActions")
        self.berry_texts = {name: sym(name) for name in ("gText_BerryPouch", "gText_TheBerryPouchWillBePutAway")}
        self.text_hm_cant_forget = sym("gText_PokeSum_HmMovesCantBeForgotten")
        self.trade_anim_ptr = sym("sTradeAnim")
        self.braille_wait = sym("EventScript_BrailleCursorWaitButton")
        self.egg_hatch_ptr = sym("sEggHatchData")                    # WP2.30
        self.psa_task_id = sym("sPSATaskId")
        self.message_next_task = sym("sMessageNextTask")
        # The new-game intro (WP7.40)
        self.oak_ptr = sym("sOakSpeechResources")
        self.intro_texts = {name: sym(name) for name in (
            "gControlsGuide_Text_Intro", "sControlsGuide_Pages2And3_Strings", "sPikachuIntro_Strings",
            "sMaleNameChoices", "sFemaleNameChoices", "sRivalNameChoices", "gOtherText_NewName", "gText_Boy",
            "gText_Girl", "gText_Controls", "gText_ABUTTONNext", "gText_ABUTTONNext_BBUTTONBack")}
        self.main_menu_texts = {name: sym(name) for name in ("gText_NewGame", "gText_Continue", "gText_MysteryGift")}
        self.credits_ptr = sym("sCreditsMgr")                                 # WP7.88
        self.hof_tasks = (sym("Task_Hof_InitMonData") | 1, sym("Task_Hof_HandleExit") | 1)
        self.fn ={name: sym(name) | 1 for name in _DEBUG_NAMES}
        self.fn_names = {addr: name for name, addr in self.fn.items()}

    def name(self, pointer: int) -> str:
        if pointer == 0:
            return "NULL"
        return self.fn_names.get(pointer, "0x%08X" % pointer)


@functools.lru_cache(maxsize=4)
def _addresses(profile) -> _Addr:
    return _Addr(profile)


# --- Raw reads -------------------------------------------------------------------------

@dataclass
class _Printer:
    index: int
    current: int
    state: int
    speed: int
    delay: int

    @property
    def waiting(self) -> bool:
        return self.state in PRINTER_WAITING_STATES


class _Signals:
    """Everything read from RAM for one decision, read once."""

    def __init__(self, bridge, profile, a: _Addr, want_menu: bool = False):
        self.bridge = bridge
        self.profile = profile
        self.extra_debug: dict[str, Any] = {}
        self.want_menu = want_menu      # build ``Menu`` too (read_mode(..., menu=True))
        self.menu: Menu | None = None   # the menu a text builder offered, attached by _state
        self.a = a
        cb1, cb2 = struct.unpack("<II", bridge.read_range(a.main, 8))
        self.cb1, self.cb2 = cb1, cb2
        self.in_battle = bool(bridge.read8(a.main + MAIN_FLAGS) & MAIN_IN_BATTLE_BIT)
        # The main loop (AgbMain, src/main.c) clears this flag in WaitForVBlank once a frame's
        # work is done. Still set when a frame ends means the loop is mid-iteration: RAM is
        # half-updated and the keys are not read until the iteration finishes (a lag frame).
        self.lagging = bool(bridge.read16(a.main + MAIN_INTR_CHECK) & INTR_FLAG_VBLANK)
        raw = bridge.read_range(a.tasks, TASK_SIZE * NUM_TASKS)
        self.tasks: dict[int, tuple[int, ...]] = {}   # func -> data[16] of the first active task running it
        self.task_raw: dict[int, bytes] = {}          # func -> the same data[16] as raw bytes
        self.task_funcs: list[int] = []
        for i in range(NUM_TASKS):
            t = raw[i * TASK_SIZE:(i + 1) * TASK_SIZE]
            func = struct.unpack_from("<I", t, TASK_FUNC)[0]
            if t[TASK_IS_ACTIVE]:
                self.task_funcs.append(func)
                self.tasks.setdefault(func, struct.unpack_from("<16h", t, TASK_DATA))
                self.task_raw.setdefault(func, bytes(t[TASK_DATA:TASK_DATA + 32]))
        raw = bridge.read_range(a.printers, PRINTER_SIZE * NUM_PRINTERS)
        self.printers: dict[int, _Printer] = {}       # active printers only
        self.printer0_current = struct.unpack_from("<I", raw, PRINTER_CURRENT_CHAR)[0]
        self.printer_current = [struct.unpack_from("<I", raw, i * PRINTER_SIZE + PRINTER_CURRENT_CHAR)[0]
                                for i in range(NUM_PRINTERS)]   # every printer's, active or not
        for i in range(NUM_PRINTERS):
            p = raw[i * PRINTER_SIZE:(i + 1) * PRINTER_SIZE]
            if p[PRINTER_ACTIVE]:
                self.printers[i] = _Printer(i, struct.unpack_from("<I", p, PRINTER_CURRENT_CHAR)[0],
                                            p[PRINTER_STATE], p[PRINTER_TEXT_SPEED], p[PRINTER_DELAY])
        self.auto_scroll = bool(bridge.read8(a.text_flags) & TEXT_FLAG_AUTO_SCROLL)
        self.fade = bool(bridge.read16(a.fade + FADE_WORD) & FADE_ACTIVE_BIT)
        self.locked = bool(bridge.read8(a.lock))
        self.ctx_status = bridge.read8(a.ctx_status)
        ctx = bridge.read_range(a.ctx, 8)
        self.ctx_mode = ctx[SCRIPT_CTX_MODE]
        self.ctx_native = struct.unpack_from("<I", ctx, SCRIPT_CTX_NATIVE)[0] if ctx[SCRIPT_CTX_MODE] == SCRIPT_MODE_NATIVE else 0
        av = bridge.read_range(a.avatar, 8)
        self.running_state = av[AVATAR_RUNNING_STATE]
        self.tile_transition = av[AVATAR_TILE_TRANSITION]
        obj = bridge.read_range(a.objects + min(av[AVATAR_OBJECT_EVENT_ID], NUM_OBJECT_EVENTS - 1) * OBJECT_EVENT_SIZE,
                                OBJECT_EVENT_SIZE)
        self.held_movement = bool(obj[OBJ_FLAGS0] & OBJ_HELD_ACTIVE_BIT) and not obj[OBJ_FLAGS0] & OBJ_HELD_FINISHED_BIT
        self.biking = bool(av[AVATAR_FLAGS] & AVATAR_FLAG_BIKE)
        self.player_behavior = obj[OBJ_CURRENT_BEHAVIOR]
        self.player_xy = struct.unpack_from("<hh", obj, OBJ_CURRENT_COORDS)
        self.facing = obj[OBJ_FACING] & 0x0F

    def has_task(self, name: str) -> bool:
        return self.a.fn[name] in self.tasks

    def task(self, name: str) -> tuple[int, ...] | None:
        return self.tasks.get(self.a.fn[name])

    def any_task(self, *names: str) -> str | None:
        """The first of ``names`` that runs as an active task, or None."""
        for name in names:
            if self.a.fn[name] in self.tasks:
                return name
        return None

    def is_(self, pointer: int, *names: str) -> bool:
        return any(pointer == self.a.fn[n] for n in names)

    @property
    def printing(self) -> list[_Printer]:
        """Active printers still drawing text (not waiting for a press)."""
        return [p for p in self.printers.values() if not p.waiting or self.auto_scroll]

    @property
    def waiting_printers(self) -> list[_Printer]:
        return [] if self.auto_scroll else [p for p in self.printers.values() if p.waiting]

    def debug(self) -> dict[str, Any]:
        n = self.a.name
        return {
            "callback1": n(self.cb1), "callback2": n(self.cb2), "in_battle": self.in_battle, "lag": self.lagging,
            "tasks": [n(f) for f in self.task_funcs],
            "printers": {p.index: {"state": p.state, "current": "0x%08X" % p.current} for p in self.printers.values()},
            "auto_scroll": self.auto_scroll, "fade": self.fade, "field_locked": self.locked,
            "script_status": self.ctx_status, "script_mode": self.ctx_mode, "script_native": n(self.ctx_native),
            "avatar": [self.running_state, self.tile_transition, int(self.held_movement)],
            "player": [self.player_xy[0] - MAP_OFFSET, self.player_xy[1] - MAP_OFFSET, self.facing],
        }


# --- Text ---------------------------------------------------------------------------------

def _scan_controls(data: bytes) -> list[tuple[int, int]]:
    """(position, byte) of every top-level 0xFA (scroll) and 0xFB (new page) in ``data``,
    skipping the argument bytes of control codes the way the text printer does."""
    found = []
    i, n = 0, len(data)
    while i < n:
        b = data[i]
        if b == gtext.EOS:
            break
        if b in (gtext.CHAR_SCROLL, gtext.CHAR_PAGE):
            found.append((i, b))
            i += 1
        elif b == 0xFC:   # EXT_CTRL_CODE_BEGIN <code> [args]
            code = data[i + 1] if i + 1 < n else 0
            i += 2 + gtext.EXT_CTRL_ARGS.get(code, 0)
        elif b in (0xFD, 0xF7, 0xF8, 0xF9):   # placeholder, dynamic, keypad icon, extra symbol: 1 argument
            i += 2
        else:
            i += 1
    return found


def visible_box_text(consumed: bytes, *, waiting: bool = False) -> str:
    """The text a two-line message box shows after the printer has consumed ``consumed``.

    A 0xFB page break clears the box; each 0xFA scroll pushes the top line out. While the
    printer waits at a page break or a scroll prompt (``waiting``), the byte it stopped on
    has not acted yet, so it is ignored.
    """
    consumed = bytes(consumed)
    controls = _scan_controls(consumed)
    if waiting and controls and controls[-1][0] == len(consumed) - 1:
        consumed = consumed[:-1]
        controls = controls[:-1]
    start = 0
    scrolls = 0
    for pos, byte in controls:
        if byte == gtext.CHAR_PAGE:
            start, scrolls = pos + 1, 0
        else:
            scrolls += 1
    lines = gtext.decode(consumed[start:]).split("\n")
    return "\n".join(lines[scrolls:]).strip("\n")


def _printer_text(sig: _Signals, current: int, *, finished: bool, waiting: bool) -> str | None:
    """Decode what a printer has drawn, if its string is in a buffer we know the start of.

    ``current`` is the printer's currentChar. A finished printer has stepped past the
    string's terminator.
    """
    for base, size in (sig.a.string_var4, sig.a.battle_string_span, *sig.a.rom_messages):
        if base <= current <= base + size:
            end = current - base - (1 if finished else 0)
            if end <= 0:
                return None
            return visible_box_text(sig.bridge.read_range(base, end), waiting=waiting) or None
    return None


def _field_message(sig: _Signals) -> tuple[str | None, bool]:
    """(text, printing) of the field message box (window 0, printer 0)."""
    p = sig.printers.get(0)
    if p is not None:
        return _printer_text(sig, p.current, finished=False, waiting=p.waiting), not p.waiting
    return _printer_text(sig, sig.printer0_current, finished=True, waiting=False), False


def _box_message_checked(sig: _Signals) -> str | None:
    """The field message box under a menu, trusting gStringVar4 only while printer 0 stopped
    just past the buffer's first terminator (menus reuse the buffer: the PC's menu writes
    "RED's PC" into it while the box still shows the earlier message)."""
    p = sig.printers.get(0)
    if p is not None:
        return _printer_text(sig, p.current, finished=False, waiting=p.waiting)
    base, size = sig.a.string_var4
    raw = sig.bridge.read_range(base, size)
    end = raw.find(bytes([gtext.EOS]))
    if end <= 0 or sig.printer0_current != base + end + 1:
        return None
    return visible_box_text(raw[:end]) or None


def _choices(labels: list[str], cursor: int) -> str:
    return "\n".join(("> " if i == cursor else "  ") + label for i, label in enumerate(labels))


def _offer(sig: "_Signals", choices, cursor: int | None, question: str | None = None, **kw) -> None:
    """Keep the menu a text builder just read, when a menu was asked for (``read_mode(...,
    menu=True)``). A cursor outside the entries is None."""
    if not sig.want_menu:
        return
    choices = tuple(c if isinstance(c, Choice) else Choice(c) for c in choices)
    if cursor is None or not 0 <= cursor < len(choices):
        cursor = None
    sig.menu = Menu(choices, cursor, question, **kw)


def _column(sig: "_Signals", labels: list[str], cursor: int, question: str | None = None, **kw) -> str:
    """``_choices``, offering the entries as a COLUMN menu."""
    _offer(sig, labels, cursor, question, **kw)
    return _choices(labels, cursor)


def grid(rows: list[list[str | None]], cursor: tuple[int, int] | None) -> str:
    """Menu entries laid out as the screen shows them: one line per screen row, the columns
    aligned (two spaces between them), ``> `` before the entry under the cursor (row, column)
    and two spaces before the others. None is a place where nothing is drawn. Every line
    starts with ``> `` or two spaces, as a one-column menu's do."""
    columns = max((len(r) for r in rows), default=0)
    widths = [max((len(r[c]) for r in rows if c < len(r) and r[c] is not None), default=0)
              for c in range(columns)]
    lines = []
    for i, row in enumerate(rows):
        cells = []
        for c in range(columns):
            label = row[c] if c < len(row) else None
            mark = "> " if cursor == (i, c) else "  "
            cells.append((mark + label if label is not None else "").ljust(2 + widths[c]))
        lines.append(("  ".join(cells)).rstrip() or "  ")
    return "\n".join(lines)


def _two_by_two(labels, cursor: int) -> str:
    """Four entries in two rows of two (the battle action and move menus): cursor bit 0 is the
    column, bit 1 the row."""
    return grid([list(labels[0:2]), list(labels[2:4])], (cursor >> 1, cursor & 1) if 0 <= cursor < 4 else None)


def _join(*parts: str | None) -> str | None:
    kept = [p for p in parts if p]
    return "\n".join(kept) if kept else None


def _menu_cursor(sig: _Signals) -> int:
    return struct.unpack("<b", sig.bridge.read_range(sig.a.menu + MENU_CURSOR_POS, 1))[0]


def _yes_no_open(sig: _Signals) -> bool:
    """sMenu is the yes/no box CreateYesNoMenu set up: two entries in window sYesNoWindowId."""
    raw = sig.bridge.read_range(sig.a.menu, 6)
    return raw[MENU_MAX_POS] == 1 and raw[MENU_MIN_POS] == 0 and raw[MENU_WINDOW_ID] == sig.bridge.read8(sig.a.yes_no_window)


def _yes_no_text(sig: _Signals, message: str | None, cursor: int) -> str | None:
    return _join(message, _column(sig, ["YES", "NO"], cursor, message))


def _player_name(sig: _Signals) -> str:
    sb2 = sig.bridge.read32(sig.a.save_block2_ptr)
    return gtext.decode(sig.bridge.read_range(sb2 + SB2_PLAYER_NAME, 8))


def _start_menu_text(sig: _Signals) -> str | None:
    b = sig.bridge
    count = b.read8(sig.a.start_count)
    if not 0 < count <= MAX_START_MENU_ITEMS:
        return None
    labels = []
    for entry in b.read_range(sig.a.start_order, count):
        if entry in START_MENU_PLAYER_ENTRIES:
            labels.append(_player_name(sig))
        elif entry < len(START_MENU_LABELS) and START_MENU_LABELS[entry]:
            labels.append(START_MENU_LABELS[entry])
        else:
            return None
    # StartCB_HandleInput: Menu_MoveCursor(-1 / +1), which wraps around.
    return _column(sig, labels, b.read8(sig.a.start_cursor), wraps=True)


def _option_menu_text(sig: _Signals) -> str | None:
    ptr = sig.bridge.read32(sig.a.option_ptr)
    if ptr >> 24 != 0x02:
        return None
    raw = sig.bridge.read_range(ptr, 0x12)
    values = struct.unpack_from("<7H", raw, OPTION_VALUES)
    cursor = struct.unpack_from("<H", raw, OPTION_CURSOR)[0]
    labels = []
    for (label, names), value in zip(OPTION_ITEMS, values):
        if label == "FRAME":
            labels.append("FRAME: TYPE%d" % (value + 1))
        elif names is None:
            labels.append(label)
        else:
            labels.append("%s: %s" % (label, names[value] if value < len(names) else "?"))
    return _choices(labels, cursor)


def _party_menu_state(sig: _Signals) -> tuple[int, int, int]:
    """(slotId, the slot under the cursor, action) of gPartyMenu. While two Pokémon are chosen
    (SWITCH, a field move used on another Pokémon) the cursor is slotId2 and slotId stays on the
    first one (GetCurrentPartySlotPtr, src/party_menu.c)."""
    slot, slot2, action = struct.unpack("<bbB", sig.bridge.read_range(sig.a.party_menu + PARTY_MENU_SLOT_ID, 3))
    cursor = slot2 if action in (PARTY_ACTION_SWITCH, PARTY_ACTION_SOFTBOILED) else slot
    return slot, cursor, action


EGG_LABEL = "EGG"               # gText_EggNickname: what the game's screens show for an egg


def _shown_name(mon: bytes) -> str:
    """The name the game's screens show for a ``struct Pokemon`` (at least its first 0x14 bytes): its nickname, and
    "EGG" for an egg (GetBoxMonData, MON_DATA_NICKNAME), whose nickname field holds "タマゴ" (WP2.30)."""
    if mon[BOX_FLAGS] & FLAG_IS_EGG:
        return EGG_LABEL
    return gtext.decode(mon[POKEMON_NICKNAME:POKEMON_NICKNAME + POKEMON_NICKNAME_LEN])


def _party_name(sig: _Signals, slot: int) -> str | None:
    if not 0 <= slot < min(sig.bridge.read8(sig.a.party_count), 6):
        return None
    mon = sig.bridge.read_range(sig.a.party + slot * POKEMON_SIZE, BOX_FLAGS + 1)
    return _shown_name(mon)


def party_moving(sig: _Signals) -> str | None:
    """The name of the Pokémon SWITCH is moving (the game asks "Move to where?"), or None."""
    slot, _, action = _party_menu_state(sig)
    return _party_name(sig, slot) if action == PARTY_ACTION_SWITCH else None


def _party_menu_text(sig: _Signals) -> str | None:
    """The party as the single-battle layout draws it (src/party_menu.c, sPartyMenuBoxInfoRects):
    the first Pokémon alone on the left, the others in a column on the right (empty slots are
    blank boxes, left out here), CANCEL under them; then, with two or more Pokémon, how UP and
    DOWN move (``PARTY_MENU_KEYS``). After SWITCH (CursorCB_Switch) the game's prompt "Move to
    where?" and which Pokémon is being moved come first, and the cursor is slotId2.

    In battle ``gPlayerParty`` is in the menu's order while the menu is open (see
    ``party.battle_menu_order``), so reading it slot by slot gives the order on screen."""
    b = sig.bridge
    count = min(b.read8(sig.a.party_count), 6)
    slot, cursor, action = _party_menu_state(sig)
    labels = []
    choices = []
    tm = tm_being_taught(sig)                       # WP2.20: each box says ABLE!, NOT ABLE! or LEARNED
    words = tm_party_words(sig, tm) if tm is not None else None
    for i in range(count):
        mon = b.read_range(sig.a.party + i * POKEMON_SIZE, POKEMON_SIZE)
        name = _shown_name(mon)
        level = mon[POKEMON_LEVEL]
        hp, max_hp = struct.unpack_from("<HH", mon, POKEMON_HP)
        shows = words[i] if words and i < len(words) else "HP %d/%d" % (hp, max_hp)
        if mon[BOX_FLAGS] & FLAG_IS_EGG:            # WP2.30: the box shows "EGG", and a word while teaching a TM
            labels.append(_join(name, shows if words else None).replace("\n", " "))
            choices.append(Choice(name, shows if words else ""))
            continue
        labels.append("%s Lv%d %s" % (name, level, shows))
        choices.append(Choice(name, "Lv%d %s" % (level, shows)))
    labels.append("CANCEL")
    choices.append(Choice("CANCEL"))
    cursor = count if cursor == PARTY_SLOT_CANCEL else cursor
    if count == 0:
        return _column(sig, labels, cursor)
    # slot 0 | slot 1, then slots 2.. and CANCEL down the right column (CANCEL has a row of its own)
    rows = [[labels[0], labels[1] if count > 1 else None]] + [[None, label] for label in labels[2:]]
    if count == 1:
        rows.append([None, "CANCEL"])
    where = (0, 0) if cursor == 0 else ((max(cursor - 1, 1) if count == 1 else cursor - 1, 1)
                                        if 0 < cursor <= count else None)
    head = question = None
    if action == PARTY_ACTION_SWITCH:
        moving = _party_name(sig, slot)
        prompt = _string_at(sig, sig.a.text_move_to_where) or "Move to where?"
        if moving is not None:
            head = (f"{prompt}\nMoving {moving}: A on another Pokémon swaps the two; "
                    f"B, or A on {moving} or CANCEL, cancels.")
            question = (f"{prompt}\nMoving {moving}: choosing another Pokémon swaps the two; "
                        f"choosing {moving} or CANCEL cancels.")
    elif tm is not None:
        head = question = _join(_string_at(sig, sig.a.tm_texts["gText_TeachWhichPokemon"]),
                                f"Teaching {_tm_label(sig, tm)}.")
    # UP and DOWN go through the list in order and wrap around (PARTY_MENU_KEYS).
    _offer(sig, choices, cursor, question, wraps=True)
    return _join(head, grid(rows, where), PARTY_MENU_KEYS if count > 1 else None)


PP_MOVE_KEYS = ("UP and DOWN move the cursor (the list wraps); A uses the {item} on the move under the cursor; "
                "B goes back to the Pokémon list.")


def _pp_move_text(sig: _Signals) -> str | None:
    """The PP item's move chooser (WP2.27; ShowMoveSelectWindow and Task_HandleRestoreWhichMoveInput in
    src/party_menu.c): the party menu's message "Restore which move?" (an Ether or Max Ether) or
    "Boost PP of which?" (a PP Up or PP Max), the Pokémon (gPartyMenu.slotId, in the menu's order like the
    rest of gPlayerParty while the menu is open), and its moves in a column with the cursor (sMenu, wrapping,
    one entry per move the Pokémon knows). The screen draws only the names; the PP are added, as the
    party's facts line has them. Until WP2.27 this screen had no text and settled at the cap, and a choose
    of the move read "the menu is not ready yet" (the Codex Terra game of Dec 8, 2026, T2553 to T2599)."""
    from harness.gen3.party import read_party
    b = sig.bridge
    slot = struct.unpack("<b", b.read_range(sig.a.party_menu + PARTY_MENU_SLOT_ID, 1))[0]
    party = read_party(b, sig.profile)
    if not 0 <= slot < len(party) or not party[slot].usable:
        return None
    mon = party[slot]
    item = b.read16(sig.a.item_id_var)
    boost = item in (ITEM_PP_UP, ITEM_PP_MAX)
    prompt = _string_at(sig, sig.a.text_boost_pp if boost else sig.a.text_restore_which_move)
    prompt = prompt or ("Boost PP of which?" if boost else "Restore which move?")
    item_name = sig.profile.item_rom_names.get(item, "item")
    head = "%s\nUsing %s on %s Lv%d." % (prompt, item_name, mon.nickname or mon.species, mon.level)
    moves = [m for m in mon.moves if m.id]
    labels, choices = [], []
    names = sig.profile.move_rom_names     # as the screen draws them (gMoveNames)
    for m in moves:
        name = names.get(m.id, m.name)
        info = "PP %d/%d" % (m.pp, m.max_pp) if m.max_pp is not None else "PP %d" % m.pp
        labels.append("%s %s" % (name, info))
        choices.append(Choice(name, info))
    cursor = _menu_cursor(sig)
    _offer(sig, choices, cursor, prompt, wraps=True)
    return _join(head, _choices(labels, cursor), PP_MOVE_KEYS.format(item=item_name))


def _mon_line(sig: _Signals, address: int) -> str:
    mon = sig.bridge.read_range(address, POKEMON_SIZE)
    name = _shown_name(mon)
    if mon[BOX_FLAGS] & FLAG_IS_EGG:
        return name
    hp, max_hp = struct.unpack_from("<HH", mon, POKEMON_HP)
    return "%s Lv%d HP %d/%d" % (name, mon[POKEMON_LEVEL], hp, max_hp)


def _party_submenu_text(sig: _Signals) -> str | None:
    """The chosen Pokémon, then the submenu's entries (sPartyMenuInternal->actions, labels
    from sCursorOptions) with the cursor (sMenu)."""
    b = sig.bridge
    ptr = b.read32(sig.a.party_internal_ptr)
    if ptr >> 24 != 0x02:
        return None
    raw = b.read_range(ptr, PARTY_INTERNAL_NUM_ACTIONS + 1)
    count = raw[PARTY_INTERNAL_NUM_ACTIONS]
    if not 0 < count <= 8:
        return None
    labels = []
    for action in raw[PARTY_INTERNAL_ACTIONS:PARTY_INTERNAL_ACTIONS + count]:
        label = _string_at(sig, b.read32(sig.a.cursor_options + CURSOR_OPTION_SIZE * action))
        if label is None:
            return None
        labels.append(label)
    slot = struct.unpack("<b", b.read_range(sig.a.party_menu + PARTY_MENU_SLOT_ID, 1))[0]
    head = _mon_line(sig, sig.a.party + slot * POKEMON_SIZE) if 0 <= slot < 6 else None
    return _join(head, _column(sig, labels, _menu_cursor(sig), head))


STRING_READ = 96   # bytes read for one menu label or ROM message (longest used: about 60)


def _pointer_ok(ptr: int) -> bool:
    """An address in EWRAM, IWRAM or ROM (where game strings and tables live)."""
    return ptr >> 24 in (0x02, 0x03, 0x08, 0x09)


def _string_at(sig: _Signals, ptr: int, mapping=None, limit: int = STRING_READ) -> str | None:
    """Decode the EOS-terminated game string at ``ptr`` (control codes dropped)."""
    if not _pointer_ok(ptr):
        return None
    raw = sig.bridge.read_range(ptr, limit)
    end = raw.find(bytes([gtext.EOS]))
    if end < 0:
        return None
    return gtext.decode(raw[:end + 1], mapping=mapping).strip()


def _menu_action_labels(sig: _Signals, table: int, ids) -> list[str] | None:
    """Labels of entries ``ids`` of a ``struct MenuAction`` table (text pointer first)."""
    labels = []
    for i in ids:
        ptr = sig.bridge.read32(table + MENU_ACTION_SIZE * i)
        label = _string_at(sig, ptr)
        if label is None:
            return None
        labels.append(label)
    return labels


def _list_menu(sig: _Signals, all_labels: bool = False) -> dict[str, Any] | None:
    """The active list menu (ListMenuDummyTask): its entries as (label, index), the cursor's
    entry, and the entries shown in the window. Labels are decoded from ``template.items``
    for the entries in the window only (all of them with ``all_labels``); the others have the label None."""
    raw = sig.task_raw.get(sig.a.fn["ListMenuDummyTask"])
    if raw is None:
        return None
    items, = struct.unpack_from("<I", raw, LIST_ITEMS)
    total, shown = struct.unpack_from("<HH", raw, LIST_TOTAL)
    scroll, row = struct.unpack_from("<HH", raw, LIST_SCROLL)
    if not _pointer_ok(items) or not 0 < total <= MAX_LIST_ITEMS or not 0 < shown <= total:
        return None
    table = sig.bridge.read_range(items, LIST_ITEM_SIZE * total)
    entries = []
    for i in range(total):
        label_ptr, index = struct.unpack_from("<Ii", table, LIST_ITEM_SIZE * i)
        shown_now = all_labels or scroll <= i < scroll + shown
        entries.append(((_string_at(sig, label_ptr) or "?") if shown_now else None, index))
    return {"entries": entries, "cursor": scroll + row, "first": scroll, "shown": shown}


def _list_text(entries: list[str], cursor: int, first: int, shown: int) -> str:
    """The entries in the window, the cursor's marked; 'more above/below' when it scrolls."""
    lines = []
    if first > 0:
        lines.append("(more above)")
    lines += [("> " if i == cursor else "  ") + entries[i] for i in range(first, min(first + shown, len(entries)))]
    if first + shown < len(entries):
        lines.append("(more below)")
    return "\n".join(lines)


def _money(value: int) -> str:
    return "¥%d" % value


def _item_price(sig: _Signals, item: int) -> int:
    return sig.bridge.read16(sig.a.items + ITEM_SIZE * item + ITEM_PRICE)


def _one_line(text: str | None) -> str:
    return " ".join(text.split()) if text else ""


def _item_description(sig: _Signals, item: int, *, tm_move: bool = False) -> str:
    """The description the game shows for ``item`` (``gItems[item].description``) on one line, ""
    when it cannot be read. With ``tm_move``, a TM or HM gives the name of its move instead, as the
    PC's withdraw list shows it (ItemPc_MoveCursorFunc)."""
    if item not in sig.profile.item_rom_names:
        return ""
    entry = sig.a.items + ITEM_SIZE * item
    if tm_move and sig.bridge.read8(entry + ITEM_POCKET) == POCKET_TM_CASE and 0 <= item - ITEM_TM01 < TMHM_COUNT:
        move = sig.bridge.read16(sig.a.tmhm_moves + 2 * (item - ITEM_TM01))
        return sig.profile.move_rom_names.get(move, "")
    return _one_line(_string_at(sig, sig.bridge.read32(entry + ITEM_DESCRIPTION), limit=DESCRIPTION_READ))


def _described(label: str | None, about: str) -> str | None:
    """The line a list's text ends with: the entry under the cursor and the text the screen shows
    for it, in the box below the list (WP2.19)."""
    return f"{label}: {about}" if label and about else None


def _message_window_text(sig: _Signals) -> str | None:
    """A menu screen's message box (DisplayMessageAndContinueTask's window sMessageWindowId,
    or a bag window), printed from gStringVar4. While its printer runs, the part printed so
    far. Once it is done, the buffer's text only if it is still the text a printer finished
    on: some printer's currentChar sits just past the buffer's first terminator (the
    buffer is reused, for example for the money box, and then the message is not known)."""
    window = sig.bridge.read8(sig.a.message_window)
    p = sig.printers.get(window)
    if p is not None:
        return _printer_text(sig, p.current, finished=False, waiting=p.waiting)
    base, size = sig.a.string_var4
    raw = sig.bridge.read_range(base, size)
    end = raw.find(bytes([gtext.EOS]))
    if end <= 0 or base + end + 1 not in sig.printer_current:
        return None
    return visible_box_text(raw[:end]) or None


# --- Map scripts -------------------------------------------------------------------------

def _var_get(sig: _Signals, var: int) -> int | None:
    """VarGet as the game does it; None for an id it cannot resolve."""
    b = sig.bridge
    if var < VARS_START:
        return var
    if var <= VARS_END:
        return b.read16(b.read32(sig.a.save_block1_ptr) + SB1_VARS + 2 * (var - VARS_START))
    if SPECIAL_VARS_START <= var < SPECIAL_VARS_START + NUM_SPECIAL_VARS:
        pointer = b.read32(sig.a.special_vars + 4 * (var - SPECIAL_VARS_START))
        return b.read16(pointer) if pointer >> 24 in (0x02, 0x03) else None
    return None


def on_frame_script_pending(bridge, profile) -> bool | None:
    """Will the current map's ON_FRAME table start a script on the next field-input frame?

    ``ProcessPlayerFieldInput`` (src/field_control_avatar.c) checks this table before it
    looks at the keys, so a map with a matching entry takes the frame from the player.
    None if the table could not be read.
    """
    return _on_frame_pending(_Signals(bridge, profile, _addresses(profile)))


def _on_frame_pending(sig: _Signals) -> bool | None:
    b = sig.bridge
    scripts = b.read32(sig.a.map_header + MAP_HEADER_SCRIPTS)
    if scripts == 0:
        return False
    if scripts >> 24 != 0x08:
        return None
    table = 0
    for i in range(16):
        tag = b.read8(scripts + 5 * i)
        if tag == 0:
            return False
        if tag == MAP_SCRIPT_ON_FRAME_TABLE:
            raw = b.read_range(scripts + 5 * i + 1, 4)
            table = struct.unpack("<I", raw)[0]
            break
    else:
        return None
    if table == 0:
        return False
    for i in range(MAX_ON_FRAME_ENTRIES):
        var1, var2 = struct.unpack("<HH", b.read_range(table + ON_FRAME_ENTRY * i, 4))
        if var1 == 0:
            return False
        v1, v2 = _var_get(sig, var1), _var_get(sig, var2)
        if v1 is None or v2 is None:
            return None
        if v1 == v2:
            return True
    return None


# --- Battle ------------------------------------------------------------------------------

def _player_battlers(sig: _Signals) -> list[tuple[int, int]]:
    """(battler, controller function) for each battler on the player's side (even ids)."""
    count = min(sig.bridge.read8(sig.a.battlers_count), 4)
    funcs = struct.unpack("<4I", sig.bridge.read_range(sig.a.controllers, 16))
    return [(i, funcs[i]) for i in range(0, max(count, 1), 2)]


def _battle_prompt(sig: _Signals) -> str | None:
    """'What will X do?' from gDisplayedStringBattle, only if the buffer still holds it."""
    base, size = sig.a.battle_string
    raw = sig.bridge.read_range(base, size)
    text = gtext.decode(raw).replace("\n", " ")
    return text if text.startswith("What will ") and text.endswith(" do?") else None


def _move_menu_text(sig: _Signals, battler: int, switching: bool = False) -> str:
    """Move names in the two rows of two the screen shows, with the cursor, then the PP and
    type the screen shows for the cursor's move (MoveSelectionDisplayPpNumber,
    MoveSelectionDisplayMoveType). An empty slot is "-" (gMoveNames[MOVE_NONE]). While
    reordering (SELECT), the move picked up is marked '*', the cursor is the second one and
    the box beside the moves says "Switch which?"."""
    buf = sig.a.battle_buffer_a + battler * BATTLE_BUFFER_SIZE + CHOOSE_MOVE_OFFSET
    raw = sig.bridge.read_range(buf, 16)
    moves = struct.unpack_from("<4H", raw, 0)     # u16 moves[4]
    pp, max_pp = raw[8:12], raw[12:16]            # u8 currentPp[4], u8 maxPp[4]
    cursor = sig.bridge.read8(sig.a.move_cursor + battler)
    names = sig.profile.move_rom_names
    labels = [names.get(m, "?%d" % m) if m else "-" for m in moves]
    if switching:
        labels[cursor] = "*" + labels[cursor] if 0 <= cursor < 4 else labels[cursor]
        cursor = sig.bridge.read8(sig.a.multi_cursor)
    elif sig.want_menu:
        # Every move with the PP and type the screen shows for the one under the cursor; an empty
        # slot cannot be chosen (HandleInputChooseMove keeps the cursor off it), so it is left out.
        choices = []
        for i, move in enumerate(moves):
            if move:
                kind = _move_type_name(sig, move)
                info = "(PP %d/%d%s)" % (pp[i], max_pp[i], ", " + kind if kind else "")
                choices.append(Choice(labels[i], info, at=(i >> 1, i & 1)))
        at = (cursor >> 1, cursor & 1) if 0 <= cursor < 4 else None
        _offer(sig, choices, next((j for j, c in enumerate(choices) if c.at == at), None), layout=GRID,
               note=move_grid_note(labels, cursor))
    text = _two_by_two(labels, cursor)
    if switching:     # the PP box shows gText_BattleSwitchWhich while reordering
        return text + "\nSwitch which?"
    if 0 <= cursor < 4 and moves[cursor]:
        text += "\nPP %d/%d" % (pp[cursor], max_pp[cursor])
        kind = _move_type_name(sig, moves[cursor])
        if kind:
            text += "\nTYPE/" + kind
    return text


def move_grid_note(labels: list[str], cursor: int) -> str:
    """The move list's ``Menu.note`` (WP7.42): the two rows of two as the screen draws them, and the
    move under the cursor, which the game keeps through the battle. The choice text lists the moves one
    per line, and in the Qwen3.8 Flash game of Dec 3, 2026 models sent FIGHT then DOWN as if the list
    were a column, and got the wrong move 20 times (BUBBLE at 0 PP among them)."""
    rows = " / ".join(f"{labels[i]} | {labels[i + 1]}" for i in (0, 2))
    on = f", cursor on {labels[cursor]}" if 0 <= cursor < 4 and labels[cursor] != "-" else ""
    return f"On screen: {rows}{on}."


# The double battle's target choice (WP2.26; HandleInputChooseTarget in src/battle_controller_player.c).
# The cursor is gMultiUsePlayerCursor, a battler id. UP and LEFT step back, DOWN and RIGHT forward, through
# sTargetIdentities {PLAYER_LEFT, PLAYER_RIGHT, OPPONENT_RIGHT, OPPONENT_LEFT}, wrapping, and skip a battler
# whose gAbsentBattlerFlags bit is set and the battler choosing (it may stay only for a move whose target has
# MOVE_TARGET_USER_OR_SELECTED, which no FireRed move has). Listed from OPPONENT_RIGHT, so that the foes come
# first and DOWN still goes to the next line. On screen (sBattlerCoords, src/battle_anim_mons.c, double
# battle) the player's left Pokémon (position 0) is at x 32 and its right one (2) at x 90; the opponent's
# "left" Pokémon (position 1) is drawn at x 200, on the right, and its "right" one (3) at x 152, on the left.
# The move list stays on screen while the target is chosen; the battler under the cursor blinks
# (SpriteCB_ShowAsMoveTarget) and its health box bounces. Nothing else marks it.
TARGET_CYCLE = (3, 1, 0, 2)                 # B_POSITION_OPPONENT_RIGHT, _OPPONENT_LEFT, _PLAYER_LEFT, _PLAYER_RIGHT
TARGET_SCREEN_SIDE = {0: "left", 2: "right", 1: "right", 3: "left"}   # where position N is drawn
BATTLE_MON_NICKNAME = 0x30                  # struct BattlePokemon: u8 nickname[POKEMON_NAME_LENGTH + 1]
TARGET_HEAD = "Choose the target of "
TARGET_NOTE = "The move list stays on screen while you choose; the target's picture blinks."


def target_label(side: str, name: str, position: int) -> str:
    """``foe RAPIDASH (right)``, ``your MEOWTH (left)``: an entry of the target choice, with the side of the
    screen the Pokémon is drawn on."""
    return f"{'foe' if side == 'opponent' else 'your'} {name} ({TARGET_SCREEN_SIDE[position]})"


def _target_menu_text(sig: _Signals, battler: int) -> str:
    """The target choice of a double battle: the move being aimed, the Pokémon the cursor can go to in the
    order DOWN takes it, ``> `` before the one under the cursor, and the keys."""
    b = sig.bridge
    count = min(b.read8(sig.a.battlers_count), 4)
    positions = b.read_range(sig.a.battler_positions, 4)
    absent = b.read8(sig.a.absent_flags)
    cursor = b.read8(sig.a.multi_cursor)
    buf = sig.a.battle_buffer_a + battler * BATTLE_BUFFER_SIZE + CHOOSE_MOVE_OFFSET
    moves = struct.unpack_from("<4H", b.read_range(buf, 8), 0)
    slot = b.read8(sig.a.move_cursor + battler)
    move = sig.profile.move_rom_names.get(moves[slot], "?%d" % moves[slot]) if 0 <= slot < 4 and moves[slot] else "?"
    by_position = {positions[i]: i for i in range(count)}
    labels, ids = [], []
    for pos in TARGET_CYCLE:
        i = by_position.get(pos)
        if i is None or i == battler or absent >> i & 1:
            continue
        raw = b.read_range(sig.a.battle_mons + BATTLE_MON_SIZE * i + BATTLE_MON_NICKNAME, 11)
        name = gtext.decode(raw).strip() or "?"
        labels.append(target_label("opponent" if pos & 1 else "player", name, pos))
        ids.append(i)
    at = ids.index(cursor) if cursor in ids else -1
    question = f"{TARGET_HEAD}{move}:"
    keys = (f"DOWN or RIGHT moves the cursor to the next one, UP or LEFT to the one before (the list wraps); "
            f"A uses {move} on it; B goes back to the move list.")
    _offer(sig, labels, at if at >= 0 else None, question, wraps=True,
           note=TARGET_NOTE + " B goes back to the move list.")
    return _join(question, _choices(labels, at), TARGET_NOTE, keys)


def _fight_cursor_line(sig: _Signals, battler: int) -> str | None:
    """Where FIGHT will open the move list: the move list's cursor is kept per battler in
    gMoveSelectionCursor, which the game sets to 0 only when a battle starts (SetUpBattleVars)
    and when a Pokémon is sent in (SwitchInClearSetData, FaintClearSetData, HandleAction_Switch),
    so FIGHT opens the list on the move the cursor was left on last in this battle. The move
    comes from gBattleMons[battler].moves, which the move list is filled from."""
    base = sig.a.battle_mons + BATTLE_MON_SIZE * battler
    moves = struct.unpack("<4H", sig.bridge.read_range(base + BATTLE_MON_MOVES, 8))
    pp = sig.bridge.read_range(base + BATTLE_MON_PP, 4)
    if any(moves) and all(pp[i] == 0 for i in range(4) if moves[i]):
        # WP7.66: with no PP left in any move the game opens no move list: FIGHT uses Struggle at once
        # (HandleTurnActionSelectionState: AreAllMovesUnusable). Luna sent FIGHT then a move ~70 times.
        return STRUGGLE_LINE
    cursor = sig.bridge.read8(sig.a.move_cursor + battler)
    if not 0 <= cursor < 4:
        return None
    if not moves[cursor]:
        return None
    return "FIGHT opens the move list with the cursor on %s" % sig.profile.move_rom_names.get(
        moves[cursor], "?%d" % moves[cursor])


def _move_type_name(sig: _Signals, move: int) -> str | None:
    """The type name the move menu shows: gTypeNames[gBattleMoves[move].type] (the ROM's
    short forms, such as FIGHT or ELECTR)."""
    if not 0 < move < BATTLE_MOVE_COUNT:
        return None
    kind = sig.bridge.read8(sig.a.battle_moves + BATTLE_MOVE_SIZE * move + BATTLE_MOVE_TYPE)
    return _string_at(sig, sig.a.type_names + TYPE_NAME_SIZE * kind, limit=TYPE_NAME_SIZE)


def _battle_script_info(sig: _Signals) -> dict[str, int] | None:
    """The battle script command being run and the state bytes the key-reading ones use."""
    b = sig.bridge
    instr = b.read32(sig.a.script_instr)
    if not 0x08000000 <= instr < 0x0A000000:
        return None
    scripting = b.read_range(sig.a.battle_scripting, 0x20)
    return {"op": b.read8(instr), "comm_state": b.read8(sig.a.battle_comm + COMM_MULTIUSE_STATE),
            "lvlup_state": scripting[SCRIPTING_DRAW_LVLUP_STATE],
            "learn_state": scripting[SCRIPTING_LEARN_MOVE_STATE]}


def _battle_script_wait(info: dict[str, int] | None) -> tuple[str, str] | None:
    """(detail, waiting_for) when the battle script is at a command that reads keys."""
    if info is None:
        return None
    op = info["op"]
    if op in (OP_YESNOBOX, OP_GIVE_CAUGHT_MON_NICK) and info["comm_state"] == 1:
        return "battle_yes_no", MENU
    if op in (OP_YESNOBOX_LEARN_MOVE, OP_YESNOBOX_STOP_LEARNING) and info["learn_state"] == 1:
        return "battle_yes_no", MENU
    if op == OP_DRAW_LVLUP_BOX and info["lvlup_state"] in LVLUP_BOX_WAIT_STATES:
        return "battle_level_up", ADVANCE_TEXT
    return None


def _level_up_text(sig: _Signals, state: int) -> str | None:
    """The level-up box: the gains (first page) or the new stats (second page) of the Pokémon
    that grew (gPlayerParty[gBattleStruct->expGetterMonId])."""
    b = sig.bridge
    battle_struct = b.read32(sig.a.battle_struct_ptr)
    resources = b.read32(sig.a.battle_resources_ptr)
    if battle_struct >> 24 != 0x02 or resources >> 24 != 0x02:
        return None
    slot = b.read8(battle_struct + BATTLE_STRUCT_EXP_GETTER)
    if slot >= 6:
        return None
    now = struct.unpack("<6H", b.read_range(sig.a.party + POKEMON_SIZE * slot + POKEMON_MAX_HP_STATS, 12))
    if state == LVLUP_BOX_PAGE1:
        before_ptr = b.read32(resources + BATTLE_RESOURCES_BEFORE_LVLUP)
        if before_ptr >> 24 != 0x02:
            return None
        before = struct.unpack("<6H", b.read_range(before_ptr, 12))
        return "\n".join("%s +%d" % (label, now[i] - before[i]) for i, label in LVLUP_BOX_ORDER)
    return "\n".join("%s %d" % (label, now[i]) for i, label in LVLUP_BOX_ORDER)


# --- WP2.29: Rare Candy's level-up boxes in the party menu ------------------------------------

# struct PartyMenuInternal (src/party_menu.c): task, exitCallback, a u32 of bit fields, windowId[3], actions[8],
# numActions, palBuffer[0x100] (u16), then s16 data[16]. ItemUseCB_RareCandyStep keeps the stats before the
# candy in data[0..5] and after it in data[6..11] (GetMonLevelUpWindowStats: max HP, attack, defense, speed,
# sp. atk, sp. def), which DrawLevelUpWindowPg1 shows as gains and DrawLevelUpWindowPg2 as totals.
PARTY_INTERNAL_DATA = 0x218
LEVEL_UP_PAGE_KEYS = ("A or B shows the new totals.", "A or B closes the box.")


def _party_level_up(sig: _Signals, mode: str, task: str) -> ModeState:
    """Rare Candy used from the bag (ItemUseCB_RareCandyStep, src/party_menu.c): "X was elevated to Lv. N." waits
    for the level-up fanfare, then A or B (``Task_DisplayLevelUpStatsPg1``: a ``dialog``); then the box of the stats
    gained (``Task_DisplayLevelUpStatsPg2``) and of the new totals (``Task_TryLearnNewMoves``, which waits for the
    fanfare too): detail ``level_up``, plain text that A or B moves past, as the battle's level-up box. Until
    WP2.29 the three read "party menu with no known input task" (unknown, settled by the quiet rule; the Codex
    Terra game of Dec 9, 2026, T16062 to T16125: about 25 turns of "the screen changed")."""
    fanfare = sig.bridge.read16(sig.a.fanfare_counter)
    if task == "Task_DisplayLevelUpStatsPg1":
        ready = not fanfare and not sig.printers
        return _state(mode, "dialog", ready, ADVANCE_TEXT, _message_window_text(sig), sig,
                      task + (": fanfare playing" if fanfare else ""))
    page = 0 if task == "Task_DisplayLevelUpStatsPg2" else 1
    ready = page == 0 or not fanfare
    return _state(mode, "level_up", ready, ADVANCE_TEXT, _party_level_up_text(sig, page), sig,
                  task + ("" if ready else ": fanfare playing"))


def _party_level_up_text(sig: _Signals, page: int) -> str | None:
    """The level-up box after a Rare Candy: the gains ("MAX. HP +3") on the first page, the totals ("MAX. HP 237")
    on the second, in the screen's order, and a line on what A does."""
    ptr = sig.bridge.read32(sig.a.party_internal_ptr)
    if not _pointer_ok(ptr):
        return None
    data = struct.unpack("<12h", sig.bridge.read_range(ptr + PARTY_INTERNAL_DATA, 24))
    before, after = data[:6], data[6:]
    if page == 0:
        lines = ["%s %s%d" % (label, "+" if after[i] >= before[i] else "-", abs(after[i] - before[i]))
                 for i, label in LVLUP_BOX_ORDER]
    else:
        lines = ["%s %d" % (label, after[i]) for i, label in LVLUP_BOX_ORDER]
    return "\n".join(lines + [LEVEL_UP_PAGE_KEYS[page]])


# --- The TM Case, teaching a TM and the item scene (WP2.20) -------------------------------------

# sTMCaseStaticResources (src/tm_case.c): kept while the case is closed for the party menu
TMCASE_MENU_TYPE = 0x04             # u8 menuType: TMCASE_FIELD 0, GIVE_PARTY 1, SELL 2, GIVE_PC 3, POKEDUDE 4
# *sTMCaseDynamicResources (src/tm_case.c)
TMCASE_ACTION_INDICES = 0x0C        # const u8 *menuActionIndices: the USE / GIVE / EXIT box's entries
TMCASE_NUM_ACTIONS = 0x10           # u8 numMenuActions
ITEM_HM01 = 339                     # ITEM_HM01 (include/constants/items.h): the TMs come before it
# struct BattleMove (include/pokemon.h), as PrintMoveInfo reads it
BATTLE_MOVE_POWER = 0x01
BATTLE_MOVE_ACCURACY = 0x03
BATTLE_MOVE_PP = 0x04
TMHM_LEARNSET_SIZE = 8              # sTMHMLearnsets[species]: u32[2], bit n is TM/HM n (CanMonLearnTMHM)
# struct PokemonSpecialAnim (include/pokemon_special_anim_internal.h), the item scene's work, whose
# address the scene's task keeps in data[0] and data[1] (SetWordTaskArg)
PSA_STATE = 0x92                    # u16 state: the step of the task's switch
PSA_TEXT_BUF = 0xA8 + 0x14          # sceneResources.textBuf[0x900]: the message the scene prints
PSA_TEXT_BUF_SIZE = 0x900
PSA_WAIT_STATES = {"Task_UseItem_Normal": 12, "Task_EvoStone_CantEvolve": 8}   # waiting for A or B, no printer


def tm_move(bridge, a: "_Addr", item: int) -> int | None:
    """The move a TM or HM teaches (ItemIdToBattleMoveId: sTMHMMoves[item - ITEM_TM01])."""
    if not 0 <= item - ITEM_TM01 < TMHM_COUNT:
        return None
    return bridge.read16(a.tmhm_moves + 2 * (item - ITEM_TM01))


def _tm_label(sig: _Signals, item: int) -> str:
    """A TM or HM as the TM Case lists it, its number and its move: "TM39 ROCK TOMB". The screen
    draws the number after a "No." sign (GetTMNumberAndMoveString); the bag, the PC and the facts
    call the item TM39, so the label uses that name."""
    name = sig.profile.item_rom_names.get(item, "?")
    move = tm_move(sig.bridge, sig.a, item)
    return f"{name} {sig.profile.move_rom_names.get(move, '?')}" if move else name


def _is_hm(sig: _Signals, item: int) -> bool:
    """IS_HM (src/tm_case.c): an item in the TM Case with a nonzero importance."""
    return bool(sig.bridge.read8(sig.a.items + ITEM_SIZE * item + ITEM_IMPORTANCE))


def _tm_move_info(sig: _Signals, move: int) -> str:
    """The four values the TM Case shows under its list for a move (PrintMoveInfo): its type,
    power and accuracy ("---" for a power under 2 or an accuracy of 0) and PP."""
    entry = sig.a.battle_moves + BATTLE_MOVE_SIZE * move
    raw = sig.bridge.read_range(entry, BATTLE_MOVE_PP + 1)
    dashes = _string_at(sig, sig.a.tm_texts["gText_ThreeHyphens"]) or "---"
    power = str(raw[BATTLE_MOVE_POWER]) if raw[BATTLE_MOVE_POWER] >= 2 else dashes
    accuracy = str(raw[BATTLE_MOVE_ACCURACY]) if raw[BATTLE_MOVE_ACCURACY] else dashes
    kind = _move_type_name(sig, move) or "?"
    return f"TYPE {kind}, POWER {power}, ACCURACY {accuracy}, PP {raw[BATTLE_MOVE_PP]}"


def _tm_about(sig: _Signals, item: int | None) -> str:
    """What the TM Case shows below its list for an entry (List_MoveCursorFunc): the move's
    values and the item's description; for CLOSE (``item`` None) "The TM CASE will be put away."
    and no values (the screen shows dashes)."""
    if item is None:
        return _one_line(_string_at(sig, sig.a.tm_texts["gText_TMCaseWillBePutAway"]))
    move = tm_move(sig.bridge, sig.a, item)
    info = _tm_move_info(sig, move) if move else ""
    return _join(f"{info}." if info else None, _item_description(sig, item)).replace("\n", " ")


def _tm_pocket(sig: _Signals) -> list:
    from harness.gen3.reader import POCKETS, Reader
    return [s for s in Reader(sig.bridge, sig.profile).bag()[POCKETS[POCKET_TM_CASE - 1][0]] if s.item_id]


def _tm_case_list_text(sig: _Signals) -> str | None:
    """The TM Case's list (Task_HandleListInput over a list menu): its title, the entries in the
    window ("TM39 ROCK TOMB x1"; an HM has no quantity, CLOSE closes the case), the cursor, and
    the line the boxes under the list show for the entry under the cursor (``_tm_about``). The
    entries' order is the pocket's, which the case sorts when it opens (HMs first)."""
    lst = _list_menu(sig, all_labels=sig.want_menu)
    if lst is None:
        return None
    stacks = _tm_pocket(sig)
    title = _string_at(sig, sig.a.tm_texts["gText_TMCase"]) or "TM CASE"
    close = _string_at(sig, sig.a.tm_texts["gText_Close"]) or "CLOSE"

    def entry(index: int) -> tuple[str, str, int | None]:
        if 0 <= index < len(stacks):
            s = stacks[index]
            return _tm_label(sig, s.item_id), "" if _is_hm(sig, s.item_id) else "x%d" % s.quantity, s.item_id
        return close, "", None

    labels, choices = [], []
    for _, index in lst["entries"]:
        label, info, item = entry(index)
        labels.append(f"{label} {info}" if info else label)
        if sig.want_menu:
            choices.append(Choice(label, info, about=_tm_about(sig, item)))
    cursor = lst["cursor"]
    shown = None
    if 0 <= cursor < len(lst["entries"]):
        label, _, item = entry(lst["entries"][cursor][1])
        shown = _described(label, _tm_about(sig, item))
    _offer(sig, choices, cursor, title)
    return _join(title, _list_text(labels, cursor, lst["first"], lst["shown"]), shown)


def _tm_case_submenu_text(sig: _Signals) -> str | None:
    """"TM39 ROCK TOMB is selected." and the box beside it (Task_SelectedTMHM_Field: USE, GIVE,
    EXIT; GIVE and EXIT in the Union Room), its cursor from sMenu (Menu_InitCursor)."""
    b = sig.bridge
    ptr = b.read32(sig.a.tm_dynamic_ptr)
    if not _pointer_ok(ptr):
        return None
    count = b.read8(ptr + TMCASE_NUM_ACTIONS)
    ids_ptr = b.read32(ptr + TMCASE_ACTION_INDICES)
    if not 0 < count <= 3 or not _pointer_ok(ids_ptr):
        return None
    labels = _menu_action_labels(sig, sig.a.tm_actions, b.read_range(ids_ptr, count))
    if labels is None:
        return None
    item = b.read16(sig.a.item_id_var)
    head = _string_at(sig, sig.a.tm_texts["gText_Var1IsSelected"], mapping={"STR_VAR_1": _tm_label(sig, item)})
    head = _one_line(head) or None
    return _join(head, _column(sig, labels, _menu_cursor(sig), head))


def _tm_case(sig: _Signals) -> ModeState:
    """The TM Case (src/tm_case.c), opened with OPEN on the TM CASE in the bag's KEY ITEMS (or
    with SELECT once registered; from the Mart's SELL and GIVE it opens in another mode): the list
    (``tm_case``), A on a TM opens USE / GIVE / EXIT (``tm_case_submenu``, B is EXIT), USE fades to
    the party menu in TM mode, CLOSE or B fades back to the bag or the field. Its messages ("There
    is no POKéMON.", "HM01 can't be held.") print through DisplayMessageAndContinueTask and wait
    for A."""
    if sig.is_(sig.cb2, "CB2_SetUpTMCaseUI_Blocking"):
        return _state(OTHER, "tm_case", False, None, None, sig, "TM Case: building the screen")
    message = sig.any_task("Task_ContinueTaskAfterMessagePrints", "Task_TMCase_WaitButtonAfterError")
    if message:
        # The message prints, then Task_ContinueTaskAfterMessagePrints calls sMessageNextTask every
        # frame without becoming it: Task_WaitButtonAfterErrorPrint waits for A only (B does nothing)
        # and goes back to the list.
        then = sig.bridge.read32(sig.a.message_next_task)
        waits = message == "Task_TMCase_WaitButtonAfterError" or sig.is_(then, "Task_TMCase_WaitButtonAfterError")
        waiting = bool(sig.waiting_printers) or (waits and not sig.printers)
        printing = bool(sig.printing)
        return _state(OTHER, "dialog", waiting and not printing, ADVANCE_TEXT, _message_window_text(sig), sig,
                      f"TM Case message ({message})" + (": printing" if printing else ""), printing=printing)
    if sig.fade or sig.has_task("Task_FadeOutAndCloseTMCase"):
        return _state(OTHER, "tm_case", False, None, None, sig, "TM Case: fade running")
    # Selling at a Mart (TMCASE_SELL): the quantity box, "I can pay ¥X. Would that be okay?" and the sale
    quantity = sig.task("Task_TMCase_QuantitySelect")
    if quantity is not None:
        item = sig.bridge.read16(sig.a.item_id_var)
        name = sig.profile.item_rom_names.get(item, "?")
        count = quantity[BAG_TASK_COUNT]      # tQuantitySelected = data[8], tQuantityOwned = data[2]
        text = _join(_string_at(sig, sig.a.text_how_many_sell, mapping={"STR_VAR_1": name}),
                     "Quantity: x%02d, %s" % (count, _money(_item_price(sig, item) // 2 * count)),
                     _quantity_controls(min(quantity[BAG_TASK_MAX], 99)))
        return _state(OTHER, "quantity", True, MENU, text, sig, "Task_QuantitySelect_HandleInput (TM Case)")
    if sig.has_task("Task_CallYesOrNoCallback"):
        ready = not sig.printers and _yes_no_open(sig)
        return _state(OTHER, "yes_no", ready, MENU, _yes_no_text(sig, _message_window_text(sig), _menu_cursor(sig)),
                      sig, "TM Case yes/no box (Task_CallYesOrNoCallback)")
    sold = sig.task("Task_AfterSale_ReturnToList")
    if sold is not None:
        text = _message_window_text(sig)
        if text is None:    # the money box reused gStringVar4: rebuild the message
            item = sig.bridge.read16(sig.a.item_id_var)
            text = _string_at(sig, sig.a.text_turned_over, mapping={
                "STR_VAR_1": sig.profile.item_rom_names.get(item, "?"),
                "STR_VAR_3": str(_item_price(sig, item) // 2 * sold[BAG_TASK_COUNT])})
        return _state(OTHER, "dialog", True, ADVANCE_TEXT, text, sig, "Task_AfterSale_ReturnToList")
    if sig.has_task("Task_TMCase_ContextMenu"):
        return _state(OTHER, "tm_case_submenu", True, MENU, _tm_case_submenu_text(sig), sig,
                      "Task_ContextMenu_HandleInput (TM Case)")
    if sig.has_task("Task_TMCase_HandleListInput") and sig.has_task("ListMenuDummyTask"):
        return _state(OTHER, "tm_case", True, MENU, _tm_case_list_text(sig), sig, "Task_HandleListInput (TM Case)")
    return _state(OTHER, "tm_case", False, None, None, sig, "TM Case: no known input task")


# --- WP2.29: the Berry Pouch (src/berry_pouch.c) --------------------------------------------------

POCKET_BERRY_POUCH = 5          # POCKET_BERRY_POUCH (include/constants/global.h)


def _berry_pocket(sig: _Signals) -> list:
    from harness.gen3.reader import POCKETS, Reader
    return [s for s in Reader(sig.bridge, sig.profile).bag()[POCKETS[POCKET_BERRY_POUCH - 1][0]] if s.item_id]


def _berry_name(sig: _Signals, item: int) -> str:
    return sig.profile.item_rom_names.get(item, "?")


def _berry_pouch_list_text(sig: _Signals) -> str | None:
    """The Berry Pouch's list (Task_BerryPouchMain over a list menu): its title, the berries in the window with
    their quantities ("IAPAPA BERRY x1"; the screen also draws the berry's number before the name), CLOSE (not when
    the pouch was opened to choose a berry for the Berry Crush), and for the entry under the cursor the description
    the box under the list shows (BerryPouchMoveCursorFunc: the item's, or "The BERRY POUCH will be put away.")."""
    lst = _list_menu(sig, all_labels=sig.want_menu)
    if lst is None:
        return None
    stacks = _berry_pocket(sig)
    title = _string_at(sig, sig.a.berry_texts["gText_BerryPouch"]) or "BERRY POUCH"
    close = _string_at(sig, sig.a.tm_texts["gText_Close"]) or "CLOSE"

    def entry(index: int) -> tuple[str, str, int | None]:
        if 0 <= index < len(stacks):
            s = stacks[index]
            return _berry_name(sig, s.item_id), "x%d" % s.quantity, s.item_id
        return close, "", None

    def about(item: int | None) -> str:
        if item is None:
            return _one_line(_string_at(sig, sig.a.berry_texts["gText_TheBerryPouchWillBePutAway"]))
        return _item_description(sig, item)

    labels, choices = [], []
    for _, index in lst["entries"]:
        label, info, item = entry(index)
        labels.append(f"{label} {info}" if info else label)
        if sig.want_menu:
            choices.append(Choice(label, info, about=about(item)))
    cursor = lst["cursor"]
    shown = None
    if 0 <= cursor < len(lst["entries"]):
        label, _, item = entry(lst["entries"][cursor][1])
        shown = _described(label, about(item))
    _offer(sig, choices, cursor, title)
    return _join(title, _list_text(labels, cursor, lst["first"], lst["shown"]), shown)


def _berry_pouch_submenu_text(sig: _Signals) -> str | None:
    """"IAPAPA BERRY is selected." and the box beside it (CreateNormalContextMenu: USE, GIVE, TOSS, EXIT in the field;
    USE, TOSS, EXIT in battle; GIVE, EXIT or EXIT in a link), its cursor from sMenu (Menu_InitCursor). B is EXIT."""
    b = sig.bridge
    count = b.read8(sig.a.berry_num_options)
    ids_ptr = b.read32(sig.a.berry_options_ptr)
    if not 0 < count <= 4 or not 0x08000000 <= ids_ptr < 0x0A000000:
        return None
    labels = _menu_action_labels(sig, sig.a.berry_actions, b.read_range(ids_ptr, count))
    if labels is None:
        return None
    item = b.read16(sig.a.item_id_var)
    head = _string_at(sig, sig.a.tm_texts["gText_Var1IsSelected"], mapping={"STR_VAR_1": _berry_name(sig, item)})
    head = _one_line(head) or None
    return _join(head, _column(sig, labels, _menu_cursor(sig), head))


def _berry_pouch(sig: _Signals, mode: str) -> ModeState:
    """The Berry Pouch (src/berry_pouch.c), opened with OPEN on the BERRY POUCH in the bag's KEY ITEMS (or with
    SELECT once registered, from the battle bag, from GIVE, a Mart's SELL and the PC): the list (``berry_pouch``), A on
    a berry opens USE / GIVE / TOSS / EXIT (``berry_pouch_submenu``, B is EXIT), TOSS asks how many (``quantity``),
    then "Throw away N of this item?" (``yes_no``) and "Threw away ..." (``dialog``); a Mart's SELL asks how many, the
    price and says "Turned over ..."; USE and GIVE fade to the party menu, which reads as before; its messages
    ("OAK: RED! This isn't the time to use that!") print through DisplayMessageAndContinueTask. Until WP2.29 all of it
    read "callback2 not recognised" (unknown; the Codex Terra game of Dec 9, 2026, T16099 to T16131: about 28
    turns of "the screen changed")."""
    b = sig.bridge
    if sig.is_(sig.cb2, "CB2_InitBerryPouch"):
        return _state(mode, "berry_pouch", False, None, None, sig, "Berry Pouch: building the screen")
    if sig.has_task("Task_ContinueTaskAfterMessagePrints"):
        # as in the bag: the message prints, then the task calls sMessageNextTask every frame without becoming
        # it; Task_WaitButtonBeforeDialogueWindowDestruction ("There is no POKéMON.") waits there for A
        p = sig.printers.get(b.read8(sig.a.message_window))
        then = b.read32(sig.a.message_next_task)
        if p is not None and p.waiting and not sig.auto_scroll:
            return _state(mode, "dialog", True, ADVANCE_TEXT, _message_window_text(sig), sig,
                          "Berry Pouch: message waits for A or B")
        if p is None and sig.is_(then, "Task_WaitButtonBeforeDialogueWindowDestruction"):
            return _state(mode, "dialog", True, ADVANCE_TEXT, _message_window_text(sig), sig,
                          "Berry Pouch: message done, Task_WaitButtonBeforeDialogueWindowDestruction waits")
        return _state(mode, "dialog", False, None, _message_window_text(sig), sig, "Berry Pouch: message printing",
                      printing=bool(sig.printers))
    if sig.has_task("Task_WaitButtonBeforeDialogueWindowDestruction"):
        return _state(mode, "dialog", True, ADVANCE_TEXT, _message_window_text(sig), sig,
                      "Task_WaitButtonBeforeDialogueWindowDestruction")
    found = _text_wait(sig, mode, "dialog", "Berry Pouch text")
    if found is not None:
        return found
    if sig.fade or sig.has_task("Task_BerryPouchFadeToExitCallback"):
        return _state(mode, "berry_pouch", False, None, None, sig, "Berry Pouch: fade running")
    item = b.read16(sig.a.item_id_var)
    name = _berry_name(sig, item)
    toss = sig.task("Task_Toss_SelectMultiple")
    if toss is not None:
        count = toss[BAG_TASK_COUNT]
        text = _join(_string_at(sig, sig.a.text_toss_how_many, mapping={"STR_VAR_1": name}),
                     "Quantity: x%03d" % count, _quantity_controls(toss[BAG_TASK_MAX]))
        return _state(mode, "quantity", True, MENU, text, sig, "Task_Toss_SelectMultiple")
    sell = sig.task("Task_Sell_SelectMultiple")
    if sell is not None:
        count = sell[BAG_TASK_COUNT]
        text = _join(_string_at(sig, sig.a.text_how_many_sell, mapping={"STR_VAR_1": name}),
                     "Quantity: x%02d, %s" % (count, _money(_item_price(sig, item) // 2 * count)),
                     _quantity_controls(min(sell[BAG_TASK_MAX], 99)))
        return _state(mode, "quantity", True, MENU, text, sig, "Task_Sell_SelectMultiple")
    yes_no = sig.task("Task_CallYesOrNoCallback")
    if yes_no is not None:
        ready = not sig.printers and _yes_no_open(sig)
        message = _message_window_text(sig)       # selling: "I can pay ¥N. Would that be okay?" (a printer's)
        if message is None:                       # TOSS: drawn at once into its own window, so rebuilt
            message = _string_at(sig, sig.a.text_throw_away, mapping={"STR_VAR_2": str(yes_no[BAG_TASK_COUNT])})
        return _state(mode, "yes_no", ready, MENU, _yes_no_text(sig, message, _menu_cursor(sig)), sig,
                      "Berry Pouch yes/no box (Task_CallYesOrNoCallback)")
    tossed = sig.task("Task_WaitButtonThenTossBerries")
    if tossed is not None:
        text = _string_at(sig, sig.a.text_threw_away,
                          mapping={"STR_VAR_1": name, "STR_VAR_2": str(tossed[BAG_TASK_COUNT])})
        return _state(mode, "dialog", True, ADVANCE_TEXT, text, sig, "Task_WaitButtonThenTossBerries")
    sold = sig.task("Task_SellBerries_WaitButton")
    if sold is not None:
        text = _message_window_text(sig) or _string_at(sig, sig.a.text_turned_over, mapping={
            "STR_VAR_1": name, "STR_VAR_3": str(_item_price(sig, item) // 2 * sold[BAG_TASK_COUNT])})
        return _state(mode, "dialog", True, ADVANCE_TEXT, text, sig, "Task_SellBerries_WaitButton")
    if sig.has_task("Task_NormalContextMenu_HandleInput"):
        return _state(mode, "berry_pouch_submenu", True, MENU, _berry_pouch_submenu_text(sig), sig,
                      "Task_NormalContextMenu_HandleInput")
    if sig.has_task("Task_BerryPouchMain") and sig.has_task("ListMenuDummyTask"):
        return _state(mode, "berry_pouch", True, MENU, _berry_pouch_list_text(sig), sig, "Task_BerryPouchMain")
    return _state(mode, "berry_pouch", False, None, None, sig, "Berry Pouch: no known input task")


# --- WP2.29: the in-game trade (src/trade_scene.c) ------------------------------------------------

TRADE_STATE = 0x94              # sTradeAnim->state (u16): the step of DoTradeAnim_Cable / _Wireless
TRADE_WAIT_STATE = 71           # STATE_END_LINK_TRADE: an in-game trade waits for A ("Take good care of X!")
# The states in which the trade window shows the text DrawTextOnTradeWindow last drew from gStringVar4 (drawn at
# once, no printer): 11 "X will be sent to Y.", 12 and 13 "Bye-bye, X!", 167, 267 and 68 "Y sent over Z.", 69 to 71
# "Take good care of Z!". Between them the screen shows the Pokémon travelling, with no text.
TRADE_TEXT_STATES = frozenset({11, 12, 13, 167, 267, 68, 69, 70, 71})


def _trade(sig: _Signals) -> ModeState:
    """An in-game trade (DoInGameTradeScene: the Vermilion City Farfetch'd and the others): a scene of about 1,700
    frames that waits for A once, at its end ("Take good care of CH'DING!", detail ``trade``, idle, plain text). Its
    other messages show while the scene runs; settles count its frames apart from the cap, as a demonstration's
    (``actions.DEMO_CAP``). Until WP2.29 it read "callback2 not recognised" and every press settled by the quiet rule
    (Qwen 4 35B, Dec 9, 2026, T9792 to T9801: "the screen changed" eight times)."""
    if sig.is_(sig.cb2, "CB2_InitInGameTrade"):
        return _state(OTHER, "trade", False, None, None, sig, "trade: building the scene")
    ptr = sig.bridge.read32(sig.a.trade_anim_ptr)
    if not _pointer_ok(ptr):
        return _state(OTHER, "trade", False, None, None, sig, "trade: no scene data")
    state = sig.bridge.read16(ptr + TRADE_STATE)
    text = None
    if state in TRADE_TEXT_STATES:
        base, size = sig.a.string_var4
        raw = sig.bridge.read_range(base, min(size or STRING_READ, STRING_READ))
        end = raw.find(bytes([gtext.EOS]))
        text = (visible_box_text(raw[:end]) or None) if end > 0 else None
    ready = state == TRADE_WAIT_STATE and not sig.fade
    return _state(OTHER, "trade", ready, ADVANCE_TEXT, text, sig, f"trade scene, state {state}", printing=False)


EGG_HATCH_STATE = 0x02          # sEggHatchData->CB2_state (u8): the step of CB2_EggHatch_1 (src/daycare.c)
EGG_HATCH_WINDOW = 0x08         # sEggHatchData->windowId (u8)
EGG_HATCH_TEXT_STATES = (6, 7, 8)     # "TOGEPI hatched from the EGG!" is shown while the fanfare plays
EGG_HATCH_ASKS = 9              # the nickname question prints, then its YES/NO box opens
EGG_HATCH_YES_NO = 10           # Menu_ProcessInputNoWrapClearOnChoose


def _egg_hatch(sig: _Signals) -> ModeState:
    """An egg hatching (CB2_EggHatch_0 and _1 in src/daycare.c, WP2.30): a scene of about 600 frames that takes no
    input until "Would you like to nickname the newly hatched X?", a yes/no question (YES opens the naming
    screen). It read "callback2 not recognised": Terra T19923 to T19932 sent A, B and START blindly, and one of them
    answered the question."""
    ptr = sig.bridge.read32(sig.a.egg_hatch_ptr)
    if sig.is_(sig.cb2, "CB2_EggHatch_0") or not _pointer_ok(ptr):
        return _state(OTHER, "egg_hatch", False, None, None, sig, "egg hatching: building the scene")
    state = sig.bridge.read8(ptr + EGG_HATCH_STATE)
    text = None
    if state in EGG_HATCH_TEXT_STATES or state in (EGG_HATCH_ASKS, EGG_HATCH_YES_NO):
        p = sig.printers.get(sig.bridge.read8(ptr + EGG_HATCH_WINDOW))
        if p is not None:
            text = _printer_text(sig, p.current, finished=False, waiting=p.waiting)
        else:
            base, size = sig.a.string_var4
            raw = sig.bridge.read_range(base, min(size or STRING_READ, STRING_READ))
            end = raw.find(bytes([gtext.EOS]))
            text = (visible_box_text(raw[:end]) or None) if end > 0 else None
    why = f"egg hatching, state {state}"
    if state == EGG_HATCH_YES_NO and _yes_no_open(sig):
        return _state(OTHER, "yes_no", not sig.fade, MENU, _yes_no_text(sig, text, _menu_cursor(sig)), sig, why)
    return _state(OTHER, "egg_hatch", False, None, text, sig, why, printing=False)


def tm_party_words(sig: _Signals, item: int) -> list[str] | None:
    """What each party box shows in place of the HP while a TM or HM is being taught
    (DisplayPartyPokemonDataToTeachMove): "ABLE!", "NOT ABLE!" (the species cannot learn it, or an
    egg) or "LEARNED" (it knows the move already), from sTMHMLearnsets and the party's moves.
    None when a party slot cannot be decoded."""
    from harness.gen3.party import read_party
    move = tm_move(sig.bridge, sig.a, item)
    if move is None:
        return None
    t = sig.a.tm_texts
    able, not_able, learned = (_string_at(sig, t[n]) for n in ("gText_Able3", "gText_NotAble2", "gText_Learned"))
    words = []
    tm = item - ITEM_TM01
    for mon in read_party(sig.bridge, sig.profile):
        if not mon.usable or mon.species_id is None:
            return None
        bits = sig.bridge.read_range(sig.a.tmhm_learnsets + TMHM_LEARNSET_SIZE * mon.species_id, TMHM_LEARNSET_SIZE)
        mask = struct.unpack("<Q", bits)[0]
        if mon.is_egg or not mask >> tm & 1:
            words.append(not_able or "NOT ABLE!")
        elif any(m.id == move for m in mon.moves):
            words.append(learned or "LEARNED")
        else:
            words.append(able or "ABLE!")
    return words


def tm_being_taught(sig: _Signals) -> int | None:
    """The TM or HM the party menu is teaching (PARTY_ACTION_USE_ITEM with gSpecialVar_ItemId in
    the TM Case's range), or None."""
    _, _, action = _party_menu_state(sig)
    if action != PARTY_ACTION_USE_ITEM:
        return None
    item = sig.bridge.read16(sig.a.item_id_var)
    return item if 0 <= item - ITEM_TM01 < TMHM_COUNT else None


def _item_scene_text(sig: _Signals, task: str | None, buf: int | None) -> tuple[str | None, bool, bool]:
    """(text, printing, waiting) of the item scene's message box: printer 0 over the scene's
    textBuf (PSA_PrintMessage). "1, ", "2, and ‥ ‥ ‥ " and "Poof!" are printed one after another
    into the same line, each from the start of the buffer, so the earlier parts are put back in
    front. With no printer the buffer's whole text, only in the states that wait for a press."""
    if buf is None:
        return None, False, False
    b = sig.bridge
    whole = b.read_range(buf, PSA_TEXT_BUF_SIZE)
    stop = whole.find(bytes([gtext.EOS]))
    if stop <= 0:
        return None, False, False
    # the parts drawn before this one on the same line ("1, " then "2, and ‥ ‥ ‥ " then "Poof!")
    parts = []
    for name in ("gText_Counting_1", "gText_Counting_2And", "gText_Poof"):
        ptr = sig.a.tm_texts[name]
        raw = b.read_range(ptr, STRING_READ)
        parts.append(raw[:raw.find(bytes([gtext.EOS]))] if gtext.EOS in raw else b"")
    before = b""
    if whole[:stop] == parts[1]:
        before = parts[0]
    elif whole[:stop] == parts[2]:
        before = parts[0] + parts[1]
    p = sig.printers.get(0)
    if p is not None:
        end = p.current - buf
        if not 0 < end <= PSA_TEXT_BUF_SIZE:
            return None, not p.waiting, p.waiting
        text = visible_box_text(before + whole[:end], waiting=p.waiting) or None
        return text, not p.waiting, p.waiting
    return visible_box_text(before + whole[:stop]) or None, False, False


def _item_scene(sig: _Signals, mode: str = OTHER) -> ModeState:
    """The item scene (CB2_PSA, src/pokemon_special_anim.c): the Pokémon on a blue field after an
    item was used on it from the bag or a TM was taught. A TM: "Machine set!" and "X learned Y!"
    (Task_MachineSet), after "1, 2, and ‥ ‥ ‥ Poof!", "X forgot Y." and "And‥" when a move was
    replaced (Task_ForgetMove); the boxes with a page mark wait for A or B. B on "Machine set!"
    only cuts the scene short: the party menu then says "X learned Y!" (Task_SetSacredAshCB runs
    the item callback, which teaches the move all the same). An item: "POTION was used on X." waits for A or B
    (state 12). Between the boxes the animation takes no input (detail ``item_scene``)."""
    b = sig.bridge
    task_id = b.read8(sig.a.psa_task_id)
    func = data = None
    if task_id < NUM_TASKS:
        raw = b.read_range(sig.a.tasks + task_id * TASK_SIZE, TASK_SIZE)
        if raw[TASK_IS_ACTIVE]:
            func = struct.unpack_from("<I", raw, TASK_FUNC)[0]
            data = struct.unpack_from("<I", raw, TASK_DATA)[0]
    task = next((n for n in ("Task_UseItem_Normal", "Task_ForgetMove", "Task_UseTM_NoForget", "Task_MachineSet",
                             "Task_EvoStone_CantEvolve", "Task_PSA_CleanUp") if func == sig.a.fn[n]), None)
    buf = data + PSA_TEXT_BUF if task is not None and _pointer_ok(data) else None
    text, printing, waiting = _item_scene_text(sig, task, buf)
    if printing:
        return _state(mode, "item_scene", False, None, text, sig, "item scene: message printing", printing=True)
    if waiting:
        return _state(mode, "item_scene", True, ADVANCE_TEXT, text, sig, f"item scene ({task}): printer 0 waits for A/B")
    state = b.read16(data + PSA_STATE) if buf is not None else None
    if task in PSA_WAIT_STATES and state == PSA_WAIT_STATES[task] and not sig.fade:
        return _state(mode, "item_scene", True, ADVANCE_TEXT, text, sig, f"item scene ({task}): state {state} waits for A/B")
    return _state(mode, "item_scene", False, None, None, sig, f"item scene ({task}, state {state}): animation")


# --- The decision ----------------------------------------------------------------------------

def _state(mode, detail, idle, waiting_for, text, sig, why, printing=False, **extra) -> ModeState:
    debug = sig.debug()
    debug.update(sig.extra_debug)
    if sig.lagging:
        if idle:
            idle = False
            why += "; but the main loop is mid-frame (lag), so not idle"
        if not printing:
            text = None     # RAM is half-updated; only text a printer is drawing is trusted
    debug["why"] = why
    debug.update(extra)
    menu = sig.menu if text is not None else None   # a menu offered for the text this state carries
    return ModeState(mode, detail, idle, waiting_for if idle else None, text, printing, debug, menu)


def _text_wait(sig: _Signals, mode: str, detail: str, why_prefix: str) -> ModeState | None:
    """A printer drawing text (busy) or waiting for A/B (idle), wherever it is."""
    printing = sig.printing
    if printing:
        p = printing[0]
        text = _printer_text(sig, p.current, finished=False, waiting=False)
        return _state(mode, detail, False, None, text, sig, f"{why_prefix}: printer {p.index} printing (state {p.state})",
                      printing=True)
    waiting = sig.waiting_printers
    if waiting:
        p = waiting[0]
        text = _printer_text(sig, p.current, finished=False, waiting=True)
        return _state(mode, detail, True, ADVANCE_TEXT, text, sig,
                      f"{why_prefix}: printer {p.index} waits for A/B (state {p.state})")
    return None


# Task_EvolutionScene (src/evolution_scene.c): tState is data[0], tLearnMoveState data[6]; the yes/no cursor is
# sEvoCursorPos, gBattleCommunication[1] (0 YES, 1 NO).
EVO_TASK_STATE = 0
EVO_TASK_LEARN_STATE = 6
EVOSTATE_REPLACE_MOVE = 22          # the 23rd entry of the scene's state enum
MVSTATE_HANDLE_YES_NO = 4           # "Delete a move to make room for X?" and "Stop learning X?" take YES or NO


def _evolution(sig: _Signals) -> ModeState:
    """The evolution scene (CB2_EvolutionSceneUpdate, Task_EvolutionScene in src/evolution_scene.c),
    after a battle or anywhere else. Its messages ("What? X is evolving!", "Congratulations! Your
    X evolved into Y!", a move learned) are printed by printer 0 into gStringVar4 or
    gDisplayedStringBattle and wait for A or B; between them the animation runs and takes no input
    but B, which stops the evolution. The scene is not a battle (``other``): the battle has ended.
    A move to learn past four asks "Delete a move to make room for X?" (and, after NO or B on the move
    list, "Stop learning X?") with YES and NO beside it (WP7.93: it had read as the scene running, the settle
    ran to its cap and a choose of YES was refused); UP and DOWN move the cursor, A or B answers (B is NO)."""
    task = sig.task("Task_EvolutionScene")
    if (task is not None and task[EVO_TASK_STATE] == EVOSTATE_REPLACE_MOVE
            and task[EVO_TASK_LEARN_STATE] == MVSTATE_HANDLE_YES_NO and not sig.printing):
        message, _ = _field_message(sig)
        cursor = sig.bridge.read8(sig.a.battle_comm + COMM_CURSOR_POSITION)
        return _state(OTHER, "yes_no", not sig.fade, MENU, _yes_no_text(sig, message, cursor), sig,
                      "evolution scene: the yes/no about a move to learn takes input")
    found = _text_wait(sig, OTHER, "evolution", "evolution scene text")
    if found is not None:
        return found
    return _state(OTHER, "evolution", False, None, None, sig, "evolution scene running")


def _battle(sig: _Signals) -> ModeState:
    a = sig.a
    if sig.is_(sig.cb2, "CB2_EvolutionSceneUpdate"):
        return _evolution(sig)
    if sig.is_(sig.cb2, "CB2_UpdatePartyMenu"):
        return _party_menu(sig, BATTLE, "battle_party_menu")
    if sig.is_(sig.cb2, "CB2_BagMenuRun"):
        return _bag(sig, BATTLE, "battle_bag")
    if sig.is_(sig.cb2, "CB2_BerryPouchIdle", "CB2_InitBerryPouch"):     # WP2.29: from the battle bag
        return _berry_pouch(sig, BATTLE)
    if sig.is_(sig.cb2, "CB2_RunPokemonSummaryScreen"):
        return _summary(sig)        # from the party menu, or the move to forget when learning one
    if sig.is_(sig.cb2, "CB2_NamingScreen"):
        return _naming_screen(sig)  # a nickname for the Pokémon just caught
    if not sig.is_(sig.cb2, "BattleMainCB2"):
        return _state(BATTLE, "battle_transition", False, None, None, sig, "battle callback2 is not BattleMainCB2")
    info = _battle_script_info(sig)
    sig.extra_debug["battle_script"] = info
    found = _text_wait(sig, BATTLE, "battle_message", "battle text")
    if found is not None:
        return found
    wait = _battle_script_wait(info)
    if wait is not None:
        detail, waiting_for = wait
        if detail == "battle_yes_no":
            # The yes/no commands read keys in this state (verified: next Pokémon, learning a
            # move, giving up a move, nickname after a catch).
            message, _ = _field_message(sig)
            cursor = sig.bridge.read8(a.battle_comm + COMM_CURSOR_POSITION)
            return _state(BATTLE, detail, not sig.fade, waiting_for, _yes_no_text(sig, message, cursor), sig,
                          "battle script yes/no box takes input")
        return _state(BATTLE, detail, True, waiting_for, _level_up_text(sig, info["lvlup_state"]), sig,
                      "battle script level-up box waits for a key")
    if sig.has_task("Task_DexScreen_RegisterMonToPokedex"):
        return _dex_register(sig)
    for battler, func in _player_battlers(sig):
        if sig.is_(func, *_ACTION_MENU_FUNCS):
            cursor = sig.bridge.read8(a.action_cursor + battler)
            safari = sig.is_(func, "HandleInputChooseAction_Safari")
            labels = SAFARI_ACTIONS if safari else BATTLE_ACTIONS
            fight = None if safari else _fight_cursor_line(sig, battler)
            # The move list's cursor stays in the choice text (WP7.39): a model that sends FIGHT and then
            # A by button uses the move it names (T3148: "then chose PROTECT"; its reasoning said Tackle).
            _offer(sig, [Choice(label, at=(i >> 1, i & 1)) for i, label in enumerate(labels)], cursor,
                   _battle_prompt(sig), layout=GRID, note=fight)
            text = _join(_battle_prompt(sig), _two_by_two(labels, cursor), fight)
            return _state(BATTLE, "battle_action_menu", True, MENU, text, sig,
                          f"battler {battler} controller is {a.name(func)}")
        if sig.is_(func, *_MOVE_MENU_FUNCS):
            return _state(BATTLE, "battle_move_menu", True, MENU, _move_menu_text(sig, battler), sig,
                          f"battler {battler} controller is {a.name(func)}")
        if sig.is_(func, "HandleMoveSwitching"):
            return _state(BATTLE, "battle_move_switch", True, MENU, _move_menu_text(sig, battler, switching=True), sig,
                          f"battler {battler} controller is HandleMoveSwitching")
        if sig.is_(func, "HandleInputChooseTarget"):
            # WP2.26: read like the move list (the controller reads the keys on every frame it runs)
            return _state(BATTLE, "battle_target_menu", True, MENU, _target_menu_text(sig, battler), sig,
                          f"battler {battler} controller is HandleInputChooseTarget")
    return _state(BATTLE, "battle_busy", False, None, None, sig, "battle running, no input handler active",
                  controllers=[a.name(f) for _, f in _player_battlers(sig)])


def _field_move_refusal(sig: _Signals) -> str | None:
    """The party menu's message for a field move that cannot be used (``CursorCB_FieldMove``): gStringVar4 when
    it holds one of the ROM's messages for that (``StringExpandPlaceholders`` copied it there; none has a
    placeholder), else None."""
    base, size = sig.a.string_var4
    raw = sig.bridge.read_range(base, min(size or STRING_READ, STRING_READ))
    end = raw.find(bytes([gtext.EOS]))
    if end <= 0:
        return None
    text = gtext.decode(raw[:end + 1]).strip()
    for ptr in sig.a.field_move_refusals:
        if _string_at(sig, ptr) == text:
            return text
    return None


def _party_menu(sig: _Signals, mode: str, detail: str) -> ModeState:
    found = _text_wait(sig, mode, detail, "party menu text")
    if found is not None:
        # A message in the party menu's box (an item used, "It won't have any effect."): a dialog,
        # in or out of battle, so that it reads and pages like any other box.
        if found.text is not None:
            return _state(mode, "dialog", found.idle, found.waiting_for, found.text, sig, found.debug["why"],
                          printing=found.text_printing)
        return found
    if sig.fade:
        return _state(mode, detail, False, None, None, sig, "party menu: palette fade running")
    if sig.has_task("Task_HandleChooseMonInput"):
        moving = party_moving(sig) if mode != BATTLE else None
        if moving is not None:
            return _state(mode, "party_reorder", True, MENU, _party_menu_text(sig), sig,
                          "Task_HandleChooseMonInput, action PARTY_ACTION_SWITCH", moving=moving)
        return _state(mode, detail, True, MENU, _party_menu_text(sig), sig, "Task_HandleChooseMonInput")
    if sig.has_task("Task_HandleSelectionMenuInput"):
        return _state(mode, "party_submenu", True, MENU, _party_submenu_text(sig), sig,
                      "Task_HandleSelectionMenuInput")
    if sig.has_task("Task_HandleRestoreWhichMoveInput"):
        # WP2.27: "Restore which move?" (Ether, Max Ether) or "Boost PP of which?" (PP Up, PP Max);
        # read by Menu_ProcessInput on every frame the task runs
        return _state(mode, "pp_move_menu", True, MENU, _pp_move_text(sig), sig, "Task_HandleRestoreWhichMoveInput")
    yes_no = sig.any_task("Task_HandleReplaceMoveYesNoInput", "Task_HandleStopLearningMoveYesNoInput",
                          "Task_HandleFieldMoveExitAreaYesNoInput",
                          # WP7.74: GIVE to a Pokémon that holds an item, "Would you like to switch the two items?";
                          # it read "a screen the harness cannot read" (Terra T12768)
                          "Task_HandleSwitchItemsYesNoInput", "Task_HandleSwitchItemsFromBagYesNoInput")
    if yes_no:      # WP2.20: "Should a move be deleted and replaced with X?", "Stop trying to teach X?"
        # WP2.27: DIG's "Want to escape from here and return to X?", TELEPORT's "... healing spot ...?"
        return _state(mode, "yes_no", _yes_no_open(sig), MENU,
                      _yes_no_text(sig, _message_window_text(sig), _menu_cursor(sig)), sig, yes_no)
    if sig.has_task("Task_CancelAfterAorBPress"):
        # WP7.61: a field move chosen where it cannot be used (SURF on the bicycle, CUT with nothing to cut):
        # "Enjoy cycling!" and the like, drawn at once (speed 0) and waiting for A or B. It read "party menu with
        # no known input task", unknown and not idle (the Codex Terra game of Dec 8, 2026, T3029).
        return _state(mode, "dialog", True, ADVANCE_TEXT, _field_move_refusal(sig), sig,
                      "Task_CancelAfterAorBPress")
    level_up = sig.any_task("Task_DisplayLevelUpStatsPg1", "Task_DisplayLevelUpStatsPg2", "Task_TryLearnNewMoves")
    if level_up:    # WP2.29: a Rare Candy's level-up boxes
        return _party_level_up(sig, mode, level_up)
    if sig.has_task("Task_LearnNextMoveOrClosePartyMenu"):
        # "X learned Y!" (Task_LearnedMove), then A or B once the fanfare is over
        ready = not sig.has_task("Task_Fanfare")
        return _state(mode, "dialog", ready, ADVANCE_TEXT, _message_window_text(sig), sig,
                      "Task_LearnNextMoveOrClosePartyMenu" + ("" if ready else ": fanfare playing"))
    if sig.any_task("Task_SetSacredAshCB", "Task_DoLearnedMoveFanfareAfterText"):
        return _state(mode, "dialog", False, None, None, sig, "party menu: a move being learned")
    if sig.has_task("Task_ClosePartyMenuAndSetCB2"):
        return _state(mode, detail, False, None, None, sig, "party menu closing")
    return _state(mode, detail if mode == BATTLE else "unknown", False, None, None, sig,
                  "party menu with no known input task")


def _bag(sig: _Signals, mode: str, detail: str) -> ModeState:
    if sig.has_task("Task_ContinueTaskAfterMessagePrints"):
        # DisplayItemMessageInBag: a message box prints, then the task moves on by itself. WP2.27: a message
        # with a page break or {PAUSE_UNTIL_PRESS} ("Played the POKé FLUTE.\pNow, that's a catchy tune!") keeps
        # its printer waiting for A or B: that is idle text, and until then it ran every settle to the
        # 1800-frame cap ("The game was still busy during the choice").
        # Once the printer is done the task calls sMessageNextTask every frame without becoming it, and an
        # X item's Task_BattleUse_StatBooster_WaitButton_ReturnToBattle (A or B) and the bag's
        # Task_WaitAButtonAndCloseContextMenu (A only) wait there.
        p = sig.printers.get(sig.bridge.read8(sig.a.message_window))
        then = sig.bridge.read32(sig.a.message_next_task)
        if p is not None and p.waiting and not sig.auto_scroll:
            return _state(mode, "dialog", True, ADVANCE_TEXT, _message_window_text(sig), sig,
                          "bag: message waits for A or B")
        if p is None and sig.is_(then, "Task_BattleUse_StatBooster_WaitButton_ReturnToBattle",
                                 "Task_WaitAButtonAndCloseContextMenu"):
            return _state(mode, "dialog", True, ADVANCE_TEXT, _message_window_text(sig), sig,
                          "bag: message done, %s waits" % sig.a.name(then))
        return _state(mode, "dialog", False, None, _message_window_text(sig), sig, "bag: message printing",
                      printing=bool(sig.printers))
    found = _text_wait(sig, mode, detail, "bag text")
    if found is not None:
        return found
    if sig.fade or sig.has_task("Task_AnimateWin0v"):
        return _state(mode, detail, False, None, None, sig, "bag: fade or opening animation running")
    if sig.has_task("Task_BagMenu_HandleInput"):
        return _state(mode, detail, True, MENU, _bag_text(sig), sig, "Task_BagMenu_HandleInput")
    if sig.has_task("Task_MoveItemInPocket_HandleInput"):
        # SELECT on an item (field bag): the cursor picks where the item goes.
        return _state(mode, detail, True, MENU, _bag_text(sig, moving=True), sig,
                      "Task_MoveItemInPocket_HandleInput")
    if sig.has_task("Task_FieldItemContextMenuHandleInput"):
        return _state(mode, "bag_submenu", True, MENU, _bag_submenu_text(sig), sig,
                      "Task_FieldItemContextMenuHandleInput")
    quantity = sig.any_task("Task_SelectQuantityToToss", "Task_SelectQuantityToSell", "Task_SelectQuantityToDeposit")
    if quantity:
        return _state(mode, "quantity", True, MENU, _bag_quantity_text(sig, quantity), sig, quantity)
    yes_no = sig.task("Task_CallYesOrNoCallback")
    if yes_no is not None:
        ready = not sig.printers and _yes_no_open(sig)
        message = _message_window_text(sig)
        if message is None and sig.bridge.read8(sig.a.bag_state + BAG_STATE_LOCATION) == BAG_LOCATION_FIELD:
            # TOSS: Task_ConfirmTossItems drew its question at once (not kept by any printer)
            message = _string_at(sig, sig.a.text_throw_away, mapping={"STR_VAR_2": str(yes_no[BAG_TASK_COUNT])})
        return _state(mode, "yes_no", ready, MENU, _yes_no_text(sig, message, _menu_cursor(sig)),
                      sig, "bag yes/no box (Task_CallYesOrNoCallback)")
    tossed = sig.task("Task_WaitAB_RedrawAndReturnToBag")
    if tossed is not None:
        # "Threw away ..." (Task_TossItem_Yes) or, in the PC's deposit bag, "Deposited ..."
        # (Task_TryDoItemDeposit): drawn at once, so no printer keeps it: rebuilt
        item = sig.profile.item_rom_names.get(sig.bridge.read16(sig.a.item_id_var), "?")
        mapping = {"STR_VAR_1": item, "STR_VAR_2": str(tossed[BAG_TASK_COUNT])}
        # The deposit bag is told by gFieldCallback (set to CB2_ReturnFromDepositMenu when the PC
        # opens it), which every reading reads anyway.
        if sig.is_(sig.bridge.read32(sig.a.field_callback), "CB2_ReturnFromDepositMenu"):
            text = _pc_text(sig, "gText_DepositedStrVar2StrVar1s", **mapping)
        else:
            text = _string_at(sig, sig.a.text_threw_away, mapping=mapping)
        return _state(mode, "dialog", True, ADVANCE_TEXT, text, sig, "Task_WaitAB_RedrawAndReturnToBag")
    sold = sig.task("Task_WaitPressAB_AfterSell")
    if sold is not None:
        text = _message_window_text(sig)
        if text is None:   # gStringVar4 was reused for the money box: rebuild the message
            item = sig.bridge.read16(sig.a.item_id_var)
            text = _string_at(sig, sig.a.text_turned_over, mapping={
                "STR_VAR_1": sig.profile.item_rom_names.get(item, "?"),
                "STR_VAR_3": str(_item_price(sig, item) // 2 * sold[BAG_TASK_COUNT])})
        return _state(mode, "dialog", True, ADVANCE_TEXT, text, sig, "Task_WaitPressAB_AfterSell")
    if sig.has_task("Task_ItemMenu_WaitFadeAndSwitchToExitCallback"):
        return _state(mode, detail, False, None, None, sig, "bag closing")
    busy = sig.any_task(*_BAG_BUSY_TASKS)
    if busy:
        return _state(mode, detail, False, None, None, sig, "bag: %s" % busy)
    return _state(mode, detail if mode == BATTLE else "unknown", False, None, None, sig,
                  "bag with no known input task")


def _bag_pocket(sig: _Signals) -> int:
    return sig.bridge.read16(sig.a.bag_state + BAG_STATE_POCKET)


def _bag_text(sig: _Signals, moving: bool = False) -> str | None:
    """The pocket's name, then the entries in the window with their quantities (from the
    save block's pocket, in the order the list shows) and the cursor."""
    from harness.gen3.reader import POCKETS, Reader
    lst = _list_menu(sig, all_labels=sig.want_menu and not moving)
    pocket = _bag_pocket(sig)
    if lst is None or pocket >= len(POCKETS):
        return None
    bag = Reader(sig.bridge, sig.profile).bag()
    stacks = bag[POCKETS[pocket][0]]

    def quantity(p: int, stack) -> str:
        # BagListMenuItemPrintFunc: no quantity in the KEY ITEMS pocket or for important items
        if p == BAG_POCKET_KEY_ITEMS or sig.bridge.read8(sig.a.items + ITEM_SIZE * stack.item_id + ITEM_IMPORTANCE):
            return ""
        return "x%d" % stack.quantity

    def about(index: int) -> str:
        # PrintItemDescriptionOnMessageWindow: the item's description, "CLOSE BAG" on the last entry
        if 0 <= index < len(stacks):
            return _item_description(sig, stacks[index].item_id)
        return _one_line(_string_at(sig, sig.a.text_close_bag))

    labels = []
    choices = []
    for label, index in lst["entries"]:
        info = quantity(pocket, stacks[index]) if label is not None and 0 <= index < len(stacks) else ""
        if label is not None:
            choices.append(Choice(label, info, about=about(index) if sig.want_menu else ""))
        labels.append("%s %s" % (label, info) if info else label)
    name = _string_at(sig, sig.bridge.read32(sig.a.pocket_names + 4 * pocket)) or "?"
    switching = sig.bridge.read8(sig.a.bag_state + BAG_STATE_LOCATION) not in BAG_LOCATIONS_NO_SWITCH
    if sig.want_menu and not moving and len(choices) == len(labels):
        names = tuple(_string_at(sig, sig.bridge.read32(sig.a.pocket_names + 4 * p)) or "?"
                      for p in range(BAG_POCKET_COUNT)) if switching else ()
        for p in range(len(names)):     # the other pockets' items, which a choose opens the pocket for
            if p != pocket:
                choices += [Choice(sig.profile.item_rom_names.get(s.item_id, "?"), quantity(p, s), pocket=p,
                                   about=_item_description(sig, s.item_id))
                            for s in bag[POCKETS[p][0]]]
        deposit = sig.bridge.read8(sig.a.bag_state + BAG_STATE_LOCATION) == BAG_LOCATION_ITEM_PC
        _offer(sig, choices, lst["cursor"], "%s: choose an item to store in the PC" % (
               _pc_text(sig, "gText_DepositItem") or "DEPOSIT ITEM") if deposit else None,
               pocket=pocket, pocket_name=name, pockets=names)
    # The arrows beside the pocket's name point to the pockets on either side.
    head = "Bag pocket: %s%s%s" % ("< " if pocket > 0 else "", name, " >" if pocket < BAG_POCKET_COUNT - 1 else "")
    if sig.bridge.read8(sig.a.bag_state + BAG_STATE_LOCATION) == BAG_LOCATION_ITEM_PC:
        # The PC's DEPOSIT ITEM: the title box says so (BagDrawDepositItemTextBox), no pocket name
        # and no arrows; the bag opens on ITEMS and cannot change pockets (pocketSwitchMode 1).
        head = "%s: choose an item from your bag (%s pocket) to store in the PC" % (
            _pc_text(sig, "gText_DepositItem") or "DEPOSIT ITEM", name)
    # ProcessPocketSwitchInput: LEFT and RIGHT switch to the pocket on that side (no wrap), except
    # in the item PC's and the old man's bag (pocketSwitchMode set from the location).
    if switching:
        head += "\nLEFT and RIGHT change the pocket."
    if moving:
        ptr = sig.bridge.read32(sig.a.bag_display_ptr)
        origin = sig.bridge.read8(ptr + BAG_ITEM_ORIGINAL_LOCATION) if ptr >> 24 == 0x02 else 0xFF
        if origin < len(stacks):
            name = sig.profile.item_rom_names.get(stacks[origin].item_id, "?")
            head += "\nMoving %s: choose where to put it" % name
        return _join(head, _list_text(labels, lst["cursor"], lst["first"], lst["shown"]))
    # The box under the list shows the description of the entry under the cursor (WP2.19).
    cursor = lst["cursor"]
    shown = None
    if 0 <= cursor < len(lst["entries"]):
        label, index = lst["entries"][cursor]
        shown = _described(label, about(index))
    return _join(head, _list_text(labels, cursor, lst["first"], lst["shown"]), shown)


def _bag_quantity_text(sig: _Signals, task: str) -> str | None:
    """The toss or sell quantity box: the question (rebuilt from its template; gStringVar4 now
    holds the 'x01' of the box) and the quantity, with the price when selling."""
    data = sig.task(task)
    item = sig.bridge.read16(sig.a.item_id_var)
    name = sig.profile.item_rom_names.get(item, "?")
    count = data[BAG_TASK_COUNT]
    controls = _quantity_controls(data[BAG_TASK_MAX])
    if task == "Task_SelectQuantityToDeposit":
        message = _pc_text(sig, "gText_DepositHowManyStrVars1", STR_VAR_1=name)
        return _join(message, "Quantity: x%03d" % count, controls)
    if task == "Task_SelectQuantityToSell":
        message = _string_at(sig, sig.a.text_how_many_sell, mapping={"STR_VAR_1": name})
        return _join(message, "Quantity: x%02d, %s" % (count, _money(_item_price(sig, item) // 2 * count)), controls)
    message = _string_at(sig, sig.a.text_toss_how_many, mapping={"STR_VAR_1": name})
    return _join(message, "Quantity: x%03d" % count, controls)


def _quantity_controls(most: int) -> str:
    """What the buttons do in a quantity box (AdjustQuantityAccordingToDPadInput, src/menu_helpers.c:
    UP adds 1 and goes from the most round to 1, DOWN takes 1 and goes from 1 round to the most,
    RIGHT adds 10 up to the most, LEFT takes 10 down to 1), with the range the box allows."""
    return ("UP and DOWN change the amount by 1, RIGHT and LEFT by 10 (from 1 to %d). "
            "A chooses it, B cancels." % most)


def _bag_submenu_text(sig: _Signals) -> str | None:
    """'<item> is selected.' and the submenu's entries (sContextMenuItemsPtr, labels from
    sItemMenuContextActions) with the cursor (sMenu)."""
    b = sig.bridge
    count = b.read8(sig.a.context_count)
    ptr = b.read32(sig.a.context_items_ptr)
    if not 0 < count <= 4 or not _pointer_ok(ptr):
        return None
    labels = _menu_action_labels(sig, sig.a.context_actions, b.read_range(ptr, count))
    if labels is None:
        return None
    item = sig.profile.item_rom_names.get(b.read16(sig.a.item_id_var))
    head = "%s is selected." % item if item else None
    return _join(head, _column(sig, labels, _menu_cursor(sig), head))


def _summary(sig: _Signals) -> ModeState:
    """The POKEMON summary screen's info pages (Task_InputHandler_Info). Opened by the evolution scene (the move to
    forget, WP7.93) it is not a battle's, although gMain.inBattle is still set after the battle the evolution
    followed."""
    mode = BATTLE if sig.in_battle and not sig.has_task("Task_EvolutionScene") else OTHER
    ptr = sig.bridge.read32(sig.a.summary_ptr)
    state = sig.bridge.read8(ptr + SUMMARY_STATE) if ptr >> 24 == 0x02 else None
    if sig.has_task("Task_InputHandler_SelectOrForgetMove"):
        # Learning a fifth move: pick the move to forget (or the new one, to give up).
        move_state = sig.bridge.read8(ptr + SUMMARY_SELECT_MOVE_STATE) if ptr >> 24 == 0x02 else None
        ready = move_state == SUMMARY_FORGET_INPUT and not sig.fade
        refusal = _cannot_forget(sig, ptr) if ptr >> 24 == 0x02 else None
        return _state(mode, "forget_move", ready, MENU, _summary_text(sig, ptr, forget=True), sig,
                      "summary screen, move to forget, selectMoveInputHandlerState %s" % move_state,
                      **({"cannot_forget": refusal} if refusal else {}))
    if sig.fade or sig.has_task("Task_PokeSum_FlipPages") or sig.has_task("Task_PokeSum_SwitchDisplayedPokemon"):
        return _state(mode, "summary", False, None, None, sig, "summary screen: fade or page change running")
    if sig.has_task("Task_InputHandler_Info") and state == SUMMARY_HANDLE_INPUT:
        return _state(mode, "summary", True, MENU, _summary_text(sig, ptr), sig,
                      "summary screen takes input (state3270 2)")
    if sig.has_task("Task_HandleInput_SelectMove"):
        move_state = sig.bridge.read8(ptr + SUMMARY_SELECT_MOVE_STATE) if ptr >> 24 == 0x02 else None
        picked = _picked_move(sig, ptr)
        return _state(mode, "summary", move_state == 0, MENU, _summary_text(sig, ptr, cursor=True), sig,
                      "summary move details, selectMoveInputHandlerState %s" % move_state,
                      **({"picked": picked} if picked else {}))
    return _state(mode, "summary", False, None, None, sig, "summary screen state3270 %s" % state)


NUM_TECHNICAL_MACHINES = 50     # sTMHMMoves: the TMs, then the HMs
HMS_CHECKED = 7                 # IsMoveHm (src/party_menu.c): HM01 to HM07 (NUM_HIDDEN_MACHINES - 1: not DIVE)
PSS_MODE_FORGET_MOVE = 3        # PSS_MODE_FORGET_MOVE (include/pokemon_summary_screen.h)
# MOVE_CUT, MOVE_FLY, MOVE_SURF, MOVE_STRENGTH, MOVE_FLASH, MOVE_ROCK_SMASH, MOVE_WATERFALL (include/constants/moves.h):
# HM01 to HM07 in sTMHMMoves (a test checks them against the ROM's table)
HM_MOVES = frozenset({15, 19, 57, 70, 148, 249, 127})


def _cannot_forget(sig: _Signals, ptr: int) -> str | None:
    """What the game says if A is pressed now on the move to forget: "HM moves can't be forgotten now." when the
    cursor is on an HM's move (PokeSum_CanForgetSelectedMove: IsMoveHm, unless the summary's mode is
    PSS_MODE_FORGET_MOVE; a level-up or a TM's fifth move opens it in PSS_MODE_SELECT_MOVE), printed in the box below
    the moves with no state of its own to read afterwards (selectMoveInputHandlerState 5 back to 2 in two frames);
    None otherwise (WP2.29)."""
    b = sig.bridge
    # read in this order so that a screen with no HM under the cursor reads nothing it did not read before
    cursor = b.read8(sig.a.summary_move_cursor)
    if cursor >= 4:
        return None
    move = b.read16(ptr + SUMMARY_MOVE_IDS + 2 * cursor)
    if move not in HM_MOVES or move not in _hm_moves(sig):    # the constants first: no ROM read for other moves
        return None
    if b.read8(ptr + SUMMARY_MODE) == PSS_MODE_FORGET_MOVE:      # the Move Deleter's (party_menu_specials.c)
        return None
    return _one_line(_string_at(sig, sig.a.text_hm_cant_forget)) or None


def _hm_moves(sig: _Signals) -> tuple[int, ...]:
    """The moves IsMoveHm counts (sTMHMMoves after the TMs), from the ROM."""
    return struct.unpack("<%dH" % HMS_CHECKED, sig.bridge.read_range(sig.a.tmhm_moves + 2 * NUM_TECHNICAL_MACHINES,
                                                                      2 * HMS_CHECKED))


def _picked_move(sig: _Signals, ptr: int) -> str | None:
    """The name of the move picked up on the summary's list of moves, to change places with another
    (Task_HandleInput_SelectMove: A sets isSwappingMoves and sMoveSwapCursorPos), or None (item 137)."""
    b = sig.bridge
    if ptr >> 24 != 0x02 or not b.read8(ptr + SUMMARY_SWAPPING):
        return None
    at = b.read8(sig.a.summary_swap_cursor)
    move = b.read16(ptr + SUMMARY_MOVE_IDS + 2 * at) if at < 4 else 0
    return sig.profile.move_rom_names.get(move, "?%d" % move) if move else None


def _summary_text(sig: _Signals, ptr: int, *, forget: bool = False, cursor: bool = False) -> str | None:
    """A compact summary page: the Pokémon, the page, and what the page is about (stats on
    SKILLS, moves on the move pages; with the cursor on the move details page and when
    choosing a move to forget, where the fifth entry is the move to learn)."""
    if ptr >> 24 != 0x02:
        return None
    b = sig.bridge
    mon = b.read_range(ptr + SUMMARY_MON, POKEMON_SIZE)
    name = _shown_name(mon)
    if mon[BOX_FLAGS] & FLAG_IS_EGG:                # one page, with no numbers (WP2.30)
        return _join(name, SUMMARY_PAGES[0], SUMMARY_DETAILS_KEYS)
    head = "%s Lv%d" % (name, mon[POKEMON_LEVEL])
    page = b.read8(ptr + SUMMARY_PAGE)
    moves = struct.unpack("<5H", b.read_range(ptr + SUMMARY_MOVE_IDS, 10))
    names = sig.profile.move_rom_names
    labels = [names.get(m, "?%d" % m) if m else "-" for m in moves[:4]]
    if forget and not moves[4]:
        # WP7.74: the Move Deleter's screen (PSS_MODE_FORGET_MOVE, no fifth move id) has no move to learn; it had read
        # "- (new)" as if a move were being learned (Terra T9823). Its fifth row is CANCEL (PokeSum_PrintMoveNames
        # draws gFameCheckerText_Cancel there outside PSS_MODE_SELECT_MOVE; the review of Dec 12, 2026).
        labels = labels + ["CANCEL"]
        _offer(sig, [Choice(label) for label in labels], b.read8(sig.a.summary_move_cursor),
               head + ": choose a move to forget")
        return _join(head + ": choose a move to forget", _choices(labels, b.read8(sig.a.summary_move_cursor)))
    if forget:
        new = names.get(moves[4], "?%d" % moves[4])
        labels.append("%s (new)" % new)
        _offer(sig, [Choice(label) for label in labels[:4]] + [Choice(new, "(new)")],
               b.read8(sig.a.summary_move_cursor), head + ": choose a move to forget")
        return _join(head + ": choose a move to forget",
                     _choices(labels, b.read8(sig.a.summary_move_cursor)))
    if page >= len(SUMMARY_PAGES):
        return head
    lines = [head, SUMMARY_PAGES[page]]
    if page == 1:   # PSS_PAGE_SKILLS
        hp, max_hp = struct.unpack_from("<HH", mon, POKEMON_HP)
        atk, dfn, spe, spa, spd = struct.unpack_from("<5H", mon, POKEMON_STATS)
        lines.append("HP %d/%d, ATTACK %d, DEFENSE %d, SP. ATK %d, SP. DEF %d, SPEED %d"
                     % (hp, max_hp, atk, dfn, spa, spd, spe))
    elif page >= 2 and cursor:
        lines.append(_choices(labels + ["CANCEL"], b.read8(sig.a.summary_move_cursor)))
    elif page >= 2:
        lines += labels
    if page == 3 and cursor:
        picked = _picked_move(sig, ptr)
        lines.append(SUMMARY_PICKED_KEYS.format(picked) if picked
                     else SUMMARY_LIST_KEYS_BATTLE if sig.in_battle else SUMMARY_LIST_KEYS)
    else:
        lines.append(SUMMARY_DETAILS_KEYS if page == 3 else SUMMARY_MOVES_KEYS if page == 2 else SUMMARY_KEYS)
    return "\n".join(lines)


SUMMARY_KEYS = "LEFT and RIGHT turn the page. B goes back."
SUMMARY_DETAILS_KEYS = "B goes back."
"""How a summary page is left (Task_InputHandler_Info, Task_HandleInput_SelectMove): WP2.30. The page has no menu and
its text named no way out; a small model stayed on it for over 70 turns."""
SUMMARY_MOVES_KEYS = "LEFT turns the page. A puts a cursor on the moves. B goes back."
SUMMARY_LIST_KEYS = ("A picks up the move under the cursor, to change its place in the list. B, or A on CANCEL, goes back "
                     "to the page without a cursor.")
SUMMARY_LIST_KEYS_BATTLE = "B, or A on CANCEL, goes back to the page without a cursor."
SUMMARY_PICKED_KEYS = ("{0} is picked up, and CANCEL cannot be reached until it is put down: A on another move makes the "
                       "two change places, B puts {0} down.")
"""The moves' pages (Task_HandleInput_SelectMove; item 137). On the screen they say "PAGE, A DETAIL" and "PICK, A SWITCH",
and a picked-up move has a second cursor of its own. Until Dec 14, 2026 the text was the same before and after the A that
picked a move up ("Nothing changed after A"), and the first B only put it down: Qwen3.5 9B stayed on this screen for 165
of 300 turns, counting DOWN presses to a CANCEL it could not reach."""


SUMMARY_CUR_PP_STRS = 0x30B8    # PokeSummary.moveCurPpStrBufs[5][11] (summary at 0x3028; verified on the screen)
SUMMARY_MAX_PP_STRS = 0x30F0    # PokeSummary.moveMaxPpStrBufs[5][11]
SUMMARY_PP_STR = 11


def forget_move_pp(bridge, profile, ms: ModeState) -> ModeState:
    """The move to forget as the screen draws it: each move with its PP now and at most ("WATER GUN  PP 21/25", from
    the summary screen's own strings, ``BufferMonMoveI``: the move to learn shows its full PP) and its type (the icon
    ``PokeSum_DrawMoveTypeIcons`` draws beside every move), and, for the move under the cursor, the POWER, ACCURACY
    and effect text ``PokeSum_PrintSelectedMoveStats`` prints beside and below the list (nothing for the Move
    Deleter's CANCEL). Under ``menu_choice`` every entry carries its PP as ``info`` and the rest as ``about`` (WP7.91,
    as WP2.19 and WP2.20 did for items and TMs). WP7.75: the list had move names only; WP7.91: it had no type,
    power, accuracy or effect text, and models overwrote attacks with field moves on PP alone ("Frenzy Plant has no
    PP left, so I'll replace it with Cut", Terra T11465). Applied by ``facts.read_facts`` and the executor's menu
    reading, so ``read_mode``'s recorded reads still serve it; ``ms`` as it is for any other screen."""
    if ms.detail != "forget_move" or ms.text is None:
        return ms
    ptr = bridge.read32(profile.symbol("sMonSummaryScreen"))
    if not _pointer_ok(ptr):
        return ms
    cur = bridge.read_range(ptr + SUMMARY_CUR_PP_STRS, 5 * SUMMARY_PP_STR)
    top = bridge.read_range(ptr + SUMMARY_MAX_PP_STRS, 5 * SUMMARY_PP_STR)
    moves = struct.unpack("<5H", bridge.read_range(ptr + SUMMARY_MOVE_IDS, 10))
    sig = _MoveSig(bridge, profile)
    pp, kinds, abouts = [], [], []
    for i in range(5):
        a = gtext.decode(cur[i * SUMMARY_PP_STR:(i + 1) * SUMMARY_PP_STR])
        b = gtext.decode(top[i * SUMMARY_PP_STR:(i + 1) * SUMMARY_PP_STR])
        pp.append(f"PP {a}/{b}" if moves[i] and a.isdigit() and b.isdigit() else None)
        kind = _move_type_name(sig, moves[i]) if moves[i] else None
        kinds.append(f"TYPE {kind}" if kind else None)
        abouts.append(move_about(sig, moves[i]) if moves[i] else "")
    lines = ms.text.split("\n")
    head, rows = lines[:1], lines[1:]
    for i in range(min(5, len(rows))):
        extra = [w for w in (pp[i], kinds[i]) if w]
        if extra:
            rows[i] = "  ".join([rows[i], *extra])  # columns of their own: two spaces, as ``cursor_label`` reads them
    cursor = bridge.read8(sig.a.summary_move_cursor)
    shown = None
    if 0 <= cursor < 5 and moves[cursor] and cursor < len(rows):
        name = profile.move_rom_names.get(moves[cursor], "?%d" % moves[cursor])
        shown = _described(name, move_about(sig, moves[cursor], with_type=False))
    from dataclasses import replace
    menu = ms.menu
    if menu is not None:
        menu = replace(menu, choices=tuple(
            replace(c, info=f"{c.info} {pp[i]}".strip() if pp[i] else c.info, about=abouts[i] or c.about)
            if i < 5 else c for i, c in enumerate(menu.choices)))
    return replace(ms, text="\n".join(head + rows + ([shown] if shown else [])), menu=menu)


class _MoveSig:
    """What the move helpers read through (``bridge``, ``a``, ``profile``), for a reading made outside ``read_mode``."""

    def __init__(self, bridge, profile):
        self.bridge, self.profile, self.a = bridge, profile, _addresses(profile)


def move_description(sig, move: int) -> str:
    """The effect text the game shows for a move (``gMoveDescriptionPointers[move - 1]``), on one line; "" when it
    cannot be read."""
    if not 0 < move < BATTLE_MOVE_COUNT:
        return ""
    return _one_line(_string_at(sig, sig.bridge.read32(sig.a.move_descriptions + 4 * (move - 1)),
                                limit=DESCRIPTION_READ))


def move_about(sig, move: int, *, with_type: bool = True) -> str:
    """What the summary screen shows of a move besides its name and PP (WP7.91): its type (the icon), POWER and
    ACCURACY ("---" for a power under 2 or an accuracy of 0, ``BufferMonMoveI``) and its effect text:
    "TYPE GRASS, POWER 55, ACCURACY 95. Leaves are launched to slash at the foe. It has a high critical-hit ratio."
    Values the game draws only, never a judgement; "" for no move."""
    if not 0 < move < BATTLE_MOVE_COUNT:
        return ""
    raw = sig.bridge.read_range(sig.a.battle_moves + BATTLE_MOVE_SIZE * move, BATTLE_MOVE_PP + 1)
    power = str(raw[BATTLE_MOVE_POWER]) if raw[BATTLE_MOVE_POWER] >= 2 else "---"
    accuracy = str(raw[BATTLE_MOVE_ACCURACY]) if raw[BATTLE_MOVE_ACCURACY] else "---"
    kind = _move_type_name(sig, move) if with_type else None
    values = ", ".join([*([f"TYPE {kind}"] if kind else []), f"POWER {power}", f"ACCURACY {accuracy}"])
    return _join(f"{values}.", move_description(sig, move) or None).replace("\n", " ")


def _buy_menu(sig: _Signals) -> ModeState:
    """The Mart's buy screen (CB2_BuyMenu, src/shop.c): the list, the quantity box, the price
    question and the thank-you message."""
    a, b = sig.a, sig.bridge
    if sig.fade:
        return _state(OTHER, "shop_list", False, None, None, sig, "buy menu: palette fade running")
    if sig.has_task("Task_ContinueTaskAfterMessagePrints"):
        return _state(OTHER, "dialog", False, None, _message_window_text(sig), sig, "buy menu: message printing",
                      printing=bool(sig.printers))
    shop = sig.task("Task_BuyHowManyDialogueHandleInput")
    if shop is not None:
        item = shop[SHOP_ITEM_ID] & 0xFFFF
        name = sig.profile.item_rom_names.get(item, "?")
        message = _string_at(sig, a.text_certainly_how_many, mapping={"STR_VAR_1": name})
        price = b.read32(a.shop_data + SHOP_ITEM_PRICE)
        most = b.read16(a.shop_data + SHOP_MAX_QUANTITY)
        return _state(OTHER, "quantity", True, MENU,
                      _join(message, "Quantity: x%02d, %s" % (shop[SHOP_ITEM_COUNT], _money(price)),
                            _quantity_controls(most)), sig,
                      "Task_BuyHowManyDialogueHandleInput")
    if sig.has_task("Task_CallYesOrNoCallback"):
        ready = not sig.printers and _yes_no_open(sig)
        return _state(OTHER, "yes_no", ready, MENU, _yes_no_text(sig, _message_window_text(sig), _menu_cursor(sig)),
                      sig, "buy menu yes/no box (Task_CallYesOrNoCallback)")
    if sig.has_task("Task_ReturnToItemListAfterItemPurchase"):
        return _state(OTHER, "dialog", True, ADVANCE_TEXT, _string_at(sig, a.text_here_you_go), sig,
                      "Task_ReturnToItemListAfterItemPurchase")
    if sig.has_task("Task_BuyMenu"):
        lst = _list_menu(sig, all_labels=sig.want_menu)
        text = None
        if lst is not None:
            def about(index: int) -> str:
                # BuyMenuPrintItemDescriptionAndShowItemIcon: the description, "Quit shopping." on CANCEL
                if index == LIST_CANCEL_INDEX:
                    return _one_line(_string_at(sig, a.text_quit_shopping))
                return _item_description(sig, index)

            labels = [label if label is None or index == LIST_CANCEL_INDEX
                      else "%s %s" % (label, _money(_item_price(sig, index))) for label, index in lst["entries"]]
            cursor = lst["cursor"]
            shown = None
            if 0 <= cursor < len(lst["entries"]):
                shown = _described(lst["entries"][cursor][0], about(lst["entries"][cursor][1]))
            text = _join(_list_text(labels, cursor, lst["first"], lst["shown"]), shown)
            if sig.want_menu:
                _offer(sig, [Choice(label, "" if index == LIST_CANCEL_INDEX else _money(_item_price(sig, index)),
                                    about=about(index)) for label, index in lst["entries"]], cursor)
        return _state(OTHER, "shop_list", True, MENU, text, sig, "Task_BuyMenu")
    return _state(OTHER, "shop_list", False, None, None, sig, "buy menu, no input task")


def _dex_caught(index: int) -> str:
    """" (caught)" for a species entry of a Pokédex list whose ball icon the list draws (``index`` holds the entry's
    flags over the species: 1 << 16 seen, 1 << 17 caught)."""
    return " (caught)" if index > 0 and index >> 17 & 1 else ""


def _dex_register(sig: _Signals) -> ModeState:
    """The Pokédex page a newly caught species gets (Task_DexScreen_RegisterMonToPokedex): its data page, with only
    "NEXT" below. A or B closes it once its zoom-in has finished (state 11)."""
    from harness.gen3 import pokedex
    mode = BATTLE if sig.in_battle else OTHER
    b, profile = sig.bridge, sig.profile
    ptr = b.read32(sig.a.pokedex_ptr)
    if ptr >> 24 != 0x02:
        return _state(mode, "pokedex", False, None, None, sig, "Pokédex page: no screen data")
    state, species = b.read8(ptr + DEX_STATE), b.read16(ptr + DEX_SPECIES)
    ready = state == DEX_REGISTER_WAIT and not sig.fade
    name = pokedex.title(b, profile, species) if ready else None
    text = "\n".join([f"POKéDEX data page: {name} (new entry)", *pokedex.data_lines(b, profile, species),
                      DEX_NEW_KEYS]) if name else None
    return _state(mode, "pokedex", ready, ADVANCE_TEXT, text, sig, "Pokédex page of a new entry, state %d" % state,
                  dex=("data", name))


def _dex_page(sig: _Signals, ptr: int, area: bool, from_list: bool) -> tuple[str | None, str | None]:
    """(text, "No. 244 ENTEI") of a species' page in the Pokédex (WP7.84): the data page as drawn (question marks for
    what a species only seen does not show), or with ``area`` the AREA page: the places with a red mark, by the names
    the town map has for them, or the page's own AREA UNKNOWN. ``from_list``: the page was opened from the numerical
    list, where UP and DOWN turn to another species' page and leaving goes back to the list."""
    from harness.gen3 import pokedex
    b, profile = sig.bridge, sig.profile
    species = b.read16(ptr + DEX_SPECIES)
    name = pokedex.title(b, profile, species)
    if name is None:
        return None, None
    back = "the list" if from_list else "the habitat's page"
    if not area:
        more = " UP and DOWN turn to the Pokémon seen before and after it." if from_list else ""
        return "\n".join([f"POKéDEX data page: {name}", *pokedex.data_lines(b, profile, species),
                          f"START: CRY. A: NEXT DATA (its AREA page). B: CANCEL (back to {back}).{more}"]), name
    task = sig.task_raw.get(sig.a.fn["Task_ShowAreaMarkers"])
    places = pokedex.marked_places(b, profile, task) if task is not None else None
    if places is None:
        where = None
    else:
        where = "Marked on the map: " + ", ".join(places) if places else "AREA UNKNOWN"
    types = pokedex.type_words(b, profile, species)
    return _join(f"POKéDEX AREA page: {name}", f"Type: {types}" if types else None, where,
                 f"START: CRY. A: CANCEL (back to {back}). B: PREVIOUS DATA (the data page)."), name


def _dex_list(sig: _Signals, ready: bool) -> tuple[str | None, str | None]:
    """(text, entry under the cursor) of a list of species (the numerical and the A TO Z, TYPE, LIGHTEST and SMALLEST
    ones): nine entries on screen, each with its number and, when caught, its ball icon (WP2.30). LEFT and RIGHT move
    the cursor nine entries, stopping at the list's ends. With ``menu=True`` every Pokémon the list names can be
    chosen by its whole name, on screen or not (WP7.84: Terra turned 25 pages to No. 244 five times)."""
    from harness.gen3 import pokedex
    lst = _list_menu(sig)
    if lst is None:
        return None, None
    b, profile, entries = sig.bridge, sig.profile, lst["entries"]
    species = [index & 0xFFFF for _label, index in entries]
    table = struct.unpack("<%dH" % max(species, default=0),
                          b.read_range(profile.symbol("sSpeciesToNationalPokedexNum"), 2 * max(species, default=0)))
    numbers = [pokedex.number(table[s - 1] if s else 0) for s in species]

    def label(i: int) -> str:
        seen = entries[i][1] >> 16 & 1
        return f"{numbers[i]} {profile.species_rom_names.get(species[i], '?') if seen else DEX_UNSEEN}"

    first, end, cursor = lst["first"], min(lst["first"] + lst["shown"], len(entries)), lst["cursor"]
    shown = [label(i) + _dex_caught(entries[i][1]) if first <= i < end else None for i in range(len(entries))]
    listed = _list_text(shown, cursor, first, lst["shown"])
    if ready and sig.want_menu:
        choices = []
        for i in range(len(entries)):
            full, name = label(i), profile.species_rom_names.get(species[i], "?")
            seen = entries[i][1] >> 16 & 1
            choices.append(Choice(full, _dex_caught(entries[i][1]).strip(), names=(
                name, f"{name} (caught)", numbers[i], numbers[i][4:]) if seen else ()))
        named = [c for c in (choices[cursor:cursor + 1] + choices[first:end] + choices) if c.names]
        _offer(sig, choices, cursor, page=lst["shown"], shown_as=_join("POKéDEX", listed), note=DEX_LIST_CHOOSE,
               example=named[0].names[0] if named else None)
    return _join("POKéDEX", listed, DEX_LIST_KEYS), (shown[cursor] if first <= cursor < end else None)


def _dex_habitat(sig: _Signals, ptr: int, ready: bool) -> tuple[str, str | None]:
    """(text, heading) of a habitat's page (Task_DexScreen_CategorySubmenu, state 5; WP7.84, it had no text): its
    heading, the one to four Pokémon drawn on it, the cursor's marked."""
    from harness.gen3 import pokedex
    from harness.gen3.reader import Reader
    b, profile = sig.bridge, sig.profile
    heading, species, cursor = pokedex.habitat_page(b, profile, ptr, Reader(b, profile).national_dex())
    caught = [pokedex.seen_caught(b, profile, pokedex.dex_number(b, profile, s))[1] for s in species]
    labels = [pokedex.title(b, profile, s) or "?" for s in species]
    drawn = _choices([label + (" (caught)" if c else "") for label, c in zip(labels, caught)], cursor)
    if ready:
        _offer(sig, [Choice(label, "(caught)" if c else "", at=(0, i)) for i, (label, c) in enumerate(zip(labels, caught))],
               cursor, f"POKéDEX habitat page: {heading}", layout=GRID, note=DEX_HABITAT_KEYS, shown_as=drawn)
    return _join(f"POKéDEX habitat page: {heading}", drawn, DEX_HABITAT_KEYS), heading


def _pokedex(sig: _Signals) -> ModeState:
    """The Pokédex opened from the start menu (CB2_PokedexScreen): its list screens and pages,
    each a task with a state that reads keys (DEX_INPUT_STATES). ``debug["dex"]`` is which of them is up and what it
    is about, for the feedback: ("contents", None), ("list", the entry under the cursor), ("habitat", its heading),
    ("data" or "area", "No. 244 ENTEI")."""
    if sig.has_task("Task_DexScreen_RegisterMonToPokedex"):
        return _dex_register(sig)
    ptr = sig.bridge.read32(sig.a.pokedex_ptr)
    if ptr >> 24 != 0x02:
        return _state(OTHER, "pokedex", False, None, None, sig, "Pokédex: no screen data")
    state = sig.bridge.read8(ptr + DEX_STATE)
    for task, states in DEX_INPUT_STATES:
        if not sig.has_task(task):
            continue
        ready = state in states and not sig.fade and not sig.lagging
        text = None
        dex: tuple[str, str | None] | None = None
        if not ready:
            pass
        elif task == "Task_DexScreen_ShowMonPage" or task == "Task_DexScreen_CategorySubmenu" and state != 5:
            area = state in DEX_AREA_STATES
            text, name = _dex_page(sig, ptr, area, task == "Task_DexScreen_ShowMonPage")
            dex = ("area" if area else "data", name)
        elif task == "Task_DexScreen_CategorySubmenu":
            text, heading = _dex_habitat(sig, ptr, ready)
            dex = ("habitat", heading)
        elif task != "Task_PokedexScreen":
            text, on = _dex_list(sig, ready)
            dex = ("list", on)
        else:
            lst = _list_menu(sig, all_labels=sig.want_menu)
            dex = ("contents", None)
            if lst is not None:
                labels = [label for label, _index in lst["entries"]]
                text = _join("POKéDEX", _list_text(labels, lst["cursor"], lst["first"], lst["shown"]))
                # the table of contents takes choose (WP2.30); its headings (LIST_HEADER) are no entries
                real = [(i, label) for i, (label, index) in enumerate(lst["entries"]) if index != LIST_HEADER]
                _offer(sig, [label for _i, label in real],
                       next((n for n, (i, _l) in enumerate(real) if i == lst["cursor"]), None), "POKéDEX")
        return _state(OTHER, "pokedex", ready, MENU, text, sig, "Pokédex %s state %d" % (task, state), dex=dex)
    return _state(OTHER, "pokedex", False, None, None, sig, "Pokédex: no known task")


def _naming_screen(sig: _Signals) -> ModeState:
    """The naming screen (src/naming_screen.c): input while Task_NamingScreen is in
    STATE_HANDLE_INPUT and Task_HandleInput is enabled. The text gives the title, the name
    typed so far and what is under the cursor (a key, or the page/BACK/OK buttons)."""
    mode = BATTLE if sig.in_battle else OTHER
    b = sig.bridge
    ptr = b.read32(sig.a.naming_ptr)
    keys = sig.task("Task_HandleInput")
    if ptr >> 24 != 0x02 or not sig.has_task("Task_NamingScreen") or keys is None:
        return _state(mode, "naming_screen", False, None, None, sig, "naming screen opening or closing")
    state = b.read8(ptr + NAMING_STATE)
    ready = state == NAMING_STATE_HANDLE_INPUT and keys[0] == NAMING_INPUT_ENABLED and not sig.fade
    return _state(mode, "naming_screen", ready, MENU, _naming_text(sig, ptr), sig,
                  "naming screen state %d, input state %d" % (state, keys[0]))


def _naming_text(sig: _Signals, ptr: int) -> str | None:
    b = sig.bridge
    template = b.read32(ptr + NAMING_TEMPLATE)
    if not _pointer_ok(template):
        return None
    max_chars = b.read8(template + NAMING_TEMPLATE_MAX_CHARS)
    title = _string_at(sig, b.read32(template + NAMING_TEMPLATE_TITLE))
    if title is not None and b.read8(ptr + NAMING_TEMPLATE_NUM) in NAMING_MON_TEMPLATES:
        # DrawMonTextEntryBox: the species name, then the title ("'s nickname?")
        title = sig.profile.species_rom_names.get(b.read16(ptr + NAMING_SPECIES), "?") + title
    raw = b.read_range(ptr + NAMING_TEXT, 16)
    end = raw.find(bytes([gtext.EOS]))
    name = gtext.decode(raw[:end + 1]) if end >= 0 else gtext.decode(raw)
    page = b.read8(ptr + NAMING_PAGE)
    sprite = sig.a.sprites + SPRITE_SIZE * b.read8(ptr + NAMING_CURSOR_SPRITE)
    x, y = struct.unpack("<hh", b.read_range(sprite + SPRITE_DATA, 4))
    if page >= len(NAMING_PAGE_KEYBOARD):
        return None
    keyboard = NAMING_PAGE_KEYBOARD[page]
    columns = b.read8(sig.a.page_columns + keyboard)
    if not 0 < columns <= NAMING_KEYBOARD_COLUMNS or not 0 <= x <= columns or not 0 <= y < NAMING_KEYBOARD_ROWS:
        return None
    # The keyboard as drawn: four rows of keys (sKeyboardChars; 0 is the space key), and the
    # button column on the right: the page button (named after the page it swaps to,
    # sPageToNextKeyboardId), BACK and OK. The cursor's x == columns is the button column.
    chars = b.read_range(sig.a.keyboard_chars + keyboard * NAMING_KEYBOARD_ROWS * NAMING_KEYBOARD_COLUMNS,
                         NAMING_KEYBOARD_ROWS * NAMING_KEYBOARD_COLUMNS)
    buttons = ["page button (to %s)" % NAMING_PAGE_NAMES[(page + 1) % len(NAMING_PAGE_NAMES)]] \
        + ["%s button" % label for label in NAMING_BUTTONS[1:]]
    rows = []
    for row in range(NAMING_KEYBOARD_ROWS):
        keys = []
        for col in range(columns):
            char = chars[row * NAMING_KEYBOARD_COLUMNS + col]
            keys.append("space" if char == 0 else gtext.decode(bytes([char, gtext.EOS])))
        rows.append(keys + [buttons[row] if row < len(buttons) else None])
    return "\n".join([title or "Naming screen",
                      "Name so far: %s (%d of %d letters)" % (name or "(empty)", len(name), max_chars),
                      "Keyboard: %s" % NAMING_PAGE_NAMES[page],
                      grid(rows, (y, x)),
                      NAMING_LABELS])


NAMING_DEST = 0x1E30            # u8 *destBuffer: where OK saves the name (SaveInputText)
NAMING_PERSONALITY = 0x1E38     # u32 monPersonality
NAMING_BUTTON_ROWS = ("page", "BACK", "OK")   # the button column's rows (cursor y when x == columns)


@dataclass(frozen=True)
class NamingState:
    """The naming screen as the ``type`` action drives it (WP7.40), read from ``sNamingScreen``."""

    title: str | None
    name: str                   # the name typed so far (textBuffer)
    max_chars: int              # the template's maxChars: 7 for the player and the rival, 10 for a Pokémon
    keyboard: int               # KEYBOARD_* shown: 0 lower, 1 UPPER, 2 others (NAMING_PAGE_KEYBOARD)
    columns: int                # key columns of that keyboard; the cursor's x == columns is the button column
    cursor: tuple[int, int]     # (x, y) of the cursor sprite
    keys: tuple[tuple[tuple[str, ...], ...], ...]   # per keyboard, its rows of key glyphs (" " for the space key)
    template: int               # NAMING_SCREEN_*: 0 player, 1 box, 2 caught Pokémon, 3 nickname, 4 rival
    dest: int                   # destBuffer
    species: int
    personality: int
    ready: bool                 # STATE_HANDLE_INPUT with input enabled and no fade: keys are read

    @property
    def on_ok(self) -> bool:
        return self.cursor == (self.columns, NAMING_BUTTON_ROWS.index("OK"))


def naming_state(bridge, profile) -> NamingState | None:
    """The naming screen now, or None when it is not open (or not readable). Reads RAM only."""
    a = _addresses(profile)
    sig = _Signals(bridge, profile, a)
    if not sig.is_(sig.cb2, "CB2_NamingScreen"):
        return None
    ptr = bridge.read32(a.naming_ptr)
    keys_task = sig.task("Task_HandleInput")
    if ptr >> 24 != 0x02 or not sig.has_task("Task_NamingScreen") or keys_task is None:
        return None
    template = bridge.read32(ptr + NAMING_TEMPLATE)
    page = bridge.read8(ptr + NAMING_PAGE)
    if not _pointer_ok(template) or page >= len(NAMING_PAGE_KEYBOARD):
        return None
    title = _string_at(sig, bridge.read32(template + NAMING_TEMPLATE_TITLE))
    template_num = bridge.read8(ptr + NAMING_TEMPLATE_NUM)
    species = bridge.read16(ptr + NAMING_SPECIES)
    if title is not None and template_num in NAMING_MON_TEMPLATES:
        title = profile.species_rom_names.get(species, "?") + title
    raw = bridge.read_range(ptr + NAMING_TEXT, 16)
    end = raw.find(bytes([gtext.EOS]))
    name = gtext.decode(raw[:end + 1]) if end >= 0 else gtext.decode(raw)
    sprite = a.sprites + SPRITE_SIZE * bridge.read8(ptr + NAMING_CURSOR_SPRITE)
    x, y = struct.unpack("<hh", bridge.read_range(sprite + SPRITE_DATA, 4))
    keyboard = NAMING_PAGE_KEYBOARD[page]
    chars = bridge.read_range(a.keyboard_chars, len(NAMING_PAGE_KEYBOARD) * NAMING_KEYBOARD_ROWS * NAMING_KEYBOARD_COLUMNS)
    keys = []
    for kb in range(len(NAMING_PAGE_KEYBOARD)):
        cols = bridge.read8(a.page_columns + kb)
        base = kb * NAMING_KEYBOARD_ROWS * NAMING_KEYBOARD_COLUMNS
        keys.append(tuple(tuple(gtext.decode(bytes([chars[base + r * NAMING_KEYBOARD_COLUMNS + c], gtext.EOS]))
                                for c in range(cols)) for r in range(NAMING_KEYBOARD_ROWS)))
    ready = (bridge.read8(ptr + NAMING_STATE) == NAMING_STATE_HANDLE_INPUT and keys_task[0] == NAMING_INPUT_ENABLED
             and not sig.fade and not sig.lagging)
    return NamingState(title, name, bridge.read8(template + NAMING_TEMPLATE_MAX_CHARS), keyboard,
                       bridge.read8(a.page_columns + keyboard), (x, y), tuple(keys), template_num,
                       bridge.read32(ptr + NAMING_DEST), species, bridge.read32(ptr + NAMING_PERSONALITY), ready)


NAMING_LABELS = ('Labels on the screen: "+MOVE  A OK  B BACK" along the top; SELECT under the page button, '
                 "B BUTTON under BACK, START under OK.")
"""The naming screen's control labels, as drawn on every naming screen (WP7.25): the banner is
``gText_MoveOkBack`` ("{DPAD_ANY}MOVE {A_BUTTON}OK {B_BUTTON}BACK", ``PrintControls`` in
src/naming_screen.c), the three under the buttons are part of the screen's graphics. Until WP7.25
the text named the OK button but not that START moves the cursor to it (``HandleKeyboardEvent``),
which the screen shows."""


# --- The new-game intro (WP7.40) ----------------------------------------------------------------

# struct OakSpeechResources (src/oak_speech.c): four pointers, then these.
OAK_NAMED = 0x10                # u16 hasPlayerBeenNamed: TRUE from the rival's question on
OAK_PAGE = 0x12                 # u16 currentPage: the CONTROLS page or the Pikachu page shown (0, 1, 2)
MAIN_STATE = 0x438              # u8 gMain.state (include/main.h): the Pikachu pages keep their own state in it
PIKACHU_INPUT_STATE = 1         # PIKACHU_INTRO_HANDLE_INPUT
CONTROLS_PAGES = 3              # NUM_CONTROLS_GUIDE_PAGES
CONTROLS_STRINGS_PER_PAGE = 3   # CONTROLS_GUIDE_STRINGS_PER_PAGE: pages 2 and 3, each string beside a button picture
CONTROLS_PICTURES = (("+Control Pad", "A Button", "B Button"),
                     ("START Button", "SELECT Button", "L Button and R Button"))
"""The button pictures beside the strings of CONTROLS pages 2 and 3 (sControlsGuide_Tilemap_Page2
and _Page3, graphics/oak_speech/controls_guide_page_*.bin), in the strings' order. Read from the
frames, not from RAM: the pictures are part of the page's background."""
PIKACHU_PAGES = 3               # NUM_PIKACHU_INTRO_PAGES
NAME_CHOICES = 4                # ARRAY_COUNT(sRivalNameChoices): PrintNameChoiceOptions lists NEW NAME and these


def _intro_string(sig: _Signals, name: str, index: int | None = None) -> str | None:
    """A string of the intro: the one at ``name``, or entry ``index`` of the pointer table there."""
    ptr = sig.a.intro_texts[name]
    if index is not None:
        ptr = sig.bridge.read32(ptr + 4 * index)
    return _string_at(sig, ptr, limit=320)


CREDITS_WAITBUTTON = 17         # src/credits.c CREDITSSCENE_WAITBUTTON: "THE END" shown, A (or 600 frames) ends it
CREDITS_TEXT = ("The end credits are rolling. The game plays them by itself and shows places from your journey as "
                "scenery: you are not there, and keys do nothing until they end.")
CREDITS_END_TEXT = ("The end credits are over: THE END is on the screen. A closes it, and the game then restarts "
                    "from its title screen (it also does so by itself after a short wait).")
HALL_OF_FAME_TEXT = ("The Hall of Fame: the game is entering your team into the Hall of Fame. Keys do nothing until "
                     "it waits for A.")
HALL_OF_FAME_WAIT_TEXT = "The Hall of Fame: you are shown as LEAGUE CHAMPION with your team. A goes on."
"""The Hall of Fame and the end credits (WP7.88: Terra, Dec 14, 2026, T32144 to T32216, read them as ``unknown``, the
credits' scenery maps as places entered: "Pressed A: entered Viridian City", "The game moved you from (18,16) to
(31,29)", about 70 turns of A, B and START)."""


def _credits(sig: _Signals) -> ModeState:
    """The end credits (``CB2_Credits``, src/credits.c): detail ``credits``, idle only while ``sCreditsMgr->mainseqno``
    is ``CREDITSSCENE_WAITBUTTON`` ("THE END", the one state that reads a key) and no fade runs. Their scenery scenes
    load real maps (``Overworld_DoScrollSceneForCredits`` warps the save block there), so ``debug['scenery']`` is set:
    the facts then read no place (``facts.read_facts``). ``RollCredits`` ends with ``SoftReset``, back to the title."""
    ptr = sig.bridge.read32(sig.a.credits_ptr)
    seq = sig.bridge.read8(ptr) if ptr >> 24 == 0x02 else None
    if seq == CREDITS_WAITBUTTON:
        return _state(OTHER, "credits", not sig.fade, MENU, CREDITS_END_TEXT, sig, "the end credits: THE END",
                      scenery=True)
    return _state(OTHER, "credits", False, None, CREDITS_TEXT, sig, f"the end credits, scene state {seq}",
                  scenery=True)


def _hall_of_fame(sig: _Signals) -> ModeState | None:
    """The Hall of Fame after the Champion (src/hall_of_fame.c: ``CB2_HofIdle`` while the ceremony's tasks run):
    detail ``hall_of_fame``, idle while ``Task_Hof_ExitOnKeyPressed`` waits for A ("LEAGUE CHAMPION!"). None for the
    Hall of Fame PC's viewer, which runs on the same callback with tasks of its own (they come after
    ``Task_Hof_HandleExit`` in the ROM; still read as ``unknown``)."""
    if sig.has_task("Task_Hof_ExitOnKeyPressed"):
        return _state(OTHER, "hall_of_fame", not sig.fade, MENU, HALL_OF_FAME_WAIT_TEXT, sig,
                      "the Hall of Fame, waiting for A")
    first, last = sig.a.hof_tasks
    if sig.tasks and not any(first <= func <= last for func in sig.tasks):
        return None
    return _state(OTHER, "hall_of_fame", False, None, HALL_OF_FAME_TEXT, sig, "the Hall of Fame")


MAIN_MENU_TYPES = {0: ("gText_NewGame",), 1: ("gText_Continue", "gText_NewGame"),
                   2: ("gText_Continue", "gText_NewGame", "gText_MysteryGift")}
"""The main menu's entries by ``tMenuType`` (src/main_menu.c: MAIN_MENU_NEWGAME, _CONTINUE, _MYSTERYGIFT)."""


def _main_menu(sig: _Signals) -> ModeState:
    """The main menu after the title screen (WP7.75; src/main_menu.c): CONTINUE, NEW GAME and MYSTERY GIFT as
    ``tMenuType`` (task data[0]) lists them, the cursor at ``tCursorPos`` (data[1]); detail ``main_menu``, idle
    while ``Task_HandleMenuInput`` takes keys and no fade runs. It had read as the new-game intro."""
    data = sig.task("Task_MainMenuHandleInput")
    if data is None:
        return _state(OTHER, "main_menu", False, None, None, sig, "the main menu, not taking keys yet")
    labels = [_string_at(sig, sig.a.main_menu_texts[n]) for n in MAIN_MENU_TYPES.get(data[0], ())]
    cursor = data[1]
    if not labels or None in labels or not 0 <= cursor < len(labels):
        return _state(OTHER, "main_menu", False, None, None, sig, "the main menu, type %s cursor %s" % (data[0], cursor))
    return _state(OTHER, "main_menu", not sig.fade, MENU, _column(sig, labels, cursor), sig,
                  "the main menu, type %d" % data[0])


def _new_game(sig: _Signals) -> ModeState:
    """The new-game intro (``CB2_NewGameScene``, src/oak_speech.c), from the CONTROLS pages to the
    closing scene (WP7.40). Its screens:

    - The CONTROLS guide (three pages, ``Task_ControlsGuide_HandleInput``: A next, B back from page 2)
      and the three pages of text over Pikachu (``Task_PikachuIntro_HandleInput`` in gMain.state 1):
      detail ``dialog``, idle once no fade runs, waiting for A like a text box. The text is the page's
      strings from the ROM, with the top bar's "CONTROLS" and "[A]NEXT" / "[A]NEXT [B]BACK".
    - Oak's text: a printer, read as any text box (``_text_wait``, detail ``dialog``).
    - "Are you a boy? Or are you a girl?" (``Task_OakSpeech_HandleGenderInput``): BOY / GIRL,
      detail ``multichoice``, no wrap.
    - The rival's name list (``Task_OakSpeech_HandleRivalNameInput``): NEW NAME and the four preset
      names, detail ``multichoice``; Menu_ProcessInput wraps. In FireRed the player gets no list: "What
      is it?" goes straight to the naming screen.
    - "Right... So your name is X." and "...Er, was it X?" with YES / NO
      (``Task_OakSpeech_HandleConfirmNameInput``): detail ``yes_no``.
    - Anything else (Nidoran's ball, the pictures sliding and fading, the closing shrink): ``cutscene``,
      never idle.

    The box under the menus is Oak's last message (``_intro_message``).
    ``debug['player_named']``: the player's name is chosen (``hasPlayerBeenNamed``, set when Oak turns
    to the rival); before that the save block holds no name, or the random default the naming screen
    starts from."""
    b = sig.bridge
    res = b.read32(sig.a.oak_ptr)
    ok = res >> 24 == 0x02
    named = bool(b.read16(res + OAK_NAMED)) if ok else False
    page = b.read16(res + OAK_PAGE) if ok else None
    extra = {"player_named": named}
    if sig.has_task("Task_ControlsGuide_HandleInput"):
        text = _controls_text(sig, page) if page is not None else None
        return _state(OTHER, "dialog", not sig.fade and text is not None, ADVANCE_TEXT, text, sig,
                      "the CONTROLS guide, page %s" % page, intro_page=True, **extra)
    if sig.has_task("Task_PikachuIntro_HandleInput"):
        state = b.read8(sig.a.main + MAIN_STATE)
        ready = state == PIKACHU_INPUT_STATE and not sig.fade
        text = _pikachu_text(sig, page) if ready and page is not None else None
        return _state(OTHER, "dialog", ready and text is not None, ADVANCE_TEXT, text, sig,
                      "the Pikachu pages, page %s, state %d" % (page, state), intro_page=True, **extra)
    if sig.has_task("Task_OakSpeech_HandleGenderInput"):
        message = _intro_message(sig)
        labels = [_intro_string(sig, "gText_Boy"), _intro_string(sig, "gText_Girl")]
        text = _join(message, _column(sig, labels, _menu_cursor(sig), message)) if None not in labels else None
        return _state(OTHER, "multichoice", not sig.printers and not sig.fade, MENU, text, sig,
                      "the intro's BOY / GIRL question", **extra)
    if sig.has_task("Task_OakSpeech_HandleRivalNameInput"):
        message = _intro_message(sig)
        labels = _name_choices(sig, named)
        text = _join(message, _column(sig, labels, _menu_cursor(sig), message, wraps=True)) if labels else None
        return _state(OTHER, "multichoice", not sig.printers and not sig.fade, MENU, text, sig,
                      "the intro's list of names", **extra)
    if sig.has_task("Task_OakSpeech_HandleConfirmNameInput"):
        message = _intro_message(sig)
        ready = not sig.printers and not sig.fade and _yes_no_open(sig)
        return _state(OTHER, "yes_no", ready, MENU, _yes_no_text(sig, message, _menu_cursor(sig)), sig,
                      "the intro's name check", **extra)
    found = _text_wait(sig, OTHER, "dialog", "the new-game intro, text")
    if found is not None:
        found.debug.update(extra)
        return found
    return _state(OTHER, "cutscene", False, None, None, sig, "the new-game intro, a scene playing", **extra)


MAP_HEADER_LAYOUT = 0x00        # struct MapHeader: const struct MapLayout *mapLayout


def before_world(bridge, profile) -> tuple[bool, bool]:
    """``(intro, named)``: ``intro`` is True while no map has been loaded since power-on
    (``gMapHeader.mapLayout`` is NULL until the first map loads: the new-game intro, its naming
    screens and the title before it), when the save blocks hold no place, party or bag yet and the
    map number reads 0.0 (MAP_BATTLE_COLOSSEUM_2P). ``named``: the intro's player name is chosen
    (``sOakSpeechResources->hasPlayerBeenNamed``); False outside the intro. Reads RAM only."""
    a = _addresses(profile)
    if _pointer_ok(bridge.read32(a.map_header + MAP_HEADER_LAYOUT)):
        return False, False
    res = bridge.read32(a.oak_ptr)
    return True, res >> 24 == 0x02 and bool(bridge.read16(res + OAK_NAMED))


def _intro_message(sig: _Signals) -> str | None:
    """Oak's box in the intro: what printer 0 is drawing, else the last box of gStringVar4.
    OakSpeechPrintMessage expands every message of the intro into gStringVar4 before it prints it
    (nothing else of the intro writes the buffer), and "Your rival's name, what was it now?" prints at
    speed 0, through sTempTextPrinter, so no printer's position says where it ended
    (``_box_message_checked`` finds nothing there)."""
    p = sig.printers.get(0)
    if p is not None:
        return _printer_text(sig, p.current, finished=False, waiting=p.waiting)
    base, size = sig.a.string_var4
    raw = sig.bridge.read_range(base, size)
    end = raw.find(bytes([gtext.EOS]))
    return visible_box_text(raw[:end]) or None if end > 0 else None


def _controls_text(sig: _Signals, page: int) -> str | None:
    """A CONTROLS page as drawn: the top bar (page 1: "CONTROLS" and "[A]NEXT"; pages 2 and 3:
    "[A]NEXT [B]BACK" alone, TopBarWindowPrintString), then page 1's text, or the three strings of
    page 2 or 3, each after the button its picture shows (``CONTROLS_PICTURES``)."""
    if not 0 <= page < CONTROLS_PAGES:
        return None
    if page == 0:
        title, hint = _intro_string(sig, "gText_Controls"), _intro_string(sig, "gText_ABUTTONNext")
        lines = ["%s    %s" % (title, hint) if title and hint else None,
                 _intro_string(sig, "gControlsGuide_Text_Intro")]
    else:
        lines = [_intro_string(sig, "gText_ABUTTONNext_BBUTTONBack")]
        for i, picture in enumerate(CONTROLS_PICTURES[page - 1]):
            body = _intro_string(sig, "sControlsGuide_Pages2And3_Strings", (page - 1) * CONTROLS_STRINGS_PER_PAGE + i)
            lines.append("%s: %s" % (picture, _one_line(body)) if body is not None else None)
    return None if None in lines else "\n".join(lines)


def _pikachu_text(sig: _Signals, page: int) -> str | None:
    """A page of the text over Pikachu, after the top bar's "[A]NEXT" (page 1) or "[A]NEXT [B]BACK"."""
    if not 0 <= page < PIKACHU_PAGES:
        return None
    hint = _intro_string(sig, "gText_ABUTTONNext" if page == 0 else "gText_ABUTTONNext_BBUTTONBack")
    body = _intro_string(sig, "sPikachuIntro_Strings", page)
    return None if hint is None or body is None else "%s\n%s" % (hint, body)


def _name_choices(sig: _Signals, named: bool) -> list[str] | None:
    """NEW NAME and the preset names PrintNameChoiceOptions lists: the rival's once the player is
    named, else the first four of the player's gender's list (a path FireRed's intro never takes)."""
    if named:
        table = "sRivalNameChoices"
    else:
        gender = sig.bridge.read8(sig.bridge.read32(sig.a.save_block2_ptr) + SB2_PLAYER_GENDER)
        table = "sFemaleNameChoices" if gender else "sMaleNameChoices"
    labels = [_intro_string(sig, "gOtherText_NewName"), *(_intro_string(sig, table, i) for i in range(NAME_CHOICES))]
    return None if None in labels else labels


# --- The PC (WP2.16) -------------------------------------------------------------------------

def _pc_text(sig: _Signals, name: str, **mapping) -> str | None:
    """A PC string from the ROM, its placeholders filled (``STR_VAR_1`` and so on)."""
    return _string_at(sig, sig.a.pc_texts[name], mapping=mapping or None)


def _at_pc_menu(sig: _Signals) -> bool:
    """The script waits after ``special CreatePCMenu`` (EventScript_PCMainMenu, data/scripts/pc.inc):
    its pointer sits between that label and the next one."""
    ptr = sig.bridge.read32(sig.a.ctx + SCRIPT_CTX_SCRIPT_PTR)
    start, end = sig.a.pc_script
    return start <= ptr < end


SCR_WAITBUTTON, SCR_BRAILLE = 0x6D, 0x78       # waitbuttonpress, braillemessage (data/script_cmd_table.inc)
BRAILLE_WAIT_SIZE = 20          # braillemessage_wait: setvar, braillemessage, getbraillestringwidth, call (5 bytes each)


BRAILLE_HEAD = "(A text written in Braille"


def _braille_text(sig: _Signals) -> str | None:
    """What is said of a Braille page the field script shows and waits on (WP2.30), None when it waits on something
    else. The dots are drawn at once from the ROM with the Braille font, so no text buffer holds them: the buffers
    still held the text before (Terra T18872 read "RED put the RUBY in the KEY ITEMS POCKET." at a wall of Braille,
    T21551 to T21568 nothing at all on sixteen pages). They are not translated: the page number and what A does are
    all that is said. The macro braillemessage_wait always has another page after it; a page with a plain
    waitbuttonpress is the last."""
    b = sig.bridge
    ptr = b.read32(sig.a.ctx + SCRIPT_CTX_SCRIPT_PTR)
    if not _pointer_ok(ptr):
        return None
    more = ptr == sig.a.braille_wait + 4                  # past special BrailleCursorToggle; waitbuttonpress
    if more:
        depth = b.read8(sig.a.ctx)                        # stackDepth; stack[] follows scriptPtr
        ptr = b.read32(sig.a.ctx + SCRIPT_CTX_SCRIPT_PTR + 4 * depth)
        if not 0 < depth <= 20 or not _pointer_ok(ptr):
            return None
        last = ptr - BRAILLE_WAIT_SIZE
    else:
        code = b.read_range(ptr - 6, 6)                   # braillemessage TEXT (u32); waitbuttonpress
        if code[0] != SCR_BRAILLE or code[5] != SCR_WAITBUTTON:
            return None
        last = ptr - 6
    page = 1                                              # the pages before it in the same script
    start = last if more else last - BRAILLE_WAIT_SIZE
    if more:
        start -= BRAILLE_WAIT_SIZE
    while page < 100 and b.read8(start + 5) == SCR_BRAILLE \
            and b.read32(start + 16) == sig.a.braille_wait:
        page, start = page + 1, start - BRAILLE_WAIT_SIZE
    sig.extra_debug["braille"] = page
    which = f"page {page} of it is open" if more or page > 1 else "it is on the screen"
    return f"{BRAILLE_HEAD}: {which}. {'A goes on to the next page' if more else 'A closes it'}.)"


def _ferry_labels(sig: _Signals) -> list[str] | None:
    """The entries of a Seagallop harbour's list (WP2.30), built as DrawSeagallopDestinationMenu builds them
    (src/script_menu.c): VAR_0x8004 is the harbour the player is at, left out; VAR_0x8005 the page (0: the first
    four places from VERMILION on, 1: the last three), then OTHER, the other page, and EXIT. None when the script
    does not wait after that special, or the count is not the menu's. Before, the list read "Where do you want to
    sail?" alone, choose could not name an entry and a page turned by OTHER was "nothing changed" (Terra T18915 to
    T18916, T21622 to T21625)."""
    b, a = sig.bridge, sig.a
    ptr = b.read32(a.ctx + SCRIPT_CTX_SCRIPT_PTR)
    if not _pointer_ok(ptr):
        return None
    cmd = b.read_range(ptr - 4, 4)               # special SPECIAL_ID (u16); waitstate
    if cmd[0] != SCR_SPECIAL or cmd[3] != SCR_WAITSTATE \
            or b.read32(a.specials + 4 * int.from_bytes(cmd[1:3], "little")) != a.ferry_menu | 1:
        return None
    here, page = (b.read16(b.read32(a.special_vars + 4 * i)) for i in (4, 5))
    first, count = (FERRY_FIVE if here < FERRY_FIVE else FERRY_FIVE - 1, 3) if page == 1 else (0, 4)
    places = [p % FERRY_PLACES for p in range(first, first + FERRY_PLACES) if p % FERRY_PLACES != here][:count]
    labels = [_string_at(sig, b.read32(a.ferry_names + 4 * p)) for p in places]
    labels += [_string_at(sig, a.text_other), _string_at(sig, a.text_exit)]
    if None in labels or b.read_range(a.menu, 6)[MENU_MAX_POS] + 1 != len(labels):
        return None
    return labels


def _pc_choice_text(sig: _Signals) -> str | None:
    """"Which PC should be accessed?" and its entries, built as CreatePCMenuWindow builds them
    (src/script_menu.c): SOMEONE'S PC (BILL'S PC once FLAG_SYS_NOT_SOMEONES_PC is set), the
    player's PC, PROF. OAK's PC with the Pokédex, HALL OF FAME after the game is cleared, LOG OFF.
    None when the count does not match the menu's (sMenu.maxCursorPos + 1)."""
    from harness.gen3.reader import Reader
    flag = Reader(sig.bridge, sig.profile).flag
    names = ["gText_BillSPc" if flag(PC_FLAG_NOT_SOMEONES) else "gText_SomeoneSPc", "gText_SPc"]
    if flag(PC_FLAG_GAME_CLEAR):
        names += ["gText_ProfOakSPc", "gText_HallOfFame_2"]
    elif flag(PC_FLAG_POKEDEX):
        names.append("gText_ProfOakSPc")
    names.append("gText_LogOff")
    raw = sig.bridge.read_range(sig.a.menu, 6)
    if raw[MENU_MAX_POS] + 1 != len(names):
        return None
    labels = [_pc_text(sig, name, PLAYER=_player_name(sig)) for name in names]
    if None in labels:
        return None
    message = _box_message_checked(sig) or _pc_text(sig, "Text_AccessWhichPC")
    return _join(message, _column(sig, labels, _menu_cursor(sig), message))


def _grid_choice_text(sig: _Signals) -> str | None:
    """The entries of a script's ``multichoicegrid`` box as the screen lays them out
    (ScriptMenu_MultichoiceGrid, src/script_menu.c): entry i in row i // columns, column
    i % columns, the cursor at sMenu.cursorPos. The list is the command's multichoiceId, read
    from the command the script stopped after. None when that is not a multichoicegrid or the
    grid does not match the list."""
    b = sig.bridge
    ptr = b.read32(sig.a.ctx + SCRIPT_CTX_SCRIPT_PTR)
    if ptr >> 24 not in (0x08, 0x09):
        return None
    cmd = b.read_range(ptr - SCR_MULTICHOICE_GRID_LEN, SCR_MULTICHOICE_GRID_LEN)
    if cmd[0] != SCR_MULTICHOICE_GRID or cmd[3] >= sig.a.multichoice_count:
        return None
    entry = b.read_range(sig.a.multichoice_lists + MULTICHOICE_LIST_SIZE * cmd[3], MULTICHOICE_LIST_SIZE)
    table, count = struct.unpack_from("<I", entry, 0)[0], entry[4]
    menu = b.read_range(sig.a.menu, MENU_ROWS + 1)
    cols, rows = menu[MENU_COLUMNS], menu[MENU_ROWS]
    if not _pointer_ok(table) or cols != cmd[4] or not 0 < cols * rows <= count <= 16:
        return None
    labels = _menu_action_labels(sig, table, range(cols * rows))
    if labels is None:
        return None
    cursor = _menu_cursor(sig)
    # The cursor moves without wrapping (WP2.17); the message above it is the caller's.
    _offer(sig, [Choice(label, at=divmod(i, cols)) for i, label in enumerate(labels)], cursor,
           _box_message_checked(sig), layout=GRID)
    return grid([labels[r * cols:(r + 1) * cols] for r in range(rows)],
                divmod(cursor, cols) if 0 <= cursor < cols * rows else None)


def _town_map(sig: _Signals) -> ModeState:
    """The town map on a wall (``CB2_RegionMap``, src/region_map.c; WP2.17: the Viridian school and
    the Pokémon Center have one, and it read as a screen the harness cannot read): the name of the
    place under the cursor, as the screen's name box shows it, or that there is none. Takes input in
    ``Task_RegionMap``'s state 3 while the cursor is not moving; B (or A on the cancel button) closes
    it. The Sevii maps' switch button and the dungeon previews are not offered on the field's map."""
    b, a = sig.bridge, sig.a
    region, cursor = b.read32(a.region_map_ptr), b.read32(a.map_cursor_ptr)
    if sig.has_task("Task_FlyMap") or (region >> 24 == 0x02 and b.read8(region + REGION_MAP_TYPE) == REGION_MAP_TYPE_FLY):
        return _fly_map(sig, region, cursor)
    if region >> 24 != 0x02 or cursor >> 24 != 0x02 or not sig.has_task("Task_RegionMap"):
        return _state(OTHER, "town_map", False, None, None, sig, "town map loading")
    state = b.read8(region + REGION_MAP_MAIN_STATE)
    x, y = struct.unpack("<hh", b.read_range(cursor, 4))
    moving = struct.unpack("<H", b.read_range(cursor + MAP_CURSOR_MOVE_COUNTER, 2))[0]
    mapsec = struct.unpack("<H", b.read_range(cursor + MAP_CURSOR_MAPSEC, 2))[0]
    ready = state == REGION_MAP_INPUT_STATE and not moving and not sig.fade
    name = gtext.decode(b.read_range(region + REGION_MAP_NAME, REGION_MAP_NAME_LEN)) if mapsec != MAPSEC_NONE else ""
    if (x, y) == CANCEL_BUTTON:
        where = "the button that closes the map (A closes it)"
    else:     # the cursor's square, so that a move over unnamed ground still reads as a move
        where = f"{name or 'no named place'} (column {x}, row {y})"
    text = f"TOWN MAP. The cursor is on:\n> {where}\n{TOWN_MAP_KEYS}" if ready else None
    return _state(OTHER, "town_map", ready, MENU if ready else None, text, sig,
                  f"town map mainState {state}, cursor ({x},{y}) moving {moving}")


def fly_places(sig: "_Signals", selected: int) -> list[tuple[int, str, int, int]]:
    """The places the Fly map flies to now, as (map section, name, column, row): every section of the shown
    region's grid (``sRegionMapSections_*``, layer LAYER_MAP) that ``GetMapsecType`` gives
    MAPSECTYPE_VISITED, its flag in ``FLY_SECTIONS`` set; the name as the screen's name box shows it
    (``sMapNames``), the square the first one met in reading order. In the grid's reading order."""
    from harness.gen3.reader import Reader
    b, a = sig.bridge, sig.a
    if not 0 <= selected < len(a.region_sections):
        return []
    grid = b.read_range(a.region_sections[selected], MAP_GRID_WIDTH * MAP_GRID_HEIGHT)
    flag = Reader(b, sig.profile).flag
    out: list[tuple[int, str, int, int]] = []
    seen: set[int] = set()
    for i, sec in enumerate(grid):
        if sec in seen or sec not in FLY_SECTIONS:
            continue
        seen.add(sec)
        if not flag(FLY_SECTIONS[sec]):
            continue
        name = _string_at(sig, b.read32(a.map_names + 4 * (sec - MAPSEC_KANTO_START)))
        if name:
            out.append((sec, name, i % MAP_GRID_WIDTH, i // MAP_GRID_WIDTH))
    return out


def _fly_map(sig: _Signals, region: int, cursor: int) -> ModeState:
    """The Fly map (``CB2_RegionMap`` with ``Task_FlyMap``, src/region_map.c; WP2.28): opened by FLY from the
    party menu. It had been read as the town map still loading, so every press ran to the settle cap and
    the model never saw where the cursor was (Sol, Dec 8, 2026: 106 of 410 turns, T3702 to T3821). The text
    gives the place under the cursor as the name box shows it and whether A flies there, the places A flies
    to with their squares, and the keys. Takes input in ``sFlyMap->state`` 4 while the cursor is not moving.
    With ``menu=True`` the places are offered as a MAP-layout menu: ``choose`` moves the cursor one square
    at a time to the place and presses A only on a reading with the cursor on it."""
    b, a = sig.bridge, sig.a
    fly = b.read32(a.fly_map_ptr)
    if region >> 24 != 0x02 or cursor >> 24 != 0x02 or fly >> 24 != 0x02 or not sig.has_task("Task_FlyMap"):
        return _state(OTHER, "fly_map", False, None, None, sig, "Fly map loading or closing")
    state = b.read8(fly + FLY_MAP_STATE)
    x, y = struct.unpack("<hh", b.read_range(cursor, 4))
    moving = struct.unpack("<H", b.read_range(cursor + MAP_CURSOR_MOVE_COUNTER, 2))[0]
    mapsec = struct.unpack("<H", b.read_range(cursor + MAP_CURSOR_MAPSEC, 2))[0]
    ready = state == FLY_MAP_INPUT_STATE and not moving and not sig.fade
    why = f"Fly map state {state}, cursor ({x},{y}) moving {moving} mapsec {mapsec}"
    if not ready:
        return _state(OTHER, "fly_map", False, None, None, sig, why)
    places = fly_places(sig, b.read8(region + REGION_MAP_SELECTED))
    on = next((i for i, p in enumerate(places) if p[0] == mapsec), None)
    name = gtext.decode(b.read_range(region + REGION_MAP_NAME, REGION_MAP_NAME_LEN)) if mapsec != MAPSEC_NONE else ""
    if (x, y) == CANCEL_BUTTON:
        where, short = "the button that closes the map (A closes it)", "the button that closes the map"
    elif on is not None:
        where = f"{places[on][1]} (column {x}, row {y}): A flies here"
        short = f"{places[on][1]} (column {x}, row {y}), where A flies"
    else:
        where = f"{name or 'no named place'} (column {x}, row {y}): you cannot fly here"
        short = f"{name or 'no named place'} (column {x}, row {y}), where you cannot fly"
    listed = ", ".join(f"{n} (column {c}, row {r})" for _s, n, c, r in places) or "none"
    text = f"FLY MAP. The cursor is on:\n> {where}\nYou can fly to: {listed}.\n{FLY_MAP_KEYS}"
    _offer(sig, [Choice(n, f"(column {c}, row {r})", at=(r, c)) for _s, n, c, r in places], on,
           f"FLY MAP: the cursor is on {short}. Places you can fly to:", layout=MAP,
           note="B goes back to the Pokémon list.", spot=(y, x))
    return _state(OTHER, "fly_map", True, MENU, text, sig, why)


def easy_chat_word(sig: "_Signals", word: int) -> str | None:
    """The text of an Easy Chat word (CopyEasyChatWord, src/easy_chat.c): None for an empty slot
    (EC_WORD_UNDEFINED), the species or move name for those groups, else the group's own word;
    "???" for a word the game itself calls invalid."""
    if word == EC_WORD_UNDEFINED:
        return None
    group, index = word >> 9, word & 0x1FF
    b, profile = sig.bridge, sig.profile
    if group in EC_SPECIES_GROUPS:
        return profile.species_rom_names.get(index, "???")
    if group in EC_MOVE_GROUPS:
        return profile.move_rom_names.get(index, "???")
    if group >= EC_NUM_GROUPS:
        return "???"
    entry = b.read_range(sig.a.ec_groups + EC_GROUP_SIZE * group, EC_GROUP_SIZE)
    data, count = struct.unpack_from("<IH", entry, 0)
    if index >= count or not _pointer_ok(data):
        return "???"
    return _string_at(sig, b.read32(data + EC_WORD_INFO_SIZE * index)) or "???"


@dataclass(frozen=True)
class EasyChatState:
    """The Easy Chat screen as read from ``sEasyChatScreen`` (WP2.24), kept in a reading's
    ``debug['easy_chat']`` (as a dict) for the feedback."""

    kind: int                     # EASY_CHAT_TYPE_*: 0 the profile
    title: str | None             # "PROFILE"
    state: int                    # EC_STATE_*
    columns: int
    rows: int
    words: tuple[str | None, ...] # the phrase on screen, None for an empty slot
    saved: tuple[str | None, ...] # the phrase kept in the save block
    slot: int                     # the slot under the main cursor (0-based), or -1 on the footer
    footer: int                   # the footer button under the cursor (0 DEL. ALL, 1 CANCEL, 2 OK), or -1


def _ec_phrase(words) -> str:
    return " ".join(w for w in words if w) or "(no words)"


def _ec_noun(kind: int) -> str:
    return "profile" if kind == 0 else "message"


def _easy_chat(sig: _Signals) -> ModeState:
    """The Easy Chat screen (``CB2_EasyChatScreen``, src/easy_chat_2.c; WP2.24): the profile the
    Pewter City Pokémon Center woman asks for after YES (until WP2.24 "a screen the harness cannot
    read": Qwen 4 35B guessed buttons for 8 turns there in bench M2). Keys are read while
    ``Task_RunEasyChat`` is in its state 1 and no fade runs. The screen's own state
    (``sEasyChatScreen->state``) says what the keys do:

    - the phrase (``easy_chat``): its words in their rows, the footer DEL. ALL / CANCEL / OK, the
      instructions the screen shows, and what A, B and START do;
    - the word groups and the words of a group (``easy_chat``): the rows on screen with the box
      MODE / DELETE / CANCEL beside the groups, or the letters in alphabet mode;
    - its three yes/no questions (``easy_chat_yes_no``): "Quit editing?" (B, or CANCEL: YES leaves
      with the phrase kept unchanged), DEL. ALL's and OK's.

    Menus as choices: the phrase with its footer (a grid) and the yes/no questions. The groups and the
    words of a group are pressed by buttons."""
    b, a = sig.bridge, sig.a
    ptr = b.read32(a.ec_ptr)
    task = sig.task("Task_RunEasyChat")
    if ptr >> 24 != 0x02 or task is None:
        return _state(OTHER, "easy_chat", False, None, None, sig, "Easy Chat screen opening")
    raw = b.read_range(ptr, EC_SIZE)
    state = raw[EC_STATE]
    ready = task[0] == EC_TASK_INPUT and not sig.fade
    detail = "easy_chat_yes_no" if state in (EC_STATE_QUIT, EC_STATE_DELETE_ALL, EC_STATE_CONFIRM) else "easy_chat"
    ec, text = _easy_chat_text(sig, raw)
    if ec is not None:
        sig.extra_debug["easy_chat"] = ec.__dict__ | {"words": list(ec.words), "saved": list(ec.saved)}
    return _state(OTHER, detail, ready, MENU, text if ready else None, sig,
                  "Easy Chat task state %d, screen state %d" % (task[0], state))


def _easy_chat_text(sig: _Signals, raw: bytes) -> tuple[EasyChatState | None, str | None]:
    b, a = sig.bridge, sig.a
    kind, template, columns, rows, state = raw[EC_TYPE], raw[EC_TEMPLATE], raw[EC_COLUMNS], raw[EC_ROWS], raw[EC_STATE]
    count = raw[EC_NUM_WORDS]
    if template >= EC_TEMPLATES or not 0 < count <= 9 or columns * rows < count or not 0 < columns <= 3:
        return None, None
    tpl = a.ec_templates + EC_TEMPLATE_SIZE * template
    title = _string_at(sig, b.read32(tpl + EC_TEMPLATE_TITLE)) if b.read32(tpl + EC_TEMPLATE_TITLE) else None
    words = tuple(easy_chat_word(sig, w) for w in struct.unpack_from("<%dH" % count, raw, EC_BUFFER))
    saved_ptr = struct.unpack_from("<I", raw, EC_SAVED)[0]
    saved = tuple(easy_chat_word(sig, w) for w in struct.unpack("<%dH" % count, b.read_range(saved_ptr, 2 * count))) \
        if saved_ptr >> 24 in (0x02, 0x03) else words
    col, row = struct.unpack_from("<bb", raw, EC_MAIN_COLUMN)
    on_footer = row == rows
    slot = -1 if on_footer else row * columns + col
    ec = EasyChatState(kind, title, state, columns, rows, words, saved, slot, col if on_footer else -1)
    noun = _ec_noun(kind)
    name = title or noun.upper()
    # the phrase as drawn: its rows (PrintECFields), then the footer
    cells = [w if w is not None else "(empty)" for w in words]
    phrase_rows = [cells[r * columns:(r + 1) * columns] for r in range(rows) if r * columns < count]
    lines: list[str] = []
    if saved != words:
        unsaved = f'Not kept yet: your {noun} stays "{_ec_phrase(saved)}" unless you choose OK, then YES.'
    else:
        unsaved = None
    if state in (EC_STATE_FIELDS, EC_STATE_FOOTER):
        if state == EC_STATE_FIELDS and not 0 <= slot < count or state == EC_STATE_FOOTER and not 0 <= col < 3:
            return ec, None
        cursor = (rows, col) if state == EC_STATE_FOOTER else (row, col)
        instructions = " ".join(s for s in (_string_at(sig, b.read32(tpl + off)) for off in EC_TEMPLATE_INSTRUCTIONS)
                                if s)
        keys = (f'A on a word opens the lists of words to replace it. B, or A on CANCEL, asks "Quit editing?": '
                f'YES there closes this screen and leaves your {noun} unchanged. START, or A on OK, asks whether '
                f'to keep the {noun} as shown. A on DEL. ALL empties every word.')
        if all(w is None for w in words):      # Confirm_CreateYesNoMenu: an empty phrase asks to quit instead
            keys += ' With every word empty, START and OK ask "Quit editing?" instead.'
        lines.append(f"{name} (a {noun} made of words chosen from lists):")
        lines.append(grid(phrase_rows + [list(EC_FOOTER)], cursor))
        if instructions:
            lines.append(instructions)
        if unsaved:
            lines.append(unsaved)
        lines.append(keys)
        choices = [Choice(c if w is not None else f"EMPTY SLOT {i + 1}", at=divmod(i, columns))
                   for i, (w, c) in enumerate(zip(words, cells))]
        choices += [Choice(label, at=(rows, i)) for i, label in enumerate(EC_FOOTER)]
        _offer(sig, choices, count + col if state == EC_STATE_FOOTER else slot,
               _join(f'{name}: the {noun} on screen reads "{_ec_phrase(words)}".', unsaved), layout=GRID,
               note=(f'Choosing a word opens the lists of words to replace it. CANCEL asks "Quit editing?": YES there '
                     f'leaves your {noun} unchanged. '
                     # WP7.75: with every word empty OK asks "Quit editing?" too (Confirm_CreateYesNoMenu), as the
                     # text by buttons said; the menu's note had said OK keeps the empty phrase
                     + (f'With every word empty, OK asks "Quit editing?" too.' if all(w is None for w in words)
                        else f'OK asks whether to keep the {noun} as shown.')))
        return ec, "\n".join(lines)
    if state in (EC_STATE_GROUPS, EC_STATE_WORDS):
        if not 0 <= slot < count:
            return ec, None
        now = words[slot]
        which = f'word {slot + 1} of {count} (now {f"{chr(34)}{now}{chr(34)}" if now else "empty"})'
        head = f'{name}: the {noun} on screen reads "{_ec_phrase(words)}". Choosing a new {which}.'
    if state == EC_STATE_GROUPS:
        x, y = struct.unpack_from("<bb", raw, EC_GROUP_X)
        above = raw[EC_GROUP_ABOVE]
        if raw[EC_ALPHA]:
            rows_shown = [list(r) + [None] * (7 - len(r)) for r in EC_ALPHABET]
            for i, r in enumerate(rows_shown):
                r.append(EC_BOX[i] if i < len(EC_BOX) else None)
            cursor = (y, 7) if x < 0 else (y, x)
            listing = "Words by first letter:"
            more = []
            mode_key = "MODE (or SELECT) lists the words in groups instead"
            open_what = "a letter's words"
        else:
            sel = b.read32(a.ec_selection_ptr)
            if sel >> 24 != 0x02:
                return ec, None
            n = b.read16(sel)
            if not 0 < n <= EC_NUM_GROUPS:
                return ec, None
            groups = struct.unpack("<%dH" % n, b.read_range(sel + EC_SEL_GROUPS, 2 * n))
            names = [_string_at(sig, b.read32(a.ec_group_names + 4 * g)) if g < EC_NUM_GROUPS else None for g in groups]
            total_rows = (n - 1) // 2 + 1
            rows_shown = []
            for i in range(EC_VISIBLE_ROWS):
                r = above + i
                cell = [names[2 * r + c] if 2 * r + c < n else None for c in range(2)] if r < total_rows else [None, None]
                rows_shown.append(cell + [EC_BOX[i] if i < len(EC_BOX) else None])
            cursor = (y, 2) if x < 0 else (y, x)
            listing = "Groups of words:"
            more = ["(more above)" if above > 0 else None, "(more below)" if above + 4 <= total_rows - 1 else None]
            mode_key = "MODE (or SELECT) lists the words by first letter instead"
            open_what = "a group's list of words"
        body = grid(rows_shown, cursor)
        keys = (f"A opens {open_what}. {mode_key}. DELETE empties word {slot + 1}. "
                f"B, or A on CANCEL, goes back to the {noun}.")
        lines = [head, listing] + ([more[0]] if more and more[0] else []) + [body] \
            + ([more[1]] if more and more[1] else []) + ([unsaved] if unsaved else []) + [keys]
        return ec, "\n".join(lines)
    if state == EC_STATE_WORDS:
        sel = b.read32(a.ec_selection_ptr)
        if sel >> 24 != 0x02:
            return ec, None
        total = b.read16(sel + EC_SEL_TOTAL)
        if not 0 < total <= EC_MAX_WORDS:
            return ec, None
        x, y = struct.unpack_from("<bb", raw, EC_WORD_X)
        above, last_row = raw[EC_WORD_ABOVE], raw[EC_WORD_ROWS]
        first = 2 * above
        shown = struct.unpack("<%dH" % min(2 * EC_VISIBLE_ROWS, total - first),
                              b.read_range(sel + EC_SEL_ALL_WORDS + 2 * first, 2 * min(2 * EC_VISIBLE_ROWS, total - first)))
        labels = [easy_chat_word(sig, w) or "" for w in shown]
        rows_shown = [labels[2 * i:2 * i + 2] for i in range((len(labels) + 1) // 2)]
        if raw[EC_ALPHA]:
            gx, gy = struct.unpack_from("<bb", raw, EC_GROUP_X)
            letter = EC_ALPHABET[gy][gx] if 0 <= gy < 4 and 0 <= gx < len(EC_ALPHABET[gy]) else None
            listing = (f"Words starting with {letter}" if letter and letter != "others" else "Other words") \
                + f" ({total}):"
        else:
            gx, gy = struct.unpack_from("<bb", raw, EC_GROUP_X)
            index = 2 * (gy + raw[EC_GROUP_ABOVE]) + gx
            sel_n = b.read16(sel)
            group = b.read16(sel + EC_SEL_GROUPS + 2 * index) if 0 <= index < sel_n else None
            gname = _string_at(sig, b.read32(a.ec_group_names + 4 * group)) \
                if group is not None and group < EC_NUM_GROUPS else None
            listing = f"Words in {gname or 'this group'} ({total}):"
        body = grid(rows_shown, (y, x))
        keys = (f"A puts the word under the cursor in place of word {slot + 1}. START and SELECT scroll a page "
                f"up and down. B goes back to the groups.")
        lines = [head, listing] + (["(more above)"] if above else []) + [body] \
            + (["(more below)"] if above + 4 <= last_row else []) + ([unsaved] if unsaved else []) + [keys]
        return ec, "\n".join(lines)
    # the three yes/no questions (Cancel_, DelAll_, Confirm_HandleYesNoMenu)
    if state == EC_STATE_QUIT:
        message = _string_at(sig, a.ec_texts["gText_StopGivingPkmnMail" if kind == EC_TYPE_MAIL else "gText_QuitEditing"])
        after = f"YES closes this screen and leaves your {noun} unchanged; NO goes back."
    elif state == EC_STATE_DELETE_ALL:
        message = _join(_string_at(sig, a.ec_texts["gText_AllTextBeingEditedWill"]),
                        _string_at(sig, a.ec_texts["gText_BeDeletedThatOkay"]))
        message = message.replace("\n", " ") if message else None
        after = "YES empties every word; NO goes back."
    else:
        message = " ".join(s for s in (_string_at(sig, b.read32(tpl + off)) for off in EC_TEMPLATE_CONFIRM) if s)
        after = f"YES keeps this {noun} and closes the screen; NO goes back."
    if not message:
        return ec, None
    cursor = _menu_cursor(sig)
    shown = f'{name}: "{_ec_phrase(words)}"'
    return ec, _join(shown, message, _column(sig, ["YES", "NO"], cursor, f"{shown}\n{message}", wraps=False,
                                             note=after), after)


def _player_pc(sig: _Signals) -> ModeState | None:
    """The player's PC in the field (src/player_pc.c): the top menu (ITEM STORAGE, MAILBOX, TURN
    OFF) under "What would you like to do?", and item storage's menu (WITHDRAW ITEM, DEPOSIT ITEM,
    CANCEL) with the message for the entry under the cursor. None when neither runs."""
    a, b = sig.a, sig.bridge
    if sig.has_task("Task_TopMenuHandleInput_PlayerPc") or sig.has_task("Task_DrawPlayerPcTopMenu"):
        count = b.read8(a.pc_top_count)
        order_ptr = b.read32(a.pc_item_order)
        text = None
        if 0 < count <= PLAYER_PC_TOP_COUNT_MAX and _pointer_ok(order_ptr):
            labels = _menu_action_labels(sig, a.pc_top_actions, b.read_range(order_ptr, count))
            if labels is not None:
                message = _pc_text(sig, "gText_WhatWouldYouLikeToDo")
                text = _join(message, _column(sig, labels, _menu_cursor(sig), message))
        ready = sig.has_task("Task_TopMenuHandleInput_PlayerPc") and not sig.printing
        return _state(OTHER, "pc_menu", ready, MENU, text if ready else None, sig, "player's PC top menu")
    storage = sig.any_task("Task_TopMenu_ItemStorageSubmenu_HandleInput", "Task_ReturnToItemStorageSubmenu")
    if storage:
        cursor = _menu_cursor(sig)
        labels = _menu_action_labels(sig, a.pc_item_actions, range(PLAYER_PC_MENU_SIZE))
        text = None
        if labels is not None and 0 <= cursor < PLAYER_PC_MENU_SIZE:
            message = _string_at(sig, b.read32(a.pc_item_descriptions + 4 * cursor))
            text = _join(message, _choices(labels, cursor))
            if sig.want_menu:   # each entry with its own message, which the screen shows under the cursor
                infos = [_string_at(sig, b.read32(a.pc_item_descriptions + 4 * i)) for i in range(len(labels))]
                _offer(sig, [Choice(label, f"({' '.join(info.split())})" if info else "")
                             for label, info in zip(labels, infos)], cursor)
        # Task_ReturnToItemStorageSubmenu waits for the field to fade back in, then takes keys.
        ready = storage == "Task_TopMenu_ItemStorageSubmenu_HandleInput" and not sig.printing
        return _state(OTHER, "pc_item_storage", ready, MENU, text, sig, storage)
    going = sig.any_task("Task_WithdrawItem_WaitFadeAndGoToItemStorage", "Task_DepositItem_WaitFadeAndGoToBag")
    if going:
        return _state(OTHER, "transition", False, None, None, sig, going)
    return None


def _storage_menu(sig: _Signals, data: tuple[int, ...]) -> ModeState:
    """The Pokémon storage system's first menu (Task_PCMainMenu): its five entries with the cursor
    and, above them, the description of the entry under it; its two refusals ("Can't deposit the
    last POKéMON!", "Can't take any more POKéMON."), which A or B closes."""
    a, b = sig.a, sig.bridge
    state, option = data[STORAGE_MENU_STATE], data[STORAGE_MENU_OPTION]
    if state == STORAGE_MENU_ERROR:
        name = "gText_PartyFull" if data[STORAGE_MENU_INPUT] == STORAGE_OPTION_WITHDRAW else "gText_JustOnePkmn"
        return _state(OTHER, "dialog", not sig.printing, ADVANCE_TEXT, _pc_text(sig, name), sig,
                      "storage menu: a refusal waits for A or B")
    labels = _menu_action_labels(sig, a.storage_menu_texts, range(STORAGE_OPTIONS))
    text = None
    if labels is not None and 0 <= option < STORAGE_OPTIONS:
        desc = _string_at(sig, b.read32(a.storage_menu_texts + STORAGE_MENU_TEXT_SIZE * option + 4))
        text = _join(desc, _choices(labels, _menu_cursor(sig)))
        if sig.want_menu:   # each entry with its own description, which the screen shows for the cursor's
            infos = [_string_at(sig, b.read32(a.storage_menu_texts + STORAGE_MENU_TEXT_SIZE * i + 4))
                     for i in range(STORAGE_OPTIONS)]
            _offer(sig, [Choice(label, f"({' '.join(info.split())})" if info else "")
                         for label, info in zip(labels, infos)], _menu_cursor(sig))
    ready = state == STORAGE_MENU_INPUT_STATE and not sig.printing
    return _state(OTHER, "pc_storage_menu", ready, MENU, text if state >= STORAGE_MENU_FADE_IN else None, sig,
                  "Task_PCMainMenu state %d" % state)


def _item_pc(sig: _Signals) -> ModeState:
    """The PC's withdraw screen (ItemPc_MainCB, src/item_pc.c): the stored items with their
    quantities, the WITHDRAW / GIVE / CANCEL box, the quantity box and the messages."""
    a, b = sig.a, sig.bridge
    from harness.gen3.reader import Reader
    stacks = Reader(b, sig.profile).pc_items()

    def item(data) -> str:
        slot = data[ITEM_PC_SLOT]
        return sig.profile.item_rom_names.get(stacks[slot].item_id, "?") if 0 <= slot < len(stacks) else "?"

    if sig.has_task("Task_ContinueTaskAfterMessagePrints"):
        return _state(OTHER, "dialog", False, None, _message_window_text(sig), sig, "item PC: message printing",
                      printing=bool(sig.printers))
    waiting = sig.task("gTask_ItemPcWaitButtonAndExitSubmenu")
    if waiting is not None:     # "There is no POKéMON." printed by DisplayMessageAndContinueTask
        return _state(OTHER, "dialog", not sig.printing, ADVANCE_TEXT, _message_window_text(sig), sig,
                      "gTask_ItemPcWaitButtonAndExitSubmenu")
    busy = sig.any_task("Task_PCScreenEffect_TurnOn", "Task_PCScreenEffect_TurnOff", "Task_ItemPcTurnOff1",
                        "Task_ItemPcTurnOff2", "Task_ItemPcSubmenuInit")
    if sig.fade or busy:
        return _state(OTHER, "pc_items", False, None, None, sig, "item PC: %s" % (busy or "palette fade running"))
    done = sig.task("Task_ItemPcWaitButtonAndFinishWithdrawMultiple")
    if done is not None:        # drawn at once (speed 0), so no printer keeps it: rebuilt
        text = _pc_text(sig, "gText_WithdrewQuantItem", STR_VAR_1=item(done), STR_VAR_2=str(done[ITEM_PC_COUNT]))
        return _state(OTHER, "dialog", True, ADVANCE_TEXT, text, sig, "Task_ItemPcWaitButtonAndFinishWithdrawMultiple")
    if sig.has_task("Task_ItemPcWaitButtonWithdrawMultipleFailed"):
        return _state(OTHER, "dialog", True, ADVANCE_TEXT, _pc_text(sig, "gText_NoMoreRoomInBag"), sig,
                      "Task_ItemPcWaitButtonWithdrawMultipleFailed")
    quantity = sig.task("Task_ItemPcHandleWithdrawMultiple")
    if quantity is not None:
        message = _pc_text(sig, "gText_WithdrawHowMany", STR_VAR_1=item(quantity))
        return _state(OTHER, "quantity", True, MENU,
                      _join(message, "Quantity: x%03d" % quantity[ITEM_PC_COUNT],
                            _quantity_controls(quantity[ITEM_PC_MAX])), sig, "Task_ItemPcHandleWithdrawMultiple")
    submenu = sig.task("Task_ItemPcSubmenuRun")
    if submenu is not None:
        labels = _menu_action_labels(sig, a.item_pc_submenu, range(PLAYER_PC_MENU_SIZE))
        head = "%s is selected." % item(submenu)
        text = _join(head, _column(sig, labels, _menu_cursor(sig), head) if labels else None)
        return _state(OTHER, "pc_item_submenu", not sig.printing, MENU, text, sig, "Task_ItemPcSubmenuRun")
    task = sig.any_task("Task_ItemPcMain", "Task_ItemPcMoveItemModeRun")
    if task:
        moving = task == "Task_ItemPcMoveItemModeRun"
        lst = _list_menu(sig, all_labels=sig.want_menu and not moving)
        text = None
        if lst is not None:
            def about(index: int) -> str:
                # ItemPc_MoveCursorFunc: the description (a TM's move name), "Return to the PC." on CANCEL
                if 0 <= index < len(stacks):
                    return _item_description(sig, stacks[index].item_id, tm_move=True)
                return _one_line(_string_at(sig, a.text_return_to_pc))

            labels = [label if label is None or not 0 <= index < len(stacks)
                      else "%s x%d" % (label, stacks[index].quantity) for label, index in lst["entries"]]
            head = (_pc_text(sig, "gText_WithdrawItem") or "WITHDRAW ITEM").replace("\n", " ")
            cursor = lst["cursor"]
            shown = None
            if not moving:
                if sig.want_menu:
                    _offer(sig, [Choice(label, "x%d" % stacks[index].quantity if 0 <= index < len(stacks) else "",
                                        about=about(index)) for label, index in lst["entries"]], cursor, head)
                if 0 <= cursor < len(lst["entries"]):
                    shown = _described(lst["entries"][cursor][0], about(lst["entries"][cursor][1]))
            if moving:
                data = sig.task(task)
                head += "\nMoving %s: choose where to put it" % item(data)
            text = _join(head, _list_text(labels, cursor, lst["first"], lst["shown"]), shown)
        return _state(OTHER, "pc_items", not sig.printing, MENU, text, sig, task)
    return _state(OTHER, "pc_items", False, None, None, sig, "item PC, no input task")


def _poke_storage(sig: _Signals) -> ModeState:
    """The Pokémon storage box screen (CB2_PokeStorage; read since WP2.30, see ``boxes.py``): the box, the party
    column, the cursor and the hand (``pc_box``), the box of entries on a Pokémon or on the box's name
    (``pc_box_menu``), "which box" (``pc_which_box``), its yes/no questions (``yes_no``) and messages (``dialog``).
    Each is idle only in the step of its task that reads the keys. ``debug["pc_box"]`` holds the ``BoxView``, for
    the feedback."""
    from harness.gen3 import boxes
    a, b = sig.a, sig.bridge
    ptr = b.read32(a.storage_ptr)
    if not (_pointer_ok(ptr) and ptr >> 24 == 0x02):
        return _state(OTHER, "pc_box", False, None, None, sig, "box screen: gStorage not set")
    state, option = b.read_range(ptr + STORAGE_STATE, 2)
    busy = sig.any_task("Task_PCScreenEffect_TurnOn", "Task_PCScreenEffect_TurnOff")
    task = sig.any_task("Task_PokeStorageMain", "Task_OnSelectedMon", "Task_ShowMarkMenu", "Task_JumpBox", "Task_ShowItemInfo",
                        "Task_HandleBoxOptions", "Task_HandleWallpapers", *BOX_MESSAGE_STEPS)
    if busy or sig.fade or sig.printing or sig.lagging or task is None:
        return _state(OTHER, "pc_box", False, None, None, sig, "box screen busy (%s, state %d)" % (busy or task, state))
    why = "%s state %d" % (task, state)

    def message() -> str | None:
        return _string_at(sig, ptr + boxes.S_ACTION_TEXT, limit=boxes.ACTION_TEXT_SIZE)

    view = None
    if (task == "Task_PokeStorageMain" and state == 0) or state in BOX_MESSAGE_STEPS.get(task, ()) \
            or BOX_YES_NO_STEPS.get(task) == state or state in BOX_MENU_STEPS.get(task, ()) \
            or (task, state) in (("Task_ShowMarkMenu", 1), ("Task_JumpBox", 1), ("Task_DepositMenu", 1),
                                 ("Task_ShowItemInfo", 4)):
        view = boxes.read_boxes(b, sig.profile)
    if view is None:
        return _state(OTHER, "pc_box", False, None, None, sig, "box screen busy (%s)" % why)
    sig.extra_debug["pc_box"] = view
    if BOX_YES_NO_STEPS.get(task) == state:
        mon = view.hand or view.under()
        asks = message()
        if task == "Task_ReleaseMon" and mon is not None:       # the screen shows which beside the question
            asks = _join(asks, f"The Pokémon shown is {mon.text}.")
        return _state(OTHER, "yes_no", _yes_no_open(sig), MENU, _yes_no_text(sig, asks, _menu_cursor(sig)), sig,
                      "%s yes/no box" % task)
    if state in BOX_MESSAGE_STEPS.get(task, ()):
        return _state(OTHER, "dialog", True, ADVANCE_TEXT, message(), sig, "box screen message, " + why)
    if task == "Task_ShowItemInfo":
        item = b.read16(ptr + (boxes.S_MOVING_ITEM if view.hand_item else boxes.S_DISPLAY_ITEM))
        return _state(OTHER, "dialog", True, ADVANCE_TEXT, _item_description(sig, item) or None, sig, why)
    if task in BOX_MENU_STEPS:
        count = min(b.read8(ptr + boxes.S_MENU_COUNT), 7)
        labels = [_string_at(sig, b.read32(ptr + boxes.S_MENU_ITEMS + 8 * i)) or "?" for i in range(count)]
        asks = message()
        # HandleMenuInput: Menu_ProcessInput, which wraps
        return _state(OTHER, "pc_box_menu", True, MENU,
                      _join(asks, _column(sig, labels, _menu_cursor(sig), asks, wraps=True)), sig, why)
    if task == "Task_ShowMarkMenu":
        raw = b.read_range(ptr + boxes.S_MARK_MENU + 5, 5)
        labels = [f"{name}: {'on' if on else 'off'}" for name, on in zip(BOX_MARKS, raw[1:])] + ["OK", "CANCEL"]
        asks = _join(message(), "A turns the mark under the cursor on or off; OK keeps the marks.")
        return _state(OTHER, "pc_box_menu", True, MENU,
                      _join(asks, _column(sig, labels, raw[0], asks, wraps=True)), sig, why)
    if task in ("Task_JumpBox", "Task_DepositMenu"):
        popup = b.read32(a.choose_box_ptr)
        cur = b.read8(popup + boxes.CHOOSE_BOX_CUR) if popup >> 24 == 0x02 else view.box
        counts = [0] * boxes.TOTAL_BOXES_COUNT
        for at, _slot in (view.stored or {}).values():
            counts[at] += 1
        names = [boxes.box_name(b, sig.profile, i) for i in range(boxes.TOTAL_BOXES_COUNT)]
        asks = message()
        _offer(sig, [Choice(n, f"{c}/30") for n, c in zip(names, counts)], cur, asks, layout=ROW, wraps=True)
        sig.extra_debug["which_box"] = f"{names[cur]}, {counts[cur]}/30" if cur < len(names) else None
        return _state(OTHER, "pc_which_box", True, MENU,
                      _join(asks, f"Box shown: < {names[cur]} > {counts[cur]}/30" if cur < len(names) else None,
                            WHICH_BOX_KEYS), sig, why)
    labels = _menu_action_labels(sig, a.storage_menu_texts, [option]) if option < STORAGE_OPTIONS else None
    text = boxes.screen_text(view, labels[0] if labels else None)
    if sig.want_menu and not view.group:
        choices = [Choice(label, info, at) for label, info, at in boxes.entries(view)]
        spot = (view.area, view.pos)
        _offer(sig, choices, next((i for i, c in enumerate(choices) if c.at == spot), None), layout=BOX, spot=spot,
               shown_as=text)
    return _state(OTHER, "pc_box", True, MENU, text, sig, "Task_PokeStorageMain takes keys")


def _parked_on_slope(sig: _Signals) -> bool:
    """A bicycle at rest on a Cycling Road slope (WP7.63): with no key held the game tries to roll it down on every
    frame (``BikeTransition_Downhill``), so the running state flips between turning and moving and never reads
    still, though the bike stays on its tile because the tile below refuses it. Only then is the field free here;
    the tile below is judged by the planner's rule (``pathfind.parked_on_slope``), read only on a slope tile with
    no step under way."""
    if not sig.biking or sig.held_movement or sig.tile_transition == 1 \
            or sig.player_behavior not in PULL_DOWN_BEHAVIORS:
        return False
    from harness.gen3.pathfind import parked_on_slope       # pathfind imports the tile map, which imports this
    return parked_on_slope(sig.bridge, sig.profile)


def _field(sig: _Signals) -> ModeState:
    """callback2 is CB2_Overworld: free, a dialog, a field menu, a cutscene or a transition."""
    a = sig.a
    if not sig.locked:
        if not sig.is_(sig.cb1, "CB1_Overworld"):
            return _state(OTHER, "unknown", False, None, None, sig, "CB2_Overworld without CB1_Overworld")
        if sig.fade:
            return _state(OTHER, "transition", False, None, None, sig, "palette fade running")
        if (sig.running_state or sig.tile_transition or sig.held_movement) and not _parked_on_slope(sig):
            # The player is in control and moving: overworld, but not idle until the step ends.
            return _state(OVERWORLD, "walking", False, None, None, sig, "player avatar moving")
        if sig.printers:
            return _state(OTHER, "unknown", False, None, None, sig, "field unlocked but a text printer is active")
        pending = _on_frame_pending(sig)
        if pending:
            return _state(OTHER, "cutscene", False, None, None, sig,
                          "field unlocked, but the map's ON_FRAME script starts on the next frame")
        if pending is None:
            return _state(OTHER, "unknown", False, None, None, sig, "field unlocked; ON_FRAME table unreadable")
        return _state(OVERWORLD, "free", True, MOVEMENT, None, sig, "field controls unlocked, avatar still")

    # Field controls are locked: something else has the input, or nobody does.
    if sig.fade:
        return _state(OTHER, "transition", False, None, None, sig, "palette fade running")

    start = sig.task("Task_StartMenuHandleInput")
    if start is not None or sig.has_task("task50_startmenu"):
        callback = sig.bridge.read32(a.start_cb)
        if start is not None and start[START_MENU_STATE] == 1 and sig.is_(callback, "StartCB_HandleInput"):
            if sig.printing:
                return _state(OTHER, "start_menu", False, None, _start_menu_text(sig), sig,
                              "start menu: a printer is still drawing")
            return _state(OTHER, "start_menu", True, MENU, _start_menu_text(sig), sig,
                          "Task_StartMenuHandleInput with StartCB_HandleInput")
        if start is not None and sig.is_(callback, "StartCB_Save2"):
            # The save dialog: prompts are yes/no boxes read by sSaveDialogCB's input steps.
            save_cb = sig.bridge.read32(a.save_cb)
            message, printing = _field_message(sig)
            if sig.printers:
                return _state(OTHER, "save_dialog", False, None, message, sig, "save dialog printing",
                              printing=printing, save_step=a.name(save_cb))
            if sig.is_(save_cb, "SaveDialogCB_AskSaveHandleInput",
                       "SaveDialogCB_AskOverwriteOrReplacePreviousFileHandleInput") and _yes_no_open(sig):
                return _state(OTHER, "save_dialog", True, MENU, _yes_no_text(sig, message, _menu_cursor(sig)), sig,
                              f"save dialog at {a.name(save_cb)}")
            # Past the first step, the box shows the last message printed (asking, saving, saved).
            shown = message if not sig.is_(save_cb, "SaveDialogCB_PrintAskSaveText") else None
            return _state(OTHER, "save_dialog", False, None, shown, sig, f"save dialog at {a.name(save_cb)}")
        if start is not None:
            return _state(OTHER, "start_menu", False, None, None, sig,
                          "start menu callback %s" % a.name(callback))
        return _state(OTHER, "start_menu", False, None, None, sig, "start menu opening")

    yes_no = sig.task("Task_YesNoMenu_HandleInput")
    if yes_no is not None:
        message, printing = _field_message(sig)
        ready = yes_no[YES_NO_TIMER] >= YES_NO_READY and not sig.printers and _yes_no_open(sig)
        return _state(OTHER, "yes_no", ready, MENU, _yes_no_text(sig, message, _menu_cursor(sig)), sig,
                      "Task_YesNoMenu_HandleInput timer %d" % yes_no[YES_NO_TIMER])

    multi = sig.task("Task_MultichoiceMenu_HandleInput")
    if multi is not None:
        # Script multichoice box (the Pokémon Center's YES / NO, ...): input once the
        # delay is spent (src/script_menu.c); labels from sMultichoiceLists[tMultichoiceId].
        delay = sig.bridge.read8(a.multichoice_delay)
        message = _box_message_checked(sig)
        mc = multi[MULTICHOICE_ID] & 0xFF
        labels = None
        if mc < a.multichoice_count:
            entry = sig.bridge.read_range(a.multichoice_lists + MULTICHOICE_LIST_SIZE * mc, MULTICHOICE_LIST_SIZE)
            table, count = struct.unpack_from("<I", entry, 0)[0], entry[4]
            if _pointer_ok(table) and 0 < count <= 16:
                labels = _menu_action_labels(sig, table, range(count))
        ready = delay == 0 and not sig.printers
        if mc == MULTICHOICE_NONE and _at_pc_menu(sig):
            # "Which PC should be accessed?": a menu drawn by hand (CreatePCMenuWindow)
            return _state(OTHER, "multichoice", ready, MENU, _pc_choice_text(sig), sig,
                          "the PC's menu (Task_MultichoiceMenu_HandleInput delay %d)" % delay)
        if mc == MULTICHOICE_NONE:
            labels = _ferry_labels(sig)          # WP2.30
        return _state(OTHER, "multichoice", ready, MENU,
                      _join(message, _column(sig, labels, _menu_cursor(sig), message) if labels else None), sig,
                      "Task_MultichoiceMenu_HandleInput delay %d" % delay)

    if sig.has_task("Hask_MultichoiceGridMenu_HandleInput"):
        # A script's multichoicegrid (only the Viridian school blackboard in FireRed): entries
        # in rows of sMenu.columns, the cursor moves without wrapping (WP2.17).
        return _state(OTHER, "multichoice", not sig.printers, MENU,
                      _join(_box_message_checked(sig), _grid_choice_text(sig)), sig,
                      "Hask_MultichoiceGridMenu_HandleInput")

    pc = _player_pc(sig)
    if pc is not None:
        return pc
    storage = sig.task("Task_PCMainMenu")
    if storage is not None:
        return _storage_menu(sig, storage)

    if sig.has_task("Task_ShopMenu"):
        # The Mart's BUY / SELL / SEE YA! box (src/shop.c, Menu_ProcessInputNoWrapAround).
        message = _box_message_checked(sig)
        labels = _menu_action_labels(sig, a.shop_actions, range(3))
        return _state(OTHER, "multichoice", not sig.printers, MENU,
                      _join(message, _column(sig, labels, _menu_cursor(sig), message) if labels else None), sig,
                      "Task_ShopMenu")

    if sig.has_task("Task_ListMenuHandleInput") and sig.has_task("ListMenuDummyTask"):
        return _script_list_menu(sig)

    found = _text_wait(sig, OTHER, "dialog", "field text")
    if found is not None:
        if found.detail == "dialog" and found.text is None and 0 not in sig.printers \
                and not sig.has_task("Task_RushInjuredPokemonToCenter"):   # white-out text: window 1
            # A printer outside the message box (a menu window); not a dialog we can read.
            return _state(OTHER, "unknown", found.idle, found.waiting_for, None, sig, found.debug["why"])
        return found

    if sig.is_(sig.ctx_native, "WaitForAorBPress"):
        message = _braille_text(sig)
        if message is None:
            message, _ = _field_message(sig)
        return _state(OTHER, "dialog", True, ADVANCE_TEXT, message, sig, "script waits in WaitForAorBPress")
    if sig.is_(sig.ctx_native, "IsFieldMessageBoxHidden"):
        # waitmessage: the box is printed; the script moves on within a frame or two.
        message, _ = _field_message(sig)
        return _state(OTHER, "dialog", False, None, message, sig, "script at waitmessage after printing")

    approach = sig.any_task("Task_RunTrainerSeeFuncList", "Task_RevealTrainer_RunTrainerSeeFuncList")
    if approach:
        # A trainer saw the player (CheckForTrainersWantingBattle): the "!" over the trainer, then
        # the walk over (src/trainer_see.c); the trainer's speech follows. Nothing takes input.
        return _state(OTHER, "trainer_approach", False, None, None, sig, "%s running" % approach)
    warp = [name for name in _WARP_TASKS if sig.has_task(name)]
    if warp:
        return _state(OTHER, "transition", False, None, None, sig, "warp task %s" % warp[0])
    if sig.ctx_status in (CONTEXT_RUNNING, CONTEXT_WAITING) or sig.held_movement:
        return _state(OTHER, "cutscene", False, None, None, sig, "script running with field controls locked")
    return _state(OTHER, "unknown", False, None, None, sig, "field controls locked, nothing known takes input")


ELEVATOR_FLOOR_SPECIAL = 5          # gSpecialVar_0x8005: the floor the "Now on" window shows (gSpecialVars[5])


def _script_list_menu(sig: _Signals) -> ModeState:
    """A script's list menu (special ``ListMenu``, src/field_specials.c, ``Task_ListMenuHandleInput``): the
    Silph Co. elevator's 11F to 1F and EXIT, the list that scrolls with 7 shown (WP2.28; before, "a screen
    the harness cannot read", settled by the quiet rule: Terra T3630 to T4282, Sol T3235 to T3343). Read as
    a ``multichoice``: the message above it, the "Now on" floor when the elevator's window shows one, and
    all the entries with the cursor (the window shows 7 and scrolls); B leaves it as EXIT does. The Celadon Dept. Store's and
    the Rocket Hideout's lifts are script multichoices and were read already."""
    lst = _list_menu(sig, all_labels=True)
    if lst is None:
        return _state(OTHER, "multichoice", False, None, None, sig, "script list menu, no list yet")
    labels = [label or "?" for label, _index in lst["entries"]]
    message = _box_message_checked(sig)
    now = None
    if message and "floor" in message.lower():      # the elevator: its "Now on" window (DrawElevatorCurrentFloorWindow)
        b = sig.bridge
        floor = b.read16(b.read32(sig.a.special_vars + 4 * ELEVATOR_FLOOR_SPECIAL))
        from harness.gen3.act_watch import floor_name
        name = floor_name(b, sig.profile, floor)
        now = f"Now on: {name}" if name else None
    cursor = lst["cursor"]
    _offer(sig, labels, cursor, _join(message, now))
    # every entry, with no "(more above)": the scroll is not a new question (the stop policy compares
    # the text outside the entries), and all the floors are worth knowing
    text = _join(message, now, _choices(labels, cursor))
    return _state(OTHER, "multichoice", not sig.printers, MENU, text, sig, "Task_ListMenuHandleInput (script list menu)")


def read_mode(bridge, profile, *, menu: bool = False) -> ModeState:
    """The UI state now, read from RAM. Never steps the emulator.

    ``text`` covers: field dialog boxes and signs (the current box only, the part printed
    so far while printing), yes/no prompts with their options and cursor, the save
    dialog's messages, battle messages and Oak's tutorial text, the battle action menu
    (prompt, choices, cursor), the move menu (move names, cursor, and the PP and type shown for
    the cursor's move; while reordering, the picked move is marked ``*`` and "Switch which?"
    is shown), battle yes/no boxes,
    the level-up box (gains, then totals), the start, option, party and party submenu menus,
    multichoice boxes (message and choices), the summary screen (the Pokémon, the page, its
    stats or moves; the move to forget when learning a fifth), the bag (pocket, with ``<`` and
    ``>`` where the screen shows arrows to the pockets beside it; the entries shown, with
    quantities where the screen shows them: not in KEY ITEMS; the submenu, quantities and the messages of tossing and selling),
    the Mart (BUY/SELL box, the list with prices, the quantity and price, the price question,
    the thank-you), a line saying what the buttons do in any quantity box, with its range
    ("UP and DOWN change the amount by 1, RIGHT and LEFT by 10 (from 1 to 7). A chooses it, B
    cancels."), the bag's line "LEFT and RIGHT change the pocket." (not in the item PC's or the
    old man's bag), the line under the battle action menu saying where FIGHT opens the move list
    ("FIGHT opens the move list with the cursor on GROWL": ``_fight_cursor_line``), messages the
    party menu prints from ROM ("It won't have any effect.", detail ``dialog``, also in battle),
    the evolution scene's messages (detail ``evolution``), the naming screen (title, name so far, the key or button under the
    cursor) and the Pokédex (its lists with their numbers, a habitat's page, a species' data page and its AREA page
    with the places marked on the map: WP7.84, ``harness/gen3/pokedex.py``).
    Item descriptions (WP2.19): the bag (in and out of battle, selling, DEPOSIT ITEM), the Mart's
    buy list and the PC's withdraw list end with the line the box under the list shows for the
    entry under the cursor, "LABEL: description" ("CANCEL: CLOSE BAG", "CANCEL: Quit shopping.",
    "CANCEL: Return to the PC."; a TM in the PC shows its move's name); not while an item is moved.
    The TM Case (WP2.20): its list (``tm_case``: "TM CASE", the entries "TM39 ROCK TOMB x1" with HMs
    first and no quantity, CLOSE, and for the entry under the cursor "LABEL: TYPE ROCK, POWER 50,
    ACCURACY 80, PP 10. description"), the box A opens ("TM39 ROCK TOMB is selected.", USE / GIVE /
    EXIT: ``tm_case_submenu``), its messages, selling from the Mart's SELL (quantity, yes/no, the sale),
    the party menu in TM mode ("Teach which POKéMON?", each Pokémon with ABLE!, NOT ABLE! or LEARNED in
    place of its HP), the party menu's yes/no boxes of a move to replace and "X learned Y!", and the
    item scene (``item_scene``, CB2_PSA: "Machine set!", "X forgot Y.", "POTION was used on X.").
    WP2.29: a Rare Candy's "X was elevated to Lv. N." (``dialog``, idle once the fanfare is over) and its two
    level-up boxes in the party menu (``level_up``: the gains, then the totals, each with what A or B does); the
    Berry Pouch (``berry_pouch``: "BERRY POUCH", the berries with quantities, CLOSE and the entry's description; its
    USE / GIVE / TOSS / EXIT box, ``berry_pouch_submenu``; toss and sell quantities, their yes/no boxes and
    messages), in and out of battle; on the move to forget, ``debug['cannot_forget']`` when A would get "HM moves
    can't be forgotten now."; the in-game trade (``trade``: its messages while the scene runs, idle on "Take good
    care of X!").
    The Easy Chat screen (WP2.24, ``_easy_chat``: the profile of the Pewter City Pokémon Center woman):
    the phrase with its footer DEL. ALL / CANCEL / OK and what the keys do (``easy_chat``), the groups of
    words or the letters with the box MODE / DELETE / CANCEL, the words of a group, and its three yes/no
    questions (``easy_chat_yes_no``); its state is kept in ``debug['easy_chat']`` for the feedback.
    The new-game intro (WP7.40, ``_new_game``): the CONTROLS and Pikachu pages and Oak's speech
    (``dialog``), BOY / GIRL and the rival's list of names (``multichoice``), "So your name is X."
    and "...Er, was it X?" (``yes_no``), the rest of its scenes (``cutscene``).
    The PC (WP2.16): "Which PC should be accessed?" with its entries (``multichoice``), the
    player's PC menu (``pc_menu``), item storage's menu with the message for the entry under
    the cursor (``pc_item_storage``), the withdraw list with quantities (``pc_items``), its
    WITHDRAW / GIVE / CANCEL box (``pc_item_submenu``), the withdraw and deposit quantity boxes
    and messages, the deposit bag (titled DEPOSIT ITEM), the Pokémon storage menu with the
    description of the entry under the cursor (``pc_storage_menu``) and its refusals, and the
    two yes/no boxes on the way out of the boxes. The box screens (WP2.30, ``_poke_storage``): ``pc_box``
    (the box's Pokémon by row and column, the party's column, the hand, the cursor), ``pc_box_menu``,
    ``pc_which_box``, their questions and messages. It is None for the trainer
    card, screens reported as ``unknown``, and on
    lag frames unless a printer is drawing, and for a trainer walking over after seeing the
    player (detail ``trainer_approach``: ``Task_RunTrainerSeeFuncList``, not idle, so a settle
    waits for the trainer's speech instead of ending by the quiet rule).
    A battle reading's ``debug['battle_type']`` is ``gBattleTypeFlags`` (``is_demonstration``,
    ``is_old_man_battle``). Lists that scroll say ``(more above)`` /
    ``(more below)``.
    Menus put ``> `` before the entry under the cursor and two spaces before the others.
    Menus whose entries the screen lays out in a grid are shown that way (``grid``): one line
    per screen row with the columns aligned. These are the battle action menu and the move
    menu (two rows of two), the party menu (the first Pokémon on the left, the others and
    CANCEL in a column on the right) and the naming screen's keyboard with its buttons.
    The party menu adds a line on how UP and DOWN move through it (``PARTY_MENU_KEYS``); after
    SWITCH in the field it is detail ``party_reorder``, with the game's "Move to where?" and the
    Pokémon being moved (``debug['moving']``) above the list.

    Menus as choices (WP7.29). With ``menu=True`` the reading also carries ``ModeState.menu``
    (``Menu``: every entry with what it shows, the one under the cursor, how the cursor moves), for
    ``actions.py``'s ``choose`` and for ``choice_text``, the plain list the ``menu_choice`` switch
    shows. Read for: the battle action menu (with ``Menu.note``, the line saying which move FIGHT opens
    the move list on, since an A by button after FIGHT uses it: WP7.39) and the move list (a 2x2 grid; every move with its PP and
    type, empty slots left out), a double battle's target choice (a column that wraps, WP2.26), the move to forget, the party menu in and out of battle (a column that
    wraps; also while moving a Pokémon) and its submenu, the bag in and out of battle (every entry of
    the pocket, scrolled or not, and the items of the other pockets where LEFT and RIGHT change it), the
    bag's item submenu, the start menu (wraps), yes/no boxes (field, bag, Mart, battle, save, the PC's
    boxes), script multichoice boxes, the PC choice, the Mart's BUY / SELL box and its list (every
    entry), the blackboard grid, the PC's menus (each entry with its own description) and its withdraw
    list and submenu, the TM Case's list and its USE / GIVE / EXIT box (WP2.20), the Berry Pouch's list and its
    box (WP2.29), the Pokédex's contents (WP2.30), lists and habitats' pages (WP7.84). The entries of the bag (all
    pockets), the buy list, the withdraw list and the TM Case each carry the description the screen shows
    for them (``Choice.about``, WP2.19; a TM's with its move's type, power, accuracy and PP). Not read, so pressed by buttons: quantity boxes, the naming screen, the town map,
    the option menu, the summary's move pages, the move reordering, a species' page in the Pokédex, an item
    being moved in the bag or the PC. With ``menu`` False (every other caller) nothing of it is read and
    ``text`` is the same.
    """
    a = _addresses(profile)
    ms = _read_mode(bridge, profile, a, menu)
    if ms.mode == BATTLE:
        # gBattleTypeFlags is set when a battle is set up and left as it was after it ends, so it
        # describes the battle only while the mode is battle.
        ms.debug["battle_type"] = bridge.read32(a.battle_type_flags)
    return ms


QL_PLAYBACK_STATES = (2, 3)
"""``gQuestLogState`` while "Previously on your quest" replays: QL_STATE_PLAYBACK, QL_STATE_PLAYBACK_LAST
(include/constants/quest_log.h)."""
QUEST_LOG_TEXT = ("Previously on your quest: the game is replaying earlier moments of your journey; nothing in "
                  "the replay is happening now. A skips to the next scene, B ends the replay.")
"""The replay's text (WP7.75). The keys are ``QL_HandleInput``'s and ``Task_WaitAtEndOfQuestLog``'s (src/quest_log.c)."""


def in_quest_log(bridge, profile) -> bool:
    """The quest log replays (``gQuestLogState`` 2 or 3) after Continue on a saved game: the game swaps a copy of
    earlier moments into the save block, so place, bag and party read then are the replay's (WP2.10, WP7.75)."""
    return bridge.read8(profile.symbol("gQuestLogState")) in QL_PLAYBACK_STATES


def quest_log_mode(ms: ModeState) -> ModeState:
    """A reading of the replay (WP7.75: Terra T14443 to T14447, after the end credits and Continue, read the
    replay's moves as the player's: "entered Pokémon League - Bruno's Room. Since you were last here, (6,2) is
    blocked now", and then its bag swap as 51 items gained): detail ``quest_log`` with ``QUEST_LOG_TEXT``, idle when
    the field under it is, the replay's own text after it. ``facts.read_facts`` applies it when ``in_quest_log``
    (``read_mode`` does not read ``gQuestLogState``, so the decoders' recorded reads still serve it)."""
    from dataclasses import replace
    debug = dict(ms.debug, why=f"quest log replay; under it: {ms.detail} ({ms.debug.get('why')})")
    text = QUEST_LOG_TEXT if ms.text is None else f"{QUEST_LOG_TEXT}\n{ms.text}"
    return replace(ms, mode=OTHER, detail="quest_log", waiting_for=MENU if ms.idle else None, text=text,
                   debug=debug, menu=None)


def is_demonstration(ms: ModeState) -> bool:
    """A battle the game plays by itself while the player watches: the old man's catching
    demonstration in Viridian City (BATTLE_TYPE_OLD_MAN_TUTORIAL) or a Pokédude battle
    (BATTLE_TYPE_POKEDUDE, the Teachy TV). Only a battle reading carries the flags."""
    return bool(ms.debug.get("battle_type", 0) & DEMONSTRATION_TYPES)


def is_old_man_battle(ms: ModeState) -> bool:
    return bool(ms.debug.get("battle_type", 0) & BATTLE_TYPE_OLD_MAN_TUTORIAL)


def _read_mode(bridge, profile, a: _Addr, menu: bool = False) -> ModeState:
    sig = _Signals(bridge, profile, a, menu)
    if sig.in_battle or sig.is_(sig.cb2, *_BATTLE_CB2):
        return _battle(sig)
    if sig.has_task("Task_BattleStart") or sig.has_task("Task_BattleTransition"):
        return _state(BATTLE, "battle_transition", False, None, None, sig, "battle transition task")
    # After a wild battle: CB2_EndWildBattle sets gFieldCallback to FieldCB_SafariZoneRanOutOfBalls,
    # which starts Task_SafariZoneRanOutOfBalls to fade the field in and give back control.
    if sig.has_task("Task_SafariZoneRanOutOfBalls") or (
            sig.is_(bridge.read32(a.field_callback), "FieldCB_SafariZoneRanOutOfBalls")
            and sig.is_(sig.cb2, *_TRANSITION_CB2)):
        return _state(BATTLE, "battle_transition", False, None, None, sig, "returning to the field after a wild battle")
    if sig.is_(sig.cb2, "CB2_Overworld"):
        return _field(sig)
    if sig.is_(sig.cb2, "CB2_UpdatePartyMenu"):
        return _party_menu(sig, OTHER, "party_menu")
    if sig.is_(sig.cb2, "CB2_BagMenuRun"):
        return _bag(sig, OTHER, "bag")
    if sig.is_(sig.cb2, "CB2_InitOptionMenu"):
        ptr = bridge.read32(a.option_ptr)
        ready = ptr >> 24 == 0x02 and bridge.read8(ptr + OPTION_LOAD_STATE) == OPTION_INPUT_STATE and not sig.fade
        return _state(OTHER, "option_menu", ready, MENU, _option_menu_text(sig), sig,
                      "option menu loadState %s" % (bridge.read8(ptr + OPTION_LOAD_STATE) if ptr >> 24 == 0x02 else "?"))
    if sig.is_(sig.cb2, "CB2_TrainerCard"):
        ptr = bridge.read32(a.trainer_card_ptr)
        state = bridge.read8(ptr + TRAINER_CARD_MAIN_STATE) if ptr >> 24 == 0x02 else None
        ready = state in TRAINER_CARD_INPUT_STATES and sig.has_task("Task_TrainerCard") and not sig.fade
        return _state(OTHER, "trainer_card", ready, MENU, None, sig, "trainer card mainState %s" % state)
    if sig.is_(sig.cb2, "CB2_RunPokemonSummaryScreen"):
        return _summary(sig)
    if sig.is_(sig.cb2, "CB2_BuyMenu"):
        return _buy_menu(sig)
    if sig.is_(sig.cb2, "CB2_NamingScreen"):
        return _naming_screen(sig)
    if sig.is_(sig.cb2, "CB2_NewGameScene"):
        return _new_game(sig)
    if sig.is_(sig.cb2, "CB2_TitleScreenRun", "CB2_InitTitleScreen", "CB2_Intro"):
        # WP7.75: after the end credits' soft reset (Terra T14440) the title read as "the new game's introduction"
        return _state(OTHER, "title_screen", False, None, None, sig, "the title screen or the opening scenes before it")
    if sig.is_(sig.cb2, "CB2_MainMenu", "CB2_InitMainMenu"):
        return _main_menu(sig)
    if sig.is_(sig.cb2, "CB2_PokedexScreen"):
        return _pokedex(sig)
    if sig.is_(sig.cb2, "CB2_EvolutionSceneUpdate"):
        return _evolution(sig)
    if sig.is_(sig.cb2, "ItemPc_MainCB"):
        return _item_pc(sig)
    if sig.is_(sig.cb2, "CB2_PokeStorage"):
        return _poke_storage(sig)
    if sig.is_(sig.cb2, "CB2_RegionMap"):
        return _town_map(sig)
    if sig.is_(sig.cb2, "CB2_TMCaseIdle", "CB2_SetUpTMCaseUI_Blocking"):   # WP2.20
        return _tm_case(sig)
    if sig.is_(sig.cb2, "CB2_PSA"):
        return _item_scene(sig)
    if sig.is_(sig.cb2, "CB2_BerryPouchIdle", "CB2_InitBerryPouch"):     # WP2.29
        return _berry_pouch(sig, OTHER)
    if sig.is_(sig.cb2, "CB2_InGameTrade", "CB2_InitInGameTrade"):
        return _trade(sig)
    if sig.is_(sig.cb2, "CB2_EggHatch_0", "CB2_EggHatch_1"):     # WP2.30
        return _egg_hatch(sig)
    if sig.is_(sig.cb2, "CB2_EasyChatScreen"):    # WP2.24
        return _easy_chat(sig)
    if sig.is_(sig.cb2, *_ITEM_USE_CB2):
        return _state(OTHER, "transition", False, None, None, sig, "between the party menu and the item scene")
    if sig.is_(sig.cb2, *_TRANSITION_CB2):
        return _state(OTHER, "transition", False, None, None, sig, "map or screen loading")
    if sig.is_(sig.cb2, "CB2_Credits"):
        return _credits(sig)
    if sig.is_(sig.cb2, "CB2_HofIdle", "CB2_DoHallOfFameScreen", "CB2_DoHallOfFameScreenDontSaveData"):
        found = _hall_of_fame(sig)
        if found is not None:
            return found
    if sig.is_(sig.cb2, "CB2_SetUpSeagallopScene", "MainCB2_SeaGallop"):
        # WP7.74: the Seagallop ferry ride plays by itself and warps to the harbor; it read "callback2 not recognised"
        # and the quiet rule ended the settle mid-ride ("a screen the harness cannot read", Terra T11126, ten rides)
        return _state(OTHER, "transition", False, None, None, sig, "the Seagallop ferry ride")
    # A screen this module does not know (the Hall of Fame, the Teachy TV, ...). A
    # text printer waiting for A/B reads the keys itself, so that much can still be trusted.
    found = _text_wait(sig, OTHER, "unknown", "unknown screen, text")
    if found is not None:
        return found
    return _state(OTHER, "unknown", False, None, None, sig, "callback2 not recognised")
