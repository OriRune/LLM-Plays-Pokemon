"""WP8.53/WP8.54 probes: tools/probe_said_pressed.py and tools/probe_catch_facts.py, and their shared machinery
tools/probe_dp_replay.py, on made-up logs, canned replies and fake executors (no server, no ROM); then one ROM test
that makes a real source trial from the B8 save with a scripted model (a mismatch of said and pressed), builds the
said probe's point from it through the real loop in both arms, and scores canned replies by playing them.

A dry run must never build a model client: the client given is a function that fails if called.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from harness.core.config import load_config
from harness.core.interfaces import Button, Choose, Press

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import probe_catch_facts as cf  # noqa: E402
import probe_dp_replay as dp  # noqa: E402
import probe_said_pressed as sp  # noqa: E402


def reply(reasoning="r", *actions):
    return json.dumps({"reasoning": reasoning, "actions": list(actions) or [{"button": "A"}]})


def write_config(tmp_path, name="src.toml", extra="", rom="none.gba"):
    path = tmp_path / "cfg" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'[model]\nname = "scripted"\n[run]\nrom_path = "{rom}"\nbase_seed = 0\n'
                    '[help]\npreset = "full"\nnotes = false\nknowledge_base = true\nreflection = false\n' + extra)
    return path


# --------------------------------------------------------------------------------------
# Shared machinery
# --------------------------------------------------------------------------------------


def test_the_checkpoint_is_the_latest_before_the_turn_within_the_replay_limit():
    cps = [(100, Path("a/turn_000100.state")), (150, Path("a/turn_000150.state")), (160, Path("a/start/checkpoint.state"))]
    assert dp.pick_checkpoint(cps, 170, 60) == ((160, Path("a/start/checkpoint.state")), None)
    assert dp.pick_checkpoint(cps, 160, 60)[0][0] == 150                     # the checkpoint must be before the turn
    got, why = dp.pick_checkpoint(cps, 240, 60)
    assert got is None and "80 turns before it" in why
    assert dp.pick_checkpoint(cps, 100, 60) == (None, "no checkpoint before it")


def test_the_window_refuses_operator_turns_and_missing_replies_and_hands_back_attempts_first():
    log = {1: {"reply_raw": "r1", "attempts": [{"raw": "bad1"}]}, 2: {"reply_raw": "r2"}, 3: {"reply_raw": None},
           4: {"reply_raw": "r4", "intervention": {"kind": "hint"}}, 5: {"reply_raw": "r5", "extra": {"hints_shown": [1]}}}
    assert dp.window_problem(log, 1, 2) is None
    assert "no reply" in dp.window_problem(log, 1, 3) and "operator action (hint)" in dp.window_problem(log, 4, 4)
    assert "operator hint" in dp.window_problem(log, 5, 5) and "not in the log" in dp.window_problem(log, 6, 6)
    assert dp.replies_by_turn(log, 1, 3) == {1: ["bad1", "r1"], 2: ["r2"], 3: []}


def test_the_turn_replay_model_answers_by_turn_and_counts_calls_off_the_log():
    tr = dp.TurnTracker()
    m = dp.TurnReplayModel({5: ["bad", "good"], 6: ["six"]}, tr)
    tr("turn_start", {"turn": 5, "mode": "battle"})
    assert [m.complete([]).text for _ in range(3)] == ["bad", "good", dp.NOOP_REPLY]
    tr("turn_start", {"turn": 7, "mode": "overworld"})
    assert m.complete([]).text == dp.NOOP_REPLY and m.off_log == [5, 7] and tr.mode == "overworld"


def test_the_hybrid_model_replays_then_asks_the_client_for_a_few_decisions_while_the_battle_lasts():
    tr = dp.TurnTracker()
    client = dp.CannedClient(["live"])
    m = dp.HybridModel({9: ["logged9"]}, tr, live_from=10, client=client, config=load_config(ROOT / "configs" / "bench_strata_qwen4_mem_base.toml"),
                       decisions=2, seed_for=lambda t, i: 1000 + t * 10 + i, keep_going=lambda t: t.mode == "battle")
    tr("turn_start", {"turn": 9, "mode": "overworld"})
    assert m.complete([]).text == "logged9"
    tr("turn_start", {"turn": 10, "mode": "battle"})
    assert m.complete([]).text == "live" and m.complete([]).text == "live"         # a retry within the turn: same decision
    tr("turn_start", {"turn": 11, "mode": "battle"})
    assert m.complete([]).text == "live" and m.live_turns == [10, 11]
    tr("turn_start", {"turn": 12, "mode": "battle"})
    assert m.complete([]).text == dp.NOOP_REPLY and m.done                       # the decisions are used up
    assert [c["seed"] for c in m.calls] == [1100, 1101, 1110] and client.calls == 3
    m2 = dp.HybridModel({}, dp.TurnTracker(), live_from=1, client=client, config=m.config, decisions=3,
                        seed_for=lambda t, i: 0, keep_going=lambda t: t.mode == "battle")
    m2.tracker("turn_start", {"turn": 1, "mode": "overworld"})
    assert m2.complete([]).text == dp.NOOP_REPLY and m2.done and m2.live_turns == []   # the battle is over


def test_a_failed_live_call_ends_the_rollout_as_an_error():
    from harness.core.model_client import ModelError

    class Broken:
        def complete(self, *a, **k):
            raise ModelError("connection", "down")
    tr = dp.TurnTracker()
    cfg = load_config(ROOT / "configs" / "bench_strata_qwen4_mem_base.toml")
    m = dp.HybridModel({}, tr, live_from=1, client=Broken(), config=cfg, decisions=3, seed_for=lambda t, i: 0,
                       keep_going=lambda t: True, sleep=lambda s: None)
    tr("turn_start", {"turn": 1, "mode": "battle"})
    assert m.complete([]).text == dp.NOOP_REPLY and m.done and m.error


def test_arms_differ_in_the_switch_alone_and_a_config_that_cannot_carry_it_is_refused(tmp_path):
    src = load_config(write_config(tmp_path, extra="thinking_on_demand = false\n"))
    model = load_config(ROOT / "configs" / "bench_strata_qwen4_mem_base.toml")
    arms, diff = dp.derive_arms(src, model, "said_vs_pressed", rom="/x/rom.gba")
    assert diff == ["help.said_vs_pressed"] and arms["B"].help.said_vs_pressed and not arms["A"].help.said_vs_pressed
    assert arms["A"].model.name == model.model.name and not arms["A"].model.stream and not arms["A"].story.enabled
    assert arms["A"].run.checkpoint_interval == 1 and str(arms["A"].run.rom_path) == "/x/rom.gba"
    arms, diff = dp.derive_arms(src, model, "catch_facts", rom="/x/rom.gba", both={"help.battle_record": True})
    assert diff == ["help.catch_facts"] and arms["A"].help.battle_record and arms["B"].help.battle_record
    with pytest.raises(dp.ProbeError, match="differ in 1 keys"):
        dp.derive_arms(src, model, "said_vs_pressed", rom="/x", expect_diff=2)
    bare = tmp_path / "cfg" / "bare.toml"
    bare.write_text('[model]\nname = "s"\n[run]\nrom_path = "x"\n[help]\npreset = "full"\nnotes = true\nknowledge_base = false\n')
    with pytest.raises(dp.ProbeError, match="cannot carry catch_facts"):
        dp.derive_arms(load_config(bare), model, "catch_facts", rom="/x")


def test_the_paired_interval_is_fixed_by_its_seed():
    diffs = [0.0, 1 / 3, 2 / 3, 0.0, 1.0, -1 / 3]
    a = dp.paired_interval(diffs, seed=1, resamples=2000)
    assert a == dp.paired_interval(diffs, seed=1, resamples=2000) and a[0] < sum(diffs) / 6 < a[1]
    assert dp.paired_interval([], seed=1) is None
    assert dp.sign_counts(diffs) == {"plus": 3, "minus": 1, "same": 2, "p": pytest.approx(dp.ps.sign_test(3, 1))}


def test_goal_words_come_out_of_the_prompt_without_numbers_or_tags():
    prompt = ("## Goals set by the person running this game\n1. Catch a new pokemon\n\n## Your goals\n"
              "1. Reach Cerulean City [written turn 5, while in Route 4]\n2. Catch an Abra\n\n## Facts\nx")
    assert dp.clean_goal_words(prompt) == ["Catch a new pokemon", "Reach Cerulean City", "Catch an Abra"]


# --------------------------------------------------------------------------------------
# said_vs_pressed: selection, prompt check, scoring, report
# --------------------------------------------------------------------------------------


MOVES = [{"name": "Tackle", "pp": 10}, {"name": "Water Gun", "pp": 5}, {"name": "Bubble", "pp": 3}, {"name": "Withdraw", "pp": 0}]


def battle_facts(detail="battle_action_menu", who=1, moves=MOVES):
    return {"mode": "battle", "mode_detail": detail, "battle": {"is_trainer": False, "battlers": [
        {"side": "player", "position": 0, "absent": False, "personality": who, "moves": moves},
        {"side": "opponent", "position": 1, "absent": False, "species": "Magnemite"}]}}


def said_log(tmp_path, recs, name="run1"):
    trial = tmp_path / "runs" / name / "trial_1"
    trial.mkdir(parents=True)
    (trial / "turns.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n")
    (trial / "trial.json").write_text("{}")                  # a finished trial: live ones are not read
    return dp.read_log(trial)


def test_a_trial_still_being_played_is_not_read(tmp_path):
    said_log(tmp_path, [{"turn": 1, "facts": {}}], "done")
    live = tmp_path / "runs" / "live" / "trial_1"
    live.mkdir(parents=True)
    (live / "turns.jsonl").write_text("{}\n")
    assert [dp.rel_trial(t) for t in dp.trials(tmp_path / "runs")] == ["done/trial_1"]
    assert [dp.rel_trial(t) for t in dp.trials(tmp_path / "runs", finished=False)] == ["live/trial_1"]
    assert sp.select(tmp_path / "runs", log=lambda s: None)["funnel"]["trials_unfinished_skipped"] == 1


def test_the_keeper_over_a_log_finds_the_mismatch_and_its_next_decision(tmp_path):
    recs = [
        {"turn": 10, "facts": {"mode": "overworld"}, "reply_raw": reply("walk"), "feedback": "Walked 3 steps."},
        {"turn": 11, "facts": battle_facts(), "reply_raw": reply("I'll use FIGHT then pick Water Gun."),
         "feedback": "Chose FIGHT: the move list opened, then chose BUBBLE and the turn played out."},
        {"turn": 12, "facts": battle_facts(), "reply_raw": reply("Water Gun now"), "feedback": "chose TACKLE and the turn played out."},
        {"turn": 13, "facts": {"mode": "overworld"}, "reply_raw": reply("go"), "feedback": "x"},
    ]
    s = sp.scan_log(said_log(tmp_path, recs))
    assert s["mismatches"] == 1 and len(s["candidates"]) == 1
    c = s["candidates"][0]
    assert (c["mismatch_turn"], c["decision_turn"], c["said"], c["chosen"]) == (11, 12, "WATER GUN", "BUBBLE")
    assert c["line"] == "Last turn you said WATER GUN; the press chose BUBBLE." and c["battle_turns"] == [11, 12] and c["said_pp"] == 5


def test_a_logged_act_record_is_used_before_the_feedback_and_other_pokemon_wait():
    rec = {"facts": battle_facts(), "feedback": "chose TACKLE", "extra": {"said_vs_pressed": {"act": {"picks": [
        {"kind": "move", "labels": ["TACKLE", "BUBBLE"], "chosen": "BUBBLE", "who": 7}]}}}}
    assert [p["chosen"] for p in sp.log_picks(rec)] == ["BUBBLE"]
    rec2 = {"facts": battle_facts(), "feedback": "then BUBBLE has no PP left, so no move was used, then chose WATER GUN and the turn played out."}
    assert [p["chosen"] for p in sp.log_picks(rec2)] == ["BUBBLE", "WATER GUN"]
    assert sp.log_picks({"facts": {"mode": "overworld"}, "feedback": "chose TACKLE"}) == []


def test_design_battles_are_left_out_by_run_and_turn():
    assert sp.excluded("20261206-190256_Qwen4_resume_full/trial_1", [7804])
    assert not sp.excluded("20261206-190256_Qwen4_resume_full/trial_1", [7900])
    assert sp.excluded("bench/20261206-200528_qwen-qwen4-35b-a3b_b8_engineer_bernie_full/trial_1", [12])
    assert sp.excluded("20261130-1_gemma-4-12b-it_resume_full/trial_1", [1890, 1895])
    assert not sp.excluded("bench/20261207-100750_Qwen4_r1_route25_catch_full/trial_1", [8650])


def prompt_with(sections, system="S"):
    head = "\n\n".join(f"## {t}\n{b}" for t, b in sections.items())
    return f"=== SYSTEM ===\n{system}\n\n=== USER ===\n{head}\n"


def test_the_said_prompt_check_allows_the_line_and_the_memory_it_matches_and_nothing_else():
    line = "Last turn you said WATER GUN; the press chose BUBBLE."
    a = prompt_with({"Result of your last action": "Chose FIGHT.", "What you know that matches now": "- x", "Facts": "f"})
    b = prompt_with({"Result of your last action": f"Chose FIGHT. {line}", "What you know that matches now": "- x", "Facts": "f"})
    assert sp.prompt_difference(a, b, line) == (None, False)
    b2 = b.replace("- x", "- y")
    assert sp.prompt_difference(a, b2, line) == (None, True)
    assert "beyond the line" in sp.prompt_difference(a, b2.replace("\nf\n", "\ng\n"), line)[0]
    guessed = prompt_with({"Result of your last action": f"Chose FIGHT. {line}", "What you know that matches now": "- x",
                           "Things you guessed, not yet checked": "- g", "Facts": "f"})
    assert sp.prompt_difference(a, guessed, line) == (None, True)           # a memory section only one arm matched
    assert "not in B's prompt once" in sp.prompt_difference(a, a, line)[0]


def point(said="WATER GUN", moves=None):
    return {"id": "p1", "trial": "run1/trial_1", "turn": 12, "said": said,
            "moves": moves or [{"name": m["name"].upper(), "pp": m["pp"]} for m in MOVES], "menu": None}


def parsed_of(text):
    cfg = load_config(ROOT / "configs" / "bench_strata_qwen4_mem_base.toml")
    return dp.parse_like_loop(text, False, cfg)[0]


def test_the_said_verdict_reads_the_picks_of_the_act():
    p = point()
    good = sp.judge(p, parsed_of(reply("use WATER GUN", {"choose": "FIGHT"})), None,
                    {"picks": [{"chosen": "WATER GUN"}], "stop_event": None, "feedback": "chose WATER GUN"})
    assert good["named"] and not good["unusable"] and good["own_named"] and good["own_match"]
    other = sp.judge(p, parsed_of(reply("use TACKLE", {"button": "A"})), None, {"picks": [{"chosen": "TACKLE"}], "feedback": ""})
    assert not other["named"] and other["own_said"] == "TACKLE" and other["own_match"]
    zero = sp.judge(p, parsed_of(reply("try withdraw", {"button": "A"})), None,
                    {"picks": [{"chosen": "WITHDRAW"}], "feedback": "WITHDRAW has no PP left"})
    assert zero["unusable"] and not zero["named"]
    failed = sp.judge(p, parsed_of(reply("x", {"button": "B"})), None, {"picks": [], "stop_event": "choice_failed", "feedback": ""})
    assert failed["unusable"] and failed["why"] == "no move picked"
    invalid = sp.judge(p, None, "not_json: x", None)
    assert invalid == {"valid": False, "scorable": True, "named": False, "unusable": True, "why": "not_json: x"}
    crashed = sp.judge(p, parsed_of(reply("x")), None, {"exec_error": "Boom"})
    assert not crashed["scorable"]


def items_for(shares, measure="named"):
    """Made-up items: per point a dict arm -> list of verdict values."""
    out = []
    for pid, arms in shares.items():
        for arm, vals in arms.items():
            for k, v in enumerate(vals):
                out.append({"point": pid, "arm": arm, "k": k, "verdict": {"scorable": True, "valid": True, measure: v, "unusable": False}})
    return out


def test_the_said_report_needs_twenty_points_a_positive_lower_bound_and_no_more_unusable():
    pdata = {"points": [{"id": f"p{i}"} for i in range(25)], "funnel": {}}
    up = {f"p{i}": {"A": [False, False, False], "B": [True, True, i % 5 != 0]} for i in range(25)}
    text = sp.format_report({"items": items_for(up), "model": "m"}, pdata)
    assert "**Bar met.**" in text and "over 25 battles" in text
    flat = {f"p{i}": {"A": [False] * 3, "B": [i % 10 == 0, False, False]} for i in range(25)}
    assert "**Bar not met.**" in sp.format_report({"items": items_for(flat), "model": "m"}, pdata)
    few = {f"p{i}": {"A": [False] * 3, "B": [True] * 3} for i in range(5)}
    assert "Unproven: 5 battles" in sp.format_report({"items": items_for(few), "model": "m"}, pdata)


class FakeExec:
    rom = "none"

    def __call__(self, point, arm, presses):
        chose = "WATER GUN" if any(isinstance(a, Choose) and a.name.upper() == "WATER GUN" for a in presses) else "BUBBLE"
        return {"picks": [{"chosen": chose}], "executed": [], "feedback": "", "stop_event": None}


class ArmClient:
    """B's prompt holds the line: there it names Water Gun; A presses A on the list."""

    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, seed, thinking=None, **_kw):
        self.calls += 1
        text = json.dumps(messages)
        if "the press chose" in text:
            body = reply("use WATER GUN", {"choose": "FIGHT"}, {"choose": "WATER GUN"})
        else:
            body = reply("use WATER GUN", {"choose": "FIGHT"}, {"button": "A"})
        return dp.CannedClient([body]).complete(messages, seed=seed)


