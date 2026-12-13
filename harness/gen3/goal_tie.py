"""One line tying the first goal to something the player can reach (WP8.46): ``Gen3Adapter.goal_tie``.

The WP6.11 replay probe (hosted Qwen 4, ``tools/probe_sections.py --study tie``) added such a line right after
the exploration target line: the first action went toward goal 1 on 69% of replies against 57% (p 0.02), and
the model walked to the named tile on 14 of 75 replies against 0. This module is that probe's ``compute_tie``,
made to run on the adapter's own memory and the walks of the last ``observe``.

``tie(...)`` gives at most one answer for one goal text, the first of these that holds; the core puts the words
for whose goal it is in front ("For your goal 1: ", "For the first goal the person running this game set: "):

1. **thing**: the goal holds a coordinate (``explore.coords_in``) where the memory has a person or thing not
   gone (an item ball is a thing), a sign, or a door, stairs, entrance or exit mat: in the place the goal
   names (as in 2) when it names one, else first in the place the goal's tag names (``about``,
   ``GoalStamp.about``), then in the current place. Here: ``(31,12), the policeman, 9 steps from here.`` (the
   planner's walk of the last ``observe``) or ``..., no way found from here.``; elsewhere: ``(25,4), the door,
   in Pewter City; go_to "Pewter City" reaches it, 2 exits by ways you have used.`` (or ``; no way you have
   used reaches Pewter City.``), with the part the tile lies in when the place is spoken of as parts.
2. **place**: the goal names a place (or a part of one, "Route 4 (west part)") the exploration memory holds,
   other than where the player is (a place's full label, the label with " - " as a space, and without its
   floor: "Route 4 - Pokémon Center" for "... 1F"; a name inside a longer one found at the same spot is that
   one, "Route 6" in "Route 6 - North Entrance"; the longest name found, then the first written):
   ``go_to "<label>" reaches it, N exits by ways you have used.`` or ``no way you have used reaches <label>.``
   (``PlaceGuide.resolve``; never a direction).
3. **grass**: a goal about catching (``battlerecord.catch_goal``), once a game text the player saw outside
   battle ties wild Pokémon to grass (``grass_text``: a text kept by the clue watch, WP8.39, with the word
   "wild" and the word "grass" not as a type, "GRASS-type"; Oak's "Wild POKéMON live in tall grass!" in
   Pallet Town is the first the game shows): ``Tall grass nearest: (5,15), 7 steps from here.``, the
   nearest tall grass tile a walk on this map reaches; none: no line. Never from game knowledge.
4. **heal**: a goal about healing (heal, Pokémon Center, nurse) once the player has been inside a Pokémon
   Center (a "Pokémon Center" or "... 1F" place in the memory): ``the nearest Pokémon Center by ways you have
   used: go_to "<label>" reaches it, N exits.`` (fewest exits, then the name); no line inside one or when no
   way reaches one.

Since WP8.48: the grass line names only a tile the exploration memory has had on screen (``MapMemory.seen``),
never one of the RAM map the player has not seen; with ``go_to`` false (the core passes the ``pathfinder``
switch, without which a go_to item is not parsed) the lines give the exits only ("Pewter City is 2 exits away
by ways you have used."); a goal naming a part this memory does not name ("Route 2 (east part)" before it was
seen) of a place of several parts gets no place line (the whole place's answer would lead to another part).

Otherwise None. Reads only the memory, the clue watch's texts and the walks already read (``Distances``);
nothing from RAM, no frame passes. A saved game from before WP8.39 holds no seen texts, so the grass line
waits for a text with both words seen from then on (``tools/clues_from_log.py --into-sidecar`` fills an old
checkpoint's)."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, Sequence

from harness.gen3.battlerecord import catch_goal
from harness.gen3.explore import BROKEN_ICE, K_EDGE, Explorer, coords_in
from harness.gen3.places import PlaceGuide, fold
from harness.gen3.tilemap import GRASS

PLACE, THING, GRASS_KIND, HEAL = "place", "thing", "grass", "heal"

_WILD = re.compile(r"\bwild\b", re.I)
_GRASS_WORD = re.compile(r"\bgrass\b(?![\s-]*type)", re.I)
_HEAL = re.compile(r"\bheal(?!th)|pokemon center|\bnurse\b", re.I)
_CENTER = re.compile(r"pokemon center(?: 1f)?$")
_FLOOR = re.compile(r" \d+F$")
_PART = r"\s*\(?\s*(north-west|north-east|south-west|south-east|north|south|east|west|middle)\s+part\b"
_EXIT_WORDS = {"door": "the door", "entrance": "the stairs or entrance", "stairs": "the stairs or entrance",
               "mat": "the exit mat"}


def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def grass_text(texts: Iterable[str]) -> str | None:
    """The first of ``texts`` (texts the player saw outside battle) that ties wild Pokémon to grass: the word
    "wild" and the word "grass", not as a type ("GRASS-type", "grass type"). None when there is none."""
    for text in texts:
        if isinstance(text, str) and _WILD.search(text) and _GRASS_WORD.search(_plain(text)):
            return text
    return None


def _exits(n: int) -> str:
    return f"{n} exit{'s' if n != 1 else ''}"


def _steps(n: int) -> str:
    return f"{n} step{'s' if n != 1 else ''}"


def _named_place(guide: PlaceGuide, here: str, goal: str) -> tuple[str, str, str | None] | None:
    """(map key, label, part word) of the place the goal names (see the module docstring); None when it names
    none other than the player's place (a part of the player's own map counts)."""
    g = fold(goal)
    spans: list[tuple[int, int, str, str, str | None]] = []     # start, end, key, label, part word
    for key, label in guide.names().items():
        plain = _FLOOR.sub("", label)
        for form in {label, label.replace(" - ", " "), plain, plain.replace(" - ", " ")}:
            f = fold(form)
            if not f or f.endswith(" -"):
                continue
            for m in re.finditer(r"(?<![\w.])" + re.escape(f) + r"(?![\w])", g):
                part = re.match(_PART, g[m.end():])
                spans.append((m.start(), m.end(), key, label, part.group(1) if part else None))
    # A name inside a longer name found at the same place ("Route 6" in "Route 6 - North Entrance") is that one.
    whole = [s for s in spans if not any(o[0] <= s[0] and s[1] <= o[1] and o[1] - o[0] > s[1] - s[0] for o in spans)]
    found = sorted((-(e - s), s, key, label, part) for s, e, key, label, part in whole if key != here or part is not None)
    if not found:
        return None
    return found[0][2:]


def _reaches(goal: str, n: int, go_to: bool) -> str:
    """How a place is reached by ways used: with ``go_to`` (the ``pathfinder`` switch, which parses the item) the
    action that goes there, else only how far it is (WP8.48: a go_to named without the switch is an invalid reply)."""
    if go_to:
        return f'go_to "{goal}" reaches it, {_exits(n)} by ways you have used.'
    return f"{goal} is {_exits(n)} away by ways you have used."


def _place(guide: PlaceGuide, here: str, named: tuple[str, str, str | None], go_to: bool = True) -> dict[str, Any] | None:
    key, label, part = named
    res = guide.resolve(f"{label} ({part} part)" if part else label, here)
    if res.outcome in ("unknown", "ambiguous") and part:
        # A part this memory does not name (not seen yet, or no such part): the whole place's answer would lead to
        # another part (WP8.48), so there is none. A map of one place has no parts, and the whole map is meant.
        book = getattr(guide.explorer, "parts", None)
        if book is not None and book.of(key) is not None:
            return None
        res = guide.resolve(label, here)
    if res.outcome == "go":
        n = min(h for h, _ in res.options)
        link = min(res.options, key=lambda o: o[0])[1]
        return {"kind": PLACE, "line": _reaches(res.goal, n, go_to),
                "target": {"place": res.goal, "keys": sorted(res.goal_keys), "exits": n,
                           "first": list(link.tiles[0])}}
    if res.outcome == "no_route":
        return {"kind": PLACE, "line": f"no way you have used reaches {res.goal}.",
                "target": {"place": res.goal, "keys": sorted(res.goal_keys), "exits": None}}
    return None


def _thing_at(m, tile: tuple[int, int]) -> str | None:
    """What the memory of a map holds at ``tile`` in the words of the line, or None."""
    p = next((p for p in m.people.values() if (p.x, p.y) == tile and not p.gone), None)
    if p is not None:
        return p.the
    if tile in m.signs:
        return "the sign"
    e = m.exits.get(tile)
    if e is not None and e.kind != K_EDGE and e.kind in _EXIT_WORDS:
        to = e.leads_to if e.used and e.leads_to else e.came_from
        word = "the thin ice" if e.direction == BROKEN_ICE else _EXIT_WORDS[e.kind]
        return word + (f" to {to}" if to else "")
    return None


def _with_part(guide: PlaceGuide, key: str, name: str, tile: tuple[int, int]) -> str:
    """``name`` with the part ``tile`` lies in when the map is spoken of as parts (WP7.43), else ``name``."""
    book = getattr(guide.explorer, "parts", None)
    mp = book.of(key) if book is not None else None
    word = guide.part_word(key, mp.near(tile)) if mp is not None else None
    return f"{name} ({word})" if word else name


def _thing(explorer: Explorer, guide: PlaceGuide, here: str, ways, goal: str, about: str | None,
           named: tuple[str, str, str | None] | None, go_to: bool = True) -> dict[str, Any] | None:
    coords = coords_in(goal)
    if not coords:
        return None
    if named is not None:       # the coordinates of "the door at (25,4) in Pewter City" are Pewter City's
        keys = [named[0]]
    else:
        keys = [k for k, m in sorted(explorer.maps.items()) if about and m.name == about and k != here] + [here]
    for key in keys:
        m = explorer.maps.get(key)
        if m is None:
            continue
        for c in coords:
            what = _thing_at(m, c)
            if what is None:
                continue
            at = f"({c[0]},{c[1]}), {what}"
            if key == here:
                way = ways.way(c) if ways is not None else None
                n = way.steps if way is not None else None
                tail = f"{_steps(n)} from here" if n is not None else "no way found from here"
                return {"kind": THING, "line": f"{at}, {tail}.",
                        "target": {"map": key, "tile": list(c), "steps": n}}
            name = _with_part(guide, key, m.name, c)
            res = guide.resolve(name, here)
            if res.outcome == "go":
                n = min(h for h, _ in res.options)
                line = (f'{at}, in {res.goal}; go_to "{res.goal}" reaches it, {_exits(n)} by ways you have used.'
                        if go_to else f"{at}, in {res.goal}, {_exits(n)} away by ways you have used.")
            else:
                n = None
                line = f"{at}, in {name}; no way you have used reaches {name}."
            return {"kind": THING, "line": line, "target": {"map": key, "tile": list(c), "exits": n}}
    return None


def _grass(ways, at: tuple[int, int], seen: set[tuple[int, int]] | frozenset = frozenset()) -> dict[str, Any] | None:
    """The nearest tall grass tile a walk reaches, among ``seen`` (the tiles the exploration memory has had on
    screen, ``MapMemory.seen``): the model is never told of ground it has not seen (WP8.48)."""
    if ways is None:
        return None
    t = ways.terrain
    best = None
    for (x, y), found in ways.tiles.items():
        if (x, y) == at or not found or (x, y) not in seen:
            continue
        try:
            if t.tile(x, y, t.elevation(x, y))[0] != GRASS:
                continue
        except Exception:  # noqa: BLE001 - a tile off the terrain is no grass
            continue
        key = (found[0][0], y, x)
        if best is None or key < best:
            best = key
    if best is None:
        return None
    n, y, x = best
    return {"kind": GRASS_KIND, "line": f"Tall grass nearest: ({x},{y}), {_steps(n)} from here.",
            "target": {"tile": [x, y], "steps": n}}


def _heal(explorer: Explorer, guide: PlaceGuide, here: str, go_to: bool = True) -> dict[str, Any] | None:
    names = guide.names()
    centers = {k: lab for k, lab in names.items() if k in explorer.maps and _CENTER.search(fold(lab))}
    if not centers or here in centers:
        return None
    hops = guide.hops_from(here)
    order = sorted((hops[k], lab) for k, lab in centers.items() if k in hops)
    for n, label in order:
        res = guide.resolve(label, here)
        if res.outcome == "go":
            n = min(h for h, _ in res.options)
            line = (f'the nearest Pokémon Center by ways you have used: go_to "{res.goal}" reaches it, {_exits(n)}.'
                    if go_to else f"the nearest Pokémon Center by ways you have used: {res.goal}, {_exits(n)} away.")
            return {"kind": HEAL, "line": line,
                    "target": {"place": res.goal, "keys": sorted(res.goal_keys), "exits": n}}
    return None


def tie(explorer: Explorer, guide: PlaceGuide, here: str, at: tuple[int, int], ways, goal: str,
        about: str | None = None, seen: Sequence[str] = (), go_to: bool = True) -> dict[str, Any] | None:
    """The tie for ``goal`` (see the module docstring): ``{"kind", "line", "target"}`` (and ``"text"``, the seen
    text, for the grass kind) or None. ``here``: the map key the player is on, ``at`` the tile; ``ways``: the
    walks from there (``Distances``) or None; ``seen``: the texts the player saw outside battle; ``go_to``: the
    model may send a go_to (the ``pathfinder`` switch), else the lines give the exits only."""
    if not isinstance(goal, str) or not goal.strip():
        return None
    named = _named_place(guide, here, goal)
    found = _thing(explorer, guide, here, ways, goal, about, named, go_to)
    if found is None and named is not None:
        found = _place(guide, here, named, go_to)
    if found is not None:
        return found
    if catch_goal([goal]):
        text = grass_text(seen)
        if text is None:
            return None
        m = explorer.maps.get(here)
        found = _grass(ways, at, m.seen if m is not None else frozenset())
        return None if found is None else {**found, "text": text}
    if _HEAL.search(fold(goal)):
        return _heal(explorer, guide, here, go_to)
    return None
