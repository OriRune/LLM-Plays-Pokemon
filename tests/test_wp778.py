"""Fix pack 3 of the Dec 13, 2026 audits (WP7.78): ways and ground.

The ROM tests resume fixtures of ``tools/build_wp778_fixtures.py`` (``tests/fixtures/wp778/``): checkpoints of the Terra
game of Dec 12 to 13, 2026, saved by the code before this package, played on here with the actions the run logged."""
import gzip
import shutil
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkAround
from harness.gen3 import pathfind
from harness.gen3.explore import Exit, Explorer, K_MAT, MapMemory, _groups
from harness.gen3.parts import PartsBook, compute_parts
from harness.gen3.places import PlaceGuide
from harness.gen3.tilemap import CRACKED_ICE, ICE, THIN_ICE
from tests.test_pathfind import TextTerrain

FIX = Path(__file__).parent / "fixtures" / "wp778"


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


def _resume(adapter, tmp_path, name):
    state = tmp_path / f"{name}.state"
    shutil.copy(FIX / f"{name}.state", state)
    Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / f"{name}.state.adapter.json.gz").read_bytes()))
    adapter.resume(state, keep_memory=True)
    return adapter.observe()


def _act(adapter, *actions):
    from harness.core.reply import _parse_item
    items = [y for i, x in enumerate(actions)
             for y in _parse_item(x, i, pathfinder=True, menu_choice=True, explore=True, naming=True)]
    r = adapter.act(items, auto_advance_text=True, walk_around=WalkAround())
    return r, adapter.observe()


def _line(text, start):
    return next((x for x in text.splitlines() if x.startswith(start)), None)


# ---- 66: an exit arrived on that does not lead back -------------------------------------------------------------------

def _book(leads):
    return PartsBook.from_maps({}, leads)


def test_an_exit_arrived_on_leads_back_only_when_its_warp_does():
    ex = Explorer()
    ex.parts = _book({("1.4", (5, 8)): ("1.5", (5, 1)), ("1.3", (5, 8)): ("1.4", (5, 1)), ("1.2", (1, 1)): ("1.3", (1, 1)),
                      ("1.3", (1, 1)): ("1.2", (1, 1))})
    ex.maps["1.4"] = MapMemory("1.4", "Room 4", 10, 10, exits={(5, 8): Exit(K_MAT, "down")})
    ex.maps["1.3"] = MapMemory("1.3", "Room 3", 10, 10, exits={(1, 1): Exit(K_MAT, "up")})
    for key, tile, name, came in (("1.4", (5, 8), "Room 3", "1.3"), ("1.3", (1, 1), "Room 2", "1.2")):
        ex._arrival = (key, *tile, name, None, came)
        ex._arrive(ex.maps[key])
    on = _groups(ex.maps["1.4"])[0]
    assert on.untried and on.status() == "you arrived on it from Room 3; not used yet"
    back = _groups(ex.maps["1.3"])[0]
    assert not back.untried and back.status() == "you came in here from Room 2"
    links = {(x.source, x.dest) for x in PlaceGuide(ex).links()}
    assert links == {("1.3", "1.2")}
    again = Exit.from_json(ex.maps["1.4"].exits[(5, 8)].to_json())
    assert (again.arrived_from, again.arrived_key, again.came_from, again.uses) == ("Room 3", "1.3", None, 1)
    assert len(ex.maps["1.3"].exits[(1, 1)].to_json()) == 10          # a way back is saved as before


def test_an_older_memory_is_sorted_on_load():
    old = Explorer()
    old.maps["1.4"] = MapMemory("1.4", "Room 4", 10, 10,
                                exits={(5, 8): Exit(K_MAT, "down", came_from="Room 3", came_key="1.3", uses=2)})
    new = Explorer()
    new.parts = _book({("1.4", (5, 8)): ("1.5", (5, 1))})
    new.merge_json(old.to_json())
    e = new.maps["1.4"].exits[(5, 8)]
    assert (e.came_from, e.came_key, e.arrived_from, e.arrived_key) == (None, None, "Room 3", "1.3")


