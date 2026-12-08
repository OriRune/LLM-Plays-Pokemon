"""WP8.52: the battle transcript rebuilt from a log (``tools/transcript_from_log.py``), and only from a prefix.

``rebuild`` marks an act's uses ``unknown`` where the log may have lost boxes (a send-out or recall, a message
shown before a use and not after it, the change question, the seen-text limit); ``transcript_prefix`` reads only
the records before the cut (``recap.prefix_dicts``), so changing, shuffling or dropping every later record leaves
its book byte-identical while changing an earlier one does not. Handmade records only: no ROM, no server.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import transcript_from_log as tl  # noqa: E402


def facts(detail="battle_action_menu", mode="battle", foe="Starmie", outcome="none"):
    return {"mode": mode, "mode_detail": detail, "snapshot": {"last_battle_outcome": outcome},
            "party": [{"state": "ok", "species": "Wartortle", "nickname": "WARTORTLE"}],
            "battle": {"is_trainer": True, "battlers": [
                {"side": "player", "nickname": "WARTORTLE", "species": "Wartortle"},
                {"side": "opponent", "species": foe}]} if mode == "battle" else None}


def rec(turn, seen, f=None):
    return {"turn": turn, "facts": f or facts(), "extra": {"seen_text": seen, "act_details": {}}, "feedback": "",
            "actions": []}


GUN = ["WARTORTLE used\nWATER GUN!", "It's not very effective…"]


def test_unknown_marks():
    lost = rec(2, GUN + ["Foe STARMIE used\nWATER PULSE!", "WARTORTLE became\nconfused!"])
    recall = ["WARTORTLE, come back!", "Go! WARTORTLE!"] + GUN
    book = tl.rebuild([rec(1, GUN), lost, rec(3, recall), rec(4, GUN, facts("battle_yes_no")), rec(5, GUN)])
    uses, _ = book.derived()
    by_turn = {}
    for u in uses:
        by_turn.setdefault(u["id"][1], []).append((u["attribution"], u.get("reason")))
    assert by_turn[1] == [("ok", None)]
    assert by_turn[2] == [("ok", None), ("unknown", "possible_dedup_loss")]   # only the use that may have lost one
    assert by_turn[3] == [("unknown", "send_out_or_recall")]
    assert by_turn[4] == [("unknown", "change_question")]
    assert by_turn[5] == [("ok", None)]
    assert all(e["source"] == "reconstructed" for e in book.entries)
    # a use whose Pokémon was sent out of the field in the same act is ambiguous, whatever the marks
    uses, _ = tl.rebuild([rec(1, ["Go! PIDGEY!"] + GUN)]).derived()
    assert uses[0]["attribution"] == "ambiguous"


def test_a_recorded_transcript_is_taken_as_recorded():
    occ = [{"ordinal": 0, "kind": "kept", "text": GUN[0], "delivered": 0, "mode": "battle"},
           {"ordinal": 1, "kind": "kept", "text": GUN[1], "delivered": 1, "mode": "battle"},
           {"ordinal": 2, "kind": "kept", "text": "Foe STARMIE used\nWATER PULSE!", "delivered": 2, "mode": "battle"},
           {"ordinal": 3, "kind": "kept", "text": GUN[1], "delivered": 3, "mode": "battle"}]
    r = rec(1, [o["text"] for o in occ])
    r["extra"]["transcript"] = {"occurrences": occ}
    uses, _ = tl.rebuild([r]).derived()
    assert [(u["move"], u["attribution"], [m["kind"] for m in u["messages"]]) for u in uses] == \
        [("WATER GUN", "ok", ["weak"]), ("WATER PULSE", "ok", ["weak"])]
    assert "source" not in tl.rebuild([r]).entries[0]


def _write(trial: Path, records) -> None:
    trial.mkdir(parents=True, exist_ok=True)
    (trial / "turns.jsonl").write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")


def test_the_prefix_reads_nothing_at_or_after_the_cut(tmp_path):
    records = [rec(t, GUN) for t in range(1, 9)]
    trial = tmp_path / "20261207-000000_x" / "trial_1"
    _write(trial, records)
    base = json.dumps(tl.transcript_prefix(trial, 5)[0].to_json(), sort_keys=True)
    later = records[:4] + [rec(t, ["CHANGED used\nSPLASH!"], facts(foe="Magikarp")) for t in range(5, 9)][::-1]
    _write(trial, later)
    assert json.dumps(tl.transcript_prefix(trial, 5)[0].to_json(), sort_keys=True) == base
    _write(trial, records[:4])
    assert json.dumps(tl.transcript_prefix(trial, 5)[0].to_json(), sort_keys=True) == base
    _write(trial, [rec(1, ["WARTORTLE used\nTACKLE!"])] + records[1:])
    assert json.dumps(tl.transcript_prefix(trial, 5)[0].to_json(), sort_keys=True) != base