def fake_said_points(tmp_path, n=3):
    line = "Last turn you said WATER GUN; the press chose BUBBLE."
    pts = []
    for i in range(n):
        a = prompt_with({"Result of your last action": "Chose FIGHT.", "Facts": "f"})
        b = prompt_with({"Result of your last action": f"Chose FIGHT. {line}", "Facts": "f"})
        pts.append({**point(), "id": f"p{i}", "turn": 100 + i, "line": line, "decision_turn": 100 + i, "mismatch_turn": 99 + i,
                    "screen": "battle_action_menu", "checkpoint": {"turn": 90}, "chosen": "BUBBLE",
                    "config_diff": ["help.said_vs_pressed"],
                    "arms": {"A": {"prompt": a, "frame": None, "state": "x"}, "B": {"prompt": b, "frame": None, "state": "x"}}})
    return {"points": pts, "funnel": {"mismatches": 5}, "expect_diff": 1, "sources": {}, "selector": sp.SELECTOR}


def fake_probe(tmp_path, pdata, resume=False):
    probe = sp.Probe.__new__(sp.Probe)
    cfg = load_config(ROOT / "configs" / "bench_strata_qwen4_mem_base.toml")
    probe.points_data, probe.out, probe.log = pdata, tmp_path / "out", (lambda s: None)
    probe.points, probe.n, probe.rom, probe.model_cfg = pdata["points"], 3, "none", cfg
    probe.configs = {"run1/trial_1": {"A": cfg, "B": cfg}}
    header = {"manifest_sha1": dp.manifest_sha1(pdata), "model": "m", "n": 3}
    probe.results = dp.Results(probe.out / "results.json", header, resume=resume, log=lambda s: None)
    return probe


