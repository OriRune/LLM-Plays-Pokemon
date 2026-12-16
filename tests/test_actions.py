"""Press execution, settling, the stop policy, seen text and the feedback line (WP3.4).

The policy table and the text collector are tested on synthetic readings (no ROM). The
rest drives the real game through ``Gen3Adapter.act`` only, from the states in
``states/firered/``. Each stop event is shown firing in the emulator. The long random hunt
runs only with ``WP34_HUNT=1``; a short deterministic sample runs always.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, Scenario
from harness.gen3.actions import (BLOCKED, DIALOG_CHANGED, FIELD, MAP_CHANGED, MENU_KIND, MODE_CHANGED,
                                  QUESTION, SCREEN, TEXT, TextLog, View, box_text, cursor_label, decide,
                                  kind, message_body)
from harness.gen3.mode import ModeState, read_mode

ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "actions"
sys.path.insert(0, str(FIXTURES))

A, B, UP, DOWN, LEFT, RIGHT, START = (Button.A, Button.B, Button.UP, Button.DOWN, Button.LEFT,
                                      Button.RIGHT, Button.START)


# --------------------------------------------------------------------------------------
# Synthetic readings
# --------------------------------------------------------------------------------------

def ms(mode="other", detail="dialog", idle=True, waiting=None, text=None, printing=False, **debug):
    if waiting is None and idle:
        waiting = {"overworld": "movement"}.get(mode, "advance_text" if detail in ("dialog", "battle_message")
                                                 else "menu")
    return ModeState(mode, detail, idle, waiting if idle else None, text, printing, dict(debug))


def view(m, map_=(3, 0), pos=(5, 5), facing="up"):
    return View(m, map_, pos, facing)


FREE = ms("overworld", "free")
DIALOG1 = ms(text="Hello!\nThis is page one.")
DIALOG2 = ms(text="And this is page two.")
YES_NO = ms(detail="yes_no", text="Take it?\n> YES\n  NO")
YES_NO_NO = ms(detail="yes_no", text="Take it?\n  YES\n> NO")
OTHER_Q = ms(detail="yes_no", text="Give a nickname?\n> YES\n  NO")
START_MENU = ms(detail="start_menu", text="> POKéMON\n  BAG\n  RED")
START_MENU2 = ms(detail="start_menu", text="  POKéMON\n> BAG\n  RED")
PARTY = ms(detail="party_menu", text="> CHARMANDER Lv5 HP 20/20\n                             CANCEL")
ACTION = ms("battle", "battle_action_menu", text="What will CHARMANDER do?\n> FIGHT      BAG\n  POKéMON    RUN")
MOVES = ms("battle", "battle_move_menu", text="> SCRATCH    GROWL\n  -          -\nPP 35/35\nTYPE/NORMAL")
BATTLE_TEXT = ms("battle", "battle_message", text="Wild RATTATA\nfainted!")
UNKNOWN = ms(detail="unknown", idle=False)
BAG_SUB = ms(detail="bag_submenu", text="POTION is selected.\n> USE\n  CANCEL")
BAG_SUB2 = ms(detail="bag_submenu", text="POTION is selected.\n  USE\n> CANCEL")
QUANTITY = ms(detail="quantity", text="How many?\nQuantity: x01, ¥300")
FORGET = ms("battle", "forget_move", text="CHARMANDER Lv13: choose a move to forget\n> SCRATCH\n  METAL CLAW (new)")
NAMING = ms(detail="naming_screen", text="Name so far: (empty)\n> key A")
DEX_PAGE = ms("battle", "pokedex", waiting="advance_text", text="POKéDEX page: PIDGEY (new entry)")


@pytest.mark.parametrize("before,after,button,printed,changed,expected", [
    # 1, 2: map and mode
    (view(FREE), view(FREE, map_=(4, 1)), DOWN, False, False, (MAP_CHANGED, 1)),
    (view(FREE), view(DIALOG1), A, False, False, (MODE_CHANGED, 2)),
    (view(FREE), view(START_MENU), START, False, False, (MODE_CHANGED, 2)),
    (view(FREE), view(BATTLE_TEXT), UP, False, False, (MODE_CHANGED, 2)),
    (view(DIALOG1), view(FREE), A, False, False, (MODE_CHANGED, 2)),
    # 3, 4: walking
    (view(FREE), view(FREE, facing="left"), LEFT, False, False, (BLOCKED, 3)),
    (view(FREE), view(FREE), UP, False, False, (BLOCKED, 3)),
    (view(FREE), view(FREE, pos=(5, 4)), UP, False, False, (None, 4)),
    (view(FREE), view(FREE, pos=(5, 7)), DOWN, False, False, (None, 4)),    # a ledge
    (view(FREE), view(FREE), A, False, False, (None, 4)),
    # 5, 6: questions
    (view(YES_NO), view(YES_NO_NO), DOWN, False, False, (None, 5)),
    (view(DIALOG1), view(YES_NO), A, True, False, (DIALOG_CHANGED, 6)),
    (view(YES_NO), view(OTHER_Q), A, True, False, (DIALOG_CHANGED, 6)),
    (view(START_MENU), view(ms(detail="save_dialog", text="Save?\n> YES\n  NO")), A, False, False, (DIALOG_CHANGED, 6)),
    # 7, 8: text
    (view(DIALOG1), view(DIALOG2), A, True, False, (None, 7)),
    (view(BATTLE_TEXT), view(ACTION), A, True, False, (DIALOG_CHANGED, 8)),
    (view(ms("battle", "battle_message", text="Wild RATTATA appeared!")), view(ACTION), A, True, False, (DIALOG_CHANGED, 8)),
    (view(DIALOG1), view(UNKNOWN), A, False, True, (DIALOG_CHANGED, 8)),
    # 9, 10: answering
    (view(YES_NO), view(DIALOG2), A, False, False, (None, 9)),
    (view(YES_NO), view(UNKNOWN), A, False, True, (DIALOG_CHANGED, 10)),
    # 11 to 16: menus
    (view(START_MENU), view(START_MENU2), DOWN, False, False, (None, 11)),
    (view(ACTION), view(ACTION), DOWN, False, False, (None, 11)),
    (view(PARTY), view(START_MENU), B, False, False, (None, 12)),
    (view(MOVES), view(ACTION), B, False, False, (None, 12)),
    (view(ACTION), view(MOVES), A, False, False, (None, 13)),
    (view(START_MENU), view(PARTY), A, False, False, (DIALOG_CHANGED, 14)),
    (view(ACTION), view(ms("battle", "battle_bag")), A, False, False, (DIALOG_CHANGED, 14)),
    (view(MOVES), view(ACTION), A, True, False, (DIALOG_CHANGED, 8)),     # a turn played out
    (view(MOVES), view(BATTLE_TEXT), A, True, False, (None, 7)),
    (view(ms(detail="bag")), view(DIALOG2), A, False, False, (None, 15)),
    (view(START_MENU), view(UNKNOWN), A, False, True, (DIALOG_CHANGED, 16)),
    # WP2.4b screens: the bag's submenu is a question; the Mart's list, the quantity box, the
    # naming screen and the move to forget are menus; a Pokédex page waiting for A/B is text
    (view(ms(detail="bag")), view(BAG_SUB), A, False, False, (DIALOG_CHANGED, 6)),
    (view(BAG_SUB), view(BAG_SUB2), DOWN, False, False, (None, 5)),
    (view(BAG_SUB), view(ms(detail="bag")), B, False, False, (None, 12)),       # WP2.14: B only backs out
    (view(ms(detail="shop_list", text="> POTION ¥300\n  CANCEL")), view(QUANTITY), A, False, False, (DIALOG_CHANGED, 14)),
    (view(QUANTITY), view(ms(detail="quantity", text="How many?\nQuantity: x02, ¥600")), UP, False, False, (None, 11)),
    (view(QUANTITY), view(ms(detail="yes_no", text="That will be ¥300. Okay?\n> YES\n  NO")), A, True, False,
     (DIALOG_CHANGED, 6)),
    (view(ms("battle", "battle_yes_no", text="Delete a move?\n> YES\n  NO")), view(FORGET), A, False, False,
     (DIALOG_CHANGED, 10)),
    (view(FORGET), view(ms("battle", "battle_message", text="1, 2, and… … … Poof!")), A, True, False, (None, 7)),
    (view(FORGET), view(ms("battle", "battle_message", text="1, 2, and… … … Poof!")), A, False, False, (None, 15)),
    (view(NAMING), view(ms(detail="naming_screen", text="Name so far: A\n> key A")), A, False, False, (None, 11)),
    (view(ms("battle", "battle_message", text="X's data was\nadded to the POKéDEX.")), view(DEX_PAGE), A, False, False,
     (None, 7)),
    (view(DEX_PAGE), view(ms("battle", "battle_yes_no", text="Give a nickname?\n> YES\n  NO")), A, False, False,
     (DIALOG_CHANGED, 6)),
    # 17 to 19: screens the reader cannot read
    (view(UNKNOWN), view(UNKNOWN), DOWN, False, False, (None, 17)),
    (view(UNKNOWN), view(UNKNOWN), A, False, False, (None, 17)),
    (view(UNKNOWN), view(UNKNOWN), A, False, True, (DIALOG_CHANGED, 18)),
    (view(UNKNOWN), view(DIALOG2), B, True, True, (DIALOG_CHANGED, 19)),
    (view(UNKNOWN), view(START_MENU), B, False, True, (DIALOG_CHANGED, 19)),
])
def test_policy_rows(before, after, button, printed, changed, expected):
    assert decide(before, after, button, printed=printed, changed=changed) == expected


def test_kinds():
    assert kind(FREE) == FIELD and kind(ms("overworld", "walking", idle=False)) == FIELD
    assert kind(DIALOG1) == TEXT and kind(BATTLE_TEXT) == TEXT
    assert kind(ms("battle", "battle_level_up", waiting="advance_text")) == TEXT
    assert kind(YES_NO) == QUESTION and kind(ms(detail="multichoice", idle=False)) == QUESTION
    assert kind(START_MENU) == MENU_KIND and kind(ACTION) == MENU_KIND and kind(ms(detail="bag")) == MENU_KIND
    assert kind(UNKNOWN) == SCREEN and kind(ms(detail="cutscene", idle=False)) == SCREEN
    assert kind(ms(detail="unknown", text="Hi", waiting="advance_text")) == TEXT
    assert kind(BAG_SUB) == QUESTION and kind(QUANTITY) == MENU_KIND and kind(FORGET) == MENU_KIND
    assert kind(NAMING) == MENU_KIND and kind(ms(detail="shop_list")) == MENU_KIND
    assert kind(DEX_PAGE) == TEXT and kind(ms(detail="pokedex")) == MENU_KIND
    assert kind(ms("battle", "battle_yes_no")) == QUESTION and kind(ms(detail="multichoice")) == QUESTION


def test_text_helpers():
    assert message_body("Take it?\n> YES\n  NO") == "Take it?"
    assert message_body("> FIGHT\n  BAG") is None
    assert cursor_label("  POKéMON\n> BAG") == "BAG"
    assert cursor_label("Hello") is None
    # menus laid out as a grid (mode.grid): the cursor can be in any column
    assert message_body(ACTION.text) == "What will CHARMANDER do?"
    assert cursor_label(ACTION.text) == "FIGHT"
    assert cursor_label("What will CHARMANDER do?\n  FIGHT    > BAG\n  POKéMON    RUN") == "BAG"
    assert cursor_label("  FIGHT      BAG\n  POKéMON  > RUN") == "RUN"
    assert cursor_label("  SCRATCH  > METAL CLAW\n  -          -\nPP 35/35") == "METAL CLAW"
    assert cursor_label("  CHARMANDER Lv8 HP 0/26  > PIDGEY Lv2 HP 1/14\n                            CANCEL") \
        == "PIDGEY Lv2 HP 1/14"
    assert cursor_label("  CHARMANDER Lv8 HP 26/26\n                           > CANCEL") == "CANCEL"
    assert box_text(START_MENU) is None and box_text(ACTION) is None
    assert box_text(YES_NO) == "Take it?" and box_text(DIALOG1) == DIALOG1.text


def test_text_log_collects_completed_boxes():
    log = TextLog(ms("battle", "battle_move_menu", text="> SCRATCH"))
    for t in ("C", "CH", "CHARMANDER used\nSC", "CHARMANDER used\nSCRATCH!"):
        log.see(ms("battle", "battle_message", idle=False, text=t, printing=True))
    log.see(ms("battle", "battle_busy", idle=False))
    for t in ("W", "Wild RATTATA used\nTAIL WHIP!"):
        log.see(ms("battle", "battle_message", idle=False, text=t, printing=True))
    log.see(ms("battle", "battle_busy", idle=False))
    log.see(ms("battle", "battle_message", text="Wild RATTATA used\nTAIL WHIP!"))   # same box again (lag)
    final = ms("battle", "battle_message", text="CHARMANDER's DEFENSE\nfell!")
    log.see(final)
    assert log.finish(final) == ("CHARMANDER used\nSCRATCH!", "Wild RATTATA used\nTAIL WHIP!")


def test_text_log_skips_the_box_seen_before_and_menus():
    first = ms(text="Page one.")
    log = TextLog(first)
    log.see(first)
    log.see(ms(detail="start_menu", text="> BAG"))
    log.see(ms(text="Page two."))
    log.see(ms(detail="yes_no", text="Page three?\n> YES\n  NO"))
    end = ms(detail="yes_no", text="Page three?\n> YES\n  NO")
    assert log.finish(end) == ("Page two.",)


def test_text_log_a_scrolled_box_is_one_text():
    # WP2.14: a box that scrolls a line (0xFA) is one box, not two overlapping texts.
    log = TextLog(None)
    log.see(ms(text="Line one\nline two", idle=True))
    log.see(ms(text="line two\nline thr", idle=False, printing=True))
    log.see(ms(text="line two\nline three", idle=True))
    assert log.finish(FREE) == ("Line one\nline two\nline three",)
    assert log.boxes == 1


# --------------------------------------------------------------------------------------
# In the emulator
# --------------------------------------------------------------------------------------

def parse(spec: str) -> list[Press]:
    out = []
    for token in spec.split():
        name = token.rstrip("0123456789")
        count = token[len(name):]
        out.append(Press(Button(name), int(count) if count else 1))
    return out


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


def begin(adapter, state, idle=0):
    adapter.start(Scenario(state, state, STATES / f"{state}.state", None, 1), idle)
    return adapter


class Play:
    """act() with the invariants every act must keep, checked each time."""

    def __init__(self, adapter):
        self.ad = adapter
        self.results = []

    def __call__(self, spec):
        from harness.gen3.mode import read_mode
        ad = self.ad
        before = ad.bridge.frame_count()
        presses = parse(spec)
        r = ad.act(presses)
        asked = tuple(b for p in presses for b in [p.button] * p.count)
        assert r.requested == len(asked)
        assert r.executed == asked[:len(r.executed)] and r.executed
        assert (r.stop_event is not None) == (len(r.executed) < len(asked))
        assert r.frames == ad.bridge.frame_count() - before
        assert r.settle_capped == bool(ad.last_details["cap_hits"])
        how = ad.last_details["settles"][-1][0]
        assert read_mode(ad.bridge, ad.profile).idle or how in ("quiet", "cap")
        assert r.feedback and "\n" not in r.feedback
        self.results.append(r)
        return r, ad.observe()


@pytest.mark.rom
def test_blocked_and_walking(adapter):
    play = Play(begin(adapter, "s1_bedroom"))
    r, o = play("UP3")                     # the console above the rug
    assert r.executed == (UP,) and r.stop_event == BLOCKED
    assert r.feedback == "Could not move up from (6,6) into (6,5)."     # WP7.39: was "blocked at (6,6)"
    r, o = play("RIGHT4 UP4")
    assert r.stop_event is None and (o.facts["x"], o.facts["y"]) == (10, 2)
    assert r.feedback == "Moved 4 steps right, then 4 steps up."
    r, o = play("LEFT")                    # the stairs
    assert o.location == "Pallet Town - your house 1F"
    assert r.feedback == "Pressed LEFT: entered Pallet Town - your house 1F."
    r, o = play("DOWN3 LEFT3 DOWN")
    assert r.stop_event == BLOCKED and r.executed == (DOWN,) * 3 + (LEFT,) * 3
    assert r.feedback == ("Moved 3 steps down, then 2 of 3 steps left, then could not move from (8,5) into (7,5). "
                          "LEFT was blocked, so the action you sent after it was not run.")   # WP7.48


@pytest.mark.rom
def test_a_after_a_blocked_move_still_runs(adapter):
    """Walking into a person and then pressing A is how a player talks to them: the block drops
    the rest of the walk, not the A. A move after a block still ends the turn."""
    begin(adapter, "s4_lab_after_rival")
    adapter.act(parse("UP4 LEFT"))                     # one tile below Oak
    r = adapter.act(parse("UP2 LEFT2"))
    assert r.executed == (UP,) and r.stop_event == BLOCKED
    assert adapter.last_details["skipped_after_block"] == []
    r = adapter.act(parse("UP3 A"))
    assert r.executed == (UP, Button.A) and r.requested == 4 and r.stop_event is None
    assert adapter.last_details["skipped_after_block"] == [1, 2]
    assert adapter.last_details["events"] == [BLOCKED, MODE_CHANGED]
    assert r.feedback == 'Could not move up from (6,4) into (6,3), then a dialog opened with the professor "OAK" at (6,3).'
    assert adapter.observe().dialog_text.startswith("OAK: RED, raise your young")


@pytest.mark.rom
def test_s1_leave_home_through_act_only(adapter):
    play = Play(begin(adapter, "s1_bedroom"))
    for spec in ("UP3", "RIGHT4 UP4", "LEFT", "DOWN3 LEFT3", "LEFT5", "DOWN4", "A", "LEFT4 DOWN"):
        r, o = play(spec)
    assert r.feedback == "Moved 4 steps left, then entered Pallet Town."
    assert o.location == "Pallet Town" and adapter.milestones() == ["left_house"]
    assert play.results[6].feedback == "Nothing changed after A."
    assert play.results[5].feedback == "Moved 3 of 4 steps down, then could not move from (8,8) into (8,9)."


@pytest.mark.rom
def test_map_changed_stops_a_walk(adapter):
    play = Play(begin(adapter, "s5_viridian_pokedex"))
    r, o = play("UP UP3")                  # the Pokémon Center door
    assert r.stop_event == MAP_CHANGED and r.executed == (UP, UP)
    assert r.feedback == "Moved 1 step up, then entered Viridian City - Pokémon Center 1F."


@pytest.mark.rom
def test_sign_walked_into_stops_with_mode_changed(adapter):
    play = Play(begin(adapter, "s2_pallet_outdoors"))
    r, o = play("RIGHT3 DOWN2 LEFT")
    assert r.stop_event == MODE_CHANGED and r.executed == (RIGHT,) * 3 + (DOWN,) * 2
    # the second DOWN steps to (9,10), facing the sign at (9,11), which opens: the step counts (WP2.13)
    assert r.feedback == ("Moved 3 steps right, then 2 steps down, then read the sign at (9,11) by walking into it. "
                          "A message appeared after DOWN, so the action you sent after it was not run.")   # WP7.48
    assert o.dialog_text == "PALLET TOWN\nShades of your journey await!"
    r, o = play("A A")                     # the next A would read the sign again
    assert r.stop_event == MODE_CHANGED and r.executed == (A,)
    assert r.feedback == ("Pressed A: the dialog closed and you can move. The text closed after A, so the action you "
                          "sent after it was not run.")   # WP7.48: no advice to send an A again


@pytest.mark.rom
def test_queued_a_never_answers_a_question(adapter):
    play = Play(begin(adapter, "fx_yes_no"))
    r, o = play("DOWN UP DOWN")
    assert r.feedback == "Pressed DOWN, UP, DOWN: cursor is now on NO." and r.stop_event is None
    r, o = play("UP A11")
    # YES to Charmander, one page of text, then the nickname question: stop before answering it.
    assert r.executed == (UP, A, A) and r.stop_event == DIALOG_CHANGED
    assert o.facts["mode_detail"] == "yes_no" and o.dialog_text.startswith("Do you want to give a nickname")
    assert r.seen_text == ("This POKéMON is really quite\nenergetic!", "RED received the CHARMANDER\nfrom PROF. OAK!")
    assert "answered YES" in r.feedback and r.feedback.endswith("Charmander joined the party.")
    assert adapter.milestones() == ["starter_obtained"]
    r, o = play("A12")                     # YES: the naming screen, a new screen: stop
    assert r.executed == (A,) and r.stop_event == DIALOG_CHANGED
    assert o.facts["mode_detail"] == "naming_screen" and adapter.last_details["settles"][-1][0] == "idle"
    assert o.dialog_text.startswith("CHARMANDER's nickname?\nName so far: (empty)")
    r, o = play("A A A B")                 # letters typed (same screen, so no stop), the last one deleted
    assert r.stop_event is None and r.feedback == ('Pressed A x3, B: typed "AAA", then deleted the last letter, '
                                                   '"A": the name is now "AA" (2 of 10 letters).')   # WP7.25
    assert "Name so far: AA (2 of 10 letters)" in o.dialog_text


@pytest.mark.rom
def test_wild_battle_interrupts_a_walk_then_fight_and_flee(adapter):
    play = Play(begin(adapter, "fx_route1_overworld"))
    r, o = play("UP2 DOWN2 UP2 DOWN2 UP2 DOWN2")
    assert r.stop_event == MODE_CHANGED and len(r.executed) == 5 and o.mode == "battle"
    # the fifth press only turned the player in the grass, and the turn started the encounter (WP2.13)
    assert r.feedback == ("Moved 2 steps up, then 2 steps down, then turned up, then a battle started "
                          "(wild Rattata Lv 2). A battle started after UP, so the 3 actions you sent after it "
                          "were not run.")   # WP7.48
    r, o = play("A A")                     # "Wild RATTATA appeared!" -> action menu: stop before choosing
    assert r.stop_event == DIALOG_CHANGED and r.executed == (A,) and r.seen_text == ("Go! CHARMANDER!",)
    assert o.facts["mode_detail"] == "battle_action_menu"
    r, o = play("A A")                     # FIGHT, SCRATCH: the turn plays out
    assert r.stop_event is None and adapter.last_details["rows"] == [13, 8]
    assert r.seen_text == ("CHARMANDER used\nSCRATCH!", "Wild RATTATA used\nTACKLE!")
    assert r.feedback == ("Pressed A x2: the move list opened, cursor on SCRATCH, then chose SCRATCH and the turn played out. "
                          "Your Charmander HP 22→19/22, foe Rattata HP 100%→54%.")
    while o.mode == "battle":
        r, o = play("A A")
    assert "the battle ended: you won" in r.feedback
    for _ in range(10):
        r, o = play("UP2 DOWN2 UP2 DOWN2 UP2 DOWN2")
        if o.mode == "battle":
            break
    r, o = play("A")
    r, o = play("RIGHT DOWN")
    assert r.feedback == "Pressed RIGHT, DOWN: cursor is now on RUN."
    r, o = play("A A")                     # RUN, then A on "Got away safely!"
    assert r.seen_text == ("Got away safely!",) and o.mode == "overworld"
    assert r.feedback == "Pressed A x2: battle text appeared, then you got away from the battle."


@pytest.mark.rom
def test_start_menu_and_submenus(adapter):
    play = Play(begin(adapter, "fx_route1_overworld"))
    r, o = play("START DOWN DOWN A")       # the menu remembers its cursor: stop when it opens
    assert r.executed == (START,) and r.stop_event == MODE_CHANGED
    assert r.feedback == ("Pressed START: the start menu opened, cursor on SAVE. The start menu opened after "
                          "START, so the 3 actions you sent after it were not run: send them again now that the "
                          "menu is open.")   # WP7.48
    r, o = play("UP3 A DOWN")              # POKéMON: a new list opens, stop there
    assert r.executed == (UP, UP, UP, A) and r.stop_event == DIALOG_CHANGED
    assert o.facts["mode_detail"] == "party_menu"
    assert r.feedback == ("Pressed UP x3, A: cursor is now on POKéMON, then the Pokémon list opened, "
                          "cursor on CHARMANDER. A menu opened after A, so the action you sent after it was not "
                          "run: send it again now that the menu is open.")   # WP7.48
    r, o = play("B DOWN4 A")               # back (continues), down to OPTION, open it
    assert r.stop_event is None and o.facts["mode_detail"] == "option_menu"
    r, o = play("RIGHT")
    assert r.feedback == "Pressed RIGHT: TEXT SPEED is now SLOW."     # wraps from FAST
    r, o = play("LEFT B UP A")
    assert r.feedback == ("Pressed LEFT, B, UP, A: TEXT SPEED is now FAST, then went back to the start menu, "
                          "cursor on OPTION, then cursor is now on SAVE, then the save screen opened.")
    assert o.facts["mode_detail"] == "save_dialog" and o.dialog_text.startswith("Would you like to save")
    r, o = play("DOWN A A")                # NO: back in the start menu, so the last A is not sent
    assert r.executed == (DOWN, A) and r.stop_event == DIALOG_CHANGED
    assert r.feedback == ("Pressed DOWN, A: cursor is now on NO, then answered NO. You were back in the start menu "
                          "after A, so the action you sent after it was not run: send it again now that the menu is "
                          "open.")   # WP7.48
    assert o.facts["mode_detail"] == "start_menu"


@pytest.mark.rom
def test_rival_battle_with_a_a(adapter):
    play = Play(begin(adapter, "s3_lab_starter_chosen"))
    r, o = play("DOWN2 LEFT3 DOWN3")
    assert r.stop_event == MODE_CHANGED and o.dialog_text.startswith("BLUE: Wait, RED!")
    calls = 1
    while "rival_battle_done" not in adapter.milestones():
        r, o = play("A A")
        calls += 1
        assert calls < 40
    assert calls == 20
    texts = [t for x in play.results for t in x.seen_text]
    assert "Foe SQUIRTLE used\nTAIL WHIP!" in texts and "Player defeated\nRIVAL BLUE!" in texts
    assert any("the battle ended: you won" in x.feedback for x in play.results)
    assert any("Money 3000→3080." in x.feedback for x in play.results)


@pytest.mark.rom
def test_shop_screens_are_read_and_a_stops(adapter):
    play = Play(begin(adapter, "s5_viridian_pokedex"))
    play("RIGHT10")
    play("UP8")
    play("UP")
    r, o = play("UP4 LEFT")
    assert r.feedback == "Moved 4 steps up, then turned left but could not move from (4,3) into (3,3)."
    r, o = play("A")                       # "May I help you?" with BUY / SELL / SEE YA!: a question
    assert o.facts["mode_detail"] == "multichoice" and adapter.last_details["settles"][-1][0] == "idle"
    assert o.dialog_text == "Hi, there!\nMay I help you?\n> BUY\n  SELL\n  SEE YA!"
    r, o = play("A DOWN")                  # BUY opens the buy list: a new screen, stop
    assert r.executed == (A,) and r.stop_event == DIALOG_CHANGED and o.facts["mode_detail"] == "shop_list"
    assert o.dialog_text.startswith("> POKé BALL ¥200\n  POTION ¥300")
    r, o = play("DOWN A UP")               # cursor moves continue; A opens the quantity box: stop
    assert r.executed == (DOWN, A) and r.stop_event == DIALOG_CHANGED and o.facts["mode_detail"] == "quantity"
    assert r.seen_text == ()               # the question is on screen above the amount (WP2.14)
    r, o = play("UP A A")                  # quantity 2, then "That will be ¥600. Okay?" YES/NO: stop
    assert r.executed == (UP, A) and r.stop_event == DIALOG_CHANGED and o.facts["mode_detail"] == "yes_no"
    assert o.dialog_text == "POTION, and you want 2.\nThat will be ¥600. Okay?\n> YES\n  NO"
    r, o = play("A")
    assert r.feedback == "Pressed A: answered YES. Money 3080→2480. Bag gained Potion x2."
    assert o.dialog_text == "Here you are!\nThank you!"
    assert not any(x.settle_capped for x in play.results)
    assert all(how == "idle" for x in [adapter.last_details] for how, _ in x["settles"][1:])


@pytest.mark.rom
def test_pokemon_center_choice_box(adapter):
    play = Play(begin(adapter, "s5_viridian_pokedex"))
    play("UP2")
    play("UP4")
    r, o = play("A12")
    assert r.stop_event == MODE_CHANGED
    r, o = play("A12")                     # the YES / NO box: a question, so the queued A waits
    assert r.stop_event == DIALOG_CHANGED and o.facts["mode_detail"] == "multichoice"
    assert adapter.last_details["settles"][-1][0] == "idle"
    assert o.dialog_text == "Would you like me to heal your\nPOKéMON back to perfect health?\n> YES\n  NO"
    r, o = play("A12")
    assert r.executed == (A, A, A) and r.stop_event == MODE_CHANGED
    assert "We hope to see you again!" in r.seen_text


@pytest.mark.rom
def test_cap_is_reported_not_a_stop(adapter):
    """A settle that runs out of frames: with the cap lowered to 60 frames, a battle turn
    (about 400 frames) is still running when the cap is reached."""
    play = Play(begin(adapter, "fx_wild_battle_menu"))
    play("A")                              # FIGHT: the move list
    cap = adapter.executor.cap
    adapter.executor.cap = 60
    try:
        r, o = play("A")                   # SCRATCH: the turn plays out
    finally:
        adapter.executor.cap = cap
    assert r.settle_capped and r.stop_event is None
    assert adapter.last_details["cap_hits"][0]["detail"].startswith("battle_")
    assert r.feedback.endswith("The game was still busy after A.")


# --------------------------------------------------------------------------------------
# Determinism and checkpoints
# --------------------------------------------------------------------------------------

def _replay(script: str, idle: int) -> list[dict]:
    out = subprocess.run([sys.executable, str(FIXTURES / "replay.py"), script, str(idle)],
                         check=True, capture_output=True, text=True, cwd=ROOT)
    return json.loads(out.stdout)


@pytest.mark.rom
def test_same_inputs_same_results_in_fresh_processes():
    first, second = _replay("wild", 0), _replay("wild", 0)
    assert first == second
    other = _replay("wild", 200)
    assert other != first
    battle = next(x for x in first if x["mode"] == "battle")
    battle_other = next(x for x in other if x["mode"] == "battle")
    assert battle["feedback"] != battle_other["feedback"]   # the encounter differs with the offset


@pytest.mark.rom
def test_checkpoint_load_replays_identically(adapter, tmp_path):
    import replay
    begin(adapter, "fx_route1_overworld")
    adapter.act(parse("UP2 DOWN2"))
    path = tmp_path / "cp.state"
    adapter.save_checkpoint(path)
    assert (tmp_path / "cp.state.adapter.json").is_file()
    first = replay.wild(adapter)
    milestones = adapter.milestones()
    adapter.load_checkpoint(path)
    second = replay.wild(adapter)
    assert first == second and adapter.milestones() == milestones


# --------------------------------------------------------------------------------------
# The hunt
# --------------------------------------------------------------------------------------

@pytest.mark.rom
def test_hunt_sample(adapter):
    import hunt
    rep = hunt.hunt(adapter, states=("s2_pallet_outdoors", "fx_wild_battle_menu", "fx_start_menu", "fx_yes_no"),
                    seed=7, acts=12)
    assert not rep.failures, rep.failures
    assert rep.presses > 40


@pytest.mark.rom
@pytest.mark.skipif(not os.environ.get("WP34_HUNT"), reason="long hunt: set WP34_HUNT=1")
def test_hunt_full(adapter):
    import hunt
    seed = int(os.environ.get("WP34_HUNT_SEED", "1"))
    rep = hunt.hunt(adapter, seed=seed, episodes_per_state=2, acts=60, validate_quiet=True)
    print(f"\nacts {rep.acts}, presses {rep.presses}, {rep.seconds:.0f} s; stops {dict(rep.stops)}")
    print(f"caps {len(rep.caps)}: " + "; ".join(f"{c[0]} ep{c[2]} act{c[3]} {c[4][-2:]} {c[5]}" for c in rep.caps))
    print(f"quiet {dict(rep.quiet)}; checked {rep.quiet_checked}")
    print(f"unknown {len(rep.unknown)}: " + "; ".join(f"{u[0]} act{u[3]} {u[5]} {u[6]}" for u in rep.unknown[:30]))
    assert not rep.failures, rep.failures
    assert all(effect and stable for _, _, _, _, effect, stable in rep.quiet_checked), rep.quiet_checked


@pytest.mark.rom
def test_quiet_points_take_input_and_stay_put(adapter):
    """At a quiet settle a press takes effect, and 600 frames without input change neither the
    control signature nor the mode reading (the rule's validation, on a never-idle screen: the Hall of
    Fame seen from the PC, which the reader does not read, met twice). The PC's storage menu was this
    screen until WP2.16 read it, its box menu until WP2.30."""
    import dataclasses
    import hunt
    from harness.gen3.scenarios import find_scenario
    state = Path(__file__).parent / "fixtures" / "wp230" / "terra_pc_17800.state"
    adapter.start(dataclasses.replace(find_scenario("S5"), state_path=state), 0)
    for spec in ("A", "A", "DOWN3", "A", "DOWN"):       # "Which PC should be accessed?", HALL OF FAME
        adapter.act(parse(spec))
    assert read_mode(adapter.bridge, adapter.profile).detail == "unknown"
    assert adapter.last_details["settles"][-1][0] == "quiet"
    adapter.bridge.step(200)                    # the Pokémon's cry out: its end changes the screen's task
    checks = [hunt._quiet_check(adapter, DOWN)]
    adapter.act(parse("DOWN"))
    assert adapter.last_details["settles"][-1][0] == "quiet"
    adapter.bridge.step(200)
    checks.append(hunt._quiet_check(adapter, UP))
    assert checks == [(True, True)] * 2


# --------------------------------------------------------------------------------------
# Auto-advancing text (WP7.1)
# --------------------------------------------------------------------------------------

def test_auto_stop_presses_only_on_plain_text():
    from harness.gen3.actions import auto_stop
    assert auto_stop(DIALOG1, "idle", True) is None and auto_stop(BATTLE_TEXT, "idle", True) is None
    assert auto_stop(ms("battle", "battle_level_up", waiting="advance_text", text="MAX. HP +2"), "idle", True) is None
    assert auto_stop(DEX_PAGE, "idle", True) is None
    assert auto_stop(ms(detail="party_menu", waiting="advance_text", text="HP restored."), "idle", True) is None
    assert auto_stop(ms(detail="party_menu", waiting="advance_text"), "idle", True) == "unread"   # never lost
    assert auto_stop(ms(detail="dialog"), "idle", True) == "unread"
    assert auto_stop(FREE, "idle", True) == "free"
    assert auto_stop(ms("overworld", "walking", idle=False), "idle", True) == "free"
    for question in (YES_NO, BAG_SUB, ms(detail="multichoice"), ms("battle", "battle_yes_no"),
                     ms(detail="save_dialog")):
        assert auto_stop(question, "idle", True) == "question"
    for menu in (START_MENU, PARTY, ACTION, MOVES, QUANTITY, FORGET, NAMING, ms(detail="shop_list"),
                 ms(detail="summary"), ms(detail="pokedex")):
        assert auto_stop(menu, "idle", True) == "menu"
    assert auto_stop(UNKNOWN, "idle", True) == "screen"
    assert auto_stop(ms(detail="unknown", text="Hi", waiting="advance_text"), "idle", True) == "screen"
    assert auto_stop(ms(detail="dialog", idle=False, text="Hel", printing=True), "idle", True) == "screen"
    assert auto_stop(DIALOG1, "quiet", True) == "quiet" and auto_stop(DIALOG1, "cap", True) == "cap"
    assert auto_stop(DIALOG1, "idle", False) == "unreadable"


def auto(adapter, spec):
    """act() with auto-advancing text; returns (result, observation, auto-advance details)."""
    r = adapter.act(parse(spec), auto_advance_text=True)
    return r, adapter.observe(), adapter.last_details["auto_advance"]


def game_digest(bridge):
    """RAM (EWRAM and IWRAM), the picture and the frame count. ``state_bytes()`` is not used to
    compare in one process: a few audio bookkeeping bytes in it differ after every load."""
    import hashlib
    ram = bridge.read_range(0x02000000, 0x40000) + bridge.read_range(0x03000000, 0x8000)
    return hashlib.sha256(ram + bridge.frame().tobytes()).hexdigest(), bridge.frame_count()


def begin_fixture(adapter, path):
    adapter.start(Scenario(path, path, ROOT / "tests" / "fixtures" / path, None, 1), 0)
    return adapter


@pytest.mark.rom
@pytest.mark.parametrize("state", ["fx_dialog_open", "fx_dialog_printing"])
def test_auto_sign_closes_and_control_returns(adapter, state):
    begin(adapter, state)
    r, o, aa = auto(adapter, "")
    assert (aa["presses"], aa["ended"]) == (1, "free") and o.mode == "overworld"
    assert r.executed == () and r.requested == 0 and r.stop_event is None
    assert r.seen_text == ()           # the sign was on screen when the turn began: the model saw it
    # The count is of the texts listed (none: the sign was on screen before), WP2.14.
    assert r.feedback == "No buttons were pressed. The text was advanced for you, and you can move again."


@pytest.mark.rom
def test_auto_sign_walked_into(adapter):
    begin(adapter, "s2_pallet_outdoors")
    r, o, aa = auto(adapter, "RIGHT3 DOWN2 LEFT")
    assert r.stop_event == MODE_CHANGED and r.executed == (RIGHT,) * 3 + (DOWN,) * 2   # the model's presses
    assert aa == {"presses": 1, "boxes": 1, "ended": "free", "detail": "free", "on": ["dialog"], "listed": 1}
    assert r.seen_text == ("PALLET TOWN\nShades of your journey await!",)   # never shown otherwise
    assert r.feedback == ("Moved 3 steps right, then 2 steps down, then read the sign at (9,11) by walking into it. "
                          "The text was advanced for you (1 box), and you can move again. A message appeared after "
                          "DOWN, so the action you sent after it was not run.")   # WP7.48
    assert o.mode == "overworld" and (o.facts["x"], o.facts["y"]) == (9, 10)


@pytest.mark.rom
def test_auto_npc_last_box_closes_and_no_second_conversation(adapter):
    """Mom: three boxes, the last closes on A. Auto-advance must do exactly what a careful
    player does (A until control returns, never one more): the same presses with the flag off
    and the stop policy give a byte-identical game."""
    from harness.gen3.mode import read_mode
    begin(adapter, "s2_pallet_outdoors")
    for spec in ("UP", "RIGHT3 UP2 RIGHT UP2"):    # into the house, below Mom, facing her
        adapter.act(parse(spec))
    start = adapter.bridge.state_bytes()
    adapter.bridge.load_state_bytes(start)    # both runs below start from a load (frame count 0)
    r, o, aa = auto(adapter, "A")
    assert (aa["presses"], aa["ended"], aa["on"]) == (3, "free", ["dialog"] * 3)
    assert r.seen_text == ("MOM: …Right.\nAll boys leave home someday.\nIt said so on TV.",   # one box, scrolled
                           "Oh, yes. PROF. OAK, next door, was\nlooking for you.")
    assert r.feedback == ('Pressed A: a dialog opened with the woman "MOM" at (8,4). The text was advanced for you '
                          "(2 boxes), and you can move again.")
    assert o.mode == "overworld" and o.dialog_text is None
    on, frames_on = game_digest(adapter.bridge), r.frames
    # The same by hand, flag off: A opens, the policy stops the queued As when the dialog closes.
    adapter.bridge.load_state_bytes(start)
    r1 = adapter.act(parse("A"))
    r2 = adapter.act(parse("A6"))
    assert r2.executed == (A,) * 3 and r2.stop_event == MODE_CHANGED
    assert r1.frames + r2.frames == frames_on and game_digest(adapter.bridge) == on
    # No second conversation: the game stays free with no input.
    for _ in range(120):
        adapter.bridge.step(1)
        assert read_mode(adapter.bridge, adapter.profile).mode == "overworld"


@pytest.mark.rom
def test_auto_oak_walk_up_escort_and_starter_question(adapter):
    """S2: Oak stops the player, leads him to the lab (a warp) and talks; all of it pages by
    itself until control returns. Then the Charmander ball: stop at the yes/no question."""
    begin(adapter, "s2_pallet_outdoors")
    auto(adapter, "RIGHT4")
    r, o, aa = auto(adapter, "UP6 RIGHT2 UP")         # (12,1) is Oak's trigger
    assert r.stop_event is None and len(r.executed) == 9
    assert aa["ended"] == "free" and aa["presses"] == 15 and set(aa["on"]) == {"dialog"}
    assert o.location == "Pallet Town - Professor Oak's Lab" and o.mode == "overworld"
    assert r.seen_text[0] == "OAK: Hey! Wait!\nDon't go out!" and len(r.seen_text) == 16
    assert "I know!\nHere, come with me!" in r.seen_text and "BLUE: Gramps!\nI'm fed up with waiting!" in r.seen_text
    assert r.seen_text[-1] == "OAK: Be patient, BLUE.\nYou can have one, too!"
    assert len(set(r.seen_text)) == len(r.seen_text) and not adapter.last_details["seen_text_dropped"]
    assert r.feedback.endswith("then a dialog opened. The text was advanced for you (16 boxes); along the way "
                               "entered Pallet Town - Professor Oak's Lab, and you can move again.")
    auto(adapter, "DOWN RIGHT4 UP")
    r, o, aa = auto(adapter, "A")
    assert (aa["presses"], aa["ended"], aa["detail"]) == (1, "question", "yes_no")
    assert r.seen_text == ("Ah! CHARMANDER is your choice.\nYou should raise it patiently.",)
    assert o.dialog_text == "So, RED, you're claiming the\nFIRE POKéMON CHARMANDER?\n> YES\n  NO"
    assert r.feedback == ("Pressed A: a dialog opened. The text was advanced for you (1 box), "
                          "and now a question is waiting.")
    r, o, aa = auto(adapter, "A")                     # YES: one box, then the nickname question
    assert aa["ended"] == "question" and o.dialog_text.startswith("Do you want to give a nickname")
    assert r.seen_text == ("This POKéMON is really quite\nenergetic!", "RED received the CHARMANDER\nfrom PROF. OAK!")
    assert adapter.milestones() == ["starter_obtained"]


@pytest.mark.rom
def test_auto_never_answers_a_question_or_touches_a_menu(adapter):
    for state, detail in (("fx_yes_no", "yes_no"), ("fx_start_menu", "start_menu"), ("fx_party_menu", "party_menu"),
                          ("fx_bag_menu", "bag"), ("fx_wild_battle_menu", "battle_action_menu"),
                          ("fx_battle_move_menu", "battle_move_menu"), ("fx_route1_overworld", "free")):
        begin(adapter, state)
        before = game_digest(adapter.bridge)
        r, o, aa = auto(adapter, "")
        assert aa["presses"] == 0 and aa["detail"] == detail, state
        assert r.frames == 0 and r.feedback == "No buttons were pressed."
        assert game_digest(adapter.bridge) == before, state
    r, o, aa = auto(adapter, "START")                 # the start menu opens: never touched
    assert aa == {"presses": 0, "boxes": 0, "ended": "menu", "detail": "start_menu", "on": [], "listed": 0}
    assert r.feedback == "Pressed START: the start menu opened, cursor on SAVE."


@pytest.mark.rom
def test_auto_flag_changes_nothing_when_there_is_no_text(adapter):
    import dataclasses
    begin(adapter, "s1_bedroom")
    for spec in ("UP3", "RIGHT4 UP4 LEFT", "DOWN3 LEFT3 DOWN"):   # blocked, the stairs, blocked
        # Both runs start from the same game and the same adapter memory: a place first come to is a moment,
        # and a visit counted by the first run would change the second's.
        kept, frames = adapter.snapshot(), adapter.bridge.frame_count()
        off = adapter.act(parse(spec))
        off_game, off_details = game_digest(adapter.bridge), dict(adapter.last_details)
        off_frames = off_game[1] - frames
        adapter.restore(kept)
        kept, frames = adapter.snapshot(), adapter.bridge.frame_count()
        on = adapter.act(parse(spec), auto_advance_text=True)
        details = dict(adapter.last_details)
        on_game = game_digest(adapter.bridge)
        on_frames = on_game[1] - frames
        adapter.restore(kept)
        assert details.pop("auto_advance")["presses"] == 0
        assert details == off_details and dataclasses.replace(on, details=off.details) == off
        assert on_game[0] == off_game[0] and on_frames == off_frames   # the restore's load moves the bridge's count


@pytest.mark.rom
def test_auto_rival_battle_intro_to_the_first_action_menu(adapter):
    begin(adapter, "s3_lab_starter_chosen")
    r, o, aa = auto(adapter, "DOWN2 LEFT3 DOWN3")
    assert r.stop_event == MODE_CHANGED and len(r.executed) == 6
    assert (aa["presses"], aa["ended"], aa["detail"]) == (12, "menu", "battle_action_menu")
    assert o.mode == "battle" and o.dialog_text.startswith("What will CHARMANDER do?")
    for text in ("BLUE: Wait, RED!\nLet's check out our POKéMON!", "RIVAL BLUE\nwould like to battle!",
                 "RIVAL BLUE sent\nout SQUIRTLE!", "Go! CHARMANDER!", "Try battling and see for yourself."):
        assert text in r.seen_text
    # Since WP7.57 the rival's lab scene that stops the player counts him as the speaker.
    assert r.feedback == ("Moved 2 steps down, then 3 steps left, then 1 of 3 steps down, then a dialog opened "
                          "with the spiky-haired boy \"BLUE\" at (9,5). The text was advanced for "
                          "you (12 boxes); along the way a battle started (trainer's Squirtle Lv 5), and now the "
                          "battle menu is open.")


@pytest.mark.rom
def test_auto_rival_battle_to_its_end_through_the_level_up_box(adapter):
    begin(adapter, "fx_rival_battle_menu")
    seen, levels = [], []
    for _ in range(10):
        r, o, aa = auto(adapter, "A A")                 # FIGHT, SCRATCH: the model's choice each turn
        seen += r.seen_text
        levels += [on for on in aa["on"] if on == "battle_level_up"]
        if o.mode != "battle":
            break
        assert aa["ended"] == "menu" and o.facts["mode_detail"] == "battle_action_menu"
    assert o.mode == "overworld" and aa["ended"] == "free"
    assert adapter.milestones() == ["rival_battle_done"]          # reached while paging
    assert levels == ["battle_level_up"] * 2                       # gains, then totals
    assert "CHARMANDER grew to\nLV. 6!" in seen and "Player defeated\nRIVAL BLUE!" in seen
    assert seen[-1] == "RED! Gramps!\nSmell you later!"
    assert "along the way the battle ended: you won, and you can move again." in r.feedback
    assert "Money 3000→3080." in r.feedback and "Charmander grew to Lv 6." in r.feedback


@pytest.mark.rom
def test_auto_wild_battle_from_the_first_message(adapter):
    begin(adapter, "fx_wild_battle_message")
    r, o, aa = auto(adapter, "UP")                     # does nothing on a message; the text then pages
    assert r.executed == (UP,) and (aa["presses"], aa["detail"]) == (1, "battle_action_menu")
    assert r.seen_text == ("Go! CHARMANDER!",)
    assert r.feedback == ("Nothing changed after UP: a text box was still on the screen. "     # WP2.28
                          "The text was advanced for you (1 box), and now the battle menu is open.")
    r, o, aa = auto(adapter, "A A")                    # one turn: no text left waiting, so nothing to page
    assert aa["presses"] == 0 and o.facts["mode_detail"] == "battle_action_menu"
    assert r.seen_text[0] == "CHARMANDER used\nSCRATCH!" and r.seen_text[1].startswith("Wild RATTATA used")
    while o.mode == "battle":
        r, o, aa = auto(adapter, "A A")
    assert aa["ended"] == "free" and "along the way the battle ended: you won" in r.feedback
    assert r.seen_text[-2:] == ("Wild RATTATA\nfainted!", "CHARMANDER gained\n24 EXP. Points!")


@pytest.mark.rom
def test_auto_level_up_box_then_stops_at_the_learn_move_question(adapter):
    begin_fixture(adapter, "mode/mode_learn_move_battle.state")
    auto(adapter, "A A")
    r, o, aa = auto(adapter, "A A")
    assert aa["ended"] == "question" and o.facts["mode_detail"] == "battle_yes_no"
    assert aa["on"].count("battle_level_up") == 2
    assert o.dialog_text.startswith("Delete a move to make\nroom for METAL CLAW?")
    assert "MAX. HP 36\nATTACK 18\nDEFENSE 15\nSP. ATK 22\nSP. DEF 20\nSPEED 25" in r.seen_text
    assert r.seen_text[-1] == "But, CHARMANDER can't learn\nmore than four moves."
    assert "Charmander grew to Lv 13." in r.feedback


@pytest.mark.rom
def test_auto_pokemon_center_stops_at_the_nurse_question(adapter):
    begin(adapter, "s5_viridian_pokedex")
    auto(adapter, "UP2")
    auto(adapter, "UP4")
    r, o, aa = auto(adapter, "A")
    assert (aa["presses"], aa["ended"], aa["detail"]) == (1, "question", "multichoice")
    assert r.seen_text == ("Welcome to our POKéMON CENTER!",)
    assert o.dialog_text == "Would you like me to heal your\nPOKéMON back to perfect health?\n> YES\n  NO"
    r, o, aa = auto(adapter, "A")
    assert aa["ended"] == "free" and o.mode == "overworld"
    assert r.seen_text[-1] == "We hope to see you again!"
    assert r.feedback == "Pressed A: answered YES. The text was advanced for you (3 boxes), and you can move again."


@pytest.mark.rom
def test_bag_pocket_changes_are_named(adapter):
    """WP2.11: LEFT and RIGHT in the bag change the pocket; the feedback says so, and the text
    names the pocket with the arrows the screen shows beside it (checked against the frames)."""
    begin(adapter, "s5_viridian_pokedex")
    play = Play(adapter)
    play("START")
    for _ in range(8):
        if cursor_label(adapter.observe().dialog_text) == "BAG":
            break
        play("DOWN")
    r, o = play("A")
    assert o.dialog_text == ("Bag pocket: ITEMS >\nLEFT and RIGHT change the pocket.\n> POTION x1\n  CANCEL\n"
                             "POTION: A spray-type wound medicine. It restores the HP of one POKéMON by 20 points.")
    r, o = play("RIGHT2")
    assert r.feedback == "Pressed RIGHT x2: the pocket changed to POKé BALLS, cursor on POKé BALL x5."
    assert o.dialog_text == ("Bag pocket: < POKé BALLS\nLEFT and RIGHT change the pocket.\n> POKé BALL x5\n  CANCEL\n"
                             "POKé BALL: A BALL thrown to catch a wild POKéMON. It is designed in a capsule style.")
    r, o = play("RIGHT")                              # the last pocket: no arrow to the right
    assert r.feedback == "Nothing changed after RIGHT."
    r, o = play("DOWN LEFT")
    assert r.feedback == ("Pressed DOWN, LEFT: cursor is now on CANCEL, then the pocket changed to KEY ITEMS, "
                          "cursor on CANCEL.")
    assert o.dialog_text == "Bag pocket: < KEY ITEMS >\nLEFT and RIGHT change the pocket.\n> CANCEL\nCANCEL: CLOSE BAG"
    r, o = play("LEFT")
    assert r.feedback == "Pressed LEFT: the pocket changed to ITEMS, cursor on POTION x1."


@pytest.mark.rom
def test_auto_item_messages_on_menu_screens(adapter):
    """A message on the party menu (a Potion on a healthy Pokémon), read from ROM since WP2.14
    (before, it was left unread): paged and kept in seen_text. The bag's toss message: paged and
    kept in seen_text, and the bag (a menu) is not touched."""
    begin(adapter, "s5_viridian_pokedex")
    for spec in ("START", "UP", "A", "A", "A"):     # the bag, POTION's submenu, USE: the party menu
        auto(adapter, spec)
    r, o, aa = auto(adapter, "A")                     # CHARMANDER: "It won't have any effect."
    assert (aa["presses"], aa["ended"], aa["detail"]) == (1, "menu", "bag") and aa["on"] == ["dialog"]
    assert r.seen_text == ("It won't have any effect.",)
    assert r.feedback == ("Pressed A: a message appeared. The text was advanced for you (1 box), "
                          "and now the bag is open. Potion was not used: it is still in your bag (x1).")   # WP7.39
    assert o.facts["mode_detail"] == "bag"
    auto(adapter, "A")                                # POTION's submenu
    auto(adapter, "DOWN2")
    r, o, aa = auto(adapter, "A")                     # TOSS (only one): the yes/no question
    assert o.facts["mode_detail"] == "yes_no" and aa["presses"] == 0
    r, o, aa = auto(adapter, "A")
    assert aa["on"] == ["dialog"] and r.seen_text == ("Threw away 1\nPOTION(s).",) and o.facts["mode_detail"] == "bag"


@pytest.mark.rom
def test_auto_catch_pages_the_pokedex_page_and_stops_at_the_nickname(adapter):
    """A Poké Ball from the bag (menus and the USE submenu: stops), the catch messages and the
    new Pokédex page (plain: paged), then the nickname question (stop)."""
    from harness.gen3.mode import read_mode
    begin_fixture(adapter, "mode/mode_wild_pidgey.state")
    auto(adapter, "LEFT A A")                          # SCRATCH once, so that a ball is likely to hold
    for _ in range(20):
        m = read_mode(adapter.bridge, adapter.profile)
        if m.detail == "battle_action_menu":
            spec = "A" if "> BAG" in m.text else "RIGHT"
        elif m.detail == "battle_bag" and "POKé BALLS" not in m.text:
            spec = "RIGHT"
        else:
            spec = "A"
        r, o, aa = auto(adapter, spec)
        if "pokedex" in aa["on"]:
            break
    assert aa["ended"] == "question" and o.dialog_text.startswith("Give a nickname to the")
    assert "Gotcha!\nPIDGEY was caught!" in r.seen_text


@pytest.mark.rom
def test_auto_oaks_longest_scene_fits_the_cap(adapter):
    """The Pokédex scene: the longest run of text met (32 boxes, 35 texts), within AUTO_CAP."""
    from harness.gen3.actions import AUTO_CAP
    begin_fixture(adapter, "reader/lab_with_parcel.state")
    auto(adapter, "UP8")
    r, o, aa = auto(adapter, "A")
    assert aa["ended"] == "free" and aa["presses"] == 32 and 2 * 32 <= AUTO_CAP
    assert aa["boxes"] == len(r.seen_text) == 35
    assert adapter.milestones() == ["pokedex_obtained"]
    assert r.seen_text[0] == "OAK: Oh, RED!\nHow is my old POKéMON?"
    assert r.seen_text[-1] == "Don't bother coming around to\nmy place after this!"
    assert "Bag gained Poké Ball x5. Bag lost Oak's Parcel x1." in r.feedback


@pytest.mark.rom
def test_auto_cap_is_reported(adapter, monkeypatch):
    from harness.gen3 import actions
    monkeypatch.setattr(actions, "AUTO_CAP", 4)
    begin(adapter, "s2_pallet_outdoors")
    auto(adapter, "RIGHT4")
    r, o, aa = auto(adapter, "UP6 RIGHT2 UP")
    assert (aa["presses"], aa["ended"]) == (4, "limit") and o.facts["mode_detail"] == "dialog"
    assert r.feedback.endswith("The text was advanced for you (5 boxes); along the way entered "
                               "Pallet Town - Professor Oak's Lab, and the text is still going.")
    assert o.dialog_text not in r.seen_text and r.seen_text[-1] == "BLUE: Gramps!\nI'm fed up with waiting!"


@pytest.mark.rom
def test_auto_whiteout_pages_to_the_pokemon_center(adapter):
    """Both Pokémon faint: "Use next POKéMON?" stops it; the white-out text, the warp and the
    nurse's speech page by themselves."""
    from harness.gen3.mode import read_mode
    begin_fixture(adapter, "mode/mode_low_hp_battle.state")
    stops = []
    for _ in range(30):
        m = read_mode(adapter.bridge, adapter.profile)
        if m.detail == "battle_move_menu" and "> GROWL" not in m.text and "> TACKLE" not in m.text:
            spec = "RIGHT"
        elif m.detail == "battle_party_menu" and "> CHARMANDER" in m.text:
            spec = "DOWN"
        else:
            spec = "A"
        r, o, aa = auto(adapter, spec)
        if aa["presses"]:
            stops.append(aa["ended"] + ":" + aa["detail"])
        if o.mode == "overworld":
            break
    assert stops == ["question:battle_yes_no", "free:free"]
    assert o.location == "Viridian City - Pokémon Center 1F"
    assert "RED whited out!" in r.seen_text and r.seen_text[-1] == "We hope you excel!"
    assert "along the way the battle ended: you lost; entered Viridian City - Pokémon Center 1F" in r.feedback
    # WP7.34 F4: what is true now, from RAM (a 12B looked for healing for 12 turns after a white-out)
    f = adapter.executor.facts()[0]
    assert all(m.hp == m.max_hp for m in f.party if m.usable)
    from harness.gen3.party import _display_name
    full = ", ".join(f"{_display_name(m.species, m.nickname)} {m.hp}/{m.max_hp}" for m in f.party if m.usable)
    assert r.feedback.endswith("You whited out and were taken to Viridian City - Pokémon Center 1F, and the loss cost "
                               "you ¥64 of your money. "                # WP7.91; the game says "RED paid ¥64"
                               f"Your party is fully healed again (HP and PP are full, no status conditions): {full}."), r.feedback


