"""What the player has learned in this game (WP8.33): ``Learned`` keeps, from what the game showed, a
ledger the model never has to write itself, and ``Learned.text`` turns it into the section "What you have
learned in this game" (the core shows it under the ``game_knowledge`` switch and logs it always).

Why. In Qwen 4 35B's long game the model's own notes (245 entries) had no measurable effect when removed
(probe WP6.6): most were over 1,000 turns old and many false ("all paths to Cerulean blocked"), and recall
was used 7 times in 2,562 turns. A human player keeps what the game showed: where each way out leads, who
said what, where things were got, which moves hit hard against which Pokémon. The adapter already reads
most of that (the exploration memory, the event log); this module adds what nothing kept (how each move
fared, what each item did) and puts the rest in one place, ranked by the situation.

True by construction. Every line comes from a reading of RAM or from a text box the game showed in this
game: no type chart (not even the ROM's), no move power, no walkthrough fact. A move is "super effective
against Oddish" only because the game said "It's super effective!" right after that move hit an Oddish.
Names are the game's own (the ROM's species, move and item names, in the facts block's spelling).

What is kept (``to_json`` / ``load_json``, the adapter sidecar's ``learned``):

- Battles, from the act's text boxes (``learn_boxes``) and the battle readings (``see``). A box "X used
  MOVE!" is the player's move when X is a party member's name and MOVE a move name, the foe's when it reads
  "Foe X" or "Wild X"; the next "It's super effective!", "It's not very effective…", "It doesn't affect
  …", "…'s attack missed!" or "But it failed!" is that move's result, and "Foe/Wild X fainted!" right after
  the player's move counts as that move knocking X out. Which foe a move hit is the one on the field: from
  the reading the act began on, then "Wild X appeared!", "… sent out X!" and the foe's own boxes. Per foe
  species: battles it was in and how they ended (won, lost, ran, caught, foe fled, by ``gBattleOutcome``), where it
  was met, the moves it used and how they fared. Per (move, foe): uses and results. Only the readings open
  and close a battle (the boxes of an act are read after its last reading, so a box of a battle that ended
  in the act must not open another), and nothing of a battle the game plays by itself (the old man's) counts.
- Items: an act in which the bag held fewer of an item than when it began, with a box that says what the
  item did ("BLASTOISE's HP was restored by 20 point(s).", "… was cured …", "… woke up!", "Gotcha!",
  "… broke free!", "… learned …", "… grew to Lv …") counts as a use, with that effect; an HP amount is kept
  as a number. Money that rose (a sale) or "Threw away" is no use. "It won't have any effect." with the
  item still in the bag (the executor's sentence "X was not used: it is still in your bag") counts as no
  effect. Where an item was got (bought, found, received) and the badges and milestones with their place
  come from the event log (``take_events``), kept here for good: the log drops its oldest events.
- Places come from the exploration memory itself (``Explorer``), read when the text is built: nothing of
  them is stored here.

What is shown (``text``): at most about ``tokens`` tokens, grouped Battles, Items, Places, Story, ranked by
the situation: the foe now on the field (in a battle), the place the player is in and the places one way
out from it, words of the goals (places, people's words, items and species that share a word with a goal),
the nearest Pokémon Center when a party member is low. Each topic gets a share of the budget first
(``SHARES``; ``BATTLE_SHARES`` in a battle), then the best lines left take what remains; what does not fit is
counted in one last line, with the kinds of foe met and the places been in. The place the player is in is not
described again (its exits, people and signs are in the explored text); the places one way out from it are,
each part of a place of several parts on its own (WP7.43), and a place whose name, people or signs hold a
rarer word of the goals (``NAMED_SCORE``) is named with what holds it.

Validated on the long Qwen 4 35B game (Dec 6, 2026): the ledger rebuilt from the logged turns 5168 to 7729
(``tools/learned_from_log.py``) matched an independent count of the records for every (move, foe) result, the
battles by kind and outcome, the foes met per place and the Potion and Super Potion uses; the model's own entry
"Water Gun is super effective vs Flying types (one-shot Pidgey)" is in no line (Water Gun hit Pidgey 8 times and
the game judged it neither way). About 3 to 5 ms a call.

The clock is the event log's act clock (``EventLog.acts``): "N turns ago" as in the event list. Nothing
here steps the emulator; ``see`` and ``end_act`` take readings the adapter already made, and a replay
from the turn log feeds the same methods (``reading_from_data``).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Sequence

from harness.gen3 import parts as _parts

DEFAULT_TOKENS = 400
"""About how many tokens ``text`` may take (``prompt.game_knowledge_tokens``)."""

LOW_HP = 0.5
"""A party member at or under this share of its HP (or fainted) puts the Pokémon Centers first."""

MAX_PLACES_SHOWN = 12
MAX_PEOPLE_PER_PLACE = 3
MAX_FOES_PER_MOVE = 5
MAX_GOT_SHOWN = 8
QUOTE_CHARS = 60

_LIST_DETAILS = frozenset({"start_menu", "option_menu", "party_menu", "party_reorder", "battle_action_menu",
                           "battle_move_menu", "battle_move_switch", "battle_party_menu", "party_submenu",
                           "summary", "bag", "battle_bag", "bag_submenu", "forget_move", "naming_screen",
                           "shop_list", "quantity", "pokedex", "pc_menu", "pc_item_storage", "pc_items",
                           "pc_item_submenu", "pc_storage_menu", "pc_box", "pc_box_menu", "pc_which_box", "tm_case", "tm_case_submenu",
                           "easy_chat", "easy_chat_yes_no", "pp_move_menu", "berry_pouch", "berry_pouch_submenu"})
"""Mode details whose text is a menu listing, not a message box (``actions._LIST_TEXT_DETAILS``)."""

# --- the game's battle texts (data/text/battle_strings: the English game) -------------------------
_APPEARED = re.compile(r"^Wild (.+?) appeared!$")
_WOULD_BATTLE = re.compile(r"^(.+?) would like to battle!$")
_SENT_OUT = re.compile(r"^(.+?) sent out (.+?)!$")
_GO = re.compile(r"^(?:Go!|Do it!|Go for it,|Your foe's weak! Get 'em,) (.+?)!$")
_USED = re.compile(r"^(?:(Foe|Wild) )?(.+?) used (.+?)!$")
_SUPER = re.compile(r"^It's super effective!")
_WEAK = re.compile(r"^It's not very effective")
_NONE = re.compile(r"^It doesn't affect ")
_MISSED = re.compile(r"^(?:(Foe|Wild) )?(.+?)'s attack missed!$")
_FAILED = re.compile(r"^But it failed!")
_FAINTED = re.compile(r"^(?:(Foe|Wild) )?(.+?) fainted!$")
_INERT = re.compile(r"^(A critical hit!|It's a one-hit KO!|Hit \d+ time)")
"""Boxes that may come between a move and its result."""

# --- what an item did ------------------------------------------------------------------------------
_HP_RESTORED = re.compile(r"HP was restored by (\d+) point")
_EFFECT = re.compile(r"HP was restored|was cured|cured of|woke up|thawed out|became healthy|PP was restored"
                     r"|grew to Lv|learned |evolved into|Gotcha!|broke free|appeared to be caught|Almost had it"
                     r"|so close, too|stat rose|rose!|sharply rose", re.IGNORECASE)
_CAUGHT = re.compile(r"Gotcha!")
_BROKE_FREE = re.compile(r"broke free|appeared to be caught|Almost had it|so close, too", re.IGNORECASE)
_TOSSED = re.compile(r"Threw away|Tossed", re.IGNORECASE)
_NOT_USED = re.compile(r"(?:^|[.!?] )([^.!?]+?) was not used: it is still in your bag")

_GAINED = "the bag gained "


def _flat(text: str) -> str:
    return " ".join(str(text).split())


def _tokens(text: str) -> int:
    return -(-len(text) // 4)


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def _ago(now: int, act: int) -> str:
    ago = max(1, now - act + 1)
    return "1 turn ago" if ago == 1 else f"{ago} turns ago"


def _and(words: Sequence[str]) -> str:
    words = list(words)
    if not words:
        return ""
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + f" and {words[-1]}"


def _times(n: int) -> str:
    return "once" if n == 1 else "twice" if n == 2 else f"{n} times"


def _cut(text: str, chars: int = QUOTE_CHARS) -> str:
    text = _flat(text)
    if len(text) <= chars:
        return text
    cut = text[:chars].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + "..."


# --- readings --------------------------------------------------------------------------------------

@dataclass
class Reading:
    """What one settled reading showed that this ledger learns from (``reading_from_data``)."""
    mode: str
    location: str
    foe: str | None = None
    """The species of the opposing Pokémon on the field (display name), in a battle."""
    trainer: bool = False
    party: dict[str, str] = field(default_factory=dict)
    """Upper-case name (nickname) as the battle text writes it -> species (display name)."""
    moves: list[str] = field(default_factory=list)
    """The moves the party knows now, in party order, each once."""
    low: bool = False
    """A party member at or under ``LOW_HP`` of its HP."""
    items: dict[str, int] = field(default_factory=dict)
    money: int | None = None
    outcome: str | None = None
    box: str | None = None
    player: str | None = None
    demo: bool = False
    """A battle the game plays by itself (the old man's): nothing in it is the player's."""


def reading_from_data(data: dict[str, Any]) -> Reading | None:
    """A ``Reading`` from a facts dict (``Facts.data``, the turn record's ``facts``); None for the new-game
    intro or a reading with nothing to go on."""
    if not isinstance(data, dict) or data.get("intro"):
        return None
    snap = data.get("snapshot") or {}
    party: dict[str, str] = {}
    moves: list[str] = []
    low = False
    for mon in data.get("party") or ():
        if not isinstance(mon, dict) or mon.get("state") != "ok" or not mon.get("species"):
            continue
        if mon.get("nickname"):
            party[_flat(mon["nickname"]).upper()] = mon["species"]
        for mv in mon.get("moves") or ():
            name = mv.get("name") if isinstance(mv, dict) else None
            if name and name not in moves:
                moves.append(name)
        hp, top = mon.get("hp"), mon.get("max_hp")
        if isinstance(hp, int) and isinstance(top, int) and top > 0 and hp <= top * LOW_HP:
            low = True
    foe = None
    trainer = False
    battle = data.get("battle")
    if data.get("mode") == "battle" and isinstance(battle, dict):
        trainer = bool(battle.get("is_trainer"))
        for b in battle.get("battlers") or ():
            if b.get("side") == "player" and b.get("nickname") and b.get("species"):
                party.setdefault(_flat(b["nickname"]).upper(), b["species"])
            if b.get("side") == "opponent" and not b.get("absent") and b.get("species") and foe is None:
                foe = b["species"]
    items: dict[str, int] = {}
    for pocket in (snap.get("bag") or {}).values():
        for it in pocket or ():
            if it.get("item_id") and it.get("quantity", 0) > 0 and it.get("name"):
                items[it["name"]] = items.get(it["name"], 0) + int(it["quantity"])
    box = None
    text = data.get("mode_text")
    if text and not data.get("text_printing") and data.get("mode_detail") not in _LIST_DETAILS:
        lines = [ln for ln in str(text).split("\n") if not (ln.startswith("> ") or ln.startswith("  "))]
        box = "\n".join(lines).strip("\n") or None
    money = data.get("money")
    return Reading(mode=str(data.get("mode") or ""), location=str(data.get("location") or ""), foe=foe,
                   trainer=trainer, party=party, moves=moves, low=low, items=items,
                   money=money if isinstance(money, int) else None,
                   outcome=snap.get("last_battle_outcome"), box=box, player=snap.get("player_name"))


# --- the ledger ------------------------------------------------------------------------------------

_RESULTS = ("used", "super", "weak", "none", "missed", "failed", "ko")


@dataclass
class MoveRecord:
    """How one move fared against one Pokémon (or one foe's move against the player's)."""
    used: int = 0
    super: int = 0
    weak: int = 0
    none: int = 0
    missed: int = 0
    failed: int = 0
    ko: int = 0

    def to_json(self) -> list[int]:
        return [getattr(self, k) for k in _RESULTS]

    @classmethod
    def from_json(cls, data: Sequence[int]) -> "MoveRecord":
        vals = (list(data) + [0] * len(_RESULTS))[:len(_RESULTS)]
        return cls(*(int(v or 0) for v in vals))

    def merge(self, other: "MoveRecord") -> None:
        for k in _RESULTS:
            setattr(self, k, max(getattr(self, k), getattr(other, k)))


_OUTCOMES = ("won", "lost", "ran", "caught", "foe fled", "other")
_OUTCOME_AS = {"teleported": "ran", "mon fled": "foe fled", "mon teleported": "foe fled"}
"""``Reader.last_battle_outcome`` names counted under another word: the player's own Teleport as running
away, the foe fleeing or teleporting as the foe leaving (WP2.23; before, both counted as "ran", and every
outcome 5, a wild Abra's Teleport too, was the player's). A Roar or Whirlwind that ended the battle, either
way, is "other"."""


@dataclass
class FoeRecord:
    """One opposing species: battles it was in (by kind and outcome), where it was met, its own moves."""
    wild: dict[str, int] = field(default_factory=dict)
    trainer: dict[str, int] = field(default_factory=dict)
    places: dict[str, int] = field(default_factory=dict)
    moves: dict[str, MoveRecord] = field(default_factory=dict)
    """Its moves (display names) against the player's Pokémon."""
    last: int = 0
    """The act it was last met in."""

    @property
    def battles(self) -> int:
        return sum(self.wild.values()) + sum(self.trainer.values())

    def to_json(self) -> dict[str, Any]:
        return {"wild": dict(self.wild), "trainer": dict(self.trainer), "places": dict(self.places),
                "moves": {k: v.to_json() for k, v in self.moves.items()}, "last": self.last}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "FoeRecord":
        return cls(wild={str(k): int(v) for k, v in (d.get("wild") or {}).items()},
                   trainer={str(k): int(v) for k, v in (d.get("trainer") or {}).items()},
                   places={str(k): int(v) for k, v in (d.get("places") or {}).items()},
                   moves={str(k): MoveRecord.from_json(v) for k, v in (d.get("moves") or {}).items()},
                   last=int(d.get("last") or 0))

    def merge(self, other: "FoeRecord") -> None:
        for mine, theirs in ((self.wild, other.wild), (self.trainer, other.trainer), (self.places, other.places)):
            for k, v in theirs.items():
                mine[k] = max(mine.get(k, 0), v)
        for k, v in other.moves.items():
            self.moves.setdefault(k, MoveRecord()).merge(v)
        self.last = max(self.last, other.last)


@dataclass
class ItemRecord:
    """What using one item did: uses with an effect, HP amounts, other effects (the game's words), no effect."""
    used: int = 0
    hp: list[int] = field(default_factory=list)
    """The HP amounts the uses restored, each once (only the range is shown)."""
    effects: dict[str, int] = field(default_factory=dict)
    """Other effects, as the first box that said so (party names kept as the game wrote them)."""
    caught: int = 0
    broke_free: int = 0
    no_effect: int = 0
    last: int = 0

    def to_json(self) -> dict[str, Any]:
        return {"used": self.used, "hp": list(self.hp), "effects": dict(self.effects), "caught": self.caught,
                "broke_free": self.broke_free, "no_effect": self.no_effect, "last": self.last}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "ItemRecord":
        return cls(used=int(d.get("used") or 0), hp=[int(x) for x in d.get("hp") or ()],
                   effects={str(k): int(v) for k, v in (d.get("effects") or {}).items()},
                   caught=int(d.get("caught") or 0), broke_free=int(d.get("broke_free") or 0),
                   no_effect=int(d.get("no_effect") or 0), last=int(d.get("last") or 0))

    def merge(self, other: "ItemRecord") -> None:
        self.used = max(self.used, other.used)
        self.hp = sorted(set(self.hp) | set(other.hp))
        for k, v in other.effects.items():
            self.effects[k] = max(self.effects.get(k, 0), v)
        self.caught = max(self.caught, other.caught)
        self.broke_free = max(self.broke_free, other.broke_free)
        self.no_effect = max(self.no_effect, other.no_effect)
        self.last = max(self.last, other.last)


@dataclass
class Got:
    """Where an item was first got, and how (``bought``, ``found``, ``received``)."""
    place: str
    how: str
    act: int

    def to_json(self) -> list[Any]:
        return [self.place, self.how, self.act]


@dataclass
class StoryMark:
    """A badge or a milestone fact, with its place and act (from the event log)."""
    fact: str
    place: str
    act: int

    def to_json(self) -> list[Any]:
        return [self.fact, self.place, self.act]


class Learned:
    """See the module docstring."""

    def __init__(self, species_names: dict[str, str] | None = None, move_names: dict[str, str] | None = None):
        self._species = dict(species_names or {})
        """Upper-case name as the text writes it (the ROM's) -> display name."""
        self._moves = dict(move_names or {})
        self.foes: dict[str, FoeRecord] = {}
        self.mine: dict[tuple[str, str], MoveRecord] = {}
        """(move, foe species) -> how the player's move fared."""
        self.items: dict[str, ItemRecord] = {}
        self.got: dict[str, Got] = {}
        self.story: list[StoryMark] = []
        self.battles: dict[str, dict[str, int]] = {"wild": {}, "trainer": {}}
        self._events_seen: set[tuple] = set()
        # transient (not saved)
        self._last: Reading | None = None
        self._act_start: Reading | None = None
        self._battle: dict[str, Any] | None = None
        self._foe: str | None = None
        self._pending: dict[str, Any] | None = None
        self._last_box: str | None = None
        self._demo = False
        """A battle the game plays by itself was on in this act: its boxes are not the player's."""

    @classmethod
    def for_profile(cls, profile) -> "Learned":
        """A ledger that knows the ROM's species and move names (to read the battle text)."""
        def table(rom, shown):
            return {_flat(rom[k]).upper(): shown[k] for k in rom if k in shown and rom[k] and rom[k] != "?"}
        return cls(table(getattr(profile, "species_rom_names", {}) or {}, getattr(profile, "species_names", {}) or {}),
                   table(getattr(profile, "move_rom_names", {}) or {}, getattr(profile, "move_names", {}) or {}))

    def reset(self) -> None:
        self.__init__(self._species, self._moves)

    def forget_reading(self) -> None:
        """The game jumped (a state was loaded): the next reading is a new start."""
        self._last = self._act_start = None
        self._battle = None
        self._foe = None
        self._pending = None
        self._last_box = None

    # --- readings -------------------------------------------------------------------------------

    def see(self, reading: Reading | None, act: int) -> None:
        """One settled reading: battles begin and end here."""
        if reading is None:
            return
        if reading.mode == "battle":
            if self._battle is None:
                self._battle = {"trainer": reading.trainer, "place": reading.location, "foes": [], "act": act}
            if reading.demo:
                self._battle["demo"] = True
                self._demo = True
            if reading.trainer:
                self._battle["trainer"] = True
            if reading.foe:
                self._foe = reading.foe
                if reading.foe not in self._battle["foes"]:
                    self._battle["foes"].append(reading.foe)
        elif self._battle is not None:
            self._end_battle(reading.outcome, act)
        self._last = reading

    def _end_battle(self, outcome: str | None, act: int) -> None:
        b, self._battle = self._battle, None
        self._foe = None
        self._pending = None
        if b is None or not b["foes"]:
            return
        if b.get("demo"):
            return
        kind = "trainer" if b["trainer"] else "wild"
        out = outcome if outcome in _OUTCOMES else _OUTCOME_AS.get(outcome, "other")
        self.battles[kind][out] = self.battles[kind].get(out, 0) + 1
        for foe in b["foes"]:
            r = self.foes.setdefault(foe, FoeRecord())
            counts = r.trainer if b["trainer"] else r.wild
            counts[out] = counts.get(out, 0) + 1
            r.places[b["place"]] = r.places.get(b["place"], 0) + 1
            r.last = max(r.last, act)

    def begin_act(self) -> None:
        self._act_start = self._last
        self._demo = bool(self._battle is not None and self._battle.get("demo"))

    def end_act(self, seen_text: Iterable[str], feedback: str | None, act: int) -> None:
        """The act ended: its text boxes (``seen_text`` and the box on screen now) and the item counts
        between the reading it began on and the last one."""
        boxes = [_flat(t) for t in seen_text if t and _flat(t)]
        if boxes and self._last_box is not None and boxes[0] == self._last_box:
            boxes = boxes[1:]               # the box the last act ended on is not counted twice
        end = self._last.box if self._last is not None else None
        end = _flat(end) if end else None
        if end and (boxes[-1] != end if boxes else end != self._last_box):
            boxes.append(end)               # the box on screen, only when it newly appeared in this act (WP8.41)
        self._last_box = end
        start_foe = self._foe
        if self._act_start is not None and self._act_start.mode == "battle" and self._act_start.foe:
            start_foe = self._act_start.foe
        party = dict(self._act_start.party) if self._act_start is not None else {}
        if self._last is not None:
            for k, v in self._last.party.items():
                party.setdefault(k, v)
        if not self._demo:
            self.learn_boxes(boxes, start_foe, party, act)
        self._learn_items(boxes, feedback, act)

    # --- battle text ----------------------------------------------------------------------------

    def _species_of(self, name: str) -> str | None:
        return self._species.get(_flat(name).upper())

    def _move_of(self, name: str) -> str | None:
        return self._moves.get(_flat(name).upper())

    def learn_boxes(self, boxes: Sequence[str], foe: str | None, party: dict[str, str], act: int) -> None:
        """Read one act's boxes in order (see the module docstring). ``foe``: the foe on the field when the
        act began; ``party``: upper-case names of the player's Pokémon -> species."""
        if foe:
            self._foe = foe
        if self._battle is not None and self._battle.get("demo"):
            return
        for raw in boxes:
            s = _flat(raw)
            m = _APPEARED.match(s)
            if m:
                sp = self._species_of(m.group(1))
                if sp:
                    self._foe = sp
                    self._open_text_battle(sp, act, trainer=False)
                self._pending = None
                continue
            m = _WOULD_BATTLE.match(s)
            if m:
                self._open_text_battle(None, act, trainer=True)
                self._pending = None
                continue
            m = _SENT_OUT.match(s)
            if m:
                sp = self._species_of(m.group(2))
                if sp:
                    self._foe = sp
                    self._open_text_battle(sp, act, trainer=True)
                self._pending = None
                continue
            if _GO.match(s):
                self._pending = None
                continue
            m = _USED.match(s)
            if m:
                side, who, what = m.group(1), m.group(2), m.group(3)
                move = self._move_of(what)
                if side and move:
                    sp = self._species_of(who)
                    if sp:
                        self._foe = sp
                        self._open_text_battle(sp, act, trainer=side == "Foe")
                        rec = self.foes.setdefault(sp, FoeRecord()).moves.setdefault(move, MoveRecord())
                        rec.used += 1
                        self.foes[sp].last = max(self.foes[sp].last, act)
                        self._pending = {"side": "foe", "rec": rec}
                        continue
                elif not side and move and who.upper() in party and self._foe:
                    rec = self.mine.setdefault((move, self._foe), MoveRecord())
                    rec.used += 1
                    self._pending = {"side": "mine", "rec": rec, "foe": self._foe}
                    continue
                self._pending = None
                continue
            p = self._pending
            if p is not None:
                if _SUPER.match(s):
                    p["rec"].super += 1
                    continue
                if _WEAK.match(s):
                    p["rec"].weak += 1
                    continue
                if _NONE.match(s):
                    p["rec"].none += 1
                    self._pending = None
                    continue
                m = _MISSED.match(s)
                if m:
                    p["rec"].missed += 1
                    self._pending = None
                    continue
                if _FAILED.match(s):
                    p["rec"].failed += 1
                    self._pending = None
                    continue
                if _INERT.match(s):
                    continue
            m = _FAINTED.match(s)
            if m and m.group(1):
                sp = self._species_of(m.group(2))
                if p is not None and p["side"] == "mine" and sp and p.get("foe") == sp:
                    p["rec"].ko += 1
                self._pending = None
                continue
            self._pending = None

    def _open_text_battle(self, foe: str | None, act: int, trainer: bool) -> None:
        """A foe the text names in the battle the readings have open (a trainer's second Pokémon). Only the
        readings open and close a battle: an act's boxes are read after its last reading, so a box of a battle
        that ended in the act must not open another one (it counted each foe of such a battle twice)."""
        if self._battle is None:
            return
        if trainer:
            self._battle["trainer"] = True
        if foe and foe not in self._battle["foes"]:
            self._battle["foes"].append(foe)

    # --- items ----------------------------------------------------------------------------------

    def _learn_items(self, boxes: Sequence[str], feedback: str | None, act: int) -> None:
        start, end = self._act_start, self._last
        for m in _NOT_USED.finditer(feedback or ""):
            name = m.group(1).strip()
            if end is not None and name in end.items:
                rec = self.items.setdefault(name, ItemRecord())
                rec.no_effect += 1
                rec.last = max(rec.last, act)
        if start is None or end is None:
            return
        if start.money is not None and end.money is not None and end.money > start.money:
            return                          # sold
        if any(_TOSSED.search(b) for b in boxes):
            return
        effects = [b for b in boxes if _EFFECT.search(b)]
        if not effects:
            return
        for name, had in start.items.items():
            now = end.items.get(name, 0)
            if now >= had:
                continue
            rec = self.items.setdefault(name, ItemRecord())
            rec.used += had - now
            rec.last = max(rec.last, act)
            ball = any(_CAUGHT.search(b) or _BROKE_FREE.search(b) for b in effects)
            if ball and ("Ball" in name or "BALL" in name):
                if any(_CAUGHT.search(b) for b in effects):
                    rec.caught += 1
                else:
                    rec.broke_free += 1
                continue
            hp = next((int(h.group(1)) for b in effects for h in [_HP_RESTORED.search(b)] if h), None)
            if hp is not None:
                if rec.hp.count(hp) < 1:
                    rec.hp = sorted(rec.hp + [hp])
                continue
            said = _cut(effects[0])
            rec.effects[said] = rec.effects.get(said, 0) + 1

    # --- the event log --------------------------------------------------------------------------

    def take_events(self, events: Iterable[Any]) -> None:
        """Keep, from the event log's closed events not taken yet, where items were got and the badges
        and milestones with their place."""
        for e in events:
            if getattr(e, "open", False):
                continue
            key = (e.act, tuple(e.facts))
            if key in self._events_seen:
                continue
            self._events_seen.add(key)
            text = " ".join(e.texts)
            for fact, kind in zip(e.facts, e.kinds):
                if kind == "item_gained" and fact.startswith(_GAINED):
                    name = fact[len(_GAINED):]
                    if name in self.got:
                        continue
                    how = "bought" if name in (e.bought or ()) else (
                        "found" if re.search(r"\bfound\b", text) else "received")
                    self.got[name] = Got(e.place, how, e.act)
                elif kind in ("badge", "milestone"):
                    if not any(s.fact == fact for s in self.story):
                        self.story.append(StoryMark(fact, e.place, e.act))

    # --- checkpoints ----------------------------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {"foes": {k: v.to_json() for k, v in sorted(self.foes.items())},
                "mine": [[m, f, r.to_json()] for (m, f), r in sorted(self.mine.items())],
                "items": {k: v.to_json() for k, v in sorted(self.items.items())},
                "got": {k: v.to_json() for k, v in sorted(self.got.items())},
                "story": [s.to_json() for s in self.story],
                "battles": {k: dict(v) for k, v in self.battles.items()},
                "events_seen": sorted([a, list(f)] for a, f in self._events_seen),
                # WP7.75: a battle saved half way goes on after a resume (as events.py since WP7.74), so a
                # trainer's Pokémon met before the checkpoint are still counted when the battle ends
                **({"battle": {**self._battle, "foes": list(self._battle["foes"])}} if self._battle is not None else {}),
                **({"foe": self._foe} if self._battle is not None and self._foe else {})}

    def load_json(self, data: dict[str, Any] | None) -> None:
        """Take a checkpoint's ledger: counts merged by the larger of the two (the live one in a running
        trial, the saved one in a fresh adapter), lists by union. None (an older sidecar) changes nothing."""
        self.forget_reading()
        if not data:
            return
        for k, v in (data.get("foes") or {}).items():
            self.foes.setdefault(str(k), FoeRecord()).merge(FoeRecord.from_json(v))
        for m, f, r in data.get("mine") or ():
            self.mine.setdefault((str(m), str(f)), MoveRecord()).merge(MoveRecord.from_json(r))
        for k, v in (data.get("items") or {}).items():
            self.items.setdefault(str(k), ItemRecord()).merge(ItemRecord.from_json(v))
        for k, v in (data.get("got") or {}).items():
            place, how, act = (list(v) + ["", "received", 0])[:3]
            self.got.setdefault(str(k), Got(str(place), str(how), int(act or 0)))
        for fact, place, act in data.get("story") or ():
            if not any(s.fact == fact for s in self.story):
                self.story.append(StoryMark(str(fact), str(place), int(act or 0)))
        self.story.sort(key=lambda s: s.act)
        for kind, counts in (data.get("battles") or {}).items():
            mine = self.battles.setdefault(str(kind), {})
            for k, v in (counts or {}).items():
                mine[str(k)] = max(mine.get(str(k), 0), int(v))
        for a, f in data.get("events_seen") or ():
            self._events_seen.add((int(a), tuple(f)))
        b = data.get("battle")                                # WP7.75: absent before, or out of battle
        if isinstance(b, dict):
            self._battle = {**b, "foes": [str(x) for x in b.get("foes") or ()]}
            self._foe = data.get("foe") if isinstance(data.get("foe"), str) else None

    # --- the text -------------------------------------------------------------------------------

    def text(self, explorer, here: str | None, now: int, words: Sequence[str] = (), tokens: int = DEFAULT_TOKENS,
             hops: dict[str, int] | None = None, asked: str | None = None,
             stop_words: Callable[[str, tuple[int, int]], str] | None = None, foe_line: bool = True) -> str | None:
        """The section (see the module docstring), or None when nothing is known yet.

        ``explorer``: the exploration memory (``explore.Explorer``) or None; ``here``: the map key the
        player is on; ``now``: the act clock; ``words``: the goals' texts; ``hops``: exits from here to each
        known map (``PlaceGuide.hops_from``); ``asked``: what the game last asked, when it still stands
        (``EventLog.asked_text``)."""
        goal = _goal_words(words)
        last = self._last
        location = last.location if last is not None else ""
        in_battle = last is not None and last.mode == "battle"
        foe_now = last.foe if in_battle and last is not None else None
        moves_now = list(last.moves) if last is not None else []
        lines: list[_Line] = []
        hidden: dict[str, int] = {}

        # Battles
        # foe_line False (WP8.52): the matchup line in the facts replaces the line on the foe now
        now_line = self._foe_line(foe_now, moves_now, now, full=True) if foe_now and foe_line else None
        if now_line:
            lines.append(_Line("Battles", 100, now_line))
        judged = self._move_lines(moves_now, foe_now)
        for i, (move, text) in enumerate(judged):
            prio = (75 if in_battle else 50) - i
            if _matches(goal, move):
                prio += 15
            lines.append(_Line("Battles", prio, text))
        here_foes = sorted((sp for sp, r in self.foes.items() if location and r.places.get(location)),
                           key=lambda sp: (-self.foes[sp].places.get(location, 0), sp))
        if here_foes:
            parts = [f"{sp} ({_times(self.foes[sp].places[location])})" for sp in here_foes]
            lines.append(_Line("Battles", 48, f"Met in battle in {location}: ", parts))
        for sp in sorted(self.foes, key=lambda s: (-self.foes[s].last, s)):
            if sp == foe_now or not _matches(goal, sp):
                continue
            text = self._foe_line(sp, moves_now, now, full=False)
            if text:
                lines.append(_Line("Battles", 62, text))
        lost = sorted((sp for sp, r in self.foes.items() if r.wild.get("lost") or r.trainer.get("lost")),
                      key=lambda s: (-self.foes[s].last, s))
        if lost and not in_battle:
            parts = [f"{sp} ({_times((self.foes[sp].wild.get('lost', 0) + self.foes[sp].trainer.get('lost', 0)))})"
                     for sp in lost]
            lines.append(_Line("Battles", 40, "You lost battles in which you met: ", parts))
        total = self._battle_totals()
        if total:
            lines.append(_Line("Battles", 30, total))
        hidden["kinds of foe met"] = len(self.foes)

        # Items
        held = last.items if last is not None else {}
        for name in sorted(self.items, key=lambda n: (n not in held, -self.items[n].last, n)):
            text = self._item_line(name, held)
            if text:
                prio = 52 if name in held else 25
                if in_battle and name in held:
                    prio += 10
                if _matches(goal, name):
                    prio += 15
                lines.append(_Line("Items", prio, text))
        got_held = [n for n in sorted(self.got, key=lambda n: (-self.got[n].act, n)) if n in held]
        if got_held:
            bears = any(_matches(goal, n) or self.got[n].place == location for n in got_held)
            parts = [self._got_words(n, now) for n in got_held]
            lines.append(_Line("Items", 45 if bears else 35, "Where you got what you hold, latest first: ", parts,
                               most=MAX_GOT_SHOWN))

        # Places
        if explorer is not None:
            lines += self._place_lines(explorer, here, location, goal, hops or {}, last, stop_words, now, hidden)

        # Story
        if asked:
            lines.append(_Line("Story", 58, f"Still standing: {asked}"))
        if self.story:
            parts = [f"{_cap_fact(s.fact)} in {s.place} ({_ago(now, s.act)})" for s in self.story]
            lines.append(_Line("Story", 36, "", parts))

        return _render(lines, tokens, hidden, BATTLE_SHARES if in_battle else SHARES)

    def _foe_line(self, sp: str, moves_now: Sequence[str], now: int, full: bool) -> str | None:
        """What is known of one foe species: earlier battles with it and how they ended, how the player's moves
        fared on it, the moves it used and how they fared; None when nothing is known."""
        r = self.foes.get(sp)
        head = f"Now against {sp}" if full else sp
        bits = []
        if r is not None and r.battles:
            outs = []
            for kind, counts in (("wild", r.wild), ("trainer", r.trainer)):
                if not counts:
                    continue
                n = sum(counts.values())
                how = ", ".join(f"{v} {k}" for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])) if v)
                outs.append(f"{n} {'wild' if kind == 'wild' else 'with a trainer'} ({how})")
            bits.append(("earlier battles with it: " if full else "battles with it: ") + ", ".join(outs))
        judged = []
        for (move, foe), rec in sorted(self.mine.items(), key=lambda kv: (kv[0][0] not in moves_now, -kv[1].used, kv[0])):
            if foe != sp or not rec.used:
                continue
            judged.append(f"{move} {_judged(rec, against=True)}")
        if judged:
            bits.append("your moves on it: " + "; ".join(judged))
        if r is not None and r.moves:
            theirs = [f"{m}{' (' + _judged(rec, against=False) + ')' if _any_result(rec) else ''}"
                      for m, rec in sorted(r.moves.items(), key=lambda kv: (-kv[1].used, kv[0]))]
            bits.append("its moves seen: " + ", ".join(theirs))
        return f"{head}: " + "; ".join(bits) + "." if bits else None

    def _move_lines(self, moves_now: Sequence[str], foe_now: str | None) -> list[tuple[str, str]]:
        """Per move the party knows now that the game judged at least once: the foes it was super
        effective, not very effective or of no effect against."""
        out = []
        for move in moves_now:
            groups: dict[str, list[tuple[str, int]]] = {"super": [], "weak": [], "none": []}
            for (mv, foe), rec in self.mine.items():
                if mv != move:
                    continue
                for k in groups:
                    n = getattr(rec, k)
                    if n:
                        groups[k].append((foe, n))
            if not any(groups.values()):
                continue
            words = {"super": "super effective against", "weak": "not very effective against",
                     "none": "no effect on"}
            bits = []
            for k in ("super", "weak", "none"):
                g = sorted(groups[k], key=lambda fn: (fn[0] != foe_now, -fn[1], fn[0]))
                if not g:
                    continue
                shown = [f"{f} ({_times(n)})" for f, n in g[:MAX_FOES_PER_MOVE]]
                more = f" and {len(g) - MAX_FOES_PER_MOVE} more" if len(g) > MAX_FOES_PER_MOVE else ""
                bits.append(f"{words[k]} {', '.join(shown)}{more}")
            out.append((move, f"{move}: the game said it was " + "; ".join(bits) + "."))
        return out

    def _battle_totals(self) -> str | None:
        parts = []
        for kind, word in (("wild", "wild"), ("trainer", "with trainers")):
            counts = self.battles.get(kind) or {}
            n = sum(counts.values())
            if not n:
                continue
            how = ", ".join(f"{v} {k}" for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])) if v)
            parts.append(f"{n} {word} ({how})")
        return ("Battles counted so far: " + "; ".join(parts) + ".") if parts else None

    def _item_line(self, name: str, held: dict[str, int]) -> str | None:
        r = self.items[name]
        bits = []
        if r.used:
            if r.caught or r.broke_free:
                thrown = []
                if r.caught:
                    thrown.append(f"caught {_times(r.caught)}")
                if r.broke_free:
                    thrown.append(f"broke free {_times(r.broke_free)}")
                bits.append(f"thrown {_times(r.used)}: " + ", ".join(thrown))
            else:
                said = []
                if r.hp:
                    hp = r.hp
                    said.append(f"restored {hp[0]} HP" if len(hp) == 1 else f"restored {hp[0]} to {hp[-1]} HP")
                said += [f'"{t}"' + (f" ({_times(n)})" if n > 1 else "") for t, n in
                         sorted(r.effects.items(), key=lambda kv: (-kv[1], kv[0]))[:2]]
                bits.append(f"used {_times(r.used)}" + (": " + ", ".join(said) if said else ""))
        if r.no_effect:
            bits.append(f'"It won\'t have any effect." {_times(r.no_effect)}, and it stayed in the bag')
        if not bits:
            return None
        have = f" (you hold {held[name]})" if name in held else " (none left)"
        return f"{name}{have}: " + "; ".join(bits) + "."

    def _got_words(self, name: str, now: int) -> str:
        g = self.got[name]
        return f"{name} ({g.how} in {g.place}, {_ago(now, g.act)})"

    # --- places ---------------------------------------------------------------------------------

    def _place_lines(self, ex, here: str | None, location: str, goal: set[str], hops: dict[str, int],
                     last: Reading | None, stop_words, now: int, hidden: dict[str, int]) -> list["_Line"]:
        from harness.gen3.explore import _groups      # the exits as the explored text groups them
        out: list[_Line] = []
        maps = dict(ex.maps)
        label = {k: m.name for k, m in maps.items()}

        def dist(k: str) -> tuple[int, int, str]:
            return (hops.get(k, 999), -maps[k].visit, k)

        def away(k: str) -> str:
            h = hops.get(k)
            if k == here:
                return " (here)"
            return f" ({h} exit{'s' if h != 1 else ''} away)" if h is not None else " (no way known from here)"

        low = bool(last is not None and last.low)
        for kind, pattern, prio in (("Pokémon Centers", r" - Pokémon Center\b", 72 if low else 46),
                                    ("Marts", r" - (Mart|Department Store)\b", 40),
                                    ("Gyms", r" - Gym\b", 44)):
            towns: dict[str, tuple[str, bool]] = {}
            for k in sorted(maps, key=dist):
                m = re.search(pattern, label[k])
                if not m:
                    continue
                town = label[k][:m.start()]
                if town in towns:
                    continue
                h = hops.get(k)
                words = town + ("" if h is None else " (here)" if k == here
                                else f" ({h} exit{'s' if h != 1 else ''} away)")
                if kind == "Gyms":
                    leaders = [p for p in maps[k].people.values() if p.name and p.name.startswith("LEADER")]
                    if leaders:
                        words += ", " + ", ".join(f"{p.name} {'beaten' if p.beaten else 'not beaten yet'}"
                                                  for p in leaders)
                towns[town] = (words, h is not None or k == here)
            if towns:
                reach = [w for w, ok in towns.values() if ok]
                far = [w for w, ok in towns.values() if not ok]
                parts = reach + ([f"with no way known from here: {', '.join(far)}"] if far else [])
                p = prio + (15 if any(_matches(goal, t) for t in towns) else 0)
                out.append(_Line("Places", p, f"{kind} you have been in, nearest first: ", parts))

        # the places one way out from here, and those the goals' rarer words name
        weight = _word_weights(maps.values())
        score = {k: _place_score(goal, maps[k], weight) for k in maps if k != here}
        named = sorted((k for k, v in score.items() if v >= NAMED_SCORE), key=lambda k: (-score[k], dist(k)))
        named = named[:MAX_NAMED_PLACES]
        # a place of several parts (WP7.43) is spoken of part by part: its own ways out, people and distance
        units: list[tuple[str, int | None, int | None]] = []
        for k in maps:
            if k == here:
                continue
            for part in _parts.units(ex, maps[k]):
                h = hops.get(k) if part is None else _unit_hops(ex, here, maps[k], part)
                units.append((k, part, h))
        near = sorted((u for u in units if u[2] == 1), key=lambda u: (dist(u[0]), u[1] or 0))
        by_name = [u for k in named for u in units if u[0] == k]
        shown: list[tuple[str, int | None]] = []
        for k, part, h in by_name + near:
            if (k, part) in shown or len(shown) >= MAX_PLACES_SHOWN:
                continue
            shown.append((k, part))
            by_goal = k in named and h != 1
            words = _place_words(maps[k], _groups, goal, weight, only_goal=by_goal,
                                 inside=_parts.inside(ex, maps[k], part), dest=_exit_dest(ex, k))
            if not words:
                continue
            far = (f" ({h} exit{'s' if h != 1 else ''} away)" if h is not None else " (no way known from here)")
            name = _parts.unit_name(ex, maps[k], part)
            p = (60 if k in named else 50) - len(shown)
            out.append(_Line("Places", p, f"{name}{far}: ", words, most=1 + MAX_PEOPLE_PER_PLACE))
        # stops in force anywhere
        stops = []
        for k in sorted(maps, key=dist):
            for t in ex.active_stops(k):
                said = stop_words(k, t) if stop_words is not None else "by a message"
                stops.append((k, f"in {maps[k].name} at ({t[0]},{t[1]}), {said}"))
        if stops:
            here_first = [w for k, w in stops if k == here] + [w for k, w in stops if k != here]
            out.append(_Line("Places", 55 if any(k == here for k, _ in stops) else 38,
                             "The way was stopped, and still is: ", here_first))
        hidden["places been in"] = len(maps)
        return out


