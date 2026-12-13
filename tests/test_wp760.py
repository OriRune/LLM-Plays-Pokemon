"""WP7.60: spinning floors (the arrow tiles of the Rocket Hideout and the Viridian Gym).

Until WP7.60 the text map drew a spinning arrow as plain open ground and the planner walked over it as
such. In a frontier model's game of Dec 8, 2026 (``runs/20261208-025240_gpt-6.2-sol_resume_full``, Rocket
Hideout B3F, turns 1561 to 1600) the map said "down (10,14) open" at T1570, walks planned DDDDD moved 0
steps and were told "Could not move down from (10,13) into (10,14)", T1572 "Moved 2 steps left, then 1 of
2 steps up, then moved to (8,9)" was an untold ride on the arrows, and the target named "the stairs (15,18)
... 14 steps" for 29 prompts although no walk of 14 presses gets there.

The game's rule (src/field_player_avatar.c): a step onto ``MB_SPIN_*`` pushes the player one tile at a time
the way the arrow points (``ForcedMovement_Spin*``); every arrow passed turns the push its way
(``TryUpdatePlayerSpinDirection``), plain tiles keep it, and it ends on ``MB_STOP_SPINNING`` or when the next
tile cannot be entered (``DoForcedMovement``: ``CheckForPlayerAvatarCollision``).

Without the ROM: made-up maps (``SpinTerrain``) and hand-made tile maps. With the ROM (``rom``): the run's
turn-1600 checkpoint (``tests/fixtures/wp760/``, the adapter sidecar without its transcript), the player at
(19,14) on B3F.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from harness.gen3 import pathfind
from harness.gen3.actions import SlideSeen, _slide_phrase, slide_seen, Button
from harness.gen3.parts import compute_parts
from harness.gen3.pathfind import Body, plan, slide, straight_run, target_kind, why_no_way
from harness.gen3.tilemap import SPIN_STOP, TileMap, neighbour_word, predict_step, render
from tests.test_pathfind import TextTerrain

FIX = Path(__file__).resolve().parent / "fixtures" / "wp760"
STATE = FIX / "sol_b3f_turn1600.state"


class SpinTerrain(TextTerrain):
    """``TextTerrain`` with spinning floors: ``R``, ``L``, ``U``, ``D`` arrows pushing right, left, up,
    down, and ``*`` a stop tile (all open ground for a step)."""

    SPINS = {"R": "right", "L": "left", "U": "up", "D": "down", "*": SPIN_STOP}

    def _char(self, x, y):
        c = self.rows[y][x]
        return "." if c in "P@" or c in self.SPINS else c

    def spin(self, x, y):
        return self.SPINS.get(self.rows[y][x]) if self.inside(x, y) else None


def route(t, target, start=None):
    r = plan(t, start or t.start(), 3, target)
    if r is None:
        return None
    return r.kind, r.stand, r.face, "".join(s.direction[0].upper() + ("~" if s.kind == "slide" else "")
                                            for s in r.steps)


# --- the slide itself -----------------------------------------------------------------------------

def test_a_slide_follows_the_arrows_until_a_stop_tile_or_a_wall():
    t = SpinTerrain(["#########",
                     "#@R...D.#",
                     "#.....*.#",
                     "#..U....#",
                     "#.......#",
                     "#########"])
    s = slide(t, (2, 1), 3)
    assert s.end == (6, 2) and s.stopped_by == "stop" and s.direction == "down"
    assert s.tiles == ((2, 1), (3, 1), (4, 1), (5, 1), (6, 1), (6, 2))
    u = slide(t, (3, 3), 3)                    # up from (3,3): (3,2), then (3,1), then the wall at (3,0)
    assert u.end == (3, 1) and u.stopped_by == "blocked" and u.tiles == ((3, 3), (3, 2), (3, 1))


def test_someone_in_the_way_ends_a_slide_before_them_and_a_loop_is_not_followed():
    t = SpinTerrain(["#######",
                     "#@R...#",
                     "#.....#",
                     "#######"], bodies=(Body((5, 1), (5, 1), 3),))
    s = slide(t, (2, 1), 3)
    assert s.end == (4, 1) and s.stopped_by == "someone"
    assert slide(t, (2, 1), 3, people=False).end == (5, 1)
    loop = SpinTerrain(["######",
                        "#@RD.#",
                        "#.UL.#",
                        "######"])
    assert slide(loop, (2, 1), 3) is None       # the game would spin the player for ever
    warp = SpinTerrain(["######",
                        "#@R.E#",
                        "######"])
    assert slide(warp, (2, 1), 3) is None       # over stairs: not followed


# --- the planner ----------------------------------------------------------------------------------

# The arrow (4,2) pushes down to the stop tile (4,4): one way into the south-east, which leads back north
# only to the arrow (6,3), which pushes left into a wall (a player can stop on it there).
MAZE = ["#########",
        "#@...#..#",
        "#.##D#..#",
        "#.##.#L.#",
        "#.##*...#",
        "#########"]


def test_a_walk_plans_a_slide_as_one_press_that_ends_where_the_slide_ends():
    t = SpinTerrain(MAZE)
    assert route(t, (4, 4)) == ("arrive", (4, 4), None, "RRRD~")
    r = plan(t, t.start(), 3, (4, 4))
    assert r.steps[-1].via == ((4, 2), (4, 3), (4, 4))
    assert route(t, (4, 3)) == ("arrive", (4, 3), None, "RRRD~U")     # a tile passed is walked to by hand
    # stopped on an arrow by the wall: a place a walk can rest (from (7,3) LEFT), though not a walk_to target
    assert (6, 3, 3) in pathfind.distances(t, t.start(), 3)
    assert route(t, (6, 3)) == ("beside", (6, 4), None, "RRRD~RR")
    assert route(t, (1, 4), start=(7, 4)) is None                        # nothing leads back west
    # (4,2) is an arrow: walked up to, not stood on, and no turn toward it at the end
    assert target_kind(t, (4, 2), 3) == "beside"
    assert route(t, (4, 2)) == ("beside", (4, 1), None, "RRR")


def test_distances_agree_with_plan_on_every_tile_and_someone_on_a_slide_changes_its_end():
    t = SpinTerrain(MAZE)
    for start in [t.start(), (4, 1), (7, 1), (4, 4), (6, 3)]:
        ds = pathfind.Distances(t, start, 3)
        for y in range(t.height):
            for x in range(t.width):
                r = plan(t, start, 3, (x, y))
                w = ds.way((x, y))
                assert (r is None) == (w is None), (start, (x, y))
                if r is not None:
                    assert len(r.steps) == w.steps, (start, (x, y))
    blocked = SpinTerrain(MAZE, bodies=(Body((4, 4), (4, 4), 3),))
    dist = pathfind.distances(blocked, (4, 1), 3)
    assert (4, 3, 3) in dist and (4, 4, 3) not in dist and (7, 4, 3) not in dist
    assert route(blocked, (4, 3), start=(4, 1)) == ("arrive", (4, 3), None, "D~")


def test_a_straight_run_onto_an_arrow_says_so_and_why_no_way_names_an_arrow():
    t = SpinTerrain(MAZE)
    assert straight_run(t, (1, 1), 3, ["right", "right"]).spin is None
    run = straight_run(t, (4, 1), 3, ["down", "down"])
    assert run.spin == (4, 2) and run.end == (4, 1)
    walled = SpinTerrain(["#######",
                          "#@#####",
                          "#.##D##",
                          "#######"])
    assert plan(walled, walled.start(), 3, (4, 2)) is None
    why = why_no_way(walled, walled.start(), 3, (4, 2))
    assert why.reason == "not_standable" and why.arrow


def test_parts_take_a_slide_as_one_way():
    # The arrow (6,1) slides the player from the west room into the east one; nothing leads back.
    t = SpinTerrain(["#############",
                     "#E....R.....#",
                     "#.....#.....#",
                     "#.....#....E#",
                     "#############"])
    mp = compute_parts("1.1", t)
    assert len(mp.parts) == 2
    west, east = mp.part_of((2, 2)), mp.part_of((9, 2))
    assert west != east and mp.parts[west].reach == frozenset({east}) and not mp.parts[east].reach
    assert mp.part_of((6, 1)) is None          # the arrow is no tile to stand on


# --- what a press is told --------------------------------------------------------------------------

SPINS = {82: "right", 85: "up", 88: SPIN_STOP}       # behaviours as the trail carries them (made up here)


def test_a_slide_is_read_off_the_trail_and_told_in_place_of_could_not_move():
    back = slide_seen([((10, 13), 88), ((10, 14), 85), ((10, 13), 88)], SPINS)
    assert back == SlideSeen((10, 13), (10, 14), (10, 13), ("up",), True, 0)
    assert _slide_phrase(back, Button.DOWN) == ("stepped onto the spinning arrow at (10,14) and slid up to (10,13), "
                                                "where you started, a stop tile")
    turn = slide_seen([((2, 16), 0), ((3, 16), 82), ((4, 16), 0), ((5, 16), 0), ((5, 17), 0)], SPINS)
    assert _slide_phrase(turn, Button.RIGHT) == "stepped onto the spinning arrow at (3,16) and slid right, then down to (5,17)"
    assert slide_seen([((1, 1), 0), ((1, 2), 88)], SPINS) is None        # a step onto a stop tile is a step
    stuck = slide_seen([((1, 1), 0), ((1, 2), 82)], SPINS)
    assert _slide_phrase(stuck, Button.DOWN).endswith("which could not push you on: something is in the way")


def _tm(rows, player, spins, slides=None, facing="down"):
    return TileMap(map_id=(1, 44), left=0, top=0, rows=tuple(rows), player=player, facing=facing, under=".",
                   spins=spins, slides=slides or {})


def test_the_map_marks_arrows_and_stop_tiles_in_every_style_and_next_to_you_says_where_a_step_slides():
    rows = ["#####",
            "#.@.#",
            "#...#",
            "#####"]
    spins = {(2, 2): "up", (1, 2): SPIN_STOP, (3, 1): "right"}
    tm = _tm(rows, (2, 1), spins, {"down": (2, 1)})
    assert predict_step(tm, "down") == "slide" and predict_step(tm, "right") == "slide"
    assert predict_step(tm, "left") == "move"
    assert neighbour_word(tm, "down") == "spinning arrow pointing up (stepping onto it slides you back here)"
    assert neighbour_word(tm, "right") == "spinning arrow pointing right (stepping onto it slides you right)"
    grid = render(tm, style="grid")
    assert "*  ↑" in grid and "→" in grid
    assert "↑ → spinning arrow: stepping onto it slides you the way it points" in grid
    assert "* stop tile: open ground where a slide ends" in grid
    spans = render(tm, style="spans")
    assert "y2: blocked x0; stop tile x1; arrow up x2; open x3; blocked x4" in spans
    assert "arrow up/right: a spinning arrow; stepping onto it slides you" in spans
    rays = render(tm, style="rays")
    assert "down: arrow up 1 step away (2,2)" in rays and "right: arrow right 1 step away (3,1)" in rays
    cells = render(tm, style="cells")
    assert "*1 ↑2" in cells
    for style in ("sparse", "compass"):
        assert "arrow up" in render(tm, style=style)


# --- the game --------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


@pytest.fixture(scope="module")
def adapter(bridge):
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(bridge, map_style="rays", menu_choice=True, choice_types=False)


def _act(adapter, *items):
    from harness.core.interfaces import WalkAround
    from harness.core.reply import action_from_json
    r = adapter.act([action_from_json(i, "actions") for i in items], auto_advance_text=True,
                    walk_around=WalkAround(2.0, 4))
    return r, adapter.observe()


def _pos(adapter):
    return pathfind.read_terrain(adapter.bridge, adapter.profile).player


def _line(text, start):
    return next((line for line in (text or "").splitlines() if line.startswith(start)), None)


@pytest.mark.rom
def test_t1570_a_press_onto_the_arrow_slides_back_and_is_told_so(adapter):
    adapter.resume(STATE)
    o = adapter.observe()
    assert o.location == "Rocket Hideout - B3F" and _pos(adapter) == (19, 14)
    r, o = _act(adapter, {"walk_to": [10, 13]})
    assert r.feedback == ("Walked 35 steps to (10,13). On the way the spinning arrows at (9,10) and (10,14) slid "
                          "you along.")
    assert _pos(adapter) == (10, 13)
    # logged at T1570: "Next to you: ... down (10,14) open"
    assert "down (10,14) spinning arrow pointing up (stepping onto it slides you back here)" in \
        _line(o.map_memory_text, "Next to you")
    assert "down: arrow up 1 step away (10,14)" in o.map_memory_text
    # logged at T1570: "Could not move down from (10,13) into (10,14)"
    r, o = _act(adapter, {"button": "DOWN", "count": 1})
    assert r.feedback == ("Pressed DOWN: stepped onto the spinning arrow at (10,14) and slid up to (10,13), where you "
                          "started, a stop tile.")
    assert r.blocked_note is None and r.stop_event is None and _pos(adapter) == (10, 13)
    # logged at T1572: "Moved 2 steps left, then 1 of 2 steps up, then moved to (8,9)."
    r, o = _act(adapter, {"button": "LEFT", "count": 2}, {"button": "UP", "count": 2})
    assert r.feedback == ("Moved 2 steps left, then 1 of 2 steps up, then stepped onto the spinning arrow at (8,11) "
                          "and slid up to (8,9), a stop tile.")
    assert _pos(adapter) == (8, 9)


@pytest.mark.rom
def test_the_target_counts_the_true_walk_and_the_walk_reaches_b4f(adapter):
    adapter.resume(STATE)
    adapter.observe()
    _act(adapter, {"walk_to": [10, 13]})
    o = adapter.observe()
    # logged at T1570 to T1599: "...the stairs (15,18), press LEFT; 14 steps from here"
    m = re.search(r"the stairs \(15,18\), press LEFT \(walk_to goes through\); (\d+) steps from here", o.target_text)
    assert m and int(m.group(1)) == 58
    r, o = _act(adapter, {"walk_to": [15, 18]})
    assert r.feedback.startswith("Walked 58 steps to the stairs at (15,18) and went through it into Rocket Hideout - B4F")
    assert "spinning arrows at (8,11), (4,9), (2,11) and (3,16) slid you along" in r.feedback
    assert o.location.startswith("Rocket Hideout - B4F")


@pytest.mark.rom
def test_a_walk_to_an_arrow_stands_beside_it_and_says_what_it_does(adapter):
    adapter.resume(STATE)
    adapter.observe()
    _act(adapter, {"walk_to": [10, 13]})
    r, o = _act(adapter, {"walk_to": [7, 14]})
    assert r.feedback == "Walked 3 steps to (8,14), next to (7,14), facing left."
    assert r.blocked_note == ("A spinning arrow pointing right is at (7,14): you cannot stop on it; stepping onto it "
                              "slides you to (9,14).")
    r, o = _act(adapter, {"walk_to": [6, 15]})
    assert "that tile is a spinning arrow, which cannot be stood on" in r.feedback
    assert "Pewter City" not in r.feedback          # no other place's (6,15) for a tile this place names


def _predicted(terrain, here, elevation, direction):
    """Where one press ``direction`` leaves the player by the planner's rules, people included."""
    dx, dy = pathfind.DIRECTIONS[direction]
    n = (here[0] + dx, here[1] + dy)
    for new, entered in pathfind._steps_out(terrain, (here[0], here[1], elevation)):
        if pathfind.step_tiles(entered)[0] != n:
            continue
        if terrain.blocked_by_body(n[0], n[1], elevation):
            return here
        if terrain.spin(*n) not in (None, SPIN_STOP):
            found = slide(terrain, n, pathfind.next_elevation(terrain, n, elevation))
            return here if found is None else found.end
        return new[0], new[1]
    return here


