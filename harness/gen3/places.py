"""Places the model knows by name, and the known way to them, for ``go_to`` (WP7.8).

``PlaceGuide(explorer)`` answers, from the exploration memory alone (``explore.py``), what a
name sent with ``{"go_to": "name"}`` means and which exit of the current place is the first
step toward it. It reads no RAM and steps nothing; walking is ``Executor._go`` in ``actions.py``.

Names. The places are the maps the memory names: every map it holds (each place the player
has been), and the destination of each exit the player has been through. A name is matched
without regard to case or accents (``Pokemon`` finds ``Pokémon``) and with runs of spaces
taken as one; against each place's full name (``Viridian City - Mart``) and the short form the
explored text used in the current town until WP7.49 (``Mart`` anywhere in Viridian City; the texts now
name every place in full). An exact match
wins; failing that, a name that holds the text sent as a part (``Center`` in ``Viridian City -
Pokémon Center 1F``) when exactly one place does; nothing else. Several exact or several part
matches are ``ambiguous``, none is ``unknown``. An unknown name gets the places a way is known to,
nearest first, ``MAX_SUGGESTIONS`` of them and how many more (``Resolution.more``), and the signs
read whose text holds it (``Resolution.signs``: "OAK POKéMON RESEARCH LAB" is a sign in Pallet Town,
not a place of its own; WP8.19). The player's own house is "your house" since
WP7.13 (``facts.place_label``); a name sent with the old words ("Player's House 1F") is read as the
new one, and a memory saved before is renamed when it loads (``explore.MapMemory.from_json``).

Links. A link is an exit of a map whose destination the memory has recorded: one the player
went through (``leads to X``), or one the player came in by (``you came in here from X``: the
same door, stairs, mat or map edge in the other direction, so a place the player has been). An
exit never used either way is never followed, so the model never gets anywhere it has not been.
A link's tiles are the exit tiles with that destination, plus the tiles of the same exit group
(the neighbouring tiles of one kind the explored text lists as one exit, such as a stretch of a
map edge) whose destination is not recorded, when the group leads to one place only. The
destination is the map key the memory recorded with it (``Exit.leads_key`` / ``came_key``); a
memory saved before those keys existed has only the name, and the name is used when exactly one
map in the memory has it; otherwise that exit is "not known yet" and is learned again the next
time it is used.

The way. A breadth-first search over the links, backwards from the place's maps, gives every
map its number of exits to go (``hops``). The first step from the current map is one of its
links toward a map with one hop fewer (a shortest chain; never a detour, which the next go_to
would walk back out of); ``options`` lists them in reading order of their first tile, and the
executor walks to the one it can reach on this map in the fewest steps. A go_to goes through one exit per act; ``next_place`` names what comes
after the map just entered.

Parts (WP7.43). A map that is several parts with no walk between them (``parts.py``; the memory's
``Explorer.parts``) is several places for the way: the search runs over (map, part) nodes, a link goes
from the part its exit is used from to the part its exit leads into (the ROM's warp destination or the
tile across the edge, ``PartsBook.lead_part``), and a part leads into the parts a walk from it reaches
over a ledge (no exit counted). The player's node is the part of the tile the memory last read
(``Explorer._last``). A map of one part has the one node (map, None), as before; a link whose part of
the destination is not known leads to (map, None), from which no link goes on. Names: a map spoken of
as parts (two or more known, ``PartsBook.shown``) also gives each known part a name, ``Mt. Moon - B2F
(south part)``; ``go_to`` the map's own name is then ``ambiguous`` and lists its parts, each with where
you are, how many exits away it is, or "no way you have used reaches it"; a name sent back with those
words still finds the part. Since WP7.55 a map's parts follow the still objects standing on it now
(``parts.py``, "Objects"), so the links are built again whenever ``PartsBook.version`` changes
(``_sig``): Cerulean City's back yard, behind the small tree (26,32), is a part of its own, reached
through House 2's door and the hole in its back wall.

A part of the current map that a walk over a ledge leads into, with no exit (Route 24's north-east part into its
west part), is reached by that walk: ``toward(..., walks=True)`` gives a ``K_WALK`` link with 0 exits to go, whose
tiles are the part's ground, and the executor walks onto the nearest (WP7.66; before, go_to said "No way on to
Route 24 (west part) is known from here").

Ways shut by objects, and names given no more (WP7.71). A link whose exit is used from, or leads onto, ground that a
still object standing now shuts off (``PartsBook.closed``) is not followed (``closed_links_of``): a Cut tree stands again
whenever its map is loaded, and in Qwen 4 35B's game of Dec 9, 2026 go_to "Route 12 (west part)" was routed through
Lavender Town, Rock Tunnel and Route 9 for about 45 turns, to fail at Route 9's tree (2,8). When no known way is left,
``blocked_note`` searches again with the shut links and the splits that only objects make, and the no_route answer
names what stands in the way on the fewest exits ("On the ways you have used, the small tree at (2,8) in Route 9 stands
in the way"), only when each of them has been on screen, never how to clear it. A part name the texts gave and give no
more (``Explorer.retired``: a card-key shutter or a switch changed the ground and the parts were named again) is read
for ``explore.RETIRED_ACTS`` acts as the part that holds most of its ground now, with a note that says so (Luna T17106:
"Silph Co. - 2F (middle part)" had been "not a place you have been to" twenty turns after go_to had walked there).
"""
from __future__ import annotations

import heapq
import re
import unicodedata
from collections import deque
from dataclasses import dataclass, field, replace

from harness.gen3 import parts as _parts
from harness.gen3.explore import (
    K_EDGE, RETIRED_ACTS, Explorer, MapMemory, _groups, _shortener, _town_shortener,
)

MAX_SUGGESTIONS = 20
"""Names listed when a name is not known (nearest first) or could mean several; the rest are counted
(``Resolution.more``). Was 8 with no count until WP8.19: at turn 864 of a Dec 2, 2026 12B game
``go_to "OAK POKÉMON RESEARCH LAB"`` listed 8 places of Viridian City and Route 22, neither Pallet Town
nor the lab among them, and the model took it that the lab was not a place it knew."""
_PART_NOTE = re.compile(r"(part(?: around \(\d+,\d+\))?)\s*[:;,][^()]*\)\s*$")
"""The words an ambiguous go_to adds after a part's name (``: 3 exits away``), dropped from a name sent
back with them (WP7.43)."""


K_WALK = "walk"
"""``Link.kind`` of the way into another part of the same map that a walk takes over a ledge, with no exit
(``PlaceGuide.toward``, WP7.66). Never in ``links``: made only when that part is the place sent."""


NOOK = -2
"""``Link.part`` / ``dest_part`` of ground in no part of its map: ``NOOK - n`` for piece n (``PlaceGuide._nook``)."""


PAST = -1_000_000
"""``Link.part`` / ``dest_part`` of ground past a stop that turns everybody back as the story stands now
(``Explorer.shut_ground``, WP7.83): ``PAST - i`` for the map's row i. No walk leads there from the rest of the map; the
other way round the stop's scene itself puts the player back on its near side."""


SHUT_IN = -2_000_000
"""``Link.dest_part`` of ground that still objects standing now shut in (WP7.87, item 143): the way in is open and the
player arrives on the place, but no known way goes on from there. Mt. Ember's summit is entered at (9,15), under four
boulders that stand again on every visit: from its Summit Path, go_to "Mt. Ember - Summit" was refused 9 times ("things
standing now in Mt. Ember - Exterior shut off its exit mat (29,7)"), and each time Terra then walked there."""


