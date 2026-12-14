"""WP7.20: walks plan around the memory's stops and around people not loaded near the screen.

(A) The exploration memory knew the old man's stop at (22,11) of Viridian City (WP7.19), but the
walk executor planned straight over it, so a ``walk_to`` past it walked into the script and was
pushed back. Now every plan of a walk keeps off the stops in force, and when only a way over one
exists it still walks (a stop can end without a flag we watch) and the feedback says so.

(B) The planner knew people only from ``gObjectEvents``, which holds the objects near the screen,
so a walk could run into someone who came into view. Now the map's object templates in the save
block give the others, kept off where a way exists.

Without the ROM: ``pathfind.plan_avoiding`` and ``choose_exit`` on maps drawn as text, and the
feedback sentence. With the ROM (``rom``): template tiles against live positions on three maps, and
walks through ``Gen3Adapter.act`` from the WP7.19 Viridian City checkpoint and the S5 state.
"""
from __future__ import annotations

import itertools
import struct
from pathlib import Path

import pytest

from harness.core.interfaces import WalkTo
from harness.gen3 import pathfind
from harness.gen3.actions import WalkRun, _over_stop_sentences, choose_exit
from harness.gen3.explore import StopInfo
from harness.gen3.pathfind import Body, plan, plan_avoiding
from harness.gen3.places import Link
from tests.test_pathfind import TextTerrain

ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"
STOPS = ROOT / "tests" / "fixtures" / "stops"
FORBID = "I absolutely forbid you from going through here!"

# Two ways north: through the gap at (2,2) (shorter) or round by the gap at (6,2).
TWO = TextTerrain(["#########",
                   "#.......#",
                   "##.###.##",
                   "#.......#",
                   "#.@.....#",
                   "#########"])
# One way north, through (4,2).
ONE = TextTerrain(["#########",
                   "#.......#",
                   "####.####",
                   "#.......#",
                   "#...@...#",
                   "#########"])


def _path(route):
    return "".join(s.direction[0].upper() for s in route.steps)


def _tiles(route):
    return [s.to for s in route.steps]


# --- the planner -----------------------------------------------------------------------------------

def test_a_stop_is_walked_around_when_another_way_exists():
    start = TWO.start()
    assert (2, 2) in _tiles(plan(TWO, start, 3, (2, 1)))               # plain: through the near gap
    p = plan_avoiding(TWO, start, 3, (2, 1), [(2, 2)])
    assert p.avoided == "stops" and (2, 2) not in _tiles(p.route)
    assert (6, 2) in _tiles(p.route) and pathfind.crossed(p.route, [(2, 2)]) is None
    assert TWO.bodies == ()                                            # the terrain is left as it was


def test_with_no_other_way_the_plain_way_is_taken_and_crossed_names_the_stop():
    start = ONE.start()
    p = plan_avoiding(ONE, start, 3, (4, 1), [(4, 2)])
    assert p.avoided == "plain" and p.route == plan(ONE, start, 3, (4, 1))
    assert pathfind.crossed(p.route, [(4, 2)]) == (4, 2)
    # the stop itself as the target: not avoided there (what the target means never changes)
    p = plan_avoiding(ONE, start, 3, (4, 2), [(4, 2)])
    assert p.route.kind == "arrive" and p.route.stand == (4, 2) and p.avoided == "plain"


def test_people_off_the_screen_are_kept_off_but_never_close_the_only_way():
    start = TWO.start()
    TWO.soft = (Body((2, 2), (2, 2), 3),)
    try:
        p = plan_avoiding(TWO, start, 3, (2, 1))
        assert p.avoided == "unloaded" and (2, 2) not in _tiles(p.route)
        assert (2, 2) in _tiles(plan(TWO, start, 3, (2, 1)))           # plan itself ignores them
        TWO.soft = (Body((2, 2), (2, 2), 3), Body((6, 2), (6, 2), 3))  # both gaps: the plain way
        p = plan_avoiding(TWO, start, 3, (2, 1))
        assert p.avoided == "plain" and p.route == plan(TWO, start, 3, (2, 1))
        TWO.soft = (Body((2, 1), (2, 1), 3),)                          # someone on the target: still arrive
        p = plan_avoiding(TWO, start, 3, (2, 1))
        assert p.route.kind == "arrive" and p.route.stand == (2, 1)
    finally:
        TWO.soft = ()


