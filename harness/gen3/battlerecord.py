"""The player's own record of wild battles fought while trying to catch (WP8.45, the ``battle_record`` switch).

The hosted Qwen 4 replay probes of the Dec 6, 2026 live game (WP6.10, WP6.10b; Route 25, the pinned goal "Catch a
new pokemon") found that a plan line alone did nothing, while a tally of the player's own earlier wild battles held
under a catch goal, graded from RAM, raised the share of low-HP battle-menu turns that threw a ball from 24% to 50%,
and the player's own last catch beside it to 61%, and cut foes knocked out from 48% to 4 to 9%. This is that record:
true state of the player's own past, never game knowledge (nothing of what a ball does or when to throw one).

``BattleRecord.see(data, act)`` is handed every settled reading's facts data (``Facts.data``, which is also what a
turn record logs as ``facts``, so a record rebuilt from a log agrees with the live one; ``from_log``) and the
adapter's act clock (``EventLog.acts``). A wild battle opens at the first battle reading whose ``gBattleOutcome`` is
0 (the game clears it when a battle is set up, ``battle_main.c``; the transition and the walk back to the field
still show the last battle's outcome, and so does the battle screen the game returns to after a caught Pokémon is
named, so neither opens a battle) and closes at the first reading outside battle, with ``gBattleOutcome`` then. A
battle with the trainer flag at any reading is not kept, nor one the game plays by itself (the old man's, the
Pokédude's). While a battle is open each reading's POKé BALLS pocket is compared with the one before: the last ball
whose count fell is the ball the battle's catch was made with. ``end_act(seen_text, act)`` reads the act's boxes
for the open battle and one closed in the act: who used a move last before "Wild X fainted!", and who "fled from
battle!" (Teleport, which the game records as ``B_OUTCOME_PLAYER_TELEPORTED`` whoever used it).

Whether a battle began while catching is decided by the goals: ``text(words, ...)`` is called with the texts of the
pinned goals, goals and side goals on every prompt (the core asks every turn whatever the switch says), and the
first call while a battle is open fixes the battle's ``catching`` from them (the goals the act that began it was
played under, the reply's own writes included); a battle that closes before any call takes the goals of the last
call. A goal is about catching when its words hold, ignoring case and accents, "catch" or "capture" (not "catch
up"), "new pokemon", or a ball to throw ("poke ball", "great ball", "ultra ball", "throw a ball"; never "item
ball"): ``catch_goal``. A light reading of the model's own words, no game knowledge; a generic core test is not
possible, so the adapter decides.

``text`` gives, only while the last reading is a wild battle and a catch goal is held, the lines the facts carry
right after the opponent and active lines (``with_lines``):

- ``Your last 5 wild battles while trying to catch: 0 caught; 5 times the foe fainted from your own move; 0 times
  it fled or teleported away; 0 times you ran.``: the last ``TALLY`` (5) closed battles that began while catching
  (the battle going on is not counted). "From your own move": the last box before the foe's faint box that says
  something was used or hurt someone was one of the player's Pokémon using a move ("RED used POKé BALL!", the
  trainer's item, does not count); a foe that fainted otherwise (its own Selfdestruct, poison, recoil, hitting
  itself in its confusion, or no box read; since WP8.48 also after the player's own Pokémon hit itself in its
  confusion, when what hurt the foe last is no longer known) is counted as
  "fainted otherwise", a battle lost as "you lost", and anything else as "ended another way", each clause only
  when its count is not 0. Shown once at least one such battle has closed.
- ``Your last catch: in the Caterpie battle 12 turns ago, in Route 25, you threw a Poké Ball and caught it.``: the
  last wild battle that ended in a catch, under a catch goal or not; "a ball" when the ball was not seen used.

"N turns ago" counts the core's turns (WP8.53's fix; the turn of each ``text`` call), not the adapter's act clock:
the clock also counts each of an operator's manual presses (in the Qwen 4 game of Dec 6, T8831 read "230 turns
ago" for a catch 154 turns back, after 7 manual turns of 76 presses). A battle is stamped with the turn of the
last ``text`` call before it closed (``closed_turn``); an entry without one (a sidecar from before) falls back to
the act clock. The record also keeps every catch apart (``catches``, at most ``KEPT_CATCHES``) and, from the
closing act's boxes, where the game said the caught Pokémon went ("ODDISH was transferred to BILL'S PC.":
``sent_to``), and the first turn it saw (``since_turn``), for ``catchfacts.py``.

Names are the facts' (species as the opponent line, balls as the bag line). Kept in the adapter sidecar as
``battle_record`` (``to_json`` / ``load_json``): a checkpoint load adds the saved battles to the live ones and
takes the saved open battle, as the event log does; ``resume`` with ``keep_memory`` false starts with none. Reads
nothing and steps nothing itself.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, Sequence

DEMONSTRATION_TYPES = (1 << 9) | (1 << 16)
"""BATTLE_TYPE_OLD_MAN_TUTORIAL | BATTLE_TYPE_POKEDUDE (include/constants/battle.h; ``mode.DEMONSTRATION_TYPES``)."""

TALLY = 5
"""How many of the last battles fought while catching the tally counts."""
KEPT = 40
"""Closed battles kept (the last catch is kept apart, however old)."""
BALL_POCKET = "Poké Balls"
KEPT_CATCHES = 100
"""Catches kept (``catches``), whatever ``KEPT`` drops."""


def _kept(battles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The closed battles kept (oldest first): the last ``KEPT``, and the last ``TALLY`` fought while catching
    however old (WP7.75: the cut came before the filter, so 40 plain wild battles after a catch goal emptied the
    tally: Terra's record held 0 catching battles from turn 1450 on)."""
    tail = battles[-KEPT:]
    keep = {id(e) for e in [e for e in battles if e.get("catching")][-TALLY:]} | {id(e) for e in tail}
    return [e for e in battles if id(e) in keep]

