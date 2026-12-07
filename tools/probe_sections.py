"""Do the long-term sections change what the model does at stalls? (WP6.8) A replay probe on logged prompts.

    .venv/bin/python tools/probe_sections.py CONFIG [--arms A,N,G,R,GR] [--samples 3] [--json OUT]
                                             [--dry-run] [--resume] [--report] [--cap 0.45] [--rule-check 20]

A sibling of ``probe_memory.py`` (WP6.6) and ``probe_history.py`` (WP6.7), whose replayer, executor, model
calls and report helpers it uses. The arms are a table (``ARM_PARTS``): each is a list of parts applied to the
logged prompt's head in order, so a later switch is one more part and one more arm.

**The turns** (``RUNS``: Qwen 4 35B, turns 5168 to 7729), each not skipped, with no operator action, and with
the matched-memory section showing at least one entry (as in WP6.6):

- ``stall`` (``N_STALL`` 75): not battle, inside the long stalls ``STALL_WINDOWS`` (Cerulean 5931 to 7166,
  Vermilion and Route 11 7500 to 7729), and an area notice or escalation shown or ``turns_since_novelty`` 12
  or more;
- ``battle`` (``N_BATTLE`` 50): mode battle, anywhere in the range;
- ``other`` (``N_OTHER`` 25): every other non-battle turn of the range.

Bins of equal count in game order, a seeded order in each (``SELECT_SEED``), the first that reproduces; the
states are rebuilt as in WP6.6 (each run with the harness it was played with, ``probe_memory.REPLAY_CODE``),
and every turn's memory block is rebuilt by the harness's own ``select_knowledge`` and checked byte for byte
against the logged one (``a_rebuilt``) before anything is changed.

**The arms** (only these sections change; ``ARM_PARTS``):

- ``A`` as logged;
- ``N`` notes removed: the entry sections of the memory (WP6.6's arm B);
- ``G`` N plus "What you have learned in this game" (WP8.33): the ledger of ``harness.gen3.learned`` rebuilt by
  replaying the chain's turn records from ``LEDGER_FROM`` (5168) up to the turn as ``tools/learned_from_log.py``
  does, merged into an adapter loaded from the turn's rebuilt state, and ``Gen3Adapter.game_knowledge(goals,
  400)`` with the turn's pinned goals, goals and side goals (read from the logged prompt, tags taken off) as the
  words; placed where ``build_prompt`` places it: right before the goal sections;
- ``R`` A plus "What you did earlier" (WP8.34): the harness recaps of ``harness.core.recap.recaps_from_log``
  over the chain (stretches of 50 turns, ``recap_points``), the last 4 that ended before the turn, as
  ``recap_section_lines`` renders them, placed right after the last goal section (``_insert_after_goals``);
- ``GR`` G plus R.

**Measures.** Every turn: ``valid``, prompt tokens. Battle turns: ``probe_memory``'s (``arrows``, ``no_pp``,
``battle_won``, ``nothing_changed``, HP). Field turns (stall and other): ``new_ground`` and ``toward_target``
as in WP6.6, and ``not_tried``:

- the **destinations** of an act (``destinations``) are: each ``walk_to`` tile (on the map the act began on),
  each ``go_to`` name, the map it ended on when that differs from the one it began on, and the tile the player
  faces at the end when a dialog opened in the act ("dialog opened" in the feedback: a person, sign or thing
  talked to); an act with none of these has its end tile as its one destination;
- ``not_tried``: none of the reply's destinations is a destination of a logged act of the 50 turns before
  (``TRIED_TURNS``; the logged act's end is the next record's reading).

Secondary: ``cites_block`` (the reasoning says blocked, no exit, dead end, impossible, unreachable, needs Cut
or can't reach: a cheap mark of the false beliefs of this game, not a judgement of truth).

**Thresholds, fixed before sampling** (``BAR_TEXT``): a large effect is a difference of at least 15 percentage
points between A and another arm, or N and G (the learned section on the same base), in the share of a primary
measure (stall and other: ``not_tried``, ``new_ground``, ``toward_target``; battle: ``battle_won``, ``no_pp``,
``arrows``), with a paired sign test over turns at p < 0.05. Otherwise: no measurable effect at this size.

**Study ``hide``** (WP6.9, ``--study hide``; ``STUDIES``): 10 stall turns from each window of ``HIDE_WINDOWS``
(Vermilion T7730-8117 of 190256, Route 4 T2100-2700 of 023304, Route 25 T8370-8500 of 215512) whose prompt has
a goal 1, each run replayed with the harness it was played on (``played_on``: its config's provenance commit,
exported with ``git archive``); the "Recent turns" body (``history_rebuilt``, at the run's ``reasoning_turns``)
and the memory block are checked byte for byte. Arms: ``A``; ``H1`` = goal 1 hidden (the first item of "Your
goals", the rest renumbered; pinned goals stay) and its echoes (``echoes``): memory entries, place notes and
recent-turn lines that reword it (``memory.is_rewording``, 0.7 over the shorter text) or that name a place goal 1
names and a coordinate goal 1 has; ``H2`` = H1 plus the exploration target line. Each point logs the lines each
arm hid (``hidden``). Bar: H1 or H2 at least 15 points over A on ``not_tried`` or ``new_ground``, sign test
p < 0.05.

**Sampling, files** as in WP6.6/6.7: CONFIG's model, thinking off, ``--samples`` seeds
``call_seed(run.base_seed + 8, turn, k)`` shared by all arms, the run stops at ``--cap`` dollars, the results
file is rewritten after every reply, ``--resume`` goes on (and adds arms named in ``--arms``). ``--dry-run``
builds the turns (``points.json``, ``states/``), prints counts, every arm's changed sections for one stall
turn, the cost estimate, and sends nothing. ``--rule-check N`` prints ``not_tried`` on N logged acts for a
reading by hand. Nothing is written into ``runs/``.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _load(name: str):
    import importlib.util
    key = f"_secprobe_{name}"
    if key in sys.modules:
        return sys.modules[key]
    if name == "probe_history" and "_secprobe_probe_memory" in sys.modules:
        # probe_history loads probe_memory under its own name; hand it this one (a second load would set the
        # replay harness's path again after ``harness`` is imported)
        sys.modules.setdefault("_histprobe_probe_memory", sys.modules["_secprobe_probe_memory"])
    spec = importlib.util.spec_from_file_location(key, ROOT / "tools" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[key] = mod
    spec.loader.exec_module(mod)
    return mod


pm = _load("probe_memory")     # sets PROBE_HARNESS's path first when a build phase runs with old code
ps, sc = pm.ps, pm.sc

RUNS = pm.RUNS
STALL_WINDOWS = ((5931, 7166), (7500, 7729))
N_STALL, N_BATTLE, N_OTHER = 75, 50, 25
SELECT_SEED = 6808
SEED_OFFSET = 8
LEDGER_FROM = 5168
TRIED_TURNS = 50
KNOWLEDGE_TOKENS = 400
RECAP_COUNT = 4
STRATA = ("stall", "battle", "other")
DEFAULT_OUT = ROOT / "probes" / "sections_qwen4" / "results.json"
COST_PER_CALL = 0.00015

ARM_PARTS: dict[str, tuple[str, ...]] = {
    "A": (), "N": ("no_notes",), "G": ("no_notes", "learned"), "R": ("recap",), "GR": ("no_notes", "learned", "recap"),
    "H1": ("hide_goal1",), "H2": ("hide_goal1", "hide_target"),
    "T": ("tie_replace",), "T+": ("tie_add",),
}
DEFAULT_ARMS = "A,N,G,R,GR"
COMPARISONS = (("A", "N"), ("A", "G"), ("A", "R"), ("A", "GR"), ("N", "G"))
PRIMARY = {"stall": ("not_tried", "new_ground", "toward_target"), "other": ("not_tried", "new_ground", "toward_target"),
           "battle": ("battle_won", "no_pp", "arrows")}
MEASURES = {"stall": ("valid", "not_tried", "new_ground", "toward_target", "place_changed", "blocked", "cites_block"),
            "other": ("valid", "not_tried", "new_ground", "toward_target", "place_changed", "blocked", "cites_block"),
            "battle": ("valid", "arrows", "no_pp", "nothing_changed", "battle_won")}
BAR = 0.15
BAR_TEXT = ("Fixed before sampling: a large effect is a difference of at least 15 percentage points between A and another "
            "arm, or between N and G, in the share of a primary measure (stall and other: not_tried, new_ground, "
            "toward_target; battle: battle_won, no_pp, arrows), with a paired sign test over turns at p < 0.05. "
            "Otherwise: no measurable effect at this size.")
CITES_BLOCK = re.compile(r"\bblocked\b|\bno (?:\w+ )?exit\b|dead[ -]end|\bimpossible\b|\bunreachable\b|"
                         r"needs? cut\b|can'?t reach|cannot reach|no way (?:to|through|past)", re.I)
GOAL_TITLES = ("Goals set by the person running this game", "Your goals", "Side goals: things to look at when you are near them")
LEARNED_TITLE = "What you have learned in this game"
RECAP_SECTION_TITLE = "What you did earlier"
AFTER_GOALS = ("Goals set by the person running this game", "Your goals",
               "Side goals: things to look at when you are near them",
               "Goals waiting for something in the game to change", "Goals you set aside")

# --- studies: which turns, which arms, which bar ----------------------------------------------------------------------

HIDE_WINDOWS = {"vermilion": ("20261206-190256_Qwen4-35B-A3B-UD-Q4_K_M_resume_full", 7730, 8117),
                "route4": ("20261205-023304_Qwen4-35B-A3B-UD-Q4_K_M_resume_full", 2100, 2700),
                "route25": ("20261206-215512_Qwen4-35B-A3B-UD-Q4_K_M_resume_full", 8370, 8500)}
HIDE_N = 10
FIELD = ("valid", "not_tried", "new_ground", "toward_target", "place_changed", "blocked", "cites_block")
HIDE_BAR_TEXT = ("Fixed before sampling: a large effect is H1 or H2 at least 15 percentage points over A in the share of "
                 "not_tried or new_ground, with a paired sign test over turns at p < 0.05. Otherwise: no measurable "
                 "effect at this size.")
STUDIES: dict[str, dict[str, Any]] = {
    "sections": {"runs": RUNS, "strata": STRATA, "out": DEFAULT_OUT, "arms": DEFAULT_ARMS, "comparisons": COMPARISONS,
                 "primary": PRIMARY, "measures": MEASURES, "bar": BAR_TEXT, "over_only": False, "seed": SELECT_SEED,
                 "seed_offset": SEED_OFFSET, "cap": 0.45, "replay": "pinned"},
    "hide": {"runs": tuple(r for r, _, _ in HIDE_WINDOWS.values()), "strata": tuple(HIDE_WINDOWS),
             "out": ROOT / "probes" / "hide_qwen4" / "results.json", "arms": "A,H1,H2",
             "comparisons": (("A", "H1"), ("A", "H2")),
             "primary": {s: ("not_tried", "new_ground") for s in HIDE_WINDOWS},
             "measures": {s: FIELD for s in HIDE_WINDOWS}, "bar": HIDE_BAR_TEXT, "over_only": True, "seed": 6909,
             "seed_offset": 9, "cap": 0.15, "replay": "own"},
}
TIE_RUNS = {"vermilion": "20261206-190256_Qwen4-35B-A3B-UD-Q4_K_M_resume_full",
            "route25": "20261206-215512_Qwen4-35B-A3B-UD-Q4_K_M_resume_full",
            "route4": "20261205-023304_Qwen4-35B-A3B-UD-Q4_K_M_resume_full"}
TIE_CATCH = (TIE_RUNS["vermilion"], 8061, 8075)
TIE_ROUTE25 = (TIE_RUNS["route25"], 8330, 8600, 15)
TIE_NAMED = ((TIE_RUNS["vermilion"], 7730, 8117), (TIE_RUNS["route4"], 2100, 2700))
TIE_NAMED_N = 15
TIE_BAR_TEXT = ("Fixed before sampling: a large effect is T or T+ at least 20 percentage points over A in the share of "
                "toward_goal over the covered turns (the turns that got a tie line), with a paired sign test over turns at "
                "p < 0.05, and not_tried not worse than A by more than 10 points. Otherwise: no measurable effect at this "
                "size.")
STUDIES["tie"] = {"runs": tuple(dict.fromkeys(TIE_RUNS.values())), "strata": ("catch", "route25", "named"),
                  "out": ROOT / "probes" / "tie_qwen4" / "results.json", "arms": "A,T,T+",
                  "comparisons": (("A", "T"), ("A", "T+")),
                  "primary": {s: ("toward_goal",) for s in ("catch", "route25", "named")},
                  "measures": {s: ("valid", "toward_goal", "not_tried", "new_ground", "toward_target", "place_changed",
                                   "blocked") for s in ("catch", "route25", "named")},
                  "bar": TIE_BAR_TEXT, "over_only": True, "bar_points": 0.20, "guard": ("not_tried", -0.10),
                  "seed": 6911, "seed_offset": 11, "cap": 0.15, "replay": "own"}
_STUDY = ["sections"]


def study() -> dict[str, Any]:
    return STUDIES[_STUDY[0]]


# --- the turns -----------------------------------------------------------------------------------------------

def stratum(rec: dict[str, Any]) -> str:
    f = rec.get("facts") or {}
    if f.get("mode") == "battle":
        return "battle"
    st = (rec.get("extra") or {}).get("stuck") or {}
    stall = {"area", "escalation"} & set(st.get("events") or []) or (st.get("turns_since_novelty") or 0) >= pm.STALL_NOVELTY
    if stall and any(a <= rec["turn"] <= b for a, b in STALL_WINDOWS):
        return "stall"
    return "other"


def candidates(game) -> dict[str, list[tuple[str, int]]]:
    out: dict[str, list[tuple[str, int]]] = {s: [] for s in STRATA}
    for run, recs in game.items():
        for t, rec in sorted(recs.items()):
            if pm.why_not(rec) is None:
                out[stratum(rec)].append((run, t))
    return out


def is_stall(rec: dict[str, Any]) -> bool:
    st = (rec.get("extra") or {}).get("stuck") or {}
    return bool({"area", "escalation"} & set(st.get("events") or []) or (st.get("turns_since_novelty") or 0) >= pm.STALL_NOVELTY)


def hide_candidates(game) -> dict[str, list[tuple[str, int]]]:
    """Per window: stall turns (not battle, not skipped, no manual presses) whose prompt has a goal 1."""
    out: dict[str, list[tuple[str, int]]] = {}
    for name, (run, a, b) in HIDE_WINDOWS.items():
        out[name] = []
        for t, rec in sorted(game[run].items()):
            if not a <= t <= b or rec.get("skipped") or (rec.get("facts") or {}).get("mode") == "battle":
                continue
            if (rec.get("intervention") or {}).get("kind") == "manual" or not is_stall(rec):
                continue
            try:
                head = ps.split_prompt(rec.get("prompt") or "").head
            except ValueError:
                continue
            if goal1(head):
                out[name].append((run, t))
    return out


def all_bins(game) -> dict[str, list[list[tuple[str, int]]]]:
    if _STUDY[0] == "tie":
        return tie_bins(game)
    if _STUDY[0] == "hide":
        cands = hide_candidates(game)
        return {s: pm.bins_of(cands[s], HIDE_N, seed=study()["seed"], name=s) for s in cands}
    cands = candidates(game)
    n = {"stall": N_STALL, "battle": N_BATTLE, "other": N_OTHER}
    return {s: pm.bins_of(cands[s], n[s], seed=SELECT_SEED, name=s) for s in STRATA}


def plain_point(run: str, t: int, s: str, i: int, game, obs, config) -> dict[str, Any]:
    """A point without the memory arms' blocks; the memory block's rebuild is checked when the prompt has one."""
    rec = game[run][t]
    f = rec.get("facts") or {}
    tt = (rec.get("extra") or {}).get("target_text")
    point = {"id": f"t{t}", "run": run, "turn": t, "stratum": s, "bin": i, "trial": str(pm.trial_of(run).relative_to(ROOT)),
             "location": (rec.get("extra") or {}).get("location") or f.get("location"), "mode": f.get("mode"),
             "detail": f.get("mode_detail"), "position": ps.spot(f), "logged_actions": ps.actions_of(rec),
             "logged_reply": rec.get("reply_raw"), "target_text": tt, "target_tile": ps.target_tile(tt),
             "target_kind": ps.target_kind(tt)}
    try:
        full = pm.make_point(run, t, s, i, game, obs, config)
        point["memory"] = {"a_rebuilt": full["memory"]["a_rebuilt"]}
    except Exception as exc:   # no memory section, or an older harness without the selection's arguments
        point["memory"] = {"a_rebuilt": None, "why": f"{type(exc).__name__}: {exc}"[:200]}
    return point


def build_phase(rom: str, config, game, states_dir: Path, run: str, log=print) -> dict[str, Any]:
    """One run: in every bin, its candidates of this run in the bin's order until the first that reproduces."""
    bins = all_bins(game)
    own = {(s, i): [c for c in b if c[0] == run] for s in bins for i, b in enumerate(bins[s])}
    pos = {k: 0 for k in own}
    done: set = set()
    tested = []
    rp = pm.Replayer(rom, game, log)
    while True:
        todo = [(own[k][pos[k]][1], k) for k in own if k not in done and pos[k] < len(own[k])]
        if not todo:
            break
        for t, (s, i) in sorted(todo):
            try:
                obs = rp.goto(run, t)
            except ValueError as exc:
                tested.append({"run": run, "turn": t, "stratum": s, "bin": i, "ok": False, "why": str(exc)})
                log(f"  {run[:15]} t{t} [{s}]: not reproduced ({exc})")
                pos[(s, i)] += 1
                continue
            point = (pm.make_point if _STUDY[0] == "sections" else plain_point)(run, t, s, i, game, obs, config)
            path = states_dir / f"{point['id']}.state"
            rp.save(path, t)
            point["state"] = str(path.relative_to(states_dir.parent))
            tested.append({"run": run, "turn": t, "stratum": s, "bin": i, "ok": True, "point": point})
            done.add((s, i))
            log(f"  {run[:15]} t{t} [{s}]: ok (memory block rebuilt: {point['memory']['a_rebuilt']})")
    return {"run": run, "tested": tested, "replayed_acts": rp.acts, "feedback_differs": rp.feedback_differs}


