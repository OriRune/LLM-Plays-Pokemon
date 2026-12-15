"""The player's own record with each party member's moves, at the moment a move is learned or forgotten (WP7.91, P3).

**Why.** Models overwrote their lead's attacks with field moves and took 0 PP for good ("Frenzy Plant has no PP
left, so I'll replace it with Cut", Terra game 2 T11465; Luna's Venusaur has carried Strength, Sleep Powder, Leech
Seed and Cut since T18947). At the decision the screen showed names and PP only.

**What is kept** (``MoveRecord``), per party member (personality and OT id), per move (its name as the battle text
writes it):

* ``used``: the member's own uses of the move the battle transcript attributes to it (``transcript.derive``,
  attribution "ok", the player's side), and ``fin``: those after which "Foe X fainted!" came before any other use,
  switch-in or faint, with no "missed", "But it failed!", "It doesn't affect" or "protected" box on it, for a move
  whose class is not ``status`` (a status move's foe faints from residual damage). Never a judgement of the move:
  the counts leave out every way a move helped without finishing a foe, and the text says so on every showing.
* per battle (``battles``: the last ``KEPT_BATTLES``), the counts of that battle and whether it was a trainer's, for
  the ``recent`` scope;
* ``learned``: the turn, place and how a move came, read at the end of the act in which it first appeared: a TM or HM
  whose move it is (the TM Case pocket's names carry the move) that left the bag in that act (an HM held is enough:
  HMs never leave), or the member's level having risen to its level within ``LEVEL_ACTS`` acts; otherwise only the
  turn and place (a tutor, the Move Reminder);
* ``full``: the last turn the move's PP came back to its full value from below it (an act that began below and ended
  full), with the place and, when the act whited out or an Items-pocket item's count fell, that;
* ``taught``: the last TMs and HMs taught to anyone, with whether they left the bag (party-wide, observed).

**When it is shown.** Only on the screens where a move is learned or forgotten: the question "Should a move be
deleted and replaced with X?", "Delete (an older) move to make room for X?", "Stop learning X?", "Stop trying to
teach X?" (the member from the last "<NICK> wants to learn the move X." / "<NICK> is trying to learn X." box, which
must name the same move; a nickname two members share: nothing), and the move to forget (``forget_move``, also the
Move Deleter's; the member read from the summary screen). Nothing anywhere else.

**Scopes** (``prompt.move_record_scope``): ``game``, every battle since the record began ("since turn N"); ``recent``,
the member's last ``battles`` trainer battles in which it used a move. Moves in slot order, then the move to learn; no
ranking, no type chart, no effectiveness, no sentence that a move is better.

**Sources.** Live: ``Gen3Adapter`` feeds ``end_act`` with the act's first and last facts data and its seen text, and
``close_battle`` with each battle's uses as the transcript closes it. From a log (``from_log``, for the probe and for a
sidecar rebuilt from a game): each turn record's facts, the next record's facts, the record's seen text and its
``extra.transcript`` uses (a use whose foe fainted in the next act is counted as not finishing there).
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Sequence

VERSION = 1
KEPT_BATTLES = 60
"""Battles kept for the ``recent`` scope (trainer battles and wild ones; only trainer battles are counted there)."""
RECENT_BATTLES = 4
KEPT_TAUGHT = 6
LEVEL_ACTS = 5
"""A move that appears within this many acts of the member's level rising, at that level, and from no TM or HM, was
learned on reaching it (a battle's learn question comes acts after "grew to LV. N!"; a tutor's move does not)."""
SCOPES = ("game", "recent")
NOT_FINISHING = frozenset({"missed", "failed", "none", "protected"})
FOOTER = "These counts leave out moves that helped without finishing a foe."

_LEARN_BOX = re.compile(r"(?P<nick>[^.!?]+?) (?:is trying to learn|wants to learn the move) (?P<move>[^.!?]+?)\.")
_QUESTION = re.compile(r"(?:Should a move be deleted and replaced with|Delete (?:a|an older) move to make room for"
                       r"|Stop learning|Stop trying to teach) (?P<move>[^?]+?)\?")
_FORGET_HEAD = re.compile(r"^(?P<nick>.+?) Lv\d+: choose a move to forget")
_NEW_ROW = re.compile(r"^(?:> |  )?(?P<move>.+?) \(new\)")
_TM = re.compile(r"^(?P<item>(?:TM|HM)\d\d) (?P<move>.+)$")


def _flat(text: Any) -> str:
    return " ".join(str(text or "").split())


def key_of(name: Any) -> str:
    """A move or nickname as the battle text writes it, for comparing ("Sleep Powder" and "SLEEP POWDER" agree)."""
    return _flat(name).upper()


def member_key(mon: dict[str, Any]) -> str | None:
    if not isinstance(mon, dict) or mon.get("state") not in (None, "ok") or mon.get("personality") is None:
        return None
    return f"{mon['personality']}:{mon.get('ot_id')}"


def _party(data: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [m for m in (data or {}).get("party") or () if isinstance(m, dict) and member_key(m)
            and not m.get("is_egg")]


def _moves(mon: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {key_of(m.get("name")): m for m in mon.get("moves") or () if isinstance(m, dict) and m.get("name")}


def _bag(data: dict[str, Any] | None) -> dict[str, int]:
    bag = ((data or {}).get("snapshot") or {}).get("bag") or {}
    out: dict[str, int] = {}
    for pocket, stacks in bag.items():
        for s in stacks or ():
            if isinstance(s, dict) and s.get("name"):
                out[f"{pocket}\t{s['name']}"] = out.get(f"{pocket}\t{s['name']}", 0) + int(s.get("quantity") or 0)
    return out


def _tm_of(bag_key: str) -> tuple[str, str] | None:
    pocket, _, name = bag_key.partition("\t")
    m = _TM.match(name)
    return (m.group("item"), key_of(m.group("move"))) if m else None


def learning_box(texts: Iterable[str]) -> tuple[str, str] | None:
    """The last "<NICK> wants to learn the move X." / "<NICK> is trying to learn X." in ``texts``: (nick, move) keys."""
    found = None
    for t in texts:
        for m in _LEARN_BOX.finditer(_flat(t)):
            found = (key_of(m.group("nick")), key_of(m.group("move")))
    return found


def question_move(text: str | None) -> str | None:
    """The move a learn question on screen names, or None when the screen is not one."""
    m = _QUESTION.search(_flat(text))
    return key_of(m.group("move")) if m else None


class MoveRecord:
    """See the module docstring."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.since: int | None = None
        """The turn the record began at (None: not known)."""
        self.members: dict[str, dict[str, Any]] = {}
        """key -> {"nick", "species", "moves": {MOVE: {"used", "fin", "learned", "full"}}}"""
        self.battles: list[dict[str, Any]] = []
        """{"turn", "trainer", "uses": {key: {MOVE: [used, fin]}}}, oldest first."""
        self.taught: list[dict[str, Any]] = []
        self._open: dict[Any, dict[str, Any]] = {}
        """Battles going on (``add_uses`` by act): battle id -> its entry in ``battles``."""

    # --- feeding -------------------------------------------------------------------------------------------

    def _member(self, mon: dict[str, Any]) -> dict[str, Any]:
        k = member_key(mon)
        m = self.members.setdefault(k, {"nick": None, "species": None, "moves": {}})
        m["nick"], m["species"] = key_of(mon.get("nickname")), mon.get("species")
        return m

    def _move(self, member: dict[str, Any], move: str) -> dict[str, Any]:
        return member["moves"].setdefault(move, {"used": 0, "fin": 0})

    def end_act(self, start: dict[str, Any] | None, end: dict[str, Any] | None, seen: Sequence[str] = (),
                turn: int | None = None, *, whited_out: bool = False) -> None:
        """One act, from its first and last settled readings' facts data: moves learned, PP come back to full."""
        if not isinstance(end, dict) or end.get("intro") or end.get("replay"):
            return
        if self.since is None:
            self.since = turn
        before = {member_key(m): m for m in _party(start)}
        bag0, bag1 = _bag(start), _bag(end)
        fell = {k: bag0[k] - bag1.get(k, 0) for k in bag0 if bag1.get(k, 0) < bag0[k]}
        items_used = [k.partition("\t")[2] for k in fell if k.startswith("Items\t")]
        place = end.get("location")
        for mon in _party(end):
            member = self._member(mon)
            old = before.get(member_key(mon))
            now = _moves(mon)
            if old is None:
                for name in now:
                    self._move(member, name)
                continue
            was = _moves(old)
            if (mon.get("level") or 0) > (old.get("level") or 0):
                member["rose"] = [turn, mon.get("level")]
            rose = member.get("rose") or [None, None]
            for name, mv in now.items():
                rec = self._move(member, name)
                if name not in was:
                    how: dict[str, Any] = {"turn": turn, "place": place}
                    tm = next(((t[0], k) for k in set(bag0) | set(bag1) if (t := _tm_of(k)) and t[1] == name
                               and (t[0].startswith("HM") or bag1.get(k, 0) < bag0.get(k, 0))), None)
                    if tm is not None:
                        how["item"] = tm[0]
                        how["left_bag"] = bag1.get(tm[1], 0) < bag0.get(tm[1], 0)
                        self.taught = (self.taught + [{"item": tm[0], "move": name, "turn": turn,
                                                       "nick": member["nick"], "left_bag": how["left_bag"]}])[-KEPT_TAUGHT:]
                    elif (rose[0] is not None and rose[1] == mon.get("level")
                          and (turn is None or rose[0] is None or turn - rose[0] <= LEVEL_ACTS)):
                        how["level"] = mon.get("level")     # the question comes some acts after "grew to LV."
                    rec["learned"] = how
                    continue
                o = was[name]
                if (mv.get("max_pp") and mv.get("pp") == mv.get("max_pp") and o.get("pp") is not None
                        and o["pp"] < mv["max_pp"]):
                    full: dict[str, Any] = {"turn": turn, "place": place}
                    if whited_out:
                        full["whited_out"] = True
                    elif items_used:
                        full["items"] = items_used
                    rec["full"] = full

    def add_uses(self, battle: Any, uses: Iterable[dict[str, Any]], party: dict[str, Any] | None,
                 *, trainer: bool = False, turn: int | None = None) -> None:
        """Count the player's attributed uses of one battle (all of it, or one act's; ``battle`` names it)."""
        names: dict[tuple[str, Any], str | None] = {}
        for mon in _party(party):
            k = (key_of(mon.get("nickname")), mon.get("species"))
            names[k] = member_key(mon) if k not in names else None      # a nickname and species two share: none
        entry = self._open.get(battle)
        if entry is None:
            entry = {"turn": turn, "trainer": bool(trainer), "uses": {}}
            self._open[battle] = entry
            self.battles.append(entry)
            if len(self.battles) > KEPT_BATTLES:
                self.battles = self.battles[-KEPT_BATTLES:]
                kept = {id(b) for b in self.battles}
                self._open = {k: v for k, v in self._open.items() if id(v) in kept}
        entry["trainer"] = entry["trainer"] or bool(trainer)
        if self.since is None:
            self.since = turn
        for u in uses:
            if not isinstance(u, dict) or u.get("side") != "player" or u.get("attribution") != "ok":
                continue
            who = names.get((key_of(u.get("actor")), u.get("actor_species")))
            if who is None:
                continue
            mon = next(m for m in _party(party) if member_key(m) == who)
            member = self._member(mon)
            move = key_of(u.get("move"))
            fin = finished(u)
            rec = self._move(member, move)
            rec["used"] += 1
            rec["fin"] += fin
            row = entry["uses"].setdefault(who, {}).setdefault(move, [0, 0])
            row[0] += 1
            row[1] += fin

    def close_battle(self, battle: Any) -> None:
        self._open.pop(battle, None)

    # --- the decision and its text ---------------------------------------------------------------------------

    def text(self, data: dict[str, Any] | None, learning: tuple[str, str] | None = None, *, scope: str = "game",
             battles: int = RECENT_BATTLES, member: str | None = None) -> dict[str, Any] | None:
        """The lines for the screen of ``data`` when it is a learn or forget decision, else None:
        ``{"lines", "member", "to_learn", "screen", "scope"}``. ``learning`` is the last learn box seen (nick,
        move); ``member`` the key read from the summary screen (the forget screen), when known."""
        found = decision(data, learning, member)
        if found is None:
            return None
        who, to_learn, screen = found
        mon = next((m for m in _party(data) if member_key(m) == who), None)
        if mon is None:
            return None
        nick = _flat(mon.get("nickname")) or str(mon.get("species") or "?")
        rec = self.members.get(who) or {"moves": {}}
        if scope == "recent":
            counted = [b for b in self.battles if b["trainer"] and who in b["uses"]][-battles:]
            sums: dict[str, list[int]] = {}
            for b in counted:
                for mv, (u, f) in b["uses"][who].items():
                    s = sums.setdefault(mv, [0, 0])
                    s[0] += u
                    s[1] += f
            n = len(counted)
            head = (f"{nick}'s own record with its moves in its last {n} trainer battle{'s' if n != 1 else ''} "
                    f"(the battles in which it used a move):" if n else
                    f"{nick}'s own record with its moves: it has used no move in a trainer battle since "
                    f"{self._since_words()}.")
        else:
            sums = {mv: [r.get("used", 0), r.get("fin", 0)] for mv, r in rec["moves"].items()}
            head = f"{nick}'s own record with its moves, in your battles since {self._since_words()}:"
        lines = [head]
        rows = [(key_of(m.get("name")), m) for m in mon.get("moves") or () if isinstance(m, dict) and m.get("name")]
        for name, mv in rows:
            lines.append("- " + self._row(name, mv, rec["moves"].get(name) or {}, sums.get(name, [0, 0])))
        if to_learn and to_learn not in dict(rows):
            u, f = sums.get(to_learn, [0, 0])
            lines.append(f"- {to_learn} (to learn): used by {nick} {_times(u)}"
                         + (f", the foe fainted right after it {_times(f)}" if u else "") + ".")
        taught = [t for t in self.taught if t.get("item")][-3:]
        if taught:
            lines.append("TMs and HMs taught before: " + "; ".join(
                f"{t['item']} ({t['move']}) to {t['nick']} at turn {t['turn']}, which "
                + ("left your bag" if t.get("left_bag") else "stayed in your bag") for t in taught) + ".")
        lines.append(FOOTER)
        return {"lines": lines, "member": who, "nick": nick, "to_learn": to_learn, "screen": screen, "scope": scope}

    def _since_words(self) -> str:
        return f"turn {self.since}" if self.since is not None else "the record began"

    def _row(self, name: str, mv: dict[str, Any], rec: dict[str, Any], counts: list[int]) -> str:
        u, f = counts
        out = f"{name} (PP {mv.get('pp')}/{mv.get('max_pp')} now): used {_times(u)}"
        if u:
            out += f", the foe fainted right after it {_times(f)}" if f else ", the foe never fainted right after it"
        learned = rec.get("learned")
        if learned and learned.get("turn") is not None:
            out += f"; learned at turn {learned['turn']}"
            if learned.get("item"):
                out += f" from {learned['item']}, which " + ("left your bag" if learned.get("left_bag")
                                                             else "stayed in your bag")
            elif learned.get("level"):
                out += f" on reaching Lv {learned['level']}"
            if learned.get("place"):
                out += f", in {learned['place']}"
        full = rec.get("full")
        if full and full.get("turn") is not None:
            out += f"; PP last came back to full at turn {full['turn']}"
            if full.get("place"):
                out += f", in {full['place']}"
            if full.get("whited_out"):
                out += ", after you whited out"
            elif full.get("items"):
                out += f", when you used {' and '.join(full['items'])}"
        return out + "."

    # --- saving ----------------------------------------------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {"version": VERSION, "since": self.since, "members": self.members, "battles": self.battles,
                "taught": self.taught}

    def load_json(self, data: dict[str, Any] | None) -> None:
        self.reset()
        if not isinstance(data, dict) or data.get("version") != VERSION:
            return
        self.since = data.get("since")
        self.members = dict(data.get("members") or {})
        self.battles = list(data.get("battles") or [])[-KEPT_BATTLES:]
        self.taught = list(data.get("taught") or [])[-KEPT_TAUGHT:]

    # --- from a log ------------------------------------------------------------------------------------------

    @classmethod
    def from_log(cls, records: Iterable[dict[str, Any]], *, until: int | None = None) -> "MoveRecord":
        """The record rebuilt from turn records in order (a game's, across its runs), with every act before turn
        ``until`` (None: all). A record's act runs from its facts to the next record's."""
        rec = cls()
        prev: dict[str, Any] | None = None
        for r in records:
            if until is not None and r.get("turn") is not None and r["turn"] >= until:
                break
            if prev is not None:
                rec._from_record(prev, r.get("facts"))
            prev = r
        if prev is not None and (until is None or prev.get("turn", 0) < until):
            rec._from_record(prev, None)
        return rec

    def _from_record(self, r: dict[str, Any], next_facts: dict[str, Any] | None) -> None:
        extra = r.get("extra") or {}
        facts = r.get("facts") or {}
        tr = extra.get("transcript")
        if isinstance(tr, dict) and not tr.get("excluded"):
            ids = tr.get("battles") or []
            battle = (tuple((tr.get("act") or [None])[:1]), ids[0]) if ids else None
            trainer = bool((facts.get("battle") or {}).get("is_trainer"))
            if battle is not None:
                self.add_uses(battle, tr.get("uses") or (), facts, trainer=trainer, turn=r.get("turn"))
        if next_facts is not None:
            seen = [t for t in extra.get("seen_text") or () if isinstance(t, str)]
            whited = "You whited out" in (r.get("feedback") or "") or any("whited out" in t for t in seen)
            self.end_act(facts, next_facts, seen, r.get("turn"), whited_out=whited)