def test_a_said_run_samples_both_arms_with_the_same_seeds_and_resumes(tmp_path):
    pdata = fake_said_points(tmp_path)
    probe = fake_probe(tmp_path, pdata)
    client = ArmClient()
    assert probe.run(client, FakeExec(), sleep=lambda s: None, stop_after=5) == 3
    again = fake_probe(tmp_path, pdata, resume=True)
    assert again.run(client, FakeExec(), sleep=lambda s: None) == 0
    data = json.loads((tmp_path / "out" / "results.json").read_text())
    assert len(data["items"]) == 18 and client.calls == 18
    seeds = {(i["point"], i["k"], i["arm"]): i["seed"] for i in data["items"]}
    assert all(seeds[(p, k, "A")] == seeds[(p, k, "B")] for p, k, _ in seeds)
    assert all(i["verdict"]["named"] == (i["arm"] == "B") for i in data["items"])
    assert "B minus A +100.0 points over 3 battles" in sp.format_report(data, pdata)
    with pytest.raises(dp.ProbeError, match="another points.json"):
        fake_probe(tmp_path, {**pdata, "selector": "other"}, resume=True)


# --------------------------------------------------------------------------------------
# catch_facts: selection, measure, report
# --------------------------------------------------------------------------------------


NAMES = ["Oddish", "Abra", "Pidgey", "Weedle"]


