"""What changed where the player stands, for the exploration lists (WP7.81, the ``local_ledger`` switch).

"Nothing left here. In Pallet Town (6 exits away, ...)" means that nothing the player never touched is within a walk. In
the GPT-6 Luna game (``runs/20261211-182026_gpt-6-luna_resume_full``) the push of T32255 opened (12,14..15) of Victory
Road 1F, and that line stood on every field prompt up to T32262, since the stairs (3,2) behind the opening had been used
before: the player walked to the north part, wrote a Pallet Town goal and walked back out. WP7.79 (``lefthere.py``, always
on) keeps the line here while a floor switch is seen and not pressed or walked ground is closed. This adds, for the
current visit to the current place only:

- **Ground opened.** When blocks open while the player is in the place (``note``, at every settled reading), and an exit
  the player has used or come in by has a walk now and had none at any earlier reading of the visit
  (``MapMemory.reach``), that exit is the target: "Ground opened here 1 turn ago: (12,14..15). Within a walk now and not
  earlier on this visit: the stairs or entrance at (3,2) to Victory Road - 2F, 56 steps from here to (4,2) (...), then step
  LEFT onto it." With no such exit, ground the player has stood on before. It comes after a way out not used (class 1 of
  ``Explorer.target``) and after a side not seen or ground not walked that is itself behind the opening (what is new comes
  first), and before everything else; it ends when the exit is used, the
  ground stood on, the ground closed again, or ``LEDGER_ACTS`` acts have passed in which nothing new changed here.
- **What is left here, per visit.** What ``lefthere.read_left`` finds is named again on every visit, until ``LEDGER_ACTS``
  acts of it have passed in which nothing new changed here. WP7.79 sets it aside after 25 acts until something about it
  changes, over all visits, and Victory Road is the same again on every visit.

While either holds, no other place is the target and the untried list leaves out "Elsewhere", so the goal menu, which makes
its candidates from those texts only, offers none of them. "Something new changed" is a setting of the boulders and of the
blocks not seen before on this visit: the same push made twice counts once.

Nothing here names what the player has not seen, says what a switch does or why ground opened. The view (``view``) is
made at every ``Adapter.observe`` and handed to the core beside the plain texts (``Observation.ledger``), which are never
changed by it; the core shows it only under the switch and logs it in every run. Reads RAM through its callers only."""
from __future__ import annotations

import zlib
from dataclasses import dataclass
from typing import Any

from harness.gen3 import parts as _parts
from harness.gen3.ground import MAX_GROUPS, _blocked, _run_label, _runs, changes

LEDGER_ACTS = 60
"""Acts a visit's ledger is shown in without a new change before the plain texts come back (the P2 design's number)."""


@dataclass
class Opening:
    act: int
    """The act the ground last opened in."""
    tiles: tuple[tuple[int, int], ...]
    """The ground that opened then."""
    before: frozenset[tuple[int, int]]
    """What had a walk at the visit's readings before the first opening not yet used."""


def _ago(now: int, act: int) -> str:
    n = max(now - act, 0) + 1          # the act just played is one turn ago
    return f"{n} {'turn' if n == 1 else 'turns'} ago"


def _opened_words(tiles) -> str:
    runs = _runs(list(tiles))
    return ", ".join(_run_label(r) for r in runs[:MAX_GROUPS]) + (" and more" if len(runs) > MAX_GROUPS else "")


