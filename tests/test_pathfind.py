"""The pathfinder (WP7.6): the ``walk_to`` action, from the reply to the game and back.

Without the ROM: the planner on maps drawn as text (ledges one way, warps only as the
target, people where they stand and where they just were, counters, levels), the reply
parser, the rules text (a snapshot with the switch on; every other snapshot is unchanged),
the history lines, the turn log and the config.

With the ROM (``rom``): walks through ``Gen3Adapter.act`` from the scenario states, each
checked against RAM and with its exact feedback line; a short soak
(tests/fixtures/pathfind/soak.py, the long one is run by hand); and a run on the real game
with a scripted model whose walks ``python -m harness replay`` reproduces.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from harness.core.config import Config, ConfigError, HelpConfig, PRESETS
from harness.core.interfaces import ActResult, Button, Press, WalkTo
from harness.core.loop import describe_presses
from harness.core.memory import History, HistoryEntry
from harness.core.reply import (
    REPLY_SCHEMA,
    InvalidReply,
    action_from_json,
    action_json,
    parse_reply,
    reply_schema,
    retry_message,
)
from harness.core.runlog import TurnRecord
from harness.gen3 import pathfind
from harness.gen3.pathfind import Body, Terrain, plan, target_kind
from harness.gen3.tilemap import DIRECTIONS, LEDGE, PRESS_WARP
from tests.test_prompt import ADAPTER_TEXT, build, check_snapshot, make_config

ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"
READER = ROOT / "tests" / "fixtures" / "reader"
FIXTURES = ROOT / "tests" / "fixtures" / "pathfind"


# --- A map drawn as text ------------------------------------------------------------------

class TextTerrain(Terrain):
    """``rows`` in the tile-map symbols (``X`` mats press ``mats[(x, y)]``, default down;
    ``P`` is someone standing there). ``levels`` gives tile elevations by symbol
    (default 3); a tile on another level than the player's (not 0 or 15) is blocked."""

    def __init__(self, rows, *, mats=None, levels=None, bodies=()):
        self.rows = [r.replace(" ", "") for r in rows]
        self.width, self.height = len(self.rows[0]), len(self.rows)
        self.mats = mats or {}
        self.levels = levels or []
        people = [Body((x, y), (x, y), 3) for y, r in enumerate(self.rows) for x, c in enumerate(r) if c == "P"]
        self.bodies = tuple(people) + tuple(bodies)

    def _char(self, x, y):
        c = self.rows[y][x]
        return "." if c in "P@" else c

    def tile(self, x, y, elevation):
        c = self._char(x, y)
        level = self.elevation(x, y)
        if c in ".," and elevation not in (0,) and level not in (0, 15) and level != elevation:
            return "#", None
        return c, (self.mats.get((x, y), "down") if c == PRESS_WARP else None)

    def elevation(self, x, y):
        if self.levels:
            return int(self.levels[y].replace(" ", "")[x], 16)
        return 3

    def closed(self, a, direction):
        return False

    def start(self):
        for y, r in enumerate(self.rows):
            if "@" in r:
                return (r.index("@"), y)
        raise AssertionError("no @")


def route(terrain, target, elevation=3):
    r = plan(terrain, terrain.start(), elevation, target)
    return None if r is None else (r.kind, r.stand, r.face, "".join(s.direction[0].upper() for s in r.steps),
                                   [s.kind for s in r.steps])


def test_arrive_takes_the_shortest_way_and_is_deterministic():
    t = TextTerrain(["#####",
                     "#@..#",
                     "#.#.#",
                     "#...#",
                     "#####"])
    assert route(t, (3, 3)) == ("arrive", (3, 3), None, "DDRR", ["move"] * 4)   # ties: down before right
    assert route(t, (3, 3)) == route(t, (3, 3))
    assert route(t, (1, 1)) == ("arrive", (1, 1), None, "", [])
    assert target_kind(t, (9, 9), 3) == "off_map" and plan(t, (1, 1), 3, (9, 9)) is None
    assert target_kind(t, (-1, 2), 3) == "off_map"