@pytest.mark.rom
def test_rom_lost_cave_mats_arrived_on_do_not_lead_back(adapter, tmp_path):
    """Terra T20303 to T20314: each room of Lost Cave is entered on an exit that leads on. Every prompt in Rooms 4 to 6
    read "you came in here from ..." and "way out to Lost Cave - Room 5 (from the exit mat you stand on)"."""
    _resume(adapter, tmp_path, "lost_cave_20300")
    for a in ({"go_to": "Lost Cave - Room 3"}, {"go_to": "Lost Cave - Room 3"}, {"button": "DOWN"}):
        r, o = _act(adapter, a)
    assert o.location == "Lost Cave - Room 4", r.feedback
    line = _line(o.explored_reach_text, "- stairs or entrance (5,1)")
    assert line == "- stairs or entrance (5,1): you arrived on it from Lost Cave - Room 3; not used yet; you stand at (5,2), then step UP onto it"
    assert "stairs or entrance (5,1) not used yet, you arrived on it from Lost Cave - Room 3" in o.map_memory_text
    assert "leads back" not in (r.blocked_note or "")
    r, o = _act(adapter, {"walk_to": [5, 8]})
    assert o.location == "Lost Cave - Room 5"
    r, o = _act(adapter, {"walk_to": [8, 5]})
    assert o.location == "Lost Cave - Room 6"
    assert ("left (1,5) way out not used yet, you arrived on it from Lost Cave - Room 5 (from the exit mat you stand on)"
            in o.map_memory_text)
    assert o.target_text == "A way out of here you have not used: the exit mat (2,5), press LEFT; you stand on it."
    assert o.untried_reach_text.startswith("Not tried yet here: the exit mat at (2,5) (where you stand)")
    r, o = _act(adapter, {"go_to": "Lost Cave - Room 5"})        # no way back was ever gone
    assert r.stop_event is not None and o.location == "Lost Cave - Room 6", r.feedback


# ---- 72: a door of one level on a tile of every level -----------------------------------------------------------------

@pytest.mark.rom
def test_rom_ruin_valley_cave_door_is_reached_from_the_upper_level(adapter, tmp_path):
    """Terra T21342 to T21540: from the ground of level 5 the cave door (24,24), an event of level 3 on a level-0 tile,
    was planned as open ground: "nothing on this map connects it" of a walk that exists."""
    from harness.gen3.pathfind import Distances, plan, read_terrain, target_kind
    _resume(adapter, tmp_path, "ruin_valley_21500")
    terrain = read_terrain(adapter.bridge, adapter.profile)
    for level in (3, 5):
        assert target_kind(terrain, (24, 24), level) == "warp"
    route = plan(terrain, (21, 27), 5, (24, 24))
    way = Distances(terrain, (21, 27), 5).way((24, 24))
    assert route.kind == "warp" and (len(route.steps), route.steps[-1].direction) == (way.steps, way.press)


# ---- 47: sliding ice ---------------------------------------------------------------------------------------------------

class IceTerrain(TextTerrain):
    """``TextTerrain`` with ice: ``I`` sliding, ``T`` thin, ``K`` cracked (all open ground for a step), and ``W`` a
    waterfall swum onto."""
    ICES = {"I": ICE, "T": THIN_ICE, "K": CRACKED_ICE}
    cracks = True

    def _char(self, x, y):
        c = self.rows[y][x]
        return "." if c in "P@W" or c in self.ICES else c

    def ice(self, x, y):
        return self.ICES.get(self.rows[y][x]) if self.inside(x, y) else None

    def falls(self, x, y):
        return self.inside(x, y) and self.rows[y][x] == "W"


