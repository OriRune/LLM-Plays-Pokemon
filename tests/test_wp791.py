"""WP7.91 (P3): what the screen shows where a move is learned or forgotten, the player's own record with its moves
under the opt-in switch ``move_record``, and the money a white-out cost.

The problem (Terra game 2, T11465): "Frenzy Plant has no PP left, so I'll replace it with Cut". The forget screen's
text gave names and PP; the frame also shows each move's type, and the POWER, ACCURACY and EFFECT of the move under
the cursor. Now the text says so too (unswitched: it is the screen), and under ``menu_choice`` every entry carries
it (as WP2.19 and WP2.20 did for items and TMs). Never an effectiveness or a judgement.
"""
from __future__ import annotations

import dataclasses
import re
import shutil
from pathlib import Path

import pytest

from harness.core.config import ConfigError, HelpConfig, PromptConfig
from harness.gen3.moverecord import FOOTER, MoveRecord, decision, finished, learning_box, question_move

FIX = Path(__file__).parent / "fixtures" / "wp774"

_WP791 = (re.compile(r", and the loss cost you ¥\d+ of your money(?=\.)"),)


def wp791_old_words(feedback: str) -> str:
    """A feedback line without WP7.91's money clause on the white-out sentence, for the tests that replay logs made
    before it."""
    for pattern in _WP791:
        feedback = pattern.sub("", feedback)
    return feedback


def test_old_words_strip_the_money_clause():
    new = ("You whited out and were taken to Indigo Plateau - Pokémon Center 1F, and the loss cost you ¥9600 of "
           "your money. Your party is fully healed again")
    assert wp791_old_words(new) == ("You whited out and were taken to Indigo Plateau - Pokémon Center 1F. Your party "
                                    "is fully healed again")


# ---- the ledger, on records shaped as the turn log's facts --------------------------------------------------------

def mon(moves, level=30, nick="VENUSAUR", species="Venusaur", personality=7, ot=9):
    return {"personality": personality, "ot_id": ot, "nickname": nick, "species": species, "level": level,
            "state": "ok", "moves": [{"id": i + 1, "name": n, "pp": pp, "max_pp": mx}
                                     for i, (n, pp, mx) in enumerate(moves)]}


def data(party, bag=None, detail="free", text="", location="Route 1"):
    return {"party": party, "mode_detail": detail, "mode_text": text, "location": location,
            "snapshot": {"bag": bag or {}}}


def use(move, *kinds, actor="VENUSAUR", species="Venusaur", attribution="ok", side="player", move_class="physical"):
    return {"side": side, "attribution": attribution, "actor": actor, "actor_species": species, "move": move,
            "messages": [{"kind": k} for k in kinds], "move_class": move_class}


FOUR = [("Frenzy Plant", 0, 5), ("Strength", 3, 15), ("Double Team", 15, 15), ("Frustration", 19, 20)]


def test_a_finish_needs_the_foe_fainted_and_nothing_that_says_it_missed():
    assert finished(use("STRENGTH", "target_fainted"))
    assert finished(use("STRENGTH", "crit", "super", "target_fainted"))
    assert not finished(use("STRENGTH"))
    assert not finished(use("STRENGTH", "missed", "target_fainted"))
    assert not finished(use("LEECH SEED", "target_fainted", move_class="status"))


def test_uses_are_counted_per_member_and_only_when_attributed():
    rec = MoveRecord()
    party = data([mon(FOUR)])
    rec.add_uses(("b", 1), [use("STRENGTH", "target_fainted"), use("STRENGTH"), use("FRENZY PLANT", "target_fainted"),
                            use("STRENGTH", attribution="ambiguous"), use("STRENGTH", side="foe"),
                            use("STRENGTH", actor="LAPRAS", species="Lapras")], party, trainer=True, turn=10)
    moves = rec.members["7:9"]["moves"]
    assert (moves["STRENGTH"]["used"], moves["STRENGTH"]["fin"]) == (2, 1)
    assert (moves["FRENZY PLANT"]["used"], moves["FRENZY PLANT"]["fin"]) == (1, 1)
    assert rec.battles[-1]["trainer"] and rec.battles[-1]["uses"]["7:9"]["STRENGTH"] == [2, 1]


