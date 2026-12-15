"""The Pokédex's pages told apart and read in full, and a map edge crossed where one can stand past it (WP7.84).

The ROM tests resume fixtures of ``tools/build_wp784_fixtures.py`` (``tests/fixtures/wp784/``, Terra's games of Dec 13,
2026). Terra spent about 70 turns in the Pokédex looking for where Entei was: the data page and the AREA page both
read "POKéDEX page: ENTEI" and A between them "Nothing changed after A"."""
import gzip
import shutil
import struct
from pathlib import Path

import pytest

from harness.core.interfaces import GoTo, WalkAround, WalkTo
from harness.core.reply import _parse_item
from harness.gen3 import pathfind, pokedex
from harness.gen3.actions import choose_exit, match_choice
from harness.gen3.mode import Choice
from harness.gen3.places import Link
from tests.test_pathfind import TextTerrain

FIX = Path(__file__).resolve().parent / "fixtures" / "wp784"


@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


@pytest.fixture
def play(bridge, tmp_path):
    """``play(fixture)`` -> (act, adapter): ``act(*items)`` gives the feedback, ``act.text`` the text on screen."""
    def start(name, menu_choice=True):
        from harness.gen3.adapter import Gen3Adapter
        adapter = Gen3Adapter(bridge, map_style="rays", menu_choice=menu_choice)
        state = tmp_path / f"{name}.state"
        shutil.copy(FIX / f"{name}.state", state)
        Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / f"{name}.state.adapter.json.gz").read_bytes()))
        adapter.resume(state, keep_memory=True)

        def act(*items):
            parsed = []
            for i, x in enumerate(items):
                if isinstance(x, str):
                    x = {"choose": x[1:]} if x.startswith("@") else {"button": x, "count": 1}
                parsed += [x] if not isinstance(x, dict) else _parse_item(x, i, pathfinder=True, menu_choice=True)
            act.result = adapter.act(parsed, auto_advance_text=True, walk_around=WalkAround())
            act.obs = adapter.observe()
            act.text = act.obs.dialog_text
            return act.result.feedback
        act.obs = adapter.observe()
        act.text = act.obs.dialog_text
        return act, adapter
    return start


# ---- the numbers on the data page ------------------------------------------------------------------------------------

@pytest.mark.parametrize("decimetres, words", [(7, "2'04\""), (3, "1'00\""), (2, "0'08\""), (21, "6'11\""), (9, "2'11\"")])
def test_heights_as_drawn(decimetres, words):
    assert pokedex.height_words(decimetres) == words


@pytest.mark.parametrize("hectograms, words", [(69, "15.2 lbs."), (29, "6.4 lbs."), (4600, "1014.1 lbs."), (8, "1.8 lbs.")])
def test_weights_as_drawn(hectograms, words):
    assert pokedex.weight_words(hectograms) == words


def test_every_area_has_a_map_section():
    assert len(pokedex.AREA_SECTIONS) == pokedex.NUM_DEX_AREAS and pokedex.AREA_SECTIONS[0] is None
    assert all(88 <= s <= 185 for s in pokedex.AREA_SECTIONS[1:])


def test_only_a_whole_name_means_an_entry_of_the_list():
    choices = [Choice("No. 150 MEWTWO", "caught", names=("MEWTWO", "MEWTWO (caught)", "No. 150", "150")),
               Choice("No. 151 -----", names=()), Choice("No. 152 CHIKORITA", names=("CHIKORITA", "No. 152", "152"))]
    for name in ("mewtwo", "150", "No. 150", "No. 150 MEWTWO"):
        assert match_choice(choices, name) == ("found", [0])
    for name in ("MEW", "15", "-----", "No. 151 -----", "151", "CHIKO"):
        assert match_choice(choices, name)[0] == "unknown"


# ---- the pages -------------------------------------------------------------------------------------------------------

DATA = ("POKéDEX data page: No. 244 ENTEI\n??????????? POKéMON\nHT ??'??\"\nWT ????.? lbs.\n"
        "START: CRY. A: NEXT DATA (its AREA page). B: CANCEL (back to the list). "
        "UP and DOWN turn to the Pokémon seen before and after it.")
AREA = ("POKéDEX AREA page: No. 244 ENTEI\nMarked on the map: ROUTE 12\n"
        "START: CRY. A: CANCEL (back to the list). B: PREVIOUS DATA (the data page).")


@pytest.mark.rom
def test_rom_the_data_page_and_the_area_page_read_apart(play):
    """T26950 to T26953: A and B between the two pages had been "Nothing changed"."""
    act, _ = play("entei_26950")
    assert act.text == DATA
    assert act("A") == "Pressed A: the AREA page of No. 244 ENTEI is shown now."
    assert act.text == AREA                              # the mark as the frame shows it, and not a word on why
    assert act("B") == "Pressed B: went back to the data page of No. 244 ENTEI."
    assert act.text == DATA
    assert act("UP") == "Pressed UP: the data page of No. 235 SMEARGLE is shown now."
    assert act("DOWN", "A", "A") == ("Pressed DOWN, A x2: the data page of No. 244 ENTEI is shown now, then the AREA page "
                                     "of No. 244 ENTEI is shown now, then went back to the Pokémon list, cursor on "
                                     "No. 244 ENTEI.")
    assert act.text.startswith("POKéDEX\n(more above)\n  No. 236 -----\n")