def test_the_order_of_tries_stops_and_people_then_people_then_stops_then_plain():
    start = TWO.start()
    TWO.soft = (Body((6, 2), (6, 2), 3),)
    try:
        # the stop closes the near gap, someone off the screen the far one: people first, over the stop
        p = plan_avoiding(TWO, start, 3, (2, 1), [(2, 2)])
        assert p.avoided == "unloaded" and pathfind.crossed(p.route, [(2, 2)]) == (2, 2)
        TWO.soft = (Body((3, 3), (3, 3), 3),)                          # off both ways that matter
        p = plan_avoiding(TWO, start, 3, (2, 1), [(2, 2)])
        assert p.avoided == "stops+unloaded" and (6, 2) in _tiles(p.route)
    finally:
        TWO.soft = ()


def test_nothing_to_avoid_on_the_way_leaves_every_plan_as_it_was():
    """An obstacle off the chosen walk changes neither its length nor the order the search meets
    its tiles in: for every target and every single obstacle off the plain way, the same way."""
    t = TextTerrain(["##########",
                     "#........#",
                     "#.##.##..#",
                     "#....#...#",
                     "#.#.@..#.#",
                     "#........#",
                     "##########"])
    start = t.start()
    open_tiles = [(x, y) for y in range(t.height) for x in range(t.width) if t.tile(x, y, 3)[0] == "."]
    checked = 0
    for target, other in itertools.product(open_tiles, open_tiles):
        base = plan(t, start, 3, target)
        if base is None or other in _tiles(base) or other in (target, start):
            continue
        t.soft = (Body(other, other, 3),)
        assert plan_avoiding(t, start, 3, target).route == base
        assert plan_avoiding(t, start, 3, target, [other]).route == base
        checked += 1
    t.soft = ()
    assert checked > 500


def _link(dest, kind, tiles, direction=None):
    return Link("0.0", dest, kind, direction, tuple(tiles), kind)


def test_a_go_to_prefers_an_exit_whose_way_crosses_no_stop():
    t = TextTerrain(["#.#####.#",
                     "#.#####.#",
                     "#.......#",
                     "#.@.....#",
                     "#########"])
    north = _link("1.0", "edge", [(1, 0), (7, 0)], "up")
    hops, steps, link, tile = choose_exit(t, t.start(), 3, [(1, north)])
    assert tile == (1, 0)                                              # the near one
    hops, steps, link, tile = choose_exit(t, t.start(), 3, [(1, north)], [(1, 1)])
    assert tile == (7, 0) and steps == 8                              # the near one is stopped
    hops, steps, link, tile = choose_exit(t, t.start(), 3, [(1, north)], [(1, 1), (7, 1)])
    assert tile == (1, 0)                                              # both stopped: the near one again


def test_the_feedback_sentence_once_per_stop_and_only_for_a_walk_that_pressed():
    w = WalkRun(0, 0, (32, 10), over_stop=(22, 11),
                over_stop_words=f'by "{FORBID}" (2 times, last 3 turns ago)')
    assert _over_stop_sentences([w]) == []                             # nothing pressed
    w.records.append(object())
    again = WalkRun(1, 1, (33, 10), over_stop=(22, 11), over_stop_words="by a message (1 turn ago)")
    again.records.append(object())
    assert _over_stop_sentences([w, again]) == [
        f'The only way found crosses (22,11), where you were stopped before by "{FORBID}" (2 times, last 3 turns ago).']
    data = w.to_json()
    assert data["over_stop"] == [22, 11] and "avoid" not in data
    w.stops, w.unloaded, w.avoided = ((22, 11),), 5, "unloaded"
    assert w.to_json()["avoid"] == {"stops": [[22, 11]], "unloaded": 5, "plan": "unloaded"}


