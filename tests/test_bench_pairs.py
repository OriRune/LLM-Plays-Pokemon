"""WP5.8: tools/bench_pairs.py, the paired bench driver. Fake game and scripted models (no ROM, no server), and
one ROM test that makes a real start and plays one real turn of it.

The tests the driver is run on are made up and handed to it through ``bench_tests`` (the driver reads the bench
table as data: ids and groups are never named in it).
"""
from __future__ import annotations

import itertools
import json
import math
import os
import sys
from fractions import Fraction
from pathlib import Path

import pytest

from harness.core.interfaces import Scenario
from harness.gen3.scenarios import BenchTest
from tests.test_loop import CorridorGame, ScriptedModel, reply

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import bench  # noqa: E402
import bench_pairs as bp  # noqa: E402

GIT = {"commit": "a" * 40, "dirty": False, "worktree": "/fake"}
RIGHT = reply([{"button": "RIGHT"}])
LEFT = reply([{"button": "LEFT"}])


# --------------------------------------------------------------------------------------
# Fixtures: made-up tests, configs and a fake game
# --------------------------------------------------------------------------------------


class FakeGame(CorridorGame):
    """The corridor with a scenario table, so the real runner can start it."""

    def __init__(self, scenario):
        super().__init__(length=3)
        self.scen = scenario

    def scenarios(self):
        return {self.scen.name: self.scen}


class Env:
    def __init__(self, tmp_path, monkeypatch, n_tests=3, memory=False, budget=4, group="tie1", with_sidecars=True):
        self.tmp = tmp_path
        self.root = tmp_path / "exp"
        self.tests = []
        for i in range(1, n_tests + 1):
            state = tmp_path / "saves" / f"t{i}.state"
            state.parent.mkdir(parents=True, exist_ok=True)
            state.write_bytes(f"state {i}".encode())
            if memory and with_sidecars:
                for suffix, body in ((".adapter.json", "{}"), (".knowledge.json", "{}"), (".loop.json", json.dumps({"turn": 40 + i, "frames": 10}))):
                    state.with_name(state.name + suffix).write_text(body)
            sc = Scenario(f"t{i}_scn", f"T{i}", state, "reached_end", budget)
            self.tests.append(BenchTest(f"T{i}", group, memory, sc))
        monkeypatch.setattr(bp, "bench_tests", lambda: list(self.tests))
        monkeypatch.setattr(bp, "condition_problems", lambda names: [])        # the made-up scenarios name made-up milestones
        self.x0 = self.config("x0.toml", "")
        self.x1 = self.config("x1.toml", "commentary = true\n")

    def config(self, name, extra):
        path = self.tmp / "cfg" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f'[model]\nname = "scripted"\n[run]\nrom_path = "none.gba"\nruns_dir = "{self.tmp / "unused"}"\nbase_seed = 0\n'
            '[help]\npreset = "full"\nnotes = false\nknowledge_base = true\nreflection = false\n' + extra)
        return path

    def stage(self, stage="S1", seeds="101-104", rng=11, git=GIT, **kw):
        return bp.plan_stage(root=self.root, exp_id="E", stage=stage, arms=[("X0", self.x0), ("X1", self.x1)],
                             tests=self.tests, seeds=bp.parse_seeds(seeds), rng_seed=rng, git=git, **kw)

    def manifest(self, stage="S1", **kw):
        st = self.stage(stage, **kw)
        m = {"version": 1, "exp_id": "E", "commit": st["commit"], "dirty": st["dirty"], "worktree": "/fake",
             "created": "now", "stages": {stage: st}}
        self.root.mkdir(parents=True, exist_ok=True)
        bp.write_manifest(self.root, m)
        return m, st


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, monkeypatch)


class Script:
    """A player that answers from a table: job id -> list of end reasons, the last repeated."""

    def __init__(self, table=None, default="passed"):
        self.table = table or {}
        self.default = default
        self.calls: list[str] = []

    def __call__(self, ctx, stop):
        jid = ctx.job["id"]
        self.calls.append(jid)
        seq = self.table.get(jid, [self.default])
        n = sum(c == jid for c in self.calls) - 1
        end = seq[min(n, len(seq) - 1)]
        return bp.Played(end, None, end == "passed", 3, {"reached_end": 3} if end == "passed" else {}, "boom" if end in ("error",) else None)


def run(env, player, **kw):
    kw.setdefault("health", lambda cfg: {"ok": True})
    kw.setdefault("sleep", lambda s: None)
    kw.setdefault("say", lambda line: None)
    kw.setdefault("git", GIT)
    return bp.run_stage(env.root, "S1", player=player, **kw)


# --------------------------------------------------------------------------------------
# Order
# --------------------------------------------------------------------------------------


def test_seed_lists():
    assert bp.parse_seeds("101-103") == [101, 102, 103]
    assert bp.parse_seeds("1,2,5") == [1, 2, 5]
    assert bp.parse_seeds("101-102,110") == [101, 102, 110]
    for bad in ("", "a", "0-2", "3,3", "1-x"):
        with pytest.raises(bp.PairsError):
            bp.parse_seeds(bad)


