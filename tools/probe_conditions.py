"""Would goals with a condition the harness checks help? A probe on logged games (docs/design_goal_conditions.md).

    .venv/bin/python tools/probe_conditions.py goals [--out tools/probe_conditions_goals.json] [--print]
    .venv/bin/python tools/probe_conditions.py build [--dry-run] [--out DIR]
    .venv/bin/python tools/probe_conditions.py sample CONFIG.toml [--n 5] [--out DIR] [--only ID,ID]
    .venv/bin/python tools/probe_conditions.py replay [--goals FILE] [--json OUT] [--six] [--tiles-only]
    .venv/bin/python tools/probe_conditions.py report RESULTS.json

The design lets a goal carry one condition from a fixed list, checked from RAM every turn:
``{"in": PLACE}``, ``{"at": [x, y], "in": PLACE}``, ``{"talked": [x, y], "in": PLACE}``, ``{"have": ITEM}``,
``{"gone": ITEM}``, ``{"party": N}``; after the first count the user added (Dec 3, 2026)
``{"talked": "PERSON", "in": PLACE}`` (a person the game showed by that name, followed wherever they walk; a
``talked`` at a tile also follows the person who stood there at the write), ``{"healed": true}`` (every party
member at full HP) and ``{"left": PLACE}`` (anywhere but that place and the places inside it). The goals file
keeps the first count's six-form annotation as ``condition_six``; ``replay --six --tiles-only`` gives the first
count's replay. Its "Test before building" has three steps; this tool serves all three.

1. **goals**: every goal and side goal the local 12B wrote in the four whole games of Dec 1, 2026
   (``GAMES``), from the list changes of each turn (``extra.knowledge.changes``) and of each reflection
   (``extra.reflection.changes``), checked against the goals every logged prompt shows. One entry per
   (game, list, text) with the turn it was first written, the turns it was shown and how it left. The
   hand annotation (``condition``, ``form``, ``reason``, ``finished_turn``, ``also_ok``) is kept when the
   file is written again.
2. **build** / **sample**: ``CHOSEN``, 30 logged turns in which the model wrote a goal (chosen by
   ``choose_turns`` before any sampling), each prompt rebuilt as logged with ``RULES_TEXT`` added to its
   rules (a play prompt keeps its screenshot; a reflection prompt has none). ``sample`` sends each prompt
   ``--n`` times (seed 0 is the logged call's seed, with its thinking level and reply cap) and records per
   reply: the goals and side goals sent, which carry ``until``, whether each condition is valid against
   the names known at that turn (``known_names``), and whether it means what the text says (judged from
   the step-1 annotation of the same text: ``faithful`` true, false, or None when no annotation fits).
3. **replay**: with the hand conditions as an upper bound, the first turn each condition held (from the
   facts of the turn records), against the turn the model took the goal off or the game's end: prompts
   shown under finished goals with and without the check, and which long-held goals would have been
   refused at the write.

Turn arithmetic: the prompt of turn U shows the lists as left by the replies and reflections of turns
before U. A play reply's goal is written at turn T and first checked on the observation of turn T+1; a
reflection logged in turn T ran after that turn's act and is first checked at T+1 too. A condition that
holds at observation U takes the goal off before prompt U is built. A ``talked`` counts a conversation or
reading during an act of turn T or later (the tile faced when the act ended with text seen, and any tile
the feedback names as a sign read or a tile walked next to); its goal comes off at the next observation.
Writes only where ``--out`` / ``--json`` say (default under ``probes/``), never into a run folder.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

GOALS_FILE = ROOT / "tools" / "probe_conditions_goals.json"

GAMES: dict[str, str] = {
    # id: run folder under runs/ (docs/plan_2026-12-01_unattended.md, 12:36 to 14:57)
    "g1": "runs/20261201-112234_gemma-4-12b-it-qat-q4_0_open_run_full",   # names, seed 1001, 300 turns
    "g2": "runs/20261201-123454_gemma-4-12b-it-qat-q4_0_open_run_full",   # buttons, seed 1001, 300 turns
    "g3": "runs/20261201-134753_gemma-4-12b-it-qat-q4_0_open_run_full",   # names, seed 1002, 150 turns
    "g4": "runs/20261201-142620_gemma-4-12b-it-qat-q4_0_open_run_full",   # buttons, seed 1002, 150 turns
}

LISTS = ("goals", "side_goals")
FORMS = ("in", "left", "at", "talked", "have", "gone", "party", "healed")
KINDS = ("in", "left", "at", "talked_tile", "talked_person", "have", "gone", "party", "healed")
"""The nine forms (the user's decision of Dec 3, 2026, after the first count): the design's six, ``talked`` also
with a person's name, ``left`` and ``healed``. ``kind_of`` tells the two ``talked`` apart."""

RULES_TEXT_SIX = (
    '  A goal or side goal may be {"text": "...", "until": C}: it comes off by itself once C holds. C is one of '
    '{"in": "PLACE"}, {"at": [x, y], "in": "PLACE"} (on or next to that tile), {"talked": [x, y], "in": "PLACE"} '
    '(talked to or checked what is there), {"have": "ITEM"}, {"gone": "ITEM"} (no longer in your bag), '
    '{"party": N} (N or more in your party). Use only names the game has shown you. Leave "until" out when none fits.'
)
"""The first rules line (six forms), kept for comparison."""

RULES_TEXT = (
    '  A goal or side goal may be {"text": "...", "until": C}: it comes off by itself once C holds. C is one of '
    '{"in": "PLACE"}, {"left": "PLACE"} (you are out of it), {"at": [x, y], "in": "PLACE"} (on or next to that '
    'tile), {"talked": [x, y], "in": "PLACE"} (talked to or checked what is there), {"talked": "PERSON", "in": '
    '"PLACE"} (talked to them, wherever they walk), {"have": "ITEM"}, {"gone": "ITEM"} (no longer in your bag), '
    '{"party": N} (N or more in your party), {"healed": true} (your whole party at full HP). Use only names the '
    'game has shown you. Leave "until" out when none fits.'
)
"""The rules the design implies, added to the system part right after the "side_goals" field (after "goals"
when a prompt has no side goals). Generic words only, as the other examples (rule 8)."""

EXAMPLE_TEXT = (
    ' For example: "goals": [{"text": "Buy a Potion at the shop", "until": {"have": "Potion"}}, '
    '{"text": "Leave this town by its north road", "until": {"left": "PLACE"}}, "Look for a way forward"] '
    '(PLACE is the name of the town you are in; the last goal has no condition).'
)
"""``sample --example`` (Dec 5, 2026): one worked example after the rules line, the arm the Dec 3 result left
untried (the 12B sent the bare word "gone" or "left" in 42 of 67 conditions)."""


# --- names ---------------------------------------------------------------------------------------------

def fold(text: str) -> str:
    """A name as compared (``harness.gen3.places.fold``): no accents, case folded, one space; also straight
    quotes for curly ones."""
    text = str(text).replace("’", "'").replace("‘", "'")
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(plain.casefold().split())


def short_form(label: str) -> str:
    """"Pallet Town - Professor Oak's Lab" -> "Professor Oak's Lab"; a town's own label is itself."""
    return label.split(" - ", 1)[1] if " - " in label else label


def resolve_place(name: Any, places: Iterable[str]) -> tuple[str | None, str]:
    """The place label ``name`` means among ``places`` (full labels), and why not when None: an exact full
    label, else an exact short form, else a part found in exactly one label (as ``go_to``)."""
    if not isinstance(name, str) or not name.strip():
        return None, "not_a_name"
    want = fold(name)
    places = list(dict.fromkeys(places))
    for p in places:
        if fold(p) == want:
            return p, "ok"
    shorts = [p for p in places if fold(short_form(p)) == want]
    if len(shorts) == 1:
        return shorts[0], "ok"
    parts = [p for p in places if want in fold(p)]
    if len(parts) == 1:
        return parts[0], "ok"
    return None, "ambiguous" if len(parts) > 1 or len(shorts) > 1 else "unknown_place"


def resolve_item(name: Any, items: Iterable[str]) -> tuple[str | None, str]:
    if not isinstance(name, str) or not name.strip():
        return None, "not_a_name"
    want = fold(name)
    for it in items:
        if fold(it) == want or fold(it) + "s" == want or fold(it) == want + "s":
            return it, "ok"
    return None, "unknown_item"


@dataclass
class Known:
    """The names the game had shown by a turn: places (full location labels: visited, or named as where an
    exit leads), items (held, or named in text shown)."""
    places: list[str] = field(default_factory=list)
    items: list[str] = field(default_factory=list)
    persons: list[str] = field(default_factory=list)
    """Names a person was shown by: the exploration memory's labels ("fat man") and the names it quotes
    ("OAK" in 'professor "OAK"'), speaker labels ("MOM:"), and names in capitals in text shown ("PROF. OAK");
    the last is lax (it also takes "PALLET TOWN"), which only matters for judging a model's names."""


LEADS_TO = re.compile(r"(?m)^- [^\n:]*: leads to ([^;,\n]+)")
"""An exit line of the explored text: "- door (6,7): leads to your house 1F, used 11 times; ...", "- north edge at
x=12..13: leads to Route 1; ..."."""


def known_names(records: Sequence[dict[str, Any]], turn: int, vocabulary: Iterable[str] = ()) -> Known:
    """Names known when the prompt of ``turn`` was shown: places visited at any turn up to it and places an
    exit was said to lead to in a prompt up to it (short names, matched to labels when they can be); items
    in the bag up to it, and ``vocabulary`` names found in text shown up to it."""
    labels: list[str] = []
    named: list[str] = []
    items: list[str] = []
    shown_text: list[str] = []
    for r in records:
        if r["turn"] > turn:
            break
        loc = (r.get("extra") or {}).get("location") or (r.get("facts") or {}).get("location")
        if loc and loc not in labels:
            labels.append(loc)
        for m in LEADS_TO.finditer(r.get("prompt") or ""):
            n = m.group(1).strip()
            if n and n not in named:
                named.append(n)
        for it in bag_items(r.get("facts")):
            if it not in items:
                items.append(it)
        if r["turn"] < turn:
            shown_text.extend(t for t in ((r.get("extra") or {}).get("seen_text") or []) if isinstance(t, str))
        dt = (r.get("extra") or {}).get("dialog_text")
        if isinstance(dt, str):
            shown_text.append(dt)
    for label in list(labels):
        town = label.split(" - ", 1)[0]
        if town != label and town not in labels:
            labels.append(town)      # "Pallet Town - your house 2F" shows the name "Pallet Town"
    for n in named:
        if resolve_place(n, labels)[0] is None:
            labels.append(n)         # "leads to Route 1" before Route 1 was entered
    blob = fold(" ".join(shown_text))
    for v in vocabulary:
        if v not in items and fold(v) and re.search(r"(?<![a-z])" + re.escape(fold(v)) + r"(?:e?s)?(?![a-z])", blob):
            items.append(v)
    persons: list[str] = []

    def add(n: str) -> None:
        n = " ".join(n.split())
        if n and n not in persons:
            persons.append(n)

    for r in records:
        if r["turn"] > turn:
            break
        _place, entries = people_of(r)
        for e in entries:
            add(e["label"])
            if e["quoted"]:
                add(e["quoted"])
    for t in shown_text:
        for box in t.split("\n\n"):
            m = SPEAKER.match(box)
            if m:
                add(m.group(1))
        for m in CAPS_NAME.finditer(t):
            add(m.group(0))
    return Known(labels, items, persons)


SPEAKER = re.compile(r"^([A-Z][A-Z0-9 .'é-]{0,18}):")
"""A box that starts with a speaker label: "OAK: Hey! Wait!", "MOM: ...Right."."""

CAPS_NAME = re.compile(r"(?:PROF\. )?[A-Z][A-Z'é]+(?: [A-Z][A-Z'é]+)*")
"""A run of words in capitals in the game's text ("PROF. OAK", "BLUE", "TRAINER TIPS")."""

PEOPLE_LINE = re.compile(r"^People (?:and things )?seen here[^:]*: (.*)$", re.M)
PEOPLE_ENTRY = re.compile(r'^(?P<label>[^"(]+?)(?: "(?P<quoted>[^"]+)")? \((?P<x>\d+),(?P<y>\d+)\)(?: (?P<status>.*))?$')


def people_of(rec: dict[str, Any]) -> tuple[str | None, list[dict[str, Any]]]:
    """The people and things the explored text of a turn lists for the place the player is in: label, quoted
    name, last-seen tile, and how many times talked to or checked (0 when "not ... yet")."""
    ex = rec.get("extra") or {}
    m = PEOPLE_LINE.search(ex.get("explored_text") or "")
    if not m:
        return ex.get("location"), []
    body = re.sub(r', (?:said|showed) (?:"[^"]*"|the same)', "", m.group(1).rstrip("."))
    out = []
    for part in body.split("; "):
        e = PEOPLE_ENTRY.match(part.strip())
        if not e:
            continue
        status = e.group("status") or ""
        n = re.match(r"(?:talked to|checked)(?: (\d+) times)?", status)
        count = 0 if status.startswith("not ") or not n else int(n.group(1) or 1)
        if "already beaten" in status:
            count = max(count, 1)
        out.append({"label": e.group("label").strip(), "quoted": e.group("quoted"),
                    "tile": (int(e.group("x")), int(e.group("y"))), "count": count})
    return ex.get("location"), out


def name_matches(name: str, other: str | None) -> bool:
    """A person's name as written against a name the game showed: the same after folding, or one is the
    other's last words ("PROF. OAK" and "OAK"; "fat man" and "man")."""
    if not isinstance(name, str) or not other:
        return False
    a, b = fold(name), fold(other)
    return a == b or a.endswith(" " + b) or b.endswith(" " + a)


def bag_items(facts: dict[str, Any] | None) -> list[str]:
    bag = ((facts or {}).get("snapshot") or {}).get("bag") or {}
    out = []
    for pocket in bag.values():
        for it in pocket or []:
            if isinstance(it, dict) and it.get("name"):
                out.append(it["name"])
    return out


def party_size(facts: dict[str, Any] | None) -> int | None:
    f = facts or {}
    snap = f.get("snapshot") or {}
    if isinstance(snap.get("party_count"), int):
        return snap["party_count"]
    if isinstance(f.get("party"), list):
        return len(f["party"])
    return None


# --- conditions ----------------------------------------------------------------------------------------

def _xy(v: Any) -> tuple[int, int] | None:
    if isinstance(v, (list, tuple)) and len(v) == 2 and all(isinstance(a, int) and not isinstance(a, bool) for a in v):
        return int(v[0]), int(v[1])
    return None


def check_condition(cond: Any, known: Known) -> tuple[bool, str]:
    """Is ``cond`` one of the nine forms, with names the game had shown? ``(ok, why)``; ``why`` names the
    first fault (``not_an_object``, ``unknown_form``, ``bad_tile``, ``unknown_person``, ``unknown_place``,
    ``ambiguous``, ``unknown_item``, ``bad_number``, ``bad_value``)."""
    if not isinstance(cond, dict) or not cond:
        return False, "not_an_object"
    keys = set(cond)
    if keys == {"in"}:
        return _place_ok(cond["in"], known)
    if keys == {"left"}:
        return _place_ok(cond["left"], known)
    if keys == {"healed"}:
        return (True, "ok") if cond["healed"] is True else (False, "bad_value")
    if keys == {"talked", "in"} and isinstance(cond["talked"], str):
        if not any(name_matches(cond["talked"], p) for p in known.persons):
            return False, "unknown_person"
        return _place_ok(cond["in"], known)
    if keys in ({"at", "in"}, {"talked", "in"}):
        tile = _xy(cond.get("at", cond.get("talked")))
        if tile is None:
            return False, "bad_tile"
        return _place_ok(cond["in"], known)
    if keys in ({"have"}, {"gone"}):
        item = resolve_item(cond.get("have", cond.get("gone")), known.items)
        return (True, "ok") if item[0] else (False, item[1])
    if keys == {"party"}:
        n = cond["party"]
        return (True, "ok") if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= 6 else (False, "bad_number")
    return False, "unknown_form"


def _place_ok(name: Any, known: Known) -> tuple[bool, str]:
    p, why = resolve_place(name, known.places)
    return (True, "ok") if p else (False, why)


def form_of(cond: Any) -> str | None:
    if not isinstance(cond, dict):
        return None
    for f in ("at", "talked", "left", "in", "have", "gone", "party", "healed"):
        if f in cond:
            return f
    return None


def kind_of(cond: Any) -> str | None:
    """``form_of`` with ``talked`` split into ``talked_tile`` and ``talked_person``."""
    f = form_of(cond)
    if f == "talked":
        return "talked_person" if isinstance(cond["talked"], str) else "talked_tile"
    return f


def same_condition(a: Any, b: Any, places: Sequence[str]) -> bool:
    """Two conditions mean the same: the same form, the same place (resolved among ``places``), the same tile
    (an ``at`` within one tile), the same person (``name_matches``), the same item (folded), the same number."""
    fa, fb = kind_of(a), kind_of(b)
    if fa is None or fa != fb or set(a) != set(b):
        return False
    for key in ("in", "left"):
        if key in a:
            pa, pb = resolve_place(a[key], places)[0], resolve_place(b[key], places)[0]
            if pa is None or pa != pb:
                return False
    if fa == "talked_person":
        return name_matches(a["talked"], b["talked"])
    if fa == "healed":
        return a["healed"] is True and b["healed"] is True
    if fa in ("at", "talked_tile"):
        fa = "at" if fa == "at" else "talked"
        ta, tb = _xy(a[fa]), _xy(b[fa])
        if ta is None or tb is None:
            return False
        tol = 1 if fa == "at" else 0
        if abs(ta[0] - tb[0]) + abs(ta[1] - tb[1]) > tol:
            return False
    if fa in ("have", "gone"):
        return fold(a[fa]).rstrip("s") == fold(b[fa]).rstrip("s")
    if fa == "party":
        return a["party"] == b["party"]
    return True


def faced_tile(x: int, y: int, facing: str | None) -> tuple[int, int] | None:
    d = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}.get(str(facing or "").lower())
    return None if d is None else (x + d[0], y + d[1])


