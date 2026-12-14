"""Places that are several parts with no walk between them (WP7.43).

The exploration memory (``explore.py``) and ``go_to`` (``places.py``) took one map for one place. Some
maps are two or more pieces of ground that no walk joins: Mt. Moon B2F is a pocket under B1F's ladder
(26,36), a north-east part under B1F's stairs (17,5) and a large west part with the stairs (25,21) and
(5,10); Route 2 is a north part and a south part joined only through Viridian Forest; Route 4's west
(the Pokémon Center, Mt. Moon's mouth) and its middle (Mt. Moon's exit) share no ground, and the middle
jumps down into the east by ledges with no way back. In the Gemma 4 12B game of Dec 3, 2026
(``runs/20261203-053515_*`` and the runs it resumed from) the model went back to the B2F pocket for about
2,500 turns: ``go_to "Mt. Moon - B2F"`` led there, the "Other places" line listed "Mt. Moon - B2F (stairs
or entrance (25,21); ...)" as if it could be walked to, and nothing said the stairs lay in ground no way
used so far reaches. In the hosted Qwen3.8 Flash game (``runs/20261203-160900_*``, T543 to 595) the model
pressed against the trees at the north edge of Route 2's south part for about 50 turns.

Parts
-----

``MapParts`` (``compute_parts``) splits one map into parts by the planner's step rules (``pathfind``:
moves, ledges jumped only their way, no warp walked into, walls along a side), over the whole map, with
the tiles of the still objects standing there now closed (see "Objects" below). A ledge is one-way, so ground is split by mutual reachability (the
strongly connected components of the step graph over (x, y, level)). A component is a part when a way
out is used from it: a door entered from below, stairs or a cave mouth stepped onto, an exit mat or
side stairs stood on, or a map edge where another map connects. A component with no way out that a part
leads into (a strip between two rows of ledges) belongs to the first part its walks lead into; one no
part leads into (ground behind a fence that nobody can stand on) belongs to none. A part's ``reach`` is
the parts a walk from it leads into (over a ledge), never back.

The grid is read from the ROM (``gMapGroups``, the map's layout and tilesets, its warp events and
connections) for every map, the current one too, so a map's ground is the same wherever the player is
and a memory saved before this package has parts for every map it holds. The RAM copy of the current
map differs from the ROM only where a script changed a metatile, which the early game does not do on
any map met so far. The ground of a map is read once per process (``_GROUND``) and its parts computed
once per set of object tiles closed (about 10 to 20 ms on a cave floor or a route; ``_CACHE``).

Objects (WP7.55)
----------------

Until WP7.55 no object closed a tile, so a split by an object a script can remove (the scan of
``tools/scan_map_parts.py``, ``docs/map_parts_firered.md``, calls it class d: Route 2's east strip behind
its Cut trees, the fat man's garden in Viridian City, the ladder (5,10) of Mt. Moon B2F past the fossils,
Cerulean City's back yard behind the small tree (26,32)) was one part. In Qwen 4 35B's game of Dec 6,
2026 (``runs/20261206-070609_*``, about T5000 to T6300) the player stood in Cerulean City with the
S.S. Ticket, the way south (House 2's front door (30,11), through the house, out of its back hole onto
the exit mat (31,8), the back yard, Route 5) open, and the texts called the town and its back yard both
"middle part": the back yard's exits read "no way found from here" and the target sent the player to a
dead end of Route 4 for hundreds of turns.

Now the tiles of the still objects standing on a map now are closed (``blocking``): every object template
of kind normal (not a clone of a connected map's object) whose movement type never takes it off its
tile (not ``pathfind.MOVING_TYPES``: Cut trees, rocks, boulders, fossils, item balls, people who only
turn) and whose flag is 0 or clear, at its template tile (all levels). People who walk about never split
a place. The templates and flags:

- The current map (``SaveBlock1.location``): the save block's copy of its templates (``objectEventTemplates``,
  the first ``gMapHeader.events->objectEventCount``; a script's ``setobjectxyperm`` is in it: before the
  S.S. Ticket Cerulean City's policeman stands at (30,12), in front of House 2's door) and the flags as
  they are now. A Cut tree cut or a rock smashed sets a temporary flag (``FLAG_TEMP_1`` to ``_1F``), so
  while the player stays on that map the ground behind it is part of the same part.
- Every other map: the ROM's templates (no ``setobjectxyperm`` of a script run on entry) and the flags as
  they are now, except the temporary flags, which the game clears on every map load
  (``ClearTempFieldEventData``): a Cut tree cut is standing again when the player comes back, and so it
  closes its tile in the texts of other places.

So a map's parts follow the story: an item ball picked up, a fossil taken, a trainer or a Snorlax gone
can join two parts, and cutting a tree joins them while the player stays. Part names are made from the
geometry of the parts of the moment (``_words``), so they are the same while the object tiles closed are
the same, and can change when that set changes. What the memory keeps is tiles, never part numbers or
names (``reach``, ``reach_earlier``, the targets held, the exits), so nothing kept goes stale; a part
name the model wrote into a goal or a memory entry ("Cerulean City (south-east part)") is plain text and
can come to name another part, or none, after such a change (a tree cut and the player still there).
``PartsBook.version`` changes with the state the object tiles come from, and ``PlaceGuide`` builds its
ways again when it does.

Names
-----

From the geometry only: each part's middle (the mean of its tiles) seen from the middle of all the
parts, as a compass word (``_bearing``: "north part", "south-west part"; with two parts, the axis on
which they lie further apart: "north part" and "south part"). When two parts would get the same word,
they are named by their middle tile ("part around (24,20)"). The names never change with what was seen.

What the model is told (``PartsBook``; ``known``): a part is named only once one of its tiles has been
on screen (``MapMemory.seen``), and a map is spoken of as parts only while two or more of its parts are
known. Until then everything reads as before.

Where a way out leads
---------------------

An exit the memory has used, or arrived through, leads to a map; which part of it is read from the ROM:
a warp event's destination warp (its tile in the destination map), or for a map edge the connection's
offset (the tile across the edge). A dynamic warp (``MAP_DYNAMIC``) or a destination the memory does not
agree with leaves the part unknown (``places.py`` then treats the link as leading to that map with no
part, as before this package). Nothing here makes an exit known that the memory does not hold.

Warp pads, elevators, Surf, and a map seen from elsewhere (WP7.64)
-----------------------------------------------------------------

A warp event whose destination is its own map (``same_map_warps``: Silph Co.'s pads, the Saffron City Gym's 30) is
a way from one part of the map to another; the exploration memory records it when used and ``places.py`` makes it
a link between the two parts. A warp to ``MAP_DYNAMIC`` (``dynamic_warps``: the elevators of Silph Co., the Celadon
Dept. Store and the Rocket Hideout) leads to the floor chosen inside: it is no link, and the exit lines say
``DYNAMIC_WORDS``. While the party can Surf (``PartsBook.surf``, set by the adapter at each reading) water is ground
too (``rom_parts(..., surf=True)``), so ground that only water joins is one part (Route 20's halves are joined only
through Seafoam Islands; Seafoam B3F's stairs (31,16) are a surf from its west part). Currents are taken as water,
as the planner takes them (their push is not modelled). A map the player is not on is computed with the blocks the
game held the last time the player was on it (``ObjectState.remembered``, kept in the exploration sidecar as
``live_blocks``): Silph Co.'s doors are set by a script on every load, and a floor read as one place from the next
floor and three parts on it.

What stands between two parts (WP7.71)
--------------------------------------

The book also gives each map's ground alone (``PartsBook.ground``: no object closing a tile) and the still objects
standing (``standing``). Two parts that the ground alone joins are split only by objects: ``split_by`` finds the
objects beside both sides and checks, by computing the parts without them, that taking them away joins the two (the
nearest one when one alone does). The texts then say what stands between them, once each of those objects has been on
screen (``things_words``): "the north part is joined to this one only past the small tree at (40,35)" in the parts line
of the explored text and in a walk_to's no-way answer (``part_reach_words``; Celadon City's tree, cut and standing again,
had made the town "2 parts with no walk between them" and nothing more, Qwen 4 T13638), never how to clear it. A way
out used from ground no part holds now while the ground alone puts it in one (``closed``: Route 9's west edge behind
its small tree (2,8), a strip of 4 tiles) is shut, and ``places.py`` does not follow it. Without a ground source (made-up
parts) none of this applies. A part no way used reaches that the player walked while a walk joined it to this part is
told so (``changed_words``, from ``Explorer.walked_joined``).

Reads the ROM, and from RAM only the flags, the current map's key and its object templates (through
``gSaveBlock1Ptr`` on every reading); never steps the emulator.
"""
from __future__ import annotations

import copy
import struct
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from harness.gen3.pathfind import (
    MOVING_TYPES, OBJECT_EVENT_TEMPLATES_COUNT, PUSH_DEPTH, SB1_LOCATION, SB1_OBJECT_EVENT_TEMPLATES, TEMPLATE_ELEVATION,
    TEMPLATE_FLAG, TEMPLATE_GRAPHICS_ID, TEMPLATE_KIND, TEMPLATE_LOCAL_ID, TEMPLATE_MOVEMENT_TYPE, TEMPLATE_SIZE,
    TEMPLATE_X, GridTerrain, Terrain, _STAND, SlidePath, _steps_out, step_tiles,
)
from harness.gen3.reader import NUM_FLAG_BYTES, SB1_FLAGS
from harness.gen3.tilemap import (
    BOULDER_WORD, ICE, SPIN_STOP, DIRECTIONS, DOOR, MAPGRID_UNDEFINED, PRESS_WARP, STEP_WARP, THIN_ICE, CONNECTION_EAST, CONNECTION_NORTH,
    CONNECTION_SOUTH, CONNECTION_WEST, BG_EVENT_SIZE, EVENTS_BG, EVENTS_BG_COUNT, EVENTS_WARP_COUNT, EVENTS_WARPS, FieldGrid, HEADER_EVENTS,
    HEADER_LAYOUT, MAP_OFFSET, WARP_EVENT_SIZE, _attributes, _behaviors, _field_tables, _warps,
)

LIVE_GRID_CELLS = 0x4000
"""At most this many VMap cells (the current map's rows, borders included) are read to compare its blocks with
the layout's (WP7.61); the largest FireRed map has about 9,000."""

# struct MapHeader (include/global.fieldmap.h): const struct MapConnections *connections at 0x0C
HEADER_CONNECTIONS = 0x0C
# struct MapLayout: s32 width 0x00, s32 height 0x04, const u16 *map 0x0C
LAYOUT_SIZE = 0x00
LAYOUT_MAP = 0x0C
# struct MapConnections: s32 count 0x00, const struct MapConnection *connections 0x04
CONNECTIONS_COUNT = 0x00
CONNECTIONS_LIST = 0x04
# struct MapConnection: u8 direction 0x00, u32 offset 0x04, u8 mapGroup 0x08, u8 mapNum 0x09 (12 bytes)
CONNECTION_SIZE = 12
#: CONNECTION_SOUTH .. CONNECTION_EAST (include/constants/global.h) as the side of the map
CONNECTION_SIDES = {1: "down", 2: "up", 3: "left", 4: "right"}
_SIDE_FLAGS = {"down": CONNECTION_SOUTH, "up": CONNECTION_NORTH, "left": CONNECTION_WEST, "right": CONNECTION_EAST}
#: MAP_DYNAMIC (include/constants/maps.h): mapNum and mapGroup 0x7F, a warp to the map left last
DYNAMIC = 0x7F

_NEIGHBOURS = ((0, 1), (0, -1), (-1, 0), (1, 0))      # below first: a door is used from below
MIN_PART_TILES = 12
"""Ground of fewer tiles is no part of its own, way out or not: it goes with the part it leads into, or
with none. Every Pokémon Center 2F has two rooms of 3 and 4 tiles behind the counter whose warps only a
link-cable script walks the player to; Route 22 has two corners of 7 and 10 tiles past the edge; Cerulean
City a 3-tile stretch of its north edge that walks into the town. The smallest part the scan lists before
the second badge that this keeps is Route 24's 18 tiles at the east edge to Route 25."""


@dataclass(frozen=True)
class Part:
    """One part of a map (see the module docstring)."""
    index: int
    tiles: frozenset[tuple[int, int]]
    """The standable tiles that belong to it (with the strips without a way out it leads into)."""
    word: str
    """Its name inside the map: ``north part``, ``part around (24,20)``."""
    reach: frozenset[int] = frozenset()
    """The other parts a walk from it leads into (over a ledge); none of them leads back."""
    iced: frozenset[int] = frozenset()
    """Those of ``reach`` that only a slide over ice leads into (WP7.78)."""


