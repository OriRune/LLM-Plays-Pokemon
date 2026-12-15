"""Places and sides nobody can reach or see any more are named no more (WP7.83, items 103 to 107).

The ROM tests resume fixtures of ``tools/build_wp783_fixtures.py`` (``tests/fixtures/wp783/``, Terra's game of Dec 13,
2026); the actions are the model's own or what a player would try there."""
import gzip
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import WalkAround
from harness.core.reply import _parse_item
from harness.gen3.explore import _drop_stop

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "wp783"
TOWN = "3.5"                              # Vermilion City
PIER = ((22, 33), (23, 33))               # where the sailor stops everybody
SHIP_ROOM = "S.S. Anne - B1F Room 4"


@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


@pytest.fixture
def play(bridge, tmp_path):
    """``play(fixture)`` -> (adapter, observation), with no memory but the fixture's."""
    def start(name):
        from harness.gen3.adapter import Gen3Adapter
        adapter = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
        state = tmp_path / f"{name}.state"
        shutil.copy(FIX / f"{name}.state", state)
        Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / f"{name}.state.adapter.json.gz").read_bytes()))
        adapter.resume(state, keep_memory=True)
        return adapter, adapter.observe()
    return start


def _act(adapter, *actions):
    items = [y for i, x in enumerate(actions) for y in _parse_item(
        x, i, pathfinder=True, menu_choice=True, explore=True, naming=True, turn_action=True)]
    return adapter.act(items, auto_advance_text=True, walk_around=WalkAround()), adapter.observe()


def _prompt(o):
    return "\n".join(x or "" for x in (o.target_text, o.untried_reach_text, o.untried_text))


# ---- 103: a stop that turns everybody back as the story stands -------------------------------------------------------

@pytest.mark.rom
@pytest.mark.parametrize("state, pier, gym", [
    ("states/firered/s5_viridian_pokedex.state", True, True),        # no S.S. Ticket: sent back up the pier
    ("states/bench/v1_find_the_captain.state", False, True),         # the ship in harbour, the ticket in the bag
    ("tests/fixtures/wp783/ship_25973.state", True, False),          # the ship has sailed, the Gym is open
])
def test_rom_which_stops_turn_everybody_back_now(bridge, state, pier, gym):
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.stopwatch import StopReader
    adapter = Gen3Adapter(bridge)
    bridge.load_state(ROOT / state)
    closed = StopReader(bridge, adapter.profile, adapter._flags).closed
    for x, y in PIER:
        assert closed(TOWN, (x, y)) == (frozenset({(x, y - 1)}) if pier else None)
    assert closed("3.1", (36, 11)) == (frozenset({(36, 13)}) if gym else None)      # the Viridian Gym's door
    assert closed(TOWN, (22, 20)) is None                                           # nothing there


@pytest.mark.rom
def test_rom_the_ship_that_sailed_is_not_elsewhere(play, monkeypatch):
    monkeypatch.setattr("harness.gen3.explore.NEAR_EXITS", 10 ** 6)   # WP7.89: far places named, as when written
    adapter, o = play("ship_25973")
    ex = adapter.explorer
    assert o.location.startswith("Vermilion City") and any("S.S. Anne" in (m.name or "") for m in ex.maps.values())
    assert set(PIER) <= set(ex.shut_stops[TOWN])
    assert "S.S. Anne" not in _prompt(o) and "Elsewhere, nearest first: " in o.untried_reach_text
    r, o = _act(adapter, {"go_to": SHIP_ROOM})
    assert r.feedback.startswith(f"No way to {SHIP_ROOM} is known from here: the way there was stopped at (22,33) in "
                                 'Vermilion City by "Ah, you have a RAINBOW PASS." (')
    assert adapter.spot_of(f"Explore the unseen north of {SHIP_ROOM}", reach=True).startswith(
        f'The way to {SHIP_ROOM} was stopped at (22,33) in Vermilion City by "Ah, you have a RAINBOW PASS." (')
    assert adapter.spot_of("Explore the unseen north of Vermilion City", reach=True) is None
    assert adapter.spot_of(f"Explore the unseen north of {SHIP_ROOM}") is None       # the planner's words are not shown


@pytest.mark.rom
def test_rom_one_meeting_shuts_the_pier_and_the_ferry_still_sails(play):
    """With the stop out of the memory, as older versions lost it at every change of the story and every sailing."""
    adapter, _ = play("ship_25973")
    ex = adapter.explorer
    town = ex.maps[TOWN]
    for tile in list(town.stops):
        _drop_stop(town, tile)
    adapter.observe()
    r, o = _act(adapter, {"go_to": SHIP_ROOM})                # never stopped as far as it knows: it walks there
    assert "toward S.S. Anne - Exterior" in r.feedback and "now a question is waiting" in r.feedback
    r, o = _act(adapter, {"choose": "EXIT"})
    assert set(PIER) <= set(ex.shut_stops[TOWN]) and town.stop_info[(22, 33)].times == 1
    assert "S.S. Anne" not in _prompt(o)
    r, o = _act(adapter, {"walk_to": [23, 34]})               # the sailor can still be gone to
    assert "now a question is waiting" in r.feedback
    r, o = _act(adapter, {"choose": "ONE ISLAND"})
    assert o.location.startswith("One Island") and set(PIER) <= set(town.stops)
    assert "S.S. Anne" not in _prompt(o)


