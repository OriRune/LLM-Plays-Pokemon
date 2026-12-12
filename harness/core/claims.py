"""The model's negative route claims, and what the game showed about them (WP8.38, switch ``claim_check``).

In Qwen 4 35B's long game (Dec 5 to 6, 2026) the largest cause of stalls, 2,705 of 5,135 stall turns, was a
false belief about the way on that the model kept in its own memory, place notes and goals: "Mt. Moon has no
Cerulean exit" was still in the prompt at turn 5028 although the player had stood in the part of Mt. Moon
B2F that leads on at turn 1907; "all_paths_to_cerulean_blocked", "Route 4 east needs Cut", "Cerulean east exit
blocked by Cut trees at y=32" (Route 5 opened at (32,39)). This module finds such claims and, through the
adapter's optional ``claim_evidence``, puts under each the game's own record of the place it is about.

Detection (``negative_cue``) is a short list of words, generic and simple: blocked, no exit / no way / no
path (with up to two words between: "no north exit", "NO untried exit"), dead end, impassable, impossible,
unreachable, inaccessible, can't or cannot go / pass / reach / get to / enter / cross / leave / progress /
continue, does not lead / leads nowhere, only way / only exit, all paths / all exits, nothing left / here /
else, confirmed, and "need(s) / require(s)" with a capitalised word or an HM, item, badge, key, ticket or pass
after it ("needs Cut", "requires a badge", "need the Cascade Badge"; never "need to", nor "need a Potion"), or
"is needed to pass / progress / reach ...". Underscores count as spaces, so entry names
("route_2_dead_end_confirmed") are read too. "not blocked" and "no longer blocked" do not count. "cannot move"
does not count either: a single blocked step is a fact of the tile, not of the way on.

What is checked: the texts the turn's prompt shows (``ClaimChecker.check``): each goal and side goal, each
entry in "What you know that matches now" (its name and text), and each note on the current place. The place
a claim is about is the adapter's business (it is given the text, the place it was written in and, for a
goal, the place its tag names). The adapter answers ``{"places": [...], "open": bool, "clauses": [{"kind",
"text"}, ...]}``, each clause of a kind: ``used``, a way the player has used between two places the claim
names; ``open``, something the game showed there and the player has not tried (an exit not used, a side never
seen, a part never stood in); ``closed``, the memory knows the place and no side, exit or part there is left
untried.
``evidence_line`` gives each kind its lead, in that order: ``(By ways you have used: Exits you have gone through
lead from Cerulean City to Vermilion City, through Route 5 (part around (18,18)), Underground Path - North
Entrance, ... The game shows ways not tried yet: In Mt. Moon - B2F, its south and west sides were never seen (last
there 1218 turns ago).)``, ``(No side, exit or part of it is left untried there as far as the game shows: Route
22 (you are there now).)`` (people and signs are not checked, so the closed lead names what is). The words never say a claim is true or false: they say what the record
holds, and "not used" is not "leads on". A closed place is not called "still true": in Qwen 4's game at turn
6600, after the player had gone through Mt. Moon to Cerulean City, every exit of Mt. Moon seen had been used,
which settles nothing about "Mt. Moon has no Cerulean exit".

Every claim found is logged (``Claim.to_json``, the turn record's ``extra["claims"]``) whatever the switch
says; the line is shown only under ``claim_check`` (with ``knowledge_base`` and ``ram_facts``). A second claim
with the same evidence as one shown before it in the same prompt gets a short line pointing back
(``SAME_AS``), to keep the cost down. ``prompt.claim_expiry_turns`` (0: off) hides from "What you know that
matches now" an entry with an open line whose text was last written that many turns ago or more; it stays in
memory and is listed by name.

A claim's test (switch ``claim_test``, WP8.43): text under a claim did not change what Qwen 4 did, an action does.
In a stall window only, the loop offers one claim (``candidates_for_test``: goals, side goals, notes on this
place, entries last written first) for which the adapter's optional ``claim_test_offer`` names something not
examined in its place that used exits reach, as a closed question at the end of the Notice section
(``claim_test_offer_text``: the claim quoted, what the game has not shown, how the place was reached, and
``{"test": 1}``). Never that the claim is false. What a test showed is added to that claim's line for
``prompt.claim_test_cooldown`` turns (``ClaimChecker.verdicts``: "Tested on turn N: you reached the west side of
Mt. Moon - B2F (middle part) and saw new ground there."); the harness never edits the claim.

Since WP8.49: only claims the prompt can show are offered (side goals under ``side_goals``, notes under
``place_notes``); an offer, its cooldown and what a test showed are kept under the claim's identity
(``claim_identity``: where it is, its key, its words, its place), so a rewritten entry or a claim no longer shown
ends the open offer and never inherits a result; and ``strip_claim_lines`` takes off only a line as the
harness writes it (a lead with its colon, "Tested on turn N:"), not words that merely look like one.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

_NOUN = r"(?:exits?|ways?|paths?|routes?|entrances?|access|passage)"
_CUES = re.compile(
    r"\b(?:"
    r"blocked|blocks|blocking|impassable|impossible|unreachable|inaccessible|unpassable"
    r"|dead\s?ends?"
    rf"|no\s+(?:[a-z]+\s+){{0,2}}?{_NOUN}"
    r"|(?:can\s?not|can'?t|could\s?n'?t|could\s+not|unable\s+to)\s+(?:be\s+)?"
    r"(?:go|pass|passed|reach|reached|get\s+(?:to|past|through|in|out)|enter|entered|cross|leave|progress|continue|proceed|access)"
    r"|(?:does\s?n'?t|does\s+not|do\s+not|don'?t|will\s+not|won'?t)\s+lead|leads?\s+nowhere"
    rf"|only\s+(?:one\s+)?{_NOUN}"
    rf"|all\s+(?:the\s+)?{_NOUN}"
    r"|nothing\s+(?:left|here|else)"
    r"|(?:is|are)\s+(?:needed|required)\s+to\s+(?:pass|progress|proceed|continue|reach|get|go|enter|cross)"
    r"|confirmed"
    r")\b",
    re.I,
)
_NEED = re.compile(r"\b(?:needs?|needed|requires?|required)\s+(an?\s+|the\s+)?(\w[\w'-]*)", re.I)
_NEED_THINGS = {"hm", "item", "items", "badge", "badges", "key", "ticket", "pass"}
_NOT = re.compile(r"\b(?:not|no\s+longer|never)\s*$", re.I)

EVIDENCE_USED = "By ways you have used"
EVIDENCE_OPEN = "The game shows ways not tried yet"
EVIDENCE_CLOSED = "No side, exit or part of it is left untried there as far as the game shows"
"""Only what the adapter checks for a closed place: never "nothing left untried", since people not talked to
and signs not read are not looked at (WP8.41)."""
OLD_LEADS = ("Nothing is left untried there as far as the game shows",)
"""Leads of earlier versions, still taken off a text the model copied them into."""
LEADS = (("used", EVIDENCE_USED), ("open", EVIDENCE_OPEN), ("closed", EVIDENCE_CLOSED))
"""The kinds of clause an adapter gives, in the order a line tells them, with their leads."""
SAME_AS = "(What the game shows about this is under {ref} above.)"
"""A line whose evidence a line above in the same prompt already gave in full."""
AS_ABOVE = "{place}: as above."
"""A clause about a place that a line above in the same prompt already gave in full."""


TESTED_LEAD = "Tested on turn"
"""The start of what a claim's test showed (``claim_test``, WP8.43), added to the claim's line."""

_COPIED = re.compile(r"\s*\((?:(?:" + "|".join(re.escape(lead) for lead in (*(lead for _, lead in LEADS), *OLD_LEADS))
                     + r"):\s"
                     + r"|" + re.escape(TESTED_LEAD) + r" \d+:\s"
                     + r"|" + re.escape(SAME_AS.split("{")[0][1:]) + r".*?\babove\.\)"
                     + r").*$", re.S | re.I)
"""A claim line as the harness writes it: a lead with its colon ("Tested on turn N:"), or the whole pointer
back. A text that merely holds the words ("Route 4 (Tested on turn 7) check the east door") is not one
(WP8.49: the looser match had cut such a goal to "Route 4" in every write and load)."""


def strip_claim_lines(text: str) -> str:
    """``text`` without a claim line the model copied into what it writes (from the first lead on): a goal, an
    entry or a note sent back with "(The game shows ways not tried yet: ...)" after it would keep a record of
    the game that goes stale."""
    return _COPIED.sub("", text) if text else text


def _kind(clause: dict) -> str:
    kind = clause.get("kind")
    return kind if kind in ("used", "open", "closed") else ("open" if clause.get("open") else "closed")


def _spaced(text: str) -> str:
    return text.replace("_", " ")


def negative_cue(text: str) -> str | None:
    """The first words of ``text`` that make it a negative route claim (module docstring), or None."""
    text = _spaced(text or "")
    for hit in _CUES.finditer(text):
        if hit.group(0).lower().startswith("block") and _NOT.search(text[:hit.start()]):
            continue
        return hit.group(0)
    for hit in _NEED.finditer(text):
        article, word = hit.group(1), hit.group(2)
        low = word.lower()
        if low == "to":
            continue
        thing = low in _NEED_THINGS or low.startswith("hm")
        if thing or (word[0].isupper() and not (article or "").lower().startswith("a")):
            return hit.group(0)
    return None


@dataclass(frozen=True)
class Clause:
    """One clause of the adapter's answer: ``used`` (a way the player has used between places the claim names),
    ``open`` (the game showed something there not tried yet) or ``closed`` (the memory knows the place and
    nothing is left there untried); ``place``, the place it is about (None for a way), names it when it repeats."""
    kind: str
    text: str
    place: str | None = None


@dataclass(frozen=True)
class Evidence:
    """The adapter's answer about a claim's place(s)."""
    places: tuple[str, ...]
    clauses: tuple[Clause, ...]

    @property
    def open(self) -> bool:
        """Something the memory holds speaks against the claim's being settled: a way used or not tried."""
        return any(c.kind != "closed" for c in self.clauses)


