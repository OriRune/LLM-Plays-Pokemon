"""A text map of the tiles on screen (the ``tile_grid`` help switch), read from RAM.

``read_tilemap(bridge, profile, mode_state=None) -> TileMap | None`` reads the tiles the game
screen shows around the player and classifies each the way the game decides a step into it;
``render(tilemap) -> str`` turns that into the text the model reads (``read_map_text`` does
both). Read-only: nothing here steps the emulator. About 0.3 ms per read and render; the text
is 650 to 900 characters (about 190 to 260 tokens) for a full screen.

What the map covers (fairness: only what the screen shows):

- The window is the screen: 15 columns (the player's column and 7 either side) by 11 rows
  (the player's row and 5 above and below). The camera puts the player's tile at pixels
  (112, 72) of the 240 x 160 frame, so the top and bottom rows are only half on screen; they
  are included because a player sees them. Checked against frames in tests/fixtures/tilemap/.
- Per tile, the step rules of ``GetCollisionAtCoords`` and ``CheckForPlayerAvatarCollision``
  (src/event_object_movement.c, src/field_player_avatar.c): the collision bits, the map edge
  (an edge with a connected map is walkable, a plain border blocked: ``GetMapBorderIdAt`` in
  src/fieldmap.c), the elevation rule (``IsElevationMismatchAt``) from the player's current
  elevation, and other characters (``DoesObjectCollideWithObjectAt``). Ledges jump whatever
  the collision bits say (``ShouldJumpLedge``). A wall along one side of a tile
  (``MB_IMPASSABLE_*``, ``IsMetatileDirectionallyImpassable``: the head of the bed in the
  player's room) is listed under the grid as a wall between two tiles.
- Tile classes from the metatile behaviour (include/constants/metatile_behaviors.h): tall
  grass, water, ledges with their jump direction, doors (entered by walking up into them,
  ``TryDoorWarp``), warps you step onto (stairs, ladders, cave mouths: ``IsWarpMetatileBehavior``),
  warps you stand on and press a direction (exit mats and side stairs: ``TryArrowWarp``),
  signs and counters. A warp tile counts only where the map has a warp event at that tile and
  the player's level (the game's own condition), so of a three-tile doormat only the tile that
  works is marked; the destination is never shown.
- People and objects from ``gObjectEvents`` whose tile is on screen, with a plain word for
  what the sprite looks like (profile data ``field.OBJECT_GFX``). An invisible object still
  blocks (the game ignores visibility for collision) and is drawn as a blocked tile, unnamed.
  Someone on another level (a bridge) is listed but does not block. Each carries its
  ``localId`` (not rendered) so that the exploration memory can tell people apart.
- ``None`` unless the field map is what the screen shows (``MAP_DETAILS``: free, walking, a
  field dialog, a yes/no or multichoice box, the start menu, the save dialog, a cutscene)
  with ``CB2_Overworld`` running: no map in battles, the bag, the party screen, fades, warps.

Not shown, on purpose: hidden items, warp destinations, trainers' sight ranges, script
triggers, anything off screen.

Known limits (the walk test in tests/fixtures/tilemap/walk_check.py measures the rest):

- Elevation is judged from the level the player is on now, as the game does for the next step
  (the stairs up in the Pokémon Center show as blocked from the floor and open once the player
  stands on the in-between tiles). A tile two steps away may change once the player's level does.
- A person who is mid-step blocks both tiles in the game; the map shows them only on the tile
  they are walking to. A wandering person can also move between the read and the press.
- Bikes, surfing, Strength boulders, currents, spinning and sliding tiles are not modelled
  (not reachable in the early game): water is drawn as water, open to a surfer, and those
  floors as open ground.
- During a field dialog the box covers the bottom rows; the map still shows them.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

from harness.gen3.mode import read_mode

# --- Struct layouts (pret include/, pinned commit in the symbols module) -------------------

MAP_OFFSET = 7                   # include/fieldmap.h: VMap coordinates are map coordinates + 7
NUM_METATILES_IN_PRIMARY = 640   # include/fieldmap.h
NUM_METATILES_TOTAL = 1024
MAPGRID_UNDEFINED = 0x03FF       # include/global.fieldmap.h: margin cell with no connected map
METATILE_ID_MASK = 0x03FF
COLLISION_SHIFT, COLLISION_MASK = 10, 0x3   # MAPGRID_COLLISION_MASK 0x0C00
ELEVATION_SHIFT = 12                        # MAPGRID_ELEVATION_MASK 0xF000
BEHAVIOR_MASK = 0x1FF            # src/fieldmap.c sMetatileAttrMasks[METATILE_ATTRIBUTE_BEHAVIOR]

# struct MapHeader (include/global.fieldmap.h)
HEADER_LAYOUT = 0x00             # const struct MapLayout *mapLayout
HEADER_EVENTS = 0x04             # const struct MapEvents *events
# struct MapLayout
LAYOUT_PRIMARY = 0x10            # const struct Tileset *primaryTileset (secondary at +0x14)
# struct Tileset
TILESET_ATTRIBUTES = 0x14        # const u32 *metatileAttributes
# struct MapEvents: u8 objectEventCount, warpCount, coordEventCount, bgEventCount; then pointers
EVENTS_WARP_COUNT = 0x01
EVENTS_WARPS = 0x08              # const struct WarpEvent *warps
WARP_EVENT_SIZE = 8              # struct WarpEvent: s16 x, y; u8 elevation, warpId, mapNum, mapGroup

# struct ObjectEvent (include/global.fieldmap.h), OBJECT_EVENTS_COUNT 16
OBJECT_EVENT_SIZE = 0x24
OBJECT_EVENTS_COUNT = 16
OBJ_FLAGS0 = 0x00                # bit 0 active
OBJ_FLAGS1 = 0x01                # bit 5 invisible (bit 13 of the u32)
OBJ_FLAGS2 = 0x02                # bit 0 isPlayer (bit 16)
OBJ_GRAPHICS_ID = 0x05           # u8 graphicsId
OBJ_LOCAL_ID = 0x08              # u8 localId
OBJ_MAP_NUM = 0x09               # u8 mapNum
OBJ_MAP_GROUP = 0x0A             # u8 mapGroup
OBJ_ELEVATION = 0x0B             # u8 currentElevation:4 (low nibble)
OBJ_CURRENT = 0x10               # struct Coords16 currentCoords (VMap coordinates)
OBJ_PREVIOUS = 0x14              # struct Coords16 previousCoords
OBJ_FACING = 0x18                # u8 facingDirection:4 (low nibble)
OBJ_INVISIBLE_BIT = 0x20

# struct PlayerAvatar (include/global.fieldmap.h)
AVATAR_FLAGS = 0x00              # u8 flags: PLAYER_AVATAR_FLAG_SURFING is bit 3
AVATAR_OBJECT_ID = 0x05          # u8 objectEventId
AVATAR_FLAG_SURFING = 0x08

# struct ConnectionFlags (src/fieldmap.c): u8 south:1, north:1, west:1, east:1
CONNECTION_SOUTH, CONNECTION_NORTH, CONNECTION_WEST, CONNECTION_EAST = 1, 2, 4, 8

SB1_POS = 0x00                   # struct SaveBlock1: struct Coords16 pos (the camera's tile)
MAIN_CALLBACK2 = 0x04            # struct Main: MainCallback callback2

# The screen (240 x 160 pixels, 16-pixel tiles) around the camera tile.
VIEW_LEFT, VIEW_RIGHT = 7, 7
VIEW_UP, VIEW_DOWN = 5, 5

FACING = {1: "down", 2: "up", 3: "left", 4: "right"}   # DIR_SOUTH, DIR_NORTH, DIR_WEST, DIR_EAST
DIRECTIONS = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}

# --- Tile classes -------------------------------------------------------------------------

OPEN, BLOCKED, GRASS, WATER = ".", "#", ",", "~"
LEDGE = {"down": "v", "up": "^", "left": "<", "right": ">"}
DOOR, STEP_WARP, PRESS_WARP, SIGN, COUNTER = "D", "E", "X", "S", "C"
PERSON, THING, PLAYER = "P", "O", "@"
ANOTHER_LEVEL = " (on another level)"
"""Added to the word of someone on another level (a bridge)."""

#: Mode details during which the map is on screen (a dialog box or the start menu covers a
#: corner of it, nothing more). Everything else (battles, the bag, the party screen, fades,
#: warps) gets no map.
MAP_DETAILS = frozenset({"free", "walking", "dialog", "yes_no", "multichoice", "start_menu",
                         "save_dialog", "cutscene"})

#: Classes a step can end on (a wall between two of them is worth saying).
_ENTERABLE = frozenset({OPEN, GRASS, STEP_WARP, PRESS_WARP})

_ATTRIBUTE_CACHE: dict[tuple[int, int], tuple[bytes, bytes]] = {}


def _field_tables(profile):
    """The profile's field data module (metatile behaviours, object words)."""
    if profile.game_code != "BPRE":
        raise ValueError(f"no field tables for {profile.name}")
    from harness.gen3.profiles.firered_us_v10_data import field as tables
    return tables


