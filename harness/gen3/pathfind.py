"""The way to a tile of the current map, for the ``pathfinder`` help switch (WP7.6).

``read_terrain(bridge, profile)`` reads the whole current map as the game holds it now (the
grid, the tilesets' behaviours, the map's warp events, the connections, the people standing
on it) through ``tilemap.FieldGrid``, so every tile is judged by the same step rules as the
text map, not only the tiles that have been on screen. ``plan(terrain, start, elevation,
target)`` finds the shortest walk there. Read-only and pure: nothing here steps the emulator.
The press-by-press execution, with the stop events, is ``Executor._walk`` in ``actions.py``.

The planner
===========

A breadth-first search (Dijkstra on (steps, signs opened, tall-grass tiles entered), so of two
walks of the same length the one that passes no sign facing it wins, then the one with less grass)
over the states (x, y, elevation):

- A step goes to a neighbouring tile of the map whose class, for the player's elevation at
  that moment, is open ground, tall grass or an exit mat (``X``), unless a wall runs along that
  side (``FieldGrid.closed_between``) or someone stands there (``DoesObjectCollideWithObjectAt``:
  an active object's current *or* previous tile, on a compatible level). A step never leaves
  the map, so it never crosses into a connected map.
- A ledge is jumped only in its direction and lands two tiles on (``ShouldJumpLedge`` comes
  before every other collision rule, walls included). A landing tile with someone on it is
  avoided.
- The elevation after a step is the new tile's, unless that is 15, which keeps the old one
  (``ObjectEventUpdateElevation`` once the player stands still). So stairs between levels
  work out.
- In a dark place (WP7.62) the caller sets ``Terrain.seen`` to the tiles seen so far: every other tile of
  the map is blocked, so a walk goes only over ground the player has seen, and its step count and "no
  way" answer say nothing of what the dark hid (``NoWay.dark``). ``Executor._walk`` refuses a target not
  seen at all before planning.
- Warps are never walked into on the way: no door (entered by walking up into it), no stairs
  or cave mouth (stepped onto), and on an exit mat or side stairs no press in its direction.
- A step up or down that ends facing a sign walking into it reads (``Terrain.walk_in_sign``)
  opens it: the game runs ``TrySetUpWalkIntoSignpostScript`` on the tile ahead when a step ends
  (``checkStandardWildEncounter``, src/field_control_avatar.c) with no direction or the facing
  one held, and the walk stops at the sign's text (WP7.11: T2150 stopped at (39,58) above the
  sign at (39,59), heading left past it). Such a step costs nothing in length; it only loses a
  tie, so a walk never gets longer to avoid a sign and a walk to the sign itself still reads it.

What the target means (``target_kind``), judged by the target tile's class for a player on
its own level:

- open ground or grass with nobody on it: ``arrive``, stand on it;
- a door, stairs, a cave mouth or an exit mat: ``warp``, go through it (walk up into the
  door, step onto the stairs, stand on the mat and press its direction);
- anything else (a person or object standing there, a sign, a counter, a wall, water, a
  ledge): ``beside``, the nearest reachable tile next to it, turned toward it. When a counter
  lies between, the tile across it counts too (``across``; how a clerk is talked to), only
  when someone stands on the target. A tile from which pressing toward the target would use
  the exit mat or side stairs the player stands on is not a place to stand beside it (the turn
  at the end would leave); the tile from which pressing toward a ledge target would jump it is
  one, with no turn at the end (``Route.face`` None). A way to stand beside a target never jumps a
  ledge when one without a jump exists (``plan``; WP7.34).

The nearest goal by the walk's length wins; ties go to the first found, in the fixed order of
directions (up, down, left, right), so a plan is deterministic. A target outside the map is
``off_map``; with no walk to any goal the result is None.

For ``walk_around`` (WP7.10): ``straight_run`` says where a run of presses would end with nothing in
the way, and ``plan_around`` plans like ``plan`` but jumps a ledge only from the tiles a straight run
would have jumped from. ``why_no_way`` says why ``plan`` found nothing: people in the way, a target
that cannot be stood on (with the nearest tile that can be reached), or a target closed off.

Ways that avoid what is not on the screen (WP7.20)
-------------------------------------------------

``plan`` knows the people only through ``gObjectEvents``, which holds just the objects near the
screen. ``read_unloaded`` reads the others from the map's object templates in the save block
(``gSaveBlock1Ptr->objectEventTemplates``, the copy the game spawns from and scripts move with
``setobjectxyperm``; ``gMapHeader.events->objectEventCount`` of them): each template that is not
hidden (``flagId`` 0 or clear) and has no loaded object (same local id and map) is a ``Body`` at
its template tile, kept apart in ``Terrain.soft``. Template tiles are map tiles, as the tile map's
(the game adds ``MAP_OFFSET`` when it spawns one; checked against live positions in Pallet Town,
Oak's lab and Viridian City). A wandering person may have walked off, so they are a guess:
``plan_avoiding`` tries, in order, a way that avoids the soft bodies and the given stop tiles (the
exploration memory's scripted stops: ``explore.py``, "Stops that hold"), one that avoids the soft
bodies only, one that avoids the stops only, then the plain ``plan``; the first found is the way.
Neither kind is avoided on the target tile itself, so what a target means (``target_kind``) never
changes. With nothing to avoid off the way, the way is the plain plan's: an obstacle added off the
chosen walk changes neither its length nor the order the search meets its tiles in.
``crossed`` names the stop a way steps on, for the executor to say so. Each such body also says
whether its movement type ever takes it off its tile (``Body.still``, ``MOVING_TYPES``, WP7.38); the
walks do not use that, the exploration memory's readings close the tiles of the still ones.

Spinning floors (WP7.60)
-----------------------

The Rocket Hideout's and the Viridian Gym's arrow tiles (``MB_SPIN_RIGHT`` / ``_LEFT`` / ``_UP`` / ``_DOWN``,
``Terrain.spin``) and stop tiles (``MB_STOP_SPINNING``), by the game's rule in src/field_player_avatar.c: a step
onto an arrow ends with the player's ``PLAYER_AVATAR_FLAG_CONTROLLABLE`` clear, so ``TryDoMetatileBehaviorForcedMovement``
pushes them on the way the arrow points (``ForcedMovement_Spin*``); while ``PLAYER_AVATAR_FLAG_FORCED`` holds,
``TryUpdatePlayerSpinDirection`` pushes again at every tile, turned by every arrow reached and kept on plain
ground, until a stop tile, or until ``DoForcedMovement`` meets a tile ``CheckForPlayerAvatarCollision`` refuses (a
wall, a level that does not match, a wall along a side, someone standing there), which clears the flag and
leaves the player where they are, also on an arrow. ``slide`` follows that; a slide over a warp, an exit mat or
side stairs, one that would jump a ledge, leave the map or never end is not followed (None: no such step). For
the planner a press onto an arrow is one step (``Step.kind`` ``slide``, ``Step.via`` the tiles gone over) that
ends where the slide ends; ``_steps_out`` gives the same edge (``SlidePath``) for ``distances`` and the parts of a
place, so a slide is a one-way edge everywhere. An arrow is never a tile to stand on as a walk's target
(``target_kind`` ``beside``, with no turn at the end: the turn would step onto it). Checked in the emulator on
Rocket Hideout B3F by pressing every way from every tile a walk can rest on (``tests/test_wp760.py``). Not
followed: a trainer's sight or a coord event on a plain tile mid-slide (the executor's stop events say what
happened), the Viridian Gym (same tiles, not driven).

Sliding ice (WP7.78)
--------------------

``MB_ICE`` (``Terrain.ice`` ``tilemap.ICE``; Icefall Cave's back and basement) by ``ForcedMovement_Slip``: a player who
steps onto it is walked on the way they were going, tile after tile, until the first tile that is no such ice or until
the next one cannot be entered; stopped so, they stand on the ice free to press again. So a press onto it is one step
(``Step.kind`` ``slide``) as onto a spinning arrow, the same in ``plan``, ``distances`` and a place's parts
(``_steps_out``); a slide of one tile is a plain step. Such a tile can be a walk's target only where a slide ends on it;
else the walk stands beside it (``_goals``, ``passed``). ``MB_THIN_ICE`` is plain ground that cracks under the first
step and ``MB_CRACKED_ICE`` breaks under the next (src/field_tasks.c ``IcefallCaveIcePerStepCallback``): the player's own
walks (``Terrain.cracks``) may end on cracked ice and never go over it.

Surfing plans over water (the grid classifies it open while the player surfs) and a press is one tile on
the water and on the bicycle (WP7.61). A step onto land ends surfing, so a plan does not go on over water past a
sandbar (WP7.64: the level of the plan's state says which, 1 on the water, 3 on land). ``surf_route`` asks whether
a way exists if Surf were used again at a shore (``with_surf``), for the walk that stops there and says how. Not modelled: pushing Strength boulders (they are bodies), currents
and sliding floors (``MB_SLIDE_*``), and moving people beyond where they stand when the plan is made (the executor plans
again when one gets in the way).

A surfer's step onto land (level 3, ``CanStopSurfing``) is refused when anyone on level 0 or 3 stands there
(``GetObjectEventIdByPosition(x, y, 3)``): the levels do not match, so ``DoesObjectCollideWithObjectAt`` is never
asked, and the one on the shore does not count as "on another level" (``Terrain.step_blocked_by_body``; WP7.69: on
Route 21 a fisherman on the sandbar (11,8) blocked DOWN, and the way around planned DDD through his tile five times
and took no step). A waterfall (``MB_WATERFALL``) pushes a surfer who moves onto it back down
(``ForcedMovement_PushedSouthByCurrent``), so the player's own terrain (``read_terrain``, ``Terrain.waterfalls``)
has no walk up or across one (WP7.69: Cape Brink (11,25), a way around of 0 of 5 steps) and, since WP7.78, one press
DOWN from above to the foot of it (``Terrain.falls``, followed by ``slide``). When the only way goes up one,
``through`` names it. The parts of a place (``parts.py``) keep it open.

Cycling Road slopes (WP7.63)
----------------------------

Route 17's ``MB_CYCLING_ROAD_PULL_DOWN`` tiles (``Terrain.slope``), on the bicycle only (``Terrain.biking``; on foot
they are plain ground), by src/bike.c: on such a tile ``BikeInputHandler_Normal`` / ``_Slope`` turn no key, or DOWN,
into ``BikeTransition_Downhill`` (south a tile every 5 frames until a tile that is not a slope is entered, a ledge
below is jumped, or the next tile refuses the bike: then it stays, "parked"), and UP, LEFT or RIGHT into
``BikeTransition_Uphill`` (a walk-speed step that way, 16 frames a tile, measured) for as long as the key is held.
B held with no direction stops the bike; the harness never holds B. So the bike rests only on level ground or on a
parked slope tile, and a held direction is let go only there or into a roll. ``roll_from`` and ``climb_from``
follow those rules over the map, and ``slope_press`` says what one press does: UP is held until the bike reaches
level ground (released as that step begins) or can climb no further, LEFT or RIGHT one tile, DOWN rolls; the
press ends with the pad held (``SlopeMove.reached``, when the next press of a run follows without letting go:
the executor's "Riding the slope") or let go, and then the bike rolls to ``SlopeMove.end``. For the planner a
state with the pad held is its level plus ``HELD``: never a goal, never in what ``distances`` returns; each slope
press gives a step that keeps it held (``Step.kind`` ``hold``) and one that lets go (``ride``, ``via`` every tile
gone over), so a walk up the road is a run of held presses ending where the bike can stop. A ride over a warp, a
sideways ledge or off the map is not followed. Checked in the emulator on Route 17 (``tests/test_wp763.py``).
"""
from __future__ import annotations

import copy
import heapq
import itertools
import math
import struct
from dataclasses import dataclass, field

from harness.gen3.tilemap import (
    BLOCKED, CONNECTION_EAST, CONNECTION_NORTH, CONNECTION_SOUTH, CONNECTION_WEST, COUNTER, CRACKED_ICE, DIRECTIONS, DOOR, GRASS, ICE,
    LEDGE, MAP_OFFSET, OBJ_CURRENT, OBJ_ELEVATION,
    AVATAR_OBJECT_ID, OBJ_FLAGS0, OBJ_FLAGS2, OBJ_GRAPHICS_ID, OBJ_LOCAL_ID, OBJ_MAP_GROUP, OBJ_MAP_NUM, OBJ_PREVIOUS, OBJECT_EVENT_SIZE, OBJECT_EVENTS_COUNT, OPEN, PRESS_WARP,
    SB1_POS, SIDE, SIGN, SPIN_STOP, STEP_WARP, WATER, VIEW_DOWN, VIEW_LEFT, VIEW_RIGHT, VIEW_UP, FieldGrid, sign_events,
    sign_sides,
)