def _scripted(adapter, state, walks, goal, flag):
    """A simple player through act() only: the next walk when free, A at a question, 'A A'
    otherwise (text, or FIGHT and the first move). Returns the number of act calls."""
    from harness.gen3.mode import read_mode
    begin(adapter, state)
    walks = list(walks)
    calls = 0
    while goal not in adapter.milestones():
        m = read_mode(adapter.bridge, adapter.profile)
        spec = walks.pop(0) if m.mode == "overworld" else "A" if kind(m) == QUESTION else "A A"
        adapter.act(parse(spec), auto_advance_text=flag)
        calls += 1
        assert calls < 80
    return calls


@pytest.mark.rom
def test_auto_scripted_s2_and_s3_need_fewer_acts(adapter):
    s2 = ("RIGHT3", "RIGHT UP6 RIGHT2 UP", "DOWN RIGHT4 UP", "A")
    s3 = ("DOWN2 LEFT3 DOWN3",)
    counts = {}
    for flag in (False, True):
        counts["s2", flag] = _scripted(adapter, "s2_pallet_outdoors", s2, "starter_obtained", flag)
        counts["s3", flag] = _scripted(adapter, "s3_lab_starter_chosen", s3, "rival_battle_done", flag)
    print(f"\nact calls (flag off -> on): S2 {counts['s2', False]} -> {counts['s2', True]}, "
          f"S3 {counts['s3', False]} -> {counts['s3', True]}")
    assert counts["s3", False] == 20                   # as in test_rival_battle_with_a_a
    assert counts["s2", True] < counts["s2", False] and counts["s3", True] < counts["s3", False]