class _Behaviors:
    """Behaviour values by name, and the groups the classifier uses (src/metatile_behavior.c)."""

    def __init__(self, values):
        v = values
        self.tall_grass = {v["MB_TALL_GRASS"], v["MB_CYCLING_ROAD_PULL_DOWN_GRASS"]}  # IsTallGrass
        self.surfable = {v[n] for n in ("MB_POND_WATER", "MB_FAST_WATER", "MB_DEEP_WATER", "MB_WATERFALL",
                                       "MB_OCEAN_WATER", "MB_UNUSED_WATER", "MB_CYCLING_ROAD_WATER",
                                       "MB_EASTWARD_CURRENT", "MB_WESTWARD_CURRENT",
                                       "MB_NORTHWARD_CURRENT", "MB_SOUTHWARD_CURRENT")}  # sBehaviorSurfable
        self.ledges = {v["MB_JUMP_SOUTH"]: "down", v["MB_JUMP_NORTH"]: "up",
                       v["MB_JUMP_WEST"]: "left", v["MB_JUMP_EAST"]: "right"}       # GetLedgeJumpDirection
        self.door = v["MB_WARP_DOOR"]                                              # TryDoorWarp
        self.step_warps = {v[n] for n in ("MB_LADDER", "MB_UP_ESCALATOR", "MB_DOWN_ESCALATOR", "MB_CAVE_DOOR",
                                         "MB_LAVARIDGE_1F_WARP", "MB_REGULAR_WARP", "MB_FALL_WARP",
                                         "MB_UNION_ROOM_WARP")}                    # IsWarpMetatileBehavior
        self.press_warps = {v["MB_NORTH_ARROW_WARP"]: "up", v["MB_SOUTH_ARROW_WARP"]: "down",
                            v["MB_WEST_ARROW_WARP"]: "left", v["MB_EAST_ARROW_WARP"]: "right",
                            # IsDirectionalStairWarpMetatileBehavior: stand on the stairs, press the side
                            v["MB_UP_LEFT_STAIR_WARP"]: "left", v["MB_DOWN_LEFT_STAIR_WARP"]: "left",
                            v["MB_UP_RIGHT_STAIR_WARP"]: "right", v["MB_DOWN_RIGHT_STAIR_WARP"]: "right"}
        self.stairs = {v[n] for n in ("MB_UP_LEFT_STAIR_WARP", "MB_DOWN_LEFT_STAIR_WARP",
                                     "MB_UP_RIGHT_STAIR_WARP", "MB_DOWN_RIGHT_STAIR_WARP")}
        self.signs = {v[n] for n in ("MB_SIGNPOST", "MB_POKEMON_CENTER_SIGN", "MB_POKEMART_SIGN",
                                    "MB_INDIGO_PLATEAU_SIGN_1", "MB_INDIGO_PLATEAU_SIGN_2")}
        self.counter = v["MB_COUNTER"]
        # MetatileBehavior_Is{North,South,East,West}Blocked: a tile closed on one side
        self.closed = {
            "up": {v["MB_IMPASSABLE_NORTH"], v["MB_IMPASSABLE_NORTHEAST"], v["MB_IMPASSABLE_NORTHWEST"]},
            "down": {v["MB_IMPASSABLE_SOUTH"], v["MB_IMPASSABLE_SOUTHEAST"], v["MB_IMPASSABLE_SOUTHWEST"]},
            "right": {v["MB_IMPASSABLE_EAST"], v["MB_IMPASSABLE_NORTHEAST"], v["MB_IMPASSABLE_SOUTHEAST"]},
            "left": {v["MB_IMPASSABLE_WEST"], v["MB_IMPASSABLE_NORTHWEST"], v["MB_IMPASSABLE_SOUTHWEST"]},
        }


