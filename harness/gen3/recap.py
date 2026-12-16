"""What the game says happened, for the core's recaps of earlier play (WP8.34, ``harness.core.recap``).

``recap_points(record, state)`` reads one logged turn record (``harness.core.recap.record_view``: turn,
facts, extra, feedback, stop_event, skipped) and a small state of its own made from the record before,
and returns the points it adds and the new state. It is pure: it reads no RAM and steps nothing, so a
recap built during a run and one built from its log afterwards agree. The adapter's ``recap_points``
method is this function.

What a record tells, and when. A record's facts are read before its act, so a change in the facts
(the bag, the party, a battle that ended) is the previous act's, and is counted on this record. The
feedback line and ``extra.blocked_note`` are this record's own act. The points, with ``cat`` (the
heading the recap lists them under) and ``rank`` (lower comes first and is cut last):

- rank 2 to 5, failures, ``tally`` (what came back is listed, what happened once is only counted):
  "Blocked moving into" a tile (with what was there when the adapter's blocked note names it, "(7,6), a
  person (fat man)"), "No way found to" a tile or a place (walk_to and go_to answers), "Stopped by a
  message" (the game walked the player back after a step started text: "The game moved you to"; quoted
  short), "Could not choose" a name that was not in the menu.
- rank 6 to 12: battles lost, won, run from, Pokémon caught (from ``gBattleOutcome`` once the mode has
  left battle; wild foes by species, a trainer's by "a trainer's Pidgey, Spearow"); the party gaining a
  member; a member's level (keyed, so only the last level of the stretch is listed).
- rank 20 to 22: items gained and items gone from the bag, by kind with quantities (``facts.snapshot.bag``;
  "gone" covers used, sold, tossed and handed over: the bag does not say which).
- rank 30 to 32: who a dialog opened with when the adapter named them (trainers, speakers), signs read.

Each point says what the model must have been shown for a recap to repeat it (``needs``, WP8.41: ``facts``
for what the facts block says, ``feedback`` for the result line, ``text`` for the game's text, ``map`` for what
the text map's note said stood on a tile), with a plainer ``alt`` where one is worth keeping: a blocked tile
without what stood there, a stop without its quote, a sign without its place. The core shows a point only as
the run's switches allow and logs them all.
"""
from __future__ import annotations

import re
from typing import Any

__all__ = ["recap_points"]

_BLOCKED = re.compile(r"could not move from \(\d+,\d+\) into \((\d+),(\d+)\)")
_NOTE_WHAT = re.compile(r"^(.+?) is in the way (?:at|between) \((\d+),(\d+)\)")
_NOTE_TILE = re.compile(r"^The tile at \((\d+),(\d+)\) is (blocked|on another level)")
_NOTE_EDGE = re.compile(r"^The edge of this place is at \((\d+),(\d+)\)")
_NO_WAY_TILE = re.compile(r"No way to \((\d+),(\d+)\) was found"
                          r"|\((\d+),(\d+)\) cannot be stood on, so a walk there would end beside it, and no way")   # item 175
_NO_WAY_PLACE = re.compile(r"No way to (.+?) is known from here")
_NOT_ENTRY = re.compile(r'"([^"]{1,30})" is not an entry of this menu')
_DIALOG_WITH = re.compile(r"a dialog opened with (.+?) at \((\d+),(\d+)\)")
_SIGN = re.compile(r"(?:walked into|read|opened) the sign at \((\d+),(\d+)\)")
_MOVED = re.compile(r"The game moved you (?:from \(\d+,\d+\) )?to \((\d+),(\d+)\)")

FEEDBACK = ("feedback",)
"""A point read from the result line the model was shown (``action_feedback``)."""

_OUTCOME_CAT = {
    "won": ("Battles won", 8),
    "lost": ("Battles lost", 6),
    "ran": ("Ran from", 10),
    "mon fled": ("The foe fled from", 11),
    "mon teleported": ("The foe fled from", 11),     # since WP2.23 the foe's Teleport (outcome 5)
    "caught": ("Caught", 9),
}
# "teleported" stays under "Battles that ended": in records before WP2.23 it was every outcome 5, the foe's
# Teleport included (every known case was a wild Abra's).