def evidence_line(evidence: Evidence, said: set[str] | None = None) -> str:
    """``(By ways you have used: Exits you have gone through lead from ... . The game shows ways not tried yet:
    In ... . No side, exit or part of it is left untried there as far as the game shows: Route 3 (...).)``, each lead only with clauses of its kind. ``said``: the
    clauses given in full above in the same prompt; one of those about a place is ``AS_ABOVE``."""
    parts = []
    for kind, lead in LEADS:
        texts = [AS_ABOVE.format(place=c.place) if said is not None and c.text in said and c.place else c.text
                 for c in evidence.clauses if c.kind == kind]
        if texts:
            parts.append(f"{lead}: " + " ".join(texts))
    return "(" + " ".join(parts) + ")"


@dataclass
class Claim:
    """One claim found in a text the prompt shows."""
    where: str
    """``goal``, ``side_goal``, ``entry`` or ``place_note``."""
    key: str
    """The goal's text, the entry's name, the note's text."""
    text: str
    cue: str
    written: str | None = None
    """The place it was written in (a location label), when known."""
    turn: int | None = None
    """The turn it was (last) written, when known."""
    evidence: Evidence | None = None
    line: str | None = None
    """The line shown under it (None: none shown: the switch is off, or the adapter knows nothing)."""
    hidden: bool = False
    """Left out of "What you know that matches now" by ``prompt.claim_expiry_turns``."""

    @property
    def identity(self) -> str:
        """What a claim's test is kept under (``claim_identity``)."""
        return claim_identity(self.where, self.key, self.text, self.written)

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {"in": self.where, "key": self.key, "cue": self.cue}
        if self.written:
            data["written"] = self.written
        if self.turn is not None:
            data["turn"] = self.turn
        if self.evidence is not None:
            data["places"] = list(self.evidence.places)
            data["open"] = self.evidence.open
            data["evidence"] = evidence_line(self.evidence)
        data["shown"] = self.line is not None
        if self.hidden:
            data["hidden"] = True
        return data


