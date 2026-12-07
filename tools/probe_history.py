"""Does showing the model its own last reasoning keep it to its plan? (WP6.7) A replay probe on logged prompts.

    .venv/bin/python tools/probe_history.py CONFIG [--n 50] [--samples 3] [--json OUT] [--dry-run]
                                            [--resume] [--report] [--cap 0.60] [--rule-check 20]

A sibling of ``probe_memory.py`` (WP6.6), whose replayer, executor and model calls it uses.

**The question** (the user's complaint: the model "forgets where it's going"; Dec 6, 2026, T8060 to T8065 of
``runs/20261206-190256_*``: on an operator's hint it walked north on Route 6 to catch Pokémon for two turns,
then at T8063 walked back south for the Vermilion Gym). WP8.30 can show the reasoning of the newest
``prompt.reasoning_turns`` lines of "Recent turns" (``Turn N: you thought "..." and asked ...``). Does that
change what the model does?

**The turns.** Non-battle turns of ``RUNS`` (Qwen 4 35B, turns 7140 to 8117, both played on 6202948, before
WP8.30, so no logged prompt shows a thought; the second run is operator-assisted), not skipped, whose logged
"Recent turns" block the harness's own ``_history_lines`` rebuilds byte for byte with ``reasoning_turns`` 0
from the turn records (``history_entries``; checked on every candidate, ``--rule-check`` prints the count),
and whose shown turns hold at least 3 that played a reply with a reasoning. Three strata, ``--n`` each, in
this order of precedence:

- ``reversal``: the logged act doubles back (``doubles_back`` below, on the logged next turn's facts), or the
  logged reasoning drops the plan (``plan_named`` false, both token sets not empty);
- ``stall``: an area notice or an escalation shown, or ``turns_since_novelty`` 12 or more;
- ``other``: the rest.

Bins of equal count in game order, a seeded order inside each (``SELECT_SEED``), the first candidate whose
state reproduces (as ``probe_memory``: the nearest earlier checkpoint, the logged actions replayed through
``act``, every turn's facts and frame checked). T8063 and T8064 go first in their bins (``FORCED``).

**The arms**, each the logged prompt with only the body of "## Recent turns" changed:

- ``A`` as logged;
- ``R`` the same entries rendered by ``_history_lines`` with ``reasoning_turns`` 3 and ``reasoning_tokens`` 60
  (WP8.30's rendering): the newest 3 lines whose turn played a reply with a reasoning start ``you thought
  "<reasoning, cut visibly past 60 tokens>" and asked``. The reasoning is the logged reply's, as
  ``parse_reply`` reads it.

**Plan tokens** (``plan_tokens``, a rule fixed before sampling, after the hand check below): from a reasoning,
lower-cased with accents removed: (1) every place of ``PLACES`` named (base names of the location labels of
the game, e.g. "route 6", "vermilion city", also a town's first word alone), except a mention right after
near, from, in, at, on, of, inside, leaving, left, exited or within, or with "between" in the 6 words before
it (where the player is, not where it is going), and except the place the player is in, unless it is the
only place named; (2) every coordinate ``(x,y)`` or ``[x, y]``; (3) an activity: catch, heal (also "pokemon
center", "nurse"), gym (also "leader", "badge"), mart (also "shop", "buy"); (4) directions of travel, logged
but not part of the plan (``key_tokens``: they change with every detour, and a compass word often says where
the player stands).

The **plan** at a turn is the union of the key tokens of the reasonings the R arm shows (the newest 3 shown
turns with a reasoning); coordinates only from reasonings written on the map of the turn.

The rule was read by hand on 20 logged pairs drawn with ``SELECT_SEED + 1`` and on T8060 to T8066 before
sampling (``--rule-check 20``); the agreement is in the report.

**Measures** (thresholds fixed before sampling, ``BAR_TEXT``):

- primary ``plan_kept``: true when the reply's reasoning names a token of the plan (``plan_named``), or the
  act entered a place of the plan, or ended fewer planner steps from a coordinate of the plan than it began;
  false when it names only other key tokens; undetermined (left out) when it names none, or the plan is empty;
- primary ``doubles_back``: the act ends on a map the player stood on at the start of one of the 3 turns
  before, other than the map it began on;
- primary ``new_ground`` and ``toward_target`` as in ``probe_memory``;
- ``valid``, ``thought_quoted`` (the reply shares a 4-word phrase with one of the 3 reasonings R shows; in A
  a control), ``place_changed``, ``blocked``, prompt tokens.

A large effect: at least 15 percentage points between A and R in the share of a primary measure, with a
paired sign test over turns (a turn counts + when R had the measure on more of its samples) at p < 0.05.
Otherwise: no measurable effect at this size.

**Sampling** as ``probe_memory``: CONFIG's model, thinking off, ``--samples`` seeds
``call_seed(run.base_seed + 7, turn, k)`` shared by the arms, the run stops at ``--cap`` dollars, the results
file is rewritten after every reply and ``--resume`` goes on from it. ``--dry-run`` builds the turns and
states (``points.json``, ``states/``), prints counts, both arms of T8063, the cost estimate, and sends nothing.
``--rule-check N`` prints the plan rule on N logged turn pairs for a reading by hand. Nothing is written into
``runs/``.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import random
import re
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _load(name: str):
    import importlib.util
    key = f"_histprobe_{name}"
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, ROOT / "tools" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[key] = mod
    spec.loader.exec_module(mod)
    return mod


pm = _load("probe_memory")
ps, sc = pm.ps, pm.sc

RUNS = ("20261206-165517_Qwen4-35B-A3B-UD-Q4_K_M_resume_full", "20261206-190256_Qwen4-35B-A3B-UD-Q4_K_M_resume_full")
PLACE_RUNS = ("20261206-070609_Qwen4-35B-A3B-UD-Q4_K_M_resume_full", *RUNS)
SELECT_SEED = 6707
SEED_OFFSET = 7
FORCED = (("20261206-190256_Qwen4-35B-A3B-UD-Q4_K_M_resume_full", 8063),
          ("20261206-190256_Qwen4-35B-A3B-UD-Q4_K_M_resume_full", 8064))
STRATA = ("reversal", "stall", "other")
ARMS = ("A", "R")
REASONING_TURNS = 3
REASONING_TOKENS = 60
BACK_TURNS = 3
DEFAULT_OUT = ROOT / "probes" / "history_qwen4" / "results.json"
COST_PER_CALL = 0.00014
HISTORY_TITLE = "Recent turns, oldest first"
PRIMARY = ("plan_kept", "doubles_back", "new_ground", "toward_target")
MEASURES = ("valid", "plan_kept", "plan_named", "doubles_back", "new_ground", "toward_target", "place_changed",
            "blocked", "thought_quoted")
BAR = 0.15
BAR_TEXT = ("Fixed before sampling: a large effect is a difference of at least 15 percentage points between A and R in "
            "the share of a primary measure (plan_kept, doubles_back, new_ground, toward_target), with a paired sign "
            "test over turns at p < 0.05. Otherwise: no measurable effect at this size.")


# --- the plan rule -------------------------------------------------------------------------------------------

def fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).casefold()


def base_place(label: str | None) -> str | None:
    if not label:
        return None
    return fold(label.split(" - ")[0].split(" (")[0]).strip()


def place_vocabulary(game_records: Sequence[dict[str, Any]]) -> dict[str, str]:
    """Phrase -> place token: every base place of the logged location labels, and a town's or city's first
    word alone when no other place shares it."""
    bases = sorted({b for r in game_records if (b := base_place((r.get("extra") or {}).get("location")))})
    vocab = {b: b for b in bases}
    firsts = collections.Counter(b.split()[0] for b in bases if b.endswith((" city", " town")))
    for b in bases:
        if b.endswith((" city", " town")) and firsts[b.split()[0]] == 1:
            vocab[b.split()[0]] = b
    return vocab


WHERE_WORDS = frozenset({"near", "from", "in", "at", "on", "of", "inside", "leaving", "left", "exited", "within"})
MOVE_VERB =r"(?:go|goes|going|head|heads|heading|walk|walks|walking|move|moves|moving|travel|travelling|traveling|continue|continuing|explore|exploring|proceed|proceeding|return|returning|run|running|cross|crossing)"
DIRS = {"north": "north", "south": "south", "east": "east", "west": "west", "up": "north", "down": "south",
        "left": "west", "right": "east", "northward": "north", "southward": "south", "eastward": "east",
        "westward": "west", "northern": "north", "southern": "south", "eastern": "east", "western": "west"}
DIR_MOVE = re.compile(MOVE_VERB + r"\b(?:\W+\w+){0,3}?\W+(north(?:ward|ern)?|south(?:ward|ern)?|east(?:ward|ern)?|west(?:ward|ern)?|up|down|left|right)\b")
DIR_PART = re.compile(r"\b(north|south|east|west)(?:ern)?\s+(?:exit|edge|side|part|entrance)\b")
COORD = re.compile(r"\((\d{1,3})\s*,\s*(\d{1,3})\)|\[(\d{1,3}),\s*(\d{1,3})\]")
ACTIVITIES = (("catch", re.compile(r"\bcatch|\bcaught\b|\bcapture")),
              ("heal", re.compile(r"\bheal|pokemon center|\bnurse\b")),
              ("gym", re.compile(r"\bgym\b|\bleader\b|\bbadge\b")),
              ("mart", re.compile(r"\bmart\b|\bshop\b|\bbuy\b")))


def plan_tokens(reasoning: str | None, here: str | None, vocab: dict[str, str]) -> set[str]:
    """The plan tokens of one reasoning (see the module docstring); ``here`` is the location label."""
    if not reasoning:
        return set()
    t = fold(reasoning)
    places = set()
    for phrase, place in vocab.items():
        for m in re.finditer(r"(?<![\w.])" + re.escape(phrase) + r"(?![\w])", t):
            before = re.findall(r"[a-z']+", t[max(0, m.start() - 60):m.start()])
            if (before and before[-1] in WHERE_WORDS) or "between" in before[-6:]:
                continue   # where the player is or was, not where it is going
            places.add(place)
    cur = base_place(here)
    if cur in places and len(places) > 1:
        places.discard(cur)
    out = {f"place:{p}" for p in places}
    for m in COORD.finditer(t):
        x, y = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        out.add(f"xy:{int(x)},{int(y)}")
    for m in DIR_MOVE.finditer(t):
        out.add(f"dir:{DIRS[m.group(1)]}")
    for m in DIR_PART.finditer(t):
        out.add(f"dir:{m.group(1)}")
    for name, rx in ACTIVITIES:
        if rx.search(t):
            out.add(f"do:{name}")
    return out


# --- the game's records and the history block ---------------------------------------------------------------

def load_game(runs: Sequence[str] = RUNS) -> dict[str, dict[int, dict[str, Any]]]:
    return pm.load_game(runs)


def reasoning_of(rec: dict[str, Any] | None, config) -> str | None:
    """The reasoning of the reply the turn played, as ``parse_reply`` reads it (None for a skipped turn)."""
    if rec is None or rec.get("skipped") or (rec.get("intervention") or {}).get("kind") == "manual":
        return None   # an operator's hint, goals or pin still leaves the model's reply played
    parsed, _why = sc.parse(rec.get("reply_raw") or "", bool(rec.get("truncated")), config)
    return parsed.reasoning if parsed is not None else None


def history_entry(rec: dict[str, Any], config):
    """The ``HistoryEntry`` the loop added for this turn record (see ``Loop`` after an act, a skip, or a
    manual burst)."""
    from harness.core.memory import HistoryEntry
    from harness.core.reply import presses_cut_text, skip_reason
    from harness.core.runlog import TurnRecord
    ex = rec.get("extra") or {}
    if rec.get("skipped"):
        return HistoryEntry.skipped_turn(rec["turn"], skip_reason(rec.get("invalid_reason"), rec.get("reply_raw")),
                                         episode=ex.get("episode"))
    tr = TurnRecord.from_json(rec)
    h = config.help
    feedback = rec.get("feedback") or ""
    note = ex.get("blocked_note")
    if note and h.action_feedback and h.tile_grid:
        feedback = f"{feedback} {note}"
    manual = (rec.get("intervention") or {}).get("kind") == "manual" if isinstance(rec.get("intervention"), dict) else False
    if manual:
        return HistoryEntry(rec["turn"], tuple(tr.actions), tuple(tr.executed), rec.get("stop_event"), feedback,
                            seen_text=tuple(t for t in ex.get("seen_text") or [] if t), episode=ex.get("episode"),
                            by_operator=True)
    cut = ex.get("presses_cut")
    if cut:
        feedback = f"{feedback} {presses_cut_text(cut['asked'], cut['used'])}".strip()
    comment = ex.get("comment") if isinstance(ex.get("comment"), dict) else None
    return HistoryEntry(rec["turn"], tuple(tr.actions), tuple(tr.executed), rec.get("stop_event"), feedback,
                        comment=(comment or {}).get("text") or None,
                        seen_text=tuple(t for t in ex.get("seen_text") or [] if t), episode=ex.get("episode"),
                        reasoning=reasoning_of(rec, config))


SHOWN_TURN = re.compile(r"^Turn (\d+): ", re.M)


def history_bodies(rec: dict[str, Any], recs: dict[int, dict[str, Any]], config) -> dict[str, Any]:
    """The logged "Recent turns" body, its rebuild with ``reasoning_turns`` 0 and 3, and the turns whose
    reasoning R shows."""
    from harness.core.config import comments_in_history
    from harness.core.prompt import _history_lines
    head = ps.split_prompt(rec["prompt"]).head
    body = pm.section_body(head, HISTORY_TITLE)
    if body is None:
        return {"ok": False, "why": "no history section"}
    turns = [int(t) for t in SHOWN_TURN.findall(body)]
    if not turns or any(t not in recs for t in turns):
        return {"ok": False, "why": "shown turns not in the log"}
    entries = [history_entry(recs[t], config) for t in turns]
    lead = [body.split("\n", 1)[0]] if body.startswith("(") else []
    comments = comments_in_history(config)
    p = config.prompt

    def render(n: int) -> str:
        return "\n".join(lead + _history_lines(entries, config.help, p.history_text_tokens, comments=comments,
                                               reasoning_turns=n, reasoning_tokens=REASONING_TOKENS))
    zero = render(0)
    thinking = [e.turn for e in entries if e.skipped is None and not e.by_operator and (e.reasoning or "").strip()]
    shown = thinking[-REASONING_TURNS:]
    return {"ok": zero == body, "why": None if zero == body else "rebuild differs", "body": body,
            "r_body": render(REASONING_TURNS), "thought_turns": shown,
            "thoughts": {t: next(e.reasoning for e in entries if e.turn == t) for t in shown}}


def head_with_history(head: str, body: str) -> str:
    m = re.search(rf"(?:^|\n\n)## {re.escape(HISTORY_TITLE)}\n(.*?)(?=\n\n## |\Z)", head, re.S)
    return head[:m.start(1)] + body + head[m.end(1):]


def map_of(rec: dict[str, Any] | None) -> str | None:
    if rec is None:
        return None
    return ps.map_key(rec.get("facts") or {})


def left_maps(recs: dict[int, dict[str, Any]], turn: int) -> list[str]:
    """Maps the player stood on at the start of the ``BACK_TURNS`` turns before, other than this turn's."""
    here = map_of(recs.get(turn))
    out = []
    for t in range(turn - BACK_TURNS, turn):
        k = map_of(recs.get(t))
        if k and k != here and k not in out:
            out.append(k)
    return out


