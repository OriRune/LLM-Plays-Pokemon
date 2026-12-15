"""WP4.9 and WP4.10: a response that gets stronger when notices are ignored.

The detector's rule is tested in ``test_stuck.py``; here the words (``escalation_text`` with its mirror
and its question about the action, the reflection built for the loop, the folded transcript) and the
loop: a scripted model that walks in and out of a door between two places with a goal that is still
valid, gets ordinary nudges, then the escalation that says what the repeated action produced, answers
with ``next``, sees its plan for the next turns, loops again, and hears its plan quoted beside what it
did. Fake game and scripted models; no ROM, no emulator, no server.
"""
import dataclasses
import json

from harness.core.config import parse_config
from harness.core.interfaces import Button, Press, Scenario
from harness.core.loop import REFLECTION_SEED_OFFSET, call_seed, run_trial
from harness.core.memory import KnowledgeBase, NextPlan, TranscriptTurn, estimate_tokens
from harness.core.prompt import (
    AREA_GOALS_LINE,
    ESCALATION_NO_NEXT,
    ESCALATION_QUESTION_GOALS,
    ReflectionReason,
    _fold_runs,
    build_prompt,
    build_reflection_prompt,
    escalation_facts,
    escalation_text,
    mirror_text,
    rules_text,
)
from harness.core.reply import parse_reflection, parse_reply
from harness.core.runlog import RunLog, read_trial
from harness.core.runner import replay_trial
from harness.core.stuck import Escalation, Repeat
from tests.test_goal_upkeep import RoomsGame
from tests.test_knowledge_loop import RoutingModel, kb_reply
from tests.test_loop import last_user_text
from tests.test_prompt import ADAPTER_TEXT, make_config, make_history, observation

LAB, TOWN = "Pallet Town - Professor Oak's Lab", "Pallet Town"

UP_LAB = Repeat("UP", "Pressed UP: entered Pallet Town - Professor Oak's Lab", True, tuple(range(73, 101, 2)), 0, 14)
DOWN_TOWN = Repeat("DOWN", "Pressed DOWN: entered Pallet Town", True, tuple(range(74, 98, 2)), 0, 12)
DOOR = Escalation(number=1, notices=3, span=27, turns=30, same_turns=26, situations=2, places=(LAB, TOWN),
                  place_changes=25, actions=(("UP", 14), ("DOWN", 12)), repeats=(UP_LAB, DOWN_TOWN))
COUNTS = dataclasses.replace(DOOR, repeats=())   # a stretch with nothing repeated from one spot: the WP4.9 counts

MIRROR = ('You sent "UP" from the same spot 14 times in the last 30 turns. '
          "Each time the result was: \"Pressed UP: entered Pallet Town - Professor Oak's Lab\". "
          'You sent "DOWN" from the same spot 12 times. Each time: "Pressed DOWN: entered Pallet Town". '
          "Those turns met nothing new.")


def goals_kb():
    k = KnowledgeBase()
    k.apply(["Talk to Professor Oak", "Find the exit of the lab"], [], turn=77, place=LAB)
    return k


def notice(prompt):
    return dict(prompt.sections).get("nudge")


def prompt_with(escalation, kb=None, *, turn=102, plan=None, plan_missing=False, **switches):
    help_ = {"knowledge_base": True, "notes": False}
    help_.update(switches)
    config = make_config(**help_)
    return build_prompt(config, ADAPTER_TEXT, observation(), "", make_history(config, ()), None, knowledge=kb,
                        turn=turn, nudge="You have been in this exact situation 3 times recently.",
                        escalation=escalation, area_notice=True, untried="Not tried here: a door at (1,1).",
                        plan=plan, plan_missing=plan_missing)


# ---- the words -----------------------------------------------------------------------


def test_the_escalated_notice_is_a_mirror_then_a_question_about_the_action():
    text = notice(prompt_with(DOOR, goals_kb(), exploration_map=True))
    assert text == (
        "## Notice\n"
        "You were given 3 notices in the last 27 turns and went on the same way. " + MIRROR + "\n"
        "Your goals:\n"
        "1. Talk to Professor Oak  [written 25 turns ago]\n"
        "2. Find the exit of the lab  [written 25 turns ago]\n"
        "Keep a goal that still matters. What will you do differently now, and what do you expect to see? "
        'Answer in "next". If a goal is finished or mistaken, send it in "done". '
        "Not tried here: a door at (1,1)."
    )
    assert "exact situation" not in text and AREA_GOALS_LINE not in text
    assert "Which of these goals" not in text and "situations" not in text   # the counts give way to the mirror


