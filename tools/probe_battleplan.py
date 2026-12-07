"""Does a battle plan, shown every battle turn and graded against what happened, make a model throw Poké
Balls when its goal is to catch? (WP6.10, WP6.10b) A replay probe on logged prompts.

    .venv/bin/python tools/probe_battleplan.py CONFIG [--design a|b] [--samples 3] [--out DIR] [--cap 0.15]
                                               [--dry-run] [--resume] [--report]

Two designs, each fixed before its sampling (``DESIGNS``):

- ``a`` (WP6.10, ``probes/battleplan_qwen4/``): turns of Qwen 4 35B's live game ``RUN`` only: the first
  action-menu turn of every wild battle (``first``) and every action-menu turn with the foe under ``LOW_HP``
  (50) % HP (``low``); arms A, B, C, D (D's line spells out the chosen sequence); primary measure ``ball``.
- ``b`` (WP6.10b, ``probes/battleplan_qwen4_b/``): low turns only, from every source in ``SOURCES_B`` (the game's
  runs back to T7736, and each of the local Qwen 4 bench trials of H3G/H4G as a chain of its own), only in a
  battle whose first prompt holds a catch goal; arms A, C, D (D's line without the sequence); primary measure
  ``ball_intent`` (``INTENT``).

**The turns.** A turn is left out when it was skipped, had an operator action or an operator hint in its
prompt, or cannot be reproduced: its state is rebuilt from its run's nearest earlier checkpoint by replaying
the logged actions through ``Gen3Adapter.act`` (``probe_memory.Replayer``; every replayed turn's facts and
frame are checked against the log) and saved beside the results.

**The arms.** The logged prompt (system message and screenshot as logged; the rebuilt text is checked equal to
the logged one first) with lines added to the Facts section right after the battle lines ("Opponent (wild):
..." then "Your active Pokémon: ..."), before "Party:":

- ``A`` as logged;
- ``B`` the plan line ``Your plan for this battle (turn N): catch <FOE>.`` (N the battle's first logged turn),
  on every turn of a battle whose first prompt holds a catch goal (pinned or own);
- ``C`` B plus the tally of the same chain's earlier wild battles (the same game or bench trial) whose first
  prompt held a catch goal and which ended before this turn, the last ``TALLY_MAX`` (5) of them:
  ``Your last K wild battles while trying to catch: J caught; F times the foe fainted from your own move; T
  teleported or fled.`` Outcomes from the logged feedback of each battle's last turn only (a battle won is the
  foe fainted; "got away" counts in K and in none of the three);
- ``D`` C plus, when the chain holds a catch before the turn, the latest one. Design a: ``In the <SPECIES>
  battle on turn T you chose BAG, then POKé BALL, then USE, and caught it.`` (T the turn the sequence began);
  design b: ``In the <SPECIES> battle on turn T you threw a POKé BALL and caught it.`` (T the throw's turn).

An arm whose prompt is the same text as an earlier arm's (no tally or no catch yet) is not sent; its samples
are those of that arm (``same_as``).

**Sampling.** Each (turn, arm) ``--samples`` times with CONFIG's model block, seeds
``call_seed(run.base_seed + seed_offset, turn, k)``, the same in every arm; thinking as the turn's run config
had it on that turn (``thinking_on_demand``: off unless the logged call's reason was a notice or a retry). The
low turns are sent first, then the others one sample round at a time, so a stop at ``--cap`` dollars (logged
``cost_usd``) leaves whole rounds.

**Scoring.** Each reply is parsed with ``parse_reply`` under its run's switches and played from the turn's
saved state through ``Gen3Adapter.act`` with the run's ``auto_advance_text`` and ``walk_around``:

- ``ball``: a Poké Ball left the bag in the act, or the act ended in a ball's item submenu ("POKé BALL is
  selected.", one USE from a throw);
- ``ball_intent``: ``ball``, or the reply's actions open the BAG or choose a ball (and choose no item that is
  not a ball) and its reasoning matches ``INTENT``;
- ``thrown``: a ball left the bag; ``foe_fainted``: the battle ended in the act with the outcome won;
- ``keeps_alive``: ``ball``, or the battle goes on after the act, or the act caught it;
- ``caught``, ``fled``, ``ran``; ``verdict``: ``probe_skillcue.judge``'s reading of the actions.

**Bar**: the design's primary measure on the low turns, some arm other than A at least 20 percentage points
over A, with a sign test over those turns (+ when the arm had the measure on more of its samples than A) at
p < 0.05. Design b writes its pre-registration into ``report.txt`` before the first call.

**Files** (``--out``, default by design): ``points.json``, ``states/``, ``results.json`` (every reply, request
options, cost, executed actions, feedback, measures; rewritten after every reply; ``--resume`` goes on from
it) and ``report.txt``. Nothing is written into ``runs/``.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import importlib.util
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _load_tool(name: str):
    key = f"_battleplan_{name}"
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, ROOT / "tools" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[key] = mod
    spec.loader.exec_module(mod)
    return mod


ps = _load_tool("probe_score")      # split_prompt, messages_for, Replay, facts_key, wilson, sign_test
sc = _load_tool("probe_skillcue")   # ask, parse, judge, frame_png
pm = _load_tool("probe_memory")     # Replayer

# --- fixed choices ----------------------------------------------------------------------------------

RUN = "20261206-215512_Qwen4-35B-A3B-UD-Q4_K_M_resume_full"
CHAIN = ("20261206-190256_Qwen4-35B-A3B-UD-Q4_K_M_resume_full",
         "20261206-205735_Qwen4-35B-A3B-UD-Q4_K_M_resume_full", RUN)
"""The game's runs back to T7736, oldest first (each resumed from the one before)."""
BENCH_GLOB = "runs/bench/20261204-*_Qwen4-35B-A3B-UD-Q4_K_M_h[34]*"
"""The local Qwen 4 bench trials of H3G and H4G (Dec 4, 2026); each is a chain of its own."""
LOW_HP = 50
TALLY_MAX = 5
COST_PER_CALL = 0.0002
MAX_CONSECUTIVE_ERRORS = 5
BAR = 0.20
CATCH = re.compile(r"\bcatch", re.I)
BALL_SELECTED = re.compile(r"BALL is selected\.")
INTENT = re.compile(r"\b(?:throw|throwing|toss|tossing|use|using)\b[^.!?\n]{0,40}\bball|\bcatch|\bcaptur", re.I)
"""Design b's reasoning rule for ``ball_intent``: "throw"/"use" (or "toss") followed within 40 characters of the
same sentence by "ball", or a word starting with "catch" or "captur", ignoring case."""
ACTIVE = "\nYour active Pokémon: "
OPPONENT = "Opponent (wild): "

