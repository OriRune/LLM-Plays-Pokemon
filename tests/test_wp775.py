"""WP7.75 (fix pack 2, Dec 12-13, 2026): game results, events, battles and screens.

Each test reproduces a fault found in the Dec 12 audits of the Luna, Terra and Qwen 4 games (see AGENTS.md)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.gen3 import battlerecord
from harness.gen3.battlerecord import BattleRecord
from harness.gen3.learned import Learned, Reading

FIX = Path(__file__).parent / "fixtures" / "wp775"


# --- item 5: the ledger keeps a battle saved half way --------------------------------------------

def test_learned_keeps_an_open_battle_through_a_checkpoint():
    """Terra's turn-15400 checkpoint was saved inside HIKER ERIC's battle after his Machop (events.py kept it since
    WP7.74; the ledger did not): on a resume the battle reopened with Onix alone, and Machop's result was lost."""
    a = Learned()
    a.see(Reading("battle", "Rock Tunnel - B1F", foe="Machop", trainer=True), 1)
    a.see(Reading("battle", "Rock Tunnel - B1F", foe="Onix", trainer=True), 2)
    saved = json.loads(json.dumps(a.to_json()))
    b = Learned()
    b.load_json(saved)
    b.see(Reading("battle", "Rock Tunnel - B1F", foe="Onix", trainer=True), 3)
    b.see(Reading("overworld", "Rock Tunnel - B1F", outcome="won"), 4)
    assert b.foes["Machop"].trainer == {"won": 1}
    assert b.foes["Onix"].trainer == {"won": 1}
    assert b.battles["trainer"] == {"won": 1}
    out = Learned()
    out.see(Reading("overworld", "Route 1"), 1)
    assert "battle" not in out.to_json()          # out of battle the sidecar is as before


# --- item 9: the catch tally is filtered before it is cut ----------------------------------------

def _wild(species: str) -> dict:
    return {"mode": "battle", "location": "Route 4", "snapshot": {"last_battle_outcome": "none"},
            "battle": {"is_trainer": False, "opponents": [{"species": species}]}}


def _field(outcome: str) -> dict:
    return {"mode": "overworld", "location": "Route 4", "snapshot": {"last_battle_outcome": outcome}}


def test_catching_battles_outlive_forty_plain_ones():
    """Terra's record at turn 1400 held 7 battles fought while catching among its last 40; 40 plain wild battles
    later it held none (turn 1450 on), so a catch goal written again showed no tally."""
    rec = BattleRecord()
    rec.load_json(json.loads((FIX / "terra_battle_record_1400.json").read_text()))
    before = [e for e in rec.battles if e.get("catching")][-battlerecord.TALLY:]
    assert len(before) == battlerecord.TALLY
    act = 100000
    rec.text(["Explore the cave"], act, 2000)
    for i in range(battlerecord.KEPT + 5):
        rec.see(_wild("Zubat"), act)
        rec.see(_field("won"), act + 1)
        act += 2
    assert len([e for e in rec.battles if not e.get("catching")]) >= battlerecord.KEPT
    assert [e for e in rec.battles if e.get("catching")] == before
    again = BattleRecord()
    again.load_json(json.loads(json.dumps(rec.to_json())))
    assert [e for e in again.battles if e.get("catching")] == before
    rec.see(_wild("Geodude"), act)
    lines, goal = rec.text(["Catch a Geodude"], act, 2100)
    assert goal and lines and lines[0].startswith(f"Your last {battlerecord.TALLY} wild battles while trying to catch")


# --- items 14 and 16: Luna's Pokémon Tower 6F ghost --------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


def _resume(adapter, tmp_path, name):
    """A fixture of ``tools/build_wp775_fixtures.py``, resumed with its memory."""
    import shutil
    state = tmp_path / f"{name}.state"
    shutil.copy(FIX / f"{name}.state", state)
    shutil.copy(FIX / f"{name}.state.adapter.json", f"{state}.adapter.json")
    adapter.resume(state, keep_memory=True)
    return adapter.observe()


def _act(adapter, *items):
    from harness.core.interfaces import WalkAround
    r = adapter.act(list(items), auto_advance_text=True, walk_around=WalkAround())
    adapter.observe()
    return r


@pytest.mark.rom
def test_rom_the_tower_ghost_is_no_walk_cut_short_and_a_new_battle_is_not_the_old_one(adapter, tmp_path):
    """Luna T14911 to T14917 as logged: the Marowak ghost's coord event starts a scripted battle on every step onto
    (11,15). Before WP7.75 each walk there ended "The walk was cut short by a battle: once it is over, send the same
    walk_to again to go on." (889 times in Luna's game), and RUN then the walk read "Foe GHOST left the battle and foe
    GHOST came out (HP 100%)", comparing the battle run from with the new one."""
    from harness.core.interfaces import Button, Choose, Press, WalkTo
    _resume(adapter, tmp_path, "luna_tower6f_14910")
    _act(adapter, Choose("RUN"))                                            # T14911
    _act(adapter, Press(Button.DOWN, 2))                                    # T14912
    _act(adapter, Choose("RUN"))                                            # T14913
    r = _act(adapter, WalkTo(11, 16))                                       # T14914
    assert r.feedback.startswith("Walked 1 of 2 steps toward (11,16), then a dialog opened."), r.feedback
    assert "a battle started (wild GHOST Lv 30)" in r.feedback
    assert "cut short" not in r.feedback
    assert adapter.executor._random_encounter() is False
    _act(adapter, Choose("RUN"))                                            # T14915
    _act(adapter, WalkTo(12, 14), Press(Button.DOWN, 1), Press(Button.LEFT, 1))   # T14916
    r = _act(adapter, Choose("RUN"), WalkTo(11, 16))                        # T14917
    assert "you got away from the battle, then walked 1 of 2 steps toward (11,16)" in r.feedback
    assert "a battle started (wild GHOST Lv 30)" in r.feedback
    assert "left the battle" not in r.feedback and "came out" not in r.feedback, r.feedback


# --- item 27: a Pokémon placed on the box screen did not join ---------------------------------------------

@pytest.mark.rom
def test_rom_placing_a_carried_pokemon_in_a_box_is_not_a_catch(adapter, tmp_path):
    """Terra T16001: on the box screen, A placed the Pikachu carried since an earlier act (MOVE) into BOX7, and the
    result read "Pikachu joined your Pokémon and was sent to the PC, box "BOX7", because the party is full.": it was in
    neither the party nor the boxes at the act's start because it was in the cursor (``sIsMonBeingMoved``)."""
    from harness.core.interfaces import Button, Press
    from harness.gen3.act_watch import read_watch
    _resume(adapter, tmp_path, "terra_box_16000")
    before = read_watch(adapter.bridge, adapter.profile)
    assert before.carrying
    r = _act(adapter, Press(Button.A))                                      # T16001
    assert "joined your Pokémon" not in r.feedback, r.feedback
    after = read_watch(adapter.bridge, adapter.profile)
    assert not after.carrying and len(after.boxes) == len(before.boxes) + 1
