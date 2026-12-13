"""What the current place still holds that the exploration lists did not know (WP7.79): a floor switch seen and not
pressed, and ground open when the player last walked over it and blocked now.

The GPT-6 Luna game of Dec 13, 2026 (``runs/20261213-115037_gpt-6-luna_resume_full``) was told "Nothing left here. In
Route 21 - North (7 exits away, ...): ground not walked near (13,1)." on 588 of its 834 Victory Road 1F prompts of
T47752 to T48711, with the floor switch (20,16) on its map and not pressed and (12,14..15), open until T47513, blocked
again; at T48345 it left the boulders for Route 21 (41 turns, boulders reset). ``read_left`` gives both, for:

- the exploration target (``explore._Finder.left_here``, class 6, before another place): "Left here: the floor switch
  at (20,16) is not pressed; (12,14..15) are blocked now and were open until 1187 turns ago.";
- the untried list, whose "Elsewhere, nearest first" is not given while that target holds.

The claim lines' "No side, exit or part of it is left untried there" names what it checked and stays as it is.

Only what the player has seen or done: a switch tile that was on the screen, whether the var its script sets is set now
(``tilemap.switch_pressed``), ground the player could walk (``Explorer.regions``) whose blocks refuse a step now, and,
once it has happened, what opened in the act a switch was pressed in (``Explorer.note_switches``). Never what a switch
is for, how it is pressed or where to go (rule 8).

Left out, so that nothing holds the line that the player has no use for:

- a switch with a boulder on it (the Tanoby Key's boulders stand on their switches for good once it is solved, while
  its vars are set to 0 at every load), and one that no walk reaches even with every boulder gone;
- a switch whose press opened ground that is all open now;
- ground that does not lie between here and ``MIN_PART_TILES`` tiles or more that the player could walk to and cannot
  now, or whose far side the ways used reach anyway.

What is left over holds the target for ``TARGET_ACTS`` acts in which nothing about it changed. Every push of a boulder, a
switch pressed and ground opened or closed is another state (``LeftHere.state``) and starts the count again; a state
that ran out stays set aside until it changes, and the line then names another place, with what is left here said first.
Read-only; never steps the emulator."""
from __future__ import annotations

import copy
import zlib
from dataclasses import dataclass

from harness.gen3.ground import MAX_GROUPS, _blocked, _run_label, _runs, tiles_text
from harness.gen3.tilemap import DIRECTIONS, switch_pressed

MAX_SWITCHES = 3
"""Floor switches named in a line; the rest are counted."""


@dataclass
class SwitchSeen:
    """A floor switch that went down while the player watched (``MapMemory.switches``)."""

    act: int
    """The act it last went down in."""
    opened: tuple[tuple[int, int], ...] = ()
    """The ground that opened in that act."""


@dataclass(frozen=True)
class LeftHere:
    switches: tuple[tuple[tuple[int, int], int | None, tuple[tuple[int, int], ...]], ...]
    """(tile, act it was last pressed in, the ground that opened then) of each switch not pressed, in reading order."""
    closed: tuple[tuple[tuple[int, int], ...], ...]
    """The tiles of each stretch of ground closed now, in reading order."""
    until: int | None
    """The act of the last reading in which the player could walk over them."""
    state: int
    """A digest of what is left and of where the boulders stand."""
    tile: tuple[int, int]
    """The tile a walk reaches nearest to it."""

    def words(self, now: int) -> str:
        """"the floor switch at (20,16) is not pressed; (12,14..15) are blocked now and were open until 1187 turns
        ago", at act ``now``."""
        out = []
        plain = [t for t, act, opened in self.switches if act is None or not opened]
        told = [(t, act, opened) for t, act, opened in self.switches if act is not None and opened]
        if plain:
            labels = [f"({x},{y})" for x, y in plain[:MAX_SWITCHES]]
            if len(plain) > MAX_SWITCHES:
                labels.append(f"{len(plain) - MAX_SWITCHES} more")
            many = len(plain) > 1
            named = labels[0] if not many else ", ".join(labels[:-1]) + " and " + labels[-1]
            out.append(f"the floor switch{'es' if many else ''} at {named} {'are' if many else 'is'} not pressed")
        for (x, y), act, opened in told[:MAX_SWITCHES]:
            runs = _runs(list(opened))
            where = ", ".join(_run_label(r) for r in runs[:MAX_GROUPS]) + (" and more" if len(runs) > MAX_GROUPS else "")
            out.append(f"the floor switch at ({x},{y}) is not pressed (when it was pressed, {_ago(now, act)}, {where} opened)")
        if self.closed:
            tiles = [t for g in self.closed for t in g]
            out.append(f"{tiles_text(tiles, 'blocked')} and {'was' if len(tiles) == 1 else 'were'} open until "
                       f"{_ago(now, self.until)}")
        return "; ".join(out)


def _ago(now: int, act: int) -> str:
    n = max(0, now - act)
    return "this turn" if n == 0 else f"{n} {'turn' if n == 1 else 'turns'} ago"


