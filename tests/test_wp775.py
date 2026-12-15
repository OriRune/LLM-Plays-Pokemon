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


# --- items 24 and 25: after the credits, the title, the main menu and the quest log's replay ---------------

@pytest.mark.rom
def test_rom_after_the_credits_title_main_menu_and_replay_are_told_as_what_they_are(adapter, tmp_path):
    """Terra T14439 to T14447 as logged, from WP7.74's credits fixture: the title screen and main menu read as "the new
    game's introduction" (T14440); START on the main menu listed about 19 Pokémon "sent to the PC" (T14442, the boxes
    read after the soft reset and after Continue's load); the quest log's replay read as real moves ("entered Pokémon
    League - Bruno's Room. Since you were last here, (6,2) is blocked now", T14443 to T14446) and its bag swap as 51
    items gained (T14447), which stayed in "What has happened in the game" for 250 turns."""
    import shutil
    from harness.core.interfaces import Button, Press
    state = tmp_path / "terra_credits_14438.state"
    src = Path(__file__).parent / "fixtures" / "wp774" / "terra_credits_14438.state"
    shutil.copy(src, state)
    shutil.copy(f"{src}.adapter.json", f"{state}.adapter.json")
    adapter.resume(state, keep_memory=True)
    adapter.observe()
    _act(adapter, Press(Button.START))                                      # T14439: the credits
    r = adapter.act([Press(Button.A)], auto_advance_text=True)               # T14440
    o = adapter.observe()
    assert o.location == "the title screen" and r.feedback.startswith(       # WP7.88: was "entered the title screen"
        "Pressed A: the end credits ended, and the game restarted from its title screen")
    assert o.facts_text.startswith("Location: none: this is the title screen")
    _act(adapter, Press(Button.START))                                      # T14441
    o = adapter.observe()
    assert o.location == "the game's main menu"
    assert o.dialog_text.startswith("CONTINUE\nNEW GAME")
    r = _act(adapter, Press(Button.START))                                  # T14442
    assert "joined your Pokémon" not in r.feedback
    for _ in range(4):                                                      # T14443 to T14446: the replay
        r = _act(adapter, Press(Button.A))
        o = adapter.observe()
        assert r.feedback == ("Pressed A. The game replayed earlier moments of your journey (\"Previously on your "
                              "quest\"); nothing in the replay happened now. The replay is still running."), r.feedback
        assert o.location == "the replay of earlier moments (Previously on your quest)"
        assert o.dialog_text.startswith("Previously on your quest: the game is replaying earlier moments")
        assert r.blocked_note is None
    r = _act(adapter, Press(Button.A))                                      # T14447: back in the game
    o = adapter.observe()
    assert r.feedback.endswith("The replay is over: you are in Pallet Town, and you can move."), r.feedback
    assert "Bag gained" not in r.feedback
    assert o.location == "Pallet Town"
    events = adapter.last_events_text or ""
    assert "Escape Rope" not in events and "no longer holds" not in events


# --- item 26: a catch sent to the PC is an event ---------------------------------------------------------

def test_a_catch_that_did_not_join_the_party_is_its_own_fact():
    from harness.gen3.events import _caught_fact
    b = {"met": ["Moltres Lv 50#123456"], "foes": ["Moltres Lv 50"]}
    assert _caught_fact(b, {1: "Venusaur"}) == ("you caught a wild Moltres Lv 50, which was sent to the PC because "
                                                "your party was full")
    assert _caught_fact(b, {1: "Venusaur", 123456: "Moltres"}) is None     # it joined the party: that fact says it
    assert _caught_fact({"met": []}, {}) is None


@pytest.mark.rom
def test_rom_moltres_caught_with_a_full_party_reaches_the_event_log(adapter, tmp_path):
    """Terra T14668: NO to the nickname question after the Master Ball; the result said "Moltres joined your Pokémon
    and was sent to the PC", but "What has happened in the game" kept only "the bag no longer holds Master Ball"."""
    from harness.core.interfaces import Choose
    _resume(adapter, tmp_path, "terra_moltres_14667")
    r = _act(adapter, Choose("NO"))                                         # T14668
    assert "Moltres joined your Pokémon and was sent to the PC" in r.feedback
    events = adapter.last_events_text or ""
    assert "you caught a wild Moltres Lv 50, which was sent to the PC because your party was full" in events


# --- item 31: a person's question drawn as a signpost is no sign ------------------------------------------

@pytest.mark.rom
def test_rom_the_tutors_once_only_question_is_not_stored_as_a_sign(adapter, tmp_path):
    """Terra T15199: the Rock Slide tutor's "This move can be learned only once. Is that okay?" is printed by
    ``EventScript_CanOnlyBeLearnedOnce`` after ``signmsg``, which sets ``sMsgIsSignpost``; the exploration memory kept it
    as a sign at (2,29), the tutor's own tile, shown under "Signs read here" on 51 prompts."""
    from harness.core.interfaces import Choose
    _resume(adapter, tmp_path, "terra_tutor_15198")
    m = adapter.explorer.maps["1.82"]
    assert not m.signs
    r = _act(adapter, Choose("YES"))                                        # T15199
    assert r.seen_text == ("Which POKéMON should I teach\nROCK SLIDE?",)
    assert not adapter.explorer.maps["1.82"].signs


# --- item 18: the move to forget with each move's PP ---------------------------------------------------

@pytest.mark.rom
def test_rom_the_move_to_forget_lists_each_moves_pp_as_the_screen_draws_it():
    """WP2.20's TM03 on WARTORTLE by buttons: the screen draws "WATER GUN PP21/25" (checked on its frame), the text
    had move names only. The facts and the menu carry the PP; ``read_mode`` alone stays as it was (its recorded reads
    serve the decoders' replay tests), and the result of A still names the move alone."""
    from harness.core.interfaces import Button
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.facts import read_facts
    from tests.test_tm_case import _act as tm_act, _field_with, _open_by_buttons
    import os
    a = Gen3Adapter(MgbaBridge(os.environ.get("POKEMON_ROM") or ""), map_style="rays", menu_choice=False)
    _field_with(a, "TM03")
    _open_by_buttons(a)
    for _ in range(4):                      # the TM, USE, WARTORTLE, YES
        tm_act(a, Button.A)
    f = read_facts(a.bridge, a.profile)
    assert (f.mode_state.detail, f.dialog_text) == (
        "forget_move", "WARTORTLE Lv30: choose a move to forget\n> RAPID SPIN  PP 40/40  TYPE NORMAL\n"
                       "  WATER GUN  PP 21/25  TYPE WATER\n  BUBBLE  PP 30/30  TYPE WATER\n  WITHDRAW  PP 40/40  TYPE WATER\n"
                       "  WATER PULSE (new)  PP 20/20  TYPE WATER\n"     # types and the cursor's move since WP7.91
                       "RAPID SPIN: POWER 20, ACCURACY 100. An attack that frees the user from BIND, WRAP, LEECH SEED, "
                       "and SPIKES.")
    menu = a.executor.menu_reading().menu
    assert [c.line for c in menu.choices] == ["RAPID SPIN PP 40/40", "WATER GUN PP 21/25", "BUBBLE PP 30/30",
                                              "WITHDRAW PP 40/40", "WATER PULSE (new) PP 20/20"]
    tm_act(a, Button.DOWN)
    assert tm_act(a, Button.A).feedback.startswith("Pressed A: chose WATER GUN as the move to forget")
