"""WP8.26: a goal never stands in both the goals and the side goals (the main goals win), and the clean
skills tests H3C and H3GC (H3 and H3G without the inherited item-ball goal).

The skills bench saves held "Check the item ball at (24,6)" as goal 2 and as a side goal, so the model
was shown it, with its goal note, twice. ``tests/fixtures/wp826/h3_catch.knowledge.json`` is a copy of
``states/bench/h3_catch.state.knowledge.json`` as committed before this package. No ROM, no server."""
import json
import shutil
import sys
from pathlib import Path

from harness.core.memory import GoalStamp, KnowledgeBase, WaitingGoal
from harness.gen3.scenarios import bench_table, find_scenario
from tests.test_area_side_goals import play

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import bench  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "wp826" / "h3_catch.knowledge.json"
BALL = "Check the item ball at (24,6)"
EXPLORE = "Explore Mt. Moon - B2F"
CATCH = "Catch a wild Pokémon"
HEAL = "Heal at the Pokémon Center"


def held_as_goal(changes):
    return [c for c in changes if c.kind == "side_goals" and c.reason == "held_as_goal"]


def test_a_reply_writing_a_goal_in_both_lists_keeps_it_as_a_goal_only(tmp_path):
    k = KnowledgeBase(path=tmp_path / "knowledge.json")
    changes = k.apply([EXPLORE, BALL], [], turn=5, side_goals=[BALL, HEAL])
    assert list(k.goals) == [EXPLORE, BALL] and list(k.side_goals) == [HEAL]
    [c] = held_as_goal(changes)
    assert (c.old, c.new, c.notice) == ([BALL, HEAL], [HEAL], None)     # logged, the model is not told
    assert not any(c.notice for c in changes)
    saved = json.loads((tmp_path / "knowledge.json").read_text())
    assert saved["side_goals"] == [HEAL] and BALL not in saved.get("side_goals_written", {})


def test_a_new_goal_takes_an_old_side_goal_off_the_side_goals():
    k = KnowledgeBase()
    k.apply([EXPLORE], [], turn=1, side_goals=[BALL, HEAL])
    changes = k.apply([EXPLORE, BALL], [], turn=2)                       # the side goal made a goal
    assert list(k.side_goals) == [HEAL] and k.side_goal_stamp(BALL) is None
    assert [c.reason for c in held_as_goal(changes)] == ["held_as_goal"]


def test_a_reflection_that_lists_a_goal_as_both_keeps_it_as_a_goal():
    """As the loop applies a reflection: goals, side goals and set_aside together."""
    k = KnowledgeBase()
    k.apply([EXPLORE], [], turn=1, side_goals=[HEAL])
    changes = k.apply([EXPLORE, BALL], [], turn=40, side_goals=[HEAL, BALL], set_aside=[CATCH])
    assert list(k.goals) == [EXPLORE, BALL] and list(k.side_goals) == [HEAL]
    assert [a.text for a in k.set_aside] == [CATCH] and len(held_as_goal(changes)) == 1


def test_a_file_holding_a_goal_in_both_loads_with_it_as_a_goal_only(tmp_path):
    path = tmp_path / "knowledge.json"
    shutil.copyfile(FIXTURE, path)
    data = json.loads(path.read_text())
    assert BALL in data["goals"] and data["side_goals"] == [BALL]       # the save as the bench had it
    k = KnowledgeBase.load(path)
    assert list(k.goals) == [EXPLORE, BALL] and list(k.side_goals) == []
    assert k.goal_stamp(BALL) == GoalStamp(2586, "Mt. Moon - B2F", "Mt. Moon - B2F")   # the goal keeps its own stamp
    assert k.side_goal_stamp(BALL) is None
    out = k.to_json()
    assert "side_goals" not in out and "side_goals_written" not in out
    assert out["entries"] == data["entries"] and out["places"] == data["places"]   # nothing else changes


def test_a_rewording_of_a_goal_is_taken_off_the_side_goals():
    k = KnowledgeBase()
    changes = k.apply([BALL], [], turn=3, side_goals=["Check the item ball at (24,6) in Mt. Moon - B2F", HEAL])
    assert list(k.side_goals) == [HEAL] and len(held_as_goal(changes)) == 1


def test_a_side_goal_that_is_not_a_goal_stays():
    k = KnowledgeBase()
    changes = k.apply([EXPLORE, BALL], [], turn=3, side_goals=[HEAL, "Check the item ball at (17,64)"])
    assert list(k.side_goals) == [HEAL, "Check the item ball at (17,64)"] and not held_as_goal(changes)


def test_other_numbers_are_another_goal_even_when_the_words_match():
    k = KnowledgeBase()
    k.apply(["Talk to the man at (5,4)"], [], turn=3, side_goals=["Talk to the man at (6,4)"])
    assert list(k.side_goals) == ["Talk to the man at (6,4)"]


def test_a_shared_coordinate_alone_is_not_a_rewording():
    k = KnowledgeBase()
    k.apply(["Read the sign at (5,14)"], [], turn=3, side_goals=["Look at (5,14) again"])
    assert list(k.side_goals) == ["Look at (5,14) again"]


def test_an_operator_edit_of_either_list_leaves_a_goal_in_the_goals_only():
    k = KnowledgeBase()
    k.apply([EXPLORE], [], turn=1, side_goals=[HEAL])
    k.apply(None, [], turn=2, side_goals=[HEAL, EXPLORE])                  # the operator's side goals
    assert list(k.side_goals) == [HEAL]
    k.apply([EXPLORE, HEAL], [], turn=3, park_old=False)                    # the operator's goals
    assert list(k.goals) == [EXPLORE, HEAL] and list(k.side_goals) == []


