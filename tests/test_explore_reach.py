"""What cannot be reached, what was tried, signs read and trainers beaten (WP7.9): the marks of
``harness/gen3/explore.py`` and ``pathfind.Distances``.

The unit tests use made-up grids (``tests/test_pathfind.py``'s ``TextTerrain``) and memories. The
``rom`` tests read the real game: the walk lengths against ``plan`` on whole real maps, and the
memory of the long Viridian City run (``tests/fixtures/places/``) shown through the adapter, with
a door tried, a sign read and the planner's marks. A beaten trainer is checked in
``tests/test_people.py`` (the bug catcher of ``near_bug_catcher.state``, after the battle).
"""
from __future__ import annotations

import itertools
import json
import shutil
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkTo
from harness.core.memory import estimate_tokens
from harness.gen3.explore import (
    Exit, Explorer, MapMemory, PeopleReading, Person, SignReading, _sign_text,
)
from harness.gen3.pathfind import Distances, plan, target_kind
from harness.gen3.tilemap import TileMap
from tests.test_pathfind import TextTerrain

ROOT = Path(__file__).resolve().parent.parent
PLACES = ROOT / "tests" / "fixtures" / "places"


# --- the walk lengths agree with the planner ---------------------------------------------

GRIDS = [
    (TextTerrain(["#####", "#@..#", "#.#.#", "#...#", "#####"]), {}),
    (TextTerrain(["#...#", "#v.v#", "#.#.#", "#@#.#"]), {}),
    (TextTerrain(["#...#", "#v#.#", "#@..#"]), {}),
    (TextTerrain(["#D###", "#.E.#", "#@..#"]), {}),
    (TextTerrain(["@X.", "###"], mats={(1, 0): "down"}), {}),
    (TextTerrain(["#####", "#.P.#", "#...#", "#@..#"]), {}),
    (TextTerrain(["@..", "#v#", "#.#"]), {}),
    (TextTerrain(["@...", "#.X.", "#.S#"], mats={(2, 1): "down"}), {}),
    (TextTerrain(["..P..", "#CCC#", "..@..", "D.,.D", "#.#.#"]), {}),
    (TextTerrain(["@.....", "####v#", "...P..", ".E#...", "D.#..D"]), {}),
]


def _same_as_plan(terrain, start, elevation, every=1):
    ways = Distances(terrain, start, elevation)
    for target in itertools.product(range(-1, terrain.width + 1, every), range(-1, terrain.height + 1, every)):
        r = plan(terrain, start, elevation, target)
        w = ways.way(target)
        if r is None:
            assert w is None, (target, w)
        else:
            assert w is not None and w.steps == len(r.steps), (target, r, w)
            if target_kind(terrain, target, elevation) == "warp" and terrain.tile(*target, elevation)[0] == "D":
                assert (w.stand, w.press) == (r.stand, r.steps[-1].direction), target   # a door: one way in
    return ways


@pytest.mark.parametrize("index", range(len(GRIDS)))
def test_walk_lengths_agree_with_the_planner_on_made_up_grids(index):
    terrain, _ = GRIDS[index]
    _same_as_plan(terrain, terrain.start(), 3)


def test_the_steps_graph_can_be_kept_and_people_still_count():
    t = TextTerrain(["@....", "###.#", "....."])
    graph: dict = {}
    first = Distances(t, (0, 0), 3, graph)
    assert first.way((0, 2)).steps == 8 and graph
    from harness.gen3.pathfind import Body
    t.bodies = (Body((3, 1), (3, 1), 3),)                  # someone steps into the only gap
    again = Distances(t, (0, 0), 3, graph)
    assert again.way((0, 2)) is None and again.way((4, 0)).steps == 4


# --- the marks in the texts ------------------------------------------------------------------

# A town with a ledge row: the player (3,6) is below it, the door (2,1) above it is a long way
# round through the gap at the east end; the pocket at the west (0..1, 5..6) has no way in.
TOWN = TextTerrain([
    "##########",
    "#.D.....##",
    "#........#",
    "#vvvvvvv.#",
    "##....O..#",
    "..#......#",
    "P.#@.....#",
    "####E#####",
])


