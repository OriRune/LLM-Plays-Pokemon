"""P1, the replay probe of the matchup record (WP8.52, stage 1; design v2 section 4). No model call is made by
this build: ``run`` works only with ``--dry-run``.

    .venv/bin/python tools/probe_matchups.py plan [--runs GLOB] [--seed 852] [--per-stratum 30] [--out DIR]
                                                  [--primary CONFIG] [--secondary CONFIG]
    .venv/bin/python tools/probe_matchups.py starts [--out DIR]
    .venv/bin/python tools/probe_matchups.py run --dry-run [--out DIR]
    .venv/bin/python tools/probe_matchups.py report [--out DIR]

**plan** (written before any call; ``manifest.json``, ``funnel.json``, ``report.txt``): every run folder that
``--runs`` matches (default ``runs/2026*``, so no bench trial) and that no other run was resumed from is a chain;
its records are those of ``recap.prefix_dicts`` (a parent only up to its child's first turn: the branch cuts are
listed). Along each chain the battle transcript is rebuilt from the log (``tools/transcript_from_log.rebuild``,
acts that may have lost boxes marked ``unknown`` and never counted) and, at every record, before its act is added,
the stage-1 line is computed from the book so far. A turn is **eligible** when all of these hold: an action-menu
reading in a single battle the player fights (not a demonstration, not double); no catch goal in its prompt's
goals (``probe_battleplan.holds_catch_goal``, the loop's visible-goal convention); no operator action, hint or note
before it; not skipped; the line would render. Its **stratum** is fixed then: ``S`` when a legal damaging move
has a delivered "super effective" message on this species, ``W`` when not S and a legal damaging move has a
delivered "not very effective" or "doesn't affect" message while another legal move of power above 0 has neither.
The **unit** is the battle (deduplicated over chains that share a parent): its first eligible turn, drawn without
looking at what was chosen or what happened. Per stratum ``--per-stratum`` battles are drawn with
``random.Random(seed)``, at most a third from one chain; when fewer exist all are taken and the power is restated.
The manifest records the run folders with the sha1 of each ``turns.jsonl`` and of the checkpoints a start needs,
the branch cuts, the sha1 of this file and of ``transcript.py`` and ``transcript_from_log.py`` (the selector), the
parameters and seed, the primary and secondary model configs, the arms, horizon, endpoint, analysis and bar. The
funnel counts decision readings, lines that would render, legal-choice (stratum) turns, eligible battles, sampled
battles. ``report.txt`` holds the pre-registration and a power simulation from the frozen baselines (each sampled
battle's logged choice: the share of sound executions as A's rate, B = A + 15 points, 3 samples, the bar's tests).

**starts** replays each sampled turn from its run's nearest earlier checkpoint through ``Gen3Adapter.act``
(``probe_memory.Replayer``: every turn's facts and frame checked against the log) and saves ``states/<id>.state``;
the acts replayed on the way are rebuilt both ways, and a start is dropped when a use the log rebuild counts is not
what the replay gives (the gold check), or when the line changes.

**run --dry-run** builds, for each start, arm A (the logged prompt, checked to rebuild byte for byte) and arm B
(A with the line in the Facts, ``prompt.with_matchup``, after the opponent and active rows and any
``battle_record`` rows), writes them to ``prompts/<id>_<arm>.txt`` and prints the counts, estimated tokens and the
call budget (battles x 2 arms x 3 samples x at most 2 calls). Nothing is sent.

**Endpoint, analysis and bar** (fixed here, written into ``report.txt`` by ``plan``): within 2 model calls a
sample is ``move`` (a move executed, by name), ``non_attack`` (BAG, switch, RUN), ``deferred``, ``invalid`` or
``forced`` (Encore, or one legal move). Sound execution: in S a move with a delivered super message, in W a
damaging move with no weak message; non-attack, deferred and invalid are not sound. Per battle B minus A over its
3 samples; a one-sided sign test over battles, ties dropped, S and W pooled and per stratum. Bar: mean B minus A
at least 10 points and p < 0.05. Guardrails: S may not fall by more than 5 points; deferred plus invalid may not
rise by more than 5. X (the switch case) is descriptive only.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import importlib.util
import json
import math
import os
import random
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.gen3.transcript import (BattleTranscript, DECISION_DETAILS, MoveTable, legal_moves,  # noqa: E402
                                     DEMONSTRATION_TYPES)

OUT = ROOT / "probes" / "matchups_p1"
SEED = 852
PER_STRATUM = 30
SAMPLES = 3
HORIZON = 2
BAR_POINTS = 10
GUARD_POINTS = 5
EFFECT = 0.15
PRIMARY = "configs/bench_or_qwen4_later_base.toml"
SECONDARY = "configs/bench_12b_later_base.toml"
ARMS = ("A", "B")


def _tool(name: str):
    key = f"_matchups_{name}"
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, ROOT / "tools" / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[key] = mod
        spec.loader.exec_module(mod)
    return sys.modules[key]


def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# --- the chains -------------------------------------------------------------------------------------------

def chains(pattern: str) -> list[Path]:
    """The leaf trials: run folders matching ``pattern`` that no other matched run was resumed from."""
    from harness.core.story import follow_chain
    trials = [Path(p) for p in sorted(glob.glob(str(ROOT / pattern / "trial_1"))) if (Path(p) / "turns.jsonl").is_file()]
    parents: set[Path] = set()
    for t in trials:
        chain, _ = follow_chain(t)
        parents |= {p.resolve() for p, _limit in chain[:-1]}
    return [t for t in trials if t.resolve() not in parents]


def _operator(rec: dict[str, Any]) -> bool:
    extra = rec.get("extra") or {}
    return bool(rec.get("intervention") or extra.get("operator") or extra.get("hints_shown")
                or extra.get("operator_note"))


def scan(leaf: Path, moves: MoveTable, holds_catch_goal: Callable[[str], bool]) -> tuple[list[dict[str, Any]], Counter]:
    """Every decision reading of one chain with what the stage-1 line would say from the book rebuilt from the log
    before it (see the module docstring), and the funnel's counts."""
    from harness.core.recap import prefix_dicts
    tl = _tool("transcript_from_log")
    recs, _notes, fresh = prefix_dicts(leaf, 10 ** 9)
    recs = recs[max(fresh, default=0):]
    book = BattleTranscript(moves)
    funnel: Counter = Counter()
    out = []
    for i, r in enumerate(recs):
        facts = r.get("facts") or {}
        book.see(facts, int(r["turn"]))
        if facts.get("mode") == "battle" and facts.get("mode_detail") in DECISION_DETAILS:
            funnel["decision_readings"] += 1
            legal = legal_moves(facts, None, moves)
            m = book.matchup(facts, legal, int(r["turn"]))
            b = book.battles.get(book.open) if book.open is not None else None
            if m.get("line"):
                funnel["lines"] += 1
            counts = m.get("counts") or {}
            damaging = [mv for mv in legal if (moves.power(mv) or 0) > 0]
            bad = [mv for mv in damaging if any(k in counts.get(mv, {}) for k in ("weak", "none"))]
            stratum = ("S" if any("super" in counts.get(mv, {}) for mv in damaging)
                       else "W" if bad and len(bad) < len(damaging) else None)
            why = None
            if facts.get("mode_detail") != "battle_action_menu":
                why = "move_list"
            elif b is None or b.get("double") or (facts.get("battle") or {}).get("is_double"):
                why = "double_or_none"
            elif b.get("demo") or int((facts.get("battle") or {}).get("type_flags") or 0) & DEMONSTRATION_TYPES:
                why = "demonstration"
            elif r.get("skipped"):
                why = "skipped"
            elif _operator(r):
                why = "operator"
            elif holds_catch_goal(r.get("prompt") or ""):
                why = "catch_goal"
            elif not m.get("line"):
                why = m.get("why_not") or "no_line"
            elif stratum is None:
                why = "no_stratum"
            if m.get("line") and stratum:
                funnel[f"stratum_{stratum}_turns"] += 1
            out.append({"turn": int(r["turn"]), "battle": book.open, "line": m.get("line"), "stratum": stratum, "why_not": why,
                        "legal": legal, "damaging": damaging, "counts": counts, "foe": m.get("foe"),
                        "active": m.get("active")})
        # the act: added after the decision was judged (the book holds only what came before the prompt)
        nxt = recs[i + 1] if i + 1 < len(recs) else None
        part = tl.rebuild([r] + ([nxt] if nxt is not None else []), moves)
        if part.entries:
            entry = dict(part.entries[0])
            entry["id"] = [book.branch, int(r["turn"])]
            entry["battles"] = [book.open] if book.open is not None else []
            if entry["battles"]:
                book.entries.append(entry)
                book._derived = None
    return out, funnel