@dataclass
class ClaimChecker:
    """Finds the claims of one prompt and asks the adapter about each (one per prompt: answers are kept by
    the text and places asked about). ``ask(text, written, about)`` is the adapter's ``claim_evidence``;
    ``show`` says whether lines are shown (``claim_check`` with ``knowledge_base`` and ``ram_facts``)."""
    ask: Callable[..., Any] | None
    show: bool = False
    found: list[Claim] = field(default_factory=list)
    _answers: dict[tuple, Evidence | None] = field(default_factory=dict)
    _shown_lines: dict[str, str] = field(default_factory=dict)
    _said: set[str] = field(default_factory=set)
    verdicts: dict[str, str] = field(default_factory=dict)
    """``claim_test`` (WP8.43): the claim's identity (``Claim.identity``: where it is, its key, its words and
    its place, WP8.49) -> "Tested on turn N: ...", added to that claim's line while it is shown. Empty
    without the switch."""

    def evidence(self, text: str, written: str | None, about: str | None) -> Evidence | None:
        key = (text, written, about)
        if key in self._answers:
            return self._answers[key]
        found = None
        if self.ask is not None:
            try:
                try:
                    raw = self.ask(text, written=written, about=about)
                except TypeError:
                    raw = self.ask(text)
            except Exception:
                raw = None
            clauses = raw.get("clauses") if isinstance(raw, dict) else None
            kept = tuple(Clause(_kind(c), " ".join(c["text"].split()), str(c["place"]) if c.get("place") else None)
                         for c in clauses or ()
                         if isinstance(c, dict) and isinstance(c.get("text"), str) and c["text"].strip())
            if kept:
                found = Evidence(tuple(str(p) for p in raw.get("places") or ()), kept)
        self._answers[key] = found
        return found

    def check(self, where: str, key: str, text: str, written: str | None = None, turn: int | None = None,
              about: str | None = None, ref: str | None = None, record: bool = True) -> Claim | None:
        """The claim in ``text`` (None: no cue), with the adapter's evidence; recorded in ``found`` unless
        ``record`` is false. ``ref``: how to point back at it from a later claim with the same evidence."""
        cue = negative_cue(text)
        if cue is None:
            return None
        claim = Claim(where, key, text, cue, written, turn, self.evidence(text, written, about))
        if record:
            self.found.append(claim)
        return claim

    def line_for(self, claim: Claim | None, ref: str) -> str:
        """The line shown under ``claim`` (``claim.line``): its evidence, with each clause about a place given in
        full on a line above in this prompt as ``AS_ABOVE``, or ``SAME_AS`` (pointing at ``ref`` of that line)
        when a line above gave the very same evidence. Empty when nothing is shown (``show`` off, no claim, or
        the adapter knows nothing of its places)."""
        if claim is None or not self.show:
            return ""
        tested = self.verdicts.get(claim.identity)
        if claim.evidence is None:
            if not tested:
                return ""
            claim.line = f"({tested})"      # the test of a claim whose places the memory no longer names
            return claim.line
        full = evidence_line(claim.evidence)
        earlier = self._shown_lines.get(full)
        if earlier is not None and not tested:
            claim.line = SAME_AS.format(ref=earlier)
            return claim.line
        claim.line = _with_test(evidence_line(claim.evidence, self._said), tested)
        self._shown_lines.setdefault(full, ref)
        self._said.update(c.text for c in claim.evidence.clauses)
        return claim.line

    person: Callable[..., Any] | None = None
    """WP7.74: the adapter's ``person_evidence(text, turns_ago)``, or None."""
    person_show: bool = False
    """Whether the person lines are shown (``person_check`` with ``knowledge_base`` and ``ram_facts``)."""
    now: int | None = None
    """The turn of the prompt, for how long ago a text was written."""
    clocks: dict[int, int] = field(default_factory=dict)
    """The adapter's act clock at the prompt of each turn of this process (``act_clock``), and ``clock`` now: a
    text written on turn W was followed by ``clock - clocks[W]`` acts (the review of Dec 12, 2026: turns and acts
    drift apart over skipped turns and operator bursts, so turns alone could date a talk before a note after it)."""
    clock: int | None = None
    person_quote: bool = False
    """Whether the person line may quote what they said (``dialog_text``; without it, only where and when)."""
    persons: list[dict[str, Any]] = field(default_factory=list)
    """The person lines of this prompt, logged whatever ``person_check`` says (``extra["person_notes"]``)."""

    def person_line(self, where: str, text: str, turn: int | None) -> str:
        """The line under a text naming a person the player talked to after ``turn`` (the turn it was written):
        the adapter's sentence, recorded in ``persons``, returned only while ``person_show``. Empty otherwise.
        Only goals, side goals and place notes: a memory entry is a lesson about the past ("Blue's Gyarados used
        Bite"), and a line under every entry naming the rival fired on 893 of Terra's 1,301 prompts of turns
        10000 to 11300, against 62 for goals and place notes, all of them about LOSTELLE."""
        if where == "entry" or self.person is None or turn is None or self.now is None or self.now <= turn:
            return ""
        since = self.clocks.get(turn)
        if since is None or self.clock is None or self.clock <= since:
            return ""                   # written before this process kept the clock, or no act since
        try:
            line = self.person(text, self.clock - since, quote=self.person_quote)
        except Exception:  # noqa: BLE001 - an adapter's fault never fails the turn
            line = None
        if not isinstance(line, str) or not line.strip():
            return ""
        line = " ".join(line.split())
        self.persons.append({"where": where, "text": text, "turn": turn, "line": line, "shown": self.person_show})
        return f"({line})" if self.person_show else ""

    def to_json(self) -> list[dict[str, Any]]:
        return [c.to_json() for c in self.found]


