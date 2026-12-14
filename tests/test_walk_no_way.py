"""WP7.34 F5: "no way on" names a person who holds the target tile itself as such. Run
20261201-231811 (e2_stale_goal) T228 in Oak's lab: ``{"walk_to": [2, 9]}`` ended "Walked 9 of 10 steps
toward (2,9), then no way on was found from (3,9): what stands at (2,10) is in the way", while the
worker was stepping off (2,9) itself (``gObjectEvents``: current (2,10), previous (2,9); the game keeps
a walking person's previous tile until the step ends). Fixture ``walk34/lab_worker_t227.state``: the
run's game after turn 227, replayed from its turn-200 checkpoint (every feedback the same as logged)."""
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround, WalkTo
from harness.gen3.actions import _why_words
from harness.gen3.pathfind import Body, NoWay, why_no_way
from tests.test_pathfind import TextTerrain

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "walk34" / "lab_worker_t227.state"


def test_someone_stepping_off_the_target_is_named_as_on_the_target():
    t = TextTerrain(["#####",
                     "#@..#",
                     "##.##",
                     "##.##"], bodies=(Body((2, 3), (2, 2), 3),))
    why = why_no_way(t, (1, 1), 3, (2, 2))
    assert why == NoWay("people", (2, 3), on_target=True)
    assert _why_words(why, "(2,2)") == ": (2,2) itself was not free: someone was stepping off it to (2,3)"
    # someone in the way elsewhere is said as before
    other = TextTerrain(["#####",
                         "#@..#",
                         "##.##",
                         "##.##"], bodies=(Body((2, 2), (2, 2), 3),))
    why = why_no_way(other, (1, 1), 3, (2, 3))
    assert why == NoWay("people", (2, 2)) and _why_words(why, "(2,3)") == ": what stands at (2,2) is in the way"


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


@pytest.mark.rom
def test_rom_the_walk_waits_for_the_worker(adapter):
    """Since WP7.85 (item 135) the walk lets the worker finish the step first."""
    adapter.load_checkpoint(FIXTURE)
    r = adapter.act([WalkTo(2, 9)], auto_advance_text=True, walk_around=WalkAround(2.0, 4))
    (w,) = r.details["walks"]
    assert w["waited"] > 0 and r.feedback.startswith("Walked 10 steps to (2,9)"), r.feedback


@pytest.mark.rom
def test_rom_the_worker_leaving_the_target_tile(adapter, monkeypatch):
    monkeypatch.setattr("harness.gen3.actions.MOVER_WAIT_FRAMES", 0)
    adapter.load_checkpoint(FIXTURE)
    r = adapter.act([WalkTo(2, 9)], auto_advance_text=True, walk_around=WalkAround(2.0, 4))
    (w,) = r.details["walks"]
    assert w["why"] == "people" and w["near"] == [2, 10] and w["on_target"] is True
    assert r.feedback == ("Walked 9 of 10 steps toward (2,9), then no way on was found from (3,9): (2,9) itself "
                          "was not free: someone was stepping off it to (2,10).")
