"""WP2.20: the TM Case, teaching a TM and the item scene.

Until Dec 3, 2026 the TM Case read as ``unknown``, so in the 12B's 3,083-turn game TM39 Rock Tomb,
TM09 Bullet Seed and TM46 Thief were never looked at. (None of the three can be taught to its
Wartortle or Magikarp: the party menu now says NOT ABLE! for both, from ``sTMHMLearnsets``.)

Read now, by buttons and by ``choose``:

- the TM Case (``tm_case``): its title, the entries as the list shows them ("TM39 ROCK TOMB x1"; an HM
  has no quantity, the last entry is CLOSE), and for the entry under the cursor what the boxes under
  the list show: TYPE, POWER, ACCURACY and PP (PrintMoveInfo, from ``gBattleMoves``) and the item's
  description; CLOSE shows "The TM CASE will be put away.". Under ``menu_choice`` every entry carries it
  (``Choice.about``).
- A on a TM: "TM39 ROCK TOMB is selected." and USE / GIVE / EXIT (``tm_case_submenu``, B is EXIT).
  GIVE on an HM: "The HM01 can't be held." (waits for A only).
- USE: the party menu in TM mode, "Teach which POKéMON?", each Pokémon with ABLE!, NOT ABLE! or LEARNED
  in place of its HP, as the boxes show it.
- The party menu's questions ("Should a move be deleted and replaced with X?", "Stop trying to teach
  X?"), "Which move should be forgotten?" (printed from ROM), the summary's move to forget (as for a
  level-up), and the refusals ("X and Y are not compatible.", "X already knows Y.").
- The item scene (``item_scene``, CB2_PSA): "1, 2, and ‥ ‥ ‥ Poof!", "X forgot Y.", "And‥",
  "Machine set!", "X learned Y!" (also "POTION was used on X." for an item used from the bag: it read
  as ``unknown`` before). B on "Machine set!" only cuts the scene short; the party menu then says
  "X learned Y!" and the move is learned all the same.
- Selling TMs at a Mart (the TM Case opened from SELL): "HM01? Oh, no. I can't buy that.", the
  quantity box, "I can pay ¥2000. Would that be okay?" and the sale.
- In battle the TM CASE's box in the bag has only CANCEL (FireRed does not open it there).

The result line of an act names what changed in the party's moves ("Wartortle learned Water Pulse,
forgetting Water Gun.", ``actions._moves_learned``; also after a level-up).

Every text below was compared with the frame on screen (set ``WP220_FRAMES=DIR`` to save the frames the
ROM tests check). Saves: ``tests/fixtures/wp219/field_turn2839.state`` (the 12B in Mt. Moon, Wartortle
with four moves and Magikarp, TM09 and TM39), ``tests/fixtures/wp220/late_turn3537.state`` (the same
game at T3537 with TM46 Thief too), the S5 state and the Mart state of ``tests/fixtures/results``; the
TMs a test teaches are given with the operator's ``give`` command.
"""
from __future__ import annotations

import dataclasses
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import Button, Choose, Press, WalkAround
from harness.gen3.actions import (BACK_OUT_QUESTIONS, MENU_DETAILS, QUESTION_DETAILS, TEXT_DETAILS,
                                  _moves_learned, _no_quantity)
from harness.gen3.mode import Choice, Menu, choice_text, read_mode
from harness.gen3.party import MoveSlot

ROOT = Path(__file__).resolve().parent.parent
FIELD = ROOT / "tests" / "fixtures" / "wp219" / "field_turn2839.state"
BATTLE = ROOT / "tests" / "fixtures" / "wp219" / "battle_turn2845.state"
LATE = ROOT / "tests" / "fixtures" / "wp220" / "late_turn3537.state"

WATER_PULSE = ("TYPE WATER, POWER 60, ACCURACY 100, PP 20. "
               "An attack with a pulsing blast of water. It may also confuse the foe.")
BULLET_SEED = ("TYPE GRASS, POWER 10, ACCURACY 100, PP 30. "
               "The user shoots seeds at the foe. Two to five seeds are shot at once.")
