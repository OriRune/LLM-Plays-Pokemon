"""What the exploration memory shows about the place a claim of the model is about (WP8.38, ``claim_check``).

The core finds the model's negative route claims ("Mt. Moon has no Cerulean exit", "Route 4 east needs Cut",
"route_2_north_exit dead end": ``harness.core.claims``) in the texts a prompt shows, and asks the adapter's
optional ``claim_evidence(text, written=..., about=...)`` what the game showed of the place each one is
about. This module answers from the exploration memory alone (``explore.Explorer``), never from map data the
player has not seen, and reads no RAM: what lies in a place is told only as the memory holds it. The one thing
taken from the ROM is how a map splits into parts (``parts.py``), and a part is named only once a tile of it
was seen, as everywhere else.

The place. ``about`` first when the memory knows it (a goal's tag, a place note's place), then the places the
text names in the order it names them, at most ``MAX_PLACES`` in all: a map's whole label ("Viridian City -
Gym", "Route 4"; ``_folded`` drops case, accents and punctuation, so "mt_moon" and "Mt. Moon" are one name, and
a label inside a longer one named at the same spot gives way to it, as in ``explore._named_in``); a town of two
words by its first ("Cerulean" is Cerulean City); else a group of maps by the name before " - " ("Mt. Moon" is
Mt. Moon - 1F, B1F and B2F) or by the label without its floor ("Route 4 - Pokémon Center" is its 1F and 2F). A
text that names none: the place its coordinates point at (``Explorer.place_of``), else the place it was
written in (``written``). Nothing when the memory holds none of these.

The evidence, in clauses of three kinds (``claim_evidence`` returns ``{"places", "open", "clauses"}``; the core
gives each kind its lead):

- used: a way the player has used, of at most ``MAX_WAY_EXITS`` exits, from a place the text names to one it
  names as where a way goes ("to Cerulean", "no Cerulean exit"; ``_named``), over the exits the player went
  through in that direction (``_used_edges``; an exit known only by arriving through it is not a way gone the
  other way) and the walks over a ledge ("Exits you have gone through lead from Mt. Moon to Cerulean City,
  through Route 4."; the core's lead is "By ways you have used"; not said to be one trip);
- open, per map of the place with any of: sides whose end the screen never showed ("its south and west sides
  were never seen"); exits seen there that are neither used, arrived through nor tried ("the stairs or entrance
  at (17,11) has not been used"); of a place of several parts (WP7.43, WP7.55), each part seen and never stood
  in, with how the ways used reach it ("you have never stood in its north-east part (no way you have used
  reaches it)"). Unlike the lists of what to try next, nothing is left out for want of a walk from where the
  player last stood: a claim of "no exit" is not settled while the game has not shown the place's end, and
  Mt. Moon B2F's west and south (Qwen 4's game at turn 5000) were unseen and out of reach of the pocket last
  visited. But each unseen side says how it can be brought into view (WP8.50, ``_side_items``), as the
  explored text does: in the player's place from the planner's walks from where the player stands (", and a
  walk from here brings it into view", ", with no way found from here"), elsewhere from what the planner
  reached on the latest visit there (", with no way found from the ground you reached there"), and of a place
  of parts by the part that shows it when one does (", but it comes into view from the east part, which no
  way you have used reaches");
- closed, per place with nothing open: its name, with when the player was last there ("Route 22 (you are there
  now)."); the core's lead says that no side, exit or part there is left untried (people and signs are not
  looked at, so it never says "nothing").

Each open or closed clause adds the stops still in force there (WP7.19, WP7.54: ""VIRIDIAN GYM's doors are
locked..." still stops the way at (36,11)") and when the player was last there ("last there 120 turns ago", on
the memory's act clock, or "you are there now"). "Not used" is never said to lead anywhere. An open answer names
only the maps with something open (``MAX_MAPS`` of a group; a map named twice once).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

from harness.gen3 import parts as _parts
from harness.gen3.explore import SIDE_WORDS, SIDES, Explorer, MapMemory, _and, _count, _groups, _sides_in_view

MAX_PLACES = 2
"""Places of one claim spoken of (the first the text names)."""
MAX_MAPS = 3
"""Maps of one group spoken of ("Mt. Moon": 1F, B1F, B2F), in name order, only those with something open."""
MAX_EXITS = 2
"""Exits not used yet named per map; the rest are counted."""
MAX_WAY_EXITS = 6
"""A way used between two places a claim names is told when it goes through at most this many exits."""
MAX_WAY_PLACES = 4
"""Places named on such a way; past them the rest are counted ("and 3 more places")."""
MAX_STOPS = 1
"""Stops in force named per map."""
QUOTE_CHARS = 40
"""A stop's message is cut near this many characters."""

