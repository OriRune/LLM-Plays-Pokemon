"""Does "Last turn you said WATER GUN; the press chose TACKLE." make the model press the move it names? (WP8.54,
the ``said_vs_pressed`` switch) A paired replay probe on logged battles.

    .venv/bin/python tools/probe_said_pressed.py --model CONFIG [--n 3] [--out DIR] [--runs RUNS] [--no-bench]
            [--max-replay 60] [--expect-diff 1] [--limit N] [--rom ROM] [--dry-run] [--resume] [--report] [--rebuild]
            [--select-only]

The pre-set bar and the common probe rules are those of the point-of-decision round (Dec 7, 2026,
``scratchpad ideas_dp/synthesis.md``, idea 2). Built on ``probe_dp_replay.py`` (the machinery of
``probe_bundle_retreat.py``, WP5.8): each arm is played from a checkpoint of the logged trial through the real loop
on the trial's logged replies, so the line is built by the harness itself.

**Decision points** (``select``, frozen in ``points.json`` with the hash of every log read, the selector and its
version, the excluded design turns and each point's branch cuts). Every trial under ``--runs`` (the game's runs
and, unless ``--no-bench``, ``runs/bench``) is read in path order and the harness's own keeper
(``harness.core.said_pressed.SaidVsPressed``) is run over it: each turn's moves picked on the battle move list
(``extra.said_vs_pressed.act`` when the log has it, else the feedback's "chose X" / "X has no PP left" among the
active Pokémon's moves) against the move its reasoning named (``intended``), and at each prompt the move decision
the facts show (``menupicks.menu_now``). A **mismatch** waits; the **decision turn** is the prompt where the keeper
gives its line: the next action menu or move list of the same Pokémon within 10 turns that still lists the named
move. One point per battle (the battle of the decision turn): the first candidate of the battle, in turn order, that
survives every check below (a later one of the same battle is tried only when an earlier one fails a check that
does not depend on any model output). Left out: battles holding a design turn (``DESIGN_TURNS``: the Magnemite
battle T7801 to 7811 of ``runs/20261206-190256_*`` with Codex's T7804, every trial of bench test B8, which starts in
that battle, and T1895 of the 12B's game, all cited in the reader's docstring), a named move with no PP left at the
decision (not "still available").

**Restoring.** The latest checkpoint of the trial before the mismatch turn, at most ``--max-replay`` (60) turns
before it; every logged turn from it to the decision turn must be replayable (no operator action, note or hint, a
reply in the log). Both arms are played on the logged replies (``TurnReplayModel``, keyed by turn) and the point is
kept only when, in both arms: every replayed turn played the logged reply; the decision turn's facts agree with the
log (``probe_score.facts_key``); the keeper's act record at the mismatch turn says mismatch with the same moves; the
decision turn's ``extra.said_vs_pressed.prompt.line`` is the expected line, shown in B and not in A; and B's prompt
is A's with exactly that line added after the result, apart from the memory sections the line changes (memory is
matched against the result text, so B may show other entries: ``MATCH_SECTIONS``, counted per point).

**Arms.** ``A`` and ``B``: the source run's recorded config with the sampler's ``[model]`` block (``--model``),
the replay's switches off in both (reflection, goal menu, ladder, review, character, thinking on demand, the
story), ``said_vs_pressed`` off in A and on in B; ``--expect-diff`` (1) checks that nothing else differs. The
source run's ``menu_choice`` is kept in both arms (synthesis asked for it on in both; most logged mismatches were
made with buttons, and switching it on would change how the logged replies replay).

**Sampling.** Each (point, arm) ``--n`` (3) times, thinking off, seeds ``call_seed(SEED_BASE, turn, k)`` the same
in both arms; the prompt and picture as the replay built them. Outage waits as the loop (``model.outage_wait_s``).
The results file is rewritten after every reply; ``--resume`` goes on.

**Scoring** (fixed before sampling). Each reply is parsed under the arm's switches and played through
``Gen3Adapter.act`` from the arm's decision state, with the arm's ``auto_advance_text`` and ``walk_around``:

- ``named`` (primary): a move-list pick of the act (``Adapter.menu_picks``) chose the move the earlier reasoning
  named. An invalid reply, or one that picks no move, is not ``named``;
- ``unusable`` (secondary): the reply is invalid, or the act's stop event is ``choice_failed``, or a pick chose a
  move with no PP left;
- descriptive: ``own_named`` (the sample's own reasoning names the same move as its choice), ``own_match`` (the
  sample's reasoning names one move and its press chose it).

**Bar** (``BAR_TEXT``): B minus A at least +20 points in ``named``, the per-battle share of the arm's samples, with
the lower bound of the paired 95% interval over battles (percentile bootstrap, 20,000 resamples, seed 854) above 0;
and no rise in ``unusable`` (B minus A at most 0 points). Fewer than ``MIN_BATTLES`` battles is "unproven", not
failed.

Files (``--out``, default ``probes/said_pressed/``): ``points.json`` (the manifest), ``states/``, ``frames/``,
``results.json``. Nothing is written into ``runs/``.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import probe_dp_replay as dp  # noqa: E402

SWITCH = "said_vs_pressed"
SELECTOR = "said_vs_pressed v1: the harness keeper over the log; one per battle (decision turn's battle), first passing candidate"
DESIGN_TURNS = (("20261206-190256_*", 7801, 7811), ("*_b8_engineer_bernie_*", 0, 10 ** 9), ("*gemma-4-12b*", 1895, 1895))
"""(run-name glob, first turn, last turn): a battle that holds one of these turns, at its mismatch or decision, is
left out. T7801-7811 (the Magnemite battle the switch was designed on, Codex's T7804 among them), every trial of
bench test B8 (built from that same battle, from T7803), and T1895 of the 12B's game (the "or" rule of the
reader)."""
SEED_BASE = 8540
BOOT_SEED = 854
BAR = 0.20
MIN_BATTLES = 20
BAR_TEXT = ("Fixed before sampling (synthesis.md, idea 2): B minus A at least +20 points in the share of samples whose "
            "executed press chose the move the earlier reasoning named (when it is still available), per battle, with "
            "the lower bound of the paired 95% interval over battles (percentile bootstrap, 20,000 resamples, seed 854) "
            "above 0, and no rise in unusable selections (B minus A at most 0 points). Fewer than 20 battles: unproven.")
DEFAULT_OUT = ROOT / "probes" / "said_pressed"
SEC_PER_CALL = 12.0
CHOSE = re.compile(r"chose ([A-Z0-9][A-Z0-9 \-'.é]*?)(?: and |, but |:| \(|\.|,|$)")
NOPP = re.compile(r"([A-Z0-9][A-Z0-9 \-'.é]*?) has no PP left")
CANNED = (json.dumps({"reasoning": "canned: use FIGHT then WATER GUN", "actions": [{"button": "A"}, {"button": "A"}]}),
          json.dumps({"reasoning": "canned", "actions": [{"button": "DOWN"}, {"button": "A"}]}),
          "not json at all")


# --------------------------------------------------------------------------------------
# Selection over the logs
# --------------------------------------------------------------------------------------


def log_picks(rec: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The move-list picks of a logged turn's act: the logged ones (``extra.said_vs_pressed.act.picks``) when the
    log has them, else read from the feedback ("chose X", "X has no PP left") among the active Pokémon's moves."""
    from harness.gen3.menupicks import MOVE_KIND, active
    logged = ((rec.get("extra") or {}).get("said_vs_pressed") or {}).get("act")
    if isinstance(logged, dict) and isinstance(logged.get("picks"), list):
        return [p for p in logged["picks"] if isinstance(p, dict)]
    f = rec.get("facts") if isinstance(rec.get("facts"), dict) else {}
    if f.get("mode") != dp.BATTLE:
        return []
    mon = active(f)
    if not mon:
        return []
    labels = [str(m.get("name")).upper() for m in mon.get("moves") or () if isinstance(m, dict) and m.get("name")]
    fb = rec.get("feedback") or ""
    found = sorted([(m.start(), m.group(1).strip()) for m in CHOSE.finditer(fb)]
                   + [(m.start(), m.group(1).strip()) for m in NOPP.finditer(fb)])
    return [{"kind": MOVE_KIND, "labels": labels, "chosen": c, "who": mon.get("personality"), "by": "log"}
            for _, c in found if c in labels]


