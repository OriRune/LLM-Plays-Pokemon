"""The operator console on the fake game (WP8.7): the file protocol, pause and step, manual presses,
goals, adapter commands, their logging, the assisted mark and replay. No ROM, no server, no window.

The tests play the operator through the loop's ``sleep``: while paused the loop waits by calling it,
and each call here may write the next command into the trial's operator folder.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Scenario
from harness.core.loop import Operator, run_trial
from harness.core.operator import KINDS, read_commands, read_status, write_command
from harness.core.runlog import read_trial
from harness.core.runner import replay_trial, summarise
from tests.test_loop import RIGHT, CorridorGame, ScriptedModel, last_user_text, reply, setup


class Script:
    """The operator: on each wait of the paused loop, send the next batch of commands (a list of
    ``(kind, text)``); after the script ends, ``resume``. Records the game's position at each wait."""

    def __init__(self, op_dir: Path, game: CorridorGame, batches):
        self.op_dir, self.game, self.batches = op_dir, game, list(batches)
        self.waits = 0
        self.positions: list[int] = []

    def __call__(self, seconds: float) -> None:
        self.waits += 1
        self.positions.append(self.game.x)
        batch = self.batches.pop(0) if self.batches else [("resume", "")]
        for kind, text in batch:
            write_command(self.op_dir, kind, text)
        if self.waits > 200:
            raise AssertionError("the loop never stopped waiting")


def play(tmp_path, model_script, batches, *, budget=4, game=None, overrides=None, start_paused=True, events=None, **kw):
    config, default_game, model, trial, scenario = setup(tmp_path, model_script, budget=budget, pass_milestone=None,
                                                         length=20, overrides=overrides)
    game = game or default_game
    operator = Operator(trial)
    script = Script(operator.dir, game, batches)
    observer = (lambda name, data: events.append((name, dict(data)))) if events is not None else None
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, operator=operator,
                       sleep=script, start_paused=start_paused, observer=observer, **kw)
    return result, game, model, trial, script


# --------------------------------------------------------------------------
# the file protocol
# --------------------------------------------------------------------------


def test_the_queue_keeps_order_and_gives_each_command_once(tmp_path):
    for i in range(30):
        write_command(tmp_path, "press" if i % 2 else "hint", f"item {i}")
    assert not [n for n in os.listdir(tmp_path / "inbox") if n.startswith(".")]  # no temporary file left
    got = read_commands(tmp_path)
    assert [c.text for c in got] == [f"item {i}" for i in range(30)]
    assert [c.kind for c in got[:2]] == ["hint", "press"]
    assert read_commands(tmp_path) == []  # read once, never again
    with pytest.raises(ValueError):
        write_command(tmp_path, "explode", "")


def test_two_writers_at_once_lose_nothing(tmp_path):
    def writer(tag):
        for i in range(100):
            write_command(tmp_path, "hint", f"{tag}{i}")

    threads = [threading.Thread(target=writer, args=(t,)) for t in "ab"]
    for t in threads:
        t.start()
    seen = []
    while any(t.is_alive() for t in threads) or os.listdir(tmp_path / "inbox"):
        seen += [c.text for c in read_commands(tmp_path)]  # reading while they write
    for t in threads:
        t.join()
    seen += [c.text for c in read_commands(tmp_path)]
    for tag in "ab":  # every command once, each writer's in its own order
        assert [s for s in seen if s.startswith(tag)] == [f"{tag}{i}" for i in range(100)]


def test_plain_files_are_claimed_whole_and_a_rewrite_is_a_new_command(tmp_path):
    (tmp_path / "hint.txt").write_text("first")
    (tmp_path / "pause.txt").write_text("")
    (tmp_path / "load_checkpoint.txt").write_text("turn_000004.state")
    got = read_commands(tmp_path)
    assert sorted((c.kind, c.text) for c in got) == [("checkpoint_load", "turn_000004.state"), ("hint", "first"), ("pause", "")]
    assert not (tmp_path / "hint.txt").exists()
    (tmp_path / "hint.txt").write_text("second")
    assert [c.text for c in read_commands(tmp_path)] == ["second"]
    (tmp_path / "inbox" / "junk.txt").write_text("x")
    assert [(c.kind, c.text) for c in read_commands(tmp_path)] == [("unknown", "junk.txt")]
    assert set(KINDS) >= {"pause", "resume", "step", "press", "hint", "goals", "command", "checkpoint_load", "release"}


# --------------------------------------------------------------------------
# pause and step
# --------------------------------------------------------------------------