def _town_memory() -> tuple[Explorer, MapMemory]:
    m = MapMemory("1.1", "Town", TOWN.width, TOWN.height)
    m.seen = {(x, y) for x in range(TOWN.width) for y in range(TOWN.height)}
    m.edges = {"up", "down", "left", "right"}
    m.exits = {(2, 1): Exit("door"), (4, 7): Exit("entrance")}
    m.people = {1: Person("fat man", "person", 0, 6), 2: Person("woman", "person", 7, 1),
                3: Person("item ball", "thing", 6, 4)}
    ex = Explorer()
    ex.maps["1.1"] = m
    return ex, m


def test_marks_no_way_a_long_way_and_how_a_door_is_entered():
    ex, m = _town_memory()
    ways = _same_as_plan(TOWN, (3, 6), 3)
    plain = ex.text("1.1", 3, 6)
    text = ex.text("1.1", 3, 6, ways)
    assert "no way" not in plain and "steps" not in plain and "walk UP" not in plain
    assert text.splitlines()[4:] == [
        "Exits seen here:",
        # WP7.11: every exit gets its walk, to the tile it is used from (the door's press is not a step)
        "- door (2,1): not used yet; 15 steps from here to (2,2), then walk UP into it",
        "- stairs or entrance (4,7): not used yet; 1 step from here to (4,6), then step DOWN onto it",
        "People and things seen here (where last seen), nearest first: fat man (0,6) not talked to yet, "
        "no way found from here; item ball (6,4) not checked yet; woman (7,1) not talked to yet.",   # 11 for 9: not long
    ]
    assert [line.split(";")[0].split(", no way")[0] for line in text.splitlines()] == \
        [line.split(";")[0] for line in plain.splitlines()]            # the marks only add to lines
    assert ex.untried_text("1.1", 3, 6, ways) == (
        "Not tried yet here: the stairs or entrance at (4,7) (1 step from here) and the door at (2,1) (15 steps from "
        "here). The woman at (7,1) has not been talked to. 1 more cannot be reached from where you are. "
        "The item ball at (6,4) has not been checked.")
    assert ex.untried_text("1.1", 3, 6) == (
        "Not tried yet here: the stairs or entrance at (4,7) and the door at (2,1). "
        "The fat man at (0,6) and the woman at (7,1) have not been talked to. "
        "The item ball at (6,4) has not been checked.")
    m.people[2].talked = True                                          # nobody reachable: only the count
    assert "The item ball" in ex.untried_text("1.1", 3, 6, ways)
    assert "1 person not talked to yet cannot be reached from where you are." in ex.untried_text("1.1", 3, 6, ways)
    m.exits[(4, 7)].used, m.exits[(4, 7)].leads_to = True, "Cellar"
    m.exits[(2, 1)].tried = True                                       # tried: its walk, not offered
    text = ex.text("1.1", 3, 6, ways)
    assert "- door (2,1): tried, did not open; 15 steps from here to (2,2)\n" in text
    assert "- stairs or entrance (4,7): leads to Cellar; 1 step from here to (4,6)\n" in text
    assert ex.untried_text("1.1", 3, 6, ways) == ("1 person not talked to yet cannot be reached from where you are. "
                                                  "The item ball at (6,4) has not been checked.")


