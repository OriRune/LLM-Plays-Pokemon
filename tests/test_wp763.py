"""WP7.63: Cycling Road's slope, ridden as the game does it.

Measured on Route 17 from ``tests/fixtures/wp761/terra_route17_slope.state`` (the foot of the slope, (13,159), on
the bicycle), by src/bike.c's rules: on an ``MB_CYCLING_ROAD_PULL_DOWN`` tile with no key (or DOWN) held the bicycle
rolls south a tile every 5 frames until it enters a tile that is not a slope, jumps a ledge below, or the tile below
refuses it (it then stays: "parked"); UP, LEFT or RIGHT held moves it a tile every 16 frames
(``BikeTransition_Uphill``), for as long as the key is held. So holding UP climbs the whole slope, as a player holding
the pad does, and a press let go after one tile rolls straight back: UP held 40 frames from (12,159) went to (12,155),
and let go it rolled back to (12,159) in 38 frames. The harness never holds B (which would stop the bicycle): an UP
press on the slope is held until the bicycle reaches level ground or can climb no further, LEFT or RIGHT one tile, and
the UP, LEFT and RIGHT presses of one reply are made one after another without letting go ("Riding the slope" in
``actions.py``). Before this package a walk_to up the road planned the slope as open ground and walked "5 of 9 steps
... blocked" (terra T3016 to T3043), and UP was told as "moved up to (12,158), then the slope carried you down".

Fixtures: ``tests/fixtures/wp761/terra_route17_slope.state`` (the foot) and ``tests/fixtures/wp763/
terra_route17_parked.state`` (from the foot through ``act`` only: walk_to (13,136), the biker William who saw the
player beaten with Razor Leaf, then at rest on (13,136) above the wall (13,137); sidecar trimmed to the milestones,
the settle and the battle watch). Tests that ride to the top mark the Routes 16 to 18 trainers beaten first, as the
operator's ``flag`` command does (``cheats.Cheats``), so that no battle cuts the ride short.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkTo
from harness.gen3 import pathfind as P
from harness.gen3.actions import SLOPE_HELD_SENTENCE, SLOPE_WALK_SENTENCE
from harness.gen3.pathfind import Body, Distances, HELD, plan, roll_from, slope_press, target_kind, why_no_way
from harness.gen3.tilemap import TileMap, neighbour_word, predict_step, render
from tests.test_pathfind import TextTerrain

ROOT = Path(__file__).resolve().parent.parent
FOOT = ROOT / "tests" / "fixtures" / "wp761" / "terra_route17_slope.state"
PARKED = ROOT / "tests" / "fixtures" / "wp763" / "terra_route17_parked.state"
#: The trainers of Routes 16 to 18 (include/constants/opponents.h: TRAINER_BIKER_*, TRAINER_CUE_BALL_*, ...)
ROAD_TRAINERS = (199, 201, 202, 203, 204, 205, 206, 249, 250, 251, 252, 253, 254, 255, 256, 307, 308, 309, 470, 489)
TRAINER_FLAGS_START = 0x500          # include/constants/flags.h


class SlopeTerrain(TextTerrain):
    """``TextTerrain`` ridden on the bicycle: ``=`` is slope ground, ``S`` a sign read by walking into it from
    above or below, ``top`` whether a map connects past the top row."""

    biking = True

    def __init__(self, rows, *, top=True, bodies=()):
        super().__init__(rows, bodies=bodies)
        self.top = top

    def _char(self, x, y):
        c = self.rows[y][x]
        return "." if c in "P@=" else c

    def slope(self, x, y):
        return self.inside(x, y) and self.rows[y][x] == "="

    def connects(self, side):
        return side == "up" and self.top

    def walk_in_sign(self, tile, side, level):
        return self.inside(*tile) and self.rows[tile[1]][tile[0]] == "S" and side in ("above", "below")


ROAD = ["#######",
        "#=====#",
        "#=~~==#",
        "#=S===#",
        "#vv=vv#",
        "#..@..#",
        "#######"]


def steps(route):
    return [(s.direction[0].upper(), s.kind, s.to) for s in route.steps]


# --- the rules on a made-up road --------------------------------------------------------------------

def test_a_bike_let_go_rolls_to_level_ground_over_a_ledge_or_parks_above_what_refuses_it():
    t = SlopeTerrain(ROAD)
    end, _, tiles = roll_from(t, (1, 1), 3)
    assert end == (1, 5) and tiles == ((1, 1), (1, 2), (1, 3), (1, 4), (1, 5))    # over the ledge at (1,4)
    assert roll_from(t, (3, 3), 3)[0] == (3, 5)            # onto the level ground below, and it stops there
    assert roll_from(t, (3, 1), 3)[0] == (3, 1)            # parked: the water below refuses the bike
    assert roll_from(t, (3, 5), 3)[0] == (3, 5)            # not a slope: it stays
    assert target_kind(t, (3, 1), 3) == "arrive" and target_kind(t, (4, 2), 3) == "beside"
    # parked facing a sign that opens when walked into: the game opens it again and again, so not followed
    signs = SlopeTerrain(["#####",
                          "#===#",
                          "#=S=#",
                          "#...#",
                          "#####"])
    assert roll_from(signs, (2, 1), 3) is None and target_kind(signs, (2, 1), 3) == "beside"


def test_one_press_up_climbs_until_level_ground_or_a_block_and_sideways_is_one_tile():
    t = SlopeTerrain(ROAD)
    up = slope_press(t, (3, 5), 3, "up")                      # from the level ground at the foot
    assert (up.reached, up.stop, up.end, up.holds) == ((3, 3), "blocked", (3, 5), True)
    right = slope_press(t, (3, 3), 3, "right", held=True)
    assert (right.reached, right.stop, right.end, right.holds) == ((4, 3), "moved", (4, 5), True)
    assert slope_press(t, (3, 3), 3, "left", held=True).stop == "blocked"     # the sign at (2,3)
    assert slope_press(t, (3, 5), 3, "left") is False           # level ground beside level ground: a plain step
    down = slope_press(t, (3, 1), 3, "down")
    assert (down.reached, down.end) == ((3, 1), (3, 1))         # parked: DOWN is refused below
    # with no wall above, holding UP rides over the top into the next place: not a ride the planner follows,
    # but the top row is a way out, gone through as a door is
    top = ["#=====#", "#=====#", "#vv=vv#", "#..@..#", "#######"]
    open_top = SlopeTerrain(top)
    assert slope_press(open_top, (3, 3), 3, "up") is None
    assert target_kind(open_top, (3, 0), 3) == "warp"
    r = plan(open_top, (3, 3), 3, (3, 0))
    assert r.kind == "warp" and steps(r) == [("U", "warp", (3, 0))]
    assert Distances(open_top, (3, 3), 3).way((3, 0)) == P.Way(0, (3, 0))   # as an edge: 0 steps, then UP
    closed_top = SlopeTerrain(top, top=False)
    assert slope_press(closed_top, (3, 3), 3, "up").stop == "blocked"


def test_a_walk_up_holds_the_pad_from_press_to_press_and_lets_go_only_where_the_bike_stops():
    t = SlopeTerrain(ROAD)
    r = plan(t, (3, 5), 3, (2, 1))
    assert r.kind == "arrive" and r.stand == (2, 1) and len(r.steps) == 5
    assert steps(r)[:3] == [("U", "hold", (3, 3)), ("R", "hold", (4, 3)), ("U", "hold", (4, 1))]
    assert r.steps[-1] == P.Step("left", (2, 1), "ride", 3, ((3, 1), (2, 1)))
    # a slope tile the bike rolls off is no place to end a walk
    assert plan(t, (3, 5), 3, (4, 2)) is None
    assert why_no_way(t, (3, 5), 3, (4, 2)).slope
    d = Distances(t, (3, 5), 3)
    assert not any(e >= HELD for _, _, e in d.states)
    assert set(d.tiles) == {(1, 5), (2, 5), (3, 5), (4, 5), (5, 5), (2, 1), (3, 1)}
    for tile in d.tiles:
        assert d.way(tile).steps == len(plan(t, (3, 5), 3, tile).steps), tile


def test_someone_loaded_or_still_ends_a_roll_and_a_ride_over_a_wanderers_tile_is_not_followed():
    t = SlopeTerrain(ROAD)
    t.bodies = (Body((1, 3), (1, 3), 3, slot=4),)                # someone loaded at (1,3)
    assert roll_from(t, (1, 1), 3)[0] == (1, 2)
    t.bodies = (Body((1, 3), (1, 3), 3),)                        # a wanderer's template tile off the screen: a guess,
    assert roll_from(t, (1, 1), 3) is None                       # so a ride over it is not followed
    t.bodies = ()
    assert roll_from(t, (1, 1), 3)[0] == (1, 5)
    t.bodies = (Body((1, 3), (1, 3), 3, still=True),)            # one that never leaves its tile
    assert roll_from(t, (1, 1), 3)[0] == (1, 2)


def test_the_map_marks_the_slope_and_next_to_you_says_where_a_press_rides():
    rows = ["#######",
            "#.....#",
            "#..@..#",
            "#vv.vv#",
            "#######"]
    slopes = frozenset({(x, y) for y in (1, 2) for x in range(1, 6)} | {(3, 3)})
    move = P.SlopeMove("up", (3, 2), (3, 1), 3, (3, 3), 3, ((3, 2), (3, 1), (3, 2), (3, 3)), "blocked", True)
    side = P.SlopeMove("left", (3, 2), (2, 2), 3, (2, 2), 3, ((3, 2), (2, 2)), "moved", True)
    tm = TileMap(map_id=(3, 35), left=0, top=0, rows=tuple(rows), player=(3, 2), facing="up", under=".",
                 slopes=slopes, rides={"up": move, "left": side, "down": move.__class__(
                     "down", (3, 2), (3, 2), 3, (3, 3), 3, ((3, 2), (3, 3)), "rolled", False)})
    grid = render(tm, style="grid")
    assert "=  =  @  =  =" in grid and "= slope: on the bicycle you roll down it" in grid
    assert ". open ground" not in grid
    assert "slope x1-5" in render(tm, style="spans")
    assert predict_step(tm, "up") == "slope" and predict_step(tm, "right") == "move"
    assert neighbour_word(tm, "up") == "slope (UP rides up to (3,1); let go there, you roll down to (3,3))"
    assert neighbour_word(tm, "left") == "slope (takes you to (2,2))"
    assert neighbour_word(tm, "down") == "slope (you roll down to (3,3))"
    assert "up: slope 1 step away (3,1)" in render(tm, style="rays")


# --- the game ----------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, path: Path, beaten: bool = False):
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.cheats import Cheats
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.load_checkpoint(path)
    if beaten:
        c = Cheats(bridge, a.profile)
        for t in ROAD_TRAINERS:
            c._write_flag(TRAINER_FLAGS_START + t, True)
    return a


def _where(a):
    s = a.executor.facts()[0].snapshot
    return (s.map_group, s.map_num), (s.x, s.y)


def _act(a, *items):
    return a.act(list(items), auto_advance_text=True)


def _keys(bridge, profile, keys, frames):
    """Hold ``keys`` for ``frames`` frames, then let go; the player's tile each frame."""
    from harness.gen3.tilemap import FieldGrid
    out = []
    for _ in range(frames):
        bridge.set_keys(keys)
        bridge.step(1)
        out.append(FieldGrid(bridge, profile, 0, 0, 0, 0).player)
    bridge.set_keys([])
    return out


