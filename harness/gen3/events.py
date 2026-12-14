"""The event log (WP7.27): moments the game's own state changed, with the words the game showed.

Models do not keep what the game asked of them. The Viridian Mart clerk's request goes by in one
turn and the turn history shows ten turns; afterwards nothing says it happened but a key item in
the bag. ``EventLog`` keeps such moments and ``EventLog.text()`` gives at most ``SHOWN`` of them, what
the player was asked or told and items still held before history (WP7.28, see ``text``), for
``Observation.events_text`` (shown by the core under the ``event_log`` switch, logged always).

What is an event. Every settled reading of the game (the adapter's reading listener, the same
readings the exploration memory and the battle watch get) is compared with the previous one, from
RAM only (rule 7):

- a kind of item entering or leaving the bag ("the bag gained Oak's Parcel", "the bag no longer
  holds Potion", in the facts block's names); quantities alone are not events;
- the party growing ("Charmander joined your party"), a member leaving it, or a member's species
  changing ("your Charmander is now Charmeleon");
- a badge (``FLAG_BADGE01_GET`` .. ``FLAG_BADGE08_GET``);
- the end of a battle that was lost, or of a battle with a trainer that was won ("you won a battle
  with a trainer"); a wild battle won, run from or caught is not an event (a catch is, as the party
  growing); the old man's demonstration is never one. A loss says, from the battle's readings, what
  it was against and which of the player's Pokémon fainted in it, and is placed where the battle was,
  not where the white out took the player (WP7.28): "Route 1: you lost a battle against a wild
  Rattata Lv 3: your Charmander and Pidgey fainted" (a trainer's: "against a trainer's Pidgey Lv 9
  and Rattata Lv 8"; up to three foes in the order met);
- a milestone that has no fact of its own above, the first time it holds: reaching Viridian City or
  Pewter City, the Pokédex (``milestones.py``); not leaving the house since WP7.28;
- with none of the above, a story flag or var changing (the progress tokens' flags and vars:
  non-temporary flags, vars that are neither map-local nor step counters; not the quest log's
  bookkeeping, ``_BOOKKEEPING``) at a reading where the player is not free, in a scene that showed
  text: a scene that played, such as Oak stopping the player in the grass ("a scene played").
  Changes read while the player is free (a map's first visit, a step's trigger) or with no text
  are no event (``quiet``, for replay studies), nor is a scene in which only a field move's own flag changed
  (Strength, Flash; WP7.80, ``_field_scene``). Each event's ``debug`` names every flag and var
  that changed with it (pret names), for the log only.

Never an event: position, map changes (other than the milestones), HP, PP, money, experience,
levels, the quantities in the bag.

Scenes. A change found while the last event is still open and no reading since its change found
the player free joins that event, so Oak's Pokédex scene (the parcel leaves the bag, the Pokédex,
five POKé BALLS) is one event with several facts. An event collects the words of the acts since the
last act that ended with the player free (at most ``BEFORE_ACTS``), and of the acts after it until
one ends with the player free (at most ``AFTER_ACTS`` more), because a model that presses A box by
box spreads one scene over several turns (the parcel scene takes five).

The words kept. The scene's boxes (``ActResult.seen_text`` of each act plus the box on screen when
the act ended) are cut to about ``QUOTE_TOKENS`` tokens by ``quote``: boxes that ask or tell the
player something first, then the box on screen at the change and the one before it, then their
neighbours. See ``quote`` for why, from the scenes of real runs.

The clock. The adapter cannot know the core's turn numbers (skipped turns call no ``act``), so an
event's time is the act clock (``begin_act``, one per ``act``) and is shown as "N turns ago": the
last turn is "1 turn ago". Over a run with skipped turns it undercounts by the skipped turns since.

What the game last asked (WP7.30, ``asked_text``, for ``Observation.asked_text``): the newest event
whose words ask or tell the player to do something (``_ASKS``), while it still stands by RAM (an item
handed over with it still in the bag; otherwise no newer request and no event ``LAPSE_ACTS`` or more
acts after it). Items paid for in the scene (the money fell) are ``Event.bought`` and hand nothing
over, so "Please come again!" after a purchase is no request.

State for a checkpoint (``to_json`` / ``load_json``): the events, the act clock, the milestones
already reported and the boxes since the player was last free. A checkpoint load forgets the previous
reading (the jump is not a change), adds the saved events to the live ones (a union by act and facts,
like the exploration memory), and keeps the saved game's last event open if it was (the loaded game is
in that scene). Nothing here steps the emulator.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping

from harness.gen3.actions import box_text
from harness.gen3.mode import is_demonstration
from harness.gen3.party import EGG_WORDS as EGG, STATE_OK
from harness.gen3.reader import (_NOISY_VARS, NUM_FLAG_BYTES, SB1_FLAGS, SB1_VARS, TEMP_FLAGS_END, VARS_COUNT,
                                 VARS_START)

SHOWN = 6
"""Events shown in ``text``."""
KEPT = 40
"""Events kept in the state (older ones drop)."""
AFTER_ACTS = 8
"""Acts after the change whose text still joins an open event, when the player is not free sooner."""
BEFORE_ACTS = 5
"""Acts before the change (since the last free moment) whose text joins the event."""
QUOTE_TOKENS = 60
"""About how many tokens of the game's words an event keeps."""
TEXT_TOKENS = 250
"""About how many tokens ``text`` may take; older events lose their quote first."""
SHORT_QUOTE_TOKENS = 25
"""The quote of an older event when the whole list would be over ``TEXT_TOKENS``."""
HISTORY_QUOTE_TOKENS = 12
"""The quote of an event that asks nothing and gained nothing still held, when it is not the latest
(WP7.28): about one box, the one that says how a battle ended when there is one."""
ASKED_QUOTE_TOKENS = 35
"""About how many tokens of the game's words ``asked_text`` keeps: the asking box and those before it."""
LAPSE_ACTS = 3
"""A request that handed nothing over lapses at the first event this many acts or more after it
(``asked_text``). In the replays of three runs Oak's "Here, come with me!" was followed by the starter
joining the party 3, 5 and 6 acts later and by the rival battle 10 to 15 acts later; at 3 it ends with
the starter, and an event that is part of the same scene a turn or two later does not end it."""

BADGES = ("BOULDER BADGE", "CASCADE BADGE", "THUNDER BADGE", "RAINBOW BADGE", "SOUL BADGE",
          "MARSH BADGE", "VOLCANO BADGE", "EARTH BADGE")
"""The badges by ``FLAG_BADGE01_GET`` .. ``FLAG_BADGE08_GET`` (include/constants/flags.h), as the
game names them (data/text: "received the BOULDER BADGE")."""

MILESTONE_FACTS = {
    "reached_viridian_city": ("Viridian City", "you reached Viridian City for the first time"),
    "reached_pewter_city": ("Pewter City", "you reached Pewter City for the first time"),
    "pokedex_obtained": ("", "you received the POKéDEX"),
}
"""Milestones with no other fact that says they happened (the starter joins the party, the parcel
enters the bag, a badge is a badge, the rival battle is a battle with a trainer), each with the
start of the location label it needs: a place milestone also holds when a later one does (a badge
makes Pewter City and Viridian City "reached"), and it is told only from inside the place. Leaving
the house is not an event since WP7.28: in the Nov 30 Gemma 4 26B run "you left your house for the
first time" was the whole event log for 190 turns, and it tells nothing a model can use."""

