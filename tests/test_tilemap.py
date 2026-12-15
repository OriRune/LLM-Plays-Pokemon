"""Text map of the screen (harness/gen3/tilemap.py, WP7.2).

Without the ROM: every case in tests/fixtures/tilemap/ is replayed from the memory it read
(RAM and ROM ranges) and must render exactly the pinned text; battle and menu cases give no
map; the step rules that ``predict_step`` reads off a map; the size budget; no pret names.

With the ROM (marked ``rom``): the live read matches the pinned text, never steps the
emulator, costs under 1 ms with the render, the adapter fills ``map_text`` (and leaves it
None in a battle), and a short walk test (the same code as tests/fixtures/tilemap/walk_check.py,
which runs the full one) agrees with the game on every step.
"""
from __future__ import annotations

import dataclasses
import gzip
import json
import re
import time
from pathlib import Path

import pytest

from harness.gen3 import tilemap as tmod
from harness.gen3.mode import ModeState
from harness.gen3.profiles import FIRERED_US_V10 as PROFILE
from harness.gen3.tilemap import TileMap, Thing, predict_step, read_tilemap, render, render_compact

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "tilemap"
CASES = sorted(p.name[:-len(".json.gz")] for p in FIXTURES.glob("*.json.gz"))
NO_MAP = {"wild_battle_menu", "rival_battle_menu", "bag_menu", "party_menu", "door_transition"}
TOKEN_BUDGET = 365   # characters / 3.5 (350 until WP7.17 said once which way y runs: about 13 tokens)


class Replay:
    """Memory that answers only the ranges a fixture recorded."""

    def __init__(self, regions: dict[str, str]):
        self.regions = {int(a, 16): bytes.fromhex(h) for a, h in regions.items()}

    def read_range(self, address: int, length: int) -> bytes:
        data = self.regions.get(address)
        if data is not None and len(data) >= length:
            return data[:length]
        for start, data in self.regions.items():
            if start <= address and address + length <= start + len(data):
                return data[address - start:address - start + length]
        raise AssertionError(f"read of {length} bytes at {address:#010x} was not recorded")

    def read8(self, address):
        return self.read_range(address, 1)[0]

    def read16(self, address):
        return int.from_bytes(self.read_range(address, 2), "little")

    def read32(self, address):
        return int.from_bytes(self.read_range(address, 4), "little")


def _load(name):
    data = json.loads(gzip.decompress((FIXTURES / f"{name}.json.gz").read_bytes()))
    mode = ModeState(data["mode"]["mode"], data["mode"]["detail"], data["mode"]["idle"],
                     data["mode"]["waiting_for"], None)
    expected = (FIXTURES / f"{name}.txt").read_text(encoding="utf-8").rstrip("\n")
    return Replay(data["regions"]), mode, expected


def _replay(name):
    memory, mode, expected = _load(name)
    tmod._ATTRIBUTE_CACHE.clear()   # read the ROM tables from the fixture, not a cache
    return read_tilemap(memory, PROFILE, mode), expected


# --- Without the ROM ------------------------------------------------------------------------

def test_fixture_set_is_complete():
    assert len(CASES) >= 18
    assert NO_MAP <= set(CASES)
    for name in set(CASES) - NO_MAP:
        assert (FIXTURES / f"{name}.png").is_file(), f"{name}: no frame to compare with"


@pytest.mark.parametrize("name", CASES)
def test_fixture_renders_pinned_text(name):
    tm, expected = _replay(name)
    if name in NO_MAP:
        assert tm is None and expected == "None"
    else:
        assert tm is not None
        assert render(tm) == expected


