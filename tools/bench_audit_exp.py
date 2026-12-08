"""Read-only exposure and mechanism tables for the paired experiments A (goal_tie) and B (the memory bundle). (WP5.8)

    .venv/bin/python tools/bench_audit_exp.py --root DIR [--stage S1] [--kind auto|goal_tie|bundle]
            [--md FILE] [--json FILE] [--per-start 2] [--blind --key FILE] [--secondary-place "Mt. Moon - 1F"]

Reads an experiment root made by ``tools/bench_pairs.py`` (the manifest, the ledger and the run folders the ledger
names) and writes nothing into it. It answers, from the logs and the rendered prompts, what the arms' players were
shown and what they did, so that a result (``bench_pairs.py report``) is not read without its mechanism
(design v2, sections 1.8 and 2.5). Tables:

**Health** (per arm): trials, mean turns, skipped turns, replies that needed a retry or were invalid, stuck notices,
mean prompt tokens.

**Exposure**, counted from the **rendered prompts** (the loop logs the full prompt of every turn), never from
what a switch says. *goal_tie*: the share of trials whose first decision showed the line (checked against the
adapter's logged ``extra.goal_tie``), the share of free turns after turn 1 that showed it, the kinds of line met
(grass, place, thing, heal) and, in the control arm, how often the line *would have been* shown (``extra.goal_tie``
is logged whatever the switch says). *bundle*: the share of turns whose prompt held a claim line (by the text
of the claim, ``extra.claims``), the recap section, the ledger section, the step section, and reasoning lines in the
recent turns.

**Mechanism** (a hypothesis only: a word overlap or a coincidence of a walk and a line cannot establish cause).
*goal_tie*: per trial, the turn of the first executed step onto tall grass (the ledger's ``on_grass`` milestone),
what the act of that turn was (a ``walk_to`` of the line's tile, a ``walk_to`` of the exploration target's tile, another
``walk_to``, a ``go_to`` or ``explore``, or direction presses only), whether the replies of the three turns up to it
mention grass or quote the line's coordinates, and wild battles within the first 5 turns. *bundle*: the first turn in
the secondary place (default "Mt. Moon - 1F") and in the primary one, the replies that share a 4-word phrase with a
claim line, the recap or the ledger that was shown on that turn (counted in the arm that had it), and goals rewritten
within 5 turns of a turn that showed a claim line.

**Audit sample** (outcome-blinded): the pairs with the lowest ``--per-start`` seed numbers of every start (chosen by
seed number, not by outcome) and every discordant pair, with the run folders of both arms. ``--blind`` hides the
arm names behind labels (``P`` and ``Q``, the order drawn from the manifest's RNG seed and the pair) and writes the key
to ``--key``; the line itself still shows the arm in the prompt, so the blinding is partial.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import statistics
import sys
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_TOOLS = str(Path(__file__).resolve().parent)
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import bench_pairs as bp  # noqa: E402

TIE_PREFIXES = ("For your goal 1:", "For the first goal the person running this game set:")
CLAIM_LINE = re.compile(r"By ways you have used:|The game shows ways not tried yet:|Nothing is left untried there")
SECTION = {"recap": "## What you did earlier", "ledger": "## What you have learned in this game", "step": "## Your current step"}
REASONING_LINE = re.compile(r'you thought "')
COORD = re.compile(r"\((\d+)\s*,\s*(\d+)\)")
WORD = re.compile(r"[a-z0-9']+")
GRASS_WORD = re.compile(r"\bgrass\b", re.I)
BUNDLE_KEYS = ("help.claim_check", "help.game_knowledge", "help.recap", "help.intent", "prompt.reasoning_turns")
FIRST_TURNS = 5
GOAL_CHANGE_WINDOW = 5
DEFAULT_SECONDARY = "Mt. Moon - 1F"
CAUSE_LINE = "walk_to the line's tile"
CAUSE_TARGET = "walk_to the target's tile"


# --------------------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------------------


def read_turns(trial_dir: Path) -> list[dict[str, Any]]:
    path = Path(trial_dir) / "turns.jsonl"
    out: list[dict[str, Any]] = []
    if not path.is_file():
        return out
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                try:
                    out.append(json.loads(line))
                except ValueError:
                    break
    return out


def four_grams(text: str) -> set[tuple[str, ...]]:
    words = WORD.findall(text.casefold().replace("_", " "))
    return {tuple(words[i:i + 4]) for i in range(len(words) - 3)}


def reply_words(rec: dict[str, Any]) -> str:
    """What the model said in its own words on a turn: the reasoning, comment and ``next`` of the reply, else the
    raw text."""
    raw = rec.get("reply_raw") or ""
    try:
        obj = json.loads(raw)
    except ValueError:
        return raw
    if not isinstance(obj, dict):
        return raw
    return " ".join(str(obj.get(k) or "") for k in ("reasoning", "comment", "next"))


def section_text(prompt: str, heading: str) -> str:
    m = re.search(rf"(?:^|\n){re.escape(heading)}\n(.*?)(?=\n\n## |\n\n\[image:|\Z)", prompt, re.S)
    return m.group(1) if m else ""


def is_free(rec: dict[str, Any]) -> bool:
    return (rec.get("facts") or {}).get("mode_detail") == "free" and not rec.get("skipped")


def first_tile(text: str | None) -> tuple[int, int] | None:
    m = COORD.search(text or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


# --------------------------------------------------------------------------------------
# Per trial
# --------------------------------------------------------------------------------------


def health_of(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    played = [r for r in records if not r.get("skipped")]
    toks = [r["prompt_tokens"] for r in records if r.get("prompt_tokens")]
    return {"turns": len(records), "skipped": sum(bool(r.get("skipped")) for r in records),
            "retried_or_invalid": sum(bool(r.get("attempts")) or bool(r.get("invalid_reason")) for r in records),
            "notices": sum(bool(((r.get("extra") or {}).get("stuck") or {}).get("events")) for r in records),
            "mean_prompt_tokens": statistics.mean(toks) if toks else None, "played": len(played)}


def tie_exposure(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """What the goal-tie line did in a trial: shown on the first decision, shown on free turns after it, and what
    the adapter said it would show (logged whatever the switch says)."""
    def logged(rec: dict[str, Any]) -> dict[str, Any] | None:
        g = (rec.get("extra") or {}).get("goal_tie")
        return g if isinstance(g, dict) else None

    def shown(rec: dict[str, Any]) -> bool:
        """The prompt holds the line: the adapter's logged line word for word, else one of the line's openings."""
        prompt = rec.get("prompt") or ""
        g = logged(rec)
        if g and g.get("line"):
            return str(g["line"]) in prompt
        return any(p in prompt for p in TIE_PREFIXES) or "Tall grass nearest:" in prompt

    free_after = [r for r in records[1:] if is_free(r)]
    kinds: dict[str, int] = {}
    for r in records:
        g = logged(r)
        if g and g.get("kind"):
            kinds[g["kind"]] = kinds.get(g["kind"], 0) + 1
    first = records[0] if records else {}
    return {"first_decision_shown": bool(first) and shown(first),
            "first_decision_available": bool(logged(first)) if first else False,
            "free_turns_after_first": len(free_after), "free_shown": sum(shown(r) for r in free_after),
            "free_available": sum(bool(logged(r)) for r in free_after), "kinds": kinds,
            "first_kind": (logged(first) or {}).get("kind") if first else None,
            "logged_shown_flag_disagrees": sum(bool(logged(r)) and bool(logged(r).get("shown")) != shown(r) for r in records)}


def entry_cause(rec: dict[str, Any]) -> dict[str, Any]:
    """What the act of the turn that first stepped onto tall grass was, against the goal-tie line and the
    exploration target of that turn."""
    tie = (rec.get("extra") or {}).get("goal_tie") or {}
    tie_tile = tuple((tie.get("target") or {}).get("tile") or ()) or first_tile(tie.get("line"))
    target_tile = first_tile((rec.get("extra") or {}).get("target_text"))
    actions = rec.get("actions") or []
    walks = [tuple(a["walk_to"]) for a in actions if isinstance(a, dict) and a.get("walk_to")]
    if any(isinstance(a, dict) and a.get("explore") for a in actions):
        cause = "explore"
    elif any(isinstance(a, dict) and a.get("go_to") for a in actions):
        cause = "go_to"
    elif tie_tile and tie_tile in walks:
        cause = CAUSE_LINE
    elif target_tile and target_tile in walks:
        cause = CAUSE_TARGET
    elif walks:
        cause = "other walk_to"
    elif actions:
        cause = "direction presses"
    else:
        cause = "no action"
    return {"cause": cause, "tie_tile": list(tie_tile) if tie_tile else None, "target_tile": list(target_tile) if target_tile else None,
            "tie_kind": tie.get("kind")}


def tie_mechanism(records: Sequence[dict[str, Any]], entry_turn: int | None, first_turn: int) -> dict[str, Any]:
    by_turn = {r["turn"]: r for r in records}
    out: dict[str, Any] = {"entry_turn": entry_turn, "wild_battles_in_first_turns": 0}
    first = [r for r in records if r["turn"] < first_turn + FIRST_TURNS]
    out["wild_battles_in_first_turns"] = sum((r.get("facts") or {}).get("mode") == "battle" for r in first)
    if entry_turn is None or entry_turn not in by_turn:
        out["cause"] = None
        return out
    rec = by_turn[entry_turn]
    out.update(entry_cause(rec))
    near = [by_turn[t] for t in range(max(first_turn, entry_turn - 2), entry_turn + 1) if t in by_turn]
    words = " ".join(reply_words(r) for r in near)
    tile = out.get("tie_tile")
    out["mentions_grass"] = bool(GRASS_WORD.search(words))
    out["quotes_tie_tile"] = bool(tile) and bool(re.search(rf"\(?\s*{tile[0]}\s*,\s*{tile[1]}\s*\)?", words))
    return out


def bundle_exposure(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    n = len(records)

    def count(pred) -> int:
        return sum(1 for r in records if pred(r.get("prompt") or ""))

    claim_texts: dict[str, int] = {}
    claim_turns = 0
    for r in records:
        claims = (r.get("extra") or {}).get("claims")
        shown = [c for c in claims or [] if isinstance(c, dict) and c.get("shown")]
        claim_turns += bool(shown)
        for c in shown:
            claim_texts[str(c.get("cue") or c.get("in") or "?")[:60]] = claim_texts.get(str(c.get("cue") or c.get("in") or "?")[:60], 0) + 1
    return {"turns": n, "claim_line_turns": count(lambda p: bool(CLAIM_LINE.search(p))), "claim_logged_shown_turns": claim_turns,
            "recap_turns": count(lambda p: SECTION["recap"] in p), "ledger_turns": count(lambda p: SECTION["ledger"] in p),
            "step_turns": count(lambda p: SECTION["step"] in p), "reasoning_line_turns": count(lambda p: bool(REASONING_LINE.search(p))),
            "claim_texts": dict(sorted(claim_texts.items(), key=lambda kv: (-kv[1], kv[0]))[:5])}


def bundle_mechanism(records: Sequence[dict[str, Any]], place_secondary: str, place_primary: str | None = None) -> dict[str, Any]:
    """Replies that share a 4-word phrase with a shown section, goals rewritten near a claim line, and the first
    turns in the places that matter."""
    quotes = {"claim": 0, "recap": 0, "ledger": 0}
    eligible = {"claim": 0, "recap": 0, "ledger": 0}
    claim_turns: list[int] = []
    for r in records:
        prompt = r.get("prompt") or ""
        words = four_grams(reply_words(r))
        lines = [m for m in prompt.splitlines() if CLAIM_LINE.search(m)]
        parts = {"claim": " ".join(lines), "recap": section_text(prompt, SECTION["recap"]), "ledger": section_text(prompt, SECTION["ledger"])}
        if lines:
            claim_turns.append(r["turn"])
        for k, text in parts.items():
            if text:
                eligible[k] += 1
                quotes[k] += bool(words & four_grams(text))
    changes = 0
    for r in records:
        for c in ((r.get("extra") or {}).get("knowledge") or {}).get("changes") or []:
            if isinstance(c, dict) and c.get("kind") == "goals" and c.get("reason") != "refused" \
                    and any(0 <= r["turn"] - t <= GOAL_CHANGE_WINDOW for t in claim_turns):
                changes += 1
    def first_in(prefix: str | None) -> int | None:
        if not prefix:
            return None
        prev = False
        for r in records:
            here = str((r.get("facts") or {}).get("location") or "").startswith(prefix)
            if here and not prev:
                return r["turn"]
            prev = here
        return None
    return {"quotes": quotes, "eligible": eligible, "goal_rewrites_near_claims": changes, "claim_line_turns": len(claim_turns),
            "first_turn_in_secondary": first_in(place_secondary), "first_turn_in_primary": first_in(place_primary)}


# --------------------------------------------------------------------------------------
# The experiment
# --------------------------------------------------------------------------------------


def detect_kind(stage: dict[str, Any]) -> str:
    keys = {k for a in stage["arms"].values() for k in a.get("differs_from_control", [])}
    if "help.goal_tie" in keys:
        return "goal_tie"
    if keys & set(BUNDLE_KEYS):
        return "bundle"
    return "generic"


def collect(root: Path, manifest: dict[str, Any], stage_name: str | None, kind: str = "auto",
            secondary_place: str = DEFAULT_SECONDARY) -> dict[str, Any]:
    """Every finished trial of the stage read into per-trial rows, grouped by arm."""
    root = Path(root)
    st = bp.stage_of(manifest, stage_name)
    kind = detect_kind(st) if kind == "auto" else kind
    states = bp.job_states(st, bp.read_ledger(root))
    trials: list[dict[str, Any]] = []
    absent: list[str] = []
    for jid, s in states.items():
        if not s.finished:
            continue
        row = s.finished[0]
        folder = root / row["run_dir"] if row.get("run_dir") else None
        trial_dir = folder / "trial_1" if folder else None
        records = read_turns(trial_dir) if trial_dir else []
        if not records:
            absent.append(jid)
        first_turn = int(row.get("first_turn") or 1)
        ms = row.get("milestones") or {}
        t = {"job": jid, "test": s.job["test"], "seed": s.job["seed_n"], "arm": s.job["arm"], "pair": s.job["pair"],
             "passed": bool(row.get("passed")), "end_reason": row.get("end_reason"), "turns": int(row.get("turns") or 0),
             "run_dir": row.get("run_dir"), "first_turn": first_turn, "health": health_of(records)}
        if kind == "goal_tie":
            t["exposure"] = tie_exposure(records)
            entry = ms.get("on_grass")
            t["mechanism"] = tie_mechanism(records, entry, first_turn)
            t["mechanism"]["entry_relative_turn"] = None if entry is None else bp.relative_turn(entry, first_turn)
        elif kind == "bundle":
            t["exposure"] = bundle_exposure(records)
            t["mechanism"] = bundle_mechanism(records, secondary_place)
            primary = next((k for k in ms if k.startswith("entered_now:")), None)
            t["mechanism"]["primary_milestone"] = primary
            t["mechanism"]["primary_relative_turn"] = None if primary is None else bp.relative_turn(ms[primary], first_turn)
            sec = t["mechanism"]["first_turn_in_secondary"]
            t["mechanism"]["secondary_relative_turn"] = None if sec is None else bp.relative_turn(sec, first_turn)
        trials.append(t)
    return {"stage": st["stage"], "kind": kind, "control": st["control"], "treatment": st["treatment"], "arms": st["arm_order"],
            "trials": trials, "jobs_without_records": sorted(absent),
            "unfinished": sorted(j for j, s in states.items() if not s.finished)}


def sample_pairs(manifest: dict[str, Any], ledger: Sequence[dict[str, Any]], stage_name: str | None, per_start: int = 2,
                 blind: bool = False) -> dict[str, Any]:
    """The outcome-blinded sample: the pairs with the lowest seed numbers of every start, and every discordant pair."""
    st = bp.stage_of(manifest, stage_name)
    a = bp.analyse(manifest, ledger, st["stage"])
    states = bp.job_states(st, ledger)
    ctl, trt = st["control"], st["treatment"]
    wanted: dict[str, set[str]] = {}
    for tid in st["tests"]:
        seeds = sorted({j["seed_n"] for j in st["jobs"] if j["test"] == tid})
        for s in seeds[:per_start]:
            wanted.setdefault(f"{st['stage']}/{tid}/s{s}", set()).add("by seed number")
    for r in a["per_test"]:
        for d in r["discordant_pairs"]:
            wanted.setdefault(f"{st['stage']}/{r['test']}/s{d['seed']}", set()).add("discordant")
    rng_seed = st["rng_seed"]
    rows, key = [], {}
    for pair in sorted(wanted):
        folders = {}
        for arm in (ctl, trt):
            s = states.get(f"{pair}/{arm}")
            folders[arm] = (s.finished[0].get("run_dir") if s and s.finished else None)
        order = [ctl, trt]
        if blind:
            random.Random(f"{rng_seed}/{pair}").shuffle(order)
        labels = dict(zip(order, ("P", "Q")))
        key[pair] = labels if blind else {}
        rows.append({"pair": pair, "why": sorted(wanted[pair]),
                     "runs": ({labels[arm]: folders[arm] for arm in order} if blind else folders)})
    return {"blind": blind, "rows": rows, "key": key if blind else None}


# --------------------------------------------------------------------------------------
# Tables
# --------------------------------------------------------------------------------------


def _pct(k: int, n: int) -> str:
    return "-" if not n else f"{k}/{n} = {100 * k / n:.0f}%"


def _mean(xs: Sequence[float]) -> str:
    xs = [x for x in xs if x is not None]
    return "-" if not xs else f"{statistics.mean(xs):.1f}"


def format_tables(c: dict[str, Any]) -> str:
    arms = c["arms"]
    by = {a: [t for t in c["trials"] if t["arm"] == a] for a in arms}
    out = [f"# Audit of stage {c['stage']} ({c['kind']}; control {c['control']}, treatment {c['treatment']})", "",
           f"Trials read: " + ", ".join(f"{a} {len(by[a])}" for a in arms) + f"; finished jobs with no turn log: "
           f"{', '.join(c['jobs_without_records']) or 'none'}; jobs not finished: {len(c['unfinished'])}", ""]
    out += ["## Health", "", "| arm | trials | passed | mean turns | skipped turns | retried or invalid | notices | mean prompt tokens |",
            "|---|---|---|---|---|---|---|---|"]
    for a in arms:
        ts = by[a]
        out.append(f"| {a} | {len(ts)} | {sum(t['passed'] for t in ts)} | {_mean([t['health']['turns'] for t in ts])} | "
                   f"{sum(t['health']['skipped'] for t in ts)} | {sum(t['health']['retried_or_invalid'] for t in ts)} | "
                   f"{sum(t['health']['notices'] for t in ts)} | {_mean([t['health']['mean_prompt_tokens'] for t in ts])} |")
    if c["kind"] == "goal_tie":
        out += ["", "## Exposure: the goal-tie line (counted in the rendered prompts)", "",
                "| arm | first decision showed it | first decision: adapter had a line | free turns after turn 1 showing it | free turns with a line available | kinds of line (turns) |",
                "|---|---|---|---|---|---|"]
        for a in arms:
            ts = by[a]
            kinds: dict[str, int] = {}
            for t in ts:
                for k, v in t["exposure"]["kinds"].items():
                    kinds[k] = kinds.get(k, 0) + v
            out.append(f"| {a} | {_pct(sum(t['exposure']['first_decision_shown'] for t in ts), len(ts))} | "
                       f"{_pct(sum(t['exposure']['first_decision_available'] for t in ts), len(ts))} | "
                       f"{_pct(sum(t['exposure']['free_shown'] for t in ts), sum(t['exposure']['free_turns_after_first'] for t in ts))} | "
                       f"{_pct(sum(t['exposure']['free_available'] for t in ts), sum(t['exposure']['free_turns_after_first'] for t in ts))} | "
                       f"{', '.join(f'{k} {v}' for k, v in sorted(kinds.items())) or '-'} |")
        out += ["", "## Mechanism: how the first grass was entered (a hypothesis, not a cause)", "",
                "| arm | trials | entered grass | turns to entry (median) | by walk_to of the line's tile | by walk_to of the target's tile | other walk_to | go_to or explore | direction presses | mentions grass | quotes the line's tile | wild battles in the first 5 turns |",
                "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for a in arms:
            ms = [t["mechanism"] for t in by[a]]
            ent = [m for m in ms if m.get("entry_turn") is not None]
            causes = [m.get("cause") for m in ent]
            rel_turns = [m["entry_relative_turn"] for m in ent if m.get("entry_relative_turn") is not None]
            out.append(f"| {a} | {len(ms)} | {len(ent)} | {_mean([statistics.median(rel_turns)]) if rel_turns else '-'} | "
                       f"{causes.count(CAUSE_LINE)} | {causes.count(CAUSE_TARGET)} | "
                       f"{causes.count('other walk_to')} | {causes.count('go_to') + causes.count('explore')} | {causes.count('direction presses')} | "
                       f"{sum(bool(m.get('mentions_grass')) for m in ent)} | {sum(bool(m.get('quotes_tie_tile')) for m in ent)} | "
                       f"{sum(m['wild_battles_in_first_turns'] for m in ms)} |")
    elif c["kind"] == "bundle":
        out += ["", "## Exposure: what the prompts held (counted in the rendered prompts)", "",
                "| arm | turns | claim line | claim shown (logged) | recap section | ledger section | step section | reasoning lines |",
                "|---|---|---|---|---|---|---|---|"]
        for a in arms:
            es = [t["exposure"] for t in by[a]]
            n = sum(e["turns"] for e in es)
            out.append(f"| {a} | {n} | {_pct(sum(e['claim_line_turns'] for e in es), n)} | {_pct(sum(e['claim_logged_shown_turns'] for e in es), n)} | "
                       f"{_pct(sum(e['recap_turns'] for e in es), n)} | {_pct(sum(e['ledger_turns'] for e in es), n)} | "
                       f"{_pct(sum(e['step_turns'] for e in es), n)} | {_pct(sum(e['reasoning_line_turns'] for e in es), n)} |")
        out += ["", "## Mechanism: replies that share a 4-word phrase with a shown section (a hypothesis, not a cause)", "",
                "| arm | claim: replies quoting / turns with one | recap | ledger | goal rewrites within 5 turns of a claim line | trials in the primary place | primary: median turn | secondary place reached | secondary: median turn |",
                "|---|---|---|---|---|---|---|---|---|"]
        for a in arms:
            ms = [t["mechanism"] for t in by[a]]
            q = {k: sum(m["quotes"][k] for m in ms) for k in ("claim", "recap", "ledger")}
            e = {k: sum(m["eligible"][k] for m in ms) for k in ("claim", "recap", "ledger")}
            prim = [m["primary_relative_turn"] for m in ms if m.get("primary_relative_turn") is not None]
            sec = [m["secondary_relative_turn"] for m in ms if m.get("secondary_relative_turn") is not None]
            out.append(f"| {a} | {q['claim']}/{e['claim']} | {q['recap']}/{e['recap']} | {q['ledger']}/{e['ledger']} | "
                       f"{sum(m['goal_rewrites_near_claims'] for m in ms)} | {len(prim)} | {_mean([statistics.median(prim)]) if prim else '-'} | "
                       f"{len(sec)} | {_mean([statistics.median(sec)]) if sec else '-'} |")
    return "\n".join(out) + "\n"


def format_sample(sample: dict[str, Any]) -> str:
    out = ["", "## Audit sample (outcome-blinded: by seed number, plus every discordant pair)" + (" [arms hidden]" if sample["blind"] else ""), ""]
    for r in sample["rows"]:
        out.append(f"- {r['pair']} ({', '.join(r['why'])}): " + ", ".join(f"{k}: {v}" for k, v in r["runs"].items()))
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument("--root", required=True)
    p.add_argument("--stage")
    p.add_argument("--kind", default="auto", choices=("auto", "goal_tie", "bundle", "generic"))
    p.add_argument("--secondary-place", default=DEFAULT_SECONDARY)
    p.add_argument("--per-start", type=int, default=2)
    p.add_argument("--blind", action="store_true")
    p.add_argument("--key", help="where --blind writes its key (never printed)")
    p.add_argument("--md")
    p.add_argument("--json")
    args = p.parse_args(argv)
    try:
        root = Path(args.root).resolve()
        manifest = bp.read_manifest(root)
        collected = collect(root, manifest, args.stage, args.kind, args.secondary_place)
        sample = sample_pairs(manifest, bp.read_ledger(root), args.stage, args.per_start, args.blind)
    except bp.PairsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.blind and not args.key:
        print("error: --blind needs --key FILE to keep the labels' key", file=sys.stderr)
        return 2
    text = format_tables(collected) + format_sample(sample)
    print(text)
    if args.md:
        Path(args.md).write_text(text, encoding="utf-8")
    if args.json:
        Path(args.json).write_text(json.dumps({"tables": collected, "sample": {**sample, "key": None}}, indent=1, default=str) + "\n", encoding="utf-8")
    if args.blind:
        Path(args.key).write_text(json.dumps(sample["key"], indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
