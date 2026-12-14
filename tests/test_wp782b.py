"""WP7.82, the orchestrator's part: what the two large text-only models of Dec 13, 2026 were told wrongly or not told,
and the legs of a go_to journey counted as repeats. Driven from the committed house state through ``act``."""
from __future__ import annotations

import pytest

from harness.core.interfaces import WalkAround
from harness.core.reply import _parse_item
from harness.core.stuck import repeated_actions
from tests.test_wp820 import _entry


def test_the_legs_of_one_journey_are_no_repeat_but_a_go_to_that_gets_nowhere_is():
    def leg(i, spot):
        return ("d", "Route 17 (west part)", 'go to "Fuchsia City"', spot, None, None, i)
    # T25215: "10 times" for one journey of 64-step legs, some cut by battles, all within one long place
    assert repeated_actions([leg(i, f"s{i}") for i in range(10)]) == ()
    assert repeated_actions([leg(0, "z"), leg(1, "a"), leg(2, "a"), leg(3, "b")]) == (('go to "Fuchsia City"', 2),)
    assert repeated_actions([_entry("X", "walk to (4,1), A", i) for i in range(3)]) == (("walk to (4,1), A", 3),)


@pytest.fixture()
def house(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)
    from harness.gen3.scenarios import find_scenario
    adapter.start(find_scenario("S1"), 0)
    adapter.observe()
    _act(adapter, {"walk_to": [10, 2]})
    assert "1F" in adapter.observe().location
    return adapter


def _act(adapter, *items):
    items = [y for i, x in enumerate(items) for y in _parse_item(x, i, pathfinder=True, menu_choice=True)]
    result = adapter.act(items, auto_advance_text=True, walk_around=WalkAround())
    adapter.observe()
    return result


@pytest.mark.rom
def test_a_look_names_the_tile_and_a_talk_the_person(house):
    _act(house, {"walk_to": [4, 1]})
    look = _act(house, {"button": "A"})
    assert "a dialog opened from looking at the tile (4,1), where no person stands" in look.feedback, look.feedback
    talk = _act(house, {"walk_to": [8, 4]}, {"button": "A"})
    assert "where no person stands" not in talk.feedback and "dialog opened" in talk.feedback, talk.feedback


@pytest.mark.rom
def test_the_tile_past_the_mat_underfoot_is_the_way_out(house):
    _act(house, {"walk_to": [4, 7]})
    _act(house, {"button": "DOWN"})
    result = _act(house, {"walk_to": [4, 9]})
    assert "it is past the exit mat you stand on: press DOWN to go out" in result.feedback, result.feedback
    assert "no tile next to it" not in result.feedback
    _act(house, {"button": "DOWN"})
    assert house.observe().location == "Pallet Town"