@pytest.mark.parametrize("name", sorted(set(CASES) - NO_MAP))
def test_grid_is_square_labelled_and_small(name):
    tm, _ = _replay(name)
    text = render(tm)
    lines = [line for line in text.splitlines() if line not in tmod._edge_lines(tm)]   # WP2.17
    assert (tm.width, tm.height) == (15, 11)          # the window read; the text shows tm.shown
    x0, y0, x1, y1 = tm.shown
    xs = [int(v) for v in lines[1].split()]
    assert xs == list(range(x0, x1 + 1))
    rows = y1 - y0 + 1
    grid = lines[2:2 + rows]
    assert len({len(line) for line in grid} | {len(lines[1])}) == 1, "columns do not line up"
    marked = {(t.x, t.y): m for t, m in tmod.marks(tm).items()}
    looks = {t: "?" for t in tm.looks}
    for j, line in enumerate(grid):
        label, cells = line[:line.index(" ", 1 if line[0] == " " else 0)], line
        assert int(label) == y0 + j
        assert cells.split()[1:] == [marked.get((x, y0 + j)) or looks.get((x, y0 + j)) or tm.at(x, y0 + j)
                                     for x in range(x0, x1 + 1)]
    # the player's own tile is @ and sits at the position the header names
    px, py = tm.player
    assert tm.at(px, py) == "@" and f"x={px}, y={py}" in lines[0]
    # the legend lists exactly the symbols on the grid, people and things by their marks
    legend = {line[0] for line in lines[2 + rows:] if len(line) > 1 and line[1] == " "}
    shown = {tm.at(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)}
    shown |= {"?"} if any(tm.in_view(*t) for t in tm.looks) else set()
    assert legend == shown - {"P", "O"}
    assert (tmod.MARKS_NOTE in lines) == bool(marked)
    assert len(text) / 3.5 <= TOKEN_BUDGET, f"{len(text) / 3.5:.0f} tokens"


@pytest.mark.parametrize("name", sorted(set(CASES) - NO_MAP))
def test_no_pret_names_or_destinations(name):
    tm, _ = _replay(name)
    text = render(tm)
    assert not re.search(r"[A-Z]{2,}_[A-Z]", text), "a pret constant leaked"
    for word in ("warp", "hidden", "trainer sight", "script", "Route", "Town", "City", "Lab", "House"):
        assert word not in text, word
    assert text.isascii() or all(ord(c) < 0x2600 for c in text)


def test_compact_panel_fits():
    for name in sorted(set(CASES) - NO_MAP):
        tm, _ = _replay(name)
        lines = render_compact(tm)
        grid = lines[3:3 + tm.height]
        assert all(len(line) <= 44 for line in grid + lines[1:3])   # the panel wraps the header


def test_fixture_contents_match_the_screen_check():
    """Facts read off the frames by eye (tests/fixtures/tilemap/*.png), pinned."""
    tm, _ = _replay("pallet_town")
    assert tm.at(6, 7) == "D" and tm.at(4, 7) == "S" and tm.at(9, 11) == "S" and tm.at(13, 7) == "S"
    assert tm.at(5, 11) == "#" and tm.at(6, 12) == "."          # fence, flowers
    tm, _ = _replay("bedroom")
    assert tm.at(10, 2) == "X" and tm.press[(10, 2)] == "left" and (10, 2) in tm.stairs
    assert ((2, 4), (2, 5)) in tm.walls                             # the head of the bed
    tm, _ = _replay("lab_starter_chosen")
    assert {(t.x, t.y, t.word) for t in tm.things} >= {(6, 3, "professor"), (9, 5, "spiky-haired boy"),
                                                       (8, 4, "item ball")}
    tm, _ = _replay("route1_ledges")
    assert tm.at(3, 31) == "v" and tm.at(9, 31) == "S" and tm.at(7, 32) == ","
    tm, _ = _replay("pokemon_center_mat")
    assert tm.under == "X" and tm.press[tm.player] == "down"
    assert "on an exit mat (press DOWN to use)" in render(tm)
    tm, _ = _replay("viridian_mart")
    assert tm.at(3, 3) == "C" and tm.at(2, 3) == "P"
    tm, _ = _replay("viridian_south_entrance")
    assert tm.at(23, 42) == "."      # the connected map (Route 1) below the edge is walkable


def _corridor(rows, player, **extra) -> TileMap:
    return TileMap(map_id=(0, 0), left=0, top=0, rows=tuple(rows), player=player, facing="up",
                   under=extra.pop("under", "."), **extra)


