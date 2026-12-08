"""The last healing the player saw work, at a heal decision (WP8.55, the ``remedy_record`` switch).

Why. In the Qwen 4 game of Dec 6, 2026 (``runs/20261206-165517_*``) the woman in S.S. Anne 1F Room 6 let the
player rest at T7298 ("Your party is fully healed"); poisoned seven turns later, the model looked for a "bed" in
Room 2 and pressed A at furniture that did nothing (T7313 to 7316), and at T7351, poisoned at 10/127 with Potion
x13 and the goal "Heal Blastoise immediately", it walked on; a Potion had restored 20 HP two turns before
(T7349). The review of Dec 7 (Claude round 1 idea 4, Codex rounds 1 and 2 idea 3) asked for the remedy the player
itself saw work, at the decision, and for the attempt that did nothing beside it.

What is kept (``RemedyRecord.end_act``, from the act's first and last readings, every reading between, the
model's presses and the act's boxes; the facts data as a turn record logs it):

- an item remedy: an item of the bag's ITEMS or BERRIES pocket went down in the act (not sold: money did not
  rise; not tossed) and a box said what it did ("BLASTOISE's HP was restored by 20 point(s).", "... was cured of
  its poisoning.", "... woke up.", "...'s burn was healed.", "... was thawed out.", "... became healthy.") or,
  out of battle, a party member's status condition was gone: the item, the Pokémon the box named, the HP, the
  cure;
- a party healed by someone: the act began with a member below full HP or PP or with a status condition and
  ended out of battle with every member full and none with a status, the same members (``actions._healed_sentence``
  of WP7.50), no item went down, and no reading of the act had the whole party fainted (a white-out's healing is
  never a remedy): the person the player last talked to (``who``, from the adapter) and the place;
- an attempt that did nothing: an item the game said had no effect ("X was not used: it is still in your bag",
  "It won't have any effect."), or an A press the model made while free in the field, facing something that is
  not a person nor ground one can walk on, while a goal about healing was held and the party was hurt, in an act
  that showed no text box, changed no item and healed nothing ("checking (4,6) in S.S. Anne - 1F Room 2"). Only
  under such a goal: with a status condition alone, A at walls during a stall would count (the 12B's habit), and
  the A presses at the Room 2 bed (T7313 to 7316) were made with no goal about healing, so they do not count.

When it is shown (``text``, asked on every prompt with the goal texts and the turn): a trigger fires on a prompt
where a goal or side goal about healing (``HEAL_GOAL``: heal, cure, Pokémon Center, nurse, restore HP, recover)
was not among the goals of the call before (never on the first call after a start or a load), on the first
attempt that did nothing in a stretch of need (from a party member below full HP or with a status to the party
whole again), and on the first prompt of such a stretch where a member has a status condition under ``LOW_SHARE``
of its HP. The line is shown on the trigger's prompt when the player is free in the field or at a battle's action
menu, else on the next such prompt within ``PENDING_TURNS``; once per trigger. It names the last item remedy and
the last party heal (each with where and how many turns ago) and the last attempt that did nothing; with none of
them there is no line. Ages count the core's turns (the turn of the ``text`` call before the act). Never a
suggestion: what the player saw, nothing of what an item or a place does in general.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, Sequence

LOW_SHARE = 0.5
"""A member with a status condition under this share of its HP starts the "low" trigger."""
PENDING_TURNS = 3
"""Turns a trigger met on a screen that is not a decision (a dialog, a menu) waits for one."""
KEPT = 20
"""Remedies and failed attempts kept, each list."""
DECISION_DETAILS = frozenset({"free", "battle_action_menu"})
OPEN_GROUND = frozenset({".", ",", "~"})
"""Text-map tiles one can walk or surf on (``tilemap.OPEN``, ``GRASS``, ``WATER``): an A facing one is no check."""

HEAL_GOAL = re.compile(r"\bheal(?!th)|\bcure[ds]?\b|\bpokemon center\b|\bnurse\b|\brestore\b.{0,20}\bhp\b"
                       r"|\brecover\b")
"""A goal about healing (folded: lower case, no accents)."""

_HP_BOX = re.compile(r"^(.+?)'s HP was restored by (\d+) point")
_CURE_BOXES = (
    (re.compile(r"^(.+?) was cured of (?:its )?poisoning"), "poison"),
    (re.compile(r"^(.+?) was cured of paralysis"), "paralysis"),
    (re.compile(r"^(.+?) woke up[.!]"), "sleep"),
    (re.compile(r"^(.+?)'s burn was healed"), "burn"),
    (re.compile(r"^(.+?) was thawed out"), "freeze"),
    (re.compile(r"^(.+?) became healthy"), "status"),
)
"""gText_PkmnHPRestoredByVar2, gText_PkmnCuredOfPoison, ...OfParalysis, gText_PkmnWokeUp2, gText_PkmnBurnHealed,
gText_PkmnThawedOut, gText_PkmnBecameHealthy (src/strings.c)."""
_NOT_USED = re.compile(r"(?:^|[.!?] )([^.!?]+?) was not used: it is still in your bag")
_NO_EFFECT_BOX = "It won't have any effect."
_TOSSED = re.compile(r"Threw away|Tossed", re.IGNORECASE)
ITEM_POCKETS = ("Items", "Berry Pouch")
"""The pockets a remedy item comes from (not balls, key items or TMs)."""


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def _flat(text: str) -> str:
    return " ".join(str(text).split())


def heal_goals(words: Iterable[str]) -> list[str]:
    return [w for w in words if isinstance(w, str) and HEAL_GOAL.search(_fold(w))]


def _members(data: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [m for m in (data or {}).get("party") or ()
            if isinstance(m, dict) and m.get("state", "ok") == "ok" and not m.get("is_egg")]


def hurt(data: dict[str, Any] | None) -> bool:
    """A member below full HP or with a status condition."""
    return any(int(m.get("hp") or 0) < int(m.get("max_hp") or 0) or m.get("status_names") for m in _members(data))


def low_status(data: dict[str, Any] | None) -> bool:
    """A member (not fainted) with a status condition under ``LOW_SHARE`` of its HP."""
    for m in _members(data):
        hp, top = int(m.get("hp") or 0), int(m.get("max_hp") or 0)
        if m.get("status_names") and 0 < hp and top and hp < LOW_SHARE * top:
            return True
    return False


def _full(m: dict[str, Any]) -> bool | None:
    moves = m.get("moves") or ()
    if any(s.get("max_pp") is None for s in moves):
        return None
    return (int(m.get("hp") or 0) == int(m.get("max_hp") or 0) and not m.get("status_names")
            and all(int(s.get("pp") or 0) >= int(s.get("max_pp") or 0) for s in moves))


def _wiped(data: dict[str, Any] | None) -> bool:
    ms = _members(data)
    return bool(ms) and all(int(m.get("hp") or 0) == 0 for m in ms)


def _items(data: dict[str, Any] | None) -> dict[str, int]:
    bag = ((data or {}).get("snapshot") or {}).get("bag") or {}
    out: dict[str, int] = {}
    for pocket in ITEM_POCKETS:
        for slot in bag.get(pocket) or ():
            if isinstance(slot, dict) and slot.get("name"):
                out[str(slot["name"])] = out.get(str(slot["name"]), 0) + int(slot.get("quantity") or 0)
    return out


def _all_items(data: dict[str, Any] | None) -> dict[str, int]:
    bag = ((data or {}).get("snapshot") or {}).get("bag") or {}
    out: dict[str, int] = {}
    for slots in bag.values():
        for slot in slots or ():
            if isinstance(slot, dict) and slot.get("name"):
                out[str(slot["name"])] = out.get(str(slot["name"]), 0) + int(slot.get("quantity") or 0)
    return out


def _money(data: dict[str, Any] | None) -> int | None:
    m = ((data or {}).get("snapshot") or {}).get("money")
    return int(m) if isinstance(m, int) else None


def _cured_in_ram(start: dict[str, Any], end: dict[str, Any]) -> list[tuple[str, str]]:
    """(name, status) for each member that had a status at the start and none at the end (by personality)."""
    before = {m.get("personality"): m for m in _members(start)}
    out = []
    for m in _members(end):
        old = before.get(m.get("personality"))
        if old is not None and old.get("status_names") and not m.get("status_names"):
            out.append((str(m.get("nickname") or m.get("species") or "?"), str(old["status_names"][0])))
    return out


def _healthier(start: dict[str, Any], end: dict[str, Any]) -> bool:
    before = {m.get("personality"): m for m in _members(start)}
    for m in _members(end):
        old = before.get(m.get("personality"))
        if old is None:
            continue
        if int(m.get("hp") or 0) > int(old.get("hp") or 0) or (old.get("status_names") and not m.get("status_names")):
            return True
    return False


def _ago(turn: int | None, then: int | None) -> str | None:
    if turn is None or then is None:
        return None
    n = max(1, int(turn) - int(then))
    return "1 turn ago" if n == 1 else f"{n} turns ago"


class RemedyRecord:
    """See the module docstring."""

    def __init__(self) -> None:
        self.remedies: list[dict[str, Any]] = []
        """Remedies seen, oldest first: ``{"kind": "item"|"party", "turn", "act", "place", ...}``."""
        self.failed: list[dict[str, Any]] = []
        """Attempts that did nothing, oldest first: ``{"kind": "item"|"check", "turn", "act", "place", ...}``."""
        self._turn: int | None = None
        """The turn of the last ``text`` call (the act after it belongs to it)."""
        self._goals: set[str] | None = None
        """The heal goals of the last ``text`` call; None until the first call after a start or a load."""
        self._heal_goal_held = False
        self._episode = {"failed": False, "low": False}
        self._pending: dict[str, Any] | None = None
        self._new_failed = False

    def reset(self) -> None:
        self.__init__()

    # --- acts ---------------------------------------------------------------------------------

    def end_act(self, start: dict[str, Any] | None, end: dict[str, Any] | None, readings: Sequence[dict[str, Any]],
                presses: Sequence[tuple[str, dict[str, Any], dict[str, Any] | None]], boxes: Iterable[str],
                feedback: str | None, who: str | None, act: int) -> None:
        """One act: its first and last readings' facts data, every reading of it, the model's presses as
        (button, the reading before it, what the faced tile holds: ``{"category", "words"}`` or None), the
        act's boxes, its feedback, the person last talked to (``who``, words such as "the woman at (3,5)"),
        the act clock."""
        if not start or not end:
            return
        boxes = [_flat(b) for b in boxes if b and _flat(b)]
        place = end.get("location") or start.get("location")
        stamp = {"turn": self._turn, "act": act, "place": place}
        self._new_failed = False
        for m in _NOT_USED.finditer(feedback or ""):
            self._fail({**stamp, "kind": "item", "item": m.group(1).strip()})
        if _NO_EFFECT_BOX in boxes and not _NOT_USED.search(feedback or ""):
            self._fail({**stamp, "kind": "item", "item": None})
        wiped = any(_wiped(r) for r in readings) or _wiped(start)
        sold = _money(start) is not None and _money(end) is not None and _money(end) > _money(start)
        tossed = any(_TOSSED.search(b) for b in boxes)
        before, after = _items(start), _items(end)
        fell = [n for n, k in before.items() if after.get(n, 0) < k]
        item_event = None
        if fell and not sold and not tossed:
            hp = next(((m.group(1), int(m.group(2))) for b in boxes for m in [_HP_BOX.match(b)] if m), None)
            cure = next(((m.group(1), what) for b in boxes for rx, what in _CURE_BOXES for m in [rx.match(b)] if m),
                        None)
            if cure is None and end.get("mode") != "battle":
                ram = _cured_in_ram(start, end)
                cure = ram[0] if ram else None
            if hp or cure:
                item_event = {**stamp, "kind": "item", "item": fell[0] if len(fell) == 1 else None,
                              "who": (hp or cure)[0], "hp": hp[1] if hp else None, "cured": cure[1] if cure else None}
                self._keep(self.remedies, item_event)
        if (item_event is None and not fell and not wiped and end.get("mode") != "battle"):
            was = [_full(m) for m in _members(start)]
            now = [_full(m) for m in _members(end)]
            same = sorted(m.get("personality") or 0 for m in _members(start)) == sorted(
                m.get("personality") or 0 for m in _members(end))
            if now and same and None not in was and None not in now and not all(was) and all(now):
                self._keep(self.remedies, {**stamp, "kind": "party", "who": who})
                return
        if item_event is not None or not presses:
            return
        if boxes or _all_items(start) != _all_items(end) or _healthier(start, end) or end.get("mode") == "battle":
            return
        if not (hurt(start) and self._heal_goal_held):
            return          # a check is an attempt at healing only under a goal that says so
        for button, data, faced in reversed(presses):
            if button != "A" or data.get("mode") != "overworld" or data.get("mode_detail") != "free":
                continue
            if faced and faced.get("category") in ("person", "pokemon"):
                return
            if faced and faced.get("ground") in OPEN_GROUND:
                return              # A facing ground one can walk on is no attempt at anything
            tile = _faced_tile(data)
            if tile is None:
                return
            self._fail({**stamp, "kind": "check", "tile": list(tile),
                        "what": (faced or {}).get("words")})
            return

    def _fail(self, event: dict[str, Any]) -> None:
        self._keep(self.failed, event)
        self._new_failed = True

    @staticmethod
    def _keep(into: list[dict[str, Any]], event: dict[str, Any]) -> None:
        into.append(event)
        del into[:-KEPT]

    # --- the text -----------------------------------------------------------------------------

    def text(self, words: Sequence[str], data: dict[str, Any] | None, turn: int | None) -> dict[str, Any] | None:
        """This prompt's line and what decided it, or None when nothing fired or is waiting: ``{"line",
        "trigger", "shown_on", ...}`` (``line`` None when a trigger fired with nothing to say or must wait).
        ``words``: the pinned goals, goals and side goals; ``data``: the last observation's facts data;
        ``turn``: the core's turn of this prompt."""
        if turn is not None:
            self._turn = int(turn)
        goals = heal_goals(words)
        self._heal_goal_held = bool(goals)
        new = [g for g in goals if self._goals is not None and g not in self._goals]
        self._goals = set(goals)
        if not hurt(data):
            self._episode = {"failed": False, "low": False}
        triggers = []
        if new:
            triggers.append("goal")
        if self._new_failed and not self._episode["failed"] and hurt(data):
            self._episode["failed"] = True
            triggers.append("failed")
        self._new_failed = False
        if low_status(data) and not self._episode["low"]:
            self._episode["low"] = True
            triggers.append("low")
        if triggers:
            self._pending = {"triggers": triggers, "turn": self._turn, "goals": new}
        pending = self._pending
        if pending is None:
            return None
        if self._turn is not None and pending["turn"] is not None and self._turn - pending["turn"] > PENDING_TURNS:
            self._pending = None
            return {"line": None, "trigger": pending["triggers"], "why": "expired", "turn_fired": pending["turn"]}
        screen = (data or {}).get("mode_detail")
        if screen not in DECISION_DETAILS:
            return {"line": None, "trigger": pending["triggers"], "why": "not_a_decision", "screen": screen,
                    "turn_fired": pending["turn"]}
        self._pending = None
        line, parts = self.line(self._turn)
        return {"line": line, "trigger": pending["triggers"], "goals": pending["goals"], "turn_fired": pending["turn"],
                "screen": screen, **parts}

    def line(self, turn: int | None) -> tuple[str | None, dict[str, Any]]:
        item = next((e for e in reversed(self.remedies) if e["kind"] == "item"), None)
        party = next((e for e in reversed(self.remedies) if e["kind"] == "party"), None)
        failed = self.failed[-1] if self.failed else None
        worked = [w for w in (_item_words(item, turn), _party_words(party, turn)) if w]
        out = []
        if worked:
            out.append("Healing you saw work: " + "; ".join(worked) + ".")
        if failed is not None:
            out.append("Tried and did nothing: " + _failed_words(failed, turn) + ".")
        return (" ".join(out) or None), {"item": item, "party": party, "failed": failed}

    # --- checkpoints --------------------------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {"remedies": self.remedies, "failed": self.failed}

    def load_json(self, data: dict[str, Any] | None) -> None:
        """A checkpoint's record merged into the live one (by act and kind); the triggers start again."""
        data = data if isinstance(data, dict) else {}
        for name in ("remedies", "failed"):
            mine = getattr(self, name)
            known = {(e.get("act"), e.get("kind"), e.get("turn")) for e in mine}
            for e in data.get(name) or ():
                if isinstance(e, dict) and (e.get("act"), e.get("kind"), e.get("turn")) not in known:
                    mine.append(dict(e))
            mine.sort(key=lambda e: (int(e.get("act") or 0)))
            del mine[:-KEPT]
        self._goals = None
        self._pending = None
        self._new_failed = False


