"""WP7.71: ways shut by objects standing again, parts split only by objects, part names given no more, ground
that changed since the player walked it, and another place named only when it is related.

Faults from the long games of Dec 9 to 10, 2026, each reproduced first through ``act`` on the run's checkpoints
(``tests/fixtures/wp771/``: the state and the exploration memory of its sidecar, the rest left out):

1. ``go_to`` routed over a way closed again by a Cut tree (Qwen 4 35B, ``runs/20261209-225644_*`` T13254 to 13298:
   "Route 12 (west part)" through Lavender Town, Rock Tunnel and Route 9, whose small tree (2,8) stands again, for
   about 45 turns). A link a still object standing now shuts is no longer followed, and a go_to with no known way
   says what stands in the way, never how to clear it.
2. Parts split only by objects were "no walk between them" (Celadon City at T13638, its tree (40,35) cut at T13413
   and standing again): now "the north part is joined to this one only past the small tree at (40,35)".
3. A part name retired when the ground changed was refused by go_to (Luna, ``runs/20261209-195004_*`` T17086 to
   17106, a Silph Co. card-key shutter): a name given within ``RETIRED_ACTS`` acts goes to the part holding most of
   its ground now, and says so.
4. Ground walked earlier with the way open: "no way you have used reaches the north-west part" in the Pokémon
   Mansion after a switch (``runs/20261210-085814_*`` T19952); now it adds that the player walked there and until
   when a walk joined it to this part.
6. walk_to answers named unrelated places ("In Lavender Town, (20,9) is where you last saw the little girl."):
   another place is named only when its way there leads here, or the text names it.

Without the ROM: made-up maps. With the ROM (marked ``rom``): the fixtures.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from harness.gen3.explore import RETIRED_ACTS, Exit, Explorer, MapMemory, Person
from harness.gen3.parts import PartsBook, compute_parts, place_lines
from harness.gen3.places import PlaceGuide
from tests.test_pathfind import TextTerrain

FIX = Path(__file__).resolve().parent / "fixtures" / "wp771"

# --- 1. a way out behind a tree that stands again ---------------------------------------------------

# Route "9.1": a west strip of 8 tiles (too small to be a part) with stairs (1,1) to the town, joined to the
# rest only through (4,2); the stairs (13,1) lead to the tunnel.
ROUTE = TextTerrain(["###############",
                     "#E..#........E#",
                     "#.............#",
                     "#...#.........#",
                     "###############"])
GATE = (4, 2)


def _three_places(tree_seen: bool = True) -> Explorer:
    ex = Explorer()
    route = ex.maps["9.1"] = MapMemory("9.1", "Route 9", ROUTE.width, ROUTE.height)
    route.seen = {(x, y) for x in range(ROUTE.width) for y in range(ROUTE.height)}
    if not tree_seen:
        route.seen.discard(GATE)
    route.exits = {(1, 1): Exit("entrance", None, True, "Town", "Town", "9.2", "9.2"),
                   (13, 1): Exit("entrance", None, True, "Tunnel", "Tunnel", "9.3", "9.3")}
    town = ex.maps["9.2"] = MapMemory("9.2", "Town", 10, 10)
    town.exits = {(5, 5): Exit("entrance", None, True, "Route 9", "Route 9", "9.1", "9.1")}
    tunnel = ex.maps["9.3"] = MapMemory("9.3", "Tunnel", 10, 10)
    tunnel.exits = {(1, 1): Exit("entrance", None, True, "Route 9", "Route 9", "9.1", "9.1")}
    leads = {("9.1", (1, 1)): ("9.2", (5, 5)), ("9.2", (5, 5)): ("9.1", (1, 1)),
             ("9.1", (13, 1)): ("9.3", (1, 1)), ("9.3", (1, 1)): ("9.1", (13, 1))}
    ex.parts = PartsBook.from_maps({}, leads, terrains={"9.1": (ROUTE, {GATE: "small tree"})})
    ex._last = ("9.3", 2, 2)
    return ex


def test_a_way_out_behind_a_tree_standing_now_is_not_followed():
    ex = _three_places()
    g = PlaceGuide(ex)
    assert [link.tiles for link in g.links_of("9.1")] == [((13, 1),)]
    assert [link.tiles for link in g.closed_links_of("9.1")] == [((1, 1),)]
    assert [link.dest for link in g.closed_links_of("9.2")] == ["9.1"]        # it leads onto the shut-off strip
    res = g.resolve("Town", "9.3")
    assert res.outcome == "no_route"
    assert res.note == "On the ways you have used, the small tree at (4,2) in Route 9 stands in the way"
    assert g.resolve("Route 9", "9.3").outcome == "go"
    # from the town the same: the way out arrives behind the tree
    ex._last = ("9.2", 5, 6)
    assert g.resolve("Tunnel", "9.2").note == "On the ways you have used, the small tree at (4,2) in Route 9 stands in the way"


def test_what_was_never_on_screen_is_not_named():
    ex = _three_places(tree_seen=False)
    res = PlaceGuide(ex).resolve("Town", "9.3")
    assert res.outcome == "no_route" and res.note == ""


def test_without_the_tree_the_way_is_followed_again():
    ex = _three_places()
    ex.parts = PartsBook.from_maps({}, {("9.1", (1, 1)): ("9.2", (5, 5)), ("9.2", (5, 5)): ("9.1", (1, 1)),
                                        ("9.1", (13, 1)): ("9.3", (1, 1)), ("9.3", (1, 1)): ("9.1", (13, 1))},
                                   terrains={"9.1": (ROUTE, {})})
    res = PlaceGuide(ex).resolve("Town", "9.3")
    assert res.outcome == "go"


# --- 2. two parts split only by an object ------------------------------------------------------------

ROOMS = TextTerrain(["#############",
                     "#E....#....E#",
                     "#...........#",
                     "#.....#.....#",
                     "#############"])
TREE = (6, 2)


def _rooms(seen_tree: bool = True, things=None) -> Explorer:
    ex = Explorer()
    m = ex.maps["8.1"] = MapMemory("8.1", "City", ROOMS.width, ROOMS.height)
    m.seen = {(x, y) for x in range(ROOMS.width) for y in range(ROOMS.height)}
    if not seen_tree:
        m.seen.discard(TREE)
    m.stood = {(2, 2)}
    ex.parts = PartsBook.from_maps({}, terrains={"8.1": (ROOMS, things if things is not None else {TREE: "small tree"})})
    ex._last = ("8.1", 2, 2)
    return ex


def test_parts_split_only_by_an_object_say_what_stands_between_them():
    ex = _rooms()
    assert place_lines(ex, "8.1", 2, 2) == [
        "This place is 2 parts with no walk between them, each named by where it lies; you are in the west part; "
        "the east part is joined to this one only past the small tree at (6,2)."]
    # a person the memory knows stands there: the memory's words for them
    ex.maps["8.1"].people[3] = Person("small tree", "thing", 6, 2)
    assert "joined to this one only past the small tree at (6,2)" in place_lines(ex, "8.1", 2, 2)[0]
    # the walk_to answer for a tile of the other part
    from harness.gen3.parts import other_part_words
    assert other_part_words(ex, "8.1", (9, 2), (2, 2)) == (
        "in the east part of this place: the east part is joined to this one only past the small tree at (6,2)")


def test_an_object_not_seen_keeps_the_old_words():
    ex = _rooms(seen_tree=False)
    assert place_lines(ex, "8.1", 2, 2)[0].endswith("no way you have used reaches the east part.")


def test_a_wall_between_parts_keeps_the_old_words():
    walled = TextTerrain(["#############",
                          "#E....#....E#",
                          "#.....#.....#",
                          "#.....#.....#",
                          "#############"])
    ex = _rooms()
    ex.parts = PartsBook.from_maps({}, terrains={"8.1": (walled, {})})
    assert place_lines(ex, "8.1", 2, 2)[0].endswith("no way you have used reaches the east part.")


# --- 3. a part name given no more ----------------------------------------------------------------------

class _Book(PartsBook):
    """A book whose parts are swapped by hand (``current``), with a version that follows."""

    def __init__(self, current):
        self.current = current
        super().__init__(lambda k: current.get(k))

    @property
    def version(self):
        return id(self.current.get("8.1"))


def _renaming():
    ex = Explorer()
    m = ex.maps["8.1"] = MapMemory("8.1", "City", ROOMS.width, ROOMS.height)
    m.seen = {(x, y) for x in range(ROOMS.width) for y in range(ROOMS.height)}
    split = compute_parts("8.1", ROOMS, fixed=frozenset({TREE}))
    current = {"8.1": split}
    ex.parts = _Book(current)
    ex._last = ("8.1", 9, 2)
    ex._note_labels("8.1")
    return ex, current, split


def test_a_part_name_given_no_more_goes_to_the_part_that_holds_its_ground_now():
    ex, current, split = _renaming()
    assert [p.word for p in split.parts] == ["west part", "east part"]
    ex.acts = 5
    ex._note_labels("8.1")
    assert ex.retired == {}                    # nothing changed: nothing retired
    # the ground changed: the wall is gone and the place is one
    moved = compute_parts("8.1", TextTerrain(["#############",
                                              "#E.........E#",
                                              "#...........#",
                                              "#.....#######",
                                              "#############"]))
    current["8.1"] = moved
    ex._note_labels("8.1")
    assert ex.parts.of("8.1") is None          # one place now
    assert set(ex.retired) == {"City (west part)", "City (east part)"}
    res = PlaceGuide(ex).resolve("City (west part)", "8.1")
    assert res.outcome == "here" and res.goal == "City"
    assert res.note == "City (west part) is now part of City: the ground there changed"
    ex.acts = 5 + RETIRED_ACTS + 1             # too long ago: not read any more
    assert PlaceGuide(ex).resolve("City (west part)", "8.1").outcome == "unknown"


def test_retired_names_and_ground_walked_are_saved_with_the_memory():
    ex, current, split = _renaming()
    current["8.1"] = compute_parts("8.1", ROOMS)
    ex.acts = 7
    ex._note_labels("8.1")
    ex._note_region(ex.maps["8.1"], 2, 2)
    data = ex.to_json()
    assert data["retired"][0][:3] == ["City (east part)", "8.1", 7]
    assert data["regions"] == {"8.1": [[7, 2, 1]]}     # the part there now: by its first tile
    other = Explorer()
    other.parts = ex.parts
    other.merge_json(data)
    assert other.retired == ex.retired
    assert other._regions_of("8.1") == [[ex.parts.raw("8.1").parts[0].tiles, 7]]


# --- 4. ground that changed since the player walked it ----------------------------------------------------

def test_a_part_walked_while_a_walk_joined_it_says_the_ground_changed():
    ex = Explorer()
    m = ex.maps["8.1"] = MapMemory("8.1", "City", ROOMS.width, ROOMS.height)
    m.seen = {(x, y) for x in range(ROOMS.width) for y in range(ROOMS.height)}
    whole = compute_parts("8.1", ROOMS)
    walled = compute_parts("8.1", TextTerrain(["#############",
                                               "#E....#....E#",
                                               "#.....#.....#",
                                               "#.....#.....#",
                                               "#############"]))
    current = {"8.1": whole}
    ex.parts = _Book(current)
    ex.acts = 10
    for t in ((9, 2), (2, 2)):                 # the player walked from the east room into the west one
        m.stood.add(t)
        ex._note_region(m, *t)
    ex.acts = 40
    current["8.1"] = walled                    # a switch closed the gap
    ex._last = ("8.1", 2, 2)
    assert place_lines(ex, "8.1", 2, 2) == [
        "This place is 2 parts with no walk between them, each named by where it lies; you are in the west part; "
        "no way you have used reaches the east part now; you have walked there, and until 30 turns ago a walk "
        "joined it to this part: the ground here has changed since."]
    # never stood there: the old words
    m.stood = {(2, 2)}
    assert place_lines(ex, "8.1", 2, 2)[0].endswith("no way you have used reaches the east part.")


# --- 6. another place named only when it is related ---------------------------------------------------------

def test_another_place_is_named_only_when_its_way_leads_here_or_the_text_names_it():
    ex = Explorer()
    here = ex.maps["5.3"] = MapMemory("5.3", "Silph Co. - 3F", 30, 20)
    far = ex.maps["5.9"] = MapMemory("5.9", "Lavender Town", 30, 30)
    far.people[1] = Person("little girl", "person", 20, 9)
    far.exits[(5, 13)] = Exit("mat", "down", True, "Route 2 - Gate", None, "5.10")
    near = ex.maps["5.4"] = MapMemory("5.4", "Silph Co. - 4F", 30, 20)
    near.exits[(7, 2)] = Exit("stairs", None, True, "Silph Co. - 3F", None, "5.3")
    far.visit, near.visit, here.visit = 1, 2, 3
    assert ex.where_else("5.3", (20, 9)) is None            # before: "In Lavender Town, (20,9) is where you ..."
    assert ex.where_else("5.3", (5, 13)) is None
    assert ex.where_else("5.3", (7, 2)) == "In Silph Co. - 4F, (7,2) is stairs that leads here."
    assert ex.where_else("5.3", (20, 9), named="the girl in Lavender Town") == \
        "In Lavender Town, (20,9) is where you last saw the little girl."


# --- the game ---------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, name):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.resume(FIX / f"{name}.state")
    return a


def _location(o) -> str:
    return re.search(r"Location: [^\n]*", o.facts_text).group(0)


def _parts_line(o) -> str:
    return next(line for line in o.explored_reach_text.splitlines() if line.startswith("This place is"))


def _act(a, *items):
    """Each item through ``act``; a walk a wild battle cut short is run from (RUN) and sent again."""
    from harness.core.interfaces import Choose, GoTo, WalkTo
    out = []
    for item in items:
        for _ in range(12):
            r = a.act([item], auto_advance_text=True)
            if not isinstance(item, (GoTo, WalkTo)) or "a battle started" not in r.feedback:
                break
            for _ in range(8):
                if "got away" in a.act([Choose("RUN")], auto_advance_text=True).feedback:
                    break
        out.append(r.feedback)
    return out


def _press(button):
    from harness.core.reply import action_from_json
    return action_from_json({"button": button, "count": 1}, "actions")


@pytest.mark.rom
def test_rom_go_to_does_not_lead_over_route_9s_tree_standing_again(bridge):
    from harness.core.interfaces import GoTo
    a = _adapter(bridge, "qwen4_rocktunnel_turn13288")
    assert _location(a.observe()) == "Location: Rock Tunnel - B1F (east part)"
    # before: "Entered Rock Tunnel - 1F (north-east part). On the way to ...: next through Route 10 (north part)",
    # then Route 9, then "No way was found from here to the west edge at y=8..9 ...: a small tree at (2,8) is in
    # the way" (T13298)
    assert _act(a, GoTo("Cerulean City (east part)")) == [
        "No way to Cerulean City (east part) is known from here: go_to only follows exits whose other end you know (ones you went through or came out of) and the ground between them, never a trip by Fly or by boat. "
        "On the ways you have used, the small tree at (2,8) in Route 9 stands in the way."]
    # Route 9 itself is still a place the ways used reach
    assert _act(a, GoTo("Route 9"))[0].startswith("Entered Rock Tunnel - 1F (north-east part). On the way to Route 9")


@pytest.mark.rom
def test_rom_celadon_citys_parts_are_joined_past_the_tree(bridge):
    from harness.core.interfaces import GoTo, WalkTo
    a = _adapter(bridge, "qwen4_celadon_turn13633")
    o = a.observe()
    assert _location(o) == "Location: Celadon City (south part)"
    # before: "...; you are in the south part; no way you have used reaches the north part." (T13638)
    assert _parts_line(o) == ("This place is 2 parts with no walk between them, each named by where it lies; you are in "
                              "the south part; the north part is joined to this one only past the small tree at (40,35).")
    walk, go = _act(a, WalkTo(11, 20), GoTo("Celadon City (north part)"))
    assert walk.endswith("(11,20) is in the north part of this place: the north part is joined to this one only past "
                         "the small tree at (40,35).")
    assert go == ("No way to Celadon City (north part) is known from here: go_to only follows exits whose other end "
                  "you know (ones you went through or came out of) and the ground between them, never a trip by Fly or "
                  "by boat. On the ways you have used, the small tree at (40,35) in Celadon City stands in the way.")


@pytest.mark.rom
def test_rom_silph_co_2f_names_before_the_shutter_still_lead_there(bridge):
    from harness.core.interfaces import GoTo, WalkTo
    a = _adapter(bridge, "luna_silph_turn17078")
    a.observe()
    done = _act(a, GoTo("Silph Co. - 2F (north-west part)"), GoTo("Silph Co. - 2F (north-west part)"),
                WalkTo(5, 8), _press("A"))
    assert done[1].endswith("steps and entered Silph Co. - 2F (north-west part).")
    assert "The ground changed here: (5..6,8) and (5..6,9) are open now." in done[3]
    assert _location(a.observe()) == "Location: Silph Co. - 2F (east part)"
    # before: '"Silph Co. - 2F (north-west part)" is not a place you have been to; ...' (T17091, T17106)
    assert _act(a, GoTo("Silph Co. - 2F (north-west part)")) == [
        "You are already in Silph Co. - 2F (east part). Silph Co. - 2F (north-west part) is now part of Silph Co. - 2F "
        "(east part): the ground there changed."]


@pytest.mark.rom
def test_rom_the_mansion_says_the_player_walked_there_before_the_switch(bridge):
    from harness.core.interfaces import Choose, WalkTo
    a = _adapter(bridge, "luna_mansion_turn19950")
    o = a.observe()
    assert _parts_line(o).endswith("no way you have used reaches the north-west part; no way you have used reaches "
                                   "the east part.")
    # the switch at (2,16) opens (12,6..8); the player walks into the north-west ground, back, and closes it again
    done = _act(a, WalkTo(2, 17), _press("UP"), _press("A"), Choose("YES"), WalkTo(9, 4), WalkTo(2, 17),
                _press("UP"), _press("A"), Choose("YES"))
    assert "The ground changed here: (12,6..8) are open now" in done[3]
    assert "(12,6..8) are blocked now" in done[8]
    o = a.observe()
    assert _location(o) == "Location: Pokémon Mansion - 2F (middle part)"
    assert re.search(r"no way you have used reaches the north-west part now; you have walked there, and until this "
                     r"turn a walk joined it to this part: the ground here has changed since", _parts_line(o))
    walk = _act(a, WalkTo(9, 3))[0]
    assert walk.endswith("(9,3) is in the north-west part of this place: no way you have used reaches the north-west "
                         "part now; you have walked there, and until 1 turn ago a walk joined it to this part: the "
                         "ground here has changed since.")


@pytest.mark.rom
def test_rom_a_boulder_back_where_it_started_is_told_on_arrival(bridge):
    # 5. Victory Road 1F (runs/20261210-085814_*, T22622 and on): the boulder pushed from (7,18) toward the switch is
    # back at (7,18) after the player went out to Route 23 and came in again; the texts had said only "Since you
    # were last here, (12,14..15) are blocked now".
    a = _adapter(bridge, "luna_victoryroad_turn22628")
    a.observe()
    done = _act(a, _press("RIGHT"), _press("RIGHT"), _press("RIGHT"), _press("RIGHT"), _press("RIGHT"),
                _press("RIGHT"), _press("RIGHT"), _press("RIGHT"), _press("RIGHT"), _press("RIGHT"),
                _press("DOWN"), _press("DOWN"))
    assert "Pushed the boulder from (11,19) to (12,19)" in "".join(done)
    assert done[-1] == "Pressed DOWN: entered Route 23."
    o = a.observe()
    assert "The boulder you last saw" not in (o.explored_reach_text or "")
    assert _act(a, _press("UP"))[0].startswith("Pressed UP: entered Victory Road - 1F (south part)")
    o = a.observe()
    assert "The boulder you last saw at (12,19) is at (7,18) now." in o.explored_reach_text
    _act(a, _press("LEFT"), _press("LEFT"), _press("LEFT"))
    assert "The boulder you last saw" not in a.observe().explored_reach_text      # only on the first turns there
