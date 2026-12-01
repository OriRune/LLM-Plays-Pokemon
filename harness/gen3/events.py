"""The event log (WP7.27): moments the game's own state changed, with the words the game showed.

Models do not keep what the game asked of them. The Viridian Mart clerk's request goes by in one
turn and the turn history shows ten turns; afterwards nothing says it happened but a key item in
the bag. ``EventLog`` keeps such moments and ``EventLog.text()`` gives the last ``SHOWN`` of them
for ``Observation.events_text`` (shown by the core under the ``event_log`` switch, logged always).

What is an event. Every settled reading of the game (the adapter's reading listener, the same
readings the exploration memory and the battle watch get) is compared with the previous one, from
RAM only (rule 7):

- a kind of item entering or leaving the bag ("the bag gained Oak's Parcel", "the bag no longer
  holds Potion", in the facts block's names); quantities alone are not events;
- the party growing ("Charmander joined your party"), a member leaving it, or a member's species
  changing ("your Charmander is now Charmeleon");
- a badge (``FLAG_BADGE01_GET`` .. ``FLAG_BADGE08_GET``);
- the end of a battle that was lost ("you lost a battle"), or of a battle with a trainer that was
  won ("you won a battle with a trainer"); a wild battle won, run from or caught is not an event
  (a catch is, as the party growing); the old man's demonstration is never one;
- a milestone that has no fact of its own above, the first time it holds: leaving the house,
  reaching Viridian City or Pewter City, the Pokédex (``milestones.py``);
- with none of the above, a story flag or var changing (the progress tokens' flags and vars:
  non-temporary flags, vars that are neither map-local nor step counters; not the quest log's
  bookkeeping, ``_BOOKKEEPING``) at a reading where the player is not free, in a scene that showed
  text: a scene that played, such as Oak stopping the player in the grass ("a scene played").
  Changes read while the player is free (a map's first visit, a step's trigger) or with no text
  are no event (``quiet``, for replay studies). Each event's ``debug`` names every flag and var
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

State for a checkpoint (``to_json`` / ``load_json``): the events, the act clock and the milestones
already reported. A checkpoint load forgets the previous reading (the jump is not a change) and
adds the saved events to the live ones (a union by act and facts, like the exploration memory).
Nothing here steps the emulator.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from harness.gen3.actions import box_text
from harness.gen3.mode import is_demonstration
from harness.gen3.party import STATE_OK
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

BADGES = ("BOULDER BADGE", "CASCADE BADGE", "THUNDER BADGE", "RAINBOW BADGE", "SOUL BADGE",
          "MARSH BADGE", "VOLCANO BADGE", "EARTH BADGE")
"""The badges by ``FLAG_BADGE01_GET`` .. ``FLAG_BADGE08_GET`` (include/constants/flags.h), as the
game names them (data/text: "received the BOULDER BADGE")."""

MILESTONE_FACTS = {
    "left_house": ("", "you left your house for the first time"),
    "reached_viridian_city": ("Viridian City", "you reached Viridian City for the first time"),
    "reached_pewter_city": ("Pewter City", "you reached Pewter City for the first time"),
    "pokedex_obtained": ("", "you received the POKéDEX"),
}
"""Milestones with no other fact that says they happened (the starter joins the party, the parcel
enters the bag, a badge is a badge, the rival battle is a battle with a trainer), each with the
start of the location label it needs: a place milestone also holds when a later one does (a badge
makes Pewter City and Viridian City "reached"), and it is told only from inside the place."""

FACT_SCENE = "a scene played"

_FREE = frozenset({"free"})
_BOOKKEEPING = re.compile(r"^[+-]?(FLAG_SYS_QL_|VAR_QL|VAR_QUEST_LOG_)")
"""Flags and vars the quest log (the "Previously on your quest" replay) keeps on every door and
battle (include/constants/flags.h, vars.h): never a scene."""
_REQUEST = re.compile(r"\b(please|can i get you|can you|will you|would you|i want you|i have a request"
                      r"|take (it|this|these|them)|bring|deliver|come with me|come here|go on|get moving|don't go"
                      r"|go to|visit|you must|you should|you have to|you need|make sure)\b", re.IGNORECASE)
"""Words of a box that asks or tells the player something (``quote``'s first rank)."""
_OUTCOME = re.compile(r"\b(defeated|out of usable|whited out|blacked out)\b", re.IGNORECASE)
"""Words of a box that says how a battle ended and against whom ("Player defeated RIVAL BLUE!")."""


def _tokens(text: str) -> int:
    return -(-len(text) // 4)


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

    def to_json(self) -> dict[str, Any]:
        return {"act": self.act, "place": self.place, "facts": list(self.facts), "kinds": list(self.kinds),
                "texts": list(self.texts), "anchor": self.anchor, "open": self.open, "after": self.after,
                **({"debug": self.debug} if self.debug else {})}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "Event":
        return cls(act=int(d["act"]), place=str(d.get("place") or ""), facts=list(d.get("facts") or ()),
                   kinds=list(d.get("kinds") or ()), texts=list(d.get("texts") or ()), anchor=d.get("anchor"),
                   open=bool(d.get("open", False)), after=int(d.get("after", 0)), debug=dict(d.get("debug") or {}))

    def key(self) -> tuple:
        return (self.act, tuple(self.facts))

    @property
    def quote(self) -> str:
        return quote(self.texts, self.anchor)

    def line(self, now: int, quote_tokens: int | None = QUOTE_TOKENS) -> str:
        ago = max(1, now - self.act + 1)
        when = "1 turn ago" if ago == 1 else f"{ago} turns ago"
        facts = "; ".join(self.facts)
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
    """By personality: the species name; None when a slot could not be read."""
    badges: tuple[bool, ...]
    flags: bytes
    vars: bytes


def _flat(text: str) -> str:
    return " ".join(text.split())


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
    rank += [i for i in latest if _REQUEST.search(boxes[i])]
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
        elif prev is None and i != 0:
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
        return "..." + text[-budget * 4:]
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
        self._free = True
        """The player was free to walk at the last reading."""
        self._scene: dict[str, Any] | None = None
        """Flags or vars that changed in this act with no other fact: (place, anchor, debug), made an
        event at ``end_act`` if the scene showed text."""
        self.quiet: list[dict[str, Any]] = []
        """Flag and var changes that made no event (for replay studies; never saved)."""

    def reset(self) -> None:
        self.__init__()

    def forget_reading(self) -> None:
        """The game jumped (a state was loaded): the next reading is the new base, not a change."""
        self._base = None
        self._battle = None
        self._recent = []
        self._box = None
        self._free = True
        self._scene = None
        for e in self.events:
            e.open = False

    # --- readings -------------------------------------------------------------------

    def see(self, facts, flags: bytes | None, vars_: bytes | None, profile=None) -> list[Event]:
        """One settled reading. Returns the events this reading opened (a change joining an open
        event returns that event). ``flags`` / ``vars_`` are the save block's raw flag and var bytes
        read at the same frame (``read_story_bytes``)."""
        out = self._see(facts, flags, vars_, profile)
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
        self._free = facts.mode == "overworld" and ms.detail in _FREE and ms.text is None
        found: list[tuple[str, str]] = []
        dbg: dict[str, Any] = {}
        # battles
        if facts.mode == "battle":
            if self._battle is None:
                self._battle = {"trainer": False, "demo": False}
            if is_demonstration(ms):
                self._battle["demo"] = True
            elif facts.battle is not None and facts.battle.is_trainer:
                self._battle["trainer"] = True
        elif self._battle is not None:
            b, self._battle = self._battle, None
            outcome = facts.snapshot.last_battle_outcome
            if not b["demo"]:
                if outcome == "lost":
                    found.append(("lost", "you lost a battle"))
                elif b["trainer"] and outcome == "won":
                    found.append(("trainer", "you won a battle with a trainer"))
        base = self._read(facts, flags, vars_)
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
                    elif old.party[p] != species:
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
        return [self._add(found, dbg, facts)]

    def _open(self) -> Event | None:
        """The event a change joins: the last one, while it is open and its scene goes on."""
        e = self.events[-1] if self.events else None
        return e if e is not None and e.open and not e.free_seen else None

    def _add(self, found: list[tuple[str, str]], dbg: dict[str, Any], facts) -> Event:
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
        ev = Event(act=self.acts, place=facts.location, facts=[f for _, f in found], kinds=[k for k, _ in found],
                   anchor=self._box, debug=dict(dbg))
        ev.texts = [t for _, boxes in self._recent for t in boxes]
        self.events.append(ev)
        del self.events[:-KEPT]
        return ev

    def _read(self, facts, flags, vars_) -> _Base:
        s = facts.snapshot
        items = {}
        for pocket in s.bag.values():
            for it in pocket:
                if it.item_id and it.quantity > 0:
                    items.setdefault(it.item_id, it.name)
        party: dict[int, str] | None = {}
        for mon in facts.party:
            if mon.state == "empty":
                continue
            if mon.state != STATE_OK or mon.species is None:
                party = None
                break
            party[mon.personality] = mon.species
        return _Base(items=items, party=party, badges=tuple(s.badges),
                     flags=flags or b"", vars=vars_ or b"")

    # --- acts -----------------------------------------------------------------------

    def begin_act(self) -> None:
        self.acts += 1

    def end_act(self, seen_text: Iterable[str]) -> None:
        """The act ended: its boxes (``seen_text`` and the box on screen now) join the scene, the
        events still open take them, and a free player closes them."""
        boxes = [t for t in seen_text if t]
        if self._box and (not boxes or boxes[-1] != self._box):
            boxes.append(self._box)
        self._recent.append((self.acts, boxes))
        del self._recent[:-BEFORE_ACTS]
        scene, self._scene = self._scene, None
        if scene is not None:
            if any(bx for _, bx in self._recent):    # the change came with words: a scene played
                ev = Event(act=self.acts, place=scene["place"], facts=[FACT_SCENE], kinds=["scene"],
                           anchor=scene["anchor"], debug=scene["debug"])
                self.events.append(ev)
                del self.events[:-KEPT]
            else:                                    # a trainer's flag, an item ball's, a first visit
                self.quiet.append({"act": self.acts, "place": scene["place"], **scene["debug"]})
        for ev in self.events:
            if not ev.open:
                continue
            if ev.act == self.acts:
                ev.texts = [t for _, bx in self._recent for t in bx]
            else:
                ev.texts.extend(boxes)
                ev.after += 1
            if self._free or ev.free_seen or ev.after >= AFTER_ACTS:
                ev.open = False
        if self._free:
            self._recent = []

    # --- the text -------------------------------------------------------------------

    def text(self) -> str | None:
        """The last ``SHOWN`` events, oldest first, within about ``TEXT_TOKENS`` tokens; None when
        there is none."""
        if not self.events:
            return None
        shown = self.events[-SHOWN:]
        hidden = len(self.events) - len(shown)
        lines = [e.line(self.acts) for e in shown]
        total = sum(_tokens(x) for x in lines)
        for i in range(len(shown) - 1):      # the oldest first lose words
            if total <= TEXT_TOKENS:
                break
            short = shown[i].line(self.acts, SHORT_QUOTE_TOKENS)
            total -= _tokens(lines[i]) - _tokens(short)
            lines[i] = short
        for i in range(len(shown) - 1):
            if total <= TEXT_TOKENS:
                break
            bare = shown[i].line(self.acts, None)
            total -= _tokens(lines[i]) - _tokens(bare)
            lines[i] = bare
        head = []
        if hidden:
            head.append(f"({hidden} earlier {'event is' if hidden == 1 else 'events are'} not shown.)")
        return "\n".join(head + lines)

    # --- checkpoints ----------------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {"acts": self.acts, "events": [e.to_json() for e in self.events],
                "milestones": sorted(self.milestones)}

    def load_json(self, data: dict[str, Any] | None) -> None:
        """Take a checkpoint's events: added to the live ones (a union by act and facts, in act
        order), as the exploration memory is; the clock is the larger of the two. None (a sidecar
        from before WP7.27) changes nothing."""
        self.forget_reading()
        if not data:
            return
        self.acts = max(self.acts, int(data.get("acts", 0)))
        self.milestones |= set(data.get("milestones") or ())
        have = {e.key() for e in self.events}
        for d in data.get("events") or ():
            e = Event.from_json(d)
            e.open = False
            if e.key() not in have:
                self.events.append(e)
                have.add(e.key())
        self.events.sort(key=lambda e: e.act)
        del self.events[:-KEPT]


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