NAMED_SCORE = 0.5
"""A goal word names a place when it weighs this much: a word in one place weighs 1, in two places 0.5
("captain", "poison" on one sign); "center", "gym", "anne" (every room of the ship) weigh little."""
MAX_NAMED_PLACES = 3


_CAPS = re.compile(r"[A-Z0-9][A-Z0-9éÉ'.]*[A-Z0-9éÉ]")


def _caps_words(text: str) -> set[str]:
    """The words the game wrote in capitals (names: VERMILION, S.S. ANNE, CUT, MISTY, CAPTAIN), folded: what the
    goals are matched with in people's words and signs. Plain words ("small", "poison", "there's") matched too
    much: a goal "Check the small tree" named a forest because someone there said "RATTATA may be small"."""
    out: set[str] = set()
    for w in _CAPS.findall(text or ""):
        out |= set(re.findall(r"[a-z0-9éè']+", _fold(w)))
    return out


def _place_text(m) -> set[str]:
    """The words a goal can name a place by: every word of its name, and the capital words of its people's names
    and words and of its signs."""
    words = set(re.findall(r"[a-z0-9éè']+", _fold(m.name)))
    for p in m.people.values():
        if not p.gone:
            words |= _caps_words(f"{p.name or ''} {p.speaker or ''} {p.quote or ''}")
    for t in m.signs.values():
        words |= _caps_words(t)
    return words