_USED = re.compile(r"^(?:(Foe|Wild) )?(.+?) used (.+?)!$")
_FAINTED = re.compile(r"^(?:(Foe|Wild) )?(.+?) fainted!$")
_FLED = re.compile(r"^(?:(Foe|Wild) )?(.+?) fled from battle!$")
_HURT = re.compile(r"^(?:Foe|Wild) .+?(?: is hurt by | is hit with recoil| is buffeted by |'s health is sapped by "
                   r"| is pelted by | kept going and crashed| is afflicted by | is locked in a | cut its own HP"
                   r"|'s PERISH count fell)")
"""The foe hurt by something other than a move used on it (battle_message.c: sText_PkmnHurtByPoison, ...ByBurn,
sText_PkmnHurtBy, sText_PkmnHitWithRecoil, sText_PkmnBuffetedBySandstorm, sText_PkmnSappedByLeechSeed; since
WP8.48 sText_PkmnPeltedByHail, sText_PkmnCrashed, sText_PkmnAfflictedByCurse, sText_PkmnLockedInNightmare,
sText_PkmnLaidCurse / sText_PkmnCutHPMaxedAttack, sText_PkmnPerishCountFell)."""
_HURT_FOE = re.compile(r"(?: took (?:Foe|Wild) .+ with it!$|'s .+ hurt (?:Foe|Wild) .+!$)")
"""The foe hurt or taken down by something of the player's side that is no move used on it (sText_PkmnTookFoe,
Destiny Bond; sText_PkmnHurtsWith, an ability such as ROUGH SKIN)."""
_CONFUSED = re.compile(r"^(?:(Foe|Wild) )?(.+?) is confused!$")
"""sText_PkmnIsConfused: the Pokémon about to act is confused (its side: the prefix)."""
_SELF_HIT = "It hurt itself in its confusion!"
_SENT = re.compile(r"^.+? was transferred to (BILL'S PC|Someone's PC|SOMEONE'S PC)\.")
"""Text_MonSentToBoxInBillsPC / ...SomeonesPC (data/text/pc_transfer.inc): where a caught Pokémon went when the
party was full (WP8.53)."""
_SENT_FULL = re.compile(r"^BOX .+? on (BILL'S PC|Someone's PC|SOMEONE'S PC) was full\.")
"""Text_MonSentToBox...BoxFull: that PC's box was full, so another box of it took the Pokémon."""
"""sText_ItHurtConfusion: the confused Pokémon of the box before hit itself instead of using a move."""

