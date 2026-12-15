"""The player's own record of an obstacle tried again and again (WP7.90, P4; switches ``obstacle_record`` and
``obstacle_contrast``).

Strong models keep the right goal and repeat a method that keeps failing. Over five long games the hopeless repeats had
one shape: the same deterministic outcome from the same decision point while nothing the game keeps had changed (79% of
Luna's 525 repeated failed walks had the same story, bag and party as the try before; Terra asked for the stairs (36,17)
of Victory Road 2F 62 times, 44 of them from (34,9), the tile it arrived on, and the ask that worked, at T16013, came
right after a boulder it pushed opened the ground). The texts it was shown counted repeats ("The same answer as the
last 55 times"), but never said whether anything had changed, never came before the decision, and on Pokémon Tower 6F
the result line itself asked for the repeat (fixed in WP7.75).

``ObstacleRecord`` keeps one record per obstacle, keyed by what the game did, not by the words of the action:

* **walk**: a ``walk_to`` or ``go_to`` that found no way and pressed nothing; keyed by (map, target, the part of the map
  it was sent from). A walk to the same target on the same map that pressed something ends the record;
* **stop**: a step that started a message by itself (the exploration memory's stops, WP7.13) and, once the player was
  free to walk again, the player stood somewhere else: the game put the player back (Viridian City's old man, Route 23's
  guards, Pokémon Tower 6F's ghost after RUN). Keyed by (map, the message); the trigger tiles, the tiles the player came
  from and the tiles it was put back on are kept. Free again on a trigger tile ends the record (Luna's T16167: the ghost
  unveiled and beaten, the stairs climbed). A white-out or a map change before that counts nothing.

Each try is stamped (``stamp``) with what the game keeps that could change the answer: the story (``evidence.stop_story``:
flags and vars without the quest log's bookkeeping, milestones), the tiles of the map's Strength boulders, the
collision of the map's blocks, the party's moves and the key items and TMs held. A try is *dead* when its stamp is the
stamp of the try before. Nothing chance decides is counted (a walk cut by a random wild battle is no try).

The text (``view``) is given only while the player is free to walk on the obstacle's map, and only for an obstacle tried
at least ``SHOW_TRIES`` times (a walk only from the part it was sent from): right after an act that made a try of it, on
arriving on its map, and on coming to a tile it was tried from. It counts the tries and says, by the stamp, either that
nothing of the listed things changed since the last try, or what did ("a boulder of this place stands at (33,19) now,
not at (33,18)"; "the ground here changed: (33,16..17) are open now"; "your Pokémon know other moves: CUT now"). It never
says what to do, never predicts an answer, and names nothing the player has not seen.

``contrast`` (``obstacle_contrast``, its own measured arm) adds once per visit the openings of the same region the
player itself made, from the progress record (WP8.60): "What has changed such an answer before, in your own record: in
Victory Road - 1F, (12,14..15) opened right after you pushed a boulder onto (20,16) (11 times)." Only the player's own
acts and what the game did right after them.

Read-only; never steps the emulator. ``tools/obstacles_from_log.py`` feeds the same record from a game's turn logs.
Saved in the adapter's sidecar as ``obstacles``."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Sequence

Tile = tuple[int, int]

SHOW_TRIES = 3
"""Tries of one obstacle before the record is shown."""
MAX_OBSTACLES = 60
"""Records kept; the one tried longest ago goes first."""
MAX_SHOWN = 2
"""Obstacles named in one text."""
MAX_TILES = 3
"""Tiles named for where it was tried from or put back to."""
MAX_CONTRAST = 2
"""Openings named by the contrast sentence."""
MESSAGE_CHARS = 60
STAMP_PARTS = ("boulders", "ground", "moves", "keys", "story")
KEY_POCKETS = ("Key Items", "TM Case")
"""The bag pockets whose kinds are stamped."""

NOTHING_WORDS = ("the boulders of this place stand where they stood, the ground here is the same, your Pokémon know "
                 "the same moves, you hold the same key items and TMs, and no flag or var of the game's story changed")
"""What a stamp compares, as the text says it when nothing changed (the parts must all be named: WP7.90 review)."""


def _ago(n: int) -> str:
    return "in your last turn" if n <= 1 else f"{n} turns ago"


def _times(n: int) -> str:
    return "once" if n == 1 else f"{n} times"


def _tile(t: Sequence[int]) -> str:
    return f"({t[0]},{t[1]})"


def _key(t: Sequence[int]) -> str:
    return f"{t[0]},{t[1]}"


def _unkey(s: str) -> Tile:
    x, y = s.split(",")
    return int(x), int(y)


def _or(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " or " + words[-1]


def _and(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def cut(text: str, limit: int = MESSAGE_CHARS) -> str:
    """A message's start, cut at a word near ``limit`` characters (as a sign's text is)."""
    out = ""
    for w in " ".join((text or "").split()).split():
        if out and len(out) + 1 + len(w) > limit:
            return out + "..."
        out = f"{out} {w}" if out else w
    return out


def region(place: str | None) -> str:
    """"Victory Road" of "Victory Road - 2F"."""
    return (place or "").split(" - ")[0]


# -- the stamp ------------------------------------------------------------------------------------------------------

def ground_bits(rows: Sequence[Sequence[int]] | None, blocked: Callable[[int], bool]) -> dict[str, Any] | None:
    """The collision of a map's blocks as a stamp part: ``{"w", "h", "bits"}`` (one bit a tile, row by row, as hex)."""
    if not rows:
        return None
    w, h = len(rows[0]), len(rows)
    n = 0
    for row in rows:
        for b in row:
            n = (n << 1) | (1 if blocked(b) else 0)
    return {"w": w, "h": h, "bits": format(n, "x")}