_PART_TAIL = re.compile(r"\s*\([^()]*\bpart\)\s*$")
_FLOOR = re.compile(r"\s+B?\d+F$")
_TOWN = re.compile(r"^(\w+) (?:City|Town)$")
_TO = re.compile(r" (?:to|toward|towards|reach|reaching|into|for) $")


def _town_word(name: str) -> str | None:
    """``Cerulean`` for ``Cerulean City``: a town's label of two words is also named by its first."""
    found = _TOWN.match(name)
    return found.group(1) if found else None


def _folded(text: str) -> str:
    """Lower case, no accents, every run of anything but letters and digits one space (``mt_moon`` and
    ``Mt. Moon`` are both ``mt moon``)."""
    text = "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _bare(label: str | None) -> str | None:
    """A location label without the part the facts add (``Route 4 (west part)`` is ``Route 4``)."""
    return _PART_TAIL.sub("", label).strip() if label else label


def named_places(ex: Explorer, text: str) -> list[tuple[str, list[MapMemory]]]:
    """The places ``text`` names, in its order: (the name as the memory writes it, the maps it covers). A map's
    whole label, else the maps of a group by the name before " - " (when no map is labelled with it alone)."""
    return [(name, maps) for name, maps, _ in _named(ex, text)]


def _named(ex: Explorer, text: str) -> list[tuple[str, list[MapMemory], bool]]:
    """``named_places`` with, for each, whether the text names it as where a way goes: right after "to",
    "toward", "reach", "into" or "for", or right before "exit" ("no Cerulean exit", "all paths to cerulean")."""
    out: dict[str, tuple[str, list[MapMemory], bool]] = {}
    for _start, whole, maps, dest in _mentions(ex, text):
        if whole in out:
            out[whole] = (whole, out[whole][1], out[whole][2] or dest)
        else:
            out[whole] = (whole, maps, dest)
    return list(out.values())


def _mentions(ex: Explorer, text: str) -> list[tuple[int, str, list[MapMemory], bool]]:
    """Each place named in ``text``, in its order: (where in the folded text, the name as the memory writes it,
    its maps, whether named there as where a way goes)."""
    folded = f" {_folded(text)} "
    names: dict[str, list[MapMemory]] = {}
    for m in ex.maps.values():
        names.setdefault(m.name, []).append(m)
    towns: dict[str, list[MapMemory]] = {}
    for m in ex.maps.values():          # a town by its first word alone ("Cerulean", "Pewter")
        word = _town_word(m.name)
        if word is not None:
            towns.setdefault(word, []).append(m)
    for word, maps in towns.items():
        if len(maps) == 1 and word not in names:
            names[word] = maps
    groups: dict[str, list[MapMemory]] = {}
    for m in ex.maps.values():
        if " - " in m.name:
            area, inside = m.name.split(" - ", 1)
            floorless = _FLOOR.sub("", inside)           # "Route 4 - Pokémon Center" for its 1F and 2F
            for group in (area, f"{area} - {floorless}" if floorless and floorless != inside else None):
                if group is not None and group not in names:
                    groups.setdefault(group, []).append(m)
    found: list[tuple[int, int, str, list[MapMemory]]] = []
    for name, maps in [*names.items(), *groups.items()]:
        key = _folded(name)
        if not key:
            continue
        for hit in re.finditer(r"(?<= )" + re.escape(key) + r"(?= )", folded):
            found.append((hit.start(), hit.end(), name, maps))
    kept: list[tuple[int, int, str, list[MapMemory]]] = []
    for start, end, name, maps in sorted(found, key=lambda f: (f[0], -(f[1] - f[0]))):
        if any(s <= start and end <= e for s, e, _, _ in kept):
            continue                    # inside a longer name named there ("Viridian City" in "Viridian City Gym")
        kept.append((start, end, name, maps))
    out: list[tuple[int, str, list[MapMemory], bool]] = []
    for start, end, name, maps in kept:
        whole = maps[0].name if len(maps) == 1 and name == _town_word(maps[0].name) else name
        dest = bool(_TO.search(folded[:start])) or folded[end:].startswith(" exit")
        out.append((start, whole, sorted(maps, key=lambda m: m.name), dest))
    return out


