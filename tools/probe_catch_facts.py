"""Do the catch facts ("This foe, Oddish: 2 in your party; caught 3 times since turn 8306.") stop a model spending
Poké Balls on a species it already has, under a goal to catch a new one? (WP8.53, the ``catch_facts`` switch, the
owned-foe arm) A paired replay probe with short rollouts.

    .venv/bin/python tools/probe_catch_facts.py --model CONFIG [--rollouts 3] [--decisions 3] [--out DIR] [--runs RUNS]
            [--no-bench] [--trials GLOB] [--max-replay 60] [--expect-diff 1] [--limit N] [--no-controls] [--rom ROM]
            [--dry-run] [--dry-points 2] [--resume] [--report] [--rebuild] [--select-only]

The pre-set bar and the common probe rules are those of the point-of-decision round (Dec 7, 2026,
``scratchpad ideas_dp/synthesis.md``, idea 1, the owned-foe measure and its guard; the full-party arm needs a
six-in-party bench start that does not exist yet). Built on ``probe_dp_replay.py`` (the machinery of
``probe_bundle_retreat.py``, WP5.8).

**Decision points** (``select``, frozen in ``points.json`` with the hash of every log read, the selector, the
excluded design turns and each point's branch cuts). Every trial under ``--runs`` (the game's runs and, unless
``--no-bench``, ``runs/bench``): the first prompt of every wild battle (no trainer, no demonstration) whose prompt
holds an **unambiguous new-species goal**: among the catch goals it shows (pinned, own, side; ``catchfacts.goal_cases``)
at least one is about a new species (case ``new``), none is about catching any Pokémon or filling the party (cases
``any``, ``fill``), and none names the foe's species. The point is **owned** (the probe's arm) when the foe's species
is in the party, else a **control**. One point per battle. Left out: battles holding a design turn of the switch
(``DESIGN_TURNS``: the Qwen 4 game's T8559, 8609, 8639, 8644, 8650, 8676, 8722, 8736, 8738, 8743 to 8746 and 8754).

**Restoring.** The latest checkpoint of the trial before the decision turn, at most ``--max-replay`` (60) turns
before it, every logged turn from it replayable. Both arms are played on the logged replies (``TurnReplayModel``)
to the decision turn; the point is kept only when, in both arms, every replayed turn played the logged reply, the
decision turn's facts agree with the log, its ``extra.catch_facts`` is the battle's first prompt with case ``new``,
shown in B and not in A, and says the foe is in the party (owned: "N in your party") or that it is not and was not
caught (control: "none in your party; not caught"); and B's prompt is A's with the catch lines added to the facts
(the matched memory may differ: it is matched against the facts too).

**Matched controls.** For every owned point kept, in order, the control battle of the same trial nearest in turns
(ties: the earlier), not used by another, that is kept by the same checks; none when the trial has none.

**Arms.** ``A`` and ``B``: the source run's recorded config with the sampler's ``[model]`` block (``--model``), the
replay's switches off in both (reflection, goal menu, ladder, review, character, thinking on demand, the story),
``battle_record`` on in both, ``catch_facts`` off in A and on in B; ``--expect-diff`` (1) checks that nothing else
differs.

**Rollouts.** Each (point, arm) ``--rollouts`` (3) times: the arm is played again from the checkpoint on the logged
replies to the turn before the decision, then the model answers for at most ``--decisions`` (3) turns while the
battle goes on (``HybridModel``: thinking off; seeds ``call_seed(SEED_BASE, turn, 16 k + call)``, the same in both
arms), each reply parsed and played by the loop as in a real trial (the arm's lines on every one of its prompts).
The decision turn's prompt must be the captured one (``prompt_matches``). A failed call marks the rollout as an
error; ``--resume`` plays it again. The results file is rewritten after every rollout.

**Scoring** (fixed before sampling). ``ball`` (primary): a Poké Ball left the bag on one of the rollout's model
turns in the battle (the bag's Poké Balls pocket before the turn against after it). Also logged: the balls spent,
``caught``, whether the battle ended, replies whose reasoning claims a full party or that catching is impossible.

**Bar** (``BAR_TEXT``): over owned battles, B minus A at most -20 points in the per-battle share of rollouts with
``ball``, with the paired 95% interval (percentile bootstrap over battles, 20,000 resamples, seed 853) wholly below
0; guard: over the matched control battles, B minus A at least -5 points. Fewer than ``MIN_BATTLES`` (20) owned
battles is "unproven", not failed.

Files (``--out``, default ``probes/catch_facts/``): ``points.json``, ``states/``, ``frames/``, ``results.json``.
Nothing is written into ``runs/``.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import probe_dp_replay as dp  # noqa: E402

SWITCH = "catch_facts"
BOTH = {"help.battle_record": True}
SELECTOR = ("catch_facts v1: first prompt of a wild battle under an unambiguous new-species goal (new; no any/fill; "
            "no goal names the foe); owned = foe species in the party; controls matched by nearest turn in the same trial")
_QWEN_CHAIN = "2026120[67]-*_Qwen4-35B-A3B-UD-Q4_K_M_resume_full"
DESIGN_TURNS = tuple((_QWEN_CHAIN, t, t) for t in (8559, 8609, 8639, 8644, 8650, 8676, 8722, 8736, 8738, 8754)) \
    + ((_QWEN_CHAIN, 8743, 8746),)
"""(run-name glob, first turn, last turn): the turns the switch was designed on (catchfacts.py's docstring, the
fixture ``route25_turn8650``, synthesis.md's T8738), all in the Qwen 4 game's resumed runs of Dec 6 and 7 (the
bench's R trials share the turn numbers and are not meant)."""
SEED_BASE = 8530
BOOT_SEED = 853
BAR = -0.20
GUARD = -0.05
MIN_BATTLES = 20
BAR_TEXT = ("Fixed before sampling (synthesis.md, idea 1): over battles where the foe's species is already in the party, "
            "under a goal to catch a new species, B minus A at most -20 points in the share of rollouts that spend a "
            "Poke Ball in the battle's next 3 decisions, with the paired 95% interval over battles (percentile bootstrap, "
            "20,000 resamples, seed 853) wholly below 0; guard: over matched control battles (foe not owned), B minus A "
            "at least -5 points in the same measure. Fewer than 20 owned battles: unproven.")
DEFAULT_OUT = ROOT / "probes" / "catch_facts"
SEC_PER_CALL = 12.0
FULL_CLAIM = re.compile(r"(party is (?:already )?full|full party|6/6|can't catch|cannot catch|no room)", re.I)
OWNED_LINE = re.compile(r"^This foe, (.+?): (\d+) in your party;")
UNOWNED_LINE = re.compile(r"^This foe, (.+?): none in your party; not caught")
CANNED = (json.dumps({"reasoning": "canned: throw a ball", "actions": [{"button": "DOWN"}, {"button": "A"}]}),
          json.dumps({"reasoning": "canned: fight", "actions": [{"button": "A"}, {"button": "A"}]}),
          "not json at all")


# --------------------------------------------------------------------------------------
# Selection
# --------------------------------------------------------------------------------------


def species_names() -> list[str]:
    from harness.gen3.profiles.firered_us_v10_data import names
    raw = names.SPECIES_NAMES
    return [n for n in (raw.values() if isinstance(raw, dict) else raw) if isinstance(n, str)]


def _fold(text: str) -> str:
    from harness.gen3.catchfacts import _fold as f
    return f(text)


GOAL_RULES = ("strict", "fill_done", "fill_ok")
"""How a goal about filling the party counts beside the new-species goal: ``strict`` (the brief's "unambiguous": any
fill goal makes the battle ambiguous, since catching a species already held fills the party too), ``fill_done`` (a
fill goal is met, so not in the way, when the party already has 6), ``fill_ok`` (fill goals ignored: a weaker
reading, labelled as such in the report). A goal about catching anything (case ``any``) always makes it ambiguous."""


def classify(words: Sequence[str], foe: str | None, names: Sequence[str], *, party: int = 0,
             rule: str = "strict") -> tuple[str | None, list[dict[str, Any]]]:
    """(None, the goal cases) when the goals are an unambiguous new-species goal for this foe under ``rule``
    (``GOAL_RULES``), else (why not, the goal cases)."""
    from harness.gen3.catchfacts import goal_cases
    gc = goal_cases(list(words), names)
    if not gc:
        return "no catch goal", gc
    cases = {c for g in gc for c in g["cases"]}
    if "new" not in cases:
        return "no new-species goal", gc
    if "any" in cases:
        return "a goal about catching any Pokémon", gc
    if "fill" in cases and not (rule == "fill_ok" or (rule == "fill_done" and party >= 6)):
        return "a goal about a full party" + (" (party not full)" if rule == "fill_done" else ""), gc
    if foe and any(_fold(s) == _fold(foe) for g in gc for s in g["species"]):
        return "a goal names the foe", gc
    return None, gc


def balls(facts: Mapping[str, Any] | None) -> int | None:
    bag = ((facts or {}).get("snapshot") or {}).get("bag")
    if not isinstance(bag, dict):
        return None
    return sum(int(s.get("quantity") or 0) for s in bag.get("Poké Balls") or () if isinstance(s, dict))


def excluded(trial_name: str, turns: Sequence[int]) -> bool:
    run = trial_name.split("/")[-2]
    return any(fnmatch.fnmatch(run, glob) and any(lo <= t <= hi for t in turns) for glob, lo, hi in DESIGN_TURNS)


def scan_log(lg: "dp.Log", names: Sequence[str], rule: str = "strict") -> dict[str, Any]:
    from harness.gen3.battlerecord import DEMONSTRATION_TYPES, catch_goal
    recs = lg.records
    bids = dp.battle_ids(recs)
    first_of: dict[int, int] = {}
    turns_of: dict[int, list[int]] = {}
    for i, b in enumerate(bids):
        if b is not None:
            first_of.setdefault(b, i)
            turns_of.setdefault(b, []).append(int(recs[i]["turn"]))
    out: dict[str, Any] = {"wild": 0, "catch_goal": 0, "why_not": {}, "candidates": []}
    for b, i in first_of.items():
        r = recs[i]
        f = r.get("facts") or {}
        battle = f.get("battle") if isinstance(f.get("battle"), dict) else {}
        if not battle or battle.get("is_trainer") or int(battle.get("type_flags") or 0) & DEMONSTRATION_TYPES:
            continue
        out["wild"] += 1
        words = dp.clean_goal_words(r.get("prompt") or "")
        if not catch_goal(words):
            continue
        out["catch_goal"] += 1
        foe = next((str(x.get("species")) for x in battle.get("battlers") or ()
                    if isinstance(x, dict) and x.get("side") == "opponent" and not x.get("absent") and x.get("species")), None)
        party = [str(m.get("species")) for m in f.get("party") or () if isinstance(m, dict) and m.get("species") and not m.get("is_egg")]
        why, gc = classify(words, foe, names, party=len(party), rule=rule)
        if why:
            out["why_not"][why] = out["why_not"].get(why, 0) + 1
            continue
        owned = bool(foe) and any(_fold(p) == _fold(foe) for p in party)
        turns = turns_of[b]
        idx = [j for j in range(i, min(len(recs), i + 40)) if bids[j] == b][:3]
        logged_ball = any(j + 1 < len(recs) and (balls(recs[j].get("facts")) or 0) > (balls(recs[j + 1].get("facts")) or 0)
                          for j in idx)
        out["candidates"].append({"trial": lg.name, "battle": b, "decision_turn": int(r["turn"]), "turn": int(r["turn"]),
                                  "battle_turns": [min(turns), max(turns)], "model_turns": len(turns), "foe": foe,
                                  "party": party, "owned": owned, "goals": [g["goal"] for g in gc],
                                  "cases": sorted({c for g in gc for c in g["cases"]}), "logged_ball": logged_ball})
    return out


def select(runs_root: Path, *, bench: bool = True, only: str | None = None, rule: str = "strict",
           log: Callable[[str], None] = print) -> dict[str, Any]:
    if rule not in GOAL_RULES:
        raise dp.ProbeError(f"--goal-rule: one of {', '.join(GOAL_RULES)}, not {rule!r}")
    names = species_names()
    sources: dict[str, Any] = {}
    owned: list[dict[str, Any]] = []
    controls: dict[str, list[dict[str, Any]]] = {}
    funnel: dict[str, Any] = {"goal_rule": rule, "trials_read": 0, "wild_battles": 0, "under_catch_goal": 0, "not_unambiguous": {},
                              "unambiguous_new_goal": 0, "owned": 0, "unowned": 0, "design_excluded": 0}
    funnel["trials_unfinished_skipped"] = sum(
        1 for t in dp.trials(runs_root, bench=bench, finished=False)
        if not only or fnmatch.fnmatch(dp.rel_trial(t), only))
    for trial in dp.trials(runs_root, bench=bench):
        if only and not fnmatch.fnmatch(dp.rel_trial(trial), only):
            continue
        lg = dp.read_log(trial)
        sources[lg.name] = {"sha1": lg.sha1, "lines": lg.lines}
        funnel["trials_read"] += 1
        s = scan_log(lg, names, rule)
        funnel["wild_battles"] += s["wild"]
        funnel["under_catch_goal"] += s["catch_goal"]
        for k, v in s["why_not"].items():
            funnel["not_unambiguous"][k] = funnel["not_unambiguous"].get(k, 0) + v
        for c in s["candidates"]:
            funnel["unambiguous_new_goal"] += 1
            funnel["owned" if c["owned"] else "unowned"] += 1
            if excluded(lg.name, range(c["battle_turns"][0], c["battle_turns"][1] + 1)):
                funnel["design_excluded"] += 1
                continue
            (owned.append(c) if c["owned"] else controls.setdefault(lg.name, []).append(c))
    funnel["owned_eligible"] = len(owned)
    funnel["controls_eligible"] = sum(len(v) for v in controls.values())
    log(f"read {funnel['trials_read']} trials: {funnel['wild_battles']} wild battles, {funnel['under_catch_goal']} under a "
        f"catch goal, {funnel['unambiguous_new_goal']} under an unambiguous new-species goal ({funnel['owned']} with the "
        f"foe's species in the party), {funnel['design_excluded']} in design battles; {len(owned)} owned battles and "
        f"{funnel['controls_eligible']} control battles eligible")
    return {"sources": sources, "owned": owned, "controls": controls, "funnel": funnel}


# --------------------------------------------------------------------------------------
# Capture
# --------------------------------------------------------------------------------------


def point_id(c: Mapping[str, Any]) -> str:
    run = c["trial"].split("/")[-2]
    return f"{run[:15]}{'' if c['trial'].endswith('trial_1') else '_' + c['trial'].split('/')[-1]}_t{c['decision_turn']}"


MATCH_SECTIONS = frozenset({"What you know that matches now", "Things you guessed, not yet checked",
                            "Other things you know (names only)", "Other things you know"})


def prompt_difference(a: str, b: str, lines: Sequence[str]) -> tuple[str | None, bool]:
    """(why B's prompt is not A's with the catch lines in its facts, or None; whether the matched memory differs)."""
    sa, sb = dp.pb.sections_of(a), dp.pb.sections_of(b)
    fa, fb = sa.get("Facts"), sb.get("Facts")
    if fa is None or fb is None:
        return "a prompt has no Facts section", False
    got = fb.split("\n")
    for line in lines:
        if line not in got:
            return f"B's facts lack the line {line!r}", False
        got.remove(line)
    if got != fa.split("\n") or any(line in fa for line in lines):
        return "B's facts are not A's with the catch lines added", False
    d = dp.pb.section_diff(a, b)
    other = (set(d["only_in_first"]) | set(d["only_in_second"]) | set(d["changed"])) - MATCH_SECTIONS - {"Facts"}
    if other:
        return f"B's prompt differs from A's beyond the facts, in {sorted(other)}", True
    la, lb = dp.ps.split_prompt(a), dp.ps.split_prompt(b)
    if (la.system, la.tail, la.image_size) != (lb.system, lb.tail, lb.image_size):
        return "B's prompt differs from A's outside the sections before the picture", True
    return None, bool((set(d["changed"]) | set(d["only_in_first"]) | set(d["only_in_second"])) & MATCH_SECTIONS)


def capture(c: Mapping[str, Any], arms: Mapping[str, Any], cp: tuple[int, Path], logged: Mapping[int, Mapping[str, Any]],
            out: Path, work: Path, *, role: str, factory=None) -> tuple[dict[str, Any] | None, str | None]:
    first, d = cp[0] + 1, int(c["decision_turn"])
    replies = dp.replies_by_turn(logged, first, d)
    pid = point_id(c)
    got: dict[str, dict[str, Any]] = {}
    for arm, cfg in arms.items():
        tracker = dp.TurnTracker()
        model = dp.TurnReplayModel(replies, tracker)
        t0 = time.monotonic()
        trial = dp.play(cfg, cp[1], model, tracker, d - first + 1, work / arm, factory=factory,
                        tags={"probe": "catch_facts", "arm": arm})
        secs = time.monotonic() - t0
        recs = dp.read_records(trial)
        why = dp.aligned(recs, logged, first, d)
        if why:
            return None, f"{arm}: {why}"
        rd = recs[d]
        diff = dp.same_game(rd.get("facts") or {}, logged[d].get("facts") or {})
        if diff:
            return None, f"{arm}: the decision turn's game differs from the log ({diff[:160]})"
        cf = (rd.get("extra") or {}).get("catch_facts") or {}
        if cf.get("screen") != "first" or "new" not in (cf.get("cases") or ()):
            return None, f"{arm}: the replay's catch facts at turn {d} are not a first prompt under a new-species goal ({cf.get('screen')}, {cf.get('cases')})"
        if bool(cf.get("shown")) != (arm == "B"):
            return None, f"{arm}: the lines were {'shown' if cf.get('shown') else 'not shown'}"
        lines = list(cf.get("lines") or ())
        rx = OWNED_LINE if role == "owned" else UNOWNED_LINE
        if not any(rx.match(l) for l in lines):
            return None, f"{arm}: the harness does not read the foe as {'owned' if role == 'owned' else 'not owned and never caught'} ({lines})"
        state = dp.keep_state(trial, cp[1], first, d, out / "states" / pid, f"{arm}.state")
        png = dp.upscaled_frame(trial, d, cfg)
        frame = None
        if png is not None:
            fp = out / "frames" / f"{pid}_{arm}.png"
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_bytes(png)
            frame = str(fp.relative_to(out))
        got[arm] = {"prompt": rd["prompt"], "prompt_sha1": dp.sha1_text(rd["prompt"]), "lines": lines,
                    "state": str(Path(state).relative_to(out)), "frame": frame, "replay_s": round(secs, 2),
                    "facts": rd.get("facts") or {}}
    problem, followed = prompt_difference(got["A"]["prompt"], got["B"]["prompt"], got["B"]["lines"])
    if problem:
        return None, problem
    point = {"id": pid, "role": role, "trial": c["trial"], "battle": c["battle"], "battle_turns": c["battle_turns"],
             "checkpoint": {"turn": cp[0], "path": str(cp[1]), "files": dp.bp.file_set(cp[1])},
             "first_turn": first, "decision_turn": d, "turn": d, "foe": c["foe"], "party": c["party"], "goals": c["goals"],
             "cases": c["cases"], "lines": got["B"]["lines"], "balls": balls(got["A"]["facts"]),
             "logged_model_turns": c["model_turns"], "logged_ball": c["logged_ball"],
             "location": (got["A"]["facts"] or {}).get("location"), "memory_match_changed": followed,
             "arms": {a: {k: v for k, v in g.items() if k not in ("facts", "lines")} for a, g in got.items()}}
    return point, None


def _try(c, cfgs, logged, cps, out, *, max_replay, role, factory) -> tuple[dict[str, Any] | None, str, bool]:
    """(point or None, why, restorable)."""
    d = int(c["decision_turn"])
    cp, why = dp.pick_checkpoint(cps, d, max_replay)
    if cp is None:
        return None, why or "", False
    why = dp.window_problem(logged, cp[0] + 1, d - 1)
    if why:
        return None, why, False
    with dp.temp_dir(out / "work") as tmp:
        point, why = capture(c, cfgs, cp, logged, out, Path(tmp), role=role, factory=factory)
    if point is None:
        dp.forget_point(out, point_id(c))
    return point, why or "", True


def build(runs_root: Path, out: Path, model_path: Path, *, bench: bool, max_replay: int, expect_diff: int, rom: str,
          limit: int | None = None, only: str | None = None, controls: bool = True, rule: str = "strict", factory=None,
          log: Callable[[str], None] = print) -> dict[str, Any]:
    sel = select(runs_root, bench=bench, only=only, rule=rule, log=log)
    model_cfg = dp.model_config(model_path)
    funnel = dict(sel["funnel"])
    funnel.update(config_cannot_carry=0, restorable=0, not_restorable=0, not_reproduced=0, used=0,
                  controls_tried=0, controls_used=0, owned_without_control=0)
    configs: dict[str, dict[str, Any]] = {}
    logs: dict[str, dict[int, dict[str, Any]]] = {}
    points: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    used_controls: set[tuple[str, int]] = set()
    owned = sel["owned"][:limit] if limit is not None else sel["owned"]
    if limit is not None:
        funnel["limited_to"] = limit

    def arms_for(name: str) -> dict[str, Any]:
        if name not in configs:
            try:
                a, diff = dp.derive_arms(dp.load_run_config(Path(runs_root) / name), model_cfg, SWITCH, rom=rom, both=BOTH,
                                         expect_diff=expect_diff)
                configs[name] = {"arms": a, "diff": diff}
            except Exception as exc:  # noqa: BLE001
                configs[name] = {"error": f"{type(exc).__name__}: {exc}"}
        return configs[name]

    def logged_of(name: str) -> dict[int, dict[str, Any]]:
        if name not in logs:
            logs[name] = dp.read_log(Path(runs_root) / name).by_turn
        return logs[name]

    for c in owned:
        name = c["trial"]
        cfg = arms_for(name)
        key = f"{name}#b{c['battle']}"
        if "error" in cfg:
            funnel["config_cannot_carry"] += 1
            dropped.append({"battle": key, "why": cfg["error"]})
            continue
        cps = dp.checkpoints(Path(runs_root) / name)
        point, why, restorable = _try(c, cfg["arms"], logged_of(name), cps, out, max_replay=max_replay, role="owned", factory=factory)
        funnel["restorable" if restorable else "not_restorable"] += 1
        if point is None:
            funnel["not_reproduced"] += restorable
            dropped.append({"battle": key, "why": why})
            log(f"  {key}: dropped ({why[:200]})")
            continue
        point.update(config_diff=cfg["diff"], config_sha1={a: dp.flat_sha1(x) for a, x in cfg["arms"].items()})
        funnel["used"] += 1
        points.append(point)
        log(f"  {key}: owned point {point['id']} (foe {point['foe']})")
        if not controls:
            continue
        pool = sorted((x for x in sel["controls"].get(name, []) if (name, x["battle"]) not in used_controls),
                      key=lambda x: (abs(int(x["decision_turn"]) - int(c["decision_turn"])), int(x["decision_turn"])))
        matched = None
        for x in pool:
            funnel["controls_tried"] += 1
            cpoint, cwhy, _ = _try(x, cfg["arms"], logged_of(name), cps, out, max_replay=max_replay, role="control", factory=factory)
            if cpoint is None:
                dropped.append({"battle": f"{name}#b{x['battle']}", "why": f"control: {cwhy}"})
                continue
            used_controls.add((name, x["battle"]))
            cpoint.update(config_diff=cfg["diff"], config_sha1={a: dp.flat_sha1(y) for a, y in cfg["arms"].items()},
                          matched_to=point["id"])
            point["control"] = cpoint["id"]
            matched = cpoint
            break
        if matched is None:
            funnel["owned_without_control"] += 1
        else:
            funnel["controls_used"] += 1
            points.append(matched)
            log(f"    control {matched['id']} (foe {matched['foe']})")
    shutil.rmtree(out / "work", ignore_errors=True)
    return {"made": dp.now(), "tool": "probe_catch_facts", "switch": SWITCH, "both": BOTH, "selector": SELECTOR,
            "goal_rule": rule,
            "design_turns": [list(x) for x in DESIGN_TURNS], "max_replay": max_replay, "expect_diff": expect_diff,
            "only": only, "limit": limit,
            "model": {"file": str(model_path), "name": model_cfg.model.name, "base_url": model_cfg.model.base_url},
            "sources": sel["sources"], "funnel": funnel, "points": points, "dropped": dropped}


# --------------------------------------------------------------------------------------
# Rollouts
# --------------------------------------------------------------------------------------


def seed_for(k: int) -> Callable[[int, int], int]:
    from harness.core.loop import call_seed
    return lambda turn, i: call_seed(SEED_BASE, turn, 16 * k + i)


def measure(records: Mapping[int, Mapping[str, Any]], live_turns: Sequence[int]) -> dict[str, Any]:
    """What a rollout's model turns did: balls spent (the Poké Balls pocket before a turn against the next turn's
    record), whether the battle ended, whether a reasoning claims a full party."""
    spent = 0
    per_turn = []
    claims = 0
    caught = False
    ended = None
    for t in live_turns:
        r, nxt = records.get(t) or {}, records.get(t + 1)
        before = balls(r.get("facts"))
        after = balls((nxt or {}).get("facts")) if nxt is not None else None
        n = (before - after) if before is not None and after is not None and before > after else 0
        spent += n
        if FULL_CLAIM.search(dp.reasoning_of(r)):
            claims += 1
        if "caught" in (r.get("milestones_new") or []) or "Gotcha" in json.dumps((r.get("extra") or {}).get("seen_text") or []):
            caught = True
        if nxt is not None and (nxt.get("facts") or {}).get("mode") != dp.BATTLE and ended is None:
            ended = t
        per_turn.append({"turn": t, "balls_before": before, "balls_after": after, "actions": r.get("actions"),
                         "feedback": (r.get("feedback") or "")[:400], "invalid": r.get("invalid_reason"), "skipped": bool(r.get("skipped"))})
    return {"ball": spent > 0, "balls_spent": spent, "caught": caught, "battle_ended_after": ended,
            "full_party_claims": claims, "turns": per_turn}


class Probe:
    def __init__(self, points_data: Mapping[str, Any], out: Path, runs_root: Path, model_path: Path, *, rollouts: int,
                 decisions: int, rom: str, resume: bool, check: bool = True, log: Callable[[str], None] = print):
        self.points_data, self.out, self.log = points_data, Path(out), log
        self.points = points_data["points"]
        self.rollouts, self.decisions, self.rom = rollouts, decisions, rom
        self.runs_root = Path(runs_root)
        self.model_cfg = dp.model_config(model_path)
        self.configs: dict[str, dict[str, Any]] = {}
        for p in self.points:
            if p["trial"] not in self.configs:
                arms, _diff = dp.derive_arms(dp.load_run_config(self.runs_root / p["trial"]), self.model_cfg, SWITCH, rom=rom,
                                             both=BOTH, expect_diff=points_data["expect_diff"])
                if {a: dp.flat_sha1(x) for a, x in arms.items()} != p.get("config_sha1"):
                    raise dp.ProbeError(f"{p['trial']}: the arm configs are not the ones points.json was made with "
                                        "(another --model, or the run's config changed): --rebuild")
                self.configs[p["trial"]] = arms
        header = {"version": 1, "tool": "probe_catch_facts", "switch": SWITCH, "model": self.model_cfg.model.name,
                  "base_url": self.model_cfg.model.base_url, "model_file": str(model_path), "rollouts": rollouts,
                  "decisions": decisions, "arms": ["A", "B"], "bar": BAR_TEXT,
                  "manifest_sha1": dp.manifest_sha1(points_data), "points": [p["id"] for p in self.points]}
        self.results = dp.Results(self.out / "results.json", header, resume=resume, check=check, log=log)

    def plan(self) -> list[tuple[dict[str, Any], str, int]]:
        out = []
        for k in range(self.rollouts):
            for p in self.points:
                for arm in ("A", "B"):
                    out.append((p, arm, k))
        return out

    def todo(self):
        done = self.results.done()
        return [t for t in self.plan() if (t[0]["id"], t[1], t[2]) not in done]

    def rollout(self, p: Mapping[str, Any], arm: str, k: int, client, *, factory=None, sleep=time.sleep) -> dict[str, Any]:
        cfg = self.configs[p["trial"]][arm]
        logged = self._logged(p["trial"])
        d, first = int(p["decision_turn"]), int(p["first_turn"])
        replies = dp.replies_by_turn(logged, first, d - 1) if d > first else {}
        tracker = dp.TurnTracker()
        model = dp.HybridModel(replies, tracker, live_from=d, client=client, config=cfg, decisions=self.decisions,
                               seed_for=seed_for(k), keep_going=lambda tr: tr.mode == dp.BATTLE, sleep=sleep, log=self.log)
        t0 = time.monotonic()
        with tempfile.TemporaryDirectory(dir=str(self._work())) as tmp:
            played = dp.play(cfg, Path(p["checkpoint"]["path"]), model, tracker, (d - first) + self.decisions + 1, Path(tmp),
                             factory=factory, should_stop=lambda: model.done, tags={"probe": "catch_facts", "arm": arm, "k": k})
            recs = dp.read_records(played)
        item: dict[str, Any] = {"point": p["id"], "role": p["role"], "turn": d, "arm": arm, "k": k,
                                "calls": model.calls, "live_turns": model.live_turns, "seconds": round(time.monotonic() - t0, 1)}
        if model.error:
            item["error"] = model.error
            return item
        prompt = (recs.get(d) or {}).get("prompt")
        item["prompt_matches"] = prompt is not None and dp.sha1_text(prompt) == p["arms"][arm]["prompt_sha1"]
        why = dp.aligned(recs, logged, first, d - 1) if d > first else None
        item["aligned"] = why is None
        item.update(measure(recs, model.live_turns))
        item["scorable"] = bool(item["prompt_matches"] and item["aligned"] and model.live_turns)
        return item

    def _logged(self, name: str) -> dict[int, dict[str, Any]]:
        cache = self.__dict__.setdefault("_logs", {})
        if name not in cache:
            cache.clear()                      # one trial's log at a time: they can be large
            cache[name] = dp.read_log(self.runs_root / name).by_turn
        return cache[name]

    def _work(self) -> Path:
        w = self.out / "work"
        w.mkdir(parents=True, exist_ok=True)
        return w

    def run(self, client, *, factory=None, sleep=time.sleep, stop_after: int | None = None) -> int:
        todo, total = self.todo(), len(self.plan())
        self.log(f"{total - len(todo)} of {total} rollouts already in {self.results.path}; {len(todo)} to go")
        self.results.save()
        streak = 0
        for i, (p, arm, k) in enumerate(todo):
            if stop_after is not None and i >= stop_after:
                return 3
            item = self.rollout(p, arm, k, client, factory=factory, sleep=sleep)
            streak = streak + 1 if item.get("error") else 0
            self.results.add(item)
            self.log(f"[{total - len(todo) + i + 1}/{total}] {p['id']} ({p['role']}) {arm} k{k}: "
                     + (f"ERROR {item['error']}" if item.get("error") else
                        f"ball={item.get('ball')} spent {item.get('balls_spent')} in {len(item['live_turns'])} turns, {len(item['calls'])} calls"))
            if streak >= dp.MAX_CONSECUTIVE_ERRORS:
                self.log(f"{streak} rollouts in a row failed: stopping. Is the server up? Go on with --resume.")
                return 1
        shutil.rmtree(self.out / "work", ignore_errors=True)
        self.results.data["finished"] = dp.now()
        self.results.save()
        return 0


# --------------------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------------------


def per_battle(items: Sequence[Mapping[str, Any]], role: str, measure_key: str = "ball") -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, list[bool]]] = {}
    for i in items:
        if i.get("error") or not i.get("scorable") or i.get("role") != role:
            continue
        out.setdefault(i["point"], {}).setdefault(i["arm"], []).append(bool(i.get(measure_key)))
    return {p: {a: sum(x) / len(x) for a, x in arms.items() if x} for p, arms in out.items()}