def _beside(t: tuple[int, int]):
    return ((t[0] + dx, t[1] + dy) for dx, dy in DIRECTIONS.values())


def _groups(tiles: set[tuple[int, int]]) -> list[set[tuple[int, int]]]:
    out, rest = [], set(tiles)
    while rest:
        todo, group = [rest.pop()], set()
        while todo:
            t = todo.pop()
            group.add(t)
            for n in _beside(t):
                if n in rest:
                    rest.discard(n)
                    todo.append(n)
        out.append(group)
    return out


class _SwitchTiles:
    """The floor switches (``MB_STRENGTH_BUTTON``) of the current map that were on the screen, for
    ``switch_pressed``, which asks only of the tiles the map's coord events sit on."""

    def __init__(self, m, grid):
        self.seen, self.grid = m.seen, grid
        self.button = getattr(getattr(grid, "mb", None), "strength_button", None)

    def __contains__(self, t) -> bool:
        return self.button is not None and t in self.seen and self.grid.behavior(*t) == self.button


def _closed_ground(ex, m, at, reach, blocks) -> tuple[list[set[tuple[int, int]]], int | None]:
    """(the stretches of ground the player could walk over that are blocked now and keep them from ground they
    could walk to then, the act of the last reading with them open)."""
    from harness.gen3 import parts as _parts          # parts imports explore's vocabulary; kept local
    book = ex.parts
    if book is None or not hasattr(book, "raw"):
        return [], None
    found: list[set[tuple[int, int]]] = []
    until = None
    reached = None
    for tiles, act in reversed(ex._regions_of(m.key)):
        if not tiles - reach:
            continue
        closed = {t for t in tiles if t[1] < len(blocks) and t[0] < len(blocks[t[1]]) and _blocked(blocks[t[1]][t[0]])}
        lost = tiles - closed - reach
        if not closed or len(lost) < _parts.MIN_PART_TILES:
            continue
        mp = book.of(m.key)
        if mp is not None:            # what the ways used reach another way is not lost
            if reached is None:
                reached = set(_parts._guide(ex).reached_parts(m.key).get(m.key, {}))
            lost = {t for t in lost if mp.part_of(t) not in reached}
        for group in _groups(closed):
            edge = {n for t in group for n in _beside(t)}
            if edge & reach and edge & lost and not any(group & g for g in found):
                found.append(group)
                until = act if until is None else max(until, act)
        if found:
            break                     # the latest ground that was joined: an older reading says nothing newer
    return found, until


def read_left(bridge, profile, ex, key: str, at: tuple[int, int], ways) -> LeftHere | None:
    """What is left in map ``key`` (the current one) with the player at ``at``, or None. ``ex``: the ``Explorer``;
    ``ways``: the planner's walks from there (``explore.WayReader``)."""
    m = ex.maps.get(key)
    if m is None or ways is None:
        return None
    reach = set(ways.tiles)
    grid = getattr(ways.terrain, "grid", None)
    blocks = getattr(grid, "blocks", None)
    if blocks is None:
        return None
    objects = getattr(ex.parts, "objects", None)
    boulders = tuple(sorted(now for now, _ in objects.boulders(key).values())) if hasattr(objects, "boulders") else ()
    switches = []
    off = [t for t, on in switch_pressed(bridge, profile, _SwitchTiles(m, grid)).items() if not on and t not in boulders]
    if off and not all(t in reach for t in off):
        reach_past = reach | set(_without_boulders(ways).tiles)
        off = [t for t in off if t in reach_past]
    for t in sorted(off, key=lambda t: (t[1], t[0])):
        seen = m.switches.get(t)
        act, opened = (seen.act, seen.opened) if seen is not None else (None, ())
        if opened and not any(_blocked(blocks[y][x]) for x, y in opened):
            continue
        switches.append((t, act, opened))
    closed, until = _closed_ground(ex, m, at, reach, blocks)
    if not switches and not closed:
        return None
    closed = tuple(sorted((tuple(sorted(g, key=lambda t: (t[1], t[0]))) for g in closed), key=lambda g: (g[0][1], g[0][0])))
    state = zlib.crc32(repr((sorted(t for t, _, _ in switches), closed, boulders)).encode())
    aims = [t for t, _, _ in switches] or [t for g in closed for t in g]
    stand = [t for t in reach if (e := m.exits.get(t)) is None or e.kind == "edge"] or [at]
    tile = min(stand, key=lambda t: (min(abs(t[0] - x) + abs(t[1] - y) for x, y in aims), t[1], t[0]))
    return LeftHere(tuple(switches), closed, until, state, tile)


def _without_boulders(ways):
    """The walks with no boulder standing anywhere: one in a corridor can be pushed along it."""
    from harness.gen3.pathfind import BOULDER_GFX, Distances
    terrain = copy.copy(ways.terrain)
    terrain.bodies = tuple(b for b in ways.terrain.bodies if b.gfx != BOULDER_GFX)
    return Distances(terrain, ways.start, ways.elevation, ways._graph)