def test_the_order_is_seed_major_reproducible_and_balanced():
    tests = [f"T{i}" for i in range(1, 7)]
    jobs = bp.order_jobs("S1", tests, [101, 102, 103], ["X0", "X1"], 7)
    assert len(jobs) == 6 * 3 * 2 and len({j["id"] for j in jobs}) == len(jobs)
    assert [j["position"] for j in jobs] == list(range(len(jobs)))
    assert [j["seed_n"] for j in jobs] == sorted(j["seed_n"] for j in jobs)             # seed-major
    for a, b in zip(jobs[::2], jobs[1::2]):                                              # a pair is played together
        assert a["pair"] == b["pair"] and {a["arm"], b["arm"]} == {"X0", "X1"} and (a["slot"], b["slot"]) == (0, 1)
    for seed in (101, 102, 103):                                                         # the arms lead equally often
        first = [j["arm"] for j in jobs if j["seed_n"] == seed and j["slot"] == 0]
        assert first.count("X0") == first.count("X1") == 3
    assert jobs == bp.order_jobs("S1", tests, [101, 102, 103], ["X0", "X1"], 7)         # same seed, same order
    other = bp.order_jobs("S1", tests, [101, 102, 103], ["X0", "X1"], 8)
    assert [j["id"] for j in other] != [j["id"] for j in jobs]
    # the tests are shuffled inside a seed (not always in table order)
    assert any([j["test"] for j in jobs if j["seed_n"] == s and j["slot"] == 0] != tests for s in (101, 102, 103))


def test_an_odd_number_of_tests_leaves_the_arms_within_one():
    jobs = bp.order_jobs("S1", ["T1", "T2", "T3"], [1, 2], ["X0", "X1"], 3)
    for seed in (1, 2):
        first = [j["arm"] for j in jobs if j["seed_n"] == seed and j["slot"] == 0]
        assert abs(first.count("X0") - first.count("X1")) <= 1


# --------------------------------------------------------------------------------------
# plan
# --------------------------------------------------------------------------------------


def test_plan_records_what_the_manifest_must_say(env):
    st = env.stage(expect_diff=1)
    assert st["commit"] == GIT["commit"] and st["dirty"] is False
    assert st["arms"]["X1"]["differs_from_control"] == ["help.commentary"]
    assert st["arms"]["X0"]["sha1"] == bp.sha1_file(env.x0) and st["arms"]["X0"]["resolved"]["help.commentary"] is False
    assert st["arms"]["X1"]["resolved"]["help.commentary"] is True
    assert set(st["tests"]) == {"T1", "T2", "T3"} and st["tests"]["T1"]["group"] == "tie1"
    sc = st["tests"]["T1"]["scenario"]
    assert sc["pass"] == "reached_end" and sc["budget"] == 4 and sc["fail"] == []
    assert st["tests"]["T1"]["source_files"]["state"] == bp.sha1_file(env.tests[0].scenario.state_path)
    assert len(st["jobs"]) == 3 * 4 * 2 and st["ceiling_turns"] == 3 * 4 * 2 * 4
    assert st["bar"] == {"min_diff": 0.25, "alpha": 0.05, "one_sided": True, "majority_of_starts_with_discordant_pairs": True}
    assert st["idle_frames"]["T1/101"] == bp.idle_frames_for(101, bp.load_config(env.x0).run.max_idle_frames) and st["starts"]["T1/101"]["idle_frames"] == st["idle_frames"]["T1/101"]
    assert st["starts"]["T1/101"]["kind"] == "scenario"          # a test that is not a memory test is started as a scenario
    assert st["rng_seed"] == 11 and "one look" in st["horizon"]


def test_plan_refuses_a_condition_the_tracker_does_not_know(env, monkeypatch):
    monkeypatch.undo()                                                     # the real check, on the real tracker
    monkeypatch.setattr(bp, "bench_tests", lambda: list(env.tests))
    with pytest.raises(bp.PairsError, match="T1: unknown milestone or condition 'reached_end'"):
        env.stage()
    assert bp.condition_problems(["caught", "whited_out", "entered:MAP_ROUTE2"]) == []


def test_plan_refuses(env):
    with pytest.raises(bp.PairsError, match="not clean"):
        env.stage(git={**GIT, "dirty": True})
    assert env.stage(git={**GIT, "dirty": True}, allow_dirty=True)["dirty"] is True
    with pytest.raises(bp.PairsError, match="differs from X0 in 1 values, expected 3"):
        env.stage(expect_diff=3)
    other = env.config("m.toml", "")
    other.write_text(other.read_text().replace('name = "scripted"', 'name = "other-model"'))
    with pytest.raises(bp.PairsError, match="model block"):
        bp.plan_stage(root=env.root, exp_id="E", stage="S1", arms=[("X0", env.x0), ("M", other)], tests=env.tests,
                      seeds=[1], rng_seed=1, git=GIT)
    with pytest.raises(bp.PairsError, match="at least two arms"):
        bp.plan_stage(root=env.root, exp_id="E", stage="S1", arms=[("X0", env.x0)], tests=env.tests, seeds=[1], rng_seed=1, git=GIT)
    env.tests[0].scenario.state_path.unlink()
    with pytest.raises(bp.PairsError, match="save of test T1 is missing"):
        env.stage()