_SENTENCES = re.compile(r"(?<!\b[A-Z][a-z])\.(?!\w)|[;!?\n]+|\s-\s(?=[a-z])")   # "Mt. Moon - B2F" is one name


def _subjects(ex: Explorer, text: str) -> set[str]:
    """The places ``text`` makes a claim about (WP8.50): named in some sentence neither as where a way goes
    ("toward Cerulean", "no Cerulean exit") nor after an "only" of that sentence ("only exits are south to
    Viridian Forest", "Only exits are Mt. Moon tunnel": the ways that are, listed). A claim's test is offered
    for these places only (``claimtest.offer``)."""
    out: set[str] = set()
    for sentence in _SENTENCES.split(text):
        if not sentence or not sentence.strip():
            continue
        found = re.search(r" only ", f" {_folded(sentence)} ")
        only_at = found.start() if found else None
        for start, whole, _maps, dest in _mentions(ex, sentence):
            if not dest and (only_at is None or start < only_at):
                out.add(whole)
    return out


def claim_places(ex: Explorer, here: str | None, text: str, written: str | None = None,
                 about: str | None = None, subjects_only: bool = False) -> list[tuple[str, list[MapMemory]]]:
    """The places a claim is about (module docstring, "The place"), at most ``MAX_PLACES``. ``subjects_only``
    (the claim's test, WP8.50): of the places the text names only those it makes its claim about
    (``_subjects``); when it names places and none of them is such, none (not where it was written)."""
    by_name = {m.name: m for m in ex.maps.values()}
    first = by_name.get(_bare(about)) if about else None
    named = [(n, maps) for n, maps in named_places(ex, text) if first is None or n != first.name]
    if subjects_only and named:
        subjects = _subjects(ex, text)
        kept = [(n, maps) for n, maps in named if n in subjects]
        if not kept and first is None:
            return []
        named = kept
    if first is not None:
        return [(first.name, [first]), *named][:MAX_PLACES]
    if named:
        return named[:MAX_PLACES]
    for label in (ex.place_of(here, text) if here is not None else None, written):
        m = by_name.get(_bare(label)) if label else None
        if m is not None:
            return [(m.name, [m])]
    return []


def _cut(text: str, chars: int) -> str:
    text = " ".join(text.split())
    if len(text) <= chars:
        return text
    cut = text[:chars].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + "..."


def _side_reach(ex: Explorer, here: str | None, o: MapMemory, ways) -> tuple[Any, str] | None:
    """(the tiles a walk reaches in ``o``, the words for where from) for the unseen sides' qualifiers
    (WP8.50): in the player's place the planner's walks from where the player stands (``ways``, those of the
    explored text), else what the planner reached on the latest visit there (``Explorer._reach_of``, as the
    texts of other places take it); None when neither is known (then the sides are said with no qualifier)."""
    if here is not None and o.key == here and ways is not None:
        return ways.tiles, "here"
    tiles = ex._reach_of(o, None)
    if tiles is None:
        return None
    return tiles, "here" if here is not None and o.key == here else "there"


def _far_part(ex: Explorer, here: str | None, o: MapMemory, far: list[str], reach) -> tuple[str, list[str]] | None:
    """Of a place spoken of as parts (WP7.43, WP7.55), another known part whose ground brings some of the
    sides ``far`` into view (none the walks reach does), nearest by the ways used from where the player
    stands: (its words, as "the east part, which no way you have used reaches", the sides it shows); None."""
    book = getattr(ex, "parts", None)
    mp = book.shown(o, o.key) if book is not None else None
    if mp is None:
        return None
    mine = {p for t in reach if (p := mp.part_of(t)) is not None}
    found = _parts._guide(ex).reached_parts(here).get(o.key, {}) if here is not None else {}
    best = None
    for p in book.known(o, o.key):
        if p in mine:
            continue
        shows = [s for s in far if s in _sides_in_view(o, book.ground_of(o.key, p))]
        if shows:
            n = found.get(p)
            rank = (n is None, n or 0, -len(shows), p)
            if best is None or rank < best[0]:
                best = (rank, mp.parts[p].word, shows, n)
    if best is None:
        return None
    _, word, shows, n = best
    how = ("which no way you have used reaches" if n is None else
           "which a walk from here leads into" if n == 0 else
           f"which is {_count(n, 'exit', 'exits')} away by ways you have used")
    return f"the {word}, {how}", shows


