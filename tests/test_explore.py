"""Exploration memory and novelty tokens (WP7.4): ``harness/gen3/explore.py`` and its wiring in
the adapter.

The unit tests drive ``Explorer`` with hand-made tile maps. The ``rom`` tests walk the real game
through ``Gen3Adapter`` only (Pallet Town, a house, Oak's lab, Route 1) and check the text against
what was on screen; the screen side was checked by eye against saved frames while writing them.
The last test rebuilds the case that motivated the area notice: about 40 turns of pacing in one
corner of Pallet Town, fed to the stuck detector.
"""
from __future__ import annotations

import json
import random
import time

import pytest

from harness.core.config import StuckConfig
from harness.core.interfaces import Button, Press
from harness.core.memory import estimate_tokens
from harness.core.stuck import StuckDetector
from harness.gen3.explore import Explorer, MapMemory, _pack, _unpack
from harness.gen3.tilemap import TileMap

U, D, L, R = Button.UP, Button.DOWN, Button.LEFT, Button.RIGHT


# --- units (no ROM) ---------------------------------------------------------------------

def window(map_id, left, top, rows, player, under=".", press=None):
    return TileMap(map_id=map_id, left=left, top=top, rows=tuple(rows), player=player, facing="up",
                   under=under, press=press or {})


def test_pack_roundtrip():
    tiles = {(0, 0), (3, 1), (23, 19), (7, 7)}
    assert _unpack(_pack(tiles, 24, 20), 24, 20) == tiles


def test_grid_covers_only_what_was_seen_and_says_unseen_sides():
    ex = Explorer()
    # a 40 x 40 map; the window (5 x 3 here) sits at x 10..14, y 10..12
    tm = window((1, 1), 10, 10, ["..D..", "..@..", "....."], (12, 11))
    ex.update("1.1", "Town", 12, 11, tm, (40, 40), None)
    text = ex.text("1.1", 12, 11)
    assert "\n    x10\ny10   @\n" in text                                # one block, no more
    assert "- door (12,10): not used yet" in text
    assert "Not seen yet: how far this place goes to the north, south, west and east." in text
    assert "40" not in text                                              # the map's size never shows


def test_edge_exit_departure_and_arrival():
    ex = Explorer()
    # 10 x 10 map A; the window reaches past the north edge (y=-1), open at x=4..5 only
    rows = ["####..####", "#...@....#", "#........#"]
    a = window((1, 1), 0, -1, rows, (4, 0))
    ex.update("1.1", "A", 4, 0, a, (10, 10), None)
    assert "north edge at x=4..5: not used yet" in ex.text("1.1", 4, 0)
    # one press up later the player is on map B's bottom row (B is 10 x 20)
    b = window((1, 2), 0, 14, ["..........", "..........", "....@....."], (4, 19))
    ex.update("1.2", "B", 4, 19, b, (10, 20), "up")
    text_b = ex.text("1.2", 4, 19)
    assert "south edge at x=4: you came in here from A" in text_b
    assert "Other places you have been, latest first, with the exits seen there but not used yet: A (none)." in text_b
    ex.update("1.1", "A", 4, 0, a, (10, 10), "down")
    assert "north edge at x=4..5: leads to B" in ex.text("1.1", 4, 0)


def test_door_mat_and_merge():
    ex = Explorer()
    out = window((1, 1), 0, 0, ["..D..", "..@.."], (2, 1))
    ex.update("1.1", "Town", 2, 1, out, (20, 20), None)
    room = window((2, 1), 0, 0, ["....", ".@.."], (1, 1), under="X", press={(1, 1): "down"})
    ex.update("2.1", "Town - House", 1, 1, room, (4, 2), "up")
    assert "exit mat (1,1), press DOWN: you came in here from Town" in ex.text("2.1", 1, 1)
    ex.update("1.1", "Town", 2, 1, out, (20, 20), "down")
    text = ex.text("1.1", 2, 1)
    assert "door (2,0): leads to House" in text           # same town: the town's name is dropped
    assert "House (none)" in text
    saved = json.loads(json.dumps(ex.to_json()))
    fresh = Explorer()
    fresh.merge_json(saved)
    assert fresh.text("1.1", 2, 1) == text
    fresh.merge_json(saved)                              # a union: merging twice changes nothing
    assert fresh.to_json() == ex.to_json()
    with pytest.raises(ValueError):
        fresh.merge_json({**saved, "version": 99})


