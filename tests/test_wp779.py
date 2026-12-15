"""WP7.79: what is left here besides the exploration lists (``lefthere.py``), and exit mats that say a walk_to goes
through.

The ROM tests resume fixtures of ``tools/build_wp779_fixtures.py`` (``tests/fixtures/wp779/``): checkpoints of the Luna
game of Dec 13, 2026, saved by the code before this package."""
import gzip
import json
import shutil
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround
from harness.gen3.explore import _CLASSES, TARGET_ACTS, Exit, Explorer, MapMemory, _Held
from harness.gen3.goal_menu import target_candidate, untried_candidates
from harness.gen3.lefthere import LeftHere, SwitchSeen
from tests.test_target import ROOM, _place, _target

FIX = Path(__file__).parent / "fixtures" / "wp779"
SWITCH = "the floor switch at (20,16) is not pressed"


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


def _act(adapter, *actions, **kw):
    from harness.core.reply import _parse_item
    items = [y for i, x in enumerate(actions)
             for y in _parse_item(x, i, pathfinder=True, menu_choice=True, explore=True, naming=True)]
    r = adapter.act(items, auto_advance_text=True, walk_around=WalkAround(), **kw)
    return r, adapter.observe()


def _line(text, start):
    return next((x for x in text.splitlines() if x.startswith(start)), None)


# ---- 75: what is left here -------------------------------------------------------------------------------------------

def _left(state=1, **kw):
    given = dict(switches=(((3, 1), None, ()),), closed=(((4, 2), (5, 2)),), until=3)
    return LeftHere(**{**given, **kw}, state=state, tile=(3, 1))


def _room():
    """A house with everything seen and walked, and a town beyond its mat with its north not seen."""
    ex = Explorer()
    room = _place(ex, "4.1", "Town - House", ROOM)
    room.stood = {(x, y) for x in range(1, 5) for y in range(1, 4)}
    room.exits = {(2, 3): Exit("mat", "down", True, "Town", None, "3.0")}
    town = ex.maps["3.0"] = MapMemory("3.0", "Town", 20, 15)
    town.seen = town.stood = {(x, y) for x in range(20) for y in range(5, 15)}
    town.reach = {(x, y) for x in range(20) for y in range(15)}
    town.rim = {(x, 15) for x in range(20)} | {(x, y) for x in (-1, 20) for y in range(15)}
    return ex


def test_what_is_left_is_said_in_the_players_own_record():
    assert _left().words(10) == "the floor switch at (3,1) is not pressed; (4..5,2) are blocked now and were open until 7 turns ago"
    assert _left(closed=(((4, 2),),), until=10).words(10) == \
        "the floor switch at (3,1) is not pressed; (4,2) is blocked now and was open until this turn"
    many = tuple(((x, 1), None, ()) for x in range(5))
    assert _left(switches=many, closed=()).words(10) == \
        "the floor switches at (0,1), (1,1), (2,1) and 2 more are not pressed"
    assert _left(switches=(((3, 1), 9, ((4, 2), (5, 2))),), closed=()).words(10) == \
        "the floor switch at (3,1) is not pressed (when it was pressed, 1 turn ago, (4..5,2) opened)"


def test_what_is_left_comes_before_another_place_until_it_is_left_alone():
    ex = _room()
    elsewhere = _target(ex, "4.1", ROOM, (1, 1)).text
    assert elsewhere.startswith("Nothing left here. In Town (")
    ex.acts = 10
    ex.left = ("4.1", 1, 1, _left())
    t = _target(ex, "4.1", ROOM, (1, 1))
    assert t.text == "Left here: the floor switch at (3,1) is not pressed; (4..5,2) are blocked now and were open until 7 turns ago."
    assert (t.kind, t.tile, t.steps, t.press) == ("left_here", (3, 1), 2, None)
    assert "Elsewhere" not in (ex.untried_text("4.1", 1, 1) or "") and "The floor switch at (3,1)" in ex.untried_text("4.1", 1, 1)
    ex.left = ("4.1", 2, 1, _left())                     # read at another tile: not for this one
    assert ex.left_here("4.1", 1, 1) is None
    ex.left = ("4.1", 1, 1, _left())
    for _ in range(TARGET_ACTS):
        assert _target(ex, "4.1", ROOM, (1, 1)).kind == "left_here"
        ex.acts += 1
    aside = _target(ex, "4.1", ROOM, (1, 1))             # nothing about it changed in as many acts
    assert aside.kind == "elsewhere"
    assert aside.text.startswith("Left here: the floor switch at (3,1) is not pressed; (4..5,2) are blocked now")
    assert ". Apart from that, nothing left here. In Town (through the exit mat at (2,3), " in aside.text
    assert "Elsewhere, nearest first: in Town" in ex.untried_text("4.1", 1, 1)
    ex.acts += 500                                       # it stays set aside, also in a saved memory ...
    again = Explorer()
    again.merge_json(json.loads(json.dumps(ex.to_json())))
    again.acts, again.left = ex.acts, ("4.1", 1, 1, _left())
    assert _target(again, "4.1", ROOM, (1, 1)).kind == "elsewhere"
    ex.left = ("4.1", 1, 1, _left(state=2))              # ... until something about it changes (a boulder pushed)
    assert _target(ex, "4.1", ROOM, (1, 1)).kind == "left_here"
    ex.left = ("4.1", 1, 1, _left())                     # back where it was: its count starts again too
    assert _target(ex, "4.1", ROOM, (1, 1)).kind == "left_here"
    ex.left = ("4.1", 1, 1, None)                        # pressed, open again
    assert _target(ex, "4.1", ROOM, (1, 1)).text.startswith("Nothing left here. In Town (")