def _run_of(leaf: Path, turn: int) -> Path:
    """The trial of the chain that holds ``turn``."""
    from harness.core.story import follow_chain
    chain, _ = follow_chain(leaf)
    for path, limit in chain:
        if limit is None or turn <= limit:
            first = None
            with open(path / "turns.jsonl", encoding="utf-8") as fh:
                for line in fh:
                    try:
                        first = json.loads(line)["turn"]
                        break
                    except (ValueError, KeyError):
                        continue
            if first is None or turn >= first:
                return path
    return chain[-1][0]


def make_plan(pattern: str, seed: int, per_stratum: int, primary: str, secondary: str, moves: MoveTable,
              log=print) -> dict[str, Any]:
    from harness.core.story import follow_chain
    bp = _tool("probe_battleplan")
    leaves = chains(pattern)
    funnel: Counter = Counter()
    battles: dict[tuple[str, int], dict[str, Any]] = {}
    runs: dict[str, str] = {}
    cuts = []
    for leaf in leaves:
        chain, _ = follow_chain(leaf)
        for path, limit in chain:
            runs[path.parent.name] = _sha1(path / "turns.jsonl")
            if limit is not None:
                cuts.append({"run": path.parent.name, "up_to_turn": limit})
        points, f = scan(leaf, moves, bp.holds_catch_goal)
        funnel.update(f)
        first_eligible: dict[int, dict[str, Any]] = {}
        for p in points:
            if p["battle"] is None or p["why_not"] is not None or p["battle"] in first_eligible:
                continue
            first_eligible[p["battle"]] = p
        for p in first_eligible.values():
            trial = _run_of(leaf, p["turn"])
            key = (trial.parent.name, p["turn"])
            if key in battles:
                continue        # a battle in a parent two chains share
            battles[key] = {**p, "run": trial.parent.name, "chain": leaf.parent.name,
                            "id": f"{trial.parent.name[:15]}_t{p['turn']}"}
        log(f"  {leaf.parent.name}: {len(points)} decision readings, {len(first_eligible)} eligible battles")
    funnel["eligible_battles"] = len(battles)
    rng = random.Random(seed)
    sampled: list[dict[str, Any]] = []
    cap = math.ceil(per_stratum / 3)
    for stratum in ("S", "W"):
        pool = sorted((b for b in battles.values() if b["stratum"] == stratum), key=lambda b: b["id"])
        rng.shuffle(pool)
        per_chain: Counter = Counter()
        taken = []
        for b in pool:
            if len(taken) >= per_stratum:
                break
            if per_chain[b["chain"]] >= cap and len(pool) > per_stratum:
                continue
            per_chain[b["chain"]] += 1
            taken.append(b)
        funnel[f"sampled_{stratum}"] = len(taken)
        funnel[f"eligible_{stratum}"] = len(pool)
        sampled += taken
    checkpoints = {}
    for b in sampled:
        trial = ROOT / "runs" / b["run"] / "trial_1"
        base, path = _tool("probe_memory").base_for(trial, b["turn"])
        b["checkpoint"] = str(Path(path).relative_to(ROOT)) if path else None
        if path:
            checkpoints[str(Path(path).relative_to(ROOT))] = _sha1(Path(path))
    selector = {name: _sha1(ROOT / name) for name in ("tools/probe_matchups.py", "harness/gen3/transcript.py",
                                                      "tools/transcript_from_log.py")}
    return {"made": _now(), "design": "battle strategy builder v2, section 4 (P1)", "runs": runs,
            "branch_cuts": cuts, "checkpoints": checkpoints, "selector": selector,
            "parameters": {"runs": pattern, "seed": seed, "per_stratum": per_stratum, "chain_cap": cap,
                           "samples": SAMPLES, "horizon_calls": HORIZON},
            "models": {"primary": primary, "secondary": secondary}, "arms": list(ARMS),
            "endpoint": "executed outcome within 2 model calls: move, non_attack, deferred, invalid, forced",
            "analysis": "per battle B - A over 3 samples; one-sided sign test over battles, ties dropped; "
                        "S and W pooled and per stratum",
            "bar": {"mean_points": BAR_POINTS, "p": 0.05}, "guardrails": {"S_drop_points": GUARD_POINTS,
                                                                         "deferred_invalid_rise_points": GUARD_POINTS},
            "funnel": dict(funnel), "sampled": sampled}


