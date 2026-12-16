"""WP7.19: stops that hold, what lies past them, the door count that names both ends, and the other
place with a way out first.

Met in the Gemma 4 12B run of Nov 29, 2026, 23:13, turns 201 to 500 (fixture in tests/fixtures/stops/):

1. Entering the Viridian Mart the feedback said "You have gone through this door 3 times in the last 12
   turns; it leads to Viridian City and back.", the city just left, read as where the door leads.
2. The old man's "I absolutely forbid you from going through here!" at (22,11) stopped the walks of
   turns 368, 418 and 424, while the lists kept offering the old man at (34,11) and the sign at (32,10)
   with step counts, and the stop lapsed after 30 acts.
3. Inside the Mart the "Nothing left here" line named rooms further away.

Without the ROM: on made-up maps with the real planner (``pathfind.Distances`` over ``TextTerrain``).
With the ROM (marked ``rom``): from the run's turn 450 checkpoint, the Mart door both ways, and the
old man stopping two walks north, then the lists and the target.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkTo
from harness.gen3.explore import FIRM_STOP_TIMES, STOP_ACTS, Exit, Explorer, MapMemory, Person, StopInfo
from harness.gen3.pathfind import Distances
from tests.test_pathfind import TextTerrain
from tests.test_target import ROOM, _place, _target

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "stops"
MSG = "No way through here!"

# A wall with one gap at (4,3); the player below, an old man above.
GATE = TextTerrain(["#########",
                    "#.......#",
                    "#.......#",
                    "####.####",
                    "#.......#",
                    "#.......#",
                    "#########"])


def _gate(terrain=GATE) -> tuple[Explorer, MapMemory]:
    ex = Explorer()
    m = _place(ex, "3.1", "City", terrain)
    m.people[1] = Person("old man", "person", 6, 1)
    return ex, m


def _stop(ex: Explorer, at=(4, 3), text=MSG) -> None:
    """One act: a step up onto ``at`` starts a message, and the game walks the player back down."""
    ex.begin_act()
    below = (at[0], at[1] + 1)
    ex.update("3.1", "City", *below, None, None, None)
    ex.update("3.1", "City", *at, None, None, "up", dialog=True, text=text)
    ex.update("3.1", "City", *below, None, None, None)


def _ways(terrain, at):
    return Distances(terrain, at, 3)


# --- what a stop keeps, and when it holds ----------------------------------------------------------

def test_a_stop_keeps_its_message_and_counts_the_same_message_in_a_row():
    ex, m = _gate()
    _stop(ex)
    assert m.stops == {(4, 3): 1} and m.stop_info[(4, 3)] == StopInfo(MSG, 1)
    _stop(ex)
    assert m.stops == {(4, 3): 2} and m.stop_info[(4, 3)].times == 2
    _stop(ex, text="Something else entirely.")                  # another message: counted anew
    assert m.stop_info[(4, 3)].text == "Something else entirely." and m.stop_info[(4, 3)].times == 1


def test_a_stop_met_twice_does_not_lapse_and_one_met_once_does():
    ex, m = _gate()
    _stop(ex)
    ex.acts += STOP_ACTS
    assert ex.active_stops("3.1") == []                          # once: lapsed after STOP_ACTS
    _stop(ex)
    assert m.stop_info[(4, 3)].times == FIRM_STOP_TIMES == 2
    ex.acts += 10 * STOP_ACTS
    assert ex.active_stops("3.1") == [(4, 3)]                    # twice with the same words: holds


def test_a_change_of_story_clears_the_stops_and_standing_free_on_it_too():
    ex, m = _gate()
    ex.update("3.1", "City", 4, 5, None, None, None, story=frozenset({"flags:10"}))
    _stop(ex)
    _stop(ex)
    ex.update("3.1", "City", 4, 4, None, None, None, story=frozenset({"flags:10"}))
    assert ex.active_stops("3.1") == [(4, 3)]                    # the same story: kept
    ex.update("3.1", "City", 4, 4, None, None, None, story=None)  # a lag frame says nothing
    assert ex.active_stops("3.1") == [(4, 3)]
    ex.update("3.1", "City", 4, 4, None, None, None, story=frozenset({"flags:11"}))
    assert m.stops == {} and m.stop_info == {}                   # an item, a trainer, a scene: forgotten
    _stop(ex)
    _stop(ex)
    ex.update("3.1", "City", 4, 3, None, None, "up")             # the step is free now
    assert m.stops == {} and m.stop_info == {}


def test_stops_are_saved_with_their_message_and_an_older_memory_loads():
    ex, m = _gate()
    _stop(ex)
    _stop(ex)
    ex.target("3.1", 4, 5, _ways(GATE, (4, 5)))                  # records what lies past it
    data = json.loads(json.dumps(ex.to_json()))
    assert data["maps"]["3.1"]["stops"] == [[4, 3, 2]]
    back = Explorer()
    back.merge_json(data)
    info = back.maps["3.1"].stop_info[(4, 3)]
    assert (info.text, info.times) == (MSG, 2) and info.behind == m.stop_info[(4, 3)].behind and info.behind
    del data["maps"]["3.1"]["stop_info"]                          # before WP7.19
    old = Explorer()
    old.merge_json(data)
    assert old.maps["3.1"].stops == {(4, 3): 2} and old.maps["3.1"].stop_info == {}
    old.acts = 2 + STOP_ACTS
    assert old.active_stops("3.1") == []                          # met once as far as it knows


# --- what lies past a stop -------------------------------------------------------------------------

def test_what_only_a_walk_over_a_stop_reaches_is_not_offered():
    ex, m = _gate()
    m.sign_tiles[(2, 0)] = 7                                        # a sign on the north wall
    ways = _ways(GATE, (4, 5))
    assert "The old man at (6,1)" in ex.untried_text("3.1", 4, 5, ways)
    _stop(ex)
    _stop(ex)
    ex.acts += 40
    ways = _ways(GATE, (4, 5))
    text = ex.text("3.1", 4, 5, ways)
    assert ('old man (6,1) not talked to yet, the way there was stopped at (4,3) by "No way through here!" '
            '(2 times, last 41 turns ago)') in text
    untried = ex.untried_text("3.1", 4, 5, ways)
    assert "(6,1)" not in untried and "(2,0)" not in untried
    assert ('The way to 1 person and 1 sign not tried yet was stopped at (4,3) by "No way through here!" '
            '(2 times, last 41 turns ago).') in untried
    t = ex.target("3.1", 4, 5, ways)
    assert t is None or t.tile[1] > 3                               # nothing north of the gap


def test_a_walk_around_the_stop_is_used_and_nothing_is_said():
    two = TextTerrain(["#############",
                       "#...........#",
                       "#...........#",
                       "####.######.#",
                       "#...........#",
                       "#...........#",
                       "#############"])
    ex, m = _gate(two)
    _stop(ex)
    _stop(ex)
    ways = _ways(two, (4, 5))
    assert ways.way((6, 1)) is not None                             # over the stop, or round
    untried = ex.untried_text("3.1", 4, 5, ways)
    assert "The old man at (6,1) has not been talked to." in untried and "stopped" not in untried
    assert "stopped" not in ex.text("3.1", 4, 5, ways)


def test_the_tile_where_someone_was_last_seen_closes_the_way_round_a_stop():
    """Viridian City: the old man lies at (21,11) beside his stop at (22,11). From far off he is no body
    to the planner, which then walked through him."""
    wide = TextTerrain(["#########",
                        "#.......#",
                        "#.......#",
                        "###..####",
                        "#.......#",
                        "#.......#",
                        "#########"])
    ex, m = _gate(wide)
    m.people[2] = Person("old man lying down", "person", 3, 3, talked=True)
    _stop(ex)
    _stop(ex)
    ways = _ways(wide, (6, 5))
    assert ways.way((6, 1)) is not None
    assert "the way there was stopped at (4,3)" in ex.text("3.1", 6, 5, ways)


def test_what_was_found_past_a_stop_is_kept_until_the_player_gets_there():
    ex, m = _gate()
    _stop(ex)
    _stop(ex)
    ex.text("3.1", 4, 5, _ways(GATE, (4, 5)))
    behind = set(m.stop_info[(4, 3)].behind)
    assert (6, 2) in behind and (4, 4) not in behind
    round_ = TextTerrain(["#########",
                          "#.......#",
                          "#.......#",
                          "####.##.#",
                          "#.......#",
                          "#.......#",
                          "#########"])
    ex.text("3.1", 4, 5, _ways(round_, (4, 5)))                     # a planner that sees a way round
    assert m.stop_info[(4, 3)].behind == behind                     # what was found stays
    ex.update("3.1", "City", 6, 2, None, None, None)                # the player stands past it
    assert m.stop_info[(4, 3)].behind == set()


def test_another_place_leaves_out_what_lies_past_its_stops():
    ex, m = _gate()
    room = _place(ex, "4.1", "City - House", ROOM)
    room.stood = {(x, y) for x in range(1, 5) for y in range(1, 4)}
    room.exits = {(2, 3): Exit("mat", "down", True, "City", None, "3.1")}
    m.exits = {(4, 5): Exit("edge", "down", came_from="City - House", came_key="4.1")}
    m.stood = {(x, y) for x in range(1, 8) for y in (4, 5)}
    m.reach = set(_ways(GATE, (4, 5)).tiles)
    elsewhere = ex.untried_text("4.1", 1, 1)
    assert "1 person not talked to" in elsewhere
    _stop(ex)
    _stop(ex)
    ex.text("3.1", 4, 5, _ways(GATE, (4, 5)))
    assert "person" not in ex.untried_text("4.1", 1, 1)
    assert "City (none)" in ex.text("4.1", 1, 1)


# --- the other place with a way out ----------------------------------------------------------------

def test_nothing_left_here_prefers_a_place_with_a_way_out_not_used():
    ex = Explorer()
    room = _place(ex, "4.1", "Town - House", ROOM)
    room.stood = {(x, y) for x in range(1, 5) for y in range(1, 4)}
    room.exits = {(2, 3): Exit("mat", "down", True, "Town", None, "3.0")}
    town = ex.maps["3.0"] = MapMemory("3.0", "Town", 20, 15)
    town.seen = {(x, y) for x in range(20) for y in range(5, 15)}
    town.reach = {(x, y) for x in range(20) for y in range(15)}      # the planner's walks reach the north too
    town.stood = set(town.seen)
    town.rim = {(x, 15) for x in range(20)} | {(x, y) for x in (-1, 20) for y in range(15)}
    town.exits = {(19, 10): Exit("edge", "right", True, "Cave", None, "5.5")}
    cave = ex.maps["5.5"] = MapMemory("5.5", "Cave", 10, 10)
    cave.seen = cave.reach = cave.stood = {(x, y) for x in range(10) for y in range(10)}
    cave.rim = {(x, y) for x in range(-1, 11) for y in (-1, 10)} | {(x, y) for x in (-1, 10) for y in range(10)}
    cave.exits = {(0, 5): Exit("edge", "left", came_from="Town", came_key="3.0"), (5, 0): Exit("edge", "up")}
    t = _target(ex, "4.1", ROOM, (1, 1))
    assert t.text == ("Nothing left here. In Cave (2 exits away, first through the exit mat at (2,3), 3 steps "
                      "from here (south of you), then press DOWN; walk_to goes through): the north edge at x=5 has not been used.")
    cave.exits[(5, 0)].used = True                                  # used: the town's north side is next
    del ex.held["4.1"]
    assert _target(ex, "4.1", ROOM, (1, 1)).text.startswith("Nothing left here. In Town (through the exit mat")
    cave.exits[(9, 5)] = Exit("edge", "right")                       # a new way out seen there beats the held side
    assert _target(ex, "4.1", ROOM, (1, 1)).text.endswith("In Cave (2 exits away, first through the exit mat at "
                                                          "(2,3), 3 steps from here (south of you), then press DOWN; "
                                                          "walk_to goes through): "
                                                          "the east edge "
                                                          "at y=5 has not been used.")


# --- the real game ---------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _viridian(bridge):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge)
    a.resume(FIX / "viridian_turn450.state")
    m = a.explorer.maps["3.1"]
    m.stops.clear()                                                 # the run's stop of act 423: start afresh
    m.stop_info.clear()
    o = a.observe()
    assert (o.location, o.facts["x"], o.facts["y"]) == ("Viridian City", 36, 20)
    return a, m


@pytest.mark.rom
def test_rom_the_mart_door_count_names_both_ends_either_way(bridge):
    a, _ = _viridian(bridge)
    notes = [a.act([Press(b)], auto_advance_text=True).blocked_note
             for b in (Button.UP, Button.DOWN, Button.UP, Button.DOWN)]
    assert notes == [
        "You have gone through the door between Viridian City and Viridian City - Mart 4 times in the last 20 turns.",
        "You have gone through the door between Viridian City and Viridian City - Mart 4 times in the last 14 turns.",
        "You have gone through the door between Viridian City and Viridian City - Mart 5 times in the last 15 turns.",
        "You have gone through the door between Viridian City and Viridian City - Mart 6 times in the last 16 turns.",
    ]


@pytest.mark.rom
def test_rom_the_old_man_stops_two_walks_north_and_nothing_past_him_is_offered(bridge):
    a, m = _viridian(bridge)
    o = a.observe()
    # Logged at turn 451 as 41 steps (the count to his tile). Since WP7.38 his tile is closed (a still
    # object), so the count is to the tile beside him: 40. A walk_to (34,11) plans 41, going around
    # a person not yet loaded, which the counts do not do.
    assert "The old man at (34,11) (40 steps from here)" in o.untried_reach_text
    for _ in range(2):
        r = a.act([WalkTo(32, 10)], auto_advance_text=True)
        assert r.seen_text == ("I absolutely forbid you from\ngoing through here!", "This is private property!")
        o = a.observe()
        assert (o.facts["x"], o.facts["y"]) == (22, 12)                               # walked back down
    info = m.stop_info[(22, 11)]
    assert (info.text, info.times) == ("I absolutely forbid you from going through here!", 2)
    said = 'the way there was stopped at (22,11) by "I absolutely forbid you from going through here!" (2 times, last 1 turn ago)'
    assert f"old man (34,11) not talked to yet, {said}" in o.explored_reach_text
    assert "(34,11)" not in o.untried_reach_text and "(32,10)" not in o.untried_reach_text
    assert ("The way to 1 person and 1 sign not tried yet was stopped at (22,11) by \"I absolutely forbid you "
            "from going through here!\" (2 times, last 1 turn ago).") in o.untried_reach_text
    assert a.last_target.tile not in info.behind and a.last_target.tile[1] > 11
    assert {(33, 11), (34, 10), (35, 11), (32, 11)} <= info.behind
    # 100 turns on and from the east of the city, where the planner sees a way round through the
    # north-west (an item ball and a tree it does not see close it): still not offered.
    a.explorer.acts += 100
    a.act([WalkTo(36, 20)], auto_advance_text=True)
    o = a.observe()
    assert (o.facts["x"], o.facts["y"]) == (36, 20)
    assert "the way there was stopped at (22,11)" in o.explored_reach_text
    assert "(34,11)" not in o.untried_reach_text and a.last_target.tile not in info.behind
    # From the Mart, the city's people past the stop are not counted.
    a.act([Press(Button.UP)], auto_advance_text=True)
    o = a.observe()
    assert o.location == "Viridian City - Mart"
    # the old man is the one person not talked to; the north side past him is not named (the app's first game,
    # item 5: what is left is said, but only what a seen and reached tile brings into view)
    assert "Other places you have been, latest first, with the exits seen there but not used yet: Viridian City " \
           "(none; west side not seen); " in o.explored_reach_text