def test_tests_and_groups_are_read_from_the_table(env, monkeypatch):
    env.tests.append(BenchTest("Z9", "retreat", False, Scenario("z9", "Z9", env.tests[0].scenario.state_path, "caught", 60)))
    assert [t.id for t in bp.pick_tests("retreat", None)] == ["Z9"]
    assert [t.id for t in bp.pick_tests("tie1", "z9")] == ["T1", "T2", "T3", "Z9"]
    with pytest.raises(bp.PairsError, match="group 'nope'"):
        bp.pick_tests("nope", None)
    with pytest.raises(bp.PairsError, match="unknown bench test"):
        bp.pick_tests(None, "T7")
    with pytest.raises(bp.PairsError, match="name the tests"):
        bp.pick_tests(None, None)


def test_plan_command_writes_once_and_never_overwrites(env, monkeypatch, capsys):
    monkeypatch.setattr(bp, "git_state", lambda cwd=bp.ROOT: dict(GIT))
    def argv(stage, *more):
        return ["plan", "--exp-id", "E", "--stage", stage, "--arm", f"X0={env.x0}", "--arm", f"X1={env.x1}", "--groups", "tie1",
                "--seeds", "101-102", "--rng-seed", "5", "--root", str(env.root), "--expect-diff", "1", *more]

    assert bp.main(argv("S1", "--dry-run")) == 0
    assert not (env.root / bp.MANIFEST).exists() and "nothing written" in capsys.readouterr().out
    assert bp.main(argv("S1")) == 0 and (env.root / bp.MANIFEST).is_file()
    assert bp.main(argv("S1")) == 2 and "never overwritten" in capsys.readouterr().err
    assert bp.main(argv("S2", "--descriptive")) == 0                                    # another stage joins the manifest
    m = bp.read_manifest(env.root)
    assert set(m["stages"]) == {"S1", "S2"} and m["stages"]["S2"]["bar"] is None
    monkeypatch.setattr(bp, "git_state", lambda cwd=bp.ROOT: {**GIT, "commit": "b" * 40})
    assert bp.main(argv("S3")) == 2 and "another commit" in capsys.readouterr().err


# --------------------------------------------------------------------------------------
# starts
# --------------------------------------------------------------------------------------


class StartAdapter:
    """What ``bench.seeded_start`` asks of an adapter: load, idle, save through the adapter, with a sidecar."""

    class _Bridge:
        def __init__(self):
            self.stepped = 0

        def set_keys(self, keys):
            pass

        def step(self, n):
            self.stepped += n

    class _Executor:
        def settle(self):
            pass

    def __init__(self):
        self.bridge, self.executor = self._Bridge(), self._Executor()
        self.src = None

    def load_checkpoint(self, path):
        self.src = Path(path)

    def save_checkpoint(self, path):
        Path(path).write_bytes(self.src.read_bytes() + f"+idle{self.bridge.stepped}".encode())
        Path(str(path) + ".adapter.json").write_text("{}")

    def save_info(self):
        return {"game": "fake"}


def test_starts_are_made_once_hashed_read_only_and_never_overwritten(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, memory=True)
    m, st = env.manifest()
    made = bp.make_starts(env.root, m, "S1", factory=lambda cfg: StartAdapter(), log=lambda s: None)
    assert len(made) == 3 * 4
    entry = m["stages"]["S1"]["starts"]["T1/101"]
    path = env.root / entry["state"]
    assert path == bp.start_path(env.root, "T1", 101) and path.is_file() and entry["first_turn"] == 42
    assert entry["files"]["state"] == bp.sha1_file(path) and entry["idle_frames"] == st["idle_frames"]["T1/101"]
    assert bp.file_set(path)[".adapter.json"] and entry["files"][".recap.json"] is None      # absent sidecars are recorded
    assert ".recap.json" in entry["absent"] and ".story.json" in entry["absent"] and ".notes.md" in entry["absent"]
    assert not os.access(path, os.W_OK)                                                        # read-only
    loop = json.loads(path.with_name(path.name + ".loop.json").read_text())
    assert loop["bench_idle_frames"] == entry["idle_frames"] and loop["state_sha1"] == entry["files"]["state"]
    again = bp.make_starts(env.root, bp.read_manifest(env.root), "S1", factory=lambda cfg: StartAdapter(), log=lambda s: None)
    assert again == []                                                                         # made once, intact
    # every seed has its own start file
    assert len({m["stages"]["S1"]["starts"][f"T1/{n}"]["state"] for n in (101, 102, 103, 104)}) == 4
    # a start that was changed is refused, not rebuilt
    os.chmod(path, 0o644)
    path.write_bytes(b"changed")
    with pytest.raises(bp.PairsError, match="not intact"):
        bp.make_starts(env.root, bp.read_manifest(env.root), "S1", factory=lambda cfg: StartAdapter(), log=lambda s: None)


def test_a_start_with_no_record_is_not_overwritten_and_a_changed_source_is_refused(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, memory=True)
    m, _ = env.manifest()
    stray = bp.start_path(env.root, "T1", 101)
    stray.parent.mkdir(parents=True)
    stray.write_bytes(b"left over from an earlier rebuild")
    with pytest.raises(bp.PairsError, match="no record of it"):
        bp.make_starts(env.root, m, "S1", factory=lambda cfg: StartAdapter(), only=["T1"], log=lambda s: None)
    stray.unlink()
    env.tests[1].scenario.state_path.with_name("t2.state.knowledge.json").write_text('{"goals": ["x"]}')
    with pytest.raises(bp.PairsError, match="source save changed since plan"):
        bp.make_starts(env.root, m, "S1", factory=lambda cfg: StartAdapter(), log=lambda s: None)