MAX_WALK_STEPS = 64
"""Presses one walk may make; a longer way is walked this far and then stops, and says so."""
MAX_REPLANS = 4
"""Times a walk plans again after a step that did not go as planned (someone moved into the
way) before it gives up."""

ORDER = ("up", "down", "left", "right")
OPPOSITE = {"up": "down", "down": "up", "left": "right", "right": "left"}
_STAND = frozenset({OPEN, GRASS, PRESS_WARP})          # classes a step may end on
_ARRIVE = frozenset({OPEN, GRASS})
_WARPS = frozenset({DOOR, STEP_WARP, PRESS_WARP})
_LEDGE_DIR = {v: k for k, v in LEDGE.items()}
_CONNECTION_BITS = {"up": CONNECTION_NORTH, "down": CONNECTION_SOUTH, "left": CONNECTION_WEST, "right": CONNECTION_EAST}

# struct MapLayout (include/global.fieldmap.h): s32 width at 0x00, s32 height at 0x04
LAYOUT_SIZE = 0x00
HEADER_LAYOUT = 0x00             # struct MapHeader: const struct MapLayout *mapLayout
HEADER_EVENTS = 0x04             # struct MapHeader: const struct MapEvents *events
EVENTS_OBJECT_COUNT = 0x00       # struct MapEvents: u8 objectEventCount
SB1_LOCATION = 0x04              # struct SaveBlock1: struct WarpData location (s8 mapGroup, s8 mapNum)
SB1_OBJECT_EVENT_TEMPLATES = 0x08E0   # struct SaveBlock1: struct ObjectEventTemplate objectEventTemplates[64]
OBJECT_EVENT_TEMPLATES_COUNT = 64     # include/constants/global.h
# struct ObjectEventTemplate (include/global.fieldmap.h), 0x18 bytes
TEMPLATE_SIZE = 0x18
TEMPLATE_LOCAL_ID = 0x00         # u8 localId
TEMPLATE_GRAPHICS_ID = 0x01      # u8 graphicsId
TEMPLATE_X = 0x04                # s16 x (map tiles)
TEMPLATE_Y = 0x06                # s16 y
TEMPLATE_KIND = 0x02             # u8 kind: OBJ_KIND_NORMAL 0 (objUnion.normal), OBJ_KIND_CLONE 1
TEMPLATE_ELEVATION = 0x08        # objUnion.normal.elevation (u8)
TEMPLATE_MOVEMENT_TYPE = 0x09    # objUnion.normal.movementType (u8)
TEMPLATE_FLAG = 0x14             # u16 flagId: set means hidden (TrySpawnObjectEvents: !FlagGet(flagId))
#: OBJ_EVENT_GFX_CUT_TREE, OBJ_EVENT_GFX_ROCK_SMASH_ROCK, OBJ_EVENT_GFX_PUSHABLE_BOULDER
#: (include/constants/event_objects.h): objects that never walk away (WP2.17, ``Body.fixed``)
FIXED_GFX = frozenset({95, 96, 97})
BOULDER_GFX = 97                 # OBJ_EVENT_GFX_PUSHABLE_BOULDER
PUSH_DEPTH = 4
"""``push_clears`` tries at most this many Strength pushes in a row (WP7.73)."""
#: The movement types that take an object off its tile (include/constants/event_object_movement.h):
#: MOVEMENT_TYPE_WANDER_AROUND to _WANDER_RIGHT_AND_LEFT (0x02..0x06), _WALK_UP_AND_DOWN to
#: _WALK_SEQUENCE_RIGHT_DOWN_LEFT_UP (0x19..0x34), _COPY_PLAYER* (0x35..0x38, 0x3B..0x3E) and
#: _WANDER_AROUND_SLOWER (0x50). Every other type turns, looks or walks in place (``Body.still``).
MOVING_TYPES = frozenset(range(0x02, 0x07)) | frozenset(range(0x19, 0x39)) | frozenset(range(0x3B, 0x3F)) | {0x50}


@dataclass(frozen=True)
class Body:
    """Someone on the map who blocks a step: an active object event other than the player."""
    current: tuple[int, int]
    previous: tuple[int, int]
    elevation: int
    slot: int = field(default=-1, compare=False)
    """Index in ``gObjectEvents`` (``read_bodies``; -1 for bodies made up by a caller): a walk to
    someone finds them again by it after they moved (WP2.17)."""
    fixed: bool = field(default=False, compare=False)
    """An object of ``Terrain.soft`` that never walks away (a Cut tree, a Rock Smash rock, a boulder,
    ``FIXED_GFX``) at a template tile off the screen: ``plan_avoiding`` keeps off it in every try, even
    the plain one (WP2.17: on Route 2 three walks went 16 to 32 steps the way past the tree at (15,69)
    before it came on screen, and then ended "no way on was found")."""
    still: bool = field(default=False, compare=False)
    """An object of ``Terrain.soft`` at a template tile off the screen whose movement type never takes it
    off that tile (not one of ``MOVING_TYPES``): the game spawns it there again when it comes near the
    screen (one on the screen that is not loaded has been cut or smashed, as for ``fixed``). The planner's
    walks leave it soft; the exploration memory's readings close its tile (``explore.WayReader``,
    WP7.38)."""
    gfx: int = field(default=-1, compare=False)
    """The template's ``graphicsId`` for an object of ``Terrain.soft`` (``read_unloaded``), -1 otherwise: what an
    object off the screen is, for "a small tree is on (16,62)" (WP7.66). Since WP7.73 also the loaded object's
    ``graphicsId`` (``read_bodies``, ``tilemap._fixed_bodies``), so a boulder is known as one (``BOULDER_GFX``)."""


def body_of(bodies, slot: int) -> Body | None:
    """The body read from object slot ``slot``, or None (gone, or ``slot`` is -1)."""
    if slot < 0:
        return None
    return next((b for b in bodies if b.slot == slot), None)


