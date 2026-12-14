"""Build the FireRed save states in states/firered/ by script, from power-on.

    .venv/bin/python tools/build_states.py
        Rebuild every state from power-on into states/firered/, with
        manifest.json (digests) and README.md (what each state shows).
    .venv/bin/python tools/build_states.py --out DIR
        The same, into DIR; compare DIR/manifest.json with states/firered's to
        check that a rebuild is identical.
    .venv/bin/python tools/build_states.py --out DIR --from STAGE
        Development: load DIR/stage_<previous stage>.state and run from STAGE
        on. Every stage's end state is kept in DIR as stage_<name>.state. The
        final states must always come from a full run from power-on.

The emulator is deterministic, so this fixed input sequence reaches exactly the
same states on every run, wild encounter and battle results included. A small
edit early in the script changes the game's random numbers for everything after
it, so after any edit the later stages must be re-checked.

Each stage ends in checkpoint assertions (map, position, party count, battle
outcome) and stops with the stage's name if one fails. Waits are on conditions
read from RAM, each bounded in frames, and fail loudly at the bound.

RAM reads here are navigation aids, not the harness's readers. Addresses are
from the pret symbol table (harness/gen3/profiles/firered_us_v10_symbols.py) or,
where marked, straight from the pret sym file; struct offsets are from the pret
source named beside each one. The frames saved with each state are the ground
truth; states/firered/README.md says what each one shows.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.core.interfaces import Button  # noqa: E402
from harness.gen3.profiles.firered_us_v10_symbols import SYMBOLS  # noqa: E402

A, B, START = Button.A, Button.B, Button.START
UP, DOWN, LEFT, RIGHT = Button.UP, Button.DOWN, Button.LEFT, Button.RIGHT

ROM = ROOT / "Pokemon Fire Red.gba"
OUT = ROOT / "states" / "firered"

# --- addresses -------------------------------------------------------------------
G_MAIN = SYMBOLS["gMain"][0]
MAIN_CALLBACK2 = G_MAIN + 0x04  # gMain.callback2 (struct Main, include/main.h)
MAIN_IN_BATTLE = G_MAIN + 0x439  # gMain.inBattle is bit 1 of this byte
SAVE_BLOCK1_PTR = SYMBOLS["gSaveBlock1Ptr"][0]  # SaveBlock1: pos (Coords16) at +0, location at +4
SAVE_BLOCK2_PTR = SYMBOLS["gSaveBlock2Ptr"][0]  # SaveBlock2: playerName at +0
SB1_RIVAL_NAME = 0x3A4C  # SaveBlock1.rivalName (include/global.h)
SB2_OPTIONS = 0x14  # u16: optionsTextSpeed:3, optionsWindowFrameType:5, optionsSound:1,
#                     optionsBattleStyle:1, optionsBattleSceneOff:1 (SaveBlock2, include/global.h)
PARTY_COUNT = SYMBOLS["gPlayerPartyCount"][0]
PLAYER_PARTY = SYMBOLS["gPlayerParty"][0]  # struct Pokemon[6], 100 bytes each (include/pokemon.h):
#   unencrypted tail: level u8 at +0x54, hp u16 at +0x56, maxHP u16 at +0x58
BATTLE_MONS = SYMBOLS["gBattleMons"][0]  # struct BattlePokemon[4], 0x58 bytes; species u16 at +0
BATTLE_OUTCOME = SYMBOLS["gBattleOutcome"][0]  # B_OUTCOME_WON = 1 (include/constants/battle.h)
TASKS = SYMBOLS["gTasks"][0]  # struct Task[16], 0x28 bytes: func, isActive at +4, data[0] at +8
TEXT_PRINTERS = SYMBOLS["sTextPrinters"][0]  # struct TextPrinter[32], 0x24 bytes; active at +0x1B
LOCK_FIELD_CONTROLS = SYMBOLS["sLockFieldControls"][0]
PLAYER_AVATAR = SYMBOLS["gPlayerAvatar"][0]  # struct PlayerAvatar (include/global.fieldmap.h):
#   +2 runningState (0 still, 1 turning, 2 moving), +3 tileTransitionState (0 on a tile)
PALETTE_FADE = SYMBOLS["gPaletteFade"][0]  # struct PaletteFadeControl (include/palette.h):
#   active is bit 15 of the u16 at +6
# Not in the generated table; from vendor/pret/pokefirered-symbols/pokefirered.sym.
S_OPTION_MENU_PTR = 0x02039620  # sOptionMenuPtr -> struct OptionMenu (src/option_menu.c);
#                                 loadState u8 at +0x10, 2 = taking input
S_START_MENU_CURSOR_POS = 0x020370F4  # sStartMenuCursorPos (src/start_menu.c)
S_NUM_START_MENU_ITEMS = 0x020370F5  # sNumStartMenuItems
S_START_MENU_ORDER = 0x020370F6  # sStartMenuOrder[9]
G_BATTLER_CONTROLLER_FUNCS = 0x03004FE0  # gBattlerControllerFuncs[4]; [0] is the player
SCRIPT_CONTEXT = SYMBOLS["sGlobalScriptContext"][0]  # struct ScriptContext (include/script.h):
#   mode u8 at +1 (2 = native), nativePtr at +4
WAIT_FOR_A_OR_B = 0x0806B898 | 1  # WaitForAorBPress (src/scrcmd.c), set by waitbuttonpress
TASK_YES_NO = 0x0809CE54 | 1  # Task_YesNoMenu_HandleInput (src/menu_helpers.c)
TASK_MAP_NAME_POPUP = 0x080981AC | 1  # Task_MapNamePopup (src/map_name_popup.c)
# HandleInputChooseAction is static in four controllers; these are two of them.
PLAYER_CHOOSE_ACTION = 0x0802E438 | 1  # src/battle_controller_player.c
PLAYER_CHOOSE_MOVE = 0x0802EA10 | 1  # HandleInputChooseMove, src/battle_controller_player.c
OAK_CHOOSE_ACTION = 0x080E763C | 1  # src/battle_controller_oak_old_man.c (the first rival battle)

# start menu entries (enum in src/start_menu.c)
MENU_POKEDEX, MENU_POKEMON, MENU_BAG, MENU_PLAYER, MENU_SAVE, MENU_OPTION, MENU_EXIT = range(7)
TEXT_SPEED_FAST = 2  # OPTIONS_TEXT_SPEED_FAST (include/constants/global.h)
SPECIES_CHARMANDER, SPECIES_SQUIRTLE, SPECIES_RATTATA = 4, 7, 19  # include/constants/species.h
B_OUTCOME_WON = 1


def cb(name: str) -> int:
    """A function pointer as stored in RAM: the Thumb address with bit 0 set."""
    return SYMBOLS[name][0] | 1


CB2_TITLE = cb("CB2_TitleScreenRun")
CB2_NAMING = cb("CB2_NamingScreen")
CB2_OVERWORLD = cb("CB2_Overworld")
# pret's names are swapped here: CB2_OptionMenu builds the screen, then hands over
# to CB2_InitOptionMenu, which runs it (src/option_menu.c; address from the sym file).
CB2_OPTION_MENU_RUN = 0x0808835C | 1
CB2_PARTY_MENU = cb("CB2_UpdatePartyMenu")
CB2_BAG_MENU = cb("CB2_BagMenuRun")
TASK_START_MENU = cb("Task_StartMenuHandleInput")

# Gen 3 character codes (charmap.txt) for the names this script types.
_CHARS = {c: 0xBB + i for i, c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ")}
EOS = 0xFF


def encode(text: str) -> bytes:
    return bytes(_CHARS[c] for c in text) + bytes([EOS])


class StageError(AssertionError):
    pass


@dataclass
class Saved:
    name: str
    shows: str
    pos: tuple[int, int, int, int]
    party: list[tuple[int, int, int]]  # (level, hp, max hp) per party member
    frame_sha256: str
    ram_sha256: str
    after_sha256: str = ""
    extra: dict = field(default_factory=dict)


def ram_digest(bridge) -> str:
    """SHA-256 over EWRAM, IWRAM, VRAM, OAM and palette RAM: the game's memory."""
    h = hashlib.sha256()
    for base, size in ((0x02000000, 0x40000), (0x03000000, 0x8000), (0x05000000, 0x400),
                       (0x06000000, 0x18000), (0x07000000, 0x400)):
        h.update(bridge.read_range(base, size))
    return h.hexdigest()