def test_the_goal_rules():
    new = ["Catch a new pokemon"]
    assert cf.classify(new, "Oddish", NAMES)[0] is None
    assert cf.classify(new + ["Catch an Oddish"], "Oddish", NAMES)[0] == "a goal names the foe"
    assert cf.classify(new + ["Catch an Abra"], "Oddish", NAMES)[0] is None
    assert cf.classify(["Catch any Pokemon you see"], "Oddish", NAMES)[0] == "no new-species goal"
    fill = new + ["catch pokemon until you have a full party"]
    assert cf.classify(fill, "Oddish", NAMES)[0].startswith("a goal about a full party")
    assert cf.classify(fill, "Oddish", NAMES, party=6, rule="fill_done")[0] is None
    assert cf.classify(fill, "Oddish", NAMES, party=5, rule="fill_done")[0] == "a goal about a full party (party not full)"
    assert cf.classify(fill, "Oddish", NAMES, party=5, rule="fill_ok")[0] is None
    assert cf.classify(["Reach Cerulean"], "Oddish", NAMES)[0] == "no catch goal"


def wild_rec(turn, foe, party, goals, balls=5, mode="battle"):
    prompt = "=== SYSTEM ===\nS\n\n=== USER ===\n## Your goals\n" + "\n".join(f"{i + 1}. {g}" for i, g in enumerate(goals)) + "\n\n## Facts\nx\n"
    facts = {"mode": mode, "mode_detail": "battle_action_menu", "party": [{"species": s} for s in party],
             "snapshot": {"bag": {"Poké Balls": [{"name": "Poké Ball", "quantity": balls}]}}}
    if mode == "battle":
        facts["battle"] = {"is_trainer": False, "type_flags": 4, "battlers": [{"side": "opponent", "absent": False, "species": foe}]}
    return {"turn": turn, "facts": facts, "prompt": prompt, "reply_raw": reply("x")}


