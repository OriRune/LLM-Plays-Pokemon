"""WP2.2: the save-block reader (harness/gen3/reader.py).

Every expectation below was checked against the game's own screens, not only derived
from the source (see the WP2.2 report for which screen showed which value):

- map, position and facing: the state screenshots (the player sprite's direction), and
  turning in each direction in the bedroom;
- name, trainer id, money, play time (h:mm), badges, Pokédex count: the trainer card;
- bag pockets and quantities: the bag; PC items: the bedroom PC's item storage;
- options: the option menu, before and after changing all six;
- Pokédex seen / owned: the Pokédex's table of contents.

Two layers of tests:

- Without the ROM: each state's RAM dump (tests/fixtures/reader/dumps/, exactly the
  bytes one snapshot reads) decodes to the expected values.
- With the ROM (marked ``rom``): the same expectations on the live states, the single
  accessors against the snapshot, and flags and vars watched changing at the moment the
  game's event happens.

Fixture states beyond states/firered/ are rebuilt by
tests/fixtures/reader/build_reader_states.py.
"""
from __future__ import annotations

import gzip
import json
import struct
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from harness.gen3.profiles import FIRERED_US_V10 as PROFILE
from harness.gen3.reader import (Reader, Snapshot, decode_items, decode_options, dex_counts)

ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "reader"
DUMPS = FIXTURES / "dumps"

POTION, ANTIDOTE, POKE_BALL, OAKS_PARCEL = 13, 14, 4, 349


@dataclass(frozen=True)
class E:
    """What the screens show for one state."""
    map: tuple[int, int]
    pos: tuple[int, int]
    facing: str
    money: int
    party: int
    dex: tuple[int, int]  # seen, owned
    bag: tuple[tuple[int, int], ...]  # (item id, quantity) across pockets, in pocket order
    story: str  # starter, rival done, parcel obtained, parcel in bag, parcel delivered, Pokédex
    lab: int  # VAR_MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB
    mart: int  # VAR_MAP_SCENE_VIRIDIAN_CITY_MART
    outcome: str  # gBattleOutcome
    play_time: tuple[int, int, int]


