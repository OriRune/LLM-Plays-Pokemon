"""WP7.43: places that are several parts with no walk between them (``harness/gen3/parts.py``), and the
way to a part (``places.py``) and the words of the exploration memory (``explore.py``) for them.

Met in the Gemma 4 12B game of Dec 3, 2026 (``runs/20261203-053515_*`` and the runs it resumed from):
about 2,500 turns spent going back to the pocket of Mt. Moon B2F under B1F's ladder (26,36), while
``go_to "Mt. Moon - B2F"`` led there and the "Other places" line listed B2F's stairs (25,21) as if they
could be walked to; and in the hosted Qwen3.8 Flash game (``runs/20261203-160900_*``, T543 to 595) about
50 turns pressed against the trees at the north edge of Route 2's south part.

Without the ROM: made-up parts. With the ROM (marked ``rom``): the parts the ROM gives Mt. Moon B2F, Route
2 and Route 4, and the texts on three real saves in ``tests/fixtures/wp743/``: the 12B in B2F's pocket at
turn 2600 and in its north-east part at turn 3537, and Qwen in Route 2's south-west part at turn 550.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from harness.gen3.explore import Exit, Explorer, MapMemory
from harness.gen3.parts import MIN_PART_TILES, PartsBook, compute_parts
from harness.gen3.pathfind import Distances
from harness.gen3.places import PlaceGuide
from tests.test_pathfind import TextTerrain

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "wp743"

_PART_WORDS = re.compile(r" \((?:[a-z-]+ part|part around \(\d+,\d+\))\)")


def wp743_old_words(text: str) -> str:
    """A feedback line without the part of a place of several parts ("entered Mt. Moon - B1F (south-east
    part)" -> "entered Mt. Moon - B1F"), for the tests that replay logs made before WP7.43."""
    return _PART_WORDS.sub("", text)

# A cave floor: the north part (stairs (1,1)) jumps down a row of ledges into the middle part (stairs
# (12,7)) with no way back; the south part (stairs (1,9)) shares no ground with either.
CAVE = TextTerrain(["##############",
                    "#E...........#",
                    "#............#",
                    "#............#",
                    "#vvvvvvvvvvvv#",
                    "#............#",
                    "#............#",
                    "#...........E#",
                    "##############",
                    "#E.......#####",
                    "#........#####",
                    "#........#####",
                    "##############"])
# The floor above: one room, too small for parts, with a stairs to each of the first two parts.
ABOVE = TextTerrain(["########",
                     "#E..E..#",
                     "#......#",
                     "########"])


def _cave_parts():
    return compute_parts("1.3", CAVE)


def test_parts_are_ground_no_walk_joins_with_the_ledge_one_way():
    mp = _cave_parts()
    assert [p.word for p in mp.parts] == ["north part", "middle part", "south part"]
    north, middle, south = mp.parts
    assert middle.index in north.reach and not middle.reach and not south.reach     # down the ledges, never back
    assert mp.part_of((6, 2)) == 0 and mp.part_of((6, 6)) == 1 and mp.part_of((4, 10)) == 2
    assert mp.part_of((0, 0)) is None and mp.part_of((3, 4)) is None               # a wall, a ledge
    assert mp.near((1, 1)) == 0 and mp.near((12, 7)) == 1 and mp.near((1, 9)) == 2  # stairs: by the tile beside
    assert mp.exit_part("entrance", (12, 7)) == 1
    assert compute_parts("1.2", ABOVE).parts == () or not compute_parts("1.2", ABOVE).many


def test_ground_with_no_way_out_goes_with_the_part_it_leads_into_and_small_ground_is_no_part():
    t = TextTerrain(["##########",
                     "#E.......#",
                     "#........#",
                     "#........#",
                     "#vvvvvvvv#",
                     "#........#",       # a strip with no way out: only jumped into, and out of
                     "#vvvvvvvv#",
                     "#........#",
                     "#........#",
                     "#.......E#",
                     "##########",
                     "#E..######",       # 3 tiles with stairs: under MIN_PART_TILES
                     "##########"])
    mp = compute_parts("9.9", t)
    assert len(mp.parts) == 2 and MIN_PART_TILES > 3
    assert mp.part_of((4, 5)) == mp.part_of((4, 8)) == 1        # the strip is the lower part's
    assert mp.part_of((2, 11)) is None                          # too small to be a part
    assert [p.word for p in mp.parts] == ["north part", "south part"]


