"""WP7.42: nine items from the audit of hosted Qwen3.8 Flash's long game (``runs/20261203-160900_*``,
turns 455 to 1553, resumed from Haiku's badge save), each reproduced on the run's saves first.

1. "Not seen yet: how far this place goes to the east." on every Route 4 prompt (T898 to 1553) while no
   walk from the west part leads east; with the planner's walks such a side now says "(no way found from
   here)" in the explored text and is left out of the untried list.
2. "Nothing left here. In Pewter City (...): the door at (25,4) has not been used." (T468 to 474, 623 to
   624) while Pewter City's own text said "no way found from here": ``MapMemory.reach`` was a union over
   every reading, an earlier game's among them. It is now the union over the latest visit's readings.
3. Entries "In Route 4 ... (21,9) ..." written on Route 4 were stamped "Pewter City - Museum 1F", where
   (21,9) is a person. ``place_of`` now prefers a place the text names, then the current place when the
   coordinates lie inside it and no other place holds half of them.
4. Walks cut by a wild battle (21 in T779 to 1167) now end "The walk was cut short by a battle: once it is
   over, send the same walk_to again to go on."
5. The move list under ``menu_choice`` listed the moves as a column; models sent FIGHT then DOWN. Its
   choice text now has ``Menu.note`` "On screen: TACKLE | WATER GUN / BUBBLE | WITHDRAW, cursor on BUBBLE."
6. The Route 3 and Route 4 edge was crossed about 35 times with no repeat count; now "You have crossed the
   edge between Route 3 and Route 4 4 times in the last 4 turns."
7. "(extra_field)" alone for a skipped turn (T549); now the field and the item are named.
8. A reading of the Pokémon Center sign at (11,5) was told "The sign at (10,5) showed the same text"; the
   sign is two tiles wide and one sign. The note now names the tile read, and "Signs read here" lists
   "(10..11,5)".
9. "then a step left you facing the sign at (20,30)" (T626) was a step up; now "then a step up brought you
   face to face with the sign at (20,30)".

Without the ROM: the words. With the ROM (marked ``rom``): saves of the run made by replaying its logged
turns from its checkpoints (``tests/fixtures/wp742/README.md``); the game goes as logged.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import WalkAround
from harness.core.reply import action_from_json, field_problem, retry_message, skip_reason, skipped_turn_text, InvalidReply, \
    parse_reply
from harness.gen3.actions import PASSED_TRAINER, GoRun, WalkRun, _cut_short_sentence, _step_word
from harness.gen3.explore import Explorer, MapMemory, _sides_in_view, _tiles_label
from harness.gen3.mode import GRID, Choice, Menu, choice_text, move_grid_note
from tests.test_parts import wp743_old_words
from tests.test_wp739 import wp739_old_words, wp744_old_words, wp748_old_words

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "wp742"


def _memory(name: str) -> Explorer:
    ex = Explorer()
    ex.merge_json(json.loads((FIX / f"{name}.state.adapter.json").read_text())["exploration"])
    return ex


# --- 1. a side no walk brings into view ------------------------------------------------------

def test_a_side_is_in_view_only_from_a_tile_whose_screen_shows_its_end():
    m = MapMemory("3.22", "Route 4", 108, 20)
    m.closed = {"up", "left"}                        # no map connects there: the last row or column is the end
    west = {(x, y) for x in range(3, 22) for y in range(4, 20)}
    assert _sides_in_view(m, west) == {"up", "down", "left"}           # Route 4 west of its rocks (T900)
    assert _sides_in_view(m, west | {(100, 10)}) == {"up", "down", "left"}   # 100 + 7 < 108: not yet
    assert "right" in _sides_in_view(m, west | {(101, 10)})                  # its screen shows x = 108
    assert _sides_in_view(m, {(7, 6)}) == {"left"}    # closed west: column 0 on screen; closed north: not from y 6
    assert "up" in _sides_in_view(m, {(10, 5)})
    m.closed = set()
    assert "up" not in _sides_in_view(m, {(10, 5)}) and "up" in _sides_in_view(m, {(10, 4)})
    assert _sides_in_view(m, {(-1, 5), (200, 5)}) == set()          # tiles off the map count for nothing


# --- 3. the place a text names, or the one it is in ------------------------------------------

ROUTE_4_BLOCKS = ("In Route 4, movement is frequently blocked by trees/rocks around x=16-21, y=9-14. Specifically, "
                  "cannot move up from (21,10) to (21,9), right from (21,10) to (22,10), down from (21,13) to "
                  "(21,14), or up from (16,10) to (16,9).")


def test_a_text_written_on_route_4_about_route_4_is_stamped_route_4():
    ex = _memory("route4_turn1087")
    assert ex.maps["6.0"].name == "Pewter City - Museum 1F"     # a person stands at (21,9) there
    # stamped "Pewter City - Museum 1F" in the run (T1265, T1344)
    assert ex.place_of("3.22", "route_4_blocks " + ROUTE_4_BLOCKS) == "Route 4"
    assert ex.place_of("3.22", "Route 4 has significant blocking around x=16-21, y=9-14. Moving up from (21,10) "
                               "to (21,9), right from (21,10) to (22,10)") == "Route 4"
    # no name: the coordinates lie in Route 4 and the museum holds 1 of 7
    assert ex.place_of("3.22", ROUTE_4_BLOCKS.replace("In Route 4, ", "")) == "Route 4"
    # one coordinate, and only the museum holds something there: as before
    assert ex.place_of("3.22", "Talk to the man at (21,9)") == "Pewter City - Museum 1F"
    # a place named by its own name, and the longer label wins over the town's
    assert ex.place_of("3.22", "In the Museum 1F, look at (21,9)") == "Pewter City - Museum 1F"
    assert ex.place_of("3.22", "In Pewter City - Museum 1F, look at (2,2)") == "Pewter City - Museum 1F"
    assert ex.place_of("3.22", "Go to Pewter City and look at (2,2)") == "Pewter City"
    assert ex.place_of("3.22", "Explore Route 4") is None                    # no coordinate: as before
    # a place named only as where the goal leads, while the coordinate is a thing of the current place
    # (Dec 6, 2026: the B2F ladder goal "... to reach the exit to Route 4" was stamped "Route 4")
    assert ex.place_of("6.0", "Talk to the man at (21,9) to learn about Route 4") == "Pewter City - Museum 1F"
    assert ex.place_of("3.22", "Talk to the man at (21,9) to learn about Route 4") == "Route 4"  # not here: named


# --- 4. a walk cut short -------------------------------------------------------------------------

def _rec(mode="battle", detail="battle_action_menu", passed=frozenset()):
    return SimpleNamespace(after=SimpleNamespace(mode=mode, mode_state=SimpleNamespace(detail=detail)), passed=passed)


def test_a_walk_cut_by_a_battle_says_to_send_it_again_and_one_stopped_by_a_message_does_not():
    end_battle, end_free = SimpleNamespace(mode="battle"), SimpleNamespace(mode="overworld")
    walk = WalkRun(0, 0, (26, 32), ended="stopped", event="mode_changed", steps=5, planned=46, records=[_rec()])
    assert _cut_short_sentence([walk], [], end_battle) == ("The walk was cut short by a battle: once it is over, send "
                                                           "the same walk_to again to go on.")
    go = GoRun(0, 0, (8, 0), ended="stopped", event="mode_changed", steps=6, planned=40, records=[_rec()])
    assert _cut_short_sentence([go], [], end_battle).endswith("send the same go_to again to go on.")
    # a trainer who saw the player, the battle starting while the text was advanced: since WP7.75 only a random wild
    # encounter gets the sentence (Luna was told it 889 times at the Pokémon Tower 6F ghost's scripted battle)
    seen = _rec("overworld", "dialog", frozenset({PASSED_TRAINER}))
    walk = WalkRun(0, 0, (45, 58), ended="stopped", event="dialog_changed", steps=21, planned=52, records=[seen])
    assert _cut_short_sentence([walk], [_rec()], end_battle) is None
    scripted = WalkRun(0, 0, (11, 16), ended="stopped", event="dialog_changed", steps=1, planned=2,
                       records=[_rec("overworld", "dialog")])
    assert _cut_short_sentence([scripted], [_rec()], end_battle, lambda: False) is None
    assert _cut_short_sentence([scripted], [_rec()], end_battle, lambda: True) is not None
    # a place's own message (a scripted stop): sent again it would stop there again
    stop = WalkRun(0, 0, (22, 4), ended="stopped", event="dialog_changed", steps=3, planned=9,
                   records=[_rec("overworld", "dialog")])
    assert _cut_short_sentence([stop], [], end_free) is None
    # arrived, crossed into another place, or a go_to that went through its exit: nothing to send again
    assert _cut_short_sentence([WalkRun(0, 0, (1, 1), ended="arrived", event="mode_changed", records=[_rec()])], [],
                               end_battle) is None
    assert _cut_short_sentence([WalkRun(0, 0, (1, 1), ended="stopped", event="map_changed", records=[_rec()])], [],
                               end_battle) is None
    go.entered = "Route 2"
    assert _cut_short_sentence([go], [], end_battle) is None
    assert _cut_short_sentence([], [], end_battle) is None


# --- 5. the move list as the screen draws it -------------------------------------------------

def test_the_move_lists_note_draws_the_grid_and_names_the_cursor():
    labels = ["TACKLE", "WATER GUN", "BUBBLE", "WITHDRAW"]
    assert move_grid_note(labels, 2) == "On screen: TACKLE | WATER GUN / BUBBLE | WITHDRAW, cursor on BUBBLE."
    assert move_grid_note(["TACKLE", "GROWL", "-", "-"], 1) == "On screen: TACKLE | GROWL / - | -, cursor on GROWL."
    assert move_grid_note(labels, 7) == "On screen: TACKLE | WATER GUN / BUBBLE | WITHDRAW."
    moves = tuple(Choice(label, "(PP 1/1)", at=(i >> 1, i & 1)) for i, label in enumerate(labels))
    menu = Menu(moves, 2, layout=GRID, note=move_grid_note(labels, 2))
    assert choice_text(menu).splitlines()[-2:] == [
        "On screen: TACKLE | WATER GUN / BUBBLE | WITHDRAW, cursor on BUBBLE.", 'Send {"choose": "TACKLE"} to pick one.']


# --- 7. a field that is not allowed, named ---------------------------------------------------

T549 = ('```json\n{\n "actions": [\n  {"count": 3, "walk_to": [10,53]}\n ],\n "goals": [\n  "Find a way around the '
        'blocked path north",\n  "Reach Viridian Forest South Entrance"\n ],\n "reasoning": "The path directly north is '
        'blocked at (11,52)."\n}\n```')
T979 = ('{\n  "actions": [\n    {\n      "button": "UP",\n      "count": 2\n    },\n    {\n      "button": "RIGHT"\n    }\n'
        '  ],\n  "continue": "I will move up and right.",\n  "reasoning": "The direct path is blocked by rocks."\n}')


def test_a_skipped_turn_names_the_field_and_where_it_was():
    # logged (T550's feedback): "Your last reply could not be used (extra_field), so nothing was pressed."
    assert skipped_turn_text("extra_field", reply=T549) == (
        'Your last reply could not be used: action 1, {"count": 3, "walk_to": [10, 53]}, has fields that are not '
        "allowed: 'count', so nothing was pressed.")
    assert skipped_turn_text("extra_field", reply=T979) == (
        "Your last reply could not be used: the reply has fields that are not allowed: 'continue', so nothing was pressed.")
    # the history and the reflection's account get the same words from the reason code
    code = skip_reason("extra_field", T549)
    assert code.startswith("extra_field:action 1, ")
    assert skipped_turn_text(code, history=True).startswith('Your reply could not be used: action 1, {"count": 3, ')
    # without the reply, or a field only a switch that is off refuses: as before
    assert skipped_turn_text("extra_field") == "Your last reply could not be used (extra_field), so nothing was pressed."
    assert field_problem('{"reasoning": "x", "actions": [], "comment": "hi"}') is None
    assert skip_reason("extra_field", None) == "extra_field"
    # the retry already named it
    with pytest.raises(InvalidReply) as error:
        parse_reply(T549, knowledge=True, pathfinder=True, rescue=True)
    assert "action 1 has fields that are not allowed: 'count'" in retry_message(error.value, knowledge=True, pathfinder=True)


# --- 8 and 9. a sign two tiles wide, and the step that opened a sign --------------------------

def test_a_sign_two_tiles_wide_is_listed_with_both_tiles():
    assert _tiles_label([(10, 5), (11, 5)]) == "(10..11,5)"
    assert _tiles_label([(4, 6), (4, 7)]) == "(4,6..7)"
    assert _tiles_label([(4, 7)]) == "(4,7)"
    assert _tiles_label([(4, 7), (6, 9)]) == "(4,7)"
    m = MapMemory("3.22", "Route 4", 108, 20)
    m.sign_tiles = {(10, 5): 0, (11, 5): 0, (18, 7): 5}
    assert m.sign_group((10, 5)) == [(10, 5), (11, 5)] == m.sign_group((11, 5))
    assert m.sign_group((18, 7)) == [(18, 7)]


def test_the_step_that_opened_a_sign_is_named_by_its_direction():
    assert [_step_word(*d) for d in ((0, -1), (0, 1), (-1, 0), (1, 0))] == ["up", "down", "left", "right"]


# --- the old words, for tests that replay older logs ------------------------------------------

def test_the_old_words_are_what_the_logs_hold():
    pairs = [
        ("Walked 5 of 46 steps toward (26,32), then a battle started (wild Zubat Lv 10). The text was advanced for "
         "you (2 boxes), and now the battle menu is open.",
         "Walked 5 of 46 steps toward (26,32), then a battle started (wild Zubat Lv 10). The text was advanced for "
         "you (2 boxes), and now the battle menu is open. The walk was cut short by a battle: once it is over, send "
         "the same walk_to again to go on."),
        ("Walked 3 steps to (20,31), then a step left you facing the sign at (20,30), and the game opened it.",
         "Walked 3 steps to (20,31), then a step up brought you face to face with the sign at (20,30), and the game "
         "opened it."),
    ]
    for old, new in pairs:
        assert wp739_old_words(new) == old


# --- On the real game -----------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True, choice_types=False)


def _act(adapter, actions):
    return adapter.act([action_from_json(x, "actions") for x in actions], auto_advance_text=True,
                       walk_around=WalkAround(2.0, 4))


@pytest.mark.rom
def test_rom_route_4s_east_is_said_to_have_no_way_from_the_west_part_t900(adapter):
    adapter.resume(FIX / "route4_turn900.state")
    o = adapter.observe()
    # logged: "Not seen yet: how far this place goes to the north, west and east." and in the notices
    # "How far this place goes to the north, west and east has not been seen."
    assert ("Not seen yet: how far this place goes to the north and west, and to the east (beyond anything a walk reaches here)."
            in o.explored_reach_text.splitlines())
    assert "How far this place goes to the north and west has not been seen." in o.untried_reach_text
    assert "Not seen yet: how far this place goes to the north, west and east." in o.explored_text.splitlines()
    assert "How far this place goes to the north, west and east has not been seen." in o.untried_text


@pytest.mark.rom
def test_rom_another_places_exits_are_judged_by_its_latest_visit_t468(adapter):
    """Turns 455 to 467 replayed from the run's start save (Pewter City Gym, an earlier game's memory)."""
    adapter.resume(FIX / "pewter_gym_turn454.state")
    pewter = adapter.explorer.maps["3.2"]
    assert (25, 5) in pewter.reach and pewter.reach_visit == 0     # the earlier game's reading: the door reached
    turns = {}
    with open(FIX / "turns_455_468.jsonl") as f:
        for line in f:
            r = json.loads(line)
            turns[r["turn"]] = r
    for t in range(455, 468):
        adapter.observe()
        r = _act(adapter, turns[t]["actions"])
        # logged after WP7.39: its words (and WP7.44's "a dialog opened with LEADER BROCK ..." stripped)
        assert wp748_old_words(wp744_old_words(wp743_old_words(r.feedback))) == turns[t]["feedback"].rstrip(), t
    o = adapter.observe()
    assert o.location == "Route 2"
    assert (25, 5) not in pewter.reach and pewter.reach_visit == pewter.visit
    # logged: "Nothing left here. In Pewter City (through the north edge at x=8..11, 10 steps from here to (10,0)
    # (north of you), then UP crosses it): the door at (25,4) has not been used."
    assert adapter.target_text == ("Nothing left here. In Pewter City (through the north edge at x=8..11, 10 steps "
                                   "from here to (10,0) (north of you), then UP crosses it): the east side has not "
                                   "been seen.")
    # the memory saved with it says which visit its reach is of
    saved = pewter.to_json()
    assert saved["reach_visit"] == pewter.visit
    assert MapMemory.from_json("3.2", saved).reach_visit == pewter.visit


@pytest.mark.rom
def test_rom_a_walk_cut_by_a_wild_battle_says_to_send_it_again_t916(adapter):
    adapter.resume(FIX / "moon1f_turn916.state")
    adapter.observe()
    r = _act(adapter, [{"walk_to": [26, 32]}])
    # logged: the same, without the last sentence
    assert r.feedback == ("Walked 5 of 46 steps toward (26,32), then a battle started (wild Zubat Lv 10). The text was "
                          "advanced for you (2 boxes), and now the battle menu is open. The walk was cut short by a "
                          "battle: once it is over, send the same walk_to again to go on.")


@pytest.mark.rom
def test_rom_the_move_list_says_how_the_screen_draws_it_t769(adapter):
    adapter.resume(FIX / "movelist_turn769.state")
    o = adapter.observe()
    # logged: the four moves and the choose line only; the model then sent UP, RIGHT, A (T768: FIGHT, DOWN, A
    # had used BUBBLE at 0 PP)
    assert o.dialog_text == ("TACKLE (PP 28/35)\nWATER GUN (PP 23/25)\nBUBBLE (PP 0/30)\nWITHDRAW (PP 40/40)\n"
                             "On screen: TACKLE | WATER GUN / BUBBLE | WITHDRAW, cursor on BUBBLE.\n"
                             'Send {"choose": "TACKLE"} to pick one.')
    r = _act(adapter, [{"button": "UP", "count": 1}, {"button": "RIGHT", "count": 1}, {"button": "A", "count": 1}])
    assert r.feedback.startswith("Pressed UP, RIGHT, A: cursor is now on WATER GUN, then chose WATER GUN")


@pytest.mark.rom
def test_rom_an_edge_crossed_again_and_again_is_counted_t1201(adapter):
    adapter.resume(FIX / "route3_turn1201.state")
    adapter.observe()
    r = _act(adapter, [{"button": "UP", "count": 2}, {"button": "RIGHT", "count": 5}])
    assert r.feedback.startswith("Moved 1 of 2 steps up, crossing into Route 4")
    # logged: no note
    assert r.blocked_note == "You have crossed the edge between Route 3 and Route 4 4 times in the last 4 turns."
    adapter.observe()
    r = _act(adapter, [{"button": "DOWN", "count": 5}])          # T1202, back over the same edge
    assert r.feedback.startswith("Moved 1 of 5 steps down, crossing into Route 3")
    assert r.blocked_note == "You have crossed the edge between Route 3 and Route 4 5 times in the last 5 turns."


@pytest.mark.rom
def test_rom_a_sign_read_on_its_other_tile_is_named_by_that_tile_t1087(adapter):
    adapter.resume(FIX / "route4_turn1087.state")
    o = adapter.observe()
    assert ('Signs read here, nearest first: (10..11,5) "Heal Your POKéMON! POKéMON CENTER"; (18,7) "MT. MOON Tunnel '
            'Entrance".') in o.explored_reach_text.splitlines()
    r = _act(adapter, [{"button": "UP", "count": 2}, {"button": "RIGHT", "count": 5}])
    assert r.feedback.startswith("Pressed UP: walked into the sign at (11,5) and read it, without moving.")
    # logged: "The sign at (10,5) showed the same text as the last 2 times you read it (...)."
    assert r.blocked_note == ('The sign at (11,5) showed the same text as the last 2 times you read it ("Heal Your '
                              'POKéMON! POKéMON...").')


@pytest.mark.rom
def test_rom_the_step_that_opened_a_sign_says_which_way_it_went_t626(adapter):
    adapter.resume(FIX / "pewter_turn626.state")
    adapter.observe()
    r = _act(adapter, [{"walk_to": [20, 31]}, {"button": "A", "count": 1}])
    # logged: "Walked 3 steps to (20,31), then a step left you facing the sign at (20,30), and the game opened it. ..."
    assert r.feedback == ("Walked 3 steps to (20,31), then a step up brought you face to face with the sign at (20,30), "
                          "and the game opened it. The text was advanced for you (2 boxes), and you can move again. "
                          "A message appeared after the walk_to, so the action you sent after it was not run.")
