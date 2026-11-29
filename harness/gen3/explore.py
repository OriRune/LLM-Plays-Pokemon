"""Exploration memory (the ``exploration_map`` help switch) and novelty tokens, read from RAM.

``Explorer`` remembers, per map, what has been on the screen in this trial: the tiles of the
same 15 x 11 window ``tilemap.py`` renders, read at every settled reading (the adapter feeds it
the facts after each press, after each auto-advance press and at each observation), the tiles
the player has stood on, and the exits seen (doors, stairs and entrances, exit mats and side
stairs, and map edges that lead on). An exit learns where it leads only when the player goes
through it, and the exit the player arrives on learns where it came from. Each such record keeps
the map (``G.N``) with the name (``Exit.leads_key``, ``came_key``), which ``places.py`` follows for
``go_to``; a memory saved before WP7.8 has the names only and still loads.
It also remembers the people seen on each map and whether the player has talked to them.
``text(key, x, y)`` turns the memory of the current map into a compact block for the prompt
(about 80 to 165 estimated tokens in Pallet Town, Oak's lab, Route 1 and Viridian City without
the people line, which adds about 25 to 60 there and under 100 anywhere; bounded for any map
by ``MAX_CELLS``, ``MAX_EXITS``, ``MAX_PEOPLE`` and ``MAX_OTHER_MAPS``). Nothing here reads
RAM except ``map_size`` and ``read_people``, and nothing steps the emulator.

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
  So the model can recall that the lab had only the one door. Each place also gets a count of
  the people seen there but not talked to ("2 people not talked to"), if any.
- "People seen here" (WP7.5): every person, Pokémon or object with a script that has been on
  screen on this map (the ones the text map lists under "On screen:" and that the map's object
  templates give a script), by its ``localId``, so someone who walks around stays one person.
  Each with where it was last seen and whether the player has talked to it ("talked to" /
  "not talked to yet"; "checked" / "not checked yet" for objects), nearest first, at most
  ``MAX_PEOPLE``. People the game has removed (their object flag is set: a Poké Ball taken, a
  rival who left) are left out. "Talked to" means a script for that object started: the player
  pressed A at it (also across a counter), or a trainer saw the player and came over. The signal
  is ``gSelectedObjectEvent`` and ``gSpecialVar_LastTalked`` (see ``read_people``); bumping into
  someone, pressing A at a wall or a sign, and people a map script walks up to the player (Oak in
  the grass, the old man in Viridian City) do not count. A conversation already running in a
  loaded state does not count either. The first talk with each gives the novelty token
  ``talked:G.N:local id``.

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
    People seen here (where last seen), nearest first: fat man (12,18) talked to; woman (5,15) not talked to yet.
    Not seen yet: how far this place goes to the south and east.
    Other places you have been, latest first, with the exits seen there but not used yet: Route 1 (none); ...

Novelty tokens (``novelty_tokens``) are opaque strings for the stuck detector's area notice. They
are about ground, people, text and the story, never about the team's condition:

- ``stood:G.N:bx,by``: coarse blocks stood in (always ``NOVELTY_BLOCK`` tiles); ``map:G.N``.
- ``talked:G.N:id``: a person met for the first time (``Explorer.update``).
- ``text:<digest>`` of the on-screen text once printed, with every number replaced by ``#``, so a
  party menu, a quantity box or a price showing other numbers is not new text.
- From the progress tokens (``NOVELTY_PROGRESS``): ``party:N`` (the team grew), ``milestone:``,
  ``flags:N`` (an item ball taken, a trainer beaten, a story event) and ``vars:`` (story vars).
- ``item:<id>`` for each kind of item in the bag: an item never held before is new, more of one
  already held is not.
- In a battle only ``foe:<species>`` for each opposing battler: a species not met before.

Left out on purpose (WP4.8): ``exp:`` and ``level:`` (every battle won), money (every battle won,
every purchase), the bag's quantities (a Potion used), a digest of the party's HP, status and PP
(field poison takes 1 HP every few steps), and the battlers' HP and PP. With these in, a model
pacing ten tiles of grass and fighting now and then, or walking poisoned, was "fresh" on most
turns and never heard the notice (T1553 to 1845 and T1892 to 1912 of the Nov 29 run). Blocks
merely glimpsed at the edge of the view (the old ``seen:`` tokens) are not tokens either: they
let a model pacing along one corridor of a town look as if it met something new every few
turns (WP4.7).

A battle is not part of the area rule at all: the adapter gives the core no novelty set while
the mode is battle (``Observation.novelty`` None), and the ``foe:`` tokens and anything met on the
way into the battle come with the first observation after it.
"""
from __future__ import annotations

