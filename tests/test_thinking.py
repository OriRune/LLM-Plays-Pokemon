"""Thinking per call, the thinking cap's retry and thinking on demand in the loop (WP3.9).

The fake game and a scripted model that records the thinking level of each call; the client's side
(the cap, the counting, the request) is tested against the fake HTTP server in test_model_client.py.
"""
from __future__ import annotations

import json
from typing import Any

import pytest

from harness.core.config import ConfigError, apply_overrides, parse_config
from harness.core.interfaces import Scenario
from harness.core.loop import REFLECTION_SEED_OFFSET, THINKING_CUT_RETRY, call_seed, run_trial
from harness.core.model_client import ModelResponse
from harness.core.reply import skipped_turn_text
from harness.core.runlog import RunLog, read_trial
from harness.core.runner import replay_trial, summarise
from tests.test_loop import RIGHT, CorridorGame, reply

UP = reply([{"button": "UP"}])
REFLECT = json.dumps({"reasoning": "Nothing new."})
THOUGHT = "Wait, the map says the door is north. Let me re-read the map again. " * 6
CUT = {"text": "", "thinking": THOUGHT, "thinking_cut": True, "thinking_tokens": 101, "thinking_tokens_estimated": True,
       "finish_reason": None}
RAN_INTO_MAX = {"text": "", "thinking": THOUGHT, "truncated": True, "finish_reason": "length"}
NOT_PASSED = "(not passed)"


class ThinkingModel:
    """Answers play, reflection and story prompts from their own scripts (the last item repeats)
    and records each call's kind and the ``thinking`` it was given (``NOT_PASSED`` when none)."""

    def __init__(self, play, reflection=(REFLECT,), story=("The player walked along the corridor.",)):
        self.scripts = {"play": list(play), "reflection": list(reflection), "story": list(story)}
        self.used = {"play": 0, "reflection": 0, "story": 0}
        self.calls: list[dict[str, Any]] = []

    def complete(self, messages, *, seed, schema=None, max_tokens=None, **kwargs):
        text = json.dumps(messages)
        kind = "reflection" if "moment to look back" in text else ("story" if "running story" in text else "play")
        script = self.scripts[kind]
        item = script[min(self.used[kind], len(script) - 1)]
        self.used[kind] += 1
        self.calls.append({"kind": kind, "thinking": kwargs.get("thinking", NOT_PASSED), "seed": seed,
                           "messages": messages, "max_tokens": max_tokens})
        fields = dict(text="", thinking="", thinking_source="none", truncated=False, finish_reason="stop",
                      prompt_tokens=100, completion_tokens=20, cached_tokens=None, server_timings=None,
                      latency_s=0.5, attempts=1, raw="{}")
        fields.update({"text": item} if isinstance(item, str) else item)
        return ModelResponse(**fields)

    def of(self, kind):
        return [c for c in self.calls if c["kind"] == kind]


def make(tmp_path, play, *, budget=6, pass_milestone=None, length=5, overrides=None, **model_kwargs):
    data: dict[str, Any] = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 50}}
    for section, values in (overrides or {}).items():
        data.setdefault(section, {}).update(values)
    config = parse_config(data, base_dir=tmp_path)
    game = CorridorGame(length)
    model = ThinkingModel(play, **model_kwargs)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", pass_milestone, budget)
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    return result, game, model, trial, scenario


def records_of(trial):
    return read_trial(trial.turns_path.parent).records


THINKING_ON = {"model": {"thinking": "high", "thinking_max_tokens": 100}}


# ------------------------------------------------------------------ the cut and its retry


