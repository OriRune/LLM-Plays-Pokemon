"""WP2.16: the PC is read.

In the Nov 29, 2026 Gemma run (turns 208 to 226) the model lost 19 turns at the Pokémon Center's
PC: "Which PC should be accessed?" showed no entries and no cursor, and the player's PC menu and
item storage read as a cutscene or an unreadable screen. The ROM tests drive each PC screen
through ``Gen3Adapter.act`` from the committed states and check the text and cursor at every
cursor position; the frames they compared were saved (set ``PC_FRAMES=DIR``) and looked at.
The Potion is withdrawn from the bedroom PC by choosing entries from the harness's text only
(``choose``). The mode reader's readings of the PC screens are recorded in
``tests/fixtures/pc/moments.json`` (regenerate with ``UPDATE_PC_FIXTURES=1``) and replayed
without the ROM.
"""
from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkTo
from harness.gen3.actions import View, cursor_label, decide, kind
from harness.gen3.facts import mode_words
from harness.gen3.mode import ModeState, read_mode
from harness.gen3.profiles import FIRERED_US_V10 as PROFILE

ROOT = Path(__file__).resolve().parent
PC = ROOT / "fixtures" / "pc"
MOMENTS = PC / "moments.json"
STATES = ROOT.parent / "states" / "firered"
A, B, UP, DOWN = Button.A, Button.B, Button.UP, Button.DOWN

WHICH_PC = "Which PC should be accessed?"
WHICH_PC_ENTRIES = ["SOMEONE'S PC", "RED's PC", "PROF. OAK's PC", "LOG OFF"]
TOP = "What would you like to do?"
TOP_ENTRIES = ["ITEM STORAGE", "MAILBOX", "TURN OFF"]
ITEM_STORAGE_ENTRIES = ["WITHDRAW ITEM", "DEPOSIT ITEM", "CANCEL"]
# The box under a list of items shows the description of the one under the cursor (WP2.19)
POTION_ABOUT = "POTION: A spray-type wound medicine. It restores the HP of one POKéMON by 20 points."
PC_CANCEL_ABOUT = "CANCEL: Return to the PC."
ITEM_STORAGE_MESSAGES = ["Take out items from the PC.", "Store items in the PC.", "Go back to the\nprevious menu."]
STORAGE_ENTRIES = ["WITHDRAW POKéMON", "DEPOSIT POKéMON", "MOVE POKéMON", "MOVE ITEMS", "SEE YA!"]
STORAGE_MESSAGES = ["You can withdraw a POKéMON if you\nhave any in a BOX.",
                    "You can deposit your party\nPOKéMON in any BOX.",
                    "You can move POKéMON that are\nstored in any BOX.",
                    "You can move items held by any\nPOKéMON in a BOX or your party.",
                    "See you later!"]


def menu(message: str | None, entries: list[str], cursor: int) -> str:
    lines = [message] if message else []
    return "\n".join(lines + [("> " if i == cursor else "  ") + e for i, e in enumerate(entries)])


def entries_of(text: str) -> tuple[list[str], int]:
    """The entries of a one-column menu text and the cursor's index (as a model reads them)."""
    entries, cursor = [], -1
    for line in text.split("\n"):
        if line.startswith(("> ", "  ")):
            if line.startswith("> "):
                cursor = len(entries)
            entries.append(line[2:].strip())
    return entries, cursor


# --- without the ROM ---------------------------------------------------------------------------

def ms(detail, idle=True, waiting="menu", text=None, mode="other"):
    return ModeState(mode, detail, idle, waiting if idle else None, text)


def view(m):
    return View(m, (4, 1), (1, 2), "up")


