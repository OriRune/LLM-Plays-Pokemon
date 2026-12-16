"""A text map of the tiles on screen (the ``tile_grid`` help switch), read from RAM.

``read_tilemap(bridge, profile, mode_state=None) -> TileMap | None`` reads the tiles the game
screen shows around the player and classifies each the way the game decides a step into it;
``render(tilemap) -> str`` turns that into the text the model reads (``read_map_text`` does
both). Read-only: nothing here steps the emulator. About 0.3 ms per read and render; the text
is 750 to 1,150 characters (about 210 to 330 tokens) for a full screen. The notes for the
result line (``blocked_note``, ``facing_note``, ``way_back``) are at the end of the module.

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
- Signs (WP2.13). A sign cannot be walked onto. Pressing toward one reads it only facing north or
  south (``TrySetUpWalkIntoSignpostScript`` in src/field_control_avatar.c: never with LEFT or RIGHT
  held; Pokémon Center and Mart signs facing north only; a plain signpost only where a bg event
  sits on it); A while facing it reads it from the sides its bg event allows
  (``BG_EVENT_PLAYER_FACING_*``) or, for the Center, Mart and Indigo Plateau signs, as
  ``GetInteractedMetatileScript`` allows. ``TileMap.signs`` holds both sets per sign; the legend
  gives the usual rule (from below or above by walking, A from any side) and the "On screen" line
  names any sign read otherwise ("sign (24,26) read from below"). ``predict_step`` says ``read``
  where pressing toward a sign reads it (the player stays). Hidden items are bg events too; only
  their kind is read, to skip them. A sign nothing reads from here is either past the map's edge
  (``TileMap.beyond``: "sign (11,81) in the next place, read it from there"; Route 2 shows Viridian
  City's TRAINER TIPS sign at (23,1) two tiles past its south edge, read once the player is in
  Viridian City) or a sign tile with no bg event ("with nothing to read": A and walking into it do
  nothing). Before WP7.11 both were "cannot be read".
- Tiles to look at (WP7.14). A blocked tile that is not a sign, door, person or object and that A
  starts something on (a bg event that is not a hidden item: a notice, a poster; or a metatile
  script: a bookshelf, a PC, a television, a dresser: ``look_sides``) is drawn ``?`` instead of ``#``
  (``TileMap.looks``; ``rows`` keeps ``#``, so the pathfinder and the exploration memory see a wall
  as before). The legend says it is blocked and is looked at by facing it and pressing A; the "On
  screen" line lists them last, coordinates only ("can be looked at with A: (6,5), (4,1) (from
  below)": never what they are), the nearest eight and "and N more"; a tile read from some sides
  only gets "(from below)". A tile nobody can face it from (every side it is read from is a wall,
  water, past the window...) is not marked. "Next to you", ``facing_note`` and ``blocked_note`` use
  the same words; ``predict_step`` is unchanged (such a tile is blocked). Hidden items stay out.
  Never in the exploration memory, the untried lists or the novelty tokens.
- Under the grid: the legend, walls between tiles, "On screen:" (people and things, then doors,
  stairs and entrances, exit mats and signs, each with its tile) and "Next to you:" (the four
  tiles around the player in the legend's words, saying what a press that way does where the
  class alone does not, e.g. "ledge (blocked this way)", "door (walk in)", "sign (walking into it
  reads it)": always the same answer as ``predict_step``). Together they add about 45 tokens at
  3.5 characters a token (about 65 counting each digit as a token) to a typical map.
- A map that needs no counting (WP7.13). Rows and columns at the window's edge that lie wholly
  outside the current map where no connected map goes on (the void around a room, the border trees
  past a town's unconnected side) are left out (``TileMap.view``), so the x labels start at the
  first real column (indoors the window often began at x=-1 with a column of void, and a model
  counting columns from it got every x wrong). Every person and thing drawn gets its own mark, the
  same in the map and in the "On screen" line (``marks``: people ``1`` to ``9``, things ``a`` to
  ``z``, then ``P`` and ``O``), and the legend says once that the coordinates of everything marked
  are in the "On screen" line. ``render(tm, style="spans")`` writes the map as one line per row of
  runs of tiles (``y10: blocked x2-3; open x4-10; 1 x11``) instead of the grid; the grid is the
  default until ``tools/probe_map.py`` has measured which one a model reads better. WP7.16 adds
  ``sparse``, ``rays``, ``cells`` and ``compass`` (``STYLES``; ``render``'s docstring says what each
  is); every style carries the same lines under the map, which only ``compass`` changes (offsets).
  Every style's first line says once which way the axes run (``AXES``, WP7.17: "y grows downward:
  a smaller y is further up/north").
- Rows and columns past the map's edge (WP2.17). Where a connected map goes on, the window shows its
  tiles in this map's coordinates (y80 to y84 on Route 2 are Viridian City's). Every style says so
  right after its first line ("Rows y80 to y84 are the next place, not this one: a step from y79 to
  y80 enters it, and coordinates start again there."), "Next to you" adds "in the next place" to such
  a tile, and a ``rays`` line that crosses the edge ends "(the next place from 1 step away)". The
  place is never named: the screen does not show it until the player crosses.
- The plain text map holds only what the screen shows. ``render(tm, notes)`` with ``MapNotes`` (from
  the exploration memory, ``explore.Explorer.map_notes``) is the memory rendering: the same text with
  where each door, stairs or mat leads and how often it was used, or that it was not entered yet,
  what each sign said, and what each person said or whether they were talked to, in the "On screen"
  and "Next to you" lines. The adapter gives both (``map_text`` and ``map_memory_text``); which one
  the model sees is the core's switch rule.
- Dark caves (WP7.62). While ``gSaveBlock1Ptr->flashLevel`` is not 0 (``flash_level``: a map whose header
  has ``cave`` set, Rock Tunnel's two floors, entered without Flash in use) the screen is black but for a
  circle around the player (``sFlashLevelToRadius``: 24 pixels at level 4), and sprites outside it are not
  drawn either. ``lit_offsets`` follows the game's own scanline circle (``SetFlashScanlineEffectWindowBoundaries``);
  at level 4 it is the 3 x 3 tiles around the player, the four neighbours always among them, which the
  frames of the Codex Sol game in Rock Tunnel match tile for tile. Every other tile is ``DARK`` in ``rows``
  and nothing on it is kept (people, signs, exits, walls, look-at marks); the view is cut to the lit tiles,
  and every style begins with ``DARK_LINE`` ("It is dark here: you can see only about 1 tile around you.").
  Nothing says how to light it. Before WP7.62 the full 15 x 11 map was given in the dark (Sol T1040-1190:
  "Rock Tunnel is nearly pitch black, but the map still shows a passage heading east"). Flash sets the
  level to 0 and the whole screen comes back; the light holds through the cave's stairs and goes on the
  first map outdoors (``FLAG_SYS_FLASH_ACTIVE`` is cleared only there).
- ``None`` unless the field map is what the screen shows (``MAP_DETAILS``: free, walking, a
  field dialog, a yes/no or multichoice box, the start menu, the save dialog, a cutscene)
  with ``CB2_Overworld`` running: no map in battles, the bag, the party screen, fades, warps.

Not shown, on purpose: hidden items, warp destinations, trainers' sight ranges, script
triggers, anything off screen.

Known limits (the walk test in tests/fixtures/tilemap/walk_check.py measures the rest):

- Elevation is judged from the level the player is on now, as the game does for the next step, for
  the player's four neighbours. A tile further away that is blocked only by its level is drawn as it
  is for the level the planner's walk brings the player onto it at (WP7.50, ``_levels_reached``):
  arriving up the Pokémon Center's stairs on level 4, the floor of level 3 is open, since one step
  onto the elevation-0 tiles beside the stairs puts the player on level 0. The walk goes over the
  whole map when the screen's tiles do not reach a tile (WP7.70: Victory Road's level-4 floors) and
  never past a boulder, Cut tree or rock. A level split no walk crosses (a bridge) is drawn as before.
- A person who is mid-step blocks both tiles in the game; the map shows them only on the tile
  they are walking to. A wandering person can also move between the read and the press.
- Spinning floors (WP7.60): an arrow tile is drawn by the way it pushes (``SPIN_MARKS``: ``↑ ↓ ← →``, the
  word styles ``arrow up``...) and a stop tile ``*`` (``stop tile``), with one legend line each; ``rows`` keeps
  ``.`` (``TileMap.spins``). ``predict_step`` says ``slide`` for a press onto an arrow, "Next to you" says where
  that slide ends (``TileMap.slides``, from ``pathfind.slide`` over the whole map, read only when the player
  stands beside an arrow), and the ``rays`` lines stop at an arrow.
- Surfing (WP7.61): water a surfer can cross is drawn as open ground (``.``). Water with its collision bit set,
  rocks in the water, is blocked (``#``) for a surfer and on foot, and a press into it is told "Rocks in the water
  are in the way" (WP7.64; before, ``~`` while surfing and "water" on foot, and the model tried Surf on it). A
  plan made while surfing (``classify`` at the plan's level) keeps to the water: from land (level 3) water is
  ``~`` again. Strength boulders (drawn as objects), currents, ice and sliding tiles are not modelled:
  those floors are drawn as open ground. WP7.72: someone on level 0 or 3 standing on a level-3 tile a surfer would
  land on is drawn in the way, not "(on another level)" (``CanStopSurfing`` asks ``GetObjectEventIdByPosition(x, y,
  3)``; ``lands_on``), and a waterfall (``MB_WATERFALL``) is drawn ``W`` (``WATERFALL_MARK``, word ``waterfall``;
  ``rows`` keeps ``.``): its current pushes a surfer on it south as long as they are on one
  (``ForcedMovement_PushedSouthByCurrent``), so ``predict_step`` says ``blocked`` for a press up from right below it
  and ``pushed`` otherwise, and "Next to you" names the tile the push ends on (``TileMap.pushes``). The planner never
  walks onto one (``pathfind.read_terrain``). Checked from both ends of the Cape Brink waterfall.
- Cycling Road slopes (WP7.63), only while the player rides the bicycle: drawn ``=`` (``;`` with tall grass on it;
  the word styles ``slope``, ``slope with tall grass``) with one legend line (``TileMap.slopes``; ``rows`` keeps
  ``.`` and ``,``); ``predict_step`` says ``slope`` for a press that rides it and "Next to you" says where that
  press takes the bike and where it rolls when let go (``TileMap.rides``, from ``pathfind.slope_press`` over the
  whole map, read only on or beside a slope); the ``rays`` lines stop at a slope.
- Floor switches (WP7.65): a tile whose behaviour is ``MB_STRENGTH_BUTTON`` (Victory Road's three floors) is drawn
  ``+`` (the word styles ``floor switch``) with a legend line, named in "On screen" ("floor switch (7,7)") and in
  "Next to you"; ``rows`` keeps ``.`` (``TileMap.switches``), so it is ground to everything else. What it does is
  never said: a boulder on it runs the map's script, and the result line tells the tiles that changed
  (``ground.py``).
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
TERRAIN_SHIFT, TERRAIN_WATER = 9, 2     # METATILE_ATTRIBUTE_TERRAIN (0x3E00), TILE_TERRAIN_WATER (tested as a bit)

# struct MapHeader (include/global.fieldmap.h)
HEADER_LAYOUT = 0x00             # const struct MapLayout *mapLayout
HEADER_EVENTS = 0x04             # const struct MapEvents *events
# struct MapLayout
LAYOUT_PRIMARY = 0x10            # const struct Tileset *primaryTileset (secondary at +0x14)
# struct Tileset
TILESET_ATTRIBUTES = 0x14        # const u32 *metatileAttributes
# struct MapEvents: u8 objectEventCount, warpCount, coordEventCount, bgEventCount; then pointers
EVENTS_WARP_COUNT = 0x01
EVENTS_BG_COUNT = 0x03
EVENTS_WARPS = 0x08              # const struct WarpEvent *warps
EVENTS_COORD_COUNT = 0x02
EVENTS_COORDS = 0x0C             # const struct CoordEvent *coordEvents
COORD_EVENT_SIZE = 16            # struct CoordEvent: u16 x, y; u8 elevation; (pad) u16 trigger, index; (pad) const u8 *script
COORD_EVENT_VAR = 0x06           # u16 trigger (the var the script waits on)
COORD_EVENT_VALUE = 0x08         # u16 index (the var's value it runs at)
COORD_EVENT_SCRIPT = 0x0C
EVENTS_BG = 0x10                 # const struct BgEvent *bgEvents
WARP_EVENT_SIZE = 8              # struct WarpEvent: s16 x, y; u8 elevation, warpId, mapNum, mapGroup
BG_EVENT_SIZE = 12               # struct BgEvent: u16 x, y; u8 elevation, kind; (pad); union bgUnion
BG_EVENT_SCRIPT = 0x08           # struct BgEvent: bgUnion.script (const u8 *), after two bytes of padding
#: BG_EVENT_PLAYER_FACING_* (include/constants/event_bg.h): the side of the tile the player stands
#: on to read it with A (``GetInteractedBackgroundEventScript``). Kinds 5 to 7 are hidden items,
#: which are never read here.
BG_KIND_SIDES = {0: frozenset({"below", "above", "left", "right"}), 1: frozenset({"below"}),
                 2: frozenset({"above"}), 3: frozenset({"left"}), 4: frozenset({"right"})}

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
OBJ_MOVEMENT_TYPE = 0x06         # u8 movementType (include/global.fieldmap.h)
OBJ_CURRENT_BEHAVIOR = 0x1E      # u8 currentMetatileBehavior
OBJ_INVISIBLE_BIT = 0x20

# struct PlayerAvatar (include/global.fieldmap.h)
AVATAR_FLAGS = 0x00              # u8 flags: PLAYER_AVATAR_FLAG_SURFING is bit 3
AVATAR_OBJECT_ID = 0x05          # u8 objectEventId
AVATAR_FLAG_SURFING = 0x08
AVATAR_FLAG_BIKE = 0x02 | 0x04    # PLAYER_AVATAR_FLAG_MACH_BIKE | PLAYER_AVATAR_FLAG_ACRO_BIKE (FireRed's bicycle: MACH)

# struct ConnectionFlags (src/fieldmap.c): u8 south:1, north:1, west:1, east:1
CONNECTION_SOUTH, CONNECTION_NORTH, CONNECTION_WEST, CONNECTION_EAST = 1, 2, 4, 8

SB1_POS = 0x00                   # struct SaveBlock1: struct Coords16 pos (the camera's tile)
SB1_FLASH_LEVEL = 0x30           # struct SaveBlock1: u8 flashLevel (include/global.h); 0 is full light
MAIN_CALLBACK2 = 0x04            # struct Main: MainCallback callback2

# Dark caves (WP7.62). src/field_screen_effect.c: sFlashLevelToRadius[] = { 200, 72, 56, 40, 24 }, a circle
# of that radius in pixels drawn around (120, 80) by WriteFlashScanlineEffectBuffer as window 0, one span a
# scanline (SetFlashScanlineEffectWindowBoundaries); outside it only BG0 (the text boxes) is drawn
# (overworld.c: WINOUT_WIN01_BG0), so neither the map nor any sprite is seen there.
FLASH_RADII = (200, 72, 56, 40, 24)
FLASH_CENTER = (120, 80)
LIT_MIN_PIXELS = 32
"""Lit pixels a tile needs to count as seen: the circle of level 4 also lights a sliver of 12 pixels (the
scanline algorithm's rounding) along the top of the tile two below the player, which shows nothing."""

# The screen (240 x 160 pixels, 16-pixel tiles) around the camera tile.
VIEW_LEFT, VIEW_RIGHT = 7, 7
VIEW_UP, VIEW_DOWN = 5, 5

FACING = {1: "down", 2: "up", 3: "left", 4: "right"}   # DIR_SOUTH, DIR_NORTH, DIR_WEST, DIR_EAST
DIRECTIONS = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
SIDE = {"up": "below", "down": "above", "left": "right", "right": "left"}
"""The side of a tile the player stands on when pressing (or facing) a direction toward it."""
ALL_SIDES = frozenset(SIDE.values())
SIGN_WALK_DEFAULT = frozenset({"below", "above"})

# --- Tile classes -------------------------------------------------------------------------

OPEN, BLOCKED, GRASS, WATER = ".", "#", ",", "~"
LEDGE = {"down": "v", "up": "^", "left": "<", "right": ">"}
DOOR, STEP_WARP, PRESS_WARP, SIGN, COUNTER = "D", "E", "X", "S", "C"
PERSON, THING, PLAYER = "P", "O", "@"
LOOK = "?"
"""A blocked tile that A starts something on (WP7.14): a bg event that is not a hidden item, or a
metatile script (a bookshelf, a PC, a television, a notice). Drawn by the rendering over a ``#``;
``TileMap.rows`` keeps ``#`` there, and ``TileMap.looks`` lists these tiles."""
SPIN_STOP = "stop"
"""``FieldGrid.spin`` and ``TileMap.spins`` of a stop tile (``MB_STOP_SPINNING``): a slide ends on it (WP7.60)."""
SPIN_MARKS = {"up": "↑", "down": "↓", "left": "←", "right": "→", SPIN_STOP: "*"}
"""How the renderings draw a spinning arrow (by the way it pushes) and a stop tile (WP7.60). ``rows`` keeps
``.`` there, as for ``LOOK``: a spinning floor is open ground a step may enter, and only what happens after
the step differs."""
SWITCH_MARK = "+"
"""How the renderings draw a floor switch (``MB_STRENGTH_BUTTON``, WP7.65): open ground, kept ``.`` in ``rows`` (the
planner, the exploration memory and the novelty tokens see ground). Only named, never explained: what one does is
for the player to find out (rule 8)."""
SWITCH_WORD = "floor switch"
ICE, THIN_ICE, CRACKED_ICE = "ice", "thin ice", "cracked ice"
"""``FieldGrid.ice`` and ``TileMap.ice`` (WP7.78): ``MB_ICE``, a player who steps onto it slides on the same way
(``ForcedMovement_Slip``) until off it or stopped; ``MB_THIN_ICE``, plain ground that cracks under a step;
``MB_CRACKED_ICE``, ground that breaks under the next one and drops the player to the floor below
(``IcefallCaveIcePerStepCallback``). Only named, but for the slide: what breaks is for the player to find out."""
ICE_MARKS = {ICE: "I", THIN_ICE: "T", CRACKED_ICE: "K"}
"""How the renderings draw them (``rows`` keeps ``.``, as for ``SPIN_MARKS``)."""
ICE_LEGENDS = {ICE: "ice: stepping onto it slides you on the same way until you are off it or something stops you",
               THIN_ICE: "thin ice", CRACKED_ICE: "cracked ice"}
WATERFALL_MARK = "W"
"""How the renderings draw a waterfall a surfer faces (``TileMap.waterfalls``, WP7.72). ``rows`` keeps ``.``: it is
water a step may enter, and only what its current does after the step differs (as ``SPIN_MARKS``)."""
WATERFALL_WORD = "waterfall"
WATERFALL_LEGEND = f"{WATERFALL_WORD}: its current pushes anyone who swims onto it down (south), so it cannot be swum up"
"""What the game does (``ForcedMovement_PushedSouthByCurrent`` while on ``MB_WATERFALL``): nothing of how else it
might be climbed (rule 8)."""
DARK = "%"
"""A tile on screen that the dark hides (WP7.62): outside the lit circle of a cave whose flash level is not 0.
``TileMap.rows`` holds it there, so nothing that reads the rows (the exploration memory, the notes) learns what
the tile is."""
DARK_LINE = "It is dark here: you can see only about {n} {tiles} around you."
"""The first line of every text map while the map is dark (WP7.62). Neutral on purpose: no word of how to
light it (rule 8)."""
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
    if profile.game_code not in ("BPRE", "BPGE"):     # LeafGreen shares FireRed's tables (WP9.1)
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
        self.fast_water = v["MB_FAST_WATER"]       # GetInteractedWaterScript: "The current is much too fast!"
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
        # src/field_control_avatar.c GetFacingSignpostType / TrySetUpWalkIntoSignpostScript: the
        # Pokémon Center and Mart signs open only facing north; the Indigo Plateau signs facing
        # north or south; a plain signpost facing north or south when a bg event sits on it.
        self.north_signs = {v["MB_POKEMON_CENTER_SIGN"], v["MB_POKEMART_SIGN"]}
        self.indigo_signs = {v["MB_INDIGO_PLATEAU_SIGN_1"], v["MB_INDIGO_PLATEAU_SIGN_2"]}
        self.signpost = v["MB_SIGNPOST"]
        # GetInteractedMetatileScript: tiles that A starts a script on, from any side or only
        # facing north (MetatileBehavior_IsPlayerFacing*). The "polished window" and "beautiful
        # sky window" checks both test MB_BLINKING_LIGHTS in pret, so MB_WINDOW and MB_PORTHOLE
        # start nothing.
        self.look_any = {v[n] for n in (
            "MB_PC", "MB_REGION_MAP", "MB_BOOKSHELF", "MB_POKEMART_SHELF", "MB_FOOD", "MB_IMPRESSIVE_MACHINE",
            "MB_BLUEPRINTS", "MB_VIDEO_GAME", "MB_BURGLARY", "MB_COMPUTER", "MB_TRAINER_TOWER_MONITOR",
            "MB_CABINET", "MB_KITCHEN", "MB_DRESSER", "MB_SNACKS", "MB_PAINTING", "MB_POWER_PLANT_MACHINE",
            "MB_TELEPHONE", "MB_ADVERTISING_POSTER", "MB_FOOD_SMELLS_TASTY", "MB_TRASH_BIN", "MB_CUP",
            "MB_BLINKING_LIGHTS", "MB_NEATLY_LINED_UP_TOOLS", "MB_QUESTIONNAIRE",
            "MB_INDIGO_PLATEAU_SIGN_1", "MB_INDIGO_PLATEAU_SIGN_2")}
        self.look_north = {v[n] for n in ("MB_TELEVISION", "MB_CABLE_CLUB_WIRELESS_MONITOR", "MB_BATTLE_RECORDS",
                                         "MB_POKEMART_SIGN", "MB_POKEMON_CENTER_SIGN")}
        self.counter = v["MB_COUNTER"]
        self.waterfall = v["MB_WATERFALL"]          # its current pushes a surfer south (WP7.72)
        self.fall_warp = v["MB_FALL_WARP"]          # a hole: a pushed boulder falls through it (WP7.61)
        self.strength_button = v["MB_STRENGTH_BUTTON"]
        self.pull_down = {v["MB_CYCLING_ROAD_PULL_DOWN"], v["MB_CYCLING_ROAD_PULL_DOWN_GRASS"]}   # Cycling Road
        # MetatileBehavior_IsSpin{Right,Left,Up,Down} and _IsStopSpinning (WP7.60): the spinning floors of
        # the Rocket Hideout and the Viridian Gym (``ForcedMovement_Spin*`` in src/field_player_avatar.c)
        self.ice = {v["MB_ICE"]: ICE, v["MB_THIN_ICE"]: THIN_ICE, v["MB_CRACKED_ICE"]: CRACKED_ICE}      # WP7.78
        self.spins = {v["MB_SPIN_RIGHT"]: "right", v["MB_SPIN_LEFT"]: "left",
                      v["MB_SPIN_UP"]: "up", v["MB_SPIN_DOWN"]: "down", v["MB_STOP_SPINNING"]: SPIN_STOP}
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
    moves: str | None = None
    """How its movement type moves a person or Pokémon around (``moving_words``: "walks left and right"), or None
    for one that stays on its tile (WP7.76)."""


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
    signs: dict = field(default_factory=dict)
    """For each ``S`` tile: ``(walk, look)``, the sides of it (``below``, ``above``, ``left``,
    ``right``: where the player stands) from which pressing toward it reads it, and from which A
    while facing it reads it (see ``sign_sides``). A sign missing here is read from nowhere."""
    sign_ids: dict = field(default_factory=dict)
    """For each ``S`` tile of the current map, the script of its bg event (``sign_scripts``), 0 when
    it has none (a Pokémon Center or Mart sign, read by its metatile): which sign it belongs to."""
    beyond: frozenset = frozenset()
    """``S`` tiles past the edge of the current map, in a connected map (WP7.11). The game looks a
    sign's text up in the bg events of the map the player is on (``GetBackgroundEventAtPosition``
    with ``gMapHeader``), so such a sign is read only from the map it belongs to: when nothing
    reads it from here, the texts say it belongs to the next place instead of "nothing to read"."""
    looks: dict = field(default_factory=dict)
    """For each blocked tile on screen that A starts something on (``LOOK``, WP7.14), the sides of it
    (``below``, ``above``, ``left``, ``right``: where the player stands) from which A while facing
    it does so (``look_sides``). The tile stays ``#`` in ``rows``; only the rendering marks it.
    Hidden items (bg kinds 5 to 7) are not in it, nor are signs, doors, people or objects."""
    view: tuple[int, int, int, int] | None = None
    """The tiles the text shows, ``(x0, y0, x1, y1)`` inclusive (WP7.13): the window less the
    outer rows and columns that lie wholly outside the current map where no connected map goes
    on (``FieldGrid.off_map_edge`` on every tile). None: the whole window. Only the rendering
    uses it; ``rows``, ``at`` and the exploration memory keep the whole window."""
    closed: frozenset = frozenset()
    """The sides (``up``, ``down``, ``left``, ``right``) of the current map where no other map
    connects (``gMapConnectionFlags``, WP7.24): nothing past that edge can lead on, so the exploration
    memory knows how far the place goes that way once its last row or column has been on screen. Every
    side of a room. Empty when not read (a tile map made by hand)."""
    size: tuple[int, int] | None = None
    """The current map's width and height in tiles; None for a tile map made by hand."""
    spins: dict = field(default_factory=dict)
    """For each open tile on screen that is a spinning floor (WP7.60), the way its arrow pushes (``up``,
    ``down``, ``left``, ``right``) or ``SPIN_STOP`` for a stop tile (``FieldGrid.spin``). ``rows`` keeps
    ``.`` there; the renderings draw ``SPIN_MARKS``."""
    slides: dict = field(default_factory=dict)
    """For each direction whose neighbour of the player is a spinning arrow: the tile a press that way
    leaves the player on (``pathfind.slide`` over the whole map, people included), or None when the
    planner does not follow that slide (it would go over a warp or never end). Sliding ice too (WP7.78)."""
    ice: dict = field(default_factory=dict)
    """The open tiles on screen that are ice: tile -> ``ICE``, ``THIN_ICE`` or ``CRACKED_ICE`` (WP7.78)."""
    lit: frozenset | None = None
    """While the map is dark (WP7.62, ``flash_level`` not 0): the tiles the lit circle shows (``lit_offsets``
    around the player); every other tile of the window is ``DARK`` in ``rows``, and nothing on it (people,
    signs, exits, walls, look-at marks) is kept. None when the whole screen is lit."""
    dark_reach: int = 0
    """While dark: how many tiles the light reaches straight out from the player (1 at the darkest)."""
    slopes: frozenset = frozenset()
    """The open and grass tiles on screen that are a Cycling Road slope, while the player rides the bicycle
    (WP7.63; empty on foot, where they are plain ground). ``rows`` keeps ``.`` and ``,``; the renderings draw
    ``SLOPE_MARKS``."""
    switches: frozenset = frozenset()
    """The open and grass tiles on screen that are a floor switch (``MB_STRENGTH_BUTTON``, WP7.65). ``rows`` keeps
    ``.`` and ``,``; the renderings draw ``SWITCH_MARK``."""
    holes: frozenset = frozenset()
    """The step-warp tiles on screen that are a hole (``MB_FALL_WARP``; WP7.74): one way down, told as a hole, not as
    "stairs or entrance" (Terra T8286 called Victory Road 3F's (34,18) "the southern stairs that loop back")."""
    pressed: dict = field(default_factory=dict)
    """For each tile of ``switches`` that a coord event of the map sits on (the script a boulder pushed onto it runs,
    ``HandleBoulderActivateVictoryRoadSwitch``): whether the var that event names is set now (not 0), which its
    script reads as "already pressed" (WP7.74, ``switch_pressed``). A switch with no such event is not in it. Read
    from RAM, so the map never shows it: the adapter adds it to the facts (``switch_facts_line``), under ``ram_facts``."""
    rides: dict = field(default_factory=dict)
    """For each direction a press of the bicycle rides the slope (the player on a slope, or the tile that way is
    one): ``pathfind.SlopeMove`` of that press (people included), or None when the planner does not follow it."""
    swims: frozenset = frozenset()
    """The open tiles on screen that are water the player surfs on (item 120), only while the player surfs: ``rows``
    draws them ``.`` as a surfer crosses them, and the goal notes called them "open ground" (Luna T55204)."""
    waterfalls: frozenset = frozenset()
    """The tiles on screen that are a waterfall (``MB_WATERFALL``) drawn as water a surfer crosses (WP7.72): only
    while the player surfs. ``rows`` keeps ``.``; the renderings draw ``WATERFALL_MARK``."""
    pushes: dict = field(default_factory=dict)
    """For each direction whose neighbour of the player is one of ``waterfalls``: the tile the waterfall's current
    leaves the player on after a press that way (``ForcedMovement_PushedSouthByCurrent``, repeated while on a
    waterfall), the player's own tile for a press up from right below it, or None when the push goes past the
    window (WP7.72)."""

    @property
    def dark(self) -> bool:
        return self.lit is not None

    def past_edge(self, x: int, y: int) -> bool:
        """(x, y) lies past the current map's edge, in the map connected there (WP2.17): not past a
        ``closed`` side, whose rows and columns are never shown (``view``) but which "Next to you"
        names (a room's wall was "blocked in the next place" until Dec 1, 2026). The text says such rows
        are the next place, which a step across the edge enters: L T153 to T157 pressed DOWN into
        Viridian City three times to read "the sign just below me", which was Viridian City's.
        Never named: the plain map shows only what the screen shows."""
        if self.size is None:
            return False
        w, h = self.size
        past = {side for side, out in (("left", x < 0), ("right", x >= w), ("up", y < 0), ("down", y >= h)) if out}
        return bool(past - self.closed)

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

    def looks_at(self, x: int, y: int) -> bool:
        """True when (x, y) is a ``LOOK`` tile."""
        return (x, y) in self.looks

    @property
    def shown(self) -> tuple[int, int, int, int]:
        """``view``, or the whole window when there is none."""
        if self.view is not None:
            return self.view
        return self.left, self.top, self.left + self.width - 1, self.top + self.height - 1

    def in_view(self, x: int, y: int) -> bool:
        x0, y0, x1, y1 = self.shown
        return x0 <= x <= x1 and y0 <= y <= y1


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


def _surf_terrain(attrs: tuple[bytes, bytes], metatile: int) -> bool:
    """Surf can start facing this metatile: ``MetatileAtCoordsIsWaterTile``, the water bit of its terrain attribute
    (``METATILE_ATTRIBUTE_TERRAIN``), which the game asks for beside the level and the collision
    (``IsPlayerFacingSurfableFishableWater``). Every water tile of FireRed that can be swum on has it but those of
    Cycling Road: 751 tiles of Route 17 and the 46 along Route 18's road (WP7.82; the bicycle does not matter, and
    it cannot be got off there: ``FLAG_SYS_ON_CYCLING_ROAD``)."""
    if metatile < NUM_METATILES_IN_PRIMARY:
        table, index = attrs[0], metatile
    elif metatile < NUM_METATILES_TOTAL:
        table, index = attrs[1], metatile - NUM_METATILES_IN_PRIMARY
    else:
        return False
    return bool(int.from_bytes(table[index * 4:index * 4 + 4], "little") >> TERRAIN_SHIFT & TERRAIN_WATER)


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


def coord_row(bridge, profile, tile: tuple[int, int], header: int | None = None) -> frozenset:
    """The tiles of every coord event of the current map (a tile whose step runs a script by itself, ROM data)
    that runs the same script on the same var and value as the one at ``tile``: one guard's row (Route 23's
    Cascade Badge guard runs from (10..12,148) and (13..14,149)). Empty when ``tile`` holds none (or only a
    weather event, which has no script). The exploration memory asks only once one of them stopped the player
    (WP7.52, the user's decision of Dec 5, 2026: a row that turned the player back once is known uncrossable,
    as a person playing sees it).

    Since WP7.57 a row is also the events next to one another (corners included) on the same var and value whose
    scripts lead into the same scene (``_scene_of``): the Saffron gates' guards (Route 5's south, Route 6's north,
    Route 7's east and Route 8's west entrances) have one script per tile, ``GuardTriggerLeft``, ``Mid`` and
    ``Right``, each setting ``VAR_TEMP_1`` and going to the same ``GuardTrigger``; the row was one tile, and walks
    went round through the next tile into the same guard (Route 6's north entrance, Dec 6, 2026: four times).
    ``header``: a map header's ROM address to read instead of the current map's (tools, tests)."""
    events = bridge.read32((profile.symbol("gMapHeader") if header is None else header) + HEADER_EVENTS)
    count = bridge.read8(events + EVENTS_COORD_COUNT)
    if not count:
        return frozenset()
    data = bridge.read_range(bridge.read32(events + EVENTS_COORDS), count * COORD_EVENT_SIZE)
    found: list[tuple[tuple[int, int], tuple[int, int, int], tuple[int, int, int]]] = []
    for i in range(count):
        base = i * COORD_EVENT_SIZE
        x, y = struct.unpack_from("<HH", data, base)
        var, value = struct.unpack_from("<HH", data, base + COORD_EVENT_VAR)
        script = struct.unpack_from("<I", data, base + COORD_EVENT_SCRIPT)[0]
        if script:
            found.append(((x, y), (script, var, value), (_scene_of(bridge, script), var, value)))
    row = [e for e in found if e[0] == tuple(tile)]
    rest = [e for e in found if e[0] != tuple(tile)]
    grew = bool(row)
    while grew:
        grew = False
        for e in list(rest):
            if any(e[1] == f[1] or (e[2] == f[2] and max(abs(e[0][0] - f[0][0]), abs(e[0][1] - f[0][1])) <= 1)
                   for f in row):
                row.append(e)
                rest.remove(e)
                grew = True
    return frozenset(e[0] for e in row) if row else frozenset()


# The commands a coord event's script may start with before its scene (asm/macros/event.inc lengths, opcodes from
# data/script_cmd_table.inc): lockall, lock, setvar, bufferstdstring, textcolor; and goto, which is followed.
_PRELUDE = {0x69: 1, 0x6A: 1, 0x16: 5, 0x84: 4, 0xC7: 2}
_OP_GOTO = 0x05


def _scene_of(bridge, script: int) -> int:
    """Where the scene of a coord event's ``script`` starts: past the commands that only set it up
    (``_PRELUDE``) and the ``goto`` into a script shared with the neighbouring tiles (ROM data)."""
    pc = script
    for _ in range(12):
        if not 0x08000000 <= pc < 0x0A000000:
            break
        head = bridge.read_range(pc, 5)
        if head[0] == _OP_GOTO:
            pc = struct.unpack_from("<I", head, 1)[0]
        elif head[0] in _PRELUDE:
            pc += _PRELUDE[head[0]]
        else:
            break
    return pc


SB1_LOCATION_WARP_ID = 0x06      # struct SaveBlock1: struct WarpData location (at 0x04): s8 mapGroup, s8 mapNum, s8 warpId


def arrival_warp(bridge, profile) -> tuple[int, int] | None:
    """The tile of the warp event the player came into the current map through: ``gSaveBlock1Ptr->
    location`` is the warp applied last (``ApplyCurrentWarp``) and ``SetPlayerCoordsFromWarp`` put the
    player on ``warps[location.warpId]`` when that id is one of the map's warps. A map's edge, a white-out,
    Fly and Escape Rope set no warp id (-1): None. The id stays until the next warp, so this holds after a
    scene has walked the player elsewhere (WP7.39: the side stairs of Route 4's Pokémon Center 2F, where
    the game steps the player off the stairs before the first settled reading and a scene then walks
    them away, were left "not used yet"). Read-only."""
    sb1 = bridge.read32(profile.symbol("gSaveBlock1Ptr"))
    warp_id = struct.unpack("<b", bytes([bridge.read8(sb1 + SB1_LOCATION_WARP_ID)]))[0]
    if warp_id < 0:
        return None
    events = bridge.read32(profile.symbol("gMapHeader") + HEADER_EVENTS)
    if warp_id >= bridge.read8(events + EVENTS_WARP_COUNT):
        return None
    x, y = struct.unpack("<hh", bridge.read_range(bridge.read32(events + EVENTS_WARPS) + warp_id * WARP_EVENT_SIZE, 4))
    return (x, y)


def warp_destinations(bridge, header: int) -> dict[tuple[int, int], tuple[int, int, int]]:
    """(x, y) -> (elevation, map group, map number) of each warp event of the current map (ROM
    data). Only for saying which way leads back to the place just left; never rendered."""
    events = bridge.read32(header + HEADER_EVENTS)
    count = bridge.read8(events + EVENTS_WARP_COUNT)
    if not count:
        return {}
    data = bridge.read_range(bridge.read32(events + EVENTS_WARPS), count * WARP_EVENT_SIZE)
    out: dict[tuple[int, int], tuple[int, int, int]] = {}
    for i in range(count):
        x, y, elevation, _warp_id, num, group = struct.unpack_from("<hhBBBB", data, i * WARP_EVENT_SIZE)
        out.setdefault((x, y), (elevation, group, num))
    return out


def sign_events(bridge, header: int) -> dict[tuple[int, int], list[tuple[int, int]]]:
    """(x, y) -> [(elevation, kind)] of the current map's bg events that are read with A (kinds
    ``BG_KIND_SIDES``; hidden items are skipped by their kind and nothing else of them is read)."""
    events = bridge.read32(header + HEADER_EVENTS)
    count = bridge.read8(events + EVENTS_BG_COUNT)
    if not count:
        return {}
    data = bridge.read_range(bridge.read32(events + EVENTS_BG), count * BG_EVENT_SIZE)
    out: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for i in range(count):
        x, y, elevation, kind = struct.unpack_from("<HHBB", data, i * BG_EVENT_SIZE)
        if kind in BG_KIND_SIDES:
            out.setdefault((x, y), []).append((elevation, kind))
    return out


def sign_scripts(bridge, header: int) -> dict[tuple[int, int], int]:
    """(x, y) -> the script pointer of the current map's first bg event there that is read with A
    (``BG_KIND_SIDES``): which sign a tile belongs to, so that two tiles of one sign (the same
    script) count as one and two signs side by side (Oak's lab, (6,1) and (7,1)) as two (WP7.12)."""
    events = bridge.read32(header + HEADER_EVENTS)
    count = bridge.read8(events + EVENTS_BG_COUNT)
    if not count:
        return {}
    data = bridge.read_range(bridge.read32(events + EVENTS_BG), count * BG_EVENT_SIZE)
    out: dict[tuple[int, int], int] = {}
    for i in range(count):
        x, y, _, kind = struct.unpack_from("<HHBB", data, i * BG_EVENT_SIZE)
        if kind in BG_KIND_SIDES:
            out.setdefault((x, y), struct.unpack_from("<I", data, i * BG_EVENT_SIZE + BG_EVENT_SCRIPT)[0])
    return out


def _bg_sides(bgs, tile, level: int) -> frozenset:
    """Sides A reads a bg event on ``tile`` from (``GetBackgroundEventAtPosition``: the event's
    elevation is 0 or the level the player reads it at)."""
    sides: set[str] = set()
    for elevation, kind in bgs.get(tile, ()):
        if elevation in (0, level):
            sides |= BG_KIND_SIDES[kind]
    return frozenset(sides)


def look_sides(mb: _Behaviors, behavior: int | None, bgs, tile, level: int) -> frozenset:
    """Sides from which A while facing ``tile`` starts something there that is not a person: a bg
    event (a sign, a notice) or a metatile script (``GetInteractedMetatileScript``)."""
    sides = set(_bg_sides(bgs, tile, level))
    if behavior in mb.look_any:
        sides |= ALL_SIDES
    elif behavior in mb.look_north:
        sides.add("below")
    return frozenset(sides)


def sign_sides(mb: _Behaviors, behavior: int | None, bgs, tile, level: int) -> tuple[frozenset, frozenset]:
    """(walk, look) for a sign tile: the sides from which pressing toward it reads it
    (``TrySetUpWalkIntoSignpostScript``: only facing north or south, never with LEFT or RIGHT
    held), and those from which A while facing it does."""
    if behavior in mb.north_signs:
        walk = frozenset({"below"})
    elif behavior in mb.indigo_signs:
        walk = SIGN_WALK_DEFAULT
    elif behavior == mb.signpost and bgs.get(tile) and any(e in (0, level) for e, _ in bgs[tile]):
        walk = SIGN_WALK_DEFAULT
    else:
        walk = frozenset()
    return walk, look_sides(mb, behavior, bgs, tile, level)


def object_word(bridge, profile, gfx: int) -> tuple[str, str]:
    """(plain word, category) for an object's ``graphicsId`` (profile data ``field.OBJECT_GFX``);
    ids from ``OBJ_EVENT_GFX_VARS`` on are read through ``VAR_OBJ_GFX_ID_*`` as the game does."""
    tables = _field_tables(profile)
    if gfx >= tables.OBJECT_GFX_VARS:
        from harness.gen3.reader import Reader
        gfx = Reader(bridge, profile).var(profile.var_id("VAR_OBJ_GFX_ID_0") + gfx - tables.OBJECT_GFX_VARS) & 0xFF
    _, word, category = tables.OBJECT_GFX.get(gfx, ("", "someone", "person"))
    return word, category


DOLL_SCRIPTS = ("FourIsland_LoreleisHouse_EventScript_Doll", "SaffronCity_CopycatsHouse_2F_EventScript_Doll")
"""The scripts of the stuffed Pokémon that stand about in two houses: drawn with a Pokémon's sprite, but objects."""
_DOLL_CACHE: dict[int, frozenset[int]] = {}


def _doll_ids(bridge, profile) -> frozenset[int]:
    """The local ids of the current map's objects whose script is one of ``DOLL_SCRIPTS`` (ROM data, cached by
    the address of the map's events; struct ObjectEventTemplate: localId 0x00, script 0x10, 0x18 bytes)."""
    events = bridge.read32(profile.symbol("gMapHeader") + HEADER_EVENTS)
    found = _DOLL_CACHE.get(events)
    if found is None:
        count, at = bridge.read8(events), bridge.read32(events + 4)     # objectEventCount, objectEvents
        data = bridge.read_range(at, count * 0x18) if count else b""
        scripts = {profile.symbol(name) for name in DOLL_SCRIPTS}
        found = _DOLL_CACHE[events] = frozenset(
            data[i] for i in range(0, len(data), 0x18) if struct.unpack_from("<I", data, i + 0x10)[0] in scripts)
    return found


def moving_words(movement_type: int) -> str | None:
    """How an object's movement type (``ObjectEvent.movementType``, include/constants/event_object_movement.h) takes
    it off its tile, in plain words, or None when it never does (WP7.76): ``MOVEMENT_TYPE_WALK_UP_AND_DOWN`` and
    ``_DOWN_AND_UP`` "walks up and down", ``_WALK_LEFT_AND_RIGHT`` and ``_RIGHT_AND_LEFT`` "walks left and right",
    the ``_WALK_SEQUENCE_*`` types "walks a round", the ``_WANDER_*`` types "wanders around". The copy-the-player
    types are left out (they move only when the player does). On Kindle Road two beaten Black Belts walk left and
    right along y64; the texts named them as fixed blockers for about 100 turns of the Terra game of Dec 12, 2026."""
    if movement_type in (0x19, 0x1A):
        return "walks up and down"
    if movement_type in (0x1B, 0x1C):
        return "walks left and right"
    if 0x1D <= movement_type <= 0x34:
        return "walks a round"
    if 0x02 <= movement_type <= 0x06 or movement_type == 0x50:
        return "wanders around"
    return None


def mover_at(bridge, profile, x: int, y: int) -> str | None:
    """``moving_words`` of the active object other than the player on (x, y), or None (WP7.76). Read-only."""
    objects = bridge.read_range(profile.symbol("gObjectEvents"), OBJECT_EVENT_SIZE * OBJECT_EVENTS_COUNT)
    me = bridge.read8(profile.symbol("gPlayerAvatar") + AVATAR_OBJECT_ID)
    for k in range(OBJECT_EVENTS_COUNT):
        base = k * OBJECT_EVENT_SIZE
        if not objects[base + OBJ_FLAGS0] & 1 or objects[base + OBJ_FLAGS2] & 1 or k == me:
            continue
        here = [tuple(v - MAP_OFFSET for v in struct.unpack_from("<hh", objects, base + off))
                for off in (OBJ_CURRENT, OBJ_PREVIOUS)]
        if (x, y) in here:
            return moving_words(objects[base + OBJ_MOVEMENT_TYPE])
    return None


def object_at(bridge, profile, x: int, y: int) -> tuple[str, str] | None:
    """(plain word, category) of the active object other than the player whose current tile is (x, y)
    (``gObjectEvents``, as ``read_tilemap`` reads them), or None when none stands there. Read-only."""
    objects = bridge.read_range(profile.symbol("gObjectEvents"), OBJECT_EVENT_SIZE * OBJECT_EVENTS_COUNT)
    me = bridge.read8(profile.symbol("gPlayerAvatar") + AVATAR_OBJECT_ID)
    for k in range(OBJECT_EVENTS_COUNT):
        base = k * OBJECT_EVENT_SIZE
        if not objects[base + OBJ_FLAGS0] & 1 or objects[base + OBJ_FLAGS2] & 1 or k == me:
            continue
        ox, oy = (v - MAP_OFFSET for v in struct.unpack_from("<hh", objects, base + OBJ_CURRENT))
        if (ox, oy) == (x, y):
            return object_word(bridge, profile, objects[base + OBJ_GRAPHICS_ID])
    return None


def player_on_tall_grass(bridge, profile, at: tuple[int, int] | None = None) -> bool | None:
    """Whether the player stands on tall grass, by the game's own record of the tile: the player object's
    ``currentMetatileBehavior`` (``ObjectEventUpdateMetatileBehaviors``, set when a step begins, finishes and
    when the object spawns, for ``currentCoords``, which a step moves to its end at its start), in
    ``IsTallGrass``'s set. Kept through a battle (``gObjectEvents`` is not on the heap), so the reading on which
    a step into grass started a wild battle still says so. ``at``: the map tile the reading's save block names;
    None when the object's tile differs (a warp half done) or no player object is active. Two small reads."""
    try:
        me = bridge.read8(profile.symbol("gPlayerAvatar") + AVATAR_OBJECT_ID)
        if me >= OBJECT_EVENTS_COUNT:
            return None
        obj = bridge.read_range(profile.symbol("gObjectEvents") + me * OBJECT_EVENT_SIZE, OBJECT_EVENT_SIZE)
    except Exception:  # noqa: BLE001 - a bridge that cannot read gives no answer
        return None
    if not obj[OBJ_FLAGS0] & 1 or not obj[OBJ_FLAGS2] & 1:
        return None
    if at is not None:
        ox, oy = (v - MAP_OFFSET for v in struct.unpack_from("<hh", obj, OBJ_CURRENT))
        if (ox, oy) != tuple(at):
            return None
    return obj[OBJ_CURRENT_BEHAVIOR] in _behaviors(_field_tables(profile)).tall_grass


def on_tile_words(found: tuple[str, str] | None, tile: tuple[int, int], moves: str | None = None) -> str:
    """What stands on ``tile``, as the clause of a sentence: "an item ball is on (35,5)" / "a person
    (youngster) stands on (35,5)" / "a Pokémon (Snorlax) stands on (35,5)" for ``object_at``'s answer; "someone or something stands on (35,5)" for None (WP7.39: a 12B
    took an item ball worded "someone or something" for a person, T3521). ``moves`` (``mover_at``, WP7.76): "a person
    (fighter) who walks left and right stands on (14,64) now"."""
    t = f"({tile[0]},{tile[1]})"
    if found is None:
        return f"someone or something stands on {t}"
    word, category = found
    if category == "thing":
        article = "an" if word[:1].lower() in "aeiou" else "a"
        return f"{article} {word} is on {t}"
    who = f" who {moves}" if moves else ""
    now = " now" if moves else ""
    if category == "pokemon":
        return f"a Pokémon ({word}){who} stands on {t}{now}"
    return f"someone{who} stands on {t}{now}" if word == "someone" else f"a person ({word}){who} stands on {t}{now}"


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

    surf_from_land = False
    """A grid made for asking whether a way exists if Surf were used again from land (WP7.64): with ``surfing``
    also set, water is open at any level. Never set on a grid the texts or a real walk read."""

    fast_water_closed = False
    """With ``surf_from_land``: Surf may not start facing fast water (WP7.74). Set only on grids whose blocks are
    the ones the game holds (the walks' own grid; another map's parts only from blocks seen there): Seafoam B3F
    and B4F swap to a layout with calm water once their currents are stopped (``setmaplayoutindex``), which the
    map header in the ROM does not show."""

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
        self.biking = bool(avatar[AVATAR_FLAGS] & AVATAR_FLAG_BIKE)     # Cycling Road slopes apply (WP7.63)
        self.objects =bridge.read_range(sym("gObjectEvents"), OBJECT_EVENT_SIZE * OBJECT_EVENTS_COUNT)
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

    def spin(self, x: int, y: int) -> str | None:
        """The way a spinning arrow at (x, y) pushes (``up``, ``down``, ``left``, ``right``), ``SPIN_STOP``
        for a stop tile, or None (WP7.60; ``MetatileBehavior_IsSpin*``)."""
        return self.mb.spins.get(self.behavior(x, y))

    def ice(self, x: int, y: int) -> str | None:
        """``ICE``, ``THIN_ICE``, ``CRACKED_ICE`` or None for the tile's behaviour (WP7.78)."""
        return self.mb.ice.get(self.behavior(x, y))

    def surf_starts(self, x: int, y: int) -> bool:
        """The water at (x, y) is water to the game's Surf too (``_surf_terrain``, WP7.82)."""
        block = self.block(x, y)
        return block != MAPGRID_UNDEFINED and _surf_terrain(self.attrs, block & METATILE_ID_MASK)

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
                    and not (surfing and tile_elevation == 3 and elevation in (0, 1)))   # CanStopSurfing: a surfer
        # may land; WP7.74: only from the water (level 0 or 1), not a walker on another level of land, which a grid made
        # for Surf (``surf_from_land``) had let step from level 4 to 3 (Qwen T15513, Seafoam B3F: "12 steps from here
        # to (24,9)" beside a walk_to that found no way)
        warp_here = (x, y) in self.warps and self.warps[(x, y)] in (0, elevation)
        if behavior in mb.ledges:
            return LEDGE[mb.ledges[behavior]], None, False
        if behavior == mb.door and warp_here:
            return DOOR, None, False
        if behavior in mb.surfable:
            if blocked:
                # WP7.64: water with its collision bit set is rocks in the water (Route 20, Seafoam Islands):
                # no surfer crosses it, and A on it never starts Surf ("No SURFING here!" was the answer when
                # it was drawn as water, terra T3217 to T3236)
                return BLOCKED, None, False
            # A surfer stays on the water only while on it: a step onto land (level 3, ``CanStopSurfing``) ends
            # surfing, and from there water is not crossed again without using Surf (WP7.64: walks planned on
            # over water past a sandbar, astra T2292, sol T3518). The plan's level tells which: 1 (water, or 0)
            # on the water, 3 on land. ``surf_from_land``: a plan that may use Surf again (the hint of a walk
            # that would need it, the parts of a place while Surf can be used), from level 3 too.
            if self.surf_from_land:
                # Surf starts only from level 3 (``IsPlayerFacingSurfableFishableWater``), as it ends only there,
                # and never facing fast water (WP7.74: ``GetInteractedWaterScript`` answers "The current is much
                # too fast!"; Seafoam B4F's (12,13) was named as where to Surf, Qwen T15593 and T15621)
                if elevation == 3 and behavior == mb.fast_water and self.fast_water_closed:
                    return WATER, None, False
                if elevation == 3 and not self.surf_starts(x, y):
                    return WATER, None, False            # WP7.82: Cycling Road's water
                return (OPEN if elevation in (0, 1, 3) else WATER), None, False
            return (OPEN if surfing and elevation in (0, 1) else WATER), None, False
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


