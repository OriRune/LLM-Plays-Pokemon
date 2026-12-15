"""A negative route claim of the model as something to go and test (WP8.43, switch ``claim_test``).

In Qwen 4 35B's long game (Dec 5 to 6, 2026) the largest cause of stalled turns was a false belief about the
way on held for hundreds of turns ("Route 4 east is completely blocked at x=20-21", "Mt. Moon has no
Cerulean exit"). ``claim_check`` (WP8.38) puts the game's record under each such claim as text; replays
showed that text does not change what this model does, and an action does. So, in a stall window only (the
core decides when: ``harness.core.stuck.ClaimTestWindow``), one claim is turned into a closed choice whose
first option is an action that tests it: ``{"test": 1}`` walks the player toward something in a place the
claim is about that the game has not shown yet.

``offer(ex, here, at, ways, text, written, about)`` answers the adapter's ``claim_test_offer``. The places a
claim is about are those ``claims.claim_places`` gives (``harness/gen3/claims.py``: the place a goal's tag
names, then the places the text names, else where its coordinates point or where it was written), of the places
the text names only those it makes its claim about, never one named as where a way goes or listed after an
"only" (WP8.50: "Route 2 north part ... dead end - only exits are south to Viridian Forest" had been tested
against Viridian Forest's west side). Of each place's maps, and of a map of several parts each part known
(WP7.43, WP7.55) or only the part the text or the place names (``_claim_parts``), in that order, the first that
has both:

- (a) a way the player has gone through to it: over the exits used in the direction they were used and the
  walks over a ledge (``claims._used_edges``, as WP8.41 made the claim lines count them), at most
  ``MAX_TEST_EXITS`` exits from the player's part; the player's own part counts with 0 exits. A part that no
  used way reaches is never offered, though the game may have shown it.
- (b) something there not examined that the planner's walks reach: an exit seen and never used, arrived
  through or tried (edges first), else a side of the place never on screen that some tile reached would
  bring into view; never a side whose edge line was mostly on screen (``explore._edge_seen``, WP7.31: only a
  part of it is left, and the player may have crossed that edge; WP8.49 made the player's own place follow
  this rule too). In the player's place and part the walks are those from where the player stands
  (``ways``); elsewhere, what the planner reached on the latest visits (``MapMemory.reach``, less what lies
  past a stop in force), as the "elsewhere" lists take it.

Nothing else is offered: not ground merely not walked, not people or signs. The answer is ``{"what":
"the west side of Mt. Moon - 1F has never been on screen", "reached": "you have reached Mt. Moon - 1F before by
exits you went through (2 exits away, first through the door at (22,6))", "target": {...}}``, or None. An
exit not used is named by its tile, never by where it leads. ``target`` holds the map, the part, the kind
(``side`` or ``exit``), the side or the exit's first tile, the words, and ``seen``: how many tiles of that map
the memory had seen when the offer was made, against which a test's verdict says whether new ground came on
screen (a test stopped by a battle may be sent again, and the side may come into view on any of the walks).

``step(ex, here, at, ways, target)`` is what the executor asks at each settled reading of a test (the
executor's ``claim_test_step``): ``("hop", options)``, the links of this map that start a shortest used way
toward the target's place (for ``actions.choose_exit``); ``("final", tile)``, the tile to walk to in the
target's place (for an exit, the tile it is used from: the test stands there and does not go through; for
a side, the nearest tile reached that brings at least half as much of that side into view as the best one);
``("seen", None)`` when the side is no longer unseen or the exit no longer untried; or ``("no_way", None)``.
"""
from __future__ import annotations

from collections import deque
from typing import Any

from harness.gen3 import parts as _parts
from harness.gen3.claims import _PART_TAIL, _bare, _folded, _used_edges, claim_places
from harness.gen3.explore import (K_DOOR, K_EDGE, K_ENTRANCE, K_MAT, K_STAIRS, SIDE_WORDS, Explorer, MapMemory,
                                  _Finder, _Window, _edge_seen, _exit_reached, _exit_words, _group_way, _groups,
                                  _sides_by_size, _small_side, _unseen_sides)