NAMED_TILE = re.compile(r"(?:sign|next to|facing the sign at|item ball|person|someone) (?:at )?\((\d+),(\d+)\)")


def talks_of(records: Sequence[dict[str, Any]]) -> dict[int, list[tuple[str, tuple[int, int]]]]:
    """For each turn, the (place label, tile) pairs a conversation or reading started at during its act:
    when text was seen in the act, the tile faced at the next observation, and the tiles the feedback names
    beside a reading ("the sign at (x,y)", "next to (x,y)")."""
    out: dict[int, list[tuple[str, tuple[int, int]]]] = {}
    for i, r in enumerate(records):
        seen = (r.get("extra") or {}).get("seen_text") or []
        nxt = records[i + 1] if i + 1 < len(records) else None
        nf = (nxt or {}).get("facts") or {}
        opened = bool(seen) or (nf.get("mode_detail") in ("dialog", "yes_no", "multichoice"))
        if not opened or nxt is None:
            continue
        place = (nxt.get("extra") or {}).get("location") or nf.get("location")
        tiles: list[tuple[int, int]] = []
        if isinstance(nf.get("x"), int) and isinstance(nf.get("y"), int):
            t = faced_tile(nf["x"], nf["y"], nf.get("facing"))
            if t:
                tiles.append(t)
        for m in NAMED_TILE.finditer(r.get("feedback") or ""):
            t = (int(m.group(1)), int(m.group(2)))
            if t not in tiles:
                tiles.append(t)
        if place:
            out[r["turn"]] = [(place, t) for t in tiles]
    return out


