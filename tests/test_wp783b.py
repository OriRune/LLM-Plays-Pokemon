"""Two faults of Luna's game of Dec 13, 2026, found by its coach (items 108 and 109): a walk that ends facing a boulder
pushed it without a word while Strength was in use, and a goal that gives its coordinate "on Victory Road - 1F" was tagged
and explained as Viridian City's. ``tests/fixtures/wp783b/`` is that game's checkpoint of turn 51950."""
import gzip
import shutil
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround
from harness.core.reply import _parse_item
from harness.gen3.explore import MapMemory, _unread_sign_lines, tied_place

FIX = Path(__file__).parent / "fixtures" / "wp783b"
GOAL = ("Reach Victory Road - 2F (west part) by pushing the 1F boulder onto the floor switch at (20,16) on "
        "Victory Road - 1F (south part)")


@pytest.fixture
def adapter(rom_path, tmp_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)
    state = tmp_path / "v.state"
    shutil.copy(FIX / "vroad_51950.state", state)
    Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / "vroad_51950.state.adapter.json.gz").read_bytes()))
    a.resume(state, keep_memory=True)
    a.observe()
    return a


def _act(adapter, *actions):
    items = [y for i, x in enumerate(actions) for y in _parse_item(x, i, pathfinder=True, menu_choice=True)]
    return adapter.act(items, auto_advance_text=True, walk_around=WalkAround()).feedback


def _boulder(adapter):
    return "a boulder (7,18)" in adapter.observe().map_memory_text


@pytest.mark.rom
def test_a_walk_that_ends_facing_a_boulder_only_turns(adapter):
    _act(adapter, {"walk_to": [7, 18]}, {"button": "A"})
    assert "you can move again" in _act(adapter, {"choose": "YES"})        # Strength is in use now
    for _ in range(12):
        if adapter.observe().mode == "battle":
            _act(adapter, {"choose": "RUN"})
            continue
        said = _act(adapter, {"walk_to": [10, 19]})
        if adapter.observe().mode == "battle" or "(10,19)" not in said:
            continue
        said = _act(adapter, {"walk_to": [7, 18]})
        if adapter.observe().mode != "battle":
            break
    assert "to (7,19), next to (7,18), facing up" in said and _boulder(adapter)
    assert _act(adapter, {"button": "UP"}).startswith(
        "Pushed the boulder from (7,18) to (7,17), and you stayed at (7,19).")


@pytest.mark.rom
def test_a_direction_after_a_choose_waits_for_the_text(adapter):
    """Item 112: the DOWN of T53060 was spent on "VENUSAUR used STRENGTH!" and the walk after it ran."""
    _act(adapter, {"walk_to": [7, 18]}, {"button": "A"})
    said = _act(adapter, {"choose": "YES"}, {"button": "UP", "count": 1})
    assert said.startswith("Answered YES, then the text was advanced for you (2 boxes), then pushed the boulder from (7,18) "
                           "to (7,17)"), said
    assert "did nothing" not in said


@pytest.mark.rom
def test_the_place_named_after_a_coordinate_is_the_goals(adapter):
    assert adapter.place_of(GOAL) == "Victory Road - 1F"
    note = adapter.spot_of(GOAL, about="Viridian City", written="Viridian City", reach=True)
    assert note is not None and "Viridian" not in note


@pytest.mark.rom
def test_a_note_that_only_mentions_another_place_is_about_this_one(adapter):
    here = "Victory Road - 1F"
    for text in ("Leaving for Route 23 resets moved boulders; the switch at (20,16) is unpressed and the passage at "
                 "(12,14–15) is closed.",
                 "The entrance boulder reset after leaving for Route 23; the switch at (20,16) is still unpressed."):
        note = adapter.spot_of(text, about=None, written=here, reach=True)
        assert note.startswith("Here in Victory Road - 1F, (20,16)") and "Route 23" not in note
    # a tile of the other place that was seen there is still that place's
    note = adapter.spot_of("Route 23's way to the cave is at (6,36).", about=None, written=here, reach=True)
    assert note.startswith("In Route 23, (6,36)")


