"""WP2.19: the texts the game shows for items, and a status inflicted in battle.

1. Item descriptions. The bag (field and battle, the Mart's sell list and the PC's DEPOSIT ITEM),
   the Mart's buy list and the PC's withdraw list show, in a box under the list, the description of
   the entry under the cursor (``gItems[item].description``; on the last entry "CLOSE BAG", "Quit
   shopping." or "Return to the PC."; a TM in the PC shows its move's name). With buttons the screen
   text ends with that one line, "LABEL: description". Under ``menu_choice`` the model never moves the
   cursor, so every entry carries its own description (``Choice.about``), the other pockets' items
   too, one per line under "In the X pocket:". ``about`` is not part of ``Choice.line``, so a choose
   is matched as before. Every text below was compared with the frame on screen (set
   ``WP219_FRAMES=DIR`` to save the frames the ROM tests check).
2. T2845 of ``runs/20261203-053515_*``: Wartortle was paralysed during the act and the result line
   says nothing of it. Reproduced through ``act`` from the run's save of that turn: the game's own
   line "WARTORTLE is paralyzed! It may be unable to move!" went by in ``seen_text``, which the next
   prompt shows under "Text shown during your last action", and the party line the turn after says
   "paralysis". Not a fault; the result line is left as it is.

Without the ROM: the words. With the ROM (marked ``rom``): saves of the 12B game replayed from its
checkpoints (``tests/fixtures/wp219/README.md``), the Mart state of ``tests/fixtures/results`` and
the bedroom PC.
"""
from __future__ import annotations

import dataclasses
import os
import struct
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Choose, Press, WalkAround, WalkTo
from harness.gen3.actions import match_choice
from harness.gen3.mode import Choice, Menu, _described, choice_text, read_mode

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "wp219"

ANTIDOTE = "A spray-type medicine. It heals one POKéMON from a poisoning."
ESCAPE_ROPE = "A long, durable rope. Use it to escape instantly from a cave or a dungeon."
STAR_PIECE = "A shard of a pretty gem that sparkles in a red color. It can be sold at a high price."
TEACHY_TV = "A television set that is tuned to a program with useful tips for novice TRAINERS."
TM_CASE = "A case that holds TMs and HMs. It is attached to the BAG's compartment for important items."
POKE_BALL = "A BALL thrown to catch a wild POKéMON. It is designed in a capsule style."
POTION = "A spray-type wound medicine. It restores the HP of one POKéMON by 20 points."
PARLYZ_HEAL = "A spray-type medicine. It heals one POKéMON from paralysis."

# The 12B's bag at T2839 to T2845 (Mt. Moon), as the choice list shows it (the same in the field and in battle)
LATE_BAG_CHOICES = "\n".join([
    "Bag pocket: ITEMS",
    f"ANTIDOTE x1: {ANTIDOTE}",
    f"ESCAPE ROPE x1: {ESCAPE_ROPE}",
    f"STAR PIECE x1: {STAR_PIECE}",
    "CANCEL: CLOSE BAG",
    "In the KEY ITEMS pocket:",
    f"TEACHY TV: {TEACHY_TV}",
    f"TM CASE: {TM_CASE}",
    "In the POKé BALLS pocket:",
    f"POKé BALL x5: {POKE_BALL}",
    'Send {"choose": "ANTIDOTE"} to pick one; an item in another pocket can be chosen too.',
])


def bag_text(entries: list[str], cursor: int, about: str, head: str = "Bag pocket: ITEMS >") -> str:
    lines = [head, "LEFT and RIGHT change the pocket."]
    lines += [("> " if i == cursor else "  ") + e for i, e in enumerate(entries)]
    return "\n".join(lines + [about])


# --- without the ROM ---------------------------------------------------------------------------

def test_an_entry_with_a_description_is_listed_with_it_and_matched_without_it():
    potion = Choice("POTION", "x5", about=POTION)
    assert potion.line == "POTION x5"                               # what a choose is matched against
    menu = Menu((potion, Choice("CANCEL", about="CLOSE BAG")), 0, pocket=0, pocket_name="ITEMS")
    assert choice_text(menu) == ("Bag pocket: ITEMS\n"
                                 f"POTION x5: {POTION}\n"
                                 "CANCEL: CLOSE BAG\n"
                                 'Send {"choose": "POTION"} to pick one.')
    assert match_choice(menu.choices, "POTION x5") == ("found", [0])
    assert match_choice(menu.choices, "potion") == ("found", [0])
    assert match_choice(menu.choices, "wound medicine") == ("unknown", [])   # a description is not a name