_BEHAVIOR_CACHE: dict[int, _Behaviors] = {}


def _behaviors(tables) -> _Behaviors:
    key = id(tables)
    if key not in _BEHAVIOR_CACHE:
        _BEHAVIOR_CACHE[key] = _Behaviors(tables.METATILE_BEHAVIORS)
    return _BEHAVIOR_CACHE[key]


# --- Result -------------------------------------------------------------------------------

@dataclass(frozen=True)
class Thing:
    """A person, Pokémon or object on screen."""
    x: int
    y: int
    word: str
    category: str   # "person", "pokemon" or "thing"
    local_id: int = -1
    """The object's ``localId`` on the current map (its identity: it stays when the object walks
    around), or -1 if the object belongs to another map. Not rendered."""


@dataclass(frozen=True)
class TileMap:
    """The screen as tile classes. ``rows[j][i]`` is the tile at (left + i, top + j)."""
    map_id: tuple[int, int]
    left: int
    top: int
    rows: tuple[str, ...]
    player: tuple[int, int]
    facing: str
    under: str
    """The class of the tile the player stands on (the grid shows ``@`` there)."""
    press: dict[tuple[int, int], str] = field(default_factory=dict)
    """Direction to press on each ``X`` tile (exit mats, side stairs), by tile."""
    things: tuple[Thing, ...] = ()
    surfing: bool = False
    stairs: frozenset = frozenset()
    """``X`` tiles that are side stairs rather than exit mats (only changes the legend)."""
    walls: frozenset = frozenset()
    """Pairs of neighbouring tiles ``((x1, y1), (x2, y2))`` (left/top tile first) with a wall
    between them although neither is blocked: a step across that edge fails either way
    (``IsMetatileDirectionallyImpassable``)."""

    @property
    def width(self) -> int:
        return len(self.rows[0]) if self.rows else 0

    @property
    def height(self) -> int:
        return len(self.rows)

    def at(self, x: int, y: int) -> str | None:
        i, j = x - self.left, y - self.top
        if 0 <= j < len(self.rows) and 0 <= i < len(self.rows[j]):
            return self.rows[j][i]
        return None