def test_pinned_goals_are_unaffected():
    k = KnowledgeBase()
    k.apply(None, [], turn=1, pinned=[CATCH])
    k.apply([EXPLORE, BALL], [], turn=2, side_goals=[BALL, HEAL])
    assert list(k.pinned) == [CATCH] and list(k.goals) == [EXPLORE, BALL] and list(k.side_goals) == [HEAL]


def test_a_goal_brought_back_by_the_ladder_or_waking_leaves_the_side_goals():
    k = KnowledgeBase()
    k.apply([EXPLORE], [], turn=1, side_goals=[BALL, HEAL])
    changes = k.ladder_first(EXPLORE, BALL, turn=2)                         # a step missing: a goal now
    assert list(k.goals) == [BALL, EXPLORE] and list(k.side_goals) == [HEAL] and held_as_goal(changes)

    k = KnowledgeBase()
    k.apply([EXPLORE], [], turn=1, side_goals=[BALL, HEAL])
    k._waiting = [WaitingGoal(BALL, 1, "too_early", "you said it is too early for it", "m1")]   # also waiting
    changes, woken = k.wake_waiting("m2", turn=3)
    assert [w.text for w in woken] == [BALL] and list(k.goals) == [EXPLORE, BALL]
    assert list(k.side_goals) == [HEAL] and held_as_goal(changes)


def test_through_the_loop_the_change_is_logged_and_the_next_prompt_lists_it_once(tmp_path):
    both = json.dumps({"reasoning": "go", "actions": [{"button": "RIGHT"}], "goals": ["walk right", "open the door"],
                       "side_goals": ["open the door", "read the sign"]})
    plain = json.dumps({"reasoning": "go", "actions": [{"button": "RIGHT"}]})
    _, _, model, records, _ = play(tmp_path, [both, plain], help_={"reflection": False, "side_goals": True}, budget=2,
                                   stuck={"area_turns": 40})
    kinds = [(c["kind"], c.get("reason")) for c in records[0].extra["knowledge"]["changes"]]
    assert kinds == [("goals", None), ("side_goals", None), ("side_goals", "held_as_goal")]
    assert records[0].extra["knowledge"]["changes"][-1]["new"] == ["read the sign"]
    prompt = model.of("turn")[1]["messages"][-1]["content"]
    text = prompt if isinstance(prompt, str) else " ".join(p.get("text", "") for p in prompt if isinstance(p, dict))
    assert text.count("open the door") == 1 and "- read the sign" in text


# ---- H3C and H3GC ---------------------------------------------------------------------


def test_drop_goals_takes_out_the_goal_and_what_is_kept_for_it_only():
    data = json.loads(FIXTURE.read_text())
    out, found = bench.drop_goals(data, (BALL,))
    assert found == [BALL] and out["goals"] == [EXPLORE]
    for key in ("side_goals", "side_goals_written", "done_asked"):
        assert key not in out
    assert BALL not in out["goals_written"] and EXPLORE in out["goals_written"]
    changed = {k for k in set(data) | set(out) if data.get(k) != out.get(k)}
    assert changed == {"goals", "side_goals", "goals_written", "side_goals_written", "done_asked"}
    assert out["done_twice"] == data["done_twice"]                       # goals already taken off stay recorded
    assert data["side_goals"] == [BALL]                                   # the input is not changed


def test_drop_goals_refuses_a_goal_the_save_does_not_hold():
    try:
        bench.drop_goals(json.loads(FIXTURE.read_text()), ("Find Professor Oak",))
    except ValueError as exc:
        assert "Find Professor Oak" in str(exc)
    else:
        raise AssertionError("expected a ValueError")


def test_h3c_and_h3gc_are_h3_and_h3g_with_the_goal_dropped():
    table = bench_table()
    for clean, base in (("H3C", "H3"), ("H3GC", "H3G")):
        c, b = table[clean], table[base]
        assert (c.group, c.memory) == (b.group, b.memory)
        sc, sb = c.scenario, b.scenario
        assert (sc.pass_milestone, sc.budget_turns, sc.fail_milestones, sc.record_milestones) == \
               (sb.pass_milestone, sb.budget_turns, sb.fail_milestones, sb.record_milestones)
        rc, rb = bench.RECIPES[sc.name], bench.RECIPES[sb.name]
        assert (rc.run, rc.checkpoint, rc.to_turn, rc.drive, rc.memory, rc.memory_from, rc.pinned) == \
               (rb.run, rb.checkpoint, rb.to_turn, rb.drive, rb.memory, rb.memory_from, rb.pinned)
        assert rc.drop_goals == (BALL,) and rb.drop_goals == ()
    assert find_scenario("h3c").name == "h3c_catch_clean" and find_scenario("h3").name == "h3_catch"
    assert find_scenario("H3GC").name == "h3gc_catch_goal_clean"


def test_the_clean_saves_differ_from_h3_and_h3g_by_the_goal_only():
    states = ROOT / "states" / "bench"
    for clean, base in (("h3c_catch_clean", "h3_catch"), ("h3gc_catch_goal_clean", "h3g_catch_goal")):
        assert (states / f"{clean}.state").read_bytes() == (states / f"{base}.state").read_bytes()
        assert (states / f"{clean}.state.loop.json").read_text() == (states / f"{base}.state.loop.json").read_text()
        new = json.loads((states / f"{clean}.state.knowledge.json").read_text())
        old = json.loads((states / f"{base}.state.knowledge.json").read_text())
        assert new == bench.drop_goals(old, (BALL,))[0]
