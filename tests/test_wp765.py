"""WP7.65: floor switches named, and ground a script opened or closed told in the result.

From the audit of the Codex Terra game of Dec 9, 2026 (``runs/20261209-033028_gpt-6.1-terra_resume_full``, 1,200
turns in Victory Road):

1. Floor switches (``MB_STRENGTH_BUTTON``) were drawn as open ground in every map style and never named. On 3F the
   switch (7,7) is a few steps from the stairs (5,2) the model used 52 times; it never pushed a boulder there.
2. A boulder pushed onto a switch runs the map's ``FloorSwitch`` script, which turns a rock barrier into floor. The
   result said only "Pushed the boulder from (3,19) to (2,19)." (T9896).
3. Entering Route 23 resets every Victory Road switch var, so on the next visit the barriers are closed again.
   Nothing said so; the model solved 1F eleven times (T9729 to T10666).

Fixtures in ``tests/fixtures/wp765/`` (built by ``tools/build_wp765_fixtures.py``; the adapter sidecars keep the
milestones, the settle, the battle watch and the memory of Victory Road and Route 23): ``terra_vr1f_battle``
(checkpoint ``turn_010300``: 1F, a wild battle, the boulder at (20,15) one push from the switch (20,16)),
``terra_vr3f_switch`` (``turn_009900`` walked to (7,6): the switch (7,7) below the player) and ``terra_route23_left``
(``terra_vr1f_battle`` after the push and a walk out through the exit mat (11,20): Route 23 at (5,29), below 1F's
entrance). Frames checked by eye: the white round switch under the boulder at (20,16); the rock barrier two tiles
tall at (12,14..15) after re-entry and gone after the push; the switch below the player on 3F.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.core.interfaces import Button, Choose, Press, WalkTo
from harness.gen3 import ground as G
from harness.gen3.parts import ObjectState
from harness.gen3.tilemap import STYLES, Thing, TileMap, neighbour_word, predict_step, render

FIX = Path(__file__).resolve().parent / "fixtures" / "wp765"
VR1F = FIX / "terra_vr1f_battle.state"
VR3F = FIX / "terra_vr3f_switch.state"
ROUTE23 = FIX / "terra_route23_left.state"


# --- without the ROM ---------------------------------------------------------------------------------

def _tm(switches=frozenset({(2, 3)}), player=(2, 2)):
    rows = ("#####",
            "#...#",
            "#.@.#",
            "#...#",
            "#####")
    return TileMap(map_id=(1, 41), left=0, top=0, rows=rows, player=player, facing="down", under=".",
                   switches=frozenset(switches), size=(5, 5))


def test_a_switch_is_drawn_and_named_in_every_style():
    tm = _tm()
    for style in STYLES:
        text = render(tm, style=style)
        assert "floor switch (2,3)" in text, style                       # the On screen line
        assert "down (2,3) floor switch" in text, style                   # Next to you
        if style in ("grid", "cells"):
            assert "+ floor switch: open ground" in text, style
        else:
            assert "\nfloor switch: open ground" in text, style
    assert render(tm, style="grid").splitlines()[5] == "3 #  .  +  .  #"     # row y3: the switch at x2
    assert "+2" in render(tm, style="cells")
    assert "down: floor switch 1 step away (2,3), then blocked" in render(tm, style="rays")
    assert "floor switch (2,3) [1 down]" in render(tm, style="compass")


def test_a_switch_is_ground_to_the_step_rules():
    tm = _tm()
    assert predict_step(tm, "down") == "move"
    assert tm.at(2, 3) == "."                     # rows keep ground: the planner and the memory see a floor
    assert neighbour_word(tm, "down") == "floor switch"


def test_someone_on_a_switch_hides_it():
    tm = _tm()
    rows = list(tm.rows)
    rows[3] = "#.O.#"
    boulder = TileMap(**{**tm.__dict__, "rows": tuple(rows), "things": (Thing(2, 3, "boulder", "thing", 1),)})
    text = render(boulder)
    assert "floor switch" not in text and "a boulder (2,3)" in text


def test_on_a_switch_the_header_says_so():
    tm = _tm(switches={(2, 2)})
    assert "You are @ at x=2, y=2, facing down, on a floor switch." in render(tm)


def test_a_map_without_switches_is_as_before():
    text = render(_tm(switches=()))
    assert "floor switch" not in text and "+" not in text


def test_the_changed_tiles_are_told_by_runs():
    blocked, floor = 0x0C00 | 0x307, 0x2A1
    old = ((floor,) * 5,) * 4
    new = [list(r) for r in old]
    new[1][3] = new[2][3] = blocked
    new = tuple(tuple(r) for r in new)
    a, b = G.Ground("1.39", old), G.Ground("1.39", new)
    assert G.changed_sentence(a, b) == "The ground changed here: (3,1..2) are blocked now."
    assert G.changed_sentence(b, a) == "The ground changed here: (3,1..2) are open now."
    assert G.since_sentence(new, a) == "Since you were last here, (3,1..2) are open now."
    assert G.changed_sentence(a, G.Ground("1.40", new)) is None          # another map: not "here"
    # a change of picture with the same collision (the elevator's window, Cut grass) is no change
    same = tuple(tuple((v & ~0x3FF) | 0x123 for v in r) for r in old)
    assert G.changed_sentence(a, G.Ground("1.39", same)) is None
    assert G.tiles_text([(4, 7)], "open") == "(4,7) is open now"
    assert G.tiles_text([(10, 148), (11, 148), (12, 148)], "blocked") == "(10..12,148) are blocked now"
    many = [(x, 0) for x in range(0, 20, 2)]
    assert G.tiles_text(many, "open") == "(0,0), (2,0), (4,0), (6,0) and 6 more tiles are open now"
    both = list(new)
    both[0] = (blocked,) + old[0][1:]
    assert G.since_sentence(tuple(both), G.Ground("1.39", new)) == "Since you were last here, (0,0) is open now."
    assert G.changed_sentence(a, G.Ground("1.39", tuple(both))) == \
        "The ground changed here: (0,0) and (3,1..2) are blocked now."


def test_a_map_held_as_the_layout_is_kept_in_the_sidecar():
    objects = ObjectState(None, None)
    objects.remembered = {"1.39": None}
    assert objects.remembered_json() == {"1.39": []}
    again = ObjectState(None, None)
    again.load_remembered({"1.39": []})
    assert again.remembered == {"1.39": None}


def test_a_map_entered_into_a_battle_is_told_when_the_field_shows(monkeypatch):
    floor, blocked = 0x2A1, 0x0C00 | 0x307
    closed = ((floor, blocked),)
    opened = ((floor, floor),)
    w = G.GroundWatch(None, None)
    now = {"ground": G.Ground("3.42", ((floor,),)), "key": "3.42"}
    monkeypatch.setattr(G, "read_ground", lambda *a, **k: now["ground"])
    monkeypatch.setattr(G.GroundWatch, "_key_now", lambda self: now["key"])
    w._own["1.39"] = opened                      # 1F as the player last saw it: the barrier open
    w.begin()                                     # on Route 23
    now["ground"], now["key"] = None, "1.39"      # entered 1F, a battle at once: no field to read
    assert w.end(["3.42", "1.39"]) is None
    w.begin()                                     # the battle act
    now["ground"] = G.Ground("1.39", closed)
    assert w.end(["1.39"]) == "Since you were last here, (1,0) is blocked now."
    w.begin()
    assert w.end(["1.39"]) is None                # said once


# --- with the ROM ------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, path: Path, style: str = "rays"):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style=style, menu_choice=True)
    a.load_checkpoint(path)
    return a


def _act(a, *items):
    return a.act(list(items), auto_advance_text=True)


@pytest.mark.rom
def test_rom_the_3f_switch_is_named(bridge):
    from harness.gen3.tilemap import read_tilemap
    a = _adapter(bridge, VR3F, "grid")
    o = a.observe()
    assert o.location == "Victory Road - 3F"
    # before: row 7 was "#  #  #  #  .  .  .  .  #  #  ..." and nothing named the tile
    assert " 7 #  #  #  #  .  .  .  +  #  #  .  .  .  #  ." in o.map_text
    assert "+ floor switch: open ground" in o.map_text
    assert "On screen: stairs or entrance (5,2), floor switch (7,7)" in o.map_text
    assert "Floor switches on the screen: (7,7) not pressed." in o.facts_text      # WP7.74: RAM, in the facts
    assert "Next to you: up (7,5) blocked, down (7,7) floor switch," in o.map_text
    tm = read_tilemap(bridge, a.profile)
    assert tm.switches == frozenset({(7, 7)}) and tm.at(7, 7) == "."
    for style in STYLES:
        assert "floor switch (7,7)" in render(tm, style=style)
    r = _act(a, Press(Button.DOWN))       # standing on a switch: ground, and nothing changes
    assert r.feedback == "Moved 1 step down."
    assert "You are @ at x=7, y=7, facing down, on a floor switch." in a.observe().map_text


@pytest.mark.rom
def test_rom_a_boulder_on_the_switch_opens_the_barrier(bridge):
    a = _adapter(bridge, VR1F, "grid")
    _act(a, Choose("RUN"))
    r = _act(a, WalkTo(20, 14))
    assert r.feedback == "Walked 1 step to (20,14)."
    o = a.observe()
    assert "On screen: a boulder (20,15), floor switch (20,16)" in o.map_text
    r = _act(a, Press(Button.DOWN))
    # T10301: "Pushed the boulder from (20,15) to (20,16)." and nothing more
    assert r.feedback == ("Pushed the boulder from (20,15) to (20,16), and you stayed at (20,14). "
                          "The ground changed here: (12,14..15) are open now.")
    assert "floor switch" not in a.observe().map_text      # the boulder stands on it
    r = _act(a, Press(Button.LEFT))
    assert r.feedback == "Moved 1 step left."        # nothing changed in this act


@pytest.mark.rom
def test_rom_back_in_1f_the_barrier_is_closed_again(bridge):
    a = _adapter(bridge, ROUTE23)
    assert a.observe().location == "Route 23"
    r = _act(a, Press(Button.UP))
    # T10414 and the other re-entries: "Pressed UP: entered Victory Road - 1F (south part)." and nothing more
    assert r.feedback == ("Pressed UP: entered Victory Road - 1F (south part). "
                          "Since you were last here, (12,14..15) are blocked now.")
    r = _act(a, WalkTo(12, 17))
    assert "Since you were last here" not in r.feedback      # said once
    assert r.feedback == "Walked 4 steps to (12,17)."
    text = a.observe().map_text
    # the barrier (12,14) is closed; since WP7.76 the level-4 floor past it, which a walk through the boulder at (7,18)
    # reaches, is drawn as the ground it is (it had read "blocked x12-17")
    assert "y14: open x5; blocked x6; open x7-11; blocked x12; open x13-15; blocked x16-17; open x18-19" in text


@pytest.mark.rom
def test_rom_with_no_record_of_the_map_nothing_is_said(bridge):
    # a sidecar written before WP7.65 left out maps held as the layout: 1F's open barrier was not recorded
    a = _adapter(bridge, ROUTE23)
    a.explorer.parts.objects.remembered.pop("1.39")
    r = _act(a, Press(Button.UP))
    assert r.feedback == "Pressed UP: entered Victory Road - 1F (south part)."