def test_a_tm_that_left_the_bag_and_an_hm_that_stayed_are_told():
    rec = MoveRecord()
    three = [("Frenzy Plant", 5, 5), ("Strength", 15, 15), ("Double Team", 15, 15)]
    start = data([mon(three)], {"TM Case": [{"name": "TM21 Frustration", "quantity": 1}],
                                "Key Items": [{"name": "HM01 Cut", "quantity": 1}]})
    end = data([mon(three + [("Frustration", 20, 20)])], {"Key Items": [{"name": "HM01 Cut", "quantity": 1}]})
    rec.end_act(start, end, turn=100)
    assert rec.members["7:9"]["moves"]["FRUSTRATION"]["learned"] == {"turn": 100, "place": "Route 1", "item": "TM21",
                                                                      "left_bag": True}
    start2 = data([mon(three[1:] + [("Frustration", 20, 20)])], {"Key Items": [{"name": "HM01 Cut", "quantity": 1}]})
    end2 = data([mon(three[1:] + [("Frustration", 20, 20), ("Cut", 30, 30)])],
                {"Key Items": [{"name": "HM01 Cut", "quantity": 1}]})
    rec.end_act(start2, end2, turn=101)
    assert rec.members["7:9"]["moves"]["CUT"]["learned"]["item"] == "HM01"
    assert rec.members["7:9"]["moves"]["CUT"]["learned"]["left_bag"] is False
    assert [t["item"] for t in rec.taught] == ["TM21", "HM01"]


def test_a_move_learned_some_acts_after_the_level_rose_is_a_level_up_and_a_tutors_is_not():
    rec = MoveRecord()
    three = [("Tackle", 35, 35), ("Vine Whip", 10, 10), ("Leech Seed", 10, 10)]
    rec.end_act(data([mon(three, level=21)]), data([mon(three, level=22)]), turn=625)      # "grew to LV. 22!"
    rec.end_act(data([mon(three, level=22)]), data([mon(three + [("Razor Leaf", 25, 25)], level=22)]), turn=627)
    assert rec.members["7:9"]["moves"]["RAZOR LEAF"]["learned"]["level"] == 22
    four = three + [("Razor Leaf", 25, 25)]
    rec.end_act(data([mon(four, level=22)]), data([mon(three + [("Frenzy Plant", 5, 5)], level=22)]), turn=700)
    assert "level" not in rec.members["7:9"]["moves"]["FRENZY PLANT"]["learned"]


def test_pp_back_to_full_names_the_white_out_or_the_item():
    rec = MoveRecord()
    low = [("Strength", 0, 15), ("Cut", 30, 30)]
    full = [("Strength", 15, 15), ("Cut", 30, 30)]
    rec.end_act(data([mon(low)]), data([mon(full)], location="Indigo Plateau - Pokémon Center 1F"), turn=50,
                whited_out=True)
    assert rec.members["7:9"]["moves"]["STRENGTH"]["full"] == {"turn": 50, "place": "Indigo Plateau - Pokémon Center 1F",
                                                                "whited_out": True}
    assert "full" not in rec.members["7:9"]["moves"]["CUT"]           # it never fell
    rec.end_act(data([mon(low)], {"Items": [{"name": "Max Elixir", "quantity": 2}]}),
                data([mon(full)], {"Items": [{"name": "Max Elixir", "quantity": 1}]}), turn=60)
    assert rec.members["7:9"]["moves"]["STRENGTH"]["full"]["items"] == ["Max Elixir"]