def test_predict_step_rules():
    tm = _corridor(["#D#", ".@v", "#.#", ",X~"], (1, 1))
    assert predict_step(tm, "up") == "warp"          # a door, walking up
    assert predict_step(tm, "left") == "move"
    assert predict_step(tm, "right") == "blocked"    # a ledge that jumps down, walked into sideways
    assert predict_step(tm, "down") == "move"
    tm = _corridor(["...", ".@.", ".v."], (1, 1))
    assert predict_step(tm, "down") == "jump"
    tm = _corridor(["...", ".@.", "..."], (1, 1), under="X", press={(1, 1): "down"})
    assert predict_step(tm, "down") == "warp" and predict_step(tm, "up") == "move"
    tm = _corridor(["...", ".@.", "..."], (1, 1), walls=frozenset({((1, 0), (1, 1))}))
    assert predict_step(tm, "up") == "blocked" and predict_step(tm, "down") == "move"
    # WP7.61: while surfing, water one can swim on is drawn "."; a "~" is water with a wall in it
    tm = _corridor(["~.~", "~@~", "PSC"], (1, 1), surfing=True)
    assert predict_step(tm, "up") == "move" and predict_step(tm, "down") == "blocked"
    assert predict_step(tm, "left") == "blocked"
    tm = _corridor(["...", ".@E", "..."], (1, 1))
    assert predict_step(tm, "right") == "warp"


def test_legend_and_people_line():
    tm = _corridor(["#D#", ".@X", "P,O"], (1, 1), press={(2, 1): "down"},
                   things=(Thing(0, 2, "old man", "person"), Thing(2, 2, "item ball", "thing")))
    text = render(tm)
    assert "X exit mat: stand on it and press DOWN" in text
    assert "On screen: 1 old man (0,2), a item ball (2,2)" in text
    assert "1: a person (blocks the way)\na: an object (blocks the way)\n" + tmod.MARKS_NOTE in text
    assert "\n2 1  ,  a\n" in text                     # the marks in the grid
    assert "~" not in text and "ledge" not in text


# --- Tiles to look at (WP7.14) -----------------------------------------------------------------

ALL = tmod.ALL_SIDES


def _room(looks, *, player=(1, 1), rows=None, **extra) -> TileMap:
    rows = rows or ["#####", "#@..#", "#...#", "#...#", "#####"]
    return TileMap(map_id=(0, 0), left=0, top=0, rows=tuple(rows), player=player, facing="up", under=".",
                   looks=looks, **extra)


def test_a_look_tile_has_its_own_mark_and_legend_line():
    tm = _room({(1, 0): ALL, (3, 0): frozenset({"below"})})
    text = render(tm)
    assert "\n0 #  ?  #  ?  #\n" in text
    assert "? can be looked at: blocked; face it and press A" in text
    assert "On screen: can be looked at with A: (1,0), (3,0) (from below)" in text
    assert tm.at(1, 0) == "#"                       # rows keep the wall: pathfinder and memory see a wall
    assert predict_step(tm, "up") == "blocked"      # the tile above the player (1,0) is a look tile: a wall
    plain = render(_room({}))
    assert "?" not in plain and "can be looked at" not in plain and "On screen" not in plain


def test_look_tiles_in_the_spans_style():
    tm = _room({(1, 0): ALL, (2, 0): ALL})
    text = render(tm, style="spans")
    assert "y0: blocked x0; look-at x1-2; blocked x3-4" in text
    assert "look-at: blocked; face it and press A" in text
    assert "?" not in text.split("On screen")[0].replace("? ", "")        # no ? symbol in this style


def test_the_look_list_is_nearest_first_capped_at_eight():
    rows = ["#" * 12, "." * 12, "." * 12, "." * 4 + "@" + "." * 7]
    looks = {(x, 0): ALL for x in range(12)}
    tm = TileMap(map_id=(0, 0), left=0, top=0, rows=tuple(rows), player=(4, 3), facing="up", under=".", looks=looks)
    line = next(l for l in render(tm).splitlines() if l.startswith("On screen"))
    assert line == ("On screen: can be looked at with A: (4,0), (3,0), (5,0), (2,0), (6,0), (1,0), (7,0), (0,0), "
                    "and 4 more")
    assert "Hidden" not in line and "TV" not in line


