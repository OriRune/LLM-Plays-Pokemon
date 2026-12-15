"""What is, right now, at the coordinates a goal names (WP7.26): ``Gen3Adapter.spot_of``.

Models keep goals whose coordinates belong to another place or to someone who has left: Qwen3.5 9B
wrote "Talk to the spiky-haired boy at (10,5)" in Oak's lab, kept it 140 turns, and after leaving
pressed A at (10,5) in Pallet Town (open ground) for 50 turns; earlier it carried "Check the sign at
(11,1)" from its house into the lab for 47 turns. The goal's tag ("[written turn 59, while in ...
Oak's Lab]") was shown and ignored. The core shows the sentence this module builds on a line under
the goal (``goal_check``), on every prompt, so the model reads what its coordinates hold where it is.

``spot_text(text, spotter, about)`` describes the first ``MAX_COORDS`` coordinates the text names
(parsed by ``explore.coords_in``: "(10,5)", "(10, 5)", "[10,5]", "10,5", "x=10 y=5") and says how
many more there are; facts only, never advice and never whether the goal is right:

- On screen (the tile map of the last settled reading): the tile in the text map's words. A person
  or thing with its word, the speaker's label the game printed and whether it was talked to (or
  checked) and how often; a door, stairs or exit mat with where it leads as the memory knows it;
  a sign with its text or "not read yet"; a tile that can be looked at, with how often it was and
  the start of what it showed (WP7.28); the player's own tile ("where you are standing"); open
  ground, tall grass, water, a ledge, a counter, blocked.
- In the place but off screen: what the memory holds there (an exit, a sign, a tile looked at, the
  person last seen there with whether and how often they were talked to and the start of what they
  said: WP7.28, since a goal lived 35 turns past its conversation while the note said only "you last
  saw the boy there"), else "off screen now", or "off screen and has not been on screen yet".
- Outside the place: "(16,13) is not in this place, which goes from (0,0) to (12,13)."

Coordinates of one kind and state share a clause ("(8,4) and (9,4) are item balls, each checked
twice"; WP7.28: a goal naming three item balls had only two described, and the third was the one not
checked).

The goal's place (WP7.28). The sentence the model reads first is about the place the goal means,
when that is another place than the current one:

1. ``about``, the location label the knowledge base stamped on the goal when it was written (the
   adapter's ``place_of``; the core passes it when it has one), when that place is in the memory and
   holds something at a coordinate (an exit, sign, person, thing, tile looked at) or the coordinates
   are all outside the current place;
2. else a place the goal's text names ("Talk to the boy at (20,16) in Route 1"), on the same terms;
3. else ``written``, the location label of the turn the goal was written in (``GoalStamp.place``; the
   core passes it since WP8.19), when that place holds something at a coordinate;
4. else, only for a goal with no stamp (``written`` not given: written before WP8.16), the one other place
   that holds something at a coordinate, when the current place holds nothing there (two or more such
   places: the current place is described, with the latest of them after it, ``Explorer.where_else``).

A place's name in the goal's words may be part of its label (WP8.57, ``Spotter._partly_named``): an area by
its whole name or a word no other area has ("Victory Road", "Mansion B1F", "Viridian Gym"), narrowed by the
words of its own part, else the floor the goal was written in, the current one, or the area itself. A label's
last part alone that is a side's word ("Safari Zone - East", "- Center") names nothing ("the east gate"). A
goal with a stamp is never read in a place that only happens to hold something at the same numbers: in the
GPT-6 Luna game of Dec 10, 2026 a Victory Road goal read Silph Co. 3F's picture at (15,3) (T23357), a goal
written and read in Viridian City - Gym added "In Route 24, (5,21) is where you last saw CAMPER SHANE" (T21594),
and "Return to Mansion B1F ... the east gate from (24,30)" read Safari Zone - East (T20385).

Between 2 and 3 (WP7.67): when the goal's words (or, naming no place, its tag) name another place whose ground holds
every coordinate and the current place holds nothing at them, the sentence is about that place even though it holds
nothing named there ("In Rock Tunnel - 1F, (40,27) is a tile you have seen."; LUNA T12620 had read B1F's (40,27)).

One coordinate on another floor (WP7.95, item 170). In a text read in the current place, a coordinate after which
the nearest floor word before it, since the previous coordinate and in the same sentence, is another floor of the same
building ("go down to 1F east and then reach the stairs at (25,27)": a bare "1F", "B1F", or that floor's whole label) is
read on that floor when its memory holds something there ("In 1F, (25,27) is stairs ..."); when it holds nothing there,
a coordinate never on screen here gets no "no way found from here" (it may be the other floor's). Luna's note on
Pokémon Mansion - 3F (T66656) had read "(25,27) is off screen and has not been on screen yet; no way found from here."

In a dark cave (WP7.62) a tile outside the light is told from the memory ("too dark to see now; you have walked on
it"), never from the screen's dark cell (WP7.67: it had read "blocked (# on the map)"). A coordinate of the current
place with no way to it names the one person or thing whose absence alone opens one, with what checking it showed
("no way found from here: the small tree at (19,24) is in the way; you checked it, and it showed "..."", WP7.67).

When none of these gives a place, the goal was written in another place than the current one, and
neither ``about`` nor the goal's words name the current place, the coordinates mean nothing known here:
"(13,17) was written while you were in Pallet Town - Professor Oak's Lab; you are in Viridian City
now.", with what the current place holds at them only when that is something ("Here in Viridian City,
(13,17) is a door to School."). Before WP8.19 the current place's tile was described as if it were the
goal's: on Dec 2, 2026 the 12B's side goal "Talk to the fat man at (13,17)", written in Oak's lab
(about Pallet Town; the fat man had moved, so ``place_of`` found nothing), read "Here in Viridian City,
(13,17) is off screen now."; the model rewrote it as a Viridian City goal and walked there.

Then the sentence is "In Route 1, (20,16) is where you last saw the boy, talked to once, said "See
those ledges along the road?"." followed by what the current place holds at the same coordinates
only when that is something (a feature, or the player's own tile: "Here in your house 1F, (10,2) is
where you are standing."), else by "You are in Pallet Town now." In the Nov 30 Qwen3.6 run the note
under "Talk to the boy at (20,16) in Route 1" opened with "Here in Pallet Town, (20,16) is open
ground with nobody on it." on the turns it was in Pallet Town, and with "(20,16) is not in this
place, which goes from (0,0) to (12,13)." for 20 turns in the lab: true, and about nothing the goal
meant. Both are left out now; that the coordinates are not the current place's follows from "You
are in ... now".

The place is the memory's location label, without its town when the rest has two words or more
("Professor Oak's Lab", but "Viridian City - House"). Everything comes from the last settled reading
(``TileMap``) and the exploration memory; nothing is read from RAM and no frame passes, so the answer
is the same for the same reading and memory. A ``Spotter`` is built once per reading (the memory's
notes on the map, about 0.5 ms) and answers any number of goals (20 to 130 µs each). No tile map (a
battle, a menu, a fade): no sentence. On the Nov 30 Qwen3.5 9B and Ornith logs, replayed, 1,171 of
1,289 goal-turns with coordinates would have had a sentence (the rest were in battles or menus), about
24 tokens each.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from harness.gen3.explore import FALLS, K_EDGE, Explorer, MapMemory, Person, _and, _holds, _shortener, _way_mark, coords_in, tied_place
from harness.gen3.explore import _COORDS, _FLOOR, _named_before, _named_in, floor_named
from harness.gen3.facts import place_label
from harness.gen3.parts import other_part_words
from harness.gen3.progress import tiles_words
from harness.gen3.tilemap import (ANOTHER_LEVEL, BLOCKED, COUNTER, DARK, DOOR, GRASS, LEDGE, LOOK, OPEN, PERSON,
                                  BOULDER_WORD, PRESS_WARP, SIGN, STEP_WARP, THING, WATER, TileMap, _field_tables)

MAX_COORDS = 4
"""Coordinates of one goal described, at most (the first ones written); the rest are counted."""

_SOMEONE = re.compile(r"\b(?:(?:talk|speak|ask|fight|battle|challenge|greet)(?:s|ed)?|apologi[sz]e|person|people|"
                      r"someone|somebody|oak|mom|mother|rival|npc)\b", re.I)
"""Words of a goal that name someone (besides the sprites' words). Not "asking" ("the sign about asking
for help")."""

NEAR = 4
"""Where the person or thing a goal names is now is said only within this many steps (across plus
down) of the goal's tile: farther, it may be another one with the same word."""

_GROUND = {OPEN: "open ground", GRASS: "tall grass"}
_PLAIN = {WATER: "water", COUNTER: "a counter", BLOCKED: f"blocked ({BLOCKED} on the map)"}
SWIM = "water you can surf on"
"""An open tile of water while the player surfs (``TileMap.swims``)."""
_GROUPED_GROUND = frozenset({"open ground", "tall grass", "water", SWIM, f"blocked ({BLOCKED} on the map)",
                             "open ground with nobody on it", "open ground with nothing on it",
                             "tall grass with nobody on it", "tall grass with nothing on it"})
"""Plain descriptions that coordinates side by side in a goal may share ("(3,4) and (4,4) are open
ground")."""
_EXIT_KIND = {DOOR: "a door", STEP_WARP: "stairs or an entrance"}
_EXIT_WORDS = {"door": "a door", "entrance": "stairs or an entrance", "mat": "an exit mat", "stairs": "stairs"}
"""The memory's exit kinds (``explore.K_*``, not edges) in the words of ``Explorer.where_else``."""


def _exit_kind_word(e) -> str:
    """``_EXIT_WORDS`` of an exit the memory holds, "a hole" or "thin ice" for one the player fell through (WP7.78)."""
    if e.direction in FALLS:
        return "a hole" if e.direction == "hole" else e.direction
    return _EXIT_WORDS[e.kind]


def _sprite_words(profile) -> tuple[frozenset[str], frozenset[str]]:
    """The words of the game's sprites (``field.OBJECT_GFX``): (people and Pokémon, things). "sign"
    is left out of the things: a goal about a sign is answered by the tile's own word."""
    try:
        table = _field_tables(profile).OBJECT_GFX
    except (ValueError, AttributeError):
        return frozenset(), frozenset()
    people = frozenset(w.casefold() for _, w, c in table.values() if c != "thing")
    things = frozenset(w.casefold() for _, w, c in table.values() if c == "thing") - {"sign"}
    return people, things


_WORDS: dict[str | None, tuple[frozenset[str], frozenset[str]]] = {}


def _has_word(text: str, word: str) -> bool:
    return re.search(rf"(?<![^\W\d_]){re.escape(word)}(?![^\W\d_])", text) is not None


_COMMON_PLACE_WORDS = frozenset({
    "pokémon", "pokemon", "city", "town", "island", "route", "house", "center", "centre", "mart", "gym", "road",
    "cave", "tower", "lab", "gate", "entrance", "room", "floor", "corridor", "your", "the", "north", "south",
    "east", "west", "part", "hall", "building", "forest", "tunnel", "zone", "path", "lake", "bridge", "club",
})
"""Words of an area's name that name no one area when a goal holds them alone ("Go back to the Pokémon
Center", "head down the road"): ``Spotter._partly_named`` matches an area by one of its words only when the
word is not one of these."""


_SIDE_NAMES = frozenset({"north", "south", "east", "west", "center", "centre"})
"""Last parts of a label ("Safari Zone - East") that do not name the place alone: a goal's "east gate" or
"Pokémon Center" is not that place (WP8.57: "Return to Mansion B1F and reopen the east gate from (24,30)"
read "In Safari Zone - East, (24,30) is a tile you have seen.", LUNA T20385)."""


def _fold(text: str) -> str:
    """Casefolded, with é and the like as their plain letter and curly quotes as straight ones."""
    plain = unicodedata.normalize("NFKD", text.replace("’", "'").replace("‘", "'"))
    return "".join(c for c in plain if not unicodedata.combining(c)).casefold()


def _fold_words(text: str) -> list[str]:
    """The words of ``text`` (``_fold``): letters, digits and apostrophes ("b1f", "oak's")."""
    return re.findall(r"[a-z0-9']+", _fold(text))


def _times(n: int) -> str:
    return {1: "once", 2: "twice"}.get(n, f"{n} times")


def _state(p: Person) -> str:
    """``talked to twice``, ``not checked yet``, ``a trainer already beaten``, ``a trainer not beaten
    yet`` (battled, WP7.44; one not battled yet is not called a trainer)."""
    if p.beaten:
        return "a trainer already beaten"
    if p.trainer and p.name:
        return "a trainer not beaten yet"
    thing = p.category == "thing"
    if not p.talked:
        return "not checked yet" if thing else "not talked to yet"
    done = "checked" if thing else "talked to"
    return f"{done} {_times(p.talks)}" if p.talks >= 1 else done


def _said(p: Person) -> str:
    """``, said "See those ledges along the road?"`` when the memory holds the start of what a person
    (or thing) talked to showed (``Person.quote``, cut near 45 characters), else nothing."""
    if not p.quote or not p.talked:
        return ""
    return f', {"showed" if p.category == "thing" else "said"} "{p.quote}"'


def _speaker(p: Person | None) -> str:
    """`` "BLUE"`` (a speaker's label), `` (LEADER BROCK)`` (a trainer's name, WP7.44), or nothing."""
    if p is None:
        return ""
    name = f" ({p.name})" if p.name else ""
    return name + (f' "{p.speaker}"' if p.speaker else "")


def _plural(word: str) -> str:
    """The plural of a thing's word (``item ball`` -> ``item balls``); things only."""
    head, _, last = word.rpartition(" ")
    if last.endswith("y") and last[-2:-1] not in ("a", "e", "i", "o", "u", ""):
        last = last[:-1] + "ies"
    elif last.endswith(("s", "x", "ch", "sh")):
        last += "es"
    else:
        last += "s"
    return f"{head} {last}" if head else last


def _looked(reads, said: bool = True) -> str:
    """``you have looked at it 15 times, it said "It's crammed full of POKéMON books."``."""
    text = f"you have looked at it {_times(reads.reads)}"
    if said and reads.quote:
        text += f', it said "{reads.quote}"'
    return text


@dataclass
class _Spot:
    """What one coordinate of a goal is, in one place."""
    tile: tuple[int, int]
    desc: str
    """The words after "(x,y) is "."""
    feature: bool = False
    """Something the screen or the memory names (a person, thing, exit, sign, tile to look at)."""
    inside: bool = True
    group: tuple | None = None
    """Coordinates side by side with the same group share a clause: ("thing", word, state) or
    ("ground", desc)."""


def _coords_words(tiles: list[tuple[int, int]]) -> str:
    names = [f"({x},{y})" for x, y in tiles]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" and {names[-1]}"


def _clauses(spots: list[_Spot]) -> str:
    """The clauses for ``spots`` joined with "; ", side-by-side spots of one group sharing one."""
    out: list[str] = []
    i = 0
    while i < len(spots):
        s = spots[i]
        j = i + 1
        while s.group is not None and j < len(spots) and spots[j].group == s.group:
            j += 1
        run = spots[i:j]
        if len(run) == 1:
            out.append(f"({s.tile[0]},{s.tile[1]}) is {s.desc}")
        elif s.group[0] == "thing":
            _, word, state = s.group
            each = "each " if state.startswith(("checked", "talked")) else ""
            out.append(f"{_coords_words([r.tile for r in run])} are {_plural(word)}, {each}{state}")
        else:
            out.append(f"{_coords_words([r.tile for r in run])} are {s.group[1]}")
        i = j
    return "; ".join(out)


class Spotter:
    """Answers ``spot_text`` for one settled reading: map ``key``, its tile map ``tm`` and the
    exploration memory ``explorer`` as of that reading (see the module docstring)."""

    def __init__(self, explorer: Explorer, key: str, tm: TileMap, profile=None, ways=None):
        self.ex = explorer
        self.key = key
        self.tm = tm
        self.ways = ways
        """The planner's walks from the player's tile on this map (``pathfind.Distances``, as the
        explored text's marks use them), or None: then nothing is said of the way (WP8.20)."""
        self.m = explorer.maps.get(key)
        self.notes = explorer.map_notes(key)
        self.short = _shortener(self.m.name if self.m is not None else "")
        self.place = self.m.name if self.m is not None else None
        short = self.short(self.place) if self.place else None
        if short and short != self.place and len(short.split()) >= 2:
            self.place = short      # "Professor Oak's Lab", but "Viridian City - House", not "House"
        names = {n.casefold() for o in explorer.maps.values() for n in (o.name, o.name.split(" - ")[-1])}
        self.place_names = sorted(names, key=lambda n: (-len(n), n))
        code = getattr(profile, "game_code", None)
        if code not in _WORDS:
            _WORDS[code] = _sprite_words(profile) if profile is not None else (frozenset(), frozenset())
        self.people_words, self.thing_words = _WORDS[code]
        self.things = {(t.x, t.y): t for t in tm.things if ANOTHER_LEVEL not in t.word}
        self._blockers: dict = {}
        """By tile: ``pathfind._people_in_way`` over the ways' terrain (WP7.67), asked once per reading."""
        self._coords: list = []
        """The coordinates of the goal being described (``text``)."""

    # --- the parts -----------------------------------------------------------------------

    def _words(self, text: str) -> str:
        """The goal's text in lower case without the names of places the memory holds ("Professor
        Oak's Lab" names no professor), for the word rules below."""
        low = text.casefold()
        for name in self.place_names:
            low = low.replace(name, " ")
        return low

    def _named(self, low: str) -> str | None:
        """"person" or "thing" when the goal's words name one (a sprite's word, or talk, ask...)."""
        if _SOMEONE.search(low) or any(_has_word(low, w) for w in self.people_words):
            return "person"
        if any(_has_word(low, w) for w in self.thing_words):
            return "thing"
        return None

    def _who(self, t) -> tuple[str, tuple | None]:
        """(``the spiky-haired boy "BLUE", talked to 3 times``, its group) for a person or thing on
        screen."""
        p = self.m.people.get(t.local_id) if t.local_id >= 0 else None
        text = f"the {t.word}{_speaker(p)}"
        if p is None:
            return text, None
        state = _state(p)
        group = ("thing", t.word, state) if p.category == "thing" and not p.speaker and not p.beaten else None
        return f"{text}, {state}", group

    def _exit_words(self, tile, kind: str) -> str:
        """``a door to Professor Oak's Lab, used 3 times``, ``an exit mat, not used yet``."""
        found = self.notes.exits.get(tile)
        if not found or not found[0]:
            return kind
        return f"{kind} {found[0]}" if found[0].startswith("to ") else f"{kind}, {found[0]}"

    def _sign_words(self, tile, on_screen: bool = True) -> str:
        said = self.notes.signs.get(tile)
        if on_screen:
            walk, look = self.tm.signs.get(tile, (frozenset(), frozenset()))
            if not walk | look:
                return "a sign of the next place" if tile in self.tm.beyond else "a sign with nothing to read"
        if said and said != "not read yet":
            return f"a sign that says {said}"
        return "a sign, not read yet"

    def _left(self, tile) -> str | None:
        """The person or thing the memory last saw on ``tile`` and the game has since removed."""
        for p in sorted(self.m.people.values(), key=lambda p: (p.word, p.x)):
            if (p.x, p.y) == tile and p.gone:
                return f"the {p.word} you saw there " + ("is gone" if p.category == "thing" else "has left")
        return None

    def _last_seen(self, tile) -> str | None:
        """``you last saw the boy there, talked to once, said "See those ledges..."`` for someone the
        memory last saw on ``tile``: what the memory holds of them, since the screen shows nothing."""
        found = sorted((p for p in self.m.people.values() if (p.x, p.y) == tile and not p.gone),
                       key=lambda p: p.word)
        if not found:
            return None
        p = found[0]
        return f"you last saw the {p.word}{_speaker(p)} there, {_state(p)}{_said(p)}"

    def _whereabouts(self, low: str, tile) -> str | None:
        """Where the person or thing the goal names (the longest sprite word in it that someone of this
        place has) is now: on screen ("the worker is at (2,9)"), last seen off screen ("you last saw
        the woman at (4,9)"), or removed by the game ("the spiky-haired boy has left this place").
        The word is the longest sprite word the goal has ("spiky-haired boy" before "boy"); a position is
        given only within ``NEAR`` steps of ``tile``. None when no one of this place has that word, when
        several do and none or several are on screen, or when the one there is farther."""
        seen = [(t.word, (t.x, t.y)) for t in self.things.values() if self.tm.at(t.x, t.y) in (PERSON, THING)]
        kept = list(self.m.people.values())
        words = {w.casefold(): w for w in [w for w, _ in seen] + [p.word for p in kept]}
        named = sorted(set(words) | self.people_words | self.thing_words, key=lambda w: (-len(w), w))
        word = words.get(next((w for w in named if _has_word(low, w)), ""))   # "spiky-haired boy", not "boy"
        if word is None:
            return None

        def near(t) -> bool:
            return abs(t[0] - tile[0]) + abs(t[1] - tile[1]) <= NEAR

        here = [t for w, t in seen if w == word]
        if tile in here:
            return None
        if len(here) == 1:
            return f"the {word} is at ({here[0][0]},{here[0][1]})" if near(here[0]) else None
        if here:
            return None
        known = [p for p in kept if p.word == word]
        if known and all(p.gone for p in known):
            return f"the {word} " + ("is gone" if known[0].category == "thing" else "has left this place")
        away = [p for p in known if not p.gone and (p.x, p.y) != tile and not self.tm.in_view(p.x, p.y)]
        if len(away) == 1 and len([p for p in known if not p.gone]) == 1 and near((away[0].x, away[0].y)):
            return f"you last saw the {word} at ({away[0].x},{away[0].y})"
        return None

    def _on_screen(self, low: str, tile, cell: str) -> _Spot:
        if cell in (PERSON, THING) and tile != self.tm.player:
            t = self.things.get(tile)
            if t is not None:
                desc, group = self._who(t)
                return _Spot(tile, desc, True, group=group)
            return _Spot(tile, "someone" if cell == PERSON else "an object", True)
        if cell == PRESS_WARP:
            return _Spot(tile, self._exit_words(tile, "side stairs" if tile in self.tm.stairs else "an exit mat"), True)
        if cell in (DOOR, STEP_WARP):
            return _Spot(tile, self._exit_words(tile, _EXIT_KIND[cell]), True)
        if cell == SIGN:
            return _Spot(tile, self._sign_words(tile), True)
        if cell == BLOCKED and tile in self.tm.looks:
            desc = f"blocked; it can be looked at with A ({LOOK} on the map)"
            reads = self.m.looks.get(tile)
            return _Spot(tile, f"{desc}; {_looked(reads)}" if reads is not None else desc, True)
        named = self._named(low)
        if tile == self.tm.player:
            desc = "where you are standing"
        elif cell in LEDGE.values():
            desc = "a ledge"
        elif tile in self.tm.switches and cell in (OPEN, GRASS):
            # the text map's words for it (WP7.65, WP7.74), not the ground under it (WP7.76: Luna's T39793 note read
            # "(20,16) is open ground with nothing on it" beside "Floor switches on the screen: (20,16) not pressed.")
            on = self.tm.pressed.get(tile)
            desc = "a floor switch"
            if named:
                desc += " with nobody on it" if named == "person" else " with nothing on it"
            desc += "" if on is None else ", pressed now" if on else ", not pressed now"
        elif cell == OPEN and tile in self.tm.ice:         # WP7.78
            e = self.m.exits.get(tile)
            if e is not None and e.direction in FALLS:
                return _Spot(tile, self._exit_words(tile, self.tm.ice[tile]), True)
            desc = self.tm.ice[tile]
        elif cell == OPEN and tile in self.tm.swims:       # item 120
            desc = SWIM
            if named:
                desc += " with nobody on it" if named == "person" else " with nothing on it"
        else:
            desc = _GROUND.get(cell) or _PLAIN.get(cell, _PLAIN[BLOCKED])
            if cell in _GROUND and named:
                desc += " with nobody on it" if named == "person" else " with nothing on it"
        extra = (self._whereabouts(low, tile) if named else None) or self._left(tile)
        if extra:
            return _Spot(tile, f"{desc}; {extra}")
        return _Spot(tile, desc, group=("ground", desc) if desc in _GROUPED_GROUND else None)

    def _off_screen(self, low: str, tile, dark: bool = False) -> _Spot:
        """What the memory holds at ``tile`` of the current place, which the screen does not show: off the
        screen, or (``dark``) on it but hidden by the dark of a cave (WP7.67: the dark tile had been read as
        the text map's cell and called "blocked (# on the map)", of ground the player stood on 14 turns
        before; LUNA T12497 in Rock Tunnel B1F)."""
        m = self.m
        where = "too dark to see now" if dark else "off screen"
        if tile not in m.seen:
            desc = f"{where}; it has not been seen yet" if dark else "off screen and has not been on screen yet"
        else:
            e = m.exits.get(tile)
            said = self.notes.signs.get(tile)
            seen = self._last_seen(tile)
            if e is not None and e.kind in _EXIT_WORDS:
                return _Spot(tile, f"{where}; it is {self._exit_words(tile, _exit_kind_word(e))}", True)
            if said is not None:
                return _Spot(tile, f"{where}; it is {self._sign_words(tile, on_screen=False)}", True)
            if seen:
                return _Spot(tile, f"{where}; {seen}", True)
            if tile in m.looks:
                return _Spot(tile, f"{where}; it can be looked at with A, and {_looked(m.looks[tile])}", True)
            if dark:
                desc = f"{where}; " + ("you have walked on it" if tile in m.stood else "you have seen it before")
            else:
                desc = "off screen now"
        extra = (self._whereabouts(low, tile) if self._named(low) else None) or self._left(tile)
        return _Spot(tile, f"{desc}; {extra}" if extra else desc)

    def _here(self, low: str, tile, way: bool = True) -> _Spot:
        """What ``tile`` is in the current place (``way``: with the mark of the planner's way to it)."""
        x, y = tile
        if not self.m.inside(x, y):
            return _Spot(tile, f"not in this place, which goes from (0,0) to ({self.m.width - 1},{self.m.height - 1})",
                         inside=False)
        cell = self.tm.at(x, y)
        if cell == DARK:
            spot = self._off_screen(low, tile, dark=True)
        else:
            spot = self._on_screen(low, tile, cell) if cell is not None else self._off_screen(low, tile)
        return self._with_way(spot) if way else spot

    def _floors(self, text: str, coords: list[tuple[int, int]]) -> dict[tuple[int, int], MapMemory]:
        """Each coordinate the text gives another floor of the current building for (module docstring, WP7.95): the
        nearest floor word before it, since the previous coordinate and in the same sentence, as a bare floor ("1F")
        or in that floor's whole label, naming another place of the current place's area; never when the words before it
        name a place of another area ("Silph Co. - 3F")."""
        area, sep, _ = self.m.name.partition(" - ")
        if not sep:
            return {}
        floors = {o.name.partition(" - ")[2].upper(): o for o in self.ex.maps.values()
                  if o.name.partition(" - ")[0] == area and " - " in o.name}
        out: dict[tuple[int, int], MapMemory] = {}
        start = 0
        for hit in _COORDS.finditer(text):
            groups = hit.groups()
            x, y = next((a, b) for a, b in zip(groups[::2], groups[1::2]) if a)
            before = text[start:hit.start()]
            start = hit.end()
            before = re.split(r"[.!?](?:\s|$)", before)[-1]
            words = list(_FLOOR.finditer(before))
            o = floors.get(words[-1].group(0).upper()) if words else None
            named = _named_in(before, self.ex.maps.values()) if o is not None else []
            if any(n.name.partition(" - ")[0] != area for n in named):
                o = None
            if o is not None and o.key != self.key:
                tile = (int(x), int(y))
                if tile in coords and tile not in out:
                    out[tile] = o
        return out

    def _with_way(self, spot: _Spot) -> _Spot:
        """``spot`` with the explored text's mark of the planner's way to it (``explore._way_mark``):
        "no way found from here", or "N steps from here" for a walk at least twice the straight
        distance and 10 steps more; nothing for an ordinary way, the player's own tile, or without
        ``ways``. On Dec 3, 2026 the note under "Check the item ball at (24,6)" said only "off screen;
        you last saw the item ball there, not checked yet" while the explored text of the same prompt
        said "no way found from here", and the 12B sent walk_to (24,6) for about 1,250 turns (WP8.20).
        With no way, a tile in another part of a place of several parts adds that part and how the ways
        used reach it, as the walk_to's answer does (``parts.other_part_words``, WP7.47): "no way found
        from here; it is in the middle part of this place: no way you have used reaches the middle part"."""
        if self.ways is None or spot.tile == self.tm.player:
            return spot
        way = self.ways.way(spot.tile)
        mark = _way_mark(way, abs(spot.tile[0] - self.tm.player[0]) + abs(spot.tile[1] - self.tm.player[1]))
        if mark is None:
            return spot
        if way is None:
            blocker = self._blocker(spot.tile)
            if blocker:          # WP7.67: the one thing in the way, as the walk_to's answer names it
                mark = f"{mark}: {blocker}"
            else:                # WP7.47: in another part of the place, as the walk_to's answer says it
                part = other_part_words(self.ex, self.key, spot.tile, self.tm.player)
                if part:
                    mark = f"{mark}; it is {part}"
        return _Spot(spot.tile, f"{spot.desc}; {mark}", spot.feature, spot.inside)

    def _blocker(self, tile) -> str | None:
        """"the small tree at (19,24) is in the way; you checked it, and it showed "..."" when one person or
        thing the memory knows stands where, gone, it alone would open a way to ``tile`` (``pathfind._people_in_way``,
        ``why_no_way``'s first test, over the ways' own terrain; nothing is read), else None (WP7.67: the goal note had said only "no way found
        from here; it is in the west part of this place" of ground past Vermilion City's Cut tree)."""
        terrain = getattr(self.ways, "terrain", None)
        if terrain is None:
            return None
        from harness.gen3.pathfind import _people_in_way
        if tile not in self._blockers:
            try:
                self._blockers[tile] = _people_in_way(terrain, self.ways.start, self.ways.elevation, tile)
            except Exception:        # a made-up terrain (tests)
                self._blockers[tile] = None
        why = self._blockers[tile]
        if why is not None and why.reason == "boulder":       # WP7.73: in the way, and no push clears it
            from harness.gen3.actions import boulder_words
            return boulder_words(why.blockers or (why.near,))
        if why is None or why.near is None or why.on_target or len(why.blockers) > 1:
            return None
        found = sorted((p for p in self.m.people.values() if (p.x, p.y) == why.near and not p.gone),
                       key=lambda p: p.word)
        if not found:
            return None
        out = f"the {found[0].word} at ({why.near[0]},{why.near[1]}) is in the way"
        if why.near in self._coords:
            return out          # the goal's own coordinate: described already, with what it showed
        checked = self.ex.checked_words(self.key, why.near)
        return f"{out}; {checked}" if checked else out

    # --- another place -----------------------------------------------------------------------

    def _remote(self, o: MapMemory, tile) -> _Spot:
        """What the memory holds at ``tile`` of another place ``o`` (never on screen)."""
        x, y = tile
        if not o.inside(x, y):
            return _Spot(tile, "outside it", inside=False)
        e = o.exits.get(tile)
        if e is not None and e.kind != K_EDGE and e.kind in _EXIT_WORDS:
            notes = self.ex.map_notes(o.key)
            kind = _exit_kind_word(e)
            words = (notes.exits.get(tile) or ("", ""))[0]
            dest_key = e.leads_key if e.used and e.leads_to else e.came_key
            if dest_key == self.key:            # the door the player came through (or will)
                lead = "lead" if e.kind in ("stairs", "entrance") else "leads"
                if e.direction in FALLS:            # WP7.78
                    lead = "dropped you"
                words = f"that {lead} here" + (f", used {_times(e.uses)}" if e.uses else "")
                return _Spot(tile, f"{kind} {words}", True)
            if words:
                kind = f"{kind} {words}" if words.startswith("to ") else f"{kind}, {words}"
            return _Spot(tile, kind, True)
        if tile in o.signs or tile in o.sign_tiles:
            said = self.ex.map_notes(o.key).signs.get(tile)
            return _Spot(tile, f"a sign that says {said}" if said and said != "not read yet" else "a sign, not read yet",
                         True)
        here = sorted((p for p in o.people.values() if (p.x, p.y) == tile), key=lambda p: (p.gone, p.word))
        if here and not here[0].gone:
            p = here[0]
            if p.category == "thing":
                group = ("thing", p.word, _state(p)) if not p.speaker and not p.beaten and not _said(p) else None
                return _Spot(tile, f"the {p.word}{_speaker(p)}, {_state(p)}{_said(p)}", True, group=group)
            return _Spot(tile, f"where you last saw the {p.word}{_speaker(p)}, {_state(p)}{_said(p)}", True)
        if tile in o.looks:
            return _Spot(tile, f"a tile that can be looked at with A; {_looked(o.looks[tile])}", True)
        if here:
            p = here[0]
            return _Spot(tile, f"where you saw the {p.word}, " + ("which is gone" if p.category == "thing" else "who has left"))
        if tile in o.switches:      # item 140: seen from outside, the switch of the goal was "ground you have walked on"
            opened = o.switches[tile].opened
            return _Spot(tile, "a floor switch" + (f"; when it was pressed, {tiles_words(opened)} opened" if opened else ""),
                         True)
        if tile in o.stood:
            return _Spot(tile, "ground you have walked on", group=("ground", "ground you have walked on"))
        if tile in o.seen:
            return _Spot(tile, "a tile you have seen", group=("ground", "tiles you have seen"))
        return _Spot(tile, "a tile you have not seen yet", group=("ground", "tiles you have not seen yet"))

    def _leads_to(self, tile, key: str) -> bool:
        """``tile`` of the current place is an exit to (or from) map ``key``: the other end of the
        same stairs or door, which the sentence about that place already names."""
        e = self.m.exits.get(tile)
        return e is not None and e.kind != K_EDGE and key in (e.leads_key, e.came_key)

    def _named_place(self, text: str, written: str | None = None) -> MapMemory | None:
        """The place the goal's text names (its longest name the memory holds, the whole label or its
        last part; possibly the current place), or None: none named, or a name several places have.
        Failing a whole name, a part of one (``_partly_named``, WP8.57)."""
        low = text.casefold()
        best: tuple[int, list[MapMemory]] | None = None
        for o in self.ex.maps.values():
            for name in {o.name.casefold(), o.name.split(" - ")[-1].casefold()}:
                if len(name) < 4 or not _has_word(low, name):
                    continue
                if name != o.name.casefold() and set(_fold_words(name)) <= _SIDE_NAMES:
                    continue    # "east gate" is not Safari Zone - East, "Pokémon Center" not Safari Zone - Center (WP8.57)
                if best is None or len(name) > best[0]:
                    best = (len(name), [o])
                elif len(name) == best[0] and o not in best[1]:
                    best[1].append(o)
        if best is None:
            return self._partly_named(text, written)
        if len(best[1]) != 1:
            return None
        return best[1][0]

    def _partly_named(self, text: str, written: str | None = None) -> MapMemory | None:
        """The place a goal names by part of its label (WP8.57), or None. The text names an area (the label
        before " - ": "Victory Road", "Pokémon Mansion") by the whole area or by a word of it that no other
        area the memory holds has and that is no common word ("Mansion B1F", "Viridian Gym"); of that area's
        places, those whose own part ("B1F", "Gym") has the most words in the text; of several, the one the
        goal was written in, else the current place, else the area itself ("Cerulean City"). In the GPT-6 Luna
        game of Dec 10, 2026 "Return to Mansion B1F ... (24,30)" read "In Safari Zone - East, (24,30) is a
        tile you have seen.", and "Inspect the Victory Road boulder at (15,3)", written and read in Victory
        Road - 1F, read Silph Co. 3F's picture at (15,3)."""
        words = set(_fold_words(text))
        if not words:
            return None
        low = _fold(text)
        areas: dict[str, list[MapMemory]] = {}
        for o in self.ex.maps.values():
            areas.setdefault(o.name.split(" - ")[0], []).append(o)
        owners: dict[str, set[str]] = {}
        for area in areas:
            for w in set(_fold_words(area)):
                owners.setdefault(w, set()).add(area)
        named = [area for area in areas
                 if (len(area) >= 4 and _has_word(low, _fold(area)))
                 or any(len(w) >= 4 and w not in _COMMON_PLACE_WORDS and w in words and owners.get(w) == {area}
                        for w in _fold_words(area))]
        if len(named) != 1:
            return None
        area = named[0]
        places = areas[area]

        def score(o: MapMemory) -> int:
            if " - " not in o.name:
                return 0
            return sum(1 for w in set(_fold_words(o.name.split(" - ", 1)[1])) if w in words)

        top = max(score(o) for o in places)
        places = [o for o in places if score(o) == top]
        if len(places) == 1:
            return places[0]
        for name in (written, self.m.name if self.m is not None else None, area):
            hit = [o for o in places if name is not None and o.name == name]
            if len(hit) == 1:
                return hit[0]
        return None

    def _goal_place(self, text: str, coords: list[tuple[int, int]], here: list[_Spot],
                    about: str | None, written: str | None = None,
                    stamped: str | None = None) -> tuple[MapMemory | None, bool]:
        """The other place the goal is about (module docstring, "The goal's place"), or None for the
        current place; and whether the current place is the goal's for sure (its tag or its words name
        it), so that the written place is not to be named instead. ``stamped``: the place the goal was
        written in, also when that is the current place (``written`` is then None); with it, a place
        neither the tag, the words nor the stamp name is never guessed (WP8.57)."""
        def holds(o: MapMemory) -> bool:
            return any(o.inside(*t) and (_holds(o, t) or t in o.looks) for t in coords)

        def fits(o: MapMemory | None) -> bool:
            return o is not None and o.key != self.key and (
                holds(o) or (not any(s.inside for s in here) and any(o.inside(*t) for t in coords)))

        def plain(o: MapMemory | None) -> bool:
            # another place the goal surely means, whose ground holds every coordinate, while the current place
            # holds nothing at them (WP7.67)
            return (o is not None and o.key != self.key and all(o.inside(*t) for t in coords)
                    and not any(s.feature for s in here) and not never_there(o))

        def never_there(o: MapMemory) -> bool:
            # none of the tiles was ever seen there and all of them were seen here: the numbers are this place's, and the
            # other place is only mentioned (item 111: "Leaving for Route 23 resets moved boulders; the switch at (20,16)
            # ...", a note on Victory Road - 1F, read "In Route 23, (20,16) ... tiles you have not seen yet", LUNA T52983 on)
            seen = lambda m, t: t in m.seen or t in m.stood  # noqa: E731
            return not any(seen(o, t) for t in coords) and all(seen(self.m, t) for t in coords)

        tied = tied_place(text, self.ex.maps.values())
        if tied is not None and any(tied.inside(*t) for t in coords):      # "at (20,16) on Victory Road - 1F" (item 109)
            return (None, True) if tied.key == self.key else (tied, False)
        floor = floor_named(text, self.ex.maps.values(), self.m.name)      # "the 2F floor switch at (2,19)" (item 131)
        if floor is not None:
            return (None, True) if floor.key == self.key else (floor, False)
        named = _named_in(text, self.ex.maps.values())
        before = _named_before(text, named) if len(named) > 1 else None
        if before is not None and before.name == about and before.key != self.key:
            # "from Route 22 ... through Route 23 to Victory Road - 3F, then press the switch at (7,7)", on Route 23
            return before, False                                        # (item 122)
        tagged = None
        if about:
            if about == self.m.name:
                return None, True
            tagged = next((o for o in self.ex.maps.values() if o.name == about), None)
            if fits(tagged):
                return tagged, False
        elif stamped == self.m.name and here and all(s.feature for s in here):
            # a place note ("The mat at (6,12) leads to Pallet Town"): written here, about what is here (WP8.59)
            return None, True
        o = self._named_place(text, stamped)
        if o is not None and o.key == self.key:
            return None, True   # "Talk to the gentleman at (12,5) in Viridian City", in Viridian City
        if fits(o):
            return o, False
        # The goal's words or its tag name another place, and its coordinates are plain ground there: the note is
        # about that place, not the current one's tile of the same numbers (WP7.67: "Go to (40,27) in Rock Tunnel -
        # 1F [in Rock Tunnel - 1F]" read "Here in Rock Tunnel - B1F, (40,27) is off screen now; no way found ...",
        # LUNA T12620). Both must agree when both name a place.
        if plain(o) and (tagged is None or tagged.key == o.key):
            return o, False
        if o is None and plain(tagged):
            return tagged, False
        if written:
            o = next((o for o in self.ex.maps.values() if o.name == written), None)
            if o is not None and o.key != self.key and holds(o):
                return o, False
        if any(s.feature for s in here) or stamped is not None:
            # A goal with a stamp is read where it was written: another place that only happens to hold something
            # at the same numbers is not the goal's (WP8.57: "Inspect the Victory Road boulder at (15,3)", written
            # in Victory Road - 1F, had read Silph Co. 3F's picture at (15,3); LUNA T23357).
            return None, False
        hits = [o for o in self.ex.maps.values() if o.key != self.key and holds(o)]
        return (hits[0] if len(hits) == 1 else None), False

    # --- the sentence ----------------------------------------------------------------------

    def text(self, text: str, about: str | None = None, written: str | None = None) -> str | None:
        """The sentence for a goal's text, or None (no coordinates; the place not in memory).
        ``about``: the location label the goal was stamped with, if known; ``written``: the location
        label of the turn it was written in (``GoalStamp.place``), if known."""
        coords = coords_in(text)
        if not coords or self.m is None:
            return None
        written = place_label(written) if isinstance(written, str) and written.strip() else None
        stamped = written
        if written == self.m.name:
            written = None
        shown, more = coords[:MAX_COORDS], len(coords) - MAX_COORDS
        self._coords = shown
        low = self._words(text)
        here = [self._here(low, t) for t in shown]
        other, sure = self._goal_place(text, shown, here, about, written, stamped)
        if other is not None:
            sentences = [f"In {self.short(other.name)}, {_clauses([self._remote(other, t) for t in shown])}."]
            notable = [s for s in here if s.inside and (s.feature or s.tile == self.tm.player)
                       and (s.tile == self.tm.player or not self._leads_to(s.tile, other.key))]
            if notable:
                sentences.append(f"Here in {self.place}, {_clauses(notable)}.")
            else:
                sentences.append(f"You are in {self.place} now.")
        elif written is not None and not sure:
            sentences = self._written_elsewhere(shown, here, written)
        else:
            sentences = self._other_floors(text, shown, here, low, stamped)
        if more > 0:
            sentences.append(f"{more} more {'coordinate is' if more == 1 else 'coordinates are'} not described.")
        return " ".join(sentences)

    def _other_floors(self, text: str, shown: list[tuple[int, int]], here: list[_Spot], low: str,
                      stamped: str | None) -> list[str]:
        """``_current``, with each coordinate the text gives another floor of this building for read there when that
        floor's memory holds something at it, else without the way mark when it was never on screen here (WP7.95)."""
        floors = self._floors(text, shown)
        away: dict[str, list[tuple[int, int]]] = {}
        kept: list[_Spot] = []
        for spot in here:
            o = floors.get(spot.tile)
            if o is not None and o.inside(*spot.tile) and (_holds(o, spot.tile) or spot.tile in o.looks):
                away.setdefault(o.key, []).append(spot.tile)
                continue
            if o is not None and spot.inside and spot.tile not in self.m.seen:
                spot = self._here(low, spot.tile, way=False)
            kept.append(spot)
        sentences = self._current(kept, guess=stamped is None, named=text) if kept else []
        for key, tiles in away.items():
            o = self.ex.maps[key]
            sentences.append(f"In {self.short(o.name)}, {_clauses([self._remote(o, t) for t in tiles])}.")
        if not kept:
            sentences.append(f"You are in {self.place} now.")
        return sentences

    def _written_elsewhere(self, shown: list[tuple[int, int]], here: list[_Spot], written: str) -> list[str]:
        """The sentences for a goal written in another place (``written``) that neither its tag, its words
        nor the memory tie to a place: the coordinates were written there, and the current place is
        described only where it holds something (a feature, or the player's own tile)."""
        name = self.short(written)
        short = name if name != written and len(name.split()) >= 2 else written
        verb = "was" if len(shown) == 1 else "were"
        notable = [s for s in here if s.inside and (s.feature or s.tile == self.tm.player)]
        first = f"{_coords_words(shown)} {verb} written while you were in {short}"
        if notable:
            return [f"{first}.", f"Here in {self.place}, {_clauses(notable)}."]
        return [f"{first}; you are in {self.place} now."]

    def _current(self, here: list[_Spot], guess: bool = True, named: str | None = None) -> list[str]:
        """The sentences for the current place: runs of coordinates inside it as one sentence (the
        first opened with "Here in <place>, "), each one outside as its own, each followed by what
        the memory holds at its plain tiles in another place, only when ``guess`` (a goal with no
        stamp: WP8.57, since another place's tile of the same numbers is not the goal's; under a goal
        written and read in Viridian City - Gym, "In Route 24, (5,21) is where you last saw CAMPER SHANE",
        LUNA T21594)."""
        sentences: list[str] = []
        lead = True
        i = 0
        while i < len(here):
            if not here[i].inside:
                run = [here[i]]
                sentences.append(f"{_clauses(run)}.")
                i += 1
            else:
                j = i
                while j < len(here) and here[j].inside:
                    j += 1
                run = here[i:j]
                sentences.append(f"{'Here in ' + self.place + ', ' if lead else ''}{_clauses(run)}.")
                lead = False
                i = j
            for s in run:
                if s.feature:
                    continue
                if guess or (s.inside and s.tile not in self.m.seen):
                    # item 139: a tile never seen here, though the note was written here, when another place has a way
                    # that leads here at it ("the exit at (11,20) leads back to Route 23", a note on Route 23)
                    other = self.ex.where_else(self.key, s.tile, limit=1, named=named if guess else None)
                    if other:
                        sentences.append(other)
        return sentences


def spot_text(text: str, spotter: Spotter | None, about: str | None = None,
              written: str | None = None) -> str | None:
    """``spotter.text(text, about, written)``, or None without a spotter (no tile map was read)."""
    if spotter is None or not isinstance(text, str):
        return None
    return spotter.text(text, about, written)


MAX_BOULDERS = 5
"""Boulders ``boulders_note`` names at most, nearest first."""


def boulders_note(m, at: tuple[int, int], entries) -> str | None:
    """``You last saw the boulders of this place on (12,20) and (17,17); what an entry above says of one may be from
    before it moved``: for map memory ``m``, when an entry ((text, place written in)) that names this place, or was
    written here, speaks of a boulder and gives a tile where none was last seen. None otherwise. WP7.80 (item 77): on
    Victory Road 1F (Luna T48711) three entries of three dates gave one boulder three tiles, with nothing beside them."""
    if m is None:
        return None
    tiles = sorted({(p.x, p.y) for p in m.people.values() if p.word == BOULDER_WORD and not p.gone},
                   key=lambda t: (abs(t[0] - at[0]) + abs(t[1] - at[1]), t[1], t[0]))
    here = _fold(m.name)
    named = re.compile(rf"(?<!\w){re.escape(here)}(?!\w)")        # "Route 1" is not "Route 10"

    def speaks(text: str, place: str | None) -> bool:
        text = _fold(text)
        return (_has_word(text, BOULDER_WORD) and bool(set(coords_in(text)) - set(tiles))
                and (_fold(place or "").split(" (")[0] == here or named.search(text) is not None))
    if not tiles or not any(speaks(*e) for e in entries):
        return None
    shown = [f"({x},{y})" for x, y in tiles[:MAX_BOULDERS]]
    if len(tiles) > MAX_BOULDERS:
        shown.append(f"{len(tiles) - MAX_BOULDERS} more")
    many = len(tiles) > 1
    return (f"You last saw the boulder{'s' if many else ''} of this place on {_and(shown)}; what an entry above says of "
            f"{'one' if many else 'it'} may be from before it moved.")
