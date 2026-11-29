"""Exploration memory (the ``exploration_map`` help switch) and novelty tokens, read from RAM.

``Explorer`` remembers, per map, what has been on the screen in this trial: the tiles of the
same 15 x 11 window ``tilemap.py`` renders, read at every settled reading (the adapter feeds it
the facts after each press, after each auto-advance press and at each observation), the tiles
the player has stood on, and the exits seen (doors, stairs and entrances, exit mats and side
stairs, and map edges that lead on). An exit learns where it leads only when the player goes
through it, and the exit the player arrives on learns where it came from.
``text(key, x, y)`` turns the memory of the current map into a compact block for the prompt
(about 80 to 165 estimated tokens in Pallet Town, Oak's lab, Route 1 and Viridian City; bounded
for any map by ``MAX_CELLS``, ``MAX_EXITS`` and ``MAX_OTHER_MAPS``). Nothing here reads RAM
except ``map_size``, and nothing steps the emulator.

Which exit was used is worked out from the last reading on the old map and the direction pressed
since: standing on an exit mat or side stairs (or a map edge) and pressing its direction, or
pressing into a door (up) or onto stairs or an entrance. A warp that matches none of these (a
script moving the player, a whiteout) marks no exit. On arrival, the exit under the player (or
the door just above, since the game walks the player one step out of a door) learns where the
player came from; crossing a map edge marks the edge tile on both maps.

What is shown (fairness: only what has been on screen):

- A grid of coarse blocks (``BLOCK`` x ``BLOCK`` tiles, aligned to the map's coordinates), one
  symbol per block: ``@`` the player's block, ``o`` a block the player has stood in, ``.`` a
  block of which at least one tile has been on screen, ``?`` a block never on screen. Only the
  bounding box of the blocks that have been on screen is drawn, so the grid never shows how big
  the map is beyond what was seen. A tile counts as seen only if it lies inside the map; the
  window's tiles past the map's edge (the border, or a connected map drawn alongside) are not
  this map's. Maps whose seen area is more than ``MAX_CELLS`` blocks across get larger blocks.
- "Exits seen here": position, kind and what is known: "not used yet", "leads to <place>" (it was
  used), or "you came in here from <place>" (the player arrived on it). Map edges count as an
  exit where a walkable tile of this map on its edge has a walkable tile beyond it on screen
  (``tilemap`` makes a tile past the edge walkable only when a map is connected there).
- "Not seen yet": the sides of the map whose edge the screen has never reached ("how far this
  place goes to the north"). That says only that the screen has not shown that side's end; it
  is said for a side exactly when no window has passed the map's edge on that side, which is
  what the player could have seen.
- "Other places you have been", most recent first, each with its exits seen but neither used
  nor arrived through, or "(none)" (``MAX_OTHER_MAPS`` places, ``MAX_OTHER_EXITS`` exits each).
  So the model can recall that the lab had only the one door.

Place names are the map names the facts block uses (``Location:``), without the town's name for
places in the same town as the player (``Player's House 1F`` anywhere in Pallet Town). With
``ram_facts`` off the facts block is hidden but this block still names places; the exploration
map is itself RAM-derived help, like the coordinates of the text map.

Example (Pallet Town after visiting both houses, the lab and Route 1)::

    Pallet Town, one mark per 5x5 tiles (@ you are here, o walked, . seen, ? not seen yet):
         x0  x5 x10 x15 x20
    y0    .   .   o   .   .
    y5    .   o   @   o   .
    y10   .   .   o   o   .
    y15   ?   .   .   .   .
    Exits seen here:
    - north edge at x=12..13: leads to Route 1
    - door (6,7): leads to Player's House 1F
    - door (15,7): leads to Rival's House
    - door (16,13): you came in here from Professor Oak's Lab
    Not seen yet: how far this place goes to the south and east.
    Other places you have been, latest first, with the exits seen there but not used yet: Route 1 (none); ...

Novelty tokens (``novelty_tokens``) are opaque strings for the stuck detector's "nothing new for
N turns" notice: coarse blocks seen and stood in (``seen:G.N:bx,by``, ``stood:G.N:bx,by``,
always ``NOVELTY_BLOCK`` tiles), the progress tokens without the per-tile ones (``map:``,
``money:``, ``bag:``, ``exp:``...), a digest of the on-screen text, of the battlers in a battle
and of the party's condition. Pacing an area already seen gives nothing new; a battle that moves
on, a dialog being paged, and a menu that shows something new do.
"""
from __future__ import annotations

