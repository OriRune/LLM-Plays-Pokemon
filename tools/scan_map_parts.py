"""Which FireRed maps are made of several parts with no walk between them (read-only analysis).

Usage::

    .venv/bin/python tools/scan_map_parts.py [--rom PATH] [--json docs/map_parts_firered.json]
        [--md docs/map_parts_firered.md] [--check] [--check-states GLOB ...]

``POKEMON_ROM`` (or ``--rom``) names the ROM; it is only read. Nothing here steps the emulator except
``--check``, which loads saves into a fresh ``MgbaBridge`` to compare with the live planner.

What it does
============

For every map of ``gMapGroups`` (every group; the (group, number) list is the profile's map table, from
pret), it reads from the ROM: the ``MapHeader``, its ``MapLayout`` (width, height, the block map with
collision bits, elevation and metatile ids, and the two tilesets' metatile attributes for the
behaviours), the warp, bg and object events and the connections (``MapConnections``). Struct layouts are
pret's (``include/global.fieldmap.h``); the offsets are next to each read below.

The step rules are the harness planner's own, reused, not rewritten: a ``tilemap.FieldGrid`` is built
from the ROM block map instead of the live ``VMap`` (``rom_grid``: the constructor reads RAM, so the
object is made with ``__new__`` and given the same attributes; ``classify`` and ``closed_between`` are
then the harness's code), wrapped in ``pathfind.GridTerrain``, and the steps out of each state
(x, y, level) are ``pathfind._steps_out`` (moves, one-way ledge jumps, the level rule, exit mats never
taken on the way, walls along one side), with people blocking a tile by ``Terrain.blocked_by_body``'s
rule. Added here, as ``_search`` does for a warp target: a step into a door (pressing up) or onto
stairs, a ladder or a cave mouth (``STEP_WARP``), and the steps back out of it, so a door tile belongs
to the part it opens onto. Water is not walkable (``WATER``) except in the surf layer, where the
``FieldGrid`` is built with ``surfing`` True (the harness's surfer rule: water open, land of level 3
can be landed on).

Three graphs per map:

- ``T``: terrain only (no objects, no surfing);
- ``O``: terrain plus every object template of kind normal whose movement type never takes it off its
  tile (``pathfind.MOVING_TYPES``; item balls, Cut trees, rocks, boulders, fossils, still people),
  whatever its flag, each blocking its template tile at its level; people who wander are left out;
- ``S``: terrain with surfing, no objects.

The parts are the strongly connected components of ``O`` (mutual reachability over states), projected
to tiles. A part is listed when the player can ever stand in it (``world_reach``): from the bedroom and
the Sevii harbors (the ferry is a script), over the in-map ways of any graph (walk, past objects, Surf),
warps (to the destination warp's tile; ``WARP_ID_DYNAMIC`` back to any part with a warp into the map)
and connected edges (a step off the rim onto a tile of the next map that a step may end on, or a ledge
facing the step). Closed parts (no way in at all: the tiles behind a Pokémon Center counter, fenced
gardens, strips along a map edge whose neighbour strip is closed too) are counted apart. A part under ``MIN_TILES`` tiles with no warp or edge whose objects and bg
events (on or beside it) are all also beside another part is decoration and dropped (the tile behind an
item ball or a receptionist). A part whose only warps lead to the link rooms (map group 0) is counted
apart as well: only a link-cable script takes the player there.

The live check (``--check``) loads saves, compares the live block map with the ROM's, and compares the
tiles ``pathfind.distances`` reaches (people removed) with this scan's own reach, from the player and from
one tile of every part of the map; ``pathfind.plan`` must find a walk to a sample of tiles, and into every
other part, exactly when the scan says one exists.

How two parts A and B are joined is judged per direction, A to B and B to A: by walking (``O``), only
with the objects removed (``T``: "d", naming each object whose removal alone opens the way, or a
smallest set that does together), only with surfing (``S``: "c"), or not at all in this map. The link's
classes:

- ``b``: one direction has no way in this map (one-way: a ledge), the other has one (any letter of
  that way is added: a part left by a ledge and entered only past a Cut tree is ``b, d``);
- ``d`` / ``c``: both directions have a way, needing the objects removed or Surf;
- ``a``: neither direction has a way in this map, and both parts hold a warp or an edge: joined, if at
  all, only through other maps;
- ``e``: neither direction, and one part has no warp and no edge (it is open only through another
  layer's way from a third part).

A map's classes are those of the links of a spanning forest built from the cheapest link up (Kruskal,
ranked by the link's worst class in the order b, d, c, a, e, then by how many letters and objects it
needs), so a map of n parts lists n - 1 links.

What the ROM data does not hold, and so is not here: metatiles a map script changes at load or later
(``setmetatile``; the live check counts them), flags (a flagged object may be hidden from the start or
removed later; every still object is counted as present), coord events that stop the player (scripted
stops; listed per part as "script tiles"), spinning, sliding, ice and current floors, bike-only slopes
and Strength boulders being pushed (the planner treats those floors as open ground, as the harness does).
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import struct
import sys
import time
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.gen3 import pathfind as pf          # noqa: E402
from harness.gen3 import tilemap as tm           # noqa: E402
from harness.gen3.profiles import profile_for    # noqa: E402

ROM_BASE = 0x08000000

# struct MapHeader (include/global.fieldmap.h)
HDR_LAYOUT, HDR_EVENTS, HDR_CONNECTIONS = 0x00, 0x04, 0x0C
# struct MapLayout: s32 width, s32 height, const u16 *border, const u16 *map, tilesets at 0x10/0x14
LAY_WIDTH, LAY_MAP = 0x00, 0x0C
# struct MapEvents: u8 objectEventCount, warpCount, coordEventCount, bgEventCount; then
# objectEvents, warps, coordEvents, bgEvents pointers
EV_COUNTS, EV_OBJECTS, EV_WARPS, EV_COORDS, EV_BGS = 0x00, 0x04, 0x08, 0x0C, 0x10
# struct ObjectEventTemplate, 0x18 bytes (offsets also in pathfind.TEMPLATE_*)
OBJ_SIZE = pf.TEMPLATE_SIZE
OBJ_SCRIPT = 0x10                 # const u8 *script
# struct CoordEvent: u16 x, y; u8 elevation; u16 trigger; u16 index; const u8 *script (0x10 bytes)
COORD_SIZE = 0x10
# struct WarpEvent: s16 x, y; u8 elevation, warpId, mapNum, mapGroup (8 bytes)
WARP_SIZE = tm.WARP_EVENT_SIZE
# struct BgEvent: u16 x, y; u8 elevation, kind; union (12 bytes)
BG_SIZE = tm.BG_EVENT_SIZE
# struct MapConnections: s32 count; const struct MapConnection *connections
# struct MapConnection: u8 direction; u32 offset (at 4); u8 mapGroup (8), mapNum (9); 12 bytes
CONN_SIZE = 12
CONNECTION_SIDES = {1: "down", 2: "up", 3: "left", 4: "right"}   # CONNECTION_SOUTH/NORTH/WEST/EAST
CONNECTION_FLAG = {"down": tm.CONNECTION_SOUTH, "up": tm.CONNECTION_NORTH,
                   "left": tm.CONNECTION_WEST, "right": tm.CONNECTION_EAST}
SIDE_WORD = {"up": "north", "down": "south", "left": "west", "right": "east"}

GFX_ITEM_BALL = 92               # OBJ_EVENT_GFX_ITEM_BALL (include/constants/event_objects.h)
SCR_SETORCOPYVAR = 0x1A          # data/script_cmd_table.inc: finditem is setorcopyvar VAR_0x8000, item; ...
VAR_0x8000 = 0x8000
BG_HIDDEN_ITEM = 7               # BG_EVENT_HIDDEN_ITEM (include/constants/event_bg.h)

WARP_ID_DYNAMIC = 0x7F           # include/constants/maps.h: back to the warp the player came in by
SEED = re.compile(r"^MAP_(PALLET_TOWN_PLAYERS_HOUSE_2F|\w+_HARBOR)$")
"""Where ``world_reach`` starts: the bedroom, and the harbors the Seagallop ferry (a script) lands at."""

LINK_GROUP = 0
"""Map group 0 holds the link rooms (Battle Colosseum, Trade Center, Record Corner, Union Room): a part
whose only warps lead there is reached only through a link-cable script and is counted apart."""

MIN_TILES = 4
"""A part with nothing in it (no warp, edge, bg event or object) and fewer tiles is decoration."""

WARP_CLASSES = frozenset({tm.DOOR, tm.STEP_WARP, tm.PRESS_WARP})
STAND = frozenset({tm.OPEN, tm.GRASS, tm.PRESS_WARP})
CLASS_ORDER = "bdcae"

EARLY = re.compile(r"^MAP_(PALLET_TOWN|VIRIDIAN_CITY|VIRIDIAN_FOREST|PEWTER_CITY|MT_MOON|CERULEAN_CITY"
                   r"|ROUTE(1|2|3|4|22|24|25))(_|$)")
"""Maps a model is likely to meet before the second badge (Misty's, in Cerulean City)."""

UNMODELLED = ("MB_ICE", "MB_CRACKED_ICE", "MB_CRACKED_FLOOR", "MB_SLIDE_EAST", "MB_SLIDE_WEST", "MB_SLIDE_NORTH",
              "MB_SLIDE_SOUTH", "MB_SPIN_RIGHT", "MB_SPIN_LEFT", "MB_SPIN_UP", "MB_SPIN_DOWN", "MB_STOP_SPINNING",
              "MB_EASTWARD_CURRENT", "MB_WESTWARD_CURRENT", "MB_NORTHWARD_CURRENT", "MB_SOUTHWARD_CURRENT",
              "MB_WATERFALL", "MB_CYCLING_ROAD_PULL_DOWN", "MB_CYCLING_ROAD_PULL_DOWN_GRASS", "MB_FALL_WARP",
              "MB_STRENGTH_BUTTON", "MB_MUDDY_SLOPE", "MB_BUMPY_SLOPE")


# --- ROM access ----------------------------------------------------------------------------------

class RomFile:
    """The ROM file as read-only bytes, with the Bridge reads the tilemap helpers call
    (``read8``, ``read32``, ``read_range``) for cartridge addresses, and the three identity calls."""

    def __init__(self, path: str | Path):
        self.data = Path(path).read_bytes()
        self._sha1 = hashlib.sha1(self.data).hexdigest()

    def game_code(self) -> str:
        return self.data[0xAC:0xB0].decode("ascii")

    def rom_revision(self) -> int:
        return self.data[0xBC]

    def rom_sha1(self) -> str:
        return self._sha1

    def read_range(self, address: int, length: int) -> bytes:
        off = address - ROM_BASE
        if off < 0 or off + length > len(self.data):
            raise ValueError(f"not a ROM address: {address:#x}")
        return self.data[off:off + length]

    def read8(self, address: int) -> int:
        return self.read_range(address, 1)[0]

    def read16(self, address: int) -> int:
        return struct.unpack("<H", self.read_range(address, 2))[0]

    def read32(self, address: int) -> int:
        return struct.unpack("<I", self.read_range(address, 4))[0]


class MapData:
    """One map's ROM data."""

    def __init__(self, rom: RomFile, profile, group: int, number: int):
        self.group, self.number = group, number
        self.constant = profile.map_constant(group, number)
        self.name = profile.map_name(group, number)
        groups = profile.symbol("gMapGroups")
        self.header = rom.read32(rom.read32(groups + 4 * group) + 4 * number)
        self.layout = rom.read32(self.header + HDR_LAYOUT)
        self.width, self.height = struct.unpack("<ii", rom.read_range(self.layout + LAY_WIDTH, 8))
        map_ptr = rom.read32(self.layout + LAY_MAP)
        raw = struct.unpack(f"<{self.width * self.height}H", rom.read_range(map_ptr, 2 * self.width * self.height))
        self.blocks = [list(raw[y * self.width:(y + 1) * self.width]) for y in range(self.height)]
        events = rom.read32(self.header + HDR_EVENTS)
        n_obj, n_warp, n_coord, n_bg = rom.read_range(events + EV_COUNTS, 4)
        self.objects = []
        if n_obj:
            data = rom.read_range(rom.read32(events + EV_OBJECTS), n_obj * OBJ_SIZE)
            for i in range(n_obj):
                b = i * OBJ_SIZE
                kind = data[b + pf.TEMPLATE_KIND]
                if kind != 0:
                    continue                   # a clone of a connected map's object
                x, y = struct.unpack_from("<hh", data, b + pf.TEMPLATE_X)
                gfx = data[b + pf.TEMPLATE_GRAPHICS_ID]
                script = struct.unpack_from("<I", data, b + OBJ_SCRIPT)[0]
                self.objects.append({
                    "local_id": data[b + pf.TEMPLATE_LOCAL_ID], "gfx": gfx, "x": x, "y": y,
                    "elevation": data[b + pf.TEMPLATE_ELEVATION] & 0x0F,
                    "movement": data[b + pf.TEMPLATE_MOVEMENT_TYPE],
                    "flag": _flag_name(profile, struct.unpack_from("<H", data, b + pf.TEMPLATE_FLAG)[0]),
                    "word": _gfx_word(profile, gfx),
                    "item": _item_of(rom, profile, script) if gfx == GFX_ITEM_BALL else None,
                })
        self.warps = []
        if n_warp:
            data = rom.read_range(rom.read32(events + EV_WARPS), n_warp * WARP_SIZE)
            for i in range(n_warp):
                x, y, elev, wid, num, grp = struct.unpack_from("<hhBBBB", data, i * WARP_SIZE)
                self.warps.append({"x": x, "y": y, "elevation": elev, "to": profile.map_constant(grp, num)
                                   or f"{grp}.{num}", "to_key": (grp, num), "warp_id": wid})
        self.coords = []
        if n_coord:
            data = rom.read_range(rom.read32(events + EV_COORDS), n_coord * COORD_SIZE)
            for i in range(n_coord):
                x, y = struct.unpack_from("<HH", data, i * COORD_SIZE)
                self.coords.append((x, y))
        self.bgs = []
        if n_bg:
            data = rom.read_range(rom.read32(events + EV_BGS), n_bg * BG_SIZE)
            for i in range(n_bg):
                x, y, elev, kind = struct.unpack_from("<HHBB", data, i * BG_SIZE)
                self.bgs.append({"x": x, "y": y, "elevation": elev, "kind": kind})
        self.connections = []
        conns = rom.read32(self.header + HDR_CONNECTIONS)
        if conns:
            count, ptr = struct.unpack("<iI", rom.read_range(conns, 8))
            for i in range(count):
                d, offset, grp, num = struct.unpack_from("<B3xiBB", rom.read_range(ptr + i * CONN_SIZE, 10))
                if d in CONNECTION_SIDES:
                    self.connections.append({"side": CONNECTION_SIDES[d], "offset": offset,
                                             "group": grp, "number": num,
                                             "to": profile.map_constant(grp, num) or f"{grp}.{num}"})
        self.connection_flags = 0
        for c in self.connections:
            self.connection_flags |= CONNECTION_FLAG[c["side"]]

    def sign_events(self) -> dict:
        """As ``tilemap.sign_events``: (x, y) -> [(elevation, kind)] for bg events read with A."""
        out: dict = {}
        for b in self.bgs:
            if b["kind"] in tm.BG_KIND_SIDES:
                out.setdefault((b["x"], b["y"]), []).append((b["elevation"], b["kind"]))
        return out


_FLAG_NAMES: dict = {}


def _flag_name(profile, flag: int) -> str | None:
    """The pret name of an object's hiding flag (None for 0: always there)."""
    if not flag:
        return None
    if not _FLAG_NAMES:
        for name, value in profile.flags.items():
            _FLAG_NAMES.setdefault(value, name)
    return _FLAG_NAMES.get(flag, f"flag {flag:#x}")


def _gfx_word(profile, gfx: int) -> str:
    tables = tm._field_tables(profile)
    if gfx >= tables.OBJECT_GFX_VARS:
        return "someone (graphics from a var)"
    return tables.OBJECT_GFX.get(gfx, ("", "someone", "person"))[1]


def _item_of(rom: RomFile, profile, script: int) -> str | None:
    """The item of an item ball's script (``finditem``: ``setorcopyvar VAR_0x8000, item`` first)."""
    try:
        op, var, value = struct.unpack("<BHH", rom.read_range(script, 5))
    except (ValueError, struct.error):
        return None
    if op == SCR_SETORCOPYVAR and var == VAR_0x8000:
        return profile.item_name(value)
    return None


def rom_grid(rom: RomFile, profile, m: MapData, surfing: bool = False) -> tm.FieldGrid:
    """A ``tilemap.FieldGrid`` over the whole map from ROM data: the same attributes the constructor
    sets from RAM (``VMap`` sizes are width + 15 and height + 14, map tiles at +7; the warps from
    ``tilemap._warps`` on the ROM header; the metatile attributes from ``tilemap._attributes``)."""
    g = tm.FieldGrid.__new__(tm.FieldGrid)
    g.mb = tm._behaviors(tm._field_tables(profile))
    g.xs, g.ys = m.width + 15, m.height + 14
    g.layout = m.layout
    g.attrs = tm._attributes(rom, m.layout)
    g.connections = m.connection_flags
    g.camera_x = g.camera_y = 0
    g.group, g.number = m.group, m.number
    g.surfing = surfing
    g.objects, g.me = b"", 0
    g.player_elevation, g.player, g.facing = 0, (0, 0), "down"
    g.warps = tm._warps(rom, m.header)
    g.left, g.top, g.width, g.height = 0, 0, m.width, m.height
    g.blocks = [list(row) for row in m.blocks]
    return g


def terrain_of(rom, profile, m: MapData, surfing=False, bodies=()) -> pf.GridTerrain:
    return pf.GridTerrain(rom_grid(rom, profile, m, surfing), m.width, m.height, tuple(bodies), m.sign_events())


def still_bodies(m: MapData) -> list[tuple[dict, pf.Body]]:
    """The object templates that never leave their tile (not ``pathfind.MOVING_TYPES``), as bodies."""
    out = []
    for o in m.objects:
        if o["movement"] in pf.MOVING_TYPES:
            continue
        out.append((o, pf.Body((o["x"], o["y"]), (o["x"], o["y"]), o["elevation"])))
    return out


# --- The graph ------------------------------------------------------------------------------------

def _blocked(bodies_by_tile, tile, e) -> bool:
    levels = bodies_by_tile.get(tile)
    return levels is not None and (e == 0 or any(v == 0 or v == e for v in levels))


def build_graph(t: pf.Terrain) -> dict:
    """state -> list of next states, over every state (x, y, level) reachable from the seeds: each
    tile a step may end on or that is a warp, at its own level (a level-15 tile only through a step,
    or at level 0 when it holds a warp: the player arrives there)."""
    bodies: dict = {}
    for b in t.bodies:
        for tile in {b.current, b.previous}:
            bodies.setdefault(tile, []).append(b.elevation)
    seeds = []
    for y in range(t.height):
        for x in range(t.width):
            e = t.elevation(x, y)
            if e == 15:
                if (x, y) in t.grid.warps:
                    seeds.append((x, y, 0))
                continue
            cls = t.tile(x, y, e)[0]
            if (cls in STAND or cls in WARP_CLASSES) and not _blocked(bodies, (x, y), e):
                seeds.append((x, y, e))
    graph: dict = {}
    queue = deque(seeds)
    seen = set(seeds)
    while queue:
        state = queue.popleft()
        x, y, e = state
        out = []
        for new, entered in pf._steps_out(t, state):
            if not any(_blocked(bodies, tile, e) for tile in pf.step_tiles(entered)):
                out.append(new)
        here_cls, here_press = t.tile(x, y, e)
        for d in pf.ORDER:                      # into a door (up) or onto stairs: as ``_search``
            if here_cls == tm.PRESS_WARP and here_press == d:
                continue
            dx, dy = tm.DIRECTIONS[d]
            n = (x + dx, y + dy)
            if not t.inside(*n):
                continue
            cls = t.tile(n[0], n[1], e)[0]
            if (cls == tm.STEP_WARP or (cls == tm.DOOR and d == "up")) and not t.closed((x, y), d) \
                    and not _blocked(bodies, n, e):
                out.append((n[0], n[1], pf.next_elevation(t, n, e)))
        graph[state] = out
        for s in out:
            if s not in seen:
                seen.add(s)
                queue.append(s)
    return graph


def scc(graph: dict) -> dict:
    """Tarjan's strongly connected components, iterative: state -> component index."""
    index, low, comp = {}, {}, {}
    stack, on = [], set()
    counter = 0
    n_comp = 0
    for root in graph:
        if root in index:
            continue
        work = [(root, iter(graph[root]))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on.add(root)
        while work:
            v, it = work[-1]
            advanced = False
            for w in it:
                if w not in graph:
                    continue
                if w not in index:
                    index[w] = low[w] = counter
                    counter += 1
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(graph[w])))
                    advanced = True
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                u = work[-1][0]
                low[u] = min(low[u], low[v])
            if low[v] == index[v]:
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp[w] = n_comp
                    if w == v:
                        break
                n_comp += 1
    return comp