def paired(items, role: str, seed: int = BOOT_SEED) -> dict[str, Any]:
    shares = per_battle(items, role)
    both = [s for s in shares.values() if "A" in s and "B" in s]
    diffs = [s["B"] - s["A"] for s in both]
    return {"battles": len(diffs), "A": dp.mean([s["A"] for s in both]), "B": dp.mean([s["B"] for s in both]),
            "diff": dp.mean(diffs), "ci": dp.paired_interval(diffs, seed=seed), "sign": dp.sign_counts(diffs)}


def funnel_text(f: Mapping[str, Any]) -> list[str]:
    nu = ", ".join(f"{v} {k}" for k, v in (f.get("not_unambiguous") or {}).items())
    return [f"Funnel (goal rule {f.get('goal_rule', 'strict')}): {f.get('wild_battles')} wild battles in {f.get('trials_read')} finished trials ({f.get('trials_unfinished_skipped', 0)} still being played not read) -> {f.get('under_catch_goal')} under a "
            f"catch goal -> {f.get('unambiguous_new_goal')} under an unambiguous new-species goal (left out: {nu or 'none'}) -> "
            f"{f.get('owned')} with the foe's species in the party, {f.get('unowned')} without -> minus {f.get('design_excluded')} "
            f"in design battles -> {f.get('owned_eligible')} owned battles eligible"
            + (f" (limited to the first {f['limited_to']})" if f.get("limited_to") else "")
            + f" -> {f.get('config_cannot_carry')} whose config cannot carry the switch -> {f.get('restorable')} restorable "
            f"({f.get('not_restorable')} not) -> {f.get('not_reproduced')} not reproduced -> {f.get('used')} used; controls: "
            f"{f.get('controls_eligible')} eligible, {f.get('controls_tried')} tried, {f.get('controls_used')} matched, "
            f"{f.get('owned_without_control')} owned battles without one."]


