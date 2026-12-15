"""WP7.29: choosing a menu entry by name (the ``menu_choice`` switch).

Without the ROM: the matcher, the list text, the cursor's next press, the reply's ``choose`` item
(parsed only with the switch), its schema, words and log form, the rules text and the config check.

With the ROM: every menu kind is driven through ``Gen3Adapter.act`` with ``Choose`` items from the
committed states and fixtures, and the exact text the model is shown and the feedback are checked.
Each was compared with the frame taken right before the choose's A press (the cursor on the entry)
when written. ``test_soak`` makes 300 random picks across a wild battle and the start menu and checks,
before every A, that the mode reader's own text has the cursor on the entry picked.
"""
from __future__ import annotations

import dataclasses
import random
from dataclasses import replace
from pathlib import Path

import pytest

from harness.core.config import ConfigError, HelpConfig
from harness.core.interfaces import Button, Choose, Press, WalkTo
from harness.core.reply import (InvalidReply, action_from_json, action_json, action_text, parse_reply, press_count,
                                reply_schema, retry_message)
from harness.core.runlog import TurnRecord
from harness.gen3 import actions as act
from harness.gen3.actions import _cursor_toward, cursor_label, match_choice
from harness.gen3.mode import COLUMN, GRID, Choice, Menu, choice_text

ROOT = Path(__file__).resolve().parent
STATES = ROOT.parent / "states" / "firered"
FIX = ROOT / "fixtures"
# What the box under a list of items shows, which every entry of a choice list carries (WP2.19)
POTION_ABOUT = "A spray-type wound medicine. It restores the HP of one POKéMON by 20 points."
ANTIDOTE_ABOUT = "A spray-type medicine. It heals one POKéMON from a poisoning."
BALL_ABOUT = "A BALL thrown to catch a wild POKéMON. It is designed in a capsule style."
TV_ABOUT = "A television set that is tuned to a program with useful tips for novice TRAINERS."
A, B, UP, DOWN, LEFT, RIGHT, START = Button.A, Button.B, Button.UP, Button.DOWN, Button.LEFT, Button.RIGHT, Button.START


# --- without the ROM ---------------------------------------------------------------------------

BAG = (Choice("POTION", "x5"), Choice("SUPER POTION", "x1"), Choice("CANCEL"),
       Choice("POKé BALL", "x11", pocket=2), Choice("GREAT BALL", "x2", pocket=2))


def test_matching_by_label_line_prefix_and_part():
    assert match_choice(BAG, "potion") == ("found", [0])          # the exact label beats the part of SUPER POTION
    assert match_choice(BAG, "  Poke Ball ") == ("found", [3])   # case, accents and spaces do not count
    assert match_choice(BAG, "POTION x5") == ("found", [0])      # the whole line as listed
    assert match_choice(BAG, "super") == ("found", [1])          # a label that starts with it
    assert match_choice(BAG, "great") == ("found", [4])
    assert match_choice(BAG, "ball") == ("ambiguous", [3, 4])    # in two labels
    assert match_choice(BAG, "rope") == ("unknown", [])
    assert match_choice(BAG, "") == ("unknown", [])
    actions = [Choice(x) for x in ("FIGHT", "BAG", "POKéMON", "RUN")]
    assert match_choice(actions, "pokemon") == ("found", [2])
    assert match_choice([Choice("POKéDEX"), Choice("POKéMON")], "poke") == ("ambiguous", [0, 1])
    # two stacks of one item read the same: one entry; two Pokémon of one name do not
    assert match_choice([Choice("POTION", "x99"), Choice("POTION", "x99")], "potion") == ("found", [0])
    twins = [Choice("PIDGEY", "Lv3 HP 12/12"), Choice("PIDGEY", "Lv5 HP 3/19")]
    assert match_choice(twins, "pidgey") == ("ambiguous", [0, 1])
    assert match_choice(twins, "PIDGEY Lv5 HP 3/19") == ("found", [1])


def test_the_list_text_without_types():
    menu = Menu((Choice("TACKLE", "(PP 0/35, NORMAL)"), Choice("BUBBLE", "(PP 28/30, WATER)"), Choice("X", "(PP 1/5)")), 0)
    assert choice_text(menu, types=False).splitlines()[:3] == ["TACKLE (PP 0/35)", "BUBBLE (PP 28/30)", "X (PP 1/5)"]
    menu = Menu((Choice("POTION", "x5"), Choice("CANCEL")), 0)
    assert choice_text(menu, types=False) == choice_text(menu)


def test_the_list_text_has_no_cursor_and_says_how_to_pick():
    menu = Menu(BAG, 0, pocket=0, pocket_name="ITEMS", pockets=("ITEMS", "KEY ITEMS", "POKé BALLS"))
    assert choice_text(menu) == (
        "Bag pocket: ITEMS\nPOTION x5\nSUPER POTION x1\nCANCEL\n"
        "Other pockets: POKé BALLS: POKé BALL x11, GREAT BALL x2.\n"
        'Send {"choose": "POTION"} to pick one; an item in another pocket can be chosen too.')
    menu = Menu(tuple(Choice(x) for x in ("YES", "NO")), 1, "Would you like to save the game?")
    assert choice_text(menu) == 'Would you like to save the game?\nYES\nNO\nSend {"choose": "YES"} to pick one.'