def test_a_paused_run_waits_without_touching_the_game_and_resume_plays_on(tmp_path):
    events = []
    result, game, model, trial, script = play(tmp_path, [RIGHT], [[], [], [("resume", "")]], budget=3, events=events)
    assert script.waits == 3 and script.positions == [0, 0, 0]  # nothing moved while it waited
    assert game.act_flags == [True, True, True] and len(model.calls) == 3  # three model turns after the resume
    paused = [d for name, d in events if name == "paused"]
    assert paused == [{"paused": True, "turn": 1, "why": "start"}, {"paused": False, "turn": 1, "why": "resume"}]
    names = [name for name, _ in events]
    assert names.index("paused") < names.index("turn_start")
    data = read_trial(trial.path)
    assert data.trial["assisted"] is False and data.trial["intervention_count"] == 0  # pausing is no help
    assert read_status(trial.path / "operator")["paused"] is False


def test_step_plays_one_turn_and_pauses_again(tmp_path):
    events = []
    result, game, model, trial, script = play(tmp_path, [RIGHT], [[("step", "")], [], [("step", "")], [("resume", "")]],
                                              budget=4, events=events)
    # wait 1 (x=0) step -> turn 1; wait 2 (x=1) nothing; wait 3 (x=1) step -> turn 2; wait 4 (x=2) resume -> turns 3, 4
    assert script.positions == [0, 1, 1, 2] and game.x == 4 and result.turns == 4
    paused = [(d["paused"], d["turn"], d["why"]) for name, d in events if name == "paused"]
    assert paused == [(True, 1, "start"), (False, 1, "step"), (True, 2, "step_done"), (False, 2, "step"),
                      (True, 3, "step_done"), (False, 3, "resume")]
    assert read_trial(trial.path).trial["assisted"] is False


def test_a_pause_request_holds_before_the_next_model_call_and_a_stop_ends_the_wait(tmp_path):
    config, game, model, trial, scenario = setup(tmp_path, [RIGHT], budget=10, pass_milestone=None, length=20)
    operator = Operator(trial)
    waits = []

    class PauseAfterTwo(ScriptedModel):
        def complete(self, messages, **kw):
            if len(self.calls) == 1:
                write_command(operator.dir, "pause")  # sent while the model is thinking about turn 2
            return super().complete(messages, **kw)

    model = PauseAfterTwo([RIGHT])
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, operator=operator,
                       sleep=lambda s: waits.append(s), should_stop=lambda: len(waits) >= 5)
    assert len(model.calls) == 2 and game.x == 2  # turn 2 finished, turn 3 never asked
    assert result.end_reason == "stopped" and len(waits) == 5
    assert read_trial(trial.path).trial["end_reason"] == "stopped"


def test_ctrl_c_while_paused_stops_the_trial(tmp_path):
    def interrupt(seconds):
        raise KeyboardInterrupt

    config, game, model, trial, scenario = setup(tmp_path, [RIGHT], budget=5, pass_milestone=None)
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, sleep=interrupt, start_paused=True)
    assert result.end_reason == "stopped" and model.calls == [] and read_trial(trial.path).trial["end_reason"] == "stopped"


# --------------------------------------------------------------------------
# taking the controls
# --------------------------------------------------------------------------


class Recording(CorridorGame):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.acts = []

    def act(self, presses, *, auto_advance_text=False):
        self.acts.append(([(p.button.value, p.count) for p in presses], auto_advance_text))
        return super().act(presses, auto_advance_text=auto_advance_text)