def test_a_change_starts_the_count_again_and_the_place_itself_comes_first():
    assert _CLASSES.index(3) < _CLASSES.index(6) < _CLASSES.index(4)
    ex = _room()
    ex.acts = 10
    ex.held["4.1"] = _Held(6, 1, (3, 1), 1, TARGET_ACTS - 1, 9)
    ex.left = ("4.1", 1, 1, _left(state=2))
    assert _target(ex, "4.1", ROOM, (1, 1)).kind == "left_here" and ex.held["4.1"].shown == 1
    ex.maps["4.1"].exits[(4, 1)] = Exit("door")          # a way out not used beats it
    ex.maps["4.1"].stood.clear()
    assert _target(ex, "4.1", ROOM, (1, 1)).kind != "left_here"


def test_the_goal_menu_takes_no_goal_from_a_switch_and_still_reads_the_place_after_it():
    line = "Left here: the floor switch at (20,16) is not pressed; (12,14..15) are blocked now and were open until 87 turns ago."
    assert target_candidate(line, "Victory Road - 1F") is None
    both = line + (" Apart from that, nothing left here. In Route 23 (through the exit mat at (11,20), 6 steps from here "
                   "(east of you), then press DOWN; walk_to goes through): the east side has not been seen.")
    assert target_candidate(both, "Victory Road - 1F")["text"] == "Go to Route 23: the east side has not been seen"
    assert untried_candidates(line[11:12].upper() + line[12:], "Victory Road - 1F") == []


def test_switches_pressed_are_remembered_and_older_memories_load():
    ex = _room()
    shut, opened = ((0, 0x400),), ((0, 0),)
    ex.acts = 4
    ex.note_switches("4.1", {(0, 0): False}, shut)
    assert ex.maps["4.1"].switches == {} and "switches" not in ex.maps["4.1"].to_json()
    ex.acts = 5
    ex.note_switches("4.1", {(0, 0): True}, opened)
    ex.note_switches("4.1", {(0, 0): True}, opened)
    assert ex.maps["4.1"].switches == {(0, 0): SwitchSeen(5, ((1, 0),))}
    again = Explorer()
    again.merge_json(json.loads(json.dumps(ex.to_json())))
    assert again.maps["4.1"].switches == ex.maps["4.1"].switches


@pytest.mark.rom
def test_rom_a_switch_not_pressed_is_left_in_victory_road(adapter, tmp_path):
    """Luna T47752 to T48711: "Nothing left here. In Route 21 - North (7 exits away, first through the exit mat at
    (11,20), ...)" on 588 of 834 prompts with (20,16) on the map, not pressed, and (12,14..15) shut again."""
    o = _resume(adapter, tmp_path, "vroad1f_48700")
    assert adapter.target_text == f"Left here: {SWITCH}; (12,14..15) are blocked now and were open until 1187 turns ago."
    assert "Elsewhere" not in o.untried_reach_text and "(12,14..15) are blocked now" in o.untried_reach_text
    assert "Elsewhere" not in o.untried_text
    r, o = _act(adapter, {"explore": True}, explore=True)
    assert r.feedback.startswith('Explored toward "Left here: the floor switch at (20,16) is not pressed'), r.feedback
    assert o.location == "Victory Road - 1F"


@pytest.mark.rom
def test_rom_the_second_floor_says_its_own_switch(adapter, tmp_path):
    """Luna T47476: the same on 2F, its barrier shut since the visit 994 turns before."""
    _resume(adapter, tmp_path, "vroad2f_47475")
    assert adapter.target_text == ("Left here: the floor switch at (2,19) is not pressed; (13,10..11) are blocked now and "
                                   "were open until 994 turns ago.")