def _point(cat: str, text: str, rank: int, place: str | None, n: int = 1, key: str | None = None,
           needs: tuple[str, ...] = ("facts",), alt: tuple[str, tuple[str, ...]] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"cat": cat, "text": text, "rank": rank, "n": n, "needs": list(needs)}
    if alt is not None:
        out["alt"] = {"text": alt[0], "needs": list(alt[1])}
    if rank <= 5:
        out["tally"] = True       # a failure: the heading says how many times in all
    if place:
        out["place"] = place
    if key:
        out["key"] = key
    return out


def _bag(facts: dict[str, Any]) -> dict[str, int] | None:
    snap = facts.get("snapshot")
    bag = snap.get("bag") if isinstance(snap, dict) else None
    if not isinstance(bag, dict):
        return None
    out: dict[str, int] = {}
    for items in bag.values():
        for it in items or []:
            if isinstance(it, dict) and it.get("name"):
                out[str(it["name"])] = out.get(str(it["name"]), 0) + int(it.get("quantity") or 0)
    return out


def _party(facts: dict[str, Any]) -> dict[str, list[Any]] | None:
    party = facts.get("party")
    if not isinstance(party, list):
        return None
    out: dict[str, list[Any]] = {}
    for m in party:
        if not isinstance(m, dict) or m.get("state", "ok") != "ok" or m.get("is_egg"):
            continue
        key = f"{m.get('personality')}:{m.get('ot_id')}"
        out[key] = [str(m.get("species") or m.get("nickname") or "?"), m.get("level")]
    return out


def _quote(texts: list[Any], words: int = 6) -> str | None:
    for t in texts:
        if isinstance(t, str) and t.strip():
            parts = " ".join(t.split()).split(" ")
            return '"' + " ".join(parts[:words]) + ("…" if len(parts) > words else "") + '"'
    return None


def _what_blocked(note: str, tile: tuple[str, str]) -> str | None:
    """What the blocked note says stood on ``tile``, in a few words; None when it names another tile."""
    m = _NOTE_WHAT.match(note)
    if m and (m.group(2), m.group(3)) == tile:
        what = m.group(1)
        return what[0].lower() + what[1:]
    m = _NOTE_TILE.match(note)
    if m and (m.group(1), m.group(2)) == tile:
        return "a wall" if m.group(3) == "blocked" else "another level"
    m = _NOTE_EDGE.match(note)
    if m and (m.group(1), m.group(2)) == tile:
        return "the edge of the place"
    return None


def _feedback_points(view: dict[str, Any], place: str | None) -> list[dict[str, Any]]:
    fb = view.get("feedback") or ""
    extra = view.get("extra") or {}
    note = extra.get("blocked_note") if isinstance(extra.get("blocked_note"), str) else ""
    seen = [t for t in extra.get("seen_text") or [] if isinstance(t, str)]
    out = []
    for m in _BLOCKED.finditer(fb):
        tile = (m.group(1), m.group(2))
        what = _what_blocked(note, tile) if note else None
        plain = f"({tile[0]},{tile[1]})"
        if what:   # the note is shown with the result line only under the text map (tile_grid)
            out.append(_point("Blocked moving into", f"{plain}, {what}", 2, place, needs=FEEDBACK + ("map",),
                              alt=(plain, FEEDBACK)))
        else:
            out.append(_point("Blocked moving into", plain, 2, place, needs=FEEDBACK))
    for m in _NO_WAY_TILE.finditer(fb):
        x, y = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        out.append(_point("No way found to", f"({x},{y})", 3, place, needs=FEEDBACK))
    for m in _NO_WAY_PLACE.finditer(fb):
        out.append(_point("No way found to", m.group(1), 3, place, needs=FEEDBACK))
    if _MOVED.search(fb):
        said = _quote(seen) or _quote([(extra.get("dialog_text") or "")])
        if said:
            out.append(_point("Stopped by a message", said, 4, place, needs=FEEDBACK + ("text",),
                              alt=("a message", FEEDBACK)))
        else:
            out.append(_point("Stopped by a message", "a message", 4, place, needs=FEEDBACK))
    for m in _NOT_ENTRY.finditer(fb):
        out.append(_point("Could not choose", f'"{m.group(1)}"', 5, None, needs=FEEDBACK))   # a menu is no place
    for m in _DIALOG_WITH.finditer(fb):
        out.append(_point("Talked to", m.group(1), 30, place, needs=FEEDBACK))
    for m in _SIGN.finditer(fb):
        tile = f"({m.group(1)},{m.group(2)})"
        if place:   # a tile means something only with its place, which the facts name
            out.append(_point("Signs read", f"{place} {tile}", 32, place, needs=FEEDBACK + ("facts",),
                              alt=(tile, FEEDBACK)))
        else:
            out.append(_point("Signs read", tile, 32, place, needs=FEEDBACK))
    return out