# --- the memory and the way ----------------------------------------------------------------

def _memory(at=(6, 6)) -> Explorer:
    """B2F (the cave) and B1F (above): B1F's stairs (1,1) and (4,1) were used to B2F's north and middle
    parts; the player came back up from the north part and down into the middle part, and stands at
    ``at``. Every tile of B2F has been on screen."""
    ex = Explorer()
    cave = ex.maps["1.3"] = MapMemory("1.3", "Cave - B2F", CAVE.width, CAVE.height)
    cave.seen = {(x, y) for x in range(CAVE.width) for y in range(CAVE.height)}
    cave.exits = {(1, 1): Exit("entrance", None, True, "Cave - B1F", None, "1.2"),
                  (12, 7): Exit("entrance", None, False, None, "Cave - B1F", None, "1.2"),
                  (1, 9): Exit("entrance")}
    above = ex.maps["1.2"] = MapMemory("1.2", "Cave - B1F", ABOVE.width, ABOVE.height)
    above.seen = {(x, y) for x in range(ABOVE.width) for y in range(ABOVE.height)}
    above.exits = {(1, 1): Exit("entrance", None, True, "Cave - B2F", "Cave - B2F", "1.3", "1.3"),
                   (4, 1): Exit("entrance", None, True, "Cave - B2F", None, "1.3")}
    cave.visit, above.visit = 2, 1
    leads = {("1.2", (1, 1)): ("1.3", (1, 1)), ("1.2", (4, 1)): ("1.3", (12, 7)),
             ("1.3", (1, 1)): ("1.2", (1, 1)), ("1.3", (12, 7)): ("1.2", (4, 1))}
    ex.parts = PartsBook.from_maps({"1.3": _cave_parts()}, leads)
    ex._last = ("1.3", *at)
    return ex


def test_links_go_from_part_to_part_and_the_way_counts_the_walk_over_the_ledge():
    ex = _memory()
    g = PlaceGuide(ex)
    assert [(link.tiles, link.part, link.dest_node) for link in g.links_of("1.3")] == [
        (((1, 1),), 0, ("1.2", None)), (((12, 7),), 1, ("1.2", None))]
    assert [(link.tiles, link.dest_node) for link in g.links_of("1.2")] == [
        (((1, 1),), ("1.3", 0)), (((4, 1),), ("1.3", 1))]
    assert g.node("1.3") == ("1.3", 1)
    assert g.reached_parts("1.3") == {"1.3": {1: 0, 0: 2}, "1.2": {None: 1}}
    ex._last = ("1.3", 6, 2)                                   # in the north part: the ledge is a walk
    assert g.reached_parts("1.3")["1.3"] == {0: 0, 1: 0}


def test_go_to_the_map_lists_its_parts_and_a_part_is_gone_to_through_the_ways_used():
    ex = _memory()
    g = PlaceGuide(ex)
    # WP7.45: the plain name from inside the map is the part the player is in (it was ambiguous: the model
    # was handed a listing with parts no way reaches); the listing stays when no part is reached
    res = g.resolve("Cave - B2F", "1.3")
    assert res.outcome == "here" and res.goal == "Cave - B2F (middle part)"
    ex._last = ("1.2", 3, 2)
    del ex.maps["1.2"].exits[(1, 1)], ex.maps["1.2"].exits[(4, 1)]
    res = g.resolve("Cave - B2F", "1.2")
    assert res.outcome == "ambiguous"
    assert res.names == ["Cave - B2F (north part: no way you have used reaches it)",      # WP7.49: full labels
                         "Cave - B2F (middle part: no way you have used reaches it)",
                         "Cave - B2F (south part: no way you have used reaches it)"]
    ex = _memory()
    g = PlaceGuide(ex)
    res = g.resolve("B2F (north part: 2 exits away)", "1.3")          # sent back with the words
    assert res.outcome == "go" and res.goal == "Cave - B2F (north part)"
    assert [(n, link.tiles) for n, link in res.options] == [(2, ((12, 7),))]
    assert g.resolve("Cave - B2F (south part)", "1.3").outcome == "no_route"
    assert g.resolve("middle part", "1.3").outcome == "here"
    ex._last = ("1.2", 3, 2)                                          # gone up to B1F
    assert g.arrived("1.2", res) is False
    assert g.next_place("1.2", res.goal_nodes) == (1, "Cave - B2F (north part)")
    ex._last = ("1.3", 6, 2)
    assert g.arrived("1.3", res) is True


