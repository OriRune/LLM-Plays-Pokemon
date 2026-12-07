"""WP8.30: pinned goals the model lists stay in its own list, and the model's own reasoning in the turn history.

The evidence is the user's live Qwen 4 35B game of Dec 6, 2026 (runs/20261206-190256_*): the user pinned "Catch a
new pokemon", "catch pokemon until you have a full party" and "Catch an oddish" (T8049 to 8050) and hinted "you need
to catch more pokemon!" (T8060). At T8060 the model sent those three first and its two Gym goals after them; the
three were left out of its list unsaid, so the list stayed Gym-first. It walked north to catch on T8061 and T8062,
and on T8063, the hint gone, reasoned "I'm on Route 6 and need to get to Vermilion City west part to find the Gym"
and walked back: the recent turns showed what it had done, never why. No ROM, no server."""
import dataclasses
import json

import pytest

from harness.core.config import Config, ConfigError, HelpConfig, PromptConfig, parse_config
from harness.core.interfaces import Button, Press
from harness.core.loop import ladder_candidates, pinned_copy
from harness.core.memory import GOAL, SIDE, History, HistoryEntry, KnowledgeBase
from harness.core.prompt import THOUGHT_LABEL, _history_lines
from tests.test_knowledge_loop import kb_reply, kb_run
from tests.test_loop import last_user_text
from tests.test_prompt import build, check_snapshot, entry, make_config, observation

PINNED = ["Catch a new pokemon", "catch pokemon until you have a full party", "Catch an oddish"]
GYM = ["Explore Vermilion City west part to find the Gym", "Battle Lt. Surge in Vermilion City Gym"]


def t8060_kb() -> KnowledgeBase:
    """The knowledge as it stood before T8060: the Gym goals of T8025 and the operator's three pinned goals."""
    k = KnowledgeBase()
    k.apply(GYM, [], turn=8025, place="Route 5")
    k.apply(None, [], turn=8050, pinned=PINNED)
    return k


# ---- 1. pinned goals the model lists ------------------------------------------------------


def test_the_t8060_reply_keeps_the_pinned_goals_first_in_the_models_own_list():
    k = t8060_kb()
    changes = k.apply([*PINNED, *GYM], [], turn=8060, place="Vermilion City (east part)")
    assert k.goals == (*PINNED, *GYM)                       # in the order the model gave: its priority
    assert k.pinned == tuple(PINNED)                        # the operator's list is unchanged and still shown
    assert [c.kind for c in changes] == ["goals"] and not any(c.notice for c in changes)
    assert k.goal_stamp("Catch an oddish").turn == 8060 and k.goal_stamp(GYM[0]).turn == 8025
    # a later reply that leaves them out sets aside only the model's own goals, never a pinned goal's copy
    k.apply(GYM, [], turn=8063)
    assert k.goals == tuple(GYM) and k.set_aside == () and k.pinned == tuple(PINNED)


def test_case_and_spaces_do_not_matter_and_the_models_words_are_kept():
    k = t8060_kb()
    k.apply(["  CATCH an   Oddish!", GYM[0]], [], turn=8060)
    assert k.goals == ("CATCH an Oddish!", GYM[0])


def test_done_takes_off_the_models_copy_only_and_says_the_pinned_goal_stays():
    k = t8060_kb()
    k.apply([*PINNED, *GYM], [], turn=8060)
    changes = k.apply([PINNED[0], PINNED[1], *GYM], [], turn=8070, done=["catch an oddish"])
    assert k.goals == (PINNED[0], PINNED[1], *GYM) and k.pinned == tuple(PINNED) and k.set_aside == ()
    # leaving it out of the list already took the copy off; "done" of it is no refusal
    assert not [c for c in changes if c.kind == "refused"]
    changes = k.apply(None, [], turn=8071, done=["Catch a new pokemon"])
    [change] = [c for c in changes if c.applied]
    assert change.kind == "goals" and change.reason == "done" and PINNED[0] not in k.goals
    assert "still under the goals set by the person running this game" in change.notice
    assert k.pinned == tuple(PINNED) and k.set_aside == ()
    # with no copy left, "done" of a pinned goal is refused as before
    [refused] = k.apply(None, [], turn=8072, done=["Catch a new pokemon"])
    assert (refused.kind, refused.reason) == ("refused", "pinned") and k.pinned == tuple(PINNED)


