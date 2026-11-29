"""Walk test for the text map (WP7.2): does the map say what a step really does?

    POKEMON_ROM=... .venv/bin/python tests/fixtures/tilemap/walk_check.py [--per-map N] [--total N]

From every state in states/firered/ and tests/fixtures/reader/ where the player is free in
the overworld, and from every tile reached by walking on from them (breadth first, warps
followed into new maps, at most ``--per-map`` tiles per map), the script tries each of the
four directions on a restored copy of the state and compares the outcome with
``tilemap.predict_step``, which reads only the rendered map:

- ``move``: the player ends one tile on (or crosses the map edge into a connected map);
- ``jump``: two tiles on (a ledge);
- ``warp``: a different map, other than by walking over the edge;
- ``read``: still on the same tile, with the text of a sign walked into open (the game's
  ``sMsgBoxIsCancelable`` flag, which only walking into a sign sets);
- ``blocked``: still on the same tile.

A wild battle that starts before the player leaves the tile (standing in grass) says nothing
about the map; such steps are listed under ``interrupted`` and not compared.

A press that only turns the player (a timing artefact, not a map fact) is retried once facing
that way. Each step is a 12-frame press and 12 frames released (the harness's press), then
the harness's own settle (``Executor.settle``). Writes ``walk_check.json`` beside this file:
counts, the maps covered and every disagreement with the tile data that explains it.
"""
from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import time
from collections import Counter, deque
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.core.interfaces import Button  # noqa: E402
from harness.emu.bridge import MgbaBridge  # noqa: E402
from harness.gen3.actions import Executor  # noqa: E402
from harness.gen3.profiles import profile_for  # noqa: E402
from harness.gen3.tilemap import (DIRECTIONS, MAP_OFFSET, predict_step, read_tilemap,  # noqa: E402
                                  _attributes, _behavior)

BUTTONS = {"up": Button.UP, "down": Button.DOWN, "left": Button.LEFT, "right": Button.RIGHT}
START_DIRS = [ROOT / "states" / "firered", ROOT / "tests" / "fixtures" / "reader"]


class Game:
    def __init__(self, rom):
        self.b = MgbaBridge(rom)
        self.p = profile_for(self.b)
        self.ex = Executor(self.b, self.p)

    def settle(self):
        self.ex.settled = False
        self.ex.last_settle = None
        return self.ex.settle()

    def where(self):
        sb1 = self.b.read32(self.p.symbol("gSaveBlock1Ptr"))
        x, y, g, n = struct.unpack("<hhbb", self.b.read_range(sb1, 6))
        return (g, n), (x, y)

    def map_size(self):
        layout = self.b.read32(self.p.symbol("gMapHeader"))
        return struct.unpack("<ii", self.b.read_range(layout, 8))

    def free(self, mode=None):
        mode = mode or self.ex.mode()
        return mode.mode == "overworld" and mode.detail == "free" and mode.idle

    def tile_info(self, x, y):
        """(collision, elevation, behaviour) of a tile, for explaining a disagreement."""
        sym = self.p.symbol
        xs, ys, grid = struct.unpack("<iiI", self.b.read_range(sym("VMap"), 12))
        vx, vy = x + MAP_OFFSET, y + MAP_OFFSET
        if not (0 <= vx < xs and 0 <= vy < ys):
            return None
        block = self.b.read16(grid + 2 * (vy * xs + vx))
        attrs = _attributes(self.b, self.b.read32(sym("gMapHeader")))
        return {"collision": (block >> 10) & 3, "elevation": block >> 12,
                "behavior": hex(_behavior(attrs, block & 0x3FF)), "undefined": block == 0x3FF}

    def npcs(self):
        objs = self.b.read_range(self.p.symbol("gObjectEvents"), 0x24 * 16)
        out = []
        for i in range(16):
            d = objs[i * 0x24:(i + 1) * 0x24]
            if d[0] & 1 and not d[2] & 1:
                cx, cy, qx, qy = struct.unpack_from("<hhhh", d, 0x10)
                out.append(((cx - 7, cy - 7), (qx - 7, qy - 7)))
        return out


def outcome(game, start_map, start, direction, size):
    """Press once (and once more if that only turned the player); classify what happened."""
    dx, dy = DIRECTIONS[direction]
    for attempt in (1, 2):
        game.b.press(BUTTONS[direction], game.p.press_hold_frames, game.p.press_release_frames)
        settle = game.settle()
        m, pos = game.where()
        if m != start_map:
            tx, ty = start[0] + dx, start[1] + dy
            edge = not (0 <= tx < size[0] and 0 <= ty < size[1])
            return ("move" if edge else "warp"), attempt, settle
        if pos == (start[0] + dx, start[1] + dy):
            return "move", attempt, settle
        if pos == (start[0] + 2 * dx, start[1] + 2 * dy):
            return "jump", attempt, settle
        if pos != tuple(start):
            return f"other {pos}", attempt, settle
        if settle.mode.mode == "battle":
            return "battle before the step", attempt, settle
        if settle.mode.mode != "overworld" and settle.mode.detail == "dialog" and \
                game.b.read8(game.p.symbol("sMsgBoxIsCancelable")) == 1:
            return "read", attempt, settle     # walked into a sign: its text opened, the player stayed
        if attempt == 1 and game.free(settle.mode):
            continue   # maybe only turned; try once more facing that way
        return "blocked", attempt, settle
    return "blocked", 2, settle


