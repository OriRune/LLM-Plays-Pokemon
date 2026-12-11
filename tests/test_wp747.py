"""WP7.47: a walk_to with no way says which part of the place its tile lies in, and names a stairs tile of
another place whose coordinates were sent where nothing is.

Met in the Gemma 4 12B game resumed at turn 3537 (``runs/20261204-000722_*``, Mt. Moon):

- A. On B2F the model kept a goal about the item ball at (24,6) for about 400 turns while standing in the
  north-east and south parts, and sent ``walk_to [24,6]`` ten times (T3593 to T3772). Each answer was "No
  way to (24,6) was found from here: that tile cannot be stood on, and no tile next to it can be reached
  from here." while the explored text of the same prompt said "no way you have used reaches the middle
  part". The goal note under it said only "no way found from here".
- B. On B1F it sent ``walk_to [31,11]`` (B2F's stairs to B1F's north part) at T3790, T3823 and T3972 and
  was told only that the tile could not be stood on.

Without the ROM: the made-up cave of ``test_parts``. With the ROM (marked ``rom``): the run's checkpoints
at turns 3600 (B2F, north-east part, the item ball on screen), 3800 (B1F, south-east part) and 4037
(B2F, south part), in ``tests/fixtures/wp747/``; the first and last start in a wild battle, run from.
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.gen3.actions import Executor, WalkRun, _plain_walk_phrase
from harness.gen3.explore import Exit, MapMemory, Person
from harness.gen3.parts import other_part, other_part_words
from harness.gen3.pathfind import NoWay
from tests.test_parts import _memory

FIX = Path(__file__).resolve().parent / "fixtures" / "wp747"


# --- the part of a tile (the cave of test_parts: north part over ledges into the middle part, a south
# --- part of its own; the player stands at (6,6) in the middle part) --------------------------------

def test_a_tile_in_another_part_is_named_with_how_the_ways_used_reach_it():
    ex = _memory()
    assert other_part_words(ex, "1.3", (3, 10), (6, 6)) == (
        "in the south part of this place: no way you have used reaches the south part")
    assert other_part_words(ex, "1.3", (6, 2), (6, 6)) == (
        "in the north part of this place: the north part is 2 exits away by ways you have used")
    # The same words as the explored text's parts line.
    text = ex.text("1.3", 6, 6)
    assert "no way you have used reaches the south part" in text
    assert "the north part is 2 exits away by ways you have used" in text


def test_nothing_for_the_same_part_an_unseen_part_one_place_or_a_wall_between_parts():
    ex = _memory()
    assert other_part(ex, "1.3", (10, 6), (6, 6)) is None                  # the middle part itself
    assert other_part(ex, "1.3", (13, 6), (6, 6)) is None                  # the wall beside it
    assert other_part(ex, "1.3", (5, 8), (6, 6)) is None                   # the wall between middle and south
    assert other_part(ex, "1.3", (0, 10), (6, 6)) == ("south part", None)  # a wall beside the south part only
    assert other_part(ex, "1.3", (1, 9), (6, 6)) == ("south part", None)   # its stairs
    # From the north part a walk leads into the middle part over the ledges.
    assert other_part_words(ex, "1.3", (6, 6), (6, 2)) == (
        "in the middle part of this place: a walk from here leads into the middle part")
    seen = ex.maps["1.3"].seen
    ex.maps["1.3"].seen = {t for t in seen if t[1] < 9}                   # the south part never on screen
    assert other_part(ex, "1.3", (3, 10), (6, 6)) is None
    ex.maps["1.3"].seen = seen
    ex.parts = None
    assert other_part(ex, "1.3", (3, 10), (6, 6)) is None


def test_the_count_is_from_the_players_part_when_the_memory_last_read_elsewhere():
    ex = _memory()
    ex._last = ("1.2", 3, 2)                       # the memory's last reading on B1F
    assert other_part(ex, "1.3", (6, 2), (6, 6)) == ("north part", 2)


# --- the walk's words --------------------------------------------------------------------------

def test_the_walk_answer_adds_the_part_and_the_other_place():
    w = WalkRun(0, 0, (24, 6), ended="no_way", why=NoWay("not_standable"),
                part="in the middle part of this place: no way you have used reaches the middle part")
    assert _plain_walk_phrase(w) == (
        "no way to (24,6) was found from here: that tile cannot be stood on, and no tile next to it can be "
        "reached from here. (24,6) is in the middle part of this place: no way you have used reaches the middle part")
    w = WalkRun(0, 0, (31, 11), ended="no_way", why=NoWay("not_standable"),
                elsewhere="In Mt. Moon - B2F, (31,11) is stairs or an entrance that leads here.")
    assert _plain_walk_phrase(w) == (
        "no way to (31,11) was found from here: that tile cannot be stood on, and no tile next to it can be "
        "reached from here. In Mt. Moon - B2F, (31,11) is stairs or an entrance that leads here")
    assert w.to_json()["elsewhere"] == "In Mt. Moon - B2F, (31,11) is stairs or an entrance that leads here."
    w = WalkRun(0, 0, (24, 6), ended="no_way", why=NoWay("not_standable"))
    assert _plain_walk_phrase(w) == ("no way to (24,6) was found from here: that tile cannot be stood on, and "
                                     "no tile next to it can be reached from here")
    assert "part" not in w.to_json() and "elsewhere" not in w.to_json()


def _notes(ex, target, here=(3, 2), reason="not_standable") -> WalkRun:
    w = WalkRun(0, 0, target, ended="no_way", why=NoWay(reason))
    Executor._no_way_notes(SimpleNamespace(memory=ex), w, "1.2", here)
    return w


def test_another_place_is_named_only_when_it_is_the_one_and_nothing_is_here():
    ex = _memory()
    # B1F (the room above) holds nothing at (12,7); B2F holds the stairs that lead here.
    assert _notes(ex, (12, 7)).elsewhere == "In Cave - B2F, (12,7) is stairs or an entrance that leads here."
    # A tile that can be stood on, but is closed off: not this rule.
    assert _notes(ex, (12, 7), reason="closed_off").elsewhere is None
    # Something named here: the walk says nothing of other places.
    ex.maps["1.2"].signs[(12, 7)] = "not read yet"
    assert _notes(ex, (12, 7)).elsewhere is None
    del ex.maps["1.2"].signs[(12, 7)]
    ex.maps["1.2"].people[5] = Person("boy", "person", 12, 7)
    assert _notes(ex, (12, 7)).elsewhere is None
    ex.maps["1.2"].people[5].gone = True                       # gone: nothing there any more
    assert _notes(ex, (12, 7)).elsewhere is not None
    # Another place's thing there that does not lead here is not named (WP7.71).
    other = ex.maps["1.4"] = MapMemory("1.4", "Cave - B3F", 20, 20)
    other.exits[(12, 7)] = Exit("door")
    assert _notes(ex, (12, 7)).elsewhere == "In Cave - B2F, (12,7) is stairs or an entrance that leads here."
    # Two other places whose ways there lead here: never a guess.
    other.exits[(12, 7)] = Exit("door", None, True, "Cave - B1F", None, "1.2")
    assert _notes(ex, (12, 7)).elsewhere is None
    # Nothing anywhere.
    assert _notes(ex, (2, 2)).elsewhere is None
    # No memory: nothing.
    w = WalkRun(0, 0, (12, 7), ended="no_way", why=NoWay("not_standable"))
    Executor._no_way_notes(SimpleNamespace(memory=None), w, "1.2", (3, 2))
    assert w.elsewhere is None and w.part is None


def test_holds_named_and_the_list_behind_where_else():
    ex = _memory()
    assert ex.holds_named("1.3", (1, 9)) and not ex.holds_named("1.3", (5, 5))
    assert ex.holds_named("9.9", (1, 1)) is False
    assert ex.elsewhere_list("1.2", (12, 7)) == ["in Cave - B2F, (12,7) is stairs or an entrance "
                                                       "that leads here"]        # WP7.49: full labels
    assert ex.where_else("1.2", (12, 7)) == "In Cave - B2F, (12,7) is stairs or an entrance that leads here."
    assert ex.where_else("1.2", (5, 5)) is None


# --- the game ---------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _free(bridge, name):
    """The adapter resumed from ``name``, out of any wild battle (RUN)."""
    from harness.core.interfaces import Choose
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge)
    a.resume(FIX / name)
    for _ in range(4):
        if "Mode: free" in a.observe().facts_text:
            return a
        a.act([Choose("RUN")], auto_advance_text=True)
    raise AssertionError("not free")


def _line(a, label):
    return re.search(rf"{label}: [^\n]*", a.observe().facts_text).group(0)


MIDDLE = "(24,6) is in the middle part of this place: no way you have used reaches the middle part."


@pytest.mark.rom
def test_rom_b2f_north_east_walk_to_the_item_ball(bridge):
    """T3593: the item ball on screen, so its tile is someone's and cannot be stood on."""
    from harness.core.interfaces import WalkTo
    a = _free(bridge, "gemma12_turn003600.state")
    assert _line(a, "Location") == "Location: Mt. Moon - B2F (north-east part)"
    o = a.observe()
    assert "no way you have used reaches the middle part" in o.explored_reach_text
    note = a.spot_of("Check the item ball at (24,6)", about="Mt. Moon - B2F", reach=True)
    assert note.endswith("no way found from here; it is in the middle part of this place: no way you have "
                         "used reaches the middle part.")
    assert "middle part" not in a.spot_of("Check the item ball at (24,6)", about="Mt. Moon - B2F")
    r = a.act([WalkTo(24, 6)], auto_advance_text=True)
    assert r.feedback.startswith("No way to (24,6) was found from here: that tile cannot be stood on, and no "
                                 "tile next to it can be reached from here. " + MIDDLE)
    assert r.details["walks"][0]["part"].startswith("in the middle part")
    # The stairs of its own part are walked to as before.
    r = a.act([WalkTo(31, 11)], auto_advance_text=True)
    assert "No way" not in r.feedback


