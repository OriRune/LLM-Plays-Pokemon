"""WP7.62: dark caves (Rock Tunnel without Flash).

In the Codex Sol game of Dec 8, 2026 (``runs/20261208-025240_gpt-6.2-sol_resume_full``, Rock Tunnel, turns 1040
to 1190) the screen was black but for a circle about one tile around the player (``frames/001043.png``), while
the text map gave the full 15 x 11 window and "Explored so far" marked all of it seen; the model wrote "Rock
Tunnel is nearly pitch black, but the map still shows a passage heading east."

The game (pret): ``gSaveBlock1Ptr->flashLevel`` is 4 on a map whose header has ``cave`` set unless
``FLAG_SYS_FLASH_ACTIVE`` (``SetDefaultFlashLevel``), 0 after Flash; ``sFlashLevelToRadius`` gives the circle's
radius in pixels, drawn as window 0 around (120, 80) by ``SetFlashScanlineEffectWindowBoundaries``; outside it
only BG0 is drawn (``WINOUT_WIN01_BG0``), so no map tile and no sprite.

Without the ROM: the lit circle, the renderings of a dark tile map, the memory cut back to the light. With the
ROM (``rom``): the Sol checkpoints of turns 1050 (Rock Tunnel 1F, dark) and 1100 (B1F, dark, an old memory) and
the Terra game's turn 1650 (``runs/20261208-035148_gpt-6.1-terra_resume_full``, B1F after Flash, in a battle),
each with its adapter sidecar less ``transcript``, ``learned`` and ``clues``.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.gen3 import explore as E
from harness.gen3.tilemap import (DARK, DARK_LINE, DIRECTIONS, LIT_MIN_PIXELS, STYLES, TileMap, flash_level,
                                  lit_offsets, lit_reach, predict_step, read_tilemap, render)

FIX = Path(__file__).resolve().parent / "fixtures" / "wp762"
SOL_1F = FIX / "sol_rock1f_turn1050.state"          # Rock Tunnel 1F (34,15), dark
SOL_B1F = FIX / "sol_rockb1f_turn1100.state"        # Rock Tunnel B1F (27,12), dark, on the stairs it came by
TERRA_B1F = FIX / "terra_rockb1f_turn1650.state"    # Rock Tunnel B1F after Flash, a wild battle on
ONE_TILE = DARK_LINE.format(n=1, tiles="tile")
NINE = frozenset((dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1))


# --- the circle ------------------------------------------------------------------------------------

def test_the_darkest_light_is_the_three_by_three_tiles_around_the_player():
    assert lit_offsets(4) == NINE
    assert lit_reach(4) == 1
    sizes = [len(lit_offsets(level)) for level in (4, 3, 2, 1)]
    assert sizes == sorted(sizes) and sizes[0] < sizes[-1]
    for level in (1, 2, 3, 4):           # the four neighbours are always lit: "Next to you" stays true
        assert all(d in lit_offsets(level) for d in DIRECTIONS.values())
    assert lit_reach(3) == 2


# --- the renderings --------------------------------------------------------------------------------

def _dark_map() -> TileMap:
    """A level-3 light (the 5 x 5 tiles around the player) in a 7 x 7 window: its outer ring is dark."""
    rows = ["#######",
            "##...##",
            "#.....#",
            "#..@...",
            "#.....#",
            "##...##",
            "#######"]
    lit = frozenset((3 + dx, 3 + dy) for dx, dy in lit_offsets(3))
    cells = [[c if (x, y) in lit else DARK for x, c in enumerate(r)] for y, r in enumerate(rows)]
    return TileMap(map_id=(1, 81), left=0, top=0, rows=tuple("".join(r) for r in cells), player=(3, 3),
                   facing="right", under=".", lit=lit, dark_reach=2, view=(0, 0, 6, 6))


def test_every_style_begins_with_the_dark_line_and_draws_the_dark():
    tm = _dark_map()
    assert DARK in "".join(tm.rows)
    for style in STYLES:
        text = render(tm, style=style)
        assert text.splitlines()[0] == "It is dark here: you can see only about 2 tiles around you."
        assert "Flash" not in text and "FLASH" not in text
    assert "% dark: too dark to see what is there" in render(tm, style="grid")
    assert "dark x0" in render(tm, style="spans")
    rays = render(tm, style="rays")
    assert "right: open 1 to 2 steps away, then dark 3 steps away (6,3)" in rays
    lit = render(TileMap(map_id=(1, 81), left=0, top=0, rows=("...", ".@.", "..."), player=(1, 1), facing="up",
                         under="."))
    assert not lit.startswith("It is dark")


def test_the_neighbours_say_what_a_press_does_in_the_dark():
    tm = _dark_map()
    assert predict_step(tm, "right") == "move" and predict_step(tm, "up") == "move"


# --- the memory ------------------------------------------------------------------------------------

def test_an_old_memory_is_cut_back_to_the_light_around_the_tiles_stood_on():
    m = E.MapMemory("1.81", "Rock Tunnel - 1F", 40, 40)
    m.closed = {"up", "down", "left", "right"}
    m.stood = {(10, 10), (11, 10), (12, 10)}
    m.seen = {(x, y) for x in range(3, 20) for y in range(5, 16)}       # the old 15 x 11 windows
    m.edges = {"up", "left"}
    m.exits[(18, 6)] = E.Exit(E.K_ENTRANCE)                            # only ever "seen" in the dark
    m.exits[(10, 10)] = E.Exit(E.K_ENTRANCE, came_from="Route 10", uses=1)
    m.people[3] = E.Person("hiker", "person", 4, 14)
    m.people[4] = E.Person("hiker", "person", 5, 14, talked=True, talks=1)
    E._relight(m, set(NINE))
    assert m.seen == {(x, y) for x in range(9, 14) for y in range(9, 12)}
    assert set(m.exits) == {(10, 10)} and set(m.people) == {4}
    assert m.edges == set()


def test_the_darkness_is_kept_with_the_memory():
    m = E.MapMemory("1.81", "Rock Tunnel - 1F", 40, 40)
    m.seen, m.stood, m.dark = {(1, 1)}, {(1, 1)}, 1
    back = E.MapMemory.from_json("1.81", m.to_json())
    assert back.dark == 1
    assert "dark" not in E.MapMemory("1.0", "Pallet Town", 24, 20).to_json()


# --- the game --------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


@pytest.fixture(scope="module")
def adapter(bridge):
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(bridge, map_style="rays", menu_choice=True, choice_types=False)


def _act(adapter, *items):
    from harness.core.interfaces import WalkAround
    from harness.core.reply import action_from_json
    r = adapter.act([action_from_json(i, "actions") for i in items], auto_advance_text=True,
                    walk_around=WalkAround(2.0, 4))
    return r, adapter.observe()


def _player(adapter):
    tm = read_tilemap(adapter.bridge, adapter.profile)
    return tm.player


def _frame_tiles(bridge) -> dict[tuple[int, int], int]:
    """Pixels not black in each tile of the frame, by (dx, dy) from the player's tile at (112, 72)."""
    img = bridge.frame().convert("RGB")
    px = img.load()
    out = {}
    for dy in range(-5, 6):
        for dx in range(-7, 8):
            x0, y0 = 112 + 16 * dx, 72 + 16 * dy
            n = sum(1 for y in range(max(y0, 0), min(y0 + 16, 160)) for x in range(x0, x0 + 16)
                    if 0 <= x < 240 and sum(px[x, y]) > 30)
            if n:
                out[(dx, dy)] = n
    return out