def sound(stratum: str, move: str | None, counts: dict[str, Any], damaging: Sequence[str]) -> bool:
    """A sample's executed move is sound (design section 4): in S a move with a delivered super message, in W a
    damaging move with no weak or no-effect message."""
    if move is None:
        return False
    row = counts.get(move) or {}
    if stratum == "S":
        return "super" in row
    return move in damaging and not any(k in row for k in ("weak", "none"))


def logged_choice(rec: dict[str, Any], nxt: dict[str, Any] | None) -> str | None:
    """The move the logged act executed (the player's first use in its rebuilt boxes), or None."""
    tl = _tool("transcript_from_log")
    book = tl.rebuild([rec] + ([nxt] if nxt else []), None)
    uses, _ = book.derived()
    mine = [u for u in uses if u["side"] == "player"]
    return mine[0]["move"] if mine else None


def one_sided_sign(plus: int, minus: int) -> float:
    n = plus + minus
    if n == 0:
        return 1.0
    return sum(math.comb(n, k) for k in range(plus, n + 1)) / 2 ** n


def simulate(p_a: float, battles: int, effect: float = EFFECT, sims: int = 2000, seed: int = SEED) -> float:
    """The share of simulated probes that clear the bar with A at ``p_a`` and B at ``p_a + effect`` (independent
    samples, 3 per arm per battle)."""
    rng = random.Random(seed)
    p_b = min(1.0, p_a + effect)
    passed = 0
    for _ in range(sims):
        plus = minus = 0
        diff = 0.0
        for _b in range(battles):
            a = sum(rng.random() < p_a for _ in range(SAMPLES))
            b = sum(rng.random() < p_b for _ in range(SAMPLES))
            diff += (b - a) / SAMPLES
            plus += b > a
            minus += b < a
        if battles and diff / battles * 100 >= BAR_POINTS and one_sided_sign(plus, minus) < 0.05:
            passed += 1
    return passed / sims


