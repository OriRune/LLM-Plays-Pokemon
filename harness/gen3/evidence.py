"""Evidence for the goal ladder (WP8.18): ``Gen3Adapter.goal_evidence`` and ``Observation.story_mark``.

The core's goal ladder (switch ``goal_ladder``) asks a model closed questions about a goal it has held a
long time without getting anywhere, one at a time. Each question comes with evidence the harness takes
from the player's own play, never from the ROM beyond what was on screen, and never advice:

- ``events``: what happened in the game since the goal was written, oldest first: the event log's
  moments (``events.py``: an item gained or gone, the party, a badge, a battle with a trainer, a lost
  battle, a milestone place, a scene) and the places entered for the first time (the adapter's own
  record of first arrivals, ``Gen3Adapter._arrivals``). "Since" is counted on the adapter's act clocks:
  the core passes the goal's age in turns, and an act is one turn (a skipped turn has no act, so after
  skipped turns the window reaches back a little before the goal was written).
- ``blocks``: what stopped the player or came back the same, in the place the player is in and in the
  place the goal points at (its stamp's ``about``, the place its coordinates point at,
  ``Explorer.place_of``, and the places its words name, ``named_places``): scripted stops with their
  message and count, exits tried that did not open, people or things that showed the same text several
  times in a row (with the count and the start of the text), signs read again and again with the same
  text, tiles looked at again and again. Those about something the goal names (a person or a sign with
  its name) and the scripted stops first, then the most repeated; at most ``MAX_BLOCKS``. A person or
  thing the goal names that the player met and the game has since removed (it walked away, it was
  taken) is listed too ("no longer there").

  Two things are not listed (WP8.19, from a 1,006-turn 12B game of Dec 2, 2026, in which both parked the
  goal that mattered). An exit gone through again and again: it is the player's own loop, not something
  in the way, and "You went through the door at (16,13) in Pallet Town 37 times, between Pallet Town and
  Pallet Town - Professor Oak's Lab." was taken as what blocked "Find Professor Oak's Lab in Pallet
  Town". And a scripted stop away from the goal: a stop is listed only when its map is one of the goal's
  places (``_goal_keys``: the stamp's ``about``, the place its coordinates point at, the places its words
  name), or when an exit the memory knows the destination of, found only past the stop, leads to one of
  them (``_stop_leads_to``). The old man's stop in Viridian City had been taken as what blocked "Deliver
  Oak's Parcel to Professor Oak"; "Explore the north of Viridian City" still gets it.
- ``names``: the names the record holds: places been to, the labels the game printed for people
  ("BLUE"), and the start of the signs read.

The story mark (``story_mark``): an opaque string that changes only when the game's story state
changes. Read on the Dec 1, 2026 Gemma 12B run (``runs/20261201-112234_*``): the progress tokens'
``flags:N`` went 120, 121, 120 at every door (``FLAG_SYS_QL_DEPARTED``, the quest log's bookkeeping, set
indoors) and ``vars:`` changed while pacing (``VAR_MAP_SCENE_PALLET_TOWN_SIGN_LADY`` goes 1 and 0 as the
player walks past the sign lady, and the quest log's vars on every door). So the mark is a digest of the
non-temporary flags set except the quest log's (``_BOOKKEEPING``: badges, trainers beaten, items taken,
the story's own flags), the story milestones reached (latched: ``left_house`` comes and goes in the
milestones that hold now) and the kinds of key items held. No vars, money, experience, party or
position. A catch, a wild battle, walking and shopping change nothing in it; the starter, a trainer
beaten, an item ball, a key item handed over or a badge do.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Iterable

from harness.gen3.events import _BOOKKEEPING, _FIELD_FLAGS, _FLAG_START, LEFT_HOUSE, _profile_names
from harness.gen3.reader import VARS_START
from harness.gen3.explore import K_DOOR, K_ENTRANCE, K_MAT, K_STAIRS, SIDE_WORDS, _StopSay, _shortener
from harness.gen3.milestones import MILESTONES

MAX_BLOCKS = 8
"""Items of ``blocks`` at most (most repeated first)."""
MAX_EVENTS = 8
"""Items of ``events`` at most (the newest kept)."""
EVENT_QUOTE_TOKENS = 25
"""About how many tokens of the game's words each event keeps."""
SAME_TIMES = 2
"""A person, thing or sign is listed once it showed the same text this many times in a row."""
LOOK_TIMES = 3
"""A tile looked at with A is listed once it was looked at this many times."""
MAX_NAMES = 12
"""Names of each kind listed at most."""