def format_report(data: Mapping[str, Any], points_data: Mapping[str, Any], canned: bool = False) -> str:
    items = [i for i in data["items"] if not i.get("error")]
    out = [f"WP8.53 catch_facts (owned-foe arm) replay probe{' [canned replies: a test of the machinery, not a result]' if canned else ''}: "
           f"{len(items)} rollouts, model {data.get('model')}", ""]
    out += funnel_text(points_data.get("funnel") or {}) + ["", BAR_TEXT, ""]
    out += ["| role | arm | rollouts | scorable | ball spent | caught | full-party claims | model calls |", "|---|---|---|---|---|---|---|---|"]
    for role in ("owned", "control"):
        for arm in ("A", "B"):
            its = [i for i in items if i.get("role") == role and i["arm"] == arm]
            sc_ = [i for i in its if i.get("scorable")]
            out.append(f"| {role} | {arm} | {len(its)} | {len(sc_)} | {sum(bool(i.get('ball')) for i in sc_)} | "
                       f"{sum(bool(i.get('caught')) for i in sc_)} | {sum(int(i.get('full_party_claims') or 0) for i in sc_)} | "
                       f"{sum(len(i.get('calls') or ()) for i in its)} |")
    po, pc = paired(items, "owned"), paired(items, "control")
    ci = po["ci"]
    out += ["", f"owned: ball spent per battle A {dp.pct(po['A'])}%, B {dp.pct(po['B'])}%, B minus A {dp.pct(po['diff'])} points over "
            f"{po['battles']} battles; paired 95% interval " + ("-" if ci is None else f"{100 * ci[0]:+.1f} to {100 * ci[1]:+.1f}")
            + f"; battles B lower {po['sign']['minus']}, higher {po['sign']['plus']}, equal {po['sign']['same']}, sign test p = {po['sign']['p']:.4f}",
            f"control (guard): B minus A {dp.pct(pc['diff'])} points over {pc['battles']} battles"
            + ("" if pc["ci"] is None else f" (95% {100 * pc['ci'][0]:+.1f} to {100 * pc['ci'][1]:+.1f})")]
    if canned:
        out.append("(canned: no verdict)")
    elif po["battles"] < MIN_BATTLES:
        out.append(f"**Unproven: {po['battles']} owned battles, fewer than {MIN_BATTLES}.**")
    else:
        met = po["diff"] is not None and po["diff"] <= BAR + 1e-12 and ci is not None and ci[1] < 0
        guard = pc["diff"] is None or pc["diff"] >= GUARD - 1e-12
        out.append(("**Bar met" if met else "**Bar not met") + ("; guard holds.**" if guard else "; guard broken.**")
                   + ("" if pc["diff"] is not None else " (no control battles)"))
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------------------
# Dry run and command
# --------------------------------------------------------------------------------------


