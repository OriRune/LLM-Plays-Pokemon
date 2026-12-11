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

WP7.28 adds three checkpoints of the first runs with goal notes shown (README there): the goal's place
first, what the memory holds of a person off screen or in another place, up to four coordinates with
shared clauses, and looks at a bookshelf counted (driven through ``act``).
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
    # the room's boy was last seen at (2,1), which here holds nothing: the room is the goal's place (WP7.28)
    assert s.text("Talk to the spiky-haired boy at (2,1)") == \
        "In Town - Lab, (2,1) is where you last saw the spiky-haired boy, not talked to yet. You are in Town now."
    assert s.text("Explore the town") is None


def test_four_coordinates_at_most_and_the_place_said_once():
    ex, town = town_and_room()
    s = Spotter(ex, "3.0", town)
    assert s.text("Read the sign at (8,7), then enter (9,7) and (12,10)") == \
        "Here in Town, (8,7) is a sign, not read yet; (9,7) is a door, not entered yet; (12,10) is open ground."
    assert s.text("Walk (11,10), (12,10), (13,10), (12,9) and (5,5), (6,6)") == \
        "Here in Town, (11,10), (12,10) and (13,10) are open ground; (12,9) is the fat man, not talked to yet. " \
        "2 more coordinates are not described."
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
        "Here in Town - Professor Oak's Lab, (1,1) is open ground."
    assert Spotter(ex, "4.4", lab).text("Talk to the professor at (1,1)") == \
        "Here in Town - Professor Oak's Lab, (1,1) is open ground with nobody on it."
    assert spot_text("Go to (2,1)", None) is None


# --- WP7.28: the goal's place first, what the memory holds of people, several coordinates, looks ----

def _talked(ex, key, lid, talks, quote=None):
    p = ex.maps[key].people[lid]
    p.talked, p.talks, p.quote = True, talks, quote
    return p


def test_off_screen_and_in_another_place_a_person_carries_the_conversations_the_memory_holds():
    ex, town = town_and_room()
    _talked(ex, "4.3", 8, 2, "See those ledges along the road?")
    s = Spotter(ex, "3.0", town)
    assert s.text("Talk to the spiky-haired boy at (2,1)") == \
        'In Town - Lab, (2,1) is where you last saw the spiky-haired boy, talked to twice, said "See those ledges along the road?". ' \
        "You are in Town now."
    _talked(ex, "3.0", 1, 1, "Technology is incredible!")
    far = TileMap(map_id=(3, 0), left=3, top=11, rows=tuple("." * 15 for _ in range(9)), player=(10, 16), facing="up",
                  under=".")      # the fat man's tile (12,9) is off screen now
    ex.update("3.0", "Town", 10, 16, far, (20, 20), None, PeopleReading("3.0", frozenset({1}), frozenset(), None))
    assert Spotter(ex, "3.0", far).text("Talk to the fat man at (12,9)") == \
        'Here in Town, (12,9) is off screen; you last saw the fat man there, talked to once, said "Technology is incredible!".'


def test_the_goals_place_leads_by_its_stamp_or_its_words_and_the_current_place_is_one_clause():
    ex, town = town_and_room()
    s = Spotter(ex, "3.0", town)
    # the stamp (about) says Lab, where (2,1) holds the boy; here (2,1) is off screen
    assert s.text("Find (2,1)", about="Town - Lab") == \
        "In Town - Lab, (2,1) is where you last saw the spiky-haired boy, not talked to yet. You are in Town now."
    # since WP7.71 a tile of another place is named only when its thing leads here, or the text names that place
    # (``Explorer.where_else(..., named=)``: spots passes the goal's text)
    assert s.text("Find (2,1)", about="Town") == "Here in Town, (2,1) is off screen and has not been on screen yet."
    # what is here at the coordinates is kept when it is something (the fat man), after the goal's place
    assert s.text("Talk to the boy at (2,1) and (12,9) in Town - Lab") == \
        "In Town - Lab, (2,1) is where you last saw the spiky-haired boy, not talked to yet; (12,9) is outside it. " \
        "Here in Town, (12,9) is the fat man, not talked to yet."
    # a goal that names the current place stays here, with the other place after it
    assert s.text("Talk to the boy at (2,1) in Town") == "Here in Town, (2,1) is off screen and has not been on screen yet. " \
        "In Town - Lab, (2,1) is where you last saw the spiky-haired boy."     # the goal names Town, the Lab's town
    # a place named with coordinates that hold nothing there and are in this place: this place
    assert s.text("Go to the Lab by (12,10)") == "Here in Town, (12,10) is open ground."


