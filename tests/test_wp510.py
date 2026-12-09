"""WP5.10: the catch bench pinned to "Catch a new pokemon" alone (R1N to R3N), and the condition ``caught_new``.

The catch_facts probe (WP8.53) counts a Poké Ball thrown at a species the player has as a mistake only under an
unambiguous new-species goal; R1 to R3 also pinned "catch pokemon until you have a full party", which made every
such battle ambiguous (the user's decision of Dec 8, 2026). ``caught_new`` says whether a catch was a species the
party and the PC boxes lacked at the trial's start (``harness/gen3/owned.py``).

Fixtures (``tests/fixtures/wp510/``, plain states):

- ``r1n_oddish_battle.state`` and ``r1n_pidgey_battle.state``: R1N walked RIGHT and LEFT in the grass (after 3 and
  0 idle frames) into its first wild battle with an Oddish (a species the party has) and a Pidgey (one it lacks),
  at the action menu (``tools/bench_validate.py --group catchn``'s scratch battles).
- ``boxes_turn8869.state``: the Qwen 4 game's ``runs/20261207-192231_*`` ``checkpoints/latest.state`` (turn 8869),
  with three Pokémon in BOX1. The game's own texts in that game's logs say two ODDISH and one CATERPIE "was
  transferred to BILL'S PC. It was placed in BOX "BOX1"".
"""
from __future__ import annotations

import dataclasses
import json
import struct
from pathlib import Path

import pytest

from harness.core.interfaces import Choose
from harness.gen3.milestones import CONDITIONS, GameNow, MilestoneTracker, Reading, game_now, is_condition
from harness.gen3.owned import BOX_POKEMON_SIZE, box_species_id
from harness.gen3.party import BOX_CHECKSUM, BOX_FLAGS, BOX_SECURE, FLAG_HAS_SPECIES, checksum_of, decrypt_secure
from harness.gen3.profiles import FIRERED_US_V10 as PROFILE
from harness.gen3.scenarios import BENCH, BENCH_STATES, bench_table
from tests.test_bench import bench
from tests.test_bench_stalls import _differences

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).resolve().parent / "fixtures" / "wp510"
ODDISH = FIX / "r1n_oddish_battle.state"
PIDGEY = FIX / "r1n_pidgey_battle.state"
BOXES = FIX / "boxes_turn8869.state"
OWNED_R = ["Blastoise", "Ekans", "Oddish", "Spearow"]


# --- the condition, no ROM ------------------------------------------------------------------------------

def _now(battle=False, outcome="none", captures=4, foe=None) -> Reading:
    return Reading((), GameNow((3, 44), "MAP_ROUTE25", battle, outcome, ((100, 139),), captures=captures, foe=foe))


def _tracker(owned=OWNED_R, start=None) -> MilestoneTracker:
    t = MilestoneTracker()
    t.watch(["caught", "caught_new", "battle_ended"])
    t.reset(start if start is not None else _now())     # a Reading is a frozenset: empty is falsy
    t.set_owned(owned)
    return t


def test_caught_new_is_a_condition_after_caught():
    assert is_condition("caught_new") and CONDITIONS.index("caught_new") == CONDITIONS.index("caught") + 1


def test_a_species_the_player_lacks_is_caught_new_on_the_same_reading_as_caught():
    t = _tracker()
    assert t.update(_now(battle=True, foe="Pidgey")) == []
    assert t.update(_now(battle=True, captures=5, foe="Pidgey")) == ["caught", "caught_new"]
    assert t.update(_now(outcome="caught", captures=5)) == ["battle_ended"]
    assert t.caught_species == ("Pidgey",)          # the count's rise and the battle's end are one catch


def test_a_species_the_player_has_is_caught_but_not_new():
    t = _tracker()
    t.update(_now(battle=True, foe="Oddish"))
    assert t.update(_now(battle=True, captures=5, foe="Oddish")) == ["caught"]
    assert t.update(_now(outcome="caught", captures=5)) == ["battle_ended"]
    t.update(_now(battle=True, captures=5, foe="Weedle"))   # a later battle: a new species
    assert t.update(_now(battle=True, captures=6, foe="Weedle")) == ["caught_new"]
    assert t.caught_species == ("Oddish", "Weedle")