def frame_digest(bridge) -> str:
    return hashlib.sha256(bridge.frame().tobytes()).hexdigest()


# The battle screen draws a menu one frame after the controller switches to it,
# so after waiting on the controller, step this many frames before saving.
FRAME_LAG = 2

# Frames stepped with no input after a load before the "after" digest. Catches a
# state whose screenshot is right but whose continuation is not.
AFTER_FRAMES = 60


class Game:
    """The bridge plus the waits and checks the stages use."""

    def __init__(self, bridge, out: Path):
        self.b = bridge
        self.out = out
        self.stage = "?"
        self.presses = 0
        self.frames = 0  # frames stepped by this run, across stage loads
        self.saved: list[Saved] = []

    # --- reads -----------------------------------------------------------------
    def cb2(self) -> int:
        return self.b.read32(MAIN_CALLBACK2)

    def pos(self) -> tuple[int, int, int, int]:
        """(x, y, map group, map number); the save block moves, so never cached."""
        return struct.unpack("<hhbb", self.b.read_range(self.b.read32(SAVE_BLOCK1_PTR), 6))

    def party_count(self) -> int:
        return self.b.read8(PARTY_COUNT)

    def party(self) -> list[tuple[int, int, int]]:
        out = []
        for i in range(min(self.party_count(), 6)):
            level, hp, max_hp = struct.unpack("<BxHH", self.b.read_range(PLAYER_PARTY + i * 100 + 0x54, 6))
            out.append((level, hp, max_hp))
        return out

    def in_battle(self) -> bool:
        return bool(self.b.read8(MAIN_IN_BATTLE) & 2)

    def battle_species(self, battler: int) -> int:
        return self.b.read16(BATTLE_MONS + battler * 0x58)

    def controller(self) -> int:
        return self.b.read32(G_BATTLER_CONTROLLER_FUNCS)

    def task_state(self, func: int) -> int | None:
        """data[0] of the active task running ``func``, or None if there is none."""
        for i in range(16):
            f, active, _, _, _, data0 = struct.unpack("<IBBBBh", self.b.read_range(TASKS + i * 0x28, 10))
            if active and f == func:
                return data0
        return None

    def has_task(self, func: int) -> bool:
        return self.task_state(func) is not None

    def start_menu_ready(self) -> bool:
        # Task_StartMenuHandleInput (src/start_menu.c) reads keys once its data[0] is 1.
        return self.cb2() == CB2_OVERWORLD and self.task_state(TASK_START_MENU) == 1

    def printing(self) -> bool:
        return any(self.b.read8(TEXT_PRINTERS + i * 0x24 + 0x1B) for i in range(32))

    def script_waits_for_button(self) -> bool:
        """The field script is at waitbuttonpress: the message is shown, waiting for A."""
        mode, native = struct.unpack("<B2xI", self.b.read_range(SCRIPT_CONTEXT + 1, 7))
        return mode == 2 and native == WAIT_FOR_A_OR_B

    def fields_locked(self) -> bool:
        return bool(self.b.read8(LOCK_FIELD_CONTROLS))

    def fade_active(self) -> bool:
        return bool(self.b.read16(PALETTE_FADE + 6) & 0x8000)

    def avatar_still(self) -> bool:
        return self.b.read16(PLAYER_AVATAR + 2) == 0

    def mid_step(self) -> bool:
        return self.b.read8(PLAYER_AVATAR + 3) == 1

    def free(self) -> bool:
        """In the field, standing still, with control: what the player sees as 'my turn'."""
        return (self.cb2() == CB2_OVERWORLD and not self.fields_locked() and not self.fade_active()
                and self.avatar_still() and not self.printing())

    def options(self) -> tuple[int, bool]:
        word = self.b.read16(self.b.read32(SAVE_BLOCK2_PTR) + SB2_OPTIONS)
        return word & 7, bool(word >> 10 & 1)

    # --- control ---------------------------------------------------------------
    def fail(self, message: str):
        x, y, g, n = self.pos()
        raise StageError(f"[{self.stage}] {message} (stage frame {self.b.frame_count()}, map {g}.{n} "
                         f"pos ({x},{y}), callback2 {self.cb2():#x}, party {self.party_count()})")

    def check(self, condition: bool, message: str):
        if not condition:
            self.fail(message)

    def step(self, frames: int = 1):
        self.b.step(frames)
        self.frames += frames

    def press(self, button: Button, times: int = 1):
        for _ in range(times):
            self.b.press(button)  # 12 frames held, 12 released: the bridge defaults
            self.frames += 24
            self.presses += 1

    def wait(self, condition, cap: int, what: str):
        """Step one frame at a time until ``condition()``; fail after ``cap`` frames."""
        for _ in range(cap):
            if condition():
                return
            self.step()
        if not condition():
            self.fail(f"no {what} within {cap} frames")

    def wait_fade_in(self, what: str, cap: int = 300):
        """Wait for a palette fade to start and then finish."""
        self.wait(self.fade_active, cap, f"fade start ({what})")
        self.wait(lambda: not self.fade_active(), cap, f"fade end ({what})")

    def press_until(self, button: Button, condition, cap: int, what: str):
        """Press ``button`` until ``condition()`` holds; fail after ``cap`` presses."""
        for _ in range(cap):
            if condition():
                return
            self.press(button)
        if not condition():
            self.fail(f"no {what} after {cap} presses of {button.value}")

    def walk(self, path: str, cap: int = 120):
        """Walk a path like "U3 R2": one press per tile, each followed by a wait until
        the player stands still, and a check that it moved exactly one tile."""
        deltas = {"U": (UP, 0, -1), "D": (DOWN, 0, 1), "L": (LEFT, -1, 0), "R": (RIGHT, 1, 0)}
        for leg in path.split():
            button, dx, dy = deltas[leg[0]]
            for _ in range(int(leg[1:] or 1)):
                x, y, g, n = self.pos()
                self.press(button)
                self.wait(self.free, cap, f"player to stop after a step {leg[0]}")
                nx, ny, ng, nn = self.pos()
                self.check((ng, nn, nx, ny) == (g, n, x + dx, y + dy),
                           f"step {leg[0]} from ({x},{y}) on {g}.{n} did not move one tile")

    def warp(self, button: Button, group: int, num: int, cap: int = 600):
        """Press toward a door, stairs or map edge; wait until the player is free on
        the new map."""
        self.press(button)
        self.wait(lambda: self.pos()[2:] == (group, num) and self.free(), cap,
                  f"arrival on map {group}.{num}")

    def expect(self, group: int, num: int, xy: tuple[int, int] | None = None, party: int | None = None):
        x, y, g, n = self.pos()
        self.check((g, n) == (group, num), f"expected map {group}.{num}")
        if xy is not None:
            self.check((x, y) == xy, f"expected position {xy}")
        if party is not None:
            self.check(self.party_count() == party, f"expected {party} in the party")

    def save(self, name: str, shows: str, **extra):
        """Write ``name``.state into the output folder and record its digests."""
        data = self.b.state_bytes()
        (self.out / f"{name}.state").write_bytes(data)
        self.saved.append(Saved(name, shows, self.pos(), self.party(), frame_digest(self.b),
                                ram_digest(self.b), extra=extra))
        print(f"  saved {name}: map {self.pos()[2]}.{self.pos()[3]} pos {self.pos()[:2]} "
              f"party {self.party()}", flush=True)