def test_equal_ways_prefer_less_tall_grass():
    t = TextTerrain(["@,,.",
                     "...."])
    assert route(t, (3, 0))[3] == "RRR"     # the shortest way wins, grass or not
    t = TextTerrain(["@,.",
                     "..."])
    assert route(t, (2, 1))[3] == "DRR"     # of the ways of the same length, the one without grass


def test_a_ledge_is_jumped_down_and_never_climbed():
    t = TextTerrain(["#...#",
                     "#v.v#",
                     "#.#.#",
                     "#@#.#"])
    # the left column is closed above by a ledge: no way up from inside it
    assert route(t, (1, 0)) is None and route(t, (3, 0)) is None
    closed = TextTerrain(["#.#",
                          "#v#",
                          "#@#"])
    assert route(closed, (1, 0)) is None                   # up a ledge: no way
    down = TextTerrain(["#@#",
                        "#v#",
                        "#.#"])
    assert route(down, (1, 2)) == ("arrive", (1, 2), None, "D", ["jump"])


def test_the_way_round_a_ledge():
    t = TextTerrain(["#...#",
                     "#v#.#",
                     "#@..#"])
    assert route(t, (1, 0)) == ("arrive", (1, 0), None, "RRUULL", ["move"] * 6)


def test_warps_only_as_the_target():
    t = TextTerrain(["#D###",
                     "#.E.#",
                     "#@..#"])
    # the stairs tile E is never stepped on on the way
    assert route(t, (3, 1)) == ("arrive", (3, 1), None, "RRU", ["move"] * 3)
    # a door is entered by walking up into it
    assert route(t, (1, 0)) == ("warp", (1, 1), None, "UU", ["move", "warp"])
    # stairs: step onto them (the press that steps on is the warp)
    assert route(t, (2, 1)) == ("warp", (1, 1), None, "UR", ["move", "warp"])


def test_an_exit_mat_is_crossed_but_never_pressed_toward_its_edge():
    t = TextTerrain(["#@#",
                     "#X#",
                     "#.#"], mats={(1, 1): "down"})
    assert route(t, (1, 2)) is None                        # down on the mat would leave the place
    across = TextTerrain(["@X.",
                          "###"], mats={(1, 0): "down"})
    assert route(across, (2, 0)) == ("arrive", (2, 0), None, "RR", ["move", "move"])
    assert route(across, (1, 0)) == ("warp", (1, 0), None, "RD", ["move", "warp"])


def test_beside_a_person_sign_or_wall_is_the_nearest_tile_turned_toward_it():
    t = TextTerrain(["#####",
                     "#.P.#",
                     "#...#",
                     "#@..#"])
    assert route(t, (2, 1)) == ("beside", (1, 1), "right", "UU", ["move", "move"])
    s = TextTerrain(["#S#",
                     "#.#",
                     "#@#"])
    assert route(s, (1, 0)) == ("beside", (1, 1), "up", "U", ["move"])
    wall = TextTerrain(["@.", ".."])
    assert route(TextTerrain(["@#"]), (1, 0)) == ("beside", (0, 0), "right", "", [])
    assert target_kind(wall, (1, 1), 3) == "arrive"


def test_a_walk_beside_a_ledge_never_jumps_it_when_it_can_stand_on_its_jump_side():
    """WP7.34 F3 (Dec 1, 2026, Route 1 T189: walk_to the ledge (19,20) from (19,16) jumped it and stood
    below it, throwing away the way back). Beside a ledge from its jump side the walk stands without
    turning toward it (the turn would jump it): no face."""
    t = TextTerrain(["@..",
                     "#v#",
                     "#.#"])
    r = plan(t, (0, 0), 3, (1, 1))
    assert (r.kind, r.stand, r.face, [s.kind for s in r.steps]) == ("beside", (1, 0), None, ["move"])
    lone = TextTerrain(["#@#",
                        "#v#",
                        "#.#"])
    r = plan(lone, (1, 0), 3, (1, 1))
    assert (r.stand, r.face, [s.kind for s in r.steps]) == ((1, 0), None, [])
    # from below, the tile below is the nearest and is faced as before
    below = TextTerrain(["#.#",
                         "#v#",
                         "#.#",
                         "#@#"])
    r = plan(below, (1, 3), 3, (1, 1))
    assert (r.stand, r.face, [s.kind for s in r.steps]) == ((1, 2), "up", ["move"])


