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
from harness.gen3.mode import ModeState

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
PARTY = ms(detail="party_menu", text="> CHARMANDER Lv5 HP 20/20\n  CANCEL")
ACTION = ms("battle", "battle_action_menu", text="What will CHARMANDER do?\n> FIGHT\n  BAG\n  POKéMON\n  RUN")
MOVES = ms("battle", "battle_move_menu", text="> SCRATCH\n  GROWL\n  -\n  -\nPP 35/35")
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
    (view(BAG_SUB), view(ms(detail="bag")), B, False, False, (DIALOG_CHANGED, 10)),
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


def test_text_log_a_scrolled_box_is_two_texts():
    log = TextLog(None)
    log.see(ms(text="Line one\nline two", idle=True))
    log.see(ms(text="line two\nline thr", idle=False, printing=True))
    log.see(ms(text="line two\nline three", idle=True))
    assert log.finish(FREE) == ("Line one\nline two", "line two\nline three")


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
    assert r.feedback == "Could not move up: blocked at (6,6)."
    r, o = play("RIGHT4 UP4")
    assert r.stop_event is None and (o.facts["x"], o.facts["y"]) == (10, 2)
    assert r.feedback == "Moved 4 steps right, then 4 steps up."
    r, o = play("LEFT")                    # the stairs
    assert o.location == "Pallet Town - Player's House 1F"
    assert r.feedback == "Pressed LEFT: entered Pallet Town - Player's House 1F."
    r, o = play("DOWN3 LEFT3 DOWN")
    assert r.stop_event == BLOCKED and r.executed == (DOWN,) * 3 + (LEFT,) * 3
    assert r.feedback == "Moved 3 steps down, then 2 of 3 steps left, then blocked at (8,5)."


@pytest.mark.rom
def test_s1_leave_home_through_act_only(adapter):
    play = Play(begin(adapter, "s1_bedroom"))
    for spec in ("UP3", "RIGHT4 UP4", "LEFT", "DOWN3 LEFT3", "LEFT5", "DOWN4", "A", "LEFT4 DOWN"):
        r, o = play(spec)
    assert r.feedback == "Moved 4 steps left, then entered Pallet Town."
    assert o.location == "Pallet Town" and adapter.milestones() == ["left_house"]
    assert play.results[6].feedback == "Nothing changed after A."
    assert play.results[5].feedback == "Moved 3 of 4 steps down, then blocked at (8,8)."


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
    assert r.feedback == "Moved 3 steps right, then 1 of 2 steps down, then a dialog opened."
    assert o.dialog_text == "PALLET TOWN\nShades of your journey await!"
    r, o = play("A A")                     # the next A would read the sign again
    assert r.stop_event == MODE_CHANGED and r.executed == (A,)
    assert r.feedback == "Pressed A: the dialog closed and you can move."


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
    assert "answered YES" in r.feedback and r.feedback.endswith("CHARMANDER joined the party.")
    assert adapter.milestones() == ["starter_obtained"]
    r, o = play("A12")                     # YES: the naming screen, a new screen: stop
    assert r.executed == (A,) and r.stop_event == DIALOG_CHANGED
    assert o.facts["mode_detail"] == "naming_screen" and adapter.last_details["settles"][-1][0] == "idle"
    assert o.dialog_text.startswith("CHARMANDER's nickname?\nName so far: (empty)")
    r, o = play("A A A B")                 # letters typed (same screen, so no stop), the last one deleted
    assert r.stop_event is None and r.feedback == "Pressed A x3, B: the screen changed."
    assert "Name so far: AA (2 of 10 letters)" in o.dialog_text


@pytest.mark.rom
def test_wild_battle_interrupts_a_walk_then_fight_and_flee(adapter):
    play = Play(begin(adapter, "fx_route1_overworld"))
    r, o = play("UP2 DOWN2 UP2 DOWN2 UP2 DOWN2")
    assert r.stop_event == MODE_CHANGED and len(r.executed) == 5 and o.mode == "battle"
    assert r.feedback == "Moved 2 steps up, then 2 steps down, then a battle started (wild Rattata Lv 2)."
    r, o = play("A A")                     # "Wild RATTATA appeared!" -> action menu: stop before choosing
    assert r.stop_event == DIALOG_CHANGED and r.executed == (A,) and r.seen_text == ("Go! CHARMANDER!",)
    assert o.facts["mode_detail"] == "battle_action_menu"
    r, o = play("A A")                     # FIGHT, SCRATCH: the turn plays out
    assert r.stop_event is None and adapter.last_details["rows"] == [13, 8]
    assert r.seen_text == ("CHARMANDER used\nSCRATCH!", "Wild RATTATA used\nTACKLE!")
    assert r.feedback == ("Pressed A x2: the move list opened, cursor on SCRATCH, then the turn played out. "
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
    assert r.feedback == "Pressed START: the start menu opened, cursor on SAVE."
    r, o = play("UP3 A DOWN")              # POKéMON: a new list opens, stop there
    assert r.executed == (UP, UP, UP, A) and r.stop_event == DIALOG_CHANGED
    assert o.facts["mode_detail"] == "party_menu"
    assert r.feedback == ("Pressed UP x3, A: cursor is now on POKéMON, then the Pokémon list opened, "
                          "cursor on CHARMANDER.")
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
    assert r.feedback == "Pressed DOWN, A: cursor is now on NO, then answered NO."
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
    assert r.feedback == "Moved 4 steps up, then turned left but could not move: blocked at (4,3)."
    r, o = play("A")                       # "May I help you?" with BUY / SELL / SEE YA!: a question
    assert o.facts["mode_detail"] == "multichoice" and adapter.last_details["settles"][-1][0] == "idle"
    assert o.dialog_text == "Hi, there!\nMay I help you?\n> BUY\n  SELL\n  SEE YA!"
    r, o = play("A DOWN")                  # BUY opens the buy list: a new screen, stop
    assert r.executed == (A,) and r.stop_event == DIALOG_CHANGED and o.facts["mode_detail"] == "shop_list"
    assert o.dialog_text.startswith("> POKé BALL ¥200\n  POTION ¥300")
    r, o = play("DOWN A UP")               # cursor moves continue; A opens the quantity box: stop
    assert r.executed == (DOWN, A) and r.stop_event == DIALOG_CHANGED and o.facts["mode_detail"] == "quantity"
    assert r.seen_text == ("POTION? Certainly.\nHow many would you like?",)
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
    control signature nor the mode reading (the rule's validation, on a never-idle screen: the
    PC's storage menu, which the reader does not know, met twice)."""
    import hunt
    begin(adapter, "s5_viridian_pokedex")
    for spec in ("UP2", "UP4", "RIGHT4", "UP2", "UP", "A", "A", "A", "A", "A"):   # the PC, storage menu
        adapter.act(parse(spec))
    assert adapter.last_details["settles"][-1][0] == "quiet"
    checks = [hunt._quiet_check(adapter, DOWN)]
    adapter.act(parse("DOWN"))
    assert adapter.last_details["settles"][-1][0] == "quiet"
    checks.append(hunt._quiet_check(adapter, UP))
    assert checks == [(True, True)] * 2