def _route(t, target):
    r = pathfind.plan(t, t.start(), 3, target)
    return None if r is None else (r.kind, r.stand, "".join(s.direction[0].upper() + ("~" if s.kind == "slide" else "")
                                                            for s in r.steps))


RINK = ["#########",
        "#@IIIII##",
        "##IIIII##",
        "#.II#II.#",
        "#########"]


def test_a_step_onto_ice_slides_until_the_ice_ends_or_something_stops_it():
    t = IceTerrain(RINK)
    s = pathfind.slide(t, (2, 1), 3, "right")
    assert (s.end, s.stopped_by, s.direction) == ((6, 1), "blocked", "right")
    assert s.tiles == ((2, 1), (3, 1), (4, 1), (5, 1), (6, 1))
    s = pathfind.slide(t, (2, 2), 3, "down")
    assert (s.end, s.stopped_by) == ((2, 3), "blocked")
    s = pathfind.slide(t, (3, 3), 3, "left")                 # off the ice: the first tile past it
    assert (s.end, s.stopped_by) == ((1, 3), "floor")
    assert pathfind.slide(t, (1, 3), 3, "left") is None       # no ice there
    assert _route(t, (7, 3)) == ("arrive", (7, 3), "R~D~R")
    assert _route(t, (1, 3)) is None                         # no slide stops above it: only ever past
    assert _route(t, (4, 2)) is None or _route(t, (4, 2))[0] == "beside"


def test_the_two_searches_agree_on_ice():
    t = IceTerrain(RINK)
    ways = pathfind.Distances(t, t.start(), 3)
    for y in range(t.height):
        for x in range(t.width):
            if (x, y) == t.start() or t.tile(x, y, 3)[0] != ".":
                continue
            r, w = pathfind.plan(t, t.start(), 3, (x, y)), ways.way((x, y))
            assert (r is None) == (w is None), (x, y)
            assert r is None or len(r.steps) == w.steps, (x, y)


def test_cracked_ice_ends_a_walk_and_is_never_walked_over():
    t = IceTerrain(["#####",
                    "#@K.#",
                    "#####"])
    assert _route(t, (2, 1)) == ("arrive", (2, 1), "R")
    assert _route(t, (3, 1)) is None
    why = pathfind.why_no_way(t, (1, 1), 3, (3, 1))
    assert (why.reason, why.near) == ("ice", (2, 1))
    thin = IceTerrain(["#####", "#@T.#", "#####"])
    assert _route(thin, (3, 1)) == ("arrive", (3, 1), "RR")


def test_a_waterfall_is_gone_down_and_not_up():
    t = IceTerrain(["###", "#@#", "#W#", "#W#", "#.#", "#.#", "###"])
    assert _route(t, (1, 5)) == ("arrive", (1, 5), "D~D")
    up = IceTerrain(["###", "#.#", "#W#", "#W#", "#@#", "###"])
    assert _route(up, (1, 1)) is None
    assert _route(up, (1, 3)) == ("beside", (1, 4), "")


def test_parts_over_ice_and_the_exit_of_a_pocket():
    t = IceTerrain(["################",
                    "#.....#........#",
                    "#E....#........E",
                    "#....III##.....#",          # rightwards the slide rests at (7,3), and UP from there is (7,2);
                    "#.....#I##.....#",          # coming down from (7,2) it goes on to (7,5)
                    "#.....#........#",
                    "#####.##########",
                    "#E.>..##########",
                    "################"])
    mp = compute_parts("1.1", t)
    assert [(p.word, sorted(p.reach), sorted(p.iced)) for p in mp.parts] == [("west part", [1], [1]), ("east part", [], [])]
    assert mp.part_of((2, 7)) == 0 and mp.pocket_exit("entrance", (1, 7)) and not mp.pocket_exit("entrance", (1, 2))


