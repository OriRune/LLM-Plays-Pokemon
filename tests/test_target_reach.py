"""WP7.36: only ground a walk reaches is a side to see (``explore._unseen_sides``), and a held side gives
way to the same side much nearer from where the player is (``NEARER_STEPS``, ``Explorer.target``).

Met in the Gemma 4 12B run of Dec 2, 2026 (``runs/20261202-180958_*``, the first game of the local 12B
past the Boulder Badge; fixtures ``tests/fixtures/target/gemma12_later_*``):

- Route 3, turns 553 to 715: "The north side of this place has not been seen: (11,5)", up to 74 steps
  west, on 82 prompts. What (11,5)'s screen still showed of the north was the trees of the north-west
  corner, which no walk reaches; the north's ground a walk does reach was the way to Route 4 at x=68..75,
  about 10 steps from the player at turn 712. The model found it by itself at turn 721.
- Mt. Moon B2F, turns 801 to 854 (and still going): in a pocket whose only way out is the ladder at
  (17,31) it came down, "The east side of this place has not been seen: (32,29)", then "The west side
  ... (16,29)"; none of the 1,034 tiles of the four sides could be walked to from the pocket.

Without the ROM: the rules on made-up fields. With the ROM (marked ``rom``): the run's turns 701 to 722
and 801 to 854 replayed from its turn-700 and turn-800 checkpoints; the game goes as logged.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround
from harness.core.reply import action_from_json
from harness.gen3.explore import NEARER_STEPS, Explorer, _unseen_sides
from harness.gen3.pathfind import Distances
from tests.test_pathfind import TextTerrain
from tests.test_target import FIELD, _field, _place, _target
from tests.test_wp739 import wp739_old_words

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "target"


# --- ground no walk reaches --------------------------------------------------------------------------

# A field whose top rows are a wood (#) with one path (x=12..13) up to the north edge.
WOOD = TextTerrain(["#" * 12 + ".." + "#" * 16] * 8 + ["." * 30] * 12)


def test_unseen_ground_no_walk_reaches_is_no_side():
    ex = Explorer()
    m = _place(ex, "2.2", "Field", WOOD, seen={(x, y) for x in range(30) for y in range(8, 20)})
    m.rim = {(x, 20) for x in range(30)} | {(x, y) for x in (-1, 30) for y in range(8, 20)}
    up = _unseen_sides(m, Distances(WOOD, (15, 15), 3).tiles)["up"]
    assert up == {(x, y) for x in (12, 13) for y in range(-1, 8)}   # the path and the tiles past the edge
    t = _target(ex, "2.2", WOOD, (25, 15))
    # The nearest tile whose screen shows the path (6 of its tiles), not one under the trees at x=25.
    assert t.text == ("The north side of this place has not been seen: (19,10), 11 steps from here (north-west of "
                      "you), brings more of it into view.")


def test_a_place_with_nothing_a_walk_reaches_left_unseen_has_nothing_left():
    ex = Explorer()
    walled = TextTerrain(["#" * 30] * 8 + ["." * 30] * 12)     # the rows not seen are all wall
    m = _place(ex, "2.2", "Field", walled, seen={(x, y) for x in range(30) for y in range(8, 20)})
    m.rim = {(x, 20) for x in range(30)} | {(x, y) for x in (-1, 30) for y in range(8, 20)}
    m.stood = {(x, y) for x in range(30) for y in range(8, 20)}
    assert _target(ex, "2.2", walled, (15, 15)) is None      # before WP7.36: "The north side ... (15,10)"


# --- a held side, much nearer from here ---------------------------------------------------------------

def test_a_held_side_gives_way_to_the_same_side_much_nearer_once_the_walk_stops_growing():
    ex, m = _field()
    first = _target(ex, "2.2", FIELD, (2, 15))
    assert first.tile == (2, 9) and first.steps == 6
    ex.acts += 1
    t = _target(ex, "2.2", FIELD, (28, 19))                   # one jump far off: the walk grew, kept
    assert t.tile == (2, 9) and t.steps == 36
    ex.acts += 1
    t = _target(ex, "2.2", FIELD, (28, 18))                   # 35 steps, and 10 to the north from here
    assert t.text == ("The north side of this place has not been seen: (28,8), 10 steps from here (north of you), "
                      "brings more of it into view.")
    assert ex.targets_done == [] and ex.held["2.2"].given == ex.acts
    assert 35 - 10 >= NEARER_STEPS


def test_a_held_side_a_little_further_than_another_tile_is_kept():
    ex, m = _field()
    _target(ex, "2.2", FIELD, (15, 15))                       # (15,10), 5 steps
    ex.acts += 1
    t = _target(ex, "2.2", FIELD, (19, 15))                   # 9 steps, and 5 from here: not half or 8 less
    assert t.tile == (15, 10)


# --- the real game ------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


def _replay(adapter, state: str, log: str) -> dict[int, str | None]:
    """The run's own actions (walk_around and menu_choice on, as it ran); the game goes as logged."""
    turns = json.loads((FIX / log).read_text())["turns"]
    adapter.resume(FIX / state)
    lines = {}
    for rec in turns:
        o = adapter.observe()
        assert o.location == rec["location"], rec["turn"]
        lines[rec["turn"]] = adapter.target_text
        if rec["skipped"] or not rec["actions"]:
            continue
        r = adapter.act([action_from_json(x, "actions") for x in rec["actions"]], auto_advance_text=True,
                        walk_around=WalkAround(2.0, 4))
        assert wp739_old_words(r.feedback) == rec["feedback"], rec["turn"]   # WP7.39 words
    return lines


@pytest.mark.rom
def test_rom_route_3_turns_701_to_722_name_the_way_north_not_the_corner(adapter):
    lines = _replay(adapter, "gemma12_later_turn700.state", "gemma12_later_turns_701_722.json")
    logged = {r["turn"]: r["target_text"] for r in json.loads((FIX / "gemma12_later_turns_701_722.json")
                                                                .read_text())["turns"]}
    assert all("(11,5)" in logged[t] for t in range(701, 716))          # logged: 46 to 74 steps west
    assert not any(line and "(11,5)" in line for line in lines.values())
    assert lines[712] == ("The north side of this place has not been seen: (71,8), 5 steps from here "
                          "(north-east of you), brings more of it into view.")   # logged: "(11,5), 67 steps"
    assert lines[721] == logged[721] and lines[722] == logged[722]       # the way out to Route 4


@pytest.mark.rom
def test_rom_mt_moon_b2f_pocket_names_no_side_and_falls_through_to_the_ladder(adapter):
    lines = _replay(adapter, "gemma12_later_turn800.state", "gemma12_later_turns_801_854.json")
    shown = [line for line in lines.values() if line]
    assert shown and all(line.startswith("Ground you have not walked: ") for line in shown)   # logged: sides
    o = adapter.observe()
    assert o.location == "Mt. Moon - B2F"
    key, x, y = adapter._target_at
    ex, m = adapter.explorer, adapter.explorer.maps[key]
    ways = adapter._ways.read(adapter.bridge, adapter.profile, key, (x, y))
    assert all(not tiles for tiles in _unseen_sides(m, ways.tiles).values())
    # The pocket's ground walked too: the line falls through to the ladder it came down.
    m.stood |= {t for t in ways.tiles if m.inside(*t)}
    ex.held.pop(key, None)
    ex.acts += 1
    t = ex.target(key, x, y, ways)
    assert t.kind == "elsewhere" and t.text.startswith(
        "Nothing left here. In Mt. Moon - 1F (2 exits away, first through the stairs or entrance at (17,31), ")