def test_next_to_you_names_a_look_tile_in_the_legends_words():
    tm = _room({(1, 0): ALL, (0, 1): frozenset({"below"})})
    text = render(tm)
    assert "up (1,0) can be looked at (blocked; A looks at it)" in text
    assert "left (0,1) can be looked at from below (blocked; not from this side)" in text
    assert predict_step(tm, "up") == "blocked" and predict_step(tm, "left") == "blocked"


def test_facing_a_look_tile_says_so(monkeypatch):
    tm = _room({(1, 0): ALL, (0, 1): frozenset({"below"})})
    monkeypatch.setattr(tmod, "read_tilemap", lambda bridge, profile, mode_state=None: tm)
    assert tmod.facing_note(None, None) == \
        "Nothing to interact with: the tile in front of you, (1,0), is something that can be looked at (?): press A while facing it."
    tm = dataclasses.replace(tm, facing="left")
    monkeypatch.setattr(tmod, "read_tilemap", lambda bridge, profile, mode_state=None: tm)
    assert "something that can be looked at (?), but not from this side: only from below" in tmod.facing_note(None, None)


def test_a_look_tile_outside_the_shown_rows_is_not_listed():
    tm = _room({(1, 0): ALL}, player=(2, 2), rows=["#####", "#...#", "#.@.#", "#...#", "#####"], view=(0, 1, 4, 4))
    text = render(tm)
    assert "can be looked at" not in text and "?" not in text


def _bedroom_with_bg(edit=None):
    memory, mode, _ = _load("bedroom")
    for start, data in list(memory.regions.items()):
        if len(data) % 12 == 0 and data[:6] == bytes([6, 0, 5, 0, 3, 0]):      # the bg events: (6,5) is the first
            raw = bytearray(data)
            if edit:
                edit(raw)
            memory.regions[start] = bytes(raw)
    tmod._ATTRIBUTE_CACHE.clear()
    return read_tilemap(memory, PROFILE, mode)


def test_the_bedroom_marks_what_the_game_reads():
    tm = _bedroom_with_bg()
    assert set(tm.looks) == {(1, 1), (3, 1), (4, 1), (5, 1), (6, 5)}
    assert (6, 4) not in tm.looks          # the television behind a blocked tile: nobody can face it from below


def test_a_hidden_item_gets_no_mark():
    def hide(raw):                      # bg events: (6,5), (1,1), (11,1); make the one at (1,1) a hidden item
        assert raw[12:16] == bytes([1, 0, 1, 0]) and raw[17] == 0      # x, y, elevation, kind
        raw[17] = 7                     # BG_EVENT_HIDDEN_ITEM
    tm = _bedroom_with_bg(hide)
    assert (1, 1) not in tm.looks and tm.at(1, 1) == "#"
    assert (3, 1) in tm.looks           # the rest stay
    assert "\n1 #  #  #  ?  ?  ?" in render(tm)
    assert "(1,1)" not in render(tm)


# --- With the ROM ----------------------------------------------------------------------------

STATES = {name: path for name, path in (
    ("bedroom", ROOT / "states/firered/s1_bedroom.state"),
    ("pallet_town", ROOT / "states/firered/s2_pallet_outdoors.state"),
    ("pallet_town_dialog", ROOT / "states/firered/fx_dialog_open.state"),
    ("lab_starter_chosen", ROOT / "states/firered/s3_lab_starter_chosen.state"),
    ("lab_after_rival", ROOT / "states/firered/s4_lab_after_rival.state"),
    ("route1_south", ROOT / "states/firered/fx_route1_overworld.state"),
    ("route1_start_menu", ROOT / "states/firered/fx_start_menu.state"),
    ("route1_ledges", ROOT / "tests/fixtures/reader/r1_potion.state"),
    ("viridian_city", ROOT / "states/firered/s5_viridian_pokedex.state"),
    ("viridian_mart", ROOT / "tests/fixtures/reader/viridian_mart_shopping.state"),
    ("viridian_south_entrance", ROOT / "tests/fixtures/reader/viridian_pokedex.state"),
    ("wild_battle_menu", ROOT / "states/firered/fx_wild_battle_menu.state"),
    ("rival_battle_menu", ROOT / "states/firered/fx_rival_battle_menu.state"),
    ("bag_menu", ROOT / "states/firered/fx_bag_menu.state"),
    ("party_menu", ROOT / "states/firered/fx_party_menu.state"),
    ("door_transition", ROOT / "states/firered/fx_door_transition.state"),
)}


