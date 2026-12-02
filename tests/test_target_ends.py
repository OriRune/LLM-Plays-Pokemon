"""WP7.18: when the exploration target ends, and what comes after it (``Explorer.target``).

Met in the Gemma 4 12B run of Nov 29, 2026, 22:13 (fixtures in tests/fixtures/target/):

1. Turns 59 to 89, Pallet Town after the rival battle: the line skipped the town's north edge, the
   only way out not used. It had been the target since act 32; the 25 acts of ``TARGET_ACTS`` were
   counted over the 21 acts the player spent in the lab during Oak's scene, so it timed out on the
   first turn back and was not offered for 30 more acts. Oak's stop at (13,1) (act 37) also closed it
   until act 67, although its message had carried the player away into the lab.
2. Turns 158 to 180, Route 1: the north side, held since act 127, timed out after the battles of
   turns 136 to 157 (acts in a battle counted too) and was set aside although the player had been
   seeing more of it; the next side by size was the south, behind the player, named for 18 turns
   while its walk grew from 17 to 35 steps.

Without the ROM: a stop forgotten when its message took the player to another place or the player
stands free on it, and kept when it turns the player back; the real sidecar loading without the
carried stop and naming the north edge on the turn back; a target only a stop closes not set aside;
only the acts a target is given in counted; the order of the sides; a side walked away from.

With the ROM (marked ``rom``): a walker that only follows the line leaves Pallet Town north three acts
after the rival battle, and walks Route 1 to Viridian City on lines that all point north.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkTo
from harness.gen3.explore import (
    AWAY_STEPS,
    STOP_ACTS,
    TARGET_ACTS,
    Exit,
    Explorer,
    MapMemory,
    _Held,
    _sides_by_size,
)
from tests.test_target import FIELD, LOOP, ROOM, TOWN, _field, _place, _Reach, _target

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "target"


# --- stops ------------------------------------------------------------------------------------

def test_a_stop_is_forgotten_when_its_message_carries_the_player_away_or_the_player_stands_free_on_it():
    ex = Explorer()
    town = _place(ex, "3.0", "Town", TOWN)
    _place(ex, "4.3", "Lab", ROOM)
    ex.begin_act()
    ex.update("3.0", "Town", 5, 3, None, None, None)
    ex.update("3.0", "Town", 5, 2, None, None, "up", dialog=True, text="OAK: Hey! Wait!")
    assert town.stops == {(5, 2): 1}                       # a step onto (5,2) started a message
    ex.update("3.0", "Town", 5, 2, None, None, None, dialog=True, text="Come with me!")
    ex.update("4.3", "Lab", 2, 2, None, None, None, dialog=True, text="BLUE: Gramps!")
    assert town.stops == {}                                # the game took the player into the lab
    # A stop that walks the player back is kept; standing free on it later forgets it.
    ex.begin_act()
    lab = ex.maps["4.3"]
    ex.update("4.3", "Lab", 2, 1, None, None, None)
    ex.update("4.3", "Lab", 2, 2, None, None, "down", dialog=True, text="OAK: Don't go away yet!")
    ex.update("4.3", "Lab", 2, 1, None, None, None)          # walked back up by the script
    assert lab.stops == {(2, 2): 2}
    ex.begin_act()
    ex.update("4.3", "Lab", 2, 2, None, None, "down")        # later: the step is free (or a battle came)
    assert lab.stops == {}
    # A stop left through a door the player walked (a direction pressed) is kept.
    ex.begin_act()
    ex.update("4.3", "Lab", 2, 1, None, None, None)
    ex.update("4.3", "Lab", 2, 2, None, None, "down", dialog=True, text="Wait!")
    ex.update("3.0", "Town", 5, 4, None, None, "down")
    assert lab.stops == {(2, 2): 4}


def test_the_real_memory_forgets_the_stop_that_carried_the_player_and_names_the_north_edge_on_return():
    """Turn 59 of the 22:13 run: back in Pallet Town from the lab, 26 acts after the north edge was
    first given (in 5 acts) and 21 after Oak's stop at (13,1). The line named the west side."""
    data = json.loads((FIX / "lab_rival_done.state.adapter.json").read_text())["exploration"]
    assert data["maps"]["3.0"]["stops"] == [[13, 1, 37]] and data["targets"]["held"]["3.0"] == [1, [12, 0], [12, 0], 32]
    ex = Explorer()
    ex.merge_json(data)
    m = ex.maps["3.0"]
    assert m.stops == {} and ex.maps["4.3"].stops == {(7, 8): 45}   # the rival's stop let the player stay
    assert ex.held["3.0"] == _Held(1, (12, 0), (12, 0), 32, 1, 32)  # four items: counted from here
    ex.acts = 58
    t = ex.target("3.0", 16, 14, _Reach(m.reach, (16, 14)))
    assert t.text.startswith("A way out of here you have not used: the north edge at x=12..13, ")
    assert (t.kind, t.press, ex.held["3.0"].shown, ex.targets_done) == ("exit", "up", 2, [])


