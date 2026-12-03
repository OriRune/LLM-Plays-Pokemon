"""Places the model knows by name, and the known way to them, for ``go_to`` (WP7.8).

``PlaceGuide(explorer)`` answers, from the exploration memory alone (``explore.py``), what a
name sent with ``{"go_to": "name"}`` means and which exit of the current place is the first
step toward it. It reads no RAM and steps nothing; walking is ``Executor._go`` in ``actions.py``.

Names. The places are the maps the memory names: every map it holds (each place the player
has been), and the destination of each exit the player has been through. A name is matched
without regard to case or accents (``Pokemon`` finds ``Pokémon``) and with runs of spaces
taken as one; against each place's full name (``Viridian City - Mart``) and the short form the
explored text uses in the current town (``Mart`` anywhere in Viridian City). An exact match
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
"""
from __future__ import annotations

import unicodedata
from collections import deque
from dataclasses import dataclass, field

from harness.gen3.explore import K_EDGE, Explorer, MapMemory, _groups, _shortener

MAX_SUGGESTIONS = 20
"""Names listed when a name is not known (nearest first) or could mean several; the rest are counted
(``Resolution.more``). Was 8 with no count until WP8.19: at turn 864 of a Dec 2, 2026 12B game
``go_to "OAK POKÉMON RESEARCH LAB"`` listed 8 places of Viridian City and Route 22, neither Pallet Town
nor the lab among them, and the model took it that the lab was not a place it knew."""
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
    options: list[tuple[int, Link]] = field(default_factory=list)
    """``go``: the links of the current map toward the place, with the exits to go after taking
    each one included (so 1 means the link enters the place), fewest first."""
    names: list[str] = field(default_factory=list)
    """``unknown``: names that would work, nearest first; ``ambiguous``: the names it could mean.
    Short forms, as the explored text of the current place shows them. At most ``MAX_SUGGESTIONS``."""
    more: int = 0
    """How many names were left out of ``names`` past ``MAX_SUGGESTIONS``."""
    signs: list[tuple[str, int, int, str]] = field(default_factory=list)
    """``unknown``: the signs read whose text holds the name sent (or that the name holds), as (place,
    x, y, text) with the place's short form, at most ``MAX_SIGNS``: a name read on a sign is often
    the name the model uses for the building beside it ("OAK POKéMON RESEARCH LAB")."""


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
        """The links of map ``key``, in reading order of their exit groups."""
        m = self.explorer.maps.get(key)
        if m is None:
            return []
        out: list[Link] = []
        for g in _groups(m):
            dests = {t: self._dest(m, t) for t in g.tiles}
            known = sorted({d for d in dests.values() if d is not None and d != key})
            for dest in known:
                tiles = tuple(t for t in g.tiles if dests[t] == dest or (dests[t] is None and len(known) == 1))
                out.append(Link(key, dest, g.kind, g.direction, tiles, g.label()))
        return out

    def links(self) -> list[Link]:
        return [link for key in sorted(self.explorer.maps) for link in self.links_of(key)]

    def hops_to(self, goals: frozenset[str]) -> dict[str, int]:
        """Exits to go from each map that has a known way to one of ``goals`` (0 for the goals)."""
        back: dict[str, list[str]] = {}
        for link in self.links():
            back.setdefault(link.dest, []).append(link.source)
        hops = {g: 0 for g in goals}
        queue = deque(sorted(goals))
        while queue:
            k = queue.popleft()
            for source in back.get(k, ()):
                if source not in hops:
                    hops[source] = hops[k] + 1
                    queue.append(source)
        return hops

    def hops_from(self, here: str) -> dict[str, int]:
        """Exits to go from ``here`` to each map with a known way from it."""
        out: dict[str, list[str]] = {}
        for link in self.links():
            out.setdefault(link.source, []).append(link.dest)
        hops = {here: 0}
        queue = deque([here])
        while queue:
            k = queue.popleft()
            for dest in out.get(k, ()):
                if dest not in hops:
                    hops[dest] = hops[k] + 1
                    queue.append(dest)
        return hops

    # --- names ---------------------------------------------------------------------

    def resolve(self, query: str, here: str) -> Resolution:
        """What ``query`` means from map ``here``, and the first exits toward it."""
        names = self.names()
        short = _shortener(names.get(here, ""))
        q = old_names(fold(query))
        by_name: dict[str, set[str]] = {}
        for k, n in names.items():
            by_name.setdefault(n, set()).add(k)
        exact = sorted(n for n in by_name if q and q in (fold(n), fold(short(n))))
        part = [] if exact else sorted(n for n in by_name if q and q in fold(n))
        found = exact or part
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
        if here in goals:
            return Resolution(query, here, "here", goal=goal, goal_keys=goals)
        hops = self.hops_to(goals)
        if here not in hops:
            return Resolution(query, here, "no_route", goal=goal, goal_keys=goals)
        # Only links that bring the place closer (a shortest chain): a detour through a side room
        # would come back to the same exit on the next go_to.
        options = [(hops[link.dest] + 1, link) for link in self.links_of(here)
                   if link.dest in hops and hops[link.dest] < hops[here]]
        options.sort(key=lambda o: (o[0], o[1].tiles[0][1], o[1].tiles[0][0]))
        if not options:
            return Resolution(query, here, "no_route", goal=goal, goal_keys=goals)
        return Resolution(query, here, "go", goal=goal, goal_keys=goals, options=options)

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

    def next_place(self, here: str, goals: frozenset[str]) -> tuple[int, str] | None:
        """From map ``here`` (not one of ``goals``): (exits still to go, the full name of the next
        map on the way), or None when no way on is known."""
        hops = self.hops_to(goals)
        if here not in hops:
            return None
        names = self.names()
        steps = [link for link in self.links_of(here) if hops.get(link.dest) == hops[here] - 1]
        if not steps:
            return None
        return hops[here], names.get(steps[0].dest, steps[0].dest)

    def short(self, here: str):
        """The shortener for names as the explored text of map ``here`` shows them."""
        return _shortener(self.names().get(here, ""))


def is_edge(link: Link) -> bool:
    return link.kind == K_EDGE
