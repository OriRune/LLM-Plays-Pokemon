"""WP4.9: a response that gets stronger when notices are ignored.

The detector's rule is tested in ``test_stuck.py``; here the words (``escalation_text``, the
reflection built for the loop, the folded transcript) and the loop: a scripted model that walks in and
out of a door between two places, gets ordinary nudges, then the escalation and its reflection, answers
with ``done`` and loses the goal. Fake game and scripted models; no ROM, no emulator, no server.
"""
import dataclasses
import json

from harness.core.config import parse_config
from harness.core.interfaces import Button, Press, Scenario
from harness.core.loop import REFLECTION_SEED_OFFSET, call_seed, run_trial
from harness.core.memory import KnowledgeBase, TranscriptTurn, estimate_tokens
from harness.core.prompt import (
    AREA_GOALS_LINE,
    ESCALATION_KEPT_GOALS,
    ReflectionReason,
    _fold_runs,
    build_prompt,
    build_reflection_prompt,
    escalation_facts,
    escalation_text,
)
from harness.core.runlog import RunLog, read_trial
from harness.core.runner import replay_trial
from harness.core.stuck import Escalation
from tests.test_goal_upkeep import RoomsGame
from tests.test_knowledge_loop import RoutingModel, kb_reply
from tests.test_loop import last_user_text
from tests.test_prompt import ADAPTER_TEXT, make_config, make_history, observation

LAB, TOWN = "Pallet Town - Professor Oak's Lab", "Pallet Town"

DOOR = Escalation(number=1, notices=3, span=27, turns=30, same_turns=26, situations=2, places=(LAB, TOWN),
                  place_changes=25, actions=(("UP", 14), ("DOWN", 12)))


def goals_kb():
    k = KnowledgeBase()
    k.apply(["Talk to Professor Oak", "Find the exit of the lab"], [], turn=77, place=LAB)
    return k


def notice(prompt):
    return dict(prompt.sections).get("nudge")


def prompt_with(escalation, kb=None, *, turn=102, **switches):
    help_ = {"knowledge_base": True, "notes": False}
    help_.update(switches)
    config = make_config(**help_)
    return build_prompt(config, ADAPTER_TEXT, observation(), "", make_history(config, ()), None, knowledge=kb,
                        turn=turn, nudge="You have been in this exact situation 3 times recently.",
                        escalation=escalation, area_notice=True, untried="Not tried here: a door at (1,1).")


# ---- the words -----------------------------------------------------------------------


def test_the_escalated_notice_replaces_the_nudge_word_for_word():
    text = notice(prompt_with(DOOR, goals_kb(), exploration_map=True))
    assert text == (
        "## Notice\n"
        "You were given 3 notices in the last 27 turns and went on the same way. "
        "26 of your last 30 turns ended in one of the same 2 situations. "
        "You went back and forth between the same 2 places 25 times: Pallet Town - Professor Oak's Lab and Pallet Town. "
        "Actions you repeated most: UP (14 times), DOWN (12 times).\n"
        "Your goals:\n"
        "1. Talk to Professor Oak (written 25 turns ago)\n"
        "2. Find the exit of the lab (written 25 turns ago)\n"
        'Which of these goals is finished or wrong? Send it in "done". What have you not tried yet? '
        "Not tried here: a door at (1,1)."
    )
    assert "exact situation" not in text and AREA_GOALS_LINE not in text


def test_the_second_escalation_is_numbered_and_says_the_goals_were_kept():
    second = dataclasses.replace(DOOR, number=2)
    config = make_config(knowledge_base=True, notes=False)
    text = escalation_text(config, second, goals_kb(), turn=150, kept_goals=True)
    assert text.startswith("You were given 3 notices in the last 27 turns and went on the same way. "
                           "This is the 2nd time you are told this. 26 of your last 30 turns")
    assert f"DOWN (12 times). {ESCALATION_KEPT_GOALS}\nYour goals:\n1. Talk to Professor Oak" in text
    assert "1. Talk to Professor Oak (written 73 turns ago)\n2. Find the exit of the lab (written 73 turns ago)\n" in text
    # without goals there is nothing kept to speak of, and only the second question is asked
    bare = escalation_text(config, second, KnowledgeBase(), turn=150, kept_goals=True)
    assert ESCALATION_KEPT_GOALS not in bare and bare.endswith("DOWN (12 times). What have you not tried yet?")
    assert escalation_facts(dataclasses.replace(DOOR, number=3), True).split(". ")[1] == "This is the 3rd time you are told this"
    assert escalation_facts(dataclasses.replace(DOOR, number=11), True).split(". ")[1] == "This is the 11th time you are told this"