def test_a_walk_beside_something_takes_no_ledge_when_a_way_without_one_exists():
    """Of the tiles beside a target that cannot be stood on, one reached without a jump is chosen over
    a nearer one reached by a jump (a ledge is one way)."""
    t = TextTerrain(["@...",
                     "vv.#",
                     "...S",
                     "####"])
    r = plan(t, (0, 0), 3, (3, 2))          # the sign: beside it from (2,2) facing right
    assert [s.kind for s in r.steps] == ["move"] * 4 and (r.stand, r.face) == ((2, 2), "right")
    one_way = TextTerrain(["@..#",
                           "vvv#",
                           "...S",
                           "####"])
    r = plan(one_way, (0, 0), 3, (3, 2))    # only over a ledge: it is jumped
    assert "jump" in [s.kind for s in r.steps] and (r.stand, r.face) == ((2, 2), "right")


def test_never_beside_on_an_exit_mat_facing_its_way_out():
    # met in the soak: a wall just below the exit mat the player stands on. Turning down there
    # would leave the building, so the walk stands beside the wall elsewhere
    t = TextTerrain(["....",
                     "#.X.",
                     "#.S#"])
    r = plan(t, (2, 1), 3, (2, 2))
    assert (r.kind, r.stand, r.face, [s.direction for s in r.steps]) == ("beside", (1, 2), "right", ["left", "down"])
    wall = TextTerrain(["#.X.#",
                        "#####"])
    r = plan(wall, (2, 0), 3, (2, 1))
    assert r is None            # the only tile beside it is the mat, facing its way out


def test_across_a_counter_from_someone_behind_it():
    t = TextTerrain(["#P#",
                     "#C#",
                     "#.#",
                     "#@#"])
    assert route(t, (1, 0)) == ("across", (1, 2), "up", "U", ["move"])
    # a counter with nobody behind it is just a thing to stand beside
    empty = TextTerrain(["#.#", "#C#", "#.#", "#@#"])
    assert route(empty, (1, 1)) == ("beside", (1, 2), "up", "U", ["move"])


def test_people_block_where_they_stand_and_where_they_just_were():
    t = TextTerrain(["@..",
                     "...",
                     "..."], bodies=(Body((1, 0), (1, 1), 3),))
    r = plan(t, (0, 0), 3, (2, 0))
    tiles = {s.to for s in r.steps}
    assert (1, 0) not in tiles and (1, 1) not in tiles and r.stand == (2, 0)
    # someone on another level does not block; level 0 is compatible with everything
    other = TextTerrain(["@.."], bodies=(Body((1, 0), (1, 0), 4),))
    assert route(other, (2, 0))[3] == "RR"
    zero = TextTerrain(["@..", "..."], bodies=(Body((1, 0), (1, 0), 0),))
    assert route(zero, (2, 0))[3] != "RR"


def test_levels_change_on_stairs_and_block_on_the_way():
    # a platform on level 4, reached only over a tile of level 15 (keeps the level) next to level 0
    t = TextTerrain(["@...",
                     "....",
                     "...."],
                    levels=["3344",
                            "3304",
                            "3304"])
    r = plan(t, (0, 0), 3, (3, 0))
    assert r is not None and r.steps[-1].elevation == 4
    assert [s.to for s in r.steps][:2] in ([(0, 1), (1, 1)], [(1, 0), (1, 1)])  # through the level-0 tile
    walled = TextTerrain(["@..."], levels=["3344"])
    assert plan(walled, (0, 0), 3, (3, 0)) is None          # 3 -> 4 directly: blocked