def holds(cond: dict[str, Any], facts: dict[str, Any] | None, places: Sequence[str]) -> bool | None:
    """Does a state condition hold on these facts? None when the facts cannot say (a lag frame's reading)."""
    f = facts or {}
    form = form_of(cond)
    if form in ("in", "at"):
        loc = f.get("location")
        if not loc:
            return None
        want = resolve_place(cond["in"], places)[0]
        if want is None or loc != want:
            return False
        if form == "in":
            return True
        t = _xy(cond["at"])
        if t is None or not isinstance(f.get("x"), int):
            return None
        return abs(f["x"] - t[0]) + abs(f["y"] - t[1]) <= 1
    if form in ("have", "gone"):
        snap = f.get("snapshot") or {}
        if "bag" not in snap:
            return None
        held = any(fold(n).rstrip("s") == fold(cond[form]).rstrip("s") for n in bag_items(f))
        return held if form == "have" else not held
    if form == "party":
        n = party_size(f)
        return None if n is None else n >= cond["party"]
    if form == "left":
        loc = f.get("location")
        if not loc:
            return None
        want = resolve_place(cond["left"], places)[0]
        if want is None:
            return False
        return loc != want and not loc.startswith(want + " - ")    # a town's buildings are inside it
    if form == "healed":
        party = f.get("party")
        if not isinstance(party, list) or not party:
            return None if party is None else False
        if not all(isinstance(m, dict) and isinstance(m.get("hp"), int) and isinstance(m.get("max_hp"), int) for m in party):
            return None
        return all(0 < m["hp"] == m["max_hp"] for m in party)
    return None


# --- goal lists over a game ------------------------------------------------------------------------------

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


def game_records(game: str) -> list[dict[str, Any]]:
    return load_records(ROOT / GAMES[game] / "trial_1")