def flash_level(bridge, profile) -> int:
    """``gSaveBlock1Ptr->flashLevel`` (WP7.62): 0 lit, 1 to 4 darker and darker. The game sets it on every map
    load (``SetDefaultFlashLevel``: 4 on a map whose header has ``cave`` set unless ``FLAG_SYS_FLASH_ACTIVE``,
    else 0) and to 0 when Flash is used (``EventScript_FldEffFlash``); only Rock Tunnel's maps have ``cave``."""
    sb1 = bridge.read32(profile.symbol("gSaveBlock1Ptr"))
    level = bridge.read8(sb1 + SB1_FLASH_LEVEL)
    return level if 0 < level < len(FLASH_RADII) else 0


def _flash_spans(radius: int) -> list[tuple[int, int]]:
    """The lit span (left, right: right exclusive, as the GBA window takes it) of each of the 160 scanlines,
    as ``SetFlashScanlineEffectWindowBoundaries`` writes them (a midpoint circle, later writes winning)."""
    cx, cy = FLASH_CENTER
    dest = [0] * 161

    def put(y: int, left: int, right: int) -> None:
        if y <= 160:            # SetFlashScanlineEffectWindowBoundary
            dest[y] = (max(0, min(255, left)) << 8) | max(0, min(255, right))

    xy, error, yx = radius, radius, 0
    while xy >= yx:
        put(cy - yx, cx - xy, cx + xy)
        put(cy + yx, cx - xy, cx + xy)
        put(cy - xy, cx - yx, cx + yx)
        put(cy + xy, cx - yx, cx + yx)
        error -= yx * 2 - 1
        yx += 1
        if error < 0:
            error += 2 * (xy - 1)
            xy -= 1
    return [(v >> 8, v & 0xFF) for v in dest[:160]]