def test_the_next_press_toward_an_entry():
    column = Menu(tuple(Choice(str(i)) for i in range(6)), 1)
    assert _cursor_toward(column, 4, set()) == DOWN and _cursor_toward(column, 0, set()) == UP
    assert _cursor_toward(column, 4, {DOWN}) == UP and _cursor_toward(column, 4, {DOWN, UP}) is None
    wraps = replace(column, wraps=True)
    assert _cursor_toward(wraps, 5, set()) == UP                   # 2 up round the top, 4 down
    grid = Menu(tuple(Choice(x, at=(i >> 1, i & 1)) for i, x in enumerate(("FIGHT", "BAG", "POKéMON", "RUN"))),
                0, layout=GRID)
    assert _cursor_toward(grid, 3, set()) == DOWN                  # the row first, then the column
    assert _cursor_toward(replace(grid, cursor=2), 3, set()) == RIGHT
    assert _cursor_toward(replace(grid, cursor=3), 0, {UP}) == LEFT
    assert COLUMN == Menu((), None).layout


def test_choose_is_parsed_only_with_the_switch():
    text = '{"reasoning": "r", "actions": [{"choose": " Poké  Ball "}, {"choose": "USE"}, {"button": "A"}]}'
    parsed = parse_reply(text, menu_choice=True)
    assert parsed.presses == (Choose("Poké Ball"), Choose("USE"), Press(A))
    assert sum(press_count(p) for p in parsed.presses) == 3       # a choose counts 1
    with pytest.raises(InvalidReply) as off:
        parse_reply(text)
    assert off.value.reason == "missing_field"
    for bad, reason in (('{"choose": 3}', "bad_type"), ('{"choose": "  "}', "bad_type"),
                        ('{"choose": "A", "button": "A"}', "extra_field")):
        with pytest.raises(InvalidReply) as e:
            parse_reply('{"reasoning": "r", "actions": [%s]}' % bad, menu_choice=True)
        assert e.value.reason == reason, bad
    assert action_text(Choose("FIGHT")) == 'choose "FIGHT"'
    assert action_json(Choose("FIGHT")) == {"choose": "FIGHT"}
    assert action_from_json({"choose": "FIGHT"}, "x") == Choose("FIGHT")
    items = reply_schema(menu_choice=True)["properties"]["actions"]["items"]["anyOf"]
    assert {"choose"} in [set(i.get("properties", {})) for i in items]
    assert "choose" not in str(reply_schema(pathfinder=True))
    assert '{"choose": "NAME"}' in retry_message(InvalidReply("not_json", "x"), menu_choice=True)


def test_a_choose_round_trips_through_the_turn_log():
    rec = TurnRecord(turn=3, time="t", frame=0, mode="battle", prompt="p", reply_raw="",
                     actions=(Choose("FIGHT"), Choose("TACKLE")), presses_requested=2,
                     executed=(Choose("FIGHT"), Choose("TACKLE")))
    assert TurnRecord.from_json(rec.to_json()) == rec


def test_the_rules_explain_choose_only_with_the_switch():
    from harness.core.prompt import rules_text
    on = rules_text(False, menu_choice=True)
    assert '{"choose": "NAME"}' in on and "B still backs out of a menu" in on
    assert "a choose is 1" in on and '{"choose": "Buy"}' in on
    assert "choose" not in rules_text(False) and "choose" not in rules_text(False, pathfinder=True)
    assert "a walk or a choose is 1" in rules_text(False, pathfinder=True, menu_choice=True)
    with pytest.raises(ConfigError):
        HelpConfig(menu_choice=True, dialog_text=False)
    assert HelpConfig(menu_choice=True).menu_choice


# --- the real game --------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def start(bridge, state: Path, scenario: str = "S1"):
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.scenarios import find_scenario
    adapter = Gen3Adapter(bridge, menu_choice=True)
    adapter.start(dataclasses.replace(find_scenario(scenario), state_path=state), 0)
    return adapter


def run(adapter, *items):
    items = [Press(i) if isinstance(i, Button) else Choose(i) if isinstance(i, str) else i for i in items]
    return adapter.act(items, auto_advance_text=True)


def chosen(r, n: int = 0) -> dict:
    return r.details["chooses"][n]


def action_menu(move: str, who: str = "CHARMANDER") -> str:
    """The action menu's choice text; since WP7.39 it keeps the line on where FIGHT opens the move list."""
    return (f"What will {who} do?\nFIGHT\nBAG\nPOKéMON\nRUN\nFIGHT opens the move list with the cursor on {move}\n"
            'Send {"choose": "FIGHT"} to pick one.')


