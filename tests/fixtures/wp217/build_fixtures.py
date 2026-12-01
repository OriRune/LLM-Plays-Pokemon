"""Rebuild the WP2.17 fixtures from the Nov 30, 2026 runs (not committed; read from ``runs/``).

    POKEMON_ROM=... .venv/bin/python tests/fixtures/wp217/build_fixtures.py [RUNS_DIR]

Each fixture is a checkpoint (``Gen3Adapter.save_checkpoint``: the state and its ``.adapter.json``):

- ``viridian_l150``: GPT-6 Luna's turn-150 checkpoint (Viridian City, south of the house door), as saved;
- ``house_follow``: from it, in the house at (25,11), the moment before the walk to the girl who wanders
  off her tile (the walk the chase in ``tests/test_wp217.py`` makes);
- ``forest_far``: Claude Haiku's turn-150 checkpoint (Viridian Forest) with its turns 151 to 194 played
  again through ``act``: the next target is a side 7 tiles away and 140 or more steps by walk;
- ``pewter_poison``: Haiku's resumed run from its Boulder Badge checkpoint, turns 455 to 482 played
  again: in Pewter City, the poisoned Wartortle at 2 HP;
- ``brock``: Haiku's resumed run from its turn-450 checkpoint, turns 451 and 452 played again: Onix at
  the battle menu, one Bubble from Brock's long speech.

Replays use the actions the runs logged, with auto-advance and walk-around on as in those runs.
"""
from __future__ import annotations

import json
import os
import random
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.core.interfaces import Button, GoTo, Press, WalkAround, WalkTo  # noqa: E402
from harness.emu.bridge import MgbaBridge  # noqa: E402
from harness.gen3 import pathfind  # noqa: E402
from harness.gen3.adapter import Gen3Adapter  # noqa: E402

RUNS = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "runs"
LUNA = RUNS / "20261130-185513_openai-gpt-6-luna_open_run_full"
HAIKU = RUNS / "20261130-185513_anthropic-claude-haiku-5.5_open_run_full"
HAIKU2 = RUNS / "20261130-190322_anthropic-claude-haiku-5.5_resume_full"
AROUND = WalkAround(2.0, 4)


def adapter(state: Path) -> Gen3Adapter:
    ad = Gen3Adapter(MgbaBridge(os.environ["POKEMON_ROM"]), map_style="rays")
    ad.load_checkpoint(state)
    return ad


def items(actions) -> list:
    out = []
    for e in actions:
        if "walk_to" in e:
            out.append(WalkTo(*e["walk_to"]))
        elif "go_to" in e:
            out.append(GoTo(e["go_to"]))
        else:
            out += [Press(Button[e["button"]])] * e.get("count", 1)
    return out


def replay(run: Path, checkpoint: str, first: int, last: int) -> Gen3Adapter:
    turns = {}
    for line in open(run / "trial_1" / "turns.jsonl", encoding="utf-8"):
        r = json.loads(line)
        turns[r["turn"]] = r
    ad = adapter(run / "trial_1" / "checkpoints" / checkpoint)
    for t in range(first, last + 1):
        r = turns.get(t)
        if r is None or r.get("skipped") or not r.get("actions"):
            continue
        ad.act(items(r["actions"]), auto_advance_text=True, walk_around=AROUND)
    return ad


def copy_checkpoint(src: Path, name: str) -> None:
    shutil.copyfile(src, HERE / f"{name}.state")
    shutil.copyfile(src.with_name(src.name + ".adapter.json"), HERE / f"{name}.state.adapter.json")


def house_follow() -> Gen3Adapter:
    """The chase that met the girl leaving her tile: spots picked by ``random.Random(1)``."""
    ad = adapter(HERE / "viridian_l150.state")
    ad.act([WalkTo(25, 11)], auto_advance_text=True)
    rng = random.Random(1)
    spots = [(1, 3), (8, 3), (4, 7), (9, 6), (1, 7)]
    for i in range(2):
        ad.act([WalkTo(*rng.choice(spots))], auto_advance_text=True)
        if i == 1:
            return ad
        o = ad.observe()
        me = (o.facts["x"], o.facts["y"])
        bodies, _ = pathfind.read_bodies(ad.bridge, ad.profile)
        near = min(bodies, key=lambda b: abs(b.current[0] - me[0]) + abs(b.current[1] - me[1]))
        ad.act([WalkTo(*near.current), Press(Button.A)], auto_advance_text=True)
    raise AssertionError("unreachable")


def main() -> None:
    copy_checkpoint(LUNA / "trial_1" / "checkpoints" / "turn_000150.state", "viridian_l150")
    house_follow().save_checkpoint(HERE / "house_follow.state")
    replay(HAIKU, "turn_000150.state", 151, 194).save_checkpoint(HERE / "forest_far.state")
    replay(HAIKU2, "milestone_boulder_badge.state", 455, 482).save_checkpoint(HERE / "pewter_poison.state")
    replay(HAIKU2, "turn_000450.state", 451, 452).save_checkpoint(HERE / "brock.state")
    for p in sorted(HERE.glob("*.state*")):
        print(p.name, p.stat().st_size)


if __name__ == "__main__":
    main()