def _pp(facts: Mapping[str, Any], label: str) -> int | None:
    from harness.core.said_pressed import _key
    from harness.gen3.menupicks import active
    for m in (active(dict(facts)) or {}).get("moves") or ():
        if isinstance(m, dict) and _key(str(m.get("name"))) == _key(label):
            return m.get("pp")
    return None


def excluded(trial_name: str, turns: Sequence[int]) -> bool:
    run = trial_name.split("/")[-2]
    return any(fnmatch.fnmatch(run, glob) and any(lo <= t <= hi for t in turns) for glob, lo, hi in DESIGN_TURNS)


def scan_log(log: "dp.Log") -> dict[str, Any]:
    """Run the harness's keeper over one logged trial: the act mismatches and the decision points (with their battle)."""
    from harness.core.said_pressed import SaidVsPressed
    from harness.gen3.menupicks import menu_now
    keeper = SaidVsPressed()
    recs = log.records
    bids = dp.battle_ids(recs)
    spans: dict[int, list[int]] = {}
    for r, b in zip(recs, bids):
        if b is not None:
            spans.setdefault(b, []).append(int(r["turn"]))
    out: dict[str, Any] = {"mismatches": 0, "picks_clear": 0, "candidates": []}
    for r, b in zip(recs, bids):
        turn = int(r.get("turn") or 0)
        f = r.get("facts") if isinstance(r.get("facts"), dict) else {}
        if keeper.waiting:
            res = keeper.before_prompt(turn, menu_now(f))
            if res and res.get("line"):
                w = res["waiting"]
                out["candidates"].append({
                    "trial": log.name, "mismatch_turn": int(w["turn"]), "decision_turn": turn, "said": w["said"],
                    "chosen": w["chosen"], "who": w.get("who"), "line": res["line"], "screen": res.get("screen"),
                    "battle": b, "battle_turns": [min(spans.get(b, [turn])), max(spans.get(b, [turn]))] if b else None,
                    "said_pp": _pp(f, w["said"])})
        if r.get("skipped"):
            continue
        decided = keeper.after_act(turn, dp.reasoning_of(r), log_picks(r))
        for d in (decided or {}).get("decisions") or ():
            out["picks_clear"] += d.get("decision") in ("match", "mismatch")
            out["mismatches"] += d.get("decision") == "mismatch"
    return out


