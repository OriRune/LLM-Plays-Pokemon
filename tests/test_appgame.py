"""Eight small faults of the app's first game (Dec 15, 2026: Qwen3.6 35B on llama.cpp, text only, 500 turns, full help).

1. A scene's speaker counts as talked to: the Viridian Mart clerk's parcel scene (an ON_FRAME map script, T188) left
   "clerk (2,3) not talked to yet" (T276, T277).
2. A move, an item or a party member sent as a choose at the battle action menu says which entry leads to it.
3. YES at the nickname question says the naming screen opened; a type sent at the question says what is on screen.
4. A reply cut at the press limit names the actions not played.
5. "Other places you have been" says "(none)" only when nothing is left there: Route 22 after one step read "(none)".
6. A walk-around refused because the run aims past the map's edge gives the walk to the edge.
7. A walk into a sign already read quotes it instead of "Press A while facing it to read it".
8. (the app's levels and "My games", in ``tests/test_app_games.py`` and ``tests/test_app_levels.py``)

The states are checkpoints of that game (``tests/fixtures/appgame/``): ``route22_t173`` (Route 22, turn 173, the
Viridian sign read, the parcel not yet), ``nickname_question`` (the starter just obtained, "Do you want to give a
nickname to this BULBASAUR?" up) and ``route1_south`` (Route 1, turn 50, a few tiles above its south edge).
"""
from __future__ import annotations

import gzip
import json
import shutil
from pathlib import Path

import pytest

from harness.core.config import parse_config
from harness.core.interfaces import Scenario, WalkAround
from harness.core.loop import run_trial
from harness.core.reply import DROPPED_CHARS, _parse_item, dropped_text, parse_reply, presses_cut_text
from harness.core.runlog import RunLog, read_trial
from harness.core.runner import replay_trial
from tests.test_loop import CorridorGame, ScriptedModel, last_user_text

FIX = Path(__file__).parent / "fixtures" / "appgame"
STATES = Path(__file__).resolve().parents[1] / "states" / "firered"


@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def start(bridge, name: str, tmp_path: Path):
    """The app game's checkpoint ``name`` loaded as the game's resume does, with its exploration memory."""
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(bridge, menu_choice=True, naming=True)
    state = tmp_path / f"{name}.state"
    shutil.copy(FIX / f"{name}.state", state)
    Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / f"{name}.state.adapter.json.gz").read_bytes()))
    adapter.resume(state, keep_memory=True)
    adapter.observe()
    return adapter


def act(adapter, *items):
    parsed = [a for i, x in enumerate(items) for a in _parse_item(x, i, pathfinder=True, menu_choice=True, naming=True)]
    result = adapter.act(parsed, auto_advance_text=True, walk_around=WalkAround())
    return result, adapter.observe()


def lines(text: str | None, word: str) -> list[str]:
    return [ln for ln in (text or "").splitlines() if word in ln]


# ---- 1. the clerk of the parcel scene ------------------------------------------------------


@pytest.mark.rom
def test_the_clerk_who_spoke_in_the_parcel_scene_counts_as_talked_to(bridge, tmp_path):
    adapter = start(bridge, "route22_t173", tmp_path)
    act(adapter, {"go_to": "Viridian City"})
    r, o = act(adapter, {"walk_to": [36, 20]}, {"button": "UP"})
    assert "entered Viridian City - Mart" in r.feedback and "Oak's Parcel" in r.feedback
    clerk = lines(o.explored_text, "clerk (2,3)")
    assert clerk and 'clerk (2,3) talked to, said "Hey! You came from PALLET TOWN?"' in clerk[0]
    assert "clerk (2,3) not talked to yet" not in clerk[0]


# ---- 2. a move, an item or a Pokémon at the action menu ------------------------------------