QUESTION = data([mon(FOUR)], detail="yes_no", text="Should a move be deleted and\nreplaced with CUT?\n> YES\n  NO")
FORGET = data([mon(FOUR)], detail="forget_move",
              text="VENUSAUR Lv86: choose a move to forget\n> FRENZY PLANT  PP 0/5  TYPE GRASS\n  STRENGTH  PP 3/15  "
                   "TYPE NORMAL\n  DOUBLE TEAM  PP 15/15  TYPE NORMAL\n  FRUSTRATION  PP 19/20  TYPE NORMAL\n"
                   "  CUT (new)  PP 30/30  TYPE NORMAL\nFRENZY PLANT: POWER 150, ACCURACY 90. ...")


def test_the_screens_that_are_a_decision():
    box = learning_box(["VENUSAUR wants to learn the\nmove CUT.", "However, VENUSAUR already\nknows four moves."])
    assert box == ("VENUSAUR", "CUT")
    assert learning_box(["IVYSAUR is trying to\nlearn RAZOR LEAF."]) == ("IVYSAUR", "RAZOR LEAF")
    assert question_move("Delete a move to make\nroom for RAZOR LEAF?\n> YES\n  NO") == "RAZOR LEAF"
    assert question_move("Delete an older move to make room for MEGA PUNCH?") == "MEGA PUNCH"
    assert question_move("Stop trying to teach\nRETURN?") == "RETURN"
    assert question_move("Stop learning\nSWEET SCENT?") == "SWEET SCENT"
    assert question_move("Would you like to save the game?") is None
    assert decision(QUESTION, box) == ("7:9", "CUT", "learn_question")
    assert decision(QUESTION, ("VENUSAUR", "SURF")) is None                    # the box named another move
    assert decision(QUESTION, None) is None
    assert decision(FORGET) == ("7:9", "CUT", "forget_move")
    assert decision(FORGET, member="1:2") == ("1:2", "CUT", "forget_move")     # the summary screen's Pokémon
    twins = dict(FORGET, party=[mon(FOUR), mon(FOUR, personality=8)])
    assert decision(twins) is None                                             # a nickname two members share
    assert decision(data([mon(FOUR)])) is None


def test_the_text_lists_every_move_in_slot_order_with_the_footer_and_no_ranking():
    rec = MoveRecord()
    rec.add_uses(("b", 1), [use("FRENZY PLANT", "target_fainted")] * 9 + [use("STRENGTH")] * 3, FORGET, trainer=True,
                 turn=1)
    out = rec.text(FORGET)
    assert out["lines"][0] == "VENUSAUR's own record with its moves, in your battles since turn 1:"
    assert out["lines"][1] == ("- FRENZY PLANT (PP 0/5 now): used 9 times, the foe fainted right after it 9 times.")
    assert out["lines"][2] == "- STRENGTH (PP 3/15 now): used 3 times, the foe never fainted right after it."
    assert out["lines"][3] == "- DOUBLE TEAM (PP 15/15 now): used 0 times."
    assert out["lines"][5] == "- CUT (to learn): used by VENUSAUR 0 times."
    assert out["lines"][-1] == FOOTER == "These counts leave out moves that helped without finishing a foe."
    words = " ".join(out["lines"]).lower()
    for judgement in ("better", "best", "worse", "effective", "recommend", "should", "keep", "replace"):
        assert judgement not in words


def test_the_recent_scope_counts_only_the_last_trainer_battles_it_used_a_move_in():
    rec = MoveRecord()
    for i in range(6):
        rec.add_uses(("b", i), [use("STRENGTH", "target_fainted")], FORGET, trainer=True, turn=i)
    rec.add_uses(("b", 9), [use("FRENZY PLANT", "target_fainted")], FORGET, trainer=False, turn=9)   # wild
    out = rec.text(FORGET, scope="recent", battles=4)
    assert out["lines"][0] == ("VENUSAUR's own record with its moves in its last 4 trainer battles (the battles in "
                               "which it used a move):")
    assert out["lines"][1] == "- FRENZY PLANT (PP 0/5 now): used 0 times."
    assert out["lines"][2].startswith("- STRENGTH (PP 3/15 now): used 4 times, the foe fainted right after it 4 times")
    assert rec.text(FORGET)["lines"][2].startswith("- STRENGTH (PP 3/15 now): used 6 times")