_CATCH = re.compile(r"\b(?:catch(?:es|ing)?|captur(?:e|es|ed|ing))\b(?! up\b)")
_NEW_MON = re.compile(r"\bnew pokemon\b")
_BALL = re.compile(r"\b(?:poke ?balls?|pokeballs?|great balls?|ultra balls?|master balls?|net balls?|"
                   r"(?:throw|throwing|threw)\b(?:(?!\bitem\b)[^.]){0,20}\bballs?)\b")

BUCKETS = ("caught", "fainted_own", "away", "ran", "fainted_other", "lost", "other")


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def catch_goal(words: Iterable[str]) -> str | None:
    """The first of ``words`` (goal texts) that is about catching (see the module docstring), or None."""
    for text in words:
        if not isinstance(text, str):
            continue
        folded = _fold(text)
        if _CATCH.search(folded) or _NEW_MON.search(folded) or _BALL.search(folded):
            return text
    return None


def _flat(text: str) -> str:
    return " ".join(str(text).split())


def _ago(now: int, act: int) -> str:
    """As the event log words it (``events._ago``): the act just played is 1 turn ago."""
    ago = max(1, now - act + 1)
    return "1 turn ago" if ago == 1 else f"{ago} turns ago"


def _times(n: int) -> str:
    return "1 time" if n == 1 else f"{n} times"


def _balls(data: dict[str, Any]) -> dict[str, int] | None:
    bag = (data.get("snapshot") or {}).get("bag")
    if not isinstance(bag, dict):
        return None
    out: dict[str, int] = {}
    for slot in bag.get(BALL_POCKET) or ():
        if isinstance(slot, dict) and slot.get("name"):
            out[str(slot["name"])] = out.get(str(slot["name"]), 0) + int(slot.get("quantity") or 0)
    return out


def _foe(battle: dict[str, Any] | None) -> str | None:
    for b in (battle or {}).get("battlers") or ():
        if isinstance(b, dict) and b.get("side") == "opponent" and not b.get("absent") and b.get("species"):
            return str(b["species"])
    return None


def bucket(entry: dict[str, Any]) -> str:
    """How a closed battle ended, for the tally (``BUCKETS``)."""
    outcome = entry.get("outcome")
    if outcome == "caught":
        return "caught"
    if outcome == "won":
        return "fainted_own" if entry.get("fainted_after") == "you" else "fainted_other"
    if outcome == "ran":
        return "ran"
    if outcome == "teleported":       # B_OUTCOME_PLAYER_TELEPORTED: whoever used Teleport (or Roar, Whirlwind)
        fled = entry.get("fled")
        return "ran" if fled == "you" else "away" if fled == "foe" else "other"
    if outcome in ("mon fled", "mon teleported"):
        return "away"
    if outcome in ("lost", "drew"):
        return "lost"
    return "other"


def tally_line(entries: Sequence[dict[str, Any]]) -> str | None:
    """The tally of ``entries`` (closed battles fought while catching, oldest first), or None for none."""
    if not entries:
        return None
    n = {b: 0 for b in BUCKETS}
    for e in entries:
        n[bucket(e)] += 1
    k = len(entries)
    head = "Your last wild battle while trying to catch" if k == 1 else f"Your last {k} wild battles while trying to catch"
    parts = [f"{n['caught']} caught", f"{_times(n['fainted_own'])} the foe fainted from your own move",
             f"{_times(n['away'])} it fled or teleported away", f"{_times(n['ran'])} you ran"]
    if n["fainted_other"]:
        parts.append(f"{_times(n['fainted_other'])} the foe fainted otherwise")
    if n["lost"]:
        parts.append(f"{_times(n['lost'])} you lost")
    if n["other"]:
        parts.append(f"{_times(n['other'])} it ended another way")
    return f"{head}: " + "; ".join(parts) + "."


