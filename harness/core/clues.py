"""Clues at a blocker (WP8.39): earlier texts the player saw that share a rare word with the text of
what blocks it now. Game-free: the adapter keeps what was seen (which boxes, where, said by whom; its
optional ``seen_texts``) and says what blocks (``ActResult.clue_trigger``; Gen 3: ``harness.gen3.clue_watch``);
this module does the matching (``match``, which the loop calls after an act with a trigger) and keeps the
record of what was shown.

The case (Qwen 4's long game, Dec 6, 2026): at turn 7418 a sailor on the S.S. Anne said "Our CAPTAIN is a
sword master. He's awesome at using CUT. They say he even teaches CUT to POKéMON!"; at turn 7695 the
Vermilion Gym's tree said "This tree looks like it can be CUT down!", and the model, its memory full of old
unrelated notes, went on to loop for 800 turns. The clue was in what the player had seen; nothing brought
it back at the moment it mattered.

``ClueIndex`` holds the adapter's texts (``sync``; ``add`` for tests and log rebuilds: the boxes of one
conversation, sign or message joined, the place, the act clock, who said it and the object it came from), one
entry per distinct text. ``find`` takes the blocking words and gives the entries that share one of their
rare key terms:

- Key terms (``caps_runs``): the names the game wrote in capitals, as runs of such words (``CUT``,
  ``CASCADEBADGE``, ``S.S. TICKET``, ``CARD KEY``), folded; their key words have two letters or more and are
  not in ``ignore`` (``POKéMON``, ``HP``: the adapter's list) or ``skip`` (the player's, rival's and party's
  names). A game writes the names of moves, items, badges, places and people that way, and plain words
  ("small", "thirsty") would match everything. A blocker's run matches an entry's run when one holds the
  other (``TEAM ROCKET`` in ``TEAM ROCKET GRUNT``) and the shorter has a rare key word: ``CARD KEY`` never
  matches ``KEY ITEMS POCKET``, which every item handed over prints.
- Rare: a key word in at most ``max(RARE_MIN, RARE_SHARE * entries)`` entries of the index (``CUT`` in 7 of
  417 in the case; ``GYM``, ``VIRIDIAN`` and ``CENTER`` in more are never key terms).
- Never offered: an entry whose text is one of the blocking texts (the same tree elsewhere says the same),
  holds one or is held in one, comes from the blocking object (``source``), or was added in this act.
- Score: for each matched run the best ``idf`` of the shorter run's rare key words, summed, plus
  ``POINTER_WEIGHT`` times the best ``idf`` of a rare key word the entry's quote holds and the blocker does
  not (it points somewhere: ``CAPTAIN``, ``HM``); the sailor outranks "It can still use moves like CUT
  outside of battle." by that alone. Ties: the newer first.
- Shown: the best ``MAX_SHOWN``, with a score above ``MIN_SCORE``; one of them shown for the same blocker in
  the last ``REPEAT_ACTS`` acts is left out (``shown``, kept with the index), never replaced by a weaker one.
  ``find`` and ``match`` only read that record; ``commit`` writes it, which the loop calls when a model's
  prompt shows the line (WP8.42).

``note`` words them: ``Something you saw earlier that mentions CUT: in S.S. Anne - 3F Corridor (277 turns
ago), a sailor said "Our CAPTAIN is a sword master. He's awesome at using CUT. They say he even teaches CUT to
POKéMON!"`` The quote is the sentence holding the term, with the sentences around it while it stays within
``QUOTE_CHARS`` (``...`` where cut); it never says what the text means or what to do.

Everything ``find`` weighed goes into its dict for the turn log (``extra["clues"]``), shown or not.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

MAX_SHOWN = 2
"""Clues shown at one blocker."""
REPEAT_ACTS = 20
"""An entry shown for a blocker is not shown again for it within this many acts."""
QUOTE_CHARS = 120
"""About how long a quote may be."""
RARE_SHARE = 0.02
RARE_MIN = 3
"""A term is rare when at most ``max(RARE_MIN, RARE_SHARE * entries)`` entries hold it."""
POINTER_WEIGHT = 0.5
MIN_SCORE = 0.0
"""A clue needs a score above this (any shared rare term has a positive idf)."""
MAX_ENTRIES = 5000
"""Entries kept; past it the ones seen longest ago go first."""
MAX_TEXT_CHARS = 600
MAX_CANDIDATES_LOGGED = 8

_NUMBERED = re.compile(r"\b([A-Z][A-Zé]+) (\d+)\b")
_WORD = re.compile(r"[a-z0-9'_]+")
_SENTENCE = re.compile(r"(?<=[.!?…])\s+")


def fold(text: str) -> str:
    """Lower case without accents: POKéMON -> pokemon."""
    text = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def flat(text: str) -> str:
    return " ".join(str(text).split())


Run = tuple  # a run of words in capitals, folded: ("card", "key"), ("cut",), ("s", "s", "anne")


def _key_word(w: str, skip: set[str]) -> bool:
    return len(w) >= 2 and w not in skip and not w.isdigit()


def caps_runs(text: str, ignore: Iterable[str] = ()) -> dict[Run, str]:
    """The names the game wrote in capitals, as runs of such words in a row (every letter a capital, ``é``
    allowed: ``POKéMON LEAGUE``, ``S.S. ANNE``, ``CARD KEY``, ``CUT``; ``ROUTE 12`` is one word), each folded
    to a tuple of words -> its spelling in ``text``. A run ends at a word not in capitals or at ``,!?;:``
    or a full stop (not that of ``MT.`` or ``S.S.``: two letters at most, or a dot inside). Runs with no word
    of two letters or more outside ``ignore`` are left out. "He's", "Oh" and "I" are no such words."""
    skip = {fold(w) for w in ignore}
    out: dict[Run, str] = {}
    words: list[str] = []
    spelled: list[str] = []

    def close() -> None:
        if words and any(_key_word(w, skip) for w in words):
            spelling = " ".join(spelled)
            out.setdefault(tuple(words), spelling.rstrip(".") if spelling.count(".") == 1 else spelling)
        words.clear()
        spelled.clear()

    text = _NUMBERED.sub(r"\1_\2", str(text or ""))      # ROUTE 12 is one name, not ROUTE
    for token in text.split():
        core = token.strip("\"()'‘’“”-…,!?;:")
        name = re.sub(r"['’][sS]$", "", core.rstrip("."))      # GYM's, OAK'S
        letters = [c for c in name if c.isalpha()]
        abbrev = core.endswith(".") and (len(letters) <= 2 or "." in core[:-1])     # S.S., MT.; not CUT.
        caps = bool(letters) and not any(c.islower() and c != "é" for c in letters) and (len(letters) >= 2 or abbrev)
        if not caps:
            close()
            continue
        parts = [p.strip("'_") for p in _WORD.findall(fold(name))]
        words.extend(p for p in parts if p)
        spelled.append((name + ("." if abbrev else "")).replace("_", " "))
        if token.rstrip("\"')”’").endswith((",", "!", "?", ";", ":", "…")) or (core.endswith(".") and not abbrev):
            close()
    close()
    return out


def caps_terms(text: str, ignore: Iterable[str] = ()) -> set[str]:
    """The key words of ``caps_runs``: each word of two letters or more, not a number, not in ``ignore``."""
    skip = {fold(w) for w in ignore}
    return {w for run in caps_runs(text, ignore) for w in run if _key_word(w, skip)}


def _contains(big: Run, small: Run) -> bool:
    n = len(small)
    return any(big[i:i + n] == small for i in range(len(big) - n + 1))


def text_key(text: str) -> str:
    """The text as entries are told apart: folded, spaces and line breaks as one space."""
    return flat(fold(text))


@dataclass
class SeenText:
    """One distinct text the player saw (see the module docstring)."""

    text: str
    place: str
    act: int
    """The act clock when it was last seen."""
    first_act: int
    who: str | None = None
    """Who showed it, as the subject of the quote's verb ("a sailor said", "a sign read"); None: unknown."""
    source: str | None = None
    """The object it came from, as the adapter names objects ("obj:11.4:3"); None when unknown."""
    times: int = 1

    def to_json(self) -> list[Any]:
        return [self.text, self.place, self.act, self.first_act, self.who, self.source, self.times]

    @classmethod
    def from_json(cls, data: Sequence[Any]) -> "SeenText":
        text, place, act, first, who, source, times = (list(data) + [None] * 7)[:7]
        return cls(str(text), str(place or ""), int(act or 0), int(first if first is not None else act or 0),
                   None if who is None else str(who), None if source is None else str(source), int(times or 1))