@pytest.mark.rom
def test_rom_icefall_lanes_slide_as_planned(adapter, tmp_path):
    """Terra T18978 to T18984 on Icefall Cave - B1F: "Walked 12 of 39 steps toward (10,14), then the way on from
    (14,13), where you stopped, was blocked". From the north part the only lane ends where it began."""
    _resume(adapter, tmp_path, "icefall_18977")
    assert adapter._reading[0].place == "Icefall Cave - B1F (north part)"
    r, o = _act(adapter, {"walk_to": [10, 14]})
    assert r.feedback == ("No way to (10,14) was found from here: that tile cannot be stood on, and no tile "
                          "next to it can be reached from here. (10,14) is in the south-east part of this place: no way you "
                          "have used reaches the south-east part.")
    r, o = _act(adapter, {"walk_to": [14, 3]}, {"button": "DOWN"})
    assert r.feedback == "Walked 8 steps to (14,3), then stepped onto the ice at (14,4) and slid down to (14,13)."
    assert "up (14,12) ice (stepping onto it slides you to (14,3))" in o.map_memory_text
    r, o = _act(adapter, {"walk_to": [12, 3]})
    assert "On the way the ice carried you from (14,13) to (14,3)." in r.feedback
    # through 1F's ice (16,9) into the south-east part, from where the item ball (10,14) is reached
    _act(adapter, {"walk_to": [16, 8]})
    r, o = _act(adapter, {"button": "DOWN"}, {"button": "UP"}, {"button": "DOWN"})
    assert r.feedback == ("Moved 1 step down, then 1 step up, then the ice at (16,9) broke and you fell into "
                          "Icefall Cave - B1F (south-east part).")
    assert "From the south-east part a walk leads into the north part over the ice, and none leads back." in o.explored_reach_text
    r, o = _act(adapter, {"walk_to": [10, 14]})
    assert r.feedback == ("Walked 17 steps to (11,14), next to (10,14), facing left. On the way the ice carried you from "
                          "(16,9) to (16,6), then from (16,6) to (19,6), then from (19,6) to (19,13), then from (19,13) "
                          "to (17,13).")


# ---- 69, 50: a fall through the ice is a way used ---------------------------------------------------------------------

@pytest.mark.rom
def test_rom_a_fall_through_the_ice_is_kept_and_gone_again(adapter, tmp_path):
    """Terra T18968 to T18977: "entered Icefall Cave - B1F (east part)", and afterwards "no way you have used reaches
    the east part"; other ice was tried for it more than ten times."""
    o = _resume(adapter, tmp_path, "icefall_18969")
    line = _line(o.explored_reach_text, "- thin ice (8,10)")
    assert line == ("- thin ice (8,10), in the middle part: dropped you into Icefall Cave - B1F (west part); 5 steps "
                    "from here to (8,10)")
    _act(adapter, {"walk_to": [8, 12]})
    r, o = _act(adapter, {"go_to": "Icefall Cave - B1F (west part)"})       # onto it, off it and on again
    assert r.feedback == "Walked 3 steps, then the ice at (8,10) broke and you fell into Icefall Cave - B1F (west part)."
    _act(adapter, {"walk_to": [12, 12]})
    r, o = _act(adapter, {"walk_to": [3, 14]})                               # over the thin ice (8,14): cracked now
    assert "dropped you into Icefall Cave - B1F (west part) twice; no way found from here" in o.explored_reach_text
    r, o = _act(adapter, {"go_to": "Icefall Cave - B1F (west part)"})
    assert r.feedback == ("No way was found from here to the thin ice (8,10), toward Icefall Cave - B1F (west part): the "
                          "only way found goes over the cracked ice at (8,14), and a walk does not step on it.")


# ---- 68, 73: an exit in a pocket the part cannot walk to --------------------------------------------------------------

