"""The continuation battery (WP5.11): logged moments played on for some turns under two or more arms, paired.

    .venv/bin/python tools/continue_bench.py dry-run --name aa1 --arm a=A.toml --arm b=A.toml --aa [--set all] [--samples 3]
    .venv/bin/python tools/continue_bench.py run     --name aa1 (the same flags)
    .venv/bin/python tools/continue_bench.py report  --name aa1 [--json FILE]

Every admitted point of ``tools/continue_points.json`` (see ``continue_from.py``) is taken up at its turn T, by each
arm, ``--samples`` times, for ``--window`` turns, and scored by ``continue_score``.

**An arm** is a TOML file with only what it sets: the ``[model]`` block that plays and the switches under test. It is
laid over the config the point's own run recorded, so a continuation keeps the help its game had. The turns before T
are replayed under the arm's switches too (what a switch keeps from turn to turn is then there at T); an arm whose
switches ask for other side calls in those turns leaves the log, and its jobs fail with that reason. What differs
between the arms is printed and kept; without ``--aa`` it must be exactly ``--expect-diff N`` keys, with ``--aa``
none. An A/A run gives the noise two equal arms show: read the report of a comparison beside one.

**The order** is drawn once (``bench_pairs.order_jobs``: points shuffled within each sample, arms in a balanced order
within each pair), frozen in ``plan.json`` at the first ``run``, and played one job at a time. ``attempts.jsonl`` takes a
row per attempt; a stopped run goes on with the same command. The commit, the arm files and the points file must be as
planned. Two failed attempts in a row stop the run (``--ack-audit NOTE`` goes on).

Everything is written under ``runs/bench/cont/NAME``: the continuations as ordinary run folders in ``runs/``, with
``ram.jsonl`` in the trial. The turns before T there are the replayed log: only turns from T on are the arm's. Each
arm, point and sample draws its own seeds, so two equal arms are two independent draws. Servers are neither started
nor stopped here.

**The report** gives each arm's counts with Wilson intervals, each start's counts, the paired differences against the
first arm with an exact sign test (over starts, the independent unit, and over pairs), a bootstrap interval over
starts, and how often the text under test was shown (``--shown REGEX``, matched against the prompts from T on).
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import re
import sys
import time
import tomllib
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

ROOT = Path(__file__).resolve().parent.parent
for _p in (str(ROOT), str(ROOT / "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bench_pairs as bp  # noqa: E402
import continue_from as cf  # noqa: E402
import continue_score as cs  # noqa: E402
import probe_dp_replay as dp  # noqa: E402

CONT = ROOT / "runs" / "bench" / "cont"
PLAN = "plan.json"
STAGE = "cont"
YES_NO = ("productive", "quick_return", "any_return", "next_floor_reached", "crossed_any")
NUMBERS = ("pushes", "battle_turns", "skipped", "white_outs", "shown_turns")


class BenchError(bp.PairsError):
    """A refusal: the message says what to do."""


def load_points(path: Path, sets: Sequence[str] | None = None, ids: Sequence[str] | None = None) -> list[dict[str, Any]]:
    """The admitted points of the sets (all sets of ``continue_score.SETS`` by default), or those named."""
    points = json.loads(Path(path).read_text(encoding="utf-8"))["points"]
    if ids:
        known = {p["id"]: p for p in points}
        missing = [i for i in ids if i not in known]
        if missing:
            raise BenchError(f"no such point: {', '.join(missing)}")
        points = [known[i] for i in ids]
    else:
        points = [p for p in points if p["set"] in (sets or cs.SETS)]
    out = [p for p in points if p["admitted"]]
    if not out:
        raise BenchError("no admitted point is left to play")
    return out


def load_arm(path: Path) -> dict[str, Any]:
    """``section.key`` -> value of an arm file."""
    with open(path, "rb") as fh:
        data = tomllib.load(fh)
    flat = {}
    for section, values in data.items():
        if not isinstance(values, dict):
            raise BenchError(f"{path}: {section} stands outside a section")
        for k, v in values.items():
            flat[f"{section}.{k}"] = v
    fixed = [k for k in flat if k.startswith("run.") or k == "help.preset"]
    if fixed:
        raise BenchError(f"{path}: {', '.join(fixed)} cannot be an arm's: the run settings and the preset are the source's")
    if "model.name" not in flat:
        raise BenchError(f"{path}: an arm names the model that plays ([model] name, base_url, ...)")
    return flat


def arm_config(point: Mapping[str, Any], arm: Mapping[str, Any], runs_dir: Path, rom: str | None = None):
    """The config ``point`` is continued with under ``arm``. The model block is the arm's alone, with the defaults for
    what it leaves out: nothing of the source's model or server comes along."""
    from harness.core.config import ModelConfig, apply_overrides
    source = dp.load_run_config(ROOT / point["trial"])
    model = {k.split(".", 1)[1]: v for k, v in arm.items() if k.startswith("model.")}
    config = cf.dataclasses.replace(source, model=ModelConfig(**model))
    rest = {k: v for k, v in arm.items() if not k.startswith("model.")}
    return cf.continuation_config(apply_overrides(config, rest) if rest else config, dp.default_rom(rom), runs_dir)


