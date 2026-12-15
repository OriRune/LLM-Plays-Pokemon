"""WP7.48: three faults found in the Dec 4, 2026 Qwen 4 35B bench logs (``.claude/worktrees/run9/runs/bench/``).

1. A press whose stop event ended the act dropped the actions after it with no word of it: H2 seed 3
   (``20261204-175036_*``) T2018 sent START then {"choose": "ITEMS"}; only START ran and the feedback was
   "Pressed START: the start menu opened, cursor on RED." The model sent the same chain three times. Now
   every act that stopped before running all the model's actions says how many were not run, and START
   that opens the start menu goes on to a choose sent after it, as a chain of chooses does (WP7.32).
2. A ``done`` naming side goals the same reply emptied was refused as "not one of your goals": E7 seed 3
   (``20261204-173129_*``) T254 sent ``"side_goals": []`` with the three side goals in ``done``.
3. No way-back sentence after arriving on stairs: H4G seed 1 (``20261204-181217_*``) T2654, LEFT on Mt.
   Moon B2F at (18,31) entered B1F standing on the stairs at (26,36); the model pressed A, A, DOWN
   (blocked) and A before UP, DOWN took it back (T2659).

Without the ROM: the memory and the words. With the ROM (``rom``): the run's saves in
``tests/fixtures/wp748/`` (copies of its checkpoints with their sidecars), driven through ``act``.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import Button, Choose, Press, WalkTo
from harness.core.memory import KnowledgeBase
from harness.gen3.actions import (BLOCKED, CHOICE_FAILED, DIALOG_CHANGED, MAP_CHANGED, MODE_CHANGED, WALK_FAILED,
                                  ChooseRun,
                                  GoRun, PressRecord, WalkRun, _not_run_sentence)
from harness.gen3.mode import ModeState
from harness.gen3.tilemap import STEP_WARP, TileMap, step_off
from tests.test_wp739 import wp739_old_words

FIX = Path(__file__).resolve().parent / "fixtures" / "wp748"
SIDE =["Check the small red device at (5,1)", "Check the small red device at (4,1)", "Read the sign at (7,1)"]
GOAL = "Go to Professor Oak's house"


# --- 2. done for side goals the same reply emptied -------------------------------------------------

def test_done_for_side_goals_the_reply_emptied_is_not_refused():
    k = KnowledgeBase()
    k.apply([GOAL], [], turn=250, side_goals=SIDE)
    changes = k.apply(None, [], turn=254, side_goals=[], done=SIDE)     # T254's reply, as sent
    assert list(k.side_goals) == [] and list(k.goals) == [GOAL]
    assert not any(c.kind == "refused" for c in changes)
    assert not any(c.notice for c in changes)
    assert [c.kind for c in changes] == ["side_goals"]


def test_done_for_goals_the_reply_left_out_takes_them_off_the_set_aside_list():
    k = KnowledgeBase()
    k.apply([GOAL, SIDE[0]], [], turn=250)
    changes = k.apply([GOAL], [], turn=254, done=[SIDE[0]])
    assert list(k.goals) == [GOAL] and [a.text for a in k.set_aside] == []
    assert not any(c.kind == "refused" for c in changes)


def test_done_for_something_that_never_was_a_goal_is_still_refused():
    k = KnowledgeBase()
    k.apply([GOAL], [], turn=250, side_goals=SIDE)
    changes = k.apply(None, [], turn=254, side_goals=[], done=["Catch a Pidgey on Route 1"])
    [r] = [c for c in changes if c.kind == "refused"]
    assert r.reason == "no_goal" and "not one of your goals" in r.notice


# --- 1. the actions a stop left unrun ---------------------------------------------------------------

def _facts(mode, detail, idle=True, waiting_for=None):
    return SimpleNamespace(mode_state=ModeState(mode, detail, idle, waiting_for, None))


FREE = _facts("overworld", "free", waiting_for="movement")
START_MENU = _facts("other", "start_menu", waiting_for="menu")
BATTLE_MENU = _facts("battle", "battle_action_menu", waiting_for="menu")


def _press(button, before, after, stop):
    return PressRecord(0, Button(button), 0, before, after, None, False, False, "changed", stop, 2)


def test_start_then_a_button_says_the_button_was_not_run():
    r = _press("START", FREE, START_MENU, MODE_CHANGED)
    assert _not_run_sentence(MODE_CHANGED, r, FREE, START_MENU, START_MENU, 1) == (
        "The start menu opened after START, so the action you sent after it was not run: send it again now "
        "that the menu is open.")


def test_b_closing_a_menu_names_how_many_and_says_you_can_move():
    r = _press("B", START_MENU, FREE, MODE_CHANGED)
    assert _not_run_sentence(MODE_CHANGED, r, START_MENU, FREE, FREE, 3, Button.UP) == (
        "The menu closed after B, so the 3 actions you sent after it were not run: send them again now that "
        "you can move.")
    assert _not_run_sentence(MODE_CHANGED, r, START_MENU, FREE, FREE, 1, WalkTo(3, 4)).endswith("now that you can move.")
    assert _not_run_sentence(MODE_CHANGED, r, START_MENU, FREE, FREE, 1, Button.A) == (
        "The menu closed after B, so the action you sent after it was not run.")      # no advice to press A again


def test_other_stops_say_what_ended_the_act_without_advice():
    left = _press("LEFT", FREE, FREE, MAP_CHANGED)
    assert _not_run_sentence(MAP_CHANGED, left, FREE, FREE, FREE, 1) == (
        "The place changed after LEFT, so the action you sent after it was not run.")
    up = _press("UP", FREE, FREE, BLOCKED)
    assert _not_run_sentence(BLOCKED, up, FREE, FREE, FREE, 2) == (
        "UP was blocked, so the 2 actions you sent after it were not run.")
    walk = WalkRun(0, 0, (5, 5), ended="stopped")
    assert _not_run_sentence(MODE_CHANGED, walk, FREE, BATTLE_MENU, BATTLE_MENU, 1) == (
        "A battle started after the walk_to, so the action you sent after it was not run.")
    go = GoRun(0, 0, None, place="Route 4")
    assert _not_run_sentence(MODE_CHANGED, go, FREE, BATTLE_MENU, BATTLE_MENU, 1).startswith(
        "A battle started after the go_to")
    failed = ChooseRun(0, 0, "ITEMS", ended="no_entry")
    assert _not_run_sentence(CHOICE_FAILED, failed, START_MENU, START_MENU, START_MENU, 1) == (
        "The action you sent after it was not run either.")
    assert _not_run_sentence(WALK_FAILED, go, FREE, FREE, FREE, 2) == (
        "The 2 actions you sent after it were not run either.")


def test_a_choose_that_chose_keeps_its_own_sentence_and_nothing_left_says_nothing():
    chosen = ChooseRun(0, 0, "TOSS", ended="chosen", label="TOSS")
    assert _not_run_sentence(DIALOG_CHANGED, chosen, START_MENU, START_MENU, START_MENU, 1) is None
    r = _press("START", FREE, START_MENU, MODE_CHANGED)
    assert _not_run_sentence(MODE_CHANGED, r, FREE, START_MENU, START_MENU, 0) is None


def test_old_logs_lose_the_new_sentence_but_keep_the_choose_ones():
    line = ("Pressed START: the start menu opened, cursor on RED. The start menu opened after START, so the "
            "action you sent after it was not run: send it again now that the menu is open.")
    assert wp739_old_words(line) == "Pressed START: the start menu opened, cursor on RED."
    line = "Pressed LEFT: entered Mt. Moon - B1F (south-east part). The place changed after LEFT, so the action you sent after it was not run."
    assert wp739_old_words(line) == "Pressed LEFT: entered Mt. Moon - B1F (south-east part)."
    line = 'Could not type "Ada" because no naming screen is open. The 2 actions you sent after it were not run either.'
    assert wp739_old_words(line) == 'Could not type "Ada" because no naming screen is open.'
    kept = ("Chose TOSS: a question. A yes/no question came up after TOSS, so the action you sent after it was "
            "not run: answer it yourself. The screen changed after GROWL, so the 2 actions you sent after it "
            "were not run.")
    assert wp739_old_words(kept) == kept


# --- 3. the way back from stairs or an entrance underfoot -------------------------------------------

def _room(rows, player, facing):
    return TileMap(map_id=(1, 2), left=0, top=0, rows=tuple(rows), player=player, facing=facing, under=STEP_WARP)


def test_step_off_prefers_the_way_faced_and_plain_ground_and_needs_a_way_back():
    tm = _room(["###", "#@.", "###"], (1, 1), "left")         # left is a wall: not the way faced
    assert step_off(tm) == "right"
    tm = _room(["#.#", "#@.", "###"], (1, 1), "right")
    assert step_off(tm) == "right"
    tm = _room(["#,#", "#@.", "###"], (1, 1), "up")           # grass faced, open ground beside: the ground
    assert step_off(tm) == "right"
    tm = _room(["#,#", "#@#", "###"], (1, 1), "down")
    assert step_off(tm) == "up"
    tm = _room(["###", "#@#", "###"], (1, 1), "down")
    assert step_off(tm) is None
    walled = TileMap(map_id=(1, 2), left=0, top=0, rows=("###", "#@.", "###"), player=(1, 1), facing="right",
                     under=STEP_WARP, walls=frozenset({((1, 1), (2, 1))}))
    assert step_off(walled) is None


# --- the game ---------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, name):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge)
    a.resume(FIX / name)
    return a


def _where(a):
    s = a.observe().facts_text
    loc = next(l for l in s.splitlines() if l.startswith("Location:"))
    pos = next(l for l in s.splitlines() if l.startswith("Position:"))
    return loc, pos


def P(button):
    return Press(Button(button), 1)


# WP7.75: the fact without example presses (Luna T40169 sent the example presses one turn after arriving)
B2F_BACK = ("You are standing on stairs or an entrance that leads back to Mt. Moon - B2F (south part). Standing on it "
            "does nothing; walking off it and onto it again would take you back there.")
B1F_BACK = ("You are standing on stairs or an entrance that leads back to Mt. Moon - B1F (south-east part). Standing "
            "on it does nothing; walking off it and onto it again would take you back there.")


@pytest.mark.rom
def test_rom_h4g_t2654_the_arrival_on_the_stairs_says_how_to_go_back(bridge):
    """T2651 to T2654 as logged, from the trial's start; then the named presses, both ways."""
    a = _adapter(bridge, "h4g_seed1_turn2650.state")
    a.act([WalkTo(18, 31)], auto_advance_text=True)                         # T2651: a Zubat
    a.act([Choose("FIGHT"), Choose("Water Gun")], auto_advance_text=True)   # T2652
    a.act([WalkTo(18, 31)], auto_advance_text=True)                         # T2653
    r = a.act([P("LEFT"), P("A")], auto_advance_text=True)                  # T2654
    assert r.stop_event == MAP_CHANGED
    assert r.feedback == ("Pressed LEFT: entered Mt. Moon - B1F (south-east part). The place changed after LEFT, "
                          "so the action you sent after it was not run.")
    assert wp739_old_words(r.feedback) == "Pressed LEFT: entered Mt. Moon - B1F (south-east part)."
    assert r.blocked_note == B2F_BACK
    assert _where(a) == ("Location: Mt. Moon - B1F (south-east part)", "Position: x=26, y=36, facing left")
    # Off and back on goes back to B2F, where the note names the way back to B1F.
    r = a.act([P("LEFT")], auto_advance_text=True)
    assert r.feedback == "Moved 1 step left." and r.blocked_note is None
    r = a.act([P("RIGHT")], auto_advance_text=True)
    assert r.feedback.startswith("Pressed RIGHT: entered Mt. Moon - B2F (south part)")
    assert r.blocked_note == B1F_BACK
    assert _where(a) == ("Location: Mt. Moon - B2F (south part)", "Position: x=17, y=31, facing right")
    a.act([P("RIGHT")], auto_advance_text=True)
    r = a.act([P("LEFT")], auto_advance_text=True)
    assert r.feedback.startswith("Pressed LEFT: entered Mt. Moon - B1F (south-east part)")
    assert _where(a)[1] == "Position: x=26, y=36, facing left"
    # Through it 3 times in a few turns: the count sentence replaces the way back, as for a door.
    assert r.blocked_note.startswith("You have gone through the entrance between Mt. Moon - B1F and Mt. Moon - B2F")