_KIND_WORDS = {K_DOOR: "door", K_ENTRANCE: "entrance", K_MAT: "exit mat", K_STAIRS: "stairs"}
_MILESTONE_SET = frozenset(MILESTONES)
_EXCLUDED: dict[int, frozenset[int]] = {}


def _excluded_flags(profile) -> frozenset[int]:
    """The flag ids the mark leaves out: the quest log's bookkeeping (``events._BOOKKEEPING``) and those a field move
    sets and every map load clears (``events._FIELD_FLAGS``: Strength, Flash; WP7.80). Until then each use of Strength,
    and each door after it, changed the mark: stops that keep the old rule were forgotten and waiting goals came back."""
    key = id(profile)
    if key not in _EXCLUDED:
        names = _profile_names(profile)[0]
        _EXCLUDED[key] = frozenset(i for i, n in names.items() if _BOOKKEEPING.search(n) or n in _FIELD_FLAGS)
    return _EXCLUDED[key]


def story_mark(flags: bytes | None, facts, milestones: Iterable[str], profile) -> str | None:
    """The story mark (module docstring) from the non-temporary flag bytes (``events.read_story_bytes``),
    the facts of the same reading (for the key items) and the milestones reached so far (latched).
    None without the flag bytes."""
    if not flags:
        return None
    excluded = _excluded_flags(profile)
    ids = [(_FLAG_START + i) * 8 + bit for i, byte in enumerate(flags) for bit in range(8) if byte >> bit & 1]
    ids = [i for i in ids if i not in excluded]
    keys = sorted({it.name for it in (facts.snapshot.bag.get("Key Items") or ()) if it.item_id and it.quantity > 0})
    done = sorted(m for m in milestones if m in _MILESTONE_SET)
    body = ",".join(map(str, ids)) + "|" + ",".join(done) + "|" + ",".join(keys)
    return f"story-{len(ids)}-{len(done)}-{len(keys)}-" + hashlib.sha1(body.encode("utf-8")).hexdigest()[:10]


def stop_story(flags: bytes | None, var_data: bytes | None, milestones: Iterable[str], profile) -> str | None:
    """What clears the exploration memory's stops when it changes (WP7.19, ``Explorer.update``'s
    ``story``): the non-temporary flags set and the story vars (``events.read_story_bytes``), less the quest
    log's bookkeeping (``_BOOKKEEPING``), and the milestones that hold now. WP7.49: it was the progress
    tokens, whose ``flags:N`` counts ``FLAG_SYS_QL_DEPARTED``, set and cleared at every door; Route 23's
    badge guard stopped Qwen 4 35B 7 times (Dec 5, 2026, turns 2777 to 3029) and each stop was forgotten
    at the gatehouse door, so the people line kept "policeman (15,149) not talked to yet" and the target
    named the ground past him. Unlike ``story_mark`` it keeps the vars: a scene that sets only a var (a
    map scene var) still clears the stops. Of ``milestones`` only the story's (``MILESTONES``) count. None without
    the bytes (a lag frame)."""
    if not flags or var_data is None:
        return None
    excluded = _excluded_flags(profile)
    ids = [(_FLAG_START + i) * 8 + bit for i, byte in enumerate(flags) for bit in range(8) if byte >> bit & 1]
    ids = [i for i in ids if i not in excluded]
    kept = bytearray(var_data)
    for i in _excluded_var_offsets(profile, len(kept)):
        kept[i:i + 2] = b"\0\0"
    # Only the story's milestones: a bench trial's conditions (``entered:<MAP>``, ``battle_ended``, ``healed``, ...)
    # are latched by the same tracker, and entering Mt. Moon had cleared the Viridian Gym door's firm stop
    # (Dec 5, 2026, bench M1, turn 4996), so the target named that locked door again from other places.
    done = sorted(m for m in milestones if m in _MILESTONE_SET)
    body = ",".join(map(str, ids)) + "|" + bytes(kept).hex() + "|" + ",".join(done)
    return hashlib.sha1(body.encode("utf-8")).hexdigest()[:16]


