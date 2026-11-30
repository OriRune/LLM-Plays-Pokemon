"""Which text map can a model read? (WP7.13) Asks questions with known answers about real maps.

    .venv/bin/python tools/probe_map.py CONFIG.toml [--n N] [--style grid|spans|both] [--seed S]

Loads a few real states (Oak's lab with people, Pallet Town, a room of the player's house, Route 1),
reads the screen's tiles (``tilemap.read_tilemap``) and renders the map in each style
(``tilemap.render(tm, style=...)``: the grid of symbols, or one line per row of runs of tiles). For
each state it makes ``N`` questions of each of four kinds, with answers computed from the tile map
itself, and asks the configured model each one about each style:

- ``what_at``: "What is at (x,y)?" (a tile in view; the answer is its word: open, blocked, tall
  grass, door, sign, the person's word...)
- ``where_is``: "Which tile is the <word> on?" (someone or something on screen whose word is unique)
- ``is_open``: "Is (x,y) open ground you could walk onto?" (yes for open ground and tall grass)
- ``steps_to_blocked``: "How many steps <direction> of you is the nearest blocked tile?" (counting
  tiles from the player along the row or column to the first tile the map marks blocked)

Each answer is scored right or wrong (``score``) and the script prints, per style, the share right
per kind and per state, and the tokens of each rendered map (``estimate_tokens``, and the server's
prompt tokens when it reports them). The questions are the same for every style (one seed).

It sends requests only through ``harness.core.model_client.ModelClient`` with the config's
``[model]`` block, to the server that block names, and nothing else; the emulator never steps
(states are loaded and read). Start the model server yourself first.
"""
from __future__ import annotations

import argparse
import os
import random
import re
import sys
from dataclasses import dataclass, field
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
}
KINDS = ("what_at", "where_is", "is_open", "steps_to_blocked")
SYSTEM = ("You read a text map of the screen of a game and answer questions about it. Answer in one short "
          "line with the answer only.")
_WORDS = {tmod.OPEN: "open", tmod.BLOCKED: "blocked", tmod.GRASS: "tall grass", tmod.WATER: "water",
          tmod.DOOR: "door", tmod.STEP_WARP: "stairs", tmod.SIGN: "sign", tmod.COUNTER: "counter",
          tmod.PLAYER: "you"}
_SYNONYMS = {"open": ("open", "ground", "floor", "walkable", "empty"), "blocked": ("blocked", "wall", "#"),
             "tall grass": ("grass",), "stairs": ("stairs", "entrance"), "exit mat": ("mat", "exit"),
             "you": ("you", "player", "@"), "ledge": ("ledge",)}


@dataclass(frozen=True)
class Question:
    kind: str
    text: str
    answer: str
    """The expected answer: a word, ``x,y``, ``yes``/``no`` or a number."""


@dataclass
class Result:
    state: str
    style: str
    question: Question
    reply: str
    right: bool
    prompt_tokens: int | None = None


@dataclass
class Report:
    results: list[Result] = field(default_factory=list)
    map_tokens: dict[tuple[str, str], int] = field(default_factory=dict)
    """(state, style) -> estimated tokens of the rendered map."""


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
    return _WORDS.get(cell, "blocked")


def _shown_tiles(tm: tmod.TileMap) -> list[tuple[int, int]]:
    x0, y0, x1, y1 = tm.shown
    return [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]


def steps_to_blocked(tm: tmod.TileMap, direction: str) -> int | None:
    """Tiles from the player to the first ``#`` tile in ``direction`` within the rows and columns
    shown (1 when it is next to the player); None when there is none."""
    dx, dy = tmod.DIRECTIONS[direction]
    x, y = tm.player
    n = 0
    while True:
        x, y, n = x + dx, y + dy, n + 1
        if not tm.in_view(x, y):
            return None
        if tm.at(x, y) == tmod.BLOCKED:
            return n


def make_questions(tm: tmod.TileMap, n: int, rng: random.Random) -> list[Question]:
    """Up to ``n`` questions of each kind about ``tm`` (fewer when the map has too little to ask),
    with their answers. The same ``rng`` state gives the same questions."""
    out: list[Question] = []
    tiles = [t for t in _shown_tiles(tm) if t != tm.player]
    # what is at a tile: half of them on something other than open ground, when there is any
    special = [t for t in tiles if tm.at(*t) not in (tmod.OPEN, tmod.BLOCKED)]
    for i in range(n):
        pool = special if (i % 2 == 0 and special) else tiles
        x, y = rng.choice(pool)
        out.append(Question("what_at", f"What is at ({x},{y})?", tile_word(tm, x, y)))
    marked = tmod.marks(tm)
    words = [t.word for t in marked]
    unique = [t for t in marked if words.count(t.word) == 1]
    for t in rng.sample(unique, min(n, len(unique))):
        out.append(Question("where_is", f"Which tile is the {t.word} on? Answer as (x,y).", f"{t.x},{t.y}"))
    for i in range(n):
        x, y = rng.choice(tiles)
        open_ = tm.at(x, y) in (tmod.OPEN, tmod.GRASS)
        out.append(Question("is_open", f"Is ({x},{y}) open ground you could walk onto? Answer yes or no.",
                            "yes" if open_ else "no"))
    ways = [(d, steps_to_blocked(tm, d)) for d in ("up", "down", "left", "right")]
    ways = [(d, s) for d, s in ways if s is not None]
    rng.shuffle(ways)
    for d, s in ways[:n]:
        word = {"up": "up (north)", "down": "down (south)", "left": "left (west)", "right": "right (east)"}[d]
        out.append(Question("steps_to_blocked",
                            f"Going {word} from where you stand, how many steps away is the nearest blocked tile (#)? "
                            "Count the blocked tile itself: 1 if it is right next to you. Answer with a number.",
                            str(s)))
    return out


