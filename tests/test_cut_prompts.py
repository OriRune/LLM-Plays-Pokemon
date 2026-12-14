"""WP8.64: ``run.stop_on_cut_prompts`` on the fake game: a server that reads only part of every prompt ends the run,
saved and with the reason; one that reads all of it never does."""
from __future__ import annotations

import json

import pytest

from harness.core.config import ConfigError, parse_config, to_toml
from harness.core.cut_prompts import MOST_CHARS, TURNS, PromptWatch, _chars
from harness.core.loop import run_trial
from harness.core.runlog import RunLog, read_trial
from harness.core.runner import run_scenario
from harness.live.state import LiveState
from tests.test_loop import RIGHT, ScriptedModel
from tests.test_quit import SCENARIO
from tests.test_resume import SaveGame, config_for


class Counting(ScriptedModel):
    """A server that holds ``room(n)`` tokens at call ``n`` (None: it counts nothing), at 3.75 characters a token, the
    most any prompt of ours was counted at."""

    def __init__(self, room, cached=None):
        super().__init__([RIGHT])
        self.room, self.cached = room, cached

    def complete(self, messages, **kw):
        n = len(self.calls)
        response = super().complete(messages, **{k: v for k, v in kw.items() if k != "thinking"})
        room = self.room(n)
        counted = None if room is None else min(room, int(_chars(messages) / 3.75) + 1)
        if self.cached:
            counted -= self.cached
        object.__setattr__(response, "prompt_tokens", counted)
        object.__setattr__(response, "cached_tokens", self.cached)
        return response


def play(tmp_path, model, *, events=None, on=True, budget=12):
    outcome = run_scenario(config_for(tmp_path, checkpoint_interval=50, stop_on_cut_prompts=on), lambda: SaveGame(60), model,
                           budget_turns=budget, check_model=False, report=lambda line: None,
                           observer=None if events is None else (lambda name, data: events.append((name, data))))
    return read_trial(outcome.run_dir / "trial_1")


def test_a_cut_prompt_stops_the_game_saved_and_says_why(tmp_path):
    events = []
    data = play(tmp_path, Counting(lambda n: 10_000 if n < 4 else 150), events=events)
    assert len(data.records) == 4 + TURNS and data.trial["end_reason"] == "stopped"
    why = data.trial["stopped_because"]
    assert "only got part of what we sent it" in why and "3 turns in a row" in why and "more room" in why
    end = next(d for name, d in events if name == "trial_end")
    assert end["saved_turn"] == 4 + TURNS and end["stopped_by"] == "room" and end["stopped_because"] == why
    live = LiveState()
    for name, d in events:
        live.apply(name, d)
    assert live.end_banner[0] == "STOPPED: TOO LITTLE ROOM" and live.end_banner[2]


@pytest.mark.parametrize("room, cached", [
    (lambda n: 10**6, None),                             # it reads everything
    (lambda n: None, None),                              # it counts nothing
    (lambda n: 150 if n % 3 else 10**6, None),           # short now and then, never three in a row
    (lambda n: 10**6, 200),                              # it leaves out what it had kept, and says how much that was
])
def test_it_never_stops_the_others(tmp_path, room, cached):
    data = play(tmp_path, Counting(room, cached))
    assert len(data.records) == 12 and "stopped_because" not in data.trial


def test_off_by_default_and_nothing_else_changes(tmp_path):
    assert "stop_on_cut_prompts" not in to_toml(config_for(tmp_path))
    assert "stop_on_cut_prompts = true" in to_toml(config_for(tmp_path, stop_on_cut_prompts=True))
    with pytest.raises(ConfigError, match="stop_on_cut_prompts"):
        parse_config({"model": {"base_url": "http://127.0.0.1:1/v1", "name": "m"}, "run": {"stop_on_cut_prompts": "yes"}})
    assert len(play(tmp_path / "off", Counting(lambda n: 150), on=False).records) == 12
    logs = []
    for on in (False, True):
        config = config_for(tmp_path / str(on), stop_on_cut_prompts=on)
        model = Counting(lambda n: 10**6)
        trial = RunLog(config).trial(1, seed=11, idle_frames=0)
        run_trial(config, SaveGame(60), model, trial, SCENARIO, seed=11, idle_frames=0)
        logs.append((json.dumps([c["messages"] for c in model.calls]),
                     [(r["turn"], r["prompt"], r["feedback"], sorted(r["extra"])) for r in map(vars_of, read_trial(trial.path).records)]))
    assert logs[0] == logs[1]


def vars_of(record):
    return record if isinstance(record, dict) else record.to_json() if hasattr(record, "to_json") else vars(record)


def test_the_rule_at_its_edges():
    """Every one of the 186,845 counted turns of our logs had at most 3.75 characters a token."""
    def after(chars, tokens, cached=None):
        watch = PromptWatch()
        for _ in range(TURNS):
            watch.answered([{"role": "system", "content": "a" * (chars // 2)},
                            {"role": "user", "content": [{"type": "text", "text": "b" * (chars - chars // 2)}, {"type": "image_url"}]}],
                           tokens, cached)
        return watch.blocked()

    assert after(9075, 2421) is None and after(38_024, 11_500) is None
    assert after(int(8192 * MOST_CHARS), 8192) is None and after(int(8192 * MOST_CHARS) + 10, 8192)
    assert after(30_000, 4000) and after(30_000, 4000, 5000) is None
    assert after(30_000, 0) is None and after(30_000, None) is None
    assert "about 3,000 of 6,800 words" in after(30_000, 4000)