_EXCLUDED_VARS: dict[int, tuple[int, ...]] = {}


def _excluded_var_offsets(profile, size: int) -> tuple[int, ...]:
    """Byte offsets, in the var bytes of ``events.read_story_bytes``, of the quest log's vars."""
    key = id(profile)
    if key not in _EXCLUDED_VARS:
        names = _profile_names(profile)[1]
        _EXCLUDED_VARS[key] = tuple((v - VARS_START) * 2 for v, n in names.items()
                                    if _BOOKKEEPING.search(n) and 0 <= (v - VARS_START) * 2 < size)
    return _EXCLUDED_VARS[key]


def _ago(n: int) -> str:
    n = max(1, n)
    return "1 turn ago" if n == 1 else f"{n} turns ago"


def _times(n: int) -> str:
    return "once" if n == 1 else "twice" if n == 2 else f"{n} times"


def _events(adapter, turns_ago: int | None) -> list[tuple[int, str]]:
    """(age in acts, sentence) of the events and first arrivals since ``turns_ago`` acts ago."""
    log = adapter.events
    out: list[tuple[int, str]] = []
    told_places = set()
    for e in log.events:
        if e.facts == [LEFT_HOUSE]:
            continue
        ago = log.acts - e.act + 1
        if turns_ago is not None and ago > turns_ago:
            continue
        line = e.line(log.acts, EVENT_QUOTE_TOKENS)
        out.append((ago, line[2:] if line.startswith("- ") else line))
        if "milestone" in e.kinds:
            told_places.add(e.place.split(" - ")[0])
    ex = adapter.explorer
    for key, act in sorted(getattr(adapter, "_arrivals", {}).items(), key=lambda kv: kv[1]):
        if act <= 0:
            continue                      # there before the record began, or the trial's first place
        ago = ex.acts - act + 1
        if turns_ago is not None and ago > turns_ago:
            continue
        m = ex.maps.get(key)
        if m is None or m.name in told_places:
            continue
        out.append((ago, f"{_ago(ago)}: you entered {m.name} for the first time."))
    out.sort(key=lambda a: -a[0])
    return out[-MAX_EVENTS:]


_GENERIC = frozenset({"the", "your", "house", "town", "city", "route", "room", "floor", "building", "place", "and",
                      "for", "with", "into", "from"})
_VERBS = frozenset({"talk", "speak", "ask", "check", "find", "read", "get", "open", "see", "look", "visit",
                    "explore", "walk", "enter", "leave", "try", "use", "give", "take", "again", "more", "new"})
"""Words of a goal that name no place, person or sign (for which blocks are about the goal)."""
_WORD = re.compile(r"[A-Za-zÀ-ÿ]+(?:'s)?")


def _place_words(text: str) -> tuple[set[str], set[str]]:
    """The words of a text for naming a place (possessives as the name, generic words left out), and of
    them those written with a capital letter after the first word (names)."""
    words, names = set(), set()
    for i, w in enumerate(_WORD.findall(text)):
        base = w[:-2] if w.lower().endswith("'s") else w
        low = base.lower()
        if len(low) < 3 or low in _GENERIC:
            continue
        words.add(low)
        if i > 0 and base[:1].isupper():
            names.add(low)
    return words, names


def named_places(adapter, text: str) -> list[str]:
    """The map keys of the places the memory holds whose own name (without its town) the goal's text
    names: two of its words, or one that the goal writes as a name ("Find Oak" names "Professor Oak's
    Lab"; "Go to Professor Oak's house" too)."""
    words, names = _place_words(text)
    out = []
    for key, m in sorted(adapter.explorer.maps.items()):
        own, _ = _place_words(m.name.split(" - ")[-1])
        shared = own & words
        if len(shared) >= 2 or shared & names:
            out.append(key)
    return out