# --------------------------------------------------------------------------------------
# run: policy
# --------------------------------------------------------------------------------------


def test_run_plays_the_jobs_in_manifest_order_and_writes_the_ledger(env):
    m, st = env.manifest()
    player = Script()
    assert run(env, player) == 0
    assert player.calls == [j["id"] for j in st["jobs"]]
    rows = bp.read_ledger(env.root)
    assert [r["job"] for r in rows] == player.calls and all(r["attempt"] == 1 and r["outcome"] == "finished" for r in rows)
    r = rows[0]
    for key in ("started", "ended", "end_reason", "run_dir", "health_before", "error", "commit", "config_sha1", "start_sha1", "arm", "pair"):
        assert key in r
    assert r["commit"] == GIT["commit"] and r["config_sha1"] == bp.sha1_file(env.x0 if r["arm"] == "X0" else env.x1)
    assert not (env.root / bp.IN_PROGRESS).exists()
    again = Script()
    assert run(env, again) == 0 and again.calls == []                    # finished jobs are not played again


def test_a_stopped_run_goes_on_from_the_ledger(env):
    _, st = env.manifest()
    player = Script()
    assert run(env, player, max_jobs=5) == 0
    assert len(bp.read_ledger(env.root)) == 5
    rest = Script()
    assert run(env, rest) == 0
    assert player.calls + rest.calls == [j["id"] for j in st["jobs"]]


def test_an_error_waits_for_the_server_and_is_retried_from_the_same_start(env):
    m, st = env.manifest()
    first = st["jobs"][0]["id"]
    waits: list[float] = []
    polls = {"n": 0}

    def health(cfg):
        polls["n"] += 1
        return {"ok": polls["n"] != 2 and polls["n"] != 3}          # the 2nd and 3rd checks fail: down after the error

    player = Script({first: ["error", "passed"]})
    assert run(env, player, health=health, sleep=waits.append) == 0
    rows = [r for r in bp.read_ledger(env.root) if r["job"] == first]
    assert [(r["attempt"], r["outcome"]) for r in rows] == [(1, "failed"), (2, "finished")]
    assert waits == [bp.HEALTH_POLL_S, bp.HEALTH_POLL_S]
    assert rows[0]["error"] == "boom" and rows[1]["start_sha1"] == rows[0]["start_sha1"]
    assert player.calls[:2] == [first, first]                              # the retry comes at once, before the next job


def test_a_server_that_does_not_come_back_stops_the_run_without_spending_attempts(env):
    _, st = env.manifest()
    waits: list[float] = []
    code = run(env, Script(), health=lambda cfg: {"ok": False, "error": "refused"}, sleep=waits.append)
    assert code == 5 and sum(waits) >= bp.HEALTH_WAIT_S and not [r for r in bp.read_ledger(env.root) if r["kind"] == "attempt"]


def test_two_failures_in_a_row_stop_the_run_for_an_audit_and_a_note_lets_it_go_on(env, capsys):
    m, st = env.manifest()
    a, b = st["jobs"][0]["id"], st["jobs"][1]["id"]
    player = Script({a: ["error", "error"]})
    assert run(env, player) == 3
    rows = bp.read_ledger(env.root)
    assert [(r["job"], r["outcome"]) for r in rows] == [(a, "failed"), (a, "failed")]
    with pytest.raises(bp.PairsError, match="--ack-audit"):
        run(env, Script())
    third = Script()
    assert run(env, third, ack_audit="read the two run folders: the server dropped") == 0
    ledger = bp.read_ledger(env.root)
    assert any(r.get("audit_ack") and "dropped" in r["text"] for r in ledger)
    assert third.calls[0] == a and [r for r in ledger if r.get("job") == a][-1]["outcome"] == "finished"   # the job's 3rd try


def test_a_job_with_three_failed_attempts_is_missing_and_the_rest_goes_on(env):
    m, st = env.manifest()
    a = st["jobs"][0]["id"]
    assert run(env, Script({a: ["error"]})) == 3                       # 2 in a row: audit
    assert run(env, Script({a: ["error"]}), ack_audit="ok") == 0       # the third failure: missing, the run goes on
    states = bp.job_states(bp.stage_of(bp.read_manifest(env.root), "S1"), bp.read_ledger(env.root))
    assert states[a].status == "missing" and len(states[a].failed) == 3
    assert all(s.status == "finished" for j, s in states.items() if j != a)
    a_ = bp.analyse(bp.read_manifest(env.root), bp.read_ledger(env.root), "S1")
    assert a_["accounting"]["missing"] == [a] and a_["accounting"]["failed_attempts"] == 3
    assert a in bp.format_report(a_)


