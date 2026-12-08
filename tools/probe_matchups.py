"""P1, the replay probe of the matchup record (WP8.52, stage 1; design v2 section 4).

    .venv/bin/python tools/probe_matchups.py plan [--runs GLOB] [--before 20261207-190000] [--seed 852]
                                                  [--per-stratum 30] [--out DIR] [--primary CONFIG] [--secondary CONFIG]
    .venv/bin/python tools/probe_matchups.py starts [--out DIR]
    .venv/bin/python tools/probe_matchups.py run --dry-run [--out DIR]
    .venv/bin/python tools/probe_matchups.py run --config CONFIG [--resume] [--samples 3] [--cap 1.0] [--out DIR]
    .venv/bin/python tools/probe_matchups.py report [--out DIR]

**plan** (written before any call; ``manifest.json``, ``funnel.json``, ``report.txt``): every run folder that
``--runs`` matches (default ``runs/2026*``, so no bench trial), named before ``--before`` (default
``BEFORE``: the runs of the evening of Dec 7, 2026 are left out) and that no other such run was resumed from is a
chain;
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

**run --config CONFIG** sends them with CONFIG's model block (any backend ``ModelClient`` takes: a hosted config
with its key in the environment, local Strata or llama.cpp). Each (start, arm, sample) has the seed
``call_seed(run.base_seed + SEED_OFFSET, turn, k)``, the same in both arms; thinking as the start's run had it on
that turn (``probe_skillcue.thinking_for``). The reply is parsed under the start's run switches and played from the
start's state through ``Gen3Adapter.act`` (``probe_score.Replay`` with the run's ``auto_advance_text`` and
``walk_around``). When the act committed nothing and ended on a battle menu, a second call is made in the same arm
(``HORIZON``): the first prompt with its Facts, Text shown, Dialog and Result read again from the game and a new
picture; history and memory as in the first; arm B keeps the start's frozen line while the same Pokémon faces the
same foe. ``results.json`` (every prompt, raw reply, thinking, seed, tokens, latency, cost, the actions played and
the outcome) is rewritten after each sample; ``--resume`` goes on from it (failed samples are sent again); the run
stops before the logged cost passes ``--cap``. **report** writes ``results_report.txt``: the five outcomes per arm,
the battle-level analysis pooled and per stratum, the guardrails and the bar.

**Endpoint, analysis and bar** (fixed here, written into ``report.txt`` by ``plan``): within 2 model calls a
sample is ``move`` (a move committed, by name, also one the game then kept from use), ``non_attack`` (BAG,
switch, RUN), ``deferred``, ``invalid`` or ``forced`` (Encore, or one legal move). Sound execution: in S a move with a delivered super message, in W a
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
import re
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
BEFORE = "20261207-190000"
"""Runs named at or after this are left out of the corpus (the coordinator's pin of Dec 7, 2026: the evening's
runs were still going when P1 was planned)."""
SEED_OFFSET = 852
"""The sampling seeds are ``call_seed(run.base_seed + SEED_OFFSET, turn, k)``, the same in both arms."""
COST_PER_CALL = 0.0003
MAX_CONSECUTIVE_ERRORS = 5
MENU_DETAILS = frozenset({"battle_action_menu", "battle_move_menu", "bag", "bag_submenu", "party_menu",
                          "party_submenu", "battle_yes_no"})
"""Screens an act may end on in a battle with nothing committed yet: one more call is taken there."""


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

def chains(pattern: str, before: str | None = BEFORE) -> list[Path]:
    """The leaf trials: run folders matching ``pattern``, named (by their timestamp) before ``before``, that no
    other such run was resumed from. Bench folders (``runs/bench/``) never match ``runs/2026*``."""
    from harness.core.story import follow_chain
    trials = [Path(p) for p in sorted(glob.glob(str(ROOT / pattern / "trial_1"))) if (Path(p) / "turns.jsonl").is_file()
              and (before is None or Path(p).parent.name[:15] < before)]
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
              log=print, before: str | None = BEFORE) -> dict[str, Any]:
    from harness.core.story import follow_chain
    bp = _tool("probe_battleplan")
    leaves = chains(pattern, before)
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
            "parameters": {"runs": pattern, "before": before, "seed": seed, "per_stratum": per_stratum, "chain_cap": cap,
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
        # the replay's book counts acts on the adapter's clock: one act a turn since its checkpoint, the last one the
        # turn before this start, so a use's turn is its act plus a fixed offset (the log rebuild counts turns)
        offset = p["turn"] - 1 - rp.rp.adapter.events.acts
        guses = [{**u, "id": [u["id"][0], u["id"][1] + offset, *u["id"][2:]]} for u in gold.derived()[0]
                 if u["id"][0] == gold.branch]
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


# --- the run: calls, played replies, the five outcomes ---------------------------------------------------

def _logged(rec: dict[str, Any]):
    return _tool("probe_score").split_prompt(rec["prompt"])


def _replace_section(text: str, title: str, body: str | None, before: str | None = None) -> str:
    """``text`` with the body of section ``## title`` replaced (removed when ``body`` is None); a section that is
    not there is put before ``## before`` when given."""
    marker = f"## {title}\n"
    i = text.find(marker) if text.startswith(marker) else text.find("\n\n" + marker)
    if i >= 0:
        start = i if text.startswith(marker) and i == 0 else i + 2
        j = text.find("\n\n## ", start + len(marker))
        end = len(text) if j < 0 else j
        if body is None:
            return text[:i] + text[end:] if i > 0 else text[end + 2:]
        return text[:start] + marker + body + text[end:]
    if body is None or before is None:
        return text
    k = text.find("\n\n## " + before + "\n")
    if k < 0:
        return text
    return text[:k + 2] + marker + body + "\n\n" + text[k + 2:]