def test_text_is_bounded_on_a_large_map():
    ex = Explorer()
    m = MapMemory("9.9", "Big City", 120, 120)
    m.seen = {(x, y) for x in range(120) for y in range(120)}
    m.edges = {"up", "down", "left", "right"}
    ex.maps["9.9"] = m
    for i in range(30):
        ex.update("9.9", "Big City", 60, 60, None, None, None)
        m.exits[(i * 4, 7)] = __import__("harness.gen3.explore", fromlist=["Exit"]).Exit("door")
    for k in range(8):
        other = MapMemory(f"8.{k}", f"Place {k}", 10, 10, seen={(0, 0)}, visit=k)
        other.exits = {(j, 0): type(m.exits[(0, 7)])("door") for j in range(0, 10, 2)}
        ex.maps[other.key] = other
    text = ex.text("9.9", 60, 60)
    assert "one mark per 15x15 tiles" in text      # 120 tiles across: bigger blocks, 8 per row
    assert "- and 20 more further away" in text and "and 3 more." in text
    assert estimate_tokens(text) < 450


def test_a_jump_is_not_taken_for_an_exit():
    ex = Explorer()
    a = window((1, 1), 0, 0, ["..D..", "..@.."], (2, 1))
    ex.update("1.1", "A", 2, 1, a, (20, 20), None)
    ex.forget_position()
    b = window((2, 2), 0, 0, ["....", ".@.."], (1, 1))
    ex.update("2.2", "B", 1, 1, b, (4, 2), "up")
    assert "not used yet" in ex.text("1.1", 2, 1)


# --- the real game ----------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge):
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(bridge)
    windows: list[tuple] = []
    original = adapter._on_reading

    def spy(facts, button):
        original(facts, button)
        tm = adapter._reading[1]
        if tm is not None:
            s = facts.snapshot
            windows.append((f"{s.map_group}.{s.map_num}", tm.left, tm.top, tm.width, tm.height))
    adapter.executor._listener = spy
    return adapter, windows


def _walk(adapter, *presses, auto=False):
    adapter.act([Press(b, n) for b, n in presses], auto_advance_text=auto)
    return adapter.observe()


def _check_seen_only_from_windows(adapter, windows):
    """Every tile remembered as seen lay inside a window the screen showed (or under the player)."""
    for key, m in adapter.explorer.maps.items():
        shown = set()
        for k, left, top, w, h in windows:
            if k == key:
                shown |= {(x, y) for x in range(left, left + w) for y in range(top, top + h)}
        assert m.seen <= shown, key
        assert m.stood <= m.seen


@pytest.mark.rom
def test_pallet_town_house_and_the_north_edge(bridge):
    from harness.gen3.scenarios import find_scenario
    adapter, windows = _adapter(bridge)
    adapter.start(find_scenario("S2"), 0)
    o = adapter.observe()
    assert o.location == "Pallet Town" and (o.facts["x"], o.facts["y"]) == (6, 8)
    first = o.explored_text
    assert first.startswith("Pallet Town, one mark per 5x5 tiles (@ you are here, o walked, . seen, ? not seen yet):")
    assert "- door (6,7): not used yet" in first
    assert "Not seen yet: how far this place goes to the north, south and east." in first
    assert "Other places" not in first
    # the window is x -1..13, y 3..13: three blocks across (0, 5, 10) and three down (0, 5, 10)
    assert "\n     x0  x5 x10\ny0    .   .   .\ny5    .   @   .\ny10   .   .   .\n" in first

    o = _walk(adapter, (U, 1))
    assert o.location == "Pallet Town - Player's House 1F"
    assert "- exit mat (4,8), press DOWN: you came in here from Pallet Town" in o.explored_text
    assert o.explored_text.endswith("Other places you have been, latest first, with the exits seen there but not used yet: Pallet Town (none).")
    o = _walk(adapter, (D, 1))
    assert o.location == "Pallet Town" and (o.facts["x"], o.facts["y"]) == (6, 8)
    assert "- door (6,7): leads to Player's House 1F" in o.explored_text
    assert "Player's House 1F (none; 1 person not talked to)" in o.explored_text   # Mom

    _walk(adapter, (L, 3), (U, 2))
    _walk(adapter, (U, 4))
    o = _walk(adapter, (R, 6))
    assert (o.facts["x"], o.facts["y"]) == (9, 2)
    text = o.explored_text
    assert "- north edge at x=12..13: not used yet" in text and "- door (15,7): not used yet" in text
    assert "Not seen yet: how far this place goes to the south and east." in text
    # walked: (6,8) (3..6,8..6) (3,2..6) (4..9,2); the block x15 y10 was never on screen
    assert "\n     x0  x5 x10 x15\ny0    o   @   .   .\ny5    o   o   .   .\ny10   .   .   .   ?\n" in text
    _check_seen_only_from_windows(adapter, windows)
    assert estimate_tokens(text) < 150


