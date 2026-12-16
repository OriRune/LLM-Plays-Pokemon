"""What a walk ended beside, signs read again, and where "already at" is (WP7.21).

In the Gemma 4 E4B run of Nov 30, 2026 (``runs/20261130-011818_gemma-4-E4B-it-Q4_0_open_run_full``)
the model sent ``walk_to [4,7]`` 38 times in Pallet Town: (4,7) is the sign "RED's house". It read
that sign about 39 times with the same feedback each time, and a walk toward the wall (5,7) beside
the house door ended with only "You are at (5,8), next to (5,7), facing up." (turn 199, no note),
so the model went on calling (5,7) a door. Three things answer it:

1. ``tilemap.blocked_note(..., target=True)``: a walk_to whose target cannot be stood on and that
   ended beside it says what that tile is, in the words of a blocked move's note.
2. ``Explorer.same_sign_note``: from the third reading in a row with the same text.
3. "You are already at (x,y) in <place>."

The ``rom`` tests play through ``Gen3Adapter`` from the run's turn-150 (Pallet Town, beside the
house door) and turn-200 (house 1F) checkpoints, copied to ``tests/fixtures/signs/``, and from the
bedroom state; every case was checked against the frame while writing them.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkTo
from harness.gen3.explore import Explorer, MapMemory, SignReading, SignReads
from harness.gen3.tilemap import TileMap

A, U, D = Button.A, Button.UP, Button.DOWN
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "signs"
ROOT = Path(__file__).resolve().parent.parent


def window(rows, player, facing="up"):
    return TileMap(map_id=(1, 1), left=0, top=0, rows=tuple(rows), player=player, facing=facing, under=".")


TM = window([".S...", ".@...", "....."], (1, 1))


def _read(ex: Explorer, *boxes: str, x: int = 1, y: int = 0) -> str | None:
    """One act: a reading of the sign at (x, y) over ``boxes``, then a free reading."""
    ex.begin_act()
    for box in boxes:
        ex.update("1.1", "Town", 1, 1, TM, (20, 20), "A", sign=SignReading(x, y, box))
    ex.update("1.1", "Town", 1, 1, TM, (20, 20), "A")
    return ex.same_sign_note()


# --- the memory ------------------------------------------------------------------------------

def test_a_sign_read_the_same_three_times_says_so():
    ex = Explorer()
    ex.update("1.1", "Town", 1, 1, TM, (20, 20), None)
    notes = [_read(ex, "RED's house") for _ in range(5)]
    assert notes == [None, None,
                     'The sign at (1,0) showed the same text as the last 2 times you read it ("RED\'s house").',
                     'The sign at (1,0) showed the same text as the last 3 times you read it ("RED\'s house").',
                     'The sign at (1,0) showed the same text as the last 4 times you read it ("RED\'s house").']
    r = ex.maps["1.1"].sign_reads[(1, 0)]
    assert (r.reads, r.same) == (5, 5)
    # an act with no reading says nothing
    ex.begin_act()
    ex.update("1.1", "Town", 1, 1, TM, (20, 20), "A")
    assert ex.same_sign_note() is None


def test_boxes_count_as_one_reading_and_a_changed_text_starts_again():
    ex = Explorer()
    ex.update("1.1", "Town", 1, 1, TM, (20, 20), None)
    long = ("TRAINER TIPS", "Catch POKéMON and expand your collection.", "The more you have, the easier it is.")
    assert [_read(ex, *long) for _ in range(3)][-1] == \
        'The sign at (1,0) showed the same text as the last 2 times you read it ("TRAINER TIPS Catch POKéMON and...").'
    assert ex.maps["1.1"].sign_reads[(1, 0)].reads == 3
    # a box caught while still printing is the start of the whole one: the same reading
    assert _read(ex, "TRAINER", *long) is not None
    # a different text: counted again from one
    assert _read(ex, "Something else") is None and ex.maps["1.1"].sign_reads[(1, 0)].same == 1
    # the other half of a two-tile sign counts with the half that was read first
    ex2 = Explorer()
    ex2.update("1.1", "Town", 1, 1, TM, (20, 20), None)
    _read(ex2, "PALLET TOWN")
    _read(ex2, "PALLET TOWN", x=2)
    assert _read(ex2, "PALLET TOWN") == \
        'The sign at (1,0) showed the same text as the last 2 times you read it ("PALLET TOWN").'
    assert set(ex2.maps["1.1"].sign_reads) == {(1, 0)}


def test_a_reading_cut_by_a_state_load_is_not_counted():
    ex = Explorer()
    ex.update("1.1", "Town", 1, 1, TM, (20, 20), None)
    ex.begin_act()
    ex.update("1.1", "Town", 1, 1, TM, (20, 20), "A", sign=SignReading(1, 0, "RED's house"))
    ex.forget_position()
    ex.update("1.1", "Town", 1, 1, TM, (20, 20), None)
    assert ex.signs_done == [] and ex.maps["1.1"].sign_reads == {}


def test_counts_are_saved_merged_and_old_sidecars_load():
    ex = Explorer()
    ex.update("1.1", "Town", 1, 1, TM, (20, 20), None)
    for _ in range(3):
        _read(ex, "RED's house")
    saved = json.loads(json.dumps(ex.to_json()))
    reads = saved["maps"]["1.1"]["sign_reads"]
    assert len(reads) == 1 and reads[0][:4] == [1, 0, 3, 3]
    fresh = Explorer()
    fresh.merge_json(saved)
    assert fresh.to_json() == ex.to_json()
    # the next reading after a load goes on from the saved count
    fresh.update("1.1", "Town", 1, 1, TM, (20, 20), None)
    assert _read(fresh, "RED's house").endswith('the last 3 times you read it ("RED\'s house").')
    # a live count ahead of the saved one is kept
    ex2 = Explorer()
    ex2.merge_json(fresh.to_json())
    ex2.merge_json(saved)
    assert ex2.maps["1.1"].sign_reads[(1, 0)].reads == 4
    # a memory with no readings writes no key, and one from before WP7.21 loads with none
    assert "sign_reads" not in Explorer().to_json().get("maps", {}).get("1.1", {})
    old = json.loads((FIXTURES / "e4b_turn150.state.adapter.json").read_text())["exploration"]
    assert all("sign_reads" not in m for m in old["maps"].values())
    loaded = Explorer()
    loaded.merge_json(old)
    assert all(m.sign_reads == {} for m in loaded.maps.values())
    assert SignReads.from_json([2]) == SignReads(2, 0, None)
    assert MapMemory.from_json("1.1", saved["maps"]["1.1"]).sign_reads[(1, 0)].reads == 3


# --- the real game ------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, name: str):
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(bridge)
    adapter.load_checkpoint(FIXTURES / name)
    return adapter


def _act(adapter, *items):
    result = adapter.act(list(items), auto_advance_text=True)
    o = adapter.observe()
    return result, o, (o.facts["x"], o.facts["y"], o.facts["facing"])


@pytest.mark.rom
def test_rom_a_walk_to_a_wall_or_a_sign_says_what_it_is(bridge):
    adapter = _adapter(bridge, "e4b_turn150.state")
    o = adapter.observe()
    assert o.location == "Pallet Town" and (o.facts["x"], o.facts["y"]) == (6, 8)
    # turn 199: the wall beside the door of the house
    r, _, at = _act(adapter, WalkTo(5, 7))
    assert at == (5, 8, "up")
    assert r.feedback == "Walked 1 step to (5,8), next to (5,7), facing up."
    assert r.blocked_note == "The tile at (5,7) is blocked (# on the map): it cannot be walked on."
    # again, standing there already: no press, the same note
    r, _, _ = _act(adapter, WalkTo(5, 7))
    assert r.feedback == "You are at (5,8), next to (5,7), facing up." and r.executed == (WalkTo(5, 7),)
    assert r.blocked_note == "The tile at (5,7) is blocked (# on the map): it cannot be walked on."
    # turns 66 and 179: the sign from its left, where walking into it does not read it
    r, _, at = _act(adapter, WalkTo(3, 7))
    assert at[:2] == (3, 7) and r.blocked_note is None
    r, _, at = _act(adapter, WalkTo(4, 7))
    assert at == (3, 7, "right") and r.seen_text == ()
    assert r.feedback == "You are at (3,7), next to (4,7), facing right."
    # read before in this game (the app's first game, item 7: the note says what it said)
    assert r.blocked_note == 'A sign is at (4,7): signs cannot be walked onto. You have read it: "RED\'s house".'
    # with an A after the walk, the A is what the act ends on: it read the sign, and no note is given
    r, _, _ = _act(adapter, WalkTo(4, 7), Press(A))
    assert r.seen_text == ("RED's house",) and r.blocked_note is None
    # from below, the step that leaves the player facing it opens it: the feedback says so, no note
    _act(adapter, WalkTo(4, 9))
    r, _, at = _act(adapter, WalkTo(4, 7))
    assert at == (4, 8, "up") and r.seen_text == ("RED's house",) and r.blocked_note is None
    assert r.feedback.startswith("Walked 1 step toward (4,7), then a step up brought you face to face with the sign at (4,7), "
                                 "and the game opened it.")
    # a person and water
    r, _, _ = _act(adapter, WalkTo(5, 15))
    assert r.feedback == "Walked 7 steps to (4,15), next to (5,15), facing right."
    assert r.blocked_note == "A person (woman) is at (5,15)."
    r, _, _ = _act(adapter, WalkTo(7, 18))
    assert r.feedback == "Walked 5 steps to (6,18), next to (7,18), facing right."
    assert r.blocked_note == "Water is at (7,18): it cannot be walked on."


@pytest.mark.rom
def test_rom_a_tile_to_look_at_and_a_door(bridge):
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(bridge)
    bridge.load_state(ROOT / "states" / "firered" / "s1_bedroom.state")
    adapter.explorer.forget_position()
    o = adapter.observe()
    assert o.location == "Pallet Town - your house 2F" and (o.facts["x"], o.facts["y"]) == (6, 6)
    r, _, _ = _act(adapter, WalkTo(6, 5))        # the SNES under the TV, already faced
    assert r.feedback == "You are at (6,6), next to (6,5), facing up."
    assert r.blocked_note == ("The tile at (6,5) is blocked (? on the map): it cannot be walked on. "
                              "Something there can be looked at: press A while facing it.")
    r, _, _ = _act(adapter, WalkTo(7, 1))
    assert r.blocked_note == "The tile at (7,1) is blocked (# on the map): it cannot be walked on."
    # the stairs are walked onto as before: the map changes, and the note is the way back
    r, o, _ = _act(adapter, WalkTo(10, 2))
    assert o.location == "Pallet Town - your house 1F"
    assert r.blocked_note == "You are on the stairs back to Pallet Town - your house 2F: RIGHT goes back there."


@pytest.mark.rom
def test_rom_the_sign_read_again_and_again(bridge):
    adapter = _adapter(bridge, "e4b_turn150.state")
    _act(adapter, WalkTo(4, 8))
    notes = []
    for item in (Press(U), Press(A), Press(A), WalkTo(4, 7), Press(A), Press(D), Press(U)):
        r, _, _ = _act(adapter, item)
        notes.append(r.blocked_note)
    want = 'The sign at (4,7) showed the same text as the last {} times you read it ("RED\'s house").'
    assert notes == [None, None, want.format(2),
                     'A sign is at (4,7): signs cannot be walked onto. You have read it: "RED\'s house".',
                     want.format(3), None, want.format(4)]
    assert r.feedback.startswith("Moved 1 step up, then read the sign at (4,7) by walking into it.")
    m = adapter.explorer.maps["3.0"]
    assert (m.sign_reads[(4, 7)].reads, m.sign_reads[(4, 7)].same) == (5, 5)
    # the count goes into the sidecar, and a sidecar from before (the fixture's) loaded with none
    assert any(row[:2] == [4, 7] for row in adapter.explorer.to_json()["maps"]["3.0"]["sign_reads"])


@pytest.mark.rom
def test_rom_already_there_names_the_place(bridge):
    adapter = _adapter(bridge, "e4b_turn150.state")
    _act(adapter, WalkTo(4, 8))
    r, _, _ = _act(adapter, WalkTo(4, 8))
    assert r.feedback == "You are already at (4,8) in Pallet Town (open ground)."
    adapter = _adapter(bridge, "e4b_turn200.state")
    o = adapter.observe()
    assert o.location == "Pallet Town - your house 1F" and (o.facts["x"], o.facts["y"]) == (4, 8)
    r, _, at = _act(adapter, WalkTo(4, 7))       # the sign's tile outside is open ground in here
    assert at[:2] == (4, 7) and r.feedback == "Walked 1 step to (4,7)."
    r, _, _ = _act(adapter, WalkTo(4, 7))
    assert r.feedback == "You are already at (4,7) in Pallet Town - your house 1F (open ground)."
