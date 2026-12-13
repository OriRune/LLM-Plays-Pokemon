"""Build ``tests/fixtures/wp779/`` (WP7.79: what is left here, exit mats a walk_to goes through; Dec 13, 2026).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp779_fixtures.py [NAME ...]

From the Luna game of Dec 13, 2026 (``runs/20261213-115037_gpt-6-luna_resume_full``, read only), built as
``tools/build_wp778_fixtures.py`` builds its own."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import build_wp778_fixtures as base  # noqa: E402

LUNA = base._RUNS / "20261213-115037_gpt-6-luna_resume_full" / "trial_1"

base.OUT = ROOT / "tests" / "fixtures" / "wp779"
# name, trial, checkpoint, first turn played, last turn played (last < first: the checkpoint as it is)
base.FIXTURES = (
    # Victory Road 1F, the barrier (12,14..15) open since T47431, one boulder on the switch (20,16)
    ("vroad1f_47450", LUNA, "turn_047450", 0, -1),
    # ... two turns before that boulder is pushed onto it
    ("vroad1f_47429", LUNA, "turn_047400", 47401, 47429),
    # ... shut again after a visit to Route 23, the switch not pressed, a boulder pushed half way to it
    ("vroad1f_48700", LUNA, "turn_048700", 0, -1),
    # 2F, its switch (2,19) not pressed and (13,10..11), open 994 turns before, shut
    ("vroad2f_47475", LUNA, "turn_047450", 47451, 47475),
)


if __name__ == "__main__":
    base.main(sys.argv[1:])