def follow_up(logged, head: str, obs, result, point: dict[str, Any], arm: str) -> tuple[str, str | None]:
    """The second call's user texts (before and after the picture) in the same arm: the first prompt with the
    sections the act changed read again from the game (Facts, Text shown during your last action, Dialog, Result
    of your last action). The history, memory and notes stay as the first prompt had them. Arm B keeps the line
    frozen at the start, shown only while the same active Pokémon faces the same foe."""
    from harness.core.prompt import with_matchup
    facts = obs.facts_text or "(none)"
    if arm == "B":
        anchor = None
        for row in facts.split("\n"):
            if row.startswith("Opponent") or row.startswith("Your active Pokémon:"):
                anchor = row
        same = (obs.facts.get("mode") == "battle" and point.get("foe") and point.get("active")
                and f"Opponent" in facts and f": {point['foe']} " in facts
                and f"Your active Pokémon: {point['active']} " in facts)
        if same:
            facts = with_matchup(facts, {"line": point["line"], "anchor": anchor}) or facts
    seen = "\n\n".join(t.strip() for t in result.seen_text if t and t.strip()) or None
    new = _replace_section(head, "Facts", facts)
    new = _replace_section(new, "Text shown during your last action", seen, before="Dialog")
    new = _replace_section(new, "Dialog", (obs.dialog_text or "").strip() or "(none)")
    tail = logged.tail
    if tail is not None:
        tail = _replace_section(tail, "Result of your last action", (result.feedback or "").strip() or "(none)")
    return new, tail


def _messages(system: str, head: str, tail: str | None, png: bytes | None) -> list[dict[str, Any]]:
    import base64
    if png is not None:
        url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
        content: list[dict[str, Any]] = [{"type": "text", "text": head}, {"type": "image_url", "image_url": {"url": url}}]
        if tail:
            content.append({"type": "text", "text": tail})
    else:
        content = [{"type": "text", "text": "\n\n".join(t for t in (head, tail) if t)}]
    return [{"role": "system", "content": system}, {"role": "user", "content": content}]


