"""WP8.22: the moments an act ends on (``ActResult.moment``), which the core's ``character`` switch asks a comment
on: a conversation with a person that ended with the player free (not the same text again), a battle turn that played out (the turn
counter ``gBattleResults.battleTurnCounter`` rose), a battle that ended. Menu moves, walks, signs and an open
dialog are none. Driven through ``act`` on the S2 start and the wild and rival battle fixtures."""
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press

A, D, R, U = Button.A, Button.DOWN, Button.RIGHT, Button.UP
STATES = Path(__file__).resolve().parent.parent / "states" / "firered"


@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _moment(adapter, *presses, auto=True):
    return adapter.act([Press(b, n) for b, n in presses], auto_advance_text=auto).moment


@pytest.mark.rom
def test_a_conversation_with_a_person_ends_on_a_moment_and_a_sign_does_not(bridge):
    from harness.gen3.adapter import MOMENT_TALK, Gen3Adapter
    from harness.gen3.scenarios import find_scenario
    adapter = Gen3Adapter(bridge)
    adapter.start(find_scenario("S2"), 0)
    assert _moment(adapter, (R, 5), (D, 6)) is None                    # walking
    assert _moment(adapter, (D, 3), (R, 1)) is None
    assert _moment(adapter, (R, 1)) is None                            # bumping into the fat man
    assert _moment(adapter, (A, 1), auto=False) is None                # the dialog is open: not ended yet
    assert _moment(adapter, (A, 1)) == MOMENT_TALK                     # "Technology is incredible!" closed
    assert _moment(adapter, (A, 1)) is None                            # the same words again: no moment
    assert _moment(adapter, (D, 1), (R, 4), (U, 1), auto=False) is None   # the lab's sign, walked into
    assert _moment(adapter, (A, 1)) is None                            # a sign is not a person


@pytest.mark.rom
@pytest.mark.parametrize("state", ["fx_wild_battle_menu", "fx_rival_battle_menu"])
def test_each_battle_turn_and_the_end_of_the_battle_are_moments(bridge, state):
    from harness.gen3.adapter import MOMENT_BATTLE_END, MOMENT_BATTLE_TURN, Gen3Adapter
    from harness.gen3.scenarios import find_scenario
    adapter = Gen3Adapter(bridge)
    adapter.start(dataclasses.replace(find_scenario("S2"), state_path=STATES / f"{state}.state"), 0)
    seen = []
    for _ in range(10):
        seen.append(_moment(adapter, (A, 1)))                          # FIGHT: the move list, no moment
        seen.append(_moment(adapter, (A, 1)))                          # the move: a turn, or the end
        if seen[-1] == MOMENT_BATTLE_END:
            break
    assert seen[0::2] == [None] * (len(seen) // 2)
    assert seen[1::2][:-1] == [MOMENT_BATTLE_TURN] * (len(seen) // 2 - 1) and seen[-1] == MOMENT_BATTLE_END
    assert len(seen) >= 4