def test_every_exit_says_its_walk_edges_from_their_nearest_tile():
    """WP7.11: map edges and exits already used get their walk too (T1957 to 1971: the model failed
    for 15 turns to leave Viridian City by a north edge listed with no number), whether short or
    long (T2058 to 2095: an exit mat showed "123 steps", then nothing at 60 and 12). An edge's walk
    goes to its nearest tile someone can stand on; nobody's tile counts."""
    t = TextTerrain(["#..P.#",
                     "#....#",
                     "#.@..#",
                     "#X####"], mats={(1, 3): "down"})
    m = MapMemory("1.1", "Field", t.width, t.height)
    m.seen = {(x, y) for x in range(t.width) for y in range(t.height)}
    m.edges = {"up", "down", "left", "right"}
    m.exits = {(x, 0): Exit("edge", "up") for x in (1, 2, 3)} | {(1, 3): Exit("mat", "down", used=True, leads_to="Hut")}
    ex = Explorer()
    ex.maps["1.1"] = m
    ways = _same_as_plan(t, (2, 2), 3)
    lines = ex.text("1.1", 2, 2, ways).splitlines()
    assert lines[lines.index("Exits seen here:") + 1:][:2] == [
        "- north edge at x=1..3: not used yet; 2 steps from here to (2,0), then UP crosses it",
        "- exit mat (1,3), press DOWN (walk_to goes through): leads to Hut; 2 steps from here to (1,3)",
    ]
    assert ex.untried_text("1.1", 2, 2, ways).startswith(
        "Not tried yet here: the way on past the north edge at x=1..3 (2 steps from here).")
    t.bodies = (pathfind_body((2, 0)),)                                 # someone on the nearest edge tile
    ways = Distances(t, (2, 2), 3)
    assert "- north edge at x=1..3: not used yet; 3 steps from here to (1,0), then UP crosses it" in \
        ex.text("1.1", 2, 2, ways)
    ways = Distances(t, (1, 2), 3)                                       # standing on it, or beside the mat
    assert "- exit mat (1,3), press DOWN (walk_to goes through): leads to Hut; 1 step from here to (1,3)" in ex.text("1.1", 1, 2, ways)
    ways = Distances(t, (1, 3), 3)
    assert "- exit mat (1,3), press DOWN: leads to Hut; you stand on it" in ex.text("1.1", 1, 3, ways)
    assert "step" not in ex.text("1.1", 1, 3)                            # without the planner: as before


def pathfind_body(tile):
    from harness.gen3.pathfind import Body
    return Body(tile, tile, 3)


def _before_memory() -> Explorer:
    m = MapMemory("1.1", "Town", 40, 40)
    m.seen = {(x, y) for x in range(10, 30) for y in range(10, 30)}
    m.edges = {"down", "right"}
    m.exits = {(36, 19): Exit("door"), (25, 18): Exit("door"), (25, 11): Exit("door"),
               (26, 26): Exit("door", used=True, leads_to="Pokemon Center"), (22, 39): Exit("edge", "down", came_from="Route 1")}
    m.people = {1: Person("old man", "person", 34, 11), 2: Person("youngster", "person", 33, 28, talked=True),
                3: Person("woman", "person", 5, 15), 4: Person("ball", "thing", 20, 20)}
    o = MapMemory("2.2", "Elsewhere", 10, 10, seen={(0, 0)}, visit=0)
    o.exits = {(1, 0): Exit("door"), (3, 0): Exit("mat", "down")}
    o.people = {1: Person("man", "person", 2, 2)}
    ex = Explorer()
    ex.maps["1.1"], ex.maps["2.2"] = m, o
    return ex


def test_without_the_planner_the_texts_are_what_they_were():
    """With no ``ways`` the texts are byte for byte those of the code before WP7.9 for a memory
    with nothing new in it (the strings below were printed by commit e962753's explore.py)."""
    ex = _before_memory()
    assert ex.text("1.1", 36, 16) == BEFORE_TEXT
    assert ex.untried_text("1.1", 36, 16) == (
        "Not tried yet here: the door at (36,19), the door at (25,18) and the door at (25,11). "
        "The old man at (34,11) and the woman at (5,15) have not been talked to. "
        "The ball at (20,20) has not been checked. "
        "How far this place goes to the north and west has not been seen.")


BEFORE_TEXT = """Town, one mark per 5x5 tiles (@ you are here, o walked, . seen, ? not seen yet):
    x10 x15 x20 x25
y10   .   .   .   .
y15   .   .   .   .
y20   .   .   .   .
y25   .   .   .   .
Exits seen here:
- door (25,11): not used yet
- door (25,18): not used yet
- door (36,19): not used yet
- door (26,26): leads to Pokemon Center
- south edge at x=22: you came in here from Route 1
People and things seen here (where last seen), nearest first: old man (34,11) not talked to yet; youngster (33,28) talked to; ball (20,20) not checked yet; woman (5,15) not talked to yet.
Not seen yet: how far this place goes to the north and west.
Other places you have been, latest first, with the exits seen there but not used yet: Elsewhere (door (1,0), exit mat (3,0), press DOWN; 1 person not talked to)."""


# --- tried, signs, trainers in the memory -----------------------------------------------------

def window(map_id, left, top, rows, player, facing="up", under="."):
    return TileMap(map_id=map_id, left=left, top=top, rows=tuple(rows), player=player, facing=facing, under=under)