def _in_nook(part: int | None) -> bool:
    return part is not None and PAST < part <= NOOK


def _order(node: tuple[str, int | None]) -> tuple[str, int]:
    return (node[0], -1 if node[1] is None else node[1])


MIN_SIGN_QUERY = 4
"""Letters a name needs before it is looked for in the signs read (``Resolution.signs``)."""
MAX_SIGNS = 2
"""Signs named at most for a name that is not a place."""


@dataclass(frozen=True)
class Link:
    """An exit of map ``source`` that leads to map ``dest`` (see the module docstring)."""
    source: str
    dest: str
    kind: str                           # door, entrance, mat, stairs, edge (explore.K_*)
    direction: str | None               # the side for an edge; the press for a mat or stairs
    tiles: tuple[tuple[int, int], ...]  # where to walk to (an edge: then press ``direction``)
    label: str                          # the exit as the explored text names it: "door (26,26)"
    part: int | None = None             # the part of ``source`` it is used from (None: one place; WP7.43)
    dest_part: int | None = None        # the part of ``dest`` it leads into (None: one place, or not known)

    @property
    def node(self) -> tuple[str, int | None]:
        return (self.source, self.part)

    @property
    def dest_node(self) -> tuple[str, int | None]:
        return (self.dest, self.dest_part)


@dataclass
class Resolution:
    """What a name means from map ``here`` (``PlaceGuide.resolve``)."""
    query: str
    here: str
    outcome: str
    """``go`` (a way is known), ``here`` (already there), ``unknown``, ``ambiguous``, ``no_route``."""
    goal: str | None = None
    """The full name of the place meant (``go``, ``here``, ``no_route``)."""
    goal_keys: frozenset[str] = frozenset()
    goal_nodes: frozenset[tuple[str, int | None]] = frozenset()
    """The (map, part) nodes of the place meant (WP7.43; a map of one place: (map, None) and its parts)."""
    goal_tiles: frozenset[tuple[str, int, int]] = frozenset()
    """(map, x, y) of the ground of the part meant, as the parts were when the name was resolved (WP7.64): a map's
    parts can be other parts once the player stands on it (``parts.py``, "Objects": the current map's own objects
    and blocks), so ``arrived`` goes by the tile the player stands on, not by part numbers. Empty for a whole map."""
    options: list[tuple[int, Link]] = field(default_factory=list)
    """``go``: the links of the current map toward the place, with the exits to go after taking
    each one included (so 1 means the link enters the place), fewest first."""
    names: list[str] = field(default_factory=list)
    """``unknown``: names that would work, nearest first; ``ambiguous``: the names it could mean.
    Short forms, as the explored text of the current place shows them. At most ``MAX_SUGGESTIONS``."""
    more: int = 0
    """How many names were left out of ``names`` past ``MAX_SUGGESTIONS``."""
    note: str = ""
    """``go``, ``here``, ``no_route`` of a map's plain name that has several parts (WP7.45): one sentence, with no
    final full stop, on the other parts (which one was meant, how far the others are); "" otherwise."""
    signs: list[tuple[str, int, int, str]] = field(default_factory=list)
    """``unknown``: the signs read whose text holds the name sent (or that the name holds), as (place,
    x, y, text) with the place's short form, at most ``MAX_SIGNS``: a name read on a sign is often
    the name the model uses for the building beside it ("OAK POKéMON RESEARCH LAB")."""
    why: str = ""
    """``no_route``: why no way is known, as a clause with no final full stop (``PlaceGuide.why_no_route``, WP7.76)."""


def fold(text: str) -> str:
    """A name as compared: no accents, case folded, runs of white space as one space."""
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(plain.casefold().split())


_OLD_NAMES = (("player's house", "your house"), ("players house", "your house"))
"""Folded words of names before WP7.13 and today's (``facts.place_label``): a go_to written from an
older memory or goal ("Player's House 1F") still finds the place."""


def old_names(folded: str) -> str:
    """A folded name with the words of older names replaced by today's."""
    for old, new in _OLD_NAMES:
        folded = folded.replace(old, new)
    return folded