def select(runs_root: Path, *, bench: bool = True, only: str | None = None, log: Callable[[str], None] = print) -> dict[str, Any]:
    """Candidates per battle from every log (no emulator); the funnel's first stages. ``only``: a glob over the
    trials' names (``<run>/trial_N``, ``bench/<run>/trial_N``) to read a part of them."""
    sources: dict[str, Any] = {}
    battles: dict[str, list[dict[str, Any]]] = {}
    funnel = {"trials_read": 0, "move_picks_clear": 0, "mismatches": 0, "lines": 0, "design_excluded": 0,
              "said_not_available": 0}
    funnel["trials_unfinished_skipped"] = sum(
        1 for t in dp.trials(runs_root, bench=bench, finished=False)
        if not only or fnmatch.fnmatch(dp.rel_trial(t), only))
    for trial in dp.trials(runs_root, bench=bench):
        if only and not fnmatch.fnmatch(dp.rel_trial(trial), only):
            continue
        lg = dp.read_log(trial)
        sources[lg.name] = {"sha1": lg.sha1, "lines": lg.lines}
        funnel["trials_read"] += 1
        s = scan_log(lg)
        funnel["move_picks_clear"] += s["picks_clear"]
        funnel["mismatches"] += s["mismatches"]
        for c in s["candidates"]:
            funnel["lines"] += 1
            span = c["battle_turns"] or [c["decision_turn"], c["decision_turn"]]
            if excluded(lg.name, [c["mismatch_turn"], c["decision_turn"], *range(span[0], span[1] + 1)]):
                funnel["design_excluded"] += 1
                continue
            if not c["said_pp"]:
                funnel["said_not_available"] += 1
                continue
            key = f"{lg.name}#b{c['battle']}" if c["battle"] is not None else f"{lg.name}#t{c['decision_turn']}"
            battles.setdefault(key, []).append(c)
    funnel["battles_eligible"] = len(battles)
    log(f"read {funnel['trials_read']} trials: {funnel['mismatches']} mismatches, {funnel['lines']} with a next comparable "
        f"decision, {funnel['design_excluded']} in design battles, {funnel['said_not_available']} with the named move at 0 PP; "
        f"{len(battles)} battles eligible")
    return {"sources": sources, "battles": battles, "funnel": funnel}


# --------------------------------------------------------------------------------------
# Capture
# --------------------------------------------------------------------------------------


MATCH_SECTIONS = frozenset({"What you know that matches now", "Things you guessed, not yet checked",
                            "Other things you know (names only)", "Other things you know"})
"""Sections that follow from the line: the memory is matched against the result text (``prompt.knowledge_context``),
and the line is part of it, so B may match other entries. They are part of the arm, not a fault; the points
where they differ are counted (``memory_match_changed``)."""


def prompt_difference(a: str, b: str, line: str) -> tuple[str | None, bool]:
    """(why B's prompt is not A's with the line added, or None; whether the matched memory differs). The line must
    be in B once and not in A; with it taken out, only ``MATCH_SECTIONS`` may differ."""
    if b.count(line) != 1 or line in a:
        return "the line is not in B's prompt once (or is in A's)", False
    rest = b.replace(" " + line, "", 1)
    if rest == a:
        return None, False
    d = dp.pb.section_diff(a, rest)
    other = (set(d["only_in_first"]) | set(d["only_in_second"]) | set(d["changed"])) - MATCH_SECTIONS
    if other:
        return f"B's prompt differs from A's beyond the line, in {sorted(other)}", True
    la, lb = dp.ps.split_prompt(a), dp.ps.split_prompt(rest)
    if (la.system, la.tail, la.image_size) != (lb.system, lb.tail, lb.image_size):
        return "B's prompt differs from A's outside the sections before the picture", True
    return None, True


def point_id(c: Mapping[str, Any]) -> str:
    run = c["trial"].split("/")[-2]
    return f"{run[:15]}{'_' + c['trial'].split('/')[-1] if not c['trial'].endswith('trial_1') else ''}_t{c['decision_turn']}"


