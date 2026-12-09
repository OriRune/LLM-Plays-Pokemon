"""Moments in FireRed worth a checkpoint of their own (WP5.9; the core side is ``harness/core/eventsaves.py``).

The adapter hands every act's settled readings to ``SavePoints.act`` and gives what it found through
``Gen3Adapter.save_moments``. All rules work on facts data dicts (``facts._facts_data``: the same dicts a
turn record logs as ``facts``), so ``tools/backfill_checkpoint_index.py`` finds the same moments in an old
``turns.jsonl`` from the logged start-of-turn readings (it sees one reading per turn, so it can miss a map
only passed through). What counts, each saved by the core only at a free turn end and never in a battle:

=============  ======  =======  ====================================================================
label          when    common   what
=============  ======  =======  ====================================================================
new_map        now     yes      the act read a map this trial's memory had never read (``Gen3Adapter
                                ._arrivals``, kept in the sidecar, so a resume knows the maps before it)
new_part       now     yes      the player ended the act in a part of a known place (``parts.py``) not
                                stood in before (``SavePoints.parts``, kept in the sidecar as ``save_points``)
before_boss    before  no       a trainer battle began in the act and its trainer's class is the rival,
                                a gym leader, the Rocket boss, the Elite Four or the champion
                                (``gTrainerBattleOpponent_A``, ``gTrainers``): the save is the last free
                                turn end before it
badge          now     no       the badge count rose
key_item       now     no       a kind of item new to the Key Items pocket
hm, tm         now     no       a kind of item new to the TM Case (by its name, HMxx or TMxx)
field_move     now     no       a party member (by personality) knows a field move it did not:
                                Cut, Fly, Surf, Strength, Flash, Rock Smash, Waterfall, Dive
whiteout       now     no       the whole party was at 0 HP in the act, or the game said "whited out"
=============  ======  =======  ====================================================================

Bag, badge and move changes are measured against the last reading that was not a lag frame
(``retry_advised``), so a change made outside an act (an operator's ``give``) is found at the next act. The
part rule ignores the first word a place's parts get, which comes only when a second part is known: the part
the act began in is taken as stood in. Part names that change with the objects standing (WP7.55) can make a
part read as new once more; ``new_part`` is a common moment, so the core's gap limits it.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Sequence

from harness.core.interfaces import SaveMoment

NEW_MAP, NEW_PART, BEFORE_BOSS = "new_map", "new_part", "before_boss"
BADGE, KEY_ITEM, HM, TM, FIELD_MOVE, WHITEOUT = "badge", "key_item", "hm", "tm", "field_move", "whiteout"
LABELS = (NEW_MAP, NEW_PART, BEFORE_BOSS, BADGE, KEY_ITEM, HM, TM, FIELD_MOVE, WHITEOUT)

BOSS_CLASSES = {81: "rival", 83: "boss", 84: "gym leader", 87: "Elite Four", 89: "rival", 90: "champion"}
"""``TRAINER_CLASS_RIVAL_EARLY``, ``_BOSS``, ``_LEADER``, ``_ELITE_FOUR``, ``_RIVAL_LATE``, ``_CHAMPION``
(include/constants/trainers.h)."""
BOSS_CLASS_NAMES = ("RIVAL", "BOSS", "LEADER", "ELITE FOUR", "CHAMPION")
"""Their names in ``gTrainerClassNames``, as the battle text prints them ("LEADER BROCK would like to battle!")."""
BATTLE_TYPE_TRAINER = 1 << 3   # include/constants/battle.h

FIELD_MOVES = frozenset({"cut", "fly", "surf", "strength", "flash", "rock smash", "waterfall", "dive"})
"""The moves the field uses (the HMs, and Flash and Rock Smash), compared case-blind."""
KEY_POCKETS = {"Key Items": KEY_ITEM, "TM Case": None}
MAX_KEPT = 32
"""Moments an adapter keeps until asked for; the oldest go first."""

_BOSS_INTRO = re.compile(r"\b(" + "|".join(BOSS_CLASS_NAMES) + r")\s+([^\n]+?)\s+would like to battle!")
_WHITED = re.compile(r"\b(whited|blacked) out\b", re.IGNORECASE)


def map_key(data: dict[str, Any]) -> str | None:
    m = data.get("map")
    return f"{m[0]}.{m[1]}" if isinstance(m, (list, tuple)) and len(m) == 2 else None


def is_free(data: dict[str, Any] | None) -> bool:
    """The reading is a free start: in the field, nothing on screen, not the intro, not a lag frame."""
    return bool(data) and data.get("mode") == "overworld" and data.get("mode_detail") == "free" \
        and not data.get("intro") and not data.get("retry_advised")


def good(data: dict[str, Any] | None) -> bool:
    """A reading whose save block can be trusted (not a lag frame, not the intro)."""
    return bool(data) and not data.get("retry_advised") and not data.get("intro") and isinstance(data.get("snapshot"), dict)


def summary(data: dict[str, Any]) -> dict[str, Any]:
    """What the bag, badge and move rules compare: badges held, key items and TMs/HMs by id, field moves."""
    snap = data.get("snapshot") or {}
    bag = snap.get("bag") or {}
    items: dict[int, tuple[str, str]] = {}
    for pocket in KEY_POCKETS:
        for stack in bag.get(pocket) or ():
            if isinstance(stack, dict) and isinstance(stack.get("item_id"), int):
                items[stack["item_id"]] = (pocket, str(stack.get("name") or stack["item_id"]))
    moves: dict[tuple[int, str], str] = {}
    for mon in data.get("party") or ():
        if not isinstance(mon, dict) or mon.get("state") != "ok":
            continue
        for move in mon.get("moves") or ():
            name = str((move or {}).get("name") or "")
            if name.lower() in FIELD_MOVES:
                moves[(mon.get("personality"), name.lower())] = f"{mon.get('nickname') or mon.get('species')} learned {name}"
    badges = snap.get("badges")
    return {"badges": list(badges) if isinstance(badges, list) else [], "count": data.get("badges") or 0,
            "items": items, "moves": moves}


def changes(old: dict[str, Any], new: dict[str, Any], badge_names: Sequence[str] = ()) -> list[SaveMoment]:
    """The rare moments between two summaries: badges, key items, HMs, TMs, field moves."""
    out: list[SaveMoment] = []
    if (new.get("count") or 0) > (old.get("count") or 0):
        got = [i for i, have in enumerate(new.get("badges") or []) if have
               and not (i < len(old.get("badges") or []) and old["badges"][i])]
        names = [f"the {badge_names[i]} Badge" if i < len(badge_names) else f"badge {i + 1}" for i in got]
        out.append(SaveMoment(BADGE, f"got {', '.join(names) or 'a badge'} ({new['count']} badges)"))
    for item, (pocket, name) in new.get("items", {}).items():
        if item in old.get("items", {}):
            continue
        label = KEY_POCKETS.get(pocket) or (HM if name.upper().startswith("HM") else TM)
        out.append(SaveMoment(label, f"got {name}"))
    for key, words in new.get("moves", {}).items():
        if key not in old.get("moves", {}):
            out.append(SaveMoment(FIELD_MOVE, words))
    return out


def boss_from_text(texts: Iterable[str]) -> str | None:
    """The boss a battle intro in ``texts`` names ("LEADER BROCK"), for logs (the live adapter reads RAM)."""
    for text in texts:
        m = _BOSS_INTRO.search(" ".join(str(text).split()))
        if m:
            return f"{m.group(1)} {m.group(2)}"
    return None


def whited_out_text(texts: Iterable[str]) -> bool:
    return any(_WHITED.search(str(t)) for t in texts)


def party_wiped(data: dict[str, Any] | None) -> bool:
    party = [m for m in (data or {}).get("party") or () if isinstance(m, dict) and m.get("state") == "ok"]
    return bool(party) and all((m.get("hp") or 0) == 0 for m in party)


class SavePoints:
    """The rules of the module docstring, with what they remember: the parts stood in, and the last
    trustworthy summary. ``act`` returns the moments of one act (or of one logged turn)."""

    def __init__(self, badge_names: Sequence[str] = ()):
        self.badge_names = tuple(badge_names)
        self.parts: set[str] = set()
        self.prev: dict[str, Any] | None = None

    def reset(self) -> None:
        self.parts, self.prev = set(), None

    def to_json(self) -> dict[str, Any]:
        return {"parts": sorted(self.parts)}

    def load_json(self, data: Any) -> None:
        """Adds the saved parts (a checkpoint load keeps what was stood in, like the exploration memory)."""
        if isinstance(data, dict):
            self.parts |= {str(p) for p in data.get("parts") or () if isinstance(p, str)}
        self.prev = None

    def act(self, start: dict[str, Any] | None, end: dict[str, Any] | None, *, new_maps: Sequence[str] = (),
            boss: str | None = None, whited_out: bool = False, start_part: str | None = None) -> list[SaveMoment]:
        """The moments of one act from its first and last readings. ``new_maps``: labels of maps read for the
        first time in it (last one last); ``boss``: the boss trainer a battle that began in it is with;
        ``start_part``: the part the act began in, named as now (when on the same map as ``end``)."""
        out: list[SaveMoment] = []
        if boss:
            out.append(SaveMoment(BEFORE_BOSS, f"before the battle with {boss}", "before"))
        if new_maps:
            more = f" (passing through {', '.join(new_maps[:-1])})" if len(new_maps) > 1 else ""
            out.append(SaveMoment(NEW_MAP, f"first time in {new_maps[-1]}{more}", limited=True))
        if end is not None and not end.get("intro"):
            key, part = map_key(end), end.get("part")
            if start is not None and start_part and map_key(start) == key:
                self.parts.add(f"{key}|{start_part}")
            if key and part:
                name = f"{key}|{part}"
                if name not in self.parts:
                    self.parts.add(name)
                    if end.get("location") not in new_maps:
                        out.append(SaveMoment(NEW_PART, f"first time in {end.get('location')} ({part})", limited=True))
        if self.prev is None and good(start):
            self.prev = summary(start)
        if good(end):
            now = summary(end)
            if self.prev is not None:
                out += changes(self.prev, now, self.badge_names)
            self.prev = now
        if whited_out:
            where = f": woke in {end.get('location')}" if end and end.get("location") else ""
            out.append(SaveMoment(WHITEOUT, f"whited out{where}"))
        return out