def turns_ago(entry: dict[str, Any], now: int, turn: int | None = None) -> str:
    """When ``entry`` closed: by the core's turns when both its ``closed_turn`` and ``turn`` (the turn of the
    prompt) are known (the act of turn T is 1 turn ago at turn T+1), else by the act clock (WP8.53's fix)."""
    if turn is not None and isinstance(entry.get("closed_turn"), int):
        ago = max(1, int(turn) - int(entry["closed_turn"]))
        return "1 turn ago" if ago == 1 else f"{ago} turns ago"
    return _ago(now, int(entry.get("closed", entry.get("act", now))))


def catch_line(entry: dict[str, Any] | None, now: int, turn: int | None = None) -> str | None:
    """The line of the last catch, or None."""
    if not entry:
        return None
    species = entry.get("species") or "wild Pokémon"
    ball = f"a {entry['ball']}" if entry.get("ball") else "a ball"
    place = f", in {entry['place']}" if entry.get("place") else ""
    return (f"Your last catch: in the {species} battle {turns_ago(entry, now, turn)}"
            f"{place}, you threw {ball} and caught it.")


def with_lines(facts_text: str, lines: Sequence[str]) -> str:
    """``facts_text`` with ``lines`` right after its opponent and active lines (``facts._facts_text``: the battle
    lines follow "Mode:"), or at its end when it has none."""
    rows = facts_text.split("\n")
    at = None
    for i, row in enumerate(rows):
        if row.startswith("Opponent") or row.startswith("Your active Pokémon:"):
            at = i + 1
    if at is None:
        return "\n".join([*rows, *lines])
    return "\n".join([*rows[:at], *lines, *rows[at:]])


