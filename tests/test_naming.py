"""WP7.25: what a press on the naming screen did (``actions._naming_event``), and the screen's labels
in its text (``mode.NAMING_LABELS``).

Met in the Qwen 3.5 9B run of Nov 30, 2026, 13:24 (``runs/20261130-132436_*``; fixtures in
``tests/fixtures/naming/``: its turn-18 checkpoint, at "Do you want to give a nickname", and the
actions it logged on turns 19 to 33): on the nickname screen every press of A read "Pressed A: the
screen changed." and the model typed "AAAAAAAAAM" over 13 turns. Now the line says what was typed
or deleted and the name as it is now, the page the keyboard changed to, the game moving the cursor
to OK when the name is full, and the name the screen closed with. Each line was compared with the
frame when it was written.

Without the ROM: the name read from the screen's text and the merged words. With the ROM (marked
``rom``): the run's turns 19 to 33 replayed, and every kind of press from ``fx_yes_no``.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, Scenario, WalkAround
from harness.core.reply import action_from_json
from harness.gen3 import actions as act
from harness.gen3.mode import NAMING_LABELS
from tests.test_wp739 import wp739_old_words

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "naming"
STATES = ROOT / "states" / "firered"

SCREEN = ("BULBASAUR's nickname?\nName so far: {} ({} of 10 letters)\nKeyboard: UPPER\n"
          "> A    B    C    D    E    F    space    .        page button (to lower)\n" + NAMING_LABELS)


# --- without the ROM ----------------------------------------------------------------------------

def test_the_name_and_keyboard_are_read_from_the_screens_text():
    v = act._name_view(SCREEN.format("(empty)", 0))
    assert (v.name, v.length, v.most, v.keyboard) == ("", 0, 10, "UPPER")
    v = act._name_view(SCREEN.format("AB C ", 5))          # spaces are letters too
    assert (v.name, v.length) == ("AB C ", 5)
    assert act._name_view("YES\n> NO") is None


def _name(op, chars, tail="", cursor_to=None):
    return act._Seg("name", button=Button.A, name_op=op, chars=chars, tail=tail, cursor_to=cursor_to)


def test_letters_typed_in_a_row_are_one_phrase_and_the_name_is_said_once_after_the_last_change():
    segs = act._merge([_name("add", "A", ': the name is now "A" (1 of 10 letters)'),
                       _name("add", "B", ': the name is now "AB" (2 of 10 letters)'),
                       _name("delete", "B", ': the name is now "A" (1 of 10 letters)'),
                       act._Seg("cursor", "cursor is now on C", button=Button.RIGHT),
                       _name("add", "C", ': the name is now "AC" (2 of 10 letters)')])
    assert [act._phrase(s, {}) for s in segs] == [
        'typed "AB"', 'deleted the last letter, "B"', "cursor is now on C",
        'typed "C": the name is now "AC" (2 of 10 letters)']
    segs = act._merge([_name("delete", "C", ': the name is now "AB" (2 of 10 letters)'),
                       _name("delete", "B", ': the name is now "A" (1 of 10 letters)')])
    assert [act._phrase(s, {}) for s in segs] == ['deleted the last 2 letters, "BC": the name is now "A" (1 of 10 letters)']
    full = _name("replace", "bz", ': the name is now "ABz" (3 of 3 letters)', cursor_to="OK button")
    assert act._phrase(full, {}) == ('the name was full, so "z" replaced its last letter, "b": the name is now "ABz" '
                                     "(3 of 3 letters), and the cursor moved to the OK button")


# --- the real game ------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


@pytest.mark.rom
def test_rom_turns_19_to_33_say_what_each_press_typed(adapter):
    """The run's own actions (walk_around on, as it ran): the game goes as logged, and only the
    naming screen's lines differ."""
    log = json.loads((FIX / "qwen35_9b_turns_19_33.json").read_text())["turns"]
    adapter.resume(FIX / "qwen35_9b_turn18.state")
    now = {}
    for rec in log:
        o = adapter.observe()
        if rec["skipped"]:
            continue
        if rec["turn"] == 22:
            assert o.dialog_text.startswith("BULBASAUR's nickname?\nName so far: (empty) (0 of 10 letters)")
            assert o.dialog_text.endswith("\n" + NAMING_LABELS)
        r = adapter.act([action_from_json(x, "actions") for x in rec["actions"]], auto_advance_text=True,
                        walk_around=WalkAround(2.0, 4))
        now[rec["turn"]] = r.feedback
        if rec["feedback"] != "Pressed A: the screen changed." and rec["turn"] not in (32, 33):
            said = wp739_old_words(r.feedback).replace("a menu is open: the naming screen", "a menu is open")     # WP7.86
            assert said == rec["feedback"], rec["turn"]   # WP7.39 words
    assert now[22] == 'Pressed A: typed "A": the name is now "A" (1 of 10 letters).'
    assert now[31] == 'Pressed A: typed "A": the name is now "AAAAAAAA" (8 of 10 letters).'
    assert now[32] == ('Pressed A, DOWN x2, A: typed "A", then cursor is now on M, then typed "M": the name is now '
                       '"AAAAAAAAAM" (10 of 10 letters), and the cursor moved to the OK button.')
    assert now[33] == ('Pressed A: chose OK: the naming screen closed with the name "AAAAAAAAAM", then a message '
                       "appeared. The text was advanced for you (2 boxes), and you can move again.")
    assert adapter.observe().facts["mode_detail"] == "free"


