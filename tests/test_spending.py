"""The spending limit (WP8.63, ``harness.core.spending``) on the fake game: it stops and saves like the operator's
quit, can never be passed by more than one call, counts every kind of call and earlier runs, and leaves a run
without a limit byte-identical. No ROM, no server, no money."""
from __future__ import annotations

import json
import random

import pytest

from harness.core.config import ConfigError, parse_config, to_toml
from harness.core.loop import run_trial
from harness.core.model_client import ModelError
from harness.core.runlog import RunLog, read_trial
from harness.core.runner import resume_run, run_scenario
from harness.core.saves import closing_lines, newest_checkpoint
from harness.core.spending import SPENDING_FILE, MeteredModel, SpendLimitReached, SpendMeter, dollars, metered
from harness.live.state import LiveState
from tests.test_loop import RIGHT, ScriptedModel
from tests.test_resume import FIRST, STAY, SaveGame, config_for


class Priced(ScriptedModel):
    """Each call costs the next amount of ``costs`` (then the last one again; None: the server says nothing)."""

    def __init__(self, script, costs):
        super().__init__(script)
        self.costs = list(costs)
        self.paid = 0.0

    def complete(self, messages, **kw):
        n = len(self.calls)
        response = super().complete(messages, **{k: v for k, v in kw.items() if k != "thinking"})
        cost = self.costs[min(n, len(self.costs) - 1)]
        self.paid += cost or 0.0
        object.__setattr__(response, "cost_usd", cost)
        return response


def play(tmp_path, model, *, budget=20, events=None, length=60, **run):
    say: list[str] = []
    outcome = run_scenario(config_for(tmp_path, checkpoint_interval=50, **run), lambda: SaveGame(length), model,
                           budget_turns=budget, check_model=False, report=say.append,
                           observer=None if events is None else (lambda name, data: events.append((name, data))))
    return outcome, say


def test_the_trial_saves_and_stops_before_the_limit_and_says_why_everywhere(tmp_path):
    model, events = Priced([RIGHT], [0.02]), []
    outcome, say = play(tmp_path, model, events=events, spend_limit_usd=0.1)
    assert len(model.calls) == 5 and model.paid == pytest.approx(0.1)
    trial = outcome.run_dir / "trial_1"
    data = read_trial(trial)
    why = data.trial["stopped_because"]
    assert data.trial["end_reason"] == "stopped" and "spending limit of $0.10" in why
    assert data.trial["assisted"] is False
    assert [r.turn for r in data.records] == [1, 2, 3, 4, 5]
    assert newest_checkpoint(trial).turn == 5 and (trial / "checkpoints" / "manual_000005.state").exists()
    assert outcome.interrupted and any("spending limit" in line for line in say)
    assert closing_lines(trial, None)[0] == f"Stopped: {why}"
    end = next(d for n, d in events if n == "trial_end")
    assert end["stopped_because"] == why and end["saved_turn"] == 5
    head, text, ok = LiveState._end_banner(end)
    assert head == "STOPPED: SPENDING LIMIT" and why in text and "Saved." in text and ok
    ledger = json.loads((outcome.run_dir / SPENDING_FILE).read_text())
    assert ledger["spent_usd"] == pytest.approx(0.1) and ledger["calls"] == 5 and ledger["stopped_because"] == why


def test_the_limit_is_never_passed_by_more_than_one_call():
    rng = random.Random(7)
    for _ in range(300):
        limit = rng.uniform(0.01, 1.0)
        costs = [rng.choice([0.0, rng.uniform(0, 0.05), rng.uniform(0, 0.4)]) for _ in range(400)]
        model = Priced(["x"], costs)
        meter = SpendMeter(limit)
        wrapped = MeteredModel(model, meter)
        with pytest.raises(SpendLimitReached):
            for _ in range(10_000):
                wrapped.complete([], seed=1)
        before_last = model.paid - costs[min(len(model.calls), len(costs)) - 1]
        assert before_last <= limit + 1e-9
        assert meter.total == pytest.approx(model.paid)
        made = len(model.calls)
        with pytest.raises(SpendLimitReached):  # and it stays so
            wrapped.complete([], seed=1)
        assert len(model.calls) == made


