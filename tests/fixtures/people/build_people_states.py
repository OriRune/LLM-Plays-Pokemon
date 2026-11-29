"""Rebuild the people-memory fixture state (WP7.5).

    .venv/bin/python tests/fixtures/people/build_people_states.py

(The ROM is ``$POKEMON_ROM`` if set, else the one in the project root.)

- ``near_bug_catcher``: from tests/fixtures/reader/viridian_pokedex.state, walk north through
  Viridian City (the old man's coffee scene and catching demo are pressed through with A),
  Route 2 and the forest gate into Viridian Forest, to (42,46): one step south of the sight
  line of the bug catcher at (47,45) (he faces left and sees 5 tiles: x 42..46 on row 45).
  A press of UP from there walks into his sight and he comes over.

Navigation uses the reader fixture builder's path search (tests/fixtures/reader/
build_reader_states.py); those RAM reads are scripting aids, not what is under test. The
emulator is deterministic, so a rebuild gives the same state while viridian_pokedex is
unchanged. About 7 s.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
for path in (ROOT, ROOT / "tools", ROOT / "tests" / "fixtures" / "reader"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import build_reader_states as rs  # noqa: E402
import build_states as bs  # noqa: E402
from harness.core.interfaces import Button as K  # noqa: E402

VIRIDIAN_CITY, ROUTE_2, FOREST_GATE, VIRIDIAN_FOREST = (3, 1), (3, 20), (15, 0), (1, 0)


def walk(g, target, tries=5):
    """``rs.go``, pressing A through a scene the path walks into (the old man in Viridian
    City talks, shows how to catch a Pokémon and talks again: longer than ``rs.settle``)."""
    for _ in range(tries):
        try:
            rs.go(g, target)
            return
        except bs.StageError:
            for _ in range(400):
                if g.free():
                    break
                g.press(K.A)
                g.step(10)
    g.fail(f"did not reach {target}")


def through(g, button, here, cap=10):
    """Press ``button`` until the map is no longer ``here``."""
    for _ in range(cap):
        if g.pos()[2:] != here:
            return
        g.press(button)
        rs.settle(g)
    g.fail(f"did not leave map {here}")


def build():
    from harness.emu.bridge import MgbaBridge
    bridge = MgbaBridge(os.environ.get("POKEMON_ROM") or rs.ROM)
    g = bs.Game(bridge, HERE)
    g.stage = "near_bug_catcher"
    bridge.load_state(ROOT / "tests" / "fixtures" / "reader" / "viridian_pokedex.state")
    walk(g, (19, 0))                      # Viridian City's north edge
    through(g, K.UP, VIRIDIAN_CITY)
    g.check(g.pos()[2:] == ROUTE_2, "not on Route 2")
    walk(g, (5, 52))                      # below the forest gate's door (5,51)
    through(g, K.UP, ROUTE_2)
    g.check(g.pos()[2:] == FOREST_GATE, "not in the forest gate")
    walk(g, (7, 2))                       # below the gate's north warp (7,1): into the forest
    through(g, K.UP, FOREST_GATE)
    g.check(g.pos()[2:] == VIRIDIAN_FOREST, "not in Viridian Forest")
    walk(g, (42, 46))
    g.wait(lambda: not g.has_task(bs.TASK_MAP_NAME_POPUP), 300, "the map name popup to go")
    g.check(g.pos() == (42, 46, *VIRIDIAN_FOREST), "not below the bug catcher's sight line")
    g.save("near_bug_catcher", "Viridian Forest (42,46), one step below the sight line of the bug catcher at (47,45)")


if __name__ == "__main__":
    try:
        build()
    except bs.StageError as error:
        raise SystemExit(f"FAILED {error}")