def _side_items(ex: Explorer, here: str | None, o: MapMemory, ways) -> list[str]:
    """The sides of ``o`` whose end the screen never showed, each with how it can be brought into view (WP8.50):
    "its north side was never seen, and a walk from here brings it into view", "its east side was never seen,
    with no way found from here", "..., but it comes into view from the east part, which no way you have used
    reaches".
    Nothing is left out for want of a walk (module docstring), but a side no walk reaches is never spoken of
    as one to go and see: in bench M2 (Dec 7, 2026) "In Route 4, its east side was never seen (you are there
    now)" stood under "route_4_east_blocked_confirmed" on 85 to 209 prompts a trial while the player was in
    Route 4's west half, which has no walk to the east half, and the model wrote "let me try exploring the
    eastern part"."""
    unseen = [s for s in SIDES if s not in o.edges and s not in ex.unseeable(o)]        # WP7.78: no one can see it
    if not unseen:
        return []
    known = _side_reach(ex, here, o, ways)
    if known is None:
        words = [SIDE_WORDS[s] for s in unseen]
        return [f"its {_and(words)} {'side was' if len(words) == 1 else 'sides were'} never seen"]
    reach, where = known
    view = _sides_in_view(o, reach)
    groups: dict[str, list[str]] = {}
    near = [s for s in unseen if s in view]
    far = [s for s in unseen if s not in view]
    from_here = where == "here" and ways is not None and here is not None and o.key == here
    if near:
        groups["near"] = near
    part = _far_part(ex, here, o, far, reach) if far else None
    if part is not None:
        groups["part"] = part[1]
        far = [s for s in far if s not in part[1]]
    if far:
        groups["far"] = far
    out = []
    for kind, sides in groups.items():
        one = len(sides) == 1
        it = "it" if one else "them"
        if kind == "near":
            how = (f", and a walk from here brings {it} into view" if from_here else
                   f", and ground you reached {where} brings {it} into view")
        elif kind == "part":
            how = f", but {'it comes' if one else 'they come'} into view from {part[0]}"
        else:
            how = ", with no way found from here" if from_here else f", with no way found from the ground you reached {where}"
        words = [SIDE_WORDS[s] for s in sides]
        out.append(f"its {_and(words)} {'side was' if one else 'sides were'} never seen{how}")
    return out


def _map_items(ex: Explorer, here: str | None, o: MapMemory, ways=None) -> tuple[list[str], list[str]]:
    """(open items, stops in force) of one map of a claim's place. ``ways``: the planner's walks from where the
    player stands on ``here`` (None: not known)."""
    open_items: list[str] = _side_items(ex, here, o, ways)
    stops: list[str] = []
    unused = [g.untried_label() for g in _groups(o) if g.untried]
    if unused:
        shown = unused[:MAX_EXITS]
        more = len(unused) - len(shown)
        words = _and(shown + ([f"{more} more {'exit' if more == 1 else 'exits'}"] if more else []))
        open_items.append(f"{words} {'has' if len(unused) == 1 else 'have'} not been used")
    book = getattr(ex, "parts", None)
    mp = book.shown(o, o.key) if book is not None else None
    if mp is not None:
        found = _parts._guide(ex).reached_parts(here).get(o.key, {}) if here is not None else {}
        by_how: dict[int | None, list[str]] = {}
        for p in book.known(o, o.key):
            part = mp.parts[p]
            if part.tiles.isdisjoint(o.stood):
                by_how.setdefault(found.get(p), []).append(part.word)
        for n, words in sorted(by_how.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)):
            one = len(words) == 1
            it = "it" if one else "them"
            how = (f"no way you have used reaches {it}" if n is None else
                   f"a walk from where you stand leads into {it}" if n == 0 else
                   f"{_count(n, 'exit', 'exits')} away by ways you have used")
            names = words[0] if one else _and([w.removesuffix(" part") for w in words]) + " parts"
            open_items.append(f"you have never stood in its {names} ({how})")
    active = sorted((t for t in o.stops if ex._stop_active(o, t)), key=lambda t: (t[1], t[0]))
    for t in active[:MAX_STOPS]:
        info = o.stop_info.get(t)
        what = f'"{_cut(info.text, QUOTE_CHARS)}"' if info is not None and info.text else "a message"
        stops.append(f"{what} still stops the way at ({t[0]},{t[1]})")
    return open_items, stops


