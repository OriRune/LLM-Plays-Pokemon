"""WP7.49: five faults found in Qwen 4 35B's long game of Dec 5, 2026
(``.claude/worktrees/run11/runs/20261205-023304_Qwen4-35B-A3B-UD-Q4_K_M_resume_full``), each reproduced
through ``act`` on the original code from the run's checkpoints first (every logged turn replayed the same).

1. An item that cannot run while plain text is up, after one that left text on screen: T2047 sent FIGHT, A,
   walk_to (18,37); the move won the battle, the walk "could not walk to (18,37) because a battle is on", and
   only then auto-advance paged the text ("...; along the way the battle ended: you won, and you can move
   again"). 23 such turns in the run (walks, go_tos after RUN, a walk after SEE YA!). Under auto-advance the
   text is now paged before such an item (``actions.PagedRun``), told where it happened. T2044 (FIGHT, A,
   walk_to; the turn played out and the action menu came back) said of the walk "send it again now that the
   menu is open"; a walk gets no such advice in a menu.
2. Mt. Moon 1F's three stairs all read "leads to B1F", B1F being three parts. An exit used or arrived
   through now names the part it leads into (``parts.dest_name``): "leads to Mt. Moon - B1F (north part)".
3. Route 23's badge guard stopped the player 7 times and no stop was remembered: the stops were cleared
   at the gatehouse door, where the quest log's ``FLAG_SYS_QL_DEPARTED`` changed the progress tokens'
   flag count (``evidence.stop_story`` leaves the quest log out). The guard's script is a coord event
   that never sets ``gSpecialVar_LastTalked``, so he stays "not talked to yet" (WP7.5): that is true, the
   player never spoke to him, and the stop's own words now say what happened.
4. "Nothing left here. In Pokémon Center 1F (...)" on Route 4: places are named by their full label.
5. A turn skipped for ``missing_field`` or ``no_actions`` named the code only; it now says what was wrong.

Without the ROM: the words. With the ROM (``rom``): the run's saves in ``tests/fixtures/wp749/`` (made by
replaying the logged turns from its checkpoints on the original code) and the logged turns 2808 to 2816.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import Button, Choose, WalkAround, WalkTo
from harness.core.reply import action_from_json, reply_problem, skip_reason, skipped_turn_text
from harness.gen3.actions import (DIALOG_CHANGED, PagedRun, PressRecord, TextLog, _not_run_sentence,
                                  _paged_phrase)
from harness.gen3.evidence import stop_story
from harness.gen3.explore import _shortener, _town_shortener
from harness.gen3.mode import ModeState
from tests.test_parts import _memory as _cave_memory

FIX = Path(__file__).resolve().parent / "fixtures" / "wp749"
ROOT = Path(__file__).resolve().parent.parent


# --- 1. text paged before an item, and the not-run sentence of a walk in a menu ---------------------

def _facts(mode, detail, idle=True, waiting_for=None, text=None):
    return SimpleNamespace(mode_state=ModeState(mode, detail, idle, waiting_for, text))


MOVE_LIST = _facts("battle", "battle_move_menu", waiting_for="menu")
ACTION_MENU = _facts("battle", "battle_action_menu", waiting_for="menu")


def test_a_walk_left_unrun_in_a_menu_is_not_told_to_be_sent_again_there():
    a = PressRecord(1, Button.A, 1, MOVE_LIST, ACTION_MENU, None, True, False, "changed", DIALOG_CHANGED, 2)
    # T2044 logged: "A menu opened after A, so the action you sent after it was not run: send it again now
    # that the menu is open." of a walk_to (18,37), in a battle
    assert _not_run_sentence(DIALOG_CHANGED, a, MOVE_LIST, ACTION_MENU, ACTION_MENU, 1, WalkTo(18, 37)) == (
        "A menu opened after A, so the action you sent after it was not run.")
    assert _not_run_sentence(DIALOG_CHANGED, a, MOVE_LIST, ACTION_MENU, ACTION_MENU, 1, Choose("FIGHT")).endswith(
        "send it again now that the menu is open.")
    assert _not_run_sentence(DIALOG_CHANGED, a, MOVE_LIST, ACTION_MENU, ACTION_MENU, 1, Button.A).endswith(
        "send it again now that the menu is open.")


def test_the_paged_phrase_says_the_boxes_and_where_it_stopped_unless_free():
    assert _paged_phrase(PagedRun(2, 3, ended="free", boxes=1)) == "the text was advanced for you (1 box)"
    assert _paged_phrase(PagedRun(2, 3, ended="question", detail="battle_yes_no", boxes=8)) == (
        "the text was advanced for you (8 boxes) and now a question is waiting")
    assert _paged_phrase(PagedRun(2, 3, ended="menu", detail="battle_party_menu", boxes=1)) == (
        "the text was advanced for you (1 box) and now the Pokémon list is open")


def test_flush_commits_a_box_that_has_left_the_screen_and_keeps_one_still_on_it():
    box = ModeState("battle", "battle_message", True, "advance_text", "Wild ZUBAT\nfainted!")
    log = TextLog(None, menu_messages=True)
    log.see(box)
    log.flush(box)                                              # still on screen: kept back
    assert log.done == []
    log.flush(ModeState("overworld", "free", True, "movement", None))
    assert log.done == ["Wild ZUBAT\nfainted!"]
    assert log.finish(ModeState("overworld", "free", True, "movement", None)) == ("Wild ZUBAT\nfainted!",)


# --- 2. the part an exit leads into -----------------------------------------------------------------

def test_an_exit_used_names_the_part_it_leads_into():
    ex = _cave_memory()
    text = ex.text("1.2", 3, 2)
    assert "- stairs or entrance (1,1): leads to Cave - B2F (north part)" in text
    assert "- stairs or entrance (4,1): leads to Cave - B2F (middle part)" in text
    notes = ex.map_notes("1.2")
    assert notes.exits[(1, 1)][1] == "to Cave - B2F (north part)"
    assert notes.exits[(4, 1)][1] == "to Cave - B2F (middle part)"
    # B2F's own exits lead to B1F, one place: no part
    assert "- stairs or entrance (1,1), in the north part: leads to Cave - B1F\n" in ex.text("1.3", 6, 6)
    # a part not seen yet is not named
    ex.maps["1.3"].seen = {(x, y) for x in range(14) for y in range(6, 14)}
    assert "- stairs or entrance (1,1): leads to Cave - B2F\n" in ex.text("1.2", 3, 2) + "\n"


# --- 3. the story that clears the stops leaves the quest log out -----------------------------------

class _Profile:
    flags = {"FLAG_SYS_QL_DEPARTED": 0x808, "FLAG_BADGE01_GET": 0x820}
    vars = {"VAR_QUEST_LOG_MAP": 0x4001, "VAR_MAP_SCENE_ROUTE23": 0x4002}


def _flag_bytes(*ids):
    data = bytearray(0x120 - 4)
    for i in ids:
        data[i // 8 - 4] |= 1 << (i % 8)
    return bytes(data)


def _var_bytes(**values):
    data = bytearray(0x200)
    for name, value in values.items():
        i = (_Profile.vars[name] - 0x4000) * 2
        data[i:i + 2] = value.to_bytes(2, "little")
    return bytes(data)


def test_the_stop_story_ignores_the_quest_logs_bookkeeping_and_sees_the_story():
    p = _Profile()
    base = stop_story(_flag_bytes(0x820), _var_bytes(), {"left_house"}, p)
    assert stop_story(_flag_bytes(0x820, 0x808), _var_bytes(), {"left_house"}, p) == base     # a door
    assert stop_story(_flag_bytes(0x820), _var_bytes(VAR_QUEST_LOG_MAP=7), {"left_house"}, p) == base
    assert stop_story(_flag_bytes(0x820, 0x821), _var_bytes(), {"left_house"}, p) != base     # a badge
    assert stop_story(_flag_bytes(0x820), _var_bytes(VAR_MAP_SCENE_ROUTE23=1), {"left_house"}, p) != base
    assert stop_story(_flag_bytes(0x820), _var_bytes(), {"left_house", "boulder_badge"}, p) != base
    assert stop_story(None, _var_bytes(), set(), p) is None


# --- 4. every place by its full label ---------------------------------------------------------------

def test_places_are_named_in_full_and_a_short_name_sent_is_still_understood():
    assert _shortener("Route 4")("Route 4 - Pokémon Center 1F") == "Route 4 - Pokémon Center 1F"
    assert _shortener("Mt. Moon - 1F")("Mt. Moon - B1F") == "Mt. Moon - B1F"
    assert _town_shortener("Route 4")("Route 4 - Pokémon Center 1F") == "Pokémon Center 1F"


# --- 5. a skipped turn says what was wrong ----------------------------------------------------------

T1998 = ('{"comment": "Going in circles.", "reasoning": "I am stuck.", "actions": [{"recall": ["mt_moon_structure"]}]}')
"""T1998's reply without the walk_to it also sent: since WP2.24 a recall sent as an action beside another action
is moved to the reply's recall (``reply`` rule 11b), and only a reply with nothing else is refused."""
T3263 = '{"reasoning": "Let me recall.", "actions": [], "recall": ["cerulean_path_plan"], "next": "Recall."}'