def test_a_limit_met_in_the_middle_of_a_turn_keeps_what_was_paid_in_the_log(tmp_path):
    model = Priced([RIGHT, "nonsense", RIGHT], [0.04])  # turn 2's reply is invalid and its retry is not affordable
    outcome, _ = play(tmp_path, model, spend_limit_usd=0.1)
    data = read_trial(outcome.run_dir / "trial_1")
    assert len(model.calls) == 2 and [r.skipped for r in data.records] == [False, True]
    assert data.records[1].extra["model_calls"][0]["cost_usd"] == 0.04
    assert data.trial["end_reason"] == "stopped" and "spending limit" in data.trial["stopped_because"]


def test_reflections_count_and_one_that_is_not_affordable_is_not_made(tmp_path):
    config = parse_config({"run": {"runs_dir": str(tmp_path / "runs"), "scenario": "c1_walk", "trials": 1,
                                   "spend_limit_usd": 0.07, "checkpoint_interval": 50},
                           "help": {"notes": False, "knowledge_base": True, "reflection": True},
                           "prompt": {"reflection_interval": 2}}, base_dir=tmp_path)
    look_back = json.dumps({"reasoning": "ok", "goals": ["go right"], "remember": []})
    model = Priced([RIGHT, RIGHT, look_back, RIGHT, RIGHT, look_back], [0.01])
    outcome = run_scenario(config, lambda: SaveGame(60), model, budget_turns=20, check_model=False)
    ledger = json.loads((outcome.run_dir / SPENDING_FILE).read_text())
    assert len(model.calls) == 7 and ledger["calls"] == 7 and ledger["spent_usd"] == pytest.approx(0.07)
    assert sum(1 for c in model.calls if c["max_tokens"]) >= 2  # reflections were among them


def test_a_provider_that_reports_no_cost_stops_at_once_unless_prices_are_given(tmp_path):
    model = Priced([RIGHT], [None])
    outcome, _ = play(tmp_path, model, spend_limit_usd=1.0)
    trial = read_trial(outcome.run_dir / "trial_1").trial
    assert len(model.calls) == 1 and "does not report what a call costs" in trial["stopped_because"]
    told: list[str] = []
    model = Priced([RIGHT], [None])  # 100 tokens in and 20 out: 0.0002 + 0.0001
    wrapped = metered(model, config_for(tmp_path, spend_limit_usd=0.001, price_in_per_m=2.0, price_out_per_m=5.0), say=told.append)
    with pytest.raises(SpendLimitReached):
        for _ in range(100):
            wrapped.complete([{"role": "user", "content": "hi"}], seed=1)
    assert len(model.calls) == 3 and wrapped.spending.total == pytest.approx(0.0009)
    assert len(told) == 1 and "does not report" in told[0]  # said once


def test_cut_and_broken_calls_are_charged_by_the_largest_cost_seen():
    cut = {"text": "", "thinking": "hm", "thinking_cut": True}
    model = Priced([cut, "a", cut, ModelError("timeout", "silent"), ModelError("connection", "refused"), "a"],
                   [None, 0.05, None, None, None, 0.01])
    wrapped = MeteredModel(model, SpendMeter(10.0))
    for _ in range(6):
        try:
            wrapped.complete([], seed=1)
        except ModelError as exc:
            assert not isinstance(exc, SpendLimitReached)
    # the first cut call is charged once a cost is known; a refused connection costs nothing
    assert wrapped.spending.total == pytest.approx(0.05 + 0.05 + 0.05 + 0.05 + 0.01)


def test_free_calls_never_stop_a_run(tmp_path):
    model = Priced([RIGHT], [0.0])
    outcome, _ = play(tmp_path, model, budget=6, spend_limit_usd=0.01)
    assert len(model.calls) == 6 and read_trial(outcome.run_dir / "trial_1").trial["end_reason"] == "budget"