def test_place_names_only_under_ram_facts_and_no_goals_without_the_knowledge_base():
    text = notice(prompt_with(DOOR, goals_kb(), ram_facts=False))
    assert LAB not in text and "You went back and forth between the same 2 places 25 times." in text
    assert "1. Talk to Professor Oak (written 25 turns ago)" in text
    assert "Not tried here" not in text                       # exploration_map is off in baseline
    no_kb = notice(prompt_with(DOOR, goals_kb(), knowledge_base=False))
    assert "Your goals" not in no_kb and no_kb.endswith("DOWN (12 times). What have you not tried yet?")


def test_other_shapes_of_the_stretch():
    one = dataclasses.replace(DOOR, places=(TOWN,), place_changes=0, same_turns=9, situations=1, actions=())
    assert escalation_facts(one, True) == (
        "You were given 3 notices in the last 27 turns and went on the same way. "
        "9 of your last 30 turns ended in the same situation. All of them were in Pallet Town.")
    many = dataclasses.replace(DOOR, places=("A", "B", "C", "D"), place_changes=7, same_turns=0, situations=0)
    assert escalation_facts(many, True).endswith(
        "You were in 4 places and changed place 7 times. Actions you repeated most: UP (14 times), DOWN (12 times).")
    nothing = dataclasses.replace(DOOR, places=(), place_changes=0, same_turns=0, situations=0, actions=())
    assert escalation_facts(nothing, True) == "You were given 3 notices in the last 27 turns and went on the same way."


def test_nothing_is_shown_without_loop_detection():
    assert notice(prompt_with(DOOR, goals_kb(), loop_detection=False)) is None
    text = build_prompt(make_config(preset="pixels_only"), ADAPTER_TEXT, observation(), "",
                        make_history(make_config(preset="pixels_only"), ()), escalation=DOOR, turn=5).text
    assert "notices" not in text and LAB not in text


def test_the_notice_is_about_120_tokens_with_two_goals():
    text = notice(prompt_with(DOOR, goals_kb()))
    assert estimate_tokens(text) <= 135     # the facts about 85, each goal about 12


# ---- the reflection built for the loop ------------------------------------------------


def door_turns(first, last):
    """A transcript of a model walking in and out of a door: UP into the lab, DOWN out of it."""
    out = []
    for t in range(first, last + 1):
        b = Button.UP if t % 2 else Button.DOWN
        out.append(TranscriptTurn(t, (Press(b),), (b,), None, "Entered the lab." if t % 2 else "Left the lab."))
    return out


def test_runs_that_repeat_are_found():
    assert _fold_runs(["a", "b", "a", "b", "a", "c"]) == [(0, 5, 2), (5, 1, 0)]
    assert _fold_runs(["x", "a", "a", "a"]) == [(0, 1, 0), (1, 3, 1)]
    assert _fold_runs(["a", "a", "b"]) == [(0, 1, 0), (1, 1, 0), (2, 1, 0)]          # two alike is not a run
    assert _fold_runs(["a", "b", "c", "a", "b", "c"]) == [(0, 6, 3)]


