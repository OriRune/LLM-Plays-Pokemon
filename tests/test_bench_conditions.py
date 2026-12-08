"""WP5.7: the bench conditions ``on_grass`` and ``entered_now:<MAP>`` (``harness/gen3/milestones.py``).

Without the ROM: both on made-up readings, and that neither is handed over by a reset (``TRIAL_ONLY``).

With the ROM (marked ``rom``): on the R1 save (Route 25, Qwen 4's game, standing in the grass at (3,3)) a
walk whose first step is in the grass and whose end is not latches ``on_grass`` in the act that made it; a
save whose sidecar already lists ``entered:MAP_ROUTE25`` and ``entered_now:MAP_ROUTE25`` as reached, resumed
through the bench's runner, scores ``entered_now:MAP_ROUTE25`` again when the player leaves for Route 24 and
comes back, while ``entered:`` (inherited, so never new) does not.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from harness.core.config import load_config
from harness.core.interfaces import Scenario
from harness.gen3.milestones import GameNow, MilestoneTracker, Reading, is_condition, is_trial_only
from harness.gen3.scenarios import BenchTest
from tests.test_bench import _config, _say, bench

ROOT = Path(__file__).resolve().parent.parent
R1 = ROOT / "states" / "bench" / "r1_route25_catch.state"


def now(map_=(3, 44), const="MAP_ROUTE25", pos=(5, 5), grass=False, battle=False):
    return Reading((), GameNow(map_, const, battle, "none", ((20, 20),), {}, grass=grass, pos=pos))


def tracker(*names, start=None):
    t = MilestoneTracker()
    t.watch(names)
    t.reset(start if start is not None else now())
    return t


def test_the_names_are_conditions_and_trial_only():
    assert is_condition("on_grass") and is_condition("entered_now:MAP_ROUTE25")
    assert not is_condition("entered_now:")
    assert is_trial_only("on_grass") and is_trial_only("entered_now:MAP_MT_MOON_B2F")
    assert not is_trial_only("entered:MAP_MT_MOON_B2F") and not is_trial_only("caught")
    MilestoneTracker().watch(["on_grass", "entered_now:MAP_MT_MOON_B2F"])   # known names


def test_on_grass_latches_on_a_step_onto_grass_only():
    t = tracker("on_grass", start=now(pos=(5, 5), grass=True))       # a start on grass is not an entry
    assert t.update(now(pos=(5, 5), grass=True)) == []                # no step: turning on the spot
    assert t.update(now(pos=(5, 6), grass=False)) == []               # off the grass
    assert t.update(now(pos=(5, 7), grass=True)) == ["on_grass"]      # a step onto grass
    assert t.update(now(pos=(5, 8), grass=True)) == []                # latched once


def test_on_grass_counts_a_step_that_starts_a_battle_and_grass_unread_counts_nothing():
    t = tracker("on_grass")
    assert t.update(now(pos=(5, 6), grass=None)) == []                # not read: nothing
    assert t.update(now(pos=(5, 7), grass=True, battle=True)) == ["on_grass"]


def test_on_grass_on_another_map_counts():
    t = tracker("on_grass", start=now(map_=(3, 43), const="MAP_ROUTE24", pos=(39, 3)))
    assert t.update(now(map_=(3, 44), const="MAP_ROUTE25", pos=(0, 3), grass=True)) == ["on_grass"]


def test_entered_now_needs_a_transition_into_the_map():
    t = tracker("entered_now:MAP_ROUTE25", start=now())                  # starts there: no entry
    assert t.update(now(pos=(6, 5))) == []
    assert t.update(now(map_=(3, 43), const="MAP_ROUTE24")) == []
    assert t.update(now(pos=(0, 3))) == ["entered_now:MAP_ROUTE25"]      # back in


def test_a_reset_never_hands_over_a_trial_only_condition():
    t = MilestoneTracker()
    t.watch(["entered_now:MAP_ROUTE25", "entered:MAP_ROUTE25"])
    t.reset(["boulder_badge", "entered:MAP_ROUTE25", "entered_now:MAP_ROUTE25", "on_grass"])
    assert t.at_start == frozenset({"boulder_badge", "entered:MAP_ROUTE25"})
    assert t.update(now(map_=(3, 43), const="MAP_ROUTE24")) == []        # the start
    assert t.update(now()) == ["entered_now:MAP_ROUTE25"]                # entered: was at the start


# --------------------------------------------------------------------------------------
# With the ROM
# --------------------------------------------------------------------------------------


@pytest.mark.rom
def test_a_walk_that_crosses_grass_mid_way_latches_in_its_act(rom_path):
    from harness.core.interfaces import WalkTo
    from harness.emu.bridge import MgbaBridge
    from harness.gen3 import pathfind
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.tilemap import GRASS

    adapter = Gen3Adapter(MgbaBridge(rom_path))
    adapter.resume(R1, keep_memory=True)
    adapter.watch_milestones(["on_grass"])
    f = adapter.observe().facts
    assert (f["x"], f["y"]) == (3, 3)
    terrain = pathfind.read_terrain(adapter.bridge, adapter.profile)
    route = pathfind.plan(terrain, (3, 3), terrain.player_elevation, (3, 5))
    kinds = [terrain.tile(*s.to, terrain.player_elevation)[0] for s in route.steps]
    assert kinds == [GRASS, kinds[1]] and kinds[1] != GRASS          # grass mid-way, the end off it
    assert adapter.milestones() == []
    adapter.act([WalkTo(3, 5)])
    f = adapter.observe().facts
    assert (f["x"], f["y"]) == (3, 5) and adapter.milestones() == ["on_grass"]


@pytest.mark.rom
def test_a_resumed_save_with_prior_entered_still_scores_a_re_entry(tmp_path, rom_path, monkeypatch):
    save = tmp_path / "start" / "r1_entered.state"
    save.parent.mkdir()
    for p in R1.parent.glob(R1.name + "*"):
        shutil.copyfile(p, save.parent / p.name.replace(R1.name, save.name))
    side = save.with_name(save.name + ".adapter.json")
    data = json.loads(side.read_text())
    data["milestones_reached"] = list(data["milestones_reached"]) + ["entered:MAP_ROUTE25", "entered_now:MAP_ROUTE25"]
    side.write_text(json.dumps(data))
    scenario = Scenario("r1_entered", "test", save, "entered_now:MAP_ROUTE25", 4, (), ("entered:MAP_ROUTE25",))
    cfg = _config(tmp_path, rom_path)
    test = BenchTest("RX", "test", True, scenario)
    from harness.gen3 import scenarios
    monkeypatch.setattr(scenarios, "BENCH", scenarios.BENCH + (test,))     # the runner finds it by name
    job = bench.Job(cfg, load_config(cfg), "x", test, 1)
    turns = [_say([[0, 3], "LEFT"]), _say(["RIGHT"]), _say(["B"]), _say(["B"])]
    from tests.test_loop import ScriptedModel
    from harness.core.runlog import read_trial
    runs = tmp_path / "runs"
    reason = bench.run_job(job, runs, model=ScriptedModel(turns), report=lambda line: None)
    assert not reason.startswith("refused"), reason
    run = next(p for p in runs.iterdir() if p.is_dir() and not p.name.startswith("."))
    data = read_trial(run / "trial_1")
    assert reason == "passed", [r.feedback for r in data.records]
    assert data.trial["milestones"] == {"entered_now:MAP_ROUTE25": data.records[1].turn}
    assert "Route 24" in data.records[0].feedback or data.records[1].facts["map"] != data.records[0].facts["map"]


@pytest.mark.rom
def test_the_grass_reading_holds_in_the_battle_a_grass_step_started(rom_path):
    from harness.core.interfaces import Button, Press
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.facts import read_facts

    adapter = Gen3Adapter(MgbaBridge(rom_path))
    adapter.resume(R1, keep_memory=True)
    adapter.observe()
    for i in range(60):
        adapter.act([Press(Button.RIGHT if i % 2 == 0 else Button.LEFT)])
        facts = read_facts(adapter.bridge, adapter.profile)
        if facts.mode_state.mode == "battle":
            assert facts.milestones_now.now.grass is True
            return
    pytest.fail("no wild battle in 60 steps through the grass")
