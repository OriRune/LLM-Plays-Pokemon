"""WP7.31: a side seen but for a part of it is not a side not seen, and comes last
(``explore._edge_seen``, ``_Finder.part``, ``Explorer.target``).

Met in the Gemma 4 12B game of Dec 1, 2026, 11:22 (``runs/20261201-112234_*``, ``menu_choice`` on;
fixtures ``tests/fixtures/target/gemma12_names_turn100`` and ``gemma12_names_turn150``, its checkpoints,
and ``gemma12_names_turns_101_150.json``, what it logged on those turns): the player crossed Pallet
Town's north edge into Route 1 at turn 106 and came back at 126, standing on the edge; from then on
"The north side of this place has not been seen: (15,2)" (later (15,3), (19,6), (16,2), (3,5)) was given
on 105 town prompts to turn 300, and "Nothing left here. In Pallet Town (...): the north side has not been
seen." on 35 more in the houses and the lab. The memory had 17 of the 24 columns seen past the north edge;
what was left of the north was 15 tiles of the two top corners. The sentence was false, and a side
(class 2) outranks another place (class 4), so the corners hid Route 1, whose north had not been seen.
The game of 12:34 (same seed, ``menu_choice`` off) did the same with "The south side ... (10,15)" for the
2 tiles past the bottom edge at x=2..3, the bottom row seen whole.

Without the ROM: the rule on made-up fields and on the turn-150 memory. With the ROM (marked ``rom``):
the run's turns 101 to 150 replayed from the turn-100 checkpoint: the game goes as logged, the line is the
logged one to turn 125, and from 126 no line calls the north of Pallet Town not seen.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround
from harness.core.reply import action_from_json
from harness.gen3.explore import SIDES, Exit, Explorer, MapMemory, _edge_seen, _Finder
from tests.test_target import FIELD, _place, _Reach, _target
from tests.test_wp739 import wp739_old_words

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "target"


# --- when a side is seen but for a part of it ------------------------------------------------------

def _north(columns: int, rim: bool = True, closed: bool = False) -> MapMemory:
    """A field 30 x 20 seen in rows 8 to 19, and rows 0 to 7 in the first ``columns`` columns, with the
    tiles past the north edge there (``rim``)."""
    m = MapMemory("2.2", "Field", 30, 20)
    m.seen = {(x, y) for x in range(30) for y in range(8, 20)} | {(x, y) for x in range(columns) for y in range(8)}
    m.rim = {(x, -1) for x in range(columns)} if rim else set()
    if closed:
        m.closed = {"up"}
    return m


def test_a_side_is_seen_but_for_a_part_when_more_than_half_its_edge_line_was_on_screen():
    assert not _edge_seen(_north(15), "up")            # half: still a side not seen
    assert _edge_seen(_north(16), "up")
    assert not _edge_seen(_north(25, rim=False), "up")  # the edge row, but nothing past it: the way on unseen
    assert _edge_seen(_north(25, rim=False, closed=True), "up")   # where no map connects, the last row is enough
    m = _north(25)
    m.rim |= {(-1, y) for y in range(8, 19)}             # 11 rows of 20 past the west edge
    assert _edge_seen(m, "left") and not _edge_seen(m, "right")


# --- the part comes last ---------------------------------------------------------------------------

def _field_and_route(route_north: bool) -> Explorer:
    """The field above with 25 of its 30 columns seen past the north edge (a part of the north left:
    x 25..29), reached by the west edge from a route whose north side was never seen (``route_north``)."""
    ex = Explorer()
    m = _place(ex, "2.2", "Field", FIELD, seen=_north(25).seen)
    m.rim = {(x, -1) for x in range(25)} | {(x, 20) for x in range(30)} | {(x, y) for x in (-1, 30) for y in range(20)}
    m.exits = {(0, 15): Exit("edge", "left", True, "Route", None, "3.19")}
    m.visit = 1
    route = ex.maps["3.19"] = MapMemory("3.19", "Route", 20, 40)
    route.seen = route.stood = {(x, y) for x in range(20) for y in range(10 if route_north else 0, 40)}
    route.reach = {(x, y) for x in range(20) for y in range(40)}     # the planner's walks reach the north too
    route.rim = {(x, y) for x in (-1, 20) for y in range(40)} | {(x, 40) for x in range(20)}
    if not route_north:
        route.rim |= {(x, -1) for x in range(20)}
    route.exits = {(19, 20): Exit("edge", "right", False, None, "Field", None, came_key="2.2")}
    route.visit = 2
    return ex


def test_the_part_left_of_a_side_comes_after_ground_and_another_place_in_true_words():
    ex = _field_and_route(route_north=True)
    t = _target(ex, "2.2", FIELD, (15, 15))
    assert t.kind == "ground"                            # before WP7.31: "The north side ... (x 25..29)"
    ex.maps["2.2"].stood |= {(x, y) for x in range(30) for y in range(20)}
    del ex.held["2.2"]
    t = _target(ex, "2.2", FIELD, (15, 15))
    assert t.text == ("Nothing left here. In Route (through the west edge at y=15, 15 steps from here (west of "
                      "you), then LEFT crosses it): the north side has not been seen.")
    ex = _field_and_route(route_north=False)            # the route has nothing left: the part, last
    ex.maps["2.2"].stood |= {(x, y) for x in range(30) for y in range(20)}
    t = _target(ex, "2.2", FIELD, (15, 15))
    assert t.text == ("Part of the north side of this place has not been seen: (20,4), 16 steps from here "
                      "(north of you), brings more of it into view.")
    assert (t.kind, ex.held["2.2"].cls) == ("side", 5)


def test_another_place_with_only_a_part_left_has_nothing_left():
    ex = _field_and_route(route_north=False)
    ex.maps["2.2"].stood |= {(x, y) for x in range(30) for y in range(20)}
    route = ex.maps["3.19"]
    route.seen = route.stood = {(x, y) for x in range(20) for y in range(40)} - {(0, 0), (1, 0)}
    route.reach = {(x, y) for x in range(20) for y in range(40)}
    route.rim -= {(0, -1), (1, -1)}                     # the route's north: a corner left
    f = _Finder(ex, ex.maps["2.2"], 15, 15, _Reach({(x, y) for x in range(30) for y in range(20)}, (15, 15)))
    assert _edge_seen(route, "up") and f.elsewhere() is None and f.part() is not None
    route.rim -= {(x, -1) for x in range(20)}           # its north seen to row 0 only: a side not seen again
    f = _Finder(ex, ex.maps["2.2"], 15, 15, _Reach({(x, y) for x in range(30) for y in range(20)}, (15, 15)))
    assert f.elsewhere().text.endswith("the north side has not been seen.")


def test_a_held_side_whose_edge_line_comes_into_view_ends_as_reached_not_set_aside():
    ex = Explorer()
    m = _place(ex, "2.2", "Field", FIELD, seen=_north(10).seen)
    m.rim = {(x, -1) for x in range(10)} | {(x, 20) for x in range(30)} | {(x, y) for x in (-1, 30) for y in range(20)}
    t = _target(ex, "2.2", FIELD, (15, 15))
    assert t.text.startswith("The north side of this place has not been seen: ") and ex.held["2.2"].cls == 2
    m.seen |= {(x, y) for x in range(10, 25) for y in range(8)}      # most of it on screen now
    m.rim |= {(x, -1) for x in range(10, 25)}
    ex.acts += 1
    t = _target(ex, "2.2", FIELD, (15, 15))
    assert t.kind == "ground" and ex.targets_done == []


# --- the turn-150 memory of the 11:22 game ------------------------------------------------------------

def _memory(name: str) -> Explorer:
    ex = Explorer()
    ex.merge_json(json.loads((FIX / f"{name}.state.adapter.json").read_text())["exploration"])
    return ex


def test_turn_150_pallet_town_north_is_a_part_and_the_corners_are_what_is_left():
    ex = _memory("gemma12_names_turn150")
    m = ex.maps["3.0"]
    assert (ex.held["3.0"].cls, ex.held["3.0"].ident, ex.held["3.0"].tile) == (2, "up", (15, 2))
    assert [s for s in SIDES if _edge_seen(m, s)] == list(SIDES)   # the west and east: closed, their last columns
    assert sum((x, -1) in m.rim for x in range(24)) == 17


def test_on_the_north_edge_the_line_no_longer_calls_the_north_not_seen():
    """Turn 126's place: on the edge at (12,0), which the same prompt lists as leading to Route 1."""
    ex = _memory("gemma12_names_turn150")
    m = ex.maps["3.0"]
    ex.acts += 1
    t = ex.target("3.0", 12, 0, _Reach(m.reach, (12, 0)))
    assert t.text == "Ground you have not walked: (16,2), 6 steps from here (east of you)."   # logged: "The north side ... (15,2)"
    assert ex.targets_done == []                        # the held north ended as reached, not set aside
    # With the town's ground walked: Route 1, whose north has not been seen, through the edge you stand on.
    m.stood |= set(m.reach)
    del ex.held["3.0"]
    ex.acts += 1
    t = ex.target("3.0", 12, 0, _Reach(m.reach, (12, 0)))
    assert t.text == ("Nothing left here. In Route 1 (through the north edge at x=12..13, where you stand, then "
                      "UP crosses it): the north side has not been seen.")
    # With Route 1 seen too: the corners are trees no walk reaches, so nothing is left (WP7.36; before,
    # "Part of the north side of this place has not been seen: ...").
    del ex.maps["3.19"]
    del ex.held["3.0"]
    ex.acts += 1
    t = ex.target("3.0", 12, 0, _Reach(m.reach, (12, 0)))
    assert t is None
    unseen = {(x, y) for x in range(m.width) for y in range(m.height)} - m.seen
    assert sorted(unseen & m.reach) == [(2, 2), (20, 2), (21, 2)]      # of 21: too few for any screen
    assert ex.maps["3.0"].indoors is False