# --- The reply ----------------------------------------------------------------------------

def body(actions, **extra):
    return json.dumps({"reasoning": "r", "actions": actions, **extra})


def test_walk_to_is_parsed_only_with_the_switch_on():
    text = body([{"walk_to": [34, 11]}, {"button": "A"}])
    parsed = parse_reply(text, pathfinder=True)
    assert parsed.presses == (WalkTo(34, 11), Press(Button.A))
    with pytest.raises(InvalidReply) as off:
        parse_reply(text)
    assert off.value.reason == "missing_field"            # as any unknown item today
    assert parse_reply(body([{"walk_to": [-1, 99]}]), pathfinder=True).presses == (WalkTo(-1, 99),)


@pytest.mark.parametrize("item, reason", [
    ({"walk_to": [1]}, "bad_type"),
    ({"walk_to": [1, 2, 3]}, "bad_type"),
    ({"walk_to": [1.0, 2]}, "bad_type"),
    ({"walk_to": [True, 2]}, "bad_type"),
    ({"walk_to": ["1", 2]}, "bad_type"),
    ({"walk_to": {"x": 1, "y": 2}}, "bad_type"),
    ({"walk_to": [1, 2], "count": 2}, "extra_field"),
    ({"walk_to": [1, 2], "button": "A", "x": 1}, "extra_field"),  # walk + button alone is the walk then the press (WP8.16)
])
def test_a_bad_walk_to_is_an_invalid_reply(item, reason):
    with pytest.raises(InvalidReply) as err:
        parse_reply(body([item]), pathfinder=True)
    assert err.value.reason == reason


def test_a_walk_counts_as_one_press():
    ok = [{"walk_to": [1, 2]}, {"button": "UP", "count": 11}]
    assert len(parse_reply(body(ok), pathfinder=True).presses) == 2
    over = parse_reply(body(ok + [{"walk_to": [3, 4]}]), pathfinder=True)  # 13: the last walk is left out (WP8.15)
    assert len(over.presses) == 2 and over.presses_cut == (13, 12)


def test_schema_and_retry_message():
    assert reply_schema(pathfinder=False) is REPLY_SCHEMA
    items = reply_schema(pathfinder=True)["properties"]["actions"]["items"]
    assert items["anyOf"][0] == REPLY_SCHEMA["properties"]["actions"]["items"]
    assert items["anyOf"][1]["required"] == ["walk_to"]
    error = InvalidReply("not_json", "x")
    assert '"walk_to"' in retry_message(error, pathfinder=True) and "walk_to" not in retry_message(error)


def test_actions_as_text_and_json():
    acts = (WalkTo(36, 20), Press(Button.A), Press(Button.UP, 3))
    assert describe_presses(acts) == "walk to (36,20), A, UP x3"
    for a in acts + (Button.B,):
        assert action_from_json(json.loads(json.dumps(action_json(a))), "x") == a
    with pytest.raises(ValueError):
        action_from_json({"walk_to": [1, True]}, "x")


# --- Rules text, history lines, turn log, config -----------------------------------------

def test_rules_text_with_the_switch_on_and_the_snapshot(tmp_path):
    on = build(make_config("baseline", pathfinder=True), tmp_path)
    off = build(make_config("baseline"), tmp_path)
    rules = on.messages[0]["content"]
    assert '{"walk_to": [x, y]}' in rules and '[{"walk_to": [12, 7]}, {"button": "A"}]' in rules
    assert "A count of 3 is 3 presses, and a walk is 1." in rules
    assert "walk_to" not in off.messages[0]["content"]
    assert on.messages[1:] == off.messages[1:]              # only the rules change
    check_snapshot("pathfinder", on.text)


def _entry(turn, requested, executed, stop, feedback):
    return HistoryEntry(turn, tuple(requested), tuple(executed), stop, feedback)


