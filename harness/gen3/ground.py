"""Ground that a script opened or closed (WP7.65), for the result line.

A map script can change the current map's blocks (``setmetatile``, ``MapGridSetMetatileIdAt`` in src/fieldmap.c):
a boulder pushed onto one of Victory Road's floor switches runs the map's ``FloorSwitch`` script, which turns a
rock barrier into floor (data/maps/VictoryRoad_*/scripts.inc); the Pokémon Mansion's statues open and close gates;
a map's ``OnLoad`` script sets them again on every entry. Entering Route 23 resets every Victory Road switch var
(``Route23_OnTransition``), so the barriers are closed again on the next visit. Before WP7.65 nothing said so: the
result of the push was only "Pushed the boulder from (3,19) to (2,19).", and the Codex Terra game of Dec 9, 2026
(``runs/20261209-033028_gpt-6.1-terra_resume_full``, 1,200 turns in Victory Road) solved 1F eleven times.

Two sentences, both from RAM only, both about passability (the collision bits of each block, ``MAPGRID_COLLISION_MASK``;
a change of picture alone, the elevator's window, Cut grass, is not one):

* ``changed_sentence``: after an act that stayed on one map, the tiles whose collision changed between the act's
  first and last readings: "The ground changed here: (13,10..11) are open now." A boulder is an object, not a block,
  so a push alone changes nothing here.
* ``since_sentence``: on entering a map, the tiles whose collision differs from the blocks the game held when the
  player was last there (``parts.ObjectState.remembered``, the exploration sidecar's ``live_blocks``, WP7.64):
  "Since you were last here, (12,14..15) are blocked now." Nothing when the memory holds no record of the map
  (never seen, or a sidecar from before WP7.65 that left out maps whose blocks were the layout's).

Neither says why, nor what a switch does (rule 8). Read-only; never steps the emulator.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

from harness.gen3.reader import SB1_LOCATION
from harness.gen3.tilemap import COLLISION_MASK, COLLISION_SHIFT, MAP_OFFSET, map_on_screen

GROUND_CELLS_MAX = 0x4000
"""At most this many VMap cells are read (as ``parts.LIVE_GRID_CELLS``)."""
MAX_GROUPS = 4
"""Runs of tiles a sentence lists; the rest are counted ("and 3 more tiles")."""


@dataclass(frozen=True)
class Ground:
    """The current map's blocks as the game holds them (``VMap``, the map's own rows and columns only)."""

    key: str
    rows: tuple[tuple[int, ...], ...]


def read_ground(bridge, profile, mode_state=None) -> Ground | None:
    """The current map's blocks now, or None when the field map is not what the screen shows (a battle, a menu,
    a warp: the grid may be half loaded) or the save block is not set up."""
    try:
        if not map_on_screen(bridge, profile, mode_state):
            return None
    except Exception:  # noqa: BLE001 - before the world exists (the new-game intro)
        return None
    sym = profile.symbol
    sb1 = bridge.read32(sym("gSaveBlock1Ptr"))
    if sb1 >> 24 != 0x02:
        return None
    group, num = struct.unpack("<bb", bridge.read_range(sb1 + SB1_LOCATION, 2))
    xs, ys, grid = struct.unpack("<iiI", bridge.read_range(sym("VMap"), 12))
    width, height = xs - 15, ys - 14             # VMap.Xsize = width + 15 (include/fieldmap.h)
    if width <= 0 or height <= 0 or xs * height > GROUND_CELLS_MAX or not grid:
        return None
    cells = bridge.read_range(grid + 2 * MAP_OFFSET * xs, 2 * xs * height)
    rows = tuple(struct.unpack_from(f"<{width}H", cells, 2 * (j * xs + MAP_OFFSET)) for j in range(height))
    return Ground(f"{group}.{num}", rows)


def _blocked(block: int) -> bool:
    return bool((block >> COLLISION_SHIFT) & COLLISION_MASK)


def changes(old, new) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """(tiles open now, tiles blocked now): the tiles whose collision differs between two sets of rows of one
    map; nothing when their sizes differ."""
    if old is None or new is None or len(old) != len(new) or any(len(a) != len(b) for a, b in zip(old, new)):
        return [], []
    opened, closed = [], []
    for y, (a, b) in enumerate(zip(old, new)):
        if a == b:
            continue
        for x, (p, q) in enumerate(zip(a, b)):
            if _blocked(p) != _blocked(q):
                (closed if _blocked(q) else opened).append((x, y))
    return opened, closed


def _runs(tiles: list[tuple[int, int]]) -> list[list[tuple[int, int]]]:
    """The tiles as straight runs: along rows or along columns, whichever needs fewer."""
    def along(rows: bool) -> list[list[tuple[int, int]]]:
        key = (lambda t: (t[1], t[0])) if rows else (lambda t: (t[0], t[1]))
        out: list[list[tuple[int, int]]] = []
        for t in sorted(tiles, key=key):
            last = out[-1][-1] if out else None
            if last is not None and ((rows and last[1] == t[1] and last[0] + 1 == t[0])
                                     or (not rows and last[0] == t[0] and last[1] + 1 == t[1])):
                out[-1].append(t)
            else:
                out.append([t])
        return out
    by_row, by_col = along(True), along(False)
    runs = by_col if len(by_col) < len(by_row) else by_row
    return sorted(runs, key=lambda r: (r[0][1], r[0][0]))


def _run_label(run: list[tuple[int, int]]) -> str:
    """``(13,10..11)`` down a column, ``(10..12,148)`` along a row, ``(4,7)`` alone (as ``explore._tiles_label``)."""
    (x0, y0), (x1, y1) = run[0], run[-1]
    if len(run) == 1:
        return f"({x0},{y0})"
    return f"({x0},{y0}..{y1})" if x0 == x1 else f"({x0}..{x1},{y0})"


def tiles_text(tiles: list[tuple[int, int]], state: str) -> str:
    """``(13,10..11) are open now``, ``(5,5) is blocked now``, ``(1,1), (3,4..6) and 7 more tiles are ...``."""
    runs = _runs(tiles)
    shown = runs[:MAX_GROUPS]
    labels = [_run_label(r) for r in shown]
    rest = sum(len(r) for r in runs[MAX_GROUPS:])
    if rest:
        labels.append(f"{rest} more tile{'s' if rest > 1 else ''}")
    words = labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]
    return f"{words} {'is' if len(tiles) == 1 else 'are'} {state} now"


def _both(opened, closed) -> str | None:
    parts = ([tiles_text(opened, "open")] if opened else []) + ([tiles_text(closed, "blocked")] if closed else [])
    return ", and ".join(parts) if parts else None


def changed_sentence(start: Ground | None, end: Ground | None) -> str | None:
    """"The ground changed here: (13,10..11) are open now." for an act that began and ended on the field of one
    map, else None."""
    if start is None or end is None or start.key != end.key:
        return None
    words = _both(*changes(start.rows, end.rows))
    return f"The ground changed here: {words}." if words else None


def since_sentence(old, end: Ground | None) -> str | None:
    """"Since you were last here, (12,14..15) are blocked now." for the map just entered, ``old`` being the rows
    the game held when the player was last on it, else None."""
    if old is None or end is None:
        return None
    words = _both(*changes(old, end.rows))
    return f"Since you were last here, {words}." if words else None


_MISSING = object()


class GroundWatch:
    """The executor's reading of the current map's blocks around each act (WP7.65).

    ``memory`` is where the blocks each map had when last seen are kept: ``parts.ObjectState`` (its
    ``remembered``, saved in the exploration sidecar), set by the adapter; without one (an executor alone, in
    tests) a dict of its own. ``note`` is called at every settled reading of the act (``Executor.facts``), so the
    record of a map is the last the player saw of it even when the act walks on into another map."""

    def __init__(self, bridge, profile):
        self.bridge, self.profile = bridge, profile
        self.memory = None
        self._own: dict[str, tuple] = {}
        self._start: Ground | None = None
        self._start_key: str | None = None
        self._before: dict = {}
        self._pending: tuple[str, object] | None = None
        """A map entered in an act that ended where its blocks could not be read (a wild battle on the first step):
        (its key, its record before), told at the first act that ends on its field."""
        self._first: Ground | None = None
        self._last: Ground | None = None
        """The first and the last readings of the field in the current act (WP7.76): an act that ends in a battle
        ends where the blocks cannot be read, and the change is told from its last field reading."""

    # -- the record of each map ---------------------------------------------------------------

    def _records(self) -> dict:
        found = getattr(self.memory, "remembered", None)
        return found if found is not None else self._own

    def _layout(self, key: str):
        from harness.gen3.parts import _ground        # parts imports tilemap; kept local, as explore does
        g = _ground(self.bridge, self.profile, key)
        return tuple(tuple(r) for r in g[0].grid.blocks) if g is not None else None

    def note(self, mode_state=None) -> Ground | None:
        """Read the current map's blocks and keep them as its record; the reading, or None."""
        g = read_ground(self.bridge, self.profile, mode_state)
        if g is None:
            return None
        if self._first is None:
            self._first = g
        self._last = g
        live = getattr(self.memory, "live", None)
        if live is not None:
            live(g.key)          # ObjectState: rows, or None when they are the layout's
        else:
            self._own[g.key] = g.rows
        return g

    def _old_rows(self, key: str, record):
        if record is _MISSING:
            return None
        if record is None:
            return self._layout(key) if self.memory is not None else None
        return record

    def forget(self) -> None:
        """A state was loaded: no map was just entered."""
        self._pending = None

    # -- an act ----------------------------------------------------------------------------------

    def begin(self, mode_state=None) -> None:
        self._first = self._last = None
        self._start = self.note(mode_state)
        self._start_key = self._key_now()
        self._before = dict(self._records())

    def _key_now(self) -> str | None:
        sb1 = self.bridge.read32(self.profile.symbol("gSaveBlock1Ptr"))
        if sb1 >> 24 != 0x02:
            return None
        group, num = struct.unpack("<bb", self.bridge.read_range(sb1 + SB1_LOCATION, 2))
        return f"{group}.{num}"

    def end(self, maps: list[str], mode_state=None) -> str | None:
        """The sentence for the act just ended, or None. ``maps``: the map keys of the act's settled readings, in
        order (a map change anywhere in the act is an entering)."""
        end = self.note(mode_state)
        key = end.key if end is not None else self._key_now()
        entered = any(m != self._start_key for m in maps) or (key is not None and key != self._start_key)
        if entered and key is not None:
            self._pending = (key, self._before.get(key, _MISSING))
        if self._pending is not None:
            pkey, record = self._pending
            if key != pkey:
                self._pending = None
                return None
            if end is None:
                return None          # told once the field shows again
            self._pending = None
            return since_sentence(self._old_rows(pkey, record), end)
        if end is None and self._last is not None:
            # the act ended where the blocks cannot be read (a battle): the change up to its last field reading
            # (WP7.76; Luna T36842 pushed a boulder onto Victory Road 2F's switch and walked into a wild battle, and
            # the opened ground was never told: the next act began with it open)
            said = changed_sentence(self._start or self._first, self._last)
            if said and self._in_battle():
                said = "Before the battle, t" + said[1:]
            return said
        return changed_sentence(self._start, end)

    def _in_battle(self) -> bool:
        from harness.gen3.mode import BATTLE, read_mode       # mode imports tilemap; kept local
        try:
            return read_mode(self.bridge, self.profile).mode == BATTLE
        except Exception:  # noqa: BLE001 - a made-up bridge (tests)
            return False
