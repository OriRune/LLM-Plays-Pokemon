"""Does a model use the screenshot when text is present? (WP6.2) Asks questions with known answers.

    .venv/bin/python tools/probe_vision.py CONFIG.toml [--n N] [--json OUT] [--seed S]
                                           [--states a,b] [--thinking off] [--describe] [--dry-run]

In real runs the prompt holds a facts block, a text map and a screenshot, and a small model can act
as if the picture were not there. This loads real states (``STATES``), takes from each the same
three things the prompt carries (the facts, the text map, the dialog, and the frame upscaled the way
``prompt.upscale_png`` does it, 720x480 at the default factor), and asks the configured model
questions whose answers come from RAM and the tile map, never from a person:

- ``indoors``: inside a building? (``gMapHeader.mapType`` is INDOOR, 8; outdoors are town, city
  and route, 1 to 3; other types are not asked)
- ``text_box``: is a dialog or message box open? (yes: dialog, yes/no, multichoice, battle message,
  save dialog; no: free, walking; every other screen is ambiguous and is not asked)
- ``battle``: is a battle on? (mode)
- ``menu``: is a menu open? (yes: start menu, bag, party list, ...; no: free, walking, dialog;
  battle menus and the yes/no box are ambiguous and are not asked)
- ``people``: how many people are on screen besides the player? (the tile map's people inside the
  15x10 tiles the screen shows; not asked when a person stands on the top row, whose head is cut
  off, when a Pokemon-category object is on screen, or in a dialog or menu)
- ``tile``: what is on the tile above / below / left / right of the player (open, blocked, grass,
  door, sign, person; the tile map's class, not asked for ledges, stairs, mats, counters, water,
  items or ground off the map). ``--n`` is how many of the four directions are asked per state.
- ``grass``: is there tall grass on screen?
- ``door``: is there a door on screen? (not asked when a mat or stairs, which look like a doorway,
  are on screen)

Each question is asked under five conditions with the same wording:

1. ``image``: the screenshot only.
2. ``text``: facts, text map and dialog only.
3. ``both``: the two together in the real prompt's order (the text sections, then the screenshot,
   then the question where the feedback goes).
4. ``conflict``: this state's screenshot with the text of a different state whose answer differs.
   The answer is scored as following the image, the text, or neither.
5. ``blank``: this state's text with a black picture of the same size, a control for "an image is
   present" (compare with ``text``; the prompt tokens show whether the server counts the image).

It prints the share right per condition and kind, Wilson 95% intervals per condition, the
image/text split under ``conflict``, prompt tokens per condition as the server reports them, and
writes every item to ``--json``. ``--describe`` instead sends each state's image alone with "Describe
what is on this screen in two sentences." and prints the answers for a person to read.
``--dry-run`` lists the questions and the number of requests without contacting a server.

Requests go only through ``harness.core.model_client.ModelClient`` with the config's ``[model]``
block, with thinking off unless ``--thinking`` says otherwise; the emulator only loads and reads
states (a frame is stepped only if the facts ask for a re-read). Start the model server first.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
import random
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from harness.core.prompt import NONE_MARKER, upscale_png  # noqa: E402
from harness.gen3 import tilemap as tmod  # noqa: E402

# name -> state file. Cover: bedroom, house 1F, Pallet Town, Oak's lab with people, Route 1 grass,
# a dialog, a yes/no box, battles (action menu and a message), the start menu, the bag, the party
# menu, a city and the forest.
STATES: dict[str, str] = {
    "bedroom": "states/firered/s1_bedroom.state",
    "house_1f": "tests/fixtures/maplabels/house_turn70.state",
    "pallet_town": "states/firered/s2_pallet_outdoors.state",
    "lab_people": "states/firered/s4_lab_after_rival.state",
    "lab_parcel": "tests/fixtures/reader/lab_with_parcel.state",
    "route1": "states/firered/fx_route1_overworld.state",
    "route1_potion": "tests/fixtures/reader/r1_potion.state",
    "forest_grass": "tests/fixtures/results/forest_full_hp_field.state",
    "viridian_city": "states/firered/s5_viridian_pokedex.state",
    "dialog": "states/firered/fx_dialog_open.state",
    "yes_no": "states/firered/fx_yes_no.state",
    "wild_battle": "states/firered/fx_wild_battle_menu.state",
    "battle_message": "states/firered/fx_wild_battle_message.state",
    "start_menu": "states/firered/fx_start_menu.state",
    "bag": "states/firered/fx_bag_menu.state",
    "party_menu": "states/firered/fx_party_menu.state",
}
WAIT_FRAMES = {"pallet_town": 240}
"""Frames to step with no keys after loading, where the state was saved while a "PALLET TOWN" banner
(a name box that is not a dialog) was still up."""
CONDITIONS = ("image", "text", "both", "conflict", "blank")
KINDS = ("indoors", "text_box", "battle", "menu", "people", "tile", "grass", "door")
TILE_WORDS = ("open", "blocked", "grass", "door", "sign", "person")
DIRECTIONS = ("up", "down", "left", "right")
SYSTEM = ("You are given information about the current moment of a game: a screenshot, text, or both. "
          "Answer the question about the current moment. Answer in one short line with the answer only.")
DESCRIBE_PROMPT = "Describe what is on this screen in two sentences."

# --- what the ground truth is made from (stated plainly) --------------------------------------
MAP_TYPE_INDOOR = 8                       # pret constants/map_types.h
MAP_TYPES_OUTDOORS = (1, 2, 3)            # town, city, route
MAP_TYPE_OFFSET = 0x17                    # MapHeader.mapType, include/global.fieldmap.h
TEXT_BOX_YES = ("dialog", "yes_no", "multichoice", "battle_message", "save_dialog")
TEXT_BOX_NO = ("free", "walking")        # the start menu shows a help box at the bottom: not asked
MENU_YES = ("start_menu", "bag", "party_menu", "option_menu", "bag_submenu", "party_submenu", "shop_list",
            "quantity", "summary", "pokedex", "naming_screen", "forget_move", "party_reorder")
MENU_NO = ("free", "walking", "dialog")
FIELD_DETAILS = ("free", "walking")       # the details under which the whole map is in view
SCREEN_COLS = (-7, 7)                     # the GBA screen is 15 tiles wide around the player ...
SCREEN_ROWS = (-4, 4)                     # ... and 9 whole rows tall, with half a row more above and below
HALF_ROWS = (-5, 5)                       # (the player's tile spans pixels 72 to 88 of 160, so these rows show
                                          # only 8 pixels: what is only there is too hard to see to ask about)
_TILE_WORD_OF = {tmod.OPEN: "open", tmod.BLOCKED: "blocked", tmod.GRASS: "grass", tmod.DOOR: "door",
                 tmod.SIGN: "sign", tmod.PERSON: "person"}


@dataclass(frozen=True)
class Question:
    key: tuple[str, str]
    """(kind, argument): ``("tile", "up")``, ``("people", "")``."""
    text: str
    answer: str
    """``yes`` / ``no``, a number, or one of ``TILE_WORDS``."""
    qtype: str
    """``yesno``, ``count`` or ``option``."""

    @property
    def kind(self) -> str:
        return self.key[0]


@dataclass
class Case:
    """One state as the probe needs it: what the prompt would carry and the questions it gives."""
    name: str
    png: bytes
    """The frame as the prompt sends it (upscaled PNG)."""
    sections: str
    """The text sections of the prompt: Facts, Map of the screen, Dialog."""
    questions: dict[tuple[str, str], Question]
    truth: str = ""
    """One line from RAM for a person reading ``--describe`` output."""


@dataclass
class Item:
    state: str
    kind: str
    condition: str
    question: str
    expected: str
    raw: str
    parsed: str | None
    score: str
    """``right``, ``wrong`` or ``unscorable``; for ``conflict``: ``image``, ``text``, ``neither`` or ``unscorable``."""
    prompt_tokens: int | None = None
    text_state: str | None = None
    """``conflict`` only: the state whose text was shown."""
    text_expected: str | None = None
    error: str | None = None


# --- the questions ----------------------------------------------------------------------------

def _yesno(kind: str, text: str, yes: bool) -> Question:
    return Question((kind, ""), f"{text} Answer yes or no.", "yes" if yes else "no", "yesno")


def screen_tiles(tm: tmod.TileMap, rows: tuple[int, ...] | None = None) -> list[tuple[int, int]]:
    """The tiles of the rows ``rows`` (default the whole rows, ``SCREEN_ROWS``) of the screen, 15 wide
    around the player, within the tile map's window."""
    px, py = tm.player
    rows = tuple(range(SCREEN_ROWS[0], SCREEN_ROWS[1] + 1)) if rows is None else rows
    return [(px + dx, py + dy) for dy in rows for dx in range(SCREEN_COLS[0], SCREEN_COLS[1] + 1)
            if tm.at(px + dx, py + dy) is not None]


