"""tools/coach.py: the briefing's progress and pin sections, the pin length limit, and clearing pins.

Everything runs on a temp trial folder and a fake `ask`; no model is called and nothing is sent to a game.
"""
from __future__ import annotations

import importlib.util
import json
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def coach_mod():
    spec = importlib.util.spec_from_file_location("coach_tool", ROOT / "tools" / "coach.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


BADGES = ["Boulder", "Cascade", "Thunder", "Rainbow", "Soul", "Marsh", "Volcano", "Earth"]


def record(turn, place="Route 23", badges=0, hud=True, feedback="ok"):
    names = BADGES[:badges]
    extra = {}
    prompt = f"## Facts\nLocation: {place}\nBadges: {badges}" + (f" ({', '.join(names)})" if names else "") + "\n"
    if hud:
        extra["hud"] = {"place": place, "badges": [{"name": f"{n} Badge", "have": i < badges, "icon_key": f"badge:{i}"}
                                                    for i, n in enumerate(BADGES)]}
    return {"turn": turn, "facts": {"location": place, "x": 1, "y": 2, "mode": "overworld", "badges": badges},
            "prompt": prompt, "reply_raw": json.dumps({"reasoning": "walking"}), "actions": [{"button": "UP"}],
            "feedback": feedback, "milestones_new": [], "skipped": False, "extra": extra}


def make_trial(root: Path, records) -> Path:
    trial = root / "20261210-000000_x_full" / "trial_1"
    trial.mkdir(parents=True)
    with (trial / "turns.jsonl").open("w") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")
    return trial


@pytest.fixture
def coach(coach_mod, tmp_path, monkeypatch):
    monkeypatch.setattr(coach_mod, "RUNS", tmp_path)
    args = types.SimpleNamespace(name="t", runs_glob="*_x_full", model="m", effort="low", timeout=5, every=200,
                                 min_gap=100, stall_turns=150, poll=1, once=True, dry_run=False)
    c = coach_mod.Coach(args)
    sent = []
    monkeypatch.setattr(c, "operator", lambda *argv: sent.append(argv) or "sent")
    c.sent = sent
    return c


def follow(coach, tmp_path, records):
    make_trial(tmp_path, records)
    coach.read_new()


def decision(goals, done=None, action="pinned", **extra):
    pinned = {"goals": goals, "done_when": done if done is not None else ["it is done"] * len(goals),
              "checks": [None] * len(goals), "kind": "from_logs", "basis": "b"}
    return {"assessment": "a", "action": action, "pinned": pinned, "expect": "e", **extra}


def test_badges_and_place_from_hud_and_prompt(coach_mod):
    assert coach_mod.badges_of(record(1, badges=3)) == ["Boulder", "Cascade", "Thunder"]
    no_hud = record(1, badges=2, hud=False)
    assert coach_mod.badges_of(no_hud) == ["Boulder", "Cascade"]
    count_only = {"prompt": "Badges: 2\n", "facts": {}}
    assert coach_mod.badges_of(count_only) == ["badge 1", "badge 2"]
    assert coach_mod.badges_of({"facts": {}, "prompt": "x"}) == []
    assert coach_mod.place_of_record(no_hud) == "Route 23"
    assert coach_mod.place_of_record({"prompt": "Location: Pewter City\n"}) == "Pewter City"


def test_shorten_goal(coach_mod):
    short = "Reach Fuchsia City. Then talk to the Warden."
    assert coach_mod.shorten_goal(short) == short
    long = "Reach Fuchsia City by the cycling road. " + "Then talk to the Warden about the Safari Zone and its gate. " * 6
    out = coach_mod.shorten_goal(long)
    assert len(out) <= coach_mod.PIN_MAX_CHARS and out.endswith(".")
    assert coach_mod.shorten_goal("x" * 500) == "x" * coach_mod.PIN_MAX_CHARS
    assert coach_mod.shorten_goal("line\nbreak   spaces") == "line break spaces"


def test_system_prompt_rules(coach_mod):
    system = coach_mod.SYSTEM
    assert "@PIN_MAX@" not in system and str(coach_mod.PIN_MAX_CHARS) in system
    assert "PERSIST" in system and "done_when" in system and "pin_review" in system
    assert "BEFORE it acted" in system
    assert "stop at the Boulder Badge" in system


def test_briefing_has_badges_location_and_first_seen(coach, tmp_path):
    rows = [record(t, place="Pewter City", badges=1) for t in (1, 2)] + \
           [record(t, place="Cerulean City", badges=2) for t in (3, 4)]
    follow(coach, tmp_path, rows)
    text = coach.briefing("start")
    assert "Where the player is: Cerulean City. Badges held: 2 (Boulder, Cascade)." in text
    assert "Boulder by T1" in text and "Cascade at T3" in text
    assert "no milestone here is not lack of progress" in text
    assert "You have no pinned goals set" in text


def test_briefing_shows_pins_with_done_when_and_checks(coach, tmp_path):
    follow(coach, tmp_path, [record(t, place="Pewter City", badges=1) for t in range(1, 6)]
           + [record(t, place="Fuchsia City", badges=6) for t in range(6, 9)])
    coach.state["pins"] = {"turn": 2, "goals": ["Beat Koga.", "Reach Saffron."],
                           "done_when": ["Marsh badge held", "In Saffron"],
                           "checks": [{"badge": "Marsh"}, {"place": "Saffron"}], "kind": "game_knowledge"}
    text = coach.briefing("interval")
    assert "1. Beat Koga." in text and "done when: Marsh badge held" in text
    assert "CHECK MET: the Marsh badge is held now" in text
    assert "check not met yet: no turn since the pin was set was in a place named like \"Saffron\"" in text
    assert "answer in pin_review" in text
    coach.state["pins"]["checks"][1] = {"place": "Fuchsia"}
    assert "CHECK MET: the player was in Fuchsia City at T8" in coach.briefing("interval")


def test_stale_pin_is_pointed_out(coach, tmp_path):
    follow(coach, tmp_path, [record(t) for t in range(1, 4)] + [record(300)])
    coach.state["pins"] = {"turn": 1, "goals": ["Keep going."], "done_when": [""], "checks": []}
    text = coach.briefing("stall")
    assert "(none recorded)" in text and "299 turns old" in text


def test_long_pin_is_asked_again_once(coach, tmp_path, monkeypatch):
    follow(coach, tmp_path, [record(t, badges=3) for t in range(1, 4)])
    long_goal = "Go to Fuchsia City and beat Koga at the Gym. " * 10
    calls = []

    def fake_ask(brief, retry=None):
        calls.append(retry)
        if retry is None:
            return decision([long_goal]), "first", {}
        assert "over the limit" in retry[1] and retry[0] == "first"
        return decision(["Beat Koga in the Fuchsia Gym."], ["Marsh badge held"]), "second", {}

    monkeypatch.setattr(coach, "ask", fake_ask)
    coach.check("start")
    assert len(calls) == 2
    assert coach.sent == [("pinned", "Beat Koga in the Fuchsia Gym.")]
    entry = json.loads(coach.log.read_text().splitlines()[-1])
    assert entry["reply"] == "second" and entry["first_reply"] == "first" and "pin_cuts" not in entry
    assert coach.state["pins"]["goals"] == ["Beat Koga in the Fuchsia Gym."]
    assert coach.state["pins"]["done_when"] == ["Marsh badge held"]


def test_pin_still_long_after_retry_is_cut_and_logged(coach, tmp_path, monkeypatch):
    follow(coach, tmp_path, [record(t) for t in range(1, 4)])
    long_goal = "Go to Fuchsia City. " + "Beat Koga at the Gym and then the Warden. " * 8
    monkeypatch.setattr(coach, "ask", lambda brief, retry=None: (decision([long_goal]), "r", {}))
    coach.check("start")
    (cmd,) = coach.sent
    assert cmd[0] == "pinned" and len(cmd[1]) <= 240
    entry = json.loads(coach.log.read_text().splitlines()[-1])
    assert entry["pin_cuts"][0]["before"].startswith("Go to Fuchsia City.") and len(entry["pin_cuts"][0]["after"]) <= 240


def test_missing_done_when_is_asked_for_and_logged(coach, tmp_path, monkeypatch):
    follow(coach, tmp_path, [record(t) for t in range(1, 4)])
    seen = []

    def fake_ask(brief, retry=None):
        seen.append(retry)
        return decision(["Beat Koga."], done=[]), "r", {}

    monkeypatch.setattr(coach, "ask", fake_ask)
    coach.check("start")
    assert len(seen) == 2 and "has no done_when" in seen[1][1]
    assert coach.sent == [("pinned", "Beat Koga.")]
    entry = json.loads(coach.log.read_text().splitlines()[-1])
    assert entry["pin_warning"] == "a pinned goal has no done_when"


def test_empty_goal_list_clears_the_pins(coach, tmp_path, monkeypatch):
    follow(coach, tmp_path, [record(t) for t in range(1, 4)])
    coach.state["pins"] = {"turn": 1, "goals": ["Old goal."], "done_when": ["x"], "checks": [None]}
    monkeypatch.setattr(coach, "ask", lambda brief, retry=None: (decision([], action="pinned"), "r", {}))
    coach.check("interval")
    assert coach.sent == [("pinned", "")]
    assert coach.state["pins"]["goals"] == []
    assert "You have no pinned goals set" in coach.briefing("interval")


def test_hint_only_keeps_the_pins(coach, tmp_path, monkeypatch):
    follow(coach, tmp_path, [record(t) for t in range(1, 4)])
    coach.state["pins"] = {"turn": 1, "goals": ["Old goal."], "done_when": ["x"], "checks": [None]}
    hint = {"text": "Walk left.", "turns": 12, "kind": "from_logs", "basis": "b"}
    monkeypatch.setattr(coach, "ask", lambda brief, retry=None: (
        {"assessment": "a", "action": "hint", "hint": hint, "expect": "e",
         "pin_review": [{"pin": 1, "verdict": "keep", "why": "still right"}]}, "r", {}))
    coach.check("interval")
    assert coach.sent == [("hint", "Walk left.", "--turns", "12")]
    assert coach.state["pins"]["goals"] == ["Old goal."]


def test_review_that_clears_all_without_clearing_is_flagged(coach, tmp_path, monkeypatch):
    follow(coach, tmp_path, [record(t) for t in range(1, 4)])
    coach.state["pins"] = {"turn": 1, "goals": ["Old goal."], "done_when": ["x"], "checks": [None]}
    monkeypatch.setattr(coach, "ask", lambda brief, retry=None: (
        {"assessment": "a", "action": "none", "pin_review": [{"pin": 1, "verdict": "clear", "why": "done"}]}, "r", {}))
    coach.check("interval")
    assert coach.sent == []
    entry = json.loads(coach.log.read_text().splitlines()[-1])
    assert "does not clear" in entry["pin_warning"]


def test_ask_retry_builds_the_follow_up_messages(coach, monkeypatch):
    got = {}

    class Reply:
        text = '{"action": "none"}'
        prompt_tokens = completion_tokens = 1

    def complete(messages, seed=0):
        got["messages"] = messages
        return Reply()

    monkeypatch.setattr(coach.client, "complete", complete)
    decision_, text, _ = coach.ask("brief", retry=("earlier", "too long"))
    assert decision_ == {"action": "none"}
    assert [m["role"] for m in got["messages"]] == ["system", "user", "assistant", "user"]
    assert got["messages"][3]["content"] == "too long"


def with_hint(turn, **kw):
    r = record(turn, **kw)
    r["extra"]["hints_shown"] = [{"turn": turn - 5, "text": "Push the boulder at (12,17) right.", "nth": 6}]
    return r


@pytest.mark.parametrize("why, decision, ended", [
    ("ground opened", {"action": "none"}, True),
    ("ground opened", {"action": "pinned", "pinned": {"goals": []}}, True),
    ("ground opened", {"action": "none", "old_hint": "keep"}, False),
    ("interval", {"action": "none"}, False),
    ("interval", {"action": "none", "old_hint": "end"}, True),
    ("stall", {"action": "hint", "hint": {"text": "Take the stairs.", "turns": 10}}, True),
    ("stall", {"action": "hint", "hint": {"text": "And heal first.", "turns": 10}, "old_hint": "keep"}, False),
])
def test_an_old_hint_is_taken_off_when_it_is_over(coach, tmp_path, why, decision, ended):
    make_trial(tmp_path, [with_hint(t) for t in range(100, 110)])
    coach.read_new()
    assert 'Still on show, your hint of T104 (shown 6 times so far): "Push the boulder' in coach.briefing(why)
    coach.act(decision, why)
    assert (("hint_end",) in coach.sent) is ended
    if ended and decision["action"] == "hint":
        assert [s[0] for s in coach.sent] == ["hint_end", "hint"]


def test_no_hint_on_show_ends_nothing(coach, tmp_path):
    make_trial(tmp_path, [record(t) for t in range(100, 110)])
    coach.read_new()
    assert "Still on show" not in coach.briefing("ground opened")
    coach.act({"action": "none", "old_hint": "end"}, "ground opened")
    assert coach.sent == []


def test_the_coach_reads_the_games_own_text_of_a_turn(coach_mod):
    """"Choosing STRENGTH reports only that a message appeared": the player was shown "Can't use that here." """
    r = record(7, feedback="Chose STRENGTH: a message appeared.")
    r.setdefault("extra", {})["seen_text"] = ["Can't use\nthat here."]
    assert 'text on screen: "Can\'t use that here."' in coach_mod.digest_line(coach_mod.compact(r))
    assert "text on screen" not in coach_mod.digest_line(coach_mod.compact(record(8)))


def test_the_coach_reads_what_stood_in_the_way(coach_mod):
    r = record(9, feedback="Could not move right from (18,17) into (19,17).")
    r.setdefault("extra", {})["blocked_note"] = "A boulder is in the way at (19,17): (20,17) past it is not free."
    assert coach_mod.compact(r)["result"].endswith("into (19,17). A boulder is in the way at (19,17): (20,17) past it is not free.")
    assert coach_mod.compact(record(8))["result"] == "ok"
