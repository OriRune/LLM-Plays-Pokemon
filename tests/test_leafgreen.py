"""LeafGreen US v1.0 (WP9.1): the profile, its symbol table, its states, and the harness on the real game.

Tests marked ``rom`` need the LeafGreen ROM, read in place from ``$POKEMON_ROM_LEAFGREEN`` or the
path ``configs/leafgreen_s1_scripted.toml`` names, and skip themselves when it is not there. The
others run from the generated modules and pret's sym files alone.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import tomllib
from pathlib import Path

import pytest

from harness.gen3.profiles import (FIRERED_US_V10, LEAFGREEN_US_V10, PROFILES, RomMismatchError,
                                   UnsupportedRomError, profile_for)
from harness.gen3.profiles import firered_us_v10_symbols as fr_symbols
from harness.gen3.profiles import leafgreen_us_v10_symbols as lg_symbols
from harness.gen3.profiles.leafgreen_us_v10 import SCENE_DUMP_SHA1
from harness.gen3.scenarios import scenario_table

ROOT = Path(__file__).resolve().parent.parent
SYMS = ROOT / "vendor" / "pret" / "pokefirered-symbols"
STATES = ROOT / "states" / "leafgreen"
LG = LEAFGREEN_US_V10
CLEAN_SHA1 = "574fa542ffebb14be69902d1d36f1ec0a4afd71e"


def _lg_rom() -> Path:
    env = os.environ.get("POKEMON_ROM_LEAFGREEN")
    if env:
        return Path(env)
    config = ROOT / "configs" / "leafgreen_s1_scripted.toml"
    rom = Path(tomllib.loads(config.read_text())["run"]["rom_path"])
    return rom if rom.is_absolute() else (config.parent / rom).resolve()


@pytest.fixture(scope="module")
def lg_bridge():
    if not _lg_rom().is_file():
        pytest.skip(f"LeafGreen ROM not found at {_lg_rom()} (set POKEMON_ROM_LEAFGREEN)")
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(_lg_rom())


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module          # dataclasses look their module up by name
    spec.loader.exec_module(module)
    return module


class FakeBridge:
    def __init__(self, code="BPGE", revision=0, sha1=CLEAN_SHA1):
        self._code, self._revision, self._sha1 = code, revision, sha1

    def game_code(self):
        return self._code

    def rom_revision(self):
        return self._revision

    def rom_sha1(self):
        return self._sha1


# --- identity -----------------------------------------------------------------------

def test_identity_and_both_dumps_are_accepted():
    assert (LG.game_code, LG.revision, LG.rom_sha1) == ("BPGE", 0, CLEAN_SHA1)
    assert PROFILES == (FIRERED_US_V10, LG)
    assert profile_for(FakeBridge()) is LG
    assert profile_for(FakeBridge(sha1=SCENE_DUMP_SHA1.upper())) is LG
    LG.check_rom(FakeBridge(sha1=SCENE_DUMP_SHA1))
    assert profile_for(FakeBridge(code="BPRE", sha1=FIRERED_US_V10.rom_sha1)) is FIRERED_US_V10
    assert FIRERED_US_V10.rom_sha1_variants == {} and FIRERED_US_V10.states_name == "firered"


def test_other_leafgreen_dumps_are_refused():
    with pytest.raises(UnsupportedRomError):
        profile_for(FakeBridge(sha1="0" * 40))
    with pytest.raises(UnsupportedRomError):
        profile_for(FakeBridge(revision=1))
    with pytest.raises(RomMismatchError):
        FIRERED_US_V10.check_rom(FakeBridge(sha1=SCENE_DUMP_SHA1))


# --- the symbol table ----------------------------------------------------------------

def test_same_names_and_sizes_and_ram_as_firered():
    fr, lg = fr_symbols.SYMBOLS, lg_symbols.SYMBOLS
    assert list(fr) == list(lg)
    assert all(fr[k][1] == lg[k][1] for k in fr)
    ram = [k for k in fr if fr[k][0] < 0x08000000]
    assert len(ram) > 90 and all(fr[k][0] == lg[k][0] for k in ram)
    assert sum(fr[k][0] != lg[k][0] for k in fr) > 200            # ROM addresses do move
    # aliases carried by rank: LeafGreen's Pokedude controller and TM Case idle callback
    assert lg["HandleInputChooseAction_Pokedude"][0] == 0x0815611C
    assert lg["CB2_TMCaseIdle"][0] == 0x0813183C


def test_generated_table_is_current(tmp_path):
    if not (SYMS / "pokeleafgreen.sym").is_file():
        pytest.skip("pret sym files not present")
    gen = _load("gen_symbols", ROOT / "tools" / "gen_symbols.py")
    out = tmp_path / "lg.py"
    code = gen.main(["--sym", str(SYMS / "pokeleafgreen.sym"), "--alias-sym", str(SYMS / "pokefirered.sym"),
                     "--names", str(ROOT / "tools" / "symbols_firered.txt"), "--out", str(out),
                     "--pret-commit", lg_symbols.PRET_COMMIT, "--source-commit", lg_symbols.PRET_SOURCE_COMMIT,
                     "--game-code", "BPGE", "--revision", "0", "--rom-sha1", CLEAN_SHA1,
                     "--rom-label", "Pokemon LeafGreen (US) v1.0"])
    assert code == 0
    assert out.read_text() == (ROOT / "harness/gen3/profiles/leafgreen_us_v10_symbols.py").read_text()


def test_an_alias_that_does_not_carry_over_is_refused(tmp_path):
    gen = _load("gen_symbols", ROOT / "tools" / "gen_symbols.py")
    src = {"F": [(0x08000100, 4, "l"), (0x08000200, 4, "l")], "A": [(0x080000F0, 8, "g")],
           "B": [(0x080001F0, 8, "g")]}
    dst_ok = {"F": [(0x08000110, 4, "l"), (0x08000210, 4, "l")], "A": [(0x08000100, 8, "g")],
              "B": [(0x08000200, 8, "g")]}
    req = [("F_two", "F", 0x08000200)]
    assert gen.translate_aliases(req, src, dst_ok) == ([("F_two", "F", 0x08000210)], [])
    dst_swapped = {"F": dst_ok["F"], "A": [(0x08000200, 8, "g")], "B": [(0x08000100, 8, "g")]}
    _, problems = gen.translate_aliases(req, src, dst_swapped)
    assert problems and "symbol before it" in problems[0]
    _, problems = gen.translate_aliases(req, src, {**dst_ok, "F": dst_ok["F"][:1]})
    assert problems and "occurs 2 times" in problems[0]


# --- scenarios -----------------------------------------------------------------------

def test_scenarios_come_from_the_leafgreen_folder():
    table = scenario_table("leafgreen")
    assert {"s1_leave_home", "s2_get_starter", "s3_first_battle", "s4_pokedex", "open_run"} <= set(table)
    assert "s5_first_badge" not in table and not any(n.startswith(("b", "e", "h")) for n in table if n[1].isdigit())
    assert all(Path(s.state_path).parent == STATES for s in table.values())
    assert table["s1_leave_home"].pass_milestone == "left_house"
    fr = scenario_table()
    assert Path(fr["s1_leave_home"].state_path).parent.name == "firered" and "s5_first_badge" in fr


def test_manifest_lists_every_state():
    manifest = json.loads((STATES / "manifest.json").read_text())
    assert manifest["rom_sha1"] == SCENE_DUMP_SHA1
    assert sorted(manifest["states"]) == sorted(p.stem for p in STATES.glob("*.state"))


# --- on the real game ------------------------------------------------------------------

@pytest.mark.rom
def test_the_rom_is_leafgreen_and_its_names_match(lg_bridge):
    assert profile_for(lg_bridge) is LG
    test_profile = _load("test_profile_lg", ROOT / "tests" / "test_profile.py")
    test_profile.P = LG             # the FireRed checks, pointed at LeafGreen's addresses
    for name in ("test_every_species_name_matches_the_rom", "test_every_move_name_matches_the_rom",
                 "test_every_ability_name_matches_the_rom", "test_every_item_name_matches_the_rom",
                 "test_every_type_name_matches_the_rom", "test_every_nature_name_matches_the_rom",
                 "test_region_map_section_names_match_the_rom",
                 "test_map_groups_counts_sections_and_types_match_the_rom"):
        getattr(test_profile, name)(lg_bridge)


@pytest.mark.rom
@pytest.mark.parametrize("name", sorted(p.stem for p in STATES.glob("*.state")))
def test_state_loads_and_matches_its_digests(lg_bridge, name):
    bs = _load("build_states_digests", ROOT / "tools" / "build_states.py")
    entry = json.loads((STATES / "manifest.json").read_text())["states"][name]
    lg_bridge.load_state(STATES / f"{name}.state")
    assert bs.ram_digest(lg_bridge) == entry["ram_sha256"]
    assert bs.frame_digest(lg_bridge) == entry["frame_sha256"]


@pytest.mark.rom
@pytest.mark.parametrize("name, location, mode, detail, party, text", [
    ("s1_bedroom", "Pallet Town - your house 2F", "overworld", "free", 0, None),
    ("fx_dialog_open", "Pallet Town", "other", "dialog", 0, "PALLET TOWN\nShades of your journey await!"),
    ("fx_yes_no", "Pallet Town - Professor Oak's Lab", "other", "yes_no", 0,
     "So, RED, you're claiming the\nFIRE POKéMON CHARMANDER?\n> YES\n  NO"),
    ("fx_rival_battle_menu", "Pallet Town - Professor Oak's Lab", "battle", "battle_action_menu", 1, None),
    ("s4_lab_after_rival", "Pallet Town - Professor Oak's Lab", "overworld", "free", 1, None),
    ("fx_route1_overworld", "Route 1", "overworld", "free", 1, None),
])
def test_facts_and_mode_on_the_states(lg_bridge, name, location, mode, detail, party, text):
    from harness.gen3.facts import read_facts
    lg_bridge.load_state(STATES / f"{name}.state")
    facts = read_facts(lg_bridge, LG)
    assert not facts.retry_advised
    assert facts.location == location
    assert (facts.mode_state.mode, facts.mode_state.detail) == (mode, detail)
    assert len(facts.party) == party
    if text is not None:
        assert facts.dialog_text == text
    assert f"Location: {location}" in facts.text and "Name: RED" in facts.text
    if party:
        assert re.search(r"1\. Charmander Lv [56], HP (19/19|21/21)", facts.text)


@pytest.mark.rom
def test_leave_home_through_the_adapter(lg_bridge):
    from harness.core.interfaces import Button, Press
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(lg_bridge)
    assert adapter.describe()["profile"] == LG.name
    adapter.start(adapter.scenarios()["s1_leave_home"], 0)
    for button, count in (("RIGHT", 4), ("UP", 4), ("LEFT", 1), ("DOWN", 5), ("LEFT", 5), ("DOWN", 1),
                          ("LEFT", 1), ("DOWN", 1)):
        result = adapter.act([Press(Button(button), count)])
    assert result.feedback == "Pressed DOWN: entered Pallet Town."
    assert adapter.observe().location == "Pallet Town"
    assert "left_house" in adapter.milestones()