def test_an_exit_walked_into_without_effect_is_tried():
    ex = Explorer()
    tm = window((1, 1), 0, 0, ["..D..", "..@..", "....."], (2, 1))
    ex.update("1.1", "Town", 2, 2, tm, (20, 20), None, facing="up")
    ex.update("1.1", "Town", 2, 1, tm, (20, 20), "up", facing="up")      # one step up: not a bump
    assert "- door (2,0): not used yet" in ex.text("1.1", 2, 1)
    ex.update("1.1", "Town", 2, 1, tm, (20, 20), "left", facing="left")  # a press another way: no
    assert "- door (2,0): not used yet" in ex.text("1.1", 2, 1)
    ex.update("1.1", "Town", 2, 1, tm, (20, 20), "up", facing="up")      # pressed into it, still here
    assert "- door (2,0): tried, did not open" in ex.text("1.1", 2, 1)
    assert ex.untried_text("1.1", 2, 1) is not None and "door" not in ex.untried_text("1.1", 2, 1)
    # a message coming up while standing at a mat facing its way out marks it too
    room = window((2, 1), 0, 0, ["....", ".@.."], (1, 1), facing="down", under="X")
    ex2 = Explorer()
    ex2.update("2.1", "House", 1, 1, TileMap(**{**room.__dict__, "press": {(1, 1): "down"}}), (4, 2), None, facing="down")
    ex2.update("2.1", "House", 1, 1, None, None, None, facing="down", dialog=True)
    assert "exit mat (1,1), press DOWN: tried, did not lead anywhere" in ex2.text("2.1", 1, 1)
    # used later: the line says where it leads
    ex.update("3.3", "Gym", 4, 8, window((3, 3), 0, 0, ["....."], (4, 0)), (10, 10), "up")
    ex.update("1.1", "Town", 2, 1, tm, (20, 20), "down", facing="down")
    assert "- door (2,0): leads to Gym" in ex.text("1.1", 2, 1)


def test_signs_are_recorded_once_over_their_boxes_nearest_first():
    ex = Explorer()
    tm = window((1, 1), 0, 0, [".S...", ".@...", "....."], (1, 1))
    ex.update("1.1", "Town", 1, 1, tm, (20, 20), None)
    ex.update("1.1", "Town", 1, 1, tm, (20, 20), "up", sign=SignReading(1, 0, "TRAINER TIPS"))
    ex.update("1.1", "Town", 1, 1, tm, (20, 20), "A", sign=SignReading(1, 0, "Catch POKéMON and expand your collection."))
    ex.update("1.1", "Town", 1, 1, tm, (20, 20), "A", sign=SignReading(1, 0, "The more you have, the easier it is to battle."))
    ex.update("1.1", "Town", 1, 1, tm, (20, 20), "A")
    want = 'Signs read here, nearest first: (1,0) "TRAINER TIPS Catch POKéMON and expand your collection. The...".'
    assert want in ex.text("1.1", 1, 1).splitlines()
    ex.update("1.1", "Town", 1, 1, tm, (20, 20), "A", sign=SignReading(1, 0, "Something else"))   # read again
    assert want in ex.text("1.1", 1, 1).splitlines()
    ex.update("1.1", "Town", 1, 1, tm, (20, 20), None, sign=SignReading(2, 0, "TRAINER TIPS"))   # its other half
    assert "(2,0)" not in ex.text("1.1", 1, 1)
    ex.update("1.1", "Town", 1, 1, tm, (20, 20), None)
    for i in range(4):
        ex.update("1.1", "Town", 1, 1, tm, (20, 20), None, sign=SignReading(5 + i, 5, f"Sign {i}"))
        ex.update("1.1", "Town", 1, 1, tm, (20, 20), None)
    line = next(t for t in ex.text("1.1", 6, 5).splitlines() if t.startswith("Signs"))
    assert line == ('Signs read here, nearest first: (6,5) "Sign 1"; (5,5) "Sign 0"; (7,5) "Sign 2"; '
                    'and 2 more further away.')
    assert _sign_text("word " * 30).endswith("...") and len(_sign_text("word " * 30)) <= 63