# --- menus -------------------------------------------------------------------------

def open_start_menu(game: Game):
    game.press(START)
    game.wait(game.start_menu_ready, 120, "start menu")


def start_menu_select(game: Game, item: int):
    """Move the open start menu's cursor to ``item`` and press A. The menu remembers
    its cursor between openings, so the moves are counted from RAM."""
    b = game.b
    order = list(b.read_range(S_START_MENU_ORDER, b.read8(S_NUM_START_MENU_ITEMS)))
    game.check(item in order, f"start menu has no item {item}: {order}")
    for _ in range(len(order)):
        if order[b.read8(S_START_MENU_CURSOR_POS)] == item:
            break
        game.press(DOWN)
    game.check(order[b.read8(S_START_MENU_CURSOR_POS)] == item, f"start menu cursor never reached {item}")
    game.press(A)


def close_start_menu(game: Game):
    game.press(B)
    game.wait(lambda: not game.has_task(TASK_START_MENU) and game.free(), 120, "start menu to close")


def back_to_start_menu(game: Game):
    """B out of a full-screen menu opened from the start menu."""
    game.press(B)
    game.wait(game.start_menu_ready, 600, "start menu after B")


def a_until(game: Game, condition, cap: int, what: str):
    """Press A (advancing text, accepting defaults) until ``condition()``."""
    game.press_until(A, condition, cap, what)