def test_a_side_goal_copy_is_kept_and_taken_off_by_done():
    k = t8060_kb()
    k.apply(GYM, [], turn=8060, side_goals=["Catch an oddish", "Read the sign"])
    assert k.side_goals == ("Catch an oddish", "Read the sign")
    changes = k.apply(None, [], turn=8061, done=["Catch an oddish"])
    assert k.side_goals == ("Read the sign",) and any(c.kind == "side_goals" and c.notice for c in changes)


def test_the_both_fields_rule_treats_a_copy_as_any_goal():
    k = t8060_kb()
    k.apply([*PINNED, *GYM], [], turn=8060)
    [c] = [c for c in k.apply([*PINNED, *GYM], [], turn=8061, done=["Catch an oddish"]) if c.kind == "refused"]
    assert c.reason == "also_listed" and "Catch an oddish" in k.goals        # kept the first time
    k.apply([*PINNED, *GYM], [], turn=8062, done=["Catch an oddish"])
    assert "Catch an oddish" not in k.goals and k.pinned == tuple(PINNED)     # the copy goes the second time


def test_no_doubles_rule_drops_a_copy():
    k = t8060_kb()
    k.apply([*PINNED, *GYM], [], turn=8060, side_goals=["Read the sign"], set_aside=["Old thing"])
    k.apply([*PINNED, *GYM], [], turn=8061, side_goals=["Read the sign"])
    assert k.goals == (*PINNED, *GYM) and [a.text for a in k.set_aside] == ["Old thing"]


def test_the_operator_pinning_a_goal_the_model_holds_leaves_it_in_the_models_list(tmp_path):
    k = KnowledgeBase(path=tmp_path / "k.json")
    k.apply(["Catch an oddish", GYM[0]], [], turn=1)
    changes = k.apply(None, [], turn=2, pinned=["Catch an oddish"])
    assert [c.kind for c in changes] == ["pinned"] and k.goals == ("Catch an oddish", GYM[0])
    again = KnowledgeBase.load(tmp_path / "k.json")
    assert again.goals == k.goals and again.pinned == k.pinned


def test_a_reflection_review_and_the_goal_menu_keep_a_copy_too():
    k = t8060_kb()
    _, ignored = k.apply_review([], 8060, progressed=False, add_goals=["Catch an oddish"])
    assert k.goals[-1] == "Catch an oddish" and not ignored
    assert all(g != "Catch an oddish" for _, _, g in k.review_targets(True))   # never reviewed
    assert [lb for kind, lb, _ in k.review_targets(False)] == ["1", "2"]
    k2 = t8060_kb()
    k2.menu_replace(GYM[0], "Catch an oddish", 8100)
    assert k2.goals == ("Catch an oddish", GYM[1]) and [a.text for a in k2.set_aside] == [GYM[0]]


def test_the_ladder_and_the_goal_menu_never_ask_about_a_copy():
    k = t8060_kb()
    k.apply([*PINNED, *GYM], [], turn=8060)
    assert pinned_copy(k, "catch an Oddish.") and not pinned_copy(k, GYM[0])
    config = Config(help=HelpConfig(preset="full"))
    assert ladder_candidates(config, k, 9000) == GYM
    assert ladder_candidates(config, k, 9000, any_age=True) == GYM