def test_a_target_closed_only_by_a_recent_stop_is_not_set_aside():
    ex = Explorer()
    m = _place(ex, "1.1", "Room", LOOP)
    m.exits = {(10, 0): Exit("edge", "up")}
    assert _target(ex, "1.1", LOOP, (1, 1)).kind == "exit"
    ex.acts, m.stops = 10, {(3, 1): 9}                     # the held exit's walk now crosses a stop
    assert _target(ex, "1.1", LOOP, (1, 1)).kind == "ground"
    assert ex.targets_done == []                           # not "unreachable": the stop keeps it out
    ex.acts = 9 + STOP_ACTS
    assert _target(ex, "1.1", LOOP, (1, 1)).kind == "exit"


# --- counting the acts --------------------------------------------------------------------------

def test_only_the_acts_a_target_is_given_in_count_and_the_only_way_out_is_not_set_aside():
    ex = Explorer()
    m = _place(ex, "1.1", "Town", TOWN)
    m.exits = {(10, 0): Exit("edge", "up"), (11, 0): Exit("edge", "up")}
    _target(ex, "1.1", TOWN, (1, 2))
    ex.acts += 40                                          # in another place, or in battles
    t = _target(ex, "1.1", TOWN, (1, 2))
    assert t.kind == "exit" and ex.held["1.1"].shown == 2 and ex.targets_done == []
    for _ in range(TARGET_ACTS - 1):
        ex.acts += 1
        t = _target(ex, "1.1", TOWN, (1, 2))
    # Given in 25 acts and not followed: it is the only way out, so it is given again, counted anew.
    assert t.kind == "exit" and ex.held["1.1"].shown == 1 and ex.targets_done == []
    m.exits[(3, 1)] = Exit("door")                         # a door is not as good as an edge (WP7.25)
    for _ in range(TARGET_ACTS):
        ex.acts += 1
        t = _target(ex, "1.1", TOWN, (1, 2))
    assert t.text.startswith("A way out of here you have not used: the north edge") and ex.targets_done == []
    m.exits[(11, 3)] = Exit("edge", "right")               # with another edge it is set aside
    for _ in range(TARGET_ACTS):
        ex.acts += 1
        t = _target(ex, "1.1", TOWN, (1, 2))
    assert t.text.startswith("A way out of here you have not used: the east edge")
    assert [d[:3] for d in ex.targets_done] == [("1.1", 1, (10, 0))]


def test_held_targets_save_their_counts_and_four_item_ones_load():
    h = _Held(2, "up", (4, 5), 10, 7, 20, 3, 8, 6, 2)
    assert _Held.from_json(json.loads(json.dumps(h.to_json()))) == h
    assert _Held.from_json([3, [4, 5], [4, 5], 9]) == _Held(3, (4, 5), (4, 5), 9, 1, 9)


# --- which side -----------------------------------------------------------------------------------