def key_tokens(tokens) -> set[str]:
    """The tokens that make the plan: places, activities and coordinates; directions are kept only for the
    record (they change with every detour, and a compass word often says where the player stands)."""
    return {t for t in tokens if not t.startswith("dir:")}


def plan_of(recs, turn: int, thought_turns: Sequence[int], config, vocab) -> dict[str, Any]:
    """The plan: the union of the key tokens of the shown reasonings, coordinates only from reasonings written
    on the map of this turn (they are tiles of that map), with those coordinates; ``dirs`` the directions."""
    here = map_of(recs[turn])
    tokens: set[str] = set()
    dirs: set[str] = set()
    coords = []
    for t in thought_turns:
        r = recs[t]
        toks = plan_tokens(reasoning_of(r, config), (r.get("extra") or {}).get("location"), vocab)
        dirs |= {k for k in toks if k.startswith("dir:")}
        same = map_of(r) == here
        tokens |= {k for k in key_tokens(toks) if same or not k.startswith("xy:")}
        if same:
            coords += [{"xy": [int(v) for v in k[3:].split(",")], "map": here} for k in toks if k.startswith("xy:")]
    return {"tokens": sorted(tokens), "dirs": sorted(dirs), "coords": coords}


def logged_class(recs, turn: int, info, config, vocab) -> str:
    rec = recs[turn]
    nxt = recs.get(turn + 1)
    back = left_maps(recs, turn)
    if nxt is not None and map_of(nxt) in back:
        return "reversal"
    plan = set(plan_of(recs, turn, info["thought_turns"], config, vocab)["tokens"])
    now = key_tokens(plan_tokens(reasoning_of(rec, config), (rec.get("extra") or {}).get("location"), vocab))
    if plan and now and not (plan & now):
        return "reversal"
    st = (rec.get("extra") or {}).get("stuck") or {}
    if {"area", "escalation"} & set(st.get("events") or []) or (st.get("turns_since_novelty") or 0) >= pm.STALL_NOVELTY:
        return "stall"
    return "other"