def reach(graph: dict, starts) -> set:
    seen = set(s for s in starts if s in graph)
    queue = deque(seen)
    while queue:
        for n in graph[queue.popleft()]:
            if n not in seen and n in graph:
                seen.add(n)
                queue.append(n)
    return seen


def tiles_of(states) -> set:
    return {(x, y) for x, y, _ in states}


# --- Per map ------------------------------------------------------------------------------------------

def edge_exits(rom, profile, m: MapData, t: pf.GridTerrain, grids: dict, maps: dict, surf: bool = False) -> dict:
    """(x, y, level) -> [(side, next map, its key, x, y there)] for each state on the map's rim from which a
    step crosses a connected edge onto a tile of the next map that a step may end on (or a ledge facing the
    step). ``surf``: ``t`` is the surf terrain and the next map is judged surfing too (water routes)."""
    out: dict = {}
    for c in m.connections:
        side = c["side"]
        other = maps.get((c["group"], c["number"]))
        if other is None:
            continue
        okey = (c["group"], c["number"], "surf") if surf else (c["group"], c["number"])
        if okey not in grids:
            grids[okey] = terrain_of(rom, profile, other, surfing=surf)
        og = grids[okey]
        if side in ("up", "down"):
            y = 0 if side == "up" else m.height - 1
            oy = other.height - 1 if side == "up" else 0
            cells = [((x, y), (x - c["offset"], oy)) for x in range(m.width)]
        else:
            x = 0 if side == "left" else m.width - 1
            ox = other.width - 1 if side == "left" else 0
            cells = [((x, y), (ox, y - c["offset"])) for y in range(m.height)]
        for (x, y), (nx, ny) in cells:
            if not og.inside(nx, ny):
                continue
            e = t.elevation(x, y)
            levels = [e] if e != 15 else [0, 3, 4]
            for lv in levels:
                cls, press = t.tile(x, y, lv)
                if cls not in STAND or (cls == tm.PRESS_WARP and press == side) or t.closed((x, y), side):
                    continue
                ocls = og.tile(nx, ny, lv)[0]
                if ocls in STAND or ocls in WARP_CLASSES or tm.LEDGE.get(side) == ocls:
                    lx, ly = nx, ny
                    if tm.LEDGE.get(side) == ocls:          # the step jumps the ledge: lands one further
                        dx, dy = tm.DIRECTIONS[side]
                        lx, ly = nx + dx, ny + dy
                    out.setdefault((x, y, lv), []).append((side, c["to"], (c["group"], c["number"]), lx, ly))
    return out