# --- the real game ---------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _templates(bridge, profile) -> dict[int, tuple[int, int]]:
    sb1 = bridge.read32(profile.symbol("gSaveBlock1Ptr"))
    events = bridge.read32(profile.symbol("gMapHeader") + pathfind.HEADER_EVENTS)
    n = bridge.read8(events)
    raw = bridge.read_range(sb1 + pathfind.SB1_OBJECT_EVENT_TEMPLATES, n * pathfind.TEMPLATE_SIZE)
    return {raw[i * 0x18]: struct.unpack_from("<hh", raw, i * 0x18 + 4) for i in range(n)}


def _live(bridge, profile) -> dict[int, tuple[int, int]]:
    out = {}
    raw = bridge.read_range(profile.symbol("gObjectEvents"), 0x24 * 16)
    for k in range(1, 16):
        o = raw[k * 0x24:(k + 1) * 0x24]
        if o[0] & 1 and not o[2] & 1:
            x, y = struct.unpack_from("<hh", o, 0x10)
            out[o[8]] = (x - 7, y - 7)
    return out


def _adapter(bridge, state):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge)
    if Path(str(state) + ".adapter.json").exists():
        a.resume(state)
    else:
        bridge.load_state(state)
        a.executor.forget_text_boxes()
    a.observe()
    return a


@pytest.mark.rom
@pytest.mark.parametrize("state, standing", [
    (STATES / "s2_pallet_outdoors.state", {1: (5, 15), 2: (13, 17)}),              # Pallet Town
    (STATES / "s3_lab_starter_chosen.state", {1: (3, 11), 3: (11, 10), 4: (6, 3), 9: (4, 1)}),  # Oak's lab
    (STOPS / "viridian_turn450.state", {6: (33, 26)}),                              # Viridian City
])
def test_rom_template_tiles_are_map_tiles_as_live_positions_are(bridge, state, standing):
    a = _adapter(bridge, state)
    tpl, live = _templates(bridge, a.profile), _live(bridge, a.profile)
    for lid, tile in standing.items():
        assert tpl[lid] == live[lid] == tile
    unloaded = {b.current for b in pathfind.read_unloaded(bridge, a.profile)}
    assert not unloaded & {live[lid] for lid in live if tpl.get(lid) == live[lid]}   # loaded: not listed


@pytest.mark.rom
def test_rom_people_off_the_screen_stand_at_their_template_tiles_when_they_come_into_view(bridge):
    a = _adapter(bridge, STOPS / "viridian_turn450.state")
    before = {b.current for b in pathfind.read_unloaded(bridge, a.profile)}
    assert {(8, 26), (11, 24), (34, 11), (21, 11), (20, 12), (16, 22), (18, 5), (17, 5)} == before
    tpl = _templates(bridge, a.profile)
    a.act([WalkTo(13, 18)], auto_advance_text=True)
    live = _live(bridge, a.profile)
    for lid in (1, 2, 4, 5):            # the ones who stand still: where their templates said
        assert live[lid] == tpl[lid]
    after = {b.current for b in pathfind.read_unloaded(bridge, a.profile)}
    assert {(8, 26), (11, 24), (21, 11), (20, 12)}.isdisjoint(after) and (34, 11) in after