def test_the_notice_with_two_goals_stays_near_130_tokens():
    text = notice(prompt_with(DOOR, goals_kb()))
    assert estimate_tokens(text) <= 160      # the heading 3, the notices 17, the mirror 75, the goals 28, the question 35


def test_the_mirror_words():
    assert mirror_text(DOOR) == MIRROR
    # without the result lines (action_feedback off) the results are not quoted
    assert mirror_text(DOOR, results=False) == (
        'You sent "UP" from the same spot 14 times in the last 30 turns. You sent "DOWN" from the same spot '
        "12 times. Those turns met nothing new.")
    # numbers that differ, something new met, the same action from another spot, no novelty verdict
    mixed = dataclasses.replace(DOOR, repeats=(
        Repeat("RIGHT", "Moved 3 steps right", False, (1, 2, 3), 1, 3),
        Repeat("RIGHT", "Moved 1 step right", True, (4, 5), 0, 0)))
    assert mirror_text(mixed) == (
        'You sent "RIGHT" from the same spot 3 times in the last 30 turns. Each time the result was much the same: '
        '"Moved 3 steps right". You sent "RIGHT" from another spot twice. Each time: "Moved 1 step right". '
        "1 of those 3 turns met something new.")
    assert mirror_text(COUNTS) == ""


def test_without_a_mirror_the_counts_of_wp49_are_said():
    assert escalation_facts(COUNTS, True) == (
        "You were given 3 notices in the last 27 turns and went on the same way. "
        "26 of your last 30 turns ended in one of the same 2 situations. "
        "You went back and forth between the same 2 places 25 times: Pallet Town - Professor Oak's Lab and Pallet Town. "
        "Actions you repeated most: UP (14 times), DOWN (12 times).")
    one = dataclasses.replace(COUNTS, places=(TOWN,), place_changes=0, same_turns=9, situations=1, actions=())
    assert escalation_facts(one, True) == (
        "You were given 3 notices in the last 27 turns and went on the same way. "
        "9 of your last 30 turns ended in the same situation. All of them were in Pallet Town.")
    many = dataclasses.replace(COUNTS, places=("A", "B", "C", "D"), place_changes=7, same_turns=0, situations=0)
    assert escalation_facts(many, True).endswith(
        "You were in 4 places and changed place 7 times. Actions you repeated most: UP (14 times), DOWN (12 times).")
    nothing = dataclasses.replace(COUNTS, places=(), place_changes=0, same_turns=0, situations=0, actions=())
    assert escalation_facts(nothing, True) == "You were given 3 notices in the last 27 turns and went on the same way."
    text = notice(prompt_with(COUNTS, goals_kb(), ram_facts=False))
    assert LAB not in text and "You went back and forth between the same 2 places 25 times." in text


def test_the_second_escalation_quotes_the_plan_beside_what_was_done_since():
    second = dataclasses.replace(DOOR, number=2)
    config = make_config(knowledge_base=True, notes=False)
    plan = NextPlan("I will look for another way out of the lab.", turn=90, start=91)
    text = escalation_text(config, second, goals_kb(), turn=150, plan=plan)
    assert text.startswith("You were given 3 notices in the last 27 turns and went on the same way. "
                           "This is the 2nd time you are told this. " + MIRROR + " "
                           'After the last notice you said you would: "I will look for another way out of the lab". '
                           'Since then you sent "UP" from the same spot 5 more times.\nYour goals:\n')
    assert text.endswith(ESCALATION_QUESTION_GOALS)
    # no next was written after the last notice: it says so in a few words
    missing = escalation_text(config, second, goals_kb(), turn=150, plan_missing=True)
    assert f"Each time: \"Pressed DOWN: entered Pallet Town\". Those turns met nothing new. {ESCALATION_NO_NEXT}\n" in missing
    assert ESCALATION_NO_NEXT == 'You did not answer the last notice with "next".'
    # a plan after which none of the pairs came back: quoted, nothing more
    late = NextPlan("Go north.", turn=120, start=121)
    assert 'After the last notice you said you would: "Go north".\nYour goals:' in escalation_text(
        config, second, goals_kb(), turn=150, plan=late)
    assert escalation_facts(dataclasses.replace(DOOR, number=3), True).split(". ")[1] == "This is the 3rd time you are told this"