def finished(use: dict[str, Any]) -> bool:
    """A use after which the foe fainted before any other use, switch-in or faint, with no box saying it missed,
    failed, did not affect or was blocked, by a move that deals damage (see the module docstring)."""
    kinds = [m.get("kind") for m in use.get("messages") or ()]
    return ("target_fainted" in kinds and not NOT_FINISHING.intersection(kinds)
            and use.get("move_class") != "status")


def decision(data: dict[str, Any] | None, learning: tuple[str, str] | None = None,
             member: str | None = None) -> tuple[str, str | None, str] | None:
    """(member key, move to learn or None, screen) when ``data``'s screen is a learn or forget decision."""
    if not isinstance(data, dict):
        return None
    detail = data.get("mode_detail")
    text = data.get("mode_text") or ""
    party = _party(data)
    if detail == "forget_move":
        lines = text.split("\n")
        head = _FORGET_HEAD.match(lines[0]) if lines else None
        new = next((m.group("move") for line in lines[1:] if (m := _NEW_ROW.match(line))), None)
        who = member
        if who is None and head is not None:
            nick = key_of(head.group("nick"))
            same = [member_key(m) for m in party if key_of(m.get("nickname")) == nick]
            who = same[0] if len(same) == 1 else None
        return (who, key_of(new) if new else None, "forget_move") if who else None
    if detail not in ("yes_no", "battle_yes_no"):
        return None
    move = question_move(text)
    if move is None or learning is None or learning[1] != move:
        return None
    same = [member_key(m) for m in party if key_of(m.get("nickname")) == learning[0]]
    if len(same) != 1:
        return None
    return same[0], move, "learn_question"


def _times(n: int) -> str:
    return "once" if n == 1 else f"{n} times"


def record_from_log(records: Iterable[dict[str, Any]], until: int | None = None) -> MoveRecord:
    return MoveRecord.from_log(records, until=until)