_LIT_CACHE: dict[int, frozenset] = {}


def lit_offsets(level: int) -> frozenset:
    """The tiles (dx, dy) from the player that flash level ``level`` shows: at least ``LIT_MIN_PIXELS`` of the
    tile inside the circle, the player's tile at pixels (112, 72) as everywhere in this module. Level 4 (a
    cave without Flash) is the 3 x 3 tiles around the player, checked against frames of the Codex Sol game in
    Rock Tunnel (tests/fixtures/wp762/)."""
    found = _LIT_CACHE.get(level)
    if found is None:
        spans = _flash_spans(FLASH_RADII[level])
        out = set()
        for dy in range(-VIEW_UP, VIEW_DOWN + 1):
            for dx in range(-VIEW_LEFT, VIEW_RIGHT + 1):
                x0, y0 = 112 + 16 * dx, 72 + 16 * dy
                n = sum(max(0, min(r, x0 + 16) - max(lft, x0)) for lft, r in spans[max(y0, 0):max(min(y0 + 16, 160), 0)])
                if n >= LIT_MIN_PIXELS:
                    out.add((dx, dy))
        found = _LIT_CACHE[level] = frozenset(out)
    return found


def lit_reach(level: int) -> int:
    """How many tiles the light of ``level`` reaches straight out (the fewest of the four ways)."""
    offs = lit_offsets(level)

    def run(dx: int, dy: int) -> int:
        k = 0
        while (dx * (k + 1), dy * (k + 1)) in offs:
            k += 1
        return k

    return min(run(dx, dy) for dx, dy in DIRECTIONS.values())


