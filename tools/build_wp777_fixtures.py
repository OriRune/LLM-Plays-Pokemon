"""Build ``tests/fixtures/wp777/`` (WP7.77: Victory Road, fix pack 3, Dec 13, 2026).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp777_fixtures.py [NAME ...]

From the Luna and Terra games (read only), built by the code of ``tools/build_wp776_fixtures.py``: a checkpoint played
on with the actions the run logged; each adapter sidecar is kept without ``transcript``, ``clues`` and ``learned``.

* ``luna_vr2f_29378``: LUNA_1210 ``turn_029350`` and turns 29351 to 29378: Victory Road 2F, Strength just used; the
  next turns push the boulder from (6,17) to (2,17), after which the prompt had lost "you have walked there, and until
  N turns ago a walk joined it".
* ``terra_vr2f_8067``: TERRA_1210 ``turn_008050`` and turns 8051 to 8067: Victory Road 2F, the boulder pushed to (8,8);
  T8068 and T8069 go down to 1F and back.
* ``luna_vr1f_42914``: LUNA ``turn_042850`` and turns 42851 to 42914: Victory Road 1F, the barrier (12,14..15) open,
  the boulder pushed to (7,16); T42915 leaves for Route 23 and T42916 comes back.
* ``luna_vr1f_46706``: LUNA ``turn_046700`` and turns 46701 to 46706: the boulder at (12,17); T46707 sent walk_to
  (19,17), T46709 left for Route 23, T46710 came back.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import build_wp776_fixtures as base  # noqa: E402

LUNA_1210 = base._RUNS / "20261210-222414_gpt-6-luna_resume_full" / "trial_1"
TERRA_1210 = base._RUNS / "20261210-222413_gpt-6.1-terra_resume_full" / "trial_1"
LUNA = base._RUNS / "20261212-224507_gpt-6-luna_resume_full" / "trial_1"

base.OUT = ROOT / "tests" / "fixtures" / "wp777"
base.FIXTURES = (
    ("luna_vr2f_29378", LUNA_1210, "turn_029350", 29351, 29378),
    ("terra_vr2f_8067", TERRA_1210, "turn_008050", 8051, 8067),
    ("luna_vr1f_42914", LUNA, "turn_042850", 42851, 42914),
    ("luna_vr1f_46706", LUNA, "turn_046700", 46701, 46706),
)

if __name__ == "__main__":
    base.main(sys.argv[1:])