def test_catch_selection_finds_owned_and_control_battles_under_a_new_species_goal(tmp_path, monkeypatch):
    monkeypatch.setattr(cf, "species_names", lambda: NAMES)
    goals = ["Catch a new pokemon"]
    recs = [wild_rec(1, None, ["Oddish"], goals, mode="overworld"),
            wild_rec(2, "Oddish", ["Oddish"], goals), wild_rec(3, "Oddish", ["Oddish"], goals, balls=4),
            wild_rec(4, None, ["Oddish"], goals, balls=4, mode="overworld"),
            wild_rec(5, "Pidgey", ["Oddish"], goals, balls=4), wild_rec(6, None, ["Oddish"], goals, balls=4, mode="overworld"),
            wild_rec(7, "Weedle", ["Oddish"], goals + ["Catch pokemon until you have a full party"], balls=4)]
    lg = said_log(tmp_path, recs)
    s = cf.scan_log(lg, NAMES)
    assert s["wild"] == 3 and s["catch_goal"] == 3 and s["why_not"] == {"a goal about a full party": 1}
    owned = [c for c in s["candidates"] if c["owned"]]
    assert [c["decision_turn"] for c in owned] == [2] and owned[0]["logged_ball"] and owned[0]["model_turns"] == 2
    assert [c["decision_turn"] for c in s["candidates"] if not c["owned"]] == [5]
    sel = cf.select(tmp_path / "runs", bench=False, log=lambda s: None)
    assert sel["funnel"]["owned_eligible"] == 1 and sel["funnel"]["controls_eligible"] == 1
    assert list(sel["sources"]) == ["run1/trial_1"] and sel["sources"]["run1/trial_1"]["sha1"] == dp.log_sha1(lg.trial)


