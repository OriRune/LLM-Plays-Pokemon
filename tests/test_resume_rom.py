"""Saves and resumed runs on the real game (WP5.2): the FireRed adapter, a scripted stand-in model.

A source run plays S1 out of the house (``left_house`` is reached on its last turn) with the
knowledge base and commentary on, asking for a named save on the way through the operator's
``save.txt``. It is then resumed from the command line: turn numbers go on, the memory comes
along (or not, with ``--fresh-memory``), ``left_house`` never fires again, the exploration
memory is in the prompt, ``replay`` reproduces the resumed trial and the resumed run can be
resumed again. A second test shows the rolling ``latest.state`` changes nothing in the game.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from harness.__main__ import main
from harness.core.runlog import read_trial
from harness.core.saves import list_saves, read_checkpoint
from tests.test_loop import ScriptedModel

PATH_OUT = [("UP", 3), ("RIGHT", 4), ("UP", 4), ("LEFT", 1), ("DOWN", 3), ("LEFT", 3), ("LEFT", 5), ("DOWN", 4),
            ("A", 1), ("LEFT", 4), ("DOWN", 1)]


def turn(actions, **extra):
    return json.dumps({"reasoning": "scripted", "actions": [{"button": b, "count": c} for b, c in actions], **extra})


SOURCE_SCRIPT = [
    turn(PATH_OUT[0:1], goals=["Leave the house"], remember=[{"name": "stairs", "text": "The stairs are up and right."}],
         comment="Off we go."),
    turn(PATH_OUT[1:3]), turn(PATH_OUT[3:4]), turn(PATH_OUT[4:6]), turn(PATH_OUT[6:7]), turn(PATH_OUT[7:8]),
    turn(PATH_OUT[8:9]), turn(PATH_OUT[9:11]),
]


def write_config(tmp_path, rom_path) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "cfg.toml"
    cfg.write_text(
        f'[model]\nname = "source-model"\n'
        f'[run]\nrom_path = "{rom_path}"\nruns_dir = "{tmp_path / "runs"}"\nscenario = "s1"\ntrials = 1\n'
        'base_seed = 3\nmax_idle_frames = 0\ncheckpoint_interval = 3\n'
        '[help]\npreset = "full"\nnotes = false\nknowledge_base = true\nreflection = false\ncommentary = true\n'
    )
    return cfg


class SavingModel(ScriptedModel):
    """Asks for a named save (``operator/save.txt``) while it is asked for turn ``on``."""

    def __init__(self, script, runs_dir, on, name):
        super().__init__(script)
        self.runs_dir, self.on, self.name = runs_dir, on, name

    def complete(self, messages, *, seed, schema=None, max_tokens=None):
        if len(self.calls) + 1 == self.on:
            trial = next(p for p in self.runs_dir.glob("*/trial_1") if not (p / "trial.json").exists())
            (trial / "operator" / "save.txt").write_text(self.name)
        return super().complete(messages, seed=seed, schema=schema, max_tokens=max_tokens)


def section(prompt: str, title: str) -> str | None:
    m = re.search(rf"## {re.escape(title)}\n(.*?)(?:\n\n## |\Z)", prompt, re.S)
    return m.group(1) if m else None


def newest(runs: Path) -> Path:
    # by time written, then name: two runs started in the same second have the same time stamp in
    # their names, and the name alone then orders them by model name
    return max((p for p in runs.iterdir() if p.is_dir()), key=lambda p: (p.stat().st_mtime_ns, p.name))


@pytest.mark.rom
def test_a_real_run_is_saved_resumed_replayed_and_resumed_again(tmp_path, rom_path, capsys):
    cfg = write_config(tmp_path, rom_path)
    runs = tmp_path / "runs"
    model = SavingModel(SOURCE_SCRIPT, runs, 5, "upstairs-done")
    assert main(["run", str(cfg)], model_factory=lambda c: model) == 0, capsys.readouterr().err
    source = newest(runs)
    src = read_trial(source / "trial_1")
    assert src.trial["end_reason"] == "passed" and src.trial["milestones"] == {"left_house": 8}
    assert src.trial["assisted"] is False and [e["kind"] for e in src.interventions] == ["save"]
    cps = source / "trial_1" / "checkpoints"
    latest = read_checkpoint(cps / "latest.state")
    assert latest.turn == 8 and latest.intact() and latest.game["location"] == "Pallet Town"
    assert latest.game["milestones"] == ["left_house"] and latest.game["party"] is None  # no Pokémon yet
    saves = list_saves(tmp_path / "saves")
    assert [s["name"] for s in saves] == ["upstairs-done"] and saves[0]["turn"] == 5
    assert saves[0]["game"]["location"].startswith("Pallet Town")  # Red's house: the downstairs floor
    capsys.readouterr()

    # S1 passes on left_house, which the save has reached already: refused, nothing written
    before = sorted(runs.iterdir())
    assert main(["run", str(cfg), "--resume", str(source), "--scenario", "s1"], model_factory=lambda c: model) == 3
    assert "already has 'left_house'" in capsys.readouterr().err and sorted(runs.iterdir()) == before

    # resume with another model name: turns go on, the memory comes along, left_house never fires again
    walk = ScriptedModel([turn([("LEFT", 2)]), turn([("UP", 2)]), turn([("RIGHT", 3)]), turn([("DOWN", 1)])])
    code = main(["run", str(cfg), "--resume", str(source), "--budget", "4", "--model-name", "next-model"],
                model_factory=lambda c: walk)
    out = capsys.readouterr().out
    assert code == 0 and "the first turn is 9" in out and "knowledge base is carried over (1 goals, 1 entries)" in out
    first = newest(runs)
    data = read_trial(first / "trial_1")
    assert [r.turn for r in data.records] == [9, 10, 11, 12]
    assert data.records[0].extra["location"] == "Pallet Town" and data.records[0].frame == latest.frames
    assert all(r.milestones_new == [] for r in data.records) and data.trial["milestones"] == {}
    rf = data.trial["resumed_from"]
    assert rf["milestones_before"] == ["left_house"] and rf["model"] == "source-model" and rf["turn"] == 8
    assert rf["memory"] == "inherited" and rf["switches"]["knowledge_base"] is True
    prompt = data.records[0].prompt
    assert section(prompt, "Your goals") == "1. Leave the house  [written turn 1, while in Pallet Town - your house 2F]"  # the stamp came along
    assert "stairs" in prompt
    explored = section(prompt, "Explored so far")
    assert explored and explored.startswith("Pallet Town")
    assert "your house 2F" in explored  # places seen before the save: the exploration memory came along
    assert 'name = "next-model"' in (first / "config.toml").read_text()

    assert main(["replay", str(first / "trial_1")]) == 0
    assert "Trial reproduces: 4 turns replayed" in capsys.readouterr().out

    # the resumed run resumed again, from its rolling checkpoint
    again = ScriptedModel([turn([("UP", 1)])])
    assert main(["run", str(cfg), "--resume", str(first), "--budget", "2"], model_factory=lambda c: again) == 0
    second = newest(runs)
    d2 = read_trial(second / "trial_1")
    assert [r.turn for r in d2.records] == [13, 14]
    assert d2.trial["resumed_from"]["checkpoint"] == "turn_000012.state"  # a numbered one on a tie with latest
    assert d2.trial["resumed_from"]["resumed_from"]["run"] == source.name
    assert section(d2.records[0].prompt, "Your goals") == "1. Leave the house  [written turn 1, while in Pallet Town - your house 2F]"
    capsys.readouterr()
    assert main(["replay", str(second / "trial_1")]) == 0

    # a named save made during the source run, continued with fresh memory
    fresh = ScriptedModel([turn([("DOWN", 1)])])
    assert main(["run", str(cfg), "--resume", "upstairs-done", "--budget", "2", "--fresh-memory"],
                model_factory=lambda c: fresh) == 0
    d3 = read_trial(newest(runs) / "trial_1")
    assert [r.turn for r in d3.records] == [6, 7]
    p = d3.records[0].prompt
    assert section(p, "Your goals").startswith("(none) You have no goal now") and section(p, "Other things you know (names only)") == "(none)"
    assert d3.trial["resumed_from"]["save"] == "upstairs-done" and d3.trial["resumed_from"]["memory"] == "fresh"
    capsys.readouterr()
    assert main(["saves", str(cfg)]) == 0
    assert "upstairs-done" in capsys.readouterr().out


@pytest.mark.rom
def test_the_rolling_checkpoint_changes_nothing_in_the_game(tmp_path, rom_path):
    from harness.core.config import load_config
    from harness.core.interfaces import Scenario  # noqa: F401
    from harness.core.loop import run_trial
    from harness.core.runlog import RunLog
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.scenarios import find_scenario

    results = {}
    for rolling in (True, False):
        cfg = write_config(tmp_path / str(rolling), rom_path)
        config = load_config(cfg)
        adapter = Gen3Adapter(MgbaBridge(config.run.rom_path))
        trial = RunLog(config).trial(1, seed=4, idle_frames=37)
        run_trial(config, adapter, ScriptedModel(SOURCE_SCRIPT), trial, find_scenario("S1"), seed=4, idle_frames=37,
                  rolling_checkpoint=rolling)
        recs = [{k: v for k, v in r.to_json().items() if k not in ("time", "latency_s")} for r in read_trial(trial.path).records]
        frames = [p.read_bytes() for p in sorted(trial.frames_dir.iterdir())]
        results[rolling] = (recs, frames, adapter.bridge.state_bytes(), (trial.checkpoints_dir / "latest.state").exists())
    assert results[True][3] and not results[False][3]
    assert results[True][0] == results[False][0]
    assert results[True][1] == results[False][1]
    assert results[True][2] == results[False][2]