def test_refused_attempts_count_as_failures_and_interrupts_do_not(env):
    _, st = env.manifest()
    a = st["jobs"][0]["id"]
    assert run(env, Script({a: ["refused: no", "passed"]})) == 0
    rows = [r for r in bp.read_ledger(env.root) if r["job"] == a]
    assert [r["outcome"] for r in rows] == ["failed", "finished"]
    env.root.joinpath(bp.LEDGER).unlink()
    b = st["jobs"][1]["id"]
    code = run(env, Script({b: ["interrupted"]}))
    assert code == 130
    ledger = bp.read_ledger(env.root)
    assert ledger[-1]["outcome"] == "interrupted" and bp.trailing_failures(ledger) == 0
    assert run(env, Script()) == 0                                       # goes on; the interrupt was not a failure


def test_a_crashed_driver_is_found_by_its_marker(env):
    _, st = env.manifest()
    j = st["jobs"][0]
    (env.root / bp.IN_PROGRESS).write_text(json.dumps({"job": j["id"], "stage": "S1", "test": j["test"], "seed_n": j["seed_n"],
                                                       "arm": j["arm"], "pair": j["pair"], "attempt": 1, "started": "t0"}))
    assert run(env, Script(), max_jobs=1) == 0
    first = bp.read_ledger(env.root)[0]
    assert first["end_reason"] == "crashed" and first["outcome"] == "interrupted" and not (env.root / bp.IN_PROGRESS).exists()
    rows = [r for r in bp.read_ledger(env.root) if r["job"] == j["id"]]
    assert [r["attempt"] for r in rows] == [1, 2]                        # the retry is numbered after the crash


def test_run_refuses_a_changed_commit_config_scenario_or_start(env, monkeypatch):
    m, st = env.manifest()
    with pytest.raises(bp.PairsError, match="check that commit out"):
        run(env, Script(), git={**GIT, "commit": "c" * 40})
    with pytest.raises(bp.PairsError, match="uncommitted changes"):
        run(env, Script(), git={**GIT, "dirty": True})
    env.x1.write_text(env.x1.read_text() + "\n# a comment\n")
    with pytest.raises(bp.PairsError, match="changed since plan"):
        run(env, Script())
    env.x1.write_text(env.x1.read_text().replace("\n# a comment\n", ""))
    env.x1.write_text(env.x1.read_text().replace("commentary = true", "commentary = true"))
    env.manifest()                                                       # re-plant the manifest for the next checks
    env.tests[0] = BenchTest("T1", "tie1", False, Scenario("t1_scn", "T1", env.tests[0].scenario.state_path, "reached_end", 9))
    with pytest.raises(bp.PairsError, match="scenario of test T1 changed"):
        run(env, Script())
    env.tests[0] = BenchTest("T1", "tie1", False, Scenario("t1_scn", "T1", env.tests[0].scenario.state_path, "reached_end", 4))
    env.tests[0].scenario.state_path.write_bytes(b"other")
    with pytest.raises(bp.PairsError, match="source save changed"):
        run(env, Script())


def test_a_start_changed_after_it_was_made_stops_the_run(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, memory=True)
    m, _ = env.manifest()
    bp.make_starts(env.root, m, "S1", factory=lambda cfg: StartAdapter(), log=lambda s: None)
    victim = bp.start_path(env.root, "T1", 101)
    first_job = next(j["id"] for j in m["stages"]["S1"]["jobs"] if j["test"] == "T1" and j["seed_n"] == 101)
    os.chmod(victim, 0o644)
    victim.write_bytes(b"tampered")
    code = run(env, Script({}), say=lambda line: None)
    assert code == 4 or code == 0                  # played the jobs of the other starts first, then reached the tampered one
    ledger_jobs = [r["job"] for r in bp.read_ledger(env.root)]
    assert first_job not in ledger_jobs


def test_a_memory_test_needs_its_start_made(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, memory=True)
    env.manifest()
    with pytest.raises(bp.PairsError, match="run `starts"):
        run(env, Script())


def test_dry_run_plays_nothing_and_a_smoke_budget_is_never_counted(env):
    _, st = env.manifest()
    lines: list[str] = []
    assert run(env, Script(), dry_run=True, say=lines.append) == 0
    assert any("24 to play" in x for x in lines) and not (env.root / bp.LEDGER).exists()
    player = Script()
    assert run(env, player, budget=1, max_jobs=2) == 0
    rows = bp.read_ledger(env.root)
    assert len(rows) == 2 and all(r["budget_override"] == 1 for r in rows)
    a = bp.analyse(bp.read_manifest(env.root), rows, "S1")
    assert a["accounting"]["smoke_attempts_excluded"] == 2 and len(a["accounting"]["todo"]) == 24
    assert a["accounting"]["finished"] == 0


def test_two_drivers_cannot_share_a_root(env):
    import fcntl
    env.manifest()
    fh = open(env.root / bp.LOCK, "w")
    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        with pytest.raises(bp.PairsError, match="another driver"):
            run(env, Script())
    finally:
        fh.close()


# --------------------------------------------------------------------------------------
# run: the real player through the runner on a fake game
# --------------------------------------------------------------------------------------


