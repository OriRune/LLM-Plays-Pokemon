"""Build ``tests/fixtures/wp784/`` (WP7.84: the Pokédex's pages, and an edge crossed where one can stand, Dec 14, 2026).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp784_fixtures.py [NAME ...]

From the Terra games of Dec 13, 2026 (read only), built as ``tools/build_wp780_fixtures.py`` builds its own."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import build_wp780_fixtures as base  # noqa: E402

# name, trial, checkpoint, first turn played, last turn played (last < first: the checkpoint as it is)
FIXTURES = (
    # parts 1 and 2: ENTEI's data page open in the National list, 63 kinds caught, 170 seen, every island unlocked
    ("entei_26950", base._RUNS / "20261213-230116_gpt-6.1-terra_resume_full" / "trial_1", "turn_026950", 0, -1),
    # item 115: Cinnabar Island at (14,0), just blocked by the water past the edge there
    ("cinnabar_26362", base._RUNS / "20261213-215456_gpt-6.1-terra_resume_full" / "trial_1", "event_026362_stall", 0, -1),
)

if __name__ == "__main__":
    base.FIXTURES, base.OUT = FIXTURES, ROOT / "tests" / "fixtures" / "wp784"
    base.main(sys.argv[1:])