def test_a_skipped_turn_names_the_missing_field_and_the_empty_actions():
    # logged: "Your last reply could not be used (missing_field), so nothing was pressed." Since WP8.56 such a
    # reply is refused as recall_only and its retry gets the entries; a skip says so.
    from harness.core.reply import InvalidReply, parse_reply
    with pytest.raises(InvalidReply) as error:
        parse_reply(T1998, knowledge=True, commentary=True)
    assert error.value.reason == "recall_only" and error.value.names == ("mt_moon_structure",)
    assert skipped_turn_text("recall_only", reply=T1998).startswith(
        "Your last reply only asked to recall entries and sent no action, so nothing was pressed.")
    with pytest.raises(InvalidReply) as error:        # T3263 recalls with empty actions: recall_only too
        parse_reply(T3263, knowledge=True)
    assert error.value.reason == "recall_only"
    empty = '{"reasoning": "Let me think.", "actions": []}'
    assert skipped_turn_text("no_actions", reply=empty) == (
        'Your last reply could not be used: the "actions" list is empty: send at least one action, so nothing '
        "was pressed.")
    assert skip_reason("no_actions", empty) == 'no_actions:the "actions" list is empty: send at least one action'
    assert reply_problem('{"reasoning": "x"}', "missing_field") == "the reply has no 'actions'"
    assert reply_problem('{"actions": [{"button": "A"}]}', "missing_field") is None   # played since WP8.62
    assert skipped_turn_text("missing_field") == "Your last reply could not be used (missing_field), so nothing was pressed."


