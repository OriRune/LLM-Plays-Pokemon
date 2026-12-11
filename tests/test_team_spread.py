"""tools/team_spread.py on made-up turn records: members by personality through an evolution, lead turns,
active battle turns, the within-10 count, and which reasoning lines count as talk of training."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def ts():
    spec = importlib.util.spec_from_file_location("team_spread_tool", ROOT / "tools" / "team_spread.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def mon(species, level, pid):
    return {"state": "ok", "species": species, "level": level, "personality": pid, "ot_id": 7}


def rec(turn, party, reasoning="", active=None):
    facts = {"mode": "battle" if active is not None else "overworld", "party": party}
    if active is not None:
        facts["battle"] = {"battlers": [{"side": "player", "absent": False, "personality": active, "ot_id": 7},
                                        {"side": "opponent", "personality": 99, "ot_id": 1}]}
    return {"v": 1, "turn": turn, "facts": facts, "reply_raw": json.dumps({"reasoning": reasoning})}


def test_spread_report(ts, tmp_path):
    records = [
        rec(1, [mon("Venusaur", 60, 1), mon("Diglett", 19, 2), mon("Magikarp", 6, 3)], "Head to Team Rocket's hideout."),
        rec(2, [mon("Diglett", 19, 2), mon("Venusaur", 60, 1), mon("Magikarp", 6, 3)], "I'll put Diglett first to train it."),
        rec(3, [mon("Diglett", 20, 2), mon("Venusaur", 60, 1), mon("Magikarp", 6, 3)], "Fight.", active=2),
        rec(4, [mon("Dugtrio", 26, 2), mon("Venusaur", 61, 1), mon("Magikarp", 6, 3)], "A trainer is ahead.", active=1),
        rec(5, [mon("Dugtrio", 52, 2), mon("Venusaur", 61, 1), mon("Magikarp", 6, 3)], "Keep the team balanced."),
    ]
    path = tmp_path / "trial_1" / "turns.jsonl"
    path.parent.mkdir()
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    assert ts.trial_dir(tmp_path) == path.parent
    rep = ts.analyse(ts.read_records(path, 2, None))
    assert rep["first_turn"] == 2 and rep["last_turn"] == 5 and rep["turns"] == 4 and rep["battle_turns"] == 2
    by = {m["key"][0]: m for m in rep["members"]}
    assert by[2]["species"] == "Dugtrio" and by[2]["start_level"] == 19 and by[2]["gained"] == 33
    assert by[2]["turns_first"] == 4 and by[2]["battle_turns_active"] == 1 and by[1]["battle_turns_active"] == 1
    assert by[3]["gained"] == 0 and by[3]["turns_first"] == 0
    assert rep["top_level_end"] == 61 and rep["within_of_top_end"] == 2 and rep["trained_members"] == 2
    assert [t["turn"] for t in rep["talk"]] == [2, 5]     # not "Team Rocket", not "trainer"
    whole = ts.analyse(ts.read_records(path, None, None))
    assert whole["lead_changes_outside_battle"] == 1
    assert "Within 10 levels of the strongest (61) at the end: 2 of 3" in ts.format_report(rep)
