"""Fixtures of WP7.86 (tests/fixtures/wp786/): two checkpoints of Qwen3.5 9B's game of Dec 14, 2026 (thoughts arm, seed
1000), inside the 165 turns it spent on the summary's list of moves. Copies with a gzipped adapter sidecar.

    .venv/bin/python tools/build_wp786_fixtures.py RUN_DIR"""
import gzip
import shutil
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "wp786"
NAMES = {"turn_000100": "picked_up", "turn_000150": "move_list"}

if __name__ == "__main__":
    source = Path(sys.argv[1]) / "trial_1" / "checkpoints"
    OUT.mkdir(parents=True, exist_ok=True)
    for name, short in NAMES.items():
        shutil.copy(source / f"{name}.state", OUT / f"{short}.state")
        sidecar = (source / f"{name}.state.adapter.json").read_bytes()
        (OUT / f"{short}.state.adapter.json.gz").write_bytes(gzip.compress(sidecar, mtime=0))
