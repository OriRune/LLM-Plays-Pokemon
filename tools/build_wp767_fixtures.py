"""Build ``tests/fixtures/wp767/`` (WP7.67: five faults of the exploration memory and walking texts).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp767_fixtures.py

From the Dec 9, 2026 runs (read only): ``runs/20261209-091820_gpt-6-luna_resume_full`` (LUNA) and
``runs/20261209-091820_Qwen4-35B-A3B-UD-Q4_K_M_resume_full`` (QWEN). Each fixture is a checkpoint, played on with the
actions the run logged (``executed`` of each turn, auto-advancing text and walking around as the run did) and saved
by ``save_checkpoint``; each adapter sidecar is kept without ``transcript``, ``clues``, ``events`` and ``learned``
(as ``tests/fixtures/wp766/``). Battles may go another way than in the run (a resume adds no idle frames); the
positions the tests need were checked after each build.

* ``luna_tower6f``: LUNA ``turn_013100`` (a trainer battle in Pokémon Tower 6F) and turns 13101 to 13105: free at
  (5,14), the Rare Candy taken; the run's next turn walked to the stairs (11,16) into the ghost's scene.
* ``luna_dark_b1f``: LUNA ``event_012488_stall`` and turns 12488 to 12496: Rock Tunnel B1F (dark, no Flash) at
  (1,16), two tiles west of (3,16), which the player stood on in turn 12495.
* ``luna_b1f_12619``: LUNA ``event_012614_stall`` and turns 12614 to 12619: Rock Tunnel B1F at (15,12), where the
  run's goal "Go to (40,27) in Rock Tunnel - 1F" read B1F's (40,27).
* ``qwen_route24_9200``: QWEN ``turn_009200`` as it is: Route 24, with Route 25's item ball (26,2) in the memory.
* ``qwen_vermilion_9870``: QWEN ``turn_009850`` and turns 9850 to 9870: Vermilion City (east part) at (47,19), HM01
  held, the small tree (19,24) checked earlier.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_RUNS = ROOT / "runs" if (ROOT / "runs").is_dir() else ROOT.parents[2] / "runs"     # a worktree has no runs/
LUNA = _RUNS / "20261209-091820_gpt-6-luna_resume_full" / "trial_1"
QWEN = _RUNS / "20261209-091820_Qwen4-35B-A3B-UD-Q4_K_M_resume_full" / "trial_1"
OUT = ROOT / "tests" / "fixtures" / "wp767"
DROP = ("transcript", "clues", "events", "learned")

FIXTURES = (
    ("luna_tower6f", LUNA, "turn_013100", 13101, 13105),
    ("luna_dark_b1f", LUNA, "event_012488_stall", 12488, 12496),
    ("luna_b1f_12619", LUNA, "event_012614_stall", 12614, 12619),
    ("qwen_route24_9200", QWEN, "turn_009200", 0, -1),
    ("qwen_vermilion_9870", QWEN, "turn_009850", 9850, 9870),
)


def trim(state: Path) -> None:
    side = Path(str(state) + ".adapter.json")
    data = json.loads(side.read_text(encoding="utf-8"))
    for k in DROP:
        data.pop(k, None)
    side.write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")


def logged(trial: Path, first: int, last: int) -> list[list]:
    out = {}
    with open(trial / "turns.jsonl", encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if first <= r["turn"] <= last and r.get("executed"):
                out[r["turn"]] = [{"button": e, "count": 1} if isinstance(e, str) else e for e in r["executed"]]
    return [out[t] for t in sorted(out)]


def main() -> None:
    import os

    from harness.core.interfaces import WalkAround
    from harness.core.reply import action_from_json
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter

    bridge = MgbaBridge(os.environ["POKEMON_ROM"])
    OUT.mkdir(parents=True, exist_ok=True)
    for name, trial, source, first, last in FIXTURES:
        src = trial / "checkpoints" / f"{source}.state"
        dst = OUT / f"{name}.state"
        if last < first:
            shutil.copyfile(src, dst)
            shutil.copyfile(Path(str(src) + ".adapter.json"), Path(str(dst) + ".adapter.json"))
        else:
            a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
            a.resume(src)
            a.observe()
            for items in logged(trial, first, last):
                a.act([action_from_json(i, "actions") for i in items], auto_advance_text=True,
                      walk_around=WalkAround())
                a.observe()
            a.save_checkpoint(dst)
            for extra in (".knowledge.json", ".loop.json", ".notes.md", ".recap.json", ".story.json"):
                Path(str(dst) + extra).unlink(missing_ok=True)
        trim(dst)
        print(name, dst.stat().st_size, Path(str(dst) + ".adapter.json").stat().st_size)


if __name__ == "__main__":
    main()
