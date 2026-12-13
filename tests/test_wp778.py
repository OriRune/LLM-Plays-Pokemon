"""Fix pack 3 of the Dec 13, 2026 audits (WP7.78): ways and ground.

The ROM tests resume fixtures of ``tools/build_wp778_fixtures.py`` (``tests/fixtures/wp778/``): checkpoints of the Terra
game of Dec 12 to 13, 2026, saved by the code before this package, played on here with the actions the run logged."""
import gzip
import shutil
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkAround
from harness.gen3.explore import Exit, Explorer, K_MAT, MapMemory, _groups
from harness.gen3.parts import PartsBook
from harness.gen3.places import PlaceGuide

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
