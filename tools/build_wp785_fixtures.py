"""Build ``tests/fixtures/wp785/`` (WP7.85: boulders put back without leaving, walks that wait for someone, Dec 14, 2026).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp785_fixtures.py [NAME ...]

From Luna's and Terra's games of Dec 14, 2026 (read only), built as ``tools/build_wp780_fixtures.py`` builds its own."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import build_wp780_fixtures as base  # noqa: E402

LUNA1 = base._RUNS / "20261214-063543_gpt-6-luna_resume_full" / "trial_1"
LUNA2 = base._RUNS / "20261214-082744_gpt-6-luna_resume_full" / "trial_1"
TERRA = base._RUNS / "20261214-063543_gpt-6.1-terra_resume_full" / "trial_1"

# name, trial, checkpoint, first turn played, last turn played (last < first: the checkpoint as it is)
FIXTURES = (
    # item 129: the entrance boulder pushed up to (7,13), the player at (17,17) in a battle, before the walk to the switch
    ("boulder_56810", LUNA2, "turn_056800", 56801, 56810),
    # items 130, 131: the gate opened, the player on its way up to 2F
    ("gate_56223", LUNA1, "turn_056200", 56201, 56223),
    # item 135: Route 12, one go_to from Route 13's one-tile gap and the picnicker who wanders about
    ("picnicker_30000", TERRA, "turn_030000", 0, -1),
    # item 132: surfing on Route 23 beside the shore
    ("surfing_56536", LUNA2, "turn_056500", 56501, 56536),
    # item 134: Icefall Cave - 1F, parts of B1F and of Seafoam stood in that no used way reaches
    ("icefall_29250", TERRA, "turn_029250", 0, -1),
)

if __name__ == "__main__":
    base.FIXTURES, base.OUT = FIXTURES, ROOT / "tests" / "fixtures" / "wp785"
    base.main(sys.argv[1:])
