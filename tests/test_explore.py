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
    assert "door (2,0): leads to Town - House" in text    # WP7.49: the full label, also in the same town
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
    # the places past the first five are named, names only (WP8.19)
    assert "- and 20 more further away" in text and "; and 3 more: Place 2, Place 1, Place 0." in text
    assert estimate_tokens(text) < 450


def test_a_jump_is_not_taken_for_an_exit():
    ex = Explorer()
    a = window((1, 1), 0, 0, ["..D..", "..@.."], (2, 1))
    ex.update("1.1", "A", 2, 1, a, (20, 20), None)
    ex.forget_position()
    b = window((2, 2), 0, 0, ["....", ".@.."], (1, 1))
    ex.update("2.2", "B", 1, 1, b, (4, 2), "up")
    assert "not used yet" in ex.text("1.1", 2, 1)


def _untried_map():
    from harness.gen3.explore import Exit, Person
    m = MapMemory("1.1", "Town", 40, 40)
    m.seen = {(x, y) for x in range(10, 30) for y in range(10, 30)}
    m.edges = {"down", "right"}
    m.exits = {(36, 19): Exit("door"), (25, 18): Exit("door"), (25, 11): Exit("door"),
               (26, 26): Exit("door", used=True, leads_to="Pokemon Center"), (22, 39): Exit("edge", "down", came_from="Route 1")}
    m.people = {1: Person("old man", "person", 34, 11), 2: Person("youngster", "person", 33, 28, talked=True),
                3: Person("woman", "person", 5, 15), 4: Person("ball", "thing", 20, 20)}
    ex = Explorer()
    ex.maps["1.1"] = m
    return ex, m


def test_untried_text_names_unused_exits_people_not_talked_to_and_unseen_sides():
    ex, m = _untried_map()
    text = ex.untried_text("1.1", 36, 16)
    assert text == (
        "Not tried yet here: the door at (36,19), the door at (25,18) and the door at (25,11). "
        "The old man at (34,11) and the woman at (5,15) have not been talked to. "
        "The ball at (20,20) has not been checked. "
        "How far this place goes to the north and west has not been seen.")
    assert "Pokemon Center" not in text and "Route 1" not in text      # used, and arrived through
    assert "youngster" not in text                                    # already talked to


def test_untried_text_is_nearest_first_capped_and_shrinks_as_things_are_tried():
    from harness.gen3.explore import Exit, Person
    ex, m = _untried_map()
    m.exits[(10, 11)] = Exit("door")
    m.exits[(12, 11)] = Exit("mat", "down")
    m.people[5] = Person("fat man", "person", 36, 17)
    text = ex.untried_text("1.1", 36, 16)
    assert text.startswith("Not tried yet here: the door at (36,19), the door at (25,18), the door at (25,11) and 2 more further away.")
    assert "The fat man at (36,17), the old man at (34,11) and 1 more have not been talked to." in text
    for exit_ in m.exits.values():
        exit_.used = True
    for person in m.people.values():
        person.talked = True
    m.edges = {"up", "down", "left", "right"}
    assert ex.untried_text("1.1", 36, 16) is None
    m.people[3].talked, m.people[3].gone = False, True               # removed by the game: never named
    assert ex.untried_text("1.1", 36, 16) is None
    assert ex.untried_text("9.9", 0, 0) is None                       # nothing of that map was ever on screen


def test_untried_text_has_no_more_than_the_exploration_map_says():
    ex, m = _untried_map()
    shown = ex.text("1.1", 36, 16)
    for fact in ("door (36,19): not used yet", "door (25,18): not used yet", "old man (34,11) not talked to yet",
                 "Not seen yet: how far this place goes to the north and west."):
        assert fact in shown


# --- novelty tokens (WP4.8): ground, people, text and story, never the team's condition ----