def bbox(tiles) -> list[int]:
    xs = [x for x, _ in tiles]
    ys = [y for _, y in tiles]
    return [min(xs), min(ys), max(xs), max(ys)]


def _ranges(values) -> str:
    values = sorted(set(values))
    out, start, prev = [], None, None
    for v in values:
        if start is None:
            start = prev = v
        elif v == prev + 1:
            prev = v
        else:
            out.append(f"{start}" if start == prev else f"{start}-{prev}")
            start = prev = v
    if start is not None:
        out.append(f"{start}" if start == prev else f"{start}-{prev}")
    return ",".join(out)


def parts_of(rom, profile, m: MapData, grids: dict, maps: dict) -> dict:
    """The map's parts (strongly connected components of ``O``) with what is in them and how far each
    reaches in the three graphs; ``finish`` makes the map's result once ``world_reach`` is known."""
    t_plain = grids.setdefault((m.group, m.number), terrain_of(rom, profile, m))
    stills = still_bodies(m)
    t_obj = terrain_of(rom, profile, m, bodies=[b for _, b in stills])
    t_surf = terrain_of(rom, profile, m, surfing=True)
    g_obj = build_graph(t_obj)
    g_plain = build_graph(t_plain)
    g_surf = build_graph(t_surf)
    comp = scc(g_obj)
    parts: dict[int, set] = {}
    for s, c in comp.items():
        parts.setdefault(c, set()).add(s)
    edges = edge_exits(rom, profile, m, t_plain, grids, maps)

    # Warp tiles left alone in a component (nobody can step back onto them) join the part they lead into.
    warp_xy = {(w["x"], w["y"]) for w in m.warps}
    for c, states in list(parts.items()):
        if len(states) == 1:
            (s,) = states
            if (s[0], s[1]) in warp_xy and g_obj[s]:
                target = comp[g_obj[s][0]]
                if target != c:
                    parts[target] |= states
                    del parts[c]
                    comp[s] = target

    info = []
    for c, states in parts.items():
        tiles = tiles_of(states)
        near = tiles | {(x + dx, y + dy) for x, y in tiles for dx, dy in tm.DIRECTIONS.values()}
        warps = [w for w in m.warps if (w["x"], w["y"]) in tiles]
        exits = sorted({(side, to) for s in states for side, to, *_ in edges.get(s, [])})
        edge_targets = sorted({e for s in states for e in edges.get(s, [])})
        edge_tiles = {}
        for s in states:
            for side, to, *_ in edges.get(s, []):
                edge_tiles.setdefault((side, to), []).append(s[0] if side in ("up", "down") else s[1])
        objects = [o for o in m.objects if (o["x"], o["y"]) in near]
        bgs = [b for b in m.bgs if (b["x"], b["y"]) in near]
        coords = [xy for xy in m.coords if xy in tiles]
        info.append({"comp": c, "states": states, "tiles": tiles, "warps": warps, "edges": exits,
                     "edge_tiles": edge_tiles, "edge_targets": edge_targets, "objects": objects, "bgs": bgs, "coords": coords,
                     "exits": bool(warps or exits)})

    # Reach from each part in the three graphs.
    for p in info:
        p["reach_o"] = reach(g_obj, p["states"])
        start_plain = [s for s in p["states"] if s in g_plain]
        p["reach_t"] = reach(g_plain, start_plain)
        p["reach_s"] = reach(g_surf, [s for s in p["states"] if s in g_surf])
        p["reach_t_tiles"] = tiles_of(p["reach_t"])
        p["reach_s_tiles"] = tiles_of(p["reach_s"])
        p["reach_any_tiles"] = tiles_of(p["reach_o"]) | p["reach_t_tiles"] | p["reach_s_tiles"]
    edges_surf = edge_exits(rom, profile, m, t_surf, grids, maps, surf=True)
    for p in info:
        p["edge_targets_any"] = sorted({e for s in p["reach_o"] | p["reach_t"] for e in edges.get(s, [])}
                                       | {e for s in p["reach_s"] for e in edges_surf.get(s, [])})
    return {"m": m, "info": info, "t_plain": t_plain, "stills": stills, "g_plain": g_plain, "edges": edges,
            "g_surf": g_surf, "edges_surf": edges_surf, "comp_surf": scc(g_surf)}