# --- stages ------------------------------------------------------------------------

# Naming keyboard rows (src/naming_screen.c, sKeyboardChars): "ABCDEF .",
# "GHIJKL ,", "MNOPQRS", "TUVWXYZ". The cursor starts on A. (button, n) presses
# button n times; (A, 1) enters the letter under the cursor.
TYPE_RED = [(DOWN, 2), (RIGHT, 5), (A, 1),  # R (row 2, col 5)
            (UP, 2), (LEFT, 1), (A, 1),  # E (row 0, col 4)
            (LEFT, 1), (A, 1)]  # D (row 0, col 3)
TYPE_BLUE = [(RIGHT, 1), (A, 1),  # B (row 0, col 1)
             (DOWN, 1), (RIGHT, 4), (A, 1),  # L (row 1, col 5)
             (DOWN, 2), (LEFT, 4), (A, 1),  # U (row 3, col 1)
             (UP, 3), (RIGHT, 3), (A, 1)]  # E (row 0, col 4)


def type_name(game: Game, moves):
    game.wait_fade_in("naming screen")
    game.step()  # Task_NamingScreen leaves STATE_WAIT_FADE_IN one frame after the fade
    for button, n in moves:
        game.press(button, n)
    game.press(START)  # jump to OK
    game.press(A)
    game.wait(lambda: game.cb2() != CB2_NAMING, 600, "naming screen to close")


def stage_boot(game: Game):
    """Power-on, title, new-game intro (boy, RED, rival BLUE), to the bedroom."""
    b = game.b
    game.wait(lambda: game.cb2() == CB2_TITLE, 3000, "title screen")
    game.press_until(START, lambda: game.cb2() != CB2_TITLE, 20, "exit from the title screen")
    names = [TYPE_RED, TYPE_BLUE]
    for _ in range(400):
        if game.cb2() == CB2_OVERWORLD:
            break
        if game.cb2() == CB2_NAMING:
            game.check(bool(names), "a third naming screen")
            type_name(game, names.pop(0))
            continue
        # A advances Oak's text, picks BOY (the default), YES on each name check,
        # and NEW NAME (the first entry) in the list of preset rival names.
        game.press(A)
    game.check(game.cb2() == CB2_OVERWORLD, "intro did not reach the overworld")
    game.check(not names, "a naming screen was skipped")
    game.check(b.read_range(b.read32(SAVE_BLOCK2_PTR), 4) == encode("RED"), "player name is not RED")
    game.check(b.read_range(b.read32(SAVE_BLOCK1_PTR) + SB1_RIVAL_NAME, 5) == encode("BLUE"),
               "rival name is not BLUE")
    game.wait(game.free, 600, "control in the bedroom")
    game.expect(4, 1, (6, 6), party=0)