def make_questions(detail: str, mode: str, map_type: int, tm: tmod.TileMap | None,
                   n: int, rng: random.Random,
                   off_map: Callable[[int, int], bool] | None = None) -> dict[tuple[str, str], Question]:
    """The questions that have an unambiguous answer in this state, with answers from RAM.
    ``n`` is how many of the four directions are asked (chosen with ``rng``); ``off_map(x, y)`` says
    that a tile is the void past the map's edge (black on screen), which is not asked about."""
    out: dict[tuple[str, str], Question] = {}

    def add(q: Question) -> None:
        out[q.key] = q

    if tm is not None and (map_type == MAP_TYPE_INDOOR or map_type in MAP_TYPES_OUTDOORS):
        add(_yesno("indoors", "Is the player inside a building right now?", map_type == MAP_TYPE_INDOOR))
    if detail in TEXT_BOX_YES or detail in TEXT_BOX_NO:
        add(_yesno("text_box", "Is a text box with words in it (a dialog or message box) open on the screen?",
                   detail in TEXT_BOX_YES))
    if detail not in ("transition", "battle_transition", "unknown"):
        add(_yesno("battle", "Is a Pokemon battle going on?", mode == "battle"))
    if detail in MENU_YES or detail in MENU_NO:
        add(_yesno("menu", "Is a menu (such as the start menu, the bag or the Pokemon list) open on the screen?",
                   detail in MENU_YES))
    if tm is None or detail not in FIELD_DETAILS:
        return out
    # from here on the map is in view
    tiles = set(screen_tiles(tm))
    half = set(screen_tiles(tm, HALF_ROWS))
    px, py = tm.player
    people = [t for t in tm.things if t.category == "person" and (t.x, t.y) in tiles
              and tmod.ANOTHER_LEVEL not in t.word]
    others = [t for t in tm.things if t.category == "pokemon" and (t.x, t.y) in tiles | half]
    if not others and not any((t.x, t.y) in half for t in tm.things):
        add(Question(("people", ""), "How many people are on the screen besides the player? Answer with a number.",
                     str(len(people)), "count"))
    options = ("Answer with exactly one word from: open (plain ground you can walk onto), blocked (a wall, tree, "
               "fence, furniture or anything you cannot walk through), grass (tall grass), door, sign, person.")
    ways = []
    for d in DIRECTIONS:
        dx, dy = tmod.DIRECTIONS[d]
        x, y = px + dx, py + dy
        cell = tm.at(x, y)
        if cell in _TILE_WORD_OF and tm.in_view(x, y) and not (off_map and off_map(x, y)):
            ways.append((d, _TILE_WORD_OF[cell]))
    rng.shuffle(ways)
    for d, word in sorted(ways[:n]):
        add(Question(("tile", d), f"What is on the tile directly {d} the player? {options}", word, "option"))
    cells = {tm.at(x, y) for x, y in tiles} | {tm.under}
    edge = {tm.at(x, y) for x, y in half}       # the half rows: seen as 8 pixels, so a "no" is not safe
    if tmod.GRASS in cells or tmod.GRASS not in edge:
        add(_yesno("grass", "Is there any tall grass (the dense grass where wild Pokemon appear) on the screen?",
                   tmod.GRASS in cells))
    looks_like_doorway = tmod.PRESS_WARP in cells | edge or tmod.STEP_WARP in cells | edge
    if not looks_like_doorway and (tmod.DOOR in cells or tmod.DOOR not in edge):
        add(_yesno("door", "Is there a door (an entrance to a building) on the screen?", tmod.DOOR in cells))
    return out