def _goal_keys(adapter, here: str, text: str, about: str | None) -> list[str]:
    """The map keys of the goal's own places: ``about``, the place its coordinates point at
    (``Explorer.place_of``) and the places its words name (``named_places``), each once."""
    ex = adapter.explorer
    names = [about] if about else []
    try:
        pointed = ex.place_of(here, text)
    except Exception:
        pointed = None
    if pointed:
        names.append(pointed)
    keys: list[str] = []
    for name in names:
        for key, m in sorted(ex.maps.items()):
            if m.name == name and key not in keys:
                keys.append(key)
    for key in named_places(adapter, text):
        if key not in keys:
            keys.append(key)
    return keys


def _places(adapter, text: str, about: str | None) -> tuple[list[str], set[str]]:
    """The map keys evidence is gathered from: the current map, then the goal's places (``_goal_keys``),
    each once; and the goal's places as a set (a scripted stop is offered only about those)."""
    group, num = adapter._flags.map_id()
    here = f"{group}.{num}"
    goal = _goal_keys(adapter, here, text, about)
    keys = [here] if here in adapter.explorer.maps else []
    keys += [k for k in goal if k not in keys]
    return keys, set(goal)


def _stop_leads_to(ex, m, info, goal: set[str]) -> bool:
    """A scripted stop of map ``m`` (its ``StopInfo`` ``info``) stands before a place of ``goal``: an
    exit the memory knows a destination of is among the tiles found only past the stop (a door: the tile
    below it, from which it is entered)."""
    if info is None or not info.behind:
        return False
    for (x, y), e in m.exits.items():
        if (x, y) not in info.behind and not (e.kind == K_DOOR and (x, y + 1) in info.behind):
            continue
        for key, name in ((e.leads_key, e.leads_to), (e.came_key, e.came_from)):
            if key in goal or (key is None and name and any(ex.maps[k].name == name for k in goal if k in ex.maps)):
                return True
    return False


def _blocks(adapter, keys: list[str], text: str = "", goal: set[str] | None = None) -> list[str]:
    """What stopped the player or came back the same on the maps ``keys``: those whose subject (a person's
    name and word, a sign's text) shares a name with the goal's text first, and scripted stops, then the
    most repeated; at most ``MAX_BLOCKS``. A scripted stop is listed only when its map is one of the goal's
    places ``goal`` (``_goal_keys``) or it stands before one (``_stop_leads_to``). Exits gone through, however
    often, are never listed (WP8.19)."""
    goal = set() if goal is None else goal
    ex = adapter.explorer
    here = ex.maps.get(keys[0]) if keys else None
    short = _shortener(here.name if here is not None else "")
    words, _ = _place_words(text)
    wanted = words - _VERBS

    def about(subject: str | None) -> bool:
        return bool(subject) and bool(_place_words(subject)[0] & wanted)

    found: list[tuple[bool, int, int, str]] = []        # (about the goal, count, order, sentence)

    def add(relevant: bool, count: int, sentence: str) -> None:
        found.append((relevant, count, len(found), sentence))

    for key in keys:
        m = ex.maps.get(key)
        if m is None:
            continue
        place = short(m.name)
        say = _StopSay(ex, m)
        for (x, y) in sorted(m.stops, key=lambda t: (t[1], t[0])):
            info = m.stop_info.get((x, y))
            # A stop is in the way of the goal only where the goal is: on Dec 2, 2026 the old man's stop
            # in Viridian City was offered for "Deliver Oak's Parcel to Professor Oak", the 12B took it,
            # and the true goal waited for hundreds of turns.
            if key not in goal and not _stop_leads_to(ex, m, info, goal):
                continue
            times = info.times if info is not None else 1
            add(True, times, f"At ({x},{y}) in {place} a step stopped you {say.about((x, y))}.")
        for (x, y), e in sorted(m.exits.items()):
            word = _KIND_WORDS.get(e.kind)
            if e.tried and not e.used:
                what = f"The {word} at ({x},{y})" if word else f"The {SIDE_WORDS.get(e.direction or 'up', 'north')} edge"
                add(True, 2, f"{what} of {place} did not take you anywhere when you tried it.")
            # An exit gone through again and again is the player's own loop, never something in the way
            # (WP8.19): on E4 the 12B took its house door, used 13 times, as what blocked "Find Professor
            # Oak", and on Dec 2, 2026 the lab door, used 37 times, as what blocked "Find Professor Oak's
            # Lab in Pallet Town" (listed then because it led to the place the goal names); both goals
            # were parked.
        for p in sorted(m.people.values(), key=lambda p: (p.y, p.x)):
            if p.gone and p.talked and about(f"{p.word} {p.name or ''} {p.speaker or ''}"):
                who = f'{p.who} "{p.speaker}"' if p.speaker else p.who
                add(True, 1, f"{'' if p.name else 'The '}{who} you met in {place} is no longer there.")
                continue
            if p.gone or p.talks < SAME_TIMES or p.same < SAME_TIMES:
                continue
            who = f'{p.who} "{p.speaker}"' if p.speaker else p.who
            verb, did = ("showed", "checked it") if p.category == "thing" else ("said", "talked to them")
            quote = f': "{p.quote}"' if p.quote else ""
            add(about(f"{p.word} {p.name or ''} {p.speaker or ''}"), p.same,
                f"{'' if p.name else 'The '}{who} at ({p.x},{p.y}) in {place} {verb} the same the last {p.same} times you {did}{quote}.")
        for (x, y), r in sorted(m.sign_reads.items()):
            if r.reads < SAME_TIMES or r.same < SAME_TIMES:
                continue
            sign = m.signs.get((x, y))
            quote = f': "{sign}"' if sign else ""
            add(about(sign), r.same,
                f"You read the sign at ({x},{y}) in {place} {_times(r.reads)}, the same text the last {r.same} times{quote}.")
        for (x, y), r in sorted(m.looks.items()):
            if r.reads < LOOK_TIMES:
                continue
            quote = f': "{r.quote}"' if r.quote else ""
            add(False, r.reads, f"You looked at ({x},{y}) in {place} {_times(r.reads)}{quote}.")
    found.sort(key=lambda f: (not f[0], -f[1], f[2]))
    return [f[3] for f in found[:MAX_BLOCKS]]


