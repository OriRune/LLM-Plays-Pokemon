"""The results page (WP5.3): run folders written by hand, so every number in a row is known in advance.

No ROM, no emulator and no server. The folders have the layout ``harness.core.runlog`` writes
(``run.json``, ``config.toml``, ``trial_N/turns.jsonl``, ``trial.json``); the turn records are plain
dicts with the fields the page reads.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from harness.__main__ import main
from harness.core import results
from harness.core.config import PRESETS
from harness.core.results import build_report, load_unit, render_html, render_markdown

START = datetime(2026, 11, 1, 10, 0, 0, tzinfo=timezone.utc)


def config_text(model="model-a.gguf", help=None, thinking="off", extra_model="", map_style=None):
    """Like a saved run config: every switch is listed, with the overrides applied to ``full``."""
    prompt = f'\n[prompt]\nmap_style = "{map_style}"\n' if map_style else ""
    switches = {**PRESETS["full"], **(help or {})}
    lines = "".join(f"{k} = {'true' if v else 'false'}\n" for k, v in switches.items())
    return (f'[model]\nname = "{model}"\nthinking = "{thinking}"\n{extra_model}\n'
            f'[help]\npreset = "full"\n{lines}\n{prompt}')


def turn(n, *, skipped=False, reason=None, attempts=(), events=(), latency=2.0, ptok=None, new=(), refl=None,
         calls=None, intervention=None, at=None):
    extra = {"stuck": {"events": list(events)}}
    if calls is not None:
        extra["model_calls"] = calls
    if refl is not None:
        extra["reflection"] = refl
    return {
        "v": 1, "turn": n, "time": (at or START + timedelta(seconds=10 * n)).isoformat(),
        "skipped": skipped, "invalid_reason": reason,
        "attempts": [{"invalid_reason": r} for r in attempts],
        "latency_s": latency, "prompt_tokens": ptok if ptok is not None else 1000 + n,
        "milestones_new": list(new), "intervention": intervention, "extra": extra,
        "prompt": "x" * 200, "reply_raw": "{}",
    }


def write_run(root, name, turns, *, config=None, trial=None, resumed=None, commit="abc1234def", trial_n=1, scenario="open_run"):
    run = root / name
    run.mkdir(parents=True, exist_ok=True)
    if not (run / "config.toml").exists() and config is not False:
        (run / "config.toml").write_text(config or config_text())
    run_json = {"v": 1, "scenario": {"name": scenario}, "provenance": {"harness_git_commit": commit, "harness_git_dirty": False}}
    if resumed:
        run_json["resumed_from"] = resumed
    (run / "run.json").write_text(json.dumps(run_json))
    tdir = run / f"trial_{trial_n}"
    tdir.mkdir()
    if turns is not None:
        (tdir / "turns.jsonl").write_text("".join(json.dumps(t) + "\n" for t in turns))
    if trial is not None:
        tj = {"v": 1, "trial": trial_n, "end_reason": trial, "assisted": False, "milestones": {}}
        if resumed:
            tj["resumed_from"] = resumed
        (tdir / "trial.json").write_text(json.dumps(tj))
    return tdir


def refl(state):
    if state == "ok":
        return {"trigger": "interval", "invalid_reason": None, "latency_s": 5.0,
                "model_calls": [{"thinking_level": "medium", "thinking_cut": True}]}
    if state == "failed":
        return {"trigger": "interval", "invalid_reason": "not_json", "latency_s": 3.0, "model_calls": []}
    return {"trigger": "interval", "skipped": "the trial ended before it could run"}


A = "20261101-100000_model-a_open_run_full"
B = "20261102-100000_model-a_resume_full"
C = "20261103-100000_model-b_open_run_full"


@pytest.fixture
def runs(tmp_path):
    """Chain 1 is A then B (resumed from A at turn 30); chain 2 is C, still running."""
    root = tmp_path / "runs"
    a_turns = []
    for n in range(1, 31):
        kw = {}
        if n == 3:
            kw["new"] = ["left_house"]
        if n == 20:
            kw["new"] = ["starter_obtained"]
        if n in (5, 6):
            kw.update(skipped=True, reason="not_json")
        if n == 7:
            kw["attempts"] = ["not_json", "truncated"]
        if n == 8:
            kw["events"] = ["nudge"]
        if n in (9, 10):
            kw["events"] = ["area"]
        if n == 12:
            kw["events"] = ["escalation", "area"]
        if n == 15:
            kw["refl"] = refl("ok")
        if n == 25:
            kw["refl"] = refl("failed")
        if n == 26:
            kw["refl"] = refl("notrun")
        if n == 4:
            kw["calls"] = [{"thinking_level": "medium", "thinking_cut": True}, {"thinking_level": "off", "thinking_cut": False}]
        if n == 11:
            kw["calls"] = [{"thinking_level": "medium", "thinking_cut": False}]
        a_turns.append(turn(n, **kw))
    write_run(root, A, a_turns, trial="budget", commit="1111111aaa",
              config=config_text(help={"knowledge_base": True, "notes": False}, thinking="medium",
                                 extra_model="thinking_max_tokens = 1500\n", map_style="spans"))
    b_turns = [turn(31), turn(32, new=["rival_battle_done"], intervention={"kind": "hint", "detail": "go"}), turn(33, latency=4.0)]
    write_run(root, B, b_turns, trial="passed", commit="2222222bbb", scenario="resume",
              config=config_text(help={"knowledge_base": True, "notes": False}, thinking="medium",
                                 extra_model="thinking_max_tokens = 1500\n", map_style="spans"),
              resumed={"run": A, "trial": "trial_1", "turn": 30, "checkpoint": "latest.state", "model": "model-a.gguf"})
    # the trial.json of B says assisted
    tj = root / B / "trial_1" / "trial.json"
    data = json.loads(tj.read_text())
    data["assisted"] = True
    tj.write_text(json.dumps(data))
    c_turns = [turn(n, ptok=3000) for n in range(1, 6)]
    write_run(root, C, c_turns, trial=None, config=config_text(model="/models/model-b.gguf", help={"screenshot": False}))
    return root


def chain_of(report, model_part, turns=None):
    found = [c for c in report.chains if model_part in c.model and (turns is None or len(c.turns) == turns)]
    assert len(found) == 1, [(c.model, len(c.turns)) for c in report.chains]
    return found[0]


def test_a_run_and_the_run_resumed_from_it_are_one_row(runs):
    report = build_report(runs)
    assert len(report.chains) == 2  # A alone is not a row: B continues it
    chain = chain_of(report, "model-a")
    assert [u.run for u in chain.units] == [A, B]
    assert len(chain.turns) == 33
    assert chain.limits == [30, None]
    assert chain.milestones == {"left_house": 3, "starter_obtained": 20, "rival_battle_done": 32}
    assert chain.end == "passed"
    assert chain.assisted is True  # trial.json of B, and the hint turn
    assert chain.commit == "1111111→2222222"
    assert chain.dates == "2026-11-01 → 11-02"


def test_the_numbers_of_a_row(runs):
    chain = chain_of(build_report(runs), "model-a")
    assert chain.skipped == 2
    assert dict(chain.invalid) == {"not_json": 3, "truncated": 1}  # 2 skipped turns, plus 2 attempts on turn 7
    assert chain.reflections == (1, 1, 1)  # one made, one failed, one not run (the trial ended)


def test_notice_and_thinking_counts_exactly(runs):
    chain = chain_of(build_report(runs), "model-a")
    area, nudge, esc = chain.notices
    assert (area, nudge, esc) == (3, 1, 1)
    # turn 4: one thinking call, cut; turn 11: one, not cut; the ok reflection: one, cut
    assert chain.thinking == (3, 2)
    # play latency 2.0 x 30 (A) + 2.0 + 2.0 + 4.0 (B), reflections 5.0 + 3.0
    assert chain.model_time_s == pytest.approx(60 + 8 + 8)
    assert chain.seconds_per_turn == pytest.approx(10.0)
    assert chain.prompt_tokens == pytest.approx(1017)  # the median of 1001..1030 and 1031..1033: 33 values, the 17th


def test_a_run_without_trial_json_that_is_being_written_is_running(runs):
    chain = chain_of(build_report(runs), "model-b")
    assert chain.end == "running"
    assert chain.prompt_tokens == 3000
    # the same folder a day later is unfinished, not running
    old = time.time() - 86400
    os.utime(runs / C / "trial_1" / "turns.jsonl", (old, old))
    assert chain_of(build_report(runs), "model-b").end == "unfinished (no trial.json)"


def test_help_column_names_what_differs_from_full(runs):
    report = build_report(runs)
    a = chain_of(report, "model-a")
    assert a.help == "-notes +knowledge_base think medium/1500 map spans"
    b = chain_of(report, "model-b")
    assert b.help == "-screenshot think off"
    assert chain_of(report, "model-b").model == "model-b"  # the folder and .gguf are dropped


def test_help_of_a_preset_other_than_full_and_missing_switches():
    cfg = {"help": {**PRESETS["baseline"], "preset": "baseline", "tile_grid": True}, "model": {"thinking": "off"}}
    assert results.help_summary(cfg) == "preset baseline +tile_grid think off"
    del cfg["help"]["screenshot"]  # a switch the run's config does not list was off
    assert results.help_summary(cfg) == "preset baseline -screenshot +tile_grid think off"


def test_config_file_is_guessed_from_configs_beside_the_runs(runs):
    configs = runs.parent / "configs"
    configs.mkdir()
    (configs / "kb_spans.toml").write_text(
        '[model]\nthinking = "medium"\nthinking_max_tokens = 1500\n[help]\npreset = "full"\nknowledge_base = true\nnotes = false\n'
        '[prompt]\nmap_style = "spans"\n')
    (configs / "other.toml").write_text('[help]\npreset = "full"\nknowledge_base = true\nnotes = false\n[model]\nthinking = "high"\n')
    report = build_report(runs)
    assert chain_of(report, "model-a").config_file == "~kb_spans.toml"
    assert chain_of(report, "model-b").config_file == "-"
    # a name in run.json wins
    rj = json.loads((runs / C / "run.json").read_text())
    rj["config_file"] = "configs/mine.toml"
    (runs / C / "run.json").write_text(json.dumps(rj))
    assert chain_of(build_report(runs), "model-b").config_file == "mine.toml"


def test_ladder_picks_the_best_chain_per_model_and_orders_milestones_from_the_records(runs):
    report = build_report(runs)
    assert report.order == ["left_house", "starter_obtained", "rival_battle_done"]
    ladder = report.best_chains()
    assert [c.ladder_model for c in ladder] == ["model-a", "model-b"]
    assert report.furthest(ladder[0]) == ("rival_battle_done", 32)
    assert report.furthest(ladder[1]) is None


def test_best_chain_breaks_a_tie_by_turns_to_the_milestone(tmp_path):
    root = tmp_path / "runs"
    write_run(root, "20261101-100000_m", [turn(n, new=["left_house"] if n == 9 else ()) for n in range(1, 12)], trial="budget")
    write_run(root, "20261102-100000_m", [turn(n, new=["left_house"] if n == 4 else ()) for n in range(1, 12)], trial="budget")
    report = build_report(root)
    assert report.best_chains()[0].first.run == "20261102-100000_m"


def test_milestone_order_follows_what_chains_show_even_when_no_chain_has_both(tmp_path):
    root = tmp_path / "runs"
    write_run(root, "20261101-100000_m", [turn(n, new=["left_house"] if n == 2 else ["starter"] if n == 6 else ()) for n in range(1, 8)], trial="budget")
    write_run(root, "20261102-100000_m", [turn(n, new=["town"] if n == 3 else ["shop"] if n == 5 else ()) for n in range(1, 8)], trial="budget")
    report = build_report(root)
    order = report.order
    assert order.index("left_house") < order.index("starter") and order.index("town") < order.index("shop")
    assert sorted(order) == ["left_house", "shop", "starter", "town"]


def test_a_run_played_on_past_a_resume_point_gets_its_own_row(tmp_path):
    root = tmp_path / "runs"
    e = "20261101-100000_m_open_run_full"
    write_run(root, e, [turn(n) for n in range(1, 26)], trial="budget")
    write_run(root, "20261102-100000_m_resume_full", [turn(n) for n in range(11, 14)], trial="budget",
              resumed={"run": e, "trial": "trial_1", "turn": 10})
    report = build_report(root)
    assert sorted(len(c.turns) for c in report.chains) == [13, 25]
    assert any(c.branch for c in report.chains)
    assert "branch" in render_markdown(report)


def test_a_few_turns_past_a_resume_point_are_noted_not_given_a_row(tmp_path):
    root = tmp_path / "runs"
    e = "20261101-100000_m_open_run_full"
    write_run(root, e, [turn(n) for n in range(1, 13)], trial="budget")
    write_run(root, "20261102-100000_m_resume_full", [turn(n) for n in range(11, 14)], trial="budget",
              resumed={"run": e, "trial": "trial_1", "turn": 10})
    report = build_report(root)
    assert len(report.chains) == 1
    assert any("2 more turn(s) after turn 10" in n for n in report.chains[0].notes)


def test_a_resume_whose_source_is_gone_says_so(tmp_path):
    root = tmp_path / "runs"
    write_run(root, "20261102-100000_m_resume_full", [turn(n) for n in range(11, 14)], trial="budget",
              resumed={"run": "20261101-100000_gone", "trial": "trial_1", "turn": 10})
    chain = build_report(root).chains[0]
    assert len(chain.turns) == 3
    assert any("gone" in n for n in chain.notes)


def test_what_cannot_be_read_is_listed_with_a_reason(runs):
    (runs / "20261104-100000_never_started").mkdir()
    (runs / "20261104-100000_never_started" / "config.toml").write_text(config_text())
    write_run(runs, "20261105-100000_no_turns", None, trial=None)
    write_run(runs, "20261106-100000_empty", [], trial=None)
    (runs / "stray").mkdir()
    (runs / "a_file.txt").write_text("x")
    report = build_report(runs)
    reasons = dict(report.unreadable)
    assert "never started a trial" in reasons["20261104-100000_never_started"]
    assert "no turns.jsonl" in reasons["20261105-100000_no_turns/trial_1"]
    assert "no readable turn" in reasons["20261106-100000_empty/trial_1"]
    assert "not a run folder" in reasons["stray"]
    assert len(report.chains) == 2  # the readable runs are all still there
    text = render_markdown(report)
    assert "## Could not be read" in text and "20261105-100000_no_turns/trial_1" in text


def test_damaged_lines_are_counted_not_hidden(tmp_path):
    root = tmp_path / "runs"
    tdir = write_run(root, "20261101-100000_m", [turn(n) for n in range(1, 4)], trial="budget")
    with open(tdir / "turns.jsonl", "a") as fh:
        fh.write('{"turn": 4, "ti')  # torn
    lines = (tdir / "turns.jsonl").read_text().split("\n")
    lines.insert(1, "not json at all")
    (tdir / "turns.jsonl").write_text("\n".join(lines))
    unit = load_unit(tdir)
    assert len(unit.turns) == 3
    assert any("1 unreadable" in p for p in unit.problems) and any("torn" in p for p in unit.problems)
    chain = build_report(root).chains[0]
    assert any("torn" in n for n in chain.notes)


def test_since_leaves_out_older_chains_and_counts_them(runs):
    report = build_report(runs, since="20261103")
    assert [c.ladder_model for c in report.chains] == ["model-b"]
    assert report.hidden_by_since == 1
    assert "1 chain(s) older than 20261103" in render_markdown(report)
    assert [c.n for c in report.chains] == [1]


# --- probes -----------------------------------------------------------------------------------


def vision_items():
    items = []

    def add(cond, score, n=1):
        items.extend({"state": "s", "kind": "door", "condition": cond, "question": "q", "expected": "yes", "raw": "", "parsed": "yes",
                      "score": score, "prompt_tokens": 100} for _ in range(n))
    add("image", "right", 3), add("image", "wrong", 1)
    add("text", "right", 4)
    add("both", "right", 2), add("both", "unscorable", 2)
    add("blank", "wrong", 2)
    add("conflict", "image", 1), add("conflict", "text", 5), add("conflict", "neither", 2), add("conflict", "unscorable", 1)
    return items


def test_probe_scores_per_model(runs, tmp_path):
    probes = tmp_path / "probes"
    probes.mkdir()
    (probes / "vision_a.json").write_text(json.dumps({"args": {"config": "no_such_file.toml"}, "model": "model-a", "items": vision_items(),
                                                       "describes": {}, "errors": 0}))
    map_items = ([{"state": "lab", "style": "grid", "kind": "what_at", "right": r} for r in (True, True, False, False)]
                 + [{"state": "lab", "style": "spans", "kind": "what_at", "right": r} for r in (True, True, True, False)])
    (probes / "map_a.json").write_text(json.dumps({"model": "model-a.gguf", "results": map_items}))
    (probes / "broken.json").write_text("{not json")
    (probes / "empty.json").write_text(json.dumps({"args": {}, "items": []}))
    (probes / "other.json").write_text(json.dumps({"model": "zzz", "items": [{"state": "s", "style": "grid", "right": True}]}))
    report = build_report(runs, probes_dir=probes)
    a = report.probes["model-a"]
    assert a.map == {"grid": (2, 4), "spans": (3, 4)}
    assert a.vision == {"image": (3, 4), "text": (4, 4), "both": (2, 4), "blank": (0, 2)}
    assert a.conflict == {"image": 1, "text": 5, "neither": 2, "unscorable": 1}
    assert report.probes["zzz"].map == {"grid": (1, 1)}
    assert len(report.probe_notes) == 2 and any("broken.json" in n for n in report.probe_notes)
    text = render_markdown(report)
    assert "grid 2/4 (50%); spans 3/4 (75%)" in text
    assert "image 3/4 (75%)" in text and "blank 0/2 (0%)" in text
    assert "image 1, text 5, neither 2 of 8 (+1 unscorable)" in text
    assert "zzz (no run of this model)" in text


def test_a_probe_names_its_model_through_the_config_it_was_run_with(runs, tmp_path):
    probes = tmp_path / "probes"
    probes.mkdir()
    cfg = tmp_path / "probe_cfg.toml"
    cfg.write_text('[model]\nname = "/x/model-b.gguf"\n')
    (probes / "v.json").write_text(json.dumps({"args": {"config": str(cfg)}, "items": vision_items()}))
    assert "model-b" in build_report(runs, probes_dir=probes).probes


def test_the_newest_probe_file_of_a_kind_counts(runs, tmp_path):
    probes = tmp_path / "probes"
    probes.mkdir()
    old = {"model": "model-a", "items": [{"condition": "image", "score": "wrong"}]}
    new = {"model": "model-a", "items": [{"condition": "image", "score": "right"}]}
    (probes / "old.json").write_text(json.dumps(old))
    (probes / "new.json").write_text(json.dumps(new))
    os.utime(probes / "old.json", (1, 1))
    assert build_report(runs, probes_dir=probes).probes["model-a"].vision == {"image": (1, 1)}


# --- output -----------------------------------------------------------------------------------


def test_markdown_has_the_sections_and_the_row_values(runs):
    text = render_markdown(build_report(runs))
    for heading in ("## Ladder: how far each model got", "## Chains: what was run and how far it got",
                    "## Chains: how the model and the harness behaved", "## Which runs are in each chain"):
        assert heading in text
    assert "left_house@3, starter_obtained@20, rival_battle_done@32" in text
    assert "not_json 3, truncated 1" in text
    assert "3/1/1" in text
    assert "1/1 (+1 not run)" in text
    assert "3 (2 cut)" in text
    assert "2 (6%)" in text
    assert "rival_battle_done (turn 32)" in text
    assert "## Probe scores" not in text and "## Could not be read" not in text


def test_html_is_one_file_with_no_scripts_or_network(runs):
    page = render_html(build_report(runs))
    assert page.startswith("<!doctype html>") and "<table>" in page and "rival_battle_done" in page
    assert "<script" not in page and "http://" not in page and "https://" not in page and "<link" not in page
    assert "| ---" not in page  # no markdown tables left in it


def test_a_pipe_in_a_cell_does_not_break_the_table():
    assert results._cell("a|b\nc") == "a\\|b c"


def test_command_prints_markdown_and_writes_files(runs, tmp_path, capsys):
    assert main(["results", str(runs)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("# Results") and "model-a" in out
    md, page = tmp_path / "out" / "r.md", tmp_path / "out" / "r.html"
    assert main(["results", str(runs), "--out", str(md), "--html", str(page), "--since", "20261101"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "" and "wrote" in captured.err
    assert md.read_text().startswith("# Results") and page.read_text().startswith("<!doctype html>")


def test_command_refuses_bad_input(tmp_path, capsys):
    assert main(["results", str(tmp_path / "missing")]) != 0
    assert main(["results", str(tmp_path), "--since", "yesterday"]) == 2


def test_the_command_does_not_write_into_the_runs_folder(runs):
    before = sorted((p, p.stat().st_mtime_ns) for p in runs.rglob("*"))
    assert main(["results", str(runs)]) == 0
    assert sorted((p, p.stat().st_mtime_ns) for p in runs.rglob("*")) == before


def test_a_hundred_runs_of_two_thousand_turns_stay_fast(tmp_path):
    """Streams the log: 20 runs of 2,000 turns here (the cost is per line, so 100 runs is five times it)."""
    root = tmp_path / "runs"
    for i in range(20):
        write_run(root, f"20261101-1000{i:02d}_m", [turn(n, new=["left_house"] if n == 3 else ()) for n in range(1, 2001)], trial="budget")
    started = time.perf_counter()
    report = build_report(root)
    assert len(report.chains) == 20 and len(report.chains[0].turns) == 2000
    assert time.perf_counter() - started < 15


def test_the_core_module_does_not_import_the_game_side():
    source = Path(results.__file__).read_text()
    assert "harness.gen3" not in source and "harness.emu" not in source