@dataclass
class MapParts:
    """The parts of one map, with where its warps and edges lead (ROM data)."""
    key: str
    width: int
    height: int
    parts: tuple[Part, ...] = ()
    tile_part: dict[tuple[int, int], int] = field(default_factory=dict)
    warps: dict[tuple[int, int], tuple[str, int] | None] = field(default_factory=dict)
    """Each warp event's tile -> (destination map ``G.N``, destination warp id), None for a dynamic one."""
    connections: dict[str, tuple[tuple[str, int], ...]] = field(default_factory=dict)
    """Side (``up``...) -> each (map connected there, the connection's offset), in the header's order."""

    pockets: dict[tuple[int, int], int] = field(default_factory=dict)
    """WP7.78 (item 68): the tiles of ``tile_part`` that no walk from their part's own ground reaches, with a number
    per piece: ground too small for a part (``MIN_PART_TILES``) that is counted to the part its one-way walk leads into
    (Icefall Cave 1F's (11..12,11..13), down the ledges into the middle part)."""

    nooks: dict[tuple[int, int], int] = field(default_factory=dict)
    """WP7.80 (items 80, 82): the standable tiles of no part at all, with a number per piece of ground (a walk each way):
    too small for a part and leading into none. Water Labyrinth's (63..65,0..), where the x 15..17 of Resort Gorgeous's
    south edge lands; Cerulean Cave 1F's ledge with the stairs (1,7) and (2,4). Only ground with a way out of its own:
    what the layout shuts in whole is opened by a script (the corridor of Lance's Room, the rooms of the League)."""

    pieces: dict[tuple[int, int], tuple[int, ...]] = field(default_factory=dict)
    """WP7.82: each standable tile -> the pieces of ground (tiles joined by a walk each way) it lies in, one per level."""
    leads_in: dict[int, frozenset[int]] = field(default_factory=dict)
    """WP7.82: piece -> the other pieces a walk leads into it from (a ledge, a shore landed on)."""

    def walked_from(self, starts) -> set[tuple[int, int]]:
        """Every tile a walk from one of the tiles ``starts`` comes to (``pieces``, ``leads_in``; WP7.83)."""
        into: dict[int, set[int]] = {}
        for c, sources in self.leads_in.items():
            for s in sources:
                into.setdefault(s, set()).add(c)
        seen = {c for t in starts for c in self.pieces.get(tuple(t), ())}
        todo = list(seen)
        while todo:
            for c in into.get(todo.pop(), ()):
                if c not in seen:
                    seen.add(c)
                    todo.append(c)
        return {t for t, cs in self.pieces.items() if not seen.isdisjoint(cs)}

    def nook(self, kind: str | None, tile: tuple[int, int]) -> int | None:
        """The piece of ``nooks`` that ``tile`` lies in (a way out of ``kind``: that it is used from), else None. A wall
        or stairs tile beside both a nook and a part counts to the part, as ``near`` has it."""
        x, y = tile
        use = (x, y + 1) if kind == "door" else (x, y)
        if use in self.nooks and use not in self.tile_part:
            return self.nooks[use]
        if kind == "door" or self.near(use) is not None:
            return None
        return next((self.nooks[t] for dx, dy in _NEIGHBOURS if (t := (x + dx, y + dy)) in self.nooks), None)

    def pocket_exit(self, kind: str, tile: tuple[int, int]) -> int | None:
        """The pocket a way out at ``tile`` is used from, when it is used from no ground of its part; else None."""
        x, y = tile
        use = [(x, y + 1)] if kind == "door" else [(x + dx, y + dy) for dx, dy in _NEIGHBOURS] if kind == "entrance" \
            else [(x, y)]
        use = [t for t in use if t in self.tile_part]
        return self.pockets[use[0]] if use and all(t in self.pockets for t in use) else None

    @property
    def many(self) -> bool:
        """Two or more parts: no walk joins all of this map."""
        return len(self.parts) >= 2

    def part_of(self, tile: tuple[int, int]) -> int | None:
        return self.tile_part.get(tuple(tile))

    def near(self, tile: tuple[int, int]) -> int | None:
        """The part of ``tile``, else of the first of its neighbours (below, above, left, right) that has
        one: for a door, stairs, a sign or a person, whose own tile is not ground to stand on."""
        p = self.part_of(tile)
        if p is not None:
            return p
        x, y = tile
        for dx, dy in _NEIGHBOURS:
            p = self.part_of((x + dx, y + dy))
            if p is not None:
                return p
        return None

    def exit_part(self, kind: str, tile: tuple[int, int]) -> int | None:
        """The part a way out at ``tile`` is used from: the tile below a door, the tile itself for a mat,
        side stairs or a map edge, a tile beside stairs or a cave mouth."""
        x, y = tile
        if kind == "door":
            return self.part_of((x, y + 1))
        return self.near(tile)

    def across(self, side: str, tile: tuple[int, int], source) -> tuple[str, tuple[int, int]] | None:
        """(map key, tile) past this map's edge ``side`` at ``tile``: of the maps connected on that side the first whose
        ground lies there (``IsCoordInIncomingConnectingMap``); ``source`` gives a map's parts by its key. Several maps
        can share a side (WP7.78, item 63: Water Path's west holds Green Path, Six Island and Ruin Valley; only the
        first was kept, so the crossing at (0,53) had no link and go_to was refused, Terra T20108, T21777)."""
        x, y = tile
        for key, offset in self.connections.get(side, ()):
            dest = source(key)
            if dest is None:
                continue
            n = (x if side in ("up", "down") else y) - offset
            if 0 <= n < (dest.width if side in ("up", "down") else dest.height):
                return key, {"up": (n, dest.height - 1), "down": (n, 0), "left": (dest.width - 1, n),
                             "right": (0, n)}[side]
        return None


# --- computing --------------------------------------------------------------------------------

def compute_parts(key: str, terrain: Terrain, fixed: frozenset[tuple[int, int]] = frozenset(),
                  connected: frozenset[str] = frozenset()) -> MapParts:
    """The parts of a map (module docstring) from ``terrain`` (the whole map; people in ``terrain.bodies``
    are left out), with the tiles in ``fixed`` closed and the sides in ``connected`` leading on."""
    w, h = terrain.width, terrain.height
    graph: dict[tuple[int, int, int], list[tuple[int, int, int]]] = {}
    seeds, icy = [], []
    for y in range(h):
        for x in range(w):
            e = terrain.elevation(x, y)
            if e == 15 or (x, y) in fixed:
                continue
            if terrain.tile(x, y, e)[0] in _STAND and terrain.spin(x, y) in (None, SPIN_STOP):
                # a spinning arrow (WP7.60) or ice (WP7.78) is stood on only where a slide ends
                (icy if terrain.ice(x, y) == ICE else seeds).append((x, y, e))
    states: set[tuple[int, int, int]] = set()
    slid: set[tuple[tuple[int, int, int], tuple[int, int, int]]] = set()      # the steps that slide over ice or leave it

    def follow(starts) -> None:
        states.update(starts)
        todo = deque(starts)
        while todo:
            s = todo.popleft()
            out = []
            for n, entered in _steps_out(terrain, s):
                if not any(t in fixed for t in step_tiles(entered)) and (n[0], n[1]) not in fixed:
                    out.append(n)
                    if isinstance(entered, SlidePath) and terrain.ice(*entered[0]) == ICE or terrain.ice(s[0], s[1]) == ICE:
                        slid.add((s, n))
            graph[s] = out
            for n in out:
                if n not in states:
                    states.add(n)
                    todo.append(n)

    follow(seeds)
    walked = set(states)
    # Ice no slide ends on is still landed on through broken ice above (Icefall Cave B1F's (16,9)): its part is the one
    # a walk from it leads into, and it counts for nothing else.
    follow([s for s in icy if s not in states])
    comp = _components(graph)
    count = max(comp.values(), default=-1) + 1
    outs: list[set[int]] = [set() for _ in range(count)]
    dry: list[set[int]] = [set() for _ in range(count)]           # ``outs`` without the slides over ice
    members: list[list[tuple[int, int, int]]] = [[] for _ in range(count)]
    for s, out in graph.items():
        c = comp[s]
        members[c].append(s)
        for n in out:
            if comp[n] != c:
                outs[c].add(comp[n])
                if (s, n) not in slid:
                    dry[c].add(comp[n])
    sizes = [len({(x, y) for x, y, _ in members[c]}) for c in range(count)]
    way_out = [sizes[c] >= MIN_PART_TILES and members[c][0] in walked and any(_way_out(terrain, s, connected) for s in members[c])
               and not _all_water(terrain, members[c]) for c in range(count)]
    # Parts: the components with a way out (and ``MIN_PART_TILES``); every other one goes with the first
    # part its walks lead into (nearest over the components), and one that leads into none belongs to none.
    owner: dict[int, int] = {c: c for c in range(count) if way_out[c]}
    for c in range(count):
        if c not in owner:
            found = _first_downstream(c, outs, way_out)
            if found is not None and members[c][0] not in walked:
                # ice landed on only by a fall: of the parts its slides lead into, the one that leads into the others
                into = {p for p in _downstream(c, outs) if way_out[p]}
                found = max((found, *sorted(into)), key=lambda p: len(_downstream(p, outs) & into))
            if found is not None:
                owner[c] = found
    order = sorted({owner[c] for c in owner}, key=lambda c: min((s[1], s[0]) for s in members[c]))
    index = {c: i for i, c in enumerate(order)}
    tiles: list[set[tuple[int, int]]] = [set() for _ in order]
    tile_part: dict[tuple[int, int], int] = {}
    pockets: dict[tuple[int, int], int] = {}
    for c, o in sorted(owner.items(), key=lambda co: co[0] != co[1]):     # each part's own ground first
        i = index[o]
        for x, y, e in members[c]:
            if (x, y, e) not in walked:
                tile_part.setdefault((x, y), i)
                continue
            tiles[i].add((x, y))
            if c != o and (x, y) not in tile_part:
                pockets[(x, y)] = c
            tile_part.setdefault((x, y), i)
    nooks: dict[tuple[int, int], int] = {}
    leaves = [any(_way_out(terrain, s, connected) for s in members[c]) for c in range(count)]
    for c in range(count):
        if c not in owner and any(leaves[d] for d in {c, *_downstream(c, outs)}):
            for x, y, e in members[c]:
                if (x, y, e) in walked and (x, y) not in tile_part:
                    nooks.setdefault((x, y), c)

    def reached(o: int, edges: list[set[int]]) -> frozenset[int]:
        seen, todo = {o}, deque([o])
        while todo:
            c = todo.popleft()
            for n in edges[c]:
                if n not in seen:
                    seen.add(n)
                    todo.append(n)
        return frozenset(index[owner[c]] for c in seen if c in owner) - {index[o]}

    reach = [reached(o, outs) for o in order]          # from the part's own component, as a player standing there
    iced = [r - reached(o, dry) if slid else frozenset() for o, r in zip(order, reach)]
    words = _words([frozenset(t) for t in tiles])
    parts = tuple(Part(i, frozenset(t), words[i], reach[i], iced[i]) for i, t in enumerate(tiles))
    pieces: dict[tuple[int, int], tuple[int, ...]] = {}
    leads_in: dict[int, set[int]] = {}
    for c in range(count):
        for t in {(x, y) for x, y, _ in members[c]}:
            pieces[t] = (*pieces.get(t, ()), c)
        for n in outs[c]:
            leads_in.setdefault(n, set()).add(c)
    return MapParts(key, w, h, parts, tile_part, pockets=pockets, nooks=nooks, pieces=pieces,
                    leads_in={n: frozenset(cs) for n, cs in leads_in.items()})


def _components(graph: dict) -> dict:
    """Strongly connected components (iterative Tarjan): state -> component number."""
    index: dict = {}
    low: dict = {}
    stack: list = []
    on: set = set()
    comp: dict = {}
    n = c = 0
    for root in graph:
        if root in index:
            continue
        index[root] = low[root] = n
        n += 1
        stack.append(root)
        on.add(root)
        work = [(root, iter(graph[root]))]
        while work:
            v, it = work[-1]
            pushed = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = n
                    n += 1
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(graph[w])))
                    pushed = True
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            if pushed:
                continue
            work.pop()
            if work:
                u = work[-1][0]
                low[u] = min(low[u], low[v])
            if low[v] == index[v]:
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp[w] = c
                    if w == v:
                        break
                c += 1
    return comp


