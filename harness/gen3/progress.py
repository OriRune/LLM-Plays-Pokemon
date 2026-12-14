"""What the player itself opened by pushing a boulder, and what became of it (WP8.60; switch ``progress_record``).

Luna solved Victory Road 2F four times and its memory held nothing of it: notes are written after failures, never
after successes, and most of its walks out to Route 23 (which closes the barriers again) followed the belief that 2F is a
dead end. ``ProgressRecord`` keeps the successes themselves, from settled readings only, so nothing depends on the model
writing them down:

* **an opening**: ground that was blocked at the reading before a press and open at the reading after it, where that press
  pushed a Strength boulder onto a tile the map has a coord event on. Taken at the press, not at the act's end: Luna's
  T36842 pushed the boulder onto the switch, walked away and met a battle in one act. Kept with it: the switch tile, the
  var its coord event names, the tiles, how often, when last, and the **run** of pushes that led there;
* **a run**: the pushes of one boulder (by local id) since it stood on its starting tile, each from the tile the one
  before left it on. It is kept only when it is whole, that is when it began on the tile the ROM starts the boulder on.
  A boulder that went back (the map was loaded again, or it left the screen) begins a new run; one found anywhere
  else has no whole run. The shortest ``MAX_RUNS`` whole runs are kept as they were made, detours included: nothing is
  cut out of a run, and no two runs are joined;
* **afterwards**: whether the player stood on the opened tiles, and which other place it entered next while they were open;
* **a loss**: the same tiles read as blocked again, or the switch's var back at 0 (the game sets Victory Road's to 0 on
  entering Route 23), counted under where the player had gone in between, or as a white-out.

Two texts (``text``), both by game state and never by words in common. Neither says what to do or why something closed:

* ``here``, "What you did here before": the player is on the map of an opening that is blocked now, and a tile the pushes
  were made from can be walked to. The shortest whole run, with the tile stood on for each stretch of pushes. When the
  boulder is known to stand on a later tile of a kept run, only what followed from there is given; when it is
  known to stand where that run never was, the text says so; when it is not on the screen, it says that. Nothing
  when the boulder is gone.
* ``standing``, "Standing now because of what you did": the openings open now, in the place the player is in
  ("Victory Road" of "Victory Road - 2F"), with how the earlier ones were lost.

Neither in battle. Nothing is read from a map the player is not on but the var of a switch it pushed a boulder onto.
Read-only; never steps the emulator. Saved in the adapter's sidecar as ``progress``."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Sequence

from harness.gen3.ground import MAX_GROUPS, _blocked, _run_label, _runs, changes

Tile = tuple[int, int]

STEPS: dict[str, Tile] = {"U": (0, -1), "D": (0, 1), "L": (-1, 0), "R": (1, 0)}
WORDS = {"U": "UP", "D": "DOWN", "L": "LEFT", "R": "RIGHT"}
MAX_RUNS = 3
"""Whole runs kept for each opening, the shortest."""
MAX_STANDING = 3
"""Openings the standing text lists, the place the player is in first."""
WHITED_OUT = "*"
"""The key of ``Opening.lost`` for a loss after a white-out (no place is called that)."""


def _add(t: Sequence[int], m: str) -> Tile:
    return t[0] + STEPS[m][0], t[1] + STEPS[m][1]


def _ago(n: int) -> str:
    return "in your last turn" if n <= 1 else f"{n} turns ago"


def _times(n: int) -> str:
    return "once" if n == 1 else f"{n} times"


def _pushes(n: int) -> str:
    return f"{n} push{'' if n == 1 else 'es'}"


def region(place: str | None) -> str:
    """"Victory Road" of "Victory Road - 2F"."""
    return (place or "").split(" - ")[0]


def tiles_words(tiles: Iterable[Sequence[int]]) -> str:
    runs = _runs([tuple(t) for t in tiles])
    return ", ".join(_run_label(r) for r in runs[:MAX_GROUPS]) + (" and more" if len(runs) > MAX_GROUPS else "")


@dataclass
class Run:
    """Pushes of one boulder in a row: ``moves`` is one letter a push, so a run cannot have a gap."""

    boulder: int
    """The boulder's local id on its map."""
    start: Tile
    moves: str = ""
    whole: bool = False
    """It began on the tile the boulder starts on."""
    act: int = 0

    @property
    def tiles(self) -> list[Tile]:
        """Where the boulder stood: before the first push, and after each."""
        out = [self.start]
        for m in self.moves:
            out.append(_add(out[-1], m))
        return out

    def stretches(self, first: int = 0) -> list[tuple[Tile, str, Tile]]:
        """From push ``first`` on, each stretch one way: (where the player stood, the button, where the boulder came to)."""
        at = self.tiles
        out: list[tuple[Tile, str, Tile]] = []
        for i in range(first, len(self.moves)):
            m = self.moves[i]
            if i > first and self.moves[i - 1] == m:
                out[-1] = (out[-1][0], out[-1][1], at[i + 1])
            else:
                out.append(((at[i][0] - STEPS[m][0], at[i][1] - STEPS[m][1]), WORDS[m], at[i + 1]))
        return out

    def words(self, first: int = 0) -> str:
        """"standing at (18,15), RIGHT to (20,15); at (20,14), DOWN to (20,16)"."""
        return "; ".join(f"{'standing at' if i == 0 else 'at'} ({s[0]},{s[1]}), {way} to ({to[0]},{to[1]})"
                         for i, (s, way, to) in enumerate(self.stretches(first)))

    def to_json(self) -> dict[str, Any]:
        return {"boulder": self.boulder, "from": list(self.start), "moves": self.moves, "whole": self.whole, "act": self.act}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "Run":
        return cls(int(d["boulder"]), tuple(d["from"]), str(d["moves"]), bool(d.get("whole")), int(d.get("act", 0)))


