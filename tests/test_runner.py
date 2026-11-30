"""The scenario runner, the summary and replay, against the fake corridor game and scripted models.

No ROM, no emulator and no server: ``CorridorGame`` and ``ScriptedModel`` come from ``test_loop``.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from harness.core.config import parse_config
from harness.core.interfaces import Scenario
from harness.core.model_client import ModelError
from harness.core.runlog import Attempt, Intervention, RunLog, TurnRecord, read_trial
from harness.core.runner import (
    AdapterUnavailable,
    ModelUnavailable,
    ScenarioError,
    SummaryError,
    format_compare,
    format_report,
    idle_frames_for,
    is_split,
    replay_inputs,
    replay_trial,
    resolve_scenario,
    run_scenario,
    summarise,
    write_summary,
)
from tests.test_loop import RIGHT, CorridorGame, ScriptedModel, reply

STAY = reply([{"button": "A"}])  # does nothing in the corridor
UP = reply([{"button": "UP"}])  # blocked: a stop event


class Game(CorridorGame):
    """The corridor with a scenario table and an identity, like a real adapter."""

    def scenarios(self):
        return {
            "c1_walk": Scenario("c1_walk", "walk right to the end", Path("states/walk.state"), "reached_end", 8),
            "c2_other": Scenario("c2_other", "a second one", Path("states/other.state"), "reached_end", 8),
            "open_run": Scenario("open_run", "no pass milestone", Path("states/walk.state"), None, 4),
        }

    def describe(self):
        return {"game": "corridor", "rom_sha1": "ab" * 20, "core_version": "fake-1.0", "profile": "fake"}


class FileGame(Game):
    """Checkpoints are real files, so a recorded checkpoint load can be replayed."""

    def save_checkpoint(self, path):
        Path(path).write_text(str(self.x))

    def load_checkpoint(self, path):
        self.loaded.append(Path(path).name)
        self.x = int(Path(path).read_text())


class World:
    """Hands out one fresh game per call and lets each trial have its own model script."""

    def __init__(self, scripts, game_class=Game, length=5):
        self.games: list[Game] = []
        self.models = [ScriptedModel(s if isinstance(s, list) else [s]) for s in scripts]
        self.game_class, self.length = game_class, length

    def factory(self):
        game = self.game_class(self.length)
        self.games.append(game)
        return game

    def complete(self, messages, *, seed, schema=None, max_tokens=None):
        model = self.models[min(len(self.games), len(self.models)) - 1]
        return model.complete(messages, seed=seed, schema=schema)


def make_config(tmp_path, help=None, **run):
    values = {"runs_dir": str(tmp_path / "runs"), "scenario": "c1_walk", "trials": 3, "extra_trials_on_split": 2,
              "max_idle_frames": 600, "base_seed": 100, "checkpoint_interval": 50, **run}
    return parse_config({"run": values, "help": help or {}}, base_dir=tmp_path)


def go(tmp_path, scripts, *, game_class=Game, length=5, run=None, help=None, **kwargs):
    world = World(scripts, game_class, length)
    lines: list[str] = []
    outcome = run_scenario(make_config(tmp_path, help, **(run or {})), world.factory, world, report=lines.append, **kwargs)
    return outcome, world, lines


# --------------------------------------------------------------------------
# Trials
# --------------------------------------------------------------------------


def test_three_trials_all_pass(tmp_path):
    outcome, world, lines = go(tmp_path, [RIGHT])
    assert [o.end_reason for o in outcome.trials] == ["passed"] * 3 and not outcome.interrupted
    assert len(world.games) == 3  # a fresh adapter for each trial
    agg = outcome.summary["aggregate"]
    assert agg["passes"] == {"applicable": True, "passed": 3, "counted": 3, "rate": 1.0}
    assert agg["turns_to_pass"] == {"n": 3, "median": 5, "min": 5, "max": 5}
    assert agg["trials"]["split"] is False and agg["trials"]["started"] == 3
    assert outcome.summary["run"]["complete"] is True
    assert lines[0].startswith("Run folder: ") and "trial 3/3: passed after 5 turns" in lines[-1]
    run_dir = outcome.run_dir
    assert (run_dir / "summary.json").exists() and (run_dir / "run.json").exists()
    assert json.loads((run_dir / "summary.json").read_text()) == outcome.summary
    assert sorted(p.name for p in run_dir.glob("trial_*")) == ["trial_1", "trial_2", "trial_3"]


def test_canonical_scenario_name_is_recorded_for_a_short_form(tmp_path):
    outcome, _, _ = go(tmp_path, [RIGHT], run={"scenario": "C1", "trials": 1})
    assert outcome.scenario.name == "c1_walk" and outcome.run_dir.name.endswith("_c1_walk_baseline")
    assert 'scenario = "c1_walk"' in (outcome.run_dir / "config.toml").read_text()
    info = json.loads((outcome.run_dir / "run.json").read_text())
    assert info["scenario"]["pass_milestone"] == "reached_end" and info["provenance"]["rom_sha1"] == "ab" * 20
    assert "harness_git_commit" in info["provenance"]
    assert "# rom_sha1: " + "ab" * 20 in (outcome.run_dir / "config.toml").read_text()


def test_three_trials_all_fail_and_no_extra_trials(tmp_path):
    outcome, world, _ = go(tmp_path, [STAY])
    assert [o.end_reason for o in outcome.trials] == ["budget"] * 3 and len(world.games) == 3
    agg = outcome.summary["aggregate"]
    assert agg["passes"]["passed"] == 0 and agg["passes"]["rate"] == 0.0 and agg["turns_to_pass"] is None
    assert agg["trials"]["split"] is False and outcome.summary["run"]["complete"] is True
    assert all(r["outcome"] == "failed" and r["turns"] == 8 for r in outcome.summary["trials"])


def test_split_result_runs_the_extra_trials(tmp_path):
    outcome, world, lines = go(tmp_path, [RIGHT, STAY, STAY, RIGHT, STAY])
    assert len(outcome.trials) == 5 and len(world.games) == 5
    assert any("Split result (1 of 3 counted trials passed): running 2 extra trials" in line for line in lines)
    assert any(line.startswith("trial 5/5:") for line in lines)
    agg = outcome.summary["aggregate"]
    assert agg["passes"]["passed"] == 2 and agg["passes"]["counted"] == 5
    assert agg["trials"]["split"] is True and agg["trials"]["extra_planned"] == 2
    assert outcome.summary["run"]["complete"] is True


def test_extra_trials_are_not_repeated_and_can_be_switched_off(tmp_path):
    # trial 4 and 5 both fail: still only five trials (the check happens once)
    outcome, _, _ = go(tmp_path, [RIGHT, STAY])
    assert len(outcome.trials) == 5
    outcome, _, _ = go(tmp_path, [RIGHT, STAY], run={"extra_trials_on_split": 0})
    assert len(outcome.trials) == 3


def test_split_rule_for_other_trial_counts():
    assert is_split([True, False]) and is_split([False, True, False, False])
    assert not is_split([]) and not is_split([True]) and not is_split([False])
    assert not is_split([True, True]) and not is_split([False, False])


def test_two_trials_one_pass_is_split_and_one_trial_never_is(tmp_path):
    outcome, _, _ = go(tmp_path, [RIGHT, STAY], run={"trials": 2, "extra_trials_on_split": 1})
    assert len(outcome.trials) == 3
    outcome, _, _ = go(tmp_path, [RIGHT], run={"trials": 1})
    assert len(outcome.trials) == 1


def test_excluded_trials_do_not_count_towards_the_split(tmp_path):
    down = ModelError("connection", "refused")
    # trial 1 errors (excluded), 2 passes, 3 fails: two counted, one passed -> split
    outcome, _, _ = go(tmp_path, [[down], RIGHT, STAY, RIGHT, RIGHT])
    assert len(outcome.trials) == 5
    assert outcome.trials[0].end_reason == "error"
    agg = outcome.summary["aggregate"]["trials"]
    assert agg["counted"] == 4 and agg["excluded"]["error"] == 1
    # and a lone pass next to an errored trial is not a split
    outcome, _, _ = go(tmp_path, [[down], RIGHT, RIGHT])
    assert len(outcome.trials) == 3 and outcome.summary["aggregate"]["passes"]["passed"] == 2


def test_seeds_and_idle_offsets_are_pure_functions_of_base_seed_and_trial(tmp_path):
    outcome, world, _ = go(tmp_path, [RIGHT], run={"base_seed": 100})
    rows = outcome.summary["trials"]
    assert [r["seed"] for r in rows] == [101, 102, 103]
    assert [r["idle_frames"] for r in rows] == [idle_frames_for(s, 600) for s in (101, 102, 103)]
    assert len({r["idle_frames"] for r in rows}) == 3  # the trials differ on purpose
    assert [g.started_with for g in world.games] == [("c1_walk", r["idle_frames"]) for r in rows]
    # a second run with the same base seed idles exactly the same
    again, _, _ = go(tmp_path, [RIGHT], run={"base_seed": 100})
    assert [r["idle_frames"] for r in again.summary["trials"]] == [r["idle_frames"] for r in rows]
    other, _, _ = go(tmp_path, [RIGHT], run={"base_seed": 200})
    assert [r["idle_frames"] for r in other.summary["trials"]] != [r["idle_frames"] for r in rows]
    # trial.json records what was used
    trial = read_trial(outcome.run_dir / "trial_2").trial
    assert (trial["seed"], trial["idle_frames"]) == (102, rows[1]["idle_frames"])


def test_idle_frames_for_is_bounded_and_spread():
    values = [idle_frames_for(seed, 600) for seed in range(1000)]
    assert min(values) >= 0 and max(values) <= 600 and len(set(values)) > 300
    assert idle_frames_for(5, 600) == idle_frames_for(5, 600)
    assert all(idle_frames_for(seed, 0) == 0 for seed in range(50))


def test_assisted_trial_is_excluded_from_the_pass_rate(tmp_path):
    def on_turn(trial, record):
        if trial.n == 2 and record.turn == 1:
            (trial.path / "operator" / "hint.txt").write_text("Keep going right.")

    outcome, _, lines = go(tmp_path, [RIGHT], on_turn=on_turn)
    agg = outcome.summary["aggregate"]
    assert agg["passes"] == {"applicable": True, "passed": 2, "counted": 2, "rate": 1.0}
    assert agg["trials"]["excluded"] == {"assisted": 1, "error": 0, "stopped": 0, "unfinished": 0, "total": 1}
    row = outcome.summary["trials"][1]
    assert row["assisted"] and row["passed"] is True and row["counted"] is False
    assert row["excluded_because"] == ["assisted"] and row["intervention_count"] == 1
    assert agg["turns_to_pass"]["n"] == 2 and agg["excluded_turns"] == 5
    assert outcome.trials[1].assisted and any("trial 2/3" in line and "assisted, not counted" in line for line in lines)
    assert "no: assisted" in format_report(outcome.summary)


def test_errored_trial_is_counted_separately_and_the_run_goes_on(tmp_path):
    down = ModelError("connection", "refused")
    outcome, _, lines = go(tmp_path, [RIGHT, [down], RIGHT])
    assert [o.end_reason for o in outcome.trials] == ["passed", "error", "passed"]
    agg = outcome.summary["aggregate"]
    assert agg["passes"]["passed"] == 2 and agg["passes"]["counted"] == 2
    assert agg["trials"]["excluded"]["error"] == 1
    assert any("ERROR after 5 turns" in line and "not counted" in line for line in lines)
    row = outcome.summary["trials"][1]
    assert row["outcome"] == "error" and row["counted"] is False and "in a row" in row["error"]
    # the failed model calls are reported, not counted as invalid replies
    assert row["metrics"]["replies"]["model_errors"] == 5 and row["metrics"]["replies"]["received"] == 0
    assert row["metrics"]["skipped"]["model_error_turns"] == 5


def test_an_exception_in_the_game_is_an_errored_trial_not_a_crashed_run(tmp_path):
    class Breaks(Game):
        def act(self, presses, **kwargs):
            raise RuntimeError("emulator fell over")

    world = World([RIGHT])
    games = []

    def factory():
        game = (Breaks if len(games) == 1 else Game)(5)
        games.append(game)
        world.games.append(game)
        return game

    outcome = run_scenario(make_config(tmp_path), factory, world)
    assert [o.end_reason for o in outcome.trials] == ["passed", "error", "passed"]
    assert "emulator fell over" in outcome.summary["trials"][1]["error"]


def test_adapter_failure_for_a_later_trial_is_an_errored_trial(tmp_path):
    world = World([RIGHT])

    def factory():
        if len(world.games) == 1:
            world.games.append(None)
            raise OSError("cannot open the ROM")
        return world.__class__.factory(world)

    outcome = run_scenario(make_config(tmp_path), factory, world)
    assert [o.end_reason for o in outcome.trials] == ["passed", "error", "passed"]
    assert "cannot open the ROM" in outcome.summary["trials"][1]["error"]


def test_open_run_has_no_pass_or_fail(tmp_path):
    outcome, world, lines = go(tmp_path, [RIGHT], run={"scenario": "open"})
    assert outcome.scenario.name == "open_run" and len(outcome.trials) == 3  # never split
    agg = outcome.summary["aggregate"]
    assert agg["passes"] == {"applicable": False, "passed": None, "counted": 3, "rate": None}
    assert agg["turns_to_pass"] is None and agg["trials"]["split"] is False
    assert all(r["outcome"] == "completed" and r["passed"] is None and r["turns"] == 4 for r in outcome.summary["trials"])
    assert outcome.summary["identity"]["scenario"]["open_run"] is True
    assert any("open run" in line for line in lines)
    report = format_report(outcome.summary)
    assert "open run, no pass milestone" in report and "Passed     n/a" in report
    assert "open (3)" in format_compare([outcome.summary])


def test_budget_override_is_recorded(tmp_path):
    outcome, _, _ = go(tmp_path, [STAY], budget_turns=3, run={"trials": 1})
    assert outcome.trials[0].turns == 3
    scen = outcome.summary["identity"]["scenario"]
    assert scen["budget_turns"] == 3 and scen["budget_overridden"] is True
    with pytest.raises(Exception, match="budget"):
        go(tmp_path, [STAY], budget_turns=0)


# --------------------------------------------------------------------------
# Failing before the first trial
# --------------------------------------------------------------------------


def test_unknown_scenario_lists_the_valid_names_and_creates_nothing(tmp_path):
    world = World([RIGHT])
    with pytest.raises(ScenarioError) as info:
        run_scenario(make_config(tmp_path, scenario="s9"), world.factory, world)
    assert "c1_walk" in str(info.value) and "open_run" in str(info.value) and info.value.exit_code == 3
    assert not (tmp_path / "runs").exists()


def test_scenario_lookup_forms():
    game = Game()
    assert resolve_scenario(game, "c1_walk").name == "c1_walk"
    assert resolve_scenario(game, "C1").name == "c1_walk"  # case, and the part before the underscore
    assert resolve_scenario(game, "C2_oth").name == "c2_other"  # prefix
    assert resolve_scenario(game, "open").name == "open_run"
    with pytest.raises(ScenarioError, match="ambiguous"):
        resolve_scenario(game, "c")
    with pytest.raises(ScenarioError, match="valid names: c1_walk, c2_other, open_run"):
        resolve_scenario(game, "nope")


def test_the_adapters_own_lookup_is_used_when_it_has_one():
    class WithLookup(Game):
        def find_scenario(self, name):
            if name == "walk":
                return self.scenarios()["c1_walk"]
            raise KeyError(name)

    assert resolve_scenario(WithLookup(), "walk").name == "c1_walk"
    assert resolve_scenario(WithLookup(), "c2").name == "c2_other"  # then the generic forms


def test_an_adapter_that_refuses_fails_before_anything_is_written(tmp_path):
    def refuse():
        raise RuntimeError("unsupported ROM: found game code 'XXXX'")

    with pytest.raises(AdapterUnavailable, match="unsupported ROM") as info:
        run_scenario(make_config(tmp_path), refuse, World([RIGHT]))
    assert info.value.exit_code == 4 and not (tmp_path / "runs").exists()


def test_an_unreachable_model_server_fails_before_the_first_trial(tmp_path):
    class Down:
        def list_models(self):
            raise ModelError("connection", "connection refused", attempts=3)

        def complete(self, *a, **k):  # pragma: no cover - must not be reached
            raise AssertionError("a trial was started")

    world = World([RIGHT])
    with pytest.raises(ModelUnavailable, match="cannot be reached") as info:
        run_scenario(make_config(tmp_path), world.factory, Down())
    assert info.value.exit_code == 5 and not (tmp_path / "runs").exists()


def test_a_reachable_model_server_that_does_not_list_the_name_only_warns(tmp_path):
    class Lists(World):
        def list_models(self):
            return ["something-else"]

    world = Lists([RIGHT])
    lines: list[str] = []
    run_scenario(make_config(tmp_path, trials=1), world.factory, world, report=lines.append)
    assert any(line.startswith("warning: the server lists something-else") for line in lines)


# --------------------------------------------------------------------------
# Interruption
# --------------------------------------------------------------------------


class InterruptingModel(World):
    """Raises KeyboardInterrupt on its Nth call, like Ctrl-C during a request."""

    def __init__(self, scripts, at_call, **kw):
        super().__init__(scripts, **kw)
        self.at_call, self.count = at_call, 0

    def complete(self, messages, *, seed, schema=None, max_tokens=None):
        self.count += 1
        if self.count == self.at_call:
            raise KeyboardInterrupt
        return super().complete(messages, seed=seed, schema=schema)


def test_interrupt_mid_trial_leaves_a_valid_incomplete_summary(tmp_path):
    world = InterruptingModel([RIGHT], at_call=7)  # trial 1 takes 5 calls; trial 2 is cut in its 2nd turn
    lines: list[str] = []
    outcome = run_scenario(make_config(tmp_path), world.factory, world, report=lines.append)
    assert outcome.interrupted and [o.end_reason for o in outcome.trials] == ["passed", "stopped"]
    assert len(world.games) == 2  # trial 3 never started
    summary = json.loads((outcome.run_dir / "summary.json").read_text())
    assert summary == outcome.summary == summarise(outcome.run_dir)
    assert summary["run"]["complete"] is False
    assert any("trial 2 was stopped" in r for r in summary["run"]["incomplete_reasons"])
    assert any("trial 3 not run" in r for r in summary["run"]["incomplete_reasons"])
    agg = summary["aggregate"]
    assert agg["passes"]["counted"] == 1 and agg["trials"]["excluded"]["stopped"] == 1
    assert read_trial(outcome.run_dir / "trial_2").trial["end_reason"] == "stopped"
    assert "INCOMPLETE" in format_report(summary) and "not counted" in lines[-1]


def test_interrupt_between_trials_and_the_should_stop_flag(tmp_path):
    state = {"stop": False}

    def on_turn(trial, record):
        if trial.n == 1 and record.turn == 5:
            state["stop"] = True  # the operator pressed Ctrl-C during trial 1's last turn

    world = World([RIGHT])
    outcome = run_scenario(make_config(tmp_path), world.factory, world, should_stop=lambda: state["stop"], on_turn=on_turn)
    assert outcome.interrupted and [o.end_reason for o in outcome.trials] == ["passed"]  # trial 1 finished normally
    assert outcome.summary["run"]["complete"] is False and not (outcome.run_dir / "trial_2").exists()


def test_interrupt_while_creating_an_adapter_stops_the_trial(tmp_path):
    world = World([RIGHT])

    def factory():
        if len(world.games) == 1:
            raise KeyboardInterrupt
        return world.factory()

    outcome = run_scenario(make_config(tmp_path), factory, world)
    assert outcome.interrupted and [o.end_reason for o in outcome.trials] == ["passed", "stopped"]
    assert read_trial(outcome.run_dir / "trial_2").trial["end_reason"] == "stopped"


# --------------------------------------------------------------------------
# Summary
# --------------------------------------------------------------------------


def test_summary_of_a_crashed_trial_with_no_trial_json(tmp_path):
    outcome, _, _ = go(tmp_path, [RIGHT])
    (outcome.run_dir / "trial_2" / "trial.json").unlink()
    with open(outcome.run_dir / "trial_2" / "turns.jsonl", "ab") as fh:
        fh.write(b'{"v": 1, "turn": 6, "ti')  # a write cut short by the crash
    summary = write_summary(outcome.run_dir)
    row = summary["trials"][1]
    assert row["outcome"] == "unfinished" and row["end_reason"] == "unfinished" and row["counted"] is False
    assert row["excluded_because"] == ["unfinished"] and row["turns_logged"] == 5 and row["seed"] == 102
    assert row["log_problems"]["torn_tail"] is True
    assert summary["run"]["complete"] is False
    assert "trial 2 did not finish (no trial.json)" in summary["run"]["incomplete_reasons"]
    assert any("trial 2" in w and "damaged" in w for w in summary["run"]["warnings"])
    agg = summary["aggregate"]
    assert agg["passes"]["counted"] == 2 and agg["trials"]["excluded"]["unfinished"] == 1 and agg["trials"]["finished"] == 2
    assert "INCOMPLETE" in format_report(summary)


def test_summary_needs_a_config_and_is_byte_for_byte_reproducible(tmp_path):
    with pytest.raises(SummaryError):
        summarise(tmp_path)
    outcome, _, _ = go(tmp_path, [RIGHT, STAY])
    first = (outcome.run_dir / "summary.json").read_bytes()
    write_summary(outcome.run_dir)
    assert (outcome.run_dir / "summary.json").read_bytes() == first
    assert not list(outcome.run_dir.glob(".*.tmp"))
    assert list(json.loads(first)) == ["schema_version", "run", "identity", "aggregate", "trials"]


def test_summary_without_run_json_still_works(tmp_path):
    outcome, _, _ = go(tmp_path, [RIGHT], run={"trials": 1})
    (outcome.run_dir / "run.json").unlink()
    summary = summarise(outcome.run_dir)
    assert summary["identity"]["scenario"]["name"] == "c1_walk" and summary["identity"]["scenario"]["budget_turns"] is None
    assert summary["identity"]["provenance"] == {} and summary["aggregate"]["passes"]["passed"] == 1


def _record(turn, time, *, latency=1.0, prompt=None, completion=None, events=(), stop=None, attempts=(),
            invalid=None, truncated=False, skipped=False, calls=1, new=(), extra=None, intervention=None):
    r = TurnRecord(
        turn=turn, time=time, frame=turn * 24, mode="overworld", prompt="p", reply_raw="{}",
        facts={"mode_detail": "free"}, truncated=truncated, invalid_reason=invalid, attempts=list(attempts),
        stop_event=stop, latency_s=latency, prompt_tokens=prompt, completion_tokens=completion,
        milestones_new=list(new), skipped=skipped, intervention=intervention,
    )
    r.extra = {"stuck": {"events": list(events)}, "model_calls": [{"finish_reason": "stop"}] * calls, **(extra or {})}
    return r


def stamp(seconds):
    return f"2026-01-01T00:00:{seconds:02d}.000+00:00"


@pytest.fixture
def hand_built(tmp_path):
    """Three trials with every number known in advance."""
    config = make_config(tmp_path, base_seed=10, scenario="hand")
    run = RunLog(config, {"rom_sha1": "cd" * 20})
    (run.path / "run.json").write_text(json.dumps({
        "v": 1,
        "scenario": {"name": "hand", "description": "d", "pass_milestone": "goal", "budget_turns": 20,
                     "budget_overridden": False, "start_state": "hand.state"},
        "provenance": {"rom_sha1": "cd" * 20, "core_version": "mgba 0.10.5", "harness_git_commit": "f" * 40},
    }))
    bad = Attempt(raw="x", invalid_reason="not_json")
    cut = Attempt(raw="{", invalid_reason="truncated", truncated=True)

    t1 = run.trial(1, 11, idle_frames_for(11, 600))
    t1.log_turn(_record(1, stamp(0), latency=1.0, prompt=100, completion=10, stop="blocked"))
    t1.log_turn(_record(2, stamp(3), latency=3.0, prompt=200, completion=30, stop="mode_changed", events=["nudge", "area", "escalation"],
                        attempts=[bad], calls=2))
    t1.log_turn(_record(3, stamp(7), latency=2.0, prompt=150, completion=40, attempts=[cut], calls=2, skipped=True,
                        invalid="truncated", truncated=True))
    t1.log_turn(_record(4, stamp(8), latency=1.0, events=["rethink"], new=["goal"]))
    t1.finalize("passed")

    t2 = run.trial(2, 12, idle_frames_for(12, 600))
    t2.log_turn(_record(1, stamp(10), latency=2.0, prompt=300, completion=50))
    t2.log_turn(_record(2, stamp(12), latency=4.0, prompt=500, completion=70, events=["help"],
                        extra={"settle_capped": True}))
    t2.finalize("budget")

    t3 = run.trial(3, 13, idle_frames_for(13, 600))  # passes, but a human helped: excluded
    t3.log_turn(_record(1, stamp(20), latency=9.0, prompt=999, completion=99, intervention=Intervention("hint", "go")))
    t3.log_turn(_record(2, stamp(21), latency=9.0, new=["goal"]))
    t3.finalize("passed")
    return run.path


def test_metrics_on_a_hand_built_run(hand_built):
    s = summarise(hand_built)
    assert s["run"]["warnings"] == []
    agg = s["aggregate"]
    assert agg["metrics_scope"] == "counted trials only"
    assert agg["trials"] == {"planned": 3, "extra_planned": 2, "started": 3, "finished": 3, "counted": 2,
                             "excluded": {"assisted": 1, "error": 0, "stopped": 0, "unfinished": 0, "total": 1}, "split": True}
    assert agg["passes"] == {"applicable": True, "passed": 1, "counted": 2, "rate": 0.5}
    assert agg["turns_to_pass"] == {"n": 1, "median": 4, "min": 4, "max": 4}
    assert agg["milestones"] == [{"name": "goal", "trials_reached": 1, "of_counted": 2, "median_turn": 4,
                                  "min_turn": 4, "max_turn": 4}]
    assert agg["excluded_turns"] == 2 and agg["turns"] == 6
    # replies received: trial 1 has 1+2+2+1, trial 2 has 1+1. Invalid: not_json; truncated twice (attempt and final)
    assert agg["replies"] == {"received": 8, "invalid": 3, "invalid_rate": 0.375,
                              "invalid_by_reason": {"not_json": 1, "truncated": 2}, "truncated": 2, "model_errors": 0}
    assert agg["skipped"] == {"turns": 1, "rate": 0.1667, "model_error_turns": 0}
    # a nudge and an area notice on the same turn count as two events; the escalation on it is counted apart
    assert agg["stuck"] == {"events": 4, "per_100_turns": 66.667, "nudges": 1, "area_notices": 1, "escalations": 1,
                            "rethinks": 1, "help_requests": 1, "walk_reminders": 0}
    assert agg["latency_s"] == {"turns_measured": 6, "mean": 2.167, "median": 2.0}  # 1 3 2 1 2 4
    assert agg["wall_clock_s"] == {"intervals": 4, "mean": 2.5, "median": 2.5}  # gaps 3 4 1 and 2
    assert agg["tokens_per_turn"] == {"server_reported": True, "prompt_mean": 250.0, "prompt_turns_reporting": 5,
                                      "completion_mean": 40.0, "completion_turns_reporting": 5}
    assert agg["stop_events"] == {"blocked": 1, "mode_changed": 1}
    assert agg["indicators"] == {"settle_cap_turns": 1, "unknown_screen_turns": 0}

    one, two, three = s["trials"]
    assert (one["outcome"], one["counted"], one["turns_to_pass"], one["milestones"]) == ("passed", True, 4, {"goal": 4})
    assert one["metrics"]["replies"]["invalid_rate"] == 0.5 and one["metrics"]["wall_clock_s"]["mean"] == 2.667
    assert one["metrics"]["tokens_per_turn"]["prompt_mean"] == 150.0 and one["metrics"]["tokens_per_turn"]["prompt_turns_reporting"] == 3
    assert (two["outcome"], two["turns_to_pass"], two["passed"]) == ("failed", None, False)
    assert (three["outcome"], three["counted"], three["passed"], three["excluded_because"]) == ("passed", False, True, ["assisted"])
    assert s["identity"]["provenance"]["core_version"] == "mgba 0.10.5"
    assert s["identity"]["scenario"]["pass_milestone"] == "goal" and s["identity"]["trials"]["seeds"] == [11, 12, 13]
    assert s["identity"]["help"]["preset"] == "baseline" and s["identity"]["help"]["switches"]["screenshot"] is True
    # the split result (1 of 2 counted) asks for two more trials that are not in the folder
    assert s["run"]["complete"] is False
    assert s["run"]["incomplete_reasons"] == ["trials 4, 5 not run (extra trials after the split result)"]


def test_tokens_the_server_did_not_report_are_not_invented(hand_built):
    for path in hand_built.glob("trial_*/turns.jsonl"):
        lines = [json.loads(line) for line in path.read_text().splitlines()]
        for line in lines:
            line["prompt_tokens"] = line["completion_tokens"] = None
        path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    s = summarise(hand_built)
    assert s["trials"][1]["metrics"]["tokens_per_turn"] == {
        "server_reported": False, "prompt_mean": None, "prompt_turns_reporting": 0,
        "completion_mean": None, "completion_turns_reporting": 0}
    assert s["aggregate"]["tokens_per_turn"]["server_reported"] is False
    assert "Tokens     the server reported none" in format_report(s)


def test_report_and_compare_text(hand_built, tmp_path):
    s = summarise(hand_built)
    report = format_report(s)
    assert "INCOMPLETE: trials 4, 5 not run" in report and "Passed     1 / 2 (50.0%)" in report
    assert "invalid 3 / 8 received (37.5%)" in report and "66.67 events / 100 turns" in report and "area notices 1" in report
    assert "assisted 1" in report and "goal 1/2" in report and "ROM cdcdcdcd" in report
    assert len(report.splitlines()) <= 30
    table = format_compare([s, s])
    header, rule, row1, row2, note = table.splitlines()
    assert header.split()[:3] == ["model", "preset", "scenario"] and set(rule.replace(" ", "")) == {"-"}
    assert "1/2* (+1 excl.)" in row1 and "37.5%" in row1 and "66.67" in row1 and row1 == row2
    assert "incomplete" in note


# --------------------------------------------------------------------------
# Replay
# --------------------------------------------------------------------------


def _recorded_trial(tmp_path, game_class=Game, **run):
    script = [UP, RIGHT, reply([{"button": "RIGHT", "count": 2}], note="two at once"), RIGHT, RIGHT, RIGHT]
    outcome, world, _ = go(tmp_path, [script], game_class=game_class, run={"trials": 1, **run})
    trial_dir = outcome.run_dir / "trial_1"
    config, name, idle = replay_inputs(trial_dir)
    scenario = resolve_scenario(Game(), name)
    return trial_dir, scenario, idle, outcome


def _edit_turn(trial_dir, turn, change):
    path = trial_dir / "turns.jsonl"
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    change(lines[turn - 1])
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))


def test_replay_reproduces_a_recorded_trial(tmp_path):
    trial_dir, scenario, idle, outcome = _recorded_trial(tmp_path)
    assert outcome.trials[0].end_reason == "passed" and idle == idle_frames_for(101, 600)
    result = replay_trial(trial_dir, Game(), scenario, idle_frames=idle)
    assert result.reproduced and result.divergence is None
    assert result.turns_replayed == result.turns_logged == 5 and result.frames_checked == 5
    assert "Trial reproduces" in result.describe()


def test_replay_uses_the_recorded_idle_offset_even_without_trial_json(tmp_path):
    trial_dir, scenario, idle, _ = _recorded_trial(tmp_path)
    (trial_dir / "trial.json").unlink()
    config, name, idle_again = replay_inputs(trial_dir)
    assert idle_again == idle  # derived from base seed and trial number
    game = Game()
    result = replay_trial(trial_dir, game, scenario, idle_frames=idle_again)
    assert result.reproduced and game.started_with == ("c1_walk", idle)
    assert any("trial.json is missing" in n for n in result.notes)


@pytest.mark.parametrize("turn, change, field", [
    (3, lambda r: r.update(feedback="Now at x=9."), "feedback"),
    (2, lambda r: r.update(stop_event="blocked"), "stop_event"),
    (2, lambda r: r.update(executed=["RIGHT", "RIGHT"], presses_requested=2), "executed"),
    (4, lambda r: r["facts"].update(x=99), "facts"),
    (4, lambda r: r.update(mode="battle"), "mode"),
    (2, lambda r: r.update(frame=1), "frame_count"),
    (3, lambda r: r.update(actions=[{"button": "RIGHT", "count": 3}]), "executed"),
    (5, lambda r: r.update(milestones_new=[]), "milestones_new"),
])
def test_replay_reports_the_first_divergence_precisely(tmp_path, turn, change, field):
    trial_dir, scenario, idle, _ = _recorded_trial(tmp_path)
    _edit_turn(trial_dir, turn, change)
    result = replay_trial(trial_dir, Game(), scenario, idle_frames=idle)
    assert not result.reproduced
    assert result.divergence.turn == turn and result.divergence.field == field, result.describe()
    assert f"turn {turn}: {field}" in result.describe() and "DIVERGES" in result.describe()
    assert result.turns_replayed == turn


def test_replay_reports_a_changed_frame_and_a_gap_in_the_log(tmp_path):
    trial_dir, scenario, idle, _ = _recorded_trial(tmp_path)
    Image.new("RGB", (240, 160), (1, 2, 3)).save(trial_dir / "frames" / "000002.png")
    result = replay_trial(trial_dir, Game(), scenario, idle_frames=idle)
    assert result.divergence.turn == 2 and result.divergence.field == "frame"
    trial_dir, scenario, idle, _ = _recorded_trial(tmp_path)
    path = trial_dir / "turns.jsonl"
    lines = path.read_text().splitlines()
    path.write_text("\n".join(lines[:2] + lines[3:]) + "\n")
    result = replay_trial(trial_dir, Game(), scenario, idle_frames=idle)
    assert result.divergence.field == "log" and result.divergence.turn == 4


def test_replay_notices_when_the_game_behaves_differently(tmp_path):
    trial_dir, scenario, idle, _ = _recorded_trial(tmp_path)
    shorter = Game(length=4)  # a "later code change" that moves the goal
    result = replay_trial(trial_dir, shorter, scenario, idle_frames=idle)
    assert not result.reproduced and result.divergence.turn == 4 and result.divergence.field == "milestones_new"


def test_replay_of_a_trial_with_a_checkpoint_load_and_skipped_turns(tmp_path):
    def on_turn(trial, record):
        if trial.n == 1 and record.turn == 3:
            (trial.path / "operator" / "load_checkpoint.txt").write_text("turn_000002.state")

    script = [UP, RIGHT, "garbage", "garbage", RIGHT]
    outcome, _, _ = go(tmp_path, [script], game_class=FileGame, length=50,
                       run={"trials": 1, "checkpoint_interval": 2}, on_turn=on_turn, budget_turns=7)
    trial_dir = outcome.run_dir / "trial_1"
    data = read_trial(trial_dir)
    assert any(r.skipped for r in data.records) and any(r.intervention and r.intervention.kind == "checkpoint_load" for r in data.records)
    config, name, idle = replay_inputs(trial_dir)
    game = FileGame(50)
    result = replay_trial(trial_dir, game, resolve_scenario(game, name), idle_frames=idle)
    assert result.reproduced, result.describe()
    assert game.loaded == ["turn_000002.state"]


# ---- auto_advance_text in replay (WP7.3) -------------------------------------------


@pytest.mark.parametrize("flag", [True, False])
def test_a_run_and_its_replay_call_act_with_the_same_auto_advance_flag(tmp_path, flag):
    outcome, world, _ = go(tmp_path, [RIGHT], run={"trials": 1}, help={"auto_advance_text": flag})
    trial_dir = outcome.run_dir / "trial_1"
    assert world.games[0].act_flags and set(world.games[0].act_flags) == {flag}
    config, name, idle = replay_inputs(trial_dir)
    assert config.help.auto_advance_text is flag
    game = Game()
    result = replay_trial(trial_dir, game, resolve_scenario(game, name), idle_frames=idle)
    assert result.reproduced, result.describe()
    assert game.act_flags and set(game.act_flags) == {flag}


def test_replay_flag_can_be_given_explicitly(tmp_path):
    trial_dir, scenario, idle, _ = _recorded_trial(tmp_path)
    game = Game()
    assert replay_trial(trial_dir, game, scenario, idle_frames=idle, auto_advance_text=False).reproduced
    assert set(game.act_flags) == {False}


def test_a_config_saved_before_the_switch_existed_replays_with_it_off(tmp_path):
    trial_dir, scenario, idle, _ = _recorded_trial(tmp_path)
    path = trial_dir.parent / "config.toml"
    text = path.read_text()
    assert "auto_advance_text = true" in text
    path.write_text("".join(line + "\n" for line in text.splitlines() if not line.startswith("auto_advance_text")))
    config, _, _ = replay_inputs(trial_dir)
    assert config.help.auto_advance_text is False and "auto_advance_text" in config.help.overridden
    game = Game()
    assert replay_trial(trial_dir, game, scenario, idle_frames=idle).reproduced
    assert set(game.act_flags) == {False}