@pytest.mark.rom
def test_rom_holding_up_climbs_a_tile_every_16_frames_and_letting_go_rolls_back(bridge):
    a = _adapter(bridge, FOOT)
    _act(a, Press(Button.LEFT, 1))
    assert _where(a)[1] == (12, 159)
    up = _keys(bridge, a.profile, [Button.UP], 40)
    assert up[-1] == (12, 155)
    firsts = [up.index(t) for t in ((12, 158), (12, 157), (12, 156), (12, 155))]
    # the step onto the slope goes at the bicycle's speed from level ground; each tile up it, slope_tile_frames
    assert [b - a_ for a_, b in zip(firsts, firsts[1:])] == [6, 16, 16]
    assert a.profile.slope_tile_frames == 16
    down = _keys(bridge, a.profile, [], 60)
    assert down[-1] == (12, 159) and down.index((12, 159)) < 40


@pytest.mark.rom
def test_rom_up_rides_until_blocked_then_rolls_back_and_a_run_holds_the_pad(bridge):
    a = _adapter(bridge, FOOT)
    _act(a, Press(Button.LEFT, 1))
    r = _act(a, Press(Button.UP, 1))
    assert r.feedback == ("Pressed UP: rode up the slope to (12,138), where the way up was blocked, then the slope "
                          "carried you down to (12,159), where you started.")
    assert r.stop_event is None and _where(a)[1] == (12, 159)
    r = _act(a, Press(Button.UP, 1), Press(Button.RIGHT, 2), Press(Button.UP, 1))
    assert r.feedback.startswith("Pressed UP, RIGHT x2, UP: rode up the slope to (12,138), where the way up was "
                                 "blocked, then moved 2 steps right, then rode up the slope to (14,133), where the "
                                 "way up was blocked, then the slope carried you down to (14,159).")
    assert SLOPE_HELD_SENTENCE in r.feedback and _where(a)[1] == (14, 159)
    assert [s[0] for s in r.details["settles"]][1:] == ["held", "held", "held", "idle"]   # no settle while held