def _names(adapter, keys: list[str]) -> list[str]:
    ex = adapter.explorer
    maps = sorted(ex.maps.values(), key=lambda m: (-m.visit, m.key))
    current = [ex.maps[k] for k in keys[:1] if k in ex.maps]
    order = current + [m for m in maps if m not in current]
    out: list[str] = []
    places = [m.name for m in order][:MAX_NAMES]
    if places:
        out.append("Places you have been: " + "; ".join(places) + ".")
    people = []
    for m in order:
        for p in sorted(m.people.values(), key=lambda p: (p.y, p.x)):
            if p.name and not p.gone:          # a trainer's name from its battle (WP7.44)
                people.append(f'"{p.name}" (the {p.word} in {m.name})')
            if p.speaker and not p.gone:
                people.append(f'"{p.speaker}" (the {p.word} in {m.name})')
    if people:
        out.append("Names the game printed for people: " + "; ".join(list(dict.fromkeys(people))[:MAX_NAMES]) + ".")
    signs = []
    for m in order:
        for (x, y), text in sorted(m.signs.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            signs.append(f'"{text}" (sign at ({x},{y}) in {m.name})')
    if signs:
        out.append("Signs you read: " + "; ".join(signs[:MAX_NAMES]) + ".")
    return out


def goal_evidence(adapter, text: str, about: str | None = None, turns_ago: int | None = None) -> dict[str, list[str]]:
    """The evidence for the goal ladder (module docstring): ``{"events", "blocks", "names"}``, each a list
    of plain sentences, possibly empty. Reads the adapter's memories and the player's map id; no frame
    passes."""
    keys, goal = _places(adapter, text or "", about)
    return {
        "events": [s for _, s in _events(adapter, turns_ago)],
        "blocks": _blocks(adapter, keys, text or "", goal),
        "names": _names(adapter, keys),
    }


def evidence_dump(evidence: dict[str, Any]) -> str:
    """The evidence as text, for a person reading a probe or a test failure."""
    lines = []
    for key in ("events", "blocks", "names"):
        lines.append(f"{key}:")
        lines += [f"  - {s}" for s in evidence.get(key) or ()] or ["  (none)"]
    return "\n".join(lines)