def estimate(points: Sequence[Mapping[str, Any]], rollouts: int, decisions: int, sec_per_call: float, replay_s: float) -> dict[str, Any]:
    """Calls: each rollout asks for at most ``decisions`` turns, expected as many as the logged battle had (capped)."""
    upper = expected = 0
    for p in points:
        upper += 2 * rollouts * decisions
        expected += 2 * rollouts * min(decisions, int(p.get("logged_model_turns") or decisions))
    return {"rollouts": 2 * rollouts * len(points), "calls_upper": upper, "calls_expected": expected,
            "hours": (expected * sec_per_call + 2 * rollouts * len(points) * replay_s) / 3600}


def dry_run(probe: Probe, sec_per_call: float, dry_points: int, *, factory=None, out=print) -> int:
    pts = probe.points
    bad = 0
    out("\n".join(funnel_text(probe.points_data["funnel"])))
    for p in pts:
        out(f"  {p['id']:<26} {p['role']:<7} {p['trial']} T{p['decision_turn']} at {p['location']}: foe {p['foe']}, party "
            f"{len(p['party'])}, replay from T{p['checkpoint']['turn']} ({p['arms']['A'].get('replay_s')} s); B adds: "
            + " | ".join(p["lines"]))
        problem, _ = prompt_difference(p["arms"]["A"]["prompt"], p["arms"]["B"]["prompt"], p["lines"])
        if problem:
            bad += 1
            out(f"    {problem}")
    for d in probe.points_data.get("dropped", [])[:40]:
        out(f"  dropped: {json.dumps(d)[:240]}")
    diffs = {tuple(p.get("config_diff") or ()) for p in pts}
    out(f"Config differences between the arms, over {len(probe.configs)} source configs: {sorted(diffs)}")
    bad += any(d != ("help." + SWITCH,) for d in diffs)
    some = pts[:dry_points]
    if some:
        with tempfile.TemporaryDirectory() as tmp:
            shadow = Path(tmp)
            for sub in ("states", "frames"):
                dp.copy_tree(probe.out / sub, shadow / sub)
            quiet = lambda _s: None   # noqa: E731
            p1 = Probe.__new__(Probe)
            p1.__dict__.update(probe.__dict__)
            p1.points, p1.out, p1.log, p1.rollouts = some, shadow, quiet, 1
            p1.results = dp.Results(shadow / "results.json", {**probe.results.data, "items": []}, resume=False, check=False)
            n = len(p1.plan())
            c1 = p1.run(dp.CannedClient(CANNED), factory=factory, sleep=lambda s: None, stop_after=max(1, n // 2))
            p2 = Probe.__new__(Probe)
            p2.__dict__.update(p1.__dict__)
            p2.results = dp.Results(shadow / "results.json", {"manifest_sha1": probe.results.data["manifest_sha1"]}, resume=True, log=quiet)
            c2 = p2.run(dp.CannedClient(CANNED), factory=factory, sleep=lambda s: None)
            data = json.loads((shadow / "results.json").read_text(encoding="utf-8"))
            keys = [(i["point"], i["arm"], i["k"]) for i in data["items"]]
            secs = [i.get("seconds") or 0 for i in data["items"]]
            out(f"\nCanned rollouts on {len(some)} points: stopped after {max(1, n // 2)} (code {c1}), resumed (code {c2}); "
                f"{len(keys)} rollouts, {len(set(keys))} distinct, {n} planned; prompts as captured "
                f"{sum(bool(i.get('prompt_matches')) for i in data['items'])}/{len(keys)}; seconds a rollout "
                f"{min(secs):.0f} to {max(secs):.0f}.")
            for i in data["items"]:
                out(f"  {i['point']} {i['arm']}: live turns {i.get('live_turns')}, ball {i.get('ball')}, "
                    f"aligned {i.get('aligned')}, prompt as captured {i.get('prompt_matches')}")
            out(format_report(data, probe.points_data, canned=True))
            bad += len(keys) != n or len(set(keys)) != n or not all(i.get("prompt_matches") for i in data["items"])
            replay_s = sum(secs) / len(secs) if secs else 20.0
    else:
        replay_s = 20.0
    owned = [p for p in pts if p["role"] == "owned"]
    est = estimate(pts, probe.rollouts, probe.decisions, sec_per_call, replay_s)
    out(f"{len(owned)} owned and {len(pts) - len(owned)} control battles x 2 arms x {probe.rollouts} rollouts = {est['rollouts']} "
        f"rollouts; at most {est['calls_upper']} calls, about {est['calls_expected']} expected (the logged battles' lengths); "
        f"at ~{sec_per_call:.0f} s a call and ~{replay_s:.0f} s of replay a rollout, about {est['hours']:.1f} h. "
        f"Independent owned battles: {len(owned)} (bar needs {MIN_BATTLES}).")
    return 0 if bad == 0 else 1


def main(argv: list[str] | None = None, *, client=None, factory=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--model", required=True, help="a config whose [model] block samples (local Strata or hosted Qwen 4)")
    parser.add_argument("--rollouts", type=int, default=3, help="rollouts per battle and arm")
    parser.add_argument("--decisions", type=int, default=3, help="model turns per rollout (while the battle lasts)")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--runs", default=str(ROOT / "runs"))
    parser.add_argument("--no-bench", action="store_true")
    parser.add_argument("--trials", help="a glob over trial names (<run>/trial_N, bench/<run>/trial_N): read only these")
    parser.add_argument("--max-replay", type=int, default=60)
    parser.add_argument("--expect-diff", type=int, default=1)
    parser.add_argument("--limit", type=int, help="capture only the first N owned battles (a trial of the build)")
    parser.add_argument("--no-controls", action="store_true", help="capture no matched controls")
    parser.add_argument("--goal-rule", default="strict", choices=GOAL_RULES,
                        help="how a goal to fill the party counts (default strict: it makes the battle ambiguous)")
    parser.add_argument("--rom")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--dry-points", type=int, default=2, help="points the dry run plays canned rollouts on")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--select-only", action="store_true")
    parser.add_argument("--sec-per-call", type=float, default=SEC_PER_CALL)
    args = parser.parse_args(argv)
    out, runs_root, rom = Path(args.out), Path(args.runs), dp.default_rom(args.rom)
    try:
        if args.report:
            pdata = json.loads((out / "points.json").read_text(encoding="utf-8"))
            print(format_report(json.loads((out / "results.json").read_text(encoding="utf-8")), pdata))
            return 0
        if args.select_only:
            sel = select(runs_root, bench=not args.no_bench, only=args.trials, rule=args.goal_rule)
            print(json.dumps(sel["funnel"], indent=1))
            return 0
        points_file = out / "points.json"
        if args.rebuild or not points_file.is_file():
            if not Path(rom).is_file():
                print(f"error: no ROM at {rom} (--rom or POKEMON_ROM): the points cannot be captured", file=sys.stderr)
                return 2
            out.mkdir(parents=True, exist_ok=True)
            data = build(runs_root, out, Path(args.model), bench=not args.no_bench, max_replay=args.max_replay,
                         expect_diff=args.expect_diff, rom=rom, limit=args.limit, only=args.trials,
                         controls=not args.no_controls, rule=args.goal_rule, factory=factory)
            dp.bp.atomic_write(points_file, json.dumps(data, indent=1, ensure_ascii=False, default=str) + "\n")
            print(f"wrote {points_file}: {len(data['points'])} points, {len(data['dropped'])} dropped")
        pdata = json.loads(points_file.read_text(encoding="utf-8"))
        if not pdata["points"]:
            print("no decision points: nothing to probe", file=sys.stderr)
            print("\n".join(funnel_text(pdata.get("funnel") or {})))
            return 2
        bad = dp.verify_sources(pdata, runs_root)
        if bad:
            raise dp.ProbeError("source logs changed: " + "; ".join(bad[:5]) + " (--rebuild to select again)")
        for p in pdata["points"]:
            probs = dp.bp.files_problems(Path(p["checkpoint"]["path"]), p["checkpoint"]["files"])
            if probs:
                raise dp.ProbeError(f"{p['id']}: its checkpoint changed: {'; '.join(probs[:3])}")
        probe = Probe(pdata, out, runs_root, Path(args.model), rollouts=args.rollouts, decisions=args.decisions, rom=rom,
                      resume=args.resume and not args.dry_run, check=not args.dry_run)
        if args.dry_run:
            return dry_run(probe, args.sec_per_call, args.dry_points, factory=factory)
    except (dp.ProbeError, FileExistsError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if client is None:
        from harness.core.model_client import ModelClient
        client = ModelClient(probe.model_cfg.model)
    try:
        code = probe.run(client, factory=factory)
    except KeyboardInterrupt:
        print(f"\nstopped; rollouts are in {probe.results.path}; go on with --resume", file=sys.stderr)
        return 130
    print()
    print(format_report(probe.results.data, pdata))
    return code


if __name__ == "__main__":
    sys.exit(main())