ROCK_TOMB = ("TYPE ROCK, POWER 50, ACCURACY 80, PP 10. "
             "Boulders are hurled at the foe. It also lowers the foe's SPEED if it hits.")
THIEF = ("TYPE DARK, POWER 40, ACCURACY 100, PP 10. "
         "An attack that may take the foe's held item if the user isn't holding one.")
CUT = ("TYPE NORMAL, POWER 50, ACCURACY 95, PP 30. "
       "A basic attack. It can be used to cut down thin trees and grass.")
DIG = ("TYPE GROUND, POWER 60, ACCURACY 100, PP 10. "
       "An attack that hits on the 2nd turn. Can also be used to exit dungeons.")
CLOSE = "The TM CASE will be put away."
PARTY_KEYS = ("UP and DOWN go through the list in order and wrap around: "
              "the one on the left, the right column from the top, then CANCEL.")


def _no_about(text: str) -> str:
    """A menu_choice text without the type, power, accuracy and effect WP7.91 adds to each move (``Choice.about``)."""
    import re
    return re.sub(r": TYPE [A-Z?]+, POWER [^\n]*", "", text)


def tm_case_text(entries: list[str], cursor: int, about: str) -> str:
    return "\n".join(["TM CASE"] + [("> " if i == cursor else "  ") + e for i, e in enumerate(entries)] + [about])


# --- without the ROM ---------------------------------------------------------------------------

def test_the_new_screens_are_sorted_into_kinds():
    assert "tm_case" in MENU_DETAILS
    assert "tm_case_submenu" in QUESTION_DETAILS and "tm_case_submenu" in BACK_OUT_QUESTIONS   # B is EXIT
    assert "item_scene" in TEXT_DETAILS


def test_a_tm_case_entry_is_listed_with_what_the_screen_shows_for_it():
    menu = Menu((Choice("TM39 ROCK TOMB", "x1", about=ROCK_TOMB), Choice("CLOSE", about=CLOSE)), 0, "TM CASE")
    assert choice_text(menu) == ("TM CASE\n"
                                 f"TM39 ROCK TOMB x1: {ROCK_TOMB}\n"
                                 f"CLOSE: {CLOSE}\n"
                                 'Send {"choose": "TM39 ROCK TOMB"} to pick one.')
    assert _no_quantity("TM39 ROCK TOMB x1") == "TM39 ROCK TOMB"
    assert _no_quantity("HM01 CUT") == "HM01 CUT"


def _mon(*moves: str):
    return SimpleNamespace(moves=tuple(MoveSlot(i + 1 if m != "Water Pulse" else 352, m, 10, 10)
                                       for i, m in enumerate(moves)))


def test_the_moves_learned_are_named_with_the_one_forgotten():
    old = _mon("Rapid Spin", "Water Gun", "Bubble", "Withdraw")
    new = SimpleNamespace(moves=(old.moves[0], MoveSlot(352, "Water Pulse", 20, 20), old.moves[2], old.moves[3]))
    assert _moves_learned(old, new) == "learned Water Pulse, forgetting Water Gun"
    assert _moves_learned(_mon("Scratch", "Growl"), SimpleNamespace(
        moves=_mon("Scratch", "Growl").moves + (MoveSlot(91, "Dig", 10, 10),))) == "learned Dig"
    assert _moves_learned(old, old) is None
    # the same moves in another order (the summary's move reordering) learn nothing
    assert _moves_learned(old, SimpleNamespace(moves=tuple(reversed(old.moves)))) is None


# --- On the real game -----------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


def _act(adapter, *items, auto: bool = True):
    actions = [Press(i) if isinstance(i, Button) else Choose(i) if isinstance(i, str) else i for i in items]
    return adapter.act(actions, auto_advance_text=auto, walk_around=WalkAround(2.0, 4))


_SHOTS = [0]


