"""WP7.51: the locked Viridian Gym door named again from other places (the Dec 5, 2026 audit of bench M1, local
Qwen 4 35B on 9235349; all three seed-1 readers found it, each claim reproduced on the trial's saves first).

1. A stop's own tile was not counted as past the stop in the texts of other places (``Explorer._past_stops``),
   so the Gym door (36,10), used from the stop tile (36,11), stayed "not used": "Nothing left here. In Viridian
   City (...): the door at (36,10) has not been used." from Route 2, Pewter City and Mt. Moon, on 70 to 131
   of 250 prompts per arm. Now the stop's own tile is behind it too.
2. A bench trial's conditions (``entered:MAP_MT_MOON_1F`` and the like, latched by the same tracker) were part
   of the story that clears every stop (``evidence.stop_story``), so entering Mt. Moon forgot the door's firm
   stop. Now only the story's milestones count.

The save ``tests/fixtures/wp751/m1_turn4950.state`` is the M1 seed-1 trial's turn-4950 checkpoint (Viridian
City, the door's stop met twice).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.core.reply import action_from_json
from harness.gen3.evidence import stop_story
from tests.test_wp749 import _Profile, _flag_bytes, _var_bytes

FIX = Path(__file__).resolve().parent / "fixtures" / "wp751"


def test_the_stop_story_ignores_a_trials_conditions():
    p = _Profile()
    base = stop_story(_flag_bytes(0x820), _var_bytes(), {"left_house"}, p)
    for cond in ("entered:MAP_MT_MOON_1F", "battle_ended", "healed", "left_place", "whited_out"):
        assert stop_story(_flag_bytes(0x820), _var_bytes(), {"left_house", cond}, p) == base
    assert stop_story(_flag_bytes(0x820), _var_bytes(), {"left_house", "boulder_badge"}, p) != base


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True, choice_types=False)


@pytest.mark.rom
def test_a_door_used_from_a_firm_stop_is_not_named_from_another_place(adapter):
    adapter.resume(FIX / "m1_turn4950.state")
    o = adapter.observe()
    assert o.location == "Viridian City"
    assert adapter.explorer.active_stops("3.1") == [(36, 11)]
    for _ in range(6):
        adapter.act([action_from_json({"go_to": "Route 2"}, "actions")], auto_advance_text=True)
        o = adapter.observe()
        for _ in range(30):
            if o.mode != "battle":
                break
            adapter.act([action_from_json({"button": "A", "count": 1}, "actions")], auto_advance_text=True)
            o = adapter.observe()
        if o.location.startswith("Route 2"):
            break
    assert o.location.startswith("Route 2")
    # before: "Nothing left here. In Viridian City (through the south edge ...): the door at (36,10) has not been used."
    assert "(36,10)" not in (o.target_text or "")
    untried = o.untried_reach_text or o.untried_text or ""
    assert "in Viridian City (through 1 exit): 1 exit not tried" not in untried
    assert "Elsewhere" in untried


@pytest.mark.rom
def test_a_guard_that_stopped_the_player_once_holds_his_whole_row(adapter):
    """WP7.52 (the user's decision of Dec 5, 2026): Route 23's Cascade Badge guard runs from five coord events,
    (10..12,148) and (13..14,149). Stopped on one, the memory kept only that tile, and the next walk north went
    round it through the next column and was stopped again with nothing said. Now the row is one stop."""
    adapter.resume(FIX / "m1f_turn5000.state")

    def act(item):
        r = adapter.act([action_from_json(item, "actions")], auto_advance_text=True)
        o = adapter.observe()
        for _ in range(30):
            if o.mode != "battle":
                break
            r = adapter.act([action_from_json({"button": "A", "count": 1}, "actions")], auto_advance_text=True)
            o = adapter.observe()
        return r, o

    for _ in range(6):
        r, o = act({"go_to": "Route 23"})
        if o.location.startswith("Route 23"):
            break
    assert o.location.startswith("Route 23")
    r, o = act({"walk_to": [11, 140]})
    assert "The game moved you from (13,149) to" in r.feedback
    m = adapter.explorer.maps["3.42"]
    assert sorted(m.stops) == [(10, 148), (11, 148), (12, 148), (13, 149), (14, 149)]
    r, o = act({"walk_to": [11, 140]})
    assert "where you were stopped before by \"You can pass here only if you have the CASCADEBADGE.\"" in r.feedback


@pytest.mark.rom
def test_a_door_turned_back_in_front_of_is_tried_after_its_stop_lapsed(adapter):
    """WP7.53 (the Dec 6, 2026 audit of the hosted goal-menu bench): a stop met once lapses after STOP_ACTS
    acts, and the Gym door (36,10), never pressed into (the game walks the player back from (36,11)), came
    back as "the door at (36,10) has not been used" in the target line, and so in the goal menu's candidates.
    A door whose tile below holds a stop the memory keeps is tried, in force or lapsed."""
    from harness.gen3.explore import STOP_ACTS, _groups
    adapter.resume(FIX / "m1_turn4950.state")
    o = adapter.observe()
    ex = adapter.explorer
    m = ex.maps["3.1"]
    door = next(g for g in _groups(m) if g.tiles[0] == (36, 10))
    assert door.tried and not door.untried
    assert "tried, did not open" in door.status()
    m.stop_info[(36, 11)].times = 1                 # met once, and long ago: the stop lapsed
    m.stops[(36, 11)] = ex.acts - STOP_ACTS - 5
    assert ex.active_stops("3.1") == [(36, 11)]     # WP7.83: it turns everybody back as things stand: no lapse
    ex.shut_stops = {}                              # a stop not known to
    assert ex.active_stops("3.1") == []
    door = next(g for g in _groups(m) if g.tiles[0] == (36, 10))
    assert door.tried
    for _ in range(6):
        adapter.act([action_from_json({"go_to": "Route 2"}, "actions")], auto_advance_text=True)
        o = adapter.observe()
        for _ in range(30):
            if o.mode != "battle":
                break
            adapter.act([action_from_json({"button": "A", "count": 1}, "actions")], auto_advance_text=True)
            o = adapter.observe()
        if o.location.startswith("Route 2"):
            break
    assert o.location.startswith("Route 2")
    assert "(36,10)" not in (o.target_text or "")
    assert "(36,10)" not in (o.untried_reach_text or o.untried_text or "")
    del m.stops[(36, 11)]                           # the stop forgotten (the story moved on): the door is not tried
    door = next(g for g in _groups(m) if g.tiles[0] == (36, 10))
    assert door.untried