@pytest.mark.rom
def test_rom_a_parked_bike_is_free_and_its_map_says_what_each_press_does(bridge):
    from harness.gen3.mode import read_mode
    from harness.gen3.tilemap import read_tilemap
    a = _adapter(bridge, PARKED)
    assert _where(a) == ((3, 35), (13, 136))
    for _ in range(4):                     # the game tries to roll it every frame; it stays, and is free
        bridge.step(1)
        ms = read_mode(bridge, a.profile)
        assert (ms.mode, ms.detail, ms.idle) == ("overworld", "free", True)
    tm = read_tilemap(bridge, a.profile)
    assert predict_step(tm, "down") == "blocked" and predict_step(tm, "up") == "slope"
    text = render(tm, style="grid")
    assert "Next to you: up (13,135) slope (UP rides up to (13,133); let go there, you roll down back here)" in text
    from harness.gen3 import facts as F
    travel = a.executor.facts()[0].data["travel"]
    assert travel == {"way": "bicycle", "slope": True}
    assert F.travel_lines(travel) == [f"Travel: {F.SLOPE_TRAVEL_WORDS}"]
    r = _act(a, Press(Button.RIGHT, 1))
    assert r.feedback == "Pressed RIGHT: moved right to (14,136), then the slope carried you down to (14,159)."
    assert _where(a)[1] == (14, 159) == tm.rides["right"].end