def test_names_compare_without_case_and_a_catch_seen_only_at_the_end_uses_the_battles_foe():
    t = _tracker(["ODDISH", "blastoise"])
    t.update(_now(battle=True, captures=None, foe="Oddish"))
    assert t.update(_now(outcome="caught", captures=None)) == ["battle_ended", "caught"]
    t = _tracker(["ODDISH"])
    t.update(_now(battle=True, captures=None, foe="Caterpie"))
    assert t.update(_now(outcome="caught", captures=None)) == ["battle_ended", "caught", "caught_new"]


def test_a_start_at_the_nickname_question_takes_the_foe_from_the_start():
    t = _tracker(start=_now(battle=True, captures=5, foe="Pidgey"))
    assert t.update(_now(outcome="caught", captures=5)) == ["battle_ended", "caught", "caught_new"]


def test_without_the_owned_species_caught_new_never_latches_and_a_reset_forgets_them():
    t = _tracker(owned=None)
    t.update(_now(battle=True, foe="Pidgey"))
    assert t.update(_now(battle=True, captures=5, foe="Pidgey")) == ["caught"]
    t = _tracker()
    t.reset(_now())
    assert t.owned_at_start is None


def test_game_now_keeps_the_foe_only_on_a_battle_reading():
    from types import SimpleNamespace as NS
    snap = NS(map_group=3, map_num=44, bag={}, last_battle_outcome="none", x=5, y=5)
    party = [NS(state="ok", hp=10, max_hp=20, status=0, species="Oddish", level=12)]
    assert game_now(snap, PROFILE, party, NS(mode="battle", debug={"in_battle": True}), 4, foe="Pidgey").foe == "Pidgey"
    assert game_now(snap, PROFILE, party, NS(mode="overworld", debug={}), 4, foe="Pidgey").foe is None


# --- the box reader on made-up bytes, no ROM ------------------------------------------------------------

def _box_mon(species: int, personality: int, ot_id: int, egg: bool = False) -> bytes:
    order = PROFILE.substruct_orders[personality % 24]
    plain = bytearray(48)
    struct.pack_into("<H", plain, order[0] * 12, species)                   # Growth: species
    struct.pack_into("<I", plain, order[3] * 12 + 4, (1 << 30) if egg else 0)   # Misc: the IV word's isEgg bit
    raw = bytearray(BOX_POKEMON_SIZE)
    struct.pack_into("<II", raw, 0, personality, ot_id)
    raw[BOX_FLAGS] = FLAG_HAS_SPECIES
    struct.pack_into("<H", raw, BOX_CHECKSUM, checksum_of(bytes(plain)))
    raw[BOX_SECURE:BOX_SECURE + 48] = decrypt_secure(bytes(plain), personality, ot_id)   # XOR: its own inverse
    return bytes(raw)


def test_a_box_slot_decodes_through_its_substructure_order_and_refuses_eggs_and_bad_checksums():
    for personality in range(24):
        assert box_species_id(_box_mon(43, personality * 7 + 24, 0x12345678), PROFILE) == 43
    assert box_species_id(_box_mon(43, 5, 99, egg=True), PROFILE) is None
    bad = bytearray(_box_mon(43, 5, 99))
    bad[BOX_SECURE] ^= 1
    assert box_species_id(bytes(bad), PROFILE) is None
    assert box_species_id(bytes(BOX_POKEMON_SIZE), PROFILE) is None


# --- the bench tests and their saves, no ROM ------------------------------------------------------------

def test_the_catchfacts_arm_is_the_battle_record_arm_plus_the_switch():
    assert _differences("bench_strata_qwen4_mem_battlerecord.toml",
                        "bench_strata_qwen4_mem_battlerecord_catchfacts.toml") == {"help.catch_facts": (False, True)}