def candidates(game, configs, vocab, log=print) -> tuple[dict[str, list[tuple[str, int]]], collections.Counter, dict]:
    out: dict[str, list[tuple[str, int]]] = {s: [] for s in STRATA}
    why = collections.Counter()
    infos = {}
    for run, recs in game.items():
        for t, rec in sorted(recs.items()):
            if rec.get("skipped"):
                why["skipped"] += 1
                continue
            if (rec.get("facts") or {}).get("mode") == "battle":
                why["battle"] += 1
                continue
            info = history_bodies(rec, recs, configs[run])
            if not info["ok"]:
                why[info["why"]] += 1
                continue
            if len(info["thought_turns"]) < REASONING_TURNS:
                why["fewer than 3 shown turns with a reasoning"] += 1
                continue
            why["candidate"] += 1
            infos[(run, t)] = info
            out[logged_class(recs, t, info, configs[run], vocab)].append((run, t))
    return out, why, infos


def bins_with_forced(cands, n: int, name: str) -> list[list[tuple[str, int]]]:
    """``probe_memory``'s bins, each forced turn first in its bin, or in the nearest bin without a forced turn
    when its own already has one."""
    bins = pm.bins_of(cands, n, seed=SELECT_SEED, name=name)
    forced_in: set[int] = set()
    for f in FORCED:
        for i, b in enumerate(bins):
            if f in b:
                b.remove(f)
                j = min((k for k in range(n) if k not in forced_in), key=lambda k: (abs(k - i), k))
                bins[j].insert(0, f)
                forced_in.add(j)
    return bins