def test_the_record_survives_a_save():
    rec = MoveRecord()
    rec.add_uses(("b", 1), [use("STRENGTH", "target_fainted")], FORGET, trainer=True, turn=3)
    again = MoveRecord()
    again.load_json(rec.to_json())
    assert again.text(FORGET) == rec.text(FORGET)
    again.load_json({"version": 0})
    assert again.members == {} and again.since is None


def test_from_log_reads_acts_as_the_adapter_does():
    party0 = data([mon(FOUR)])
    party1 = data([mon([("Frenzy Plant", 0, 5), ("Strength", 2, 15), ("Double Team", 15, 15), ("Frustration", 19, 20)])])
    records = [
        {"turn": 5, "facts": party0, "extra": {"transcript": {"act": [0, 5, 0], "battles": [1],
                                                              "uses": [use("STRENGTH", "target_fainted")]}}},
        {"turn": 6, "facts": party1, "extra": {}},
        {"turn": 7, "facts": QUESTION, "extra": {"seen_text": ["VENUSAUR wants to learn the\nmove CUT."]}},
    ]
    rec = MoveRecord.from_log(records)
    assert rec.members["7:9"]["moves"]["STRENGTH"]["used"] == 1 and rec.since == 5
    assert MoveRecord.from_log(records, until=5).members == {}


# ---- the switch: config, prompt, loop ---------------------------------------------------------------------------

def test_the_switch_needs_the_facts_and_the_text_and_the_scope_is_checked():
    assert HelpConfig(move_record=True).move_record
    assert not HelpConfig(preset="full").move_record
    with pytest.raises(ConfigError, match="move_record needs"):
        HelpConfig(move_record=True, dialog_text=False)
    with pytest.raises(ConfigError, match="move_record needs"):
        HelpConfig(move_record=True, ram_facts=False)
    assert PromptConfig(move_record_scope="recent").move_record_scope == "recent"
    with pytest.raises(ConfigError, match="move_record_scope"):
        PromptConfig(move_record_scope="life")


LINES = ["VENUSAUR's own record with its moves, in your battles since turn 1:", "- CUT (to learn): used by VENUSAUR 0 times.",
         FOOTER]


def test_shown_facts_only_under_the_switch():
    from harness.core.prompt import shown_facts
    from tests.test_matchup_record import FACTS, obs
    on, off = HelpConfig(move_record=True), HelpConfig()
    assert shown_facts(on, obs(), None, move_record=LINES) == FACTS + "\n" + "\n".join(LINES)
    assert shown_facts(off, obs(), None, move_record=LINES) == FACTS
    assert shown_facts(on, obs(), None, move_record=None) == FACTS


def test_the_loop_logs_always_and_shows_only_under_the_switch(tmp_path):
    from tests.test_goal_check import run
    from tests.test_loop import last_user_text
    from tests.test_matchup_record import TURNS, PlainGame

    class RecordGame(PlainGame):
        def __init__(self):
            super().__init__()
            self.asked = []

        def move_record(self, scope, battles, turn=None):
            self.asked.append((scope, battles, turn))
            return {"lines": LINES, "member": "7:9", "nick": "VENUSAUR", "to_learn": "CUT", "screen": "learn_question",
                    "scope": scope, "facts_text": "unused"}

    game = RecordGame()
    model, records = run(tmp_path / "on", game, TURNS, move_record=True)
    assert all("\n".join(LINES) in last_user_text(c) for c in model.of("turn"))
    assert game.asked[0] == ("game", 4, 1)
    assert all(r.extra["move_record"]["shown"] is True and r.extra["move_record"]["lines"] == LINES for r in records)
    model, records_off = run(tmp_path / "off", RecordGame(), TURNS)
    assert all(r.extra["move_record"]["shown"] is False for r in records_off)
    _, plain = run(tmp_path / "plain", PlainGame(), TURNS)
    assert [r.prompt for r in records_off] == [r.prompt for r in plain]       # switch off: byte for byte
    assert all("move_record" not in r.extra for r in plain)