def test_manual_presses_make_one_turn_without_a_model_call(tmp_path):
    game = Recording(20)
    events = []
    result, game, model, trial, _ = play(
        tmp_path, [RIGHT], [[("press", "RIGHT"), ("press", "RIGHT"), ("press", "up")], [("release", "")], [("resume", "")]],
        budget=3, game=game, events=events)
    assert game.acts[:3] == [([("RIGHT", 1)], False), ([("RIGHT", 1)], False), ([("UP", 1)], False)]  # one press per act, no auto-advance
    records = read_trial(trial.path).records
    manual = records[0]
    assert manual.turn == 1 and manual.intervention.kind == "manual" and manual.intervention.detail == "RIGHT, RIGHT, UP"
    assert manual.prompt == "" and manual.reply_raw == "" and manual.extra["model_calls"] == []
    assert [b.value for b in manual.executed] == ["RIGHT", "RIGHT", "UP"] and manual.presses_requested == 3
    assert manual.stop_event == "blocked" and manual.feedback == "Now at x=2." and manual.facts == {"x": 0}
    assert [(p["button"], p["feedback"], p["stop_event"], p["frames"]) for p in manual.extra["manual"]] == [
        ("RIGHT", "Now at x=1.", None, 24), ("RIGHT", "Now at x=2.", None, 24), ("UP", "Now at x=2.", "blocked", 24)]
    assert manual.extra["act_frames"] == 72 and records[1].frame == 72
    assert len(model.calls) == 2 and result.turns == 3  # the manual turn counts against the budget
    # the model hears of it: the history line, and the result line
    prompt = last_user_text(model.calls[0])
    assert "Turn 1: a human took the controls and pressed RIGHT x2, UP (not your choice). Result: Now at x=2." in prompt
    assert "A human took the controls and pressed RIGHT, RIGHT, UP" in prompt
    assert records[1].extra["stuck"]["intervention"] == "manual"
    data = read_trial(trial.path)
    assert data.trial["assisted"] is True and data.trial["intervention_count"] == 1
    assert [(e["turn"], e["kind"]) for e in data.interventions] == [(1, "manual")]
    names = [n for n, _ in events]
    assert names.count("manual_press") == 3 and names.count("manual_turn") == 1
    assert names.index("manual_turn") < names.index("turn_start")
    turn = next(d for n, d in events if n == "manual_turn")
    assert turn["buttons"] == ["RIGHT", "RIGHT", "UP"] and turn["turn"] == 1
    # the turn is in the summary's records but not in the model's numbers
    assert summarise(trial.path.parent)["trials"][0]["metrics"]["turns"] == 2


def test_a_press_while_running_pauses_and_twelve_presses_fill_a_turn(tmp_path):
    config, game, model, trial, scenario = setup(tmp_path, [RIGHT], budget=4, pass_milestone=None, length=40)
    operator = Operator(trial)
    write_command(operator.dir, "press", " ".join(["LEFT"] * 13))  # 13 presses: a full turn, then one more
    script = Script(operator.dir, game, [[("release", "")]])
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, operator=operator, sleep=script)
    records = read_trial(trial.path).records
    assert [r.intervention.kind if r.intervention else None for r in records] == ["manual", "manual", None, None]
    assert len(records[0].extra["manual"]) == 12 and len(records[1].extra["manual"]) == 1
    assert len(model.calls) == 2


def test_a_bad_button_is_refused_and_logged(tmp_path):
    _, game, _, trial, _ = play(tmp_path, [RIGHT], [[("press", "JUMP")], [("resume", "")]], budget=1)
    record = read_trial(trial.path).records[0]
    assert record.extra["operator"][0]["refused"] == "not a button: JUMP" and game.x == 1
    assert read_trial(trial.path).trial["assisted"] is False


# --------------------------------------------------------------------------
# goals, hints and commands
# --------------------------------------------------------------------------

KB = {"help": {"knowledge_base": True, "notes": False}}


def test_the_operator_replaces_the_goals_and_the_model_is_told(tmp_path):
    goals = "Walk to the end of the corridor\nRead the sign\n\n" + "\n".join(f"extra {i}" for i in range(5))
    events = []
    _, game, model, trial, _ = play(tmp_path, [RIGHT], [[("goals", goals)], [("resume", "")]], budget=2,
                                    overrides=KB, events=events)
    record = read_trial(trial.path).records[0]
    changes = record.extra["knowledge"]["changes"]
    assert changes[0]["kind"] == "goals" and changes[0]["by"] == "operator" and changes[0]["old"] == []
    assert changes[0]["new"] == ["Walk to the end of the corridor", "Read the sign", "extra 0", "extra 1", "extra 2"]
    assert record.intervention.kind == "goals" and record.extra["operator"][0]["changed"] is True
    prompt = last_user_text(model.calls[0])
    assert "## Change made by a human\nA human replaced your goals" in prompt
    assert "1. Walk to the end of the corridor" in prompt or "Walk to the end of the corridor" in prompt.split("## Your goals")[1]
    assert "## Change made by a human" not in last_user_text(model.calls[1])  # said once
    data = read_trial(trial.path)
    assert data.trial["assisted"] is True and [e["kind"] for e in data.interventions] == ["goals"]
    op = next(d for n, d in events if n == "operator")
    assert op["kind"] == "goals" and op["before"]["goals"] == [] and op["after"]["goals"][0].startswith("Walk")
    assert "only the first 5 goals were kept" in op["result"]
    assert json.loads(trial.knowledge_path.read_text())["goals"][1] == "Read the sign"


