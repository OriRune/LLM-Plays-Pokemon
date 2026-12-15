"""tools/coach.py --aim: a standing objective added to the coach's system prompt (the team diversity
experiment of Dec 11, 2026). Without it the system prompt the coach sends is `SYSTEM` byte for byte.

No model is called: the client is replaced by a fake that records the messages.
"""
from __future__ import annotations

import importlib.util
import json
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
AIM = ("Besides progress, the person running this game wants the player to raise a varied team: at least three "
       "Pokémon within about 10 levels of each other.")


@pytest.fixture(scope="module")
def coach_mod():
    spec = importlib.util.spec_from_file_location("coach_tool_aim", ROOT / "tools" / "coach.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeClient:
    def __init__(self):
        self.messages = []

    def complete(self, messages, seed=0):
        self.messages.append(messages)
        return types.SimpleNamespace(text=json.dumps({"assessment": "a", "action": "none"}),
                                     prompt_tokens=1, completion_tokens=1, latency_s=0.0)


def make_coach(coach_mod, tmp_path, monkeypatch, argv):
    monkeypatch.setattr(coach_mod, "RUNS", tmp_path)
    args = coach_mod.build_parser().parse_args(["--name", "t", "--runs-glob", "*_x_full", *argv])
    coach = coach_mod.Coach(args)
    coach.client = FakeClient()
    return coach


def test_no_aim_is_the_old_prompt(coach_mod, tmp_path, monkeypatch):
    assert coach_mod.system_prompt(None) is coach_mod.SYSTEM
    assert coach_mod.system_prompt("  ") is coach_mod.SYSTEM
    coach = make_coach(coach_mod, tmp_path, monkeypatch, [])
    assert coach.args.aim is None
    coach.ask("brief")
    sent = coach.client.messages[0]
    assert sent == [{"role": "system", "content": coach_mod.SYSTEM}, {"role": "user", "content": "brief"}]


def test_aim_is_added_after_the_prompt(coach_mod, tmp_path, monkeypatch):
    coach = make_coach(coach_mod, tmp_path, monkeypatch, ["--aim", AIM])
    coach.ask("brief")
    system = coach.client.messages[0][0]["content"]
    assert system.startswith(coach_mod.SYSTEM + "\n\n" + coach_mod.AIM_HEADER)
    assert system.endswith("\n" + AIM)
    # a multi-line aim is one paragraph
    assert coach_mod.system_prompt("one\ntwo  three").endswith("\none two three")


def test_aim_is_logged_with_each_check(coach_mod, tmp_path, monkeypatch):
    trial = tmp_path / "20261211-000000_x_full" / "trial_1"
    trial.mkdir(parents=True)
    rec = {"turn": 5, "facts": {"location": "Route 8", "x": 1, "y": 2, "mode": "overworld"}, "prompt": "## Facts\n",
           "reply_raw": "{}", "actions": [], "feedback": "", "milestones_new": [], "skipped": False, "extra": {}}
    (trial / "turns.jsonl").write_text(json.dumps(rec) + "\n")
    for argv, logged in (([], None), (["--aim", AIM], AIM)):
        coach = make_coach(coach_mod, tmp_path / ("a" if logged else "n"), monkeypatch, argv)
        monkeypatch.setattr(coach_mod, "RUNS", tmp_path)
        coach.read_new()
        coach.check("start")
        entry = json.loads(coach.log.read_text().splitlines()[-1])
        assert entry.get("aim") == logged


def test_a_run_under_teamdiv_is_not_followed_by_the_live_glob(coach_mod, tmp_path, monkeypatch):
    """The experiment's configs write to runs/teamdiv/, so the live coach's '*_gpt-6-luna_*_full' (matched at the
    top of runs/) never follows them, however new they are, and a coach given 'teamdiv/<run>' follows only that."""
    import os
    monkeypatch.setattr(coach_mod, "RUNS", tmp_path)
    live = tmp_path / "20261210-222414_gpt-6-luna_resume_full" / "trial_1"
    test = tmp_path / "teamdiv" / "20261211-120000_gpt-6-luna_resume_full" / "trial_1"
    other = tmp_path / "teamdiv" / "20261211-120500_gpt-6-luna_resume_full" / "trial_1"
    for i, trial in enumerate((live, test, other)):
        trial.mkdir(parents=True)
        (trial / "turns.jsonl").write_text("{}\n")
        os.utime(trial / "turns.jsonl", (1000 + i, 1000 + i))     # the test runs are newer
    assert coach_mod.newest_trial("*_gpt-6-luna_*_full") == live
    assert coach_mod.newest_trial("teamdiv/20261211-120000_gpt-6-luna_resume_full") == test


def test_ground_opening_has_the_coach_look_at_once(coach_mod, tmp_path, monkeypatch):
    """Luna T51387 on Dec 13, 2026: the switch was pressed, the pin asking for it stayed up 82 turns more."""
    coach = make_coach(coach_mod, tmp_path, monkeypatch, [])
    monkeypatch.setattr(coach_mod, "run_ended", lambda trial: False)
    coach.trial, coach.state["last_check"] = tmp_path, 51368
    row = lambda turn, feedback: coach_mod.compact({"turn": turn, "feedback": feedback})
    coach.rows.append(row(51386, "Walked 6 steps to (18,15), then pushed the boulder from (19,15) to (20,15)."))
    assert coach.due() is None
    coach.rows.append(row(51387, "Walked 3 steps to (20,14), then pushed the boulder from (20,15) to (20,16). "
                                 "The ground changed here: (12,14..15) are open now."))
    assert coach.due() == "ground opened"
    coach.state["last_check"] = 51387                       # looked: not again for the same opening
    coach.rows.append(row(51400, "Walked 5 steps. The ground changed here: (3,3) is blocked now."))
    assert coach.due() is None