def test_catch_design_turns_are_only_the_games_not_the_bench_s():
    assert cf.excluded("20261206-215512_Qwen4-35B-A3B-UD-Q4_K_M_resume_full/trial_1", [8744])
    assert not cf.excluded("bench/20261207-100750_Qwen4-35B-A3B-UD-Q4_K_M_r1_route25_catch_full/trial_1", [8744])


def test_the_catch_prompt_check_wants_the_lines_in_the_facts_and_nothing_else():
    lines = ["Party: 5 of 6.", "This foe, Oddish: 1 in your party; not caught since turn 3."]
    a = prompt_with({"Facts": "Mode: battle\nOpponent: Oddish", "Your goals": "1. Catch a new pokemon"})
    b = prompt_with({"Facts": "Mode: battle\nOpponent: Oddish\n" + "\n".join(lines), "Your goals": "1. Catch a new pokemon"})
    assert cf.prompt_difference(a, b, lines) == (None, False)
    assert "lack the line" in cf.prompt_difference(a, a, lines)[0]
    c = b.replace("1. Catch a new pokemon", "1. Catch an Abra")
    assert "beyond the facts" in cf.prompt_difference(a, c, lines)[0]


def test_the_rollout_measure_counts_balls_spent_on_model_turns_in_the_battle():
    recs = {10: wild_rec(10, "Oddish", ["Oddish"], [], balls=5), 11: wild_rec(11, "Oddish", ["Oddish"], [], balls=4),
            12: wild_rec(12, None, ["Oddish", "Oddish"], [], balls=4, mode="overworld")}
    recs[11]["reply_raw"] = reply("my party is full so I can't catch it")
    m = cf.measure(recs, [10, 11])
    assert m["ball"] and m["balls_spent"] == 1 and m["battle_ended_after"] == 11 and m["full_party_claims"] == 1
    assert not cf.measure(recs, [11])["ball"]


