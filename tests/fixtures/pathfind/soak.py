"""Soak test for the pathfinder (WP7.6): many random walks, every step checked.

    POKEMON_ROM=... .venv/bin/python tests/fixtures/pathfind/soak.py [--walks N] [--seed S] [--out FILE]

Each episode loads a start state where the player is free (``START_STATES``), idles a random
number of frames (wandering people move, the RNG changes) and then sends up to ``CHAIN`` acts
in a row, each holding a ``walk_to`` picked by a seeded RNG: a random tile of the map (open
ground most of the time, anything now and then), the tile of someone on the map, a warp tile,
a tile off the map, with an A after it or a press before it now and then, with auto-advance on
or off. A chain ends when the player is no longer free (a battle, a dialog, a scene); the next
act in such a state is a walk too, so "not free" is exercised, and then the episode reloads.

Checked after every act (a failure is listed with the state, idle frames and actions, so it
can be replayed):

- no exception; ``executed`` holds each walk once and never more items than were requested;
- no press of the act (a walk's own presses included) ran to the settle cap; caps met before
  the first press or while auto-advance paged text are listed apart (``other_caps``): the
  only ones met are in the old man's catching demonstration in Viridian City, a battle the
  game plays by itself whose text outlasts the cap, with or without walks;
- a walk that says it arrived is where it says: ``arrive`` on the target tile, ``beside`` on
  a neighbour of the target and (with no event after it) facing it, ``across`` two tiles away
  with a counter between, ``warp`` in another map; the feedback's "to (x,y)" and "next to"
  tiles agree with RAM;
- no walk changed the map unless it was a ``warp`` walk on its last press (no warp walked into
  on the way, no map edge crossed).

Checked on every press of a walk (``Soak._walk_step``): the text map's ``predict_step`` read
just before the press against what the game did (``move``, ``jump``, ``warp``, ``blocked``;
a press after which the mode changed while the player stayed put is ``interrupted`` and not
compared, as in tests/fixtures/tilemap/walk_check.py). A disagreement where someone stood on,
or had just left, the tile pressed into is listed as ``moving_person`` and is not a failure:
the map shows a person where they were when it was read.

Writes a JSON report (counts, endings, events, replans, maps, disagreements, failures).
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.core.interfaces import Button, Press, WalkTo  # noqa: E402
from harness.emu.bridge import MgbaBridge  # noqa: E402
from harness.gen3 import pathfind  # noqa: E402
from harness.gen3.actions import Executor  # noqa: E402
from harness.gen3.profiles import profile_for  # noqa: E402
from harness.gen3.tilemap import COUNTER, DIRECTIONS, DOOR, PRESS_WARP, STEP_WARP, predict_step, read_tilemap  # noqa: E402

START_STATES = [
    ROOT / "states" / "firered" / f"{n}.state" for n in
    ("s1_bedroom", "s2_pallet_outdoors", "s3_lab_starter_chosen", "s4_lab_after_rival",
     "s5_viridian_pokedex", "fx_route1_overworld")
] + [
    ROOT / "tests" / "fixtures" / "reader" / f"{n}.state" for n in
    ("r1_potion", "viridian_pokedex", "viridian_mart_shopping", "lab_pokedex", "rival_lost")
] + [ROOT / "tests" / "fixtures" / "people" / "near_bug_catcher.state"]
CHAIN = 6
_NAMES = {Button.UP: "up", Button.DOWN: "down", Button.LEFT: "left", Button.RIGHT: "right"}
_TO = re.compile(r"[Ww]alked \d+ steps? to (?:the (?:door|entrance|exit) at )?\((-?\d+),(-?\d+)\)(?:, (next to|across the counter from) \((-?\d+),(-?\d+)\))?")


class Soak(Executor):
    """The executor, with every press of a walk compared with ``predict_step``."""

    def __init__(self, bridge, profile):
        super().__init__(bridge, profile)
        self.steps = Counter()           # "agree", "interrupted", "moving_person", "disagree", "no_map"
        self.disagreements: list = []
        self.context: dict = {}

    def _walk_step(self, walk, index, button, before, log, settles, records):
        tm = read_tilemap(self.bridge, self.profile)
        bodies, _ = pathfind.read_bodies(self.bridge, self.profile)
        s0 = before.snapshot
        here, map0 = (s0.x, s0.y), (s0.map_group, s0.map_num)
        result = super()._walk_step(walk, index, button, before, log, settles, records)
        after = result[0]
        s1 = after.snapshot
        if tm is None:
            self.steps["no_map"] += 1
            return result
        direction = _NAMES[button]
        dx, dy = DIRECTIONS[direction]
        if (s1.map_group, s1.map_num) != map0:
            got = "warp"
        elif (s1.x, s1.y) == (here[0] + dx, here[1] + dy):
            got = "move"
        elif (s1.x, s1.y) == (here[0] + 2 * dx, here[1] + 2 * dy):
            got = "jump"
        elif (s1.x, s1.y) == here:
            got = "blocked"
        else:
            got = f"other {s1.x},{s1.y}"
        want = predict_step(tm, direction)
        if got == want:
            self.steps["agree"] += 1
        elif got == "blocked" and after.mode != "overworld":
            self.steps["interrupted"] += 1
        else:
            near = {(here[0] + dx, here[1] + dy), (here[0] + 2 * dx, here[1] + 2 * dy)}
            bodies_after, _ = pathfind.read_bodies(self.bridge, self.profile)
            moving = any(b.current in near or b.previous in near for b in bodies + bodies_after)
            kind = "moving_person" if moving else "disagree"
            self.steps[kind] += 1
            self.disagreements.append({"kind": kind, "from": list(here), "map": list(map0), "press": direction,
                                       "map_says": want, "game_did": got, **self.context})
        return result


def _pick(rng: random.Random, ex: Soak) -> list:
    """One act: a walk_to somewhere, sometimes with an A after it or a press before it."""
    b, p = ex.bridge, ex.profile
    try:
        terrain = pathfind.read_terrain(b, p)
    except Exception:
        terrain = None
    w, h = (terrain.width, terrain.height) if terrain is not None else (20, 20)
    roll = rng.random()
    if roll < 0.05:
        target = rng.choice([(-1, rng.randrange(h)), (w, rng.randrange(h)), (rng.randrange(w), h + rng.randrange(5)),
                             (rng.randrange(w), -3)])
    elif roll < 0.15 and terrain is not None and terrain.bodies:
        target = rng.choice(terrain.bodies).current
    elif roll < 0.25 and terrain is not None:
        warps = [(x, y) for x in range(w) for y in range(h)
                 if terrain.tile(x, y, terrain.player_elevation)[0] in (DOOR, STEP_WARP, PRESS_WARP)]
        target = rng.choice(warps) if warps else (rng.randrange(w), rng.randrange(h))
    elif roll < 0.6 and terrain is not None:
        open_tiles = [(x, y) for x in range(w) for y in range(h)
                      if terrain.tile(x, y, terrain.player_elevation)[0] in (".", ",")]
        target = rng.choice(open_tiles) if open_tiles else (0, 0)
    else:
        target = (rng.randrange(w), rng.randrange(h))
    acts: list = []
    if rng.random() < 0.08:
        acts.append(Press(rng.choice((Button.UP, Button.DOWN, Button.LEFT, Button.RIGHT)), rng.choice((1, 2))))
    acts.append(WalkTo(*target))
    if rng.random() < 0.2:
        acts.append(Press(Button.A))
    if rng.random() < 0.05:
        acts.append(WalkTo(rng.randrange(w), rng.randrange(h)))
    return acts


def _check(ex: Soak, acts, result, details, records, start_map) -> list[str]:
    """The act-level invariants of the module docstring; a list of what failed."""
    bad = []
    walks_requested = [a for a in acts if isinstance(a, WalkTo)]
    walks_run = [a for a in result.executed if isinstance(a, WalkTo)]
    if walks_run != walks_requested[:len(walks_run)]:
        bad.append("executed walks are not the requested ones in order")
    if len(result.executed) > result.requested:
        bad.append("more items executed than requested")
    # A cap met before the act's first press or by auto-advance (both met only in the old man's
    # catching demonstration in Viridian City, a battle the game plays by itself, whose text
    # outlasts the settle cap) is not the walk's doing: listed apart (``other_caps``), not a
    # failure. A cap on a press of the act is one.
    if any(c["press"] is not None and "auto" not in c for c in details.get("cap_hits", [])):
        bad.append("a press of the act ended unsettled (settle cap)")
    if ex.last_settle is None:
        bad.append("never settled")
    walks = details.get("walks", [])
    for number, w in enumerate(walks):
        last = None
        mine = [r for r in records if r.walk == number]
        if mine:
            last = mine[-1].after
        if last is None:
            if w["ended"] == "arrived" and w["steps"] > 0:
                bad.append(f"walk to {w['target']} arrived with no presses")
            continue
        s = last.snapshot
        pos, facing = (s.x, s.y), s.facing
        first_map = (mine[0].before.snapshot.map_group, mine[0].before.snapshot.map_num)
        changed_map = (s.map_group, s.map_num) != first_map
        tx, ty = w.get("moved") or w["target"]      # WP2.17: a walk that followed someone who moved
        if changed_map and not (w["kind"] == "warp" and w["ended"] == "arrived"):
            bad.append(f"walk to {w['target']} changed the map without arriving through a warp ({w['ended']})")
        if w["ended"] != "arrived":
            continue
        if w["kind"] == "arrive" and pos != (tx, ty):
            bad.append(f"walk said it arrived at {w['target']} but the player is at {pos}")
        if w["kind"] == "warp" and not changed_map:
            bad.append(f"warp walk to {w['target']} arrived without a map change")
        if w["kind"] in ("beside", "across"):
            sx, sy = w["stand"]
            dist = abs(sx - tx) + abs(sy - ty)
            if pos != (sx, sy):
                bad.append(f"walk beside {w['target']} ended at {pos}, not {w['stand']}")
            if (w["kind"] == "beside" and dist != 1) or (w["kind"] == "across" and dist != 2):
                bad.append(f"stand {w['stand']} is not {w['kind']} {w['target']}")
            if w["event"] is None and facing != w["face"]:
                bad.append(f"walk beside {w['target']} ended facing {facing}, not {w['face']}")
            if w["kind"] == "across":
                mid = ((sx + tx) // 2, (sy + ty) // 2)
                terrain = pathfind.read_terrain(ex.bridge, ex.profile) if not changed_map else None
                if terrain is not None and terrain.tile(*mid, terrain.player_elevation)[0] != COUNTER:
                    bad.append(f"across {w['target']}: no counter at {mid}")
    for m in _TO.finditer(result.feedback):
        x, y = int(m.group(1)), int(m.group(2))
        claimed = [w for w in walks if w["ended"] == "arrived"
                   and ((w["kind"] != "warp" and tuple(w["stand"]) == (x, y))
                        or (w["kind"] == "warp" and tuple(w["target"]) == (x, y)))]
        if not claimed:
            bad.append(f"feedback claims a walk to ({x},{y}) that no arrived walk stands on")
        if m.group(3):
            nx, ny = int(m.group(4)), int(m.group(5))
            d = abs(nx - x) + abs(ny - y)
            if (m.group(3) == "next to" and d != 1) or (m.group(3) != "next to" and d != 2):
                bad.append(f"feedback: ({x},{y}) is not {m.group(3)} ({nx},{ny})")
    return bad


def soak(walks: int, seed: int, rom: Path) -> dict:
    rng = random.Random(seed)
    bridge = MgbaBridge(rom)
    profile = profile_for(bridge)
    ex = Soak(bridge, profile)
    report = {"seed": seed, "acts": 0, "walks": 0, "ended": Counter(), "events": Counter(), "kinds": Counter(),
              "replans": Counter(), "maps": Counter(), "steps": None, "disagreements": [], "failures": [],
              "walk_steps": 0, "seconds": 0.0, "auto": 0, "other_caps": []}
    t0 = time.perf_counter()
    while report["walks"] < walks:
        state = rng.choice(START_STATES)
        idle = rng.randrange(0, 240)
        bridge.load_state(state)
        bridge.set_keys([])
        bridge.step(idle)
        ex.settled, ex.last_settle = False, None
        ex.settle()
        for n in range(CHAIN):
            acts = _pick(rng, ex)
            auto = rng.random() < 0.5
            ex.context = {"state": state.name, "idle": idle, "chain": n, "acts": [repr(a) for a in acts], "auto": auto}
            start = ex.facts()[0].snapshot
            try:
                result, details, records = ex.run(acts, auto_advance_text=auto)
            except Exception as exc:          # never raises: this is a failure
                report["failures"].append({**ex.context, "why": [f"raised {type(exc).__name__}: {exc}"]})
                break
            report["acts"] += 1
            report["auto"] += auto
            for w in details.get("walks", []):
                report["walks"] += 1
                report["ended"][w["ended"]] += 1
                report["events"][str(w["event"])] += 1
                report["kinds"][str(w["kind"])] += 1
                report["replans"][w["replans"]] += 1
                report["walk_steps"] += w["presses"]
            report["maps"][f"{start.map_group}.{start.map_num}"] += 1
            if any(c["press"] is None or "auto" in c for c in details.get("cap_hits", [])):
                report["other_caps"].append({**ex.context, "feedback": result.feedback})
            bad = _check(ex, acts, result, details, records, (start.map_group, start.map_num))
            if bad:
                report["failures"].append({**ex.context, "feedback": result.feedback, "walks": details.get("walks"),
                                           "why": bad})
            if ex.facts()[0].mode != "overworld" and rng.random() < 0.7:
                break
    report["seconds"] = round(time.perf_counter() - t0, 1)
    report["steps"] = dict(ex.steps)
    report["disagreements"] = ex.disagreements
    for key in ("ended", "events", "kinds", "replans", "maps"):
        report[key] = dict(sorted(report[key].items(), key=lambda kv: str(kv[0])))
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--walks", type=int, default=300)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    rom = Path(os.environ["POKEMON_ROM"])
    report = soak(args.walks, args.seed, rom)
    text = json.dumps(report, indent=1)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    summary = {k: report[k] for k in ("seed", "acts", "walks", "walk_steps", "ended", "kinds", "steps", "seconds")}
    print(json.dumps(summary))
    print(f"failures: {len(report['failures'])}, disagreements: {len(report['disagreements'])}, "
          f"other caps: {len(report['other_caps'])}")
    return 1 if report["failures"] or any(d["kind"] == "disagree" for d in report["disagreements"]) else 0


if __name__ == "__main__":
    sys.exit(main())