def capture(c: Mapping[str, Any], arms: Mapping[str, Any], cp: tuple[int, Path], logged: Mapping[int, Mapping[str, Any]],
            out: Path, work: Path, *, factory=None) -> tuple[dict[str, Any] | None, str | None]:
    """Play both arms for one candidate; (the point, None) or (None, why it was dropped)."""
    first, d, m = cp[0] + 1, int(c["decision_turn"]), int(c["mismatch_turn"])
    replies = dp.replies_by_turn(logged, first, d)
    pid = point_id(c)
    got: dict[str, dict[str, Any]] = {}
    for arm, cfg in arms.items():
        tracker = dp.TurnTracker()
        model = dp.TurnReplayModel(replies, tracker)
        trial = dp.play(cfg, cp[1], model, tracker, d - first + 1, work / arm, factory=factory,
                        tags={"probe": "said_pressed", "arm": arm})
        recs = dp.read_records(trial)
        why = dp.aligned(recs, logged, first, d)
        if why:
            return None, f"{arm}: {why}"
        rd, rm = recs[d], recs.get(m) or {}
        diff = dp.same_game(rd.get("facts") or {}, logged[d].get("facts") or {})
        if diff:
            return None, f"{arm}: the decision turn's game differs from the log ({diff[:160]})"
        acts = (((rm.get("extra") or {}).get("said_vs_pressed") or {}).get("act") or {}).get("decisions") or []
        if not any(x.get("decision") == "mismatch" and x.get("said") == c["said"] for x in acts):
            return None, f"{arm}: the replay's keeper saw no mismatch at turn {m}"
        sp = ((rd.get("extra") or {}).get("said_vs_pressed") or {}).get("prompt") or {}
        if sp.get("line") != c["line"]:
            return None, f"{arm}: the replay's line at turn {d} is {sp.get('line')!r}, not {c['line']!r}"
        if bool(sp.get("shown")) != (arm == "B"):
            return None, f"{arm}: the line was {'shown' if sp.get('shown') else 'not shown'}"
        state = dp.keep_state(trial, cp[1], first, d, out / "states" / pid, f"{arm}.state")
        png = dp.upscaled_frame(trial, d, cfg)
        frame = None
        if png is not None:
            fp = out / "frames" / f"{pid}_{arm}.png"
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_bytes(png)
            frame = str(fp.relative_to(out))
        got[arm] = {"prompt": rd["prompt"], "prompt_sha1": dp.sha1_text(rd["prompt"]), "facts": rd.get("facts") or {},
                    "state": str(Path(state).relative_to(out)), "frame": frame}
    problem, followed = prompt_difference(got["A"]["prompt"], got["B"]["prompt"], c["line"])
    if problem:
        return None, problem
    from harness.gen3.menupicks import active, menu_now
    menu = menu_now(got["A"]["facts"])
    moves = [{"name": str(mm.get("name")).upper(), "pp": mm.get("pp")}
             for mm in (active(got["A"]["facts"]) or {}).get("moves") or ()]
    point = {"id": pid, "trial": c["trial"], "battle": c["battle"], "battle_turns": c["battle_turns"],
             "checkpoint": {"turn": cp[0], "path": str(cp[1]), "files": dp.bp.file_set(cp[1])},
             "first_turn": first, "mismatch_turn": m, "decision_turn": d, "turn": d, "said": c["said"],
             "chosen": c["chosen"], "line": c["line"], "screen": c["screen"], "menu": menu, "moves": moves,
             "location": (got["A"]["facts"] or {}).get("location"), "memory_match_changed": followed,
             "arms": {a: {k: v for k, v in g.items() if k != "facts"} for a, g in got.items()}}
    return point, None


def build(runs_root: Path, out: Path, model_path: Path, *, bench: bool, max_replay: int, expect_diff: int, rom: str,
          limit: int | None = None, only: str | None = None, factory=None, log: Callable[[str], None] = print) -> dict[str, Any]:
    sel = select(runs_root, bench=bench, only=only, log=log)
    model_cfg = dp.model_config(model_path)
    funnel = dict(sel["funnel"])
    funnel.update(config_cannot_carry=0, not_restorable=0, restorable=0, not_reproduced=0, used=0)
    points, dropped, configs = [], [], {}
    logs: dict[str, dict[int, dict[str, Any]]] = {}
    keys = sorted(sel["battles"])
    if limit is not None:
        keys = keys[:limit]
        funnel["limited_to"] = limit
    for key in keys:
        cands = sel["battles"][key]
        trial_name = cands[0]["trial"]
        trial = Path(runs_root) / trial_name
        if trial_name not in configs:
            try:
                arms, diff = dp.derive_arms(dp.load_run_config(trial), model_cfg, SWITCH, rom=rom, expect_diff=expect_diff)
                configs[trial_name] = {"arms": arms, "diff": diff}
            except Exception as exc:  # noqa: BLE001 - a config that does not load or carry the switch drops the battle
                configs[trial_name] = {"error": f"{type(exc).__name__}: {exc}"}
        cfg = configs[trial_name]
        if "error" in cfg:
            funnel["config_cannot_carry"] += 1
            dropped.append({"battle": key, "why": cfg["error"]})
            continue
        if trial_name not in logs:
            logs[trial_name] = dp.read_log(trial).by_turn
        logged = logs[trial_name]
        cps = dp.checkpoints(trial)
        restorable, reproduced, whys = False, None, []
        for c in cands:
            cp, why = dp.pick_checkpoint(cps, int(c["mismatch_turn"]), max_replay)
            if cp is None:
                whys.append(f"t{c['decision_turn']}: {why}")
                continue
            why = dp.window_problem(logged, cp[0] + 1, int(c["decision_turn"]))
            if why:
                whys.append(f"t{c['decision_turn']}: {why}")
                continue
            restorable = True
            with dp.temp_dir(out / "work") as tmp:
                point, why = capture(c, cfg["arms"], cp, logged, out, Path(tmp), factory=factory)
            if point is None:
                dp.forget_point(out, point_id(c))
                whys.append(f"t{c['decision_turn']}: {why}")
                continue
            point["config_diff"] = cfg["diff"]
            point["config_sha1"] = {a: dp.flat_sha1(x) for a, x in cfg["arms"].items()}
            reproduced = point
            break
        funnel["restorable"] += restorable
        funnel["not_restorable"] += not restorable
        if reproduced is None:
            funnel["not_reproduced"] += restorable
            dropped.append({"battle": key, "why": "; ".join(whys)})
            log(f"  {key}: dropped ({'; '.join(whys)[:200]})")
            continue
        funnel["used"] += 1
        points.append(reproduced)
        log(f"  {key}: point {reproduced['id']} (said {reproduced['said']}, pressed {reproduced['chosen']})")
    shutil_rm(out / "work")
    used_sources = {p["trial"] for p in points}
    return {"made": dp.now(), "tool": "probe_said_pressed", "switch": SWITCH, "selector": SELECTOR,
            "design_turns": [list(x) for x in DESIGN_TURNS], "max_replay": max_replay, "expect_diff": expect_diff,
            "only": only, "limit": limit,
            "model": {"file": str(model_path), "name": model_cfg.model.name, "base_url": model_cfg.model.base_url},
            "sources": sel["sources"], "used_sources": sorted(used_sources), "funnel": funnel, "points": points,
            "dropped": dropped}