LEFT_HOUSE = "you left your house for the first time"
"""The fact of the left-house event before WP7.28: such an event in a saved log is never shown."""

FACT_SCENE = "a scene played"
_GAINED, _LOST_ITEM = "the bag gained ", "the bag no longer holds "

_FREE = frozenset({"free"})
_BOOKKEEPING = re.compile(r"^[+-]?(FLAG_SYS_QL_|VAR_QL|VAR_QUEST_LOG_)")
"""Flags and vars the quest log (the "Previously on your quest" replay) keeps on every door and
battle (include/constants/flags.h, vars.h): never a scene."""
_REQUEST = re.compile(r"\b(please|can i get you|can you|will you|would you|i want you|i have a request"
                      r"|take (it|this|these|them)|bring|deliver|come with me|come here|go on|get moving|don't go"
                      r"|go to|visit|you must|you should|you have to|you need|make sure)\b", re.IGNORECASE)
"""Words of a box that asks or tells the player something (``quote``'s first rank)."""
_FIELD_ASK = re.compile(r"\bwould you like to (?:use [A-Z][A-Z ]*|surf|cut it)\s*\?", re.IGNORECASE)
"""A field move's own question ("Would you like to use STRENGTH?", "Would you like to SURF?", "Would you like to CUT
it?": data/scripts/field_moves.inc, data/text/surf.inc): no request (WP7.80)."""
_FIELD_FLAGS = frozenset({"FLAG_SYS_USE_STRENGTH", "FLAG_SYS_FLASH_ACTIVE"})
"""The flags a field move sets while its messages show (Strength, Flash); every map load clears them. Cut, Rock Smash,
Surf and Waterfall set none."""


def _requests(text: str) -> bool:
    """A box asks or tells the player something (``_REQUEST``), a field move's question left out (``_FIELD_ASK``)."""
    return bool(_REQUEST.search(_FIELD_ASK.sub(" ", text)))


def _field_scene(debug: Mapping[str, Any]) -> bool:
    """A scene in which nothing of the story changed but a field move's flag: no event (WP7.80). Until then each
    Strength was "a scene played" whose question ranked as a request: in GPT-6.1 Terra's game three of them, 236 to
    1,185 turns old, held half of the list at T23425 while the Mewtwo caught 64 turns before had left it."""
    changed = [n for n in (*(debug.get("flags") or ()), *(debug.get("vars") or ())) if not _BOOKKEEPING.search(n)]
    return bool(changed) and all(n.lstrip("+-") in _FIELD_FLAGS for n in changed)


_ASKS = re.compile(
    r"\b(can i get you to|could you|would you please|will you please|i want you|i'd like you to|i would like you to"
    r"|i need you to|i have a request|i'm counting on you|come with me|come see|see me|get moving)\b"
    r"|(?:^|[.!?…]\s+|^[A-Z][A-Z .'é]*:\s+|\b(?:here|now|so|ok|okay|well|oh|wait|then|please|just),?\s+)"
    r"(please\b(?!,?\s+(come again|feel free))"
    r"|take\b[^.!?…]*\bto\b"
    r"|(go|come|bring|deliver|visit|return|head|hurry|follow|find|show|meet)\b(?!,?\s+(on|again|in|back|care)\b)(?!\s*!))",
    re.IGNORECASE)
"""A box that asks or tells the player to do something beyond it (``asked_text``): a request addressed
to the player ("Can I get you to take it to him?", "So, I want you two to fulfill my dream for me.",
"Get moving, you two.", "Here, come with me!", "Please, visit us in VIRIDIAN CITY.") or a sentence
that starts with an imperative of going, bringing or meeting ("take" only with "to": "Take this with
you." hands something over and asks nothing). Not asks: advice ("you should", "you must", "you
need"), offers ("Would you like...?", "How many would you like?"), farewells ("Please come again!",
"Take care!"), a battle's "Go! SQUIRTLE!" and "Come back!", "Go on, choose!". Stricter than
``_REQUEST`` (which ranks boxes for the event list's quotes). Words of the language, not of a game: no
scene or person is named."""
_OWN_MOVING = re.compile(r"\b(?:i|we)(?:'d|'ll|'ve|'m|'re)?(?:\s+[a-z']+){0,3}\s+get moving\b", re.IGNORECASE)
""""Get moving" said of the speaker ("I better get moving! Bye!", "I've got to get moving."): the speaker
leaving, not a request (WP7.56). In Qwen 4 35B's game of Dec 6, 2026 the Cerulean Rocket's parting line,
after he handed TM28 back, was the asked line on every prompt for 1,500 turns, and the goal menu offered
'Do what you were asked in Cerulean City: "Bye!"', which the model took (T7151)."""


_NOT_MORE = r"(?!(?:to|and|then|so|until|before|when|if|for|at|in|on)\b)"
_GIFT = re.compile(
    r"^(?:[A-Z][A-Z .'é]*:\s+)?"
    r"(?:(?:here|now|so|ok|okay|well|oh|wait|then|just),?\s+)*"
    r"(?:please,?\s+)?"
    r"(?:(?:take|have|accept|keep)|(?:i|we)(?:'d| would)? (?:want|like) you to (?:have|take|keep|accept))"
    r"\s+(?:one|this|these|that|it|them|some|any|a|an|the)\b"
    rf"(?:\s+{_NOT_MORE}[\w'é]+){{0,3}}"
    r"(?:\s*,?\s*too|\s+with you|\s+for yourself)?[\s.!?…]*$", re.IGNORECASE)
"""A sentence that only offers the player something for themselves: "Please, take one!", "Here, take this,
too.", "I want you to have this!" (WP7.58). The object is a few words with nothing after it that names
where it goes or what to do ("take it to him", "take this and deliver it", "take this to the BIKE SHOP"
are errands). In the Dec 6, 2026 runs the Vermilion Pokémon Center's "Please, take one!" (a VS SEEKER)
was the asked line on about 730 prompts and the goal menu made it goal 1. Words of the language, no item
named."""


def _without_gifts(text: str) -> str:
    """``text`` with its gift sentences (``_GIFT``) taken out."""
    parts = re.split(r"(?<=[.!?…])\s+", text)
    if len(parts) == 1 and not _GIFT.match(text):
        return text
    return " ".join(p for p in parts if not _GIFT.match(p))


def _asks(text: str) -> bool:
    """A box (or sentence) asks or tells the player to do something (``_ASKS``), "get moving" of the
    speaker's own leaving not counted (``_OWN_MOVING``) and an offer of something for the player alone
    not counted (``_GIFT``)."""
    return bool(_ASKS.search(_OWN_MOVING.sub(" ", _without_gifts(text))))


_CARRY = re.compile(r"\bdeliver\b|\b(?:take|bring|carry|give|hand)\b[^.!?…]*\bto\b", re.IGNORECASE)
"""An asking box that asks the player to carry something somewhere ("Can I get you to take it to him?",
"deliver this to him"): then a key item handed over in the scene holds up the request (WP8.57)."""


