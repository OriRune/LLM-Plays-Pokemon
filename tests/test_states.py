"""WP2.8: the scripted save states in states/firered/.

Every state named here must exist, load in a fresh bridge, and match the digests
that tools/build_states.py recorded in states/firered/manifest.json when it made
it: the frame right after the load (the state's screenshot), the game's memory
(EWRAM, IWRAM, VRAM, OAM, palette RAM), the map and position, and the frame
after a fixed number of idle frames. The scenario starts must also be
playable: the player can walk and open the start menu. The fifth, s5_viridian_pokedex,
is not made by build_states.py but by tools/build_state_s5.py; the manifest entry it adds
carries a "builder" key, which build_states.py preserves on a rebuild. So does s0_new_game
(WP7.40, tools/build_state_s0.py): the first page of the new-game intro, which has the game's own
options (text MID, battle scene ON) and no map, and is checked in tests/test_new_game.py.

The full rebuild from power-on takes about 15 seconds, so it only runs with
BUILD_STATES_FULL=1 in the environment. It rebuilds every state into a temporary
folder and requires the same digests as the committed manifest.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.rom

ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"

SCENARIOS = ["s1_bedroom", "s2_pallet_outdoors", "s3_lab_starter_chosen", "s4_lab_after_rival",
             "s5_viridian_pokedex"]
NEW_GAME = "s0_new_game"    # WP7.40: the intro, before the options can be changed
FIXTURES = [
    "fx_dialog_open", "fx_dialog_printing", "fx_start_menu", "fx_rival_battle_menu",
    "fx_wild_battle_menu", "fx_wild_battle_message", "fx_route1_overworld", "fx_mid_step",
    "fx_door_transition", "fx_party_menu", "fx_bag_menu",
    # extras beyond the brief's list
    "fx_yes_no", "fx_battle_move_menu", "fx_cutscene_escort",
]
ALL = SCENARIOS + FIXTURES + [NEW_GAME]


def _load_tool():
    spec = importlib.util.spec_from_file_location("build_states", ROOT / "tools" / "build_states.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("build_states", module)  # dataclasses look their module up there
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tool():
    return _load_tool()


@pytest.fixture(scope="module")
def manifest():
    return json.loads((STATES / "manifest.json").read_text())


def _fresh(rom_path, name):
    from harness.emu.bridge import MgbaBridge
    bridge = MgbaBridge(rom_path)
    bridge.load_state(STATES / f"{name}.state")
    return bridge


def test_every_state_is_listed_and_present(manifest):
    assert set(manifest["states"]) == set(ALL)
    readme = (STATES / "README.md").read_text()
    for name in ALL:
        assert (STATES / f"{name}.state").is_file(), name
        assert f"`{name}`" in readme, name


@pytest.mark.parametrize("name", ALL)
def test_state_loads_and_matches_its_digests(rom_path, tool, manifest, name):
    entry = manifest["states"][name]
    bridge = _fresh(rom_path, name)
    assert bridge.rom_sha1() == manifest["rom_sha1"]
    assert tool.frame_digest(bridge) == entry["frame_sha256"]
    assert tool.ram_digest(bridge) == entry["ram_sha256"]
    game = tool.Game(bridge, None)
    x, y, group, num = game.pos()
    assert [group, num] == entry["map"] and [x, y] == entry["pos"]
    assert [list(p) for p in game.party()] == entry["party"]
    if name == NEW_GAME:
        assert game.options() == (1, False), "a new game's own options: text MID and battle scene ON"
    else:
        assert game.options() == (tool.TEXT_SPEED_FAST, True), "text FAST and battle scene OFF"
    bridge.step(manifest["after_frames"])
    assert tool.frame_digest(bridge) == entry["after_sha256"]


@pytest.mark.parametrize("name, path, end", [
    ("s1_bedroom", "R1 L1 D1", (6, 7)),
    ("s2_pallet_outdoors", "D1 R1 U1", (7, 8)),
    ("s3_lab_starter_chosen", "D1 L1", (9, 6)),
    ("s4_lab_after_rival", "U1 D1 L1", (6, 8)),
    ("s5_viridian_pokedex", "R1 L1 D1", (26, 29)),
])
def test_scenario_state_is_playable(rom_path, tool, name, path, end):
    game = tool.Game(_fresh(rom_path, name), None)
    game.stage = name
    assert game.free(), "player should have control right after the load"
    game.walk(path)  # fails unless every press moves exactly one tile
    assert game.pos()[:2] == end
    tool.open_start_menu(game)
    tool.close_start_menu(game)
    assert game.free()


@pytest.mark.skipif(not os.environ.get("BUILD_STATES_FULL"),
                    reason="full rebuild from power-on; set BUILD_STATES_FULL=1")
def test_full_rebuild_is_identical(tmp_path, tool, manifest):
    tool.run(tmp_path)
    rebuilt = json.loads((tmp_path / "manifest.json").read_text())
    assert rebuilt["presses"] == manifest["presses"] and rebuilt["frames"] == manifest["frames"]
    own = {name: e for name, e in manifest["states"].items() if "builder" not in e}
    assert rebuilt["states"].keys() == own.keys()
    for name, entry in own.items():
        for key in ("map", "pos", "party", "frame_sha256", "ram_sha256", "after_sha256"):
            assert rebuilt["states"][name][key] == entry[key], (name, key)


@pytest.mark.skipif(not os.environ.get("BUILD_STATES_FULL"),
                    reason="full rebuild from power-on; set BUILD_STATES_FULL=1")
def test_s5_rebuild_is_identical(tmp_path, manifest):
    """tools/build_state_s5.py, replaying its whole candidate chain, gives the committed S5 digests."""
    spec = importlib.util.spec_from_file_location("build_state_s5", ROOT / "tools" / "build_state_s5.py")
    s5 = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("build_state_s5", s5)
    spec.loader.exec_module(s5)
    entry = s5.run(tmp_path, rebuild_chain=True)
    committed = manifest["states"]["s5_viridian_pokedex"]
    assert entry == committed  # map, position, party, and the frame, RAM and after-load digests


def test_build_states_keeps_other_builders_entries(tmp_path, tool, manifest):
    """build_states.py's carry-over keeps entries marked with a "builder" key and their README rows."""
    (tmp_path / "manifest.json").write_text((STATES / "manifest.json").read_text())
    (tmp_path / "README.md").write_text((STATES / "README.md").read_text())
    states, rows = tool.carried_over(tmp_path)
    assert set(states) == {"s5_viridian_pokedex", NEW_GAME}
    assert len(rows) == 2 and rows[0].startswith("| `s5_viridian_pokedex` |") and rows[1].startswith(f"| `{NEW_GAME}` |")
    assert rows[0] == tool.readme_row("s5_viridian_pokedex", states["s5_viridian_pokedex"])
    assert rows[1] == tool.readme_row(NEW_GAME, states[NEW_GAME])
