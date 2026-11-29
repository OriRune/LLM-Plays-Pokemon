"""Rebuild the text-map fixtures (WP7.2).

    POKEMON_ROM=... .venv/bin/python tests/fixtures/tilemap/build_fixtures.py

For each case below: load the state (and play the few presses a derived case needs), then
write beside this file

- ``<name>.json.gz``: the mode the map was read under and exactly the memory
  ``read_tilemap`` read (RAM and ROM ranges), so tests/test_tilemap.py replays it without
  the emulator;
- ``<name>.txt``: the rendered map, or ``None``;
- ``<name>.png``: the frame, for checking the map against the screen by eye (map cases only).

The emulator is deterministic, so a rebuild gives the same files while the states are
unchanged.
"""
from __future__ import annotations

import gzip
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.core.interfaces import Button as K  # noqa: E402
from harness.emu.bridge import MgbaBridge  # noqa: E402
from harness.gen3 import tilemap  # noqa: E402
from harness.gen3.actions import Executor  # noqa: E402
from harness.gen3.mode import read_mode  # noqa: E402
from harness.gen3.profiles import profile_for  # noqa: E402

STATES = ROOT / "states" / "firered"
READER = ROOT / "tests" / "fixtures" / "reader"

#: name -> (start state, presses after loading, expected (group, num, x, y) or None)
CASES = {
    "bedroom": (STATES / "s1_bedroom.state", [], (4, 1, 6, 6)),
    "house_1f_from_stairs": (STATES / "s1_bedroom.state",
                             [K.RIGHT] * 4 + [K.UP] * 4 + [K.LEFT], (4, 0, None, None)),
    "pallet_town": (STATES / "s2_pallet_outdoors.state", [], (3, 0, 6, 8)),
    "pallet_town_dialog": (STATES / "fx_dialog_open.state", [], (3, 0, 9, 10)),
    "lab_starter_chosen": (STATES / "s3_lab_starter_chosen.state", [], (4, 3, 10, 5)),
    "lab_after_rival": (STATES / "s4_lab_after_rival.state", [], (4, 3, 7, 8)),
    "route1_south": (STATES / "fx_route1_overworld.state", [], (3, 19, 12, 39)),
    "route1_start_menu": (STATES / "fx_start_menu.state", [], (3, 19, 12, 37)),
    "route1_ledges": (READER / "r1_potion.state", [], (3, 19, 6, 28)),
    "viridian_city": (STATES / "s5_viridian_pokedex.state", [], (3, 1, 26, 28)),
    "pokemon_center_mat": (STATES / "s5_viridian_pokedex.state", [K.UP, K.UP], (5, 4, None, None)),
    "viridian_mart": (READER / "viridian_mart_shopping.state", [], (5, 3, 4, 3)),
    "viridian_south_entrance": (READER / "viridian_pokedex.state", [], (3, 1, 23, 39)),
    # No map: battles, menus that cover the screen, a door transition.
    "wild_battle_menu": (STATES / "fx_wild_battle_menu.state", [], None),
    "rival_battle_menu": (STATES / "fx_rival_battle_menu.state", [], None),
    "bag_menu": (STATES / "fx_bag_menu.state", [], None),
    "party_menu": (STATES / "fx_party_menu.state", [], None),
    "door_transition": (STATES / "fx_door_transition.state", [], None),
}


class Recorder:
    """Passes reads through to the bridge and remembers every range read."""

    def __init__(self, bridge):
        self.bridge, self.ranges = bridge, []

    def read_range(self, address, length):
        self.ranges.append((address, length))
        return self.bridge.read_range(address, length)

    def read8(self, address):
        return self.read_range(address, 1)[0]

    def read16(self, address):
        return int.from_bytes(self.read_range(address, 2), "little")

    def read32(self, address):
        return int.from_bytes(self.read_range(address, 4), "little")


def where(bridge, profile):
    sb1 = bridge.read32(profile.symbol("gSaveBlock1Ptr"))
    data = bridge.read_range(sb1, 6)
    x, y = int.from_bytes(data[0:2], "little", signed=True), int.from_bytes(data[2:4], "little", signed=True)
    return data[4], data[5], x, y


def build():
    rom = os.environ.get("POKEMON_ROM", str(ROOT / "Pokemon Fire Red.gba"))
    bridge = MgbaBridge(rom)
    profile = profile_for(bridge)
    executor = Executor(bridge, profile)
    for name, (state, presses, expect) in CASES.items():
        bridge.load_state(state)
        for button in presses:
            bridge.press(button, profile.press_hold_frames, profile.press_release_frames)
            executor.settled = False
            executor.settle()
        mode = read_mode(bridge, profile)
        if expect is not None:
            here = where(bridge, profile)
            want = tuple(e if e is not None else h for e, h in zip(expect, here))
            if here != want:
                raise SystemExit(f"{name}: expected {want}, at {here}")
        tilemap._ATTRIBUTE_CACHE.clear()   # record the ROM tables too
        recorder = Recorder(bridge)
        tm = tilemap.read_tilemap(recorder, profile, mode)
        if (tm is None) != (expect is None):
            raise SystemExit(f"{name}: map {'missing' if tm is None else 'present'} ({mode.detail})")
        text = tilemap.render(tm) if tm is not None else "None"
        regions = {f"{a:#010x}": bridge.read_range(a, n).hex() for a, n in sorted(set(recorder.ranges))}
        data = {"state": state.name, "presses": [b.name for b in presses],
                "mode": {"mode": mode.mode, "detail": mode.detail, "idle": mode.idle,
                         "waiting_for": mode.waiting_for},
                "regions": regions}
        (HERE / f"{name}.json.gz").write_bytes(gzip.compress(json.dumps(data, sort_keys=True).encode(), mtime=0))
        (HERE / f"{name}.txt").write_text(text + "\n", encoding="utf-8")
        if tm is not None:
            bridge.frame().save(HERE / f"{name}.png", optimize=True)
        print(f"{name}: {mode.detail}, {len(text)} chars", flush=True)


if __name__ == "__main__":
    build()