# --- Reading ------------------------------------------------------------------------------

def _attributes(bridge, layout: int) -> tuple[bytes, bytes]:
    """Metatile attribute tables of the layout's two tilesets (ROM data, cached by pointer)."""
    primary, secondary = struct.unpack("<II", bridge.read_range(layout + LAYOUT_PRIMARY, 8))
    key = (primary, secondary)
    cached = _ATTRIBUTE_CACHE.get(key)
    if cached is None:
        p_attr = bridge.read32(primary + TILESET_ATTRIBUTES)
        s_attr = bridge.read32(secondary + TILESET_ATTRIBUTES)
        cached = (bridge.read_range(p_attr, NUM_METATILES_IN_PRIMARY * 4),
                  bridge.read_range(s_attr, (NUM_METATILES_TOTAL - NUM_METATILES_IN_PRIMARY) * 4))
        _ATTRIBUTE_CACHE[key] = cached
    return cached


def _behavior(attrs: tuple[bytes, bytes], metatile: int) -> int:
    """GetAttributeByMetatileIdAndMapLayout(..., METATILE_ATTRIBUTE_BEHAVIOR)."""
    if metatile < NUM_METATILES_IN_PRIMARY:
        table, index = attrs[0], metatile
    elif metatile < NUM_METATILES_TOTAL:
        table, index = attrs[1], metatile - NUM_METATILES_IN_PRIMARY
    else:
        return 0xFF
    return int.from_bytes(table[index * 4:index * 4 + 2], "little") & BEHAVIOR_MASK


def _warps(bridge, header: int) -> dict[tuple[int, int], int]:
    """(x, y) -> elevation of each warp event of the current map (ROM data)."""
    events = bridge.read32(header + HEADER_EVENTS)
    count = bridge.read8(events + EVENTS_WARP_COUNT)
    if not count:
        return {}
    data = bridge.read_range(bridge.read32(events + EVENTS_WARPS), count * WARP_EVENT_SIZE)
    out: dict[tuple[int, int], int] = {}
    for i in range(count):
        x, y, elevation = struct.unpack_from("<hhB", data, i * WARP_EVENT_SIZE)
        out.setdefault((x, y), elevation)
    return out


def object_word(bridge, profile, gfx: int) -> tuple[str, str]:
    """(plain word, category) for an object's ``graphicsId`` (profile data ``field.OBJECT_GFX``);
    ids from ``OBJ_EVENT_GFX_VARS`` on are read through ``VAR_OBJ_GFX_ID_*`` as the game does."""
    tables = _field_tables(profile)
    if gfx >= tables.OBJECT_GFX_VARS:
        from harness.gen3.reader import Reader
        gfx = Reader(bridge, profile).var(profile.var_id("VAR_OBJ_GFX_ID_0") + gfx - tables.OBJECT_GFX_VARS) & 0xFF
    _, word, category = tables.OBJECT_GFX.get(gfx, ("", "someone", "person"))
    return word, category


def map_on_screen(bridge, profile, mode_state=None) -> bool:
    """True when the screen shows the walkable map (see ``MAP_DETAILS``)."""
    if mode_state is None:
        mode_state = read_mode(bridge, profile)
    if mode_state.mode == "battle" or mode_state.detail not in MAP_DETAILS:
        return False
    cb2 = bridge.read32(profile.symbol("gMain") + MAIN_CALLBACK2)
    return cb2 == profile.symbol("CB2_Overworld") | 1