def screen(adapter, name: str):
    """The mode reader's reading now (buttons), saving the frame when ``WP220_FRAMES`` is set."""
    frames = os.environ.get("WP220_FRAMES")
    if frames:
        _SHOTS[0] += 1
        Path(frames).mkdir(parents=True, exist_ok=True)
        adapter.bridge.frame().save(Path(frames) / f"{_SHOTS[0]:03d}_{name}.png")
    return read_mode(adapter.bridge, adapter.profile)


def _moves(adapter, slot: int) -> list[str]:
    from harness.gen3.party import read_party
    return [m.name for m in read_party(adapter.bridge, adapter.profile)[slot].moves]


def _field_with(adapter, *gifts: str, state: Path = FIELD):
    adapter.resume(state)
    adapter.observe()
    for gift in gifts:
        adapter.operator_command(f"give {gift}")


def _s5_with(adapter, *gifts: str):
    from harness.gen3.scenarios import find_scenario
    adapter.start(dataclasses.replace(find_scenario("S5"), state_path=ROOT / "states" / "firered" /
                                      "s5_viridian_pokedex.state"), 0)
    adapter.observe()
    for gift in gifts:
        adapter.operator_command(f"give {gift}")


def _open_by_buttons(adapter):
    _act(adapter, Button.START)
    _act(adapter, "BAG")
    _act(adapter, Button.RIGHT)
    if "> TM CASE" not in (screen(adapter, "key_items").text or ""):
        _act(adapter, Button.DOWN)
    assert _act(adapter, Button.A).feedback == "Pressed A: an item submenu opened."
    assert screen(adapter, "bag_submenu").text == "TM CASE is selected.\n> OPEN\n  REGISTER\n  CANCEL"
    return _act(adapter, Button.A)


FIELD_TMS = ["TM03 WATER PULSE x1", "TM09 BULLET SEED x1", "TM39 ROCK TOMB x1", "CLOSE"]
FIELD_ABOUT = [f"TM03 WATER PULSE: {WATER_PULSE}", f"TM09 BULLET SEED: {BULLET_SEED}",
               f"TM39 ROCK TOMB: {ROCK_TOMB}", f"CLOSE: {CLOSE}"]


@pytest.mark.rom
def test_rom_the_tm_case_by_buttons_and_its_way_out(adapter):
    _field_with(adapter, "TM03")
    r = _open_by_buttons(adapter)
    assert r.feedback == "Pressed A: chose OPEN: the TM Case opened, cursor on TM03 WATER PULSE x1."
    m = screen(adapter, "tm_case_0")
    assert (m.mode, m.detail, m.idle) == ("other", "tm_case", True)
    assert m.text == tm_case_text(FIELD_TMS, 0, FIELD_ABOUT[0])
    for i in (1, 2, 3):
        r = _act(adapter, Button.DOWN)
        assert r.feedback == f"Pressed DOWN: cursor is now on {FIELD_TMS[i]}."
        assert screen(adapter, f"tm_case_{i}").text == tm_case_text(FIELD_TMS, i, FIELD_ABOUT[i])
    _act(adapter, Button.UP, Button.UP)
    assert _act(adapter, Button.A).feedback == \
        "Pressed A: chose TM09 BULLET SEED: its box opened (USE, GIVE, EXIT), cursor on USE."
    m = screen(adapter, "submenu")
    assert (m.detail, m.text) == ("tm_case_submenu", "TM09 BULLET SEED is selected.\n> USE\n  GIVE\n  EXIT")
    assert _act(adapter, Button.B).feedback == \
        "Pressed B: went back to the TM Case's list, cursor on TM09 BULLET SEED x1."
    _act(adapter, Button.A)
    _act(adapter, Button.DOWN, Button.DOWN)
    assert _act(adapter, Button.A).feedback == \
        "Pressed A: went back to the TM Case's list, cursor on TM09 BULLET SEED x1."     # EXIT
    assert _act(adapter, Button.B).feedback == "Pressed B: the TM Case closed, back to the bag, cursor on TM CASE."
    assert screen(adapter, "bag_again").detail == "bag"


