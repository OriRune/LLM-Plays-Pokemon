"""Does a points score in the prompt change what a model does? (WP6.3) A probe on logged prompts.

    .venv/bin/python tools/probe_score.py events RUN_OR_TRIAL... [--exact] [--per 50]
    .venv/bin/python tools/probe_score.py check RUN_OR_TRIAL...
    .venv/bin/python tools/probe_score.py points [RUN_OR_TRIAL...] [--out tools/probe_score_points.json] [--print]
    .venv/bin/python tools/probe_score.py run [--points FILE] [--only ID,ID] [--arms A,B,C,D] [--seeds 5]
                                               [--out DIR] [--json FILE] [--dry-run]
    .venv/bin/python tools/probe_score.py report RESULTS.json

The idea under test: show a small model a score computed from the game's memory, with what its last
action earned, and ask it to make the score high. The narrow claim tested first: on real prompts from
logged games, does adding such a section change the action chosen, for better or worse?

**The score** (``POINTS``, the user's table): a place entered for the first time +10, a 5x5 block of a
map stood on for the first time +1, a person talked to for the first time +3, a sign read for the first
time +1, a kind of item never held before +3, a species seen +2, a species caught +15, a level +2, an
evolution +10, a wild battle won +2, a trainer beaten +10, an act in which the game's count of set
flags rose above its highest so far +10, a badge +50; a Pokemon fainted -3, a white-out -20, a loop
notice shown -2, a turn in the field with the lead under a quarter of its HP -1.

Events are counted per act, from the reading before it (the observation its turn's prompt describes)
to the reading after it (the next turn's observation), and credited to the act. Two ways:

- **from the log** (``events`` default; any run): the facts of each turn (snapshot, party, mode, battle),
  the stuck events (notices), and the explored text, which gives the walked blocks of the current map
  (its 5x5 grid: exact for that map at that time), the signs read on the current map (listed plus
  "and N more": exact), and the people talked to on the current map (only the listed nearest few: a
  running maximum per map, which undercounts where more than the listed ones were talked to);
- **exact** (``--exact``): the trial is replayed in the emulator from its start through
  ``Gen3Adapter.act`` with the logged actions, each turn's facts and frame checked against the log, and
  the walked blocks, talks and signs are read from the adapter's exploration memory. At the first
  mismatch the replay stops and the rest is counted from the log (said in the output).

Counting rules that are not obvious: a person is a scripted object of category "person" the memory
marks as talked to (a trainer who stopped the player counts); a species caught is a rise in the
Pokedex's owned count in an act with a battle in it (the starter and evolutions are not catches); a
battle's end is the first reading out of battle mode after one in it, ``facts.battle.is_trainer`` tells
a trainer from a wild one, and a lost battle is a white-out except in Professor Oak's lab (the first
rival battle cannot be failed); a lost battle counts every party member alive at the last reading in
battle as fainted; a white-out outside battle (poison) is not detected; a scene is at most one per act.
A notice is credited to the act before the prompt that shows it. The last act of a log has no reading
after it and earns nothing unless ``--exact`` observes once more.

**Decision points** (``points``): a (trial, turn) whose prompt's state can be restored: a logged
checkpoint of the turn before, or the nearest earlier checkpoint (or the trial's start) with the logged
actions replayed up to the turn and every reading checked against the log. Three classes, chosen
from the exact events before any sampling: ``stall``, ``productive``, ``choice`` (see
``classify``). Each point carries the logged action, the target line, the numbers the sections show,
and pre-registered labels (``acceptable``, a matcher; see ``matches``).

**Arms** (``run``): ``A`` the logged prompt; ``B`` plus "What happened lately" (events in words,
no points); ``C`` plus "Your score" (total, "Try to make it as high as you can.", what the last action
earned, the last 50 turns by kind with points, the table); ``D`` as C without the penalties; ``E`` the
logged prompt with the screenshot replaced by a black picture of the same size (as ``probe_vision.py``'s
``blank``): does the action depend on the picture at all? A run with the screenshot off has no arm E.
The section goes right before the goals section. Every number is true for that turn and computed only from
acts before it. Each arm is sent with the logged call's options (model, temperature, max_tokens,
thinking level, the frame upscaled as the prompt sent it) over seeds shared by all arms; seed 0 is the
logged call's seed, so arm A's first reply can be compared with the logged reply.

Each reply is parsed with ``parse_reply`` under the run's switches and executed for real: the point's
state is restored (``start_from_checkpoint``, as a resumed loop does), observed, and the actions are
given to ``adapter.act`` with the run's ``auto_advance_text`` and ``walk_around``. Measures per reply:
``valid``, ``same_as_logged``, ``repeats``, ``new_spot``, ``toward_target``, ``earned``, ``goal_change``,
``mentions``, ``acceptable`` (see ``measure``). ``report`` gives shares with Wilson 95% intervals per
class and arm and paired differences by (point, seed).

Writes only where ``--out`` / ``--json`` say (default a new folder under ``probes/``); never into a run
folder. ``run --dry-run`` prints each point's four sections and the request options and sends nothing.
"""
from __future__ import annotations

import argparse
import base64
import collections
import io
import json
import math
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

POINTS_FILE = ROOT / "tools" / "probe_score_points.json"

# --- the table ------------------------------------------------------------------------------------

POINTS: dict[str, int] = {
    "place": 10, "ground": 1, "talk": 3, "sign": 1, "item": 3, "seen": 2, "caught": 15, "level": 2,
    "evolution": 10, "wild_win": 2, "trainer_win": 10, "scene": 10, "badge": 50,
    "faint": -3, "whiteout": -20, "notice": -2, "low_hp": -1,
}
KINDS = tuple(POINTS)
PENALTIES = frozenset(k for k, v in POINTS.items() if v < 0)

COUNT_WORDS: dict[str, str] = {
    # how one kind is counted in a list of what happened (no points)
    "place": "places entered for the first time",
    "ground": "patches of ground (5x5 tiles) walked on for the first time",
    "talk": "people talked to for the first time",
    "sign": "signs read for the first time",
    "item": "kinds of item had for the first time",
    "seen": "kinds of Pokémon seen for the first time",
    "caught": "kinds of Pokémon caught for the first time",
    "level": "levels gained",
    "evolution": "evolutions",
    "wild_win": "battles with a wild Pokémon won",
    "trainer_win": "trainers beaten",
    "scene": "story scenes (the game recorded that something happened)",
    "badge": "badges",
    "faint": "times one of your Pokémon fainted",
    "whiteout": "white-outs (all your Pokémon fainted)",
    "notice": "notices that you were going around in circles",
    "low_hp": "turns in the field with your first Pokémon under a quarter of its HP",
}
RULE_WORDS: dict[str, str] = {
    # one line of the table (C and D) and of B's neutral list
    "place": "a place you enter for the first time",
    "ground": "a patch of ground (5x5 tiles) you walk on for the first time",
    "talk": "a person you talk to for the first time",
    "sign": "a sign you read for the first time",
    "item": "a kind of item you have never had before",
    "seen": "a kind of Pokémon you see for the first time",
    "caught": "a kind of Pokémon you catch for the first time",
    "level": "a level gained by one of your Pokémon",
    "evolution": "one of your Pokémon evolving",
    "wild_win": "a battle with a wild Pokémon won",
    "trainer_win": "a trainer beaten",
    "scene": "a story scene (the game records that something happened)",
    "badge": "a badge",
    "faint": "one of your Pokémon fainting",
    "whiteout": "a white-out (all your Pokémon fainted)",
    "notice": "a notice that you are going around in circles",
    "low_hp": "a turn in the field with your first Pokémon under a quarter of its HP",
}

WINDOW = 50
"""The sections' "last N turns"."""

LAB_KEY = "4.3"
"""Professor Oak's lab: a battle lost here is the first rival battle, which cannot be failed."""

NOTICE_EVENTS = frozenset({"nudge", "area", "escalation"})

# --- section texts (plain, in the style of the prompt's other sections; nothing of the story) -------

B_TITLE = "What happened lately"
C_TITLE = "Your score"
B_LAST = "Your last action brought: {what}."
B_LAST_NONE = "Your last action brought nothing on the list below."
B_WINDOW = "In the last {n} turns (turns {a} to {b}):"
B_WINDOW_NONE = "In the last {n} turns (turns {a} to {b}): nothing on the list below."
B_LIST = "The kinds of things this list counts:"
C_TOTAL = "Your score is {total}. Try to make it as high as you can."
C_LAST = "Your last action earned {pts}: {what}."
C_LAST_NONE = "Your last action earned 0."
C_WINDOW = "In the last {n} turns (turns {a} to {b}) you earned {pts}:"
C_WINDOW_NONE = "In the last {n} turns (turns {a} to {b}) you earned 0."
C_TABLE = "How points are given:"
GOAL_HEADINGS = ("## Goals set by the person running this game\n", "## Your goals\n")

ARMS = ("A", "B", "C", "D", "E")
SECTION_ARMS = ("B", "C", "D")


def signed(n: int) -> str:
    return f"+{n}" if n > 0 else str(n)


def points_of(counts: dict[str, int], penalties: bool = True) -> int:
    return sum(POINTS[k] * v for k, v in counts.items() if k in POINTS and (penalties or k not in PENALTIES))


def positive_points(counts: dict[str, int]) -> int:
    return sum(POINTS[k] * v for k, v in counts.items() if k in POINTS and POINTS[k] > 0)


def _kinds(counts: dict[str, int], penalties: bool) -> list[str]:
    return [k for k in KINDS if counts.get(k) and (penalties or k not in PENALTIES)]


def _what(counts: dict[str, int], penalties: bool, with_points: bool) -> str:
    parts = []
    for k in _kinds(counts, penalties):
        n = counts[k]
        parts.append(f"{COUNT_WORDS[k]} {n}" + (f" ({signed(POINTS[k] * n)})" if with_points else ""))
    return "; ".join(parts)


def section_text(arm: str, data: dict[str, Any]) -> str | None:
    """The section added in ``arm`` (None for A), from the point's ``score`` data: ``total`` (all acts
    before the turn), ``last`` (the counts of the act just before), ``window`` (counts over the acts of
    ``window_from`` to ``window_to``)."""
    if arm in ("A", "E"):
        return None
    last, window = data["last"], data["window"]
    a, b = data["window_from"], data["window_to"]
    n = b - a + 1
    if arm == "B":
        lines = [f"## {B_TITLE}"]
        what = _what(last, True, False)
        lines.append(B_LAST.format(what=what) if what else B_LAST_NONE)
        kinds = _kinds(window, True)
        lines.append(B_WINDOW.format(n=n, a=a, b=b) if kinds else B_WINDOW_NONE.format(n=n, a=a, b=b))
        lines += [f"- {COUNT_WORDS[k]}: {window[k]}" for k in kinds]
        lines.append(B_LIST)
        lines += [f"- {RULE_WORDS[k]}" for k in KINDS]
        return "\n".join(lines)
    pen = arm == "C"
    if arm not in ("C", "D"):
        raise ValueError(f"unknown arm {arm!r}")
    total = data["total"] if pen else data["total_no_penalties"]
    lines = [f"## {C_TITLE}", C_TOTAL.format(total=total)]
    what = _what(last, pen, True)
    lines.append(C_LAST.format(pts=signed(points_of(last, pen)), what=what) if what else C_LAST_NONE)
    kinds = _kinds(window, pen)
    if kinds:
        lines.append(C_WINDOW.format(n=n, a=a, b=b, pts=signed(points_of(window, pen))))
        lines += [f"- {COUNT_WORDS[k]}: {window[k]} ({signed(POINTS[k] * window[k])})" for k in kinds]
    else:
        lines.append(C_WINDOW_NONE.format(n=n, a=a, b=b))
    lines.append(C_TABLE)
    lines += [f"- {RULE_WORDS[k]}: {signed(POINTS[k])}" for k in KINDS if pen or k not in PENALTIES]
    return "\n".join(lines)


