"""WP8.52: the P1 tooling (``tools/probe_matchups.py``) without a model: the arms' prompts, the sound-execution
rule, the one-sided sign test and the power simulation; and, on the real logs when they are here, the design's
example line at Misty, T5490, rebuilt from the log before that turn."""
from __future__ import annotations

import dataclasses
import glob
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import probe_matchups as pmu  # noqa: E402
import transcript_from_log as tl  # noqa: E402

from tests.test_matchup_record import ANCHOR, FACTS, LINE  # noqa: E402


def test_arm_b_is_arm_a_with_the_line_after_the_battle_rows(tmp_path):
    from tests.test_prompt import build, make_config, observation
    prompt = build(make_config(), tmp_path, observation=dataclasses.replace(observation(), facts_text=FACTS))
    heads = pmu.arm_heads({"prompt": prompt.text, "extra": {}}, {"line": LINE})
    assert heads["A"] in prompt.text
    assert heads["B"] == heads["A"].replace(ANCHOR + "\n", ANCHOR + "\n" + LINE + "\n", 1)
    record = ["Your last catch: in the Oddish battle 9 turns ago."]
    with_record = dataclasses.replace(observation(), facts_text=FACTS.replace(ANCHOR, ANCHOR + "\n" + record[0]))
    prompt = build(make_config(), tmp_path, observation=with_record)
    heads = pmu.arm_heads({"prompt": prompt.text, "extra": {"battle_record": {"lines": record, "shown": True}}},
                          {"line": LINE})
    assert f"{record[0]}\n{LINE}\nParty:" in heads["B"]
    with pytest.raises(ValueError):
        pmu.arm_heads({"prompt": "not a logged prompt", "extra": {}}, {"line": LINE})


def test_sound_execution():
    counts = {"WATER GUN": {"uses": 4, "weak": {"n": 4}}, "BUBBLE": {"uses": 2, "super": {"n": 2}}}
    assert pmu.sound("S", "BUBBLE", counts, ["TACKLE", "WATER GUN", "BUBBLE"])
    assert not pmu.sound("S", "TACKLE", counts, ["TACKLE", "WATER GUN", "BUBBLE"])
    assert pmu.sound("W", "TACKLE", counts, ["TACKLE", "WATER GUN"])
    assert not pmu.sound("W", "WATER GUN", counts, ["TACKLE", "WATER GUN"])
    assert not pmu.sound("W", "WITHDRAW", counts, ["TACKLE", "WATER GUN"])      # not a damaging move
    assert not pmu.sound("W", None, counts, ["TACKLE"])                         # nothing executed is never sound


def test_the_sign_test_and_the_simulation():
    assert pmu.one_sided_sign(0, 0) == 1.0
    assert pmu.one_sided_sign(5, 0) == pytest.approx(1 / 32)
    assert pmu.simulate(0.5, 60, sims=200) == pmu.simulate(0.5, 60, sims=200)     # seeded
    assert pmu.simulate(0.5, 60, effect=0.0, sims=200) < 0.2 < pmu.simulate(0.5, 60, effect=0.3, sims=200)


def test_the_dry_run_refuses_calls(tmp_path, capsys):
    assert pmu.main(["run", "--out", str(tmp_path)]) == 2


@pytest.mark.rom
def test_the_design_example_at_misty(rom_path):
    trial = glob.glob(str(ROOT / "runs" / "20261206-070609_*" / "trial_1"))
    if not trial:
        pytest.skip("the run's log is not here (runs/ is not committed)")
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.profiles import profile_for
    from harness.gen3.transcript import MoveTable, legal_moves
    bridge = MgbaBridge(rom_path)
    moves = MoveTable.from_rom(bridge, profile_for(bridge))
    book, _ = tl.transcript_prefix(Path(trial[0]), 5490, moves)
    rec = next(json.loads(line) for line in open(Path(trial[0]) / "turns.jsonl", encoding="utf-8")
               if json.loads(line)["turn"] == 5490)
    book.see(rec["facts"], 5490)
    line = book.matchup(rec["facts"], legal_moves(rec["facts"], None, moves), 5490)["line"]
    assert line == ("What the game said earlier after your Wartortle's moves hit Starmie, in menu order: TACKLE: no "
                    'use seen. WATER GUN: 4 uses; "It\'s not very effective…" after 4. BUBBLE: no use seen. '
                    "WITHDRAW: 1 use; no effect message.")