def test_sides_the_way_on_first_the_way_back_last():
    m = MapMemory("3.19", "Route", 20, 40)
    sides = {"up": {(10, 3), (12, -1)},                                # a tile past a reachable edge
             "down": {(4, 39), (4, 40)},
             "left": {(0, y) for y in range(10, 30)},                  # many tiles, none past an edge
             "right": set()}
    assert _sides_by_size(sides, m) == ["up", "down", "left"]
    m.exits[(12, 39)] = Exit("edge", "down", came_from="Pallet Town")   # arrived through the south edge
    assert _sides_by_size(sides, m) == ["up", "left", "down"]
    sides["up"] = {(10, 3)}
    assert _sides_by_size(sides, m) == ["left", "up", "down"]          # by size among the rest


def _walk_away(ex, m, path):
    t = None
    for at in path:
        ex.acts += 1
        t = _target(ex, "2.2", FIELD, at)
    return t


def test_a_side_walked_away_from_on_successive_acts_is_ended_unless_more_of_it_is_being_seen():
    ex, m = _field()
    assert _target(ex, "2.2", FIELD, (15, 15)).tile == (15, 10)       # the north, 5 steps
    t = _walk_away(ex, m, [(29, 19)])                                  # one jump of 23 steps: kept
    assert t.tile == (15, 10) and t.steps == 23
    ex, m = _field()
    m.rim -= {(-1, 8), (-1, 9)}      # WP7.31: the west seen past its edge on 10 rows of 20, not most of it
    _target(ex, "2.2", FIELD, (15, 15))
    t = _walk_away(ex, m, [(17, 16), (20, 17)])                        # 8, 12: growing, kept
    assert t.tile == (15, 10) and t.steps == 12
    t = _walk_away(ex, m, [(24, 18)])                                  # 17: 3 acts, and >= 5 + 8
    assert 17 >= 5 + AWAY_STEPS and ("2.2", 2, "up", ex.acts) in ex.targets_done
    assert t.text.startswith("The west side")
    # The same walk while more of the north comes into view: picked again from where the player is.
    ex, m = _field()
    _target(ex, "2.2", FIELD, (15, 15))
    _walk_away(ex, m, [(17, 16), (20, 17)])
    m.seen |= {(x, 7) for x in range(30)}
    t = _walk_away(ex, m, [(24, 18)])
    assert ex.targets_done == [] and t.text.startswith("The north side") and t.tile != (15, 10)


# --- the real game ------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _walk(adapter, limit, done):
    """Act on nothing but the target: walk to its tile, then the press it names. In a battle press A,
    and heal the party when it is over (the walker must not black out). The lines seen."""
    lines = []
    for _ in range(limit):
        o = adapter.observe()
        t = adapter.last_target
        if t is None:
            if o.mode == "overworld":
                break
            adapter.act([Press(Button.A)], auto_advance_text=True)
            if adapter.observe().mode == "overworld":
                adapter.operator_command("heal")
            continue
        lines.append(t.text)
        r = adapter.act([WalkTo(*t.tile)] + ([Press(Button[t.press.upper()])] if t.press else []),
                        auto_advance_text=True)
        if done(adapter.observe(), r):
            break
    return lines


@pytest.mark.rom
def test_rom_after_the_rival_battle_the_walker_leaves_pallet_town_north(bridge):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge)
    a.resume(FIX / "lab_rival_done.state")
    a.observe()
    lines = _walk(a, 6, lambda o, r: o.location == "Route 1")
    assert a.observe().location == "Route 1" and len(lines) == 3
    assert lines[1].startswith("Nothing left here. In Pallet Town (through the exit mat at (6,12), ")
    assert lines[1].endswith(": the north edge at x=12..13 has not been used.")
    assert lines[2] == ("A way out of here you have not used: the north edge at x=12..13, 18 steps from here "
                        "to (12,0) (north of you), then UP crosses it.")


@pytest.mark.rom
def test_rom_on_route_1_the_walker_reaches_viridian_city_and_is_never_sent_south(bridge):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge)
    a.resume(FIX / "route1_turn150.state")
    a.observe()
    lines = _walk(a, 60, lambda o, r: o.location == "Viridian City")
    assert a.observe().location == "Viridian City"
    assert all(line.startswith(("The north side of this place", "A way out of here you have not used: the north edge"))
               for line in lines), lines
    assert len(lines) <= 12