MAX_TEST_EXITS = 6
"""A place is offered for a test only when a used way reaches it in at most this many exits."""

Node = tuple[str, "int | None"]


def _search(start: set, edges: dict) -> tuple[dict, dict]:
    """Fewest exits from ``start`` to each node over ``edges`` (0-1 breadth-first), and each node's parent."""
    hops = {n: 0 for n in start}
    parent: dict = {}
    queue = deque(sorted(start, key=lambda n: (n[0], -1 if n[1] is None else n[1])))
    while queue:
        k = queue.popleft()
        for n, cost in edges.get(k, ()):
            h = hops[k] + cost
            if n not in hops or h < hops[n]:
                hops[n] = h
                parent[n] = k
                if cost:
                    queue.append(n)
                else:
                    queue.appendleft(n)
    return hops, parent


def _unit_hops(hops: dict, key: str, part: int | None) -> tuple[int, Node] | None:
    """(exits, node) of the nearest node of map ``key`` (``part`` None: any of its nodes) the used ways reach."""
    found = [(h, n) for n, h in hops.items() if n[0] == key and (part is None or n[1] == part)]
    return min(found, key=lambda f: (f[0], -1 if f[1][1] is None else f[1][1])) if found else None


def _exit_place_words(link) -> str:
    """The exit a link goes through, as the target line names it: "the door at (6,7)", "the north edge at x=12"."""
    if link.kind == K_EDGE:
        return f"the {link.label}"
    word = {K_DOOR: "door", K_ENTRANCE: "stairs or entrance", K_MAT: "exit mat", K_STAIRS: "stairs"}.get(link.kind, "exit")
    return f"the {word} at ({link.tiles[0][0]},{link.tiles[0][1]})"


def _first_link(ex: Explorer, guide, path: list[Node], edges: dict):
    """The first exit a used way along ``path`` (start first) goes through, as a ``places.Link``, or None."""
    for a, b in zip(path, path[1:]):
        if (b, 1) not in edges.get(a, ()):
            continue
        for link in guide.links_of(a[0]):
            if link.node == a and link.dest_node == b and _link_used(ex, guide, link):
                return link
    return None


def _link_used(ex: Explorer, guide, link) -> bool:
    """One of the link's exits was gone through from its own map toward the link's map (``claims._used_edges``)."""
    m = ex.maps.get(link.source)
    return m is not None and any(
        e is not None and e.used and e.leads_to and guide._key(e.leads_key, e.leads_to) == link.dest
        for e in (m.exits.get(t) for t in link.tiles))


def _path_to(parent: dict, start: set, node: Node) -> list[Node]:
    path = [node]
    while path[-1] not in start and path[-1] in parent:
        path.append(parent[path[-1]])
    return list(reversed(path))


def _here_part(ex: Explorer, guide, here: str) -> Node:
    return guide.node(here)


def _local(ex: Explorer, m: MapMemory, at: tuple[int, int], ways) -> tuple[str, Any, str] | None:
    """In the player's place and part, from where the player stands: (kind, ident, words) of an exit not
    examined that a walk reaches (edges first), else of a side never on screen that a tile reached brings into
    view; None."""
    f = _Finder(ex, m, at[0], at[1], ways)
    found = []
    for g in _groups(m):
        if not g.untried:
            continue
        way = _group_way(g, f.ways)
        if way is None or not f.clear(way.stand, way.steps):
            continue
        found.append((g.kind != K_EDGE, way.steps, g.tiles[0][1], g.tiles[0][0], g))
    if found:
        g = min(found, key=lambda r: r[:4])[-1]
        return "exit", list(g.tiles[0]), _exit_words(g)
    for side in _sides_by_size(f.sides(), m):
        # a side whose edge line was mostly on screen (WP7.31) is a part of a side seen, not a side "never
        # on screen": the player may have crossed that edge (WP8.49, as ``_elsewhere``)
        if _edge_seen(m, side):
            continue
        if _side_tile(f, side) is not None:
            return "side", side, SIDE_WORDS[side]
    return None