def live_seed(plan_seed: int, job: Mapping[str, Any]) -> Callable[[int, int], int]:
    """A seed per call of a job: another one for every arm, point and sample."""
    def seed(turn: int, own: int) -> int:
        text = f"{plan_seed}/{job['id']}/{turn}/{own}"
        return int.from_bytes(hashlib.sha256(text.encode()).digest()[:4], "big") % 2 ** 31
    return seed


# --------------------------------------------------------------------------------------
# The plan
# --------------------------------------------------------------------------------------


def logged_calls(point: Mapping[str, Any], window: int) -> dict[str, int]:
    """The calls the log holds over the same turns: an estimate of what one continuation makes."""
    turns = cf.read_turns(ROOT / point["trial"], point["turn"], point["turn"] + window - 1)
    play = sum(1 + len(r.get("attempts") or []) for r in turns.values())
    return {"turns": len(turns), "play": play, "side": sum(len(cf.side_calls(r)) for r in turns.values())}


def make_plan(*, name: str, arms: Sequence[tuple[str, Path]], points_file: Path, points: Sequence[Mapping[str, Any]],
              samples: int, window: int, seed: int, aa: bool, expect_diff: int | None, shown: str | None,
              rom: str | None = None) -> dict[str, Any]:
    if len(arms) < 2 or len({a for a, _ in arms}) != len(arms):
        raise BenchError("give at least two arms, each with its own name")
    flat: dict[str, list[dict[str, Any]]] = {}
    for p in points:
        for a, path in arms:
            config = arm_config(p, load_arm(path), CONT / name / "runs", rom)
            back = p["turn"] - 1 - p["start"]["turn"]
            if p["start"]["how"] == "replayed" and back < cf.lead_for(config):
                raise BenchError(f"{a} shows up to {cf.lead_for(config) - cf.LEAD_SPARE} earlier turns, but {p['id']} "
                                 f"replays only {back}")
            flat.setdefault(a, []).append(bp.flatten_config(config))
    first = arms[0][0]
    diff = {a: sorted({k for x, y in zip(flat[first], flat[a]) for k in bp.config_diff(x, y)}) for a, _ in arms[1:]}
    for a, keys in diff.items():
        if aa and keys:
            raise BenchError(f"--aa, but {first} and {a} differ in: {', '.join(keys)}")
        if not aa and expect_diff is None:
            raise BenchError(f"{first} and {a} differ in {len(keys)} keys ({', '.join(keys) or 'none'}): say so with "
                             "--expect-diff N, or --aa for the same config twice")
        if not aa and len(keys) != expect_diff:
            raise BenchError(f"{first} and {a} differ in {len(keys)} keys, not {expect_diff}: {', '.join(keys) or 'none'}")
    if shown:
        re.compile(shown)
    git = bp.git_state()
    return {
        "name": name, "at": bp.now_iso(), "stage": STAGE, "commit": git.get("commit"), "dirty": git.get("dirty"),
        "aa": aa, "diff": diff, "window": window, "samples": samples, "seed": seed, "shown": shown,
        "arms": {a: {"config": bp.rel(p), "sha1": bp.sha1_file(p), "sets": load_arm(p)} for a, p in arms},
        "points_file": bp.rel(points_file), "points_sha1": bp.sha1_file(points_file),
        "points": {p["id"]: dict(p) for p in points},
        "logged_calls": {p["id"]: logged_calls(p, window) for p in points},
        "jobs": bp.order_jobs(STAGE, [p["id"] for p in points], range(1, samples + 1), [a for a, _ in arms], seed),
    }


