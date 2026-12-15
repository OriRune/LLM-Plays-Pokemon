"""Goal sentences made from this adapter's own texts, for the goal menu (``goal_menu``, WP8.28; first built
for the probe ``tools/probe_goal_menu.py``, WP8.27).

At a stall the core may offer the model a closed choice of its next goal. The candidates come only from
texts the turn's prompt already holds, so the harness never tells the model anything it has not
discovered. Those texts are this adapter's formats, so they are read here:

- the exploration target line (``Explorer.target``, ``Observation.target_text``): "Go to (17,2) in Pallet
  Town: ground you have not walked", "Use the exit mat (6,12) in ..., not used yet",
- the asked line (``Observation.asked_text``): 'Do what you were asked in Viridian City - Mart: "Can I get
  you to take it to him?" (you were given Oak's Parcel)',
- the untried list (``Observation.untried_text`` / ``untried_reach_text``): the first way out not used, the
  first person, thing and sign of each sentence, a side not seen, and each "Elsewhere" place with a known
  way ("Go to Route 22: the north not seen").

Every candidate keeps the exact string it was made from (``source``); the core drops one whose source is
not in the prompt (``harness.core.goal_menu.choose_candidates``), de-duplicates them against the goals and
each other and keeps the first few. Skipped here: what "cannot be reached", what lies past a stop, places
with no known way. Pure functions over strings: nothing here reads the game.

Each candidate is a plain dict (the core's ``goal_menu.Candidate`` fields): ``kind`` (``target``,
``asked``, ``exit``, ``person``, ``thing``, ``sign``, ``side`` or ``elsewhere``), ``text`` (the goal
sentence), ``source``, ``origin`` (``target line``, ``asked line`` or ``untried list``), ``place`` (the
place the goal is in, or the place to go to), ``coord`` (``(x,y)`` or None), ``reachable`` (from the walk
marks of the source: True, False, or None when the text cannot say), ``covers`` (names that make it a
duplicate of a goal that holds one: the items the asked line handed over) and ``goes_to`` (it goes to a
place as a whole, with no coordinate).
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Sequence

NO_WAY = "no way found from here"
NOT_REACHED = "not reached by any way you have used"
"""How "Elsewhere" says a part of a place no used way reaches (``parts.far_words``)."""
BEEN_THERE = "no way you have used reaches it"
"""The same of a part the player stood in (``parts.BEEN_THERE``, item 134)."""
_ELSEWHERE = re.compile(r"in (?P<name>.+?) \((?P<far>[^()]*)\): (?P<what>.+)$")
"""One place of "Elsewhere": ``in Route 2 (south-east part) (not reached by any way you have used): 3 things not
checked``. How far is the last bracket before the colon and holds no bracket, so a part's word stays in the name
(WP7.66: the old pattern read "Route 2" with the rest as how far, and "Go to Route 2: 3 things not checked" was
offered, ``reachable`` true, and taken at turn 5476 of the Luna game, for a part no way used reaches)."""

_COORD = re.compile(r"\((\d+),(\d+)\)")
_STEPS_NOTE = re.compile(r"\s*\((?:\d+ steps? from here|where you stand|no way found from here)[^()]*\)$")


def _item(kind: str, text: str, source: str, origin: str, place: str | None = None, coord: str | None = None,
          reachable: bool | None = None, covers: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"kind": kind, "text": text, "source": source, "origin": origin, "place": place, "coord": coord,
            "reachable": reachable, "covers": list(covers),
            "goes_to": kind == "elsewhere" or (kind == "target" and coord is None)}


def _top_split(text: str, seps: Sequence[str]) -> list[str]:
    """``text`` split at any of ``seps`` outside brackets and double quotes."""
    out, depth, quoted, start, i = [], 0, False, 0, 0
    while i < len(text):
        ch = text[i]
        if ch == '"':
            quoted = not quoted
        elif not quoted and ch in "([":
            depth += 1
        elif not quoted and ch in ")]":
            depth = max(0, depth - 1)
        elif not quoted and depth == 0:
            hit = next((s for s in seps if text.startswith(s, i)), None)
            if hit:
                out.append(text[start:i])
                i += len(hit)
                start = i
                continue
        i += 1
    out.append(text[start:])
    return [p for p in out if p.strip()]


def sentences(text: str) -> list[str]:
    """The sentences of a harness text (split after ``.`` outside quotes and brackets), each with its stop."""
    return [p.strip() if p.rstrip().endswith(".") else p.strip() + "." for p in _top_split(text.strip(), [". "])]


def _first_coord(text: str) -> str | None:
    m = _COORD.search(text)
    return f"({m.group(1)},{m.group(2)})" if m else None


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:] if text[:1].isupper() and not text[:2].isupper() else text


def _way_known(source: str, default: bool | None) -> bool | None:
    if NO_WAY in source or "no way there known" in source or "cannot be reached" in source \
            or NOT_REACHED in source or BEEN_THERE in source:
        return False
    if re.search(r"steps? from here|where you stand|through \d+ exits?|exits? away", source):
        return True
    return default


def _full_name(name: str, location: str | None, prompt_text: str) -> str:
    """A place name as the prompt shortens it inside a town ("1F" in Mt. Moon), written whole when the
    whole name is in the prompt too; else as given."""
    if location and " - " in location and " - " not in name:
        whole = f"{location.split(' - ', 1)[0]} - {name}"
        if whole in prompt_text:
            return whole
    return name


def target_candidate(line: str | None, location: str | None, prompt_text: str = "") -> dict[str, Any] | None:
    """The exploration target line as a goal: ``Go to (17,2) in Pallet Town: ground you have not walked``."""
    line = (line or "").strip()
    if not line:
        return None
    place = location or "this place"
    reach = _way_known(line, True)
    m = re.match(r"A way out of here you have not used: the (.+?)(?:, |; )", line)
    if m:
        label = m.group(1)
        coord = _first_coord(label)
        verb = "Cross" if " edge " in f" {label} " else "Use"
        joint = "of" if verb == "Cross" else "in"
        return _item("target", f"{verb} the {label} {joint} {place}, not used yet", line, "target line",
                     location, coord, reach)
    m = re.match(r"(Part of the|The) ([\w-]+) side of this place has not been seen: \((\d+),(\d+)\)", line)
    if m:
        part = "part of " if m.group(1) == "Part of the" else ""
        coord = f"({m.group(3)},{m.group(4)})"
        return _item("target", f"Go to {coord} in {place}: {part}the {m.group(2)} side has not been seen",
                     line, "target line", location, coord, reach)
    m = re.match(r"Ground you have not walked: \((\d+),(\d+)\)", line)
    if m:
        coord = f"({m.group(1)},{m.group(2)})"
        return _item("target", f"Go to {coord} in {place}: ground you have not walked", line, "target line",
                     location, coord, reach)
    m = re.match(r"Ground opened here .+?\. Within a walk now and not earlier on this visit: (the .+?) to (.+?), "
                 r"(?:\d+ steps? from here|where you stand)", line)          # the visit's ledger (WP7.81)
    if m:
        return _item("target", f"Go through {m.group(1)} in {place} to {m.group(2)}", line, "target line", location,
                     _first_coord(m.group(1)), reach)
    m = re.match(r"Ground opened here .+?: ground you walked before, \((\d+),(\d+)\)", line)
    if m:
        coord = f"({m.group(1)},{m.group(2)})"
        return _item("target", f"Go to {coord} in {place}: ground you walked before", line, "target line", location,
                     coord, reach)
    # the dark's words since WP7.76; what is left here and was left alone before it, since WP7.79
    lead = r"(?:Left here: .+?\. Apart from that, n|N)othing left here(?: that the light shows)?\. In "
    m = re.match(lead + r"([^()]+? \((?:[\w-]+ part|part around \(\d+,\d+\))\)) \((.*)\): (.+?)\.?$",
                 line) or re.match(lead + r"(.+?) \((.*)\): (.+?)\.?$", line)   # with its part (WP7.66)
    if m:
        name = _full_name(m.group(1), location, prompt_text)
        return _item("target", f"Go to {name}: {m.group(3)}", line, "target line", name, None, reach)
    return None


_ASKED = re.compile(r'^(?P<when>[^"]*?), in (?P<place>[^"]+?): "(?P<quote>.*)"(?P<rest>.*)$', re.S)
_GIVEN = re.compile(r"You were given (?P<items>.+?), which (?:is|are) still in your bag")


def asked_candidate(text: str | None) -> dict[str, Any] | None:
    """The asked line as a goal: ``Do what you were asked in Viridian City - Mart: "Can I get you to take it
    to him?" (you were given Oak's Parcel)``; the request is the quote's last sentence that asks or tells
    the player to do something (``events._asks``), and with none there is no candidate (WP7.56: the
    last sentence alone had made 'Do what you were asked in Cerulean City: "Bye!"', offered at every
    goal menu of turns 7151 to 7703 of Qwen 4 35B's game of Dec 6, 2026, and taken once)."""
    from harness.gen3.events import _asks
    text = (text or "").strip()
    m = _ASKED.match(text)
    if not m:
        return None
    quote = m.group("quote").strip().lstrip(".").strip()
    parts = [p.strip() for p in re.split(r"(?<=[.!?…])\s+", quote) if p.strip()]
    asks = [p for p in parts if _asks(p)]
    if not asks:
        return None
    request = asks[-1]
    given = _GIVEN.search(m.group("rest"))
    items = tuple(i.strip() for i in re.split(r", | and ", given.group("items"))) if given else ()
    goal = f'Do what you were asked in {m.group("place")}: "{request}"'
    if given:
        goal += f" (you were given {given.group('items')})"
    return _item("asked", goal, text, "asked line", m.group("place"), None, None, items)


_VERBS = (("talked to", "person", "Talk to"), ("checked", "thing", "Check"), ("read", "sign", "Read"))


def untried_candidates(text: str | None, location: str | None, prompt_text: str = "",
                       reach_text: bool = True) -> list[dict[str, Any]]:
    """Goal sentences from the untried list, in its order, the first named of each kind: a way out not
    used, a person, a thing, a sign, a side not seen, each "Elsewhere" place. Skipped: what "cannot be
    reached", what lies past a stop, and places with no known way. ``reach_text``: the list is the
    planner's (it names only what a walk reaches)."""
    out: list[dict[str, Any]] = []
    place = location or "this place"
    default = True if reach_text else None
    for s in sentences(text or ""):
        body = s[:-1]
        if "cannot be reached" in s or s.startswith("The way to "):
            continue
        if s.startswith("Not tried yet here: "):
            for item in _top_split(body[len("Not tried yet here: "):], [", ", " and "]):
                if re.match(r"\d+ more", item):
                    continue
                label = _STEPS_NOTE.sub("", item.strip())
                verb = "Take" if label.startswith("the way on past") else "Use"
                out.append(_item("exit", f"{verb} {label} in {place}, not used yet", item.strip(),
                                 "untried list", location, _first_coord(label), _way_known(item, default)))
                break
            continue
        if s.startswith("Elsewhere, nearest first: "):
            for part in _top_split(body[len("Elsewhere, nearest first: "):], ["; "]):
                m = _ELSEWHERE.match(part.strip())
                if not m or "no way there known" in m.group("far") or NOT_REACHED in m.group("far") \
                        or BEEN_THERE in m.group("far"):
                    continue
                name = _full_name(m.group("name"), location, prompt_text)
                out.append(_item("elsewhere", f"Go to {name}: {m.group('what')}", part.strip(), "untried list",
                                 name, None, _way_known(part, default)))
            continue
        m = re.match(r"How far this place goes to the (.+) has not been seen$", body)
        if m:
            if NO_WAY not in s:
                out.append(_item("side", f"Find how far {place} goes to the {m.group(1)}", s, "untried list",
                                 location, None, default))
            continue
        for verb, kind, word in _VERBS:
            m = re.match(rf"(.+) (?:has|have) not been {verb}$", body)
            if m:
                first = _top_split(m.group(1), [", ", " and "])[0].strip()
                if re.match(r"\d+ more", first):
                    break
                label = _lower_first(_STEPS_NOTE.sub("", first))
                out.append(_item(kind, f"{word} {label} in {place}", first, "untried list", location,
                                 _first_coord(label), _way_known(first, default)))
                break
    return out


_ORDER = {"exit": 0, "elsewhere": 1, "person": 2, "thing": 3, "sign": 4, "side": 5}


def candidate_pool(target: dict[str, Any] | None, asked: dict[str, Any] | None,
                   untried: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The order candidates are taken in: the target line, the asked line, then the untried list with its
    "Elsewhere" places after its ways out."""
    rest = sorted(untried, key=lambda c: _ORDER.get(c["kind"], 9))     # stable: the list's own order within a kind
    return [c for c in (target, asked) if c is not None] + rest


ROOM_SIZE = 16
"""A room is small up to this many tiles each way: about what one screen (15 by 11) shows."""


def is_small_room(width: int, height: int, closed: Iterable[str]) -> bool:
    """A place no other map connects to on any side (``MapMemory.closed``), at most ``ROOM_SIZE`` each way."""
    return set(closed) >= {"up", "down", "left", "right"} and 0 < width <= ROOM_SIZE and 0 < height <= ROOM_SIZE


def _room_floor(c: dict[str, Any]) -> bool:
    """A patch of floor not walked, part of a side, or how far the place goes."""
    return c["kind"] == "side" or (c["kind"] == "target" and c["coord"] is not None
                                   and (c["text"].endswith(": ground you have not walked") or ": part of the " in c["text"]))


def goal_candidates(*, target: str | None, asked: str | None, untried: str | None, location: str | None,
                    prompt_text: str, reach_text: bool, small_room: bool = False) -> list[dict[str, Any]]:
    """Every goal sentence the three texts give, in the order they are offered (``candidate_pool``). The
    caller passes None for a text its switch does not show; ``reach_text``: ``untried`` is the planner's
    list (``Observation.untried_reach_text``). ``small_room`` (``is_small_room`` of ``location``): its floor
    candidates are marked ``last``, so the core offers one only when there is nothing else (WP8.59: Gemma E4B was
    offered "Go to (4,3) in Pallet Town - your house 2F: ground you have not walked" first at T51, then "(1,4)" at
    T111, took both and stayed upstairs to T178, with the town's unseen north second on the list; Dec 13, 2026)."""
    pool = candidate_pool(target_candidate(target, location, prompt_text), asked_candidate(asked),
                          untried_candidates(untried, location, prompt_text, reach_text))
    return [{**c, "last": True} if small_room and _room_floor(c) else c for c in pool]