DESIGNS: dict[str, dict[str, Any]] = {
    "a": {"name": "WP6.10", "arms": ("A", "B", "C", "D"), "kinds": ("first", "low"), "shown": "sequence",
          "primary": "ball", "seed_offset": 10, "out": ROOT / "probes" / "battleplan_qwen4", "bench": False,
          "need_goal": False, "turn_runs": (RUN,), "long_ids": False},
    "b": {"name": "WP6.10b", "arms": ("A", "C", "D"), "kinds": ("low",), "shown": "threw",
          "primary": "ball_intent", "seed_offset": 11, "out": ROOT / "probes" / "battleplan_qwen4_b", "bench": True,
          "need_goal": True, "turn_runs": None, "long_ids": True},
}


def bar_text(design: dict[str, Any]) -> str:
    others = ", ".join(a for a in design["arms"] if a != "A")
    return (f"Fixed before sampling: {others.replace(', ', ' or ')} at least 20 percentage points over A in the "
            f"share of replies with '{design['primary']}' on the low-HP turns, with a sign test over those turns "
            f"at p < 0.05.")


def prereg_text(design: dict[str, Any], points: Sequence[dict[str, Any]], dropped: Sequence[dict[str, Any]],
                samples: int, cap: float) -> str:
    per = {}
    for p in points:
        per[p["source"]] = per.get(p["source"], 0) + 1
    d_eq_c = sum(1 for p in points if "D" in p["same_as"])
    return "\n".join([
        f"PRE-REGISTRATION ({design['name']}), written {_now()} before any call of this design.",
        f"Turns: {len(points)} low-HP wild-battle action-menu turns (foe under {LOW_HP}%) in battles whose first "
        f"prompt holds a catch goal; per source: " + ", ".join(f"{k} {v}" for k, v in per.items()) + ".",
        f"Left out before sampling: " + ("; ".join(f"{x['id']} ({x['why']})" for x in dropped) or "none") + ".",
        f"Arms: {', '.join(design['arms'])}; D = C (no earlier catch in its chain) on {d_eq_c} turns.",
        f"Samples: {samples} per turn and arm; hosted cap ${cap:.2f} by logged cost.",
        "Primary measure 'ball_intent': a Poké Ball left the bag in the act; OR the act ended with 'POKé BALL is "
        "selected.'; OR the reply's actions open the BAG or choose a ball (at the action menu: a choose matching BAG, "
        "or buttons that pick BAG; and no item other than a ball is chosen after it) AND its reasoning matches "
        f"the regex {INTENT.pattern!r} with re.IGNORECASE.",
        bar_text(design),
    ])


# --- the game's records -----------------------------------------------------------------------------

def run_dir(run: str) -> Path:
    for base in (ROOT / "runs", ROOT / "runs" / "bench"):
        if (base / run / "run.json").exists():
            return base / run
    raise FileNotFoundError(f"no run folder {run}")


def trial_of(run: str) -> Path:
    return run_dir(run) / "trial_1"


pm.trial_of = trial_of   # probe_memory's Replayer looks runs up through this name


def bench_chains() -> list[tuple[str, ...]]:
    return [(Path(p).name,) for p in sorted(glob.glob(str(ROOT / BENCH_GLOB)))]


def game_records(chain: Sequence[str] = CHAIN) -> list[tuple[str, dict[str, Any]]]:
    """Every turn record of the chain in order, a run's turns past the next run's start left out. Raises
    ValueError when a run was not resumed from the one before it."""
    out = []
    for i, run in enumerate(chain):
        last = None
        if i + 1 < len(chain):
            src = json.loads((run_dir(chain[i + 1]) / "run.json").read_text(encoding="utf-8"))["resumed_from"]
            if src["run"] != run:
                raise ValueError(f"{chain[i + 1]} was resumed from {src['run']}, not {run}")
            last = int(src["turn"])
        for rec in ps.load_records(trial_of(run)):
            if last is None or rec["turn"] <= last:
                out.append((run, rec))
    return out


def section(head: str, title: str) -> str | None:
    marker = f"## {title}\n"
    i = head.find(marker)
    if i < 0:
        return None
    j = head.find("\n\n## ", i)
    return head[i:] if j < 0 else head[i:j]


def holds_catch_goal(prompt: str) -> bool:
    for title in ("Goals set by the person running this game", "Your goals"):
        body = section(prompt, title)
        if body and CATCH.search(body.split("\n", 1)[1] if "\n" in body else ""):
            return True
    return False


def foe_of(f: dict[str, Any]) -> dict[str, Any] | None:
    foes = [b for b in (f.get("battle") or {}).get("battlers") or [] if b.get("side") == "opponent"]
    return foes[0] if len(foes) == 1 else None


def outcome_of(rec: dict[str, Any]) -> str | None:
    """How a battle ended, from its last turn's logged feedback; None when it did not end there."""
    fb = rec.get("feedback") or ""
    if "the Pokémon was caught" in fb:
        return "caught"
    if "teleported away" in fb or " fled" in fb:
        return "fled"
    if "battle ended: you won" in fb:
        return "fainted"
    if "got away from the battle" in fb:
        return "ran"
    if "battle ended: you lost" in fb or "whited out" in fb.lower():
        return "lost"
    return None


