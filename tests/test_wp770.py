"""WP7.70: tiles blocked only by their level, redrawn from the planner's walk over the whole map.

Found in the GPT-6 Luna run ``runs/20261210-085814_gpt-6-luna_resume_full``, Victory Road 1F, T23357: the player
at (19,16) beside the boulder on the floor switch, after "The ground changed here: (12,14..15) are open now".
The text map read "y14: blocked x12-17; open x18-20" and "y15: blocked x12-16; open x17-20", yet that turn's
``walk_to`` (16,3) went DLLLLLLLDDLLLLLUUUUURRRRRRR..., east along row 14 from (7,14) to (14,14); standing on
(12,14) at T23296 the same row read "open x7-15". The level-4 floor there is reached only by a walk that
leaves the screen (onto the elevation-0 tile (7,16) and up), and ``tilemap._levels_reached`` (WP7.50) walked
the screen's tiles only. Now it walks the whole map, keeping off boulders, Cut trees and rocks as every walk of
the planner does (people aside, as before), except in a dark place.

Fixtures in ``tests/fixtures/wp770/``: the Luna run's turn-23350 checkpoint (the player at (19,15); rows 14
and 15 read on the old code as at T23357) and the GPT-6.1 Terra run's (``runs/20261208-045103_*``) turn-2800 checkpoint in the Safari
Zone, where an item ball on a lower level read "(on another level)" though a walk reaches it.
"""
from __future__ import annotations

from pathlib import Path

import pytest

FIX = Path(__file__).resolve().parent / "fixtures" / "wp770"
WP765 = Path(__file__).resolve().parent / "fixtures" / "wp765"


@pytest.fixture(scope="module")
def game(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.profiles import profile_for
    bridge = MgbaBridge(rom_path)
    return bridge, profile_for(bridge)


def _rows(game, path):
    from harness.gen3.tilemap import read_tilemap, render
    bridge, profile = game
    bridge.load_state(path)
    tm = read_tilemap(bridge, profile)
    return tm, render(tm, style="spans")


def _planner_reach(game) -> dict:
    """Every tile the planner's walk reaches from where the player stands, with the levels it is stood on at."""
    from harness.gen3.pathfind import distances, read_terrain
    bridge, profile = game
    terrain = read_terrain(bridge, profile)
    out: dict = {}
    for x, y, e in distances(terrain, terrain.player, terrain.player_elevation):
        out.setdefault((x, y), set()).add(e)
    return out


@pytest.mark.rom
def test_rom_victory_road_floor_reached_off_screen_is_open(game):
    tm, text = _rows(game, FIX / "luna_vr1f_turn23350.state")
    assert tm.map_id == (1, 39) and tm.player == (19, 15)
    # before: "y14: blocked x12-17; open x18-20", "y15: blocked x12-16; open x17-18; you x19; open x20"
    assert "y14: open x12-15; blocked x16-17; open x18-20; blocked x21-26" in text
    assert "y15: open x12-15; blocked x16; open x17-18; you x19; open x20; blocked x21-26" in text
    assert "y12: blocked x12-13; open x14-15; blocked x16-26" in text
    assert "Next to you: up (19,14) open, down (19,16) open, left (18,15) open, right (20,15) open" in text
    reach = _planner_reach(game)
    for x in range(12, 16):
        for y in (14, 15):
            assert 4 in reach[(x, y)]                                   # the planner stands there, on level 4
            assert tm.rows[y - tm.top][x - tm.left] == "."
    # what no walk reaches is still blocked: the walls at (16..17,14)
    assert (16, 14) not in reach and tm.rows[14 - tm.top][16 - tm.left] == "#"


@pytest.mark.rom
def test_rom_every_redrawn_tile_is_one_the_planner_reaches(game):
    from harness.gen3.tilemap import FieldGrid
    for path in (FIX / "luna_vr1f_turn23350.state", FIX / "terra_safari_turn2800.state"):
        tm, _ = _rows(game, path)
        bridge, profile = game
        g = FieldGrid(bridge, profile, tm.left, tm.top, 15, 11)
        reach = _planner_reach(game)
        px, py = tm.player
        redrawn = 0
        for j, row in enumerate(tm.rows):
            for i, c in enumerate(row):
                x, y = tm.left + i, tm.top + j
                if c in ".," and g.classify(x, y, g.player_elevation)[0] == "#":
                    redrawn += 1
                    assert abs(x - px) + abs(y - py) > 1          # never the player's neighbours
                    assert (x, y) in reach, (path.name, x, y)
        assert redrawn


@pytest.mark.rom
def test_rom_safari_item_ball_on_a_level_a_walk_reaches(game):
    tm, text = _rows(game, FIX / "terra_safari_turn2800.state")
    assert tm.player == (42, 15)
    # before: rows y17 and y18 "blocked x35-49" and "item ball (on another level) (36,17)"
    assert "on another level" not in text
    assert "y18: open x35-43; blocked x44-49" in text
    assert any(t.word == "item ball" and (t.x, t.y) == (36, 17) for t in tm.things)


@pytest.mark.rom
def test_rom_ground_past_a_boulder_stays_as_it_was(game):
    """Victory Road 3F: the floor (3..10,9..10) is reached only past the boulder at (19,15), which no walk of the
    planner passes ("No way to (5,10) was found from here: a boulder at (19,15) is in the way"), so it stays
    blocked; the column x14 the planner does reach is open."""
    tm, text = _rows(game, WP765 / "terra_vr3f_switch.state")
    assert tm.player == (7, 6)
    assert "y9: blocked x0-11; open x12; blocked x13; open x14" in text
    assert "y10: blocked x0-13; open x14" in text