def test_policy_for_the_pc_screens():
    top = ms("pc_menu", text=menu(TOP, TOP_ENTRIES, 0))
    top2 = ms("pc_menu", text=menu(TOP, TOP_ENTRIES, 1))
    storage = ms("pc_item_storage", text=menu(ITEM_STORAGE_MESSAGES[0], ITEM_STORAGE_ENTRIES, 0))
    items = ms("pc_items", text="WITHDRAW ITEM\n> POTION x1\n  CANCEL")
    submenu = ms("pc_item_submenu", text="POTION is selected.\n> WITHDRAW\n  GIVE\n  CANCEL")
    submenu2 = ms("pc_item_submenu", text="POTION is selected.\n  WITHDRAW\n> GIVE\n  CANCEL")
    box = ms("pc_box", text="POKéMON storage boxes (opened for WITHDRAW POKéMON).")
    smenu = ms("pc_storage_menu", text=menu(STORAGE_MESSAGES[0], STORAGE_ENTRIES, 0))

    def d(before, after, button):
        return decide(view(before), view(after), button, printed=False, changed=True)

    assert d(top, top2, DOWN) == (None, 11)                   # a cursor move goes on
    assert d(top, storage, A) == ("dialog_changed", 14)       # a new menu stops
    assert d(storage, top, B) == (None, 12)                   # backing out goes on
    assert d(storage, items, A) == ("dialog_changed", 14)
    assert d(items, submenu, A) == ("dialog_changed", 6)      # a new question stops
    assert d(submenu, submenu2, DOWN) == (None, 5)
    assert d(submenu, items, B) == (None, 12)                 # B is its CANCEL
    assert d(smenu, box, A) == ("dialog_changed", 14)         # the boxes (WP2.30)
    assert kind(box) == "menu"
    assert cursor_label(submenu2.text) == "GIVE" and cursor_label(storage.text) == "WITHDRAW ITEM"
    for detail in ("pc_menu", "pc_item_storage", "pc_items", "pc_item_submenu", "pc_storage_menu", "pc_box"):
        assert "cannot describe" not in mode_words(ms(detail))


class RecordingBridge:
    """Wraps a bridge and records every range read (as in tests/test_results.py)."""

    def __init__(self, bridge):
        self.bridge = bridge
        self.reads: dict[int, bytes] = {}

    def read_range(self, address, length):
        data = self.bridge.read_range(address, length)
        if length and len(self.reads.get(address, b"")) < length:
            self.reads[address] = data
        return data

    def read8(self, address):
        return self.read_range(address, 1)[0]

    def read16(self, address):
        return int.from_bytes(self.read_range(address, 2), "little")

    def read32(self, address):
        return int.from_bytes(self.read_range(address, 4), "little")


class ReplayBridge(RecordingBridge):
    """Serves reads from a recording; a read outside it is an error, not a zero."""

    def __init__(self, reads: dict[int, bytes]):
        self.reads = reads

    def read_range(self, address, length):
        if length == 0:
            return b""
        for start, data in self.reads.items():
            if start <= address and address + length <= start + len(data):
                return data[address - start:address - start + length]
        raise AssertionError(f"read of {length} bytes at {address:#010x} is not in the recording")


def summary(m):
    return [m.mode, m.detail, m.idle, m.waiting_for, m.text, m.text_printing]


