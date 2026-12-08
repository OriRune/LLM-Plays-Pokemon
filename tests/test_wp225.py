"""The bench condition ``caught`` latches when the ball holds, not when the battle ends.

``BattleScript_SuccessBallThrow`` (pret ``data/battle_scripts_2.s``) increments
``GAME_STAT_POKEMON_CAPTURES`` as its first command, prints "Gotcha!", the Pokédex page, asks the
nickname question and only after it sets ``gBattleOutcome = B_OUTCOME_CAUGHT``. ``caught`` was judged
on that outcome at the battle's end, so a trial that threw the catching ball on its last budget turn
(``runs/bench/20261207-114545_*_r2_route25_catch_full``, turn 8461, "Gotcha!\\nPIDGEY was caught!",
end reason budget) ended at the nickname question and was scored as not caught. Now a rise of the
capture count on a battle reading latches it too, whichever comes first.

Fixtures (``tests/fixtures/wp225/``, plain states, no sidecars):

- ``pidgey_turn8458.state``: that trial at the start of turn 8458, the battle bag's POKé BALL submenu
  against a wild Pidgey Lv 11. Made by loading its ``turn_008450`` checkpoint and replaying the logged
  actions of turns 8451 to 8457 through ``act`` (each gave its logged feedback). From it, through
  ``adapter.start`` with no idle frames, the logged turns 8458 to 8461 play as logged: three balls
  that fail ("Oh, no! The POKéMON broke free!", then "Aww! It appeared to be caught!" twice) and the
  fourth that holds, stopping at the nickname question.
- ``pidgey_nickname.state``: the trial's own ``checkpoints/latest.state``, at that question.
"""
from __future__ import annotations

import dataclasses
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from harness.core.interfaces import Button, Choose, Press, WalkAround, WalkTo
from harness.gen3.milestones import GameNow, MilestoneTracker, Reading, game_now
from harness.gen3.mode import BATTLE_TYPE_OLD_MAN_TUTORIAL, BATTLE_TYPE_POKEDUDE
from harness.gen3.profiles import FIRERED_US_V10 as PROFILE

ROOT = Path(__file__).resolve().parent
FIX = ROOT / "fixtures" / "wp225"
BEFORE = FIX / "pidgey_turn8458.state"
QUESTION = FIX / "pidgey_nickname.state"
OLD_MAN = ROOT / "fixtures" / "results" / "viridian_before_old_man.state"


# --- no ROM ---------------------------------------------------------------------------------------------

def _now(battle=False, outcome="none", captures=4, demo=False) -> Reading:
    return Reading((), GameNow((3, 44), "MAP_ROUTE25", battle, outcome, ((100, 139),),
                               captures=captures, demonstration=demo))


def _tracker(start: Reading) -> MilestoneTracker:
    t = MilestoneTracker()
    t.watch(["caught", "battle_ended", "battle_caught"])
    t.reset(start)
    return t


def test_the_capture_count_rising_in_battle_is_caught_before_the_battle_ends():
    t = _tracker(_now())
    assert t.update(_now(battle=True)) == []
    assert t.update(_now(battle=True, captures=5)) == ["caught"]            # the nickname question
    assert t.update(_now(battle=True, captures=5)) == []
    assert t.update(_now(outcome="caught", captures=5)) == ["battle_ended", "battle_caught"]
    assert t.reached.count("caught") == 1


def test_a_ball_that_fails_changes_nothing():
    t = _tracker(_now())
    for _ in range(3):
        assert t.update(_now(battle=True)) == []
    assert t.update(_now(outcome="ran")) == ["battle_ended"]
    assert "caught" not in t.reached


def test_a_rise_seen_outside_a_battle_only_moves_the_reference():
    t = _tracker(_now())
    assert t.update(_now(captures=6)) == []
    assert t.update(_now(battle=True, captures=6)) == []
    assert t.update(_now(battle=True, captures=7)) == ["caught"]


def test_a_later_battle_counts_and_the_end_still_counts_without_a_count():
    t = _tracker(_now(captures=None))                                       # a reading with no count
    assert t.update(_now(battle=True, captures=None)) == []
    assert t.update(_now(outcome="won", captures=None)) == ["battle_ended"]
    assert t.update(_now(battle=True, captures=None)) == []
    assert t.update(_now(outcome="caught", captures=None)) == ["caught"]    # the second battle, at its end


def test_a_demonstration_is_never_caught_and_the_next_battle_is_judged_afresh():
    t = _tracker(_now())
    assert t.update(_now(battle=True, demo=True)) == []
    assert t.update(_now(battle=True, demo=False)) == []    # a battle reading of it without the flags
    # the old man caught it, not the player; battle_caught keeps its old meaning (the first battle's outcome)
    assert t.update(_now(outcome="caught")) == ["battle_ended", "battle_caught"]
    assert t.update(_now(battle=True)) == []
    assert t.update(_now(outcome="caught")) == ["caught"]


def test_a_start_inside_a_demonstration_is_not_caught_at_its_end():
    t = _tracker(_now(battle=True, demo=True))
    assert "caught" not in t.update(_now(outcome="caught"))