class BattleRecord:
    """See the module docstring."""

    def __init__(self) -> None:
        self.battles: list[dict[str, Any]] = []
        """Closed wild battles, oldest first (the last ``KEPT``, plus the last ``TALLY`` catching ones: ``_kept``)."""
        self.current: dict[str, Any] | None = None
        """The wild battle going on: ``act``, ``place``, ``species``, ``catching`` (None until decided),
        ``balls`` (the last reading's pocket), ``ball``, ``last_used``, ``fainted_after``, ``fled``, ``trainer``,
        ``demo``."""
        self.last_catch: dict[str, Any] | None = None
        self.catching = False
        """A catch goal was held at the last ``text`` call."""
        self._closed: list[dict[str, Any]] = []
        """Battles closed since the last ``end_act`` (their closing act's boxes still to read)."""
        self._last_battle = False
        """The last reading was a wild battle the record keeps (for ``text``)."""
        self._player: str | None = None
        """The player's name, as the readings give it: "RED used POKé BALL!" is an item, not a move."""
        self.catches: list[dict[str, Any]] = []
        """Every catch the record saw, oldest first (at most ``KEPT_CATCHES``; ``KEPT`` does not drop them)."""
        self.since_turn: int | None = None
        """The first turn a ``text`` call gave (the record's own start; None before any)."""
        self._turn: int | None = None
        """The turn of the last ``text`` call: the act after it belongs to that turn."""

    def reset(self) -> None:
        self.__init__()

    # --- readings -----------------------------------------------------------------------------

    def see(self, data: dict[str, Any], act: int) -> None:
        """One settled reading's facts data (``Facts.data`` or a logged turn's ``facts``)."""
        mode = data.get("mode")
        snap = data.get("snapshot") or {}
        outcome = snap.get("last_battle_outcome")
        if snap.get("player_name"):
            self._player = str(snap["player_name"])
        if mode == "battle":
            battle = data.get("battle") if isinstance(data.get("battle"), dict) else None
            cur = self.current
            if cur is None:
                if outcome not in ("none", None):
                    self._last_battle = False
                    return          # a transition, or the tail of a battle that has ended
                cur = self.current = {"act": act, "place": data.get("location"), "species": None,
                                      "catching": None, "balls": _balls(data), "ball": None}
                if self._turn is not None:
                    cur["turn"] = self._turn
            if battle is not None:
                if battle.get("is_trainer"):
                    cur["trainer"] = True
                if int(battle.get("type_flags") or 0) & DEMONSTRATION_TYPES:
                    cur["demo"] = True
                cur["species"] = cur.get("species") or _foe(battle)
            self._balls_seen(cur, data)
            self._last_battle = not (cur.get("trainer") or cur.get("demo"))
            return
        self._last_battle = False
        cur = self.current
        if cur is None:
            return
        self.current = None
        self._balls_seen(cur, data)
        if cur.get("trainer") or cur.get("demo"):
            return
        cur["outcome"] = outcome
        cur["closed"] = act
        if self._turn is not None:
            cur["closed_turn"] = self._turn
        if cur.get("catching") is None:
            cur["catching"] = self.catching
        cur.pop("balls", None)
        self.battles.append(cur)
        self.battles = _kept(self.battles)
        self._closed.append(cur)
        if outcome == "caught":
            self.last_catch = cur
            self.catches.append(cur)
            del self.catches[:-KEPT_CATCHES]

    @staticmethod
    def _balls_seen(cur: dict[str, Any], data: dict[str, Any]) -> None:
        now = _balls(data)
        if now is None:
            return
        before = cur.get("balls")
        if isinstance(before, dict):
            fell = [name for name, n in before.items() if now.get(name, 0) < n]
            if len(fell) == 1:
                cur["ball"] = fell[0]
            elif fell:
                cur["ball"] = None       # two kinds at once: which one caught is not known
        cur["balls"] = now

    def end_act(self, seen_text: Iterable[str], act: int) -> None:
        """The act's text boxes, in order, for the battle closed in it and the one going on."""
        targets = [*self._closed, *([self.current] if self.current is not None else [])]
        self._closed = []
        if not targets:
            return
        boxes = [_flat(t) for t in seen_text if t and _flat(t)]
        player = _flat(self._player).upper() if self._player else None
        for entry in targets:
            confused: str | None = None     # the side of the last "X is confused!" box of this act
            for box in boxes:
                m = _USED.match(box)
                if m:
                    if m.group(1):
                        entry["last_used"] = "foe"
                    elif player and _flat(m.group(2)).upper() == player:
                        entry["last_used"] = "item"      # "RED used POKé BALL!": the trainer's item, not a move
                    else:
                        entry["last_used"] = "you"
                    confused = None
                    continue
                m = _CONFUSED.match(box)
                if m:
                    confused = "foe" if m.group(1) else "you"
                    continue
                if box == _SELF_HIT:
                    # WP8.48: the confused foe hit itself ("other"); the player's own Pokémon hitting itself hurts
                    # no foe, so what hurt the foe last is not known any more (None: a faint now is "otherwise").
                    entry["last_used"] = "other" if confused == "foe" else None
                    confused = None
                    continue
                if _HURT.match(box) or _HURT_FOE.search(box):
                    entry["last_used"] = "other"        # the foe hurt by poison, its burn, recoil, a seed, the weather
                    continue
                m = _FAINTED.match(box)
                if m and m.group(1):
                    entry["fainted_after"] = entry.get("last_used")
                    continue
                m = _FLED.match(box)
                if m:
                    entry["fled"] = "foe" if m.group(1) else "you"
                    continue
                m = _SENT.match(box) or _SENT_FULL.match(box)
                if m:
                    entry["sent_to"] = "BILL'S PC" if m.group(1).upper().startswith("BILL") else "SOMEONE'S PC"

    # --- the text -----------------------------------------------------------------------------

    def text(self, words: Sequence[str], now: int, turn: int | None = None) -> tuple[list[str], str | None]:
        """The lines for the facts of this prompt and the catch goal they were shown for (see the module
        docstring), or ``([], goal)`` when nothing is to be shown. ``words``: the pinned goals, goals and side
        goals; ``now``: the act clock; ``turn``: the core's turn of this prompt (None: ages by the act clock)."""
        if turn is not None:
            self._turn = int(turn)
            if self.since_turn is None:
                self.since_turn = int(turn)
        goal = catch_goal(words)
        self.catching = goal is not None
        if self.current is not None and self.current.get("catching") is None:
            self.current["catching"] = self.catching
        if not (self._last_battle and goal):
            return [], goal
        lines = [line for line in (tally_line([e for e in self.battles if e.get("catching")][-TALLY:]),
                                   catch_line(self.last_catch, now, turn)) if line]
        return lines, goal

    # --- checkpoints --------------------------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"battles": self.battles, "current": self.current, "last_catch": self.last_catch,
                               "catching": self.catching}
        if self.catches:            # WP8.53: absent while empty
            out["catches"] = self.catches
        if self.since_turn is not None:
            out["since_turn"] = self.since_turn
        if self._turn is not None:
            out["turn"] = self._turn
        return out

    def load_json(self, data: dict[str, Any] | None) -> None:
        """A checkpoint's record: its battles added to the live ones (by when they opened and closed), its open
        battle and last catch (the newer of the two) taken. None (a sidecar from before WP8.45) adds nothing and
        leaves no open battle: a battle the loaded game is in opens at its next reading."""
        data = data if isinstance(data, dict) else {}
        known = {(e.get("act"), e.get("closed"), e.get("species")) for e in self.battles}
        for e in data.get("battles") or ():
            if isinstance(e, dict) and (e.get("act"), e.get("closed"), e.get("species")) not in known:
                self.battles.append(dict(e))
        self.battles.sort(key=lambda e: (int(e.get("closed") or 0), int(e.get("act") or 0)))
        self.battles = _kept(self.battles)
        current = data.get("current")
        self.current = dict(current) if isinstance(current, dict) else None
        catch = data.get("last_catch")
        if isinstance(catch, dict) and (self.last_catch is None
                                        or int(catch.get("closed") or 0) >= int(self.last_catch.get("closed") or 0)):
            self.last_catch = dict(catch)
        self.catching = bool(data.get("catching", self.catching))
        known_c = {(e.get("act"), e.get("closed"), e.get("species")) for e in self.catches}
        saved = [dict(e) for e in data.get("catches") or () if isinstance(e, dict)]
        if not saved:       # a sidecar from before WP8.53: its catches are the kept battles that ended in one
            saved = [dict(e) for e in data.get("battles") or () if isinstance(e, dict) and e.get("outcome") == "caught"]
        for e in saved:
            if (e.get("act"), e.get("closed"), e.get("species")) not in known_c:
                self.catches.append(e)
        self.catches.sort(key=lambda e: (int(e.get("closed") or 0), int(e.get("act") or 0)))
        del self.catches[:-KEPT_CATCHES]
        since = data.get("since_turn")
        if isinstance(since, int) and (self.since_turn is None or since < self.since_turn):
            self.since_turn = since
        if isinstance(data.get("turn"), int) and self._turn is None:
            self._turn = int(data["turn"])
        self._closed = []
        self._last_battle = False


