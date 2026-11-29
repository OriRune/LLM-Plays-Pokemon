"""When a battle's end asks for a reflection (WP2.11, harness/gen3/battles.py).

Pure tests drive ``BattleWatch`` with stand-in readings, one per reason and for the order
between them. The ``rom`` tests play real battles through ``Gen3Adapter.act`` and check the
``reflect`` of every act: the rival battle (a trainer), wild battles on Route 1 (the first of a
species, a level-up with a new move, and plain ones), a catch, a faint followed by getting away, a
white out, and a checkpoint taken in the middle of a battle.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from harness.core.interfaces import Button, Press, Scenario
from harness.gen3.actions import cursor_label
from harness.gen3.battles import (REASON_FAINTED, REASON_LOST, REASON_NEW, REASON_TEAM, REASON_TRAINER,
                                  BattleWatch)
from harness.gen3.scenarios import STATES

A, B = Button.A, Button.B
UP, DOWN, LEFT, RIGHT = Button.UP, Button.DOWN, Button.LEFT, Button.RIGHT
MODE_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "mode"


# ---------------------------------------------------------------------------
# Pure
# ---------------------------------------------------------------------------

def mon(personality=1, species=4, level=8, moves=(10, 45), hp=20):
    return NS(state="ok", personality=personality, species_id=species, level=level,
              moves=tuple(NS(id=m) for m in moves), hp=hp)


def reading(mode="battle", party=(), foes=(), trainer=False, outcome="none"):
    battle = None
    if mode == "battle":
        battle = NS(is_trainer=trainer, opponents=tuple(NS(absent=False, species_id=s) for s in foes))
    return NS(mode=mode, party=tuple(party), battle=battle, snapshot=NS(last_battle_outcome=outcome))


def battle(watch, start, during=(), end=None, foes=(19,), trainer=False, outcome="won"):
    """One battle: the first reading with ``start``, readings with each party of ``during``, then
    the first reading after it with ``end`` (default: ``start``). Returns the reason taken."""
    watch.see(reading(party=start, foes=foes, trainer=trainer))
    for party in during:
        watch.see(reading(party=party, foes=foes, trainer=trainer))
    watch.see(reading("overworld", party=end if end is not None else start, outcome=outcome))
    return watch.take()


def test_first_species_then_plain():
    w = BattleWatch()
    assert battle(w, [mon()]) == REASON_NEW
    assert battle(w, [mon()]) is None                       # the same species again: nothing to think about
    assert battle(w, [mon()], foes=(16,)) == REASON_NEW
    assert w.take() is None                                 # a reason is taken once
    assert w.fought == {16, 19}


def test_each_reason_and_their_order():
    w = BattleWatch()
    w.fought = {19}
    assert battle(w, [mon()], end=[mon(level=9)]) == REASON_TEAM                       # a level went up
    assert battle(w, [mon()], end=[mon(moves=(10, 45, 52))]) == REASON_TEAM            # a move learned
    assert battle(w, [mon()], end=[mon(moves=(10, 232))]) == REASON_TEAM               # a move replaced
    assert battle(w, [mon()], end=[mon(species=5)]) == REASON_TEAM                     # a species changed
    assert battle(w, [mon()], end=[mon(), mon(2, 16, 3)]) == REASON_TEAM               # the party grew
    assert battle(w, [mon()], outcome="caught") == REASON_TEAM                         # caught, sent to a box
    assert battle(w, [mon()], end=[mon(moves=(45, 10))]) is None                       # reordered moves only
    assert battle(w, [mon()], end=[mon(hp=3)]) is None                                 # HP alone is no change
    two = [mon(), mon(2, 16, 3, hp=5)]
    assert battle(w, two, during=[[mon(), mon(2, 16, 3, hp=0)]]) == REASON_FAINTED
    assert battle(w, [mon(), mon(2, 16, 3, hp=0)]) is None                             # fainted before it began
    assert battle(w, [mon()], trainer=True, end=[mon(level=9)]) == REASON_TRAINER      # trainer before the team
    assert battle(w, two, during=[[mon(hp=0), mon(2, 16, 3, hp=0)]], end=[mon(hp=0)],
                  trainer=True, outcome="lost") == REASON_LOST                         # a loss before all else
    assert battle(w, two, during=[[mon(hp=0), mon(2, 16, 3)]], foes=(41,)) == REASON_FAINTED   # faint before new
    assert battle(w, [mon()], end=[mon(level=9)], foes=(74,)) == REASON_TEAM           # team before new


def test_unreadable_slots_and_battle_screens_without_data():
    w = BattleWatch()
    w.fought = {19}
    torn = NS(state="bad_checksum", personality=1, species_id=None, level=0, moves=(), hp=0)
    w.see(reading(party=[mon()], foes=(19,)))
    w.see(NS(mode="battle", party=(torn,), battle=None, snapshot=NS(last_battle_outcome="none")))  # a transition
    w.see(reading("other", party=[mon()], outcome="won"))
    assert w.take() is None


def test_checkpoint_state_round_trip_and_merge():
    w = BattleWatch()
    w.fought = {19}
    w.see(reading(party=[mon()], foes=(16,), trainer=True))
    saved = json.loads(json.dumps(w.to_json()))
    assert saved["fought"] == [16, 19] and saved["current"]["trainer"] and saved["pending"] is None

    live = BattleWatch()
    live.fought = {74}
    live.load_json(saved)
    assert live.fought == {16, 19, 74}                      # what was met is not taken back
    assert live.current == w.current                        # the battle as saved
    live.see(reading("overworld", party=[mon(level=9)], outcome="won"))
    assert live.take() == REASON_TRAINER

    old = BattleWatch()
    old.current, old.pending = {"x": 1}, REASON_NEW
    old.load_json(None)                                     # a sidecar from before WP2.11
    assert old.current is None and old.pending is None


# ---------------------------------------------------------------------------
# rom: real battles through the adapter
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


def begin(adapter, state, folder=STATES, idle=0):
    adapter.start(Scenario(state, state, folder / f"{state}.state", None, 1), idle)


def fight(adapter, choose, cap=200):
    """Press ``choose(mode_state)`` until the player is free in the overworld. Returns the
    ``reflect`` of every act, and (team before, team after, foe species) for the battle."""
    reflects = []
    for _ in range(cap):
        o = adapter.observe()
        ms = adapter.executor.facts()[0].mode_state
        if o.mode == "overworld" and ms.detail == "free":
            return reflects
        reflects.append(adapter.act([Press(choose(ms))]).reflect)
    raise AssertionError("the battle did not end")


def fight_plainly(ms):
    if ms.detail == "battle_action_menu":
        return A if cursor_label(ms.text) == "FIGHT" else UP
    return A


def ended_with(reflects, reason):
    """The battle's end set ``reason`` on exactly one act, and no other act set anything."""
    return [r for r in reflects if r is not None] == ([reason] if reason else [])