def test_game_now_takes_the_count_and_the_demonstration_flags():
    snap = NS(map_group=3, map_num=44, bag={}, last_battle_outcome="none", x=5, y=5)
    party = [NS(state="ok", hp=10, max_hp=20, status=0, species="PIDGEY", level=11)]
    for flags, demo in ((0x4, False), (BATTLE_TYPE_OLD_MAN_TUTORIAL | 0x4, True), (BATTLE_TYPE_POKEDUDE, True)):
        now = game_now(snap, PROFILE, party, NS(mode="battle", debug={"in_battle": True, "battle_type": flags}), 9)
        assert now.captures == 9 and now.demonstration is demo
    assert game_now(snap, PROFILE, party, NS(mode="overworld", debug={})).captures is None


# --- the real game --------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, state: Path):
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.scenarios import find_scenario
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.start(dataclasses.replace(find_scenario("S5"), state_path=state), 0)
    a.watch_milestones(["caught", "battle_ended", "battle_won", "battle_caught"])
    a.observe()
    return a


def _reading(bridge):
    from harness.gen3.facts import read_facts
    f = read_facts(bridge, PROFILE)
    assert not f.retry_advised
    return f.milestones_now


BALL = [Choose("BAG"), Choose("Poké Ball"), Choose("USE")]


@pytest.mark.rom
def test_rom_the_nickname_question_state_is_caught(bridge):
    bridge.load_state(BEFORE)
    base = _reading(bridge)                         # an earlier reading of the same battle
    assert base.now.in_battle and base.now.captures == 4
    bridge.load_state(QUESTION)
    question = _reading(bridge)
    assert question.now.in_battle and question.now.captures == 5 and question.now.outcome == "none"
    t = MilestoneTracker()
    t.watch(["caught", "battle_ended"])
    t.reset(base)
    assert t.update(question) == ["caught"]


@pytest.mark.rom
def test_rom_failed_balls_do_not_count_and_the_one_that_holds_counts_once(bridge):
    a = _adapter(bridge, BEFORE)
    for actions, said in (([Choose("USE")], "Oh, no!\nThe POKéMON broke free!"),
                          (BALL, "Aww!\nIt appeared to be caught!"), (BALL, "Aww!\nIt appeared to be caught!")):
        r = a.act(actions, auto_advance_text=True, walk_around=WalkAround(2.0, 4))
        assert said in r.seen_text and r.feedback.endswith("The wild Pidgey broke free.")
        assert a.milestones() == []
    r = a.act(BALL, auto_advance_text=True, walk_around=WalkAround(2.0, 4))      # turn 8461, the budget's last
    assert "Gotcha!\nPIDGEY was caught!" in r.seen_text and r.feedback.endswith("a question is waiting. Bag lost "
                                                                                "Poké Ball x1.")
    assert a.milestones() == ["caught"]
    assert a.executor.facts()[0].mode_state.detail == "battle_yes_no"
    r = a.act([Choose("NO")], auto_advance_text=True)                               # the nickname answered
    assert r.feedback == "Chose NO: the battle ended: the Pokémon was caught. Pidgey joined the party."
    assert a.executor.facts()[0].snapshot.last_battle_outcome == "caught"
    assert a.milestones() == ["caught", "battle_ended", "battle_won", "battle_caught"]   # caught not again


@pytest.mark.rom
def test_rom_a_catch_first_seen_at_the_question_still_counts_when_the_battle_ends(bridge):
    a = _adapter(bridge, QUESTION)                  # the start is the question: the count rose before it
    assert a.milestones() == []
    a.act([Choose("NO")], auto_advance_text=True)
    assert a.milestones() == ["battle_ended", "battle_won", "battle_caught", "caught"]


@pytest.mark.rom
def test_rom_the_old_mans_demonstration_is_not_caught(bridge):
    from harness.gen3.facts import read_facts
    a = _adapter(bridge, OLD_MAN)
    a.act([WalkTo(36, 10)], auto_advance_text=False)          # as test_results.test_old_mans_demonstration
    a.act([Press(Button.A, 7)], auto_advance_text=False)
    t = MilestoneTracker()
    t.watch(["caught", "battle_ended"])
    t.reset(_reading(bridge))
    count = t._base.captures
    bridge.set_keys([Button.A])
    bridge.step(12)
    bridge.set_keys([])
    demo_seen = ended = False
    for _ in range(6000):                           # every frame, so the battle's readings are all seen
        bridge.step(1)
        f = read_facts(bridge, PROFILE)
        now = getattr(f.milestones_now, "now", None)
        if now is None:                             # a lag frame: no reading
            continue
        demo_seen |= now.in_battle and now.demonstration
        t.update(f.milestones_now)
        if demo_seen and not now.in_battle:
            ended = now.outcome == "caught"
            break
    assert demo_seen and ended                      # the old man's battle ran and ended caught
    assert now.captures == count                    # the game counted no capture
    assert t.reached == ("battle_ended",)