def _last_there(ex: Explorer, here: str | None, o: MapMemory) -> str | None:
    """"you are there now", or "last there N turns ago" (the latest visit's end, on the act clock)."""
    if here is not None and o.key == here:
        return "you are there now"
    s = ex.stays.get(o.key)
    if s is None or s.last is None or s.last.ended is None:
        return None
    ago = max(ex.acts - s.last.ended, 0)
    return "you left it this turn" if ago == 0 else f"last there {_count(ago, 'turn', 'turns')} ago"


def _latest(ex: Explorer, here: str | None, maps: list[MapMemory]) -> MapMemory:
    """Of the maps of a place, the one the player is on, else the one left last."""
    def when(o: MapMemory) -> int:
        if o.key == here:
            return 1 << 60
        s = ex.stays.get(o.key)
        return s.last.ended if s is not None and s.last is not None and s.last.ended is not None else -1
    return max(maps, key=when)


_NEG = re.compile(r"\b(?:no|not|never|nothing|cannot|can'?t|blocked|blocks|dead[\s_-]?ends?|impossible|unreachable|"
                  r"impassable|inaccessible|needs?|needed|requires?|required)\b|n't\b", re.I)
_ONLY = re.compile(r"\bonly\b", re.I)
_CLAUSES = re.compile(r"(?<!\b[A-Z][a-z])\.(?!\w)|[;:!?,()\n]+|\s-\s")   # "Mt. Moon" is one name


def _used_way(ex: Explorer, text: str) -> str | None:
    """A way the player has used, of at most ``MAX_WAY_EXITS`` exits over the exits gone through in that
    direction and the walks over a ledge into another part (``_used_edges``), to a place the text names as
    where a way goes ("to Cerulean", "no Cerulean exit"; ``_named``) in a part of it that says no ("NO north exit
    to Cerulean"; a part with "only" lists ways that are, and is left out), from another place the text names,
    one of that part first: "Exits you have gone through lead from Mt. Moon to Cerulean City, through Route 4." (a map whose way
    crosses two of its parts in a row named once, at most ``MAX_WAY_PLACES`` places named). The shortest; None when there is none."""
    whole = _named(ex, text)
    if len(whole) < 2:
        return None
    pairs: list[tuple[int, tuple, tuple]] = []        # (0: the same part of the text, 1: elsewhere in it), a, b
    for clause in _CLAUSES.split(text):
        if not _NEG.search(clause) or _ONLY.search(clause):
            continue
        here_named = _named(ex, clause)
        for b in (n for n in here_named if n[2]):
            for a in whole:
                if a[0] != b[0]:
                    pairs.append((0 if any(a[0] == n[0] for n in here_named) else 1, a, b))
    if not pairs:
        return None
    guide = _parts._guide(ex)
    edges = _used_edges(ex, guide)
    best = None
    for rank, (a_name, a_maps, _), (b_name, b_maps, _) in pairs:
        goal = {n for m in b_maps for n in guide.nodes_of(m.key)}
        start = {n for m in a_maps for n in guide.nodes_of(m.key)} - goal
        found = _path(start, goal, edges)
        if found is not None and found[0] <= MAX_WAY_EXITS and (best is None or (rank, found[0]) < best[0]):
            best = ((rank, found[0]), a_name, b_name, a_maps, b_maps, found[1])
    if best is None:
        return None
    _, a_name, b_name, a_maps, b_maps, path = best
    ends = {m.key for m in a_maps} | {m.key for m in b_maps}
    middle: list[tuple[str, str]] = []           # (map key, name): a map whose way goes through two of its parts
    for node in path:                               # in a row (over a ledge) is named once, without its parts
        if node[0] in ends:
            continue
        if middle and middle[-1][0] == node[0]:
            middle[-1] = (node[0], ex.maps[node[0]].name if node[0] in ex.maps else middle[-1][1])
        else:
            middle.append((node[0], guide.node_name(node)))
    names = [n for _, n in middle]
    if len(names) > MAX_WAY_PLACES:
        more = len(names) - MAX_WAY_PLACES + 1
        names = names[:MAX_WAY_PLACES - 1] + [f"{more} more places"]
    via = f", through {_and(names)}" if names else ""
    return f"Exits you have gone through lead from {a_name} to {b_name}{via}."


