"""The Gen 3 side of clues at a blocker (WP8.39): what the player saw, and what blocks. The matching is the
core's (``harness.core.clues``), which this module does not import (the boundary: an adapter uses only
``harness.core.interfaces``).

``ClueWatch.after_act`` runs once per act, after the executor and the exploration memory have seen it:

1. **What was seen.** The act's text boxes that were not battle text (the box's coarse mode as the
   executor's text log committed it, ``Executor.last_text_modes``, and ``battle_box`` besides) are kept as
   one text (``texts``, one entry per distinct text with its latest sighting), with the place it was seen in,
   the act clock, and who showed it: the one person or thing a conversation of the act was with
   (``Explorer.talks_begun`` / ``talks_done``: "a sailor said", "LEADER MISTY (lady) said", "a small tree
   showed"), the one sign read ("a sign read"), else nobody named. Its source is that object
   (``obj:<map>:<local id>``) or sign (``sign:<map>:<x>,<y>``), or the scripted stop met in the act
   (``stop:<map>:<x>,<y>``). The field box the act ended on, which the seen texts leave out, is kept with
   them (``Executor.last_final_box``; with auto-advance off a one-box conversation is in no act's seen texts),
   once: not again by an act that ends on it still, and a later box of a conversation or sign begun in an
   earlier act keeps that one's source (WP8.42). ``Gen3Adapter.seen_texts`` hands them to the core.
2. **What blocks.** One trigger per act (``ActResult.clue_trigger``), the first that holds:
   - ``checked``: a conversation of the act was with a thing that stands in the way (``BLOCKER_THINGS``: a
     small tree, a cracked rock, a boulder): all its words ("This tree looks like it can be CUT down!");
   - ``stop``: a step started a scripted stop in this act (``MapMemory.stops`` stamped with this act) and a
     sentence of the act's boxes says the way is shut (``blocking_sentences``): those sentences (a gate
     guard's "Oh, wait there, the road's closed.", Route 23's "You can pass here only if you have the
     CASCADEBADGE."). Oak's "Hey! Wait! Don't go out!" or the S.S. Anne's ticket check are no trigger;
   - ``blocked``: the act's blocked note names such a thing in the way at a tile, and a text it showed when
     checked before is kept;
   - ``phrase``: a sentence of the act's boxes says the way is shut and holds a word in capitals that is no
     name of the player's, the rival's or the party's.
   ``BLOCK_SENTENCE`` is strict on purpose: "can't learn more than four moves", "All your item needs
   fulfilled!" and "The TRAINER blocked the BALL!" are no blockers.

Kept in the adapter's sidecar as ``clues`` (``texts``); a checkpoint load merges it (the latest sighting of
each text kept), a fresh-memory resume empties it. Reads nothing from RAM itself.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, Sequence

BLOCKER_THINGS = frozenset({"small tree", "cracked rock", "boulder"})
"""Things (``field.OBJECT_GFX`` words) that stand in the way until a move or an item clears them."""

IGNORE_TERMS = frozenset({"pokemon", "poke", "hp", "pp", "lv", "ok", "yes", "no", "exp", "pc"})
"""Words in capitals that are everywhere and name nothing to look for (the core's ``ignore``)."""

MAX_TEXTS = 5000
"""Texts kept; past it the ones seen longest ago go first."""
MAX_TEXT_CHARS = 600

BATTLE_BOX = re.compile(
    r"^(Wild .+ appeared!|.+ would like to battle!|.+ sent out .+!|Go! .+!|Do it! .+!|Go for it, .+!|Your foe's weak!"
    r"|(Foe |Wild )?.+ used .+!|It's super effective|It's not very effective|It doesn't affect|.+'s attack missed"
    r"|But it failed|(Foe |Wild )?.+ fainted!|A critical hit|.+ gained .+ EXP\. Points|.+ grew to LV|.+ defeated .+!"
    r"|.+ got ¥|Got away safely|Can't escape|.+'s .+ (fell|rose|cuts|harshly|sharply)"
    r"|.+ (is|was|became) (poisoned|paralyzed|confused|asleep|burned|frozen|fast asleep)|.+ is hurt by"
    r"|.+ come back!|.+ Come back!|.+, that's enough|Player defeated|.+ was defeated|.+ is about to use"
    r"|Will .+ change POK|MAX\. HP|.+ learned .+!|.+ is trying to learn|But, .+ can't learn|Gotcha!"
    r"|Oh, no! The POK|Aww! It appeared|Aargh! Almost|Shoot! It was so close|.+ was sent to|.+ whited out"
    r"|.+ is out of usable POK|.+ has no moves left|There's no PP left|.+ had its energy drained"
    r"|.+'s .+ poisoned|.+ was used on .+|.+'s HP was restored|.+ snapped out of|.+ is confused!"
    r"|.+ hurt itself|.+ is fully paralyzed|.+ is fast asleep|.+ woke up!)",
    re.S)
"""Battle text, for a box whose mode the text log did not record (and for logs: ``tools/clues_from_log.py``)."""

BLOCK_SENTENCE = re.compile(
    r"\bcan(?:'t|not| not) (?:go|pass|get (?:in|through|past|by)|enter|cross|come in|leave|proceed|continue)\b"
    r"|\bwon't let (?:you|anyone)\b|\b(?:isn't|is not|are not|aren't|not) allowed\b|\bno entry\b|\boff.limits\b"
    r"|\bforbid|\blocked\b|\bclosed\b|\bblocks? the (?:way|road|path)\b|\bblocking the (?:way|road|path)\b"
    r"|\bis blocked\b|\bin the way\b|\bonly if you have\b|\bdon't have (?:the|a|an|any) (?-i:[A-Z]{2})"
    r"|\bneeds? (?:a|an|the) (?-i:[A-Z]{2})|\bcan be (?-i:[A-Z]{2})|\bmay be able to (?:push|break|move|smash)",
    re.I)
"""A sentence saying the way is shut, or what it would take ("need a" only before a word in capitals: "You
need a CARD KEY", not "I need a rest")."""

_SENTENCES = re.compile(r"(?<=[.!?…])\s+")
_OBJECT_IN_WAY = re.compile(r"An object \(([^)]+)\) (?:is in the way|is) at \((\d+),(\d+)\)")
_CAPS_WORD = re.compile(r"(?<![\w'])[A-Z][A-Zé]+(?![\w])")


def flat(text: str) -> str:
    return " ".join(str(text).split())


def _key(text: str) -> str:
    text = unicodedata.normalize("NFKD", flat(text))
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def battle_box(text: str) -> bool:
    return bool(BATTLE_BOX.match(flat(text)))


def blocking_sentences(boxes: Iterable[str]) -> list[str]:
    """The sentences of ``boxes`` that say the way is shut (``BLOCK_SENTENCE``)."""
    out: list[str] = []
    for b in boxes:
        for s in _SENTENCES.split(flat(b)):
            if s and BLOCK_SENTENCE.search(s) and s not in out:
                out.append(s)
    return out


def names_in_capitals(text: str, skip: Iterable[str] = ()) -> set[str]:
    """The words in capitals of ``text`` (two letters or more), folded, without ``IGNORE_TERMS`` and ``skip``:
    a gate only (the core decides what is a rare key term)."""
    gone = set(IGNORE_TERMS) | {_key(s) for s in skip}
    return {w for w in (_key(m) for m in _CAPS_WORD.findall(text)) if w not in gone}


def _a(word: str) -> str:
    return ("an " if word[:1].lower() in "aeiou" else "a ") + word


def party_names(party: Iterable[Any]) -> set[str]:
    """The species and nicknames of the party (``Facts.party`` items or their dicts)."""
    out: set[str] = set()
    for mon in party or ():
        for k in ("species", "nickname"):
            v = mon.get(k) if isinstance(mon, dict) else getattr(mon, k, None)
            if v:
                out.add(str(v))
    return out


class ClueWatch:
    """The texts seen and the blocker of the last act (see the module docstring)."""

    def __init__(self) -> None:
        self.texts: dict[str, list[Any]] = {}
        """Folded text -> [text, place, act, first act, who, source, times]; dict order: latest sighting last."""
        self.skip: set[str] = set()
        """Names that are no key terms now: the player's, the rival's and the party's (``names``)."""
        self.final: str | None = None
        """The folded box the last act ended on, kept already: an act that ends on it again (it is still on
        screen) does not keep it twice (WP8.42)."""

    def reset(self) -> None:
        self.texts.clear()
        self.final = None

    def names(self, names: Iterable[str | None]) -> None:
        """The player's and rival's names and the party's species and nicknames, as they are now."""
        self.skip = {w for n in names if n for w in re.findall(r"[a-z0-9']+", _key(n)) if len(w) >= 2}

    def rows(self) -> list[tuple[str, str, int, str | None, str | None]]:
        """(text, place, act, who, source) of every text kept, oldest sighting first (``seen_texts``)."""
        return [(t, p, a, w, s) for t, p, a, _, w, s, _ in self.texts.values()]

    def add(self, text: str, place: str, act: int, who: str | None = None, source: str | None = None) -> None:
        text = flat(text)[:MAX_TEXT_CHARS]
        if not text:
            return
        key = _key(text)
        row = self.texts.pop(key, None)
        if row is None:
            row = [text, place, act, act, who, source, 1]
            if len(self.texts) >= MAX_TEXTS:
                del self.texts[next(iter(self.texts))]
        else:
            row[1], row[2], row[6] = place, max(row[2], act), row[6] + 1
            row[4], row[5] = who or row[4], source or row[5]
        self.texts[key] = row

    # --- one act ------------------------------------------------------------------------------

    def after_act(self, explorer, seen: Sequence[str], modes: dict[str, str], place: str | None,
                  here: str | None, blocked_note: str | None, now: int,
                  final: tuple[str, str] | None = None) -> dict[str, Any] | None:
        """Keep the act's texts and give its blocker (``ActResult.clue_trigger``), or None. ``seen``: the act's
        seen texts; ``modes``: text -> coarse mode as the text log committed it; ``place``: the location label
        at the act's end and ``here`` its map key (``G.N``); ``now``: the act clock (``EventLog.acts``);
        ``final``: (text, coarse mode) of the field box the act ended on (``Executor.last_final_box``), which
        the seen texts leave out: kept with them unless the act before ended on it too (WP8.42)."""
        boxes = [t for t in seen if flat(t) and modes.get(t, "") != "battle" and not battle_box(t)]
        last_final, self.final = self.final, None
        if final is not None and flat(final[0]) and final[1] != "battle" and not battle_box(final[0]):
            self.final = _key(final[0])
            if self.final != last_final and all(_key(b) != self.final for b in boxes):
                boxes.append(final[0])
        source, who, where = self._source(explorer)
        trigger = self._trigger(explorer, boxes, blocked_note, source, here)
        if trigger is not None:
            trigger["now"] = now
        if boxes:
            self.add(" ".join(flat(b) for b in boxes), where or place or "", now, who, source)
        return trigger

    @staticmethod
    def _talks(explorer) -> list[tuple[str, int]]:
        return list(dict.fromkeys([(k, lid) for k, lid in getattr(explorer, "talks_begun", ())]
                                  + [(k, lid) for k, lid, _ in getattr(explorer, "talks_done", ())]))

    def _source(self, explorer) -> tuple[str | None, str | None, str | None]:
        """(source, who, place label) of the act's texts: the one conversation or sign reading of the act,
        else the one stop met in it; (None, None, None) when there is none or more than one."""
        talks = self._talks(explorer)
        signs = list(dict.fromkeys((k, tuple(t)) for k, _, _, t in getattr(explorer, "signs_done", ())))
        if len(talks) == 1 and not signs:
            return self._talk_source(explorer, *talks[0])
        if len(signs) == 1 and not talks:
            return self._sign_source(explorer, *signs[0])
        stops = self._stops_now(explorer)
        if len(stops) == 1 and not talks and not signs:
            key, (x, y) = stops[0]
            m = explorer.maps.get(key)
            return f"stop:{key}:{x},{y}", None, m.name if m is not None else None
        if not talks and not signs and not stops:
            # A conversation or sign reading begun in an earlier act and still going on (with auto-advance
            # off, its later boxes come one act at a time; WP8.42).
            conv = getattr(explorer, "_conv", None)
            reading = getattr(explorer, "_reading", None)
            if conv is not None and reading is None:
                return self._talk_source(explorer, conv[0], conv[1])
            if reading is not None and conv is None:
                return self._sign_source(explorer, reading[0], tuple(reading[3]))
        return None, None, None

    @staticmethod
    def _talk_source(explorer, key: str, lid: int) -> tuple[str | None, str | None, str | None]:
        m = explorer.maps.get(key)
        p = m.people.get(lid) if m is not None else None
        if p is None:
            return f"obj:{key}:{lid}", None, None
        if p.category == "thing":
            who = f"{_a(p.word)} showed"
        elif p.name:
            who = f"{p.name} said"
        else:
            who = f"{_a(p.word)} said"
        return f"obj:{key}:{lid}", who, m.name

    @staticmethod
    def _sign_source(explorer, key: str, tile: tuple[int, int]) -> tuple[str | None, str | None, str | None]:
        x, y = tile
        m = explorer.maps.get(key)
        return f"sign:{key}:{x},{y}", "a sign read", m.name if m is not None else None

    @staticmethod
    def _stops_now(explorer) -> list[tuple[str, tuple[int, int]]]:
        """(map key, tile) of the scripted stops met in the act going on."""
        acts = getattr(explorer, "acts", None)
        return [(key, t) for key, m in getattr(explorer, "maps", {}).items()
                for t, act in m.stops.items() if act == acts and t in m.stop_info]

    def _trigger(self, explorer, boxes: Sequence[str], blocked_note: str | None, source: str | None,
                 here: str | None) -> dict[str, Any] | None:
        def trigger(kind: str, words: list[str], blocker: str, sources: Iterable[str], own: Sequence[str]):
            return {"kind": kind, "words": list(words), "blocker": blocker, "sources": sorted(set(sources) - {None}),
                    "own_texts": [flat(b) for b in own], "skip": sorted(self.skip | IGNORE_TERMS)}

        for key, lid in self._talks(explorer):
            m = explorer.maps.get(key)
            p = m.people.get(lid) if m is not None else None
            if p is not None and boxes and self._blocks(p):
                return trigger("checked", [flat(b) for b in boxes], f"obj:{key}:{lid}", [f"obj:{key}:{lid}"], boxes)
        shut = blocking_sentences(boxes)
        stops = self._stops_now(explorer)
        if stops and shut:
            own = [f"stop:{k}:{x},{y}" for k, (x, y) in stops] + [source]
            return trigger("stop", shut, "text:" + _key(" ".join(shut))[:80], own, boxes)
        found = _OBJECT_IN_WAY.search(blocked_note or "")
        if found is not None and found.group(1) in BLOCKER_THINGS:
            hit = self._object_text(explorer, here, (int(found.group(2)), int(found.group(3))))
            if hit is not None:
                src, text = hit
                return trigger("blocked", [text], src, [src], ())
        shut = [s for s in shut if names_in_capitals(s, self.skip)]
        if shut:
            return trigger("phrase", shut, source or "text:" + _key(" ".join(shut))[:80], [source], boxes)
        return None

    @staticmethod
    def _blocks(p) -> bool:
        return p.category == "thing" and p.word in BLOCKER_THINGS

    def _object_text(self, explorer, here: str | None, tile: tuple[int, int]) -> tuple[str, str] | None:
        """(source, the latest text it showed) of a blocking thing at ``tile`` on map ``here`` whose text is
        kept; None otherwise."""
        m = explorer.maps.get(here) if here is not None else None
        if m is None:
            return None
        for lid, p in m.people.items():
            if (p.x, p.y) != tile or p.gone or not self._blocks(p):
                continue
            src = f"obj:{here}:{lid}"
            rows = [r for r in self.texts.values() if r[5] == src]
            if rows:
                return src, max(rows, key=lambda r: r[2])[0]
        return None

    # --- saving -------------------------------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {"texts": list(self.texts.values())}

    def load_json(self, data: dict[str, Any] | None) -> None:
        """Take saved texts: added to the live ones, the latest sighting of each kept."""
        if not isinstance(data, dict):
            return
        rows = []
        for raw in data.get("texts") or ():
            try:
                text, place, act, first, who, source, times = (list(raw) + [None] * 7)[:7]
                rows.append([str(text), str(place or ""), int(act or 0), int(first if first is not None else act or 0),
                             None if who is None else str(who), None if source is None else str(source),
                             int(times or 1)])
            except (TypeError, ValueError):
                continue
        for row in rows:
            key = _key(row[0])
            live = self.texts.get(key)
            if live is None or live[2] < row[2]:
                if live is not None:
                    row[3], row[6] = min(row[3], live[3]), max(row[6], live[6])
                self.texts.pop(key, None)
                self.texts[key] = row
        self.texts = dict(sorted(self.texts.items(), key=lambda kv: kv[1][2]))