def describe(plan: Mapping[str, Any], ledger: Sequence[Mapping[str, Any]] = ()) -> str:
    states = bp.job_states(plan, ledger)
    todo = [j for j in plan["jobs"] if states[j["id"]].status == "todo"]
    per = plan["samples"] * len(plan["arms"])
    calls = plan["logged_calls"]
    side = sum(calls[j["test"]]["side"] for j in todo)
    again = sum(calls[j["test"]]["play"] - calls[j["test"]]["turns"] for j in todo)
    sets: dict[str, int] = {}
    for p in plan["points"].values():
        sets[p["set"]] = sets.get(p["set"], 0) + 1
    lines = [f"{plan['name']}: {len(plan['points'])} points ({', '.join(f'{k} {n}' for k, n in sorted(sets.items()))}) x "
             f"{len(plan['arms'])} arms x {plan['samples']} samples = {len(plan['jobs'])} continuations of "
             f"{plan['window']} turns; {per} per point",
             "arms: " + "; ".join(f"{a} = {v['config']} ({v['sets'].get('model.name')})" for a, v in plan["arms"].items())]
    lines += [f"{a} differs from the first arm in: {', '.join(keys) or 'nothing (A/A)'}" for a, keys in plan["diff"].items()]
    lines.append(f"to play: {len(todo)} continuations, {len(todo) * plan['window']} play calls; with side calls and "
                 f"retries at the rate of the logs about {side + again} more "
                 f"({len(todo) * plan['window'] + side + again} in all). The turns before T are replayed: no call.")
    lines.append("order (frozen): " + ", ".join(j["id"].split("/", 1)[1] for j in plan["jobs"][:8])
                 + (" ..." if len(plan["jobs"]) > 8 else ""))
    return "\n".join(lines)


def check_plan(plan: Mapping[str, Any], *, git: Mapping[str, Any] | None = None, allow_dirty: bool = False) -> None:
    g = git if git is not None else bp.git_state()
    if g.get("commit") != plan["commit"]:
        raise BenchError(f"the code is on commit {str(g.get('commit'))[:10]}, the plan on {str(plan['commit'])[:10]}")
    if g.get("dirty") and not plan.get("dirty") and not allow_dirty:
        raise BenchError("the working tree has uncommitted changes since the plan was made")
    for path, sha in [(plan["points_file"], plan["points_sha1"])] + [(a["config"], a["sha1"]) for a in plan["arms"].values()]:
        if bp.sha1_file(bp.under(ROOT, path)) != sha:
            raise BenchError(f"{path} is not as it was planned")


# --------------------------------------------------------------------------------------
# Playing
# --------------------------------------------------------------------------------------


