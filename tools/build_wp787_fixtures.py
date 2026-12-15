"""Build ``tests/fixtures/wp787/`` (WP7.87: a place entered on ground its boulders shut in, Dec 14, 2026).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp787_fixtures.py [NAME ...]

From Terra's game of Dec 14, 2026 (read only), built as ``tools/build_wp780_fixtures.py`` builds its own."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import build_wp780_fixtures as base  # noqa: E402

TERRA = base._RUNS / "20261214-103930_gpt-6.1-terra_resume_full" / "trial_1"

# name, trial, checkpoint, first turn played, last turn played (last < first: the checkpoint as it is)
FIXTURES = (
    # item 144: on the summit of Mt. Ember with boulders pushed there, and one in the Exterior below
    ("summit_31250", TERRA, "turn_031250", 0, -1),
    # item 143: Summit Path 2F, the summit two exits up
    ("path_31300", TERRA, "turn_031300", 0, -1),
)

if __name__ == "__main__":
    base.FIXTURES, base.OUT = FIXTURES, ROOT / "tests" / "fixtures" / "wp787"
    base.main(sys.argv[1:])