def explore(game, starts, per_map, total, log):
    results, disagreements, interrupted = [], [], []
    seen_tiles = set()
    per_map_count = Counter()
    queue = deque()
    for path in starts:
        game.b.load_state(path)
        game.settle()
        if not game.free():
            log(f"skip {path.name}: not free ({game.ex.mode().detail})")
            continue
        queue.append((path.name, game.b.state_bytes()))
    while queue and len(seen_tiles) < total:
        origin, state = queue.popleft()
        game.b.load_state_bytes(state)
        start_map, start = game.where()
        key = (start_map, start)
        if key in seen_tiles or per_map_count[start_map] >= per_map:
            continue
        tm = read_tilemap(game.b, game.p)
        if tm is None or not game.free():
            continue
        seen_tiles.add(key)
        per_map_count[start_map] += 1
        size = game.map_size()
        for direction in DIRECTIONS:
            game.b.load_state_bytes(state)
            tm = read_tilemap(game.b, game.p)
            predicted = predict_step(tm, direction)
            dx, dy = DIRECTIONS[direction]
            target = (start[0] + dx, start[1] + dy)
            symbol = tm.at(*target)
            npcs_before = game.npcs()
            actual, attempts, settle = outcome(game, start_map, start, direction, size)
            row = {"map": list(start_map), "x": start[0], "y": start[1], "dir": direction,
                   "symbol": symbol, "under": tm.under, "predicted": predicted, "actual": actual,
                   "attempts": attempts, "after": settle.mode.detail, "origin": origin}
            if actual == "battle before the step":
                interrupted.append(row)
                continue
            results.append(row)
            after = game.b.state_bytes() if actual in ("move", "jump", "warp") and game.free(settle.mode) else None
            if predicted != actual:
                game.b.load_state_bytes(state)
                row = dict(row, target=game.tile_info(*target), here=game.tile_info(*start),
                           npcs_before=npcs_before)
                disagreements.append(row)
                log(f"DISAGREE {row}")
            if after is not None:
                game.b.load_state_bytes(after)
                new_map = game.where()[0]
                if per_map_count[new_map] == 0 and new_map != start_map:
                    queue.appendleft((origin, after))   # a new map first
                else:
                    queue.append((origin, after))
        if len(seen_tiles) % 25 == 0:
            log(f"{len(seen_tiles)} tiles, {len(results)} steps, {len(disagreements)} disagreements, "
                f"maps {dict(per_map_count)}")
    return results, disagreements, interrupted, per_map_count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--per-map", type=int, default=60)
    parser.add_argument("--total", type=int, default=420)
    parser.add_argument("--out", default=str(HERE / "walk_check.json"))
    args = parser.parse_args(argv)
    rom = os.environ.get("POKEMON_ROM", str(ROOT / "Pokemon Fire Red.gba"))
    game = Game(rom)
    starts = [p for d in START_DIRS for p in sorted(d.glob("*.state"))]
    t0 = time.perf_counter()
    results, disagreements, interrupted, per_map = explore(game, starts, args.per_map, args.total,
                                              lambda s: print(s, flush=True))
    agree = sum(1 for r in results if r["predicted"] == r["actual"])
    by_kind = Counter((r["predicted"], r["actual"]) for r in results)
    summary = {
        "tiles": sum(per_map.values()),
        "maps": {f"{g}.{n} {game.p.map_name(g, n)}": c for (g, n), c in sorted(per_map.items())},
        "steps": len(results),
        "agree": agree,
        "disagree": len(disagreements),
        "predicted_vs_actual": {f"{p} -> {a}": c for (p, a), c in sorted(by_kind.items())},
        "turn_only_retries": sum(1 for r in results if r["attempts"] == 2 and r["actual"] != "blocked"),
        "seconds": round(time.perf_counter() - t0, 1),
        "battle_before_the_step": len(interrupted),
        "disagreements": disagreements,
        "interrupted": interrupted,
        "warps": [r for r in results if "warp" in (r["predicted"], r["actual"])],
    }
    Path(args.out).write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("disagreements", "interrupted", "warps")},
                     indent=1))


if __name__ == "__main__":
    main()