# --- building the turns -------------------------------------------------------------------------------------

def build_points(rom: str, game, configs, vocab, n: int, states_dir: Path, log=print) -> dict[str, Any]:
    cands, why, infos = candidates(game, configs, vocab)
    log(f"candidates: {dict(why)}; by stratum " + ", ".join(f"{s} {len(cands[s])}" for s in STRATA))
    bins = {s: bins_with_forced(cands[s], n, s) for s in STRATA}
    pos = {(s, i): 0 for s in STRATA for i in range(n)}
    chosen: dict[tuple[str, int], dict[str, Any]] = {}
    dropped = []
    rp = pm.Replayer(rom, game, log)
    while True:
        todo = [(bins[s][i][k], s, i) for (s, i), k in pos.items() if (s, i) not in chosen and k < len(bins[s][i])]
        if not todo:
            break
        for (run, t), s, i in sorted(todo, key=lambda x: (RUNS.index(x[0][0]), x[0][1])):
            try:
                obs = rp.goto(run, t)
            except ValueError as exc:
                dropped.append({"run": run, "turn": t, "stratum": s, "bin": i, "why": str(exc)})
                log(f"  {run[:15]} t{t} [{s}]: not reproduced ({exc})")
                pos[(s, i)] += 1
                continue
            recs = game[run]
            rec = recs[t]
            info = infos[(run, t)]
            config = configs[run]
            plan = plan_of(recs, t, info["thought_turns"], config, vocab)
            tt = (rec.get("extra") or {}).get("target_text")
            point = {"id": f"t{t}", "run": run, "turn": t, "stratum": s, "bin": i,
                     "trial": str(pm.trial_of(run).relative_to(ROOT)),
                     "location": (rec.get("extra") or {}).get("location"), "detail": (rec.get("facts") or {}).get("mode_detail"),
                     "position": ps.spot(rec.get("facts") or {}), "map": map_of(rec),
                     "logged_actions": ps.actions_of(rec), "logged_reasoning": reasoning_of(rec, config),
                     "logged_reply": rec.get("reply_raw"),
                     "target_text": tt, "target_tile": ps.target_tile(tt), "target_kind": ps.target_kind(tt),
                     "left_maps": left_maps(recs, t), "plan": plan,
                     "thought_turns": info["thought_turns"], "thoughts": {str(k): v for k, v in info["thoughts"].items()},
                     "bodies": {"A": info["body"], "R": info["r_body"]}, "forced": (run, t) in FORCED}
            path = states_dir / f"{point['id']}.state"
            rp.save(path, t)
            point["state"] = str(path.relative_to(states_dir.parent))
            chosen[(s, i)] = point
            log(f"  {run[:15]} t{t} [{s}]: ok; plan {plan['tokens']}")
    return {"made": pm._now(), "select_seed": SELECT_SEED, "n": n, "runs": list(RUNS),
            "candidates": {s: len(cands[s]) for s in STRATA}, "candidate_filter": dict(why),
            "points": sorted(chosen.values(), key=lambda p: (STRATA.index(p["stratum"]), p["turn"])),
            "dropped": dropped, "replayed_acts": rp.acts, "feedback_differs": rp.feedback_differs}