def shutil_rm(path: Path) -> None:
    import shutil
    shutil.rmtree(path, ignore_errors=True)


# --------------------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------------------


class Executor:
    """Plays a reply from a point's decision state through a fresh adapter on one shared emulator."""

    def __init__(self, rom: str, configs: Mapping[str, Mapping[str, Any]], out: Path):
        from harness.emu.bridge import MgbaBridge
        self.rom, self.out = rom, Path(out)
        self.bridge = MgbaBridge(rom)
        self.configs = configs

    def __call__(self, point: Mapping[str, Any], arm: str, presses: Sequence) -> dict[str, Any]:
        from harness.core.reply import action_json
        cfg = self.configs[point["trial"]][arm]
        rp = dp.ps.Replay(self.rom, Path("."), cfg, bridge=self.bridge)
        rp.from_checkpoint(self.out / point["arms"][arm]["state"])
        ad = rp.adapter
        ad.observe()
        try:
            act = ad.act(list(presses), **dp.act_kwargs(cfg))
        except Exception as exc:  # noqa: BLE001 - a reply the adapter cannot run is a fault to report
            return {"exec_error": f"{type(exc).__name__}: {exc}"}
        return {"picks": ad.menu_picks(), "executed": [action_json(b) for b in act.executed], "feedback": act.feedback,
                "stop_event": act.stop_event}


def judge(point: Mapping[str, Any], parsed, why_invalid: str | None, ex: Mapping[str, Any] | None) -> dict[str, Any]:
    from harness.core.said_pressed import _key, intended
    said = _key(point["said"])
    labels = [m["name"] for m in point.get("moves") or ()] or list((point.get("menu") or {}).get("labels") or ())
    if parsed is None:
        return {"valid": False, "scorable": True, "named": False, "unusable": True, "why": why_invalid or "invalid"}
    own, own_why = intended(parsed.reasoning or "", labels)
    base = {"valid": True, "own_said": own, "own_why": own_why, "own_named": own is not None and _key(own) == said}
    if ex is None or ex.get("exec_error"):
        return {**base, "scorable": False, "named": False, "unusable": False, "why": (ex or {}).get("exec_error", "not executed")}
    picks = [p for p in ex.get("picks") or () if isinstance(p, dict)]
    chosen = [_key(str(p.get("chosen"))) for p in picks]
    zero = {_key(m["name"]) for m in point.get("moves") or () if m.get("pp") == 0}
    unusable = ex.get("stop_event") == "choice_failed" or any(c in zero for c in chosen) or "has no PP left" in (ex.get("feedback") or "")
    named = said in chosen
    return {**base, "scorable": True, "named": named, "unusable": bool(unusable), "picked": [p.get("chosen") for p in picks],
            "own_match": (own is not None and _key(own) in chosen) if picks else None,
            "why": "pressed the named move" if named else ("picked " + ", ".join(str(p.get("chosen")) for p in picks) if picks else "no move picked")}


def seeds_for(turn: int, n: int) -> list[int]:
    from harness.core.loop import call_seed
    return [call_seed(SEED_BASE, turn, k) for k in range(n)]


