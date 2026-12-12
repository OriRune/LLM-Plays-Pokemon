"""WP7.24: no side past an edge where no map connects, a held side or place that yields to a better
one, no ground in another room, and no target line while the player is not free to walk
(``Explorer.target``, ``Explorer.text``, ``Gen3Adapter.observe``).

Met in the Qwen 3.6 35B-A3B run of Nov 30, 2026, 09:37 (``runs/20261130-093757_*``, the third run of its
chain; fixtures ``tests/fixtures/target/qwen36_turn350`` and ``qwen36_turn466``, its checkpoints, and
``qwen36_turns_351_387_467_478.json``, what it logged on those turns):

1. Turns 476 to 478, in the Viridian Pokémon Center (15 tiles wide, seen from x=7: the window was
   x0..14, the whole width): "The east side of this place has not been seen: (8,8)" and "Not seen yet:
   how far this place goes to the west and east", also on the nurse's YES/NO (477). The tiles past the
   east edge had never been on screen, and the floor reaches the edge, so they counted as ground where
   the place might lead on. Now a side where no map connects (``gMapConnectionFlags``) is known once
   its last row or column was on screen, and nothing past it counts.
2. From Oak's lab and the house: "Nothing left here. In Rival's House (...): ground not walked near
   (1,8)" (19 turns) and "In your house 2F ...: near (4,2)" (4), while Route 1's north had not been
   seen. Route 1 ranked behind places nearer with ground only, and the class-4 target held (Rival's
   House since act 298) yielded only to a place with a way out.
3. Route 1, turns 340 to 379: "The east side ... (16,8)" (7 tiles of the top-right corner, nothing past
   the edge) held from the run before, while the north (101 tiles and the way on) ranks first.

Without the ROM: each rule on made-up maps and on the turn-350 memory. With the ROM (marked ``rom``):
the run's turns 351 to 387 and 467 to 478 replayed through ``act``: the game goes as logged.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround
from harness.core.reply import action_from_json
from harness.gen3.explore import SIDES, Exit, Explorer, MapMemory
from harness.gen3.pathfind import Distances
from harness.gen3.tilemap import TileMap
from tests.test_pathfind import TextTerrain
from tests.test_target import _place, _Reach, _target
from tests.test_wp739 import wp739_old_words

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "target"


# --- 1: a room seen from wall to wall ------------------------------------------------------------

ROOM = TextTerrain(["#" * 15] + ["." * 15] * 8 + ["#" * 15])     # the floor reaches both side edges


def _room_window(closed=frozenset(SIDES)) -> TileMap:
    """The screen in a room 15 x 10 with the player at (7,8): x0..14 (the whole width), y3..13."""
    rows = []
    for y in range(3, 14):
        rows.append("".join("@" if (x, y) == (7, 8) else (ROOM.rows[y][x] if y < 10 else "#") for x in range(15)))
    return TileMap(map_id=(1, 1), left=0, top=3, rows=tuple(rows), player=(7, 8), facing="up", under=".",
                   closed=closed)


def test_past_the_edge_of_a_closed_side_is_not_the_next_place():
    """A room's wall column was "blocked in the next place" in "Next to you" until Dec 1, 2026."""
    import dataclasses
    for closed, side in ((frozenset(SIDES), False), (frozenset(SIDES) - {"left"}, True)):
        room = dataclasses.replace(_room_window(closed), size=(15, 10))
        assert room.past_edge(-1, 8) is side
        assert room.past_edge(15, 8) is False and room.past_edge(7, 10) is False and room.past_edge(7, 8) is False


def test_a_room_seen_from_wall_to_wall_has_no_west_or_east_left():
    ex = Explorer()
    ex.update("1.1", "Center", 7, 8, _room_window(), (15, 10), None)
    ways = Distances(ROOM, (7, 8), 3)
    text = ex.text("1.1", 7, 8, ways)
    assert "Not seen yet: how far this place goes to the north." in text
    t = ex.target("1.1", 7, 8, ways)
    assert t.kind == "side" and t.text.startswith("The north side") and t.tile[1] < 8
    assert ex.maps["1.1"].closed == set(SIDES) and ex.maps["1.1"].indoors
    # Not read (a tile map made by hand before WP7.24): the tiles past the edges count, as before.
    ex = Explorer()
    ex.update("1.1", "Center", 7, 8, _room_window(frozenset()), (15, 10), None)
    assert "Not seen yet: how far this place goes to the north, west and east." in ex.text("1.1", 7, 8, ways)


