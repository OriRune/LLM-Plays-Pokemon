"""Does the model's written memory help, hurt or do nothing? (WP6.6) A replay probe on logged prompts.

    .venv/bin/python tools/probe_memory.py CONFIG [--n 50] [--samples 3] [--json OUT] [--dry-run]
                                           [--resume] [--report] [--cap 1.00]

**The turns.** Logged turns of Qwen 4 35B's long game (``RUNS``: turns 5168 to 7729, two runs, the second
resumed from the first's turn 7139) whose prompt shows "## What you know that matches now" with at least
one entry, that were not skipped and had no operator action. Three strata, ``--n`` turns each:

- ``battle``: the turn's facts say mode ``battle``;
- ``stall``: not battle, and the turn's ``extra.stuck`` shows an area notice or an escalation
  (``events``), or ``turns_since_novelty`` is 12 or more (nothing new in the last 12 turns);
- ``other``: every other field or menu turn.

Each stratum's candidates, in game order, are cut into ``--n`` bins of equal count; in each bin the
candidates are put in an order drawn with ``random.Random(SELECT_SEED)``, and the first that can be
reproduced is taken. Reproduced means: the turn's state is rebuilt from the run's nearest earlier
checkpoint (or the run's start) by replaying the logged actions through ``Gen3Adapter.act`` with the run's
switches, and every replayed turn's facts (place, tile, facing, mode, money, bag, party, battle) and
frame match the log. Each run is replayed with the harness it was played with where the current code no
longer reproduces it (``REPLAY_CODE``: the first run on d0d0d91, exported with ``git archive``, in a
subprocess per run); the replies are executed with the current code. A candidate that cannot be
reproduced is replaced by the next of its bin, and counted. The logged feedback of every replayed act is compared too; a feedback that differs in words
(the code changed since the run) is counted but does not drop the turn.

**The arms**, each the logged prompt (system message and screenshot as logged) with only the memory's
entry sections changed. The three sections ("## What you know that matches now", "## Things you guessed,
not yet checked" when there, "## Other things you know (names only)") are one block of the logged text
(asserted); goals, side goals, set-aside goals, place notes, history and the rest are untouched.

- ``A`` as logged;
- ``B`` no memory: the block removed;
- ``C`` trimmed, by a rule fixed before sampling (``drop_reason``): an entry is dropped when its name or
  text gives a button sequence (``BUTTON_PRESS``: "press"/"presses"/"pressed"/"pressing" followed within
  40 characters, in the same sentence, by a button name in capitals; or ``BUTTON_SEQ``: two button names in
  capitals joined by a comma, "->", "then", "and" or "+", such as "A, DOWN, A"), or when it was last written
  (its ``changed`` turn, the turn its prompt stamp shows) more than ``OLD_TURNS`` (1,000) turns before the
  probed turn. The knowledge base at the turn is rebuilt from the checkpoint's ``.knowledge.json`` and
  the logged changes (``extra.knowledge.changes`` and the reflections' ``changes``; checked to give every
  later checkpoint's file exactly), and the kept entries are put through the harness's own
  ``select_knowledge`` and ``_entry_sections`` with the logged context (the Facts and Dialog sections as
  logged, the replayed observation's plain text map, the feedback and seen text of the turn before, the
  recalled names) and the logged goal lines. That path is first checked to give arm A's block exactly
  (``c_method`` "rematch"); where it does not, C is the logged block with the dropped entries taken out
  (``c_method`` "filter").

**Sampling.** Each (turn, arm) is sent ``--samples`` times with CONFIG's model block, thinking off, seeds
``call_seed(run.base_seed + 6, turn, k)``, the same for every arm. A failed call is tried again for up to
``model.outage_wait_s`` seconds. The run stops when the logged cost reaches ``--cap`` dollars.

**Scoring.** Each reply is parsed with ``parse_reply`` under the logged run's switches and executed from
the turn's rebuilt state through ``Gen3Adapter.act`` (the run's ``auto_advance_text`` and ``walk_around``).
Measures:

- every turn: ``valid``; ``mentions`` (the reasoning, comment or ``next`` shares a 4-word phrase with an
  entry shown in full in that arm, its name or its text); ``mentions_a`` (the same against arm A's entries,
  so B has a control); prompt tokens as the server counts them;
- battle turns: ``arrows`` (the reply has an arrow button, on turns that start at the battle's action or
  move menu); ``no_pp`` (the feedback says a move with no PP was picked); ``nothing_changed`` (the feedback
  says a press changed nothing); ``foe_hp_lost`` (fraction of the foe's max HP lost, all that was left when
  the battle was won); ``own_hp_lost`` (fraction of the party's max HP lost, negative for healing);
  ``battle_won``;
- field turns (stall and other): ``new_ground`` (the act ended on a tile the exploration memory had never
  had the player stand on); ``toward_target`` (closer by planner steps to the tile of the logged target
  line, or through the exit it names; ``probe_score``'s rule); ``blocked`` (stop event); ``no_way`` (the
  feedback says no way was found); ``same_answer`` ("The same answer as the last ..."); ``place_changed``.

**Thresholds, fixed before sampling** (``BAR_TEXT``): a large effect is a difference of at least 15
percentage points between A and B, or A and C, in the share of a primary measure (battle: ``arrows``,
``no_pp``, ``battle_won``; stall and other: ``new_ground``, ``toward_target``), with a paired sign test over
turns (a turn counts + when the other arm had the measure on more of its samples than A) at p < 0.05.
Otherwise the verdict is "no measurable effect at this size".

**Files.** ``--json`` (default ``probes/memory_qwen4/results.json``) holds the turns, every arm's memory
block and the sha1 of every full prompt, every reply, its request options, cost, executed actions,
feedback and verdicts. It is rewritten (atomically) after every reply; ``--resume`` goes on from it,
sending again replies that had failed. The turns and their rebuilt states are made once, in
``points.json`` and ``states/`` beside it; ``--dry-run`` makes them (if missing), prints the counts,
three arms of one prompt, the token and cost estimate, and sends nothing. Nothing is written into
``runs/``.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import importlib.util
import json
import os
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _load_tool(name: str):
    key = f"_memprobe_{name}"
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, ROOT / "tools" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[key] = mod
    spec.loader.exec_module(mod)
    return mod


ps = _load_tool("probe_score")      # split_prompt, messages_for, Replay, facts_key, wilson, sign_test, ...
sc = _load_tool("probe_skillcue")   # ask, parse
if os.environ.get("PROBE_HARNESS"):
    # a build phase replaying a run with the harness it was played with (``REPLAY_CODE``)
    assert "harness" not in sys.modules
    sys.path.insert(0, os.environ["PROBE_HARNESS"])

# --- fixed choices ----------------------------------------------------------------------------------

RUNS = ("20261206-070609_Qwen4-35B-A3B-UD-Q4_K_M_resume_full", "20261206-165517_Qwen4-35B-A3B-UD-Q4_K_M_resume_full")
SELECT_SEED = 6606
SEED_OFFSET = 6
OLD_TURNS = 1000
STALL_NOVELTY = 12
STRATA = ("battle", "stall", "other")
ARMS = ("A", "B", "C")
DEFAULT_OUT = ROOT / "probes" / "memory_qwen4" / "results.json"
COST_PER_CALL = 0.00026
"""The dry run's estimate (hosted Qwen 4 on Featherless, about $0.00026 a call)."""
MAX_CONSECUTIVE_ERRORS = 5

