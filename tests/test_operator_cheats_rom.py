"""An operator command on the real game, end to end: the queue, the loop, the Gen 3 adapter's
``operator_command`` (WP2.10), the log, the model's next prompt and ``python -m harness replay``."""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.__main__ import main
from harness.core.operator import write_command
from harness.core.runlog import read_trial
from tests.test_loop import ScriptedModel
from tests.test_operator_rom import turn


class CommandAtTurnOne(ScriptedModel):
    def __init__(self, script, runs_dir: Path):
        super().__init__(script)
        self.runs_dir = runs_dir

    def complete(self, messages, *, seed, schema=None, max_tokens=None):
        if not self.calls:
            folder = next(self.runs_dir.glob("*/trial_1")) / "operator"
            write_command(folder, "pause")
            write_command(folder, "command", "give potion 2")
            write_command(folder, "command", "give nonsense")
            write_command(folder, "resume")
        return super().complete(messages, seed=seed, schema=schema, max_tokens=max_tokens)


@pytest.mark.rom
def test_a_real_operator_command_is_applied_logged_shown_and_replayed(tmp_path, rom_path, capsys):
    cfg = tmp_path / "cfg.toml"
    cfg.write_text(
        f'[run]\nrom_path = "{rom_path}"\nruns_dir = "{tmp_path / "runs"}"\nscenario = "s5"\ntrials = 1\n'
        'base_seed = 5\n[help]\npreset = "baseline"\n'
    )
    script = [turn([("LEFT", 1)]), turn([("START", 1)]), turn([("UP", 1), ("A", 1)]), turn([("B", 1)])]
    model = CommandAtTurnOne(script, tmp_path / "runs")
    assert main(["run", str(cfg), "--budget", "4"], model_factory=lambda c: model) == 0, capsys.readouterr().err
    trial_dir = next((tmp_path / "runs").glob("*/trial_1"))
    data = read_trial(trial_dir)
    ops = data.records[1].extra["operator"]
    done = next(o for o in ops if o["kind"] == "command" and not o.get("refused"))
    refused = next(o for o in ops if o.get("refused"))
    assert "Potion: 1 → 3 in the Items pocket." in " ".join(done["result"])
    assert "no item called NONSENSE" in refused["refused"]
    assert "Bag: ITEMS: Potion x1" in data.records[0].prompt and "Bag: ITEMS: Potion x3" in data.records[1].prompt
    assert "## Change made by a human\nA human changed the game with a testing tool." in data.records[1].prompt
    assert "POTION x3" in data.records[3].prompt          # the game's own bag screen, opened by the model
    assert data.trial["assisted"] is True and [e["kind"] for e in data.interventions] == ["command"]
    capsys.readouterr()
    assert main(["replay", str(trial_dir)]) == 0
    assert "Trial reproduces: 4 turns replayed" in capsys.readouterr().out