def test_the_other_pockets_items_are_listed_one_per_line_under_their_pocket():
    menu = Menu((Choice("ANTIDOTE", "x1", about=ANTIDOTE), Choice("CANCEL", about="CLOSE BAG"),
                 Choice("TEACHY TV", pocket=1, about=TEACHY_TV), Choice("POKé BALL", "x5", pocket=2, about=POKE_BALL)),
                0, pocket=0, pocket_name="ITEMS", pockets=("ITEMS", "KEY ITEMS", "POKé BALLS"))
    assert choice_text(menu).split("\n")[3:] == [
        "In the KEY ITEMS pocket:", f"TEACHY TV: {TEACHY_TV}",
        "In the POKé BALLS pocket:", f"POKé BALL x5: {POKE_BALL}",
        'Send {"choose": "ANTIDOTE"} to pick one; an item in another pocket can be chosen too.']
    # with no descriptions (a menu read before WP2.19), the one line as before
    plain = dataclasses.replace(menu, choices=tuple(dataclasses.replace(c, about="") for c in menu.choices))
    assert choice_text(plain).split("\n")[3] == "Other pockets: KEY ITEMS: TEACHY TV. POKé BALLS: POKé BALL x5."


def test_the_line_under_a_list_names_the_entry_and_what_the_box_shows():
    assert _described("ESCAPE ROPE", ESCAPE_ROPE) == f"ESCAPE ROPE: {ESCAPE_ROPE}"
    assert _described("CANCEL", "Quit shopping.") == "CANCEL: Quit shopping."
    assert _described("CANCEL", "") is None and _described(None, "x") is None


# --- On the real game -----------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


def _act(adapter, *items):
    actions = [Press(i) if isinstance(i, Button) else Choose(i) if isinstance(i, str) else i for i in items]
    return adapter.act(actions, auto_advance_text=True, walk_around=WalkAround(2.0, 4))


_SHOTS = [0]


def screen(adapter, name: str):
    """The mode reader's reading now (buttons), saving the frame when ``WP219_FRAMES`` is set."""
    frames = os.environ.get("WP219_FRAMES")
    if frames:
        _SHOTS[0] += 1
        Path(frames).mkdir(parents=True, exist_ok=True)
        adapter.bridge.frame().save(Path(frames) / f"{_SHOTS[0]:03d}_{name}.png")
    return read_mode(adapter.bridge, adapter.profile)


ITEMS = ["ANTIDOTE x1", "ESCAPE ROPE x1", "STAR PIECE x1", "CANCEL"]
ITEMS_ABOUT = [f"ANTIDOTE: {ANTIDOTE}", f"ESCAPE ROPE: {ESCAPE_ROPE}", f"STAR PIECE: {STAR_PIECE}",
               "CANCEL: CLOSE BAG"]


@pytest.mark.rom
def test_rom_the_field_bag_shows_the_description_under_the_cursor_t2839(adapter):
    adapter.resume(FIX / "field_turn2839.state")
    adapter.observe()
    _act(adapter, Button.START)
    assert _act(adapter, "BAG").feedback == "Chose BAG: the bag opened."
    assert adapter.observe().dialog_text == LATE_BAG_CHOICES
    m = screen(adapter, "field_bag_1")
    assert (m.detail, m.text) == ("bag", bag_text(ITEMS, 1, ITEMS_ABOUT[1]))     # the cursor was left on it
    for i in (2, 3):
        _act(adapter, Button.DOWN)
        assert screen(adapter, f"field_bag_{i}").text == bag_text(ITEMS, i, ITEMS_ABOUT[i])
    _act(adapter, Button.UP, Button.UP, Button.UP)
    assert screen(adapter, "field_bag_0").text == bag_text(ITEMS, 0, ITEMS_ABOUT[0])
    _act(adapter, Button.RIGHT)
    assert screen(adapter, "field_bag_key").text == bag_text(["TEACHY TV", "TM CASE", "CANCEL"], 0,
                                                             f"TEACHY TV: {TEACHY_TV}", "Bag pocket: < KEY ITEMS >")
    _act(adapter, Button.DOWN)
    assert screen(adapter, "field_bag_key_1").text == bag_text(["TEACHY TV", "TM CASE", "CANCEL"], 1,
                                                               f"TM CASE: {TM_CASE}", "Bag pocket: < KEY ITEMS >")
    _act(adapter, Button.RIGHT)
    assert screen(adapter, "field_bag_balls").text == bag_text(["POKé BALL x5", "CANCEL"], 0,
                                                               f"POKé BALL: {POKE_BALL}", "Bag pocket: < POKé BALLS")


@pytest.mark.rom
def test_rom_the_battle_bag_is_the_same_t2845(adapter):
    adapter.resume(FIX / "battle_turn2845.state")
    adapter.observe()
    assert _act(adapter, "BAG").feedback == "Chose BAG: the bag opened."
    assert adapter.observe().dialog_text == LATE_BAG_CHOICES
    m = screen(adapter, "battle_bag_1")
    assert (m.mode, m.detail, m.text) == ("battle", "battle_bag", bag_text(ITEMS, 1, ITEMS_ABOUT[1]))
    _act(adapter, Button.DOWN, Button.DOWN)
    assert screen(adapter, "battle_bag_3").text == bag_text(ITEMS, 3, ITEMS_ABOUT[3])