@pytest.mark.rom
def test_rom_start_then_a_choose_runs_in_one_act(bridge):
    a = _adapter(bridge, "h4g_seed1_turn2654.state")
    r = a.act([P("START"), Choose("BAG"), Choose("ESCAPE ROPE")], auto_advance_text=True)    # T2025's chain
    assert r.feedback == ("Pressed START: the start menu opened, cursor on RED, then chose BAG: the bag opened, "
                          "then chose ESCAPE ROPE: an item submenu opened.")
    assert r.stop_event is None and r.details["went_on"] == [0] and "not_run" not in r.details
    a = _adapter(bridge, "h4g_seed1_turn2654.state")
    r = a.act([P("START"), Choose("ITEMS")], auto_advance_text=True)                         # T2018's chain
    assert r.stop_event == CHOICE_FAILED
    assert r.feedback == ('Pressed START: the start menu opened, cursor on RED, then "ITEMS" is not an entry of '
                          'this menu, so nothing was chosen. The entries are: POKéDEX, POKéMON, BAG, RED, SAVE, '
                          'OPTION, EXIT.')


@pytest.mark.rom
def test_rom_start_then_a_button_and_b_then_moves_say_what_was_not_run(bridge):
    a = _adapter(bridge, "h4g_seed1_turn2654.state")
    r = a.act([P("START"), P("A")], auto_advance_text=True)                                  # T2678
    assert r.stop_event == MODE_CHANGED and r.details["not_run"] == 1
    assert r.feedback == ("Pressed START: the start menu opened, cursor on RED. The start menu opened after START, "
                          "so the action you sent after it was not run: send it again now that the menu is open.")
    r = a.act([P("B"), P("UP"), P("UP")], auto_advance_text=True)                            # T2744
    # since WP7.92 (item 159) B that closed the start menu and left the player free goes on to the presses after it
    assert r.feedback == "Pressed B, UP x2: the menu closed and you can move, then moved 2 steps up."
    assert r.details["went_on"] == [0] and "not_run" not in r.details