def _word_weights(memories) -> dict[str, float]:
    """1 / the number of places whose name, people and signs hold the word."""
    df: dict[str, int] = {}
    for m in memories:
        for w in _place_text(m):
            df[w] = df.get(w, 0) + 1
    return {w: 1 / n for w, n in df.items()}


def _rare(goal: set[str], weight: dict[str, float]) -> set[str]:
    """The goal words rare enough to name a place (``NAMED_SCORE``)."""
    return {w for w in goal if weight.get(w, 0.0) >= NAMED_SCORE}


def _place_score(goal: set[str], m, weight: dict[str, float]) -> float:
    """How much of the goals' rarer words (``_rare``) the place's name, its people's words and its signs hold:
    0 when none."""
    if not goal:
        return 0.0
    return sum(weight[w] for w in _rare(goal, weight) & _place_text(m))


def _quote(text: str) -> str:
    """A person's or sign's words as the memory keeps them, without the choices of a question ("> YES NO")."""
    text = _flat(text).split(" > ")[0].rstrip()
    return _cut(text)


def _unit_hops(ex, here: str | None, m, part: int | None) -> int | None:
    try:
        return _parts.unit_hops(ex, here, m, part) if here is not None else None
    except Exception:  # noqa: BLE001 - distances only order and label the places
        return None


