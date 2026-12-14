"""WP7.17: an exploration target that leads somewhere (``Explorer.target``), and the map header that
says which way y runs.

Without the ROM: each class of target on made-up maps with the real planner (``pathfind.Distances``
over ``TextTerrain``): a way out not used (edges before doors), a side not seen, ground not walked,
and the exit toward another place; the target kept until reached, beaten by a better class, ended
after ``TARGET_ACTS`` and then not offered for ``DONE_ACTS``; a tile where a script turned the player
back; the state saved and an older sidecar loading. On the real sidecar of the 19:27 Gemma run's
turn 150 (tests/fixtures/target/): why (5,3) stayed the old target after the player stood at (3,3).

With the ROM (marked ``rom``): a walker that only follows the line, from that checkpoint to Oak's
scene at the north edge, and after the starter from the lab to Route 1.
"""
from __future__ import annotations

import json
from collections import deque
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkTo
from harness.gen3 import tilemap as tmod
from harness.gen3.explore import (
    DONE_ACTS,
    STOP_ACTS,
    TARGET_ACTS,
    Exit,
    Explorer,
    MapMemory,
    _near_walked,
    _unseen_sides,
)
from harness.gen3.pathfind import Distances, Way
from harness.gen3.tilemap import Thing, TileMap, render
from tests.test_pathfind import TextTerrain

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "target"
STATES = ROOT / "states" / "firered"


def _place(ex: Explorer, key: str, name: str, terrain: TextTerrain, seen=None) -> MapMemory:
    m = ex.maps[key] = MapMemory(key, name, terrain.width, terrain.height)
    m.seen = set(seen) if seen is not None else {(x, y) for x in range(m.width) for y in range(m.height)}
    if seen is None:       # the whole place and the tiles past its edges were on screen
        m.rim = {(x, y) for x in range(-1, m.width + 1) for y in (-1, m.height)} | \
                {(x, y) for x in (-1, m.width) for y in range(m.height)}
    return m


def _target(ex: Explorer, key: str, terrain: TextTerrain, at: tuple[int, int]):
    m = ex.maps[key]
    m.stood.add(at)
    return ex.target(key, at[0], at[1], Distances(terrain, at, 3))


# --- the map header ------------------------------------------------------------------------

def test_every_map_style_says_once_which_way_y_runs():
    tm = TileMap(map_id=(0, 0), left=0, top=0, rows=("..P", ".@.", "..."), player=(1, 1), facing="up",
                 under=".", things=(Thing(2, 0, "boy", "person"),))
    for style in tmod.STYLES:
        first = render(tm, style=style).splitlines()[0]
        assert first.count("y grows downward: a smaller y is further up/north") == 1, style
        assert first.startswith("Map of the screen (x across; y grows downward"), style


# --- class 1: a way out not used -------------------------------------------------------------

TOWN = TextTerrain(["##########..",
                    "###D######..",
                    "#@..........",
                    "#...........",
                    "#...........",
                    "############"])


def test_a_way_out_map_edges_before_doors_in_the_words_of_the_exit_list():
    ex = Explorer()
    m = _place(ex, "1.1", "Town", TOWN)
    m.exits = {(3, 1): Exit("door"), (10, 0): Exit("edge", "up"), (11, 0): Exit("edge", "up")}
    t = _target(ex, "1.1", TOWN, (1, 2))
    assert t.text == ("A way out of here you have not used: the north edge at x=10..11, 11 steps from here "
                      "to (10,0) (east of you), then UP crosses it.")
    assert (t.kind, t.tile, t.steps, t.press, t.key) == ("exit", (10, 0), 11, "up", "1.1")
    assert "- north edge at x=10..11: not used yet; 11 steps from here to (10,0), then UP crosses it" in \
        ex.text("1.1", 1, 2, Distances(TOWN, (1, 2), 3))          # the explored text says the same
    m.exits[(10, 0)].used = m.exits[(11, 0)].used = True           # gone through: the door is next
    t = _target(ex, "1.1", TOWN, (1, 2))
    assert t.text == ("A way out of here you have not used: the door (3,1), 2 steps from here to (3,2) "
                      "(east of you), then walk UP into it.")
    assert (t.tile, t.press) == ((3, 2), "up")
    m.exits[(3, 1)].tried = True                                   # tried and did not open
    assert _target(ex, "1.1", TOWN, (1, 2)).kind == "ground"      # the ground east is next
    m.stood |= {(x, y) for x in range(1, 12) for y in (2, 3, 4)}
    assert _target(ex, "1.1", TOWN, (1, 2)) is None


# --- class 2: a side not seen ----------------------------------------------------------------

FIELD = TextTerrain(["." * 30] * 20)