def _fold(text: str) -> str:
    """Casefolded and without accents, curly apostrophes straight ("OAK’S PARCEL" -> "oak's parcel")."""
    plain = unicodedata.normalize("NFKD", text.replace("’", "'").replace("‘", "'"))
    return "".join(c for c in plain if not unicodedata.combining(c)).casefold()


def _names_item(folded_box: str, item: str) -> bool:
    """Whether a box (already ``_fold``-ed) names ``item`` by its whole name ("this METEORITE")."""
    name = _fold(item).strip()
    return bool(name) and re.search(rf"(?<![\w']){re.escape(name)}(?![\w'])", folded_box) is not None


_OUTCOME = re.compile(r"\b(defeated|out of usable|whited out|blacked out)\b", re.IGNORECASE)
"""Words of a box that says how a battle ended and against whom ("Player defeated RIVAL BLUE!")."""


def _tokens(text: str) -> int:
    return -(-len(text) // 4)


def _ago(now: int, act: int) -> str:
    ago = max(1, now - act + 1)
    return "1 turn ago" if ago == 1 else f"{ago} turns ago"


@dataclass
class Event:
    act: int
    """The act clock when it happened (``EventLog.acts``)."""
    place: str
    """The location label where it happened."""
    facts: list[str]
    """What changed, as plain facts in RAM's words, in the order found."""
    kinds: list[str]
    """The kinds of the facts (``item_gained``, ``item_lost``, ``party``, ``left_party``,
    ``species``, ``badge``, ``lost``, ``trainer``, ``milestone``, ``scene``), for tests and logs."""
    texts: list[str] = field(default_factory=list)
    """The scene's boxes, in order."""
    anchor: str | None = None
    """The box on screen when the (first) change was found."""
    open: bool = True
    """Still collecting the scene's text."""
    after: int = 0
    """Acts ended since the change while open."""
    free_seen: bool = False
    """The player was free at a reading since the change: the scene is over, a later change is a new
    event, and the event closes when the act ends (``open`` is still set until then, so the rest of the
    act's words are kept)."""
    debug: dict[str, Any] = field(default_factory=dict)
    """Flags and vars that changed (by name), for the log."""
    bought: list[str] = field(default_factory=list)
    """Items of ``the bag gained`` facts that were paid for: the money fell in the same scene (WP7.30).
    A bought item was not handed over, so it holds up no request (``EventLog.asked``)."""
    battle_texts: list[str] = field(default_factory=list)
    """Boxes of ``texts`` that were shown in a battle (WP7.61): never an asked line. In the Codex Sol game of
    Dec 8, 2026 a Goldeen caught made an event whose words were the battle's, and "Come back! Go for it,
    VENUSAUR!" was "What the game last asked of you" for 23 turns (T2476 to T2498)."""

    def to_json(self) -> dict[str, Any]:
        return {"act": self.act, "place": self.place, "facts": list(self.facts), "kinds": list(self.kinds),
                "texts": list(self.texts), "anchor": self.anchor, "open": self.open, "after": self.after,
                **({"free_seen": True} if self.free_seen else {}),
                **({"debug": self.debug} if self.debug else {}), **({"bought": list(self.bought)} if self.bought else {}),
                **({"battle_texts": list(self.battle_texts)} if self.battle_texts else {})}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "Event":
        return cls(act=int(d["act"]), place=str(d.get("place") or ""), facts=list(d.get("facts") or ()),
                   kinds=list(d.get("kinds") or ()), texts=list(d.get("texts") or ()), anchor=d.get("anchor"),
                   open=bool(d.get("open", False)), after=int(d.get("after", 0)), free_seen=bool(d.get("free_seen", False)),
                   debug=dict(d.get("debug") or {}), bought=list(d.get("bought") or ()),
                   battle_texts=list(d.get("battle_texts") or ()))

    @property
    def handed(self) -> list[str]:
        """The items the bag gained in this event that were not paid for, in the facts' names."""
        return [f[len(_GAINED):] for f in self.facts if f.startswith(_GAINED) and f[len(_GAINED):] not in self.bought]

    def key(self) -> tuple:
        return (self.act, tuple(self.facts))

    @property
    def quote(self) -> str:
        return quote(self.texts, self.anchor)

    def line(self, now: int, quote_tokens: int | None = QUOTE_TOKENS, facts: list[str] | None = None) -> str:
        """``- 5 turns ago, <place>: <facts>. "<quote>"``; ``facts`` in place of the event's own (a
        fact with words added, ``EventLog.text``)."""
        when = _ago(now, self.act)
        facts = "; ".join(self.facts if facts is None else facts)
        line = f"- {when}, {self.place}: {facts}."
        if quote_tokens:
            q = quote(self.texts, self.anchor, quote_tokens)
            if q:
                line += f' "{q}"'
        return line


@dataclass
class _Base:
    """What one reading showed that events are found from."""
    items: dict[int, str]
    party: dict[int, str] | None
    """By personality: the species name, ``EGG`` for an egg (WP2.30); None when a slot could not be read."""
    badges: tuple[bool, ...]
    flags: bytes
    vars: bytes
    money: int | None = None
    case: frozenset[str] = frozenset()
    """The names of the items held in the TM Case pocket (TMs and HMs)."""


def _flat(text: str) -> str:
    return " ".join(text.split())


def _and(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + f" and {words[-1]}"


def _lost_fact(b: dict[str, Any]) -> str:
    """``you lost a battle against a wild Pidgey Lv 3: your Charmander fainted`` from what the battle's
    readings showed (``EventLog._watch_battle``); "you lost a battle" when they showed nothing.

    A trainer is named as the battle text names them when the battle's readings gave a name (WP7.74:
    "you lost a battle against ELITE FOUR LORELEI (Dewgong Lv 52, Cloyster Lv 51, Slowbro Lv 52 and Lapras
    Lv 54 met; Lapras Lv 54 was on the field at the end)"). Until Dec 12, 2026 only the first three foes
    met were named, and Terra's loss to Lorelei's fourth, Lapras, read as a loss to the three it beat."""
    fact = "you lost a battle"
    foes = b.get("foes") or []
    field = [f for f in b.get("field") or [] if f in foes] if len(foes) > 1 else []
    at_end = f"{_and(field)} {'was' if len(field) == 1 else 'were'} on the field at the end" if field else ""
    name = b.get("name") if b.get("trainer") else None
    if name:
        fact += f" against {name}"
        if foes:
            fact += f" ({_and(foes[:6])} met" + (f"; {at_end})" if at_end else ")")
    elif foes:
        fact += f" against {'a trainer' if b.get('trainer') else 'a wild'}"
        fact += ("'s " if b.get("trainer") else " ") + _and(foes[:6])
        if at_end:
            fact += f" ({at_end})"
    fainted = b.get("fainted") or []
    if fainted:
        fact += f": your {_and(fainted[:6])} fainted"
    return fact


def _caught_fact(b: dict[str, Any], party: dict[int, str] | None) -> str | None:
    """"you caught a wild Moltres Lv 50, which was sent to the PC because your party was full" for a battle that
    ended in a catch whose Pokémon is not in the party after it (WP7.75: Terra T14668, the Moltres caught with the
    Master Ball reached no event, only "the bag no longer holds Master Ball"). A catch that joined the party is the
    party's fact ("X joined your party"); None then, or when the foe is not known."""
    met = b.get("met") or []
    if not met:
        return None
    name, _, who = met[-1].partition("#")
    if party is None or (who.isdigit() and int(who) in party):
        return None
    return f"you caught a wild {name}, which was sent to the PC because your party was full"


_BATTLE_ONLY = frozenset({"lost", "trainer"})


def _boxes(texts: Iterable[str]) -> list[str]:
    """The scene's boxes, flattened, with a box repeated at once kept once."""
    out: list[str] = []
    for t in texts:
        f = _flat(t)
        if f and (not out or out[-1] != f):
            out.append(f)
    return out


_COME_ALONG = re.compile(r"\bcome with me\b\s*[.!]?", re.IGNORECASE)
"""Being asked along ("I know! Here, come with me!"): when more of the same scene follows, the scene itself took the
player along before they could move again, so nothing is left to do (item 136). In the eight small-model games of Dec 14,
2026 it stayed the asked line after Oak had led the player to the lab, on up to 240 turns (the starter joins the party
fewer than ``LAPSE_ACTS`` acts later, so it did not lapse either), and the goal menu made it goal 1 three times."""


def _asking_box(e: Event) -> int | None:
    """The index in ``_boxes(e.texts)`` of the latest box that asks or tells the player to do something
    (``_ASKS``), or None when the event is no request (``EventLog.asked_text``)."""
    if not e.kinds or set(e.kinds) <= _BATTLE_ONLY or e.facts == [LEFT_HOUSE]:
        return None
    if set(e.kinds) == {"item_gained"} and not e.handed:      # only bought
        return None
    boxes = _boxes(e.texts)
    after = next((i for i in range(len(boxes) - 1, -1, -1) if _OUTCOME.search(boxes[i])), -1)
    in_battle = {_flat(t) for t in e.battle_texts}
    last = len(boxes) - 1
    # what was said before a battle ("Fine, then! Show me your best!") was answered by the battle; a battle's
    # own messages ("Go for it, VENUSAUR!") ask nothing of the player (WP7.61)
    return next((i for i in range(last, after, -1) if boxes[i] not in in_battle
                 and _asks(_COME_ALONG.sub(" ", boxes[i]) if i < last else boxes[i])), None)


def _asked_quote(e: Event, budget: int | None = None) -> str:
    """The asking box and the boxes just before it, while they fit in ``budget`` tokens (the box alone,
    cut to its last sentences, when it does not fit by itself)."""
    budget = ASKED_QUOTE_TOKENS if budget is None else budget
    boxes = _boxes(e.texts)
    i = _asking_box(e)
    if i is None:
        return ""
    if _tokens(boxes[i]) > budget:
        return _tail(boxes[i], budget)
    taken, used = [boxes[i]], _tokens(boxes[i])
    for j in range(i - 1, -1, -1):
        cost = _tokens(boxes[j]) + 1
        if used + cost > budget:
            break
        taken.insert(0, boxes[j])
        used += cost
    return " ".join(taken)


def quote(texts: Iterable[str], anchor: str | None = None, budget: int = QUOTE_TOKENS) -> str:
    """The scene's words, cut to about ``budget`` tokens, in the order shown.

    Boxes are ranked: first the boxes that say how a battle ended (``_OUTCOME``: "Player defeated
    RIVAL BLUE!") and every box that asks or tells the player something ("Can I get you to take it to
    him?", "So, I want you two to fulfill my dream for me.", "Here, come with me!": ``_REQUEST``),
    latest first; then the box on screen when the change was found (``anchor``) and the one before
    it (the last box when there is none of these); then, while there is room, the boxes next to
    those taken, the one before first. Boxes are taken in rank order while
    they fit and shown in the order the game showed them, with "..." where boxes were left out. A
    box longer than the whole budget is cut to its last sentences.

    Why not a plain window: in the Mart the request comes just before the parcel enters the bag, but
    in Oak's Pokédex scene the request ("So, I want you two to fulfill my dream for me.") comes ten
    boxes after the parcel leaves it and the scene is about 300 tokens, and in the grass Oak's "Here,
    come with me!" comes at the start of a scene whose story var changes in the lab."""
    boxes: list[str] = []
    for t in texts:
        f = _flat(t)
        if f and (not boxes or boxes[-1] != f):
            boxes.append(f)
    if not boxes:
        return ""
    a = None
    if anchor:
        fa = _flat(anchor)
        for i in range(len(boxes) - 1, -1, -1):
            if boxes[i] == fa or boxes[i].startswith(fa) or fa.startswith(boxes[i]):
                a = i
                break
    latest = range(len(boxes) - 1, -1, -1)
    rank: list[int] = [i for i in latest if _OUTCOME.search(boxes[i])]
    rank += [i for i in latest if _requests(boxes[i])]
    if a is not None:
        rank += [a, a - 1]
    if not rank:
        rank = [len(boxes) - 1]
    chosen: set[int] = set()
    used = 0

    def take(order) -> None:
        nonlocal used
        for i in order:
            if i < 0 or i >= len(boxes) or i in chosen:
                continue
            cost = _tokens(boxes[i]) + 1
            if used + cost > budget:
                if not chosen:          # one box over the whole budget: its end
                    boxes[i] = _tail(boxes[i], budget)
                    chosen.add(i)
                    used = budget
                continue
            chosen.add(i)
            used += cost

    take(rank)
    for _ in range(len(boxes)):         # room left: the box before each chosen one, then after it
        before = len(chosen)
        take(sorted({i - 1 for i in chosen} - chosen, reverse=True))
        take(sorted({i + 1 for i in chosen} - chosen, reverse=True))
        if len(chosen) == before:
            break
    out: list[str] = []
    prev = None
    for i in sorted(chosen):
        if prev is not None and i != prev + 1:
            out.append("...")
        elif prev is None and i != 0 and not boxes[i].startswith("..."):
            out.append("...")
        out.append(boxes[i])
        prev = i
    if prev is not None and prev != len(boxes) - 1:
        out.append("...")
    return " ".join(out)


def _tail(text: str, budget: int) -> str:
    """The last sentences of ``text`` that fit ``budget`` tokens (at least the last words)."""
    parts = re.split(r"(?<=[.!?…])\s+", text)
    out: list[str] = []
    for p in reversed(parts):
        if _tokens(" ".join([p] + out)) > budget:
            break
        out.insert(0, p)
    if not out:
        cut = text[-budget * 4:]        # from a whole word on: "...o you want to give a nickname" (WP8.59)
        return "... " + (cut if len(cut) == len(text) or text[-budget * 4 - 1].isspace() else
                         cut.partition(" ")[2] or cut).lstrip()
    return " ".join(out)


class EventLog:
    """See the module docstring."""

    def __init__(self) -> None:
        self.acts = 0
        self.events: list[Event] = []
        self.milestones: set[str] = set()
        """Milestones already true (reported or there from the start)."""
        self._base: _Base | None = None
        self._recent: list[tuple[int, list[str]]] = []
        """(act, boxes) of the acts since the last free moment (at most ``BEFORE_ACTS``)."""
        self._battle: dict[str, Any] | None = None
        self._box: str | None = None
        """The box on screen at the last reading."""
        self._said_in_battle: set[str] = set()
        """Boxes of the acts since the player was last free that were shown in a battle (WP7.61)."""
        self._free = True
        """The player was free to walk at the last reading."""
        self._scene: dict[str, Any] | None = None
        """Flags or vars that changed in this act with no other fact: (place, anchor, debug), made an
        event at ``end_act`` if the scene showed text."""
        self.quiet: list[dict[str, Any]] = []
        """Flag and var changes that made no event (for replay studies; never saved)."""
        self._to_use: set[str] = set()
        """Names of items seen in the TM Case pocket at any reading (never saved: a TM handed over is
        in the case while it is held, and one no longer held holds up nothing). Such an item is kept
        to teach a move, never to deliver, so it holds up no request (``asked``, WP7.56)."""
        self._keys: set[str] = set()
        """Names of items seen in the Key Items pocket at any reading (never saved, like ``_to_use``). Only
        such an item holds up a request: Oak's Parcel, a ticket, the Tea. Poké Balls or a Potion handed over
        are given to be used, so with them a request lapses as one that handed nothing over (Dec 8, 2026:
        in the Codex Sol game Oak's "Get moving, you two." with the Poké Balls stood on 330 prompts).
        Saved since WP7.73 (``keys`` in the sidecar; older sidecars load without it)."""
        self._plain: set[str] = set()
        """Names of items seen in a pocket other than Key Items and the TM Case (saved as ``plain``, WP7.73):
        such an item holds up no request even when the asking box names it."""
        self._field_act = 0
        """The act of the latest field-move scene a loaded sidecar held as an event (WP7.80, ``load_json``)."""

    def reset(self) -> None:
        self.__init__()

    def forget_reading(self) -> None:
        """The game jumped (a state was loaded): the next reading is the new base, not a change."""
        self._base = None
        self._battle = None
        self._recent = []
        self._box = None
        self._said_in_battle = set()
        self._free = True
        self._scene = None
        for e in self.events:
            e.open = False

    # --- readings -------------------------------------------------------------------

    def see(self, facts, flags: bytes | None, vars_: bytes | None, profile=None,
            trainer: Callable[[], str | None] | None = None) -> list[Event]:
        """One settled reading. Returns the events this reading opened (a change joining an open
        event returns that event). ``flags`` / ``vars_`` are the save block's raw flag and var bytes
        read at the same frame (``read_story_bytes``). ``trainer``, asked once per trainer battle, gives
        the trainer's name as the battle text writes it (``LEADER BROCK``), for the fact of a lost battle."""
        self._trainer = trainer
        was = self._base.money if self._base is not None else None
        out = self._see(facts, flags, vars_, profile)
        now = self._base.money if self._base is not None else None
        if was is not None and now is not None and now < was and self.events and self.events[-1].open \
                and not self.events[-1].free_seen:
            e = self.events[-1]         # paid for in this scene: what the bag gained was bought
            e.bought = [f[len(_GAINED):] for f in e.facts if f.startswith(_GAINED)]
        if self._free:
            for e in self.events:
                if e.open:
                    e.free_seen = True
        return out

    def _see(self, facts, flags, vars_, profile) -> list[Event]:
        ms = facts.mode_state
        if ms.text is None:
            self._box = None
        elif not ms.text_printing:
            self._box = box_text(ms)
            if facts.mode == "battle" and self._box:
                self._said_in_battle.add(self._box)
        self._free = facts.mode == "overworld" and ms.detail in _FREE and ms.text is None
        found: list[tuple[str, str]] = []
        dbg: dict[str, Any] = {}
        # battles
        lost_at = None
        caught_in = None
        if facts.mode == "battle":
            if self._battle is None:
                self._battle = {"trainer": False, "demo": False, "place": facts.location, "foes": [], "hp": {},
                                "fainted": []}
            b = self._battle
            if is_demonstration(ms):
                b["demo"] = True
            elif facts.battle is not None and facts.battle.is_trainer:
                b["trainer"] = True
                if "name" not in b and getattr(self, "_trainer", None) is not None:
                    try:
                        b["name"] = self._trainer()
                    except Exception:  # noqa: BLE001 - a name is a nicety
                        b["name"] = None
            self._watch_battle(b, facts)
        elif self._battle is not None:
            b, self._battle = self._battle, None
            outcome = facts.snapshot.last_battle_outcome
            if not b["demo"]:
                if outcome == "lost":
                    found.append(("lost", _lost_fact(b)))
                    lost_at = b.get("place")
                elif b["trainer"] and outcome == "won":
                    found.append(("trainer", "you won a battle with a trainer"))
                elif outcome == "caught":
                    caught_in = b
        base = self._read(facts, flags, vars_)
        if caught_in is not None:
            caught = _caught_fact(caught_in, base.party)
            if caught:
                found.append(("caught", caught))
        old = self._base
        if old is None:
            self.milestones |= set(facts.milestones_now)
        else:
            for iid, name in base.items.items():
                if iid not in old.items:
                    found.append(("item_gained", f"the bag gained {name}"))
            for iid, name in old.items.items():
                if iid not in base.items:
                    found.append(("item_lost", f"the bag no longer holds {name}"))
            if base.party is not None and old.party is not None:
                for p, species in base.party.items():
                    if p not in old.party:
                        found.append(("party", f"{species} joined your party"))
                    elif old.party[p] == species:
                        continue
                    elif old.party[p] == EGG:         # WP2.30
                        found.append(("species", f"your Egg hatched into {species}"))
                    else:
                        found.append(("species", f"your {old.party[p]} is now {species}"))
                for p, species in old.party.items():
                    if p not in base.party:
                        found.append(("left_party", f"{species} left your party"))
            for i, (was, now) in enumerate(zip(old.badges, base.badges)):
                if now and not was and i < len(BADGES):
                    found.append(("badge", f"you received the {BADGES[i]}"))
            for name in sorted(set(facts.milestones_now) - self.milestones):
                self.milestones.add(name)
                place, fact = MILESTONE_FACTS.get(name, (None, None))
                if fact is not None and facts.location.startswith(place):
                    found.append(("milestone", fact))
                dbg.setdefault("milestones", []).append(name)
            if base.flags and old.flags and base.flags != old.flags:
                dbg["flags"] = _changed_flags(old.flags, base.flags, profile)
            if base.vars and old.vars and base.vars != old.vars:
                dbg["vars"] = _changed_vars(old.vars, base.vars, profile)
        if base.party is None and old is not None:
            base.party = old.party
        self._base = base
        if not found:
            story = [n for n in dbg.get("flags", []) + dbg.get("vars", []) if not _BOOKKEEPING.search(n)]
            open_ = self._open()
            if not story and not dbg:
                return []
            if open_ is not None:
                for k, v in dbg.items():
                    open_.debug.setdefault(k, []).extend(v)
            elif story and not self._free:     # changed by a script that holds the player: a scene
                if self._scene is None:
                    self._scene = {"place": facts.location, "anchor": self._box, "debug": dbg}
                else:
                    for k, v in dbg.items():
                        self._scene["debug"].setdefault(k, []).extend(v)
            else:                              # a door's bookkeeping, a first visit, a step's trigger
                self.quiet.append({"act": self.acts, "place": facts.location, **dbg})
            return []
        return [self._add(found, dbg, facts, lost_at)]

    @staticmethod
    def _watch_battle(b: dict[str, Any], facts) -> None:
        """One reading in a battle: the opposing Pokémon on the field (species and level, in the order
        met) and the player's party members whose HP fell to 0 in it (a member at 0 HP from the start
        had fainted before), for the fact of a lost battle (WP7.28)."""
        if facts.battle is not None:
            field = []
            seen = b.setdefault("met", [])
            for foe in facts.battle.opponents:
                if not foe.absent and foe.species:
                    name = f"{foe.species} Lv {foe.level}"
                    # one entry per Pokémon (review #12: six Magikarp Lv 27 of one trainer are six), by personality
                    who = getattr(foe, "personality", None)
                    key = f"{name}#{who}" if isinstance(who, int) else name
                    if key not in seen:
                        seen.append(key)
                        b["foes"].append(name)
                    field.append(name)
            if field:
                b["field"] = field          # the foes on the field at the last battle reading (WP7.74)
        for mon in facts.party:
            hp = getattr(mon, "hp", None)
            if getattr(mon, "state", None) != STATE_OK or mon.species is None or hp is None:
                continue
            before = b["hp"].get(mon.personality)
            b["hp"][mon.personality] = hp
            if hp == 0 and before and mon.species not in b["fainted"]:
                b["fainted"].append(mon.species)

    def _open(self) -> Event | None:
        """The event a change joins: the last one, while it is open and its scene goes on."""
        e = self.events[-1] if self.events else None
        return e if e is not None and e.open and not e.free_seen else None

    def _add(self, found: list[tuple[str, str]], dbg: dict[str, Any], facts, place: str | None = None) -> Event:
        if self._scene is not None:     # flags that changed earlier in this scene belong to this event
            for k, v in self._scene["debug"].items():
                dbg.setdefault(k, []).extend(v)
            self._scene = None
        open_ = self._open()
        if open_ is not None:
            for kind, fact in found:
                if fact not in open_.facts:
                    open_.facts.append(fact)
                    open_.kinds.append(kind)
            if "scene" in open_.kinds:      # a fact of its own says more than "a scene played"
                i = open_.kinds.index("scene")
                del open_.kinds[i], open_.facts[i]
            for k, v in dbg.items():
                open_.debug.setdefault(k, []).extend(v)
            return open_
        ev = Event(act=self.acts, place=place or facts.location, facts=[f for _, f in found], kinds=[k for k, _ in found],
                   anchor=self._box, debug=dict(dbg))
        ev.texts = [t for _, boxes in self._recent for t in boxes]
        self.events.append(ev)
        self._trim()
        return ev

    def _read(self, facts, flags, vars_) -> _Base:
        s = facts.snapshot
        items, case, keys = {}, set(), set()
        for name, pocket in s.bag.items():
            for it in pocket:
                if it.item_id and it.quantity > 0:
                    items.setdefault(it.item_id, it.name)
                    if name == "TM Case":
                        case.add(it.name)
                    elif name == "Key Items":
                        keys.add(it.name)
                    else:
                        self._plain.add(it.name)
        party: dict[int, str] | None = {}
        for mon in facts.party:
            if mon.state == "empty":
                continue
            if mon.state != STATE_OK or mon.species is None:
                party = None
                break
            party[mon.personality] = EGG if getattr(mon, "is_egg", False) else mon.species
        if facts.mode_state is not None and facts.mode_state.debug.get("pc_box") is not None:
            party = None        # WP2.30: a Pokémon in hand is in neither place; compared once the boxes close
        money = getattr(s, "money", None)
        self._to_use |= case
        self._keys |= keys
        return _Base(items=items, party=party, badges=tuple(s.badges),
                     flags=flags or b"", vars=vars_ or b"", money=money if isinstance(money, int) else None,
                     case=frozenset(case))

    # --- acts -----------------------------------------------------------------------

    def begin_act(self) -> None:
        self.acts += 1

    def end_act(self, seen_text: Iterable[str], modes: Mapping[str, str] | None = None) -> None:
        """The act ended: its boxes (``seen_text`` and the box on screen now) join the scene, the
        events still open take them, and a free player closes them. ``modes``: seen text -> the coarse mode
        it was shown in (``Executor.last_text_modes``); a box shown in a battle is kept as such
        (``Event.battle_texts``, WP7.61)."""
        boxes = [t for t in seen_text if t]
        if modes:
            self._said_in_battle.update(t for t in boxes if modes.get(t) == "battle")
        if self._box and (not boxes or boxes[-1] != self._box):
            boxes.append(self._box)
        self._recent.append((self.acts, boxes))
        del self._recent[:-BEFORE_ACTS]
        scene, self._scene = self._scene, None
        if scene is not None:
            if any(bx for _, bx in self._recent) and not _field_scene(scene["debug"]):    # the change came with words: a scene played
                ev = Event(act=self.acts, place=scene["place"], facts=[FACT_SCENE], kinds=["scene"],
                           anchor=scene["anchor"], debug=scene["debug"])
                self.events.append(ev)
                self._trim()
            else:                                    # a trainer's flag, an item ball's, a first visit, a field move
                self.quiet.append({"act": self.acts, "place": scene["place"], **scene["debug"]})
        for ev in self.events:
            if not ev.open:
                continue
            if ev.act == self.acts:
                ev.texts = [t for _, bx in self._recent for t in bx]
            else:
                ev.texts.extend(boxes)
                ev.after += 1
            if self._said_in_battle:
                ev.battle_texts = list(dict.fromkeys(ev.battle_texts + [t for t in ev.texts
                                                                        if t in self._said_in_battle]))
            if self._free or ev.free_seen or ev.after >= AFTER_ACTS:
                ev.open = False
        if self._free:
            self._recent = []
            self._said_in_battle = set()

    # --- the text -------------------------------------------------------------------

    def text(self) -> str | None:
        """At most ``SHOWN`` events, oldest first, within about ``TEXT_TOKENS`` tokens; None when
        there is none. Which ones, and which keep their words (WP7.28):

        - An event whose only fact is ``LEFT_HOUSE`` (saved before WP7.28) is never shown.
        - An item gained and gone again is one line: the event that gained it, when that was all it
          did, is not shown, and the fact of the event that lost it says when and where it came
          ("the bag no longer holds Oak's Parcel (gained 40 turns ago in Viridian City - Mart)").
        - Ranks: 0, an event whose words ask or tell the player something (``_REQUEST``), or that
          gained an item still in the bag, or the newest catch (WP7.80, with a short quote); 1, any other event with words; 2, an event with none (a
          plain milestone such as "you reached Viridian City for the first time").
        - The latest event is always shown; the other places go to the best ranks, latest first.
        - Over ``TEXT_TOKENS``: rank 2 lines lose their words, then rank 1 lines are shortened and
          lose theirs, then rank 0 lines (not the latest) are shortened, then rank 2 and rank 1
          events are left out, and only then do rank 0 lines lose their words; oldest first each time.

        Before, the last six were shown and the oldest lost their words first: in the Nov 30 runs the
        lines that took the room were the party joining, the rival battle won and leaving the house,
        which the facts block and the team already show."""
        events = [e for e in self.events if e.facts != [LEFT_HOUSE]]
        if not events:
            return None
        held = set(self._base.items.values()) if self._base is not None else None
        facts: dict[int, list[str]] = {}            # index -> facts with words added
        folded: set[int] = set()
        for i, e in enumerate(events):
            gained = [f[len(_GAINED):] for f in e.facts if f.startswith(_GAINED)]
            for name in gained:
                j = next((j for j in range(i + 1, len(events)) if _LOST_ITEM + name in events[j].facts), None)
                if j is None:
                    continue
                if len(gained) == len(e.facts) and all(
                        any(_LOST_ITEM + n in events[k].facts for k in range(i + 1, len(events))) for n in gained):
                    later = facts.setdefault(j, list(events[j].facts))
                    # one gain folds into a loss line: a second gain of the same item before that loss (its
                    # loss between went unseen) is shown as it is (Dec 8, 2026: Potion gained at acts 21 and
                    # 211, lost at 474, crashed the Codex Astra game with a ValueError here)
                    k = next((k for k, f in enumerate(later) if f == _LOST_ITEM + name), None)
                    if k is None:
                        continue
                    later[k] += f" (gained {_ago(self.acts, e.act)} in {e.place})"
                    folded.add(i)
        rank: dict[int, int] = {}
        catch = max((i for i, e in enumerate(events) if "caught" in e.kinds), default=None)
        for i, e in enumerate(events):
            if i in folded:
                continue
            still = [f[len(_GAINED):] for f in e.facts if f.startswith(_GAINED)]
            still = [n for n in still if (held is None or n in held)
                     and not any(_LOST_ITEM + n in events[k].facts for k in range(i + 1, len(events)))]
            told = e.kinds != ["lost"] and any(_requests(_flat(t)) for t in e.texts) \
                and not any(o.place == e.place for o in events[i + 1:])
            if still or told or i == catch:
                rank[i] = 0
            elif e.quote:
                rank[i] = 1
            else:
                rank[i] = 2
        latest = len(events) - 1
        order = sorted((i for i in rank if i != latest), key=lambda i: (rank[i], -i))
        shown = sorted(order[:SHOWN - 1] + ([latest] if latest in rank else []))
        hidden = len(rank) - len(shown)
        words = {0: QUOTE_TOKENS, 1: HISTORY_QUOTE_TOKENS, 2: None}
        lines = {i: events[i].line(self.acts, QUOTE_TOKENS if i == latest else
                                    words[1] if i == catch else words[rank[i]], facts=facts.get(i)) for i in shown}
        total = sum(_tokens(x) for x in lines.values())

        def shrink(ranks, quote_tokens) -> None:
            nonlocal total
            for i in shown:
                if total <= TEXT_TOKENS:
                    return
                if i == latest or rank[i] not in ranks or i not in lines:
                    continue
                new = events[i].line(self.acts, quote_tokens, facts=facts.get(i))
                if _tokens(new) < _tokens(lines[i]):
                    total -= _tokens(lines[i]) - _tokens(new)
                    lines[i] = new

        def drop(ranks) -> None:
            nonlocal total, hidden
            for i in shown:
                if total <= TEXT_TOKENS:
                    return
                if i != latest and rank[i] in ranks and i in lines:
                    total -= _tokens(lines.pop(i))
                    hidden += 1

        shrink({2}, None)
        shrink({1}, None)
        shrink({0}, SHORT_QUOTE_TOKENS)
        drop({2})
        drop({1})
        shrink({0}, None)
        head = []
        if hidden:
            head.append(f"({hidden} other {'event is' if hidden == 1 else 'events are'} not shown.)")
        return "\n".join(head + [lines[i] for i in shown if i in lines])

    def _trim(self) -> None:
        """At most ``KEPT`` events: the oldest that asks nothing goes first, so a request that may still
        stand (``asked``) is not forgotten for the sake of history."""
        while len(self.events) > KEPT:
            i = next((i for i, e in enumerate(self.events) if _asking_box(e) is None), 0)
            del self.events[i]

    # --- what the game last asked (WP7.30) --------------------------------------------

    def asked(self) -> tuple[Event, list[str]] | None:
        """The newest request that still stands and the items handed over with it that are still in
        the bag, or None. See ``asked_text`` for the rules."""
        held = set(self._base.items.values()) if self._base is not None else None
        events = [e for e in self.events if e.facts != [LEFT_HOUSE]]
        asking = [i for i, e in enumerate(events) if _asking_box(e) is not None]
        for n in range(len(asking) - 1, -1, -1):
            i = asking[n]
            e, later, newer = events[i], events[i + 1:], [events[j] for j in asking[n + 1:]]
            handed = self._for_errand(e)
            if handed:
                still = [x for x in handed if (held is None or x in held)
                         and not any(_LOST_ITEM + x in o.facts for o in later)]
                if still and not any(self._for_errand(o) for o in newer):
                    return e, still
            elif not newer and not any(o.act >= e.act + LAPSE_ACTS for o in later) \
                    and self._field_act < e.act + LAPSE_ACTS:
                return e, []
        return None

    def _for_errand(self, e: Event) -> list[str]:
        """The items handed over in ``e`` that a request can be about: only key items (``_keys``). A TM or
        HM is given to be taught (WP7.56), a Poké Ball or a Potion to be used; with only such items the
        request is one that handed nothing over and lapses as one.

        Of the key items (WP8.57), only those the request is about: the ones its asking box names, when it
        names any ("So, can I get you to deliver this METEORITE to him?": the Meteorite, not the Tri-Pass and
        Town Map handed over in the same scene); else all of them when the box asks to carry something
        somewhere (``_CARRY``: "Can I get you to take it to him?" with Oak's Parcel); else none, since a key
        item is mostly kept for good ("Now, I have a request." with the Super Rod). In the GPT-6 Luna game
        of Dec 9 to 10, 2026 the Cinnabar request stood 2,000+ turns after the Meteorite was delivered,
        because the Tri-Pass and Town Map stayed in the bag, and the Fishing House's request stood 736+ turns
        on the Super Rod; the model made goals of both again (T19390, T21958, T22923)."""
        handed = [x for x in e.handed if x not in self._to_use]
        if not handed:
            return []
        boxes = _boxes(e.texts)
        i = _asking_box(e)
        box = _fold(boxes[i]) if i is not None else ""
        # WP7.73: the box's own words are matched over everything handed over, not only the key items
        # read in this session: after a resume the Meteorite, delivered before the save, had never been
        # read in the bag, so the request stood on the Tri-Pass and Town Map 3,249 turns later. An item
        # read in another pocket (Poké Balls, a Potion) is given to be used, named or not.
        named = [x for x in handed if _names_item(box, x) and x not in self._plain]
        if named:
            return named
        keys = [x for x in handed if x in self._keys]
        return keys if keys and _CARRY.search(box) else []

    def asked_text(self) -> str | None:
        """What the game last asked or told the player to do, while it stands, in one or two lines
        (about 60 tokens); None when nothing stands. For ``Observation.asked_text``.

        A request is an event (a change in the game's own state, see the module docstring) whose words
        hold a box that asks or tells the player to do something (``_ASKS``), unless the event is only
        the end of a battle (what was said before a battle is answered by the battle) or only items
        bought (``Event.bought``: the money fell in the same scene). Its words are the latest such box
        of the scene and the boxes before it that fit in ``ASKED_QUOTE_TOKENS``.

        Whether it still stands, from RAM:

        - When the bag gained items with it that were not paid for (the parcel), it stands while one
          of them is in the bag and no newer request also handed something over; it ends for good when
          a later event says the item left the bag (delivered, used up, tossed).
        - When nothing was handed over (Oak's "Here, come with me!"), it stands until a newer request
          exists, or until any event (an item, the party, a badge, a battle with a trainer, a
          milestone, a scene) happens ``LAPSE_ACTS`` or more acts after it.
        - Only an item seen in the Key Items pocket counts as handed over for this: a TM or HM is kept to
          be taught (WP7.56), Poké Balls or a Potion are given to be used (Dec 8, 2026), so with them the
          request lapses as one that handed nothing over. Of the key items, only those the asking box
          names, else all when it asks to carry something somewhere, else none (``_for_errand``, WP8.57):
          a key item kept for good (the Super Rod, the Tri-Pass) holds up no request, and a request whose
          named item left the bag (the Meteorite, delivered) is no longer shown.

        The newest request that still stands is shown: an item request outlives a newer request with
        no item once that one has lapsed. ``54 turns ago, in Viridian City - Mart: "...Can I get you
        to take it to him?" You were given Oak's Parcel, which is still in your bag.`` The game's
        words, the place, the time and the RAM fact; never advice. Shown in battle too, as the events
        are."""
        found = self.asked()
        if found is None:
            return None
        e, still = found
        when = _ago(self.acts, e.act)
        line = f'{when[0].upper()}{when[1:]}, in {e.place}: "{_asked_quote(e)}"'
        if still:
            line += f" You were given {_and(still)}, which {'is' if len(still) == 1 else 'are'} still in your bag."
        return line

    # --- checkpoints ----------------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        """The events (an open one with its state, so a scene saved half way goes on after a load), the
        act clock, the milestones reported, and the boxes of the acts since the player was last free
        (``recent``, WP7.30), so a request said before the save joins a change that comes after it."""
        return {"acts": self.acts, "events": [e.to_json() for e in self.events],
                "milestones": sorted(self.milestones),
                **({"recent": [[a, list(b)] for a, b in self._recent]} if self._recent else {}),
                **({"battle_said": sorted(self._said_in_battle)} if self._said_in_battle else {}),
                **({"keys": sorted(self._keys)} if self._keys else {}),
                **({"plain": sorted(self._plain)} if self._plain else {}),
                **({"field_act": self._field_act} if self._field_act else {}),
                **({"battle": {**self._battle, "hp": {str(k): v for k, v in self._battle["hp"].items()}}}
                   if self._battle is not None else {})}

    def load_json(self, data: dict[str, Any] | None) -> None:
        """Take a checkpoint's events: added to the live ones (a union by act and facts, in act
        order), as the exploration memory is; the clock is the larger of the two. The saved game's
        last event, if it was still open, stays open (the loaded game is in that scene), and the saved
        ``recent`` boxes are taken. None (a sidecar from before WP7.27) changes nothing."""
        self.forget_reading()
        if not data:
            return
        self.acts = max(self.acts, int(data.get("acts", 0)))
        self.milestones |= set(data.get("milestones") or ())
        have = {e.key(): e for e in self.events}
        for d in data.get("events") or ():
            e = Event.from_json(d)
            if e.facts == [FACT_SCENE] and _field_scene(e.debug):      # kept before WP7.80
                # it still ends a request older than it: it may have pushed the real events that did out of the list
                self._field_act = max(self._field_act, e.act)
                continue
            live = have.get(e.key())
            if live is None:
                self.events.append(e)
                have[e.key()] = e
            elif e.open:
                live.open, live.texts, live.after, live.free_seen = True, e.texts, e.after, e.free_seen
                live.battle_texts = e.battle_texts
        self.events.sort(key=lambda e: e.act)
        saved = data.get("events") or ()
        last = Event.from_json(saved[-1]).key() if saved else None
        for e in self.events:
            if e.key() != last:
                e.open = False
        self._trim()
        self._recent = [(int(a), list(b)) for a, b in data.get("recent") or ()]
        self._said_in_battle = set(data.get("battle_said") or ())
        self._keys |= set(data.get("keys") or ())             # absent before WP7.73
        self._plain |= set(data.get("plain") or ())
        self._field_act = max(self._field_act, int(data.get("field_act") or 0))
        b = data.get("battle")                                # WP7.74 (review #4): a battle saved half way goes on
        if isinstance(b, dict):
            self._battle = {**b, "hp": {int(k): v for k, v in (b.get("hp") or {}).items()},
                            "foes": list(b.get("foes") or ()), "fainted": list(b.get("fainted") or ()),
                            "field": list(b.get("field") or ()), "met": list(b.get("met") or ())}


# --- raw story bytes -----------------------------------------------------------------------------

_FLAG_START = (TEMP_FLAGS_END + 1) // 8


def read_story_bytes(bridge, reader) -> tuple[bytes, bytes]:
    """The save block's non-temporary flag bytes and its vars with the noisy ones zeroed (as the
    progress tokens' ``flags:`` / ``vars:`` see them), read through the save-block pointer now."""
    sb1 = reader.sb1()
    flags = bridge.read_range(sb1 + SB1_FLAGS, NUM_FLAG_BYTES)[_FLAG_START:]
    var_data = bytearray(bridge.read_range(sb1 + SB1_VARS, VARS_COUNT * 2))
    for v in _NOISY_VARS:
        i = (v - VARS_START) * 2
        var_data[i:i + 2] = b"\0\0"
    return bytes(flags), bytes(var_data)


def _names(table: dict[str, int] | None) -> dict[int, str]:
    out: dict[int, str] = {}
    for name, ident in (table or {}).items():
        out.setdefault(ident, name)
    return out


_NAME_CACHE: dict[int, tuple[dict[int, str], dict[int, str]]] = {}


def _profile_names(profile) -> tuple[dict[int, str], dict[int, str]]:
    if profile is None:
        return {}, {}
    key = id(profile)
    if key not in _NAME_CACHE:
        _NAME_CACHE[key] = (_names(getattr(profile, "flags", None)), _names(getattr(profile, "vars", None)))
    return _NAME_CACHE[key]


def _changed_flags(old: bytes, new: bytes, profile) -> list[str]:
    names = _profile_names(profile)[0]
    out = []
    for i, (a, b) in enumerate(zip(old, new)):
        d = a ^ b
        for bit in range(8):
            if d >> bit & 1:
                fid = (_FLAG_START + i) * 8 + bit
                out.append(("+" if b >> bit & 1 else "-") + names.get(fid, hex(fid)))
    return out


def _changed_vars(old: bytes, new: bytes, profile) -> list[str]:
    names = _profile_names(profile)[1]
    out = []
    for i in range(0, min(len(old), len(new)), 2):
        a = old[i] | old[i + 1] << 8
        b = new[i] | new[i + 1] << 8
        if a != b:
            vid = VARS_START + i // 2
            out.append(f"{names.get(vid, hex(vid))}={b}")
    return out