def test_what_earlier_runs_spent_counts_when_asked(tmp_path):
    first = Priced([FIRST, STAY], [0.03])
    outcome, _ = play(tmp_path, first, budget=2)  # no limit: no spending.json, the log is read
    assert not (outcome.run_dir / SPENDING_FILE).exists()

    def go_on(run_dir, limit, earlier, budget=20):
        model = Priced([STAY], [0.03])
        config = config_for(tmp_path, spend_limit_usd=limit, spend_limit_includes_earlier=earlier)
        out = resume_run(config, lambda: SaveGame(60), model, newest_checkpoint(run_dir / "trial_1"),
                         budget_turns=budget, check_model=False)
        return out.run_dir, model

    _, model = go_on(outcome.run_dir, 0.12, False)
    assert len(model.calls) == 4
    second, model = go_on(outcome.run_dir, 0.12, True)
    assert len(model.calls) == 2
    ledger = json.loads((second / SPENDING_FILE).read_text())
    assert ledger["earlier_usd"] == pytest.approx(0.06) and ledger["spent_usd"] == pytest.approx(0.06)
    with pytest.raises(ConfigError, match="already spent \\$0.12"):  # through the second run to the first
        go_on(second, 0.12, True)
    third, model = go_on(second, 0.2, True)
    assert len(model.calls) == 2


def test_a_run_without_a_limit_is_unchanged(tmp_path):
    plain = config_for(tmp_path)
    text = to_toml(plain)
    assert "spend" not in text and "price_" not in text
    model = ScriptedModel([RIGHT])
    assert metered(model, plain) is model
    assert "spend_limit_usd = 0.5" in to_toml(config_for(tmp_path, spend_limit_usd=0.5))
    # the same trial with a limit far away: the same prompts and the same records
    logs = []
    for name, extra in (("a", {}), ("b", {"spend_limit_usd": 100.0})):
        config = config_for(tmp_path / name, **extra)
        model = Priced([RIGHT], [0.001])
        trial = RunLog(config).trial(1, seed=11, idle_frames=0)
        from tests.test_quit import SCENARIO
        run_trial(config, SaveGame(60), metered(model, config), trial, SCENARIO, seed=11, idle_frames=0)
        records = [r.to_json() if hasattr(r, "to_json") else vars(r) for r in read_trial(trial.path).records]
        for r in records:
            r.pop("time", None), r.pop("timestamp", None)
        logs.append((json.dumps([c["messages"] for c in model.calls]), [(r["turn"], r["prompt"], r["feedback"]) for r in records],
                     sorted(k for k in json.loads((trial.path / "trial.json").read_text()))))
    assert logs[0] == logs[1]


def test_on_delta_reaches_the_client_and_the_meter_is_seen():
    class Client:
        on_delta = None

    client = Client()
    wrapped = MeteredModel(client, SpendMeter(1.0))
    wrapped.on_delta = print
    assert client.on_delta is print and wrapped.on_delta is print and wrapped.spending.limit == 1.0


def test_bad_values_are_refused(tmp_path):
    with pytest.raises(ConfigError, match="spend_limit_usd"):
        config_for(tmp_path, spend_limit_usd=-1)
    assert dollars(1.0) == "$1" and dollars(0.13) == "$0.13" and dollars(0.004) == "$0.004" and dollars(0.00003) == "$0.000030"


def test_the_watch_page_shows_the_meter_against_the_limit(tmp_path):
    """The page's count is the meter's (every call, earlier runs too), not the sum of the replies it saw."""
    from harness.web.view import ViewState

    view = ViewState()
    view.attached(tmp_path)
    assert view.view()["top"]["spend"] is None  # no limit, no meter
    (tmp_path / "spending.json").write_text(json.dumps({"limit_usd": 1.0, "spent_usd": 0.25, "earlier_usd": 0.5}))
    assert view.view()["top"]["spend"] == {"spent": 0.75, "limit": 1.0}
    (tmp_path / "spending.json").write_text("{broken")
    import os
    os.utime(tmp_path / "spending.json", ns=(1, 1))  # a new stamp, however fast the two writes came
    assert view.view()["top"]["spend"] is None
