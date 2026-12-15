"""WP7.55: the parts of a place follow the still objects standing there now.

Until WP7.55 ``parts.PartsBook`` split a map on its ground alone, so ground closed off only by an object a
script can remove (a Cut tree, the fossils, a person who never walks) was one part with what lay before it
(the class d splits of ``docs/map_parts_firered.md``). In Qwen 4 35B's game of Dec 6, 2026
(``runs/20261206-070609_*``) the player held the S.S. Ticket in Cerulean City for about 1,300 turns while
the way south (House 2's door (30,11), the hole in its back wall, the exit mat (31,8), the back yard,
Route 5) was open: the town and its back yard behind the small tree (26,32) were both "middle part", the
back yard's mat read "no way found from here", and the target line sent the player to a dead end of
Route 4 (T6223: "Nothing left here. In Route 4 (south-east part) (...): ground not walked near (80,14).").

Without the ROM: made-up maps. With the ROM (marked ``rom``): the run's turn-6200 checkpoint
(``tests/fixtures/wp755/``), the player in Cerulean City at (23,0) with the ticket.
"""
from __future__ import annotations

import re
import struct
from pathlib import Path

import pytest

from harness.gen3.explore import Exit, Explorer, MapMemory
from harness.gen3.parts import (
    OBJ_KIND_NORMAL, PartsBook, Template, _words, blocking, compute_parts,
)
from harness.gen3.places import PlaceGuide
from tests.test_pathfind import TextTerrain

FIX = Path(__file__).resolve().parent / "fixtures" / "wp755"

# Two rooms with stairs, joined by a corridor one tile wide at (6,2): a tree there closes it.
ROOMS = TextTerrain(["#############",
                     "#E....#....E#",
                     "#...........#",
                     "#.....#.....#",
                     "#############"])
TREE = (6, 2)


def _t(x, y, movement=0x08, flag=0, kind=OBJ_KIND_NORMAL, gfx=95):
    return Template(1, gfx, kind, x, y, 3, movement, flag)


# --- computing ------------------------------------------------------------------------------------

def test_a_still_object_in_a_corridor_splits_the_place():
    assert not compute_parts("9.1", ROOMS).many
    mp = compute_parts("9.1", ROOMS, fixed=frozenset({TREE}))
    assert [p.word for p in mp.parts] == ["west part", "east part"]
    assert mp.part_of((2, 2)) == 0 and mp.part_of((9, 2)) == 1 and mp.part_of(TREE) is None
    assert mp.near(TREE) is not None                   # the object's own tile: by a neighbour, as a person's


def test_which_objects_close_a_tile():
    flags = bytearray(0x120)
    flags[0x13 >> 3] |= 1 << (0x13 & 7)                # FLAG_TEMP_13 set: a tree cut on this map
    flags[0x300 >> 3] |= 1 << (0x300 & 7)              # a hide flag set: a fossil taken, a trainer gone
    templates = [_t(1, 1), _t(2, 1, movement=0x02),     # a still object; one that wanders (never closes)
                 _t(3, 1, kind=1),                       # a clone of a connected map's object
                 _t(4, 1, flag=0x13), _t(5, 1, flag=0x300), _t(6, 1, flag=0x301)]
    assert blocking(templates, bytes(flags), temp_clear=False) == {(1, 1), (6, 1)}
    # On a map the player is not on the temporary flags count as clear: the game clears them on every map
    # load, so the cut tree stands again when the player comes back.
    assert blocking(templates, bytes(flags), temp_clear=True) == {(1, 1), (4, 1), (6, 1)}


def _box(x0, x1, y0, y1):
    return frozenset((x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1))


def test_two_parts_that_would_share_a_word_are_told_apart_as_a_pair():
    town, yard = _box(10, 14, 10, 19), _box(15, 19, 10, 19)          # both in the middle third
    corners = [_box(0, 2, 0, 2), _box(27, 29, 27, 29)]
    assert _words([town, yard, *corners]) == ["west part", "east part", "north-west part", "south-east part"]
    # When the pair's words are taken, their middle tiles name them, as before.
    sides = [_box(0, 2, 14, 15), _box(27, 29, 14, 15)]
    assert _words([town, yard, *corners, *sides])[:2] == ["part around (12,14)", "part around (17,14)"]


# --- the ways follow the parts of the moment ------------------------------------------------------

class _Objects:
    """Stands for ``parts.ObjectState``: what the book's ``version`` reads."""
    version = 0

    def refresh(self):
        pass


def test_the_ways_are_built_again_when_the_objects_change():
    ex = Explorer()
    m = ex.maps["9.1"] = MapMemory("9.1", "Town", ROOMS.width, ROOMS.height)
    m.seen = {(x, y) for x in range(ROOMS.width) for y in range(ROOMS.height)}
    m.exits = {(1, 1): Exit("entrance", None, True, "Room", None, "9.2"),
               (11, 1): Exit("entrance", None, False, None, "Room", None, "9.2")}
    ex._last = ("9.1", 2, 2)
    split = compute_parts("9.1", ROOMS, fixed=frozenset({TREE}))
    whole = compute_parts("9.1", ROOMS)
    objects = _Objects()
    current = {"9.1": split}
    ex.parts = PartsBook(lambda k: current.get(k), None, objects)
    g = PlaceGuide(ex)
    assert set(g.reached_parts("9.1")["9.1"]) == {0}         # the east part: no way used reaches it
    current["9.1"] = whole                                      # the tree was cut
    objects.version = 1
    assert ex.parts.of("9.1") is None                           # one place now
    assert g.reached_parts("9.1")["9.1"] == {None: 0}


