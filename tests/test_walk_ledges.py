"""WP7.34 F3: a walk to a ledge stands on its near side instead of jumping it, and every walk that
jumps a ledge says so. Run 20261201-222725 (e2_stale_goal) T189: on Route 1 at (19,16),
``{"walk_to": [19, 20]}`` gave "Walked 4 steps to (19,21), next to (19,20), facing up" (path DDDD,
the last press a jump). Driven on Route 1 from the ``r1_potion`` reader state."""
from pathlib import Path

import pytest

from harness.core.interfaces import WalkTo
from tests.test_pathfind import READER, act, adapter, walks  # noqa: F401  (the adapter fixture)

R1 = READER / "r1_potion.state"


@pytest.mark.rom
def test_rom_walk_to_a_ledge_from_above_stands_above_it(adapter):  # noqa: F811
    r, f = act(adapter, R1, [WalkTo(19, 18)])
    assert (f.snapshot.x, f.snapshot.y) == (19, 18), r.feedback
    adapter.executor.settled, adapter.executor.last_settle = False, None
    r = adapter.act([WalkTo(19, 20)])
    facts, _ = adapter.executor.facts()
    (w,) = walks(r)
    assert (facts.snapshot.x, facts.snapshot.y) == (19, 19)
    assert w["kind"] == "beside" and w["stand"] == [19, 19] and w["face"] is None and w["paths"] == ["D"]
    assert "ledges" not in w
    assert r.feedback.startswith("Walked 1 step to (19,19), next to (19,20), facing down.")
    assert "jumped" not in r.feedback


@pytest.mark.rom
def test_rom_a_walk_that_jumps_a_ledge_says_so(adapter):  # noqa: F811
    r, f = act(adapter, R1, [WalkTo(19, 18)])
    adapter.executor.settled, adapter.executor.last_settle = False, None
    r = adapter.act([WalkTo(19, 22)])
    facts, _ = adapter.executor.facts()
    (w,) = walks(r)
    assert (facts.snapshot.x, facts.snapshot.y) == (19, 22)
    assert w["ledges"] == [[19, 20, "down"]] and w["paths"] == ["DDD"]
    assert r.feedback == ("Walked 3 steps to (19,22). On the way you jumped down the ledge at (19,20): "
                          "it can only be jumped down from above.")