def _field() -> tuple[Explorer, MapMemory]:
    ex = Explorer()
    m = _place(ex, "2.2", "Field", FIELD, seen={(x, y) for x in range(30) for y in range(8, 20)})
    m.rim = {(x, 20) for x in range(30)} | {(x, y) for x in (-1, 30) for y in range(8, 20)}
    return ex, m


def test_sides_not_seen_and_the_tiles_past_an_edge():
    ex, m = _field()
    sides = _unseen_sides(m, Distances(FIELD, (15, 15), 3).tiles)
    assert len(sides["up"]) == 30 * 8 + 30                  # rows 0 to 7 and the tile past each edge tile
    assert sides["left"] == {(-1, y) for y in range(8)} and sides["down"] == set()
    walls = TextTerrain(["#" * 30] + ["." * 30] * 19)        # an edge of walls: nothing past it counts,
    assert len(_unseen_sides(m, Distances(walls, (15, 15), 3).tiles)["up"]) == 30 * 7   # nor the walls (WP7.36)
    # A memory saved before WP7.17 has no rim: the sides some window passed give it.
    data = {**m.to_json(), "edges": ["down"]}
    del data["rim"]
    assert MapMemory.from_json("2.2", data).rim == {(x, 20) for x in range(30)}


def test_a_side_not_seen_is_named_from_a_tile_that_brings_it_into_view_and_kept():
    ex, m = _field()
    m.rim -= {(-1, 8), (-1, 9)}      # WP7.31: the west seen past its edge on 10 rows of 20, not most of it
    t = _target(ex, "2.2", FIELD, (15, 15))
    assert t.text == ("The north side of this place has not been seen: (15,10), 5 steps from here "
                      "(north of you), brings more of it into view.")
    assert (t.kind, t.tile, t.press) == ("side", (15, 10), None)
    ex.acts += 1
    t = _target(ex, "2.2", FIELD, (17, 14))                  # elsewhere now: the same tile, a new walk
    assert t.tile == (15, 10) and t.steps == 6 and ex.held["2.2"].given == 0
    ex.acts += 1
    t = _target(ex, "2.2", FIELD, (15, 11))                  # beside it: a side is reached only on it (WP7.22)
    assert t.tile == (15, 10) and t.steps == 1
    for _ in range(TARGET_ACTS - 2):                          # given in 25 acts (3 so far), not followed: ended,
        ex.acts += 1                                          # and not offered while the west is left (WP7.22)
        t = _target(ex, "2.2", FIELD, (15, 11))
    assert ("2.2", 2, "up", ex.acts) in ex.targets_done and "north" not in t.text
    assert t.text.startswith("The west side of this place has not been seen: ")
    ex.acts += DONE_ACTS + 10                                 # elsewhere (another place, a battle): not counted
    t = _target(ex, "2.2", FIELD, (15, 11))
    assert t.text.startswith("The west side") and ex.held["2.2"].shown == 2 and ex.targets_done == []
    for _ in range(TARGET_ACTS - 1):
        ex.acts += 1
        t = _target(ex, "2.2", FIELD, (15, 11))
    assert "north side" in t.text and [d[2] for d in ex.targets_done] == ["left"]   # the west ran out its acts


# --- class 3: ground seen and not walked ------------------------------------------------------

GROUND = TextTerrain(["." * 20] * 10)


def test_ground_not_walked_is_a_patch_a_few_steps_away_never_beside_where_you_stood():
    ex = Explorer()
    m = _place(ex, "3.3", "Meadow", GROUND)
    m.stood = {(x, 1) for x in range(20)}                     # a path along the top: rows 0 to 3 walked
    t = _target(ex, "3.3", GROUND, (2, 1))
    assert t.text == "Ground you have not walked: (2,4), 3 steps from here (south of you)."
    assert (t.kind, t.tile) == ("ground", (2, 4))
    t = _target(ex, "3.3", GROUND, (5, 1))
    assert t.text == "Ground you have not walked: (2,4), 6 steps from here (south-west of you)."
    m.stood |= {(x, 9) for x in range(20)} | {(x, 5) for x in range(20)}   # all within 2 of a step now
    assert _target(ex, "3.3", GROUND, (5, 1)) is None and "3.3" not in ex.held
    m.stood -= {(x, 9) for x in range(10, 20)}                # rows 8 and 9 from x=12: 16 tiles
    assert _target(ex, "3.3", GROUND, (5, 1)).text == ("Ground you have not walked: (12,8), 14 steps from here "
                                                       "(south-east of you).")
    m.stood |= {(10, 9), (11, 9), (12, 9), (13, 9)}           # 8 tiles: fewer than MIN_PATCH, not named
    assert _target(ex, "3.3", GROUND, (5, 1)) is None


