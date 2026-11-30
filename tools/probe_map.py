"""Which text map can a model read? (WP7.13, WP7.16) Asks questions with known answers about real maps.

    .venv/bin/python tools/probe_map.py CONFIG.toml [--style all|grid,spans,...] [--n N] [--states a,b]
        [--kinds k1,k2] [--seed S] [--thinking off|config|low|medium|high] [--max-tokens T]
        [--json OUT.json] [--verbose]
    .venv/bin/python tools/probe_map.py --dry-run [--style ...] [--n N] ...   (no model: counts and tokens)

Loads real states (``STATES``: Oak's lab with people, Pallet Town, the player's house, Route 1, the
bedroom, Viridian City twice, the Viridian Mart, Route 1's grass, Viridian Forest), reads the screen's
tiles (``tilemap.read_tilemap``) and renders the map in each style asked for (``tilemap.STYLES``). For
each state it makes up to ``N`` questions of each kind, with answers computed from the tile map itself,
and asks the configured model each one about each style. The questions are the same for every style
(one seed per state), so the styles can be compared question by question.

Kinds (``KINDS``):

- ``what_at``: "What is at (x,y)?" (a tile in view; its word: open, blocked, tall grass, door, sign,
  look-at, the person's word...)
- ``where_is``: "Which tile is the <word> on?" (someone or something on screen whose word is unique)
- ``is_open``: "Is (x,y) open ground you could walk onto?" (yes for open ground and tall grass)
- ``steps_to_blocked``: "How many steps <direction> of you is the nearest blocked tile?" (counting
  tiles from the player along the row or column to the first ``#`` or look-at tile; at most four per
  state, one per direction)
- ``first_step``: "Which button moves you one step closer to (x,y)?" (any first press of a shortest
  walk over the tiles shown is right: a breadth-first search over the map with the step rules the map
  states; half of the targets are ones where a press straight toward the target is not such a press)
- ``straight_clear``: "Is every tile between you and (x,y) open?" (a tile on the player's row or
  column; about as many yes as no)
- ``nearest``: "Which is nearer to you, first X or second Y?" (two things on screen, steps counted
  as rows plus columns; a thing whose word is unique is named without its tile)
- ``which_side``: "In which direction from you is X?" (north, south, east, west, or two of them)

Scoring (``judge``) is conservative: a reply is ``right`` only when it gives the expected answer and no
other; ``ambiguous`` when it gives several answers or none the scorer can read (counted as not right
and reported); ``wrong`` otherwise; ``error`` when the server failed. The summary gives, per style, the
share right per kind, the share overall with a 95% Wilson interval, the ambiguous and error counts,
and each style against a reference style on the same questions (wins, losses and an exact two-sided
sign-test p); then per state the share right and the map's tokens (estimated, and the smallest prompt
the server counted). ``--json OUT`` writes every question with its style, prompt, prompt tokens, raw
reply and verdict, rewritten after each state and style, so a run can be re-analysed or cut short.

Thinking is off for every question unless ``--thinking`` says otherwise (``config`` uses the config's
``model.thinking``): a thinking call takes about 30 s, a plain one about 2 s. Each reply is capped at
``--max-tokens`` (64). It sends requests only through ``harness.core.model_client.ModelClient`` with
the config's ``[model]`` block, to the server that block names, and nothing else; the emulator never
steps (states are loaded and read). Start the model server yourself first.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import sys
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.core.memory import estimate_tokens  # noqa: E402
from harness.gen3 import tilemap as tmod  # noqa: E402

STATES = {
    "lab": ROOT / "states/firered/s4_lab_after_rival.state",
    "pallet_town": ROOT / "states/firered/s2_pallet_outdoors.state",
    "house": ROOT / "tests/fixtures/maplabels/house_turn70.state",
    "route1": ROOT / "tests/fixtures/reader/r1_potion.state",
    "bedroom": ROOT / "states/firered/s1_bedroom.state",
    "viridian_city": ROOT / "states/firered/s5_viridian_pokedex.state",
    "viridian_north": ROOT / "tests/fixtures/places/viridian_run.state",
    "viridian_mart": ROOT / "tests/fixtures/reader/viridian_mart_shopping.state",
    "route1_grass": ROOT / "states/firered/fx_route1_overworld.state",
    "forest": ROOT / "tests/fixtures/places/forest_run.state",
}
KINDS = ("what_at", "where_is", "is_open", "steps_to_blocked",
         "first_step", "straight_clear", "nearest", "which_side")
SHORT = {"what_at": "what_at", "where_is": "where", "is_open": "is_open", "steps_to_blocked": "steps",
         "first_step": "1st_step", "straight_clear": "clear", "nearest": "nearest", "which_side": "side"}
REFERENCE = "spans"
"""The style the others are compared with question by question (when it was asked)."""
SYSTEM = ("You read a text map of the screen of a game and answer questions about it. Answer in one short "
          "line with the answer only.")
_WORDS = {tmod.OPEN: "open", tmod.BLOCKED: "blocked", tmod.GRASS: "tall grass", tmod.WATER: "water",
          tmod.DOOR: "door", tmod.STEP_WARP: "stairs", tmod.SIGN: "sign", tmod.COUNTER: "counter",
          tmod.PLAYER: "you"}
_SYNONYMS = {"open": ("open", "ground", "floor", "walkable", "empty"), "blocked": ("blocked", "wall", "#"),
             "tall grass": ("grass",), "stairs": ("stairs", "entrance"), "exit mat": ("mat", "exit"),
             "you": ("you", "player", "@"), "ledge": ("ledge",), "look-at": ("look", "?"),
             "water": ("water",), "door": ("door",), "sign": ("sign",), "counter": ("counter",)}
#: Classes whose words in a ``what_at`` reply make it ambiguous when another class was expected.
_CLASSES = tuple(k for k in _SYNONYMS if k != "you")
_WALK = frozenset({tmod.OPEN, tmod.GRASS, tmod.PRESS_WARP})
"""Tiles a step can end on (the map's own rule; ``predict_step``)."""
_CLEAR = frozenset({tmod.OPEN, tmod.GRASS})
"""What "open ground you could walk onto" means in the questions."""


@dataclass(frozen=True)
class Question:
    kind: str
    text: str
    answer: str
    """The expected answer: a word, ``x,y``, ``yes``/``no``, a number, ``first``/``second``, the
    buttons that are right joined by ``|`` (``first_step``), or the compass words joined by ``,``
    (``which_side``)."""


@dataclass
class Result:
    state: str
    style: str
    question: Question
    reply: str
    right: bool
    prompt_tokens: int | None = None
    verdict: str = ""
    """``right``, ``wrong``, ``ambiguous`` or ``error``."""
    latency_s: float | None = None


@dataclass
class Report:
    results: list[Result] = field(default_factory=list)
    map_tokens: dict[tuple[str, str], int] = field(default_factory=dict)
    """(state, style) -> estimated tokens of the rendered map."""
    maps: dict[tuple[str, str], str] = field(default_factory=dict)
    """(state, style) -> the rendered map."""
    aborted: str | None = None
    """Why the run stopped early, or None."""


# --- The map's facts ---------------------------------------------------------------------------

def tile_word(tm: tmod.TileMap, x: int, y: int) -> str:
    """The plain word for what is at (x, y) on the map (the answer to ``what_at``)."""
    cell = tm.at(x, y)
    if cell in (tmod.PERSON, tmod.THING):
        thing = next((t for t in tm.things if (t.x, t.y) == (x, y)), None)
        return thing.word if thing is not None else ("person" if cell == tmod.PERSON else "object")
    if cell == tmod.PRESS_WARP:
        return "stairs" if (x, y) in tm.stairs else "exit mat"
    if cell in tmod.LEDGE.values():
        return "ledge"
    if cell == tmod.BLOCKED and (x, y) in tm.looks:
        return "look-at"
    return _WORDS.get(cell, "blocked")


def _shown_tiles(tm: tmod.TileMap) -> list[tuple[int, int]]:
    x0, y0, x1, y1 = tm.shown
    return [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]


def _cls(tm: tmod.TileMap, tile) -> str | None:
    """The tile's class, the player's tile as what is under them."""
    return tm.under if tuple(tile) == tuple(tm.player) else tm.at(*tile)


def steps_to_blocked(tm: tmod.TileMap, direction: str) -> int | None:
    """Tiles from the player to the first ``#`` tile (which includes look-at tiles) in ``direction``
    within the rows and columns shown (1 when it is next to the player); None when there is none."""
    dx, dy = tmod.DIRECTIONS[direction]
    x, y = tm.player
    n = 0
    while True:
        x, y, n = x + dx, y + dy, n + 1
        if not tm.in_view(x, y):
            return None
        if tm.at(x, y) == tmod.BLOCKED:
            return n


def _edge(a, b) -> tuple:
    return tuple(sorted((tuple(a), tuple(b)), key=lambda t: (t[1], t[0])))


def moves(tm: tmod.TileMap, tile) -> list[tuple[str, tuple[int, int]]]:
    """``(button, tile reached)`` for each press from ``tile`` that the map says moves the player and
    keeps them on the tiles shown: onto open ground, tall grass or an exit mat, or over a ledge the
    way it jumps (two tiles). Not through a wall between tiles, not out by the exit mat's own press."""
    out = []
    for button, (dx, dy) in tmod.DIRECTIONS.items():
        x, y = tile
        nx, ny = x + dx, y + dy
        if not tm.in_view(nx, ny) or _edge(tile, (nx, ny)) in tm.walls:
            continue
        if _cls(tm, tile) == tmod.PRESS_WARP and tm.press.get(tuple(tile)) == button:
            continue                                     # that press leaves the place
        cell = _cls(tm, (nx, ny))
        if cell in _WALK:
            out.append((button, (nx, ny)))
        elif cell == tmod.LEDGE[button] and tm.in_view(nx + dx, ny + dy) and _cls(tm, (nx + dx, ny + dy)) in _WALK:
            out.append((button, (nx + dx, ny + dy)))
    return out


def walk_distances(tm: tmod.TileMap, start) -> dict[tuple[int, int], int]:
    """Presses from ``start`` to every tile reachable over the tiles shown (``moves``)."""
    dist = {tuple(start): 0}
    queue = deque([tuple(start)])
    while queue:
        tile = queue.popleft()
        for _, nxt in moves(tm, tile):
            if nxt not in dist:
                dist[nxt] = dist[tile] + 1
                queue.append(nxt)
    return dist


def first_steps(tm: tmod.TileMap, target) -> set[str]:
    """The buttons that start a shortest walk from the player to ``target`` (empty when there is
    no walk)."""
    total = walk_distances(tm, tm.player).get(tuple(target))
    if not total:
        return set()
    return {button for button, nxt in moves(tm, tm.player)
            if walk_distances(tm, nxt).get(tuple(target)) == total - 1}


def straight_clear(tm: tmod.TileMap, target) -> bool:
    """Whether every tile strictly between the player and ``target`` (on the player's row or
    column) is open ground or tall grass."""
    px, py = tm.player
    tx, ty = target
    dx, dy = (tx > px) - (tx < px), (ty > py) - (ty < py)
    x, y = px + dx, py + dy
    while (x, y) != (tx, ty):
        if _cls(tm, (x, y)) not in _CLEAR:
            return False
        x, y = x + dx, y + dy
    return True


def landmarks(tm: tmod.TileMap) -> list[tuple[str, int, int]]:
    """``(label, x, y)`` for the people, things, doors, stairs, exit mats and signs in view: ``the
    professor`` when the word is unique on screen, else ``the sign at (4,7)``."""
    found = []
    for t in tmod.marks(tm):
        found.append((t.word, t.x, t.y))
    for x, y in _shown_tiles(tm):
        cell = tm.at(x, y)
        if cell == tmod.DOOR:
            found.append(("door", x, y))
        elif cell == tmod.STEP_WARP:
            found.append(("stairs", x, y))
        elif cell == tmod.PRESS_WARP:
            found.append(("stairs" if (x, y) in tm.stairs else "exit mat", x, y))
        elif cell == tmod.SIGN:
            found.append(("sign", x, y))
    words = [w for w, _, _ in found]
    return [(f"the {w}" if words.count(w) == 1 else f"the {w} at ({x},{y})", x, y) for w, x, y in found]


_COMPASS = ("north", "south", "east", "west")


def compass(tm: tmod.TileMap, x: int, y: int) -> str:
    """``north,east``: where (x, y) is from the player."""
    px, py = tm.player
    parts = []
    if y < py:
        parts.append("north")
    elif y > py:
        parts.append("south")
    if x > px:
        parts.append("east")
    elif x < px:
        parts.append("west")
    return ",".join(parts)


# --- Questions ---------------------------------------------------------------------------------

def _pick(rng: random.Random, pool, seen: set, tries: int = 20):
    """``rng.choice(pool)`` not already in ``seen`` (None after ``tries`` repeats)."""
    for _ in range(tries):
        item = rng.choice(pool)
        if item not in seen:
            seen.add(item)
            return item
    return None


def _interleave(rng: random.Random, a: list, b: list) -> list:
    """``a`` and ``b`` shuffled and taken one from each in turn (which first: by ``rng``)."""
    rng.shuffle(a)
    rng.shuffle(b)
    if rng.random() < 0.5:
        a, b = b, a
    out = []
    for i in range(max(len(a), len(b))):
        out += a[i:i + 1] + b[i:i + 1]
    return out


def make_questions(tm: tmod.TileMap, n: int, rng: random.Random, kinds=KINDS) -> list[Question]:
    """Up to ``n`` questions of each kind in ``kinds`` about ``tm`` (fewer when the map has too little
    to ask), with their answers. The same ``rng`` state gives the same questions; the four kinds of
    WP7.13 are made first, as then, and a tile is not asked about twice in one kind."""
    out: list[Question] = []
    tiles = [t for t in _shown_tiles(tm) if t != tm.player]
    # what is at a tile: half of them on something other than open ground, when there is any
    special = [t for t in tiles if tm.at(*t) not in (tmod.OPEN, tmod.BLOCKED) or t in tm.looks]
    seen: set = set()
    for i in range(n):
        pool = special if (i % 2 == 0 and not seen.issuperset(special)) else tiles
        tile = _pick(rng, pool, seen)
        if tile is not None:
            x, y = tile
            out.append(Question("what_at", f"What is at ({x},{y})?", tile_word(tm, x, y)))
    marked = tmod.marks(tm)
    words = [t.word for t in marked]
    unique = [t for t in marked if words.count(t.word) == 1]
    for t in rng.sample(unique, min(n, len(unique))):
        out.append(Question("where_is", f"Which tile is the {t.word} on? Answer as (x,y).", f"{t.x},{t.y}"))
    seen = set()
    for _ in range(n):
        tile = _pick(rng, tiles, seen)
        if tile is None:
            continue
        x, y = tile
        open_ = tm.at(x, y) in _CLEAR
        out.append(Question("is_open", f"Is ({x},{y}) open ground you could walk onto? Answer yes or no.",
                            "yes" if open_ else "no"))
    ways = [(d, steps_to_blocked(tm, d)) for d in ("up", "down", "left", "right")]
    ways = [(d, s) for d, s in ways if s is not None]
    rng.shuffle(ways)
    for d, s in ways[:n]:
        word = {"up": "up (north)", "down": "down (south)", "left": "left (west)", "right": "right (east)"}[d]
        out.append(Question("steps_to_blocked",
                            f"Going {word} from where you stand, how many steps away is the nearest blocked tile "
                            "(blocked or look-at; # or ? on a grid)? Count the blocked tile itself: 1 if it is "
                            "right next to you. Answer with a number.", str(s)))
    out += _first_step_questions(tm, n, rng)
    out += _straight_questions(tm, n, rng)
    out += _nearest_questions(tm, n, rng)
    out += _side_questions(tm, n, rng)
    return [q for q in out if q.kind in kinds]


def _first_step_questions(tm, n, rng) -> list[Question]:
    reach = walk_distances(tm, tm.player)
    px, py = tm.player
    detour, plain = [], []
    for (x, y), d in sorted(reach.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        if d < 2 or tm.at(x, y) not in _CLEAR:
            continue
        right = first_steps(tm, (x, y))
        straight = {b for b, (dx, dy) in tmod.DIRECTIONS.items() if (x - px) * dx + (y - py) * dy > 0}
        (detour if not straight <= right else plain).append(((x, y), right))
    rng.shuffle(detour)
    rng.shuffle(plain)
    half = (n + 1) // 2
    picked = detour[:half]
    picked += plain[:n - len(picked)]
    picked += detour[half:half + n - len(picked)]           # too few plain ones: more detours
    out = []
    for (x, y), right in picked:
        out.append(Question("first_step",
                            f"Which button moves you one step closer to ({x},{y}) on a shortest walk there, going "
                            "around anything in the way? Answer UP, DOWN, LEFT or RIGHT.",
                            "|".join(sorted(right))))
    return out


def _straight_questions(tm, n, rng) -> list[Question]:
    px, py = tm.player
    yes, no = [], []
    for dx, dy in tmod.DIRECTIONS.values():
        k = 2
        while tm.in_view(px + k * dx, py + k * dy):
            target = (px + k * dx, py + k * dy)
            (yes if straight_clear(tm, target) else no).append(target)
            k += 1
    out = []
    for x, y in _interleave(rng, yes, no)[:n]:
        out.append(Question("straight_clear",
                            f"Is every tile between you and ({x},{y}), on the straight line from you to it, open ground "
                            f"or tall grass (not counting ({x},{y}) itself)? Answer yes or no.",
                            "yes" if straight_clear(tm, (x, y)) else "no"))
    return out


def _nearest_questions(tm, n, rng) -> list[Question]:
    px, py = tm.player
    marks_ = landmarks(tm)
    pairs = []
    for i, a in enumerate(marks_):
        for b in marks_[i + 1:]:
            da, db = abs(a[1] - px) + abs(a[2] - py), abs(b[1] - px) + abs(b[2] - py)
            if da != db:
                pairs.append((a, b))
    out = []
    for a, b in rng.sample(pairs, min(n, len(pairs))):
        if rng.random() < 0.5:
            a, b = b, a
        da, db = abs(a[1] - px) + abs(a[2] - py), abs(b[1] - px) + abs(b[2] - py)
        out.append(Question("nearest",
                            f"Which is nearer to you, counting steps up or down plus steps left or right and ignoring "
                            f"anything in the way: first {a[0]}, or second {b[0]}? Answer first or second.",
                            "first" if da < db else "second"))
    return out


def _side_questions(tm, n, rng) -> list[Question]:
    marks_ = landmarks(tm)
    out = []
    for label, x, y in rng.sample(marks_, min(n, len(marks_))):
        out.append(Question("which_side",
                            f"In which direction from you is {label}: north (up), south (down), east (right) or west "
                            "(left)? If it is off your row and your column, give both, such as north and east.",
                            compass(tm, x, y)))
    return out


# --- Scoring -----------------------------------------------------------------------------------

_COORD = re.compile(r"\(?\s*(-?\d+)\s*,\s*(-?\d+)\s*\)?")
_NUMBER = re.compile(r"-?\d+")
_NUMBER_WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven "
                                            "twelve thirteen fourteen fifteen".split())}
