"""Build ``tests/fixtures/wp782/`` (WP7.82: what Terra's audit 17 found, Dec 13, 2026).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp782_fixtures.py [NAME ...]

From the Terra and Luna games of Dec 13, 2026 (read only), built as ``tools/build_wp780_fixtures.py`` builds its own."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import build_wp780_fixtures as base  # noqa: E402

TERRA = base._RUNS / "20261213-153427_gpt-6.1-terra_resume_full" / "trial_1"
LUNA = base._RUNS / "20261213-161541_gpt-6-luna_resume_full" / "trial_1"

# name, trial, checkpoint, first turn played, last turn played (last < first: the checkpoint as it is)
FIXTURES = (
    # items 93 and 98: Route 13 on the bicycle, with the Itemfinder; a PP Up hidden at (23,14)
    ("hidden_24087", TERRA, "turn_024050", 24051, 24086),
    # item 99: Cycling Road, a wild battle that rolls into the next
    ("battles_24401", TERRA, "turn_024400", 0, -1),
    # items 94 and 96: Cycling Road's water; the sign at (12,53)
    ("sign_24409", TERRA, "turn_024400", 24401, 24408),
    # item 97: the sign at (12,97) on the slope
    ("slope_25210", TERRA, "turn_025200", 25201, 25209),
    # item 95: Route 17's ground nothing leads to
    ("parts_24531", TERRA, "turn_024500", 24501, 24530),
    # item 91: Victory Road 2F, sent to the coordinates of 1F's stairs
    ("vroad_50240", LUNA, "turn_050200", 50201, 50239),
)

if __name__ == "__main__":
    base.FIXTURES, base.OUT = FIXTURES, ROOT / "tests" / "fixtures" / "wp782"
    base.main(sys.argv[1:])