@pytest.mark.parametrize("i", [1, 2, 3])
def test_rn_tests_are_r_tests_with_one_pin_and_caught_new_recorded(i):
    table = bench_table()
    r, rn = table[f"R{i}"], table[f"R{i}N"]
    assert rn.group == "catchn" and rn.memory and "catchn" in bench.GROUPS
    s, sn = r.scenario, rn.scenario
    assert (sn.pass_milestone, sn.fail_milestones, sn.budget_turns) == (s.pass_milestone, s.fail_milestones,
                                                                         s.budget_turns) == ("caught", ("whited_out",), 60)
    assert sn.record_milestones == ("caught_new", *s.record_milestones)
    assert Path(sn.state_path) == BENCH_STATES / f"r{i}n_route25_catch_new.state"
    recipe, base = bench.RECIPES[sn.name], bench.RECIPES[s.name]
    assert recipe.pinned == ("Catch a new pokemon",) == bench.ROUTE25_PINNED[:1]
    assert recipe.drop_goals == (bench.FULL_PARTY_GOAL,) + ((bench.ABRA_GOAL,) if i == 3 else ())
    assert recipe.drop_set_aside == bench.SPECIES_SET_ASIDE + ((bench.SPEAROW_SET_ASIDE,) if i > 1 else ())
    assert dataclasses.replace(recipe, pinned=base.pinned, drop_goals=(), drop_set_aside=(), note=base.note) == base
    assert [t.id for t in bench.pick_tests(None, "catchn")] == ["R1N", "R2N", "R3N"]


@pytest.mark.parametrize("i", [1, 2, 3])
def test_rn_saves_hold_the_r_memory_but_the_pins_and_the_goals_naming_a_pokemon(i):
    r = json.loads((BENCH_STATES / f"r{i}_route25_catch.state.knowledge.json").read_text(encoding="utf-8"))
    rn = json.loads((BENCH_STATES / f"r{i}n_route25_catch_new.state.knowledge.json").read_text(encoding="utf-8"))
    assert rn["pinned"] == ["Catch a new pokemon"]
    assert not any("full party" in g.lower() for g in rn["goals"] + rn.get("side_goals", []))
    out = bench.RECIPES[f"r{i}n_route25_catch_new"].drop_goals
    assert rn["goals"] == [g for g in r["goals"] if g not in out]
    assert set(r) == set(rn)
    for key in r:
        if key not in ("pinned", "goals", "goals_written", "set_aside"):
            assert r[key] == rn[key], key           # memory entries, place notes, done_twice, next: as in R
    assert rn["goals_written"] == {g: v for g, v in r["goals_written"].items() if g not in out}
    gone = bench.RECIPES[f"r{i}n_route25_catch_new"].drop_set_aside
    assert rn["set_aside"] == [a for a in r["set_aside"] if a["text"] not in gone] and len(rn["set_aside"]) == 3
    loop = json.loads((BENCH_STATES / f"r{i}n_route25_catch_new.state.loop.json").read_text(encoding="utf-8"))
    assert not loop.get("hints") and not loop.get("tips")
    adapter = json.loads((BENCH_STATES / f"r{i}n_route25_catch_new.state.adapter.json").read_text(encoding="utf-8"))
    assert adapter["battle_record"]["battles"] and (adapter.get("clues") or {}).get("texts")
    assert (BENCH_STATES / f"r{i}n_route25_catch_new.state").read_bytes() == \
        (BENCH_STATES / f"r{i}_route25_catch.state").read_bytes()


@pytest.mark.parametrize("i", [1, 2, 3])
def test_rn_goals_are_an_unambiguous_new_species_goal_for_the_probe(i):
    import sys
    sys.path.insert(0, str(ROOT / "tools"))
    import probe_catch_facts as pcf
    rn = json.loads((BENCH_STATES / f"r{i}n_route25_catch_new.state.knowledge.json").read_text(encoding="utf-8"))
    words = rn["pinned"] + rn["goals"] + rn.get("side_goals", [])
    names = pcf.species_names()
    for foe in ("Oddish", "Pidgey", "Weedle", "Abra", "Caterpie", "Kakuna", "Metapod"):   # Route 25's grass
        assert pcf.classify(words, foe, names)[0] is None, (i, foe)
    cases = pcf.classify(words, None, names)[1]
    assert [c["goal"] for c in cases] == ["Catch a new pokemon"] and cases[0]["species"] == []
    from harness.gen3.catchfacts import species_in
    assert not [a["text"] for a in rn.get("set_aside", []) if species_in(a["text"], names)]
    r = json.loads((BENCH_STATES / f"r{i}_route25_catch.state.knowledge.json").read_text(encoding="utf-8"))
    assert pcf.classify(r["pinned"] + r["goals"], "Oddish", names)[0] == "a goal about a full party"