def world_reach(ctxs: dict, maps: dict) -> set:
    """The parts (map key, index in ``info``) the player can ever stand in: from the bedroom and the
    Sevii harbors (the ferry is a script, not a warp), over in-map ways of any layer (walk, past objects,
    Surf), warps (``WARP_ID_DYNAMIC`` returns to any part with a warp into the map) and map edges."""
    where: dict = {}
    for key, ctx in ctxs.items():
        index: dict = {}
        for i, p in enumerate(ctx["info"]):
            for t in p["tiles"]:
                index.setdefault(t, []).append(i)
        where[key] = index
    into: dict = {}                                        # map key -> parts with a warp into it
    for key, ctx in ctxs.items():
        for i, p in enumerate(ctx["info"]):
            for w in p["warps"]:
                into.setdefault(w["to_key"], []).append((key, i))

    def arrive(to_key, x, y):
        """The nodes a step across an edge onto (x, y) of map ``to_key`` leads to: the parts holding the
        tile, or, on water, a ("water", map, x, y) node."""
        if to_key not in where:
            return []
        found = [(to_key, j) for j in where[to_key].get((x, y), [])]
        if found:
            return found
        # Water, or a tile an object of ``O`` stands on (a hidden cutscene person on a door): the region of
        # the surf graph (no objects) it lies in.
        comp = ctxs[to_key]["comp_surf"]
        return [("water", to_key, comp[s]) for s in ctxs[to_key]["g_surf"] if s[:2] == (x, y)]

    def nexts(node):
        if node[0] == "water":
            _, key, c = node
            ctx = ctxs[key]
            starts = [s for s, k in ctx["comp_surf"].items() if k == c]
            got = reach(ctx["g_surf"], starts)
            tiles = tiles_of(got)
            for j, q in enumerate(ctx["info"]):
                if q["tiles"] & tiles:
                    yield (key, j)
            for s in got:
                for (_side, _to, to_key, nx, ny) in ctx["edges_surf"].get(s, []):
                    yield from arrive(to_key, nx, ny)
            for w in ctx["m"].warps:
                if (w["x"], w["y"]) not in tiles or w["warp_id"] == WARP_ID_DYNAMIC or w["to_key"] not in ctxs:
                    continue
                if w["warp_id"] < len(maps[w["to_key"]].warps):
                    d = maps[w["to_key"]].warps[w["warp_id"]]
                    yield from arrive(w["to_key"], d["x"], d["y"])
            return
        key, i = node
        ctx = ctxs[key]
        p = ctx["info"][i]
        for j, q in enumerate(ctx["info"]):
            if j != i and q["tiles"] & p["reach_any_tiles"]:
                yield (key, j)
        for w in ctx["m"].warps:
            if (w["x"], w["y"]) not in p["reach_any_tiles"]:
                continue
            dest = w["to_key"]
            if w["warp_id"] == WARP_ID_DYNAMIC:      # MAP_DYNAMIC too (elevators): back where one came from
                yield from into.get(key, [])
                continue
            if dest not in ctxs:
                continue
            dm = maps[dest]
            if w["warp_id"] < len(dm.warps):
                d = dm.warps[w["warp_id"]]
                yield from arrive(dest, d["x"], d["y"])
        for (_side, _to, to_key, nx, ny) in p["edge_targets_any"]:
            yield from arrive(to_key, nx, ny)

    seeds = [(key, i) for key, ctx in ctxs.items() if ctx["m"].constant and SEED.match(ctx["m"].constant)
             for i in range(len(ctx["info"]))]
    seen = set(seeds)
    queue = deque(seeds)
    while queue:
        for n in nexts(queue.popleft()):
            if n not in seen:
                seen.add(n)
                queue.append(n)
    return seen


