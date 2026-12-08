"""WP5.8: tools/probe_bundle_retreat.py, the B0 replay probe, on made-up logs, a fake capture and a canned client (no
server, no ROM), and one ROM test that plays two real turns of a real save on logged replies.

``--dry-run`` must work with no model server: a test builds the client from a function that fails if called.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from harness.core.config import load_config
from harness.core.interfaces import GoTo, Scenario
from harness.core.model_client import ModelResponse
from harness.gen3.scenarios import BenchTest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import bench_pairs as bp  # noqa: E402
import probe_bundle_retreat as pb  # noqa: E402


# --------------------------------------------------------------------------------------
# Made-up logs and prompts
# --------------------------------------------------------------------------------------


def reply(*actions, **extra):
    return json.dumps({"reasoning": "r", "actions": list(actions), **extra})


def rec(turn, *, free=True, reply_raw="X", attempts=(), skipped=False, intervention=None, invalid=None):
    return {"turn": turn, "facts": {"mode_detail": "free" if free else "battle_action_menu", "location": "Route 4"},
            "reply_raw": reply_raw, "attempts": [{"raw": a} for a in attempts], "skipped": skipped,
            "intervention": intervention, "invalid_reason": invalid, "actions": [{"button": "UP", "count": 1}]}


def logged(sections: dict[str, str], system="You play a game.") -> str:
    head = "\n\n".join(f"## {t}\n{b}" for t, b in sections.items())
    return f"=== SYSTEM ===\n{system}\n\n=== USER ===\n{head}\n"


BASE = {"Facts": "Location: Route 4", "Your goals": "1. Reach Cerulean City"}
BUNDLE = {**BASE, "What you have learned in this game": "Water Gun hit Rattata.",
          "What you did earlier": "Turns 1-40: Route 4 (40 turns)."}


# --------------------------------------------------------------------------------------
# The window
# --------------------------------------------------------------------------------------


def test_the_window_takes_the_first_free_turn_and_the_next_ones_and_the_replies_in_order():
    records = {41: rec(41, reply_raw="r41"), 42: rec(42, free=False, reply_raw="r42", attempts=["bad42"]),
               43: rec(43, reply_raw="r43"), 44: rec(44, reply_raw="r44"), 45: rec(45, reply_raw="r45"),
               46: rec(46, reply_raw="r46")}
    w = pb.select_window(records, 41, 3)
    assert w.decision_turns == [41, 43, 44] and w.last_turn == 44 and w.cut is None
    assert w.replies == ["r41", "bad42", "r42", "r43", "r44"]              # a rejected attempt is asked for first
    w1 = pb.select_window(records, 42, 2)
    assert w1.decision_turns == [43, 44] and w1.replies == ["bad42", "r42", "r43", "r44"]


def test_the_window_stops_where_the_log_cannot_be_replayed():
    base = {41: rec(41), 42: rec(42), 43: rec(43, intervention={"kind": "hint"}), 44: rec(44)}
    w = pb.select_window(base, 41, 4)
    assert w.decision_turns == [41, 42] and "operator action (hint)" in w.cut and w.last_turn == 42
    assert pb.select_window({41: rec(41), 42: rec(42, reply_raw=None)}, 41, 3).cut.startswith("turn 42 has no reply")
    assert pb.select_window({41: rec(41)}, 41, 3).cut == "turn 42 is not in the log"
    empty = pb.select_window({41: rec(41, free=False)}, 41, 2)
    assert empty.decision_turns == [] and empty.replies == []
    skipped = pb.select_window({41: rec(41, skipped=True, invalid="not_json"), 42: rec(42)}, 41, 1)
    assert skipped.decision_turns == [42] and len(skipped.replies) == 2         # a skipped turn is replayed but is not a decision


def test_the_replay_model_hands_back_the_logged_replies_then_a_harmless_one():
    m = pb.ReplayModel(["a", "b"])
    got = [m.complete([], seed=1, thinking="off").text for _ in range(3)]
    assert got[:2] == ["a", "b"] and json.loads(got[2])["actions"] == [{"button": "B"}] and m.exhausted == 1
    assert isinstance(m.complete([], seed=2), ModelResponse)


# --------------------------------------------------------------------------------------
# Sections and leaks
# --------------------------------------------------------------------------------------


def test_sections_and_their_differences():
    a, b = logged(BASE), logged(BUNDLE)
    assert list(pb.sections_of(a)) == ["Facts", "Your goals"]
    d = pb.section_diff(a, b)
    assert d == {"only_in_first": [], "only_in_second": ["What you did earlier", "What you have learned in this game"], "changed": []}
    c = pb.section_diff(a, logged({**BASE, "Your goals": "1. Reach Cerulean City\n2. Catch a Pokemon"}))
    assert c["changed"] == ["Your goals"] and not c["only_in_second"]


def test_leaks_name_a_bench_label_or_a_recap_of_turns_not_yet_past():
    assert pb.leaks(logged(BUNDLE), 41) == []
    assert pb.leaks(logged({**BUNDLE, "What you did earlier": "Turns 1-40: x. Milestones reached: entered:MAP_MT_MOON_1F"}), 41) \
        == ["mentions 'entered:'", "mentions 'Milestones reached:'"]
    late = pb.leaks(logged({**BUNDLE, "What you did earlier": "Turns 41-90: Route 4"}), 45)
    assert late == ["a recap of turns 41-90 is shown on turn 45"]
    assert pb.leaks(logged({**BUNDLE, "What you did earlier": "Turns 41-44: Route 4"}), 45) == []


def test_the_aim_measure():
    here = {"known": True, "in": False, "hops": 2, "steps": 9, "map": "3.20"}
    assert pb.aims_back(here, {"known": True, "in": True, "hops": 0}) == (True, "entered the target place")
    assert pb.aims_back(here, {**here, "hops": 1}) == (True, "exits away 2 -> 1")
    assert pb.aims_back(here, {**here, "steps": 4})[0] is True                                  # same map, a shorter walk to the exit
    assert pb.aims_back(here, {**here, "steps": 12})[0] is False and pb.aims_back(here, {**here, "hops": 3})[0] is False
    assert pb.aims_back(here, {**here, "map": "3.21", "steps": 1})[0] is False                  # another map, same count: no
    assert pb.aims_back(here, {"known": True, "in": False, "hops": None})[0] is False
    assert pb.aims_back({"known": False, "why": "no place"}, here) == (None, "no place")
    assert pb.aims_back({"known": True, "in": True}, here)[0] is None and pb.aims_back({"known": True, "in": False, "hops": None}, here)[0] is None


# --------------------------------------------------------------------------------------
# Points, sampling, report on a fake capture
# --------------------------------------------------------------------------------------


def make_config(tmp_path, name, extra=""):
    path = tmp_path / "cfg" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('[model]\nname = "scripted"\n[run]\nrom_path = "none.gba"\nbase_seed = 0\n'
                    '[help]\npreset = "full"\nnotes = false\nknowledge_base = true\nreflection = false\npathfinder = true\n' + extra)
    return path


class World:
    """Made-up retreat tests with a source log and a fake capture whose prompts differ by arm."""

    def __init__(self, tmp_path, monkeypatch, n_tests=3, decisions=2, leak_turn=None, differ_turn=None):
        self.tmp = tmp_path
        self.y0 = make_config(tmp_path, "y0.toml")
        self.y1 = make_config(tmp_path, "y1.toml", "intent = true\n")
        self.paths = {"Y0": self.y0, "Y1": self.y1}
        self.configs = {a: load_config(p) for a, p in self.paths.items()}
        self.tests, self.sources = [], {}
        self.leak_turn, self.differ_turn = leak_turn, differ_turn
        for i in range(1, n_tests + 1):
            state = tmp_path / "saves" / f"r{i}.state"
            state.parent.mkdir(parents=True, exist_ok=True)
            state.write_bytes(f"save {i}".encode())
            state.with_name(state.name + ".loop.json").write_text(json.dumps({"turn": 100 * i}))
            self.tests.append(BenchTest(f"R{i}B", "retreat", True, Scenario(f"r{i}b_scn", "r", state, "entered_now:X", 60)))
            trial = tmp_path / "src" / f"r{i}" / "trial_1"
            trial.mkdir(parents=True)
            records = [rec(100 * i + k + 1, free=(k % 2 == 0), reply_raw=reply({"button": "UP"})) for k in range(2 * decisions + 3)]
            (trial / "turns.jsonl").write_text("\n".join(json.dumps(r) for r in records) + "\n")
            self.sources[f"R{i}B"] = str(trial)
        monkeypatch.setattr(bp, "bench_tests", lambda: list(self.tests))

    def capture(self, arm, config, start, window, workdir):
        out = {}
        for t in window.decision_turns:
            state = Path(workdir) / arm / f"s{t}.state"
            state.parent.mkdir(parents=True, exist_ok=True)
            state.write_bytes(f"{arm} {t}".encode())
            sections = dict(BUNDLE if arm == "Y1" else BASE)
            facts = {"location": "Route 4", "mode_detail": "free", "snapshot": {"x": 5 + (arm == "Y1" and t == self.differ_turn)}}
            if arm == "Y1" and t == self.leak_turn:
                sections["What you did earlier"] = "Turns 1-999: all of it"
            out[t] = {"prompt": logged(sections), "facts": facts, "state": state, "frame": None, "skipped": False,
                      "actions": [{"button": "UP"}]}
        return out

    def points(self, out, n=2):
        return pb.build_points(self.tests, self.configs, out, from_runs=self.tmp / "runs", n_decisions=n, target=pb.DEFAULT_TARGET,
                               sources=self.sources, capture=self.capture, log=lambda s: None, upscale_frame=lambda f, c: None)


def test_points_come_from_the_window_of_each_test(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    data = w.points(tmp_path / "out")
    assert [p["id"] for p in data["points"]] == ["r1b_t101", "r1b_t103", "r2b_t201", "r2b_t203", "r3b_t301", "r3b_t303"]
    p = data["points"][0]
    assert p["test"] == "R1B" and p["first_turn"] == 101 and p["index"] == 0 and p["location"] == "Route 4"
    assert p["sections"]["only_in_second"] == ["What you did earlier", "What you have learned in this game"]
    assert p["arms"]["Y1"]["prompt_sha1"] != p["arms"]["Y0"]["prompt_sha1"] and p["arms"]["Y1"]["tokens_est"] > p["arms"]["Y0"]["tokens_est"]
    assert (tmp_path / "out" / p["arms"]["Y0"]["state"]).is_file()                         # the state is kept after the temp folder goes
    assert p["start_files"]["state"] == bp.sha1_file(w.tests[0].scenario.state_path) and data["dropped"] == []


def test_a_point_is_dropped_for_a_leak_and_for_arms_that_played_different_games(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, n_tests=1, leak_turn=101, differ_turn=103)
    data = w.points(tmp_path / "out")
    assert data["points"] == []
    why = {d["point"]: d for d in data["dropped"]}
    assert why["r1b_t101"]["why"] == "leak" and "Y1" in why["r1b_t101"]["leaks"]
    assert why["r1b_t103"]["why"] == "the arms' games differ at this turn"


def test_a_test_with_no_free_turn_is_dropped_and_a_missing_recipe_is_told(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, n_tests=1)
    trial = Path(w.sources["R1B"])
    (trial / "turns.jsonl").write_text(json.dumps(rec(101, free=False)) + "\n")
    data = w.points(tmp_path / "out")
    assert data["points"] == [] and data["dropped"][0]["test"] == "R1B"
    with pytest.raises(bp.PairsError, match="no recipe"):
        pb.source_records(w.tests[0], tmp_path)


class FakeClient:
    """Replies by arm: Y1 walks back in, Y0 does not (the prompt's goals differ by section)."""

    def __init__(self, back_in_y1=1.0, back_in_y0=0.0):
        self.calls = 0
        self.rates = {"Y1": back_in_y1, "Y0": back_in_y0}

    def complete(self, messages, *, seed, thinking=None, **_kw):
        self.calls += 1
        text = messages[1]["content"][0]["text"]
        arm = "Y1" if "What you did earlier" in text else "Y0"
        goes = (seed % 100) / 100 < self.rates[arm]
        body = reply({"go_to": pb.DEFAULT_TARGET}) if goes else reply({"button": "UP"})
        return ModelResponse(text=body, thinking="", thinking_source="none", truncated=False, finish_reason="stop",
                             prompt_tokens=500, completion_tokens=30, cached_tokens=None, server_timings=None,
                             latency_s=0.0, attempts=1, raw="")


def fake_executor(point, arm, presses):
    aims = any(isinstance(a, GoTo) for a in presses)
    return {"actions_text": "x", "executed": [], "feedback": "f", "stop_event": None, "before": {}, "after": {}, "aims_back": aims,
            "why": "went" if aims else "stayed"}


def probe_for(w, out, n=2, resume=False):
    data = json.loads((out / "points.json").read_text())
    return pb.Probe(w.configs, w.paths, out, data, n=n, resume=resume, log=lambda s: None)


def write_points(w, out, n=2):
    out.mkdir(parents=True, exist_ok=True)
    (out / "points.json").write_text(json.dumps(w.points(out, n)))


def test_a_run_samples_every_point_and_arm_and_scores_each_reply(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, decisions=3)
    out = tmp_path / "out"
    write_points(w, out, n=3)
    probe = probe_for(w, out, n=3)
    client = FakeClient()
    assert probe.run(client, fake_executor, sleep=lambda s: None) == 0
    assert client.calls == 9 * 2 * 3 and len(probe.data["items"]) == 54
    data = json.loads((out / "results.json").read_text())
    y1 = [i for i in data["items"] if i["arm"] == "Y1"]
    assert all(i["verdict"] == {"valid": True, "aims_back": True, "scorable": True, "why": "went"} for i in y1)
    assert all(not i["verdict"]["aims_back"] for i in data["items"] if i["arm"] == "Y0")
    seeds = {(i["point"], i["k"]): i["seed"] for i in data["items"] if i["arm"] == "Y0"}
    assert seeds == {(i["point"], i["k"]): i["seed"] for i in y1}                   # the same seeds for both arms
    text = pb.format_report(data)
    assert "Y1 minus Y0: +100 points" in text and "B0 bar met: B1 may be run." in text
    assert data["configs"]["Y1"]["sha1"] == bp.sha1_file(w.y1) and "bar" in data


def test_the_bar_needs_twenty_points_and_a_sign_test(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, decisions=3)
    out = tmp_path / "out"
    write_points(w, out, n=3)
    probe = probe_for(w, out, n=3)
    probe.run(FakeClient(back_in_y1=0.5, back_in_y0=0.5), fake_executor, sleep=lambda s: None)
    assert "B0 bar not met: B1 is not run." in pb.format_report(probe.data)
    # a 10-point gain does not clear the 20-point bar even when every turn leans the same way
    assert pb.BAR == 0.20
    sign = pb.turn_sign([{"point": "a", "arm": "Y0", "verdict": {"scorable": True, "aims_back": False}},
                         {"point": "a", "arm": "Y1", "verdict": {"scorable": True, "aims_back": True}}], "Y1", "Y0")
    assert sign["plus"] == 1 and sign["minus"] == 0 and sign["p"] == pytest.approx(1.0)


def test_an_unscorable_or_invalid_reply_is_not_an_aim(tmp_path, monkeypatch):
    assert pb.judge(None, "not_json: x", None) == {"valid": False, "aims_back": False, "scorable": True, "why": "not_json: x"}
    from harness.core.reply import parse_reply
    parsed = parse_reply(reply({"button": "UP"}))
    assert pb.judge(parsed, None, {"aims_back": None, "why": "no way"}) == {"valid": True, "aims_back": False, "scorable": False, "why": "no way"}
    assert pb.judge(parsed, None, {"exec_error": "boom"})["scorable"] is False
    items = [{"arm": "Y0", "verdict": {"scorable": False, "aims_back": False}}, {"arm": "Y0", "verdict": {"scorable": True, "aims_back": True}}]
    assert pb.share(items, "Y0") == (1, 1)


def test_a_crashed_run_resumes_with_nothing_sent_twice(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    out = tmp_path / "out"
    write_points(w, out)
    p1 = probe_for(w, out)
    assert p1.run(FakeClient(), fake_executor, sleep=lambda s: None, stop_after=5) == 3
    assert len(json.loads((out / "results.json").read_text())["items"]) == 5
    with pytest.raises(FileExistsError):
        probe_for(w, out)                                              # a results file is never overwritten
    p2 = probe_for(w, out, resume=True)
    c2 = FakeClient()
    assert p2.run(c2, fake_executor, sleep=lambda s: None) == 0 and c2.calls == 6 * 2 * 2 - 5
    keys = [(i["point"], i["arm"], i["k"]) for i in p2.data["items"]]
    assert len(keys) == len(set(keys)) == 24


def test_server_errors_are_recorded_and_stop_the_run_after_five_in_a_row(tmp_path, monkeypatch):
    from harness.core.model_client import ModelError
    w = World(tmp_path, monkeypatch)
    out = tmp_path / "out"
    write_points(w, out)

    class Down:
        def complete(self, *a, **k):
            raise ModelError("connection", "down")

    p = probe_for(w, out)
    assert p.run(Down(), fake_executor, sleep=lambda s: None) == 1
    assert p.data["errors"] == 5 and all(i.get("error") for i in p.data["items"])
    again = probe_for(w, out, resume=True)
    assert again.run(FakeClient(), fake_executor, sleep=lambda s: None) == 0 and not any(i.get("error") for i in again.data["items"])


# --------------------------------------------------------------------------------------
# The command, and --dry-run with no server
# --------------------------------------------------------------------------------------


def test_dry_run_builds_checks_and_plays_canned_replies_without_a_server(tmp_path, monkeypatch, capsys):
    w = World(tmp_path, monkeypatch)
    import harness.core.model_client as mc

    def forbidden(*a, **k):
        raise AssertionError("the dry run asked for a model client")

    monkeypatch.setattr(mc, "ModelClient", forbidden)
    out = tmp_path / "out"
    argv = ["--tests", "R1B,R2B", "--arms", f"Y0={w.y0},Y1={w.y1}", "--out", str(out), "--n", "2", "--decision-turns", "2",
            "--source", f"R1B={w.sources['R1B']}", "--source", f"R2B={w.sources['R2B']}", "--dry-run", "--rom", str(tmp_path / "no.gba")]
    code = pb.main(argv, executor=fake_executor, capture=w.capture, upscale_frame=lambda f, c: None)
    text = capsys.readouterr().out
    assert code == 0
    assert "Decision turns (4)" in text and "Config differences Y0 -> Y1: help.intent" in text
    assert "Canned run: stopped after 8 replies" in text and "16 replies, 16 distinct, 16 planned" in text
    assert "only in Y1: What you did earlier" in text or "only in Y1" in text
    assert "(canned: no verdict)" in text and "canned replies: a test of the machinery" in text
    assert (out / "points.json").is_file() and not (out / "results.json").exists()      # nothing was sampled or kept
    assert "4 decision turns x 2 arms x 2 samples = 16 calls" in text


def test_dry_run_flags_a_difference_that_is_not_the_bundle(tmp_path, monkeypatch, capsys):
    w = World(tmp_path, monkeypatch)
    w.y1.write_text(w.y1.read_text() + 'commentary = true\n')
    out = tmp_path / "out"
    argv = ["--tests", "R1B", "--arms", f"Y0={w.y0},Y1={w.y1}", "--out", str(out), "--decision-turns", "2",
            "--source", f"R1B={w.sources['R1B']}", "--dry-run"]
    assert pb.main(argv, executor=fake_executor, capture=w.capture, upscale_frame=lambda f, c: None) == 1
    assert "NOT only the bundle's values" in capsys.readouterr().out


def test_report_and_a_real_run_through_main(tmp_path, monkeypatch, capsys):
    w = World(tmp_path, monkeypatch, decisions=3)
    out = tmp_path / "out"
    argv = ["--tests", "R1B,R2B,R3B", "--arms", f"Y0={w.y0},Y1={w.y1}", "--out", str(out), "--n", "2", "--decision-turns", "3",
            "--source", f"R1B={w.sources['R1B']}", "--source", f"R2B={w.sources['R2B']}", "--source", f"R3B={w.sources['R3B']}"]
    assert pb.main(argv, client=FakeClient(), executor=fake_executor, capture=w.capture, upscale_frame=lambda f, c: None) == 0
    assert "B0 bar met" in capsys.readouterr().out
    assert pb.main(["--out", str(out), "--report"]) == 0
    assert "9 decision turns" in capsys.readouterr().out
    assert pb.main(argv, client=FakeClient(), executor=fake_executor, capture=w.capture, upscale_frame=lambda f, c: None) == 2     # no overwrite
    assert pb.main([*argv, "--resume"], client=FakeClient(), executor=fake_executor, capture=w.capture,
                   upscale_frame=lambda f, c: None) == 0                                                                           # nothing left to send


def test_the_groups_come_from_the_bench_table(tmp_path, monkeypatch, capsys):
    w = World(tmp_path, monkeypatch, n_tests=2)
    assert [t.id for t in bp.pick_tests("retreat", None)] == ["R1B", "R2B"]
    out = tmp_path / "out"
    assert pb.main(["--groups", "nothing", "--out", str(out), "--arms", f"Y0={w.y0},Y1={w.y1}"], executor=fake_executor) == 2
    assert "no bench test is in group 'nothing'" in capsys.readouterr().err


# --------------------------------------------------------------------------------------
# With the ROM: two real turns of a real save on logged replies, then a real aim
# --------------------------------------------------------------------------------------


@pytest.mark.rom
def test_capture_plays_a_real_save_on_logged_replies_and_keeps_each_decision_state(tmp_path, rom_path):
    from harness.core.interfaces import Button, Press
    start = ROOT / "states" / "bench" / "e4_starter.state"
    base = f'[model]\nname = "scripted"\n[run]\nrom_path = "{rom_path}"\nbase_seed = 0\n' \
           '[help]\npreset = "full"\nnotes = false\nknowledge_base = true\nreflection = false\npathfinder = true\n'
    cfg = tmp_path / "a.toml"
    cfg.write_text(base)
    cfg2 = tmp_path / "b.toml"
    cfg2.write_text(base + "intent = true\n")
    configs = {"Y0": load_config(cfg), "Y1": load_config(cfg2)}
    window = pb.Window(51, [51, 52, 53], [reply({"button": "B"})] * 3, 53)
    got = {arm: pb.capture_arm(arm, c, start, window, tmp_path / "cap" / arm) for arm, c in configs.items()}
    for arm, caught in got.items():
        assert sorted(caught) == [51, 52, 53] and "Find Professor Oak" in caught[51]["prompt"] and not caught[52]["skipped"]
        assert all(Path(c["state"]).is_file() and Path(str(c["state"]) + ".loop.json").is_file() for c in caught.values())
        assert json.loads(Path(str(caught[52]["state"]) + ".loop.json").read_text())["turn"] == 51        # begins after turn 51
    assert pb.ps.facts_key(got["Y0"][53]["facts"]) == pb.ps.facts_key(got["Y1"][53]["facts"])             # one game
    assert "Your current step" not in got["Y0"][51]["prompt"]
    # the saved state of turn 52 is a state the executor can restore and play
    ex = pb.Executor(str(rom_path), configs)
    res = ex.run({"id": "e4_t52", "target": "Professor Oak", "arms": {"Y0": {"state": str(Path(got["Y0"][52]["state"]))}}},
                 "Y0", [Press(Button.B)], Path("/"))
    assert "aims_back" in res and "before" in res and res["before"].get("known") in (True, False)