def _naming(adapter):
    adapter.start(Scenario("fx_yes_no", "fx_yes_no", STATES / "fx_yes_no.state", None, 1), 0)
    adapter.act([Press(Button.A)], auto_advance_text=True)     # YES to Charmander, then the nickname question
    adapter.act([Press(Button.A)])                              # YES: the naming screen
    assert adapter.observe().facts["mode_detail"] == "naming_screen"


def _press(adapter, keys: str) -> str:
    return adapter.act([Press(Button[k]) for k in keys.split()]).feedback


@pytest.mark.rom
def test_rom_every_kind_of_press_on_the_naming_screen(adapter):
    _naming(adapter)
    assert _press(adapter, "B") == (                                          # nothing to delete (WP8.59)
        "Pressed B: nothing changed, because B deletes the last letter and none is typed (OK closes this screen; START "
        "moves the cursor to OK).")
    assert _press(adapter, "B B B").startswith("Pressed B x3: nothing changed, because B deletes the last letter and")
    assert _press(adapter, "A A A A B") == ('Pressed A x4, B: typed "AAAA", then deleted the last letter, "A": '
                                            'the name is now "AAA" (3 of 10 letters).')
    assert _press(adapter, "RIGHT A") == ('Pressed RIGHT, A: cursor is now on B, then typed "B": the name is now '
                                          '"AAAB" (4 of 10 letters).')
    assert _press(adapter, "SELECT") == "Pressed SELECT: the keyboard changed to lower, cursor on b."
    assert _press(adapter, "A A A A A A") == ('Pressed A x6: typed "bbbbbb": the name is now "AAABbbbbbb" '
                                              "(10 of 10 letters), and the cursor moved to the OK button.")
    assert _press(adapter, "LEFT") == "Pressed LEFT: cursor is now on space."
    # Full: A on a key puts its letter in place of the last one, and the game moves the cursor to OK.
    assert _press(adapter, "A") == ('Pressed A: the name was full, so " " replaced its last letter, "b": the name '
                                    'is now "AAABbbbbb " (10 of 10 letters), and the cursor moved to the OK button.')
    assert _press(adapter, "B B") == ('Pressed B x2: deleted the last 2 letters, "b ": the name is now "AAABbbbb" '
                                      "(8 of 10 letters).")
    assert _press(adapter, "UP") == "Pressed UP: cursor is now on BACK button."
    assert _press(adapter, "A") == ('Pressed A: deleted the last letter, "b": the name is now "AAABbbb" '
                                    "(7 of 10 letters).")
    assert _press(adapter, "UP A") == ("Pressed UP, A: cursor is now on page button (to others), then the keyboard "
                                       "changed to others, cursor on page button (to UPPER).")
    assert _press(adapter, "START") == "Pressed START: cursor is now on OK button."
    assert _press(adapter, "A") == ('Pressed A: chose OK: the naming screen closed with the name "AAABbbb", then '
                                    "a message appeared.")
    from harness.gen3.party import read_party
    assert read_party(adapter.bridge, adapter.profile)[0].nickname == "AAABbbb"   # the name was given


@pytest.mark.rom
def test_rom_ok_with_no_name_typed(adapter):
    _naming(adapter)
    assert _press(adapter, "START A") == ("Pressed START, A: cursor is now on OK button, then chose OK: the naming "
                                          "screen closed with no name typed, then a message appeared.")


@pytest.mark.rom
@pytest.mark.parametrize("naming", [True, False])
def test_rom_a_choose_on_the_naming_screen_says_how_a_name_is_entered(rom_path, naming):
    """The app's first real game (Dec 14, 2026): {"choose": "K"} on the naming screen failed with "this
    screen's entries cannot be chosen by name", and the model then pressed its way through 10 turns of letters.
    The reason now names the type action under ``naming``, else the cursor and A."""
    from harness.core.interfaces import Choose
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(MgbaBridge(rom_path), naming=naming)
    log = json.loads((FIX / "qwen35_9b_turns_19_33.json").read_text())["turns"]
    adapter.resume(FIX / "qwen35_9b_turn18.state")
    for rec in log:
        o = adapter.observe()
        if rec["turn"] == 22:
            break
        if not rec["skipped"]:
            adapter.act([action_from_json(x, "actions") for x in rec["actions"]], auto_advance_text=True,
                        walk_around=WalkAround(2, 4))
    assert o.dialog_text.startswith("BULBASAUR's nickname?")
    from harness.gen3.adapter import TYPE_NAME_LINE
    assert o.dialog_text.endswith("\n" + TYPE_NAME_LINE) is naming          # the screen's text says how, there
    r = adapter.act([Choose("K")], auto_advance_text=True)
    if naming:
        assert 'this is the naming screen: letters are typed, not chosen: send {"type": "NAME"} with the whole name' \
            in r.feedback
    else:
        assert "move the cursor to a letter and press A" in r.feedback and '"type"' not in r.feedback
