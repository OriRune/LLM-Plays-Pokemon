"""WP7.36: FIGHT under Encore, and no way-around sentence at a counter.

Met in the Gemma 4 12B run of Dec 2, 2026 (``runs/20261202-180958_*``). Fixtures in
``tests/fixtures/encore/``, each the run's game at the start of a turn, made by replaying the run's own
actions from its turn-700 and turn-750 checkpoints (the replay gave the logged feedback on every turn
but these three):

- ``encore_turn749.state``: Mt. Moon 1F, a trainer battle, the battle menu; WARTORTLE got an Encore of
  BUBBLE the turn before (``gDisableStructs[0]``: encoredMove 145, encoreTimer 3). The run sent
  ``{"choose": "FIGHT"}, {"choose": "Bubble"}`` and read 'Chose FIGHT: battle text appeared, then could
  not choose "Bubble" because text is on the screen' with the stop event ``choice_failed``, though the
  turn had played (and won the battle).
- ``encore_turn784.state``: Mt. Moon B2F, a wild Clefairy, the battle menu; an Encore of BITE
  (encoreTimer 2). The same with BITE.
- ``counter_turn729.state``: the Route 4 Pokémon Center at (7,5) facing up; UP x3 then A talked to the
  nurse across the counter and the feedback added "You were not walked around it: someone or something
  stands on (7,2), where these presses would have ended."
"""
from __future__ import annotations

import struct
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Choose, Press, WalkAround
from harness.gen3 import party as P

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "encore"


# --- the facts line ------------------------------------------------------------------------------------

def test_the_active_pokemon_line_says_encore_and_its_turns_left():
    from tests.test_party import PROFILE, synth_battler, tables_from_fixture
    disable = bytearray(P.DISABLE_STRUCT_SIZE)
    struct.pack_into("<H", disable, P.DS_ENCORED_MOVE, 145)
    disable[P.DS_ENCORE_TIMER] = 0x43                       # start value 4, 3 turns left
    b = P.decode_battler(synth_battler(), 0, 0, 0, False, PROFILE, tables_from_fixture(), bytes(disable))
    assert (b.encored_move_id, b.encored_move, b.encore_turns) == (145, "BUBBLE", 3)
    assert P.battler_line(b).endswith(", Encore: FIGHT uses BUBBLE (3 turns left)")
    plain = P.decode_battler(synth_battler(), 0, 0, 0, False, PROFILE, tables_from_fixture(), bytes(0x1C))
    assert plain.encored_move is None and "Encore" not in P.battler_line(plain)


# --- the real game ------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, state: str):
    from harness.gen3.adapter import Gen3Adapter
    bridge.load_state(FIX / state)
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.explorer.forget_position()
    return a


@pytest.mark.rom
def test_rom_fight_under_encore_says_the_move_used_and_the_move_chosen_after_it_is_no_failure(bridge):
    a = _adapter(bridge, "encore_turn749.state")
    facts = a.observe().facts_text
    assert "Your active Pokémon: Wartortle (party member 1, below), Attack -1, Encore: FIGHT uses BUBBLE " \
           "(3 turns left)" in facts
    r = a.act([Choose("FIGHT"), Choose("Bubble")], auto_advance_text=True)
    assert r.feedback == ("Chose FIGHT: WARTORTLE is under Encore, so FIGHT used BUBBLE at once, with no move list. "
                          "The text was advanced for you (6 boxes); along the way the battle ended: you won, and you "
                          "can move again. Foe Clefairy HP 19%→0% (fainted). Money 4598→4822.")
    assert r.stop_event is None and r.executed == (Choose("FIGHT"), Choose("Bubble"))
    assert [c["ended"] for c in r.details["chooses"]] == ["chosen", "encore"]
    # Another move named after it: said not to be used, still no failure.
    a = _adapter(bridge, "encore_turn749.state")
    r = a.act([Choose("FIGHT"), Choose("Bite")], auto_advance_text=True)
    assert r.feedback.startswith('Chose FIGHT: WARTORTLE is under Encore, so FIGHT used BUBBLE at once, with no move '
                                 'list, then "Bite" was not used: under Encore only BUBBLE can be. ')
    assert r.stop_event is None
    # A press of A on FIGHT says the same.
    a = _adapter(bridge, "encore_turn749.state")
    r = a.act([Press(Button.A)], auto_advance_text=True)
    assert r.feedback.startswith("Pressed A: chose FIGHT: WARTORTLE is under Encore, so FIGHT used BUBBLE at once")


@pytest.mark.rom
def test_rom_a_turn_under_encore_that_does_not_end_the_battle_played_out(bridge):
    a = _adapter(bridge, "encore_turn784.state")
    foe = a.profile.symbol("gBattleMons") + P.BATTLE_MON_SIZE      # the foe at full HP: it outlasts the turn
    bridge.write16(foe + P.BM_HP, bridge.read16(foe + P.BM_MAX_HP))
    assert "Encore: FIGHT uses BITE (2 turns left)" in a.observe().facts_text
    r = a.act([Choose("FIGHT"), Choose("BITE")], auto_advance_text=True)
    assert r.feedback.startswith("Chose FIGHT: WARTORTLE is under Encore, so FIGHT used BITE at once, with no move "
                                 "list, and the turn played out.")
    assert r.stop_event is None
    assert "Encore: FIGHT uses BITE (1 turn left)" in a.observe().facts_text


@pytest.mark.rom
def test_rom_a_run_into_a_counter_then_a_is_not_told_it_was_not_walked_around(bridge):
    a = _adapter(bridge, "counter_turn729.state")
    a.observe()
    r = a.act([Press(Button.UP, 3), Press(Button.A)], auto_advance_text=True, walk_around=WalkAround(2.0, 4))
    assert r.feedback == ("Moved 1 of 3 steps up, then could not move from (7,4) into (7,3), then a dialog opened. "
                          "The text was advanced "
                          "for you (1 box), and now a question is waiting.")
    assert r.blocked_note is None       # WP7.94: the A talked across the counter, as its note would have said
    assert [d["refusal"] for d in r.details["detours"]] == ["counter"]
