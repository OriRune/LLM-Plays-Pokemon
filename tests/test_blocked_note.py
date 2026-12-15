"""What stood in the way of a blocked move (WP7.7).

Without the ROM: the sentences for the kinds of tile no early state reaches (a door pressed from
the side, a tile on another level), the loop's switch handling on the fake game (the note joins
the feedback and the history only with ``action_feedback`` and ``tile_grid`` on; with
``tile_grid`` off every prompt is byte-identical to a run with no note; the turn record carries
it whatever the switches say).

With the ROM (``rom``): each sentence on a real state, compared with what the text map shows for
that tile, through ``Gen3Adapter.act``: a ledge from below on Route 1, a person, a sign, a wall,
a wall along the side of a tile, the map edge, water, a counter, a blocked walk, and the cases
where nothing is said.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from harness.core.interfaces import ActResult, Button, Press, WalkTo
from harness.core.runlog import read_trial
from harness.gen3 import tilemap as tmod
from harness.gen3.tilemap import TileMap, Thing, blocked_note
from harness.gen3.profiles import FIRERED_US_V10 as PROFILE
from tests.test_loop import RIGHT, CorridorGame, last_user_text, history_of, run_game

ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"
READER = ROOT / "tests" / "fixtures" / "reader"

NOTE = "A ledge is in the way at (34,12): it can only be jumped down from above."
CONSOLE = ("The tile at (6,5) is blocked (? on the map): it cannot be walked on. "
           "Something there can be looked at: press A while facing it.")


# --- The loop (fake game) -----------------------------------------------------------------

class BumpGame(CorridorGame):
    """Every act reports a blocked move and its note."""

    note: str | None = NOTE

    def act(self, presses, *, auto_advance_text=False):
        result = super().act(presses, auto_advance_text=auto_advance_text)
        return dataclasses.replace(result, blocked_note=self.note)


def _prompts(tmp_path, overrides, game=None):
    model, trial = run_game(tmp_path, game or BumpGame(20), [RIGHT], budget=3, overrides=overrides)
    return [json.dumps(c["messages"]) for c in model.calls], model, trial


def test_note_joins_the_feedback_and_the_history_with_tile_grid_and_action_feedback(tmp_path):
    _, model, trial = _prompts(tmp_path, {"help": {"tile_grid": True}})
    second = last_user_text(model.calls[1])
    assert f"Now at x=1. {NOTE}" in second
    assert f"Now at x=1. {NOTE}" in "\n".join(history_of(model.calls[2]))
    # the record keeps the adapter's own line and the note beside it
    record = read_trial(trial.turns_path.parent).records[0]
    assert record.feedback == "Now at x=1." and record.extra["blocked_note"] == NOTE


def test_note_is_logged_but_not_shown_with_tile_grid_off_and_prompts_are_unchanged(tmp_path):
    with_note, _, trial = _prompts(tmp_path / "a", {"help": {"tile_grid": False}})
    without, _, _ = _prompts(tmp_path / "b", {"help": {"tile_grid": False}}, game=CorridorGame(20))
    assert with_note == without                       # byte-identical prompts
    assert NOTE not in "".join(with_note)
    assert read_trial(trial.turns_path.parent).records[0].extra["blocked_note"] == NOTE


def test_note_is_not_shown_with_action_feedback_off(tmp_path):
    prompts, _, trial = _prompts(tmp_path, {"help": {"tile_grid": True, "action_feedback": False}})
    assert "ledge" not in "".join(prompts)
    assert read_trial(trial.turns_path.parent).records[0].extra["blocked_note"] == NOTE


def test_no_note_leaves_the_record_and_the_feedback_alone(tmp_path):
    game = BumpGame(20)
    game.note = None
    prompts, _, trial = _prompts(tmp_path, {"help": {"tile_grid": True}}, game=game)
    assert "in the way" not in "".join(prompts)
    assert "blocked_note" not in read_trial(trial.turns_path.parent).records[0].extra


# --- The sentences no early state reaches (fake tile map and grid) ------------------------

class FakeProfile:
    def symbol(self, name):
        return 0


class FakeGrid:
    mb = tmod._behaviors(tmod._field_tables(PROFILE))
    player = (2, 2)
    player_elevation = 3

    def __init__(self, *, closed=False, edge=False, other_level=False, behavior=0):
        self.closed, self.edge, self.other_level = closed, edge, other_level
        self.behavior_value = behavior

    def behavior(self, x, y):
        return self.behavior_value

    def elevation(self, x, y):
        return 3

    def closed_between(self, a, direction):
        return self.closed

    def off_map_edge(self, x, y):
        return self.edge

    def classify(self, x, y, elevation):
        return ("." if self.other_level and elevation == 0 else "#"), None, False


def _fake(monkeypatch, cell, *, direction="left", under=".", things=(), press=None, stairs=(), signs=None,
          bgs=None, **grid):
    rows = ["....." for _ in range(5)]
    px, py = 2, 2
    dx, dy = tmod.DIRECTIONS[direction]
    row = list(rows[2 + dy])
    row[2 + dx] = cell
    rows[2 + dy] = "".join(row)
    tm = TileMap((3, 0), 0, 0, tuple(rows), (px, py), direction, under, press=press or {}, things=tuple(things),
                 stairs=frozenset(stairs), signs=signs or {})
    monkeypatch.setattr(tmod, "read_tilemap", lambda bridge, profile, mode_state=None: tm)
    monkeypatch.setattr(tmod, "FieldGrid", lambda *a: FakeGrid(**grid))
    monkeypatch.setattr(tmod, "sign_events", lambda bridge, header: bgs or {})
    return blocked_note(None, FakeProfile(), direction)


def test_a_door_is_walked_up_into(monkeypatch):
    assert _fake(monkeypatch, "D", direction="left") == "A door is in the way at (1,2): walk up into it."
    assert _fake(monkeypatch, "D", direction="up") is None          # up is how a door opens


def test_a_tile_on_another_level(monkeypatch):
    assert _fake(monkeypatch, "#", direction="right", other_level=True) == \
        "The tile at (3,2) is on another level: you cannot step onto it from here."
    assert _fake(monkeypatch, "#", direction="right") == \
        "The tile at (3,2) is blocked (# on the map): it cannot be walked on."


def test_the_edge_of_a_place(monkeypatch):
    assert _fake(monkeypatch, "#", direction="up", edge=True) == \
        "The edge of this place is at (2,1): no other place connects there."


def test_objects_and_people_are_named_as_the_map_names_them(monkeypatch):
    tree = Thing(1, 2, "small tree", "thing")
    assert _fake(monkeypatch, "O", things=[tree]) == \
        "An object (small tree) is in the way at (1,2): face it and press A to check it."
    boulder = Thing(1, 2, "boulder", "thing")      # WP7.69's note, the text map's own since WP7.72
    assert _fake(monkeypatch, "O", things=[boulder]) == \
        ("A boulder is in the way at (1,2): Strength is not in use here, so pressing into it does not move it. "
         "Face it and press A to check it.")
    girl = Thing(1, 2, "girl", "person")
    assert _fake(monkeypatch, "P", things=[girl]) == "A person (girl) is in the way at (1,2)."
    assert _fake(monkeypatch, "P") is None                           # nobody there to name: not guessed


def test_a_walkable_tile_gets_no_note(monkeypatch):
    for cell in (".", ",", "E", "X"):
        assert _fake(monkeypatch, cell) is None


def test_the_mat_you_stand_on_is_added_when_it_needs_another_direction(monkeypatch):
    text = _fake(monkeypatch, "#", under="X", press={(2, 2): "down"})
    assert text == ("The tile at (1,2) is blocked (# on the map): it cannot be walked on. "
                    "You are on an exit mat: press DOWN to use it.")
    text = _fake(monkeypatch, "#", under="X", press={(2, 2): "down"}, stairs=[(2, 2)])
    assert text.endswith("You are on stairs: press DOWN to use it.")
    assert "mat" not in _fake(monkeypatch, "#", direction="down", under="X", press={(2, 2): "down"})


# --- On the real game ---------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


def bump(adapter, state: Path, actions) -> tuple[ActResult, TileMap | None]:
    """Run ``actions`` from ``state``; also the text map as the model would read it afterwards."""
    adapter.bridge.load_state(state)
    adapter.executor.settled, adapter.executor.last_settle = False, None
    result = adapter.act(actions)
    facts, _ = adapter.executor.facts()
    return result, tmod.read_tilemap(adapter.bridge, adapter.executor.profile, facts.mode_state)


@pytest.mark.rom
def test_rom_a_ledge_from_below_on_route_1(adapter):
    r, tm = bump(adapter, READER / "r1_potion.state", [WalkTo(3, 32), Press(Button.UP)])
    assert r.blocked_note == "A ledge is in the way at (3,31): it can only be jumped down from above."
    assert tm.at(3, 31) == "v" and (tm.player, tm.facing) == ((3, 32), "up")     # the map shows that tile as a ledge
    assert r.feedback.endswith("then turned up but could not move from (3,32) into (3,31). On the way you jumped down "
                               "the ledge at (3,31): it can only be jumped down from above.")   # WP7.34
    assert "ledge: jump down over it from above" in tmod.render(tm)


@pytest.mark.rom
def test_rom_a_person(adapter):
    r, tm = bump(adapter, READER / "r1_potion.state", [Press(Button.UP)])
    assert r.blocked_note == "A person (clerk) is in the way at (6,27)."
    assert tm.at(6, 27) == "P" and "clerk (6,27)" in tmod.render(tm)


@pytest.mark.rom
def test_rom_a_sign_and_a_wall(adapter):
    r, tm = bump(adapter, STATES / "s2_pallet_outdoors.state", [WalkTo(3, 7), Press(Button.RIGHT)])
    assert r.blocked_note == ("A sign is in the way at (4,7): signs cannot be walked onto. "
                              "Press A while facing it to read it.")
    assert tm.at(4, 7) == "S"
    r, tm = bump(adapter, STATES / "s1_bedroom.state", [Press(Button.UP)])
    # the game console on the floor: a bg event the game reads with A from any side
    assert r.blocked_note == ("The tile at (6,5) is blocked (? on the map): it cannot be walked on. "
                              "Something there can be looked at: press A while facing it.")
    assert tm.at(6, 5) == "#"


@pytest.mark.rom
def test_rom_a_wall_along_the_side_of_a_tile(adapter):
    r, tm = bump(adapter, STATES / "s1_bedroom.state", [WalkTo(2, 5), Press(Button.UP)])
    assert r.blocked_note == "A wall is in the way between (2,4) and (2,5)."
    assert tm.at(2, 4) == "." and "Wall between: (2,4) and (2,5)" in tmod.render(tm)    # both tiles open, a wall between


@pytest.mark.rom
def test_rom_the_edge_of_the_place(adapter):
    r, tm = bump(adapter, STATES / "s1_bedroom.state", [WalkTo(11, 2), Press(Button.RIGHT)])
    assert r.blocked_note == "The edge of this place is at (12,2): no other place connects there."
    assert tm.at(12, 2) == "#"
    r, tm = bump(adapter, READER / "lab_pokedex.state", [WalkTo(0, 2), Press(Button.LEFT)])
    assert r.blocked_note == "The edge of this place is at (-1,2): no other place connects there."
    # an inside wall one tile on is not the edge; that one has a machine A reads (MB_BLINKING_LIGHTS)
    r, _ = bump(adapter, READER / "lab_pokedex.state", [WalkTo(0, 2), Press(Button.UP)])
    assert r.blocked_note == ("The tile at (0,1) is blocked (? on the map): it cannot be walked on. "
                              "Something there can be looked at: press A while facing it.")
    r = adapter.act([Press(Button.A)])
    assert r.feedback == "Pressed A: a dialog opened from looking at the tile (0,1), where no person stands."
    assert adapter.observe().dialog_text.startswith("Lights in different colors")


@pytest.mark.rom
def test_rom_water_and_a_counter(adapter):
    r, tm = bump(adapter, STATES / "s2_pallet_outdoors.state", [WalkTo(7, 16), Press(Button.DOWN)])
    assert r.blocked_note == "Water is in the way at (7,17): it cannot be walked on."
    assert tm.at(7, 17) == "~"
    r, tm = bump(adapter, READER / "viridian_mart_shopping.state", [Press(Button.LEFT)])
    assert r.blocked_note == "A counter is in the way at (3,3): talk across it."
    assert tm.at(3, 3) == "C"


@pytest.mark.rom
def test_rom_on_stairs_with_another_way_to_use_them(adapter):
    bump(adapter, STATES / "s1_bedroom.state", [WalkTo(10, 2)])       # down the stairs to the 1F, onto its stairs tile
    r = adapter.act([Press(Button.UP)])
    assert r.blocked_note == ("The tile at (10,1) is blocked (# on the map): it cannot be walked on. "
                              "You are on stairs: press RIGHT to use it.")      # the map header says the same


@pytest.mark.rom
def test_rom_a_walk_that_ends_blocked(adapter, monkeypatch):
    from harness.gen3 import pathfind

    # a planner that keeps sending the player into the wall above the bedroom start
    def into_the_wall(terrain, start, elevation, target, **kwargs):
        return pathfind.Route("arrive", target, target, (pathfind.Step("up", (6, 5), "move", 3),) * 3)

    monkeypatch.setattr(pathfind, "plan", into_the_wall)
    r, tm = bump(adapter, STATES / "s1_bedroom.state", [WalkTo(6, 3)])
    assert r.feedback == "Could not walk toward (6,3): the way on from (6,6), where you are, was blocked."   # WP7.39
    assert r.details["walks"][0]["ended"] == "blocked"
    assert r.blocked_note == CONSOLE and tm.at(6, 5) == "#"


@pytest.mark.rom
def test_rom_the_last_blocked_move_counts_and_free_moves_have_no_note(adapter):
    r, _ = bump(adapter, READER / "r1_potion.state", [Press(Button.DOWN, 2)])
    assert r.blocked_note is None and r.stop_event is None
    # a block, then an A that did as the note said and opened the console's text: the note is left out (WP7.94)
    r, _ = bump(adapter, STATES / "s1_bedroom.state", [Press(Button.UP), Press(Button.A)])
    assert r.blocked_note is None and "a dialog opened" in r.feedback
    wall = "The tile at (2,6) is blocked (# on the map): it cannot be walked on."
    r, _ = bump(adapter, STATES / "s1_bedroom.state", [Press(Button.LEFT, 5)])
    assert r.stop_event == "blocked" and r.blocked_note == wall
    # a walk that gets there after a block and an A at it that did nothing: the walk is not blocked, the note stays
    r, _ = bump(adapter, STATES / "s1_bedroom.state", [Press(Button.LEFT, 5), Press(Button.A), WalkTo(8, 8)])
    assert r.blocked_note == wall


@pytest.mark.rom
def test_rom_nothing_is_said_when_no_map_is_on_screen(adapter):
    adapter.bridge.load_state(STATES / "fx_wild_battle_menu.state")
    adapter.executor.settled, adapter.executor.last_settle = False, None
    f, _ = adapter.executor.facts()
    assert blocked_note(adapter.bridge, adapter.executor.profile, "up", f.mode_state) is None
