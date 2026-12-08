"""WP7.59 (the user's decision of Dec 7, 2026: stop hiding repeated messages).

``TextLog`` dropped a box whose text equalled one already seen in the act. In the Qwen 4 game of Dec 6,
2026 (``runs/20261206-070609_*``, Misty's gym), turn 5501 printed "WARTORTLE used WATER GUN!", "It's not
very effective…", "Foe STARMIE used WATER PULSE!", "It's not very effective…": the second verdict was
dropped, so the foe's Water Pulse read as a move the game said nothing about. Now a repeated box is kept
when another box came between the two; a box read again with nothing between stays one box.

Fixture ``tests/fixtures/wp759/misty_turn5501.state`` (with its adapter sidecar) is that trial's
``turn_005500`` checkpoint: the start of turn 5501, the battle action menu against Misty's Starmie.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.core.interfaces import Button, Choose, Press
from harness.gen3.actions import TextLog
from harness.gen3.mode import ModeState

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "wp759"
MISTY = FIX / "misty_turn5501.state"
STATES = ROOT / "states" / "firered"

WEAK = "It's not very effective…"


def ms(mode="overworld", detail="dialog", idle=True, text=None, printing=False):
    waiting = "advance_text" if idle and text else ("movement" if idle else None)
    return ModeState(mode, detail, idle, waiting, text, printing)


FREE = ms(detail="free", text=None)


def boxes(log: TextLog, *texts, mode="overworld", end=FREE):
    for t in texts:
        log.see(FREE if t is None else ms(mode, "battle_message" if mode == "battle" else "dialog", text=t))
    return log.finish(end)


# --- no ROM ---------------------------------------------------------------------------------------------

def test_a_repeated_box_with_another_between_is_kept():
    log = TextLog(None)
    seen = boxes(log, "WARTORTLE used\nWATER GUN!", WEAK, "Foe STARMIE used\nWATER PULSE!", WEAK,
                 "WARTORTLE became\nconfused!", mode="battle", end=ms("battle", "battle_action_menu",
                                                                     text="What will\nWARTORTLE do?"))
    assert seen == ("WARTORTLE used\nWATER GUN!", WEAK, "Foe STARMIE used\nWATER PULSE!", WEAK,
                    "WARTORTLE became\nconfused!")


def test_a_box_read_again_with_nothing_between_stays_one():
    # The sign read, the player free for a moment, the same sign again: one box.
    log = TextLog(None)
    assert boxes(log, "PALLET TOWN", None, "PALLET TOWN", None) == ("PALLET TOWN",)


def test_the_box_on_screen_before_the_act_again_after_another_is_kept():
    first = ms(text="Hello!")
    log = TextLog(first)
    log.see(first)
    # read again with nothing between: still the box the model saw before the act
    assert boxes(log, None, "Hello!", "Bye!", "Hello!") == ("Bye!", "Hello!")


def test_only_the_last_occurrence_of_the_box_on_screen_at_the_end_is_left_out():
    log = TextLog(None)
    end = ms(text="Hello!")
    for t in ("Hello!", "Bye!", "Hello!"):
        log.see(ms(text=t))
    assert log.finish(end) == ("Hello!", "Bye!")


# --- the real game --------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def test_turn_5501_keeps_the_foes_verdict_and_reports_it(bridge):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.resume(MISTY)
    obs = a.observe()
    assert obs.facts["mode_detail"] == "battle_action_menu"
    reported = []
    a.on_text_box = reported.append
    r = a.act([Choose("FIGHT"), Press(Button.A)], auto_advance_text=True)
    expected = ("WARTORTLE snapped\nout of confusion!", "WARTORTLE used\nWATER GUN!", WEAK,
                "Foe STARMIE used\nWATER PULSE!", WEAK, "WARTORTLE became\nconfused!")
    assert r.seen_text == expected
    # the logged feedback of that turn, word for word: the result line does not depend on the texts' count
    assert r.feedback == ("Chose FIGHT: the move list opened, then chose WATER GUN and the turn played out. "
                          "Your Wartortle HP 77→70/101, foe Starmie HP 75%→48%.")
    assert [d["text"] for d in reported] == list(expected)
    assert r.details["seen_text_dropped"] == 0


def _reading(bridge, state: Path, presses=()):
    """The mode reading of ``state`` after ``presses`` (no auto-advance): a real field box."""
    from types import SimpleNamespace

    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.mode import read_mode
    a = Gen3Adapter(bridge)
    a.start(SimpleNamespace(state_path=str(state)), 0)
    if presses:
        a.act([Press(Button(b)) for b in presses])
    return read_mode(bridge, a.profile)


def test_field_boxes_from_the_game_follow_the_same_rule(bridge):
    # Two field boxes the game shows (the Pallet Town sign, a bookshelf in Oak's lab) and the free player.
    # In a field act a conversation that opens stops the model's presses (stop event), so a line repeated
    # with another box between can only come inside one scene that auto-advance pages; the rule is the same.
    sign = _reading(bridge, STATES / "fx_dialog_open.state")
    books = _reading(bridge, STATES / "s4_lab_after_rival.state", ("RIGHT", "A"))
    free = _reading(bridge, STATES / "s4_lab_after_rival.state")
    assert sign.detail == books.detail == "dialog" and sign.text != books.text and free.text is None
    log = TextLog(None)
    for reading in (sign, free, sign, books, sign, free):
        log.see(reading)
    assert log.finish(free) == (sign.text, books.text, sign.text)