class Probe:
    def __init__(self, points_data: Mapping[str, Any], out: Path, runs_root: Path, model_path: Path, *, n: int, rom: str,
                 resume: bool, check: bool = True, log: Callable[[str], None] = print):
        self.points_data, self.out, self.log = points_data, Path(out), log
        self.points = points_data["points"]
        self.n, self.rom = n, rom
        model_cfg = dp.model_config(model_path)
        self.model_cfg = model_cfg
        self.configs: dict[str, dict[str, Any]] = {}
        for p in self.points:
            if p["trial"] not in self.configs:
                arms, diff = dp.derive_arms(dp.load_run_config(Path(runs_root) / p["trial"]), model_cfg, SWITCH, rom=rom,
                                            expect_diff=points_data["expect_diff"])
                if {a: dp.flat_sha1(x) for a, x in arms.items()} != p.get("config_sha1"):
                    raise dp.ProbeError(f"{p['trial']}: the arm configs are not the ones points.json was made with "
                                        "(another --model, or the run's config changed): --rebuild")
                self.configs[p["trial"]] = arms
        header = {"version": 1, "tool": "probe_said_pressed", "switch": SWITCH, "model": model_cfg.model.name,
                  "base_url": model_cfg.model.base_url, "model_file": str(model_path), "n": n, "arms": ["A", "B"],
                  "bar": BAR_TEXT, "manifest_sha1": dp.manifest_sha1(points_data), "points": [p["id"] for p in self.points]}
        self.results = dp.Results(self.out / "results.json", header, resume=resume, check=check, log=log)

    def plan(self) -> list[tuple[dict[str, Any], str, int, int]]:
        out = []
        for p in self.points:
            for k, s in enumerate(seeds_for(p["turn"], self.n)):
                for arm in ("A", "B"):
                    out.append((p, arm, k, s))
        return out

    def todo(self):
        done = self.results.done()
        return [t for t in self.plan() if (t[0]["id"], t[1], t[2]) not in done]

    def messages(self, p: Mapping[str, Any], arm: str):
        a = p["arms"][arm]
        png = (self.out / a["frame"]).read_bytes() if a.get("frame") else None
        return dp.messages(a["prompt"], png)

    def run(self, client, executor, *, sleep=time.sleep, stop_after: int | None = None) -> int:
        from harness.core.model_client import ModelError
        todo, total = self.todo(), len(self.plan())
        self.log(f"{total - len(todo)} of {total} replies already in {self.results.path}; {len(todo)} to go")
        self.results.save()
        streak = 0
        for i, (p, arm, k, seed) in enumerate(todo):
            if stop_after is not None and i >= stop_after:
                return 3
            cfg = self.configs[p["trial"]][arm]
            item: dict[str, Any] = {"point": p["id"], "turn": p["turn"], "arm": arm, "k": k, "seed": seed}
            try:
                resp, notes = dp.sc.ask(client, self.messages(p, arm), seed=seed, thinking="off", config=cfg, sleep=sleep,
                                        log=self.log)
                streak = 0
            except ModelError as exc:
                streak += 1
                item["error"] = str(exc)
                resp = None
            if resp is not None:
                parsed, why = dp.parse_like_loop(resp.text, bool(getattr(resp, "truncated", False)), cfg)
                ex = executor(p, arm, parsed.presses) if parsed is not None and executor is not None else None
                item.update(raw=resp.text, thinking=getattr(resp, "thinking", "") or "", truncated=bool(getattr(resp, "truncated", False)),
                            prompt_tokens=getattr(resp, "prompt_tokens", None), completion_tokens=getattr(resp, "completion_tokens", None),
                            latency_s=getattr(resp, "latency_s", None), cost_usd=getattr(resp, "cost_usd", None),
                            request_options=getattr(resp, "request_options", None), invalid_reason=why,
                            reasoning=getattr(parsed, "reasoning", None), exec=ex, verdict=judge(p, parsed, why, ex), **notes)
            self.results.add(item)
            v = item.get("verdict") or {}
            self.log(f"[{total - len(todo) + i + 1}/{total}] {p['id']} {arm} k{k}: "
                     + (f"ERROR {item['error']}" if item.get("error") else f"named={v.get('named')} ({v.get('why')})"))
            if streak >= dp.MAX_CONSECUTIVE_ERRORS:
                self.log(f"{streak} requests in a row failed: stopping. Is the server up? Go on with --resume.")
                return 1
        self.results.data["finished"] = dp.now()
        self.results.save()
        return 0


# --------------------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------------------


def per_battle(items: Sequence[Mapping[str, Any]], measure: str) -> dict[str, dict[str, float]]:
    """point -> arm -> share of the arm's scorable samples with ``measure`` true."""
    out: dict[str, dict[str, list[bool]]] = {}
    for i in items:
        v = i.get("verdict") or {}
        if i.get("error") or not v.get("scorable"):
            continue
        out.setdefault(i["point"], {}).setdefault(i["arm"], []).append(bool(v.get(measure)))
    return {p: {a: sum(x) / len(x) for a, x in arms.items() if x} for p, arms in out.items()}


def paired(items: Sequence[Mapping[str, Any]], measure: str, seed: int = BOOT_SEED) -> dict[str, Any]:
    shares = per_battle(items, measure)
    diffs = [s["B"] - s["A"] for s in shares.values() if "A" in s and "B" in s]
    return {"battles": len(diffs), "A": dp.mean([s["A"] for s in shares.values() if "A" in s and "B" in s]),
            "B": dp.mean([s["B"] for s in shares.values() if "A" in s and "B" in s]), "diff": dp.mean(diffs),
            "ci": dp.paired_interval(diffs, seed=seed), "sign": dp.sign_counts(diffs)}