_BUTTONS = {"up": "up", "north": "up", "down": "down", "south": "down", "left": "left", "west": "left",
            "right": "right", "east": "right"}
_SIDES = {"north": "north", "south": "south", "east": "east", "west": "west", "up": "north", "above": "north",
          "down": "south", "below": "south", "right": "east", "left": "west"}
_OPPOSITE = (("north", "south"), ("east", "west"))


def _yes_no(question: Question, words: list[str]) -> str:
    yes, no = "yes" in words, "no" in words
    if yes == no:
        return "ambiguous"
    return "right" if ("yes" if yes else "no") == question.answer else "wrong"


def judge(question: Question, reply: str) -> str:
    """``right``, ``wrong`` or ``ambiguous`` (several answers, or none the scorer can read): lenient on
    form, strict on content."""
    text = " ".join(reply.lower().split())
    words = re.findall(r"[a-z]+", text)
    kind = question.kind
    if kind == "where_is":
        found = {(int(a), int(b)) for a, b in _COORD.findall(text)}
        if len(found) != 1:
            return "ambiguous"
        return "right" if "{},{}".format(*found.pop()) == question.answer else "wrong"
    if kind in ("is_open", "straight_clear"):
        return _yes_no(question, words)
    if kind == "steps_to_blocked":
        bare = _COORD.sub(" ", text)
        found = {int(v) for v in _NUMBER.findall(bare)} | {_NUMBER_WORDS[w] for w in words if w in _NUMBER_WORDS}
        if len(found) != 1:
            return "ambiguous"
        return "right" if str(found.pop()) == question.answer else "wrong"
    if kind == "first_step":
        found = {_BUTTONS[w] for w in words if w in _BUTTONS}
        if len(found) != 1:
            return "ambiguous"
        return "right" if found.pop() in question.answer.split("|") else "wrong"
    if kind == "which_side":
        found = {_SIDES[w] for w in words if w in _SIDES}
        found |= {c for c in _COMPASS if any(c in w and w != c for w in words)}     # "northeast"
        if not found or any(a in found and b in found for a, b in _OPPOSITE):
            return "ambiguous"
        return "right" if found == set(question.answer.split(",")) else "wrong"
    if kind == "nearest":
        said = {w for w in words if w in ("first", "second")}
        if len(said) == 1:
            return "right" if said.pop() == question.answer else "wrong"
        labels = re.findall(r"first (the .+?), or second (the .+?)\? ", question.text)
        if not labels:
            return "ambiguous"
        hits = [k for k, label in zip(("first", "second"), labels[0]) if _label_key(label) in text]
        if len(hits) != 1:
            return "ambiguous"
        return "right" if hits[0] == question.answer else "wrong"
    return _judge_word(question, text)


