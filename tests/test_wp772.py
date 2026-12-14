"""WP7.72: the text map's side of what WP7.69 fixed for surfers and boulders (the GPT-6 Luna games of Dec 9 to 10,
2026; WP7.69 made the planner and the executor's notes true, but the map still said otherwise).

1. Someone on the shore a surfer would land on. On Route 21 the fisherman on the sandbar (11,8) is on level 3 and
   the surfer on level 1, so the map drew him "fisherman (on another level)" and "Next to you: down (11,8) open",
   while the game refuses the landing (``CanStopSurfing``: ``GetObjectEventIdByPosition(x, y, 3)``). Now he is drawn
   as a person in the way, ``predict_step`` says ``blocked``, and A at him (which does nothing: his level does not
   match the surfer's) gets the same words as the blocked press.
2. Waterfalls. A surfer read "Next to you: up (11,25) open" at Cape Brink. A waterfall (``MB_WATERFALL``) is now
   drawn ``W`` with the legend "waterfall: its current pushes anyone who swims onto it down (south), so it cannot be
   swum up" (``ForcedMovement_PushedSouthByCurrent``, repeated while on one), and "Next to you" says where a press
   onto it leaves the player: "(its current pushes you back here)" from right below (``blocked``), "(its current
   carries you down to (11,26))" from above (``pushed``). Checked in the emulator from the top of the Cape Brink
   waterfall: DOWN ends at (11,26), RIGHT then DOWN at (12,26).
3. WP7.69's notes (the shore, the waterfall, the boulder with Strength not in use) are ``tilemap.blocked_note``'s,
   so the result line, a walk_to's note and ``facing_note`` say the same.

Fixture ``tests/fixtures/wp772/capebrink_waterfall_top.state``: ``wp769/luna_capebrink_21211`` driven through ``act``
(walk_to (10,22) with a wild battle run from on the way, RIGHT, A, A: Surf at (11,22)), saved surfing at (11,22)
facing right with the waterfall (11..13,23..25) below; the adapter sidecar without ``transcript``, ``clues``,
``events``, ``learned`` and ``exploration``.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkAround, WalkTo
from harness.gen3 import actions as act_mod
from harness.gen3 import tilemap as tmod
from harness.gen3.tilemap import (TileMap, neighbour_word, predict_step, render)

FIX = Path(__file__).resolve().parent / "fixtures"
WATERFALL_LEGEND = "W waterfall: its current pushes anyone who swims onto it down (south), so it cannot be swum up"


# --- without the emulator -------------------------------------------------------------------------

def _falls(rows, player, pushes, **extra):
    falls = frozenset((x, y) for y, r in enumerate(rows) for x, c in enumerate(r) if c == "W")
    rows = tuple(r.replace("W", ".") for r in rows)
    return TileMap(map_id=(3, 0), left=0, top=0, rows=rows, player=player, facing="up", under=".", surfing=True,
                   waterfalls=falls, pushes=pushes, **extra)


def test_a_waterfall_from_below_is_blocked_and_from_above_carries_you_down():
    below = _falls(["#W#", "#W#", ".@."], (1, 2), {"up": (1, 2)})
    assert predict_step(below, "up") == "blocked"
    assert neighbour_word(below, "up") == "waterfall (its current pushes you back here)"
    text = render(below)
    assert WATERFALL_LEGEND in text and " W " in text.splitlines()[2] + " "
    above = _falls([".@.", "#W#", "#W#", "..."], (1, 0), {"down": (1, 3)})
    assert predict_step(above, "down") == "pushed"
    assert neighbour_word(above, "down") == "waterfall (its current carries you down to (1,3))"
    side = _falls(["...", "@W.", "#.#"], (0, 1), {"right": (1, 2)})
    assert predict_step(side, "right") == "pushed"
    assert neighbour_word(side, "right") == "waterfall (its current carries you down to (1,2))"
    past = _falls([".@.", "#W#"], (1, 0), {"down": None})            # the push goes past the window
    assert predict_step(past, "down") == "pushed"
    assert neighbour_word(past, "down") == "waterfall (its current carries you down)"


def test_the_word_styles_name_the_waterfall_and_a_ray_stops_there():
    tm = _falls(["#W#", "#W#", ".@."], (1, 2), {"up": (1, 2)})
    spans = render(tm, style="spans")
    assert "y0: blocked x0; waterfall x1; blocked x2" in spans
    assert "waterfall: its current pushes anyone who swims onto it down (south), so it cannot be swum up" in spans
    rays = render(tm, style="rays")
    assert "up: waterfall 1 step away (1,1)" in rays
    assert "W1" in render(tm, style="cells")


def test_on_foot_or_with_someone_on_it_a_waterfall_tile_is_not_marked():
    # rows keep "." (the planner and the memory read rows); only an open tile of ``waterfalls`` is drawn W
    tm = _falls(["#W#", ".@."], (1, 1), {"up": (1, 1)})
    assert tm.at(1, 0) == "." and "W" not in "".join(tm.rows)
    on_foot = TileMap(map_id=(3, 0), left=0, top=0, rows=("#~#", ".@."), player=(1, 1), facing="up", under=".")
    assert "waterfall" not in render(on_foot) and predict_step(on_foot, "up") == "blocked"


def test_the_executor_has_no_notes_of_its_own_for_these():
    assert not hasattr(act_mod.Executor, "_wp769_note")


# --- through act ------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, path: Path, style: str = "grid"):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style=style, menu_choice=True)
    a.load_checkpoint(path)
    a.observe()
    return a


def _act(a, items):
    return a.act(items, auto_advance_text=True, walk_around=WalkAround())


def _position(a) -> str:
    return next(line for line in a.observe().facts_text.splitlines() if line.startswith("Position:"))


SHORE = ("FISHERMAN CLAUDE (fisherman) stands on (11,8), at the edge of the water: you cannot get out of the water "
         "onto a tile where someone stands.")


@pytest.mark.rom
def test_rom_someone_on_the_shore_is_drawn_in_the_way(bridge):
    a = _adapter(bridge, FIX / "wp769" / "luna_route21_19401.state")
    _act(a, [Press(Button.DOWN, 7)])
    tm = tmod.read_tilemap(a.bridge, a.profile)
    # was "fisherman (on another level) (11,8)" and "down (11,8) open"
    assert [(t.word, t.x, t.y) for t in tm.things] == [("fisherman", 11, 8)] and tm.at(11, 8) == tmod.PERSON
    assert predict_step(tm, "down") == "blocked"
    text = a.observe().map_text
    assert "On screen: 1 fisherman (11,8)" in text
    assert "Next to you: up (11,6) open, down (11,8) 1 fisherman, left (10,7) open, right (12,7) open" in text
    # A reaches nobody (the fisherman's level does not match the surfer's): the note says why in the same words
    r = _act(a, [Press(Button.A, 1)])
    assert r.feedback == "Nothing changed after A."
    assert r.blocked_note == "Nothing to interact with from here: " + SHORE
    assert _position(a) == "Position: x=11, y=7, facing down"
    # the blocked press itself (WP7.69's test drives the whole DOWN x10 with its way around)
    r = _act(a, [Press(Button.DOWN, 1)])
    assert r.feedback.startswith("Could not move down from (11,7) into (11,8).") and r.blocked_note == SHORE


@pytest.mark.rom
def test_rom_a_walk_to_the_shore_tile_says_the_same(bridge):
    a = _adapter(bridge, FIX / "wp769" / "luna_route21_19401.state")
    r = _act(a, [WalkTo(11, 8)])
    assert r.feedback == "Walked 7 steps to (11,7), next to (11,8), facing down."
    assert r.blocked_note == SHORE


@pytest.mark.rom
def test_rom_a_waterfall_from_below(bridge):
    a = _adapter(bridge, FIX / "wp769" / "luna_capebrink_21211.state")
    tm = tmod.read_tilemap(a.bridge, a.profile)
    assert tm.waterfalls == frozenset((x, y) for x in (11, 12, 13) for y in (23, 24, 25))
    assert predict_step(tm, "up") == "blocked" and tm.pushes == {"up": (11, 26)}
    text = a.observe().map_text
    assert WATERFALL_LEGEND in text
    assert "25 #  #  .  .  ,  #  #  W  W  W  #  #  #  #  #" in text
    assert "Next to you: up (11,25) waterfall (its current pushes you back here), down (11,27) open" in text
    r = _act(a, [WalkTo(11, 25)])
    assert r.blocked_note == ("A waterfall is at (11,25): its current pushes anyone who swims onto it down (south), "
                              "so it cannot be swum up.")
    assert _position(a).startswith("Position: x=11, y=26")


@pytest.mark.rom
def test_rom_a_waterfall_from_above_carries_the_surfer_down(bridge):
    a = _adapter(bridge, FIX / "wp772" / "capebrink_waterfall_top.state")
    tm = tmod.read_tilemap(a.bridge, a.profile)
    assert tm.surfing and tm.player == (11, 22)
    assert predict_step(tm, "down") == "pushed" and tm.pushes == {"down": (11, 26)}
    assert ("Next to you: up (11,21) open, down (11,23) waterfall (its current carries you down to (11,26)), "
            "left (10,22) land, right (12,22) open") in a.observe().map_text      # "land" since WP7.85
    r = _act(a, [Press(Button.DOWN, 1)])
    assert r.feedback == ("Pressed DOWN: moved onto the waterfall at (11,23) and its current carried you down to "
                          "(11,26).")                                  # the game agrees with the map (WP7.78)
    assert _position(a) == "Position: x=11, y=26, facing down"
    a = _adapter(bridge, FIX / "wp772" / "capebrink_waterfall_top.state")
    _act(a, [Press(Button.RIGHT, 1)])
    tm = tmod.read_tilemap(a.bridge, a.profile)
    assert predict_step(tm, "down") == "pushed" and tm.pushes == {"down": (12, 26)}
    _act(a, [Press(Button.DOWN, 1)])
    assert _position(a) == "Position: x=12, y=26, facing down"


@pytest.mark.rom
def test_rom_the_rays_stop_at_the_waterfall(bridge):
    a = _adapter(bridge, FIX / "wp772" / "capebrink_waterfall_top.state", style="rays")
    assert "down: waterfall 1 step away (11,23)\n" in a.observe().map_text


@pytest.mark.rom
def test_rom_a_walk_to_a_boulder_without_strength_says_what_a_press_does(bridge):
    a = _adapter(bridge, FIX / "wp769" / "luna_vroad_23146.state")
    r = _act(a, [WalkTo(7, 18)])
    # was "An object (boulder) is at (7,18): face it and press A to check it." beside WP7.69's blocked press note
    assert r.blocked_note == ("A boulder is at (7,18): Strength is not in use here, so pressing into it does not move "
                              "it. Face it and press A to check it.")
    r = _act(a, [Press(Button.DOWN, 1)])
    assert r.blocked_note == ("A boulder is in the way at (7,18): Strength is not in use here, so pressing into it "
                              "does not move it. Face it and press A to check it.")