def _darken(level: int, player: tuple[int, int], left: int, top: int, cells: list[list[str]]) -> frozenset:
    """``cells`` with every tile outside the lit circle made ``DARK``; returns the lit tiles."""
    px, py = player
    lit = frozenset((px + dx, py + dy) for dx, dy in lit_offsets(level))
    for j, row in enumerate(cells):
        for i in range(len(row)):
            if (left + i, top + j) not in lit:
                row[i] = DARK
    return lit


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
    dark = flash_level(bridge, profile)
    whole = None if dark else (lambda: _whole_map(bridge, profile))
    reached = _levels_reached(g, cells, press, stairs, whole)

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
        if other_level and _level_met(reached, (ox, oy), elevation):
            other_level = False      # a level the player can walk onto here meets them (WP7.50)
        if other_level and lands_on(g, ox, oy) and elevation == 3:
            other_level = False      # on the shore a surfer lands on: they keep the surfer in the water (WP7.72)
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
        if category == "pokemon" and local in _doll_ids(bridge, profile):
            category = "thing"       # WP2.30: Lorelei's dolls counted as "5 people not talked to"
        moves = moving_words(objects[base + OBJ_MOVEMENT_TYPE]) if category != "thing" else None     # WP7.76
        if other_level:
            things.append(Thing(ox, oy, word + ANOTHER_LEVEL, category, local, moves))
            continue
        things.append(Thing(ox, oy, word, category, local, moves))
        cells[j][i] = THING if category == "thing" else PERSON

    under = OPEN
    pi, pj = px - left, py - top
    if 0 <= pi < width and 0 <= pj < height:
        under = cells[pj][pi]
        cells[pj][pi] = PLAYER
    things.sort(key=lambda t: (t.y, t.x))
    signs: dict[tuple[int, int], tuple[frozenset, frozenset]] = {}
    sign_tiles = [(left + i, top + j) for j in range(height) for i in range(width) if cells[j][i] == SIGN]
    blocked_tiles = [(left + i, top + j) for j in range(height) for i in range(width) if cells[j][i] == BLOCKED]
    beyond = set()
    sign_ids: dict[tuple[int, int], int] = {}
    looks: dict[tuple[int, int], frozenset] = {}
    if sign_tiles or blocked_tiles:
        bgs = sign_events(bridge, sym("gMapHeader"))
        level = read_level(g)
        for tile in blocked_tiles:
            sides = look_sides(mb, g.behavior(*tile), bgs, tile, level)
            # the same tiles blocked_note names: on the map, and blocked for a player on any level
            if not sides or g.off_map_edge(*tile) or g.classify(tile[0], tile[1], 0)[0] != BLOCKED:
                continue
            # not a tile nobody can face it from (the TV behind the bedroom's other blocked tile)
            if any(_standable(cells, left, top, tile[0] + dx, tile[1] + dy) for dx, dy in
                   (STAND_OFFSET[side] for side in sides)):
                looks[tile] = sides
    if sign_tiles:
        scripts = sign_scripts(bridge, sym("gMapHeader"))
        map_w, map_h = g.xs - 15, g.ys - 14          # VMap.Xsize = width + 15 (see off_map_edge)
        for tile in sign_tiles:
            signs[tile] = sign_sides(mb, g.behavior(*tile), bgs, tile, level)
            if not (0 <= tile[0] < map_w and 0 <= tile[1] < map_h):
                beyond.add(tile)
            else:
                sign_ids[tile] = scripts.get(tile, 0)
    view = _trimmed_view(g, (px, py))
    size = (g.xs - 15, g.ys - 14)        # VMap.Xsize = width + 15 (see off_map_edge)
    spins: dict[tuple[int, int], str] = {}
    for j in range(height):
        for i in range(width):
            if cells[j][i] in (OPEN, GRASS) or (cells[j][i] == PLAYER and under in (OPEN, GRASS)):
                way = g.spin(left + i, top + j)
                if way is not None:
                    spins[(left + i, top + j)] = way
    ice = {(left + i, top + j): g.ice(left + i, top + j) for j in range(height) for i in range(width)
           if cells[j][i] == OPEN and g.ice(left + i, top + j) is not None}
    slides = _neighbour_slides(bridge, profile, spins, (px, py), player_elevation, cells, left, top, walls, ice)
    waterfalls, pushes = _waterfalls(g, cells, under, walls)
    swims = frozenset((left + i, top + j) for j in range(height) for i in range(width)
                      if cells[j][i] == OPEN and g.behavior(left + i, top + j) in mb.surfable) if g.surfing else frozenset()
    slopes, rides = _slopes(bridge, profile, g, cells, under, left, top)
    switches = frozenset((left + i, top + j) for j in range(height) for i in range(width)
                         if (cells[j][i] in (OPEN, GRASS) or (cells[j][i] == PLAYER and under in (OPEN, GRASS)))
                         and g.behavior(left + i, top + j) == mb.strength_button)
    lit, reach = None, 0
    level = dark
    if level:
        # A dark cave (WP7.62): only the lit circle is on screen. Everything read outside it goes, so the
        # renderings, the notes and the exploration memory hold only what the screen shows.
        lit = _darken(level, (px, py), left, top, cells)
        reach = lit_reach(level)
        things = [t for t in things if (t.x, t.y) in lit]
        press = {t: v for t, v in press.items() if t in lit}
        stairs = {t for t in stairs if t in lit}
        walls = {w for w in walls if w[0] in lit and w[1] in lit}
        signs = {t: v for t, v in signs.items() if t in lit}
        sign_ids = {t: v for t, v in sign_ids.items() if t in lit}
        beyond = {t for t in beyond if t in lit}
        looks = {t: v for t, v in looks.items() if t in lit}
        spins = {t: v for t, v in spins.items() if t in lit}
        ice = {t: v for t, v in ice.items() if t in lit}
        slopes = frozenset(t for t in slopes if t in lit)
        switches = frozenset(t for t in switches if t in lit)
        waterfalls = frozenset(t for t in waterfalls if t in lit)
        swims = frozenset(t for t in swims if t in lit)
        pushes = {d: (e if e is None or e in lit else None) for d, e in pushes.items()
                  if (px + DIRECTIONS[d][0], py + DIRECTIONS[d][1]) in lit}
        xs, ys = [t[0] for t in lit], [t[1] for t in lit]
        x0, y0, x1, y1 = view if view is not None else (left, top, left + width - 1, top + height - 1)
        view = (max(x0, min(xs)), max(y0, min(ys)), min(x1, max(xs)), min(y1, max(ys)))
    return TileMap(map_id=(group, number), left=left, top=top, rows=tuple("".join(r) for r in cells),
                   player=(px, py), facing=facing, under=under, press=press, things=tuple(things),
                   surfing=g.surfing, stairs=frozenset(stairs), walls=frozenset(walls), signs=signs,
                   sign_ids=sign_ids, beyond=frozenset(beyond), looks=looks, view=view,
                   closed=frozenset(side for side, bit in (("up", CONNECTION_NORTH), ("down", CONNECTION_SOUTH),
                                                           ("left", CONNECTION_WEST), ("right", CONNECTION_EAST))
                                    if not g.connections & bit),
                   size=size, spins=spins, slides=slides, ice=ice, slopes=slopes, rides=rides, lit=lit, dark_reach=reach,
                   switches=switches, swims=swims, waterfalls=waterfalls, pushes=pushes,
                   holes=frozenset((left + i, top + j) for j in range(height) for i in range(width)
                                   if (cells[j][i] == STEP_WARP or (cells[j][i] == PLAYER and under == STEP_WARP))
                                   and g.behavior(left + i, top + j) == mb.fall_warp),
                   pressed=switch_pressed(bridge, profile, switches) if switches else {})


def switch_facts_line(tm: "TileMap | None") -> str | None:
    """"Floor switches on the screen: (20,16) not pressed." from ``TileMap.pressed``, or None (WP7.74)."""
    if tm is None or not tm.pressed:
        return None
    words = [f"({x},{y}) {'pressed' if on else 'not pressed'}" for (x, y), on in sorted(tm.pressed.items(),
                                                                                       key=lambda i: (i[0][1], i[0][0]))]
    return f"Floor switches on the screen: {', '.join(words)}."


def switch_pressed(bridge, profile, switches) -> dict:
    """``TileMap.pressed``: for each floor switch of the current map that a coord event sits on, whether the var
    of that event is not 0 now (WP7.74). Victory Road's switch scripts set their var to 100 and read 100 as
    "already pressed" (pret ``VictoryRoad_1F_EventScript_FloorSwitchAlreadyPressed``); entering Route 23 sets them
    back to 0. Read from the map's coord events (ROM) and the save block's vars; empty when they cannot be read."""
    try:
        events = bridge.read32(profile.symbol("gMapHeader") + HEADER_EVENTS)
        count = bridge.read8(events + EVENTS_COORD_COUNT)
        if not count:
            return {}
        data = bridge.read_range(bridge.read32(events + EVENTS_COORDS), count * COORD_EVENT_SIZE)
        from harness.gen3.reader import Reader
        reader = Reader(bridge, profile)
        out = {}
        for i in range(count):
            base = i * COORD_EVENT_SIZE
            x, y = struct.unpack_from("<HH", data, base)
            var = struct.unpack_from("<H", data, base + COORD_EVENT_VAR)[0]
            if (x, y) in switches and var:
                out[(x, y)] = reader.var(var) != 0
        return out
    except Exception:  # noqa: BLE001 - a made-up bridge (tests)
        return {}


def lands_on(g: "FieldGrid", x: int, y: int) -> bool:
    """A surfer's step onto (x, y) gets out of the water (``CanStopSurfing`` after ``COLLISION_ELEVATION_MISMATCH``):
    the player surfs on a level other than 0 and 3 and the tile is on level 3. Anyone there on level 0 or 3
    (``GetObjectEventIdByPosition(x, y, 3)``) keeps the surfer in the water, although ``AreElevationsCompatible``
    alone would call them on another level (WP7.72; ``pathfind.Terrain.lands`` is the planner's)."""
    # getattr: tests stand in for the grid with a few attributes only
    return bool(getattr(g, "surfing", False)) and g.player_elevation not in (0, 3) and g.elevation(x, y) == 3


def _waterfalls(g: "FieldGrid", cells, under: str, walls) -> tuple[frozenset, dict]:
    """``TileMap.waterfalls`` and ``TileMap.pushes`` (WP7.72): nothing unless the player surfs. A waterfall
    (``MB_WATERFALL``) pushes a surfer on it one tile south (``ForcedMovement_PushedSouthByCurrent``) as long as they
    stand on one and the tile south can be entered; pressed into from right below, it puts the player back where
    they were. From the cells already read: nothing more is read."""
    if not g.surfing:
        return frozenset(), {}
    left, top = g.left, g.top
    px, py = g.player
    tiles = frozenset((left + i, top + j) for j, row in enumerate(cells) for i, c in enumerate(row)
                      if c == OPEN and g.behavior(left + i, top + j) == g.mb.waterfall)
    pushes: dict[str, tuple[int, int] | None] = {}
    for d, (dx, dy) in DIRECTIONS.items():
        t = (px + dx, py + dy)
        if t not in tiles or tuple(sorted(((px, py), t), key=lambda a: (a[1], a[0]))) in walls:
            continue
        end: tuple[int, int] | None = t
        while end is not None and g.behavior(*end) == g.mb.waterfall:
            below = (end[0], end[1] + 1)
            cell = _cell_at(cells, left, top, *below)
            if cell is None:
                end = None               # the push goes on past the window
                break
            free = under == OPEN if below == (px, py) else cell == OPEN
            if not free or g.closed_between(end, "down"):
                break
            end = below
        pushes[d] = end
    return tiles, pushes


def _slopes(bridge, profile, g: "FieldGrid", cells, under: str, left: int, top: int) -> tuple[frozenset, dict]:
    """``TileMap.slopes`` and ``TileMap.rides`` (WP7.63): nothing unless the player rides the bicycle; the whole
    map is read only when the player stands on a slope or beside one."""
    if not g.biking:
        return frozenset(), {}
    tiles = frozenset((left + i, top + j) for j, row in enumerate(cells) for i, c in enumerate(row)
                      if (c in (OPEN, GRASS) or c == PLAYER and under in (OPEN, GRASS))
                      and g.behavior(left + i, top + j) in g.mb.pull_down)
    px, py = g.player
    if not tiles or not any((px + dx, py + dy) in tiles for dx, dy in ((0, 0), *DIRECTIONS.values())):
        return tiles, {}
    from harness.gen3.pathfind import read_terrain, slope_press      # pathfind imports this module
    terrain = read_terrain(bridge, profile)
    rides = {}
    for d in DIRECTIONS:
        move = slope_press(terrain, (px, py), g.player_elevation, d)
        if move is not False:
            rides[d] = move
    return tiles, rides


def _neighbour_slides(bridge, profile, spins: dict, player: tuple[int, int], elevation: int, cells, left: int,
                      top: int, walls, ice: dict | None = None) -> dict:
    """``TileMap.slides``: for each neighbour of the player that is a spinning arrow (or sliding ice) a step may enter (open,
    nobody on it, no wall between), where the slide it starts ends (WP7.60). The whole map is read only when
    there is such a neighbour (about 1 ms)."""
    px, py = player
    ways = [d for d, (dx, dy) in DIRECTIONS.items()
            if (spins.get((px + dx, py + dy), SPIN_STOP) != SPIN_STOP or (ice or {}).get((px + dx, py + dy)) == ICE)
            and _cell_at(cells, left, top, px + dx, py + dy) in (OPEN, GRASS)
            and tuple(sorted(((px, py), (px + dx, py + dy)), key=lambda t: (t[1], t[0]))) not in walls]
    if not ways:
        return {}
    from harness.gen3.pathfind import next_elevation, read_terrain, slide    # pathfind imports this module
    terrain = read_terrain(bridge, profile)
    out = {}
    for d in ways:
        dx, dy = DIRECTIONS[d]
        n = (px + dx, py + dy)
        found = slide(terrain, n, next_elevation(terrain, n, elevation), d)
        out[d] = None if found is None else found.end
    return out


def _cell_at(cells, left: int, top: int, x: int, y: int) -> str | None:
    j, i = y - top, x - left
    if 0 <= j < len(cells) and 0 <= i < len(cells[j]):
        return cells[j][i]
    return None


def _fixed_bodies(g: FieldGrid) -> tuple:
    """The objects loaded now that every walk of the planner keeps off and that never walk away: boulders, Cut
    trees and Rock Smash rocks (``pathfind.FIXED_GFX``), as ``pathfind.Body``. From the grid's own read of
    ``gObjectEvents``: nothing more is read."""
    from harness.gen3.pathfind import FIXED_GFX, Body        # pathfind imports this module
    bodies = []
    objects = g.objects
    for k in range(OBJECT_EVENTS_COUNT):
        base = k * OBJECT_EVENT_SIZE
        if not objects[base + OBJ_FLAGS0] & 1 or objects[base + OBJ_FLAGS2] & 1 or base == g.me \
                or objects[base + OBJ_GRAPHICS_ID] not in FIXED_GFX:
            continue
        tile = tuple(v - MAP_OFFSET for v in struct.unpack_from("<hh", objects, base + OBJ_CURRENT))
        bodies.append(Body(tile, tile, objects[base + OBJ_ELEVATION] & 0x0F, k,
                           gfx=objects[base + OBJ_GRAPHICS_ID]))
    return tuple(bodies)


def _whole_map(bridge, profile) -> tuple[FieldGrid, tuple]:
    """The whole current map as a ``FieldGrid``, as the planner reads it (``pathfind.read_terrain``), and the
    boulders, Cut trees and rocks of the map's templates off the screen, which every walk of the planner keeps
    off too (``read_unloaded``, ``Body.fixed``)."""
    from harness.gen3.pathfind import map_dimensions, read_unloaded     # pathfind imports this module
    width, height = map_dimensions(bridge, profile)
    return (FieldGrid(bridge, profile, 0, 0, width, height),
            tuple(b for b in read_unloaded(bridge, profile) if b.fixed))


def _levels_reached(g: FieldGrid, cells: list[list[str]], press: dict, stairs: set,
                    whole=None) -> dict | None:
    """Tiles drawn blocked only because they are on another level than the player's (``classify`` at the
    player's elevation mismatches), redrawn as they are for the level the planner's walk brings the
    player onto them at (WP7.50). The game's rule (``ObjectEventUpdateElevation``,
    ``IsElevationMismatchAt``): a step onto a tile of elevation 0 puts the player on level 0, where nothing
    mismatches, and a step onto any other tile but 15 puts the player on that tile's level. Arriving up the
    stairs of Viridian City's Pokémon Center 2F, the player is on level 4 and the floor on level 3: every
    floor tile was drawn blocked although one step onto the elevation-0 tiles beside the stairs opens it
    all, and the model called the room a dead end four times. The walks are the planner's
    (``pathfind.distances``), keeping off boulders, Cut trees and rocks (``_fixed_bodies``) but not people:
    first over the screen's tiles, then, when a tile is left that no such walk reaches, over the whole map
    (``whole``, a callable giving the map's ``FieldGrid`` and the fixed objects off the screen,
    ``_whole_map``; WP7.70). Until WP7.70 only the screen's tiles were walked: in Victory Road 1F, at
    (19,16) beside the boulder on the switch, the level-4 floor (12..15,14..15) is reached only by a walk
    that leaves the screen (onto the elevation-0 tile (7,16) and up), so it was drawn "blocked x12-17"
    while the same turn's walk_to went along it. ``whole`` None (a dark place, where the planner keeps to
    the ground seen, which this module does not know): the screen's tiles only. A level split no walk
    crosses (a bridge over a path) stays as it is; ground past a boulder (one a walk that goes through the boulders
    reaches) is drawn as the ground it is since WP7.76: in Victory Road 1F at (7,17) the ray read "b boulder 1 step
    away (7,16), then blocked 2 steps away (7,15)" and the next press pushed the boulder onto (7,15). The player's own
    four neighbours are never redrawn: they say what the next press does. Changes ``cells``, ``press`` and
    ``stairs`` in place; returns the walks' states ((x, y, level) -> steps) for ``_level_met``, or None
    when no tile was blocked by its level alone."""
    left, top = g.left, g.top
    if not g.player_elevation:
        return None
    mismatched = [(left + i, top + j) for j, row in enumerate(cells) for i, c in enumerate(row)
                  if c == BLOCKED and g.classify(left + i, top + j, 0)[0] != BLOCKED]
    if not mismatched:
        return None
    from harness.gen3.pathfind import GridTerrain, distances    # pathfind imports this module
    px, py = g.player
    far = [t for t in mismatched if abs(t[0] - px) + abs(t[1] - py) > 1]
    bodies = _fixed_bodies(g)
    states = distances(GridTerrain(g, g.xs - 15, g.ys - 14, bodies), g.player, g.player_elevation)
    found = _level_classes(g, far, states)
    grid, unloaded = g, ()
    if whole is not None and len(found) < len(far):
        # some tile no walk over the screen reaches: walk the whole map (WP7.70)
        grid, unloaded = whole()
        states = distances(GridTerrain(grid, g.xs - 15, g.ys - 14, bodies + unloaded), g.player, g.player_elevation)
        found = _level_classes(g, far, states)
    if len(found) < len(far):
        # ground past a boulder (WP7.76): a walk that goes through the boulders on the screen reaches it, so it is
        # drawn as the ground it is; the boulder itself keeps its mark
        from harness.gen3.pathfind import BOULDER_GFX
        loose = tuple(b for b in bodies if b.gfx != BOULDER_GFX) + tuple(unloaded)
        if len(loose) < len(bodies) + len(unloaded):
            past = distances(GridTerrain(grid, g.xs - 15, g.ys - 14, loose), g.player, g.player_elevation)
            found.update(_level_classes(g, [t for t in far if t not in found], past))
    for (x, y), (cls, direction, is_stairs) in found.items():
        cells[y - top][x - left] = cls
        if direction is not None:
            press[(x, y)] = direction
            if is_stairs:
                stairs.add((x, y))
    return states


def _level_classes(g: FieldGrid, tiles: list, states: dict) -> dict:
    """For each of ``tiles`` a walk (``states``, (x, y, level) -> steps) reaches, its class, press and stairs
    flag at the level of the shortest such walk: stood on at a level where it is not blocked, or stepped
    into as a door or stairs."""
    by_tile: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for (x, y, e), steps in states.items():
        by_tile.setdefault((x, y), []).append((steps, e))
    out = {}
    for x, y in tiles:
        found = None
        for steps, e in sorted(by_tile.get((x, y), ())):              # stood on at that level
            cls, direction, is_stairs = g.classify(x, y, e)
            if cls != BLOCKED:
                found = (steps, cls, direction, is_stairs)
                break
        for d, (dx, dy) in DIRECTIONS.items():                          # a door or stairs stepped into
            for steps, e in by_tile.get((x - dx, y - dy), ()):
                cls, direction, is_stairs = g.classify(x, y, e)
                if (cls == STEP_WARP or (cls == DOOR and d == "up")) and (found is None or steps < found[0]):
                    found = (steps, cls, direction, is_stairs)
        if found is not None:
            out[(x, y)] = found[1:]
    return out


def _level_met(states: dict | None, tile: tuple[int, int], elevation: int) -> bool:
    """Someone on ``elevation`` at ``tile`` stands where a walk on the screen (``_levels_reached``) brings
    the player beside them, or across a counter from them, on a level that meets theirs
    (``AreElevationsCompatible``: 0, or the same)."""
    if not states:
        return False
    x, y = tile
    near = {(x + dx * k, y + dy * k) for dx, dy in DIRECTIONS.values() for k in (1, 2)}
    return any((sx, sy) in near and (e == 0 or e == elevation) for sx, sy, e in states)