def test_the_sides_where_no_map_connects_are_saved_and_merged():
    ex = Explorer()
    ex.update("1.1", "Center", 7, 8, _room_window(), (15, 10), None)
    data = ex.to_json()
    assert data["maps"]["1.1"]["closed"] == ["down", "left", "right", "up"]
    back = Explorer()
    back.merge_json(data)
    assert back.maps["1.1"].closed == set(SIDES)
    del data["maps"]["1.1"]["closed"]                     # a memory saved before WP7.24
    old = Explorer()
    old.merge_json(data)
    assert old.maps["1.1"].closed == set() and not old.maps["1.1"].indoors


# --- 2: another place with more left comes first; no ground in another room ----------------------

HALL = TextTerrain(["######",
                    "#@...#",
                    "#....#",
                    "#.X.X#",
                    "######"])


def _lab(route_side: bool = True, yard_indoors: bool = False) -> Explorer:
    """A hall with two mats: to a yard (1 exit) with ground not walked, and to a town (1 exit) that
    leads by its north edge to a route (2 exits) whose north side was never seen (``route_side``)."""
    ex = Explorer()
    hall = _place(ex, "4.3", "Lab", HALL)
    hall.stood = {(x, y) for x in range(1, 5) for y in range(1, 4)}
    hall.closed = set(SIDES)
    hall.exits = {(2, 3): Exit("mat", "down", True, "Town", None, "3.0"),
                  (4, 3): Exit("mat", "down", True, "Yard", None, "4.2")}
    town = ex.maps["3.0"] = MapMemory("3.0", "Town", 20, 15)
    town.seen = town.reach = town.stood = {(x, y) for x in range(20) for y in range(15)}
    town.rim = {(x, y) for x in range(-1, 21) for y in (-1, 15)} | {(x, y) for x in (-1, 20) for y in range(15)}
    town.exits = {(5, 0): Exit("edge", "up", True, "Route", None, "3.19")}
    town.visit = 1
    route = ex.maps["3.19"] = MapMemory("3.19", "Route", 20, 40)
    route.seen = {(x, y) for x in range(20) for y in range(10 if route_side else 0, 40)}
    route.reach = {(x, y) for x in range(20) for y in range(40)}     # the planner's walks reach the north too
    route.stood = set(route.seen)
    route.rim = {(x, y) for x in (-1, 20) for y in range(40)} | {(x, 40) for x in range(20)}
    if not route_side:
        route.rim |= {(x, -1) for x in range(20)}
    route.exits = {(5, 39): Exit("edge", "down", False, None, "Town", None, came_key="3.0")}
    route.visit = 2
    yard = ex.maps["4.2"] = MapMemory("4.2", "Yard", 20, 15)
    yard.seen = yard.reach = {(x, y) for x in range(20) for y in range(15)}
    yard.rim = set(town.rim)
    yard.stood = {(1, 1)}
    yard.visit = 3                    # the latest visited: it came first among places 1 exit away
    if yard_indoors:
        yard.closed = set(SIDES)
    return ex


def test_a_place_with_a_side_not_seen_comes_before_a_nearer_place_with_ground_only():
    ex = _lab()
    t = _target(ex, "4.3", HALL, (1, 1))
    assert t.text.startswith("Nothing left here. In Route (2 exits away, first through the exit mat at (2,3)")
    assert t.text.endswith("the north side has not been seen.")
    ex = _lab(route_side=False)       # the route has nothing left: the yard's ground, as before
    assert _target(ex, "4.3", HALL, (1, 1)).text.endswith("ground not walked near (4,1).")