def _label_key(label: str) -> str:
    """What in a reply names ``the sign at (4,7)`` (``4,7``) or ``the spiky-haired boy`` (``boy``)."""
    found = _COORD.findall(label)
    if found:
        return "{},{}".format(*found[0])
    return label.split()[-1]


def _judge_word(question: Question, text: str) -> str:
    expected = question.answer.lower()
    keys = _SYNONYMS.get(expected, (expected,))
    if expected not in _SYNONYMS and " " in expected:
        keys = (expected, expected.split()[-1])          # "spiky-haired boy": "boy" is enough
    if expected == "look-at":
        keys = keys + _SYNONYMS["blocked"]               # the legend: "can be looked at: blocked"
    hit = any(k in text for k in keys)
    others = {c for c in _CLASSES if c != expected and not (expected == "look-at" and c == "blocked")
              and any(k in text for k in _SYNONYMS[c] if k not in keys)}
    if hit:
        return "ambiguous" if others else "right"       # "open ground or grass" names two
    return "wrong" if text.strip(" .") else "ambiguous"


def right_reply(question: Question) -> str:
    """A reply ``judge`` counts right, as a model might write it (for scripted stand-ins)."""
    if question.kind == "first_step":
        return question.answer.split("|")[0].upper()
    if question.kind == "which_side":
        return " and ".join(question.answer.split(","))
    if question.kind == "where_is":
        return "({}, {})".format(*question.answer.split(","))
    return question.answer