@dataclass
class Standing:
    """An opening that has not been seen undone."""

    act: int
    walked: bool = False
    """The player has stood on one of the opened tiles."""
    on: str | None = None
    """The place of the same region entered next after walking through."""
    away: str | None = None
    """The first place of another region entered since it opened (or since the player was last back)."""
    wiped: bool = False
    came: str | None = None
    """The place the player had come from when it opened: going back there is not going on."""

    def to_json(self) -> dict[str, Any]:
        return {"act": self.act, "walked": self.walked, "on": self.on, "away": self.away,
                "wiped": self.wiped, "came": self.came}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "Standing":
        return cls(int(d["act"]), bool(d.get("walked")), d.get("on"), d.get("away"), bool(d.get("wiped")),
                   d.get("came"))


@dataclass
class Opening:
    """Ground of one map that opened as a boulder the player pushed came onto ``switch``."""

    key: str
    place: str
    switch: Tile
    var: int | None
    tiles: list[Tile]
    times: int = 0
    last: int = 0
    runs: list[Run] = field(default_factory=list)
    """The shortest whole runs, shortest first; of two as long, the one with fewer turns, then the later."""
    on: dict[str, int] = field(default_factory=dict)
    """Place entered next after walking through -> times."""
    lost: dict[str, int] = field(default_factory=dict)
    """Where the player had gone when it was found undone (``WHITED_OUT``: after a white-out) -> times."""
    standing: Standing | None = None

    def keep_run(self, run: Run) -> None:
        if run.whole:
            kept = [r for r in self.runs if (r.start, r.moves) != (run.start, run.moves)] + [run]
            self.runs = sorted(kept, key=lambda r: (len(r.moves), len(r.stretches()), -r.act))[:MAX_RUNS]

    def to_json(self) -> dict[str, Any]:
        return {"map": self.key, "place": self.place, "switch": list(self.switch), "var": self.var,
                "tiles": [list(t) for t in self.tiles], "times": self.times, "last": self.last,
                "runs": [r.to_json() for r in self.runs], "on": dict(self.on), "lost": dict(self.lost),
                "standing": self.standing.to_json() if self.standing else None}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "Opening":
        return cls(str(d["map"]), str(d["place"]), tuple(d["switch"]), d.get("var"), [tuple(t) for t in d["tiles"]],
                   int(d.get("times", 0)), int(d.get("last", 0)), [Run.from_json(r) for r in d.get("runs") or []],
                   {str(k): int(v) for k, v in (d.get("on") or {}).items()},
                   {str(k): int(v) for k, v in (d.get("lost") or {}).items()},
                   Standing.from_json(d["standing"]) if d.get("standing") else None)