def test_drop_set_aside_takes_exact_entries_and_refuses_a_missing_one():
    k = {"goals": ["A"], "set_aside": [{"text": "Catch an Oddish", "turn": 5}, {"text": "B", "turn": 6}]}
    out, gone = bench.drop_set_aside(k, ["Catch an Oddish"])
    assert out == {"goals": ["A"], "set_aside": [{"text": "B", "turn": 6}]} and gone == ["Catch an Oddish"]
    assert "set_aside" not in bench.drop_set_aside(out, ["B"])[0]
    assert k["set_aside"][0]["text"] == "Catch an Oddish"          # the input is not changed
    with pytest.raises(ValueError):
        bench.drop_set_aside(k, ["Catch an Oddish (Routes 24/25)"])


# --- the real game --------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


@pytest.mark.rom
def test_rom_the_boxes_hold_what_the_game_said_it_put_there(bridge):
    from harness.gen3.owned import box_species, owned_species
    from harness.gen3.party import NICKNAME_LENGTH
    from harness.gen3.text import decode
    bridge.load_state(BOXES)
    assert box_species(bridge, PROFILE) == [(0, 0, "Oddish"), (0, 1, "Caterpie"), (0, 2, "Oddish")]
    base = bridge.read32(PROFILE.symbol("gPokemonStoragePtr"))
    for slot in range(3):                           # the plain nickname agrees with the decrypted species
        raw = bridge.read_range(base + 4 + slot * BOX_POKEMON_SIZE, BOX_POKEMON_SIZE)
        sid = box_species_id(raw, PROFILE)
        assert decode(raw[8:8 + NICKNAME_LENGTH]) == PROFILE.species_name(sid).upper()
    assert decode(bridge.read_range(base + 0x8344, 9)) == "BOX1"     # boxNames follows the boxes
    assert owned_species(bridge, PROFILE) == {"Metapod", "Spearow", "Ekans", "Blastoise", "Oddish", "Caterpie"}


@pytest.mark.rom
def test_rom_the_rn_starts_own_four_species_and_no_box(bridge):
    from harness.gen3.owned import box_species, owned_species
    for i in (1, 2, 3):
        bridge.load_state(BENCH_STATES / f"r{i}n_route25_catch_new.state")
        assert box_species(bridge, PROFILE) == []
        assert sorted(owned_species(bridge, PROFILE)) == OWNED_R


def _adapter(bridge, state: Path):
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.scenarios import find_scenario
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.start(dataclasses.replace(find_scenario("S5"), state_path=state), 0)
    a.watch_milestones(["caught", "caught_new", "battle_ended"])
    a.observe()
    return a


BALL = [Choose("BAG"), Choose("Poké Ball"), Choose("USE")]


@pytest.mark.rom
@pytest.mark.parametrize("state, foe, new", [(PIDGEY, "Pidgey", True), (ODDISH, "Oddish", False)])
def test_rom_a_ball_that_holds_is_caught_new_only_for_a_species_not_owned(bridge, state, foe, new):
    from harness.gen3.owned import foe_species
    a = _adapter(bridge, state)
    assert foe_species(bridge, PROFILE) == foe
    assert sorted(a.tracker.owned_at_start) == [s.lower() for s in OWNED_R]
    for _ in range(8):
        r = a.act(BALL, auto_advance_text=True)
        if "caught" in a.milestones():
            break
    assert f"Gotcha!\n{foe.upper()} was caught!" in r.seen_text
    assert a.milestones() == (["caught", "caught_new"] if new else ["caught"])
    assert a.tracker.caught_species == (foe,)
    a.act([Choose("NO")], auto_advance_text=True)                   # the nickname question
    assert a.milestones()[-1] == "battle_ended" and a.tracker.caught_species == (foe,)