def test_tied_place():
    maps = [MapMemory("1.39", "Victory Road - 1F", 48, 25), MapMemory("1.40", "Victory Road - 2F", 48, 25),
            MapMemory("3.1", "Viridian City", 48, 40), MapMemory("3.22", "Route 4", 108, 20)]
    name = lambda text: (m := tied_place(text, maps)) and m.name  # noqa: E731
    assert name(GOAL) == "Victory Road - 1F"
    assert name("Read the sign at (20,16) in Viridian City, then go to Route 4") == "Viridian City"
    assert name("Navigate to the ladder at (5,10) to reach the exit to Route 4") is None
    assert name("In Route 4, go to (5,10)") is None
    assert name("From (5,10) in Route 4 to (3,3) in Viridian City") is None


def test_the_signs_not_read_yet_are_named_where_they_stand():
    """Item 117: Terra went to Pewter City three times for "2 signs not read" and was never told which (T27531)."""
    m = MapMemory("3.2", "Pewter City", 48, 40)
    m.sign_tiles = {(15, 25): 0, (16, 25): 0, (11, 16): 1234, (31, 25): 99}
    m.signs = {(31, 25): "PEWTER CITY A Stone Gray City"}
    assert _unread_sign_lines(m, 30, 20) == ["Signs seen here and not read yet, nearest first: (15..16,25); (11,16)."]
    m.signs.update({(15, 25): "POKéMON CENTER", (11, 16): "GYM"})
    assert _unread_sign_lines(m, 30, 20) == []


# ---- items 120 to 122 (Dec 14, 2026) ---------------------------------------------------------------------------------

ROUTE_GOAL = ("Find a reliable route from Route 22 - North Entrance through Route 23 to Victory Road - 3F, then press the "
              "floor switch at (7,7) in the north part")


def test_of_several_places_the_one_named_before_the_coordinate():
    """Item 122: Luna's T55234 goal read "(In Route 22 - North Entrance, (7,7) is ground you have walked on.)"."""
    from harness.gen3.explore import Explorer, _named_before, _named_in
    ex = Explorer()
    for m in (MapMemory("28.0", "Route 22 - North Entrance", 15, 11), MapMemory("3.42", "Route 23", 24, 160),
              MapMemory("1.41", "Victory Road - 3F", 48, 22), MapMemory("3.22", "Route 4", 108, 20)):
        ex.maps[m.key] = m
    for here in ("28.0", "3.42", "1.41", "3.22"):
        assert ex.place_of(here, ROUTE_GOAL) == "Victory Road - 3F"
    before = lambda text: (m := _named_before(text, _named_in(text, ex.maps.values()))) and m.name  # noqa: E731
    assert before("Take the ladder at (5,10) to reach Route 4 and Route 23") is None    # none named before it
    assert before("Go from Route 4 to Route 22 - North Entrance and stand at (40,7)") is None    # outside it


def test_a_part_stood_in_that_the_ways_no_longer_reach_is_said_as_such():
    """Item 121: Victory Road - 3F "not reached by any way you have used", 83 turns after Luna stood there."""
    from harness.core.prompt import _UNREACHED
    from harness.gen3.explore import BEEN_THERE
    from tests.test_parts import _memory
    ex = _memory()
    ex._last = ("1.2", 3, 2)
    assert "(1,9); not reached by any way you have used)" in ex.text("1.2", 3, 2)
    south = ex.parts.of("1.3").parts[ex.parts.of("1.3").exit_part("entrance", (1, 9))]
    ex.maps["1.3"].stood.add(min(south.tiles))
    assert f"(1,9); {BEEN_THERE})" in ex.text("1.2", 3, 2)
    assert any(w in BEEN_THERE for w in _UNREACHED)          # the core's line about walks still sees it


