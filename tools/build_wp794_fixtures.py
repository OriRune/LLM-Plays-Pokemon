"""Build ``tests/fixtures/wp794/`` (WP7.94: two coach notes of Dec 15, 2026, items 168 and 169).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp794_fixtures.py [NAME ...]

From the Qwen 4 game of Dec 14 to 15, 2026 (``runs/20261214-225418_Qwen4-35B-A3B-UD-Q4_K_M_resume_full``) and the Luna
game of Dec 14 (``runs/20261214-200615_gpt-6-luna_resume_full``), both read only, built as
``tools/build_wp780_fixtures.py`` builds its own: a checkpoint played on with the actions the run logged."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import build_wp780_fixtures as base  # noqa: E402

QWEN = base._RUNS / "20261214-225418_Qwen4-35B-A3B-UD-Q4_K_M_resume_full" / "trial_1"
LUNA = base._RUNS / "20261214-200615_gpt-6-luna_resume_full" / "trial_1"

# name, trial, checkpoint, first turn played, last turn played
FIXTURES = (
    # item 168: Pokémon Mansion B1F at (2,7), before T17252's walk_to [4,7], RIGHT, A at the item ball (5,7)
    ("mansion_17251", QWEN, "turn_017250", 17251, 17251),
    # item 169: Victory Road 1F (south part) at (17,15), free, before T63403 (then START, POKéMON, VENUSAUR, STRENGTH)
    ("vroad_63402", LUNA, "turn_063400", 63401, 63402),
)


def main(names: list[str]) -> None:
    for fixture in FIXTURES:
        if names and fixture[0] not in names:
            continue
        base.FIXTURES, base.OUT = (fixture,), ROOT / "tests" / "fixtures" / "wp794"
        base.main([])


if __name__ == "__main__":
    main(sys.argv[1:])