@pytest.mark.rom
def test_rom_stairs_of_a_pocket_are_no_way_from_their_part(adapter, tmp_path):
    """Icefall Cave 1F's stairs (12,12) stand past ledges that are only jumped away from them, and Dotted Hole 1F's
    (13,5) likewise: go_to led to them from the part below (Terra T20500, T21542)."""
    o = _resume(adapter, tmp_path, "icefall_18969")
    assert _line(o.explored_reach_text, "- stairs or entrance (12,12)") == (
        "- stairs or entrance (12,12): you came in here from Icefall Cave - B1F (west part); 1 step from here to (12,13)")
    r, o = _act(adapter, {"go_to": "Icefall Cave - B1F"})                    # in the pocket it is the way
    assert r.feedback.startswith("Walked 1 step and entered Icefall Cave - B1F (west part).")
    _resume(adapter, tmp_path, "dotted_hole_21350")
    _act(adapter, {"choose": "RUN"})
    r, o = _act(adapter, {"go_to": "Dotted Hole - Sapphire Room"})           # not back up to 1F
    assert r.feedback == ("Walked 7 steps, then you fell through the hole at (6,1) into Dotted Hole - B2F. On the way to "
                          "Dotted Hole - Sapphire Room: next through Dotted Hole - B3F. Send the same go_to again to go on.")


# ---- 64: waterfalls ---------------------------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_a_waterfall_says_how_it_is_gone_up(adapter, tmp_path):
    """Terra T19773 to T19779 and T21953 to T21955: pushed back by the current the player faces down, and A, or the
    WATERFALL move, does nothing until a step UP brings them back (``IsPlayerSurfingNorth``)."""
    _resume(adapter, tmp_path, "icefall_entrance_22000")
    _act(adapter, {"button": "B"})
    r, o = _act(adapter, {"button": "UP"})
    assert r.blocked_note == ("A waterfall is at (15,20): you moved onto it and its current pushed you back. You face down "
                              "now, away from it. To go up it, move DOWN, then UP, then press A to use Waterfall.")
    r, o = _act(adapter, {"walk_to": [15, 13]})
    assert r.feedback == ("No way to (15,13) was found from here: a waterfall at (15,20) is in the way. To go up it, come "
                          "to it from below with a step UP, then press A to use Waterfall.")
    r, o = _act(adapter, {"go_to": "Icefall Cave - 1F (west part)"})
    assert "toward Icefall Cave - 1F (west part): a waterfall at (15,20) is in the way. To go up it" in r.feedback
    r, o = _act(adapter, {"button": "DOWN"}, {"button": "UP"}, {"button": "A"})
    assert r.feedback.endswith("then a yes/no question appeared.")
    r, o = _act(adapter, {"choose": "YES"})
    assert r.feedback.endswith("You went up the waterfall to (15,13).")
    r, o = _act(adapter, {"walk_to": [15, 22]})                               # and down it again
    assert r.feedback == "Walked 2 steps to (15,22). On the way you went down the waterfall at (15,14) to (15,21)."


# ---- 63: several places on one side -----------------------------------------------------------------------------------

def test_each_place_connected_on_a_side_is_found_by_its_range():
    from harness.gen3.parts import MapParts
    maps = {"3.1": MapParts("3.1", 30, 40), "3.2": MapParts("3.2", 24, 30)}
    mp = MapParts("3.9", 20, 100, connections={"left": (("3.1", 0), ("3.2", 50))})
    assert mp.across("left", (0, 10), maps.get) == ("3.1", (29, 10))
    assert mp.across("left", (0, 53), maps.get) == ("3.2", (23, 3))
    assert mp.across("left", (0, 45), maps.get) is None and mp.across("up", (3, 0), maps.get) is None


@pytest.mark.rom
def test_rom_water_path_leads_to_six_island(adapter, tmp_path):
    """Terra T20108 and T21777: "No way to Six Island (south part) is known from here", of an edge crossed 14 times."""
    o = _resume(adapter, tmp_path, "water_path_21776")
    assert "- west edge at y=52..53: leads to Six Island (south part), used 14 times;" in o.explored_reach_text
    assert "- west edge at y=89..91: leads to Ruin Valley, used 12 times;" in o.explored_reach_text
    r, o = _act(adapter, {"go_to": "Six Island (south part)"})
    assert r.feedback.startswith("The way toward Six Island (south part) goes on over the water at (17,84), next to you.")