def _facts(*, mode="overworld", x=5, y=5, text=None, printing=False, battlers=(), items=((13, 1),),
           progress=None, hp=20, exp=454, money=1424, level=9, owned=1):
    """Fake facts with what ``novelty_tokens`` reads; the HP, experience, money and level only
    change the progress tokens and the party, as in the game."""
    from types import SimpleNamespace as NS
    from harness.gen3.reader import ItemStack
    bag = {"Items": tuple(ItemStack(i, f"item {i}", q) for i, q in items), "Key Items": ()}
    snap = NS(map_group=3, map_num=1, x=x, y=y, bag=bag, dex_owned=owned)
    if progress is None:
        progress = frozenset({"map:3.1", f"tile:3.1:{x},{y}", "party:1", f"exp:{exp}", f"level:0:{level}",
                              f"money:{money}", f"bag:{hash(items)}", "flags:124", "vars:abc",
                              "milestone:pokedex_obtained"})
    party = (NS(state="ok", usable=True, species_id=4, level=level, hp=hp, max_hp=28, status=0,
                moves=(NS(pp=30),)),)
    battle = NS(battlers=tuple(NS(side=side, battler=i, species_id=sp, level=5, hp=hp, max_hp=19, status=0,
                                  moves=(NS(pp=30),)) for i, (side, sp) in enumerate(battlers))) if battlers else None
    return NS(mode=mode, snapshot=snap, progress=progress, party=party, battle=battle,
              mode_state=NS(text=text, text_printing=printing))


def test_novelty_ignores_the_teams_condition_money_and_quantities():
    from harness.gen3.explore import novelty_tokens
    before = novelty_tokens(_facts(), None, None)
    after_a_fight = novelty_tokens(_facts(hp=11, exp=503, money=1508, level=10, items=((13, 3),)), None, None)
    assert before == after_a_fight
    assert not any(t.startswith(("exp:", "level:", "money:", "bag:", "partymon:", "battle:", "tile:")) for t in before)
    assert {"map:3.1", "stood:3.1:1,1", "party:1", "flags:124", "vars:abc", "milestone:pokedex_obtained",
            "item:13", "owned:1"} == before


def test_novelty_keeps_what_is_met_in_the_world():
    from harness.gen3.explore import novelty_tokens
    base = novelty_tokens(_facts(), None, None)
    grown = _facts(progress=frozenset({"map:3.1", "party:2", "flags:125"}), items=((13, 1), (4, 5)))
    new = novelty_tokens(grown, None, None) - base
    assert new == {"party:2", "flags:125", "item:4"}                    # a new kind of item, a team that grew
    assert novelty_tokens(_facts(x=12), None, None) - base == {"stood:3.1:2,1"}
    assert not any(t.startswith("stood:") for t in novelty_tokens(_facts(mode="other"), None, None))
    # a lag frame has no progress tokens and a half-written bag: no item tokens then
    assert not any(t.startswith("item:") for t in novelty_tokens(_facts(progress=frozenset()), None, None))


def test_novelty_text_ignores_numbers():
    from harness.gen3.explore import novelty_tokens

    def text_tokens(text, printing=False):
        return {t for t in novelty_tokens(_facts(text=text, printing=printing), None, None) if t.startswith("text:")}

    quantity = text_tokens("POTION, and you want 6.\nThat will be ¥1800. Okay?")
    assert quantity == text_tokens("POTION, and you want 1.\nThat will be ¥300. Okay?") and len(quantity) == 1
    assert text_tokens("> CHARMANDER Lv9 HP 19/28") == text_tokens("> CHARMANDER Lv10 HP 31/31")
    assert text_tokens("Hi!\nI work at a POKéMON MART.") != quantity
    assert text_tokens("still printing", printing=True) == set()


def test_novelty_in_a_battle_is_only_the_opposing_species():
    from harness.gen3.explore import novelty_tokens
    facts = _facts(mode="battle", text="What will\nCHARMANDER do?", battlers=(("player", 4), ("opponent", 13)))
    assert novelty_tokens(facts, None, None) == {"foe:13"}
    assert novelty_tokens(_facts(mode="battle", battlers=(("player", 4), ("opponent", 13)), hp=3), None, None) == {"foe:13"}
    assert novelty_tokens(_facts(mode="battle"), None, None) == set()   # battle data not trusted yet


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
    assert o.location == "Pallet Town - your house 1F"
    assert "- exit mat (4,8), press DOWN: you came in here from Pallet Town" in o.explored_text
    assert o.explored_text.endswith("Other places you have been, latest first, with the exits seen there but not used yet: Pallet Town (none; north, south and east sides not seen).")
    o = _walk(adapter, (D, 1))
    assert o.location == "Pallet Town" and (o.facts["x"], o.facts["y"]) == (6, 8)
    assert "- door (6,7): leads to Pallet Town - your house 1F" in o.explored_text     # WP7.49: full labels
    assert "your house 1F (none; north side not seen; 1 person not talked to)" in o.explored_text   # Mom; one step in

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
    assert estimate_tokens(text) < 160      # 150 until Dec 15, 2026: "(none; north side not seen)" of the house