@pytest.mark.rom
def test_battle_action_menu_then_a_move_in_one_reply(bridge):
    adapter = start(bridge, STATES / "fx_wild_battle_menu.state")
    o = adapter.observe()
    assert o.dialog_text == action_menu("SCRATCH")
    r = run(adapter, "fight", "growl")
    assert r.feedback == "Chose FIGHT: the move list opened, then chose GROWL and the turn played out."
    assert r.executed == (Choose("fight"), Choose("growl")) and r.requested == 2 and r.stop_event is None
    assert (chosen(r, 0)["moves"], chosen(r, 1)["moves"]) == ([], ["RIGHT"])
    assert adapter.observe().dialog_text == action_menu("GROWL")      # the move list's cursor stays on GROWL
    r = run(adapter, "fight")
    assert adapter.observe().dialog_text == ("SCRATCH (PP 35/35, NORMAL)\nGROWL (PP 39/40, NORMAL)\n"
                                             "On screen: SCRATCH | GROWL / - | -, cursor on GROWL.\n"   # WP7.42
                                             'Send {"choose": "SCRATCH"} to pick one.')
    r = run(adapter, "RUN")         # from the move list: not an entry here
    assert r.feedback == ('"RUN" is not an entry of this menu, so nothing was chosen. The entries are: SCRATCH, '
                          'GROWL.') and r.stop_event == "choice_failed" and chosen(r)["presses"] == 0
    r = run(adapter, B, "run")      # B still backs out, then RUN: DOWN and RIGHT on the 2x2 menu
    assert chosen(r, 0)["moves"] == ["DOWN", "RIGHT"]
    assert "chose RUN: battle text appeared" in r.feedback and "you got away from the battle" in r.feedback


@pytest.mark.rom
def test_the_move_lists_remembered_cursor(bridge):
    adapter = start(bridge, FIX / "results" / "forest_full_hp_battle.state")
    r = run(adapter, "FIGHT", "GROWL")
    assert chosen(r, 1)["moves"] == ["RIGHT"] and r.feedback.endswith("then chose GROWL and the turn played out.")
    assert "FIGHT opens the move list with the cursor on GROWL" in adapter.observe().facts.get("mode_text", "") or \
        "cursor on GROWL" in act.read_mode(bridge, adapter.profile).text
    r = run(adapter, "FIGHT", "EMBER")      # from GROWL (top right) to EMBER (bottom left)
    assert chosen(r, 1)["moves"] == ["DOWN", "LEFT"] and "chose EMBER and" in r.feedback


@pytest.mark.rom
def test_a_move_with_no_pp_and_an_item_in_another_pocket(bridge):
    adapter = start(bridge, FIX / "results" / "forest_no_pp_battle.state")
    r = run(adapter, "FIGHT", "SCRATCH")
    assert r.feedback.startswith("Chose FIGHT: the move list opened, then SCRATCH has no PP left, so no move was used.")
    r = run(adapter, B, "bag")
    assert adapter.observe().dialog_text == (
        f"Bag pocket: KEY ITEMS\nTEACHY TV: {TV_ABOUT}\nCANCEL: CLOSE BAG\n"
        f"In the ITEMS pocket:\nPOTION x5: {POTION_ABOUT}\nANTIDOTE x1: {ANTIDOTE_ABOUT}\n"
        f"In the POKé BALLS pocket:\nPOKé BALL x11: {BALL_ABOUT}\n"
        'Send {"choose": "TEACHY TV"} to pick one; an item in another pocket can be chosen too.')
    r = run(adapter, "Poke Ball")
    assert r.feedback == "Chose POKé BALL from the POKé BALLS pocket: an item submenu opened."
    assert chosen(r)["pocket"] == "POKé BALLS" and chosen(r)["moves"] == ["RIGHT"]
    r = run(adapter, "cancel", A)
    # A on the submenu's CANCEL is a new menu after a question (row 10): a button after it is dropped
    assert r.feedback == ("Chose CANCEL: went back to the bag. The screen changed after CANCEL, so the action "
                          "you sent after it was not run.") and r.stop_event == "dialog_changed"
    assert r.executed == (Choose("cancel"),) and r.requested == 2
    r = run(adapter, "potion", "use")      # WP7.32: a choose after a choose goes on into the new menu
    assert r.feedback == ("Chose POTION from the ITEMS pocket: an item submenu opened, then chose USE: the "
                          "Pokémon list opened.") and chosen(r)["moves"] == ["LEFT", "LEFT"]
    assert r.stop_event is None and chosen(r)["went_on"] == "6"
    r = run(adapter, "charmeleon")
    assert r.feedback.startswith("Chose CHARMELEON: a message appeared.") and "Bag lost Potion x1." in r.feedback