# --- a record rebuilt from a log ---------------------------------------------------------------

GOAL_SECTIONS = ("## Goals set by the person running this game", "## Your goals", "## Side goals")


def goals_in_prompt(prompt: str) -> list[str]:
    """The goal lines a logged prompt showed (pinned goals, goals, side goals), for ``from_log``."""
    out: list[str] = []
    take = False
    for line in (prompt or "").split("\n"):
        if line.startswith("## "):
            take = any(line.startswith(t) for t in GOAL_SECTIONS)
            continue
        if take and line.strip():
            out.append(line.strip())
    return out


def from_log(records: Iterable[dict[str, Any]], acts: dict[int, int]) -> BattleRecord:
    """A record rebuilt from logged turn records (oldest first; ``turn``, ``facts``, ``prompt``, ``skipped``,
    ``extra.seen_text``): each turn's facts (read before its act) as a reading, its prompt's goal lines as the
    goals, its act's boxes as the act. ``acts`` maps each turn whose act ran to the act clock it ran on (the
    caller counts back from a checkpoint's clock); a turn not in it played no act. The same rules as the live record, at turn granularity: a ball
    used and the battle ended in one act is still seen, since the reading after the act shows the pocket."""
    rec = BattleRecord()
    clock = None          # the act clock of the reading before a turn's act: the act before it
    for r in records:
        turn = int(r.get("turn") or 0)
        act = acts.get(turn)
        if clock is None:
            clock = (act - 1) if act is not None else 0
        facts = r.get("facts")
        if isinstance(facts, dict) and facts.get("mode"):
            rec.see(facts, clock)
        rec.text(goals_in_prompt(r.get("prompt") or ""), clock, turn)
        if act is not None:
            rec.end_act((r.get("extra") or {}).get("seen_text") or (), act)
            clock = act
    return rec