def stage_options(game: Game):
    """Start menu > OPTION: text speed FAST, battle scene OFF. Saves S1."""
    game.check(game.options() == (1, False), f"a new game should have text MID, scene ON: {game.options()}")
    open_start_menu(game)
    start_menu_select(game, MENU_OPTION)
    game.wait(lambda: game.cb2() == CB2_OPTION_MENU_RUN, 300, "option menu")
    # Keys pressed before Task_OptionMenu's loadState reaches 2 (after its fade-in) are lost.
    game.wait(lambda: game.b.read8(game.b.read32(S_OPTION_MENU_PTR) + 0x10) == 2, 300, "option menu input")
    game.press(RIGHT)  # TEXT SPEED: MID -> FAST
    game.press(DOWN)
    game.press(RIGHT)  # BATTLE SCENE: ON -> OFF
    game.press(B)  # leave, saving the options; the field comes back with the start menu open
    game.wait(game.start_menu_ready, 600, "start menu after the option menu")
    game.check(game.options() == (TEXT_SPEED_FAST, True), f"options did not take: {game.options()}")
    close_start_menu(game)
    game.expect(4, 1, (6, 6), party=0)
    game.save("s1_bedroom", "S1 start: bedroom (2F of the player's house), standing free in "
              "the middle of the rug facing up; options already set")


def stage_leave_house(game: Game):
    """Stairs down, out of the front door. Saves the door fade and S2."""
    game.walk("R4 U4")
    game.warp(LEFT, 4, 0)  # the stairs at (10,2) warp when walked into from the side
    game.expect(4, 0, (10, 2))
    game.walk("D5 L5 D1 L1")  # onto the doormat at (4,8)
    game.expect(4, 0, (4, 8))
    game.press(DOWN)  # walk "through" the mat
    game.wait(lambda: game.pos()[2:] == (3, 0) and game.fade_active(), 300, "fade-in in Pallet Town")
    game.step(24)  # halfway through the barn-door wipe (it lasts about 42 frames)
    game.check(game.fade_active(), "the door fade ended early")
    game.save("fx_door_transition", "door transition: the barn-door wipe opening on Pallet Town "
              "after leaving the house, half done; palette fade active, field controls locked, the "
              "map is already Pallet Town and the player stands in the doorway (6,7)")
    game.wait(game.free, 300, "control outside the house")
    game.expect(3, 0, (6, 8), party=0)
    game.save("s2_pallet_outdoors", "S2 start: Pallet Town just outside the player's house door, "
              "facing down, no Pokemon; the PALLET TOWN name popup is still showing")


def stage_town_sign(game: Game):
    """A mid-step fixture on the way, then the town sign: printing and printed."""
    game.walk("R2")
    # one more step right, captured with the player between (8,8) and (9,8)
    game.b.set_keys([RIGHT])
    game.wait(game.mid_step, 30, "step to start")
    game.b.set_keys([])
    game.step(6)
    game.check(game.mid_step(), "the step ended early")
    game.save("fx_mid_step", "walking right between tiles (8,8) and (9,8) in Pallet Town; "
              "SaveBlock1.pos already holds the destination (9,8)")
    game.wait(game.free, 60, "end of the step")
    game.expect(3, 0, (9, 8))
    game.walk("D1")
    game.press(DOWN)  # to (9,10); arriving there facing the sign at (9,11) shows it, no A needed
    game.wait(game.printing, 60, "sign text to start printing")
    game.step(8)
    game.check(game.printing(), "sign text finished early")
    game.save("fx_dialog_printing", "Pallet Town sign, text box part-way through printing: "
              "first line 'PALLET TOWN' shown, second line not yet (FAST text)")
    game.wait(lambda: not game.printing() and game.script_waits_for_button(), 300,
              "sign text to finish")
    game.save("fx_dialog_open", "Pallet Town sign 'PALLET TOWN / Shades of your journey await!' "
              "fully printed; the script is at waitbuttonpress, no text printer active")
    game.press(A)
    game.wait(game.free, 120, "sign to close")
    game.expect(3, 0, (9, 10), party=0)