def _exit_dest(ex, key: str):
    """Where an exit group of map ``key`` leads, with the part it leads into (``parts.exit_dest``), or None."""
    try:
        return _parts.exit_dest(ex, key)
    except Exception:  # noqa: BLE001
        return None


def _place_words(m, groups_of, goal: set[str], weight: dict[str, float], only_goal: bool = False,
                 inside=None, dest=None) -> list[str]:
    """What is known of a place, as fragments: where its ways out used lead (a way to another town or route
    by its side, a building by its door), then the people talked to with their first words and the signs read,
    those with the goals' rarer words first. ``only_goal``: only what holds one of those words (the ways out
    only when the place's own name does)."""
    parts: list[str] = []
    rare = _rare(goal, weight)
    if only_goal and not (rare & set(re.findall(r"[a-z0-9éè']+", _fold(m.name)))):
        groups_of = lambda _m: ()  # noqa: E731
    town = m.name.split(" - ")[0] + " - "
    ways: dict[str, str] = {}
    for g in groups_of(m):
        if not (g.used or g.came_from) or (inside is not None and not inside(g.kind, g.tiles[0])):
            continue
        to = (dest(g) if dest is not None else None) or g.leads_to or g.came_from
        if not to:
            continue
        short = to[len(town):] if to.startswith(town) else to
        if short in ways:
            continue
        if g.kind == "edge":
            where = f"({g.label()})"
        else:
            xs = sorted({t[0] for t in g.tiles})
            ys = sorted({t[1] for t in g.tiles})
            where = (f"({xs[0] if len(xs) == 1 else f'{xs[0]}..{xs[-1]}'},"
                     f"{ys[0] if len(ys) == 1 else f'{ys[0]}..{ys[-1]}'})")
        ways[short] = f"{short} {where}"
    if ways:
        parts.append("ways out lead to " + ", ".join(ways.values()))

    def rank(text: str) -> float:
        return -sum(weight[w] for w in rare & _caps_words(text))

    said = []
    for p in m.people.values():
        if p.gone or not (p.quote or p.beaten) or (inside is not None and not inside(None, (p.x, p.y))):
            continue
        if p.quote:
            verb = "showed" if p.category == "thing" else "said"
            text = f'{p.who} ({p.x},{p.y}) {verb} "{_quote(p.quote)}"'
        else:
            text = f"{p.who} ({p.x},{p.y}) beaten"
        said.append((rank(text), not p.name, text))
    for t, txt in sorted(m.signs.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        if inside is not None and not inside(None, t):
            continue
        text = f'sign ({t[0]},{t[1]}) "{_quote(txt)}"'
        said.append((rank(text), True, text))
    said.sort(key=lambda r: (r[0], r[1]))
    parts += [text for r, _, text in said if r < 0 or not only_goal]
    return parts


def _cap_fact(fact: str) -> str:
    fact = fact[0].upper() + fact[1:] if fact else fact
    return fact.replace("You received", "Received").replace("You reached", "Reached")


def _judged(rec: MoveRecord, against: bool) -> str:
    bits = [f"used {_times(rec.used)}"]
    for k, word in (("super", "super effective"), ("weak", "not very effective"), ("none", "no effect"),
                    ("missed", "missed"), ("failed", "failed")):
        n = getattr(rec, k)
        if n:
            bits.append(f"{word} {_times(n)}")
    if against and rec.ko:
        bits.append(f"it fainted right after {_times(rec.ko)}")
    return ", ".join(bits)


def _any_result(rec: MoveRecord) -> bool:
    return bool(rec.super or rec.weak or rec.none or rec.missed or rec.failed)


# --- goal words ------------------------------------------------------------------------------------

_STOP = frozenset("""a an and the of to in on at for from with by into onto out up down back next new more
most all any some this that these those it its is are be was were been get got go goes going find look
explore exploring talk talking speak visit check try use using reach return head leave enter way ways
place places area room house floor city town route road path left right north south east west part
pokemon pokémon trainer trainers item items battle battles fight thing things people person someone
everything anything nothing new top first last again sign signs npc npcs door doors exit exits stairs edge
side sides middle without through near nearby inside outside around inside more remaining thoroughly every
hints hint might maybe perhaps possibly likely probably instead still also just only even very much many
there there's here where which what when while who whom whose why how than then them they their there's
have has had haven't hasn't don't doesn't didn't can't cannot could would should will shall must need needs
want wants make made take takes give gives keep kept see seen saw know known think said says tell told
about above below after before under over between because since until unless already yet other others
same such each both either neither again ever never always some someone something somewhere anywhere
found finding""".split())


def _goal_words(texts: Sequence[str]) -> set[str]:
    out: set[str] = set()
    for t in texts or ():
        for w in re.findall(r"[a-z0-9éè']+", _fold(str(t))):
            w = w.strip("'")
            if len(w) >= 3 and w not in _STOP and not w.isdigit():
                out.add(w)
    return out


def _matches(goal: set[str], text: str) -> bool:
    if not goal:
        return False
    words = set(re.findall(r"[a-z0-9éè']+", _fold(text)))
    return bool(goal & words)


# --- rendering -------------------------------------------------------------------------------------

_TOPICS = ("Battles", "Items", "Places", "Story")


@dataclass
class _Line:
    topic: str
    prio: int
    head: str
    parts: list[str] | None = None
    """Fragments after ``head``, joined by "; ", that may be cut to fit (with "and N more")."""
    most: int | None = None
    """At most this many fragments, whatever room is left."""

    def render(self, n: int | None = None) -> str:
        if self.parts is None:
            return self.head
        top = len(self.parts) if self.most is None else min(len(self.parts), self.most)
        parts = self.parts[:top if n is None else min(n, top)]
        more = len(self.parts) - len(parts)
        text = self.head + "; ".join(parts) + (f"; and {more} more" if more else "")
        return text if text.endswith(".") else text + "."


SHARES = {"Battles": 0.3, "Items": 0.2, "Places": 0.35, "Story": 0.15}
"""Each topic's share of the budget in the first pass; what is left goes to the best lines left in the second."""
BATTLE_SHARES = {"Battles": 0.5, "Items": 0.25, "Places": 0.15, "Story": 0.1}
"""The shares while a battle is going on."""


def _fit(ln: _Line, room: int) -> str:
    """``ln`` as long as fits in ``room`` tokens (fragments cut), or ""."""
    text = ln.render()
    if _tokens(text) + 1 <= room:
        return text
    if ln.parts:
        n = len(ln.parts) - 1
        while n >= 1:
            text = ln.render(n)
            if _tokens(text) + 1 <= room:
                return text
            n -= 1
    return ""


def _render(lines: list[_Line], tokens: int, hidden: dict[str, int],
            shares: dict[str, float] = SHARES) -> str | None:
    lines = [ln for ln in lines if ln.head or ln.parts]
    if not lines:
        return None
    order = sorted(range(len(lines)), key=lambda i: -lines[i].prio)
    chosen: dict[int, str] = {}
    room = tokens - 2 * len(_TOPICS) - 12          # the topic headings and the count line
    used = 0
    for topic, share in shares.items():            # first pass: each topic within its share
        cap = int(room * share)
        spent = 0
        for i in order:
            if lines[i].topic != topic:
                continue
            text = _fit(lines[i], cap - spent)
            if text:
                chosen[i] = text
                spent += _tokens(text) + 1
        used += spent
    for i in order:                                # second pass: the best lines left, in what is left
        if i in chosen:
            continue
        text = _fit(lines[i], room - used)
        if text:
            chosen[i] = text
            used += _tokens(text) + 1
    for i in order:                                # a line cut in the first pass may grow into what is left
        if i not in chosen:
            continue
        grown = _fit(lines[i], room - used + _tokens(chosen[i]) + 1)
        if grown and _tokens(grown) > _tokens(chosen[i]):
            used += _tokens(grown) - _tokens(chosen[i])
            chosen[i] = grown
    if not chosen:
        return None
    out = []
    for topic in _TOPICS:
        mine = [i for i in order if i in chosen and lines[i].topic == topic]
        if mine:
            out.append(f"{topic}:")
            out += [f"- {chosen[i]}" for i in mine]
    cut = len(lines) - len(chosen)
    rest = []
    if cut:
        rest.append(f"{cut} more line{'s' if cut != 1 else ''} did not fit")
    counts = [f"{n} {what}" for what, n in hidden.items() if n]
    if counts:
        rest.append("in all: " + ", ".join(counts))
    if rest:
        out.append("(" + "; ".join(rest) + ".)")
    return "\n".join(out)