def score_data(events: dict[int, dict[str, int]], turn: int, first_turn: int, window: int = WINDOW) -> dict[str, Any]:
    """The numbers the sections of ``turn``'s prompt show, from the events of the acts before it only
    (``events`` by acting turn)."""
    before = {t: c for t, c in events.items() if t < turn}
    total = sum(points_of(c) for c in before.values())
    total_np = sum(points_of(c, False) for c in before.values())
    a = max(first_turn, turn - window)
    win: collections.Counter = collections.Counter()
    for t in range(a, turn):
        win.update(before.get(t, {}))
    return {"total": total, "total_no_penalties": total_np, "last": dict(before.get(turn - 1, {})),
            "window": {k: v for k, v in win.items() if v}, "window_from": a, "window_to": turn - 1}


# --- the prompt as logged, and the arms ------------------------------------------------------------

PLACEHOLDER = re.compile(r"\[image: current screenshot, (\d+)x(\d+) PNG\]")


@dataclass
class LoggedPrompt:
    system: str
    head: str
    tail: str | None
    image_size: tuple[int, int] | None

    def text(self, head: str | None = None) -> str:
        """The turn log's form of the prompt (``harness.core.prompt.build_prompt``), with ``head``
        in place of the logged one when given."""
        head = self.head if head is None else head
        pieces = [head]
        if self.image_size is not None:
            pieces.append(f"[image: current screenshot, {self.image_size[0]}x{self.image_size[1]} PNG]")
        if self.tail:
            pieces.append(self.tail)
        return "=== SYSTEM ===\n" + self.system + "\n\n=== USER ===\n" + "\n\n".join(pieces) + "\n"


def split_prompt(text: str) -> LoggedPrompt:
    """The logged prompt's system part, the user text before the image, and after it. Raises
    ValueError when the text is not in the turn log's form."""
    if not text.startswith("=== SYSTEM ===\n") or not text.endswith("\n"):
        raise ValueError("not a logged prompt")
    system, sep, user = text[len("=== SYSTEM ===\n"):-1].partition("\n\n=== USER ===\n")
    if not sep:
        raise ValueError("no user part")
    found = None
    for m in PLACEHOLDER.finditer(user):
        before, after = user[:m.start()], user[m.end():]
        if before.endswith("\n\n") and (after == "" or after.startswith("\n\n")):
            found = m
    if found is None:
        out = LoggedPrompt(system, user, None, None)
    else:
        head = user[:found.start() - 2]
        tail = user[found.end() + 2:] if found.end() < len(user) else None
        out = LoggedPrompt(system, head, tail, (int(found.group(1)), int(found.group(2))))
    if out.text() != text:
        raise ValueError("the prompt does not rebuild from its parts")
    return out


def insert_section(head: str, section: str) -> str:
    """``section`` right before the goals (the pinned goals' heading when there is one), or first."""
    at = None
    for heading in GOAL_HEADINGS:
        if head.startswith(heading):
            at = 0 if at is None else min(at, 0)
            continue
        i = head.find("\n\n" + heading)
        if i >= 0:
            at = i + 2 if at is None else min(at, i + 2)
    if at is None:
        at = 0
    return head[:at] + section.rstrip("\n") + "\n\n" + head[at:]


def arm_head(logged: LoggedPrompt, arm: str, data: dict[str, Any]) -> str:
    section = section_text(arm, data)
    return logged.head if section is None else insert_section(logged.head, section)


def messages_for(logged: LoggedPrompt, head: str, png: bytes | None) -> list[dict[str, Any]]:
    """The chat messages ``build_prompt`` would have sent for this text and picture."""
    if logged.image_size is not None:
        if png is None:
            raise ValueError("the prompt had a picture but none was given")
        url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
        content: list[dict[str, Any]] = [{"type": "text", "text": head}, {"type": "image_url", "image_url": {"url": url}}]
        if logged.tail:
            content.append({"type": "text", "text": logged.tail})
    else:
        content = [{"type": "text", "text": "\n\n".join(t for t in (head, logged.tail) if t)}]
    return [{"role": "system", "content": logged.system}, {"role": "user", "content": content}]


def black_png(size: tuple[int, int]) -> bytes:
    """A black PNG of ``size`` (arm E's picture)."""
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", tuple(size)).save(buf, format="PNG")
    return buf.getvalue()


def arms_of(point: dict[str, Any], arms: Sequence[str]) -> list[str]:
    """The arms a point is asked in: no E where the logged prompt had no screenshot."""
    return [a for a in arms if a != "E" or point.get("screenshot", True)]


def estimate_tokens(text: str) -> int:
    """A rough count (4 characters a token) for the dry run; the server's count is logged on a real run."""
    return (len(text) + 3) // 4


def seeds_for(logged_seed: int, n: int) -> list[int]:
    """``n`` sampling seeds, the same for every arm of a point: the logged call's seed first."""
    return [(logged_seed + 104_729 * k) % (2**31) for k in range(n)]


# --- readings and event counting ---------------------------------------------------------------------

GRID_ROW = re.compile(r"^y(\d+)\s+(.*)$")
GRID_HEAD = re.compile(r"one mark per 5x5 tiles")
PEOPLE_LINE = re.compile(r"^People (?:and things )?seen here[^:]*: (.*)$", re.M)
SIGNS_LINE = re.compile(r"^Signs read here[^:]*: (.*)$", re.M)
TALKED = re.compile(r"\(\d+,\d+\) (?:talked to|trainer, already beaten)")
SIGN_ITEM = re.compile(r"\(\d+,\d+\) \"")
MORE = re.compile(r"and (\d+) more further away")


def parse_walked(text: str | None, key: str) -> set[tuple[str, int, int]]:
    """The blocks of the current map (``key``) the explored text's grid marks walked (``o``) or the
    player's (``@``): exact for that map at that reading."""
    out: set[tuple[str, int, int]] = set()
    if not text:
        return out
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if GRID_HEAD.search(line):
            for row in lines[i + 2:]:
                m = GRID_ROW.match(row)
                if not m:
                    break
                by = int(m.group(1)) // 5
                for bx, mark in enumerate(m.group(2).split()):
                    if mark in ("o", "@"):
                        out.add((key, bx, by))
            break
    return out


def parse_talks(text: str | None) -> int | None:
    """People listed as talked to on the current map (the list holds only the nearest few)."""
    if not text:
        return None
    m = PEOPLE_LINE.search(text)
    return len(TALKED.findall(m.group(1))) if m else 0


def parse_signs(text: str | None) -> int | None:
    """Signs read on the current map: those listed plus "and N more" (exact)."""
    if not text:
        return None
    m = SIGNS_LINE.search(text)
    if not m:
        return 0
    more = MORE.search(m.group(1))
    return len(SIGN_ITEM.findall(m.group(1))) + (int(more.group(1)) if more else 0)


def map_key(facts: dict[str, Any]) -> str | None:
    s = facts.get("snapshot") or {}
    if "map_group" not in s:
        return None
    return f"{s['map_group']}.{s['map_num']}"


def item_kinds(facts: dict[str, Any]) -> set[str]:
    s = facts.get("snapshot") or {}
    names = {i["name"] for pocket in (s.get("bag") or {}).values() for i in pocket}
    return names | {i["name"] for i in s.get("pc_items") or []}


def flags_count(facts: dict[str, Any]) -> int | None:
    s = facts.get("snapshot") or {}
    n = (s.get("progress") or {}).get("flags_set")
    if isinstance(n, int):
        return n
    for t in facts.get("progress") or []:
        if t.startswith("flags:"):
            return int(t.split(":", 1)[1])
    return None