def finish(rom, profile, ctx: dict, key, reachable: set, maps: dict) -> dict:
    """The map's listed parts (reachable, not decoration, not link rooms) and the links between them."""
    m, info, t_plain, stills, g_plain, edges = (ctx[k] for k in ("m", "info", "t_plain", "stills", "g_plain", "edges"))
    kept, closed, link_parts, decoration = [], [], [], 0
    for i, p in enumerate(info):
        others = [q for q in info if q is not p]
        mine = [id(o) for o in p["objects"]] + [id(b) for b in p["bgs"]]
        shared = {id(o) for q in others for o in q["objects"]} | {id(b) for q in others for b in q["bgs"]}
        # Decoration: small, no warp or edge, and nothing beside it that is not also beside another part
        # (the tile behind an item ball or a receptionist).
        if len(p["tiles"]) < MIN_TILES and not p["exits"] and all(k in shared for k in mine):
            decoration += 1
        elif p["warps"] and not p["edges"] and all(w["to_key"][0] == LINK_GROUP for w in p["warps"]):
            link_parts.append(p)
        elif (key, i) in reachable:
            kept.append(p)
        else:
            closed.append(p)
    kept.sort(key=lambda p: (bbox(p["tiles"])[1], bbox(p["tiles"])[0]))
    closed.sort(key=lambda p: (bbox(p["tiles"])[1], bbox(p["tiles"])[0]))

    # How each part gets to each other part, by direction: walking ("walk", in O), only with the objects
    # removed ("d", in T), only with surfing ("c", in S), or not in this map (None).
    def direction(a, b) -> str | None:
        if b["states"] & a["reach_o"]:
            return "walk"
        if b["tiles"] & a["reach_t_tiles"]:
            return "d"
        if b["tiles"] & a["reach_s_tiles"]:
            return "c"
        return None

    pairs = []
    for i in range(len(kept)):
        for j in range(i + 1, len(kept)):
            a, b = kept[i], kept[j]
            ab, ba = direction(a, b), direction(b, a)
            within = _warps_within(m, maps, a, b)
            if ab is None and ba is None:
                letters = {"a" if a["exits"] and b["exits"] else "e"}
            elif ab is None or ba is None:
                letters = {"b"} | ({ab or ba} - {"walk"})
            else:
                letters = {ab, ba} - {"walk"}
            objects = {}
            for (src, dst, way, name) in ((a, b, ab, f"{i + 1} to {j + 1}"), (b, a, ba, f"{j + 1} to {i + 1}")):
                if way == "d":
                    objects[name] = _blockers(t_plain, stills, src, dst)
            pairs.append({"a": i, "b": j, "letters": sorted(letters, key=CLASS_ORDER.index), "within": within,
                          "ways": {f"{i + 1} to {j + 1}": ab, f"{j + 1} to {i + 1}": ba}, "objects": objects})
    parent = list(range(len(kept)))

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    def cost(link):
        return (max(CLASS_ORDER.index(c) for c in link["letters"]), len(link["letters"]),
                sum(len(v) for v in link["objects"].values()), link["a"], link["b"])

    spanning = []
    for link in sorted(pairs, key=cost):
        ra, rb = find(link["a"]), find(link["b"])
        if ra != rb:
            parent[ra] = rb
            spanning.append(link)

    def part_json(p, k):
        return {
            "part": k + 1,
            "tiles": len(p["tiles"]),
            "bbox": bbox(p["tiles"]),
            "warps": [{"at": [w["x"], w["y"]], "to": w["to"]} for w in p["warps"]],
            "edges": [{"side": SIDE_WORD[side], "to": to,
                       "along": _ranges(p["edge_tiles"][(side, to)])} for side, to in p["edges"]],
            "objects": [{"at": [o["x"], o["y"]], "what": o["word"] + (f" ({o['item']})" if o["item"] else ""),
                         "still": o["movement"] not in pf.MOVING_TYPES, "flag": o["flag"]} for o in p["objects"]],
            "signs": [[b["x"], b["y"]] for b in p["bgs"] if b["kind"] in tm.BG_KIND_SIDES],
            "hidden_items": [[b["x"], b["y"]] for b in p["bgs"] if b["kind"] == BG_HIDDEN_ITEM],
            "script_tiles": len(p["coords"]),
            "levels": sorted({e for _, _, e in p["states"]}),
        }

    unmod = _unmodelled(t_plain)
    return {
        "group": m.group, "number": m.number, "constant": m.constant, "name": m.name,
        "size": [m.width, m.height], "early": bool(m.constant and EARLY.match(m.constant)),
        "parts": [part_json(p, k) for k, p in enumerate(kept)],
        "links": [{"parts": [l["a"] + 1, l["b"] + 1], "classes": l["letters"], "ways": l["ways"],
                   **({"warps_within_map": l["within"]} if l["within"] else {}),
                   **({"objects": l["objects"]} if l["objects"] else {})} for l in spanning],
        "classes": sorted({c for l in spanning for c in l["letters"]}, key=CLASS_ORDER.index),
        "closed_parts": [{"tiles": len(p["tiles"]), "bbox": bbox(p["tiles"]),
                          "objects": [o["word"] for o in p["objects"]]} for p in closed],
        "decoration_parts": decoration,
        "link_room_parts": [{"tiles": len(p["tiles"]), "bbox": bbox(p["tiles"]),
                             "warps": [w["to"] for w in p["warps"]]} for p in link_parts],
        "terrain_parts": _terrain_count(g_plain, t_plain, m, edges),
        "unmodelled_floors": unmod,
        "_parts_internal": kept,
    }


