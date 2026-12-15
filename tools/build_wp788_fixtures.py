"""Build ``tests/fixtures/wp788/`` (WP7.88: the Hall of Fame and the end credits, the main menu's choose, a move never
used because the player's Pokémon fainted first, Dec 14, 2026).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp788_fixtures.py [NAME ...]

From Terra's game of Dec 14, 2026 (``runs/20261214-133249_gpt-6.1-terra_resume_full``, read only), built as
``tools/build_wp780_fixtures.py`` builds its own."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import build_wp780_fixtures as base  # noqa: E402

TERRA = base._RUNS / "20261214-133249_gpt-6.1-terra_resume_full" / "trial_1"

# name, trial, checkpoint, first turn played, last turn played (last < first: the checkpoint as it is)
FIXTURES = (
    # item 152: the Hall of Fame right after the Champion (T32143 played), and the credits on Saffron City's scenery
    ("hof_32144", TERRA, "turn_032100", 32101, 32143),
    ("credits_32200", TERRA, "turn_032200", 0, -1),
    # item 153: the main menu after the credits' soft reset and the title screen
    ("main_menu_32218", TERRA, "turn_032200", 32201, 32217),
    # item 154 and 155: Lance's Aerodactyl, BUTTERFREE out at 60/60 before T31962's SLEEP POWDER
    ("lance_31962", TERRA, "turn_031950", 31951, 31961),
)

if __name__ == "__main__":
    base.FIXTURES, base.OUT = FIXTURES, ROOT / "tests" / "fixtures" / "wp788"
    base.main(sys.argv[1:])