class ClueIndex:
    """The texts seen in a trial and the clues shown from them (see the module docstring)."""

    def __init__(self, ignore: Iterable[str] = ()) -> None:
        self.ignore = {fold(w) for w in ignore}
        self.entries: dict[str, SeenText] = {}
        self.shown: dict[str, int] = {}
        """``blocker|entry key`` -> the act it was last shown at."""
        self._df: dict[str, int] | None = None
        self._runs: dict[str, dict[Run, str]] = {}

    # --- keeping -----------------------------------------------------------------------------

    def reset(self) -> None:
        self.entries.clear()
        self.shown.clear()
        self._df = None
        self._runs.clear()

    def runs(self, text: str) -> dict[Run, str]:
        """``caps_runs`` of ``text`` (cached)."""
        key = text_key(text)
        got = self._runs.get(key)
        if got is None:
            got = self._runs[key] = caps_runs(text, self.ignore)
        return got

    def terms(self, text: str) -> frozenset[str]:
        """The key words of ``text`` (``caps_terms``), what an entry is counted by in ``df``."""
        return frozenset(w for run in self.runs(text) for w in run if _key_word(w, self.ignore))

    def add(self, text: str, place: str, act: int, who: str | None = None, source: str | None = None) -> SeenText | None:
        """One text the player saw (the boxes of one conversation, sign or message, joined): a new entry,
        or the same text's entry with this sighting as its latest."""
        text = flat(text)[:MAX_TEXT_CHARS]
        if not text:
            return None
        key = text_key(text)
        e = self.entries.get(key)
        if e is None:
            e = self.entries[key] = SeenText(text, place, act, act, who, source)
            self._df = None
            if len(self.entries) > MAX_ENTRIES:
                oldest = min(self.entries, key=lambda k: self.entries[k].act)
                del self.entries[oldest]
        else:
            e.place, e.act, e.times = place, max(e.act, act), e.times + 1
            e.who = who or e.who
            e.source = source or e.source
            self.entries.pop(key)
            self.entries[key] = e        # dict order: latest sighting last
        return e

    def sync(self, rows: Iterable[Sequence[Any]]) -> None:
        """Take the adapter's texts (``seen_texts``: (text, place, act, who, source) rows) as the entries; the
        repeat record and the cache of names found in each text are kept."""
        entries: dict[str, SeenText] = {}
        for row in rows:
            text, place, act, who, source = (list(row) + [None] * 5)[:5]
            text = flat(text or "")
            if not text:
                continue
            key = text_key(text)
            live = self.entries.get(key)
            if live is not None and (live.place, live.act, live.who, live.source) == (place, act, who, source):
                entries[key] = live
            else:
                entries[key] = SeenText(text, str(place or ""), int(act or 0), int(act or 0), who, source)
        self.entries = entries
        self._df = None

    def df(self) -> dict[str, int]:
        if self._df is None:
            df: dict[str, int] = {}
            for e in self.entries.values():
                for t in self.terms(e.text):
                    df[t] = df.get(t, 0) + 1
            self._df = df
        return self._df

    def rare_limit(self) -> float:
        return max(RARE_MIN, RARE_SHARE * len(self.entries))

    def idf(self, term: str) -> float:
        n = len(self.entries)
        return math.log((n + 1) / (self.df().get(term, 0) + 0.5))

    # --- matching ----------------------------------------------------------------------------

    def find(self, triggers: Sequence[str], now: int, blocker: str, kind: str,
             sources: Iterable[str] = (), own_texts: Iterable[str] = (), skip: Iterable[str] = ()) -> dict[str, Any]:
        """The clues for a blocker: ``triggers`` are its words (the sentences of the game's text that block),
        ``now`` the act clock, ``blocker`` a key for the repeat limit (the object, else the text), ``kind`` the
        trigger's kind (for the log), ``sources`` the objects whose texts are the blocker's own, ``own_texts``
        more texts of the blocker's own (the whole boxes the sentences came from), ``skip`` words that are no
        key terms now (the party's names). The dict logged as ``extra["clues"]``: ``trigger``, ``kind``,
        ``terms`` (key terms with their entry counts), ``rare``, ``candidates`` (best first, with scores),
        ``shown`` (the entries to show, at most ``MAX_SHOWN``), ``held`` (left out by the repeat limit)."""
        df = self.df()
        limit = self.rare_limit()
        skip = {fold(w) for w in skip} | self.ignore
        own = {text_key(t) for t in list(triggers) + list(own_texts) if flat(t)}

        def keys(run: Run) -> set[str]:
            return {w for w in run if _key_word(w, skip)}

        def rare_in(run: Run) -> set[str]:
            return {w for w in keys(run) if df.get(w, 0) <= limit}

        trig_runs: dict[Run, str] = {}
        for t in triggers:
            for run, spelling in self.runs(t).items():
                if keys(run):
                    trig_runs.setdefault(run, spelling)
        trig_words = {w for run in trig_runs for w in keys(run)}
        rare = {run: spelling for run, spelling in trig_runs.items() if rare_in(run)}
        sources = {s for s in sources if s}
        found: dict[str, Any] = {"kind": kind, "trigger": [flat(t) for t in triggers if flat(t)],
                                 "terms": {w: df.get(w, 0) for w in sorted(trig_words)},
                                 "rare": [rare[r] for r in sorted(rare)], "candidates": [], "shown": [], "held": []}
        if not rare:
            return found
        scored = []
        for key, e in self.entries.items():
            if key in own or e.act >= now or (e.source is not None and e.source in sources):
                continue
            if any(key in o or o in key for o in own):
                continue
            runs = self.runs(e.text)
            shared: dict[Run, float] = {}
            for t_run in rare:
                for c_run in runs:
                    small = c_run if _contains(t_run, c_run) else t_run if _contains(c_run, t_run) else None
                    if small is not None and rare_in(small):     # CARD KEY never matches KEY ITEMS POCKET
                        shared[t_run] = max(shared.get(t_run, 0.0), max(self.idf(w) for w in rare_in(small)))
            if not shared:
                continue
            words = {w for r in shared for w in keys(r)}
            shown_part = quote(e.text, words)        # only what the quote shows points anywhere
            pointers = {w for run in caps_runs(shown_part, self.ignore) for w in rare_in(run)} - trig_words
            score = sum(shared.values()) + POINTER_WEIGHT * max((self.idf(w) for w in pointers), default=0.0)
            scored.append((score, e.act, key, e, sorted(rare[r] for r in shared), sorted(pointers), words))
        scored.sort(key=lambda r: (-r[0], -r[1]))
        for score, act, key, e, shared, pointers, _ in scored[:MAX_CANDIDATES_LOGGED]:
            found["candidates"].append({"text": e.text, "place": e.place, "act": e.act, "who": e.who,
                                        "source": e.source, "shared": shared, "pointers": pointers,
                                        "score": round(score, 3)})
        for score, act, key, e, shared, pointers, words in scored[:MAX_SHOWN]:   # a held one is never replaced
            if score <= MIN_SCORE:
                break
            seen = self.shown.get(f"{blocker}|{key}")
            if seen is not None and now - seen < REPEAT_ACTS:
                found["held"].append({"text": e.text, "shown_act": seen})
                continue
            found["shown"].append({"text": e.text, "place": e.place, "act": e.act, "who": e.who,
                                   "shared": shared, "quote": quote(e.text, words), "score": round(score, 3)})
        return found

    def commit(self, blocker: str, shown: Iterable[dict[str, Any]], now: int) -> None:
        """Record ``find``'s ``shown`` entries for ``blocker`` as shown at act ``now``, for the repeat limit.
        ``find`` itself changes nothing: the caller commits only what a model's prompt really showed (WP8.42:
        a look-around's check, or a run with the switch off, must not hold back the model's clue)."""
        for s in shown:
            self.shown[f"{blocker}|{text_key(s['text'])}"] = now

    # --- saving ------------------------------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {"entries": [e.to_json() for e in self.entries.values()],
                "shown": dict(sorted(self.shown.items()))}

    def load_json(self, data: dict[str, Any] | None) -> None:
        """Take a saved index: its entries added to the live ones (the latest sighting kept), its repeat
        record merged."""
        if not isinstance(data, dict):
            return
        for raw in data.get("entries") or ():
            try:
                e = SeenText.from_json(raw)
            except (TypeError, ValueError):
                continue
            key = text_key(e.text)
            live = self.entries.get(key)
            if live is None or live.act < e.act:
                if live is not None:
                    e.times = max(e.times, live.times)
                    e.first_act = min(e.first_act, live.first_act)
                self.entries[key] = e
        for k, act in (data.get("shown") or {}).items():
            if isinstance(act, int):
                self.shown[str(k)] = max(act, self.shown.get(str(k), act))
        self._df = None