def test_why_5_3_stayed_the_old_target_on_the_real_memory():
    """Turns 122 to 196 of the 19:27 run: the player stood at (3,3) and (3,4), and the old line kept
    naming (5,3), "16 steps", from the south of the town."""
    ex = Explorer()
    ex.merge_json(json.loads((FIX / "pallet_turn150.state.adapter.json").read_text())["exploration"])
    m = ex.maps["3.0"]
    assert {(3, 3), (3, 4)} <= m.stood and (5, 3) in m.seen and (5, 3) in m.reach
    # The old rule: blocks of 5 x 5 aligned to multiples of 5. (5,3) is in block (1,0), x 5..9 and
    # y 0..4, where the player never stood: (3,3) is in block (0,0). Two tiles away, never walked.
    assert not any(5 <= x <= 9 and y <= 4 for x, y in m.stood)
    # The new rule: within WALKED_NEAR of a tile stood on is walked.
    assert (5, 3) in _near_walked(m)
    ways = _Reach(m.reach, (16, 14))
    t = ex.target("3.0", 16, 14, ways)
    # Since WP7.36 only ground a walk reaches counts: of the north, the way out at x=12..13 and the tiles
    # past it, not the trees of (20,5)'s screen.
    assert t.text == ("The north side of this place has not been seen: (12,4), 14 steps from here "
                      "(north of you), brings more of it into view.")
    # Pallet Town's north edge (12..13, 0) was never on screen with the tile past it.
    assert (12, -1) not in m.rim and (0, -1) in m.rim and not any(e.kind == "edge" for e in m.exits.values())


class _Reach:
    """A walk over a set of tiles (4 neighbours), standing in for ``Distances`` on a real memory."""

    def __init__(self, tiles, start):
        dist = {start: 0}
        todo = deque([start])
        while todo:
            x, y = todo.popleft()
            for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if n in tiles and n not in dist:
                    dist[n] = dist[(x, y)] + 1
                    todo.append(n)
        self.tiles = {t: [(d, 3)] for t, d in dist.items()}
        self.terrain, self.elevation = None, 3

    def way(self, t):
        return Way(self.tiles[t][0][0], t) if t in self.tiles else None

    def edge_way(self, tiles, side):
        return min((w for w in map(self.way, tiles) if w is not None), key=lambda w: w.steps, default=None)


# --- a tile that turned the player back --------------------------------------------------------

LOOP = TextTerrain(["##########.#",
                    "#..........#",
                    "#.########.#",
                    "#..........#",
                    "############"])


def test_no_target_whose_shortest_walk_crosses_a_recent_stop_and_a_better_class_takes_over():
    ex = Explorer()
    m = _place(ex, "1.1", "Room", LOOP)
    m.exits = {(10, 0): Exit("edge", "up")}
    assert _target(ex, "1.1", LOOP, (1, 1)).text == ("A way out of here you have not used: the north edge at "
                                                      "x=10, 10 steps from here to (10,0) (east of you), "
                                                      "then UP crosses it.")
    del ex.held["1.1"]
    ex.acts, m.stops = 10, {(3, 1): 9}                         # a step onto (3,1) started a message
    t = _target(ex, "1.1", LOOP, (1, 1))
    assert t.text == "Ground you have not walked: (4,3), 5 steps from here (south-east of you)."
    ex.acts = 9 + STOP_ACTS                                    # long ago: the exit comes back and wins
    assert _target(ex, "1.1", LOOP, (1, 1)).kind == "exit"


# --- class 4: elsewhere ------------------------------------------------------------------------

ROOM = TextTerrain(["######",
                    "#@...#",
                    "#....#",
                    "#.X..#",
                    "######"])


def test_nothing_left_here_names_the_exit_toward_the_place_with_something_left():
    ex = Explorer()
    room = _place(ex, "4.1", "Town - House", ROOM)
    room.stood = {(x, y) for x in range(1, 5) for y in range(1, 4)}
    room.exits = {(2, 3): Exit("mat", "down", True, "Town", None, "3.0")}
    town = ex.maps["3.0"] = MapMemory("3.0", "Town", 20, 15)
    town.seen = {(x, y) for x in range(20) for y in range(5, 15)}
    town.reach = {(x, y) for x in range(20) for y in range(15)}      # the planner's walks reach the north too
    town.stood = {(x, y) for x in range(20) for y in range(5, 15)}
    town.rim = {(x, 15) for x in range(20)} | {(x, y) for x in (-1, 20) for y in range(15)}
    t = _target(ex, "4.1", ROOM, (1, 1))
    assert t.text == ("Nothing left here. In Town (through the exit mat at (2,3), 3 steps from here (south of you), "
                      "then press DOWN; walk_to goes through): the north side has not been seen.")
    assert (t.kind, t.tile, t.steps, t.press, t.key) == ("elsewhere", (2, 3), 3, "down", "4.1")
    town.seen = town.seen | {(x, y) for x in range(20) for y in range(5)}
    town.stood = town.stood | {(x, y) for x in range(20) for y in range(5)}
    town.rim |= {(x, -1) for x in range(20)}
    assert _target(ex, "4.1", ROOM, (1, 1)) is None            # seen now: nothing left anywhere