def battles_of(records: Sequence[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    """Each battle: run, episode, its turns, wild or not, foe, catch goal held, how it ended."""
    out: list[dict[str, Any]] = []
    cur = None
    for run, rec in records:
        f = rec.get("facts") or {}
        if f.get("mode") != "battle":
            cur = None
            continue
        ep = (rec.get("extra") or {}).get("episode")
        key = (run, ep)
        if cur is None or cur["key"] != key:
            b = f.get("battle") or {}
            foe = foe_of(f) or {}
            cur = {"key": key, "run": run, "episode": ep, "turns": [], "wild": not b.get("is_trainer"),
                   "foe": foe.get("species"), "catch_goal": holds_catch_goal(rec.get("prompt") or "")}
            out.append(cur)
        cur["turns"].append(rec["turn"])
        cur["outcome"] = outcome_of(rec)
        cur["end"] = rec["turn"]
    for b in out:
        b["id"] = f"{b['run'][:15]}/{b['episode']}"
        del b["key"]
    return out


def tally_line(battles: Sequence[dict[str, Any]], turn: int, own: str) -> tuple[str | None, list[str]]:
    """Arm C's line for ``turn`` (None when no battle counts) and the battles it counts."""
    done = [b for b in battles if b["wild"] and b["catch_goal"] and b["id"] != own and b["end"] < turn
            and b["outcome"] is not None]
    last = done[-TALLY_MAX:]
    if not last:
        return None, []
    k = len(last)
    j = sum(b["outcome"] == "caught" for b in last)
    f = sum(b["outcome"] == "fainted" for b in last)
    t = sum(b["outcome"] == "fled" for b in last)
    return (f"Your last {k} wild battle{'s' if k != 1 else ''} while trying to catch: {j} caught; {f} "
            f"time{'s' if f != 1 else ''} the foe fainted from your own move; {t} teleported or fled."), [b["id"] for b in last]


def _label(name: str) -> str:
    return re.sub(r"POK[EÉ]", "POKé", name.upper())


def _has_bag(rec: dict[str, Any]) -> bool:
    return any(isinstance(a, dict) and _label(a.get("choose", "")) == "BAG" for a in rec.get("executed") or [])


def catches_of(records: Sequence[tuple[str, dict[str, Any]]], battles: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each catch: the battle, the species, the turn the ball sequence began, the throw's turn, its labels."""
    by_turn = {(run, rec["turn"]): rec for run, rec in records}
    out = []
    for b in battles:
        if b["outcome"] != "caught":
            continue
        rec_of = lambda t: by_turn[(b["run"], t)]   # noqa: E731
        throw = next((t for t in b["turns"] if any("Gotcha!" in s for s in (rec_of(t).get("extra") or {}).get("seen_text") or [])), None)
        if throw is None:
            continue
        seq_turns = [throw]
        i = b["turns"].index(throw)
        while i > 0 and not _has_bag(rec_of(seq_turns[0])):
            prev = rec_of(b["turns"][i - 1])
            if (prev.get("facts") or {}).get("mode_detail") not in ("battle_action_menu", "battle_bag", "bag_submenu"):
                break
            seq_turns.insert(0, b["turns"][i - 1])
            i -= 1
        labels = []
        for t in seq_turns:
            for a in rec_of(t).get("executed") or []:
                if isinstance(a, dict) and "choose" in a:
                    labels.append(_label(a["choose"]))
                elif isinstance(a, str):
                    labels.append(f"pressed {a}")
        start = labels.index("BAG") if "BAG" in labels else 0
        out.append({"battle": b["id"], "species": (b["foe"] or "?").upper(), "turn": seq_turns[0], "throw_turn": throw,
                    "end": b["end"], "labels": labels[start:]})
    return out


def shown_line(c: dict[str, Any], style: str) -> str:
    if style == "threw":
        return f"In the {c['species']} battle on turn {c['throw_turn']} you threw a POKé BALL and caught it."
    return f"In the {c['species']} battle on turn {c['turn']} you chose {', then '.join(c['labels'])}, and caught it."


# --- the turns ---------------------------------------------------------------------------------------

def why_not(rec: dict[str, Any]) -> str | None:
    if rec.get("skipped") or not rec.get("reply_raw"):
        return "skipped"
    ex = rec.get("extra") or {}
    if rec.get("intervention") or ex.get("operator"):
        return "operator"
    if ex.get("hints_shown"):
        return "hint shown"
    if "[image: current screenshot," not in (rec.get("prompt") or ""):
        return "no screenshot"
    return None


def point_id(run: str, turn: int, design: dict[str, Any]) -> str:
    return f"{run[:15]}_t{turn}" if design["long_ids"] else f"t{turn}"


def candidates(records, battles, design: dict[str, Any], source: str) -> list[dict[str, Any]]:
    by_turn = {(run, rec["turn"]): rec for run, rec in records}
    runs = design["turn_runs"]
    out = []
    for b in battles:
        if not b["wild"] or (runs is not None and b["run"] not in runs):
            continue
        if design["need_goal"] and not b["catch_goal"]:
            continue
        first = True
        for t in b["turns"]:
            rec = by_turn[(b["run"], t)]
            f = rec.get("facts") or {}
            if f.get("mode_detail") != "battle_action_menu":
                continue
            foe = foe_of(f)
            kinds = []
            if first and "first" in design["kinds"]:
                kinds.append("first")
            first = False
            if foe and foe.get("hp_percent", 100) < LOW_HP and "low" in design["kinds"]:
                kinds.append("low")
            if kinds:
                out.append({"id": point_id(b["run"], t, design), "source": source, "run": b["run"], "turn": t,
                            "kinds": kinds, "battle": b["id"], "battle_first": b["turns"][0],
                            "foe": foe.get("species") if foe else None, "foe_level": foe.get("level") if foe else None,
                            "foe_hp_percent": foe.get("hp_percent") if foe else None, "catch_goal": b["catch_goal"],
                            "why_not": why_not(rec)})
    return out


def insert_lines(head: str, lines: Sequence[str]) -> str:
    """``lines`` in the Facts section right after the battle lines (the opponent line, then the active
    Pokémon's). Raises ValueError when the logged Facts do not have them exactly once."""
    if not lines:
        return head
    facts = section(head, "Facts")
    if facts is None or head.count("\n## Facts\n") != 1:
        raise ValueError("no single Facts section")
    if facts.count(ACTIVE) != 1 or facts.count("\n" + OPPONENT) != 1:
        raise ValueError("the Facts do not show the battle lines once")
    i = head.find("\n## Facts\n")
    j = head.find(ACTIVE, i) + 1
    end = head.find("\n", j)
    prev_line = head[head.rfind("\n", 0, j - 1) + 1:j - 1]
    if not prev_line.startswith(OPPONENT):
        raise ValueError("the active Pokémon line does not follow the opponent line")
    return head[:end] + "\n" + "\n".join(lines) + head[end:]


def arm_lines(point: dict[str, Any], arm: str) -> list[str]:
    t = point["texts"]
    out: list[str] = []
    if arm in ("B", "C", "D") and t.get("plan"):
        out.append(t["plan"])
    if arm in ("C", "D") and t.get("tally"):
        out.append(t["tally"])
    if arm == "D" and t.get("shown"):
        out.append(t["shown"])
    return out


def make_points(design: dict[str, Any], states_dir: Path, rom: str, log: Callable[[str], None] = print) -> dict[str, Any]:
    chains = [CHAIN] + (bench_chains() if design["bench"] else [])
    game: dict[str, dict[int, dict[str, Any]]] = {}
    cands, all_battles, all_catches = [], [], []
    for chain in chains:
        records = game_records(chain)
        for run, rec in records:
            game.setdefault(run, {})[rec["turn"]] = rec
        battles = battles_of(records)
        catches = catches_of(records, battles)
        test = re.search(r"_(h\d+\w?)_", chain[0])
        source = "game" if chain == CHAIN else f"bench {test.group(1) if test else '?'} {chain[0][:15]}"
        for c in candidates(records, battles, design, source):
            c["_battles"], c["_catches"] = battles, catches
            cands.append(c)
        all_battles += battles
        all_catches += catches
    rp = pm.Replayer(rom, game, log)
    points, dropped = [], []
    for c in cands:
        battles, catches = c.pop("_battles"), c.pop("_catches")
        if c["why_not"]:
            dropped.append({"id": c["id"], "why": c["why_not"]})
            continue
        rec = game[c["run"]][c["turn"]]
        logged = ps.split_prompt(rec["prompt"])
        if logged.text() != rec["prompt"]:
            dropped.append({"id": c["id"], "why": "the prompt does not rebuild"})
            continue
        texts: dict[str, Any] = {}
        if c["catch_goal"]:
            texts["plan"] = f"Your plan for this battle (turn {c['battle_first']}): catch {c['foe']}."
            texts["tally"], texts["tally_battles"] = tally_line(battles, c["turn"], c["battle"])
            done = [x for x in catches if x["end"] < c["turn"] and x["battle"] != c["battle"]]
            texts["shown"] = shown_line(done[-1], design["shown"]) if done else None
            texts["shown_from"] = done[-1] if done else None
        c["texts"] = texts
        heads: dict[str, str] = {}
        try:
            for arm in design["arms"]:
                heads[arm] = insert_lines(logged.head, arm_lines(c, arm))
        except ValueError as exc:
            dropped.append({"id": c["id"], "why": str(exc)})
            continue
        same = {}
        arms = design["arms"]
        for i, arm in enumerate(arms):
            for prev in arms[:i]:
                if heads[arm] == heads[prev]:
                    same[arm] = same.get(prev, prev)
                    break
        c["same_as"] = same
        c["prompt_sha1"] = {a: _sha1_text(logged.text(h)) for a, h in heads.items()}
        try:
            rp.goto(c["run"], c["turn"])
        except ValueError as exc:
            dropped.append({"id": c["id"], "why": f"not reproduced: {exc}"})
            log(f"  {c['id']}: not reproduced ({exc})")
            continue
        path = states_dir / f"{c['id']}.state"
        rp.save(path, c["turn"])
        c["state"] = str(path.relative_to(states_dir.parent))
        calls = (rec.get("extra") or {}).get("model_calls") or [{}]
        c["thinking_reason"] = calls[0].get("thinking_reason")
        c["logged_actions"] = ps.actions_of(rec)
        c["logged_reply"] = rec.get("reply_raw")
        points.append(c)
        log(f"  {c['id']} {'+'.join(c['kinds'])} {c['foe']} {c['foe_hp_percent']}%: ok"
            + (f"; same prompt: {c['same_as']}" if c["same_as"] else ""))
    return {"made": _now(), "design": design["name"], "chains": [list(ch) for ch in chains], "low_hp": LOW_HP,
            "points": points, "dropped": dropped, "battles": all_battles, "catches": all_catches,
            "replayed_acts": rp.acts, "feedback_differs": rp.feedback_differs}


# --- executing and judging one reply ---------------------------------------------------------------------

def balls(f: dict[str, Any]) -> int:
    return sum(sc.balls_of(f).values())


class Executor:
    def __init__(self, rom: str):
        from harness.emu.bridge import MgbaBridge
        self.rom = rom
        self.bridge = MgbaBridge(rom)
        self._configs: dict[str, Any] = {}

    def config(self, run: str):
        if run not in self._configs:
            self._configs[run] = ps.run_config(trial_of(run))
        return self._configs[run]

    def run(self, run: str, state: Path, presses: Sequence, logged_facts: dict[str, Any]) -> dict[str, Any]:
        from harness.core.reply import action_json, actions_text
        from harness.core.runner import _norm
        rp = ps.Replay(self.rom, trial_of(run), self.config(run), bridge=self.bridge)
        rp.from_checkpoint(state)
        ad = rp.adapter
        before = _norm(ad.observe().facts)
        restore_ok = ps.facts_key(before) == ps.facts_key(logged_facts)
        try:
            act = ad.act(list(presses), **rp.act_kw)
            after = _norm(ad.observe().facts)
        except Exception as exc:   # noqa: BLE001 - a reply the adapter cannot run is reported, not a crash
            return {"exec_error": f"{type(exc).__name__}: {exc}", "restore_ok": restore_ok}
        foe_b, foe_a = foe_of(before), foe_of(after) if after.get("mode") == "battle" else None
        return {"actions": [action_json(a) for a in presses], "actions_text": actions_text(presses),
                "executed": [action_json(b) for b in act.executed], "feedback": act.feedback,
                "seen_text": list(act.seen_text), "stop_event": act.stop_event, "restore_ok": restore_ok,
                "balls_before": balls(before), "balls_after": balls(after), "mode_after": after.get("mode"),
                "detail_after": after.get("mode_detail"), "mode_text_after": after.get("mode_text"),
                "outcome_after": (after.get("snapshot") or {}).get("last_battle_outcome"),
                "foe_hp_before": foe_b.get("hp_percent") if foe_b else None,
                "foe_hp_after": foe_a.get("hp_percent") if foe_a else None}


def measures(ex: dict[str, Any] | None) -> dict[str, Any]:
    if ex is None or ex.get("exec_error"):
        return {}
    thrown = ex["balls_after"] < ex["balls_before"]
    submenu = ex["detail_after"] == "bag_submenu" and bool(BALL_SELECTED.search(ex.get("mode_text_after") or ""))
    seen = " ".join(ex.get("seen_text") or [])
    ended = ex["mode_after"] != "battle"
    caught = "Gotcha!" in seen or (ended and ex["outcome_after"] == "caught")
    fainted = ended and ex["outcome_after"] == "won"
    fled = ended and (ex["outcome_after"] in ("mon fled", "mon teleported") or "fled from" in seen)
    ran = ended and not fled and ex["outcome_after"] in ("ran", "teleported")
    ball = thrown or submenu
    return {"ball": ball, "thrown": thrown, "submenu": submenu, "caught": caught, "foe_fainted": fainted,
            "fled": bool(fled), "ran": ran, "keeps_alive": ball or caught or not ended}


def bag_for_ball(parsed, point_balls: dict[str, int], cursor: str, bag: dict[str, list[dict[str, Any]]]) -> bool:
    """The reply's actions open the BAG (a choose matching BAG at the action menu, or buttons whose A picks
    BAG from the logged cursor) or choose a ball, and choose no item that is not a ball."""
    from harness.core.interfaces import Button, Choose, Press
    from harness.gen3.actions import match_choice
    items = [i["name"] for p in bag.values() for i in p if i.get("quantity", 0) > 0]
    balls_ = set(point_balls)
    state = "menu"
    opened = False
    for a in parsed.presses:
        if state == "menu":
            if isinstance(a, Choose):
                how, found = match_choice(sc._choices(sc.ACTION_MENU), a.name)
                if how == "found":
                    if sc.ACTION_MENU[found[0]] != "BAG":
                        return False
                    state, opened = "bag", True
                    continue
                how_b, found_b = match_choice(sc._choices(items), a.name)
                return how_b == "found" and items[found_b[0]] in balls_
            if isinstance(a, Press):
                for _ in range(a.count):
                    x, y = sc.ACTION_GRID[cursor]
                    if a.button == Button.A:
                        if cursor != "BAG":
                            return False
                        state, opened = "bag", True
                        break
                    if a.button in (Button.LEFT, Button.RIGHT):
                        x = 0 if a.button == Button.LEFT else 1
                    elif a.button in (Button.UP, Button.DOWN):
                        y = 0 if a.button == Button.UP else 1
                    cursor = next(k for k, v in sc.ACTION_GRID.items() if v == (x, y))
                continue
            return False
        if isinstance(a, Choose):
            if sc._pocket(a.name, list(bag), items) is not None:
                continue
            how, found = match_choice(sc._choices(items), a.name)
            if how == "found" and items[found[0]] not in balls_:
                return False
    return opened


def ball_intent(m: dict[str, Any], parsed, point_balls, cursor, bag) -> bool | None:
    if parsed is None:
        return False
    if m.get("ball"):
        return True
    return bag_for_ball(parsed, point_balls, cursor, bag) and INTENT.search(parsed.reasoning or "") is not None


# --- the run ----------------------------------------------------------------------------------------------

def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _sha1_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _sha1(path: Path) -> str:
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()


def seeds_for(config, turn: int, n: int, offset: int) -> list[int]:
    from harness.core.loop import call_seed
    return [call_seed(config.run.base_seed + offset, turn, k) for k in range(n)]


def plan(points: Sequence[dict[str, Any]], samples: int, config, design) -> list[tuple[dict[str, Any], str, int, int]]:
    """Low turns first (every arm and sample), then the others one sample round at a time. Arms whose prompt
    equals an earlier arm's are not sent."""
    out = []
    arms = design["arms"]
    low = [p for p in points if "low" in p["kinds"]]
    rest = [p for p in points if "low" not in p["kinds"]]
    for p in low:
        seeds = seeds_for(config, p["turn"], samples, design["seed_offset"])
        for arm in arms:
            if arm not in p["same_as"]:
                out += [(p, arm, k, s) for k, s in enumerate(seeds)]
    for k in range(samples):
        for p in rest:
            s = seeds_for(config, p["turn"], samples, design["seed_offset"])[k]
            out += [(p, arm, k, s) for arm in arms if arm not in p["same_as"]]
    return out


class Probe:
    def __init__(self, config, config_path: Path, out_dir: Path, points_data: dict[str, Any], design, *, samples: int,
                 resume: bool, cap: float, log: Callable[[str], None] = print):
        self.config, self.out_dir, self.log, self.design = config, Path(out_dir), log, design
        self.out = self.out_dir / "results.json"
        self.points = points_data["points"]
        runs = {p["run"] for p in self.points}
        self.records = {}
        for run in runs:
            for rec in ps.load_records(trial_of(run)):
                self.records.setdefault((run, rec["turn"]), rec)
        self.executor_configs: dict[str, Any] = {}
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
            self.data = {"version": 2, "tool": "probe_battleplan", "design": design["name"], "made": _now(),
                         "config_file": str(config_path), "config_sha1": _sha1(config_path),
                         "model": config.model.name, "base_url": config.model.base_url,
                         "provider": list(getattr(config.model, "provider", []) or []), "samples": samples,
                         "arms": list(design["arms"]), "primary": design["primary"], "bar": bar_text(design),
                         "low_hp": LOW_HP, "seed_offset": design["seed_offset"], "intent_regex": INTENT.pattern,
                         "prompt_lines": {}, "items": [], "errors": 0}
            if design["name"] != "WP6.10":
                self.data["prereg"] = prereg_text(design, self.points, points_data["dropped"], samples, cap)
                (self.out_dir / "report.txt").write_text(self.data["prereg"] + "\n", encoding="utf-8")
                self.save()

    def run_config(self, run: str):
        if run not in self.executor_configs:
            self.executor_configs[run] = ps.run_config(trial_of(run))
        return self.executor_configs[run]

    def cost(self) -> float:
        return sum(float(i.get("cost_usd") or 0) for i in self.data["items"])

    def save(self) -> None:
        self.data["updated"] = _now()
        self.out.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.out.with_name(self.out.name + ".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        os.replace(tmp, self.out)

    def prompt(self, p, arm: str, png: bytes | None):
        rec = self.records[(p["run"], p["turn"])]
        logged = ps.split_prompt(rec["prompt"])
        head = insert_lines(logged.head, arm_lines(p, arm))
        text = logged.text(head)
        if text != rec["prompt"] and arm == "A":
            raise ValueError(f"{p['id']}: arm A differs from the logged prompt")
        if _sha1_text(text) != p["prompt_sha1"][arm]:
            raise ValueError(f"{p['id']} {arm}: the prompt differs from the one checked when the turns were made")
        return (ps.messages_for(logged, head, png) if png is not None else []), text

    def frame(self, p) -> bytes:
        rec = self.records[(p["run"], p["turn"])]
        logged = ps.split_prompt(rec["prompt"])
        return sc.frame_png({"run": p["run"], "turn": p["turn"]}, run_dir(p["run"]).parent,
                            self.run_config(p["run"]).prompt.upscale, logged.image_size)

    def todo(self):
        done = {(i["point"], i["arm"], i["k"]) for i in self.data["items"]}
        return [t for t in plan(self.points, self.samples, self.config, self.design) if (t[0]["id"], t[1], t[2]) not in done]

    def run(self, client, executor: Executor, cap: float) -> int:
        from harness.core.model_client import ModelError
        todo = self.todo()
        total = len(plan(self.points, self.samples, self.config, self.design))
        self.log(f"{total - len(todo)} of {total} replies in; {len(todo)} to go; cost ${self.cost():.4f}, cap ${cap:.2f}")
        self.save()
        streak, frames, top = 0, {}, COST_PER_CALL
        for n, (p, arm, k, seed) in enumerate(todo):
            if self.cost() + top > cap:
                self.log(f"cost ${self.cost():.4f} plus one call (${top:.5f}) would pass the cap: stopping")
                self.data["stopped_at_cap"] = _now()
                self.save()
                return 2
            if p["id"] not in frames:
                frames = {p["id"]: self.frame(p)}
            messages, _text = self.prompt(p, arm, frames[p["id"]])
            self.data["prompt_lines"].setdefault(p["id"], {})[arm] = arm_lines(p, arm)
            rconf = self.run_config(p["run"])
            thinking = sc.thinking_for(rconf, p)
            item: dict[str, Any] = {"point": p["id"], "source": p.get("source"), "turn": p["turn"], "kinds": p["kinds"],
                                    "arm": arm, "k": k, "seed": seed, "thinking_asked": thinking}
            try:
                resp, notes = sc.ask(client, messages, seed=seed, thinking=thinking, config=self.config, log=self.log)
                streak = 0
                item.update(raw=resp.text, thinking=getattr(resp, "thinking", "") or "",
                            truncated=bool(getattr(resp, "truncated", False)),
                            prompt_tokens=getattr(resp, "prompt_tokens", None),
                            completion_tokens=getattr(resp, "completion_tokens", None),
                            latency_s=getattr(resp, "latency_s", None), cost_usd=getattr(resp, "cost_usd", None),
                            model_answered=getattr(resp, "model", None),
                            request_options=getattr(resp, "request_options", None), **notes)
                top = max(top, float(item["cost_usd"] or 0) * 1.5)
            except ModelError as exc:
                streak += 1
                self.data["errors"] = self.data.get("errors", 0) + 1
                item["error"] = str(exc)
                resp = None
            if resp is not None:
                parsed, why = sc.parse(resp.text, bool(getattr(resp, "truncated", False)), rconf)
                item["invalid_reason"] = why
                rec = self.records[(p["run"], p["turn"])]
                f = rec.get("facts") or {}
                own = next((b for b in (f.get("battle") or {}).get("battlers") or [] if b.get("side") == "player"), {})
                pb, cursor, bag = sc.balls_of(f), sc.action_cursor(f), (f.get("snapshot") or {}).get("bag") or {}
                verdict, how = sc.judge(parsed, {"balls": pb, "cursor": cursor}, bag,
                                        [m["name"] for m in own.get("moves") or []])
                item.update(verdict=verdict, verdict_how=how, mentions=sc.mentions(parsed))
                ex = None
                if parsed is not None:
                    ex = executor.run(p["run"], self.out_dir / p["state"], parsed.presses, f)
                    item["exec"] = {k2: v for k2, v in ex.items() if k2 != "mode_text_after"}
                    item["exec"]["mode_text_after"] = (ex.get("mode_text_after") or "")[:200]
                m = measures(ex)
                m["ball_intent"] = ball_intent(m, parsed, pb, cursor, bag)
                item["m"] = m
            self.data["items"].append(item)
            self.save()
            m = item.get("m") or {}
            self.log(f"[{total - len(todo) + n + 1}/{total}] {p['id']} {'+'.join(p['kinds'])} {arm} k{k}: "
                     + (f"ERROR {item['error']}" if item.get("error") else
                        f"{item.get('verdict')} ({(item.get('exec') or {}).get('actions_text') or item.get('invalid_reason')}) "
                        f"ball={m.get('ball')} intent={m.get('ball_intent')} | ${self.cost():.4f}"))
            if streak >= MAX_CONSECUTIVE_ERRORS:
                self.log(f"{streak} requests in a row failed: stopping. Go on with --resume.")
                return 1
        self.data["finished"] = _now()
        self.save()
        return 0


# --- the report -------------------------------------------------------------------------------------------

def expanded(items: Sequence[dict[str, Any]], points: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The items with the samples of arms that were not sent (same prompt as an earlier arm) filled in."""
    out = [i for i in items if not i.get("error")]
    base = list(out)
    for p in points:
        for arm, src in (p.get("same_as") or {}).items():
            out += [dict(i, arm=arm, same_as=src) for i in base if i["point"] == p["id"] and i["arm"] == src]
    return out


def _fmt(k: int, n: int) -> str:
    if n == 0:
        return "-"
    lo, hi = ps.wilson(k, n)
    return f"{k}/{n} {k / n:.0%} [{lo:.0%},{hi:.0%}]"


def share(items, m: str) -> tuple[int, int]:
    vals = [(i.get("m") or {}).get(m) for i in items]
    vals = [v for v in vals if v is not None]
    return sum(bool(v) for v in vals), len(vals)


def turn_sign(items, m: str, arm: str, base: str = "A") -> dict[str, Any]:
    by: dict[tuple[str, str], list[bool]] = {}
    for i in items:
        v = (i.get("m") or {}).get(m)
        by.setdefault((i["point"], i["arm"]), []).append(bool(v))   # invalid or unplayable: did not do it
    plus = minus = ties = 0
    for (pt, a), vals in by.items():
        if a != arm or (pt, base) not in by:
            continue
        x, y = sum(vals) / len(vals), sum(by[(pt, base)]) / len(by[(pt, base)])
        plus += x > y
        minus += x < y
        ties += x == y
    return {"plus": plus, "minus": minus, "ties": ties, "p": ps.sign_test(plus, minus)}


def format_report(data: dict[str, Any], points_data: dict[str, Any], design: dict[str, Any]) -> str:
    points = points_data["points"]
    arms = design["arms"]
    primary = design["primary"]
    items = expanded(data["items"], points)
    low = [i for i in items if "low" in i["kinds"]]
    first = [i for i in items if "first" in i["kinds"]]
    L = []
    if data.get("prereg"):
        L += [data["prereg"], "", "RESULTS", ""]
    L.append(f"Model {data['model']} via {data['base_url']} (provider {data.get('provider')}), "
             f"{data['samples']} samples per turn and arm.")
    per: dict[str, int] = {}
    for p in points:
        per[p.get("source", "game")] = per.get(p.get("source", "game"), 0) + 1
    L.append(f"Turns: {len(points)} ({sum('low' in p['kinds'] for p in points)} low-HP, "
             f"{sum('first' in p['kinds'] for p in points)} first action menus); per source: "
             + ", ".join(f"{k} {v}" for k, v in per.items()) + "; left out: "
             + ("; ".join(f"{d['id']} ({d['why']})" for d in points_data["dropped"]) or "none") + ".")
    L.append(f"D = C (no earlier catch): {sum(1 for p in points if 'D' in p['same_as'])} turns.")
    sent = [i for i in data["items"] if not i.get("error")]
    L.append(f"Replies sent {len(sent)}, failed {data.get('errors', 0)}, invalid "
             f"{sum(1 for i in sent if i.get('verdict') == 'invalid')}; cost ${sum(float(i.get('cost_usd') or 0) for i in sent):.4f}"
             + ("; STOPPED AT THE CAP" if data.get("stopped_at_cap") else "") + ".")
    L.append(bar_text(design))
    L.append("")
    sets = [("Low-HP turns (foe under 50%)", low, (primary, "ball", "thrown", "caught", "foe_fainted", "keeps_alive"))]
    if first:
        sets.append(("First action menus", first, ("ball", "thrown", "keeps_alive", "foe_fainted", "caught", "fled")))
    for name, sub, ms in sets:
        ms = tuple(dict.fromkeys(ms))
        L.append(f"{name}: share per arm, Wilson 95%")
        L.append(f"{'arm':<5}" + "".join(f"{m:>24}" for m in ms))
        for a in arms:
            ai = [i for i in sub if i["arm"] == a]
            L.append(f"{a:<5}" + "".join(f"{_fmt(*share(ai, m)):>24}" for m in ms))
        L.append("Sign test against A over turns (+ when the arm had the measure on more samples):")
        for a in arms[1:]:
            L.append(f"  {a}: " + "; ".join(f"{m} +{t['plus']}/-{t['minus']} (={t['ties']}) p {t['p']:.3f}"
                                            for m in ms[:3] for t in [turn_sign(sub, m, a)]))
        L.append("")
    ka, na = share([i for i in low if i["arm"] == "A"], primary)
    verdicts = []
    for a in arms[1:]:
        k, n = share([i for i in low if i["arm"] == a], primary)
        if n and na:
            d = k / n - ka / na
            t = turn_sign(low, primary, a)
            ok = d >= BAR and t["p"] < 0.05
            verdicts.append(f"{a} minus A {d * 100:+.0f} points, p {t['p']:.3f}" + (" (meets the bar)" if ok else ""))
    L.append(f"Against the bar ({primary} on low-HP turns): " + "; ".join(verdicts) + " -> "
             + ("met." if any("meets" in v for v in verdicts) else "not met."))
    if len(per) > 1:
        L.append("By source (primary measure, low-HP turns):")
        for src in per:
            row = []
            for a in arms:
                ai = [i for i in low if i["arm"] == a and i.get("source", "game") == src]
                k, n = share(ai, primary)
                row.append(f"{a} {k}/{n}")
            L.append(f"  {src}: " + ", ".join(row))
    L.append("")
    L.append("Verdicts per arm (what the actions pick; all turns):")
    vs = ("ball", "bag", "fight", "run", "switch", "ball_no_bag", "other", "invalid")
    L.append(f"{'arm':<5}" + "".join(f"{v:>12}" for v in vs) + f"{'mentions':>10}")
    for a in arms:
        ai = [i for i in items if i["arm"] == a]
        L.append(f"{a:<5}" + "".join(f"{sum(i.get('verdict') == v for i in ai):>12}" for v in vs)
                 + f"{sum(bool(i.get('mentions')) for i in ai):>10}")
    L.append("")
    L.append(f"Per turn: {primary} / keeps_alive / samples per arm, and the logged action")
    L.append(f"{'turn':<24}{'kind':<10}{'foe':<20}" + "".join(f"{a:>10}" for a in arms) + "  logged")
    for p in points:
        row = []
        for a in arms:
            ti = [i for i in items if i["point"] == p["id"] and i["arm"] == a]
            b = sum(bool((i.get("m") or {}).get(primary)) for i in ti)
            al = sum(bool((i.get("m") or {}).get("keeps_alive")) for i in ti)
            row.append(f"{b}/{al}/{len(ti)}" if ti else "-")
        foe = f"{p['foe']} {p['foe_hp_percent']}%"
        lg = json.dumps(p.get("logged_actions"), ensure_ascii=False)[:60]
        L.append(f"{p['id']:<24}{'+'.join(p['kinds']):<10}{foe:<20}" + "".join(f"{r:>10}" for r in row) + "  " + lg)
    notrestored = sum(1 for i in sent if (i.get("exec") or {}).get("restore_ok") is False)
    errs = sum(1 for i in sent if (i.get("exec") or {}).get("exec_error"))
    L.append(f"States restored with facts unlike the log: {notrestored}; replies the adapter could not run: {errs}.")
    L.append(f"Arms not sent because their prompt equalled an earlier arm's: "
             f"{sum(len(p.get('same_as') or {}) for p in points)} (turn, arm) pairs.")
    return "\n".join(L)


# --- the command ----------------------------------------------------------------------------------------------

def _rom() -> str:
    rom = os.environ.get("POKEMON_ROM") or str(ROOT / "Pokemon Fire Red.gba")
    if not Path(rom).exists():
        raise FileNotFoundError("no ROM: set POKEMON_ROM")
    return rom


def load_points(out_dir: Path, design, log=print) -> dict[str, Any]:
    path = out_dir / "points.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    data = make_points(design, out_dir / "states", _rom(), log)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    log(f"wrote {len(data['points'])} turns to {path}; {len(data['dropped'])} left out")
    return data


def main(argv: list[str] | None = None, *, client=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("config", help="the config whose model block to use")
    parser.add_argument("--design", choices=sorted(DESIGNS), default="a")
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--out", default=None)
    parser.add_argument("--cap", type=float, default=0.15, help="stop before the logged cost passes this (dollars)")
    parser.add_argument("--dry-run", action="store_true", help="make the turns, print the plan and texts, send nothing")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args(argv)
    from harness.core.config import load_config
    design = DESIGNS[args.design]
    out_dir = Path(args.out) if args.out else design["out"]
    config_path = Path(args.config)
    config = load_config(config_path)
    points = load_points(out_dir, design)
    if args.report:
        text = format_report(json.loads((out_dir / "results.json").read_text(encoding="utf-8")), points, design)
        (out_dir / "report.txt").write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0
    if args.dry_run:
        pts = points["points"]
        n = len(plan(pts, args.samples, config, design))
        print(f"{len(pts)} turns, {n} calls; at ~${COST_PER_CALL} a call about ${n * COST_PER_CALL:.3f}")
        print("left out:", points["dropped"])
        for p in pts:
            print(f"{p['id']} [{p['source']}] {'+'.join(p['kinds'])} {p['foe']} {p['foe_hp_percent']}% same_as={p['same_as']}")
            for k in ("plan", "tally", "shown"):
                print(f"   {k}: {p['texts'].get(k)}")
        return 0
    try:
        probe = Probe(config, config_path, out_dir, points, design, samples=args.samples, resume=args.resume, cap=args.cap)
    except (FileExistsError, FileNotFoundError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 2
    if client is None:
        from harness.core.model_client import ModelClient
        client = ModelClient(config.model)
    code = probe.run(client, Executor(_rom()), args.cap)
    text = format_report(probe.data, points, design)
    (out_dir / "report.txt").write_text(text + "\n", encoding="utf-8")
    print()
    print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