def test_things_of_one_kind_and_state_share_a_clause_and_looks_are_counted():
    from harness.gen3.explore import LookReads
    from harness.gen3.tilemap import ALL_SIDES
    ex = Explorer()
    rows = ("#######", "#OOO###", "#.....#", "#..@..#", "#######")
    things = tuple(Thing(x, 1, "item ball", "thing", lid) for x, lid in ((1, 1), (2, 2), (3, 3)))
    room = TileMap(map_id=(4, 3), left=0, top=0, rows=rows, player=(3, 3), facing="up", under=".", things=things,
                   looks={(5, 1): ALL_SIDES})
    ex.update("4.3", "Town - Lab", 3, 3, room, (7, 5), None,
              PeopleReading("4.3", frozenset({1, 2, 3}), frozenset(), None))
    s = Spotter(ex, "4.3", room)
    goal = "Check the item balls at (1,1), (2,1), (3,1)"
    assert s.text(goal) == "Here in Town - Lab, (1,1), (2,1) and (3,1) are item balls, not checked yet."
    _talked(ex, "4.3", 1, 2)
    _talked(ex, "4.3", 2, 2)
    assert Spotter(ex, "4.3", room).text(goal) == \
        "Here in Town - Lab, (1,1) and (2,1) are item balls, each checked twice; (3,1) is the item ball, not checked yet."
    assert Spotter(ex, "4.3", room).text("Look at (5,1)") == \
        "Here in Town - Lab, (5,1) is blocked; it can be looked at with A (? on the map)."
    ex.maps["4.3"].looks[(5, 1)] = LookReads(15, "It's crammed full of POKéMON books.")
    assert Spotter(ex, "4.3", room).text("Look at (5,1)") == \
        "Here in Town - Lab, (5,1) is blocked; it can be looked at with A (? on the map); you have looked at it 15 times, " \
        "it said \"It's crammed full of POKéMON books.\"."
    saved = ex.to_json()
    again = Explorer()
    again.merge_json(saved)
    assert again.maps["4.3"].looks == ex.maps["4.3"].looks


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


LAB = "Here in Pallet Town - Professor Oak's Lab, "     # WP7.49: full labels


@pytest.mark.rom
def test_rom_the_boy_at_10_5_in_the_lab_then_gone_then_from_pallet_town(bridge):
    a = _adapter(bridge, "qwen35_turn50")          # the lab, the rival standing at (10,5)
    assert a.spot_of("Talk to the spiky-haired boy at (10,5)") == LAB + "(10,5) is the spiky-haired boy, not talked to yet."
    assert a.spot_of("Check the sign at (11,1) by pressing L or R") == \
        LAB + "(11,1) is blocked; it can be looked at with A (? on the map)."    # a bookshelf, not the house's notice
    assert a.spot_of("Read the sign at (7,1)") == LAB + "(7,1) is a sign, not read yet."
    assert a.spot_of("Go to [16,13]") == \
        "In Pallet Town, (16,13) is a door, not entered yet. You are in Pallet Town - Professor Oak's Lab now."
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
        "In Pallet Town - Professor Oak's Lab, (7,1) is a sign that says \"The SAVE option is on the MENU....\". You are in Pallet Town now."
    assert a.spot_of("Read the sign at (13,7)") == "Here in Pallet Town, (13,7) is a sign that says \"BLUE's house\"."
    assert a.spot_of("Check the door at (15,7) - 7 steps from here") == "Here in Pallet Town, (15,7) is a door, not entered yet."
    assert a.spot_of("Talk to the fat man at (14,17) - never spoken to him") == \
        "Here in Pallet Town, (14,17) is off screen; you last saw the fat man there, not talked to yet."
    assert a.spot_of("Talk to the woman at (3,8) - never spoken to her") == \
        "Here in Pallet Town, (3,8) is off screen now; you last saw the woman at (3,9)."
    assert a.spot_of("Go to (30,5)") == "(30,5) is not in this place, which goes from (0,0) to (23,19)."
    assert a.spot_of("Try the way north at x=12..13 - 8 steps from here") is None


