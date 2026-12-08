"""The bench's stalls tests V1 and C1 (WP5.6): the condition ``item_gained``, the recipes' operator-free memory, the
two arms' configs, and, with the ROM, each pass condition firing when played through ``tools/bench.py``'s ``run_job``
(the bench's own path: the seed's idle frames, the resume with the Qwen 4 game's memory, the scenario's conditions).

V1's pass (HM01 in the bag) is reached by the operator command ``give HM01`` written between frames before the first
act, as a stand-in for the captain; C1's (Route 5) by walking the way the parts fix shows: go_to the east part of
Cerulean City (through House 2 and the hole in its back wall), then south across the edge.
"""
from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

import pytest

from harness.core.config import load_config
from harness.core.model_client import ModelResponse
from harness.gen3.milestones import GameNow, MilestoneTracker, Reading, is_condition
from harness.gen3.scenarios import bench_table

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import bench  # noqa: E402

# --------------------------------------------------------------------------------------
# Without the ROM
# --------------------------------------------------------------------------------------


def _now(items):
    return Reading((), GameNow((3, 5), "MAP_VERMILION_CITY", False, "none", ((129, 136),), items))


def test_item_gained_counts_a_tm_or_hm_by_its_number():
    assert is_condition("item_gained:HM01") and not is_condition("item_gained:")
    t = MilestoneTracker()
    t.watch(["item_gained:HM01", "item_gained:POTION", "item_gone:TM28"])
    t.reset(_now({"potion": 11, "tm28 dig": 1}))
    assert t.update(_now({"potion": 11, "tm28 dig": 1})) == []
    assert t.update(_now({"potion": 10, "tm28 dig": 1})) == []                  # fewer is not gained
    assert t.update(_now({"potion": 10, "tm28 dig": 1, "hm01 cut": 1})) == ["item_gained:HM01"]
    assert t.update(_now({"potion": 12, "hm01 cut": 1})) == ["item_gained:POTION", "item_gone:TM28"]
    t = MilestoneTracker()
    t.watch(["item_gained:HM01"])
    t.reset(_now({"hm01 cut": 1}))
    assert t.update(_now({"hm01 cut": 1})) == []                                # held at the start: not gained
    t = MilestoneTracker()
    t.watch(["item_gained:TM0"])                                                # not a TM number: the name only
    t.reset(_now({}))
    assert t.update(_now({"tm01 focus punch": 1})) == []


def test_the_stalls_group_and_its_recipes():
    assert [t.id for t in bench.pick_tests(None, "stalls")] == ["V1", "C1"]
    table = bench_table()
    assert table["V1"].scenario.pass_milestone == "item_gained:HM01" and table["V1"].scenario.budget_turns == 200
    assert table["C1"].scenario.pass_milestone == "entered:MAP_ROUTE5" and table["C1"].scenario.budget_turns == 150
    for test in ("V1", "C1"):
        t = table[test]
        assert t.memory and t.scenario.fail_milestones == ()
        recipe = bench.RECIPES[t.scenario.name]
        assert recipe.memory and recipe.no_operator
        loop = json.loads(Path(str(t.scenario.state_path) + ".loop.json").read_text())
        knowledge = json.loads(Path(str(t.scenario.state_path) + ".knowledge.json").read_text())
        assert not set(bench.OPERATOR_LOOP_KEYS) & set(loop) and not knowledge.get("pinned")
        assert loop["turn"] + 1 == recipe.to_turn


def test_operator_memory_is_taken_out(tmp_path):
    kpath = tmp_path / "k.json"
    kpath.write_text(json.dumps({"goals": ["Go north"], "pinned": ["Catch a new pokemon."]}))
    loop = {"turn": 10, "hints": [{"text": "use Peck"}], "tips": {"tips": []}}
    assert bench.no_operator_memory(loop, kpath) == "operator memory taken out: loop hints (1), loop tips (1), pinned goals (1)"
    assert loop == {"turn": 10} and json.loads(kpath.read_text()) == {"goals": ["Go north"]}
    assert bench.no_operator_memory(loop, kpath) == "operator memory taken out: none was held"


def _flat(obj, prefix=""):
    if not dataclasses.is_dataclass(obj):
        return {prefix[:-1]: obj}
    out = {}
    for f in dataclasses.fields(obj):
        out.update(_flat(getattr(obj, f.name), f"{prefix}{f.name}."))
    return out


def _differences(a: str, b: str) -> dict[str, tuple]:
    one, two = (_flat(load_config(ROOT / "configs" / name)) for name in (a, b))
    return {k: (one.get(k), two.get(k)) for k in sorted(set(one) | set(two)) if one.get(k) != two.get(k)}


def test_the_arms_differ_only_in_what_they_say():
    base = _differences("long_strata_qwen4_moon_menu.toml", "bench_strata_qwen4_mem_base.toml")
    # help.battle_record (WP8.51): the long game follows the new default, the base arm is pinned off
    assert set(base) == {"help.tips", "prompt.tips", "prompt.reasoning_turns", "help.battle_record"}
    assert base["help.tips"] == (True, False) and base["prompt.tips"][1] == () and base["prompt.reasoning_turns"] == (3, 0)
    assert base["help.battle_record"] == (True, False)
    bundle = _differences("bench_strata_qwen4_mem_base.toml", "bench_strata_qwen4_mem_bundle.toml")
    assert bundle == {"help.claim_check": (False, True), "help.game_knowledge": (False, True), "help.intent": (False, True), "help.recap": (False, True),
                      "prompt.reasoning_turns": (0, 3)}