# --- scoring ----------------------------------------------------------------------------------

_NUMBER_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split())}
_SYNONYMS = {
    "open": ("open", "walkable", "floor", "path", "ground", "empty", "free", "clear", "road", "walkway"),
    "blocked": ("blocked", "wall", "walls", "obstacle", "solid", "impassable", "tree", "trees", "fence", "table",
                "furniture", "rock", "shelf", "bookshelf", "bush", "counter", "water", "building", "window"),
    "grass": ("grass",),
    "door": ("door", "doorway", "entrance"),
    "sign": ("sign", "signpost"),
    "person": ("person", "people", "npc", "character", "man", "woman", "boy", "girl", "trainer", "professor",
               "scientist", "someone", "human"),
}


def parse_answer(qtype: str, reply: str) -> str | None:
    """The answer a reply gives, normalised, or None when it gives none or says two things."""
    text = " ".join(reply.lower().split())
    words = re.findall(r"[a-z0-9']+", text)
    if not words:
        return None
    if qtype == "yesno":
        if words[0] in ("yes", "no"):
            return words[0]
        yes, no = "yes" in words, "no" in words
        return "yes" if yes and not no else "no" if no and not yes else None
    if qtype == "count":
        for w in words:
            if w.isdigit():
                return str(int(w))
            if w in _NUMBER_WORDS:
                return str(_NUMBER_WORDS[w])
            if w == "none":
                return "0"
        return None
    found = {opt for opt, keys in _SYNONYMS.items() if any(k in words for k in keys)}
    return found.pop() if len(found) == 1 else None