KNOWN_TITLE = "What you know that matches now"
GUESS_TITLE = "Things you guessed, not yet checked"
NAMES_TITLE = "Other things you know (names only)"

BUTTONS = r"(?:A|B|UP|DOWN|LEFT|RIGHT|START|SELECT)"
BUTTON_PRESS = re.compile(r"(?i:\bpress(?:es|ed|ing)?\b)[^.;]{0,40}?\b" + BUTTONS + r"\b")
BUTTON_SEQ = re.compile(r"\b" + BUTTONS + r"\b\s*(?:,|->|→|(?i:then)|(?i:and)|\+)\s*\b" + BUTTONS + r"\b")
ARROWS = frozenset({"UP", "DOWN", "LEFT", "RIGHT"})
BATTLE_MENUS = frozenset({"battle_action_menu", "battle_move_menu"})
NO_PP = re.compile(r"has no PP left|no PP left for", re.I)
NOTHING = re.compile(r"\bnothing changed\b", re.I)
NO_WAY = re.compile(r"\bno way\b", re.I)
SAME_ANSWER = re.compile(r"The same answer as the last", re.I)
WORD = re.compile(r"[a-z0-9]+")

PRIMARY = {"battle": ("arrows", "no_pp", "battle_won"), "stall": ("new_ground", "toward_target"),
           "other": ("new_ground", "toward_target")}
MEASURES = {"battle": ("valid", "arrows", "no_pp", "nothing_changed", "battle_won", "mentions", "mentions_a"),
            "stall": ("valid", "new_ground", "toward_target", "blocked", "no_way", "same_answer", "place_changed",
                      "mentions", "mentions_a"),
            "other": ("valid", "new_ground", "toward_target", "blocked", "no_way", "same_answer", "place_changed",
                      "mentions", "mentions_a")}
MEANS = {"battle": ("foe_hp_lost", "own_hp_lost", "prompt_tokens"), "stall": ("prompt_tokens",),
         "other": ("prompt_tokens",)}
BAR = 0.15
BAR_TEXT = ("Fixed before sampling: a large effect is a difference of at least 15 percentage points between A and B, "
            "or between A and C, in the share of a primary measure (battle: arrows, no_pp, battle_won; stall and "
            "other: new_ground, toward_target), with a paired sign test over turns at p < 0.05. Otherwise: no "
            "measurable effect at this size.")


# --- the C rule ---------------------------------------------------------------------------------------

def drop_reason(entry, turn: int) -> str | None:
    """Why arm C leaves ``entry`` out of the prompt of ``turn``: "buttons", "old", or None (kept)."""
    text = f"{entry.name}: {entry.text}"
    if BUTTON_PRESS.search(text) or BUTTON_SEQ.search(text):
        return "buttons"
    if turn - entry.changed > OLD_TURNS:
        return "old"
    return None


# --- the game's records ----------------------------------------------------------------------------------

def trial_of(run: str) -> Path:
    return ROOT / "runs" / run / "trial_1"


def load_game(runs: Sequence[str] = RUNS) -> dict[str, dict[int, dict[str, Any]]]:
    return {run: {r["turn"]: r for r in ps.load_records(trial_of(run))} for run in runs}


def checkpoints(trial: Path) -> list[tuple[int, Path]]:
    """``(turn, state)`` of every numbered checkpoint and of the run's start, by turn."""
    out = list(ps.logged_checkpoints(trial))
    kind, start, n = ps.start_source(trial)
    if kind == "checkpoint":
        out.append((n, start))
    return sorted(out)


def base_for(trial: Path, turn: int) -> tuple[int, Path]:
    """The latest checkpoint saved at the end of a turn before ``turn``."""
    found = [(t, p) for t, p in checkpoints(trial) if t <= turn - 1]
    if not found:
        raise ValueError(f"{trial}: no checkpoint before turn {turn}")
    return found[-1]


def stratum(rec: dict[str, Any]) -> str:
    f = rec.get("facts") or {}
    if f.get("mode") == "battle":
        return "battle"
    st = (rec.get("extra") or {}).get("stuck") or {}
    if {"area", "escalation"} & set(st.get("events") or []) or (st.get("turns_since_novelty") or 0) >= STALL_NOVELTY:
        return "stall"
    return "other"


def why_not(rec: dict[str, Any]) -> str | None:
    if rec.get("skipped"):
        return "skipped"
    if (rec.get("extra") or {}).get("operator") or rec.get("intervention"):
        return "operator"
    prompt = rec.get("prompt") or ""
    if f"\n## {KNOWN_TITLE}\n" not in prompt:
        return "no memory section"
    try:
        block = memory_block(ps.split_prompt(prompt).head)
    except ValueError as exc:
        return f"memory block: {exc}"
    if block[2].startswith(f"## {KNOWN_TITLE}\n(none)"):
        return "no entry shown"
    return None


def candidates(game: dict[str, dict[int, dict[str, Any]]]) -> dict[str, list[tuple[str, int]]]:
    out: dict[str, list[tuple[str, int]]] = {s: [] for s in STRATA}
    for run, recs in game.items():
        for t, rec in sorted(recs.items()):
            if why_not(rec) is None:
                out[stratum(rec)].append((run, t))
    return out


