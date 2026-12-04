"""WP8.20: four faults found by the log audit of the Gemma 4 12B's 3,083-turn game of Dec 2 to 3, 2026
(``runs/20261203-053515_gemma-4-12b-it-qat-q4_0_resume_full`` and the four runs it resumed from, turns
455 to 3537). Fixtures in ``tests/fixtures/wp820/`` (see its README).

1. A reply that was one JSON object with a syntax error was told "it must be one JSON object and nothing
   else" (all 9 skipped not_json turns); now the skipped-turn text and the retry say what is broken.
2. The escalation's "Actions you repeated most" grouped choose names case by case (T1357) and counted a
   go_to sent again on each place it crossed, as its feedback asked, as a repeat (T3516).
3. The goal note under "Check the item ball at (24,6)" said nothing of the way while the explored text
   said "no way found from here" (T2640, T2790) (ROM).
4. The facts did not say the active Pokémon was confused (T3446 to 3449) (ROM).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.core.reply import InvalidReply, json_problem, parse_reply, retry_message, skip_reason, skipped_turn_text
from harness.core.stuck import find_repeats, repeated_actions

FX = Path(__file__).resolve().parent / "fixtures" / "wp820"

# ---- 1. broken JSON -------------------------------------------------------------------------------------

# as logged (reasoning shortened)
T1824 = ('{"reasoning": "Bubble is super effective for this type.", '
         '"actions": [{"choose": "FIGHT"}, {"DOWN"}, {"choose": "Bubble"}]}')
T1469 = ('{"reasoning": "I will use Water Gun and select it.", '
         '"actions": [{"choose": "FIGHT"}, {"DOWN", "count": 2}, {"button": "A"}]}')
T888 = ('{"reasoning": "The girl is in Pewter City.", "actions": [{"button": "UP", "count": 2}], '
        '"side_goals": ["Talk to the girl at (6,15)  [in Pewter City]", "done": ["north_south_unexplored"], '
        '"goals": ["Explore Pewter City"]}')
T2391 = ('{"reasoning": "Go up.", "actions": [{"button": "UP", "count": 3}], "goals": ["Explore Mt. Moon - B1F"]涌}')
T2105 = ('{"reasoning": "Keep exploring.", "actions": [{"button": "RIGHT", "count": 4}, {"button": "UP", "count": 3}]}\n'
         '{"goals": ["Find items"], "side_goals": []}')
PROSE = 'I will go up.\n{"reasoning": "go up", "actions": [{"button": "UP"'


def _invalid(text: str) -> InvalidReply:
    with pytest.raises(InvalidReply) as err:
        parse_reply(text, knowledge=True, side_goals=True, pathfinder=True, menu_choice=True, rescue=True)
    assert err.value.reason == "not_json"      # the reason code is unchanged: counts stay comparable
    return err.value


def test_a_broken_action_is_quoted_with_how_an_action_is_written():
    assert json_problem(T1824) == ('the JSON is broken near {"DOWN"}: a text inside an object must be a field name '
                                   'followed by : and a value; each action is an object such as '
                                   '{"button": "DOWN", "count": 2}')
    assert json_problem(T1469).startswith('the JSON is broken near {"DOWN", "count": 2}: ')
    assert _invalid(T1824).message == json_problem(T1824)


def test_a_list_left_open_and_a_stray_character_are_named():
    assert json_problem(T888) == ('the JSON is broken near ...at (6,15) [in Pewter City]", "done": ["north_south_unex...: '
                                  'a list was not closed with ] before the next field')
    assert json_problem(T2391).endswith(": the character '涌' does not belong there")
    assert "each action" not in json_problem(T888)         # the error is not in the actions


def test_two_objects_one_after_the_other():
    assert json_problem(T2105) == ("you sent 2 JSON objects one after the other; every field (reasoning, actions, "
                                   "goals and the rest) goes in one object")


def test_prose_and_whole_objects_keep_the_old_wording():
    assert json_problem(PROSE) is None
    assert json_problem("Sure, I press A.") is None
    assert json_problem('{"reasoning": "x", "actions": [{"button": "A"}]}\nHope this helps.') is None
    assert json_problem('{"reasoning": "x", "actions": [{"button": "A"}]}') is None
    assert json_problem('{"reasoning": "x", "reasoning": "y"}') == "the JSON object is not valid: duplicate key 'reasoning'"
    assert json_problem('{"reasoning": "x", "actions": [') == "the JSON ends before the object is closed"
    assert json_problem('```json\n' + T1824 + '\n```').startswith('the JSON is broken near {"DOWN"}')


def test_the_skipped_turn_and_the_retry_say_what_is_broken():
    old = ("Your last reply could not be read: it must be one JSON object and nothing else, so nothing was pressed. "
           "Reply with only the JSON object.")
    assert skipped_turn_text("not_json") == old                       # no text: as before
    assert skipped_turn_text("not_json", reply=PROSE) == old          # prose around the JSON: as before
    assert skipped_turn_text("not_json", reply=T1824) == (
        'Your last reply could not be read: the JSON is broken near {"DOWN"}: a text inside an object must be a field '
        'name followed by : and a value; each action is an object such as {"button": "DOWN", "count": 2}. Nothing was '
        'pressed; send the whole reply again as one valid JSON object.')
    retry = retry_message(_invalid(T1824), knowledge=True, pathfinder=True, menu_choice=True)
    assert retry.startswith('Your last reply was not valid: the JSON is broken near {"DOWN"}: ')
    assert "nothing else" not in skipped_turn_text("not_json", reply=T1824)


def test_the_history_line_names_the_kind():
    assert skip_reason("not_json", T1824) == "not_json:broken"
    assert skip_reason("not_json", T2105) == "not_json:several"
    assert skip_reason("not_json", PROSE) == "not_json" and skip_reason("bad_count", T1824) == "bad_count"
    assert skip_reason("not_json", "") == "not_json" and skip_reason(None, None) is None
    assert skipped_turn_text("not_json:broken", history=True) == (
        "Your reply could not be read: its JSON had a syntax error, so nothing was pressed.")
    assert skipped_turn_text("not_json:several", history=True).startswith(
        "Your reply could not be read: it held several JSON objects one after the other")


def test_the_loop_feedback_and_history_name_the_broken_object(tmp_path):
    from harness.core.runlog import read_trial
    from tests.test_loop import RIGHT, run
    import json
    result, game, model, trial = run(tmp_path, [T1824, T1824, RIGHT], budget=2, pass_milestone=None)
    records = read_trial(trial.turns_path.parent).records
    assert records[0].skipped and records[0].invalid_reason == "not_json"
    assert records[0].feedback.startswith('Your last reply could not be read: the JSON is broken near {"DOWN"}')
    third = json.dumps(model.calls[2]["messages"])
    assert "Turn 1: Your reply could not be read: its JSON had a syntax error, so nothing was pressed." in third
    second = json.dumps(model.calls[1]["messages"])        # the retry within turn 1
    assert "the JSON is broken near" in second


# ---- 2. escalation repeat counts ------------------------------------------------------------------------


def _entry(place, actions, turn):
    """A stretch entry: (digest, place after the act, actions, from, result, novel, sent on)."""
    return ("d", place, actions, "f", None, None, turn)


def test_choose_names_are_compared_ignoring_case():
    entries = [_entry("Mt. Moon - B1F", 'choose "FIGHT", choose "BUBBLE"', 1),
               _entry("Mt. Moon - B1F", 'choose "FIGHT", choose "Bubble"', 2),
               _entry("Mt. Moon - B1F", 'choose "FIGHT", choose "BUBBLE"', 3),
               _entry("Mt. Moon - B1F", 'choose "FIGHT", choose "Bubble"', 4)]
    # T1357 as logged: 'choose "FIGHT", choose "BUBBLE" (4 times), choose "FIGHT", choose "Bubble" (4 times)'
    assert repeated_actions(entries) == (('choose "FIGHT", choose "Bubble"', 4),)


def test_a_go_to_carried_on_across_places_is_not_a_repeat():
    # T3507 to 3510 as logged: each go_to entered the next place, and the feedback said to send it again
    entries = [_entry("Route 4 - Pokémon Center 2F", "A", 3506),
               _entry("Route 4 - Pokémon Center 1F", 'go to "Pokémon Center 1F"', 3507),
               _entry("Route 4", 'go to "Mt. Moon - B2F"', 3508),
               _entry("Mt. Moon - 1F", 'go to "Mt. Moon - B2F"', 3509),
               _entry("Mt. Moon - 1F", 'go to "Mt. Moon - B2F"', 3510)]   # stopped by a battle in 1F
    assert repeated_actions(entries) == ()


def test_a_door_walked_through_again_and_again_still_counts():
    loop = []
    for i in range(3):
        loop += [_entry("Lab", "UP", 2 * i), _entry("Pallet Town", "DOWN", 2 * i + 1)]
    assert repeated_actions([_entry("Pallet Town", "LEFT", -1)] + loop) == (("UP", 3), ("DOWN", 3))


def test_a_move_that_ended_in_a_white_out_still_counts():
    # T3500 to 3502: the third SPLASH lost the battle and the player woke in the Pokémon Center
    entries = [_entry("Mt. Moon - B2F", 'choose "FIGHT", choose "SPLASH"', 3500),
               _entry("Mt. Moon - B2F", 'choose "FIGHT", choose "SPLASH"', 3501),
               _entry("Route 4 - Pokémon Center 1F", 'choose "FIGHT", choose "SPLASH"', 3502)]
    assert repeated_actions(entries) == (('choose "FIGHT", choose "SPLASH"', 3),)


def test_the_mirror_groups_choose_names_ignoring_case():
    entries = [("d", "B1F", 'choose "Bubble"', "s", "Chose BUBBLE and the turn played out", True, 1),
               ("d", "B1F", 'choose "BUBBLE"', "s", "Chose BUBBLE and the turn played out", True, 2)]
    (rep,) = find_repeats(entries)
    assert rep.turns == (1, 2) and rep.actions == 'choose "BUBBLE"'


# ---- 3. the goal note's way (the loop half; the ROM half below) -----------------------------------------


def test_the_loop_asks_for_the_way_only_with_the_pathfinder(tmp_path):
    from tests.test_goal_check import TURNS, RoomsGame, run

    class ReachGame(RoomsGame):
        def __init__(self):
            super().__init__()
            self.reach: list[bool] = []

        def spot_of(self, text, about=None, written=None, reach=False):
            self.reach.append(reach)
            return "Here, (5,14) is open ground; no way found from here." if reach else "Here, (5,14) is open ground."

    on, off = ReachGame(), ReachGame()
    _, records = run(tmp_path / "on", on, TURNS, goal_check=True, pathfinder=True)
    assert on.reach and all(on.reach) and "no way found" in records[2].extra["goal_notes"]["Read the sign at (5,14)"]
    _, records = run(tmp_path / "off", off, TURNS, goal_check=True)
    assert off.reach and not any(off.reach)
    assert records[2].extra["goal_notes"]["Read the sign at (5,14)"] == "Here, (5,14) is open ground."

    class OldGame(RoomsGame):       # an adapter whose spot_of takes no ``reach`` keeps its ``written``
        def __init__(self):
            super().__init__()
            self.given = []

        def spot_of(self, text, about=None, written=None):
            self.given.append(written)
            return "Here, (5,14) is open ground."

    old = OldGame()
    _, records = run(tmp_path / "old", old, TURNS, goal_check=True, pathfinder=True)
    assert old.given and "Corridor" in old.given and records[2].extra["goal_notes"]


# ---- ROM: 3 and 4 ---------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


@pytest.mark.rom
def test_the_goal_note_says_there_is_no_way(adapter):
    adapter.resume(FX / "gemma12_moon_turn_002650.state", keep_memory=True)
    obs = adapter.observe()
    goal = "Check the item ball at (24,6)"
    # turn 2650 as logged, and with the way when the core shows the planner's marks
    assert adapter.spot_of(goal) == (
        "Here in Mt. Moon - B2F, (24,6) is off screen; you last saw the item ball there, not checked yet.")
    # (WP7.47: and the part of B2F it lies in, as the explored text's parts line says it)
    part = "; it is in the middle part of this place: no way you have used reaches the middle part."
    assert adapter.spot_of(goal, reach=True) == (
        "Here in Mt. Moon - B2F, (24,6) is off screen; you last saw the item ball there, not checked yet; "
        "no way found from here" + part)
    assert "item ball (24,6) not checked yet, no way found from here" in obs.explored_reach_text   # the same fact
    assert "no way you have used reaches the middle part" in obs.explored_reach_text
    assert adapter.spot_of("Go to the stairs at (25,21)", reach=True).endswith(
        "(25,21) is stairs or an entrance, not entered yet; no way found from here" + part)
    # a tile with an ordinary way, and the player's own tile, say nothing more
    assert adapter.spot_of("Go to (25,28)", reach=True) == "Here in Mt. Moon - B2F, (25,28) is open ground."
    assert adapter.spot_of("Stay at (28,26)", reach=True) == "Here in Mt. Moon - B2F, (28,26) is where you are standing."


@pytest.mark.rom
def test_confusion_is_in_the_battle_line(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.facts import read_facts
    from harness.gen3.party import is_confused, read_battlers
    from harness.gen3.profiles import profile_for
    bridge = MgbaBridge(rom_path)
    bridge.load_state(FX / "zubat_confused.state")
    profile = profile_for(bridge)
    facts = read_facts(bridge, profile)
    ours = [b for b in read_battlers(bridge, profile).battlers if b.side == "player"][0]
    assert facts.mode == "battle" and ours.status2 == 0x3 and is_confused(ours)
    # turn 3446 logged "Your active Pokémon: Wartortle (party member 1, below)" after "WARTORTLE became confused!"
    assert "Your active Pokémon: Wartortle (party member 1, below), confused\n" in facts.text
    assert "1. Wartortle Lv 32, HP 21/91, paralysis, Protect 0/10" in facts.text     # the party line is unchanged
    assert "Opponent (wild): Zubat Lv 11, HP 6%\n" in facts.text


def test_confusion_words_on_both_sides():
    from dataclasses import replace
    from harness.gen3.party import MoveSlot, battler_line, opponent_line
    from tests.test_team import battler
    b = battler(stat_stages={"defense": 1})
    assert "confused" not in battler_line(b) and "confused" not in opponent_line(b)
    c = replace(b, status2=0x2 | 0x10)            # 2 confusion turns left, and an uproar bit that is not shown
    assert opponent_line(c) == "Opponent: Rattata Lv 3, HP 60%, burn, confused"
    # after the moves, before the stat stages: the facts can still say "(party member 1, below), confused"
    assert battler_line(c) == "Rattata Lv 3, HP 6/10, burn, confused, Defense +1"
    assert MoveSlot is not None