@pytest.mark.rom
def test_rom_the_tm_case_as_choices(adapter):
    _field_with(adapter, "TM03")
    _act(adapter, Button.START)
    r = _act(adapter, "BAG", "TM CASE", "OPEN")
    assert r.feedback == ("Chose BAG: the bag opened, then chose TM CASE from the KEY ITEMS pocket: an item submenu "
                          "opened, then chose OPEN: the TM Case opened.")
    assert adapter.observe().dialog_text == "\n".join(
        ["TM CASE"] + [f"{e}: {a.split(': ', 1)[1]}" for e, a in zip(FIELD_TMS, FIELD_ABOUT)]
        + ['Send {"choose": "TM03 WATER PULSE"} to pick one.'])
    r = _act(adapter, "TM39", "USE")
    assert r.feedback == ("Chose TM39 ROCK TOMB: its box opened (USE, GIVE, EXIT), then chose USE: "
                          "the Pokémon list opened to teach TM39 ROCK TOMB.")
    assert adapter.observe().dialog_text == ("Teach which POKéMON?\nTeaching TM39 ROCK TOMB.\n"
                                             "WARTORTLE Lv30 NOT ABLE!\nMAGIKARP Lv5 NOT ABLE!\nCANCEL\n"
                                             'Send {"choose": "WARTORTLE"} to pick one.')


@pytest.mark.rom
def test_rom_teaching_a_tm_by_buttons_with_a_move_forgotten(adapter):
    _field_with(adapter, "TM03")
    _open_by_buttons(adapter)
    _act(adapter, Button.A)
    r = _act(adapter, Button.A)                       # USE
    assert r.feedback == "Pressed A: chose USE: the Pokémon list opened to teach TM03 WATER PULSE, cursor on WARTORTLE."
    m = screen(adapter, "party_tm")
    assert (m.detail, m.text) == ("party_menu", "Teach which POKéMON?\nTeaching TM03 WATER PULSE.\n"
                                                "> WARTORTLE Lv30 ABLE!    MAGIKARP Lv5 NOT ABLE!\n"
                                                "                          CANCEL\n" + PARTY_KEYS)
    r = _act(adapter, Button.A)
    assert r.feedback == ("Pressed A: chose WARTORTLE to learn TM03 WATER PULSE: a message appeared. "
                          "The text was advanced for you (2 boxes), and now a question is waiting.")
    assert r.seen_text == ("WARTORTLE wants to learn the\nmove WATER PULSE.", "However, WARTORTLE already\nknows four moves.")
    m = screen(adapter, "replace_question")
    assert (m.detail, m.idle, m.text) == ("yes_no", True, "Should a move be deleted and\nreplaced with WATER PULSE?\n"
                                                         "> YES\n  NO")
    r = _act(adapter, Button.A)
    assert r.feedback == "Pressed A: answered YES. The text was advanced for you (1 box), and now a menu is open."
    assert r.seen_text == ("Which move should be forgotten?",)
    m = screen(adapter, "forget")
    assert (m.detail, m.text) == ("forget_move", "WARTORTLE Lv30: choose a move to forget\n> RAPID SPIN\n"
                                                 "  WATER GUN\n  BUBBLE\n  WITHDRAW\n  WATER PULSE (new)")
    _act(adapter, Button.DOWN)
    r = _act(adapter, Button.A)
    assert r.feedback == ("Pressed A: chose WATER GUN as the move to forget, and the TM scene started. "
                          "The text was advanced for you (5 boxes), and now the TM Case is open. "
                          "Bag lost TM03 Water Pulse x1. Wartortle learned Water Pulse, forgetting Water Gun.")
    assert r.seen_text == ("1, 2, and … … … Poof!", "WARTORTLE forgot\nWATER GUN.", "And…", "Machine set!",
                           "WARTORTLE learned\nWATER PULSE!")
    m = screen(adapter, "after_teach")
    assert m.text == tm_case_text(FIELD_TMS[1:], 0, FIELD_ABOUT[1])
    assert _moves(adapter, 0) == ["Rapid Spin", "Water Pulse", "Bubble", "Withdraw"]