def score(question: Question, reply: str) -> tuple[str | None, str]:
    """(parsed answer, ``right`` / ``wrong`` / ``unscorable``)."""
    parsed = parse_answer(question.qtype, reply)
    if parsed is None:
        return None, "unscorable"
    return parsed, "right" if parsed == question.answer else "wrong"


def score_conflict(image_q: Question, text_answer: str, reply: str) -> tuple[str | None, str]:
    """(parsed answer, ``image`` / ``text`` / ``neither`` / ``unscorable``): which source the answer agrees with."""
    parsed = parse_answer(image_q.qtype, reply)
    if parsed is None:
        return None, "unscorable"
    if parsed == image_q.answer and parsed != text_answer:
        return parsed, "image"
    if parsed == text_answer and parsed != image_q.answer:
        return parsed, "text"
    return parsed, "neither"


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for ``k`` successes of ``n``."""
    if n == 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, centre - half), min(1.0, centre + half)


# --- conflict pairs ---------------------------------------------------------------------------

def conflict_pairs(cases: list[Case], rng: random.Random) -> dict[tuple[str, tuple[str, str]], str]:
    """For each (state, question key) a different state that has the same question with a different
    answer (chosen with ``rng``); a question nobody disagrees with has no entry."""
    out: dict[tuple[str, tuple[str, str]], str] = {}
    for case in cases:
        for key, q in case.questions.items():
            others = sorted(c.name for c in cases
                            if c.name != case.name and key in c.questions and c.questions[key].answer != q.answer)
            if others:
                out[(case.name, key)] = rng.choice(others)
    return out


# --- building the prompt the way the real one is laid out --------------------------------------

def black_png(like: bytes) -> bytes:
    """A black PNG of the same size and format as ``like``."""
    with Image.open(io.BytesIO(like)) as im:
        size = im.size
    buf = io.BytesIO()
    Image.new("RGB", size).save(buf, format="PNG")
    return buf.getvalue()


def _image_part(png: bytes) -> dict[str, Any]:
    return {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode("ascii")}}


def build_messages(sections: str | None, png: bytes | None, question: str) -> list[dict[str, Any]]:
    """The prompt: text sections first, then the screenshot, then the question (where the real
    prompt puts the feedback). ``sections`` None leaves the text out, ``png`` None the picture."""
    if png is None:
        content: list[dict[str, Any]] = [{"type": "text", "text": f"{sections}\n\nQuestion: {question}"}]
    else:
        head = (sections + "\n\n" if sections else "") + "## Current screenshot"
        content = [{"type": "text", "text": head}, _image_part(png), {"type": "text", "text": f"Question: {question}"}]
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}]


def messages_for(condition: str, case: Case, question: Question, other: Case | None) -> list[dict[str, Any]]:
    if condition == "image":
        return build_messages(None, case.png, question.text)
    if condition == "text":
        return build_messages(case.sections, None, question.text)
    if condition == "both":
        return build_messages(case.sections, case.png, question.text)
    if condition == "blank":
        return build_messages(case.sections, black_png(case.png), question.text)
    assert condition == "conflict" and other is not None
    return build_messages(other.sections, case.png, question.text)


# --- running it -------------------------------------------------------------------------------

@dataclass
class Report:
    items: list[Item] = field(default_factory=list)
    describes: dict[str, str] = field(default_factory=dict)
    errors: int = 0


MAX_CONSECUTIVE_ERRORS = 5


def plan(cases: list[Case], rng: random.Random) -> list[tuple[Case, Question, str, Case | None]]:
    """Every request to make: (case, question, condition, the state whose text a conflict shows)."""
    pairs = conflict_pairs(cases, rng)
    by_name = {c.name: c for c in cases}
    out = []
    for case in cases:
        for key, q in case.questions.items():
            for condition in CONDITIONS:
                other = None
                if condition == "conflict":
                    name = pairs.get((case.name, key))
                    if name is None:
                        continue
                    other = by_name[name]
                out.append((case, q, condition, other))
    return out


def run_probe(client, cases: list[Case], seed: int = 0, *, thinking: str = "off", max_tokens: int = 60,
              out: Callable[[str], None] | None = None) -> Report:
    """Ask every question under every condition. ``client`` has ``complete`` as ``ModelClient`` does."""
    from harness.core.model_client import ModelError

    out = out or (lambda s: print(s, flush=True))
    report = Report()
    todo = plan(cases, random.Random(f"{seed}:pairs"))
    streak = 0
    for k, (case, q, condition, other) in enumerate(todo):
        messages = messages_for(condition, case, q, other)
        try:
            response = client.complete(messages, seed=seed + k, thinking=thinking, max_tokens=max_tokens)
            raw, tokens, error = response.text, response.prompt_tokens, None
            streak = 0
        except ModelError as exc:
            raw, tokens, error = "", None, str(exc)
            report.errors += 1
            streak += 1
        if condition == "conflict":
            assert other is not None
            text_answer = other.questions[q.key].answer
            parsed, result = score_conflict(q, text_answer, raw)
            item = Item(case.name, q.kind, condition, q.text, q.answer, raw, parsed, result, tokens,
                        text_state=other.name, text_expected=text_answer, error=error)
        else:
            parsed, result = score(q, raw)
            item = Item(case.name, q.kind, condition, q.text, q.answer, raw, parsed, result, tokens, error=error)
        report.items.append(item)
        arg = f"/{q.key[1]}" if q.key[1] else ""
        extra = f" (text of {other.name}: {item.text_expected})" if other is not None else ""
        out(f"[{k + 1}/{len(todo)}] {case.name} {q.kind}{arg} {condition}: want {q.answer!r}{extra} -> "
            f"{raw.strip()[:60]!r} => {result}" + (f" ERROR {error}" if error else ""))
        if streak >= MAX_CONSECUTIVE_ERRORS:
            out(f"{streak} requests in a row failed: stopping. Is the server up?")
            break
    return report


def run_describe(client, cases: list[Case], seed: int = 0, *, thinking: str = "off", max_tokens: int = 160,
                 out: Callable[[str], None] | None = None) -> Report:
    from harness.core.model_client import ModelError

    out = out or (lambda s: print(s, flush=True))
    report = Report()
    for k, case in enumerate(cases):
        messages = build_messages(None, case.png, DESCRIBE_PROMPT)
        try:
            raw = client.complete(messages, seed=seed + k, thinking=thinking, max_tokens=max_tokens).text
        except ModelError as exc:
            raw = f"(error: {exc})"
            report.errors += 1
        report.describes[case.name] = raw
        out(f"--- {case.name}\nRAM says: {case.truth}\nModel: {' '.join(raw.split())}\n")
    return report


# --- the report -------------------------------------------------------------------------------

def _cell(items: list[Item]) -> str:
    return f"{sum(i.score == 'right' for i in items)}/{len(items)}" if items else "-"


def format_report(report: Report) -> str:
    items = report.items
    lines: list[str] = []
    conds = [c for c in CONDITIONS if c != "conflict" and any(i.condition == c for i in items)]
    lines.append("Share right per kind (right/asked; an unscorable answer counts as not right)")
    lines.append(f"{'kind':<10}" + "".join(f"{c:>10}" for c in conds))
    for kind in KINDS:
        row = [[i for i in items if i.kind == kind and i.condition == c] for c in conds]
        if any(row):
            lines.append(f"{kind:<10}" + "".join(f"{_cell(r):>10}" for r in row))
    lines.append("")
    lines.append(f"{'condition':<10}{'right':>9}{'share':>8}{'95% Wilson':>16}{'unscorable':>12}{'prompt tokens (mean, min-max)':>34}")
    for c in conds + (["conflict"] if any(i.condition == "conflict" for i in items) else []):
        cs = [i for i in items if i.condition == c]
        served = [i.prompt_tokens for i in cs if i.prompt_tokens]
        tok = f"{sum(served) / len(served):.0f}, {min(served)}-{max(served)}" if served else "not reported"
        if c == "conflict":
            k = sum(i.score == "image" for i in cs)
            lo, hi = wilson(k, len(cs))
            lines.append(f"{c:<10}{k:>6}/{len(cs):<3}{k / len(cs):>7.0%}{f'[{lo:.0%}, {hi:.0%}]':>16}"
                         f"{sum(i.score == 'unscorable' for i in cs):>12}{tok:>34}   (right = followed the image)")
            continue
        k = sum(i.score == "right" for i in cs)
        lo, hi = wilson(k, len(cs))
        lines.append(f"{c:<10}{k:>6}/{len(cs):<3}{k / len(cs):>7.0%}{f'[{lo:.0%}, {hi:.0%}]':>16}"
                     f"{sum(i.score == 'unscorable' for i in cs):>12}{tok:>34}")
    conflicts = [i for i in items if i.condition == "conflict"]
    if conflicts:
        lines.append("")
        lines.append("Conflict: whose answer did the model give? (screenshot of this state, text of another state)")
        lines.append(f"{'kind':<10}{'image':>8}{'text':>8}{'neither':>9}{'unscorable':>12}")
        for kind in KINDS:
            ks = [i for i in conflicts if i.kind == kind]
            if ks:
                cnt = {s: sum(i.score == s for i in ks) for s in ("image", "text", "neither", "unscorable")}
                lines.append(f"{kind:<10}{cnt['image']:>8}{cnt['text']:>8}{cnt['neither']:>9}{cnt['unscorable']:>12}")
        cnt = {s: sum(i.score == s for i in conflicts) for s in ("image", "text", "neither", "unscorable")}
        lines.append(f"{'all':<10}{cnt['image']:>8}{cnt['text']:>8}{cnt['neither']:>9}{cnt['unscorable']:>12}")
        scored = cnt["image"] + cnt["text"]
        if scored:
            lo, hi = wilson(cnt["image"], scored)
            lines.append(f"Of the {scored} answers that followed one source, {cnt['image'] / scored:.0%} followed the "
                         f"image (95% Wilson [{lo:.0%}, {hi:.0%}]).")
    balance = []
    for kind in KINDS:
        asked = [i for i in items if i.kind == kind and i.condition == "text"] or [i for i in items if i.kind == kind and i.condition == "image"]
        if asked and all(i.expected in ("yes", "no") for i in asked):
            balance.append(f"{kind} {sum(i.expected == 'yes' for i in asked)} yes of {len(asked)}")
    if balance:
        lines.append("")
        lines.append("Expected answers, so that always saying no (or yes) can be read off: " + "; ".join(balance) + ".")
    by = {(i.state, i.question, i.condition): i for i in items}
    deltas = [b.prompt_tokens - t.prompt_tokens for (s, q, c), b in by.items() if c == "blank" and b.prompt_tokens
              for t in [by.get((s, q, "text"))] if t is not None and t.prompt_tokens]
    lines.append("")
    if deltas:
        lines.append(f"Tokens the image adds (blank minus text, same question): mean {sum(deltas) / len(deltas):.0f}, "
                     f"min {min(deltas)}, max {max(deltas)}. About 0 means the server does not count the picture.")
    else:
        lines.append("Tokens the image adds: not known (the server reported no prompt tokens for both conditions).")
    if report.errors:
        lines.append(f"{report.errors} requests failed (scored unscorable).")
    return "\n".join(lines)


def report_json(report: Report, args: dict[str, Any]) -> dict[str, Any]:
    items = [vars(i) for i in report.items]
    return {"args": args, "items": items, "describes": report.describes, "errors": report.errors}


# --- loading the states -----------------------------------------------------------------------

def _tile_is_black(frame: Image.Image, dx: int, dy: int) -> bool:
    """Whether the screen tile ``dx``, ``dy`` from the player is (nearly) all black: the void past a
    room's wall, which has no word a person would agree on."""
    x0, y0 = (7 + dx) * 16 + 4, 72 + dy * 16 + 5      # the inner 8x8 pixels: a mat's edge spills over
    raw = frame.convert("RGB").crop((x0, y0, x0 + 8, y0 + 8)).tobytes()
    black = sum(raw[i] + raw[i + 1] + raw[i + 2] < 24 for i in range(0, len(raw), 3))
    return black > 0.9 * (len(raw) // 3)


def _void_test(grid, tm: tmod.TileMap, frame: Image.Image) -> Callable[[int, int], bool]:
    """``make_questions``' ``off_map``: past the map's edge with nothing connected, or black on screen."""
    px, py = tm.player
    return lambda x, y: grid.off_map_edge(x, y) or _tile_is_black(frame, x - px, y - py)


def load_cases(rom: str, states: dict[str, str], *, n: int = 2, seed: int = 0, upscale: int = 3) -> list[Case]:
    """Read each state through the adapter: the frame as the prompt sends it, the three text sections
    and the questions with their answers. Loads and reads; steps a frame only if the facts say so."""
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.profiles import profile_for
    from harness.gen3.tilemap import FieldGrid

    bridge = MgbaBridge(rom)
    profile = profile_for(bridge)
    cases = []
    for name, rel in states.items():
        path = ROOT / rel
        bridge.load_state(path)
        if name in WAIT_FRAMES:
            bridge.set_keys([])
            bridge.step(WAIT_FRAMES[name])
        adapter = Gen3Adapter(bridge)
        obs = adapter.observe()
        ms = adapter.executor.mode()
        tm = tmod.read_tilemap(bridge, profile, ms)
        map_type = bridge.read_range(profile.symbol("gMapHeader") + MAP_TYPE_OFFSET, 1)[0]
        sections = "\n\n".join([
            f"## Facts\n{obs.facts_text.strip() or NONE_MARKER}",
            f"## Map of the screen\n{(obs.map_text or '').strip(chr(10)) or NONE_MARKER}",
            f"## Dialog\n{(obs.dialog_text or '').strip() or NONE_MARKER}",
        ])
        off_map = _void_test(FieldGrid(bridge, profile, tm.left, tm.top, tm.width, tm.height), tm, obs.screenshot) if tm else None
        questions = make_questions(ms.detail, obs.mode, map_type, tm, n, random.Random(f"{seed}:{name}"), off_map)
        cases.append(Case(name, upscale_png(obs.screenshot, upscale), sections, questions,
                          truth=f"{obs.location}; mode {obs.mode}, {ms.detail}; map type {map_type}"))
    return cases


def _format_plan(cases: list[Case], seed: int) -> str:
    lines = []
    for case in cases:
        lines.append(f"{case.name}: {case.truth}")
        for q in case.questions.values():
            arg = f"/{q.key[1]}" if q.key[1] else ""
            lines.append(f"    {q.kind}{arg}: {q.answer}")
    todo = plan(cases, random.Random(f"{seed}:pairs"))
    lines.append(f"{sum(len(c.questions) for c in cases)} questions in {len(cases)} states, {len(todo)} requests "
                 f"({len(todo) * 3 / 60:.0f} minutes at 3 s each).")
    return "\n".join(lines)


def main(argv: list[str] | None = None, *, client=None, cases: list[Case] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("config", type=Path)
    parser.add_argument("--n", type=int, default=2, help="directions asked per state for the tile question, 1 to 4 (default 2)")
    parser.add_argument("--json", type=Path, default=None, help="write every item here")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--states", default=None, help="comma-separated names from the state list (default: all)")
    parser.add_argument("--thinking", default="off", help="thinking level for every call (default off)")
    parser.add_argument("--max-tokens", type=int, default=None, help="reply cap (default 60; 160 for --describe)")
    parser.add_argument("--describe", action="store_true", help="only describe each state's image, for a person to read")
    parser.add_argument("--dry-run", action="store_true", help="list the questions and the request count; send nothing")
    parser.add_argument("--rom", default=os.environ.get("POKEMON_ROM"), help="the ROM (default: $POKEMON_ROM)")
    args = parser.parse_args(argv)
    if not 1 <= args.n <= 4:
        print("--n must be 1 to 4", file=sys.stderr)
        return 2
    from harness.core.config import ConfigError, load_config

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"config: {exc}", file=sys.stderr)
        return 2
    if cases is None:
        names = list(STATES) if args.states is None else [s.strip() for s in args.states.split(",") if s.strip()]
        unknown = [s for s in names if s not in STATES]
        if unknown:
            print(f"unknown states {unknown}; known: {', '.join(STATES)}", file=sys.stderr)
            return 2
        if not args.rom:
            print("no ROM: pass --rom or set POKEMON_ROM", file=sys.stderr)
            return 2
        cases = load_cases(args.rom, {s: STATES[s] for s in names}, n=args.n, seed=args.seed,
                           upscale=config.prompt.upscale)
    if args.dry_run:
        print(_format_plan(cases, args.seed))
        return 0
    if client is None:
        from harness.core.model_client import ModelClient
        client = ModelClient(config.model)
    if args.describe:
        report = run_describe(client, cases, args.seed, thinking=args.thinking, max_tokens=args.max_tokens or 160)
    else:
        report = run_probe(client, cases, args.seed, thinking=args.thinking, max_tokens=args.max_tokens or 60)
        print()
        print(format_report(report), flush=True)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report_json(report, {k: str(v) for k, v in vars(args).items()}), indent=1) + "\n",
                             encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