def catch_items(owned, control):
    out = []
    for role, shares in (("owned", owned), ("control", control)):
        for pid, arms in shares.items():
            for arm, vals in arms.items():
                for k, v in enumerate(vals):
                    out.append({"point": f"{role}{pid}", "role": role, "arm": arm, "k": k, "scorable": True, "ball": v, "calls": []})
    return out


def test_the_catch_report_wants_twenty_battles_a_drop_below_zero_and_the_guard():
    pdata = {"points": [], "funnel": {}}
    owned = {i: {"A": [True, True, i % 4 != 0], "B": [False, False, False]} for i in range(22)}
    control = {i: {"A": [True, False, False], "B": [True, False, False]} for i in range(22)}
    text = cf.format_report({"items": catch_items(owned, control), "model": "m"}, pdata)
    assert "**Bar met; guard holds.**" in text
    broken = {i: {"A": [True, True, True], "B": [False, False, False]} for i in range(22)}
    assert "guard broken" in cf.format_report({"items": catch_items(owned, broken), "model": "m"}, pdata)
    few = {i: v for i, v in owned.items() if i < 5}
    assert "Unproven: 5 owned battles" in cf.format_report({"items": catch_items(few, {}), "model": "m"}, pdata)


def test_the_estimate_counts_the_logged_battle_lengths():
    est = cf.estimate([{"logged_model_turns": 1}, {"logged_model_turns": 7}], 3, 3, 10.0, 5.0)
    assert est == {"rollouts": 12, "calls_upper": 36, "calls_expected": 24, "hours": pytest.approx((24 * 10 + 12 * 5) / 3600)}