def merge(game, phases) -> dict[str, Any]:
    bins = all_bins(game)
    strata = study()["strata"]
    result = {(x["run"], x["turn"]): x for ph in phases for x in ph["tested"]}
    points, dropped = [], []
    for s in strata:
        for b in bins[s]:
            for c in b:
                x = result.get(c)
                if x is None:
                    raise ValueError(f"{c} was not tested")
                if x["ok"]:
                    points.append(x["point"])
                    break
                dropped.append({k: x[k] for k in ("run", "turn", "stratum", "bin", "why")})
    return {"made": pm._now(), "study": _STUDY[0], "select_seed": study()["seed"], "runs": list(study()["runs"]),
            "candidates": {s: sum(len(b) for b in bins[s]) for s in strata},
            "points": sorted(points, key=lambda p: (strata.index(p["stratum"]), p["turn"])), "dropped": dropped,
            "replayed_acts": sum(ph["replayed_acts"] for ph in phases),
            "feedback_differs": [d for ph in phases for d in ph["feedback_differs"]]}


# --- the new sections ----------------------------------------------------------------------------------------------

def goal_words(head: str) -> list[str]:
    """The pinned goals, goals and side goals of the logged prompt, without the prompt's tags."""
    from harness.core.memory import clean_goal
    out = []
    for title in GOAL_TITLES:
        body = pm.section_body(head, title) or ""
        for line in body.split("\n"):
            m = re.match(r"^(?:\d+\.|-) (.*)$", line)
            if m:
                g = clean_goal(re.sub(r"\s+\[[^\]]*\]\s*$", "", m.group(1)))
                if g:
                    out.append(g)
    return out