@pytest.mark.rom
def test_oaks_lab_to_route_1_and_back(bridge, tmp_path):
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.scenarios import find_scenario
    adapter, windows = _adapter(bridge)
    adapter.start(find_scenario("S4"), 0)
    o = adapter.observe()
    assert o.location == "Pallet Town - Professor Oak's Lab"
    lab = o.explored_text
    assert "- exit mat (6,12), press DOWN: not used yet" in lab
    assert "Exits seen here:\n- exit mat" in lab and lab.count("\n- ") == 1   # the lab's only exit
    o = _walk(adapter, (D, 4), (L, 1))
    o = _walk(adapter, (D, 1))
    assert o.location == "Pallet Town" and (o.facts["x"], o.facts["y"]) == (16, 14)
    assert "- door (16,13): you came in here from Professor Oak's Lab" in o.explored_text
    assert "Professor Oak's Lab (none; 4 people not talked to)" in o.explored_text

    _walk(adapter, (L, 4), (U, 8))
    o = _walk(adapter, (U, 6))
    assert (o.facts["x"], o.facts["y"]) == (12, 0)
    assert "- north edge at x=12..13: not used yet" in o.explored_text
    o = _walk(adapter, (U, 1))
    assert o.location == "Route 1" and (o.facts["x"], o.facts["y"]) == (12, 39)
    r1 = o.explored_text
    assert "- south edge at x=12..13: you came in here from Pallet Town" in r1
    # names outside Pallet Town keep the town's name
    assert r1.endswith("Pallet Town (door (6,7), door (15,7); 1 person not talked to); "
                       "Pallet Town - Professor Oak's Lab (none; 4 people not talked to).")
    o = _walk(adapter, (D, 1))
    assert o.location == "Pallet Town"
    assert "- north edge at x=12..13: leads to Route 1" in o.explored_text
    _check_seen_only_from_windows(adapter, windows)

    # A checkpoint keeps the memory: a fresh adapter that loads it shows the same text.
    cp = tmp_path / "cp.state"
    adapter.save_checkpoint(cp)
    sidecar = json.loads((tmp_path / "cp.state.adapter.json").read_text())
    assert set(sidecar["exploration"]["maps"]) == {"4.3", "3.0", "3.19"}
    text_now = adapter.observe().explored_text
    fresh = Gen3Adapter(bridge)
    fresh.load_checkpoint(cp)
    assert fresh.observe().explored_text == text_now
    # Starting a trial forgets; loading the checkpoint brings the memory back (what was seen stays seen).
    adapter.start(find_scenario("S4"), 0)
    assert "Other places" not in adapter.observe().explored_text
    adapter.load_checkpoint(cp)
    assert adapter.observe().explored_text == text_now
    # A sidecar from before WP7.4 (no exploration memory) still loads.
    del sidecar["exploration"]
    (tmp_path / "cp.state.adapter.json").write_text(json.dumps(sidecar))
    fresh = Gen3Adapter(bridge)
    fresh.load_checkpoint(cp)
    assert fresh.observe().explored_text.startswith("Pallet Town, one mark")


