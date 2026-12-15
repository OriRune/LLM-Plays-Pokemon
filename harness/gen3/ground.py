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

What leaving undid (WP7.77; Luna left Victory Road 1F for Route 23 61 times between T45687 and T46766, each time with
its boulders put back, and read only "the game set its scene values for Victory Road - 1F ... back to 0" and "(12,14..15)
are blocked now"). ``LeaveRecord`` (in the exploration memory, sidecar key ``leaves``) holds what stood changed on a
map when the player left it, the boulders off their starting tiles and the ground opened there, and how often in a row
leaving it for each place undid that, judged only from the readings on coming back. Three texts:

* the result of the act that comes back (``GroundWatch.end``): "While you were away, the boulder you had moved went
  back to where it started, and (12,14..15), open when you left, are blocked now. The boulders have gone back each of
  the last 3 times you went to Route 23 after moving one."
* the exit line of the explored text, once it has happened (``exit_words``): "leaving that way has put moved boulders back
  to their start (last 3 times) and closed (12,14..15) (last time)".
* the result of the act that entered a place whose script sets other maps' scene values to 0 (``closed_places_words``, for
  ``Gen3Adapter._scenes_reset``): "When you entered Route 23, the game closed again what had opened in Victory Road - 1F:
  (12,14..15)."

A boulder put back without leaving the map (item 129). The game drops an object once both the tile it stands on and the
tile it starts on are out of view, and loads it again at its start (``RemoveObjectEventIfOutsideView``,
src/event_object_movement.c). Luna pushed Victory Road 1F's entrance boulder from (7,18) to (7,12), walked to the switch
and back, and found it at (7,18) with nothing said (T56561 to T56574, T56807 to T56813). The result of the act in which it
happens now ends "The boulder you had moved to (7,12) went out of view and is back where it started, at (7,18).", with
"(12,14..15) are still open." when ground opened on that map stands open. When the same act leaves the map, it is told on
coming back, as above. That text too says now when the opened ground stayed open (item 130): on Victory Road - 2F Luna read
only that the boulder had gone back, took the gate for shut ("undo the switch progress", T56231) and left the floor.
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


def _still(tiles) -> str:
    """"(12,14..15) are still open." """
    return tiles_text([tuple(t) for t in tiles], "open").rsplit(" ", 2)[0] + " still open."


def _times(n: int) -> str:
    return "last time" if n == 1 else f"last {n} times"


def closed_places_words(entered: str, places: list[tuple[str, list[tuple[int, int]]]]) -> str | None:
    """"When you entered Route 23, the game closed again what had opened in Victory Road - 1F: (12,14..15)." for the
    places whose scene values went back to 0 on entering ``entered``, each with the tiles open when the player last saw
    it and blocked in its blocks with the scene at 0 (WP7.77); None for none."""
    if not places:
        return None
    told = []
    for name, tiles in places:
        runs = _runs(tiles)
        labels = [_run_label(r) for r in runs[:MAX_GROUPS]]
        if len(runs) > MAX_GROUPS:
            labels.append("more")
        told.append(f"{name}: {', '.join(labels)}")
    return f"When you entered {entered}, the game closed again what had opened in {'; in '.join(told)}."


@dataclass
class _Away:
    """What stood changed on a map when the player was last on it."""

    boulders: dict[int, tuple[int, int]]
    """Local id -> tile of each Strength boulder off the tile it starts on (the ROM's template)."""
    opened: tuple[tuple[int, int], ...]
    """Tiles open then and blocked in the blocks the map had before they opened (``ObjectState.arrival``)."""
    to: str | None = None
    """The first map read after leaving; None while the player is still there."""