# ---- 74: a boulder on the way out itself ------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_a_boulder_on_the_exit_mat_is_named(adapter, tmp_path):
    """Luna T47012 to T47100: "that tile can be stood on, but nothing on this map connects it", "things standing now in
    Victory Road - 1F shut off its exit mat (11,20)" and "no way found from here": no text named the boulder on it."""
    o = _resume(adapter, tmp_path, "vroad_47100")
    push = "Strength is in use: standing at (12,20), which a walk_to reaches from here, LEFT pushes it"
    assert _line(o.explored_reach_text, "- exit mat (11,20)").endswith(
        f"; the boulder stands on it now ({push}); no way found from here")
    r, o = _act(adapter, {"walk_to": [11, 20]})
    assert r.feedback == f"No way to (11,20) was found from here: a boulder at (11,20) is in the way; {push}."
    r, o = _act(adapter, {"go_to": "Route 23"})
    assert r.feedback == ("No way to Route 23 is known from here: on the ways you have used, the boulder at (11,20) in "
                          f"Victory Road - 1F stands in the way; {push}.")
    r, o = _act(adapter, {"walk_to": [12, 20]}, {"button": "LEFT"})
    r, o = _act(adapter, {"go_to": "Route 23"})
    assert o.location == "Route 23", r.feedback


# ---- 71: a side nobody sees -------------------------------------------------------------------------------------------

def test_a_closed_side_no_ground_shows_is_not_told_as_not_seen():
    """Terra T21137 to T22110 (Six Island): "Not seen yet: how far this place goes to the north and south (no way found
    from here)" of border rows past trees where no map connects."""
    from types import SimpleNamespace
    from harness.gen3.parts import MapParts, Part
    ex = Explorer()
    m = ex.maps["1.1"] = MapMemory("1.1", "Six Island", 40, 40, seen={(20, 20)}, stood={(20, 20)},
                                   edges={"left", "right"}, closed={"up", "left", "right"})
    reach = {(20, y): [(abs(y - 20), 3)] for y in range(15, 26)}
    ways = SimpleNamespace(tiles=reach, start=(20, 20), elevation=3, terrain=None, way=lambda t: None)
    middle = Part(0, frozenset(reach), "part")
    ex.parts = PartsBook.from_maps({"1.1": MapParts("1.1", 40, 40, (middle,), {t: 0 for t in reach})}, {})
    text = ex.text("1.1", 20, 20, ways)
    assert "Not seen yet: how far this place goes to the south (beyond anything a walk reaches here)." in text     # a map may connect
    north = Part(1, frozenset({(5, 4)}), "north part")                     # other ground that shows the north's end
    ex.parts = PartsBook.from_maps({"1.1": MapParts("1.1", 40, 40, (middle, north),
                                                    {**{t: 0 for t in reach}, (5, 4): 1})}, {})
    assert "goes to the north and south (beyond anything a walk reaches here" in ex.text("1.1", 20, 20, ways)
    m.closed = {"up", "down", "left", "right"}
    ex.parts = PartsBook.from_maps({"1.1": MapParts("1.1", 40, 40, (middle,), {t: 0 for t in reach})}, {})
    assert "Not seen yet" not in ex.text("1.1", 20, 20, ways)