def classify(act_result, legal: Sequence[str], bag_before: int, bag_after: int, outcome_after: str | None,
             detail_after: str | None, mode_after: str | None) -> tuple[str, str | None]:
    """(outcome, move) of one played reply: ``move`` (a move of the player's committed, by name: used, or chosen and
    kept from use by confusion, paralysis, sleep and the like), ``forced`` (one
    legal move, or under Encore), ``non_attack`` (an item used, a switch, a run), ``deferred`` (nothing committed
    yet: the act ended on a battle menu, or elsewhere with nothing done), never ``invalid`` (that is decided
    before the act)."""
    tr = (act_result.details or {}).get("transcript") or {}
    mine = [u for u in tr.get("uses") or () if u.get("side") == "player"]
    if mine:
        return ("forced" if len(legal) <= 1 else "move"), mine[0]["move"]
    fb = act_result.feedback or ""
    # a move chosen that the game did not let the Pokémon use (confusion, paralysis, sleep: WP2.21's words) is a
    # committed choice all the same: the result line names it ("chose TACKLE, but WARTORTLE hurt itself ...")
    for m in re.finditer(r"\bchose ([A-Z0-9][A-Z0-9 .'\-]*[A-Z0-9])", fb):
        if m.group(1) in legal:
            return ("forced" if len(legal) <= 1 else "move"), m.group(1)
    if (bag_after < bag_before or "in place of" in fb or "chose RUN" in fb or "got away" in fb
            or outcome_after in ("ran", "player ran", "caught")):
        return "non_attack", None
    return "deferred", None


def _bag_total(facts: dict[str, Any]) -> int:
    total = 0
    for pocket in ((facts.get("snapshot") or {}).get("bag") or {}).values():
        for it in pocket or ():
            total += int(it.get("quantity") or 0)
    return total