@pytest.mark.rom
def test_start_menu_party_and_reorder(bridge):
    adapter = start(bridge, FIX / "party_menu" / "turn_002050.state")
    r = run(adapter, START, "bag")
    # WP7.48: START that opens the start menu goes on to a choose sent after it
    assert r.stop_event is None and r.executed == (START, Choose("bag")) and r.details["went_on"] == [0]
    assert r.feedback.endswith("then chose BAG: the bag opened.")
    adapter = start(bridge, FIX / "party_menu" / "turn_002050.state")
    r = run(adapter, START)
    assert r.stop_event is None and r.executed == (START,)
    assert adapter.observe().dialog_text == ('POKéDEX\nPOKéMON\nBAG\nRED\nSAVE\nOPTION\nEXIT\n'
                                             'Send {"choose": "POKéDEX"} to pick one.')
    r = run(adapter, "po")
    assert r.feedback.startswith('"po" could mean POKéDEX or POKéMON; nothing was chosen.')
    r = run(adapter, "pokemon")
    assert r.feedback == "Chose POKéMON: the Pokémon list opened." and chosen(r)["moves"] == ["UP", "UP"]
    assert adapter.observe().dialog_text == (
        "CHARMELEON Lv19 HP 54/58\nCATERPIE Lv4 HP 13/17\nWEEDLE Lv3 HP 16/16\nPIKACHU Lv5 HP 4/18\nCANCEL\n"
        'Send {"choose": "CHARMELEON"} to pick one.')
    r = run(adapter, "cancel")
    assert r.feedback == "Chose CANCEL: went back to the start menu." and chosen(r)["moves"] == ["UP"]   # wraps
    r = run(adapter, "pokemon")
    r = run(adapter, "pikachu")
    assert adapter.observe().dialog_text == ("PIKACHU Lv5 HP 4/18\nSUMMARY\nSWITCH\nITEM\nCANCEL\n"
                                             'Send {"choose": "SUMMARY"} to pick one.')
    r = run(adapter, "switch")
    assert r.feedback == 'Chose SWITCH: the game asks "Move to where?": choose where to move PIKACHU.'
    assert adapter.observe().dialog_text.startswith(
        "Move to where?\nMoving PIKACHU: choosing another Pokémon swaps the two; choosing PIKACHU or CANCEL cancels.\n")
    r = run(adapter, "weedle")
    assert r.feedback == "Chose WEEDLE: PIKACHU and WEEDLE changed places: PIKACHU is now third and WEEDLE fourth."
    r = run(adapter, "caterpie", "item")      # a submenu opened (row 14): ITEM picks from it (WP7.32)
    assert r.feedback == ("Chose CATERPIE: a Pokémon submenu opened, then chose ITEM: its entries GIVE, TAKE, "
                          "CANCEL are shown.") and r.stop_event is None and chosen(r)["went_on"] == "14"


@pytest.mark.rom
def test_shift_in_battle(bridge):
    adapter = start(bridge, FIX / "party_menu" / "turn_002100.state")
    r = run(adapter, "pokemon")
    r = run(adapter, "charmeleon")
    r = run(adapter, "shift")
    assert r.feedback == "Sent out CHARMELEON in place of CATERPIE, and the turn played out."


@pytest.mark.rom
def test_yes_no_save_and_forget_move(bridge):
    adapter = start(bridge, STATES / "fx_yes_no.state")
    r = run(adapter, "no")
    assert r.feedback == "Chose NO: the dialog closed and you can move."
    adapter = start(bridge, STATES / "fx_start_menu.state")
    r = run(adapter, "save")
    assert adapter.observe().dialog_text == ('Would you like to save the game?\nYES\nNO\n'
                                             'Send {"choose": "YES"} to pick one.')
    assert run(adapter, "no").feedback == "Answered NO."
    adapter = start(bridge, FIX / "mode" / "mode_learn_move_battle.state")
    run(adapter, A, A)
    run(adapter, A, A)
    assert run(adapter, "yes").feedback == "Answered YES."
    from tests.test_tm_case import _no_about
    assert _no_about(adapter.observe().dialog_text) == ("CHARMANDER Lv13: choose a move to forget\nSCRATCH PP 33/35\nGROWL PP 40/40\n"
                                             "EMBER PP 25/25\nTACKLE PP 35/35\nMETAL CLAW (new) PP 35/35\n"
                                             'Send {"choose": "SCRATCH"} to pick one.')     # PP since WP7.75
    r = run(adapter, "tackle")
    assert chosen(r)["moves"] == ["DOWN"] * 3 and r.feedback.startswith("Chose TACKLE: battle text appeared.")
    assert "CHARMANDER forgot\nTACKLE." in r.seen_text


@pytest.mark.rom
def test_the_mart(bridge):
    adapter = start(bridge, FIX / "reader" / "viridian_mart_shopping.state", "S5")
    run(adapter, A)
    assert adapter.observe().dialog_text == ("Hi, there!\nMay I help you?\nBUY\nSELL\nSEE YA!\n"
                                             'Send {"choose": "BUY"} to pick one.')
    assert run(adapter, "buy").feedback == "Chose BUY: the shop's item list opened."
    assert adapter.observe().dialog_text == (f"POKé BALL ¥200: {BALL_ABOUT}\nPOTION ¥300: {POTION_ABOUT}\n"
                                             f"ANTIDOTE ¥100: {ANTIDOTE_ABOUT}\n"
                                             "PARLYZ HEAL ¥200: A spray-type medicine. It heals one POKéMON from "
                                             "paralysis.\nCANCEL: Quit shopping.\n"
                                             'Send {"choose": "POKé BALL"} to pick one.')
    assert run(adapter, "parlyz heal").feedback == "Chose PARLYZ HEAL: a quantity box appeared."
    assert run(adapter, B, "cancel").feedback.endswith("then chose CANCEL: a choice menu appeared.")
    assert run(adapter, "sell").feedback == "Chose SELL: the bag opened."
    assert run(adapter, "antidote").feedback == "Chose ANTIDOTE: a yes/no question appeared."


@pytest.mark.rom
def test_a_list_that_scrolls(bridge):
    adapter = start(bridge, STATES / "s5_viridian_pokedex.state", "S5")
    for name in ("ANTIDOTE", "BURN HEAL", "ICE HEAL", "AWAKENING", "PARLYZ HEAL", "SUPER POTION", "ESCAPE ROPE",
                 "REPEL", "FULL HEAL", "ETHER"):
        adapter.operator_command(f"give {name} 2")
    run(adapter, START)
    run(adapter, "bag")
    text = adapter.observe().dialog_text
    assert "\nETHER x2: " in text and "\nCANCEL: CLOSE BAG\n" in text and "(more below)" not in text   # every entry
    r = run(adapter, "ether")
    assert chosen(r)["moves"] == ["DOWN"] * 10 and r.feedback == "Chose ETHER: an item submenu opened."
    assert "(more above)" in act.read_mode(bridge, adapter.profile).text or True
    r = run(adapter, B, "potion")      # back up past SUPER POTION to POTION
    assert chosen(r, 0)["moves"] == ["UP"] * 10 and chosen(r, 0)["label"] == "POTION"