def test_the_t8060_reply_through_the_loop(tmp_path):
    from harness.core.loop import Operator
    from harness.core.operator import write_command

    def pin(trial, game):
        op = Operator(trial)
        write_command(op.dir, "pinned", "\n".join(PINNED))
        return op

    turns = [kb_reply(goals=GYM), kb_reply(goals=[*PINNED, *GYM]), kb_reply(), kb_reply()]
    _, _, model, trial = kb_run(tmp_path, turns, reflection=False, budget=4, operator=pin)
    k = KnowledgeBase.load(trial.knowledge_path)
    assert k.goals == (*PINNED, *GYM) and k.pinned == tuple(PINNED)
    third = last_user_text(model.of("turn")[2])
    mine = [l for l in third.split("## Your goals\n", 1)[1].split("\n\n", 1)[0].splitlines() if l[:1].isdecimal()]
    assert [line.split("  [")[0] for line in mine] == [f"{i}. {g}" for i, g in enumerate([*PINNED, *GYM], 1)]
    assert "## Goals set by the person running this game\n1. Catch a new pokemon" in third


# ---- 2. the model's own reasoning in the recent turns ---------------------------------------


def thought(turn, reasoning, **kw):
    return dataclasses.replace(entry(turn), reasoning=reasoning, **kw)


def lines_of(entries, n, tokens=60, switches=None, comments=False):
    switches = switches or HelpConfig(preset="baseline")
    return _history_lines(entries, switches, 80, comments=comments, reasoning_turns=n, reasoning_tokens=tokens)


def test_the_default_is_off_and_every_line_is_as_before():
    assert PromptConfig().reasoning_turns == 0 and PromptConfig().reasoning_tokens == 60
    with_ = [thought(t, f"why {t}") for t in (5, 6, 7)]
    without = [entry(t) for t in (5, 6, 7)]
    assert lines_of(with_, 0) == lines_of(without, 0) == _history_lines(without, HelpConfig(preset="baseline"), 80)


def test_only_the_newest_n_lines_carry_it_as_the_models_own_words():
    entries = [thought(t, f"I go north for reason {t}.") for t in (5, 6, 7, 8)]
    lines = lines_of(entries, 2)
    assert lines[:2] == lines_of(entries[:2], 0)
    assert lines[2].startswith('Turn 7: you thought "I go north for reason 7." and asked UP x3, A. Ran UP x2, stopped early')
    assert lines[3].startswith(f'Turn 8: {THOUGHT_LABEL} "I go north for reason 8." and asked ')
    # the rest of the line is unchanged, in its order
    assert lines[3].split(" and asked ", 1)[1] == lines_of([entry(8)], 0)[0].split("Turn 8: asked ", 1)[1]
    assert len([l for l in lines_of(entries, 10) if THOUGHT_LABEL in l]) == 4


def test_it_is_cut_visibly_and_flattened():
    long = "I need to walk north\nto catch " + "x" * 300
    (line,) = lines_of([thought(9, long)], 3, tokens=5)
    assert line.startswith('Turn 9: you thought "I need to walk north… (cut)" and asked ')
    (line,) = lines_of([thought(9, "Short.")], 3, tokens=5)
    assert 'you thought "Short." and asked' in line


def test_skipped_and_human_turns_and_empty_reasoning_carry_none_and_do_not_count():
    entries = [thought(5, "Old reason."), thought(6, "Kept reason."),
               HistoryEntry.skipped_turn(7, "not_json"),
               dataclasses.replace(thought(8, "x"), by_operator=True),
               thought(9, "   "), thought(10, "New reason.")]
    lines = lines_of(entries, 2)
    assert THOUGHT_LABEL not in lines[0]
    assert '"Kept reason."' in lines[1] and '"New reason."' in lines[-1]
    assert all(THOUGHT_LABEL not in l for l in lines[2:-1])


def test_without_action_feedback_the_line_reads_the_same_way():
    switches = HelpConfig(preset="baseline", action_feedback=False)
    (line,) = lines_of([thought(4, "Go up.")], 1, switches=switches)
    assert line == 'Turn 4: you thought "Go up." and asked UP x3, A'
    (line,) = lines_of([entry(4)], 0, switches=switches)
    assert line == "Turn 4: UP x3, A"