@pytest.mark.rom
def test_rom_a_walk_no_longer_runs_into_someone_who_comes_into_view(bridge, monkeypatch):
    """From S5, walk_to (15,22): the plain plan went through (16,22), where a wandering youngster
    comes into view, and had to plan again (19 steps); now it keeps off his template tile."""
    a = _adapter(bridge, STATES / "s5_viridian_pokedex.state")
    r = a.act([WalkTo(15, 22)], auto_advance_text=True)
    w = r.details["walks"][0]
    assert r.feedback == "Walked 17 steps to (15,22)."
    assert w["replans"] == 0 and w["avoid"]["plan"] == "unloaded"
    assert w["paths"] == ["ULLLUUUULLLLLLLLU"]
    monkeypatch.setattr(pathfind, "read_unloaded", lambda *_: ())     # as before WP7.20
    a = _adapter(bridge, STATES / "s5_viridian_pokedex.state")
    r = a.act([WalkTo(15, 22)], auto_advance_text=True)
    w = r.details["walks"][0]
    assert w["replans"] == 1 and r.feedback == "Walked 19 steps to (15,22)."


@pytest.mark.rom
def test_rom_a_walk_elsewhere_in_the_city_is_the_plain_plan(bridge):
    a = _adapter(bridge, STOPS / "viridian_turn450.state")
    terrain = pathfind.read_terrain(bridge, a.profile)
    plain = plan(terrain, (36, 20), terrain.player_elevation, (36, 27))
    r = a.act([WalkTo(36, 27)], auto_advance_text=True)
    w = r.details["walks"][0]
    assert w["paths"] == [_path(plain)] and "over_stop" not in w and r.feedback.startswith("Walked ")
    assert "crosses" not in r.feedback


def _viridian(bridge):
    a = _adapter(bridge, STOPS / "viridian_turn450.state")
    m = a.explorer.maps["3.1"]
    m.stops.clear()
    m.stop_info.clear()
    return a, m


@pytest.mark.rom
def test_rom_past_the_old_man_with_no_other_way_the_walk_still_goes_and_says_so(bridge):
    a, m = _viridian(bridge)
    first = a.act([WalkTo(32, 10)], auto_advance_text=True)            # the stop is met (WP7.19)
    assert "crosses" not in first.feedback
    a.observe()
    assert a.explorer.active_stops("3.1") == [(22, 11)]
    r = a.act([WalkTo(32, 10)], auto_advance_text=True)
    w = r.details["walks"][0]
    assert w["avoid"]["stops"] == [[22, 11]] and w["over_stop"] == [22, 11]
    assert r.seen_text == ("I absolutely forbid you from\ngoing through here!", "This is private property!")
    assert r.feedback == ("Walked 1 of 15 steps toward (32,10), then a dialog opened. The text was advanced for "
                          "you (2 boxes), and you can move again. The game moved you from (22,11) to (22,12). "   # WP7.50
                          "The only way found crosses (22,11), where you "
                          f'were stopped before by "{FORBID}" (2 turns ago).')
    a.observe()
    assert m.stop_info[(22, 11)].times == 2                            # firm now: still walked, not refused
    r = a.act([WalkTo(32, 10)], auto_advance_text=True)
    assert r.details["walks"][0]["steps"] == 1
    assert r.feedback.endswith(f'where you were stopped before by "{FORBID}" (2 times, last 2 turns ago).')


@pytest.mark.rom
def test_rom_a_stop_on_the_way_is_walked_around_when_the_city_leaves_room(bridge):
    """A stop the memory holds on open ground (made firm by hand, as two meetings would): the walk
    goes round it and says nothing; the plain plan went over it."""
    a, m = _viridian(bridge)
    terrain = pathfind.read_terrain(bridge, a.profile)
    plain = plan(terrain, (36, 20), terrain.player_elevation, (30, 20))
    stop = (33, 20)
    assert stop in _tiles(plain)
    m.stops[stop] = a.explorer.acts
    m.stop_info[stop] = StopInfo("Wait!", 2)
    r = a.act([WalkTo(30, 20)], auto_advance_text=True)
    w = r.details["walks"][0]
    o = a.observe()
    assert (o.facts["x"], o.facts["y"]) == (30, 20) and w["ended"] == "arrived"
    assert w["avoid"]["stops"] == [list(stop)] and "over_stop" not in w
    assert r.feedback == f"Walked {w['steps']} steps to (30,20)." and w["steps"] == len(plain.steps) + 2