class FieldGrid:
    """The tiles of a rectangle of the current map as the game holds them now, with the step
    rules of the module docstring. ``read_tilemap`` reads the screen's rectangle; the
    pathfinder (``pathfind.py``) reads the whole map. Reads RAM and ROM once, in the
    constructor (the grid row by row, only the part of each row inside the rectangle); never
    steps the emulator.

    ``classify(x, y, elevation)`` gives the class of a tile for a player on ``elevation``
    (``IsElevationMismatchAt`` and the warp events' level depend on it); the player's own
    elevation is ``player_elevation``."""

    def __init__(self, bridge, profile, left: int, top: int, width: int, height: int):
        self.mb = _behaviors(_field_tables(profile))
        sym = profile.symbol
        self.xs, self.ys, grid = struct.unpack("<iiI", bridge.read_range(sym("VMap"), 12))
        header = sym("gMapHeader")
        self.layout = bridge.read32(header + HEADER_LAYOUT)
        self.attrs = _attributes(bridge, self.layout)
        self.connections = bridge.read8(sym("gMapConnectionFlags"))
        sb1 = bridge.read32(sym("gSaveBlock1Ptr"))
        self.camera_x, self.camera_y, self.group, self.number = struct.unpack("<hhbb", bridge.read_range(sb1 + SB1_POS, 6))

        avatar = bridge.read_range(sym("gPlayerAvatar"), 8)
        self.surfing = bool(avatar[AVATAR_FLAGS] & AVATAR_FLAG_SURFING)
        self.objects = bridge.read_range(sym("gObjectEvents"), OBJECT_EVENT_SIZE * OBJECT_EVENTS_COUNT)
        self.me = avatar[AVATAR_OBJECT_ID] * OBJECT_EVENT_SIZE
        self.player_elevation = self.objects[self.me + OBJ_ELEVATION] & 0x0F
        self.player = tuple(v - MAP_OFFSET for v in struct.unpack_from("<hh", self.objects, self.me + OBJ_CURRENT))
        self.facing = FACING.get(self.objects[self.me + OBJ_FACING] & 0x0F, "unknown")
        self.warps = _warps(bridge, header)

        self.left, self.top, self.width, self.height = left, top, width, height
        xs, ys = self.xs, self.ys
        self.blocks: list[list[int]] = []
        for j in range(height):
            vy = top + j + MAP_OFFSET
            row = [MAPGRID_UNDEFINED] * width
            if 0 <= vy < ys:
                x0 = max(0, left + MAP_OFFSET)
                x1 = min(xs, left + MAP_OFFSET + width)
                if x1 > x0:
                    raw = struct.unpack(f"<{x1 - x0}H", bridge.read_range(grid + 2 * (vy * xs + x0), 2 * (x1 - x0)))
                    row[x0 - left - MAP_OFFSET:x1 - left - MAP_OFFSET] = raw
            self.blocks.append(row)

    def block(self, x: int, y: int) -> int:
        """The grid cell at map tile (x, y), ``MAPGRID_UNDEFINED`` outside the rectangle read."""
        i, j = x - self.left, y - self.top
        if 0 <= j < self.height and 0 <= i < self.width:
            return self.blocks[j][i]
        return MAPGRID_UNDEFINED

    def behavior(self, x: int, y: int) -> int | None:
        block = self.block(x, y)
        return None if block == MAPGRID_UNDEFINED else _behavior(self.attrs, block & METATILE_ID_MASK)

    def elevation(self, x: int, y: int) -> int:
        """MapGridGetElevationAt (0 for an undefined cell)."""
        block = self.block(x, y)
        return 0 if block == MAPGRID_UNDEFINED else block >> ELEVATION_SHIFT

    def _border_ok(self, vx: int, vy: int) -> bool:
        """GetMapBorderIdAt(...) != CONNECTION_INVALID for a defined cell."""
        xs, ys, connections = self.xs, self.ys, self.connections
        if vx >= xs - (MAP_OFFSET + 1):
            return bool(connections & CONNECTION_EAST)
        if vx < MAP_OFFSET:
            return bool(connections & CONNECTION_WEST)
        if vy >= ys - MAP_OFFSET:
            return bool(connections & CONNECTION_SOUTH)
        if vy < MAP_OFFSET:
            return bool(connections & CONNECTION_NORTH)
        return True

    def classify(self, x: int, y: int, elevation: int) -> tuple[str, str | None, bool]:
        """(class, direction to press on an ``X`` tile or None, whether that ``X`` is side
        stairs) of the tile at (x, y) for a player on ``elevation``."""
        mb, surfing = self.mb, self.surfing
        block = self.block(x, y)
        vx, vy = x + MAP_OFFSET, y + MAP_OFFSET
        inside = 0 <= vx < self.xs and 0 <= vy < self.ys
        if not inside or block == MAPGRID_UNDEFINED:
            return BLOCKED, None, False
        behavior = _behavior(self.attrs, block & METATILE_ID_MASK)
        tile_elevation = block >> ELEVATION_SHIFT
        blocked = bool((block >> COLLISION_SHIFT) & COLLISION_MASK) or not self._border_ok(vx, vy)
        mismatch = (elevation != 0 and tile_elevation not in (0, 15) and tile_elevation != elevation
                    and not (surfing and tile_elevation == 3))   # CanStopSurfing: a surfer may land
        warp_here = (x, y) in self.warps and self.warps[(x, y)] in (0, elevation)
        if behavior in mb.ledges:
            return LEDGE[mb.ledges[behavior]], None, False
        if behavior == mb.door and warp_here:
            return DOOR, None, False
        if behavior in mb.surfable:
            return (OPEN if surfing and not blocked else WATER), None, False
        if blocked or mismatch:
            if behavior in mb.signs:
                return SIGN, None, False
            if behavior == mb.counter:
                return COUNTER, None, False
            return BLOCKED, None, False
        if warp_here and behavior in mb.step_warps:
            return STEP_WARP, None, False
        if warp_here and behavior in mb.press_warps:
            return PRESS_WARP, mb.press_warps[behavior], behavior in mb.stairs
        if behavior in mb.signs:
            return SIGN, None, False
        if behavior == mb.counter:
            return COUNTER, None, False
        if behavior in mb.tall_grass:
            return GRASS, None, False
        return OPEN, None, False

    def off_map_edge(self, x: int, y: int) -> bool:
        """True when (x, y) lies outside the map and no other place connects there: the grid
        has nothing at that cell, or the border rule (``GetMapBorderIdAt``) refuses it.
        (A cell outside the map that a connection covers is not an edge.)"""
        vx, vy = x + MAP_OFFSET, y + MAP_OFFSET
        width, height = self.xs - 15, self.ys - 14       # VMap.Xsize = width + 15 (see fieldmap.h)
        if 0 <= x < width and 0 <= y < height:
            return False
        if not (0 <= vx < self.xs and 0 <= vy < self.ys) or self.block(x, y) == MAPGRID_UNDEFINED:
            return True
        return not self._border_ok(vx, vy)

    def closed_between(self, a: tuple[int, int], direction: str) -> bool:
        """``IsMetatileDirectionallyImpassable`` for a step from tile ``a`` in ``direction``:
        the side of the tile left or the facing side of the tile entered is closed. Symmetric:
        the same edge blocks the step back."""
        dx, dy = DIRECTIONS[direction]
        here = self.behavior(*a)
        there = self.behavior(a[0] + dx, a[1] + dy)
        back = {"up": "down", "down": "up", "left": "right", "right": "left"}[direction]
        return (here is not None and here in self.mb.closed[direction]) or \
            (there is not None and there in self.mb.closed[back])