@pytest.mark.rom
def test_rom_the_item_scene_box_by_box_and_b_on_machine_set(adapter):
    _field_with(adapter, "TM03")
    _act(adapter, Button.START)
    _act(adapter, "BAG", "TM CASE", "OPEN", "TM03", "USE", "WARTORTLE")
    _act(adapter, "YES")
    texts = []
    r = _act(adapter, "RAPID SPIN", auto=False)
    assert r.feedback == "Chose RAPID SPIN as the move to forget, and the TM scene started."
    for i in range(4):
        m = screen(adapter, f"scene_{i}")
        assert (m.detail, m.idle) == ("item_scene", True)
        texts.append(m.text)
        if i < 3:
            assert _act(adapter, Button.A, auto=False).feedback == "Pressed A: advanced the text."
    assert texts == ["1, 2, and … … … Poof!", "WARTORTLE forgot\nRAPID SPIN.", "And…", "Machine set!"]
    # B on "Machine set!" cuts the scene short; the party menu says it and the move is learned
    r = _act(adapter, Button.B, auto=False)
    assert r.feedback == ("Pressed B: advanced the text. Bag lost TM03 Water Pulse x1. "
                          "Wartortle learned Water Pulse, forgetting Rapid Spin.")
    m = screen(adapter, "learned_in_party_menu")
    assert (m.detail, m.idle, m.text) == ("dialog", True, "WARTORTLE learned\nWATER PULSE!")
    assert _act(adapter, Button.A, auto=False).feedback == \
        "Pressed A: the message closed, back to the TM Case's list, cursor on TM09 BULLET SEED x1."


@pytest.mark.rom
def test_rom_refusals_and_cancelling_at_each_step(adapter):
    _field_with(adapter, "TM03")
    _act(adapter, Button.START)
    r = _act(adapter, "BAG", "TM CASE", "OPEN", "TM39", "USE", "MAGIKARP")
    assert r.feedback.endswith("then chose MAGIKARP to learn TM39 ROCK TOMB: a message appeared. "
                               "The text was advanced for you (2 boxes), and now the TM Case is open.")
    assert r.seen_text == ("MAGIKARP and ROCK TOMB\nare not compatible.", "ROCK TOMB can't be\nlearned.")
    # the party menu closed with B and with CANCEL
    _act(adapter, "TM03", "USE")
    assert _act(adapter, Button.B).feedback == \
        "Pressed B: the Pokémon list closed, back to the TM Case, cursor on TM03 WATER PULSE x1."
    _act(adapter, "TM03", "USE")
    assert _act(adapter, "CANCEL").feedback == "Chose CANCEL: went back to the TM Case."
    # NO to "Should a move be deleted?", then "Stop trying to teach?"
    _act(adapter, "TM03", "USE", "WARTORTLE")
    r = _act(adapter, Button.B)
    assert r.feedback == "Pressed B: answered NO, then a yes/no question appeared."
    m = screen(adapter, "stop_trying")
    assert (m.detail, m.text) == ("yes_no", "Stop trying to teach\nWATER PULSE?\n> YES\n  NO")
    r = _act(adapter, Button.B)                       # NO: the first question again
    assert r.seen_text == ("WARTORTLE wants to learn the\nmove WATER PULSE.", "However, WARTORTLE already\nknows four moves.")
    assert screen(adapter, "replace_again").detail == "yes_no"
    _act(adapter, "YES")
    r = _act(adapter, Button.B)                       # B out of the move to forget
    assert r.feedback == "Pressed B: a yes/no question appeared."
    r = _act(adapter, "YES")
    assert r.feedback == "Answered YES. The text was advanced for you (1 box), and now the TM Case is open."
    assert r.seen_text == ("WARTORTLE did not learn the\nmove WATER PULSE.",)
    assert _moves(adapter, 0) == ["Rapid Spin", "Water Gun", "Bubble", "Withdraw"]