# --- saving ---------------------------------------------------------------------------------

def test_targets_and_the_rim_are_saved_and_an_older_sidecar_loads():
    ex, m = _field()
    _target(ex, "2.2", FIELD, (15, 15))
    ex.targets_done.append(("2.2", 3, (4, 4), 0))
    saved = Explorer()
    saved.merge_json(json.loads(json.dumps(ex.to_json())))
    assert saved.held == ex.held and saved.targets_done == ex.targets_done and saved.maps["2.2"].rim == m.rim
    assert "targets" not in Explorer().to_json()
    old = json.loads((FIX / "pallet_turn150.state.adapter.json").read_text())["exploration"]
    assert "targets" not in old and "rim" not in old["maps"]["3.0"]
    ex = Explorer()
    ex.merge_json(old)
    assert ex.held == {} and ex.maps["3.0"].rim                  # rebuilt from the edges seen


# --- the real game ------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _walk(adapter, limit, done):
    """Act on nothing but the target: walk to its tile, then the press it names. The lines seen."""
    lines = []
    for _ in range(limit):
        adapter.observe()
        t = adapter.last_target
        if t is None:
            break
        lines.append(t.text)
        items = [WalkTo(*t.tile)] + ([Press(Button[t.press.upper()])] if t.press else [])
        r = adapter.act(items, auto_advance_text=True)
        if done(adapter.observe(), r):
            break
    return lines


@pytest.mark.rom
def test_rom_a_walker_on_the_target_meets_oak_at_the_north_edge(bridge):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge)
    a.resume(FIX / "pallet_turn150.state")
    lines = _walk(a, 10, lambda o, r: any("OAK:" in s for s in r.seen_text))
    assert lines == [
        # Since WP7.36 only ground a walk reaches is a side to see: the way north, not the trees of (20,5)
        # (then (19,4), 2 steps, then the edge 10 steps back west: WP7.22).
        "The north side of this place has not been seen: (12,4), 14 steps from here (north of you), brings more "
        "of it into view.",
        "A way out of here you have not used: the north edge at x=12..13, 4 steps from here to (12,0) (north of "
        "you), then UP crosses it.",
    ]
    assert a.observe().location == "Pallet Town - Professor Oak's Lab"


@pytest.mark.rom
def test_rom_after_the_starter_the_walker_leaves_the_lab_for_route_1(bridge):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge)
    a.resume(FIX / "pallet_turn150.state")                       # the run's memory of the town
    bridge.load_state(STATES / "s4_lab_after_rival.state")         # the game after the rival battle
    a.explorer.forget_position()
    lines = _walk(a, 10, lambda o, r: o.location == "Route 1")
    assert lines[0] == ("Nothing left here. In Pallet Town (through the exit mat at (6,12), 5 steps from here "
                        "(south of you), then press DOWN; walk_to goes through): the north side has not been seen.")
    assert len(lines) == 3 and lines[-1].startswith("A way out of here you have not used: the north edge")  # 4 before WP7.36
    assert a.observe().location == "Route 1"
    fresh = Gen3Adapter(bridge)                                    # no memory: every house first
    bridge.load_state(STATES / "s4_lab_after_rival.state")
    lines = _walk(fresh, 40, lambda o, r: o.location == "Route 1")
    # 23 before WP7.18, 22 before WP7.22, 27 before WP7.24: a side may be named 1 or 2 steps away where
    # the screen shows tiles past the map's edge, and indoors the floor reaches the edges (Rival's House,
    # 2F); since WP7.24 nothing lies past an edge where no map connects, so rooms give no such sides;
    # 24 since WP7.36 (only ground a walk reaches is a side to see)
    assert fresh.observe().location == "Route 1" and len(lines) == 24
    assert lines[0] == ("A way out of here you have not used: the exit mat (6,12), press DOWN (walk_to goes through); 5 steps from here "
                        "to (6,12) (south of you).")
    assert lines[-1] == ("A way out of here you have not used: the north edge at x=12..13, 6 steps from here to "
                         "(12,0) (north of you), then UP crosses it.")