def bins_of(cands: Sequence[tuple[str, int]], n: int, seed: int = SELECT_SEED, name: str = "") -> list[list[tuple[str, int]]]:
    """``n`` bins of equal count in game order, each in a seeded random order."""
    rng = random.Random(f"{seed}:{name}")
    out = []
    for i in range(n):
        b = list(cands[len(cands) * i // n: len(cands) * (i + 1) // n])
        rng.shuffle(b)
        out.append(b)
    return out


# --- the memory block of a logged prompt ---------------------------------------------------------------

def memory_block(head: str) -> tuple[int, int, str]:
    """(start, end, text) of the entry sections in the prompt head before the screenshot. Raises
    ValueError when they are not one block of consecutive sections in the expected order."""
    start = head.find(f"\n\n## {KNOWN_TITLE}\n")
    if start < 0:
        raise ValueError("no matched-memory section")
    start += 2
    names = head.find(f"\n\n## {NAMES_TITLE}\n", start)
    if names < 0:
        raise ValueError("no names-only section")
    nxt = head.find("\n\n## ", names + 2)
    end = len(head) if nxt < 0 else nxt
    text = head[start:end]
    titles = re.findall(r"^## (.*)$", text, re.M)
    if titles not in ([KNOWN_TITLE, NAMES_TITLE], [KNOWN_TITLE, GUESS_TITLE, NAMES_TITLE]):
        raise ValueError(f"unexpected sections in the block: {titles}")
    return start, end, text


def head_with(head: str, block: str | None) -> str:
    """The head with its memory block replaced by ``block`` (None: removed with its separator)."""
    start, end, _ = memory_block(head)
    if block is not None:
        return head[:start] + block + head[end:]
    if end < len(head):
        return head[:start] + head[end + 2:]
    return head[:start - 2]


def section_body(head: str, title: str) -> str | None:
    m = re.search(rf"(?:^|\n\n)## {re.escape(title)}\n(.*?)(?=\n\n## |\Z)", head, re.S)
    return m.group(1) if m else None


def block_entries(block: str) -> dict[str, list[tuple[str, str]]]:
    """The entries a block shows: ``full`` (name, text) and ``names`` (name, "")."""
    out: dict[str, list[tuple[str, str]]] = {"full": [], "names": []}
    current = None
    for line in block.split("\n"):
        if line.startswith("## "):
            current = "names" if line == f"## {NAMES_TITLE}" else "full"
            continue
        if not line.startswith("- ") or current is None:
            continue
        if current == "names":
            out["names"].append((line[2:], ""))
        else:
            name, _, text = line[2:].partition(": ")
            out["full"].append((name, text))
    return out


# --- the knowledge base at a turn ----------------------------------------------------------------------

def _changes(rec: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    ex = rec.get("extra") or {}
    out = [("turn", c) for c in (ex.get("knowledge") or {}).get("changes") or []]
    refl = ex.get("reflection")
    if refl:
        out += [("refl", c) for c in refl.get("changes") or []]
    return out


def _apply(entries: dict[str, dict[str, Any]], c: dict[str, Any], away: dict[str, dict[str, Any]] | None = None) -> None:
    """``away``: the entries put away (``prompt.knowledge_full`` "archive", WP8.61)."""
    away = {} if away is None else away
    kind, name = c.get("kind"), c.get("name")
    if kind == "archived" and name in entries:
        away[name] = entries.pop(name)
    elif kind == "restored" and name in away:
        entries[name] = away.pop(name)
    elif kind in ("added", "replaced"):
        old = entries.get(name) or away.pop(name, None)
        e = {"name": name, "text": c["new"], "written": old["written"] if (old and kind == "replaced") else c["turn"],
             "changed": c["turn"]}
        if c.get("basis"):
            e["basis"] = c["basis"]
        if c.get("place"):
            e["place"] = c["place"]
        entries[name] = e
    elif kind == "deleted":
        entries.pop(name, None)
        away.pop(name, None)


def entries_at(trial: Path, recs: dict[int, dict[str, Any]], turn: int) -> dict[str, dict[str, Any]]:
    """The knowledge base's entries as the prompt of ``turn`` saw them: the base checkpoint's file, then the
    changes of every turn after it and before ``turn``, and of the reflections logged from the base turn on
    (a reflection logged in turn N's record runs at the start of turn N + 1)."""
    t0, p0 = base_for(trial, turn)
    data = json.loads(Path(str(p0) + ".knowledge.json").read_text(encoding="utf-8"))
    entries = {e["name"]: dict(e) for e in data.get("entries") or []}
    away = {e["name"]: dict(e) for e in data.get("archived") or []}
    for t in range(t0, turn):
        rec = recs.get(t)
        for src, c in _changes(rec) if rec else []:
            if (src == "turn" and t > t0) or src == "refl":
                _apply(entries, c, away)
    return entries


def check_reconstruction(trial: Path, recs: dict[int, dict[str, Any]]) -> tuple[int, int]:
    """(checkpoints whose ``.knowledge.json`` entries the rebuild gives exactly, checkpoints compared)."""
    cps = checkpoints(trial)
    ok = n = 0
    for (t0, _), (t1, p1) in zip(cps, cps[1:]):
        # the file saved at the end of turn t1: the prompt of t1's entries, then t1's own changes (its
        # record's reflection runs after the save)
        got = entries_at(trial, recs, t1)
        for src, c in _changes(recs.get(t1) or {}):
            if src == "turn":
                _apply(got, c)
        want = {e["name"]: e for e in json.loads(Path(str(p1) + ".knowledge.json").read_text(encoding="utf-8"))["entries"]}
        n += 1
        ok += got == want
    return ok, n


def entry_objects(entries: dict[str, dict[str, Any]]):
    from harness.core.memory import Entry
    return tuple(Entry(e["name"], e["text"], int(e["written"]), int(e["changed"]), e.get("basis"), e.get("place"))
                 for e in entries.values())


class _KB:
    """What ``select_knowledge`` reads of a knowledge base."""

    def __init__(self, entries):
        self.entries = tuple(entries)
        self._by = {e.name: e for e in self.entries}
        self.archived = ()
        self.goals = ()

    def get(self, name):
        return self._by.get(name)


def rebuild_block(entries, context: str, budget: int, recall: Sequence[str], goal_lines: Sequence[str]) -> str:
    from harness.core.prompt import _entry_sections, select_knowledge
    kb = _KB(entries)
    shown, others = select_knowledge(kb, context, budget, recall, show_place=True, goal_lines=list(goal_lines))
    return "\n\n".join(text for _key, text in _entry_sections(shown, others, KNOWN_TITLE, True))


def goal_lines_of(head: str) -> list[str]:
    """The goal lines as ``select_knowledge`` counted them: the goals section's body without the lines
    added after the selection (the "done" line, the "next" line)."""
    from harness.core.prompt import GOALS_DONE_LINE, NO_GOALS_LINE, NONE_MARKER
    body = section_body(head, "Your goals") or ""
    lines = []
    for line in body.split("\n"):
        if line in (GOALS_DONE_LINE, NO_GOALS_LINE, NONE_MARKER) or line.startswith("What you said you would do differently"):
            continue
        lines.append(line)
    # a goal's note is part of its line ("\n     (...)"), so the lines join back the same way
    joined: list[str] = []
    for line in lines:
        if line.startswith("     (") and joined:
            joined[-1] += "\n" + line
        else:
            joined.append(line)
    return joined


def context_of(config, head: str, map_text: str | None, prev: dict[str, Any] | None) -> str:
    """``knowledge_context`` of the turn, from the logged sections and the turn before's record."""
    from harness.core.prompt import NONE_MARKER, knowledge_context
    facts = section_body(head, "Facts")
    dialog = section_body(head, "Dialog")
    feedback, seen = None, ()
    if prev is not None:
        if prev.get("skipped"):
            from harness.core.reply import skipped_turn_text
            feedback = skipped_turn_text(prev.get("invalid_reason"), reply=prev.get("reply_raw"))
        else:
            feedback = prev.get("feedback") or ""
            note = (prev.get("extra") or {}).get("blocked_note")
            if note and config.help.action_feedback and config.help.tile_grid:
                feedback = f"{feedback} {note}"
            seen = tuple((prev.get("extra") or {}).get("seen_text") or ())
    obs = SimpleNamespace(facts_text=None if facts in (None, NONE_MARKER) else facts, map_text=map_text,
                          dialog_text=None if dialog in (None, NONE_MARKER) else dialog)
    return knowledge_context(config.help, obs, feedback, seen)


def recall_of(prev: dict[str, Any] | None) -> list[str]:
    if prev is None:
        return []
    return list(((prev.get("extra") or {}).get("knowledge") or {}).get("recall") or [])


# --- rebuilding a turn's state ----------------------------------------------------------------------------

class Replayer:
    """Replays a run's logged turns from its checkpoints, going on from where it stands when it can."""

    def __init__(self, rom: str, game: dict[str, dict[int, dict[str, Any]]], log: Callable[[str], None] = print):
        from harness.emu.bridge import MgbaBridge
        self.rom, self.game, self.log = rom, game, log
        self.bridge = MgbaBridge(rom)
        self.rp = None
        self.run: str | None = None
        self.base: int | None = None
        self.cur: int | None = None      # the turn whose start the replay stands at (not yet observed)
        self.bad: str | None = None
        self.feedback_differs: list[dict[str, Any]] = []
        self.acts = 0
        self.fail_at: dict[tuple[str, int], tuple[int, str]] = {}

    def _check(self, rec: dict[str, Any], obs) -> str | None:
        from harness.core.runner import _norm
        facts = _norm(obs.facts)
        if ps.facts_key(facts) != ps.facts_key(rec.get("facts") or {}):
            return ps.key_diff(rec.get("facts") or {}, facts)
        if ps.frame_matches(trial_of(self.run), rec["turn"], obs.screenshot) is False:
            return "the frame differs"
        return None

    def goto(self, run: str, turn: int):
        """The observation at the start of ``turn`` (checked against the log), or raise ValueError."""
        trial = trial_of(run)
        recs = self.game[run]
        b, path = base_for(trial, turn)
        known = self.fail_at.get((run, b))
        if known is not None and turn >= known[0]:
            raise ValueError(known[1])
        if not (self.run == run and self.base == b and self.bad is None and self.cur is not None and self.cur <= turn):
            self.rp = ps.Replay(self.rom, trial, bridge=self.bridge)
            self.cur = self.rp.from_checkpoint(path)
            self.run, self.base, self.bad = run, b, None
        while True:
            rec = recs.get(self.cur)
            why = "no record" if rec is None else None
            obs = None
            if why is None:
                obs = self.rp.adapter.observe()
                why = self._check(rec, obs)
            if why is not None:
                self.bad = f"turn {self.cur}: {why}"
                self.fail_at[(run, b)] = (self.cur, self.bad)
                raise ValueError(self.bad)
            if self.cur == turn:
                return obs
            result = self.rp.act(rec)
            self.acts += 1
            if result is not None and (result.feedback or "") != (rec.get("feedback") or ""):
                self.feedback_differs.append({"run": run, "turn": self.cur, "logged": rec.get("feedback"),
                                              "replayed": result.feedback})
            self.cur += 1

    def save(self, path: Path, turn: int) -> None:
        """The state the replay stands at (the start of ``turn``, already observed) as a checkpoint."""
        path.parent.mkdir(parents=True, exist_ok=True)
        self.rp.adapter.save_checkpoint(path)
        Path(str(path) + ".loop.json").write_text(json.dumps({"turn": turn - 1}) + "\n", encoding="utf-8")
        # the observation was read; the next goto in this run must not read it again
        rec = self.game[self.run][turn]
        result = self.rp.act(rec)
        self.acts += 1
        if result is not None and (result.feedback or "") != (rec.get("feedback") or ""):
            self.feedback_differs.append({"run": self.run, "turn": turn, "logged": rec.get("feedback"),
                                          "replayed": result.feedback})
        self.cur = turn + 1


def filter_block(block: str, keep: set[str]) -> str:
    """``block`` with every entry line whose name is not in ``keep`` taken out; an emptied known or names
    section reads "(none)" as the prompt would, an emptied guesses section goes."""
    from harness.core.prompt import NONE_MARKER
    sections: list[tuple[str, list[str]]] = []
    for line in block.split("\n"):
        if line.startswith("## "):
            sections.append((line, []))
        elif line.startswith("- "):
            name = line[2:].partition(": ")[0] if sections[-1][0] != f"## {NAMES_TITLE}" else line[2:]
            if name in keep:
                sections[-1][1].append(line)
        elif line and line != NONE_MARKER:
            sections[-1][1].append(line)
    out = []
    for title, lines in sections:
        if not lines:
            if title == f"## {GUESS_TITLE}":
                continue
            lines = [NONE_MARKER]
        out.append("\n".join([title, *lines]))
    return "\n\n".join(out)


def make_point(run: str, turn: int, strat: str, bin_no: int, game, obs, config) -> dict[str, Any]:
    """A point's description and its three memory blocks."""
    recs = game[run]
    rec = recs[turn]
    prev = recs.get(turn - 1)
    trial = trial_of(run)
    logged = ps.split_prompt(rec["prompt"])
    start, end, block_a = memory_block(logged.head)
    ents = entry_objects(entries_at(trial, recs, turn))
    names_logged = {n for kind in block_entries(block_a).values() for n, _ in kind}
    names_rebuilt = {e.name for e in ents}
    context = context_of(config, logged.head, getattr(obs, "map_text", None), prev)
    recall = recall_of(prev)
    goals = goal_lines_of(logged.head)
    budget = config.prompt.knowledge_shown_tokens
    rebuilt_a = rebuild_block(ents, context, budget, recall, goals)
    reasons = {e.name: drop_reason(e, turn) for e in ents}
    kept = [e for e in ents if reasons[e.name] is None]
    if rebuilt_a == block_a:
        method = "rematch"
        block_c = rebuild_block(kept, context, budget, recall, goals)
    else:
        method = "filter"
        block_c = filter_block(block_a, {e.name for e in kept})
    shown_a = block_entries(block_a)
    shown_c = block_entries(block_c)
    target_text = (rec.get("extra") or {}).get("target_text")
    calls = (rec.get("extra") or {}).get("model_calls") or []
    f = rec.get("facts") or {}
    return {
        "id": f"t{turn}", "run": run, "turn": turn, "stratum": strat, "bin": bin_no,
        "location": (rec.get("extra") or {}).get("location") or f.get("location"),
        "mode": f.get("mode"), "detail": f.get("mode_detail"), "position": ps.spot(f),
        "logged_actions": ps.actions_of(rec), "logged_reply": rec.get("reply_raw"),
        "logged_thinking_reason": (calls[0].get("thinking_reason") if calls else None),
        "logged_prompt_tokens": rec.get("prompt_tokens"),
        "target_text": target_text, "target_tile": ps.target_tile(target_text), "target_kind": ps.target_kind(target_text),
        "trial": str(trial.relative_to(ROOT)),
        "memory": {
            "entries_total": len(ents), "entries_named_in_prompt": len(names_logged),
            "names_match": names_logged == names_rebuilt, "a_rebuilt": rebuilt_a == block_a, "c_method": method,
            "dropped_buttons": sum(r == "buttons" for r in reasons.values()),
            "dropped_old": sum(r == "old" for r in reasons.values()),
            "kept": len(kept), "shown_full_a": len(shown_a["full"]), "shown_full_c": len(shown_c["full"]),
            "names_only_a": len(shown_a["names"]), "names_only_c": len(shown_c["names"]),
            "shown_a_old": sum(1 for n, _ in shown_a["full"] if reasons.get(n) == "old"),
            "shown_a_buttons": sum(1 for n, _ in shown_a["full"] if reasons.get(n) == "buttons"),
        },
        "blocks": {"A": block_a, "B": None, "C": block_c},
    }


REPLAY_CODE = {RUNS[0]: "d0d0d91"}
"""The harness commit a run's turns are replayed with when the current code no longer reproduces them (the
first run was played on d0d0d91; WP7.54 and WP7.55 changed walks there since). Exported with ``git archive``
into ``harness_<commit>/`` beside the points file; the second run reproduces with the current code."""


def build_phase(rom: str, config_of: Callable[[str], Any], game, n: int, states_dir: Path, run: str,
                log: Callable[[str], None] = print) -> dict[str, Any]:
    """For one run: in every bin, its candidates of this run in the bin's order until the first that
    reproduces; that one's point and state, and every failure before it."""
    cands = candidates(game)
    bins = {s: bins_of(cands[s], n, name=s) for s in STRATA}
    own = {(s, i): [c for c in bins[s][i] if c[0] == run] for s in STRATA for i in range(n)}
    pos = {key: 0 for key in own}
    done: set[tuple[str, int]] = set()
    tested: list[dict[str, Any]] = []
    rp = Replayer(rom, game, log)
    while True:
        todo = [(own[(s, i)][k][1], s, i) for (s, i), k in pos.items() if (s, i) not in done and k < len(own[(s, i)])]
        if not todo:
            break
        for t, s, i in sorted(todo):
            try:
                obs = rp.goto(run, t)
            except ValueError as exc:
                tested.append({"run": run, "turn": t, "stratum": s, "bin": i, "ok": False, "why": str(exc)})
                log(f"  {run[:15]} t{t} [{s}]: not reproduced ({exc})")
                pos[(s, i)] += 1
                continue
            point = make_point(run, t, s, i, game, obs, config_of(run))
            path = states_dir / f"{point['id']}.state"
            rp.save(path, t)
            point["state"] = str(path.relative_to(states_dir.parent))
            tested.append({"run": run, "turn": t, "stratum": s, "bin": i, "ok": True, "point": point})
            done.add((s, i))
            m = point["memory"]
            log(f"  {run[:15]} t{t} [{s}]: ok; {m['entries_total']} entries, A shows {m['shown_full_a']} in full, "
                f"C keeps {m['kept']} and shows {m['shown_full_c']} ({m['c_method']})")
    return {"run": run, "code": REPLAY_CODE.get(run, "current"), "tested": tested, "replayed_acts": rp.acts,
            "feedback_differs": rp.feedback_differs}


def merge_phases(game, n: int, phases: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Per bin, the first candidate in the bin's order that reproduced. Every candidate before it was tested
    by its run's phase (a phase stops in a bin only at its first success)."""
    cands = candidates(game)
    bins = {s: bins_of(cands[s], n, name=s) for s in STRATA}
    result = {(x["run"], x["turn"]): x for ph in phases for x in ph["tested"]}
    points, dropped = [], []
    for s in STRATA:
        for i in range(n):
            for c in bins[s][i]:
                x = result.get(c)
                if x is None:
                    raise ValueError(f"bin {s}/{i}: {c} was not tested")
                if x["ok"]:
                    points.append(x["point"])
                    break
                dropped.append({k: x[k] for k in ("run", "turn", "stratum", "bin", "why")})
    return {"made": _now(), "select_seed": SELECT_SEED, "n": n, "runs": list(RUNS),
            "replay_code": {r: REPLAY_CODE.get(r, "current") for r in RUNS},
            "candidates": {s: len(cands[s]) for s in STRATA},
            "points": sorted(points, key=lambda p: (p["stratum"], p["turn"])), "dropped": dropped,
            "replayed_acts": sum(ph["replayed_acts"] for ph in phases),
            "feedback_differs": [d for ph in phases for d in ph["feedback_differs"]]}


# --- executing and judging one reply ---------------------------------------------------------------------

def four_grams(text: str) -> set[tuple[str, ...]]:
    words = WORD.findall(text.casefold().replace("_", " "))
    return {tuple(words[i:i + 4]) for i in range(len(words) - 3)}


def mentions(words: str, entries: Sequence[tuple[str, str]]) -> bool:
    g = four_grams(words)
    if not g:
        return False
    return any(g & four_grams(f"{name} {text}") for name, text in entries)


class Executor:
    """Restores a point's state and executes a reply through a fresh ``Gen3Adapter``."""

    def __init__(self, rom: str):
        from harness.emu.bridge import MgbaBridge
        self.rom = rom
        self.bridge = MgbaBridge(rom)
        self._configs: dict[str, Any] = {}

    def config(self, point):
        if point["trial"] not in self._configs:
            self._configs[point["trial"]] = ps.run_config(ROOT / point["trial"])
        return self._configs[point["trial"]]

    def run(self, point: dict[str, Any], state: Path, presses: Sequence, logged_facts: dict[str, Any],
            coords: Sequence[tuple[int, int]] = ()) -> dict[str, Any]:
        """... ``coords``: tiles of this map whose planner steps from the player are also read before and
        after the act (``coord_steps``: "x,y" -> [before, after or None when the map changed])."""
        from harness.core.reply import action_json, actions_text
        from harness.core.runner import _norm
        rp = ps.Replay(self.rom, ROOT / point["trial"], self.config(point), bridge=self.bridge)
        rp.from_checkpoint(state)
        ad = rp.adapter
        obs = ad.observe()
        before = _norm(obs.facts)
        restore_ok = ps.facts_key(before) == ps.facts_key(logged_facts)
        stood = {(k, x, y) for k, m in ad.explorer.maps.items() for x, y in m.stood}
        target = tuple(point["target_tile"]) if point.get("target_tile") else None
        key0 = ps.map_key(before)
        b_steps = ps.Executor._steps(ad, before, target) if target else None
        c_before = {tuple(c): ps.Executor._steps(ad, before, tuple(c)) for c in coords}
        exits = {}
        if target and key0 in ad.explorer.maps:
            ex = ad.explorer.exit_at(key0, target)
            exits = {"target": ex.leads_key if ex else None,
                     "others": {e.leads_key for t, e in ad.explorer.maps[key0].exits.items()
                                if e.leads_key and tuple(t) != target}}
        try:
            act = ad.act(list(presses), **rp.act_kw)
            after = _norm(ad.observe().facts)
        except Exception as exc:   # a reply the adapter cannot run is a fault to report, not a crash
            return {"exec_error": f"{type(exc).__name__}: {exc}", "restore_ok": restore_ok}
        key1 = ps.map_key(after)
        changed = key1 != key0
        a_steps = ps.Executor._steps(ad, after, target) if target and not changed else None
        coord_steps = {f"{c[0]},{c[1]}": [b, ps.Executor._steps(ad, after, c) if not changed else None]
                       for c, b in c_before.items()}
        toward = None
        if target:
            if changed:
                if point.get("target_kind") in ("way_out", "elsewhere"):
                    toward = (key1 == exits["target"]) if exits.get("target") else (key1 not in exits.get("others", set()))
                else:
                    toward = False
            elif b_steps is not None and a_steps is not None:
                toward = a_steps < b_steps
        s1 = after.get("snapshot") or {}
        end = (key1, s1.get("x"), s1.get("y"))
        return {"actions": [action_json(a) for a in presses], "actions_text": actions_text(presses),
                "executed": [action_json(b) for b in act.executed], "feedback": act.feedback,
                "seen_text": list(act.seen_text), "stop_event": act.stop_event, "restore_ok": restore_ok,
                "before": before, "after": after, "end": list(end), "place_changed": changed,
                "new_ground": None not in end and end not in stood, "steps_before": b_steps, "steps_after": a_steps,
                "toward_target": toward, "coord_steps": coord_steps}


def _party_hp(f: dict[str, Any]) -> tuple[int, int]:
    party = [p for p in f.get("party") or [] if isinstance(p, dict)]
    return sum(p.get("hp") or 0 for p in party), sum(p.get("max_hp") or 0 for p in party)


def _foes(f: dict[str, Any]) -> dict[Any, tuple[int, int]]:
    return {b.get("battler"): (b.get("hp") or 0, b.get("max_hp") or 0)
            for b in (f.get("battle") or {}).get("battlers") or [] if b.get("side") == "opponent"}


def judge(point: dict[str, Any], parsed, ex: dict[str, Any] | None, shown: Sequence[tuple[str, str]],
          shown_a: Sequence[tuple[str, str]]) -> dict[str, Any]:
    """The measures of one reply (see the module docstring); None where a measure does not apply."""
    out: dict[str, Any] = {"valid": parsed is not None}
    if parsed is None:
        return out
    words = " ".join(x for x in (parsed.reasoning, parsed.comment or "", getattr(parsed, "next", None) or "") if x)
    out["mentions"] = mentions(words, shown)
    out["mentions_a"] = mentions(words, shown_a)
    if point["stratum"] == "battle" and point.get("detail") in BATTLE_MENUS:
        from harness.core.reply import action_json
        acts = [action_json(a) for a in parsed.presses]
        out["arrows"] = any((a.get("button") if isinstance(a, dict) else a) in ARROWS for a in acts)
    if ex is None or ex.get("exec_error"):
        return out
    fb = " ".join([ex.get("feedback") or ""])
    if point["stratum"] == "battle":
        b, a = ex["before"], ex["after"]
        out["no_pp"] = NO_PP.search(fb) is not None
        out["nothing_changed"] = NOTHING.search(fb) is not None
        ended = b.get("mode") == "battle" and a.get("mode") != "battle"
        won = ended and (a.get("snapshot") or {}).get("last_battle_outcome") == "won"
        out["battle_won"] = won
        fb_, fa = _foes(b), _foes(a)
        lost = []
        for k, (hp, mx) in fb_.items():
            if not mx:
                continue
            if won:
                lost.append(hp / mx)
            elif k in fa:
                lost.append(max(0, hp - fa[k][0]) / mx)
            elif ended:
                lost.append(0.0)
        out["foe_hp_lost"] = (sum(lost) / len(lost)) if lost else None
        hb, mb = _party_hp(b)
        ha, _ = _party_hp(a)
        out["own_hp_lost"] = (hb - ha) / mb if mb else None
    else:
        out["new_ground"] = bool(ex.get("new_ground"))
        out["toward_target"] = ex.get("toward_target")
        out["blocked"] = ex.get("stop_event") == "blocked"
        out["no_way"] = NO_WAY.search(fb) is not None
        out["same_answer"] = SAME_ANSWER.search(fb) is not None
        out["place_changed"] = bool(ex.get("place_changed"))
    return out


# --- the run ----------------------------------------------------------------------------------------------

def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _sha1_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _sha1(path: Path) -> str:
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()


def seeds_for(config, turn: int, n: int) -> list[int]:
    from harness.core.loop import call_seed
    return [call_seed(config.run.base_seed + SEED_OFFSET, turn, k) for k in range(n)]


class Probe:
    def __init__(self, config, config_path: Path, out: Path, points_data: dict[str, Any], *, samples: int,
                 resume: bool, log: Callable[[str], None] = print):
        self.config, self.config_path, self.out, self.log = config, Path(config_path), Path(out), log
        self.points = points_data["points"]
        self.game = load_game()
        if resume:
            if not self.out.exists():
                raise FileNotFoundError(f"{self.out}: nothing to resume")
            self.data = json.loads(self.out.read_text(encoding="utf-8"))
            for key, want in (("model", config.model.name), ("base_url", config.model.base_url)):
                if self.data.get(key) != want:
                    raise ValueError(f"{self.out} was made with {key} {self.data.get(key)!r}, CONFIG has {want!r}")
            dropped = [i for i in self.data["items"] if i.get("error")]
            self.data["items"] = [i for i in self.data["items"] if not i.get("error")]
            if dropped:
                log(f"resuming: {len(dropped)} failed requests will be sent again")
            self.samples = max(samples, self.data.get("samples", samples))
            self.data["samples"] = self.samples
        else:
            if self.out.exists():
                raise FileExistsError(f"{self.out} exists: pass --resume to go on with it, or another --json")
            self.samples = samples
            self.data = {"version": 1, "tool": "probe_memory", "made": _now(), "config_file": str(self.config_path),
                         "config_sha1": _sha1(self.config_path), "model": config.model.name,
                         "base_url": config.model.base_url, "provider": list(getattr(config.model, "provider", []) or []),
                         "samples": samples, "arms": list(ARMS), "bar": BAR_TEXT, "old_turns": OLD_TURNS,
                         "points_file": str(self.out.parent / "points.json"), "prompt_sha1": {}, "items": [],
                         "errors": 0}

    def record(self, p) -> dict[str, Any]:
        return self.game[p["run"]][p["turn"]]

    def prompt(self, p, arm: str, png: bytes | None):
        rec = self.record(p)
        logged = ps.split_prompt(rec["prompt"])
        head = logged.head if arm == "A" else head_with(logged.head, p["blocks"][arm])
        text = logged.text(head)
        return (ps.messages_for(logged, head, png) if png is not None else []), text

    def frame(self, p) -> bytes:
        rec = self.record(p)
        logged = ps.split_prompt(rec["prompt"])
        upscale = ps.run_config(ROOT / p["trial"]).prompt.upscale
        return sc.frame_png({"run": p["run"], "turn": p["turn"]}, ROOT / "runs", upscale, logged.image_size)

    def plan(self) -> list[tuple[dict[str, Any], str, int, int]]:
        out = []
        for p in self.points:
            seeds = seeds_for(self.config, p["turn"], self.samples)
            for arm in ARMS:
                for k, s in enumerate(seeds):
                    out.append((p, arm, k, s))
        return out

    def todo(self):
        done = {(i["point"], i["arm"], i["k"]) for i in self.data["items"]}
        return [t for t in self.plan() if (t[0]["id"], t[1], t[2]) not in done]

    def cost(self) -> float:
        return sum(float(i.get("cost_usd") or 0) for i in self.data["items"])

    def save(self) -> None:
        self.data["updated"] = _now()
        self.out.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.out.with_name(self.out.name + ".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        os.replace(tmp, self.out)

    def run(self, client, executor: Executor, cap: float) -> int:
        from harness.core.model_client import ModelError
        todo = self.todo()
        total = len(self.plan())
        self.log(f"{total - len(todo)} of {total} replies already in {self.out}; {len(todo)} to go; "
                 f"cost so far ${self.cost():.4f}, cap ${cap:.2f}")
        self.save()
        streak = 0
        frames: dict[str, bytes] = {}
        for n, (p, arm, k, seed) in enumerate(todo):
            if self.cost() >= cap:
                self.log(f"the logged cost reached ${self.cost():.4f}: stopping at the cap (go on with --resume and a higher --cap)")
                self.data["stopped_at_cap"] = _now()
                self.save()
                return 2
            rec = self.record(p)
            if p["id"] not in frames:
                frames = {p["id"]: self.frame(p)}
            messages, text = self.prompt(p, arm, frames[p["id"]])
            self.data["prompt_sha1"].setdefault(p["id"], {})[arm] = _sha1_text(text)
            item: dict[str, Any] = {"point": p["id"], "stratum": p["stratum"], "turn": p["turn"], "arm": arm, "k": k,
                                    "seed": seed}
            try:
                resp, notes = sc.ask(client, messages, seed=seed, thinking="off", config=self.config, log=self.log)
                streak = 0
                item.update(raw=resp.text, thinking=getattr(resp, "thinking", "") or "",
                            truncated=bool(getattr(resp, "truncated", False)),
                            prompt_tokens=getattr(resp, "prompt_tokens", None),
                            completion_tokens=getattr(resp, "completion_tokens", None),
                            latency_s=getattr(resp, "latency_s", None), cost_usd=getattr(resp, "cost_usd", None),
                            model_answered=getattr(resp, "model", None),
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
                ex = None
                if parsed is not None:
                    ex = executor.run(p, self.out.parent / p["state"], parsed.presses, rec.get("facts") or {})
                    item.update({k2: ex.get(k2) for k2 in ("actions", "actions_text", "executed", "feedback", "seen_text",
                                                          "stop_event", "end", "steps_before", "steps_after",
                                                          "restore_ok", "exec_error")})
                shown = block_entries(p["blocks"][arm])["full"] if p["blocks"][arm] else []
                shown_a = block_entries(p["blocks"]["A"])["full"]
                item["verdict"] = judge(p, parsed, ex, shown, shown_a)
            self.data["items"].append(item)
            self.save()
            v = item.get("verdict") or {}
            self.log(f"[{total - len(todo) + n + 1}/{total}] {p['id']} {p['stratum']} {arm} k{k}: "
                     + (f"ERROR {item['error']}" if item.get("error") else
                        f"{item.get('actions_text') or item.get('invalid_reason')} | "
                        + " ".join(f"{m}={v.get(m)}" for m in PRIMARY[p["stratum"]])
                        + f" | ${self.cost():.4f}"))
            if streak >= MAX_CONSECUTIVE_ERRORS:
                self.log(f"{streak} requests in a row failed: stopping. Go on with --resume.")
                return 1
        self.data["finished"] = _now()
        self.save()
        return 0


# --- the report -------------------------------------------------------------------------------------------

def _val(item: dict[str, Any], m: str):
    if m == "valid":
        return bool(item.get("verdict", {}).get("valid")) if not item.get("error") else None
    if m == "prompt_tokens":
        return item.get("prompt_tokens")
    return (item.get("verdict") or {}).get(m)


def _fmt(k: int, n: int) -> str:
    if n == 0:
        return "-"
    lo, hi = ps.wilson(k, n)
    return f"{k}/{n} {k / n:.0%} [{lo:.0%},{hi:.0%}]"


def turn_sign(items: Sequence[dict[str, Any]], m: str, arm: str, base: str = "A") -> dict[str, Any]:
    """Over turns: + when ``arm`` had the measure on a larger share of its samples than ``base``."""
    by: dict[tuple[str, str], list[bool]] = collections.defaultdict(list)
    for i in items:
        v = _val(i, m)
        if v is not None:
            by[(i["point"], i["arm"])].append(bool(v))
    plus = minus = same = 0
    for (pt, a), vals in by.items():
        if a != base or (pt, arm) not in by:
            continue
        x, y = sum(vals) / len(vals), sum(by[(pt, arm)]) / len(by[(pt, arm)])
        plus += y > x
        minus += y < x
        same += y == x
    return {"plus": plus, "minus": minus, "same": same, "p": ps.sign_test(plus, minus)}


def share_of(items, m, arm):
    vals = [_val(i, m) for i in items if i["arm"] == arm]
    vals = [v for v in vals if v is not None]
    return sum(bool(v) for v in vals), len(vals)


def format_report(data: dict[str, Any], points: Sequence[dict[str, Any]]) -> str:
    items = [i for i in data["items"] if not i.get("error")]
    lines = [BAR_TEXT, ""]
    verdict = []
    for s in STRATA:
        si = [i for i in items if i["stratum"] == s]
        if not si:
            continue
        pts = sorted({i["point"] for i in si})
        lines.append(f"== {s}: {len(pts)} turns, {len(si)} replies")
        lines.append(f"{'measure':<16}" + "".join(f"{a:>24}" for a in ARMS))
        for m in MEASURES[s]:
            lines.append(f"{m:<16}" + "".join(f"{_fmt(*share_of(si, m, a)):>24}" for a in ARMS))
        for m in MEANS[s]:
            row = []
            for a in ARMS:
                vals = [_val(i, m) for i in si if i["arm"] == a]
                vals = [v for v in vals if v is not None]
                row.append(f"{(sum(vals) / len(vals)) if vals else float('nan'):>24.3f}" if m != "prompt_tokens"
                           else f"{(sum(vals) / len(vals)) if vals else float('nan'):>24.0f}")
            lines.append(f"{'mean ' + m:<16}" + "".join(row))
        lines.append("Arm minus A, share in percentage points (turns +/-/=, sign test p):")
        for arm in ("B", "C"):
            parts = []
            for m in MEASURES[s]:
                if m == "mentions":
                    continue
                ka, na = share_of(si, m, "A")
                kb, nb = share_of(si, m, arm)
                if not na or not nb:
                    continue
                d = kb / nb - ka / na
                t = turn_sign(si, m, arm)
                parts.append(f"{m} {d * 100:+.0f} (+{t['plus']}/-{t['minus']}/={t['same']}, p {t['p']:.2f})")
                if m in PRIMARY[s]:
                    hit = abs(d) >= BAR and t["p"] < 0.05
                    verdict.append((s, arm, m, d, t["p"], hit))
            lines.append(f"  {arm}: " + "; ".join(parts))
        lines.append("")
    hits = [v for v in verdict if v[5]]
    lines.append("Against the bar: " + ("; ".join(f"{s} {arm}-A {m} {d * 100:+.0f} (p {p:.3f})" for s, arm, m, d, p, _ in hits)
                                        + " -> a large effect" if hits else "no difference of 15 points or more with "
                                        "p < 0.05 on a primary measure -> no measurable effect at this size."))
    near = [v for v in verdict if not v[5] and abs(v[3]) >= 0.10]
    if near:
        lines.append("10 points or more but under the bar: " + "; ".join(
            f"{s} {arm}-A {m} {d * 100:+.0f} (p {p:.2f})" for s, arm, m, d, p, _ in near))
    if points:
        mem = [p["memory"] for p in points]
        lines.append("")
        lines.append(f"Memory per turn (means over {len(points)} turns): {sum(m['entries_total'] for m in mem) / len(mem):.0f} "
                     f"entries; A shows {sum(m['shown_full_a'] for m in mem) / len(mem):.1f} in full; C keeps "
                     f"{sum(m['kept'] for m in mem) / len(mem):.1f} (dropped {sum(m['dropped_buttons'] for m in mem) / len(mem):.1f} "
                     f"for buttons, {sum(m['dropped_old'] for m in mem) / len(mem):.1f} as old) and shows "
                     f"{sum(m['shown_full_c'] for m in mem) / len(mem):.1f} in full; C rebuilt by the matcher on "
                     f"{sum(m['c_method'] == 'rematch' for m in mem)} turns, filtered on {sum(m['c_method'] == 'filter' for m in mem)}.")
    cost = sum(float(i.get("cost_usd") or 0) for i in data["items"])
    toks = [i.get("prompt_tokens") for i in items if i.get("prompt_tokens")]
    pending = sum(1 for i in data["items"] if i.get("error"))
    lines.append(f"Replies {len(items)} ({data.get('errors', 0)} requests failed along the way, {pending} still failed); "
                 f"logged cost ${cost:.4f}; "
                 f"mean prompt tokens {sum(toks) / len(toks):.0f}." if toks else f"Replies {len(items)}.")
    bad = [i for i in items if i.get("restore_ok") is False]
    if bad:
        lines.append(f"{len(bad)} replies were executed from a state that did not match the log.")
    errs = [i for i in items if i.get("exec_error")]
    if errs:
        lines.append(f"{len(errs)} replies could not be executed: " + "; ".join(sorted({i['exec_error'][:80] for i in errs})[:3]))
    left = len(points) * len(ARMS) * data.get("samples", 0) - len(items)
    if left > 0:
        lines.append(f"{left} replies not in yet (go on with --resume).")
    return "\n".join(lines)


# --- commands ----------------------------------------------------------------------------------------------

def _rom() -> str:
    rom = os.environ.get("POKEMON_ROM") or str(ROOT / "Pokemon Fire Red.gba")
    if not Path(rom).exists():
        raise FileNotFoundError("no ROM: set POKEMON_ROM")
    return rom


def load_points(out: Path, n: int, log=print) -> dict[str, Any]:
    path = out.parent / "points.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("n") != n:
            raise ValueError(f"{path} was made with --n {data.get('n')}, not {n}")
        return data
    import subprocess
    game = load_game()
    t0 = time.time()
    phases = []
    for run in RUNS:
        ppath = out.parent / f"phase_{run[:15]}.json"
        if not ppath.exists():
            env = dict(os.environ, POKEMON_ROM=_rom())
            commit = REPLAY_CODE.get(run)
            if commit:
                code = out.parent / f"harness_{commit}"
                if not (code / "harness").exists():
                    code.mkdir(parents=True, exist_ok=True)
                    archive = subprocess.run(["git", "-C", str(ROOT), "archive", commit, "harness"], check=True,
                                             capture_output=True).stdout
                    subprocess.run(["tar", "-x", "-C", str(code)], input=archive, check=True)
                env["PROBE_HARNESS"] = str(code)
            log(f"building the turns of {run[:15]} with the harness at {commit or 'the current code'}")
            subprocess.run([sys.executable, str(Path(__file__).resolve()), "--phase", run, "--n", str(n),
                            "--json", str(out), "-"], env=env, check=True)
        phases.append(json.loads(ppath.read_text(encoding="utf-8")))
    data = merge_phases(game, n, phases)
    data["seconds"] = round(time.time() - t0, 1)
    for run in RUNS:
        ok, k = check_reconstruction(trial_of(run), game[run])
        data.setdefault("kb_check", {})[run] = [ok, k]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    log(f"wrote {len(data['points'])} turns to {path} ({data['seconds']} s, {len(data['dropped'])} candidates not reproduced)")
    return data


def dry_run(config, out: Path, points_data: dict[str, Any], samples: int) -> int:
    from harness.core.model_client import ModelClient
    points = points_data["points"]
    game = load_game()
    print(f"candidates: {points_data['candidates']}; chosen: "
          + ", ".join(f"{s} {sum(p['stratum'] == s for p in points)}" for s in STRATA)
          + f"; not reproduced and replaced: {len(points_data['dropped'])}; replayed acts {points_data['replayed_acts']}, "
          f"feedback differing in words on {len(points_data['feedback_differs'])}")
    print(f"knowledge rebuild check: {points_data.get('kb_check')}")
    for s in STRATA:
        print(f"{s}: " + " ".join(p["id"] for p in points if p["stratum"] == s))
    methods = collections.Counter(p["memory"]["c_method"] for p in points)
    print(f"C method: {dict(methods)}; names in the prompt match the rebuilt base on "
          f"{sum(p['memory']['names_match'] for p in points)} of {len(points)}")
    print("kept by C per turn: " + " ".join(f"{p['id']}:{p['memory']['kept']}/{p['memory']['entries_total']}" for p in points))
    # one prompt, three ways
    ex = next((p for p in points if p["stratum"] == "battle" and p["memory"]["shown_full_a"] != p["memory"]["shown_full_c"]),
              points[0])
    rec = game[ex["run"]][ex["turn"]]
    logged = ps.split_prompt(rec["prompt"])
    for arm in ARMS:
        head = logged.head if arm == "A" else head_with(logged.head, ex["blocks"][arm])
        s0 = max(0, logged.head.find("## Goals you set aside"))
        print(f"\n---- {ex['id']} ({ex['stratum']}, {ex['location']}) arm {arm}: {len(head)} chars of head, "
              f"~{(len(logged.text(head)) + 3) // 4} text tokens; the part from the goals set aside to the history:")
        a = head.find("## Goals you set aside")
        b = head.find("## Recent turns")
        print(head[a if a >= 0 else 0: b if b >= 0 else None])
    toks = {a: [] for a in ARMS}
    for p in points:
        r = game[p["run"]][p["turn"]]
        lg = ps.split_prompt(r["prompt"])
        for a in ARMS:
            head = lg.head if a == "A" else head_with(lg.head, p["blocks"][a])
            toks[a].append((len(lg.text(head)) + 3) // 4)
    calls = len(points) * len(ARMS) * samples
    print("\nmean text tokens (chars/4) per arm: " + ", ".join(f"{a} {sum(v) / len(v):.0f}" for a, v in toks.items()))
    env = getattr(config.model, "api_key_env", "") or ""
    if env and not os.environ.get(env):
        os.environ[env] = "dry-run-placeholder"   # the request is only built here, never sent
    opts = ModelClient(config.model).build_request([{"role": "user", "content": "x"}], seed=0, thinking="off")
    opts.pop("messages", None)
    print(f"request options: {json.dumps(opts, sort_keys=True)}")
    print(f"{len(points)} turns x {len(ARMS)} arms x {samples} samples = {calls} calls; at about ${COST_PER_CALL} a call, "
          f"about ${calls * COST_PER_CALL:.2f}.")
    return 0


def main(argv: list[str] | None = None, *, client=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("config")
    parser.add_argument("--n", type=int, default=50, help="turns per stratum")
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--json", default=str(DEFAULT_OUT))
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--cap", type=float, default=1.00, help="stop when the logged cost reaches this many dollars")
    parser.add_argument("--phase", help=argparse.SUPPRESS)   # internal: build one run's turns (see load_points)
    args = parser.parse_args(argv)
    if args.phase:
        out = Path(args.json)
        game = load_game()
        config = ps.run_config(trial_of(args.phase))
        import harness
        print(f"phase {args.phase[:15]}: harness from {Path(harness.__file__).parent}", flush=True)
        data = build_phase(_rom(), lambda run: config, game, args.n, out.parent / "states", args.phase,
                           log=lambda s: print(s, flush=True))
        (out.parent / f"phase_{args.phase[:15]}.json").write_text(
            json.dumps(data, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        return 0
    from harness.core.config import load_config
    config_path = Path(args.config)
    config = load_config(config_path)
    out = Path(args.json)
    if args.report:
        data = json.loads(out.read_text(encoding="utf-8"))
        pts = json.loads((out.parent / "points.json").read_text(encoding="utf-8"))["points"]
        print(format_report(data, pts))
        return 0
    points_data = load_points(out, args.n)
    if args.dry_run:
        return dry_run(config, out, points_data, args.samples)
    probe = Probe(config, config_path, out, points_data, samples=args.samples, resume=args.resume)
    if client is None:
        from harness.core.model_client import ModelClient
        client = ModelClient(config.model)
    code = probe.run(client, Executor(_rom()), args.cap)
    print()
    print(format_report(probe.data, points_data["points"]))
    print(f"\nwrote {out}")
    return code


if __name__ == "__main__":
    sys.exit(main())