@pytest.mark.rom
def test_rom_a_caught_species_shows_its_data_and_type(play):
    act, _ = play("entei_26950")
    act("B")
    act("@PIDGEY")
    assert act.text.startswith("POKéDEX data page: No. 016 PIDGEY\nTINY POKéMON\nHT 1'00\"\nWT 4.0 lbs.\n"
                               "Does not like to fight. It hides in\ntall grass and so on, foraging for food\n"
                               "such as small bugs.\nSTART: CRY.")
    act("A")
    assert act.text.startswith("POKéDEX AREA page: No. 016 PIDGEY\nType: NORMAL/FLYING\nMarked on the map: ")


#: kind of mark (``MARKER_TILES``) -> its size in pixels (``sSubsprites``)
SIZES = {0: (8, 8), 1: (16, 8), 3: (8, 16), 5: (32, 16), 13: (16, 32), 21: (32, 16), 29: (16, 32)}


@pytest.mark.rom
@pytest.mark.parametrize("name, places", [
    ("ENTEI", ["ROUTE 12"]),                                        # a roamer: only where its mark is
    ("MEWTWO", []),                                                 # AREA UNKNOWN
    ("DELIBIRD", ["ICEFALL CAVE"]),                                 # only on the Sevii Islands
    ("GRAVELER", ["CERULEAN CAVE", "ROCK TUNNEL", "MT. EMBER", "KINDLE ROAD"]),
    ("PIDGEY", ["BERRY FOREST", "BOND BRIDGE", "FIVE ISLE MEADOW", *(f"ROUTE {n}" for n in (
        1, 2, 3, 5, 6, 7, 8, 12, 13, 14, 15, 24, 25))]),
])
def test_rom_the_places_are_the_red_marks_of_the_picture(play, bridge, name, places):
    """Every place named has red under its mark, and no red is left outside the named marks."""
    act, adapter = play("entei_26950")
    act("B")
    act(f"@{name}")
    act("A")
    line = act.text.split("\n")[-2]
    assert line == ("Marked on the map: " + ", ".join(places) if places else "AREA UNKNOWN")
    profile = adapter.profile
    table = bridge.read_range(profile.symbol("sAreaMarkers"), 4 * pokedex.NUM_DEX_AREAS)
    names = [None] + [pokedex.gtext.decode(bridge.read_range(bridge.read32(
        profile.symbol("sMapNames") + 4 * (s - pokedex.MAPSEC_KANTO_START)), 24).split(b"\xff")[0])
        for s in pokedex.AREA_SECTIONS[1:]]
    pixels = bridge.frame().convert("RGB").load()
    red = {(x, y) for x in range(104, 240) for y in range(20, 140)
           if pixels[x, y][0] > 200 and pixels[x, y][0] - pixels[x, y][1] > 70}
    marked = set()
    for place in places:
        kind, x, y = struct.unpack_from("<3b", table, 4 * names.index(place))
        w, h = SIZES[pokedex.MARKER_TILES[kind]]
        mark = {(104 + x + i, 32 + y + j) for i in range(w) for j in range(h)}
        assert len(mark & red) >= 8, place
        marked |= mark
    assert not red - marked


# ---- the lists -------------------------------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_the_list_shows_numbers_and_takes_any_seen_name(play):
    """T27018 to T27054: "Could not choose "ENTEI" because this screen's entries cannot be chosen by name"."""
    act, _ = play("entei_26950")
    act("B")
    assert act.text == ("POKéDEX\n(more above)\n" + "".join(f"  No. {n} -----\n" for n in range(236, 244))
                        + "> No. 244 ENTEI\nLEFT and RIGHT move 9 entries. B goes back. A Pokémon you have seen can be chosen "
                          "by its name, also one further up or down this list.\nSend {\"choose\": \"ENTEI\"} to pick one.")
    assert act("LEFT") == "Pressed LEFT: cursor is now on No. 235 SMEARGLE."
    assert act("RIGHT") == "Pressed RIGHT: cursor is now on No. 244 ENTEI."
    assert act("B") == "Pressed B: went back to the table of contents, cursor on NUMERICAL MODE: NATIONAL."
    # from the contents to the AREA page in one reply
    assert act("@NUMERICAL MODE: NATIONAL", "@ENTEI", "A") == (
        "Chose NUMERICAL MODE: NATIONAL: the Pokémon list opened, then chose No. 244 ENTEI: the data page of "
        "No. 244 ENTEI opened, then the AREA page of No. 244 ENTEI is shown now.")
    assert act.text == AREA
    assert act("@MEWTWO").startswith("Could not choose \"MEWTWO\" because there is nothing to choose on this screen")
    act("A")
    assert act("@MEW").startswith('"MEW" is not an entry of this menu, so nothing was chosen. The entries are: the '
                                  "Pokémon this list names, by their whole names")
    assert act("@003") == "Chose No. 003 VENUSAUR: the data page of No. 003 VENUSAUR opened."
    assert act.result.details["chooses"][0]["presses"] == 34        # 26 pages of nine entries, 7 entries, A