def _warps_within(m: MapData, maps: dict, a, b) -> list[str]:
    """Warps of this map that land in this same map, from one part to the other (teleport pads)."""
    out = []
    for src, dst in ((a, b), (b, a)):
        for w in src["warps"]:
            if w["to_key"] != (m.group, m.number) or w["warp_id"] >= len(m.warps):
                continue
            d = m.warps[w["warp_id"]]
            if (d["x"], d["y"]) in dst["tiles"]:
                out.append(f"({w['x']},{w['y']}) to ({d['x']},{d['y']})")
    return out


def _blockers(t_plain, stills, a, b) -> list[str]:
    """The still objects that block the way from part ``a`` to part ``b``: each one whose removal alone (all the
    others kept) lets one part reach the other; when no single one does, a smallest set found by
    removing them one by one until the way opens and then putting back each one not needed."""
    def opens(removed: set) -> bool:
        bodies = tuple(body for j, (_, body) in enumerate(stills) if j not in removed)
        t = pf.GridTerrain(t_plain.grid, t_plain.width, t_plain.height, bodies, t_plain.bgs)
        g = build_graph(t)
        return bool(b["tiles"] & tiles_of(reach(g, [s for s in a["states"] if s in g])))

    def word(o) -> str:
        hidden = f", hidden while {o['flag']} is set" if o["flag"] else ""
        return f"{o['word']}{' (' + o['item'] + ')' if o['item'] else ''} at ({o['x']},{o['y']}){hidden}"

    single = [k for k in range(len(stills)) if opens({k})]
    if single:
        return [word(stills[k][0]) for k in single]
    removed: set = set()
    for k in range(len(stills)):
        removed.add(k)
        if opens(removed):
            break
    for k in sorted(removed):
        if opens(removed - {k}):
            removed.discard(k)
    return [word(stills[k][0]) + " (together)" for k in sorted(removed)]


def _terrain_count(g_plain, t_plain, m, edges) -> int:
    """How many parts with a warp or an edge the terrain alone (no objects) has."""
    comp = scc(g_plain)
    warp_xy = {(w["x"], w["y"]) for w in m.warps}
    groups: dict = {}
    for s, c in comp.items():
        groups.setdefault(c, set()).add(s)
    n = 0
    for c, states in groups.items():
        if len(states) == 1 and next(iter(states))[:2] in warp_xy:
            continue                               # a lone warp tile belongs to the part it opens on
        if any(s[:2] in warp_xy or s in edges for s in states):
            n += 1
    return n


def _unmodelled(t: pf.GridTerrain) -> list[str]:
    from harness.gen3.profiles.firered_us_v10_data import field as tables
    names = {v: k for k, v in tables.METATILE_BEHAVIORS.items() if k in UNMODELLED}
    found = set()
    for y in range(t.height):
        for x in range(t.width):
            b = t.grid.behavior(x, y)
            if b in names:
                found.add(names[b])
    return sorted(found)


PER_MAP = 3
"""The live check compares at most this many saves per map."""


# --- Live check ---------------------------------------------------------------------------------------