def _all_water(terrain: Terrain, states) -> bool:
    """With water counted as ground (``rom_parts(..., surf=True)``, WP7.64): ``states`` are all water, a stretch of
    sea with no shore to land on (Vermilion City's strips past the rocks at its west and south-east edges, which lead
    only into the next map's water). Such ground is no part of its own: it goes with the part it leads into, or
    none. False on foot."""
    grid = getattr(terrain, "grid", None)
    if grid is None or not getattr(grid, "surf_from_land", False):
        return False
    surfable = grid.mb.surfable
    return all(grid.behavior(x, y) in surfable for x, y, _ in states)


def _way_out(terrain: Terrain, s: tuple[int, int, int], connected: frozenset[str]) -> bool:
    """A way out of the map is used from state ``s``: an exit mat or side stairs underfoot, a door above,
    stairs or a cave mouth beside, or a map edge where another map connects."""
    x, y, e = s
    if terrain.tile(x, y, e)[0] == PRESS_WARP:
        return True
    for d, (dx, dy) in DIRECTIONS.items():
        n = (x + dx, y + dy)
        if not terrain.inside(*n):
            if d in connected:
                return True
            continue
        cls = terrain.tile(n[0], n[1], e)[0]
        if (cls == STEP_WARP or (cls == DOOR and d == "up")) and not terrain.closed((x, y), d):
            return True
    return False


def _downstream(c: int, outs: list[set[int]]) -> set[int]:
    """Every component a walk from ``c`` leads into."""
    seen, todo = {c}, [c]
    while todo:
        new = outs[todo.pop()] - seen
        seen |= new
        todo += new
    return seen


def _first_downstream(c: int, outs: list[set[int]], way_out: list[bool]) -> int | None:
    seen, todo = {c}, deque([c])
    while todo:
        k = todo.popleft()
        for n in sorted(outs[k]):
            if n in seen:
                continue
            if way_out[n]:
                return n
            seen.add(n)
            todo.append(n)
    return None


_ROWS = ("north", "", "south")
_COLUMNS = ("west", "", "east")