def test_with_comments_shown_the_comment_stays_last_and_is_not_repeated():
    switches = HelpConfig(preset="baseline", commentary=True)
    (line,) = lines_of([dataclasses.replace(thought(4, "Go up."), comment="Nice hall.")], 1, switches=switches,
                       comments=True)
    assert line.startswith('Turn 4: you thought "Go up." and asked') and line.endswith('Your comment: "Nice hall."')
    assert line.count("Nice hall") == 1


def test_episode_history_puts_it_on_the_newest_n_shown_lines(tmp_path):
    config = Config(help=HelpConfig(preset="baseline"),
                    prompt=PromptConfig(history_length=2, episode_history_length=5, reasoning_turns=3))
    h = History.from_config(config)
    for t in range(1, 6):
        h.add(dataclasses.replace(thought(t, f"battle thought {t}"), episode="battle 1"))
    p = build(config, tmp_path, history=h, observation=observation(episode="battle 1"))
    body = dict(p.sections)["history"].splitlines()[1:]
    assert [l.split(":")[0] for l in body] == [f"Turn {t}" for t in range(1, 6)]
    assert [THOUGHT_LABEL in l for l in body] == [False, False, True, True, True]


def test_config_validates_and_writes_the_keys(tmp_path):
    assert parse_config({"prompt": {"reasoning_turns": 3}}, base_dir=tmp_path).prompt.reasoning_turns == 3
    for bad in ({"reasoning_turns": -1}, {"reasoning_turns": True}, {"reasoning_tokens": 0}, {"reasoning_turns": "3"}):
        with pytest.raises(ConfigError):
            parse_config({"prompt": bad}, base_dir=tmp_path)
    from harness.core.config import load_config
    from pathlib import Path
    long = load_config(Path(__file__).resolve().parent.parent / "configs" / "long_strata_qwen4_moon_menu.toml")
    assert long.prompt.reasoning_turns == 3 and long.prompt.reasoning_tokens == 60


def test_snapshot_reasoning_turns_3(tmp_path):
    config = Config(help=HelpConfig(preset="baseline"), prompt=PromptConfig(reasoning_turns=3))
    h = History.from_config(config)
    h.add(dataclasses.replace(entry(8057, [Press(Button.DOWN)], [Button.DOWN], "map_changed",
                                    "Moved 1 step down, crossing into Route 6."), reasoning="Head south to the city."))
    h.add(dataclasses.replace(entry(8058, [Press(Button.UP, 2)], [Button.UP, Button.UP], None, "Moved 2 steps up."),
                              reasoning="I'm back in the city. I need to catch more Pokemon, so north to Route 6."))
    h.add(HistoryEntry.skipped_turn(8059, "not_json"))
    h.add(dataclasses.replace(entry(8060, [Press(Button.UP, 5)], [Button.UP] * 3, "blocked",
                                    "Moved 3 of 5 steps up, then could not move from (11,27) into (11,26)."),
                              reasoning="I need to go north to find wild Pokemon to catch. " + "Let me walk north. " * 20))
    h.add(dataclasses.replace(entry(8061, [Press(Button.RIGHT, 4)], [Button.RIGHT] * 4, None, "Moved 4 steps right."),
                              reasoning="Water blocks the way north; the grass to the east goes on."))
    check_snapshot("reasoning_turns_3", build(config, tmp_path, history=h).text)


def test_the_loop_shows_the_last_replies_reasoning(tmp_path):
    turns = [json.dumps({"reasoning": f"Reason number {n}.", "actions": [{"button": "RIGHT"}]}) for n in range(1, 6)]
    _, _, model, _ = kb_run(tmp_path / "on", turns, reflection=False, budget=5, prompt={"reasoning_turns": 2})
    fifth = last_user_text(model.of("turn")[4])
    assert '"Reason number 4." and asked RIGHT' in fifth and '"Reason number 3." and asked RIGHT' in fifth
    assert "Reason number 2." not in fifth and "Reason number 1." not in fifth
    _, _, off, _ = kb_run(tmp_path / "off", turns, reflection=False, budget=5)
    assert all(THOUGHT_LABEL not in last_user_text(c) for c in off.of("turn"))