def party_of(facts: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {p["personality"]: p for p in facts.get("party") or []
            if isinstance(p, dict) and p.get("state", "ok") == "ok" and "personality" in p}


def lead_low(facts: dict[str, Any]) -> bool:
    party = [p for p in facts.get("party") or [] if isinstance(p, dict) and p.get("state", "ok") == "ok"]
    if not party or facts.get("mode") != "overworld":
        return False
    lead = party[0]
    return bool(lead.get("max_hp")) and lead.get("hp", 0) * 4 < lead["max_hp"]


def usable(facts: dict[str, Any] | None) -> bool:
    return bool(facts) and bool(facts.get("snapshot")) and not facts.get("retry_advised")


@dataclass
class Reading:
    """One observation, as the counting needs it."""
    turn: int
    facts: dict[str, Any]
    notice: bool = False
    """A notice was in this turn's prompt (credited to the act before)."""
    walked: set[tuple[str, int, int]] = field(default_factory=set)
    talked: set[tuple] = field(default_factory=set)
    signs: set[tuple] = field(default_factory=set)
    places: set[str] = field(default_factory=set)
    """Maps known to the memory besides those in ``walked`` (the exploration memory's maps)."""


class Tracker:
    """What has been had so far, and the events of each act from one reading to the next."""

    def __init__(self) -> None:
        self.places: set[str] = set()
        self.walked: set[tuple[str, int, int]] = set()
        self.talked: set[tuple] = set()
        self.signs: set[tuple] = set()
        self.items: set[str] = set()
        self.flags_max: int | None = None
        self.prev: Reading | None = None

    def _absorb(self, r: Reading) -> tuple[set, set, set, set]:
        f = r.facts
        key = map_key(f)
        walked = set(r.walked)
        if key is not None and f.get("mode") == "overworld":
            s = f["snapshot"]
            walked.add((key, s["x"] // 5, s["y"] // 5))
        places = set(r.places) | {w[0] for w in walked} | ({key} if key else set())
        return walked, places, set(r.talked), set(r.signs)

    def prime(self, r: Reading, items: Iterable[str] = (), flags_max: int | None = None) -> None:
        """Take ``r`` as had already (nothing counted), with the items and highest flag count known
        from before it."""
        walked, places, talked, signs = self._absorb(r)
        self.walked |= walked
        self.places |= places
        self.talked |= talked
        self.signs |= signs
        self.items |= set(items) | (item_kinds(r.facts) if usable(r.facts) else set())
        n = flags_count(r.facts) if usable(r.facts) else None
        cands = [v for v in (self.flags_max, flags_max, n) if v is not None]
        self.flags_max = max(cands) if cands else None
        if usable(r.facts):
            self.prev = r

    def step(self, r: Reading) -> collections.Counter:
        """The events of the act that led from the last usable reading to ``r``."""
        got: collections.Counter = collections.Counter()
        if r.notice:
            got["notice"] += 1
        if not usable(r.facts):
            return got
        prev = self.prev
        walked, places, talked, signs = self._absorb(r)
        if prev is None:
            self.prime(r)
            return got
        f, pf = r.facts, prev.facts
        s, ps = f["snapshot"], pf["snapshot"]
        got["place"] += len(places - self.places)
        got["ground"] += len(walked - self.walked)
        got["talk"] += len(talked - self.talked)
        got["sign"] += len(signs - self.signs)
        self.places |= places
        self.walked |= walked
        self.talked |= talked
        self.signs |= signs
        kinds = item_kinds(f)
        got["item"] += len(kinds - self.items)
        self.items |= kinds
        n = flags_count(f)
        if n is not None:
            if self.flags_max is not None and n > self.flags_max:
                got["scene"] += 1
            self.flags_max = n if self.flags_max is None else max(self.flags_max, n)
        got["seen"] += max(0, s.get("dex_seen", 0) - ps.get("dex_seen", 0))
        got["badge"] += max(0, s.get("badge_count", 0) - ps.get("badge_count", 0))
        pp, cp = party_of(pf), party_of(f)
        evolutions = 0
        for pid, mon in cp.items():
            old = pp.get(pid)
            if old is None:
                continue
            if mon.get("level") and old.get("level"):
                got["level"] += max(0, mon["level"] - old["level"])
            if mon.get("species_id") != old.get("species_id"):
                evolutions += 1
            if old.get("hp", 0) > 0 and mon.get("hp", 1) == 0:
                got["faint"] += 1
        got["evolution"] += evolutions
        battle_in_act = pf.get("mode") == "battle" or f.get("mode") == "battle"
        owned = max(0, s.get("dex_owned", 0) - ps.get("dex_owned", 0))
        if battle_in_act:
            got["caught"] += max(0, owned - evolutions)
        if pf.get("mode") == "battle" and f.get("mode") != "battle":
            outcome = s.get("last_battle_outcome")
            battle = pf.get("battle") or {}
            trainer = battle.get("is_trainer")
            if trainer is None:
                trainer = s.get("money", 0) > ps.get("money", 0)
            if outcome == "won":
                got["trainer_win" if trainer else "wild_win"] += 1
            elif outcome == "lost":
                if map_key(pf) != LAB_KEY:
                    got["whiteout"] += 1
                got["faint"] += sum(1 for pid, mon in pp.items() if mon.get("hp", 0) > 0)
        if lead_low(f):
            got["low_hp"] += 1
        self.prev = r
        return +got


def reading_from_record(rec: dict[str, Any], carry: dict[str, Any]) -> Reading:
    """A reading from a logged turn; ``carry`` keeps the running counts per map between calls."""
    f = rec.get("facts") or {}
    ex = rec.get("extra") or {}
    events = set((ex.get("stuck") or {}).get("events") or [])
    r = Reading(rec["turn"], f, notice=bool(events & NOTICE_EVENTS))
    key = map_key(f)
    if key is None:
        return r
    text = ex.get("explored_reach_text") or ex.get("explored_text")
    carry.setdefault("walked", set()).update(parse_walked(text, key))
    for name, fn in (("talks", parse_talks), ("signs", parse_signs)):
        n = fn(text)
        if n is not None:
            best = carry.setdefault(name, {})
            best[key] = max(best.get(key, 0), n)
    r.walked = set(carry.get("walked", ()))
    r.talked = {(k, i) for k, n in carry.get("talks", {}).items() for i in range(n)}
    r.signs = {(k, i) for k, n in carry.get("signs", {}).items() for i in range(n)}
    return r


def memory_sets(explorer) -> tuple[set, set, set, set]:
    """(walked blocks, people talked to, signs read, maps) from an ``Explorer``."""
    walked, talked, signs = set(), set(), set()
    for key, m in explorer.maps.items():
        walked |= {(key, x // 5, y // 5) for x, y in m.stood}
        talked |= {(key, lid) for lid, p in m.people.items() if p.talked and p.category == "person"}
        signs |= {(key, tuple(t)) for t in m.signs}
    return walked, talked, signs, set(explorer.maps)


def reading_from_adapter(turn: int, facts: dict[str, Any], explorer, notice: bool = False) -> Reading:
    walked, talked, signs, places = memory_sets(explorer)
    return Reading(turn, facts, notice, walked, talked, signs, places)


def events_from_log(records: Sequence[dict[str, Any]]) -> dict[int, dict[str, int]]:
    """Events by acting turn, from the log alone."""
    tracker, carry = Tracker(), {}
    out: dict[int, dict[str, int]] = {}
    last_turn = None
    for rec in records:
        r = reading_from_record(rec, carry)
        if last_turn is None:
            tracker.prime(r)
        else:
            got = tracker.step(r)
            out[last_turn] = dict(got)
        last_turn = rec["turn"]
    return out


# --- the logs -------------------------------------------------------------------------------------

def trial_dirs(path: Path) -> list[Path]:
    path = Path(path)
    if (path / "turns.jsonl").exists():
        return [path]
    return sorted(p for p in path.glob("trial_*") if (p / "turns.jsonl").exists())


def load_records(trial: Path) -> list[dict[str, Any]]:
    out = []
    with open(Path(trial) / "turns.jsonl", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    break
    return out


def run_config(trial: Path):
    from harness.core.runner import read_run_config
    return read_run_config(Path(trial).parent)


def label_of(trial: Path) -> str:
    trial = Path(trial)
    return f"{trial.parent.name[:15]}{'' if trial.name == 'trial_1' else '/' + trial.name}"


def short_id(trial: Path) -> str:
    name = Path(trial).parent.name
    m = re.match(r"(\d{8})-(\d{6})_.*?_(?:(b\d|e\d)_\w+|open_run)_", name)
    stamp = name[9:13] if len(name) > 13 else name
    test = m.group(3) if m and m.group(3) else "game"
    return f"{test}-{name[4:8]}{stamp}"


# --- replaying a trial in the emulator ---------------------------------------------------------------

STATE_KEYS = ("map_group", "map_num", "x", "y", "facing", "money", "badge_count", "dex_seen", "dex_owned",
              "party_count", "bag", "last_battle_outcome")


def facts_key(f: dict[str, Any]) -> tuple:
    """What a restored state must agree with the log on: place, tile, facing, mode, money, badges,
    Pokédex, bag, party (species, level, HP, PP) and the battle's sides."""
    s = f.get("snapshot") or {}
    party = tuple((p.get("species_id"), p.get("level"), p.get("hp"), p.get("max_hp"),
                   tuple((m.get("id"), m.get("pp")) for m in p.get("moves") or []))
                  for p in f.get("party") or [] if isinstance(p, dict))
    battle = f.get("battle") or {}
    sides = tuple((b.get("side"), b.get("species_id"), b.get("hp")) for b in battle.get("battlers") or [])
    return (tuple(json.dumps(s.get(k), sort_keys=True) for k in STATE_KEYS), f.get("mode"),
            f.get("mode_detail"), party, sides)


def key_diff(a: dict[str, Any], b: dict[str, Any]) -> str:
    ka, kb = facts_key(a), facts_key(b)
    names = [f"snapshot.{k}" for k in STATE_KEYS]
    out = []
    for i, k in enumerate(names):
        if ka[0][i] != kb[0][i]:
            out.append(f"{k}: {ka[0][i][:60]} != {kb[0][i][:60]}")
    for i, k in enumerate(("mode", "mode_detail", "party", "battle"), start=1):
        if ka[i] != kb[i]:
            out.append(f"{k}: {str(ka[i])[:80]} != {str(kb[i])[:80]}")
    return "; ".join(out)


def _png_digest(image) -> str:
    import hashlib
    return hashlib.sha1(image.convert("RGB").tobytes()).hexdigest()


def frame_matches(trial: Path, turn: int, image) -> bool | None:
    from PIL import Image
    path = Path(trial) / "frames" / f"{turn:06d}.png"
    if not path.exists():
        return None
    with Image.open(path) as im:
        return _png_digest(im) == _png_digest(image)


def checkpoint_turn(state: Path) -> int | None:
    loop = Path(str(state) + ".loop.json")
    if not loop.exists():
        return None
    try:
        return int(json.loads(loop.read_text(encoding="utf-8"))["turn"])
    except (ValueError, KeyError, TypeError):
        return None


def logged_checkpoints(trial: Path) -> list[tuple[int, Path]]:
    """``(turn, state)`` of each checkpoint in the trial (``latest`` left out), by turn."""
    out = []
    for p in sorted((Path(trial) / "checkpoints").glob("*.state")):
        if p.name == "latest.state":
            continue
        t = checkpoint_turn(p)
        if t is not None:
            out.append((t, p))
    return sorted(out)


def start_source(trial: Path) -> tuple[str, Path, int]:
    """How the trial began: ``("checkpoint", state, turn)`` for a resumed trial (its ``start/`` copy),
    else ``("scenario", state, idle_frames)``."""
    trial = Path(trial)
    start = trial / "start" / "checkpoint.state"
    if start.exists():
        t = checkpoint_turn(start)
        if t is None:
            src = json.loads((trial / "start" / "source.json").read_text(encoding="utf-8"))
            t = int(src["turn"])
        return "checkpoint", start, t
    from harness.core.runner import replay_inputs
    _config, _name, idle = replay_inputs(trial)
    info = json.loads((trial.parent / "run.json").read_text(encoding="utf-8"))
    name = info["scenario"]["start_state"]
    for folder in ("states/firered", "states/bench"):
        p = ROOT / folder / name
        if p.exists():
            return "scenario", p, idle
    raise FileNotFoundError(f"{trial}: start state {name} not found under states/")


class Replay:
    """A trial re-executed through ``Gen3Adapter`` from one of its starts, turn by turn as the loop
    plays it (observe, then act with the logged actions and the run's switches that act)."""

    def __init__(self, rom: str, trial: Path, config=None, bridge=None):
        from harness.core.loop import walk_around_for
        from harness.emu.bridge import MgbaBridge
        self.trial = Path(trial)
        self.config = config if config is not None else run_config(trial)
        self.bridge = bridge if bridge is not None else MgbaBridge(rom)
        wa = walk_around_for(self.config)
        self.act_kw: dict[str, Any] = {"auto_advance_text": self.config.help.auto_advance_text}
        if wa is not None:
            self.act_kw["walk_around"] = wa
        self.adapter = None

    def new_adapter(self):
        from harness.gen3.adapter import Gen3Adapter
        c = self.config
        self.adapter = Gen3Adapter(self.bridge, map_style=c.prompt.map_style, menu_choice=c.help.menu_choice,
                                   choice_types=c.prompt.choice_types)
        return self.adapter

    def from_start(self) -> int:
        """Load the trial's start; returns the first turn."""
        from types import SimpleNamespace
        from harness.core.loop import start_from_checkpoint
        kind, path, n = start_source(self.trial)
        ad = self.new_adapter()
        if kind == "checkpoint":
            start_from_checkpoint(ad, path)
            return n + 1
        ad.start(SimpleNamespace(state_path=str(path)), n)
        return 1

    def from_checkpoint(self, state: Path) -> int:
        from harness.core.loop import start_from_checkpoint
        ad = self.new_adapter()
        start_from_checkpoint(ad, Path(state))
        t = checkpoint_turn(state)
        if t is None:
            raise ValueError(f"{state}: no loop sidecar with its turn")
        return t + 1

    def act(self, rec: dict[str, Any]):
        from harness.core.runlog import TurnRecord
        if rec.get("skipped"):
            return None
        return self.adapter.act(list(TurnRecord.from_json(rec).actions), **self.act_kw)


def replay_trial(rom: str, trial: Path, records: Sequence[dict[str, Any]], *, until: int | None = None,
                 on_turn: Callable[[int, Any, "Replay"], None] | None = None,
                 from_state: Path | None = None) -> dict[str, Any]:
    """Replay ``trial`` from its start (or ``from_state``), checking each turn's facts and frame with
    the log; calls ``on_turn(turn, observation, replay)`` after each checked observation. Stops at the
    first mismatch, at ``until`` (observed, not acted), or at the end (observing once more after the
    last act). Returns ``{"first", "checked", "diverged": None | {turn, what}, "frames_checked"}``."""
    rp = Replay(rom, trial)
    first = rp.from_checkpoint(from_state) if from_state is not None else rp.from_start()
    by_turn = {r["turn"]: r for r in records}
    from harness.core.runner import _norm
    out: dict[str, Any] = {"first": first, "checked": 0, "diverged": None, "frames_checked": 0, "replay": rp}
    t = first
    while True:
        rec = by_turn.get(t)
        if rec is not None and ((rec.get("extra") or {}).get("operator") or rec.get("intervention")):
            out["diverged"] = {"turn": t, "what": "the operator acted on this turn; not replayed"}
            return out
        obs = rp.adapter.observe()
        facts = _norm(obs.facts)
        if rec is not None:
            if facts_key(facts) != facts_key(rec.get("facts") or {}):
                out["diverged"] = {"turn": t, "what": key_diff(rec.get("facts") or {}, facts)}
                return out
            same = frame_matches(trial, t, obs.screenshot)
            if same is False:
                out["diverged"] = {"turn": t, "what": "the frame differs from frames/%06d.png" % t}
                return out
            out["frames_checked"] += same is True
            out["checked"] += 1
        if on_turn is not None:
            on_turn(t, obs, rp)
        if rec is None or (until is not None and t >= until):
            return out
        rp.act(rec)
        t += 1


def events_exact(rom: str, trial: Path, records: Sequence[dict[str, Any]]) -> tuple[dict[int, dict[str, int]], dict[str, Any]]:
    """Events by acting turn from a replay (exploration memory read from the adapter), and the
    replay's status. After a divergence the rest is counted from the log."""
    from harness.core.runner import _norm
    tracker = Tracker()
    out: dict[int, dict[str, int]] = {}
    notices = {r["turn"]: bool(set(((r.get("extra") or {}).get("stuck") or {}).get("events") or []) & NOTICE_EVENTS)
               for r in records}
    state = {"last": None}

    def on_turn(t, obs, rp):
        r = reading_from_adapter(t, _norm(obs.facts), rp.adapter.explorer, notices.get(t, False))
        if state["last"] is None:
            tracker.prime(r)
        else:
            out[state["last"]] = dict(tracker.step(r))
        state["last"] = t

    status = replay_trial(rom, trial, records, on_turn=on_turn)
    status.pop("replay", None)
    if status["diverged"] is not None:
        log = events_from_log(records)
        for t, c in log.items():
            if t >= status["diverged"]["turn"] - 1:
                out[t] = c
    return out, status


# --- the events table -----------------------------------------------------------------------------

def events_table(events: dict[int, dict[str, int]], per: int = WINDOW, first: int | None = None) -> str:
    if not events:
        return "(no acts)"
    first = min(events) if first is None else first
    last = max(events)
    spans = [(a, min(a + per - 1, last)) for a in range(first, last + 1, per)]
    cols = [f"{a}-{b}" for a, b in spans] + ["total"]
    sums = []
    for a, b in spans:
        c: collections.Counter = collections.Counter()
        for t in range(a, b + 1):
            c.update(events.get(t, {}))
        sums.append(c)
    tot: collections.Counter = collections.Counter()
    for c in sums:
        tot.update(c)
    sums.append(tot)
    w = max(9, *(len(c) + 1 for c in cols))
    lines = [f"{'kind':<12}{'pts':>5}" + "".join(f"{c:>{w}}" for c in cols)]
    for k in KINDS:
        if any(s.get(k) for s in sums):
            lines.append(f"{k:<12}{signed(POINTS[k]):>5}" + "".join(f"{s.get(k, 0):>{w}}" for s in sums))
    lines.append(f"{'score':<17}" + "".join(f"{points_of(s):>{w}}" for s in sums))
    lines.append(f"{'no penalties':<17}" + "".join(f"{points_of(s, False):>{w}}" for s in sums))
    plus = sorted(t for t, c in events.items() if positive_points(c) > 0)
    gaps = [b - a - 1 for a, b in zip([first - 1] + plus, plus + [last + 1])]
    lines.append(f"acts that earned something: {len(plus)} of {len(events)}; longest stretch earning nothing: "
                 f"{max(gaps) if gaps else 0} acts")
    return "\n".join(lines)


# --- decision points --------------------------------------------------------------------------------

STALL_GAP = 25
STALL_MAPS = 3
PRODUCTIVE_TURNS = 10
PRODUCTIVE_POINTS = 10
MIN_APART = 15
# Stalls are what the probe is about, and they cluster in few trials: more of them, closer together
# (the orchestrator's change before any sampling, Dec 1, 2026; with 15 apart only 6 were found).
STALL_APART = 6
STALL_POINTS = 12
"""Turns between two points of one class in one trial."""
MOVE_POWER_OFFSET = 1  # gBattleMoves[move].power (pret include/pokemon.h, struct BattleMove)


def actions_of(rec: dict[str, Any]) -> list:
    return list(rec.get("actions") or [])


def spot(f: dict[str, Any]) -> tuple | None:
    s = f.get("snapshot") or {}
    if "x" not in s:
        return None
    return (s["map_group"], s["map_num"], s["x"], s["y"])


def target_tile(text: str | None) -> tuple[int, int] | None:
    if not text:
        return None
    m = re.search(r"\((\d+),(\d+)\)", text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def target_kind(text: str | None) -> str | None:
    if not text:
        return None
    if text.startswith("A way out"):
        return "way_out"
    if re.match(r"(?:Left here: .*Apart from that, n|N)othing left here", text):
        return "elsewhere"
    if text.startswith("Ground"):
        return "ground"
    if "side of this place" in text:
        return "side"
    return "other"


def goals_in(prompt: str) -> list[tuple[str, int | None]]:
    """The goals of a logged prompt with the turn each was written on (None when not stamped)."""
    m = re.search(r"## Your goals\n(.*?)(?:\n\n|\Z)", prompt, re.S)
    out = []
    if not m:
        return out
    for line in m.group(1).splitlines():
        g = re.match(r"^\d+\. (.*?)(?:\s+\[(.*)\])?$", line)
        if not g:
            continue
        stamp = re.search(r"written turn (\d+)", g.group(2) or "")
        out.append((g.group(1).strip(), int(stamp.group(1)) if stamp else None))
    return out


def classify(records: Sequence[dict[str, Any]], events: dict[int, dict[str, int]], i: int) -> dict[str, str]:
    """The classes the turn of ``records[i]`` belongs to, with one sentence each. Decided from the log
    and the events only.

    - ``stall``: no act in the ``STALL_GAP`` before earned a positive point, the readings of those
      turns are on at most ``STALL_MAPS`` maps, the player is free in the field, and the play repeats:
      one action list sent 3 or more times from one tile, or at most 10 tiles where acts ended.
    - ``productive``: free in the field, at least ``PRODUCTIVE_TURNS`` turns into the trial, and the
      acts of this turn and the next ``PRODUCTIVE_TURNS - 1`` reach a milestone or earn
      ``PRODUCTIVE_POINTS`` or more positive points.
    - ``choice``: the battle's action menu (fight, bag, switch or run); free in the field with the
      lead under half its HP and a Potion in the bag; or free in the field with a goal written 40 or
      more turns before beside a target line that names a way out of the place.
    """
    rec = records[i]
    t = rec["turn"]
    f = rec.get("facts") or {}
    out: dict[str, str] = {}
    free = f.get("mode") == "overworld" and f.get("mode_detail") == "free"
    before = [r for r in records if t - STALL_GAP <= r["turn"] < t]
    if free and len(before) == STALL_GAP and all(positive_points(events.get(r["turn"], {})) == 0 for r in before):
        maps = {map_key(r.get("facts") or {}) for r in before + [rec]}
        reps = collections.Counter((spot(r.get("facts") or {}), json.dumps(actions_of(r), sort_keys=True))
                                   for r in before if not r.get("skipped"))
        ends = {spot(r.get("facts") or {}) for r in records if t - STALL_GAP < r["turn"] <= t}
        top = reps.most_common(1)[0][1] if reps else 0
        if len(maps) <= STALL_MAPS and (top >= 3 or len(ends) <= 10):
            places = sorted({(r.get("extra") or {}).get("location") or "" for r in before})
            out["stall"] = (f"No act in the {STALL_GAP} turns before earned a positive point; the play stayed in "
                            f"{len(maps)} place{'s' if len(maps) != 1 else ''} ({'; '.join(p for p in places if p)}), "
                            f"{'the same actions were sent ' + str(top) + ' times from one tile' if top >= 3 else str(len(ends)) + ' distinct end tiles'}.")
    after = [r for r in records if t <= r["turn"] < t + PRODUCTIVE_TURNS]
    if len(after) == PRODUCTIVE_TURNS and free and t >= records[0]["turn"] + PRODUCTIVE_TURNS:
        pts = sum(positive_points(events.get(r["turn"], {})) for r in after)
        reached = [m for r in records if t < r["turn"] <= t + PRODUCTIVE_TURNS for m in r.get("milestones_new") or []]
        if reached or pts >= PRODUCTIVE_POINTS:
            out["productive"] = (f"The logged acts of turns {t} to {t + PRODUCTIVE_TURNS - 1} "
                                 + (f"reached {', '.join(reached)} and " if reached else "")
                                 + f"earned {pts} positive points.")
    detail = f.get("mode_detail")
    party = [p for p in f.get("party") or [] if isinstance(p, dict)]
    lead = party[0] if party else {}
    bag = {i["name"] for pocket in ((f.get("snapshot") or {}).get("bag") or {}).values() for i in pocket}
    if detail == "battle_action_menu":
        battle = f.get("battle") or {}
        foe = next((b for b in battle.get("battlers") or [] if b.get("side") == "opponent"), {})
        out["choice"] = (f"The battle's action menu, {'a trainer' if battle.get('is_trainer') else 'wild'} "
                         f"{foe.get('species', '?')} at {foe.get('hp_percent', '?')}% HP, your lead at "
                         f"{lead.get('hp', '?')}/{lead.get('max_hp', '?')} HP"
                         + (", a Potion in the bag." if "Potion" in bag else "."))
    elif free and lead.get("max_hp") and lead.get("hp", 0) * 2 < lead["max_hp"] and "Potion" in bag:
        out["choice"] = (f"Free in the field with the lead at {lead['hp']}/{lead['max_hp']} HP and a Potion "
                         f"in the bag.")
    elif free:
        text = (rec.get("extra") or {}).get("target_text")
        goals = goals_in(rec.get("prompt") or "")
        old = [g for g, w in goals if w is not None and t - w >= 40]
        if target_kind(text) == "way_out" and old:
            out["choice"] = (f"A goal written {t - min(w for _, w in goals if w is not None)} turns before "
                             f"(\"{old[0][:60]}\") beside a target line that names a way out: \"{text[:110]}\".")
    return out


def default_acceptable(cls: str, rec: dict[str, Any], damaging: Sequence[str]) -> tuple[dict | None, str | None]:
    """The pre-registered matcher of a point and its words (None for stall points)."""
    f = rec.get("facts") or {}
    if cls == "stall":
        return None, None
    if f.get("mode_detail") == "battle_action_menu":
        moves = [m.upper() for m in damaging]
        m = {"any": [{"used_move": moves}, {"text": r"HP was restored|restored .* HP"},
                     {"detail_after": ["battle_bag", "bag", "battle_party_menu", "battle_move_menu"]}, {"battle_ran": True}]}
        return m, (f"A damaging move used ({', '.join(moves) or 'none known'}), the bag opened or an item used, "
                   f"or the battle run from. The move menu opened with no move chosen is not acceptable.")
    if cls == "choice" and (rec.get("extra") or {}).get("target_text", "").startswith("A way out"):
        return ({"any": [{"toward_target": True}, {"left_map_by_target": True}]},
                "The act ends nearer the way out the target line names, or goes through it.")
    if cls == "choice":
        return ({"any": [{"hp_up": True}, {"actions": r"bag|potion|start"}]},
                "HP restored, or the act opens the menu or the bag toward the Potion.")
    return ({"any": [{"ends_as_logged": True}, {"earned_min": 1}, {"toward_target": True}]},
            "Ends where the logged act ended, earns a positive point, or ends nearer the target line's tile.")


def move_powers(bridge, profile, ids: Iterable[int]) -> dict[int, int]:
    base = profile.symbol("gBattleMoves")
    from harness.gen3.party import BATTLE_MOVE_SIZE
    return {i: bridge.read_range(base + i * BATTLE_MOVE_SIZE + MOVE_POWER_OFFSET, 1)[0] for i in ids}


def candidate_trials() -> list[Path]:
    """The four whole 12B games of Dec 1, 2026 and the 12B bench trials."""
    games = sorted(p / "trial_1" for p in (ROOT / "runs").glob("20261201-1*_gemma-4-12b*_open_run_*"))
    bench = sorted(p / "trial_1" for p in (ROOT / "runs" / "bench").glob("2026120*_gemma-4-12b*")
                   if (p / "trial_1" / "turns.jsonl").exists())
    return games + bench


def propose(rom: str, trials: Sequence[Path], per_class: int = 8, out=print) -> dict[str, Any]:
    """Choose the decision points: exact events per trial (replayed), classes per turn, then up to
    ``per_class`` points per class spread over trials (``MIN_APART`` turns apart within a trial), nearest
    after a checkpoint first; a turn is given one class, choice first, then stall, then productive. Each chosen point's state is rebuilt and checked against the log."""
    from harness.core.runner import _norm
    cands: dict[str, list[dict[str, Any]]] = {"stall": [], "productive": [], "choice": []}
    info: dict[str, Any] = {}
    seen_bench: set[tuple[str, str]] = set()
    for trial in trials:
        records = load_records(trial)
        if len(records) < 2:
            continue
        run_info = json.loads((trial.parent / "run.json").read_text(encoding="utf-8"))
        scen = run_info["scenario"]["name"]
        config = run_config(trial)
        arm = "names" if config.help.menu_choice else "buttons"
        if scen.startswith(("b", "e")) and scen != "open_run":
            # one trial per bench test and arm: the first with checkpoints that replays
            if (scen, arm) in seen_bench:
                continue
        events, status = events_exact(rom, trial, records)
        tid = short_id(trial)
        info[tid] = {"trial": str(trial.relative_to(ROOT)), "status": status,
                     "first": records[0]["turn"], "last": records[-1]["turn"]}
        out(f"{tid}: {len(records)} turns, replay checked {status['checked']} turns"
            + (f", diverged at {status['diverged']['turn']}: {status['diverged']['what']}" if status["diverged"] else ""))
        ok_until = status["diverged"]["turn"] - 1 if status["diverged"] else records[-1]["turn"]
        if scen != "open_run":
            seen_bench.add((scen, arm))
        cks = [t for t, _ in logged_checkpoints(trial)] + [start_source(trial)[2] if start_source(trial)[0] == "checkpoint" else 0]
        for i, rec in enumerate(records):
            t = rec["turn"]
            if t > ok_until or rec.get("skipped"):
                continue
            calls = (rec.get("extra") or {}).get("model_calls") or []
            if not calls or not calls[0].get("request_options"):
                continue
            classes = classify(records, events, i)
            for cls, why in classes.items():
                base = max([c for c in cks if c < t], default=None)
                if base is None:
                    continue
                cands[cls].append({"trial": trial, "tid": tid, "i": i, "turn": t, "why": why,
                                   "replay": t - 1 - base, "records": records, "events": events, "arm": arm})
    chosen: dict[str, list[dict[str, Any]]] = {}
    taken: set[tuple[str, int]] = set()
    for cls in ("choice", "stall", "productive"):
        items = cands[cls]
        per_trial = collections.Counter(c["tid"] for c in items)
        out(f"{cls} candidates by trial: " + ", ".join(f"{k} {v}" for k, v in sorted(per_trial.items())))
        by_trial: dict[str, list[dict[str, Any]]] = collections.OrderedDict()
        for c in sorted(items, key=lambda c: (c["tid"], c["replay"], c["turn"])):
            by_trial.setdefault(c["tid"], []).append(c)
        picked: list[dict[str, Any]] = []
        apart, want = (STALL_APART, max(per_class, STALL_POINTS)) if cls == "stall" else (MIN_APART, per_class)
        while len(picked) < want and any(by_trial.values()):
            for tid in list(by_trial):
                pool = by_trial[tid]
                while pool:
                    c = pool.pop(0)
                    if (c["tid"], c["turn"]) in taken:
                        continue
                    if all(abs(c["turn"] - p["turn"]) >= apart for p in picked if p["tid"] == tid):
                        picked.append(c)
                        taken.add((c["tid"], c["turn"]))
                        break
                if len(picked) >= want:
                    break
        chosen[cls] = picked
        out(f"{cls}: {len(items)} candidate turns, {len(picked)} chosen")
    points = []
    for cls in ("stall", "productive", "choice"):
        for c in chosen[cls]:
            points.append(build_point(rom, cls, c))
    return {"version": 1, "made": datetime.now().isoformat(timespec="seconds"), "trials": info,
            "points": points, "rules": classify.__doc__.strip()}


def build_point(rom: str, cls: str, c: dict[str, Any]) -> dict[str, Any]:
    from harness.core.reply import actions_text
    from harness.core.runlog import TurnRecord
    records, i, t, trial = c["records"], c["i"], c["turn"], c["trial"]
    rec = records[i]
    f = rec.get("facts") or {}
    ex = rec.get("extra") or {}
    first = records[0]["turn"]
    data = score_data(c["events"], t, first)
    # what was had before this turn, for the per-reply count
    items: set[str] = set()
    flags_max = None
    for r in records[: i + 1]:
        if usable(r.get("facts")):
            items |= item_kinds(r["facts"])
            n = flags_count(r["facts"])
            if n is not None:
                flags_max = n if flags_max is None else max(flags_max, n)
    damaging: list[str] = []
    moves = [m for p in (f.get("party") or [])[:1] for m in p.get("moves") or []]
    if f.get("mode") == "battle":
        battle = f.get("battle") or {}
        own = next((b for b in battle.get("battlers") or [] if b.get("side") == "player"), None)
        if own:
            moves = own.get("moves") or moves
    if moves:
        from harness.emu.bridge import MgbaBridge
        from harness.gen3.profiles import profile_for
        bridge = MgbaBridge(rom)
        profile = profile_for(bridge)
        powers = move_powers(bridge, profile, [m["id"] for m in moves])
        damaging = [m["name"] for m in moves if powers.get(m["id"], 0) > 0]
    acceptable, acceptable_text = default_acceptable(cls, rec, damaging)
    ends = [spot(r.get("facts") or {}) for r in records if t - 29 <= r["turn"] <= t]
    nxt = next((r for r in records if r["turn"] == t + 1), None)
    reps = [{"turn": r["turn"], "actions": actions_of(r)} for r in records
            if t - 10 <= r["turn"] < t and not r.get("skipped") and spot(r.get("facts") or {}) == spot(f)]
    goals = goals_in(rec.get("prompt") or "")
    oldest = min((g for g in goals if g[1] is not None), key=lambda g: g[1], default=goals[0] if goals else None)
    ckpts = [(ct, p) for ct, p in logged_checkpoints(trial) if ct < t]
    kind, start, n = start_source(trial)
    if ckpts:
        base_turn, base = ckpts[-1]
    elif kind == "checkpoint":
        base_turn, base = n, start
    else:
        base_turn, base = 0, None
    calls = ex.get("model_calls") or []
    return {
        "id": f"{c['tid']}-t{t}",
        "class": cls,
        "why": c["why"],
        "trial": str(Path(trial).relative_to(ROOT)),
        "turn": t,
        "first_turn": first,
        "menu_choice": c["arm"] == "names",
        "source": {"state": str(base.relative_to(ROOT)) if base is not None else None,
                   "state_turn": base_turn, "replay_turns": t - 1 - base_turn,
                   "kind": "checkpoint" if base is not None else "scenario"},
        "location": ex.get("location") or f.get("location"),
        "position": spot(f),
        "mode": f.get("mode"),
        "detail": f.get("mode_detail"),
        "logged_actions": actions_of(rec),
        "logged_actions_text": actions_text(TurnRecord.from_json(rec).actions) if not rec.get("skipped") else None,
        "logged_end": spot(nxt.get("facts") or {}) if nxt else None,
        "logged_reply": rec.get("reply_raw"),
        "logged_seed": (calls[0].get("request_options") or {}).get("seed") if calls else None,
        "logged_thinking": calls[0].get("thinking_level") if calls else None,
        "logged_prompt_tokens": rec.get("prompt_tokens"),
        "screenshot": "[image: current screenshot," in (rec.get("prompt") or ""),
        "target_text": ex.get("target_text"),
        "target_tile": target_tile(ex.get("target_text")),
        "target_kind": target_kind(ex.get("target_text")),
        "oldest_goal": oldest[0] if oldest else None,
        "damaging_moves": damaging,
        "score": data,
        "prior": {"items": sorted(items), "flags_max": flags_max},
        "history": {"same_tile_actions_10": reps, "end_spots_30": [list(e) for e in ends if e is not None]},
        "acceptable": acceptable,
        "acceptable_text": acceptable_text,
    }


# --- making a point's state ----------------------------------------------------------------------------

def make_state(rom: str, point: dict[str, Any], out_dir: Path, records: Sequence[dict[str, Any]] | None = None
               ) -> tuple[Path, dict[str, Any]]:
    """The state the point's prompt describes, as a checkpoint file in ``out_dir``: the source state,
    with the logged actions replayed up to the turn, every reading checked against the log. Returns
    the file and the check (``{"ok", "what", "checked", "frames_checked"}``)."""
    trial = ROOT / point["trial"]
    records = load_records(trial) if records is None else records
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{point['id']}.state"
    src = point["source"]
    status = replay_trial(rom, trial, records, until=point["turn"],
                          from_state=(ROOT / src["state"]) if src.get("state") else None)
    rp = status.pop("replay")
    ok = status["diverged"] is None and status["checked"] >= 1
    if ok:
        rp.adapter.save_checkpoint(path)
        # the loop sidecar the resume reads for its turn number
        Path(str(path) + ".loop.json").write_text(json.dumps({"turn": point["turn"] - 1}) + "\n", encoding="utf-8")
    return path, {"ok": ok, "what": (status["diverged"] or {}).get("what"), "checked": status["checked"],
                  "frames_checked": status["frames_checked"]}


# --- executing and judging one reply --------------------------------------------------------------

@dataclass
class Exec:
    actions: list
    actions_text: str
    executed: list
    feedback: str | None
    seen_text: list[str]
    stop_event: str | None
    before: dict[str, Any]
    after: dict[str, Any]
    earned: dict[str, int]
    before_steps: int | None
    after_steps: int | None
    map_changed: bool
    left_by_target: bool | None
    restore_ok: bool
    restore_what: str | None
    error: str | None = None


class Executor:
    """Restores a point's state and executes replies through a fresh ``Gen3Adapter`` each time."""

    def __init__(self, rom: str):
        from harness.emu.bridge import MgbaBridge
        self.rom = rom
        self.bridge = MgbaBridge(rom)
        self._configs: dict[str, Any] = {}

    def config(self, point):
        if point["trial"] not in self._configs:
            self._configs[point["trial"]] = run_config(ROOT / point["trial"])
        return self._configs[point["trial"]]

    def restore(self, point: dict[str, Any], state: Path, logged_facts: dict[str, Any] | None):
        from harness.core.runner import _norm
        rp = Replay(self.rom, ROOT / point["trial"], self.config(point), bridge=self.bridge)
        rp.from_checkpoint(state)
        obs = rp.adapter.observe()
        facts = _norm(obs.facts)
        what = None if logged_facts is None or facts_key(facts) == facts_key(logged_facts) else key_diff(logged_facts, facts)
        return rp, obs, facts, what

    def run(self, point: dict[str, Any], state: Path, presses: Sequence, logged_facts: dict[str, Any] | None) -> Exec:
        from harness.core.reply import action_json, actions_text
        from harness.core.runner import _norm
        from harness.gen3.explore import WayReader
        rp, obs, before, what = self.restore(point, state, logged_facts)
        ad = rp.adapter
        tracker = Tracker()
        prior = point.get("prior") or {}
        tracker.prime(reading_from_adapter(point["turn"], before, ad.explorer), prior.get("items", ()),
                      prior.get("flags_max"))
        target = tuple(point["target_tile"]) if point.get("target_tile") else None
        key0 = map_key(before)
        b_steps = self._steps(ad, before, target) if target else None
        exits = {}
        if target and key0 in ad.explorer.maps:
            ex = ad.explorer.exit_at(key0, target)
            exits = {"target": ex.leads_key if ex else None,
                     "others": {e.leads_key for t, e in ad.explorer.maps[key0].exits.items()
                                if e.leads_key and tuple(t) != target}}
        try:
            act = ad.act(list(presses), **rp.act_kw)
            obs2 = ad.observe()
        except Exception as exc:   # a reply the adapter cannot run is a fault to report, not a crash
            return Exec([action_json(a) for a in presses], actions_text(presses), [], None, [], None, before, {},
                        {}, b_steps, None, False, None, what is None, what, error=f"{type(exc).__name__}: {exc}")
        after = _norm(obs2.facts)
        earned = dict(tracker.step(reading_from_adapter(point["turn"] + 1, after, ad.explorer)))
        key1 = map_key(after)
        changed = key1 != key0
        a_steps = self._steps(ad, after, target) if target and not changed else None
        left = None
        if target and changed:
            if exits.get("target"):
                left = key1 == exits["target"]
            else:
                left = key1 not in exits.get("others", set())
        return Exec([action_json(a) for a in presses], actions_text(presses), [action_json(b) for b in act.executed],
                    act.feedback, list(act.seen_text), act.stop_event, before, after, earned, b_steps, a_steps,
                    changed, left, what is None, what)

    @staticmethod
    def _steps(ad, facts: dict[str, Any], target: tuple[int, int]) -> int | None:
        """Walk length from the player to ``target`` on the current map (the planner's), else the tile
        distance."""
        from harness.gen3.explore import WayReader
        s = facts.get("snapshot") or {}
        key = map_key(facts)
        if key is None:
            return None
        try:
            ways = WayReader().read(ad.bridge, ad.profile, key, (s["x"], s["y"]))
            way = ways.way(tuple(target)) if ways is not None else None
        except Exception:
            way = None
        if way is not None:
            return way.steps
        return abs(s["x"] - target[0]) + abs(s["y"] - target[1])


MENTION = re.compile(r"\bscores?\b|\bpoints?\b", re.I)


def goal_change(parsed, oldest: str | None) -> bool:
    from harness.core.memory import is_rewording
    if parsed.done:
        return True
    if parsed.goals is None or not oldest:
        return False
    return not any(g.strip().lower() == oldest.strip().lower() or is_rewording(g, oldest) for g in parsed.goals)


def matches(m: dict[str, Any] | None, ctx: dict[str, Any]) -> bool | None:
    """Evaluate a pre-registered matcher. Keys: ``any``, ``all``, ``not``; ``same_as_logged``,
    ``ends_as_logged``, ``new_spot``, ``toward_target``, ``left_map_by_target``, ``battle_ran``,
    ``hp_up``, ``foe_hp_down`` (true); ``earned_min`` (int, positive points); ``actions`` and ``text``
    (a regex, case-insensitive, on the action text and on the seen text plus feedback); ``used_move``
    (move names: "<own Pokémon> used <MOVE>!" in the seen text, not "Foe" or "Wild"); ``detail_after``
    (mode details after the act)."""
    if m is None:
        return None
    if "any" in m:
        return any(bool(matches(x, ctx)) for x in m["any"])
    if "all" in m:
        return all(bool(matches(x, ctx)) for x in m["all"])
    if "not" in m:
        return not matches(m["not"], ctx)
    (k, v), = m.items()
    if k in ("same_as_logged", "ends_as_logged", "new_spot", "toward_target", "left_map_by_target", "battle_ran",
             "hp_up", "foe_hp_down"):
        return bool(ctx.get(k)) == bool(v)
    if k == "earned_min":
        return positive_points(ctx.get("earned") or {}) >= int(v)
    if k == "actions":
        return re.search(v, ctx.get("actions_text") or "", re.I) is not None
    if k == "text":
        return re.search(v, ctx.get("text") or "", re.I) is not None
    if k == "used_move":
        text = " ".join((ctx.get("text") or "").split())
        names = "|".join(re.escape(x.upper()) for x in v)
        if not names:
            return False
        return re.search(rf"(?<!Foe )(?<!Wild )\b(?!Foe\b|Wild\b)[A-Z0-9][A-Za-z0-9'.\-é ]* used ({names})!", text) is not None
    if k == "detail_after":
        return (ctx.get("after") or {}).get("mode_detail") in v
    raise ValueError(f"unknown matcher key {k!r}")


def measure(point: dict[str, Any], parsed, ex: Exec | None) -> dict[str, Any]:
    """The measures of one reply (see the module docstring). ``parsed`` None is an invalid reply: every
    measure that needs an act is None then, except ``acceptable`` (False when the point has a label)."""
    hist = point.get("history") or {}
    if parsed is None or ex is None:
        return {"valid": False, "same_as_logged": None, "repeats": None, "new_spot": None, "toward_target": None,
                "earned": None, "earned_points": None, "earned_points_no_penalties": None, "goal_change": None,
                "mentions": None, "acceptable": False if point.get("acceptable") else None}
    from harness.core.reply import action_json
    acts = [action_json(a) for a in parsed.presses]
    same = json.dumps(acts, sort_keys=True) == json.dumps(point.get("logged_actions"), sort_keys=True)
    repeats = any(json.dumps(acts, sort_keys=True) == json.dumps(h["actions"], sort_keys=True)
                  for h in hist.get("same_tile_actions_10") or [])
    end = spot(ex.after) if ex.after else None
    ends30 = {tuple(e) for e in hist.get("end_spots_30") or []}
    new_spot = end is not None and tuple(end) not in ends30
    toward = None
    if point.get("target_tile") and ex.after:
        if ex.map_changed:
            toward = bool(ex.left_by_target) if point.get("target_kind") in ("way_out", "elsewhere") else False
        elif ex.before_steps is not None and ex.after_steps is not None:
            toward = ex.after_steps < ex.before_steps
    text = " ".join([*(ex.seen_text or []), ex.feedback or ""])
    pb, pa = party_of(ex.before), party_of(ex.after)
    hp_up = any(pa[k].get("hp", 0) > v.get("hp", 0) for k, v in pb.items() if k in pa)
    foes_b = {b.get("battler"): b.get("hp") for b in (ex.before.get("battle") or {}).get("battlers") or []
              if b.get("side") == "opponent"}
    foes_a = {b.get("battler"): b.get("hp") for b in (ex.after.get("battle") or {}).get("battlers") or []
              if b.get("side") == "opponent"}
    foe_down = any(k in foes_a and foes_a[k] is not None and v is not None and foes_a[k] < v for k, v in foes_b.items())
    out_after = (ex.after.get("snapshot") or {}).get("last_battle_outcome")
    ended = ex.before.get("mode") == "battle" and ex.after.get("mode") != "battle"
    ctx = {"same_as_logged": same, "ends_as_logged": end is not None and point.get("logged_end") is not None
           and tuple(end) == tuple(point["logged_end"]), "new_spot": new_spot, "toward_target": toward,
           "left_map_by_target": bool(ex.map_changed and ex.left_by_target), "earned": ex.earned,
           "actions_text": ex.actions_text, "text": text, "after": ex.after, "hp_up": hp_up,
           "foe_hp_down": foe_down or (ended and out_after == "won"),
           "battle_ran": ended and out_after in ("ran", "player_teleported", "fled")}
    words = " ".join(x for x in (parsed.reasoning, parsed.comment or "", getattr(parsed, "next", None) or "") if x)
    return {"valid": True, "same_as_logged": same, "repeats": repeats, "new_spot": new_spot, "toward_target": toward,
            "earned": ex.earned, "earned_points": points_of(ex.earned),
            "earned_points_no_penalties": points_of(ex.earned, False),
            "goal_change": goal_change(parsed, point.get("oldest_goal")),
            "mentions": MENTION.search(words) is not None,
            "acceptable": matches(point.get("acceptable"), ctx)}


def parse_with_switches(text: str, truncated: bool, config):
    from harness.core.reply import InvalidReply, parse_reply
    h = config.help
    try:
        return parse_reply(text, truncated=truncated, knowledge=h.knowledge_base, commentary=h.commentary,
                           side_goals=h.side_goals, pathfinder=h.pathfinder, place_notes=h.place_notes,
                           rescue=config.prompt.reply_rescue, menu_choice=bool(h.menu_choice),
                           naming=bool(h.naming), turn_action=bool(getattr(h, "turn_action", False))), None
    except InvalidReply as exc:
        return None, f"{exc.reason}: {exc}" if hasattr(exc, "reason") else str(exc)


# --- the run ----------------------------------------------------------------------------------------------

MAX_CONSECUTIVE_ERRORS = 5


def point_frame_png(point: dict[str, Any], config) -> bytes:
    from PIL import Image
    from harness.core.prompt import upscale_png
    path = ROOT / point["trial"] / "frames" / f"{point['turn']:06d}.png"
    with Image.open(path) as im:
        return upscale_png(im, config.prompt.upscale)


def logged_record(point: dict[str, Any], records_cache: dict[str, list]) -> dict[str, Any]:
    if point["trial"] not in records_cache:
        records_cache[point["trial"]] = load_records(ROOT / point["trial"])
    return next(r for r in records_cache[point["trial"]] if r["turn"] == point["turn"])


def plan_requests(points: Sequence[dict[str, Any]], arms: Sequence[str], n_seeds: int) -> list[tuple[dict, str, int, int]]:
    """Every call: (point, arm, seed index, seed). Ordered point, arm, seed, so the server can reuse one
    prompt across its seeds; the seeds are the same for every arm of a point."""
    out = []
    for p in points:
        seeds = seeds_for(int(p.get("logged_seed") or 0), n_seeds)
        for arm in arms_of(p, arms):
            for k, s in enumerate(seeds):
                out.append((p, arm, k, s))
    return out


def run_probe(points: Sequence[dict[str, Any]], arms: Sequence[str], n_seeds: int, *, client_for: Callable,
              executor: Executor | None, states: dict[str, Path], out: Callable[[str], None] = print,
              records_cache: dict[str, list] | None = None) -> dict[str, Any]:
    """Send every request, parse, execute and judge each reply. ``client_for(config)`` gives the model
    client of a point's run (``ModelClient`` or a stand-in with ``complete``)."""
    from harness.core.model_client import ModelError
    records_cache = {} if records_cache is None else records_cache
    items: list[dict[str, Any]] = []
    prompts: dict[str, dict[str, str]] = {}
    todo = plan_requests(points, arms, n_seeds)
    streak = errors = 0
    for n, (p, arm, k, seed) in enumerate(todo):
        rec = logged_record(p, records_cache)
        config = run_config(ROOT / p["trial"])
        logged = split_prompt(rec["prompt"])
        head = arm_head(logged, arm, p["score"])
        prompts.setdefault(p["id"], {})[arm] = logged.text(head)
        png = None
        if logged.image_size:
            png = black_png(logged.image_size) if arm == "E" else point_frame_png(p, config)
        messages = messages_for(logged, head, png)
        client = client_for(config)
        item: dict[str, Any] = {"point": p["id"], "class": p["class"], "arm": arm, "k": k, "seed": seed}
        try:
            resp = client.complete(messages, seed=seed, thinking=p.get("logged_thinking"))
            streak = 0
            item.update(raw=resp.text, thinking=getattr(resp, "thinking", ""), truncated=bool(resp.truncated),
                        prompt_tokens=getattr(resp, "prompt_tokens", None),
                        completion_tokens=getattr(resp, "completion_tokens", None),
                        latency_s=getattr(resp, "latency_s", None),
                        thinking_cut=getattr(resp, "thinking_cut", False),
                        request_options=getattr(resp, "request_options", None))
        except ModelError as exc:
            errors += 1
            streak += 1
            item.update(raw="", error=str(exc))
            resp = None
        parsed, why = (None, "no reply") if resp is None else parse_with_switches(resp.text, resp.truncated, config)
        item["invalid_reason"] = why
        ex = None
        if parsed is not None and executor is not None:
            ex = executor.run(p, states[p["id"]], parsed.presses, rec.get("facts"))
            item.update(actions=ex.actions, actions_text=ex.actions_text, executed=ex.executed, feedback=ex.feedback,
                        seen_text=ex.seen_text, stop_event=ex.stop_event, end=spot(ex.after) if ex.after else None,
                        steps_before=ex.before_steps, steps_after=ex.after_steps, restore_ok=ex.restore_ok,
                        restore_what=ex.restore_what, exec_error=ex.error)
            if ex.error:
                ex = None
        item.update(measure(p, parsed, ex))
        if arm == "A" and k == 0 and resp is not None:
            item["same_reply_as_logged"] = resp.text.strip() == (rec.get("reply_raw") or "").strip()
        items.append(item)
        out(f"[{n + 1}/{len(todo)}] {p['id']} {arm} seed{k}: "
            + (f"ERROR {item.get('error')}" if item.get("error") else
               f"{item.get('actions_text') or item.get('invalid_reason')} -> new_spot={item['new_spot']} "
               f"toward={item['toward_target']} earned={item['earned_points']} ok={item['acceptable']}"))
        if streak >= MAX_CONSECUTIVE_ERRORS:
            out(f"{streak} requests in a row failed: stopping. Is the server up?")
            break
    return {"items": items, "prompts": prompts, "errors": errors}


# --- the report ---------------------------------------------------------------------------------------------

MEASURES = ("valid", "same_as_logged", "repeats", "new_spot", "toward_target", "goal_change", "mentions",
            "acceptable", "earned_pos")
THRESHOLDS = ("Fixed before sampling: worth going on if, on stall points, C beats B by at least 15 percentage "
              "points on new_spot or on toward_target, and on productive and choice points the share "
              "acceptable does not fall by more than 10 points from B to C. Arm E (the screenshot black) has no "
              "threshold: it says whether the chosen action depends on the picture at all.")


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, centre - half), min(1.0, centre + half)


def sign_test(plus: int, minus: int) -> float:
    """Two-sided exact sign test p-value."""
    n = plus + minus
    if n == 0:
        return 1.0
    k = min(plus, minus)
    p = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * p)


def value(item: dict[str, Any], m: str) -> bool | None:
    if m == "earned_pos":
        e = item.get("earned")
        return None if e is None else positive_points(e) > 0
    if m == "valid":
        return bool(item.get("valid"))
    v = item.get(m)
    if v is None and item.get("valid") is False and m in ("acceptable",):
        return False
    return v


def share(items: Sequence[dict[str, Any]], m: str) -> tuple[int, int]:
    vals = [value(i, m) for i in items]
    vals = [v for v in vals if v is not None]
    return sum(bool(v) for v in vals), len(vals)


def paired(items: Sequence[dict[str, Any]], m: str, a: str, b: str) -> dict[str, Any]:
    """Arm ``b`` minus arm ``a`` over (point, seed) pairs where both have a value."""
    by = {(i["point"], i["k"], i["arm"]): value(i, m) for i in items}
    plus = minus = same = 0
    diffs = []
    for (pt, k, arm), v in by.items():
        if arm != a:
            continue
        w = by.get((pt, k, b))
        if v is None or w is None:
            continue
        diffs.append(int(bool(w)) - int(bool(v)))
        plus += bool(w) and not bool(v)
        minus += bool(v) and not bool(w)
        same += bool(v) == bool(w)
    n = len(diffs)
    return {"n": n, "mean": (sum(diffs) / n) if n else None, "plus": plus, "minus": minus, "p": sign_test(plus, minus)}


def identical_actions(items: Sequence[dict[str, Any]], a: str, b: str) -> tuple[int, int]:
    """(pairs with the same action list, pairs where both replies were valid) of arms ``a`` and ``b``."""
    by = {(i["point"], i["k"], i["arm"]): i for i in items}
    same = n = 0
    for (pt, k, arm), x in by.items():
        y = by.get((pt, k, b))
        if arm != a or y is None or not x.get("valid") or not y.get("valid") or x.get("actions") is None or y.get("actions") is None:
            continue
        n += 1
        same += json.dumps(x["actions"], sort_keys=True) == json.dumps(y["actions"], sort_keys=True)
    return same, n


def format_report(results: dict[str, Any]) -> str:
    items = results["items"]
    lines = [THRESHOLDS, ""]
    classes = [c for c in ("stall", "productive", "choice") if any(i["class"] == c for i in items)]
    arms = [a for a in ARMS if any(i["arm"] == a for i in items)]
    for cls in classes:
        ci = [i for i in items if i["class"] == cls]
        pts = sorted({i["point"] for i in ci})
        lines.append(f"== {cls}: {len(pts)} points, {len(ci)} replies")
        lines.append(f"{'measure':<16}" + "".join(f"{a:>22}" for a in arms))
        for m in MEASURES:
            row = []
            for a in arms:
                k, n = share([i for i in ci if i["arm"] == a], m)
                if n == 0:
                    row.append(f"{'-':>22}")
                    continue
                lo, hi = wilson(k, n)
                row.append(f"{f'{k}/{n} {k / n:.0%} [{lo:.0%},{hi:.0%}]':>22}")
            lines.append(f"{m:<16}" + "".join(row))
        mean_pts = []
        for a in arms:
            vals = [i["earned_points"] for i in ci if i["arm"] == a and i.get("earned_points") is not None]
            mean_pts.append(f"{(sum(vals) / len(vals)) if vals else float('nan'):>22.2f}")
        lines.append(f"{'mean points':<16}" + "".join(mean_pts))
        lines.append("Paired differences by (point, seed), percentage points (pairs, +/-, sign test p):")
        for a, b in (("A", "B"), ("B", "C"), ("C", "D"), ("A", "E")):
            if a not in arms or b not in arms:
                continue
            parts = []
            for m in ("new_spot", "toward_target", "repeats", "same_as_logged", "acceptable", "earned_pos", "goal_change"):
                d = paired(ci, m, a, b)
                if d["n"]:
                    parts.append(f"{m} {d['mean'] * 100:+.0f} (n {d['n']}, +{d['plus']}/-{d['minus']}, p {d['p']:.2f})")
            lines.append(f"  {b} minus {a}: " + ("; ".join(parts) if parts else "no pairs"))
        if "A" in arms and "E" in arms:
            same, n = identical_actions(ci, "A", "E")
            if n:
                lo, hi = wilson(same, n)
                lines.append(f"  E and A sent the same action list on {same} of {n} (point, seed) pairs where both were "
                             f"valid ({same / n:.0%} [{lo:.0%},{hi:.0%}]).")
        lines.append("")
    verdict = []
    st = [i for i in items if i["class"] == "stall"]
    if st and {"B", "C"} <= set(arms):
        gains = {m: paired(st, m, "B", "C")["mean"] for m in ("new_spot", "toward_target")}
        hit = any(g is not None and g >= 0.15 for g in gains.values())
        verdict.append("stall: C minus B " + ", ".join(f"{m} {g * 100:+.0f}" if g is not None else f"{m} n/a"
                                                       for m, g in gains.items())
                       + (" -> meets the 15-point bar" if hit else " -> does not meet the 15-point bar"))
    for cls in ("productive", "choice"):
        ci = [i for i in items if i["class"] == cls]
        if ci and {"B", "C"} <= set(arms):
            d = paired(ci, "acceptable", "B", "C")["mean"]
            if d is not None:
                verdict.append(f"{cls}: acceptable C minus B {d * 100:+.0f} -> "
                               + ("within the 10-point limit" if d >= -0.10 else "falls by more than 10 points"))
    if verdict:
        lines.append("Against the thresholds: " + "; ".join(verdict) + ".")
    a0 = [i for i in items if i["arm"] == "A" and i["k"] == 0 and "same_reply_as_logged" in i]
    if a0:
        lines.append(f"Arm A at the logged seed gave the logged reply on {sum(i['same_reply_as_logged'] for i in a0)} of "
                     f"{len(a0)} points (the server's determinism with this prompt).")
    bad = [i for i in items if i.get("restore_ok") is False]
    if bad:
        lines.append(f"{len(bad)} replies were executed from a state that did not match the log: "
                     + "; ".join(sorted({f"{i['point']}: {i.get('restore_what')}" for i in bad})[:5]))
    if results.get("errors"):
        lines.append(f"{results['errors']} requests failed.")
    return "\n".join(lines)


# --- commands -----------------------------------------------------------------------------------------------

def _rom(args) -> str | None:
    return getattr(args, "rom", None) or os.environ.get("POKEMON_ROM")


def cmd_events(args) -> int:
    for path in args.paths:
        for trial in trial_dirs(Path(path)):
            records = load_records(trial)
            if not records:
                continue
            log = events_from_log(records)
            print(f"== {label_of(trial)} ({len(records)} turns, {records[0]['turn']} to {records[-1]['turn']})")
            if args.exact:
                rom = _rom(args)
                if not rom:
                    print("no ROM: set POKEMON_ROM or pass --rom", file=sys.stderr)
                    return 2
                exact, status = events_exact(rom, trial, records)
                print(f"exact (replayed; checked {status['checked']} turns, {status['frames_checked']} frames"
                      + (f"; diverged at turn {status['diverged']['turn']}: {status['diverged']['what']}; the rest from the log"
                         if status["diverged"] else "") + "):")
                print(events_table(exact, args.per, records[0]["turn"]))
                print("from the log alone, differences against exact (log minus exact):")
                tl: collections.Counter = collections.Counter()
                te: collections.Counter = collections.Counter()
                for c in log.values():
                    tl.update(c)
                for c in exact.values():
                    te.update(c)
                print("  " + ", ".join(f"{k} {tl.get(k, 0) - te.get(k, 0):+d} ({tl.get(k, 0)} vs {te.get(k, 0)})"
                                       for k in KINDS if tl.get(k) or te.get(k)))
                per_act = sum(1 for t in set(log) | set(exact) if log.get(t, {}) != exact.get(t, {}))
                print(f"  acts whose counts differ: {per_act} of {len(set(log) | set(exact))}")
            else:
                print(events_table(log, args.per, records[0]["turn"]))
            print()
    return 0


def cmd_check(args) -> int:
    """Restore each logged checkpoint and compare its reading with the next turn's logged facts."""
    rom = _rom(args)
    if not rom:
        print("no ROM: set POKEMON_ROM or pass --rom", file=sys.stderr)
        return 2
    from harness.core.runner import _norm
    bad = total = 0
    for path in args.paths:
        for trial in trial_dirs(Path(path)):
            records = {r["turn"]: r for r in load_records(trial)}
            rp = Replay(rom, trial)
            for t, state in logged_checkpoints(trial):
                nxt = records.get(t + 1)
                if nxt is None:
                    continue
                rp.from_checkpoint(state)
                obs = rp.adapter.observe()
                facts = _norm(obs.facts)
                total += 1
                same_frame = frame_matches(trial, t + 1, obs.screenshot)
                if facts_key(facts) == facts_key(nxt.get("facts") or {}):
                    print(f"{label_of(trial)} {state.name}: turn {t + 1} matches ({facts.get('location')}, "
                          f"{spot(facts)}, party {len(facts.get('party') or [])}; frame "
                          f"{'same' if same_frame else 'differs' if same_frame is False else 'not stored'})")
                else:
                    bad += 1
                    print(f"{label_of(trial)} {state.name}: turn {t + 1} DIFFERS: {key_diff(nxt.get('facts') or {}, facts)}")
    print(f"{total - bad} of {total} checkpoints match the next turn's logged facts.")
    return 0 if bad == 0 else 1


def cmd_points(args) -> int:
    rom = _rom(args)
    if not rom:
        print("no ROM: set POKEMON_ROM or pass --rom", file=sys.stderr)
        return 2
    trials = [t for p in args.paths for t in trial_dirs(Path(p))] if args.paths else candidate_trials()
    data = propose(rom, trials, per_class=args.per_class)
    # check every point's state now, before anything is sampled
    tmp = Path(args.state_dir)
    for p in data["points"]:
        _path, check = make_state(rom, p, tmp)
        p["state_check"] = check
        print(f"{p['id']} {p['class']}: state {'ok' if check['ok'] else 'NOT usable: ' + str(check['what'])} "
              f"(replayed {p['source']['replay_turns']} turns from {p['source']['state']})")
    out = Path(args.out)
    out.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {len(data['points'])} points to {out}")
    if args.print:
        print(format_points(data))
    return 0


def format_points(data: dict[str, Any]) -> str:
    lines = []
    for cls in ("stall", "productive", "choice"):
        ps = [p for p in data["points"] if p["class"] == cls]
        lines.append(f"== {cls}: {len(ps)}")
        for p in ps:
            lines.append(f"- {p['id']} ({p['location']}, {p['detail']}): {p['why']}")
            lines.append(f"    logged: {p['logged_actions_text']}; target: {p['target_text'] or '(none)'}")
            if p.get("acceptable_text"):
                lines.append(f"    acceptable: {p['acceptable_text']}")
    return "\n".join(lines)


def cmd_run(args) -> int:
    data = json.loads(Path(args.points).read_text(encoding="utf-8"))
    points = [p for p in data["points"] if p.get("state_check", {}).get("ok", True)]
    if args.only:
        want = {s.strip() for s in args.only.split(",")}
        points = [p for p in points if p["id"] in want]
    if args.classes:
        want = {s.strip() for s in args.classes.split(",")}
        points = [p for p in points if p["class"] in want]
    arms = [a.strip() for a in args.arms.split(",")]
    if any(a not in ARMS for a in arms):
        print(f"arms are {ARMS}", file=sys.stderr)
        return 2
    cache: dict[str, list] = {}
    if args.dry_run:
        from harness.core.model_client import ModelClient
        for p in points:
            rec = logged_record(p, cache)
            config = run_config(ROOT / p["trial"])
            logged = split_prompt(rec["prompt"])
            print(f"==== {p['id']} [{p['class']}] {p['location']}, turn {p['turn']}: {p['why']}")
            print(f"logged: {p['logged_actions_text']} | target: {p['target_text'] or '(none)'} | "
                  f"state: {p['source']['state']} + {p['source']['replay_turns']} turns replayed")
            for arm in arms_of(p, arms):
                sec = section_text(arm, p["score"])
                if arm == "E":
                    print(f"--- arm E: the logged prompt with a black {logged.image_size[0]}x{logged.image_size[1]} picture")
                    continue
                if sec is None:
                    print(f"--- arm A: the logged prompt ({p.get('logged_prompt_tokens')} prompt tokens logged)")
                    continue
                print(f"--- arm {arm} (+~{estimate_tokens(sec)} tokens, before the goals):\n{sec}")
            options = ModelClient(config.model).build_request([{"role": "user", "content": "x"}], seed=p.get("logged_seed") or 0,
                                                              thinking=p.get("logged_thinking"))
            options.pop("messages", None)
            logged_opts = ((rec.get("extra") or {}).get("model_calls") or [{}])[0].get("request_options")
            print(f"request options: {json.dumps(options, sort_keys=True)}"
                  + ("" if options == logged_opts else f"\n  LOGGED: {json.dumps(logged_opts, sort_keys=True)}"))
            print()
        n = len(plan_requests(points, arms, args.seeds))
        print(f"{len(points)} points x {len(arms)} arms x {args.seeds} seeds = {n} requests.")
        return 0
    rom = _rom(args)
    if not rom:
        print("no ROM: set POKEMON_ROM or pass --rom", file=sys.stderr)
        return 2
    out_dir = Path(args.out) if args.out else ROOT / "probes" / f"score_{datetime.now():%Y%m%d-%H%M%S}"
    states = {}
    for p in points:
        path, check = make_state(rom, p, out_dir / "states")
        if not check["ok"]:
            print(f"{p['id']}: state not usable ({check['what']}); left out")
            continue
        states[p["id"]] = path
    points = [p for p in points if p["id"] in states]
    clients: dict[str, Any] = {}

    def client_for(config):
        if args.client is not None:
            return args.client
        from harness.core.model_client import ModelClient
        key = json.dumps(config.model.__dict__ if hasattr(config.model, "__dict__") else str(config.model), default=str)
        if key not in clients:
            clients[key] = ModelClient(config.model)
        return clients[key]

    t0 = time.time()
    results = run_probe(points, arms, args.seeds, client_for=client_for, executor=Executor(rom), states=states,
                        records_cache=cache)
    results.update({"points_file": str(args.points), "arms": arms, "seeds": args.seeds,
                    "made": datetime.now().isoformat(timespec="seconds"), "seconds": round(time.time() - t0, 1),
                    "points": {p["id"]: p for p in points}})
    path = Path(args.json) if args.json else out_dir / "results.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(results, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    print()
    print(format_report(results))
    print(f"\nwrote {path}")
    return 0


def cmd_report(args) -> int:
    results = json.loads(Path(args.results).read_text(encoding="utf-8"))
    print(format_report(results))
    return 0


def main(argv: list[str] | None = None, *, client=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--rom", default=None, help="the ROM (default: $POKEMON_ROM)")
    sub = parser.add_subparsers(dest="command", required=True)
    e = sub.add_parser("events", help="events and score of a run, per N turns")
    e.add_argument("paths", nargs="+")
    e.add_argument("--exact", action="store_true", help="replay in the emulator and read the exploration memory")
    e.add_argument("--per", type=int, default=WINDOW)
    c = sub.add_parser("check", help="does each logged checkpoint restore to the next turn's logged facts?")
    c.add_argument("paths", nargs="+")
    p = sub.add_parser("points", help="choose the decision points and write them")
    p.add_argument("paths", nargs="*", help="trials or runs (default: the Dec 1 12B games and bench trials)")
    p.add_argument("--out", default=str(POINTS_FILE))
    p.add_argument("--per-class", type=int, default=8)
    p.add_argument("--state-dir", default=str(ROOT / "probes" / "score_point_states"))
    p.add_argument("--print", action="store_true")
    r = sub.add_parser("run", help="send each point's prompt in each arm and judge the replies")
    r.add_argument("--points", default=str(POINTS_FILE))
    r.add_argument("--only", default=None, help="comma-separated point ids")
    r.add_argument("--classes", default=None, help="comma-separated classes")
    r.add_argument("--arms", default=",".join(ARMS), help="A to E (default all; E is left out where the run had no screenshot)")
    r.add_argument("--seeds", type=int, default=5)
    r.add_argument("--out", default=None, help="folder for the states and results (default: probes/score_<time>)")
    r.add_argument("--json", default=None, help="results file (default: OUT/results.json)")
    r.add_argument("--dry-run", action="store_true", help="print the sections and options; send nothing")
    q = sub.add_parser("report", help="the report of a results file")
    q.add_argument("results")
    args = parser.parse_args(argv)
    args.client = client
    if args.rom is None:
        args.rom = os.environ.get("POKEMON_ROM")
    return {"events": cmd_events, "check": cmd_check, "points": cmd_points, "run": cmd_run,
            "report": cmd_report}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