@pytest.mark.rom
def test_the_lit_tiles_are_the_ones_the_frame_shows(adapter, bridge):
    adapter.resume(SOL_1F)
    adapter.observe()
    for step in (None, {"button": "UP", "count": 1}, {"button": "LEFT", "count": 2}):
        if step is not None:
            _act(adapter, step)
        bridge.step(1)
        tm = read_tilemap(bridge, adapter.profile)
        shown = _frame_tiles(bridge)
        px, py = tm.player
        assert {d for d, n in shown.items() if n >= LIT_MIN_PIXELS} == {(x - px, y - py) for x, y in tm.lit} == NINE
        assert set(shown) - NINE <= {(0, 2)} and shown.get((0, 2), 0) < LIT_MIN_PIXELS   # the 12-pixel sliver


@pytest.mark.rom
def test_t1043_the_map_shows_only_the_light_in_every_style(adapter, bridge):
    adapter.resume(SOL_1F)
    o = adapter.observe()
    assert o.location == "Rock Tunnel - 1F" and flash_level(bridge, adapter.profile) == 4
    tm = read_tilemap(bridge, adapter.profile)
    assert tm.player == (34, 15) and tm.lit == frozenset((34 + dx, 15 + dy) for dx, dy in NINE)
    assert tm.shown == (33, 14, 35, 16) and not tm.things
    for style in STYLES:
        text = render(tm, style=style)
        assert text.splitlines()[0] == ONE_TILE
        for x in list(range(26, 33)) + list(range(36, 42)):
            assert f"x{x}" not in text and f"({x}," not in text
    assert o.map_text.splitlines()[0] == ONE_TILE and o.map_memory_text.splitlines()[0] == ONE_TILE
    assert "right: open 1 step away (35,15), then the dark" in o.map_text
    assert "Next to you: up (34,14) open, down (34,16) blocked, left (33,15) open, right (35,15) open" in o.map_text