def score(question: Question, reply: str) -> bool:
    """Whether ``reply`` gives the expected answer (``judge`` says ``right``)."""
    return judge(question, reply) == "right"


# --- Asking ------------------------------------------------------------------------------------

def ask(client, map_text: str, question: Question, seed: int, options: dict | None = None):
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": f"{map_text}\n\nQuestion: {question.text}"}]
    response = client.complete(messages, seed=seed, **(options or {}))
    return response.text, response.prompt_tokens, getattr(response, "latency_s", None)


MAX_ERRORS = 5
"""Server failures in a row that stop the run."""


def run_probe(client, maps: dict[str, tmod.TileMap], styles: list[str], n: int, seed: int = 0, *,
              kinds=KINDS, options: dict | None = None, progress=None, after_group=None) -> Report:
    """Ask every question about every map in every style; ``client`` has ``complete`` as
    ``ModelClient`` does (a test passes a fake). ``options`` are passed to each ``complete`` call
    (``thinking``, ``max_tokens``); ``progress(result, asked, total)`` is called after each question
    and ``after_group(report)`` after each state and style."""
    from harness.core.model_client import ModelError

    report = Report()
    plan = [(state, tm, make_questions(tm, n, random.Random(f"{seed}:{state}"), kinds)) for state, tm in maps.items()]
    total = sum(len(qs) for _, _, qs in plan) * len(styles)
    asked = errors = 0
    for state, tm, questions in plan:
        for style in styles:
            text = tmod.render(tm, style=style)
            report.maps[(state, style)] = text
            report.map_tokens[(state, style)] = estimate_tokens(text)
            for k, q in enumerate(questions):
                try:
                    reply, tokens, latency = ask(client, text, q, seed + k, options)
                    verdict = judge(q, reply)
                    errors = 0
                except ModelError as exc:
                    reply, tokens, latency, verdict = f"[error] {exc}", None, None, "error"
                    errors += 1
                result = Result(state, style, q, reply, verdict == "right", tokens, verdict, latency)
                report.results.append(result)
                asked += 1
                if progress is not None:
                    progress(result, asked, total)
                if errors >= MAX_ERRORS:
                    report.aborted = f"{errors} server failures in a row: {reply}"
                    if after_group is not None:
                        after_group(report)
                    return report
            if after_group is not None:
                after_group(report)
    return report