@pytest.mark.rom
def test_a_move_item_or_pokemon_sent_at_the_action_menu_names_the_entry_first(bridge):
    from tests.test_choose import STATES as CHOOSE_STATES, run, start as start_battle
    refused = '"{0}" is not an entry of this menu, so nothing was chosen. The entries are: FIGHT, BAG, POKéMON, RUN.'
    adapter = start_battle(bridge, CHOOSE_STATES / "fx_wild_battle_menu.state")
    r = run(adapter, "SCRATCH")
    assert r.feedback == (refused.format("SCRATCH") + ' SCRATCH is a move: choose FIGHT first, then the move; both can '
                          'be sent in one reply, as [{"choose": "FIGHT"}, {"choose": "SCRATCH"}].')
    assert r.details["chooses"][0]["moves"] == [] and r.requested == 1        # nothing pressed
    r = run(adapter, "charmander")
    assert r.feedback.endswith('charmander is a Pokémon in your party: choose POKéMON first, then the Pokémon; both can '
                               'be sent in one reply, as [{"choose": "POKéMON"}, {"choose": "charmander"}].')
    for name in ("HYPER BEAM", "POTION"):          # not a move it knows; no Potion in this bag: only the entries
        assert run(adapter, name).feedback == refused.format(name)
    adapter = start_battle(bridge, Path(__file__).parent / "fixtures" / "results" / "forest_no_pp_battle.state")
    assert run(adapter, "Potion").feedback == (refused.format("Potion") + ' Potion is an item in your bag: choose BAG '
                                               'first, then the item; both can be sent in one reply, as '
                                               '[{"choose": "BAG"}, {"choose": "Potion"}].')


# ---- 3. the nickname question -------------------------------------------------------------


@pytest.mark.rom
def test_the_nickname_question_and_a_name_typed_before_yes(bridge, tmp_path):
    adapter = start(bridge, "nickname_question", tmp_path)
    r, _ = act(adapter, {"type": "Map"})
    assert r.feedback == ('Could not type "Map" because no naming screen is open: a yes/no question is on the screen ("Do '
                          'you want to give a nickname to this BULBASAUR?"); answer YES first.')
    r, o = act(adapter, {"choose": "YES"})
    assert r.feedback == "Answered YES: the naming screen opened."
    r, _ = act(adapter, {"type": "Map"})
    assert r.feedback.startswith('Typed "Map": the naming screen closed with the name "Map".')
    adapter = start(bridge, "nickname_question", tmp_path)
    assert act(adapter, {"button": "A"})[0].feedback == "Pressed A: answered YES: the naming screen opened."


# ---- 4. the actions a cut left out --------------------------------------------------------


def test_the_words_of_a_cut_name_what_was_not_played():
    assert presses_cut_text(20, 10, "UP x10") == ("You asked for 20 presses; only the first 10 were used (at most 12 in "
                                                  "one answer); not played: UP x10.")
    # a record logged before (no "dropped"): the old words
    assert presses_cut_text(14, 9) == ("You asked for 14 presses; only the first 9 were used (at most 12 in one answer), "
                                       "the rest were dropped.")
    long = ", ".join(f'choose "ITEM NUMBER {i}"' for i in range(10))
    cut = dropped_text(long)
    assert len(cut) <= DROPPED_CHARS + 5 and cut.endswith(", ...") and long.startswith(cut[:-5])
    reply = json.dumps({"reasoning": "r", "actions": [{"button": "LEFT", "count": 10}, {"button": "UP", "count": 10},
                                                      {"walk_to": [3, 4]}, {"button": "A"}]})
    parsed = parse_reply(reply, pathfinder=True)
    assert parsed.presses_cut == (22, 10) and [type(a).__name__ for a in parsed.presses_dropped] == ["Press", "WalkTo", "Press"]