EXPECTED = {
    # states/firered/
    "fx_bag_menu": E((3, 19), (12, 37), "down", 3080, 1, (4, 1), (), "110000", 4, 0, "won", (0, 3, 58)),
    "fx_battle_move_menu": E((3, 19), (12, 37), "up", 3080, 1, (3, 1), (), "110000", 4, 0, "none", (0, 2, 53)),
    "fx_cutscene_escort": E((3, 0), (12, 2), "down", 3000, 0, (0, 0), (), "000000", 0, 0, "none", (0, 0, 33)),
    "fx_dialog_open": E((3, 0), (9, 10), "down", 3000, 0, (0, 0), (), "000000", 0, 0, "none", (0, 0, 19)),
    "fx_dialog_printing": E((3, 0), (9, 10), "down", 3000, 0, (0, 0), (), "000000", 0, 0, "none", (0, 0, 18)),
    "fx_door_transition": E((3, 0), (6, 7), "down", 3000, 0, (0, 0), (), "000000", 0, 0, "none", (0, 0, 15)),
    "fx_mid_step": E((3, 0), (9, 8), "right", 3000, 0, (0, 0), (), "000000", 0, 0, "none", (0, 0, 17)),
    "fx_party_menu": E((3, 19), (12, 37), "down", 3080, 1, (4, 1), (), "110000", 4, 0, "won", (0, 3, 56)),
    "fx_rival_battle_menu": E((4, 3), (7, 8), "up", 3000, 1, (2, 1), (), "100000", 3, 0, "none", (0, 1, 41)),
    "fx_route1_overworld": E((3, 19), (12, 39), "up", 3080, 1, (2, 1), (), "110000", 4, 0, "won", (0, 2, 44)),
    "fx_start_menu": E((3, 19), (12, 37), "down", 3080, 1, (4, 1), (), "110000", 4, 0, "won", (0, 3, 54)),
    "fx_wild_battle_menu": E((3, 19), (12, 37), "up", 3080, 1, (3, 1), (), "110000", 4, 0, "none", (0, 2, 53)),
    "fx_wild_battle_message": E((3, 19), (12, 37), "up", 3080, 1, (3, 1), (), "110000", 4, 0, "none", (0, 2, 50)),
    "fx_yes_no": E((4, 3), (10, 5), "up", 3000, 0, (0, 0), (), "000000", 2, 0, "none", (0, 1, 2)),
    # WP7.40: the new-game intro's first page, before any map: the save blocks are still empty
    "s0_new_game": E((0, 0), (0, 0), "unknown 0", 0, 0, (0, 0), (), "000000", 0, 0, "none", (0, 0, 0)),
    # README says "facing down"; the screenshot shows the player's back, facing the TV.
    "s1_bedroom": E((4, 1), (6, 6), "up", 3000, 0, (0, 0), (), "000000", 0, 0, "none", (0, 0, 5)),
    "s2_pallet_outdoors": E((3, 0), (6, 8), "down", 3000, 0, (0, 0), (), "000000", 0, 0, "none", (0, 0, 16)),
    "s3_lab_starter_chosen": E((4, 3), (10, 5), "up", 3000, 1, (1, 1), (), "100000", 3, 0, "none", (0, 1, 14)),
    "s4_lab_after_rival": E((4, 3), (7, 8), "down", 3080, 1, (2, 1), (), "110000", 4, 0, "won", (0, 2, 30)),
    # Viridian City a step below the Pokémon Center door, healed; screenshot: player facing down
    "s5_viridian_pokedex": E((3, 1), (26, 28), "down", 3080, 1, (4, 1), ((POTION, 1), (POKE_BALL, 5)),
                             "111011", 6, 2, "won", (0, 9, 19)),
    # tests/fixtures/reader/
    "bedroom_options_changed": E((4, 1), (6, 6), "up", 3000, 0, (0, 0), (), "000000", 0, 0, "none", (0, 0, 13)),
    "r1_potion": E((3, 19), (6, 28), "up", 3080, 1, (3, 1), ((POTION, 1),), "110000", 4, 0, "won", (0, 3, 24)),
    "viridian_mart_parcel": E((5, 3), (4, 3), "left", 3080, 1, (4, 1), ((POTION, 1), (OAKS_PARCEL, 1)),
                              "111100", 5, 1, "won", (0, 5, 55)),
    "lab_with_parcel": E((4, 3), (6, 12), "up", 3080, 1, (4, 1), ((POTION, 1), (OAKS_PARCEL, 1)),
                         "111100", 5, 1, "won", (0, 6, 45)),
    "lab_pokedex": E((4, 3), (6, 4), "down", 3080, 1, (4, 1), ((POTION, 1), (POKE_BALL, 5)),
                     "111011", 6, 2, "won", (0, 7, 39)),
    "viridian_pokedex": E((3, 1), (23, 39), "up", 3080, 1, (4, 1), ((POTION, 1), (POKE_BALL, 5)),
                          "111011", 6, 2, "won", (0, 8, 53)),
    "viridian_mart_shopping": E((5, 3), (4, 3), "left", 2380, 1, (4, 1),
                                ((POTION, 3), (ANTIDOTE, 1), (POKE_BALL, 5)), "111011", 6, 2, "won", (0, 9, 28)),
    "rival_lost": E((4, 3), (7, 8), "down", 3000, 1, (2, 1), (), "110000", 4, 0, "lost", (0, 3, 27)),
}

DEFAULT_OPTIONS = dict(text_speed="fast", battle_scene=False, battle_style="shift", sound="mono",
                       button_mode="help", frame=1)
NEW_GAME_OPTIONS = dict(text_speed="mid", battle_scene=True, battle_style="shift", sound="mono",
                        button_mode="help", frame=1)
CHANGED_OPTIONS = dict(text_speed="mid", battle_scene=True, battle_style="set", sound="stereo",
                       button_mode="lr", frame=3)


def state_path(name: str) -> Path:
    path = STATES / f"{name}.state"
    return path if path.is_file() else FIXTURES / f"{name}.state"