# --- Summary -----------------------------------------------------------------------------------

def wilson(right: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """The 95% Wilson score interval of a share ``right / n``."""
    if n == 0:
        return 0.0, 0.0
    p = right / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, centre - half), min(1.0, centre + half)


def sign_test(wins: int, losses: int) -> float:
    """Exact two-sided sign-test p for ``wins`` against ``losses`` (ties left out)."""
    m = wins + losses
    if m == 0:
        return 1.0
    tail = sum(math.comb(m, i) for i in range(min(wins, losses) + 1)) / 2 ** m
    return min(1.0, 2 * tail)


def _key(r: Result) -> tuple:
    return r.state, r.question.kind, r.question.text


def format_table(report: Report, reference: str = REFERENCE) -> str:
    """Per style (one row each): right per kind, overall with a 95% Wilson interval, ambiguous and
    error counts, and the paired comparison with ``reference``; the same as shares; then per state
    the right count and the map's tokens."""
    styles = list(dict.fromkeys([s for _, s in report.map_tokens] + [r.style for r in report.results]))
    states = list(dict.fromkeys([s for s, _ in report.map_tokens] + [r.state for r in report.results]))
    kinds = [k for k in KINDS if any(r.question.kind == k for r in report.results)]
    width = max([7] + [len(s) + 1 for s in styles])
    if reference not in styles:
        reference = styles[0] if styles else reference
    by_ref = {_key(r): r.right for r in report.results if r.style == reference and r.verdict != "error"}
    lines = [f"{'style':<{width}}" + "".join(f"{SHORT[k]:>10}" for k in kinds)
             + f"{'all':>10}{'share [95% CI]':>20}{'ambig':>7}{'errors':>7}{'vs ' + reference:>22}"]
    for style in styles:
        rs = [r for r in report.results if r.style == style]
        cells = []
        for kind in kinds:
            ks = [r for r in rs if r.question.kind == kind]
            cells.append(f"{sum(r.right for r in ks)}/{len(ks)}" if ks else "-")
        right, n = sum(r.right for r in rs), len(rs)
        lo, hi = wilson(right, n)
        share = f"{right / n:.0%} [{lo:.0%}-{hi:.0%}]" if n else "-"
        ambiguous = sum(r.verdict == "ambiguous" for r in rs)
        errors = sum(r.verdict == "error" for r in rs)
        if style == reference or not by_ref:
            versus = "-"
        else:
            pairs = [(r.right, by_ref[_key(r)]) for r in rs if _key(r) in by_ref and r.verdict != "error"]
            wins = sum(a and not b for a, b in pairs)
            losses = sum(b and not a for a, b in pairs)
            versus = f"+{wins} -{losses} p={sign_test(wins, losses):.2g}"
        total = f"{right}/{n}" if rs else "-"
        lines.append(f"{style:<{width}}" + "".join(f"{c:>10}" for c in cells) + f"{total:>10}{share:>20}"
                     f"{ambiguous:>7}{errors:>7}{versus:>22}")
    lines.append("")
    lines.append(f"{'share':<{width}}" + "".join(f"{SHORT[k]:>10}" for k in kinds))
    for style in styles:
        rs = [r for r in report.results if r.style == style]
        cells = []
        for kind in kinds:
            ks = [r for r in rs if r.question.kind == kind]
            cells.append(f"{sum(r.right for r in ks) / len(ks):.0%}" if ks else "-")
        lines.append(f"{style:<{width}}" + "".join(f"{c:>10}" for c in cells))
    lines.append("")
    lines.append(f"{'state':<15}" + "".join(f"{s + ' right':>15}{'tokens':>11}" for s in styles))
    for state in states:
        row = f"{state:<15}"
        for style in styles:
            rs = [r for r in report.results if r.style == style and r.state == state]
            right = f"{sum(r.right for r in rs)}/{len(rs)}" if rs else "-"
            served = [r.prompt_tokens for r in rs if r.prompt_tokens]
            tokens = str(report.map_tokens.get((state, style), "-"))
            if served:
                tokens += f" ({min(served)})"
            row += f"{right:>15}{tokens:>11}"
        lines.append(row)
    lines.append("")
    lines.append("tokens: the rendered map, estimated (characters / 4); in brackets the smallest prompt the server "
                 "counted (map, question and instructions). ambig: replies with several answers or none "
                 f"readable, counted as not right. vs {reference}: questions right here and wrong there (+), the "
                 "other way (-), and the sign-test p of that split.")
    if report.aborted:
        lines.append(f"STOPPED EARLY: {report.aborted}")
    return "\n".join(lines)