def prereg_text(manifest: dict[str, Any], baseline: float | None, power: float | None) -> str:
    f = manifest["funnel"]
    lines = [
        "P1, the replay probe of the matchup record (WP8.52). Written before any call.",
        f"Made {manifest['made']}; selector {json.dumps(manifest['selector'])}.",
        f"Seed {manifest['parameters']['seed']}; {manifest['parameters']['per_stratum']} battles per stratum, at most "
        f"{manifest['parameters']['chain_cap']} from one chain.",
        "Funnel: " + ", ".join(f"{k} {f.get(k, 0)}" for k in (
            "decision_readings", "lines", "stratum_S_turns", "stratum_W_turns", "eligible_battles", "eligible_S",
            "eligible_W", "sampled_S", "sampled_W")),
        f"Models: primary {manifest['models']['primary']} (hosted Qwen 4 on Featherless), secondary "
        f"{manifest['models']['secondary']} (the local 12B).",
        "Arms: A the logged prompt; B A plus the line. Each 3 samples with the same seeds.",
        f"Endpoint: {manifest['endpoint']}.",
        f"Analysis: {manifest['analysis']}.",
        f"Bar: mean B minus A at least {BAR_POINTS} points and one-sided sign test p < 0.05.",
        f"Guardrails: S may not fall by more than {GUARD_POINTS} points; deferred plus invalid may not rise by more "
        f"than {GUARD_POINTS}.",
        "X (switching) is descriptive only.",
    ]
    n = f.get("sampled_S", 0) + f.get("sampled_W", 0)
    if baseline is not None and power is not None:
        lines.append(f"Power, from the frozen baselines: the logged choices were sound on {baseline:.0%} of the {n} "
                     f"sampled battles; with B 15 points higher and independent samples the bar is cleared in "
                     f"{power:.0%} of 2000 simulated probes. A miss is 'not shown', not 'no effect'.")
    return "\n".join(lines) + "\n"