def _with_test(line: str, tested: str | None) -> str:
    """A claim's line with what its test showed (``claim_test``) as its last sentence."""
    if not tested:
        return line
    return f"{line[:-1]} {tested}" + ("" if tested.endswith(".") else ".") + ")"


# --- the claim's test (help.claim_test, WP8.43) ----------------------------------------------------------

TEST_WHERE = {"goal": "goal", "side_goal": "side goal", "place_note": "note on this place", "entry": "memory entry"}
"""How the offer names the text a claim is in."""
TEST_QUOTE_CHARS = 120
"""A claim is quoted in the offer up to about this many characters."""
TEST_OFFER = ('{whose} says "{quote}". The game has not shown that: {what}, and {reached}. Send {{"test": 1}} '
              '{when} to be walked toward it now, or send your own actions.')
"""The closed question a claim's test is offered with, at the end of the Notice section. It quotes the claim,
says what the game showed there and has not shown, and offers the action; it never says the claim is false and
never where an exit not used leads."""
TEST_UNAVAILABLE_TEXT = ('The test action is offered only for a few turns after a notice about being stuck names '
                         'one of your claims, so nothing was done for it.')
"""Added by the loop to the feedback of a test sent with no offer open."""
TEST_AGAIN_TEXT = 'The test is still offered: once you can move again, send {"test": 1} to go on with it.'
"""Added by the loop to the feedback of a test that walked and was stopped on the way (a battle, a message)."""


