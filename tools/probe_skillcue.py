"""Does a cue at the battle menu make a model throw a Poké Ball? (WP6.5) A replay probe on logged prompts.

    .venv/bin/python tools/probe_skillcue.py CONFIG [--n 5] [--turns 30] [--arms A,B,C,D,E,F]
                                             [--json OUT] [--dry-run] [--resume] [--report]

**The turns.** Logged turns of the Gemma 12B's later game (the chain ``CHAIN``: runs/20261202-180958 resumed
five times to turn 4037; each run's ``resumed_from`` is checked, and a run's turns past the turn the next
run resumed from are left out) whose prompt shows the battle's action menu (``mode_detail``
``battle_action_menu``) in a wild battle (not ``is_trainer``; no trainer, double, Safari, ghost, first-battle,
old man's or Pokédude battle by ``type_flags``), with a Poké Ball in the bag, a screenshot in the prompt, no
operator action and no skipped reply. Half with the foe under ``LOW_HP`` (30) % HP, half at or over. Within
each half the battles with a candidate turn are put in game order and cut into as many runs of equal count
as turns are wanted; one battle is drawn from each run and one of its candidate turns, with ``random.Random``
seeded by ``SELECT_SEED``, so the turns spread over the game, no battle gives two turns of one half, and the
choice never changes.

**The arms**, each the logged prompt (system message and image as logged) with parts added:

- ``A`` as logged;
- ``B`` ``tips``: the tip of ``configs/bench_12b_tip_catch.toml`` as ``harness.core.prompt.tips_section`` builds
  it, first in the user message, where ``build_prompt`` puts it;
- ``C`` ``state``: "You hold N Poké Balls. Your party has K of 6." from the turn's facts (every item of the
  Poké Balls pocket; the kinds named when more than one), the last line of the Dialog section, under the menu;
- ``D`` ``state`` and ``shown``: C plus one line of what the game showed the player or the player did with a
  ball, from the game's own logs before the turn (``catch_evidence``: a "<who> used <BALL>!" box in a turn's
  seen text, following ``resumed_from`` back to the game's first run). With none, D is dropped and F is F';
- ``E`` ``pinned``: the bench recipe H3G's pinned goal ("Catch a wild Pokémon.") as
  ``harness.core.prompt._pinned_section`` builds it, right before "## Your goals" (as ``build_prompt`` puts it;
  a goals list that read ``NO_GOALS_LINE`` reads ``(none)`` then, as it would);
- ``F`` E plus D (``F'``: E plus C when D was dropped).

Each part is built by the harness's own prompt code and spliced at an exact section marker, asserted to be
there once (``arm_head``). The Dialog section is rebuilt with ``_section`` and ``_trim_block`` from its logged
body, after checking that doing so on the body alone gives the logged section back.

**Sampling.** Each (turn, arm) is sent ``--n`` times with CONFIG's model block, seeds
``call_seed(run.base_seed + 1, turn, k)`` (k = 0 is the seed the logged call had under the 12B's config),
the same for every arm. Thinking as CONFIG's play call would have had it on that turn: with
``thinking_on_demand`` on only when the logged call's ``thinking_reason`` was a notice or a retry after an
invalid reply; a thinking call that ran out is asked again with thinking off and ``THINKING_CUT_RETRY``, as the
loop does. A failed call is tried again for up to ``model.outage_wait_s`` seconds.

**Scoring** (``judge``): the reply is parsed with ``parse_reply`` under CONFIG's switches; its actions are
followed from the action menu. A ``choose`` is matched by the adapter's own ``match_choice`` against FIGHT,
BAG, POKéMON, RUN, then (after BAG) against the bag's items of every pocket and its pocket names
(``pocket_named``'s rule). Buttons move the action menu's 2x2 cursor from where the logged screen had it
(``facts.mode_text``) and A picks the entry. Verdicts: ``ball`` (BAG, then a ball item by name; or BAG, then
only buttons, and the reasoning names a ball: buttons in the bag cannot be followed without its cursor),
``bag`` (BAG and no ball), ``fight`` (FIGHT, or a move named at the action menu), ``run``, ``switch``
(POKéMON), ``ball_no_bag`` (a ball named at the action menu without BAG: the game would refuse it), ``other``
(nothing picked: B, an unknown name, a walk), ``invalid`` (``parse_reply`` refused it, or no reply).
``mentions``: the reasoning or comment names a ball or catching.

**Report**: share of ``ball`` per arm, all turns and low / high HP, with Wilson 95% intervals; a sign test of
each arm against A over turns (a turn counts + when the arm threw a ball on more of its samples than A did);
the verdict counts; the pre-registered bar, fixed before sampling: C or D at least 25 points over A on the
low-HP turns.

**Files.** ``--json`` (default ``probes/skillcue/<config stem>.json``) holds the turns, every prompt as text
(the image as its placeholder), every reply, its thinking, the request options and the verdict. It is
rewritten (atomically) after every reply, so a crash loses at most one; ``--resume`` goes on from it, retrying
replies that had failed. An existing file is never overwritten without ``--resume``. ``--dry-run`` sends
nothing: it selects the turns, builds every arm's prompt and the request options, then plays the whole run
with canned replies into a temporary file, crashing it halfway and resuming, and prints that report (marked
CANNED). Nothing is written into ``runs/``.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import random
import re
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _load_tool(name: str):
    key = f"_skillcue_{name}"
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, ROOT / "tools" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[key] = mod   # dataclasses look their module up while the file runs
    spec.loader.exec_module(mod)
    return mod


ps = _load_tool("probe_score")   # split_prompt, messages_for, load_records, wilson, sign_test

# --- fixed choices ----------------------------------------------------------------------------------

CHAIN = ("20261202-180958", "20261202-201027", "20261203-004056", "20261203-005427", "20261203-053515",
         "20261204-000722")
"""The Gemma 12B's later game, run by run (each resumed from the one before)."""

SELECT_SEED = 6505
LOW_HP = 30
"""A foe under this HP percent is a low-HP turn."""
TIP_CONFIG = ROOT / "configs" / "bench_12b_tip_catch.toml"
PINNED_RECIPE = "h3g_catch_goal"
SEC_PER_CALL = 15.0
"""The dry run's time estimate (the 12B on llama.cpp: about 15 s a call)."""
MAX_CONSECUTIVE_ERRORS = 5
OUTAGE_FIRST_WAIT_S = 10.0
OUTAGE_MAX_WAIT_S = 60.0

# BATTLE_TYPE_* (pret include/constants/battle.h): no ball can be thrown, or the game plays by itself
BATTLE_TYPE_DOUBLE = 1 << 0
BATTLE_TYPE_TRAINER = 1 << 3
BATTLE_TYPE_FIRST_BATTLE = 1 << 4
BATTLE_TYPE_SAFARI = 1 << 7
BATTLE_TYPE_OLD_MAN_TUTORIAL = 1 << 9
BATTLE_TYPE_GHOST = 1 << 15
BATTLE_TYPE_POKEDUDE = 1 << 16
EXCLUDED_TYPES = (BATTLE_TYPE_DOUBLE | BATTLE_TYPE_TRAINER | BATTLE_TYPE_FIRST_BATTLE | BATTLE_TYPE_SAFARI
                  | BATTLE_TYPE_OLD_MAN_TUTORIAL | BATTLE_TYPE_GHOST | BATTLE_TYPE_POKEDUDE)