def test_a_beaten_trainer_is_marked_and_never_offered():
    ex = Explorer()
    tm = window((1, 1), 0, 0, ["....."], (0, 0))
    reading = PeopleReading("1.1", frozenset({3, 4}), frozenset(), None, None, frozenset({3}))
    ex.update("1.1", "Forest", 0, 0, tm, (20, 20), None, reading)
    m = ex.maps["1.1"]
    m.people = {3: Person("bug catcher", "person", 4, 0), 4: Person("bug catcher", "person", 9, 9)}
    ex.update("1.1", "Forest", 0, 0, tm, (20, 20), None, reading)
    text = ex.text("1.1", 0, 0)
    assert "bug catcher (4,0) trainer, already beaten; bug catcher (9,9) not talked to yet." in text
    assert ex.untried_text("1.1", 0, 0).startswith("The bug catcher at (9,9) has not been talked to.")


def test_the_memory_round_trip_and_older_memories_load():
    ex = Explorer()
    m = MapMemory("1.1", "Town", 10, 10, seen={(0, 0)})
    m.exits = {(2, 0): Exit("door", tried=True), (5, 0): Exit("door", used=True, leads_to="Gym", leads_key="3.3")}
    m.people = {3: Person("bug catcher", "person", 4, 0, talked=True, beaten=True)}
    m.signs = {(1, 0): "TRAINER TIPS"}
    ex.maps["1.1"] = m
    saved = json.loads(json.dumps(ex.to_json()))
    fresh = Explorer()
    fresh.merge_json(saved)
    assert fresh.to_json() == ex.to_json() and fresh.text("1.1", 0, 0) == ex.text("1.1", 0, 0)
    back = fresh.maps["1.1"]
    assert back.exits[(2, 0)].tried and back.people[3].beaten and back.signs == {(1, 0): "TRAINER TIPS"}
    # a memory from before WP7.9: seven-item exits, six-item people, no signs
    old = json.loads(json.dumps(saved))
    raw = old["maps"]["1.1"]
    raw["exits"] = [e[:9] for e in raw["exits"]]
    raw["people"] = [p[:7] for p in raw["people"]]
    del raw["signs"]
    older = Explorer()
    older.merge_json(old)
    om = older.maps["1.1"]
    assert not om.exits[(2, 0)].tried and om.exits[(5, 0)].leads_key == "3.3"
    assert not om.people[3].beaten and om.people[3].talked and om.signs == {}
    # merged into a live memory, what was learned stays learned
    older.merge_json(saved)
    assert older.maps["1.1"].exits[(2, 0)].tried and older.maps["1.1"].people[3].beaten
    assert older.maps["1.1"].signs == {(1, 0): "TRAINER TIPS"}
    # a map saved with no sign writes no "signs" key, as before
    assert "signs" not in MapMemory("2.2", "Room", 4, 4).to_json()


# --- the real game ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


def _from_run(adapter, tmp_path):
    """The real run's state (Viridian City, (25,15), after about 1,900 turns) with its memory."""
    shutil.copy(PLACES / "viridian_run.state", tmp_path / "run.state")
    shutil.copy(PLACES / "viridian_run.state.adapter.json", tmp_path / "run.state.adapter.json")
    adapter.explorer.reset()
    adapter.load_checkpoint(tmp_path / "run.state")
    adapter.operator_command("heal")
    return adapter.observe()


def _line(text, start):
    return next((t for t in text.splitlines() if t.startswith(start)), None)


@pytest.mark.rom
def test_rom_walk_lengths_agree_with_the_planner_on_viridian_city(adapter, tmp_path):
    from harness.gen3 import pathfind
    o = _from_run(adapter, tmp_path)
    terrain = pathfind.read_terrain(adapter.bridge, adapter.profile)
    for start in ((o.facts["x"], o.facts["y"]), (21, 0), (36, 21)):      # the middle, the north, behind the ledges
        _same_as_plan(terrain, start, terrain.player_elevation, every=3)   # a third of the tiles each way: 3 s