@pytest.mark.rom
def test_auto_same_inputs_same_results_in_fresh_processes():
    first, second = _replay("s2_auto", 0), _replay("s2_auto", 0)
    assert first == second
    assert first[1]["auto"]["presses"] == 15 and first[-2]["detail"] == "free"


@pytest.mark.rom
def test_auto_hunt_sample(adapter):
    import hunt
    rep = hunt.hunt(adapter, states=("fx_wild_battle_message", "fx_dialog_open", "fx_yes_no", "fx_rival_battle_menu",
                                     "s3_lab_starter_chosen"), seed=7, acts=12, auto_advance_text=True)
    print(f"\nauto presses {rep.auto_presses}, ended {dict(rep.auto)}")
    assert not rep.failures, rep.failures
    assert rep.auto_presses > 5 and not rep.caps


@pytest.mark.rom
@pytest.mark.skipif(not os.environ.get("WP34_HUNT"), reason="long hunt: set WP34_HUNT=1")
def test_auto_hunt_full(adapter):
    import hunt
    seed = int(os.environ.get("WP34_HUNT_SEED", "1"))
    rep = hunt.hunt(adapter, seed=seed, episodes_per_state=2, acts=60, validate_quiet=True, auto_advance_text=True)
    print(f"\nacts {rep.acts}, presses {rep.presses}, auto presses {rep.auto_presses}, {rep.seconds:.0f} s; "
          f"auto ended {dict(rep.auto)}; stops {dict(rep.stops)}")
    print(f"caps {len(rep.caps)}: " + "; ".join(f"{c[0]} ep{c[2]} act{c[3]} {c[4][-2:]} {c[5]}" for c in rep.caps))
    print(f"quiet {dict(rep.quiet)}; checked {rep.quiet_checked}")
    print(f"unknown {len(rep.unknown)}: " + "; ".join(f"{u[0]} act{u[3]} {u[5]} {u[6]}" for u in rep.unknown[:30]))
    assert not rep.failures, rep.failures
    assert all(effect and stable for _, _, _, _, effect, stable in rep.quiet_checked), rep.quiet_checked