import hashlib
import math
import re
import struct
from dataclasses import dataclass, field
from typing import Any

from harness.gen3.tilemap import (
    ANOTHER_LEVEL,
    DIRECTIONS,
    DOOR,
    GRASS,
    OPEN,
    PLAYER,
    PRESS_WARP,
    STEP_WARP,
    TileMap,
    object_word,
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
MAX_PEOPLE = 6
"""People listed for the current map at most (nearest first)."""
MAX_UNTRIED_EXITS = 3
MAX_UNTRIED_PEOPLE = 2
"""Exits and people (of each kind) named in ``Explorer.untried_text``; the rest is counted."""

MEMORY_VERSION = 1
"""Unchanged by the people memory (WP7.5): a map saved without ``people`` simply has none."""

# struct MapHeader (include/global.fieldmap.h): const struct MapLayout *mapLayout at 0x00,
# const struct MapEvents *events at 0x04
HEADER_LAYOUT = 0x00
HEADER_EVENTS = 0x04
# struct MapLayout (include/global.fieldmap.h): s32 width at 0x00, s32 height at 0x04
LAYOUT_SIZE = 0x00
# struct MapEvents: u8 objectEventCount at 0x00; const struct ObjectEventTemplate *objectEvents at 0x04
EVENTS_OBJECT_COUNT = 0x00
EVENTS_OBJECTS = 0x04
# struct ObjectEventTemplate (0x18 bytes): u8 localId 0x00, u16 trainerType 0x0C (objUnion.normal),
# const u8 *script 0x10, u16 flagId 0x14
TEMPLATE_SIZE = 0x18
TEMPLATE_LOCAL_ID = 0x00
TEMPLATE_TRAINER_TYPE = 0x0C
TEMPLATE_SCRIPT = 0x10
TEMPLATE_FLAG = 0x14
# struct ObjectEvent (include/global.fieldmap.h), OBJECT_EVENTS_COUNT 16
OBJECT_EVENT_SIZE = 0x24
OBJECT_EVENTS_COUNT = 16
OBJ_ACTIVE = 0x00                # bit 0
OBJ_GRAPHICS_ID = 0x05
OBJ_LOCAL_ID = 0x08
OBJ_MAP_NUM = 0x09
OBJ_MAP_GROUP = 0x0A
OBJ_CURRENT = 0x10               # struct Coords16 currentCoords (map coordinates + MAP_OFFSET 7)
MAP_OFFSET = 7

SIDES = ("up", "down", "left", "right")
SIDE_WORDS = {"up": "north", "down": "south", "left": "west", "right": "east"}
OPPOSITE = {"up": "down", "down": "up", "left": "right", "right": "left"}

_WALKABLE = frozenset({OPEN, GRASS})
_UNKNOWN = object()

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
    leads_key: str | None = None
    """The map (``G.N``) the exit led to when used, with ``leads_to`` (its name). None in a
    memory saved before WP7.8 (``places.py`` then goes by the name if only one place has it)."""
    came_key: str | None = None
    """The map (``G.N``) the player came from when arriving on it, with ``came_from``."""

    def to_json(self) -> list[Any]:
        return [self.kind, self.direction, self.used, self.leads_to, self.came_from, self.leads_key, self.came_key]

    @classmethod
    def from_json(cls, data: list[Any]) -> "Exit":
        kind, direction, used, leads_to, came_from, *keys = data     # five items before WP7.8
        leads_key, came_key = (list(keys) + [None, None])[:2]
        return cls(kind, direction, bool(used), leads_to, came_from,
                   str(leads_key) if leads_key else None, str(came_key) if came_key else None)


@dataclass
class Person:
    """A person, Pokémon or object with a script that has been on screen, by its ``localId``."""
    word: str
    category: str            # "person", "pokemon" or "thing" (tilemap's categories)
    x: int
    y: int
    """Where it was last seen (people wander)."""
    talked: bool = False
    """The player talked to it (or checked it), or it stopped the player and spoke (a trainer)."""
    gone: bool = False
    """Its map object's flag is set: the game has removed it (taken, left). Not shown."""

    def to_json(self) -> list[Any]:
        return [self.word, self.category, self.x, self.y, self.talked, self.gone]

    @classmethod
    def from_json(cls, data: list[Any]) -> "Person":
        word, category, x, y, talked, gone = data
        return cls(str(word), str(category), int(x), int(y), bool(talked), bool(gone))

    def label(self) -> str:
        if self.category == "thing":
            state = "checked" if self.talked else "not checked yet"
        else:
            state = "talked to" if self.talked else "not talked to yet"
        return f"{self.word} ({self.x},{self.y}) {state}"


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
    people: dict[int, Person] = field(default_factory=dict)
    """By ``localId``."""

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
            "people": [[lid, *p.to_json()] for lid, p in sorted(self.people.items())],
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
        for lid, *rest in data.get("people", ()):     # absent in memories from before WP7.5
            m.people[int(lid)] = Person.from_json(rest)
        return m


@dataclass(frozen=True)
class PeopleReading:
    """What RAM says about the people of the current map at one reading (``read_people``)."""
    key: str
    """The map (``G.N``) the reading is about."""
    scripted: frozenset[int]
    """Local ids of the map's objects that have a script (others cannot be talked to)."""
    removed: frozenset[int]
    """Local ids whose object flag is set: the game has removed them."""
    talking: int | None
    """Local id of the object an interaction script is running for right now, else None."""
    talking_at: tuple[int, int, str, str] | None = None
    """(x, y, word, category) of that object."""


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


_TEMPLATE_CACHE: dict[int, tuple[tuple[int, bool, int], ...]] = {}


def _templates(bridge, events: int) -> tuple[tuple[int, bool, int], ...]:
    """(localId, has a script, flagId) of each object template of a map (ROM data, cached by
    the address of the map's events)."""
    cached = _TEMPLATE_CACHE.get(events)
    if cached is None:
        count = bridge.read8(events + EVENTS_OBJECT_COUNT)
        data = bridge.read_range(bridge.read32(events + EVENTS_OBJECTS), count * TEMPLATE_SIZE) if count else b""
        cached = tuple(
            (data[i * TEMPLATE_SIZE + TEMPLATE_LOCAL_ID],
             struct.unpack_from("<I", data, i * TEMPLATE_SIZE + TEMPLATE_SCRIPT)[0] != 0,
             struct.unpack_from("<H", data, i * TEMPLATE_SIZE + TEMPLATE_FLAG)[0])
            for i in range(count))
        _TEMPLATE_CACHE[events] = cached
    return cached


def read_people(bridge, profile, reader, key: str) -> PeopleReading:
    """The people part of one reading of map ``key`` (``G.N``, the player's map). ``reader``
    is a ``harness.gen3.reader.Reader`` (for flags). Reads RAM only.

    The interaction signal (pret src/field_control_avatar.c, src/battle_setup.c): every frame
    the player has control, ``ProcessPlayerFieldInput`` sets ``gSelectedObjectEvent`` to 0
    (``ResetFacingNpcOrSignpostVars``). A press of A at an object
    (``GetInteractedObjectEventScript``, also across a counter) and a trainer who has seen the
    player (``ConfigureAndSetUpOneTrainerBattle``) set it to that object's index and
    ``gSpecialVar_LastTalked`` to its ``localId``, then a script runs with the field locked.
    So while that object's index is selected and its local id is the last talked, a script
    for it is running. Signs and other background events never set them."""
    sym = profile.symbol
    events = bridge.read32(sym("gMapHeader") + HEADER_EVENTS)
    scripted, removed = set(), set()
    for lid, has_script, flag in _templates(bridge, events):
        if has_script:
            scripted.add(lid)
        if flag and reader.flag(flag):
            removed.add(lid)
    selected = bridge.read8(sym("gSelectedObjectEvent"))
    talking = talking_at = None
    if 0 < selected < OBJECT_EVENTS_COUNT:
        last = bridge.read16(sym("gSpecialVar_LastTalked"))
        obj = bridge.read_range(sym("gObjectEvents") + selected * OBJECT_EVENT_SIZE, OBJECT_EVENT_SIZE)
        group, num = (int(v) for v in key.split("."))
        if obj[OBJ_ACTIVE] & 1 and obj[OBJ_LOCAL_ID] == last and (obj[OBJ_MAP_GROUP], obj[OBJ_MAP_NUM]) == (group, num):
            talking = last
            x, y = (v - MAP_OFFSET for v in struct.unpack_from("<hh", obj, OBJ_CURRENT))
            talking_at = (x, y, *object_word(bridge, profile, obj[OBJ_GRAPHICS_ID]))
    return PeopleReading(key, frozenset(scripted), frozenset(removed), talking, talking_at)


class Explorer:
    """The exploration memory of one trial. See the module docstring."""

    def __init__(self) -> None:
        self.maps: dict[str, MapMemory] = {}
        self.visits = 0
        self._last: tuple[str, int, int] | None = None
        """Map key and position at the last reading, for telling which exit was used."""
        self._arrival: tuple[str, int, int, str, str | None, str | None] | None = None
        """(map, x, y, came from, travel direction, came from's key) waiting for the map's first
        tile read."""
        self._talking: Any = _UNKNOWN
        """``PeopleReading.talking`` at the last reading (unknown after a jump)."""

    # --- updating ------------------------------------------------------------------

    def reset(self) -> None:
        self.__init__()

    def forget_position(self) -> None:
        """The game jumped (a state was loaded): the next map change is not an exit used, and
        a conversation running in the loaded state is not one the player started."""
        self._last = None
        self._arrival = None
        self._talking = _UNKNOWN

    def update(self, key: str, name: str, x: int, y: int, tm: TileMap | None,
               size: tuple[int, int] | None, button: str | None,
               people: PeopleReading | None = None) -> set[str]:
        """One settled reading: the map ``key`` (``G.N``) and its ``name``, the player's tile,
        the tile map if the field is on screen (with the map's ``size``), the direction
        pressed since the previous reading (``up``... or None) and what RAM says about the
        map's people (``read_people``). Returns the novelty tokens of people met for the
        first time (``talked:G.N:local id``)."""
        last, self._last = self._last, (key, x, y)
        moved = last is not None and last[0] != key
        if moved:
            source = self.maps.get(last[0])
            direction = button if button in DIRECTIONS else None
            if source is not None:
                self._depart(source, last[1], last[2], direction, name, key)
            self._arrival = (key, x, y, source.name if source is not None else "", direction,
                             source.key if source is not None else None)
        tiles = tm if tm is not None and tm.map_id == _map_id(key) and size is not None else None
        talking_before = self._talking
        if people is not None:
            self._talking = people.talking if people.key == key else None
        m = self.maps.get(key)
        if m is None:
            if tiles is None:
                return set()      # nothing of this map on screen yet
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
        if people is None or people.key != key:
            return set()
        return self._meet(m, tiles, people, talking_before)

    def _meet(self, m: MapMemory, tm: TileMap | None, people: PeopleReading, talking_before) -> set[str]:
        """Remember who is on screen; mark the one a conversation has just started with."""
        if tm is not None:
            for t in tm.things:
                if t.local_id < 0 or t.local_id not in people.scripted:
                    continue
                word = t.word.removesuffix(ANOTHER_LEVEL)
                p = m.people.get(t.local_id)
                if p is None:
                    m.people[t.local_id] = Person(word, t.category, t.x, t.y)
                else:
                    p.word, p.category, p.x, p.y = word, t.category, t.x, t.y
        for lid, p in m.people.items():
            p.gone = lid in people.removed
        lid = people.talking
        # Only the start of a conversation counts (the reading before showed none, or another
        # one), and never one already running when a state was loaded.
        if lid is None or talking_before is _UNKNOWN or talking_before == lid:
            return set()
        p = m.people.get(lid)
        if p is None:
            if people.talking_at is None:
                return set()
            px, py, word, category = people.talking_at
            p = m.people[lid] = Person(word, category, px, py)
        if p.talked:
            return set()
        p.talked = True
        return {f"talked:{m.key}:{lid}"}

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

    def _depart(self, m: MapMemory, x: int, y: int, direction: str | None, to: str, to_key: str | None = None) -> None:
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
            chosen.leads_key = to_key

    def _arrive(self, m: MapMemory) -> None:
        _, x, y, came_from, direction, came_key = self._arrival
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
            found.came_key = came_key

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
        lines += _people_lines(m, x, y)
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
                    shown += more
                else:
                    shown = "none"
                waiting = sum(1 for p in o.people.values() if not p.gone and not p.talked and p.category != "thing")
                if waiting:
                    shown += f"; {waiting} {'person' if waiting == 1 else 'people'} not talked to"
                parts.append(f"{short(o.name)} ({shown})")
            more = len(others) - MAX_OTHER_MAPS
            tail = f"; and {more} more" if more > 0 else ""
            lines.append("Other places you have been, latest first, with the exits seen there but not used yet: "
                         + "; ".join(parts) + tail + ".")
        return "\n".join(lines)

    def untried_text(self, key: str, x: int, y: int) -> str | None:
        """What the memory holds as not tried yet in map ``key`` (the player at (x, y)), in at
        most three plain sentences: exits seen and not used, people and things on screen once
        and not talked to or checked, and sides of the map the screen has never reached.
        Nearest first, at most ``MAX_UNTRIED_EXITS`` exits and ``MAX_UNTRIED_PEOPLE`` people
        named. None when there is nothing to name (or nothing of this map was on screen).
        Built from the same memory as ``text``, so it never says more than the exploration map."""
        m = self.maps.get(key)
        if m is None or not m.seen:
            return None
        sentences: list[str] = []
        groups = [g for g in _groups(m) if not g.used and not g.came_from]
        groups.sort(key=lambda g: (min(abs(t[0] - x) + abs(t[1] - y) for t in g.tiles), g.tiles[0][1], g.tiles[0][0]))
        if groups:
            named = [g.untried_label() for g in groups[:MAX_UNTRIED_EXITS]]
            if len(groups) > len(named):
                named.append(f"{len(groups) - len(named)} more further away")
            sentences.append("Not tried yet here: " + _and(named) + ".")
        people = sorted((p for p in m.people.values() if not p.gone and not p.talked),
                        key=lambda p: (abs(p.x - x) + abs(p.y - y), p.y, p.x))
        for category, verb in (("person", "talked to"), ("thing", "checked")):
            group = [p for p in people if (p.category == "thing") == (category == "thing")]
            if not group:
                continue
            named = [f"the {p.word} at ({p.x},{p.y})" for p in group[:MAX_UNTRIED_PEOPLE]]
            more = len(group) - len(named)
            if more > 0:
                named.append(f"{more} more")
            subject = _and(named)
            sentences.append(f"{subject[0].upper()}{subject[1:]} {'has' if len(named) == 1 else 'have'} not been {verb}.")
        unseen = [SIDE_WORDS[s] for s in SIDES if s not in m.edges]
        if unseen:
            sentences.append(f"How far this place goes to the {_and(unseen)} has not been seen.")
        return " ".join(sentences) or None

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
                    mine.leads_key = mine.leads_key or e.leads_key
                    mine.came_key = mine.came_key or e.came_key
            for lid, p in saved.people.items():
                mine = m.people.get(lid)
                if mine is None:
                    m.people[lid] = p
                else:
                    mine.talked = mine.talked or p.talked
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

    def untried_label(self) -> str:
        """The exit as part of a sentence: ``the door at (36,19)``."""
        if self.kind == K_EDGE:
            return "the way on past the " + self.label()
        x = str(self.tiles[0][0])
        y = str(self.tiles[0][1])
        word = {K_DOOR: "door", K_ENTRANCE: "stairs or entrance", K_MAT: "exit mat", K_STAIRS: "stairs"}[self.kind]
        return f"the {word} at ({x},{y})"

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


def _people_lines(m: MapMemory, px: int, py: int) -> list[str]:
    people = sorted((p for p in m.people.values() if not p.gone),
                    key=lambda p: (abs(p.x - px) + abs(p.y - py), p.y, p.x))
    if not people:
        return []
    shown = people[:MAX_PEOPLE]
    head = "People seen here" if all(p.category != "thing" for p in shown) else "People and things seen here"
    text = f"{head} (where last seen), nearest first: " + "; ".join(p.label() for p in shown)
    if len(people) > len(shown):
        text += f"; and {len(people) - len(shown)} more further away"
    return [text + "."]


# --- novelty ------------------------------------------------------------------------

def _digest(text: str) -> str:
    return hashlib.blake2b(text.encode("utf-8", "surrogatepass"), digest_size=6).hexdigest()


NOVELTY_PROGRESS = ("map:", "party:", "milestone:", "flags:", "vars:")
"""The progress tokens that are novelty too (see the module docstring for those left out)."""
_NUMBER = re.compile(r"\d+")


def novelty_tokens(facts, tm: TileMap | None, size: tuple[int, int] | None) -> set[str]:
    """Opaque tokens describing what this reading shows; see the module docstring."""
    if facts.mode == "battle":
        battle = facts.battle
        if battle is None:
            return set()
        return {f"foe:{b.species_id}" for b in battle.battlers if b.side == "opponent" and b.species_id}
    s = facts.snapshot
    key = f"{s.map_group}.{s.map_num}"
    tokens = {t for t in facts.progress if t.startswith(NOVELTY_PROGRESS)}
    tokens.add(f"map:{key}")
    if facts.progress:          # empty on a lag frame, when the bag may be half-written
        tokens.update(f"item:{it.item_id}" for pocket in s.bag.values() for it in pocket)
    n = NOVELTY_BLOCK
    if facts.mode == "overworld":
        tokens.add(f"stood:{key}:{s.x // n},{s.y // n}")
    ms = facts.mode_state
    if ms.text is not None and not ms.text_printing:
        tokens.add("text:" + _digest(_NUMBER.sub("#", ms.text)))
    return tokens