def test_a_cut_call_is_asked_again_without_thinking_and_the_turn_plays(tmp_path):
    result, game, model, trial, _ = make(tmp_path, [CUT, RIGHT], budget=1, overrides=THINKING_ON)
    first, retry = model.calls
    assert first["thinking"] == NOT_PASSED and retry["thinking"] == "off"  # no on-demand: the level is named only for the retry
    assert [first["seed"], retry["seed"]] == [call_seed(11, 1, 0), call_seed(11, 1, 1)]
    assert retry["messages"][-2:] == [{"role": "assistant", "content": "(empty reply)"},
                                      {"role": "user", "content": THINKING_CUT_RETRY}]
    assert THINKING_CUT_RETRY == "Your thinking ran too long and was stopped before you answered. Answer now with only the JSON object."
    assert game.x == 1 and result.invalid_replies == 1 and result.skipped_turns == 0
    rec = records_of(trial)[0]
    assert rec.invalid_reason is None and not rec.skipped
    assert rec.attempts[0].invalid_reason == "thinking_cut" and rec.attempts[0].thinking == THOUGHT  # the partial thinking is kept
    assert rec.extra["thinking_cut"] == [{"attempt": 0, "by": "cap", "thinking_tokens": 101,
                                          "thinking_tokens_estimated": True, "latency_s": 0.5}]
    calls = rec.extra["model_calls"]
    assert [(c["thinking_level"], c["thinking_reason"], c["thinking_cut"]) for c in calls] == [
        ("high", "config", True), ("off", "retry_after_cut", False)]
    thinking = summarise(trial.path.parent)["aggregate"]["thinking"]
    assert thinking == {"calls_logged": 2, "calls": 1, "by_reason": {"config": 1}, "cut": 1, "tokens": 101,
                        "calls_estimated": 1}
    assert summarise(trial.path.parent)["aggregate"]["replies"]["invalid_by_reason"] == {"thinking_cut": 1}


def test_thinking_that_runs_into_max_tokens_with_no_reply_is_handled_the_same_way(tmp_path):
    _, game, model, trial, _ = make(tmp_path, [RAN_INTO_MAX, RIGHT], budget=1, overrides={"model": {"thinking": "high"}})
    assert model.calls[1]["thinking"] == "off" and model.calls[1]["messages"][-1]["content"] == THINKING_CUT_RETRY
    rec = records_of(trial)[0]
    assert game.x == 1 and rec.extra["thinking_cut"][0]["by"] == "max_tokens"


def test_a_reply_cut_in_its_visible_text_keeps_the_old_wording(tmp_path):
    cut_text = {"text": '{"reasoning": "the door is', "thinking": "short", "truncated": True, "finish_reason": "length"}
    _, game, model, trial, _ = make(tmp_path, [cut_text, RIGHT], budget=1, overrides={"model": {"thinking": "high"}})
    retry = model.calls[1]
    assert retry["thinking"] == NOT_PASSED and "cut off before it finished" in retry["messages"][-1]["content"]
    assert records_of(trial)[0].attempts[0].invalid_reason == "truncated" and "thinking_cut" not in records_of(trial)[0].extra


def test_a_call_that_did_not_ask_for_thinking_keeps_the_old_wording_too(tmp_path):
    _, _, model, trial, _ = make(tmp_path, [RAN_INTO_MAX, RIGHT], budget=1)  # thinking "off"
    assert model.calls[1]["thinking"] == NOT_PASSED and "cut off before it finished" in model.calls[1]["messages"][-1]["content"]


def test_two_cuts_skip_the_turn_and_the_next_prompt_says_what_ran_long(tmp_path):
    result, game, model, trial, _ = make(tmp_path, [CUT, CUT, RIGHT], budget=2, overrides=THINKING_ON)
    recs = records_of(trial)
    assert recs[0].skipped and recs[0].invalid_reason == "thinking_cut" and result.invalid_replies == 2
    text = skipped_turn_text("thinking_cut")
    assert text == "Your thinking ran too long and was stopped before you answered, so nothing was pressed."
    assert text in json.dumps(model.calls[2]["messages"]) and "Keep the reasoning short" not in json.dumps(model.calls[2]["messages"])
    assert [c["by"] for c in recs[0].extra["thinking_cut"]] == ["cap", "cap"] and game.x == 1