@pytest.mark.rom
def test_rival_battle_is_a_trainer_battle(adapter):
    begin(adapter, "fx_rival_battle_menu")
    reflects = fight(adapter, fight_plainly)
    assert ended_with(reflects, REASON_TRAINER)               # Charmander also grew to Lv 6 in it


@pytest.mark.rom
def test_wild_battles_on_route_1(adapter):
    """Wild battles in the Route 1 grass: each battle's reason is checked against what the facts
    show (the team before and after, the species met before). The run must meet a first-time
    species, a level-up with a new move, and a plain battle (all three happen within four)."""
    begin(adapter, "fx_route1_overworld")
    adapter.act([Press(UP, 2)])
    seen: set[str] = set()
    kinds = []
    for n in range(4):
        for i in range(80):
            if adapter.observe().mode == "battle":
                break
            adapter.act([Press(UP if i % 2 else DOWN)])
        else:
            raise AssertionError("no wild battle")
        before = adapter.executor.facts()[0]
        team_before = [(m.species, m.level, sorted(x.id for x in m.moves)) for m in before.party if m.state == "ok"]
        foes = {f.species for f in before.battle.opponents}
        reflects = fight(adapter, fight_plainly)
        after = adapter.executor.facts()[0]
        team_after = [(m.species, m.level, sorted(x.id for x in m.moves)) for m in after.party if m.state == "ok"]
        assert after.snapshot.last_battle_outcome == "won"
        if team_after != team_before:
            expected = REASON_TEAM
        elif foes - seen:
            expected = REASON_NEW
        else:
            expected = None
        assert ended_with(reflects, expected), (n, reflects, team_before, team_after, foes, seen)
        kinds.append(expected)
        seen |= foes
    assert {REASON_TEAM, REASON_NEW, None} <= set(kinds), kinds