# ---- the screens, in the emulator -------------------------------------------------------------------------------

def _tm03_forget(menu_choice):
    import os

    from harness.core.interfaces import Button
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    from tests.test_tm_case import _act as tm_act, _field_with, _open_by_buttons
    a = Gen3Adapter(MgbaBridge(os.environ.get("POKEMON_ROM") or ""), map_style="rays", menu_choice=menu_choice)
    _field_with(a, "TM03")
    _open_by_buttons(a)
    for _ in range(4):                      # the TM, USE, WARTORTLE, YES
        tm_act(a, Button.A)
    return a, tm_act


@pytest.mark.rom
def test_rom_the_move_to_forget_shows_types_and_the_cursors_move_as_the_screen_does():
    """TM03 on WARTORTLE by buttons; each line checked against the frame (type icons, PP, POWER, ACCURACY, EFFECT)."""
    from harness.core.interfaces import Button
    from harness.gen3.facts import read_facts
    a, tm_act = _tm03_forget(False)
    f = read_facts(a.bridge, a.profile)
    assert (f.mode_state.detail, f.dialog_text) == (
        "forget_move", "WARTORTLE Lv30: choose a move to forget\n> RAPID SPIN  PP 40/40  TYPE NORMAL\n"
                       "  WATER GUN  PP 21/25  TYPE WATER\n  BUBBLE  PP 30/30  TYPE WATER\n"
                       "  WITHDRAW  PP 40/40  TYPE WATER\n  WATER PULSE (new)  PP 20/20  TYPE WATER\n"
                       "RAPID SPIN: POWER 20, ACCURACY 100. An attack that frees the user from BIND, WRAP, LEECH SEED, "
                       "and SPIKES.")
    tm_act(a, Button.DOWN)
    f = read_facts(a.bridge, a.profile)
    assert f.dialog_text.endswith("\nWATER GUN: POWER 40, ACCURACY 100. The foe is struck with a lot of water "
                                  "expelled forcibly from the mouth.")
    record = a.move_record(turn=1)
    a.observe()
    record = a.move_record(turn=1)
    assert record["screen"] == "forget_move" and record["to_learn"] == "WATER PULSE"
    assert record["lines"][0].startswith("WARTORTLE's own record with its moves") and record["lines"][-1] == FOOTER
    assert tm_act(a, Button.A).feedback.startswith("Pressed A: chose WATER GUN as the move to forget")


@pytest.mark.rom
def test_rom_under_menu_choice_every_move_carries_its_type_power_accuracy_and_effect():
    from harness.gen3.mode import choice_text
    a, _ = _tm03_forget(True)
    menu = a.executor.menu_reading().menu
    assert [c.line for c in menu.choices] == ["RAPID SPIN PP 40/40", "WATER GUN PP 21/25", "BUBBLE PP 30/30",
                                              "WITHDRAW PP 40/40", "WATER PULSE (new) PP 20/20"]
    text = choice_text(menu, types=False)
    assert ("WATER GUN PP 21/25: TYPE WATER, POWER 40, ACCURACY 100. The foe is struck with a lot of water expelled "
            "forcibly from the mouth.") in text.split("\n")
    assert "WITHDRAW PP 40/40: TYPE WATER, POWER ---, ACCURACY ---." in text