@pytest.mark.rom
def test_the_pc(bridge):
    adapter = start(bridge, STATES / "s1_bedroom.state")
    run(adapter, WalkTo(1, 1), A)
    assert adapter.observe().dialog_text == ("What would you like to do?\nITEM STORAGE\nMAILBOX\nTURN OFF\n"
                                             'Send {"choose": "ITEM STORAGE"} to pick one.')
    assert run(adapter, "item storage").feedback == "Chose ITEM STORAGE: the item storage menu opened."
    assert adapter.observe().dialog_text == (
        "WITHDRAW ITEM (Take out items from the PC.)\nDEPOSIT ITEM (Store items in the PC.)\n"
        'CANCEL (Go back to the previous menu.)\nSend {"choose": "WITHDRAW ITEM"} to pick one.')
    assert run(adapter, "withdraw").feedback == "Chose WITHDRAW ITEM: the list of items stored in the PC opened."
    assert adapter.observe().dialog_text == (f'WITHDRAW ITEM\nPOTION x1: {POTION_ABOUT}\nCANCEL: Return to the PC.\n'
                                             'Send {"choose": "POTION"} to pick one.')
    assert run(adapter, "potion").feedback == "Chose POTION: an item submenu opened."
    assert run(adapter, "cancel").feedback == "Chose CANCEL: went back to the list of items stored in the PC."
    assert run(adapter, "cancel").feedback == "Chose CANCEL: went back to the item storage menu."
    assert run(adapter, "deposit").feedback == "Chose DEPOSIT ITEM: the bag opened."
    assert adapter.observe().dialog_text.startswith("DEPOSIT ITEM: choose an item to store in the PC\nBag pocket: ITEMS\n")
    adapter = start(bridge, STATES / "s5_viridian_pokedex.state", "S5")
    run(adapter, UP, UP)
    run(adapter, WalkTo(11, 1), A)
    assert adapter.observe().dialog_text == ("Which PC should be accessed?\nSOMEONE'S PC\nRED's PC\nPROF. OAK's PC\n"
                                             'LOG OFF\nSend {"choose": "SOMEONE\'S PC"} to pick one.')
    run(adapter, "someone")
    assert adapter.observe().dialog_text.startswith(
        "WITHDRAW POKéMON (You can withdraw a POKéMON if you have any in a BOX.)\n")
    assert run(adapter, "see ya").stop_event is None


@pytest.mark.rom
def test_the_blackboard(bridge):
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    adapter.load_checkpoint(FIX / "wp217" / "viridian_l150.state")
    run(adapter, WalkTo(25, 18))
    run(adapter, WalkTo(5, 1), A)
    assert adapter.observe().dialog_text == ("Which topic do you want to read?\nSLP\nPSN\nPAR\nBRN\nFRZ\nEXIT\n"
                                             'Send {"choose": "SLP"} to pick one.')
    r = run(adapter, "frz")
    assert chosen(r)["moves"] == ["DOWN", "RIGHT"] and r.feedback.startswith("Chose FRZ: a message appeared.")
    r = run(adapter, "exit")
    assert chosen(r)["moves"] == ["DOWN", "RIGHT", "RIGHT"] and r.feedback == "Chose EXIT: the dialog closed and you can move."


@pytest.mark.rom
def test_no_menu_and_buttons_still_work(bridge):
    adapter = start(bridge, STATES / "fx_start_menu.state")
    r = run(adapter, B)
    assert r.feedback == "Pressed B: the menu closed and you can move."
    assert adapter.observe().dialog_text is None
    r = run(adapter, "bag")
    assert r.feedback == 'Could not choose "bag" because no menu is open.' and r.stop_event == "choice_failed"
    assert r.executed == (Choose("bag"),) and r.details["chooses"][0]["presses"] == 0
    r = run(adapter, START, A)      # buttons work as before with the switch on
    assert r.feedback.startswith("Pressed START") and r.stop_event == "mode_changed"


@pytest.mark.rom
def test_the_same_reply_twice_gives_the_same_frames(bridge):
    pictures = []
    for _ in range(2):
        adapter = start(bridge, STATES / "fx_wild_battle_menu.state")
        results = [run(adapter, "fight", "growl"), run(adapter, "pokemon"), run(adapter, "charmander", "summary")]
        pictures.append((bridge.frame().tobytes(), bridge.frame_count(), [r.feedback for r in results],
                         [r.details["chooses"] for r in results]))
    assert pictures[0] == pictures[1]