def test_history_lines_with_walks(tmp_path):
    config = make_config("baseline", pathfinder=True)
    h = History.from_config(config)
    h.add(_entry(1, [WalkTo(36, 20), Press(Button.A)], [WalkTo(36, 20), Button.A], None,
                 "Walked 9 steps to (35,20), next to (36,20), facing right, then a dialog opened."))
    h.add(_entry(2, [WalkTo(36, 5), Press(Button.A)], [WalkTo(36, 5)], "walk_failed",
                 "No way to (36,5) was found from here."))
    h.add(_entry(3, [Press(Button.UP, 2), WalkTo(3, 4)], [Button.UP, Button.UP, WalkTo(3, 4)], "mode_changed",
                 "Moved 2 steps up, then walked 6 of 14 steps toward (3,4), then a battle started (wild Pidgey Lv 3)."))
    lines = dict(build(config, tmp_path, history=h).sections)["history"].splitlines()[1:]
    assert lines[0] == ("Turn 1: asked walk to (36,20), A. Ran all of it. Result: Walked 9 steps to (35,20), "
                        "next to (36,20), facing right, then a dialog opened.")
    assert lines[1] == ("Turn 2: asked walk to (36,5), A. Ran walk to (36,5), stopped early (walk_failed). "
                        "Result: No way to (36,5) was found from here.")
    assert lines[2].startswith("Turn 3: asked UP x2, walk to (3,4). Ran UP x2, walk to (3,4), stopped early (mode_changed).")


def test_turn_log_round_trip_with_walks():
    record = TurnRecord(turn=1, time="t", frame=0, mode="overworld", prompt="p", reply_raw="{}",
                        actions=(WalkTo(3, 4), Press(Button.A)), presses_requested=2,
                        executed=(WalkTo(3, 4), Button.A), stop_event=None, feedback="f")
    data = json.loads(json.dumps(record.to_json()))
    assert data["actions"] == [{"walk_to": [3, 4]}, {"button": "A", "count": 1}]
    assert data["executed"] == [{"walk_to": [3, 4]}, "A"]
    back = TurnRecord.from_json(data)
    assert back.actions == record.actions and back.executed == record.executed
    data["executed"] = [{"button": "A", "count": 1}]
    with pytest.raises(ValueError):
        TurnRecord.from_json(data)


def test_config_pathfinder_is_opt_in_and_needs_coordinates():
    assert all(not values["pathfinder"] for values in PRESETS.values())
    assert HelpConfig(preset="baseline", pathfinder=True).pathfinder is True
    assert HelpConfig(preset="full", pathfinder=True).pathfinder is True
    assert HelpConfig(preset="baseline", pathfinder=True, ram_facts=False, tile_grid=True).pathfinder is True
    with pytest.raises(ConfigError, match="help.pathfinder needs help.ram_facts or help.tile_grid"):
        HelpConfig(preset="baseline", pathfinder=True, ram_facts=False)
    with pytest.raises(ConfigError, match="help.pathfinder needs"):
        HelpConfig(preset="pixels_only", pathfinder=True)
    assert Config(help=HelpConfig(preset="baseline")).help.pathfinder is False


# --- On the real game ---------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


def act(adapter, state: Path, actions, auto=False, idle=0) -> tuple[ActResult, object]:
    adapter.bridge.load_state(state)
    adapter.executor.settled, adapter.executor.last_settle = False, None
    if idle:
        adapter.bridge.step(idle)
    result = adapter.act(actions, auto_advance_text=auto)
    facts, _ = adapter.executor.facts()
    return result, facts


def walks(result):
    return result.details["walks"]


