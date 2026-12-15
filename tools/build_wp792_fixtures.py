"""Build ``tests/fixtures/wp792/`` (WP7.92: Terra's audit 24, items 156 to 159, Dec 14, 2026).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp792_fixtures.py [NAME ...]

From Terra's game of Dec 14, 2026 (``runs/20261214-133249_gpt-6.1-terra_resume_full``, read only), built as
``tools/build_wp780_fixtures.py`` builds its own, with ``{"turn": ...}`` items parsed (Terra ran with ``turn_action``)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import build_wp780_fixtures as base  # noqa: E402

TERRA = base._RUNS / "20261214-133249_gpt-6.1-terra_resume_full" / "trial_1"

# name, trial, checkpoint, first turn played, last turn played (last < first: the checkpoint as it is)
FIXTURES = (
    # item 156: Pallet Town at (6,8) after CONTINUE and the quest log's replay, Surf known, two people who wander about
    ("pallet_33704", TERRA, "turn_033700", 33701, 33704),
    # item 157: Rock Tunnel B1F in the dark, Butterfree knows FLASH
    ("dark_33747", TERRA, "event_033747_field_move", 0, -1),
    # item 158: Agatha's Diglett fainted, the battle's Pokémon list open; the Indigo Plateau Mart's list after a buy
    ("agatha_33448", TERRA, "event_033438_before_boss", 33439, 33448),
    ("mart_33479", TERRA, "event_033474_whiteout", 33475, 33479),
    # item 159: Vermilion City, the Pokédex opened from the start menu
    ("dex_33105", TERRA, "turn_033100", 33101, 33105),
)


def main(names: list[str]) -> None:
    from harness.core import reply

    parse = reply._parse_item

    def with_turns(*args, **kwargs):
        return parse(*args, turn_action=True, **kwargs)

    reply._parse_item = with_turns         # base.main imports it when it runs
    try:
        base.FIXTURES, base.OUT = FIXTURES, ROOT / "tests" / "fixtures" / "wp792"
        base.main(names)
    finally:
        reply._parse_item = parse


if __name__ == "__main__":
    main(sys.argv[1:])
