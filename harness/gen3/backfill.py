"""The moments of an old log worth a checkpoint (WP5.9): the FireRed half of ``tools/backfill_checkpoint_index.py``
and ``python -m harness checkpoints --backfill``.

``log_moments(trial)`` reads a trial's ``turns.jsonl`` and finds, turn by turn, the moments the live harness
would have saved at (the rules of ``savepoints.py`` over the logged start-of-turn facts, and the stalls in
``extra.stuck``), whether each turn ended free, and what the game was after each turn. The core's
``eventsaves.backfill`` then runs its own rules (the same gap, cap and wait) over them. Reads only.

What a log cannot show: maps passed through within one turn (only each turn's first reading is logged), a
boss battle whose intro text was not in the turn's text seen or the next turn's screen, and the parts of a
place before WP7.43 logged ``part``. A trial resumed from a save learns the maps known before it from the
save's adapter sidecar (``arrivals``, ``exploration``) when ``start/checkpoint.state.adapter.json`` is there.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

from harness.core.interfaces import SaveMoment
from harness.gen3.facts import BADGE_NAMES
from harness.gen3.savepoints import SavePoints, boss_from_text, is_free, map_key, party_wiped, whited_out_text

STALL = "stall"
"""The core's label for a stall (``harness.core.eventsaves.STALL``; the boundary keeps it from being imported)."""
STALL_EVENTS = ("area", "escalation")


def rows(path: Path) -> Iterator[dict[str, Any]]:
    """The few fields of each turn record the rules read (streamed: a long log is tens of megabytes)."""
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            try:
                r = json.loads(raw)
            except ValueError:
                continue   # a torn last line
            if not isinstance(r, dict) or not isinstance(r.get("turn"), int):
                continue
            extra = r.get("extra") if isinstance(r.get("extra"), dict) else {}
            stuck = extra.get("stuck") if isinstance(extra.get("stuck"), dict) else {}
            hud = extra.get("hud") if isinstance(extra.get("hud"), dict) else {}
            yield {"turn": r["turn"], "facts": r.get("facts") if isinstance(r.get("facts"), dict) else {},
                   "seen": [str(t) for t in extra.get("seen_text") or [] if t],
                   "feedback": str(r.get("feedback") or ""), "events": list(stuck.get("events") or []),
                   "place": hud.get("place")}


def _game(row: dict[str, Any] | None) -> dict[str, Any]:
    """A ``save_info``-like dict from a logged reading (the start of the next turn: the game after this one)."""
    if not row:
        return {}
    f = row["facts"]
    party = [f"{m.get('species')} Lv {m.get('level')} {m.get('hp')}/{m.get('max_hp')}"
             for m in f.get("party") or () if isinstance(m, dict) and m.get("state") == "ok"]
    return {"location": f.get("location"), "place": row.get("place") or f.get("location"),
            "party": ", ".join(party) or None, "badges": f.get("badges"), "money": f.get("money"),
            "from_log": True}


def _known_maps(trial: Path) -> set[str]:
    data = None
    side = trial / "start" / "checkpoint.state.adapter.json"
    if side.is_file():
        try:
            data = json.loads(side.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
    arrivals = data.get("arrivals") if isinstance(data, dict) else None
    known = set(arrivals) if isinstance(arrivals, dict) else set()
    expl = data.get("exploration") if isinstance(data, dict) else None
    if isinstance(expl, dict) and isinstance(expl.get("maps"), dict):
        known |= set(expl["maps"])
    return known




def moments_by_turn(logged: list[dict[str, Any]], known: set[str]) -> list[tuple[int, list[SaveMoment], bool]]:
    """(turn, moments, free after it) for every logged turn: the rules of ``savepoints.py`` between a turn's
    first reading and the next one's, and the core's stalls."""
    watch = SavePoints(BADGE_NAMES)
    maps = set(known)
    out = []
    for i, row in enumerate(logged):
        start = row["facts"]
        nxt = logged[i + 1] if i + 1 < len(logged) else None
        end = nxt["facts"] if nxt is not None else None
        if not maps and map_key(start):
            maps.add(map_key(start))   # the trial's own first place is no new map
        moments: list[SaveMoment] = []
        events = [e for e in STALL_EVENTS if e in row["events"]]
        if events:
            moments.append(SaveMoment(STALL, f"a stall: {' and '.join(events)} fired at turn {row['turn']}", "before",
                                      limited=True))
        new_maps = []
        if end is not None and map_key(end) and not end.get("intro") and map_key(end) not in maps:
            maps.add(map_key(end))
            new_maps.append(str(end.get("location")))
        boss = None
        if start.get("mode") != "battle" and (end or {}).get("mode") == "battle":
            boss = boss_from_text([*row["seen"], str((end or {}).get("mode_text") or "")])
        wiped = not party_wiped(start) and ("whited out" in row["feedback"] or whited_out_text(row["seen"]))
        moments += watch.act(start, end, new_maps=new_maps, boss=boss, whited_out=wiped,
                             start_part=start.get("part") if (end or {}).get("map") == start.get("map") else None)
        out.append((row["turn"], moments, is_free(end) if end is not None else False))
    return out


def log_moments(trial: Path | str) -> tuple[list[tuple[int, list[SaveMoment], bool]], dict[int, dict[str, Any]]]:
    """For ``eventsaves.backfill``: (turn, moments, free after it) per logged turn, and the game after each turn
    (a ``save_info``-like dict read from the next turn's facts)."""
    trial = Path(trial)
    logged = list(rows(trial / "turns.jsonl"))
    games = {r["turn"] - 1: _game(r) for r in logged}
    return moments_by_turn(logged, _known_maps(trial)), games