def claim_test_offer_text(where: str, key: str, text: str, what: str, reached: str, turns_left: int) -> str:
    """The sentence of an open offer (``TEST_OFFER``): ``where`` is the claim's kind (``Claim.where``), ``key``
    an entry's name, ``text`` what the claim says; ``what`` and ``reached`` the adapter's clauses."""
    quote = _cut(" ".join(text.split()), TEST_QUOTE_CHARS)
    whose = f'Your {TEST_WHERE.get(where, "note")}' + (f' "{key}"' if where == "entry" else "")
    when = ("on this turn" if turns_left <= 0 else "on this turn or the next one" if turns_left == 1
            else f"on this turn or one of the next {turns_left}")
    return TEST_OFFER.format(whose=whose, quote=quote, what=what.rstrip(". "), reached=reached.rstrip(". "),
                             when=when)


def _cut(text: str, chars: int) -> str:
    if len(text) <= chars:
        return text
    cut = text[:chars].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + "..."


@dataclass(frozen=True)
class ClaimCandidate:
    """A negative route claim the knowledge base holds, as the claim's test may offer it."""
    where: str
    """``goal``, ``side_goal``, ``place_note`` or ``entry`` (as ``Claim.where``)."""
    key: str
    """The goal's text, the entry's name, the note's text: what a test's result is kept under."""
    text: str
    """What is asked about (an entry: its name and text)."""
    claim: str
    """What the offer quotes (an entry: its text)."""
    written: str | None = None
    about: str | None = None

    @property
    def identity(self) -> str:
        """What its offer, its cooldown and its test's result are kept under (``claim_identity``)."""
        return claim_identity(self.where, self.key, self.text, self.written)