def test_one_place_without_the_book_reads_as_before():
    ex = _memory()
    ex.parts = None
    g = PlaceGuide(ex)
    assert g.resolve("Cave - B2F", "1.3").outcome == "here"
    assert all(link.part is None and link.dest_part is None for link in g.links())
    text = ex.text("1.3", 6, 6)
    assert "parts" not in text and "This place is" not in text


def test_the_explored_text_says_the_parts_and_where_each_exit_is():
    ex = _memory()
    text = ex.text("1.3", 6, 6)
    assert ("This place is 3 parts with no walk between them, each named by where it lies; you are in the "
            "middle part; the north part is 2 exits away by ways you have used; no way you have used reaches "
            "the south part.") in text
    assert "From the north part a walk leads into the middle part over a ledge, and none leads back." in text
    assert "- stairs or entrance (1,1), in the north part: leads to Cave - B1F" in text     # WP7.49: full
    assert "- stairs or entrance (1,9), in the south part: not used yet" in text
    # From B1F, B2F is two entries of the other places, each with its part.
    ex._last = ("1.2", 3, 2)
    up = ex.text("1.2", 3, 2)
    assert ("Cave - B2F (north part: none); Cave - B2F (middle part: none); Cave - B2F (south part: stairs or "
            "entrance (1,9); "
            "not reached by any way you have used)") in up


def test_the_untried_text_names_a_part_no_way_used_reaches():
    ex = _memory()
    ways = Distances(CAVE, (6, 6), 3)
    text = ex.untried_text("1.3", 6, 6, ways)
    assert "1 exit not tried yet here cannot be reached from where you are." in text
    assert "in Cave - B2F (south part) (not reached by any way you have used): 1 exit not tried" not in text
    # Since WP7.55 the other parts of this place come first, nearest first: the north part shows the north side,
    # which no walk from here does (every side of the made-up cave is unseen: nothing past its edges was shown).
    assert "in Cave - B2F (north part) (through 2 exits): the north not seen" in text
    ex.maps["1.3"].edges = {"up", "down", "left", "right"}
    text = ex.untried_text("1.3", 6, 6, ways)
    assert "in Cave - B2F (south part) (not reached by any way you have used): 1 exit not tried" in text


def test_nothing_of_the_parts_is_saved_and_an_older_memory_loads():
    ex = _memory()
    data = ex.to_json()
    assert "parts" not in data and all("parts" not in m for m in data["maps"].values())
    fresh = Explorer()
    fresh.parts = ex.parts
    fresh.merge_json(data)
    fresh.reset()
    assert fresh.parts is ex.parts                  # the ROM's book stays across a reset


# --- the ROM and real saves ----------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


@pytest.mark.rom
def test_rom_parts_of_mt_moon_b2f_route_2_and_route_4(bridge):
    from harness.gen3.profiles import profile_for
    from harness.gen3.parts import rom_parts
    bridge.load_state(FIX / "gemma12_pocket_turn2600.state")
    profile = profile_for(bridge)
    b2f = rom_parts(bridge, profile, "1.3")
    assert [(p.word, len(p.tiles)) for p in b2f.parts] == [("middle part", 663), ("north-east part", 105),
                                                          ("south part", 112)]
    assert b2f.near((25, 21)) == 0 and b2f.near((31, 11)) == 1 and b2f.near((17, 31)) == 2
    assert not any(p.reach for p in b2f.parts)
    route2 = rom_parts(bridge, profile, "3.20")      # joined only through Viridian Forest
    assert [p.word for p in route2.parts] == ["north part", "south part"]
    assert route2.part_of((9, 0)) == 0 and route2.part_of((9, 79)) == 1
    assert route2.part_of((17, 54)) == 1             # the east strip: closed off by Cut trees only (class d)
    assert rom_parts(bridge, profile, "3.1") is None or not rom_parts(bridge, profile, "3.1").many  # Viridian City
    assert not rom_parts(bridge, profile, "3.2").many                                               # Pewter City
    museum = rom_parts(bridge, profile, "6.0")
    assert [p.word for p in museum.parts] == ["west part", "east part"]
    route24 = rom_parts(bridge, profile, "3.43")
    assert [(p.word, len(p.tiles)) for p in route24.parts] == [("west part", 284), ("north-east part", 18),
                                                              ("middle part", 94)]
    assert route24.parts[1].reach == {0}
    route4 = rom_parts(bridge, profile, "3.22")
    words = {p.word: p for p in route4.parts}
    assert set(words) == {"west part", "middle part", "north-east part", "south-east part"}
    assert words["west part"].reach == frozenset()          # Mt. Moon's mouth shares no ground with its exit
    assert words["middle part"].reach == {words["south-east part"].index}
    assert words["north-east part"].reach == {words["middle part"].index, words["south-east part"].index}
    assert rom_parts(bridge, profile, "3.19").parts == () or not rom_parts(bridge, profile, "3.19").many  # Route 1