def _words(tiles: list[frozenset[tuple[int, int]]]) -> list[str]:
    """Each part's name from where its middle (the mean of its tiles) lies (module docstring, "Names"):
    with two parts, on the axis they lie further apart on ("north part", "south part"); with more, in
    which third of the parts' bounding box, across and down ("north-east part", "middle part"). Parts
    that would share a word are named by the tile of theirs nearest their middle ("part around (19,62)")."""
    if len(tiles) < 2:
        return ["part"] * len(tiles)
    mids = [(sum(x for x, _ in t) / len(t), sum(y for _, y in t) / len(t)) for t in tiles]
    if len(tiles) == 2:
        (ax, ay), (bx, by) = mids
        if abs(by - ay) >= abs(bx - ax):
            words = ["north", "south"] if ay < by else ["south", "north"]
        else:
            words = ["west", "east"] if ax < bx else ["east", "west"]
    else:
        every = [t for p in tiles for t in p]
        x0, x1 = min(x for x, _ in every), max(x for x, _ in every)
        y0, y1 = min(y for _, y in every), max(y for _, y in every)

        def third(v: float, lo: int, hi: int) -> int:
            span = (hi - lo + 1) / 3
            return min(2, max(0, int((v - lo + 0.5) // span))) if span > 0 else 1
        words = []
        for mx, my in mids:
            row, col = _ROWS[third(my, y0, y1)], _COLUMNS[third(mx, x0, x1)]
            words.append("-".join(w for w in (row, col) if w) or "middle")
    # Two parts that would share a word are told apart as two parts alone are, when those words are free
    # (WP7.55: Cerulean City's town and its back yard, both "middle", are the west and the east part).
    for word in sorted(set(words)):
        same = [i for i, w in enumerate(words) if w == word]
        if len(same) == 2 and len(tiles) > 2:
            pair = _words([tiles[i] for i in same])
            pair = [w[:-len(" part")] for w in pair]
            if not set(pair) & set(words):
                for i, w in zip(same, pair):
                    words[i] = w
    out = []
    for i, word in enumerate(words):
        if words.count(word) > 1:
            mx, my = mids[i]
            tx, ty = min(tiles[i], key=lambda t: ((t[0] - mx) ** 2 + (t[1] - my) ** 2, t[1], t[0]))
            out.append(f"part around ({tx},{ty})")
        else:
            out.append(f"{word} part")
    return out


# --- the ROM ----------------------------------------------------------------------------------

class RomGrid(FieldGrid):
    """A map's grid as the ROM holds it (its layout's blocks, tilesets, warp events and connections), with
    ``FieldGrid``'s step rules: for the parts of a map the player need not be on. No player, no objects."""

    def __init__(self, bridge, profile, header: int):     # noqa: D107 - FieldGrid reads RAM; this the ROM
        self.mb = _behaviors(_field_tables(profile))
        self.layout = bridge.read32(header + HEADER_LAYOUT)
        width, height = struct.unpack("<ii", bridge.read_range(self.layout + LAYOUT_SIZE, 8))
        self.attrs = _attributes(bridge, self.layout)
        self.connections = 0
        for side, _ in read_connections(bridge, header).items():
            self.connections |= _SIDE_FLAGS[side]
        self.xs, self.ys = width + 15, height + 14
        self.camera_x = self.camera_y = 0
        self.group = self.number = -1
        self.surfing = False
        self.objects = b""
        self.me = 0
        self.player_elevation = 0
        self.player = (-1, -1)
        self.facing = "unknown"
        self.warps = _warps(bridge, header)
        self.left, self.top, self.width, self.height = 0, 0, width, height
        data = bridge.read_range(bridge.read32(self.layout + LAYOUT_MAP), 2 * width * height)
        flat = struct.unpack(f"<{width * height}H", data)
        self.blocks = [list(flat[j * width:(j + 1) * width]) for j in range(height)]

    def block(self, x: int, y: int) -> int:
        if 0 <= y < self.height and 0 <= x < self.width:
            return self.blocks[y][x]
        return MAPGRID_UNDEFINED


def header_of(bridge, profile, key: str) -> int:
    """The ROM address of map ``key``'s header (``gMapGroups[group][num]``, ``Overworld_GetMapHeaderByGroupAndId``)."""
    group, num = (int(v) for v in key.split("."))
    table = bridge.read32(profile.symbol("gMapGroups") + 4 * group)
    return bridge.read32(table + 4 * num)


def read_connections(bridge, header: int) -> dict[str, tuple[tuple[str, int], ...]]:
    """Side -> each (map connected there as ``G.N``, offset) of a map header's connections (not dive), in order."""
    ptr = bridge.read32(header + HEADER_CONNECTIONS)
    if not ptr:
        return {}
    count, lst = struct.unpack("<iI", bridge.read_range(ptr + CONNECTIONS_COUNT, 8))
    if count <= 0 or not lst:
        return {}
    data = bridge.read_range(lst, count * CONNECTION_SIZE)
    out: dict[str, tuple[tuple[str, int], ...]] = {}
    for i in range(min(count, 16)):
        direction, offset, group, num = struct.unpack_from("<BxxxiBB", data, i * CONNECTION_SIZE)
        side = CONNECTION_SIDES.get(direction)
        if side is not None:
            out[side] = (*out.get(side, ()), (f"{group}.{num}", offset))
    return out


def read_warps(bridge, header: int) -> list[tuple[tuple[int, int], tuple[str, int] | None]]:
    """Each warp event of a map header in order: (tile, (destination ``G.N``, warp id) or None if dynamic)."""
    events = bridge.read32(header + HEADER_EVENTS)
    count = bridge.read8(events + EVENTS_WARP_COUNT)
    if not count:
        return []
    data = bridge.read_range(bridge.read32(events + EVENTS_WARPS), count * WARP_EVENT_SIZE)
    out = []
    for i in range(count):
        x, y, _, warp_id, num, group = struct.unpack_from("<hhBBBB", data, i * WARP_EVENT_SIZE)
        dest = None if (group, num) == (DYNAMIC, DYNAMIC) else (f"{group}.{num}", warp_id)
        out.append(((x, y), dest))
    return out


_CACHE: dict[tuple, MapParts | None] = {}
_GROUND: dict[tuple[str, str], tuple | None] = {}
_WARPS: dict[tuple[str, str], list] = {}


def _ground(bridge, profile, key: str) -> tuple | None:
    """(terrain, connections, warps) of map ``key`` from the ROM (cached for the process), or None."""
    ck = (profile.game_code, key)
    if ck in _GROUND:
        return _GROUND[ck]
    try:
        header = header_of(bridge, profile, key)
        grid = RomGrid(bridge, profile, header)
        terrain = GridTerrain(grid, grid.width, grid.height, ())
        conns = read_connections(bridge, header)
        warps = read_warps(bridge, header)
        _WARPS[ck] = warps
        found = (terrain, conns, warps)
    except Exception:          # an address out of the ROM, a map that does not exist
        found = None
    _GROUND[ck] = found
    return found


_COUNTERS: dict[tuple[str, str], frozenset[tuple[int, int]] | None] = {}


def rom_counters(bridge, profile, key: str) -> frozenset[tuple[int, int]] | None:
    """The counter tiles of map ``key`` from the ROM (metatile behaviour ``MB_COUNTER``, whatever the level), cached
    for the process; None when the map cannot be read. Someone across one is talked to from two tiles away
    (``pathfind._goals``); without one between, a tile two away reaches nobody (WP7.67)."""
    ck = (profile.game_code, key)
    if ck not in _COUNTERS:
        ground = _ground(bridge, profile, key)
        if ground is None:
            _COUNTERS[ck] = None
        else:
            grid = ground[0].grid
            _COUNTERS[ck] = frozenset((x, y) for y in range(grid.height) for x in range(grid.width)
                                      if grid.behavior(x, y) == grid.mb.counter)
    return _COUNTERS[ck]


_SLOPES: dict[tuple[str, str], frozenset[tuple[int, int]]] = {}


def rom_slopes(bridge, profile, key: str) -> frozenset[tuple[int, int]]:
    """The Cycling Road slope tiles of map ``key`` (``MB_CYCLING_ROAD_PULL_DOWN``, WP7.63) below its top row, from the
    ROM, cached for the process: the bicycle rolls off them when the pad is let go, so no walk ends there. From the top
    row the bicycle goes on over the map's edge (``pathfind``, "Cycling Road slopes")."""
    ck = (profile.game_code, key)
    if ck not in _SLOPES:
        ground = _ground(bridge, profile, key)
        _SLOPES[ck] = frozenset() if ground is None else frozenset(
            (x, y) for y in range(1, ground[0].grid.height) for x in range(ground[0].grid.width)
            if ground[0].grid.behavior(x, y) in ground[0].grid.mb.pull_down)
    return _SLOPES[ck]


def rom_parts(bridge, profile, key: str, blocking: frozenset[tuple[int, int]] = frozenset(),
              live: tuple[tuple[int, ...], ...] | None = None, surf: bool = False,
              held: bool = False) -> MapParts | None:
    """The parts of map ``key`` from the ROM with the tiles ``blocking`` closed (the still objects standing
    there, ``PartsBook.from_rom``; none: the ground alone, as before WP7.55), cached for the process; None
    when the map cannot be read. ``live``: the map's blocks as the game holds them now, when a script changed
    some (``ObjectState.live``, WP7.61: a Pokémon Mansion switch opens and closes gates with ``setmetatile``),
    in place of the layout's. ``surf``: the party can Surf (WP7.64, ``PartsBook.surf``): water that can be swum is
    ground too, entered from any shore, so ground that only water joins is one part."""
    ck = (profile.game_code, key, blocking, live, bool(surf), bool(held))
    if ck in _CACHE:
        return _CACHE[ck]
    ground = _ground(bridge, profile, key)
    if ground is not None and (live is not None or surf):
        terrain, conns, warps = ground
        grid = copy.copy(terrain.grid)
        if live is not None:
            grid.blocks = [list(row) for row in live]
        if surf:
            grid.surfing = grid.surf_from_land = True
            # WP7.74: only on blocks the game held: changed ones, or the layout's when the player is on the map or
            # saw it so (``held``; the review of Dec 12, 2026: Seafoam B4F's own current layout had been left open)
            grid.fast_water_closed = live is not None or held
        ground = (GridTerrain(grid, grid.width, grid.height, ()), conns, warps)
    if ground is None:
        mp = None
    else:
        terrain, conns, warps = ground
        mp = compute_parts(key, terrain, fixed=blocking, connected=frozenset(conns))
        mp.warps = {tile: dest for tile, dest in warps}
        mp.connections = conns
    _CACHE[ck] = mp
    return mp


# --- the objects standing on a map now (WP7.55) ---------------------------------------------------

EVENTS_OBJECT_COUNT = 0x00          # struct MapEvents: u8 objectEventCount
EVENTS_OBJECTS = 0x04               # struct MapEvents: const struct ObjectEventTemplate *objectEvents
TEMP_FLAGS_END = 0x1F
"""``FLAG_TEMP_1F`` (include/constants/flags.h): flags 0 to this are cleared on every map load
(``ClearTempFieldEventData``, src/event_data.c), so on a map the player is not on they count as clear."""
OBJ_KIND_NORMAL = 0                 # objUnion.normal; OBJ_KIND_CLONE (1) is a connected map's object


@dataclass(frozen=True)
class Template:
    """One object event template (``struct ObjectEventTemplate``, include/global.fieldmap.h)."""
    local_id: int
    gfx: int
    kind: int
    x: int
    y: int
    elevation: int
    movement: int
    flag: int

    @property
    def still(self) -> bool:
        """An object that never leaves its tile (``pathfind.MOVING_TYPES``), not a clone."""
        return self.kind == OBJ_KIND_NORMAL and self.movement not in MOVING_TYPES


def parse_templates(raw: bytes, count: int) -> tuple[Template, ...]:
    out = []
    for i in range(min(count, len(raw) // TEMPLATE_SIZE)):
        b = i * TEMPLATE_SIZE
        x, y = struct.unpack_from("<hh", raw, b + TEMPLATE_X)
        out.append(Template(raw[b + TEMPLATE_LOCAL_ID], raw[b + TEMPLATE_GRAPHICS_ID], raw[b + TEMPLATE_KIND], x, y,
                            raw[b + TEMPLATE_ELEVATION] & 0x0F, raw[b + TEMPLATE_MOVEMENT_TYPE],
                            struct.unpack_from("<H", raw, b + TEMPLATE_FLAG)[0]))
    return tuple(out)


def rom_templates(bridge, header: int) -> tuple[Template, ...]:
    """A map's object templates as the ROM holds them."""
    events = bridge.read32(header + HEADER_EVENTS)
    count = min(bridge.read8(events + EVENTS_OBJECT_COUNT), OBJECT_EVENT_TEMPLATES_COUNT)
    if not count:
        return ()
    return parse_templates(bridge.read_range(bridge.read32(events + EVENTS_OBJECTS), count * TEMPLATE_SIZE), count)


_THINGS: dict[tuple[str, str], frozenset[tuple[int, int]]] = {}


def rom_things(bridge, profile, key: str) -> frozenset[tuple[int, int]]:
    """The tiles of map ``key`` the ROM puts anything on: its object templates (whatever their flags), its signs and
    other bg events and its warps (WP7.83, ``Explorer.blank_sides``), cached for the process."""
    ck = (profile.game_code, key)
    if ck not in _THINGS:
        header = header_of(bridge, profile, key)
        events = bridge.read32(header + HEADER_EVENTS)
        tiles = {(t.x, t.y) for t in rom_templates(bridge, header)} | {tile for tile, _ in _map_warps(bridge, profile, key)}
        count = bridge.read8(events + EVENTS_BG_COUNT)
        if count:
            data = bridge.read_range(bridge.read32(events + EVENTS_BG), count * BG_EVENT_SIZE)
            tiles |= {struct.unpack_from("<HH", data, i * BG_EVENT_SIZE) for i in range(count)}
        _THINGS[ck] = frozenset(tiles)
    return _THINGS[ck]


def blocking(templates, flags: bytes, temp_clear: bool) -> frozenset[tuple[int, int]]:
    """The template tiles of the still objects standing (module docstring, "Objects"): flag 0, or clear in
    ``flags`` (a temporary flag counts as clear when ``temp_clear``; a flag past ``flags`` as clear, as
    ``pathfind.read_unloaded`` reads it)."""
    return frozenset(standing(templates, flags, temp_clear))


def standing(templates, flags: bytes, temp_clear: bool) -> dict[tuple[int, int], Template]:
    """``blocking``'s tiles, each with the template that stands there (the first, when two share a tile)."""
    out: dict[tuple[int, int], Template] = {}
    for t in templates:
        if not t.still:
            continue
        f = t.flag
        if f and not (temp_clear and f <= TEMP_FLAGS_END) and f < len(flags) * 8 and flags[f >> 3] >> (f & 7) & 1:
            continue                    # hidden: the game does not spawn it
        out.setdefault((t.x, t.y), t)
    return out


class ObjectState:
    """The still objects standing on each map now, from one reading of the save block per emulator frame
    (``frame_count``; ``refresh`` after a state was loaded or RAM written without a step)."""

    def __init__(self, bridge, profile):
        self.bridge, self.profile = bridge, profile
        self._rom: dict[str, tuple[Template, ...]] = {}
        self._frame: object = None
        self._snap: tuple | None = None
        self._blocking: dict[str, dict] = {}
        self._tiles: dict[str, tuple[dict, frozenset]] = {}
        self._live: tuple | None = None
        self._live_for: object = None
        self.remembered: dict[str, tuple | None] = {}
        """By map key: its blocks as the game held them the last time the player was on it (``live``), None when they
        were the layout's (WP7.64). Another map's parts are computed from these, so a place reads as the same parts
        from inside and from elsewhere: Silph Co.'s floors, whose doors a script sets on every load, were one place
        seen from the next floor and three parts on it, and go_to never counted the player as arrived."""
        self.arrival: dict[str, tuple | None] = {}
        """By map key: its blocks at the first reading of the player's first visit, or of the first one after its scene
        values went back to 0 (``reset``), as ``remembered`` (WP7.76; until WP7.77 of the latest visit)."""
        self.reset: set[str] = set()
        """Maps whose ``VAR_MAP_SCENE_*`` the game set back to 0 since the player was last on them (``scenes_reset``):
        their own scripts set their blocks again on the next entry as on an entry with the scene at 0, which the
        blocks of the latest arrival show, not the blocks last seen (WP7.76)."""
        self._visit: str | None = None

    def refresh(self) -> None:
        self._frame = None

    def scenes_reset(self, keys) -> None:
        """The game set the scene values of maps ``keys`` back to 0 (``adapter._scenes_reset``, WP7.76): from now until
        the player is on one of them again its parts are computed with the blocks of its latest arrival. Luna's
        Victory Road 1F stairs (3,2) read "leads to Victory Road - 2F (west part)" until the player opened 2F's
        barrier (13,10..11) and left, and "(middle part)" from then on (T40671 to T41100), while every arrival at
        (1,9) read "west part": Route 23 sets 2F's scene var to 0, and 2F's own script closes the barrier again."""
        self.reset |= {k for k in keys if k in self.arrival}

    def closed_by_reset(self, key: str) -> list[tuple[int, int]]:
        """The tiles of map ``key`` open when the player last saw it and blocked in its blocks with the scene at 0
        (``arrival``), for a map of ``reset`` (WP7.77)."""
        from harness.gen3.ground import changes
        if key not in self.reset or key not in self.remembered:
            return []
        ground = _ground(self.bridge, self.profile, key)
        if ground is None:
            return []
        rom = ground[0].grid.blocks
        left, base = (tuple(tuple(r) for r in rom) if rows is None else rows
                      for rows in (self.remembered[key], self.arrival.get(key)))
        return changes(left, base)[1]

    def _snapshot(self) -> tuple:
        counter = getattr(self.bridge, "frame_count", None)
        frame = counter() if callable(counter) else None
        if self._snap is not None and self._frame is not None and frame == self._frame:
            return self._snap
        b, p = self.bridge, self.profile
        sb1 = b.read32(p.symbol("gSaveBlock1Ptr"))
        group, num = struct.unpack("<bb", b.read_range(sb1 + SB1_LOCATION, 2))
        flags = b.read_range(sb1 + SB1_FLAGS, NUM_FLAG_BYTES)
        events = b.read32(p.symbol("gMapHeader") + HEADER_EVENTS)
        count = min(b.read8(events + EVENTS_OBJECT_COUNT), OBJECT_EVENT_TEMPLATES_COUNT) if events else 0
        raw = b.read_range(sb1 + SB1_OBJECT_EVENT_TEMPLATES, count * TEMPLATE_SIZE) if count else b""
        if raw:
            raw = _live_boulders(b, p, raw, count, group, num)
        xs, ys, grid = struct.unpack("<iiI", b.read_range(p.symbol("VMap"), 12))
        width, height = xs - 15, ys - 14
        ok = 0 < width and 0 < height and xs * height <= LIVE_GRID_CELLS and grid
        cells = b.read_range(grid + 2 * MAP_OFFSET * xs, 2 * xs * height) if ok else b""
        snap = (f"{group}.{num}", flags, raw, count, (xs, width, height, cells))
        if snap != self._snap:
            self._snap = snap
            self._blocking = {}
        self._frame = frame
        return self._snap

    @property
    def version(self) -> tuple:
        """Changes whenever the state the object tiles come from changes, or the current map's blocks do."""
        key, flags, raw, count, live = self._snapshot()
        return (key, hash(flags), hash(raw), count, hash(live), hash(frozenset(self.reset)))

    def live(self, key: str) -> tuple[tuple[int, ...], ...] | None:
        """The blocks of map ``key`` as the game holds them now (``VMap``), when ``key`` is the current map and
        they differ from the layout's in the ROM (a script's ``setmetatile``: the Pokémon Mansion's gates, the
        Silph Co. doors), else None (WP7.61). Before, parts came from the layout alone, and after a Mansion
        switch "no way you have used reaches the south-east part" stood beside "stairs (18,18) ... 17 steps
        from here" (the Codex Astra game of Dec 8, 2026, T2187 to T2189)."""
        snap = self._snapshot()
        cur, (xs, width, height, cells) = snap[0], snap[4]
        if key != cur:
            if key in self.reset:
                return self.arrival.get(key)        # the blocks the scene at 0 gives (WP7.76)
            return self.remembered.get(key)
        if not cells:
            return None
        if self._live_for is snap:
            return self._live
        rows = tuple(struct.unpack_from(f"<{width}H", cells, 2 * (j * xs + MAP_OFFSET)) for j in range(height))
        ground = _ground(self.bridge, self.profile, key)
        rom = ground[0].grid.blocks if ground is not None else None
        same = rom is not None and len(rom) == height and all(tuple(r) == row for r, row in zip(rom, rows))
        self._live, self._live_for = (None if same or rom is None else rows), snap
        self.remembered[key] = self._live
        if self._visit != key:                       # the first reading of a visit (WP7.76)
            self._visit = key
            # WP7.77: an arrival with no reset since the one before finds what the player opened still open (back down
            # Victory Road 1F's stairs): the blocks of the scene at 0 stay those of that earlier arrival
            if key not in self.arrival or key in self.reset:
                self.arrival[key] = self._live
        self.reset.discard(key)
        return self._live

    def held(self, key: str) -> bool:
        """The game's blocks of map ``key`` are known: it is the current map, or the player saw it (``remembered``,
        None for the layout's own blocks)."""
        return key == self._snapshot()[0] or key in self.remembered

    def remembered_json(self) -> dict[str, list[list[int]]]:
        """``remembered`` as each map's blocks that differ from its layout, ``[x, y, block]`` (for the exploration
        memory's sidecar, WP7.64); a map held as the layout is ``[]`` (WP7.65: "Since you were last here" needs to
        know that the barrier was open when the player left, which is the layout in Victory Road)."""
        return self._diffs(self.remembered.items())

    def _diffs(self, items) -> dict[str, list[list[int]]]:
        out = {}
        for key, rows in sorted(items):
            if rows is None:
                out[key] = []
                continue
            ground = _ground(self.bridge, self.profile, key)
            if ground is None:
                continue
            rom = ground[0].grid.blocks
            out[key] = [[x, y, b] for y, row in enumerate(rows) for x, b in enumerate(row)
                        if y >= len(rom) or x >= len(rom[y]) or rom[y][x] != b]
        return out

    def _undiff(self, key: str, cells) -> tuple | None | bool:
        """The rows ``_diffs`` gave ``cells`` for; None for the layout's; False when the layout cannot be read."""
        if not cells:
            return None
        ground = _ground(self.bridge, self.profile, str(key))
        if ground is None:
            return False
        rows = [list(r) for r in ground[0].grid.blocks]
        for x, y, b in cells:
            if 0 <= y < len(rows) and 0 <= x < len(rows[y]):
                rows[y][x] = int(b)
        return tuple(tuple(r) for r in rows)

    def load_remembered(self, data: dict | None) -> None:
        """Take ``remembered_json`` back (the saved state's record wins; the current map is read live anyway)."""
        for key, cells in (data or {}).items():
            rows = self._undiff(key, cells)          # None: held as the layout (WP7.65)
            if rows is not False:
                self.remembered[str(key)] = rows
                self.arrival[str(key)] = rows        # unless ``load_arrival`` knows better (WP7.77)

    def arrival_json(self) -> dict[str, list[list[int]]]:
        """``arrival`` as ``remembered_json`` gives blocks, for the maps whose blocks have changed since (WP7.77: the
        exploration sidecar's ``arrival_blocks``)."""
        return self._diffs((k, rows) for k, rows in self.arrival.items()
                           if k in self.remembered and self.remembered[k] != rows)

    def load_arrival(self, data: dict | None) -> None:
        """Take ``arrival_json`` back, after ``load_remembered``."""
        for key, cells in (data or {}).items():
            rows = self._undiff(key, cells)
            if rows is not False:
                self.arrival[str(key)] = rows

    def boulders(self, key: str) -> dict[int, tuple[tuple[int, int], tuple[int, int]]]:
        """Local id -> (tile now, the tile it starts on) of each Strength boulder of the current map ``key`` that is
        not hidden: the live object's tile, or the save block's template where it is not loaded; the start from
        the ROM's template (WP7.77). Empty for another map."""
        from harness.gen3.pathfind import BOULDER_GFX
        cur, flags, raw, count, _ = self._snapshot()
        if key != cur:
            return {}
        now = {t.local_id: (t.x, t.y) for t in parse_templates(raw, count)
               if t.gfx == BOULDER_GFX and not (t.flag and t.flag < len(flags) * 8 and flags[t.flag >> 3] >> (t.flag & 7) & 1)}
        if not now:
            return {}
        if key not in self._rom:
            self._rom[key] = rom_templates(self.bridge, header_of(self.bridge, self.profile, key))
        return {t.local_id: (now[t.local_id], (t.x, t.y)) for t in self._rom[key] if t.local_id in now}

    def loaded(self, local_id: int) -> bool:
        """Object ``local_id`` of the current map is loaded now (item 129): the game drops one that is out of view."""
        from harness.gen3.tilemap import OBJ_FLAGS0, OBJ_LOCAL_ID, OBJ_MAP_GROUP, OBJ_MAP_NUM, OBJECT_EVENT_SIZE
        from harness.gen3.tilemap import OBJECT_EVENTS_COUNT
        group, num = (int(n) & 0xFF for n in self._snapshot()[0].split("."))
        objects = self.bridge.read_range(self.profile.symbol("gObjectEvents"), OBJECT_EVENT_SIZE * OBJECT_EVENTS_COUNT)
        return any(objects[o + OBJ_FLAGS0] & 1 and objects[o + OBJ_LOCAL_ID] == local_id
                   and (objects[o + OBJ_MAP_GROUP], objects[o + OBJ_MAP_NUM]) == (group, num)
                   for o in range(0, len(objects), OBJECT_EVENT_SIZE))

    def home_of(self, key: str, local_id: int) -> tuple[int, int] | None:
        """The tile the ROM's template starts object ``local_id`` of map ``key`` on (WP8.60)."""
        if key not in self._rom:
            self._rom[key] = rom_templates(self.bridge, header_of(self.bridge, self.profile, key))
        return next(((t.x, t.y) for t in self._rom[key] if t.local_id == local_id), None)

    def reset_json(self) -> dict[str, list[list[int]]]:
        """The maps of ``reset`` with the blocks of their latest arrival, as ``remembered_json`` gives blocks (WP7.76:
        the exploration sidecar's ``scene_reset``)."""
        return self._diffs((k, self.arrival.get(k)) for k in self.reset if k in self.arrival)

    def load_reset(self, data: dict | None) -> None:
        """Take ``reset_json`` back."""
        for key, cells in (data or {}).items():
            rows = self._undiff(key, cells)
            if rows is not False:
                self.arrival[str(key)] = rows
                self.reset.add(str(key))

    def blocking(self, key: str) -> frozenset[tuple[int, int]]:
        """The tiles of the still objects standing on map ``key`` now."""
        found = self.standing(key)
        tiles = self._tiles.get(key)
        if tiles is None or tiles[0] is not found:
            tiles = self._tiles[key] = (found, frozenset(found))
        return tiles[1]

    def standing(self, key: str) -> dict[tuple[int, int], Template]:
        """``blocking``'s tiles with the template standing on each (WP7.71: what stands between two parts)."""
        cur, flags, raw, count, _ = self._snapshot()
        found = self._blocking.get(key)
        if found is not None:
            return found
        if key == cur:
            found = standing(parse_templates(raw, count), flags, temp_clear=False)
        else:
            if key not in self._rom:
                try:
                    self._rom[key] = rom_templates(self.bridge, header_of(self.bridge, self.profile, key))
                except Exception:       # a map that does not exist
                    self._rom[key] = ()
            found = standing(self._rom[key], flags, temp_clear=True)
        self._blocking[key] = found
        return found


def _live_boulders(bridge, profile, raw: bytes, count: int, group: int, num: int) -> bytes:
    """The current map's templates with each Strength boulder that is loaded now at its live tile
    (``gObjectEvents[i].currentCoords``; WP7.74). A push moves the object, not its template (the game puts the
    boulders back at their templates on the next load of the map), so until Dec 12, 2026 the parts, the walks'
    "the boulder at (19,15) closes the way" and go_to's refusals named the tile a boulder had been pushed off
    (Terra T7030, T7774, T8224 in Victory Road 3F)."""
    from harness.gen3.pathfind import BOULDER_GFX
    from harness.gen3.tilemap import OBJ_CURRENT, OBJ_LOCAL_ID, OBJECT_EVENT_SIZE
    from harness.gen3.tilemap import OBJ_MAP_GROUP, OBJ_MAP_NUM, OBJ_FLAGS0, OBJECT_EVENTS_COUNT
    boulders = [i for i in range(count) if raw[i * TEMPLATE_SIZE + TEMPLATE_GRAPHICS_ID] == BOULDER_GFX]
    if not boulders:
        return raw
    objects = bridge.read_range(profile.symbol("gObjectEvents"), OBJECT_EVENT_SIZE * OBJECT_EVENTS_COUNT)
    live: dict[int, tuple[int, int]] = {}
    for k in range(OBJECT_EVENTS_COUNT):
        o = k * OBJECT_EVENT_SIZE
        if objects[o + OBJ_FLAGS0] & 1 and (objects[o + OBJ_MAP_GROUP], objects[o + OBJ_MAP_NUM]) == \
                (group & 0xFF, num & 0xFF):
            cx, cy = struct.unpack_from("<hh", objects, o + OBJ_CURRENT)
            live[objects[o + OBJ_LOCAL_ID]] = (cx - MAP_OFFSET, cy - MAP_OFFSET)
    out = bytearray(raw)
    for i in boulders:
        tile = live.get(raw[i * TEMPLATE_SIZE + TEMPLATE_LOCAL_ID])
        if tile is not None:
            struct.pack_into("<hh", out, i * TEMPLATE_SIZE + TEMPLATE_X, *tile)
    return bytes(out)


def _map_warps(bridge, profile, key: str) -> list:
    ck = (profile.game_code, key)
    if ck not in _WARPS:
        try:
            _WARPS[ck] = read_warps(bridge, header_of(bridge, profile, key))
        except Exception:
            _WARPS[ck] = []
    return _WARPS[ck]


def warp_tile(bridge, profile, key: str, warp_id: int) -> tuple[int, int] | None:
    """The tile of warp ``warp_id`` of map ``key`` (ROM)."""
    warps = _map_warps(bridge, profile, key)
    return warps[warp_id][0] if 0 <= warp_id < len(warps) else None


def same_map_warps(bridge, profile, key: str) -> dict[tuple[int, int], tuple[int, int]]:
    """Warp tile -> the tile it puts the player on, for each warp event of map ``key`` whose destination is
    ``key`` itself (ROM): the warp pads of Silph Co. and the Saffron City Gym (WP7.64). Such a warp moves the
    player with no change of map, so the walks, the exploration memory and ``go_to`` read it apart from the
    warps that change map."""
    out = {}
    for tile, dest in _map_warps(bridge, profile, key):
        if dest is not None and dest[0] == key:
            there = warp_tile(bridge, profile, key, dest[1])
            if there is not None and there != tile:
                out[tuple(tile)] = there
    return out


def warp_dest(bridge, profile, key: str, tile: tuple[int, int]) -> str | None:
    """The map the warp event at ``tile`` of map ``key`` leads to (ROM), None for no warp there or a dynamic one
    (WP7.78, ``explore.Explorer._came``: a warp arrived on need not lead back)."""
    return next((dest[0] for t, dest in _map_warps(bridge, profile, key) if t == tuple(tile) and dest is not None), None)


def dynamic_warps(bridge, profile, key: str) -> frozenset[tuple[int, int]]:
    """The tiles of map ``key``'s warp events whose destination is ``MAP_DYNAMIC`` (ROM): an elevator's door, which
    leads wherever the game set last (the floor chosen inside, ``SetDynamicWarp``), so no fixed place (WP7.64)."""
    return frozenset(tuple(tile) for tile, dest in _map_warps(bridge, profile, key) if dest is None)


MAX_SEALED = 40
"""Ground more pieces than this lead into is never taken for sealed (``_sealed``)."""


def _sealed(source, key: str) -> frozenset[tuple[int, int]]:
    """The tiles of map ``key`` that no way leads to (``PartsBook.sealed``), from ``source`` (a map's ``MapParts`` with
    Surf and no objects). From each piece of ground (``MapParts.pieces``) the ways into it are followed back: the walks
    that lead into it (``leads_in``) and the tiles across the map edges around it. It is sealed when they end after at most
    ``MAX_SEALED`` pieces with no warp event on or beside any of them (a warp's arrival is a warp event of its own, so
    none leads in). Conservative: one door beside any of them is enough for "not sealed"."""
    pieces: dict[str, dict[int, list[tuple[int, int]]]] = {}

    def tiles_of(k: str, c: int) -> list[tuple[int, int]]:
        if k not in pieces:
            found: dict[int, list[tuple[int, int]]] = {}
            for t, cs in source(k).pieces.items():
                for n in cs:
                    found.setdefault(n, []).append(t)
            pieces[k] = found
        return pieces[k].get(c, [])

    home = source(key)
    if home is None or not home.connections:
        return frozenset()
    known: dict[tuple[str, int], bool] = {}
    for start in sorted({(key, c) for cs in home.pieces.values() for c in cs}):
        if start in known:
            continue
        seen, todo, shut = {start}, [start], True
        while todo and shut:
            k, c = todo.pop()
            mp = source(k)
            ways = {(k, n) for n in mp.leads_in.get(c, ())}
            for x, y in tiles_of(k, c):
                if any(t in mp.warps for t in ((x, y), *((x + dx, y + dy) for dx, dy in _NEIGHBOURS))):
                    shut = False
                    break
                for side, at_rim in (("left", x == 0), ("right", x == mp.width - 1), ("up", y == 0),
                                     ("down", y == mp.height - 1)):
                    over = mp.across(side, (x, y), source) if at_rim and side in mp.connections else None
                    if over is not None:
                        ways |= {(over[0], n) for n in source(over[0]).pieces.get(tuple(over[1]), ())}
            shut = shut and not any(known.get(w) is False for w in ways)
            new = ways - seen
            seen |= new
            todo += new
            shut = shut and len(seen) <= MAX_SEALED
        known.update(dict.fromkeys(seen, True) if shut else {start: False})
    open_ = {c for (k, c), shut in known.items() if k == key and not shut}
    return frozenset(t for t, cs in home.pieces.items() if not open_.intersection(cs))


# --- the book the exploration memory and go_to read -------------------------------------------

class PartsBook:
    """The parts of every map (``source(key)``: the ROM's, or made up in tests) and where a way out leads,
    for the exploration memory and ``go_to``. ``Explorer.parts`` holds one; None (the default) leaves every
    map one place, as before WP7.43."""

    def __init__(self, source: Callable[[str], MapParts | None],
                 lead: Callable[[str, tuple[int, int], str | None], tuple[str, tuple[int, int]] | None] | None = None,
                 objects: ObjectState | None = None,
                 pads: Callable[[str], dict] | None = None, dynamic: Callable[[str], frozenset] | None = None,
                 counters: Callable[[str], frozenset | None] | None = None,
                 ground: Callable[[str], MapParts | None] | None = None,
                 standing: Callable[[str], dict] | None = None,
                 without: Callable[[str, frozenset], MapParts | None] | None = None,
                 thing: Callable[[str, tuple[int, int]], str | None] | None = None,
                 moved: Callable[[str, frozenset], MapParts | None] | None = None,
                 warp_to: Callable[[str, tuple[int, int]], str | None] | None = None,
                 swum: Callable[[str], MapParts | None] | None = None,
                 slopes: Callable[[str], frozenset] | None = None,
                 things: Callable[[str], frozenset] | None = None):
        self._source = source
        self._slopes = slopes
        """Map key -> its slope tiles (``rom_slopes``, WP7.83), or None (made-up parts)."""
        self._things = things
        """Map key -> the tiles something is put on (``rom_things``, WP7.83), or None (made-up parts)."""
        self._swum = swum
        """Map key -> its ground with every shore open to Surf and no object closing a tile (WP7.82, ``sealed``), or
        None (made-up parts)."""
        self._seals: dict[str, tuple[dict[str, tuple], frozenset[tuple[int, int]]]] = {}
        """Map key -> (the blocks of each map read for it, ``sealed_tiles``)."""
        self._warp_to = warp_to
        """(map key, warp tile) -> the map that warp leads to (``warp_dest``, WP7.78)."""
        self._moved = moved
        """(map key, tiles closed by objects) -> the map's parts with exactly those object tiles closed (WP7.73:
        a boulder pushed elsewhere, ``_push_clears``), or None (no such test)."""
        self._counters = counters
        self._lead = lead
        self.objects = objects
        self._pads = pads
        self._dynamic = dynamic
        self._ground_of = ground
        """Map key -> its parts with no object closing a tile (WP7.71), or None (made-up parts)."""
        self._standing = standing
        """Map key -> {tile: what stands there} of the still objects standing now (WP7.71)."""
        self._without = without
        """(map key, object tiles) -> the map's parts with those objects gone (WP7.71)."""
        self._thing = thing
        """(map key, tile) -> the word for the still object standing there ("small tree"), or None."""
        self._split_memo: dict = {}
        self.surf = False
        """The party can Surf now (the adapter sets it from each reading, WP7.64): the parts of every map are then
        computed with water as ground (``rom_parts``)."""
        """Where the tiles of the objects standing come from (``from_rom``), or None (made-up parts)."""

    @property
    def version(self):
        """Changes whenever a map's parts may have changed (the objects standing, WP7.55); ``PlaceGuide`` keeps
        its ways while it stays the same."""
        return (self.objects.version if self.objects is not None else 0, self.surf)

    def refresh(self) -> None:
        """Read the objects standing again at the next use (after a state was loaded, or RAM written)."""
        if self.objects is not None:
            self.objects.refresh()

    @classmethod
    def from_rom(cls, bridge, profile) -> "PartsBook":
        objects = ObjectState(bridge, profile)
        book: PartsBook | None = None

        def source(key: str) -> MapParts | None:
            return rom_parts(bridge, profile, key, objects.blocking(key), objects.live(key),
                             surf=book is not None and book.surf, held=objects.held(key))

        def lead(key: str, tile: tuple[int, int], side: str | None) -> tuple[str, tuple[int, int]] | None:
            mp = source(key)
            if mp is None:
                return None
            if side is not None:
                return mp.across(side, tile, source)
            found = mp.warps.get(tuple(tile))
            if found is None:
                return None
            dest_key, warp_id = found
            there = warp_tile(bridge, profile, dest_key, warp_id)
            return (dest_key, there) if there is not None else None
        def ground(key: str) -> MapParts | None:
            return rom_parts(bridge, profile, key, frozenset(), objects.live(key), surf=book is not None and book.surf,
                             held=objects.held(key))

        def without(key: str, gone: frozenset) -> MapParts | None:
            return rom_parts(bridge, profile, key, objects.blocking(key) - gone, objects.live(key),
                             surf=book is not None and book.surf, held=objects.held(key))

        def moved(key: str, closed: frozenset) -> MapParts | None:
            return rom_parts(bridge, profile, key, frozenset(closed), objects.live(key),
                             surf=book is not None and book.surf, held=objects.held(key))

        def thing(key: str, tile: tuple[int, int]) -> str | None:
            t = objects.standing(key).get(tuple(tile))
            if t is None:
                return None
            from harness.gen3.tilemap import object_word
            try:
                return object_word(bridge, profile, t.gfx)[0]
            except Exception:       # a made-up profile with no field tables
                return None
        book = cls(source, lead, objects, lambda key: same_map_warps(bridge, profile, key),
                   lambda key: dynamic_warps(bridge, profile, key), lambda key: rom_counters(bridge, profile, key),
                   ground=ground, standing=objects.standing, without=without, thing=thing, moved=moved,
                   warp_to=lambda key, tile: warp_dest(bridge, profile, key, tile),
                   swum=lambda key: rom_parts(bridge, profile, key, frozenset(), objects.live(key), surf=True,
                                              held=objects.held(key)),
                   slopes=lambda key: rom_slopes(bridge, profile, key),
                   things=lambda key: rom_things(bridge, profile, key))
        return book

    @classmethod
    def from_maps(cls, maps: dict[str, MapParts],
                  leads: dict[tuple[str, tuple[int, int]], tuple[str, tuple[int, int]]] | None = None,
                  terrains: dict[str, tuple[Terrain, dict[tuple[int, int], str]]] | None = None) -> "PartsBook":
        """Made-up parts (tests): ``leads`` maps (map, exit tile) to (map, tile arrived on); a lead to the same map
        is a warp pad (``pads``). ``terrains`` (WP7.71): by map, its ground and the still objects standing on it
        ({tile: word}); such a map's parts are computed with those objects closing their tiles, as from the ROM."""
        leads = leads or {}
        terrains = terrains or {}

        def pads(key: str) -> dict:
            return {tile: there for (k, tile), (dest, there) in leads.items() if k == key and dest == key}

        def without(key: str, gone: frozenset = frozenset()) -> MapParts | None:
            if key not in terrains:
                return maps.get(key)
            terrain, things = terrains[key]
            return compute_parts(key, terrain, fixed=frozenset(things) - gone)

        def ground(key: str) -> MapParts | None:
            return compute_parts(key, terrains[key][0]) if key in terrains else None

        def moved(key: str, closed: frozenset) -> MapParts | None:
            return compute_parts(key, terrains[key][0], fixed=frozenset(closed)) if key in terrains else None
        return cls(without, lambda key, tile, side: leads.get((key, tuple(tile))), pads=pads, ground=ground,
                   standing=lambda key: dict(terrains[key][1]) if key in terrains else {}, without=without,
                   thing=lambda key, tile: terrains[key][1].get(tuple(tile)) if key in terrains else None,
                   moved=moved, warp_to=lambda key, tile: (leads.get((key, tuple(tile))) or (None,))[0])

    def warp_to(self, key: str, tile: tuple[int, int]) -> str | None:
        """The map the warp at ``tile`` of map ``key`` leads to (ROM), or None (no warp, a dynamic one, unknown)."""
        return self._warp_to(key, tuple(tile)) if self._warp_to is not None else None

    def pads(self, key: str) -> dict[tuple[int, int], tuple[int, int]]:
        """``same_map_warps`` of map ``key`` (WP7.64): {} for made-up parts, or when it cannot be read."""
        return self._pads(key) if self._pads is not None else {}

    def counters(self, key: str) -> frozenset[tuple[int, int]] | None:
        """``rom_counters`` of map ``key`` (WP7.67); None for made-up parts, or when it cannot be read."""
        return self._counters(key) if self._counters is not None else None

    def dynamic(self, key: str) -> frozenset[tuple[int, int]]:
        """``dynamic_warps`` of map ``key`` (WP7.64): an elevator's door; empty for made-up parts."""
        return self._dynamic(key) if self._dynamic is not None else frozenset()

    def of(self, key: str) -> MapParts | None:
        """The map's parts when it has two or more (no walk joins all of it), else None."""
        mp = self._source(key)
        return mp if mp is not None and mp.many else None

    # -- ground nothing leads to (WP7.82) ---------------------------------------------------------

    def sealed(self, key: str, tile: tuple[int, int]) -> bool:
        """``tile`` of map ``key`` is ground that no way from anywhere leads to, by walking or by Surf, with every object
        gone (``_sealed``), or a tile beside only such ground. The sea past the rocks of Vermilion City, Routes 6, 11, 16, 17 and 18,
        which the screen shows and the parts line had named as places to reach (Terra T24465 to T25150: "Route 17 has
        another part, the east part, that no way you have used reaches" 25 times, and a goal to explore Vermilion City's
        "west part"). False for made-up parts."""
        found = self.sealed_tiles(key)
        if not found or tuple(tile) in found:
            return bool(found)
        ground = self._swum(key).pieces
        x, y = tile
        beside = [t for dx, dy in _NEIGHBOURS if (t := (x + dx, y + dy)) in ground]
        return (x, y) not in ground and bool(beside) and all(t in found for t in beside)

    def sealed_tiles(self, key: str) -> frozenset[tuple[int, int]]:
        """``_sealed`` of map ``key``, kept while the blocks of the maps it was found from stay the same."""
        if self._swum is None:
            return frozenset()

        def state(k: str) -> tuple:
            return (self.objects.live(k), self.objects.held(k)) if self.objects is not None else ()
        kept = self._seals.get(key)
        if kept is not None and all(state(k) == was for k, was in kept[0].items()):
            return kept[1]
        read: dict[str, tuple] = {}

        def source(k: str) -> MapParts | None:
            if k not in read:
                read[k] = state(k)
            return self._swum(k)
        tiles = _sealed(source, key)
        self._seals[key] = (read, tiles)
        return tiles

    def no_stop(self, key: str) -> frozenset[tuple[int, int]]:
        """The tiles of map ``key`` no walk ends on though the ground looks walkable: those nothing leads to
        (``sealed_tiles``) and the Cycling Road's slope (``rom_slopes``), WP7.83."""
        return self.sealed_tiles(key) | (self._slopes(key) if self._slopes is not None else frozenset())

    def anything(self, key: str) -> frozenset[tuple[int, int]] | None:
        """Every tile of map ``key`` that is ground to stand on (also by Surf, with no object closing one) or that the
        ROM puts something on (``rom_things``); None when that cannot be told (made-up parts), WP7.83."""
        if self._things is None or self._swum is None:
            return None
        mp = self._swum(key)
        return None if mp is None else frozenset(mp.pieces) | self._things(key)

    def ground_of(self, key: str, part: int) -> frozenset[tuple[int, int]]:
        """The tiles of ``part`` of map ``key`` (of the parts of the moment) but the sealed ones (WP7.82): the sea beside
        Route 18's road, from which one could land on it, is counted to that part and nobody ever swims there."""
        return self.raw(key).parts[part].tiles - self.sealed_tiles(key)

    # -- what the objects standing now close (WP7.71) -------------------------------------------

    def raw(self, key: str) -> MapParts | None:
        """The map's parts with the objects standing now, of one part too (``of`` says None then)."""
        return self._source(key)

    def ground(self, key: str) -> MapParts | None:
        """The map's parts with no object closing a tile: its ground alone (None for made-up parts)."""
        return self._ground_of(key) if self._ground_of is not None else None

    def closed(self, key: str, tile: tuple[int, int], kind: str | None = None) -> bool:
        """The way out of ``kind`` at ``tile`` (kind None: the tile itself, or a neighbour for stairs) is used from
        ground that no part holds now, while the map's ground alone puts it in a part: a still object standing now
        shuts that ground off (Route 9's west edge behind the small tree (2,8), whose strip of 4 tiles is too small to
        be a part of its own)."""
        raw = self.raw(key)
        if raw is None or self._ground_of is None:
            return False
        if (raw.exit_part(kind, tuple(tile)) if kind else raw.near(tuple(tile))) is not None:
            return False                # held by a part: nothing to check (the ground is read only when needed)
        g = self.ground(key)
        return g is not None and (g.exit_part(kind, tuple(tile)) if kind else g.near(tuple(tile))) is not None

    def nook(self, key: str, kind: str | None, tile: tuple[int, int]) -> int | None:
        """``MapParts.nook`` with the objects standing now, only where the map's ground alone has no part either (else
        an object shuts it off, which ``closed`` is for). None for made-up parts without ground of their own."""
        raw = self.raw(key)
        n = raw.nook(kind, tuple(tile)) if raw is not None and raw.nooks else None
        if n is None:
            return None
        g = self.ground(key)
        return n if g is None or g.nook(kind, tuple(tile)) is not None else None

    def arrival(self, key: str, tile: tuple[int, int], kind: str, direction: str | None) -> tuple[str, tuple[int, int]] | None:
        """(map, tile arrived on) of the way out at ``tile`` of map ``key`` (the ROM's warp or connection), or None."""
        if self._lead is None:
            return None
        return self._lead(key, tuple(tile), direction if kind == "edge" else None)

    def past(self, key: str, stops: frozenset[tuple[int, int]], front) -> frozenset[tuple[int, int]]:
        """The ground of map ``key`` that a walk from the tiles ``front`` comes to only over ``stops`` (a scripted stop
        that turns everybody back, ``stopwatch.turns_back``, WP7.83), with the objects standing now, however small:
        Vermilion City's pier is 3 tiles, (22..24,34). Empty for made-up parts with no ground of their own."""
        raw = self.raw(key)
        if raw is None or self._moved is None or not raw.pieces:
            return frozenset()
        things = frozenset(self._standing(key)) if self._standing is not None else frozenset()
        cut = self._moved(key, things | frozenset(stops))
        if cut is None:
            return frozenset()
        return frozenset(raw.walked_from(front) - cut.walked_from(front) - frozenset(stops))

    def use_tile(self, key: str, tile: tuple[int, int], kind: str | None = None) -> tuple[int, int] | None:
        """The ground tile a way out at ``tile`` is used from (the tile below a door; the tile, or a neighbour that is
        ground, for anything else), by the map's ground alone; None when none is."""
        g = self.ground(key)
        if g is None:
            return None
        x, y = tile
        if kind == "door":
            return (x, y + 1) if g.part_of((x, y + 1)) is not None else None
        if g.part_of((x, y)) is not None:
            return (x, y)
        for dx, dy in _NEIGHBOURS:
            if g.part_of((x + dx, y + dy)) is not None:
                return (x + dx, y + dy)
        return None

    def split_by(self, key: str, a: tuple[int, int], b: tuple[int, int]) -> tuple[tuple[int, int], ...] | None:
        """The tiles of the still objects standing now that keep the ground tiles ``a`` and ``b`` of map ``key``
        apart, when the map's ground alone joins them (a walk each way) and taking those objects away joins them
        too; None otherwise (they are joined already, or the ground itself splits them: a wall, a ledge, water).
        The objects are those beside both sides (the parts of the moment, or ground no part holds), checked by
        computing the parts without them: the one nearest ``a`` when one alone opens the way, else all of them."""
        raw, g = self.raw(key), self.ground(key)
        if raw is None or g is None or self._standing is None:
            return None
        ga, gb = g.part_of(tuple(a)), g.part_of(tuple(b))
        if ga is None or ga != gb:
            return None
        ra, rb = raw.part_of(tuple(a)), raw.part_of(tuple(b))
        if ra is not None and ra == rb:
            return None
        version = self.version
        if self._split_memo.get("version") != version:
            self._split_memo = {"version": version}
        memo_key = (key, ra if ra is not None else tuple(a), rb if rb is not None else tuple(b))
        if memo_key in self._split_memo:
            return self._split_memo[memo_key]
        things = self._standing(key)
        found: list[tuple[int, int]] = []
        for t in sorted(things, key=lambda t: (t[1], t[0])):
            if g.part_of(t) != ga:
                continue
            sides = set()
            for dx, dy in _NEIGHBOURS:
                n = (t[0] + dx, t[1] + dy)
                if n in things or g.part_of(n) is None:
                    continue
                p = raw.part_of(n)
                sides.add(("part", p) if p is not None else ("none", n))
            parts_beside = {s for s in sides if s[0] == "part"}
            if len(parts_beside) >= 2 or (parts_beside and len(sides) > len(parts_beside)) \
                    or (not parts_beside and len(sides) >= 2):
                found.append(t)
        out: tuple[tuple[int, int], ...] | None = None
        if found and self._without is not None:
            def joined(gone) -> bool:
                mp = self._without(key, frozenset(gone))
                if mp is None:
                    return False
                pa, pb = mp.part_of(tuple(a)), mp.part_of(tuple(b))
                return pa is not None and pa == pb
            def pushed(t, gone) -> bool:
                # WP7.73: a boulder splits the parts only when a push from the player's side clears the way
                return not self.is_boulder(key, t) or self._push_clears(key, t, tuple(a), tuple(b), frozenset(gone))
            single = [t for t in found if joined({t}) and pushed(t, ())]
            if single:
                out = (min(single, key=lambda t: (abs(t[0] - a[0]) + abs(t[1] - a[1]), t[1], t[0])),)
            elif joined(found) and all(pushed(t, set(found) - {t}) for t in found):
                out = tuple(found)
        self._split_memo[memo_key] = out
        return out

    def is_boulder(self, key: str, tile: tuple[int, int]) -> bool:
        """The still object standing on ``tile`` of map ``key`` is a Strength boulder."""
        return self.thing_word(key, tile) == BOULDER_WORD

    def _push_clears(self, key: str, t: tuple[int, int], a: tuple[int, int], b: tuple[int, int],
                     gone: frozenset = frozenset()) -> bool:
        """Whether Strength pushes of the boulder on ``t`` from part ``a``'s side join ``a`` and ``b`` (WP7.73), with
        the other still objects standing (but those of ``gone``): the parts' own form of ``pathfind.push_clears``. A
        push needs the tile behind the boulder in the player's part (the parts computed with the boulder where it is)
        and the tile ahead bare ground of some part, no warp and no object; the player is then on the boulder's old
        tile. At most ``pathfind.PUSH_DEPTH`` pushes. Conservative: levels, closed edges and holes are not modelled, a
        tile in no part (a pocket of under ``MIN_PART_TILES``) takes no boulder. Victory Road 1F's (4,12) is only
        pushed into (4,11), where it still closes the one-tile gap: "joined only past the boulder" was not true."""
        g = self.ground(key)
        if g is None or self._moved is None:
            return False
        others = frozenset(self._standing(key)) - {t} - frozenset(gone)
        queue = [(t, a, 0)]
        seen = {(t, a)}
        while queue:
            q, p, n = queue.pop(0)
            mp = self._moved(key, others | {q})
            if mp is None:
                continue
            here = mp.part_of(p)
            if here is None:
                continue
            for dx, dy in _NEIGHBOURS:
                behind, ahead = (q[0] - dx, q[1] - dy), (q[0] + dx, q[1] + dy)
                if mp.part_of(behind) != here or ahead in others or g.part_of(ahead) is None or ahead in mp.warps:
                    continue
                after = self._moved(key, others | {ahead})
                if after is None:
                    continue
                pq, pb = after.part_of(q), after.part_of(b)
                if pq is not None and pq == pb:
                    return True
                if n + 1 < PUSH_DEPTH and pq is not None and (ahead, q) not in seen:
                    seen.add((ahead, q))
                    queue.append((ahead, q, n + 1))
        return False

    def thing_word(self, key: str, tile: tuple[int, int]) -> str | None:
        """The word for the still object standing on ``tile`` of map ``key`` ("small tree"), or None."""
        return self._thing(key, tuple(tile)) if self._thing is not None else None

    def lead_part(self, key: str, tiles, kind: str, direction: str | None, dest: str) -> int | None:
        """The part of map ``dest`` that the way out at ``tiles`` of map ``key`` leads into (a warp's
        destination, the tile across an edge), or None when ``dest`` is one place or it is not known."""
        there = self.of(dest)
        if there is None or self._lead is None:
            return None
        for t in tiles:
            found = self.arrival(key, t, kind, direction)
            if found is None and direction == THIN_ICE:
                found = (dest, tuple(t))
            if found is not None and found[0] == dest:
                p = there.near(found[1])
                if p is not None:
                    return p
        return None

    # -- what the model is told --------------------------------------------------------------

    def known(self, memory, key: str) -> list[int]:
        """The parts of map ``key`` with a tile the memory has seen (``MapMemory``), in order; [] when the
        map is one place. A part nothing leads to (``sealed``, WP7.82) is none unless the player stood in it."""
        mp = self.of(key)
        if mp is None or memory is None:
            return []
        return [p.index for p in mp.parts if not p.tiles.isdisjoint(memory.seen)
                and not (p.tiles <= self.sealed_tiles(key) and p.tiles.isdisjoint(memory.stood))]

    def shown(self, memory, key: str) -> MapParts | None:
        """The map's parts when two or more of them are known (the texts speak of parts), else None."""
        mp = self.of(key)
        return mp if mp is not None and len(self.known(memory, key)) >= 2 else None

    def word(self, memory, key: str, tile, kind: str | None = None) -> str | None:
        """``south part`` for the part of ``tile`` (a way out of ``kind``: the tile it is used from), when
        the texts speak of parts on this map and that part is known; else None."""
        mp = self.shown(memory, key)
        if mp is None:
            return None
        p = mp.exit_part(kind, tuple(tile)) if kind else mp.near(tuple(tile))
        return mp.parts[p].word if p is not None and p in self.known(memory, key) else None


# --- the words of the exploration memory's texts (``explore.py``) --------------------------------

def _guide(ex):
    """One ``PlaceGuide`` per memory, kept (its results are kept while the memory's links stay the same)."""
    from harness.gen3.places import PlaceGuide      # places.py imports explore.py, which imports this
    g = getattr(ex, "_parts_guide", None)
    if g is None or g.explorer is not ex:
        g = PlaceGuide(ex)
        ex._parts_guide = g
    return g


def units(ex, o) -> list[int | None]:
    """The places map memory ``o`` is spoken of as: [None] (one place), or its known parts."""
    book = getattr(ex, "parts", None)
    if book is None or book.shown(o, o.key) is None:
        return [None]
    return book.known(o, o.key)


def inside(ex, o, part: int | None):
    """None for a whole map, else a test ``(kind, tile) -> bool``: a way out of ``kind`` at ``tile`` is used
    from ``part`` (kind None: a person, thing or sign at ``tile``, by its own tile or a neighbour's)."""
    if part is None:
        return None
    mp = ex.parts.of(o.key)

    def test(kind: str | None, tile) -> bool:
        if kind and mp.pocket_exit(kind, tuple(tile)) is not None:
            return False            # no walk of the part leads to it (WP7.78)
        return (mp.exit_part(kind, tuple(tile)) if kind else mp.near(tuple(tile))) == part
    return test


def here_part(ex, key: str) -> int | None:
    """The part of map ``key`` the player stands in (the memory's last reading), or None."""
    return _guide(ex).node(key)[1]


def unit_name(ex, o, part: int | None, short=lambda n: n) -> str:
    """``B2F (south part)`` (with ``short``) or the map's name."""
    if part is None:
        return short(o.name)
    return f"{short(o.name)} ({ex.parts.of(o.key).parts[part].word})"


def unit_hops(ex, here: str, o, part: int | None) -> int | None:
    """Exits from where the player stands (map ``here``) to ``part`` of ``o`` (any part when None) over the
    ways used, or None when none reaches it."""
    found = _guide(ex).reached_parts(here).get(o.key)
    if not found:
        return None
    if part is None:
        return min(found.values())
    return found.get(part)


def past_reached(ex, here: str, key: str, i: int) -> bool:
    """The ways used lead, from where the player stands (map ``here``), to the ground past row ``i`` of
    ``Explorer.shut_ground[key]`` by another side (WP7.83)."""
    from harness.gen3.places import PAST
    return PAST - i in _guide(ex).reached_parts(here).get(key, {})


def shut_off(ex, here: str, o, part: int | None) -> bool:
    """No way used leads from where the player stands to ``part`` of ``o`` (any part when None) except past a stop that
    turns everybody back now (``Explorer.shut_ground``, WP7.83): the S.S. Anne once it has sailed."""
    return bool(ex.shut_ground) and unit_hops(ex, here, o, part) is None \
        and bool(_guide(ex).past_shut_to(here, {(o.key, part)} if part is not None else _guide(ex).nodes_of(o.key)))


BEEN_THERE = "you have been there, but no way you have used reaches it from here now"
"""Of a part of a place the player stood in that the ways used do not lead to as things are now (item 121). Holds the
words ``prompt._UNREACHED`` looks for."""


def stood_in(ex, key: str, part: int) -> bool:
    """The player has stood in ``part`` of map ``key`` (item 121)."""
    book, m = getattr(ex, "parts", None), ex.maps.get(key)
    mp = book.of(key) if book is not None and m is not None else None
    return mp is not None and 0 <= part < len(mp.parts) and not mp.parts[part].tiles.isdisjoint(getattr(m, "stood", ()))


def far_words(n: int | None, been: bool = False) -> str:
    """How a part of a place is reached: ``through 2 exits``, ``a walk from here leads into it``, ``not reached by any
    way you have used``, or ``BEEN_THERE`` for one the player stood in (item 134: "Elsewhere" said "not reached" of
    Icefall Cave - B1F's south-east part, T30236, beside "though you have been there" in the same game)."""
    if n is None and been:
        return BEEN_THERE
    if n is None:
        return "not reached by any way you have used"
    if n == 0:
        return "a walk from here leads into it"
    return f"through {n} {'exit' if n == 1 else 'exits'}"


def exit_where(ex, key: str):
    """For the exit lines of map ``key`` when it is spoken of as parts: group -> ``, in the west part``."""
    book = getattr(ex, "parts", None)
    m = ex.maps.get(key)
    if book is None or m is None or book.shown(m, key) is None:
        return None

    def where(g) -> str:
        if book.of(key).pocket_exit(g.kind, g.tiles[0]) is not None:
            return ""               # ground beside the part, which no walk of it reaches (WP7.78)
        w = book.word(m, key, g.tiles[0], g.kind)
        return f", in the {w}" if w else ""
    return where


def dest_name(ex, key: str, tiles, kind: str, direction: str | None, dest_key: str | None,
              name: str | None) -> str | None:
    """The name of the place a way out of map ``key`` (at ``tiles``, of ``kind``) leads to: ``name`` (the
    memory's, recorded when the exit was used or arrived through), with the part it leads into when that
    place is spoken of as parts and the part is known (``part_name``: "Mt. Moon - B1F (south-east part)").
    The part is the ROM's (``PartsBook.lead_part``: the warp's destination tile, the tile across an edge), so
    it holds for a way the player arrived through as for one used. WP7.49: on Mt. Moon 1F all three stairs
    read "leads to B1F", B1F being 3 parts, and Qwen 4 35B always took the nearest, into a closed pocket."""
    if not name:
        return name
    book = getattr(ex, "parts", None)
    there = ex.maps.get(dest_key) if dest_key is not None else None
    if book is None or there is None or book.shown(there, dest_key) is None:
        return name
    p = book.lead_part(key, tiles, kind, direction, dest_key)
    if p is None or p not in book.known(there, dest_key):
        return name
    return part_name(name, book.of(dest_key).parts[p].word)


DYNAMIC_WORDS = "the floor chosen inside"
"""Where an elevator's door leads (``dynamic_warps``, WP7.64): not the floor it led to last time."""


def exit_dest(ex, key: str):
    """For the exit lines of map ``key``: group -> the name of where it leads, with the part (``dest_name``).
    WP7.64: a warp pad of this same map leads to a tile of it ("(32,20) in this place", with its part when the place
    is spoken of as parts), and a used elevator door to ``DYNAMIC_WORDS``."""
    book = getattr(ex, "parts", None)
    pads = book.pads(key) if book is not None and hasattr(book, "pads") else {}
    dynamic = book.dynamic(key) if book is not None and hasattr(book, "dynamic") else frozenset()

    def dest(g) -> str | None:
        used = g.used and g.leads_to
        if used and any(t in dynamic for t in g.tiles):
            return DYNAMIC_WORDS
        if (g.leads_key if used else g.came_key) == key:
            tile = next((t for t in g.tiles if t in pads), None)
            if tile is not None:
                there = pads[tile] if used else next((p for p, q in sorted(pads.items()) if q == tile), None)
                if there is not None:
                    own = book.word(ex.maps.get(key), key, tile, g.kind)
                    return pad_words(ex, key, there, own)
        return dest_name(ex, key, g.tiles, g.kind, g.direction, g.leads_key if used else g.came_key,
                         g.leads_to if used else g.came_from)
    return dest


def pad_words(ex, key: str, tile, own: str | None = None) -> str:
    """``(32,20) in this place``, or ``(32,20) in the west part of this place`` when it is spoken of as parts and
    that part is not ``own`` (the part the pad is used from)."""
    book = getattr(ex, "parts", None)
    word = book.word(ex.maps.get(key), key, tuple(tile)) if book is not None else None
    word = None if word == own else word
    where = f"the {word} of this place" if word else "this place"
    return f"({tile[0]},{tile[1]}) in {where}"


def place_lines(ex, key: str, x: int, y: int) -> list[str]:
    """The explored text's line for a map spoken of as parts (module docstring): how many, which one the
    player is in, how each other one is reached over the ways used, and the walks over a ledge with none
    back. Empty for a map of one place."""
    book = getattr(ex, "parts", None)
    m = ex.maps.get(key)
    mp = book.shown(m, key) if book is not None and m is not None else None
    if mp is None:
        return []
    known = book.known(m, key)
    here = mp.near((x, y))
    words = [f"This place is {len(known)} parts with no walk between them, each named by where it lies"]
    if here in known:
        words[0] += f"; you are in the {mp.parts[here].word}"
    found = _guide(ex).reached_parts(key).get(key, {})
    for p in known:
        if p == here:
            continue
        words.append(part_reach_words(ex, key, mp, (x, y), here, p, found.get(p)))
    return ["; ".join(words) + "."] + one_way(mp, known)


MAX_THINGS = 2
"""Objects named at most for what stands between two parts (WP7.71)."""


def things_words(ex, key: str, tiles) -> str | None:
    """``the small tree at (40,35)`` (``and`` between two) for the still objects of map ``key`` on ``tiles``, when
    each of their tiles has been on screen (``MapMemory.seen``) and a word is known for each (the memory's, else the
    sprite's); else None: what has not been seen is not named."""
    book = getattr(ex, "parts", None)
    m = ex.maps.get(key)
    if book is None or m is None or not tiles or len(tiles) > MAX_THINGS:
        return None
    names = []
    for t in tiles:
        if tuple(t) not in m.seen:
            return None
        p = next((p for _, p in sorted(m.people.items()) if (p.x, p.y) == tuple(t) and not p.gone), None)
        if p is not None:
            names.append(f"{p.the} at ({t[0]},{t[1]})")
            continue
        word = book.thing_word(key, t)
        if not word:
            return None
        names.append(f"the {word} at ({t[0]},{t[1]})")
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _nearest(tiles, at: tuple[int, int]) -> tuple[int, int]:
    return min(tiles, key=lambda t: (abs(t[0] - at[0]) + abs(t[1] - at[1]), t[1], t[0]))


def between_words(ex, key: str, mp: MapParts, here: int | None, at: tuple[int, int], p: int) -> str | None:
    """What stands between part ``here`` (the player at ``at``) and part ``p`` of map ``key`` when only still
    objects standing now split them (``PartsBook.split_by``) and each has been seen (``things_words``), else None."""
    book = getattr(ex, "parts", None)
    if book is None or here is None or not hasattr(book, "split_by"):
        return None
    a = tuple(at) if mp.part_of(tuple(at)) == here else _nearest(mp.parts[here].tiles, at)
    b = _nearest(mp.parts[p].tiles, a)
    found = book.split_by(key, a, b)
    return things_words(ex, key, found) if found else None


def changed_words(ex, key: str, mp: MapParts, here: int | None, p: int) -> str | None:
    """``you have walked there, and until 300 turns ago a walk joined it to this part: the ground here has changed since``
    when the player stood in part ``p`` and an earlier reading's ground joined it to part ``here``
    (``Explorer.walked_joined``), else None."""
    if here is None or not hasattr(ex, "walked_joined"):
        return None
    if any(q.iced for q in mp.parts):
        # readings from before WP7.78 took sliding ice for ground to walk over: Icefall Cave B1F never changed, and
        # "until 12606 turns ago a walk joined it to this part" was false (item 148, Terra T31700 to T31704)
        return None
    act = ex.walked_joined(key, mp.parts[here].tiles, mp.parts[p].tiles)
    if act is None:
        return None
    ago = max(0, getattr(ex, "acts", 0) - act)
    when = "this turn" if ago == 0 else f"{ago} {'turn' if ago == 1 else 'turns'} ago"
    return f"you have walked there, and until {when} a walk joined it to this part: the ground here has changed since"


def part_reach_words(ex, key: str, mp: MapParts, at: tuple[int, int], here: int | None, p: int,
                     n: int | None) -> str:
    """``reach_words`` for part ``p``, made true for a part no way used reaches now (WP7.71): ``the north part is
    joined to this one only past the small tree at (40,35)`` when only objects standing now split them (Celadon
    City's tree, cut and standing again; Victory Road's boulders), else ``no way you have used reaches the
    north-west part now; you have walked there, and until 300 turns ago ...`` when the memory holds a walk there from this
    part (the Pokémon Mansion's switches), ``... now, though you have been there`` when it holds only that the player
    stood there (WP7.77), else the old words."""
    word = mp.parts[p].word
    if n is None:
        things = between_words(ex, key, mp, here, at, p)
        if things:
            return f"the {word} is joined to this one only past {things}"
        changed = changed_words(ex, key, mp, here, p)
        if changed:
            return f"no way you have used reaches the {word} now; {changed}"
        m = ex.maps.get(key) if hasattr(ex, "maps") else None
        if p != here and m is not None and not mp.parts[p].tiles.isdisjoint(getattr(m, "stood", ())):
            return f"no way you have used reaches the {word} now, though you have been there"      # WP7.77
    return reach_words(word, n)


def reach_words(word: str, n: int | None) -> str:
    """How another part of the current map is reached, in the words of the explored text's parts line:
    ``no way you have used reaches the middle part``, ``the south part is 4 exits away by ways you have
    used``, ``a walk from here leads into the east part``."""
    if n is None:
        return f"no way you have used reaches the {word}"
    if n == 0:
        return f"a walk from here leads into the {word}"
    return f"the {word} is {n} {'exit' if n == 1 else 'exits'} away by ways you have used"


def other_part(ex, key: str, tile, here) -> tuple[str, int | None] | None:
    """When ``tile`` of map ``key`` lies in another known part than the one of ``here`` (the player's
    tile), that part's name and how many exits away the ways used put it (None: no way used reaches it),
    as the explored text's parts line says them; else None: the map is one place to the texts, the two
    tiles are in the same part, or the tile's part has not been seen (WP7.47). Reads the memory and the
    ROM's parts only."""
    found = _other_part(ex, key, tile, here)
    return None if found is None else (found[0].parts[found[1]].word, found[3])


def _other_part(ex, key: str, tile, here) -> tuple[MapParts, int, int | None, int | None] | None:
    """``other_part``'s finding: (the parts, the tile's part, the player's part or None, exits away or None)."""
    book = getattr(ex, "parts", None)
    m = ex.maps.get(key)
    mp = book.shown(m, key) if book is not None and m is not None else None
    if mp is None:
        return None
    there = mp.part_of(tuple(tile))
    if there is None:               # a wall, stairs, a person: the part of its neighbours, when they agree
        x, y = tile
        beside = {mp.part_of((x + dx, y + dy)) for dx, dy in _NEIGHBOURS} - {None}
        there = beside.pop() if len(beside) == 1 else None
    if there is None or there not in book.known(m, key):
        return None
    mine = mp.near(tuple(here))
    if mine == there:
        return None
    guide = _guide(ex)
    # WP7.80 (item 84): the player stands on ground that is no part now (Cerulean Cave 2F's (25..26,9..10) behind its
    # cracked rock, Terra T23662): the tile's part is said all the same, counted from where they are
    if mine is None and guide.node(key)[0] != key:
        return None
    if mine is None or guide.node(key) == (key, mine):
        found = guide.reached_parts(key).get(key, {})
    else:                       # the memory's last reading was elsewhere: count from the player's part
        found = {p: n for (k, p), n in guide.node_hops_from((key, mine)).items() if k == key}
    return mp, there, mine, found.get(there)


def other_part_words(ex, key: str, tile, here) -> str | None:
    """``in the middle part of this place: no way you have used reaches the middle part`` (``other_part``),
    or None. Since WP7.71 with ``part_reach_words``' true words for a part split off by objects standing now ("in
    the north part of this place: the north part is joined to this one only past the small tree at (40,35)") or by
    ground that changed since the player walked there."""
    found = _other_part(ex, key, tile, here)
    if found is None:
        return None
    mp, there, mine, n = found
    return f"in the {mp.parts[there].word} of this place: {part_reach_words(ex, key, mp, tuple(here), mine, there, n)}"


def part_name(name: str, word: str | None) -> str:
    """``Mt. Moon - B2F (south part)``."""
    return f"{name} ({word})" if word else name


def one_way(mp: MapParts, known: list[int], words=lambda w: f"the {w}") -> list[str]:
    """The sentences for the known parts a walk leads into with none back: "From the middle part a walk
    leads into the east part over a ledge, and none leads back." (one per part with any)."""
    out = []
    for i in known:
        every = [j for j in sorted(mp.parts[i].reach) if j in known]
        for into, over in (([j for j in every if j not in mp.parts[i].iced], "a ledge"),
                           ([j for j in every if j in mp.parts[i].iced], "the ice")):
            if not into:
                continue
            names = [words(mp.parts[j].word) for j in into]
            joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
            out.append(f"From {words(mp.parts[i].word)} a walk leads into {joined} over {over}, and none leads back.")
    return out
