"""WP2.3: party and battle Pokemon decoded from RAM.

Layers:

* No ROM needed: a bridge-shaped fake serves raw structures captured from the real game
  (``tests/fixtures/party/states.json``, ``wild_sample.json``), and a small encoder written
  from pret's struct definitions (``tests/fixtures/party/codec.py``) builds synthetic Pokemon
  for all 24 substructure orders.
* ``rom`` tests: the same states loaded in the emulator, ROM table strides, the crafted
  six-Pokemon state, and dynamic battle checks (when party and battle copies change).

The expected values for the real states were read off the game's own screens (party menu
and summary pages), see the work package report.
"""
from __future__ import annotations

import importlib.util
import json
import random
import struct
import time
from pathlib import Path

import pytest

from harness.gen3 import party as P
from harness.gen3.profiles import FIRERED_US_V10 as PROFILE

FIX = Path(__file__).resolve().parent / "fixtures" / "party"
ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"


def _load_codec():
    spec = importlib.util.spec_from_file_location("party_codec", FIX / "codec.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


codec = _load_codec()
FIXTURE_STATES = json.loads((FIX / "states.json").read_text())
WILD = json.loads((FIX / "wild_sample.json").read_text())["samples"]


# ---------------------------------------------------------------------------
# A bridge-shaped fake over captured bytes
# ---------------------------------------------------------------------------

class FakeBridge:
    """Serves reads from sparse regions {address: bytes}; never steps anything."""

    def __init__(self, regions):
        self.regions = dict(regions)
        self.reads = 0

    def read_range(self, address, length):
        self.reads += 1
        for start, blob in self.regions.items():
            if start <= address and address + length <= start + len(blob):
                return blob[address - start:address - start + length]
        raise ValueError(f"fake bridge has nothing at {address:#x}+{length}")

    def read8(self, address):
        return self.read_range(address, 1)[0]

    def read16(self, address):
        return int.from_bytes(self.read_range(address, 2), "little")

    def read32(self, address):
        return int.from_bytes(self.read_range(address, 4), "little")


def fake_for(name: str) -> FakeBridge:
    st = FIXTURE_STATES["states"][name]
    sym = PROFILE.symbol
    regions = {
        sym("gPlayerPartyCount"): bytes([st["party_count"]]),
        sym("gPlayerParty"): bytes.fromhex(st["party"]),
        sym("gEnemyParty"): bytes.fromhex(st["enemy_party"]),
        sym("gBattlersCount"): bytes([st["battlers_count"]]),
        sym("gBattleTypeFlags"): struct.pack("<I", st["type_flags"]),
        sym("gBattleMons"): bytes.fromhex(st["battle_mons"]),
        P._sym(PROFILE, "gBattlerPartyIndexes"): bytes.fromhex(st["party_indexes"]),
        P._sym(PROFILE, "gBattlerPositions"): bytes.fromhex(st["positions"]),
        P._sym(PROFILE, "gAbsentBattlerFlags"): bytes([st["absent"]]),
        # Captured before WP7.36 read Encore from it; none of these battles has one.
        P._sym(PROFILE, "gDisableStructs"): bytes.fromhex(st.get("disable_structs", "00" * 0x70)),
    }
    for move, blob in FIXTURE_STATES["rom"]["moves"].items():
        regions[P._sym(PROFILE, "gBattleMoves") + int(move) * 12] = bytes.fromhex(blob)
    for species, blob in FIXTURE_STATES["rom"]["species"].items():
        regions[P._sym(PROFILE, "gSpeciesInfo") + int(species) * 28] = bytes.fromhex(blob)
    return FakeBridge(regions)


def tables_from_fixture() -> P.RomTables:
    bridge = fake_for("s3_lab_starter_chosen")
    return P.RomTables(bridge, PROFILE)


def mv(m):
    return [(x.name, x.pp, x.max_pp) for x in m.moves]


# ---------------------------------------------------------------------------
# Synthetic Pokemon: all 24 orders
# ---------------------------------------------------------------------------

INFO = {
    4: P.SpeciesInfo((10, 10), (66, 0)),      # Charmander: Blaze
    19: P.SpeciesInfo((0, 0), (50, 62)),      # two abilities, to exercise the slot bit
}
BASE_PP = {10: 35, 45: 40, 52: 25, 33: 35, 99: 20}
TABLES = P.StaticTables(BASE_PP, INFO)


def synth(personality, **over):
    args = dict(personality=personality, ot_id=0xA1B2C3D4, species=4, level=12, hp=31, max_hp=39,
                stats=(20, 18, 25, 22, 19), exp=1234, pp_bonuses=0x1B, friendship=99, item=13,
                moves=(10, 45, 52), pps=(30, 40, 12), ability_num=0)
    args.update(over)
    return codec.encode_mon(**args)


def test_orders_table_matches_pret_source():
    assert codec.ORDERS == {n: tuple(PROFILE.substruct_orders[n]) for n in range(24)}
    assert len({tuple(o) for o in codec.ORDERS.values()}) == 24


@pytest.mark.parametrize("order", range(24))
def test_synthetic_mon_decodes_for_each_substruct_order(order):
    rng = random.Random(order)
    personality = rng.randrange(0, (1 << 32) // 24) * 24 + order
    assert personality < 1 << 32 and personality % 24 == order
    for ability_num, species in ((0, 4), (1, 19)):
        raw = synth(personality, species=species, ability_num=ability_num,
                    nickname=b"\xBD\xC2\xBB\xCC\xC7\xBB\xC8\xBE\xBF\xCC")
        m = P.decode_mon(raw, 2, PROFILE, TABLES)
        assert m.state == "ok" and m.checksum_valid and m.slot == 2
        assert (m.species_id, m.species) == (species, PROFILE.species_name(species))
        assert (m.level, m.hp, m.max_hp) == (12, 31, 39)
        assert m.stats == dict(attack=20, defense=18, speed=25, sp_attack=22, sp_defense=19)
        assert m.experience == 1234 and m.friendship == 99 and m.pp_bonuses == 0x1B
        assert (m.held_item_id, m.held_item) == (13, "Potion")
        assert mv(m) == [("Scratch", 30, 56), ("Growl", 40, 56), ("Ember", 12, 30)]
        assert m.ability_slot == ability_num
        assert m.ability_id == INFO[species].abilities[ability_num]
        assert m.nature_id == personality % 25 and m.nature == PROFILE.nature_name(personality % 25)
        assert m.nickname == "CHARMANDER" and m.ot_name == "RED"
        assert (m.trainer_id, m.secret_id) == (0xC3D4, 0xA1B2)
        assert m.is_egg is False and m.read_while_decrypted is False


def test_egg_bit_and_four_moves_and_status():
    raw = synth(7, is_egg=True, moves=(10, 45, 52, 33), pps=(1, 2, 3, 4), status=0x3)
    m = P.decode_mon(raw, 0, PROFILE, TABLES)
    assert m.is_egg is True and len(m.moves) == 4
    assert m.status_names == ("sleep",) and m.sleep_turns == 3
    assert m.line() == "Egg"
    raw = synth(7, status=0x88 | 0x400)
    m = P.decode_mon(raw, 0, PROFILE, TABLES)
    assert m.status_names == ("bad poison",) and m.sleep_turns is None


def test_every_flipped_bit_in_the_secure_block_is_caught():
    raw = bytearray(synth(5))
    for bit in range(48 * 8):
        bad = bytearray(raw)
        bad[0x20 + bit // 8] ^= 1 << (bit % 8)
        m = P.decode_mon(bytes(bad), 0, PROFILE, TABLES)
        assert m.state == P.STATE_BAD_CHECKSUM and m.checksum_valid is False
        assert m.species is None and m.moves == () and m.experience is None and m.nature is None
        assert not m.usable
        assert "unreadable" in m.line() and "Charmander" not in m.line()
    assert P.decode_mon(bytes(raw), 0, PROFILE, TABLES).usable


def test_bad_checksum_keeps_only_plain_fields():
    raw = bytearray(synth(5))
    raw[0x1C] ^= 0xFF
    m = P.decode_mon(bytes(raw), 3, PROFILE, TABLES)
    assert m.state == P.STATE_BAD_CHECKSUM
    assert (m.level, m.hp, m.max_hp) == (12, 31, 39)


def test_empty_and_implausible_and_bad_egg():
    m = P.decode_mon(bytes(100), 4, PROFILE, TABLES)
    assert m.state == P.STATE_EMPTY and m.species is None and m.line() == "Slot 5: empty"
    assert P.decode_mon(synth(9, species=0), 0, PROFILE, TABLES).state == P.STATE_EMPTY
    assert P.decode_mon(synth(9, species=500), 0, PROFILE, TABLES).state == P.STATE_IMPLAUSIBLE
    assert P.decode_mon(synth(9, level=0), 0, PROFILE, TABLES).state == P.STATE_IMPLAUSIBLE
    assert P.decode_mon(synth(9, level=101), 0, PROFILE, TABLES).state == P.STATE_IMPLAUSIBLE
    m = P.decode_mon(synth(9, bad_egg_flag=True), 0, PROFILE, TABLES)
    assert m.state == P.STATE_BAD_EGG and m.species is None
    with pytest.raises(ValueError):
        P.decode_mon(bytes(99), 0, PROFILE, TABLES)


def test_block_caught_decrypted_in_ram_is_read_as_plain():
    """The game decrypts the block in place while it edits it; a frame boundary can land there
    (seen in the emulator when experience is awarded). Plain block + stored checksum = old data."""
    raw = bytearray(synth(17))
    personality, ot_id = struct.unpack_from("<II", raw, 0)
    key = personality ^ ot_id
    words = struct.unpack("<12I", bytes(raw[0x20:0x50]))
    raw[0x20:0x50] = struct.pack("<12I", *(w ^ key for w in words))
    m = P.decode_mon(bytes(raw), 0, PROFILE, TABLES)
    assert m.state == "ok" and m.read_while_decrypted is True
    assert m.species == "Charmander" and m.experience == 1234
    assert mv(m)[0] == ("Scratch", 30, 56)


def test_max_pp_formula():
    assert [P.max_pp(35, 0x03, 0), P.max_pp(40, 0x08, 1), P.max_pp(25, 0x10, 2), P.max_pp(5, 0xC0, 3)] == \
        [56, 56, 30, 8]
    assert P.max_pp(10, 0, 2) == 10


def test_unknown_move_has_no_max_pp():
    m = P.decode_mon(synth(3, moves=(10, 200), pps=(5, 6)), 0, PROFILE, TABLES)
    assert [(x.id, x.pp, x.max_pp) for x in m.moves] == [(10, 5, 56), (200, 6, None)]
    assert "Scratch 5/56" in m.line() and "/?" in m.line()


def test_to_json_is_plain_json():
    m = P.decode_mon(synth(3), 0, PROFILE, TABLES)
    data = json.loads(json.dumps(m.to_json()))
    assert data["species"] == "Charmander" and data["moves"][0]["max_pp"] == 56
    assert data["stats"]["speed"] == 25 and isinstance(data["status_names"], list)


# ---------------------------------------------------------------------------
# Captured real structures, no ROM
# ---------------------------------------------------------------------------

def test_wild_sample_covers_all_orders_and_matches_battle_copy():
    tables = tables_from_fixture()
    orders = set()
    for s in WILD:
        raw, bm = bytes.fromhex(s["party"]), bytes.fromhex(s["battler"])
        m = P.decode_mon(raw, 0, PROFILE, tables)
        b = P.decode_battler(bm, 1, 1, 0, False, PROFILE, tables)
        orders.add(m.personality % 24)
        assert m.state == "ok"
        assert (m.species_id, m.level, m.hp, m.max_hp, m.stats, m.personality, m.ot_id) == \
            (b.species_id, b.level, b.hp, b.max_hp, b.stats, b.personality, b.ot_id)
        assert mv(m) == mv(b) and m.held_item_id == b.held_item_id and m.experience == b.experience
        assert (m.ability_id, m.ability_slot, m.friendship, m.pp_bonuses, m.is_egg, m.nickname) == \
            (b.ability_id, b.ability_slot, b.friendship, b.pp_bonuses, b.is_egg, b.nickname)
        assert m.types == b.types and m.status == b.status
    assert orders == set(range(24))


EXPECT = {  # state -> (party lines); read from the game's own screens
    "s1_bedroom": [],
    "s3_lab_starter_chosen": ["Charmander Lv 5, HP 20/20, Scratch 35/35, Growl 40/40"],
    "fx_rival_battle_menu": ["Charmander Lv 5, HP 20/20, Scratch 35/35, Growl 40/40"],
    "s4_lab_after_rival": ["Charmander Lv 6, HP 22/22, Scratch 35/35, Growl 40/40"],
    "fx_wild_battle_menu": ["Charmander Lv 6, HP 22/22, Scratch 35/35, Growl 40/40"],
    "fx_battle_move_menu": ["Charmander Lv 6, HP 22/22, Scratch 35/35, Growl 40/40"],
    "fx_party_menu": ["Charmander Lv 7, HP 9/24, Scratch 28/35, Growl 40/40, Ember 25/25"],
    "fx_start_menu": ["Charmander Lv 7, HP 9/24, Scratch 28/35, Growl 40/40, Ember 25/25"],
}


@pytest.mark.parametrize("name", sorted(EXPECT))
def test_party_lines_from_captured_states(name):
    party = P.read_party(fake_for(name), PROFILE)
    assert [m.line() for m in party] == EXPECT[name]
    assert all(m.usable for m in party)


def test_charmander_summary_screen_values():
    """fx_party_menu, summary pages 1-3 of the game: every value below is on screen."""
    m = P.read_party(fake_for("fx_party_menu"), PROFILE)[0]
    assert (m.species_id, m.species, m.nickname, m.level) == (4, "Charmander", "CHARMANDER", 7)
    assert (m.hp, m.max_hp) == (9, 24)
    assert m.stats == dict(attack=12, defense=9, sp_attack=14, sp_defense=13, speed=16)
    assert m.experience == 260 and m.ability == "Blaze" and m.nature == "Hasty"
    assert (m.ot_name, m.trainer_id, m.held_item, m.types) == ("RED", 41700, None, ("Fire",))
    assert mv(m) == [("Scratch", 28, 35), ("Growl", 40, 40), ("Ember", 25, 25)]
    assert m.status_names == () and m.is_egg is False


def test_party_count_zero_gives_empty_list_and_junk_count_is_clamped():
    assert P.read_party(fake_for("s1_bedroom"), PROFILE) == []
    bridge = fake_for("fx_party_menu")
    bridge.regions[PROFILE.symbol("gPlayerPartyCount")] = bytes([200])
    party = P.read_party(bridge, PROFILE)
    assert len(party) == 6 and party[0].usable and all(m.state == "empty" for m in party[1:])


def test_experience_total():
    assert P.party_experience_total(fake_for("s1_bedroom"), PROFILE) == 0
    assert P.party_experience_total(fake_for("s3_lab_starter_chosen"), PROFILE) == 135
    assert P.party_experience_total(fake_for("s4_lab_after_rival"), PROFILE) == 205
    assert P.party_experience_total(fake_for("fx_party_menu"), PROFILE) == 260
    bridge = fake_for("fx_party_menu")  # a bad slot adds nothing
    raw = bytearray(bridge.regions[PROFILE.symbol("gPlayerParty")])
    raw[0x1C] ^= 1
    bridge.regions[PROFILE.symbol("gPlayerParty")] = bytes(raw)
    assert P.party_experience_total(bridge, PROFILE) == 0


def test_party6_state_fixture_is_decoded_as_built():
    """The crafted state; the game's screens for it were compared by eye (report)."""
    party = P.read_party(fake_for("party6"), PROFILE)
    assert [m.line() for m in party] == [
        "Charmander Lv 7, HP 9/24, poison, Scratch 28/56, Growl 40/56, Ember 25/30",
        "Rattata Lv 3, HP 15/15, sleep (3 turns left), Tackle 35/35, Tail Whip 30/30",
        "AJNME (Rattata) Lv 3, HP 15/15, burn, Tackle 35/35, Tail Whip 30/30",
        "Pidgey Lv 3, HP 16/16, paralysis, Tackle 35/35",
        "Pidgey Lv 2, HP 14/14, bad poison, Tackle 35/35",
        "Egg"]
    assert [m.nature for m in party] == ["Hasty", "Timid", "Docile", "Quiet", "Quirky", "Rash"]
    assert [m.ability for m in party] == ["Blaze", "Guts", "Guts", "Keen Eye", "Keen Eye", "Keen Eye"]
    assert [m.experience for m in party] == [260, 27, 27, 57, 9, 9]
    assert [m.personality % 24 for m in party[1:]] == [9, 17, 23, 5, 12]


def test_enemy_party_trims_trailing_empty_slots():
    enemy = P.read_enemy_party(fake_for("fx_wild_battle_menu"), PROFILE)
    assert [m.line() for m in enemy] == ["Rattata Lv 3, HP 14/14, Tackle 35/35, Tail Whip 30/30"]
    assert enemy[0].experience == 27 and enemy[0].ability == "Run Away"
    rival = P.read_enemy_party(fake_for("fx_rival_battle_menu"), PROFILE)
    assert [m.line() for m in rival] == ["Squirtle Lv 5, HP 19/19, Tackle 35/35, Tail Whip 30/30"]
    assert P.read_enemy_party(fake_for("s1_bedroom"), PROFILE) == []


def test_battlers_in_wild_battle():
    bs = P.read_battlers(fake_for("fx_wild_battle_menu"), PROFILE)
    assert bs.battler_count == 2 and not bs.is_trainer and not bs.is_double
    me, foe = bs.player[0], bs.opponents[0]
    assert (me.battler, me.position, me.side, me.party_slot) == (0, 0, "player", 0)
    assert (foe.battler, foe.position, foe.side, foe.party_slot) == (1, 1, "opponent", 0)
    assert (me.species, me.level, me.hp, me.max_hp) == ("Charmander", 6, 22, 22)
    assert (foe.species, foe.level, foe.hp, foe.max_hp, foe.hp_percent) == ("Rattata", 3, 14, 14, 100)
    assert me.types == ("Fire",) and foe.types == ("Normal",) and foe.ability == "Run Away"
    assert all(v == 0 for v in me.stat_stages.values())
    assert P.opponent_line(foe) == "Opponent: Rattata Lv 3, HP 100%"
    assert P.battler_line(me) == "Charmander Lv 6, HP 22/22, Scratch 35/35, Growl 40/40"


def test_battlers_in_trainer_battle_and_stale_data_after_it():
    bs = P.read_battlers(fake_for("fx_rival_battle_menu"), PROFILE)
    assert bs.is_trainer and bs.opponents[0].species == "Squirtle" and bs.opponents[0].level == 5
    # after the battle the structures keep the last battle's values (stat stage, HP, count)
    after = P.read_battlers(fake_for("s4_lab_after_rival"), PROFILE)
    assert after.battler_count == 2
    me, foe = after.player[0], after.opponents[0]
    assert (me.hp, me.max_hp) == (6, 22) and me.stat_stages["defense"] == -1
    assert foe.hp == 0 and foe.hp_percent == 0
    assert P.read_party(fake_for("s4_lab_after_rival"), PROFILE)[0].hp == 22  # healed party, stale battler
    assert "Defense -1" in P.battler_line(me)


def test_no_battle_ever_gives_no_battlers():
    bs = P.read_battlers(fake_for("s3_lab_starter_chosen"), PROFILE)
    assert bs.battler_count == 0 and bs.battlers == ()
    assert json.loads(json.dumps(bs.to_json()))["battlers"] == []


def test_battler_json():
    bs = P.read_battlers(fake_for("fx_wild_battle_menu"), PROFILE)
    data = json.loads(json.dumps(bs.to_json()))
    foe = data["battlers"][1]
    assert foe["species"] == "Rattata" and foe["stat_stages"]["attack"] == 0 and foe["hp_percent"] == 100


def synth_battler(**over):
    raw = bytearray(P.BATTLE_MON_SIZE)
    fields = dict(species=19, atk=10, dfn=11, spe=12, spa=13, spd=14)
    struct.pack_into("<6H", raw, P.BM_SPECIES, *fields.values())
    struct.pack_into("<4H", raw, P.BM_MOVES, 33, 39, 0, 0)
    struct.pack_into("<8b", raw, P.BM_STAT_STAGES, 6, 7, 3, 6, 12, 0, 6, 9)
    raw[P.BM_ABILITY], raw[P.BM_TYPE1], raw[P.BM_TYPE2] = 62, 0, 2
    struct.pack_into("<4B", raw, P.BM_PP, 20, 30, 0, 0)
    struct.pack_into("<H", raw, P.BM_HP, over.get("hp", 5))
    raw[P.BM_LEVEL] = 9
    struct.pack_into("<H", raw, P.BM_MAX_HP, 40)
    struct.pack_into("<I", raw, P.BM_STATUS1, over.get("status", 0))
    raw[P.BM_NICKNAME:P.BM_NICKNAME + 4] = b"\xBB\xBC\xBD\xFF"
    return bytes(raw)


def test_synthetic_battler_stages_status_and_percent():
    tables = P.StaticTables({33: 35, 39: 30}, {})
    b = P.decode_battler(synth_battler(hp=1, status=0x3), 2, 3, 1, True, PROFILE, tables)
    assert (b.side, b.absent, b.party_slot, b.position) == ("opponent", True, 1, 3)
    assert b.stat_stages == dict(hp=0, attack=1, defense=-3, speed=0, sp_attack=6, sp_defense=-6,
                                 accuracy=0, evasion=3)
    assert b.types == ("Normal", "Flying") and b.nickname == "ABC"
    assert (b.hp_percent, b.status_names, b.sleep_turns) == (3, ("sleep",), 3)
    assert P.opponent_line(b) == "Opponent: Rattata Lv 9, HP 3%, sleep (3 turns left)"
    line = P.battler_line(b)
    assert "Attack +1" in line and "Defense -3" in line and "Sp Defense -6" in line
    assert "Accuracy" not in line and "Speed" not in line


def test_hp_percent():
    assert [P.hp_percent(*a) for a in [(0, 20), (1, 200), (199, 200), (200, 200), (7, 14), (8, 14), (3, 0)]] == \
        [0, 1, 99, 100, 50, 57, 0]


def test_unknown_species_never_raises():
    tables = P.StaticTables({}, {})
    b = P.decode_battler(synth_battler(), 0, 0, 0, False, PROFILE, tables)
    assert b.moves[0].max_pp is None


def test_read_cost_without_emulator_is_small():
    bridge = fake_for("party6")
    t = time.perf_counter()
    for _ in range(200):
        P.read_party(bridge, PROFILE)
    per_call = (time.perf_counter() - t) / 200
    assert per_call < 0.01


def test_module_obeys_the_boundary():
    text = (ROOT / "harness" / "gen3" / "party.py").read_text()
    assert "mgba" not in text and "harness.emu" not in text and "harness.core" not in text


# ---------------------------------------------------------------------------
# With the emulator
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def emu(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.profiles import profile_for
    bridge = MgbaBridge(rom_path)
    return bridge, profile_for(bridge)


@pytest.mark.rom
def test_rom_table_strides_match_symbol_sizes(emu):
    bridge, profile = emu
    sym = Path(ROOT / "vendor/pret/pokefirered-symbols/pokefirered.sym").read_text()
    names = ("gSpeciesInfo", "gBattleMoves", "gBattlerPartyIndexes", "gBattlerPositions", "gAbsentBattlerFlags")
    sizes = {}
    for line in sym.splitlines():
        parts = line.split()
        if len(parts) == 4 and parts[3] in names:
            sizes[parts[3]] = (int(parts[0], 16), int(parts[2], 16))
    for name in names:
        assert sizes[name][0] == profile.symbol(name)
    assert sizes["gSpeciesInfo"][1] == P.SPECIES_COUNT * P.SPECIES_INFO_SIZE
    assert sizes["gBattleMoves"][1] == P.MOVES_COUNT * P.BATTLE_MOVE_SIZE


@pytest.mark.rom
def test_rom_tables_known_entries(emu):
    bridge, profile = emu
    t = P.RomTables(bridge, profile)
    assert t.species_info(4) == P.SpeciesInfo((10, 10), (66, 0))      # Charmander, Fire, Blaze
    assert profile.ability_name(t.species_info(19).abilities[1]) == "Guts"
    assert [t.base_pp(m) for m in (10, 45, 52, 33, 39)] == [35, 40, 25, 35, 30]
    assert t.base_pp(0) is None and t.base_pp(P.MOVES_COUNT) is None
    assert t.species_info(0) is None and t.species_info(P.SPECIES_COUNT) is None


@pytest.mark.rom
@pytest.mark.parametrize("name", sorted(EXPECT))
def test_states_in_emulator_match_captured_and_expected(emu, name):
    bridge, profile = emu
    bridge.load_state(STATES / f"{name}.state")
    assert [m.line() for m in P.read_party(bridge, profile)] == EXPECT[name]
    fake = fake_for(name)
    assert P.read_party(bridge, profile) == P.read_party(fake, PROFILE)
    assert P.read_battlers(bridge, profile) == P.read_battlers(fake, PROFILE)
    assert P.read_enemy_party(bridge, profile) == P.read_enemy_party(fake, PROFILE)


@pytest.mark.rom
def test_party6_state_in_emulator(emu):
    bridge, profile = emu
    bridge.load_state(FIX / "party6.state")
    assert P.read_party(bridge, profile) == P.read_party(fake_for("party6"), PROFILE)
    assert P.party_experience_total(bridge, profile) == 260 + 27 + 27 + 57 + 9 + 9


@pytest.mark.rom
def test_wild_encounters_in_emulator_match_battle_screen_data(emu):
    """Fresh encounters from fx_route1_overworld: party copy, battle copy and level agree."""
    from harness.core.interfaces import Button
    bridge, profile = emu
    seen = set()
    for trial in range(6):
        bridge.load_state(STATES / "fx_route1_overworld.state")
        bridge.step(random.Random(1000 + trial).randrange(0, 3000))
        for i in range(80):
            bridge.press(Button.UP if i % 2 == 0 else Button.DOWN, 12, 12)
            if bridge.read8(profile.symbol("gMain") + 0x439) & 2:
                break
        else:
            pytest.skip("no encounter")
        for _ in range(900):
            bridge.step(1)
            bs = P.read_battlers(bridge, profile)
            if len(bs.battlers) == 2 and bs.opponents[0].personality == \
                    struct.unpack("<I", bridge.read_range(profile.symbol("gEnemyParty"), 4))[0]:
                break
        foe = bs.opponents[0]
        enemy = P.read_enemy_party(bridge, profile)[0]
        assert enemy.usable and enemy.species_id == foe.species_id and enemy.level == foe.level
        assert enemy.hp == foe.hp and mv(enemy) == mv(foe)
        seen.add(enemy.personality % 24)
    assert len(seen) >= 3


def _battle_snapshot(bridge, profile, tables):
    pm = P.read_party(bridge, profile, tables=tables)[0]
    bs = P.read_battlers(bridge, profile, tables=tables)
    ep = P.read_enemy_party(bridge, profile, tables=tables)[0]
    me, foe = bs.player[0], bs.opponents[0]
    return dict(party_pp=tuple(m.pp for m in pm.moves), battle_pp=tuple(m.pp for m in me.moves),
                party_hp=pm.hp, battle_hp=me.hp, foe_hp=foe.hp, foe_party_hp=ep.hp,
                foe_stage=foe.stat_stages["defense"], my_stage=me.stat_stages["defense"],
                party_exp=pm.experience, battle_exp=me.experience)


@pytest.mark.rom
def test_battle_dynamics_party_and_battle_copies(emu):
    """Use SCRATCH from the move menu and watch frame by frame: PP and HP change in the
    battle structure and the party copy in the same frame; stat stages exist only in the battle
    structure; experience goes to the party copy only."""
    from harness.core.interfaces import Button
    bridge, profile = emu
    tables = P.RomTables(bridge, profile)
    bridge.load_state(STATES / "fx_battle_move_menu.state")
    prev = _battle_snapshot(bridge, profile, tables)
    assert prev["party_pp"] == prev["battle_pp"] == (35, 40)
    changes = []
    for frame in range(700):
        bridge.set_keys([Button.A] if frame < 12 else [])
        bridge.step(1)
        snap = _battle_snapshot(bridge, profile, tables)
        for key in snap:
            if snap[key] != prev[key]:
                changes.append((frame, key, prev[key], snap[key]))
        prev = snap
    by_key = {k: (f, a, b) for f, k, a, b in changes}
    assert by_key["battle_pp"][1:] == ((35, 40), (34, 40)) and by_key["party_pp"][0] == by_key["battle_pp"][0]
    assert by_key["foe_hp"][1:] == (14, 8) and by_key["foe_party_hp"][0] == by_key["foe_hp"][0]
    assert by_key["my_stage"][2] == -1  # Rattata's TAIL WHIP lowers our DEFENSE
    assert "party_hp" not in by_key and "party_exp" not in by_key


@pytest.mark.rom
def test_read_costs(emu):
    bridge, profile = emu
    bridge.load_state(STATES / "fx_party_menu.state")
    for fn in (lambda: P.read_party(bridge, profile), lambda: P.read_battlers(bridge, profile),
               lambda: P.party_experience_total(bridge, profile)):
        t = time.perf_counter()
        for _ in range(300):
            fn()
        per_call_ms = (time.perf_counter() - t) / 300 * 1000
        print(f"read cost {per_call_ms:.3f} ms")
        assert per_call_ms < 5