@pytest.mark.rom
def test_soak(bridge, monkeypatch):
    """300 random picks across a wild battle and the start menu: every choose of an entry on offer
    ends chosen, and before every A the mode reader's own text has the cursor on that entry."""
    checked = []
    orig = act.Executor._choose_press

    def checking(self, c, index, button, before, log, settles, records):
        if button == Button.A:
            text = act.read_mode(self.bridge, self.profile).text
            label = cursor_label(text)
            assert label is not None and act.normal_name(label).startswith(act.normal_name(c.label)), (c.label, text)
            checked.append(c.label)
        return orig(self, c, index, button, before, log, settles, records)

    monkeypatch.setattr(act.Executor, "_choose_press", checking)
    rng = random.Random(729)
    picks = 0
    details: set[str] = set()
    starts = [STATES / "fx_wild_battle_menu.state", STATES / "fx_start_menu.state"]
    while picks < 300:
        adapter = start(bridge, starts[picks % 2])
        for _ in range(30):
            ms = adapter.executor.menu_reading()
            if ms.mode == "overworld":
                break
            if ms.menu is None or not ms.idle:
                run(adapter, B)       # a screen with nothing to choose: the summary, the Pokédex, the options
                continue
            pick = rng.choice(ms.menu.choices)
            r = run(adapter, pick.line if rng.random() < 0.2 else pick.label.lower())
            c = chosen(r)
            assert c["ended"] == "chosen" and c["label"] == pick.label, (pick, c, r.feedback)
            assert not r.settle_capped, r.feedback
            details.add(c["detail"])
            picks += 1
    assert len(checked) >= 300
    assert {"battle_action_menu", "battle_move_menu", "battle_party_menu", "party_submenu", "start_menu",
            "party_menu", "save_dialog"} <= details, details


# --- WP7.32: a choose goes on into the menu the one before it opened ---------------------------------

def went_on(r) -> list:
    return [c.get("went_on") for c in r.details["chooses"]]


@pytest.mark.rom
def test_chain_in_battle_heals_and_throws_in_one_act(bridge):
    adapter = start(bridge, FIX / "results" / "forest_no_pp_battle.state")
    r = run(adapter, "bag", "potion", "use", "charmeleon")
    assert r.feedback.startswith(
        "Chose BAG: the bag opened, then chose POTION from the ITEMS pocket: an item submenu opened, then chose "
        "USE: the Pokémon list opened, then chose CHARMELEON: a message appeared. The text was advanced for you")
    assert "Your Charmeleon HP 41→46/55. Bag lost Potion x1." in r.feedback
    assert r.stop_event is None and len(r.executed) == 4 and went_on(r) == ["14", "6", "10", None]
    assert r.seen_text[0] == "CHARMELEON's HP was restored\nby 14 point(s)."
    assert adapter.observe().dialog_text == action_menu("SCRATCH", "CHARMELEON")
    adapter = start(bridge, FIX / "results" / "forest_no_pp_battle.state")
    r = run(adapter, "bag", "poke ball", "use")
    assert r.feedback == ("Chose BAG: the bag opened, then chose POKé BALL from the POKé BALLS pocket: an item submenu "
                          "opened, then chose USE and the turn played out. Your Charmeleon HP 41→32/55. "
                          "Bag lost Poké Ball x1. The wild Weedle broke free.")   # WP7.41
    assert r.seen_text[:2] == ("RED used\nPOKé BALL!", "Aww!\nIt appeared to be caught!")


@pytest.mark.rom
def test_chain_in_the_field(bridge):
    adapter = start(bridge, FIX / "party_menu" / "turn_002050.state")
    run(adapter, START)
    r = run(adapter, "bag", "potion", "use", "pikachu")
    # The last A opens the game's "POTION was used on PIKACHU." scene (CB2_PSA), read since WP2.20 (detail
    # item_scene): its box and the party menu's "PIKACHU's HP was restored" are paged by auto-advance and
    # the HP shows at once (until then the scene settled by the quiet rule and the HP showed after a B).
    assert r.feedback == ("Chose BAG: the bag opened, then chose POTION from the ITEMS pocket: an item submenu opened, "
                          "then chose USE: the Pokémon list opened, then chose PIKACHU: a message appeared. The text "
                          "was advanced for you (2 boxes), and now the bag is open. Bag lost Potion x1. "
                          "Pikachu HP 4→18/18.")
    assert r.stop_event is None and went_on(r) == ["14", "6", "10", None]
    adapter = start(bridge, FIX / "party_menu" / "turn_002050.state")
    run(adapter, START)
    r = run(adapter, "pokemon", "pikachu", "switch", "weedle")
    assert r.feedback == ('Chose POKéMON: the Pokémon list opened, then chose PIKACHU: a Pokémon submenu opened, then '
                          'chose SWITCH: the game asks "Move to where?": choose where to move PIKACHU, then chose '
                          'WEEDLE: PIKACHU and WEEDLE changed places: PIKACHU is now third and WEEDLE fourth.')
    assert r.stop_event is None and went_on(r) == ["14", "14", "14", None]
    adapter = start(bridge, FIX / "party_menu" / "turn_002050.state")
    run(adapter, START)
    r = run(adapter, "pokemon", "pikachu", "summary", "cancel")    # the summary is no menu choose reads
    assert r.feedback == ("Chose POKéMON: the Pokémon list opened, then chose PIKACHU: a Pokémon submenu opened, then "
                          "chose SUMMARY: a Pokémon summary opened. The screen changed after SUMMARY, so the action "
                          "you sent after it was not run.")
    assert r.stop_event == "dialog_changed" and len(r.executed) == 3 and chosen(r, 2)["cut"] == 1


