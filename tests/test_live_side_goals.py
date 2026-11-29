"""WP4.7: the side goals in the watch window and the viewer (additive: runs without them look as before)."""
import json

import pytest

pygame = pytest.importorskip("pygame")

from harness.live.render import PAD, PANEL_W, Painter  # noqa: E402
from harness.live.state import LiveState  # noqa: E402
from harness.live.viewer import TrialView  # noqa: E402
from tests.test_live import synthetic_trial  # noqa: E402


def test_the_live_state_keeps_the_side_goals_and_the_painter_shows_them_under_the_goals():
    s = LiveState()
    s.apply("turn_start", dict(turn=1, goals=["Leave town"], side_goals=["Try the door"],
                               knowledge={"goals": ["Leave town"], "side_goals": ["Try the door"], "entries": []}), 1.0)
    assert s.side_goals == ["Try the door"] and s.knowledge["side_goals"] == ["Try the door"]
    s.apply("turn_start", dict(turn=2, goals=["Leave town"]), 2.0)              # an event without them leaves them alone
    assert s.side_goals == ["Try the door"]
    painter, width = Painter(), PANEL_W - 2 * PAD
    texts = [l.text for l in painter.goal_lines(s, width)]
    assert texts == ["1. Leave town", "Side goals:", "- Try the door"]
    assert "side goal: Try the door" in [l.text for l in painter.sees_lines(s, width)]
    detail = [l.text for l in painter.detail_memory_lines(s, width)]
    assert detail[detail.index("SIDE GOALS") + 1] == "- Try the door"
    # a run without side goals shows exactly what it showed before
    plain = LiveState()
    plain.apply("turn_start", dict(turn=1, goals=["Leave town"], knowledge={"goals": ["Leave town"], "entries": []}), 1.0)
    assert [l.text for l in painter.goal_lines(plain, width)] == ["1. Leave town"]
    assert "SIDE GOALS" not in [l.text for l in painter.detail_memory_lines(plain, width)]
    plain.apply("knowledge", dict(turn=2, changes=["side goals: Try the door"]), 3.0)
    assert plain.memory[-1] == "t2: side goals: Try the door"


def test_the_viewer_replays_the_side_goals_from_the_recorded_changes(tmp_path):
    trial_dir = synthetic_trial(tmp_path, turns=4)
    lines = [json.loads(l) for l in (trial_dir / "turns.jsonl").read_text().splitlines()]
    lines[1]["extra"] = {"knowledge": {"changes": [
        {"kind": "goals", "turn": 2, "name": None, "old": [], "new": ["Leave town"], "reason": None, "cut": False},
        {"kind": "side_goals", "turn": 2, "name": None, "old": [], "new": ["Try the door"], "reason": None, "cut": False}],
        "recall": [], "notice": None}}
    lines[3]["extra"] = {"reflection": {"trigger": "area", "reasoning": "Pacing.", "invalid_reason": None, "latency_s": 1.0, "changes": [
        {"kind": "side_goals", "turn": 4, "name": None, "old": ["Try the door"], "new": ["Talk to the man", "Read the sign"],
         "reason": None, "cut": False}]}}
    (trial_dir / "turns.jsonl").write_text("".join(json.dumps(l) + "\n" for l in lines))
    view = TrialView(trial_dir)
    assert view.state_at(0).side_goals == []
    after = view.state_at(1)
    assert after.goals == ["Leave town"] and after.side_goals == ["Try the door"]
    assert after.knowledge["side_goals"] == ["Try the door"]
    assert view.state_at(2).side_goals == ["Try the door"]
    last = view.state_at(3)
    assert last.side_goals == ["Talk to the man", "Read the sign"]
    assert [c.line() for c in last.memory_changes][-1] == "side goals: Talk to the man; Read the sign"