BUY = ["POKé BALL ¥200", "POTION ¥300", "ANTIDOTE ¥100", "PARLYZ HEAL ¥200", "CANCEL"]
BUY_ABOUT = [f"POKé BALL: {POKE_BALL}", f"POTION: {POTION}", f"ANTIDOTE: {ANTIDOTE}",
             f"PARLYZ HEAL: {PARLYZ_HEAL}", "CANCEL: Quit shopping."]


def _list(entries, cursor, about, head=None):
    lines = [head] if head else []
    lines += [("> " if i == cursor else "  ") + e for i, e in enumerate(entries)]
    return "\n".join(lines + [about])


@pytest.mark.rom
def test_rom_the_marts_buy_and_sell_lists(adapter):
    from harness.gen3.scenarios import find_scenario
    state = ROOT / "tests" / "fixtures" / "results" / "mart_quantity.state"
    adapter.start(dataclasses.replace(find_scenario("S5"), state_path=state), 0)
    assert _act(adapter, Button.B).feedback == "Pressed B: went back to the shop's item list, cursor on POTION ¥300."
    assert screen(adapter, "buy_1").text == _list(BUY, 1, BUY_ABOUT[1])
    assert adapter.observe().dialog_text == "\n".join(
        [f"{e}: {a.split(': ', 1)[1]}" for e, a in zip(BUY, BUY_ABOUT)] + ['Send {"choose": "POKé BALL"} to pick one.'])
    for i in (2, 3, 4):
        _act(adapter, Button.DOWN)
        assert screen(adapter, f"buy_{i}").text == _list(BUY, i, BUY_ABOUT[i])
    _act(adapter, Button.B)
    assert _act(adapter, "SELL").feedback == "Chose SELL: the bag opened."
    m = screen(adapter, "sell_0")
    assert (m.detail, m.text) == ("bag", bag_text(["POTION x3", "ANTIDOTE x1", "CANCEL"], 0, f"POTION: {POTION}"))
    _act(adapter, Button.DOWN)
    assert screen(adapter, "sell_1").text == bag_text(["POTION x3", "ANTIDOTE x1", "CANCEL"], 1, f"ANTIDOTE: {ANTIDOTE}")


@pytest.mark.rom
def test_rom_the_pcs_withdraw_list_and_a_tm_in_it(adapter):
    from harness.gen3.reader import SB1_PC_ITEMS, Reader
    from harness.gen3.scenarios import find_scenario
    adapter.start(dataclasses.replace(find_scenario("S1"), state_path=ROOT / "states" / "firered" / "s1_bedroom.state"), 0)
    # TM09 in the PC's second slot (pcItems are not encrypted): the box shows its move's name
    sb1 = Reader(adapter.bridge, adapter.profile).sb1()
    adapter.bridge.write_range(sb1 + SB1_PC_ITEMS + 4, struct.pack("<HH", 297, 1))
    _act(adapter, WalkTo(1, 1))
    _act(adapter, Button.A)
    _act(adapter, "ITEM STORAGE")
    _act(adapter, "WITHDRAW ITEM")
    entries = ["POTION x1", "TM09 x1", "CANCEL"]
    assert screen(adapter, "withdraw_0").text == _list(entries, 0, f"POTION: {POTION}", "WITHDRAW ITEM")
    assert adapter.observe().dialog_text == ("WITHDRAW ITEM\n"
                                             f"POTION x1: {POTION}\n"
                                             "TM09 x1: BULLET SEED\n"
                                             "CANCEL: Return to the PC.\n"
                                             'Send {"choose": "POTION"} to pick one.')
    _act(adapter, Button.DOWN)
    assert screen(adapter, "withdraw_tm").text == _list(entries, 1, "TM09: BULLET SEED", "WITHDRAW ITEM")
    _act(adapter, Button.DOWN)
    assert screen(adapter, "withdraw_cancel").text == _list(entries, 2, "CANCEL: Return to the PC.", "WITHDRAW ITEM")
    _act(adapter, Button.B)
    _act(adapter, "DEPOSIT ITEM")
    m = screen(adapter, "deposit")
    assert m.text == ("DEPOSIT ITEM: choose an item from your bag (ITEMS pocket) to store in the PC\n"
                      "> CANCEL\nCANCEL: CLOSE BAG")


@pytest.mark.rom
def test_rom_the_paralysis_of_t2845_went_by_in_the_text_seen(adapter):
    adapter.resume(FIX / "battle_turn2845.state")
    adapter.observe()
    r = _act(adapter, "FIGHT", "Water Gun")
    # as logged: the result line names the foe's HP only
    assert r.feedback == "Chose FIGHT: the move list opened, then chose WATER GUN and the turn played out. " \
                         "Foe Paras HP 100%→31%."
    assert r.seen_text == ("WARTORTLE used\nWATER GUN!", "It's not very effective…", "Wild PARAS used\nSTUN SPORE!",
                           "WARTORTLE is paralyzed!\nIt may be unable to move!")
    o = adapter.observe()
    assert "1. Wartortle Lv 30, HP 84/86, paralysis" in o.facts_text