@pytest.mark.rom
def test_rom_viridian_city_signs_doors_people_and_another_place(bridge):
    a = _adapter(bridge, "ornith_turn400")
    assert a.spot_of("Read the sign at (20,16) then the door at (25,11)") == \
        'Here in Viridian City, (20,16) is a sign that says "VIRIDIAN CITY The Eternally..."; (25,11) is a door to Viridian City - House, used 38 times.'
    assert a.spot_of("Talk to the old man at (21,11) to get him to let me through") == \
        "Here in Viridian City, (21,11) is the old man lying down, talked to 7 times."
    assert a.spot_of("Talk to the woman at (20,13)") == \
        "Here in Viridian City, (20,13) is open ground with nobody on it; the woman is at (20,12)."
    assert a.spot_of("Talk to the gentleman at (12,5) in Viridian City") == \
        "Here in Viridian City, (12,5) is off screen and has not been on screen yet. " \
        "In Viridian City - Pokémon Center 1F, (12,5) is where you last saw the gentleman."     # named: its town
    a = _adapter(bridge, "qwen36_turn200")
    assert a.spot_of("Talk to the worker at (2,10)") == LAB + "(2,10) is where you are standing; the worker is at (2,9)."
    assert a.spot_of("Talk to the scientist at (3,11)") == LAB + "(3,11) is the scientist, talked to once."


@pytest.mark.rom
def test_rom_nothing_in_a_battle_and_nothing_steps_the_game(bridge):
    a = _adapter(bridge, "ornith_turn100")          # the rival battle in the lab
    assert a.spot_of("Talk to the spiky-haired boy at (10,5)") is None
    a = _adapter(bridge, "qwen35_turn200")
    frame, ram = bridge.frame_count(), bridge.read_range(0x02000000, 0x40000)
    first = [a.spot_of(g) for g in ("Read the sign at (13,7)", "Talk to the fat man at (14,17)", "Go to (30,5)")]
    assert [a.spot_of(g) for g in ("Read the sign at (13,7)", "Talk to the fat man at (14,17)", "Go to (30,5)")] == first
    assert bridge.frame_count() == frame and bridge.read_range(0x02000000, 0x40000) == ram


# --- WP7.28 on the Nov 30 Qwen3.6 35B and Gemma 4 26B runs ------------------------------------------

BOY = 'where you last saw the boy, talked to once, said "See those ledges along the road?"'


@pytest.mark.rom
def test_rom_the_boy_of_route_1_from_pallet_town_route_1_and_the_lab(bridge):
    """Qwen3.6 kept "Talk to the boy at (20,16) in Route 1" for 35 turns after talking to him (turns
    130 to 166). The note led with Pallet Town's open ground, or for 20 turns with "(20,16) is not in
    this place", and off screen in Route 1 said only "you last saw the boy there"."""
    from harness.core.interfaces import GoTo
    goal = "Talk to the boy at (20,16) in Route 1"
    a = _adapter(bridge, "qwen36b_turn150")             # Pallet Town at (16,14)
    assert a.spot_of(goal) == f"In Route 1, (20,16) is {BOY}. You are in Pallet Town now."
    a.act([GoTo("Route 1")])                             # to (12,39): the boy's tile is off screen
    a.observe()
    assert a.spot_of(goal) == \
        'Here in Route 1, (20,16) is off screen; you last saw the boy there, talked to once, said "See those ledges along the road?".'
    a = _adapter(bridge, "qwen36b_turn150")
    a.act([GoTo("Professor Oak's Lab")])
    a.observe()
    assert a.spot_of(goal) == f"In Route 1, (20,16) is {BOY}. You are in Pallet Town - Professor Oak's Lab now."