def to_json(report: Report, meta: dict) -> dict:
    """Everything the run asked and got, for re-analysis."""
    return {
        "meta": meta,
        "aborted": report.aborted,
        "maps": [{"state": s, "style": st, "tokens_estimated": report.map_tokens[(s, st)], "text": text}
                 for (s, st), text in report.maps.items()],
        "results": [{"state": r.state, "style": r.style, **asdict(r.question),
                     "prompt": f"{report.maps[(r.state, r.style)]}\n\nQuestion: {r.question.text}",
                     "system": SYSTEM, "prompt_tokens": r.prompt_tokens, "latency_s": r.latency_s,
                     "reply": r.reply, "verdict": r.verdict, "right": r.right} for r in report.results],
    }


# --- Command line ------------------------------------------------------------------------------

def load_maps(rom: str, names=None) -> dict[str, tmod.TileMap]:
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.profiles import profile_for

    bridge = MgbaBridge(rom)
    profile = profile_for(bridge)
    maps = {}
    for name in names or STATES:
        path = STATES[name]
        bridge.load_state(path)
        tm = tmod.read_tilemap(bridge, profile)
        if tm is None:
            raise SystemExit(f"{path}: no map on screen")
        maps[name] = tm
    return maps


def _list(value: str, known, what: str) -> list[str]:
    items = [v for part in value.split(",") for v in [part.strip()] if v]
    if items == ["all"]:
        return list(known)
    if items == ["both"]:
        return ["grid", "spans"]
    unknown = [v for v in items if v not in known]
    if unknown:
        raise SystemExit(f"unknown {what}: {', '.join(unknown)} (known: {', '.join(known)}, all)")
    return items