@pytest.mark.rom
def test_rom_across_pallet_town(adapter):
    r, f = act(adapter, STATES / "s2_pallet_outdoors.state", [WalkTo(15, 15)])
    assert r.feedback == "Walked 16 steps to (15,15)."
    assert (f.snapshot.x, f.snapshot.y) == (15, 15) and f.location == "Pallet Town" and f.mode == "overworld"
    assert r.executed == (WalkTo(15, 15),) and r.requested == 1 and r.stop_event is None
    (w,) = walks(r)
    assert w["ended"] == "arrived" and w["kind"] == "arrive" and w["paths"] == ["DDRRRRDDDDDRRRRR"]


@pytest.mark.rom
def test_rom_into_a_door_a_stairs_tile_and_onto_an_exit_mat(adapter):
    r, f = act(adapter, STATES / "s2_pallet_outdoors.state", [WalkTo(16, 13), Press(Button.A)])
    assert r.feedback == ("Walked 16 steps to the door at (16,13) and went through it into Pallet Town - Professor "
                          "Oak's Lab. The place changed after the walk_to, so the action you sent after it was not "
                          "run.")                                                   # WP7.48
    assert f.location == "Pallet Town - Professor Oak's Lab" and r.stop_event == "map_changed"
    assert r.executed == (WalkTo(16, 13),)                   # the A after it is dropped: a new place
    r, f = act(adapter, STATES / "s1_bedroom.state", [WalkTo(10, 2)])
    assert r.feedback == "Walked 8 steps to the stairs at (10,2) and went through it into Pallet Town - your house 1F."
    r, f = act(adapter, READER / "lab_pokedex.state", [WalkTo(6, 12)])
    assert r.feedback == "Walked 8 steps to the exit at (6,12) and went through it into Pallet Town."
    assert (f.snapshot.x, f.snapshot.y) == (16, 14)


@pytest.mark.rom
def test_rom_to_a_person_then_a_talks(adapter):
    r, f = act(adapter, STATES / "s2_pallet_outdoors.state", [WalkTo(13, 17), Press(Button.A)])
    assert r.feedback == "Walked 15 steps to (12,17), next to (13,17), facing right, then a dialog opened."
    assert r.executed == (WalkTo(13, 17), Button.A) and r.stop_event is None
    assert f.mode_state.detail == "dialog" and f.dialog_text == "Technology is incredible!"
    # with auto-advance the talk is paged and shown
    r, f = act(adapter, STATES / "s2_pallet_outdoors.state", [WalkTo(13, 17), Press(Button.A)], auto=True)
    assert f.mode == "overworld" and r.seen_text and "Technology is incredible!" in r.seen_text[0]
    # across a counter: the Mart clerk
    r, f = act(adapter, READER / "viridian_mart_shopping.state", [WalkTo(2, 3), Press(Button.A)])
    assert r.feedback.startswith("You are at (4,3), across the counter from (2,3), facing left, then a choice menu appeared.")
    assert f.mode_state.detail == "multichoice"


@pytest.mark.rom
def test_rom_down_a_ledge_and_not_up_it(adapter):
    adapter.bridge.load_state(READER / "r1_potion.state")
    adapter.executor.settled, adapter.executor.last_settle = False, None
    result, details, records = adapter.executor.run([WalkTo(3, 32)])
    facts, _ = adapter.executor.facts()
    assert result.feedback == ("Walked 6 steps to (3,32). On the way you jumped down the ledge at (3,31): it can "
                               "only be jumped down from above.") and (facts.snapshot.x, facts.snapshot.y) == (3, 32)
    assert details["walks"][0]["paths"] == ["DDLLLD"] and details["walks"][0]["ledges"] == [[3, 31, "down"]]
    last = records[-1]           # the last press jumps the ledge at (3,31): two tiles in one press
    assert (last.before.snapshot.y, last.after.snapshot.y) == (30, 32)
    # back up: the ledge is not climbed, the way goes round through the gap at x=6
    result, details, records = adapter.executor.run([WalkTo(3, 29)])
    facts, _ = adapter.executor.facts()
    (w,) = details["walks"]
    assert (facts.snapshot.x, facts.snapshot.y) == (3, 29) and w["ended"] == "arrived" and w["steps"] == 9
    assert all(r.before.snapshot.y - r.after.snapshot.y <= 1 for r in records)       # never a jump up
    assert not any(r.before.snapshot.x <= 5 and r.before.snapshot.y == 32 and r.button == Button.UP for r in records)