# --- On the real game -----------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True, choice_types=False)


def _resume(adapter, name):
    adapter.resume(FIX / f"{name}.state")
    return adapter.observe()


def _act(adapter, actions, auto=True):
    return adapter.act([action_from_json(x, "actions") for x in actions], auto_advance_text=auto,
                       walk_around=WalkAround(2.0, 4))


T2047 = [{"choose": "FIGHT"}, {"button": "A", "count": 1}, {"walk_to": [18, 37]}]
WON = ('WARTORTLE used\nTACKLE!', 'Wild ZUBAT\nfainted!', 'WARTORTLE gained\n61 EXP. Points!')


@pytest.mark.rom
def test_rom_t2047_the_won_battle_is_paged_before_the_walk(adapter):
    _resume(adapter, "qwen4_turn2046")
    r = _act(adapter, T2047)
    # logged: "..., then could not walk to (18,37) because a battle is on. The text was advanced for you
    # (4 boxes); along the way the battle ended: you won, and you can move again. ..."
    assert r.feedback.startswith("Chose FIGHT: the move list opened, then chose TACKLE and battle text appeared, "
                                 "then the text was advanced for you (4 boxes) and the battle ended: you won, "
                                 "then walked 17 of 46 steps toward (18,37), then a battle started (wild Zubat Lv 7).")
    assert r.seen_text[:4] == ("Wild ZUBAT used\nASTONISH!",) + WON          # in the order they were seen
    assert r.details["paged_before"][0]["item"] == 2 and r.details["paged_before"][0]["ended"] == "free"
    assert r.executed[-1] == WalkTo(18, 37)
    # without auto-advance nothing of it runs
    _resume(adapter, "qwen4_turn2046")
    r = _act(adapter, T2047, auto=False)
    assert "could not walk to (18,37) because a battle is on" in r.feedback and "paged_before" not in r.details


@pytest.mark.rom
def test_rom_t2918_the_marts_goodbye_is_paged_before_the_walk_out(adapter):
    _resume(adapter, "qwen4_turn2917")
    r = _act(adapter, [{"choose": "SEE YA!"}, {"walk_to": [4, 7]}, {"button": "DOWN", "count": 1}])
    # logged: "Chose SEE YA!: a message appeared, then could not walk to (4,7) because text is on the screen.
    # The text was advanced for you (1 box), and you can move again. The action you sent after it was not run
    # either."
    assert r.feedback == ("Chose SEE YA!: a message appeared, then the text was advanced for you (1 box), then "
                          "walked 4 steps to the exit at (4,7) and went through it into Viridian City. The place "
                          "changed after the walk_to, so the action you sent after it was not run.")
    assert r.seen_text == ("Please come again!",)


