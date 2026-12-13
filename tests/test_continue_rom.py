"""What ``continue_score.RamTap`` reads on the real game (WP5.11), and that it changes nothing: the floor switch of
Victory Road 1F pressed, its barrier crossed (fixture ``wp765/terra_vr1f_battle``: the boulder one push from it)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Choose, Press, WalkTo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import continue_from as cf  # noqa: E402
import continue_score as cs  # noqa: E402

STATE = ROOT / "tests" / "fixtures" / "wp765" / "terra_vr1f_battle.state"
TURNS = ([Choose("RUN")], [WalkTo(20, 14)], [Press(Button.DOWN)], [WalkTo(11, 14)], [Choose("RUN")], [WalkTo(13, 14)],
         [Press(Button.LEFT)], [Press(Button.RIGHT)])       # a wild battle cuts the first walk short
SWITCH = "VAR_MAP_SCENE_VICTORY_ROAD_1F"


def play(rom_path, tmp_path, tapped):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)
    tap = cs.RamTap()
    if tapped:
        tap.attach(adapter)
        tap("trial_start", {"operator_dir": str(tmp_path / "operator")})
    adapter.resume(STATE)
    seen = []
    for turn, actions in enumerate(TURNS, 1):
        adapter.observe()
        tap("turn_start", {"turn": turn})
        seen.append(adapter.act(actions, auto_advance_text=True).feedback)
        tap("turn_end", {"turn": turn})
    return seen, adapter


@pytest.mark.rom
def test_rom_the_tap_reads_the_switch_and_changes_nothing(rom_path, tmp_path):
    plain, a = play(rom_path, tmp_path, False)
    tapped, b = play(rom_path, tmp_path, True)
    assert tapped == plain
    for base, size in ((0x02000000, 0x40000), (0x03000000, 0x8000)):
        assert a.bridge.read_range(base, size) == b.bridge.read_range(base, size)
    rows = cs.read_rows(tmp_path)
    assert [r["turn"] for r in rows] == list(range(1, len(TURNS) + 1))
    assert rows[0]["readings"][0][3] == "battle"
    push = rows[2]
    assert push["pushes"] == [{"from": [20, 15], "to": [20, 16], "fell": False}]
    assert push["vars"][SWITCH] == 0 and push["vars_end"][SWITCH] == 100
    assert {tuple(t) for t in push["opened"]} == set(cs.SWITCHES[SWITCH][1])
    s = cs.score(rows, [{"turn": t, "mode": "overworld"} for t in range(1, len(TURNS) + 1)], "vr1f_open", 1)
    kinds = [e["kind"] for e in s["events"]]
    assert kinds.count("crossed") == 1 and kinds.index("switch") < kinds.index("crossed"), s["events"]


@pytest.mark.rom
def test_rom_the_replay_gives_the_detector_the_logs_fingerprints(rom_path):
    """Before WP7.76 a fingerprint held no boulders: the replayed turns get that form, the turns after T today's."""
    from harness.core.config import StuckConfig
    from harness.core.stuck import StuckDetector, _digest
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)
    prints = cf.Fingerprints(True, True)
    prints.attach(adapter)
    adapter.resume(STATE)
    adapter.act([Choose("RUN")], auto_advance_text=True)
    detector = StuckDetector(StuckConfig())
    prints.attach_detector(detector)
    assert "_repeats" in vars(detector)                     # WP8.59: the log's rule counts every return
    for turn in (1, 2):
        detector.observe(turn, adapter.fingerprint(), frozenset({"map:0"}), actions=["A"])
    old, new = prints.given[-1]
    assert "|o:" in new and "|o:" not in old
    assert "|c:" in new and "|c:" not in old
    prints.hand_over(detector)
    assert "_repeats" not in vars(detector)
    assert adapter.fingerprint() == new
    assert [d for d, _ in detector._window] == [_digest(new)] * 2 and detector._last_digest == _digest(new)
    assert [e[3] for e in detector._stretch] == [None, _digest(new)]