def live_check(rom_path, profile_rom, maps, grids, results, patterns) -> list[dict]:
    """Load saves, compare the ROM-built grid and reach with the live map and the live planner."""
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.mode import read_mode
    bridge = MgbaBridge(rom_path)
    profile = profile_for(bridge)
    files = []
    for pattern in patterns:
        files.extend(f for f in sorted(glob.glob(pattern, recursive=True)) if f not in files)
    out, per_map = [], {}
    for path in files:
        try:
            bridge.load_state(Path(path))
        except Exception as exc:          # noqa: BLE001 - a save of another ROM or version
            out.append({"state": path, "error": str(exc)})
            continue
        try:
            ms = read_mode(bridge, profile)
        except Exception:                 # noqa: BLE001
            ms = None
        if ms is not None and (ms.mode != "overworld"):
            continue
        live = pf.read_terrain(bridge, profile)
        key = live.map_id
        if key not in maps or per_map.get(key, 0) >= PER_MAP:
            continue
        per_map[key] = per_map.get(key, 0) + 1
        m = maps[key]
        rom_t = grids.get(key) or terrain_of(rom, profile, m)
        diff = [(x, y) for y in range(m.height) for x in range(m.width)
                if live.grid.block(x, y) != m.blocks[y][x]]
        start = (live.player[0], live.player[1], live.player_elevation)
        bodies = live.bodies
        live.bodies = ()
        live_tiles = {(x, y) for x, y, _ in pf.distances(live, live.player, live.player_elevation)}
        rom_graph = build_graph(rom_t)
        rom_tiles = tiles_of(reach(rom_graph, [start])) if start in rom_graph else set()
        # The live walks also enter warp tiles only as the last press, so compare standable tiles only.
        rom_stand = {xy for xy in rom_tiles if rom_t.tile(xy[0], xy[1], rom_t.elevation(*xy)
                                                           if rom_t.elevation(*xy) != 15 else start[2])[0] in STAND}
        live_stand = {xy for xy in live_tiles}
        # plan() on a sample of tiles: found exactly for the tiles reached
        sample = sorted((rom_stand | live_stand))[::max(1, len(rom_stand | live_stand) // 25)]
        plan_bad = []
        for xy in sample:
            if pf.target_kind(live, xy, live.player_elevation) != "arrive":
                continue
            found = pf.plan(live, live.player, live.player_elevation, xy) is not None
            if found != (xy in live_tiles):
                plan_bad.append(xy)
        r = results.get(key)
        part = None
        part_checks = []
        if r is not None:
            for k, p in enumerate(r["_parts_internal"]):
                if live.player in p["tiles"]:
                    part = k + 1
            # From one standable tile of every part: the live planner's reach (people removed) against this
            # scan's terrain reach (its own graph), and plan() into every other part found exactly when the
            # scan says so.
            for k, p in enumerate(r["_parts_internal"]):
                st = next((s for s in sorted(p["states"]) if s in rom_graph
                           and rom_t.tile(*s)[0] in (tm.OPEN, tm.GRASS)), None)
                if st is None:
                    continue
                live_from = {(x, y) for x, y, _ in pf.distances(live, st[:2], st[2])}
                rom_from = {s[:2] for s in reach(rom_graph, [st]) if rom_t.tile(*s)[0] in STAND}
                cross_bad, cross_n = [], 0
                for j, q in enumerate(r["_parts_internal"]):
                    if j == k:
                        continue
                    goal = next((s[:2] for s in sorted(q["states"]) if rom_t.tile(*s)[0] in (tm.OPEN, tm.GRASS)), None)
                    if goal is None or pf.target_kind(live, goal, st[2]) != "arrive":
                        continue
                    cross_n += 1
                    found = pf.plan(live, st[:2], st[2], goal) is not None
                    if found != (goal in p["reach_t_tiles"]):
                        cross_bad.append([j + 1, list(goal)])
                part_checks.append({"part": k + 1, "from": list(st[:2]), "agree": live_from == rom_from,
                                    "reach": len(live_from), "plans_into_other_parts": cross_n,
                                    "plans_wrong": cross_bad})
        live.bodies = bodies
        out.append({
            "state": path, "map": m.constant, "player": list(live.player), "level": live.player_elevation,
            "changed_blocks": len(diff), "changed_sample": [list(d) for d in diff[:6]],
            "live_reach": len(live_tiles), "rom_reach": len(rom_stand),
            "only_live": sorted(live_stand - rom_stand)[:8], "only_rom": sorted(rom_stand - live_stand)[:8],
            "agree": live_stand == rom_stand, "plan_checked": len(sample), "plan_disagrees": plan_bad,
            "player_part": part, "multi_part_map": r is not None and len(r["parts"]) > 1,
            "part_checks": part_checks,
        })
    return out


# --- Output -------------------------------------------------------------------------------------------

CLASS_WORDS = {
    "a": "separate in this map (joined only through other maps: warps or edges)",
    "b": "one-way only (ledges)",
    "c": "joined only by water (needs Surf)",
    "d": "joined only through tiles an object blocks (Cut tree, rock, boulder, item ball, still person)",
    "e": "other (a part with no warp or edge that nothing in this map reaches)",
}


def _part_cell(p) -> str:
    bits = []
    for w in p["warps"]:
        bits.append(f"warp ({w['at'][0]},{w['at'][1]})→{w['to'].removeprefix('MAP_')}")
    for e in p["edges"]:
        bits.append(f"{e['side']} edge {e['along']}→{e['to'].removeprefix('MAP_')}")
    for o in p["objects"]:
        bits.append(f"{o['what']} ({o['at'][0]},{o['at'][1]})")
    if p["signs"]:
        bits.append("signs " + " ".join(f"({x},{y})" for x, y in p["signs"]))
    if p["hidden_items"]:
        bits.append(f"{len(p['hidden_items'])} hidden item(s)")
    if p["script_tiles"]:
        bits.append(f"{p['script_tiles']} script tile(s)")
    b = p["bbox"]
    return f"**{p['part']}**: {p['tiles']} tiles, x{b[0]}-{b[2]} y{b[1]}-{b[3]}; " + ("; ".join(bits) or "nothing")


WAY_WORDS = {"walk": "walk", "d": "only past the objects", "c": "only by Surf", None: "no way in this map"}


def _link_cell(l) -> str:
    s = f"{l['parts'][0]}–{l['parts'][1]}: **{','.join(l['classes'])}**"
    ways = [f"{k}: {WAY_WORDS[v]}" + (f" ({', '.join(l.get('objects', {}).get(k, []))})" if v == "d" else "")
            for k, v in l["ways"].items()]
    s += " (" + "; ".join(ways) + ")"
    if l.get("warps_within_map"):
        s += "; a warp of this map: " + ", ".join(l["warps_within_map"])
    return s


def write_md(path: Path, multi: list[dict], every: list[dict], checks: list[dict], runtime: float, args) -> None:
    lines = ["# FireRed maps made of several parts", "",
             f"Made by `tools/scan_map_parts.py` on {time.strftime('%Y-%m-%d')} from the ROM (FireRed US v1.0, "
             f"BPRE rev 0) with the harness planner's step rules; {len(every)} maps scanned in {runtime:.1f} s. "
             "The raw result is `docs/map_parts_firered.json`. The script's docstring gives the method; in short:",
             "",
             "- A **part** is a set of tiles every one of which can be walked to from every other inside this map "
             "(strongly connected, over (x, y, level) as the planner moves: ledges one way, water closed, doors "
             "and stairs as ends), with every object that never leaves its tile standing on its template tile "
             "(item balls, Cut trees, rocks, boulders, fossils, people who only turn), whatever its flag.",
             "- Listed: parts the player can ever stand in, found over the whole game from the bedroom and the "
             "Sevii harbors through in-map ways of any kind (walk, past objects, Surf), warps and map edges. "
             "Parts nobody can enter (behind counters, fenced gardens, strips along a map edge whose neighbour "
             f"strip is closed too) are left out and counted in the JSON (`closed_parts`). A part under {MIN_TILES} tiles with no warp or edge, whose objects and bg events are "
             "all also beside another part (the tile behind an item ball or a receptionist), is dropped as "
             "decoration (`decoration_parts`). A part whose only warps lead to the link rooms (map group 0: "
             "Union Room, Trade Center...) is reached only through a link-cable script and is counted apart "
             "(`link_room_parts`): this takes the Union Room and Trade Center doors out of every Pokémon Center 2F.",
             "- A link between two parts is judged each way: walk, only past objects, only by Surf, or no way "
             "in this map. Its classes: " + "; ".join(f"**{k}** {v}" for k, v in CLASS_WORDS.items())
             + ". A one-way link adds what its open direction needs (b,d: out by a ledge, in only past a Cut "
             "tree). The links shown are a spanning forest built from the cheapest up (b, d, c, a, e), so n "
             "parts have n − 1 links.",
             "- *T parts* is how many parts with a warp or an edge crossed on foot the terrain alone has (no "
             "objects, no Surf; every such part counted, reachable or not): with a T count of 1 the listed parts "
             "differ only by objects; 0 on a water route whose edges are all crossed by Surf.",
             "- Not in the ROM data: metatiles a script sets (gym doors, the Cerulean house wall), flags (a fossil "
             "or Rocket may be gone; a hidden person counted as present), scripted stops (coord events: listed as "
             "script tiles), spinning, ice, sliding and current floors (the harness treats them as open ground; "
             "see `unmodelled_floors`), bike slopes, Strength.",
             ""]
    counts = {k: 0 for k in CLASS_ORDER}
    for r in multi:
        for c in r["classes"]:
            counts[c] += 1
    terrain_multi = [r for r in multi if r["terrain_parts"] >= 2]
    lines += ["## Summary", "",
              f"- Maps scanned: {len(every)}. Maps with 2 or more listed parts: {len(multi)} "
              f"({sum(1 for r in multi if r['early'])} of them likely before the second badge). "
              f"With 2+ parts on terrain alone: {len(terrain_multi)}.",
              "- Maps with at least one link of each class: " + ", ".join(f"{k} {counts[k]}" for k in CLASS_ORDER) + ".",
              f"- Maps whose listed parts are all joined one way only (b alone): "
              f"{sum(1 for r in multi if r['classes'] == ['b'])}; split only by objects (d alone): "
              f"{sum(1 for r in multi if r['classes'] == ['d'])}; with a part reached only through other maps (a): "
              f"{counts['a']}.",
              f"- Runtime: {runtime:.1f} s for the scan" + (f", plus the live check of {len(checks)} saves." if checks else "."),
              ""]
    early = [r for r in multi if r["early"]]
    lines += ["## Before the second badge", "",
              "Maps from Pallet Town to Cerulean City (with Routes 1 to 4, 22, 24, 25, Viridian Forest and Mt. Moon) "
              "that have more than one part:", ""]
    lines += [f"- {r['name']} (`{r['constant']}`): {len(r['parts'])} parts, classes {', '.join(r['classes'])}"
              for r in early] or ["- none"]
    lines += ["", "## Every map with more than one part", "",
              "| Map | Parts | T parts | Classes | Parts (tiles, box, what is in them) | Links |",
              "| --- | --- | --- | --- | --- | --- |"]
    for r in multi:
        name = f"{r['name']} `{r['constant']}`" + (" ★" if r["early"] else "")
        parts = "<br>".join(_part_cell(p) for p in r["parts"]).replace("|", "/")
        links = "<br>".join(_link_cell(l) for l in r["links"]).replace("|", "/")
        lines.append(f"| {name} | {len(r['parts'])} | {r['terrain_parts']} | {', '.join(r['classes'])} | {parts} | {links} |")
    lines += ["", "★ likely before the second badge.", ""]
    floors = [r for r in every if r["unmodelled_floors"]]
    lines += ["## Maps with floors the step rules do not model", "",
              "These maps hold behaviours the planner treats as open ground or water although the game moves the "
              "player on them (or needs a bike or Waterfall); their parts may be wrong.", ""]
    lines += [f"- {r['name']} (`{r['constant']}`): {', '.join(f.removeprefix('MB_') for f in r['unmodelled_floors'])}"
              for r in floors]
    unreached = [r for r in every if not r["parts"]]
    lines += ["", "## Maps the ROM data gives no way into", "",
              "No part of these maps is reached from the bedroom or a Sevii harbor by walking, Surf, objects removed, "
              "warps and edges as the ROM holds them: link rooms, unused maps, and places whose way in a script "
              "opens by changing metatiles (Pokémon League doors, Pokémon Mansion switches, Victory Road boulder "
              "switches, the Rocket Warehouse door, the Dotted Hole) or that need ice floors. Their own parts are "
              "not listed above.", "",
              ", ".join(f"`{r['constant'].removeprefix('MAP_')}`" for r in unreached), ""]
    if checks:
        good = [c for c in checks if "error" not in c]
        agree = sum(1 for c in good if c["agree"])
        lines += ["", "## Live check against the planner", "",
                  "Each save was loaded in the emulator; the live map (`pathfind.read_terrain`, people removed) was "
                  "compared block by block with the ROM's, and the tiles `pathfind.distances` reaches from the player "
                  "with the tiles this scan reaches from the same state; `pathfind.plan` was run to a sample of tiles "
                  "and had to find a walk exactly to the reached ones. On a map this scan splits, the same was done "
                  "from one tile of every part (live `distances` against this scan's own graph), and `plan` from there "
                  "to one tile of every other part had to find a walk exactly when the scan's terrain reach says so.", "",
                  f"{agree} of {len(good)} saves agree on every tile from the player. Parts checked from their own "
                  f"tile: {sum(1 for c in good for p in c['part_checks'] if p['agree'])} of "
                  f"{sum(len(c['part_checks']) for c in good)} agree; plans into other parts wrong: "
                  f"{sum(len(p['plans_wrong']) for c in good for p in c['part_checks'])} of "
                  f"{sum(p['plans_into_other_parts'] for c in good for p in c['part_checks'])}.", "",
                  "| Save | Map | Player | Changed blocks | Reach live / ROM | Agree | plan() mismatches | Player's part "
                  "| Parts agreeing | Plans into other parts wrong |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for c in good:
            short = c["state"].replace(str(ROOT) + "/", "")
            pc = c["part_checks"]
            lines.append(f"| `{short}` | {c['map'].removeprefix('MAP_')} | ({c['player'][0]},{c['player'][1]}) "
                         f"| {c['changed_blocks']} | {c['live_reach']} / {c['rom_reach']} | {'yes' if c['agree'] else 'NO'} "
                         f"| {len(c['plan_disagrees'])} of {c['plan_checked']} | {c['player_part'] or '-'} "
                         f"| {sum(1 for p in pc if p['agree'])} of {len(pc)} "
                         f"| {sum(len(p['plans_wrong']) for p in pc)} of {sum(p['plans_into_other_parts'] for p in pc)} |")
    path.write_text("\n".join(lines) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--rom", default=os.environ.get("POKEMON_ROM", str(ROOT / "Pokemon Fire Red.gba")))
    ap.add_argument("--json", default=str(ROOT / "docs/map_parts_firered.json"))
    ap.add_argument("--md", default=str(ROOT / "docs/map_parts_firered.md"))
    ap.add_argument("--check", action="store_true", help="load saves and compare with the live planner")
    ap.add_argument("--check-states", nargs="*", default=None)
    ap.add_argument("--only", help="comma-separated map constants to analyse (for debugging)")
    args = ap.parse_args(argv)

    global rom
    rom = RomFile(args.rom)
    profile = profile_for(rom)
    t0 = time.perf_counter()
    maps = {key: MapData(rom, profile, *key) for key in sorted(profile.maps)}
    grids: dict = {}
    results = {}
    only = set(args.only.split(",")) if args.only else None
    ctxs = {key: parts_of(rom, profile, m, grids, maps) for key, m in maps.items()}
    reachable = world_reach(ctxs, maps)
    for key, m in maps.items():
        if only and m.constant not in only:
            continue
        results[key] = finish(rom, profile, ctxs[key], key, reachable, maps)
    runtime = time.perf_counter() - t0
    every = list(results.values())
    multi = [r for r in every if len(r["parts"]) >= 2]
    print(f"{len(every)} maps in {runtime:.1f} s; {len(multi)} with 2+ parts", file=sys.stderr)

    checks = []
    if args.check:
        # Saves in the known multi-part maps first (each map takes at most PER_MAP saves), then the rest.
        patterns = args.check_states or [
            str(ROOT / "runs/20261203-053515*/trial_1/checkpoints/latest.state"),          # Mt. Moon B2F, (31,11) part
            str(ROOT / "runs/20261203-053515*/trial_1/checkpoints/turn_002600.state"),     # Mt. Moon B2F pocket
            str(ROOT / "tests/fixtures/target/gemma12_moon_walk_fossils.state"),           # Mt. Moon B2F, large part
            str(ROOT / "runs/20261203-160900*/trial_1/checkpoints/turn_000550.state"),     # Route 2 south
            str(ROOT / "runs/20261203-160900*/trial_1/checkpoints/turn_000900.state"),     # Route 4 west
            str(ROOT / "runs/20261203-160900*/trial_1/checkpoints/turn_001300.state"),     # Mt. Moon B2F, (31,11) part
            str(ROOT / "states/firered/*.state"), str(ROOT / "states/bench/*.state"),
            str(ROOT / "tests/fixtures/**/*.state"),
            str(ROOT / "runs/20261203-160900*/trial_1/checkpoints/turn_*.state"),
        ]
        t1 = time.perf_counter()
        checks = live_check(args.rom, profile, maps, grids, results, patterns)
        print(f"live check: {len(checks)} saves in {time.perf_counter() - t1:.1f} s", file=sys.stderr)

    clean = []
    for r in every:
        clean.append({k: v for k, v in r.items() if not k.startswith("_")})
    if not only:
        Path(args.json).write_text(json.dumps({
            "rom_sha1": rom.rom_sha1(), "maps_scanned": len(every), "runtime_s": round(runtime, 2),
            "classes": CLASS_WORDS, "multi_part_maps": [c for c in clean if len(c["parts"]) >= 2],
            "single_part_maps": [{"constant": c["constant"], "parts": len(c["parts"]),
                                  "closed_parts": len(c["closed_parts"]),
                                  "unmodelled_floors": c["unmodelled_floors"]}
                                 for c in clean if len(c["parts"]) < 2],
            "live_check": checks,
        }, indent=1, default=list) + "\n")
        write_md(Path(args.md), [c for c in clean if len(c["parts"]) >= 2], clean, checks, runtime, args)
    else:
        for c in clean:
            print(json.dumps(c, default=list, indent=1))
        for c in checks:
            print(c)
    return 0


rom: RomFile


if __name__ == "__main__":
    raise SystemExit(main())