@pytest.mark.rom
def test_rom_three_item_balls_and_a_bookshelf_looked_at_again_and_again(bridge, tmp_path):
    """Gemma 4 26B in Oak's lab: "Check the item balls at (8,4), (9,4), (10,4)" had only the first two
    described (turns 36 to 41), and it pressed A at the bookshelf (10,8) from (10,9) 13 times in
    turns 62 to 76 with the same text and nothing counting it."""
    from harness.core.interfaces import Button, Press, WalkTo
    a = _adapter(bridge, "gemma26_turn100")              # the lab at (11,3), the balls on screen
    assert a.spot_of("Check the item balls at (8,4), (9,4), (10,4)") == \
        LAB + "(8,4) is the item ball, checked 4 times; (9,4) is the item ball, checked 3 times; " \
              "(10,4) is the item ball, checked twice."
    assert a.spot_of("Check the bookshelf at (10,8)") == LAB + "(10,8) is blocked; it can be looked at with A (? on the map)."
    a.act([WalkTo(10, 10), Press(Button.UP), Press(Button.A)], auto_advance_text=True)    # to (10,9), facing it
    for _ in range(3):
        a.act([Press(Button.A)], auto_advance_text=True)
    a.act([Press(Button.A)])                               # box by box: still one look
    a.act([Press(Button.A)])
    a.observe()
    lab = a.explorer.maps["4.3"]
    assert {t: (r.reads, r.quote) for t, r in lab.looks.items()} == {(10, 8): (5, "It's crammed full of POKéMON books.")}
    assert a.spot_of("Check the bookshelf at (10,8)") == \
        LAB + "(10,8) is blocked; it can be looked at with A (? on the map); you have looked at it 5 times, " \
              "it said \"It's crammed full of POKéMON books.\"."
    a.save_checkpoint(tmp_path / "looked.state")
    b = _adapter(bridge, "gemma26_turn100")
    b.load_checkpoint(tmp_path / "looked.state")
    assert b.explorer.maps["4.3"].looks[(10, 8)].reads == 5


@pytest.mark.rom
def test_rom_the_stairs_of_the_floor_the_goal_was_written_on(bridge):
    """Gemma 4 26B wrote "Reach the stairs at (10,2) and go down" on the 2F (its tag: "[in Pallet Town -
    your house 2F]") and kept it on the 1F, where (10,2) is the other end of the same stairs. With the
    stamp passed, the 2F's stairs come first."""
    from harness.core.interfaces import Button, Press
    goal = "Reach the stairs at (10,2) and go down"
    a = _adapter(bridge, "gemma26_left_house")           # Pallet Town at (6,8), below the house door
    assert a.spot_of(goal, "Pallet Town - your house 2F") == \
        "In Pallet Town - your house 2F, (10,2) is stairs to Pallet Town - your house 1F, used once. You are in Pallet Town now."
    a.act([Press(Button.UP)])                             # into the 1F, at (4,8)
    a.observe()
    assert a.spot_of(goal) == "Here in Pallet Town - your house 1F, (10,2) is off screen; it is stairs to Pallet Town - your house 2F, used once."
    assert a.spot_of(goal, "Pallet Town - your house 2F") == \
        ("In Pallet Town - your house 2F, (10,2) is stairs that lead here, used once. You are in Pallet Town - "
         "your house 1F now.")                                       # WP7.49: full labels