def read_tilemap(bridge, profile, mode_state=None) -> TileMap | None:
    """The tiles on screen, or None when the screen is not the overworld map.

    ``mode_state`` is the ``read_mode`` result for this frame if the caller has one. Never
    steps the emulator.
    """
    if not map_on_screen(bridge, profile, mode_state):
        return None
    sym = profile.symbol
    sb1 = bridge.read32(sym("gSaveBlock1Ptr"))
    cx, cy = struct.unpack("<hh", bridge.read_range(sb1 + SB1_POS, 4))
    left, top = cx - VIEW_LEFT, cy - VIEW_UP
    width, height = VIEW_LEFT + 1 + VIEW_RIGHT, VIEW_UP + 1 + VIEW_DOWN
    g = FieldGrid(bridge, profile, left, top, width, height)
    mb, attrs, blocks, objects, me = g.mb, g.attrs, g.blocks, g.objects, g.me
    group, number = g.group, g.number
    player_elevation = g.player_elevation
    px, py = g.player
    facing = g.facing

    press: dict[tuple[int, int], str] = {}
    stairs: set[tuple[int, int]] = set()

    def classify(x: int, y: int) -> str:
        cls, direction, is_stairs = g.classify(x, y, player_elevation)
        if direction is not None:
            press[(x, y)] = direction
            if is_stairs:
                stairs.add((x, y))
        return cls

    cells = [[classify(left + i, top + j) for i in range(width)] for j in range(height)]

    # Walls along one side of a tile (the edge between two otherwise open tiles). The game
    # checks the side of the tile left (gOppositeDirectionBlockedMetatileFuncs) and the facing
    # side of the tile entered (gDirectionBlockedMetatileFuncs).
    walls = set()
    for j in range(height):
        for i in range(width):
            here = _behavior(attrs, blocks[j][i] & METATILE_ID_MASK) if blocks[j][i] != MAPGRID_UNDEFINED else None
            for di, dj, out, into in ((1, 0, "right", "left"), (0, 1, "down", "up")):
                if i + di >= width or j + dj >= height or blocks[j + dj][i + di] == MAPGRID_UNDEFINED or here is None:
                    continue
                there = _behavior(attrs, blocks[j + dj][i + di] & METATILE_ID_MASK)
                if (here in mb.closed[out] or there in mb.closed[into]) and \
                        cells[j][i] in _ENTERABLE and cells[j + dj][i + di] in _ENTERABLE:
                    walls.add(((left + i, top + j), (left + i + di, top + j + dj)))

    things: list[Thing] = []
    for k in range(OBJECT_EVENTS_COUNT):
        base = k * OBJECT_EVENT_SIZE
        if not objects[base + OBJ_FLAGS0] & 1 or objects[base + OBJ_FLAGS2] & 1 or base == me:
            continue
        elevation = objects[base + OBJ_ELEVATION] & 0x0F
        # AreElevationsCompatible: on different levels (a bridge) neither blocks the other
        other_level = bool(player_elevation and elevation and elevation != player_elevation)
        ox, oy = (v - MAP_OFFSET for v in struct.unpack_from("<hh", objects, base + OBJ_CURRENT))
        i, j = ox - left, oy - top
        if not (0 <= i < width and 0 <= j < height):
            continue
        if objects[base + OBJ_FLAGS1] & OBJ_INVISIBLE_BIT:
            if not other_level:
                cells[j][i] = BLOCKED
            continue
        word, category = object_word(bridge, profile, objects[base + OBJ_GRAPHICS_ID])
        here = (objects[base + OBJ_MAP_GROUP], objects[base + OBJ_MAP_NUM]) == (group & 0xFF, number & 0xFF)
        local = objects[base + OBJ_LOCAL_ID] if here else -1
        if other_level:
            things.append(Thing(ox, oy, word + ANOTHER_LEVEL, category, local))
            continue
        things.append(Thing(ox, oy, word, category, local))
        cells[j][i] = THING if category == "thing" else PERSON

    under = OPEN
    pi, pj = px - left, py - top
    if 0 <= pi < width and 0 <= pj < height:
        under = cells[pj][pi]
        cells[pj][pi] = PLAYER
    things.sort(key=lambda t: (t.y, t.x))
    return TileMap(map_id=(group, number), left=left, top=top, rows=tuple("".join(r) for r in cells),
                   player=(px, py), facing=facing, under=under, press=press, things=tuple(things),
                   surfing=g.surfing, stairs=frozenset(stairs), walls=frozenset(walls))