@pytest.mark.rom
def test_memory_never_changes_the_game(bridge):
    """The same presses with and without the exploration memory leave identical emulator states."""
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.scenarios import find_scenario
    script = [[Press(D, 4), Press(L, 1)], [Press(D, 1)], [Press(L, 4), Press(U, 8)], [Press(A_, 1)]]
    states = []
    for listen in (True, False):
        adapter = Gen3Adapter(bridge)
        if not listen:
            adapter.executor._listener = lambda facts, button: None
        adapter.start(find_scenario("S4"), 3)
        for presses in script:
            adapter.observe()
            adapter.act(presses, auto_advance_text=True)
        before = bridge.frame_count()
        adapter.observe()
        assert bridge.frame_count() == before
        states.append(bridge.state_bytes())
    assert states[0] == states[1]


A_ = Button.A


@pytest.mark.rom
def test_pacing_a_corner_of_pallet_town_fires_the_area_notice(bridge):
    """The user's case rebuilt: random pacing in a 9 x 7 corner (x 2..10, y 8..14) of Pallet
    Town, 66 turns. For the first 24 turns the corner still offers new things (a block not yet
    stood in, two signs walked into); from then on nothing, and the area notice fires 20 and 40
    turns after the last new thing (turns 44 and 64). The level 1 nudge alone fires three times
    in the whole run, and new tiles keep counting as progress for levels 2 and 3."""
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.scenarios import find_scenario
    adapter = Gen3Adapter(bridge)
    adapter.start(find_scenario("S2"), 0)
    det = StuckDetector(StuckConfig())
    rng = random.Random(7)
    statuses, last = [], None
    box = (2, 10, 8, 14)
    turns = 66
    for turn in range(1, turns + 1):
        o = adapter.observe()
        statuses.append(det.observe(turn, adapter.fingerprint(), o.progress, actions=last, novelty=o.novelty))
        x, y = o.facts["x"], o.facts["y"]
        presses = []
        for _ in range(rng.randint(1, 4)):
            options = [(b, dx, dy) for b, dx, dy in ((U, 0, -1), (D, 0, 1), (L, -1, 0), (R, 1, 0))
                       if box[0] <= x + dx <= box[1] and box[2] <= y + dy <= box[3]]
            b, dx, dy = rng.choice(options)
            presses.append(Press(b, 1))
            x, y = x + dx, y + dy
        adapter.act(presses, auto_advance_text=True)
        last = presses
    novel = [s.turn for s in statuses if s.novel]
    areas = [s.turn for s in statuses if "area" in s.events]
    nudges = [s.turn for s in statuses if "nudge" in s.events]
    progress = [s.turn for s in statuses if s.progress]
    print(f"novel turns {novel}; area notices {areas}; nudges {nudges}; progress turns {len(progress)} of {turns}")
    assert max(novel) + 40 <= turns, novel
    assert areas == [max(novel) + 20, max(novel) + 40]
    # The old logic: an exact situation recurs now and then (3 nudges here, at 34, 48 and 52), and
    # a tile never stood on before counts as progress on about half the turns, so the
    # turns-without-progress count that leads to the rethink never gets far.
    assert len(nudges) <= 3 and len(progress) >= turns // 3
    assert max(s.turns_since_progress for s in statuses) < 20
    assert all(adapter.explorer.maps["3.0"].stood)    # sanity: the memory was kept
    assert statuses[areas[0] - 1].nudge.startswith("Nothing new has happened for 20 turns")


@pytest.mark.rom
def test_observe_cost(bridge):
    """observe() with the memory on, against the same call with it off (the old path)."""
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.scenarios import find_scenario
    adapter = Gen3Adapter(bridge)
    adapter.start(find_scenario("S2"), 0)
    adapter.act([Press(L, 3), Press(U, 2)])
    adapter.act([Press(U, 4)])

    def cost(n=300):
        start = time.perf_counter()
        for _ in range(n):
            adapter.observe()
        return (time.perf_counter() - start) / n

    with_memory = cost()
    text = adapter.explorer.text
    adapter.executor._listener = lambda facts, button: None
    adapter.explorer.text = lambda *a: None
    without = cost()
    adapter.explorer.text = text
    print(f"observe: {without * 1e3:.2f} ms without the memory, {with_memory * 1e3:.2f} ms with it")
    assert with_memory - without < 1e-3