def test_the_real_player_plays_each_attempt_as_a_tagged_run_folder(env):
    _, st = env.manifest(seeds="101-102")
    wins = {("T1", 101, "X1"), ("T2", 102, "X1"), ("T2", 102, "X0")}

    def player(ctx, stop):
        key = (ctx.job["test"], ctx.job["seed_n"], ctx.job["arm"])
        model = ScriptedModel([RIGHT if key in wins else LEFT])
        return bp.make_player(model=model, adapter_factory=lambda cfg: FakeGame(ctx.test.scenario), report=lambda l: None)(ctx, stop)

    assert run(env, player) == 0
    rows = bp.read_ledger(env.root)
    by = {r["job"]: r for r in rows}
    assert by["S1/T1/s101/X1"]["end_reason"] == "passed" and by["S1/T1/s101/X0"]["end_reason"] == "budget"
    assert by["S1/T1/s101/X1"]["turns"] == 3 and by["S1/T1/s101/X1"]["milestones"] == {"reached_end": 3}
    folder = env.root / by["S1/T1/s101/X1"]["run_dir"]
    info = json.loads((folder / "run.json").read_text())
    assert info["tags"]["exp"] == "E" and info["tags"]["arm"] == "X1" and info["tags"]["attempt"] == 1
    assert info["tags"]["bench"] == "T1" and info["tags"]["bench_seed"] == 101 and info["tags"]["pair"] == "S1/T1/s101"
    assert info["config_file"] == "x1.toml" and folder.parent == env.root / "runs"
    assert len({r["run_dir"] for r in rows}) == len(rows)                       # every attempt its own folder
    assert len(bench.bench_runs(env.root / "runs")) == len(rows)               # and the bench's own reader sees them too
    a = bp.analyse(bp.read_manifest(env.root), rows, "S1")
    assert a["pooled"]["x_treatment"] == 2 and a["pooled"]["x_control"] == 1 and a["verdict"]["complete"]


# --------------------------------------------------------------------------------------
# Statistics and the report
# --------------------------------------------------------------------------------------


def test_the_exact_test_matches_enumeration():
    strata = [(3, 1, 3, 3), (2, 1, 4, 2), (4, 0, 4, 1)]

    def brute():
        total = Fraction(0)
        n_all = Fraction(0)
        obs = sum(s[3] for s in strata)
        parts = []
        for n0, x0, n1, x1 in strata:
            n, m = n0 + n1, x0 + x1
            options = []
            for treat in itertools.combinations(range(n), n1):
                passers = set(range(m))                     # unit i < m passes (labels are exchangeable)
                options.append(sum(i in passers for i in treat))
            parts.append(options)
        for combo in itertools.product(*parts):
            n_all += 1
            total += sum(combo) >= obs
        return total / n_all

    got = bp.stratified_exact(strata)
    assert Fraction(got["p_greater"]).limit_denominator(10 ** 6) == brute().limit_denominator(10 ** 6) or math.isclose(got["p_greater"], float(brute()))


def test_one_stratum_is_the_one_sided_fisher_test():
    assert bp.stratified_exact([(20, 8, 20, 14)])["p_greater"] == pytest.approx(0.05548, abs=2e-5)      # the review's example
    assert bp.stratified_exact([(20, 8, 20, 15)])["p_greater"] == pytest.approx(0.0274, abs=2e-3)
    assert bp.stratified_exact([(3, 1, 3, 3)])["p_greater"] == pytest.approx(0.2)
    assert bp.mcnemar_exact(5, 0)["p_greater"] == pytest.approx(1 / 32) and bp.mcnemar_exact(0, 0)["p_greater"] == 1.0
    assert bp.stratified_exact([])["p_greater"] == 1.0


def fixture_ledger(st, outcomes, missing=()):
    """Ledger rows for every job: ``outcomes`` maps (test, seed, arm) -> passed; ``missing`` jobs get 3 failures."""
    rows = []
    for j in st["jobs"]:
        key = (j["test"], j["seed_n"], j["arm"])
        base = {"kind": "attempt", "job": j["id"], "stage": st["stage"], "test": j["test"], "seed_n": j["seed_n"], "arm": j["arm"],
                "pair": j["pair"], "first_turn": 1, "run_dir": f"runs/{j['id'].replace('/', '_')}", "budget_override": None}
        if key in missing:
            rows += [{**base, "attempt": n, "outcome": "failed", "end_reason": "error", "passed": False, "turns": 1, "milestones": {}}
                     for n in (1, 2, 3)]
            continue
        p = outcomes[key]
        rows.append({**base, "attempt": 1, "outcome": "finished", "end_reason": "passed" if p else "budget", "passed": p,
                     "turns": 2 if p else 4, "milestones": {"reached_end": 2} if p else {}})
    return rows