def _side_tile(f: _Finder, side: str) -> tuple[tuple[int, int], int] | None:
    """The tile to walk to so that ``side``'s ground not seen comes on screen: of the tiles a walk reaches (and
    that are not past a stop in force), those that bring at least half as much of it into view as the best
    one, the nearest; (tile, steps), or None when no tile reached shows any of it."""
    tiles = f.sides().get(side) or set()
    if not tiles:
        return None
    win = _Window(f.m, tiles)
    cands = []
    for t, found in f.ways.tiles.items():
        steps = found[0][0]
        if not f.standable(t) or not f.clear(t, steps):
            continue
        gain = win.count(*t)
        if gain > 0:
            cands.append((steps, -gain, t[1], t[0]))
    if not cands:
        return None
    need = (-min(c[1] for c in cands) + 1) // 2
    steps, _, y, x = min(c for c in cands if -c[1] >= need)
    return (x, y), steps


def _elsewhere(ex: Explorer, guide, here: str, o: MapMemory, part: int | None) -> tuple[str, Any, str] | None:
    """In another place or part: what ``_local`` finds, judged from what the planner reached there on the
    latest visits (``MapMemory.reach``) without crossing a stop in force (as ``explore._Finder._left_of``)."""
    behind, reach = ex._past_stops(o)
    reach = reach | (o.reach_earlier - behind)
    if part is not None:
        mp = ex.parts.of(o.key) if ex.parts is not None else None
        if mp is None:
            return None
        reach = {t for t in reach if mp.part_of(t) == part}
        if not reach:
            reach = set(ex.parts.ground_of(o.key, part)) - behind     # a part the used ways reach, as ``_left_of`` takes it
    if not reach:
        return None
    groups = [g for g in _groups(o) if g.untried and _exit_reached(g, reach)]
    if groups:
        g = min(groups, key=lambda g: (g.kind != K_EDGE, g.tiles[0][1], g.tiles[0][0]))
        return "exit", list(g.tiles[0]), _exit_words(g)
    stand = {t for t in reach & o.seen if (e := o.exits.get(t)) is None or e.kind == K_EDGE}
    sides = _unseen_sides(o, reach)
    for small in (False, True):
        for side in _sides_by_size(sides, o):
            if _edge_seen(o, side) or _small_side(sides[side], o) != small:
                continue
            win = _Window(o, sides[side])
            if any(win.count(*t) >= win.least for t in stand):
                return "side", side, SIDE_WORDS[side]
    return None


def _claim_parts(ex: Explorer, o: MapMemory, text: str, about: str | None) -> list[int | None]:
    """The parts of ``o`` a claim is about (WP8.50): those whose name the text holds ("B2F south part is bounded
    by ..."), else the part ``about`` names ("Mt. Moon - B2F (south part)", a note's or a goal tag's place),
    else every part known (``parts.units``). A note on B2F's south part had been tested against the middle
    part's west side."""
    units = _parts.units(ex, o)
    if units == [None]:
        return units
    mp = ex.parts.of(o.key)
    folded = f" {_folded(text)} "
    named = [p for p in units if f" {_folded(mp.parts[p].word)} " in folded]
    if named:
        return named
    if about and _bare(about) == o.name:
        tail = _PART_TAIL.search(about)
        if tail is not None:
            word = _folded(tail.group(0))
            named = [p for p in units if _folded(mp.parts[p].word) == word]
            if named:
                return named
    return units