@pytest.mark.rom
def test_rom_t3288_paging_that_stops_at_a_question_says_so_and_the_walk_still_waits(adapter):
    _resume(adapter, "qwen4_turn3287")
    r = _act(adapter, [{"choose": "FIGHT"}, {"choose": "WATER GUN"}, {"walk_to": [18, 37]}])
    assert r.feedback.startswith("Chose FIGHT: the move list opened, then chose WATER GUN and battle text appeared, "
                                 "then the text was advanced for you (8 boxes) and now a question is waiting, then "
                                 "could not walk to (18,37) because a battle is on.")
    assert "Wartortle grew to Lv 31." in r.feedback
    assert r.seen_text[-1] == "But, WARTORTLE can't learn\nmore than four moves."


@pytest.mark.rom
def test_rom_a_choose_after_shift_on_the_pokemon_in_battle_runs_on_the_list(adapter):
    adapter.resume(ROOT / "tests" / "fixtures" / "wp741" / "geodude_battle.state")
    adapter.observe()
    r = adapter.act([Choose("POKéMON"), Choose("WARTORTLE"), Choose("SHIFT"), Choose("MAGIKARP"), Choose("SHIFT")],
                    auto_advance_text=True, walk_around=WalkAround(2.0, 4))
    # before: 'then "MAGIKARP" could not be chosen because text is on the screen'
    assert r.feedback.startswith("Chose POKéMON: the Pokémon list opened, then chose WARTORTLE: a Pokémon submenu "
                                 "opened, then chose SHIFT: a message appeared, then the text was advanced for you "
                                 "(1 box) and now the Pokémon list is open, then chose MAGIKARP: a Pokémon submenu "
                                 "opened, then sent out MAGIKARP in place of WARTORTLE, and the turn played out.")
    assert r.feedback.endswith('The game said: "WARTORTLE is already in battle!"')
    assert r.seen_text[:3] == ("WARTORTLE is already\nin battle!", "WARTORTLE, that's enough!\nCome back!",
                               "Go! MAGIKARP!")


@pytest.mark.rom
def test_rom_mt_moon_1f_names_the_part_of_b1f_each_stair_leads_into(adapter):
    _resume(adapter, "qwen4_turn2034")
    text = adapter.last_reach_texts[0].splitlines()
    exits = text[text.index("Exits seen here:") + 1:][:4]
    # logged at T2035: "- stairs or entrance (5,6): leads to B1F, used 10 times", and the same for (19,14) and (31,16)
    assert [line.split(";")[0] for line in exits] == [
        "- stairs or entrance (5,6): leads to Mt. Moon - B1F (north-west part), used 10 times",
        "- stairs or entrance (19,14): leads to Mt. Moon - B1F (north part), used 8 times",
        "- stairs or entrance (31,16): leads to Mt. Moon - B1F (south-east part), used 20 times",
        "- exit mat (18,37), press DOWN (walk_to goes through): leads to Route 4, used 34 times",
    ]
    other = next(line for line in text if line.startswith("Other places you have been"))
    assert "Route 4 - Pokémon Center 1F" in other and ", Pokémon Center 1F" not in other     # 4. full labels


@pytest.mark.rom
def test_rom_route_23s_guard_is_remembered_through_the_gatehouse(adapter):
    turns = {r["turn"]: r for r in json.loads((FIX / "qwen4_turns_2808_2816.json").read_text())["turns"]}
    _resume(adapter, "qwen4_turn2807")
    route23 = None
    for t in range(2808, 2817):
        o = adapter.observe()
        assert o.location == turns[t]["location"], t
        if t == 2814:
            # logged: "The north side of this place has not been seen: (13,146), 12 steps from here (north-east
            # of you), brings more of it into view." past the guard who had stopped the player at 2808 and 2811
            assert turns[t]["target_text"].startswith("The north side of this place has not been seen")
            assert not (adapter.target_text or "").startswith("The north side")
            assert (13, 149) in route23.stops                   # through the gatehouse door and back
            # the player never pressed A at him, but his scene turned him to the player and spoke: since WP7.57 that
            # counts as a conversation (it had read "policeman (15,149) not talked to yet")
            assert 'policeman (15,149) talked to, said "You can pass here only if you have' in o.explored_text
        r = _act(adapter, turns[t]["actions"])
        assert r.seen_text == tuple(turns[t]["seen_text"] or ()), t
        route23 = adapter.explorer.maps["3.42"]
        if t == 2808:
            assert route23.stops and route23.stop_info[(13, 149)].text.startswith("You can pass here only if")
        if t == 2814:
            assert "The only way found crosses (13,149), where you were stopped before by" in r.feedback
    assert route23.stop_info[(13, 149)].times >= 2               # firm: it does not lapse by time
