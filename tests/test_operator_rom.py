"""The operator console on the real game (WP8.7): a burst of manual presses in the bedroom is logged
as one turn and ``python -m harness replay`` reproduces the trial exactly.

The stand-in model plays the operator: while it is asked for turn 1 it queues presses (which pause
the run at the next turn boundary) and then a resume, the way the watch window's F2 does.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.__main__ import main
from harness.core.operator import write_command
from harness.core.runlog import read_trial
from tests.test_loop import ScriptedModel

MANUAL = ["RIGHT", "RIGHT", "UP", "UP", "A", "B", "LEFT"]


def turn(actions):
    return json.dumps({"reasoning": "scripted", "actions": [{"button": b, "count": c} for b, c in actions]})


class OperatorAtTurnOne(ScriptedModel):
    def __init__(self, script, runs_dir: Path):
        super().__init__(script)
        self.runs_dir = runs_dir

    def complete(self, messages, *, seed, schema=None, max_tokens=None):
        if not self.calls:
            trial = next(self.runs_dir.glob("*/trial_1"))
            for button in MANUAL:
                write_command(trial / "operator", "press", button)
            write_command(trial / "operator", "resume")
        return super().complete(messages, seed=seed, schema=schema, max_tokens=max_tokens)


@pytest.mark.rom
def test_a_manual_burst_on_the_real_game_replays_identically(tmp_path, rom_path, capsys):
    cfg = tmp_path / "cfg.toml"
    cfg.write_text(
        f'[run]\nrom_path = "{rom_path}"\nruns_dir = "{tmp_path / "runs"}"\nscenario = "s1"\ntrials = 1\n'
        'base_seed = 5\ncheckpoint_interval = 2\n[help]\npreset = "baseline"\n'
    )
    model = OperatorAtTurnOne([turn([("DOWN", 1)]), turn([("LEFT", 2)]), turn([("UP", 1)])], tmp_path / "runs")
    assert main(["run", str(cfg), "--budget", "4"], model_factory=lambda c: model) == 0, capsys.readouterr().err
    trial_dir = next((tmp_path / "runs").glob("*/trial_1"))
    data = read_trial(trial_dir)
    kinds = [r.intervention.kind if r.intervention else None for r in data.records]
    assert kinds == [None, "manual", None, None] and len(model.calls) == 3
    manual = data.records[1]
    assert [p["button"] for p in manual.extra["manual"]] == MANUAL and manual.prompt == ""
    assert manual.frame == data.records[0].frame + data.records[0].extra["act_frames"]
    assert data.records[2].frame == manual.frame + manual.extra["act_frames"]
    assert any(p["act_details"] for p in manual.extra["manual"])  # the adapter's per-press diagnostics are kept
    assert data.records[1].facts != data.records[2].facts  # the presses moved the game
    assert "a human took the controls and pressed RIGHT x2, UP x2, A, B, LEFT" in data.records[2].prompt
    assert data.trial["assisted"] is True and data.trial["turns_played"] == 4
    capsys.readouterr()
    assert main(["replay", str(trial_dir)]) == 0
    out = capsys.readouterr().out
    assert "Trial reproduces: 4 turns replayed" in out and "4 frames all match" in out