def stage_meet_oak(game: Game):
    """North toward Route 1; Oak stops the player and leads him to the lab."""
    game.walk("U2 R1 U6 R2")
    game.expect(3, 0, (12, 2))
    game.press(UP)  # (12,1) triggers PalletTown_EventScript_OakTriggerLeft
    escort = False
    for _ in range(300):
        if game.free():
            break
        if not escort and game.pos()[2:] == (3, 0) and game.pos()[:2] != (12, 1) and not game.printing():
            escort = True
            game.save("fx_cutscene_escort", "cutscene: Oak leading the player through Pallet Town to "
                      "the lab; field controls locked, no text on screen")
        game.press(A)
    game.check(escort, "never saw the escort walk")
    game.check(game.free(), "no control in the lab")
    game.expect(4, 3, (6, 4), party=0)


def stage_choose_starter(game: Game):
    """Take the Charmander ball, decline a nickname. Saves the yes/no fixture and S3."""
    game.walk("D1 R4")
    game.press(UP)  # face the Charmander ball at (10,4)
    game.wait(game.free, 60, "turn to face the ball")
    game.press(A)
    a_until(game, lambda: game.has_task(TASK_YES_NO), 40, "'claim CHARMANDER?' prompt")
    game.save("fx_yes_no", "Oak's lab: 'So, RED, you're claiming the FIRE POKEMON CHARMANDER?' "
              "with the YES/NO box open and the Charmander picture shown")
    game.press(A)  # YES
    a_until(game, lambda: game.has_task(TASK_YES_NO), 60, "nickname prompt")
    game.check(game.party_count() == 1, "no Pokemon received before the nickname prompt")
    game.press(B)  # NO nickname
    a_until(game, game.free, 100, "control after the rival takes his Pokemon")
    game.expect(4, 3, (10, 5), party=1)
    game.save("s3_lab_starter_chosen", "S3 start: Oak's lab, Charmander just received, rival beside "
              "the table with his Squirtle, player free in front of the table facing up")


def stage_rival_battle(game: Game):
    """Walk toward the exit; the rival battle starts; Scratch every turn."""
    game.walk("D2 L3")
    game.press(DOWN)  # (7,8) triggers PalletTown_ProfessorOaksLab_EventScript_RivalBattleTriggerRight
    a_until(game, lambda: game.in_battle() and game.controller() == OAK_CHOOSE_ACTION, 120,
            "rival battle action menu")
    game.check(game.battle_species(0) == SPECIES_CHARMANDER, "player's battler is not Charmander")
    game.check(game.battle_species(1) == SPECIES_SQUIRTLE, "rival's battler is not Squirtle")
    game.save("fx_rival_battle_menu", "rival battle (Oak's tutorial battle controller): "
              "'What will CHARMANDER do?' with FIGHT/BAG/POKEMON/RUN")
    # A picks FIGHT and then the first move, SCRATCH, every turn, and advances text.
    a_until(game, game.free, 400, "control after the rival battle")
    game.check(game.b.read8(BATTLE_OUTCOME) == B_OUTCOME_WON, f"rival battle outcome "
               f"{game.b.read8(BATTLE_OUTCOME)}, not won")
    game.expect(4, 3, (7, 8), party=1)
    game.save("s4_lab_after_rival", "S4 start: Oak's lab after winning the rival battle; the rival "
              "has left; player free on the trigger row near the exit, facing down; Charmander Lv6, "
              "healed to full by the game after the battle")


def stage_route1(game: Game):
    """Out of the lab and north to Route 1."""
    game.walk("D4 L1")
    game.warp(DOWN, 3, 0)  # the lab's doormat is (6,12)
    game.expect(3, 0, (16, 14))
    game.walk("L4 U13 U1")
    game.warp(UP, 3, 19)
    game.expect(3, 19, (12, 39), party=1)
    game.wait(lambda: not game.has_task(TASK_MAP_NAME_POPUP), 300, "the ROUTE 1 popup to go")
    game.save("fx_route1_overworld", "Route 1 at its south end, standing free facing up with "
              "Charmander, tall grass just ahead, map name popup gone")


def walk_grass_until_encounter(game: Game, cap: int = 40):
    """Step up and down between (12,36) and (12,37), Route 1 tall grass, until a
    wild encounter locks the field."""
    for _ in range(cap):
        game.press(UP if game.pos()[1] == 37 else DOWN)
        game.wait(lambda: game.free() or game.fields_locked(), 120, "step or encounter")
        if game.fields_locked():
            return
    game.fail(f"no wild encounter in {cap} steps")