_FACING = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}


def _faced_tile(data: dict[str, Any]) -> tuple[int, int] | None:
    d = _FACING.get(str(data.get("facing") or "").lower())
    x, y = data.get("x"), data.get("y")
    if d is None or not isinstance(x, int) or not isinstance(y, int):
        return None
    return (x + d[0], y + d[1])


def _where(e: dict[str, Any], turn: int | None) -> str:
    bits = [b for b in (f"in {e['place']}" if e.get("place") else None, _ago(turn, e.get("turn"))) if b]
    return f" ({', '.join(bits)})" if bits else ""


_CURE_WORDS = {"poison": "cured its poisoning", "paralysis": "cured its paralysis", "sleep": "woke it up",
               "burn": "healed its burn", "freeze": "thawed it out", "status": "cured its status"}


def _item_words(e: dict[str, Any] | None, turn: int | None) -> str | None:
    if e is None:
        return None
    what = []
    if e.get("hp"):
        what.append(f"restored {e['hp']} HP")
    if e.get("cured"):
        what.append(_CURE_WORDS.get(str(e["cured"]), f"cured its {e['cured']}"))
    item = e.get("item") or "an item"
    on = f" on {e['who']}" if e.get("who") else ""
    return f"{item}{on} {' and '.join(what)}{_where(e, turn)}"


def _party_words(e: dict[str, Any] | None, turn: int | None) -> str | None:
    if e is None:
        return None
    who = e.get("who") or "something"
    return f"{who} fully healed your party{_where(e, turn)}"


def _failed_words(e: dict[str, Any], turn: int | None) -> str:
    if e.get("kind") == "item":
        what = f"using {e['item']}" if e.get("item") else "using an item"
        return f"{what}, which the game said would have no effect{_where(e, turn)}"
    tile = e.get("tile") or ()
    at = f"({tile[0]},{tile[1]})" if len(tile) == 2 else "a tile"
    thing = f"the {e['what']} at {at}" if e.get("what") else at
    return f"checking {thing}, which showed nothing{_where(e, turn)}"