def recap_points(record: dict[str, Any], state: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The points ``record`` adds and the state for the next record (see the module docstring)."""
    facts = record.get("facts") if isinstance(record.get("facts"), dict) else {}
    extra = record.get("extra") if isinstance(record.get("extra"), dict) else {}
    place = extra.get("location") if isinstance(extra.get("location"), str) else facts.get("location")
    place = place if isinstance(place, str) and place else None
    old = state if isinstance(state, dict) else {}
    new: dict[str, Any] = dict(old)
    points: list[dict[str, Any]] = []
    torn = bool(facts.get("retry_advised")) or bool(facts.get("retry_unresolved"))

    # A battle: foes seen while the mode is battle; its outcome once the mode has left it.
    battle = old.get("battle")
    if facts.get("mode") == "battle":
        info = facts.get("battle") if isinstance(facts.get("battle"), dict) else {}
        if battle is None:
            battle = {"trainer": bool(info.get("is_trainer")), "foes": [], "place": place}
        foes = [str(m.get("name")) for m in extra.get("opposing") or [] if isinstance(m, dict) and m.get("name")]
        battle = {**battle, "foes": list(dict.fromkeys(list(battle.get("foes") or []) + foes))}
        new["battle"] = battle
    elif battle is not None and facts.get("mode") is not None:
        snap = facts.get("snapshot") if isinstance(facts.get("snapshot"), dict) else {}
        outcome = str(snap.get("last_battle_outcome") or "none")
        foes = battle.get("foes") or []
        if battle.get("trainer"):
            what = "a trainer's " + ", ".join(foes[:3]) if foes else "a trainer"
        else:
            what = "wild " + ", ".join(foes[:2]) if foes else "a wild Pokémon"
        if outcome == "caught" and foes:
            points.append(_point("Caught", foes[-1], 9, battle.get("place") or place))
        else:
            cat, rank = _OUTCOME_CAT.get(outcome, ("Battles that ended", 12))
            points.append(_point(cat, what, rank, battle.get("place") or place))
        new["battle"] = None

    # The party: a member joining, a member's level (only the last one of a stretch is listed).
    party = None if torn else _party(facts)
    if party is not None:
        before = old.get("party")
        if isinstance(before, dict):
            for key, (species, level) in party.items():
                if key not in before:
                    points.append(_point("Joined your party", species, 9, place))
                elif isinstance(level, int) and isinstance(before[key][1], int) and level > before[key][1]:
                    points.append(_point("Levels now", f"{species} {level}", 12, None, key=f"level:{key}"))
        new["party"] = party

    # The bag, by kind (only when the reading was whole).
    bag = None if torn else _bag(facts)
    if bag is not None:
        before = old.get("bag")
        if isinstance(before, dict):
            for name, qty in bag.items():
                if qty > before.get(name, 0):
                    points.append(_point("Items gained", name, 20, None, n=qty - before.get(name, 0)))
            for name, qty in before.items():
                if bag.get(name, 0) < qty:
                    points.append(_point("Items gone from the bag", name, 22, None, n=qty - bag.get(name, 0)))
        new["bag"] = bag

    if not record.get("skipped"):
        points += _feedback_points(record, place)
    return points, new
