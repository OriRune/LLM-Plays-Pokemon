"""WP7.67: five faults of the exploration memory and walking texts, found by the Dec 9, 2026 log audit of the Luna
(``runs/20261209-091820_gpt-6-luna_resume_full``) and Qwen 4 (``runs/20261209-091820_Qwen4-35B-A3B-UD-Q4_K_M_resume_full``)
games, each reproduced on the runs' checkpoints first.

GH3. Pokémon Tower 6F: a step onto (11,15) or (12,16) starts "Be gone… Intruders…", a battle with the ghost, and the
     game walks the player back up. The stop was recorded at the message's reading and dropped at the next one, the
     first reading of the battle (still on the tile, no field text box): "free on it after its scene". So the stairs
     (11,16) stayed "not used yet" and the target and the untried list sent the player there 20 times (LUNA T13106 to
     T13180). Now a stop is dropped only when the player stands free in the field on it (``Explorer.update(free=)``).
DK2. Rock Tunnel B1F, dark: the goal note called (3,16), stood on 2 turns before and two tiles from the player outside
     the light, "blocked (# on the map)" (LUNA T12497): the dark tile was read as the text map's cell. Now a dark tile
     is told from the memory ("too dark to see now; you have walked on it").
GN1. "Go to (40,27) in Rock Tunnel - 1F [in Rock Tunnel - 1F]" read "Here in Rock Tunnel - B1F, (40,27) is off screen
     now; no way found ..." in B1F (LUNA T12620): 1F holds nothing named at (40,27), so the note fell back to the current
     place. Now a goal whose words or tag name another place whose ground holds the coordinates is told of that place.
AC1. Route 25's item ball (26,2), behind a small tree, was "1 thing not checked" in Elsewhere (7 notices) and a goal
     menu candidate the model took (QWEN T9219): (24,2), two to its west, was reached, and a tile two away
     in a straight line counted with no counter between (``explore._Past.tile``). Now a counter must be between
     (``parts.rom_counters``).
CT1. "No way to (19,25) was found from here: what stands at (19,24) is in the way." of Vermilion City's small tree, just
     after HM01 (QWEN T9871, about 24 turns): a single blocker was named only by its tile. Now "a small tree at (19,24)
     is in the way; you checked it, and it showed "This tree looks like it can be CUT down!"", in the walk's answer and
     in the goal note (only the game's own text: no word of Cut beyond it).

Fixtures ``tests/fixtures/wp767/`` (``tools/build_wp767_fixtures.py``).
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.gen3.actions import _one_blocker, _why_words
from harness.gen3.explore import Explorer, Person, _left_to_try, _Past
from harness.gen3.pathfind import NoWay
from tests.test_stops import GATE, MSG, _gate

FIX = Path(__file__).resolve().parent / "fixtures" / "wp767"
BE_GONE = "Be gone… Intruders…"


# --- GH3: a stop whose scene starts a battle -----------------------------------------------------------

def _stopped_into_battle(ex: Explorer, free_flags):
    """A step up onto (4,3) starts a message, then readings on the tile during its battle, then the game walks the
    player back down; ``free_flags``: the ``free`` value of the battle readings and of the reading after it."""
    ex.begin_act()
    ex.update("3.1", "City", 4, 4, None, None, None, free=True)
    ex.update("3.1", "City", 4, 3, None, None, "up", dialog=True, text=MSG, free=False)
    for free in free_flags:
        ex.update("3.1", "City", 4, 3, None, None, None, free=free)
    ex.update("3.1", "City", 4, 4, None, None, None, free=True)


def test_a_stop_whose_scene_starts_a_battle_is_kept():
    ex, m = _gate()
    _stopped_into_battle(ex, [False, False, False])         # the battle, then the scene still holding the field
    assert m.stop_info[(4, 3)].text == MSG and m.stop_info[(4, 3)].times == 1
    _stopped_into_battle(ex, [False, False])
    assert m.stop_info[(4, 3)].times == 2 and ex.active_stops("3.1") == [(4, 3)]
    # free on it at last: forgotten, as before (WP7.18)
    ex.update("3.1", "City", 4, 3, None, None, "up", free=True)
    assert m.stops == {}


def test_without_free_a_reading_with_no_text_box_counts_as_free_as_before():
    ex, m = _gate()
    _stopped_into_battle(ex, [None])
    assert m.stops == {}


# --- AC1: across only over a counter ---------------------------------------------------------------------

def test_a_tile_two_away_reaches_someone_only_across_a_counter():
    # (5,2) is an item ball; (5,4), two below it, was reached; (5,3) between them is a wall
    reach = {(5, 4), (4, 4), (6, 4)}
    assert _Past(set(), set(), reach).tile((5, 2)) is False                    # counters unknown: as before
    assert _Past(set(), set(), reach, frozenset()).tile((5, 2)) is True        # no counter between: not reached
    assert _Past(set(), set(), reach, frozenset({(5, 3)})).tile((5, 2)) is False   # a counter between: reached
    m = SimpleNamespace(people={1: Person("item ball", "thing", 5, 2)}, unread_signs=lambda: [], edges=set(SIDES4),
                        exits={}, width=10, height=10)
    assert _left_to_try(m, _Past(set(), set(), reach, frozenset())) == []


SIDES4 = ("up", "down", "left", "right")


# --- CT1: a single blocker named ------------------------------------------------------------------------

def test_one_blocker_is_named_with_what_checking_it_showed():
    ex = Explorer()
    from harness.gen3.explore import MapMemory
    m = ex.maps["3.5"] = MapMemory("3.5", "Vermilion City", 40, 40)
    m.people[7] = Person("small tree", "thing", 19, 24, talked=True, quote="This tree looks like it can be CUT down!")
    assert ex.checked_words("3.5", (19, 24)) == 'you checked it, and it showed "This tree looks like it can be CUT down!"'
    assert ex.checked_words("3.5", (19, 25)) is None
    terrain = SimpleNamespace(map_id=(3, 5))
    words = _one_blocker(("small tree", "thing"), (19, 24), ex, terrain)
    assert words == 'a small tree at (19,24) is in the way; you checked it, and it showed "This tree looks like it can ' \
                    'be CUT down!"'
    assert _one_blocker(("camper", "person"), (28, 4), ex, terrain) == "a person (camper) at (28,4) is in the way"
    why = NoWay("people", (19, 24), words=(words,))
    assert _why_words(why, "(19,25)") == ": " + words
    assert _why_words(NoWay("people", (19, 24)), "(19,25)") == ": what stands at (19,24) is in the way"   # unread


# --- the game ---------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, name):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.resume(FIX / name)
    return a


def _act(a, *items):
    from harness.core.interfaces import WalkAround
    from harness.core.reply import action_from_json
    r = a.act([action_from_json(i, "actions") for i in items], auto_advance_text=True, walk_around=WalkAround())
    o = a.observe()
    return r, o, re.search(r"Position: x=(\d+), y=(\d+)", o.facts_text).groups()


def _ghost(a):
    """walk_to the stairs (11,16) until the ghost's scene starts (running from any other battle), then RUN."""
    for _ in range(6):
        r, o, at = _act(a, {"walk_to": [11, 16]})
        # the Marowak ghost is "wild GHOST" since WP7.68, as are the floor's Gastly: told apart by its scene's words
        if o.mode == "battle" and any("Be gone" in t for t in r.seen_text):
            r, o, at = _act(a, {"choose": "RUN"})
            return r, o, at
        while o.mode == "battle":
            r, o, at = _act(a, {"choose": "RUN"})
    raise AssertionError("the ghost's scene did not start")