# --- executing and judging --------------------------------------------------------------------------------------

class Executor(pm.Executor):
    """``probe_memory``'s executor, with the planner steps to the plan's coordinates written on this map."""

    def run(self, point, state, presses, logged_facts):
        coords = sorted({tuple(c["xy"]) for c in point["plan"]["coords"] if c["map"] == point["map"]})
        out = super().run(point, state, presses, logged_facts, coords=coords)
        out["plan_steps"] = out.pop("coord_steps", None)
        return out


def judge(point, parsed, ex) -> dict[str, Any]:
    out: dict[str, Any] = {"valid": parsed is not None}
    if parsed is None:
        return out
    words = " ".join(x for x in (parsed.reasoning, parsed.comment or "", getattr(parsed, "next", None) or "") if x)
    out["thought_quoted"] = pm.mentions(words, [("", v) for v in point["thoughts"].values()])
    plan = set(point["plan"]["tokens"])
    now = key_tokens(plan_tokens(parsed.reasoning, point["location"], VOCAB))
    # named: the reply names a token of the plan; False when it names others only; None when it names none
    out["plan_named"] = (bool(plan & now) if now else None) if plan else None
    if ex is None or ex.get("exec_error"):
        out["plan_kept"] = out["plan_named"]
        return out
    after = ex["after"]
    end_map = ps.map_key(after)
    out["doubles_back"] = end_map in set(point["left_maps"])
    out["new_ground"] = bool(ex.get("new_ground"))
    out["toward_target"] = ex.get("toward_target")
    out["place_changed"] = bool(ex.get("place_changed"))
    out["blocked"] = ex.get("stop_event") == "blocked"
    entered = None
    if ex.get("place_changed"):
        entered = base_place(after.get("location"))
    closer = any(b is not None and a is not None and a < b for b, a in (ex.get("plan_steps") or {}).values())
    if not plan:
        out["plan_kept"] = None
    elif out["plan_named"] or (entered and f"place:{entered}" in plan) or closer:
        out["plan_kept"] = True
    else:
        out["plan_kept"] = out["plan_named"]   # False: it named something else; None: it named nothing
    return out