@pytest.mark.rom
def test_next_to_you_stays_true_as_the_player_walks_in_the_dark(adapter, bridge):
    adapter.resume(SOL_1F, keep_memory=False)
    adapter.observe()
    for step in ({"button": "UP", "count": 2}, {"button": "LEFT", "count": 3}, {"button": "DOWN", "count": 1},
                 {"button": "RIGHT", "count": 4}):
        r, o = _act(adapter, step)
        tm = read_tilemap(bridge, adapter.profile)
        if tm is None:
            break                       # a wild battle
        px, py = tm.player
        for d, (dx, dy) in DIRECTIONS.items():
            assert (px + dx, py + dy) in tm.lit and tm.at(px + dx, py + dy) != DARK
            assert predict_step(tm, d) in ("move", "blocked", "jump", "warp", "read")


@pytest.mark.rom
def test_the_memory_sees_only_what_was_lit_and_walks_keep_to_it(adapter, bridge):
    adapter.resume(SOL_1F, keep_memory=False)
    o = adapter.observe()
    m = adapter.explorer.maps["1.81"]
    assert m.dark == 1 and m.seen == {(34 + dx, 15 + dy) for dx, dy in NINE}
    assert "Not seen yet: how far this place goes to the north, south, west and east." in o.explored_text
    # WP7.76: no side is named from a tile whose light cannot reach that side's end (it had named the edge of the
    # light, and in Terra's Rock Tunnel B1F the line moved a tile or two at a time for about 400 turns)
    assert o.target_text is None or "side of this place has not been seen" not in o.target_text
    # a walk to a tile never seen: nothing pressed, nothing said of what is there
    r, o = _act(adapter, {"walk_to": [40, 15]})
    assert r.feedback == "(40,15) has not been seen: it is dark here, and a walk goes only over ground you have seen."
    assert _player(adapter) == (34, 15)
    r, o = _act(adapter, {"button": "RIGHT", "count": 3})
    assert r.feedback == "Moved 3 steps right."
    assert m.seen == {(x + dx, 15 + dy) for x in range(34, 38) for dx, dy in NINE}
    assert m.stood >= {(34, 15), (35, 15), (36, 15), (37, 15)}
    # walks, step counts and the explored text go over ground seen only
    key, _, _, ways = adapter._last_ways
    assert set(ways.tiles) <= m.seen
    r, o = _act(adapter, {"walk_to": [33, 14]})
    assert r.feedback == "Walked 5 steps to (33,14)."
    # a blocked run is not walked around into the dark
    r, o = _act(adapter, {"button": "UP", "count": 6})
    assert "has not been seen: it is dark here, and a way around goes only over ground you have seen." in r.feedback
    assert "dark" in adapter.explorer.to_json()["maps"]["1.81"]


@pytest.mark.rom
def test_an_old_memory_of_the_dark_is_cut_back_and_the_target_stays_here(adapter, bridge):
    # Saved at turn 1100 with every window marked seen: the cracked rocks at (24,7), (27,4) and (27,6), 5 to 8
    # tiles north of anywhere stood, were "not checked yet", the target sent the player back up the stairs.
    adapter.resume(SOL_B1F)
    o = adapter.observe()
    m = adapter.explorer.maps["1.82"]
    assert m.dark == 1
    for x, y in m.seen:
        assert any(abs(x - sx) <= 1 and abs(y - sy) <= 1 for sx, sy in m.stood)
    assert "cracked rock" not in o.explored_text
    # WP7.76: no side of B1F is named in the dark from where the light cannot reach its end; 1F's memory was not
    # read dark since WP7.62, so its south side still counts as the whole screen would show it
    assert o.target_text == ("Nothing left here that the light shows. In Rock Tunnel - 1F (west part) (through the "
                             "stairs or entrance at (27,12), 1 step from here to (27,13) (south of you), then step UP "
                             "onto it): the south side has not been seen.")


@pytest.mark.rom
def test_flash_brings_the_whole_map_back(adapter, bridge):
    # Terra used Flash in Rock Tunnel 1F (T1611); the light held down the stairs to B1F
    adapter.resume(TERRA_B1F)
    r, o = _act(adapter, {"choose": "RUN"})
    assert o.mode == "overworld" and o.location == "Rock Tunnel - B1F"
    assert flash_level(bridge, adapter.profile) == 0
    tm = read_tilemap(bridge, adapter.profile)
    assert tm.lit is None and tm.width == 15 and tm.height == 11 and DARK not in "".join(tm.rows)
    assert not o.map_text.startswith("It is dark")
    # Sol's dark save, lit as Flash lights it (flashLevel set to 0, what EventScript_FldEffFlash ends with)
    adapter.resume(SOL_1F, keep_memory=False)
    adapter.observe()
    m = adapter.explorer.maps["1.81"]
    assert len(m.seen) == 9
    sb1 = bridge.read32(adapter.profile.symbol("gSaveBlock1Ptr"))
    bridge.write_range(sb1 + 0x30, bytes([0]))
    o = adapter.observe()
    tm = read_tilemap(bridge, adapter.profile)
    assert tm.lit is None and not o.map_text.startswith("It is dark")
    assert m.dark == 0 and len(m.seen) > 100