def test_the_escalation_reflection_leads_with_the_facts_folds_the_turns_and_asks_in_order():
    config = make_config(knowledge_base=True, notes=False, reflection=True)
    turns = [TranscriptTurn(70, (Press(Button.A),), (Button.A,), None, "Nothing happened.")] + door_turns(71, 100)
    reason = ReflectionReason(interval=True, turns=40, area=0, escalation=DOOR, untried="Not tried here: a door.")
    prompt = build_reflection_prompt(config, ADAPTER_TEXT, observation(), goals_kb(), turns, reason, turn=102)
    sections = dict(prompt.sections)
    assert sections["reason"] == (
        "## Why the game is paused\n"
        "You were given 3 notices in the last 27 turns and went on the same way. "
        "26 of your last 30 turns ended in one of the same 2 situations. "
        "You went back and forth between the same 2 places 25 times: Pallet Town - Professor Oak's Lab and Pallet Town. "
        "Actions you repeated most: UP (14 times), DOWN (12 times).")      # no interval line, no untried (no exploration_map)
    assert sections["transcript"] == (
        "## Your last 31 turns, oldest first\n"
        "Turn 70: asked A. Ran all of it. Result: Nothing happened.\n"
        "Turns 71 to 100 (30 turns) went round these 2 turns again and again:\n"
        "  asked UP. Ran all of it. Result: Entered the lab.\n"
        "  asked DOWN. Ran all of it. Result: Left the lab.")
    assert "1. Talk to Professor Oak (written in Pallet Town - Professor Oak's Lab, turn 77: 25 turns ago)" in sections["goals"]
    assert sections["task"] == (
        "## What to do now\n"
        "Answer these in your reasoning, in this order, one short sentence each. "
        "1. Which of your goals were you following in these turns? "
        '2. Is it finished, or was it a mistake? Then send it in "done". '
        "3. What is one thing you have not tried? "
        '4. Write your new goals in "goals", with that thing among them.')
    assert "What did you learn" not in prompt.text


def test_the_folded_transcript_says_how_many_turns_are_not_shown():
    config = make_config(knowledge_base=True, notes=False, reflection=True)
    config = dataclasses.replace(config, prompt=dataclasses.replace(config.prompt, reflection_transcript_tokens=60))
    turns = [TranscriptTurn(t, (Press(Button.A),), (Button.A,), None, f"Read sign number {t}.") for t in range(1, 21)]
    prompt = build_reflection_prompt(config, ADAPTER_TEXT, observation(), KnowledgeBase(), turns,
                                     ReflectionReason(escalation=DOOR), turn=20)
    body = dict(prompt.sections)["transcript"]
    assert body.split("\n")[1].endswith("earlier turns not shown.)") and "Turn 20:" in body
    assert dict(prompt.sections)["task"].startswith("## What to do now\nAnswer these in your reasoning, in this order, "
                                                    "one short sentence each. 1. What were you trying to do in these turns?")


def test_without_loop_detection_the_reflection_is_the_ordinary_one():
    config = make_config(knowledge_base=True, notes=False, reflection=True, loop_detection=False)
    prompt = build_reflection_prompt(config, ADAPTER_TEXT, observation(), goals_kb(), door_turns(1, 4),
                                     ReflectionReason(escalation=DOOR, interval=True, turns=4), turn=5)
    assert "notices" not in prompt.text and "What did you learn" in prompt.text


# ---- the loop ---------------------------------------------------------------------------


GOAL = "Go through the door at (2,0)"
DONE_REFLECTION = json.dumps({"reasoning": "I followed the door goal. It is finished: I went through many times. "
                              "I have not tried going further right. New goal: walk right to the end.",
                              "done": [GOAL], "goals": ["Walk right to the end"]})


def door_script(turns):
    """Turn 1 sets the goal and walks right; then RIGHT and LEFT by turns: in and out of the room at x=2."""
    out = [kb_reply(goals=[GOAL])]
    for t in range(2, turns + 1):
        out.append(kb_reply(actions=[{"button": "RIGHT" if t % 2 == 0 else "LEFT"}]))
    return out


def door_run(tmp_path, turns, reflections, *, budget, help_=None, stuck=None, prompt=None):
    data = {
        "run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 100},
        "help": {"notes": False, "knowledge_base": True, "reflection": True, **(help_ or {})},
        "prompt": {"reflection_interval": 1000, **(prompt or {})},
        "stuck": stuck or {},
    }
    config = parse_config(data, base_dir=tmp_path)
    game = RoomsGame()
    model = RoutingModel(turns, reflections)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    scenario = Scenario("rooms", "go through the door", tmp_path / "none.state", None, budget)
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    return result, game, model, trial, scenario