def test_without_goals_or_without_the_knowledge_base():
    config = make_config(knowledge_base=True, notes=False)
    assert escalation_text(config, DOOR, KnowledgeBase(), turn=150).endswith(
        'Those turns met nothing new. What will you do differently now, and what do you expect to see? Answer in "next".')
    no_kb = notice(prompt_with(DOOR, goals_kb(), knowledge_base=False, plan_missing=True))
    assert "Your goals" not in no_kb and '"next"' not in no_kb and ESCALATION_NO_NEXT not in no_kb
    assert no_kb.endswith("Those turns met nothing new. What will you do differently now, and what do you expect to see?")


def test_nothing_is_shown_without_loop_detection():
    assert notice(prompt_with(DOOR, goals_kb(), loop_detection=False)) is None
    text = build_prompt(make_config(preset="pixels_only"), ADAPTER_TEXT, observation(), "",
                        make_history(make_config(preset="pixels_only"), ()), escalation=DOOR, turn=5).text
    assert "notices" not in text and LAB not in text and "You sent" not in text


# ---- next: the field, its line, its storage ---------------------------------------------


def test_the_rules_offer_next_with_the_knowledge_base_and_loop_detection():
    field = ('- "next": optional. When you are asked for it: what you will do differently now, and what you expect '
             "to see, in one sentence. It is shown to you on your next turns.")
    assert field in rules_text(False, knowledge=True, next_field=True)
    assert '"next"' not in rules_text(False, knowledge=True) and '"next"' not in rules_text(False, next_field=True)
    config = make_config(knowledge_base=True, notes=False, reflection=True)
    refl = build_reflection_prompt(config, ADAPTER_TEXT, observation(), goals_kb(), [], ReflectionReason(turns=4), turn=5)
    assert field in refl.messages[0]["content"]


def test_next_is_parsed_and_never_costs_the_presses():
    p = parse_reply(json.dumps({"reasoning": "r", "actions": [{"button": "A"}], "next": " Go\nnorth. "}), knowledge=True)
    assert p.next == "Go north." and p.next_problem is None and len(p.presses) == 1
    p = parse_reply(json.dumps({"reasoning": "r", "actions": [{"button": "A"}], "next": ["x"]}), knowledge=True)
    assert p.next is None and p.next_problem == 'what you wrote in "next" must be text, not a list, so it was left out'
    assert parse_reflection(json.dumps({"reasoning": "r", "next": "Try the stairs."})).next == "Try the stairs."


def test_next_is_kept_cut_logged_and_saved(tmp_path):
    k = KnowledgeBase(path=tmp_path / "knowledge.json", next_tokens=5)
    [c] = k.apply(None, [], turn=56, next_text="Walk to the far end of the town and look for the lab door.", place=TOWN)
    assert (c.kind, c.cut, c.place) == ("next", True, TOWN) and c.notice.startswith('What you wrote in "next" was too long')
    assert c.line().startswith("next: ") and k.next_plan.turn == 56 and k.next_plan.start == 56
    saved = json.loads((tmp_path / "knowledge.json").read_text())["next"]
    assert saved == {"text": k.next_plan.text, "turn": 56, "start": 56, "place": TOWN}
    assert KnowledgeBase.load(tmp_path / "knowledge.json").next_plan == k.next_plan
    [c] = k.apply(None, [], turn=57, next_text=k.next_plan.text)     # the same again: said again, from turn 57
    assert c.old == c.new == saved["text"] and k.next_plan.turn == 57
    [c] = k.apply(None, [], turn=58, next_text="Go.", next_start=59)
    assert (c.old, c.new, k.next_plan.start) == (saved["text"], "Go.", 59)
    assert "next" not in KnowledgeBase().to_json()