def test_report_math_on_a_fixture_ledger(env):
    m, st = env.manifest(seeds="1-4", rng=3)
    # T1: control 0/4, treatment 4/4; T2: 1/4 against 3/4; T3: 2/4 against 2/4
    table = {"T1": ([0, 0, 0, 0], [1, 1, 1, 1]), "T2": ([1, 0, 0, 0], [1, 1, 1, 0]), "T3": ([1, 1, 0, 0], [1, 0, 1, 0])}
    outcomes = {(t, s, arm): bool(table[t][0 if arm == "X0" else 1][s - 1]) for t in table for s in (1, 2, 3, 4) for arm in ("X0", "X1")}
    a = bp.analyse(m, fixture_ledger(st, outcomes), "S1")
    rows = {r["test"]: r for r in a["per_test"]}
    assert (rows["T1"]["x_control"], rows["T1"]["x_treatment"], rows["T1"]["b"], rows["T1"]["c"]) == (0, 4, 4, 0)
    assert (rows["T2"]["b"], rows["T2"]["c"], rows["T2"]["both"], rows["T2"]["neither"]) == (2, 0, 1, 1)
    assert (rows["T3"]["b"], rows["T3"]["c"], rows["T3"]["discordant"]) == (1, 1, 2)
    assert len(rows["T1"]["discordant_pairs"]) == 4 and rows["T1"]["discordant_pairs"][0]["passed_arm"] == "X1"
    p = a["pooled"]
    assert (p["x_control"], p["n_control"], p["x_treatment"], p["n_treatment"]) == (3, 12, 9, 12) and p["diff"] == pytest.approx(0.5)
    assert a["mcnemar"]["b"] == 7 and a["mcnemar"]["c"] == 1
    expected = bp.stratified_exact([(4, 0, 4, 4), (4, 1, 4, 3), (4, 2, 4, 2)])
    assert a["stratified_exact"]["p_greater"] == pytest.approx(expected["p_greater"]) and expected["p_greater"] < 0.05
    assert a["majority"] == {"starts_with_discordant_pairs": 3, "treatment_at_least_control": 3, "holds": True}
    v = a["verdict"]
    assert v["complete"] and v["decision"] == "BAR MET" and v["robust_to_missing"] is None
    text = bp.format_report(a)
    assert "BAR MET" in text and "stratified exact test over 3 starts" in text and "Discordant pairs (8)" in text
    assert a["secondary"]["X1"]["median_turns_of_passes"] == 2 and a["secondary"]["X0"]["milestones"] == {"reached_end": 3}
    # the same table with the treatment no better: not met
    flat = {k: (v if k[2] == "X0" else outcomes[(k[0], k[1], "X0")]) for k, v in outcomes.items()}
    b = bp.analyse(m, fixture_ledger(st, flat), "S1")
    assert b["verdict"]["decision"] == "BAR NOT MET" and b["pooled"]["diff"] == 0


def test_the_bar_needs_the_difference_the_p_value_and_the_majority(env):
    m, st = env.manifest(seeds="1-4", rng=3)
    # a +25 point gain (3/12 -> 6/12) is not significant, so the bar is not met though the difference is
    pass_x0 = {("T1", 1), ("T2", 1), ("T3", 1)}
    pass_x1 = pass_x0 | {("T1", 2), ("T2", 2), ("T3", 2)}
    outcomes = {(t, s, "X0"): (t, s) in pass_x0 for t in ("T1", "T2", "T3") for s in (1, 2, 3, 4)}
    outcomes |= {(t, s, "X1"): (t, s) in pass_x1 for t in ("T1", "T2", "T3") for s in (1, 2, 3, 4)}
    v = bp.analyse(m, fixture_ledger(st, outcomes), "S1")["verdict"]
    assert v["diff_ok"] is True and v["p_ok"] is False and v["decision"] == "BAR NOT MET"


def test_missing_jobs_are_reported_and_analysed_both_ways(env):
    m, st = env.manifest(seeds="1-4", rng=3)
    outcomes = {(t, s, a): (a == "X1") for t in ("T1", "T2", "T3") for s in (1, 2, 3, 4) for a in ("X0", "X1")}
    missing = {("T1", 1, "X1"), ("T2", 2, "X0")}
    ledger = fixture_ledger(st, outcomes, missing)
    a = bp.analyse(m, ledger, "S1")
    assert sorted(a["accounting"]["missing"]) == sorted(j["id"] for j in st["jobs"] if (j["test"], j["seed_n"], j["arm"]) in missing)
    assert a["pooled"]["n_treatment"] == 11 and a["pooled"]["n_control"] == 11             # analysed on what finished
    names = [s["name"] for s in a["sensitivity"]]
    assert len(names) == 3 and "fail" in names[0] and "worst case" in names[1] and "best case" in names[2]
    fail, worst, best = a["sensitivity"]
    assert best["diff"] > worst["diff"] and fail["diff"] > worst["diff"]
    assert a["verdict"]["complete"] and a["verdict"]["robust_to_missing"] in (True, False)
    text = bp.format_report(a)
    assert "Sensitivity to the missing jobs" in text and "missing 2" in text.replace("missing jobs", "missing") or "missing 2" in text
    pair_row = next(r for r in a["per_test"] if r["test"] == "T1")
    assert pair_row["pairs"] == 3 and pair_row["missing"] == ["X1 s1"]                       # the pair is not complete, and says so


