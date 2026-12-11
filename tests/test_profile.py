"""The FireRed profile: identity check, name tables, map names, flags, and the table generator.

Tests marked ``rom`` compare the generated tables with the ROM itself, read through the
bridge. Everything else runs from the generated modules alone.
"""
import importlib.util
import re
from pathlib import Path

import pytest

from harness.gen3.profiles import FIRERED_US_V10 as P
from harness.gen3.profiles import (PROFILES, RomMismatchError, UnsupportedRomError, profile_for)
from harness.gen3.profiles.firered_us_v10_data import maps as map_data

ROOT = Path(__file__).resolve().parent.parent
PRET = ROOT / "vendor" / "pret" / "pokefirered"


def _load_generator():
    spec = importlib.util.spec_from_file_location("gen_tables", ROOT / "tools" / "gen_tables.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gen = _load_generator()


class FakeBridge:
    def __init__(self, code="BPRE", revision=0, sha1=None):
        self._code, self._revision = code, revision
        self._sha1 = P.rom_sha1 if sha1 is None else sha1

    def game_code(self):
        return self._code

    def rom_revision(self):
        return self._revision

    def rom_sha1(self):
        return self._sha1


# --- identity ---------------------------------------------------------------

def test_profile_identity_matches_agents_md():
    assert (P.game_code, P.revision) == ("BPRE", 0)
    assert P.rom_sha1 == "41cb23d8dccc8ebd7c649cd8fbb58eeace6e2fdc"
    assert P.core_version == "mGBA 0.10.5"
    assert (P.press_hold_frames, P.press_release_frames) == (12, 12)


def test_check_rom_accepts_the_matching_rom():
    P.check_rom(FakeBridge())
    P.check_rom(FakeBridge(sha1=P.rom_sha1.upper()))
    assert profile_for(FakeBridge()) is P


@pytest.mark.parametrize("kwargs, words", [
    ({"code": "BPGE"}, "game code 'BPGE'"),
    ({"revision": 1}, "revision 1"),
    ({"sha1": "0" * 40}, "SHA-1 " + "0" * 40),
])
def test_check_rom_refuses_a_mismatched_rom(kwargs, words):
    with pytest.raises(RomMismatchError) as err:
        P.check_rom(FakeBridge(**kwargs))
    assert words in str(err.value)
    assert P.name in str(err.value)


def test_check_rom_reports_every_mismatch():
    with pytest.raises(RomMismatchError) as err:
        P.check_rom(FakeBridge(code="AXVE", revision=2, sha1="ab" * 20))
    text = str(err.value)
    assert "AXVE" in text and "revision 2" in text and "ab" * 20 in text


def test_profile_for_refuses_an_unknown_rom_and_names_both_sides():
    with pytest.raises(UnsupportedRomError) as err:
        profile_for(FakeBridge(code="AXVE", revision=0, sha1="12" * 20))
    text = str(err.value)
    assert "AXVE" in text and "12" * 20 in text          # what was found
    assert "BPRE" in text and P.rom_sha1 in text         # what is supported
    assert PROFILES[0] is P and len(PROFILES) == 2     # LeafGreen second (WP9.1)


@pytest.mark.rom
def test_check_rom_accepts_the_real_rom(rom_path):
    from harness.emu.bridge import MgbaBridge
    bridge = MgbaBridge(rom_path)
    P.check_rom(bridge)
    assert profile_for(bridge) is P


# --- table shapes and known entries ----------------------------------------

def test_table_sizes():
    assert len(P.species_names) == 413 and sorted(P.species_names) == list(range(413))
    assert len(P.move_names) == 355 and len(P.item_names) == 375
    assert len(P.ability_names) == 78 and len(P.type_names) == 18 and len(P.nature_names) == 25
    assert len(P.maps) == 425 and len(map_data.GROUP_NAMES) == 43


def test_known_names():
    assert P.species_name(1) == "Bulbasaur" and P.species_name(4) == "Charmander"
    assert P.species_name(25) == "Pikachu" and P.species_name(151) == "Mew"
    assert P.species_rom_names[4] == "CHARMANDER"
    assert P.species_name(29) == "Nidoran♀" and P.species_name(122) == "Mr. Mime"
    assert P.species_name(412) == "Egg"
    assert P.move_name(10) == "Scratch" and P.move_name(33) == "Tackle" and P.move_name(0) == "-"
    assert P.item_name(4) == "Poké Ball" and P.item_name(13) == "Potion"
    assert P.item_name(289) == "TM01 Focus Punch" and P.item_rom_names[289] == "TM01"
    assert P.ability_name(65) == "Overgrow" and P.type_name(10) == "Fire" and P.nature_name(0) == "Hardy"
    assert P.species_name(999).startswith("unknown species")


def test_status_conditions():
    assert P.status1["STATUS1_PARALYSIS"] == 0x40
    assert P.status_conditions(0) == []
    assert P.status_conditions(0x08) == ["poison"]
    assert P.status_conditions(0x03) == ["sleep"]
    assert P.status_conditions(0x40 | 0x10) == ["burn", "paralysis"]


def test_substructure_orders_are_24_distinct_permutations():
    orders = P.substruct_orders
    assert sorted(orders) == list(range(24))
    assert len(set(orders.values())) == 24
    assert all(sorted(o) == [0, 1, 2, 3] for o in orders.values())
    assert orders[0] == (0, 1, 2, 3) and orders[23] == (3, 2, 1, 0)


# --- maps -------------------------------------------------------------------

def test_known_map_names():
    assert P.map_name(4, 1) == "Pallet Town: Player's House 2F"      # the bedroom
    assert P.map_constant(4, 1) == "MAP_PALLET_TOWN_PLAYERS_HOUSE_2F"
    assert P.map_name(4, 0) == "Pallet Town: Player's House 1F"
    assert P.map_name(4, 3) == "Pallet Town: Professor Oak's Lab"
    assert P.map_name(3, 0) == "Pallet Town" and P.map_constant(3, 0) == "MAP_PALLET_TOWN"
    assert P.map_name(3, 19) == "Route 1" and P.map_name(3, 20) == "Route 2"
    assert P.map_name(3, 1) == "Viridian City" and P.map_name(5, 3) == "Viridian City: Mart"
    assert P.map_name(1, 0) == "Viridian Forest" and P.map_name(1, 1) == "Mt. Moon: 1F"
    assert P.map_name(6, 2) == "Pewter City: Gym"
    assert P.map_name(99, 0) == "unknown map 99.0" and P.map_constant(99, 0) is None


def test_map_display_names_are_unique_and_types_known():
    names = [v[1] for v in P.maps.values()]
    assert len(set(names)) == len(names)
    assert {v[3] for v in P.maps.values()} <= set(P.map_types.values())
    assert P.map_type(3, 0) == P.map_types["MAP_TYPE_TOWN"]
    assert P.map_type(4, 1) == P.map_types["MAP_TYPE_INDOOR"]


# --- flags and vars ---------------------------------------------------------

def test_badge_and_pokedex_flags():
    assert [P.flag_id("FLAG_BADGE0%d_GET" % n) for n in range(1, 9)] == list(range(0x820, 0x828))
    assert P.flag_id("FLAG_SYS_POKEMON_GET") == 0x828
    assert P.flag_id("FLAG_SYS_POKEDEX_GET") == 0x829
    assert P.flag_id("FLAG_SYS_GAME_CLEAR") == 0x82C


def test_story_flags_and_vars_near_oaks_lab():
    assert P.flag_id("FLAG_VISITED_OAKS_LAB") == 0x2CF
    assert P.flag_id("FLAG_BEAT_RIVAL_IN_OAKS_LAB") == 0x258
    assert P.flag_id("FLAG_HIDE_OAK_IN_HIS_LAB") == 0x2B
    assert P.flag_id("FLAG_HIDE_OAK_IN_PALLET_TOWN") == 0x2C
    assert P.var_id("VAR_STARTER_MON") == 0x4031
    assert P.var_id("VAR_MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB") == 0x4055
    assert P.var_id("VAR_MAP_SCENE_VIRIDIAN_CITY_MART") == 0x4057
    assert P.var_id("VAR_MAP_SCENE_PALLET_TOWN_OAK") == 0x4050


def test_unknown_flag_and_symbol_name_what_was_asked():
    with pytest.raises(KeyError, match="FLAG_NOPE"):
        P.flag_id("FLAG_NOPE")
    with pytest.raises(KeyError, match="VAR_NOPE"):
        P.var_id("VAR_NOPE")
    with pytest.raises(KeyError, match="gNope"):
        P.symbol("gNope")
    assert P.symbol("gMain") >> 24 == 0x03


# --- the macro evaluator ----------------------------------------------------

def _evaluator(**defines):
    ev = gen.CEvaluator()
    for name, text in defines.items():
        ev.add(name, text)
    return ev


def test_evaluator_handles_header_arithmetic():
    ev = _evaluator(
        TRAINER_FLAGS_START="(FLAG_0x4FF + 1)", FLAG_0x4FF="0x4FF", MAX_TRAINERS_COUNT="768",
        TRAINER_FLAGS_END="(TRAINER_FLAGS_START + MAX_TRAINERS_COUNT - 1)",
        SYS_FLAGS="(TRAINER_FLAGS_END + 1)", FLAG_BADGE01_GET="(SYS_FLAGS + 0x20)",
        COUNT="(1 + FLAG_BADGE01_GET - SYS_FLAGS)", HIDDEN="(FLAG_X +  16)", FLAG_X="1000",
        MASK="(1 << 0 | 1 << 1 | 1 << 2)", NEG="-(2 * 3) + 10 % 4", MIX="0x10 | 0x01 & 0x03 ^ 2",
    )
    assert ev.value("TRAINER_FLAGS_END") == 0x7FF
    assert ev.value("SYS_FLAGS") == 0x800
    assert ev.value("FLAG_BADGE01_GET") == 0x820
    assert ev.value("COUNT") == 0x20 + 1
    assert ev.value("HIDDEN") == 1016
    assert ev.value("MASK") == 7
    assert ev.value("NEG") == -4
    assert ev.value("MIX") == 0x10 | ((0x01 & 0x03) ^ 2)   # C precedence: & binds tighter than ^, ^ than |


@pytest.mark.parametrize("text", [
    "UNDEFINED_NAME + 1",       # name that does not exist
    "(u8)3",                    # cast
    "1 == 1",                   # comparison
    "1 ? 2 : 3",                # conditional
    "SOME_MACRO(3)",            # function-like use
    "FLAG_A +",                 # incomplete
    "(1 + 2",                   # unbalanced
    "1 / 0",                    # division by zero
    "0x",                       # not a number
    "'a'",                      # character literal
])
def test_evaluator_fails_loudly_on_anything_it_cannot_evaluate(text):
    ev = _evaluator(FLAG_A="1")
    with pytest.raises(gen.EvalError):
        ev.evaluate(text)


def test_evaluator_rejects_function_like_and_circular_defines():
    ev = gen.CEvaluator()
    ev.function_like.add("STATUS1_SLEEP_TURN")
    with pytest.raises(gen.EvalError, match="function-like"):
        ev.value("STATUS1_SLEEP_TURN")
    ev = _evaluator(A="B + 1", B="A + 1")
    with pytest.raises(gen.EvalError, match="circular"):
        ev.value("A")


def test_defines_with_prefix_does_not_skip_a_bad_entry():
    ev = _evaluator(FLAG_OK="1", FLAG_BAD="MISSING + 1")
    with pytest.raises(gen.EvalError, match="MISSING"):
        gen.defines_with_prefix(ev, "FLAG_")


def test_header_loader_refuses_conditional_compilation(tmp_path):
    inc = tmp_path / "include" / "constants"
    inc.mkdir(parents=True)
    (inc / "x.h").write_text("#ifndef GUARD_X_H\n#define GUARD_X_H\n#ifdef ENGLISH\n#define A 1\n#endif\n#endif\n")
    with pytest.raises(gen.GenError, match="unsupported preprocessor"):
        gen.load_header(gen.Sources(str(tmp_path)), "include/constants/x.h", gen.CEvaluator())


def test_header_loader_reads_defines_and_includes(tmp_path):
    inc = tmp_path / "include" / "constants"
    inc.mkdir(parents=True)
    (inc / "base.h").write_text("#ifndef GUARD_BASE_H\n#define GUARD_BASE_H\n#define BASE 0x800 // c\n#endif\n")
    (inc / "top.h").write_text('#ifndef GUARD_TOP_H\n#define GUARD_TOP_H\n#include "constants/base.h"\n'
                               "/* block */\n#define TOP (BASE + \\\n   0x20)\n#define FN(x) (x)\n#endif\n")
    ev = gen.CEvaluator()
    gen.load_header(gen.Sources(str(tmp_path)), "include/constants/top.h", ev)
    assert ev.value("TOP") == 0x820
    with pytest.raises(gen.EvalError):
        ev.value("FN")


def test_display_case():
    assert gen.display_case("POKé BALL") == "Poké Ball"
    assert gen.display_case("DOUBLE-EDGE") == "Double-Edge"
    assert gen.display_case("TM01") == "TM01" and gen.display_case("HP UP") == "HP Up"
    assert gen.display_case("S.S. TICKET") == "S.S. Ticket"
    assert gen.display_case("PORYGON2") == "Porygon2"
    assert gen.display_case("?????") == "?????"


@pytest.mark.skipif(not PRET.is_dir(), reason="pret source tree not present")
def test_generated_files_are_up_to_date_with_the_source():
    out = ROOT / "harness" / "gen3" / "profiles" / "firered_us_v10_data"
    commit = gen.git_head(str(PRET))
    files = gen.generate(str(PRET), commit, "python3 tools/gen_tables.py --pret vendor/pret/pokefirered "
                                            "--out harness/gen3/profiles/firered_us_v10_data")
    assert set(files) == {p.name for p in out.glob("*.py")}
    for name, text in files.items():
        assert (out / name).read_text(encoding="utf-8") == text, f"{name} is stale: re-run tools/gen_tables.py"


def test_generated_headers_record_the_pret_commit():
    from harness.gen3.profiles import firered_us_v10_symbols as symbols
    out = ROOT / "harness" / "gen3" / "profiles" / "firered_us_v10_data"
    for path in out.glob("*.py"):
        assert symbols.PRET_SOURCE_COMMIT in path.read_text(encoding="utf-8")[:1500], path.name


# --- cross-checks against the ROM ------------------------------------------

def _charmap():
    path = PRET / "charmap.txt"
    if not path.is_file():
        pytest.skip("pret charmap.txt not present")
    table = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^'(.+)'\s*=\s*([0-9A-F]{2})\s*$", line.strip())
        if m and len(m.group(1).replace("\\'", "'")) == 1:
            table.setdefault(int(m.group(2), 16), m.group(1).replace("\\'", "'"))
    table[0xB4] = "'"          # charmap lists both a curly and a straight apostrophe for B4
    return table


def _decode(table, data):
    """Plain names only: stops at 0xFF. Bytes 0x55..0x59 are charmap's POKEBLOCK glyphs."""
    out = []
    i = 0
    while i < len(data) and data[i] != 0xFF:
        if data[i:i + 5] == bytes(range(0x55, 0x5A)):
            out.append("POKéBLOCK")
            i += 5
            continue
        out.append(table[data[i]])
        i += 1
    return "".join(out)


@pytest.fixture(scope="module")
def rom_bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _check_fixed_table(bridge, symbol, count, stride, name_len, expected):
    table = _charmap()
    base = P.symbol(symbol)
    wrong = []
    for i in range(count):
        got = _decode(table, bridge.read_range(base + i * stride, name_len))
        if got != expected[i]:
            wrong.append((i, got, expected[i]))
    assert not wrong, f"{symbol}: {len(wrong)} entries differ, first: {wrong[:5]}"


@pytest.mark.rom
def test_every_species_name_matches_the_rom(rom_bridge):
    rom_species = {i: n for i, n in P.species_rom_names.items() if i < 412}   # SPECIES_EGG is not in the ROM
    assert len(rom_species) == 412
    _check_fixed_table(rom_bridge, "gSpeciesNames", 412, 11, 11, rom_species)


@pytest.mark.rom
def test_every_move_name_matches_the_rom(rom_bridge):
    _check_fixed_table(rom_bridge, "gMoveNames", 355, 13, 13, P.move_rom_names)


@pytest.mark.rom
def test_every_ability_name_matches_the_rom(rom_bridge):
    _check_fixed_table(rom_bridge, "gAbilityNames", 78, 13, 13, P.ability_rom_names)


@pytest.mark.rom
def test_every_item_name_matches_the_rom(rom_bridge):
    # struct Item is 44 bytes with name[14] first (include/item.h); 375 entries = 0x4074 / 44 - 0.
    assert P.symbol_size("gItems") == 375 * 44
    _check_fixed_table(rom_bridge, "gItems", 375, 44, 14, P.item_rom_names)


@pytest.mark.rom
def test_every_type_name_matches_the_rom(rom_bridge):
    _check_fixed_table(rom_bridge, "gTypeNames", 18, 7, 7, P.type_rom_names)


@pytest.mark.rom
def test_every_nature_name_matches_the_rom(rom_bridge):
    table = _charmap()
    base = P.symbol("gNatureNamePointers")
    for i in range(25):
        pointer = rom_bridge.read32(base + 4 * i)
        assert _decode(table, rom_bridge.read_range(pointer, 12)) == P.nature_rom_names[i], i


@pytest.mark.rom
def test_region_map_section_names_match_the_rom(rom_bridge):
    table = _charmap()
    base = P.symbol("sMapNames")
    start = map_data.SECTION_KANTO_START
    assert P.symbol_size("sMapNames") == 109 * 4
    checked = 0
    for index in range(109):
        section = start + index
        if section not in P.map_sections:
            continue                                  # MAPSEC_SPECIAL_AREA: a run-time placeholder
        pointer = rom_bridge.read32(base + 4 * index)
        rom_text = _decode(table, rom_bridge.read_range(pointer, 30))
        assert rom_text.upper() == P.map_sections[section].upper(), (section, rom_text)
        checked += 1
    assert checked == 108


@pytest.mark.rom
def test_map_groups_counts_sections_and_types_match_the_rom(rom_bridge):
    base = P.symbol("gMapGroups")
    groups = len(map_data.GROUP_NAMES)
    starts = [rom_bridge.read32(base + 4 * g) for g in range(groups)]
    assert starts == sorted(starts)
    ends = starts[1:] + [base]            # the pointer table sits right after the last group
    for g in range(groups):
        expected = [k for k in P.maps if k[0] == g]
        assert (ends[g] - starts[g]) // 4 == len(expected), f"group {g} map count"
        for number in range(len(expected)):
            header = rom_bridge.read_range(rom_bridge.read32(starts[g] + 4 * number), 0x1C)
            constant, _name, section, map_type = P.maps[(g, number)]
            # struct MapHeader: regionMapSectionId at 0x14, mapType at 0x17 (include/global.fieldmap.h)
            assert (header[0x14], header[0x17]) == (section, map_type), (g, number, constant)
    # The bedroom is known (verified in the emulator) to be map 4.1.
    assert P.map_constant(4, 1) == "MAP_PALLET_TOWN_PLAYERS_HOUSE_2F"
