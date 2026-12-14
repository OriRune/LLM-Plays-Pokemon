"""The turn loop against a fake game and a scripted model. No ROM, no server."""
import dataclasses
import json
from pathlib import Path

import pytest
from PIL import Image

from harness.core.config import parse_config
from harness.core.interfaces import ActResult, Adapter, Button, Observation, Scenario
from harness.core.loop import MAX_CONSECUTIVE_MODEL_ERRORS, Operator, call_seed, run_trial
from harness.core.model_client import ModelError, ModelResponse
from harness.core.runlog import RunLog, read_trial


class CorridorGame:
    """A corridor of tiles 0..length. RIGHT moves one tile; reaching the end is the
    milestone ``reached_end``. Everything else is blocked or does nothing."""

    def __init__(self, length=5, seen_text=("a sign",)):
        self.length = length
        self.seen_text = tuple(seen_text)  # what every act reports as text that went by
        self.act_flags: list[bool] = []  # the auto_advance_text value of each act call
        self.x = 0
        self.reached: list[str] = []
        self.checkpoints: dict[str, int] = {}
        self.loaded: list[str] = []

    # --- Adapter ---------------------------------------------------------
    def observe(self):
        return Observation(
            screenshot=Image.new("RGB", (240, 160), (self.x * 20 % 255, 0, 0)),
            mode="overworld",
            facts_text=f"Position: x={self.x}",
            dialog_text=None,
            facts={"x": self.x},
            location="Corridor",
            progress=frozenset({"map:0", f"tile:{self.x}"} | {f"milestone:{m}" for m in self.reached}),
        )

    def act(self, presses, *, auto_advance_text=False):
        self.act_flags.append(auto_advance_text)
        executed, stop = [], None
        requested = sum(p.count for p in presses)
        for press in presses:
            for _ in range(press.count):
                executed.append(press.button)
                if press.button is Button.RIGHT and self.x < self.length:
                    self.x += 1
                elif press.button in (Button.RIGHT, Button.LEFT, Button.UP, Button.DOWN):
                    if press.button is Button.LEFT and self.x > 0:
                        self.x -= 1
                    else:
                        stop = "blocked"
                        break
            if stop:
                break
        if self.x == self.length and "reached_end" not in self.reached:
            self.reached.append("reached_end")
        return ActResult(tuple(executed), requested, stop, f"Now at x={self.x}.", frames=24 * len(executed), seen_text=self.seen_text)

    def fingerprint(self):
        return f"corridor|{self.x}"

    def milestones(self):
        return list(self.reached)

    def prompt_text(self):
        return "RIGHT walks along the corridor."

    def scenarios(self):
        return {}

    def start(self, scenario, idle_frames):
        self.x = 0
        self.reached = []
        self.started_with = (scenario.name, idle_frames)

    def save_checkpoint(self, path):
        Path(path).write_bytes(b"state")
        self.checkpoints[Path(path).name] = self.x

    def load_checkpoint(self, path):
        self.loaded.append(Path(path).name)
        self.x = self.checkpoints[Path(path).name]

    def describe(self):
        return {"game": "corridor"}


def reply(actions, note=None, reasoning="go"):
    body = {"reasoning": reasoning, "actions": actions}
    if note is not None:
        body["note"] = note
    return json.dumps(body)