def chain_records() -> list[dict[str, Any]]:
    """The records of the game from ``LEDGER_FROM`` on, a later run's record winning a tie."""
    by: dict[int, dict] = {}
    for run in RUNS:
        for r in ps.load_records(pm.trial_of(run)):
            if r["turn"] >= LEDGER_FROM:
                by[r["turn"]] = r
    return [by[t] for t in sorted(by)]


def learned_text(rom: str, point: dict[str, Any], recs: list[dict], state: Path) -> str | None:
    """The section's text for the point (see the module docstring)."""
    lfl = _load("learned_from_log")
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.learned import Learned
    adapter = Gen3Adapter(MgbaBridge(rom))
    adapter.load_checkpoint(state)
    end_act = int(adapter.events.acts)
    upto = [r for r in recs if r["turn"] <= point["turn"]]
    ledger = lfl.replay(upto, Learned.for_profile(adapter.profile), end_act, point["turn"] - 1)
    adapter.learned.load_json(ledger.to_json())
    adapter.learned.take_events(adapter.events.events)
    adapter.observe()
    head = ps.split_prompt(point["_prompt"]).head
    return adapter.game_knowledge(goal_words(head), KNOWLEDGE_TOKENS)


def recap_lines_by_turn() -> Callable[[int], list[str]]:
    from harness.core.config import PromptConfig
    from harness.core.recap import recap_section_lines, recaps_from_log
    from harness.gen3.recap import recap_points
    p = PromptConfig()
    recaps, notes = recaps_from_log(pm.trial_of(RUNS[-1]), interval=p.recap_turns, budget_tokens=p.recap_tokens,
                                    points_fn=recap_points)

    def lines(turn: int) -> list[str]:
        before = [r for r in recaps if r.last_turn < turn]
        return recap_section_lines(before, "harness", RECAP_COUNT)
    return lines


def insert_before_goals(head: str, section: str) -> str:
    for title in GOAL_TITLES[:2]:
        i = head.find(f"\n\n## {title}\n")
        if i >= 0 or head.startswith(f"## {title}\n"):
            at = 0 if i < 0 else i + 2
            return head[:at] + section + "\n\n" + head[at:]
    raise ValueError("no goals section")


def insert_after_goals(head: str, section: str) -> str:
    end = None
    for title in AFTER_GOALS:
        m = re.search(rf"(?:^|\n\n)## {re.escape(title)}\n(.*?)(?=\n\n## |\Z)", head, re.S)
        if m:
            end = m.end() if end is None else max(end, m.end())
    if end is None:
        raise ValueError("no goal section")
    return head[:end] + "\n\n" + section + head[end:]


def arm_head(point: dict[str, Any], arm: str, head: str) -> str:
    return apply_parts(point, arm, head)[0]


def apply_parts(point: dict[str, Any], arm: str, head: str) -> tuple[str, list[str]]:
    """The head of ``arm`` and the lines its parts hid (the hide parts; the others hide nothing)."""
    hidden: list[str] = []
    for part in ARM_PARTS[arm]:
        if part == "no_notes":
            head = pm.head_with(head, None)
        elif part == "learned":
            if point.get("learned"):
                head = insert_before_goals(head, f"## {LEARNED_TITLE}\n{point['learned'].strip()}")
        elif part == "recap":
            if point.get("recap"):
                head = insert_after_goals(head, f"## {RECAP_SECTION_TITLE}\n" + "\n".join(point["recap"]))
        elif part == "hide_goal1":
            head, gone = hide_goal1(head)
            hidden += gone
        elif part == "hide_target":
            head, gone = hide_target(head, point.get("target_text"))
            hidden += gone
        elif part in ("tie_replace", "tie_add"):
            line = (point.get("tie") or {}).get("line")
            if line:
                head = with_tie(head, point.get("target_text"), line, replace=part == "tie_replace")
                hidden += [f"target: {point.get('target_text')}"] if part == "tie_replace" and point.get("target_text") else []
        else:
            raise ValueError(f"unknown part {part!r}")
    return head, hidden


# --- hiding goal 1 and its echoes (WP6.9) --------------------------------------------------------------------------------

YOUR_GOALS = "Your goals"
PLACE_NOTES_TITLE = "Your notes on this place"
HISTORY_TITLE = "Recent turns, oldest first"
COORD_RX = re.compile(r"\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)")
ENTRY_STAMP = re.compile(r" \((?:written in .*, turn \d+|written on turn \d+)\)$")
NOTE_LINE = re.compile(r"^(\d+)\. (.*) \(turn (\d+)\)$")
GOAL_ITEM = re.compile(r"^(\d+)\. (.*)$")
_VOCAB: dict[str, str] = {}


def _vocab() -> dict[str, str]:
    if not _VOCAB:
        ph = _load("probe_history")
        recs = [r for run in study()["runs"] for r in ps.load_records(pm.trial_of(run))]
        _VOCAB.update(ph.place_vocabulary(recs))
    return _VOCAB


def _places(text: str) -> set[str]:
    ph = _load("probe_history")
    t = ph.fold(text)
    return {place for phrase, place in _vocab().items()
            if re.search(r"(?<![\w.])" + re.escape(phrase) + r"(?![\w])", t)}


def _coords(text: str) -> set[tuple[int, int]]:
    return {(int(a), int(b)) for a, b in COORD_RX.findall(text)}


def goal1(head: str) -> str | None:
    """The first item of "Your goals" (tags taken off), or None."""
    from harness.core.memory import clean_goal
    body = pm.section_body(head, YOUR_GOALS) or ""
    for line in body.split("\n"):
        m = GOAL_ITEM.match(line)
        if m:
            return clean_goal(re.sub(r"\s+\[[^\]]*\]\s*$", "", m.group(2)))
    return None


def echoes(text: str, goal: str) -> bool:
    """``text`` rewords ``goal`` (``memory.is_rewording``: content words, 0.7 over the shorter text), or names a
    place goal 1 names and a coordinate goal 1 has."""
    from harness.core.memory import is_rewording
    t = text.replace("_", " ")
    if is_rewording(t, goal):
        return True
    gp, gc = _places(goal), _coords(goal)
    return bool(gp and gc and (_places(t) & gp) and (_coords(t) & gc))


def _replace_body(head: str, title: str, body: str) -> str:
    m = re.search(rf"(?:^|\n\n)## {re.escape(title)}\n(.*?)(?=\n\n## |\Z)", head, re.S)
    return head[:m.start(1)] + body + head[m.end(1):]


