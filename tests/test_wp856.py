"""WP8.56: replies that only recall, and recalls over the limit (the Dec 9, 2026 audit of Qwen 4 35B's long
game, ``runs/20261209-091820_Qwen4-35B-A3B-UD-Q4_K_M_resume_full``, T8914 to T10004).

All 11 skipped turns there were about ``recall``: 9 replies whose actions were only ``{"recall": [...]}`` items
(or empty, beside a top-level ``recall``), refused as ``missing_field`` or ``no_actions`` on both calls, and 2
whose ``recall`` named 6 or 7 entries beside a real action, refused whole as ``too_many_recalls`` with a text
that never said the limit (RA1, RC1). Now a reply that only recalls is refused as ``recall_only`` with the names
(reply rule 11c), and the loop answers its retry with those entries in full and asks for the actions; a recall
over ``MAX_RECALL`` keeps the first names and the next feedback says so.

Fixture: ``tests/fixtures/wp856/qwen4_skipped_replies.json``, both calls of each of the 11 turns as logged."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.memory import KnowledgeBase
from harness.core.reply import (
    MAX_RECALL, InvalidReply, parse_reply, recall_cut_text, skipped_turn_text,
)
from tests.test_knowledge_loop import kb_reply, kb_run, records
from tests.test_loop import last_user_text

FIX = Path(__file__).resolve().parent / "fixtures" / "wp856"
SWITCHES = dict(knowledge=True, commentary=True, side_goals=True, place_notes=True, pathfinder=True,
                menu_choice=True, rescue=True)


def _logged() -> list[dict]:
    return json.loads((FIX / "qwen4_skipped_replies.json").read_text(encoding="utf-8"))


def _outcome(reply: str):
    try:
        parsed = parse_reply(reply, **SWITCHES)
    except InvalidReply as error:
        return error.reason, error.names
    return "ok", parsed


def test_every_logged_skip_is_now_recall_only_or_played():
    calls = _logged()
    assert len({c["turn"] for c in calls}) == 11
    by_turn: dict[int, list] = {}
    for call in calls:
        by_turn.setdefault(call["turn"], []).append(_outcome(call["reply"]))
    for turn, outcomes in by_turn.items():
        last = outcomes[-1]
        if turn in (9244, 9293):       # a real DOWN beside 7 and 6 names: played, recall cut to the first 5
            assert last[0] == "ok"
            assert [p.button.value for p in last[1].presses] == ["DOWN"]
            assert len(last[1].recall) == MAX_RECALL and last[1].recall_cut[1] == MAX_RECALL
        else:                          # nothing but recall: answered with the entries on the retry
            assert last[0] == "recall_only", (turn, last)
            assert 1 <= len(last[1]) <= MAX_RECALL
    assert by_turn[9244][-1][1].recall_cut == (7, 5) and by_turn[9293][-1][1].recall_cut == (6, 5)
    assert by_turn[9288][-1][1][0] == "abra_catching"     # "actions": [] beside a top-level recall


def test_recall_only_shapes():
    def reply(actions, **top):
        return json.dumps({"reasoning": "r", "actions": actions, **top})

    for body in (reply([{"recall": "a"}]), reply([{"recall": ["a"]}, {"recall": ["b", "A"]}]),
                 reply([], recall=["a", "b"])):
        with pytest.raises(InvalidReply) as error:
            parse_reply(body, knowledge=True)
        assert error.value.reason == "recall_only" and error.value.names[0] == "a"
    with pytest.raises(InvalidReply) as error:              # nothing to recall and nothing to press: as before
        parse_reply(reply([]), knowledge=True)
    assert error.value.reason == "no_actions"
    with pytest.raises(InvalidReply) as error:              # without the knowledge base: as before
        parse_reply(reply([{"recall": "a"}]))
    assert error.value.reason == "missing_field"
    with pytest.raises(InvalidReply) as error:              # a recall that is not a list: rule 11 as before
        parse_reply(reply([{"recall": "a"}], recall="x"), knowledge=True)
    assert error.value.reason != "recall_only"
    with pytest.raises(InvalidReply) as error:              # names over the limit: the first 5
        parse_reply(reply([], recall=[f"n{i}" for i in range(8)]), knowledge=True)
    assert error.value.names == tuple(f"n{i}" for i in range(5))


def test_texts():
    assert recall_cut_text(7, 5) == "You asked to recall 7 entries; only the first 5 are shown (at most 5 in one answer)."
    text = skipped_turn_text("recall_only")
    assert "only asked to recall entries" in text and '"actions"' in text


def test_the_loop_answers_the_retry_with_the_entries(tmp_path):
    turns = [
        kb_reply(remember=[{"name": "abra_location_hint", "text": "Abra is on Route 24."}]),
        json.dumps({"reasoning": "Let me recall first.", "actions": [{"recall": ["abra_location_hint", "nope"]}]}),
        kb_reply(),
        kb_reply(),
    ]
    _, _, model, trial = kb_run(tmp_path, turns, reflection=False, budget=3)
    second = model.of("turn")[2]           # turn 2's retry: the entries, then the ask
    retry = second["messages"][-1]["content"]
    assert retry.startswith("You only asked to recall entries, and sent no action")
    assert "- abra_location_hint: Abra is on Route 24." in retry
    assert 'You have no entry named "nope".' in retry and '"actions"' in retry
    recs = records(trial)
    assert not recs[1].skipped and recs[1].invalid_reason is None
    assert recs[1].extra["recall_only"] == {"names": ["abra_location_hint", "nope"], "found": ["abra_location_hint"]}
    assert recs[1].attempts[0].invalid_reason == "recall_only"
    assert KnowledgeBase.load(trial.knowledge_path).get("abra_location_hint") is not None


def test_the_loop_tells_a_cut_recall(tmp_path):
    names = [f"n{i}" for i in range(7)]
    turns = [kb_reply(recall=names), kb_reply(), kb_reply()]
    _, _, model, trial = kb_run(tmp_path, turns, reflection=False, budget=2)
    recs = records(trial)
    assert recs[0].extra["recall_cut"] == {"sent": 7, "kept": 5}
    assert recall_cut_text(7, 5) in last_user_text(model.of("turn")[1])