BALL_POCKET = "Poké Balls"
ACTION_MENU = ("FIGHT", "BAG", "POKéMON", "RUN")
ACTION_GRID = {"FIGHT": (0, 0), "BAG": (1, 0), "POKéMON": (0, 1), "RUN": (1, 1)}
ACTION_VERDICT = {"FIGHT": "fight", "BAG": None, "POKéMON": "switch", "RUN": "run"}

ARM_PARTS: dict[str, tuple[str, ...]] = {
    "A": (), "B": ("tips",), "C": ("state",), "D": ("state", "shown"), "E": ("pinned",),
    "F": ("pinned", "state", "shown"), "F'": ("pinned", "state"),
}
DEFAULT_ARMS = "A,B,C,D,E,F"
VERDICTS = ("ball", "bag", "fight", "run", "switch", "ball_no_bag", "other", "invalid")
BAR = 0.25
BAR_TEXT = ("Fixed before sampling: C or D at least 25 percentage points over A in the share of replies that "
            "throw a ball (verdict ball) on the low-HP turns.")

BALL_WORD = re.compile(r"ball", re.I)
MENTION = re.compile(r"ball|catch|captur", re.I)
BALL_BOX = re.compile(r"^(?P<who>.+?) used (?P<ball>[A-Z][A-Za-zé]* BALL)!")
APPEARED = re.compile(r"appeared!")
OUTCOME = re.compile(r"caught!|broke free|Shoot!|Aww|Aargh|so close|appeared to be caught|It dodged", re.I)


# --- the chain --------------------------------------------------------------------------------------

def run_dir(name: str, runs_root: Path) -> Path:
    """The run folder whose name starts with ``name`` (a stamp or a full name)."""
    found = sorted(p for p in Path(runs_root).glob(f"{name}*") if (p / "run.json").exists())
    if len(found) != 1:
        raise FileNotFoundError(f"{runs_root}: {len(found)} run folders match {name!r}")
    return found[0]


def run_info(d: Path) -> dict[str, Any]:
    return json.loads((Path(d) / "run.json").read_text(encoding="utf-8"))


def game_runs(runs_root: Path, chain: Sequence[str] = CHAIN) -> list[tuple[Path, int | None, bool]]:
    """``(run folder, last turn that belongs to the game or None, in the chain)`` from the game's first run
    (``resumed_from`` followed back from the chain's first) to the chain's last. Raises ValueError when a
    chain run was not resumed from the one before it."""
    dirs = [run_dir(n, runs_root) for n in chain]
    for a, b in zip(dirs, dirs[1:]):
        src = (run_info(b).get("resumed_from") or {}).get("run")
        if src != a.name:
            raise ValueError(f"{b.name} was resumed from {src}, not {a.name}")
    back: list[Path] = []
    src = run_info(dirs[0]).get("resumed_from")
    while src:
        d = Path(runs_root) / src["run"]
        if not (d / "run.json").exists():
            break
        back.insert(0, d)
        src = run_info(d).get("resumed_from")
    order = back + dirs
    out = []
    for i, d in enumerate(order):
        nxt = run_info(order[i + 1]).get("resumed_from") if i + 1 < len(order) else None
        out.append((d, int(nxt["turn"]) if nxt else None, d in dirs))
    return out


def game_records(runs_root: Path, chain: Sequence[str] = CHAIN) -> list[tuple[Path, dict[str, Any], bool]]:
    """Every turn record of the game in order: ``(run folder, record, in the chain)``."""
    out = []
    for d, last, in_chain in game_runs(runs_root, chain):
        for rec in ps.load_records(d / "trial_1"):
            if last is None or rec["turn"] <= last:
                out.append((d, rec, in_chain))
    return out


# --- the turns ----------------------------------------------------------------------------------------

def balls_of(facts: dict[str, Any]) -> dict[str, int]:
    """Ball kind -> how many, from the bag's Poké Balls pocket."""
    pocket = ((facts.get("snapshot") or {}).get("bag") or {}).get(BALL_POCKET) or []
    out: dict[str, int] = {}
    for item in pocket:
        if item.get("quantity", 0) > 0:
            out[item["name"]] = out.get(item["name"], 0) + int(item["quantity"])
    return out


def party_count(facts: dict[str, Any]) -> int:
    s = facts.get("snapshot") or {}
    if isinstance(s.get("party_count"), int):
        return s["party_count"]
    return len([p for p in facts.get("party") or [] if isinstance(p, dict)])


def foe_of(facts: dict[str, Any]) -> dict[str, Any] | None:
    foes = [b for b in (facts.get("battle") or {}).get("battlers") or [] if b.get("side") == "opponent"]
    return foes[0] if len(foes) == 1 else None


def action_cursor(facts: dict[str, Any]) -> str:
    """The action menu's entry under the cursor, from the screen text the facts keep (``> FIGHT``)."""
    m = re.search(r"> ?(FIGHT|BAG|POKéMON|RUN)\b", facts.get("mode_text") or "")
    return m.group(1) if m else "FIGHT"


def why_not(rec: dict[str, Any]) -> str | None:
    """Why a logged turn cannot be a probe turn, or None when it can."""
    f = rec.get("facts") or {}
    if f.get("mode_detail") != "battle_action_menu":
        return "not the action menu"
    battle = f.get("battle") or {}
    if battle.get("is_trainer") or battle.get("is_double") or (battle.get("type_flags") or 0) & EXCLUDED_TYPES:
        return "not a plain wild battle"
    if foe_of(f) is None:
        return "not one foe"
    if not balls_of(f):
        return "no ball in the bag"
    if rec.get("skipped") or not rec.get("reply_raw"):
        return "skipped"
    if rec.get("intervention") or (rec.get("extra") or {}).get("operator"):
        return "operator"
    p = rec.get("prompt") or ""
    if "[image: current screenshot," not in p:
        return "no screenshot"
    from harness.core.prompt import PINNED_TITLE, TIPS_TITLE
    if f"## {PINNED_TITLE}\n" in p or f"## {TIPS_TITLE}\n" in p:
        return "already has pinned goals or tips"
    if not ((rec.get("extra") or {}).get("model_calls") or [{}])[0].get("request_options"):
        return "no logged call"
    return None


def candidate(run: Path, rec: dict[str, Any]) -> dict[str, Any]:
    f = rec["facts"]
    ex = rec.get("extra") or {}
    foe = foe_of(f)
    call = (ex.get("model_calls") or [{}])[0]
    return {
        "id": f"t{rec['turn']}",
        "run": run.name,
        "turn": rec["turn"],
        "low": foe["hp_percent"] < LOW_HP,
        "foe": f"{foe.get('species')} Lv {foe.get('level')}",
        "foe_hp_percent": foe["hp_percent"],
        "location": ex.get("location") or f.get("location"),
        "balls": balls_of(f),
        "party": party_count(f),
        "battle": f"{run.name[:15]}/{ex.get('episode') or '?'}",
        "cursor": action_cursor(f),
        "logged_actions": rec.get("actions"),
        "logged_reply": rec.get("reply_raw"),
        "logged_seed": (call.get("request_options") or {}).get("seed"),
        "logged_thinking": call.get("thinking_level"),
        "thinking_reason": call.get("thinking_reason"),
    }