# --- the game ---------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.resume(FIX / "qwen4_cerulean_turn6200.state")
    return a


def _line(o, label):
    return re.search(rf"{label}: [^\n]*", o.facts_text).group(0)


TARGET = ("Nothing left here. In Cerulean City (east part) (2 exits away, first through the door at (30,11), 19 steps "
          "from here to (30,12) (south-east of you), then walk UP into it): the south side has not been seen.")


@pytest.mark.rom
def test_rom_cerulean_city_is_the_town_and_its_back_yard(bridge, monkeypatch):
    monkeypatch.setattr("harness.gen3.explore.NEAR_EXITS", 10 ** 6)   # WP7.89: far places named, as when written
    a = _adapter(bridge)
    o = a.observe()
    assert _line(o, "Location") == "Location: Cerulean City (west part)"
    text = o.explored_reach_text
    # before: "This place is 3 parts with no walk between them, each named by where it lies; you are in the middle
    # part; the north-west part is 2 exits away by ways you have used; no way you have used reaches the west part."
    assert ("This place is 3 parts with no walk between them, each named by where it lies; you are in the west part; "
            "the east part is 2 exits away by ways you have used; the north-west part is 2 exits away by ways you "
            "have used.") in text
    assert "From the east part a walk leads into the west part over a ledge, and none leads back." in text
    assert ("- exit mat (31,8), press DOWN, in the east part: you came in here from Cerulean City - House 2; no way "
            "found from here") in text
    assert "- door (30,11), in the west part: leads to Cerulean City - House 2; 19 steps from here to (30,12)" in text
    assert ("Not seen yet: how far this place goes to the south and east (beyond anything a walk reaches here; from the east part "
            "they come into view: the east part is 2 exits away by ways you have used).") in text
    # before: "Nothing left here. In Route 4 (south-east part) (through the west edge at y=20..22, 42 steps from here
    # to (0,20) (south-west of you), then LEFT crosses it): ground not walked near (80,14)."
    assert a.target_text == TARGET
    assert o.untried_reach_text.startswith(
        "Elsewhere, nearest first: in Cerulean City (east part) (through 2 exits): the south and east not seen")
    # (a place no known way leads to followed it until WP7.89)


@pytest.mark.rom
def test_rom_the_way_south_goes_through_house_2_and_its_hole_to_route_5(bridge):
    from harness.core.interfaces import GoTo, WalkTo
    from harness.core.reply import action_from_json
    a = _adapter(bridge)
    a.observe()
    r = a.act([GoTo("Cerulean City (east part)")], auto_advance_text=True)
    assert r.feedback == ("Walked 19 steps and entered Cerulean City - House 2. Cerulean City (east part) is through "
                          "the next exit: send the same go_to again to go on.")
    o = a.observe()
    assert "- stairs or entrance (4,1): leads to Cerulean City (east part); 8 steps from here to (4,2)" \
        in o.explored_reach_text
    assert "- exit mat (3,7), press DOWN: you came in here from Cerulean City (west part)" in o.explored_reach_text
    assert a.target_text.startswith("Nothing left here. In Cerulean City (east part) (through the stairs or entrance "
                                    "at (4,1), 8 steps from here")
    r = a.act([GoTo("Cerulean City (east part)")], auto_advance_text=True)
    assert r.feedback == "Walked 8 steps and entered Cerulean City (east part)."
    o = a.observe()
    assert _line(o, "Location") == "Location: Cerulean City (east part)"
    assert "you are in the east part; a walk from here leads into the west part;" in o.explored_reach_text
    # The back yard leads on: Route 5 (the hole in House 2's wall is open with the S.S. Ticket).
    r = a.act([WalkTo(32, 39), action_from_json({"button": "DOWN", "count": 1}, "actions")], auto_advance_text=True)
    assert "crossed into Route 5" in r.feedback or "crossing into Route 5" in r.feedback
    assert _line(a.observe(), "Location").startswith("Location: Route 5")


@pytest.mark.rom
def test_rom_a_tree_cut_joins_the_parts_while_the_player_stays_and_stands_again_elsewhere(bridge):
    a = _adapter(bridge)
    a.observe()
    book = a.explorer.parts
    assert (26, 32) in book.objects.blocking("3.3")                 # the small tree south of the town
    assert book.of("3.3").part_of((23, 1)) != book.of("3.3").part_of((32, 35)) is not None
    sb1 = bridge.read32(a.profile.symbol("gSaveBlock1Ptr"))
    flags = 0x0EE0                                                  # SaveBlock1.flags
    byte = bridge.read8(sb1 + flags + (0x13 >> 3))
    bridge.write_range(sb1 + flags + (0x13 >> 3), bytes([byte | 1 << (0x13 & 7)]))    # FLAG_TEMP_13: cut
    # Route 2's tree (16,62) has FLAG_TEMP_14: set on a map the player is not on, it still stands.
    byte = bridge.read8(sb1 + flags + (0x14 >> 3))
    bridge.write_range(sb1 + flags + (0x14 >> 3), bytes([byte | 1 << (0x14 & 7)]))
    o = a.observe()
    assert (26, 32) not in book.objects.blocking("3.3")
    assert (16, 62) in book.objects.blocking("3.20")
    mp = book.of("3.3")
    assert mp.part_of((23, 1)) == mp.part_of((32, 35))               # the town and its back yard are one
    assert "the east part" not in o.explored_reach_text
    assert struct.unpack("<bb", bridge.read_range(sb1 + 4, 2)) == (3, 3)