@pytest.mark.rom
def test_rom_b2f_south_walk_to_the_item_ball(bridge):
    """T4037: the item ball off screen; the tile reads as ground nothing connects to the player."""
    from harness.core.interfaces import WalkTo
    a = _free(bridge, "gemma12_turn4037.state")
    assert _line(a, "Location") == "Location: Mt. Moon - B2F (south part)"
    r = a.act([WalkTo(24, 6)], auto_advance_text=True)
    assert r.feedback.startswith("No way to (24,6) was found from here: that tile can be stood on, but nothing "
                                 "on this map connects it to where you are. " + MIDDLE)
    # The north-east part's stairs: the count of exits the explored text gives.
    r = a.act([WalkTo(31, 11)], auto_advance_text=True)
    assert "(31,11) is in the north-east part of this place: the north-east part is 4 exits away by ways you " \
           "have used." in r.feedback


@pytest.mark.rom
def test_rom_b1f_walk_to_the_b2f_stairs(bridge):
    """T3790: (31,11) on B1F is nothing the memory holds; on B2F it is the stairs that lead to B1F."""
    from harness.core.interfaces import WalkTo
    a = _free(bridge, "gemma12_turn003800.state")
    assert _line(a, "Location") == "Location: Mt. Moon - B1F (south-east part)"
    r = a.act([WalkTo(31, 11)], auto_advance_text=True)
    assert r.feedback.startswith("No way to (31,11) was found from here: that tile cannot be stood on, and no "
                                 "tile next to it can be reached from here. In Mt. Moon - B2F, (31,11) is stairs or an "
                                 "entrance that leads here.")
    assert r.details["walks"][0]["elsewhere"] == "In Mt. Moon - B2F, (31,11) is stairs or an entrance that leads here."
