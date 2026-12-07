"""Saves and resumed runs (WP5.2) against a fake game: the rolling checkpoint, the operator's
save.txt, named saves, ``--resume`` with inherited or fresh memory, replay and the summary
of a resumed trial, and the watch window's F5. No ROM, no emulator, no server.

The same things on the real game are in ``test_resume_rom.py``.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from harness.__main__ import main
from harness.core.config import parse_config
from harness.core.interfaces import Scenario
from harness.core.loop import ResumeFrom, run_trial
from harness.core.runlog import RunLog, read_trial
from harness.core.runner import (
    ScenarioError,
    format_compare,
    format_report,
    replay_trial,
    resume_inputs,
    resume_run,
    run_scenario,
    summarise,
)
from harness.core.saves import (
    SaveError,
    list_saves,
    newest_checkpoint,
    read_checkpoint,
    resolve_source,
    write_save,
)
from tests.test_loop import RIGHT, ScriptedModel, reply
from tests.test_runner import STAY, Game


class SaveGame(Game):
    """The corridor with checkpoints in files, an adapter sidecar holding its own memory (the
    tiles visited), ``resume`` and ``save_info``, like the real adapter."""

    def __init__(self, length=5):
        super().__init__(length)
        self.visited: set[int] = set()
        self.at_start: list[str] = []

    def act(self, presses, *, auto_advance_text=False):
        before = list(self.reached)
        result = super().act(presses, auto_advance_text=auto_advance_text)
        if "reached_end" in self.at_start and "reached_end" in self.reached and "reached_end" not in before:
            self.reached.remove("reached_end")  # latched at the start: never reported again
        self.visited.add(self.x)
        return result

    def start(self, scenario, idle_frames):
        super().start(scenario, idle_frames)
        self.visited, self.at_start = {0}, []

    def save_checkpoint(self, path):
        Path(path).write_text(json.dumps({"x": self.x}))
        Path(str(path) + ".adapter.json").write_text(json.dumps(
            {"at_start": self.at_start, "reached": self.reached, "visited": sorted(self.visited)}))

    def load_checkpoint(self, path):
        self.loaded.append(Path(path).name)
        self.x = json.loads(Path(path).read_text())["x"]
        side = json.loads(Path(str(path) + ".adapter.json").read_text())
        self.at_start, self.reached = list(side["at_start"]), list(side["reached"])
        self.visited |= set(side["visited"])

    def resume(self, path, *, keep_memory=True):
        self.visited = set()
        self.load_checkpoint(path)
        if not keep_memory:
            self.visited = set()
        before = self.at_start + [m for m in self.reached if m not in self.at_start]
        self.at_start, self.reached = before, []
        return before

    def observe(self):
        obs = super().observe()
        from dataclasses import replace
        return replace(obs, explored_text=f"visited: {sorted(self.visited)}")

    def save_info(self):
        return {"location": f"Corridor x={self.x}", "party": "Hero Lv 1", "milestones": self.at_start + self.reached}


def kb_reply(actions=("RIGHT",), goals=None, remember=None):
    body = {"reasoning": "go", "actions": [{"button": b} for b in actions]}
    if goals is not None:
        body["goals"] = goals
    if remember is not None:
        body["remember"] = remember
    return json.dumps(body)


FIRST = kb_reply(goals=["reach the end"], remember=[{"name": "corridor", "text": "RIGHT moves me along."}])


class Factory:
    def __init__(self, cls=SaveGame, length=5):
        self.games: list[SaveGame] = []
        self.cls, self.length = cls, length

    def __call__(self):
        game = self.cls(self.length)
        self.games.append(game)
        return game


def config_for(tmp_path, *, kb=True, notes=False, **run):
    help_ = {"notes": notes, "knowledge_base": kb, "reflection": False}
    values = {"runs_dir": str(tmp_path / "runs"), "scenario": "c1_walk", "trials": 1, "base_seed": 100,
              "checkpoint_interval": 2, **run}
    return parse_config({"run": values, "help": help_}, base_dir=tmp_path)


def source_run(tmp_path, script=(FIRST, STAY, RIGHT, STAY), *, kb=True, notes=False, budget=4, length=9):
    """A finished run of the corridor that did not reach the end in ``budget`` turns."""
    factory = Factory(length=length)
    outcome = run_scenario(config_for(tmp_path, kb=kb, notes=notes), factory, ScriptedModel(list(script)),
                           budget_turns=budget, check_model=False)
    return outcome.run_dir, factory


def resume(tmp_path, source, script=(STAY,), *, kb=True, notes=False, fresh=False, scenario=None, budget=3,
           length=9, runs="runs2"):
    factory = Factory(length=length)
    model = ScriptedModel(list(script))
    config = config_for(tmp_path, kb=kb, notes=notes, runs_dir=str(tmp_path / runs))
    lines: list[str] = []
    cp = resolve_source(source, config.run.saves_dir)
    outcome = resume_run(config, factory, model, cp, fresh_memory=fresh, scenario_name=scenario, budget_turns=budget,
                         report=lines.append, check_model=False)
    return outcome, factory, model, lines


# --------------------------------------------------------------------------
# The rolling checkpoint
# --------------------------------------------------------------------------


def test_latest_is_rewritten_at_the_end_of_every_turn_and_is_whole(tmp_path):
    run_dir, _ = source_run(tmp_path)
    cps = run_dir / "trial_1" / "checkpoints"
    latest = read_checkpoint(cps / "latest.state")
    assert latest.turn == 4 and latest.intact() and latest.kind == "latest"
    assert latest.loop["game"]["location"] == "Corridor x=2"  # the adapter's save_info, read after the last act
    assert (cps / "latest.state.adapter.json").exists() and (cps / "latest.state.knowledge.json").exists()
    assert not [p for p in cps.iterdir() if p.name.startswith(".")]  # no temporary files left behind
    assert json.loads((cps / "latest.state").read_text()) == {"x": 2}


def test_the_rolling_checkpoint_changes_nothing_in_the_trial(tmp_path):
    def play(where, rolling):
        config = config_for(tmp_path / where)
        game = SaveGame(9)
        trial = RunLog(config).trial(1, seed=11, idle_frames=30)
        scenario = Scenario("c", "c", tmp_path / "none.state", None, 6)
        run_trial(config, game, ScriptedModel([FIRST, STAY, RIGHT]), trial, scenario, seed=11, idle_frames=30,
                  rolling_checkpoint=rolling)
        recs = read_trial(trial.path).records
        return [{k: v for k, v in r.to_json().items() if k != "time"} for r in recs], game.x, trial

    with_it, x1, t1 = play("a", True)
    without, x2, t2 = play("b", False)
    assert with_it == without and x1 == x2
    assert (t1.checkpoints_dir / "latest.state").exists() and not (t2.checkpoints_dir / "latest.state").exists()


def test_a_damaged_latest_is_passed_over_and_ties_prefer_a_numbered_checkpoint(tmp_path):
    run_dir, _ = source_run(tmp_path)
    trial = run_dir / "trial_1"
    best = newest_checkpoint(trial)
    assert best.turn == 4 and best.state.name == "turn_000004.state"  # same turn as latest: the numbered one
    (trial / "checkpoints" / "turn_000004.state").unlink()
    assert newest_checkpoint(trial).state.name == "latest.state"
    (trial / "checkpoints" / "latest.state").write_text(json.dumps({"x": 7}))  # a kill mid-write
    best = newest_checkpoint(trial)
    assert best.state.name == "turn_000002.state" and "passed over" in best.notes[0]


# --------------------------------------------------------------------------
# The operator's save.txt
# --------------------------------------------------------------------------


class SavingModel(ScriptedModel):
    """Writes ``operator/save.txt`` (with ``text``) while it is asked for turn ``on``."""

    def __init__(self, script, operator_dir, on, text):
        super().__init__(script)
        self.operator_dir, self.on, self.text = operator_dir, on, text

    def complete(self, messages, *, seed, schema=None, max_tokens=None):
        if len(self.calls) + 1 == self.on:
            (self.operator_dir / "save.txt").write_text(self.text)
        return super().complete(messages, seed=seed, schema=schema, max_tokens=max_tokens)


def test_save_txt_writes_a_manual_checkpoint_and_a_named_save_and_does_not_assist(tmp_path):
    config = config_for(tmp_path)
    trial = RunLog(config).trial(1, seed=11, idle_frames=0)
    (trial.path / "config.toml").exists()
    events = []
    model = SavingModel([FIRST, RIGHT], trial.path / "operator", 2, "before the end\n")
    game = SaveGame(9)
    run_trial(config, game, model, trial, Scenario("c", "c", tmp_path / "x.state", None, 4), seed=11, idle_frames=0,
              observer=lambda n, d: events.append((n, d)))
    assert not (trial.path / "operator" / "save.txt").exists()
    data = read_trial(trial.path)
    assert data.trial["assisted"] is False and data.trial["intervention_count"] == 0
    assert data.interventions[0]["kind"] == "save" and data.interventions[0]["turn"] == 2
    info = data.records[1].extra["operator_save"]
    assert info["file"] == "manual_000002.state" and info["error"] is not None  # "before the end" is not a usable name
    assert (trial.checkpoints_dir / "manual_000002.state").exists()
    manual = [d for n, d in events if n == "checkpoint" and d["reason"] == "manual"]
    assert manual == [{"turn": 2, "file": "manual_000002.state", "reason": "manual", "save_name": "before the end",
                       "error": info["error"]}]
    names = [n for n, _ in events]
    assert names.index("checkpoint") < names.index("turn_end", names.index("turn_start") + 1 + names[names.index("turn_start") + 1:].index("turn_start"))
    assert {d["reason"] for n, d in events if n == "checkpoint"} == {"manual", "interval"}


def test_save_txt_with_a_name_makes_a_named_save(tmp_path):
    config = config_for(tmp_path)
    run = RunLog(config)
    trial = run.trial(1, seed=11, idle_frames=0)
    model = SavingModel([FIRST, RIGHT], trial.path / "operator", 3, "mid_corridor")
    run_trial(config, SaveGame(9), model, trial, Scenario("c", "c", tmp_path / "x.state", None, 4), seed=11, idle_frames=0)
    saves = list_saves(config.run.saves_dir)
    assert config.run.saves_dir == tmp_path / "saves"  # beside the runs folder
    assert [s["name"] for s in saves] == ["mid_corridor"] and saves[0]["turn"] == 3
    assert saves[0]["game"]["location"] == "Corridor x=3" and saves[0]["source"]["trial"] == "trial_1"
    assert saves[0]["source"]["run"] == run.path.name
    folder = Path(saves[0]["path"])
    assert sorted(p.name for p in folder.iterdir()) == [
        "checkpoint.state", "checkpoint.state.adapter.json", "checkpoint.state.knowledge.json",
        "checkpoint.state.loop.json", "checkpoint.state.recap.json", "save.json"]


# --------------------------------------------------------------------------
# Resuming
# --------------------------------------------------------------------------


def test_resume_continues_the_turn_numbers_with_the_memory_of_the_source(tmp_path):
    run_dir, _ = source_run(tmp_path)
    outcome, factory, model, lines = resume(tmp_path, run_dir / "trial_1", script=[RIGHT])
    trial = outcome.run_dir / "trial_1"
    data = read_trial(trial)
    assert [r.turn for r in data.records] == [5, 6, 7]
    saved = read_checkpoint(run_dir / "trial_1" / "checkpoints" / "turn_000004.state")
    assert data.records[0].facts == {"x": 2} and data.records[0].frame == saved.frames > 0  # frames go on from the save
    first_prompt = model.calls[0]["messages"]
    text = json.dumps(first_prompt)
    assert "1. reach the end" in text and "names only)\\n- corridor" in text
    assert "visited: [0, 1, 2]" in data.records[0].extra["explored_text"]  # the adapter's own memory came along
    assert sorted(p.name for p in (trial / "start").iterdir()) == [
        "checkpoint.state", "checkpoint.state.adapter.json", "checkpoint.state.knowledge.json",
        "checkpoint.state.loop.json", "checkpoint.state.recap.json", "source.json"]
    info = json.loads((outcome.run_dir / "run.json").read_text())
    rf = info["resumed_from"]
    assert rf["turn"] == 4 and rf["run"] == run_dir.name and rf["trial"] == "trial_1" and rf["memory"] == "inherited"
    assert rf["model"] == "qwen3.8-flash-next" and rf["preset"] == "baseline" and rf["switches"]["knowledge_base"] is True
    assert rf["memory_carried"] == {"knowledge": True, "notes": False, "exploration": True}
    assert info["scenario"]["name"] == "resume" and info["scenario"]["pass_milestone"] is None
    assert json.loads((trial / "trial.json").read_text())["resumed_from"] == rf
    assert any("the knowledge base is carried over (1 goals, 1 entries)" in line for line in lines)
    assert any("the first turn is 5" in line for line in lines)
    row = outcome.summary["trials"][0]
    assert row["first_turn"] == 5 and row["turns"] == 3 and row["outcome"] == "completed"
    assert outcome.summary["aggregate"]["passes"]["applicable"] is False
    report = format_report(outcome.summary)
    assert "Resumed    from " + run_dir.name + "/trial_1, turn 4, model qwen3.8-flash-next, so the first turn is 5; memory inherited" in report
    assert "resume (resumed t4)" in format_compare([outcome.summary, summarise(run_dir)])


def test_milestones_reached_before_the_save_never_fire_again(tmp_path):
    run_dir, _ = source_run(tmp_path, script=[RIGHT], budget=5, length=5)  # reaches the end on turn 5: passed
    assert json.loads((run_dir / "trial_1" / "trial.json").read_text())["milestones"] == {"reached_end": 5}
    outcome, factory, _, _ = resume(tmp_path, run_dir, script=[reply([{"button": "LEFT"}]), RIGHT], length=5)
    data = read_trial(outcome.run_dir / "trial_1")
    assert [r.turn for r in data.records] == [6, 7, 8]
    assert all(r.milestones_new == [] for r in data.records)
    assert data.trial["milestones"] == {} and data.trial["resumed_from"]["milestones_before"] == ["reached_end"]
    with pytest.raises(ScenarioError, match="already has 'reached_end'"):
        resume(tmp_path, run_dir, scenario="c1_walk", length=5, runs="runs3")
    assert not (tmp_path / "runs3").exists()  # refused before anything was written


def test_resume_with_a_scenario_uses_its_pass_milestone_and_counts_turns_from_the_save(tmp_path):
    run_dir, _ = source_run(tmp_path, budget=4, length=5)  # at x=2 after 4 turns
    outcome, _, _, _ = resume(tmp_path, run_dir, script=[RIGHT], scenario="c1", budget=None, length=5)
    data = read_trial(outcome.run_dir / "trial_1")
    assert [r.turn for r in data.records] == [5, 6, 7] and data.trial["end_reason"] == "passed"
    assert data.trial["milestones"] == {"reached_end": 7}
    agg = outcome.summary["aggregate"]
    assert agg["passes"] == {"applicable": True, "passed": 1, "counted": 1, "rate": 1.0}
    assert agg["turns_to_pass"]["median"] == 3  # turns played after the save, not the turn number
    assert json.loads((outcome.run_dir / "run.json").read_text())["scenario"]["budget_turns"] == 8


def test_a_resumed_trial_keeps_what_the_stuck_detector_had_met_unless_memory_is_fresh(tmp_path):
    run_dir, _ = source_run(tmp_path)
    kept, _, _, _ = resume(tmp_path, run_dir, script=[STAY])
    fresh, _, _, _ = resume(tmp_path, run_dir, script=[STAY], fresh=True, runs="runs_fresh")
    first_kept = read_trial(kept.run_dir / "trial_1").records[0].extra["stuck"]
    first_fresh = read_trial(fresh.run_dir / "trial_1").records[0].extra["stuck"]
    assert first_kept["progress"] is False and first_kept["new_tokens"] == []   # the place was met before the save
    assert first_fresh["progress"] is True and first_fresh["new_tokens"]        # a fresh detector meets it anew


def test_fresh_memory_starts_empty(tmp_path):
    run_dir, _ = source_run(tmp_path)
    outcome, factory, model, lines = resume(tmp_path, run_dir, fresh=True)
    trial = outcome.run_dir / "trial_1"
    assert not (trial / "knowledge.json").exists()
    assert "reach the end" not in json.dumps(model.calls[0]["messages"])
    data = read_trial(trial)
    assert data.records[0].extra["explored_text"] == "visited: []"
    rf = data.trial["resumed_from"]
    assert rf["memory"] == "fresh" and rf["memory_carried"] == {"knowledge": False, "notes": False, "exploration": False}
    assert any("fresh (--fresh-memory)" in line for line in lines)


def test_replay_reproduces_a_resumed_trial_and_a_resumed_run_can_be_resumed_again(tmp_path):
    run_dir, _ = source_run(tmp_path)
    first, _, _, _ = resume(tmp_path, run_dir, script=[RIGHT, STAY])
    trial = first.run_dir / "trial_1"
    resume_from = resume_inputs(trial)
    frames = read_checkpoint(run_dir / "trial_1" / "checkpoints" / "turn_000004.state").frames
    assert resume_from == ResumeFrom(trial / "start" / "checkpoint.state", 4, frames, True)
    result = replay_trial(trial, SaveGame(9), Scenario("resume", "", resume_from.checkpoint, None, 0), idle_frames=0,
                          resume=resume_from)
    assert result.reproduced, result.describe()
    assert result.turns_replayed == 3

    second, _, _, lines = resume(tmp_path, first.run_dir, script=[RIGHT], runs="runs3")
    data = read_trial(second.run_dir / "trial_1")
    assert [r.turn for r in data.records] == [8, 9, 10]
    rf = data.trial["resumed_from"]
    assert rf["run"] == first.run_dir.name and rf["checkpoint"] == "latest.state"
    assert rf["resumed_from"]["run"] == run_dir.name  # the chain back to the first run
    assert "reach the end" in json.dumps(read_trial(second.run_dir / "trial_1").records[0].prompt)


def test_the_resumed_run_stands_alone_when_the_source_is_deleted(tmp_path):
    import shutil

    run_dir, _ = source_run(tmp_path)
    first, _, _, _ = resume(tmp_path, run_dir, script=[RIGHT])
    shutil.rmtree(run_dir)
    trial = first.run_dir / "trial_1"
    resume_from = resume_inputs(trial)
    result = replay_trial(trial, SaveGame(9), Scenario("resume", "", resume_from.checkpoint, None, 0), idle_frames=0,
                          resume=resume_from)
    assert result.reproduced, result.describe()


def test_memory_of_the_other_kind_starts_empty_with_a_plain_line(tmp_path):
    notes_reply = json.dumps({"reasoning": "go", "actions": [{"button": "RIGHT"}], "note": "RIGHT walks on."})
    run_dir, _ = source_run(tmp_path, script=[notes_reply, STAY], kb=False, notes=True)
    assert (run_dir / "trial_1" / "checkpoints" / "latest.state.notes.md").exists()
    outcome, _, model, lines = resume(tmp_path, run_dir, kb=True, notes=False)
    assert any("the save holds notes, not a knowledge base" in line for line in lines)
    assert not (outcome.run_dir / "trial_1" / "knowledge.json").exists()

    outcome, _, model, lines = resume(tmp_path, run_dir, kb=False, notes=True, runs="runs3")
    assert any("1 notes are carried over" in line for line in lines)
    assert "RIGHT walks on." in json.dumps(model.calls[0]["messages"])


def test_an_old_checkpoint_without_a_notes_copy_takes_the_trials_notes_up_to_its_turn(tmp_path):
    notes = [json.dumps({"reasoning": "go", "actions": [{"button": "RIGHT"}], "note": f"note {i}"}) for i in range(1, 5)]
    run_dir, _ = source_run(tmp_path, script=notes, kb=False, notes=True)
    cps = run_dir / "trial_1" / "checkpoints"
    for p in cps.glob("*.notes.md"):
        p.unlink()  # as written before checkpoints kept a copy
    outcome, _, model, lines = resume(tmp_path, cps / "turn_000002.state", kb=False, notes=True)
    assert any("stamped at or before turn 2 were taken" in line for line in lines)
    text = json.dumps(model.calls[0]["messages"])
    assert "note 2" in text and "note 3" not in text


def test_an_old_checkpoint_without_exploration_or_digest_still_resumes(tmp_path):
    run_dir, _ = source_run(tmp_path)
    cp = run_dir / "trial_1" / "checkpoints" / "turn_000004.state"
    loop = json.loads(cp.with_name(cp.name + ".loop.json").read_text())
    for key in ("state_sha1", "game"):
        loop.pop(key)
    loop["stuck"]["version"] = 1
    cp.with_name(cp.name + ".loop.json").write_text(json.dumps(loop))
    outcome, _, _, _ = resume(tmp_path, cp)
    assert [r.turn for r in read_trial(outcome.run_dir / "trial_1").records] == [5, 6, 7]


# --------------------------------------------------------------------------
# Named saves and the command line
# --------------------------------------------------------------------------


def write_cli_config(tmp_path, help_="knowledge_base = true\nreflection = false\nnotes = false"):
    path = tmp_path / "cfg.toml"
    path.write_text(f'[run]\nrom_path = "unused.gba"\nruns_dir = "runs"\nscenario = "c1_walk"\ntrials = 1\n'
                    f'base_seed = 100\ncheckpoint_interval = 2\n[help]\n{help_}\n')
    return path


def cli(args, model, games=None, capsys=None):
    def factory(config):
        game = SaveGame(9)
        if games is not None:
            games.append(game)
        return game

    code = main([str(a) for a in args], adapter_factory=factory, model_factory=lambda cfg: model)
    out, err = capsys.readouterr() if capsys else ("", "")
    return code, out, err


def test_save_and_saves_commands_and_resume_from_a_named_save(tmp_path, capsys):
    cfg = write_cli_config(tmp_path)
    code, out, err = cli(["run", cfg, "--budget", "4"], ScriptedModel([FIRST, STAY, RIGHT, STAY]), capsys=capsys)
    assert code == 0, err
    run_dir = next(p for p in (tmp_path / "runs").iterdir() if p.is_dir())
    code, out, err = cli(["save", run_dir, "corridor-2", "--config", cfg], None, capsys=capsys)
    assert code == 0, err
    assert "Saved 'corridor-2'" in out and "Corridor x=2, Hero Lv 1" in out
    code, out, err = cli(["save", run_dir / "trial_1", "corridor-2", "--config", cfg], None, capsys=capsys)
    assert code == 2 and "already exists" in err and "--force" in err
    code, out, err = cli(["save", run_dir / "trial_1" / "checkpoints" / "turn_000002.state", "corridor-2", "--config",
                          cfg, "--force"], None, capsys=capsys)
    assert code == 0, err
    assert list_saves(tmp_path / "saves")[0]["turn"] == 2
    code, out, err = cli(["saves", cfg], None, capsys=capsys)
    assert code == 0 and "corridor-2" in out and "Corridor x=1" in out and out.splitlines()[0].split() == [
        "name", "turn", "location", "party", "model", "date"]

    code, out, err = cli(["run", cfg, "--resume", "corridor-2", "--budget", "2", "-v", "--model-name", "other"],
                         ScriptedModel([RIGHT]), capsys=capsys)
    assert code == 0, err
    assert "Resuming from save 'corridor-2'" in out and "[t1 #3]" in out and "[t1 #4]" in out
    resumed = sorted(p for p in (tmp_path / "runs").iterdir() if p.is_dir() and "_resume_" in p.name)[-1]
    rf = json.loads((resumed / "run.json").read_text())["resumed_from"]
    assert rf["save"] == "corridor-2" and rf["turn"] == 2 and rf["model"] == "qwen3.8-flash-next"
    assert 'name = "other"' in (resumed / "config.toml").read_text()
    code, out, err = cli(["replay", resumed / "trial_1"], None, capsys=capsys)
    assert code == 0 and "Trial reproduces: 2 turns replayed" in out
    code, out, err = cli(["summary", resumed], None, capsys=capsys)
    assert code == 0 and "Resumed    from save 'corridor-2'" in out
    code, out, err = cli(["compare", resumed, run_dir], None, capsys=capsys)
    assert code == 0 and "(resumed t2)" in out


def test_command_line_mistakes(tmp_path, capsys):
    cfg = write_cli_config(tmp_path)
    code, _, err = cli(["run", cfg, "--fresh-memory"], ScriptedModel([RIGHT]), capsys=capsys)
    assert code == 2 and "--fresh-memory needs --resume" in err
    code, _, err = cli(["run", cfg, "--resume", "nothing-here"], ScriptedModel([RIGHT]), capsys=capsys)
    assert code == 2 and "no save of that name" in err
    code, _, err = cli(["run", cfg, "--resume", "x", "--trials", "3"], ScriptedModel([RIGHT]), capsys=capsys)
    assert code == 2 and "one trial" in err
    code, out, _ = cli(["saves", cfg], None, capsys=capsys)
    assert code == 0 and "No saves in" in out
    with pytest.raises(SaveError, match="not a usable save name"):
        write_save(read_checkpoint(_any_checkpoint(tmp_path)), tmp_path / "saves", "../escape")


def _any_checkpoint(tmp_path):
    run_dir, _ = source_run(tmp_path / "src")
    return run_dir / "trial_1" / "checkpoints" / "turn_000002.state"


def test_a_file_that_is_not_a_checkpoint_is_refused(tmp_path):
    state = tmp_path / "plain.state"
    state.write_text("x")
    with pytest.raises(SaveError, match="not a checkpoint of a trial"):
        resolve_source(state, tmp_path / "saves")


# --------------------------------------------------------------------------
# The viewer and the watch window
# --------------------------------------------------------------------------


def test_the_viewer_shows_a_resumed_trial_from_its_first_turn_with_the_carried_memory(tmp_path):
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    pytest.importorskip("pygame")
    from harness.live.viewer import TrialView

    run_dir, _ = source_run(tmp_path)
    outcome, _, _, _ = resume(tmp_path, run_dir, script=[RIGHT])
    view = TrialView(outcome.run_dir / "trial_1")
    assert view.turn_numbers == [5, 6, 7] and view.budget == 7
    state = view.state_at(0)
    assert state.turn == 5 and state.goals == ["reach the end"]
    assert state.knowledge["entries"] == [{"name": "corridor", "text": "RIGHT moves me along."}]
    assert view.index_of_turn(6) == 1


def test_the_watch_window_asks_for_a_save_with_f5_and_shows_when_it_is_done(tmp_path):
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    pygame = pytest.importorskip("pygame")
    from harness.live.render import HELP_LINES
    from harness.live.window import BAR_TEXTS, LiveWindow

    window = LiveWindow(lambda kind, payload: None)
    operator = tmp_path / "operator"
    operator.mkdir()
    window.handle_key(pygame.K_F5)
    assert window.state.status_line(0.0).endswith("nothing to save: no trial is running")
    window.state.apply("trial_start", {"trial": 1, "budget_turns": 10, "first_turn": 201, "operator_dir": str(operator)}, now=1.0)
    assert window.state.budget == 210 and window.state.turn == 200
    window.handle_key(pygame.K_F5)
    assert (operator / "save.txt").read_text() == ""
    assert window.state.status_line(2.0) == "starting the trial  ·  save requested"
    window.state.apply("checkpoint", {"turn": 203, "file": "manual_000203.state", "reason": "manual",
                                      "save_name": None, "error": None}, now=5.0)
    assert window.state.status_line(6.0).endswith("saved at turn 203 (manual_000203.state)")
    assert "saved" not in window.state.status_line(30.0)  # it fades after a while
    assert any("F5" in line for line in HELP_LINES) and all("F5" in bar for bar in BAR_TEXTS)