def offer(ex: Explorer, here: str, at: tuple[int, int] | None, ways, text: str, written: str | None = None,
          about: str | None = None) -> dict[str, Any] | None:
    """What the claim ``text`` could be tested by (module docstring), or None."""
    if here not in ex.maps or at is None:
        return None
    places = claim_places(ex, here, text, written, about, subjects_only=True)
    if not places:
        return None
    guide = _parts._guide(ex)
    edges = _used_edges(ex, guide)
    start = _here_part(ex, guide, here)
    hops, parent = _search({start}, edges)
    for _name, maps in places:
        rows = []
        for o in sorted(maps, key=lambda m: m.name):
            if not o.seen:
                continue
            for part in _claim_parts(ex, o, text, about):
                found_hops = _unit_hops(hops, o.key, part)
                if found_hops is None or found_hops[0] > MAX_TEST_EXITS:
                    continue
                n, node = found_hops
                mine = o.key == here and (part is None or part == start[1])
                if mine and ways is not None:
                    n, node = 0, start
                    what = _local(ex, o, at, ways)
                else:
                    what = _elsewhere(ex, guide, here, o, part)
                if what is not None:
                    rows.append((n, o.name, -1 if part is None else part, o, part, node, what, mine))
        if not rows:
            continue
        n, _, _, o, part, node, (kind, ident, words), mine = min(rows, key=lambda r: r[:3])
        unit = _parts.unit_name(ex, o, part)
        what = (f"the {words} side of {unit} has never been on screen" if kind == "side"
                else f"{words} in {unit} has never been used")
        if mine:
            reached = f"you are in {unit} now"
        elif n == 0:
            reached = f"you have reached {unit} before, and a walk from where you stand leads into it"
        else:
            link = _first_link(ex, guide, _path_to(parent, {start}, node), edges)
            exits = "1 exit" if n == 1 else f"{n} exits"
            first = f", first through {_exit_place_words(link)}" if link is not None else ""
            reached = f"you have reached {unit} before by exits you went through ({exits} away{first})"
        return {"what": what, "reached": reached,
                "target": {"key": o.key, "part": part, "kind": kind, "ident": ident, "place": unit,
                           "words": words, "exits": n, "seen": len(o.seen)}}
    return None


def step(ex: Explorer, here: str, at: tuple[int, int], ways, target: dict[str, Any]) -> tuple[str, Any]:
    """The next leg of a test toward ``target`` (``offer``'s), from map ``here`` with the player at ``at``
    (module docstring)."""
    key, part, kind, ident = target.get("key"), target.get("part"), target.get("kind"), target.get("ident")
    guide = _parts._guide(ex)
    node = guide.node(here)
    m = ex.maps.get(here)
    if m is None or ways is None:
        return "no_way", None

    def final() -> tuple[str, Any]:
        f = _Finder(ex, m, at[0], at[1], ways)
        if kind == "exit":
            g = next((g for g in _groups(m) if list(g.tiles[0]) == list(ident or ())), None)
            if g is None or not g.untried:
                return "seen", None
            way = _group_way(g, f.ways)
            return ("final", way.stand) if way is not None else ("no_way", None)
        if not (f.sides().get(ident) or ()):
            return "seen", None
        found = _side_tile(f, ident)
        return ("final", found[0]) if found is not None else ("no_way", None)

    if here == key and (part is None or node[1] is None or node[1] == part):
        return final()
    edges = _used_edges(ex, guide)
    goal = {(key, part)} if part is not None else set(guide.nodes_of(key))
    back: dict = {}
    for a, outs in edges.items():
        for b, cost in outs:
            back.setdefault(b, []).append((a, cost))
    to_goal, _ = _search(goal, back)
    walk, _ = _search({node}, {a: [e for e in outs if e[1] == 0] for a, outs in edges.items()})
    if node not in to_goal:
        return "no_way", None
    if here == key and to_goal[node] == 0:
        return final()          # the target's part is a walk over a ledge from this one: the planner jumps it
    options = [(to_goal[link.dest_node] + 1, link) for link in guide.links_of(here)
               if link.node in walk and link.dest_node in to_goal and _link_used(ex, guide, link)
               and to_goal[link.dest_node] + 1 == to_goal[node]]
    options.sort(key=lambda o: (o[0], o[1].tiles[0][1], o[1].tiles[0][0]))
    return ("hop", options) if options else ("no_way", None)