def claim_identity(where: str | None, key: str | None, text: str | None, written: str | None) -> str:
    """One claim as a string (WP8.49): where it is (goal, side goal, place note, entry), its key (an entry's
    name), its words and the place it was written in. An offer, its cooldown and what a test showed are bound
    to it, so an entry rewritten under the same name with another claim, or a note on another place with the
    same words, is a claim of its own: the old result is never shown under the new words."""
    return json.dumps([where or "", key or "", " ".join(str(text or "").split()), written or None],
                      ensure_ascii=False)


def candidates_for_test(knowledge: Any, place: str | None, *, side_goals: bool = True,
                        place_notes: bool = True) -> list[ClaimCandidate]:
    """The texts of the knowledge base that hold a negative route claim, in the order a test is offered for
    them: the goals, the side goals, the notes on ``place``, then the memory entries, last written first.
    Only from what the prompt can show (WP8.49): the side goals only with ``side_goals`` (the switch), the
    notes only with ``place_notes``; a memory saved while a switch was on keeps them, unseen."""
    out: list[ClaimCandidate] = []
    lists = [("goal", getattr(knowledge, "goals", ()), knowledge.goal_stamp)]
    if side_goals:
        lists.append(("side_goal", getattr(knowledge, "side_goals", ()), knowledge.side_goal_stamp))
    for where, goals, stamp_of in lists:
        for g in goals:
            if negative_cue(g):
                stamp = stamp_of(g)
                out.append(ClaimCandidate(where, g, g, g, stamp.place if stamp else None,
                                         stamp.about if stamp else None))
    notes = knowledge.place_notes(place) if place_notes and place is not None and hasattr(knowledge, "place_notes") \
        else ()
    for n in notes:
        if negative_cue(n.text):
            out.append(ClaimCandidate("place_note", n.text, n.text, n.text, place, place))
    entries = sorted(getattr(knowledge, "entries", ()), key=lambda e: -(e.changed or 0))
    for e in entries:
        text = f"{e.name}: {e.text}"
        if negative_cue(text):
            out.append(ClaimCandidate("entry", e.name, text, e.text, e.place, None))
    return out
