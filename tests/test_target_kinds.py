"""WP7.38: another place ranks by its exits away, each kind down from a way out not used counting
``KIND_EXITS`` exits more (``_place_rank``, ``_Finder.elsewhere``, ``_Finder.left_rank``).

Met in the Gemma 4 12B run of Dec 3, 2026, 00:54 (``runs/20261203-005427_*``), in Mt. Moon. The part of
B1F the player paced has two exits, both used: the stairs (43,21) to 1F and (26,36) to a pocket of B2F
whose only way out is that ladder (74 presses out of every edge of the pocket at turn 2300 met a wall
each). "Nothing left here" was true on both. But the line went on "In Pewter City (4 exits away, ...):
the door at (25,4) has not been used." on B1F and "(5 exits away, ...)" on B2F: on 332 of the 465
prompts with a line from turns 1751 to 2400. ``elsewhere`` ranked the kind of what a place has left
before its exits away, so any way out not used, however far, came before 1F, 1 and 2 exits away, whose
west and south sides had not been seen. Followed from the turn-2350 save, those sides lead to 1F's
stairs (5,6), seen for the first time, to a part of B1F not seen before, and from there to the stairs
(25,21) of B2F that no walk from the pocket reached. The first exit of the walk was the same either way
(back up to 1F); what changed is the place and the reason the line gives.

Fixtures ``tests/fixtures/target/gemma12_moon_turn2300.state`` (B2F, in the pocket at (32,29)) and
``gemma12_moon_turn2350.state`` (B1F at (41,30)), with their ``.adapter.json``, are the run's
checkpoints; ``gemma12_moon_turns_2301_2350.json`` is what the run logged on turns 2301 to 2350.

On that walk, on B2F, two fossils at (13,7) and (14,7) close the only way to B2F's stairs (5,10); off
their screen the planner did not know them, and the line named those stairs and the ground before them
on 4 walks that each ended "what stands at (13,7) is in the way". The exploration memory's readings now
close the template tile of every object off the screen whose movement type never takes it off its tile
(``pathfind.Body.still``, ``explore.WayReader``). Fixture ``gemma12_moon_walk_fossils.state`` (and
``.adapter.json``) is a save of that walk on B2F at (12,25), the fossils off the screen.

Without the ROM: the rank on made-up places and the real sidecar's memory. With the ROM (marked
``rom``): the lines on both saves, the run's turns 2301 to 2350 replayed, the walk up to 1F, and the
line beside the fossils.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround
from harness.core.reply import action_from_json
from harness.gen3.explore import KIND_EXITS, Exit, Explorer, MapMemory, SIDES, _Finder, _Held, _place_rank
from tests.test_target import _place, _Reach, _target
from tests.test_target_rank import ROOM, _place_with_door
from tests.test_parts import wp743_old_words
from tests.test_wp739 import wp739_old_words

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "target"


def test_a_side_not_seen_comes_first_when_enough_exits_nearer():
    assert KIND_EXITS == 2
    way_out = _place_rank(1, 4)
    assert _place_rank(2, 1) < way_out             # 3 exits nearer: B1F's 1F against Pewter City
    assert _place_rank(2, 2) < way_out             # 2 nearer: a tie, the nearer place wins (Dec 5, 2026)
    assert _place_rank(1, 4) < _place_rank(2, 4)   # the same exits: the kind first, as before
    assert _place_rank(3, 1) > way_out and _place_rank(3, 1) < _place_rank(1, 6)   # ground: 5 nearer


# --- made-up places ----------------------------------------------------------------------------------

def _floor(ex: Explorer, key: str, name: str) -> MapMemory:
    """A cave floor 20 x 15 (no map connects on any side) walked and reached whole, of which the planner
    reached every tile and only the west half (x0..9) was on screen: the east side has not been seen."""
    o = ex.maps[key] = MapMemory(key, name, 20, 15)
    o.reach = {(x, y) for x in range(20) for y in range(15)}
    o.seen = o.stood = {(x, y) for x in range(10) for y in range(15)}
    o.closed = set(SIDES)
    return o


def _cave(town_exits: int) -> Explorer:
    """The room (1.2) with nothing left; its mat (2,3) leads to 1F (1.1), whose east side has not been
    seen; from 1F a chain of places leads to Town, ``town_exits`` exits from the room, with a door not
    used. Town was visited last, so among equals it would come first."""
    ex = Explorer()
    room = _place(ex, "1.2", "Cave - B1F", ROOM)
    room.stood = {(x, y) for x in range(1, 5) for y in range(1, 4)}
    room.exits = {(2, 3): Exit("mat", "down", True, "Cave - 1F", None, "1.1")}
    upper = _floor(ex, "1.1", "Cave - 1F")
    upper.visit = 2
    chain = [("1.1", upper)]
    for i in range(town_exits - 2):
        k = f"9.{i}"
        chain.append((k, _place_with_door(ex, k, f"Path {i}", visit=1)))
        chain[-1][1].exits = {}
    town = _place_with_door(ex, "3.2", "Town", visit=3)
    chain.append(("3.2", town))
    for (_, a), (k, b) in zip(chain, chain[1:]):
        a.exits[(19, 14)] = Exit("mat", "down", True, b.name, None, k)
    return ex


def test_a_floor_one_exit_away_with_a_side_comes_before_a_door_four_exits_away():
    ex = _cave(town_exits=4)
    t = _target(ex, "1.2", ROOM, (1, 1))
    # Before WP7.38: "Nothing left here. In Town (4 exits away, ...): the door at (5,5) has not been used."
    assert t.text.startswith("Nothing left here. In Cave - 1F (through the exit mat at (2,3)")
    assert t.text.endswith("the east side has not been seen.")


def test_a_door_only_two_exits_further_loses_the_tie():
    # Until Dec 5, 2026 the kind broke a tie and the door came first; now the nearer place does.
    ex = _cave(town_exits=3)
    t = _target(ex, "1.2", ROOM, (1, 1))
    assert t.text.startswith("Nothing left here. In Cave - 1F (")


def test_a_held_place_yields_at_once_to_one_that_now_ranks_better():
    ex = _cave(town_exits=4)
    ex.held["1.2"] = _Held(4, "3.2", (2, 3), ex.acts, last=ex.acts, near=2, walk=2)   # held by the old rule
    ex.acts += 1
    t = _target(ex, "1.2", ROOM, (1, 1))
    assert t.text.startswith("Nothing left here. In Cave - 1F (") and ex.held["1.2"].ident == "1.1"


# --- the real memory -------------------------------------------------------------------------------

def _memory(turn: int) -> Explorer:
    ex = Explorer()
    ex.merge_json(json.loads((FIX / f"gemma12_moon_turn{turn}.state.adapter.json").read_text())["exploration"])
    return ex


def test_the_real_memory_ranks_1f_before_pewter_city_from_both_floors():
    ex = _memory(2300)
    b2f = ex.maps["1.3"]
    f = _Finder(ex, b2f, 32, 29, _Reach(b2f.reach, (32, 29)))
    assert f._left_in(ex.maps["1.1"], *_guide(ex, "1.3"))[1] == "the west side has not been seen"
    assert f.left_rank("1.1") == (2 + KIND_EXITS, 2, 2)       # side, 2 exits away (score, exits, kind)
    assert f.left_rank("3.2") == (5, 5, 1)                    # Pewter City's door, 5 exits away
    assert f.left_rank("1.2") is None and f.left_rank("1.3") is None    # B1F has nothing a walk reached
    ex = _memory(2350)
    b1f = ex.maps["1.2"]
    f = _Finder(ex, b1f, 41, 30, _Reach(b1f.reach, (41, 30)))
    assert f.left_rank("1.1") < f.left_rank("3.2") == (4, 4, 1)
    # Pewter City had been held from B1F since act 2318 by the old rule.
    assert ex.held["1.2"].cls == 4 and ex.held["1.2"].ident == "3.2"


def _guide(ex: Explorer, here: str):
    from harness.gen3.places import PlaceGuide
    guide = PlaceGuide(ex)
    return guide, guide.hops_from(here)


# --- the real game ------------------------------------------------------------------------------------

B2F = ("Nothing left here. In Mt. Moon - 1F (2 exits away, first through the stairs or entrance at (17,31), 16 steps from "
       "here to (18,31) (west of you), then step LEFT onto it): the west side has not been seen.")
B1F = ("Nothing left here. In Mt. Moon - 1F (through the stairs or entrance at (43,21), 10 steps from here to (43,22) "
       "(north of you), then step UP onto it): the west side has not been seen.")


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


@pytest.mark.rom
def test_rom_the_lines_on_the_saves_name_1f(adapter):
    adapter.resume(FIX / "gemma12_moon_turn2300.state")
    assert adapter.observe().location == "Mt. Moon - B2F"
    assert adapter.target_text == B2F       # before WP7.38: "... In Pewter City (5 exits away, ..."
    adapter.resume(FIX / "gemma12_moon_turn2350.state")
    assert adapter.observe().location == "Mt. Moon - B1F"
    assert adapter.target_text == B1F       # before WP7.38: "... In Pewter City (4 exits away, ..."


@pytest.mark.rom
def test_rom_turns_2301_to_2350_name_1f_where_pewter_city_was_logged(adapter):
    turns = json.loads((FIX / "gemma12_moon_turns_2301_2350.json").read_text())["turns"]
    adapter.resume(FIX / "gemma12_moon_turn2300.state")
    lines = {}
    for rec in turns:
        o = adapter.observe()
        assert o.location == rec["location"], rec["turn"]
        lines[rec["turn"]] = adapter.target_text
        if rec["skipped"] or not rec["actions"]:
            continue
        r = adapter.act([action_from_json(x, "actions") for x in rec["actions"]], auto_advance_text=True,
                        walk_around=WalkAround(2.0, 4))
        assert wp739_old_words(wp743_old_words(r.feedback)) == rec["feedback"], rec["turn"]   # WP7.39, 7.43 words
    logged = {r["turn"]: r["target_text"] for r in turns}
    assert [t for t in lines if lines[t]] == [t for t in logged if logged[t]]
    pewter = [t for t in logged if logged[t] and "In Pewter City (" in logged[t]]
    assert len(pewter) == 37
    assert all(lines[t].startswith("Nothing left here. In Mt. Moon - 1F (") and
               lines[t].endswith("the west side has not been seen.") for t in pewter)
    # 1F's own lines are as logged but for their steps: 2 more since the still objects (WP7.38).
    rest = [t for t in logged if logged[t] and t not in pewter]
    assert len(rest) == 4 and all(_steps_out(lines[t]) == _steps_out(logged[t]) for t in rest)


def _steps_out(line: str) -> str:
    return re.sub(r"\d+ steps from here|, though only \d+ tiles away", "", line)


@pytest.mark.rom
def test_rom_from_b1f_the_walk_the_line_names_reaches_1f_and_its_west_side(adapter):
    adapter.resume(FIX / "gemma12_moon_turn2350.state")
    for _ in range(6):                     # the walk meets wild Pokémon on the way: run from them
        o = adapter.observe()
        if o.location == "Mt. Moon - 1F":
            break
        item = {"choose": "RUN"} if o.episode else {"walk_to": [43, 22]}
        adapter.act([action_from_json(item, "actions"), action_from_json({"button": "UP", "count": 1}, "actions")]
                    if not o.episode else [action_from_json(item, "actions")], auto_advance_text=True)
    assert o.location == "Mt. Moon - 1F"
    # 44 steps before WP7.38's still objects: the walk itself, keeping off them, walks 46.
    assert adapter.target_text.startswith("The west side of this place has not been seen: (12,15), 46 steps")


# --- objects that never leave their tile (WP7.38, ``pathfind.Body.still``) -----------------------------

FOSSILS = ("Nothing left here. In Mt. Moon - 1F (2 exits away, first through the stairs or entrance at (25,21), 88 steps from "
           "here to (26,21) (east of you, though only 18 tiles away), then step LEFT onto it): the south side has "
           "not been seen.")


def test_only_objects_that_walk_off_their_tile_are_moving():
    from harness.gen3.pathfind import MOVING_TYPES
    assert {0x00, 0x01, 0x07, 0x08, 0x09, 0x0A, 0x40, 0x4C} & MOVING_TYPES == set()   # none, look, face, in place
    assert {0x02, 0x06, 0x19, 0x34, 0x35, 0x3E, 0x50} <= MOVING_TYPES                  # wander, walk, copy


@pytest.mark.rom
def test_rom_on_b2f_the_line_names_nothing_past_the_fossils(adapter):
    """``gemma12_moon_walk_fossils.state``: a save made on a walk that followed only the line from the
    turn-2350 save (B1F, 1F's west side, 1F's stairs (5,6), B1F's west part and its stairs (22,18) down to
    B2F's (25,21)), with the player at (12,25) and the fossils at (13,7) and (14,7) off the screen."""
    adapter.resume(FIX / "gemma12_moon_walk_fossils.state")
    o = adapter.observe()
    assert o.location == "Mt. Moon - B2F"
    # Before: "A way out of here you have not used: the stairs or entrance (5,10), 33 steps from here to
    # (4,10) (north-west of you), then step RIGHT onto it."
    assert adapter.target_text == FOSSILS
    # Since WP7.43 B2F is spoken of as parts; until WP7.55 the fossils closed no part off (class d) and (5,10)
    # was "in the middle part" with the player; now the fossils standing close it into a part of its own.
    assert "stairs or entrance (5,10), in the north-west part: not used yet; no way found from here" in o.explored_reach_text
    assert "no way you have used reaches the north-west part" in o.explored_reach_text
    r = adapter.act([action_from_json({"walk_to": [4, 10]}, "actions")], auto_advance_text=True)
    # WP7.66: either fossil gone opens the way, and both are named
    assert r.feedback == ("Walked 14 of 33 steps toward (4,10), then no way on was found from (13,12): the way opens "
                          "if any one of these is gone: a fossil is on (13,7); a fossil is on (14,7).")
    adapter.observe()
    assert adapter.target_text.startswith("Nothing left here. In Mt. Moon - 1F (2 exits away")