# --------------------------------------------------------------------------------------
# With the ROM: each pass condition fires through the bench's own path
# --------------------------------------------------------------------------------------


class StandIn:
    """Answers with the next of ``replies`` (lists of actions); ``before_first(adapter)`` runs on the first call,
    between frames (the trial's first prompt is built, its act not begun)."""

    def __init__(self, replies, adapters, before_first=None):
        self.replies = list(replies)
        self.adapters = adapters
        self.before_first = before_first
        self.calls = 0

    def complete(self, messages, *, seed, schema=None, max_tokens=None, **kwargs):
        if self.calls == 0 and self.before_first is not None:
            self.before_first(self.adapters[-1])
        actions = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        return ModelResponse(text=json.dumps({"reasoning": "stand-in", "actions": actions}), thinking="",
                             thinking_source="none", truncated=False, finish_reason="stop", prompt_tokens=100,
                             completion_tokens=20, cached_tokens=None, server_timings=None, latency_s=0.01, attempts=1,
                             raw="{}")


def _config(tmp_path, rom_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "bench_cfg.toml"
    cfg.write_text(
        f'[model]\nname = "stand-in"\n[run]\nrom_path = "{rom_path}"\nruns_dir = "{tmp_path / "runs"}"\nbase_seed = 1000\n'
        '[help]\npreset = "full"\nnotes = false\nknowledge_base = true\nreflection = false\npathfinder = true\n'
        'walk_around = true\n[prompt]\nmap_style = "rays"\nknowledge_max_entries = 500\n')
    return cfg


def _play(tmp_path, rom_path, test_id, replies, before_first=None, budget=None):
    from harness.__main__ import gen3_adapter_factory
    from harness.core.runlog import read_trial

    adapters = []

    def make(config):
        adapters.append(gen3_adapter_factory(config))
        return adapters[-1]

    job = bench.plan([str(_config(tmp_path, rom_path))], bench.pick_tests(test_id, None), 1)[0]
    model = StandIn(replies, adapters, before_first)
    runs = tmp_path / "runs"
    reason = bench.run_job(job, runs, model=model, adapter_factory=make, report=lambda line: None, budget_turns=budget)
    run = next(p for p in runs.iterdir() if p.is_dir() and not p.name.startswith("."))
    return reason, read_trial(run / "trial_1")


@pytest.mark.rom
def test_v1_starts_by_the_building_plot_and_passes_when_hm01_is_in_the_bag(tmp_path, rom_path):
    gave = []
    reason, data = _play(tmp_path, rom_path, "V1", [[{"button": "B"}]],
                         before_first=lambda a: gave.append(a.operator_command("give HM01")))
    first = data.records[0]
    assert first.turn == 7711 and first.facts["location"] == "Vermilion City" and first.facts["mode_detail"] == "free"
    assert (first.facts["x"], first.facts["y"]) == (33, 12)
    assert "Battle the Vermilion City Gym Leader (Lt. Surge)" in first.prompt          # the run's own goals came along
    assert "S.S. Ticket" in first.prompt and "HM01" not in json.dumps(first.facts.get("snapshot", {}).get("bag"))
    assert gave and "HM01" in gave[0]
    assert reason == "passed" and data.trial["milestones"] == {"item_gained:HM01": 7711}, (reason, data.trial)


@pytest.mark.rom
def test_v1_does_not_pass_without_hm01(tmp_path, rom_path):
    reason, data = _play(tmp_path, rom_path, "V1", [[{"button": "B"}]], budget=2)
    assert reason == "budget" and data.trial["milestones"] == {}, data.trial


@pytest.mark.rom
def test_c1_the_way_through_house_2_reaches_route_5(tmp_path, rom_path):
    east = [{"go_to": "Cerulean City (east part)"}]
    reason, data = _play(tmp_path, rom_path, "C1", [east, east, [{"walk_to": [32, 39]}, {"button": "DOWN"}]])
    first = data.records[0]
    assert first.turn == 6254 and first.facts["location"] == "Cerulean City" and first.facts["mode_detail"] == "free"
    assert (first.facts["x"], first.facts["y"]) == (30, 31)
    assert "Get Cut (HM01) from S.S. Anne passenger or find alternative route to Vermilion" in first.prompt
    assert "Location: Cerulean City (west part)" in first.prompt
    assert "entered Cerulean City - House 2" in data.records[0].feedback
    assert "entered Cerulean City (east part)" in data.records[1].feedback
    assert reason == "passed", (reason, data.trial, [r.feedback for r in data.records])
    assert data.trial["milestones"] == {"entered:MAP_CERULEAN_CITY_HOUSE2": 6254, "entered:MAP_ROUTE5": 6256}
