"""Build ``tests/fixtures/wp783/`` (WP7.83: places and sides nobody can reach or see any more, Dec 13, 2026).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp783_fixtures.py [NAME ...]

From the Terra game of Dec 13, 2026 (read only), built as ``tools/build_wp780_fixtures.py`` builds its own."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import build_wp780_fixtures as base  # noqa: E402

TERRA = base._RUNS / "20261213-153427_gpt-6.1-terra_resume_full" / "trial_1"

# name, trial, checkpoint, first turn played, last turn played (last < first: the checkpoint as it is)
FIXTURES = (
    # item 103: Vermilion City long after the S.S. Anne sailed, the sailor's question met three times;
    # item 105: the Celadon Department Store's roof walked but for its row y 8
    ("ship_25973", TERRA, "event_025973_stall", 0, -1),
    # item 104: Route 17's slope and sealed water in the reach an older version saved
    ("slope_25254", TERRA, "event_025254_stall", 0, -1),
    # item 106: Cycling Road, stopped at (5,136) at the foot of the slope
    ("ride_25928", TERRA, "event_025925_stall", 25925, 25927),
)

if __name__ == "__main__":
    base.FIXTURES, base.OUT = FIXTURES, ROOT / "tests" / "fixtures" / "wp783"
    base.main(sys.argv[1:])