class LeaveRecord:
    """What leaving each map undid (module docstring, WP7.77). ``away``: by map, what stood changed there at the last
    reading; ``times``: map -> the map left for -> [times in a row a moved boulder was back at its start on
    coming back, times in a row opened ground was blocked, those tiles]. A leaving with nothing changed is not counted;
    one after which a moved boulder (or opened ground) was still as it was left ends the row."""

    def __init__(self):
        self.away: dict[str, _Away] = {}
        self.times: dict[str, dict[str, list]] = {}

    def entered(self, key: str, boulders: dict[int, tuple[tuple[int, int], tuple[int, int]]], rows) -> dict | None:
        """The first reading back on ``key``: what leaving undid, counted, or None when nothing had been changed."""
        left = self.away.pop(key, None)
        if left is None or left.to is None:
            return None
        row = self.times.setdefault(key, {}).setdefault(left.to, [0, 0, []])
        out = {"to": left.to, "boulders": 0, "closed": [], "open": [], "row": row}
        if left.boulders:
            back = all(lid in boulders and boulders[lid][0] == boulders[lid][1] for lid in left.boulders)
            row[0] = row[0] + 1 if back else 0
            out["boulders"] = len(left.boulders) if back else 0
        if left.opened:
            closed = [t for t in left.opened if t[1] < len(rows) and t[0] < len(rows[t[1]]) and _blocked(rows[t[1]][t[0]])]
            row[1], row[2] = (row[1] + 1, [list(t) for t in closed]) if closed else (0, [])
            out["closed"] = closed
            out["open"] = [t for t in left.opened if t not in closed]
        if not row[0] and not row[1]:
            del self.times[key][left.to]
            if not self.times[key]:
                del self.times[key]
        return out

    def on(self, key: str, boulders: dict[int, tuple[tuple[int, int], tuple[int, int]]], opened) -> None:
        """A reading on ``key``: what stands changed there now."""
        for k, a in self.away.items():
            if a.to is None and k != key:
                a.to = key
        moved = {lid: now for lid, (now, start) in boulders.items() if now != start}
        if moved or opened:
            self.away[key] = _Away(moved, tuple(opened))
        else:
            self.away.pop(key, None)

    def exit_words(self, key: str, to: str | None) -> str | None:
        """"leaving that way has put moved boulders back to their start (last 3 times) and closed (12,14..15) (last
        time)" for the exit of ``key`` that leads to map ``to``, else None."""
        row = self.times.get(key, {}).get(to) if to is not None else None
        if not row:
            return None
        did = [f"put moved boulders back to their start ({_times(row[0])})"] if row[0] else []
        if row[1]:
            runs = _runs([tuple(t) for t in row[2]])
            labels = ", ".join(_run_label(r) for r in runs[:MAX_GROUPS]) + (" and more" if len(runs) > MAX_GROUPS else "")
            did.append(f"closed {labels} ({_times(row[1])})")
        return "leaving that way has " + " and ".join(did) if did else None

    def to_json(self) -> dict:
        out: dict = {}
        if self.away:
            out["away"] = {k: {"to": a.to, "boulders": {str(i): list(t) for i, t in sorted(a.boulders.items())},
                               "opened": [list(t) for t in a.opened]} for k, a in sorted(self.away.items())}
        if self.times:
            out["times"] = {k: dict(sorted(v.items())) for k, v in sorted(self.times.items())}
        return out

    def merge_json(self, data: dict | None) -> None:
        """Take ``to_json`` back (None before WP7.77): what stood changed is the loaded state's; a count this memory
        already holds stays."""
        data = data or {}
        self.away = {str(k): _Away({int(i): tuple(t) for i, t in a.get("boulders", {}).items()},
                                   tuple(tuple(t) for t in a.get("opened", ())), a.get("to"))
                     for k, a in data.get("away", {}).items()}
        for k, rows in data.get("times", {}).items():
            mine = self.times.setdefault(str(k), {})
            for to, (b, g, tiles) in rows.items():
                mine.setdefault(str(to), [int(b), int(g), [list(t) for t in tiles]])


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
        self._latest: Ground | None = None
        """The latest reading, None where the blocks could not be read (WP8.60)."""
        self.book = None
        """The exploration memory (``Explorer``, its ``leaves``), set by the adapter (WP7.77); None: no record."""
        self.label = None
        """Map key -> the place's label, set by the adapter (WP7.77)."""
        self._on: str | None = None
        """The map of the latest reading (WP7.77)."""
        self._undone: tuple[str, dict] | None = None
        """(map, ``LeaveRecord.entered``'s finding) of the map entered last, told with its ground."""
        self._put_back: dict[int, tuple[tuple[int, int], tuple[int, int]]] = {}
        """Boulders of the current map that went back to their start out of view in this act: local id -> (the tile
        the player had moved it to, its start) (item 129)."""
        self._still_open: list[tuple[int, int]] = []
        """The ground opened on the current map at the latest reading."""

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
        g = self._latest = read_ground(self.bridge, self.profile, mode_state)
        if g is None:
            return None
        if self._first is None:
            self._first = g
        self._last = g
        self._note_leaving(g)
        live = getattr(self.memory, "live", None)
        if live is not None:
            live(g.key)          # ObjectState: rows, or None when they are the layout's
        else:
            self._own[g.key] = g.rows
        return g

    def _note_leaving(self, g: Ground) -> None:
        """Keep what stands changed on the map read, and count what leaving undid at the first reading back on it
        (WP7.77). Before ``live``: the blocks with the scene at 0 (``arrival``) are those of before this reading."""
        leaves = getattr(self.book, "leaves", None)
        if leaves is None or not hasattr(self.memory, "boulders"):
            return
        boulders = self.memory.boulders(g.key)
        if self._on is None and g.key in leaves.away and leaves.away[g.key].to is None:
            self._on = g.key             # resumed on the map the memory was last read on: the player never left it
        if g.key == self._on:
            self._note_put_back(leaves.away.get(g.key), boulders)
        elif self._put_back and self._on is not None:
            # the act went on into another map: told on coming back, as what leaving undid
            left = leaves.away.setdefault(self._on, _Away({}, tuple(self._still_open)))
            left.boulders.update({lid: was for lid, (was, _) in self._put_back.items()})
            self._put_back = {}
        if g.key != self._on:
            found = leaves.entered(g.key, boulders, g.rows)
            self._undone = (g.key, found) if found is not None else None
            self._on = g.key
        opened = []
        if g.key not in self.memory.reset and g.key in self.memory.arrival:
            base = self.memory.arrival[g.key]
            opened = changes(base if base is not None else self._layout(g.key), g.rows)[0]
        self._still_open = opened
        leaves.on(g.key, boulders, opened)

    def _note_put_back(self, before: "_Away | None", boulders) -> None:
        """Keep each boulder that stood moved at the last reading of this map and stands on its start now without
        having been pushed there: it was farther than one push away, or it is not loaded (item 129)."""
        loaded = getattr(self.memory, "loaded", None)
        for lid, was in (before.boulders.items() if before is not None else ()):
            if lid not in boulders:
                continue
            now, start = boulders[lid]
            far = abs(was[0] - start[0]) + abs(was[1] - start[1]) > 1
            if now == start and was != start and (far or (loaded is not None and not loaded(lid))):
                self._put_back[lid] = (was, start)
                m = self.book.maps.get(self._on) if hasattr(self.book, "maps") else None
                if m is not None and lid in m.people:        # "You last saw the boulders of this place on (7,13)"
                    m.people[lid].x, m.people[lid].y = start
        for lid in [i for i in self._put_back if i in boulders and boulders[i][0] != boulders[i][1]]:
            del self._put_back[lid]            # pushed again in the same act

    def _put_back_sentence(self) -> str | None:
        found, self._put_back = sorted(self._put_back.values()), {}
        if not found:
            return None
        if len(found) == 1:
            (was, start), = found
            said = (f"The boulder you had moved to ({was[0]},{was[1]}) went out of view and is back where it started, at "
                    f"({start[0]},{start[1]}).")
        else:
            said = (f"The {len(found)} boulders you had moved went out of view and are back where they started: "
                    + ", ".join(f"({w[0]},{w[1]}) to ({s[0]},{s[1]})" for w, s in found) + ".")
        return f"{said} {_still(self._still_open)}" if self._still_open else said

    def _undone_sentence(self, key: str, opened, closed) -> str | None:
        """What leaving undid, told on coming back (module docstring), in place of ``since_sentence``; None when the
        record holds no boulder put back and no earlier time."""
        if self._undone is None or self._undone[0] != key:
            return None
        found, self._undone = self._undone[1], None
        n_b, n_g, _ = found["row"]
        place = self.label(found["to"]) if self.label is not None else None
        left = f"went to {place}" if place else "left"
        if found["boulders"]:
            n = found["boulders"]
            said = "While you were away, " + ("the boulder you had moved here went back to where it started" if n == 1 else
                                              f"the {n} boulders you had moved here went back to where they started")
            if closed:
                where = tiles_text(closed, "blocked").rsplit(" ", 3)[0]
                said += f", and {where}, open when you left, {'is' if len(closed) == 1 else 'are'} blocked now"
            elif found["open"]:          # item 130
                said += f", but {_still(found['open'])[:-1]}"
            said += "."
            if opened:
                said += f" {_both(opened, [])}."
            if n_b > 1:
                said += f" The boulders have gone back each of the last {n_b} times you {left} after moving one."
            return said
        if found["closed"] and closed and n_g > 1:
            return (f"Since you were last here, {_both(opened, closed)}. They have closed each of the last {n_g} times "
                    f"you {left} with them open.")
        return None

    def _old_rows(self, key: str, record):
        if record is _MISSING:
            return None
        if record is None:
            return self._layout(key) if self.memory is not None else None
        return record

    def last(self, key: str):
        """The blocks of map ``key`` at the latest reading of the act (``note``), None when that was another map or
        the blocks could not be read then (WP8.60)."""
        return self._latest.rows if self._latest is not None and self._latest.key == key else None

    def forget(self) -> None:
        """A state was loaded: no map was just entered."""
        self._latest = None
        self._pending = None
        self._on = self._undone = None
        self._put_back, self._still_open = {}, []

    # -- an act ----------------------------------------------------------------------------------

    def begin(self, mode_state=None) -> None:
        self._first = self._last = None
        self._put_back = {}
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
        """The sentences for the act just ended, or None: the ground's, then a boulder put back out of view (item 129).
        ``maps``: the map keys of the act's settled readings, in order (a map change anywhere in the act is an
        entering)."""
        said = [s for s in (self._end(maps, mode_state), self._put_back_sentence()) if s]
        return " ".join(said) or None

    def _end(self, maps: list[str], mode_state=None) -> str | None:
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
            old = self._old_rows(pkey, record)
            return self._undone_sentence(pkey, *(changes(old, end.rows) if old is not None else ([], []))) \
                or since_sentence(old, end)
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