def quote(text: str, terms: set[str], chars: int = QUOTE_CHARS) -> str:
    """The sentence of ``text`` that holds the most of ``terms`` (the first such), with the sentences
    before it, then after it, while the whole stays within ``chars``; ``...`` marks text left out. A
    sentence longer than ``chars`` alone is cut at a word."""
    sentences = [s for s in _SENTENCE.split(flat(text)) if s]
    if not sentences:
        return ""

    def holds(s: str) -> int:
        return len(caps_terms(s) & terms)
    best = max(range(len(sentences)), key=lambda i: (holds(sentences[i]), -i))
    lo = hi = best
    size = len(sentences[best])
    grew = True
    while grew:
        grew = False
        if lo > 0 and size + 1 + len(sentences[lo - 1]) <= chars:
            lo -= 1
            size += 1 + len(sentences[lo])
            grew = True
        elif hi + 1 < len(sentences) and size + 1 + len(sentences[hi + 1]) <= chars:
            hi += 1
            size += 1 + len(sentences[hi])
            grew = True
    body = " ".join(sentences[lo:hi + 1])
    if len(body) > chars + 20:
        return ("... " if lo > 0 else "") + body[:chars].rsplit(" ", 1)[0] + " ..."
    return ("... " if lo > 0 else "") + body + (" ..." if hi + 1 < len(sentences) else "")