def hide_goal1(head: str) -> tuple[str, list[str]]:
    """Goal 1 out of "Your goals" (the rest renumbered), and every memory entry, place note and recent-turn
    line that ``echoes`` it."""
    from harness.core.prompt import GOALS_DONE_LINE, NO_GOALS_LINE, NONE_MARKER
    goal = goal1(head)
    if goal is None:
        return head, []
    hidden: list[str] = []
    # the goals
    body = pm.section_body(head, YOUR_GOALS)
    lines, out, skip, n = body.split("\n"), [], False, 0
    first = True
    for line in lines:
        m = GOAL_ITEM.match(line)
        if m:
            skip = first
            first = False
            if skip:
                hidden.append(f"goal: {line}")
                continue
            n += 1
            out.append(f"{n}. {m.group(2)}")
            continue
        if line.startswith("     (") and skip:
            hidden.append(f"goal note: {line.strip()}")
            continue
        skip = False
        out.append(line)
    if n == 0:
        pinned = pm.section_body(head, "Goals set by the person running this game") is not None
        out = [NONE_MARKER if pinned else NO_GOALS_LINE] + [x for x in out if x != GOALS_DONE_LINE]
    head = _replace_body(head, YOUR_GOALS, "\n".join(out))
    # memory entries
    for title in (pm.KNOWN_TITLE, pm.GUESS_TITLE, pm.NAMES_TITLE):
        body = pm.section_body(head, title)
        if body is None:
            continue
        kept = []
        for line in body.split("\n"):
            if line.startswith("- ") and echoes(ENTRY_STAMP.sub("", line[2:]), goal):
                hidden.append(f"memory: {line}")
                continue
            kept.append(line)
        head = _replace_body(head, title, "\n".join(kept) if any(k.startswith("- ") for k in kept) else NONE_MARKER)
    # place notes
    body = pm.section_body(head, PLACE_NOTES_TITLE)
    if body is not None:
        kept, n = [], 0
        for line in body.split("\n"):
            m = NOTE_LINE.match(line)
            if m and echoes(m.group(2), goal):
                hidden.append(f"place note: {line}")
                continue
            if m:
                n += 1
                line = f"{n}. {m.group(2)} (turn {m.group(3)})"
            kept.append(line)
        head = _replace_body(head, PLACE_NOTES_TITLE, "\n".join(kept) if n else NONE_MARKER)
    # recent turns
    body = pm.section_body(head, HISTORY_TITLE)
    if body is not None:
        kept = []
        for line in body.split("\n"):
            if line.startswith("Turn ") and echoes(line, goal):
                hidden.append(f"history: {line}")
                continue
            kept.append(line)
        head = _replace_body(head, HISTORY_TITLE, "\n".join(kept) if any(k.startswith("Turn ") for k in kept) else NONE_MARKER)
    return head, hidden


def hide_target(head: str, target: str | None) -> tuple[str, list[str]]:
    """The exploration target's line out of the prompt (wherever the logged prompt shows it)."""
    if not target or not target.strip():
        return head, []
    t = target.strip()
    lines = head.split("\n")
    kept = [x for x in lines if x.strip() != t]
    if len(kept) == len(lines):
        return head, []
    return "\n".join(kept), [f"target: {t}"]


# --- destinations and "not tried" -----------------------------------------------------------------------------------

FACING = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}


def _facing_tile(f: dict[str, Any]) -> tuple | None:
    s = f.get("snapshot") or {}
    d = FACING.get(str(s.get("facing")))
    if d is None or s.get("x") is None:
        return None
    return (ps.map_key(f), s["x"] + d[0], s["y"] + d[1])


def _norm_name(name: str) -> str:
    return re.sub(r"\s+", " ", str(name)).strip().casefold()


def _destinations(actions, before, after, feedback) -> set:
    """The destinations of an act (see the module docstring); ``actions`` in the log's JSON form."""
    out: set = set()
    m0 = ps.map_key(before)
    for a in actions or []:
        if isinstance(a, dict) and "walk_to" in a:
            x, y = a["walk_to"]
            out.add(("tile", m0, int(x), int(y)))
        elif isinstance(a, dict) and "go_to" in a:
            out.add(("place", _norm_name(a["go_to"])))
    if after:
        m1 = ps.map_key(after)
        if m1 and m1 != m0:
            out.add(("map", m1))
        if feedback and "dialog opened" in feedback:
            ft = _facing_tile(after)
            if ft:
                out.add(("talk",) + ft)
        if not out:
            s = after.get("snapshot") or {}
            out.add(("tile", m1, s.get("x"), s.get("y")))
    return out


def logged_destinations(recs: dict[int, dict], t: int) -> set:
    rec = recs.get(t)
    if rec is None or rec.get("skipped"):
        return set()
    nxt = recs.get(t + 1)
    return _destinations(ps.actions_of(rec), rec.get("facts") or {}, (nxt or {}).get("facts"), rec.get("feedback"))


def tried_before(recs: dict[int, dict], t: int) -> list:
    out: set = set()
    for u in range(t - TRIED_TURNS, t):
        out |= logged_destinations(recs, u)
    return sorted(out, key=str)


# --- judging ----------------------------------------------------------------------------------------------------------

def judge(point, parsed, ex) -> dict[str, Any]:
    out: dict[str, Any] = {"valid": parsed is not None}
    if parsed is None:
        return out
    if point["stratum"] == "battle":
        out.update({k: v for k, v in pm.judge(point, parsed, ex, [], []).items()
                    if k in ("arrows", "no_pp", "nothing_changed", "battle_won", "foe_hp_lost", "own_hp_lost")})
        return out
    out["cites_block"] = CITES_BLOCK.search(parsed.reasoning or "") is not None
    if ex is None or ex.get("exec_error"):
        return out
    from harness.core.reply import action_json
    acts = [action_json(a) for a in parsed.presses]
    dest = _destinations(acts, ex["before"], ex["after"], ex.get("feedback"))
    tried = {tuple(d) for d in point["tried"]}
    out["not_tried"] = bool(dest) and not (dest & tried)
    out["new_ground"] = bool(ex.get("new_ground"))
    out["toward_target"] = ex.get("toward_target")
    out["place_changed"] = bool(ex.get("place_changed"))
    out["blocked"] = ex.get("stop_event") == "blocked"
    return out


# --- the run -------------------------------------------------------------------------------------------------------------

class Probe(pm.Probe):
    def __init__(self, config, config_path, out, points_data, *, samples, arms, resume, log=print):
        self.config, self.config_path, self.out, self.log = config, Path(config_path), Path(out), log
        self.points = points_data["points"]
        if _STUDY[0] == "tie":   # only the turns that got a tie line are asked
            self.points = [p for p in self.points if (p.get("tie") or {}).get("line")]
        self.game = pm.load_game(study()["runs"])
        if resume:
            self.data = json.loads(self.out.read_text(encoding="utf-8"))
            for key, want in (("model", config.model.name), ("base_url", config.model.base_url)):
                if self.data.get(key) != want:
                    raise ValueError(f"{self.out} was made with {key} {self.data.get(key)!r}, CONFIG has {want!r}")
            dropped = [i for i in self.data["items"] if i.get("error")]
            self.data["items"] = [i for i in self.data["items"] if not i.get("error")]
            if dropped:
                log(f"resuming: {len(dropped)} failed requests will be sent again")
            self.samples = self.data["samples"]
            self.data["arms"] = list(dict.fromkeys([*self.data["arms"], *arms]))
        else:
            if self.out.exists():
                raise FileExistsError(f"{self.out} exists: pass --resume")
            self.samples = samples
            self.data = {"version": 1, "tool": "probe_sections", "made": pm._now(), "config_file": str(config_path),
                         "config_sha1": pm._sha1(Path(config_path)), "model": config.model.name,
                         "base_url": config.model.base_url, "provider": list(getattr(config.model, "provider", []) or []),
                         "samples": samples, "arms": list(arms), "arm_parts": {a: list(ARM_PARTS[a]) for a in arms},
                         "study": _STUDY[0], "bar": study()["bar"], "prompt_sha1": {}, "items": [], "errors": 0}
        self.arms = self.data["arms"]
        self.data["arm_parts"] = {a: list(ARM_PARTS[a]) for a in self.arms}

    def prompt(self, p, arm, png):
        rec = self.record(p)
        logged = ps.split_prompt(rec["prompt"])
        head = arm_head(p, arm, logged.head)
        text = logged.text(head)
        return (ps.messages_for(logged, head, png) if png is not None else []), text

    def plan(self):
        from harness.core.loop import call_seed
        out = []
        for p in self.points:
            seeds = [call_seed(self.config.run.base_seed + study()["seed_offset"], p["turn"], k) for k in range(self.samples)]
            for arm in self.arms:
                for k, s in enumerate(seeds):
                    out.append((p, arm, k, s))
        return out

    def run(self, client, executor, cap):
        from harness.core.model_client import ModelError
        todo = self.todo()
        total = len(self.plan())
        self.log(f"{total - len(todo)} of {total} replies already in; {len(todo)} to go; cost so far ${self.cost():.4f}")
        self.save()
        streak = 0
        frames: dict[str, bytes] = {}
        for n, (p, arm, k, seed) in enumerate(todo):
            if self.cost() >= cap:
                self.log(f"the logged cost reached ${self.cost():.4f}: stopping at the cap")
                self.data["stopped_at_cap"] = pm._now()
                self.save()
                return 2
            rec = self.record(p)
            if p["id"] not in frames:
                frames = {p["id"]: self.frame(p)}
            messages, text = self.prompt(p, arm, frames[p["id"]])
            self.data["prompt_sha1"].setdefault(p["id"], {})[arm] = pm._sha1_text(text)
            item: dict[str, Any] = {"point": p["id"], "stratum": p["stratum"], "turn": p["turn"], "arm": arm, "k": k, "seed": seed}
            try:
                resp, notes = sc.ask(client, messages, seed=seed, thinking="off", config=self.config, log=self.log)
                streak = 0
                item.update(raw=resp.text, truncated=bool(getattr(resp, "truncated", False)),
                            prompt_tokens=getattr(resp, "prompt_tokens", None),
                            completion_tokens=getattr(resp, "completion_tokens", None),
                            latency_s=getattr(resp, "latency_s", None), cost_usd=getattr(resp, "cost_usd", None),
                            request_options=getattr(resp, "request_options", None), **notes)
            except ModelError as exc:
                streak += 1
                self.data["errors"] = self.data.get("errors", 0) + 1
                item.update(error=str(exc))
                resp = None
            if resp is not None:
                rconf = executor.config(p)
                parsed, why = sc.parse(resp.text, bool(getattr(resp, "truncated", False)), rconf)
                item["invalid_reason"] = why
                item["reasoning"] = parsed.reasoning if parsed is not None else None
                ex = None
                if parsed is not None:
                    ex = executor.run(p, self.out.parent / p["state"], parsed.presses, rec.get("facts") or {})
                    item.update({k2: ex.get(k2) for k2 in ("actions", "actions_text", "executed", "feedback", "stop_event",
                                                          "end", "steps_before", "steps_after", "restore_ok", "exec_error")})
                item["verdict"] = judge(p, parsed, ex)
                if _STUDY[0] == "tie" and parsed is not None and parsed.presses:
                    tg = toward_goal(executor, p, self.out.parent / p["state"], parsed.presses[:1], rec.get("facts") or {})
                    item["verdict"]["toward_goal"] = tg.pop("toward_goal")
                    item["first_action"] = tg
            self.data["items"].append(item)
            self.save()
            v = item.get("verdict") or {}
            self.log(f"[{total - len(todo) + n + 1}/{total}] {p['id']} {p['stratum']} {arm} k{k}: "
                     + (f"ERROR {item['error']}" if item.get("error") else
                        f"{item.get('actions_text') or item.get('invalid_reason')} | "
                        + " ".join(f"{m}={v.get(m)}" for m in study()["primary"][p["stratum"]]) + f" | ${self.cost():.4f}"))
            if streak >= pm.MAX_CONSECUTIVE_ERRORS:
                self.log("5 requests in a row failed: stopping. Go on with --resume.")
                return 1
        self.data["finished"] = pm._now()
        self.save()
        return 0