class ProgressRecord:
    """The record of the module docstring. ``see`` at every settled reading, ``pushed`` after the reading that follows a
    push, ``text`` for a prompt."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.openings: dict[tuple[str, Tile], Opening] = {}
        self.run: dict[int, Run] = {}
        """Local id -> the pushes going on, on the map of ``_key``."""
        self._key: str | None = None
        self._rows: Any = None
        self._before: Any = None
        self._place: str | None = None
        self._came: str | None = None
        """The place the player was in before the map of ``_key``."""
        self._pending: tuple[Tile, int | None, Run, int] | None = None
        """A push onto a tile with a coord event after which nothing had changed yet (its script still running): looked at once more at the next
        reading."""
        self._log: dict[str, list] = {}

    # -- what happens ------------------------------------------------------------------------------------------

    def see(self, key: str, place: str | None, tile: Tile, rows: Any, act: int,
            var: Callable[[int], int | None] = lambda v: None, wiped: bool = False) -> None:
        """One settled reading: the map, its label, the player's tile, the map's blocks (None where they cannot be read:
        a battle, a menu), the act clock, how to read a story var, and whether the whole party is at 0 HP."""
        if key != self._key:          # every load of a map puts its boulders back on their starting tiles
            self.run, self._rows, self._pending = {}, None, None
            self._key, self._came = key, self._place
        self._place = place
        self._before = self._rows
        if rows is not None:
            self._rows = rows
        pending, self._pending = self._pending, None
        if pending is not None and rows is not None:
            opened = changes(self._before, rows)[0]
            if opened:
                self._opened(pending[0], pending[1], pending[2], opened, pending[3])
        for o in self.openings.values():
            s = o.standing
            if s is None:
                continue
            s.wiped = s.wiped or wiped
            if region(place) != region(o.place):
                s.away = s.away or place
            if key == o.key and rows is not None:
                gone = all(_is_blocked(rows, t) for t in o.tiles)
            else:
                gone = o.var is not None and var(o.var) == 0
            if gone:
                self._lost(o, act)
                continue
            if region(place) == region(o.place):
                s.away = None
            if key == o.key and rows is not None and tuple(tile) in o.tiles:
                s.walked = True
            if key != o.key and s.walked and s.on is None and not s.wiped and region(place) == region(o.place) \
                    and place != s.came:
                s.on = place
                o.on[place] = o.on.get(place, 0) + 1

    def pushed(self, boulder: int, start: Tile, to: Tile, home: Tile | None, act: int,
               switch_var: Callable[[Tile], int | None] = lambda t: None, fell: bool = False) -> None:
        """The last press pushed boulder ``boulder`` from ``start`` to ``to``; ``see`` has had the reading after it.
        ``home``: the tile the ROM starts that boulder on; ``switch_var``: the var the coord event at a tile names."""
        move = next((m for m in STEPS if _add(start, m) == tuple(to)), None)
        if move is None or self._key is None:
            self.run.pop(boulder, None)
            return
        run = self.run.get(boulder)
        if run is None or run.tiles[-1] != tuple(start):
            run = self.run[boulder] = Run(boulder, tuple(start), whole=home is not None and tuple(start) == tuple(home))
        run.moves += move
        self._log.setdefault("pushes", []).append([boulder, *start, *to])
        if fell:
            del self.run[boulder]
        var = switch_var(tuple(to))
        opened = changes(self._before, self._rows)[0] if var is not None else []
        if opened:
            self._opened(tuple(to), var, run, opened, act)
        elif var is not None:
            self._pending = (tuple(to), var, Run(**vars(run)), act)

    def _opened(self, switch: Tile, var: int | None, run: Run, tiles: list[Tile], act: int) -> None:
        o = self.openings.get((self._key, switch))
        if o is None:
            o = self.openings[(self._key, switch)] = Opening(self._key, self._place or "", switch, var, [])
        o.place, o.var, o.tiles = self._place or o.place, var, [tuple(t) for t in tiles]
        o.times += 1
        o.last = act
        o.keep_run(Run(run.boulder, run.start, run.moves, run.whole, act))
        o.standing = Standing(act, came=self._came)
        self._log.setdefault("opened", []).append([self._key, *switch])

    def _lost(self, o: Opening, act: int) -> None:
        s, o.standing = o.standing, None
        how = WHITED_OUT if s.wiped else (s.away or self._place or "")
        o.lost[how] = o.lost.get(how, 0) + 1
        self._log.setdefault("lost", []).append([o.key, *o.switch, how])

    def wiped(self) -> None:
        """The game said the player whited out (or every member was at 0 HP at some reading of the act)."""
        for o in self.openings.values():
            if o.standing is not None:
                o.standing.wiped = True

    def failed(self, error: Exception) -> None:
        """A reading or a push this record could not take: kept for the turn log (``act_details.progress.errors``)."""
        self._log.setdefault("errors", []).append(f"{type(error).__name__}: {error}"[:200])

    def take_log(self) -> dict[str, list] | None:
        """What was recorded since the last call (pushes ``[boulder, x, y, x, y]``, openings, losses), for the turn log."""
        out, self._log = self._log, {}
        return out or None

    # -- what is said ------------------------------------------------------------------------------------------

    def text(self, key: str, rows: Any, act: int, *, reach: Callable[[Tile], bool] = lambda t: True,
             boulder: Callable[[int], tuple[Tile, bool] | None] = lambda i: None) -> dict[str, Any] | None:
        """``{"here", "standing", "why_not"}`` for a prompt in the field of map ``key`` with blocks ``rows``, or None when
        the record has nothing on this map or region. ``reach``: whether a tile can be walked to now; ``boulder``:
        (the tile a boulder stands on, whether it is on the screen), None when it is gone."""
        here, why = [], []
        for o in sorted((o for o in self.openings.values() if o.key == key), key=lambda o: o.tiles):
            if o.standing is None:
                line, no = self._here(o, rows, act, reach, boulder)
                here += [line] if line else []
                why += [f"({o.switch[0]},{o.switch[1]}): {no}"] if no else []
        up = [o for o in self.openings.values() if o.standing is not None and region(o.place) == region(self._place)]
        up.sort(key=lambda o: (o.key != key, -o.standing.act))
        standing = [self._standing(o, act) for o in up[:MAX_STANDING]]
        if not (here or standing or why):
            return None
        return {"here": "\n".join(here) or None, "standing": "\n".join(standing) or None,
                **({"why_not": why} if why else {})}

    def _here(self, o: Opening, rows: Any, act: int, reach, boulder) -> tuple[str | None, str | None]:
        if rows is None:
            return None, "the map cannot be read on this screen"
        if not all(_is_blocked(rows, t) for t in o.tiles):
            return None, "its ground is not blocked now"          # opened by something this record has not seen
        if not o.runs:
            return None, "no whole run of pushes witnessed"
        run = o.runs[0]
        now = boulder(run.boulder)
        if now is None:
            return None, "the boulder is gone"
        at, seen = now
        mine = self.run.get(run.boulder)
        known = seen or (mine is not None and mine.tiles[-1] == at)
        went = ""
        if o.on:
            place, n = max(o.on.items(), key=lambda i: (i[1], i[0]))
            went = (f", and you went on to {place}" if o.times == 1 else
                    f", and each time you went on to {place}" if n == o.times else
                    f"; {_times(n)} you went on to {place}")
        head = (f"{tiles_words(o.tiles)} opened here as you pushed a boulder onto the floor switch at "
                f"({o.switch[0]},{o.switch[1]}): {_times(o.times)}, last {_ago(act - o.last)}{went}.")
        if known and at != run.start:
            # the boulder stands further on a run that worked: what was done from this tile, as it was done
            rests = [(len(r.moves) - i, len(r.stretches(i)), -r.act, n, i) for n, r in enumerate(o.runs)
                     for i, t in enumerate(r.tiles[:-1]) if t == at and r.boulder == run.boulder]
            if rests:
                left, _, _, n, i = min(rests)
                if reach(o.runs[n].stretches(i)[0][0]):
                    then = "then" if o.times == 1 else "one of those times"
                    return (f"{head} Blocked now. The boulder is at ({at[0]},{at[1]}) now, where it also stood {then}; "
                            f"from there it took {_pushes(left)}: {o.runs[n].words(i)}."), None
        if not reach(run.stretches()[0][0]):
            return None, "no walk from here to where the pushes began"
        if not known:
            where = "that boulder is not on the screen"
        elif at == run.start:
            where = "that boulder is on that tile"
        else:
            where = f"that boulder is at ({at[0]},{at[1]})" + (
                "" if at in run.tiles else ", where it never stood in those pushes")
        shortest = "It took" if o.times == 1 else "The shortest took"
        return (f"{head} {shortest} {_pushes(len(run.moves))} from the boulder's starting tile "
                f"({run.start[0]},{run.start[1]}): {run.words()}. Blocked now; {where}."), None

    def _standing(self, o: Opening, act: int) -> str:
        s = o.standing
        line = (f"{o.place}: {tiles_words(o.tiles)} {'is' if len(o.tiles) == 1 else 'are'} open since you pushed the "
                f"boulder onto ({o.switch[0]},{o.switch[1]}) {_ago(act - s.act)}")
        if s.walked:
            line += "; you have walked through"
        line += "."
        if o.lost:
            ways = [(n, f"{_times(n)} after you had {'whited out' if how == WHITED_OUT else f'gone to {how}'}")
                    for how, n in o.lost.items()]
            ways.sort(key=lambda w: (-w[0], w[1]))
            line += f" Opened earlier, it was blocked again {', '.join(w for _, w in ways)}."
        return line

    # -- the sidecar -------------------------------------------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {"openings": [o.to_json() for _, o in sorted(self.openings.items())],
                "map": self._key, "place": self._place, "came": self._came,
                "runs": [r.to_json() for _, r in sorted(self.run.items())]}

    def load_json(self, data: dict[str, Any] | None) -> None:
        """Take ``to_json`` back (None in a sidecar from before WP8.60). What stands open is the loaded game's; counts,
        runs and openings this record already holds are the player's experience and stay."""
        mine = self.openings
        self._key = self._rows = self._before = self._place = self._came = self._pending = None
        self._log, self.run, self.openings = {}, {}, {}
        data = data or {}
        for d in data.get("openings") or []:
            o = Opening.from_json(d)
            self.openings[(o.key, o.switch)] = o
        if data.get("map") is not None:
            self._key, self._place, self._came = str(data["map"]), data.get("place"), data.get("came")
            self.run = {r.boulder: r for r in map(Run.from_json, data.get("runs") or [])}
        for at, old in mine.items():
            o = self.openings.get(at)
            if o is None:
                old.standing = None
                self.openings[at] = old
                continue
            o.times, o.last = max(o.times, old.times), max(o.last, old.last)
            for r in old.runs:
                o.keep_run(r)
            for a, b in ((o.on, old.on), (o.lost, old.lost)):
                for k, n in b.items():
                    a[k] = max(a.get(k, 0), n)


def _is_blocked(rows: Any, t: Sequence[int]) -> bool:
    return 0 <= t[1] < len(rows) and 0 <= t[0] < len(rows[t[1]]) and _blocked(rows[t[1]][t[0]])
