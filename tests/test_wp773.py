"""WP7.73: a delivered item's request after a resume, and a boulder that no push clears.

1. WP8.57's rule (an asked line stands on the key items its asking box names) read the box's names only
   among the key items read in the bag in this session (``EventLog._keys``, not saved). After a resume
   from the GPT-6 Luna game's turn-24100 checkpoint the Meteorite, delivered at T21187, had never been
   read, so "So, can I get you to deliver this METEORITE to him?" stood on the Tri-Pass and Town Map
   3,230 acts later. Fixture: that checkpoint's events from act 20800 on and its bag.
2. WP7.71 said Victory Road 1F's north part "is joined to this one only past the boulder at (4,12)",
   but pushed north from (4,13) the boulder only moves into (4,11), where it still closes the one-tile
   gap; the way north is a barrier a floor switch opens (a metatile a script changes, not modelled).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from harness.gen3 import events as ev

FIX = Path(__file__).parent / "fixtures" / "wp773"


def _resumed(keys_saved: bool = False) -> ev.EventLog:
    data = json.loads((FIX / "luna_t24100_asked.json").read_text(encoding="utf-8"))
    log = ev.EventLog()
    log.load_json(data["events"])
    items: dict[int, str] = {}
    for pocket, names in data["bag"].items():          # the first reading after the resume
        for name in names:
            items[len(items) + 1] = name
            if pocket == "Key Items":
                log._keys.add(name)
            elif pocket == "TM Case":
                log._to_use.add(name)
            else:
                log._plain.add(name)
    log._base = ev._Base(items=items, party=None, badges=(), flags=b"", vars=b"")
    return log


def test_after_a_resume_the_delivered_meteorite_request_no_longer_stands_on_other_key_items():
    log = _resumed()
    assert "Meteorite" not in log._keys                 # delivered before the save: never read since
    e = next(e for e in log.events if "the bag gained Meteorite" in e.facts)
    assert set(e.handed) == {"Meteorite", "Tri-Pass", "Town Map"}
    assert log._for_errand(e) == ["Meteorite"]          # before: ["Tri-Pass", "Town Map"]
    text = log.asked_text()
    assert text is None or "METEORITE" not in text      # before: "... You were given Tri-Pass and Town Map, ..."


def test_the_key_items_read_are_saved_and_an_older_sidecar_still_loads():
    log = _resumed()
    data = log.to_json()
    assert "Town Map" in data["keys"] and data["plain"]
    again = ev.EventLog()
    again.load_json(data)
    assert again._keys == log._keys and again._plain == log._plain
    old = {k: v for k, v in data.items() if k not in ("keys", "plain")}
    older = ev.EventLog()
    older.load_json(old)                                # a sidecar from before WP7.73
    assert older._keys == set() and len(older.events) == len(log.events)


def test_an_item_read_in_another_pocket_holds_up_nothing_even_when_named():
    log = ev.EventLog()
    log._plain.add("Poké Ball")
    e = ev.Event(act=10, place="Somewhere", facts=["the bag gained Poké Ball"], kinds=["item_gained"],
                 texts=["Take these POKé BALL with you and get moving!"], open=False)
    assert log._for_errand(e) == []
    named = ev.Event(act=10, place="Somewhere", facts=["the bag gained Meteorite", "the bag gained Tri-Pass"],
                     kinds=["item_gained"] * 2, texts=["Can I get you to deliver this\nMETEORITE to him?"],
                     open=False)
    assert log._for_errand(named) == ["Meteorite"]      # named, though never read in any pocket


# ---- 2. a boulder that no push clears --------------------------------------------------------------------------

from harness.gen3.explore import Explorer, MapMemory          # noqa: E402
from harness.gen3.parts import PartsBook, place_lines          # noqa: E402
from harness.gen3.pathfind import BOULDER_GFX, Body, _people_in_way, push_clears   # noqa: E402
from tests.test_pathfind import TextTerrain                    # noqa: E402

# Victory Road 1F in small: the west room's way east is the one tile (6,3), the boulder in it; past it (7,3) turns
# north to the east room, and (8,3) is wall. A push east from (5,3) moves the boulder only into (7,3), where it
# closes the same way. In OPEN (8,3) is ground too: a second push moves it on to (8,3), and (7,3) leads north.
STUCK = ["##############",
         "#######.....E#",
         "#E....#......#",
         "#.....B.######",
         "#.....########",
         "##############"]
OPEN = [r.replace("B.######", "B..#####") for r in STUCK]
BOULDER = (6, 3)


def _book_explorer(rows):
    t = TextTerrain([r.replace("B", ".") for r in rows])
    ex = Explorer()
    m = ex.maps["8.1"] = MapMemory("8.1", "Road", t.width, t.height)
    m.seen = {(x, y) for x in range(t.width) for y in range(t.height)}
    m.stood = {(2, 3)}
    ex.parts = PartsBook.from_maps({}, terrains={"8.1": (t, {BOULDER: "boulder"})})
    ex._last = ("8.1", 2, 3)
    return ex


def test_parts_a_boulder_no_push_moves_off_the_way_does_not_join_the_parts():
    line = place_lines(_book_explorer(STUCK), "8.1", 2, 3)[0]
    assert "joined to this one only past" not in line           # before: "... only past the boulder at (6,3)."
    assert line.endswith("you are in the west part; no way you have used reaches the east part."), line


def test_parts_a_boulder_a_push_moves_aside_still_joins_the_parts():
    line = place_lines(_book_explorer(OPEN), "8.1", 2, 3)[0]
    assert "is joined to this one only past the boulder at (6,3)." in line, line


def _terrain(rows):
    t = TextTerrain([r.replace("B", ".").replace("E", ".") for r in rows])
    boulder = Body(BOULDER, BOULDER, 3, gfx=BOULDER_GFX)
    t.bodies = (boulder,)
    return t, boulder


def test_pathfind_names_a_stuck_boulder_as_one_no_push_clears():
    t, boulder = _terrain(STUCK)
    target = (10, 1)
    assert not push_clears(t, (2, 3), 3, boulder, (), target)
    why = _people_in_way(t, (2, 3), 3, target)
    assert why.reason == "boulder" and why.near == BOULDER
    from harness.gen3.actions import _why_words
    assert _why_words(why, "(10,1)") == (": the boulder at (6,3) closes the way, and no run of up to 4 pushes from "
                                         "where you can walk opens it")
    t.bodies = (Body(BOULDER, BOULDER, 3),)                       # a person there: named as before
    assert _people_in_way(t, (2, 3), 3, target).reason == "people"


def test_pathfind_a_boulder_two_pushes_clear_is_named_as_before():
    t, boulder = _terrain(OPEN)
    assert push_clears(t, (2, 3), 3, boulder, (), (10, 1))
    why = _people_in_way(t, (2, 3), 3, (10, 1))
    assert why.reason == "people" and why.near == BOULDER


# ---- the game ---------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


@pytest.mark.rom
def test_rom_victory_road_1f_boulder_at_4_12_is_not_a_way_north(adapter, tmp_path):
    # the GPT-6 Luna game's turn-24100 checkpoint, Victory Road 1F at the exit mat (11,20), the exploration memory
    # of Victory Road 1F and Route 23 only
    state = tmp_path / "vr.state"
    shutil.copy(FIX / "luna_victoryroad_turn24100.state", state)
    shutil.copy(FIX / "luna_victoryroad_turn24100.state.adapter.json", f"{state}.adapter.json")
    adapter.resume(state, keep_memory=True)
    o = adapter.observe()
    line = next(x for x in o.explored_reach_text.splitlines() if x.startswith("This place is"))
    assert line.endswith("you are in the south part; no way you have used reaches the north part now, though you "
                         "have been there.")     # WP7.77: the memory holds steps there
    note = adapter.spot_of("Reach Victory Road 2F via the stairs at (3,2).", None, reach=True)
    assert "the boulder at (4,12) closes the way, and no run of up to 4 pushes from where you can walk opens it" in note
    assert "is in the way" not in note
    from harness.core.interfaces import WalkTo
    r = adapter.act([WalkTo(3, 2)])
    assert r.feedback == ("No way to (3,2) was found from here: (12,14..15) are blocked now and close the way (the "
                          "ground there changed); another way is closed too: the boulder at (4,12) closes the way, and "
                          "no run of up to 4 pushes from where you can walk opens it. (3,2) is in the north part of this place: no way you have used "
                          "reaches the north part now, though you have been there.")     # WP7.74: the closed switch gate named first


def test_no_way_to_a_wall_past_a_boulder_says_the_wall_cannot_be_stood_on():
    """Item 119: Luna's T53674, "No way to (19,19) ...: the boulder at (19,18) closes the way" of a wall."""
    from harness.gen3 import pathfind
    from harness.gen3.actions import WalkRun, _plain_walk_phrase
    walk = WalkRun(0, 0, (19, 19), ended="no_way", why=pathfind.NoWay("boulder", (19, 18)))
    said = ("no way to (19,19) was found from here: the boulder at (19,18) closes the way, and no run of up to 4 pushes "
            "from where you can walk opens it")
    assert _plain_walk_phrase(walk) == said
    walk.solid = True
    assert _plain_walk_phrase(walk) == ("(19,19) cannot be stood on, so a walk there would end beside it, and no way to a "
                                        "tile beside it was found from here: the boulder at (19,18) closes the way, and "
                                        "no run of up to 4 pushes from where you can walk opens it")    # item 175
    walk.why = pathfind.NoWay("not_standable")             # says so already
    assert _plain_walk_phrase(walk).count("cannot be stood on") == 1


@pytest.mark.rom
def test_rom_what_is_solid_on_victory_road_1f(adapter, tmp_path):
    from harness.gen3 import pathfind
    state = tmp_path / "vr.state"
    shutil.copy(FIX / "luna_victoryroad_turn24100.state", state)
    shutil.copy(FIX / "luna_victoryroad_turn24100.state.adapter.json", f"{state}.adapter.json")
    adapter.resume(state, keep_memory=True)
    adapter.observe()
    terrain = pathfind.read_terrain(adapter.bridge, adapter.profile)
    here = terrain.player_elevation
    assert pathfind.solid(terrain, (19, 19), here)
    # floor, floor of another level, a boulder: each has ground to stand on, or something on it that can go
    assert not any(pathfind.solid(terrain, t, here) for t in ((19, 18), (15, 4), (4, 12)))
