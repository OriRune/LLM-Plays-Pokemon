"""WP5.4: the bench. Trial conditions (``milestones.CONDITIONS``), the fail milestone in the loop and
the runner, the bench table and ``tools/bench.py`` (plan, skip, report).

Without the ROM: the condition latch on made-up readings, the loop's ``failed`` end on a fake game,
the plan and the report on made-up run folders.

With the ROM (marked ``rom``): every bench test started through the real runner for one turn, then
scripted stand-in models play B1 (A only), B3 (the Potion, then Tackle), B2 (run away: the fail
condition ends it at once), E5 (the nurse) and E6 (the pathfinder to Route 2), one trial runs out its
budget, two seeds of a memory test start from different idle offsets, and a bench trial replays.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from harness.core.config import parse_config
from harness.core.interfaces import Scenario
from harness.core.loop import run_trial
from harness.core.runlog import RunLog, read_trial
from harness.core.runner import summarise
from harness.gen3.milestones import CONDITIONS, GameNow, MilestoneTracker, Reading, is_condition
from harness.gen3.scenarios import BENCH, find_scenario, scenario_table
from tests.test_loop import RIGHT, CorridorGame, ScriptedModel

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import bench  # noqa: E402

# --------------------------------------------------------------------------------------
# Conditions on made-up readings
# --------------------------------------------------------------------------------------


def now(map_=(3, 1), const="MAP_VIRIDIAN_CITY", battle=False, outcome="none", hp=((20, 20),), items=None):
    return Reading((), GameNow(map_, const, battle, outcome, hp, items or {}))


def tracker(*names, start=None):
    t = MilestoneTracker()
    t.watch(names)
    t.reset(start if start is not None else now())
    return t


def test_a_battle_running_at_the_start_ends_with_its_outcome():
    t = tracker("battle_ended", "battle_won", "battle_lost", start=now(battle=True, outcome="none"))
    assert t.update(now(battle=True)) == []
    assert t.update(now(battle=False, outcome="won")) == ["battle_ended", "battle_won"]
    assert t.update(now(battle=True)) == [] and t.update(now(battle=False, outcome="lost")) == []  # the first end only


def test_a_battle_that_begins_after_the_start_counts_and_a_catch_is_a_win():
    t = tracker("battle_ended", "battle_won", "battle_caught", "battle_ran")
    assert t.update(now(outcome="won")) == []      # a stale outcome from an earlier battle: nothing ended
    t.update(now(battle=True))
    assert t.update(now(outcome="caught")) == ["battle_ended", "battle_won", "battle_caught"]


@pytest.mark.parametrize("outcome, expected", [
    ("ran", "battle_ran"), ("teleported", "battle_ran"), ("mon fled", "battle_fled"),
    ("lost", "battle_lost"), ("drew", "battle_lost"), ("forfeited", "battle_lost"),
])
def test_outcomes(outcome, expected):
    t = tracker(*CONDITIONS, start=now(battle=True))
    assert expected in t.update(now(outcome=outcome)) and "battle_ended" in t.reached


def test_only_watched_conditions_are_reported_and_story_milestones_always():
    t = tracker("battle_won", start=now(battle=True))
    assert t.update(Reading({"left_house"}, GameNow((3, 0), "MAP_PALLET_TOWN", False, "ran", ((1, 20),), {}))) == ["left_house"]
    plain = MilestoneTracker()       # a normal run asks for no condition: nothing new can appear
    plain.reset(now(battle=True))
    assert plain.update(now(map_=(3, 0), outcome="lost", hp=((0, 20),))) == []


def test_party_conditions():
    t = tracker("healed", "fainted", "whited_out", start=now(hp=((5, 20), (0, 18))))
    assert t.update(now(hp=((5, 20), (0, 18)))) == []          # one fainted at the start: not a new faint
    assert t.update(now(hp=None)) == []                          # a torn slot: no HP this reading
    assert t.update(now(hp=((0, 20), (0, 18)))) == ["whited_out", "fainted"]
    assert t.update(now(hp=((20, 20), (18, 18)))) == ["healed"]
    full = tracker("healed")                                     # healed needs a start that was not full
    assert full.update(now(hp=((20, 20),))) == []


def test_level_up_cured_and_caught_any_battle():
    def at(levels=(("wartortle", 29), ("magikarp", 5)), statused=False, hp=((80, 84), (17, 17)), **kw):
        r = now(hp=hp, **kw)
        return Reading((), GameNow(*[getattr(r.now, f) for f in ("map", "map_constant", "in_battle", "outcome", "hp", "items")],
                                   levels=levels, statused=statused))
    t = tracker("level_up:MAGIKARP", start=at())
    assert t.update(at(levels=(("wartortle", 30), ("magikarp", 5)))) == []          # another species
    assert t.update(at(levels=(("magikarp", 6), ("wartortle", 30)))) == ["level_up:MAGIKARP"]   # order does not matter
    new = tracker("level_up:PIKACHU", start=at())                                        # not in the party at the start
    assert new.update(at(levels=(("wartortle", 29), ("magikarp", 5), ("pikachu", 9)))) == []
    cure = tracker("cured", start=at(statused=True))
    assert cure.update(at(statused=None, hp=None)) == []                                 # a torn slot: no reading
    assert cure.update(at(statused=False, hp=((0, 84), (17, 17)))) == []                 # fainting cleared it: no cure
    assert cure.update(at(statused=False)) == ["cured"]
    assert tracker("cured", start=at(statused=False)).update(at(statused=False)) == []   # nothing to cure
    caught = tracker("caught", "battle_won")
    caught.update(at(battle=True))
    assert caught.update(at(outcome="won")) == ["battle_won"]                            # the first battle: won
    caught.update(at(battle=True))
    assert caught.update(at(outcome="caught")) == ["caught"]                             # a later one: still counts
    assert is_condition("level_up:MAGIKARP") and is_condition("cured") and is_condition("caught")


def test_place_item_and_map_conditions():
    t = tracker("left_place", "entered:MAP_ROUTE2", "item_gone:POTION",
                start=now(items={"potion": 2}))
    assert t.update(now(items={"potion": 2, "poké ball": 5})) == []
    assert t.update(now(map_=(3, 41), const="MAP_ROUTE2", items={"potion": 1})) == [
        "left_place", "entered:MAP_ROUTE2", "item_gone:POTION"]
    back = tracker("entered:MAP_ROUTE2", start=now(map_=(3, 41), const="MAP_ROUTE2"))
    assert back.update(now(map_=(3, 41), const="MAP_ROUTE2")) == []          # started there
    back.update(now())
    assert back.update(now(map_=(3, 41), const="MAP_ROUTE2")) == ["entered:MAP_ROUTE2"]  # left and came back


def test_a_resumed_trial_takes_its_start_from_the_first_reading():
    t = MilestoneTracker()
    t.watch(["left_place"])
    t.reset(["left_house", "starter_obtained"])       # names only, as a resume gives them
    assert t.update(now(map_=(4, 3))) == []          # the start
    assert t.update(now(map_=(3, 0))) == ["left_place"]


def test_watch_refuses_an_unknown_name():
    with pytest.raises(ValueError, match="unknown milestone or condition 'battle_maybe'"):
        MilestoneTracker().watch(["battle_won", "battle_maybe"])
    assert is_condition("item_gone:POTION") and not is_condition("item_gone:") and not is_condition("left_house")


# --------------------------------------------------------------------------------------
# The fail milestone in the loop and the runner (fake game)
# --------------------------------------------------------------------------------------


class ArenaGame(CorridorGame):
    """The corridor, with ``watch_milestones``: tile 2 is a lost battle, reported only when watched."""

    def __init__(self):
        super().__init__(length=5)
        self.watched = None

    def watch_milestones(self, names):
        self.watched = list(names)

    def act(self, presses, *, auto_advance_text=False):
        result = super().act(presses, auto_advance_text=auto_advance_text)
        if self.x >= 2 and self.watched and "battle_lost" in self.watched and "battle_lost" not in self.reached:
            self.reached.append("battle_lost")
        return result


def test_a_fail_milestone_ends_the_trial_as_failed_and_it_counts(tmp_path):
    config = parse_config({"run": {"runs_dir": str(tmp_path / "runs")}}, base_dir=tmp_path)
    game = ArenaGame()
    run = RunLog(config)
    trial = run.trial(1, seed=11, idle_frames=0)
    scenario = Scenario("arena", "walk right", tmp_path / "none.state", "reached_end", 10, ("battle_lost",), ("battle_won",))
    result = run_trial(config, game, ScriptedModel([RIGHT]), trial, scenario, seed=11, idle_frames=0, sleep=lambda s: None)
    assert game.watched == ["reached_end", "battle_lost", "battle_won"]
    assert result.end_reason == "failed" and not result.passed and result.turns == 2
    data = read_trial(trial.path)
    assert data.trial["end_reason"] == "failed" and data.trial["milestones"] == {"battle_lost": 2}
    summary = summarise(run.path)
    assert summary["aggregate"]["passes"] == {"applicable": True, "passed": 0, "counted": 1, "rate": 0.0}


def test_without_watch_milestones_nothing_is_asked(tmp_path):
    config = parse_config({"run": {"runs_dir": str(tmp_path / "runs")}}, base_dir=tmp_path)
    game = CorridorGame(length=2)
    trial = RunLog(config).trial(1, seed=11, idle_frames=0)
    scenario = Scenario("corridor", "walk", tmp_path / "none.state", "reached_end", 5, ("battle_lost",))
    result = run_trial(config, game, ScriptedModel([RIGHT]), trial, scenario, seed=11, idle_frames=0, sleep=lambda s: None)
    assert result.end_reason == "passed"


# --------------------------------------------------------------------------------------
# The bench table and tools/bench.py
# --------------------------------------------------------------------------------------


def test_the_bench_table():
    ids = [t.id for t in BENCH]
    assert len(set(ids)) == len(ids) and {"B1", "B2", "B3", "B4", "B5", "B6", "B7", "E1", "E2", "E3", "E4", "E5", "E6", "E7"} <= set(ids)
    table = scenario_table()
    probe = MilestoneTracker()
    for t in BENCH:
        assert table[t.scenario.name] is t.scenario and find_scenario(t.id) is t.scenario
        probe.watch(t.scenario.watched())                       # every name is known
        assert Path(t.scenario.state_path).is_file(), t.scenario.state_path
        if t.memory:
            for suffix in (".adapter.json", ".knowledge.json", ".loop.json"):
                assert Path(str(t.scenario.state_path) + suffix).is_file()
    assert find_scenario("E1old").name == "e1old_parcel" and find_scenario("e1").name == "e1_parcel"
    assert [t.id for t in bench.pick_tests(None, "battles")] == ["B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8"]
    assert [t.id for t in bench.pick_tests("e3,b1", None)] == ["B1", "E3"]
    with pytest.raises(ValueError):
        bench.pick_tests("B99", None)


def _config(tmp_path, rom_path="none.gba", extra=""):
    tmp_path.mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "bench_cfg.toml"
    cfg.write_text(
        f'[model]\nname = "scripted"\n[run]\nrom_path = "{rom_path}"\nruns_dir = "{tmp_path / "runs"}"\nbase_seed = 0\n'
        '[help]\npreset = "full"\nnotes = false\nknowledge_base = true\nreflection = false\npathfinder = true\n' + extra)
    return cfg


def test_dry_run_prints_the_plan_and_the_ceiling(tmp_path, capsys):
    cfg = _config(tmp_path)
    assert bench.main(["run", str(cfg), "--group", "all", "--seeds", "3", "--dry-run"]) == 0
    out = capsys.readouterr().out
    ceiling = 3 * sum(t.scenario.budget_turns for t in BENCH)
    assert f"{3 * len(BENCH)} trials planned (0 already finished, skipped); at most {ceiling} turns to play" in out
    assert out.count(" run  ") == 3 * len(BENCH) and str(tmp_path / "runs" / "bench") in out


def test_a_config_can_be_held_to_some_tests(tmp_path, capsys):
    base = _config(tmp_path / "a")
    arm = _config(tmp_path / "b")
    jobs = bench.plan([str(base), f"{arm}@H2,h4"], bench.pick_tests(None, "skills"), 3)
    assert [(j.config_path, j.test.id) for j in jobs][::3] == [
        (base, "H1"), (base, "H2"), (base, "H3"), (base, "H4"), (base, "H3G"), (base, "H4G"), (base, "H3C"), (base, "H3GC"),
        (arm, "H2"), (arm, "H4")]
    assert bench.main(["run", str(base), f"{arm}@H1", "--tests", "H1,H2", "--seeds", "2", "--dry-run"]) == 0
    assert "6 trials planned" in capsys.readouterr().out
    with pytest.raises(ValueError, match="unknown bench test"):
        bench.plan([f"{arm}@H9"], bench.pick_tests(None, "skills"), 1)


def _fake_run(runs, name, test, seed, end, milestones, turns=3, cfg="bench_cfg.toml", digest="d", records=(), hp="3/25"):
    run = runs / name
    (run / "trial_1" / "checkpoints").mkdir(parents=True)
    (run / "run.json").write_text(json.dumps({"tags": {"bench": test, "bench_config": cfg, "bench_config_sha1": digest,
                                                        "bench_seed": seed, "model": "m"}}))
    (run / "trial_1" / "trial.json").write_text(json.dumps(
        {"end_reason": end, "passed": end == "passed", "turns_played": turns, "milestones": milestones}))
    with open(run / "trial_1" / "turns.jsonl", "w") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")
    (run / "trial_1" / "checkpoints" / "latest.state.loop.json").write_text(json.dumps({"game": {"party": f"Bulbasaur Lv 7 {hp}"}}))


def test_report_and_skip_on_made_up_runs(tmp_path):
    runs = tmp_path / "runs"
    battle = [{"turn": 1, "mode": "battle", "executed": ["A", "A"], "facts": {"map": [3, 19]}},
              {"turn": 2, "mode": "battle", "executed": ["RIGHT", "A", "A", "A"], "facts": {"map": [3, 19]}}]
    _fake_run(runs, "20261130-000001_a", "B3", 1, "passed", {"battle_ended": 2, "battle_won": 2}, turns=2, records=battle, hp="20/25")
    _fake_run(runs, "20261130-000002_a", "B3", 2, "failed", {"fainted": 1}, turns=1, records=battle[:1], hp="0/25")
    _fake_run(runs, "20261130-000003_a", "B3", 3, "error", {})      # not finished: played again
    walk = [{"turn": 1, "mode": "overworld", "facts": {"map": [4, 3]}}, {"turn": 2, "mode": "overworld", "facts": {"map": [4, 3]}},
            {"turn": 3, "mode": "overworld", "facts": {"map": [3, 0]}}]
    _fake_run(runs, "20261130-000004_a", "E2", 1, "budget", {}, turns=150, records=walk)
    assert bench.finished_keys(runs) == {("B3", "bench_cfg.toml", "d", 1), ("B3", "bench_cfg.toml", "d", 2),
                                         ("E2", "bench_cfg.toml", "d", 1)}
    text = bench.report(runs)
    assert "| B3 | 1/2 (2) |" in text and "| E2 | 0/1 (-) |" in text
    assert "| B3 | bench_cfg.toml | won 1, fainted 1 | 2.7 | 40% |" in text
    assert "| E2 | bench_cfg.toml | 2 | budget |" in text


def _tag_budget(run, n):
    info = json.loads((run / "run.json").read_text())
    info["tags"]["bench_budget"] = n
    (run / "run.json").write_text(json.dumps(info))


def test_a_budget_override_is_part_of_the_key(tmp_path, capsys):
    runs = tmp_path / "runs"
    _fake_run(runs, "20261204-000001_a", "H3", 1, "failed", {}, turns=40)                   # the full test
    _fake_run(runs, "20261204-000002_a", "H3", 2, "budget", {}, turns=30)                   # --budget 30
    _tag_budget(runs / "20261204-000002_a", 30)
    _fake_run(runs, "20261204-000003_a", "H3", 1, "budget", {}, turns=10)                   # --budget 10
    _tag_budget(runs / "20261204-000003_a", 10)
    assert bench.finished_keys(runs) == {("H3", "bench_cfg.toml", "d", 1)}
    assert bench.finished_keys(runs, 30) == {("H3", "bench_cfg.toml", "d", 2)}
    assert bench.finished_keys(runs, 10) == {("H3", "bench_cfg.toml", "d", 1)}
    assert bench.finished_keys(runs, 5) == set()
    # a shortened trial is no result of the bench
    assert "H3 | 0/1" in bench.report(runs) and "H3 | 0/3" not in bench.report(runs)


def test_dry_run_with_budget_and_seed_list(tmp_path, capsys):
    cfg = _config(tmp_path)
    runs = tmp_path / "runs" / "bench"
    assert bench.main(["run", str(cfg), "--tests", "H3", "--seed-list", "1,2", "--budget", "30", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "2 trials planned (0 already finished, skipped); at most 60 turns to play" in out
    assert "seed 1 " in out and "seed 2 " in out and "seed 3 " not in out and "budget   30*->" in out
    assert bench.main(["run", str(cfg), "--tests", "H3", "--seed-list", "2", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "1 trials planned" in out and "seed 2 " in out and "seed 1 " not in out and "30*" not in out
    # a finished 30-turn trial is skipped for --budget 30 and counts for nothing in a plain run
    _fake_run(runs, "20261204-000001_a", "H3", 1, "budget", {}, turns=30, cfg=cfg.name, digest=bench._digest(cfg))
    _tag_budget(runs / "20261204-000001_a", 30)
    bench.main(["run", str(cfg), "--tests", "H3", "--seeds", "2", "--budget", "30", "--dry-run"])
    assert "(1 already finished, skipped); at most 30 turns" in capsys.readouterr().out
    bench.main(["run", str(cfg), "--tests", "H3", "--seeds", "2", "--dry-run"])
    assert "(0 already finished, skipped)" in capsys.readouterr().out
    bench.main(["run", str(cfg), "--tests", "H3", "--seeds", "2", "--budget", "31", "--dry-run"])
    assert "(0 already finished, skipped)" in capsys.readouterr().out


def test_bad_budget_and_seed_list(tmp_path, capsys):
    cfg = _config(tmp_path)
    assert bench.main(["run", str(cfg), "--tests", "H3", "--budget", "0", "--dry-run"]) == 2
    with pytest.raises(SystemExit):
        bench.main(["run", str(cfg), "--tests", "H3", "--seed-list", "1,1", "--dry-run"])
    with pytest.raises(SystemExit):
        bench.main(["run", str(cfg), "--tests", "H3", "--seed-list", "0", "--dry-run"])


def test_plan_takes_seed_numbers(tmp_path):
    cfg = _config(tmp_path)
    jobs = bench.plan([str(cfg)], bench.pick_tests("H3", None), [2, 5])
    assert [j.seed_n for j in jobs] == [2, 5] and [j.trial_seed for j in jobs] == [2, 5]   # base_seed 0


# --------------------------------------------------------------------------------------
# With the ROM
# --------------------------------------------------------------------------------------


def _say(actions):
    items = []
    for a in actions:
        if isinstance(a, list):
            items.append({"walk_to": a})
        else:
            b, _, c = a.partition("*")
            items.append({"button": b, "count": int(c or 1)})
    return json.dumps({"reasoning": "scripted", "actions": items})


def _play(tmp_path, rom_path, test_id, turns, *, seed=1, budget=None):
    cfg = _config(tmp_path, rom_path)
    job = bench.plan([str(cfg)], bench.pick_tests(test_id, None), seed)[-1]
    runs = tmp_path / "runs"
    reason = bench.run_job(job, runs, model=ScriptedModel([_say(t) for t in turns]), report=lambda line: None,
                           budget_turns=budget)
    run = max((p for p in runs.iterdir() if p.is_dir() and not p.name.startswith(".")), key=lambda p: p.stat().st_mtime_ns)
    return reason, read_trial(run / "trial_1"), run


@pytest.mark.rom
def test_every_bench_test_starts_through_the_runner(tmp_path, rom_path):
    for t in BENCH:
        reason, data, run = _play(tmp_path / t.id, rom_path, t.id, [["B"]], budget=1)
        assert reason == "budget" and data.trial["milestones"] == {}, (t.id, reason, data.trial)
        info = json.loads((run / "run.json").read_text())
        assert info["tags"]["bench"] == t.id and info["scenario"]["pass_milestone"] == t.scenario.pass_milestone
        rec = data.records[0]
        if t.group == "battles" and t.id != "B7":
            assert rec.mode == "battle" and rec.facts["mode_detail"] == "battle_action_menu", t.id
        elif t.group == "retreat":
            pass        # WP5.7: chosen by place alone (design_v2 §2.3): R3B and R6B at a nurse's question, R7B in a battle
        else:
            assert rec.facts["mode_detail"] == "free", t.id
        if t.memory:
            loop = json.loads(Path(str(t.scenario.state_path) + ".loop.json").read_text())
            assert rec.turn == loop["turn"] + 1 and info["resumed_from"]["memory"] == "inherited"
            assert info["resumed_from"]["memory_carried"]["knowledge"] is True, t.id


@pytest.mark.rom
def test_b1_rival_battle_passes_on_its_end(tmp_path, rom_path):
    reason, data, _ = _play(tmp_path, rom_path, "B1", [["A", "A"]])
    assert reason == "passed" and data.trial["milestones"]["battle_ended"] == data.trial["turns_played"]
    assert set(data.trial["milestones"]) & {"battle_won", "battle_lost"}


@pytest.mark.rom
def test_b3_potion_then_tackle_passes_and_the_potion_is_gone(tmp_path, rom_path):
    reason, data, run = _play(tmp_path, rom_path, "B3", [["RIGHT", "A"], ["A"], ["A"], ["A"], ["LEFT", "A", "A"]])
    assert reason == "passed" and "battle_won" in data.trial["milestones"]
    assert "Bulbasaur HP 6→23/23" in data.records[3].feedback and "Bag lost Potion x1" in data.records[3].feedback
    assert "fainted" not in data.trial["milestones"]
    assert "| B3 | 0/0" not in bench.report(run.parent)


@pytest.mark.rom
def test_b2_running_away_fails_at_once(tmp_path, rom_path):
    reason, data, run = _play(tmp_path, rom_path, "B2", [["RIGHT", "DOWN", "A"]])
    assert reason == "failed" and data.trial["milestones"] == {"battle_ran": 1} and data.trial["turns_played"] == 1
    assert summarise(run)["aggregate"]["passes"]["counted"] == 1
    from harness.__main__ import main
    assert main(["replay", str(run / "trial_1")]) == 0          # the replay asks for the same conditions


@pytest.mark.rom
def test_e5_the_nurse_heals(tmp_path, rom_path):
    reason, data, _ = _play(tmp_path, rom_path, "E5", [[[26, 27], "UP"], [[7, 4]], ["UP", "A"], ["A"]])
    assert reason == "passed" and data.trial["milestones"] == {"healed": 4}


@pytest.mark.rom
def test_e6_the_pathfinder_reaches_route_2(tmp_path, rom_path):
    # the first walk is stopped by the old man's catching demonstration, the second goes on
    reason, data, run = _play(tmp_path, rom_path, "E6", [[[20, 0]], [[20, 0]], ["UP"]])
    assert "catching demonstration" in data.records[0].feedback
    assert reason == "passed" and data.trial["milestones"] == {"entered:MAP_ROUTE2": 3}
    assert (run / "trial_1" / "checkpoints" / "milestone_entered-MAP_ROUTE2.state").is_file()


def _b8(tmp_path, rom_path, replies, budget=None):
    cfg = _config(tmp_path, rom_path)
    job = bench.plan([str(cfg)], bench.pick_tests("B8", None), 1)[0]
    runs = tmp_path / "runs"
    say = lambda *items: json.dumps({"reasoning": "scripted", "actions": list(items)})  # noqa: E731
    reason = bench.run_job(job, runs, model=ScriptedModel([say(*r) for r in replies]), report=lambda line: None,
                           budget_turns=budget)
    run = next(p for p in runs.iterdir() if p.is_dir() and not p.name.startswith("."))
    return reason, read_trial(run / "trial_1")


@pytest.mark.rom
def test_b8_starts_at_bernies_first_action_menu_and_water_gun_wins(tmp_path, rom_path):
    # Water Gun on each of Magnemite, Magnemite and Magneton (pret sParty_EngineerBernie, all Lv 18), with NO to
    # "Will RED change POKéMON?" between (battle style SHIFT); Blastoise reaches Lv 42 on the last one and the battle
    # ends after NO, YES to learning RAIN DANCE
    water = ({"choose": "FIGHT"}, {"choose": "WATER GUN"})
    no, yes = ({"choose": "NO"},), ({"choose": "YES"},)
    reason, data = _b8(tmp_path, rom_path, [water, no, water, no, water, no, yes])
    first = data.records[0]
    assert first.turn == 7804 and (first.facts["x"], first.facts["y"]) == (32, 17)
    assert first.mode == "battle" and first.facts["mode_detail"] == "battle_action_menu"
    foes = [(b["species"], b["level"]) for b in first.facts["battle"]["battlers"] if b["side"] == "opponent"]
    assert first.facts["battle"]["is_trainer"] and foes == [("Magnemite", 18)]
    assert "Battle the Vermilion City Gym Leader (Lt. Surge)" in first.prompt          # the run's goals came along
    assert "now a question is waiting" in first.feedback and data.records[1].facts["mode_detail"] == "battle_yes_no"
    assert reason == "passed" and "battle_won" in data.trial["milestones"], (reason, data.trial)
    assert data.trial["turns_played"] == 7 and "you won" in data.records[-1].feedback
    assert "battle_lost" not in data.trial["milestones"] and "whited_out" not in data.trial["milestones"]


@pytest.mark.rom
def test_b8_running_away_is_refused_and_passes_nothing(tmp_path, rom_path):
    # a trainer battle cannot be run from, so no wild battle can come first and decide the test
    reason, data = _b8(tmp_path, rom_path, [({"choose": "RUN"},), ({"button": "DOWN"}, {"button": "UP"})], budget=3)
    assert reason == "budget" and data.trial["milestones"] == {}, data.trial
    assert "there is no running from a trainer battle" in data.records[0].feedback
    assert all(r.mode == "battle" for r in data.records)


@pytest.mark.rom
def test_a_trial_that_never_passes_ends_on_its_budget(tmp_path, rom_path):
    reason, data, _ = _play(tmp_path, rom_path, "B5", [["B"]], budget=3)
    assert reason == "budget" and data.trial["turns_played"] == 3 and data.trial["milestones"] == {}


@pytest.mark.rom
def test_two_seeds_of_a_memory_test_start_from_different_idle_offsets(tmp_path, rom_path):
    _, one, run1 = _play(tmp_path / "s1", rom_path, "E4", [["B"]], seed=1, budget=1)
    _, two, run2 = _play(tmp_path / "s2", rom_path, "E4", [["B"]], seed=2, budget=1)
    s1 = json.loads((run1 / "trial_1" / "start" / "checkpoint.state.loop.json").read_text())
    s2 = json.loads((run2 / "trial_1" / "start" / "checkpoint.state.loop.json").read_text())
    assert s1["bench_idle_frames"] != s2["bench_idle_frames"]
    assert one.records[0].frame != two.records[0].frame
    assert one.records[0].turn == two.records[0].turn == 51
    assert "Find Professor Oak" in one.records[0].prompt          # the run's own goal came along
    from harness.__main__ import main
    assert main(["replay", str(run2 / "trial_1")]) == 0           # a resumed bench trial replays
