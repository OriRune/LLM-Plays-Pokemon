"""Boulders put back without leaving, floors named by number, land beside the water, parts stood in, and walks that wait for
someone who walks about (WP7.85, items 129 to 135; Luna's and Terra's games of Dec 14, 2026).

The ROM tests resume fixtures of ``tools/build_wp785_fixtures.py``; the actions are the model's own."""
import gzip
import re
import shutil
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround
from harness.core.reply import _parse_item
from harness.gen3 import actions, parts
from harness.gen3.explore import MapMemory, floor_named
from harness.gen3.ground import GroundWatch

FIX = Path(__file__).resolve().parent / "fixtures" / "wp785"


@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


@pytest.fixture
def play(bridge, tmp_path):
    def start(name):
        from harness.gen3.adapter import Gen3Adapter
        adapter = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
        state = tmp_path / f"{name}.state"
        shutil.copy(FIX / f"{name}.state", state)
        Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / f"{name}.state.adapter.json.gz").read_bytes()))
        adapter.resume(state, keep_memory=True)
        return adapter, adapter.observe()
    return start


def _act(adapter, *items):
    parsed = [y for i, x in enumerate(items) for y in _parse_item(x, i, pathfinder=True, menu_choice=True)]
    result = adapter.act(parsed, auto_advance_text=True, walk_around=WalkAround())
    return result, adapter.observe()


# ---- 129, 130: a boulder that went back, and the ground it had opened ------------------------------------------------

@pytest.mark.rom
def test_a_boulder_back_at_its_start_without_leaving_is_told(play):
    """T56811: from (20,16) neither the boulder's tile nor its start is on the screen; back at (7,18) two turns later
    the model found it there with nothing said."""
    adapter, _ = play("boulder_56810")
    result, _ = _act(adapter, {"choose": "RUN"}, {"walk_to": [20, 16]})
    assert "The boulder you had moved to (7,13) went out of view and is back where it started, at (7,18)." \
        in result.feedback, result.feedback
    result, _ = _act(adapter, {"walk_to": [7, 18]})
    assert "went out of view" not in result.feedback                     # told once


@pytest.mark.rom
def test_what_stays_open_is_told_on_coming_back(play):
    """T56225: only "the boulder you had moved went back to where it started" was said, and the model took the open gate
    for shut."""
    adapter, _ = play("gate_56223")
    _act(adapter, {"choose": "RUN"}, {"go_to": "Victory Road - 2F"})
    result, _ = _act(adapter, {"go_to": "Victory Road - 1F"})
    assert "went back to where it started, but (12,14..15) are still open." in result.feedback, result.feedback


def test_the_sentence_of_several_boulders():
    g = object.__new__(GroundWatch)
    g._put_back, g._still_open = {3: ((7, 13), (7, 18)), 4: ((2, 2), (5, 2))}, []
    assert g._put_back_sentence() == ("The 2 boulders you had moved went out of view and are back where they started: "
                                      "(2,2) to (5,2), (7,13) to (7,18).")
    assert g._put_back_sentence() is None


# ---- 131: a floor named by its number --------------------------------------------------------------------------------

def _maps(*labels):
    return [MapMemory(f"1.{i}", label, 48, 24) for i, label in enumerate(labels)]


def test_a_bare_floor_number_is_a_floor_of_this_building():
    maps = _maps("Victory Road - 1F", "Victory Road - 2F", "Mt. Moon - 2F", "Pewter City")
    goal = "Investigate the 2F floor switch at (2,19) by pushing the boulder at (3,19) left"
    assert floor_named(goal, maps, "Victory Road - 1F").name == "Victory Road - 2F"
    assert floor_named(goal, maps, "Pewter City") is None                             # no building here
    assert floor_named(goal.replace("2F", "3F"), maps, "Victory Road - 1F") is None   # a floor never seen
    assert floor_named("from 1F to 2F at (2,19)", maps, "Victory Road - 1F") is None  # two floors
    assert floor_named("the 2F switch", maps, "Victory Road - 1F") is None            # no coordinate
    assert floor_named("the 2F switch at (99,19)", maps, "Victory Road - 1F") is None # outside it
    assert floor_named("the 2F switch of Mt. Moon at (2,19)", maps, "Victory Road - 1F") is None


@pytest.mark.rom
def test_a_goal_about_2f_is_not_explained_on_1f(play):
    adapter, _ = play("boulder_56810")
    goal = "Investigate the 2F floor switch at (2,19) by pushing the boulder at (3,19) left"
    assert adapter.place_of(goal) == "Victory Road - 2F"
    assert "Here in Victory Road - 1F" not in (adapter.spot_of(goal, about="Victory Road - 2F") or "")
    assert "Here in Victory Road - 1F" not in (adapter.spot_of(goal, about="Victory Road - 1F") or "")


# ---- 132: land beside the water --------------------------------------------------------------------------------------

@pytest.mark.rom
def test_a_surfer_sees_where_the_land_is(play):
    _, o = play("surfing_56536")
    assert "land: open ground out of the water" in o.map_text
    assert re.search(r"\bland x\d", o.map_text), o.map_text


@pytest.mark.rom
def test_nobody_on_foot_reads_land(play):
    _, o = play("picnicker_30000")
    assert "land: open ground" not in o.map_text


# ---- 134: a part the player has stood in -----------------------------------------------------------------------------

def test_the_words_of_a_part_stood_in():
    assert parts.far_words(None) == "not reached by any way you have used"
    assert parts.far_words(None, True) == parts.BEEN_THERE
    assert parts.far_words(2, True) == "through 2 exits"


@pytest.mark.rom
def test_go_to_says_the_player_has_been_in_a_part(play):
    adapter, _ = play("icefall_29250")
    result, _ = _act(adapter, {"go_to": "Seafoam Islands - B3F"})
    assert f"Seafoam Islands - B3F (east part: {parts.BEEN_THERE})" in result.feedback, result.feedback


# ---- 135: someone who walks about on the only way ---------------------------------------------------------------------

@pytest.mark.rom
def test_a_walk_waits_for_someone_who_walks_about(play):
    """T30001, T30003: a picnicker who wanders about stood in a gap one tile wide on a way used 46 times, and the go_to
    said the way goes on over the water."""
    adapter, _ = play("picnicker_30000")
    result, o = _act(adapter, {"go_to": "Route 14"})
    assert "over the water" not in result.feedback and "of 100 steps toward Route 14" in result.feedback, result.feedback
    assert 0 < result.details["walks"][0]["waited"] <= actions.MOVER_WAIT_FRAMES
    result, o = _act(adapter, {"go_to": "Route 14"})
    assert o.location.startswith("Route 14")


@pytest.mark.rom
def test_someone_who_stays_is_named_and_not_swum_around(play, monkeypatch):
    monkeypatch.setattr(actions, "MOVER_WAIT_FRAMES", 0)
    adapter, _ = play("picnicker_30000")
    result, _ = _act(adapter, {"go_to": "Route 14"})
    assert "over the water" not in result.feedback
    assert "who wanders around at (55,12) is in the way now" in result.feedback, result.feedback