@pytest.mark.rom
def test_rom_a_walk_rides_down_and_up_again_to_a_parked_tile(bridge):
    a = _adapter(bridge, PARKED)
    r = _act(a, WalkTo(13, 159))
    assert _where(a)[1] == (13, 159) and r.details["walks"][0]["ended"] == "arrived", r.feedback
    r = _act(a, WalkTo(13, 136))
    walk = r.details["walks"][0]
    assert walk["ended"] == "arrived" and _where(a)[1] == (13, 136), r.feedback
    assert r.feedback == f"Walked {walk['steps']} steps to (13,136). {SLOPE_WALK_SENTENCE}"
    assert walk["rides"] >= 4 and walk["replans"] == 0
    r = _act(a, WalkTo(12, 150))
    assert r.feedback.startswith("No way to (12,150) was found from here: that tile is on the slope, where the "
                                 "bicycle rolls down and cannot stop")


@pytest.mark.rom
def test_rom_riding_over_the_top_enters_route_16_and_down_rolls_back_into_route_17(bridge):
    a = _adapter(bridge, FOOT, beaten=True)
    _act(a, Press(Button.LEFT, 1))
    r = _act(a, Press(Button.UP, 1), Press(Button.LEFT, 2), Press(Button.UP, 1), Press(Button.LEFT, 7),
             Press(Button.UP, 1))
    assert _where(a) == ((3, 34), (3, 19))
    assert r.feedback.startswith("Pressed UP, LEFT x2, UP, LEFT x7, UP: rode up the slope to (12,138)")
    assert "then entered Route 16" in r.feedback
    r = _act(a, Press(Button.DOWN, 1))
    assert _where(a)[0] == (3, 35) and _where(a)[1][1] > 100
    assert r.feedback.endswith(f"There the slope carried you down to ({_where(a)[1][0]},{_where(a)[1][1]}).")