def _used_edges(ex: Explorer, guide) -> dict:
    """``PlaceGuide._edges`` with only the crossings the player made, in the direction made: a link counts
    when one of its exits was gone through from its own map to that link's map (``Exit.used``), never one
    known only because the player arrived through it (``came_from``: the crossing went the other way, and a
    hole or a ledge cannot be gone back through). The walks over a ledge into another part of a map stay (0
    exits): the map's ground lets them, one way."""
    out: dict = {}
    for link in guide.links():
        m = ex.maps.get(link.source)
        made = m is not None and any(
            e is not None and e.used and e.leads_to and guide._key(e.leads_key, e.leads_to) == link.dest
            for e in (m.exits.get(t) for t in link.tiles))
        if made:
            out.setdefault(link.node, []).append((link.dest_node, 1))
    for node, outs in guide._edges().items():
        for n, cost in outs:
            if cost == 0:
                out.setdefault(node, []).append((n, 0))
    return out


def _path(start: set, goal: set, edges: dict) -> tuple[int, list] | None:
    """(exits, the nodes between) of a shortest way from any of ``start`` to any of ``goal`` over ``edges``
    (0-1 breadth-first, as ``PlaceGuide._search``), or None."""
    from collections import deque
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
    reached = [n for n in goal if n in hops]
    if not reached:
        return None
    end = min(reached, key=lambda n: (hops[n], n[0], -1 if n[1] is None else n[1]))
    path = []
    n = parent.get(end)
    while n is not None and n not in start:
        path.append(n)
        n = parent.get(n)
    return hops[end], list(reversed(path))


def claim_evidence(ex: Explorer, here: str | None, text: str, written: str | None = None,
                   about: str | None = None, ways=None) -> dict[str, Any] | None:
    """What the memory shows about the place(s) ``text`` is about, or None when it knows none of them:
    ``{"places": [...], "open": bool, "clauses": [{"kind", "place", "text"}, ...]}`` (module docstring, "The
    evidence"): the used way first, then a clause per map with something open and per place with nothing open,
    in the order the places come; ``open`` when any clause is not closed. ``here``: the map key the player is on
    (None: unknown); ``ways``: the planner's walks from where the player stands there (``WayReader.read``, those
    of the explored text; None: not known, and the player's place is judged as another place is)."""
    places = claim_places(ex, here, text, written, about)
    if not places:
        return None
    done: set[str] = set()
    clauses: list[dict[str, Any]] = []
    names: list[str] = []
    for name, maps in places:
        rows = []
        for o in maps:
            if o.seen and o.key not in done:
                done.add(o.key)
                rows.append((o, *_map_items(ex, here, o, ways)))
        if not rows:
            continue
        names.append(name)
        open_rows = sorted((r for r in rows if r[1]), key=lambda r: r[0].name)
        for o, items, stops in open_rows[:MAX_MAPS]:
            last = _last_there(ex, here, o)
            clauses.append({"kind": "open", "place": o.name, "text": f"In {o.name}, " + "; ".join(items + stops)
                            + (f" ({last})" if last else "") + "."})
        if not open_rows:
            stops = [s for _, _, st in rows for s in st]
            last = _last_there(ex, here, _latest(ex, here, [r[0] for r in rows]))
            clauses.append({"kind": "closed", "place": name, "text": name + (", where " + "; ".join(stops) if stops else "")
                            + (f" ({last})" if last else "") + "."})
    if not names:
        return None
    way = _used_way(ex, text)
    if way is not None:
        clauses.insert(0, {"kind": "used", "place": None, "text": way})
    return {"places": names, "open": any(c["kind"] != "closed" for c in clauses), "clauses": clauses}