def play_job(plan: Mapping[str, Any], job: Mapping[str, Any], root: Path, *, live: Any = None, factory: Any = None,
             stop: Callable[[], bool] = lambda: False, rom: str | None = None) -> dict[str, Any]:
    """One continuation, scored: the ledger's fields for it. ``live`` and ``factory`` stand in for tests."""
    from harness.core.model_client import ModelClient
    point = plan["points"][job["test"]]
    config = arm_config(point, plan["arms"][job["arm"]]["sets"], root / "runs", rom)
    (root / "runs").mkdir(parents=True, exist_ok=True)
    start = cf.Start(ROOT / point["trial"] / point["start"]["checkpoint"], point["start"]["turn"], point["start"]["how"])
    tags = {"exp": plan["name"], "arm": job["arm"], "point": job["test"], "sample": job["seed_n"], "job": job["id"]}
    began = time.monotonic()
    played = cf.play_from(ROOT / point["trial"], point["turn"], config, window=plan["window"], start=start,
                          live=live if live is not None else ModelClient(config.model),
                          live_seed=live_seed(plan["seed"], job), factory=factory, tags=tags, should_stop=stop)
    row: dict[str, Any] = {"run": bp.rel(played.trial.parent) if played.trial else None, "end_reason": played.end_reason,
                           "live_calls": len(played.live_calls), "seconds": round(time.monotonic() - began, 1)}
    if played.diverged:
        return {**row, "outcome": "failed", "end_reason": "diverged", "error": played.diverged}
    if played.end_reason not in bp.FINISHED:
        return {**row, "outcome": "interrupted" if stop() else "failed"}
    score = cs.score_trial(played.trial, point["set"], point["turn"], plan["window"])
    if plan.get("shown"):
        turns = cf.read_turns(played.trial, point["turn"], point["turn"] + plan["window"] - 1)
        score["shown_turns"] = sum(bool(re.search(plan["shown"], r["prompt"])) for r in turns.values())
    return {**row, "outcome": "finished", "score": score}