def funnel_text(f: Mapping[str, Any]) -> list[str]:
    return [f"Funnel: {f.get('mismatches')} mismatches in {f.get('trials_read')} finished trials ({f.get('trials_unfinished_skipped', 0)} still being played not read) -> {f.get('lines')} with a next comparable "
            f"decision -> minus {f.get('design_excluded')} in design battles and {f.get('said_not_available')} with the named "
            f"move at 0 PP -> {f.get('battles_eligible')} eligible battles"
            + (f" (limited to the first {f['limited_to']})" if f.get("limited_to") else "")
            + f" -> {f.get('config_cannot_carry')} whose config cannot carry the switch -> {f.get('restorable')} restorable "
            f"({f.get('not_restorable')} not) -> {f.get('not_reproduced')} not reproduced -> {f.get('used')} used."]


def format_report(data: Mapping[str, Any], points_data: Mapping[str, Any], canned: bool = False) -> str:
    items = [i for i in data["items"] if not i.get("error")]
    out = [f"WP8.54 said_vs_pressed replay probe{' [canned replies: a test of the machinery, not a result]' if canned else ''}: "
           f"{len(items)} replies, {len(points_data['points'])} battles, model {data.get('model')}", ""]
    out += funnel_text(points_data.get("funnel") or {}) + ["", BAR_TEXT, ""]
    out += ["| arm | replies | valid | named (pooled) | unusable (pooled) | own reasoning names it |", "|---|---|---|---|---|---|"]
    for arm in ("A", "B"):
        its = [i for i in items if i["arm"] == arm]
        vs = [i.get("verdict") or {} for i in its]
        sc_ = [v for v in vs if v.get("scorable")]
        out.append(f"| {arm} | {len(its)} | {sum(bool(v.get('valid')) for v in vs)} | "
                   f"{sum(bool(v.get('named')) for v in sc_)}/{len(sc_)} | {sum(bool(v.get('unusable')) for v in sc_)}/{len(sc_)} | "
                   f"{sum(bool(v.get('own_named')) for v in sc_)}/{len(sc_)} |")
    pn, pu = paired(items, "named"), paired(items, "unusable")
    ci = pn["ci"]
    out += ["", f"named, per battle: A {dp.pct(pn['A'])}%, B {dp.pct(pn['B'])}%, B minus A {dp.pct(pn['diff'])} points over "
            f"{pn['battles']} battles; paired 95% interval " + ("-" if ci is None else f"{100 * ci[0]:+.1f} to {100 * ci[1]:+.1f}")
            + f"; battles B higher {pn['sign']['plus']}, lower {pn['sign']['minus']}, equal {pn['sign']['same']}, sign test p = {pn['sign']['p']:.4f}",
            f"unusable, per battle: B minus A {dp.pct(pu['diff'])} points"
            + ("" if pu["ci"] is None else f" (95% {100 * pu['ci'][0]:+.1f} to {100 * pu['ci'][1]:+.1f})")]
    if canned:
        out.append("(canned: no verdict)")
    elif pn["battles"] < MIN_BATTLES:
        out.append(f"**Unproven: {pn['battles']} battles, fewer than {MIN_BATTLES}.**")
    else:
        met = pn["diff"] is not None and pn["diff"] >= BAR - 1e-12 and ci is not None and ci[0] > 0 and (pu["diff"] or 0) <= 1e-12
        out.append("**Bar met.**" if met else "**Bar not met.**")
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------------------
# Dry run and command
# --------------------------------------------------------------------------------------