class Runner:
    """The calls of ``run``: every (start, arm, sample), up to ``HORIZON`` calls each, played from the start's
    state; ``results.json`` is rewritten after every sample, so ``--resume`` goes on where it stopped."""

    def __init__(self, config, config_path: Path, out: Path, *, samples: int, resume: bool, rom: str,
                 log: Callable[[str], None] = print):
        self.config, self.config_path, self.out, self.log, self.rom = config, Path(config_path), Path(out), log, rom
        self.path = self.out / "results.json"
        starts = json.loads((self.out / "starts.json").read_text(encoding="utf-8"))["starts"]
        self.starts = {s["id"]: s for s in starts}
        if resume:
            if not self.path.is_file():
                raise FileNotFoundError(f"{self.path}: nothing to resume")
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
            for key, want in (("model", config.model.name), ("base_url", config.model.base_url)):
                if self.data.get(key) != want:
                    raise ValueError(f"{self.path} was made with {key} {self.data.get(key)!r}, CONFIG has {want!r}")
            self.data["items"] = [i for i in self.data["items"] if not i.get("error")]
        else:
            if self.path.exists():
                raise FileExistsError(f"{self.path} exists: pass --resume to go on with it")
            self.data = {"made": _now(), "config": str(config_path), "config_sha1": _sha1(self.config_path),
                         "model": config.model.name, "base_url": config.model.base_url,
                         "provider": list(getattr(config.model, "provider", []) or []), "samples": samples,
                         "horizon": HORIZON, "seed_offset": SEED_OFFSET, "items": [], "errors": 0}
        self.samples = int(self.data["samples"])
        self._records: dict[str, dict[int, dict[str, Any]]] = {}
        self._configs: dict[str, Any] = {}
        self.bridge = None

    def save(self) -> None:
        self.data["updated"] = _now()
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    def cost(self) -> float:
        return sum(float(c.get("cost_usd") or 0) for i in self.data["items"] for c in i.get("calls") or ())

    def plan(self) -> list[tuple[str, str, int, int]]:
        from harness.core.loop import call_seed
        out = []
        for sid in sorted(self.starts):
            s = self.starts[sid]
            for arm in ARMS:
                for k in range(self.samples):
                    out.append((sid, arm, k, call_seed(self.config.run.base_seed + SEED_OFFSET, s["turn"], k)))
        return out

    def todo(self):
        done = {(i["start"], i["arm"], i["k"]) for i in self.data["items"]}
        return [x for x in self.plan() if x[:3] not in done]

    def record(self, run: str, turn: int) -> dict[str, Any]:
        if run not in self._records:
            self._records[run] = _records(run)
        return self._records[run][turn]

    def run_config(self, run: str):
        if run not in self._configs:
            self._configs[run] = _tool("probe_score").run_config(ROOT / "runs" / run / "trial_1")
        return self._configs[run]

    def _replay(self, s: dict[str, Any]):
        from harness.emu.bridge import MgbaBridge
        ps = _tool("probe_score")
        if self.bridge is None:
            self.bridge = MgbaBridge(self.rom)
        rp = ps.Replay(self.rom, ROOT / "runs" / s["run"] / "trial_1", self.run_config(s["run"]), bridge=self.bridge)
        rp.from_checkpoint(self.out / s["state"])
        return rp

    def sample(self, client, s: dict[str, Any], arm: str, k: int, seed: int) -> dict[str, Any]:
        """One sample: up to ``HORIZON`` calls, each reply parsed under the start's run switches and played."""
        from harness.core.model_client import ModelError
        from harness.core.prompt import upscale_png
        from harness.core.reply import action_json, actions_text
        from harness.core.runner import _norm
        sc = _tool("probe_skillcue")
        ps = _tool("probe_score")
        rec = self.record(s["run"], s["turn"])
        rconf = self.run_config(s["run"])
        logged = _logged(rec)
        heads = arm_heads(rec, s)
        head, tail = heads[arm], logged.tail
        png = None
        if logged.image_size is not None:
            png = sc.frame_png({"run": s["run"], "turn": s["turn"]}, ROOT / "runs", rconf.prompt.upscale,
                               logged.image_size)
        calls = (rec.get("extra") or {}).get("model_calls") or [{}]
        thinking = sc.thinking_for(rconf, {"thinking_reason": calls[0].get("thinking_reason")})
        item: dict[str, Any] = {"start": s["id"], "stratum": s["stratum"], "arm": arm, "k": k, "seed": seed,
                                "thinking_asked": thinking, "calls": []}
        rp = self._replay(s)
        ad = rp.adapter
        before = _norm(ad.observe().facts)
        item["restore_ok"] = ps.facts_key(before) == ps.facts_key(rec.get("facts") or {})
        for n in range(HORIZON):
            messages = _messages(logged.system, head, tail, png)
            call: dict[str, Any] = {"n": n + 1, "prompt_user": head + ("\n\n" + tail if tail else "")}
            try:
                resp, notes = sc.ask(client, messages, seed=seed + n, thinking=thinking, config=self.config,
                                     log=self.log)
            except ModelError as exc:
                item["calls"].append({**call, "error": str(exc)})
                item["error"] = str(exc)
                return item
            call.update(raw=resp.text, thinking=getattr(resp, "thinking", "") or "",
                        truncated=bool(getattr(resp, "truncated", False)),
                        prompt_tokens=getattr(resp, "prompt_tokens", None),
                        completion_tokens=getattr(resp, "completion_tokens", None),
                        latency_s=getattr(resp, "latency_s", None), cost_usd=getattr(resp, "cost_usd", None), **notes)
            parsed, why = sc.parse(resp.text, call["truncated"], rconf)
            call["invalid_reason"] = why
            item["calls"].append(call)
            if parsed is None:
                item["outcome"], item["move"] = "invalid", None
                return item
            bag_before = _bag_total(_norm(ad.observe().facts)) if n else _bag_total(before)
            try:
                result = ad.act(list(parsed.presses), **rp.act_kw)
            except Exception as exc:   # noqa: BLE001 - a reply the adapter cannot run is reported, not a crash
                call["exec_error"] = f"{type(exc).__name__}: {exc}"
                item["outcome"], item["move"] = "invalid", None
                return item
            obs = ad.observe()
            after = _norm(obs.facts)
            call["exec"] = {"actions": [action_json(a) for a in parsed.presses],
                            "actions_text": actions_text(parsed.presses),
                            "executed": [action_json(b) for b in result.executed], "feedback": result.feedback,
                            "seen_text": list(result.seen_text), "detail_after": after.get("mode_detail"),
                            "mode_after": after.get("mode")}
            outcome, move = classify(result, s.get("legal") or [], bag_before, _bag_total(after),
                                     (after.get("snapshot") or {}).get("last_battle_outcome"),
                                     after.get("mode_detail"), after.get("mode"))
            item["outcome"], item["move"] = outcome, move
            if outcome != "deferred" or not (after.get("mode") == "battle"
                                              and after.get("mode_detail") in MENU_DETAILS) or n + 1 >= HORIZON:
                return item
            head, tail = follow_up(logged, head, obs, result, s, arm)
            png = upscale_png(obs.screenshot, rconf.prompt.upscale) if logged.image_size is not None else None
        return item

    def run(self, client, cap: float) -> int:
        todo = self.todo()
        total = len(self.plan())
        self.log(f"{total - len(todo)} of {total} samples in; {len(todo)} to go; at most {len(todo) * HORIZON} calls "
                 f"(about ${len(todo) * HORIZON * COST_PER_CALL:.2f} at ${COST_PER_CALL} a call); cost so far "
                 f"${self.cost():.4f}, cap ${cap:.2f}")
        self.save()
        streak, top = 0, COST_PER_CALL * HORIZON
        for n, (sid, arm, k, seed) in enumerate(todo):
            if self.cost() + top > cap:
                self.log(f"cost ${self.cost():.4f} plus one sample (${top:.5f}) would pass the cap: stopping")
                self.data["stopped_at_cap"] = _now()
                self.save()
                return 2
            item = self.sample(client, self.starts[sid], arm, k, seed)
            spent = sum(float(c.get("cost_usd") or 0) for c in item["calls"])
            top = max(top, spent * 1.5)
            if item.get("error"):
                streak += 1
                self.data["errors"] = self.data.get("errors", 0) + 1
            else:
                streak = 0
            self.data["items"].append(item)
            self.save()
            self.log(f"[{total - len(todo) + n + 1}/{total}] {sid} {item['stratum']} {arm} k{k}: "
                     + (f"ERROR {item['error']}" if item.get("error") else
                        f"{item.get('outcome')} {item.get('move') or ''} ({len(item['calls'])} call(s)) "
                        f"| ${self.cost():.4f}"))
            if streak >= MAX_CONSECUTIVE_ERRORS:
                self.log(f"{streak} samples in a row failed: stopping. Go on with --resume.")
                return 1
        self.data["finished"] = _now()
        self.save()
        return 0