@pytest.mark.rom
def test_catch_is_a_team_change(adapter):
    begin(adapter, "mode_wild_pidgey", MODE_FIXTURES)
    state = {"scratched": False}

    def choose(ms):
        label = cursor_label(ms.text)
        if ms.detail == "battle_action_menu":
            if not state["scratched"]:      # SCRATCH once, so that a ball is likely to hold
                return A if label == "FIGHT" else LEFT
            return A if label == "BAG" else (RIGHT if label == "FIGHT" else UP)
        if ms.detail == "battle_move_menu":
            state["scratched"] = True
        if ms.detail == "battle_bag" and "POKé BALLS" not in ms.text.split("\n")[0]:
            return RIGHT
        if ms.detail == "battle_yes_no" and "nickname" in (ms.text or ""):
            return B
        return A
    reflects = fight(adapter, choose)
    assert adapter.executor.facts()[0].snapshot.last_battle_outcome == "caught"
    assert ended_with(reflects, REASON_TEAM)


def _low_hp_driver(adapter, heal_and_run: bool):
    """mode_low_hp_battle: GROWL until CHARMANDER faints, send out PIDGEY; then either a Potion on
    PIDGEY and RUN until it gets away, or GROWL until PIDGEY faints too (the white out)."""
    state = {"healed": False}

    def lead():
        f = adapter.executor.facts()[0]
        mons = [x for x in f.battle.player if not x.absent] if f.battle else []
        return mons[0].species if mons else None

    def choose(ms):
        label = cursor_label(ms.text)
        if ms.detail == "battle_party_menu":
            if label is None:               # the Potion's message (not decoded)
                return A
            return A if label.startswith("PIDGEY") else DOWN
        if ms.detail == "battle_move_menu":
            return A if label == "GROWL" else (RIGHT if label == "SCRATCH" else A)
        if ms.detail == "battle_action_menu":
            if heal_and_run and lead() == "Pidgey":
                if not state["healed"]:
                    return A if label == "BAG" else (RIGHT if label == "FIGHT" else UP)
                return A if label == "RUN" else {"FIGHT": DOWN, "POKéMON": RIGHT, "BAG": DOWN}[label]
            return A if label == "FIGHT" else (UP if label in ("POKéMON", "RUN") else LEFT)
        if ms.detail == "battle_bag":
            state["healed"] = True
            return A if label and label.startswith("POTION") else LEFT
        return A
    return choose


@pytest.mark.rom
def test_a_faint_then_getting_away(adapter):
    # With idle offset 0 every escape fails and PIDGEY faints too; from 1 to 11 it gets away.
    begin(adapter, "mode_low_hp_battle", MODE_FIXTURES, idle=2)
    reflects = fight(adapter, _low_hp_driver(adapter, heal_and_run=True))
    assert adapter.executor.facts()[0].snapshot.last_battle_outcome == "ran"
    assert ended_with(reflects, REASON_FAINTED)


@pytest.mark.rom
def test_white_out_is_a_loss(adapter):
    begin(adapter, "mode_low_hp_battle", MODE_FIXTURES)
    reflects = fight(adapter, _low_hp_driver(adapter, heal_and_run=False))
    assert adapter.executor.facts()[0].snapshot.last_battle_outcome == "lost"
    assert ended_with(reflects, REASON_LOST)


@pytest.mark.rom
def test_checkpoint_in_the_middle_of_a_battle(rom_path, tmp_path):
    """A checkpoint saved mid-battle keeps the battle watch; a fresh adapter that loads it gives
    the same reflect on every act as the one that went on."""
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    first = Gen3Adapter(MgbaBridge(rom_path))
    begin(first, "fx_route1_overworld")
    first.act([Press(UP, 2)])
    for i in range(80):
        if first.observe().mode == "battle":
            break
        first.act([Press(UP if i % 2 else DOWN)])
    first.act([Press(A)])                                    # through "Wild ... appeared!" / "Go!"
    path = tmp_path / "mid.state"
    first.save_checkpoint(path)
    saved = json.loads(path.with_name(path.name + ".adapter.json").read_text())["battles"]
    assert saved["current"] is not None and saved["fought"]
    went_on = fight(first, fight_plainly)

    second = Gen3Adapter(MgbaBridge(rom_path))
    second.load_checkpoint(path)
    assert second._battle_watch.to_json() == saved
    assert fight(second, fight_plainly) == went_on
    assert any(r is not None for r in went_on)               # the first battle of a species: something new
