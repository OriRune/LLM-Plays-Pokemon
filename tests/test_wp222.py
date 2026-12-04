"""WP2.22: B out of the Pokémon list the game opened, and RUN that did not end the battle, told truly.

Both faults are from the local Qwen3.8 bench trials of Dec 4, 2026:

* ``runs/bench/20261204-073607_*_h4_swap_train_full``, turn 2688: SUPER NERD JOVAN's Magnemite fainted,
  the game asked "Will RED change POKéMON?", the model answered YES and then pressed B on the Pokémon list.
  The feedback read "Pressed B: the turn played out." (the generic menu-to-menu row, because the trainer's
  "SUPER NERD JOVAN sent out VOLTORB!" printed), though no turn was played and no HP changed.
* ``runs/bench/20261204-082748_*_h4g_swap_goal_full``, turn 2755: RUN in a wild battle failed ("Can't
  escape!") and the foe's Peck made JIGGLYPUFF faint; the feedback read "Chose RUN: battle text appeared.
  ...", as if the run had been something else.

Fixtures (each with its adapter sidecar, so the act starts settled as the run did), made by loading the
trial's checkpoint and replaying the logged actions through ``act`` (every replayed turn gave its logged
feedback): ``jovan_turn2688.state`` from ``milestone_left_place`` (turn 2655), turns 2656 to 2687;
``run_turn2755.state`` from ``turn_002750``, turns 2751 to 2754. On the code before this package both
reproduced the logged feedback exactly.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.core.interfaces import Button, Choose, Press
from harness.gen3 import party as P

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "wp222"
JOVAN = FIX / "jovan_turn2688.state"
RUN = FIX / "run_turn2755.state"

JOVAN_SENT = "SUPER NERD JOVAN sent\nout VOLTORB!"
KEPT = "kept WARTORTLE in; the foe's Voltorb Lv 11 came out in place of Magnemite, which had fainted"
STATUS2_ESCAPE_PREVENTION = 1 << 26      # include/constants/battle.h (Mean Look, Block, Spider Web)


@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, path: Path, idle: int = 0):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.load_checkpoint(path)
    if idle:                       # another frame for the game's random numbers
        bridge.set_keys([])
        bridge.step(idle)
        a.executor.settled = False
    return a


# --- fault 1: the Pokémon list after "Will RED change POKéMON?" YES -------------------------------------

@pytest.mark.rom
def test_rom_b_on_the_list_the_game_opened_keeps_the_pokemon_in_and_claims_no_turn(bridge):
    a = _adapter(bridge, JOVAN)
    r = a.act([Press(Button.B)], auto_advance_text=True)     # turn 2688 as the run sent it
    assert r.feedback == f"Pressed B: {KEPT}."               # was "Pressed B: the turn played out."
    assert r.seen_text == (JOVAN_SENT,)                       # the game's own words agree
    assert r.stop_event is None


@pytest.mark.rom
@pytest.mark.parametrize("actions, feedback", [
    ([Choose("CANCEL")], f"Chose CANCEL: {KEPT}."),           # was "Chose CANCEL: went back to the battle menu."
    ([Press(Button.DOWN), Press(Button.DOWN), Press(Button.A)],
     f"Pressed DOWN x2, A: cursor is now on CANCEL, then {KEPT}."),     # was "... then the turn played out."
])
def test_rom_cancel_on_that_list_reads_the_same(bridge, actions, feedback):
    a = _adapter(bridge, JOVAN)
    r = a.act(actions, auto_advance_text=True)
    assert r.feedback == feedback
    assert r.seen_text == (JOVAN_SENT,)


@pytest.mark.rom
def test_rom_a_pokemon_sent_out_from_that_list_still_claims_no_turn(bridge):
    # WP2.15: no turn is claimed for a switch the game asked for (unchanged)
    a = _adapter(bridge, JOVAN)
    r = a.act([Choose("MAGIKARP"), Choose("SHIFT")], auto_advance_text=True)
    assert r.feedback == ("Chose MAGIKARP: a Pokémon submenu opened, then sent out MAGIKARP in place of WARTORTLE; "
                          "the foe's Voltorb Lv 11 came out in place of Magnemite.")


@pytest.mark.rom
def test_rom_the_list_opened_from_pokemon_is_unchanged(bridge):
    a = _adapter(bridge, JOVAN)
    a.act([Press(Button.B)], auto_advance_text=True)
    steps = [
        ([Choose("POKéMON")], "Chose POKéMON: the Pokémon list opened."),
        ([Press(Button.B)], "Pressed B: went back to the battle menu, cursor on POKéMON."),
        ([Choose("POKéMON")], "Chose POKéMON: the Pokémon list opened."),
        ([Choose("CANCEL")], "Chose CANCEL: went back to the battle menu."),
        ([Choose("POKéMON"), Choose("MAGIKARP"), Choose("SHIFT")],
         "Chose POKéMON: the Pokémon list opened, then chose MAGIKARP: a Pokémon submenu opened, then sent out "
         "MAGIKARP in place of WARTORTLE, and the turn played out."),
    ]
    for actions, feedback in steps:
        assert a.act(actions, auto_advance_text=True).feedback == feedback


# --- fault 2: RUN that did not end the battle --------------------------------------------------------------

@pytest.mark.rom
def test_rom_a_failed_escape_says_so(bridge):
    a = _adapter(bridge, RUN)
    r = a.act([Choose("RUN")], auto_advance_text=True)        # turn 2755 as the run sent it
    assert r.feedback == ("Chose RUN, but could not get away. The text was advanced for you (3 boxes), and now "
                          "a question is waiting. Your Jigglypuff HP 4→0/19 (fainted).")
    assert r.seen_text[0] == "Can't escape!"
    a = _adapter(bridge, RUN)
    r = a.act([Press(Button.DOWN), Press(Button.RIGHT), Press(Button.A)], auto_advance_text=False)
    assert r.feedback == "Pressed DOWN, RIGHT, A: cursor is now on RUN, then chose RUN, but could not get away."


@pytest.mark.rom
@pytest.mark.parametrize("idle", [3, 8])
def test_rom_an_escape_that_worked_keeps_its_words(bridge, idle):
    a = _adapter(bridge, RUN, idle)
    r = a.act([Choose("RUN")], auto_advance_text=True)
    assert r.seen_text == ("Got away safely!",)
    assert r.feedback == ("Chose RUN: battle text appeared. The text was advanced for you (1 box); along the way "
                          "you got away from the battle, and you can move again.")
    a = _adapter(bridge, RUN, idle)
    assert a.act([Choose("RUN")], auto_advance_text=False).feedback == "Chose RUN: battle text appeared."


@pytest.mark.rom
def test_rom_run_from_a_trainer_battle_says_no_turn_was_used(bridge):
    a = _adapter(bridge, JOVAN)
    a.act([Press(Button.B)], auto_advance_text=True)
    r = a.act([Choose("RUN")], auto_advance_text=True)
    assert r.seen_text == ("No! There's no running\nfrom a TRAINER battle!",)
    assert r.feedback == ("Chose RUN, but there is no running from a trainer battle, so no turn was used. "
                          "The text was advanced for you (1 box), and now the battle menu is open.")


@pytest.mark.rom
def test_rom_a_trapped_pokemon_cannot_run_and_no_turn_is_used(bridge):
    a = _adapter(bridge, RUN)
    base = a.profile.symbol("gBattleMons")              # battler 0, the player's: as Mean Look leaves it
    bridge.write32(base + P.BM_STATUS2, bridge.read32(base + P.BM_STATUS2) | STATUS2_ESCAPE_PREVENTION)
    r = a.act([Choose("RUN")], auto_advance_text=True)
    assert r.seen_text == ("Can't escape!",)            # the selection script's message: the turn is not played
    assert r.feedback == ("Chose RUN, but JIGGLYPUFF could not escape, so no turn was used. The text was advanced "
                          "for you (1 box), and now the battle menu is open.")


@pytest.mark.rom
def test_rom_b_on_the_list_after_your_own_pokemon_fainted_still_does_nothing(bridge):
    a = _adapter(bridge, RUN)
    a.act([Choose("RUN")], auto_advance_text=True)       # JIGGLYPUFF faints: "Use next POKéMON?"
    assert a.act([Choose("YES")], auto_advance_text=True).feedback == "Answered YES, then the Pokémon list opened."
    assert a.act([Press(Button.B)], auto_advance_text=True).feedback == "Nothing changed after B."