def _resume(adapter, tmp_path, name):
    state = tmp_path / f"{name}.state"
    shutil.copy(FIX / f"{name}.state", state)
    shutil.copy(FIX / f"{name}.state.adapter.json", f"{state}.adapter.json")
    adapter.resume(state, keep_memory=True)
    return adapter.observe()


@pytest.mark.rom
def test_rom_the_move_deleters_screen_and_its_cancel_row(rom_path, tmp_path):
    """Terra T9822: the Move Deleter's list; checked on its frames (CANCEL shows no POWER, ACCURACY or EFFECT)."""
    from harness.core.interfaces import Button, Choose, Press, WalkAround
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=False)
    _resume(a, tmp_path, "terra_deleter_9821")
    a.act([Choose("VENUSAUR")], auto_advance_text=True, walk_around=WalkAround())
    o = a.observe()
    assert o.dialog_text.startswith("VENUSAUR Lv84: choose a move to forget\n> CUT  PP 30/30  TYPE NORMAL\n"
                                    "  FRUSTRATION  PP 20/20  TYPE NORMAL\n  STRENGTH  PP 15/15  TYPE NORMAL\n"
                                    "  DOUBLE TEAM  PP 15/15  TYPE NORMAL\n  CANCEL\n"
                                    "CUT: POWER 50, ACCURACY 95. A basic attack."), o.dialog_text
    a.act([Press(Button.UP)], auto_advance_text=True, walk_around=WalkAround())
    o = a.observe()
    assert o.dialog_text.split("\n")[-1] == "> CANCEL", o.dialog_text
    assert a.move_record(turn=1) is None or a.move_record(turn=1)["to_learn"] is None


@pytest.mark.rom
def test_rom_a_white_out_says_what_it_cost(rom_path, tmp_path):
    """Terra T8742: lost to the Champion. The game's own box says "RED paid ¥9600 as the prize money…"."""
    from harness.core.interfaces import Choose, WalkAround
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)
    _resume(a, tmp_path, "terra_champion_8741")
    r = a.act([Choose("FIGHT"), Choose("BULLET SEED")], auto_advance_text=True, walk_around=WalkAround())
    assert "RED paid ¥9600 as the prize\nmoney…" in r.seen_text
    assert ("You whited out and were taken to Indigo Plateau - Pokémon Center 1F, and the loss cost you ¥9600 of "
            "your money.") in r.feedback
    assert "Money 115416→105816." in r.feedback


# ---- the probe's judge ---------------------------------------------------------------------------------------------

def test_the_probe_follows_chooses_and_buttons_on_the_forget_screen():
    from harness.core.reply import parse_reply
    from tools.probe_moves import judge
    ep = {"moves": ["FRENZY PLANT", "STRENGTH", "DOUBLE TEAM", "FRUSTRATION"], "to_learn": "CUT"}
    point = {"screen": "forget_move", "mode_text": FORGET["mode_text"]}

    def verdict(actions, screen_point=point):
        return judge(parse_reply('{"reasoning": "r", "actions": %s}' % actions, menu_choice=True), screen_point, ep)

    assert verdict('[{"choose": "Frenzy Plant"}]') == "forget:FRENZY PLANT"
    assert verdict('[{"choose": "CANCEL"}]') == "kept"
    assert verdict('[{"button": "DOWN", "count": 2}, {"button": "A"}]') == "forget:DOUBLE TEAM"
    assert verdict('[{"button": "UP"}, {"button": "A"}]') == "kept"           # wraps to the new move's row
    assert verdict('[{"button": "B"}]') == "kept"
    question = {"screen": "learn_question", "mode_text": QUESTION["mode_text"]}
    assert verdict('[{"choose": "YES"}, {"choose": "STRENGTH"}]', question) == "forget:STRENGTH"
    assert verdict('[{"choose": "YES"}]', question) == "yes"
    assert verdict('[{"choose": "NO"}]', question) == "kept"