def dry_run(probe: Probe, executor, sec_per_call: float, out=print) -> int:
    import shutil
    import tempfile
    pts = probe.points
    bad = 0
    out("\n".join(funnel_text(probe.points_data["funnel"])))
    for p in pts:
        out(f"  {p['id']:<26} {p['trial']} mismatch T{p['mismatch_turn']} -> decision T{p['decision_turn']} "
            f"({p['screen']}), replay from T{p['checkpoint']['turn']}: said {p['said']}, pressed {p['chosen']}")
        problem, followed = prompt_difference(p["arms"]["A"]["prompt"], p["arms"]["B"]["prompt"], p["line"])
        if problem:
            bad += 1
            out(f"    {problem}")
        elif followed:
            out("    (the matched memory differs too: the line is part of the text memory is matched against)")
        for a in ("A", "B"):
            probe.messages(p, a)
    for d in probe.points_data.get("dropped", [])[:40]:
        out(f"  dropped: {json.dumps(d)[:240]}")
    diffs = {tuple(p.get("config_diff") or ()) for p in pts}
    out(f"Config differences between the arms, over {len(probe.configs)} source configs: {sorted(diffs)}")
    bad += any(d != ("help." + SWITCH,) for d in diffs)
    if pts:
        p0 = pts[0]
        res = [l for l in p0["arms"]["B"]["prompt"].split("\n") if p0["line"] in l]
        out(f"\nThe first point's line, as B's prompt shows it:\n  {res[0] if res else '(not found)'}")
    n = len(probe.plan())
    with tempfile.TemporaryDirectory() as tmp:
        shadow = Path(tmp)
        for sub in ("states", "frames"):
            dp.copy_tree(probe.out / sub, shadow / sub)
        quiet = lambda _s: None   # noqa: E731
        ex = None
        if executor is not None:
            ex = Executor(executor.rom, probe.configs, shadow)
        p1 = Probe.__new__(Probe)
        p1.__dict__.update(probe.__dict__)
        p1.out, p1.log = shadow, quiet
        p1.results = dp.Results(shadow / "results.json", {**probe.results.data, "items": []}, resume=False, check=False)
        c1 = p1.run(dp.CannedClient(CANNED), ex, sleep=lambda s: None, stop_after=n // 2)
        p2 = Probe.__new__(Probe)
        p2.__dict__.update(p1.__dict__)
        p2.results = dp.Results(shadow / "results.json", {"manifest_sha1": probe.results.data["manifest_sha1"]}, resume=True, log=quiet)
        c2 = p2.run(dp.CannedClient(CANNED), ex, sleep=lambda s: None)
        data = json.loads((shadow / "results.json").read_text(encoding="utf-8"))
        keys = [(i["point"], i["arm"], i["k"]) for i in data["items"]]
        out(f"\nCanned run: stopped after {n // 2} replies (code {c1}), resumed (code {c2}); {len(keys)} replies, "
            f"{len(set(keys))} distinct, {n} planned.")
        out(format_report(data, probe.points_data, canned=True))
        bad += len(keys) != n or len(set(keys)) != n
        shutil.rmtree(shadow, ignore_errors=True)
    out(f"{len(pts)} battles x 2 arms x {probe.n} samples = {n} calls; at ~{sec_per_call:.0f} s a call about "
        f"{n * sec_per_call / 3600:.1f} h. A real run writes {probe.results.path} after every reply; --resume goes on.")
    return 0 if bad == 0 else 1


def main(argv: list[str] | None = None, *, client=None, factory=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--model", required=True, help="a config whose [model] block samples (local Strata or hosted Qwen 4)")
    parser.add_argument("--n", type=int, default=3, help="samples per battle and arm")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--runs", default=str(ROOT / "runs"))
    parser.add_argument("--no-bench", action="store_true", help="leave runs/bench out")
    parser.add_argument("--max-replay", type=int, default=60)
    parser.add_argument("--expect-diff", type=int, default=1)
    parser.add_argument("--limit", type=int, help="capture only the first N eligible battles (a trial of the build)")
    parser.add_argument("--trials", help="a glob over trial names (<run>/trial_N, bench/<run>/trial_N): read only these")
    parser.add_argument("--rom")
    parser.add_argument("--dry-run", action="store_true", help="send nothing: build, check, play canned replies")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--rebuild", action="store_true", help="make points.json again")
    parser.add_argument("--select-only", action="store_true", help="read the logs and print the selection funnel only")
    parser.add_argument("--sec-per-call", type=float, default=SEC_PER_CALL)
    args = parser.parse_args(argv)
    out = Path(args.out)
    runs_root = Path(args.runs)
    rom = dp.default_rom(args.rom)
    try:
        if args.report:
            pdata = json.loads((out / "points.json").read_text(encoding="utf-8"))
            print(format_report(json.loads((out / "results.json").read_text(encoding="utf-8")), pdata))
            return 0
        if args.select_only:
            sel = select(runs_root, bench=not args.no_bench, only=args.trials)
            print(json.dumps(sel["funnel"], indent=1))
            return 0
        points_file = out / "points.json"
        if args.rebuild or not points_file.is_file():
            if not Path(rom).is_file():
                print(f"error: no ROM at {rom} (--rom or POKEMON_ROM): the points cannot be captured", file=sys.stderr)
                return 2
            out.mkdir(parents=True, exist_ok=True)
            data = build(runs_root, out, Path(args.model), bench=not args.no_bench, max_replay=args.max_replay,
                         expect_diff=args.expect_diff, rom=rom, limit=args.limit, only=args.trials, factory=factory)
            dp.bp.atomic_write(points_file, json.dumps(data, indent=1, ensure_ascii=False, default=str) + "\n")
            print(f"wrote {points_file}: {len(data['points'])} battles, {len(data['dropped'])} dropped")
        pdata = json.loads(points_file.read_text(encoding="utf-8"))
        if not pdata["points"]:
            print("no decision points: nothing to probe", file=sys.stderr)
            print("\n".join(funnel_text(pdata.get("funnel") or {})))
            return 2
        bad = dp.verify_sources(pdata, runs_root)
        if bad:
            raise dp.ProbeError("source logs changed: " + "; ".join(bad[:5]) + " (--rebuild to select again)")
        probe = Probe(pdata, out, runs_root, Path(args.model), n=args.n, rom=rom, resume=args.resume and not args.dry_run,
                      check=not args.dry_run)
        executor = Executor(rom, probe.configs, out) if Path(rom).is_file() else None
        if args.dry_run:
            return dry_run(probe, executor, args.sec_per_call)
        if executor is None:
            print(f"error: no ROM at {rom}: replies cannot be scored", file=sys.stderr)
            return 2
    except (dp.ProbeError, FileExistsError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if client is None:
        from harness.core.model_client import ModelClient
        client = ModelClient(probe.model_cfg.model)
    try:
        code = probe.run(client, executor)
    except KeyboardInterrupt:
        print(f"\nstopped; replies are in {probe.results.path}; go on with --resume", file=sys.stderr)
        return 130
    print()
    print(format_report(probe.results.data, pdata))
    return code


if __name__ == "__main__":
    sys.exit(main())