def stage_wild_battle(game: Game):
    """Walk in the grass until a wild encounter; win it with Scratch. Fight more
    encounters, without fixtures, until Charmander has lost some HP."""
    game.walk("U2")
    game.expect(3, 19, (12, 37))
    walk_grass_until_encounter(game)
    game.wait(lambda: game.in_battle() and game.printing(), 900, "wild battle intro text")
    # The intro text ends in a prompt: printer 0 waits in RENDER_STATE_CLEAR (2), still active.
    game.wait(lambda: game.b.read8(TEXT_PRINTERS + 0x1C) == 2, 300, "intro text waiting for A")
    game.check(game.battle_species(1) == SPECIES_RATTATA, "the first wild Pokemon is not the Rattata "
               "the descriptions below name: the script changed, re-check them")
    game.save("fx_wild_battle_message", "wild battle on Route 1: 'Wild RATTATA appeared!' (Lv3) "
              "fully printed with the down arrow, waiting for A (the text printer stays active while it waits)")
    game.press(A)
    game.wait(lambda: game.controller() == PLAYER_CHOOSE_ACTION, 600, "wild battle action menu")
    game.step(FRAME_LAG)
    game.save("fx_wild_battle_menu", "the same wild battle at 'What will CHARMANDER do?' "
              "FIGHT/BAG/POKEMON/RUN")
    game.press(A)  # FIGHT
    game.wait(lambda: game.controller() == PLAYER_CHOOSE_MOVE, 300, "move menu")
    game.step(FRAME_LAG)
    game.save("fx_battle_move_menu", "the same wild battle in the FIGHT move list (SCRATCH, GROWL)")
    battles = 1
    while True:
        a_until(game, game.free, 200, f"control after wild battle {battles}")
        game.check(game.b.read8(BATTLE_OUTCOME) == B_OUTCOME_WON, f"wild battle {battles} not won")
        game.expect(3, 19, party=1)
        level, hp, max_hp = game.party()[0]
        if hp < max_hp:
            print(f"  {battles} wild battle(s); Charmander Lv{level} {hp}/{max_hp} HP", flush=True)
            break
        game.check(battles < 5, f"Charmander still undamaged after {battles} wild battles")
        walk_grass_until_encounter(game)
        battles += 1


def stage_menus(game: Game):
    """Start menu, party menu and bag, opened on Route 1 after the wild battle."""
    open_start_menu(game)
    game.save("fx_start_menu", "start menu open on Route 1 (POKEMON, BAG, RED, SAVE, OPTION, EXIT) "
              "with the cursor on SAVE: the menu keeps its cursor index, left at 3 by the options step")
    start_menu_select(game, MENU_POKEMON)
    game.wait(lambda: game.cb2() == CB2_PARTY_MENU, 300, "party menu")
    game.wait(lambda: not game.fade_active(), 300, "party menu fade-in")
    game.save("fx_party_menu", "party menu from the start menu: Charmander alone, with reduced HP, "
              "'Choose POKEMON or CANCEL.'")
    back_to_start_menu(game)
    start_menu_select(game, MENU_BAG)
    game.wait(lambda: game.cb2() == CB2_BAG_MENU, 300, "bag")
    game.wait(lambda: not game.fade_active(), 300, "bag fade-in")
    game.save("fx_bag_menu", "bag from the start menu: ITEMS pocket, empty apart from CANCEL")
    back_to_start_menu(game)
    close_start_menu(game)
    game.expect(3, 19, party=1)


STAGES = [stage_boot, stage_options, stage_leave_house, stage_town_sign, stage_meet_oak,
          stage_choose_starter, stage_rival_battle, stage_route1, stage_wild_battle, stage_menus]


# --- outputs -----------------------------------------------------------------------

def after_digests(saved: list[Saved], out: Path, rom: Path | None = None):
    """Load each state in a fresh bridge, check its memory matches what was saved,
    and record the frame after AFTER_FRAMES idle frames. ``rom``: another game file than ROM."""
    from harness.emu.bridge import MgbaBridge
    b = MgbaBridge(rom or ROM)
    for s in saved:
        b.load_state(out / f"{s.name}.state")
        if ram_digest(b) != s.ram_sha256 or frame_digest(b) != s.frame_sha256:
            raise StageError(f"{s.name}: memory or frame after a load differs from the run that saved it")
        b.step(AFTER_FRAMES)
        s.after_sha256 = frame_digest(b)


def carried_over(out: Path) -> tuple[dict, list[str]]:
    """Entries and README rows that another builder added to ``out`` (manifest entries with
    a "builder" key, such as the S5 state), so a rebuild here does not delete them."""
    try:
        old = json.loads((out / "manifest.json").read_text())["states"]
        readme = (out / "README.md").read_text().splitlines(keepends=True)
    except (OSError, KeyError, ValueError):
        return {}, []
    states = {name: e for name, e in old.items() if "builder" in e}
    return states, [l for l in readme if any(l.startswith(f"| `{name}`") for name in states)]


def write_manifest(game: Game, out: Path, bridge, carried: dict):
    manifest = {
        "rom_sha1": bridge.rom_sha1(),
        "core": bridge.core_version(),
        "presses": game.presses,
        "frames": game.frames,
        "after_frames": AFTER_FRAMES,
        "states": {s.name: {"map": [s.pos[2], s.pos[3]], "pos": [s.pos[0], s.pos[1]],
                            "party": [list(p) for p in s.party], "shows": s.shows,
                            "frame_sha256": s.frame_sha256, "ram_sha256": s.ram_sha256,
                            "after_sha256": s.after_sha256}
                   for s in game.saved},
    }
    manifest["states"].update(carried)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")