class ScriptedModel:
    """Returns the scripted items in order, then repeats the last one. An item is
    reply text, a ModelError to raise, or a dict of ModelResponse overrides."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def complete(self, messages, *, seed, schema=None, max_tokens=None):
        item = self.script[min(len(self.calls), len(self.script) - 1)]
        self.calls.append({"messages": messages, "seed": seed, "schema": schema, "max_tokens": max_tokens})
        if isinstance(item, ModelError):
            raise item
        fields = dict(text="", thinking="", thinking_source="none", truncated=False, finish_reason="stop",
                      prompt_tokens=100, completion_tokens=20, cached_tokens=None, server_timings=None,
                      latency_s=0.5, attempts=1, raw="{}")
        fields.update({"text": item} if isinstance(item, str) else item)
        return ModelResponse(**fields)


RIGHT = reply([{"button": "RIGHT"}])


def setup(tmp_path, model_script, *, budget=10, pass_milestone="reached_end", length=5, overrides=None, seen_text=("a sign",)):
    data = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 4}}
    for section, values in (overrides or {}).items():
        data.setdefault(section, {}).update(values)
    config = parse_config(data, base_dir=tmp_path)
    game = CorridorGame(length, seen_text)
    model = ScriptedModel(model_script)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", pass_milestone, budget)
    return config, game, model, trial, scenario


def run(tmp_path, model_script, **kwargs):
    config, game, model, trial, scenario = setup(tmp_path, model_script, **kwargs)
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    return result, game, model, trial


def test_fake_game_satisfies_the_adapter_protocol():
    assert isinstance(CorridorGame(), Adapter)


def test_passes_when_the_milestone_is_reached_and_stops_there(tmp_path):
    result, game, model, trial = run(tmp_path, [RIGHT])
    assert result.passed and result.end_reason == "passed" and result.turns == 5
    assert result.milestones == {"reached_end": 5}
    assert game.started_with == ("corridor", 30)
    data = read_trial(trial.turns_path.parent)
    assert data.finished and data.trial["passed"] is True and data.trial["turns_played"] == 5
    assert data.trial["milestones"] == {"reached_end": 5}
    assert [r.turn for r in data.records] == [1, 2, 3, 4, 5]
    assert data.records[-1].milestones_new == ["reached_end"]
    assert trial.checkpoint_path(milestone="reached_end").exists()
    assert trial.frame_path(1).exists()


def test_budget_ends_the_trial_as_not_passed(tmp_path):
    result, game, _, trial = run(tmp_path, [reply([{"button": "A"}])], budget=6)
    assert not result.passed and result.end_reason == "budget" and result.turns == 6 and game.x == 0
    assert read_trial(trial.turns_path.parent).trial["end_reason"] == "budget"
    # a checkpoint every 4 turns, with the loop's own state beside it
    path = trial.checkpoint_path(turn=4)
    assert path.exists() and json.loads(path.with_name(path.name + ".loop.json").read_text())["turn"] == 4
    assert not trial.checkpoint_path(turn=6).exists()


def test_turn_record_holds_what_happened(tmp_path):
    _, _, model, trial = run(tmp_path, [reply([{"button": "RIGHT", "count": 2}], note="walls on both sides")], budget=1, pass_milestone=None)
    record = read_trial(trial.turns_path.parent).records[0]
    assert record.presses_requested == 2 and [b.value for b in record.executed] == ["RIGHT", "RIGHT"]
    assert record.feedback == "Now at x=2." and record.stop_event is None and not record.skipped
    assert record.note == "walls on both sides" and record.latency_s == 0.5 and record.prompt_tokens == 100
    assert record.facts == {"x": 0} and "Position: x=0" in record.prompt
    assert record.extra["seen_text"] == ["a sign"] and record.extra["act_frames"] == 48
    assert record.extra["stuck"]["level"] == 0 and record.extra["model_calls"][0]["finish_reason"] == "stop"
    assert "walls on both sides" in trial.notes_path.read_text()
    assert model.calls[0]["schema"] is None  # json_schema is off by default


def test_feedback_and_history_reach_the_next_prompt(tmp_path):
    _, _, model, _ = run(tmp_path, [RIGHT], budget=2, pass_milestone=None)
    second = json.dumps(model.calls[1]["messages"])
    assert "Now at x=1." in second and "Turn 1" in second


def test_invalid_reply_is_retried_once_with_the_reason(tmp_path):
    result, game, model, trial = run(tmp_path, ["I will walk right.", RIGHT, RIGHT], budget=2, pass_milestone=None)
    assert game.x == 2 and result.invalid_replies == 1 and result.skipped_turns == 0 and result.model_calls == 3
    retry = model.calls[1]["messages"]
    assert retry[-2] == {"role": "assistant", "content": "I will walk right."}
    assert "not valid" in retry[-1]["content"]
    first = read_trial(trial.turns_path.parent).records[0]
    assert first.invalid_reason is None and first.attempts[0].invalid_reason == "not_json"
    assert first.prompt_tokens == 200 and first.latency_s == 1.0  # totals over both calls
    assert len(first.extra["model_calls"]) == 2


def test_a_reply_wrapped_in_prose_is_used_and_marked_rescued(tmp_path):
    wrapped = "The way is open, so I walk right.\n\n```json\n" + RIGHT + "\n```"
    result, game, model, trial = run(tmp_path, [wrapped, RIGHT], budget=2, pass_milestone=None)
    records = read_trial(trial.turns_path.parent).records
    assert game.x == 2 and result.invalid_replies == 0 and result.model_calls == 2
    assert records[0].extra["reply_rescued"] is True and records[0].reply_raw == wrapped
    assert "reply_rescued" not in records[1].extra


def test_with_reply_rescue_off_a_wrapped_reply_is_invalid(tmp_path):
    wrapped = "The way is open, so I walk right.\n\n" + RIGHT
    result, game, _, trial = run(tmp_path, [wrapped, RIGHT, RIGHT], budget=2, pass_milestone=None,
                                 overrides={"prompt": {"reply_rescue": False}})
    first = read_trial(trial.turns_path.parent).records[0]
    assert result.invalid_replies == 1 and first.attempts[0].invalid_reason == "not_json" and "reply_rescued" not in first.extra


def test_two_invalid_replies_skip_the_turn_and_say_so(tmp_path):
    result, game, model, trial = run(tmp_path, ["nope", "still nope", RIGHT], budget=2, pass_milestone=None)
    records = read_trial(trial.turns_path.parent).records
    assert records[0].skipped and records[0].invalid_reason == "not_json" and records[0].executed == ()
    assert result.skipped_turns == 1 and result.invalid_replies == 2 and game.x == 1
    third = json.dumps(model.calls[2]["messages"])
    assert "nothing was pressed. Reply with only the JSON object." in third  # not_json says what to do
    assert "Turn 1: Your reply could not be read: it must be one JSON object and nothing else" in third  # the skipped turn is in the history too
    assert records[1].extra["stuck"]["skipped"] is True


def test_truncated_reply_is_invalid_even_if_it_parses(tmp_path):
    cut = {"text": RIGHT, "truncated": True, "finish_reason": "length"}
    _, game, _, trial = run(tmp_path, [cut, cut], budget=1, pass_milestone=None)
    record = read_trial(trial.turns_path.parent).records[0]
    assert record.skipped and record.invalid_reason == "truncated" and record.truncated and game.x == 0


def test_thinking_is_logged_separately(tmp_path):
    _, _, _, trial = run(tmp_path, [{"text": RIGHT, "thinking": "the exit is to the right", "thinking_source": "field"}], budget=1, pass_milestone=None)
    record = read_trial(trial.turns_path.parent).records[0]
    assert record.thinking == "the exit is to the right" and record.reply_raw == RIGHT


def test_model_errors_skip_turns_then_end_the_trial(tmp_path):
    down = ModelError("connection", "refused", attempts=3)
    result, game, model, trial = run(tmp_path, [down], budget=50)
    assert result.end_reason == "error" and result.turns == MAX_CONSECUTIVE_MODEL_ERRORS and "in a row" in result.error
    data = read_trial(trial.turns_path.parent)
    assert data.trial["end_reason"] == "error" and all(r.skipped for r in data.records)
    assert data.records[0].invalid_reason == "model_error:connection"
    assert data.records[0].extra["model_calls"][0]["error"]["kind"] == "connection"
    assert len(model.calls) == MAX_CONSECUTIVE_MODEL_ERRORS  # no retry on a server failure


def test_one_model_error_does_not_end_the_trial(tmp_path):
    result, game, _, _ = run(tmp_path, [ModelError("timeout", "slow"), RIGHT], budget=3, pass_milestone=None)
    assert result.end_reason == "budget" and game.x == 2 and result.skipped_turns == 1


def test_with_an_outage_wait_a_failed_call_is_tried_again_with_the_same_seed(tmp_path):
    down = ModelError("malformed", "the engine stopped")
    config, game, model, trial, scenario = setup(tmp_path, [down, ModelError("timeout", "slow"), RIGHT], budget=2,
                                                 pass_milestone=None, overrides={"model": {"outage_wait_s": 600}})
    slept = []
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=slept.append)
    records = read_trial(trial.turns_path.parent).records
    assert result.end_reason == "budget" and result.skipped_turns == 0 and game.x == 2   # no turn was lost
    assert [c["seed"] for c in model.calls[:3]] == [call_seed(11, 1, 0)] * 3             # the same call, three times
    calls = records[0].extra["model_calls"]
    assert [c.get("retry_after_s") for c in calls] == [10.0, 20.0, None] and calls[0]["error"]["kind"] == "malformed"
    assert sum(slept) == 30.0 and records[0].invalid_reason is None and not records[0].skipped


def test_the_outage_wait_runs_out_and_a_refused_request_is_not_waited_on(tmp_path):
    down = ModelError("connection", "refused")
    config, game, model, trial, scenario = setup(tmp_path, [down], budget=50, overrides={"model": {"outage_wait_s": 25}})
    slept = []
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=slept.append)
    assert result.end_reason == "error" and result.turns == MAX_CONSECUTIVE_MODEL_ERRORS
    first = read_trial(trial.turns_path.parent).records[0]
    waits = [c.get("retry_after_s") for c in first.extra["model_calls"]]
    assert first.skipped and waits[0] == 10.0 and 14.9 < waits[1] <= 15.0 and waits[2] is None   # the wait ends at the limit
    assert 24.9 * MAX_CONSECUTIVE_MODEL_ERRORS < sum(slept) <= 25.0 * MAX_CONSECUTIVE_MODEL_ERRORS

    refused = ModelError("http", "bad request", status=400)
    config, game, model, trial, scenario = setup(tmp_path / "b", [refused, RIGHT], budget=2, pass_milestone=None,
                                                 overrides={"model": {"outage_wait_s": 600}})
    slept = []
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=slept.append)
    assert slept == [] and result.skipped_turns == 1


def test_a_quit_is_not_kept_waiting_by_an_outage(tmp_path):
    from harness.core.operator import write_command

    down = ModelError("connection", "refused")
    config, game, model, trial, scenario = setup(tmp_path, [RIGHT, down], budget=50, pass_milestone=None,
                                                 overrides={"model": {"outage_wait_s": 1800}})
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        if len(slept) == 3:
            write_command(trial.turns_path.parent / "operator", "quit")

    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=sleep)
    assert sum(slept) == 3.0 and result.end_reason == "stopped"
    assert list((trial.turns_path.parent / "checkpoints").glob("manual_*.state"))


def test_seeds_differ_per_call_and_are_reproducible(tmp_path):
    _, _, model, _ = run(tmp_path, ["bad", RIGHT, RIGHT], budget=2, pass_milestone=None)
    seeds = [c["seed"] for c in model.calls]
    assert seeds == [call_seed(11, 1, 0), call_seed(11, 1, 1), call_seed(11, 2, 0)] and len(set(seeds)) == 3
    assert call_seed(12, 1, 0) != call_seed(11, 1, 0)


def test_looping_gets_a_nudge_in_the_prompt_and_the_log(tmp_path):
    _, _, model, trial = run(tmp_path, [reply([{"button": "UP"}])], budget=4, pass_milestone=None)
    records = read_trial(trial.turns_path.parent).records
    assert [r.stuck_level for r in records] == [0, 0, 1, 1]
    assert records[2].nudge and "Already tried from here: UP" in records[2].nudge
    assert "exact situation" in json.dumps(model.calls[2]["messages"])
    assert records[2].stop_event == "blocked"


def test_nudge_is_logged_but_not_shown_with_loop_detection_off(tmp_path):
    _, _, model, trial = run(tmp_path, [reply([{"button": "UP"}])], budget=3, pass_milestone=None,
                             overrides={"help": {"loop_detection": False}})
    assert read_trial(trial.turns_path.parent).records[2].nudge
    assert "exact situation" not in json.dumps(model.calls[2]["messages"])


class PacingGame(CorridorGame):
    """The corridor, with novelty tokens (one per tile, so going back and forth over
    two tiles soon meets nothing new) and an explored text."""

    def observe(self):
        import dataclasses
        return dataclasses.replace(super().observe(), novelty=frozenset({"map:0", f"tile:{self.x}"}),
                                   explored_text=f"EXPLORED up to x={self.x}")


def test_area_notice_reaches_the_prompt_the_log_and_the_summary(tmp_path):
    config, _, model, trial, scenario = setup(
        tmp_path, [reply([{"button": "RIGHT"}]), reply([{"button": "LEFT"}])], budget=8, pass_milestone=None,
        overrides={"stuck": {"area_turns": 3, "area_min_new": 1}, "help": {"preset": "full"}})
    game = PacingGame()
    events = []
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, sleep=lambda s: None,
                       observer=lambda name, data: events.append((name, dict(data))))
    records = read_trial(trial.turns_path.parent).records
    # turn 1 meets x=0, turn 2 x=1, then x stays 0 (LEFT, then blocked): turns 3, 4, 5 meet nothing new
    assert [r.extra["stuck"]["turns_since_novelty"] for r in records[:6]] == [0, 0, 1, 2, 3, 4]
    assert records[4].extra["stuck"]["events"] == ["area"] and records[3].extra["stuck"]["events"] == ["nudge"]
    assert "For the last 3 turns you have met almost nothing new: no new ground, person or text." in records[4].nudge
    assert "For the last 3 turns" in json.dumps(model.calls[4]["messages"])
    assert "For the last 3 turns" not in json.dumps(model.calls[3]["messages"])
    assert result.stuck["area_notices"] == 2   # turns 5 and 8
    starts = [d for name, d in events if name == "turn_start"]
    assert starts[0]["explored_text"] == "EXPLORED up to x=0"
    assert "## Explored so far\nEXPLORED up to x=0" in records[0].prompt   # exploration_map is on in full


def test_area_notice_is_logged_but_not_shown_with_loop_detection_off(tmp_path):
    config, _, model, trial, scenario = setup(
        tmp_path, [reply([{"button": "LEFT"}])], budget=5, pass_milestone=None,
        overrides={"stuck": {"area_turns": 3, "area_min_new": 1}, "help": {"loop_detection": False}})
    run_trial(config, PacingGame(), model, trial, scenario, seed=11, idle_frames=0, sleep=lambda s: None)
    records = read_trial(trial.turns_path.parent).records
    assert "area" in records[3].extra["stuck"]["events"]
    assert "For the last 3 turns" not in json.dumps([c["messages"] for c in model.calls])
    assert "EXPLORED" not in json.dumps([c["messages"] for c in model.calls])   # baseline: no exploration map


def test_hint_file_reaches_the_prompt_and_marks_the_trial_assisted(tmp_path):
    config, game, model, trial, scenario = setup(tmp_path, [RIGHT], budget=2, pass_milestone=None,
                                                 overrides={"prompt": {"hint_turns": 1}})  # 1: shown once (the default is 3)
    operator = Operator(trial)
    (operator.dir / "hint.txt").write_text("Keep walking right.\n")
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, operator=operator)
    assert "Keep walking right." in json.dumps(model.calls[0]["messages"])
    assert "Keep walking right." not in json.dumps(model.calls[1]["messages"])
    assert not (operator.dir / "hint.txt").exists()
    data = read_trial(trial.turns_path.parent)
    assert data.trial["assisted"] is True and data.trial["intervention_count"] == 1
    assert data.records[0].intervention.kind == "hint" and data.records[1].intervention is None


def test_checkpoint_load_rewinds_the_game_and_clears_history(tmp_path):
    config, game, model, trial, scenario = setup(tmp_path, [RIGHT], budget=6, pass_milestone=None, length=20)
    operator = Operator(trial)
    stop_after = {"turns": 5}

    class LoadAtTurnSix(Operator):
        def poll(self_inner):
            if game.x == 5 and not game.loaded:
                (operator.dir / "load_checkpoint.txt").write_text(trial.checkpoint_path(turn=4).name)
            return Operator.poll(self_inner)

    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, operator=LoadAtTurnSix(trial))
    assert game.loaded == ["turn_000004.state"] and game.x == 5  # back to 4, then one more step
    data = read_trial(trial.turns_path.parent)
    assert data.records[5].intervention.kind == "checkpoint_load" and data.trial["assisted"] is True
    assert "Turn 5" not in json.dumps(model.calls[5]["messages"])  # history was cleared
    assert stop_after and result.end_reason == "budget"


def test_level_three_flags_the_trial_and_keeps_playing(tmp_path):
    result, _, _, trial = run(tmp_path, [reply([{"button": "A"}])], budget=5, pass_milestone=None,
                              overrides={"stuck": {"level2_turns": 2, "level3_turns": 3}})
    help_file = trial.turns_path.parent / "operator" / "NEEDS_HELP"
    assert help_file.exists() and "no progress for 3 turns" in help_file.read_text()
    assert result.turns == 5 and result.stuck["help_requests"] == 1
    assert trial.checkpoint_path(turn=4).exists()  # the turn the help request fired


def test_level_three_pause_waits_for_the_operator(tmp_path):
    config, game, model, trial, scenario = setup(tmp_path, [reply([{"button": "A"}])], budget=5, pass_milestone=None,
                                                overrides={"stuck": {"level2_turns": 2, "level3_turns": 3, "level3_pauses": True}})
    operator = Operator(trial)
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 3:
            (operator.dir / "hint.txt").write_text("Try RIGHT.")

    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, operator=operator, sleep=sleep)
    assert len(waits) == 3
    assert "Try RIGHT." in json.dumps(model.calls[3]["messages"])
    assert not (operator.dir / "NEEDS_HELP").exists()


def test_should_stop_ends_the_trial_as_stopped(tmp_path):
    config, game, model, trial, scenario = setup(tmp_path, [RIGHT], budget=10, pass_milestone=None, length=20)
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, should_stop=lambda: game.x >= 3)
    assert result.end_reason == "stopped" and result.turns == 3
    assert read_trial(trial.turns_path.parent).trial["end_reason"] == "stopped"


def test_unexpected_error_is_recorded_and_raised(tmp_path):
    config, game, model, trial, scenario = setup(tmp_path, [RIGHT], budget=3, pass_milestone=None)
    game.act = lambda presses, **kw: (_ for _ in ()).throw(RuntimeError("emulator fell over"))
    with pytest.raises(RuntimeError):
        run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0)
    data = read_trial(trial.turns_path.parent)
    assert data.trial["end_reason"] == "error" and "emulator fell over" in data.trial["error"]


# ---- auto_advance_text and text seen while acting (WP7.3) ----------------------


def last_user_text(call):
    content = call["messages"][1]["content"]
    return content if isinstance(content, str) else "\n".join(p["text"] for p in content if p["type"] == "text")


def test_auto_advance_text_switch_reaches_act(tmp_path):
    _, game, _, _ = run(tmp_path, [RIGHT], budget=3, pass_milestone=None)  # baseline: on
    assert game.act_flags == [True, True, True]
    _, game, _, _ = run(tmp_path, [RIGHT], budget=2, pass_milestone=None, overrides={"help": {"auto_advance_text": False}})
    assert game.act_flags == [False, False]
    _, game, _, _ = run(tmp_path, [RIGHT], budget=2, pass_milestone=None, overrides={"help": {"preset": "pixels_only"}})
    assert game.act_flags == [False, False]


def test_seen_text_is_shown_on_the_next_turn_only(tmp_path):
    _, _, model, trial = run(tmp_path, [RIGHT], budget=3, pass_milestone=None, seen_text=("RATTATA used TAIL WHIP!",))
    assert "## Text shown during your last action" not in last_user_text(model.calls[0])  # nothing before turn 1
    second = last_user_text(model.calls[1])
    assert "## Text shown during your last action\nRATTATA used TAIL WHIP!" in second
    assert second.index("## Text shown during your last action") < second.index("## Dialog")
    records = read_trial(trial.turns_path.parent).records
    assert "RATTATA used TAIL WHIP!" in records[1].prompt and "RATTATA" not in records[0].prompt
    assert records[0].extra["seen_text"] == ["RATTATA used TAIL WHIP!"]  # still logged as before


def test_seen_text_is_not_shown_with_dialog_text_off_but_is_still_logged(tmp_path):
    _, _, model, trial = run(tmp_path, [RIGHT], budget=2, pass_milestone=None, seen_text=("RATTATA used TAIL WHIP!",),
                             overrides={"help": {"dialog_text": False}})
    assert "RATTATA" not in json.dumps(model.calls[1]["messages"])
    assert read_trial(trial.turns_path.parent).records[0].extra["seen_text"] == ["RATTATA used TAIL WHIP!"]


def test_no_seen_text_means_no_section(tmp_path):
    _, _, model, _ = run(tmp_path, [RIGHT], budget=2, pass_milestone=None, seen_text=())
    assert "## Text shown during your last action" not in last_user_text(model.calls[1])


def test_seen_text_is_dropped_after_a_skipped_turn(tmp_path):
    # turn 1 acts (text seen); turn 2's two replies are invalid, so it is skipped; turn 3 shows nothing
    _, _, model, _ = run(tmp_path, [RIGHT, "nope", "nope", RIGHT], budget=3, pass_milestone=None)
    assert "a sign" in last_user_text(model.calls[1])
    assert "## Text shown during your last action" not in last_user_text(model.calls[3])


def test_seen_text_is_dropped_after_a_checkpoint_load(tmp_path):
    config, game, model, trial, scenario = setup(tmp_path, [RIGHT], budget=6, pass_milestone=None, length=20)
    operator = Operator(trial)

    class LoadAtTurnSix(Operator):
        def poll(self_inner):
            if game.x == 5 and not game.loaded:
                (operator.dir / "load_checkpoint.txt").write_text(trial.checkpoint_path(turn=4).name)
            return Operator.poll(self_inner)

    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, operator=LoadAtTurnSix(trial))
    assert game.loaded and "a sign" in last_user_text(model.calls[4])
    assert "## Text shown during your last action" not in last_user_text(model.calls[5])


class TalkGame(CorridorGame):
    """Every act reports a different text, ``line N``, N counting the acts."""

    def __init__(self, *args, episode_of=lambda acts: None, **kwargs):
        super().__init__(*args, **kwargs)
        self.acts = 0
        self.episode_of = episode_of

    def observe(self):
        return dataclasses.replace(super().observe(), episode=self.episode_of(self.acts))

    def act(self, presses, *, auto_advance_text=False):
        self.acts += 1
        self.seen_text = (f"line {self.acts}", "second box")
        return super().act(presses, auto_advance_text=auto_advance_text)


def run_game(tmp_path, game, model_script, *, budget, overrides=None):
    config, _, model, trial, scenario = setup(tmp_path, model_script, budget=budget, pass_milestone=None, overrides=overrides)
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    return model, trial


def history_of(call):
    text = last_user_text(call)
    title = "## Recent turns, oldest first\n"
    start = text.index(title) + len(title)
    return text[start:text.index("\n\n", start)].splitlines()


def test_text_seen_on_a_turn_stays_in_the_history_lines_of_later_turns(tmp_path):
    model, _ = run_game(tmp_path, TalkGame(20), [RIGHT], budget=4)
    assert history_of(model.calls[0]) == ["(none)"]
    fourth = history_of(model.calls[3])
    assert len(fourth) == 3
    for n, line in enumerate(fourth, start=1):
        assert line.startswith(f"Turn {n}:") and f'Text: "line {n} / second box"' in line
    # the section for the last action is unchanged: that turn's text, once, in full
    assert last_user_text(model.calls[3]).count("## Text shown during your last action\nline 3") == 1


def test_history_text_follows_the_dialog_text_switch_in_the_loop(tmp_path):
    model, _ = run_game(tmp_path, TalkGame(20), [RIGHT], budget=3, overrides={"help": {"dialog_text": False}})
    assert "line 1" not in json.dumps(model.calls[2]["messages"])


def test_episode_label_extends_the_history_and_is_logged(tmp_path):
    def episode(acts):  # the observations of turns 4 to 17 carry "fight"
        return "fight" if 3 <= acts < 17 else None

    model, trial = run_game(tmp_path, TalkGame(30, episode_of=episode), [RIGHT], budget=18,
                            overrides={"prompt": {"history_length": 4, "episode_history_length": 9}})
    lines = history_of(model.calls[9])  # turn 10: six turns of the episode behind it
    assert [line.split(":")[0] for line in lines] == [f"Turn {n}" for n in range(4, 10)]
    lines = history_of(model.calls[16])  # turn 17: thirteen turns of it, the cap is nine
    assert lines[0] == "(4 earlier turns of what is going on now not shown.)"
    assert [line.split(":")[0] for line in lines[1:]] == [f"Turn {n}" for n in range(8, 17)]
    lines = history_of(model.calls[17])  # turn 18: the episode is over
    assert [line.split(":")[0] for line in lines] == [f"Turn {n}" for n in range(14, 18)]
    records = read_trial(trial.turns_path.parent).records
    assert [r.extra["episode"] for r in records][:5] == [None, None, None, "fight", "fight"]


def test_observer_is_told_each_step_in_order_before_buttons_are_pressed(tmp_path):
    config, game, model, trial, scenario = setup(tmp_path, [reply([{"button": "RIGHT", "count": 2}], reasoning="walk east"), "not json", "still not json"], budget=2)
    events = []

    def observer(name, data):
        events.append((name, dict(data), game.x))

    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, sleep=lambda s: None, observer=observer)
    names = [name for name, _, _ in events]
    assert names == [
        "trial_start",
        "turn_start", "model_call", "reply", "turn_end",
        "turn_start", "model_call", "reply", "model_call", "reply", "turn_end",
        "trial_end",
    ]
    first_reply = events[3]
    assert first_reply[1]["reasoning"] == "walk east" and first_reply[1]["actions"] == "RIGHT x2"
    assert first_reply[2] == events[1][2]  # the reply is reported before the game moves
    assert events[4][1]["executed"] == ["RIGHT", "RIGHT"] and events[4][1]["skipped"] is False
    assert events[7][1]["invalid_reason"] and events[9][1]["invalid_reason"] and events[10][1]["skipped"] is True
    assert events[-1][1]["end_reason"] == "budget"


def test_a_failing_observer_does_not_change_the_trial(tmp_path):
    def broken(name, data):
        raise RuntimeError("the window was closed")

    watched = run(tmp_path / "a", [reply([{"button": "RIGHT", "count": 2}])] * 5)
    config, game, model, trial, scenario = setup(tmp_path / "b", [reply([{"button": "RIGHT", "count": 2}])] * 5)
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None, observer=broken)
    plain = watched[0] if isinstance(watched, tuple) else watched
    assert (result.end_reason, result.turns, result.passed) == (plain.end_reason, plain.turns, plain.passed)