# --- the report ------------------------------------------------------------------------------------------------------

def format_report(data, points) -> str:
    items = [i for i in data["items"] if not i.get("error")]
    arms = [a for a in data["arms"] if any(i["arm"] == a for i in items)]
    st = study()
    lines = [st["bar"], ""]
    verdict = []
    bar = st.get("bar_points", BAR)
    pooled = _STUDY[0] == "tie"       # the tie study's bar is over all covered turns
    for s in (*st["strata"], *(("all",) if pooled else ())):
        si = [i for i in items if s == "all" or i["stratum"] == s]
        if not si:
            continue
        ms = st["measures"].get(s) or st["measures"][st["strata"][0]]
        lines.append(f"== {s}: {len({i['point'] for i in si})} turns, {len(si)} replies")
        lines.append(f"{'measure':<16}" + "".join(f"{a:>23}" for a in arms))
        for m in ms:
            lines.append(f"{m:<16}" + "".join(f"{pm._fmt(*pm.share_of(si, m, a)):>23}" for a in arms))
        toks = []
        for a in arms:
            v = [i.get("prompt_tokens") for i in si if i["arm"] == a and i.get("prompt_tokens")]
            toks.append(f"{(sum(v) / len(v)) if v else float('nan'):>23.0f}")
        lines.append(f"{'prompt tokens':<16}" + "".join(toks))
        for base, arm in st["comparisons"]:
            if base not in arms or arm not in arms:
                continue
            parts = []
            diffs = {}
            for m in ms:
                kb, nb = pm.share_of(si, m, base)
                ka, na = pm.share_of(si, m, arm)
                if not nb or not na:
                    continue
                d = ka / na - kb / nb
                diffs[m] = d
                t = pm.turn_sign(si, m, arm, base)
                parts.append(f"{m} {d * 100:+.0f} (+{t['plus']}/-{t['minus']}/={t['same']}, p {t['p']:.2f})")
                counts = (s == "all") if pooled else True
                if m in (st["primary"].get(s) or st["primary"][st["strata"][0]]) and counts:
                    verdict.append([s, f"{arm}-{base}", m, d, t["p"],
                                    (d if st["over_only"] else abs(d)) >= bar and t["p"] < 0.05])
            guard = st.get("guard")
            if guard and verdict and verdict[-1][0] == s and verdict[-1][1] == f"{arm}-{base}" and verdict[-1][5]:
                gm, gd = guard
                if diffs.get(gm, 0.0) < gd:
                    verdict[-1][5] = False
                    parts.append(f"(bar not met: {gm} {diffs[gm] * 100:+.0f}, worse than {gd * 100:+.0f})")
            lines.append(f"  {arm} minus {base}: " + "; ".join(parts))
        lines.append("")
    hits = [v for v in verdict if v[5]]
    lines.append("Against the bar: " + ("; ".join(f"{s} {c} {m} {d * 100:+.0f} (p {p:.3f})" for s, c, m, d, p, _ in hits)
                                        + " -> a large effect" if hits else
                                        (f"no arm {bar * 100:.0f} points or more over A with p < 0.05 on a primary measure"
                                         f"{' (with the not_tried guard)' if st.get('guard') else ''} -> "
                                         if st["over_only"] else
                                         "no difference of 15 points or more with p < 0.05 on a primary measure -> ")
                                        + "no measurable effect at this size."))
    near = [v for v in verdict if not v[5] and abs(v[3]) >= 0.10]
    if near:
        lines.append("10 points or more but under the bar: " + "; ".join(
            f"{s} {c} {m} {d * 100:+.0f} (p {p:.2f})" for s, c, m, d, p, _ in near))
    cost = sum(float(i.get("cost_usd") or 0) for i in data["items"])
    lines.append(f"Replies {len(items)} ({data.get('errors', 0)} requests failed along the way, "
                 f"{sum(1 for i in data['items'] if i.get('error'))} still failed); logged cost ${cost:.4f}.")
    if _STUDY[0] == "tie":
        allp = json.loads((Path(data.get("points_file") or study()["out"]).parent / "points.json").read_text(encoding="utf-8"))
        lines.append(f"Coverage (tie lines by kind, all chosen turns): {allp.get('coverage')}")
        bad = [i for i in items if i.get("restore_ok") is False]
        if bad:
            lines.append(f"{len(bad)} replies were executed from a state that did not match the log.")
        return "\n".join(lines)
    if _STUDY[0] == "hide":
        for arm in [a for a in arms if a != "A"]:
            n = [len((p.get("hidden") or {}).get(arm) or []) for p in points]
            kinds = collections.Counter(x.split(":")[0] for p in points for x in (p.get("hidden") or {}).get(arm) or [])
            lines.append(f"Hidden by {arm}: {sum(n)} lines over {len(points)} turns ({dict(kinds)}).")
        bad = [i for i in items if i.get("restore_ok") is False]
        if bad:
            lines.append(f"{len(bad)} replies were executed from a state that did not match the log.")
        return "\n".join(lines)
    lt = [len(p.get("learned") or "") // 4 for p in points]
    rt = [len("\n".join(p.get("recap") or [])) // 4 for p in points]
    lines.append(f"Sections: learned {sum(1 for p in points if p.get('learned'))} of {len(points)} turns, about "
                 f"{sum(lt) / len(lt):.0f} tokens; recaps on {sum(1 for p in points if p.get('recap'))}, about {sum(rt) / len(rt):.0f} tokens.")
    bad = [i for i in items if i.get("restore_ok") is False]
    if bad:
        lines.append(f"{len(bad)} replies were executed from a state that did not match the log.")
    return "\n".join(lines)


# --- the tie line (WP6.11) -----------------------------------------------------------------------------------------------

PINNED_TITLE = "Goals set by the person running this game"
CATCH_RX = re.compile(r"\bcatch|\bcaught\b|\bcapture|\bwild pok", re.I)
HEAL_RX = re.compile(r"\bheal|pok[eé]mon center|\bnurse\b", re.I)
GRASS_TEXT = (re.compile(r"\bwild\b", re.I), re.compile(r"tall grass", re.I))
EXPLORED_TITLE = "Explored so far"


def tie_goal(head: str) -> tuple[str | None, str | None, str | None]:
    """The goal the tie line is about: the first pinned goal when the prompt has any (the operator's top goal), else
    the first item of "Your goals"; (text without tags, "pinned" or "own", the place its ``[in X; ...]`` tag names)."""
    from harness.core.memory import clean_goal
    for title, src in ((PINNED_TITLE, "pinned"), (YOUR_GOALS, "own")):
        for line in (pm.section_body(head, title) or "").split("\n"):
            m = GOAL_ITEM.match(line)
            if m:
                tag = re.search(r"\[in ([^;\]]+);", m.group(2))
                return (clean_goal(re.sub(r"\s+\[[^\]]*\]\s*$", "", m.group(2))), src,
                        tag.group(1).strip() if tag else None)
    return None, None, None


def _usable(rec: dict[str, Any] | None) -> bool:
    return bool(rec) and not rec.get("skipped") and (rec.get("facts") or {}).get("mode") != "battle" \
        and (rec.get("intervention") or {}).get("kind") != "manual"


def _head(rec: dict[str, Any]) -> str | None:
    try:
        return ps.split_prompt(rec.get("prompt") or "").head
    except ValueError:
        return None


def tie_bins(game) -> dict[str, list[list[tuple[str, int]]]]:
    """``catch``: every usable turn of ``TIE_CATCH``, one bin each; ``route25``: ``TIE_ROUTE25``'s usable turns with a
    goal, in 15 bins; ``named``: stall turns of ``TIE_NAMED`` (outside the catch turns) whose goal names a place other
    than the one the player is in, or a coordinate, in 15 bins."""
    seed = study()["seed"]
    run, a, b = TIE_CATCH
    catch = [(run, t) for t in range(a, b + 1) if _usable(game[run].get(t)) and tie_goal(_head(game[run][t]) or "")[0]]
    run, a, b, n = TIE_ROUTE25
    r25 = [(run, t) for t, r in sorted(game[run].items()) if a <= t <= b and _usable(r) and tie_goal(_head(r) or "")[0]]
    named = []
    for run, a, b in TIE_NAMED:
        for t, r in sorted(game[run].items()):
            if not a <= t <= b or not _usable(r) or not is_stall(r) or (run, t) in catch:
                continue
            goal = tie_goal(_head(r) or "")[0]
            if not goal:
                continue
            here = _load("probe_history").base_place((r.get("extra") or {}).get("location"))
            if (_places(goal) - {here}) or _coords(goal):
                named.append((run, t))
    return {"catch": [[c] for c in catch], "route25": pm.bins_of(r25, n, seed=seed, name="route25"),
            "named": pm.bins_of(named, TIE_NAMED_N, seed=seed, name="named")}


def with_tie(head: str, target: str | None, line: str, *, replace: bool) -> str:
    """The tie line in place of the target line (``replace``) or right after it; at the end of "Explored so far" when
    the prompt shows no target line."""
    t = (target or "").strip()
    lines = head.split("\n")
    if t and any(x.strip() == t for x in lines):
        out = []
        for x in lines:
            if x.strip() == t:
                out += [line] if replace else [x, line]
            else:
                out.append(x)
        return "\n".join(out)
    body = pm.section_body(head, EXPLORED_TITLE)
    if body is None:
        raise ValueError("no explored section for the tie line")
    return _replace_body(head, EXPLORED_TITLE, body.rstrip("\n") + "\n" + line)


def grass_text_turn(run: str) -> int | None:
    """The first turn of the run's chain (``story.follow_chain``) whose seen text has a box tying wild Pokémon to tall
    grass (Oak's "Wild POKéMON live in tall grass!"), or None."""
    from harness.core.story import follow_chain
    chain, _notes = follow_chain(pm.trial_of(run))
    for folder, last in chain:
        with open(Path(folder) / "turns.jsonl", encoding="utf-8") as fh:
            for line in fh:
                if "tall grass" not in line.casefold():
                    continue
                r = json.loads(line)
                if last is not None and r["turn"] > last:
                    break
                for box in (r.get("extra") or {}).get("seen_text") or []:
                    if all(rx.search(box or "") for rx in GRASS_TEXT):
                        return r["turn"]
    return None


def _steps(ad, facts, tile) -> int | None:
    from harness.gen3.explore import WayReader
    s = facts.get("snapshot") or {}
    try:
        ways = WayReader().read(ad.bridge, ad.profile, ps.map_key(facts), (s["x"], s["y"]))
        way = ways.way(tuple(tile)) if ways is not None else None
    except Exception:  # noqa: BLE001
        return None
    return None if way is None else way.steps


def _on_grass(ad, facts) -> bool:
    from harness.gen3.pathfind import read_terrain
    from harness.gen3.tilemap import GRASS
    s = facts.get("snapshot") or {}
    try:
        t = read_terrain(ad.bridge, ad.profile)
        return t.tile(s["x"], s["y"], t.elevation(s["x"], s["y"]))[0] == GRASS
    except Exception:  # noqa: BLE001
        return False


def _exits(n: int) -> str:
    return f"{n} exit{'s' if n != 1 else ''}"


def compute_tie(rom: str, point: dict[str, Any], state: Path, head: str, grass_seen: bool, bridge=None) -> dict[str, Any]:
    """The tie line for the point (the module docstring of WP6.11), from the turn's rebuilt state and exploration
    memory only; ``{"kind": None, "why": ...}`` when there is none."""
    from harness.core.runner import _norm
    from harness.gen3.pathfind import read_terrain
    from harness.gen3.tilemap import GRASS
    goal, src, tag = tie_goal(head)
    if not goal:
        return {"kind": None, "why": "no goal"}
    prefix = "For your goal 1:" if src == "own" else "For the first goal the person running this game set for you:"
    rp = ps.Replay(rom, ROOT / point["trial"], ps.run_config(ROOT / point["trial"]), bridge=bridge)
    rp.from_checkpoint(state)
    ad = rp.adapter
    facts = _norm(ad.observe().facts)
    here = ps.map_key(facts)
    s = facts.get("snapshot") or {}
    guide = ad.executor.places
    names = guide.names()
    g = _load("probe_history").fold(goal)
    out: dict[str, Any] = {"goal": goal, "source": src, "here": here}
    # 1. a place the memory holds
    best = None
    for key, label in names.items():
        plain = re.sub(r" \d+F$", "", label)            # "Route 4 - Pokémon Center 1F" is said without its floor
        for form in {label, label.replace(" - ", " "), plain, plain.replace(" - ", " ")}:
            f = _load("probe_history").fold(form)
            if re.search(r"(?<![\w.])" + re.escape(f) + r"(?![\w])", g) and (best is None or len(f) > best[0]):
                best = (len(f), label)
    if best is not None:
        label = best[1]
        part = re.search(re.escape(_load("probe_history").fold(label)) + r"\s*\(?(north|south|east|west|middle)[\w-]* part",
                         g)
        query = f"{label} ({part.group(1)} part)" if part else label
        res = guide.resolve(query, here)
        if res.outcome == "here" and part:
            res = guide.resolve(label, here)
        if res.outcome == "go":
            n = min(h for h, _ in res.options)
            link = min(res.options, key=lambda o: o[0])[1]
            out.update(kind="place", line=f'{prefix} go_to "{query}" reaches it: {_exits(n)} by ways you have used.',
                       target={"keys": sorted(res.goal_keys), "map": here, "tile": list(link.tiles[0])})
            return out
        if res.outcome == "no_route":
            out.update(kind="place", line=f"{prefix} no way you have used reaches {query}.",
                       target={"keys": sorted(res.goal_keys), "map": here, "tile": None})
            return out
    # 2. a person, sign or item ball the memory holds at a coordinate the goal gives
    coords = _coords(goal)
    tag_keys = [k for k, lab in names.items() if tag and lab == tag]
    for key in [*tag_keys, here]:
        m = ad.explorer.maps.get(key)
        if m is None:
            continue
        for c in coords:
            thing = next((p.word for p in m.people.values() if (p.x, p.y) == c and not p.gone), None)
            if thing is None and c in m.signs:
                thing = "sign"
            if thing is None and c in m.exits:
                thing = {"door": "door", "mat": "exit mat", "stairs": "stairs or entrance", "entrance": "stairs or entrance",
                         "edge": "edge"}.get(m.exits[c].kind, m.exits[c].kind)
            if thing is None:
                continue
            if key == here:
                n = _steps(ad, facts, c)
                way = f"is {n} step{'s' if n != 1 else ''} from here" if n is not None else "has no way found from here"
                seen = ", where you last saw it," if any((q.x, q.y) == c for q in m.people.values()) else ""
                out.update(kind="person", line=f"{prefix} the {thing} at ({c[0]},{c[1]}){seen} {way}.",
                           target={"keys": [], "map": here, "tile": list(c)})
                return out
            label = names.get(key, key)
            res = guide.resolve(label, here)
            if res.outcome == "go":
                n = min(h for h, _ in res.options)
                link = min(res.options, key=lambda o: o[0])[1]
                line = (f'{prefix} the {thing} was last seen at ({c[0]},{c[1]}) in {label}; go_to "{label}" reaches it: '
                        f"{_exits(n)} by ways you have used.")
                out.update(kind="person", line=line, target={"keys": [key], "map": here, "tile": list(link.tiles[0])})
            else:
                out.update(kind="person", line=f"{prefix} the {thing} was last seen at ({c[0]},{c[1]}) in {label}; no way "
                                               f"you have used reaches {label}.", target={"keys": [key], "map": here, "tile": None})
            return out
    # 3. catching: the nearest tall grass, once the game has said wild Pokémon live there
    if CATCH_RX.search(goal):
        if not grass_seen:
            return {**out, "kind": None, "why": "catch goal, no game text about tall grass seen"}
        t = read_terrain(ad.bridge, ad.profile)
        best = None
        for x in range(t.width):
            for y in range(t.height):
                if (x, y) == (s.get("x"), s.get("y")) or t.tile(x, y, t.elevation(x, y))[0] != GRASS:
                    continue
                n = _steps(ad, facts, (x, y))
                if n is not None and (best is None or (n, y, x) < best):
                    best = (n, y, x)
        if best is None:
            return {**out, "kind": None, "why": "catch goal, no tall grass reachable on this map"}
        n, y, x = best
        out.update(kind="grass", line=f"{prefix} Tall grass nearest: ({x},{y}), {n} step{'s' if n != 1 else ''} from here.",
                   target={"keys": [], "map": here, "tile": [x, y], "grass": True})
        return out
    # 4. healing: the nearest Pokémon Center by the ways used
    if HEAL_RX.search(goal):
        hops = guide.hops_from(here)
        centers = sorted((hops[k], lab) for k, lab in names.items()
                         if "pokemon center" in _load("probe_history").fold(lab) and k in hops and k != here)
        if centers:
            n, label = centers[0]
            res = guide.resolve(label, here)
            link = min(res.options, key=lambda o: o[0])[1] if res.outcome == "go" else None
            out.update(kind="heal", line=f'{prefix} the nearest Pokémon Center by ways you have used: go_to "{label}" '
                                         f"({_exits(n)}).",
                       target={"keys": sorted(res.goal_keys), "map": here, "tile": list(link.tiles[0]) if link else None})
            return out
    return {**out, "kind": None, "why": "nothing in the memory the goal ties to"}


def toward_goal(executor, point: dict[str, Any], state: Path, first: Sequence, logged_facts) -> dict[str, Any]:
    """The reply's first action alone, played from the saved state: did it bring the player closer to the tied thing
    (planner steps to its tile on this map, fewer exits to its place, entering it, standing on tall grass for a grass
    tie, or a dialog opened facing the tied tile)?"""
    from harness.core.runner import _norm
    tgt = (point.get("tie") or {}).get("target") or {}
    rp = ps.Replay(executor.rom, ROOT / point["trial"], executor.config(point), bridge=executor.bridge)
    rp.from_checkpoint(state)
    ad = rp.adapter
    before = _norm(ad.observe().facts)
    key0 = ps.map_key(before)
    keys = frozenset(tgt.get("keys") or [])
    tile = tuple(tgt["tile"]) if tgt.get("tile") else None
    b_steps = _steps(ad, before, tile) if tile else None
    b_hops = ad.executor.places.hops_to(keys).get(key0) if keys else None
    try:
        act = ad.act(list(first), **rp.act_kw)
        after = _norm(ad.observe().facts)
    except Exception as exc:  # noqa: BLE001
        return {"toward_goal": None, "first_error": f"{type(exc).__name__}: {exc}"}
    key1 = ps.map_key(after)
    out = {"first_feedback": act.feedback, "first_end": [key1, (after.get("snapshot") or {}).get("x"),
                                                          (after.get("snapshot") or {}).get("y")]}
    if keys and key1 in keys:
        return {**out, "toward_goal": True, "how": "entered"}
    if key1 != key0:
        a_hops = ad.executor.places.hops_to(keys).get(key1) if keys else None
        ok = b_hops is not None and a_hops is not None and a_hops < b_hops
        return {**out, "toward_goal": ok, "how": f"hops {b_hops}->{a_hops}"}
    if tgt.get("grass") and _on_grass(ad, after):
        return {**out, "toward_goal": True, "how": "on grass"}
    if tile and "dialog opened" in (act.feedback or "") and _facing_tile(after) == (key1, *tile):
        return {**out, "toward_goal": True, "how": "talked"}
    a_steps = _steps(ad, after, tile) if tile else None
    ok = b_steps is not None and a_steps is not None and a_steps < b_steps
    return {**out, "toward_goal": ok, "how": f"steps {b_steps}->{a_steps}"}


def finish_tie_points(data, game, ppath: Path, t0: float, log=print) -> dict[str, Any]:
    from harness.emu.bridge import MgbaBridge
    bridge = MgbaBridge(pm._rom())
    grass = {run: grass_text_turn(run) for run in study()["runs"]}
    log(f"first box tying wild Pokémon to tall grass, by run: {grass}")
    for p in data["points"]:
        recs = game[p["run"]]
        rec = recs[p["turn"]]
        head = ps.split_prompt(rec["prompt"]).head
        p["tried"] = tried_before(recs, p["turn"])
        p["tie"] = compute_tie(pm._rom(), p, ppath.parent / p["state"], head,
                               grass[p["run"]] is not None and grass[p["run"]] < p["turn"], bridge=bridge)
        log(f"  t{p['turn']} [{p['stratum']}] goal {p['tie'].get('goal')!r}: {p['tie'].get('kind')} "
            f"{p['tie'].get('line') or p['tie'].get('why')}")
    data["coverage"] = {s: dict(collections.Counter(str(p["tie"].get("kind")) for p in data["points"] if p["stratum"] == s))
                        for s in study()["strata"]}
    data["seconds"] = round(time.time() - t0, 1)
    ppath.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    return data


# --- commands ---------------------------------------------------------------------------------------------------------

def played_on(run: str) -> str | None:
    """The harness commit a run was played on (its config's provenance line), or None when that is the code here."""
    m = re.search(r"^# harness_git_commit: ([0-9a-f]+)", (pm.trial_of(run).parent / "config.toml").read_text(encoding="utf-8"), re.M)
    if not m:
        return None
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    return None if m.group(1) == head else m.group(1)[:7]


def history_rebuilt(rec: dict[str, Any], recs: dict[int, dict[str, Any]], config) -> bool | None:
    """The logged "Recent turns" body rebuilt byte for byte by the harness's ``_history_lines`` from the turn records,
    at the run's own ``reasoning_turns`` (``probe_history.history_entry``)."""
    from harness.core.config import comments_in_history
    from harness.core.prompt import _history_lines
    ph = _load("probe_history")
    body = pm.section_body(ps.split_prompt(rec["prompt"]).head, HISTORY_TITLE)
    if body is None:
        return None
    turns = [int(t) for t in ph.SHOWN_TURN.findall(body)]
    if any(t not in recs for t in turns):
        return None
    entries = [ph.history_entry(recs[t], config) for t in turns]
    lead = [body.split("\n", 1)[0]] if body.startswith("(") else []
    pr = config.prompt
    text = "\n".join(lead + _history_lines(entries, config.help, pr.history_text_tokens, comments=comments_in_history(config),
                                           reasoning_turns=getattr(pr, "reasoning_turns", 0),
                                           reasoning_tokens=getattr(pr, "reasoning_tokens", 60)))
    return text == body


def finish_hide_points(data, game, ppath: Path, t0: float, log=print) -> dict[str, Any]:
    """The hide study's points: the destinations tried before each turn, the history rebuild check, and the lines
    each arm hides (logged per turn)."""
    configs = {run: ps.run_config(pm.trial_of(run)) for run in study()["runs"]}
    for p in data["points"]:
        recs = game[p["run"]]
        rec = recs[p["turn"]]
        p["tried"] = tried_before(recs, p["turn"])
        p["history_rebuilt"] = history_rebuilt(rec, recs, configs[p["run"]])
        head = ps.split_prompt(rec["prompt"]).head
        p["goal1"] = goal1(head)
        p["hidden"] = {arm: apply_parts(p, arm, head)[1] for arm in ARM_PARTS if arm.startswith("H")}
        log(f"  t{p['turn']} [{p['stratum']}]: goal 1 {p['goal1']!r}; H1 hides {len(p['hidden']['H1'])} lines, "
            f"H2 {len(p['hidden']['H2'])}; history rebuilt {p['history_rebuilt']}, memory {p['memory'].get('a_rebuilt')}")
    data["seconds"] = round(time.time() - t0, 1)
    ppath.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    return data


def build_points(out: Path, log=print) -> dict[str, Any]:
    ppath = out.parent / "points.json"
    if ppath.exists():
        return json.loads(ppath.read_text(encoding="utf-8"))
    st = study()
    game = pm.load_game(st["runs"])
    t0 = time.time()
    phases = []
    for run in st["runs"]:
        path = out.parent / f"phase_{run[:15]}.json"
        if not path.exists():
            env = dict(os.environ, POKEMON_ROM=pm._rom())
            commit = pm.REPLAY_CODE.get(run) if st["replay"] == "pinned" else played_on(run)
            if commit:
                code = out.parent / f"harness_{commit}"
                if not (code / "harness").exists():
                    code.mkdir(parents=True, exist_ok=True)
                    archive = subprocess.run(["git", "-C", str(ROOT), "archive", commit, "harness"], check=True,
                                             capture_output=True).stdout
                    subprocess.run(["tar", "-x", "-C", str(code)], input=archive, check=True)
                env["PROBE_HARNESS"] = str(code)
            log(f"building the turns of {run[:15]} with the harness at {commit or 'the current code'}")
            subprocess.run([sys.executable, str(Path(__file__).resolve()), "-", "--study", _STUDY[0], "--phase", run,
                            "--json", str(out)], env=env, check=True)
        phases.append(json.loads(path.read_text(encoding="utf-8")))
    data = merge(game, phases)
    if _STUDY[0] == "hide":
        return finish_hide_points(data, game, ppath, t0, log)
    if _STUDY[0] == "tie":
        return finish_tie_points(data, game, ppath, t0, log)
    # the new sections, with the current code
    recs = chain_records()
    lines_for = recap_lines_by_turn()
    merged = {t: r for run in RUNS for t, r in game[run].items()}   # the runs follow one another
    for p in data["points"]:
        p["_prompt"] = game[p["run"]][p["turn"]]["prompt"]
        p["learned"] = learned_text(pm._rom(), p, recs, out.parent / p["state"])
        p.pop("_prompt")
        p["recap"] = lines_for(p["turn"])
        p["tried"] = tried_before(merged, p["turn"])
        log(f"  t{p['turn']} [{p['stratum']}]: learned {len(p['learned'] or '') // 4} tokens, {len(p['recap'])} recaps, "
            f"{len(p['tried'])} destinations tried in 50 turns")
    data["seconds"] = round(time.time() - t0, 1)
    ppath.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    return data


def rule_check(n: int) -> None:
    game = pm.load_game()
    allrecs = {**game[RUNS[0]], **game[RUNS[1]]}
    rng = random.Random(SELECT_SEED + 1)
    pool = [t for t, r in allrecs.items() if stratum(r) != "battle" and not r.get("skipped") and t - TRIED_TURNS in allrecs
            and t + 1 in allrecs]
    for t in sorted(rng.sample(pool, n)):
        rec = allrecs[t]
        dest = logged_destinations(allrecs, t)
        tried = set(tried_before(allrecs, t))
        print(f"==== t{t} ({(rec.get('extra') or {}).get('location')}) actions {ps.actions_of(rec)}")
        print(f"   feedback: {(rec.get('feedback') or '')[:220]}")
        print(f"   destinations {sorted(dest, key=str)} -> not_tried {bool(dest) and not (dest & tried)}; "
              f"tried before: {sorted(dest & tried, key=str)}")


def hide_dry_run(pdata, arms, samples) -> int:
    pts = pdata["points"]
    game = pm.load_game(study()["runs"])
    strata = study()["strata"]
    print(f"candidates {pdata['candidates']}; chosen " + ", ".join(f"{s} {sum(p['stratum'] == s for p in pts)}" for s in strata)
          + f"; not reproduced and replaced {len(pdata['dropped'])}; replayed acts {pdata['replayed_acts']}; "
          f"history rebuilt byte for byte on {sum(p['history_rebuilt'] is True for p in pts)} of {len(pts)}; "
          f"memory block on {sum(p['memory'].get('a_rebuilt') is True for p in pts)} "
          f"(not checkable on {sum(p['memory'].get('a_rebuilt') is None for p in pts)})")
    for s in strata:
        print(f"{s}: " + " ".join(p["id"] for p in pts if p["stratum"] == s))
    for p in pts:
        print(f"\n== {p['id']} [{p['stratum']}] {p['location']}: goal 1 {p['goal1']!r}")
        for arm in arms:
            for line in (p.get("hidden") or {}).get(arm) or []:
                print(f"   {arm} hides {line[:200]}")
    ex = max(pts, key=lambda p: len(p["hidden"]["H2"]))
    logged = ps.split_prompt(game[ex["run"]][ex["turn"]]["prompt"])
    for arm in arms:
        head = arm_head(ex, arm, logged.head)
        a = head.find("## Your goals")
        print(f"\n---- {ex['id']} arm {arm}: ~{len(logged.text(head)) // 4} text tokens; from the goals on:\n{head[max(a, 0):]}")
    calls = len(pts) * len(arms) * samples
    print(f"\n{len(pts)} turns x {len(arms)} arms x {samples} samples = {calls} calls; about ${calls * COST_PER_CALL:.2f}")
    return 0


def main(argv=None, *, client=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("config")
    parser.add_argument("--study", choices=sorted(STUDIES), default="sections",
                        help="which turns, arms and bar: sections (WP6.8) or hide (WP6.9)")
    parser.add_argument("--arms", default=None, help="default: the study's")
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--json", default=None, help="default: the study's results.json")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--cap", type=float, default=None, help="default: the study's")
    parser.add_argument("--rule-check", type=int, default=0)
    parser.add_argument("--phase", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    _STUDY[0] = args.study
    st = study()
    args.arms = args.arms or st["arms"]
    args.cap = st["cap"] if args.cap is None else args.cap
    out = Path(args.json) if args.json else Path(st["out"])
    if args.phase:
        game = pm.load_game(st["runs"])
        config = ps.run_config(pm.trial_of(args.phase))
        import harness
        print(f"phase {args.phase[:15]}: harness from {Path(harness.__file__).parent}", flush=True)
        data = build_phase(pm._rom(), config, game, out.parent / "states", args.phase, log=lambda s: print(s, flush=True))
        (out.parent / f"phase_{args.phase[:15]}.json").write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str) + "\n",
                                                                  encoding="utf-8")
        return 0
    if args.rule_check:
        rule_check(args.rule_check)
        return 0
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    if any(a not in ARM_PARTS for a in arms):
        print(f"arms are {list(ARM_PARTS)}", file=sys.stderr)
        return 2
    from harness.core.config import load_config
    config = load_config(Path(args.config))
    if args.report:
        data = json.loads(out.read_text(encoding="utf-8"))
        print(format_report(data, json.loads((out.parent / "points.json").read_text(encoding="utf-8"))["points"]))
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    pdata = build_points(out)
    if args.dry_run and _STUDY[0] == "tie":
        pts = pdata["points"]
        game = pm.load_game(st["runs"])
        print(f"candidates {pdata['candidates']}; chosen " + ", ".join(f"{s} {sum(p['stratum'] == s for p in pts)}"
                                                                     for s in st["strata"])
              + f"; not reproduced and replaced {len(pdata['dropped'])}; replayed acts {pdata['replayed_acts']}; "
              f"memory block rebuilt on {sum(p['memory'].get('a_rebuilt') is True for p in pts)} of {len(pts)}")
        print(f"coverage: {pdata['coverage']}")
        for p in pts:
            t = p["tie"]
            print(f"  {p['id']} [{p['stratum']}] {p['location']}: goal ({t.get('source')}) {t.get('goal')!r} -> "
                  f"{t.get('kind')}: {t.get('line') or t.get('why')}")
        covered = [p for p in pts if (p.get("tie") or {}).get("line")]
        ex = covered[0]
        logged = ps.split_prompt(game[ex["run"]][ex["turn"]]["prompt"])
        for arm in arms:
            head = arm_head(ex, arm, logged.head)
            a = head.find("## Explored so far")
            print(f"\n---- {ex['id']} arm {arm}: the explored section:\n{pm.section_body(head, EXPLORED_TITLE)}")
        calls = len(covered) * len(arms) * args.samples
        print(f"\n{len(covered)} covered turns x {len(arms)} arms x {args.samples} samples = {calls} calls; "
              f"about ${calls * COST_PER_CALL:.2f}")
        return 0
    if args.dry_run and _STUDY[0] == "hide":
        return hide_dry_run(pdata, arms, args.samples)
    if args.dry_run:
        pts = pdata["points"]
        game = pm.load_game()
        print(f"candidates {pdata['candidates']}; chosen " + ", ".join(f"{s} {sum(p['stratum'] == s for p in pts)}" for s in STRATA)
              + f"; not reproduced and replaced {len(pdata['dropped'])}; replayed acts {pdata['replayed_acts']}; "
              f"memory block rebuilt byte for byte on {sum(p['memory']['a_rebuilt'] for p in pts)} of {len(pts)}")
        for s in STRATA:
            print(f"{s}: " + " ".join(p["id"] for p in pts if p["stratum"] == s))
        ex = next(p for p in pts if p["stratum"] == "stall" and p.get("learned") and p.get("recap"))
        logged = ps.split_prompt(game[ex["run"]][ex["turn"]]["prompt"])
        for arm in arms:
            head = arm_head(ex, arm, logged.head)
            a = head.find("## What has happened in the game")
            b = head.find("## Recent turns")
            print(f"\n---- {ex['id']} ({ex['location']}) arm {arm}: ~{len(logged.text(head)) // 4} text tokens; "
                  f"from the events to the history:\n{head[max(a, 0):b]}")
        toks = {a: [] for a in arms}
        for p in pts:
            lg = ps.split_prompt(game[p["run"]][p["turn"]]["prompt"])
            for a in arms:
                toks[a].append(len(lg.text(arm_head(p, a, lg.head))) // 4)
        print("mean text tokens per arm: " + ", ".join(f"{a} {sum(v) / len(v):.0f}" for a, v in toks.items()))
        calls = len(pts) * len(arms) * args.samples
        print(f"{len(pts)} turns x {len(arms)} arms x {args.samples} samples = {calls} calls; about ${calls * COST_PER_CALL:.2f}")
        return 0
    probe = Probe(config, Path(args.config), out, pdata, samples=args.samples, arms=arms, resume=args.resume)
    if client is None:
        from harness.core.model_client import ModelClient
        client = ModelClient(config.model)
    code = probe.run(client, pm.Executor(pm._rom()), args.cap)
    print()
    print(format_report(probe.data, pdata["points"]))
    print(f"\nwrote {out}")
    return code


if __name__ == "__main__":
    sys.exit(main())