def _trimmed_view(g: FieldGrid, player: tuple[int, int]) -> tuple[int, int, int, int] | None:
    """The window less its outer rows and columns of which every tile is off the map with no
    connected map there (``off_map_edge``): the void around a room, the border trees past a town's
    unconnected side. Never trims the player's row or column. None when nothing is trimmed."""
    x0, y0 = g.left, g.top
    x1, y1 = g.left + g.width - 1, g.top + g.height - 1
    window = (x0, y0, x1, y1)

    def void_row(y: int) -> bool:
        return all(g.off_map_edge(x, y) for x in range(x0, x1 + 1))

    def void_col(x: int) -> bool:
        return all(g.off_map_edge(x, y) for y in range(y0, y1 + 1))

    while y0 < player[1] and void_row(y0):
        y0 += 1
    while y1 > player[1] and void_row(y1):
        y1 -= 1
    while x0 < player[0] and void_col(x0):
        x0 += 1
    while x1 > player[0] and void_col(x1):
        x1 -= 1
    return None if (x0, y0, x1, y1) == window else (x0, y0, x1, y1)


STAND_OFFSET = {"below": (0, 1), "above": (0, -1), "left": (-1, 0), "right": (1, 0)}
"""Where the player stands, from a tile, for each side name of ``look_sides``."""
_STANDABLE = frozenset({OPEN, GRASS, PRESS_WARP, PERSON, THING, PLAYER})


def _standable(cells, left: int, top: int, x: int, y: int) -> bool:
    """True for a tile in the window that someone can stand on (open ground, grass, an exit mat; a
    person or an object may move away). Not a wall, water, a sign, a counter, a ledge, a door, and
    not a tile past the window (never drawn, so the mark would point at something unreachable)."""
    j, i = y - top, x - left
    if not (0 <= j < len(cells) and 0 <= i < len(cells[j])):
        return False
    return cells[j][i] in _STANDABLE


def read_level(g: FieldGrid) -> int:
    """The elevation the game reads the tile in front of the player at
    (``GetInFrontOfPlayerPosition``): the player's own, or 0 on a tile of elevation 0."""
    return g.player_elevation if g.elevation(*g.player) != 0 else 0


# --- Rendering: signs -----------------------------------------------------------------------

_SIGN_LEGEND = "sign: cannot be walked onto; walking into it from below or above reads it, and so does A while facing it"
_SIDE_WORDS = {"below": "below", "above": "above", "left": "the left", "right": "the right"}
NEXT_PLACE_SIGN = "in the next place, read it from there"
"""A sign past the map's edge that nothing reads from here (``TileMap.beyond``): its text is the
connected map's bg event, which the game looks up only while the player is on that map."""
NOTHING_SIGN = "with nothing to read"
"""A sign tile on this map with no bg event for the player's level: A and walking into it do
nothing (``GetInteractedBackgroundEventScript`` and ``GetSignpostScriptAtMapPosition`` find no
script, and the signpost behaviour has no metatile script)."""


def sides_text(sides) -> str:
    """``{"below", "left"}`` -> ``below or the left``."""
    words = [w for s, w in _SIDE_WORDS.items() if s in sides]
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " or " + words[-1]


def _sign_rule(tm: TileMap, tile) -> str | None:
    """How the sign on ``tile`` is read, when that differs from the legend's rule (walking into it
    from below or above, A from any side); None when it does not."""
    walk, look = tm.signs.get(tile, (frozenset(), frozenset()))
    if walk == SIGN_WALK_DEFAULT and look == ALL_SIDES:
        return None
    if not walk and not look:
        return NEXT_PLACE_SIGN if tile in tm.beyond else NOTHING_SIGN
    if walk == look:
        return "read from " + sides_text(walk)
    if not walk:
        return "read only with A, from " + sides_text(look)
    if not look:
        return "read only by walking into it, from " + sides_text(walk)
    return f"read by walking into it from {sides_text(walk)}, or with A from {sides_text(look)}"


def _press_text(tm: TileMap, tiles) -> str:
    directions = sorted({tm.press[t] for t in tiles})
    if len(directions) == 1:
        return "press " + directions[0].upper()
    return "press " + ", ".join(f"{tm.press[t].upper()} at ({t[0]},{t[1]})" for t in sorted(tiles))


# --- Marks: one per person or thing on screen (WP7.13) ---------------------------------------

PEOPLE_MARKS = "123456789"
THING_MARKS = "abcdefghijklmnopqrstuvwxyz"
MARKS_NOTE = "The coordinates of everything marked are in the On screen line."
"""Said once under the legend when anything on the map carries a mark."""
STYLES = ("grid", "spans", "sparse", "rays", "cells", "compass")
"""``render``'s styles (WP7.13, WP7.16): the grid of symbols (the default); one line per row of runs
of tiles (``spans``); the ground and only the rectangles that are not ground (``sparse``); spans and
what lies along the four straight lines from the player (``rays``); rows whose every tile carries
its x (``cells``); spans with each listed thing's offset from the player (``compass``)."""


def marks(tm: TileMap) -> dict[Thing, str]:
    """The mark of each person and thing drawn on the map, in reading order (``TileMap.things``
    is sorted by row, then column): people ``1`` to ``9``, things ``a`` to ``z``; past those, ``P``
    and ``O`` (the legend says so). Someone on another level is not drawn and gets none, nor does
    anything outside the rows and columns shown. One mark is one entry of the "On screen" line,
    and the marks of one map are fixed, so a prompt never shows one mark for two people."""
    out: dict[Thing, str] = {}
    people = things = 0
    for t in tm.things:
        if ANOTHER_LEVEL in t.word or not tm.in_view(t.x, t.y) or tm.at(t.x, t.y) not in (PERSON, THING):
            continue
        if t.category == "thing":
            out[t] = THING_MARKS[things] if things < len(THING_MARKS) else THING
            things += 1
        else:
            out[t] = PEOPLE_MARKS[people] if people < len(PEOPLE_MARKS) else PERSON
            people += 1
    return out


# --- What the exploration memory adds (the memory rendering, WP7.13) ------------------------

@dataclass(frozen=True)
class PersonNote:
    """What the exploration memory holds of one person or thing on screen."""
    speaker: str | None
    """The speaker's label the game printed at the start of its first text box ("BLUE"), or None."""
    quote: str | None
    """The start of that box, or None."""
    state: str
    """"talked to", "not talked to yet", "checked", "not checked yet", "trainer, already beaten",
    or "trainer, not beaten yet" (``explore.Person.state``)."""
    name: str | None = None
    """The name the battle text gives a trainer battled or beaten ("LEADER BROCK"; WP7.44), or None."""
    trainer: bool = False
    """A trainer battled or beaten: its state is given beside what it said (WP7.44)."""

    def who(self, word: str) -> str:
        """``LEADER BROCK (young man)`` for a named trainer, else ``word``."""
        return f"{self.name} ({word})" if self.name else word


@dataclass(frozen=True)
class MapNotes:
    """What the exploration memory knows of the tiles and people on screen, in plain words, for the
    memory rendering (``render(tm, notes)``). Built by ``explore.Explorer.map_notes``; this module
    needs nothing of the memory itself. Without notes the map holds only what the screen shows."""
    exits: dict = field(default_factory=dict)
    """Door, stairs or exit mat tile -> (words after it in the "On screen" line, words after its
    kind in "Next to you"): ``("to your house 1F, used 11 times", "to your house 1F")``,
    ``("not entered yet", "not entered yet")``."""
    signs: dict = field(default_factory=dict)
    """Sign tile -> words after it: its text cut short, quoted (``"RED's house"``), or ``not read
    yet``."""
    people: dict = field(default_factory=dict)
    """Local id -> ``PersonNote``."""


MAX_SAID = 6
"""People on screen shown with what they said, at most (WP7.12); the rest get their state."""


def _thing_text(t: Thing, mark: str | None, note: PersonNote | None, quote: bool, again: bool,
                offset: str = "") -> str:
    """``1 spiky-haired boy "BLUE" (5,4) said "What, it's only RED?"`` (memory) or ``1 spiky-haired
    boy (5,4)`` (plain). ``quote``: this entry may carry its quote; ``again``: the same words were
    quoted earlier on the line, so they are "the same". ``offset`` (the ``compass`` style) goes
    right after the coordinates."""
    who = note.who(t.word) if note is not None else t.word
    text = f"{mark} {who}" if mark else who
    if note is not None and note.speaker:
        text += f' "{note.speaker}"'
    text += f" ({t.x},{t.y})" + offset
    if t.moves:
        text += f" ({t.moves})"         # where it stands changes from one press to the next (WP7.76)
    if note is None:
        return text
    if note.quote and quote:
        verb = "showed" if t.category == "thing" else "said"
        state = f" {note.state}," if note.trainer else ""      # a trainer's state stays (WP7.44)
        return text + f"{state} {verb} " + ("the same" if again else f'"{note.quote}"')
    return text + f" {note.state}"


# --- Rendering ------------------------------------------------------------------------------

#: (symbol, word in the spans style, legend text) of each tile class, in legend order.
_CLASSES = (
    (PLAYER, "you", "you"),
    (OPEN, "open", "open ground"),
    (BLOCKED, "blocked", "blocked"),
    (GRASS, "grass", "tall grass"),
    (WATER, "water", None),        # the legend says whether the player swims
    (LEDGE["down"], "ledge down", "ledge: jump down over it from above; blocked from other sides"),
    (LEDGE["up"], "ledge up", "ledge: jump up over it from below; blocked from other sides"),
    (LEDGE["left"], "ledge left", "ledge: jump left over it from the right; blocked from other sides"),
    (LEDGE["right"], "ledge right", "ledge: jump right over it from the left; blocked from other sides"),
    (DOOR, "door", "door: walk up into it"),
    (STEP_WARP, "stairs or entrance", "stairs or entrance: step onto it"),
    (SIGN, "sign", None),          # the legend adds a note when a sign is read otherwise
    (COUNTER, "counter", "counter: talk across it"),
    (LOOK, "look-at", "can be looked at: blocked; face it and press A"),
    (DARK, "dark", "dark: too dark to see what is there"),
)
_SPAN_WORDS = {symbol: word for symbol, word, _ in _CLASSES}
SPIN_WORDS = {"up": "arrow up", "down": "arrow down", "left": "arrow left", "right": "arrow right",
              SPIN_STOP: "stop tile"}
"""The word styles' words for ``SPIN_MARKS`` (WP7.60)."""
SPIN_LEGEND = ("spinning arrow: stepping onto it slides you the way it points, and every arrow you pass turns "
               "you its way, until a stop tile or something in the way stops you; you cannot stop on an arrow "
               "unless something blocks the way on")
STOP_LEGEND = "stop tile: open ground where a slide ends"
SLOPE_MARKS = {OPEN: "=", GRASS: ";"}
"""How the renderings draw Cycling Road slope ground, plain and with tall grass on it, while the player rides the
bicycle (WP7.63). ``rows`` keeps ``.`` and ``,`` there."""
SLOPE_WORDS = {OPEN: "slope", GRASS: "slope with tall grass"}
SLOPE_LEGEND = ("slope: on the bicycle you roll down it until something stops you; UP rides up it for as long as "
                "it goes up, LEFT or RIGHT moves one tile, and the UP, LEFT and RIGHT presses of one reply are made "
                "one after another without letting go, so you roll only after the last")


def _slope_at(tm: TileMap, x: int, y: int) -> str | None:
    """The ``rows`` class (open or grass) of (x, y) when it is drawn as slope ground (WP7.63), else None."""
    cell = tm.at(x, y)
    return cell if (x, y) in tm.slopes and cell in (OPEN, GRASS) else None


SWITCH_LEGEND = f"{SWITCH_WORD}: open ground"
"""The legend line of ``SWITCH_MARK`` (WP7.65): that it is ground, nothing of what it does."""


def _switch_at(tm: TileMap, x: int, y: int) -> bool:
    """(x, y) is drawn as a floor switch: open ground or grass in ``rows`` (not the player, someone or a boulder on
    it: their mark wins) on a tile of ``TileMap.switches`` (WP7.65)."""
    return (x, y) in tm.switches and tm.at(x, y) in (OPEN, GRASS)


def _waterfall_at(tm: TileMap, x: int, y: int) -> bool:
    """(x, y) is drawn as a waterfall: water a surfer crosses (``.`` in ``rows``, nobody on it) on a tile of
    ``TileMap.waterfalls`` (WP7.72)."""
    return (x, y) in tm.waterfalls and tm.at(x, y) == OPEN


LAND_WORD = "land"
LAND_LEGEND = f"{LAND_WORD}: open ground out of the water"
"""How the word styles write open ground on land while the player surfs with water to surf on in view (item 132): both
were "open", and on Route 23 (T56537) Luna could not see where the water it surfed on ended."""


def _land_at(tm: TileMap, x: int, y: int) -> bool:
    """(x, y) is open ground on land, the player surfing (item 132)."""
    return tm.surfing and bool(tm.swims) and tm.at(x, y) == OPEN and (x, y) not in tm.swims


def _spin_at(tm: TileMap, x: int, y: int) -> str | None:
    """The ``TileMap.spins`` entry of (x, y) when the tile is drawn as a spinning floor: open ground or
    grass in ``rows``, not the player or someone on it (their mark wins)."""
    way = tm.spins.get((x, y))
    return way if way is not None and tm.at(x, y) in (OPEN, GRASS) else None


def _ice_at(tm: TileMap, x: int, y: int) -> str | None:
    """The ``TileMap.ice`` word of (x, y) when it is drawn as ice (nobody on it: their mark wins)."""
    return tm.ice.get((x, y)) if tm.ice and tm.at(x, y) == OPEN else None


def _used(tm: TileMap) -> set[str]:
    """Tile classes in the rows and columns shown."""
    x0, y0, x1, y1 = tm.shown
    out = {tm.at(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)
           if not (tm.slopes and _slope_at(tm, x, y) is not None)}     # slope ground is drawn as slope (WP7.63)
    if any(tm.in_view(*t) for t in tm.looks):
        out.add(LOOK)
    out |= {SPIN_MARKS[w] for t, w in tm.spins.items() if tm.in_view(*t) and _spin_at(tm, *t) is not None}
    out |= {SLOPE_MARKS[_slope_at(tm, *t)] for t in tm.slopes if tm.in_view(*t) and _slope_at(tm, *t) is not None}
    if any(tm.in_view(*t) and _switch_at(tm, *t) for t in tm.switches):
        out.add(SWITCH_MARK)
    if any(tm.in_view(*t) and _waterfall_at(tm, *t) for t in tm.waterfalls):
        out.add(WATERFALL_MARK)
    out |= {ICE_MARKS[w] for t, w in tm.ice.items() if tm.in_view(*t) and _ice_at(tm, *t)}
    return out


def _legend(tm: TileMap, marked: dict[Thing, str] | None = None, style: str = "grid") -> list[str]:
    """The legend: one line per symbol on the map (``style`` grid or cells), or per kind of tile whose
    word needs a rule (spans: "door: walk up into it"; "open" or "blocked" need none); then the
    marks of people and things and, when there are any, ``MARKS_NOTE``."""
    marked = marks(tm) if marked is None else marked
    used = _used(tm)
    shown = [t for t in tm.press if tm.at(*t) == PRESS_WARP and tm.in_view(*t)]
    mats = [t for t in shown if t not in tm.stairs]
    stairs = [t for t in shown if t in tm.stairs]
    lines = []
    for symbol, word, text in _CLASSES:
        if symbol not in used:
            continue
        if symbol == WATER:
            # while surfing, water a surfer can cross is drawn as open ground: ``~`` is water with a wall in it
            text = "water" if not tm.surfing else "water you cannot swim through (blocked)"
        elif symbol == SIGN:
            text = _SIGN_LEGEND + (" (On screen names the sides other signs are read from)"
                                   if any(_sign_rule(tm, t) for t in tm.signs) else "")
        if style in ("grid", "cells"):
            lines.append(f"{CELL_SYMBOLS.get(symbol, symbol) if style == 'cells' else symbol} {text}")
        elif ": " in text:
            lines.append(f"{word}: {text.split(': ', 1)[1]}")
        elif symbol == WATER and tm.surfing:
            lines.append("water: you cannot swim through it (blocked)")
    arrows = [SPIN_MARKS[w] for w in ("up", "down", "left", "right") if SPIN_MARKS[w] in used]
    if arrows:
        if style in ("grid", "cells"):
            lines.append(f"{' '.join(arrows)} {SPIN_LEGEND}")
        else:
            ways = "/".join(w for w in ("up", "down", "left", "right") if SPIN_MARKS[w] in used)
            lines.append(f"arrow {ways}: a {SPIN_LEGEND.replace(': ', '; ', 1)}")
    if SPIN_MARKS[SPIN_STOP] in used:
        lines.append(f"{SPIN_MARKS[SPIN_STOP]} {STOP_LEGEND}" if style in ("grid", "cells")
                     else f"stop tile: {STOP_LEGEND.split(': ', 1)[1]}")
    if SWITCH_MARK in used:
        lines.append(f"{SWITCH_MARK} {SWITCH_LEGEND}" if style in ("grid", "cells") else SWITCH_LEGEND)
    if style not in ("grid", "cells") and tm.swims and any(
            _span_word(tm, x, y) == LAND_WORD for y in range(tm.shown[1], tm.shown[3] + 1)
            for x in range(tm.shown[0], tm.shown[2] + 1)):
        lines.append(LAND_LEGEND)
    if WATERFALL_MARK in used:
        lines.append(f"{WATERFALL_MARK} {WATERFALL_LEGEND}" if style in ("grid", "cells") else WATERFALL_LEGEND)
    for word in (ICE, THIN_ICE, CRACKED_ICE):
        if ICE_MARKS[word] in used and (style in ("grid", "cells") or word == ICE):
            lines.append(f"{ICE_MARKS[word]} {ICE_LEGENDS[word]}" if style in ("grid", "cells") else ICE_LEGENDS[word])
    slopes = [SLOPE_MARKS[c] for c in (OPEN, GRASS) if SLOPE_MARKS[c] in used]
    if slopes:
        if style in ("grid", "cells"):
            grass = f" ({SLOPE_MARKS[GRASS]} with tall grass on it)" if SLOPE_MARKS[GRASS] in used else ""
            lines.append(f"{' '.join(slopes)} {SLOPE_LEGEND.replace(': ', grass + ': ', 1)}")
        else:
            lines.append(SLOPE_LEGEND)
    if PRESS_WARP in used:
        mat_word, stairs_word = ("X exit mat", "X stairs") if style in ("grid", "cells") else ("exit mat", "side stairs")
        if mats:
            lines.append(f"{mat_word}: stand on it and {_press_text(tm, mats)}")
        if stairs:
            lines.append(f"{stairs_word}: stand on this tile and {_press_text(tm, stairs)}")
    values = list(marked.values())
    digits = [m for m in values if m in PEOPLE_MARKS]
    letters = [m for m in values if m in THING_MARKS]
    if digits:
        lines.append("1: a person (blocks the way)" if len(digits) == 1
                     else f"1-{digits[-1]}: people, one digit each (they block the way)")
    if PERSON in values:
        lines.append(f"{PERSON}: more people past the ninth (they block the way)")
    if letters:
        lines.append("a: an object (blocks the way)" if len(letters) == 1
                     else f"a-{letters[-1]}: objects, one letter each (they block the way)")
    if THING in values:
        lines.append(f"{THING}: more objects past the 26th (they block the way)")
    if values:
        lines.append(MARKS_NOTE)
    return lines


_UNDER_WORDS = {
    GRASS: "tall grass", DOOR: "a doorway", STEP_WARP: "stairs", OPEN: None, BLOCKED: None,
}


def _walls(tm: TileMap) -> list[str]:
    if not tm.walls:
        return []
    return ["Wall between: " + ", ".join(f"({a[0]},{a[1]}) and ({b[0]},{b[1]})" for a, b in sorted(tm.walls))]


_STAND = (OPEN, GRASS, PRESS_WARP, STEP_WARP, PLAYER, PERSON)