def changes_of(rec: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """The knowledge changes of a turn record in the order they were applied: the reply's, then the
    reflection's that ran after its act."""
    ex = rec.get("extra") or {}
    out = [("play", c) for c in ((ex.get("knowledge") or {}).get("changes") or [])]
    out += [("reflection", c) for c in ((ex.get("reflection") or {}).get("changes") or [])]
    return out


@dataclass
class Write:
    turn: int
    source: str          # play or reflection
    list: str            # goals or side_goals
    text: str
    new: bool            # not in that list just before
    place: str | None = None   # where the player was when it was written (the change's own label)


def timeline(records: Sequence[dict[str, Any]]) -> tuple[dict[int, dict[str, list[str]]], list[Write], list[dict[str, Any]]]:
    """(shown, writes, removals). ``shown[U]`` is the lists the prompt of turn U showed (rebuilt from the
    changes of the turns before it); ``writes`` every list change that brought a text in; ``removals`` every
    text that left a list, with the turn, source and how (``done``, ``left_out``)."""
    lists: dict[str, list[str]] = {k: [] for k in LISTS}
    shown: dict[int, dict[str, list[str]]] = {}
    writes: list[Write] = []
    removals: list[dict[str, Any]] = []
    for r in records:
        shown[r["turn"]] = {k: list(v) for k, v in lists.items()}
        for source, c in changes_of(r):
            if c.get("kind") not in LISTS:
                continue
            old, new = list(c.get("old") or []), list(c.get("new") or [])
            for t in new:
                if t not in old:
                    writes.append(Write(r["turn"], source, c["kind"], t, True, c.get("place")))
            for t in old:
                if t not in new:
                    removals.append({"turn": r["turn"], "source": source, "list": c["kind"], "text": t,
                                     "how": "done" if c.get("reason") == "done" else "left_out"})
            lists[c["kind"]] = new
    return shown, writes, removals


def prompt_goals(prompt: str) -> dict[str, list[str]]:
    """The goals and side goals a logged prompt shows (the square-bracket tags removed)."""
    out: dict[str, list[str]] = {}
    for key, head in (("goals", "## Your goals\n"), ("side_goals", "## Side goals: things to look at when you are near them\n")):
        i = prompt.find(head)
        items: list[str] = []
        if i >= 0:
            body = prompt[i + len(head):].split("\n\n", 1)[0]
            for line in body.splitlines():
                m = re.match(r"^(?:\d+\.|-) (.*?)(?:\s+\[[^\]]*\])?$", line)
                if m:
                    items.append(m.group(1).strip())
        out[key] = items
    return out


def check_timeline(records: Sequence[dict[str, Any]]) -> list[int]:
    """Turns whose logged prompt shows other goals than the rebuilt lists (should be none)."""
    shown, _w, _r = timeline(records)
    bad = []
    for r in records:
        got = prompt_goals(r.get("prompt") or "")
        if not r.get("prompt"):
            continue
        if any(got.get(k, []) != shown[r["turn"]][k] for k in LISTS):
            bad.append(r["turn"])
    return bad


def goal_entries(game: str, records: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """One entry per (list, text) of a game: first write, the turns it was shown, how it left."""
    shown, writes, removals = timeline(records)
    last = records[-1]["turn"] if records else 0
    by: dict[tuple[str, str], dict[str, Any]] = {}
    for w in writes:
        key = (w.list, w.text)
        e = by.get(key)
        if e is None:
            by[key] = e = {"game": game, "run": GAMES[game], "list": w.list, "text": w.text, "turn": w.turn,
                           "source": w.source, "place": w.place, "writes": []}
        e["writes"].append([w.turn, w.source])
    for e in by.values():
        turns = [u for u, ls in shown.items() if e["text"] in ls[e["list"]]]
        e["shown_turns"] = len(turns)
        e["shown_spans"] = spans(turns)
        outs = [x for x in removals if x["list"] == e["list"] and x["text"] == e["text"]]
        e["left"] = [[x["turn"], x["source"], x["how"]] for x in outs]
        still = e["text"] in timeline_end(records)[e["list"]]
        e["at_end"] = still
        e["last_shown"] = max(turns) if turns else None
        e["game_end"] = last
    return sorted(by.values(), key=lambda e: (e["turn"], e["list"], e["text"]))


def timeline_end(records: Sequence[dict[str, Any]]) -> dict[str, list[str]]:
    lists: dict[str, list[str]] = {k: [] for k in LISTS}
    for r in records:
        for _s, c in changes_of(r):
            if c.get("kind") in LISTS:
                lists[c["kind"]] = list(c.get("new") or [])
    return lists


def spans(turns: Sequence[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for t in sorted(turns):
        if out and t == out[-1][1] + 1:
            out[-1][1] = t
        else:
            out.append([t, t])
    return out


ANNOTATION_KEYS = ("form", "condition", "also_ok", "reason", "finished_turn", "finished_why", "literal",
                   "form_six", "condition_six", "reason_six", "names_known")


def merge_annotations(entries: list[dict[str, Any]], old: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the hand fields of entries already in the file (matched by game, list, text)."""
    hand = {(o["game"], o["list"], o["text"]): o for o in old}
    for e in entries:
        o = hand.get((e["game"], e["list"], e["text"]))
        if o:
            for k in ANNOTATION_KEYS:
                if k in o:
                    e[k] = o[k]
    return entries


def annotation_for(text: str, game: str | None, annotated: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """The step-1 annotation of the same text (the same game's first, else any), or None. A copied tag
    ("  [in Pallet Town; written turn 76]") is not part of the text."""
    text = re.sub(r"\s*\[[^\]]*\]\s*$", "", text or "")
    same = [a for a in annotated if fold(a["text"]) == fold(text) and "condition" in a]
    if not same:
        return None
    mine = [a for a in same if a["game"] == game]
    return (mine or same)[0]


# --- step 3: replay ----------------------------------------------------------------------------------------

def track_people(records: Sequence[dict[str, Any]], place: str, base_turn: int, pick_base, pick_new=None) -> int | None:
    """The first turn U > ``base_turn`` whose explored text, in ``place``, shows a tracked person or thing talked to
    (or checked) more times than when tracking began. Tracked: the entries of the last listing of ``place`` at or
    before ``base_turn`` that ``pick_base`` takes, and any later entry ``pick_new`` takes; each is followed from
    listing to listing by its label and the nearest tile (people walk). A later entry starts from the count the
    same label nearest to its tile had in any listing before ``base_turn`` (0 if none)."""
    listings = []
    for r in records:
        loc, entries = people_of(r)
        if loc == place and entries:
            listings.append((r["turn"], entries))
    before = [(u, es) for u, es in listings if u <= base_turn]
    tracked = [dict(label=e["label"], tile=e["tile"], base=e["count"]) for e in (before[-1][1] if before else []) if pick_base(e)]

    def history_count(e: dict[str, Any]) -> int:
        best = None
        for _u, es in before:
            for o in es:
                if o["label"] == e["label"]:
                    d = abs(o["tile"][0] - e["tile"][0]) + abs(o["tile"][1] - e["tile"][1])
                    if best is None or d <= best[0]:
                        best = (d, o["count"])
        return best[1] if best else 0

    for u, es in listings:
        if u <= base_turn:
            continue
        used: set[int] = set()
        for t in tracked:
            cands = sorted((abs(e["tile"][0] - t["tile"][0]) + abs(e["tile"][1] - t["tile"][1]), i)
                           for i, e in enumerate(es) if e["label"] == t["label"] and i not in used)
            if not cands:
                continue
            i = cands[0][1]
            used.add(i)
            t["tile"] = es[i]["tile"]
            if es[i]["count"] > t["base"]:
                return u
        if pick_new is not None:
            for i, e in enumerate(es):
                if i in used or not pick_new(e):
                    continue
                t = dict(label=e["label"], tile=e["tile"], base=history_count(e))
                tracked.append(t)
                used.add(i)
                if e["count"] > t["base"]:
                    return u
    return None


def speakers_of(records: Sequence[dict[str, Any]]) -> dict[int, tuple[set[str], list[str]]]:
    """For each act with a box that starts with a speaker label: the places it began and ended in, and the
    labels ("OAK: Hey! Wait!" in Pallet Town, the act ending in the lab)."""
    out: dict[int, tuple[set[str], list[str]]] = {}
    for i, r in enumerate(records):
        labels = []
        for box in (r.get("extra") or {}).get("seen_text") or []:
            m = SPEAKER.match(box) if isinstance(box, str) else None
            if m and m.group(1) not in labels:
                labels.append(m.group(1))
        if labels:
            places = {(r.get("extra") or {}).get("location")}
            if i + 1 < len(records):
                places.add((records[i + 1].get("extra") or {}).get("location"))
            out[r["turn"]] = ({p for p in places if p}, labels)
    return out


def at_tile(entry: dict[str, Any], tile: tuple[int, int]) -> bool:
    return entry["tile"] == tile


def tile_label(records: Sequence[dict[str, Any]], view: int, tile: tuple[int, int]) -> str | None:
    """The label of the person or thing the texts of turn ``view`` place at ``tile`` when the explored list
    (only the nearest few) leaves it out: "The worker at (2,12) has not been talked to." in an untried list."""
    rec = next((r for r in records if r["turn"] == view), None)
    if rec is None:
        return None
    ex = rec.get("extra") or {}
    texts = [ex.get(k) or "" for k in ("explored_text", "untried_text", "untried_reach_text", "map_memory_text")]
    texts.append(rec.get("prompt") or "")
    pat = re.compile(r"(?:[Tt]he |\d )?([a-z][a-z -]*?) (?:at )?\(" + str(tile[0]) + "," + str(tile[1]) + r"\)")
    labels = {e["label"] for r in records for e in people_of(r)[1]}
    for t in texts:
        for m in pat.finditer(t):
            words = m.group(1).split()
            for k in range(len(words)):     # the longest tail of the words that is a known label
                cand = " ".join(words[k:])
                if cand in labels:
                    return cand
    return None


def first_hold(entry: dict[str, Any], records: Sequence[dict[str, Any]], talks: dict[int, list] | None = None,
               known_places: Sequence[str] | None = None, cond: Any = "from_entry", follow: bool = True) -> int | None:
    """The first observation turn U after the write at which the hand condition (``entry["condition"]``, or
    ``cond``) holds: the goal would come off before prompt U. None if it never does.

    A ``talked`` at a tile holds on a reading there (``talks_of``) and, when a person or thing stood on that tile
    when the goal was written (the explored text's list at ``write_view``), on that one being talked to or
    checked again wherever it walked. A ``talked`` with a name holds on any person whose label or quoted name
    matches being talked to (``track_people``), or on a box spoken under that speaker label in that place.
    ``follow=False`` is the first count's literal tile: only a reading at the tile itself."""
    cond = entry.get("condition") if cond == "from_entry" else cond
    if not isinstance(cond, dict):
        return None
    t0 = entry["turn"]
    view = write_view(entry)
    places = list(known_places) if known_places is not None else all_places(records)
    kind = kind_of(cond)
    if kind in ("talked_tile", "talked_person"):
        want_place = resolve_place(cond["in"], places)[0]
        found: list[int] = []
        if kind == "talked_tile":
            talks = talks_of(records) if talks is None else talks
            tile = _xy(cond["talked"])
            for r in records:
                u = r["turn"]
                if u >= view and any(place == want_place and t == tile for place, t in talks.get(u, [])):
                    found.append(u + 1)
                    break
            if want_place and follow:
                h = track_people(records, want_place, view, lambda e: at_tile(e, tile))
                label = None if h is not None else tile_label(records, view, tile)
                if label:    # the list of the nearest few left it out: follow that label from where it was
                    h = track_people(records, want_place, view, lambda e: False, lambda e: e["label"] == label)
                if h is not None:
                    found.append(h)
        else:
            name = cond["talked"]
            pick = lambda e: name_matches(name, e["label"]) or name_matches(name, e["quoted"])  # noqa: E731
            if want_place:
                h = track_people(records, want_place, view, pick, pick)
                if h is not None:
                    found.append(h)
            for a, (where, labels) in sorted(speakers_of(records).items()):
                if a >= view and want_place in where and any(name_matches(name, lab) for lab in labels):
                    found.append(a + 1)
                    break
        return min(found) if found else None
    for r in records:
        if r["turn"] <= t0:
            continue
        h = holds(cond, r.get("facts"), places)
        if h:
            return r["turn"]
    return None


def write_view(entry: dict[str, Any]) -> int:
    """The turn whose prompt shows what the writer of a goal knew: a play reply's own turn; for a reflection
    logged in turn T, the observation after T's act (the prompt of T+1)."""
    return entry["turn"] + (1 if entry.get("source") == "reflection" else 0)


def all_places(records: Sequence[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for r in records:
        loc = (r.get("extra") or {}).get("location")
        if loc and loc not in out:
            out.append(loc)
    return out


def replay_game(game: str, entries: Sequence[dict[str, Any]], records: Sequence[dict[str, Any]],
                key: str = "condition", follow: bool = True) -> dict[str, Any]:
    """The replay of one game with the hand conditions under ``key`` ("condition": nine forms; "condition_six")."""
    shown, _w, _r = timeline(records)
    talks = talks_of(records)
    places = all_places(records)
    rows = []
    for e in entries:
        if e["game"] != game:
            continue
        shown_turns = [u for u, ls in shown.items() if e["text"] in ls[e["list"]]]
        cond = e.get(key)
        u = first_hold(e, records, talks, places, cond=cond, follow=follow)
        hand = e.get("finished_turn") if isinstance(e.get("finished_turn"), int) else None
        ends = [t for t in (u, hand) if t is not None]
        finished_at = min(ends) if ends else None
        under = [t for t in shown_turns if finished_at is not None and t >= finished_at]
        left_under = [t for t in under if u is None or t < u]     # still shown with the check on
        first = [t for t in under if e["list"] == "goals" and shown[t]["goals"][:1] == [e["text"]]]
        removed_at = e["left"][-1][0] if e.get("left") and not e.get("at_end") else None
        rows.append({
            "text": e["text"], "list": e["list"], "turn": e["turn"], "source": e.get("source"),
            "condition": cond, "form": kind_of(cond), "first_hold": u,
            "held_at_once": u is not None and u == e["turn"] + 1, "hand_finished": hand, "finished_at": finished_at,
            "removed_at": removed_at, "at_end": e.get("at_end"), "shown_turns": len(shown_turns),
            "shown_finished": len(under),
            "shown_finished_with_check": len(left_under),
            "first_goal_finished": len(first),
            "first_goal_finished_with_check": len([t for t in first if u is None or t < u]),
            "refused_at_write": e.get("literal") is not None and not check_condition(
                e["literal"], known_names(records, write_view(e)))[0],
            "literal": e.get("literal"),
        })
    return {"game": game, "turns": len(records), "rows": rows}


def replay_all(entries: Sequence[dict[str, Any]], records_of=game_records, key: str = "condition",
               follow: bool = True) -> dict[str, Any]:
    cache: dict[str, list] = {}
    games = [replay_game(g, entries, cache.setdefault(g, records_of(g)), key, follow) for g in GAMES]
    rows = [r for g in games for r in g["rows"]]

    def tot(key: str, pred=lambda r: True) -> int:
        return sum(r[key] for r in rows if pred(r))

    with_cond = [r for r in rows if isinstance(r["condition"], dict)]
    summary = {
        "goals": len(rows),
        "with_condition": len(with_cond),
        "held_before_removed": sum(1 for r in with_cond if r["first_hold"] is not None
                                   and (r["removed_at"] is None or r["first_hold"] <= r["removed_at"])),
        "never_held": sum(1 for r in with_cond if r["first_hold"] is None),
        "shown_finished": tot("shown_finished"),
        "shown_finished_with_check": tot("shown_finished_with_check"),
        "shown_finished_conditioned": tot("shown_finished", lambda r: isinstance(r["condition"], dict)),
        "shown_finished_unconditioned": tot("shown_finished", lambda r: not isinstance(r["condition"], dict)),
        "first_goal_finished": tot("first_goal_finished"),
        "first_goal_finished_with_check": tot("first_goal_finished_with_check"),
        "by_list": {k: {"shown_finished": tot("shown_finished", lambda r, k=k: r["list"] == k),
                        "shown_finished_with_check": tot("shown_finished_with_check", lambda r, k=k: r["list"] == k),
                        "shown": tot("shown_turns", lambda r, k=k: r["list"] == k),
                        "shown_no_condition": tot("shown_turns", lambda r, k=k: r["list"] == k and not isinstance(r["condition"], dict))}
                    for k in LISTS},
        "held_at_once": sum(1 for r in rows if r["held_at_once"]),
        "refused_at_write": [{"text": r["text"], "turn": r["turn"], "shown_turns": r["shown_turns"],
                              "literal": r["literal"]} for r in rows if r["refused_at_write"]],
    }
    return {"games": games, "summary": summary}


def format_replay(res: dict[str, Any]) -> str:
    lines = []
    for g in res["games"]:
        lines.append(f"== {g['game']} ({g['turns']} turns)")
        for r in g["rows"]:
            cond = json.dumps(r["condition"], ensure_ascii=False) if r["condition"] else "none"
            lines.append(f"  T{r['turn']:>3} {r['list'][:4]:4} {r['text'][:52]:52} {cond[:52]:52} "
                         f"held {r['first_hold'] if r['first_hold'] is not None else '-':>4} "
                         f"hand {r['hand_finished'] if r['hand_finished'] is not None else '-':>4} "
                         f"off {r['removed_at'] if r['removed_at'] is not None else 'end':>4} "
                         f"shown {r['shown_turns']:>3} finished {r['shown_finished']:>3} -> {r['shown_finished_with_check']:>3}")
    s = res["summary"]
    lines.append("")
    lines.append(f"goals {s['goals']}, with a hand condition {s['with_condition']}: held before the model took it off "
                 f"{s['held_before_removed']}, never held {s['never_held']}")
    lines.append(f"prompts showing a finished goal (goal-turns): {s['shown_finished']} without the check, "
                 f"{s['shown_finished_with_check']} with it ({s['shown_finished_conditioned']} under goals with a "
                 f"condition, {s['shown_finished_unconditioned']} under goals with none but a hand finish turn)")
    lines.append(f"prompts whose first goal was finished: {s['first_goal_finished']} without, "
                 f"{s['first_goal_finished_with_check']} with")
    for k, v in s["by_list"].items():
        lines.append(f"  {k}: {v['shown_finished']} goal-turns finished without the check, {v['shown_finished_with_check']} with; "
                     f"{v['shown_no_condition']} of its {v['shown']} goal-turns are under entries with no condition (never counted as finished)")
    lines.append(f"conditions that held on the first observation after the write: {s['held_at_once']}")
    lines.append(f"refused at the write (the literal condition names an unknown place): {len(s['refused_at_write'])}")
    for r in s["refused_at_write"]:
        lines.append(f"  T{r['turn']} {r['text']!r} shown {r['shown_turns']} turns, literal {json.dumps(r['literal'], ensure_ascii=False)}")
    return "\n".join(lines)


# --- step 2: the 30 prompts ------------------------------------------------------------------------------

def write_turns(records: Sequence[dict[str, Any]]) -> list[tuple[int, str, list[str]]]:
    """(turn, source, new texts) of every turn whose reply or reflection brought a text into a list."""
    _s, writes, _r = timeline(records)
    by: dict[tuple[int, str], list[str]] = collections.OrderedDict()
    for w in writes:
        by.setdefault((w.turn, w.source), []).append(w.text)
    return [(t, s, texts) for (t, s), texts in by.items()]


def resend_turns(records: Sequence[dict[str, Any]]) -> list[int]:
    """Play turns whose reply sent a goals or side_goals list that changed nothing (a goal written again)."""
    from harness.core.reply import objects_in
    out = []
    for r in records:
        raw = r.get("reply_raw") or ""
        objs = [o for o in objects_in(raw) if isinstance(o, dict) and "reasoning" in o]
        if not objs or not any(k in objs[0] for k in LISTS):
            continue
        if any(c.get("kind") in LISTS for c in ((r.get("extra") or {}).get("knowledge") or {}).get("changes") or []):
            continue
        out.append(r["turn"])
    return out


def choose_turns(records_of=game_records, n: int = 30) -> list[dict[str, Any]]:
    """The rule, fixed before any sampling: every turn of the four games whose play reply or reflection
    brought a goal or side goal in (``write_turns``), all of them; then, to reach ``n``, play turns whose
    reply sent a list that changed nothing, spread evenly over each game's such turns and shared between
    the games in proportion to their length."""
    chosen: list[dict[str, Any]] = []
    resends: dict[str, list[int]] = {}
    for g in GAMES:
        recs = records_of(g)
        for t, s, texts in write_turns(recs):
            chosen.append({"game": g, "turn": t, "source": s, "kind": "new", "texts": texts})
        resends[g] = resend_turns(recs)
    left = n - len(chosen)
    if left > 0:
        total = sum(len(v) for v in resends.values()) or 1
        share = {g: len(v) * left / total for g, v in resends.items()}
        take = {g: int(share[g]) for g in GAMES}
        for g in sorted(GAMES, key=lambda g: -(share[g] - int(share[g])))[: left - sum(take.values())]:
            take[g] += 1
        for g in GAMES:
            ts = resends[g]
            k = min(take[g], len(ts))
            picks = [ts[int((i + 0.5) * len(ts) / k)] for i in range(k)] if k else []
            for t in picks:
                chosen.append({"game": g, "turn": t, "source": "play", "kind": "resend", "texts": []})
    chosen.sort(key=lambda c: (list(GAMES).index(c["game"]), c["turn"], c["source"]))
    for i, c in enumerate(chosen, 1):
        c["id"] = f"c{i:02d}"
    return chosen


CHOSEN: list[tuple[str, str, int, str]] = [
    # (id, game, turn, source), frozen from ``choose_turns`` on Dec 3, 2026, before any sampling: the 23 turns
    # that brought a goal or side goal in, then 7 play turns that re-sent an unchanged list.
    ("c01", "g1", 1, "play"), ("c02", "g1", 5, "reflection"), ("c03", "g1", 58, "reflection"),
    ("c04", "g1", 69, "play"), ("c05", "g1", 76, "play"), ("c06", "g1", 124, "play"),
    ("c07", "g1", 170, "reflection"), ("c08", "g1", 246, "play"),
    ("c09", "g2", 1, "play"), ("c10", "g2", 57, "reflection"), ("c11", "g2", 92, "play"),
    ("c12", "g2", 102, "play"), ("c13", "g2", 103, "play"), ("c14", "g2", 121, "play"),
    ("c15", "g2", 137, "play"), ("c16", "g2", 142, "reflection"), ("c17", "g2", 170, "reflection"),
    ("c18", "g2", 183, "reflection"), ("c19", "g2", 232, "play"),
    ("c20", "g3", 1, "play"), ("c21", "g3", 4, "reflection"), ("c22", "g3", 90, "play"),
    ("c23", "g3", 91, "reflection"), ("c24", "g3", 116, "play"),
    ("c25", "g4", 1, "play"), ("c26", "g4", 7, "reflection"), ("c27", "g4", 41, "reflection"),
    ("c28", "g4", 65, "reflection"), ("c29", "g4", 103, "play"), ("c30", "g4", 141, "play"),
]
"""The 30 chosen prompts. ``build`` and ``sample`` refuse to run if ``choose_turns`` no longer gives this list."""


def logged_prompt(rec: dict[str, Any], source: str) -> tuple[str, dict[str, Any]]:
    """The logged prompt text of a turn's play call or of the reflection logged in it, and its first call."""
    ex = rec.get("extra") or {}
    if source == "reflection":
        refl = ex.get("reflection") or {}
        return refl.get("prompt") or "", ((refl.get("model_calls") or [{}])[0])
    return rec.get("prompt") or "", ((ex.get("model_calls") or [{}])[0])


def add_rules(prompt_text: str) -> str:
    """The prompt with ``RULES_TEXT`` as a line right after the "side_goals" field (else "goals")."""
    for field_line in ('- "side_goals": optional.', '- "goals": optional.'):
        i = prompt_text.find("\n" + field_line)
        if i >= 0:
            end = prompt_text.find("\n", i + 1)
            end = len(prompt_text) if end < 0 else end
            return prompt_text[:end] + "\n" + RULES_TEXT + prompt_text[end:]
    raise ValueError("the prompt has no goals field")


def estimate_tokens(text: str) -> int:
    return (len(text) + 3) // 4


def build_points(records_of=game_records) -> list[dict[str, Any]]:
    """The chosen prompts with the rules added, and what sampling needs (text, picture path, options)."""
    from tools.probe_score import split_prompt
    cache: dict[str, list] = {}
    points = []
    for cid, game, turn, source in CHOSEN:
        recs = cache.setdefault(game, records_of(game))
        rec = next(r for r in recs if r["turn"] == turn)
        text, call = logged_prompt(rec, source)
        new = add_rules(text)
        logged = split_prompt(text)
        opts = call.get("request_options") or {}
        ex = rec.get("extra") or {}
        points.append({
            "id": cid, "game": game, "run": GAMES[game], "turn": turn, "source": source,
            "location": ex.get("location"),
            "prompt": new, "image_size": list(logged.image_size) if logged.image_size else None,
            "frame": f"{GAMES[game]}/trial_1/frames/{turn:06d}.png" if logged.image_size else None,
            "logged_seed": opts.get("seed"), "logged_thinking": call.get("thinking_level"),
            # the reply's own cap: a reflection call has its own (prompt.reflection_max_tokens of the run)
            "reply_max_tokens": REFLECTION_MAX_TOKENS if source == "reflection" else None,
            # the server's count of the logged prompt (cached plus processed), to set against the probe's
            "logged_prompt_tokens": sum(v for v in ((call.get("server_timings") or {}).get("prompt_n"),
                                                    (call.get("server_timings") or {}).get("cache_n")) if isinstance(v, int)) or None,
            "rules_tokens_estimate": estimate_tokens(RULES_TEXT),
            "logged_reply": (ex.get("reflection") or {}).get("raw") if source == "reflection" else rec.get("reply_raw"),
        })
    return points


REFLECTION_MAX_TOKENS = 600
"""``prompt.reflection_max_tokens`` of all four games (their ``config.toml``)."""


def chosen_ok(records_of=game_records) -> bool:
    """Does the rule still give the frozen ``CHOSEN``? (The logs are read-only, so it always should.)"""
    return [(c["id"], c["game"], c["turn"], c["source"]) for c in choose_turns(records_of)] == [tuple(c) for c in CHOSEN]


# --- step 2: sampling ------------------------------------------------------------------------------------

def reply_object(text: str) -> dict[str, Any] | None:
    """The reply's JSON object: the whole text, a fenced block, or the first object with "reasoning"."""
    from harness.core.reply import objects_in
    s = (text or "").strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", s, re.S)
    if m:
        s = m.group(1)
    try:
        o = json.loads(s)
        if isinstance(o, dict):
            return o
    except ValueError:
        pass
    objs = [o for o in objects_in(s) if isinstance(o, dict)]
    with_r = [o for o in objs if "reasoning" in o]
    return (with_r or objs or [None])[0]


def goal_items(obj: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Every goal and side goal item of a reply as {list, text, until, has_until, shape}."""
    out = []
    for key in LISTS:
        items = (obj or {}).get(key)
        if not isinstance(items, list):
            continue
        for it in items:
            if isinstance(it, str):
                out.append({"list": key, "text": it, "until": None, "has_until": False, "shape": "text"})
            elif isinstance(it, dict):
                text = it.get("text") if isinstance(it.get("text"), str) else None
                out.append({"list": key, "text": text, "until": it.get("until"), "has_until": "until" in it,
                            "shape": "object" if text is not None else "object_no_text"})
            else:
                out.append({"list": key, "text": None, "until": None, "has_until": False, "shape": "other"})
    return out


def judge_reply(text: str, point: dict[str, Any], known: Known, annotated: Sequence[dict[str, Any]],
                places_all: Sequence[str]) -> dict[str, Any]:
    obj = reply_object(text)
    items = goal_items(obj)
    for it in items:
        if it["has_until"]:
            ok, why = check_condition(it["until"], known)
            it["valid"], it["why"] = ok, why
            ann = annotation_for(it["text"] or "", point["game"], annotated)
            if ann is None:
                it["faithful"] = None
            else:
                goods = [ann["condition"]] + list(ann.get("also_ok") or []) if isinstance(ann.get("condition"), dict) else list(ann.get("also_ok") or [])
                it["faithful"] = any(same_condition(it["until"], g, places_all) for g in goods)
                it["annotation"] = ann.get("condition")
        ann = annotation_for(it["text"] or "", point["game"], annotated)
        it["could_have"] = None if ann is None else isinstance(ann.get("condition"), dict)
    return {"json": obj is not None, "items": items,
            "n_items": len(items), "n_until": sum(1 for i in items if i["has_until"]),
            "n_valid": sum(1 for i in items if i.get("valid")),
            "n_valid_faithful": sum(1 for i in items if i.get("valid") and i.get("faithful"))}


def run_sample(points: Sequence[dict[str, Any]], n: int, client, annotated: Sequence[dict[str, Any]],
               records_of=game_records, upscale: int = 3, out=print, save=None) -> dict[str, Any]:
    """Send every point ``n`` times and judge each reply. ``client.complete(messages, seed=, thinking=,
    max_tokens=)`` as ``ModelClient``; ``save(results)`` is called after each point."""
    from tools.probe_score import messages_for, seeds_for, split_prompt
    from harness.core.model_client import ModelError
    cache: dict[str, list] = {}
    res: dict[str, Any] = {"items": [], "known": {}, "errors": 0}
    streak = 0
    for p in points:
        recs = cache.setdefault(p["game"], records_of(p["game"]))
        known = known_names(recs, write_view(p), item_vocabulary())
        res["known"][p["id"]] = {"places": known.places, "items": known.items}
        places_all = all_places(recs)
        logged = split_prompt(p["prompt"])
        png = frame_png(p, upscale) if logged.image_size else None
        messages = messages_for(logged, logged.head, png)
        for k, seed in enumerate(seeds_for(int(p.get("logged_seed") or 0), n)):
            item: dict[str, Any] = {"point": p["id"], "game": p["game"], "turn": p["turn"], "source": p["source"], "k": k, "seed": seed}
            try:
                resp = client.complete(messages, seed=seed, thinking=p.get("logged_thinking"), max_tokens=p.get("reply_max_tokens"))
                streak = 0
                item.update(raw=resp.text, thinking=getattr(resp, "thinking", "") or "", truncated=bool(resp.truncated),
                            prompt_tokens=getattr(resp, "prompt_tokens", None),
                            completion_tokens=getattr(resp, "completion_tokens", None),
                            latency_s=getattr(resp, "latency_s", None))
                item.update(judge_reply(resp.text, p, known, annotated, places_all))
            except ModelError as exc:
                streak += 1
                res["errors"] += 1
                item.update(raw="", error=str(exc))
            res["items"].append(item)
            out(f"{p['id']} {p['game']} T{p['turn']} {p['source']} seed{k}: "
                + (f"ERROR {item['error']}" if item.get("error") else
                   f"items {item['n_items']}, until {item['n_until']}, valid {item['n_valid']}, faithful {item['n_valid_faithful']}"))
            if streak >= 5:
                out("5 requests in a row failed: stopping. Is the server up?")
                if save:
                    save(res)
                return res
        if save:
            save(res)
    return res


def frame_png(point: dict[str, Any], upscale: int) -> bytes:
    from PIL import Image
    from harness.core.prompt import upscale_png
    with Image.open(ROOT / point["frame"]) as im:
        return upscale_png(im, upscale)


_VOCAB: list[str] | None = None


def item_vocabulary() -> list[str]:
    """Item names for "named in text shown": from the ROM through the profile when $POKEMON_ROM is set, else
    only what the bags held (the known items are then the bag's)."""
    global _VOCAB
    if _VOCAB is not None:
        return _VOCAB
    _VOCAB = []
    rom = os.environ.get("POKEMON_ROM")
    if rom and Path(rom).exists():
        try:
            from harness.emu.bridge import MgbaBridge
            from harness.gen3.profiles import profile_for
            prof = profile_for(MgbaBridge(rom))
            _VOCAB = [nm for i, nm in sorted(prof.item_names.items()) if i and nm and nm.strip("?- ")]
        except Exception as exc:  # the vocabulary only widens what counts as known
            print(f"(item names not read from the ROM: {exc})", file=sys.stderr)
    return _VOCAB


def sample_counts(res: dict[str, Any]) -> dict[str, Any]:
    """The numbers the design's bar needs from a results file."""
    items = [i for i in res["items"] if not i.get("error")]
    gi = [g for i in items for g in i.get("items", [])]
    could = [g for g in gi if g.get("could_have")]
    unjudged = sorted({(g["text"] or "", json.dumps(g["until"], ensure_ascii=False)) for g in gi
                       if g["has_until"] and g.get("faithful") is None})
    logged = {p["id"]: p.get("logged_prompt_tokens") for p in res.get("points", [])}
    return {
        "replies": len(items), "errors": len(res["items"]) - len(items),
        "json": sum(1 for i in items if i.get("json")),
        "replies_with_goals": sum(1 for i in items if i.get("n_items")),
        "replies_with_until": sum(1 for i in items if i.get("n_until")),
        "items": len(gi), "items_until": sum(1 for g in gi if g["has_until"]),
        "items_valid": sum(1 for g in gi if g.get("valid")),
        "invalid_why": dict(collections.Counter(g.get("why") for g in gi if g["has_until"] and not g.get("valid"))),
        "could": len(could), "could_until": sum(1 for g in could if g["has_until"]),
        "could_valid_faithful": sum(1 for g in could if g.get("valid") and g.get("faithful")),
        "faithful_judged": sum(1 for g in gi if g["has_until"] and g.get("faithful") is not None),
        "faithful": sum(1 for g in gi if g.get("faithful")),
        "unjudged": unjudged,
        "truncated": sum(1 for i in items if i.get("truncated")),
        "prompt_tokens_added": _median([i["prompt_tokens"] - logged[i["point"]] for i in items
                                        if isinstance(i.get("prompt_tokens"), int) and logged.get(i["point"])]),
    }


def _median(xs: Sequence[int]) -> float | None:
    xs = sorted(xs)
    if not xs:
        return None
    m = len(xs) // 2
    return float(xs[m]) if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def format_sample(res: dict[str, Any], annotated: Sequence[dict[str, Any]] = ()) -> str:
    c = sample_counts(res)
    pct = lambda a, b: f"{a}/{b} ({100 * a / b:.0f}%)" if b else f"{a}/0"
    lines = [f"replies {c['replies']} (errors {c['errors']}, truncated {c['truncated']}; median prompt tokens added "
             f"by the rules, by the server's count: {c['prompt_tokens_added']}), JSON {c['json']}, "
             f"with goals or side goals {c['replies_with_goals']}, with an until {c['replies_with_until']}",
             f"goal items {c['items']}: with until {pct(c['items_until'], c['items'])}, valid {c['items_valid']}; "
             f"invalid by reason {c['invalid_why']}",
             f"THE BAR: items whose text step 1 says could have a condition: {c['could']}; with a valid faithful until "
             f"{pct(c['could_valid_faithful'], c['could'])} (with any until {c['could_until']}); worth building needs at least half",
             f"until judged for meaning (the text has a step-1 annotation): {pct(c['faithful'], c['faithful_judged'])} faithful; "
             f"{len(c['unjudged'])} distinct (text, until) pairs left to judge by hand:"]
    lines += [f"  {t!r}: {u}" for t, u in c["unjudged"][:40]]
    return "\n".join(lines)


# --- commands ---------------------------------------------------------------------------------------------

def cmd_goals(args) -> int:
    out = Path(args.out)
    old = json.loads(out.read_text(encoding="utf-8"))["goals"] if out.exists() else []
    entries = []
    for g in GAMES:
        recs = game_records(g)
        bad = check_timeline(recs)
        if bad:
            print(f"{g}: the rebuilt lists differ from the logged prompts at turns {bad[:10]}", file=sys.stderr)
        entries += goal_entries(g, recs)
    entries = merge_annotations(entries, old)
    data = {"made": datetime.now().isoformat(timespec="seconds"), "games": GAMES,
            "note": "Hand fields: form (the kind of the nine that fits the text if the names were known, or null), "
                    "condition (a valid faithful condition of the nine forms with names the game had shown by the "
                    "write, or null), also_ok (other conditions that mean the same), reason, names_known (where a "
                    "name in the condition was first shown), literal (what a model writing the text literally would "
                    "send, when it is not valid), finished_turn (by hand, for a goal the check would not take off, "
                    "the first turn it was finished, or null when that cannot be told); form_six, condition_six and "
                    "reason_six are the first count's, with the design's six forms.",
            "goals": entries}
    if not args.dry_run:
        out.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(format_goals(entries, check_hand(entries)))
    if not args.dry_run:
        print(f"wrote {out}")
    return 0


def goal_shares(entries: Sequence[dict[str, Any]], key: str = "condition") -> dict[str, Any]:
    """Step 1's counts over the annotated entries: how many have a valid faithful condition (under ``key``:
    "condition", nine forms, or "condition_six"), how many a form of the list would fit with the right names,
    split by list, and weighted by the prompts each was shown in."""
    fkey = "form" if key == "condition" else "form_six"
    rkey = "reason" if key == "condition" else "reason_six"
    ann = [e for e in entries if key in e]

    def part(es: Sequence[dict[str, Any]]) -> dict[str, Any]:
        c = [e for e in es if isinstance(e.get(key), dict)]
        f = [e for e in es if e.get(fkey)]
        return {"n": len(es), "condition": len(c), "form": len(f),
                "shown": sum(e.get("shown_turns", 0) for e in es),
                "shown_condition": sum(e.get("shown_turns", 0) for e in c)}

    return {"all": part(ann), "goals": part([e for e in ann if e["list"] == "goals"]),
            "side_goals": part([e for e in ann if e["list"] == "side_goals"]),
            "distinct_texts": len({fold(e["text"]) for e in ann}),
            "forms": dict(collections.Counter(kind_of(e[key]) for e in ann if isinstance(e.get(key), dict))),
            "why_none": dict(collections.Counter((e.get(rkey) or e.get("reason") or "").split(";")[0].split(" (")[0]
                                                 for e in ann if not isinstance(e.get(key), dict)))}


def format_shares(entries: Sequence[dict[str, Any]], key: str = "condition") -> list[str]:
    sh = goal_shares(entries, key)
    lines = []
    for part in ("all", "goals", "side_goals"):
        p = sh[part]
        if not p["n"]:
            continue
        lines.append(f"{part}: {p['n']} entries; a valid faithful condition {p['condition']} "
                     f"({100 * p['condition'] / p['n']:.0f}%), a form of the list fits {p['form']} "
                     f"({100 * p['form'] / p['n']:.0f}%); weighted by prompts shown "
                     f"{p['shown_condition']}/{p['shown']} ({100 * p['shown_condition'] / max(1, p['shown']):.0f}%)")
    lines.append(f"distinct texts {sh['distinct_texts']}; forms used {sh['forms']}")
    lines.append(f"no condition, by first reason: {sh['why_none']}")
    return lines


def format_goals(entries: Sequence[dict[str, Any]], invalid: Sequence[str] = ()) -> str:
    lines = []
    for e in entries:
        cond, six = e.get("condition"), e.get("condition_six")
        line = (f"{e['game']} T{e['turn']:>3} {e['source'][:4]} {e['list'][:4]} shown {e['shown_turns']:>3} "
                f"{e['text']!r} -> {json.dumps(cond, ensure_ascii=False) if cond else ('none' if 'condition' in e else '?')}")
        if "condition_six" in e and six != cond:
            line += f"  (six forms: {json.dumps(six, ensure_ascii=False) if six else 'none'})"
        lines.append(line)
    if any("condition" in e for e in entries):
        lines += ["", "NINE FORMS"] + format_shares(entries, "condition")
    if any("condition_six" in e for e in entries):
        lines += ["", "SIX FORMS (the first count)"] + format_shares(entries, "condition_six")
    for msg in invalid:
        lines.append("HAND CONDITION NOT VALID AT ITS WRITE: " + msg)
    return "\n".join(lines)


def check_hand(entries: Sequence[dict[str, Any]], records_of=game_records) -> list[str]:
    """Each hand condition (nine and six forms) checked against the names known at its write (all must pass)."""
    bad = []
    cache: dict[str, list] = {}
    for e in entries:
        for key in ("condition", "condition_six"):
            if isinstance(e.get(key), dict):
                recs = cache.setdefault(e["game"], records_of(e["game"]))
                ok, why = check_condition(e[key], known_names(recs, write_view(e)))
                if not ok:
                    bad.append(f"{e['game']} T{e['turn']} {e['text']!r} ({key}): {why}")
    return bad


def cmd_build(args) -> int:
    if not chosen_ok():
        print("the rule no longer gives the frozen CHOSEN list; not building", file=sys.stderr)
        return 2
    points = build_points()
    print(f"{len(points)} prompts: " + ", ".join(f"{p['id']} {p['game']} T{p['turn']} {p['source'][:4]}" for p in points))
    print(f"rules text: about {estimate_tokens(RULES_TEXT)} tokens (4 characters a token)")
    if args.dry_run:
        ex = points[0]
        i = ex["prompt"].find(RULES_TEXT)
        print(f"--- example {ex['id']} ({ex['game']} T{ex['turn']} {ex['source']}), around the rules:")
        print(ex["prompt"][max(0, i - 600): i + len(RULES_TEXT) + 200])
        return 0
    out = Path(args.out) if args.out else ROOT / "probes" / f"conditions_{datetime.now():%Y%m%d-%H%M%S}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "points.json").write_text(json.dumps(points, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {out / 'points.json'}")
    return 0


def cmd_sample(args) -> int:
    from harness.core.config import load_config
    from harness.core.model_client import ModelClient
    from harness.core.runner import read_run_config
    config = load_config(args.config)
    global RULES_TEXT
    if args.example:
        RULES_TEXT = RULES_TEXT + EXAMPLE_TEXT
    if not chosen_ok():
        print("the rule no longer gives the frozen CHOSEN list; not sampling", file=sys.stderr)
        return 2
    played = read_run_config(ROOT / GAMES["g1"]).model
    for name in ("name", "temperature", "max_tokens", "thinking_style", "thinking_max_tokens", "thinking_loop_cut"):
        if getattr(config.model, name, None) != getattr(played, name, None):
            print(f"note: model.{name} is {getattr(config.model, name, None)!r} here and was "
                  f"{getattr(played, name, None)!r} in the games", file=sys.stderr)
    annotated = json.loads(Path(args.goals).read_text(encoding="utf-8"))["goals"]
    points = build_points()
    if args.only:
        want = {s.strip() for s in args.only.split(",")}
        points = [p for p in points if p["id"] in want]
    client = args.client or ModelClient(config.model)
    out = Path(args.out) if args.out else ROOT / "probes" / f"conditions_{datetime.now():%Y%m%d-%H%M%S}"
    out.mkdir(parents=True, exist_ok=True)
    meta = {"config": str(args.config), "n": args.n, "rules_text": RULES_TEXT,
            "points": [{k: v for k, v in p.items() if k != "prompt"} for p in points],
            "prompts": {p["id"]: p["prompt"] for p in points}}
    t0 = time.time()

    def save(res: dict[str, Any]) -> None:
        data = dict(res, **meta, made=datetime.now().isoformat(timespec="seconds"), seconds=round(time.time() - t0, 1))
        (out / "results.json").write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")

    res = run_sample(points, args.n, client, annotated, upscale=config.prompt.upscale, save=save)
    save(res)
    print(format_sample(dict(res, **meta), annotated))
    print(f"wrote {out / 'results.json'}")
    return 0


def cmd_replay(args) -> int:
    entries = json.loads(Path(args.goals).read_text(encoding="utf-8"))["goals"]
    key = "condition_six" if args.six else "condition"
    res = replay_all(entries, key=key, follow=not args.tiles_only)
    head = ("SIX FORMS (the first count)" if args.six else "NINE FORMS") + (", literal tiles" if args.tiles_only else "")
    print(head + "\n" + format_replay(res))
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


def cmd_report(args) -> int:
    res = json.loads(Path(args.results).read_text(encoding="utf-8"))
    annotated = json.loads(Path(args.goals).read_text(encoding="utf-8"))["goals"]
    print(format_sample(res, annotated))
    return 0


def main(argv: list[str] | None = None, *, client=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    g = sub.add_parser("goals", help="step 1: every goal and side goal of the four games")
    g.add_argument("--out", default=str(GOALS_FILE))
    g.add_argument("--dry-run", action="store_true", help="print, do not write")
    b = sub.add_parser("build", help="step 2: the 30 prompts with the rules added")
    b.add_argument("--dry-run", action="store_true")
    b.add_argument("--out", default=None)
    s = sub.add_parser("sample", help="step 2: send the prompts (calls the model)")
    s.add_argument("config")
    s.add_argument("--n", type=int, default=5)
    s.add_argument("--only", default=None)
    s.add_argument("--goals", default=str(GOALS_FILE))
    s.add_argument("--out", default=None)
    s.add_argument("--example", action="store_true", help="add one worked example after the rules line")
    r = sub.add_parser("replay", help="step 3: the hand conditions over the four games")
    r.add_argument("--goals", default=str(GOALS_FILE))
    r.add_argument("--json", default=None)
    r.add_argument("--six", action="store_true", help="the first count's six-form conditions")
    r.add_argument("--tiles-only", action="store_true", help="a talked tile is the tile only (the first count's replay)")
    q = sub.add_parser("report", help="the summary of a sample results file")
    q.add_argument("results")
    q.add_argument("--goals", default=str(GOALS_FILE))
    args = parser.parse_args(argv)
    args.client = client
    return {"goals": cmd_goals, "build": cmd_build, "sample": cmd_sample, "replay": cmd_replay,
            "report": cmd_report}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