@pytest.mark.rom
def test_rom_the_tower_ghost_is_kept_as_a_stop(bridge):
    a = _adapter(bridge, "luna_tower6f.state")
    o = a.observe()
    assert "- stairs (11,16), press LEFT (walk_to goes through): not used yet; 12 steps from here to (11,16)" in o.explored_reach_text
    assert o.target_text.startswith("A way out of here you have not used: the stairs (11,16)")
    r, o, at = _ghost(a)
    assert r.feedback.endswith("The game moved you from (11,15) to (11,14).") and at == ("11", "14")
    m = a.explorer.maps["1.93"]
    # before: nothing kept (the first battle reading on (11,15) dropped the stop)
    assert {t: (i.text, i.times) for t, i in m.stop_info.items()} == {(11, 15): (BE_GONE, 1), (12, 16): (BE_GONE, 1)}
    assert '- stairs (11,16), press LEFT: not used yet; the way there was stopped at (11,15) by "Be gone… ' \
           'Intruders…"' in o.explored_reach_text
    assert not o.target_text.startswith("A way out of here you have not used: the stairs (11,16)")
    r, o, at = _ghost(a)
    assert m.stop_info[(11, 15)].times == 2 and a.explorer.active_stops("1.93") == [(11, 15), (12, 16)]
    assert "(2 times, last" in o.explored_reach_text