def _edge_steps(tm: TileMap, axis: str, inside: int, outside: int) -> tuple[list[int], bool, bool]:
    """The columns (rows for ``axis`` "x") shown where a step from line ``inside`` to line ``outside`` can be taken (a
    person who may move on counts as ground), whether that is every one that can be stood on inside, and whether
    some such step is onto water (WP7.78, item 59)."""
    x0, y0, x1, y1 = tm.shown
    way = ("down" if outside > inside else "up") if axis == "y" else ("right" if outside > inside else "left")
    found, every, water = [], True, False
    for i in range(x0, x1 + 1) if axis == "y" else range(y0, y1 + 1):
        a, b = ((i, inside), (i, outside)) if axis == "y" else ((inside, i), (outside, i))
        here, there = tm.at(*a), tm.at(*b)
        water = water or there == WATER and here in (*_STAND, WATER)
        if here not in _STAND:
            continue
        wall = tuple(sorted((a, b), key=lambda t: (t[1], t[0]))) in tm.walls
        if not wall and (there in _STAND or there == LEDGE[way]):
            found.append(i)
        else:
            every = False
    return found, every, water


def _numbers(found: list[int]) -> str:
    """``2, 5..7 and 11``."""
    runs: list[list[int]] = []
    for i in found:
        if runs and runs[-1][1] == i - 1:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    words = [str(a) if a == b else f"{a}..{b}" for a, b in runs]
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _edge_lines(tm: TileMap) -> list[str]:
    """One line per side whose rows or columns shown lie past the current map's edge
    (``TileMap.past_edge``, WP2.17): ``Rows y80 to y84 are the next place, not this one: a step from
    y79 to y80 enters it, and coordinates start again there.`` Under every style, right after the
    first line; about 30 tokens a side, on screens at a map's connected edge only. Since WP7.78 (item 59) the step is
    said only where one can be taken, with its columns when not every one will do: in Pallet Town a 9B pressed DOWN at
    a closed south edge for 9 turns (T183 to T191)."""
    if tm.size is None:
        return []
    x0, y0, x1, y1 = tm.shown
    w, h = tm.size
    lines = []
    for axis, first, last, inside, outside in (("y", y0, -1, 0, -1), ("y", h, y1, h - 1, h),
                                                ("x", x0, -1, 0, -1), ("x", w, x1, w - 1, w)):
        if first > last:
            continue
        word = "Row" if axis == "y" else "Column"
        what = f"{word} {axis}{first} is" if first == last else f"{word}s {axis}{first} to {axis}{last} are"
        step = f"step from {axis}{inside} to {axis}{outside}"
        found, every, water = _edge_steps(tm, axis, inside, outside) if not tm.dark else ([], True, False)
        if found or tm.dark:
            at = "" if every else f" at {'x' if axis == 'y' else 'y'}={_numbers(found)}"
            lines.append(f"{what} the next place, not this one: a {step}{at} enters it, and coordinates start again there.")
        else:
            lines.append(f"{what} the next place, not this one, and coordinates start again there. On this screen no "
                         f"{step} is open{' on foot' if water else ''}.")
    return lines


def _header(tm: TileMap) -> str:
    px, py = tm.player
    text = f"You are @ at x={px}, y={py}, facing {tm.facing}"
    if tm.under == PRESS_WARP and (px, py) in tm.press:
        kind = "stairs" if (px, py) in tm.stairs else "an exit mat"
        text += f", on {kind} (press {tm.press[(px, py)].upper()} to use)"
    elif (px, py) in tm.switches:
        text += f", on a {SWITCH_WORD}"          # WP7.65
    elif _UNDER_WORDS.get(tm.under):
        text += f", on {_UNDER_WORDS[tm.under]}"
    return text + "."


#: Tiles the "On screen" line lists with their coordinates, in this order (after people and things).
_LISTED = (DOOR, STEP_WARP, PRESS_WARP, SIGN)


def offset_text(tm: TileMap, x: int, y: int) -> str:
    """Where (x, y) is from the player in presses, rows first: ``4 up, 2 right`` (the ``compass``
    style)."""
    px, py = tm.player
    parts = []
    if y != py:
        parts.append(f"{abs(y - py)} {'up' if y < py else 'down'}")
    if x != px:
        parts.append(f"{abs(x - px)} {'left' if x < px else 'right'}")
    return ", ".join(parts) or "here"


def _on_screen(tm: TileMap, marked: dict[Thing, str], notes: MapNotes | None = None,
               offsets: bool = False) -> str | None:
    """People and things, each with its mark, then doors, stairs and entrances, exit mats and
    signs, each with its tile, so that nobody has to count columns: ``On screen: 1 youngster
    (33,25), door (26,26), sign (24,26) read from below``. The tile the player stands on is in the
    header instead. ``notes`` (the memory rendering) adds what the memory knows: a speaker's label
    and the first box of what each of the first ``MAX_SAID`` people said (else whether they were
    talked to), where each door, stairs or mat leads and how often it was used, or that it was not
    entered yet, and what each sign said. ``offsets`` (the ``compass`` style) adds where each is
    from the player after its tile: ``door (6,7) [1 up]``."""

    def off(x: int, y: int) -> str:
        return f" [{offset_text(tm, x, y)}]" if offsets else ""

    items, said, quoted = [], 0, set()
    for t in tm.things:
        if not tm.in_view(t.x, t.y):
            continue
        note = notes.people.get(t.local_id) if notes is not None and t.local_id >= 0 \
            and ANOTHER_LEVEL not in t.word else None
        quote = note is not None and bool(note.quote) and t.category != "thing" and said < MAX_SAID
        if quote:
            said += 1
        key = (note.speaker, note.quote) if note is not None else None
        items.append(_thing_text(t, marked.get(t), note, quote, again=quote and key in quoted, offset=off(t.x, t.y)))
        if quote:
            quoted.add(key)
    x0, y0, x1, y1 = tm.shown
    for symbol in _LISTED:
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                if tm.at(x, y) != symbol:
                    continue
                if symbol == PRESS_WARP:
                    word = "stairs" if (x, y) in tm.stairs else "exit mat"
                else:
                    word = {DOOR: "door", STEP_WARP: "stairs or entrance", SIGN: "sign"}[symbol]
                    if symbol == STEP_WARP and (x, y) in tm.holes:
                        word = "hole"           # WP7.74 (review #9): as the exploration memory names it
                rule = _sign_rule(tm, (x, y)) if symbol == SIGN else None
                item = f"{word} ({x},{y})" + off(x, y) + (f" {rule}" if rule else "")
                if notes is not None:
                    extra = notes.signs.get((x, y)) if symbol == SIGN else (notes.exits.get((x, y)) or (None,))[0]
                    if extra:
                        item += f" {extra}"
                items.append(item)
    for x, y in sorted((t for t in tm.switches if tm.in_view(*t) and _switch_at(tm, *t)), key=lambda t: (t[1], t[0])):
        items.append(f"{SWITCH_WORD} ({x},{y})" + off(x, y))      # WP7.65
    text = ", ".join(items)
    looks = _looks_text(tm, offsets)
    if looks:
        text = f"{text}; {looks}" if text else looks
    if not text:
        return None
    return ("On screen ([2 up, 1 left]: how far it is from you): " if offsets else "On screen: ") + text


MAX_LOOKS = 8
"""Tiles of the ``LOOK`` kind the "On screen" line lists, nearest the player first."""


def _looks_text(tm: TileMap, offsets: bool = False) -> str | None:
    """``can be looked at with A: (3,1), (5,1) (from below), and 2 more``: the ``LOOK`` tiles in view,
    coordinates only (never what they are), the sides after a tile that A works from on some sides
    only, at most ``MAX_LOOKS`` nearest the player. ``offsets``: as in ``_on_screen``."""
    px, py = tm.player
    tiles = sorted((t for t in tm.looks if tm.in_view(*t)),
                   key=lambda t: (abs(t[0] - px) + abs(t[1] - py), t[1], t[0]))
    if not tiles:
        return None
    parts = [f"({x},{y})" + (f" [{offset_text(tm, x, y)}]" if offsets else "")
             + ("" if tm.looks[(x, y)] == ALL_SIDES else f" (from {sides_text(tm.looks[(x, y)])})")
             for x, y in tiles[:MAX_LOOKS]]
    if len(tiles) > MAX_LOOKS:
        parts.append(f"and {len(tiles) - MAX_LOOKS} more")
    return "can be looked at with A: " + ", ".join(parts)


def neighbour_word(tm: TileMap, direction: str, notes: MapNotes | None = None) -> str | None:
    """The tile next to the player in ``direction`` in the legend's words, saying what a press
    that way does where the class alone does not (agrees with ``predict_step``). None when the
    tile is off the window. ``notes`` adds where a door, stairs or mat leads (or that it was not
    entered yet) and what a sign said."""
    px, py = tm.player
    dx, dy = DIRECTIONS[direction]
    x, y = px + dx, py + dy
    cell = tm.at(x, y)
    if cell is None:
        return None
    outcome = predict_step(tm, direction)

    def exit_words(tile) -> str:
        found = notes.exits.get(tile) if notes is not None else None
        return f" {found[1]}" if found and found[1] else ""

    if tm.under == PRESS_WARP and tm.press.get((px, py)) == direction:
        return f"way out{exit_words((px, py))} (from the " + ("stairs" if (px, py) in tm.stairs else "exit mat") + " you stand on)"
    edge = tuple(sorted(((px, py), (x, y)), key=lambda t: (t[1], t[0])))
    if edge in tm.walls and cell not in LEDGE.values():
        return "wall"
    if cell in (PERSON, THING):
        thing = next((t for t in tm.things if (t.x, t.y) == (x, y) and ANOTHER_LEVEL not in t.word), None)
        if thing is None:
            return "person" if cell == PERSON else "object"
        note = notes.people.get(thing.local_id) if notes is not None and thing.local_id >= 0 else None
        return note.who(thing.word) if note is not None else thing.word
    if cell in LEDGE.values():
        return "ledge (jump over it)" if outcome == "jump" else "ledge (blocked this way)"
    if cell == DOOR:
        return f"door{exit_words((x, y))} " + ("(walk in)" if outcome == "warp" else "(blocked this way)")
    if cell == SIGN:
        said = notes.signs.get((x, y)) if notes is not None else None
        word = f"sign {said}" if said else "sign"
        if outcome == "read":
            return f"{word} (walking into it reads it)"
        walk, look = tm.signs.get((x, y), (frozenset(), frozenset()))
        if SIDE[direction] in look:
            turned = _slope_turns(tm, direction, walk)
            return f"{word} (blocked; {turned})" if turned else f"{word} (blocked; A reads it)"
        if not walk | look:
            return f"{word} (blocked; read it from the next place)" if (x, y) in tm.beyond else f"{word} (blocked; nothing to read)"
        return f"{word} (blocked)"
    if cell == PRESS_WARP:
        return ("stairs" if (x, y) in tm.stairs else "exit mat") + exit_words((x, y))
    if cell == BLOCKED and (x, y) in tm.looks:
        if SIDE[direction] in tm.looks[(x, y)]:
            return "can be looked at (blocked; A looks at it)"
        return f"can be looked at from {sides_text(tm.looks[(x, y)])} (blocked; not from this side)"
    if cell == WATER:
        return "water (blocked)" if tm.surfing else "water"
    if cell == STEP_WARP:
        return ("hole" if (x, y) in tm.holes else "stairs or entrance") + exit_words((x, y))
    if direction in tm.rides and cell in (OPEN, GRASS):
        return _ride_word(tm, direction)
    if _switch_at(tm, x, y):
        return SWITCH_WORD if cell == OPEN else f"{SWITCH_WORD} in tall grass"      # WP7.65
    if _waterfall_at(tm, x, y):
        return _waterfall_word(tm, direction, outcome)
    ice = _ice_at(tm, x, y)
    if ice is not None:
        if outcome != "slide":
            fell = notes.exits.get((x, y)) if notes is not None else None
            return ice + (f" (it dropped you {'in' + fell[1]} before)" if fell and fell[1] else "")
        end = tm.slides.get(direction)
        return f"{ice} (stepping onto it slides you " + (f"to ({end[0]},{end[1]}))" if end is not None else f"{direction})")
    way = _spin_at(tm, x, y)
    if way == SPIN_STOP:
        return "stop tile"
    if way is not None:
        end = tm.slides.get(direction)
        if outcome != "slide":
            return f"spinning arrow pointing {way} (blocked this way)"
        if end is None:
            return f"spinning arrow pointing {way} (stepping onto it slides you {way})"
        to = "back here" if end == (px, py) else f"to ({end[0]},{end[1]})"
        return f"spinning arrow pointing {way} (stepping onto it slides you {to})"
    if _land_at(tm, x, y):
        return LAND_WORD
    return {OPEN: "open", GRASS: "tall grass", BLOCKED: "blocked", COUNTER: "counter"}.get(cell, "blocked")


def _waterfall_word(tm: TileMap, direction: str, outcome: str) -> str:
    """"Next to you" for a waterfall a press of ``direction`` steps onto (WP7.72): where its current leaves the
    player (``TileMap.pushes``), in the words of ``predict_step``'s outcome."""
    end = tm.pushes.get(direction)
    if outcome == "blocked":
        return f"{WATERFALL_WORD} (its current pushes you back here)"
    if outcome == "move":
        return WATERFALL_WORD            # nothing can be entered below it: the press leaves you on it
    if end is None:
        return f"{WATERFALL_WORD} (its current carries you down)"
    return f"{WATERFALL_WORD} (its current carries you down to ({end[0]},{end[1]}))"


def _ride_word(tm: TileMap, direction: str) -> str:
    """"Next to you" for a press that rides a Cycling Road slope (WP7.63): where the press takes the bicycle, and
    where it rolls if let go there."""
    px, py = tm.player
    dx, dy = DIRECTIONS[direction]
    cell = tm.at(px + dx, py + dy)
    word = SLOPE_WORDS[cell] if (px + dx, py + dy) in tm.slopes else _SPAN_WORDS.get(cell, "open")
    move = tm.rides[direction]
    if move is None:
        return word
    (rx, ry), (ex, ey) = move.reached, move.end
    if (rx, ry) == (px, py):
        return f"{word} (blocked this way)" if (ex, ey) == (px, py) else f"{word} (you roll down to ({ex},{ey}))"
    if direction == "down":
        return f"{word} (you roll down to ({ex},{ey}))"
    went = f"UP rides up to ({rx},{ry})" if direction == "up" else f"takes you to ({rx},{ry})"
    if (ex, ey) == (rx, ry):
        return f"{word} ({went})"
    back = "back here" if (ex, ey) == (px, py) else f"to ({ex},{ey})"
    return f"{word} ({went}; let go there, you roll down {back})"


def _next_to_you(tm: TileMap, marked: dict[Thing, str] | None = None, notes: MapNotes | None = None) -> str | None:
    """``Next to you: up (15,61) blocked, down (15,63) open, ...``: the four tiles around the
    player; a person or thing with its mark (``left (6,8) 1 professor``)."""
    marked = marks(tm) if marked is None else marked
    px, py = tm.player
    parts = []
    for direction in ("up", "down", "left", "right"):
        word = neighbour_word(tm, direction, notes)
        if word is None:
            continue
        dx, dy = DIRECTIONS[direction]
        x, y = px + dx, py + dy
        if tm.at(x, y) in (PERSON, THING):
            thing = next((t for t in tm.things if (t.x, t.y) == (x, y) and ANOTHER_LEVEL not in t.word), None)
            if thing is not None and marked.get(thing):
                word = f"{marked[thing]} {word}"
        parts.append(f"{direction} ({x},{y}) {word}" + (" in the next place" if tm.past_edge(x, y) else ""))
    return ("Next to you: " + ", ".join(parts)) if parts else None


def _tail(tm: TileMap, marked: dict[Thing, str], notes: MapNotes | None = None, style: str = "grid",
          offsets: bool = False) -> list[str]:
    """The lines under the map: legend, walls, what is on screen, the tiles next to the player.
    ``style`` is the legend's: ``grid`` (a line per symbol) or anything else (words)."""
    lines = _legend(tm, marked, style) + _walls(tm)
    for line in (_on_screen(tm, marked, notes, offsets), _next_to_you(tm, marked, notes)):
        if line:
            lines.append(line)
    return lines


def _span_word(tm: TileMap, x: int, y: int) -> str:
    cell = tm.at(x, y)
    if cell == PRESS_WARP:
        return "side stairs" if (x, y) in tm.stairs else "exit mat"
    if cell in (PERSON, THING):      # someone not marked (cannot happen in view; kept total)
        return "person" if cell == PERSON else "object"
    if cell == BLOCKED and (x, y) in tm.looks:
        return _SPAN_WORDS[LOOK]
    way = _spin_at(tm, x, y)
    if way is not None:
        return SPIN_WORDS[way]
    slope = _slope_at(tm, x, y)
    if slope is not None:
        return SLOPE_WORDS[slope]
    if _switch_at(tm, x, y):
        return SWITCH_WORD
    if _waterfall_at(tm, x, y):
        return WATERFALL_WORD
    if _ice_at(tm, x, y):
        return _ice_at(tm, x, y)
    if cell == STEP_WARP and (x, y) in tm.holes:
        return "hole"           # WP7.74 (review #9)
    if _land_at(tm, x, y):
        return LAND_WORD
    return _SPAN_WORDS.get(cell, "blocked")


def _marks_at(tm: TileMap, marked: dict[Thing, str]) -> dict[tuple[int, int], str]:
    """What the grid draws instead of ``rows``: each person's and thing's mark, ``LOOK`` on the tiles
    of ``TileMap.looks``."""
    at = {t: LOOK for t in tm.looks}
    at.update({t: SPIN_MARKS[w] for t, w in tm.spins.items() if _spin_at(tm, *t) is not None})
    at.update({t: SLOPE_MARKS[_slope_at(tm, *t)] for t in tm.slopes if _slope_at(tm, *t) is not None})
    at.update({t: SWITCH_MARK for t in tm.switches if _switch_at(tm, *t)})
    at.update({t: WATERFALL_MARK for t in tm.waterfalls if _waterfall_at(tm, *t)})
    at.update({t: ICE_MARKS[w] for t, w in tm.ice.items() if _ice_at(tm, *t)})
    at.update({(t.x, t.y): m for t, m in marked.items()})
    return at


def _grid_lines(tm: TileMap, marked: dict[Thing, str]) -> list[str]:
    x0, y0, x1, y1 = tm.shown
    at = _marks_at(tm, marked)
    label = max(len(str(y0)), len(str(y1)))
    lines = [" " * (label - 1) + "".join(f"{x:>3}" for x in range(x0, x1 + 1))]
    for y in range(y0, y1 + 1):
        lines.append(f"{y:>{label}} " + "  ".join(at.get((x, y)) or tm.at(x, y) for x in range(x0, x1 + 1)))
    return lines


def tile_words(tm: TileMap, marked: dict[Thing, str] | None = None) -> dict[tuple[int, int], str]:
    """The word of every tile shown, as the word styles write it: a person's or thing's mark, ``you``,
    else its class word (``open``, ``blocked``, ``look-at``, ``ledge down``, ``exit mat``...)."""
    marked = marks(tm) if marked is None else marked
    at = {(t.x, t.y): m for t, m in marked.items()}
    x0, y0, x1, y1 = tm.shown
    return {(x, y): at.get((x, y)) or _span_word(tm, x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)}