@pytest.mark.rom
def test_rom_a_walk_to_the_top_row_rides_over_it_into_route_16(bridge):
    a = _adapter(bridge, FOOT, beaten=True)
    terrain = P.read_terrain(bridge, a.profile)
    ways = Distances(terrain, terrain.player, terrain.player_elevation)
    assert (5, 0) in ways.climbs and ways.climbs[(5, 0)][0] <= 20
    assert ways.way((5, 0)).stand == (5, 0)        # an edge the exploration memory can name, with its steps
    r = _act(a, WalkTo(5, 0))            # up column 5, clear of the tall grass of x15-20
    assert _where(a)[0] == (3, 34), r.feedback          # the top row is gone through, as a door is
    assert r.details["walks"][0]["ended"] == "arrived"


@pytest.mark.rom
def test_rom_soak_random_presses_agree_with_the_planner(bridge):
    """Random runs of presses from rest tiles up and down the road, each compared with ``slope_press`` press by
    press (the pad held between UP, LEFT and RIGHT; a press that moves nothing ends the act). An act a battle, a
    trainer or a message cut short is not compared, nor one whose tiles someone walked near."""
    import random
    rng = random.Random(763)
    names = {"up": Button.UP, "down": Button.DOWN, "left": Button.LEFT, "right": Button.RIGHT}
    a = _adapter(bridge, FOOT, beaten=True)
    starts = [bridge.state_bytes()]
    for tile in ((6, 43), (13, 29), (2, 136), (20, 136), (8, 97), (7, 136)):
        bridge.load_state_bytes(starts[0])
        a.executor.forget_text_boxes()
        a.executor.settled = False
        _act(a, WalkTo(*tile))
        if _where(a) == ((3, 35), tile):
            starts.append(bridge.state_bytes())
    assert len(starts) >= 4
    agree = compared = 0
    for _ in range(60):
        bridge.load_state_bytes(rng.choice(starts))
        a.executor.forget_text_boxes()
        a.executor.settled = False
        terrain = P.read_terrain(bridge, a.profile)
        pos, e, held, followed = terrain.player, terrain.player_elevation, False, True
        dirs = [rng.choice(["up", "up", "left", "right", "down"]) for _ in range(rng.choice([1, 1, 2, 3, 4]))]
        for j, d in enumerate(dirs):
            keep = j + 1 < len(dirs) and dirs[j + 1] != "down"
            sm = slope_press(terrain, pos, e, d, held=held)
            if not sm:
                followed = False         # a plain step (level ground) or a ride the planner does not follow
                break
            if keep and sm.holds:
                pos, e, held = sm.reached, sm.held_elevation, True
                continue
            if sm.end == pos and sm.reached == pos:
                break                    # nothing moved: the act stops here
            pos, e, held = sm.end, sm.elevation, False
        r = _act(a, *[Press(names[d], 1) for d in dirs])
        where, at = _where(a)
        if not followed or where != (3, 35) or r.seen_text or a.executor.facts()[0].mode_state.detail != "free":
            continue
        people = [b.current for b in P.read_bodies(bridge, a.profile)[0]] + [b.current for b in terrain.bodies]
        if any(min(abs(x - at[0]), abs(x - pos[0])) <= 2 and min(abs(y - at[1]), abs(y - pos[1])) <= 3
               for x, y in people):
            continue
        compared += 1
        agree += at == pos
    assert compared >= 25 and agree == compared, (agree, compared)
