"""WP5.7: the bench's goal_tie and retreat experiments (design_v2): the arm X1, the build fixes of ``tools/bench.py``
(knowledge replayed to the start turn and checked against the logged goals, trial conditions cleared, bench labels
stripped), and the new tests' table entries.

No ROM: the configs, the helpers on made-up memories and prompts, and each new save's sidecars against what its
recipe promises (no bench condition carried, no operator memory, seen texts and the record of wild battles seeded,
recaps and a ledger for the retreats). That every new save starts through the runner is
``test_bench.py``'s ``test_every_bench_test_starts_through_the_runner``; ``tools/bench_validate.py`` checks the
rendered prompts.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.config import parse_config
from harness.core.memory import KnowledgeBase
from harness.gen3.milestones import MilestoneTracker
from harness.gen3.scenarios import BENCH, BENCH_STATES
from tests.test_bench import bench
from tests.test_bench_stalls import _differences

ROOT = Path(__file__).resolve().parent.parent


def test_x1_is_x0_plus_goal_tie_and_nothing_else():
    assert _differences("bench_strata_qwen4_mem_battlerecord.toml", "bench_strata_qwen4_mem_battlerecord_goaltie.toml") == {
        "help.goal_tie": (False, True)}


def _new_saves() -> set[str]:
    return {Path(t.scenario.state_path).name.removesuffix(".state") for t in BENCH if t.group in NEW_GROUPS}


def test_recipes_before_wp57_keep_their_build():
    new = _new_saves()
    assert new <= set(bench.RECIPES)
    for name, r in bench.RECIPES.items():
        if name not in new:          # R2, V1, C1, B8, H2 were built with the checkpoint's memory: left so
            assert not (r.memory_to_turn or r.clear_milestones or r.strip_bench_labels or r.learned_prefix
                        or r.recap_prefix_turn), name
        else:
            assert r.memory and r.no_operator, name


class Places:
    """A stand-in adapter for ``replay_knowledge``: ``place_of`` names a place for a text with "(3,4)" in it."""

    def place_of(self, text):
        return "Route 25" if "(3,4)" in text else None


def _kb():
    return KnowledgeBase(200, 60)


def test_logged_changes_replay_through_the_knowledge_base_and_stamp_new_goals():
    kb = _kb()
    kb.set_goals(["Catch a new pokemon"], 10, "Route 24")
    skipped: dict[str, int] = {}
    logged = {"changes": [
        {"kind": "goals", "turn": 12, "old": ["Catch a new pokemon"], "new": ["Catch a new pokemon", "Check the ball at (3,4)"],
         "place": "Route 25"},
        {"kind": "side_goals", "turn": 12, "old": [], "new": ["Talk to the hiker"], "place": "Route 25"},
        {"kind": "added", "turn": 12, "name": "Route 25 grass", "new": "Tall grass east of the bridge", "place": "Route 25"},
        {"kind": "set_aside", "turn": 12, "old": [], "new": [{"text": "Go to Cerulean City", "turn": 11}]},
        {"kind": "refused", "turn": 12, "name": "x", "reason": "restates"},
        {"kind": "pinned", "turn": 12, "old": [], "new": ["Catch an oddish"], "by": "operator"},
    ]}
    bench.replay_knowledge(kb, logged, Places(), skipped)
    assert kb.goals == ("Catch a new pokemon", "Check the ball at (3,4)")
    assert kb.goal_stamp("Catch a new pokemon").turn == 10                      # carried, as in play
    new = kb.goal_stamp("Check the ball at (3,4)")
    assert (new.turn, new.place, new.about) == (12, "Route 25", "Route 25")
    assert kb.side_goals == ("Talk to the hiker",) and kb.pinned == ("Catch an oddish",)
    assert [a.text for a in kb.set_aside] == ["Go to Cerulean City"] and skipped == {"refused": 1}
    assert any(e.name == "Route 25 grass" for e in kb.entries)


def _prompt(pins, goals, side=None):
    parts = ["=== SYSTEM ===\nrules", "=== USER ==="]
    if pins:
        parts.append("## Goals set by the person running this game\n" + "\n".join(f"{i}. {g}" for i, g in enumerate(pins, 1))
                     + "\nThese stay until that person takes them off. Work toward them alongside your own goals.\n")
    parts.append("## Your goals\n" + "\n".join(goals) + "\n")
    if side is not None:
        parts.append("## Side goals: things to look at when you are near them\n" + "\n".join(side) + "\n")
    parts.append("## Facts\nName: RED")
    return "\n".join(parts)


def test_the_rebuilt_goals_are_checked_against_the_logged_sections(tmp_path):
    config = parse_config({"help": {"notes": False, "knowledge_base": True, "side_goals": True}})
    kb = _kb()
    kb.set_goals(["Catch a new pokemon", "Check the ball at (3,4)"], 12, "Route 25", about=Places().place_of)
    kb.set_side_goals(["Talk to the hiker"], 12, "Route 25")
    kb.set_pinned(["Catch an oddish"], 5)
    path = tmp_path / "k.json"
    kb.save(path)
    good = _prompt(["Catch an oddish"], ["1. Catch a new pokemon  [written turn 12, while in Route 25]",
                                         "     (a goal note the adapter adds)",
                                         "2. Check the ball at (3,4)  [in Route 25; written turn 12]",
                                         "Tall grass nearest: (5,5), 7 steps from here."],
                   ["- Talk to the hiker  [written turn 12, while in Route 25]"])
    assert bench.goal_sections_check(path, config, 20, good) == []
    swapped = good.replace("1. Catch a new pokemon", "1. Catch an abra")
    assert bench.goal_sections_check(path, config, 20, swapped)[0].startswith("goals:")
    no_pin = _prompt([], ["1. Catch a new pokemon  [written turn 12, while in Route 25]",
                          "2. Check the ball at (3,4)  [in Route 25; written turn 12]"], ["- Talk to the hiker  [written turn 12, while in Route 25]"])
    assert bench.goal_sections_check(path, config, 20, no_pin)[0].startswith("pinned:")
    assert bench.goal_sections_check(path, config, 20, "") == ["turn 20 is not in the log"]


def test_trial_conditions_are_cleared_and_story_milestones_kept():
    class A:
        tracker = MilestoneTracker()

    a = A()
    a.tracker.reset(["boulder_badge", "entered:MAP_MT_MOON_1F", "left_place"])
    line = bench.clear_conditions(a)
    assert a.tracker.all_true() == ("boulder_badge",) and "entered:MAP_MT_MOON_1F" in line


def test_bench_labels_are_stripped_from_a_recap_sidecar(tmp_path):
    path = tmp_path / "x.state.recap.json"
    path.write_text(json.dumps({"recaps": [{"first_turn": 1, "last_turn": 2, "places": [],
                                            "harness": "Turns 1-2: all in Route 4. Milestones reached: entered:MAP_MT_MOON_1F."}],
                                "open": [{"turn": 3, "milestones": ["entered:MAP_MT_MOON_B1F"]}]}))
    assert "2 texts" in bench.strip_recap_labels(path)
    assert "entered:" not in path.read_text()


# --------------------------------------------------------------------------------------
# The new tests and their saves
# --------------------------------------------------------------------------------------

NEW_GROUPS = ("tie1", "tie2", "tiep", "tiectl", "retreat")


def test_the_new_groups_are_in_the_bench():
    groups = {t.group for t in BENCH}
    assert {"tie1", "tiectl", "retreat"} <= groups
    for t in BENCH:
        if t.group in ("tie1", "tiep"):
            assert t.scenario.pass_milestone == "on_grass" and t.scenario.budget_turns == 5 and not t.scenario.fail_milestones
        elif t.group in ("tie2", "tiectl"):
            assert (t.scenario.pass_milestone, t.scenario.fail_milestones, t.scenario.budget_turns) == (
                "caught", ("whited_out",), 60)
        elif t.group == "retreat":
            assert t.scenario.pass_milestone == "entered_now:MAP_MT_MOON_B2F" and t.scenario.budget_turns == 60
        if t.group in NEW_GROUPS:
            assert t.memory and Path(t.scenario.state_path).is_file(), t.id
            assert t.group in bench.GROUPS


def test_the_new_saves_hold_what_their_recipes_promise():
    for t in BENCH:
        if t.group not in NEW_GROUPS:
            continue
        path = Path(t.scenario.state_path)
        adapter = json.loads(path.with_name(path.name + ".adapter.json").read_text())
        loop = json.loads(path.with_name(path.name + ".loop.json").read_text())
        names = adapter["milestones_at_start"] + adapter["milestones_reached"] + loop["game"]["milestones"]
        assert not any(":" in n for n in names), (t.id, names)          # no bench condition carried
        assert not loop.get("hints") and not loop.get("tips"), t.id
        recap = path.with_name(path.name + ".recap.json")
        if recap.is_file():
            assert "entered:" not in recap.read_text(), t.id
        if t.group in ("tie1", "tie2", "tiep", "tiectl"):
            assert isinstance(adapter.get("battle_record"), dict), t.id     # the record of wild battles is seeded
            assert adapter.get("clues", {}).get("texts"), t.id             # and the seen texts
        if t.group == "retreat":
            assert recap.is_file() and adapter.get("learned"), t.id
