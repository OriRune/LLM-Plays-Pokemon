"""Build ``tests/fixtures/wp793/`` (WP7.93: Terra's audit 25 and the Qwen 4 coach notes, items 162 to 167, Dec 15, 2026).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp793_fixtures.py [NAME ...]

From Terra's game of Dec 14 to 15, 2026 (``runs/20261214-200616_gpt-6.1-terra_resume_full``, read only; Terra ran with
``turn_action``) and the Qwen 4 game of Dec 14 to 15 (``runs/20261214-225418_Qwen4-35B-A3B-UD-Q4_K_M_resume_full``),
built as ``tools/build_wp780_fixtures.py`` builds its own. The Entei fixtures replay what each turn ran (``executed``)
in place of what it sent: Terra's game ran on b648d08, before WP7.92's B that goes on, so its sends replayed on later
code take other paths (T35031); the others replay what was sent, which ``executed`` does not reproduce there (it holds
no turn items and no presses of auto-advance)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import build_wp780_fixtures as base  # noqa: E402

TERRA = base._RUNS / "20261214-200616_gpt-6.1-terra_resume_full" / "trial_1"
QWEN = base._RUNS / "20261214-225418_Qwen4-35B-A3B-UD-Q4_K_M_resume_full" / "trial_1"

# name, trial, checkpoint, first turn played, last turn played (last < first: the checkpoint as it is)
RAN = {"entei_35049", "entei_34774"}     # replayed from ``executed``
FIXTURES = (
    # item 164: Cerulean Cave 2F, a wild Golbat Lv 55 one Ice Beam from fainting; Diglett then evolves and wants SAND TOMB
    ("evo_35193", TERRA, "turn_035150", 35151, 35193),
    # item 165: Route 13, the roaming Entei at the battle menu (T35050: it fled before SLEEP POWDER was used)
    ("entei_35049", TERRA, "event_035027_stall", 35028, 35049),
    # item 165: the roaming Entei at the battle menu (T34775: a Poké Ball, it broke free, then fled)
    ("entei_34774", TERRA, "event_034769_stall", 34770, 34774),
    # item 167: Pokémon Mansion 2F at (9,17), the stairs (9,3) to 3F on ground no used way reaches
    ("mansion_16998", QWEN, "turn_016950", 16951, 16998),
)


def executed(trial: Path, first: int, last: int) -> list[list]:
    """What each turn from ``first`` to ``last`` ran, as action items (a button as a press of one)."""
    import json
    import re

    out = {}
    with open(trial / "turns.jsonl", encoding="utf-8") as f:
        for line in f:
            t = int(re.search(r'"turn": (\d+)', line[:60]).group(1))
            if first <= t <= last:
                r = json.loads(line)
                ran = r.get("executed") or []
                if ran and not r.get("skipped"):
                    out[t] = [{"button": x, "count": 1} if isinstance(x, str) else x for x in ran]
    return [out[t] for t in sorted(out)]


def main(names: list[str]) -> None:
    from harness.core import reply

    parse = reply._parse_item

    def with_turns(*args, **kwargs):
        return parse(*args, turn_action=True, **kwargs)

    reply._parse_item = with_turns         # base.main imports it when it runs
    try:
        sent = base.logged
        for fixture in FIXTURES:
            if names and fixture[0] not in names:
                continue
            base.FIXTURES, base.OUT = (fixture,), ROOT / "tests" / "fixtures" / "wp793"
            base.logged = executed if fixture[0] in RAN else sent
            base.main([])
        base.logged = sent
    finally:
        reply._parse_item = parse


if __name__ == "__main__":
    main(sys.argv[1:])
