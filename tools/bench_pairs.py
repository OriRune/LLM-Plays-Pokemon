"""The paired bench driver (WP5.8): two or more arms played from the same immutable starts, with a manifest, an
attempt ledger, a retry policy and a blocked analysis fixed before the first trial.

    .venv/bin/python tools/bench_pairs.py plan --exp-id A --stage A1 --arm X0=CONFIG --arm X1=CONFIG
            (--groups tie1 | --tests T1,T2) --seeds 101-106 --rng-seed N [--control X0 --treatment X1]
            [--expect-diff 1] [--min-diff 0.25 --alpha 0.05 | --descriptive] [--root DIR] [--allow-dirty] [--dry-run]
    .venv/bin/python tools/bench_pairs.py starts --root DIR --stage A1
    .venv/bin/python tools/bench_pairs.py run --root DIR --stage A1 [--max-jobs N] [--ack-audit NOTE] [--dry-run]
    .venv/bin/python tools/bench_pairs.py report --root DIR [--stage A1] [--md FILE] [--json FILE]

Why a driver of its own (the Codex review of Dec 7, 2026, finding 11): ``tools/bench.py run`` plays config, then
test, then seed, so one command plays all of one arm before the other; its skip key hashes the config's bytes
and nothing else (not the code, the save, its sidecars or the scenario); its report keeps the newest trial of a
(test, config, seed) and drops the rest; an ``error`` is played again only by a later command and then vanishes
from the report; and its seeded starts live at a path that a rebuild reuses. Here:

**The experiment root** (default ``runs/bench_exp/<exp-id>/``) holds ``manifest.json``, ``attempts.jsonl``,
``starts/`` and ``runs/`` (one ordinary run folder per attempt, tagged ``exp``, ``stage``, ``arm``, ``attempt``)
and nothing else; nothing is written to ``runs/bench/``.

**plan** writes the manifest of a stage: the commit (clean, unless ``--allow-dirty``, which is recorded), every
config file with its sha1 and its resolved, flattened config, the keys in which the arms differ (and the check
``--expect-diff N``: exactly N), each test with its scenario definition (pass, fail, record, budget) read from the
bench table at that moment, the sha1 of every start file and sidecar (absent sidecars recorded as absent), the
seeds, the RNG seed, the bar, and the whole job list in play order. Tests and groups (``tie1``, ``retreat``, ...)
are data: whatever ``harness.gen3.scenarios.BENCH`` holds. Order: seed-major; within a seed the tests are
shuffled, and within a pair the arms are put in a balanced random order (within a seed block the arms lead as
equally often as the number of tests allows); the shuffles come from ``random.Random`` seeded with the recorded
RNG seed, so the order is reproducible and the manifest is its own record. A stage is never overwritten.

**starts** makes, for every (test, seed) of a memory test, one immutable seeded start in ``starts/``: the save
after that seed's idle frames, written through the adapter (``bench.seeded_start``), every sidecar copied
explicitly, absent ones recorded as absent, every file hashed into the manifest and made read-only. It refuses to
overwrite a start and refuses when a source save changed since ``plan``. Both arms of a pair play from that one
file. A test that is not a memory test is started as a scenario (the idle frames are the seed's, recorded at
``plan``).

**run** plays the stage's jobs in manifest order, one at a time. It refuses to play on another commit than the
manifest's, or on a changed config, scenario or start. Each attempt is one line of ``attempts.jsonl`` (job,
attempt number, start and end times, end reason, run folder, the server's health before it, the error). Policy:

- an attempt that ends ``error`` or is ``refused`` waits until the model server answers (``GET /v1/models``, up to
  10 minutes) and is played again from the same start, at most 2 retries a job;
- two failed attempts in a row, across any jobs, stop the run for an audit; a later ``run`` refuses to go on until
  ``--ack-audit NOTE`` says it was looked at (the note is written into the ledger);
- a job with 3 failed attempts is ``missing``: reported, analysed both ways, never dropped silently;
- ``interrupted`` (Ctrl-C), a ``stopped`` trial and a crashed driver (found by ``in_progress.json``) are not
  failures: ``run`` again goes on from the ledger;
- ``--budget N`` plays every job short as a smoke test; those attempts are tagged, kept in the ledger and never
  counted by the report. A lock file keeps two drivers off one root.

**report** reads the manifest and the ledger only. Per stage: the accounting (planned, finished, missing, still to
play, attempts, and the jobs that are in the ledger but not the manifest and the other way round), a table per
start with the pairs, discordant pairs and rates, the pooled difference, a stratified exact test (conditional on
start: the exact Cochran-Mantel-Haenszel test, the sum over starts of the arm-1 passes against its exact
hypergeometric distribution, one-sided for the treatment), the exact McNemar test on discordant pairs as a second
look, the secondary readings (turns to the pass, censored at the budget; the other milestones reached), the
sensitivity of the verdict to the missing jobs (as a fail; worst case and best case for the treatment), and the
verdict against the bar fixed in the manifest. The verdict is made only when every job is finished or missing: a
partial ledger prints "INCOMPLETE" and the numbers are interim, never a decision (one look, at the end).
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import itertools
import json
import math
import os
import random
import shutil
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
_TOOLS = str(Path(__file__).resolve().parent)
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import bench  # noqa: E402  (tools/bench.py: the plan pieces, the seeded start, the run tags)
from harness.core.config import Config, ConfigError, apply_overrides, load_config  # noqa: E402
from harness.core.runner import idle_frames_for  # noqa: E402
from harness.core.saves import LOOP_SUFFIX, copy_checkpoint, read_checkpoint, sidecars  # noqa: E402

MANIFEST = "manifest.json"
LEDGER = "attempts.jsonl"
LOCK = "run.lock"
IN_PROGRESS = "in_progress.json"
STARTS = "starts"
RUNS = "runs"
VERSION = 1
FINISHED = tuple(bench.FINISHED)
"""End reasons of an attempt that gives the job its result."""
MAX_ATTEMPTS = 3
"""One try and two retries."""
AUDIT_AFTER = 2
"""Failed attempts in a row that stop the run for an audit."""
HEALTH_WAIT_S = 600.0
HEALTH_POLL_S = 15.0
KNOWN_SIDECARS = (".adapter.json", ".knowledge.json", ".notes.md", ".loop.json", ".story.json", ".recap.json")
"""Sidecars a start may carry; each is hashed, or recorded as absent."""
SEC_PER_TURN = 13.0
LOAD_S = 25.0


class PairsError(RuntimeError):
    """A refusal: the message says what to do."""


# --------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def sha1_file(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha1_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def rel(path: Path | str, base: Path = ROOT) -> str:
    p = Path(path)
    try:
        return str(p.resolve().relative_to(base.resolve()))
    except ValueError:
        return str(p)


def under(base: Path, text: str) -> Path:
    p = Path(text)
    return p if p.is_absolute() else base / p


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def json_text(obj: Any) -> str:
    return json.dumps(obj, indent=1, ensure_ascii=False, sort_keys=False, default=str) + "\n"


def parse_seeds(text: str) -> list[int]:
    """``101-106``, ``1,2,5`` or ``101-103,110``: distinct bench seed numbers, at least 1."""
    out: list[int] = []
    for part in (p.strip() for p in str(text).split(",") if p.strip()):
        lo, dash, hi = part.partition("-")
        try:
            out += list(range(int(lo), int(hi) + 1)) if dash else [int(lo)]
        except ValueError:
            raise PairsError(f"not a seed list: {text!r}") from None
    if not out or any(n < 1 for n in out) or len(set(out)) != len(out):
        raise PairsError(f"seed numbers must be distinct and at least 1: {text!r}")
    return out


def flatten_config(config: Config) -> dict[str, Any]:
    """``section.key`` -> value, every field of every section as plain JSON."""
    from dataclasses import fields

    def plain(v: Any) -> Any:
        if isinstance(v, (tuple, list)):
            return [plain(x) for x in v]
        if isinstance(v, Path):
            return str(v)
        if isinstance(v, (str, int, float, bool)) or v is None:
            return v
        if hasattr(v, "text") and hasattr(v, "places"):          # a config tip with places
            return {"text": v.text, "places": list(v.places)}
        return repr(v)

    out: dict[str, Any] = {}
    for section in ("model", "help", "prompt", "stuck", "story", "character", "walk", "run"):
        obj = getattr(config, section)
        for f in fields(obj):
            out[f"{section}.{f.name}"] = plain(getattr(obj, f.name))
    return out


def config_diff(a: dict[str, Any], b: dict[str, Any]) -> list[str]:
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


def git_state(cwd: Path = ROOT) -> dict[str, Any]:
    """The commit and whether the tree has uncommitted changes (ignored files do not count)."""
    def git(*args: str) -> str | None:
        try:
            r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return None
        return r.stdout.strip() if r.returncode == 0 else None

    commit = git("rev-parse", "HEAD")
    status = git("status", "--porcelain")
    return {"commit": commit, "dirty": None if status is None else bool(status), "worktree": str(cwd)}


def file_set(state: Path) -> dict[str, str | None]:
    """The sha1 of a save and of every sidecar beside it; a sidecar a save may carry and does not is None."""
    out: dict[str, str | None] = {"state": sha1_file(state)}
    present = {p.name[len(state.name):]: p for p in sidecars(state)}
    for suffix in sorted(set(KNOWN_SIDECARS) | set(present)):
        out[suffix] = sha1_file(present[suffix]) if suffix in present else None
    return out


def files_problems(state: Path, expected: dict[str, str | None]) -> list[str]:
    """What differs between the files beside ``state`` and the hashes recorded for them."""
    if not state.is_file():
        return [f"{state}: missing"]
    now = file_set(state)
    return [f"{state.name}{'' if k == 'state' else k}: {'absent' if now.get(k) is None else 'present'}, "
            f"recorded {'absent' if expected.get(k) is None else 'present'}" if (now.get(k) is None) != (expected.get(k) is None)
            else f"{state.name}{'' if k == 'state' else k}: changed since it was recorded"
            for k in sorted(set(now) | set(expected)) if now.get(k) != expected.get(k)]


def bench_tests() -> list[Any]:
    """Every test of the bench table, in table order (read when called, so a table that grew is seen)."""
    from harness.gen3 import scenarios
    return list(scenarios.BENCH)


# --------------------------------------------------------------------------------------
# The manifest
# --------------------------------------------------------------------------------------


def read_manifest(root: Path) -> dict[str, Any]:
    path = Path(root) / MANIFEST
    if not path.is_file():
        raise PairsError(f"{path}: no manifest (run plan first)")
    return json.loads(path.read_text(encoding="utf-8"))


def write_manifest(root: Path, manifest: dict[str, Any]) -> None:
    atomic_write(Path(root) / MANIFEST, json_text(manifest))


def stage_of(manifest: dict[str, Any], stage: str | None) -> dict[str, Any]:
    stages = manifest.get("stages") or {}
    if stage is None:
        if len(stages) != 1:
            raise PairsError(f"name a stage with --stage: {', '.join(stages) or 'none planned'}")
        stage = next(iter(stages))
    if stage not in stages:
        raise PairsError(f"no stage {stage!r} in the manifest; planned: {', '.join(stages) or 'none'}")
    return stages[stage]


def order_jobs(stage: str, tests: Sequence[str], seeds: Sequence[int], arms: Sequence[str], rng_seed: int | str) -> list[dict[str, Any]]:
    """The play order: seed-major; tests shuffled within each seed; within a pair the arms in a balanced random
    order (each seed block cycles through a shuffled pool of orders, so no arm leads more than one pair more
    than another when the arms are two). Reproducible from ``rng_seed``."""
    rng = random.Random(f"{rng_seed}/{stage}")
    perms = list(itertools.permutations(arms)) if len(arms) <= 3 else [tuple(arms[i:] + arms[:i]) for i in range(len(arms))]
    jobs: list[dict[str, Any]] = []
    position = 0
    for seed in seeds:
        block = list(tests)
        rng.shuffle(block)
        pool: list[tuple[str, ...]] = []
        while len(pool) < len(block):
            more = list(perms)
            rng.shuffle(more)
            pool += more
        for test, order in zip(block, pool):
            pair = f"{stage}/{test}/s{seed}"
            for slot, arm in enumerate(order):
                jobs.append({"id": f"{pair}/{arm}", "pair": pair, "stage": stage, "test": test, "seed_n": seed,
                             "arm": arm, "slot": slot, "position": position})
                position += 1
    return jobs


def scenario_record(test: Any) -> dict[str, Any]:
    s = test.scenario
    return {"name": s.name, "pass": s.pass_milestone, "fail": list(s.fail_milestones), "record": list(s.record_milestones),
            "budget": s.budget_turns, "state": rel(s.state_path)}


def condition_problems(names: Sequence[str]) -> list[str]:
    """Names of a scenario's conditions that the milestone tracker does not know (a typo would play a whole stage
    that can never pass). Tests of the driver itself, whose made-up scenarios name made-up milestones, replace it."""
    from harness.gen3.milestones import MilestoneTracker
    try:
        MilestoneTracker().watch(names)
    except ValueError as exc:
        return [str(exc)]
    return []


def pick_tests(groups: str | None, ids: str | None) -> list[Any]:
    table = bench_tests()
    by_id = {t.id.casefold(): t for t in table}
    chosen: list[Any] = []
    if ids:
        for key in (x.strip() for x in ids.split(",") if x.strip()):
            if key.casefold() not in by_id:
                raise PairsError(f"unknown bench test {key!r}; known: {', '.join(t.id for t in table)}")
            chosen.append(by_id[key.casefold()])
    if groups:
        wanted = [g.strip() for g in groups.split(",") if g.strip()]
        known = {t.group for t in table}
        for g in wanted:
            if g not in known:
                raise PairsError(f"no bench test is in group {g!r}; groups in the table: {', '.join(sorted(known))}")
        chosen += [t for t in table if t.group in wanted]
    if not chosen:
        raise PairsError("name the tests: --groups G or --tests T1,T2")
    seen: set[str] = set()
    return [t for t in table if t in chosen and not (t.id in seen or seen.add(t.id))]


def plan_stage(*, root: Path, exp_id: str, stage: str, arms: Sequence[tuple[str, Path]], tests: Sequence[Any],
               seeds: Sequence[int], rng_seed: int, control: str | None = None, treatment: str | None = None,
               expect_diff: int | None = None, min_diff: float | None = 0.25, alpha: float = 0.05,
               allow_dirty: bool = False, allow_model_diff: bool = False, git: dict[str, Any] | None = None,
               sec_per_turn: float = SEC_PER_TURN, horizon: str | None = None) -> dict[str, Any]:
    """Build one stage of the manifest (not written). Raises PairsError on any refusal."""
    if len(arms) < 2:
        raise PairsError("give at least two arms: --arm NAME=CONFIG --arm NAME=CONFIG")
    names = [n for n, _ in arms]
    if len(set(names)) != len(names):
        raise PairsError(f"arm names must differ: {names}")
    control = control or names[0]
    treatment = treatment or names[1]
    for who in (control, treatment):
        if who not in names:
            raise PairsError(f"{who!r} is not an arm: {names}")
    g = git if git is not None else git_state()
    if g.get("commit") is None:
        raise PairsError("cannot read the git commit; the manifest must name the code it was planned on")
    if g.get("dirty") and not allow_dirty:
        raise PairsError("the working tree is not clean: commit first (--allow-dirty records the dirt and goes on)")
    resolved: dict[str, dict[str, Any]] = {}
    arm_info: dict[str, Any] = {}
    configs: dict[str, Config] = {}
    for name, path in arms:
        path = Path(path)
        if not path.is_file():
            raise PairsError(f"{path}: no such config")
        cfg = load_config(path)
        configs[name] = cfg
        resolved[name] = flatten_config(cfg)
        arm_info[name] = {"config": rel(path), "sha1": sha1_file(path), "resolved": resolved[name]}
    base = resolved[control]
    differ = {n: config_diff(base, resolved[n]) for n in names if n != control}
    for n, keys in differ.items():
        arm_info[n]["differs_from_control"] = keys
    fixed = [k for k in base if k.startswith("model.") or k in ("run.base_seed", "run.max_idle_frames")]
    bad = sorted({k for n in names for k in config_diff({x: base[x] for x in fixed}, {x: resolved[n].get(x) for x in fixed})})
    if bad and not allow_model_diff:
        raise PairsError("the arms differ in the model block or the seed settings, which a paired comparison holds "
                         f"fixed: {', '.join(bad)} (--allow-model-diff to compare models on purpose)")
    if expect_diff is not None:
        for n, keys in differ.items():
            if len(keys) != expect_diff:
                raise PairsError(f"{n} differs from {control} in {len(keys)} values, expected {expect_diff}: {', '.join(keys)}")
    test_info: dict[str, Any] = {}
    idle: dict[str, int] = {}
    starts: dict[str, Any] = {}
    for t in tests:
        sc = t.scenario
        src = Path(sc.state_path)
        if not src.is_file():
            raise PairsError(f"{src}: the save of test {t.id} is missing (tools/bench.py build makes it)")
        bad_names = condition_problems(sc.watched())
        if bad_names:
            raise PairsError(f"test {t.id}: {bad_names[0]}")
        files = file_set(src)
        if t.memory:
            missing = [s for s in (".adapter.json", ".knowledge.json", LOOP_SUFFIX) if files.get(s) is None]
            if missing:
                raise PairsError(f"{src}: a memory test's save lacks {', '.join(missing)}")
        test_info[t.id] = {"id": t.id, "group": t.group, "memory": bool(t.memory), "scenario": scenario_record(t),
                           "scenario_sha1": sha1_text(json.dumps(scenario_record(t), sort_keys=True)),
                           "source_files": files}
        for n in seeds:
            trial_seed = configs[control].run.base_seed + n
            idle[f"{t.id}/{n}"] = idle_frames_for(trial_seed, configs[control].run.max_idle_frames)
            if not t.memory:
                starts[f"{t.id}/{n}"] = {"kind": "scenario", "idle_frames": idle[f"{t.id}/{n}"], "first_turn": 1,
                                         "files": {"state": files["state"]}}
    ids = [t.id for t in tests]
    jobs = order_jobs(stage, ids, list(seeds), names, rng_seed)
    turns = sum(test_info[j["test"]]["scenario"]["budget"] for j in jobs)
    return {
        "stage": stage, "exp_id": exp_id, "planned": now_iso(), "commit": g["commit"], "dirty": bool(g.get("dirty")),
        "worktree": g.get("worktree"), "rng_seed": rng_seed, "arms": arm_info, "arm_order": names,
        "control": control, "treatment": treatment, "expect_diff": expect_diff, "seeds": list(seeds),
        "tests": test_info, "idle_frames": idle, "starts": starts, "jobs": jobs,
        "bar": None if min_diff is None else {"min_diff": min_diff, "alpha": alpha, "one_sided": True,
                                               "majority_of_starts_with_discordant_pairs": True},
        "horizon": horizon or f"the end of stage {stage}: every one of its {len(jobs)} jobs finished or missing; one look",
        "ceiling_turns": turns, "estimate_hours": round((turns * sec_per_turn + len(jobs) * LOAD_S) / 3600, 2),
        "policy": {"max_attempts": MAX_ATTEMPTS, "audit_after_failed_in_a_row": AUDIT_AFTER, "health_wait_s": HEALTH_WAIT_S},
    }


def describe_plan(st: dict[str, Any]) -> str:
    lines = [f"stage {st['stage']} of experiment {st['exp_id']} on commit {st['commit'][:10]}"
             + (" (DIRTY tree, recorded)" if st["dirty"] else ""),
             f"  arms: " + ", ".join(f"{n}={a['config']}" for n, a in st["arms"].items()),
             f"  control {st['control']}, treatment {st['treatment']}; differing keys: "
             + "; ".join(f"{n}: {', '.join(a.get('differs_from_control', [])) or '-'}" for n, a in st["arms"].items() if n != st["control"]),
             f"  tests ({len(st['tests'])}): " + ", ".join(f"{t['id']}[{t['group']}] pass {t['scenario']['pass']} budget {t['scenario']['budget']}"
                                                         for t in st["tests"].values()),
             f"  seeds {st['seeds'][0]}..{st['seeds'][-1]} ({len(st['seeds'])}); rng seed {st['rng_seed']}; "
             f"{len(st['jobs'])} jobs, at most {st['ceiling_turns']} turns, about {st['estimate_hours']} h",
             f"  bar: " + ("none (descriptive)" if st["bar"] is None else
                           f"pooled difference >= {st['bar']['min_diff']:.0%}, one-sided p < {st['bar']['alpha']}, "
                           f"treatment >= control on a majority of starts with discordant pairs"),
             f"  decision: {st['horizon']}"]
    first = st["jobs"][:6]
    lines.append("  first jobs: " + ", ".join(j["id"] for j in first))
    return "\n".join(lines)


def cmd_plan(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve() if args.root else ROOT / "runs" / "bench_exp" / args.exp_id
    tests = pick_tests(args.groups, args.tests)
    arms = []
    for item in args.arm:
        name, eq, path = item.partition("=")
        if not eq or not name or not path:
            raise PairsError(f"--arm wants NAME=CONFIG, got {item!r}")
        arms.append((name, Path(path) if Path(path).is_file() else under(ROOT, path)))
    st = plan_stage(root=root, exp_id=args.exp_id, stage=args.stage, arms=arms, tests=tests, seeds=parse_seeds(args.seeds),
                    rng_seed=args.rng_seed, control=args.control, treatment=args.treatment, expect_diff=args.expect_diff,
                    min_diff=None if args.descriptive else args.min_diff, alpha=args.alpha, allow_dirty=args.allow_dirty,
                    allow_model_diff=args.allow_model_diff, sec_per_turn=args.sec_per_turn)
    print(describe_plan(st))
    if args.dry_run:
        print("(dry run: nothing written)")
        return 0
    path = root / MANIFEST
    manifest = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    if manifest is not None:
        if args.stage in manifest["stages"]:
            raise PairsError(f"stage {args.stage!r} is already planned in {path}; a planned stage is never overwritten")
        if manifest["commit"] != st["commit"] or manifest["dirty"] != st["dirty"]:
            raise PairsError("the manifest was planned on another commit; plan this stage in a new experiment root")
    else:
        manifest = {"version": VERSION, "exp_id": args.exp_id, "commit": st["commit"], "dirty": st["dirty"],
                    "worktree": st["worktree"], "created": now_iso(), "stages": {}}
    manifest["stages"][args.stage] = st
    root.mkdir(parents=True, exist_ok=True)
    write_manifest(root, manifest)
    print(f"wrote {path}")
    return 0


# --------------------------------------------------------------------------------------
# The starts
# --------------------------------------------------------------------------------------


def start_path(root: Path, test: str, seed: int) -> Path:
    return Path(root) / STARTS / f"{test.lower()}_s{seed}.state"


def make_starts(root: Path, manifest: dict[str, Any], stage_name: str, *, factory: Callable[[Config], Any] | None = None,
                only: Sequence[str] | None = None, log: Callable[[str], None] = print) -> list[str]:
    """One immutable seeded start per (test, seed) of a memory test of the stage. Returns the keys made."""
    st = stage_of(manifest, stage_name)
    if factory is None:
        from harness.__main__ import gen3_adapter_factory as factory
    control = load_config(under(ROOT, st["arms"][st["control"]]["config"]))
    made: list[str] = []
    for tid, info in st["tests"].items():
        if only and tid not in only:
            continue
        test = next((t for t in bench_tests() if t.id == tid), None)
        if test is None:
            raise PairsError(f"test {tid} is no longer in the bench table")
        src = Path(test.scenario.state_path)
        problems = files_problems(src, info["source_files"])
        if problems:
            raise PairsError("a source save changed since plan: " + "; ".join(problems))
        if not info["memory"]:
            continue
        for seed in st["seeds"]:
            key = f"{tid}/{seed}"
            dst = start_path(root, tid, seed)
            recorded = st["starts"].get(key)
            if recorded is not None:
                bad = files_problems(dst, recorded["files"])
                if bad:
                    raise PairsError(f"{key}: the start was made and is not intact now: {'; '.join(bad)}")
                log(f"  {key}: already made, intact")
                continue
            if dst.exists() or any(p for p in sidecars(dst)):
                raise PairsError(f"{dst} exists but the manifest has no record of it: not overwritten (move it aside)")
            job = bench.Job(Path(), control, "", test, seed)
            scratch = Path(root) / ".starts_tmp" / f"{tid}_s{seed}"
            shutil.rmtree(scratch, ignore_errors=True)
            tmp_state = bench.seeded_start(job, scratch, factory)
            dst.parent.mkdir(parents=True, exist_ok=True)
            copy_checkpoint(tmp_state, dst.parent, dst.name)
            shutil.rmtree(scratch, ignore_errors=True)
            files = file_set(dst)
            for p in (dst, *sidecars(dst)):
                os.chmod(p, 0o444)
            loop = json.loads(dst.with_name(dst.name + LOOP_SUFFIX).read_text(encoding="utf-8"))
            st["starts"][key] = {"kind": "memory", "state": rel(dst, Path(root)), "idle_frames": st["idle_frames"][key],
                                 "first_turn": int(loop["turn"]) + 1, "files": files, "made": now_iso(),
                                 "absent": sorted(k for k, v in files.items() if v is None)}
            write_manifest(root, manifest)
            made.append(key)
            log(f"  {key}: made {rel(dst, Path(root))} (idle {st['idle_frames'][key]}, first turn {loop['turn'] + 1}, "
                f"absent: {', '.join(st['starts'][key]['absent']) or 'none'})")
    return made


def cmd_starts(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    manifest = read_manifest(root)
    made = make_starts(root, manifest, args.stage or stage_of(manifest, None)["stage"],
                       only=[x for x in (args.only or "").split(",") if x] or None)
    print(f"{len(made)} starts made")
    return 0


# --------------------------------------------------------------------------------------
# The ledger
# --------------------------------------------------------------------------------------


def read_ledger(root: Path) -> list[dict[str, Any]]:
    path = Path(root) / LEDGER
    if not path.is_file():
        return []
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            raise PairsError(f"{path}:{n}: not JSON; the ledger is append-only and must not be edited") from None
    return rows


def append_ledger(root: Path, row: dict[str, Any]) -> None:
    path = Path(root) / LEDGER
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


@dataclass
class JobState:
    job: dict[str, Any]
    attempts: list[dict[str, Any]] = field(default_factory=list)
    """Real attempts (not smoke), in order, every outcome."""

    @property
    def finished(self) -> list[dict[str, Any]]:
        return [a for a in self.attempts if a.get("end_reason") in FINISHED]

    @property
    def failed(self) -> list[dict[str, Any]]:
        return [a for a in self.attempts if a.get("outcome") == "failed"]

    @property
    def status(self) -> str:
        if self.finished:
            return "finished"
        return "missing" if len(self.failed) >= MAX_ATTEMPTS else "todo"


def job_states(stage: dict[str, Any], ledger: Sequence[dict[str, Any]]) -> dict[str, JobState]:
    states = {j["id"]: JobState(j) for j in stage["jobs"]}
    for row in ledger:
        if row.get("kind") != "attempt" or row.get("stage") != stage["stage"] or row.get("budget_override"):
            continue
        if row.get("job") in states:
            states[row["job"]].attempts.append(row)
    return states


def trailing_failures(ledger: Sequence[dict[str, Any]]) -> int:
    """Failed attempts at the end of the ledger since the last finished attempt or audit note (smoke and
    interrupted attempts are skipped over)."""
    n = 0
    for row in reversed(ledger):
        if row.get("kind") == "note" and row.get("audit_ack"):
            break
        if row.get("kind") != "attempt" or row.get("budget_override"):
            continue
        if row.get("outcome") == "failed":
            n += 1
        elif row.get("outcome") == "finished":
            break
    return n


# --------------------------------------------------------------------------------------
# Playing
# --------------------------------------------------------------------------------------


@dataclass
class Played:
    end_reason: str
    run_dir: Path | None = None
    passed: bool = False
    turns: int = 0
    milestones: dict[str, int] = field(default_factory=dict)
    error: str | None = None


@dataclass
class PlayCtx:
    """What a player needs to play one attempt."""

    job: dict[str, Any]
    stage: dict[str, Any]
    test: Any
    config: Config
    config_path: Path
    digest: str
    start: Path | None
    runs_dir: Path
    attempt: int
    budget: int | None = None
    exp_id: str = ""

    def tags(self) -> dict[str, Any]:
        t = {"bench": self.test.id, "bench_config": self.config_path.name, "bench_config_sha1": self.digest,
             "bench_seed": self.job["seed_n"], "trial_seed": self.config.run.base_seed + self.job["seed_n"],
             "model": self.config.model.name, "exp": self.exp_id, "stage": self.stage["stage"], "arm": self.job["arm"],
             "pair": self.job["pair"], "attempt": self.attempt}
        if self.budget is not None:
            t["bench_budget"] = self.budget
        return t


def make_player(*, model: Any = None, adapter_factory: Callable[[Config], Any] | None = None,
                report: Callable[[str], None] | None = None) -> Callable[[PlayCtx, Callable[[], bool]], Played]:
    """The real player: one attempt through the normal runner, from the immutable start (a memory test is a
    resume of it, any other a scenario). ``model`` and ``adapter_factory(config)`` stand in for the real ones in
    tests."""
    def play(ctx: PlayCtx, stop: Callable[[], bool]) -> Played:
        from harness.__main__ import gen3_adapter_factory
        from harness.core.model_client import ModelClient
        from harness.core.runner import RunnerError, resume_run, run_scenario

        make = adapter_factory or gen3_adapter_factory
        scenario = ctx.test.scenario
        trial_seed = ctx.config.run.base_seed + ctx.job["seed_n"]
        config = apply_overrides(ctx.config, {
            "run.runs_dir": str(ctx.runs_dir), "run.trials": 1, "run.extra_trials_on_split": 0,
            "run.base_seed": trial_seed - 1, "run.scenario": scenario.name})
        mdl = model if model is not None else ModelClient(config.model)
        common = dict(report=report or (lambda line: print(f"  {line}")), should_stop=stop,
                      config_file=ctx.config_path.name, tags=ctx.tags(), budget_turns=ctx.budget)
        factory = lambda: make(config)  # noqa: E731
        try:
            if ctx.test.memory:
                if ctx.start is None:
                    raise PairsError("a memory test needs its start (run `starts`)")
                out = resume_run(config, factory, mdl, read_checkpoint(ctx.start), scenario_name=scenario.name, **common)
            else:
                out = run_scenario(config, factory, mdl, **common)
        except RunnerError as exc:
            return Played(f"refused: {exc}", error=str(exc))
        if out.interrupted or not out.trials:
            return Played("interrupted", out.run_dir)
        o = out.trials[0]
        return Played(o.end_reason, out.run_dir, bool(o.passed), int(o.turns), dict(o.milestones), o.error)
    return play


def default_health(config: Config) -> dict[str, Any]:
    """The model server answers ``GET /v1/models``?"""
    from harness.core.model_client import ModelClient, ModelError
    try:
        names = list(ModelClient(config.model).list_models())
        return {"ok": True, "models": names, "at": now_iso()}
    except ModelError as exc:
        return {"ok": False, "error": f"{exc.kind}: {exc.message}", "at": now_iso()}
    except Exception as exc:  # noqa: BLE001 - a health check never raises
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "at": now_iso()}


def wait_healthy(health: Callable[[Config], dict[str, Any]], config: Config, *, sleep: Callable[[float], None],
                 limit_s: float = HEALTH_WAIT_S, poll_s: float = HEALTH_POLL_S) -> tuple[bool, dict[str, Any], float]:
    """Poll until the server answers or ``limit_s`` seconds (counted from the sleeps) have passed."""
    waited = 0.0
    while True:
        h = health(config)
        if h.get("ok"):
            return True, h, waited
        if waited >= limit_s:
            return False, h, waited
        sleep(poll_s)
        waited += poll_s


def verify_stage(root: Path, manifest: dict[str, Any], st: dict[str, Any], *, git: dict[str, Any] | None = None,
                 allow_dirty: bool = False) -> dict[str, tuple[Config, Path, str, Any]]:
    """Everything the manifest recorded is as it was; returns arm -> (config, path, sha1) and test objects."""
    g = git if git is not None else git_state()
    if g.get("commit") != manifest["commit"]:
        raise PairsError(f"the code is on commit {str(g.get('commit'))[:10]}, the manifest was planned on "
                         f"{manifest['commit'][:10]}: check that commit out (or plan again)")
    if g.get("dirty") and not manifest.get("dirty") and not allow_dirty:
        raise PairsError("the working tree has uncommitted changes since the manifest was planned on a clean commit")
    arms: dict[str, Any] = {}
    for name, info in st["arms"].items():
        path = under(ROOT, info["config"])
        if not path.is_file() or sha1_file(path) != info["sha1"]:
            raise PairsError(f"config {info['config']} changed since plan")
        cfg = load_config(path)
        if flatten_config(cfg) != info["resolved"]:
            raise PairsError(f"config {info['config']} resolves differently now than at plan")
        arms[name] = (cfg, path, info["sha1"])
    tests = {t.id: t for t in bench_tests()}
    for tid, info in st["tests"].items():
        t = tests.get(tid)
        if t is None:
            raise PairsError(f"test {tid} is not in the bench table now")
        if sha1_text(json.dumps(scenario_record(t), sort_keys=True)) != info["scenario_sha1"]:
            raise PairsError(f"the scenario of test {tid} changed since plan (pass, fail, record, budget or save)")
        bad = files_problems(Path(t.scenario.state_path), info["source_files"])
        if bad:
            raise PairsError("a source save changed since plan: " + "; ".join(bad))
    return {"arms": arms, "tests": tests}  # type: ignore[return-value]


def run_stage(root: Path, stage_name: str | None, *, player: Callable[[PlayCtx, Callable[[], bool]], Played],
              health: Callable[[Config], dict[str, Any]] = default_health, stop: Callable[[], bool] = lambda: False,
              sleep: Callable[[float], None] = time.sleep, say: Callable[[str], None] = print,
              max_jobs: int | None = None, budget: int | None = None, ack_audit: str | None = None,
              git: dict[str, Any] | None = None, allow_dirty: bool = False, dry_run: bool = False) -> int:
    """Play what is left of a stage. Exit codes: 0 done (or ``max_jobs`` reached), 3 stopped for an audit,
    4 a start or config is not as recorded, 5 the server did not come back, 130 interrupted."""
    root = Path(root)
    manifest = read_manifest(root)
    st = stage_of(manifest, stage_name)
    checked = verify_stage(root, manifest, st, git=git, allow_dirty=allow_dirty)
    ledger = read_ledger(root)
    states = job_states(st, ledger)
    todo = [j for j in st["jobs"] if states[j["id"]].status == "todo"]
    n_fin = sum(s.status == "finished" for s in states.values())
    n_missing = sum(s.status == "missing" for s in states.values())
    turns = sum(st["tests"][j["test"]]["scenario"]["budget"] if budget is None else budget for j in todo)
    say(f"stage {st['stage']}: {len(st['jobs'])} jobs, {n_fin} finished, {n_missing} missing, {len(todo)} to play "
        f"(at most {turns} turns)")
    if dry_run:
        for j in todo[:40]:
            a = len(states[j["id"]].failed)
            say(f"  play {j['id']}" + (f" (failed {a} times before)" if a else ""))
        if len(todo) > 40:
            say(f"  ... and {len(todo) - 40} more")
        return 0
    lock = open(root / LOCK, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise PairsError(f"{root / LOCK}: another driver is running on this root") from None
    try:
        marker = root / IN_PROGRESS
        if marker.is_file():
            info = json.loads(marker.read_text(encoding="utf-8"))
            append_ledger(root, {"kind": "attempt", **{k: info.get(k) for k in ("job", "stage", "test", "seed_n", "arm", "pair",
                                                                               "attempt", "started")},
                                 "ended": now_iso(), "outcome": "interrupted", "end_reason": "crashed",
                                 "note": "found in_progress.json: the driver died during this attempt"})
            marker.unlink()
            ledger = read_ledger(root)
            states = job_states(st, ledger)
        tail = trailing_failures(ledger)
        if tail >= AUDIT_AFTER:
            if not ack_audit:
                raise PairsError(f"the last {tail} attempts failed and the run was stopped for an audit: read the "
                                 f"ledger and the failed run folders, then run again with --ack-audit NOTE")
            append_ledger(root, {"kind": "note", "at": now_iso(), "audit_ack": True, "text": ack_audit})
            say(f"audit acknowledged: {ack_audit}")
        elif ack_audit:
            append_ledger(root, {"kind": "note", "at": now_iso(), "audit_ack": True, "text": ack_audit})
        consecutive = 0
        played_jobs = 0
        runs_dir = root / RUNS
        for job in st["jobs"]:
            s = states[job["id"]]
            if s.status != "todo":
                continue
            while True:
                if stop():
                    say("Stopped. Run the same command again to go on.")
                    return 130
                cfg, cfg_path, digest = checked["arms"][job["arm"]]
                ok, h, waited = wait_healthy(health, cfg, sleep=sleep)
                if not ok:
                    append_ledger(root, {"kind": "note", "at": now_iso(), "text": f"model server not answering before {job['id']}: {h.get('error')}"})
                    say(f"the model server did not answer for {waited:.0f} s ({h.get('error')}); stopping. Run again when it is up.")
                    return 5
                key = f"{job['test']}/{job['seed_n']}"
                start_info = st["starts"].get(key)
                start = None
                if st["tests"][job["test"]]["memory"]:
                    if start_info is None:
                        raise PairsError(f"{key}: no start made (run `starts --stage {st['stage']}` first)")
                    start = Path(root) / start_info["state"]
                bad = files_problems(start, start_info["files"]) if start is not None else \
                    files_problems(Path(checked["tests"][job["test"]].scenario.state_path), st["tests"][job["test"]]["source_files"])
                if bad:
                    say("a start is not as recorded: " + "; ".join(bad))
                    return 4
                attempt = len(s.attempts) + 1
                ctx = PlayCtx(job, st, checked["tests"][job["test"]], cfg, cfg_path, digest, start, runs_dir, attempt,
                              budget, manifest.get("exp_id", ""))
                began = now_iso()
                atomic_write(marker, json_text({**{k: job[k] for k in ("stage", "test", "seed_n", "arm", "pair")},
                                                 "job": job["id"], "attempt": attempt, "started": began, "pid": os.getpid()}))
                say(f"[{job['position'] + 1}/{len(st['jobs'])}] {job['id']} attempt {attempt}")
                played = player(ctx, stop)
                outcome = "finished" if played.end_reason in FINISHED else \
                    "interrupted" if played.end_reason in ("interrupted", "stopped") else "failed"
                first_turn = int((start_info or {}).get("first_turn") or 1)
                row = {"kind": "attempt", "job": job["id"], "stage": st["stage"], "test": job["test"], "seed_n": job["seed_n"],
                       "trial_seed": cfg.run.base_seed + job["seed_n"], "arm": job["arm"], "pair": job["pair"],
                       "position": job["position"], "attempt": attempt, "started": began, "ended": now_iso(),
                       "outcome": outcome, "end_reason": played.end_reason, "passed": bool(played.passed),
                       "turns": int(played.turns), "first_turn": first_turn, "milestones": dict(played.milestones),
                       "run_dir": rel(played.run_dir, root) if played.run_dir else None, "health_before": h,
                       "waited_s": waited, "error": played.error, "budget_override": budget,
                       "commit": manifest["commit"], "config_sha1": digest,
                       "start_sha1": (start_info or {}).get("files", {}).get("state")}
                append_ledger(root, row)
                marker.unlink(missing_ok=True)
                s.attempts.append(row) if budget is None else None
                say(f"  -> {played.end_reason}" + (f" ({played.error})" if played.error and outcome == "failed" else ""))
                if outcome == "finished":
                    consecutive = 0
                    break
                if outcome == "interrupted":
                    say("Stopped. Run the same command again to go on.")
                    return 130
                if budget is not None:
                    return 3
                consecutive += 1
                if consecutive >= AUDIT_AFTER:
                    say(f"{consecutive} attempts failed in a row: the run is stopped for an audit (--ack-audit NOTE to go on).")
                    return 3
                if s.status == "missing":
                    say(f"  {job['id']} has failed {len(s.failed)} times: missing")
                    break
                ok, h, waited = wait_healthy(health, cfg, sleep=sleep)
                if not ok:
                    say(f"the model server did not come back within {HEALTH_WAIT_S:.0f} s; stopping")
                    return 5
            played_jobs += 1
            if max_jobs is not None and played_jobs >= max_jobs:
                say(f"{played_jobs} jobs played (--max-jobs)")
                return 0
        say("stage complete: every job finished or missing" if all(s.status != "todo" for s in states.values()) else "done")
        return 0
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()


def cmd_run(args: argparse.Namespace) -> int:
    from harness.__main__ import _StopFlag
    root = Path(args.root).resolve()
    stop = _StopFlag()
    with stop:
        return run_stage(root, args.stage, player=make_player(), stop=stop, max_jobs=args.max_jobs, budget=args.budget,
                         ack_audit=args.ack_audit, allow_dirty=args.allow_dirty, dry_run=args.dry_run)


# --------------------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------------------


def hypergeom_pmf(n_total: int, k_success: int, n_draw: int) -> dict[int, Fraction]:
    """P(X = k): ``n_draw`` drawn without replacement from ``n_total`` holding ``k_success`` successes."""
    den = math.comb(n_total, n_draw)
    return {k: Fraction(math.comb(k_success, k) * math.comb(n_total - k_success, n_draw - k), den)
            for k in range(max(0, n_draw - (n_total - k_success)), min(n_draw, k_success) + 1)}


def convolve(a: dict[int, Fraction], b: dict[int, Fraction]) -> dict[int, Fraction]:
    out: dict[int, Fraction] = {}
    for i, p in a.items():
        for j, q in b.items():
            out[i + j] = out.get(i + j, Fraction(0)) + p * q
    return out


def stratified_exact(strata: Sequence[tuple[int, int, int, int]]) -> dict[str, Any]:
    """The exact conditional test of a common treatment effect over starts. Each stratum is
    ``(n_control, passes_control, n_treatment, passes_treatment)``; given each stratum's margins the treatment's
    passes are hypergeometric, and the sum over strata is the convolution. One-sided p for the treatment doing
    better: P(S >= observed); also the other side and the expected sum."""
    dist: dict[int, Fraction] = {0: Fraction(1)}
    observed = 0
    expect = Fraction(0)
    used = 0
    for n0, x0, n1, x1 in strata:
        if n0 + n1 == 0:
            continue
        used += 1
        total = x0 + x1
        pmf = hypergeom_pmf(n0 + n1, total, n1)
        dist = convolve(dist, pmf)
        observed += x1
        expect += Fraction(total * n1, n0 + n1)
    greater = sum((p for k, p in dist.items() if k >= observed), Fraction(0))
    less = sum((p for k, p in dist.items() if k <= observed), Fraction(0))
    return {"observed": observed, "expected": float(expect), "p_greater": float(greater), "p_less": float(less), "strata": used}


def mcnemar_exact(b: int, c: int) -> dict[str, Any]:
    """Exact one-sided sign test on discordant pairs: ``b`` the treatment passed and the control failed, ``c`` the
    reverse. P(at least b of b+c at 1/2)."""
    n = b + c
    p = Fraction(sum(math.comb(n, k) for k in range(b, n + 1)), 2 ** n) if n else Fraction(1)
    return {"b": b, "c": c, "n": n, "p_greater": float(p)}


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, centre - half), min(1.0, centre + half)


# --------------------------------------------------------------------------------------
# The report
# --------------------------------------------------------------------------------------


def relative_turn(turn: int, first_turn: int) -> int:
    return turn - first_turn + 1


def analyse(manifest: dict[str, Any], ledger: Sequence[dict[str, Any]], stage_name: str | None = None) -> dict[str, Any]:
    """Everything the report says, from the manifest and the ledger only."""
    st = stage_of(manifest, stage_name)
    control, treatment = st["control"], st["treatment"]
    states = job_states(st, ledger)
    rows = [r for r in ledger if r.get("kind") == "attempt" and r.get("stage") == st["stage"]]
    smoke = [r for r in rows if r.get("budget_override")]
    real = [r for r in rows if not r.get("budget_override")]
    in_ledger = {r["job"] for r in real}
    planned = {j["id"] for j in st["jobs"]}
    acct = {
        "planned": len(planned),
        "finished": sum(s.status == "finished" for s in states.values()),
        "missing": [j for j, s in states.items() if s.status == "missing"],
        "todo": [j for j, s in states.items() if s.status == "todo"],
        "attempts": len(real), "failed_attempts": sum(r.get("outcome") == "failed" for r in real),
        "interrupted_attempts": sum(r.get("outcome") == "interrupted" for r in real),
        "smoke_attempts_excluded": len(smoke),
        "in_ledger_not_in_manifest": sorted(in_ledger - planned),
        "in_manifest_not_in_ledger": sorted(planned - in_ledger),
        "finished_twice": sorted(j for j, s in states.items() if len(s.finished) > 1),
        "retried": sorted(j for j, s in states.items() if len(s.attempts) > 1),
    }
    result: dict[str, dict[str, dict[str, Any]]] = {}      # test -> arm -> seed -> {"passed":, "row":}
    for j, s in states.items():
        if s.finished:
            r = s.finished[0]
            result.setdefault(s.job["test"], {}).setdefault(s.job["arm"], {})[s.job["seed_n"]] = {
                "passed": bool(r.get("passed")), "row": r}
    missing_by = {(states[j].job["test"], states[j].job["arm"], states[j].job["seed_n"]) for j in acct["missing"]}
    tests = list(st["tests"])
    per_test = []
    for t in tests:
        a0 = result.get(t, {}).get(control, {})
        a1 = result.get(t, {}).get(treatment, {})
        pairs = sorted(set(a0) & set(a1))
        b = sum(a1[s]["passed"] and not a0[s]["passed"] for s in pairs)
        c = sum(a0[s]["passed"] and not a1[s]["passed"] for s in pairs)
        both = sum(a0[s]["passed"] and a1[s]["passed"] for s in pairs)
        neither = len(pairs) - b - c - both
        x0, x1 = sum(v["passed"] for v in a0.values()), sum(v["passed"] for v in a1.values())
        per_test.append({"test": t, "group": st["tests"][t]["group"], "n_control": len(a0), "x_control": x0,
                         "n_treatment": len(a1), "x_treatment": x1, "pairs": len(pairs), "b": b, "c": c,
                         "both": both, "neither": neither, "discordant": b + c,
                         "discordant_pairs": [{"seed": s, "passed_arm": treatment if a1[s]["passed"] else control,
                                               "runs": {control: a0[s]["row"].get("run_dir"), treatment: a1[s]["row"].get("run_dir")}}
                                              for s in pairs if a0[s]["passed"] != a1[s]["passed"]],
                         "diff": ((x1 / len(a1) if a1 else 0) - (x0 / len(a0) if a0 else 0)) if a0 and a1 else None,
                         "missing": sorted(f"{arm} s{seed}" for (tt, arm, seed) in missing_by if tt == t)})
    n0 = sum(r["n_control"] for r in per_test)
    n1 = sum(r["n_treatment"] for r in per_test)
    x0 = sum(r["x_control"] for r in per_test)
    x1 = sum(r["x_treatment"] for r in per_test)
    strata = [(r["n_control"], r["x_control"], r["n_treatment"], r["x_treatment"]) for r in per_test]
    pooled = {"n_control": n0, "x_control": x0, "n_treatment": n1, "x_treatment": x1,
              "rate_control": x0 / n0 if n0 else None, "rate_treatment": x1 / n1 if n1 else None,
              "diff": (x1 / n1 - x0 / n0) if n0 and n1 else None,
              "wilson_control": wilson(x0, n0), "wilson_treatment": wilson(x1, n1)}
    exact = stratified_exact(strata)
    mc = mcnemar_exact(sum(r["b"] for r in per_test), sum(r["c"] for r in per_test))
    with_disc = [r for r in per_test if r["discordant"] > 0]
    majority = {"starts_with_discordant_pairs": len(with_disc),
                "treatment_at_least_control": sum(r["x_treatment"] >= r["x_control"] for r in with_disc)}
    majority["holds"] = bool(with_disc) and majority["treatment_at_least_control"] * 2 > len(with_disc)
    # secondary: turns to the pass (relative to the start, censored at the budget) and other milestones reached
    secondary: dict[str, Any] = {}
    for arm in (control, treatment):
        turns_cens, turns_pass = [], []
        mil: dict[str, int] = {}
        n_arm = 0
        for t in tests:
            budget = st["tests"][t]["scenario"]["budget"]
            for s, v in result.get(t, {}).get(arm, {}).items():
                r = v["row"]
                n_arm += 1
                if v["passed"]:
                    turn = int(r.get("turns") or budget)
                    turns_pass.append(turn)
                    turns_cens.append(turn)
                else:
                    turns_cens.append(budget)
                for name, at in (r.get("milestones") or {}).items():
                    mil[name] = mil.get(name, 0) + 1
        secondary[arm] = {"trials": n_arm, "mean_turns_censored": statistics.mean(turns_cens) if turns_cens else None,
                          "median_turns_of_passes": statistics.median(turns_pass) if turns_pass else None,
                          "milestones": dict(sorted(mil.items(), key=lambda kv: (-kv[1], kv[0])))}
    # sensitivity to the missing jobs
    def scen(name: str, fn: Callable[[str], bool]) -> dict[str, Any]:
        s2 = []
        for r in per_test:
            m = [(arm, seed) for (tt, arm, seed) in missing_by if tt == r["test"]]
            extra0 = [fn(arm) for arm, _ in m if arm == control]
            extra1 = [fn(arm) for arm, _ in m if arm == treatment]
            s2.append((r["n_control"] + len(extra0), r["x_control"] + sum(extra0), r["n_treatment"] + len(extra1),
                       r["x_treatment"] + sum(extra1)))
        a0n, a0x = sum(s[0] for s in s2), sum(s[1] for s in s2)
        a1n, a1x = sum(s[2] for s in s2), sum(s[3] for s in s2)
        e = stratified_exact(s2)
        diff = (a1x / a1n - a0x / a0n) if a0n and a1n else None
        return {"name": name, "diff": diff, "p_greater": e["p_greater"],
                "bar_holds": _bar_holds(st["bar"], diff, e["p_greater"], majority["holds"])}
    sens = []
    if acct["missing"]:
        sens = [scen("each missing job counted as a fail", lambda arm: False),
                scen("worst case for the treatment (missing treatment = fail, missing control = pass)", lambda arm: arm == control),
                scen("best case for the treatment (missing treatment = pass, missing control = fail)", lambda arm: arm == treatment)]
    complete = not acct["todo"]
    bar = st["bar"]
    verdict: dict[str, Any] = {"complete": complete, "bar": bar}
    if bar is None:
        verdict["decision"] = "descriptive stage: no bar, no decision"
    elif not complete:
        verdict["decision"] = f"INCOMPLETE: {len(acct['todo'])} jobs still to play; these numbers are interim and not a decision"
    else:
        held = _bar_holds(bar, pooled["diff"], exact["p_greater"], majority["holds"])
        verdict.update(
            diff_ok=pooled["diff"] is not None and pooled["diff"] >= bar["min_diff"],
            p_ok=exact["p_greater"] < bar["alpha"], majority_ok=majority["holds"],
            decision="BAR MET" if held else "BAR NOT MET",
            robust_to_missing=(all(s["bar_holds"] for s in sens[:2]) if held and sens else None))
    return {"stage": st["stage"], "exp_id": manifest["exp_id"], "commit": manifest["commit"], "control": control,
            "treatment": treatment, "accounting": acct, "per_test": per_test, "pooled": pooled, "stratified_exact": exact,
            "mcnemar": mc, "majority": majority, "secondary": secondary, "sensitivity": sens, "verdict": verdict,
            "horizon": st["horizon"], "rng_seed": st["rng_seed"]}


def _bar_holds(bar: dict[str, Any] | None, diff: float | None, p: float, majority: bool) -> bool | None:
    if bar is None or diff is None:
        return None
    return diff >= bar["min_diff"] - 1e-12 and p < bar["alpha"] and majority


def _pct(x: float | None) -> str:
    return "-" if x is None else f"{100 * x:.0f}%"


def format_report(a: dict[str, Any]) -> str:
    ctl, trt = a["control"], a["treatment"]
    acc = a["accounting"]
    out = [f"# Stage {a['stage']} of {a['exp_id']} (commit {a['commit'][:10]}; control {ctl}, treatment {trt})", ""]
    out.append(f"Decision horizon: {a['horizon']}. RNG seed of the order: {a['rng_seed']}.")
    out += ["", "## Accounting", "",
            f"- jobs planned {acc['planned']}; finished {acc['finished']}; missing {len(acc['missing'])}; still to play {len(acc['todo'])}",
            f"- attempts {acc['attempts']} (failed {acc['failed_attempts']}, interrupted {acc['interrupted_attempts']}); "
            f"jobs retried {len(acc['retried'])}; smoke attempts excluded {acc['smoke_attempts_excluded']}",
            f"- in the ledger but not in the manifest: {', '.join(acc['in_ledger_not_in_manifest']) or 'none'}",
            f"- in the manifest and never attempted: " + (f"{len(acc['in_manifest_not_in_ledger'])} ("
                                                       + ", ".join(acc['in_manifest_not_in_ledger'][:8])
                                                       + (", ..." if len(acc['in_manifest_not_in_ledger']) > 8 else "") + ")"
                                                       if acc['in_manifest_not_in_ledger'] else "none"),
            f"- missing jobs: {', '.join(acc['missing']) or 'none'}"]
    if acc["finished_twice"]:
        out.append(f"- ANOMALY, finished more than once (the first result is used): {', '.join(acc['finished_twice'])}")
    out += ["", f"## Per start ({ctl} against {trt}; pairs complete only for the discordant columns)", "",
            f"| test | group | {ctl} | {trt} | diff | pairs | {trt} only | {ctl} only | both | neither | missing |",
            "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in a["per_test"]:
        out.append(f"| {r['test']} | {r['group']} | {r['x_control']}/{r['n_control']} | {r['x_treatment']}/{r['n_treatment']} | "
                   f"{_pct(r['diff'])} | {r['pairs']} | {r['b']} | {r['c']} | {r['both']} | {r['neither']} | {', '.join(r['missing']) or '-'} |")
    disc = [(r["test"], d) for r in a["per_test"] for d in r["discordant_pairs"]]
    out += ["", f"## Discordant pairs ({len(disc)})", ""]
    out += [f"- {t} seed {d['seed']}: passed by {d['passed_arm']}; runs {json.dumps(d['runs'])}" for t, d in disc] or ["- none"]
    p, e, mc = a["pooled"], a["stratified_exact"], a["mcnemar"]
    lo0, hi0 = p["wilson_control"]
    lo1, hi1 = p["wilson_treatment"]
    out += ["", "## Pooled", "",
            f"- {ctl}: {p['x_control']}/{p['n_control']} = {_pct(p['rate_control'])} (Wilson 95% {lo0:.2f} to {hi0:.2f})",
            f"- {trt}: {p['x_treatment']}/{p['n_treatment']} = {_pct(p['rate_treatment'])} (Wilson 95% {lo1:.2f} to {hi1:.2f})",
            f"- difference {('%+.1f' % (100 * p['diff'])) if p['diff'] is not None else '-'} points",
            f"- stratified exact test over {e['strata']} starts (conditional on start): {trt} passes {e['observed']} against "
            f"{e['expected']:.2f} expected; one-sided p = {e['p_greater']:.4f} ({trt} better), {e['p_less']:.4f} ({ctl} better)",
            f"- McNemar exact on discordant pairs ({mc['b']} for {trt}, {mc['c']} for {ctl}): one-sided p = {mc['p_greater']:.4f}",
            f"- starts with discordant pairs where {trt} >= {ctl}: {a['majority']['treatment_at_least_control']} of "
            f"{a['majority']['starts_with_discordant_pairs']}"]
    out += ["", "## Secondary", "", f"| arm | trials | mean turns (censored at the budget) | median turns of passes | milestones reached (trials) |",
            "|---|---|---|---|---|"]
    for arm in (ctl, trt):
        s = a["secondary"][arm]
        mean = "-" if s["mean_turns_censored"] is None else f"{s['mean_turns_censored']:.1f}"
        med = "-" if s["median_turns_of_passes"] is None else f"{s['median_turns_of_passes']:g}"
        out.append(f"| {arm} | {s['trials']} | {mean} | {med} | " + (", ".join(f"{k} {v}" for k, v in s["milestones"].items()) or "-") + " |")
    if a["sensitivity"]:
        out += ["", "## Sensitivity to the missing jobs", ""]
        for s in a["sensitivity"]:
            out.append(f"- {s['name']}: difference {_pct(s['diff'])}, one-sided p = {s['p_greater']:.4f}, bar "
                       + {True: "holds", False: "does not hold", None: "n/a"}[s["bar_holds"]])
    v = a["verdict"]
    out += ["", "## Verdict", ""]
    if v["bar"]:
        out.append(f"Bar (fixed in the manifest): pooled difference >= {v['bar']['min_diff']:.0%}, one-sided p < {v['bar']['alpha']}, "
                   f"{trt} >= {ctl} on a majority of starts with discordant pairs.")
    out.append(f"**{v['decision']}**")
    if v.get("complete") and v["bar"]:
        out.append(f"- difference at least the bar: {v['diff_ok']}; p below alpha: {v['p_ok']}; majority of starts: {v['majority_ok']}")
        if v.get("robust_to_missing") is not None:
            out.append(f"- holds when missing jobs count as fails and in the worst case for the treatment: {v['robust_to_missing']}")
    return "\n".join(out) + "\n"


def cmd_report(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    manifest = read_manifest(root)
    names = [args.stage] if args.stage else list(manifest["stages"])
    texts, datas = [], {}
    for n in names:
        a = analyse(manifest, read_ledger(root), n)
        datas[n] = a
        texts.append(format_report(a))
    text = "\n".join(texts)
    print(text)
    if args.md:
        Path(args.md).write_text(text, encoding="utf-8")
    if args.json:
        Path(args.json).write_text(json_text(datas), encoding="utf-8")
    return 0


# --------------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bench_pairs.py", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("plan", help="write the manifest of a stage")
    a.add_argument("--exp-id", required=True)
    a.add_argument("--stage", required=True)
    a.add_argument("--arm", action="append", required=True, metavar="NAME=CONFIG")
    a.add_argument("--control")
    a.add_argument("--treatment")
    a.add_argument("--groups")
    a.add_argument("--tests")
    a.add_argument("--seeds", required=True, help="bench seed numbers, e.g. 101-106 or 1,2,5")
    a.add_argument("--rng-seed", type=int, required=True, help="seed of the play order (recorded)")
    a.add_argument("--expect-diff", type=int, help="the arms must differ in exactly this many config values")
    a.add_argument("--min-diff", type=float, default=0.25, help="the bar: pooled difference of at least this")
    a.add_argument("--alpha", type=float, default=0.05)
    a.add_argument("--descriptive", action="store_true", help="no bar, no decision")
    a.add_argument("--root")
    a.add_argument("--allow-dirty", action="store_true")
    a.add_argument("--allow-model-diff", action="store_true")
    a.add_argument("--sec-per-turn", type=float, default=SEC_PER_TURN)
    a.add_argument("--dry-run", action="store_true")
    s = sub.add_parser("starts", help="make the immutable seeded starts")
    s.add_argument("--root", required=True)
    s.add_argument("--stage")
    s.add_argument("--only", help="comma-separated test ids")
    r = sub.add_parser("run", help="play the jobs in manifest order")
    r.add_argument("--root", required=True)
    r.add_argument("--stage")
    r.add_argument("--max-jobs", type=int)
    r.add_argument("--budget", type=int, help="smoke test: play every job this many turns (never counted)")
    r.add_argument("--ack-audit", metavar="NOTE")
    r.add_argument("--allow-dirty", action="store_true")
    r.add_argument("--dry-run", action="store_true")
    q = sub.add_parser("report", help="the blocked analysis from the manifest and the ledger")
    q.add_argument("--root", required=True)
    q.add_argument("--stage")
    q.add_argument("--md")
    q.add_argument("--json")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return {"plan": cmd_plan, "starts": cmd_starts, "run": cmd_run, "report": cmd_report}[args.cmd](args)
    except (PairsError, ConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