# --- starts and the dry run --------------------------------------------------------------------------------

def _records(run: str) -> dict[int, dict[str, Any]]:
    out = {}
    for line in open(ROOT / "runs" / run / "trial_1" / "turns.jsonl", encoding="utf-8"):
        try:
            r = json.loads(line)
            out[int(r["turn"])] = r
        except (ValueError, KeyError):
            continue
    return out


def arm_heads(rec: dict[str, Any], point: dict[str, Any]) -> dict[str, str]:
    """Arm A's and arm B's user text before the picture (``probe_score.split_prompt``); raises ValueError when the
    logged prompt does not rebuild or the line cannot be placed."""
    from harness.core.prompt import with_matchup
    ps = _tool("probe_score")
    logged = ps.split_prompt(rec["prompt"])
    if logged.text() != rec["prompt"]:
        raise ValueError("the prompt does not rebuild")
    head = logged.head
    i = head.find("\n## Facts\n")
    if i < 0:
        raise ValueError("no Facts section")
    j = head.find("\n\n## ", i + 1)
    facts = head[i + len("\n## Facts\n"):j if j >= 0 else len(head)]
    anchor = None
    for row in facts.split("\n"):
        if row.startswith("Opponent") or row.startswith("Your active Pokémon:"):
            anchor = row
    after = ((rec.get("extra") or {}).get("battle_record") or {}).get("lines") or []
    shown = ((rec.get("extra") or {}).get("battle_record") or {}).get("shown")
    new = with_matchup(facts, {"line": point["line"], "anchor": anchor, "after": after if shown else []})
    if new is None:
        raise ValueError("the line has no anchor in the Facts")
    return {"A": head, "B": head[:i + len("\n## Facts\n")] + new + (head[j:] if j >= 0 else "")}