@pytest.mark.rom
def test_rom_with_buttons_the_list_says_its_keys(play):
    act, _ = play("entei_26950", menu_choice=False)
    act("B")
    assert act.text.endswith("> No. 244 ENTEI\nLEFT and RIGHT move 9 entries. A opens the page of the Pokémon under the "
                             "cursor, if you have seen it. B goes back.")


@pytest.mark.rom
def test_rom_a_habitats_page_has_text_and_its_pokemon_can_be_chosen(play):
    act, _ = play("entei_26950")
    act("B", "B")
    assert act("@Mountain POKéMON") == ("Chose Mountain POKéMON: the habitat page opened: Mountain POKéMON, PAGE 1/10.")
    assert act.text.startswith("POKéDEX habitat page: Mountain POKéMON, PAGE 1/10\n> No. 074 GEODUDE (caught)\n"
                               "  No. 075 GRAVELER\n  No. 076 GOLEM\n")
    assert act("@GOLEM").endswith("the data page of No. 076 GOLEM opened.")
    assert "B: CANCEL (back to the habitat's page)." in act.text and "UP and DOWN" not in act.text
    act("B")
    assert act("RIGHT").startswith("Pressed RIGHT: the page shown is now Mountain POKéMON, PAGE 2/10, cursor on ")
    act("LEFT", "LEFT", "LEFT")
    assert act("LEFT") == "Pressed LEFT: went back to the table of contents, cursor on Mountain POKéMON."
    act("B")
    assert act("@POKéDEX") == "Chose POKéDEX: the Pokédex opened."


# ---- item 115: an edge crossed where the player can stand past it -----------------------------------------------------

class _Edge(TextTerrain):
    """The top edge with water past the tiles in ``shut``."""
    shut = frozenset()

    def crosses(self, tile, side, elevation):
        return tile not in self.shut


def test_an_edge_tile_with_ground_past_it_is_walked_to_before_a_nearer_one():
    t = _Edge(["....",
               "...@"])
    link = Link("0.0", "1.0", "edge", "up", ((1, 0), (2, 0), (3, 0)), "north edge at x=1..3")
    ways = pathfind.Distances(t, t.start(), 3)
    assert choose_exit(t, t.start(), 3, [(1, link)])[1:] == (1, link, (3, 0))
    assert ways.edge_way(link.tiles, "up") == pathfind.Way(1, (3, 0))
    t.shut = {(3, 0)}
    assert choose_exit(t, t.start(), 3, [(1, link)])[1:] == (2, link, (2, 0))
    assert ways.edge_way(link.tiles, "up") == pathfind.Way(2, (2, 0))
    t.shut = {(1, 0), (2, 0), (3, 0)}                    # only water: the nearest, as before
    assert choose_exit(t, t.start(), 3, [(1, link)])[1:] == (1, link, (3, 0))
    assert ways.edge_way(link.tiles, "up") == pathfind.Way(1, (3, 0))


@pytest.mark.rom
def test_rom_cinnabar_islands_north_edge(play, bridge):
    """T26362 and T26494: "Walked 19 of 20 steps ... the way on from (14,0), where you stopped, was blocked.\""""
    act, adapter = play("cinnabar_26362")
    t = pathfind.read_terrain(bridge, adapter.profile)
    assert [t.crosses((x, 0), "up", 3) for x in (12, 13, 14)] == [True, True, False]
    assert t.crosses((14, 0), "up", 1) is False and t.tile(14, -1, 3)[0] == pathfind.BLOCKED       # off the map, as before
    surf = pathfind.with_surf(t)
    assert surf.crosses((14, 0), "up", 1) and not surf.crosses((14, 0), "up", 3)
    assert act(WalkTo(20, 5)) == "Walked 11 steps to (20,5)."
    assert "Route 21 - South (through the north edge at x=12..14, 12 steps from here to (13,0)" in act.obs.target_text
    assert "north edge at x=12..14: leads to Route 21 - South, used 9 times; 12 steps from here to (13,0)" \
        in act.obs.explored_reach_text
    assert act(GoTo("Route 21 - South")) == "Walked 13 steps and entered Route 21 - South."


@pytest.mark.rom
def test_rom_cinnabar_islands_north_edge_from_the_water(play):
    act, _ = play("cinnabar_26362")
    act(WalkTo(23, 10))
    act("A")
    act("@YES")
    assert act(GoTo("Route 21 - South")) == \
        "Walked 21 steps and entered Route 21 - South. You got out of the water and are on foot."