@pytest.mark.rom
def test_rom_an_hm_a_free_slot_and_a_move_already_known(adapter):
    _s5_with(adapter, "TM CASE", "TM28 2", "HM01")
    _act(adapter, Button.START)
    _act(adapter, "BAG", "TM CASE", "OPEN")
    m = screen(adapter, "s5_case")
    assert m.text == tm_case_text(["HM01 CUT", "TM28 DIG x2", "CLOSE"], 0, f"HM01 CUT: {CUT}")
    # an HM cannot be held
    r = _act(adapter, "HM01", "GIVE", auto=False)
    assert r.feedback == "Chose HM01 CUT: its box opened (USE, GIVE, EXIT), then chose GIVE: a message appeared."
    m = screen(adapter, "hm_cant_be_held")
    assert (m.detail, m.idle, m.text) == ("dialog", True, "The HM01 can't be held.")
    assert _act(adapter, Button.B, auto=False).feedback == "Nothing changed after B."      # A only
    assert _act(adapter, Button.A, auto=False).feedback == \
        "Pressed A: the message closed, back to the TM Case's list, cursor on HM01 CUT."
    # a free move slot: "Machine set!" and the move learned; an HM stays in the case
    r = _act(adapter, "HM01", "USE", "CHARMANDER")
    assert r.feedback.endswith("then chose CHARMANDER to learn HM01 CUT: the TM scene started. The text was advanced "
                               "for you (2 boxes), and now the TM Case is open. Charmander learned Cut.")
    assert r.seen_text == ("Machine set!", "CHARMANDER learned\nCUT!")
    # LEARNED
    _act(adapter, "HM01", "USE")
    m = screen(adapter, "learned")
    assert m.text == "Teach which POKéMON?\nTeaching HM01 CUT.\n> CHARMANDER Lv8 LEARNED\n                            CANCEL"
    r = _act(adapter, Button.A)
    assert r.seen_text == ("CHARMANDER already knows\nCUT.",)
    # Charmander knows four moves now: the question, then the move to forget by choose
    r = _act(adapter, "TM28", "USE", "CHARMANDER")
    assert r.feedback.endswith("and now a question is waiting.")
    assert r.seen_text == ("CHARMANDER wants to learn the\nmove DIG.", "However, CHARMANDER already\nknows four moves.")
    _act(adapter, "YES")
    assert _no_about(adapter.observe().dialog_text) == ("CHARMANDER Lv8: choose a move to forget\nSCRATCH PP 35/35\nGROWL PP 40/40\n"
                                             "EMBER PP 25/25\nCUT PP 30/30\nDIG (new) PP 10/10\n"
                                             'Send {"choose": "SCRATCH"} to pick one.')     # PP since WP7.75
    r = _act(adapter, "GROWL")
    assert r.feedback == ("Chose GROWL as the move to forget, and the TM scene started. The text was advanced for you "
                          "(5 boxes), and now the TM Case is open. Bag lost TM28 Dig x1. "
                          "Charmander learned Dig, forgetting Growl.")


@pytest.mark.rom
def test_rom_the_12b_late_save_cannot_teach_its_tms(adapter):
    adapter.resume(LATE)
    adapter.observe()
    _act(adapter, Button.START)
    _act(adapter, "BAG", "TM CASE", "OPEN")
    m = screen(adapter, "late_case")
    assert m.text == tm_case_text(["TM09 BULLET SEED x1", "TM39 ROCK TOMB x1", "TM46 THIEF x1", "CLOSE"], 0,
                                  f"TM09 BULLET SEED: {BULLET_SEED}")
    _act(adapter, "TM46", "USE")
    m = screen(adapter, "late_party")
    assert m.text == ("Teach which POKéMON?\nTeaching TM46 THIEF.\n"
                      "  WARTORTLE Lv32 NOT ABLE!  > MAGIKARP Lv5 NOT ABLE!\n"
                      "                              CANCEL\n" + PARTY_KEYS)