@pytest.mark.rom
def test_rom_the_marks_on_the_real_memory(adapter, tmp_path):
    o = _from_run(adapter, tmp_path)
    assert o.location == "Viridian City" and (o.facts["x"], o.facts["y"]) == (25, 15)
    plain, marked = o.explored_text, adapter.last_reach_texts[0]
    assert "no way found" not in plain and "steps from here" not in plain
    assert "- door (36,10): not used yet\n" in plain
    exits = marked.splitlines()[marked.splitlines().index("Exits seen here:") + 1:][:8]
    assert exits == [                                                   # WP7.11: every exit, edges included
        "- north edge at x=19..23: leads to Route 2; 18 steps from here to (22,0)",
        "- door (36,10): not used yet; 37 steps from here to (36,11), then walk UP into it",     # 16 straight
        "- door (25,11): leads to Viridian City - House; 3 steps from here to (25,12)",     # WP7.49: full labels
        "- west edge at y=16..19: leads to Route 22; 27 steps from here to (0,17)",
        "- door (25,18): leads to Viridian City - School; 10 steps from here to (25,19)",
        "- door (36,19): leads to Viridian City - Mart; 22 steps from here to (36,20)",
        "- door (26,26): leads to Viridian City - Pokémon Center 1F; 19 steps from here to (26,27)",
        "- south edge at x=22..25: leads to Route 1; 27 steps from here to (22,39)",
    ]
    assert [line.split(";")[0] for line in marked.splitlines()] == [line.split(";")[0] for line in plain.splitlines()]
    assert adapter.last_reach_texts[1] == (
        "Not tried yet here: the door at (36,10) (37 steps from here). "
        "1 person not talked to yet cannot be reached from where you are. "      # WP2.17: the tree at (11,24)
        "The small tree at (18,5) and the small tree at (11,24) have not been checked. "
        "The sign at (20,16) and the sign at (32,10) have not been read.")             # WP7.12: signs seen
    assert estimate_tokens(marked) - estimate_tokens(plain) < 70                # 67 here (13 before WP7.11)
    assert plain == adapter.explorer.text("3.1", 25, 15)              # the plain text has no planner in it
    assert getattr(o, "explored_reach_text", marked) == marked         # when the core takes it (see adapter.py)
    # Where the run's walk_to found no way to the fat man (turn 882): south of the ledges.
    adapter.act([WalkTo(16, 20)])
    o = adapter.observe()
    assert (o.facts["x"], o.facts["y"]) == (16, 20)
    assert "fat man (8,26) not talked to yet; " in o.explored_text or "fat man (8,26) not talked to yet." in o.explored_text
    assert "fat man (8,26) not talked to yet, no way found from here" in adapter.last_reach_texts[0]
    assert "The fat man at (8,26) has not been talked to." in o.untried_text
    assert "1 person not talked to yet cannot be reached from where you are." in adapter.last_reach_texts[1]
    r = adapter.act([WalkTo(8, 26)])
    assert r.feedback == "No way to (8,26) was found from here: a small tree at (11,24) is in the way."  # the small tree


@pytest.mark.rom
def test_rom_a_closed_door_and_a_sign(adapter, tmp_path):
    _from_run(adapter, tmp_path)
    m = adapter.explorer.maps["3.1"]
    assert not m.exits[(36, 10)].tried and m.signs == {}
    adapter.act([WalkTo(36, 10)])                  # a message stops the player below the door
    o = adapter.observe()
    assert "- door (36,10): tried, did not open" in o.explored_text
    assert "the door at (36,10)" not in (o.untried_text or "")
    adapter.act([Press(Button.A)], auto_advance_text=True)       # the game walks the player back
    o = adapter.observe()
    assert o.dialog_text is None and o.facts["y"] == 13 and "tried, did not open" in o.explored_text
    adapter.act([WalkTo(32, 10), Press(Button.A)], auto_advance_text=True)
    o = adapter.observe()
    assert _line(o.explored_text, "Signs read here") == 'Signs read here, nearest first: (32,10) "VIRIDIAN CITY POKéMON GYM".'
    # saved with the checkpoint, and loaded again
    adapter.save_checkpoint(tmp_path / "after.state")
    data = json.loads((tmp_path / "after.state.adapter.json").read_text())
    assert data["exploration"]["maps"]["3.1"]["signs"] == [[32, 10, "VIRIDIAN CITY POKéMON GYM"]]
    from harness.gen3.adapter import Gen3Adapter
    fresh = Gen3Adapter(adapter.bridge)
    fresh.load_checkpoint(tmp_path / "after.state")
    assert fresh.observe().explored_text == adapter.observe().explored_text