def test_ground_in_another_room_is_not_offered():
    ex = _lab(route_side=False, yard_indoors=True)
    assert _target(ex, "4.3", HALL, (1, 1)) is None


def test_a_held_place_yields_to_one_with_more_left():
    ex = _lab(route_side=False)
    assert "In Yard" in _target(ex, "4.3", HALL, (1, 1)).text
    route = ex.maps["3.19"]                               # the route's north turns out not seen after all
    route.seen -= {(x, y) for x in range(20) for y in range(10)}
    route.rim -= {(x, -1) for x in range(20)}
    ex.acts += 1
    t = _target(ex, "4.3", HALL, (1, 1))
    assert t.text.startswith("Nothing left here. In Route") and ex.held["4.3"].ident == "3.19"


# --- 3: a held side yields to a side that may lead on ---------------------------------------------

FIELD = TextTerrain(["." * 30] * 20)


def test_a_held_side_that_leads_nowhere_yields_to_one_that_may_lead_on():
    ex = Explorer()
    # WP7.31: half the north seen past its edge (x 0..14), not most of it (with x 0..24 it is a part of a
    # side seen, named after every other class: tests/test_target_corners.py).
    m = _place(ex, "2.2", "Field", FIELD, seen={(x, y) for x in range(30) for y in range(8, 20)} |
               {(x, y) for x in range(15) for y in range(8)})
    m.rim = {(x, 20) for x in range(30)} | {(x, y) for x in (-1, 30) for y in range(20)} | \
            {(x, -1) for x in range(15)}
    t = _target(ex, "2.2", FIELD, (15, 15))
    assert t.text.startswith("The north side")           # the tiles past the edge at x 15..29: the way on
    held = ex.held["2.2"]
    held.ident, held.tile = "right", (22, 4)              # as the run before WP7.23 left it: the east held
    ex.acts += 1
    t = _target(ex, "2.2", FIELD, (15, 15))
    assert t.text.startswith("The north side") and ex.held["2.2"].ident == "up" and ex.targets_done == []


# --- the turn-350 memory --------------------------------------------------------------------------

def _memory(name: str) -> Explorer:
    ex = Explorer()
    ex.merge_json(json.loads((FIX / f"{name}.state.adapter.json").read_text())["exploration"])
    return ex


def test_turn_351_route_1_names_its_north_not_the_east_held_since_act_284():
    ex = _memory("qwen36_turn350")
    assert (ex.held["3.19"].cls, ex.held["3.19"].ident) == (2, "right")
    m = ex.maps["3.19"]
    ex.acts += 1
    t = ex.target("3.19", 12, 39, _Reach(m.reach, (12, 39)))
    assert t.text.startswith("The north side of this place has not been seen: (16,5), 50 steps from here")


def test_the_lab_and_the_house_name_route_1_not_ground_in_rivals_house_or_upstairs():
    ex = _memory("qwen36_turn350")
    assert (ex.held["4.3"].cls, ex.held["4.3"].ident) == (4, "4.2")      # Rival's House, held since act 298
    for key, at, first in (("4.3", (6, 12), "the exit mat at (6,12), where you stand"),
                           ("4.0", (8, 5), "the exit mat at (4,8), 7 steps from here (south-west of you)")):
        ex.acts += 1
        t = ex.target(key, *at, _Reach(ex.maps[key].reach, at))
        assert t.text.startswith(f"Nothing left here. In Route 1 (2 exits away, first through {first}"), key
        assert t.text.endswith("the north side has not been seen."), key


# --- the real game ----------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays")


def _replay(a, state: str, first: int, last: int) -> dict[int, tuple]:
    """The run's own actions from ``state`` (walk_around on, as it ran); the game goes as logged.
    By turn: (location, the line shown, the facts data, the explored text)."""
    log = [r for r in json.loads((FIX / "qwen36_turns_351_387_467_478.json").read_text())["turns"]
           if first <= r["turn"] <= last]
    a.resume(FIX / state)
    out = {}
    for rec in log:
        o = a.observe()
        assert o.location == rec["location"], rec["turn"]
        out[rec["turn"]] = (o.location, a.target_text, o.facts, o.explored_reach_text or "")
        if rec["skipped"] or not rec["actions"]:
            continue
        r = a.act([action_from_json(x, "actions") for x in rec["actions"]], auto_advance_text=True,
                  walk_around=WalkAround(2.0, 4))
        assert old_words(r.feedback) == CHANGED.get(rec["turn"], rec["feedback"]), rec["turn"]
    return out