def _moments():
    if not MOMENTS.is_file():
        return {}
    return json.loads(MOMENTS.read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", sorted(_moments()))
def test_replay_moment(name):
    moment = _moments()[name]
    reads = {int(k, 16): bytes.fromhex(v) for k, v in moment["reads"].items()}
    assert summary(read_mode(ReplayBridge(reads), PROFILE)) == moment["expect"]


def test_the_moments_cover_every_pc_screen():
    details = {tuple(m["expect"][:3]) for m in _moments().values()}
    for detail in ("multichoice", "pc_menu", "pc_item_storage", "pc_items", "pc_item_submenu", "quantity",
                   "dialog", "bag", "pc_storage_menu", "pc_box", "yes_no"):
        assert ("other", detail, True) in details, detail


# --- the real game -------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


RECORDERS: list = []     # test_capture puts a callback here: (name, bridge) for every checked reading


class Driver:
    """Plays through ``act`` and keeps the frame of every reading it checks."""

    def __init__(self, bridge, state: Path, scenario: str):
        from harness.gen3.adapter import Gen3Adapter
        from harness.gen3.scenarios import find_scenario
        self.bridge = bridge
        self.adapter = Gen3Adapter(bridge)
        self.adapter.start(dataclasses.replace(find_scenario(scenario), state_path=state), 0)
        self.frames = os.environ.get("PC_FRAMES")
        self.shots = 0

    def run(self, *items, auto=True):
        presses = [i if isinstance(i, WalkTo) else Press(*i) if isinstance(i, tuple) else Press(i) for i in items]
        return self.adapter.act(presses, auto_advance_text=auto)

    def now(self, name: str | None = None) -> ModeState:
        m = read_mode(self.bridge, PROFILE)
        if name and self.frames:
            self.shots += 1
            Path(self.frames).mkdir(parents=True, exist_ok=True)
            self.bridge.frame().save(Path(self.frames) / f"{self.shots:03d}_{name}.png")
        if name:
            for record in RECORDERS:
                record(name, self.bridge)
        return m

    def check(self, name: str, detail: str, text: str) -> ModeState:
        m = self.now(name)
        assert (m.mode, m.detail, m.idle, m.text) == ("other", detail, True, text), (name, m.text, m.debug)
        return m

    def walk_menu(self, name: str, detail: str, message, entries: list[str], wraps: bool = False):
        """From the first entry, DOWN through every entry and back UP, checking each reading."""
        messages = message if isinstance(message, list) else [message] * len(entries)
        self.check(f"{name}_0", detail, menu(messages[0], entries, 0))
        for i in range(1, len(entries)):
            r = self.run(DOWN)
            assert r.feedback == f"Pressed DOWN: cursor is now on {entries[i]}.", r.feedback
            assert r.stop_event is None
            self.check(f"{name}_{i}", detail, menu(messages[i], entries, i))
        if wraps:
            r = self.run(DOWN)
            assert r.feedback == f"Pressed DOWN: cursor is now on {entries[0]}."
            self.run(UP)
        else:
            assert self.run(DOWN).feedback == "Nothing changed after DOWN."
        for i in range(len(entries) - 2, -1, -1):
            self.run(UP)
            self.check(f"{name}_{i}_up", detail, menu(messages[i], entries, i))

    def choose(self, label: str, auto=True):
        """Move the cursor to ``label`` and press A, reading only the harness's text."""
        entries, cursor = entries_of(self.now().text)
        target = entries.index(label)
        steps = target - cursor
        items = ([(DOWN, steps)] if steps > 0 else [(UP, -steps)] if steps < 0 else []) + [A]
        return self.run(*items, auto=auto)


def at_bedroom_pc(bridge) -> Driver:
    d = Driver(bridge, STATES / "s1_bedroom.state", "S1")
    assert d.run(WalkTo(1, 1), auto=False).feedback == "Walked 9 steps to (1,2), next to (1,1), facing up."
    return d


def at_center_pc(bridge) -> Driver:
    d = Driver(bridge, STATES / "s5_viridian_pokedex.state", "S5")
    d.run(UP)
    assert d.run(UP).feedback == "Pressed UP: entered Viridian City - Pokémon Center 1F."
    assert d.run(WalkTo(11, 1), auto=False).feedback.endswith("next to (11,1), facing up.")
    return d


@pytest.mark.rom
def test_bedroom_pc_withdraws_the_potion(bridge):
    d = at_bedroom_pc(bridge)
    r = d.run(A)
    assert r.seen_text == ("RED booted up the PC.",)
    assert r.feedback == ("Pressed A: a dialog opened from looking at the tile (1,1), where no person stands. The text was advanced for you (1 box), and now the PC's "
                          "menu is open.")
    assert "Mode: the PC's menu is open" in d.adapter.observe().facts_text
    d.walk_menu("top", "pc_menu", TOP, TOP_ENTRIES)
    r = d.choose("ITEM STORAGE")
    assert r.feedback == "Pressed A: the item storage menu opened, cursor on WITHDRAW ITEM."
    d.walk_menu("item_storage", "pc_item_storage", ITEM_STORAGE_MESSAGES, ITEM_STORAGE_ENTRIES)
    r = d.choose("WITHDRAW ITEM")
    assert r.feedback == "Pressed A: the list of items stored in the PC opened, cursor on POTION x1."
    d.check("withdraw_list", "pc_items", "WITHDRAW ITEM\n> POTION x1\n  CANCEL\n" + POTION_ABOUT)
    assert d.run(DOWN).feedback == "Pressed DOWN: cursor is now on CANCEL."
    d.check("withdraw_list_cancel", "pc_items", "WITHDRAW ITEM\n  POTION x1\n> CANCEL\n" + PC_CANCEL_ABOUT)
    r = d.run(UP, A, DOWN)          # a new question stops what follows
    assert r.feedback == ("Pressed UP, A: cursor is now on POTION x1, then an item submenu opened. A question came "
                          "up after A, so the action you sent after it was not run.")   # WP7.48
    assert r.stop_event == "dialog_changed" and r.executed == (UP, A)
    d.walk_menu("item_submenu", "pc_item_submenu", "POTION is selected.", ["WITHDRAW", "GIVE", "CANCEL"])
    assert d.run(B).feedback == "Pressed B: went back to the list of items stored in the PC, cursor on POTION x1."
    d.choose("POTION x1")
    r = d.choose("WITHDRAW")
    assert r.seen_text == ("Withdrew 1\nPOTION(s).",)
    assert r.feedback == ("Pressed A: answered WITHDRAW. The text was advanced for you (1 box), and now the list "
                          "of items stored in the PC is open. Bag gained Potion x1.")
    d.check("withdrawn", "pc_items", "WITHDRAW ITEM\n> CANCEL\n" + PC_CANCEL_ABOUT)
    assert "Bag: ITEMS: Potion x1" in d.adapter.observe().facts_text
    assert d.run(B).feedback == "Pressed B: went back to the item storage menu, cursor on WITHDRAW ITEM."
    r = d.choose("WITHDRAW ITEM")
    assert r.seen_text == ("There are no items.",)
    d.check("no_items", "pc_item_storage", menu(ITEM_STORAGE_MESSAGES[0], ITEM_STORAGE_ENTRIES, 0))
    r = d.choose("CANCEL")
    assert d.now().detail == "pc_menu"
    r = d.choose("TURN OFF")
    assert r.feedback == "Pressed DOWN x2, A: cursor is now on TURN OFF, then the menu closed and you can move."


@pytest.mark.rom
def test_bedroom_pc_quantities_and_deposit(bridge):
    d = at_bedroom_pc(bridge)
    d.adapter.operator_command("give POTION 3")
    d.run(A)
    d.choose("ITEM STORAGE")
    r = d.choose("DEPOSIT ITEM")
    assert r.feedback == "Pressed DOWN, A: cursor is now on DEPOSIT ITEM, then the bag opened, cursor on POTION x3."
    d.check("deposit_bag", "bag", "DEPOSIT ITEM: choose an item from your bag (ITEMS pocket) to store in the PC\n"
                                  "> POTION x3\n  CANCEL\n" + POTION_ABOUT)
    r = d.run(A)
    assert r.feedback == "Pressed A: a quantity box appeared."
    controls = "UP and DOWN change the amount by 1, RIGHT and LEFT by 10 (from 1 to 3). A chooses it, B cancels."
    d.check("deposit_quantity", "quantity", f"Deposit how many\nPOTION(s)?\nQuantity: x001\n{controls}")
    assert d.run(UP).feedback == "Pressed UP: the amount is now 2."
    d.check("deposit_quantity_2", "quantity", f"Deposit how many\nPOTION(s)?\nQuantity: x002\n{controls}")
    r = d.run(A, auto=False)
    d.check("deposited_message", "dialog", "Deposited 2\nPOTION(s).")
    r = d.run(A)
    assert r.feedback == "Pressed A: the bag opened, cursor on POTION x1. Bag lost Potion x2."
    d.check("deposited", "bag", "DEPOSIT ITEM: choose an item from your bag (ITEMS pocket) to store in the PC\n"
                                "> POTION x1\n  CANCEL\n" + POTION_ABOUT)
    d.choose("CANCEL")
    d.check("back_from_deposit", "pc_item_storage", menu(ITEM_STORAGE_MESSAGES[1], ITEM_STORAGE_ENTRIES, 1))
    d.choose("WITHDRAW ITEM")
    d.check("pc_list_3", "pc_items", "WITHDRAW ITEM\n> POTION x3\n  CANCEL\n" + POTION_ABOUT)
    d.choose("POTION x3")
    r = d.choose("WITHDRAW")
    assert r.feedback == "Pressed A: answered WITHDRAW."
    d.check("withdraw_quantity", "quantity", "Withdraw how many\nPOTION(s)?\nQuantity: x001\n" + controls)
    assert d.run(DOWN).feedback == "Pressed DOWN: the amount is now 3."      # round to the most
    d.check("withdraw_quantity_3", "quantity", "Withdraw how many\nPOTION(s)?\nQuantity: x003\n" + controls)
    r = d.run(B)
    assert r.feedback == "Pressed B: went back to the list of items stored in the PC, cursor on POTION x3."
    d.choose("POTION x3")
    d.choose("WITHDRAW")
    r = d.run(A, auto=False)
    assert r.feedback == "Pressed A: a message appeared. Bag gained Potion x1."
    d.check("withdrew_message", "dialog", "Withdrew 1\nPOTION(s).")
    r = d.run(A)
    d.check("withdrew_one", "pc_items", "WITHDRAW ITEM\n> POTION x2\n  CANCEL\n" + POTION_ABOUT)
    assert "Bag: ITEMS: Potion x2" in d.adapter.observe().facts_text


@pytest.mark.rom
def test_pokemon_center_pc_and_storage(bridge):
    d = at_center_pc(bridge)
    r = d.run(A)
    assert r.seen_text == ("RED booted up the PC.",)
    assert r.feedback.endswith("and now a question is waiting.")
    assert "Mode: a choice menu is open" in d.adapter.observe().facts_text
    d.walk_menu("which_pc", "multichoice", WHICH_PC, WHICH_PC_ENTRIES, wraps=True)
    # RED's PC: the same menus as in the bedroom; TURN OFF goes back to the choice
    r = d.choose("RED's PC")
    assert r.seen_text == ("Accessed RED's PC.",)
    d.check("center_top", "pc_menu", menu(TOP, TOP_ENTRIES, 0))
    d.choose("TURN OFF")
    d.check("which_pc_again", "multichoice", menu(WHICH_PC, WHICH_PC_ENTRIES, 0))
    # SOMEONE'S PC: the Pokémon storage system
    r = d.choose("SOMEONE'S PC")
    assert r.seen_text == ("Accessed Someone's PC.", "POKéMON Storage System opened.")
    assert r.feedback.endswith("and now the Pokémon storage menu is open.")
    d.walk_menu("storage", "pc_storage_menu", STORAGE_MESSAGES, STORAGE_ENTRIES, wraps=True)
    r = d.choose("DEPOSIT POKéMON", auto=False)
    d.check("storage_refusal", "dialog", "Can't deposit the last POKéMON!")
    r = d.run(A)
    d.check("storage_refused", "pc_storage_menu", menu(STORAGE_MESSAGES[1], STORAGE_ENTRIES, 1))
    r = d.choose("WITHDRAW POKéMON")
    assert r.feedback == ("Pressed UP, A: cursor is now on WITHDRAW POKéMON, then the Pokémon storage boxes "
                          "opened: BOX1, empty.")
    assert d.adapter.last_details["settles"][-1][0] == "idle"
    box = ("POKéMON storage boxes, opened for WITHDRAW POKéMON.\nBOX1: empty (30 free slots, 5 rows of 6).\n"
           "The cursor is on row 1, column 1 (empty).\nAbove row 1 is the box's name (LEFT and RIGHT there show another "
           "box, A opens the box's menu); below row 5 are the buttons PARTY POKéMON and CLOSE BOX.")
    d.check("box", "pc_box", box)
    assert "Mode: the PC's Pokémon storage boxes are open" in d.adapter.observe().facts_text
    r = d.run(B)
    assert r.feedback == "Pressed B: a yes/no question appeared."
    d.check("box_continue", "yes_no", "Continue BOX operations?\n  YES\n> NO")
    assert d.run(UP).feedback == "Pressed UP: cursor is now on YES."
    d.check("box_continue_yes", "yes_no", "Continue BOX operations?\n> YES\n  NO")
    assert d.run(A).feedback == "Pressed A: answered YES."
    d.check("box_again", "pc_box", box)
    d.run(B)
    r = d.run(B)                                                  # B on the question leaves too
    assert r.feedback == "Pressed B: answered NO."
    d.check("box_left", "pc_storage_menu", menu(STORAGE_MESSAGES[0], STORAGE_ENTRIES, 0))
    r = d.choose("SEE YA!")
    assert d.now().detail == "multichoice"
    r = d.choose("LOG OFF")
    assert r.feedback.endswith("the menu closed and you can move.") or "you can move" in r.feedback, r.feedback
    assert d.now().mode == "overworld"


@pytest.mark.rom
def test_which_pc_entries_follow_the_flags(bridge):
    # CreatePCMenuWindow: BILL'S PC once FLAG_SYS_NOT_SOMEONES_PC is set, HALL OF FAME after the
    # game is cleared. The flags are set by operator commands; the frames were compared by eye.
    d = at_center_pc(bridge)
    d.adapter.operator_command("flag SYS_NOT_SOMEONES_PC on")
    d.adapter.operator_command("flag SYS_GAME_CLEAR on")
    d.run(A)
    entries = ["BILL'S PC", "RED's PC", "PROF. OAK's PC", "HALL OF FAME", "LOG OFF"]
    d.check("which_pc_flags_0", "multichoice", menu(WHICH_PC, entries, 0))
    r = d.run((DOWN, 3))
    assert r.feedback == "Pressed DOWN x3: cursor is now on HALL OF FAME."
    d.check("which_pc_flags_3", "multichoice", menu(WHICH_PC, entries, 3))
    r = d.choose("BILL'S PC")
    assert r.seen_text == ("Accessed BILL's PC.", "POKéMON Storage System opened.")


# --- recording the readings (run on purpose with UPDATE_PC_FIXTURES=1) ----------------------------

@pytest.mark.rom
@pytest.mark.skipif(not os.environ.get("UPDATE_PC_FIXTURES"), reason="set UPDATE_PC_FIXTURES=1 to regenerate")
def test_capture(bridge):
    moments = {}
    wanted = {"deposited_message", "withdrew_message", "storage_refusal", "top_1", "item_storage_2",
              "withdraw_list", "item_submenu_1", "withdrawn", "deposit_bag", "deposit_quantity_2",
              "withdraw_quantity", "which_pc_1", "storage_3", "box", "box_continue"}

    def record(name, b):
        if name not in wanted:
            return
        rec = RecordingBridge(b)
        m = read_mode(rec, PROFILE)
        moments[name] = {"expect": summary(m), "reads": {"%08x" % k: v.hex() for k, v in sorted(rec.reads.items())}}

    RECORDERS.append(record)
    try:
        test_bedroom_pc_withdraws_the_potion(bridge)
        test_bedroom_pc_quantities_and_deposit(bridge)
        test_pokemon_center_pc_and_storage(bridge)
    finally:
        RECORDERS.remove(record)
    assert set(moments) == wanted, wanted - set(moments)
    PC.mkdir(parents=True, exist_ok=True)
    MOMENTS.write_text(json.dumps(moments, indent=0, sort_keys=True) + "\n", encoding="utf-8")