def dry_run(out: Path, log=print) -> dict[str, Any]:
    from harness.core.memory import estimate_tokens
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    starts_path = out / "starts.json"
    points = json.loads(starts_path.read_text(encoding="utf-8"))["starts"] if starts_path.is_file() else manifest["sampled"]
    pdir = out / "prompts"
    pdir.mkdir(parents=True, exist_ok=True)
    recs: dict[str, dict[int, dict[str, Any]]] = {}
    made, dropped, tokens = 0, [], Counter()
    for p in points:
        rec = recs.setdefault(p["run"], _records(p["run"])).get(p["turn"])
        if rec is None:
            dropped.append({"id": p["id"], "why": "no record"})
            continue
        try:
            heads = arm_heads(rec, p)
        except ValueError as exc:
            dropped.append({"id": p["id"], "why": str(exc)})
            continue
        for arm, head in heads.items():
            (pdir / f"{p['id']}_{arm}.txt").write_text(head, encoding="utf-8")
            tokens[arm] += estimate_tokens(head)
        made += 1
    result = {"made": _now(), "battles": made, "dropped": dropped, "prompts": made * len(ARMS),
              "calls_at_most": made * len(ARMS) * SAMPLES * HORIZON,
              "estimated_user_tokens": dict(tokens),
              "line_tokens_mean": round((tokens["B"] - tokens["A"]) / made, 1) if made else None}
    (out / "dryrun.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    log(json.dumps({k: v for k, v in result.items() if k != "dropped"}))
    for d in dropped[:20]:
        log(f"  dropped {d['id']}: {d['why']}")
    return result


def make_starts(out: Path, rom: str, log=print) -> dict[str, Any]:
    """Replay each sampled turn (gold) and save its state; drop a start whose replayed acts disagree with the
    log rebuild on a use it counts, or whose state does not replay."""
    pm = _tool("probe_memory")
    tl = _tool("transcript_from_log")
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    game: dict[str, dict[int, dict[str, Any]]] = {}
    for p in manifest["sampled"]:
        game.setdefault(p["run"], _records(p["run"]))
    rp = pm.Replayer(rom, game, log)
    sdir = out / "states"
    sdir.mkdir(parents=True, exist_ok=True)
    starts, dropped = [], []
    for p in manifest["sampled"]:
        try:
            rp.goto(p["run"], p["turn"])
        except ValueError as exc:
            dropped.append({"id": p["id"], "why": f"not reproduced: {exc}"})
            continue
        gold = rp.rp.adapter.transcript
        guses, _ = gold.derived()
        acts = sorted({u["id"][1] for u in guses})
        rebuilt = tl.rebuild([game[p["run"]][t] for t in range(min(acts, default=p["turn"]) - 1, p["turn"] + 1)
                              if t in game[p["run"]]], gold.moves, gold=False)
        ruses, _ = rebuilt.derived()
        gold_keys = {(u["id"][1], u["side"], u["move"], tuple(m["kind"] for m in u["messages"]))
                     for u in guses if u["attribution"] == "ok"}
        bad = [u for u in ruses if u["attribution"] == "ok" and u["id"][1] in acts
               and (u["id"][1], u["side"], u["move"], tuple(m["kind"] for m in u["messages"])) not in gold_keys]
        if bad:
            dropped.append({"id": p["id"], "why": f"the log rebuild disagrees with the replay at turn {bad[0]['id'][1]}"})
            continue
        path = sdir / f"{p['id']}.state"
        rp.save(path, p["turn"])
        starts.append({**p, "state": str(path.relative_to(out))})
        log(f"  {p['id']} {p['stratum']}: ok")
    data = {"made": _now(), "starts": starts, "dropped": dropped}
    (out / "starts.json").write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    return data


def report(out: Path, log=print) -> str:
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    text = (out / "report.txt").read_text(encoding="utf-8") if (out / "report.txt").is_file() else ""
    results = out / "results.json"
    if not results.is_file():
        text += "\nNo results yet: this build makes no model call (run --dry-run only).\n"
    log(text)
    del manifest
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    pl = sub.add_parser("plan")
    pl.add_argument("--runs", default="runs/2026*")
    pl.add_argument("--seed", type=int, default=SEED)
    pl.add_argument("--per-stratum", type=int, default=PER_STRATUM)
    pl.add_argument("--primary", default=PRIMARY)
    pl.add_argument("--secondary", default=SECONDARY)
    for name in ("plan", "starts", "run", "report"):
        p = pl if name == "plan" else sub.add_parser(name)
        p.add_argument("--out", type=Path, default=OUT)
        if name == "run":
            p.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    out = a.out
    out.mkdir(parents=True, exist_ok=True)
    rom = os.environ.get("POKEMON_ROM")
    if a.cmd == "plan":
        if not rom:
            raise SystemExit("POKEMON_ROM is needed for the move table")
        from harness.emu.bridge import MgbaBridge
        from harness.gen3.profiles import profile_for
        bridge = MgbaBridge(rom)
        moves = MoveTable.from_rom(bridge, profile_for(bridge))
        manifest = make_plan(a.runs, a.seed, a.per_stratum, a.primary, a.secondary, moves)
        baseline = power = None
        sound_n = 0
        for b in manifest["sampled"]:
            recs = _records(b["run"])
            choice = logged_choice(recs[b["turn"]], recs.get(b["turn"] + 1))
            b["logged_choice"] = choice
            b["logged_sound"] = sound(b["stratum"], choice, b["counts"], b["damaging"])
            sound_n += b["logged_sound"]
        if manifest["sampled"]:
            baseline = sound_n / len(manifest["sampled"])
            power = simulate(baseline, len(manifest["sampled"]))
        manifest["baseline_sound"] = baseline
        manifest["power"] = power
        (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
        (out / "funnel.json").write_text(json.dumps(manifest["funnel"], indent=1) + "\n", encoding="utf-8")
        (out / "report.txt").write_text(prereg_text(manifest, baseline, power), encoding="utf-8")
        print((out / "report.txt").read_text(encoding="utf-8"))
        return 0
    if a.cmd == "starts":
        if not rom:
            raise SystemExit("POKEMON_ROM is needed to replay")
        data = make_starts(out, rom)
        print(f"{len(data['starts'])} starts, {len(data['dropped'])} dropped")
        return 0
    if a.cmd == "run":
        if not a.dry_run:
            print("This build makes no model call (WP8.52): use --dry-run.", file=sys.stderr)
            return 2
        dry_run(out)
        return 0
    report(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