# ---- 55: an edge ridden over ------------------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_an_edge_ridden_over_in_one_press_is_an_exit(adapter, tmp_path):
    """Terra T18031 to T18033, Route 17: the bicycle rides up over the north edge in one press, so no reading stands
    on the edge; the exit was never listed and the north "not seen yet" after four crossings."""
    o = _resume(adapter, tmp_path, "route17_18030")
    assert "- north edge" not in o.explored_reach_text
    _act(adapter, {"button": "UP"})
    r, o = _act(adapter, {"button": "RIGHT"}, {"button": "UP"})
    assert o.location.startswith("Route 16")
    assert _line(o.explored_reach_text, "- south edge").startswith("- south edge at x=")
    r, o = _act(adapter, {"button": "DOWN"})
    assert o.location.startswith("Route 17")
    assert "leads to Route 16 (south-west part)" in _line(o.explored_reach_text, "- north edge at x=5")
    assert "goes to the north" not in o.explored_reach_text


# ---- 59: a map's edge that no step crosses ------------------------------------------------------------------------------

def _edge_map(inside: str, outside: str):
    """Five columns of a place 20 rows high: its last row and the first of the next place."""
    from harness.gen3.tilemap import TileMap
    rows = (".....", inside, outside)
    return TileMap(left=0, top=18, player=(2, 18), facing="down", under=".", rows=rows, map_id=(3, 0), size=(5, 20))


def test_the_next_place_is_entered_only_where_a_step_is_open():
    """Qwen3.5 9B, Dec 13, T183 to T191 in Pallet Town: DOWN nine times at an edge closed on every column shown."""
    from harness.gen3.tilemap import _edge_lines
    start = "Row y20 is the next place, not this one"
    assert _edge_lines(_edge_map(".....", ".....")) == [
        start + ": a step from y19 to y20 enters it, and coordinates start again there."]
    assert _edge_lines(_edge_map("##..#", "#####".replace("#", "."))) == [
        start + ": a step from y19 to y20 enters it, and coordinates start again there."]
    assert _edge_lines(_edge_map(".....", ".#..#")) == [
        start + ": a step from y19 to y20 at x=0 and 2..3 enters it, and coordinates start again there."]
    assert _edge_lines(_edge_map(".....", "#####")) == [
        start + ", and coordinates start again there. On this screen no step from y19 to y20 is open."]
    assert _edge_lines(_edge_map("..~~.", "##~~#")) == [
        start + ", and coordinates start again there. On this screen no step from y19 to y20 is open on foot."]


# ---- 34 and 35: one tile told one way; ledges with their place ----------------------------------------------------------

def test_someone_who_stays_put_stands_on_the_tile_off_the_screen_too():
    """Terra T16601 and T16605, Route 4: the girl's tile (75,3) "can be stood on, but nothing on this map connects it"
    from afar, "cannot be stood on" near her."""
    from harness.gen3.pathfind import Body, why_no_way
    from tests.test_pathfind import TextTerrain
    rows = ["..#..", "..#..", "..#.."]
    t = TextTerrain(rows)
    assert why_no_way(t, (0, 1), 3, (4, 1)).reason == "closed_off"
    t.soft = (Body((4, 1), (4, 1), 3),)                        # one who walks about may have left it
    assert why_no_way(t, (0, 1), 3, (4, 1)).reason == "closed_off"
    t.soft = (Body((4, 1), (4, 1), 3, still=True),)
    far = why_no_way(t, (0, 1), 3, (4, 1))
    assert far.reason == "not_standable"
    t.soft, t.bodies = (), (Body((4, 1), (4, 1), 3),)
    assert far == why_no_way(t, (0, 1), 3, (4, 1))


def test_the_ledges_of_a_walk_that_changed_place_name_theirs():
    """Terra T16953: "Walked 15 steps and entered Route 5 (north part). ... jumped down the ledge at (20,36)", which is
    Cerulean City's."""
    from harness.gen3.actions import WalkRun, _ledge_sentences
    w = WalkRun(0, 0, (20, 39), ledges=[(20, 36, "down")], ledge_place="Cerulean City")
    other = WalkRun(0, 0, (5, 9), ledges=[(5, 5, "down"), (5, 7, "down")], ledge_place="Route 5")
    assert _ledge_sentences([w], "Cerulean City") == [
        "On the way you jumped down the ledge at (20,36): it can only be jumped down from above."]
    assert _ledge_sentences([w, other], "Route 5") == [
        "On the way you jumped down the ledge at (20,36) in Cerulean City: it can only be jumped down from above.",
        "On the way you jumped down the ledges at (5,5) and (5,7): a ledge can only be jumped down from above."]