class LocalLedger:
    """The record of the current visit (``Explorer.ledger``; sidecar key ``ledger``)."""

    def __init__(self):
        self.visit: tuple[str, int] | None = None
        """(map key, ``MapMemory.visit``) of the visit it is about."""
        self.rows = None
        """The map's blocks at the last settled reading (not saved: a checkpoint's are the ones loaded)."""
        self._blocks = 0
        """Digest of which tiles of ``rows`` are blocked."""
        self.opening: Opening | None = None
        self.seen: set[int] = set()
        """Digests of the settings of boulders and blocks seen on this visit."""
        self.quiet = 0
        """Acts since the last new one in which the line was the ledger's, or the plain one said what is left here."""
        self.last = -1

    # --- reading --------------------------------------------------------------------------

    def note(self, m, rows, act: int) -> None:
        """A settled reading on map ``m`` (its memory) with the blocks ``rows``."""
        if self.visit != (m.key, m.visit):
            self.__init__()
            self.visit = (m.key, m.visit)
        before, self.rows = self.rows, rows
        if before == rows:
            return
        self._blocks = zlib.crc32(repr([[_blocked(b) for b in row] for row in rows]).encode())
        if before is None:
            return
        opened, _ = changes(before, rows)
        if opened and m.reach_visit == m.visit and m.reach:      # else this visit has no earlier reading of the walks
            kept = self.opening.before if self.opening is not None else frozenset(m.reach)
            self.opening = Opening(act, tuple(opened), kept)

    # --- the view -------------------------------------------------------------------------

    def view(self, ex, m, at: tuple[int, int], ways, target, free: bool) -> dict[str, Any] | None:
        """What the texts say under the switch at this reading, or None when it changes nothing: ``why``
        (``opened`` or ``left``), ``target`` (``explore.Target``), ``untried`` (the sentence that replaces "Elsewhere"; None
        when the list has its own). ``target``: the plain exploration target; ``free``: the player can walk (only
        then the acts count)."""
        if ways is None or self.visit != (m.key, m.visit):
            return None
        setting = self._setting(ex, m.key)
        if setting not in self.seen:
            self.seen.add(setting)
            self.quiet = 0
        pick = self._opened(ex, m, at, ways)
        left = ex.left_here(m.key, *at)
        if pick is None and left is None:
            return None
        if self.quiet >= LEDGER_ACTS and self.last != ex.acts:
            return None
        kind = target.kind if target is not None else None
        out = None
        if pick is not None:
            # a way out not used comes first, and so does what was never seen or walked behind the opening
            new = kind == "exit" or (kind in ("side", "ground") and target.tile not in self.opening.before)
            if not new:
                out = {"why": "opened", "target": pick[0], "untried": pick[1]}
        elif kind in ("elsewhere", "nothing"):     # else the plain target is of this place already (WP7.89: nothing)
            from harness.gen3.explore import Target
            steps = ways.tiles.get(left.tile)
            out = {"why": "left", "target": Target(f"Left here: {left.words(ex.acts)}.", m.key, left.tile,
                                                   steps[0][0] if steps else 0, "left_here"), "untried": None}
        if free and self.last != ex.acts and (out is not None or kind == "left_here"):
            self.quiet, self.last = self.quiet + 1, ex.acts
        return out

    def _setting(self, ex, key: str) -> int:
        objects = getattr(ex.parts, "objects", None)
        boulders = sorted(now for now, _ in objects.boulders(key).values()) if hasattr(objects, "boulders") else []
        return zlib.crc32(repr((boulders, self._blocks)).encode())

    def _opened(self, ex, m, at, ways):
        """(the target, the untried list's sentence) for the ground opened on this visit, or None; forgets an opening
        that has ended."""
        from harness.gen3 import explore as E
        o = self.opening
        if o is None:
            return None
        rows = self.rows or ()
        still = tuple(t for t in o.tiles if t[1] < len(rows) and t[0] < len(rows[t[1]]) and not _blocked(rows[t[1]][t[0]]))
        if not still:
            self.opening = None
            return None
        finder = E._Finder(ex, m, *at, ways)
        groups = [g for g in E._groups(m) if not g.untried and (g.used or g.came_from) and not E._exit_reached(g, o.before)]
        if any(p >= o.act for g in groups for t in g.tiles if t in m.exits for p in m.exits[t].passes):
            self.opening = None               # gone through since (a warp within the place; another map is another visit)
            return None
        found = []
        for g in groups:
            way = E._group_way(g, finder.ways)
            if way is not None and finder.clear(way.stand, way.steps):
                found.append((way.steps, g.tiles[0][1], g.tiles[0][0], g, way))
        lead = f"Ground opened here {_ago(ex.acts, o.act)}: {_opened_words(still)}. " \
               "Within a walk now and not earlier on this visit: "
        since = f"within a walk since ground opened here {_ago(ex.acts, o.act)}"
        if found:
            *_, g, way = min(found, key=lambda f: f[:3])
            name = _parts.exit_dest(ex, m.key)(g) or g.leads_to or g.came_from
            short = E._shortener(m.name)
            words = f"{E._exit_words(g)} to {short(name)}"
            walked = E._walked(way)
            press = g.direction if g.kind == E.K_EDGE else way.press
            if walked:
                (x, y), where = way.stand, ""
                if way.stand not in g.tiles or len(g.tiles) > 1:
                    where = f" to ({x},{y})"
                walk = f"{E._steps_words(walked)} from here{where}{E._of_you(at, way.stand, walked)}"
            else:
                walk = "where you stand"
            use = E._use_words(g.kind, press)
            if walked and g.kind in (E.K_MAT, E.K_STAIRS):
                use += "; " + E.WALK_THROUGH.strip(" ()")
            return (E.Target(f"{lead}{words}, {walk}, {use}.", m.key, way.stand, walked, "opened", press),
                    f"{words[0].upper()}{words[1:]} is {since}.")
        if at not in o.before:
            self.opening = None               # the player stands on it: nothing known is left to name
            return None
        walked = {t: w[0][0] for t, w in finder.ways.tiles.items()
                  if t in m.stood and t not in o.before and t not in o.tiles and finder.standable(t)}
        walked = {t: n for t, n in walked.items() if finder.clear(t, n)}
        if not walked or len(set(finder.ways.tiles) - o.before) < _parts.MIN_PART_TILES:
            return None
        t = min(walked, key=lambda t: (walked[t], t[1], t[0]))
        words = f"ground you walked before, ({t[0]},{t[1]})"
        return (E.Target(f"{lead}{words}, {E._steps_words(walked[t])} from here{E._of_you(at, t, walked[t])}.",
                         m.key, t, walked[t], "opened"),
                f"{words[0].upper()}{words[1:]}, is {since}.")

    # --- saving ---------------------------------------------------------------------------

    def to_json(self, maps) -> dict[str, Any]:
        m = maps.get(self.visit[0]) if self.visit is not None else None
        if m is None or (self.opening is None and not self.quiet):
            return {}                         # nothing a visit resumed would miss
        from harness.gen3.explore import _pack
        out: dict[str, Any] = {"visit": list(self.visit), "seen": sorted(self.seen), "quiet": self.quiet, "last": self.last}
        if self.opening is not None:
            o = self.opening
            out["opening"] = [o.act, [list(t) for t in o.tiles], _pack(set(o.before), m.width, m.height)]
        return out

    def load(self, data: dict[str, Any] | None, maps) -> None:
        """Take ``to_json`` back (absent before WP7.81, or when there was nothing to keep): the game is now where the
        saved one was."""
        self.__init__()
        if not data or (m := maps.get(str(data["visit"][0]))) is None:
            return
        from harness.gen3.explore import _unpack
        self.visit = (m.key, int(data["visit"][1]))
        self.seen = {int(s) for s in data.get("seen", ())}
        self.quiet, self.last = int(data.get("quiet", 0)), int(data.get("last", -1))
        if data.get("opening"):
            act, tiles, before = data["opening"]
            self.opening = Opening(int(act), tuple((int(x), int(y)) for x, y in tiles),
                                   frozenset(_unpack(before, m.width, m.height)))