def test_a_reflection_cut_is_asked_again_without_thinking(tmp_path):
    overrides = {**THINKING_ON, "help": {"knowledge_base": True, "notes": False, "reflection": True},
                 "prompt": {"reflection_interval": 1}}
    _, _, model, trial, _ = make(tmp_path, [RIGHT], budget=2, overrides=overrides, reflection=[CUT, REFLECT])
    first, retry = model.of("reflection")
    assert first["thinking"] == NOT_PASSED and retry["thinking"] == "off"
    assert retry["seed"] == call_seed(11, 1, REFLECTION_SEED_OFFSET + 1) and retry["messages"][-1]["content"] == THINKING_CUT_RETRY
    info = records_of(trial)[0].extra["reflection"]
    assert info["invalid_reason"] is None and info["attempts"][0]["invalid_reason"] == "thinking_cut"
    assert info["thinking_cut"][0]["by"] == "cap"
    assert [c["thinking_reason"] for c in info["model_calls"]] == ["config", "retry_after_cut"]


# ------------------------------------------------------------------ thinking on demand

DEMAND = {"model": {"thinking": "medium"},
          "help": {"thinking_on_demand": True, "knowledge_base": True, "notes": False, "reflection": True},
          "prompt": {"reflection_interval": 4},
          "story": {"enabled": True, "interval_turns": 3}}


def test_the_switch_is_opt_in_and_needs_a_thinking_level(tmp_path):
    base = parse_config({}, base_dir=tmp_path)
    assert not base.help.thinking_on_demand
    for preset in ("pixels_only", "baseline", "full", "text_only"):
        assert not apply_overrides(base, {"help.preset": preset}).help.thinking_on_demand
    with pytest.raises(ConfigError, match="thinking_on_demand needs model.thinking"):
        parse_config({"help": {"thinking_on_demand": True}}, base_dir=tmp_path)
    with pytest.raises(ConfigError, match="thinking_on_demand"):
        apply_overrides(parse_config({"model": {"thinking": "low"}, "help": {"thinking_on_demand": True}}, base_dir=tmp_path),
                        {"model.thinking": "off"})
    ok = parse_config({"model": {"thinking": "low"}, "help": {"thinking_on_demand": True}}, base_dir=tmp_path)
    assert ok.help.thinking_on_demand and ok.model.thinking == "low"


def test_on_demand_thinks_after_an_invalid_turn_on_a_notice_and_in_reflections_and_never_in_stories(tmp_path):
    play = ["I go up.", "Still going up.", UP, UP, UP, UP, UP, UP, UP, UP]
    _, _, model, trial, scenario = make(tmp_path, play, budget=10, overrides=DEMAND)
    recs = records_of(trial)
    # what each play call should have asked, from what the record says the model was shown
    play_calls = iter(model.of("play"))
    after_invalid = False
    seen_reasons = set()
    for rec in recs:
        triggers = (["notice"] if rec.nudge else []) + (["after_invalid"] if after_invalid else [])
        want = "medium" if triggers else "off"
        for i, logged in enumerate(rec.extra["model_calls"]):
            call = next(play_calls)
            assert call["thinking"] == want, (rec.turn, i)
            assert logged["thinking_level"] == want and logged["thinking_reason"] == ("+".join(triggers) or "not_needed")
            seen_reasons.add(logged["thinking_reason"])
        after_invalid = rec.skipped and not (rec.invalid_reason or "").startswith("model_error")
    assert {"after_invalid", "notice", "not_needed"} <= seen_reasons
    assert recs[0].skipped and recs[1].extra["model_calls"][0]["thinking_reason"] == "after_invalid"
    # every reflection thinks (thinking_reflections = "all"); story calls never do
    reflections = model.of("reflection")
    assert reflections and all(c["thinking"] == "medium" for c in reflections)
    infos = [r.extra["reflection"] for r in recs if "reflection" in r.extra]
    assert all(c["thinking_reason"] == "reflection" for info in infos for c in info["model_calls"])
    stories = model.of("story")
    assert stories and all(c["thinking"] == "off" for c in stories)
    # the summary counts thinking calls by reason
    summary = summarise(trial.path.parent)
    metrics = summary["aggregate"]["thinking"]
    assert summary["trials"][0]["metrics"]["thinking"] == metrics
    play_thinking = sum(1 for r in recs for c in r.extra["model_calls"] if c["thinking_level"] == "medium")
    assert metrics["by_reason"].get("reflection") == len(reflections)
    assert metrics["calls"] == play_thinking + len(reflections)
    assert metrics["by_reason"]["after_invalid"] == 1 and metrics["cut"] == 0
    # nothing in a replay needs the model
    replayed = replay_trial(trial.path, CorridorGame(5), scenario, idle_frames=30)
    assert replayed.reproduced, replayed.describe()