def _observe(bridge, name):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge)
    a.resume(FIX / name)
    o = a.observe()
    return a, o, re.search(r"Location: [^\n]*", o.facts_text).group(0)


@pytest.mark.rom
def test_rom_the_pocket_of_b2f_says_no_way_used_reaches_the_stairs_25_21(bridge):
    from harness.core.interfaces import GoTo
    a, o, location = _observe(bridge, "gemma12_pocket_turn2600.state")
    assert location == "Location: Mt. Moon - B2F (south part)"
    explored = a.last_reach_texts[0]
    assert ("This place is 3 parts with no walk between them, each named by where it lies; you are in the south "
            "part; no way you have used reaches the middle part; the north-east part is 4 exits away by ways you "
            "have used.") in explored
    assert "- stairs or entrance (25,21), in the middle part: not used yet; no way found from here" in explored
    r = a.act([GoTo("Mt. Moon - B2F")], auto_advance_text=True)
    # WP7.45: the plain name of the map the player is in is the part they stand in (it was the listing
    # 'could mean B2F (middle part: no way you have used reaches it), B2F (north-east part: 4 exits away) or
    # B2F (south part: you are in it)')
    assert r.feedback.startswith('You are already in Mt. Moon - B2F (south part). Mt. Moon - B2F has other parts: '
                                 'the middle part '
                                 '(no way you have used reaches it), the north-east part (4 exits away)')
    r = a.act([GoTo("B2F (middle part)")], auto_advance_text=True)
    assert "No way to Mt. Moon - B2F (middle part) is known from here" in r.feedback


@pytest.mark.rom
def test_rom_the_north_east_part_of_b2f(bridge):
    a, o, location = _observe(bridge, "gemma12_northeast_turn3537.state")
    assert location == "Location: Mt. Moon - B2F (north-east part)"
    assert ("you are in the north-east part; no way you have used reaches the middle part; the south part is 4 "
            "exits away by ways you have used.") in a.last_reach_texts[0]


@pytest.mark.rom
def test_rom_route_2_south_goes_to_pewter_city_through_the_forest(bridge):
    from harness.core.interfaces import GoTo
    a, o, location = _observe(bridge, "qwen38_route2_turn550.state")
    # Since WP7.55 the Cut trees standing split Route 2 further (two parts behind them in the east); since WP7.71
    # the part only the tree (16,62), seen, splits off says so.
    assert location == "Location: Route 2 (south-west part)"
    assert ("This place is 4 parts with no walk between them, each named by where it lies; you are in the south-west "
            "part; the north-west part is 4 exits away by ways you have used; no way you have used reaches the "
            "north-east part; the south-east part is joined to this one only past the small tree at (16,62)."
            in a.last_reach_texts[0])
    assert "- north edge at x=8..11, in the north-west part: leads to Pewter City; no way found from here" \
        in a.last_reach_texts[0]
    assert "- stairs or entrance (17,11), in the north-east part: not used yet; no way found from here" \
        in a.last_reach_texts[0]
    r = a.act([GoTo("Pewter City")], auto_advance_text=True)
    # before WP7.43: "No way was found from here to the north edge at x=8..11, toward Pewter City: nothing on
    # this map connects it to where you are."
    assert r.feedback.startswith("Walked 11 steps and entered Route 2 - Viridian Forest South Entrance. On the way "
                                 "to Pewter City: next through Viridian Forest.")