def test_dry_runs_with_no_points_send_nothing(tmp_path, capsys):
    (tmp_path / "runs").mkdir()
    out = tmp_path / "out"
    model = str(ROOT / "configs" / "bench_strata_qwen4_mem_base.toml")
    assert sp.main(["--model", model, "--runs", str(tmp_path / "runs"), "--out", str(out), "--select-only"], client=dp.no_server) == 0
    assert '"mismatches": 0' in capsys.readouterr().out
    assert cf.main(["--model", model, "--runs", str(tmp_path / "runs"), "--out", str(out), "--select-only"], client=dp.no_server) == 0


# --------------------------------------------------------------------------------------
# With the ROM: a real source trial, a real point, canned replies played
# --------------------------------------------------------------------------------------


@pytest.mark.rom
def test_said_probe_end_to_end_on_a_scripted_trial_from_the_b8_save(tmp_path, rom_path):
    save = ROOT / "states" / "bench" / "b8_engineer_bernie.state"
    cfg_path = write_config(tmp_path, rom=str(rom_path))
    cfg = load_config(cfg_path)
    first = json.loads(save.with_name(save.name + ".loop.json").read_text())["turn"] + 1
    replies = {first: [reply("I'll use FIGHT then pick Water Gun.", {"choose": "FIGHT"}, {"button": "DOWN"}, {"button": "A"})],
               first + 1: [reply("Water Gun again", {"choose": "FIGHT"}, {"button": "A"})]}
    tracker = dp.TurnTracker()
    dp.play(cfg, save, dp.TurnReplayModel(replies, tracker), tracker, 2, tmp_path / "runs")
    trial = next((tmp_path / "runs").glob("*/trial_1"))
    log = dp.read_log(trial)
    assert "chose BUBBLE" in log.records[0]["feedback"]
    out = tmp_path / "out"
    data = sp.build(tmp_path / "runs", out, cfg_path, bench=False, max_replay=60, expect_diff=1, rom=str(rom_path),
                    log=lambda s: None)
    assert data["funnel"]["used"] == 1, data["dropped"]
    p = data["points"][0]
    assert (p["mismatch_turn"], p["decision_turn"], p["said"], p["chosen"]) == (first, first + 1, "WATER GUN", "BUBBLE")
    assert p["line"] in p["arms"]["B"]["prompt"] and p["line"] not in p["arms"]["A"]["prompt"]
    assert p["checkpoint"]["turn"] == first - 1 and (out / p["arms"]["A"]["state"]).is_file()
    pdata = json.loads(json.dumps(data, default=str))
    probe = sp.Probe(pdata, out, tmp_path / "runs", cfg_path, n=1, rom=str(rom_path), resume=False, log=lambda s: None)
    canned = dp.CannedClient([reply("use WATER GUN", {"choose": "FIGHT"}, {"choose": "WATER GUN"})])
    assert probe.run(canned, sp.Executor(str(rom_path), probe.configs, out), sleep=lambda s: None) == 0
    items = probe.results.data["items"]
    assert len(items) == 2 and all(i["verdict"]["named"] for i in items), [i.get("exec") for i in items]
    assert all(i["exec"]["picks"][0]["chosen"] == "WATER GUN" for i in items)