def check(snap: Snapshot, name: str) -> None:
    e = EXPECTED[name]
    assert (snap.map_group, snap.map_num) == e.map
    assert (snap.x, snap.y) == e.pos
    assert snap.facing == e.facing
    assert snap.money == e.money
    assert snap.party_count == e.party
    assert (snap.dex_seen, snap.dex_owned) == e.dex
    assert tuple((s.item_id, s.quantity) for pocket in snap.bag.values() for s in pocket) == e.bag
    st = snap.story
    flags = (st.starter_chosen, st.rival_battle_done, st.parcel_obtained, st.parcel_in_bag,
             st.parcel_delivered, st.has_pokedex)
    assert "".join("1" if f else "0" for f in flags) == e.story
    assert (st.lab_scene, st.mart_scene) == (e.lab, e.mart)
    assert snap.last_battle_outcome == e.outcome
    assert (snap.play_time.hours, snap.play_time.minutes, snap.play_time.seconds) == e.play_time
    # the same in every state but the intro's (WP7.40: nothing chosen yet, the game's own options)
    if name == "s0_new_game":
        assert (snap.player_name.strip(), snap.rival_name.strip(), snap.gender) == ("", "", "boy")
        assert (snap.trainer_id, snap.coins, snap.pc_items) == (0, 0, ())
    else:
        assert (snap.player_name, snap.rival_name, snap.gender) == ("RED", "BLUE", "boy")
        assert (snap.trainer_id, snap.coins) == (41700, 0)
        assert [(s.item_id, s.name, s.quantity) for s in snap.pc_items] == [(POTION, "Potion", 1)]
    assert snap.badges == (False,) * 8 and snap.badge_count == 0
    options = CHANGED_OPTIONS if name == "bedroom_options_changed" else NEW_GAME_OPTIONS if name == "s0_new_game" \
        else DEFAULT_OPTIONS
    assert snap.options.__dict__ == options
    for pocket in snap.bag.values():
        for s in pocket:
            assert s.name == PROFILE.item_name(s.item_id)
    json.loads(snap.to_json())


# --------------------------------------------------------------------------------------
# Without the ROM: RAM dumps
# --------------------------------------------------------------------------------------


class Dump:
    """Memory holding only the regions a snapshot read when the dump was made."""

    def __init__(self, path: Path):
        data = json.loads(gzip.decompress(path.read_bytes()))
        self.regions = {int(a, 16): bytes.fromhex(h) for a, h in data["regions"].items()}

    def read_range(self, address: int, length: int) -> bytes:
        for base, data in self.regions.items():
            if base <= address and address + length <= base + len(data):
                return data[address - base:address - base + length]
        raise KeyError(f"{length} bytes at {address:#x} are not in the dump")

    def read8(self, address):
        return self.read_range(address, 1)[0]

    def read16(self, address):
        return int.from_bytes(self.read_range(address, 2), "little")

    def read32(self, address):
        return int.from_bytes(self.read_range(address, 4), "little")


def test_every_state_has_expectations_and_a_dump():
    names = {p.stem for p in STATES.glob("*.state")} | {p.stem for p in FIXTURES.glob("*.state")}
    assert names == set(EXPECTED)
    assert {p.name.removesuffix(".json.gz") for p in DUMPS.glob("*.json.gz")} == set(EXPECTED)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_snapshot_from_dump(name):
    check(Reader(Dump(DUMPS / f"{name}.json.gz"), PROFILE).snapshot(), name)


def test_flag_and_var_by_name_from_dump():
    reader = Reader(Dump(DUMPS / "lab_pokedex.json.gz"), PROFILE)
    assert reader.flag("FLAG_SYS_POKEDEX_GET") and reader.flag("FLAG_SYS_POKEMON_GET")
    assert reader.flag(PROFILE.flag_id("FLAG_BEAT_RIVAL_IN_OAKS_LAB"))
    assert not reader.flag("FLAG_BADGE01_GET")
    assert reader.flag(0) is False  # flag 0 is no flag (GetFlagAddr returns NULL)
    assert reader.var("VAR_MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB") == 6
    assert reader.var("VAR_STARTER_MON") == 2  # 2 = Charmander (include/constants/vars.h)
    assert reader.var("VAR_MAP_SCENE_ROUTE22") == 1  # set at the end of the Pokédex scene


def test_progress_signature_from_dumps():
    def progress(name):
        return Reader(Dump(DUMPS / f"{name}.json.gz"), PROFILE).snapshot().progress
    # Same game progress in two states with different save-block addresses and keys.
    a, b = progress("fx_wild_battle_menu"), progress("fx_battle_move_menu")
    assert a == b
    # Walking about a town and through doors changes nothing (only step counters move).
    assert progress("fx_dialog_open") == progress("fx_dialog_printing") == progress("s2_pallet_outdoors")
    # Each story step changes something.
    steps = [progress(n) for n in ("fx_route1_overworld", "r1_potion", "viridian_mart_parcel",
                                   "lab_pokedex", "viridian_mart_shopping")]
    for before, after in zip(steps, steps[1:]):
        assert before.tokens() != after.tokens()
    assert progress("r1_potion").bag_hash != progress("fx_route1_overworld").bag_hash
    assert progress("viridian_mart_shopping").money == 2380


