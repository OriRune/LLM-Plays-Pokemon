"""Events of a continued trial, counted from RAM (WP5.11; the continuation battery of P9).

    .venv/bin/python tools/continue_score.py RUN_OR_TRIAL_DIR --from-turn T --set vr2f|vr1f_open [--window 40] [--json]

``RamTap`` is attached by ``tools/continue_from.py`` to the adapter of the trial. At every settled reading of an act
(after every press, as the exploration memory is fed) it notes the map, the tile and the mode; at both ends of a turn
it reads Victory Road's switch vars and the map's blocks; a push is what the executor itself read from the boulder
object. It reads RAM only, after the adapter has done its own reading, steps nothing and tells the model nothing.
One line per turn goes to ``ram.jsonl`` in the trial folder. ``score`` then reads that file and the trial's records.

What is counted (``score``), from the turn the trial was handed to the model:

* ``arrivals``: every map entered, with the act it happened in (1: the first act); ``quick_return``: the player was
  back on the earlier floor (set ``vr2f``: 1F or Route 23; ``vr1f_open``: Route 23) within ``QUICK_ACTS`` acts;
* ``switch_pressed``: a floor switch's var went from 0 to set. A boulder pushed again onto a pressed switch changes
  no var and is no event (Terra 2, T8078);
* ``opened``: tiles whose collision went from blocked to open during an act;
* ``crossed``: the player stood on a tile that a Victory Road switch opens, for the first time in the continuation;
* ``next_floor``: ``vr2f``: 3F; ``vr1f_open``: 2F;
* pushes, white-outs (every member at 0 HP), battles and the turns that began in one, skipped turns.

``first_productive``: for ``vr2f`` the first of switch, crossing and 3F; for ``vr1f_open`` 2F. ``productive`` says
whether it came before any return. The events are reported side by side; there is no composite score.

The switches, their vars and the tiles they open are pret's (``data/maps/VictoryRoad_*/scripts.inc``: the setmetatile
lines of each ``FloorSwitch`` script). Entering Route 23 sets every var back to 0 (``Route23_OnTransition``).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RAM_FILE = "ram.jsonl"
QUICK_ACTS = 8
WINDOW = 40
VR1F, VR2F, VR3F, ROUTE23 = "MAP_VICTORY_ROAD_1F", "MAP_VICTORY_ROAD_2F", "MAP_VICTORY_ROAD_3F", "MAP_ROUTE23"

SWITCHES: dict[str, tuple[str, tuple[tuple[int, int], ...]]] = {
    "VAR_MAP_SCENE_VICTORY_ROAD_1F": (VR1F, ((12, 14), (12, 15))),
    "VAR_MAP_SCENE_VICTORY_ROAD_2F_BOULDER1": (VR2F, ((13, 10), (13, 11))),
    "VAR_MAP_SCENE_VICTORY_ROAD_2F_BOULDER2": (VR2F, ((33, 16), (33, 17))),
    "VAR_MAP_SCENE_VICTORY_ROAD_3F": (VR3F, ((12, 12), (12, 13))),
}
"""Var of a floor switch -> its map and the tiles its script opens."""

SETS: dict[str, dict[str, Any]] = {
    "vr2f": {"start": VR2F, "returns": (VR1F, ROUTE23), "next": VR3F, "productive": ("switch", "crossed", "next_floor")},
    "vr1f_open": {"start": VR1F, "returns": (ROUTE23,), "next": VR2F, "productive": ("next_floor",)},
}


class RamTap:
    """What RAM showed during each act of one trial. ``attach`` it to a ``Gen3Adapter``, pass it the loop's events
    (``__call__``). An adapter without the executor (a fake game) is left alone and nothing is written."""

    def __init__(self) -> None:
        self.adapter: Any = None
        self.path: Path | None = None
        self.row: dict[str, Any] | None = None
        self._ground: Any = None

    def attach(self, adapter: Any) -> None:
        executor = getattr(adapter, "executor", None)
        if executor is None or not hasattr(executor, "_listener"):
            return
        self.adapter = adapter
        listener, take_push = executor._listener, executor._take_push

        def listen(facts, button):
            listener(facts, button)
            self._reading(facts)

        def pushed():
            push = take_push()
            if push is not None and self.row is not None:
                self.row["pushes"].append(push.to_json())
            return push

        executor._listener, executor._take_push = listen, pushed

    def __call__(self, name: str, data: Mapping[str, Any]) -> None:
        if name == "trial_start":
            self.path = Path(data["operator_dir"]).parent / RAM_FILE if data.get("operator_dir") else None
        elif self.adapter is None:
            return
        elif name == "turn_start":
            self.row = {"turn": data["turn"], "vars": self._vars(), "readings": [], "pushes": [], "wiped": False}
            self._ground = self._blocks()
            self._reading_now()
        elif name == "turn_end" and self.row is not None:
            row, self.row = self.row, None
            row["vars_end"] = self._vars()
            row["opened"], row["closed"] = self._changed(self._ground, self._blocks())
            if self.path is not None:
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row) + "\n")

    def _note(self, at: list[Any]) -> None:
        readings = self.row["readings"]
        if not readings or readings[-1] != at:
            readings.append(at)

    def _reading(self, facts: Any) -> None:
        if self.row is None:
            return
        s = facts.snapshot
        self._note([self.adapter.profile.map_constant(s.map_group, s.map_num), s.x, s.y, facts.mode])
        party = [m for m in facts.party if m.usable]
        if party and all(m.hp == 0 for m in party):
            self.row["wiped"] = True

    def _reading_now(self) -> None:
        from harness.gen3.mode import read_mode
        from harness.gen3.reader import Reader
        a = self.adapter
        s = Reader(a.bridge, a.profile).snapshot()
        self._note([a.profile.map_constant(s.map_group, s.map_num), s.x, s.y, read_mode(a.bridge, a.profile).mode])

    def _vars(self) -> dict[str, int]:
        from harness.gen3.reader import Reader
        reader = Reader(self.adapter.bridge, self.adapter.profile)
        return {name: reader.var(name) for name in SWITCHES}

    def _blocks(self) -> Any:
        from harness.gen3.ground import read_ground
        return read_ground(self.adapter.bridge, self.adapter.profile)

    @staticmethod
    def _changed(old: Any, new: Any) -> tuple[list, list]:
        from harness.gen3.ground import changes
        if old is None or new is None or old.key != new.key:
            return [], []
        return tuple([list(t) for t in tiles] for tiles in changes(old.rows, new.rows))


# --------------------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------------------


def events(rows: Sequence[Mapping[str, Any]], set_name: str, from_turn: int, window: int) -> list[dict[str, Any]]:
    """The events of the acts of turns ``from_turn`` .. ``from_turn + window - 1``, in order. ``act`` counts the turns
    from 1."""
    spec = SETS[set_name]
    out: list[dict[str, Any]] = []
    tiles = {(m, t): var for var, (m, ts) in SWITCHES.items() for t in ts}
    crossed: set[str] = set()
    here: str | None = None
    for row in rows:
        act = row["turn"] - from_turn + 1
        if act < 1 or act > window:
            continue

        def add(kind: str, **what: Any) -> None:
            out.append({"act": act, "turn": row["turn"], "kind": kind, **what})

        for p in row["pushes"]:
            add("push", **p)
        for var, was in row["vars"].items():
            if not was and row["vars_end"].get(var):
                add("switch", var=var)
        if row["opened"]:
            add("opened", tiles=row["opened"])
        for m, x, y, mode in row["readings"]:
            if here is not None and m != here:
                add("arrival", map=m, came_from=here)
                if m in spec["returns"]:
                    add("return", map=m)
                if m == spec["next"]:
                    add("next_floor", map=m)
            here = m
            var = tiles.get((m, (x, y)))
            if var is not None and var not in crossed:
                crossed.add(var)
                add("crossed", var=var, tile=[x, y])
        if row["wiped"]:
            add("white_out")
    return out


def score(rows: Sequence[Mapping[str, Any]], records: Sequence[Mapping[str, Any]], set_name: str, from_turn: int,
          window: int = WINDOW) -> dict[str, Any]:
    """The summary of one continuation (module docstring); every event is kept in ``events``."""
    found = events(rows, set_name, from_turn, window)
    kinds = SETS[set_name]["productive"]
    first = next((i for i, e in enumerate(found) if e["kind"] in kinds), None)
    back = next((i for i, e in enumerate(found) if e["kind"] == "return"), None)
    played = [r for r in records if from_turn <= r["turn"] < from_turn + window]
    in_battle = [r["mode"] == "battle" for r in played]
    walked = [m for row in rows if from_turn <= row["turn"] < from_turn + window for *_, m in row["readings"]]

    def count(kind: str) -> int:
        return sum(e["kind"] == kind for e in found)

    return {
        "set": set_name, "from_turn": from_turn, "window": window, "turns": len(played),
        "first_productive": None if first is None else {k: found[first][k] for k in ("act", "kind")},
        "first_return": None if back is None else {"act": found[back]["act"], "map": found[back]["map"]},
        "productive": first is not None and (back is None or first < back),
        "quick_return": back is not None and found[back]["act"] <= QUICK_ACTS,
        "returns": count("return"), "arrivals": count("arrival"), "switches": count("switch"),
        "crossings": count("crossed"), "ground_opened": count("opened"), "next_floor": count("next_floor"),
        "pushes": count("push"), "white_outs": count("white_out"),
        "battles": sum(b == "battle" and a != "battle" for a, b in zip([None, *walked], walked)),
        "battle_turns": sum(in_battle), "skipped": sum(bool(r.get("skipped")) for r in played),
        "events": found,
    }


def read_rows(trial: Path) -> list[dict[str, Any]]:
    path = Path(trial) / RAM_FILE
    if not path.is_file():
        raise FileNotFoundError(f"{path}: this trial was not played by continue_from.py")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def score_trial(trial: Path, set_name: str, from_turn: int, window: int = WINDOW) -> dict[str, Any]:
    trial = Path(trial)
    records = [json.loads(line) for line in (trial / "turns.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    return score(read_rows(trial), records, set_name, from_turn, window)


def event_text(e: Mapping[str, Any]) -> str:
    what = {k: v for k, v in e.items() if k not in ("act", "turn", "kind")}
    return f"act {e['act']:>2} T{e['turn']} {e['kind']} " + " ".join(f"{k}={v}" for k, v in what.items())


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    p.add_argument("trial", type=Path)
    p.add_argument("--from-turn", type=int, required=True)
    p.add_argument("--set", dest="set_name", choices=sorted(SETS), required=True)
    p.add_argument("--window", type=int, default=WINDOW)
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    trial = a.trial if (a.trial / "turns.jsonl").is_file() else a.trial / "trial_1"
    s = score_trial(trial, a.set_name, a.from_turn, a.window)
    if a.json:
        print(json.dumps(s, indent=1))
        return 0
    print("\n".join(event_text(e) for e in s["events"]) or "no event")
    print(" ".join(f"{k}={v}" for k, v in s.items() if k != "events"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