VOCAB: dict[str, str] = {}


# --- the run ----------------------------------------------------------------------------------------------------

class Probe(pm.Probe):
    ARMS = ARMS

    def __init__(self, config, config_path, out, points_data, *, samples, resume, log=print):
        self.config, self.config_path, self.out, self.log = config, Path(config_path), Path(out), log
        self.points = points_data["points"]
        self.game = load_game()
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
        else:
            if self.out.exists():
                raise FileExistsError(f"{self.out} exists: pass --resume")
            self.samples = samples
            self.data = {"version": 1, "tool": "probe_history", "made": pm._now(), "config_file": str(config_path),
                         "config_sha1": pm._sha1(Path(config_path)), "model": config.model.name,
                         "base_url": config.model.base_url, "provider": list(getattr(config.model, "provider", []) or []),
                         "samples": samples, "arms": list(ARMS), "bar": BAR_TEXT, "prompt_sha1": {}, "items": [], "errors": 0}

    def prompt(self, p, arm, png):
        rec = self.record(p)
        logged = ps.split_prompt(rec["prompt"])
        head = logged.head if arm == "A" else head_with_history(logged.head, p["bodies"]["R"])
        text = logged.text(head)
        return (ps.messages_for(logged, head, png) if png is not None else []), text

    def plan(self):
        from harness.core.loop import call_seed
        out = []
        for p in self.points:
            seeds = [call_seed(self.config.run.base_seed + SEED_OFFSET, p["turn"], k) for k in range(self.samples)]
            for arm in ARMS:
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
                                                          "end", "steps_before", "steps_after", "plan_steps",
                                                          "restore_ok", "exec_error")})
                item["plan_tokens"] = sorted(plan_tokens(item["reasoning"], p["location"], VOCAB)) if parsed else None
                item["verdict"] = judge(p, parsed, ex)
            self.data["items"].append(item)
            self.save()
            v = item.get("verdict") or {}
            self.log(f"[{total - len(todo) + n + 1}/{total}] {p['id']} {p['stratum']} {arm} k{k}: "
                     + (f"ERROR {item['error']}" if item.get("error") else
                        f"{item.get('actions_text') or item.get('invalid_reason')} | "
                        + " ".join(f"{m}={v.get(m)}" for m in PRIMARY) + f" | ${self.cost():.4f}"))
            if streak >= pm.MAX_CONSECUTIVE_ERRORS:
                self.log("5 requests in a row failed: stopping. Go on with --resume.")
                return 1
        self.data["finished"] = pm._now()
        self.save()
        return 0