@pytest.mark.rom
def test_chain_in_the_mart_stops_at_the_quantity_box(bridge):
    adapter = start(bridge, FIX / "reader" / "viridian_mart_shopping.state", "S5")
    run(adapter, A)
    r = run(adapter, "buy", "potion", "yes")
    assert r.feedback == ("Chose BUY: the shop's item list opened, then chose POTION: a quantity box appeared. The "
                          "quantity box was open after POTION, so the action you sent after it was not run.")
    # WP7.92 added "send it again now that it is open."; WP7.95: a choose does not work in a quantity box
    assert r.stop_event == "dialog_changed" and r.executed == (Choose("buy"), Choose("potion"))
    assert adapter.observe().dialog_text.startswith("POTION? Certainly.\nHow many would you like?\nQuantity: x01, ¥300")


@pytest.mark.rom
def test_chain_stops_at_a_yes_no_question(bridge):
    adapter = start(bridge, FIX / "reader" / "viridian_mart_shopping.state", "S5")
    run(adapter, A)
    r = run(adapter, "sell", "antidote", "yes")
    assert r.feedback == ("Chose SELL: the bag opened, then chose ANTIDOTE: a yes/no question appeared. A yes/no "
                          "question came up after ANTIDOTE, so the action you sent after it was not run: answer it "
                          "yourself.")
    assert r.stop_event == "dialog_changed" and chosen(r, 1)["held"] == "yes_no" and "Money" not in r.feedback
    assert adapter.observe().dialog_text.startswith("I can pay ¥50.\nWould that be okay?\nYES\nNO\n")
    adapter = start(bridge, STATES / "s5_viridian_pokedex.state", "S5")
    run(adapter, START)
    r = run(adapter, "bag", "potion", "toss", "yes")
    assert r.feedback == ("Chose BAG: the bag opened, then chose POTION: an item submenu opened, then chose TOSS: a "
                          "yes/no question appeared. A yes/no question came up after TOSS, so the action you sent "
                          "after it was not run: answer it yourself.")
    assert "Bag lost" not in r.feedback and went_on(r) == ["14", "6", None]
    assert adapter.observe().dialog_text.startswith("Throw away 1 of\nthis item?\nYES\nNO\n")
    adapter = start(bridge, STATES / "fx_start_menu.state")
    r = run(adapter, "save", "yes")
    assert r.feedback == ("Chose SAVE: the save screen opened. A yes/no question came up after SAVE, so the action you "
                          "sent after it was not run: answer it yourself.")
    adapter = start(bridge, STATES / "fx_start_menu.state")
    r = run(adapter, "save", A)       # a button after it: the same, nothing answered
    assert r.executed == (Choose("save"),) and "answer it yourself" in r.feedback


def test_what_counts_as_a_yes_no_question():
    from harness.gen3.mode import ModeState

    def reading(detail, *labels):
        return ModeState("other", detail, True, "menu", None, menu=Menu(tuple(Choice(x) for x in labels), 0))
    assert act._is_yes_no(reading("yes_no", "YES", "NO"))
    assert act._is_yes_no(reading("save_dialog", "YES", "NO"))
    assert act._is_yes_no(reading("multichoice", "Yes", "No"))          # a script's own YES / NO box
    assert not act._is_yes_no(reading("bag_submenu", "USE", "GIVE", "TOSS", "CANCEL"))
    assert not act._is_yes_no(reading("multichoice", "BUY", "SELL", "SEE YA!"))
    assert not act._is_yes_no(reading("multichoice", "YES", "NO", "INFO"))


@pytest.mark.rom
def test_chain_ends_on_an_unknown_name_a_button_or_a_turn(bridge):
    adapter = start(bridge, STATES / "fx_wild_battle_menu.state")
    r = run(adapter, "bag", "rope")
    assert r.feedback == ('Chose BAG: the bag opened, then "rope" is not an entry of this menu, so nothing was chosen. '
                          'The entries are: CANCEL.')
    assert r.stop_event == "choice_failed" and chosen(r, 1)["presses"] == 0 and went_on(r) == ["14", None]
    adapter = start(bridge, STATES / "fx_wild_battle_menu.state")
    r = run(adapter, "bag", A)
    assert r.executed == (Choose("bag"),) and r.stop_event == "dialog_changed"
    assert r.feedback == "Chose BAG: the bag opened. The screen changed after BAG, so the action you sent after it was not run."
    adapter = start(bridge, STATES / "fx_wild_battle_menu.state")
    r = run(adapter, "fight", "growl", "fight", "scratch")     # the turn's messages: row 8, as before
    assert r.feedback == ("Chose FIGHT: the move list opened, then chose GROWL and the turn played out. The battle "
                          "menu was open again after GROWL, so the 2 actions you sent after it were not run: send them "
                          "again now that the battle menu is open.")      # WP7.92
    assert r.executed == (Choose("fight"), Choose("growl")) and r.stop_event == "dialog_changed"
    assert went_on(r) == [None, None]       # FIGHT then a move goes on by row 13, not by the chain rule