# --------------------------------------------------------------------------------------
# Decoders
# --------------------------------------------------------------------------------------


def test_decode_options_bit_layout():
    # SaveBlock2 +0x14: textSpeed:3, windowFrameType:5, sound:1, battleStyle:1, battleSceneOff:1
    o = decode_options(1, 0b011_00010_001)
    assert (o.text_speed, o.frame, o.sound, o.battle_style, o.battle_scene, o.button_mode) == \
        ("mid", 3, "stereo", "set", True, "lr")
    o = decode_options(0, 0b100_00000_010)
    assert (o.text_speed, o.frame, o.sound, o.battle_style, o.battle_scene, o.button_mode) == \
        ("fast", 1, "mono", "shift", False, "help")


def test_decode_items_xors_quantity_and_skips_empty_slots():
    key = 0xBEEF
    data = struct.pack("<HHHHHH", POTION, 3 ^ key, 0, 0 ^ key, POKE_BALL, 20 ^ key)
    items = decode_items(data, key, PROFILE.item_name)
    assert [(s.item_id, s.name, s.quantity) for s in items] == [(POTION, "Potion", 3), (POKE_BALL, "Poké Ball", 20)]


def test_dex_counts_apply_the_anti_cheat_copies():
    full = b"\xff" * 52
    none = bytes(52)
    one = b"\x01" + bytes(51)  # Bulbasaur, national number 1
    assert dex_counts(one, one, one, one, national=False) == (1, 1)
    assert dex_counts(one, one, none, one, national=False) == (0, 0)  # seen1 disagrees
    assert dex_counts(none, one, one, one, national=False) == (1, 0)
    assert dex_counts(full, full, full, full, national=False) == (151, 151)
    assert dex_counts(full, full, full, full, national=True) == (386, 386)


# --------------------------------------------------------------------------------------
# With the ROM
# --------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def emu(rom_path):
    from harness.emu.bridge import MgbaBridge
    bridge = MgbaBridge(rom_path)
    return bridge, Reader(bridge, PROFILE)


@pytest.mark.rom
@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_snapshot_on_state(emu, name):
    bridge, reader = emu
    bridge.load_state(state_path(name))
    snap = reader.snapshot()
    check(snap, name)
    # single accessors agree with the snapshot
    assert reader.location() == (snap.map_group, snap.map_num, snap.x, snap.y)
    assert reader.map_id() == (snap.map_group, snap.map_num) and reader.position() == (snap.x, snap.y)
    assert reader.facing() == snap.facing
    assert reader.money() == snap.money and reader.coins() == snap.coins
    assert reader.bag() == snap.bag and reader.pc_items() == snap.pc_items
    assert reader.badges() == snap.badges and reader.badge_count() == snap.badge_count
    assert (reader.player_name(), reader.rival_name(), reader.gender()) == \
        (snap.player_name, snap.rival_name, snap.gender)
    assert (reader.trainer_id(), reader.secret_id()) == (snap.trainer_id, snap.secret_id)
    assert reader.play_time() == snap.play_time and reader.options() == snap.options
    assert reader.dex_counts() == (snap.dex_seen, snap.dex_owned)
    assert reader.party_count() == snap.party_count
    assert reader.story() == snap.story and reader.progress_signature() == snap.progress
    assert reader.has_pokedex() == snap.story.has_pokedex
    assert reader.has_pokemon() == snap.story.starter_chosen
    assert reader.last_battle_outcome() == snap.last_battle_outcome
    assert reader.item_count(POTION) == sum(q for i, q in EXPECTED[name].bag if i == POTION)


@pytest.mark.rom
def test_reader_never_steps_the_emulator(emu):
    bridge, reader = emu
    bridge.load_state(STATES / "fx_mid_step.state")
    before = bridge.state_bytes()
    reader.snapshot()
    reader.flag("FLAG_DONT_SHOW_MAP_NAME_POPUP")  # a special flag, in sSpecialFlags
    reader.var("VAR_RESULT")  # a special var, through gSpecialVars
    assert bridge.frame_count() == 0 and bridge.state_bytes() == before


@pytest.mark.rom
def test_special_vars_go_through_the_rom_table(emu):
    bridge, reader = emu
    bridge.load_state(FIXTURES / "rival_lost.state")
    # CB2_EndTrainerBattle sets gSpecialVar_Result = TRUE after a lost early-rival battle.
    assert reader.var("VAR_RESULT") == bridge.read16(reader.profile.symbol("gSpecialVar_Result")) == 1