def test_a_model_looping_through_a_door_is_escalated_reflects_and_finishes_its_goal(tmp_path):
    result, game, model, trial, scenario = door_run(tmp_path, door_script(40), [DONE_REFLECTION], budget=30)
    recs = read_trial(trial.turns_path.parent).records
    notices = [r.turn for r in recs if set(r.extra["stuck"]["events"]) & {"nudge", "area"}]
    [esc_turn] = [r.turn for r in recs if "escalation" in r.extra["stuck"]["events"]]
    assert notices[:3] == [6, 16, 26] and esc_turn == 26           # the third nudge in 30 turns
    turn_prompts = {i + 1: last_user_text(c) for i, c in enumerate(model.of("turn"))}
    # the ordinary nudges first
    assert "You have been in this exact situation 3 times recently." in turn_prompts[6]
    assert "You have been in this exact situation" in turn_prompts[16] and "notices" not in turn_prompts[16]
    # then the escalation, in place of the nudge
    esc_prompt = turn_prompts[26]
    assert "You have been in this exact situation" not in esc_prompt
    assert ("## Notice\n"
            "You were given 3 notices in the last 21 turns and went on the same way. "
            "25 of your last 26 turns ended in one of the same 2 situations. "
            "You went back and forth between the same 2 places 24 times: Corridor and Room. "
            "Actions you repeated most: RIGHT (13 times), LEFT (12 times).\n"
            "Your goals:\n1. Go through the door at (2,0) (written 25 turns ago)\n"
            'Which of these goals is finished or wrong? Send it in "done". What have you not tried yet?') in esc_prompt
    rec = recs[esc_turn - 1]
    assert rec.nudge.startswith("You were given 3 notices") and rec.extra["escalation"]["shown"] is True
    assert rec.extra["escalation"]["number"] == 1 and rec.extra["escalation"]["kept_goals"] is False
    # the reflection built for the loop, after the escalation turn, with its own seed
    [refl] = model.of("reflection")
    text = last_user_text(refl)
    assert "## Why the game is paused\nYou were given 3 notices" in text
    assert "went round these 2 turns again and again" in text and "1. Which of your goals were you following" in text
    assert refl["seed"] == call_seed(11, esc_turn, REFLECTION_SEED_OFFSET)
    info = rec.extra["reflection"]
    assert info["trigger"] == "escalation" and info["escalation"] == {"number": 1, "turns_shown": 26}
    # the new goals park the old one, and done takes it off for good
    assert [(c["kind"], c.get("reason")) for c in info["changes"]] == [("goals", None), ("set_aside", None), ("set_aside", "done")]
    # the goal is gone from the next prompt and from memory
    after = turn_prompts[esc_turn + 1]
    assert GOAL not in after and "1. Walk right to the end" in after
    saved = json.loads(trial.knowledge_path.read_text())
    assert saved["goals"] == ["Walk right to the end"] and "set_aside" not in saved
    # counted in the summary; the trial replays identically
    assert result.stuck["escalations"] == 1
    replayed = replay_trial(trial.turns_path.parent, RoomsGame(), scenario, idle_frames=30)
    assert replayed.reproduced, replayed.describe()


def test_a_second_escalation_with_the_same_goals_says_so(tmp_path):
    keep = json.dumps({"reasoning": "I keep my goal.", "remember": []})
    result, _, model, trial, _ = door_run(tmp_path, door_script(60), [keep], budget=57)
    recs = read_trial(trial.turns_path.parent).records
    escs = [r for r in recs if "escalation" in r.extra]
    assert [r.turn for r in escs] == [26, 56]
    assert [r.extra["escalation"]["number"] for r in escs] == [1, 2]
    assert [r.extra["escalation"]["kept_goals"] for r in escs] == [False, True]
    second = last_user_text(model.of("turn")[55])
    assert "This is the 2nd time you are told this." in second and ESCALATION_KEPT_GOALS in second
    assert result.stuck["escalations"] == 2 and len(model.of("reflection")) == 2


def test_with_loop_detection_off_nothing_is_shown_but_the_detector_counts(tmp_path):
    result, _, model, trial, _ = door_run(tmp_path, door_script(40), [DONE_REFLECTION], budget=30,
                                          help_={"loop_detection": False})
    recs = read_trial(trial.turns_path.parent).records
    esc = [r for r in recs if "escalation" in r.extra]
    assert [r.turn for r in esc] == [26] and esc[0].extra["escalation"]["shown"] is False
    assert all("notices" not in last_user_text(c) for c in model.of("turn"))
    assert model.of("reflection") == [] and result.stuck["escalations"] == 1