@pytest.mark.rom
def test_rom_a_change_of_the_story_does_not_open_the_pier(play):
    adapter, _ = play("ship_25973")
    from harness.gen3.stopwatch import StopReader
    ex = adapter.explorer
    reader = ex._watch = StopReader(adapter.bridge, adapter.profile, adapter._flags)
    ex._check_stops(story_moved=True)
    assert set(PIER) <= set(ex.maps[TOWN].stops)
    ex._watch, ex.shut_stops = reader.__call__, {}             # a reader that cannot tell: the older rule
    ex._check_stops(story_moved=True)
    assert not set(PIER) & set(ex.maps[TOWN].stops)


# ---- 104: sides no tile one can stop on shows ------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_reach_saved_before_the_slope_was_known_is_cleaned(play):
    adapter, o = play("slope_25254")
    ex = adapter.explorer
    route = ex.maps["3.35"]                                   # Route 17
    closed = ex.parts.no_stop("3.35")
    assert len(closed) > 2000 and not (set(route.reach) & closed) - set(route.stood)
    assert not any(f"In Route {n}" in (o.target_text or "") for n in (17, 18)), o.target_text
    r, _ = _act(adapter, {"go_to": "Vermilion City (west part)"})
    assert "Fly" not in r.feedback                             # item 107


# ---- 105: a side with nothing on it ----------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_a_side_of_walls_is_not_left_to_see(play, monkeypatch):
    """The roof's last row, y 13, is a wall under four rows of wall: seen from y 8 only, and nothing is there."""
    monkeypatch.setattr("harness.gen3.explore.NEAR_EXITS", 10 ** 6)   # WP7.89: far places named, as when written
    adapter, o = play("ship_25973")
    ex = adapter.explorer
    roof = ex.maps["10.5"]
    assert roof.height == 14 and max(y for _, y in roof.seen) == 12 and "down" not in roof.edges
    assert max(y for _, y in ex.parts.anything("10.5")) < 12
    assert ex.blank_sides(roof) >= {"down"}
    assert "Department Store Roof" not in o.untried_reach_text
    roof.seen.discard((5, 4))                    # with anything of the place unseen, every side is named as before
    assert ex.blank_sides(roof) == set() and "down" not in ex.unseeable(roof)


# ---- 106: where the act began ----------------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_where_you_started_is_where_the_act_began(play):
    adapter, _ = play("ride_25928")
    r, o = _act(adapter, {"button": "LEFT", "count": 3}, {"button": "UP", "count": 1})
    assert "Moved 3 steps left, then rode up the slope to (2,62)" in r.feedback
    assert "carried you down to (2,136)." in r.feedback and "where you started" not in r.feedback
    r, o = _act(adapter, {"button": "UP", "count": 1})
    assert "carried you down to (2,136), where you started" in r.feedback


# ---- the causes a replayed prompt is explained by --------------------------------------------------------------------

def test_the_new_words_have_named_causes():
    from tools.continue_from import Difference, explain
    ship = "Elsewhere, nearest first: in S.S. Anne - B1F Room 4 (through 9 exits): the north not seen; "
    roof = "in Celadon City - Department Store Roof (through 11 exits): the sign at (14,3) not read"
    gym = "in Pewter City (through 12 exits): 4 signs not read"
    for section, old, new, cause in (
            ("nudge", ship + roof + ", the south not seen; and 38 more places.",
             f"Elsewhere, nearest first: {roof}; {gym}; and 35 more places.", "less_left"),
            ("nudge", ship, f"Elsewhere, nearest first: {roof};", "less_left"),
            ("nudge", f"{gym}; and 38 more places.", "in Cave (through 2 exits): 1 thing not checked; and 35 more places.", None),
            ("explored", "Not seen yet: how far this place goes to the north and south.",
             "Not seen yet: how far this place goes to the north.", "blank_side"),
            ("nudge", "How far this place goes to the north has not been seen.", "", "blank_side"),
            ("nudge", "How far this place goes to the north has not been seen.",
             "How far this place goes to the west has not been seen.", None),
            ("goals", "", f'     (The way to {SHIP_ROOM} was stopped at (22,33) in Vermilion City by "Ah, you have a '
             'RAINBOW PASS." (3 times, last 12 turns ago).)', "shut_goal"),
            ("explored", "Nothing left here. In Route 17 (4 exits away): the west side has not been seen.",
             "Nothing left here. In Route 16 (3 exits away): ground not walked near (2,19).", "sea_target"),
            ("history", "then the slope carried you down to (2,136), where you started.",
             "then the slope carried you down to (2,136).", "act_start")):
        assert explain([Difference(section, old, new)])[0].cause == cause, (section, old)


def test_where_you_started_needs_the_acts_first_tile():
    from harness.gen3.actions import _Seg, _started_there
    at = lambda x: SimpleNamespace(snapshot=SimpleNamespace(map_group=3, map_num=35, x=x, y=136))  # noqa: E731
    words = "the slope carried you down to (2,136), where you started"
    for began, said in ((2, words), (5, words.removesuffix(", where you started"))):
        assert _started_there([_Seg("slide", words)], SimpleNamespace(before=at(2)), at(began))[0].phrase == said