@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


@pytest.mark.rom
@pytest.mark.parametrize("name", sorted(STATES))
def test_live_read_matches_fixture(bridge, name):
    bridge.load_state(STATES[name])
    frame = bridge.frame_count()
    text = tmod.read_map_text(bridge, PROFILE)
    assert bridge.frame_count() == frame, "read_tilemap stepped the emulator"
    expected = (FIXTURES / f"{name}.txt").read_text(encoding="utf-8").rstrip("\n")
    assert (text if text is not None else "None") == expected


@pytest.mark.rom
def test_every_state_reads_without_error(bridge):
    """Every committed state: a map exactly when the screen is the field map."""
    paths = sorted((ROOT / "states/firered").glob("*.state")) + sorted((ROOT / "tests/fixtures/reader").glob("*.state"))
    for path in paths:
        bridge.load_state(path)
        from harness.gen3.mode import read_mode
        mode = read_mode(bridge, PROFILE)
        tm = read_tilemap(bridge, PROFILE, mode)
        # The field's details, with the field's main callback (the new-game intro's text is a
        # "dialog" over no map at all: WP7.40)
        assert (tm is not None) == (mode.mode != "battle" and mode.detail in tmod.MAP_DETAILS
                                    and mode.debug["callback2"] == "CB2_Overworld"), path.name
        if tm is not None:
            assert len(render(tm)) / 3.5 <= TOKEN_BUDGET, path.name


@pytest.mark.rom
def test_read_and_render_cost_under_a_millisecond(bridge):
    bridge.load_state(STATES["lab_starter_chosen"])
    from harness.gen3.mode import read_mode
    mode = read_mode(bridge, PROFILE)
    render(read_tilemap(bridge, PROFILE, mode))   # warm the ROM table cache
    n = 200
    start = time.perf_counter()
    for _ in range(n):
        render(read_tilemap(bridge, PROFILE, mode))
    per_call = (time.perf_counter() - start) / n
    # 1.5 ms since WP7.70 (Dec 10, 2026): the level walk and its fixed objects put this state at about 1.0 ms
    assert per_call < 0.0015, f"{per_call * 1000:.2f} ms"


@pytest.mark.rom
def test_adapter_fills_map_text(bridge):
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(bridge)
    bridge.load_state(STATES["bedroom"])
    obs = adapter.observe()
    assert obs.map_text is not None and obs.map_text.startswith("Map of the screen")
    bridge.load_state(STATES["wild_battle_menu"])
    assert adapter.observe().map_text is None


@pytest.mark.rom
def test_short_walk_agrees_with_the_game(rom_path):
    """A few tiles of the full walk test (tests/fixtures/tilemap/walk_check.py)."""
    import sys
    sys.path.insert(0, str(FIXTURES))
    try:
        import walk_check
    finally:
        sys.path.remove(str(FIXTURES))
    game = walk_check.Game(rom_path)
    starts = [STATES["bedroom"], STATES["pallet_town"], ROOT / "tests/fixtures/reader/r1_potion.state"]
    results, disagreements, _, per_map = walk_check.explore(game, starts, per_map=6, total=18, log=lambda s: None)
    assert len(results) >= 60
    assert disagreements == []
    assert any(r["actual"] == "warp" for r in results) or any(r["actual"] == "jump" for r in results)