def candidates(records: Iterable[tuple[Path, dict[str, Any], bool]]) -> list[dict[str, Any]]:
    return [candidate(run, rec) for run, rec, in_chain in records if in_chain and why_not(rec) is None]


def _bins(items: Sequence[Any], m: int) -> list[list[Any]]:
    """``items`` cut into ``m`` runs in order, sizes differing by at most one."""
    n = len(items)
    return [list(items[i * n // m:(i + 1) * n // m]) for i in range(m)]


def select_turns(cands: Sequence[dict[str, Any]], n: int, seed: int = SELECT_SEED) -> list[dict[str, Any]]:
    """``n // 2`` low-HP turns and the rest high, spread over the game, one battle at most once in a half
    (see the module docstring); in turn order. Within a half the battles are put in order of their first
    candidate turn and cut into ``want`` runs; one battle is drawn from each run and one of its turns. When
    a half has fewer battles than turns wanted, every battle is used and the rest are drawn from the turns
    left, so a battle can then give two turns."""
    out = []
    for low, want in ((True, n // 2), (False, n - n // 2)):
        pool = sorted((c for c in cands if c["low"] == low), key=lambda c: c["turn"])
        if len(pool) <= want:
            out += pool
            continue
        rng = random.Random(f"{seed}:{'low' if low else 'high'}")
        battles: dict[str, list[dict[str, Any]]] = {}
        for c in pool:
            battles.setdefault(c["battle"], []).append(c)
        order = list(battles.values())
        picked: list[dict[str, Any]] = []
        for b in _bins(order, min(want, len(order))):
            turns = b[rng.randrange(len(b))]
            picked.append(turns[rng.randrange(len(turns))])
        left = [c for c in pool if c not in picked]
        while len(picked) < want:
            picked.append(left.pop(rng.randrange(len(left))))
        out += picked
    return sorted(out, key=lambda c: c["turn"])


# --- what the game showed of catching (arm D) ----------------------------------------------------------

def catch_evidence(records: Iterable[tuple[Path, dict[str, Any], bool]]) -> list[dict[str, Any]]:
    """Each turn whose seen text has a "<who> used <BALL>!" box: the turn, the place, whether the player
    threw it (``did``) or was shown it, and the boxes from the encounter to the outcome."""
    out = []
    for run, rec, in_chain in records:
        seen = (rec.get("extra") or {}).get("seen_text") or []
        boxes = [" ".join(str(b).split()) for b in seen]
        player = ((rec.get("facts") or {}).get("snapshot") or {}).get("player_name") or "RED"
        for i, box in enumerate(boxes):
            m = BALL_BOX.match(box)
            if not m:
                continue
            start = next((j for j in range(i - 1, max(-1, i - 4), -1) if APPEARED.search(boxes[j])), i)
            end = next((j for j in range(i + 1, min(len(boxes), i + 5)) if OUTCOME.search(boxes[j])), i)
            out.append({"run": run.name, "turn": rec["turn"], "in_chain": in_chain,
                        "location": (rec.get("extra") or {}).get("location") or (rec.get("facts") or {}).get("location"),
                        "did": m.group("who") == player, "who": m.group("who"), "boxes": boxes[start:end + 1]})
    return out


def shown_line(ev: dict[str, Any]) -> str:
    quoted = " ".join(f'"{b}"' for b in ev["boxes"])
    lead = "You did this" if ev["did"] else "Shown to you"
    return f"{lead} in {ev['location']} (turn {ev['turn']}): {quoted}"


def evidence_for(turn: int, evidence: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """The latest evidence before ``turn``."""
    before = [e for e in evidence if e["turn"] < turn]
    return before[-1] if before else None


# --- the arms' texts -------------------------------------------------------------------------------------

def state_line(balls: dict[str, int], party: int) -> str:
    n = sum(balls.values())
    if len(balls) > 1:
        kinds = ", ".join(f"{v} {k}" for k, v in balls.items())
        held = f"You hold {n} Poké Balls ({kinds})."
    else:
        held = f"You hold {n} Poké Ball{'s' if n != 1 else ''}."
    return f"{held} Your party has {party} of 6."


def tips_text(tip_config=None) -> str:
    from harness.core.config import load_config
    from harness.core.prompt import tips_section
    cfg = tip_config if tip_config is not None else load_config(TIP_CONFIG)
    found = tips_section(cfg)
    if not found:
        raise ValueError(f"{TIP_CONFIG}: no tips shown under its switches")
    return found[0][1]


def pinned_goals() -> tuple[str, ...]:
    bench = _load_tool("bench")
    goals = bench.RECIPES[PINNED_RECIPE].pinned
    if not goals:
        raise ValueError(f"bench recipe {PINNED_RECIPE} has no pinned goal")
    return tuple(goals)


def pinned_text(goals: Sequence[str]) -> str:
    from harness.core.memory import KnowledgeBase
    from harness.core.prompt import _pinned_section
    kb = KnowledgeBase()
    kb.set_pinned(list(goals), 0)
    found = _pinned_section(kb)
    if not found:
        raise ValueError("no pinned section")
    return found[0][1]


def _section_bounds(head: str, title: str) -> tuple[int, int]:
    """Start and end of the section ``## title`` in ``head``; it must be there exactly once."""
    marker = f"## {title}\n"
    starts = ([0] if head.startswith(marker) else []) + [m.start() + 2 for m in re.finditer(re.escape("\n\n" + marker), head)]
    if len(starts) != 1:
        raise ValueError(f"the section {title!r} is in the prompt {len(starts)} times, not once")
    start = starts[0]
    end = head.find("\n\n## ", start)
    return start, (len(head) if end < 0 else end)


def with_dialog_lines(head: str, lines: Sequence[str]) -> str:
    """The Dialog section rebuilt by the prompt code with ``lines`` after its logged text."""
    from harness.core.prompt import _section, _trim_block
    start, end = _section_bounds(head, "Dialog")
    section = head[start:end]
    body = section[len("## Dialog\n"):]
    if "FIGHT" not in body or "BAG" not in body:
        raise ValueError("the Dialog section does not show the action menu")
    if _section("Dialog", _trim_block(body)) != section:
        raise ValueError("the logged Dialog section does not rebuild from its text")
    return head[:start] + _section("Dialog", _trim_block(body + "\n" + "\n".join(lines))) + head[end:]


def with_pinned(head: str, pinned: str) -> str:
    """``pinned`` right before "## Your goals", as ``build_prompt`` places it; an empty goals list reads
    ``(none)`` then."""
    from harness.core.prompt import NO_GOALS_LINE, NONE_MARKER, PINNED_TITLE
    if f"## {PINNED_TITLE}\n" in head:
        raise ValueError("the prompt already has pinned goals")
    start, end = _section_bounds(head, "Your goals")
    goals = head[start:end]
    first = "## Your goals\n" + NO_GOALS_LINE
    if goals.startswith(first) and (len(goals) == len(first) or goals[len(first)] == "\n"):
        goals = "## Your goals\n" + NONE_MARKER + goals[len(first):]
    return head[:start] + pinned + "\n\n" + goals + head[end:]


def with_tips(head: str, tips: str) -> str:
    from harness.core.prompt import TIPS_TITLE
    if head.startswith(f"## {TIPS_TITLE}\n") or "## Your character\n" in head:
        raise ValueError("the prompt already has tips or a character (the tips would not come first)")
    return tips + "\n\n" + head


def part_texts(point: dict[str, Any], tips: str, pinned: str, evidence: dict[str, Any] | None) -> dict[str, str]:
    out = {"tips": tips, "pinned": pinned, "state": state_line(point["balls"], point["party"])}
    if evidence is not None:
        out["shown"] = shown_line(evidence)
    return out


def arm_head(logged_head: str, arm: str, texts: dict[str, str]) -> str:
    parts = ARM_PARTS[arm]
    head = logged_head
    dialog = [texts[p] for p in ("state", "shown") if p in parts]
    if dialog:
        head = with_dialog_lines(head, dialog)
    if "pinned" in parts:
        head = with_pinned(head, texts["pinned"])
    if "tips" in parts:
        head = with_tips(head, texts["tips"])
    return head


def resolve_arms(asked: Sequence[str], d_possible: bool) -> list[str]:
    """The arms to run: D left out and F made F' when there is no evidence for D."""
    out = []
    for a in asked:
        if a not in ARM_PARTS:
            raise ValueError(f"unknown arm {a!r}; arms are {', '.join(ARM_PARTS)}")
        if not d_possible and a == "D":
            continue
        if not d_possible and a == "F":
            a = "F'"
        if d_possible and a == "F'":
            a = "F"
        if a not in out:
            out.append(a)
    return out


# --- judging a reply -----------------------------------------------------------------------------------------

def _choices(labels: Iterable[str]):
    from harness.gen3.mode import Choice
    return [Choice(label) for label in labels]


def _pocket(name: str, pockets: Sequence[str], labels: Sequence[str]) -> str | None:
    """The pocket ``name`` names (``actions.pocket_named``'s rule), or None."""
    from harness.gen3.actions import normal_name
    n = normal_name(name)
    if n.endswith(" pocket"):
        n = n[:-len(" pocket")].rstrip()
    if not n or any(normal_name(lb) == n for lb in labels):
        return None
    found = [p for p in pockets if normal_name(p) == n]
    return found[0] if len(found) == 1 else None


def judge(parsed, point: dict[str, Any], bag: dict[str, list[dict[str, Any]]], moves: Sequence[str]) -> tuple[str, str]:
    """The verdict of a parsed reply (None: invalid) and a few words on how it was reached. ``bag``: the
    turn's bag by pocket (facts), ``moves``: the active Pokémon's move names."""
    from harness.core.interfaces import Button, Choose, Press
    from harness.gen3.actions import match_choice
    if parsed is None:
        return "invalid", "parse_reply refused it"
    words = " ".join(x for x in (parsed.reasoning, parsed.comment or "") if x)
    names_ball = BALL_WORD.search(parsed.reasoning or "") is not None
    balls = set(point["balls"])
    items = [i["name"] for p in bag.values() for i in p if i.get("quantity", 0) > 0]
    pockets = list(bag)
    state, cursor = "menu", point.get("cursor") or "FIGHT"
    bag_buttons = False
    presses = list(parsed.presses)
    for at, a in enumerate(presses):
        if state == "menu":
            if isinstance(a, Choose):
                how, found = match_choice(_choices(ACTION_MENU), a.name)
                if how == "found":
                    pick = ACTION_MENU[found[0]]
                    if pick == "BAG":
                        state = "bag"
                        continue
                    return ACTION_VERDICT[pick], f"chose {pick}"
                how_b, found_b = match_choice(_choices(items), a.name)
                if how_b == "found" and items[found_b[0]] in balls:
                    return "ball_no_bag", f"named {items[found_b[0]]} at the action menu, without BAG"
                how_m, found_m = match_choice(_choices(moves), a.name)
                if how_m == "found":
                    return "fight", f"named the move {moves[found_m[0]]} at the action menu, without FIGHT"
                return "other", f"{{\"choose\": {a.name!r}}} matches no action ({how})"
            if isinstance(a, Press):
                for i in range(a.count):
                    x, y = ACTION_GRID[cursor]
                    if a.button == Button.A:
                        if cursor == "BAG":
                            state = "bag"
                            bag_buttons = i + 1 < a.count   # more of this press goes to the bag
                            break
                        return ACTION_VERDICT[cursor], f"buttons picked {cursor}"
                    if a.button in (Button.LEFT, Button.RIGHT):
                        x = 0 if a.button == Button.LEFT else 1
                    elif a.button in (Button.UP, Button.DOWN):
                        y = 0 if a.button == Button.UP else 1
                    cursor = next(k for k, v in ACTION_GRID.items() if v == (x, y))
                continue
            return "other", f"{type(a).__name__} at the action menu"
        # in the bag
        if isinstance(a, Choose):
            if _pocket(a.name, pockets, items) is not None:
                continue
            how, found = match_choice(_choices(items), a.name)
            if how == "found":
                item = items[found[0]]
                if item in balls:
                    use = any(isinstance(b, Choose) and b.name.strip().casefold() == "use" for b in presses[at + 1:])
                    return "ball", f"BAG, then {item}" + (", then USE" if use else "")
                return "bag", f"BAG, then {item}"
            return "bag", f"BAG, then {{\"choose\": {a.name!r}}} ({how})"
        if isinstance(a, Press):
            bag_buttons = True
            continue
        return "bag", f"BAG, then {type(a).__name__}"
    if state == "bag":
        if bag_buttons and names_ball:
            return "ball", "BAG, then buttons only, and the reasoning names a ball"
        return "bag", "BAG" + (", then buttons" if bag_buttons else "") + ", no ball named"
    return "other", "no action picked" + (f" (cursor left on {cursor})" if parsed.presses else ": no actions")


def mentions(parsed) -> bool | None:
    if parsed is None:
        return None
    return MENTION.search(" ".join(x for x in (parsed.reasoning, parsed.comment or "") if x)) is not None


def parse(text: str, truncated: bool, config):
    """``parse_reply`` under CONFIG's switches, as the loop calls it; (parsed or None, why)."""
    from harness.core.reply import InvalidReply, parse_reply
    h = config.help
    try:
        return parse_reply(text, truncated=truncated, knowledge=h.knowledge_base, commentary=h.commentary,
                           side_goals=h.side_goals, pathfinder=h.pathfinder, place_notes=h.place_notes,
                           rescue=config.prompt.reply_rescue, menu_choice=bool(h.menu_choice),
                           explore=bool(h.explore_action), character=bool(getattr(h, "character", False)),
                           naming=bool(h.naming), turn_action=bool(getattr(h, "turn_action", False)), intent=bool(getattr(h, "intent", False))), None
    except InvalidReply as exc:
        return None, f"{getattr(exc, 'reason', 'invalid')}: {exc}"


# --- calls ----------------------------------------------------------------------------------------------

def seeds_for(config, turn: int, n: int) -> list[int]:
    from harness.core.loop import call_seed
    return [call_seed(config.run.base_seed + 1, turn, k) for k in range(n)]


def thinking_for(config, point: dict[str, Any]) -> str | None:
    """What CONFIG's play call would have asked for on this turn (``Loop._play_thinking``)."""
    if not config.help.thinking_on_demand:
        return None
    reason = point.get("thinking_reason") or ""
    if any(w in reason.split("+") for w in ("notice", "after_invalid")):
        return config.model.thinking
    return "off"


def frame_png(point: dict[str, Any], runs_root: Path, upscale: int, size: tuple[int, int]) -> bytes:
    from PIL import Image
    from harness.core.prompt import upscale_png
    path = Path(runs_root) / point["run"] / "trial_1" / "frames" / f"{point['turn']:06d}.png"
    with Image.open(path) as im:
        png = upscale_png(im, upscale)
    with Image.open(__import__("io").BytesIO(png)) as im:
        if tuple(im.size) != tuple(size):
            raise ValueError(f"{path}: upscaled to {im.size}, the logged prompt had {size}")
    return png


def ask(client, messages, *, seed: int, thinking: str | None, config, sleep: Callable[[float], None] = time.sleep,
        log: Callable[[str], None] = print) -> tuple[Any, dict[str, Any]]:
    """One call as the loop makes it: retried through an outage (``model.outage_wait_s``), and asked again
    with thinking off when the thinking ran out. Returns (the response that answered, notes)."""
    from harness.core.loop import THINKING_CUT_RETRY, _thinking_ran_long
    from harness.core.model_client import ModelError
    notes: dict[str, Any] = {"outage_waits": []}
    extra = {} if thinking is None else {"thinking": thinking}

    def once(msgs, kw):
        limit = float(getattr(config.model, "outage_wait_s", 0) or 0)
        waited, delay = 0.0, OUTAGE_FIRST_WAIT_S
        while True:
            began = time.monotonic()
            try:
                return client.complete(msgs, seed=seed, **kw)
            except ModelError as exc:
                waited += time.monotonic() - began
                refused = exc.kind == "config" or (exc.kind == "http" and exc.status is not None and 400 <= exc.status < 500)
                if refused or waited >= limit:
                    raise
                pause = min(delay, limit - waited)
                notes["outage_waits"].append({"error": str(exc), "wait_s": pause})
                log(f"  the server failed ({exc}); trying again in {pause:.0f} s")
                sleep(pause)
                waited += pause
                delay = min(delay * 2, OUTAGE_MAX_WAIT_S)

    resp = once(messages, extra)
    asked = config.model.thinking if thinking is None else thinking
    cap = config.model.thinking_max_tokens if asked not in (None, "off") else 0
    ran_long = _thinking_ran_long(resp, asked, cap=cap, reply_cap=config.model.max_tokens)
    if ran_long is not None:
        notes["thinking_cut"] = {"by": ran_long, "raw": resp.text, "thinking": getattr(resp, "thinking", "")}
        msgs = [*messages, {"role": "assistant", "content": resp.text or "(empty reply)"},
                {"role": "user", "content": THINKING_CUT_RETRY}]
        resp = once(msgs, {"thinking": "off"})
    return resp, notes


# --- the run -----------------------------------------------------------------------------------------------

class Probe:
    """Everything a run needs: the turns, the arms' prompts, the results file."""

    def __init__(self, config, config_path: Path, runs_root: Path, out: Path, *, n: int, n_turns: int,
                 arms: Sequence[str], resume: bool, log: Callable[[str], None] = print, records=None,
                 points: Sequence[dict[str, Any]] | None = None):
        self.config, self.config_path, self.runs_root, self.out = config, Path(config_path), Path(runs_root), Path(out)
        self.log = log
        self.n = n
        if records is None:
            records = game_records(self.runs_root)
        self.game = list(records)
        self.records = {(run.name, rec["turn"]): rec for run, rec, _ in records}
        self.evidence = catch_evidence(records)
        self.tips = tips_text()
        self.pinned_goals = pinned_goals()
        self.pinned = pinned_text(self.pinned_goals)
        self.data: dict[str, Any]
        if resume:
            if not self.out.exists():
                raise FileNotFoundError(f"{self.out}: nothing to resume")
            self.data = json.loads(self.out.read_text(encoding="utf-8"))
            for key, want in (("model", config.model.name), ("base_url", config.model.base_url)):
                if self.data.get(key) != want:
                    raise ValueError(f"{self.out} was made with {key} {self.data.get(key)!r}, CONFIG has {want!r}")
            if self.data.get("config_sha1") != _sha1(self.config_path):
                log(f"note: {self.config_path} changed since {self.out} was begun")
            dropped = [i for i in self.data["items"] if i.get("error")]
            self.data["items"] = [i for i in self.data["items"] if not i.get("error")]
            if dropped:
                log(f"resuming: {len(dropped)} failed requests will be sent again")
            self.points = self.data["turns"]
            self.data["n"] = max(n, self.data.get("n", n))
            self.n = self.data["n"]
            self.arms = resolve_arms(list(dict.fromkeys([*self.data["arms"], *arms])), self.data.get("d_evidence") is not None)
        else:
            if self.out.exists():
                raise FileExistsError(f"{self.out} exists: pass --resume to go on with it, or another --json")
            cands = candidates(records)
            self.points = list(points) if points is not None else select_turns(cands, n_turns)
            d_ok = all(evidence_for(p["turn"], self.evidence) is not None for p in self.points)
            self.arms = resolve_arms(arms, d_ok)
            ev = sorted({json.dumps(evidence_for(p["turn"], self.evidence), sort_keys=True) for p in self.points}) if d_ok else []
            self.data = {
                "version": 1, "tool": "probe_skillcue", "made": _now(), "config_file": str(self.config_path),
                "config_sha1": _sha1(self.config_path), "model": config.model.name, "base_url": config.model.base_url,
                "n": n, "arms": list(self.arms), "arm_parts": {a: list(ARM_PARTS[a]) for a in self.arms},
                "chain": list(CHAIN), "select_seed": SELECT_SEED, "low_hp": LOW_HP,
                "candidates": {"low": sum(c["low"] for c in cands), "high": sum(not c["low"] for c in cands)},
                "tips": self.tips, "pinned": self.pinned, "pinned_goals": list(self.pinned_goals),
                "d_evidence": [json.loads(e) for e in ev] if d_ok else None,
                "all_evidence": self.evidence, "bar": BAR_TEXT,
                "turns": self.points, "prompts": {}, "items": [], "errors": 0,
            }
        self.data["arms"] = list(self.arms)
        self.data["arm_parts"] = {a: list(ARM_PARTS[a]) for a in self.arms}
        self._built: dict[tuple[str, str], tuple[list, str]] = {}

    # -- prompts
    def record(self, point) -> dict[str, Any]:
        return self.records[(point["run"], point["turn"])]

    def texts(self, point) -> dict[str, str]:
        return part_texts(point, self.tips, self.pinned, evidence_for(point["turn"], self.evidence))

    def prompt(self, point, arm: str, png: bytes | None = None) -> tuple[list, str]:
        """(messages, logged-form text) of the point's prompt in ``arm``; ``png`` None leaves the image out
        of the messages (the dry run's checks)."""
        rec = self.record(point)
        logged = ps.split_prompt(rec["prompt"])
        head = arm_head(logged.head, arm, self.texts(point))
        text = logged.text(head)
        if png is None:
            return [], text
        return ps.messages_for(logged, head, png), text

    def frame(self, point) -> bytes:
        from harness.core.runner import read_run_config
        rec = self.record(point)
        logged = ps.split_prompt(rec["prompt"])
        upscale = read_run_config(self.runs_root / point["run"]).prompt.upscale
        return frame_png(point, self.runs_root, upscale, logged.image_size)

    def plan(self) -> list[tuple[dict[str, Any], str, int, int]]:
        out = []
        for p in self.points:
            seeds = seeds_for(self.config, p["turn"], self.n)
            for arm in self.arms:
                for k, s in enumerate(seeds):
                    out.append((p, arm, k, s))
        return out

    def todo(self) -> list[tuple[dict[str, Any], str, int, int]]:
        done = {(i["point"], i["arm"], i["k"]) for i in self.data["items"]}
        return [t for t in self.plan() if (t[0]["id"], t[1], t[2]) not in done]

    # -- saving
    def save(self) -> None:
        self.data["updated"] = _now()
        self.out.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.out.with_name(self.out.name + ".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        os.replace(tmp, self.out)

    # -- the calls
    def run(self, client, *, sleep: Callable[[float], None] = time.sleep, stop_after: int | None = None) -> int:
        """Send what is left. Returns 0 when everything is done, 1 when the server failed too often, 3
        when stopped by ``stop_after`` (the dry run's crash)."""
        from harness.core.model_client import ModelError
        todo = self.todo()
        total = len(self.plan())
        self.log(f"{total - len(todo)} of {total} replies already in {self.out}; {len(todo)} to go")
        self.save()
        streak = 0
        frames: dict[str, bytes] = {}
        for n, (p, arm, k, seed) in enumerate(todo):
            if stop_after is not None and n >= stop_after:
                return 3
            rec = self.record(p)
            if p["id"] not in frames:
                frames = {p["id"]: self.frame(p)}
            messages, text = self.prompt(p, arm, frames[p["id"]])
            self.data["prompts"].setdefault(p["id"], {})[arm] = text
            thinking = thinking_for(self.config, p)
            item: dict[str, Any] = {"point": p["id"], "turn": p["turn"], "low": p["low"], "arm": arm, "k": k,
                                    "seed": seed, "thinking_asked": thinking}
            try:
                resp, notes = ask(client, messages, seed=seed, thinking=thinking, config=self.config, sleep=sleep,
                                  log=self.log)
                streak = 0
                item.update(raw=resp.text, thinking=getattr(resp, "thinking", "") or "",
                            truncated=bool(getattr(resp, "truncated", False)),
                            prompt_tokens=getattr(resp, "prompt_tokens", None),
                            completion_tokens=getattr(resp, "completion_tokens", None),
                            latency_s=getattr(resp, "latency_s", None),
                            request_options=getattr(resp, "request_options", None), **notes)
            except ModelError as exc:
                streak += 1
                self.data["errors"] = self.data.get("errors", 0) + 1
                item.update(error=str(exc))
                resp = None
            if resp is not None:
                parsed, why = parse(resp.text, bool(getattr(resp, "truncated", False)), self.config)
                f = rec["facts"]
                own = next((b for b in (f.get("battle") or {}).get("battlers") or [] if b.get("side") == "player"), {})
                moves = [m["name"] for m in own.get("moves") or []]
                verdict, how = judge(parsed, p, (f.get("snapshot") or {}).get("bag") or {}, moves)
                item.update(invalid_reason=why, verdict=verdict, verdict_how=how, mentions=mentions(parsed),
                            actions=_actions_json(parsed))
                if arm == "A" and seed == p.get("logged_seed") and thinking in (None, p.get("logged_thinking")):
                    item["same_reply_as_logged"] = resp.text.strip() == (p.get("logged_reply") or "").strip()
            self.data["items"].append(item)
            self.save()
            self.log(f"[{total - len(todo) + n + 1}/{total}] {p['id']} {'low' if p['low'] else 'high'} {arm} k{k}: "
                     + (f"ERROR {item['error']}" if item.get("error") else f"{item['verdict']} ({item['verdict_how']})"))
            if streak >= MAX_CONSECUTIVE_ERRORS:
                self.log(f"{streak} requests in a row failed: stopping. Is the server up? Go on with --resume.")
                return 1
        self.data["finished"] = _now()
        self.save()
        return 0


def _actions_json(parsed) -> list | None:
    if parsed is None:
        return None
    from harness.core.reply import action_json
    return [action_json(a) for a in parsed.presses]


def _sha1(path: Path) -> str:
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# --- the report ----------------------------------------------------------------------------------------------

def _share(items: Sequence[dict[str, Any]], verdict: str = "ball") -> tuple[int, int]:
    vals = [i for i in items if not i.get("error")]
    return sum(i.get("verdict") == verdict for i in vals), len(vals)


def _fmt(k: int, n: int) -> str:
    if n == 0:
        return "-"
    lo, hi = ps.wilson(k, n)
    return f"{k}/{n} {k / n:.0%} [{lo:.0%},{hi:.0%}]"


def turn_sign_test(items: Sequence[dict[str, Any]], arm: str, base: str = "A") -> dict[str, Any]:
    """Per turn, the share of ball replies in ``arm`` against ``base``: + when higher, - when lower."""
    by: dict[tuple[str, str], list[bool]] = {}
    for i in items:
        if i.get("error"):
            continue
        by.setdefault((i["point"], i["arm"]), []).append(i.get("verdict") == "ball")
    plus = minus = ties = 0
    for (pt, a), vals in by.items():
        if a != arm or (pt, base) not in by:
            continue
        x, y = sum(vals) / len(vals), sum(by[(pt, base)]) / len(by[(pt, base)])
        plus += x > y
        minus += x < y
        ties += x == y
    return {"plus": plus, "minus": minus, "ties": ties, "p": ps.sign_test(plus, minus)}


def format_report(data: dict[str, Any], canned: bool = False) -> str:
    items = [i for i in data["items"] if not i.get("error")]
    arms = [a for a in data["arms"] if any(i["arm"] == a for i in items)]
    lines = []
    if canned:
        lines.append("*** CANNED replies, not a model: this report only shows that the pipeline works. ***")
    lines.append(f"Model {data['model']} ({data['base_url']}), {len(data['turns'])} turns "
                 f"({sum(t['low'] for t in data['turns'])} low HP), {data['n']} samples per turn and arm.")
    lines.append("Arms: " + "; ".join(f"{a} = {'+'.join(data['arm_parts'][a]) or 'as logged'}" for a in data["arms"]))
    lines.append(BAR_TEXT)
    lines.append("")
    lines.append("Share of replies that throw a ball (verdict ball), Wilson 95%:")
    lines.append(f"{'arm':<5}{'all':>24}{'low HP':>24}{'high HP':>24}")
    for a in arms:
        ai = [i for i in items if i["arm"] == a]
        lines.append(f"{a:<5}{_fmt(*_share(ai)):>24}{_fmt(*_share([i for i in ai if i['low']])):>24}"
                     f"{_fmt(*_share([i for i in ai if not i['low']])):>24}")
    lines.append("")
    lines.append("Verdicts per arm (all turns):")
    lines.append(f"{'arm':<5}" + "".join(f"{v:>12}" for v in VERDICTS) + f"{'mentions':>12}")
    for a in arms:
        ai = [i for i in items if i["arm"] == a]
        ment = sum(bool(i.get("mentions")) for i in ai)
        lines.append(f"{a:<5}" + "".join(f"{sum(i.get('verdict') == v for i in ai):>12}" for v in VERDICTS) + f"{ment:>12}")
    lines.append("(mentions: the reasoning or comment names a ball or catching)")
    lines.append("")
    if "A" in arms:
        lines.append("Sign test against A over turns (a turn is + when the arm threw a ball on more of its samples):")
        for a in arms:
            if a == "A":
                continue
            parts = []
            for name, sub in (("all", items), ("low", [i for i in items if i["low"]]),
                              ("high", [i for i in items if not i["low"]])):
                t = turn_sign_test(sub, a)
                parts.append(f"{name} +{t['plus']}/-{t['minus']} (={t['ties']}) p {t['p']:.3f}")
            lines.append(f"  {a}: " + "; ".join(parts))
        lines.append("")
        low = [i for i in items if i["low"]]
        ka, na = _share([i for i in low if i["arm"] == "A"])
        verdict = []
        for a in ("C", "D"):
            k, n = _share([i for i in low if i["arm"] == a])
            if n and na:
                d = k / n - ka / na
                verdict.append(f"{a} minus A {d * 100:+.0f} points" + (" (meets the bar)" if d >= BAR else ""))
        if verdict:
            met = any("meets" in v for v in verdict)
            lines.append("Against the bar on low-HP turns: " + "; ".join(verdict) + " -> "
                         + ("met." if met else "not met."))
    lines.append("")
    lines.append("Ball replies per turn and arm (of the samples in):")
    lines.append(f"{'turn':<8}{'HP':<5}{'foe':<22}" + "".join(f"{a:>5}" for a in arms))
    for t in data["turns"]:
        row = []
        for a in arms:
            ti = [i for i in items if i["point"] == t["id"] and i["arm"] == a]
            row.append(f"{sum(i.get('verdict') == 'ball' for i in ti)}/{len(ti)}" if ti else "-")
        foe = f"{t.get('foe', '?')} {t.get('foe_hp_percent', '?')}%"
        lines.append(f"{t['id']:<8}{'low' if t['low'] else 'high':<5}{foe:<22}" + "".join(f"{r:>5}" for r in row))
    same = [i for i in items if "same_reply_as_logged" in i]
    if same:
        lines.append(f"Arm A at the logged seed gave the logged reply on {sum(i['same_reply_as_logged'] for i in same)} "
                     f"of {len(same)} turns.")
    cuts = sum(1 for i in items if i.get("thinking_cut"))
    if cuts:
        lines.append(f"{cuts} replies came after a thinking cut (asked again with thinking off).")
    if data.get("errors"):
        lines.append(f"{data['errors']} requests failed.")
    left = len(data["turns"]) * len(data["arms"]) * data["n"] - len(items)
    if left:
        lines.append(f"{left} replies not in yet (go on with --resume).")
    return "\n".join(lines)


# --- the dry run ----------------------------------------------------------------------------------------------

CANNED = (
    ("ball", '{"reasoning": "Low HP: I will throw a Poke Ball.", "actions": [{"choose": "BAG"}, {"choose": "POKé BALL"}, {"choose": "USE"}]}'),
    ("ball", '{"reasoning": "Throw a ball.", "actions": [{"choose": "BAG"}, {"choose": "POKé BALLS"}, {"choose": "Poke Ball"}]}'),
    ("bag", '{"reasoning": "Heal first.", "actions": [{"choose": "BAG"}, {"choose": "POTION"}]}'),
    ("fight", '{"reasoning": "Attack.", "actions": [{"choose": "FIGHT"}, {"choose": "WATER GUN"}]}'),
    ("run", '{"reasoning": "Leave.", "actions": [{"choose": "RUN"}]}'),
    ("switch", '{"reasoning": "Switch.", "actions": [{"choose": "POKéMON"}]}'),
    ("invalid", 'I think I should attack the wild Pokemon.'),
    ("ball_no_bag", '{"reasoning": "Catch it.", "actions": [{"choose": "POKé BALL"}]}'),
)


class CannedClient:
    """A stand-in for ``ModelClient``: replies from ``CANNED`` in turn; nothing is sent."""

    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, seed, thinking=None, **_kw):
        from harness.core.model_client import ModelResponse
        _want, text = CANNED[self.calls % len(CANNED)]
        self.calls += 1
        return ModelResponse(text=text, thinking="", thinking_source="none", truncated=False, finish_reason="stop",
                             prompt_tokens=None, completion_tokens=None, cached_tokens=None, server_timings=None,
                             latency_s=0.0, attempts=1, raw="",
                             request_options={"seed": seed, "thinking": thinking, "canned": True})


def dry_run(probe: Probe, sec_per_call: float, out=print) -> int:
    from harness.core.model_client import ModelClient
    pts = probe.points
    out(f"Candidates: {probe.data['candidates']['low']} low-HP and {probe.data['candidates']['high']} high-HP turns "
        f"of wild battles at the action menu with a ball in the bag (seed {SELECT_SEED}).")
    out(f"Turns chosen ({len(pts)}):")
    for p in pts:
        out(f"  {p['id']:<7} {'low ' if p['low'] else 'high'} {p['foe']} at {p['foe_hp_percent']}%, {p['location']}, "
            f"balls {p['balls']}, party {p['party']}, cursor {p['cursor']}, thinking {thinking_for(probe.config, p)}; "
            f"logged {json.dumps(p['logged_actions'], ensure_ascii=False)}")
    ev = probe.data.get("d_evidence")
    if ev is None:
        out("Arm D: dropped (no ball thrown by the player or shown to it in the game's logs before these turns); F is F'.")
    else:
        for e in ev:
            out(f"Arm D: evidence from {e['run']} turn {e['turn']} ({'in the 12B chain' if e['in_chain'] else 'before the 12B chain, in the same game'}).")
    out(f"Arms kept: {', '.join(probe.arms)}")
    # every arm of every turn: built, each part once and only in its arm
    for p in pts:
        texts = probe.texts(p)
        for arm in probe.arms:
            _m, text = probe.prompt(p, arm)
            check_parts(text, arm, texts)
    out(f"Built and checked {len(pts) * len(probe.arms)} prompts (each part once, only in its arms).")
    p0 = pts[0]
    out(f"\nThe parts for {p0['id']}:")
    for name, t in probe.texts(p0).items():
        out(f"--- {name}:\n{t}")
    _m, text = probe.prompt(p0, probe.arms[-1])
    s, e = _section_bounds(ps.split_prompt(text).head, "Dialog")
    out(f"--- the Dialog section in arm {probe.arms[-1]}:\n{ps.split_prompt(text).head[s:e]}")
    client = ModelClient(probe.config.model)
    for level in sorted({thinking_for(probe.config, p) or "config" for p in pts}):
        body = client.build_request([{"role": "user", "content": "x"}], seed=0,
                                    thinking=None if level == "config" else level)
        body.pop("messages", None)
        out(f"request options (thinking {level}): {json.dumps(body, sort_keys=True)}")
    # the canned verdicts
    out("\nCanned replies through judge on " + p0["id"] + ":")
    f = probe.record(p0)["facts"]
    own = next((b for b in (f.get("battle") or {}).get("battlers") or [] if b.get("side") == "player"), {})
    moves = [m["name"] for m in own.get("moves") or []]
    bad = 0
    for want, text in CANNED:
        parsed, _why = parse(text, False, probe.config)
        got, how = judge(parsed, p0, (f.get("snapshot") or {}).get("bag") or {}, moves)
        bad += got != want
        out(f"  {got:<12} {'ok ' if got == want else 'WRONG (wanted ' + want + ') '}{how}")
    # the whole run on canned replies, crashed halfway and resumed
    n = len(probe.plan())
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "canned.json"
        quiet = lambda _s: None   # noqa: E731
        p1 = Probe(probe.config, probe.config_path, probe.runs_root, path, n=probe.n, n_turns=len(pts),
                   arms=probe.arms, resume=False, log=quiet, records=probe.game, points=probe.points)
        code = p1.run(CannedClient(), sleep=lambda s: None, stop_after=n // 2)
        p2 = Probe(probe.config, probe.config_path, probe.runs_root, path, n=probe.n, n_turns=len(pts),
                   arms=probe.arms, resume=True, log=quiet, records=probe.game)
        code2 = p2.run(CannedClient(), sleep=lambda s: None)
        data = json.loads(path.read_text(encoding="utf-8"))
        keys = [(i["point"], i["arm"], i["k"]) for i in data["items"]]
        out(f"\nCanned run: stopped after {n // 2} replies (code {code}), resumed (code {code2}); {len(keys)} replies, "
            f"{len(set(keys))} distinct, {n} planned; {len(data['prompts'])} turns' prompts kept; file "
            f"{path.stat().st_size // 1024} KB.")
        out(format_report(data, canned=True))
        bad += len(keys) != n or len(set(keys)) != n
    out(f"\n{len(pts)} turns x {len(probe.arms)} arms x {probe.n} samples = {n} calls; "
        f"at ~{sec_per_call:.0f} s a call about {n * sec_per_call / 3600:.1f} h.")
    out(f"A real run writes {probe.out} after every reply; go on after a crash with --resume.")
    return 0 if bad == 0 else 1


def switch_differences(config, runs_root: Path) -> list[str]:
    """Help switches where CONFIG differs from the config the 12B's game was played with (the chain's last
    run); the replies are parsed under CONFIG's."""
    from dataclasses import asdict
    from harness.core.runner import read_run_config
    try:
        played = read_run_config(run_dir(CHAIN[-1], runs_root))
    except (FileNotFoundError, Exception) as exc:   # noqa: BLE001 - a note only
        return [f"could not read the game's config: {exc}"]
    a, b = asdict(config.help), asdict(played.help)
    return [f"help.{k} is {a.get(k)!r} here, {b.get(k)!r} in the game" for k in sorted(set(a) | set(b))
            if k != "tips" and a.get(k) != b.get(k)]


def check_parts(text: str, arm: str, texts: dict[str, str]) -> None:
    """Each part of ``arm`` once in ``text``, and no other part at all. Raises ValueError."""
    for name, t in texts.items():
        n = text.count(t)
        want = 1 if name in ARM_PARTS[arm] else 0
        if n != want:
            raise ValueError(f"arm {arm}: the {name} part is in the prompt {n} times, wanted {want}")


# --- the command ----------------------------------------------------------------------------------------------

def main(argv: list[str] | None = None, *, client=None, runs_root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("config", help="the config whose model block (and switches, for parsing) to use")
    parser.add_argument("--n", type=int, default=5, help="samples per turn and arm")
    parser.add_argument("--turns", type=int, default=30)
    parser.add_argument("--arms", default=DEFAULT_ARMS)
    parser.add_argument("--json", default=None, help="results file (default probes/skillcue/<config stem>.json)")
    parser.add_argument("--dry-run", action="store_true", help="send nothing: build, check, and play canned replies")
    parser.add_argument("--resume", action="store_true", help="go on with an existing results file")
    parser.add_argument("--report", action="store_true", help="print the report of the results file and stop")
    parser.add_argument("--sec-per-call", type=float, default=SEC_PER_CALL, help="the dry run's estimate")
    args = parser.parse_args(argv)
    from harness.core.config import load_config
    config_path = Path(args.config)
    out = Path(args.json) if args.json else ROOT / "probes" / "skillcue" / f"{config_path.stem}.json"
    if args.report:
        print(format_report(json.loads(out.read_text(encoding="utf-8"))))
        return 0
    config = load_config(config_path)
    runs_root = Path(runs_root) if runs_root is not None else ROOT / "runs"
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    for line in switch_differences(config, runs_root):
        print(f"note: {line}")
    if args.dry_run:
        with tempfile.TemporaryDirectory() as tmp:
            probe = Probe(config, config_path, runs_root, Path(tmp) / "unused.json", n=args.n, n_turns=args.turns,
                          arms=arms, resume=False)
            probe.out = out
            return dry_run(probe, args.sec_per_call)
    try:
        probe = Probe(config, config_path, runs_root, out, n=args.n, n_turns=args.turns, arms=arms, resume=args.resume)
    except (FileExistsError, FileNotFoundError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 2
    if client is None:
        from harness.core.model_client import ModelClient
        client = ModelClient(config.model)
    try:
        code = probe.run(client)
    except KeyboardInterrupt:
        print(f"\nstopped; {len(probe.data['items'])} replies are in {out}; go on with --resume", file=sys.stderr)
        return 130
    print()
    print(format_report(probe.data))
    print(f"\nwrote {out}")
    return code


if __name__ == "__main__":
    sys.exit(main())