def test_the_next_line_is_shown_for_next_turns_prompts():
    k = goals_kb()
    k.apply(None, [], turn=56, next_text="I will try the other door and expect a new room.")
    line = 'What you said you would do differently (turn 56): "I will try the other door and expect a new room"'

    def goals_at(turn, **prompt):
        config = make_config(knowledge_base=True, notes=False)
        config = dataclasses.replace(config, prompt=dataclasses.replace(config.prompt, **prompt))
        p = build_prompt(config, ADAPTER_TEXT, observation(), "", make_history(config, ()), None, knowledge=k, turn=turn)
        return dict(p.sections)["goals"]

    assert goals_at(57).endswith("\n" + line) and goals_at(61).endswith(line)
    assert line not in goals_at(56) and line not in goals_at(62)
    assert line not in goals_at(57, next_turns=0)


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


def test_the_escalation_reflection_leads_with_the_mirror_folds_the_turns_and_asks_in_order():
    config = make_config(knowledge_base=True, notes=False, reflection=True)
    turns = [TranscriptTurn(70, (Press(Button.A),), (Button.A,), None, "Nothing happened.")] + door_turns(71, 100)
    reason = ReflectionReason(interval=True, turns=40, area=0, escalation=DOOR, untried="Not tried here: a door.")
    prompt = build_reflection_prompt(config, ADAPTER_TEXT, observation(), goals_kb(), turns, reason, turn=102)
    sections = dict(prompt.sections)
    assert sections["reason"] == (
        "## Why the game is paused\n"
        "You were given 3 notices in the last 27 turns and went on the same way. " + MIRROR)
    assert sections["transcript"] == (
        "## Your last 31 turns, oldest first\n"
        "Turn 70: asked A. Ran all of it. Result: Nothing happened.\n"
        "Turns 71 to 100 (30 turns) went round these 2 turns again and again:\n"
        "  asked UP. Ran all of it. Result: Entered the lab.\n"
        "  asked DOWN. Ran all of it. Result: Left the lab.")
    assert "1. Talk to Professor Oak  [written turn 77, while in Pallet Town - Professor Oak's Lab, 25 turns ago]" in sections["goals"]
    assert sections["task"] == (
        "## What to do now\n"
        "Answer these in your reasoning, in this order, one short sentence each. "
        "1. What did you repeat, and what happened each time? "
        '2. Is the goal you were following still worth it? If it is finished or was a mistake, send it in "done". '
        '3. What will you do differently, and what do you expect to see? Write it in "next". '
        '4. Send "goals" only if your goals change.')
    assert "What did you learn" not in prompt.text
    # the plan of the last escalation, or its absence, leads the reflection too
    again = build_reflection_prompt(config, ADAPTER_TEXT, observation(), goals_kb(), turns,
                                    dataclasses.replace(reason, escalation=dataclasses.replace(DOOR, number=2),
                                                        plan_missing=True), turn=102)
    assert dict(again.sections)["reason"].endswith(ESCALATION_NO_NEXT)


def test_the_folded_transcript_says_how_many_turns_are_not_shown():
    config = make_config(knowledge_base=True, notes=False, reflection=True)
    config = dataclasses.replace(config, prompt=dataclasses.replace(config.prompt, reflection_transcript_tokens=60))
    turns = [TranscriptTurn(t, (Press(Button.A),), (Button.A,), None, f"Read sign number {t}.") for t in range(1, 21)]
    prompt = build_reflection_prompt(config, ADAPTER_TEXT, observation(), KnowledgeBase(), turns,
                                     ReflectionReason(escalation=DOOR), turn=20)
    body = dict(prompt.sections)["transcript"]
    assert body.split("\n")[1].endswith("earlier turns not shown.)") and "Turn 20:" in body
    assert dict(prompt.sections)["task"].startswith("## What to do now\nAnswer these in your reasoning, in this order, "
                                                    "one short sentence each. 1. What did you repeat, and what happened "
                                                    "each time? 2. What were you trying to do, and is it still worth it?")


def test_without_loop_detection_the_reflection_is_the_ordinary_one():
    config = make_config(knowledge_base=True, notes=False, reflection=True, loop_detection=False)
    prompt = build_reflection_prompt(config, ADAPTER_TEXT, observation(), goals_kb(), door_turns(1, 4),
                                     ReflectionReason(escalation=DOOR, interval=True, turns=4), turn=5)
    assert "notices" not in prompt.text and "What did you learn" in prompt.text and '"next"' not in prompt.text