import hashlib
import math
import struct
from dataclasses import dataclass, field
from typing import Any

from harness.gen3.tilemap import (
    DIRECTIONS,
    DOOR,
    GRASS,
    OPEN,
    PLAYER,
    PRESS_WARP,
    STEP_WARP,
    TileMap,
)

BLOCK = 5
"""Tiles per side of one block of the rendered grid (for a seen area up to ``MAX_CELLS`` blocks)."""
NOVELTY_BLOCK = 5
"""Tiles per side of one block of the novelty tokens (fixed)."""
MAX_CELLS = 10
"""At most this many blocks across or down; bigger seen areas use bigger blocks."""
MAX_EXITS = 10
"""Exits listed for the current map at most (nearest first past this many)."""
MAX_OTHER_MAPS = 5
MAX_OTHER_EXITS = 3

MEMORY_VERSION = 1

# struct MapHeader (include/global.fieldmap.h): const struct MapLayout *mapLayout at 0x00
HEADER_LAYOUT = 0x00
# struct MapLayout (include/global.fieldmap.h): s32 width at 0x00, s32 height at 0x04
LAYOUT_SIZE = 0x00

SIDES = ("up", "down", "left", "right")
SIDE_WORDS = {"up": "north", "down": "south", "left": "west", "right": "east"}
OPPOSITE = {"up": "down", "down": "up", "left": "right", "right": "left"}

_WALKABLE = frozenset({OPEN, GRASS})

# Exit kinds
K_DOOR, K_ENTRANCE, K_MAT, K_STAIRS, K_EDGE = "door", "entrance", "mat", "stairs", "edge"


@dataclass
class Exit:
    kind: str
    direction: str | None = None
    """Press direction for a mat or side stairs; the side of the map for an edge."""
    used: bool = False
    leads_to: str | None = None
    came_from: str | None = None

    def to_json(self) -> list[Any]:
        return [self.kind, self.direction, self.used, self.leads_to, self.came_from]

    @classmethod
    def from_json(cls, data: list[Any]) -> "Exit":
        kind, direction, used, leads_to, came_from = data
        return cls(kind, direction, bool(used), leads_to, came_from)


@dataclass
class MapMemory:
    key: str
    name: str
    width: int
    height: int
    seen: set[tuple[int, int]] = field(default_factory=set)
    stood: set[tuple[int, int]] = field(default_factory=set)
    edges: set[str] = field(default_factory=set)
    """Sides past whose edge some window has reached."""
    exits: dict[tuple[int, int], Exit] = field(default_factory=dict)
    visit: int = 0
    """Order of the last arrival (higher is more recent)."""

    def inside(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "size": [self.width, self.height],
            "seen": _pack(self.seen, self.width, self.height),
            "stood": _pack(self.stood, self.width, self.height),
            "edges": sorted(self.edges),
            "exits": [[x, y, *e.to_json()] for (x, y), e in sorted(self.exits.items())],
            "visit": self.visit,
        }

    @classmethod
    def from_json(cls, key: str, data: dict[str, Any]) -> "MapMemory":
        w, h = data["size"]
        m = cls(key, data["name"], int(w), int(h))
        m.seen = _unpack(data["seen"], m.width, m.height)
        m.stood = _unpack(data["stood"], m.width, m.height)
        m.edges = set(data["edges"]) & set(SIDES)
        for x, y, *rest in data["exits"]:
            m.exits[(int(x), int(y))] = Exit.from_json(rest)
        m.visit = int(data["visit"])
        return m


