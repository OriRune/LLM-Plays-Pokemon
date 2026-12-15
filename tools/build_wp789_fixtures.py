"""Build ``tests/fixtures/wp789/`` (WP7.89: other places' leftovers named only when near, Dec 14, 2026).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp789_fixtures.py [NAME ...]

From GPT-6 Luna's and GPT-6.1 Terra's games of Dec 13 to 14, 2026 (read only), built as
``tools/build_wp780_fixtures.py`` builds its own: a checkpoint played on with the actions the run logged."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import build_wp780_fixtures as base  # noqa: E402

LUNA = base._RUNS / "20261214-023229_gpt-6-luna_resume_full" / "trial_1"
TERRA = base._RUNS / "20261213-230116_gpt-6.1-terra_resume_full" / "trial_1"

# name, trial, checkpoint, first turn played, last turn played
FIXTURES = (
    # item 110: Victory Road 1F, the stairs (3,2) to 2F within a walk; the line named Route 21 - North, 7 exits away
    ("vroad_53904", LUNA, "turn_053900", 53901, 53903),
    # item 116: Route 13, "Elsewhere" named Cinnabar Island's Pokémon Center 2F through 18 exits
    ("route13_27006", TERRA, "turn_027000", 27001, 27005),
)

if __name__ == "__main__":
    base.FIXTURES, base.OUT = FIXTURES, ROOT / "tests" / "fixtures" / "wp789"
    base.main(sys.argv[1:])