@pytest.mark.rom
def test_untried_text_in_the_real_game(bridge):
    from harness.core.interfaces import Scenario
    from harness.gen3.scenarios import STATES, find_scenario
    adapter, _ = _adapter(bridge)
    adapter.start(find_scenario("S2"), 0)
    o = adapter.observe()
    assert o.untried_text == ("Not tried yet here: the door at (6,7). "            # WP7.12: and the signs seen
                              "The sign at (4,7), the sign at (9,11) and 1 more have not been read. "
                              "How far this place goes to the north, south and east has not been seen.")
    o = _walk(adapter, (U, 1))                                       # into the house and back
    assert o.location == "Pallet Town - your house 1F"
    assert "has not been talked to." in o.untried_text            # Mom
    o = _walk(adapter, (D, 1))
    assert o.location == "Pallet Town" and "the door at (6,7)" not in o.untried_text
    _walk(adapter, (L, 3), (U, 2))
    _walk(adapter, (U, 4))
    o = _walk(adapter, (R, 6))
    assert o.untried_text.startswith("Not tried yet here: the way on past the north edge at x=12..13 and the door at (15,7).")
    assert o.untried_text.endswith("How far this place goes to the south and east has not been seen.")
    # in a battle there is nothing to say
    adapter.start(Scenario("battle", "a wild battle", STATES / "fx_wild_battle_menu.state", None, 5), 0)
    o = adapter.observe()
    assert o.mode == "battle" and o.untried_text is None and o.explored_text is None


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
    assert "- door (16,13): you came in here from Pallet Town - Professor Oak's Lab" in o.explored_text  # WP7.49
    # the lab's row y2 was never on screen (the app's first game, item 5: "(none)" only when nothing is left)
    assert "Professor Oak's Lab (none; north side not seen; 4 people not talked to)" in o.explored_text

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
                       "Pallet Town - Professor Oak's Lab (none; north side not seen; 4 people "
                       "not talked to).")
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
    stood in, two signs walked into); from then on nothing. The area notice (a window of 12 turns
    with fewer than 2 fresh ones) fires 11 turns after the last new thing, when that turn is the only
    fresh one left in the window (turn 35), and then every 12 turns (47 and 59). The level 1 nudge
    alone fires three times in the whole run, and new tiles keep counting as progress for levels 2 and 3."""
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
    assert max(novel) + 35 <= turns, novel
    assert areas == [max(novel) + 11, max(novel) + 23, max(novel) + 35]
    # The old logic: an exact situation recurs now and then (3 nudges here, at 34, 48 and 52), and
    # a tile never stood on before counts as progress on about half the turns, so the
    # turns-without-progress count that leads to the rethink never gets far.
    assert len(nudges) <= 3 and len(progress) >= turns // 3
    assert max(s.turns_since_progress for s in statuses) < 20
    assert all(adapter.explorer.maps["3.0"].stood)    # sanity: the memory was kept
    assert statuses[areas[0] - 1].nudge.startswith("For the last 12 turns you have met almost nothing new: no new ground")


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


# --- the area notice on the real game (WP4.8) -------------------------------------------

def _state_scenario(name):
    from harness.core.interfaces import Scenario
    from harness.gen3.scenarios import STATES
    return Scenario(name, name, STATES / f"{name}.state", None, 1)


@pytest.mark.rom
def test_a_battle_gives_no_novelty_set_and_its_species_comes_after(bridge):
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(bridge)
    adapter.start(_state_scenario("fx_wild_battle_menu"), 0)
    o = adapter.observe()
    assert o.mode == "battle" and o.novelty is None
    foe = next(b["species_id"] for b in o.facts["battle"]["battlers"] if b["side"] == "opponent")
    hp = [o.facts["battle"]["battlers"][1]["hp"]]
    for _ in range(60):
        adapter.act([Press(A_, 1), Press(A_, 1)])
        o = adapter.observe()
        if o.mode != "battle":
            break
        assert o.novelty is None
        hp.append(o.facts["battle"]["battlers"][1]["hp"])
    assert o.mode != "battle" and len(set(hp)) > 1      # the battle moved on and is over
    assert f"foe:{foe}" in o.novelty                    # what the battle met comes with the next set
    assert not any(t.startswith(("exp:", "level:", "money:", "partymon:", "battle:")) for t in o.novelty)
    assert not any(t.startswith("foe:") for t in adapter.observe().novelty)    # handed over once


@pytest.mark.rom
def test_grinding_in_grass_with_wins_fires_the_area_notice(bridge):
    """Pace two tiles of Route 1 grass and fight whatever turns up (FIGHT, first move): every
    battle won changes experience, HP and PP, which used to make the turns after it look fresh.
    Battle turns are left out of the window, so the pacing on both sides of each battle adds up."""
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(bridge)
    adapter.start(_state_scenario("fx_route1_overworld"), 0)
    det = StuckDetector(StuckConfig())
    statuses, modes, exp = [], [], []
    for turn in range(1, 61):
        o = adapter.observe()
        statuses.append(det.observe(turn, adapter.fingerprint(), o.progress, novelty=o.novelty))
        modes.append(o.mode)
        exp.append(o.facts["party"][0]["experience"])
        if o.mode == "battle":
            adapter.act([Press(A_, 1), Press(A_, 1)])
        else:
            adapter.act([Press(U, 2), Press(D, 2)])
    battles = sum(1 for a, b in zip(modes, modes[1:]) if a != "battle" and b == "battle")
    areas = [s.turn for s in statuses if "area" in s.events]
    print(f"battles {battles}, battle turns {modes.count('battle')}, exp {exp[0]} -> {exp[-1]}, area notices {areas}, "
          f"novel {[s.turn for s in statuses if s.novel]}, modes {''.join(m[0] for m in modes)}")
    assert battles >= 2 and exp[-1] > exp[0]
    assert areas, "the notice never fired while grinding"
    assert all(modes[t - 1] != "battle" for t in areas)                 # never on a battle turn
    assert all(not s.area_counted for s, m in zip(statuses, modes) if m == "battle")
    counted = [s for s in statuses if s.area_counted]
    assert sum(s.novel for s in counted[4:]) <= 3      # after the first steps only a new species now and then


@pytest.mark.rom
def test_a_poisoned_walk_over_known_ground_is_not_fresh(bridge):
    """Field poison takes 1 HP every few steps; that used to give a never-seen party digest on
    almost every walking turn (T1892 to 1912 of the Nov 29 run)."""
    import struct
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.party import MON_STATUS
    adapter = Gen3Adapter(bridge)
    adapter.start(_state_scenario("s5_viridian_pokedex"), 0)
    party = adapter.profile.symbol("gPlayerParty")
    bridge.write_range(party + MON_STATUS, struct.pack("<I", 1 << 3))     # STATUS1_POISON
    det = StuckDetector(StuckConfig())
    statuses, hp, xs = [], [], []
    for turn in range(1, 20):
        o = adapter.observe()
        statuses.append(det.observe(turn, adapter.fingerprint(), o.progress, novelty=o.novelty))
        hp.append(o.facts["party"][0]["hp"])
        xs.append(o.facts["x"])
        assert o.facts["party"][0]["status_names"] == ["poison"]
        adapter.act([Press(L, 1), Press(L, 1), Press(R, 1), Press(R, 1)])
    print(f"hp {hp}; x {sorted(set(xs))}; novel {[s.turn for s in statuses if s.novel]}")
    assert hp[-1] <= hp[0] - 10 and len(set(hp)) >= 10                  # the poison really bit
    assert len(set(xs)) == 1    # each turn goes two tiles and back, so the turn starts on one tile
    assert not any(s.novel for s in statuses[2:])
    assert [s.turn for s in statuses if "area" in s.events] == [13]
