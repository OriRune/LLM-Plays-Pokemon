"""Asked along and taken along, a move picked up on the summary, and a walk refused by a menu (WP7.86, items 136 to 138;
the small-model games of Dec 14, 2026). The ROM tests resume fixtures of ``tools/build_wp786_fixtures.py``."""
import gzip
import shutil
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround
from harness.core.reply import _parse_item
from tests.test_asked import GRASS, _idle
from tests.test_events import _act as _log_act, _start

FIX = Path(__file__).resolve().parent / "fixtures" / "wp786"
LAB = ["BLUE: Gramps!\nI'm fed up with waiting!", "Here, RED.", "There are three POKéMON here.",
       "You can have one.\nGo on, choose!", "BLUE: Hey! Gramps! No fair!\nWhat about me?",
       "OAK: Be patient, BLUE.\nYou can have one, too!"]


# --- item 136: "Here, come with me!" is answered by the scene it stands in ---------------------

def _grass(log, game, boxes, then=()):
    game.location = "Pallet Town"

    def change():
        game.say(boxes[0])
        game.vars[2] = 1
    _log_act(log, game, (), change)
    _log_act(log, game, (*boxes[1:], *then), lambda: game.say(None))


def test_come_with_me_is_no_request_once_the_scene_went_on():
    log, game = _start()
    _grass(log, game, GRASS, LAB)
    assert log.asked_text() is None             # before: shown until the next event three acts later, 240 turns in one game
    _idle(log, game, 5)
    assert log.asked_text() is None


def test_come_with_me_as_the_last_word_still_asks():
    log, game = _start()
    _grass(log, game, GRASS)
    assert log.asked_text().endswith('Here, come with me!"')


def test_another_request_of_the_same_scene_stands():
    log, game = _start()
    _grass(log, game, GRASS, ("This way.", "Please, visit us in VIRIDIAN CITY.", "Bye!"))
    assert "Please, visit us in VIRIDIAN CITY." in log.asked_text()


# --- items 137 and 138: the summary's list of moves, and a walk sent while it is open -----------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


@pytest.fixture
def play(bridge, tmp_path):
    def start(name):
        from harness.gen3.adapter import Gen3Adapter
        adapter = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
        state = tmp_path / f"{name}.state"
        shutil.copy(FIX / f"{name}.state", state)
        Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / f"{name}.state.adapter.json.gz").read_bytes()))
        adapter.resume(state, keep_memory=True)
        return adapter, adapter.observe()
    return start


def _act(adapter, *items):
    parsed = [y for i, x in enumerate(items) for y in _parse_item(x, i, pathfinder=True, menu_choice=True)]
    result = adapter.act(parsed, auto_advance_text=True, walk_around=WalkAround())
    return result.feedback, adapter.observe().dialog_text


def _press(button, count=1):
    return {"button": button, "count": count}


@pytest.mark.rom
def test_the_page_says_that_a_move_is_picked_up(play):
    adapter, seen = play("picked_up")           # T100 of the game: the model counted DOWN presses to CANCEL from here
    text = seen.dialog_text
    assert "TACKLE is picked up, and CANCEL cannot be reached until it is put down" in text
    assert seen.asked_text is None              # the log still held "Here, come with me!" here
    feedback, text = _act(adapter, _press("B"))
    assert feedback == "Pressed B: put TACKLE down, and no move changed places."
    assert "B, or A on CANCEL, goes back to the page without a cursor." in text
    feedback, text = _act(adapter, _press("B"))
    assert feedback == "Pressed B: went back to the page without a cursor."
    assert text.endswith("LEFT turns the page. A puts a cursor on the moves. B goes back.")


@pytest.mark.rom
def test_cancel_is_out_of_reach_while_a_move_is_picked_up(play):
    adapter, _ = play("picked_up")
    for _ in range(5):
        _, text = _act(adapter, _press("DOWN"))
        assert "> CANCEL" not in text


@pytest.mark.rom
def test_picking_up_and_changing_places_are_told(play):
    adapter, _ = play("move_list")
    feedback, _ = _act(adapter, _press("A"))
    assert feedback == "Pressed A: picked up TACKLE, to change places with another move."      # "Nothing changed after A."
    feedback, text = _act(adapter, _press("DOWN"), _press("A"))
    assert feedback.endswith("then TACKLE and GROWL changed places.")
    assert text.index("GROWL") < text.index("TACKLE") and "picked up" not in text.replace("picks up", "")


@pytest.mark.rom
def test_a_walk_refused_by_a_menu_names_it_and_the_way_out(play):
    adapter, _ = play("move_list")
    feedback, _ = _act(adapter, {"walk_to": [6, 3]})
    assert feedback == "Could not walk to (6,3) because a menu is open: the summary (B leaves it)."


# --- items 139 and 140: Victory Road's exit mat and floor switch, read from Route 23 (Luna, T57479 and T57781) -------

@pytest.fixture
def route23(bridge, tmp_path):
    """Luna's checkpoint of T51950 (``tests/fixtures/wp783b``), walked out of the south exit to Route 23."""
    from harness.gen3.adapter import Gen3Adapter
    source = FIX.parent / "wp783b"
    adapter = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    state = tmp_path / "v.state"
    shutil.copy(source / "vroad_51950.state", state)
    Path(f"{state}.adapter.json").write_bytes(gzip.decompress((source / "vroad_51950.state.adapter.json.gz").read_bytes()))
    adapter.resume(state, keep_memory=True)
    adapter.observe()
    for _ in range(20):
        if adapter.observe().mode == "battle":
            _act(adapter, {"choose": "RUN"})
        elif adapter.observe().location.startswith("Route 23"):
            return adapter
        else:
            _act(adapter, {"walk_to": [11, 20]}, _press("DOWN"))
    raise AssertionError(adapter.observe().location)


@pytest.mark.rom
def test_a_tile_never_seen_here_that_leads_here_from_elsewhere_is_named_there(route23):
    said = route23.spot_of("The south-section exit at (11,20) leads back to Route 23; the south entrance to Victory Road is "
                           "at (5,28).", written="Route 23")
    assert "In Victory Road - 1F, (11,20) is an exit mat that leads here." in said, said


@pytest.mark.rom
def test_a_floor_switch_pressed_before_is_named_from_outside(route23):
    from harness.gen3.lefthere import SwitchSeen
    goal = "Push the entrance Strength boulder onto the floor switch at (20,16) on Victory Road - 1F"
    explorer = route23.explorer if hasattr(route23, "explorer") else route23._explorer
    place = next(m for m in explorer.maps.values() if m.name == "Victory Road - 1F")
    place.switches.pop((20, 16), None)
    place.switches[(20, 16)] = SwitchSeen(1, ((12, 14), (12, 15)))
    said = route23.spot_of(goal, about="Victory Road - 1F")
    assert "(20,16) is a floor switch; when it was pressed, (12,14..15) opened" in said, said
