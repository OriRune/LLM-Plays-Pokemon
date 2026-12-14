"""Two faults of Luna's game of Dec 13, 2026, found by its coach (items 108 and 109): a walk that ends facing a boulder
pushed it without a word while Strength was in use, and a goal that gives its coordinate "on Victory Road - 1F" was tagged
and explained as Viridian City's. ``tests/fixtures/wp783b/`` is that game's checkpoint of turn 51950."""
import gzip
import shutil
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround
from harness.core.reply import _parse_item
from harness.gen3.explore import MapMemory, tied_place

FIX = Path(__file__).parent / "fixtures" / "wp783b"
GOAL = ("Reach Victory Road - 2F (west part) by pushing the 1F boulder onto the floor switch at (20,16) on "
        "Victory Road - 1F (south part)")


@pytest.fixture
def adapter(rom_path, tmp_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)
    state = tmp_path / "v.state"
    shutil.copy(FIX / "vroad_51950.state", state)
    Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / "vroad_51950.state.adapter.json.gz").read_bytes()))
    a.resume(state, keep_memory=True)
    a.observe()
    return a


def _act(adapter, *actions):
    items = [y for i, x in enumerate(actions) for y in _parse_item(x, i, pathfinder=True, menu_choice=True)]
    return adapter.act(items, auto_advance_text=True, walk_around=WalkAround()).feedback


def _boulder(adapter):
    return "a boulder (7,18)" in adapter.observe().map_memory_text


@pytest.mark.rom
def test_a_walk_that_ends_facing_a_boulder_only_turns(adapter):
    _act(adapter, {"walk_to": [7, 18]}, {"button": "A"})
    assert "you can move again" in _act(adapter, {"choose": "YES"})        # Strength is in use now
    for _ in range(12):
        if adapter.observe().mode == "battle":
            _act(adapter, {"choose": "RUN"})
            continue
        said = _act(adapter, {"walk_to": [10, 19]})
        if adapter.observe().mode == "battle" or "(10,19)" not in said:
            continue
        said = _act(adapter, {"walk_to": [7, 18]})
        if adapter.observe().mode != "battle":
            break
    assert "to (7,19), next to (7,18), facing up" in said and _boulder(adapter)
    assert _act(adapter, {"button": "UP"}).startswith("Pushed the boulder from (7,18) to (7,17).")


@pytest.mark.rom
def test_the_place_named_after_a_coordinate_is_the_goals(adapter):
    assert adapter.place_of(GOAL) == "Victory Road - 1F"
    note = adapter.spot_of(GOAL, about="Viridian City", written="Viridian City", reach=True)
    assert note is not None and "Viridian" not in note


@pytest.mark.rom
def test_a_note_that_only_mentions_another_place_is_about_this_one(adapter):
    here = "Victory Road - 1F"
    for text in ("Leaving for Route 23 resets moved boulders; the switch at (20,16) is unpressed and the passage at "
                 "(12,14–15) is closed.",
                 "The entrance boulder reset after leaving for Route 23; the switch at (20,16) is still unpressed."):
        note = adapter.spot_of(text, about=None, written=here, reach=True)
        assert note.startswith("Here in Victory Road - 1F, (20,16)") and "Route 23" not in note
    # a tile of the other place that was seen there is still that place's
    note = adapter.spot_of("Route 23's way to the cave is at (6,36).", about=None, written=here, reach=True)
    assert note.startswith("In Route 23, (6,36)")


def test_tied_place():
    maps = [MapMemory("1.39", "Victory Road - 1F", 48, 25), MapMemory("1.40", "Victory Road - 2F", 48, 25),
            MapMemory("3.1", "Viridian City", 48, 40), MapMemory("3.22", "Route 4", 108, 20)]
    name = lambda text: (m := tied_place(text, maps)) and m.name  # noqa: E731
    assert name(GOAL) == "Victory Road - 1F"
    assert name("Read the sign at (20,16) in Viridian City, then go to Route 4") == "Viridian City"
    assert name("Navigate to the ladder at (5,10) to reach the exit to Route 4") is None
    assert name("In Route 4, go to (5,10)") is None
    assert name("From (5,10) in Route 4 to (3,3) in Viridian City") is None