class Terrain:
    """The whole current map for the planner. The ROM-backed one is ``GridTerrain``; tests
    build their own from text. Subclasses supply ``width``, ``height``, ``bodies`` and the
    three tile methods."""

    width: int
    height: int
    bodies: tuple[Body, ...] = ()
    soft: tuple[Body, ...] = ()
    """People the plan should rather not walk through but may (``plan_avoiding``): the objects of
    the map not loaded now, at their template tiles (``read_unloaded``). ``plan`` ignores them."""
    seen: frozenset | None = None
    """While the place is dark (WP7.62): the tiles of the map seen so far (``Explorer.dark_seen``); every other
    tile of the map is blocked for the planner, so a walk, its step count and its "no way" answers go only over
    ground the player has seen. None: the whole map (lit places)."""

    def tile(self, x: int, y: int, elevation: int) -> tuple[str, str | None]:
        """(class, direction to press on an ``X`` tile or None) for a player on ``elevation``."""
        raise NotImplementedError

    def elevation(self, x: int, y: int) -> int:
        raise NotImplementedError

    def closed(self, a: tuple[int, int], direction: str) -> bool:
        """A wall along the side of ``a`` that a step in ``direction`` crosses."""
        raise NotImplementedError

    def walk_in_sign(self, tile: tuple[int, int], side: str, level: int) -> bool:
        """``tile`` is a sign that a player standing on its ``side`` (``below``, ``above``), facing
        it with no other direction held, reads by walking into it (``tilemap.sign_sides``);
        ``level`` is the level the game reads the tile ahead at (``tilemap.read_level``). False
        by default (a made-up map has no signs that open)."""
        return False

    def spin(self, x: int, y: int) -> str | None:
        """The way a spinning arrow on (x, y) pushes (``up``, ``down``, ``left``, ``right``), ``SPIN_STOP``
        on a stop tile, None elsewhere (see "Spinning floors"). None by default."""
        return None

    def ice(self, x: int, y: int) -> str | None:
        """What ice (x, y) is (``tilemap.ICE``: sliding ice, ``THIN_ICE``, ``CRACKED_ICE``) or None (see "Sliding
        ice"). None by default."""
        return None

    def falls(self, x: int, y: int) -> bool:
        """(x, y) is a waterfall the player swims onto: its current carries them down to the first tile below that is
        none (WP7.78), so it is gone down and never up. False by default."""
        return False

    cracks: bool = False
    """Cracked ice breaks under the next step and drops the player to the floor below (the player's own terrain,
    ``read_terrain``; not a place's parts): a walk may end on such a tile and never goes on over it (WP7.78)."""

    def breaks(self, x: int, y: int) -> bool:
        return self.cracks and self.ice(x, y) == CRACKED_ICE

    biking: bool = False
    """The player rides the bicycle (``read_terrain``): only then are Cycling Road slopes followed (WP7.63)."""

    def slope(self, x: int, y: int) -> bool:
        """(x, y) is a Cycling Road slope (see "Cycling Road slopes"). False by default."""
        return False

    def connects(self, side: str) -> bool:
        """Another map connects past the map's ``side`` (``up``, ``down``, ``left``, ``right``), so a ride over
        that edge goes on into it (taken to be open ground there). True by default."""
        return True

    def crosses(self, tile: tuple[int, int], side: str, elevation: int) -> bool:
        """A player on ``elevation`` standing on the edge tile ``tile`` can step over the map's ``side`` into the map
        connected there, moving as they do now: on foot onto ground, surfing also onto water (WP7.84). True by
        default (a made-up map, the parts of a place: the edge's other side is not known)."""
        return True

    # -- shared --------------------------------------------------------------------

    def inside(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def blocked_by_body(self, x: int, y: int, elevation: int) -> bool:
        """``DoesObjectCollideWithObjectAt`` for a player on ``elevation``."""
        for b in self.bodies:
            if (x, y) in (b.current, b.previous) and (elevation == 0 or b.elevation == 0 or b.elevation == elevation):
                return True
        return False

    surfing: bool = False
    """The player surfs (``GridTerrain`` from the grid): a step onto land is a landing (``lands``)."""

    def lands(self, x: int, y: int, elevation: int) -> bool:
        """A step onto (x, y) by a player on ``elevation`` gets out of the water (``CanStopSurfing``): the player
        surfs on a level other than 0 and 3 and the tile is on level 3."""
        return self.surfing and elevation not in (0, 3) and self.elevation(x, y) == 3

    def step_blocked_by_body(self, x: int, y: int, elevation: int) -> bool:
        """Someone keeps a player on ``elevation`` from stepping onto (x, y): ``blocked_by_body``, and for a landing
        (``lands``) anyone on level 0 or 3 standing there (``GetObjectEventIdByPosition(x, y, 3)``; also on the tile a
        person is stepping off, as ``blocked_by_body`` counts it). WP7.69."""
        if self.lands(x, y, elevation):
            return any((x, y) in (b.current, b.previous) and b.elevation in (0, 3) for b in self.bodies)
        return self.blocked_by_body(x, y, elevation)

    def body_at(self, x: int, y: int) -> bool:
        """Someone stands on (x, y) now (their current tile)."""
        return any(b.current == (x, y) for b in self.bodies)


class GridTerrain(Terrain):
    """The current map read from the game (``read_terrain``)."""

    def __init__(self, grid: FieldGrid, width: int, height: int, bodies: tuple[Body, ...],
                 bgs: dict | None = None):
        self.grid = grid
        self.bgs = bgs or {}
        """``tilemap.sign_events`` of the map: the bg events a sign is read through."""
        self.width, self.height = width, height
        self.bodies = bodies
        self.map_id = (grid.group, grid.number)
        self.player = grid.player
        self.player_elevation = grid.player_elevation
        self.facing = grid.facing
        self.surfing = grid.surfing
        self.waterfalls: frozenset[int] = frozenset()
        """Behaviours closed for the player's walks (``read_terrain``: ``MB_WATERFALL``, WP7.69); empty for the parts
        of a place."""
        self.wide: FieldGrid | None = None
        """The grid with one tile more on every side (``read_terrain``, WP7.84): past an edge the game holds the
        connected map's first rows there, which its collision check reads for the step across."""
        self._cache: dict[tuple[int, int, int], tuple[str, str | None]] = {}
        self._spins: dict[tuple[int, int], str | None] = {}
        self._ice: dict[tuple[int, int], str | None] = {}
        self._slopes: dict[tuple[int, int], bool] = {}

    def tile(self, x: int, y: int, elevation: int) -> tuple[str, str | None]:
        key = (x, y, elevation)
        hit = self._cache.get(key)
        if hit is None:
            if self.seen is not None and (x, y) not in self.seen and self.inside(x, y):
                hit = self._cache[key] = (BLOCKED, None)       # not seen in the dark (WP7.62)
                return hit
            cls, press, _ = self.grid.classify(x, y, elevation)
            hit = self._cache[key] = (cls, press)
        return hit

    def elevation(self, x: int, y: int) -> int:
        return self.grid.elevation(x, y)

    def closed(self, a: tuple[int, int], direction: str) -> bool:
        return self.grid.closed_between(a, direction)

    def walk_in_sign(self, tile: tuple[int, int], side: str, level: int) -> bool:
        if not self.inside(*tile) or self.tile(tile[0], tile[1], level)[0] != SIGN:
            return False
        walk, _ = sign_sides(self.grid.mb, self.grid.behavior(*tile), self.bgs, tile, level)
        return side in walk

    def spin(self, x: int, y: int) -> str | None:
        key = (x, y)
        if key not in self._spins:
            self._spins[key] = self.grid.spin(x, y) if self.inside(x, y) and \
                (self.seen is None or key in self.seen) else None
        return self._spins[key]

    def ice(self, x: int, y: int) -> str | None:
        key = (x, y)
        if key not in self._ice:
            self._ice[key] = self.grid.ice(x, y) if self.inside(x, y) and \
                (self.seen is None or key in self.seen) else None
        return self._ice[key]

    def falls(self, x: int, y: int) -> bool:
        return bool(self.waterfalls) and self.grid.surfing and self.inside(x, y) and \
            (self.seen is None or (x, y) in self.seen) and self.grid.behavior(x, y) in self.waterfalls

    def slope(self, x: int, y: int) -> bool:
        key = (x, y)
        hit = self._slopes.get(key)
        if hit is None:
            hit = self._slopes[key] = self.inside(x, y) and self.grid.behavior(x, y) in self.grid.mb.pull_down
        return hit

    def connects(self, side: str) -> bool:
        return bool(self.grid.connections & _CONNECTION_BITS[side])

    def crosses(self, tile: tuple[int, int], side: str, elevation: int) -> bool:
        if self.wide is None:
            return True
        dx, dy = DIRECTIONS[side]
        past = (tile[0] + dx, tile[1] + dy)
        return self.wide.classify(*past, elevation)[0] in _STAND and not self.wide.closed_between(tile, side)


def read_bodies(bridge, profile) -> tuple[tuple[Body, ...], int]:
    """Every active object event but the player, as ``Body`` (current and previous tile,
    level), and the player's own level. Read from ``gObjectEvents`` and ``gPlayerAvatar``;
    never steps the emulator."""
    raw = bridge.read_range(profile.symbol("gObjectEvents"), OBJECT_EVENT_SIZE * OBJECT_EVENTS_COUNT)
    me = bridge.read8(profile.symbol("gPlayerAvatar") + AVATAR_OBJECT_ID)
    out = []
    for k in range(OBJECT_EVENTS_COUNT):
        base = k * OBJECT_EVENT_SIZE
        if not raw[base + OBJ_FLAGS0] & 1 or raw[base + OBJ_FLAGS2] & 1 or k == me:   # inactive, or the player
            continue
        cx, cy = struct.unpack_from("<hh", raw, base + OBJ_CURRENT)
        px, py = struct.unpack_from("<hh", raw, base + OBJ_PREVIOUS)
        out.append(Body((cx - MAP_OFFSET, cy - MAP_OFFSET), (px - MAP_OFFSET, py - MAP_OFFSET),
                        raw[base + OBJ_ELEVATION] & 0x0F, k, gfx=raw[base + OBJ_GRAPHICS_ID]))
    return tuple(out), raw[me * OBJECT_EVENT_SIZE + OBJ_ELEVATION] & 0x0F


def read_unloaded(bridge, profile) -> tuple[Body, ...]:
    """The current map's objects that are not loaded now, as ``Body`` at their template tile and
    level (see "Ways that avoid what is not on the screen"): every template of the save block's
    copy (``objectEventTemplates``, the first ``gMapHeader.events->objectEventCount``) whose flag
    is 0 or clear and that no active object event of this map has the local id of. Read through
    ``gSaveBlock1Ptr`` on every call; never steps the emulator."""
    from harness.gen3.reader import Reader          # kept here: the planner itself needs no save data

    sb1 = bridge.read32(profile.symbol("gSaveBlock1Ptr"))
    group, num = struct.unpack("<bb", bridge.read_range(sb1 + SB1_LOCATION, 2))
    px, py = struct.unpack("<hh", bridge.read_range(sb1 + SB1_POS, 4))
    events = bridge.read32(profile.symbol("gMapHeader") + HEADER_EVENTS)
    count = min(bridge.read8(events + EVENTS_OBJECT_COUNT), OBJECT_EVENT_TEMPLATES_COUNT) if events else 0
    if not count:
        return ()
    objects = bridge.read_range(profile.symbol("gObjectEvents"), OBJECT_EVENT_SIZE * OBJECT_EVENTS_COUNT)
    loaded = set()
    for k in range(OBJECT_EVENTS_COUNT):
        base = k * OBJECT_EVENT_SIZE
        if objects[base + OBJ_FLAGS0] & 1 and not objects[base + OBJ_FLAGS2] & 1 \
                and (objects[base + OBJ_MAP_GROUP], objects[base + OBJ_MAP_NUM]) == (group & 0xFF, num & 0xFF):
            loaded.add(objects[base + OBJ_LOCAL_ID])
    raw = bridge.read_range(sb1 + SB1_OBJECT_EVENT_TEMPLATES, count * TEMPLATE_SIZE)
    flags = None
    out = []
    for i in range(count):
        base = i * TEMPLATE_SIZE
        if raw[base + TEMPLATE_LOCAL_ID] in loaded:
            continue
        flag = struct.unpack_from("<H", raw, base + TEMPLATE_FLAG)[0]
        if flag:
            flags = flags or Reader(bridge, profile)
            try:
                if flags.flag(flag):
                    continue                   # hidden: the game does not spawn it
            except ValueError:
                pass
        x, y = struct.unpack_from("<hh", raw, base + TEMPLATE_X)
        # Off the screen only: a tree on screen that is not loaded has been cut.
        off = not (-VIEW_LEFT <= x - px <= VIEW_RIGHT and -VIEW_UP <= y - py <= VIEW_DOWN)
        fixed = raw[base + TEMPLATE_GRAPHICS_ID] in FIXED_GFX and off
        still = off and raw[base + TEMPLATE_KIND] == 0 and raw[base + TEMPLATE_MOVEMENT_TYPE] not in MOVING_TYPES
        out.append(Body((x, y), (x, y), raw[base + TEMPLATE_ELEVATION] & 0x0F, fixed=fixed, still=still,
                        gfx=raw[base + TEMPLATE_GRAPHICS_ID]))
    return tuple(out)


def map_dimensions(bridge, profile) -> tuple[int, int]:
    """Width and height of the current map (``gMapHeader.mapLayout``)."""
    layout = bridge.read32(profile.symbol("gMapHeader") + HEADER_LAYOUT)
    return struct.unpack("<ii", bridge.read_range(layout + LAYOUT_SIZE, 8))


def read_terrain(bridge, profile) -> GridTerrain:
    """The whole current map as the planner needs it. About 1 ms; never steps the emulator."""
    width, height = map_dimensions(bridge, profile)
    wide = FieldGrid(bridge, profile, -1, -1, width + 2, height + 2)
    grid = copy.copy(wide)                             # the map itself; ``wide`` also the tiles past its edges
    grid.left, grid.top, grid.width, grid.height = 0, 0, width, height
    grid.blocks = [row[1:-1] for row in wide.blocks[1:-1]]
    terrain = GridTerrain(grid, width, height, read_bodies(bridge, profile)[0],
                          sign_events(bridge, profile.symbol("gMapHeader")))
    terrain.biking = grid.biking        # the player's walks follow the slopes (WP7.63); a map's parts do not
    terrain.waterfalls = waterfall_behaviors(profile)
    terrain.cracks = True
    terrain.wide = wide
    return terrain


def waterfall_behaviors(profile) -> frozenset[int]:
    """``MB_WATERFALL`` for the profile (src/metatile_behavior.c), or nothing for a profile without field tables."""
    try:
        from harness.gen3.tilemap import _field_tables
        return frozenset({_field_tables(profile).METATILE_BEHAVIORS["MB_WATERFALL"]})
    except Exception:  # noqa: BLE001 - a made-up profile (tests): nothing closed
        return frozenset()


# --- Planning ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class Step:
    """One press of a walk: the direction and the tile the player should then stand on (for
    the last press of a ``warp`` walk, the tile pressed into)."""
    direction: str
    to: tuple[int, int]
    kind: str          # "move", "jump", "warp", "slide", or on a Cycling Road slope "hold" and "ride" (WP7.63)
    elevation: int     # the player's level expected after it (unchanged for a warp)
    via: tuple[tuple[int, int], ...] = ()
    """``slide``: every tile the slide went over, from the spinning arrow stepped onto to ``to`` (WP7.60). ``hold``
    and ``ride``: every tile the press (and for ``ride`` the roll after it) went over (WP7.63)."""


# --- Spinning floors (WP7.60) -----------------------------------------------------------------

MAX_SLIDE = 512
"""Tiles one slide may go over before it is taken for a loop (the game would spin the player forever)."""


@dataclass(frozen=True)
class Slide:
    """Where a step onto a spinning arrow takes the player (``slide``)."""
    start: tuple[int, int]
    """The spinning arrow stepped onto."""
    end: tuple[int, int]
    elevation: int
    tiles: tuple[tuple[int, int], ...]
    """Every tile the player stood on or passed over, ``start`` first and ``end`` last."""
    direction: str
    """The way the player was going when it ended."""
    stopped_by: str
    """``stop`` (a stop tile), ``blocked`` (a wall or anything else the next tile is), ``someone`` or ``floor``
    (the first tile past sliding ice, WP7.78)."""


def slide(terrain: Terrain, tile: tuple[int, int], elevation: int, going: str | None = None, *, people: bool = True,
          closed: frozenset[tuple[int, int]] | set = frozenset()) -> Slide | None:
    """Where a player who has just stepped onto the spinning arrow ``tile`` (on ``elevation``, the level
    after that step) comes to rest, by the game's rules (src/field_player_avatar.c, see "Spinning floors"
    in the module docstring): pushed one tile at a time the way the last arrow passed points, turned by
    every arrow, until a stop tile or until the next tile cannot be entered (``CheckForPlayerAvatarCollision``:
    a wall, a level that does not match, a wall along a side, someone standing there when ``people``, a
    tile of ``closed``). None for what the planner does not follow: a slide that would go over a warp, an
    exit mat or side stairs, jump a ledge, leave the map, or never end. ``tile`` must be a spinning arrow, or
    sliding ice stepped onto ``going`` that way (WP7.78, "Sliding ice"): then the push stays the same until the
    first tile that is no such ice."""
    d = terrain.spin(*tile)
    icy = d not in DIRECTIONS and going in DIRECTIONS and terrain.ice(*tile) == ICE
    fall = terrain.falls(*tile)
    if icy or fall:
        d = "down" if fall else going
    if d not in DIRECTIONS:
        return None
    x, y = tile
    e = elevation
    tiles = [tile]
    seen = {(tile, d)}
    while len(tiles) <= MAX_SLIDE:
        here_cls, here_press = terrain.tile(x, y, e)
        if here_cls == PRESS_WARP:
            return None                      # COLLISION_DIRECTIONAL_STAIR_WARP and the arrow warps: not followed
        dx, dy = DIRECTIONS[d]
        n = (x + dx, y + dy)
        if not terrain.inside(*n):
            return None
        cls = terrain.tile(n[0], n[1], e)[0]
        if cls in _LEDGE_DIR and _LEDGE_DIR[cls] == d:
            return None                      # ShouldJumpLedge: the slide jumps it (not on any spinning floor, nor on ice)
        stop = None
        if terrain.closed((x, y), d) or cls in _LEDGE_DIR or cls not in (OPEN, GRASS, DOOR, STEP_WARP, PRESS_WARP) \
                or n in closed:
            stop = "blocked"
        elif people and terrain.blocked_by_body(n[0], n[1], e):
            if any(b.slot == STOP_SLOT and n in (b.current, b.previous) for b in terrain.bodies):
                return None                  # a stop kept off (plan_avoiding): the slide would go over it
            stop = "someone"
        if stop is not None:
            return Slide(tile, (x, y), e, tuple(tiles), d, stop)
        if cls in (DOOR, STEP_WARP, PRESS_WARP):
            return None                      # the step onto it would warp, or press into it: not followed
        x, y = n
        e = next_elevation(terrain, n, e)
        tiles.append(n)
        if icy or fall:
            if not terrain.falls(x, y) if fall else terrain.ice(x, y) != ICE:
                return Slide(tile, n, e, tuple(tiles), d, "floor")
            continue
        k = terrain.spin(x, y)
        if k == SPIN_STOP:
            return Slide(tile, n, e, tuple(tiles), d, "stop")
        if k in DIRECTIONS:
            d = k
        if (n, d) in seen:
            return None
        seen.add((n, d))
    return None


# --- Cycling Road slopes (WP7.63) ---------------------------------------------------------------

HELD = 0x40
"""Added to a planner state's level while the pad is held down on a slope (see "Cycling Road slopes"): such a state
is never a place to stand, a goal or a result of ``distances``."""
MAX_RIDE = 512
"""Tiles one climb or roll may go over before it is given up as not followed."""


def _free_for_bike(terrain: Terrain, here: tuple[int, int], d: str, e: int, people: bool) -> str:
    """How the tile ``d`` of ``here`` takes a bicycle step (``GetBikeCollision``, as the planner judges a step):
    ``open`` (open ground or grass, nobody there), ``ledge`` (a ledge that way: jumped), ``warp`` (a door, stairs or
    a cave mouth that the step would go through), ``stop`` (a stop kept off, ``STOP_SLOT``), ``edge`` (off the map)
    or ``blocked``."""
    dx, dy = DIRECTIONS[d]
    n = (here[0] + dx, here[1] + dy)
    if not terrain.inside(*n):
        return "edge" if terrain.connects(d) else "blocked"
    cls = terrain.tile(n[0], n[1], e)[0]
    if cls in _LEDGE_DIR:
        return "ledge" if _LEDGE_DIR[cls] == d else "blocked"
    if terrain.closed(here, d):
        return "blocked"
    if cls in (DOOR, STEP_WARP):
        return "warp" if (cls == STEP_WARP or d == "up") and not (people and terrain.blocked_by_body(*n, e)) \
            else "blocked"
    if cls not in _STAND:
        return "blocked"
    if people:
        for b in terrain.bodies:
            if n not in (b.current, b.previous) or not (e == 0 or b.elevation == 0 or b.elevation == e):
                continue
            # someone loaded, or an object off the screen that never leaves its tile, stops the bike; a wanderer off
            # the screen (``plan_avoiding``'s guess at its template tile) may or may not be there, so a ride over its
            # tile is not followed, as one over a stop kept off: the tries that keep off them take other ways
            if b.slot == STOP_SLOT or not (b.slot != -1 or b.fixed or b.still):
                return "stop"
            return "blocked"
    return "open"


def roll_from(terrain: Terrain, tile: tuple[int, int], elevation: int, *, people: bool = True
              ) -> tuple[tuple[int, int], int, tuple[tuple[int, int], ...]] | None:
    """Where a bicycle let go on ``tile`` comes to rest (``BikeTransition_Downhill``): south while it stands on a
    slope, over a ledge below, onto the first tile that is not a slope; it stays (parked) on a slope tile whose
    tile below refuses it. (end, level, every tile from ``tile`` to the end); ``tile`` itself when it is not a
    slope. None for a roll the planner does not follow (into a warp, off the map, past ``MAX_RIDE``)."""
    return _ride_cached(terrain, "roll", tile, elevation, people, _roll)


def _ride_cached(terrain: Terrain, kind: str, tile, elevation: int, people: bool, how):
    """``how(terrain, tile, elevation, people)``, remembered on ``terrain`` for as long as its people are the same
    (a climb or roll is asked for again and again by the planner's searches)."""
    cache = terrain.__dict__.setdefault("_rides", {})
    key = (kind, tile, elevation, people)
    hit = cache.get(key)
    if hit is not None and (not people or hit[0] is terrain.bodies):
        return hit[1]
    out = how(terrain, tile, elevation, people)
    cache[key] = (terrain.bodies, out)
    return out


def _roll(terrain: Terrain, tile, elevation: int, people: bool):
    x, y = tile
    e = elevation
    tiles = [tile]
    while len(tiles) <= MAX_RIDE:
        if not terrain.slope(x, y):
            return (x, y), e, tuple(tiles)
        how = _free_for_bike(terrain, (x, y), "down", e, people)
        if how == "ledge":
            land = (x, y + 2)
            if not terrain.inside(*land) or terrain.tile(land[0], land[1], e)[0] not in _STAND:
                return None
            tiles += [(x, y + 1), land]
            x, y = land
            e = next_elevation(terrain, land, e)
            continue
        if how in ("warp", "stop", "edge"):
            return None
        if how == "blocked":
            if _opens_sign(terrain, (x, y), "down", e):
                return None      # parked facing a sign that opens: the game opens it again and again (WP7.63)
            return (x, y), e, tuple(tiles)
        x, y = x, y + 1
        e = next_elevation(terrain, (x, y), e)
        tiles.append((x, y))
    return None


def climb_from(terrain: Terrain, tile: tuple[int, int], elevation: int, *, people: bool = True
               ) -> tuple[str, tuple[int, int], int, tuple[tuple[int, int], ...]] | None:
    """Where UP held from ``tile`` takes a bicycle (``BikeTransition_Uphill`` on each slope tile, a plain step onto
    level ground, where the harness lets go): (``level`` on reaching a tile that is not a slope, ``blocked`` when
    the tile above refuses it, ``edge`` at the top of the map; the tile reached; its level; the tiles from ``tile``
    on). None for a climb into a warp, over a ledge or past a stop kept off."""
    return _ride_cached(terrain, "climb", tile, elevation, people, _climb)


def _climb(terrain: Terrain, tile, elevation: int, people: bool):
    x, y = tile
    e = elevation
    tiles = [tile]
    while len(tiles) <= MAX_RIDE:
        how = _free_for_bike(terrain, (x, y), "up", e, people)
        if how == "edge":
            return "edge", (x, y), e, tuple(tiles)
        if how == "blocked":
            return "blocked", (x, y), e, tuple(tiles)
        if how != "open":
            return None
        y -= 1
        e = next_elevation(terrain, (x, y), e)
        tiles.append((x, y))
        if not terrain.slope(x, y):
            return "level", (x, y), e, tuple(tiles)
    return None


@dataclass(frozen=True)
class SlopeMove:
    """What one press does to a bicycle on or onto a Cycling Road slope (``slope_press``)."""
    direction: str
    start: tuple[int, int]
    reached: tuple[int, int]
    """Where the bike is when the press ends with the pad still held (the start when it could not move)."""
    held_elevation: int
    end: tuple[int, int]
    """Where it comes to rest once the pad is let go there (``roll_from``; ``reached`` on level ground)."""
    elevation: int
    tiles: tuple[tuple[int, int], ...]
    """Every tile gone over, ``start`` first, the press's own then the roll's."""
    stop: str
    """UP: ``level`` (reached level ground) or ``blocked`` (a climb over the top of the map is not followed); LEFT
    and RIGHT: ``moved`` or ``blocked``; DOWN: ``rolled``."""
    holds: bool
    """The pad may stay held at ``reached`` for the next press of a run: the press moved the bike and left it on a
    slope tile (not for DOWN)."""

    @property
    def held_tiles(self) -> tuple[tuple[int, int], ...]:
        """The tiles up to ``reached``."""
        return self.tiles[:self.tiles.index(self.reached) + 1] if self.reached in self.tiles else (self.start,)


def slope_press(terrain: Terrain, start: tuple[int, int], elevation: int, direction: str, *,
                held: bool = False, people: bool = True) -> SlopeMove | None | bool:
    """What a press of ``direction`` does to a bicycle at ``start`` (see "Cycling Road slopes"), ``held``: the pad
    is still held from the press before. False when the press is no slope press (not on the bicycle, or neither
    ``start`` nor the tile that way is a slope, and the pad is not held): the plain step rules apply. None for one
    the planner does not follow (``roll_from``, ``climb_from``, a sideways ledge or edge on a slope)."""
    if not terrain.biking:
        return False
    dx, dy = DIRECTIONS[direction]
    n = (start[0] + dx, start[1] + dy)
    here = terrain.slope(*start)
    if not (held or here or (terrain.inside(*n) and terrain.slope(*n))):
        return False
    e = elevation
    if direction == "up":
        c = climb_from(terrain, start, e, people=people)
        if c is None or c[0] == "edge":
            return None          # held on at the top of the map, the bike rides on into the next place
        stop, reached, er, tiles = c
    elif direction in ("left", "right"):
        how = _free_for_bike(terrain, start, direction, e, people)
        if how in ("ledge", "warp", "stop", "edge"):
            return None
        if how == "blocked":
            stop, reached, er, tiles = "blocked", start, e, (start,)
        else:
            stop, reached, er, tiles = "moved", n, next_elevation(terrain, n, e), (start, n)
    else:
        if here or held:
            stop, reached, er, tiles = "rolled", start, e, (start,)
        else:
            how = _free_for_bike(terrain, start, "down", e, people)
            if how != "open":
                return False if how == "blocked" else None
            stop, reached, er, tiles = "rolled", n, next_elevation(terrain, n, e), (start, n)
    if stop == "level" or not terrain.slope(*reached):
        end, ee = reached, er
    else:
        r = roll_from(terrain, reached, er, people=people)
        if r is None:
            return None
        end, ee, rolled = r
        tiles = tiles + rolled[1:]
    holds = direction != "down" and reached != start and terrain.slope(*reached)
    return SlopeMove(direction, start, reached, er, end, ee, tuple(tiles), stop, holds)


def parked_on_slope(bridge, profile) -> bool:
    """The player rides the bicycle on a slope tile and the tile below refuses it, so it stays there with no key
    held (``BikeTransition_Downhill`` finds a collision): the state a settled bike is in on the slope, which the
    avatar's running state never shows as still (WP7.63; ``mode.py`` asks this). Reads a 1x3 window of the grid
    and the people; never steps the emulator."""
    grid = FieldGrid(bridge, profile, 0, 0, 0, 0)
    if not grid.biking:
        return False
    x, y = grid.player
    grid = FieldGrid(bridge, profile, x, y, 1, 3)
    if grid.behavior(x, y) not in grid.mb.pull_down:
        return False
    bodies, level = read_bodies(bridge, profile)
    terrain = GridTerrain(grid, x + 1, y + 3, bodies)
    terrain.biking = True
    return _free_for_bike(terrain, (x, y), "down", level, True) == "blocked"


def _onto(terrain: Terrain, n: tuple[int, int], d: str, e2: int, people: bool = True) -> Slide | None | bool:
    """For a step (or ledge landing) ``d`` that ends on ``n`` at level ``e2``: False when ``n`` is no
    spinning arrow and no sliding ice that carries the player on (the step ends there), else ``slide`` from it
    (None: a slide not followed)."""
    if terrain.spin(*n) not in DIRECTIONS and not terrain.falls(*n):
        if terrain.ice(*n) != ICE:
            return False
        sl = slide(terrain, n, e2, d, people=people)
        return sl if sl is None or len(sl.tiles) > 1 else False
    return slide(terrain, n, e2, people=people)


@dataclass(frozen=True)
class Route:
    kind: str
    """``arrive``, ``beside``, ``across`` (beside, with a counter between) or ``warp``."""
    target: tuple[int, int]
    stand: tuple[int, int]
    """Where the player stands at the end (for ``warp``: where the last press is made from)."""
    steps: tuple[Step, ...]
    face: str | None = None
    """``beside`` / ``across``: the direction to face at the end, toward the target."""
    grass: int = 0


@dataclass
class _Goals:
    kind: str
    arrive: tuple[int, int] | None = None
    beside: dict[tuple[int, int], str | None] = field(default_factory=dict)   # tile -> facing (None: no turn)
    across: set[tuple[int, int]] = field(default_factory=set)


def target_kind(terrain: Terrain, target: tuple[int, int], elevation: int) -> str:
    """``off_map``, ``arrive``, ``warp`` or ``beside`` (see the module docstring)."""
    tx, ty = target
    if not terrain.inside(tx, ty):
        return "off_map"
    level = _target_level(terrain, target, elevation)
    cls, _ = terrain.tile(tx, ty, level)
    if cls in _WARPS or edge_climb(terrain, target, level) is not None:
        return "warp"
    if cls in _ARRIVE and not terrain.body_at(tx, ty) and terrain.spin(tx, ty) not in DIRECTIONS \
            and not terrain.falls(tx, ty) \
            and not rolls_off(terrain, target, level):
        return "arrive"
    return "beside"          # a spinning arrow too: a step onto it slides on (WP7.60), so it is walked up to


def solid(terrain: Terrain, target: tuple[int, int], elevation: int) -> bool:
    """``target`` is ground nobody can stand on, at its own level too (a wall, a rock face, furniture), with no one on
    it: a walk to it ends beside it (item 119)."""
    return terrain.inside(*target) and not terrain.body_at(*target) \
        and terrain.tile(*target, _target_level(terrain, target, elevation))[0] == BLOCKED


def _target_level(terrain: Terrain, target: tuple[int, int], elevation: int) -> int:
    """The level ``target`` is judged on: its own, or on a tile of every level (0, 15) the player's, unless it is a
    warp only on another one (the warp event's): then that (WP7.78, item 72: Ruin Valley's cave door (24,24) is an
    event of level 3 on a level-0 tile, so from level 5 it was planned as open ground to stand on, and "nothing on
    this map connects it": Terra T21342-21540, six refusals of a walk of 80 to 100 steps)."""
    own = terrain.elevation(*target)
    if own not in (0, 15):
        return own
    if terrain.tile(*target, elevation)[0] in _WARPS:
        return elevation
    return next((e for e in range(1, 15) if terrain.tile(*target, e)[0] in _WARPS), elevation)


def edge_climb(terrain: Terrain, tile: tuple[int, int], elevation: int):
    """On the bicycle, ``tile`` is a slope tile at the top of the map that UP held rides over into the map
    connected there (WP7.63): such a tile is a way out, gone through as a door is (``target_kind`` ``warp``).
    The tiles of that last climb, or None."""
    if not terrain.biking or tile[1] != 0 or not terrain.slope(*tile):
        return None
    c = climb_from(terrain, tile, elevation)
    return c[3] if c is not None and c[0] == "edge" and c[1] == tile else None


def rolls_off(terrain: Terrain, tile: tuple[int, int], elevation: int) -> bool:
    """On the bicycle, ``tile`` is a slope tile a bike let go on does not stay on (WP7.63): no walk ends there."""
    if not terrain.biking or not terrain.slope(*tile):
        return False
    r = roll_from(terrain, tile, elevation)
    return r is None or r[0] != tile


def _goals(terrain: Terrain, target: tuple[int, int], elevation: int, passed: bool = False) -> _Goals:
    """``passed``: ``target`` is sliding ice no walk ends on (WP7.78), so it is walked up to as an arrow is."""
    kind = target_kind(terrain, target, elevation)
    passed = passed and kind == "arrive"
    if passed:
        kind = "beside"
    goals = _Goals(kind)
    tx, ty = target
    if kind == "arrive":
        goals.arrive = target
    elif kind == "beside":
        level = _target_level(terrain, target, elevation)
        target_cls, _ = terrain.tile(tx, ty, level)
        someone = terrain.body_at(tx, ty)
        arrow = not someone and (terrain.spin(tx, ty) in DIRECTIONS or terrain.falls(tx, ty))
        # WP7.63: free slope ground is walked up to with no turn at the end (a press toward it would ride onto it)
        arrow = arrow or passed or (not someone and rolls_off(terrain, target, level))
        for face in ORDER:
            dx, dy = DIRECTIONS[face]
            spot = (tx - dx, ty - dy)
            if not terrain.inside(*spot):
                continue
            if arrow:
                # A spinning arrow (WP7.60): stand beside it, not turned toward it (the press that turns would
                # step onto it and start the slide); the next press toward it does that.
                spot_cls, spot_press = terrain.tile(*spot, level)
                if not (spot_cls == PRESS_WARP and spot_press == face):
                    goals.beside.setdefault(spot, None)
                continue
            if target_cls in _LEDGE_DIR and _LEDGE_DIR[target_cls] == face:
                # Pressing toward it from there jumps the ledge: a place to stand beside it, not turned
                # toward it (no face). Before WP7.34 it was no place at all, and a walk from above jumped
                # the ledge to stand below it (Route 1, Dec 1, 2026: the way back was lost).
                goals.beside.setdefault(spot, None)
                continue
            spot_cls, spot_press = terrain.tile(*spot, level)
            if spot_cls == PRESS_WARP and spot_press == face:
                continue     # turning toward it there would use the exit mat (or side stairs)
            goals.beside.setdefault(spot, face)
            if someone and spot_cls == COUNTER:
                far = (tx - 2 * dx, ty - 2 * dy)
                if terrain.inside(*far) and far not in goals.beside:
                    goals.beside[far] = face
                    goals.across.add(far)
    return goals


def next_elevation(terrain: Terrain, to: tuple[int, int], elevation: int) -> int:
    """The player's level once standing on ``to`` (``ObjectEventUpdateElevation``)."""
    e = terrain.elevation(*to)
    return elevation if e == 15 else e


def plan(terrain: Terrain, start: tuple[int, int], elevation: int, target: tuple[int, int],
         *, limit: int | None = None) -> Route | None:
    """The shortest walk from ``start`` (the player on ``elevation``) to ``target``, or None
    when there is none (also when the target is off the map: check ``target_kind`` first).
    ``limit`` bounds the number of states searched (None: the whole map).

    A walk to stand beside a target (``beside``, ``across``) never jumps a ledge when a way without a
    jump to a tile beside it exists, however much longer (WP7.34): a ledge is one way, and a target that
    cannot be stood on is one to look at, not to go past."""
    route = _search(terrain, start, elevation, target, limit, None)
    if route is None and terrain.ice(*target) == ICE:
        return _search(terrain, start, elevation, target, limit, None, passed=True)      # WP7.78: stand beside it
    if route is not None and route.kind in ("beside", "across") and any(s.kind == "jump" for s in route.steps):
        flat = _search(terrain, start, elevation, target, limit, frozenset())
        if flat is not None:
            return flat
    return route


def plan_around(terrain: Terrain, start: tuple[int, int], elevation: int, target: tuple[int, int],
                jumps: frozenset[tuple[int, int]] = frozenset(), *, limit: int | None = None) -> Route | None:
    """As ``plan``, for a detour (``Executor._detour``): a ledge is jumped only from the tiles in
    ``jumps`` (the tiles a straight run of presses would have jumped from), never anywhere else,
    so a detour never takes a one-way step the model did not ask for. Like every plan it never
    leaves the map and never walks into a warp on the way."""
    return _search(terrain, start, elevation, target, limit, frozenset(jumps))


STOP_SLOT = -2
"""``Body.slot`` of the bodies ``plan_avoiding`` puts on the memory's stop tiles: nobody stands there, so a
slide is not stopped by one but would go over it, and a try that keeps off stops does not take that slide."""

#: What ``plan_avoiding`` tried to keep off, in its order of tries (``Planned.avoided``).
AVOID_TRIES = ("stops+unloaded", "unloaded", "stops", "plain")


@dataclass(frozen=True)
class Planned:
    """A way from ``plan_avoiding`` and which try found it (``AVOID_TRIES``)."""
    route: Route | None
    avoided: str


def plan_avoiding(terrain: Terrain, start: tuple[int, int], elevation: int, target: tuple[int, int],
                  stops=(), *, jumps: frozenset[tuple[int, int]] | None = None) -> Planned:
    """The way ``plan`` (``jumps`` None) or ``plan_around`` (``jumps`` given) finds, kept off the
    tiles in ``stops`` and the bodies of ``terrain.soft`` where it can (see "Ways that avoid what is
    not on the screen"): the first of the four tries of ``AVOID_TRIES`` that finds one. Neither is
    avoided on ``target`` itself. A try with nothing to add is the plain plan, searched once."""
    soft = tuple(b for b in terrain.soft if b.current != target and not b.fixed)
    hard = tuple(Body(t, t, 0, STOP_SLOT) for t in dict.fromkeys(stops) if t != target)    # every level
    original = terrain.bodies
    bodies = original + fixed_bodies(terrain)          # WP2.17: kept off in every try
    tries: dict[tuple[Body, ...], str] = {}            # each set of bodies once, named by what it holds
    for extra, name in zip((hard + soft, soft, hard, ()), AVOID_TRIES):
        if extra or name == "plain":
            tries.setdefault(extra, name if hard and soft or name == "plain"
                             else "stops" if hard and extra == hard else "unloaded")
    try:
        for extra, name in tries.items():
            terrain.bodies = bodies + extra
            route = plan(terrain, start, elevation, target) if jumps is None \
                else plan_around(terrain, start, elevation, target, jumps)
            if route is not None:
                return Planned(route, name)
    finally:
        terrain.bodies = original
    return Planned(None, "plain")


def with_surf(terrain: Terrain) -> "GridTerrain | None":
    """A copy of ``terrain`` (a ``GridTerrain``) on which Surf may be used again from any shore (WP7.64,
    ``FieldGrid.surf_from_land``): water is open at every level. Only for asking whether a way would exist with
    Surf; None for a terrain read from no grid (tests' made-up maps)."""
    grid = getattr(terrain, "grid", None)
    if grid is None:
        return None
    g = copy.copy(grid)
    g.surfing, g.surf_from_land = True, True
    g.fast_water_closed = True              # the game's blocks: no Surf facing fast water (WP7.74)
    t = GridTerrain(g, terrain.width, terrain.height, terrain.bodies, getattr(terrain, "bgs", None))
    t.soft, t.seen = terrain.soft, terrain.seen
    t.biking = terrain.biking               # Cycling Road's slopes stay slopes (WP7.82: they had read as plain ground)
    t.waterfalls = getattr(terrain, "waterfalls", frozenset())
    t.cracks = terrain.cracks
    if getattr(terrain, "wide", None) is not None:
        # Over an edge the player goes as they arrive there (WP7.84): on water by the plan's level, with no new Surf
        t.wide = copy.copy(terrain.wide)
        t.wide.surfing = True
    return t


def surf_route(terrain: Terrain, start: tuple[int, int], elevation: int, target: tuple[int, int],
               stops=()) -> Route | None:
    """When ``plan`` finds no way on ``terrain`` but one exists if Surf were used where the way meets the water
    (``with_surf``): the walk up to that shore, as a ``beside`` route that ends facing the water (its ``target``
    the first water tile), or None. A walk planned while surfing keeps to the water it is on (``FieldGrid.classify``:
    a step onto land ends surfing), so this is also the way on for a surfer whose way crosses a sandbar (WP7.64:
    astra T2292, sol T3518, T3604, terra T3239 walked onto land and planned on over the water five times)."""
    alt = with_surf(terrain)
    if alt is None:
        return None
    route = plan_avoiding(alt, start, elevation, target, stops).route
    if route is None:
        return None
    e = elevation
    here = start
    grass = 0
    for i, step in enumerate(route.steps):
        if step.kind in ("move", "jump") and terrain.tile(step.to[0], step.to[1], e)[0] == WATER:
            return Route("beside", step.to, here, tuple(route.steps[:i]), face=step.direction, grass=grass)
        grass += terrain.tile(step.to[0], step.to[1], e)[0] == GRASS
        here, e = step.to, step.elevation
    return None


def fixed_bodies(terrain: Terrain) -> tuple[Body, ...]:
    """The bodies of ``terrain.soft`` that never walk away (``Body.fixed``)."""
    return tuple(b for b in terrain.soft if b.fixed)


def crossed(route: Route | None, stops) -> tuple[int, int] | None:
    """The first tile of ``stops`` that a step of ``route`` ends on (or a slide goes over), or None."""
    if route is None:
        return None
    tiles = set(stops)
    return next((t for step in route.steps for t in (step.via or (step.to,)) if t in tiles), None)


@dataclass(frozen=True)
class StraightRun:
    """Where a run of direction presses ends when nothing is in the way (``straight_run``)."""
    end: tuple[int, int]
    jumps: frozenset[tuple[int, int]]
    """Tiles the run would jump a ledge from (the tile before the ledge)."""
    spin: tuple[int, int] | None = None
    """The first spinning arrow (WP7.60) or sliding ice (WP7.78) the run steps onto: where it ends then is the slide's to say, not
    one tile a press; ``end`` is the tile before it. None when it steps onto none."""


def straight_run(terrain: Terrain, start: tuple[int, int], elevation: int,
                 directions: list[str]) -> StraightRun | None:
    """The tile a run of presses (``up``, ``down``...) from ``start`` would end on had nothing
    been in the way: one tile per press, two over a ledge that faces the press (the game jumps
    it). None when the run would leave the map."""
    x, y = start
    jumps = set()
    for d in directions:
        dx, dy = DIRECTIONS[d]
        n = (x + dx, y + dy)
        if not terrain.inside(*n):
            return None
        cls, _ = terrain.tile(n[0], n[1], elevation)
        if cls in _LEDGE_DIR and _LEDGE_DIR[cls] == d:
            land = (n[0] + dx, n[1] + dy)
            if not terrain.inside(*land):
                return None
            jumps.add((x, y))
            n = land
        if terrain.spin(*n) in DIRECTIONS or terrain.ice(*n) == ICE:
            return StraightRun((x, y), frozenset(jumps), n)
        x, y = n
    return StraightRun((x, y), frozenset(jumps))


NEAR_TILES = 3
"""``why_no_way`` looks this many tiles (by steps across the grid) around a target that cannot be
stood on for one that can be reached."""


@dataclass(frozen=True)
class NoWay:
    """Why ``plan`` found no walk to a target (``why_no_way``)."""
    reason: str
    """``people``: a walk would be found if nobody stood where they stand now. ``boulder`` (WP7.73): only
    boulders stand in the way (``near``, and ``blockers`` when two or more), and no push of one opens it
    (``push_clears``: Victory Road 1F's (4,12), which a push only moves into the gap's other tile). ``not_standable``:
    the target cannot be stood on and no tile beside it can be reached. ``closed_off``: the target
    can be stood on (or gone through), but nothing on this map connects it to the player. ``ice`` and
    ``waterfall`` (WP7.78): the only ways go over cracked ice, or up a waterfall (``near``: the first such tile)."""
    near: tuple[int, int] | None = None
    """``not_standable``: the tile nearest the target (within ``NEAR_TILES``) that a walk reaches.
    ``people``: where the one whose absence alone opens the way stands."""
    on_target: bool = False
    """``people``: that one holds the target tile itself, as the tile they are stepping off (the game
    keeps a walking person's previous tile until the step ends; WP7.34: the lab's worker at T228)."""
    arrow: bool = False
    """``not_standable``: the target is a spinning arrow (WP7.60), which no walk can end on."""
    dark: bool = False
    """The place is dark and the planner kept to the ground seen (``Terrain.seen``, WP7.62)."""
    slope: bool = False
    """``not_standable``: the target is Cycling Road slope ground a bike let go on rolls down from (WP7.63)."""
    blockers: tuple[tuple[int, int], ...] = ()
    """``people`` (and ``boulder``): every one whose absence alone opens the way (WP7.66), those that never walk away
    (``Body.fixed``) first, then in ``bodies`` order; ``near`` is the first. Set only when there are two or
    more such (one is ``near`` alone, as before). A caller may reorder them (``Executor._why``)."""
    words: tuple[str, ...] = ()
    """What stands on each of ``blockers``, as ``tilemap.on_tile_words`` says it, when a caller read
    them (``Executor._why``); empty otherwise."""
    pushes: tuple[tuple[tuple[int, int], tuple[int, int], str], ...] = ()
    """``people``: for each boulder named that Strength pushes move off the way, (its tile, the tile to stand on for the
    first push, the direction to press; WP7.77, ``push_clears``): a push possible now, whether Strength is in use or
    not."""
    gate: tuple[tuple[int, int], ...] = ()
    """WP7.74: tiles that are blocked now where the map's layout in the ROM has them open (a script changed the
    ground: Victory Road's switch gates), set by a caller (``Executor._why``) when a walk would be found with them
    open; the answer names them first."""
    together: tuple[tuple[int, int], ...] = ()
    """WP7.80 (item 79): ``people`` when no one of them alone opens the way: where the few stand whose absence
    together does (``blocking_set``), set by a caller (``Executor._why``), ``words`` saying what each is."""


MAX_BLOCKERS = 3
"""``why_no_way``'s answer names at most this many of the ones whose absence alone opens the way."""


def why_no_way(terrain: Terrain, start: tuple[int, int], elevation: int, target: tuple[int, int]) -> NoWay:
    """Why there is no walk from ``start`` to ``target`` (on the map; ``plan`` gave None). Only
    from the planner's own rules: no game knowledge. Never steps the emulator. A tree or rock off the
    screen (``fixed_bodies``) counts as someone in the way, as it does once on the screen."""
    found = _people_in_way(terrain, start, elevation, target)
    if found is not None:
        return found
    if terrain.cracks:
        tiles = through(terrain, start, elevation, target, "ice")
        if tiles:
            return NoWay("ice", tiles[0], blockers=tiles)
    original = terrain.bodies
    bodies = original + fixed_bodies(terrain)
    # whoever never leaves the target stands there off the screen too (WP7.78, item 34: Route 4's girl (75,3) was "can
    # be stood on" from afar and "cannot be stood on" near her, Terra T16601 and T16605)
    terrain.bodies = tuple(b for b in (*bodies, *(b for b in terrain.soft if b.still)) if b.current == target)
    try:
        free_kind = target_kind(terrain, target, elevation)
    finally:
        terrain.bodies = original
    dark = terrain.seen is not None
    if free_kind in ("arrive", "warp"):
        return NoWay("closed_off", dark=dark)
    tx, ty = target
    arrow = terrain.spin(tx, ty) in DIRECTIONS
    slope = not arrow and rolls_off(terrain, target, elevation)
    near = []
    for dy in range(-NEAR_TILES, NEAR_TILES + 1):
        for dx in range(-NEAR_TILES, NEAR_TILES + 1):
            d = abs(dx) + abs(dy)
            if 0 < d <= NEAR_TILES:
                near.append((d, ty + dy, tx + dx))
    for _, y, x in sorted(near):
        if terrain.inside(x, y) and target_kind(terrain, (x, y), elevation) == "arrive" \
                and plan(terrain, start, elevation, (x, y)) is not None:
            return NoWay("not_standable", (x, y), arrow=arrow, dark=dark, slope=slope)
    return NoWay("not_standable", arrow=arrow, dark=dark, slope=slope)


def through(terrain: Terrain, start: tuple[int, int], elevation: int, target: tuple[int, int],
            closed: str) -> tuple[tuple[int, int], ...]:
    """The tiles of ``closed`` ground (``ice``: cracked ice, ``waterfall``) that a walk from ``start`` to ``target``
    would go over if the planner did not keep off it (WP7.78), in order; empty when there is no such walk either."""
    original, cracks, falls = terrain.bodies, terrain.cracks, getattr(terrain, "waterfalls", frozenset())
    terrain.bodies = original + fixed_bodies(terrain)
    try:
        if closed == "ice":
            terrain.cracks = False
        else:
            terrain.waterfalls = frozenset()
        route = _search(terrain, start, elevation, target, None, None)
        if route is None:
            return ()
        over = [t for s in route.steps for t in (s.via or (s.to,))]
        if closed == "ice":
            return tuple(t for t in over if terrain.ice(*t) == CRACKED_ICE)
        return tuple(t for t in over if terrain.grid.behavior(*t) in falls)
    finally:
        terrain.bodies, terrain.cracks = original, cracks
        if closed != "ice":
            terrain.waterfalls = falls


def opens_way(terrain: Terrain, start: tuple[int, int], elevation: int, target: tuple[int, int],
              tiles) -> bool:
    """Whether a walk from ``start`` to ``target`` would be found with ``tiles`` open ground at every level,
    everyone standing where they stand (WP7.74, for ground a script closed). Only for ``GridTerrain`` (its
    tile cache is set and restored); False for any other terrain."""
    cache = getattr(terrain, "_cache", None)
    if cache is None or not tiles:
        return False
    keys = []
    for x, y in tiles:          # open at the tile's own level (any level where it has none: 0 or 15)
        own = terrain.elevation(x, y)
        keys += [(x, y, e) for e in (range(16) if own in (0, 15) else (own,))]
    saved = {k: cache[k] for k in keys if k in cache}
    original = terrain.bodies
    try:
        for k in keys:
            cache[k] = (OPEN, None)
        terrain.bodies = original + fixed_bodies(terrain)
        return _search(terrain, start, elevation, target, None, None) is not None
    finally:
        terrain.bodies = original
        for k in keys:
            cache.pop(k, None)
        cache.update(saved)


def _people_in_way(terrain: Terrain, start: tuple[int, int], elevation: int,
                   target: tuple[int, int]) -> NoWay | None:
    """``why_no_way``'s answer when a walk would be found with nobody standing anywhere (reason ``people``),
    else None: the cheap part of it, without the search for a tile near the target (WP7.67, for the goal
    notes, ``spots.Spotter._blocker``)."""
    original = terrain.bodies
    bodies = original + fixed_bodies(terrain)
    terrain.bodies = ()
    way_out = target_kind(terrain, target, elevation) == "warp"
    # whoever is the target stays, but on a way out (a mat, stairs) they only stand in it (WP7.78, item 74: a boulder
    # pushed onto Victory Road 1F's exit mat (11,20), Luna T47012, and no answer named it)
    terrain.bodies = () if way_out else tuple(b for b in bodies if b.current == target)
    try:
        if _search(terrain, start, elevation, target, None, None) is not None:
            terrain.bodies = bodies
            if _search(terrain, start, elevation, target, None, None) is not None:
                # WP7.92 (item 156): the walk is there with everyone standing where they stand (to the shore beside
                # a water edge a go_to wants to stand on), so nobody is in its way: every one had been named
                return None
            # Every one whose absence alone opens the way (WP7.66: on Route 25 the item ball (26,2) is
            # reached past the beaten camper at (28,4) or past the small tree at (30,3); only the camper
            # was named, on 46 walks over 85 turns of the Luna game). Fixed ones (a tree, a rock) first.
            alone, stuck, pushes = [], [], []
            for body in sorted(bodies, key=lambda b: not b.fixed):
                if body.current == target and not way_out or any(b.current == body.current for b in alone + stuck):
                    continue
                terrain.bodies = tuple(b for b in bodies if b is not body)
                if _search(terrain, start, elevation, target, None, None) is not None:
                    if body.previous == target != body.current:        # stepping off the target itself: that is the answer
                        return NoWay("people", body.current, on_target=True)
                    if body.gfx == BOULDER_GFX:
                        push = push_clears(terrain, start, elevation, body, tuple(b for b in bodies if b is not body),
                                           target)
                        if not push:
                            stuck.append(body)         # WP7.73: in the way, but no push moves it off the way
                            continue
                        pushes.append((body.current, *push))
                    alone.append(body)
            if alone:
                return NoWay("people", alone[0].current,
                             blockers=tuple(b.current for b in alone) if len(alone) > 1 else (), pushes=tuple(pushes))
            if stuck:
                return NoWay("boulder", stuck[0].current,
                             blockers=tuple(b.current for b in stuck) if len(stuck) > 1 else ())
            return NoWay("people")
        return None
    finally:
        terrain.bodies = original


MAX_SET_SEARCHES = 120
"""``blocking_set`` tries at most this many smaller sets."""


def blocking_set(terrain: Terrain, start: tuple[int, int], elevation: int, target: tuple[int, int]) -> tuple[Body, ...]:
    """Those standing on the map (as ``why_no_way`` counts them) whose absence together opens a walk from ``start``
    to ``target`` when no single one's does (WP7.80, item 79: Ruby Path B3F's boulders (10,4) and (15,13), of which
    "someone or something standing on the way blocks it" named neither, Terra T22326). None of them can be left out.
    The fewest there are, when at most ``MAX_SET_SEARCHES`` smaller sets have to be tried to know; in the order the
    walk meets them. Empty when no walk exists without them either. Leaves ``terrain.bodies`` as it found them."""
    original = terrain.bodies
    bodies = original + fixed_bodies(terrain)

    def route_without(gone) -> Route | None:
        terrain.bodies = tuple(b for b in bodies if b not in gone)
        return _search(terrain, start, elevation, target, None, None)

    try:
        terrain.bodies = ()
        way_out = target_kind(terrain, target, elevation) == "warp"
        others = [b for b in bodies if way_out or b.current != target]
        free = route_without(others)
        if free is None:
            return ()
        over = [t for s in free.steps for t in (s.via or (s.to,))]
        found = [b for b in others if {b.current, b.previous} & set(over)]
        if route_without(found) is None:          # someone beside the route's end (a warp tile, a landing)
            return ()
        for b in list(found):
            if route_without([o for o in found if o is not b]) is not None:
                found.remove(b)
        for size in range(2, len(found)):
            if math.comb(len(others), size) > MAX_SET_SEARCHES:
                break
            fewer = next((c for c in itertools.combinations(others, size) if route_without(c) is not None), None)
            if fewer is not None:
                found = list(fewer)
                break
        route = route_without(found)
        met = [t for s in route.steps for t in (s.via or (s.to,))]
        at = lambda b: min((met.index(t) for t in (b.current, b.previous) if t in met), default=len(met))
        return tuple(sorted(found, key=at))
    finally:
        terrain.bodies = original


def push_clears(terrain: Terrain, start: tuple[int, int], elevation: int, boulder: Body,
                others: tuple[Body, ...], target: tuple[int, int],
                depth: int = PUSH_DEPTH) -> tuple[tuple[int, int], str] | None:
    """Whether Strength pushes of ``boulder`` from where the player can walk open a walk from ``start`` to
    ``target`` (WP7.73): the first push of the shortest such run as (the tile to stand on, the direction to press;
    WP7.77), else None. With ``others`` standing where they stand. A push: the player walks to the tile behind
    the boulder (a planner walk with the boulder where it is now) and presses toward it; it moves one tile when the
    tile ahead is ground a step may end on (not a ledge, exit mat, warp, closed edge or someone's tile); the player
    is then on the boulder's old tile. At most ``depth`` pushes in a row; leaves ``terrain.bodies`` as it found them.
    Conservative: what this cannot show, it does not claim (a push onto another level, holes, switches). On Victory
    Road 1F the boulder at (4,12) can only be pushed into (4,11), where it closes the same gap."""
    original = terrain.bodies
    try:
        queue = [(boulder.current, tuple(start), elevation, boulder.elevation, 0, None)]
        seen = {(boulder.current, tuple(start))}
        while queue:
            q, p, e, be, n, first = queue.pop(0)
            for d in ORDER:
                dx, dy = DIRECTIONS[d]
                behind, ahead = (q[0] - dx, q[1] - dy), (q[0] + dx, q[1] + dy)
                if not terrain.inside(*behind) or not terrain.inside(*ahead) or terrain.closed(q, d) \
                        or terrain.closed(behind, d):
                    continue
                # the boulder's own level, as the game keeps it (WP7.76): 0 on an elevation-0 tile, where nothing
                # mismatches; it had been taken as the player's, so the boulder on Victory Road 1F's ramp (7,16)
                # "could not be pushed" off the way, and the next turns pushed it twice and walked through (Luna T39302)
                cls, press = terrain.tile(ahead[0], ahead[1], be)
                if cls not in _STAND or cls == PRESS_WARP or terrain.spin(*ahead) is not None \
                        or any(ahead in (b.current, b.previous) for b in others):
                    continue
                here = Body(q, q, be, gfx=BOULDER_GFX)
                terrain.bodies = others + (here,)
                if behind != p and (target_kind(terrain, behind, e) != "arrive"
                                    or _search(terrain, p, e, behind, None, None) is None):
                    continue
                e2 = next_elevation(terrain, q, e)
                be2 = next_elevation(terrain, ahead, be)
                terrain.bodies = others + (Body(ahead, ahead, be2, gfx=BOULDER_GFX),)
                if _search(terrain, q, e2, target, None, None) is not None:
                    return first or (behind, d)
                if n + 1 < depth and (ahead, q) not in seen:
                    seen.add((ahead, q))
                    queue.append((ahead, q, e2, be2, n + 1, first or (behind, d)))
        return None
    finally:
        terrain.bodies = original


def _search(terrain: Terrain, start: tuple[int, int], elevation: int, target: tuple[int, int],
            limit: int | None, jumps: frozenset[tuple[int, int]] | None, passed: bool = False) -> Route | None:
    """``plan``; ``jumps`` None jumps any ledge, else only from those tiles. ``passed``: as ``_goals``."""
    goals = _goals(terrain, target, elevation, passed)
    if goals.kind == "off_map":
        return None
    order = itertools.count()          # ties go to the first pushed: a fixed order of directions
    start_state = (start[0], start[1], elevation)
    best: dict[tuple[int, int, int], tuple[int, int, int]] = {start_state: (0, 0, 0)}
    back: dict[tuple[int, int, int], tuple[tuple[int, int, int], Step]] = {}
    heap: list = [(0, 0, 0, next(order), start_state, None)]
    searched = 0
    while heap:
        steps, signs, grass, _, state, final = heapq.heappop(heap)
        if final is not None:                      # a goal reached by a warp press
            return _route(goals, target, back, state, final, grass)
        if best.get(state, (1 << 30, 0, 0)) < (steps, signs, grass):
            continue
        x, y, e = state
        here = (x, y)
        held = e >= HELD                           # the pad is held on a slope: no place to stop (WP7.63)
        if held:
            e -= HELD
        if not held and goals.kind == "arrive" and here == goals.arrive:
            return _route(goals, target, back, state, None, grass)
        if not held and goals.kind in ("beside",) and here in goals.beside:
            return _route(goals, target, back, state, None, grass)
        searched += 1
        if limit is not None and searched > limit:
            return None
        if terrain.cracks and state != start_state and terrain.breaks(x, y):
            continue                               # the ice breaks under that step (WP7.78)
        here_cls, here_press = terrain.tile(x, y, e)
        for d in ORDER:
            dx, dy = DIRECTIONS[d]
            n = (x + dx, y + dy)
            if here_cls == PRESS_WARP and here_press == d and not held:
                if goals.kind == "warp" and here == target:          # stand on the mat, press its way
                    heapq.heappush(heap, (steps + 1, signs, grass, next(order), state, Step(d, target, "warp", e)))
                continue                                            # otherwise never take it
            sm = slope_press(terrain, here, e, d, held=held) if terrain.biking else False
            if sm is not False:
                if sm is not None:
                    _push_slope(heap, best, back, state, steps, signs, grass, sm, terrain, order)
                elif d == "up" and goals.kind == "warp" and target[1] == 0:
                    c = climb_from(terrain, here, e)          # held on over the top: into the next place
                    if c is not None and c[0] == "edge" and c[1] == target:
                        heapq.heappush(heap, (steps + 1, signs, grass, next(order), state,
                                              Step(d, target, "warp", e, c[3])))
                continue
            if not terrain.inside(*n):
                continue
            cls, _ = terrain.tile(n[0], n[1], e)
            if cls in _LEDGE_DIR:
                if _LEDGE_DIR[cls] != d or (jumps is not None and here not in jumps):
                    continue
                land = (n[0] + dx, n[1] + dy)
                if not terrain.inside(*land) or terrain.blocked_by_body(*land, e):
                    continue
                land_cls, _ = terrain.tile(land[0], land[1], e)
                if land_cls not in _STAND:
                    continue
                e2 = next_elevation(terrain, land, e)
                sl = _onto(terrain, land, d, e2)
                if sl is None:
                    continue
                if sl:
                    _push_slide(heap, best, back, state, steps, signs, grass, d, sl, terrain, order)
                    continue
                g2 = grass + (land_cls == GRASS)
                s2 = signs + _opens_sign(terrain, land, d, e2)
                _push(heap, best, back, state, (land[0], land[1], e2), (steps + 1, s2, g2), Step(d, land, "jump", e2), order)
                continue
            if terrain.closed(here, d):
                continue
            if cls in (DOOR, STEP_WARP):
                if goals.kind == "warp" and n == target and (cls == STEP_WARP or d == "up") \
                        and not terrain.blocked_by_body(*n, e):
                    heapq.heappush(heap, (steps + 1, signs, grass, next(order), state, Step(d, n, "warp", e)))
                continue
            if cls not in _STAND or terrain.step_blocked_by_body(n[0], n[1], e):
                continue
            e2 = next_elevation(terrain, n, e)
            sl = _onto(terrain, n, d, e2)
            if sl is None:
                continue
            if sl:
                _push_slide(heap, best, back, state, steps, signs, grass, d, sl, terrain, order)
                continue
            g2 = grass + (cls == GRASS)
            s2 = signs + _opens_sign(terrain, n, d, e2)
            _push(heap, best, back, state, (n[0], n[1], e2), (steps + 1, s2, g2), Step(d, n, "move", e2), order)
    return None


def _push_slide(heap, best, back, state, steps, signs, grass, d, sl: Slide, terrain: Terrain, order) -> None:
    """A press ``d`` that steps onto a spinning arrow: one press, ending where the slide ends."""
    end = sl.end
    g2 = grass + (terrain.tile(end[0], end[1], sl.elevation)[0] == GRASS)
    _push(heap, best, back, state, (end[0], end[1], sl.elevation), (steps + 1, signs, g2),
          Step(d, end, "slide", sl.elevation, sl.tiles), order)


def _push_slope(heap, best, back, state, steps, signs, grass, sm: SlopeMove, terrain: Terrain, order) -> None:
    """A slope press (WP7.63): one step that lets go (``ride``, to where the bike rests) and, when the pad may stay
    held, one that keeps it (``hold``, to the tile reached)."""
    if sm.end != sm.start or (state[2] >= HELD):
        g2 = grass + (terrain.tile(sm.end[0], sm.end[1], sm.elevation)[0] == GRASS)
        _push(heap, best, back, state, (sm.end[0], sm.end[1], sm.elevation), (steps + 1, signs, g2),
              Step(sm.direction, sm.end, "ride", sm.elevation, sm.tiles), order)
    if sm.holds:
        held = Step(sm.direction, sm.reached, "hold", sm.held_elevation, sm.held_tiles)
        _push(heap, best, back, state, (sm.reached[0], sm.reached[1], sm.held_elevation + HELD),
              (steps + 1, signs, grass), held, order)


def _opens_sign(terrain: Terrain, at: tuple[int, int], direction: str, level: int) -> int:
    """1 when a step ``direction`` that ends on ``at`` leaves the player facing a sign that opens
    (only up or down: ``TrySetUpWalkIntoSignpostScript`` never fires facing east or west)."""
    if direction not in ("up", "down"):
        return 0
    dx, dy = DIRECTIONS[direction]
    read_at = level if terrain.elevation(*at) != 0 else 0          # tilemap.read_level
    return int(terrain.walk_in_sign((at[0] + dx, at[1] + dy), SIDE[direction], read_at))


def _push(heap, best, back, state, new, cost, step, order) -> None:
    if best.get(new, (1 << 30, 0, 0)) <= cost:
        return
    best[new] = cost
    back[new] = (state, step)
    heapq.heappush(heap, (*cost, next(order), new, None))


def _route(goals: _Goals, target, back, state, final: Step | None, grass: int) -> Route:
    steps: list[Step] = []
    s = state
    while s in back:
        s, step = back[s]
        steps.append(step)
    steps.reverse()
    stand = (state[0], state[1])
    if final is not None:
        steps.append(final)
        return Route("warp", target, stand, tuple(steps), grass=grass)
    if goals.kind == "arrive":
        return Route("arrive", target, stand, tuple(steps), grass=grass)
    kind = "across" if stand in goals.across else "beside"
    return Route(kind, target, stand, tuple(steps), face=goals.beside[stand], grass=grass)


# --- How far everything is (the exploration memory's marks, WP7.9) ----------------------------

def distances(terrain: Terrain, start: tuple[int, int], elevation: int,
              graph: dict | None = None, *, jumps: bool = True, held: bool = False) -> dict[tuple[int, int, int], int]:
    """The length of the shortest walk from ``start`` (the player on ``elevation``) to every
    state (x, y, level) ``plan`` could stand on, by the same step rules (moves, ledge jumps,
    no warp walked into on the way, nobody's tile entered). One breadth-first search over the
    whole map; ``Distances.way`` reads a target's walk off it. ``graph`` (a dict the caller
    keeps for as long as the map's tiles stay the same) remembers the steps out of each state,
    which do not depend on where people stand, so a search on a map searched before costs
    about a millisecond. Added for ``explore.py`` (WP7.9); ``plan`` does not use it, and
    ``tests/test_explore_reach.py`` checks that the two agree on real maps. ``jumps`` False: no ledge
    is jumped (the walks ``plan`` prefers beside a target, WP7.34). ``held``: keep the states with the pad held on
    a Cycling Road slope (level plus ``HELD``; WP7.63), which are no place to stand and are left out otherwise."""
    from collections import deque          # kept here: the imports above belong to the planner

    bodies: dict[tuple[int, int], list[int]] = {}           # blocked_by_body, by tile
    for b in terrain.bodies:
        for t in {b.current, b.previous}:
            bodies.setdefault(t, []).append(b.elevation)
    graph = {} if graph is None else graph
    origin = (start[0], start[1], elevation)
    dist = {origin: 0}
    queue = deque([origin])
    while queue:
        state = queue.popleft()
        steps = dist[state] + 1
        out = graph.get(state)
        if terrain.cracks and state != origin and terrain.breaks(state[0], state[1]):
            continue                               # the ice breaks under that step (WP7.78)
        if out is None:
            out = graph[state] = _steps_out(terrain, state)
        e = state[2]
        for new, entered in out:
            if isinstance(entered, SlopePath):
                if bodies and any(t in bodies for t in entered):
                    # someone on the ride's way: where it ends with them there (not cached)
                    sm = slope_press(terrain, (state[0], state[1]), e % HELD, entered.direction, held=e >= HELD)
                    if not sm:
                        continue
                    if entered.held:
                        if not sm.holds:
                            continue
                        new = (sm.reached[0], sm.reached[1], sm.held_elevation + HELD)
                    else:
                        new = (sm.end[0], sm.end[1], sm.elevation)
                        if new == state:
                            continue
                if new not in dist:
                    dist[new] = steps
                    queue.append(new)
                continue
            if isinstance(entered, SlidePath):
                if not jumps and abs(entered[0][0] - state[0]) + abs(entered[0][1] - state[1]) == 2:
                    continue
                if bodies and any(t in bodies for t in entered):
                    # someone on the slide's way: where it ends with them there (a rare case, not cached)
                    first = entered[0]
                    levels = bodies.get(first)
                    if levels is not None and (e == 0 or any(v == 0 or v == e for v in levels)):
                        continue
                    sl = slide(terrain, first, next_elevation(terrain, first, e), entered.going)
                    if sl is None:
                        continue
                    new = (sl.end[0], sl.end[1], sl.elevation)
                if new not in dist:
                    dist[new] = steps
                    queue.append(new)
                continue
            if new in dist or not jumps and abs(entered[0] - state[0]) + abs(entered[1] - state[1]) == 2:
                continue
            levels = bodies.get(entered)
            if levels is not None:
                if terrain.lands(entered[0], entered[1], e):
                    if any(v in (0, 3) for v in levels):        # a landing: anyone on level 0 or 3 (WP7.69)
                        continue
                elif e == 0 or any(v == 0 or v == e for v in levels):
                    continue
            dist[new] = steps
            queue.append(new)
    if not held and any(s[2] >= HELD for s in dist):
        return {s: v for s, v in dist.items() if s[2] < HELD}      # the pad held on a slope is no place (WP7.63)
    return dist


def _steps_out(terrain: Terrain, state: tuple[int, int, int]) -> list[tuple[tuple[int, int, int], tuple[int, int]]]:
    """(state after, tile that must be free of people) of each step ``plan`` may take from
    ``state``, people aside."""
    x, y, e = state
    out = []
    held = e >= HELD
    if held:
        e -= HELD
    here_cls, here_press = terrain.tile(x, y, e)
    for d in ORDER:
        if terrain.biking:
            sm = slope_press(terrain, (x, y), e, d, held=held, people=False)
            if sm is not False:
                if sm is not None:
                    if sm.end != sm.start or held:
                        out.append(((sm.end[0], sm.end[1], sm.elevation), SlopePath(sm.tiles, d, False)))
                    if sm.holds:
                        out.append(((sm.reached[0], sm.reached[1], sm.held_elevation + HELD),
                                    SlopePath(sm.held_tiles, d, True)))
                continue
            if held:
                continue
        if here_cls == PRESS_WARP and here_press == d:
            continue                                      # never take an exit mat on the way
        dx, dy = DIRECTIONS[d]
        n = (x + dx, y + dy)
        if not terrain.inside(*n):
            continue
        cls = terrain.tile(n[0], n[1], e)[0]
        if cls in _LEDGE_DIR:
            if _LEDGE_DIR[cls] != d:
                continue
            n = (n[0] + dx, n[1] + dy)
            if not terrain.inside(*n) or terrain.tile(n[0], n[1], e)[0] not in _STAND:
                continue
        elif cls not in _STAND or terrain.closed((x, y), d):
            continue
        e2 = next_elevation(terrain, n, e)
        sl = _onto(terrain, n, d, e2, False) \
            if terrain.spin(*n) is not None or terrain.ice(*n) == ICE or terrain.falls(*n) else False
        if sl is None:
            continue
        if sl:
            out.append(((sl.end[0], sl.end[1], sl.elevation), SlidePath(sl.tiles, d)))
            continue
        out.append(((n[0], n[1], e2), n))
    return out


steps_out = _steps_out


class SlidePath(tuple):
    """The ``entered`` of a step of ``_steps_out`` that slides (WP7.60): every tile the slide goes over, the
    spinning arrow first, computed with nobody in the way. Someone standing on one of them changes where the
    slide ends (``distances`` slides again), so each must be checked, not only the first. ``going``: the way of the
    press, which is the slide's on ice (WP7.78)."""
    going: str | None = None

    def __new__(cls, tiles, going: str | None = None):
        self = super().__new__(cls, tiles)
        self.going = going
        return self


class SlopePath(SlidePath):
    """The ``entered`` of a slope press of ``_steps_out`` (WP7.63): every tile it goes over, computed with nobody in
    the way, the press's ``direction`` and whether the step keeps the pad ``held``. ``distances`` rides again when
    someone stands on one of them."""

    def __new__(cls, tiles, direction: str, held: bool):
        self = super().__new__(cls, tiles)
        self.direction, self.held = direction, held
        return self


def step_tiles(entered) -> tuple[tuple[int, int], ...]:
    """The tiles a step of ``_steps_out`` needs free of people: the tile entered, or a slide's tiles."""
    return tuple(entered) if isinstance(entered, SlidePath) else (entered,)


@dataclass(frozen=True)
class Way:
    """What ``plan`` would find for one target, read off ``distances``: the walk's length in
    presses (``len(plan(...).steps)``), where the player stands at the end and, for a warp, the
    direction of the last press (made from ``stand``)."""
    steps: int
    stand: tuple[int, int]
    press: str | None = None


class Distances:
    """``distances`` from one start, with the walk length to each tile (any level) at hand."""

    def __init__(self, terrain: Terrain, start: tuple[int, int], elevation: int, graph: dict | None = None):
        self.terrain, self.start, self.elevation = terrain, start, elevation
        self.strength = False           # Strength is in use on the map now (set by ``explore.WayReader``, WP7.78)
        self._graph = graph
        every = distances(terrain, start, elevation, graph, held=True)
        self.states = {s: v for s, v in every.items() if s[2] < HELD}
        self.climbs: dict[tuple[int, int], tuple[int, int]] = {}
        """Cycling Road (WP7.63): each tile at the top of the map that a climb rides over into the next place
        (``edge_climb``): the presses of the shortest walk that does it, that climb included, and the level."""
        if terrain.biking:
            for (x, y, e), steps in every.items():
                if not (e >= HELD or terrain.slope(x, y) or terrain.slope(x, y - 1)):
                    continue
                c = climb_from(terrain, (x, y), e % HELD)
                if c is not None and c[0] == "edge" and c[1][1] == 0:
                    top = c[1]
                    if steps + 1 < self.climbs.get(top, (1 << 30, 0))[0]:
                        self.climbs[top] = (steps + 1, c[2])
        self._flat: dict[tuple[int, int], int] | None = None   # shortest walk with no ledge jumped, by tile
        self.tiles: dict[tuple[int, int], list[tuple[int, int]]] = {}
        """(steps, level) of each state, by tile, shortest first."""
        for (x, y, e), steps in self.states.items():
            self.tiles.setdefault((x, y), []).append((steps, e))
        for found in self.tiles.values():
            found.sort()
        for top, (steps, e) in self.climbs.items():
            # the top of a Cycling Road slope is reached (and seen) by riding over it into the next place, as an
            # edge tile walked onto (WP7.63): in ``tiles`` for what the exploration memory reaches, never stood on
            self.tiles.setdefault(top, [(steps - 1, e)])
        self._ways: dict[tuple[int, int], Way | None] = {}

    def way(self, target: tuple[int, int]) -> Way | None:
        """The shortest walk to ``target`` as ``plan`` judges it (``target_kind``: stand on it, go
        through it, or stand beside it); None when there is none or the target is off the map."""
        if target not in self._ways:
            self._ways[target] = self._way(target)
        return self._ways[target]

    def edge_way(self, tiles, side: str) -> Way | None:
        """The walk to a map edge: of its ``tiles`` the player can stand on, the nearest one from which the step over
        ``side`` is possible the way they arrive there (``Terrain.crosses``), else the nearest (WP7.84: the shortest
        walk to Route 21 ended on Cinnabar Island's (14,0), with water past it, beside two tiles with land)."""
        best = rank = None
        for t in tiles:
            way = self.way(t)
            if way is None or way.press is not None or way.stand != t:
                continue
            levels = [steps for steps, e in self.tiles.get(t, ()) if self.terrain.crosses(t, side, e)]
            if t in self.climbs:
                levels = [way.steps]               # a slope ridden over the top of the map (WP7.63)
            mine = (not levels, min(levels, default=way.steps))
            if best is None or mine < rank:
                best, rank = Way(mine[1], t), mine
        return best

    def _way(self, target: tuple[int, int]) -> Way | None:
        terrain, at = self.terrain, self.tiles
        goals = _goals(terrain, target, self.elevation,
                       terrain.ice(*target) == ICE and target not in at)
        if goals.kind == "off_map":
            return None
        if goals.kind == "arrive":
            found = at.get(target)
            return Way(found[0][0], target) if found else None
        best: Way | None = None
        if goals.kind == "beside":
            # as ``plan``: a walk with no ledge jumped to a tile beside it, when there is one
            if self._flat is None:
                self._flat = {}
                for (x, y, _), steps in distances(terrain, self.start, self.elevation, self._graph, jumps=False).items():
                    if (x, y) not in self._flat or steps < self._flat[(x, y)]:
                        self._flat[(x, y)] = steps
            for spot in goals.beside:
                steps = self._flat.get(spot)
                if steps is not None and (best is None or steps < best.steps):
                    best = Way(steps, spot)
            if best is not None:
                return best
            for spot in goals.beside:
                found = at.get(spot) if spot not in self.climbs else None
                if found and (best is None or found[0][0] < best.steps):
                    best = Way(found[0][0], spot)
            return best
        tx, ty = target
        if target in self.climbs:
            # a climb over the top of the map (WP7.63): the edge's way, as one walked onto then crossed (the
            # crossing press not counted, as for any edge)
            return Way(self.climbs[target][0] - 1, target)
        for steps, e in at.get(target, ()):                  # an exit mat or side stairs: stand on it
            cls, press = terrain.tile(tx, ty, e)
            if cls == PRESS_WARP and press is not None:
                best = Way(steps + 1, target, press)
                break
        for d in ORDER:                                     # a door (from below) or stairs: step in
            dx, dy = DIRECTIONS[d]
            src = (tx - dx, ty - dy)
            for steps, e in at.get(src, ()):
                here_cls, here_press = terrain.tile(src[0], src[1], e)
                if here_cls == PRESS_WARP and here_press == d:
                    continue
                cls, _ = terrain.tile(tx, ty, e)
                if cls not in (DOOR, STEP_WARP) or (cls == DOOR and d != "up") or terrain.closed(src, d) \
                        or terrain.blocked_by_body(tx, ty, e):
                    continue
                if best is None or steps + 1 < best.steps:
                    best = Way(steps + 1, src, d)
                break
        return best
