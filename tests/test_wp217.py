"""WP2.17: what the Nov 30, 2026 runs of Claude Haiku 5.5 ("H") and GPT-6 Luna ("L") ran into.

- The Viridian school's blackboard (``multichoicegrid``) read as "a screen the harness cannot read"
  (L T95 to T98); now a choice menu in the screen's three columns, with cursor feedback. The town map
  on the school's and the Pokémon Center's wall (L T252) is read too (``town_map``).
- A walk_to a wandering person who stepped off the tile at the end of the walk reported "no way on was
  found" from the very tile it had planned to stand on, and skipped the A after it (L T21, T79, T106):
  a person in mid-step still holds the tile they leave. The walk now follows them.
- Rows past a map's edge were drawn as rows of this place; the model pressed DOWN into Viridian City
  three times to read "the sign just below me" (L T153 to T157). Every style now says which rows are
  the next place.
- A target 7 to 9 tiles away and 141 steps by walk (Viridian Forest, H T191 to T195) now says so.
- A walk_to a door says it went through the door, as what it did.
- A Cut tree off the screen is kept off by the planner (Route 2, H T228 to T239, L T316 to T346), and a
  walk that met no way on says what is in the way.
- The field white-out after poison (H T340, T483) and Brock's long speech (H T453) read to the end.

The ``rom`` tests play from the checkpoints in ``tests/fixtures/wp217/`` (``build_fixtures.py`` there
says how each was made); the frames of the blackboard, the town map and Route 2 were compared by eye.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkTo
from harness.gen3 import explore, pathfind
from harness.gen3 import tilemap as tmod
from harness.gen3.actions import View, cursor_label, decide
from harness.gen3.mode import ModeState, grid
from tests.test_tilemap import _replay

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "wp217"
A, B, UP, DOWN, LEFT, RIGHT = Button.A, Button.B, Button.UP, Button.DOWN, Button.LEFT, Button.RIGHT
BLACKBOARD = ["SLP", "PSN", "PAR", "BRN", "FRZ", "EXIT"]
QUESTION = "Which topic do you want to read?"


def board(cursor: int) -> str:
    return QUESTION + "\n" + grid([BLACKBOARD[:3], BLACKBOARD[3:]], divmod(cursor, 3))


# --- without the ROM ---------------------------------------------------------------------------

def test_blackboard_text_and_cursor_moves_continue():
    assert board(0) == QUESTION + "\n> SLP    PSN    PAR\n  BRN    FRZ    EXIT"
    assert cursor_label(board(4)) == "FRZ" and cursor_label(board(5)) == "EXIT"
    before = View(ModeState("other", "multichoice", True, "menu", board(0)), (5, 7), (5, 2), "up")
    after = View(ModeState("other", "multichoice", True, "menu", board(1)), (5, 7), (5, 2), "up")
    event, _ = decide(before, after, RIGHT, printed=False, changed=False)
    assert event is None


def test_rows_past_the_edge_are_the_next_place_in_every_style():
    tm, _ = _replay("route1_south")       # Route 1's south edge: y40 and on is Pallet Town
    line = "Rows y40 to y44 are the next place, not this one: a step from y39 to y40 enters it, and coordinates start again there."
    for style in tmod.STYLES:
        text = tmod.render(tm, style=style)
        assert text.splitlines()[1] == line, style
        assert "down (12,40) open in the next place" in text, style
        assert "Pallet" not in text and "Town" not in text      # the plain map names no place
    rays = tmod.render(tm, style="rays")
    assert "down: open 1 to 5 steps away, then the edge of the view (the next place from 1 step away)" in rays
    # a map made by hand has no size: nothing is said
    assert tmod._edge_lines(tmod.TileMap((3, 0), 0, 0, (".@.",), (1, 0), "up", ".")) == []


def test_a_long_walk_to_a_near_tile_says_both():
    assert explore._of_you((16, 39), (18, 34), 143) == " (north of you, though only 7 tiles away)"
    assert explore._of_you((16, 39), (18, 34), 12) == " (north of you)"        # not long
    assert explore._of_you((16, 39), (16, 39), 0) == ""


def test_fixed_bodies_are_kept_off_in_every_try():
    from tests.test_pathfind import TextTerrain
    t = TextTerrain(["@..",
                     "#.#",
                     "#.#",
                     "#.."])
    tree = pathfind.Body((1, 2), (1, 2), 3, fixed=True)
    t.soft = (tree,)
    planned = pathfind.plan_avoiding(t, (0, 0), 3, (2, 3))
    assert planned.route is None                           # the plain try does not cross it either
    assert t.bodies == ()                                  # and the terrain is left as it was
    why = pathfind.why_no_way(t, (0, 0), 3, (2, 3))
    assert why.reason == "people" and why.near == (1, 2)
    t.soft = (pathfind.Body((1, 2), (1, 2), 3),)           # someone who may walk away: crossed if need be
    assert pathfind.plan_avoiding(t, (0, 0), 3, (2, 3)).route is not None


# --- the real game ------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, name: str):
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(bridge, map_style="rays")
    adapter.load_checkpoint(FIXTURES / name)
    return adapter


def _act(adapter, *items):
    return adapter.act(list(items), auto_advance_text=True)


def _detail(adapter):
    from harness.gen3.mode import read_mode
    return read_mode(adapter.bridge, adapter.profile)


@pytest.mark.rom
def test_rom_the_blackboard_is_a_menu(bridge):
    adapter = _adapter(bridge, "viridian_l150.state")
    r = _act(adapter, WalkTo(25, 18))
    assert r.feedback == "Walked 13 steps to the door at (25,18) and went through it into Viridian City - School."
    r = _act(adapter, WalkTo(5, 1), Press(A))
    assert r.feedback.endswith("then a dialog opened from looking at the tile (5,1), where no person stands. The text was advanced for you (1 box), and now a question is waiting.")
    m = _detail(adapter)
    assert (m.detail, m.idle, m.text) == ("multichoice", True, board(0))
    for press, cursor, words in ((RIGHT, 1, "cursor is now on PSN"), (RIGHT, 2, "cursor is now on PAR"),
                                 (DOWN, 5, "cursor is now on EXIT"), (LEFT, 4, "cursor is now on FRZ"),
                                 (UP, 1, "cursor is now on PSN")):
        r = _act(adapter, Press(press))
        assert words in r.feedback and _detail(adapter).text == board(cursor)
    r = _act(adapter, Press(RIGHT), Press(RIGHT))          # no wrap: the second RIGHT does nothing
    assert _detail(adapter).text == board(2)
    r = _act(adapter, Press(LEFT), Press(LEFT), Press(A))   # SLP: its text, then the question again
    assert r.seen_text[:1] == ("A POKéMON can't attack if it's\nasleep.",)
    assert _detail(adapter).text == board(0)
    r = _act(adapter, Press(B))
    assert _detail(adapter).detail == "free"


@pytest.mark.rom
def test_rom_the_town_map(bridge):
    adapter = _adapter(bridge, "viridian_l150.state")
    _act(adapter, WalkTo(25, 18))
    r = _act(adapter, WalkTo(7, 1), Press(A))           # the map on the school's wall
    assert r.feedback.endswith("and now the town map is open.")
    m = _detail(adapter)
    assert (m.detail, m.idle) == ("town_map", True)
    assert m.text == ("TOWN MAP. The cursor is on:\n> VIRIDIAN CITY (column 4, row 8)\n"
                      "The arrows move the cursor; B closes the map.")
    # one square per press since WP2.28 (a 12-frame hold had moved the cursor three squares)
    r = _act(adapter, Press(UP))
    assert r.feedback == "Pressed UP: cursor is now on ROUTE 2 (column 4, row 7)."
    r = _act(adapter, Press(UP, 2))
    assert r.feedback == "Pressed UP x2: cursor is now on ROUTE 2 (column 4, row 5)."
    r = _act(adapter, Press(LEFT, 3))
    assert r.feedback == "Pressed LEFT x3: cursor is now on no named place (column 1, row 5)."
    r = _act(adapter, Press(B))
    assert _detail(adapter).detail == "free"


@pytest.mark.rom
def test_rom_rows_past_route_2s_edge_and_the_tree_off_the_screen(bridge):
    adapter = _adapter(bridge, "viridian_l150.state")
    r = _act(adapter, WalkTo(22, 0), Press(UP))
    o = adapter.observe()
    assert o.location == "Route 2" and (o.facts["x"], o.facts["y"]) == (10, 79)
    lines = o.map_text.splitlines()
    assert lines[1] == ("Rows y80 to y84 are the next place, not this one: a step from y79 to y80 enters it, "
                        "and coordinates start again there.")
    assert "down: open 1 to 5 steps away, then the edge of the view (the next place from 1 step away)" in lines
    assert "On screen: sign (11,81) in the next place, read it from there" in lines
    assert lines[-1].startswith("Next to you: up (10,78) open, down (10,80) open in the next place,")
    # the Cut trees at (16,62) and (15,69) are not on the screen: no walk goes for the east strip
    r = _act(adapter, WalkTo(18, 49))
    # WP7.55: the trees standing close Route 2's strip behind them into a part of its own
    # WP7.66: either tree gone opens the way, and both are named, from their templates off the screen
    assert r.feedback == ("No way to (18,49) was found from here: the way opens if any one of these is gone: a small "
                          "tree is on (16,62); a small tree is on (15,69). (18,49) is in the south-east part of this "
                          "place: no way you have used reaches the south-east part.")
    assert r.executed == (WalkTo(18, 49),) and adapter.observe().facts["y"] == 79


@pytest.mark.rom
def test_rom_a_walk_follows_the_person_who_stepped_off(bridge):
    adapter = _adapter(bridge, "house_follow.state")
    o = adapter.observe()
    assert o.location == "Viridian City - House" and (o.facts["x"], o.facts["y"]) == (1, 7)
    r = _act(adapter, WalkTo(2, 5), Press(A))
    assert r.feedback.startswith("Walked 3 steps to (1,4), next to (2,4) (the one you walked to moved there "
                                 "from (2,5)), facing right, then a dialog opened.")
    assert r.executed == (WalkTo(2, 5), A)              # the A ran
    walk = r.details["walks"][0]
    assert walk["ended"] == "arrived" and walk["moved"] == [2, 4] and r.seen_text


@pytest.mark.rom
def test_rom_the_forest_target_says_the_walk_is_long(bridge):
    adapter = _adapter(bridge, "forest_far.state")
    assert adapter.observe().target_text == (
        "The north side of this place has not been seen: (18,34), 141 steps from here "
        "(north of you, though only 9 tiles away), brings more of it into view.")


@pytest.mark.rom
def test_rom_the_field_white_out_reads_to_the_end(bridge):
    adapter = _adapter(bridge, "pewter_poison.state")
    r = _act(adapter, WalkTo(17, 25))
    assert r.seen_text[4:6] == ("RED whited out!", "RED scurried to a POKéMON CENTER,\nprotecting the exhausted "
                                                     "and fainted\nPOKéMON from further harm…")
    assert r.details["auto_advance"]["ended"] == "free"
    assert adapter.observe().location == "Pewter City - Pokémon Center 1F"


@pytest.mark.rom
def test_rom_brocks_long_speech_reads_to_the_end(bridge):
    adapter = _adapter(bridge, "brock.state")
    r = _act(adapter, Press(A), Press(DOWN), Press(A))
    assert "Of course, a POKéMON must know the\nmove FLASH to use it." in r.seen_text
    assert r.details["auto_advance"]["ended"] == "free" and "cannot read" not in r.feedback