def test_water_under_a_surfer_is_not_called_open_ground():
    """Item 120: "(12,118) and (12,117) are open ground" on Route 23, the second one water (Luna T55204)."""
    from dataclasses import replace
    from harness.gen3.spots import Spotter, spot_text
    from tests.test_spots import town_and_room
    ex, tm = town_and_room()
    key = f"{tm.map_id[0]}.{tm.map_id[1]}"
    opens = [(tm.left + i, tm.top + j) for j, r in enumerate(tm.rows) for i, c in enumerate(r) if c == "."]
    x, y = next(t for t in opens if t not in ex.maps[key].stood and t not in tm.switches)
    said = lambda t: spot_text(f"Go over ({x},{y})", Spotter(ex, key, t))  # noqa: E731
    assert "open ground" in said(tm)
    assert f"({x},{y}) is water you can surf on" in said(replace(tm, surfing=True, swims=frozenset({(x, y)})))


@pytest.mark.rom
def test_rom_a_message_that_closes_by_itself_is_a_conversation(rom_path):
    """Item 123: Terra (T28384, T28460, T28653, T29044) pressed A at the Jigglypuff of Pewter City's Pokémon Center, whose
    script closes its own message: "Nothing to interact with", "not talked to yet", and the goal menu sent it back."""
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    from types import SimpleNamespace
    from harness.core.interfaces import Button, Press
    a = Gen3Adapter(MgbaBridge(rom_path))
    a.start(SimpleNamespace(state_path=FIX.parent / "spoke" / "pewter_center_jigglypuff.state"), 0)
    assert "Jigglypuff (2,2) not talked to yet" in a.observe().explored_text
    for n in range(1, 5):
        r = a.act([Press(Button.A)], auto_advance_text=True)
        assert r.feedback.startswith('Pressed A: a message from the Jigglypuff "JIGGLYPUFF" at (2,2) appeared and closed '
                                     "by itself."), r.feedback
        assert r.seen_text and "Puu pupuu!" in r.seen_text[0]
        assert "Nothing to interact with" not in (r.blocked_note or "")
        assert ("said the same as the last 3 times" in (r.blocked_note or "")) == (n == 4)
    text = a.observe().explored_text
    assert 'talked to 4 times, said "Puu pupuu!"' in text and "not talked to yet" not in text.split("Jigglypuff")[1][:60]
    # an A at nothing still says so, and an ordinary conversation is counted once
    r = a.act([Press(Button.RIGHT), Press(Button.A)], auto_advance_text=True)
    assert "closed by itself" not in r.feedback


@pytest.mark.rom
def test_the_tile_stood_on_is_named_a_floor_switch(adapter):
    """Item 128: Luna stood on Victory Road 1F's switch and was told "(open ground)" (T55574)."""
    from types import SimpleNamespace
    from harness.gen3 import tilemap
    tm = tilemap.read_tilemap(adapter.bridge, adapter.profile)
    seen = SimpleNamespace(under=tilemap.OPEN, player=tm.player, switches=frozenset({tm.player}), press={}, stairs=())
    old, tilemap.read_tilemap = tilemap.read_tilemap, lambda *a, **k: seen
    try:
        assert tilemap.underfoot_words(adapter.bridge, adapter.profile) == "a floor switch"
        seen.switches = frozenset()
        assert tilemap.underfoot_words(adapter.bridge, adapter.profile) == "open ground"
    finally:
        tilemap.read_tilemap = old


@pytest.mark.rom
def test_a_choose_is_not_to_be_sent_again_where_there_is_no_menu(adapter):
    """Item 127: START closed the menu and "send it again now that you can move" was said of a choose (T55620)."""
    _act(adapter, {"button": "START"})
    said = _act(adapter, {"button": "START"}, {"choose": "POKéMON"})
    assert "The menu closed after START, so the action you sent after it was not run." in said, said
    _act(adapter, {"button": "START"})
    said = _act(adapter, {"button": "START"}, {"walk_to": [7, 19]})
    assert "was not run: send it again now that you can move." in said, said