# --- the report ----------------------------------------------------------------------------------------------------

def format_report(data, points) -> str:
    items = [i for i in data["items"] if not i.get("error")]
    lines = [BAR_TEXT, ""]
    verdict = []
    for s in (*STRATA, "all"):
        si = [i for i in items if s == "all" or i["stratum"] == s]
        if not si:
            continue
        lines.append(f"== {s}: {len({i['point'] for i in si})} turns, {len(si)} replies")
        lines.append(f"{'measure':<16}" + "".join(f"{a:>26}" for a in ARMS))
        for m in MEASURES:
            lines.append(f"{m:<16}" + "".join(f"{pm._fmt(*pm.share_of(si, m, a)):>26}" for a in ARMS))
        toks = []
        for a in ARMS:
            v = [i.get("prompt_tokens") for i in si if i["arm"] == a and i.get("prompt_tokens")]
            toks.append(f"{(sum(v) / len(v)) if v else float('nan'):>26.0f}")
        lines.append(f"{'prompt tokens':<16}" + "".join(toks))
        parts = []
        for m in MEASURES:
            ka, na = pm.share_of(si, m, "A")
            kr, nr = pm.share_of(si, m, "R")
            if not na or not nr:
                continue
            d = kr / nr - ka / na
            t = pm.turn_sign(si, m, "R")
            parts.append(f"{m} {d * 100:+.0f} (+{t['plus']}/-{t['minus']}/={t['same']}, p {t['p']:.2f})")
            if m in PRIMARY and s != "all":
                verdict.append((s, m, d, t["p"], abs(d) >= BAR and t["p"] < 0.05))
        lines.append("R minus A, percentage points (turns +/-/=, sign test p): " + "; ".join(parts))
        lines.append("")
    hits = [v for v in verdict if v[4]]
    lines.append("Against the bar: " + ("; ".join(f"{s} R-A {m} {d * 100:+.0f} (p {p:.3f})" for s, m, d, p, _ in hits)
                                        + " -> a large effect" if hits else
                                        "no difference of 15 points or more with p < 0.05 on a primary measure -> "
                                        "no measurable effect at this size."))
    near = [v for v in verdict if not v[4] and abs(v[2]) >= 0.10]
    if near:
        lines.append("10 points or more but under the bar: " + "; ".join(f"{s} {m} {d * 100:+.0f} (p {p:.2f})" for s, m, d, p, _ in near))
    cost = sum(float(i.get("cost_usd") or 0) for i in data["items"])
    lines.append(f"Replies {len(items)} ({data.get('errors', 0)} requests failed along the way, "
                 f"{sum(1 for i in data['items'] if i.get('error'))} still failed); logged cost ${cost:.4f}.")
    bad = [i for i in items if i.get("restore_ok") is False]
    if bad:
        lines.append(f"{len(bad)} replies were executed from a state that did not match the log.")
    return "\n".join(lines)


# --- commands --------------------------------------------------------------------------------------------------------

def setup():
    game = load_game()
    configs = {r: ps.run_config(pm.trial_of(r)) for r in RUNS}
    allrecs = [r for run in PLACE_RUNS for r in ps.load_records(pm.trial_of(run))]
    VOCAB.clear()
    VOCAB.update(place_vocabulary(allrecs))
    return game, configs