# --- Rendering ----------------------------------------------------------------------------

def _press_text(tm: TileMap, tiles) -> str:
    directions = sorted({tm.press[t] for t in tiles})
    if len(directions) == 1:
        return "press " + directions[0].upper()
    return "press " + ", ".join(f"{tm.press[t].upper()} at ({t[0]},{t[1]})" for t in sorted(tiles))


def _legend(tm: TileMap) -> list[str]:
    used = set("".join(tm.rows))
    shown = [t for t in tm.press if tm.at(*t) == PRESS_WARP]
    mats = [t for t in shown if t not in tm.stairs]
    stairs = [t for t in shown if t in tm.stairs]
    lines = []
    for symbol, text in (
            (PLAYER, "you"),
            (OPEN, "open ground"),
            (BLOCKED, "blocked"),
            (GRASS, "tall grass"),
            (WATER, "water" if not tm.surfing else "water (you can swim here)"),
            (LEDGE["down"], "ledge: jump down over it from above; blocked from other sides"),
            (LEDGE["up"], "ledge: jump up over it from below; blocked from other sides"),
            (LEDGE["left"], "ledge: jump left over it from the right; blocked from other sides"),
            (LEDGE["right"], "ledge: jump right over it from the left; blocked from other sides"),
            (DOOR, "door: walk up into it"),
            (STEP_WARP, "stairs or entrance: step onto it"),
            (SIGN, "sign: face it and press A to read"),
            (COUNTER, "counter: talk across it"),
            (PERSON, "person (blocks the way)"),
            (THING, "object (blocks the way)")):
        if symbol in used:
            lines.append(f"{symbol} {text}")
    if PRESS_WARP in used:
        if mats:
            lines.append(f"{PRESS_WARP} exit mat: stand on it and {_press_text(tm, mats)}")
        if stairs:
            lines.append(f"{PRESS_WARP} stairs: stand on this tile and {_press_text(tm, stairs)}")
    return lines


_UNDER_WORDS = {
    GRASS: "tall grass", DOOR: "a doorway", STEP_WARP: "stairs", OPEN: None, BLOCKED: None,
}


def _walls(tm: TileMap) -> list[str]:
    if not tm.walls:
        return []
    return ["Wall between: " + ", ".join(f"({a[0]},{a[1]}) and ({b[0]},{b[1]})" for a, b in sorted(tm.walls))]


def _header(tm: TileMap) -> str:
    px, py = tm.player
    text = f"You are @ at x={px}, y={py}, facing {tm.facing}"
    if tm.under == PRESS_WARP and (px, py) in tm.press:
        kind = "stairs" if (px, py) in tm.stairs else "an exit mat"
        text += f", on {kind} (press {tm.press[(px, py)].upper()} to use)"
    elif _UNDER_WORDS.get(tm.under):
        text += f", on {_UNDER_WORDS[tm.under]}"
    return text + "."


def render(tm: TileMap) -> str:
    """The text the model reads: header, grid with x and y labels, legend, people and things."""
    lines = ["Map of the screen (x across, y down). " + _header(tm)]
    label = max(len(str(tm.top)), len(str(tm.top + tm.height - 1)))
    lines.append(" " * (label - 1) + "".join(f"{tm.left + i:>3}" for i in range(tm.width)))
    for j, row in enumerate(tm.rows):
        lines.append(f"{tm.top + j:>{label}} " + "  ".join(row))
    lines += _legend(tm)
    lines += _walls(tm)
    if tm.things:
        lines.append("On screen: " + ", ".join(f"{t.word} ({t.x},{t.y})" for t in tm.things))
    return "\n".join(lines)