def _span_lines(tm: TileMap, marked: dict[Thing, str]) -> list[str]:
    """One line per row shown: ``y10: blocked x2-3; open x4-10; 1 x11; open x12; blocked x13-16``."""
    x0, y0, x1, y1 = tm.shown
    words = tile_words(tm, marked)
    lines = []
    for y in range(y0, y1 + 1):
        runs: list[list] = []
        for x in range(x0, x1 + 1):
            word = words[(x, y)]
            if runs and runs[-1][0] == word:
                runs[-1][2] = x
            else:
                runs.append([word, x, x])
        lines.append(f"y{y}: " + "; ".join(f"{w} x{a}" if a == b else f"{w} x{a}-{b}" for w, a, b in runs))
    return lines


# --- More styles (WP7.16) --------------------------------------------------------------------

_GROUND = {"open": "open ground", "grass": "tall grass"}


def _rectangles(words: dict, x0: int, y0: int, x1: int, y1: int, skip) -> list[tuple[str, int, int, int, int]]:
    """``(word, xa, ya, xb, yb)``: every tile whose word is not in ``skip`` covered once, by runs of
    one word along a row merged with the same run in the rows below (or along a column merged
    sideways, whichever gives fewer rectangles). Sorted by top row, then left column."""

    def sweep(lines, cells, swap: bool):
        out, open_ = [], {}
        for u in lines:
            runs, current = [], None
            for v in cells:
                word = words[(v, u) if not swap else (u, v)]
                if word in skip:
                    current = None
                    continue
                if current is not None and current[0] == word and current[2] == v - 1:
                    current[2] = v
                else:
                    current = [word, v, v]
                    runs.append(current)
            keys = {tuple(r) for r in runs}
            for key in [k for k in open_ if k not in keys]:
                out.append((key, open_.pop(key), u - 1))
            for key in keys:
                open_.setdefault(key, u)
        out += [(key, start, lines[-1]) for key, start in open_.items()]
        if swap:     # runs went down a column x = u: (word, ya, yb) over x from start to end
            return [(w, ua, a, ub, b) for (w, a, b), ua, ub in out]
        return [(w, a, ua, b, ub) for (w, a, b), ua, ub in out]

    rows = sweep(list(range(y0, y1 + 1)), list(range(x0, x1 + 1)), swap=False)
    cols = sweep(list(range(x0, x1 + 1)), list(range(y0, y1 + 1)), swap=True)
    best = cols if len(cols) < len(rows) else rows
    return sorted(best, key=lambda r: (r[2], r[1], r[4], r[3]))


def _area_text(xa: int, ya: int, xb: int, yb: int) -> str:
    """``(4,7)`` for one tile, else ``x5-9 y4-6`` (``x5`` or ``y7`` for one column or row)."""
    if (xa, ya) == (xb, yb):
        return f"({xa},{ya})"
    xs = f"x{xa}" if xa == xb else f"x{xa}-{xb}"
    ys = f"y{ya}" if ya == yb else f"y{ya}-{yb}"
    return f"{xs} {ys}"


def _sparse_lines(tm: TileMap, marked: dict[Thing, str]) -> list[str]:
    """The rows and columns shown, the ground most of them are (open ground or tall grass), then one
    line per rectangle of anything else, top to bottom: ``blocked x5-9 y4-6``, ``sign (4,7)``."""
    x0, y0, x1, y1 = tm.shown
    words = tile_words(tm, marked)
    counts = {w: sum(1 for v in words.values() if v == w) for w in _GROUND}
    ground = "grass" if counts["grass"] > counts["open"] else "open"
    rects = _rectangles(words, x0, y0, x1, y1, skip={ground, "you"})
    lines = [f"Shown: x{x0}-{x1}, y{y0}-{y1}. Every tile there is {_GROUND[ground]} except these "
             "(x5-9 y4-6 means every tile with x from 5 to 9 and y from 4 to 6):"]
    lines += [f"{w} {_area_text(xa, ya, xb, yb)}" for w, xa, ya, xb, yb in rects]
    if not rects:
        lines.append("(nothing)")
    return lines


_RAY_STOPS = frozenset({"blocked", "look-at", "dark", SPIN_WORDS["up"], SPIN_WORDS["down"], SPIN_WORDS["left"],
                        SPIN_WORDS["right"], *SLOPE_WORDS.values(), WATERFALL_WORD, ICE})
"""Words a straight line stops at: past a spinning arrow a press does not go straight on (WP7.60), nor past a
waterfall, whose current pushes a surfer down (WP7.72), and over sliding ice it goes more than a tile (WP7.78)."""


def _ray_lines(tm: TileMap, marked: dict[Thing, str], notes: MapNotes | None = None) -> list[str]:
    """What lies along each of the four straight lines from the player, in order, with the steps to
    each run, up to the first blocked tile (``#`` or ``?``), a wall between two tiles or the edge of
    the view: ``left: open 1 to 4 steps away, then blocked 5 steps away (1,8)``. ``notes``: a named
    trainer is called by its name (WP7.44)."""
    words = tile_words(tm, marked)

    def who(t: Thing) -> str:
        note = notes.people.get(t.local_id) if notes is not None and t.local_id >= 0 else None
        return note.who(t.word) if note is not None else t.word

    names = {(t.x, t.y): f"{m} {who(t)}" for t, m in marked.items()}
    px, py = tm.player
    lines = ["Straight lines from you (1 step away is the tile next to you):"]
    for direction in ("up", "down", "left", "right"):
        if tm.under == PRESS_WARP and tm.press.get((px, py)) == direction:
            # as "Next to you" says (WP7.78, item 46: "left: blocked 1 step away (9,2)" beside "left (9,2) way out")
            lines.append(f"{direction}: the way out, from the {'stairs' if (px, py) in tm.stairs else 'exit mat'} you "
                         "stand on")
            continue
        dx, dy = DIRECTIONS[direction]
        runs: list[list] = []          # [word, first step, last step, last tile]
        end = None
        crossed = None                 # WP2.17: the step that leaves this place, if the line does
        x, y, k = px, py, 0
        while True:
            nx, ny, k = x + dx, y + dy, k + 1
            if not tm.in_view(nx, ny):
                end = "the dark" if tm.dark else "the edge of the view"
                break
            if crossed is None and tm.past_edge(nx, ny):
                crossed = k
            if tuple(sorted(((x, y), (nx, ny)), key=lambda t: (t[1], t[0]))) in tm.walls:
                end = f"a wall before ({nx},{ny})"
                break
            word = names.get((nx, ny)) or words[(nx, ny)]
            if runs and runs[-1][0] == word and word not in names.values():
                runs[-1][2], runs[-1][3] = k, (nx, ny)
            else:
                runs.append([word, k, k, (nx, ny)])
            if words[(nx, ny)] in _RAY_STOPS:
                break
            x, y = nx, ny
        parts = []
        for word, a, b, (tx, ty) in runs:
            if a == b:
                parts.append(f"{word} {a} step{'s' if a > 1 else ''} away ({tx},{ty})")
            else:
                parts.append(f"{word} {a} to {b} steps away")
        if end:
            parts.append(end)
        line = f"{direction}: " + ", then ".join(parts)
        if crossed is not None:
            line += f" (the next place from {crossed} step{'s' if crossed > 1 else ''} away)"
        lines.append(line)
    return lines


CELL_SYMBOLS = {GRASS: "G"}
"""Symbols the ``cells`` style writes differently from the grid: a comma before a number reads as a
list separator (``,12``), so tall grass is ``G`` there (the legend says so)."""


def _cell(symbol: str, x: int) -> str:
    """``S4`` (a sign at x=4); a person's digit mark with a colon, ``1:8``, so it is not read as x=18."""
    symbol = CELL_SYMBOLS.get(symbol, symbol)
    return f"{symbol}:{x}" if symbol.isdigit() else f"{symbol}{x}"


def _cell_lines(tm: TileMap, marked: dict[Thing, str]) -> list[str]:
    """One line per row shown, each tile as the grid's symbol followed by its x:
    ``y7: #0 #1 .2 .3 S4 #5 D6`` (symbol first: about a third fewer tokens than ``4:S``)."""
    x0, y0, x1, y1 = tm.shown
    at = _marks_at(tm, marked)
    return [f"y{y}: " + " ".join(_cell(at.get((x, y)) or tm.at(x, y), x) for x in range(x0, x1 + 1))
            for y in range(y0, y1 + 1)]


AXES = "x across; y grows downward: a smaller y is further up/north"
"""Said once in every style's first line (WP7.17): a model wrote "move north toward (16,16)" for a
tile to the south and pressed UP into a door; the spans family had lost the grid's "(x across,
y down)"."""
_SPANS_HEAD = f"Map of the screen ({AXES}), one line per row y, each run of tiles with its x. "


def render(tm: TileMap, notes: MapNotes | None = None, *, style: str = "grid") -> str:
    """The text the model reads: header, the map, legend, people and things with their marks, doors,
    exits and signs, and the four tiles next to the player. Only the rows and columns
    ``TileMap.view`` keeps. ``notes`` (``MapNotes``) gives the memory rendering; without them the
    text holds only what the screen shows. ``style`` (``STYLES``) is how the map itself is written:

    - ``grid``: rows of symbols under x and y labels;
    - ``spans``: one line per row with runs of tiles (``y7: blocked x0-1; open x2-3; sign x4``);
    - ``sparse``: the rows and columns shown, the ground most of them are, and one line per
      rectangle of anything else (``blocked x5-9 y4-6``): no line for open ground;
    - ``rays``: spans, then what lies along the four straight lines from the player with the
      steps to each run, up to the first blocked tile;
    - ``cells``: one line per row, every tile as its symbol and its own x (``y7: #0 #1 .2 .3 S4``),
      the grid's symbols and legend (tall grass ``G``, ``CELL_SYMBOLS``; a person ``1:8``): nothing to
      count;
    - ``compass``: spans, and the "On screen" line gives each thing's offset from the player in
      presses (``door (6,7) [1 up]``), so no coordinates need subtracting.

    The legend is the grid's (a line per symbol) for ``grid`` and ``cells``, the words' for the
    others."""
    if style not in STYLES:
        raise ValueError(f"unknown map style {style!r}; expected one of {STYLES}")
    marked = marks(tm)
    header = _header(tm)
    if style == "grid":
        lines = [f"Map of the screen ({AXES}). " + header] + _grid_lines(tm, marked)
    elif style == "cells":
        people = "; 1:8 is person 1 at x=8" if any(m.isdigit() for m in marked.values()) else ""
        lines = [f"Map of the screen ({AXES}), one line per row y; each tile is its symbol and then its x "
                 f"(S4 is a sign at x=4{people}). " + header] + _cell_lines(tm, marked)
    elif style == "sparse":
        lines = [f"Map of the screen ({AXES}). " + header] + _sparse_lines(tm, marked)
    else:
        lines = [_SPANS_HEAD + header] + _span_lines(tm, marked)
        if style == "rays":
            lines += _ray_lines(tm, marked, notes)
    lines[1:1] = _edge_lines(tm)
    legend = style if style in ("grid", "cells") else "words"
    lines += _tail(tm, marked, notes, legend, offsets=style == "compass")
    return "\n".join(_dark_lines(tm) + lines)


def _dark_lines(tm: TileMap) -> list[str]:
    """``DARK_LINE`` while the map is dark (WP7.62), else nothing."""
    if not tm.dark:
        return []
    n = max(tm.dark_reach, 1)
    return [DARK_LINE.format(n=n, tiles="tile" if n == 1 else "tiles")]


def render_compact(tm: TileMap) -> list[str]:
    """A narrower rendering for tools/play.py's side panel (about 35 characters): one space
    between columns and only the last digit of each x in the top line. For people, not models."""
    marked = marks(tm)
    at = _marks_at(tm, marked)
    x0, y0, x1, y1 = tm.shown
    label = max(len(str(y0)), len(str(y1)))
    lines = _dark_lines(tm) + [_header(tm),
             f"x {x0}..{x1}",
             " " * (label + 1) + " ".join(str(x % 10) for x in range(x0, x1 + 1))]
    for y in range(y0, y1 + 1):
        lines.append(f"{y:>{label}} " + " ".join(at.get((x, y)) or tm.at(x, y) for x in range(x0, x1 + 1)))
    lines += _tail(tm, marked)
    return lines


def read_map_text(bridge, profile, mode_state=None) -> str | None:
    """``render(read_tilemap(...))``, or None when there is no map on screen."""
    tm = read_tilemap(bridge, profile, mode_state)
    return None if tm is None else render(tm)


# --- What the map promises about one step --------------------------------------------------

def predict_step(tm: TileMap, direction: str) -> str:
    """What the map says one press of ``direction`` does from where the player stands:
    ``move``, ``jump``, ``blocked``, ``warp``, ``read`` (a sign that pressing toward it from
    this side reads: the player stays), ``slide`` (a spinning arrow: the step onto it starts a slide,
    ``TileMap.slides`` says where it ends; WP7.60) or ``pushed`` (a surfer onto a waterfall whose current carries
    them down to another tile, ``TileMap.pushes``; one pressed up from right below it is ``blocked``, WP7.72). Uses only what the rendered map shows, so a test that
    compares this with the game measures what the model is told."""
    px, py = tm.player
    if tm.under == PRESS_WARP and tm.press.get((px, py)) == direction:
        return "warp"
    dx, dy = DIRECTIONS[direction]
    target = tm.at(px + dx, py + dy)
    edge = tuple(sorted(((px, py), (px + dx, py + dy)), key=lambda t: (t[1], t[0])))
    if direction in tm.rides:
        move = tm.rides[direction]
        if move is not None and move.end == (px, py) and move.reached == (px, py):
            return "blocked"
        return "slope"      # WP7.63: ``TileMap.rides`` says where the bike goes and where it rolls
    if edge in tm.walls and target not in LEDGE.values():
        return "blocked"
    if target in (OPEN, GRASS) and tm.spins.get((px + dx, py + dy), SPIN_STOP) != SPIN_STOP:
        return "slide"
    if _ice_at(tm, px + dx, py + dy) == ICE:
        return "move" if tm.slides.get(direction) == (px + dx, py + dy) else "slide"        # WP7.78
    if _waterfall_at(tm, px + dx, py + dy):
        # WP7.72: its current pushes a surfer down off it; pressed up from right below, back where they were. The
        # planner never walks onto one (``pathfind.read_terrain`` closes it)
        end = tm.pushes.get(direction)
        if end == (px, py):
            return "blocked"
        return "move" if end == (px + dx, py + dy) else "pushed"
    if target in (OPEN, GRASS, PRESS_WARP):
        return "move"
    if target == WATER:
        return "blocked"        # on foot; while surfing ``~`` is only water with a wall in it (WP7.61)
    if target == STEP_WARP:
        return "warp"
    if target == DOOR:
        return "warp" if direction == "up" else "blocked"
    if target in LEDGE.values():
        return "jump" if target == LEDGE[direction] else "blocked"
    if target == SIGN and SIDE[direction] in tm.signs.get((px + dx, py + dy), (frozenset(),))[0]:
        return "read"
    return "blocked"


# --- What stood in the way of a blocked step, and other notes on the map ---------------------
#
# One plain sentence each, in the text map's own words, for the result line (the core shows them
# only with ``action_feedback`` and ``tile_grid`` on: ``ActResult.blocked_note``). Read-only.

_JUMP_FROM = {"down": "above", "up": "below", "left": "the right", "right": "the left"}


def _look_clause(sides, side: str) -> str:
    """'' or a sentence saying that A starts something on a ``LOOK`` tile (``TileMap.looks``: a bg
    event, a notice, or a metatile script, a bookshelf, a PC, a poster), and from where."""
    if not sides:
        return ""
    if side in sides:
        return " Something there can be looked at: press A while facing it."
    return f" Something there can be looked at with A from {sides_text(sides)}."


def _slope_turns(tm: TileMap, direction: str, walk) -> str | None:
    """For a sign to the left or right of a bicycle on a Cycling Road slope, why A does not read it from there, with
    what does (``walk``: the sides it is read from by moving into it); None anywhere else. The slope turns the bicycle
    down as soon as the press toward the sign is let go, so the A after it meets the tile below (Terra T24408, T24419:
    RIGHT, A at (11,97) beside the sign (12,97), told "Press A while facing it to read it")."""
    if direction not in ("left", "right") or tm.player not in tm.slopes:
        return None
    return ("the slope turns you down as soon as you let go, so A does not reach it from this side"
            + ("; rolling down into it from above reads it" if "above" in walk else ""))


def _sign_clause(tm: TileMap, tile, side: str) -> str:
    walk, look = tm.signs.get(tile, (frozenset(), frozenset()))
    if side in look:
        turned = _slope_turns(tm, next(d for d, name in SIDE.items() if name == side), walk)
        if turned:
            return f" {turned[0].upper()}{turned[1:]}."
        return " Press A while facing it to read it."
    if walk | look:
        return f" It can be read from {sides_text(walk | look)}."
    if tile in tm.beyond:
        return " It belongs to the next place: read it from there."
    return " It has nothing to read."


def _person_words(thing: Thing, names: dict | None, article: str) -> str:
    """``A person (young man)`` (``article`` "A"), or ``LEADER BROCK (young man)`` for a trainer the memory
    has a name for (WP7.44)."""
    name = names.get(thing.local_id) if names and thing.local_id >= 0 else None
    return f"{name} ({thing.word})" if name else f"{article} person ({thing.word})"


BOULDER_WORD = "boulder"         # the object word of OBJ_EVENT_GFX_PUSHABLE_BOULDER (field.OBJECT_WORDS)


def strength_on(bridge, profile) -> bool:
    """``FLAG_SYS_USE_STRENGTH``: Strength was used here, so a press toward a boulder pushes it (WP7.61; the
    game clears the flag on every map load)."""
    from harness.gen3.reader import Reader
    try:
        return Reader(bridge, profile).flag("FLAG_SYS_USE_STRENGTH")
    except Exception:  # noqa: BLE001 - a fake bridge or profile without the flag: not on
        return False


SHORE_CLAUSE = "at the edge of the water: you cannot get out of the water onto a tile where {who} stands"
"""Said of someone on the shore tile a surfer tried to land on (WP7.69, ``CanStopSurfing``; WP7.72 moved it here)."""


def _shore_words(thing: Thing, names: dict | None, x: int, y: int) -> str:
    """``A person (fisherman) stands on (11,8), at the edge of the water: ...`` without the final stop."""
    if thing.category == "thing":
        what = on_tile_words((thing.word, thing.category), (x, y))
    else:
        name = names.get(thing.local_id) if names and thing.local_id >= 0 else None
        what = f"{name} ({thing.word}) stands on ({x},{y})" if name else \
            on_tile_words((thing.word, thing.category), (x, y))
    who = "something" if thing.category == "thing" else "someone"
    return f"{what[0].upper()}{what[1:]}, " + SHORE_CLAUSE.format(who=who)


def _boulder_words(x: int, y: int, way: str, direction: str, strength: bool, target: bool) -> str:
    """What a boulder at (x, y) does with a press toward it (WP7.61, WP7.69): with Strength on it is pushed when the
    tile past it is free (``TryPushBoulder``), without it nothing moves it."""
    dx, dy = DIRECTIONS[direction]
    if strength:
        if target:
            return (f"A boulder is at ({x},{y}): Strength is on, so a press toward it pushes it one tile when the tile "
                    f"past it is free; you stay where you are.")
        # a block means the tile past it is not free; "press A" would only ask about Strength again
        return (f"A boulder is in the way at ({x},{y}): Strength is on, but it cannot be pushed {direction} from "
                f"here, because ({x + dx},{y + dy}) past it is not free.")
    return (f"A boulder {way} at ({x},{y}): Strength is not in use here, so pressing into it does not move it. "
            f"Face it and press A to check it.")


