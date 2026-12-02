"""WP7.34 F1 and F2: a goal is never both held (a goal or side goal) and set aside, a goal taken off
by "done" is gone from the set-aside list too, and the "also_listed" refusal names the list the goal
was in. The sequences are those of the Dec 2, 2026 12B bench trials (e4_starter, runs 000815 and
015010). No ROM, no server."""
import json

from harness.core.memory import KnowledgeBase, SetAside

FIND = "Find Professor Oak"
DOOR15 = "Check the door at (15,7) in Pallet Town"
SIGN13 = "Read the sign at (13,7) in Pallet Town"
DOOR16 = "Check the door at (16,13) in Pallet Town"
BOUNDS = "Explore the boundaries of Pallet Town (North, South, East)"


def aside(kb):
    return [a.text for a in kb.set_aside]


def test_a_reflection_cannot_set_aside_a_side_goal_it_keeps():
    """Run 000815 turn 88: the reflection sent seven side goals (refused: the limit is 5, so the side
    goals stayed) and "set_aside": [BOUNDS], which is one of them. Turns 89 to 116 showed it in both."""
    k = KnowledgeBase()
    k.apply([FIND], [], turn=10, side_goals=[DOOR15, SIGN13, BOUNDS, DOOR16])
    k.apply([FIND], [], turn=88, side_goals=None, set_aside=[BOUNDS], done=[DOOR16])
    assert list(k.side_goals) == [DOOR15, SIGN13, BOUNDS]
    assert aside(k) == []


def test_done_takes_a_goal_off_the_set_aside_list_as_well(tmp_path):
    """Run 000815 turn 93: the second "done" took BOUNDS off the side goals; the copy set aside stayed."""
    k = KnowledgeBase(path=tmp_path / "knowledge.json")
    k.apply([FIND], [], turn=10, side_goals=[DOOR15, SIGN13, BOUNDS])
    k._set_aside = [SetAside(BOUNDS, 88)]      # as the trial held it: in both lists
    k.apply([FIND], [], turn=92, side_goals=[DOOR15, SIGN13, BOUNDS], done=[BOUNDS])
    changes = k.apply([FIND, DOOR15, SIGN13, BOUNDS], [], turn=93, side_goals=[DOOR15, SIGN13, BOUNDS], done=[BOUNDS])
    assert BOUNDS not in k.side_goals and BOUNDS not in k.goals
    assert aside(k) == []
    assert any(c.reason == "done" for c in changes)


def test_finish_takes_the_set_aside_copy_too():
    k = KnowledgeBase()
    k.apply([FIND, BOUNDS], [], turn=1)
    k._set_aside = [SetAside(BOUNDS, 5), SetAside(DOOR16, 6)]
    changes = k.finish([BOUNDS], turn=7)
    assert list(k.goals) == [FIND] and aside(k) == [DOOR16]
    assert [(c.kind, c.reason) for c in changes] == [("goals", "done"), ("set_aside", "done")]


def test_a_reflection_listing_a_goal_and_setting_it_aside_keeps_it_held_only():
    """Run 015010 turn 101: BOUNDS was a goal (and a side goal); the reflection listed it in "goals",
    in "done" and in "set_aside". Turns 101 to 117 showed it as goal 4 and as set aside on turn 101."""
    k = KnowledgeBase()
    k.apply([FIND, DOOR15, SIGN13, BOUNDS], [], turn=60, side_goals=[DOOR16, BOUNDS])
    k.apply([FIND, DOOR15, SIGN13, BOUNDS], [], turn=101, side_goals=[DOOR16], set_aside=[BOUNDS], done=[BOUNDS])
    assert BOUNDS in k.goals and aside(k) == []


def test_a_goal_moved_to_the_side_goals_is_not_set_aside():
    k = KnowledgeBase()
    k.apply([FIND, BOUNDS], [], turn=1)
    k.apply([FIND], [], turn=2, side_goals=[BOUNDS])
    assert list(k.side_goals) == [BOUNDS] and aside(k) == []
    k.apply([FIND, BOUNDS], [], turn=3, side_goals=[])     # and back: left out of the side goals, not parked
    assert aside(k) == []


def test_loading_a_file_with_a_goal_in_both_lists_cleans_it(tmp_path):
    path = tmp_path / "knowledge.json"
    path.write_text(json.dumps({"v": 1, "goals": [FIND], "side_goals": [BOUNDS], "entries": [],
                                "set_aside": [{"text": BOUNDS, "turn": 88}, {"text": DOOR16, "turn": 90}]}))
    k = KnowledgeBase.load(path)
    assert aside(k) == [DOOR16] and list(k.side_goals) == [BOUNDS]


def test_also_listed_names_the_side_goals_when_the_goal_was_there():
    """Run 000815 turn 92: BOUNDS was a side goal, sent in "side_goals" and in "done"."""
    k = KnowledgeBase()
    k.apply([FIND], [], turn=10, side_goals=[DOOR15, BOUNDS])
    [c] = [c for c in k.apply([FIND], [], turn=92, side_goals=[DOOR15, BOUNDS], done=[BOUNDS]) if c.kind == "refused"]
    assert c.reason == "also_listed"
    assert 'in both your side goals and "done"' in c.notice
    k2 = KnowledgeBase()
    k2.apply([FIND], [], turn=10)
    [c2] = [c for c in k2.apply([FIND], [], turn=11, done=[FIND]) if c.kind == "refused"]
    assert 'in both your goals and "done"' in c2.notice
    changes = k.apply([FIND], [], turn=93, side_goals=[DOOR15, BOUNDS], done=[BOUNDS])
    [off] = [c for c in changes if c.reason == "done"]
    assert 'in both your side goals and "done" a second time' in off.notice