def test_the_next_feedback_names_the_dropped_actions_and_the_trial_replays(tmp_path):
    over = json.dumps({"reasoning": "r", "actions": [{"button": "RIGHT", "count": 9}, {"button": "RIGHT", "count": 5},
                                                     {"button": "A"}]})
    right = json.dumps({"reasoning": "r", "actions": [{"button": "RIGHT"}]})
    config = parse_config({"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 4}}, base_dir=tmp_path)
    model = ScriptedModel([over, right, right])
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, 3)
    run_trial(config, CorridorGame(40), model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    recs = read_trial(trial.turns_path.parent).records
    assert recs[0].extra["presses_cut"] == {"asked": 15, "used": 9, "dropped": "RIGHT x5, A"}
    assert ("You asked for 15 presses; only the first 9 were used (at most 12 in one answer); not played: RIGHT x5, A."
            in last_user_text(model.calls[1]))
    replayed = replay_trial(trial.turns_path.parent, CorridorGame(40), scenario, idle_frames=30)
    assert replayed.reproduced, replayed.describe()


# ---- 5. "(none)" only when nothing is left --------------------------------------------------


@pytest.mark.rom
def test_other_places_say_what_is_left_when_no_exit_is(bridge, tmp_path):
    adapter = start(bridge, "route22_t173", tmp_path)
    _, o = act(adapter, {"go_to": "Viridian City"})
    other = lines(o.explored_text, "Other places you have been")[0]
    # one step on Route 22 (T173): its south and west were never on screen
    assert "Route 22 (none; south and west sides not seen)" in other
    assert "Route 1 (none; ground not walked there; 2 people not talked to)" in other
    # rooms every tile of which was on screen keep "none"
    assert "Viridian City - School (none; 1 person not talked to)" in other
    assert "Viridian City - House (none; 3 people not talked to)" in other


# ---- 6. a run that aims past the map's edge -------------------------------------------------


@pytest.mark.rom
def test_a_run_aimed_past_the_edge_is_given_the_walk_to_the_edge(bridge, tmp_path):
    adapter = start(bridge, "route1_south", tmp_path)
    r, _ = act(adapter, {"button": "DOWN", "count": 10})
    assert r.feedback == ("Moved 3 of 10 steps down, then could not move from (9,35) into (9,36). You were not walked "
                          "around it: had nothing been in the way, these presses would have ended past the edge of this "
                          'place, and a way around stays in it; {"walk_to": [12, 39]} walks to the edge, then press DOWN '
                          "to cross it.")
    r, o = act(adapter, {"walk_to": [12, 39]}, {"button": "DOWN"})
    assert "Pallet Town" in o.location


# ---- 7. a sign already read -----------------------------------------------------------------


@pytest.mark.rom
def test_a_walk_into_a_sign_already_read_quotes_it(bridge, tmp_path):
    adapter = start(bridge, "route22_t173", tmp_path)
    act(adapter, {"go_to": "Viridian City"})
    r, _ = act(adapter, {"walk_to": [19, 16]}, {"button": "RIGHT", "count": 5})
    assert r.blocked_note == ('A sign is in the way at (20,16): signs cannot be walked onto. You have read it: '
                              '"VIRIDIAN CITY The Eternally Green Paradise".')


# ---- the new words, mapped back for the tests that replay older logs ------------------------


def test_the_new_sentences_are_left_out_by_the_old_words():
    from tests.test_wp739 import wp739_old_words
    refused = '"SCRATCH" is not an entry of this menu, so nothing was chosen. The entries are: FIGHT, BAG, POKéMON, RUN.'
    assert wp739_old_words(refused + ' SCRATCH is a move: choose FIGHT first, then the move; both can be sent in one '
                           'reply, as [{"choose": "FIGHT"}, {"choose": "SCRATCH"}].') == refused
    assert wp739_old_words('Could not type "Map" because no naming screen is open: a yes/no question is on the screen '
                           '("Do you want to give a nickname to this BULBASAUR?"); answer YES first.') == \
        'Could not type "Map" because no naming screen is open.'
    assert wp739_old_words("Answered YES: the naming screen opened.") == "Answered YES."
    assert wp739_old_words('... and a way around stays in it; {"walk_to": [12, 39]} walks to the edge, then press DOWN '
                           'to cross it.') == "... and a way around stays in it."