def test_a_notice_hidden_by_loop_detection_off_does_not_make_the_model_think(tmp_path):
    overrides = {**DEMAND, "help": {**DEMAND["help"], "loop_detection": False}, "story": {"enabled": False}}
    _, _, model, trial, _ = make(tmp_path, [UP], budget=6, overrides=overrides)
    recs = records_of(trial)
    assert any(r.nudge for r in recs)  # logged whatever the switch says, but not shown
    assert all(c["thinking"] == "off" for c in model.of("play"))


def test_no_thinking_after_a_turn_the_server_failed_or_thinking_ran_long(tmp_path):
    from harness.core.model_client import ModelError
    overrides = {**DEMAND, "story": {"enabled": False}, "help": {**DEMAND["help"], "reflection": False}}
    model = ThinkingModel([])
    model.scripts["play"] = [ModelError("connection", "down"), RIGHT, RIGHT]

    def complete(messages, **kwargs):
        item = model.scripts["play"][min(model.used["play"], 2)]
        if isinstance(item, ModelError):
            model.used["play"] += 1
            model.calls.append({"kind": "play", "thinking": kwargs.get("thinking", NOT_PASSED)})
            raise item
        return ThinkingModel.complete(model, messages, **kwargs)

    model.complete = complete
    data: dict[str, Any] = {"run": {"runs_dir": str(tmp_path / "runs")}, **overrides}
    config = parse_config(data, base_dir=tmp_path)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, 2)
    run_trial(config, CorridorGame(5), model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    assert [c["thinking"] for c in model.calls] == ["off", "off"]


@pytest.mark.parametrize("which,expect", [("escalation_milestone", ["off", "medium"]), ("none", ["off", "off"]),
                                          ("all", ["medium", "medium"])])
def test_which_reflections_think_is_a_setting(tmp_path, which, expect):
    overrides = {"model": {"thinking": "medium", "thinking_reflections": which},
                 "help": {"thinking_on_demand": True, "knowledge_base": True, "notes": False, "reflection": True},
                 "prompt": {"reflection_interval": 2}}
    # an interval reflection after turn 2, then a milestone one after turn 3 (the end of a corridor of 3)
    _, _, model, trial, _ = make(tmp_path, [RIGHT], budget=4, length=3, overrides=overrides)
    triggers = [r.extra["reflection"]["trigger"] for r in records_of(trial) if "reflection" in r.extra]
    assert triggers[:2] == ["interval", "milestone"]
    assert [c["thinking"] for c in model.of("reflection")][:2] == expect


def test_with_the_switch_off_no_call_is_given_a_level(tmp_path):
    overrides = {"model": {"thinking": "high"},
                 "help": {"knowledge_base": True, "notes": False, "reflection": True},
                 "prompt": {"reflection_interval": 2}, "story": {"enabled": True, "interval_turns": 2}}
    _, _, model, trial, _ = make(tmp_path, ["no json", UP, UP, UP], budget=5, overrides=overrides)
    assert {c["kind"] for c in model.calls} == {"play", "reflection", "story"}
    assert all(c["thinking"] == NOT_PASSED for c in model.calls)
    reasons = {c["thinking_reason"] for r in records_of(trial) for c in r.extra["model_calls"]}
    assert reasons == {"config"}
