"""What is, right now, at the coordinates a goal names (WP7.26): ``Gen3Adapter.spot_of``.

Models keep goals whose coordinates belong to another place or to someone who has left: Qwen3.5 9B
wrote "Talk to the spiky-haired boy at (10,5)" in Oak's lab, kept it 140 turns, and after leaving
pressed A at (10,5) in Pallet Town (open ground) for 50 turns; earlier it carried "Check the sign at
(11,1)" from its house into the lab for 47 turns. The goal's tag ("[written turn 59, while in ...
Oak's Lab]") was shown and ignored. The core shows the sentence this module builds on a line under
the goal (``goal_check``), on every prompt, so the model reads what its coordinates hold where it is.

``spot_text(text, spotter)`` gives one sentence per coordinate (the first ``MAX_COORDS`` the text
names, parsed by ``explore.coords_in``: "(10,5)", "(10, 5)", "[10,5]", "10,5", "x=10 y=5"), facts
only, never advice and never whether the goal is right:

- On screen (the tile map of the last settled reading): the tile in the text map's words. A person
  or thing with its word, the speaker's label the game printed and whether it was talked to (or
  checked) and how often; a door, stairs or exit mat with where it leads as the memory knows it;
  a sign with its text or "not read yet"; a tile that can be looked at; the player's own tile ("where
  you are standing"); open ground, tall grass, water, a ledge, a counter, blocked.
- In the place but off screen: what the memory holds there (an exit, a sign, the person last seen
  there), else "off screen now", or "off screen and has not been on screen yet" for a tile never seen.
- Outside the place: the ``walk_to`` refusal's words, "(16,13) is not in this place, which goes from
  (0,0) to (12,13)."

When the goal's words name a person or thing (a word of the game's sprites, with the names of places
taken out first, or talk, ask, fight...) and the tile holds none: ground gets "with nobody on it" (or
"with nothing on it"), and the one this place holds with the goal's longest such word is placed: on
screen within ``NEAR`` steps ("the fat man is at (13,18)"), last seen off screen within ``NEAR`` steps
("you last saw the woman at (3,9)"), or removed by the game ("the spiky-haired boy has left this
place": its object flag is set). Otherwise a person or thing the memory last saw on that very tile
and the game has since removed is named ("the item ball you saw there is gone").

When the tile here holds nothing the memory or the screen names (no person, thing, exit, sign or
tile to look at), what the memory holds at the same coordinates in another place is added
(``Explorer.where_else``, the latest place only): "In Professor Oak's Lab, (10,5) is where you last
saw the spiky-haired boy."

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

from harness.gen3.explore import Explorer, _shortener, coords_in
from harness.gen3.tilemap import (ANOTHER_LEVEL, BLOCKED, COUNTER, DOOR, GRASS, LEDGE, LOOK, OPEN, PERSON,
                                  PRESS_WARP, SIGN, STEP_WARP, THING, WATER, TileMap, _field_tables)

MAX_COORDS = 2
"""Coordinates of one goal given a sentence, at most (the first ones written)."""

_SOMEONE = re.compile(r"\b(?:(?:talk|speak|ask|fight|battle|challenge|greet)(?:s|ed)?|apologi[sz]e|person|people|"
                      r"someone|somebody|oak|mom|mother|rival|npc)\b", re.I)
"""Words of a goal that name someone (besides the sprites' words). Not "asking" ("the sign about asking
for help")."""

NEAR = 4
"""Where the person or thing a goal names is now is said only within this many steps (across plus
down) of the goal's tile: farther, it may be another one with the same word."""

_GROUND = {OPEN: "open ground", GRASS: "tall grass"}
_PLAIN = {WATER: "water", COUNTER: "a counter", BLOCKED: f"blocked ({BLOCKED} on the map)"}
_EXIT_KIND = {DOOR: "a door", STEP_WARP: "stairs or an entrance"}
_EXIT_WORDS = {"door": "a door", "entrance": "stairs or an entrance", "mat": "an exit mat", "stairs": "stairs"}
"""The memory's exit kinds (``explore.K_*``, not edges) in the words of ``Explorer.where_else``."""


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


class Spotter:
    """Answers ``spot_text`` for one settled reading: map ``key``, its tile map ``tm`` and the
    exploration memory ``explorer`` as of that reading (see the module docstring)."""

    def __init__(self, explorer: Explorer, key: str, tm: TileMap, profile=None):
        self.ex = explorer
        self.key = key
        self.tm = tm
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

    def _who(self, t) -> str:
        """``the spiky-haired boy "BLUE", talked to 3 times`` for a person or thing on screen."""
        p = self.m.people.get(t.local_id) if t.local_id >= 0 else None
        text = f"the {t.word}"
        if p is not None and p.speaker:
            text += f' "{p.speaker}"'
        if p is None:
            return text
        if p.beaten:
            return text + ", a trainer already beaten"
        thing = t.category == "thing"
        if not p.talked:
            return text + (", not checked yet" if thing else ", not talked to yet")
        done = "checked" if thing else "talked to"
        return text + (f", {done} {p.talks} times" if p.talks >= 2 else f", {done}")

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
        """``you last saw the fat man there`` for someone the memory last saw on ``tile``."""
        found = sorted(p.word for p in self.m.people.values() if (p.x, p.y) == tile and not p.gone)
        return f"you last saw the {found[0]} there" if found else None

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

    def _on_screen(self, low: str, tile, cell: str) -> tuple[str, bool]:
        """(what is on ``tile``, whether it is something the screen or memory names)."""
        if cell in (PERSON, THING) and tile != self.tm.player:
            t = self.things.get(tile)
            if t is not None:
                return self._who(t), True
            return ("someone" if cell == PERSON else "an object"), True
        if cell == PRESS_WARP:
            return self._exit_words(tile, "side stairs" if tile in self.tm.stairs else "an exit mat"), True
        if cell in (DOOR, STEP_WARP):
            return self._exit_words(tile, _EXIT_KIND[cell]), True
        if cell == SIGN:
            return self._sign_words(tile), True
        if cell == BLOCKED and tile in self.tm.looks:
            return f"blocked; it can be looked at with A ({LOOK} on the map)", True
        named = self._named(low)
        if tile == self.tm.player:
            desc = "where you are standing"
        elif cell in LEDGE.values():
            desc = "a ledge"
        else:
            desc = _GROUND.get(cell) or _PLAIN.get(cell, _PLAIN[BLOCKED])
            if cell in _GROUND and named:
                desc += " with nobody on it" if named == "person" else " with nothing on it"
        extra = (self._whereabouts(low, tile) if named else None) or self._left(tile)
        return (f"{desc}; {extra}" if extra else desc), False

    def _off_screen(self, low: str, tile) -> tuple[str, bool]:
        m = self.m
        if tile not in m.seen:
            desc, feature = "off screen and has not been on screen yet", False
        else:
            e = m.exits.get(tile)
            said = self.notes.signs.get(tile)
            seen = self._last_seen(tile)
            if e is not None and e.kind in _EXIT_WORDS:
                return f"off screen; it is {self._exit_words(tile, _EXIT_WORDS[e.kind])}", True
            if said is not None:
                return f"off screen; it is {self._sign_words(tile, on_screen=False)}", True
            if seen:
                return f"off screen; {seen}", True
            desc, feature = "off screen now", False
        extra = (self._whereabouts(low, tile) if self._named(low) else None) or self._left(tile)
        return (f"{desc}; {extra}" if extra else desc), feature

    # --- the sentence ----------------------------------------------------------------------

    def text(self, text: str) -> str | None:
        """The sentence for a goal's text, or None (no coordinates; the place not in memory)."""
        coords = coords_in(text)[:MAX_COORDS]
        if not coords or self.m is None:
            return None
        low = self._words(text)
        sentences: list[str] = []
        here_said = False
        for tile in coords:
            x, y = tile
            if not self.m.inside(x, y):
                sentences.append(f"({x},{y}) is not in this place, which goes from (0,0) to "
                                 f"({self.m.width - 1},{self.m.height - 1}).")
                feature = False
            else:
                cell = self.tm.at(x, y)
                desc, feature = (self._on_screen(low, tile, cell) if cell is not None
                                 else self._off_screen(low, tile))
                lead = f"({x},{y})" if here_said else f"Here in {self.place}, ({x},{y})"
                here_said = True
                sentences.append(f"{lead} is {desc}.")
            if not feature:
                other = self.ex.where_else(self.key, tile, limit=1)
                if other:
                    sentences.append(other)
        return " ".join(sentences)


def spot_text(text: str, spotter: Spotter | None) -> str | None:
    """``spotter.text(text)``, or None without a spotter (no tile map was read)."""
    if spotter is None or not isinstance(text, str):
        return None
    return spotter.text(text)