def render_compact(tm: TileMap) -> list[str]:
    """A narrower rendering for tools/play.py's side panel (about 35 characters): one space
    between columns and only the last digit of each x in the top line. For people, not models."""
    label = max(len(str(tm.top)), len(str(tm.top + tm.height - 1)))
    lines = [_header(tm),
             f"x {tm.left}..{tm.left + tm.width - 1}",
             " " * (label + 1) + " ".join(str((tm.left + i) % 10) for i in range(tm.width))]
    for j, row in enumerate(tm.rows):
        lines.append(f"{tm.top + j:>{label}} " + " ".join(row))
    lines += _legend(tm)
    lines += _walls(tm)
    if tm.things:
        lines.append("On screen: " + ", ".join(f"{t.word} ({t.x},{t.y})" for t in tm.things))
    return lines


def read_map_text(bridge, profile, mode_state=None) -> str | None:
    """``render(read_tilemap(...))``, or None when there is no map on screen."""
    tm = read_tilemap(bridge, profile, mode_state)
    return None if tm is None else render(tm)


# --- What the map promises about one step --------------------------------------------------

def predict_step(tm: TileMap, direction: str) -> str:
    """What the map says one press of ``direction`` does from where the player stands:
    ``move``, ``jump``, ``blocked`` or ``warp``. Uses only what the rendered map shows, so a
    test that compares this with the game measures what the model is told."""
    px, py = tm.player
    if tm.under == PRESS_WARP and tm.press.get((px, py)) == direction:
        return "warp"
    dx, dy = DIRECTIONS[direction]
    target = tm.at(px + dx, py + dy)
    edge = tuple(sorted(((px, py), (px + dx, py + dy)), key=lambda t: (t[1], t[0])))
    if edge in tm.walls and target not in LEDGE.values():
        return "blocked"
    if target in (OPEN, GRASS, PRESS_WARP):
        return "move"
    if target == WATER:
        return "move" if tm.surfing else "blocked"
    if target == STEP_WARP:
        return "warp"
    if target == DOOR:
        return "warp" if direction == "up" else "blocked"
    if target in LEDGE.values():
        return "jump" if target == LEDGE[direction] else "blocked"
    return "blocked"


# --- What stood in the way of a blocked step ------------------------------------------------

_JUMP_FROM = {"down": "above", "up": "below", "left": "the right", "right": "the left"}


def blocked_note(bridge, profile, direction: str, mode_state=None) -> str | None:
    """One plain sentence on what stands on the tile the player tried to enter by pressing
    ``direction`` from where they stand now, in the words of the text map's legend; None when
    the map is not on screen or the tile is one the map shows as walkable (a script pushed the
    player back, someone moved: the kind cannot be told). Read-only; call it on the settled
    frame after a blocked press (or before a press that cannot succeed)."""
    tm = read_tilemap(bridge, profile, mode_state)
    if tm is None or direction not in DIRECTIONS:
        return None
    px, py = tm.player
    dx, dy = DIRECTIONS[direction]
    x, y = px + dx, py + dy
    cell = tm.at(x, y)
    if cell is None:
        return None
    g = FieldGrid(bridge, profile, px - 2, py - 2, 5, 5)
    if cell in (PERSON, THING):
        thing = next((t for t in tm.things if (t.x, t.y) == (x, y) and ANOTHER_LEVEL not in t.word), None)
        if thing is None:
            return None
        if cell == PERSON:
            text = f"A person ({thing.word}) is in the way at ({x},{y})."
        else:
            text = f"An object ({thing.word}) is in the way at ({x},{y})."
    elif cell in LEDGE.values():
        jump = next(d for d, glyph in LEDGE.items() if glyph == cell)
        if jump == direction:
            return None          # the way it can be jumped: the map cannot say why the jump failed
        text = f"A ledge is in the way at ({x},{y}): it can only be jumped {jump} from {_JUMP_FROM[jump]}."
    elif g.closed_between((px, py), direction) and cell != BLOCKED:
        a, b = sorted(((px, py), (x, y)), key=lambda t: (t[1], t[0]))
        text = f"A wall is in the way between ({a[0]},{a[1]}) and ({b[0]},{b[1]})."
    elif cell == SIGN:
        text = f"A sign is in the way at ({x},{y}): face it and press A to read it."
    elif cell == COUNTER:
        text = f"A counter is in the way at ({x},{y}): talk across it."
    elif cell == DOOR:
        if direction == "up":
            return None
        text = f"A door is in the way at ({x},{y}): walk up into it."
    elif cell == WATER:
        text = f"Water is in the way at ({x},{y}): it cannot be walked on."
    elif cell == BLOCKED:
        if g.off_map_edge(x, y):
            text = f"The edge of this place is at ({x},{y}): no other place connects there."
        elif g.classify(x, y, 0)[0] != BLOCKED:      # open to a player on any level but this one
            text = f"The tile at ({x},{y}) is on another level: you cannot step onto it from here."
        else:
            text = f"The tile at ({x},{y}) is blocked: it cannot be walked on."
    else:
        return None
    if tm.under == PRESS_WARP and tm.press.get((px, py)) not in (None, direction):
        kind = "stairs" if (px, py) in tm.stairs else "an exit mat"
        text += f" You are on {kind}: press {tm.press[(px, py)].upper()} to use it."
    return text