_COORD = re.compile(r"\(?\s*(-?\d+)\s*,\s*(-?\d+)\s*\)?")
_NUMBER = re.compile(r"-?\d+")


def score(question: Question, reply: str) -> bool:
    """Whether ``reply`` gives the expected answer (lenient on form, strict on content)."""
    text = " ".join(reply.lower().split())
    if question.kind == "where_is":
        found = _COORD.findall(text)
        return bool(found) and f"{int(found[0][0])},{int(found[0][1])}" == question.answer
    if question.kind == "is_open":
        words = re.findall(r"[a-z]+", text)
        yes, no = "yes" in words, "no" in words
        return (yes and not no) if question.answer == "yes" else (no and not yes)
    if question.kind == "steps_to_blocked":
        found = _NUMBER.findall(text)
        return bool(found) and found[0] == question.answer
    expected = question.answer.lower()
    keys = _SYNONYMS.get(expected, (expected,))
    if expected not in _SYNONYMS and " " in expected:
        keys = (expected, expected.split()[-1])          # "spiky-haired boy": "boy" is enough
    hit = any(k in text for k in keys)
    if expected != "blocked" and any(k in text for k in _SYNONYMS["blocked"]) and "blocked" not in keys:
        return False                                      # "a blocked door" is not "door"
    return hit


def ask(client, map_text: str, question: Question, seed: int) -> tuple[str, int | None]:
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": f"{map_text}\n\nQuestion: {question.text}"}]
    response = client.complete(messages, seed=seed)
    return response.text, response.prompt_tokens


def run_probe(client, maps: dict[str, tmod.TileMap], styles: list[str], n: int, seed: int = 0) -> Report:
    """Ask every question about every map in every style; ``client`` has ``complete`` as
    ``ModelClient`` does (a test passes a fake)."""
    report = Report()
    for state, tm in maps.items():
        questions = make_questions(tm, n, random.Random(f"{seed}:{state}"))
        for style in styles:
            text = tmod.render(tm, style=style)
            report.map_tokens[(state, style)] = estimate_tokens(text)
            for k, q in enumerate(questions):
                reply, tokens = ask(client, text, q, seed + k)
                report.results.append(Result(state, style, q, reply, score(q, reply), tokens))
    return report


def format_table(report: Report) -> str:
    """Per style: share right per kind, per state and overall, and map tokens per state."""
    styles = sorted({r.style for r in report.results} | {s for _, s in report.map_tokens})
    states = list(dict.fromkeys([s for s, _ in report.map_tokens] + [r.state for r in report.results]))
    lines = []
    head = f"{'style':<7}" + "".join(f"{k:>18}" for k in KINDS) + f"{'all':>10}"
    lines.append(head)
    for style in styles:
        rs = [r for r in report.results if r.style == style]
        cells = []
        for kind in KINDS:
            ks = [r for r in rs if r.question.kind == kind]
            cells.append(f"{sum(r.right for r in ks)}/{len(ks)}" if ks else "-")
        total = f"{sum(r.right for r in rs)}/{len(rs)}" if rs else "-"
        lines.append(f"{style:<7}" + "".join(f"{c:>18}" for c in cells) + f"{total:>10}")
    lines.append("")
    lines.append(f"{'state':<13}" + "".join(f"{s + ' right':>14}{s + ' tokens':>14}" for s in styles))
    for state in states:
        row = f"{state:<13}"
        for style in styles:
            rs = [r for r in report.results if r.style == style and r.state == state]
            right = f"{sum(r.right for r in rs)}/{len(rs)}" if rs else "-"
            served = [r.prompt_tokens for r in rs if r.prompt_tokens]
            tokens = str(report.map_tokens.get((state, style), "-"))
            if served:
                tokens += f" ({min(served)})"
            row += f"{right:>14}{tokens:>14}"
        lines.append(row)
    lines.append("")
    lines.append("tokens: the rendered map, estimated; in brackets the smallest prompt the server counted "
                 "(map, question and instructions).")
    return "\n".join(lines)


def load_maps(rom: str) -> dict[str, tmod.TileMap]:
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.profiles import profile_for

    bridge = MgbaBridge(rom)
    profile = profile_for(bridge)
    maps = {}
    for name, path in STATES.items():
        bridge.load_state(path)
        tm = tmod.read_tilemap(bridge, profile)
        if tm is None:
            raise SystemExit(f"{path}: no map on screen")
        maps[name] = tm
    return maps


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("config", type=Path)
    parser.add_argument("--n", type=int, default=3, help="questions of each kind per state (default 3)")
    parser.add_argument("--style", choices=("grid", "spans", "both"), default="both")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--rom", default=os.environ.get("POKEMON_ROM"), help="the ROM (default: $POKEMON_ROM)")
    parser.add_argument("--verbose", action="store_true", help="print every question, answer and reply")
    args = parser.parse_args(argv)
    from harness.core.config import ConfigError, load_config
    from harness.core.model_client import ModelClient

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"config: {exc}", file=sys.stderr)
        return 2
    if not args.rom:
        print("no ROM: pass --rom or set POKEMON_ROM", file=sys.stderr)
        return 2
    styles = ["grid", "spans"] if args.style == "both" else [args.style]
    report = run_probe(ModelClient(config.model), load_maps(args.rom), styles, args.n, args.seed)
    if args.verbose:
        for r in report.results:
            print(f"[{r.style} {r.state} {r.question.kind}] {'RIGHT' if r.right else 'wrong'} "
                  f"want {r.question.answer!r}: {r.question.text} -> {r.reply!r}")
    print(format_table(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