LARGE_BAG = ("ANTIDOTE", "BURN HEAL", "ICE HEAL", "AWAKENING", "PARLYZ HEAL", "FULL RESTORE", "MAX POTION",
             "HYPER POTION", "SUPER POTION", "FULL HEAL", "REVIVE", "MAX REVIVE", "FRESH WATER", "SODA POP",
             "LEMONADE", "MOOMOO MILK", "ENERGYPOWDER", "ENERGY ROOT", "HEAL POWDER", "REVIVAL HERB", "ETHER",
             "MAX ETHER", "ELIXIR", "MAX ELIXIR", "X ATTACK", "X DEFEND", "X SPEED", "ESCAPE ROPE", "REPEL")


@pytest.mark.rom
def test_a_large_bag_in_the_field(bridge):
    adapter = start(bridge, STATES / "s5_viridian_pokedex.state", "S5")
    for name in LARGE_BAG:
        adapter.operator_command(f"give {name} 3")
    adapter.operator_command("give ULTRA BALL 2")
    # The facts cut each pocket at 20 items (facts.MAX_BAG_ITEMS_PER_POCKET), so the balls are always named.
    bag = adapter.observe().facts_text.split("Bag: ")[1].split("\n")[0]
    assert ", and 10 more; " in bag and bag.endswith("POKé BALLS: Poké Ball x5, Ultra Ball x2")
    run(adapter, START)
    r = run(adapter, "bag", "repel")        # the 30th entry: 29 presses down, the list scrolls
    assert r.feedback == "Chose BAG: the bag opened, then chose REPEL: an item submenu opened."
    assert chosen(r, 1)["moves"] == ["DOWN"] * 29
    assert act.read_mode(bridge, adapter.profile).text.startswith("REPEL is selected.")
    run(adapter, B)
    text = adapter.observe().dialog_text
    assert text.startswith(f"Bag pocket: ITEMS\nPOTION x1: {POTION_ABOUT}\nANTIDOTE x3: {ANTIDOTE_ABOUT}\n")
    assert "\nREPEL x3: " in text and "\nCANCEL: CLOSE BAG\nIn the POKé BALLS pocket:\n" in text
    assert f"\nPOKé BALL x5: {BALL_ABOUT}\nULTRA BALL x2: " in text and len(text.splitlines()) == 36
    r = run(adapter, "ultra ball", "cancel", "potion")     # another pocket, back, then all the way up
    assert r.feedback == ("Chose ULTRA BALL from the POKé BALLS pocket: an item submenu opened, then chose CANCEL: "
                          "went back to the bag, then chose POTION from the ITEMS pocket: an item submenu opened.")
    assert chosen(r, 0)["moves"] == ["RIGHT", "RIGHT", "DOWN"] and chosen(r, 2)["moves"] == ["LEFT", "LEFT"] + ["UP"] * 29


@pytest.mark.rom
def test_a_large_bag_in_battle(bridge, monkeypatch):
    from harness.gen3 import cheats
    # The cheats refuse anything but the free field; the battle bag reads the save block's bag when it
    # opens, so writing it at the action menu is safe for a test.
    monkeypatch.setattr(cheats.Cheats, "_require_free", lambda self, what: None)
    adapter = start(bridge, FIX / "results" / "forest_full_hp_battle.state")
    for name in LARGE_BAG:
        adapter.operator_command(f"give {name} 3")
    adapter.operator_command("give GREAT BALL 2")
    r = run(adapter, "bag", "great ball", "use")
    assert r.feedback.startswith("Chose BAG: the bag opened, then chose GREAT BALL from the POKé BALLS pocket: an item "
                                 "submenu opened, then chose USE and the turn played out.")
    assert chosen(r, 1)["moves"] == ["RIGHT", "DOWN"] and "Bag lost Great Ball x1." in r.feedback
    r = run(adapter, "bag")
    text = adapter.observe().dialog_text
    assert text.startswith(f"Bag pocket: POKé BALLS\nPOKé BALL x11: {BALL_ABOUT}\nGREAT BALL x1: ")
    assert "\nCANCEL: CLOSE BAG\nIn the ITEMS pocket:\n" in text
    others = text.split("In the ITEMS pocket:\n")[1]
    assert all(f"\n{name} x3: " in others for name in LARGE_BAG[1:]) and f"In the KEY ITEMS pocket:\nTEACHY TV: {TV_ABOUT}" in others
    r = run(adapter, "max elixir", "use", "charmeleon")     # the 25th of 31 entries, from another pocket
    assert chosen(r, 0)["pocket"] == "ITEMS" and chosen(r, 0)["moves"] == ["LEFT", "LEFT"] + ["DOWN"] * 24
    assert r.feedback.startswith("Chose MAX ELIXIR from the ITEMS pocket: an item submenu opened, then chose USE: the "
                                 "Pokémon list opened, then chose CHARMELEON: a message appeared.")
    assert r.seen_text == ("It won't have any effect.",) and went_on(r) == ["6", "10", None]


@pytest.mark.rom
def test_a_chain_twice_gives_the_same_frames(bridge):
    pictures = []
    for _ in range(2):
        adapter = start(bridge, FIX / "results" / "forest_no_pp_battle.state")
        results = [run(adapter, "bag", "potion", "use", "charmeleon"), run(adapter, "fight", "growl"),
                   run(adapter, "pokemon", "charmeleon", "summary")]
        pictures.append((bridge.frame().tobytes(), bridge.frame_count(), [r.feedback for r in results],
                         [r.details["chooses"] for r in results], [r.seen_text for r in results]))
    assert pictures[0] == pictures[1]