# --- the report ---------------------------------------------------------------------------------------------

OUTCOMES = ("move", "forced", "non_attack", "deferred", "invalid")


def score(items: Sequence[dict[str, Any]], starts: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The pre-registered analysis (see the module docstring) over the finished samples."""
    per: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for i in items:
        if i.get("error") or i["start"] not in starts:
            continue
        per.setdefault(i["start"], {}).setdefault(i["arm"], []).append(i)

    def is_sound(i: dict[str, Any]) -> bool:
        s = starts[i["start"]]
        return i.get("outcome") in ("move", "forced") and sound(s["stratum"], i.get("move"), s["counts"], s["damaging"])

    def is_super(i: dict[str, Any]) -> bool:
        s = starts[i["start"]]
        row = (s["counts"].get(i.get("move")) or {}) if i.get("move") else {}
        return i.get("outcome") in ("move", "forced") and "super" in row

    battles = []
    for sid, arms in sorted(per.items()):
        if not all(arms.get(a) for a in ARMS):
            continue
        a, b = arms["A"], arms["B"]
        sa, sb = sum(map(is_sound, a)) / len(a), sum(map(is_sound, b)) / len(b)
        battles.append({"start": sid, "stratum": starts[sid]["stratum"], "A": sa, "B": sb, "diff": sb - sa,
                        "super_A": sum(map(is_super, a)) / len(a), "super_B": sum(map(is_super, b)) / len(b),
                        "n": (len(a), len(b))})

    def pooled(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
        plus = sum(r["diff"] > 0 for r in rows)
        minus = sum(r["diff"] < 0 for r in rows)
        mean = sum(r["diff"] for r in rows) / len(rows) * 100 if rows else 0.0
        return {"battles": len(rows), "mean_points": round(mean, 1), "plus": plus, "minus": minus,
                "ties": len(rows) - plus - minus, "p_one_sided": one_sided_sign(plus, minus)}

    out = {"pooled": pooled(battles), "S": pooled([r for r in battles if r["stratum"] == "S"]),
           "W": pooled([r for r in battles if r["stratum"] == "W"]), "battles": battles}
    outcomes: dict[str, Counter] = {a: Counter() for a in ARMS}
    for arms in per.values():
        for arm, rows in arms.items():
            outcomes[arm].update(i.get("outcome") or "invalid" for i in rows)
    out["outcomes"] = {a: {k: outcomes[a].get(k, 0) for k in OUTCOMES} for a in ARMS}
    s_rows = [r for r in battles if r["stratum"] == "S"]
    s_drop = (sum(r["super_B"] - r["super_A"] for r in s_rows) / len(s_rows) * 100) if s_rows else 0.0
    na, nb = sum(outcomes["A"].values()), sum(outcomes["B"].values())
    rise = ((outcomes["B"]["deferred"] + outcomes["B"]["invalid"]) / nb
            - (outcomes["A"]["deferred"] + outcomes["A"]["invalid"]) / na) * 100 if na and nb else 0.0
    out["guardrails"] = {"S_super_change_points": round(s_drop, 1), "S_ok": s_drop >= -GUARD_POINTS,
                         "deferred_invalid_rise_points": round(rise, 1), "deferred_invalid_ok": rise <= GUARD_POINTS}
    p = out["pooled"]
    out["bar_met"] = bool(p["battles"] and p["mean_points"] >= BAR_POINTS and p["p_one_sided"] < 0.05)
    out["passed"] = out["bar_met"] and out["guardrails"]["S_ok"] and out["guardrails"]["deferred_invalid_ok"]
    return out


def report_text(manifest: dict[str, Any], results: dict[str, Any] | None, starts: dict[str, dict[str, Any]]) -> str:
    f = manifest["funnel"]
    lines = ["P1, the replay probe of the matchup record (WP8.52).",
             "Funnel: " + ", ".join(f"{k} {f.get(k, 0)}" for k in (
                 "decision_readings", "lines", "stratum_S_turns", "stratum_W_turns", "eligible_battles",
                 "eligible_S", "eligible_W", "sampled_S", "sampled_W")) + f"; starts that replayed {len(starts)}.",
             f"Power (pre-registered): {manifest.get('power')!r} from a baseline of {manifest.get('baseline_sound')!r}."]
    if not results:
        lines.append("No results yet.")
        return "\n".join(lines) + "\n"
    sc = score(results.get("items") or [], starts)
    cost = sum(float(c.get("cost_usd") or 0) for i in results.get("items") or () for c in i.get("calls") or ())
    calls = sum(len(i.get("calls") or ()) for i in results.get("items") or ())
    lines.append(f"Model {results.get('model')} ({results.get('config')}); {len(results.get('items') or [])} samples, "
                 f"{calls} calls, ${cost:.4f}, {results.get('errors', 0)} errors.")
    for arm in ARMS:
        o = sc["outcomes"][arm]
        lines.append(f"Arm {arm} outcomes: " + ", ".join(f"{k} {o[k]}" for k in OUTCOMES))
    for key, name in (("pooled", "S and W pooled"), ("S", "stratum S"), ("W", "stratum W")):
        r = sc[key]
        lines.append(f"{name}: {r['battles']} battles, mean B - A {r['mean_points']:+.1f} points, "
                     f"+{r['plus']} -{r['minus']} ={r['ties']}, one-sided sign p {r['p_one_sided']:.3f}")
    g = sc["guardrails"]
    lines.append(f"Guardrails: S super-message moves {g['S_super_change_points']:+.1f} points "
                 f"({'ok' if g['S_ok'] else 'FAILED'}); deferred plus invalid {g['deferred_invalid_rise_points']:+.1f} "
                 f"points ({'ok' if g['deferred_invalid_ok'] else 'FAILED'}).")
    lines.append(f"Bar (mean >= {BAR_POINTS} points and p < 0.05): {'met' if sc['bar_met'] else 'not met'}; "
                 f"overall: {'PASSED' if sc['passed'] else 'not shown'} (a miss is 'not shown', not 'no effect').")
    lines.append("X (switching) is descriptive only and not part of this probe.")
    return "\n".join(lines) + "\n"


def report(out: Path, log=print) -> str:
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    starts_path = out / "starts.json"
    starts = {s["id"]: s for s in json.loads(starts_path.read_text(encoding="utf-8"))["starts"]} \
        if starts_path.is_file() else {}
    results = json.loads((out / "results.json").read_text(encoding="utf-8")) if (out / "results.json").is_file() else None
    text = report_text(manifest, results, starts)
    (out / "results_report.txt").write_text(text, encoding="utf-8")
    log(text)
    return text


def main(argv: list[str] | None = None, *, client=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    pl = sub.add_parser("plan")
    pl.add_argument("--runs", default="runs/2026*")
    pl.add_argument("--before", default=BEFORE, help="leave out runs named at or after this timestamp")
    pl.add_argument("--seed", type=int, default=SEED)
    pl.add_argument("--per-stratum", type=int, default=PER_STRATUM)
    pl.add_argument("--primary", default=PRIMARY)
    pl.add_argument("--secondary", default=SECONDARY)
    st = sub.add_parser("starts")
    rn = sub.add_parser("run")
    rn.add_argument("--config", default=None, help="the config whose model block answers")
    rn.add_argument("--dry-run", action="store_true")
    rn.add_argument("--resume", action="store_true")
    rn.add_argument("--samples", type=int, default=SAMPLES)
    rn.add_argument("--cap", type=float, default=1.0, help="stop before the logged cost passes this (dollars)")
    rp = sub.add_parser("report")
    for p in (pl, st, rn, rp):
        p.add_argument("--out", type=Path, default=OUT)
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
        manifest = make_plan(a.runs, a.seed, a.per_stratum, a.primary, a.secondary, moves, before=a.before)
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
        if a.dry_run:
            dry_run(out)
            return 0
        if not a.config:
            print("run needs --config CONFIG (or --dry-run)", file=sys.stderr)
            return 2
        if not rom:
            raise SystemExit("POKEMON_ROM is needed to play the replies")
        from harness.core.config import load_config
        config = load_config(Path(a.config))
        try:
            runner = Runner(config, Path(a.config), out, samples=a.samples, resume=a.resume, rom=rom)
        except (FileExistsError, FileNotFoundError, ValueError) as exc:
            print(exc, file=sys.stderr)
            return 2
        if client is None:
            from harness.core.model_client import ModelClient
            client = ModelClient(config.model)
        code = runner.run(client, a.cap)
        report(out)
        return code
    report(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