# ---- the loop ---------------------------------------------------------------------------


GOAL = "Go through the door at (2,0)"
PLAN = "I will walk right past the door to the end of the corridor and expect a new place."
KEEP = json.dumps({"reasoning": "I keep my goal.", "remember": []})
DONE_REFLECTION = json.dumps({"reasoning": "I followed the door goal. It is finished: I went through many times. "
                              "I will walk right to the end instead.",
                              "done": [GOAL], "goals": ["Walk right to the end"]})


def door_script(turns, plan_on=None):
    """Turn 1 sets the goal and walks right; then RIGHT and LEFT by turns: in and out of the room at x=2.
    ``plan_on``: the turn whose reply also carries ``next`` (and goes on looping all the same)."""
    out = [kb_reply(goals=[GOAL])]
    for t in range(2, turns + 1):
        fields = {"next": PLAN} if t == plan_on else {}
        out.append(kb_reply(actions=[{"button": "RIGHT" if t % 2 == 0 else "LEFT"}], **fields))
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


# since WP7.93 the repeat sent from the place the player is in comes first, and the other says where it was sent
FIRST_MIRROR = ('You sent "RIGHT" from the same spot 12 times in the last 26 turns. Each time the result was: "Now at x=2". '
                'You sent "LEFT" from the same spot in Room 12 times. Each time: "Now at x=1".')


def test_a_model_looping_with_a_valid_goal_gets_the_mirror_answers_next_and_hears_it_back(tmp_path):
    """The done test of WP4.10."""
    result, game, model, trial, scenario = door_run(tmp_path, door_script(60, plan_on=26), [KEEP], budget=57)
    recs = read_trial(trial.turns_path.parent).records
    escs = [r for r in recs if "escalation" in r.extra]
    assert [r.turn for r in escs] == [26, 56] and [r.extra["escalation"]["number"] for r in escs] == [1, 2]
    p = {i + 1: last_user_text(c) for i, c in enumerate(model.of("turn"))}
    # the ordinary nudges first, then the mirror and the question about the action in place of the nudge
    assert "You have been in this exact situation 3 times recently." in p[6]
    assert ("## Notice\nYou were given 3 notices in the last 21 turns and went on the same way. " + FIRST_MIRROR + "\n"
            "Your goals:\n1. Go through the door at (2,0)  [written 25 turns ago]\n" + ESCALATION_QUESTION_GOALS) in p[26]
    assert "exact situation" not in p[26].split("## Notice")[1]
    first = escs[0].extra["escalation"]
    assert first["plan"] is None and first["plan_missing"] is False
    assert [(r["actions"], r["result"], len(r["turns"]), r["place"]) for r in first["repeats"]] == [
        ("RIGHT", "Now at x=2", 12, "Corridor"), ("LEFT", "Now at x=1", 12, "Room")]
    assert first["place"] == "Corridor"
    # the answer with next: kept, logged as a change, shown for the next five prompts, then not
    [change] = [c for c in recs[25].extra["knowledge"]["changes"] if c["kind"] == "next"]
    assert change["new"] == PLAN and change["turn"] == 26
    line = f'What you said you would do differently (turn 26): "{PLAN.rstrip(".")}"'
    assert all(line in p[t] for t in range(27, 32)) and line not in p[26] and line not in p[32]
    assert json.loads(trial.knowledge_path.read_text())["next"] == {"text": PLAN, "turn": 26, "start": 26, "place": "Corridor"}
    # the second escalation quotes the plan beside what was done since (the goal was kept, as it should be)
    second = p[56].split("## Notice\n")[1]
    assert ("This is the 2nd time you are told this. You sent \"RIGHT\" from the same spot 15 times in the last 30 turns. "
            "Each time the result was: \"Now at x=2\". You sent \"LEFT\" from the same spot in Room 15 times. "
            "Each time: \"Now at x=1\". "
            f"After the last notice you said you would: \"{PLAN.rstrip('.')}\". "
            "Since then you sent \"RIGHT\" from the same spot 15 more times.\n") in second
    rec = escs[1].extra["escalation"]
    assert rec["plan"] == {"text": PLAN, "turn": 26, "start": 26, "place": "Corridor"} and rec["plan_missing"] is False
    assert rec["kept_goals"] is True and "You kept the same goals" not in second     # logged, no longer said
    # each escalation started its reflection, which asked for next
    refl = [last_user_text(c) for c in model.of("reflection")]
    assert len(refl) == 2 and all('3. What will you do differently, and what do you expect to see? Write it in "next".' in t
                                  for t in refl)
    assert "After the last notice you said you would" in refl[1]
    assert result.stuck["escalations"] == 2
    replayed = replay_trial(trial.turns_path.parent, RoomsGame(), scenario, idle_frames=30)
    assert replayed.reproduced, replayed.describe()