def _ground_tiles(g: dict[str, Any]) -> set[Tile]:
    w, h, n = int(g["w"]), int(g["h"]), int(g["bits"], 16)
    out = set()
    for i in range(w * h):
        if n >> (w * h - 1 - i) & 1:
            out.add((i % w, i // w))
    return out


def stamp_from_parts(story: str | None, boulders: Iterable[Sequence[int]], ground: Any,
                     moves: Iterable[str], keys: Iterable[str]) -> dict[str, Any]:
    """A try's stamp. ``ground`` is ``ground_bits`` (live) or the sorted labels of tiles the log said opened (a replay
    from logs, ``tools/obstacles_from_log.py``); ``story`` None (a lag frame) compares equal to anything."""
    return {"story": story, "boulders": sorted([int(t[0]), int(t[1])] for t in boulders), "ground": ground,
            "moves": sorted(set(moves)), "keys": sorted(set(keys))}


def _same_part(name: str, a: Any, b: Any) -> bool:
    if name == "story" and (a is None or b is None):
        return True
    if name == "ground" and (a is None or b is None):
        return True
    return a == b


def stamp_changes(old: dict[str, Any] | None, new: dict[str, Any] | None) -> list[str]:
    """What differs between two stamps of one map, in words, in ``STAMP_PARTS`` order; empty when nothing does."""
    if old is None or new is None:
        return []
    out = []
    for name in STAMP_PARTS:
        a, b = old.get(name), new.get(name)
        if _same_part(name, a, b):
            continue
        if name == "boulders":
            now = [tuple(t) for t in b or [] if list(t) not in (a or [])]
            was = [tuple(t) for t in a or [] if list(t) not in (b or [])]
            bits = ([f"at {_and([_tile(t) for t in now[:MAX_TILES]])} now"] if now else []) + \
                   ([f"not at {_and([_tile(t) for t in was[:MAX_TILES]])}"] if was else [])
            out.append("a boulder of this place stands elsewhere: " + ", ".join(bits))
        elif name == "ground":
            out.append(_ground_words(a, b))
        elif name == "moves":
            more, less = [m for m in b if m not in a], [m for m in a if m not in b]
            bits = ([f"{_and(more)} now"] if more else []) + ([f"no longer {_and(less)}"] if less else [])
            out.append("your Pokémon know other moves: " + ", ".join(bits))
        elif name == "keys":
            more, less = [m for m in b if m not in a], [m for m in a if m not in b]
            bits = ([f"{_and(more)} now"] if more else []) + ([f"no longer {_and(less)}"] if less else [])
            out.append("you hold other key items or TMs: " + ", ".join(bits))
        elif name == "story":
            out.append("a flag or var of the game's story changed")
    return out


def _ground_words(a: Any, b: Any) -> str:
    from harness.gen3.progress import tiles_words
    if isinstance(a, dict) and isinstance(b, dict) and (a.get("w"), a.get("h")) == (b.get("w"), b.get("h")):
        was, now = _ground_tiles(a), _ground_tiles(b)
        opened, closed = sorted(was - now), sorted(now - was)
        bits = ([f"{tiles_words(opened)} {'is' if len(opened) == 1 else 'are'} open now"] if opened else []) + \
               ([f"{tiles_words(closed)} {'is' if len(closed) == 1 else 'are'} blocked now"] if closed else [])
        if bits:
            return "the ground here changed: " + ", and ".join(bits)
    if isinstance(b, list) and b and b != a:
        new = [s for s in b if s not in (a or [])]
        if new:
            return "the ground here changed: " + _and(new) + (" is" if len(new) == 1 else " are") + " open now"
    return "the ground here changed"


# -- the record -----------------------------------------------------------------------------------------------------

@dataclass
class Obstacle:
    kind: str                    # "walk" or "stop"
    key: str                     # the map, "1.40"
    place: str                   # its label
    what: str                    # walk: "(36,17)" or a go_to's name; stop: the message's start
    part: str | None = None      # walk: the part it was sent from (None on a place of one part)
    why: str | None = None       # walk: the planner's reason (``closed_off``, ...)
    triggers: list[Tile] = field(default_factory=list)   # stop: the tiles whose step started the message
    tries: int = 0
    dead: int = 0                # tries whose stamp was the stamp of the try before
    streak: int = 1              # the latest tries in a row with one stamp
    first: int = 0
    last: int = 0
    tiles: dict[str, int] = field(default_factory=dict)   # walk: sent from; stop: came from
    back: dict[str, int] = field(default_factory=dict)    # stop: put back on
    stamp: dict[str, Any] | None = None     # at the last try
    before: dict[str, Any] | None = None    # at the try before it

    @property
    def ident(self) -> str:
        return "|".join((self.kind, self.key, self.what, self.part or ""))

    def add(self, act: int, tile: Tile | None, stamp: dict[str, Any] | None, back: Tile | None = None) -> None:
        same = self.tries > 0 and self.stamp is not None and stamp is not None and not stamp_changes(self.stamp, stamp)
        self.tries += 1
        if same:
            self.dead += 1
            self.streak += 1
        else:
            self.streak = 1
        if self.tries == 1:
            self.first = act
        self.last = act
        if tile is not None:
            self.tiles[_key(tile)] = self.tiles.get(_key(tile), 0) + 1
        if back is not None:
            self.back[_key(back)] = self.back.get(_key(back), 0) + 1
        self.before, self.stamp = self.stamp, stamp

    def to_json(self) -> dict[str, Any]:
        return {"kind": self.kind, "map": self.key, "place": self.place, "what": self.what, "part": self.part,
                "why": self.why, "triggers": [list(t) for t in self.triggers], "tries": self.tries, "dead": self.dead,
                "streak": self.streak, "first": self.first, "last": self.last, "tiles": dict(self.tiles),
                "back": dict(self.back), "stamp": self.stamp, "before": self.before}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "Obstacle":
        return cls(str(d["kind"]), str(d["map"]), str(d.get("place") or ""), str(d["what"]), d.get("part"), d.get("why"),
                   [tuple(t) for t in d.get("triggers") or []], int(d.get("tries", 0)), int(d.get("dead", 0)),
                   int(d.get("streak", 1)), int(d.get("first", 0)), int(d.get("last", 0)),
                   {str(k): int(v) for k, v in (d.get("tiles") or {}).items()},
                   {str(k): int(v) for k, v in (d.get("back") or {}).items()}, d.get("stamp"), d.get("before"))


@dataclass
class _Pending:
    key: str
    place: str
    trigger: Tile
    came: Tile | None
    text: str
    act: int


class ObstacleRecord:
    """The record of the module docstring. Per act: ``begin_act``, then ``walk_failed`` / ``walk_went`` and, at every
    settled reading, ``stop_met`` and ``reading``; ``end_act``; then ``view`` for the prompt."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.obstacles: dict[str, Obstacle] = {}
        self._pending: _Pending | None = None
        self._done: list[str] = []
        self._start: tuple[str, Tile] | None = None
        self._arrived = False
        self._moved = False
        self._visit: tuple[str, int] | None = None
        self._contrast_visit: tuple[str, int] | None = None
        self._log: dict[str, list] = {}

    # -- what happens --------------------------------------------------------------------------------------------

    def begin_act(self, key: str | None, tile: Tile | None) -> None:
        self._done = []
        self._start = (key, tuple(tile)) if key is not None and tile is not None else None

    def end_act(self, key: str | None, tile: Tile | None, act: int) -> None:
        start = self._start
        self._arrived = start is not None and key is not None and key != start[0]
        self._moved = start is not None and tile is not None and (key, tuple(tile)) != start
        if self._arrived or self._visit is None or self._visit[0] != key:
            self._visit = (key, act) if key is not None else None

    def walk_failed(self, key: str, place: str, what: str, part: str | None, tile: Tile, why: str | None,
                    act: int, stamp: dict[str, Any] | None) -> Obstacle:
        """A walk_to or go_to on map ``key`` sent from ``tile`` found no way and pressed nothing."""
        o = Obstacle("walk", key, place, what, part, why)
        o = self.obstacles.setdefault(o.ident, o)
        o.place, o.why = place or o.place, why or o.why
        o.add(act, tile, stamp)
        self._tried(o)
        return o

    def walk_went(self, key: str, what: str) -> None:
        """A walk to ``what`` on map ``key`` pressed something or got there: no record of it stands any more."""
        for ident in [i for i, o in self.obstacles.items() if o.kind == "walk" and o.key == key and o.what == what]:
            self._log.setdefault("ended", []).append(ident)
            del self.obstacles[ident]

    def stop_met(self, key: str, place: str, trigger: Tile, came: Tile | None, text: str | None, act: int) -> None:
        """A step from ``came`` onto ``trigger`` of map ``key`` started a message by itself (``text``, its start)."""
        if not text:
            return
        self._pending = _Pending(key, place, tuple(trigger), None if came is None else tuple(came), cut(text), act)

    def reading(self, key: str, tile: Tile, free: bool, act: int,
                stamp: Callable[[], dict[str, Any] | None] = lambda: None) -> None:
        """One settled reading: the map, the player's tile, whether the player is free to walk."""
        p = self._pending
        if p is None:
            return
        if key != p.key:              # a white-out, a warp: nothing is counted
            self._pending = None
            return
        if not free:
            return
        self._pending = None
        o = self._stop(p)
        if tuple(tile) == p.trigger or tuple(tile) in o.triggers:
            # free on the tile after its scene: the way went on (or the tile turns nobody back now)
            if o.tries:
                self._log.setdefault("ended", []).append(o.ident)
            self.obstacles.pop(o.ident, None)
            return
        if p.trigger not in o.triggers:
            o.triggers.append(p.trigger)
        o.add(act, p.came, stamp(), back=tuple(tile))
        self.obstacles.setdefault(o.ident, o)
        self._tried(o)

    def _stop(self, p: _Pending) -> Obstacle:
        o = Obstacle("stop", p.key, p.place, p.text)
        return self.obstacles.get(o.ident, o)

    def _tried(self, o: Obstacle) -> None:
        if o.ident not in self._done:
            self._done.append(o.ident)
        self._log.setdefault("tries", []).append([o.ident, o.tries, o.dead])
        if len(self.obstacles) > MAX_OBSTACLES:
            oldest = min(self.obstacles.values(), key=lambda x: x.last)
            del self.obstacles[oldest.ident]

    def take_log(self) -> dict[str, list] | None:
        """What was recorded since the last call (tries ``[ident, tries, dead]``, records ended), for the turn log."""
        out, self._log = self._log, {}
        return out or None

    # -- what is said --------------------------------------------------------------------------------------------

    def any_shown(self, key: str) -> bool:
        """Whether map ``key`` has an obstacle tried often enough to be shown (``view`` may still say nothing)."""
        return any(o.key == key and o.tries >= SHOW_TRIES for o in self.obstacles.values())

    def view(self, key: str, tile: Tile, part: str | None, free: bool, act: int, stamp: dict[str, Any] | None,
             openings: Sequence[dict[str, Any]] = ()) -> dict[str, Any] | None:
        """``{"text", "contrast", "why", "obstacles"}`` for a prompt on map ``key`` with the player on ``tile`` (in
        ``part``), or None. ``why``: "tried" (the last act made a try of one), "arrived" (it brought the player onto
        this map), "at" (onto a tile one was tried from). ``openings``: the progress record's openings (dicts with
        ``map``, ``place``, ``switch``, ``tiles``, ``times``, ``last``), for ``contrast``. While the player is not free
        only a stop the last act made a try of is shown (RUN, then the same step: the act ends in the scene the step
        started again)."""
        here = [o for o in self.obstacles.values() if o.key == key and o.tries >= SHOW_TRIES
                and (o.kind == "stop" or o.part == part)]
        if not free:
            here = [o for o in here if o.kind == "stop" and o.ident in self._done]
        if not here:
            return None
        t = _key(tile)
        tried = [o for o in here if o.ident in self._done]
        if tried:
            why, shown = "tried", tried
        elif self._arrived:
            why, shown = "arrived", here
        elif self._moved and any(t in o.tiles or t in o.back for o in here):
            why, shown = "at", [o for o in here if t in o.tiles or t in o.back]
        else:
            return None
        shown = sorted(shown, key=lambda o: (-o.last, o.ident))[:MAX_SHOWN]
        text = " ".join(self._words(o, tuple(tile), act, stamp) for o in shown)
        contrast = None
        visit = self._visit
        if free and openings and visit is not None and self._contrast_visit != visit:
            contrast = contrast_words(openings, shown[0].place, act)
            if contrast:
                self._contrast_visit = visit
        return {"text": text, "contrast": contrast, "why": why, "obstacles": [o.ident for o in shown],
                "tries": [o.tries for o in shown], "dead": [o.dead for o in shown]}

    def _words(self, o: Obstacle, tile: Tile, act: int, now: dict[str, Any] | None) -> str:
        if o.kind == "walk":
            ask = f"a go_to \"{o.what}\"" if not o.what.startswith("(") else f"a walk to {o.what}"
            here = o.tiles.get(_key(tile), 0)
            where = f" ({_times(here)} from {_tile(tile)}, where you stand)" if here and here < o.tries else (
                f", each time from {_tile(tile)}, where you stand" if here == o.tries else "")
            head = (f"You have asked for {ask} {_times(o.tries)}"
                    + (f" from the {o.part} of this place" if o.part else " in this place") + where
                    + f": no way was found each time, the last time {_ago(act - o.last)}.")
        else:
            triggers = _or([_tile(t) for t in o.triggers[:MAX_TILES]])
            back = sorted(o.back, key=lambda k: -o.back[k])[:MAX_TILES]
            head = (f"Stepping onto {triggers} showed \"{o.what}\" {_times(o.tries)}, the last time {_ago(act - o.last)}; "
                    f"each time, once it was over and you could walk again, the game had put you back at "
                    f"{_or([_tile(_unkey(k)) for k in back])}.")
        return head + " " + self._change_words(o, now, act)

    @staticmethod
    def _change_words(o: Obstacle, now: dict[str, Any] | None, act: int) -> str:
        noun, nouns = ("ask", "asks") if o.kind == "walk" else ("try", "tries")
        since = stamp_changes(o.stamp, now)
        if since:
            return f"Since your last {noun}: " + "; ".join(since) + "."
        between = stamp_changes(o.before, o.stamp) if o.tries > 1 else []
        if o.streak >= 2:
            return (f"Nothing of these changed between your last {o.streak} {nouns} or since: {NOTHING_WORDS}.")
        if between:
            return (f"Between your last two {nouns}: " + "; ".join(between) + f". Nothing of these changed since your "
                    f"last {noun}: {NOTHING_WORDS}.")
        return f"Nothing of these changed since your last {noun}: {NOTHING_WORDS}."

    # -- saving --------------------------------------------------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {"obstacles": [o.to_json() for o in sorted(self.obstacles.values(), key=lambda o: (o.last, o.ident))]}

    def load_json(self, data: dict[str, Any] | None) -> None:
        """Take a sidecar's record back (absent before WP7.90: an empty record). What happens in an act is not saved."""
        self.reset()
        for d in (data or {}).get("obstacles") or []:
            try:
                o = Obstacle.from_json(d)
            except (KeyError, TypeError, ValueError):
                continue
            self.obstacles[o.ident] = o


def _when(n: int, ago: int) -> str:
    """"once, 3 turns ago" or "2 times, the last time 3 turns ago"."""
    return f"once, {_ago(ago)}" if n == 1 else f"{_times(n)}, the last time {_ago(ago)}"


def contrast_words(openings: Sequence[dict[str, Any]], place: str, act: int) -> str | None:
    """"What has changed such an answer before, in your own record: in Victory Road - 1F, (12,14..15) opened right after
    you pushed a boulder onto (20,16) (11 times, the last time 300 turns ago)." The player's own openings (WP8.60) in the
    region of ``place``, newest first; None without one."""
    from harness.gen3.progress import tiles_words
    mine = [o for o in openings if region(o.get("place")) == region(place) and o.get("tiles") and o.get("times")]
    if not mine:
        return None
    mine.sort(key=lambda o: (-int(o.get("last", 0)), str(o.get("place"))))
    bits = []
    for o in mine[:MAX_CONTRAST]:
        n = int(o["times"])
        tiles = [tuple(t) for t in o["tiles"]]
        bits.append(f"in {o['place']}, {tiles_words(tiles)} opened right after you pushed a boulder onto "
                    f"{_tile(o['switch'])} ({_when(n, act - int(o.get('last', act)))})")
    return "What has changed such an answer before, in your own record: " + "; ".join(bits) + "."


def digest(stamp: dict[str, Any] | None) -> str | None:
    """A short digest of a stamp, for the turn log."""
    if stamp is None:
        return None
    import json
    return hashlib.sha1(json.dumps(stamp, sort_keys=True).encode("utf-8")).hexdigest()[:12]