def _pack(tiles: set[tuple[int, int]], w: int, h: int) -> str:
    bits = bytearray((w * h + 7) // 8)
    for x, y in tiles:
        i = y * w + x
        bits[i >> 3] |= 1 << (i & 7)
    return bits.hex()


def _unpack(text: str, w: int, h: int) -> set[tuple[int, int]]:
    bits = bytes.fromhex(text)
    out = set()
    for i in range(min(w * h, len(bits) * 8)):
        if bits[i >> 3] >> (i & 7) & 1:
            out.add((i % w, i // w))
    return out


def map_size(bridge, profile) -> tuple[int, int]:
    """Width and height of the loaded map, from ``gMapHeader.mapLayout``."""
    layout = bridge.read32(profile.symbol("gMapHeader") + HEADER_LAYOUT)
    w, h = struct.unpack("<ii", bridge.read_range(layout + LAYOUT_SIZE, 8))
    return w, h


class Explorer:
    """The exploration memory of one trial. See the module docstring."""

    def __init__(self) -> None:
        self.maps: dict[str, MapMemory] = {}
        self.visits = 0
        self._last: tuple[str, int, int] | None = None
        """Map key and position at the last reading, for telling which exit was used."""
        self._arrival: tuple[str, int, int, str, str | None] | None = None
        """(map, x, y, came from, travel direction) waiting for the map's first tile read."""

    # --- updating ------------------------------------------------------------------

    def reset(self) -> None:
        self.__init__()

    def forget_position(self) -> None:
        """The game jumped (a state was loaded): the next map change is not an exit used."""
        self._last = None
        self._arrival = None

    def update(self, key: str, name: str, x: int, y: int, tm: TileMap | None,
               size: tuple[int, int] | None, button: str | None) -> None:
        """One settled reading: the map ``key`` (``G.N``) and its ``name``, the player's tile,
        the tile map if the field is on screen (with the map's ``size``), and the direction
        pressed since the previous reading (``up``... or None)."""
        last, self._last = self._last, (key, x, y)
        moved = last is not None and last[0] != key
        if moved:
            source = self.maps.get(last[0])
            direction = button if button in DIRECTIONS else None
            if source is not None:
                self._depart(source, last[1], last[2], direction, name)
            self._arrival = (key, x, y, source.name if source is not None else "", direction)
        tiles = tm if tm is not None and tm.map_id == _map_id(key) and size is not None else None
        m = self.maps.get(key)
        if m is None:
            if tiles is None:
                return            # nothing of this map on screen yet
            m = self.maps[key] = MapMemory(key, name, size[0], size[1])
        if moved or m.visit == 0:
            self.visits += 1
            m.visit = self.visits
        if tiles is not None:
            self._see(m, tiles)
        if m.inside(x, y):
            m.stood.add((x, y))
            m.seen.add((x, y))
        if self._arrival is not None and self._arrival[0] == key and tiles is not None:
            self._arrive(m)

    def _see(self, m: MapMemory, tm: TileMap) -> None:
        left, top = tm.left, tm.top
        right, bottom = left + tm.width - 1, top + tm.height - 1
        if left < 0:
            m.edges.add("left")
        if top < 0:
            m.edges.add("up")
        if right >= m.width:
            m.edges.add("right")
        if bottom >= m.height:
            m.edges.add("down")
        x0, x1 = max(left, 0), min(right, m.width - 1)
        y0, y1 = max(top, 0), min(bottom, m.height - 1)
        for yy in range(y0, y1 + 1):
            for xx in range(x0, x1 + 1):
                m.seen.add((xx, yy))

        def cls(xx: int, yy: int) -> str | None:
            c = tm.at(xx, yy)
            return tm.under if c == PLAYER else c

        for yy in range(y0, y1 + 1):
            row = tm.rows[yy - top]
            for xx in range(x0, x1 + 1):
                c = row[xx - left]
                if c == PLAYER:
                    c = tm.under
                if c == DOOR:
                    m.exits.setdefault((xx, yy), Exit(K_DOOR))
                elif c == STEP_WARP:
                    m.exits.setdefault((xx, yy), Exit(K_ENTRANCE))
                elif c == PRESS_WARP and (xx, yy) in tm.press:
                    kind = K_STAIRS if (xx, yy) in tm.stairs else K_MAT
                    m.exits.setdefault((xx, yy), Exit(kind, tm.press[(xx, yy)]))
        # Map edges with a way on: a walkable edge tile and a walkable tile past it.
        for side in SIDES:
            dx, dy = DIRECTIONS[side]
            if side in ("up", "down"):
                yy = 0 if side == "up" else m.height - 1
                if not y0 <= yy <= y1:
                    continue
                tiles = [(xx, yy) for xx in range(x0, x1 + 1)]
            else:
                xx = 0 if side == "left" else m.width - 1
                if not x0 <= xx <= x1:
                    continue
                tiles = [(xx, yy) for yy in range(y0, y1 + 1)]
            for tx, ty in tiles:
                if cls(tx, ty) in _WALKABLE and cls(tx + dx, ty + dy) in _WALKABLE:
                    m.exits.setdefault((tx, ty), Exit(K_EDGE, side))

    def _depart(self, m: MapMemory, x: int, y: int, direction: str | None, to: str) -> None:
        """Mark the exit of ``m`` the player just left through, if one matches."""
        if direction is None:
            return
        dx, dy = DIRECTIONS[direction]
        here = m.exits.get((x, y))
        ahead = m.exits.get((x + dx, y + dy))
        on_edge = {"up": y == 0, "down": y == m.height - 1, "left": x == 0, "right": x == m.width - 1}[direction]
        chosen = None
        if here is not None and here.kind in (K_MAT, K_STAIRS, K_EDGE) and here.direction == direction:
            chosen = here
        elif ahead is not None and (ahead.kind == K_ENTRANCE or (ahead.kind == K_DOOR and direction == "up")):
            chosen = ahead
        elif on_edge and m.inside(x, y):
            chosen = m.exits.setdefault((x, y), Exit(K_EDGE, direction))
        if chosen is not None:
            chosen.used = True
            chosen.leads_to = to

    def _arrive(self, m: MapMemory) -> None:
        _, x, y, came_from, direction = self._arrival
        self._arrival = None
        if not came_from:
            return
        found = m.exits.get((x, y))
        if found is None and (x, y - 1) in m.exits and m.exits[(x, y - 1)].kind == K_DOOR:
            found = m.exits[(x, y - 1)]       # out of a door the player steps off it, downwards
        if found is None and direction is not None:
            side = OPPOSITE[direction]
            on_edge = {"up": y == 0, "down": y == m.height - 1, "left": x == 0, "right": x == m.width - 1}[side]
            if on_edge and m.inside(x, y):
                found = m.exits.setdefault((x, y), Exit(K_EDGE, side))
        if found is not None and found.came_from is None:
            found.came_from = came_from

    # --- rendering -----------------------------------------------------------------

    def text(self, key: str, x: int, y: int) -> str | None:
        """The block for the prompt while on map ``key`` at (x, y), or None if nothing of
        this map has been on screen."""
        m = self.maps.get(key)
        if m is None or not m.seen:
            return None
        short = _shortener(m.name)
        size, grid = _grid(m, x, y)
        lines = [f"{m.name}, one mark per {size}x{size} tiles (@ you are here, o walked, . seen, ? not seen yet):"]
        lines += grid
        lines += _exit_lines(m, x, y, short)
        unseen = [SIDE_WORDS[s] for s in ("up", "down", "left", "right") if s not in m.edges]
        if unseen:
            lines.append(f"Not seen yet: how far this place goes to the {_and(unseen)}.")
        others = sorted((o for o in self.maps.values() if o.key != key), key=lambda o: -o.visit)
        if others:
            parts = []
            for o in others[:MAX_OTHER_MAPS]:
                unused = [g for g in _groups(o) if not g.used and not g.came_from]
                if unused:
                    shown = ", ".join(g.label() for g in unused[:MAX_OTHER_EXITS])
                    more = f" and {len(unused) - MAX_OTHER_EXITS} more" if len(unused) > MAX_OTHER_EXITS else ""
                    parts.append(f"{short(o.name)} ({shown}{more})")
                else:
                    parts.append(f"{short(o.name)} (none)")
            more = len(others) - MAX_OTHER_MAPS
            tail = f"; and {more} more" if more > 0 else ""
            lines.append("Other places you have been, latest first, with the exits seen there but not used yet: "
                         + "; ".join(parts) + tail + ".")
        return "\n".join(lines)

    # --- saving --------------------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {
            "version": MEMORY_VERSION,
            "visits": self.visits,
            "maps": {k: m.to_json() for k, m in sorted(self.maps.items())},
        }

    def merge_json(self, data: dict[str, Any] | None) -> None:
        """Add a saved memory to this one (a union: what was seen stays seen)."""
        if not data:
            return
        if data.get("version") != MEMORY_VERSION:
            raise ValueError(f"exploration memory version {data.get('version')!r} is not {MEMORY_VERSION}")
        for key, raw in data["maps"].items():
            saved = MapMemory.from_json(key, raw)
            m = self.maps.get(key)
            if m is None:
                self.maps[key] = saved
                continue
            m.seen |= saved.seen
            m.stood |= saved.stood
            m.edges |= saved.edges
            for t, e in saved.exits.items():
                mine = m.exits.get(t)
                if mine is None:
                    m.exits[t] = e
                else:
                    mine.used = mine.used or e.used
                    mine.leads_to = mine.leads_to or e.leads_to
                    mine.came_from = mine.came_from or e.came_from
            m.visit = max(m.visit, saved.visit)
        self.visits = max(self.visits, int(data["visits"]))


def _map_id(key: str) -> tuple[int, int]:
    g, n = key.split(".")
    return int(g), int(n)


def _and(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _block_size(m: MapMemory) -> int:
    xs = [x for x, _ in m.seen]
    ys = [y for _, y in m.seen]
    extent = max(max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)
    return max(BLOCK, BLOCK * math.ceil(extent / (BLOCK * MAX_CELLS)))


def _shortener(here: str):
    """Names of places inside the same town as ``here`` lose the town's name:
    ``Pallet Town - Player's House 1F`` is ``Player's House 1F`` anywhere in Pallet Town."""
    prefix = here.split(" - ", 1)[0] + " - "

    def short(name: str) -> str:
        return name[len(prefix):] if name.startswith(prefix) and len(name) > len(prefix) else name
    return short


def _grid(m: MapMemory, px: int, py: int) -> tuple[int, list[str]]:
    size = _block_size(m)
    seen = {(x // size, y // size) for x, y in m.seen}
    stood = {(x // size, y // size) for x, y in m.stood}
    bx0, bx1 = min(b[0] for b in seen), max(b[0] for b in seen)
    by0, by1 = min(b[1] for b in seen), max(b[1] for b in seen)
    here = (px // size, py // size) if m.inside(px, py) else None
    xl = [f"x{bx * size}" for bx in range(bx0, bx1 + 1)]
    yl = [f"y{by * size}" for by in range(by0, by1 + 1)]
    cell = max(len(s) for s in xl) + 1
    lab = max(len(s) for s in yl)
    lines = [" " * lab + "".join(s.rjust(cell) for s in xl)]
    for by, label in zip(range(by0, by1 + 1), yl):
        row = []
        for bx in range(bx0, bx1 + 1):
            b = (bx, by)
            mark = "@" if b == here else "o" if b in stood else "." if b in seen else "?"
            row.append(mark.rjust(cell))
        lines.append(label.ljust(lab) + "".join(row))
    return size, lines


@dataclass
class _Group:
    kind: str
    direction: str | None
    tiles: list[tuple[int, int]]
    used: bool
    leads_to: str | None
    came_from: str | None

    def label(self) -> str:
        xs = sorted({t[0] for t in self.tiles})
        ys = sorted({t[1] for t in self.tiles})
        if self.kind == K_EDGE:
            side = SIDE_WORDS[self.direction or "up"]
            if self.direction in ("up", "down"):
                span = f"x={xs[0]}" if len(xs) == 1 else f"x={xs[0]}..{xs[-1]}"
            else:
                span = f"y={ys[0]}" if len(ys) == 1 else f"y={ys[0]}..{ys[-1]}"
            return f"{side} edge at {span}"
        x = str(xs[0]) if len(xs) == 1 else f"{xs[0]}..{xs[-1]}"
        y = str(ys[0]) if len(ys) == 1 else f"{ys[0]}..{ys[-1]}"
        where = f"({x},{y})"
        if self.kind == K_DOOR:
            return f"door {where}"
        if self.kind == K_ENTRANCE:
            return f"stairs or entrance {where}"
        word = "exit mat" if self.kind == K_MAT else "stairs"
        return f"{word} {where}, press {str(self.direction).upper()}"

    def status(self, short=lambda name: name) -> str:
        if self.used and self.leads_to:
            return f"leads to {short(self.leads_to)}"
        if self.came_from:
            return f"you came in here from {short(self.came_from)}"
        return "not used yet"


def _groups(m: MapMemory) -> list[_Group]:
    """Exits of ``m`` with neighbouring tiles of the same kind (in a row or a column) merged,
    in reading order."""
    groups: list[_Group] = []
    done: set[tuple[int, int]] = set()
    for t in sorted(m.exits, key=lambda p: (p[1], p[0])):
        if t in done:
            continue
        e = m.exits[t]
        tiles = [t]
        done.add(t)
        for step in ((1, 0), (0, 1)):
            nxt = (t[0] + step[0], t[1] + step[1])
            while nxt in m.exits and nxt not in done and _same(m.exits[nxt], e):
                tiles.append(nxt)
                done.add(nxt)
                nxt = (nxt[0] + step[0], nxt[1] + step[1])
            if len(tiles) > 1:
                break
        members = [m.exits[p] for p in tiles]
        groups.append(_Group(
            e.kind, e.direction, tiles,
            used=any(x.used for x in members),
            leads_to=next((x.leads_to for x in members if x.leads_to), None),
            came_from=next((x.came_from for x in members if x.came_from), None),
        ))
    return groups


def _same(a: Exit, b: Exit) -> bool:
    return a.kind == b.kind and a.direction == b.direction


def _exit_lines(m: MapMemory, px: int, py: int, short) -> list[str]:
    groups = _groups(m)
    if not groups:
        return ["Exits seen here: none yet."]
    shown = groups
    if len(groups) > MAX_EXITS:
        near = sorted(groups, key=lambda g: min(abs(t[0] - px) + abs(t[1] - py) for t in g.tiles))[:MAX_EXITS]
        shown = [g for g in groups if g in near]
    lines = ["Exits seen here:"]
    lines += [f"- {g.label()}: {g.status(short)}" for g in shown]
    if len(groups) > len(shown):
        lines.append(f"- and {len(groups) - len(shown)} more further away")
    return lines


# --- novelty ------------------------------------------------------------------------

def _digest(text: str) -> str:
    return hashlib.blake2b(text.encode("utf-8", "surrogatepass"), digest_size=6).hexdigest()


def novelty_tokens(facts, tm: TileMap | None, size: tuple[int, int] | None) -> set[str]:
    """Opaque tokens describing what this reading shows; see the module docstring."""
    s = facts.snapshot
    key = f"{s.map_group}.{s.map_num}"
    tokens = {t for t in facts.progress if not t.startswith("tile:")}
    tokens.add(f"map:{key}")
    n = NOVELTY_BLOCK
    if tm is not None and size is not None:
        w, h = size
        x0, x1 = max(tm.left, 0), min(tm.left + tm.width - 1, w - 1)
        y0, y1 = max(tm.top, 0), min(tm.top + tm.height - 1, h - 1)
        for by in range(y0 // n, y1 // n + 1):
            for bx in range(x0 // n, x1 // n + 1):
                tokens.add(f"seen:{key}:{bx},{by}")
    if facts.mode == "overworld":
        tokens.add(f"stood:{key}:{s.x // n},{s.y // n}")
    ms = facts.mode_state
    if ms.text is not None and not ms.text_printing:
        tokens.add("text:" + _digest(ms.text))
    if facts.battle is not None:
        tokens.add("battle:" + _digest(";".join(
            f"{b.side}{b.battler}:{b.species_id}:{b.level}:{b.hp}/{b.max_hp}:{b.status}:"
            + ",".join(str(mv.pp) for mv in b.moves) for b in facts.battle.battlers)))
    if facts.party and all(p.state in ("ok", "empty") for p in facts.party):
        tokens.add("partymon:" + _digest(";".join(
            f"{p.species_id}:{p.level}:{p.hp}/{p.max_hp}:{p.status}:" + ",".join(str(mv.pp) for mv in p.moves)
            for p in facts.party if p.usable)))
    return tokens