@pytest.mark.rom
def test_every_press_from_tiles_of_the_maze_lands_where_the_planner_and_the_map_say(adapter):
    """A short form of the soak run by hand (every tile of the maze a walk can rest on, each way: 716
    presses, 31 slides, all as predicted but 4 into a trainer standing on (2,20), whom that soak's own guess
    left out; the map's ``predict_step`` said blocked there)."""
    from harness.gen3.tilemap import read_tilemap
    adapter.resume(STATE)
    adapter.observe()
    for flag in ("0x66C", "0x66D"):          # the floor's two grunts beaten: no battle on the way
        adapter.operator_command(f"flag {flag} on")
    for start in [(8, 9), (9, 14), (10, 13), (6, 11), (2, 9), (4, 13)]:
        for direction in ("up", "down", "left", "right"):
            _act(adapter, {"walk_to": list(start)})
            assert _pos(adapter) == start
            terrain = pathfind.read_terrain(adapter.bridge, adapter.profile)
            want = _predicted(terrain, start, terrain.player_elevation, direction)
            tm = read_tilemap(adapter.bridge, adapter.profile)
            told = predict_step(tm, direction)
            r, _ = _act(adapter, {"button": direction.upper(), "count": 1})
            assert _pos(adapter) == want, (start, direction, r.feedback)
            assert (told == "slide") == ("slid" in r.feedback), (start, direction, r.feedback)
            if told == "slide":
                assert tm.slides[direction] == want
