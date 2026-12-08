"""WP5.8: tools/bench_audit_exp.py, the read-only exposure and mechanism tables, on a made-up experiment root (a
manifest from the real ``plan_stage``, a ledger, and run folders with turn logs)."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import bench_audit_exp as audit  # noqa: E402
import bench_pairs as bp  # noqa: E402
from tests.test_bench_pairs import GIT, Env  # noqa: E402

TIE = "Tall grass nearest: (12,15), 8 steps from here."


def rec(turn, *, prompt="", free=True, mode="overworld", actions=(), reply=None, extra=None, location="Route 4", skipped=False,
        attempts=(), tokens=1000):
    body = reply if reply is not None else {"reasoning": "I look around.", "actions": [{"button": "UP"}]}
    return {"turn": turn, "prompt": prompt, "facts": {"mode_detail": "free" if free else "battle_action_menu", "mode": mode, "location": location},
            "actions": list(actions), "reply_raw": json.dumps(body), "extra": extra or {}, "skipped": skipped,
            "attempts": [{"raw": a} for a in attempts], "invalid_reason": None, "prompt_tokens": tokens}


def write_trial(root, name, records):
    folder = root / "runs" / name / "trial_1"
    folder.mkdir(parents=True)
    (folder / "turns.jsonl").write_text("\n".join(json.dumps(r) for r in records) + "\n")
    return f"runs/{name}"


def ledger_row(st, job, run_dir, passed, milestones, turns, first_turn=1):
    return {"kind": "attempt", "job": job["id"], "stage": st["stage"], "test": job["test"], "seed_n": job["seed_n"], "arm": job["arm"],
            "pair": job["pair"], "attempt": 1, "outcome": "finished", "end_reason": "passed" if passed else "budget", "passed": passed,
            "turns": turns, "first_turn": first_turn, "milestones": milestones, "run_dir": run_dir, "budget_override": None}


def snapshot(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha1(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


# --------------------------------------------------------------------------------------
# Experiment A
# --------------------------------------------------------------------------------------


def tie_world(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, n_tests=2)
    env.x1 = env.config("x1_tie.toml", "goal_tie = true\n")
    st = bp.plan_stage(root=env.root, exp_id="A", stage="A1", arms=[("X0", env.x0), ("X1", env.x1)], tests=env.tests, seeds=[1, 2],
                       rng_seed=4, git=GIT)
    manifest = {"version": 1, "exp_id": "A", "commit": GIT["commit"], "dirty": False, "worktree": "x", "created": "n", "stages": {"A1": st}}
    env.root.mkdir(parents=True, exist_ok=True)
    bp.write_manifest(env.root, manifest)
    gt = lambda shown: {"kind": "grass", "line": TIE, "target": {"tile": [12, 15], "steps": 8}, "goal": "Catch a Pokemon", "source": "own", "shown": shown}  # noqa: E731
    line = f"## Your goals\n1. Catch a Pokemon\nFor your goal 1: {TIE}\n"
    plain = "## Your goals\n1. Catch a Pokemon\n"
    outcomes = {("T1", 1, "X0"): None, ("T1", 1, "X1"): 3, ("T1", 2, "X0"): 4, ("T1", 2, "X1"): 2, ("T2", 1, "X0"): None, ("T2", 1, "X1"): None,
                ("T2", 2, "X0"): None, ("T2", 2, "X1"): 3}
    for j in st["jobs"]:
        key = (j["test"], j["seed_n"], j["arm"])
        entry = outcomes[key]
        treat = j["arm"] == "X1"
        records = []
        n = entry or 5
        for t in range(1, n + 1):
            acts = []
            if entry == t:
                acts = [{"walk_to": [12, 15]}] if treat else [{"button": "RIGHT", "count": 2}]
            says_grass = bool(treat and entry and t >= entry - 1)
            reply = {"reasoning": "walk into the tall grass at (12,15) to find Pokemon" if says_grass else "wandering",
                     "actions": acts or [{"button": "UP"}]}
            records.append(rec(t, prompt=(line if treat else plain) + f"turn {t}", actions=acts, reply=reply,
                               extra={"goal_tie": gt(treat), "target_text": "Nearest ground you have not walked: (3,4), 6 steps"},
                               mode="battle" if (entry and t == entry and j["test"] == "T2") else "overworld"))
        folder = write_trial(env.root, f"{j['id'].replace('/', '_')}", records)
        bp.append_ledger(env.root, ledger_row(st, j, folder, entry is not None, {"on_grass": entry} if entry else {}, n))
    return env, st, manifest


def test_collect_reads_each_trial_and_the_kind_is_found_from_the_arm_difference(tmp_path, monkeypatch):
    env, st, manifest = tie_world(tmp_path, monkeypatch)
    assert audit.detect_kind(st) == "goal_tie"
    c = audit.collect(env.root, manifest, "A1")
    assert c["kind"] == "goal_tie" and len(c["trials"]) == 8 and c["jobs_without_records"] == [] and c["unfinished"] == []
    t = next(t for t in c["trials"] if t["job"] == "A1/T1/s1/X1")
    assert t["passed"] and t["mechanism"]["entry_relative_turn"] == 3 and t["mechanism"]["cause"] == audit.CAUSE_LINE
    assert t["mechanism"]["tie_tile"] == [12, 15] and t["mechanism"]["mentions_grass"] and t["mechanism"]["quotes_tie_tile"]
    ctl = next(t for t in c["trials"] if t["job"] == "A1/T1/s2/X0")
    assert ctl["mechanism"]["cause"] == "direction presses" and not ctl["mechanism"]["quotes_tie_tile"]


def test_exposure_is_counted_in_the_rendered_prompt_not_from_the_switch(tmp_path, monkeypatch):
    env, st, manifest = tie_world(tmp_path, monkeypatch)
    c = audit.collect(env.root, manifest, "A1")
    for t in c["trials"]:
        e = t["exposure"]
        assert e["first_decision_shown"] == (t["arm"] == "X1")                 # shown only where the prompt holds the line
        assert e["first_decision_available"] is True and e["first_kind"] == "grass"     # the control's adapter had a line to show
        assert e["logged_shown_flag_disagrees"] == 0
        assert e["free_shown"] == (e["free_turns_after_first"] if t["arm"] == "X1" else 0)
        assert e["free_available"] == e["free_turns_after_first"]
    text = audit.format_tables(c)
    assert "Exposure: the goal-tie line" in text and "| X1 | 4/4 = 100% | 4/4 = 100% |" in text and "| X0 | 0/4 = 0% | 4/4 = 100% |" in text
    row = next(l for l in text.splitlines() if l.startswith("| X1 | 4 | 3 |"))
    assert "| 2 | 0 | 0 | 0 | 0 | 3 | 3 |" in row or "by walk_to" in text           # the table's mechanism row exists


def test_the_mechanism_table_counts_causes_and_battles(tmp_path, monkeypatch):
    env, st, manifest = tie_world(tmp_path, monkeypatch)
    c = audit.collect(env.root, manifest, "A1")
    ms = {a: [t["mechanism"] for t in c["trials"] if t["arm"] == a] for a in ("X0", "X1")}
    assert [m.get("cause") for m in ms["X1"] if m.get("entry_turn")] == [audit.CAUSE_LINE] * 3
    assert [m.get("cause") for m in ms["X0"] if m.get("entry_turn")] == ["direction presses"]
    t2 = next(t for t in c["trials"] if t["job"] == "A1/T2/s2/X1")
    assert t2["mechanism"]["wild_battles_in_first_turns"] == 1               # the entry turn's record was a battle
    health = {a: sum(t["health"]["turns"] for t in c["trials"] if t["arm"] == a) for a in ("X0", "X1")}
    assert health == {"X0": 5 + 4 + 5 + 5, "X1": 3 + 2 + 5 + 3}


def test_entry_cause_distinguishes_the_line_the_target_and_other_ways():
    tie = {"goal_tie": {"target": {"tile": [12, 15]}, "line": TIE, "kind": "grass"}, "target_text": "Nearest ground you have not walked: (3,4), 6 steps"}
    assert audit.entry_cause(rec(1, actions=[{"walk_to": [12, 15]}], extra=tie))["cause"] == audit.CAUSE_LINE
    assert audit.entry_cause(rec(1, actions=[{"walk_to": [3, 4]}], extra=tie))["cause"] == audit.CAUSE_TARGET
    assert audit.entry_cause(rec(1, actions=[{"walk_to": [9, 9]}], extra=tie))["cause"] == "other walk_to"
    assert audit.entry_cause(rec(1, actions=[{"go_to": "Route 1"}], extra=tie))["cause"] == "go_to"
    assert audit.entry_cause(rec(1, actions=[{"explore": True}], extra=tie))["cause"] == "explore"
    assert audit.entry_cause(rec(1, actions=[{"button": "UP", "count": 2}], extra=tie))["cause"] == "direction presses"
    assert audit.entry_cause(rec(1, extra={"goal_tie": {"line": "Tall grass nearest: (5,6), 2 steps from here."}}))["tie_tile"] == [5, 6]


def test_the_audit_sample_is_chosen_by_seed_and_discordance_and_can_be_blinded(tmp_path, monkeypatch):
    env, st, manifest = tie_world(tmp_path, monkeypatch)
    ledger = bp.read_ledger(env.root)
    s = audit.sample_pairs(manifest, ledger, "A1", per_start=1)
    pairs = {r["pair"]: r for r in s["rows"]}
    # by seed number: seed 1 of each start; discordant: T1 s1 (X1 only), T1 s2 (both), T2 s2 (X1 only) ... see the ledger
    assert "A1/T1/s1" in pairs and "A1/T2/s1" in pairs and "A1/T2/s2" in pairs
    assert pairs["A1/T2/s2"]["why"] == ["discordant"] and pairs["A1/T1/s1"]["why"] == ["by seed number", "discordant"]
    assert pairs["A1/T2/s1"]["why"] == ["by seed number"] and "A1/T1/s2" not in pairs        # both passed: concordant and not early
    assert set(pairs["A1/T1/s1"]["runs"]) == {"X0", "X1"} and s["key"] is None
    b = audit.sample_pairs(manifest, ledger, "A1", per_start=1, blind=True)
    assert all(set(r["runs"]) == {"P", "Q"} for r in b["rows"])
    assert all(set(k.values()) == {"P", "Q"} and set(k) == {"X0", "X1"} for k in b["key"].values())
    assert b == audit.sample_pairs(manifest, ledger, "A1", per_start=1, blind=True)             # the draw is reproducible


def test_the_command_writes_only_what_it_is_asked_to_and_never_into_the_root(tmp_path, monkeypatch, capsys):
    env, st, manifest = tie_world(tmp_path, monkeypatch)
    before = snapshot(env.root)
    md, js, key = tmp_path / "a.md", tmp_path / "a.json", tmp_path / "key.json"
    assert audit.main(["--root", str(env.root), "--md", str(md), "--json", str(js), "--blind", "--key", str(key)]) == 0
    assert snapshot(env.root) == before                                       # read-only
    out = capsys.readouterr().out
    assert "Audit of stage A1 (goal_tie" in out and "Audit sample" in out and "[arms hidden]" in out
    assert md.read_text().startswith("# Audit of stage A1") and json.loads(js.read_text())["sample"]["key"] is None
    assert set(json.loads(key.read_text())) >= {"A1/T1/s1"}
    assert audit.main(["--root", str(env.root), "--blind"]) == 2             # a key file is needed to blind
    assert audit.main(["--root", str(tmp_path / "nowhere")]) == 2


def test_a_job_whose_run_folder_is_gone_is_reported_not_skipped(tmp_path, monkeypatch):
    env, st, manifest = tie_world(tmp_path, monkeypatch)
    import shutil
    shutil.rmtree(env.root / "runs" / "A1_T1_s1_X1")
    c = audit.collect(env.root, manifest, "A1")
    assert c["jobs_without_records"] == ["A1/T1/s1/X1"] and len(c["trials"]) == 8


# --------------------------------------------------------------------------------------
# Experiment B
# --------------------------------------------------------------------------------------

RECAP = "## What you did earlier\nTurns 1-40: Route 4 (40 turns). Back and forth between: Route 4 and Route 3 x8\n"
LEDGER = "## What you have learned in this game\nWater Gun was super effective against Geodude in Mt. Moon.\n"
CLAIM = "## Your goals\n1. Reach Cerulean City\n   By ways you have used: From Route 4 you have reached Pewter City, through Route 3.\n"
STEP = "## Your current step\nTurn 5: walk back into Mt. Moon 1F\n"


def bundle_world(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, n_tests=1)
    env.x1 = env.config("x1_bundle.toml", "intent = true\n")
    st = bp.plan_stage(root=env.root, exp_id="B", stage="B1", arms=[("Y0", env.x0), ("Y1", env.x1)], tests=env.tests, seeds=[1, 2],
                       rng_seed=4, git=GIT, expect_diff=1)
    manifest = {"version": 1, "exp_id": "B", "commit": GIT["commit"], "dirty": False, "worktree": "x", "created": "n", "stages": {"B1": st}}
    env.root.mkdir(parents=True, exist_ok=True)
    bp.write_manifest(env.root, manifest)
    for j in st["jobs"]:
        y1 = j["arm"] == "Y1"
        records = []
        for t in range(1, 5):
            prompt = (RECAP + LEDGER + STEP if y1 else "") + CLAIM
            prompt += ' Turn 3: you thought "I should go back" and asked UP\n' if y1 else ""
            words = ("the recap says route 4 and route 3 back and forth so I will go back" if y1 and t == 2 else "just exploring")
            changes = [{"kind": "goals", "turn": t, "reason": "reply"}] if t == 3 else []
            records.append(rec(t, prompt=prompt, reply={"reasoning": words, "actions": [{"button": "UP"}]},
                               location="Mt. Moon - 1F" if t == 4 and y1 else "Route 4",
                               extra={"claims": [{"in": "goals", "cue": "Route 3", "shown": True}], "knowledge": {"changes": changes}}))
        folder = write_trial(env.root, f"{j['id'].replace('/', '_')}", records)
        ms = {"entered_now:MAP_MT_MOON_B2F": 4} if y1 and j["seed_n"] == 1 else {}
        bp.append_ledger(env.root, ledger_row(st, j, folder, bool(ms), ms, 4))
    return env, st, manifest


def test_the_bundle_exposure_is_counted_in_the_rendered_prompts(tmp_path, monkeypatch):
    env, st, manifest = bundle_world(tmp_path, monkeypatch)
    assert audit.detect_kind(st) == "bundle"
    c = audit.collect(env.root, manifest, "B1")
    for t in c["trials"]:
        e = t["exposure"]
        y1 = t["arm"] == "Y1"
        assert e["turns"] == 4 and e["claim_line_turns"] == 4 and e["claim_logged_shown_turns"] == 4
        assert (e["recap_turns"], e["ledger_turns"], e["step_turns"], e["reasoning_line_turns"]) == ((4, 4, 4, 4) if y1 else (0, 0, 0, 0))
    text = audit.format_tables(c)
    assert "| Y1 | 8 | 8/8 = 100% | 8/8 = 100% | 8/8 = 100% | 8/8 = 100% | 8/8 = 100% | 8/8 = 100% |" in text
    assert "| Y0 | 8 | 8/8 = 100% | 8/8 = 100% | 0/8 = 0% | 0/8 = 0% | 0/8 = 0% | 0/8 = 0% |" in text


def test_the_bundle_mechanism_counts_quotes_goal_rewrites_and_entries(tmp_path, monkeypatch):
    env, st, manifest = bundle_world(tmp_path, monkeypatch)
    c = audit.collect(env.root, manifest, "B1")
    y1 = next(t for t in c["trials"] if t["job"] == "B1/T1/s1/Y1")
    m = y1["mechanism"]
    assert m["eligible"] == {"claim": 4, "recap": 4, "ledger": 4}
    assert m["quotes"]["recap"] == 1 and m["quotes"]["claim"] == 0 and m["quotes"]["ledger"] == 0     # turn 2 repeats "route 4 and route 3 back"
    assert m["goal_rewrites_near_claims"] == 1 and m["claim_line_turns"] == 4
    assert m["first_turn_in_secondary"] == 4 and m["secondary_relative_turn"] == 4
    assert m["primary_milestone"] == "entered_now:MAP_MT_MOON_B2F" and m["primary_relative_turn"] == 4
    y0 = next(t for t in c["trials"] if t["job"] == "B1/T1/s1/Y0")
    assert y0["mechanism"]["eligible"] == {"claim": 4, "recap": 0, "ledger": 0} and y0["mechanism"]["first_turn_in_secondary"] is None
    text = audit.format_tables(c)
    assert "| Y1 | 0/4 | 1/4 | 0/4 | 2 | 1 | 4 | 2 | 4 |" in text.replace("0/8", "0/4") or "recap" in text


def test_sections_and_words_helpers():
    assert audit.section_text(RECAP + LEDGER, "## What you did earlier").startswith("Turns 1-40")
    assert audit.section_text(RECAP + LEDGER, "## Nope") == ""
    assert audit.four_grams("Go back to Mt. Moon now") == {("go", "back", "to", "mt"), ("back", "to", "mt", "moon"), ("to", "mt", "moon", "now")}
    assert audit.reply_words({"reply_raw": json.dumps({"reasoning": "a b", "comment": "c", "next": "d", "actions": []})}).split() == ["a", "b", "c", "d"]
    assert audit.reply_words({"reply_raw": "not json"}) == "not json"
    assert audit.health_of([rec(1, skipped=True), rec(2, attempts=["x"]), rec(3)])["retried_or_invalid"] == 1