def match(index: ClueIndex, rows: Iterable[Sequence[Any]], trigger: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """The clue line and the log dict for an adapter's blocker (``ActResult.clue_trigger``: ``kind``, ``words``,
    ``blocker``, ``sources``, ``own_texts``, ``skip``, ``now``) over its texts (``seen_texts`` rows)."""
    index.sync(rows)
    now = int(trigger.get("now") or 0)
    found = index.find(list(trigger.get("words") or ()), now, str(trigger.get("blocker") or ""),
                       str(trigger.get("kind") or ""), trigger.get("sources") or (),
                       own_texts=trigger.get("own_texts") or (), skip=trigger.get("skip") or ())
    found["blocker"] = trigger.get("blocker")
    return note(found, now), found


def _ago(now: int, act: int) -> str:
    ago = max(1, now - act)
    return "1 turn ago" if ago == 1 else f"{ago} turns ago"


def _term_words(shown: Sequence[dict[str, Any]]) -> str:
    """The blocker's names the shown texts share, as the blocker's text spells them ("CUT", "CARD KEY")."""
    words: list[str] = []
    for s in shown:
        for t in s["shared"]:
            if t not in words:
                words.append(t)
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def note(found: dict[str, Any], now: int) -> str | None:
    """The line shown with the act's result for ``find``'s answer, or None when nothing is shown:
    ``Something you saw earlier that mentions CUT: in <place> (N turns ago), a sailor said "..."; in
    <place> (M turns ago): "..."`` (nobody named when the adapter did not know who showed it)."""
    shown = found.get("shown") or []
    if not shown:
        return None
    parts = []
    for s in shown:
        who = f', {s["who"]}' if s.get("who") else ":"
        parts.append(f'in {s["place"]} ({_ago(now, s["act"])}){who} "{s["quote"]}"')
    return f"Something you saw earlier that mentions {_term_words(shown)}: " + "; ".join(parts) + "."
