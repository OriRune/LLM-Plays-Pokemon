"""Build ``tests/fixtures/wp795/`` (WP7.95: four coach notes of Dec 15, 2026, items 170 to 173).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp795_fixtures.py [NAME ...]

From the Luna game of Dec 15, 2026 (``runs/20261215-081937_gpt-6-luna_resume_full``) and the Qwen 4 game of Dec 14 to 15
(``runs/20261214-225418_Qwen4-35B-A3B-UD-Q4_K_M_resume_full``), both read only, built as
``tools/build_wp780_fixtures.py`` builds its own: a checkpoint played on with the actions the run logged."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import build_wp780_fixtures as base  # noqa: E402

LUNA = base._RUNS / "20261215-081937_gpt-6-luna_resume_full" / "trial_1"
QWEN = base._RUNS / "20261214-225418_Qwen4-35B-A3B-UD-Q4_K_M_resume_full" / "trial_1"

# name, trial, checkpoint, first turn played, last turn played
FIXTURES = (
    # item 172: a wild Psyduck's battle at the action menu, before T68208 (FIGHT, CUT, walk_to [5,28])
    ("battle_68207", LUNA, "turn_068200", 68201, 68207),
    # item 173: Victory Road - 1F at (7,17), before T19344 (walk_to [11,20], DOWN; a wild Onix on the exit mat)
    ("vroad_19343", QWEN, "turn_019300", 19301, 19343),
    # item 170: Pokémon Mansion - 3F, the prompt of T66656 (the place note naming 1F's stairs (25,27))
    ("mansion_66655", LUNA, "turn_066650", 66651, 66655),
    # item 171: Route 23, the checkpoint of T67400 ("Not seen yet: ... to the north and south (no way found from here)")
    ("route23_67400", LUNA, "turn_067400", 0, -1),
)


def main(names: list[str]) -> None:
    for fixture in FIXTURES:
        if names and fixture[0] not in names:
            continue
        base.FIXTURES, base.OUT = (fixture,), ROOT / "tests" / "fixtures" / "wp795"
        base.main([])


if __name__ == "__main__":
    main(sys.argv[1:])