def main(argv: list[str] | None = None) -> int:
    from harness.core.config import THINKING_LEVELS

    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("config", type=Path, nargs="?", help="the config whose [model] block is asked")
    parser.add_argument("--n", type=int, default=3, help="questions of each kind per state, at most (default 3)")
    parser.add_argument("--style", default="both",
                        help=f"comma list of {', '.join(tmod.STYLES)}; 'all'; 'both' is grid,spans (default)")
    parser.add_argument("--states", default="all", help=f"comma list of {', '.join(STATES)} or 'all' (default)")
    parser.add_argument("--kinds", default="all", help=f"comma list of {', '.join(KINDS)} or 'all' (default)")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--thinking", default="off", choices=("config",) + THINKING_LEVELS,
                        help="thinking for every question (default off; 'config': the config's model.thinking)")
    parser.add_argument("--max-tokens", type=int, default=64, help="reply cap per question (default 64)")
    parser.add_argument("--reference", default=REFERENCE, help="the style the others are compared with (default spans)")
    parser.add_argument("--json", type=Path, help="write every question, prompt, reply and verdict here")
    parser.add_argument("--rom", default=os.environ.get("POKEMON_ROM"), help="the ROM (default: $POKEMON_ROM)")
    parser.add_argument("--dry-run", action="store_true",
                        help="no model: print the question counts, the map tokens and the time at 2 s a question")
    parser.add_argument("--verbose", action="store_true", help="print every question, answer and reply")
    args = parser.parse_args(argv)
    styles = _list(args.style, tmod.STYLES, "style")
    states = _list(args.states, STATES, "state")
    kinds = _list(args.kinds, KINDS, "kind")
    if not args.rom:
        print("no ROM: pass --rom or set POKEMON_ROM", file=sys.stderr)
        return 2
    if args.dry_run:
        return _dry_run(load_maps(args.rom, states), styles, kinds, args)
    if args.config is None:
        print("a config is needed (or --dry-run)", file=sys.stderr)
        return 2
    from harness.core.config import ConfigError, load_config
    from harness.core.model_client import ModelClient

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"config: {exc}", file=sys.stderr)
        return 2
    options = {"max_tokens": args.max_tokens}
    if args.thinking != "config":
        options["thinking"] = args.thinking
    maps = load_maps(args.rom, states)
    started = time.monotonic()
    meta = {"config": str(args.config), "model": config.model.name, "base_url": config.model.base_url,
            "styles": styles, "states": states, "kinds": kinds, "n": args.n, "seed": args.seed,
            "thinking": args.thinking if args.thinking != "config" else config.model.thinking,
            "max_tokens": args.max_tokens, "started": time.strftime("%Y-%m-%d %H:%M:%S")}

    def progress(r: Result, asked: int, total: int) -> None:
        if args.verbose:
            print(f"[{asked}/{total}] [{r.style} {r.state} {r.question.kind}] {r.verdict.upper()} "
                  f"want {r.question.answer!r}: {r.question.text} -> {r.reply!r}", flush=True)
        elif asked % 25 == 0 or asked == total:
            minutes = (time.monotonic() - started) / 60
            print(f"{asked}/{total} asked, {minutes:.1f} min", flush=True)

    def after_group(report: Report) -> None:
        state, style = next(reversed(report.maps))
        rs = [r for r in report.results if (r.state, r.style) == (state, style)]
        print(f"  {style:<8} {state:<15} {sum(r.right for r in rs)}/{len(rs)} right, "
              f"{sum(r.verdict == 'ambiguous' for r in rs)} ambiguous, {sum(r.verdict == 'error' for r in rs)} errors",
              flush=True)
        if args.json:
            data = to_json(report, {**meta, "elapsed_s": round(time.monotonic() - started, 1)})
            args.json.write_text(json.dumps(data, indent=1, ensure_ascii=False))

    report = run_probe(ModelClient(config.model), maps, styles, args.n, args.seed, kinds=kinds,
                       options=options, progress=progress, after_group=after_group)
    print(format_table(report, args.reference), flush=True)
    return 1 if report.aborted else 0


def _dry_run(maps, styles, kinds, args) -> int:
    per_state = {s: make_questions(tm, args.n, random.Random(f"{args.seed}:{s}"), kinds) for s, tm in maps.items()}
    print(f"{'state':<15}" + "".join(f"{SHORT[k]:>10}" for k in kinds) + f"{'all':>8}")
    for state, qs in per_state.items():
        print(f"{state:<15}" + "".join(f"{sum(q.kind == k for q in qs):>10}" for k in kinds) + f"{len(qs):>8}")
        if args.verbose:
            for q in qs:
                print(f"    {q.kind}: {q.text} -> {q.answer}")
    total = sum(len(qs) for qs in per_state.values())
    print(f"\n{total} questions per style, {total * len(styles)} for {len(styles)} styles: about "
          f"{total * len(styles) * 2 / 60:.0f} min at 2 s a question\n")
    print(f"{'tokens':<15}" + "".join(f"{s:>9}" for s in styles))
    for state, tm in maps.items():
        print(f"{state:<15}" + "".join(f"{estimate_tokens(tmod.render(tm, style=s)):>9}" for s in styles))
    return 0


if __name__ == "__main__":
    sys.exit(main())