@pytest.mark.rom
def test_starter_flag_and_lab_var_change_at_the_event(emu):
    """fx_yes_no -> YES: FLAG_SYS_POKEMON_GET is set in the same frame the Pokémon joins
    the party ("RED received the CHARMANDER"); the lab var steps 2 -> 3 later, once the
    rival has taken his ("BLUE received the SQUIRTLE")."""
    from harness.core.interfaces import Button
    bridge, reader = emu
    bridge.load_state(STATES / "fx_yes_no.state")
    assert not reader.has_pokemon() and reader.party_count() == 0
    bridge.press(Button.A)  # YES
    changes = []
    seen = None
    for frame in range(1500):
        now = (reader.has_pokemon(), reader.party_count(), reader.var("VAR_MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB"))
        if now != seen:
            changes.append(now)
            seen = now
        if now[2] == 3:
            break
        if frame % 30 == 29:
            bridge.press(Button.B)  # no nickname; B also advances text
        else:
            bridge.step(1)
    assert changes == [(False, 0, 2), (True, 1, 2), (True, 1, 3)]


@pytest.mark.rom
def test_parcel_delivery_and_pokedex_in_order(emu):
    """lab_with_parcel -> talk to Oak: the parcel leaves the bag, then FLAG_SYS_POKEDEX_GET
    is set, then the 5 Poké Balls arrive, then the lab var reaches 6 and the mart var 2."""
    from harness.core.interfaces import Button
    bridge, reader = emu
    bridge.load_state(FIXTURES / "lab_with_parcel.state")
    for _ in range(8):  # (6,12) -> (6,4), just below Oak at his desk
        bridge.press(Button.UP)
        bridge.step(8)
    assert reader.location() == (4, 3, 6, 4) and reader.facing() == "up"
    changes, seen = [], None
    for frame in range(8000):
        st = reader.story()
        now = (st.parcel_in_bag, st.parcel_delivered, st.has_pokedex, reader.item_count(POKE_BALL),
               st.lab_scene, st.mart_scene)
        if now != seen:
            changes.append(now)
            seen = now
        if st.lab_scene == 6:
            break
        if frame % 20 == 0:
            bridge.press(Button.A)  # talk, then advance text
        else:
            bridge.step(1)
    assert changes == [
        (True, False, False, 0, 5, 1),
        (False, True, False, 0, 5, 1),  # removeitem ITEM_OAKS_PARCEL
        (False, True, True, 0, 5, 1),  # setflag FLAG_SYS_POKEDEX_GET
        (False, True, True, 5, 5, 1),  # giveitem ITEM_POKE_BALL, 5
        (False, True, True, 5, 6, 2),  # end of the scene
    ]


@pytest.mark.rom
def test_values_survive_a_map_change(emu):
    """Leave Oak's lab: map and position follow the warp; money, bag and story do not
    change although the save blocks move and the encryption key is renewed."""
    from harness.core.interfaces import Button
    bridge, reader = emu
    bridge.load_state(FIXTURES / "lab_pokedex.state")
    before = reader.snapshot()
    sb1, key = reader.sb1(), reader.encryption_key()
    for button in [Button.DOWN] * 8 + [Button.DOWN]:  # (6,4) -> (6,12) the mat, then out
        bridge.press(button)
    for _ in range(300):
        if reader.map_id() == (3, 0):
            break
        bridge.step(1)
    bridge.step(120)
    after = reader.snapshot()
    assert (after.map_group, after.map_num, after.x, after.y, after.facing) == (3, 0, 16, 14, "down")
    assert (after.money, after.bag, after.story, after.progress.money) == \
        (before.money, before.bag, before.story, before.progress.money)
    assert after.progress.bag_hash == before.progress.bag_hash
    assert (reader.sb1(), reader.encryption_key()) != (sb1, key)


@pytest.mark.rom
def test_snapshot_is_cheap(emu):
    bridge, reader = emu
    bridge.load_state(FIXTURES / "viridian_mart_shopping.state")
    reader.snapshot()
    n = 200
    start = time.perf_counter()
    for _ in range(n):
        reader.snapshot()
    per = (time.perf_counter() - start) / n
    assert per < 0.002, f"snapshot took {per * 1e6:.0f} us"  # measured about 55 us