class PlaceGuide:
    """Names and ways over one ``Explorer`` (the adapter's, so it always sees the memory as it
    is now). Pure: reads the memory only."""

    def __init__(self, explorer: Explorer):
        self.explorer = explorer
        self.shut: list[tuple[str, tuple[int, int]]] = []
        """(map, tile) of each way out that the last ``blocked_note`` named a thing standing on (WP7.78)."""

    # --- the graph -----------------------------------------------------------------

    def names(self) -> dict[str, str]:
        """Map key -> full name of every place the memory names."""
        out = {k: m.name for k, m in self.explorer.maps.items()}
        for link in self.links():
            out.setdefault(link.dest, self._dest_name(link))
        return out

    def _dest_name(self, link: Link) -> str:
        m = self.explorer.maps.get(link.source)
        for t in link.tiles:
            e = m.exits.get(t) if m is not None else None
            if e is None:
                continue
            if e.used and e.leads_to and self._key(e.leads_key, e.leads_to) == link.dest:
                return e.leads_to
            if e.came_from and self._key(e.came_key, e.came_from) == link.dest:
                return e.came_from
        return link.dest

    def _key(self, key: str | None, name: str | None) -> str | None:
        """The map an exit's record points to: its key, else the one map in memory with that name."""
        if key:
            return key
        if not name:
            return None
        found = [k for k, m in self.explorer.maps.items() if m.name == name]
        return found[0] if len(found) == 1 else None

    def _dest(self, m: MapMemory, tile: tuple[int, int]) -> str | None:
        e = m.exits.get(tile)
        if e is None:
            return None
        if e.used and e.leads_to:
            dest = self._key(e.leads_key, e.leads_to)
            if dest is not None:
                return dest
        if e.came_from:
            return self._key(e.came_key, e.came_from)
        return None

    def links_of(self, key: str) -> list[Link]:
        """The links of map ``key``, in reading order of their exit groups (a group whose tiles are used
        from two parts gives a link per part, WP7.43). Since WP7.71 without the links a still object standing now
        shuts (``closed_links_of``)."""
        return self._links_both(key)[0]

    def closed_links_of(self, key: str) -> list[Link]:
        """The links of map ``key`` that a still object standing now shuts off (WP7.71): the exit is used from, or
        leads onto, ground that no part holds now while the ground alone puts it in one (``PartsBook.closed``).
        Route 9's west edge to Cerulean City lies past the small tree (2,8), which stands again whenever the map is
        loaded: in Qwen 4 35B's game of Dec 9, 2026 (``runs/20261209-225644_*``, T13254 to 13298) ``go_to "Route 12
        (west part)"`` led through Lavender Town, Rock Tunnel and Route 9 for about 45 turns and failed at the tree."""
        return self._links_both(key)[1]

    def _links_both(self, key: str) -> tuple[list[Link], list[Link]]:
        every = self._all_links_of(key)
        book = self._book()
        if book is None or not hasattr(book, "closed"):
            return every, []
        # WP7.78 (items 68, 73): a way out used from ground no walk of its part reaches (``MapParts.pockets``: Icefall
        # Cave 1F's stairs (12,12), Dotted Hole 1F's (13,5)) is no link, but for a player who stands on that ground.
        # go_to had said "is through the next exit" of them, and then found no way to it (Terra T20526, T21542)
        raw = book.raw(key)
        every = [link for link in every if raw is None or link.kind == K_EDGE
                 or not all(raw.pocket_exit(link.kind, t) is not None for t in link.tiles) or self._at_hand(book, link)]
        shut = [link for link in every if self._shut(book, link) and not self._at_hand(book, link)]
        # shut only where it arrives: a way to the place itself, not through it (``SHUT_IN``); it stays among the shut ones
        # too, for ``blocked_note``'s words on the ways that go on
        ends = [replace(link, dest_part=SHUT_IN) for link in shut
                if not all(book.closed(link.source, t, link.kind) for t in link.tiles)]
        return [link for link in every if link not in shut] + ends, shut

    def _at_hand(self, book, link: Link) -> bool:
        """The player stands on map ``link.source`` and the planner's walks of the last reading reach the ground the
        link is used from (``Explorer.here_reach``; WP7.76): the link is open from where they are, though still objects
        shut that ground off from the rest of the map. On Mt. Ember's summit (Terra T15911) the exit mat (9,15) lies in
        a pocket under four boulders, too small to be a part; the player stood on it and go_to "One Island - House 1"
        was refused, while one DOWN later the same go_to walked 50 steps."""
        here = getattr(self.explorer, "here_reach", None)
        if here is None or here[0] != link.source:
            return False
        last = getattr(self.explorer, "_last", None)
        if last is not None and (last[0], last[1], last[2]) != here[:3]:
            return False                # the reading is not the player's position now
        reach = here[3] | {(here[1], here[2])}
        for t in link.tiles:
            u = book.use_tile(link.source, t, link.kind) if hasattr(book, "use_tile") else None
            if t in reach or (u is not None and u in reach):
                return True
        return False

    @staticmethod
    def _shut(book, link: Link) -> bool:
        """``closed_links_of``'s test of one link."""
        if link.source == link.dest:
            return False
        if all(book.closed(link.source, t, link.kind) for t in link.tiles):
            return True
        found = [book.arrival(link.source, t, link.kind, link.direction) for t in link.tiles]
        there = [f for f in found if f is not None and f[0] == link.dest]
        return bool(there) and all(book.closed(link.dest, f[1]) for f in there)

    def _all_links_of(self, key: str) -> list[Link]:
        m = self.explorer.maps.get(key)
        if m is None:
            return []
        book = self._book()
        mp = book.of(key) if book is not None else None
        dynamic = book.dynamic(key) if book is not None and hasattr(book, "dynamic") else frozenset()
        pads = book.pads(key) if mp is not None and hasattr(book, "pads") else {}
        out: list[Link] = []
        for g in _groups(m):
            # an elevator's door leads to the floor chosen inside, never to a fixed place (WP7.64): no link
            dests = {t: (None if t in dynamic else self._dest(m, t)) for t in g.tiles}
            known = sorted({d for d in dests.values() if d is not None and d != key})
            for dest in known:
                tiles = tuple(t for t in g.tiles if dests[t] == dest or (dests[t] is None and len(known) == 1))
                parts = [mp.exit_part(g.kind, t) for t in tiles] if mp is not None else [None] * len(tiles)
                parts = [(self._nook(book, key, g.kind, t) if p is None else p, self._lands(book, key, g, t, dest))
                         for t, p in zip(tiles, parts)]
                parts = [(p if (q := self._past(key, t, g.kind)) is None else q, there)        # WP7.83
                         for t, (p, there) in zip(tiles, parts)]
                for p, nook in dict.fromkeys(parts):
                    mine = tuple(t for t, q in zip(tiles, parts) if q == (p, nook))
                    there = nook if nook is not None else \
                        book.lead_part(key, mine, g.kind, g.direction, dest) if book is not None else None
                    out.append(Link(key, dest, g.kind, g.direction, mine, g.label(), p, there))
            # A warp pad used, or arrived on, that leads into another part of this same map (WP7.64): a link
            # from part to part, as an exit to another map is.
            for t in g.tiles:
                if t in pads and dests[t] == key:
                    p, q = mp.exit_part(g.kind, t), mp.near(pads[t])
                    if p is not None and q is not None and p != q:
                        out.append(Link(key, key, g.kind, g.direction, (t,), g.label(), p, q))
        return out

    @staticmethod
    def _nook(book, key: str, kind: str | None, tile) -> int | None:
        """The node part of ground that is in no part of map ``key`` (``PartsBook.nook``, WP7.80), as a negative number
        of its own, or None. Before, such ground counted as the whole map: go_to "Cerulean Cave - B1F" walked from 2F
        into 1F, said B1F was "through the next exit", the stairs (1,7), and found no way to them (Terra T23583, T23595,
        T23906); go_to "Five Island" crossed into Water Labyrinth at (65,0), shut in by rocks (T22755, T22920)."""
        n = book.nook(key, kind, tile) if book is not None and hasattr(book, "nook") else None
        return None if n is None else NOOK - n

    def _past(self, key: str, tile, kind: str | None = None) -> int | None:
        """The node part of ground past a stop of map ``key`` that turns everybody back now (``PAST``, WP7.83): of
        ``tile``, or of the ground a way out of ``kind`` there is used from; else None."""
        rows = getattr(self.explorer, "shut_ground", None)
        if not rows or key not in rows:
            return None
        book = self._book()
        use = book.use_tile(key, tile, kind) if kind is not None and hasattr(book, "use_tile") else None
        i = self.explorer.past_shut(key, use if use is not None else tile)
        return None if i is None else PAST - i

    def _lands(self, book, key: str, g, tile, dest: str) -> int | None:
        """``_past`` or ``_nook`` of the tile that the way out at ``tile`` of group ``g`` leads onto."""
        if book is None or not hasattr(book, "nook"):
            return None
        found = book.arrival(key, tile, g.kind, g.direction)
        if found is None or found[0] != dest:
            return None
        past = self._past(dest, found[1], "mat")
        return past if past is not None else self._nook(book, dest, None, found[1])

    def links(self) -> list[Link]:
        return [link for key in sorted(self.explorer.maps) for link in self.links_of(key)]

    # --- parts (WP7.43) ----------------------------------------------------------------

    def _book(self):
        return getattr(self.explorer, "parts", None)

    def node(self, key: str) -> tuple[str, int | None]:
        """The node the player is on in map ``key``: (key, the part of the tile the memory last read
        there), or (key, None) for a map of one place (or when the player is not on it)."""
        book = self._book()
        last = getattr(self.explorer, "_last", None)
        if last is None or last[0] != key:
            return (key, None)
        past = self._past(key, (last[1], last[2]))
        if past is not None:
            return (key, past)
        nook = self._nook(book, key, None, (last[1], last[2]))      # WP7.80
        if nook is not None:
            return (key, nook)
        mp = book.of(key) if book is not None else None
        if mp is None:
            return (key, None)
        return (key, mp.near((last[1], last[2])))     # on stairs just arrived on: the tile beside

    def nodes_of(self, key: str) -> frozenset[tuple[str, int | None]]:
        """Every node of map ``key``: (key, None), one per part and one per piece of ground in no part (WP7.80)."""
        book = self._book()
        mp = book.of(key) if book is not None else None
        raw = book.raw(key) if book is not None and hasattr(book, "raw") else None
        return frozenset({(key, None)} | ({(key, p.index) for p in mp.parts} if mp is not None else set())
                         | ({(key, NOOK - n) for n in raw.nooks.values()} if raw is not None else set())
                         | {(key, PAST - i) for i in range(len(self._shut_rows(key)))} | {(key, SHUT_IN)})

    def _shut_rows(self, key: str) -> list:
        return getattr(self.explorer, "shut_ground", {}).get(key, [])

    def _front(self, key: str, i: int) -> tuple[str, int | None]:
        """The node on the near side of row ``i`` of ``Explorer.shut_ground[key]``: where its scene puts the player."""
        book = self._book()
        mp = book.of(key) if book is not None else None
        return (key, mp.near(self._shut_rows(key)[i][2]) if mp is not None else None)

    def _sig(self) -> tuple:
        """What the links depend on, cheaply: kept results are used while it stays the same."""
        maps = self.explorer.maps
        known = sum(1 for m in maps.values() for e in m.exits.values() if e.used or e.came_from)
        book = self._book()
        here = getattr(self.explorer, "here_reach", None)
        return (id(maps), len(maps), known, getattr(self.explorer, "visits", 0), getattr(self.explorer, "acts", 0),
                id(book), getattr(book, "version", 0),     # the objects standing (WP7.55)
                None if here is None else (here[0], here[1], here[2], len(here[3])),       # WP7.76
                tuple((k, r[0], r[1]) for k, rows in sorted(getattr(self.explorer, "shut_ground", {}).items())
                      for r in rows))                                                      # WP7.83

    def _edges(self) -> dict[tuple[str, int | None], list[tuple[tuple[str, int | None], int]]]:
        """Node -> (node, exits) of each link (1) and each walk over a ledge into another part (0)."""
        sig = self._sig()
        memo = getattr(self.explorer, "_edge_memo", None)      # kept on the memory: every guide shares it
        if memo is not None and memo[0] == sig:
            return memo[1]
        out: dict[tuple[str, int | None], list[tuple[tuple[str, int | None], int]]] = {}
        for link in self.links():
            out.setdefault(link.node, []).append((link.dest_node, 1))
        for key, rows in sorted(getattr(self.explorer, "shut_ground", {}).items()):
            for i in range(len(rows)):           # the stop's scene puts whoever comes from the far side back here
                out.setdefault((key, PAST - i), []).append((self._front(key, i), 0))
        book = self._book()
        if book is not None:
            for key in sorted(self.explorer.maps):
                mp = book.of(key)
                for p in mp.parts if mp is not None else ():
                    for q in sorted(p.reach):
                        out.setdefault((key, p.index), []).append(((key, q), 0))
        self.explorer._edge_memo = (sig, out)
        return out

    @staticmethod
    def _search(start: set, edges: dict) -> dict:
        """Fewest exits from any of ``start`` to each node over ``edges`` (0-1 breadth-first)."""
        hops = {n: 0 for n in start}
        queue = deque(sorted(start, key=_order))
        while queue:
            k = queue.popleft()
            for n, cost in edges.get(k, ()):
                h = hops[k] + cost
                if n not in hops or h < hops[n]:
                    hops[n] = h
                    if cost:
                        queue.append(n)
                    else:
                        queue.appendleft(n)
        return hops

    def node_hops_from(self, start: tuple[str, int | None]) -> dict[tuple[str, int | None], int]:
        """Exits to go from node ``start`` to each node a known way leads to."""
        return self._search({start}, self._edges())

    def node_hops_to(self, goals) -> dict[tuple[str, int | None], int]:
        """Exits to go from each node that has a known way to one of the nodes ``goals`` (0 for those)."""
        back: dict = {}
        for n, outs in self._edges().items():
            for m, cost in outs:
                back.setdefault(m, []).append((n, cost))
        return self._search(set(goals), back)

    def reached_parts(self, here: str) -> dict[str, dict[int | None, int]]:
        """By map: the exits to go from the player's node (``node(here)``) to each of its nodes reached."""
        start = self.node(here)
        memo = getattr(self.explorer, "_from_memo", None)
        sig = (self._sig(), start)
        if memo is not None and memo[0] == sig:
            return memo[1]
        out: dict[str, dict[int | None, int]] = {}
        for (key, part), n in self.node_hops_from(start).items():
            out.setdefault(key, {})[part] = n
        self.explorer._from_memo = (sig, out)
        return out

    def reached_tiles(self, here: str, key: str, tiles: set[tuple[int, int]]) -> set[tuple[int, int]]:
        """``tiles`` of map ``key`` that lie in a part a known way from the player reaches (all of them for a
        map of one place, or when a way into it with no known part is known)."""
        book = self._book()
        mp = book.of(key) if book is not None else None
        if mp is None:
            return tiles
        parts = self.reached_parts(here).get(key, {})
        if None in parts:
            return tiles
        return {t for t in tiles if mp.part_of(t) in parts}

    def toward(self, here: str, goals, walks: bool = False) -> list[tuple[int, Link]]:
        """The links the player can take from where they stand on map ``here`` (their part, and the parts a
        walk from it leads into) that are a first step of a shortest known way to one of ``goals`` (map
        keys, or (map, part) nodes), as (exits to go after it, link), fewest first, then reading order.
        ``walks``: when a goal part is one a walk over a ledge leads into from here, with no exit, a ``K_WALK``
        link into it, with 0 exits to go (WP7.66; ``resolve`` and ``next_place``, for go_to); else none."""
        nodes = set()
        for g in goals:
            nodes |= set(self.nodes_of(g)) if isinstance(g, str) else {tuple(g)}
        hops = self.node_hops_to(nodes)
        start = self.node(here)
        walk = self._search({start}, {n: [e for e in outs if e[1] == 0] for n, outs in self._edges().items()})
        if start not in hops:
            return []
        if hops[start] == 0 and start not in nodes:
            if not walks:
                return []
            # WP7.66: the place is a part of this map a walk leads into, over a ledge, with no exit at all
            # (Route 24's north-east part jumps a ledge into its west part): the walk itself is the way
            return [(0, link) for link in self._walk_links(here, start, nodes, walk)]
        options = [(hops[link.dest_node] + 1, link) for link in self.links_of(here)
                   if link.node in walk and link.dest_node in hops and hops[link.dest_node] + 1 == hops[start]]
        options.sort(key=lambda o: (o[0], o[1].tiles[0][1], o[1].tiles[0][0]))
        return options

    def _closed_here(self, here: str, nodes) -> list[tuple[int, Link]]:
        """With no known way from where the player stands: the ways out of this same map that lead on to ``nodes`` but
        that no walk reaches now, as ``toward`` gives its own: those used from ground in no part (``NOOK``) and those
        only something standing in this map shuts off (its ground alone joins them to the player; WP7.80, item 87).
        The walk to the first is planned, and the answer is walk_to's own reason. On Victory Road 1F, behind the boulder
        at (7,19), go_to "Route 23" had read "the exits you have used lead from there toward here, not back (a ledge or a
        hole goes one way)" of the exit mat (11,20), used 2,701 times (Luna T49278, T49482, T49574). None when the place is
        a part of this same map: what keeps the two apart says it (``blocked_note``), not an exit out and back in."""
        if any(n[0] == here for n in nodes):
            return []
        hops = self.node_hops_to(nodes)
        book, last = self._book(), getattr(self.explorer, "_last", None)
        g = book.ground(here) if book is not None and hasattr(book, "ground") and last is not None and last[0] == here else None
        mine = g.near((last[1], last[2])) if g is not None else None

        def shut(link: Link) -> bool:
            if _in_nook(link.part):
                return True
            if link.part is not None and link.part <= PAST:        # a stop, not a thing: ``why_no_route`` says it
                return False
            return mine is not None and link.part is not None and any(
                g.exit_part(link.kind, t) == mine for t in link.tiles)

        found = [(hops[link.dest_node] + 1, link) for link in self.links_of(here) if link.dest_node in hops and shut(link)]
        return sorted(found, key=lambda o: (o[0], o[1].tiles[0][1], o[1].tiles[0][0]))

    def _walk_links(self, here: str, start, nodes, walk) -> list[Link]:
        """A ``K_WALK`` link per part of ``nodes`` on map ``here`` that a walk from ``start`` (over ledges, no exit)
        leads into: its tiles are that part's ground, to walk onto (``Executor._go``)."""
        book = self._book()
        mp = book.of(here) if book is not None else None
        if mp is None:
            return []
        out = []
        for key, p in sorted((n for n in nodes if n in walk and n[0] == here and n[1] is not None), key=_order):
            if 0 <= p < len(mp.parts):
                word = self.part_word(here, p) or mp.parts[p].word
                tiles = tuple(sorted(mp.parts[p].tiles, key=lambda t: (t[1], t[0])))
                out.append(Link(here, here, K_WALK, None, tiles, f"ground of the {word}", start[1], p))
        return out

    def hops_to(self, goals: frozenset[str]) -> dict[str, int]:
        """Exits to go from each map that has a known way to one of ``goals`` (0 for the goals); for a map
        of several parts, the fewest over its parts."""
        nodes = set()
        for g in goals:
            nodes |= self.nodes_of(g)
        out: dict[str, int] = {}
        for (key, _), n in self.node_hops_to(nodes).items():
            out[key] = min(n, out.get(key, n))
        return out

    def hops_from(self, here: str) -> dict[str, int]:
        """Exits to go from where the player stands on map ``here`` to each map with a known way from it;
        for a map of several parts, the fewest over the parts reached (``reached_parts`` says which)."""
        return {key: min(parts.values()) for key, parts in self.reached_parts(here).items()}

    def part_word(self, key: str, part: int | None) -> str | None:
        """``south part`` when map ``key`` is spoken of as parts and ``part`` is one of those known."""
        book = self._book()
        m = self.explorer.maps.get(key)
        mp = book.shown(m, key) if book is not None and m is not None else None
        if mp is None or part is None or part not in book.known(m, key):
            return None
        return mp.parts[part].word

    def node_name(self, node: tuple[str, int | None]) -> str:
        """The full name of a node: the map's, with the part's word when it is spoken of as parts."""
        key, part = node
        name = self.names().get(key, key)
        word = self.part_word(key, part)
        return f"{name} ({word})" if word else name

    # --- names ---------------------------------------------------------------------

    def resolve(self, query: str, here: str) -> Resolution:
        """What ``query`` means from map ``here``, and the first exits toward it."""
        names = self.names()
        short = _shortener(names.get(here, ""))
        q = old_names(fold(_PART_NOTE.sub(r"\1)", query)))
        by_name: dict[str, set[str]] = {}
        for k, n in names.items():
            by_name.setdefault(n, set()).add(k)
        nodes_by_name: dict[str, set[tuple[str, int | None]]] = {}    # a place spoken of as parts (WP7.43)
        split: dict[str, list[str]] = {}                              # a map's name -> its parts' names
        for k, n in names.items():
            nodes_by_name.setdefault(n, set()).update(self.nodes_of(k))
            for p in self._known(k):
                pn = f"{n} ({self.part_word(k, p)})"
                by_name.setdefault(pn, set()).add(k)
                nodes_by_name.setdefault(pn, set()).add((k, p))
                split.setdefault(n, []).append(pn)
        town = _town_shortener(names.get(here, ""))      # the short form a name may be sent in (WP7.49)
        exact = sorted(n for n in by_name if q and q in (fold(n), fold(town(n))))
        part = [] if exact else sorted(n for n in by_name if q and q in fold(n))
        found = exact or part
        note = ""
        if not found:
            renamed = self._renamed(q, town, by_name, short)
            if renamed is not None:
                found, note = [renamed[0]], renamed[1]
        if not found:
            node = self._unspoken(q, town, names)
            if node is not None and not self._sealed_node(node):
                found = [names[node[0]]]
            elif node is not None:
                goal, nodes = query.strip(), frozenset([node])
                return Resolution(query, here, "no_route", goal=goal, goal_keys=frozenset([node[0]]), goal_nodes=nodes,
                                  goal_tiles=self._ground(nodes),
                                  why=f"{goal} can only be seen from elsewhere: nothing leads onto that ground")
        if len(found) == 1 and found[0] in split:
            chosen = self._choose_part(found[0], split[found[0]], nodes_by_name, short, here)
            if chosen is None:          # no part is reachable by the ways used: list them all
                return Resolution(query, here, "ambiguous", names=[self._part_note(pn, nodes_by_name[pn], short, here)
                                                                   for pn in split[found[0]]])
            found, note = [chosen[0]], chosen[1]
        if len(found) != 1:
            if found:
                listed = [short(n) for n in found]
                return Resolution(query, here, "ambiguous", names=listed[:MAX_SUGGESTIONS],
                                  more=max(0, len(listed) - MAX_SUGGESTIONS))
            reach = self.hops_from(here)
            visits = {k: m.visit for k, m in self.explorer.maps.items()}
            order = sorted((k for k in reach if k != here), key=lambda k: (reach[k], -visits.get(k, 0), names.get(k, k)))
            shown = list(dict.fromkeys(short(names[k]) for k in order if k in names))
            return Resolution(query, here, "unknown", names=shown[:MAX_SUGGESTIONS],
                              more=max(0, len(shown) - MAX_SUGGESTIONS), signs=self._signs(q, short))
        goal = found[0]
        goals = frozenset(by_name[goal])
        nodes = frozenset(nodes_by_name[goal])
        tiles = self._ground(nodes)
        if self.node(here) in nodes:
            return Resolution(query, here, "here", goal=goal, goal_keys=goals, goal_nodes=nodes, goal_tiles=tiles,
                              note=note)
        # Only links that bring the place closer (a shortest chain): a detour through a side room
        # would come back to the same exit on the next go_to.
        options = self.toward(here, nodes, walks=True) or self._closed_here(here, nodes)
        if not options:
            return Resolution(query, here, "no_route", goal=goal, goal_keys=goals, goal_nodes=nodes,
                              goal_tiles=tiles, note=note, why=self.why_no_route(here, nodes, short(goal), short))
        return Resolution(query, here, "go", goal=goal, goal_keys=goals, goal_nodes=nodes, goal_tiles=tiles,
                          options=options, note=note)

    def _unspoken(self, q: str, town, names: dict[str, str]) -> tuple[str, int] | None:
        """The node of a part the texts do not name (any more), sent as ``q`` (folded): its ground was on screen, but the
        map is spoken of as one place, or the part is one nothing leads to (WP7.82: until then Route 17 was "Route 17
        (west part)" and "(east part)", as goals and memory entries still have it). None for any other name."""
        book = self._book()
        if book is None:
            return None
        for key, name in names.items():
            mp, m = book.of(key), self.explorer.maps.get(key)
            known = self._known(key)
            for p in mp.parts if mp is not None and m is not None else ():
                full = f"{name} ({p.word})"
                if p.index not in known and q in (fold(full), fold(town(full))) and not p.tiles.isdisjoint(m.seen):
                    return (key, p.index)
        return None

    def _sealed_node(self, node: tuple[str, int]) -> bool:
        """No way leads to the ground of ``node``, and the player never stood there (``PartsBook.sealed``)."""
        book, m = self._book(), self.explorer.maps.get(node[0])
        tiles = book.of(node[0]).parts[node[1]].tiles
        return tiles <= book.sealed_tiles(node[0]) and tiles.isdisjoint(m.stood)

    def _renamed(self, q: str, town, by_name: dict, short) -> tuple[str, str] | None:
        """A part name the texts gave and give no more (``Explorer.retired``, within ``RETIRED_ACTS`` acts), sent as
        ``q`` (folded): (the name of the part that holds most of its ground now, or the map's name when the map is one
        place now, and the sentence that says so, with no final full stop); None otherwise. WP7.71: a Silph Co. card
        key shutter opened on 2F and its "north-west" and "middle" parts became "east" (Luna T17086); the next go_to
        "Silph Co. - 2F (north-west part)" was refused as "not a place you have been to"."""
        ex = self.explorer
        book = self._book()
        retired = getattr(ex, "retired", None)
        if not retired or book is None:
            return None
        names = self.names()
        for old, (key, tiles, act) in sorted(retired.items(), key=lambda r: -r[1][2]):
            if ex.acts - act > RETIRED_ACTS or q not in (fold(old), fold(town(old))):
                continue
            plain = names.get(key)
            if plain is None:
                continue
            new = plain
            if self._known(key):
                mp = book.of(key)
                share = {p: len(mp.parts[p].tiles & tiles) for p in self._known(key)}
                p = max(share, key=lambda p: (share[p], -p))
                if not share[p]:
                    continue
                new = f"{plain} ({mp.parts[p].word})"
            if new not in by_name:
                continue
            return new, f"{short(old)} is now part of {short(new)}: the ground there changed"
        return None

    # --- what stands in the way of a way used before (WP7.71) -------------------------------------

    def why_no_route(self, here: str, goals, goal: str, short=lambda n: n) -> str:
        """Why go_to finds no way from map ``here`` to the nodes ``goals`` (the place ``goal``), as a clause with no
        final full stop (WP7.76). Before, every such answer read "go_to only follows exits whose other end you know
        ... never a trip by Fly or by boat", also when a Strength boulder split Mt. Ember's exterior (Terra T14702)
        and when the way was open (T15911, ``_at_hand``). In order: what stands in the way on the fewest exits of a
        way that objects standing now close (``blocked_note``: named when each was seen, else said to be there);
        that no chain of exits used joins here to the place (the one case for Fly and boats); else that the ways
        used go one way."""
        stop = self.past_shut_to(here, goals)
        if stop is not None:
            return self.shut_words(stop, short)
        blocked = self.blocked_note(here, goals, short, generic=True)
        if blocked:
            return blocked[0].lower() + blocked[1:]
        shut_in = self._shut_in(here, goals, goal, short)
        if shut_in:
            return shut_in
        # the ways used, each way round: when they do not join here to the place at all, the trips between them were
        # not through exits (Fly, a boat); when they do, only one way round (a ledge, a hole)
        undirected: dict = {}
        for n, outs in self._edges().items():
            for m, _ in outs:
                undirected.setdefault(n, set()).add(m)
                undirected.setdefault(m, set()).add(n)
        start = self.node(here)
        seen, todo = {start}, [start]
        for k in self.nodes_of(here):          # the other parts of this map: a walk the planner may not know of
            if k not in seen:
                seen.add(k)
                todo.append(k)
        while todo:
            for m in undirected.get(todo.pop(), ()):
                if m not in seen:
                    seen.add(m)
                    todo.append(m)
        if not seen & set(goals) and not self._been(goals):
            # WP7.82: ground the screen showed and no visit reached (Terra T24531, T25064, T25077, T25150)
            return f"you have only seen {goal} from elsewhere, and no way you have used reaches it"
        if not seen & set(goals):
            return (f"no exits you have used join this place to {goal}: you went between them some other way, such as "
                    "Fly or a boat, and go_to only follows exits and the ground between them")
        hops = self.node_hops_to(goals)
        used = [(hops[link.dest_node], link) for link in self.links_of(here) if link.dest_node in hops]
        if used:            # WP7.80: a used exit of this map does lead there, only no walk from here reaches its ground
            link = min(used, key=lambda f: (f[0], f[1].tiles))[1]
            # WP7.93: where it leads, as the exit lines say it (Qwen 4 T16999 named Pokémon Mansion 2F's stairs (9,3)
            # without where they go)
            return (f"the known way there is this place's {link.label}, leading to {short(self.node_name(link.dest_node))}, "
                    "on ground that no way you have used reaches from here")
        return ("the exits you have used lead from there toward here, not back (a ledge or a hole goes one way): go_to "
                "only follows exits whose other end you know (ones you went through or came out of) and the ground "
                "between them")

    def past_shut_to(self, here: str, goals) -> tuple[str, tuple[int, int]] | None:
        """(map, the tile the player was stopped on last) of the first stop that turns everybody back now on the way
        with the fewest exits from map ``here`` to the nodes ``goals``, when every known way leads past one; None when a
        way is known, or none would be without the stops (WP7.83)."""
        rows = getattr(self.explorer, "shut_ground", None)
        if not rows:
            return None
        sig = (self._sig(), here, self.node(here))
        memo = getattr(self.explorer, "_past_memo", None)
        if memo is None or memo[0] != sig:
            edges = {n: list(outs) for n, outs in self._edges().items()}
            for key in rows:
                for i in range(len(rows[key])):
                    edges.setdefault(self._front(key, i), []).append(((key, PAST - i), 0))
            start = self.node(here)
            plain, hops, back = self.node_hops_from(start), {start: 0}, {}
            queue = deque([start])
            while queue:
                n = queue.popleft()
                for m, cost in edges.get(n, ()):
                    h = hops[n] + cost
                    if m not in hops or h < hops[m]:
                        hops[m], back[m] = h, n
                        queue.append(m) if cost else queue.appendleft(m)
            memo = self.explorer._past_memo = (sig, plain, hops, back)
        _, plain, hops, back = memo
        goals = set(goals)
        if any(g in plain for g in goals):
            return None
        found = [g for g in goals if g in hops]
        if not found:
            return None
        n, crossed = min(found, key=lambda g: (hops[g], _order(g))), []
        while n in back:
            if n[1] is not None and n[1] <= PAST and back[n][0] == n[0]:
                crossed.append(n)
            n = back[n]
        if not crossed:
            return None
        key, part = crossed[-1]
        m = self.explorer.maps[key]
        row = [t for t in rows[key][PAST - part][0] if t in m.stops]
        return key, max(row, key=lambda t: (m.stops[t], t in m.stood, -t[1], -t[0]))

    def shut_words(self, stop: tuple[str, tuple[int, int]], short=lambda n: n) -> str:
        """``the way there was stopped at (23,33) in Vermilion City by "Ah, you have a RAINBOW PASS." (3 times, last 12
        turns ago)`` for a stop of ``past_shut_to``."""
        key, (x, y) = stop
        place = short(self.names().get(key, key))
        return f"the way there was stopped at ({x},{y}) in {place} {self.explorer.stop_words(key, (x, y))}"

    def shut_place_note(self, text: str, here: str) -> str | None:
        """"The way to S.S. Anne - B1F Room 4 was stopped at (23,33) in Vermilion City by "..." (3 times, last 12 turns
        ago)." for a goal that names a place (its full label, the longest one named) with no known way from map ``here``
        but past a stop that turns everybody back as the story stands now (``past_shut_to``), else None."""
        if not getattr(self.explorer, "shut_ground", None):
            return None
        said = fold(text)
        named = sorted(((k, n) for k, n in self.names().items() if k != here and re.search(rf"(?<!\w){re.escape(fold(n))}(?!\w)", said)),
                       key=lambda kn: -len(kn[1]))
        if not named:
            return None
        name = named[0][1]
        stop = self.past_shut_to(here, {n for k, m in named if m == name for n in self.nodes_of(k)})
        return None if stop is None else f"The way to {name} {self.shut_words(stop).removeprefix('the way there ')}."

    def _been(self, goals) -> bool:
        """The player has stood on the ground of one of the nodes ``goals`` (WP7.82). A node with no part, or one not
        known to be ground of its own, counts as stood on: its map is in the memory because the player was there."""
        book = self._book()
        for key, part in goals:
            mp = book.of(key) if book is not None and part is not None and part >= 0 else None
            m = self.explorer.maps.get(key)
            if mp is None or m is None or part >= len(mp.parts) or not mp.parts[part].tiles.isdisjoint(m.stood):
                return True
        return False

    def _shut_in(self, here: str, goals, goal: str, short) -> str:
        """For ``why_no_route``: when the known way to ``goals`` leaves a map that the ways used reach from a piece of
        ground of its own there that they do not reach (``_nook``, WP7.80), a clause naming that way out; else ""."""
        hops = self.node_hops_to(goals)
        reached = {n[0] for n in self.node_hops_from(self.node(here))}
        found = [(hops[link.dest_node], link) for link in self.links()
                 if _in_nook(link.part) and link.source in reached - {here}
                 and link.dest_node in hops and link.source not in {n[0] for n in goals}]
        if not found:
            return ""
        link = min(found, key=lambda f: (f[0], f[1].source, f[1].tiles))[1]
        return (f"the known way to {goal} leaves {short(self.names().get(link.source, link.source))} by the {link.label}, "
                "from a piece of ground there that no way you have used leads to from here")

    def blocked_note(self, here: str, goals, short=lambda n: n, generic: bool = False) -> str:
        """For a go_to with no known way (``no_route``): when a way would be known but for still objects standing
        now (a link ``closed_links_of`` leaves out, or two parts of a map that only objects split), one sentence
        naming them on the fewest exits of such a way, with no final full stop ("On the ways you have used, the
        small tree at (2,8) in Route 9 stands in the way"); "" otherwise, or when one of them has not been seen.
        Never how to clear them."""
        self.shut = []
        book = self._book()
        if book is None or not hasattr(book, "split_by"):
            return ""
        start = self.node(here)
        goals = set(goals)
        edges: dict = {}
        for n, outs in self._edges().items():
            edges.setdefault(n, []).extend((m, c, None) for m, c in outs)
        for key in sorted(self.explorer.maps):
            for link in self.closed_links_of(key):
                for src, dst, ghost in self._ghost_links(book, link):
                    edges.setdefault(src, []).append((dst, 1, ghost))
            mp, g = book.of(key), None
            if mp is not None:
                g = book.ground(key)
            if mp is not None and g is not None:
                for p in mp.parts:
                    for q in mp.parts:
                        if p.index != q.index and q.index not in p.reach \
                                and g.part_of(min(p.tiles)) == g.part_of(min(q.tiles)) is not None:
                            edges.setdefault((key, p.index), []).append(
                                ((key, q.index), 0, ("split", key, p.index, q.index)))
        best: dict = {start: (0, 0)}
        back: dict = {}
        heap = [(0, 0, _order(start), start)]
        end = None
        while heap:
            cost, ghosts, _, n = heapq.heappop(heap)
            if (cost, ghosts) != best.get(n):
                continue
            if n in goals:
                end = n
                break
            for m, c, ghost in edges.get(n, ()):
                nc = (cost + c, ghosts + (ghost is not None))
                if m not in best or nc < best[m]:
                    best[m] = nc
                    back[m] = (n, ghost)
                    heapq.heappush(heap, (nc[0], nc[1], _order(m), m))
        if end is None:
            return ""
        found: list = []
        n = end
        while n in back:
            n, ghost = back[n]
            if ghost is not None:
                found.append(ghost)
        if not found:
            return ""
        names = []
        for ghost in reversed(found):
            words = self._ghost_words(book, ghost, short)
            if words is None:
                if not generic:
                    return ""
                return f"On the ways you have used, {self._ghost_generic(ghost, short)}"     # WP7.76
            if words not in names:
                names.append(words)
        joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        verb = "stands" if len(names) == 1 and " and " not in names[0] else "stand"
        return f"On the ways you have used, {joined} {verb} in the way"

    def _ghost_links(self, book, link: Link) -> list:
        """(from node, to node, ghost) for a link shut by still objects: from the parts beside the ground it is used
        from (or its own part), to the parts beside the ground it leads onto (or the part it leads into)."""
        src_shut = all(book.closed(link.source, t, link.kind) for t in link.tiles)
        srcs = [(n, None) for n in self._beside(book, link.source, link.tiles[0], link.kind)] if src_shut \
            else [(link.node, None)]
        found = book.arrival(link.source, link.tiles[0], link.kind, link.direction)
        dst_shut = found is not None and found[0] == link.dest and book.closed(link.dest, found[1])
        dsts = [(n, found[1]) for n in self._beside(book, link.dest, found[1], None)] if dst_shut \
            else [(link.dest_node, None)]
        out = []
        for src, _ in srcs:
            for dst, arrived in dsts:
                ghost = ("link", link, src if src_shut else None, dst if dst_shut else None, arrived)
                out.append((src, dst, ghost))
        return out

    @staticmethod
    def _beside(book, key: str, tile, kind: str | None) -> list[tuple[str, int | None]]:
        """The nodes of map ``key`` whose ground the ground at ``tile`` (shut off now) is part of, by the ground
        alone: (key, None) for a map of one part."""
        mp = book.of(key)
        if mp is None:
            return [(key, None)]
        g, u = book.ground(key), book.use_tile(key, tile, kind)
        if g is None or u is None:
            return []
        gp = g.part_of(u)
        return [(key, p.index) for p in mp.parts if g.part_of(min(p.tiles)) == gp]

    def _ghost_generic(self, ghost, short) -> str:
        """``things standing now in Mt. Ember - Exterior keep its east part and its west part apart`` for a split or
        shut link of ``blocked_note`` whose objects are not all seen, or too many to name (WP7.76)."""
        names = self.names()
        if ghost[0] == "split":
            _, key, p, q = ghost
            place = short(names.get(key, key))
            a, b = self.part_word(key, p), self.part_word(key, q)
            if a and b:
                return f"things standing now in {place} keep its {a} and its {b} apart"
            return f"things standing now in {place} split it"
        link = ghost[1]
        return f"things standing now in {short(names.get(link.source, link.source))} shut off its {link.label}"

    def _ghost_words(self, book, ghost, short) -> str | None:
        """``the small tree at (2,8) in Route 9`` for one shut link or split of ``blocked_note``, or None."""
        from harness.gen3.parts import _nearest, things_words
        names = self.names()
        on: list[str] = []
        if ghost[0] == "split":
            _, key, p, q = ghost
            mp = book.of(key)
            a = min(mp.parts[p].tiles)
            pairs = [(key, a, _nearest(mp.parts[q].tiles, a))]
        else:
            _, link, src, dst, arrived = ghost
            pairs = []
            for key, node, at, kind in ((link.source, src, link.tiles[0], link.kind), (link.dest, dst, arrived, None)):
                if node is None:
                    continue
                u = book.use_tile(key, at, kind)
                # WP7.78, item 74: it stands on the way out itself (a boulder on Victory Road 1F's exit mat (11,20))
                words = things_words(self.explorer, key, [u]) if u is not None else None
                if words is not None:
                    self.shut.append((key, u))
                    on.append(f"{words} in {short(names.get(key, key))}")
                else:
                    pairs.append((key, u, self._partner(book, node, u)))
        out = list(on)
        for key, a, b in pairs:
            if a is None or b is None:
                return None
            tiles = book.split_by(key, a, b)
            words = things_words(self.explorer, key, tiles) if tiles else None
            if words is None:
                return None
            out.append(f"{words} in {short(names.get(key, key))}")
        return " and ".join(out) if out else None

    @staticmethod
    def _partner(book, node: tuple[str, int | None], at) -> tuple[int, int] | None:
        """The tile of ``node``'s ground nearest ``at``."""
        from harness.gen3.parts import _nearest
        key, p = node
        mp = book.raw(key)
        if mp is None or at is None or not mp.parts:
            return None
        part = mp.parts[p] if p is not None and 0 <= p < len(mp.parts) else max(mp.parts, key=lambda q: len(q.tiles))
        return _nearest(part.tiles, at)

    def _ground(self, nodes) -> frozenset[tuple[str, int, int]]:
        """``Resolution.goal_tiles`` of ``nodes``: empty when one of them is a whole map (part None)."""
        if any(p is None for _, p in nodes):
            return frozenset()
        book = self._book()
        out = set()
        for key, p in nodes:
            mp = book.of(key) if book is not None else None
            if mp is not None and 0 <= p < len(mp.parts):
                out |= {(key, x, y) for x, y in mp.parts[p].tiles}
        return frozenset(out)

    def _choose_part(self, plain: str, parts: list[str], nodes_by_name, short, here: str) -> tuple[str, str] | None:
        """A map's plain name sent as a go_to (WP7.45): the one of its ``parts`` (full names) to go to, with a
        sentence on the others, or None when no part is reachable by the ways used. The part the player stands
        in; else the nearest by exits (a walk over a ledge counts 0), ties to the part with more tiles, then to
        the name. Before WP7.45 the name was always ambiguous, and listed parts that no way reaches."""
        start = self.node(here)
        hops = self.node_hops_from(start)
        book = self._book()

        def node_of(pn: str) -> tuple[str, int | None]:
            return next(iter(nodes_by_name[pn]))

        def reach(pn: str) -> int | None:
            return 0 if node_of(pn) == start else hops.get(node_of(pn))

        def size(pn: str) -> int:
            k, p = node_of(pn)
            mp = book.of(k) if book is not None else None
            return len(mp.parts[p].tiles) if mp is not None else 0

        reachable = [pn for pn in parts if reach(pn) is not None]
        if not reachable:
            return None
        best = min(reachable, key=lambda pn: (reach(pn), node_of(pn) != start, -size(pn), pn))
        # the part's word is what follows "<map> (": "part around (14,13)" holds a bracket of its own (WP7.64)
        others = [(pn[len(plain) + 2:-1], reach(pn)) for pn in parts if pn != best]
        name = short(plain)
        if len(others) == 1 and others[0][1] is None and not self._stood([node_of(f"{plain} ({others[0][0]})")]):
            return best, f"{name} has another part, the {others[0][0]}, that no way you have used reaches"
        been = {w: self._stood([node_of(f"{plain} ({w})")]) for w, n in others if n is None}
        bits = [f"the {w} ({self._unreached(been[w]) if n is None else self._exits_words(n)})" for w, n in others]
        return best, f"{name} has {'another part' if len(bits) == 1 else 'other parts'}: " + ", ".join(bits)

    def _stood(self, nodes) -> bool:
        """The player has stood in one of these parts (item 134)."""
        return any(p is not None and _parts.stood_in(self.explorer, k, p) for k, p in nodes)

    @staticmethod
    def _unreached(been: bool) -> str:
        return _parts.BEEN_THERE if been else "no way you have used reaches it"

    @staticmethod
    def _exits_words(n: int) -> str:
        return "a walk from here leads into it" if n == 0 else f"{n} {'exit' if n == 1 else 'exits'} away"

    def _known(self, key: str) -> list[int]:
        """The known parts of map ``key`` when it is spoken of as parts (``PartsBook.shown``), else []."""
        book = self._book()
        m = self.explorer.maps.get(key)
        if book is None or m is None or book.shown(m, key) is None:
            return []
        return book.known(m, key)

    def _part_note(self, name: str, nodes, short, here: str) -> str:
        """A part's name for an ambiguous go_to, with where it is from here (WP7.43):
        ``B2F (south part: you are in it)``, ``... (north-east part: 3 exits away)``, ``... (middle part: no
        way you have used reaches it)``."""
        start = self.node(here)
        hops = self.node_hops_from(start)
        found = [hops[n] for n in nodes if n in hops]
        if start in nodes:
            note = "you are in it"
        elif not found:
            note = self._unreached(self._stood(nodes))
        elif min(found) == 0:
            note = "a walk from here leads into it"
        else:
            n = min(found)
            note = f"{n} {'exit' if n == 1 else 'exits'} away"
        return short(name)[:-1] + f": {note})"

    def arrived(self, here: str, res: Resolution, tile: tuple[int, int] | None = None) -> bool:
        """The player, on map ``here`` at ``tile``, is in the place ``res`` means (its part, for a part). A whole map
        meant is reached anywhere on it. A part meant is reached when ``tile`` (or, on stairs or a door, a tile beside
        it) is ground of that part as it was when the name was resolved (``Resolution.goal_tiles``, WP7.64): the parts
        the texts name while the player stands on a map can differ from those seen from another (Silph Co.: from
        4F, 3F is one place; on it, three parts), and "Walked 38 steps and entered Silph Co. - 3F (part around
        (22,12)). No way on to Silph Co. - 3F is known from here." was said 46 times (terra T4033 and on). Without
        ``tile``: the part of the memory's last reading, as before."""
        if not res.goal_nodes:
            return here in res.goal_keys
        if (here, None) in res.goal_nodes:
            return True
        if tile is not None and res.goal_tiles:
            x, y = tile
            return any((here, x + dx, y + dy) in res.goal_tiles for dx, dy in ((0, 0), (0, 1), (0, -1), (-1, 0), (1, 0)))
        return self.node(here) in res.goal_nodes

    def _signs(self, q: str, short) -> list[tuple[str, int, int, str]]:
        """The signs read (``MapMemory.signs``) whose folded text holds the folded name ``q``, or whose
        text ``q`` holds, as (place's short name, x, y, text): the places visited last first, at most
        ``MAX_SIGNS``. None for a name under ``MIN_SIGN_QUERY`` letters."""
        if len(q.replace(" ", "")) < MIN_SIGN_QUERY:
            return []
        found = []
        for m in self.explorer.maps.values():
            for (x, y), text in m.signs.items():
                t = old_names(fold(text))
                if q in t or (len(t.replace(" ", "")) >= MIN_SIGN_QUERY and t in q):
                    found.append((-m.visit, y, x, short(m.name), text))
        found.sort()
        return [(place, x, y, text) for _, y, x, place, text in found[:MAX_SIGNS]]

    def next_place(self, here: str, goals) -> tuple[int, str] | None:
        """From map ``here`` (not one of ``goals``: map keys, or the (map, part) nodes of
        ``Resolution.goal_nodes``): (exits still to go, the full name of the next place on the way, with
        its part when that map is spoken of as parts), or None when no way on is known."""
        steps = self.toward(here, goals, walks=True)
        if not steps:
            return None
        return steps[0][0], self.node_name(steps[0][1].dest_node)

    def short(self, here: str):
        """The shortener for names as the explored text of map ``here`` shows them."""
        return _shortener(self.names().get(here, ""))


def is_edge(link: Link) -> bool:
    return link.kind == K_EDGE


def is_walk(link: Link | None) -> bool:
    """A ``K_WALK`` link: no exit, a walk over a ledge into another part of the same map (WP7.66)."""
    return link is not None and link.kind == K_WALK