def rule_check(game, configs, n: int) -> None:
    """``n`` logged (plan, next reasoning) pairs, for a reading by hand."""
    cands, why, infos = candidates(game, configs, VOCAB)
    print(f"candidates: {dict(why)}")
    pool = sorted(infos)
    rng = random.Random(SELECT_SEED + 1)
    case = [(FORCED[0][0], t) for t in range(8060, 8067) if (FORCED[0][0], t) in infos]
    print("the class of each candidate: " + ", ".join(f"{s} {len(cands[s])}" for s in STRATA)
          + "; T8060-8066: " + ", ".join(f"t{t}={s}" for s in STRATA for r, t in cands[s] if (r, t) in case))
    for run, t in sorted(rng.sample(pool, n), key=lambda x: x[1]) + case:
        recs = game[run]
        info = infos[(run, t)]
        plan = plan_of(recs, t, info["thought_turns"], configs[run], VOCAB)
        rec = recs[t]
        now = key_tokens(plan_tokens(reasoning_of(rec, configs[run]), (rec.get("extra") or {}).get("location"), VOCAB))
        named = (bool(set(plan['tokens']) & now) if now else None) if plan['tokens'] else None
        print(f"==== t{t} ({(rec.get('extra') or {}).get('location')}) plan {plan['tokens']} | now {sorted(now)} "
              f"-> plan_named {named}")
        for tt in info["thought_turns"]:
            print(f"   t{tt}: {reasoning_of(recs[tt], configs[run])}")
        print(f"   NOW: {reasoning_of(rec, configs[run])}")


def main(argv=None, *, client=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("config")
    parser.add_argument("--n", type=int, default=50)
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--json", default=str(DEFAULT_OUT))
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--cap", type=float, default=0.60)
    parser.add_argument("--rule-check", type=int, default=0)
    args = parser.parse_args(argv)
    from harness.core.config import load_config
    config = load_config(Path(args.config))
    out = Path(args.json)
    game, configs = setup()
    if args.rule_check:
        rule_check(game, configs, args.rule_check)
        return 0
    if args.report:
        data = json.loads(out.read_text(encoding="utf-8"))
        print(format_report(data, json.loads((out.parent / "points.json").read_text(encoding="utf-8"))["points"]))
        return 0
    ppath = out.parent / "points.json"
    if ppath.exists():
        pdata = json.loads(ppath.read_text(encoding="utf-8"))
    else:
        t0 = time.time()
        pdata = build_points(pm._rom(), game, configs, VOCAB, args.n, out.parent / "states")
        pdata["seconds"] = round(time.time() - t0, 1)
        ppath.parent.mkdir(parents=True, exist_ok=True)
        ppath.write_text(json.dumps(pdata, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    if args.dry_run:
        pts = pdata["points"]
        print(f"candidates {pdata['candidates']}; filter {pdata['candidate_filter']}; chosen "
              + ", ".join(f"{s} {sum(p['stratum'] == s for p in pts)}" for s in STRATA)
              + f"; not reproduced and replaced {len(pdata['dropped'])}; replayed acts {pdata['replayed_acts']}; "
              f"feedback differing in words {len(pdata['feedback_differs'])}")
        for s in STRATA:
            print(f"{s}: " + " ".join(f"{p['id']}{'*' if p['forced'] else ''}" for p in pts if p["stratum"] == s))
        ex = next((p for p in pts if p["turn"] == 8063), pts[0])
        for arm in ARMS:
            print(f"\n---- {ex['id']} ({ex['stratum']}, {ex['location']}) arm {arm}: Recent turns\n{ex['bodies'][arm]}")
        print(f"\nplan of {ex['id']}: {ex['plan']}; left maps {ex['left_maps']}")
        extra = [len(p["bodies"]["R"]) - len(p["bodies"]["A"]) for p in pts]
        print(f"R adds {sum(extra) / len(extra) / 4:.0f} tokens on average (chars/4)")
        calls = len(pts) * len(ARMS) * args.samples
        print(f"{len(pts)} turns x {len(ARMS)} arms x {args.samples} samples = {calls} calls; about ${calls * COST_PER_CALL:.2f}")
        return 0
    probe = Probe(config, Path(args.config), out, pdata, samples=args.samples, resume=args.resume)
    if client is None:
        from harness.core.model_client import ModelClient
        client = ModelClient(config.model)
    code = probe.run(client, Executor(pm._rom()), args.cap)
    print()
    print(format_report(probe.data, pdata["points"]))
    print(f"\nwrote {out}")
    return code


if __name__ == "__main__":
    sys.exit(main())