def test_the_lab_and_the_house_name_route_1_not_the_north_of_pallet_town():
    ex = _memory("gemma12_names_turn150")
    lab = ex.maps["4.3"]
    lab.stood |= lab.reach                               # its ground (3,3), held since act 44, walked
    for key, at, first in (("4.3", (6, 12), "the exit mat at (6,12), where you stand"),
                           ("4.0", (4, 8), "the exit mat at (4,8), where you stand")):
        ex.acts += 1
        t = ex.target(key, *at, _Reach(ex.maps[key].reach, at))
        assert t.text.startswith(f"Nothing left here. In Route 1 (2 exits away, first through {first}"), key
        assert t.text.endswith("the north side has not been seen."), key     # logged: "In Pallet Town (...)"


# --- the real game ----------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


@pytest.mark.rom
def test_rom_turns_101_to_150_no_line_calls_the_north_of_pallet_town_not_seen(adapter):
    """The run's own actions (walk_around and menu_choice on, as it ran): the game goes as logged."""
    log = json.loads((FIX / "gemma12_names_turns_101_150.json").read_text())["turns"]
    adapter.resume(FIX / "gemma12_names_turn100.state")
    seen = {}
    for rec in log:
        o = adapter.observe()
        assert o.location == rec["location"], rec["turn"]
        seen[rec["turn"]] = (o.location, adapter.target_text)
        if rec["skipped"] or not rec["actions"]:
            continue
        r = adapter.act([action_from_json(x, "actions") for x in rec["actions"]], auto_advance_text=True,
                        walk_around=WalkAround(2.0, 4))
        assert wp739_old_words(r.feedback) == rec["feedback"], rec["turn"]   # WP7.39 words
    logged = {rec["turn"]: rec["target_text"] for rec in log}
    assert all(seen[t][1] == logged[t] for t in range(101, 125))          # up to the return: as logged,
    assert seen[125][1].startswith("The north side of this place has not been seen: (8,28), 15 steps")  # (8,29) before WP7.36
    assert seen[126] == ("Pallet Town", "Ground you have not walked: (16,2), 6 steps from here (east of you).")
    town = [t for t in range(126, 151) if seen[t][0] == "Pallet Town"]
    assert len(town) == 17 and all(logged[t].startswith("The north side of this place has not been seen")
                                   for t in town)
    assert all(seen[t][1].startswith("Ground you have not walked: (16,2)") for t in town)
    indoors = [t for t in range(126, 151) if seen[t][1] and seen[t][1].startswith("Nothing left here.")]
    assert indoors == [137, 141] and all("In Route 1 (2 exits away" in seen[t][1] for t in indoors)