# ---- 41 and 46: side stairs -------------------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_the_straight_lines_name_the_way_out_stood_on(adapter):
    """Every game's first stairs (2F to 1F of the player's house): standing on them, the straight lines said "left:
    blocked 1 step away (9,2)" beside "Next to you: ... left (9,2) way out" (80 of 300 E4B turns, Dec 13)."""
    from harness.gen3.scenarios import find_scenario
    adapter.start(find_scenario("S1"), 0)
    adapter.observe()
    _act(adapter, {"walk_to": [10, 2]})
    r, o = _act(adapter, {"go_to": "your house 2F"})
    assert o.location.endswith("2F"), r.feedback
    assert "left (9,2) way out (from the stairs you stand on)" in o.map_text
    assert "\nleft: the way out, from the stairs you stand on\n" in o.map_text


@pytest.mark.rom
def test_rom_stairs_on_another_level_say_where_they_are_entered_from(adapter, tmp_path):
    """Ornith 9B, Dec 13, T253 to T267, a Pokémon Center's side stairs (1,6): "on another level: you cannot step onto
    it from here", and not from where."""
    _resume(adapter, tmp_path, "center_250")
    _act(adapter, {"button": "B"})
    _act(adapter, {"walk_to": [1, 7]})
    r, o = _act(adapter, {"button": "UP"})
    note = "The tile at (1,6) is on another level: you cannot step onto it from here. Step onto it from (2,6) with LEFT."
    assert r.blocked_note == note
    _act(adapter, {"walk_to": [2, 6]})
    r, o = _act(adapter, {"button": "LEFT"})
    assert o.location.endswith("Pokémon Center 2F")


# ---- Elsewhere: nothing is nearest where no way is known ---------------------------------------------------------------

def test_places_no_known_way_leads_to_are_not_called_nearest():
    """Terra T21701 to T22081: "Elsewhere, nearest first: in Icefall Cave - B1F (east part) (not reached by any way you
    have used): 1 thing not checked; ..." on another island; not one of the 76 places had a known way."""
    from harness.gen3.explore import Exit, Person
    from harness.gen3.goal_menu import untried_candidates
    full = {"up", "down", "left", "right"}
    here = MapMemory("4.3", "Lab", 13, 13, seen={(1, 1)}, edges=set(full), visit=3)
    cave = MapMemory("1.2", "Cave", 12, 9, seen={(1, 1)}, edges=set(full), visit=2,
                     people={1: Person("item ball", "thing", 8, 4)})
    town = MapMemory("3.0", "Town", 24, 20, seen={(1, 1)}, edges=set(full), visit=1, people={1: Person("boy", "person", 8, 4)})
    ex = Explorer()
    ex.maps = {"4.3": here, "1.2": cave, "3.0": town}
    # Since WP7.89 another place no known way leads to is not near, and "Elsewhere" leaves it out; before, this read
    # "Elsewhere, no way there known yet (latest visited first): in Cave: 1 thing not checked; in Town: 1 person not
    # talked to." (none of them called nearest: WP7.78).
    line = ex.untried_text("4.3", 6, 12)
    assert line is None
    assert untried_candidates("Elsewhere, no way there known yet (latest visited first): in Cave: 1 thing not "
                              "checked; in Town: 1 person not talked to.", "Lab", "", True) == []
    here.exits = {(6, 12): Exit("mat", "down", used=True, leads_to="Town", leads_key="3.0")}
    assert ex.untried_text("4.3", 6, 12) == "Elsewhere, nearest first: in Town (through 1 exit): 1 person not talked to."