def _waterfall_sentence(x: int, y: int, way: str, entered: bool) -> str:
    """A waterfall's note (WP7.69, moved here by WP7.72): what its current did to the press that went onto it
    (``entered``), else what it does."""
    if entered:
        return f"A waterfall is at ({x},{y}): you moved onto it and its current pushed you back."
    return f"A waterfall {way} at ({x},{y}): its current pushes anyone who swims onto it down (south), so it cannot be swum up."


def _entered_from(g: FieldGrid, x: int, y: int) -> str:
    """" Step onto it from (2,6) with LEFT." for stairs, an entrance or a mat on another level than the ground beside
    it: the neighbours a step onto it can be taken from, on ground that joins levels (elevation 0) or its own (WP7.78,
    item 41: a Pokémon Center's side stairs (1,6), pressed at from (1,5) and (1,7), Ornith T253 to T267); else ""."""
    if g.classify(x, y, g.elevation(x, y))[0] not in (STEP_WARP, PRESS_WARP):
        return ""
    ways = []
    for d, (dx, dy) in DIRECTIONS.items():
        n = (x - dx, y - dy)
        level = g.elevation(*n)
        if level in (0, g.elevation(x, y)) and g.classify(*n, level)[0] in (OPEN, GRASS) and not g.closed_between(n, d):
            ways.append(f"from ({n[0]},{n[1]}) with {d.upper()}")
    return f" Step onto it {' or '.join(ways)}." if ways else ""


def blocked_note(bridge, profile, direction: str, mode_state=None, *, target: bool = False,
                 names: dict | None = None, entered: bool = False) -> str | None:
    """One plain sentence on what stands on the tile the player tried to enter by pressing
    ``direction`` from where they stand now, in the words of the text map's legend; None when
    the map is not on screen or the tile is one the map shows as walkable (a script pushed the
    player back, someone moved: the kind cannot be told). Read-only; call it on the settled
    frame after a blocked press (or before a press that cannot succeed).

    ``target`` (WP7.21): the tile is where a ``walk_to`` was sent and the walk ended beside it,
    facing it; the same classification and words, said of the tile rather than of a move ("A sign
    is at (4,7): signs cannot be walked onto. Press A while facing it to read it.", "The tile at
    (5,7) is blocked (# on the map): it cannot be walked on."). Before, such a walk ended with
    only "You are at (5,8), next to (5,7), facing up.", and a small model went on taking (5,7)
    for a door (E4B run, Nov 30, 2026).

    ``names``: local id -> a trainer's name (``Explorer.names``, WP7.44), for "LEADER BROCK (young man)
    is in the way at (6,5).".

    ``entered``: the press went onto the tile and came back (its trail touched it), which only a waterfall's
    current does: "you moved onto it and its current pushed you back".

    WP7.72 brought here the notes WP7.69 had added in the executor, so that the result line, ``facing_note`` and a
    walk_to's note say the same: someone on the shore tile a surfer tried to land on ("A person (fisherman) stands
    on (11,8), at the edge of the water: ..."), a boulder with Strength not in use, and a waterfall."""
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
    way = "is" if target else "is in the way"
    if cell in (PERSON, THING):
        thing = next((t for t in tm.things if (t.x, t.y) == (x, y) and ANOTHER_LEVEL not in t.word), None)
        if thing is None:
            return None
        if lands_on(g, x, y):
            # WP7.69: a surfer does not land where anyone on level 0 or 3 stands (CanStopSurfing)
            text = _shore_words(thing, names, x, y) + "."
        elif cell == PERSON:
            text = f"{_person_words(thing, names, 'A')} {way} at ({x},{y})."
        elif thing.word == BOULDER_WORD:
            # WP7.61, WP7.69: whether Strength is in use (FLAG_SYS_USE_STRENGTH, cleared on every map load)
            text = _boulder_words(x, y, way, direction, strength_on(bridge, profile), target)
        else:
            text = f"An object ({thing.word}) {way} at ({x},{y}): face it and press A to check it."
    elif cell in LEDGE.values():
        jump = next(d for d, glyph in LEDGE.items() if glyph == cell)
        if jump == direction:
            return None          # the way it can be jumped: the map cannot say why the jump failed
        text = f"A ledge {way} at ({x},{y}): it can only be jumped {jump} from {_JUMP_FROM[jump]}."
    elif g.closed_between((px, py), direction) and cell != BLOCKED:
        a, b = sorted(((px, py), (x, y)), key=lambda t: (t[1], t[0]))
        text = f"A wall {way} between ({a[0]},{a[1]}) and ({b[0]},{b[1]})."
    elif cell == SIGN:
        text = f"A sign {way} at ({x},{y}): signs cannot be walked onto." + _sign_clause(tm, (x, y), SIDE[direction])
    elif cell == COUNTER:
        text = f"A counter {way} at ({x},{y}): talk across it."
    elif cell == DOOR:
        if direction == "up":
            return None
        text = f"A door {way} at ({x},{y}): walk up into it."
    elif cell == WATER:
        text = f"Water {way} at ({x},{y}): it cannot be walked on."
    elif cell == BLOCKED:
        if g.off_map_edge(x, y):
            text = f"The edge of this place is at ({x},{y}): no other place connects there."
        elif g.behavior(x, y) in g.mb.surfable:
            # WP7.64: water with a wall in it, rocks in the water: told as water it read "cannot be walked on" to a
            # surfer, and on foot the model tried Surf on it ("No SURFING here!", terra T3217 to T3236)
            text = f"Rocks in the water {'are' if target else 'are in the way'} at ({x},{y}): nobody can swim or walk there."
        elif g.classify(x, y, 0)[0] != BLOCKED:      # open to a player on any level but this one
            text = f"The tile at ({x},{y}) is on another level: you cannot step onto it from here." + _entered_from(g, x, y)
        else:
            clause = _look_clause(tm.looks.get((x, y)), SIDE[direction])
            text = (f"The tile at ({x},{y}) is blocked ({LOOK if clause else '#'} on the map): it cannot be walked on."
                    + clause)
    elif _spin_at(tm, x, y) not in (None, SPIN_STOP):
        # WP7.60: a walk_to a spinning arrow stands beside it; say what a step onto it does
        point = tm.spins[(x, y)]
        end = tm.slides.get(direction)
        where = f"to ({end[0]},{end[1]})" if end is not None else point
        text = (f"A spinning arrow pointing {point} {way} at ({x},{y}): you cannot stop on it; stepping onto it "
                f"slides you {where}.")
    elif _waterfall_at(tm, x, y):
        text = _waterfall_sentence(x, y, way, entered and not target)       # WP7.69, WP7.72
    elif target and _ice_at(tm, x, y) == ICE and tm.slides.get(direction) != (x, y):
        # WP7.78: a walk_to sliding ice no slide ends on stands beside it
        end = tm.slides.get(direction)
        text = f"Ice is at ({x},{y}): you cannot stop on it; stepping onto it slides you " + \
            (f"to ({end[0]},{end[1]})." if end is not None else f"{direction}.")
    else:
        return None
    if tm.under == PRESS_WARP and tm.press.get((px, py)) not in (None, direction):
        kind = "stairs" if (px, py) in tm.stairs else "an exit mat"
        text += f" You are on {kind}: press {tm.press[(px, py)].upper()} to use it."
    return text


def _out_of_reach_by_level(g: "FieldGrid", x: int, y: int) -> bool:
    """A at the object on (x, y) finds nothing because it stands on another level than the player
    (GetInteractedObjectEventScript asks GetObjectEventIdByPosition with the player's elevation, or 0 when the
    tile's own is 0; AreElevationsCompatible). WP2.30: the hiker (14,10) of Ruin Valley, on the sand below the
    grass at (14,9): "Nothing to interact with: the tile in front of you, (14,10), is a person (hiker)."
    (Terra T20051)."""
    mine = getattr(g, "player_elevation", 0)
    if not mine or not g.elevation(x, y):
        return False
    for k in range(OBJECT_EVENTS_COUNT):
        base = k * OBJECT_EVENT_SIZE
        if base == g.me or not g.objects[base + OBJ_FLAGS0] & 1:
            continue
        ox, oy = (v - MAP_OFFSET for v in struct.unpack_from("<hh", g.objects, base + OBJ_CURRENT))
        if (ox, oy) == (x, y):
            return g.objects[base + OBJ_ELEVATION] & 0x0F not in (0, mine)
    return False


def facing_note(bridge, profile, mode_state=None, *, names: dict | None = None) -> str | None:
    """After an A in the field that started nothing: what the tile the player faces is, in the
    legend's words ("Nothing to interact with: the tile in front of you, (34,12), is a ledge.").
    It agrees with the "Next to you" line (``neighbour_word``, ``predict_step``) for that tile:
    where a press of the facing direction leaves by the exit mat or stairs underfoot, walks in a
    door, steps onto stairs, jumps a ledge or reads a sign, the note says so and names the press
    (WP7.11: on the exit mat (30,62) of Viridian Forest the note called the way out "a blocked
    tile (#)" while the "Next to you" line said "way out"). None when no map is on screen.
    Read-only."""
    tm = read_tilemap(bridge, profile, mode_state)
    if tm is None or tm.facing not in DIRECTIONS:
        return None
    px, py = tm.player
    dx, dy = DIRECTIONS[tm.facing]
    x, y = px + dx, py + dy
    cell = tm.at(x, y)
    if cell is None:
        return None
    side = SIDE[tm.facing]
    press = tm.facing.upper()
    outcome = predict_step(tm, tm.facing)
    if tm.under == PRESS_WARP and tm.press.get((px, py)) == tm.facing:
        kind = "stairs" if (px, py) in tm.stairs else "an exit mat"
        return (f"Nothing to interact with: you stand on {kind}, and the tile in front of you, ({x},{y}), is the "
                f"way out: press {press} to leave (A is not needed).")
    edge = tuple(sorted(((px, py), (x, y)), key=lambda t: (t[1], t[0])))
    if edge in tm.walls and cell not in LEDGE.values():
        return f"Nothing to interact with: a wall stands between you and the tile in front of you, ({x},{y})."
    if cell in (PERSON, THING):
        thing = next((t for t in tm.things if (t.x, t.y) == (x, y) and ANOTHER_LEVEL not in t.word), None)
        if thing is None:
            return None
        g = FieldGrid(bridge, profile, px - 2, py - 2, 5, 5)
        if lands_on(g, x, y):
            # WP7.72: A does not reach someone on the shore (their level does not match the surfer's,
            # GetInteractedObjectEventScript); the words of blocked_note
            shore = _shore_words(thing, names, x, y)
            if shore.startswith(("A ", "An ")):
                shore = shore[0].lower() + shore[1:]
            return f"Nothing to interact with from here: {shore}."
        if _out_of_reach_by_level(g, x, y):
            who = _person_words(thing, names, "a") if cell == PERSON else f"an object ({thing.word})"
            return (f"Nothing to interact with from here: {who} is at ({x},{y}), but on another level (higher or lower "
                    f"ground) than you, and A does not reach across.")
        if cell == PERSON:
            words = _person_words(thing, names, "a")
        elif thing.word == BOULDER_WORD:   # WP7.72: the words of blocked_note
            words = ("a boulder: Strength is on, so a press toward it pushes it one tile when the tile past it is "
                     "free, and you stay where you are" if strength_on(bridge, profile)
                     else "a boulder: Strength is not in use here, so pressing into it does not move it")
        else:
            words = f"an object ({thing.word})"
    elif _waterfall_at(tm, x, y):          # WP7.72: the words of blocked_note
        words = (f"a {WATERFALL_WORD}: its current pushes anyone who swims onto it down (south), so it cannot be "
                 f"swum up")
    elif cell in LEDGE.values():
        words = "a ledge" + (f": press {press} to jump over it" if outcome == "jump" else "")
    elif cell == SIGN:
        walk, look = tm.signs.get((x, y), (frozenset(), frozenset()))
        if outcome == "read":
            words = f"a sign that A does not read from this side, but pressing {press} into it does"
        elif walk | look:
            words = f"a sign that cannot be read from this side (it can be read from {sides_text(walk | look)})"
        elif (x, y) in tm.beyond:
            words = "a sign of the next place: read it from there"
        else:
            words = "a sign with nothing to read"
    elif cell == PRESS_WARP:
        words = "stairs" if (x, y) in tm.stairs else "an exit mat"
        if (x, y) in tm.press:     # the legend's words (WP8.59: E4B pressed A at (10,2) on 14 turns)
            words += f": stand on {'this tile' if (x, y) in tm.stairs else 'it'} and press {tm.press[(x, y)].upper()}"
    elif cell == BLOCKED and (x, y) in tm.looks:
        sides = tm.looks[(x, y)]
        words = ("something that can be looked at (?): press A while facing it" if side in sides
                 else f"something that can be looked at (?), but not from this side: only from {sides_text(sides)}")   # item 161
    elif cell == BLOCKED:
        g = FieldGrid(bridge, profile, px - 2, py - 2, 5, 5)
        words = "the edge of this place" if g.off_map_edge(x, y) else "a blocked tile (#)"
    elif cell == DOOR:
        words = f"a door: press {press} to walk in" if outcome == "warp" else "a door (it is entered by walking up into it)"
    elif cell == STEP_WARP:
        words = f"stairs or an entrance: press {press} to step onto it"
    elif cell == WATER and outcome == "move":
        words = f"water you can swim on: press {press}"
    elif _switch_at(tm, x, y):
        words = f"a {SWITCH_WORD}"            # WP7.65
    elif _ice_at(tm, x, y):
        words = _ice_at(tm, x, y)               # WP7.78
    else:
        words = {OPEN: "open ground", GRASS: "tall grass", WATER: "water",
                 COUNTER: "a counter with nobody across it"}.get(cell)
        if words is None:
            return None
        if tm.past_edge(x, y):     # a tile of the place connected there, in this place's numbers (WP8.59)
            words += " in the next place" + (f": press {press} to cross into it" if outcome == "move" else "")
    return f"Nothing to interact with: the tile in front of you, ({x},{y}), is {words}."


def no_surf_ahead(bridge, profile) -> bool:
    """The tile the player faces is water that Surf cannot be started on (``FieldGrid.surf_starts``, WP7.82). Read-only."""
    px, py = struct.unpack("<hh", bridge.read_range(bridge.read32(profile.symbol("gSaveBlock1Ptr")) + SB1_POS, 4))
    g = FieldGrid(bridge, profile, px - 1, py - 1, 3, 3)
    if g.facing not in DIRECTIONS:
        return False
    x, y = g.player[0] + DIRECTIONS[g.facing][0], g.player[1] + DIRECTIONS[g.facing][1]
    return g.behavior(x, y) in g.mb.surfable and not g.surf_starts(x, y)


def underfoot_words(bridge, profile, mode_state=None) -> str | None:
    """What the tile the player stands on is, in the legend's words ("open ground", "an exit mat: press DOWN to use
    it"), for a walk_to the tile already stood on (WP8.59: Ornith 9B took Route 1's (16,13) for the lab's door and was
    told only "You are already at (16,13) in Route 1.", Dec 13, 2026, T235 and T295). None when no map is on screen or
    the tile is something else. Read-only."""
    tm = read_tilemap(bridge, profile, mode_state)
    if tm is None:
        return None
    if tm.under == PRESS_WARP:
        use = f": press {tm.press[tm.player].upper()} to use it" if tm.player in tm.press else ""
        return ("stairs" if tm.player in tm.stairs else "an exit mat") + use
    if tm.player in tm.switches:             # item 128: Luna T55574 stood on Victory Road's switch, "(open ground)"
        return f"a {SWITCH_WORD}"
    return {OPEN: "open ground", GRASS: "tall grass", STEP_WARP: "stairs or an entrance"}.get(tm.under)


def way_back(bridge, profile, previous: tuple[int, int], name: str, mode_state=None) -> str | None:
    """Just after a map change: which press takes the player straight back to ``previous`` (the
    map just left, as (group, number); ``name`` is its name), when that is a door, stairs or an
    entrance next to the player or the exit mat they stand on. None otherwise. Uses the warp
    events' destinations only to recognise the way back to a place the player has just seen."""
    found = way_back_exit(bridge, profile, previous, name, mode_state)
    return found[0] if found is not None else None


OPPOSITE = {"up": "down", "down": "up", "left": "right", "right": "left"}
STAND_ON_WORDS = "this entrance"     # way_back_exit's words for stairs or an entrance the player stands on


def step_off(tm: TileMap) -> str | None:
    """A direction that steps the player off the tile they stand on onto plain ground (open ground
    before tall grass, the way they face first) from which the opposite press walks straight back
    onto it, by the text map's own rules (``predict_step``; a wall between two tiles blocks both
    ways). None when no such neighbour is on the map."""
    px, py = tm.player
    order = [tm.facing] if tm.facing in DIRECTIONS else []
    order += [d for d in ("up", "down", "left", "right") if d not in order]
    for ground in (OPEN, GRASS):
        for d in order:
            dx, dy = DIRECTIONS[d]
            if tm.at(px + dx, py + dy) == ground and predict_step(tm, d) == "move" \
                    and not _waterfall_at(tm, px + dx, py + dy):
                return d
    return None


def way_back_exit(bridge, profile, previous: tuple[int, int], name: str,
                  mode_state=None) -> tuple[str, tuple[int, int], str] | None:
    """``way_back``'s sentence with the warp tile it is about (the mat under the player, or the
    door, stairs or entrance next to them) and the words for it ("this door", "this exit mat",
    "these stairs", "this way"), for the exploration memory's count of passes (WP7.12)."""
    tm = read_tilemap(bridge, profile, mode_state)
    if tm is None:
        return None
    dests = warp_destinations(bridge, profile.symbol("gMapHeader"))

    def back(tile) -> bool:
        d = dests.get(tile)
        return d is not None and (d[1], d[2]) == tuple(previous)

    px, py = tm.player
    if tm.under == PRESS_WARP and (px, py) in tm.press and back((px, py)):
        stairs = (px, py) in tm.stairs
        kind = "stairs" if stairs else "exit mat"
        return (f"You are on the {kind} back to {name}: {tm.press[(px, py)].upper()} goes back there.",
                (px, py), "these stairs" if stairs else "this exit mat")
    if tm.under == STEP_WARP and back((px, py)):
        # Arrived on stairs, a ladder or an entrance that warps when walked onto (WP7.48: Qwen 4 35B on Mt.
        # Moon, Dec 4, 2026, pressed A, A and a blocked DOWN for 5 turns on B1F's (26,36) before UP, DOWN
        # took it back): standing on it does nothing, so say that walking onto it again goes back. WP7.75: no
        # example presses and no instruction (Luna T40169 sent the example "UP, then DOWN" one turn after arriving on
        # Victory Road 2F, where it had meant to stay, and was back on 1F).
        if step_off(tm) is not None:
            return (f"You are standing on stairs or an entrance that leads back to {name}. Standing on it does "
                    f"nothing; walking off it and onto it again would take you back there.",
                    (px, py), STAND_ON_WORDS)
    for direction in ("up", "down", "left", "right"):
        dx, dy = DIRECTIONS[direction]
        tile = (px + dx, py + dy)
        cell = tm.at(*tile)
        if cell not in (DOOR, STEP_WARP) or not back(tile) or predict_step(tm, direction) != "warp":
            continue
        if cell == DOOR:
            return f"You are right outside the door of {name}: {direction.upper()} goes back in.", tile, "this door"
        return f"The way back to {name} is next to you: {direction.upper()} goes back there.", tile, "this way"
    return None