@pytest.mark.rom
def test_rom_around_someone_who_moves_into_the_way(adapter):
    # the Mart clerk walks off after giving the Potion and crosses the planned way: plan again
    r, f = act(adapter, READER / "r1_potion.state", [WalkTo(3, 32), WalkTo(3, 29)])
    first, second = walks(r)
    assert second["replans"] == 1 and len(second["paths"]) == 2 and second["ended"] == "arrived"
    assert r.feedback == ("Walked 6 steps to (3,32), then walked 9 steps to (3,29). On the way you jumped down the "
                          "ledge at (3,31): it can only be jumped down from above.")
    assert (f.snapshot.x, f.snapshot.y) == (3, 29)


@pytest.mark.rom
def test_rom_through_grass_until_a_battle(adapter):
    r, f = act(adapter, STATES / "fx_route1_overworld.state", [WalkTo(12, 30), Press(Button.A)])
    assert r.feedback == ("Walked 10 of 17 steps toward (12,30), then a battle started (wild Pidgey Lv 2). "
                          "The walk was cut short by a battle: once it is over, send the same walk_to again to go on. "  # WP7.42
                          "A battle started after the walk_to, so the action you sent after it was not run.")  # WP7.48
    assert r.stop_event == "mode_changed" and f.mode == "battle" and r.executed == (WalkTo(12, 30),)


@pytest.mark.rom
def test_rom_unreachable_and_off_the_map(adapter):
    r, f = act(adapter, STATES / "fx_route1_overworld.state", [WalkTo(5, 37), Press(Button.A)])
    assert r.feedback == ("No way to (5,37) was found from here: that tile can be stood on, but nothing on this map "
                          "connects it to where you are. The action you sent after it was not run either.")  # WP7.48
    assert r.stop_event == "walk_failed" and r.executed == (WalkTo(5, 37),) and (f.snapshot.x, f.snapshot.y) == (12, 39)
    r, f = act(adapter, STATES / "s2_pallet_outdoors.state", [WalkTo(60, 3)])
    assert r.feedback == "(60,3) is not in this place, which goes from (0,0) to (23,19)." and r.stop_event is None  # WP7.12
    assert walks(r)[0]["ended"] == "off_map" and (f.snapshot.x, f.snapshot.y) == (6, 8)


@pytest.mark.rom
def test_rom_not_free_to_walk(adapter):
    r, f = act(adapter, STATES / "fx_dialog_open.state", [WalkTo(5, 8), Press(Button.A)])
    assert r.feedback == ("Could not walk to (5,8) because text is on the screen. The action you sent after it "
                          "was not run either.")                                    # WP7.48
    assert r.stop_event == "walk_failed" and r.executed == (WalkTo(5, 8),) and f.mode_state.detail == "dialog"
    r, f = act(adapter, STATES / "fx_wild_battle_menu.state", [WalkTo(5, 7)])
    assert r.feedback == "Could not walk to (5,7) because a battle is on." and f.mode == "battle"
    r, f = act(adapter, STATES / "fx_start_menu.state", [WalkTo(5, 7)])
    assert r.feedback == "Could not walk to (5,7) because a menu is open: the start menu (B leaves it)."  # WP7.86


