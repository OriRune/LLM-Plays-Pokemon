"""What is at a goal's coordinates now (WP7.26): ``Gen3Adapter.spot_of`` and ``spots.py``.

Qwen3.5 9B (``runs/20261130-132436_qwen35-9b-*``) wrote "Talk to the spiky-haired boy at (10,5)" in
Oak's lab, kept it 140 turns, and after leaving pressed A at (10,5) in Pallet Town for 50 turns; the
goal's place tag was shown and ignored. The sentence under each goal says what its coordinates hold
in the place the player is in now.

The unit tests build the memory by hand. The ``rom`` tests load six checkpoints copied to
``tests/fixtures/spots/`` (README there): the Qwen3.5 run in the lab with the boy there (turn 50),
after he left (turn 100) and in Pallet Town (turn 200); the Ornith run in a battle (turn 100) and in
Viridian City (turn 400 of its resume); the Qwen3.6 run in the lab (turn 200). Every sentence here
was checked against the text map of the observation and, for the lab at turns 50 and 100, Pallet
Town at turn 200, Viridian City and the Qwen3.6 lab, against the frame.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.gen3.explore import Explorer, PeopleReading, coords_in
from harness.gen3.spots import Spotter, spot_text
from harness.gen3.tilemap import Thing, TileMap

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "spots"


# --- the parser ------------------------------------------------------------------------------

@pytest.mark.parametrize("text, want", [
    ("Talk to the boy at (10,5)", [(10, 5)]),
    ("Talk to the boy at (10, 5)", [(10, 5)]),
    ("walk_to [10,5]", [(10, 5)]),
    ("walk to [ 10 , 5 ]", [(10, 5)]),
    ("the sign at x=10 y=5", [(10, 5)]),
    ("the sign at x=10, y=5", [(10, 5)]),
    ("the sign at X: 10 y:5", [(10, 5)]),
    ("stand on 10,5 and press UP", [(10, 5)]),
    ("the sign at (7,1) then the door at (25,11), then (7,1) again", [(7, 1), (25, 11)]),
    ("turn 3, 4 times", []),
    ("Try the way north at x=12..13 - 8 steps from here", []),
    ("1.5,2 and max=3 y=4", []),
    ("Explore the town", []),
])
def test_coordinates_are_read_as_models_write_them(text, want):
    assert coords_in(text) == want


# --- a memory made by hand -------------------------------------------------------------------

def town_and_room() -> tuple[Explorer, TileMap]:
    """A room (5x4) the player saw a boy in, then a town (20x20) the player stands in at (10,10)."""
    ex = Explorer()
    room = TileMap(map_id=(4, 3), left=0, top=0, rows=("#####", "#.P.#", "#.@.#", "#####"), player=(2, 2),
                   facing="up", under=".", things=(Thing(2, 1, "spiky-haired boy", "person", 8),))
    ex.update("4.3", "Town - Lab", 2, 2, room, (5, 4), None,
              PeopleReading("4.3", frozenset({8}), frozenset(), None))
    rows = []
    for y in range(5, 16):
        rows.append("".join("@" if (x, y) == (10, 10) else "P" if (x, y) == (12, 9) else "#" if y == 6 else
                            "S" if (x, y) == (8, 7) else "D" if (x, y) == (9, 7) else "." for x in range(3, 18)))
    town = TileMap(map_id=(3, 0), left=3, top=5, rows=tuple(rows), player=(10, 10), facing="up", under=".",
                   things=(Thing(12, 9, "fat man", "person", 1),), signs={(8, 7): (frozenset({"below"}), frozenset())})
    ex.update("3.0", "Town", 10, 10, town, (20, 20), None, PeopleReading("3.0", frozenset({1}), frozenset(), None))
    return ex, town


def test_a_tile_on_screen_off_screen_and_outside_the_place():
    ex, town = town_and_room()
    s = Spotter(ex, "3.0", town)
    assert s.text("Talk to the fat man at (12,9)") == "Here in Town, (12,9) is the fat man, not talked to yet."
    assert s.text("Talk to the fat man at (12,10)") == \
        "Here in Town, (12,10) is open ground with nobody on it; the fat man is at (12,9)."
    assert s.text("Walk to (12,10)") == "Here in Town, (12,10) is open ground."
    assert s.text("Read the sign at (8,7)") == "Here in Town, (8,7) is a sign, not read yet."
    assert s.text("Enter the door at (9,7)") == "Here in Town, (9,7) is a door, not entered yet."
    assert s.text("(10,10)") == "Here in Town, (10,10) is where you are standing."
    assert s.text("Go to (10,2)") == "Here in Town, (10,2) is off screen and has not been on screen yet."
    assert s.text("Go to (25,3)") == "(25,3) is not in this place, which goes from (0,0) to (19,19)."
    # the room's boy was last seen at (2,1): said for a plain tile here, not for the fat man's
    assert s.text("Talk to the spiky-haired boy at (2,1)") == \
        "Here in Town, (2,1) is off screen and has not been on screen yet. In Lab, (2,1) is where you last saw the spiky-haired boy."
    assert s.text("Explore the town") is None


def test_two_coordinates_at_most_and_the_place_said_once():
    ex, town = town_and_room()
    s = Spotter(ex, "3.0", town)
    assert s.text("Read the sign at (8,7), then enter (9,7) and (12,10)") == \
        "Here in Town, (8,7) is a sign, not read yet. (9,7) is a door, not entered yet."
    assert s.text("From (30,30) go to (12,10)") == \
        "(30,30) is not in this place, which goes from (0,0) to (19,19). Here in Town, (12,10) is open ground."


def test_place_names_name_nobody_and_someone_who_left_is_said():
    ex, _ = town_and_room()
    room = TileMap(map_id=(4, 3), left=0, top=0, rows=("#####", "#...#", "#.@.#", "#####"), player=(2, 2),
                   facing="up", under=".")
    ex.update("4.3", "Town - Lab", 2, 2, room, (5, 4), None, PeopleReading("4.3", frozenset({8}), frozenset({8}), None))
    s = Spotter(ex, "4.3", room)
    assert s.text("Talk to the spiky-haired boy at (2,1) in Town - Lab") == \
        "Here in Town - Lab, (2,1) is open ground with nobody on it; the spiky-haired boy has left this place."
    assert s.text("Look at (2,1) in Lab") == \
        "Here in Town - Lab, (2,1) is open ground; the spiky-haired boy you saw there has left."
    # "Professor Oak's Lab" names a place, not a professor: no "nobody" for a goal with no one in it
    lab = TileMap(map_id=(4, 4), left=0, top=0, rows=room.rows, player=(2, 2), facing="up", under=".")
    ex.update("4.4", "Town - Professor Oak's Lab", 2, 2, lab, (5, 4), None)
    assert Spotter(ex, "4.4", lab).text("Walk to (1,1) in Professor Oak's Lab") == \
        "Here in Professor Oak's Lab, (1,1) is open ground."
    assert Spotter(ex, "4.4", lab).text("Talk to the professor at (1,1)") == \
        "Here in Professor Oak's Lab, (1,1) is open ground with nobody on it."
    assert spot_text("Go to (2,1)", None) is None


# --- the real game ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, name: str):
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(bridge)
    adapter.load_checkpoint(FIXTURES / f"{name}.state")
    adapter.observe()
    return adapter


LAB = "Here in Professor Oak's Lab, "


@pytest.mark.rom
def test_rom_the_boy_at_10_5_in_the_lab_then_gone_then_from_pallet_town(bridge):
    a = _adapter(bridge, "qwen35_turn50")          # the lab, the rival standing at (10,5)
    assert a.spot_of("Talk to the spiky-haired boy at (10,5)") == LAB + "(10,5) is the spiky-haired boy, not talked to yet."
    assert a.spot_of("Check the sign at (11,1) by pressing L or R") == \
        LAB + "(11,1) is blocked; it can be looked at with A (? on the map)."    # a bookshelf, not the house's notice
    assert a.spot_of("Read the sign at (7,1)") == LAB + "(7,1) is a sign, not read yet."
    assert a.spot_of("Go to [16,13]") == \
        "(16,13) is not in this place, which goes from (0,0) to (12,13). In Pallet Town, (16,13) is a door."
    assert a.spot_of("Explore the lab") is None

    a = _adapter(bridge, "qwen35_turn100")         # after the battle: he talked 7 times and left
    assert a.spot_of("Talk to the spiky-haired boy at (10,5) in Professor Oak's Lab") == \
        LAB + "(10,5) is open ground with nobody on it; the spiky-haired boy has left this place."
    assert a.spot_of("Walk to the exit mat at (6,12)") == LAB + "(6,12) is off screen; it is an exit mat, not used yet."
    assert a.spot_of("Talk to the scientist at (11,9)") == \
        LAB + "(11,9) is open ground with nobody on it; the scientist is at (11,10)."

    a = _adapter(bridge, "qwen35_turn200")         # Pallet Town, where it pressed A at (10,5) for 50 turns
    assert a.spot_of("Talk to the spiky-haired boy at (10,5) - he still has something to say") == \
        "Here in Pallet Town, (10,5) is open ground with nobody on it."
    assert a.spot_of("Read the sign at (7,1) - I've been near it but not read it") == \
        "Here in Pallet Town, (7,1) is blocked (# on the map). In Professor Oak's Lab, (7,1) is a sign."
    assert a.spot_of("Read the sign at (13,7)") == "Here in Pallet Town, (13,7) is a sign that says \"BLUE's house\"."
    assert a.spot_of("Check the door at (15,7) - 7 steps from here") == "Here in Pallet Town, (15,7) is a door, not entered yet."
    assert a.spot_of("Talk to the fat man at (14,17) - never spoken to him") == \
        "Here in Pallet Town, (14,17) is off screen; you last saw the fat man there."
    assert a.spot_of("Talk to the woman at (3,8) - never spoken to her") == \
        "Here in Pallet Town, (3,8) is off screen now; you last saw the woman at (3,9)."
    assert a.spot_of("Go to (30,5)") == "(30,5) is not in this place, which goes from (0,0) to (23,19)."
    assert a.spot_of("Try the way north at x=12..13 - 8 steps from here") is None


@pytest.mark.rom
def test_rom_viridian_city_signs_doors_people_and_another_place(bridge):
    a = _adapter(bridge, "ornith_turn400")
    assert a.spot_of("Read the sign at (20,16) then the door at (25,11)") == \
        'Here in Viridian City, (20,16) is a sign that says "VIRIDIAN CITY The Eternally...". (25,11) is a door to House, used 38 times.'
    assert a.spot_of("Talk to the old man at (21,11) to get him to let me through") == \
        "Here in Viridian City, (21,11) is the old man lying down, talked to 7 times."
    assert a.spot_of("Talk to the woman at (20,13)") == \
        "Here in Viridian City, (20,13) is open ground with nobody on it; the woman is at (20,12)."
    assert a.spot_of("Talk to the gentleman at (12,5) in Viridian City") == \
        "Here in Viridian City, (12,5) is off screen and has not been on screen yet. " \
        "In Pokémon Center 1F, (12,5) is where you last saw the gentleman."
    a = _adapter(bridge, "qwen36_turn200")
    assert a.spot_of("Talk to the worker at (2,10)") == LAB + "(2,10) is where you are standing; the worker is at (2,9)."
    assert a.spot_of("Talk to the scientist at (3,11)") == LAB + "(3,11) is the scientist, talked to."


@pytest.mark.rom
def test_rom_nothing_in_a_battle_and_nothing_steps_the_game(bridge):
    a = _adapter(bridge, "ornith_turn100")          # the rival battle in the lab
    assert a.spot_of("Talk to the spiky-haired boy at (10,5)") is None
    a = _adapter(bridge, "qwen35_turn200")
    frame, ram = bridge.frame_count(), bridge.read_range(0x02000000, 0x40000)
    first = [a.spot_of(g) for g in ("Read the sign at (13,7)", "Talk to the fat man at (14,17)", "Go to (30,5)")]
    assert [a.spot_of(g) for g in ("Read the sign at (13,7)", "Talk to the fat man at (14,17)", "Go to (30,5)")] == first
    assert bridge.frame_count() == frame and bridge.read_range(0x02000000, 0x40000) == ram
