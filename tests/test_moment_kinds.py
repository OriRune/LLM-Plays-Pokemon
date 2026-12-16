"""The moments of an act by kind (``ActResult.moments``), which ``[character] monologue`` (Dec 15, 2026) asks
comments on: each kind driven through ``act`` on real states. A place come to for the first time (the player's
house from S2), a first conversation (the fat man; the same words again are none), a new member (the starter's YES),
a battle beginning in the grass, battle turns, a catch with its battle's end and the new member, a Gym battle won
with the items and the badge it brings (bench B6), and a lost battle with the member who fainted (bench B3)."""
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Choose, Press

A, B, D, L, R, U = Button.A, Button.B, Button.DOWN, Button.LEFT, Button.RIGHT, Button.UP
ROOT = Path(__file__).resolve().parent.parent
STATES, BENCH = ROOT / "states" / "firered", ROOT / "states" / "bench"


@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, state):
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.scenarios import find_scenario
    adapter = Gen3Adapter(bridge)
    adapter.start(dataclasses.replace(find_scenario("S2"), state_path=state), 0)
    return adapter


def _act(adapter, *items):
    """One act as the loop plays it (an observation first), returning its moments as (kind, words)."""
    adapter.observe()
    actions = [Press(x[0], x[1]) if isinstance(x, tuple) else x for x in items]
    return [(m.kind, m.words) for m in adapter.act(actions, auto_advance_text=True).moments]


def _mode(adapter):
    return adapter.observe().facts.get("mode")


@pytest.mark.rom
def test_a_place_come_to_for_the_first_time_and_a_first_conversation(bridge):
    adapter = _adapter(bridge, STATES / "s2_pallet_outdoors.state")
    assert _act(adapter, (U, 1)) == [("new_place", "you came to Pallet Town - your house 1F for the first time")]
    assert _act(adapter, (D, 2)) == []                       # back out: Pallet Town was where it began
    assert _act(adapter, (U, 2)) == []                       # in again: not the first time
    adapter = _adapter(bridge, STATES / "s2_pallet_outdoors.state")
    assert _act(adapter, (R, 5), (D, 6)) == []                # walking
    assert _act(adapter, (D, 3), (R, 1)) == []
    assert _act(adapter, (R, 1)) == []                        # bumping into the fat man
    assert _act(adapter, (A, 1)) == [("new_person", "you talked with the fat man for the first time")]
    assert _act(adapter, (A, 1)) == []                        # the same words again


@pytest.mark.rom
def test_the_starter_joining_is_a_new_member(bridge):
    adapter = _adapter(bridge, STATES / "fx_yes_no.state")
    assert _act(adapter, (A, 1)) == [("new_member", "Charmander joined your team")]


@pytest.mark.rom
def test_a_battle_begins_in_the_grass_and_a_catch_ends_it_with_a_new_member(bridge):
    adapter = _adapter(bridge, STATES / "fx_route1_overworld.state")
    adapter.operator_command("give POKE BALL 10")
    assert _act(adapter, (U, 2)) == []
    began = None
    for i in range(80):
        moments = _act(adapter, (U, 1) if i % 2 else (D, 1))
        if _mode(adapter) == "battle":
            began = moments
            break
        assert moments == []
    assert began == [("battle_start", "a battle with a wild Rattata began")]
    seen = []
    for _ in range(12):
        seen.append(_act(adapter, Choose("BAG"), Choose("POKé BALL"), Choose("USE")))
        if _mode(adapter) != "battle" or adapter.observe().facts.get("mode_detail") == "yes_no":
            break
    assert ("battle_turn", "a battle turn played out") in seen[0]          # a ball that missed is a turn
    for _ in range(3):                                                      # "give a nickname?": no
        seen.append(_act(adapter, (B, 1)))
        if _mode(adapter) != "battle":
            break
    assert seen[-1] == [("battle_end", "the battle ended with a catch"), ("catch", "you caught Rattata"),
                        ("new_member", "Rattata joined your team")]


@pytest.mark.rom
def test_a_gym_battle_won_brings_the_items_and_the_badge(bridge):
    adapter = _adapter(bridge, BENCH / "b6_brock.state")
    last = []
    for _ in range(14):
        assert _act(adapter, (A, 1)) == []                                   # FIGHT: the move list
        last = _act(adapter, (R, 1), (A, 1))                                 # WATER GUN
        if _mode(adapter) != "battle":
            break
        assert last == [("battle_turn", "a battle turn played out")]
    assert last == [("battle_end", "the battle ended: you won"), ("item", "TM Case went into your bag"),
                    ("item", "TM39 Rock Tomb went into your bag"), ("badge", "you received the BOULDER BADGE")]


@pytest.mark.rom
def test_a_lost_battle_names_who_fainted(bridge):
    adapter = _adapter(bridge, BENCH / "b3_wild_low_hp.state")
    last = []
    for _ in range(10):
        _act(adapter, (A, 1))
        last = _act(adapter, (R, 1), (A, 1))                                 # GROWL, while the foe bites
        if _mode(adapter) != "battle":
            break
    assert last[:2] == [("battle_end", "the battle ended: you lost"), ("faint", "BHGGG fainted")]