def test_the_operator_replaces_the_side_goals(tmp_path):
    events = []
    overrides = {**KB, "help": {**KB.get("help", {}), "side_goals": True}}
    _, _, model, trial, _ = play(tmp_path, [RIGHT], [[("side_goals", "Read the sign\nTry the green door")], [("resume", "")]],
                                 budget=1, overrides=overrides, events=events)
    data = read_trial(trial.path)
    record = data.records[0]
    change = record.extra["knowledge"]["changes"][0]
    assert change["kind"] == "side_goals" and change["by"] == "operator" and change["new"] == ["Read the sign", "Try the green door"]
    assert record.intervention.kind == "side_goals" and data.trial["assisted"] is True
    prompt = last_user_text(model.calls[0])
    assert "A human replaced your side goals" in prompt and "- Try the green door" in prompt
    op = next(d for n, d in events if n == "operator")
    assert op["after"]["side_goals"] == ["Read the sign", "Try the green door"] and op["after"]["goals"] == []
    assert json.loads(trial.knowledge_path.read_text())["side_goals"] == ["Read the sign", "Try the green door"]


def test_side_goals_without_the_switch_are_refused(tmp_path):
    events = []
    _, _, _, trial, _ = play(tmp_path, [RIGHT], [[("side_goals", "Read the sign")], [("resume", "")]], budget=1,
                             overrides=KB, events=events)
    op = next(d for n, d in events if n == "operator")
    assert "side_goals switch is off" in op["refused"] and read_trial(trial.path).trial["assisted"] is False


def test_goals_without_a_knowledge_base_are_refused(tmp_path):
    _, _, model, trial, _ = play(tmp_path, [RIGHT], [[("goals", "Go right")], [("resume", "")]], budget=1)
    record = read_trial(trial.path).records[0]
    assert "knowledge_base" in record.extra["operator"][0]["refused"] and "knowledge" not in record.extra
    assert "Change made by a human" not in last_user_text(model.calls[0])
    assert read_trial(trial.path).trial["assisted"] is False


def test_queued_hints_are_all_shown_together_for_hint_turns_turns(tmp_path):
    _, _, model, trial, _ = play(tmp_path, [RIGHT], [[("hint", "Go right."), ("hint", "Really, go right.")], [("resume", "")]], budget=2)
    assert "## Hint from a human\nGo right. Really, go right." in last_user_text(model.calls[0])
    assert "## Hint from a human\n(hint given on turn 1) Go right. Really, go right." in last_user_text(model.calls[1])  # WP8.15
    data = read_trial(trial.path)
    assert data.records[0].intervention.kind == "hint" and data.trial["intervention_count"] == 1


class CheatGame(Recording):
    """The corridor with an adapter command: ``warp N`` puts the player at x=N."""

    def operator_command(self, text):
        word, _, arg = text.partition(" ")
        if word != "warp" or not arg.isdigit():
            raise ValueError(f"unknown command {text!r}; try: warp N")
        self.x = int(arg)
        return f"warped to x={self.x}\n(the corridor is {self.length} long)"


def test_an_adapter_command_runs_is_logged_and_marks_the_trial(tmp_path):
    events = []
    _, game, model, trial, _ = play(tmp_path, [RIGHT], [[("command", "warp 7"), ("command", "fly")], [("resume", "")]],
                                    budget=2, game=CheatGame(20), events=events)
    record = read_trial(trial.path).records[0]
    assert record.extra["operator"] == [
        {"kind": "command", "text": "warp 7", "result": ["warped to x=7", "(the corridor is 20 long)"]},
        {"kind": "command", "text": "fly", "refused": "unknown command 'fly'; try: warp N"}]
    assert record.facts == {"x": 7} and game.x == 9
    assert "## Change made by a human\nA human changed the game with a testing tool." in last_user_text(model.calls[0])
    data = read_trial(trial.path)
    assert data.trial["assisted"] is True and [(e["kind"], e["detail"]) for e in data.interventions] == [("command", "warp 7")]
    ops = [d for n, d in events if n == "operator"]
    assert ops[0]["result"] == ["warped to x=7", "(the corridor is 20 long)"] and ops[1]["refused"].startswith("unknown command")


def test_a_command_for_an_adapter_without_commands_is_refused(tmp_path):
    _, _, _, trial, _ = play(tmp_path, [RIGHT], [[("command", "warp 7")], [("resume", "")]], budget=1)
    assert "no operator commands" in read_trial(trial.path).records[0].extra["operator"][0]["refused"]
    assert read_trial(trial.path).trial["assisted"] is False