@pytest.mark.rom
def test_rom_a_pressed_switch_holds_nothing_and_what_it_opened_is_told_later(adapter, tmp_path):
    """Luna T47431: the boulder goes onto (20,16) and (12,14..15) open; leaving for Route 23 undoes both (pret
    ``Route23_OnTransition``)."""
    _resume(adapter, tmp_path, "vroad1f_47429")
    assert adapter.target_text.startswith(f"Left here: {SWITCH}")
    for a in ([{"walk_to": [18, 15]}, {"button": "RIGHT"}], [{"walk_to": [20, 14]}, {"button": "DOWN"}]):
        r, o = _act(adapter, *a)
    assert "(12,14..15) are open now" in r.feedback
    assert adapter.explorer.maps["1.39"].switches[(20, 16)].opened == ((12, 14), (12, 15))
    assert adapter.explorer.left[3] is None and "Left here" not in (adapter.target_text or "")
    assert "floor switch" not in (o.untried_reach_text or "")
    for _ in range(12):                                  # out by the mat and back in, wild battles run from
        if adapter.observe().mode == "battle":
            r, o = _act(adapter, {"choose": "RUN"})
        elif o.location == "Route 23":
            break
        else:
            r, o = _act(adapter, {"walk_to": [11, 20]})
    r, o = _act(adapter, {"walk_to": [5, 28]})
    assert o.location == "Victory Road - 1F"
    assert f"Left here: {SWITCH} (when it was pressed, " in adapter.target_text
    assert " turns ago, (12,14..15) opened); (12,14..15) are blocked now and were open until " in adapter.target_text


@pytest.mark.rom
def test_rom_with_the_barrier_open_nothing_is_left(adapter, tmp_path, monkeypatch):
    monkeypatch.setattr("harness.gen3.explore.NEAR_EXITS", 10 ** 6)   # WP7.89: far places named, as when written
    _resume(adapter, tmp_path, "vroad1f_47450")
    assert adapter.explorer.left[3] is None
    assert adapter.target_text.startswith("Nothing left here. In Route 21 - North (")


# ---- 76: exit mats a walk_to goes through ----------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_an_exit_mat_says_that_a_walk_to_goes_through(adapter, tmp_path, monkeypatch):
    """Luna T48479 (also T47538 and T47621): "exit mat (11,20), press DOWN", then walk_to (11,20), UP, walk_to (7,11):
    the first of them left the cave."""
    monkeypatch.setattr("harness.gen3.explore.NEAR_EXITS", 10 ** 6)   # WP7.89: far places named, as when written
    o = _resume(adapter, tmp_path, "vroad1f_47450")
    assert _line(o.explored_reach_text, "- exit mat (11,20)").startswith("- exit mat (11,20), press DOWN (walk_to goes through)")
    assert _line(o.explored_text, "- exit mat (11,20)").startswith("- exit mat (11,20), press DOWN")
    assert "walk_to" not in o.explored_text and "walk_to" not in (o.untried_text or "")
    assert "first through the exit mat at (11,20), 15 steps from here (south-west of you), then press DOWN; walk_to goes through)" \
        in adapter.target_text
    r, o = _act(adapter, {"walk_to": [11, 20]}, {"button": "UP"})
    for _ in range(6):
        if o.location == "Route 23":
            break
        r, o = _act(adapter, *([{"choose": "RUN"}] if o.mode == "battle" else [{"walk_to": [11, 20]}]))
    assert o.location == "Route 23", r.feedback          # as it always did: only the words are new
    r, o = _act(adapter, {"walk_to": [5, 28]})           # on the mat: the press is enough
    assert _line(o.explored_reach_text, "- exit mat (11,20)").startswith("- exit mat (11,20), press DOWN, in the south part: leads to ")
    r, o = _act(adapter, {"walk_to": [11, 20]})
    assert o.location == "Route 23", r.feedback


def test_the_rules_say_a_walk_goes_through_an_exit_mat():
    from harness.core.prompt import _FIELD_WALK
    assert "If it is a door, stairs or an exit mat, you go through it." in _FIELD_WALK


def test_the_new_words_have_a_named_cause():
    from tools.continue_from import Difference, explain
    route = "othing left here. In Route 23 (through the exit mat at (11,20), 6 steps from here (east of you), then press DOWN{}): the east side has not been seen."
    left = f"Left here: {SWITCH}; (12,14..15) are blocked now and were open until 87 turns ago."
    pairs = [("N" + route.format(""), "N" + route.format("; walk_to goes through"), "walk_through"),
             ("- exit mat (1,3), press DOWN: leads to Hut", "- exit mat (1,3), press DOWN (walk_to goes through): leads to Hut", "walk_through"),
             ("N" + route.format(""), left, "left_here"),
             ("N" + route.format(""), left + " Apart from that, n" + route.format("; walk_to goes through"), "left_here"),
             ("The boy at (3,4) has not been talked to. Elsewhere, nearest first: in Route 23: 24 signs not read.",
              "The boy at (3,4) has not been talked to. T" + SWITCH[1:] + ".", "left_here"),
             ("N" + route.format(""), "Ground you have not walked: (3,4), 5 steps from here.", None)]
    assert [explain([Difference("explored", a, b)])[0].cause for a, b, _ in pairs] == [c for *_, c in pairs]