@pytest.mark.rom
def test_rom_selling_tms_at_the_mart(adapter):
    from harness.gen3.scenarios import find_scenario
    state = ROOT / "tests" / "fixtures" / "results" / "mart_quantity.state"
    adapter.start(dataclasses.replace(find_scenario("S5"), state_path=state), 0)
    for _ in range(3):                                # the quantity box, the list, the BUY / SELL box
        _act(adapter, Button.B)
    for gift in ("TM CASE", "TM28 3", "HM01"):
        adapter.operator_command(f"give {gift}")
    _act(adapter, Button.A)
    _act(adapter, "SELL")
    _act(adapter, Button.RIGHT)
    assert _act(adapter, Button.A).feedback == "Pressed A: the TM Case opened, cursor on HM01 CUT."
    r = _act(adapter, Button.A)
    assert r.seen_text == ("HM01? Oh, no.\nI can't buy that.",)
    _act(adapter, Button.DOWN)
    assert _act(adapter, Button.A).feedback == "Pressed A: a quantity box appeared."
    m = screen(adapter, "sell_quantity")
    assert (m.detail, m.text) == ("quantity", "TM28?\nHow many would you like to sell?\nQuantity: x01, ¥1000\n"
                                              "UP and DOWN change the amount by 1, RIGHT and LEFT by 10 (from 1 to 3). "
                                              "A chooses it, B cancels.")
    assert _act(adapter, Button.UP).feedback == "Pressed UP: the amount is now 2 (¥2000)."
    _act(adapter, Button.A)
    m = screen(adapter, "sell_yes_no")
    assert (m.detail, m.text) == ("yes_no", "I can pay ¥2000.\nWould that be okay?\n> YES\n  NO")
    r = _act(adapter, Button.A)
    assert r.feedback == ("Pressed A: answered YES. The text was advanced for you (1 box), and now the TM Case is open. "
                          "Money 2380→4380. Bag lost TM28 Dig x2.")
    assert r.seen_text == ("Turned over the TM28(S)\nworth ¥2000.",)


@pytest.mark.rom
def test_rom_in_battle_the_tm_case_has_only_cancel(adapter):
    adapter.resume(BATTLE)
    adapter.observe()
    _act(adapter, "BAG")
    _act(adapter, Button.RIGHT, Button.DOWN)
    _act(adapter, Button.A)
    m = screen(adapter, "battle_tm_case")
    assert (m.mode, m.detail, m.text) == ("battle", "bag_submenu", "TM CASE is selected.\n> CANCEL")


@pytest.mark.rom
def test_rom_an_item_used_from_the_bag_shows_its_scene(adapter):
    _field_with(adapter, "POTION")
    _act(adapter, Button.START)
    r = _act(adapter, "BAG", "POTION", "USE", "WARTORTLE", auto=False)
    assert r.feedback.endswith("then chose WARTORTLE: a message appeared.")
    m = screen(adapter, "potion_scene")
    assert (m.detail, m.idle, m.text) == ("item_scene", True, "POTION was used on\nWARTORTLE.")
    r = _act(adapter, Button.A, auto=False)
    assert r.feedback == "Pressed A: advanced the text. Bag lost Potion x1. Wartortle HP 84→86/86."


@pytest.mark.rom
def test_rom_a_registered_tm_case_opens_with_select(adapter):
    _s5_with(adapter, "TM CASE", "TM28")
    _act(adapter, Button.START)
    _act(adapter, "BAG", "TM CASE", "REGISTER")
    _act(adapter, Button.B)
    _act(adapter, Button.B)
    assert screen(adapter, "field").mode == "overworld"
    assert _act(adapter, Button.SELECT).feedback == "Pressed SELECT: the TM Case opened, cursor on TM28 DIG x1."
    m = screen(adapter, "select_case")
    assert m.text == tm_case_text(["TM28 DIG x1", "CLOSE"], 0, f"TM28 DIG: {DIG}")
    assert _act(adapter, Button.B).feedback == "Pressed B: the menu closed and you can move."
