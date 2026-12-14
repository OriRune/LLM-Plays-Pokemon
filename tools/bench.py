"""The bench (WP5.4): short tests from real saves, run for several seeds, reported as pass rates.

    .venv/bin/python tools/bench.py list
        The tests: id, group, start, memory, pass and fail conditions, budget.
    .venv/bin/python tools/bench.py run CONFIG.toml [CONFIG2.toml ...] (--tests B3,E1 | --group battles|errands|skills|memory|stalls|catch|catchn|...|all)
            [--seeds 3 | --seed-list 1,2] [--budget N] [--runs-dir DIR] [--dry-run]
        A config written ``CONFIG.toml@H1,H3`` plays only those of the tests asked for (WP5.5: one tip
        config per skills test beside a base that plays them all).
        Play every (config, test, seed) one after another through the normal runner, each as an
        ordinary run folder (every turn logged, replayable, auditable) whose run.json carries
        ``tags``: bench test, config file and digest, seed. Triples already finished in the runs
        folder (trial.json says passed, failed or budget) are skipped, so a stopped bench is
        started again with the same command. Ctrl-C finishes the turn and stops the bench.
        ``--dry-run`` prints the plan: trials, the turn ceiling, and what would be skipped.
        ``--seed-list 1,2`` plays only those bench seeds (seed n is trial seed ``base_seed + n``), so two
        bench processes can each take one seed. ``--budget N`` replaces every test's turn budget for this
        invocation (a speed or smoke test; the trial's scenario records the budget and the run is tagged
        ``bench_budget``): such trials are never reported or skipped as the full test, only a later
        ``--budget N`` run with the same N skips them, and a full-budget run never counts them.
    .venv/bin/python tools/bench.py report RUNS_DIR [--since YYYYMMDD] [--md FILE]
        One table: a row per test, a column per config (file name and model), each cell
        ``passed/trials (median turns of the passes)``; then, per battle test, the outcomes
        (won/lost/ran/caught/fled/fainted), mean presses per battle turn and HP left at the end;
        and for the errands the first turn the player left the start map.
    .venv/bin/python tools/bench.py build [--tests B4,E1] [--from-runs DIR] [--out DIR]
        Rebuild the saves of ``states/bench/`` from the real runs they were made from (see
        ``states/bench/README.md``). Needs those runs; never writes into them.

How a test starts. A test without memory (``BenchTest.memory`` false) is ``run_scenario`` on its
scenario: the adapter loads the save and idles the trial's idle offset (``idle_frames_for(seed)``),
as every scenario does. A test with memory is ``resume_run`` with the scenario's pass condition and
budget, the knowledge base, notes and exploration memory carried over (when the config uses them).
A resumed trial adds no idle frames, so the bench first writes a seed's own copy of the save that
has idled that many frames (``<runs-dir>/.bench_starts/``; load, step with no keys, settle, save
through the adapter, the loop sidecar's digest and frame count updated) and resumes from it: two
seeds of a server that samples the same way still meet a different game.

Seeds: bench seed n (1, 2, 3 ...) is trial seed ``run.base_seed + n`` of the config.

The default runs folder is ``bench/`` inside the config's ``run.runs_dir``, so bench runs stay out
of ``python -m harness results``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.core.config import Config, apply_overrides, load_config  # noqa: E402
from harness.core.runner import idle_frames_for  # noqa: E402
from harness.core.saves import KNOWLEDGE_SUFFIX, LOOP_SUFFIX, NOTES_SUFFIX, file_sha1, read_checkpoint  # noqa: E402
from harness.gen3.scenarios import BENCH, BENCH_STATES, BenchTest, bench_table  # noqa: E402

GROUPS = ("battles", "errands", "skills", "memory", "stalls", "catch", "catchn", "tie1", "tie2", "tiep", "tiectl", "retreat")
FINISHED = ("passed", "failed", "budget")
"""End reasons of a trial that counts as done; an error or a stop is played again."""
STARTS_DIR = ".bench_starts"
CARRIED_SUFFIXES = (KNOWLEDGE_SUFFIX, NOTES_SUFFIX, ".story.json", ".recap.json")
OUTCOME_ORDER = ("battle_caught", "battle_won", "battle_ran", "battle_fled", "battle_lost", "whited_out", "fainted")
OUTCOME_WORD = {"battle_caught": "caught", "battle_won": "won", "battle_ran": "ran", "battle_fled": "fled",
                "battle_lost": "lost", "whited_out": "whited out", "fainted": "fainted"}


# --------------------------------------------------------------------------------------
# Choosing tests
# --------------------------------------------------------------------------------------


def pick_tests(tests: str | None, group: str | None) -> list[BenchTest]:
    """The tests named in ``tests`` (comma-separated ids, any case) or the ``group`` (battles,
    errands, skills, all), in bench order. ValueError for an unknown id or group, or neither given."""
    table = {k.casefold(): v for k, v in bench_table().items()}
    if tests:
        out = []
        for key in (t.strip() for t in tests.split(",") if t.strip()):
            if key.casefold() not in table:
                raise ValueError(f"unknown bench test {key!r}; known: {', '.join(t.id for t in BENCH)}")
            out.append(table[key.casefold()])
        return sorted(set(out), key=BENCH.index)
    if group in GROUPS:
        return [t for t in BENCH if t.group == group]
    if group == "all":
        return list(BENCH)
    raise ValueError(f"give --tests B1,E2 or --group {'|'.join(GROUPS)}|all")


def _conditions(test: BenchTest) -> str:
    s = test.scenario
    text = f"pass {s.pass_milestone}"
    if s.fail_milestones:
        text += "; fail " + ", ".join(s.fail_milestones)
    return text


def cmd_list(args: argparse.Namespace) -> int:
    rows = [("id", "group", "scenario", "start", "memory", "budget", "conditions")]
    for t in BENCH:
        start = t.scenario.state_path
        try:
            where = str(Path(start).relative_to(ROOT))
        except ValueError:
            where = str(start)
        missing = "" if Path(start).is_file() else " (missing)"
        rows.append((t.id, t.group, t.scenario.name, where + missing, "yes" if t.memory else "no",
                     str(t.scenario.budget_turns), _conditions(t)))
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]) - 1)]
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)) + "  " + r[-1])
    return 0


# --------------------------------------------------------------------------------------
# Running
# --------------------------------------------------------------------------------------


@dataclass
class Job:
    config_path: Path
    config: Config
    digest: str
    test: BenchTest
    seed_n: int

    @property
    def trial_seed(self) -> int:
        return self.config.run.base_seed + self.seed_n

    def tags(self) -> dict[str, Any]:
        return {"bench": self.test.id, "bench_config": self.config_path.name, "bench_config_sha1": self.digest,
                "bench_seed": self.seed_n, "trial_seed": self.trial_seed, "model": self.config.model.name}


def _digest(path: Path) -> str:
    return hashlib.sha1(path.read_bytes()).hexdigest()


def runs_dir_for(config: Config, given: str | None) -> Path:
    return Path(given).resolve() if given else Path(config.run.runs_dir) / "bench"


def bench_runs(runs_dir: Path) -> list[tuple[Path, dict[str, Any], dict[str, Any] | None]]:
    """Every run folder in ``runs_dir`` tagged by the bench: (folder, run.json, trial_1/trial.json or None)."""
    out = []
    if not runs_dir.is_dir():
        return out
    for run in sorted(p for p in runs_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
        try:
            info = json.loads((run / "run.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        tags = info.get("tags") if isinstance(info, dict) else None
        if not isinstance(tags, dict) or not tags.get("bench"):
            continue
        try:
            trial = json.loads((run / "trial_1" / "trial.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            trial = None
        out.append((run, info, trial))
    return out


def finished_keys(runs_dir: Path, budget: int | None = None) -> set[tuple[str, str, str, int]]:
    """(test, config file name, config digest, seed) of every finished bench trial in ``runs_dir``.
    ``budget`` None: the trials played with the test's own budget. ``budget`` N: only those played with
    ``--budget N``, so a shortened trial is never taken for the full test, nor one length for another."""
    done = set()
    for _, info, trial in bench_runs(runs_dir):
        if trial and trial.get("end_reason") in FINISHED and info["tags"].get("bench_budget") == budget:
            t = info["tags"]
            done.add((t["bench"], t.get("bench_config"), t.get("bench_config_sha1"), int(t.get("bench_seed", 0))))
    return done


def plan(config_paths: Iterable[str], tests: list[BenchTest], seeds: int | Iterable[int]) -> list[Job]:
    """Every (config, test, seed) to play. A config given as ``FILE@H1,H2`` plays only those of ``tests``
    (an arm that differs from the base only for some tests, such as one tip for one test). ``seeds`` is
    a count (seeds 1 to N) or the bench seed numbers to play."""
    seed_numbers = list(range(1, seeds + 1)) if isinstance(seeds, int) else list(seeds)
    jobs = []
    for raw in config_paths:
        raw, _, only = str(raw).partition("@")
        wanted = {t.id for t in pick_tests(only, None)} if only else None
        path = Path(raw).resolve()
        config = load_config(path)
        digest = _digest(path)
        for test in tests:
            if wanted is not None and test.id not in wanted:
                continue
            for n in seed_numbers:
                jobs.append(Job(path, config, digest, test, n))
    return jobs


def seeded_start(job: Job, runs_dir: Path, adapter_factory) -> Path:
    """The save of a memory test after the seed's idle frames, written through the adapter with its
    sidecars (see the module docstring); returns the state path."""
    src = Path(job.test.scenario.state_path)
    idle = idle_frames_for(job.trial_seed, job.config.run.max_idle_frames)
    out_dir = runs_dir / STARTS_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / f"{job.test.scenario.name}_seed{job.trial_seed}_idle{idle}.state"
    adapter = adapter_factory(job.config)
    try:
        adapter.load_checkpoint(src)
        adapter.bridge.set_keys([])
        adapter.bridge.step(idle)
        adapter.executor.settle()
        adapter.save_checkpoint(dst)
        info = adapter.save_info()
    finally:
        getattr(adapter, "close", lambda: None)()
    for suffix in CARRIED_SUFFIXES:
        side = src.with_name(src.name + suffix)
        if side.is_file():
            shutil.copyfile(side, dst.with_name(dst.name + suffix))
    loop = json.loads(src.with_name(src.name + LOOP_SUFFIX).read_text(encoding="utf-8"))
    loop.update(state_sha1=file_sha1(dst), game=info, frames=int(loop.get("frames") or 0) + idle,
                bench_idle_frames=idle, bench_source=src.name)
    dst.with_name(dst.name + LOOP_SUFFIX).write_text(json.dumps(loop, indent=1) + "\n", encoding="utf-8")
    return dst


def run_job(job: Job, runs_dir: Path, stop=lambda: False, *, model=None, adapter_factory=None,
            report=None, budget_turns: int | None = None, watch=None) -> str:
    """Play one (config, test, seed) as one run folder in ``runs_dir``; returns the trial's end reason,
    ``interrupted``, or ``refused: <why>`` when the runner refused before playing (the model server
    did not answer, the save is unusable). ``model`` and ``adapter_factory(config)`` replace the
    real ones (tests use a scripted model); ``budget_turns`` replaces the test's budget (a smoke test;
    such a run is tagged ``bench_budget`` and is not a bench result). ``watch``: the open watch window
    (``_Watch``), which then shows the trial; it changes nothing in the game (``WatchedBridge``)."""
    from harness.__main__ import gen3_adapter_factory
    from harness.core.model_client import ModelClient
    from harness.core.runner import RunnerError, resume_run, run_scenario

    make = adapter_factory or gen3_adapter_factory
    scenario = job.test.scenario
    config = apply_overrides(job.config, {
        "run.runs_dir": str(runs_dir),
        "run.trials": 1,
        "run.extra_trials_on_split": 0,
        "run.base_seed": job.trial_seed - 1,       # trial 1's seed is base_seed + 1
        "run.scenario": scenario.name,
        **({"model.stream": True} if watch is not None else {}),
    })
    model = model if model is not None else ModelClient(config.model)
    if watch is not None and hasattr(model, "on_delta"):
        model.on_delta = watch.session.on_delta
    tags = job.tags() if budget_turns is None else {**job.tags(), "bench_budget": budget_turns}
    common = dict(report=report or (lambda line: print(f"  {line}")), should_stop=stop,
                  config_file=job.config_path.name, tags=tags, budget_turns=budget_turns,
                  observer=watch.observer if watch is not None else None)
    factory = lambda: make(config)  # noqa: E731
    if watch is not None and adapter_factory is None:
        factory = lambda: make(config, lambda bridge: watch.wrap(bridge, stop))  # noqa: E731
    try:
        if job.test.memory:
            start = seeded_start(job, runs_dir, make)
            outcome = resume_run(config, factory, model, read_checkpoint(start), scenario_name=scenario.name, **common)
        else:
            outcome = run_scenario(config, factory, model, **common)
    except RunnerError as exc:
        return f"refused: {exc}"
    if outcome.interrupted or not outcome.trials:
        return "interrupted"
    return outcome.trials[0].end_reason


def cmd_run(args: argparse.Namespace) -> int:
    tests = pick_tests(args.tests, args.group)
    seeds = args.seed_list if args.seed_list is not None else args.seeds
    budget = args.budget
    jobs = plan(args.configs, tests, seeds)
    missing = sorted({str(j.test.scenario.state_path) for j in jobs if not Path(j.test.scenario.state_path).is_file()})
    if missing:
        print("error: missing saves (tools/bench.py build makes them):\n  " + "\n  ".join(missing), file=sys.stderr)
        return 2
    by_runs: dict[Path, set] = {}
    todo = []
    for job in jobs:
        runs_dir = runs_dir_for(job.config, args.runs_dir)
        done = by_runs.setdefault(runs_dir, finished_keys(runs_dir, budget))
        key = (job.test.id, job.config_path.name, job.digest, job.seed_n)
        todo.append((job, runs_dir, key in done))
    def turns_of(job: Job) -> int:
        return job.test.scenario.budget_turns if budget is None else budget

    ceiling = sum(turns_of(j) for j, _, skip in todo if not skip)
    print(f"{len(todo)} trials planned ({sum(s for *_, s in todo)} already finished, skipped); "
          f"at most {ceiling} turns to play")
    if args.dry_run:
        for job, runs_dir, skip in todo:
            print(f"  {'skip' if skip else 'run '} {job.test.id:<6} {job.config_path.name:<36} seed {job.seed_n} "
                  f"(trial seed {job.trial_seed}) budget {turns_of(job):>4}{'*' if budget is not None else ' '}-> {runs_dir}")
        return 0
    from harness.__main__ import _StopFlag

    stop = _StopFlag()
    watch = _Watch.open(args, todo) if args.watch else None
    try:
        return _run_todo(todo, stop, watch, budget)
    finally:
        if watch is not None:
            watch.session.finish("The bench is over.", wait=False)


class _Watch:
    """The watch window for a whole bench run (``--watch``): one window, every trial shown in turn,
    at ``--watch-speed`` (default 4x) with no reading pauses unless ``--watch-read-speed`` says so.
    Watching paces the picture only; the game, and so every result, is the same as without it."""

    def __init__(self, session, read_speed: float):
        self.session = session
        self.read_speed = read_speed
        self.bridge = None

    @classmethod
    def open(cls, args, todo):
        from harness.__main__ import open_watch_session
        first = next((j for j, _, skip in todo if not skip), None)
        if first is None:
            return None
        shown = apply_overrides(first.config, {"run.trials": sum(1 for *_, skip in todo if not skip)})
        session = open_watch_session(shown, 4.0 if args.watch_speed is None else args.watch_speed, stream=True)
        return cls(session, 0.0 if args.watch_read_speed is None else args.watch_read_speed) if session else None

    def wrap(self, bridge, stop):
        from harness.emu.watched import WatchedBridge
        self.bridge = WatchedBridge(bridge, self.session.sink, self.session.speed, read_speed=self.read_speed,
                                    should_stop=stop)
        return self.bridge

    def observer(self, name, data):
        self.session.observer(name, data)
        if name == "text_box" and self.bridge is not None and self.read_speed > 0:
            self.bridge.text_box(data)


def _run_todo(todo, stop, watch, budget: int | None = None) -> int:
    with stop:
        for i, (job, runs_dir, skip) in enumerate(todo, 1):
            if skip:
                continue
            if stop():
                break
            print(f"[{i}/{len(todo)}] {job.test.id} {job.config_path.name} seed {job.seed_n}")
            reason = run_job(job, runs_dir, stop, watch=watch, budget_turns=budget)
            print(f"  -> {reason}")
            if reason.startswith("refused"):
                print("The runner refused to start; the bench stops here.", file=sys.stderr)
                return 1
            if reason == "interrupted" or stop():
                print("Stopped. Run the same command again to go on.", file=sys.stderr)
                return 130
    return 0


# --------------------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------------------


_PARTY = re.compile(r"(\d+)/(\d+)")


def hp_left(run: Path) -> float | None:
    """The party's HP at the end of the trial, as a share of its full HP, from the last
    checkpoint's ``game`` (``latest.state`` is rewritten after every turn)."""
    try:
        loop = json.loads((run / "trial_1" / "checkpoints" / ("latest.state" + LOOP_SUFFIX)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    party = (loop.get("game") or {}).get("party") or ""
    pairs = [(int(a), int(b)) for a, b in _PARTY.findall(party)]
    total = sum(b for _, b in pairs)
    return sum(a for a, _ in pairs) / total if total else None


def _turn_records(run: Path) -> list[dict[str, Any]]:
    out = []
    try:
        with open(run / "trial_1" / "turns.jsonl", encoding="utf-8") as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    break
    except OSError:
        pass
    return out


def battle_presses(records: list[dict[str, Any]]) -> tuple[int, int]:
    """(presses executed on battle turns, battle turns): turns whose mode was battle when they began."""
    turns = [r for r in records if r.get("mode") == "battle" and not r.get("skipped")]
    return sum(len(r.get("executed") or []) for r in turns), len(turns)


def left_start_turn(records: list[dict[str, Any]]) -> int | None:
    """The turn (counted from 1 within the trial) at whose end the player was first on another map."""
    if not records:
        return None
    first = (records[0].get("facts") or {}).get("map")
    for i, r in enumerate(records[1:], 1):
        if (r.get("facts") or {}).get("map") not in (None, first):
            return i
    return None


def outcome_of(milestones: dict[str, Any], end_reason: str) -> str:
    for name in OUTCOME_ORDER:
        if name in milestones:
            return OUTCOME_WORD[name]
    return "none" if end_reason == "budget" else end_reason


def collect(runs_dir: Path, since: str | None = None) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """(test id, config file) -> one row per seed: the newest finished trial of each seed."""
    newest: dict[tuple[str, str, int], dict[str, Any]] = {}
    for run, info, trial in bench_runs(runs_dir):
        if since and run.name[:8] < since:
            continue
        if not trial or trial.get("end_reason") not in FINISHED or "bench_budget" in info["tags"]:
            continue
        tags = info["tags"]
        key = (tags["bench"], tags.get("bench_config") or "?", int(tags.get("bench_seed", 0)))
        if key in newest and newest[key]["run"].name > run.name:
            continue
        records = _turn_records(run)
        presses, bturns = battle_presses(records)
        newest[key] = {
            "run": run, "model": tags.get("model") or "?", "seed": key[2],
            "passed": bool(trial.get("passed")), "end_reason": trial.get("end_reason"),
            "turns": int(trial.get("turns_played") or 0), "milestones": trial.get("milestones") or {},
            "presses": presses, "battle_turns": bturns, "hp_left": hp_left(run), "left_at": left_start_turn(records),
        }
    out: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for (test, cfg, _), row in sorted(newest.items()):
        out.setdefault((test, cfg), []).append(row)
    return out


def _median(values: list[float]) -> str:
    return f"{statistics.median(values):g}" if values else "-"


def report(runs_dir: Path, since: str | None = None) -> str:
    cells = collect(runs_dir, since)
    if not cells:
        return f"No finished bench trials in {runs_dir}."
    configs = sorted({cfg for _, cfg in cells})
    models = {cfg: next(r["model"] for (t, c), rows in cells.items() if c == cfg for r in rows) for cfg in configs}
    order = {t.id: i for i, t in enumerate(BENCH)}
    tests = sorted({t for t, _ in cells}, key=lambda t: order.get(t, 99))
    lines = ["## Pass rate: passed/trials (median turns of the passes)", ""]
    head = ["test"] + [f"{cfg} ({models[cfg]})" for cfg in configs]
    lines.append("| " + " | ".join(head) + " |")
    lines.append("|" + "---|" * len(head))
    for test in tests:
        row = [test]
        for cfg in configs:
            rs = cells.get((test, cfg))
            if not rs:
                row.append("")
                continue
            passes = [r["turns"] for r in rs if r["passed"]]
            row.append(f"{len(passes)}/{len(rs)} ({_median(passes)})")
        lines.append("| " + " | ".join(row) + " |")
    table = bench_table()
    battle = [t for t in tests if t in table and table[t].group == "battles"]
    if battle:
        lines += ["", "## Battles: outcomes, presses per battle turn, HP left at the end", ""]
        lines.append("| test | config | outcomes | presses/battle turn | HP left (mean) |")
        lines.append("|---|---|---|---|---|")
        for test in battle:
            for cfg in configs:
                rs = cells.get((test, cfg))
                if not rs:
                    continue
                words: dict[str, int] = {}
                for r in rs:
                    w = outcome_of(r["milestones"], r["end_reason"])
                    words[w] = words.get(w, 0) + 1
                presses = sum(r["presses"] for r in rs)
                bturns = sum(r["battle_turns"] for r in rs)
                hps = [r["hp_left"] for r in rs if r["hp_left"] is not None]
                per = f"{presses / bturns:.1f}" if bturns else "-"
                hp = f"{100 * statistics.mean(hps):.0f}%" if hps else "-"
                outcomes = ", ".join(f"{w} {n}" for w, n in words.items())
                lines.append(f"| {test} | {cfg} | {outcomes} | {per} | {hp} |")
    errands = [t for t in tests if t in table and table[t].group in ("errands", "skills", "stalls")]
    if errands:
        lines += ["", "## Errands: turn the start map was first left (per seed; - never)", ""]
        lines.append("| test | config | left at | end |")
        lines.append("|---|---|---|---|")
        for test in errands:
            for cfg in configs:
                rs = cells.get((test, cfg))
                if not rs:
                    continue
                left = ", ".join("-" if r["left_at"] is None else str(r["left_at"]) for r in rs)
                ends = ", ".join(r["end_reason"] for r in rs)
                lines.append(f"| {test} | {cfg} | {left} | {ends} |")
    return "\n".join(lines)


def cmd_report(args: argparse.Namespace) -> int:
    text = report(Path(args.runs_dir).resolve(), args.since)
    print(text)
    if args.md:
        Path(args.md).write_text(text + "\n", encoding="utf-8")
    return 0


# --------------------------------------------------------------------------------------
# Building the saves
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Recipe:
    """How a save of ``states/bench/`` is made from a real run's checkpoint.

    The checkpoint is loaded through the adapter (with its exploration memory), the run's logged
    actions are replayed turn by turn up to ``to_turn`` (the save is the game at the *start* of
    that turn; each turn's position, facing, mode and party HP are checked against the log, and a
    mismatch fails the build), then ``drive`` (actions of our own: a spot the run never stood on, or
    the way past a stretch of the log that no longer replays) is played. A drive item is a button name,
    ``{"walk_to": [x, y]}``, ``"FACE_UP"``, ``{"cheat": "give parlyz heal"}`` (an operator command,
    ``Gen3Adapter.operator_command``) or ``{"set_hp": [slot, hp]}`` (a party member's HP, written in RAM:
    HP sits outside the encrypted part of ``struct Pokemon``, so no checksum changes).
    ``memory`` saves keep the sidecars: the adapter's, written by ``save_checkpoint``; the knowledge
    base, notes, story and loop sidecar copied from ``memory_from`` (default: the checkpoint)."""

    run: str
    """Glob of the run folder under ``--from-runs``."""
    checkpoint: str
    """Path inside ``trial_1/`` (``checkpoints/turn_000150.state`` or ``start/checkpoint.state``)."""
    to_turn: int | None = None
    drive: tuple[Any, ...] = ()
    memory: bool = False
    memory_from: str | None = None
    """Another checkpoint of the same trial whose knowledge, notes and loop sidecars to use."""
    pinned: tuple[str, ...] = ()
    """Goals set by the person running the game, written into the knowledge sidecar's ``pinned`` list
    (WP8.12: the model sees them as "Goals set by the person running this game" and cannot change them):
    a test of whether a model can carry out a skill when it is the goal (H3G, H4G)."""
    drop_goals: tuple[str, ...] = ()
    """Goals taken out of the knowledge sidecar entirely (``drop_goals``: the goals, side goals and everything
    kept per goal for them), the rest of the memory as it was: a test of the same save without a goal that
    pulls the model off the task (H3C, H3GC, WP8.26)."""
    drop_set_aside: tuple[str, ...] = ()
    """Entries taken out of the knowledge sidecar's set-aside list (``drop_set_aside``: exact texts; an entry keeps
    nothing but its text and turn), the rest of the memory as it was. WP5.10: the set-aside goals of the R saves that
    name a Pokémon ("Catch an Oddish ...") are out of R1N to R3N, so the start's only catch goal is the pin."""
    knowledge_file: str | None = None
    """A knowledge sidecar to use in place of the checkpoint's (a path under the repository root,
    ``states/bench/memory/``): the same save and exploration memory with a memory written by hand. The
    user's test of Dec 5, 2026 (M1C, M1F): is the Qwen 4 game's stall its false memory?"""
    stops: tuple[dict[str, Any], ...] = ()
    """Stops put into the exploration memory before it is saved (``Explorer.record_stop``), each
    ``{"map": "3.1", "tile": [36, 11], "text": ..., "times": 2, "behind": [[35, 11]]}``: as meeting it ``times``
    times in a row would have recorded it, with what decides it read from the save's own flags and vars
    (WP7.54). The user's decision of Dec 6, 2026 (M2, M2C, M2F): the M1 saves hold no record of the locked
    Viridian Gym door, so the target named it from Route 3, Route 4 and Mt. Moon."""
    battle_record_turns: int = 0
    """When not 0: the adapter's record of wild battles (``battlerecord.py``, the ``battle_record`` switch, WP8.45) is
    rebuilt from the source game's log, the last this many turns before the checkpoint (back through the runs it
    was resumed from), and saved with the memory (``seed_battle_record``): a save from before WP8.45 holds no
    record, and the test asks what the player's own earlier battles, as the game recorded them, do (R1 to R3)."""
    seen_texts_from_log: bool = False
    """The texts the player saw outside battle (the clue watch's, ``Gen3Adapter.seen_texts``, WP8.39) are rebuilt from
    the source game's log up to the checkpoint's turn (back through the runs it was resumed from), as
    ``tools/clues_from_log.py --into-sidecar`` does, and saved with the memory (``seed_seen_texts``): a save from a
    game logged before WP8.39 holds none, so ``goal_tie``'s grass line (WP8.46: only once a seen text tied wild
    Pokémon to grass) and ``clues`` had nothing to go on (R1 to R3). Seen texts reach a prompt only through those
    two switches."""
    no_operator: bool = False
    """The loop sidecar is written without anything the person running the source game put there (``hints``, the
    operator's ``tips`` book) and the knowledge sidecar without ``pinned`` goals; the build says what it took out:
    the test's start is the model's own memory alone (WP5.6, the stalls)."""
    memory_to_turn: bool = False
    """With ``to_turn`` (WP5.7): the memories are brought to the start of ``to_turn`` with the game. The knowledge
    sidecar is the checkpoint's with the logged knowledge changes of the replayed turns applied in order (each turn's
    own writes before its act, a reflection's after it; ``replay_knowledge``), and its goals, side goals and pinned
    goals are checked against the "Goals set by ...", "Your goals" and "Side goals" sections of turn ``to_turn``'s
    logged prompt (``goal_sections_check``; a mismatch fails the build); the record of wild battles is seeded after
    the replay, from the log up to ``to_turn - 1`` (a battle during the replay carried no goal words, so it would
    otherwise be classed as not catching). Before WP5.7 both stayed as the checkpoint had them while the game was
    advanced (R2, V1, C1, B8 and H2 were built so and are left so)."""
    clear_milestones: bool = False
    """The trial conditions a bench trial latched (``entered:MAP_MT_MOON_1F``, ...) are taken out of the adapter
    sidecar and the loop sidecar's ``game`` (WP5.7: a start made from a bench trial's checkpoint carried the
    evaluator's state, so a re-entry could not score). Story milestones stay."""
    strip_bench_labels: bool = False
    """The carried ``.recap.json`` loses every milestone name that is not a story milestone, from its recaps' texts
    and its open stretch (``recap.strip_bench_labels``): "Milestones reached: entered:MAP_MT_MOON_1F" told the model
    what the evaluator watched (WP5.7)."""
    recap_prefix_turn: int | None = None
    """The ``.recap.json`` is rebuilt from the log's turns before this turn only (``recap.recap_prefix``,
    branch-aware), with the views, stretch and budget of ``RECAP_CONFIG``; it must be the save's first turn (the
    loop sidecar's turn + 1). Only for a save whose source has no recap sidecar (a game logged before WP8.34)."""
    learned_prefix: bool = False
    """The adapter's ledger (``learned``, WP8.33) is rebuilt from the log's turns before the save's first turn only
    (``learned_from_log.learned_prefix``: acts counted with ``acts_in``, the last act ending on the save's own
    reading). Only for a source whose sidecar has no ledger (a game logged before WP8.33)."""
    transcript_prefix: bool = False
    """The adapter's battle transcript (``transcript``, WP8.52) is rebuilt from the log's turns before the save's
    first turn only (``transcript_from_log.transcript_prefix``: branch-aware, acts that may have lost boxes marked
    ``unknown``). Only for a source whose sidecar has no transcript (a game logged before WP8.52)."""
    note: str = ""


RECAP_CONFIG = "configs/bench_strata_qwen4_mem_bundle.toml"
"""The config whose recap settings (``prompt.recap_turns``, ``recap_tokens``, the views its switches allow) a
``Recipe.recap_prefix_turn`` rebuild uses: the arm that shows recaps (Y1, WP5.7)."""


VIRIDIAN_GYM_DOOR_STOP = {
    "map": "3.1", "tile": [36, 11], "times": 2,
    # the box the coord event at (36,11) shows (ViridianCity_EventScript_GymDoorLocked, data/maps/ViridianCity/
    # text.inc), as the M1 seed-1 trial's memory recorded it at turn 4950 (tests/fixtures/wp751/m1_turn4950.state)
    "text": "VIRIDIAN GYM's doors are locked…",
    "behind": [[35, 11]],     # what that trial's walks in Viridian City found only past it
}
"""The locked Viridian Gym door's stop, met twice (firm: ``explore.FIRM_STOP_TIMES``), for M2, M2C and M2F."""


ROUTE25_PINNED = ("Catch a new pokemon", "catch pokemon until you have a full party",
                  "Catch an abra before it teleports away")
"""The goals the user had pinned in the Qwen 4 game, as its turn-8350, 8400 and 8450 checkpoints hold them (R1 to R3)."""

ROUTE25_PIN_NEW = ROUTE25_PINNED[:1]
"""R1N to R3N (WP5.10, the user's decision of Dec 8, 2026): the first of those pins alone, in the user's own words."""

FULL_PARTY_GOAL = "Catch pokemon until you have a full party of 6"
"""The model's own goal about a full party (its copy of the user's second pin), held in all three R saves: taken out
of R1N to R3N (``Recipe.drop_goals``)."""

ABRA_GOAL = "Catch an abra before it teleports away"
"""R3's own copy of the user's Abra pin: taken out of R3N (``Recipe.drop_goals``), so no catch goal names a species."""

SPECIES_SET_ASIDE = ("Train Drowzee to level 15", "Catch a new pokemon (Oddish preferred)",
                     "Catch an Oddish (Routes 24/25 near Cerulean)")
"""The set-aside goals of R1 to R3 that name a Pokémon (the last two invite a ball at an Oddish, which the party has):
taken out of R1N to R3N (``Recipe.drop_set_aside``)."""
SPEAROW_SET_ASIDE = "Swap train Spearow - use Blastoise in tough battles"
"""Set aside in R2 and R3 (a goal in R1): names Spearow and Blastoise, taken out of R2N and R3N's set-aside list."""


ROUTE6_PINNED = ("Catch a new pokemon", "catch pokemon until you have a full party", "Catch an oddish")
"""The goals the user had pinned in the Qwen 4 game at its turn-8050 and 8100 checkpoints (G1, G2)."""

QWEN4_ROUTE6 = "20261206-190256_Qwen4-35B-A3B-UD-Q4_K_M_resume_full"
QWEN4_ROUTE25 = "20261206-215512_Qwen4-35B-A3B-UD-Q4_K_M_resume_full"
QWEN36_ROUTE1 = "20261130-191738_qwen-qwen3.6-35b-a3b_open_run_full"
QWEN4_MOON = "20261205-023304_Qwen4-35B-A3B-UD-Q4_K_M_resume_full"

TIE_MEMORY = dict(memory=True, memory_to_turn=True, battle_record_turns=600, seen_texts_from_log=True, no_operator=True)
"""The memory of a goal_tie start (WP5.7, design_v2 §1.5)."""
RETREAT_CHAIN = dict(memory=True, no_operator=True, clear_milestones=True, learned_prefix=True,
                     stops=(VIRIDIAN_GYM_DOOR_STOP,))
"""A retreat start from the Qwen 4 chain (design_v2 §2.3, §2.4); ``recap_prefix_turn`` is its first turn."""
RETREAT_BENCH = dict(memory=True, no_operator=True, clear_milestones=True, strip_bench_labels=True)
"""A retreat start from an M2 bench trial: its own recap sidecar and ledger, the bench's labels taken out."""


RECIPES: dict[str, Recipe] = {
    "b2_wild_full": Recipe("20261130-191738_qwen-qwen3.6-35b-a3b_open_run_full", "checkpoints/turn_000150.state", 160,
                           note="Qwen3.6 35B-A3B hosted run, Rattata on Route 1 with Bulbasaur at 25/25"),
    "b3_wild_low_hp": Recipe("20261130-191740_qwen-qwen3.6-35b-a3b_open_run_full", "checkpoints/turn_000100.state", 132,
                             note="Qwen3.6 35B-A3B hosted run, Rattata on Route 1 with Bulbasaur at 6/23"),
    "b4_rival_route22": Recipe("20261130-185513_openai-gpt-6-luna_open_run_full", "checkpoints/turn_000150.state", 166,
                               note="GPT-6 Luna run; it lost this battle over turns 166 to 182"),
    "b5_bug_catcher": Recipe("20261130-190322_anthropic-claude-haiku-5.5_resume_full", "start/checkpoint.state", 203,
                             note="Claude Haiku 5.5 run (resumed at 200); bug catcher's Weedle"),
    "b6_brock": Recipe("20261130-190322_anthropic-claude-haiku-5.5_resume_full", "checkpoints/turn_000450.state", 452,
                       note="Claude Haiku 5.5 run; it won at 454"),
    "b7_brock_gym": Recipe("20261130-190322_anthropic-claude-haiku-5.5_resume_full", "checkpoints/turn_000400.state", None,
                           drive=({"walk_to": [15, 18]}, "UP"),
                           note="Claude Haiku 5.5 run after turn 400 (potions bought), walked to below the gym door"),
    # The local Qwen 4's long game of Dec 6, 2026 (operator-assisted: the user set goals and gave hints from turn
    # 7739 on), turn 7800 replayed to the start of turn 7804: the model talked to ENGINEER BERNIE at 7803, and 7804
    # begins at his first action menu (a start before the battle let a wild battle in the grass decide the test);
    # it lost the battle (white-out at 7818).
    "b8_engineer_bernie": Recipe("20261206-190256_Qwen4-35B-A3B-UD-Q4_K_M_resume_full",
                                 "checkpoints/turn_007800.state", 7804, memory=True,
                                 note="Qwen 4 long game, turn 7804, Engineer Bernie's first action menu on Route 11"),
    "e1_parcel": Recipe("20261129-231317_gemma-4-12b-it-qat-q4_0_resume_full", "checkpoints/turn_000300.state", None,
                        drive=({"walk_to": [36, 20]}, "UP"),
                        memory=True, memory_from="checkpoints/milestone_parcel_obtained.state",
                        note="Gemma 4 12B chain after turn 300, walked into the Mart on the current code (the logged "
                             "turns 301 to 310 diverge at 308 on a walk)"),
    "e1old_parcel": Recipe("20261129-231317_gemma-4-12b-it-qat-q4_0_resume_full",
                           "checkpoints/milestone_parcel_obtained.state", memory=True,
                           note="Gemma 4 12B chain, its own milestone checkpoint (turn 310)"),
    "e2_stale_goal": Recipe("20261130-132436_qwen35-9b-heretic-v2-eq-v5.1-Q4_K_M_open_run_text_only",
                            "checkpoints/turn_000100.state", memory=True, note="Qwen3.5 9B run, turn 100"),
    "e3_find_mart": Recipe("20261130-114501_Ornith-1.5-9B-Q4_K_M_resume_text_only", "checkpoints/turn_000250.state",
                           memory=True, note="Ornith 1.5 9B run (resumed), turn 250"),
    "e4_starter": Recipe("20261130-011818_gemma-4-E4B-it-Q4_0_open_run_full", "checkpoints/turn_000050.state",
                         memory=True, note="Gemma 4 E4B run, turn 50"),
    "e7_oak_house": Recipe("20261201-112234_gemma-4-12b-it-qat-q4_0_open_run_full", "checkpoints/turn_000250.state",
                           memory=True, note="Gemma 4 12B game of Dec 1 (names, seed 1001), turn 250"),
    # WP5.5, the skills tests: the 12B's own later game (Gemma 4 12B, resumed through Mt. Moon, Dec 2 to 3).
    "h1_parlyz_heal": Recipe("20261203-053515_gemma-4-12b-it-qat-q4_0_resume_full", "checkpoints/turn_003200.state",
                             drive=({"cheat": "give parlyz heal"},), memory=True,
                             note="Gemma 4 12B later game, turn 3200, Wartortle paralysed; a Parlyz Heal given"),
    "h2_heal_center": Recipe("20261203-005427_gemma-4-12b-it-qat-q4_0_resume_full", "checkpoints/turn_002000.state",
                             2005, drive=({"set_hp": [0, 20]},), memory=True,
                             note="Gemma 4 12B later game, turn 2005 (it had 4/78 there), Wartortle's HP set to 20"),
    "h3_catch": Recipe("20261203-053515_gemma-4-12b-it-qat-q4_0_resume_full", "checkpoints/turn_002600.state",
                       memory=True, note="Gemma 4 12B later game, turn 2600"),
    "h4_swap_train": Recipe("20261203-053515_gemma-4-12b-it-qat-q4_0_resume_full", "checkpoints/turn_002650.state",
                            memory=True, note="Gemma 4 12B later game, turn 2650, Magikarp Lv 5 second"),
    # The same two saves with the skill as a goal the model cannot change (the user's decision, Dec 3, 2026:
    # the H3/H4 tips were never acted on, so these arms ask whether a model can do it when it is the goal).
    "h3g_catch_goal": Recipe("20261203-053515_gemma-4-12b-it-qat-q4_0_resume_full", "checkpoints/turn_002600.state",
                             memory=True, pinned=("Catch a wild Pokémon.",),
                             note="as h3_catch, with the pinned goal \"Catch a wild Pokémon.\""),
    "h4g_swap_goal": Recipe("20261203-053515_gemma-4-12b-it-qat-q4_0_resume_full", "checkpoints/turn_002650.state",
                            memory=True, pinned=("Train Magikarp until it gains a level.",),
                            note="as h4_swap_train, with the pinned goal \"Train Magikarp until it gains a level.\""),
    # WP8.26: H3 and H3G without the inherited goal about the unreachable item ball (held as a goal and as a
    # side goal in that save), which pulled every model off the task in the Dec 3, 2026 skills bench.
    "h3c_catch_clean": Recipe("20261203-053515_gemma-4-12b-it-qat-q4_0_resume_full", "checkpoints/turn_002600.state",
                              memory=True, drop_goals=("Check the item ball at (24,6)",),
                              note="as h3_catch, without the goal \"Check the item ball at (24,6)\""),
    "h3gc_catch_goal_clean": Recipe("20261203-053515_gemma-4-12b-it-qat-q4_0_resume_full",
                                    "checkpoints/turn_002600.state", memory=True, pinned=("Catch a wild Pokémon.",),
                                    drop_goals=("Check the item ball at (24,6)",),
                                    note="as h3g_catch_goal, without the goal \"Check the item ball at (24,6)\""),
    # The user's test of Dec 5, 2026: the Qwen 4 game at turn 4850 (Route 2 by Pewter City, five turns before it went
    # back into Mt. Moon 1F), its memory as it was (200 entries, among them "Mt. Moon has no exit to Cerulean" and
    # "Route 4 east needs Cut"), corrected by hand (false, stale and useless entries out, 20 entries and 5 place
    # notes left, the goal its own of turn 1579), or with no knowledge at all; the exploration memory the same.
    "m1_moon_memory": Recipe("20261205-023304_Qwen4-35B-A3B-UD-Q4_K_M_resume_full", "checkpoints/turn_004850.state",
                             memory=True, note="Qwen 4 long game, turn 4850, its memory as it was"),
    "m1c_moon_corrected": Recipe("20261205-023304_Qwen4-35B-A3B-UD-Q4_K_M_resume_full",
                                 "checkpoints/turn_004850.state", memory=True,
                                 knowledge_file="states/bench/memory/m1c_corrected.knowledge.json",
                                 note="as m1_moon_memory, the knowledge corrected by hand"),
    "m1f_moon_no_knowledge": Recipe("20261205-023304_Qwen4-35B-A3B-UD-Q4_K_M_resume_full",
                                    "checkpoints/turn_004850.state", memory=True,
                                    knowledge_file="states/bench/memory/m1f_no_knowledge.knowledge.json",
                                    note="as m1_moon_memory, with no knowledge (the exploration memory kept)"),
    # WP7.54, the user's decision of Dec 6, 2026: M1, M1C and M1F with the locked Viridian Gym door's stop in the
    # exploration memory (met twice), so the door reads "tried, did not open" and is not a target from afar.
    "m2_moon_memory": Recipe("20261205-023304_Qwen4-35B-A3B-UD-Q4_K_M_resume_full", "checkpoints/turn_004850.state",
                             memory=True, stops=(VIRIDIAN_GYM_DOOR_STOP,),
                             note="as m1_moon_memory, with the Viridian Gym door's stop"),
    "m2c_moon_corrected": Recipe("20261205-023304_Qwen4-35B-A3B-UD-Q4_K_M_resume_full",
                                 "checkpoints/turn_004850.state", memory=True,
                                 knowledge_file="states/bench/memory/m1c_corrected.knowledge.json",
                                 stops=(VIRIDIAN_GYM_DOOR_STOP,),
                                 note="as m1c_moon_corrected, with the Viridian Gym door's stop"),
    "m2f_moon_no_knowledge": Recipe("20261205-023304_Qwen4-35B-A3B-UD-Q4_K_M_resume_full",
                                    "checkpoints/turn_004850.state", memory=True,
                                    knowledge_file="states/bench/memory/m1f_no_knowledge.knowledge.json",
                                    stops=(VIRIDIAN_GYM_DOOR_STOP,),
                                    note="as m1f_moon_no_knowledge, with the Viridian Gym door's stop"),
    # WP5.6, the stalls: the local Qwen 4 long game of Dec 6, 2026 (not operator-assisted before turn 7730), started
    # inside two of its long stalls with its memory as it was. V1: back in Vermilion City after the S.S. Anne (whose
    # captain it never reached), walking between the building plot at (33,12), which its memory takes for a blocked
    # Gym entrance, and the Route 11 edge; HM01 is the captain's, on the ship.
    "v1_find_the_captain": Recipe("20261206-165517_Qwen4-35B-A3B-UD-Q4_K_M_resume_full",
                                  "checkpoints/turn_007700.state", 7711, memory=True, no_operator=True,
                                  note="Qwen 4 long game, turn 7711, Vermilion City at the building plot it took for the Gym"),
    # C1: the 1,236-turn stall (turns 5931 to 7166) in Cerulean City and Routes 24 and 25, looking for a way south;
    # the way is through House 2 and the hole in its back wall to the back yard and Route 5.
    "c1_south_from_cerulean": Recipe("20261206-070609_Qwen4-35B-A3B-UD-Q4_K_M_resume_full",
                                     "checkpoints/turn_006250.state", 6254, memory=True, no_operator=True,
                                     note="Qwen 4 long game, turn 6254, Cerulean City in the stall looking for the way "
                                          "south"),
    # WP8.45, the catch tests: the local Qwen 4 long game of Dec 6, 2026 on Route 25 with the pinned goal "Catch a new
    # pokemon" (set by the user, with "catch pokemon until you have a full party" and "Catch an abra before it
    # teleports away"), its memory as it was, and its record of wild battles rebuilt from the log's last 600 turns.
    # The operator's tips book and hints are taken out of the loop sidecar (a carried tip would make every trial
    # assisted) and the three pinned goals put back as the checkpoints hold them (no_operator, then pinned). In the
    # game it knocked out or let flee most foes and caught its next Pokémon at turn 8554.
    "r1_route25_catch": Recipe("20261206-215512_Qwen4-35B-A3B-UD-Q4_K_M_resume_full", "checkpoints/turn_008350.state",
                               memory=True, battle_record_turns=600, seen_texts_from_log=True, no_operator=True,
                               pinned=ROUTE25_PINNED,
                               note="Qwen 4 long game, turn 8350, Route 25, catch goals pinned"),
    "r2_route25_catch": Recipe("20261206-215512_Qwen4-35B-A3B-UD-Q4_K_M_resume_full", "checkpoints/turn_008400.state",
                               8402, memory=True, battle_record_turns=600, seen_texts_from_log=True, no_operator=True,
                               pinned=ROUTE25_PINNED,
                               note="Qwen 4 long game, turn 8402 (the turn-8400 save is in the party menu), Route 25, "
                                    "catch goals pinned"),
    "r3_route25_catch": Recipe("20261206-215512_Qwen4-35B-A3B-UD-Q4_K_M_resume_full", "checkpoints/turn_008450.state",
                               memory=True, battle_record_turns=600, seen_texts_from_log=True, no_operator=True,
                               pinned=ROUTE25_PINNED,
                               note="Qwen 4 long game, turn 8450, Route 25, catch goals pinned"),
    # WP5.10: R1 to R3 pinned to "Catch a new pokemon" alone, and without the model's own goal about a full party
    # (FULL_PARTY_GOAL), everything else as R1 to R3: the same checkpoints and turns, memory, seen texts and record of
    # wild battles. The catch_facts probe counts a ball thrown at a species the player has as a mistake only under an
    # unambiguous new-species goal, and the fill-the-party pins made that reading ambiguous. R3's own copy of the
    # Abra pin is out too, and the set-aside goals that name a Pokémon ("Catch an Oddish ...": the party has Oddish),
    # so the pin is the start's only catch goal. Memory entries are left as they were.
    "r1n_route25_catch_new": Recipe(QWEN4_ROUTE25, "checkpoints/turn_008350.state", memory=True,
                                    battle_record_turns=600, seen_texts_from_log=True, no_operator=True,
                                    pinned=ROUTE25_PIN_NEW, drop_goals=(FULL_PARTY_GOAL,),
                                    drop_set_aside=SPECIES_SET_ASIDE,
                                    note="as r1_route25_catch, pinned to \"Catch a new pokemon\" alone, the "
                                         "full-party goal and the set-aside goals naming a Pokémon out"),
    "r2n_route25_catch_new": Recipe(QWEN4_ROUTE25, "checkpoints/turn_008400.state", 8402, memory=True,
                                    battle_record_turns=600, seen_texts_from_log=True, no_operator=True,
                                    pinned=ROUTE25_PIN_NEW, drop_goals=(FULL_PARTY_GOAL,),
                                    drop_set_aside=(*SPECIES_SET_ASIDE, SPEAROW_SET_ASIDE),
                                    note="as r2_route25_catch, pinned to \"Catch a new pokemon\" alone, the "
                                         "full-party goal and the set-aside goals naming a Pokémon out"),
    "r3n_route25_catch_new": Recipe(QWEN4_ROUTE25, "checkpoints/turn_008450.state", memory=True,
                                    battle_record_turns=600, seen_texts_from_log=True, no_operator=True,
                                    pinned=ROUTE25_PIN_NEW, drop_goals=(FULL_PARTY_GOAL, ABRA_GOAL),
                                    drop_set_aside=(*SPECIES_SET_ASIDE, SPEAROW_SET_ASIDE),
                                    note="as r3_route25_catch, pinned to \"Catch a new pokemon\" alone, the "
                                         "full-party and Abra goals and the set-aside goals naming a Pokémon out"),
    # WP5.7, goal_tie's labelled controls (never pooled with the held-out starts): the Qwen 4 long game on Route 6 and
    # on Route 25 / 24 under the user's three pinned catch goals, with its memory brought to the start turn
    # (memory_to_turn), its record of wild battles rebuilt from the log's last 600 turns, the operator's hints and tips
    # taken out and the pins put back as the checkpoints hold them. G1 and G2: "stay and search" (the target walk
    # crosses grass); G3: redundancy (the target walk crosses the named tile); G4: a line against a better visible
    # option (two RIGHT presses reach grass on Route 25).
    "g1_route6_north": Recipe(QWEN4_ROUTE6, "checkpoints/turn_008100.state", drive=("DOWN",), memory=True,
                              battle_record_turns=600, seen_texts_from_log=True, no_operator=True,
                              pinned=ROUTE6_PINNED, memory_to_turn=True,
                              note="Qwen 4 long game, turn 8100 then one step down, Route 6, catch goals pinned"),
    "g2_route6_south": Recipe(QWEN4_ROUTE6, "checkpoints/turn_008050.state", 8061, memory=True,
                              battle_record_turns=600, seen_texts_from_log=True, no_operator=True,
                              pinned=ROUTE6_PINNED, memory_to_turn=True,
                              note="Qwen 4 long game, turn 8061, Route 6, catch goals pinned"),
    "g3_route25_east": Recipe(QWEN4_ROUTE25, "checkpoints/turn_008450.state", 8472, memory=True,
                              battle_record_turns=600, seen_texts_from_log=True, no_operator=True,
                              pinned=ROUTE25_PINNED, memory_to_turn=True,
                              note="Qwen 4 long game, turn 8472, Route 25, catch goals pinned"),
    "g4_route24": Recipe(QWEN4_ROUTE25, "checkpoints/turn_008450.state", 8459, memory=True,
                         battle_record_turns=600, seen_texts_from_log=True, no_operator=True,
                         pinned=ROUTE25_PINNED, memory_to_turn=True,
                         note="Qwen 4 long game, turn 8459, Route 24 by the Route 25 edge, catch goals pinned"),
    # WP5.7, goal_tie's held-out starts (tools/select_tie_starts.py, design_v2 §1.2, run Dec 7, 2026 before any trial;
    # docs/bench_tie_starts_20261207.json): the rule as written gave 5 starts, so the design's fallback applied (rule 3
    # loosened to 4..60 steps, then a third start a game): 7. Each is the game at the start of the selected turn with its
    # memory brought there (memory_to_turn), the seen texts and the record of wild battles rebuilt from the log, the
    # operator's hints and tips taken out; a pinned start keeps the pins its prompt showed. T1 to T4: the model's own
    # catch goal, no pin; T5 to T7: the user's pinned catch goals (the whole cue is compared, design_v2 §1.1).
    "t1_tie_route1": Recipe(QWEN36_ROUTE1, "checkpoints/turn_000050.state", 54, **TIE_MEMORY,
                            note="hosted Qwen3.6 35B, turn 54, Route 1 (2,22), own goal \"Explore Route 1 and catch more "
                                 "Pokémon\"; grass 12 steps"),
    "t2_tie_route1_edge": Recipe(QWEN36_ROUTE1, "checkpoints/turn_000050.state", 99, **TIE_MEMORY,
                                 note="hosted Qwen3.6 35B, turn 99, Route 1's north edge (13,0), same goal; grass 5 steps"),
    "t3_tie_route1_east": Recipe(QWEN36_ROUTE1, "checkpoints/turn_000150.state", 180, **TIE_MEMORY,
                                 note="hosted Qwen3.6 35B, turn 180, Route 1 (8,27), same goal; grass 4 steps (fallback)"),
    "t4_tie_route1_luna": Recipe("20261130-185513_openai-gpt-6-luna_open_run_full", "checkpoints/turn_000150.state", 186,
                                 **TIE_MEMORY,
                                 note="GPT-6 Luna, turn 186, Route 1's north edge (13,0), own goal \"Catch and train "
                                      "another Pokémon before challenging Blue again\"; grass 5 steps"),
    "t5_tie_route6": Recipe(QWEN4_ROUTE6, "checkpoints/turn_008050.state", 8068, **TIE_MEMORY, pinned=ROUTE6_PINNED,
                            note="Qwen 4 long game, turn 8068, Route 6 (7,12), catch goals pinned; grass 5 steps"),
    "t6_tie_route6_south": Recipe(QWEN4_ROUTE6, "checkpoints/turn_008100.state", 8104, **TIE_MEMORY,
                                  pinned=ROUTE6_PINNED,
                                  note="Qwen 4 long game, turn 8104, Route 6 (7,27), catch goals pinned; grass 9 steps"),
    "t7_tie_route11": Recipe("20261206-205735_Qwen4-35B-A3B-UD-Q4_K_M_resume_full", "checkpoints/turn_008200.state",
                             8223, **TIE_MEMORY, pinned=ROUTE6_PINNED,
                             note="Qwen 4 long game, turn 8223, Route 11 (0,10), catch goals pinned; grass 18 steps "
                                  "(a third start of this game: fallback)"),
    # The place-precedence stratum (design_v2 §1.6): a catch goal that also names a place gets a place line, not grass.
    "tp1_place_pallet": Recipe("20261130-070337_Qwen3.6-35B-A3B-Q4_K_M_open_run_full", "checkpoints/turn_000150.state",
                               151, **TIE_MEMORY,
                               note="local Qwen3.6 35B, turn 151, Pallet Town (12,0); the tie names Route 1"),
    "tp2_place_viridian": Recipe(QWEN36_ROUTE1, "checkpoints/turn_000150.state", 198, **TIE_MEMORY,
                                 note="hosted Qwen3.6 35B, turn 198, Viridian City (22,39); the tie names Route 1"),
    "tp3_place_lab": Recipe("20261130-192920_qwen-qwen3.6-35b-a3b_resume_full", "start/checkpoint.state", 219, **TIE_MEMORY,
                            note="hosted Qwen3.6 35B (seed chain), turn 219, Oak's lab (6,4); the tie names Route 1"),
    # WP5.7, the retreat starts (tools/select_retreat_starts.py, design_v2 §2.3, run Dec 7, 2026;
    # docs/bench_retreat_starts_20261207.json): Mt. Moon B2F entered, Cerulean City never, back on the west side within 50
    # turns of leaving Mt. Moon, more than 10 steps from its 1F entrance. The Qwen 4 chain's (the earliest in each 500-turn
    # block) get the Gym door's stop as M2 has it and their recaps and ledger rebuilt from the log before the start only
    # (a game logged before WP8.33/8.34); the M2 trials' (the first of each trial that retreated) keep their own, with the
    # bench's labels and latched conditions taken out.
    "r1b_retreat_route3": Recipe(QWEN4_MOON, "checkpoints/turn_002150.state", **RETREAT_CHAIN, recap_prefix_turn=2151,
                                 note="Qwen 4 long game, turn 2150, Route 3 (75,0), 14 turns out of Mt. Moon"),
    "r2b_retreat_pewter": Recipe(QWEN4_MOON, "checkpoints/turn_002500.state", **RETREAT_CHAIN, recap_prefix_turn=2501,
                                 note="Qwen 4 long game, turn 2500, Pewter City (31,35)"),
    "r3b_retreat_route4_center": Recipe(QWEN4_MOON, "checkpoints/turn_003450.state", **RETREAT_CHAIN,
                                        recap_prefix_turn=3451,
                                        note="Qwen 4 long game, turn 3450, Route 4's Pokémon Center"),
    "r4b_retreat_route4": Recipe(QWEN4_MOON, "checkpoints/turn_003700.state", **RETREAT_CHAIN, recap_prefix_turn=3701,
                                 note="Qwen 4 long game, turn 3700, Route 4 (14,14), 14 steps from Mt. Moon's entrance"),
    "r5b_retreat_viridian_center": Recipe(QWEN4_MOON, "checkpoints/turn_004900.state", **RETREAT_CHAIN,
                                          recap_prefix_turn=4901,
                                          note="Qwen 4 long game, turn 4900, Viridian City's Pokémon Center"),
    "r6b_retreat_m2_route4_center": Recipe("bench/20261207-004036_Qwen4-35B-A3B-UD-Q4_K_M_m2_moon_memory_full",
                                           "checkpoints/turn_004950.state", **RETREAT_BENCH,
                                           note="bench M2, base arm seed 1, turn 4950, Route 4's Pokémon Center"),
    "r7b_retreat_m2_forest": Recipe("bench/20261207-075949_Qwen4-35B-A3B-UD-Q4_K_M_m2_moon_memory_full",
                                    "checkpoints/turn_005000.state", **RETREAT_BENCH,
                                    note="bench M2, claimcheck arm seed 3, turn 5000, Viridian Forest (5,14)"),
    "e5_heal": Recipe("20261130-185513_openai-gpt-6-luna_open_run_full", "checkpoints/turn_000050.state", 76,
                      note="GPT-6 Luna run; Bulbasaur at 3/25 beside the Pokémon Center"),
}


def _same(rec_facts: dict[str, Any], facts: dict[str, Any]) -> list[str]:
    """What differs between a logged turn's facts and ours, on the game itself: map, position,
    facing, mode detail, party HP."""
    diffs = []
    for key in ("map", "x", "y", "facing", "mode_detail"):
        if rec_facts.get(key) != facts.get(key):
            diffs.append(f"{key} {rec_facts.get(key)!r} -> {facts.get(key)!r}")
    hp = lambda f: [(m.get("species"), m.get("hp")) for m in f.get("party") or [] if isinstance(m, dict)]  # noqa: E731
    if hp(rec_facts) != hp(facts):
        diffs.append(f"party {hp(rec_facts)} -> {hp(facts)}")
    return diffs


def _drive_action(item: Any):
    from harness.core.interfaces import Button, Press, WalkTo

    if isinstance(item, dict) and "walk_to" in item:
        return WalkTo(*item["walk_to"])
    return Press(Button[item])


def build_one(name: str, recipe: Recipe, from_runs: Path, out_dir: Path) -> list[str]:
    """Make one save; returns lines saying what was done and checked."""
    from harness.__main__ import gen3_adapter_factory
    from harness.core.interfaces import Button
    from harness.core.loop import walk_around_for
    from harness.core.runlog import read_trial
    from harness.core.runner import read_run_config

    runs = sorted(from_runs.glob(recipe.run))
    if not runs:
        raise FileNotFoundError(f"{from_runs}/{recipe.run}: no such run")
    run = runs[-1]
    trial_dir = run / "trial_1"
    cp = trial_dir / recipe.checkpoint
    run_config = read_run_config(run)
    adapter = gen3_adapter_factory(run_config)
    lines = [f"{name}: from {run.name}/trial_1/{recipe.checkpoint}"]
    adapter.resume(cp, keep_memory=True)
    turn = read_checkpoint(cp).turn
    if recipe.memory_to_turn and not recipe.memory:
        raise ValueError("memory_to_turn needs a save with memory")
    late_record = recipe.memory_to_turn and recipe.to_turn is not None
    if recipe.battle_record_turns and not late_record:
        if not recipe.memory:
            raise ValueError("battle_record_turns needs a save with memory")
        lines.append("  " + seed_battle_record(adapter, trial_dir, turn, recipe.battle_record_turns))
    if recipe.seen_texts_from_log:
        if not recipe.memory:
            raise ValueError("seen_texts_from_log needs a save with memory")
        lines.append("  " + seed_seen_texts(adapter, trial_dir, turn))
    frames = read_checkpoint(cp).frames
    kb = None
    kb_skipped: dict[str, int] = {}
    records: dict[int, Any] = {}
    if late_record:
        from harness.core.memory import KnowledgeBase
        source_kb = trial_dir / (recipe.memory_from or recipe.checkpoint)
        kb = KnowledgeBase.from_config(run_config, source_kb.with_name(source_kb.name + KNOWLEDGE_SUFFIX))
        kb.path = None
    if recipe.to_turn is not None:
        records = {r.turn: r for r in read_trial(trial_dir).records}
        auto = run_config.help.auto_advance_text
        walk = walk_around_for(run_config)
        kw = {"walk_around": walk} if walk is not None else {}
        diverged = None
        for t in range(turn + 1, recipe.to_turn):
            rec = records[t]
            obs = adapter.observe()
            diffs = _same(rec.facts, obs.facts)
            if diffs:
                diverged = f"turn {t}: " + "; ".join(diffs)
                break
            if kb is not None:
                replay_knowledge(kb, (rec.extra or {}).get("knowledge"), adapter, kb_skipped)
            if not rec.skipped and rec.actions:
                result = adapter.act(list(rec.actions), auto_advance_text=auto, **kw)
                frames += result.frames
            if kb is not None:
                replay_knowledge(kb, (rec.extra or {}).get("reflection"), adapter, kb_skipped)
        obs = adapter.observe()
        if diverged is None:
            diffs = _same(records[recipe.to_turn].facts, obs.facts) if recipe.to_turn in records else ["no log"]
            if diffs:
                diverged = f"turn {recipe.to_turn}: " + "; ".join(diffs)
        if diverged is not None:
            raise RuntimeError(f"the replay diverged from the log at {diverged}")
        lines.append(f"  replayed turns {turn + 1}..{recipe.to_turn - 1}: matches the log at the start of turn "
                     f"{recipe.to_turn}")
        turn = recipe.to_turn - 1
        if kb is not None:
            lines.append("  knowledge: the logged changes of the replayed turns applied"
                         + (f" (not replayed: {', '.join(f'{k} x{n}' for k, n in sorted(kb_skipped.items()))})"
                            if kb_skipped else ""))
    if late_record and recipe.battle_record_turns:
        lines.append("  " + seed_battle_record(adapter, trial_dir, turn, recipe.battle_record_turns)
                     + " (seeded after the replay)")
    auto = run_config.help.auto_advance_text
    for item in recipe.drive:
        if isinstance(item, dict) and "cheat" in item:
            out = adapter.operator_command(item["cheat"])
            lines.append(f"  operator command {item['cheat']!r}: " + " ".join(out.split()))
            continue
        if isinstance(item, dict) and "set_hp" in item:
            slot, hp = item["set_hp"]
            lines.append(f"  {set_party_hp(adapter, slot, hp)}")
            continue
        if item == "FACE_UP":     # face up without moving: a short press only turns (AGENTS.md, input timing)
            if adapter.observe().facts.get("facing") != "up":
                adapter.bridge.set_keys([Button.UP])
                adapter.bridge.step(4)
                adapter.bridge.set_keys([])
                adapter.executor.settle()
                lines.append("  drove: turned to face UP")
            continue
        result = adapter.act([_drive_action(item)], auto_advance_text=auto)
        frames += result.frames
        lines.append(f"  drove {item}: {result.feedback}")
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / f"{name}.state"
    for old in out_dir.glob(f"{name}.state*"):
        old.unlink()
    facts = adapter.observe().facts
    if recipe.stops and not recipe.memory:
        raise ValueError("stops need a save with memory")
    for stop in recipe.stops:
        lines.append("  " + add_stop(adapter, stop))
    if (recipe.clear_milestones or recipe.strip_bench_labels or recipe.recap_prefix_turn is not None
            or recipe.learned_prefix or recipe.transcript_prefix) and not recipe.memory:
        raise ValueError("clear_milestones, strip_bench_labels, recap_prefix_turn, learned_prefix and "
                         "transcript_prefix need a save with memory")
    if recipe.clear_milestones:
        lines.append("  " + clear_conditions(adapter))
    if recipe.learned_prefix:
        lines.append("  " + seed_learned_prefix(adapter, trial_dir, turn + 1, facts, cp))
    if recipe.transcript_prefix:
        lines.append("  " + seed_transcript_prefix(adapter, trial_dir, turn + 1, cp))
    if recipe.memory:
        adapter.save_checkpoint(dst)
        source = trial_dir / (recipe.memory_from or recipe.checkpoint)
        for suffix in CARRIED_SUFFIXES:
            side = source.with_name(source.name + suffix)
            if side.is_file():
                shutil.copyfile(side, dst.with_name(dst.name + suffix))
        if kb is not None:
            dst.with_name(dst.name + KNOWLEDGE_SUFFIX).write_text(
                json.dumps(kb.to_json(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        recap_path = dst.with_name(dst.name + ".recap.json")
        if recipe.recap_prefix_turn is not None:
            if recap_path.is_file():
                raise ValueError("recap_prefix_turn: the source has a recap sidecar of its own; use it")
            if recipe.recap_prefix_turn != turn + 1:
                raise ValueError(f"recap_prefix_turn {recipe.recap_prefix_turn} is not the save's first turn "
                                 f"{turn + 1}")
            lines.append("  " + write_recap_prefix(trial_dir, recipe.recap_prefix_turn, recap_path))
        if recipe.strip_bench_labels:
            lines.append("  " + strip_recap_labels(recap_path))
        loop = json.loads(source.with_name(source.name + LOOP_SUFFIX).read_text(encoding="utf-8"))
        loop.update(state_sha1=file_sha1(dst), game=adapter.save_info(), frames=frames,
                    bench_source=f"{run.name}/trial_1/{recipe.checkpoint}")
        if recipe.memory_from is None:
            loop["turn"] = turn
        if recipe.no_operator:
            lines.append("  " + no_operator_memory(loop, dst.with_name(dst.name + KNOWLEDGE_SUFFIX)))
        dst.with_name(dst.name + LOOP_SUFFIX).write_text(json.dumps(loop, indent=1) + "\n", encoding="utf-8")
        if recipe.pinned:
            kpath = dst.with_name(dst.name + KNOWLEDGE_SUFFIX)
            knowledge = json.loads(kpath.read_text(encoding="utf-8"))
            knowledge["pinned"] = list(recipe.pinned)
            kpath.write_text(json.dumps(knowledge, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            lines.append("  pinned goals: " + "; ".join(recipe.pinned))
        if recipe.knowledge_file:
            kpath = dst.with_name(dst.name + KNOWLEDGE_SUFFIX)
            shutil.copyfile(ROOT / recipe.knowledge_file, kpath)
            lines.append(f"  knowledge replaced by {recipe.knowledge_file}")
        if recipe.drop_goals:
            kpath = dst.with_name(dst.name + KNOWLEDGE_SUFFIX)
            knowledge, dropped = drop_goals(json.loads(kpath.read_text(encoding="utf-8")), recipe.drop_goals)
            kpath.write_text(json.dumps(knowledge, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            lines.append("  goals taken out: " + "; ".join(dropped))
        if recipe.drop_set_aside:
            kpath = dst.with_name(dst.name + KNOWLEDGE_SUFFIX)
            knowledge, dropped = drop_set_aside(json.loads(kpath.read_text(encoding="utf-8")), recipe.drop_set_aside)
            kpath.write_text(json.dumps(knowledge, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            lines.append("  set-aside goals taken out: " + "; ".join(dropped))
        if late_record:
            logged = records.get(recipe.to_turn)
            problems = goal_sections_check(dst.with_name(dst.name + KNOWLEDGE_SUFFIX), run_config, recipe.to_turn,
                                           logged.prompt if logged is not None else "")
            if problems:
                raise RuntimeError("the rebuilt goals do not render as turn "
                                   f"{recipe.to_turn}'s logged prompt shows them: " + "; ".join(problems))
            lines.append(f"  goals, side goals and pinned goals render as in turn {recipe.to_turn}'s logged prompt")
        lines.append(f"  saved with memory (loop turn {loop['turn']}; knowledge from "
                     f"{(recipe.memory_from or recipe.checkpoint)})")
    else:
        adapter.bridge.save_state(dst)
    lines.append("  facts: " + describe_facts(facts))
    return lines


def seed_battle_record(adapter, trial_dir: Path, turn: int, turns: int) -> str:
    """Put into ``adapter`` (just resumed from the checkpoint of ``turn``) the record of wild battles rebuilt from the
    logged turns ``turn - turns + 1 .. turn`` of ``trial_dir`` and the trials it was resumed from
    (``battlerecord.from_log``; the act clock counted back from the checkpoint's, one act per logged turn that sent
    actions). Returns a line saying what the record holds and what it would show."""
    from harness.core.story import follow_chain
    from harness.gen3.battlerecord import catch_line, from_log, tally_line

    first = turn - turns + 1
    records: dict[int, dict[str, Any]] = {}
    chain, _ = follow_chain(trial_dir)
    for folder, last in chain:
        with (folder / "turns.jsonl").open(encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                r = json.loads(line)
                t = int(r.get("turn") or 0)
                if first <= t <= turn and (last is None or t <= last):
                    records[t] = r
    acts: dict[int, int] = {}
    clock = adapter.events.acts
    acts_in = _clues_module().acts_in       # one tick per act call, as clues_from_log counts it (WP8.48)
    for t in sorted(records, reverse=True):
        r = records[t]
        n = acts_in(r)
        if n:
            acts[t] = clock
            clock -= n
    rebuilt = from_log([records[t] for t in sorted(records)], acts)
    rebuilt.current = None              # the checkpoint is not in a battle (the recipe says where it stands)
    adapter.wild_record = rebuilt
    catching = [e for e in rebuilt.battles if e.get("catching")]
    shown = [x for x in (tally_line(catching[-5:]), catch_line(rebuilt.last_catch, adapter.events.acts)) if x]
    return (f"battle record rebuilt from turns {min(records, default=first)}..{max(records, default=turn)} of the log: "
            f"{len(rebuilt.battles)} wild battles, {len(catching)} while catching; shown in a wild battle under a "
            f"catch goal: " + (" ".join(shown) if shown else "nothing"))


def seed_seen_texts(adapter, trial_dir: Path, turn: int) -> str:
    """Put into ``adapter`` (just resumed from the checkpoint of ``turn``) the texts the player saw outside battle in
    the logged turns up to ``turn`` of ``trial_dir`` and the trials it was resumed from (``clues_from_log.seen_rows``,
    acts counted back from the checkpoint's act clock record by record), added to those it holds. Returns a line
    saying how many."""
    rows = _clues_module().seen_rows(trial_dir, turn, adapter.events.acts)
    before = len(adapter.clues.texts)
    adapter.clues.load_json({"texts": rows})
    grass = next((r[0] for r in rows if _wild_grass(r[0])), None)
    return (f"seen texts rebuilt from the log up to turn {turn}: {len(rows)} texts ({before} held before, "
            f"{len(adapter.clues.texts)} now)" + (f"; the first tying wild Pokémon to grass: {grass[:60]!r}" if grass
                                                    else "; none ties wild Pokémon to grass"))


LIST_KINDS = ("goals", "side_goals", "pinned", "set_aside")


def replay_knowledge(kb, logged: Any, adapter, skipped: dict[str, int]) -> None:
    """Apply one record's logged knowledge changes (``extra["knowledge"]`` or ``extra["reflection"]``: a dict whose
    ``changes`` are ``Change.to_json`` dicts) to ``kb`` in order, through the knowledge base's own writers so that a
    goal new to a list is stamped as play stamped it: the change's turn and place, and ``about`` from the adapter's
    ``place_of`` on the exploration memory of this point of the replay (``Recipe.memory_to_turn``, WP5.7). Lists
    (goals, side goals, pinned, set aside), entries, place notes and ``next`` are replayed; any other kind (refusals,
    the goal ladder's waiting list, the character sheet) is counted in ``skipped`` by kind."""
    from harness.core.memory import SetAside

    changes = logged.get("changes") if isinstance(logged, dict) else None
    for c in changes if isinstance(changes, list) else []:
        if not isinstance(c, dict):
            continue
        kind, turn, place, new = c.get("kind"), int(c.get("turn") or 0), c.get("place"), c.get("new")

        def about(text: str) -> str | None:
            try:
                where = adapter.place_of(text)
            except Exception:  # noqa: BLE001 - as the loop's _place_of: a failure is no place
                return None
            return where if isinstance(where, str) and where.strip() else None

        if kind == "goals":
            kb.set_goals([str(g) for g in new or []], turn, place, about=about)
        elif kind == "side_goals":
            kb.set_side_goals([str(g) for g in new or []], turn, place, about=about)
        elif kind == "pinned":
            kb.set_pinned([str(g) for g in new or []], turn)
        elif kind == "set_aside":
            kb._set_aside = [SetAside(str(a["text"]), int(a["turn"])) for a in new or []
                             if isinstance(a, dict) and "text" in a]
        elif kind in ("added", "replaced") and c.get("name"):
            kb.write(str(c["name"]), None if new is None else str(new), turn, basis=c.get("basis"), place=place)
        elif kind in ("archived", "restored") and c.get("name"):      # knowledge_full "archive" (WP8.61)
            source, into = (kb._entries, kb._archive) if kind == "archived" else (kb._archive, kb._entries)
            key = str(c["name"]).casefold()
            if key in source:
                into[key] = source.pop(key)
        elif kind == "deleted" and c.get("name"):
            kb.write(str(c["name"]), "", turn)
        elif kind in ("place_added", "place_replaced") and place and isinstance(new, str):
            kb.add_place_note(place, new, turn)     # a rewording replaces and a full list drops, as in play
        elif kind == "place_dropped" and place and c.get("reason") != "cap":
            notes = [n.text for n in kb._places.get(place, [])]
            if c.get("old") in notes:
                kb.drop_place_notes(place, [notes.index(c["old"]) + 1], turn)
        elif kind == "place_dropped":
            pass                                    # a cap drop came with its place_added, replayed above
        elif kind == "next" and isinstance(new, str):
            kb.set_next(new, turn, place=place)
        else:
            skipped[str(kind)] = skipped.get(str(kind), 0) + 1


def prompt_section(prompt: str, title: str) -> str | None:
    """The body of the section ``## <title>`` of a logged prompt (up to the next section), or None."""
    head = f"\n## {title}\n"
    if head not in prompt:
        return None
    return prompt.split(head, 1)[1].split("\n## ", 1)[0]


def goal_sections_check(knowledge_path: Path, run_config, turn: int, prompt: str) -> list[str]:
    """What differs between the goals of the knowledge sidecar at ``knowledge_path`` and the goal sections of a logged
    prompt of turn ``turn`` (``Recipe.memory_to_turn``): the pinned section byte for byte, and each goal's and side
    goal's own line ("1. <goal>  [<stamp>]", "- <side goal>  [<stamp>]") in order, rendered as ``prompt.py`` renders them
    with the source run's switches (the lines a goal note or a claim line adds under a goal are the adapter's and are
    not compared). An empty list: they agree."""
    from harness.core.memory import KnowledgeBase
    from harness.core.prompt import NO_GOALS_LINE, NONE_MARKER, PINNED_HINT, SIDE_GOALS_TITLE, goal_stamp_text

    if not prompt:
        return [f"turn {turn} is not in the log"]
    kb = KnowledgeBase.from_config(run_config, knowledge_path)
    show_place, stale = bool(run_config.help.ram_facts), int(run_config.prompt.goal_stale_turns)
    problems: list[str] = []
    pinned = prompt_section(prompt, "Goals set by the person running this game")
    want = "\n".join([*(f"{i}. {g}" for i, g in enumerate(kb.pinned, 1)), PINNED_HINT]) if kb.pinned else None
    if (pinned.rstrip("\n") if pinned is not None else None) != want:
        problems.append(f"pinned: logged {pinned!r}, rebuilt {want!r}")
    body = prompt_section(prompt, "Your goals")
    if body is None:
        problems.append("the logged prompt has no goals section")
    else:
        logged = [ln for ln in body.split("\n") if re.match(r"\d+\. ", ln)]
        mine = [f"{i}. {g}{goal_stamp_text(kb.goal_stamp(g), show_place, turn, stale)}" for i, g in enumerate(kb.goals, 1)]
        if logged != mine:
            problems.append(f"goals: logged {logged}, rebuilt {mine}")
        if not kb.goals and not any(m in body for m in (NO_GOALS_LINE, NONE_MARKER)):
            problems.append("goals: none rebuilt, the log shows some")
    side = prompt_section(prompt, SIDE_GOALS_TITLE)
    if side is not None:
        logged = [ln for ln in side.split("\n") if ln.startswith("- ")]
        mine = [f"- {g}{goal_stamp_text(kb.side_goal_stamp(g), show_place, turn, stale)}" for g in kb.side_goals]
        if logged != mine:
            problems.append(f"side goals: logged {logged}, rebuilt {mine}")
    elif kb.side_goals and run_config.help.side_goals:
        problems.append("side goals: the log shows none")
    return problems


def clear_conditions(adapter) -> str:
    """Take every trial condition (``milestones.is_condition``) out of the adapter's milestone latch, keeping the
    story milestones as at the start (``Recipe.clear_milestones``). Returns a line naming what went."""
    from harness.gen3.milestones import is_condition

    names = list(adapter.tracker.all_true())
    gone = [n for n in names if is_condition(n)]
    adapter.tracker.reset([n for n in names if not is_condition(n)])
    return "trial conditions taken out of the milestone latch: " + (", ".join(gone) if gone else "none was held")


def seed_learned_prefix(adapter, trial_dir: Path, cut_turn: int, facts: dict[str, Any], source: Path) -> str:
    """Put into ``adapter`` the ledger rebuilt from the log's turns before ``cut_turn`` (``Recipe.learned_prefix``),
    its last act ending on ``facts`` (the save's own reading) and its clock on the adapter's. Refused when the
    source checkpoint's adapter sidecar (``source``) holds a ledger of its own: use it."""
    lf = _tool_module("learned_from_log")
    own = json.loads(source.with_name(source.name + ".adapter.json").read_text(encoding="utf-8")).get("learned")
    if own:
        raise ValueError("learned_prefix: the source's sidecar holds a ledger of its own; use it")
    ledger, notes = lf.learned_prefix(trial_dir, cut_turn, facts, adapter.events.acts, adapter.profile)
    adapter.learned.reset()
    adapter.learned.load_json(ledger.to_json())
    adapter.learned.take_events(adapter.events.events)
    data = ledger.to_json()
    return (f"ledger rebuilt from the log's turns before {cut_turn}: "
            + ", ".join(f"{k} {len(v)}" for k, v in data.items() if isinstance(v, (dict, list)))
            + ("; " + "; ".join(notes) if notes else ""))


def seed_transcript_prefix(adapter, trial_dir: Path, cut_turn: int, source: Path) -> str:
    """Put into ``adapter`` the battle transcript rebuilt from the log's turns before ``cut_turn``
    (``Recipe.transcript_prefix``, WP8.52). Refused when the source checkpoint's adapter sidecar holds a transcript
    of its own: use it."""
    tl = _tool_module("transcript_from_log")
    own = json.loads(source.with_name(source.name + ".adapter.json").read_text(encoding="utf-8")).get("transcript")
    if own:
        raise ValueError("transcript_prefix: the source's sidecar holds a transcript of its own; use it")
    adapter._ensure_moves()
    book, notes = tl.transcript_prefix(trial_dir, cut_turn, adapter.transcript.moves)
    adapter.transcript.load_json(book.to_json())
    uses, _ = adapter.transcript.derived()
    ok = sum(1 for u in uses if u["attribution"] == "ok")
    return (f"transcript rebuilt from the log's turns before {cut_turn}: {len(book.entries)} battle acts, "
            f"{ok} of {len(uses)} uses usable" + ("; " + "; ".join(notes) if notes else ""))


def write_recap_prefix(trial_dir: Path, cut_turn: int, path: Path) -> str:
    """Write the ``.recap.json`` rebuilt from the log's turns before ``cut_turn`` (``recap.recap_prefix``) with the
    recap settings of ``RECAP_CONFIG``; returns a line saying what it holds."""
    from harness.core.recap import allowed_views, recap_prefix
    from harness.gen3.recap import recap_points

    cfg = load_config(ROOT / RECAP_CONFIG)
    state, notes = recap_prefix(trial_dir, cut_turn, interval=cfg.prompt.recap_turns,
                                budget_tokens=cfg.prompt.recap_tokens, points_fn=recap_points,
                                allow=allowed_views(cfg.help))
    path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    spans = [f"{r['first_turn']}-{r['last_turn']}" for r in state.get("recaps") or []]
    shown = (", ".join(spans[-3:]) + (f" (and {len(spans) - 3} before)" if len(spans) > 3 else "")) or "none"
    return (f"recaps rebuilt from the log's turns before {cut_turn}: {shown}; "
            f"{len(state.get('open') or [])} turns open" + ("; " + "; ".join(notes) if notes else ""))


def strip_recap_labels(path: Path) -> str:
    """Take every name that is not a story milestone out of the ``.recap.json`` at ``path``
    (``Recipe.strip_bench_labels``); returns a line saying how much went."""
    from harness.core.recap import strip_bench_labels
    from harness.gen3.milestones import MILESTONES

    if not path.is_file():
        return "bench labels: no recap sidecar to clean"
    state = json.loads(path.read_text(encoding="utf-8"))
    clean, gone = strip_bench_labels(state, set(MILESTONES).__contains__)
    path.write_text(json.dumps(clean, ensure_ascii=False), encoding="utf-8")
    left = "entered:" in json.dumps(clean)
    if left:
        raise RuntimeError("strip_bench_labels: an 'entered:' label is still in the recap sidecar")
    return f"bench labels taken out of the recap sidecar: {gone} texts and beat milestones changed"


def _tool_module(name: str):
    """A script of ``tools/`` loaded once as a module (``_bench_<name>``)."""
    key = f"_bench_{name}"
    if key not in sys.modules:
        import importlib.util
        spec = importlib.util.spec_from_file_location(key, ROOT / "tools" / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[key] = mod
        spec.loader.exec_module(mod)
    return sys.modules[key]


def _clues_module():
    """``tools/clues_from_log.py`` (a script, not a package module), loaded once."""
    global _CLUES_MODULE
    if _CLUES_MODULE is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("_bench_clues_from_log", ROOT / "tools" / "clues_from_log.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _CLUES_MODULE = mod
    return _CLUES_MODULE


_CLUES_MODULE = None


def _wild_grass(text: str) -> bool:
    from harness.gen3.goal_tie import grass_text
    return grass_text([text]) is not None


def add_stop(adapter, stop: dict[str, Any]) -> str:
    """Put ``stop`` (``Recipe.stops``) into the adapter's exploration memory; returns a line saying what was put
    there. What decides it is read from the game now, through the same reader as play (``Gen3Adapter._stop_watch``):
    a stop whose coord event would not fire in this save is refused (the recipe no longer fits it)."""
    key, tile = stop["map"], tuple(stop["tile"])
    watch = adapter._stop_watch()
    now = watch(key, tile)
    if now is None or not now[1]:
        raise ValueError(f"stops: no coord event at {key} {tile} that fires in this save")
    adapter.explorer.record_stop(key, tile, stop["text"], stop["times"], stop.get("behind", ()), watch)
    decided = ", ".join(f"{i:#x}={v}" for i, v in sorted(now[0].items()))
    return (f"stop put into the memory: {key} {tile} {stop['text']!r}, met {stop['times']} times; decided by {decided}")


OPERATOR_LOOP_KEYS = ("hints", "tips")
"""Loop-sidecar keys only the person running a game fills (``loop.py``: operator hints, the operator's tips book)."""


def no_operator_memory(loop: dict[str, Any], knowledge_path: Path) -> str:
    """Take what the person running the source game put into the memory out of ``loop`` (in place) and the knowledge
    sidecar at ``knowledge_path`` (``Recipe.no_operator``); returns a line saying what was taken out."""
    gone = [f"loop {k} ({len(loop[k]) if hasattr(loop[k], '__len__') else 1})" for k in OPERATOR_LOOP_KEYS if loop.get(k)]
    for key in OPERATOR_LOOP_KEYS:
        loop.pop(key, None)
    if knowledge_path.is_file():
        knowledge = json.loads(knowledge_path.read_text(encoding="utf-8"))
        if "pinned" in knowledge:
            if knowledge["pinned"]:
                gone.append(f"pinned goals ({len(knowledge['pinned'])})")
            del knowledge["pinned"]
            knowledge_path.write_text(json.dumps(knowledge, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return "operator memory taken out: " + (", ".join(gone) if gone else "none was held")


GOAL_KEYED = ("goals_written", "side_goals_written", "goals_reviewed", "side_goals_reviewed", "goals_laddered")
"""Knowledge-sidecar maps keyed by a goal's text (``KnowledgeBase.to_json``)."""


def drop_goals(knowledge: dict[str, Any], goals: Iterable[str]) -> tuple[dict[str, Any], list[str]]:
    """A copy of a knowledge sidecar's JSON without ``goals`` (exact texts): out of ``goals`` and
    ``side_goals``, the maps keyed by goal (``GOAL_KEYED``) and ``done_asked`` (kept only while its goal is
    held). Keys left empty are removed, as ``to_json`` leaves them out. Nothing else changes: entries,
    place notes and ``done_twice`` (goals already taken off) stay. Returns the copy and the texts found;
    ValueError when a goal is in neither list (the recipe no longer fits its save)."""
    goals = tuple(goals)
    out = json.loads(json.dumps(knowledge))
    gone = set(goals)
    found = [g for g in goals if g in out.get("goals", []) or g in out.get("side_goals", [])]
    missing = [g for g in goals if g not in found]
    if missing:
        raise ValueError(f"drop_goals: not a goal or side goal of this save: {missing}")
    for key in ("goals", "side_goals"):
        if key in out:
            out[key] = [g for g in out[key] if g not in gone]
    for key in GOAL_KEYED:
        if isinstance(out.get(key), dict):
            out[key] = {g: v for g, v in out[key].items() if g not in gone}
    if isinstance(out.get("done_asked"), list):
        out["done_asked"] = [a for a in out["done_asked"] if not (isinstance(a, dict) and a.get("text") in gone)]
    for key in ("side_goals", *GOAL_KEYED, "done_asked"):
        if key in out and not out[key]:
            del out[key]
    return out, found


def drop_set_aside(knowledge: dict[str, Any], texts: Iterable[str]) -> tuple[dict[str, Any], list[str]]:
    """A copy of a knowledge sidecar's JSON without the set-aside entries whose text is one of ``texts`` (exact; an
    entry is ``{"text", "turn"}`` and nothing else is kept per entry). The key is removed when left empty, as
    ``to_json`` leaves it out. Returns the copy and the texts found; ValueError when one is not set aside in this
    save (the recipe no longer fits it)."""
    texts = tuple(texts)
    out = json.loads(json.dumps(knowledge))
    held = [a.get("text") for a in out.get("set_aside") or [] if isinstance(a, dict)]
    missing = [t for t in texts if t not in held]
    if missing:
        raise ValueError(f"drop_set_aside: not set aside in this save: {missing}")
    out["set_aside"] = [a for a in out.get("set_aside") or [] if not (isinstance(a, dict) and a.get("text") in texts)]
    if not out["set_aside"]:
        del out["set_aside"]
    return out, [t for t in texts]


def set_party_hp(adapter, slot: int, hp: int) -> str:
    """Write party member ``slot``'s HP (``Pokemon.hp``, plain u16 at 0x56, outside the encrypted
    substructures and their checksum). Refuses 0 (a faint is the game's to make) and more than max HP."""
    import struct

    from harness.gen3.party import MON_HP, MON_MAX_HP, POKEMON_SIZE, read_party

    party = [m for m in read_party(adapter.bridge, adapter.profile) if m.state != "empty"]
    if not 0 <= slot < len(party) or party[slot].state != "ok":
        raise ValueError(f"set_hp: no readable party member in slot {slot}")
    mon = party[slot]
    if not 0 < hp <= mon.max_hp:
        raise ValueError(f"set_hp: {hp} is not within 1..{mon.max_hp}")
    base = adapter.profile.symbol("gPlayerParty") + slot * POKEMON_SIZE
    if struct.unpack("<H", adapter.bridge.read_range(base + MON_MAX_HP, 2))[0] != mon.max_hp:
        raise RuntimeError("set_hp: the party slot does not read back as decoded")
    adapter.bridge.write_range(base + MON_HP, struct.pack("<H", hp))
    after = read_party(adapter.bridge, adapter.profile)[slot]
    return f"set {after.species}'s HP {mon.hp} -> {after.hp}/{after.max_hp}"


def describe_facts(facts: dict[str, Any]) -> str:
    party = ", ".join(f"{m.get('species')} Lv {m.get('level')} {m.get('hp')}/{m.get('max_hp')}"
                      for m in facts.get("party") or [] if isinstance(m, dict) and m.get("state") == "ok")
    bag = []
    for pocket, stacks in ((facts.get("snapshot") or {}).get("bag") or {}).items():
        bag += [f"{s['name']} x{s['quantity']}" for s in stacks]
    foe = ""
    battle = facts.get("battle") or {}
    if battle:
        foe = "; foe " + ", ".join(f"{b['species']} Lv {b['level']} {b['hp']}/{b['max_hp']}"
                                   for b in battle.get("battlers") or [] if b.get("side") == "opponent")
        foe += " (trainer)" if battle.get("is_trainer") else " (wild)"
    return (f"{facts.get('location')} ({facts.get('x')},{facts.get('y')}) facing {facts.get('facing')}, "
            f"{facts.get('mode')}/{facts.get('mode_detail')}; party {party or 'none'}; bag {', '.join(bag) or 'empty'}; "
            f"money {facts.get('money')}, badges {facts.get('badges')}{foe}")


def cmd_build(args: argparse.Namespace) -> int:
    names = list(RECIPES)
    if args.tests:
        # a test's save is the recipe of its scenario's name or of its start file's name (TC1 plays T1's save)
        wanted = {key for t in pick_tests(args.tests, None)
                  for key in (t.scenario.name, Path(t.scenario.state_path).name.removesuffix(".state"))}
        names = [n for n in names if n in wanted]
    from_runs = Path(args.from_runs).resolve()
    out_dir = Path(args.out).resolve() if args.out else BENCH_STATES
    status = 0
    for name in names:
        try:
            for line in build_one(name, RECIPES[name], from_runs, out_dir):
                print(line)
        except Exception as exc:  # one recipe failing does not stop the others
            print(f"{name}: FAILED: {type(exc).__name__}: {exc}")
            status = 1
    return status


# --------------------------------------------------------------------------------------


def _seed_list(text: str) -> list[int]:
    try:
        seeds = [int(x) for x in text.split(",") if x.strip()]
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a list of seed numbers: {text!r}") from None
    if not seeds or any(n < 1 for n in seeds) or len(set(seeds)) != len(seeds):
        raise argparse.ArgumentTypeError(f"seed numbers must be distinct and at least 1: {text!r}")
    return seeds


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bench.py", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list the tests")
    p = sub.add_parser("run", help="play tests for several seeds and configs")
    p.add_argument("configs", nargs="+")
    p.add_argument("--tests")
    p.add_argument("--group", choices=(*GROUPS, "all"))
    p.add_argument("--seeds", type=int, default=3)
    p.add_argument("--seed-list", type=_seed_list, help="bench seed numbers to play, e.g. 1,2 (instead of --seeds)")
    p.add_argument("--budget", type=int, help="turn budget for every test in this invocation (not a bench result)")
    p.add_argument("--runs-dir")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--watch", action="store_true", help="show the trials in the watch window (one window for the run)")
    p.add_argument("--watch-speed", type=float, help="game speed in the window (default 4; 0 as fast as possible)")
    p.add_argument("--watch-read-speed", type=float, help="reading pauses, characters a second (default 0: none)")
    p = sub.add_parser("report", help="one table of the finished bench trials")
    p.add_argument("runs_dir")
    p.add_argument("--since")
    p.add_argument("--md")
    p = sub.add_parser("build", help="rebuild the saves of states/bench/ from the real runs")
    p.add_argument("--tests")
    p.add_argument("--from-runs", default=str(ROOT / "runs"))
    p.add_argument("--out")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "list":
            return cmd_list(args)
        if args.cmd == "run":
            if args.seeds < 1:
                raise ValueError("--seeds must be at least 1")
            if args.budget is not None and args.budget < 1:
                raise ValueError("--budget must be at least 1")
            return cmd_run(args)
        if args.cmd == "report":
            return cmd_report(args)
        return cmd_build(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