@pytest.mark.rom
def test_rom_a_block_before_a_walk_ends_the_sequence_but_a_press_still_runs(adapter):
    # bedroom (6,6): three steps left, then a wall at (2,6). The walk after it is a move, so it
    # does not go after the block
    r, f = act(adapter, STATES / "s1_bedroom.state", [Press(Button.LEFT, 5), WalkTo(8, 8)])
    assert r.executed == (Button.LEFT,) * 4 and r.stop_event == "blocked" and "walks" not in r.details
    assert (f.snapshot.x, f.snapshot.y) == (3, 6)
    # an A between the block and the walk still runs, and so does the walk after it
    r, f = act(adapter, STATES / "s1_bedroom.state", [Press(Button.LEFT, 5), Press(Button.A), WalkTo(8, 8)])
    assert r.executed == (Button.LEFT,) * 4 + (Button.A, WalkTo(8, 8)) and r.stop_event is None
    assert r.details["skipped_after_block"] == [4] and (f.snapshot.x, f.snapshot.y) == (8, 8)
    assert r.feedback.endswith("then walked 7 steps to (8,8).")


@pytest.mark.rom
def test_rom_short_soak(rom_path):
    import subprocess
    import sys
    import os
    env = {**os.environ, "SDL_VIDEODRIVER": "dummy", "POKEMON_ROM": str(rom_path)}
    out = subprocess.run([sys.executable, str(FIXTURES / "soak.py"), "--walks", "40", "--seed", "7"],
                         capture_output=True, text=True, env=env, timeout=600)
    assert out.returncode == 0, out.stdout + out.stderr
    assert re.search(r"failures: 0, disagreements: \d+", out.stdout)


def _turn(actions):
    return json.dumps({"reasoning": "scripted", "actions": actions})


@pytest.mark.rom
def test_rom_a_trial_with_walks_replays(tmp_path, rom_path, capsys):
    from harness.__main__ import main
    from harness.core.runlog import read_trial
    from tests.test_loop import ScriptedModel

    cfg = tmp_path / "cfg.toml"
    cfg.write_text(
        f'[model]\nname = "walker"\n'
        f'[run]\nrom_path = "{rom_path}"\nruns_dir = "{tmp_path / "runs"}"\nscenario = "s2"\ntrials = 1\n'
        'base_seed = 3\nmax_idle_frames = 0\ncheckpoint_interval = 50\n'
        '[help]\npreset = "full"\npathfinder = true\n'
    )
    script = [
        _turn([{"walk_to": [13, 17]}, {"button": "A"}]),
        _turn([{"walk_to": [60, 3]}]),
        _turn([{"button": "UP"}, {"walk_to": [3, 3]}]),
        _turn([{"walk_to": [16, 13]}, {"button": "A"}]),
        _turn([{"walk_to": [6, 4]}]),
    ]
    model = ScriptedModel(script)
    assert main(["run", str(cfg), "--budget", "5"], model_factory=lambda c: model) == 0, capsys.readouterr().err
    run = max((p for p in (tmp_path / "runs").iterdir() if p.is_dir()), key=lambda p: p.name)
    data = read_trial(run / "trial_1")
    recs = data.records
    assert [r.actions[0] for r in recs] == [WalkTo(13, 17), WalkTo(60, 3), Press(Button.UP), WalkTo(16, 13), WalkTo(6, 4)]
    assert recs[0].executed == (WalkTo(13, 17), Button.A)
    assert recs[1].feedback == "(60,3) is not in this place, which goes from (0,0) to (23,19)."
    assert recs[3].stop_event == "map_changed" and "went through it into Pallet Town - Professor Oak's Lab" in recs[3].feedback
    assert all("walks" in r.extra["act_details"] for r in recs)
    assert '{"walk_to": [x, y]}' in recs[0].prompt
    assert "Turn 1: asked walk to (13,17), A. Ran all of it. Result: Walked" in recs[1].prompt
    assert schema_free(model)
    capsys.readouterr()
    assert main(["replay", str(run / "trial_1")]) == 0
    assert "Trial reproduces: 5 turns replayed" in capsys.readouterr().out


def schema_free(model) -> bool:
    """The scripted model got no schema (json_schema is off by default), as with Strata."""
    return all(c["schema"] is None for c in model.calls)


def test_direction_tables_agree():
    assert set(DIRECTIONS) == set(pathfind.ORDER) and set(LEDGE) == set(pathfind.ORDER)