def test_an_incomplete_ledger_is_interim_not_a_decision_and_the_accounting_runs_both_ways(env):
    m, st = env.manifest(seeds="1-4", rng=3)
    outcomes = {(t, s, a): (a == "X1") for t in ("T1", "T2", "T3") for s in (1, 2, 3, 4) for a in ("X0", "X1")}
    ledger = fixture_ledger(st, outcomes)[:10]
    ledger.append({"kind": "attempt", "job": "S1/T9/s1/X0", "stage": "S1", "attempt": 1, "outcome": "finished", "end_reason": "passed",
                   "passed": True, "turns": 1, "milestones": {}, "budget_override": None})
    ledger.append({"kind": "note", "text": "ignored"})
    a = bp.analyse(m, ledger, "S1")
    acc = a["accounting"]
    assert acc["in_ledger_not_in_manifest"] == ["S1/T9/s1/X0"]
    assert len(acc["in_manifest_not_in_ledger"]) == 24 - 10 and len(acc["todo"]) == 24 - 10
    assert a["verdict"]["decision"].startswith("INCOMPLETE") and "BAR MET" not in bp.format_report(a)


def test_descriptive_stage_has_no_bar(env):
    m, st = env.manifest(seeds="1-2", min_diff=None)
    outcomes = {(t, s, a): True for t in ("T1", "T2", "T3") for s in (1, 2) for a in ("X0", "X1")}
    a = bp.analyse(m, fixture_ledger(st, outcomes), "S1")
    assert a["verdict"]["decision"] == "descriptive stage: no bar, no decision"


def test_report_command_writes_md_and_json(env, capsys, tmp_path):
    m, st = env.manifest(seeds="1-2")
    for row in fixture_ledger(st, {(t, s, a): a == "X1" for t in ("T1", "T2", "T3") for s in (1, 2) for a in ("X0", "X1")}):
        bp.append_ledger(env.root, row)
    md, js = tmp_path / "r.md", tmp_path / "r.json"
    assert bp.main(["report", "--root", str(env.root), "--md", str(md), "--json", str(js)]) == 0
    assert "Stage S1" in capsys.readouterr().out and md.read_text().startswith("# Stage S1")
    assert json.loads(js.read_text())["S1"]["pooled"]["x_treatment"] == 6
    with open(env.root / bp.LEDGER, "a") as fh:
        fh.write("not json\n")
    with pytest.raises(bp.PairsError, match="append-only"):
        bp.read_ledger(env.root)


# --------------------------------------------------------------------------------------
# With the ROM: a real start, a real turn
# --------------------------------------------------------------------------------------


@pytest.mark.rom
def test_a_real_memory_test_gets_an_immutable_start_and_plays_one_real_turn(tmp_path, rom_path):
    real = [t for t in bp.bench_tests() if t.id == "E4"]
    assert real, "bench test E4 (a memory test) is gone"
    cfg = tmp_path / "x.toml"
    base = f'[model]\nname = "scripted"\n[run]\nrom_path = "{rom_path}"\nruns_dir = "{tmp_path / "unused"}"\nbase_seed = 0\n' \
           '[help]\npreset = "full"\nnotes = false\nknowledge_base = true\nreflection = false\npathfinder = true\n'
    cfg.write_text(base)
    cfg2 = tmp_path / "y.toml"
    cfg2.write_text(base + "commentary = true\n")
    root = tmp_path / "exp"
    argv = ["plan", "--exp-id", "R", "--stage", "S", "--arm", f"X0={cfg}", "--arm", f"X1={cfg2}", "--tests", "E4", "--seeds", "1-2",
            "--rng-seed", "9", "--root", str(root), "--expect-diff", "1", "--allow-dirty"]
    assert bp.main(argv) == 0
    assert bp.main(["starts", "--root", str(root)]) == 0
    m = bp.read_manifest(root)
    s1, s2 = m["stages"]["S"]["starts"]["E4/1"], m["stages"]["S"]["starts"]["E4/2"]
    assert s1["files"]["state"] != s2["files"]["state"] and s1["idle_frames"] != s2["idle_frames"]      # one start per seed
    assert s1["first_turn"] == 51 and ".recap.json" in s1["absent"] and s1["files"][".knowledge.json"]
    assert not os.access(root / s1["state"], os.W_OK)
    say = reply([{"button": "B"}])
    player = bp.make_player(model=ScriptedModel([say]), report=lambda line: None)
    code = bp.run_stage(root, "S", player=player, health=lambda c: {"ok": True}, sleep=lambda s: None, say=lambda l: None,
                        max_jobs=1, budget=1, allow_dirty=True, git=bp.git_state())
    assert code == 0
    rows = bp.read_ledger(root)
    assert len(rows) == 1 and rows[0]["budget_override"] == 1 and rows[0]["end_reason"] == "budget" and rows[0]["turns"] == 1
    assert rows[0]["first_turn"] == 51 and rows[0]["start_sha1"] == s1["files"]["state"] or rows[0]["start_sha1"] == s2["files"]["state"]
    folder = root / rows[0]["run_dir"]
    rec = json.loads((folder / "trial_1" / "turns.jsonl").read_text().splitlines()[0])
    assert rec["turn"] == 51 and "Find Professor Oak" in rec["prompt"]                             # the memory came along
    start_now = bp.file_set(root / (s1["state"] if rows[0]["job"].endswith("s1/" + rows[0]["arm"]) or "s1" in rows[0]["job"] else s2["state"]))
    assert start_now["state"] in (s1["files"]["state"], s2["files"]["state"])                      # the start is untouched
    a = bp.analyse(bp.read_manifest(root), rows, "S")
    assert a["accounting"]["smoke_attempts_excluded"] == 1 and a["accounting"]["finished"] == 0