_THROUGH = re.compile(r"to the (?:door|entrance|exit|stairs) at (\(-?\d+,-?\d+\)) and went through it into ")
_WENT = re.compile(r"Went through the (?:door|entrance|exit|stairs) at (\(-?\d+,-?\d+\)) into ")


_WP734 = re.compile(r" (?:You whited out and were taken to [^.]*|Your party's HP is full again: [^.]*"
                    r"|Your party is fully healed again [^.]*"
                    r"|On the way you jumped [^.]*)\.")


def old_words(feedback: str) -> str:
    """A walk through a door as it was said before WP2.17 ("Walked 7 steps to (4,8), then entered X."), and
    without the sentences WP7.34 added (a white-out, a party healed, a ledge jumped on a walk), in the words
    from before WP7.39 (``wp739_old_words``)."""
    feedback = _WP734.sub("", wp739_old_words(feedback))
    feedback = _THROUGH.sub(r"to \1, then entered ", feedback)
    return _WENT.sub(r"Went through \1, then entered ", feedback)


#: Feedback that WP2.17 changed beyond that: a walk to someone who stepped off their tile follows them.
CHANGED = {
    469: ("Walked 7 steps to (16,21), next to (15,21) (the one you walked to moved there from (16,21)), "
          "facing left, then a dialog opened. The text was advanced for you (2 boxes), and you can move again."),
}


@pytest.mark.rom
def test_rom_turns_467_to_478_the_pokemon_center_has_no_west_or_east_and_the_yes_no_no_line(adapter):
    seen = _replay(adapter, "qwen36_turn466.state", 467, 478)
    loc, line, facts, explored = seen[476]
    assert loc == "Viridian City - Pokémon Center 1F"
    # logged: "The east side ... (8,8)"; until WP7.50 "The north side of this place has not been seen: (7,5), ...":
    # the stairs to 2F, on another level than the floor, were drawn blocked from it and never known as a way out
    assert line == ("A way out of here you have not used: the stairs or entrance (1,6), 7 steps from here to (2,6) "
                    "(west of you), then step LEFT onto it.")
    assert "Not seen yet: how far this place goes to the north." in explored
    loc, line, facts, explored = seen[477]                                 # the nurse's YES/NO
    stairs = "A way out of here you have not used: the stairs or entrance (1,6)"     # "Ground ... (4,4)" until WP7.50
    assert line is None and facts["target_not_shown"].startswith(stairs)
    loc, line, facts, explored = seen[478]
    assert "Not seen yet" not in explored and line.startswith(stairs)
    assert all(seen[t][1] is not None and "target_not_shown" not in seen[t][2] for t in range(467, 477))


@pytest.mark.rom
def test_rom_turns_351_to_387_route_1_names_its_north_and_the_lab_names_route_1(adapter):
    seen = _replay(adapter, "qwen36_turn350.state", 351, 387)
    lines = {t: v[1] for t, v in seen.items() if v[1]}
    route = [line for t, line in lines.items() if seen[t][0] == "Route 1"]
    assert len(route) == 18 and all(line.startswith("The north side of this place has not been seen: (16,5)")
                                    for line in route)                    # logged: 17 east, 1 north; (16,6) before WP7.36
    indoors = [t for t in lines if seen[t][0] in ("Pallet Town - Professor Oak's Lab", "Pallet Town - your house 1F")]
    assert indoors == [382, 384, 385, 387]
    assert all(lines[t].startswith("Nothing left here. In Route 1 (2 exits away") and
               lines[t].endswith("the north side has not been seen.") for t in indoors)
