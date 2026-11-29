"""The FireRed scenario table (spec, "Scenarios for FireRed").

Each scenario is a start state in ``states/firered/``, a pass milestone from
``harness.gen3.milestones`` and a turn budget. Budgets are the spec's guesses, to tune after the
first runs. State paths are absolute, resolved from this file's place in the project, so they do
not depend on the current directory.

Pass milestones must not be true in their own start state (a trial would end before it began):
``tests/test_milestones.py`` loads every start state and checks.
"""
from __future__ import annotations

from pathlib import Path

from harness.core.interfaces import Scenario

ROOT = Path(__file__).resolve().parents[2]
STATES = ROOT / "states" / "firered"

OPEN_RUN_DEFAULT_BUDGET = 1000
"""The spec says the open run's budget is set per run; this is the value used when it is not."""

_SCENARIOS = (
    Scenario("s1_leave_home", "S1 Leave home: start in the bedroom after the intro; pass when the "
             "player is outdoors in Pallet Town",
             STATES / "s1_bedroom.state", "left_house", 100),
    Scenario("s2_get_starter", "S2 Get a starter: start outdoors in Pallet Town; pass when the party "
             "holds one Pokémon",
             STATES / "s2_pallet_outdoors.state", "starter_obtained", 300),
    Scenario("s3_first_battle", "S3 First battle: start in Oak's lab with the starter just chosen; "
             "pass when the rival battle is over",
             STATES / "s3_lab_starter_chosen.state", "rival_battle_done", 100),
    Scenario("s4_pokedex", "S4 Pokédex: start in Oak's lab after the rival battle; pass when the "
             "Pokédex is obtained",
             STATES / "s4_lab_after_rival.state", "pokedex_obtained", 1000),
    Scenario("s5_first_badge", "S5 First badge: start in Viridian City with the Pokédex; pass when "
             "the Boulder Badge is obtained",
             STATES / "s5_viridian_pokedex.state", "boulder_badge", 5000),
    Scenario("open_run", "Open run: start in the bedroom after the intro and play until the budget "
             "ends; there is no pass milestone",
             STATES / "s1_bedroom.state", None, OPEN_RUN_DEFAULT_BUDGET),
)


def scenario_table() -> dict[str, Scenario]:
    """Name -> scenario, in the spec's order."""
    return {s.name: s for s in _SCENARIOS}


def find_scenario(name: str) -> Scenario:
    """A scenario by full name (``s1_leave_home``) or short id (``S1``, ``s1``, ``open``).
    KeyError, listing the known names, if there is none."""
    table = scenario_table()
    if name in table:
        return table[name]
    key = name.strip().lower()
    for full, scenario in table.items():
        if full.lower() == key or full.split("_")[0] == key or (key == "open" and full == "open_run"):
            return scenario
    raise KeyError(f"unknown scenario {name!r}; known: {', '.join(table)}")