def test_a_reflection_can_answer_with_next_and_its_plan_counts_from_the_turn_after(tmp_path):
    plan_reflection = json.dumps({"reasoning": "I repeated RIGHT and LEFT. The goal still matters. I will go on.",
                                  "next": "Stop at the door and press A, expecting it to open."})
    _, _, model, trial, _ = door_run(tmp_path, door_script(60), [plan_reflection], budget=57)
    recs = read_trial(trial.turns_path.parent).records
    info = recs[25].extra["reflection"]
    assert [c["kind"] for c in info["changes"]] == ["next"]
    saved = json.loads(trial.knowledge_path.read_text())["next"]
    assert (saved["turn"], saved["start"]) == (56, 57)      # the second reflection wrote it again, from turn 57
    second = last_user_text(model.of("turn")[55])
    assert 'After the last notice you said you would: "Stop at the door and press A, expecting it to open". ' in second
    assert "Since then you sent" in second and ESCALATION_NO_NEXT not in second
    assert 'What you said you would do differently (turn 26): "Stop at the door' in last_user_text(model.of("turn")[26])


def test_an_escalation_answered_without_next_is_told_so_at_the_next_one(tmp_path):
    _, _, model, trial, _ = door_run(tmp_path, door_script(60), [KEEP], budget=57)
    recs = read_trial(trial.turns_path.parent).records
    escs = [r.extra["escalation"] for r in recs if "escalation" in r.extra]
    assert [(e["plan"], e["plan_missing"]) for e in escs] == [(None, False), (None, True)]
    assert ESCALATION_NO_NEXT in last_user_text(model.of("turn")[55])
    assert ESCALATION_NO_NEXT not in last_user_text(model.of("turn")[25])


def test_a_finished_goal_can_still_be_taken_off_in_the_escalations_reflection(tmp_path):
    result, game, model, trial, scenario = door_run(tmp_path, door_script(40), [DONE_REFLECTION], budget=30)
    recs = read_trial(trial.turns_path.parent).records
    [esc_turn] = [r.turn for r in recs if "escalation" in r.extra["stuck"]["events"]]
    assert esc_turn == 26
    [refl] = model.of("reflection")
    assert refl["seed"] == call_seed(11, esc_turn, REFLECTION_SEED_OFFSET)
    info = recs[esc_turn - 1].extra["reflection"]
    assert info["trigger"] == "escalation" and info["escalation"] == {"number": 1, "turns_shown": 26}
    assert [(c["kind"], c.get("reason")) for c in info["changes"]] == [("goals", None), ("set_aside", None), ("set_aside", "done")]
    after = last_user_text(model.of("turn")[esc_turn])
    assert GOAL not in after and "1. Walk right to the end" in after
    replayed = replay_trial(trial.turns_path.parent, RoomsGame(), scenario, idle_frames=30)
    assert replayed.reproduced, replayed.describe()


def test_with_loop_detection_off_nothing_is_shown_but_the_detector_counts(tmp_path):
    result, _, model, trial, _ = door_run(tmp_path, door_script(40), [DONE_REFLECTION], budget=30,
                                          help_={"loop_detection": False})
    recs = read_trial(trial.turns_path.parent).records
    esc = [r for r in recs if "escalation" in r.extra]
    assert [r.turn for r in esc] == [26] and esc[0].extra["escalation"]["shown"] is False
    assert esc[0].extra["escalation"]["repeats"]                       # the mirror is still logged
    assert all("notices" not in last_user_text(c) and "You sent" not in last_user_text(c) for c in model.of("turn"))
    assert all('"next"' not in c["messages"][0]["content"] for c in model.of("turn"))
    assert model.of("reflection") == [] and result.stuck["escalations"] == 1