@pytest.mark.rom
def test_rom_a_dark_tile_in_a_goal_note_is_told_from_the_memory(bridge):
    a = _adapter(bridge, "luna_dark_b1f.state")
    o = a.observe()
    assert "Position: x=1, y=16" in o.facts_text and "It is dark here" in (o.map_text or "")
    note = a.spot_of("Go to (3,16) in Rock Tunnel - B1F: the west side has not been seen", about="Rock Tunnel - B1F",
                     written="Rock Tunnel - B1F")
    # before: "Here in Rock Tunnel - B1F, (3,16) is blocked (# on the map). ..."
    assert note.startswith("Here in Rock Tunnel - B1F, (3,16) is too dark to see now; you have walked on it.")
    assert "blocked" not in note


@pytest.mark.rom
def test_rom_a_goal_naming_another_place_is_told_of_that_place(bridge):
    a = _adapter(bridge, "luna_b1f_12619.state")
    o = a.observe()
    assert "Location: Rock Tunnel - B1F" in o.facts_text and "Position: x=15, y=12" in o.facts_text
    goal = "Go to (40,27) in Rock Tunnel - 1F: the west side has not been seen"
    # before: "Here in Rock Tunnel - B1F, (40,27) is off screen now; no way found from here; it is in the east part of
    # this place: the east part is 2 exits away by ways you have used."
    want = "In Rock Tunnel - 1F, (40,27) is a tile you have seen. You are in Rock Tunnel - B1F now."
    assert a.spot_of(goal, about="Rock Tunnel - 1F", written="Rock Tunnel - B1F", reach=True) == want
    assert a.spot_of(goal, reach=True) == want                           # the words alone
    # a goal with no other place named is still about the current place
    assert a.spot_of("Go to (40,27)", reach=True).startswith("Here in Rock Tunnel - B1F, (40,27)")


@pytest.mark.rom
def test_rom_an_item_ball_behind_a_wall_is_not_left_to_check(bridge):
    from harness.gen3 import parts as _parts
    a = _adapter(bridge, "qwen_route24_9200.state")
    o = a.observe()
    ex = a.explorer
    r25 = next(m for m in ex.maps.values() if m.name == "Route 25")
    ball = [p for p in r25.people.values() if p.waiting and not p.gone]
    assert [(p.word, p.x, p.y) for p in ball] == [("item ball", 26, 2)]
    past = _Past(*ex._past_stops(r25), ex._reach_of(r25, None), ex._counters(r25))
    assert _left_to_try(r25, past) == []                                 # before: ["1 thing not checked"]
    assert "Route 25" not in (o.untried_reach_text or "")
    # someone across a counter still counts as reached: every person beside a counter in the memory
    checked = 0
    for m in ex.maps.values():
        counters = ex._counters(m) or frozenset()
        for p in m.people.values():
            if p.gone or not any((p.x + dx, p.y + dy) in counters for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0))):
                continue
            for part in _parts.units(ex, m):
                reach = ex._reach_of(m, part)
                if reach is not None and any((p.x + dx, p.y + dy) in reach for dx, dy in ((0, 2), (0, -2), (2, 0), (-2, 0))):
                    assert not _Past(*ex._past_stops(m), reach, ex._counters(m)).tile((p.x, p.y)), (m.name, p.word)
                    checked += 1
    assert checked >= 10


@pytest.mark.rom
def test_rom_a_small_tree_in_the_way_is_named(bridge):
    a = _adapter(bridge, "qwen_vermilion_9870.state")
    o = a.observe()
    assert "Position: x=47, y=19" in o.facts_text
    note = a.spot_of("Go to (19,25)", reach=True)
    # before: "... (19,25) is off screen now; no way found from here; it is in the west part of this place: ..."
    assert note == ('Here in Vermilion City, (19,25) is off screen now; no way found from here: the small tree at '
                    '(19,24) is in the way; you checked it, and it showed "This tree looks like it can be CUT down!".')
    r, _, _ = _act(a, {"walk_to": [19, 25]})
    # before (T9871): "No way to (19,25) was found from here: what stands at (19,24) is in the way. ..."
    assert r.feedback == ('No way to (19,25) was found from here: a small tree at (19,24) is in the way; you checked it, '
                          'and it showed "This tree looks like it can be CUT down!". (19,25) is in the west part of this '
                          'place: the west part is joined to this one only past the small tree at (19,24).')   # WP7.71