def run(root: Path, plan: dict[str, Any], *, play: Callable[..., dict[str, Any]] = play_job,
        health: Callable[[Any], dict[str, Any]] = bp.default_health, stop: Callable[[], bool] = lambda: False,
        sleep: Callable[[float], None] = time.sleep, say: Callable[[str], None] = print, max_jobs: int | None = None,
        ack_audit: str | None = None) -> int:
    """Play what is left. 0 done (or ``max_jobs``), 3 stopped for an audit, 5 the server did not answer, 130
    interrupted."""
    root.mkdir(parents=True, exist_ok=True)
    with open(root / "lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise BenchError(f"{root}: another driver is playing it") from None
        if ack_audit:
            bp.append_ledger(root, {"kind": "note", "at": bp.now_iso(), "audit_ack": True, "text": ack_audit})
        for n, job in enumerate(j for j in plan["jobs"]
                                if bp.job_states(plan, bp.read_ledger(root))[j["id"]].status == "todo"):
            if stop():
                return 130
            if max_jobs is not None and n >= max_jobs:
                return 0
            if bp.trailing_failures(bp.read_ledger(root)) >= bp.AUDIT_AFTER:
                say("two attempts failed in a row: read the ledger, then go on with --ack-audit NOTE")
                return 3
            config = arm_config(plan["points"][job["test"]], plan["arms"][job["arm"]]["sets"], root / "runs")
            ok, seen, _ = bp.wait_healthy(health, config, sleep=sleep)
            if not ok:
                say(f"the model server does not answer: {seen.get('error')}")
                return 5
            say(f"{job['id']} ...")
            started = bp.now_iso()
            try:
                row = play(plan, job, root, stop=stop)
            except Exception as exc:  # noqa: BLE001 - one attempt's failure is a ledger row
                row = {"outcome": "failed", "end_reason": "error", "error": f"{type(exc).__name__}: {exc}"}
            bp.append_ledger(root, {"kind": "attempt", "stage": STAGE, "job": job["id"], "pair": job["pair"],
                                    "test": job["test"], "seed_n": job["seed_n"], "arm": job["arm"], "started": started,
                                    "ended": bp.now_iso(), **row})
            s = row.get("score")
            say(f"  {row['end_reason']}" + (f": {row['error']}" if row.get("error") else "")
                + (f": productive {s['productive']} {s['first_productive']}, first return {s['first_return']}" if s else ""))
            if stop():
                return 130
    return 0


# --------------------------------------------------------------------------------------
# The report
# --------------------------------------------------------------------------------------


def measures(score: Mapping[str, Any]) -> dict[str, float]:
    s = dict(score)
    return {"productive": s["productive"], "quick_return": s["quick_return"], "any_return": s["first_return"] is not None,
            "next_floor_reached": s["next_floor"] > 0, "crossed_any": s["crossings"] > 0,
            **{k: s.get(k, 0) for k in NUMBERS}}


def analyse(plan: Mapping[str, Any], ledger: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Everything the report says, for each set of points (its controls apart) and from finished jobs only."""
    got: dict[tuple[str, int, str], dict[str, float]] = {}
    for jid, st in bp.job_states(plan, ledger).items():
        if st.finished:
            got[(st.job["test"], st.job["seed_n"], st.job["arm"])] = measures(st.finished[0]["score"])
    arms = list(plan["arms"])
    out: dict[str, Any] = {"jobs": len(plan["jobs"]), "finished": len(got), "sets": {}}
    def group(p: Mapping[str, Any]) -> str:
        return p["set"] + (" (controls)" if p.get("control") else "")

    for set_name in sorted({group(p) for p in plan["points"].values()}):
        points = [i for i, p in plan["points"].items() if group(p) == set_name]
        per_arm, per_start, paired = {}, {}, {}
        for a in arms:
            rows = [m for (t, _, arm), m in got.items() if arm == a and t in points]
            per_arm[a] = {"n": len(rows),
                          **{k: {"k": sum(r[k] for r in rows), "wilson": bp.wilson(sum(r[k] for r in rows), len(rows))}
                             for k in YES_NO},
                          **{k: dp.mean([r[k] for r in rows]) for k in NUMBERS}}
        for t in points:
            per_start[t] = {a: {k: [got[key][k] for key in sorted(got) if key[0] == t and key[2] == a] for k in YES_NO}
                            for a in arms}
        for a in arms[1:]:
            paired[a] = {}
            for k in YES_NO:
                pairs = [(t, got[(t, n, a)][k] - got[(t, n, arms[0])][k]) for t in points
                         for n in range(1, plan["samples"] + 1) if (t, n, a) in got and (t, n, arms[0]) in got]
                by_start = [dp.mean([d for u, d in pairs if u == t]) for t in dict.fromkeys(u for u, _ in pairs)]
                paired[a][k] = {"pairs": dp.sign_counts([d for _, d in pairs]), "starts": dp.sign_counts(by_start),
                                "mean": dp.mean(by_start), "interval": dp.paired_interval(by_start, seed=plan["seed"])}
        out["sets"][set_name] = {"points": len(points), "arms": per_arm, "starts": per_start, "paired": paired}
    return out


def format_report(plan: Mapping[str, Any], a: Mapping[str, Any]) -> str:
    first = next(iter(plan["arms"]))
    lines = [f"# {plan['name']}" + (" (A/A: what follows is noise)" if plan["aa"] else ""),
             f"{a['finished']} of {a['jobs']} continuations finished, {plan['window']} turns each"]
    for arm, keys in plan["diff"].items():
        lines.append(f"{arm} against {first}: {', '.join(keys) or 'the same config'}")
    for name, s in a["sets"].items():
        lines += ["", f"## {name}: {s['points']} starts", "", "| arm | n | " + " | ".join(YES_NO + NUMBERS) + " |",
                  "|" + " --- |" * (2 + len(YES_NO) + len(NUMBERS))]
        for arm, v in s["arms"].items():
            cells = [f"{v[k]['k']}/{v['n']} ({v[k]['wilson'][0]:.0%} to {v[k]['wilson'][1]:.0%})" for k in YES_NO]
            cells += ["-" if v[k] is None else f"{v[k]:.1f}" for k in NUMBERS]
            lines.append(f"| {arm} | {v['n']} | " + " | ".join(cells) + " |")
        for arm, p in s["paired"].items():
            lines += ["", f"{arm} minus {first}, paired:"]
            for k, v in p.items():
                if v["mean"] is None:
                    continue
                lo, hi = v["interval"]
                lines.append(f"- {k}: {v['mean']:+.2f} ({lo:+.2f} to {hi:+.2f} over starts); starts +{v['starts']['plus']}/"
                             f"-{v['starts']['minus']}, p {v['starts']['p']:.3f}; pairs +{v['pairs']['plus']}/"
                             f"-{v['pairs']['minus']}, p {v['pairs']['p']:.3f}")
        lines += ["", "| start | " + " | ".join(f"{arm} productive, quick return" for arm in s["arms"]) + " |",
                  "|" + " --- |" * (1 + len(s["arms"]))]
        for t, by_arm in s["starts"].items():
            lines.append(f"| {t} | " + " | ".join(
                f"{sum(v['productive'])}/{len(v['productive'])}, {sum(v['quick_return'])}/{len(v['quick_return'])}"
                for v in by_arm.values()) + " |")
    if not plan.get("shown"):
        lines += ["", "shown_turns: no text was named with --shown, so exposure was not counted."]
    return "\n".join(lines)


def _arm(text: str) -> tuple[str, Path]:
    name, eq, path = text.partition("=")
    if not eq or not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise argparse.ArgumentTypeError(f"{text!r}: NAME=FILE.toml")
    return name, Path(path).resolve()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    for cmd in ("run", "dry-run"):
        c = sub.add_parser(cmd)
        c.add_argument("--arm", dest="arms", type=_arm, action="append", default=[], help="NAME=FILE.toml; the first is the base")
        c.add_argument("--aa", action="store_true", help="the same config twice")
        c.add_argument("--expect-diff", type=int)
        c.add_argument("--set", dest="set_name", choices=[*cs.SETS, "all"], default="all")
        c.add_argument("--points", help="point ids, comma separated (instead of --set)")
        c.add_argument("--points-file", type=Path, default=cf.POINTS)
        c.add_argument("--samples", type=int, default=3)
        c.add_argument("--window", type=int, default=cs.WINDOW)
        c.add_argument("--seed", type=int, default=20261212)
        c.add_argument("--shown", help="a regular expression that finds the text under test in a prompt")
        c.add_argument("--rom")
        if cmd == "run":
            c.add_argument("--max-jobs", type=int)
            c.add_argument("--ack-audit")
            c.add_argument("--allow-dirty", action="store_true")
    r = sub.add_parser("report")
    r.add_argument("--json", type=Path)
    for c in sub.choices.values():
        c.add_argument("--name", required=True)
        c.add_argument("--root", type=Path, default=CONT, help=argparse.SUPPRESS)
    a = p.parse_args(argv)
    root = a.root / a.name
    frozen = json.loads((root / PLAN).read_text(encoding="utf-8")) if (root / PLAN).is_file() else None
    try:
        if a.command == "report":
            if frozen is None:
                raise BenchError(f"{root} holds no plan")
            result = analyse(frozen, bp.read_ledger(root))
            print(format_report(frozen, result))
            if a.json:
                a.json.write_text(bp.json_text(result), encoding="utf-8")
            return 0
        plan = frozen
        if plan is None or a.arms:
            points = load_points(a.points_file, None if a.set_name == "all" else [a.set_name],
                                 a.points.split(",") if a.points else None)
            asked = make_plan(name=a.name, arms=a.arms, points_file=a.points_file.resolve(), points=points,
                              samples=a.samples, window=a.window, seed=a.seed, aa=a.aa, expect_diff=a.expect_diff,
                              shown=a.shown, rom=a.rom)
            if plan is not None and any(plan[k] != asked[k] for k in ("arms", "jobs", "window", "points", "shown", "aa")):
                raise BenchError(f"{root} was planned otherwise: take another --name, or leave the flags out to go on")
            plan = plan or asked
        print(describe(plan, bp.read_ledger(root)))
        if a.command == "dry-run":
            return 0
        check_plan(plan, allow_dirty=a.allow_dirty)
        if frozen is None:
            root.mkdir(parents=True, exist_ok=True)
            bp.atomic_write(root / PLAN, bp.json_text(plan))
        from harness.__main__ import _StopFlag
        stop = _StopFlag()
        with stop:
            return run(root, plan, stop=stop, max_jobs=a.max_jobs, ack_audit=a.ack_audit)
    except (bp.PairsError, cf.Diverged) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