MAP_NAMES = {  # (group, number) -> name, from data/maps/map_groups.json in pret
    (0, 0): "none (no map is loaded before the intro ends)",
    (3, 0): "Pallet Town", (3, 1): "Viridian City", (3, 19): "Route 1", (4, 0): "Player's house 1F",
    (4, 1): "Player's house 2F", (4, 3): "Oak's lab",
}

README_HEAD = """\
# FireRed save states

Generated by `tools/build_states.py`; do not edit by hand. Rebuild with

    .venv/bin/python tools/build_states.py

which plays FireRed (US v1.0) from power-on by a fixed input sequence and
rewrites every state, `manifest.json` and this file. The emulator is
deterministic, so a rebuild gives the same game memory and frames (compare
`manifest.json`; `tests/test_states.py` checks the states against it).

- ROM SHA-1 `{rom}`, {core}.
- Script: {presses} presses (12 frames held, 12 released), {frames} frames in all.
- Player RED (boy), rival BLUE, both typed on the naming screen.
- Options set before S1: text speed FAST, battle scene OFF. Every state but `s0_new_game` has them.
- Starter Charmander, no nickname. The rival battle (Squirtle Lv5) is won with
  SCRATCH every turn; the game heals the party afterwards.
- `s5_viridian_pokedex` is not made by this sequence: `tools/build_state_s5.py` makes it from
  a candidate state in `tests/fixtures/reader/` and adds its own manifest entry (marked
  `"builder"`) and row below. A rebuild here keeps both; run that script again if the
  states it depends on change.
- `s0_new_game` is made by `tools/build_state_s0.py` from power-on, with its own manifest
  entry and row in the same way. It is the start of the new-game intro, before any name is
  chosen, so it has the game's own options (text MID, battle scene ON) and no map.
- States are mGBA PNG states (screenshot, core state and flash). Opening one as
  an image shows its screenshot. Load them with `MgbaBridge.load_state`.

Positions are `SaveBlock1.pos` (map tile coordinates) and maps are
`group.number`. Party is level and HP of each member (all Charmander here).

| State | Map | Pos | Party | What is on screen |
| --- | --- | --- | --- | --- |
"""


def readme_row(name: str, entry: dict) -> str:
    """One README table row from a manifest-style entry."""
    (g, n), (x, y) = entry["map"], entry["pos"]
    party = ", ".join(f"Charmander Lv{lv} {hp}/{mx} HP" for lv, hp, mx in entry["party"]) or "none"
    return f"| `{name}` | {g}.{n} {MAP_NAMES.get((g, n), '?')} | ({x},{y}) | {party} | {entry['shows']} |\n"


def write_readme(game: Game, out: Path, bridge, carried_rows: list[str]):
    lines = [README_HEAD.format(rom=bridge.rom_sha1(), core=bridge.core_version(),
                                presses=game.presses, frames=game.frames)]
    for st in game.saved:
        x, y, g, n = st.pos
        lines.append(readme_row(st.name, {"map": [g, n], "pos": [x, y], "party": st.party, "shows": st.shows}))
    lines.extend(carried_rows)
    (out / "README.md").write_text("".join(lines))


def run(out: Path, start: str | None = None) -> Game:
    from harness.emu.bridge import MgbaBridge
    out.mkdir(parents=True, exist_ok=True)
    carried, carried_rows = carried_over(out)
    bridge = MgbaBridge(ROM)
    game = Game(bridge, out)
    names = [f.__name__.removeprefix("stage_") for f in STAGES]
    first = 0
    if start is not None:
        if start not in names:
            raise SystemExit(f"unknown stage {start}; stages are {', '.join(names)}")
        first = names.index(start)
        if first:
            bridge.load_state(out / f"stage_{names[first - 1]}.state")
    for name, func in zip(names[first:], STAGES[first:]):
        game.stage = name
        print(f"stage {name}", flush=True)
        func(game)
        if start is not None:
            (out / f"stage_{name}.state").write_bytes(bridge.state_bytes())
    print(f"{game.presses} presses, {game.frames} frames", flush=True)
    if start is None:
        if game.frames != bridge.frame_count():
            raise StageError(f"frame bookkeeping: counted {game.frames}, bridge ran {bridge.frame_count()}")
        after_digests(game.saved, out)
        write_manifest(game, out, bridge, carried)
        write_readme(game, out, bridge, carried_rows)
    return game


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=OUT, help="output folder (default states/firered)")
    parser.add_argument("--from", dest="start", help="development: start at this stage")
    args = parser.parse_args(argv)
    if args.start is not None and args.out.resolve() == OUT.resolve():
        raise SystemExit("--from writes partial results; give a scratch --out folder")
    try:
        run(args.out, args.start)
    except StageError as error:
        raise SystemExit(f"FAILED {error}")


if __name__ == "__main__":
    main()