def test_a_save_while_paused_is_made_at_once(tmp_path):
    config, game, model, trial, scenario = setup(tmp_path, [RIGHT], budget=2, pass_milestone=None, length=20)
    operator = Operator(trial)
    script = Script(operator.dir, game, [[("press", "RIGHT")], [], [("resume", "")]])
    original = script.__call__

    def sleep(seconds):
        if script.waits == 1:
            (operator.dir / "save.txt").write_text("")  # F5 after a press, while paused
        original(seconds)

    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, operator=operator, sleep=sleep, start_paused=True)
    # the press became turn 1 before the save; the save is of the game after it
    assert game.checkpoints["manual_000001.state"] == 1
    records = read_trial(trial.path).records
    assert records[0].intervention.kind == "manual" and records[1].extra["operator"][0]["kind"] == "save"
    assert read_trial(trial.path).trial["assisted"] is True


# --------------------------------------------------------------------------
# replay
# --------------------------------------------------------------------------


def test_a_trial_with_manual_presses_and_commands_replays_exactly(tmp_path):
    batches = [[("press", "RIGHT RIGHT"), ("command", "warp 5"), ("press", "LEFT")], [("resume", "")]]
    _, game, model, trial, _ = play(tmp_path, [RIGHT, reply([{"button": "UP"}])], batches, budget=4, game=CheatGame(20))
    records = read_trial(trial.path).records
    assert [r.intervention.kind if r.intervention else None for r in records] == ["manual", "manual", None, None]
    assert records[1].extra["operator"][0]["text"] == "warp 5" and records[1].facts == {"x": 5}
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, 4)
    result = replay_trial(trial.path, CheatGame(20), scenario, idle_frames=0)
    assert result.reproduced, result.describe()
    assert result.turns_replayed == 4 and result.frames_checked == 4

    class OtherCheat(CheatGame):
        def operator_command(self, text):
            return super().operator_command("warp 6")

    diverged = replay_trial(trial.path, OtherCheat(20), scenario, idle_frames=0)
    assert not diverged.reproduced and diverged.divergence.turn == 2 and "warp 5" in diverged.divergence.field
    plain = replay_trial(trial.path, Recording(20), scenario, idle_frames=0)
    assert not plain.reproduced and "no operator_command" in plain.describe()


def test_a_changed_manual_press_is_found_by_replay(tmp_path):
    _, _, _, trial, _ = play(tmp_path, [RIGHT], [[("press", "RIGHT"), ("press", "RIGHT")], [("resume", "")]], budget=2)
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, 2)
    assert replay_trial(trial.path, CorridorGame(20), scenario, idle_frames=0).reproduced
    short = replay_trial(trial.path, CorridorGame(1), scenario, idle_frames=0)  # the second RIGHT is blocked there
    assert not short.reproduced and short.divergence.field.startswith("manual press 2 (RIGHT)")


def test_the_operator_cli_writes_the_queue(tmp_path, capsys):
    from harness.__main__ import main

    run_dir = tmp_path / "run"
    (run_dir / "trial_1" / "operator").mkdir(parents=True)
    (run_dir / "trial_2" / "operator").mkdir(parents=True)
    assert main(["operator", str(run_dir), "press", "A", "B"]) == 0
    assert main(["operator", str(run_dir / "trial_2"), "goals", "first goal", "second goal"]) == 0
    assert main(["operator", str(run_dir), "load", "turn_000004.state"]) == 0
    assert main(["operator", str(run_dir), "save", "before", "boss"]) == 0
    assert main(["operator", str(run_dir), "hint"]) == 2  # needs text
    got = read_commands(run_dir / "trial_2" / "operator")
    assert [(c.kind, c.text) for c in got] == [("press", "A B"), ("goals", "first goal\nsecond goal"),
                                              ("checkpoint_load", "turn_000004.state")]
    assert (run_dir / "trial_2" / "operator" / "save.txt").read_text() == "before boss"
    assert main(["operator", str(run_dir), "status"]) == 0 and "no status yet" in capsys.readouterr().out


def test_run_paused_starts_the_first_trial_paused(tmp_path, monkeypatch):
    from harness.__main__ import main
    from harness.core import loop
    from tests.test_runner import Game

    started = []
    real = loop.run_trial

    def spy(*a, **k):
        started.append(k.get("start_paused"))
        return real(*a, **{**k, "start_paused": False})

    monkeypatch.setattr("harness.core.runner.run_trial", spy)
    cfg = tmp_path / "c.toml"
    cfg.write_text(f'[run]\nrom_path = "unused.gba"\nruns_dir = "{tmp_path / "runs"}"\nscenario = "c1_walk"\ntrials = 2\nbase_seed = 7\n')
    assert main(["run", str(cfg), "--paused"], adapter_factory=lambda config: Game(5),
                model_factory=lambda c: ScriptedModel([RIGHT])) == 0
    assert started == [True, False]
