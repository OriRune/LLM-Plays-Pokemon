"""WP8.16: goals that stay true.

1. a goal (and a side goal) knows where and when it was first written, shown under ``ram_facts``;
2. the prompt asks whether a goal is finished after a turn that showed text or changed place, the
   reflection asks it of every goal, the area notice asks it once; ``done`` takes a goal off for good;
3. a goal written ``prompt.goal_stale_turns`` turns ago or more says so and asks (off by default since WP4.10);
4. a write with a coordinate (or mostly numbers) the facts do not have is never refused as a restatement;
5. a walk item that also carries a button is the walk followed by the press.

Fake game and scripted models; no ROM, no emulator, no server.
"""
import dataclasses
import json

import pytest

from harness.core.config import ConfigError, PromptConfig, parse_config
from harness.core.interfaces import ActResult, Button, GoTo, Press, Scenario, WalkTo
from harness.core.loop import run_trial
from harness.core.memory import GoalStamp, KnowledgeBase, unshown_numbers
from harness.core.prompt import (
    AREA_GOALS_LINE,
    GOALS_DONE_LINE,
    SIDE_GOALS_DONE_LINE,
    ReflectionReason,
    build_prompt,
    build_reflection_prompt,
    goal_stamp_text,
    rules_text,
)
from harness.core.reply import InvalidReply, MemoryWrite, parse_reflection, parse_reply
from harness.core.runlog import RunLog, read_trial
from harness.core.runner import replay_trial
from tests.test_knowledge_loop import kb_reply, kb_run, records
from tests.test_loop import CorridorGame, ScriptedModel, last_user_text
from tests.test_prompt import ADAPTER_TEXT, make_config, make_history, observation
from tests.test_wp815 import WalkGame


def kb_prompt(kb, *, turn=None, **kwargs):
    help_ = {"knowledge_base": True, "notes": False}
    help_.update(kwargs.pop("help_", {}))
    config = make_config(**help_)
    if "stale" in kwargs:
        config = dataclasses.replace(config, prompt=PromptConfig(goal_stale_turns=kwargs.pop("stale")))
    return build_prompt(config, ADAPTER_TEXT, observation(), "", make_history(config, ()), None, knowledge=kb,
                        turn=turn, **kwargs)


def section(prompt, name):
    return dict(prompt.sections)[name]


# ---- 1. where and when a goal was written --------------------------------------------


def test_a_goal_is_stamped_with_the_turn_and_place_that_first_wrote_it():
    k = KnowledgeBase()
    [c] = k.apply(["Explore the door at (16,13)"], [], turn=34, place="Pallet Town")
    assert (c.kind, c.place) == ("goals", "Pallet Town")
    assert k.goal_stamp("Explore the door at (16,13)") == GoalStamp(34, "Pallet Town")
    # re-sent the same, with another goal added, in another place: the first keeps its stamp
    k.apply(["Explore the door at (16,13)", "Check the item ball at (9,4)"], [], turn=76, place="Lab")
    assert k.goal_stamp("Explore the door at (16,13)") == GoalStamp(34, "Pallet Town")
    assert k.goal_stamp("Check the item ball at (9,4)") == GoalStamp(76, "Lab")
    # a rewording keeps the stamp of the goal it rewords
    k.apply(["Explore the door at (16,13) in town", "Check the item ball at (9,4)"], [], turn=80, place="Lab")
    assert k.goal_stamp("Explore the door at (16,13) in town") == GoalStamp(34, "Pallet Town")
    # an operator's goals (no place) are stamped with the turn only
    k.apply(["Leave town"], [], turn=90, park_old=False)
    assert k.goal_stamp("Leave town") == GoalStamp(90, None)


def test_two_new_goals_that_reword_one_old_one_do_not_both_take_its_stamp():
    k = KnowledgeBase()
    k.apply(["Check the small red device at (5,1)"], [], turn=76, place="Lab")
    k.apply(["Check the small red device at (5,1)", "Check the small red device at (4,1)"], [], turn=88, place="Lab")
    assert k.goal_stamp("Check the small red device at (5,1)").turn == 76
    assert k.goal_stamp("Check the small red device at (4,1)").turn == 88


def test_side_goals_are_stamped_and_pinned_goals_never(tmp_path):
    k = KnowledgeBase()
    k.apply(None, [], turn=5, side_goals=["Try the green door"], place="Town A")
    assert k.side_goal_stamp("Try the green door") == GoalStamp(5, "Town A")
    k.apply(None, [], turn=6, pinned=["Catch a bird"])
    assert k.goal_stamp("Catch a bird") is None and k.side_goal_stamp("Catch a bird") is None
    shown = kb_prompt(k, turn=200, help_={"ram_facts": True, "side_goals": True}, stale=60).text
    assert "1. Catch a bird\n" in shown                                     # never tagged
    assert "- Try the green door  [written turn 5, while in Town A, 195 turns ago, still not done?]" in shown


def test_stamps_are_kept_in_knowledge_json_and_older_files_load_without_them(tmp_path):
    path = tmp_path / "knowledge.json"
    k = KnowledgeBase(path=path)
    k.apply(["Find the exit", "Talk to Oak"], [], turn=3, place="Lab", side_goals=["Read the sign"])
    k.apply(["Find the exit", "Talk to Oak"], [], turn=4, side_goals=["Read the sign"])
    data = json.loads(path.read_text())
    assert data["goals_written"] == {"Find the exit": {"turn": 3, "place": "Lab"}, "Talk to Oak": {"turn": 3, "place": "Lab"}}
    assert data["side_goals_written"] == {"Read the sign": {"turn": 3, "place": "Lab"}}
    again = KnowledgeBase.load(path)
    assert again.goal_stamp("Talk to Oak") == GoalStamp(3, "Lab") and again.side_goal_stamp("Read the sign") == GoalStamp(3, "Lab")
    # a file from before the stamps
    path.write_text(json.dumps({"v": 1, "goals": ["Old goal"], "entries": []}))
    old = KnowledgeBase.load(path)
    assert old.goals == ("Old goal",) and old.goal_stamp("Old goal") is None
    old.apply(["Old goal", "New goal"], [], turn=9, place="Town")
    assert old.goal_stamp("Old goal") is None and old.goal_stamp("New goal") == GoalStamp(9, "Town")
    assert "goals_written" not in KnowledgeBase().to_json()


def test_the_stamp_is_shown_only_under_ram_facts():
    k = KnowledgeBase()
    k.apply(["Explore the door at (16,13)"], [], turn=34, place="Pallet Town")
    shown = kb_prompt(k, turn=50, help_={"ram_facts": True})
    assert section(shown, "goals") == "## Your goals\n1. Explore the door at (16,13)  [written turn 34, while in Pallet Town]"
    hidden = kb_prompt(k, turn=50, help_={"ram_facts": False})
    assert section(hidden, "goals") == "## Your goals\n1. Explore the door at (16,13)"
    assert "Pallet Town" not in hidden.text


def test_goal_stamp_text_wordings():
    s = GoalStamp(34, "Pallet Town")
    assert goal_stamp_text(s, True) == "  [written turn 34, while in Pallet Town]"
    assert goal_stamp_text(s, True, now=59, age=True) == "  [written turn 34, while in Pallet Town, 25 turns ago]"
    assert goal_stamp_text(s, True, now=35, age=True) == "  [written turn 34, while in Pallet Town, 1 turn ago]"
    assert goal_stamp_text(s, True, now=34, age=True) == "  [written turn 34, while in Pallet Town, just now]"
    assert goal_stamp_text(s, True, now=150, stale_turns=60) == "  [written turn 34, while in Pallet Town, 116 turns ago, still not done?]"
    assert goal_stamp_text(s, True, now=93, stale_turns=60) == "  [written turn 34, while in Pallet Town]"
    assert goal_stamp_text(s, False, now=150, stale_turns=60) == "  [written turn 34, 116 turns ago, still not done?]"
    assert goal_stamp_text(s, False, now=93, stale_turns=60) == ""
    assert goal_stamp_text(s, True, now=150, stale_turns=0) == "  [written turn 34, while in Pallet Town]"
    assert goal_stamp_text(None, True, now=150, stale_turns=60) == ""
    # what the goal's text points at, when the adapter could tell, comes first and stands for the place
    about = GoalStamp(30, "Pallet Town - Rival's House", "Pallet Town")
    assert goal_stamp_text(about, True) == "  [in Pallet Town; written turn 30]"
    assert goal_stamp_text(about, True, now=55, age=True) == "  [in Pallet Town; written turn 30, 25 turns ago]"
    assert goal_stamp_text(about, False) == ""                               # both labels come from RAM


# ---- 2. asking whether a goal is finished; done --------------------------------------


def test_the_done_line_after_text_or_a_change_of_place():
    k = KnowledgeBase()
    k.apply(["Explore the door"], [], turn=1)
    assert GOALS_DONE_LINE == 'If your last action finished one of these, send it in "done".'
    assert section(kb_prompt(k, place_changed=True), "goals") == "## Your goals\n1. Explore the door\n" + GOALS_DONE_LINE
    assert section(kb_prompt(k, seen_text=("A sign.",)), "goals").endswith(GOALS_DONE_LINE)
    assert GOALS_DONE_LINE not in kb_prompt(k).text
    assert GOALS_DONE_LINE not in kb_prompt(KnowledgeBase(), place_changed=True).text          # no goals: no line
    # the side goals' line follows a change of place too
    k.apply(None, [], turn=2, side_goals=["Read the sign"])
    assert section(kb_prompt(k, place_changed=True, help_={"side_goals": True}), "side_goals").endswith(SIDE_GOALS_DONE_LINE)


def test_the_rules_explain_done():
    rules = rules_text(False, knowledge=True)
    assert ('- "done": optional. Goals that are finished or no longer make sense, written as in your list. '
            'They are taken off for good, not set aside.') in rules
    assert 'A goal you leave out of the list is kept in a list of goals set aside, so nothing is lost. Put a finished goal in "done" instead.' in rules
    assert '- "done": optional. Goals or side goals that are finished' in rules_text(False, knowledge=True, side_goals=True)
    assert '"done"' not in rules_text(False, knowledge=False)


def test_done_takes_a_goal_off_for_good_not_onto_the_set_aside_list():
    k = KnowledgeBase()
    k.apply(["Explore the door at (16,13)", "Check the item ball at (9,4)"], [], turn=34, place="Pallet Town")
    changes = k.apply(None, [], turn=59, done=["explore the door at (16,13)"])
    assert [(c.kind, c.reason) for c in changes] == [("goals", "done")]
    assert changes[0].line() == "finished goal: Explore the door at (16,13)"
    assert k.goals == ("Check the item ball at (9,4)",) and k.set_aside == ()
    assert k.goal_stamp("Explore the door at (16,13)") is None
    # left out of goals and named in done in the same reply: not kept as set aside either
    k.apply(["Check the item ball at (9,4)", "Talk to Oak"], [], turn=60)
    changes = k.apply(["Talk to Oak"], [], turn=61, done=["Check the item ball at (9,4)"])
    assert k.goals == ("Talk to Oak",) and k.set_aside == ()
    assert [c.kind for c in changes] == ["goals", "set_aside", "set_aside"]   # parked by the goals, taken off by done


def test_done_finds_side_goals_and_goals_set_aside_and_refuses_the_rest():
    k = KnowledgeBase()
    k.apply(["Visit the lake", "Climb the tower"], [], turn=1, side_goals=["Read the sign"])
    k.apply(["Climb the tower"], [], turn=2)                                    # "Visit the lake" is set aside
    assert [a.text for a in k.set_aside] == ["Visit the lake"]
    k.apply(None, [], turn=3, pinned=["Catch a bird"])
    changes = k.apply(None, [], turn=4, done=["Read the sign", "Visit the lake", "Catch a bird", "Fly to the moon"])
    assert k.side_goals == () and k.set_aside == () and k.goals == ("Climb the tower",) and k.pinned == ("Catch a bird",)
    refused = [c for c in changes if c.kind == "refused"]
    assert [(c.name, c.reason) for c in refused] == [("Catch a bird", "pinned"), ("Fly to the moon", "no_goal")]
    assert refused[0].notice == '"Catch a bird" was set by the person running this game; only they can take it off.'
    assert refused[1].notice == 'Nothing taken off for "Fly to the moon": it is not one of your goals.'


def test_done_takes_the_closest_goal_only():
    k = KnowledgeBase()
    k.apply(["Check the small red device at (5,1)", "Check the small red device at (4,1)"], [], turn=1)
    k.apply(None, [], turn=2, done=["Check the small red device at (4,1)"])
    assert k.goals == ("Check the small red device at (5,1)",)


def test_done_is_parsed_in_replies_and_reflections_and_never_costs_the_presses():
    p = parse_reply(json.dumps({"reasoning": "r", "actions": [{"button": "A"}], "done": ["The door", " "]}), knowledge=True)
    assert p.done == ("The door",) and p.done_problem is None
    p = parse_reply(json.dumps({"reasoning": "r", "actions": [{"button": "A"}], "done": "The door"}), knowledge=True)
    assert p.done == () and p.done_problem == "your finished goals must be a list of text, not a string, so they were left out"
    with pytest.raises(InvalidReply) as e:
        parse_reply(json.dumps({"reasoning": "r", "actions": [{"button": "A"}], "done": ["x"]}))   # no knowledge base
    assert e.value.reason == "extra_field"
    r = parse_reflection(json.dumps({"reasoning": "r", "done": ["The door"]}))
    assert r.done == ("The door",)


def test_the_area_notice_asks_about_the_goals():
    k = KnowledgeBase()
    k.apply(["Explore the door"], [], turn=1)
    nudge = "For the last 12 turns you have met almost nothing new: no new ground, person or text."
    on = {"loop_detection": True}
    assert AREA_GOALS_LINE == 'Is a goal you have been following already finished, or does it make no sense? Then send it in "done".'
    shown = kb_prompt(k, nudge=nudge, area_notice=True, help_=on)
    assert section(shown, "nudge") == f"## Notice\n{nudge} {AREA_GOALS_LINE}"
    assert AREA_GOALS_LINE not in kb_prompt(k, nudge=nudge, help_=on).text                       # another nudge
    assert AREA_GOALS_LINE not in kb_prompt(KnowledgeBase(), nudge=nudge, area_notice=True, help_=on).text   # no goals
    assert AREA_GOALS_LINE not in kb_prompt(k, nudge=nudge, area_notice=True, help_={"loop_detection": False}).text


def test_the_reflection_shows_each_goals_age_and_asks_about_each():
    k = KnowledgeBase()
    k.apply(["Explore the door at (16,13)"], [], turn=34, place="Pallet Town", side_goals=["Read the sign"])
    config = make_config(knowledge_base=True, notes=False, reflection=True, ram_facts=True)
    prompt = build_reflection_prompt(config, ADAPTER_TEXT, observation(), k, [], ReflectionReason(turns=40), turn=59)
    assert "1. Explore the door at (16,13)  [written turn 34, while in Pallet Town, 25 turns ago]" in prompt.text
    assert prompt.text.rstrip().endswith(
        'Then look at each of your goals: is it finished, still wanted, or does it no longer make sense? '
        'Send the finished ones and the ones that no longer make sense in "done".')
    empty = build_reflection_prompt(config, ADAPTER_TEXT, observation(), KnowledgeBase(), [], ReflectionReason(turns=40), turn=59)
    assert "Then look at each of your goals" not in empty.text


def test_pixels_only_with_the_knowledge_base_shows_no_place():
    k = KnowledgeBase()
    k.apply(["Explore the door"], [], turn=1, place="LOCMARK_Town")
    text = kb_prompt(k, turn=500, help_={"preset": "pixels_only"}, stale=60).text
    assert "LOCMARK" not in text and "1. Explore the door  [written turn 1, 499 turns ago, still not done?]" in text


# ---- the loop: tagged, asked after a change of place, taken off, gone ----------------


class RoomsGame(CorridorGame):
    """The corridor, with a door: from x=2 on the player is in another place. No text goes by."""

    def __init__(self, length=20):
        super().__init__(length, seen_text=())

    def observe(self):
        place = "Corridor" if self.x < 2 else "Room"
        return dataclasses.replace(super().observe(), location=place, facts_text=f"Location: {place}\nPosition: x={self.x}")


def test_a_goal_is_tagged_asked_about_after_a_change_of_place_and_taken_off_by_done(tmp_path):
    turns = [
        kb_reply(goals=["Go through the door at (2,0)"]),        # turn 1: x 0 -> 1, still in the corridor
        kb_reply(),                                               # turn 2: x 1 -> 2, into the room
        kb_reply(done=["Go through the door at (2,0)"]),         # turn 3: the model says it is finished
        kb_reply(),                                               # turn 4
    ]
    _, _, model, trial = kb_run(tmp_path, turns, reflection=False, budget=4, game=RoomsGame())
    prompts = [last_user_text(c) for c in model.of("turn")]
    assert "1. Go through the door at (2,0)  [written turn 1, while in Corridor]\n\n" in prompts[1]   # no line: same place
    assert ("1. Go through the door at (2,0)  [written turn 1, while in Corridor]\n" + GOALS_DONE_LINE) in prompts[2]
    assert "## Your goals\n(none)" in prompts[3] and "Go through the door" not in prompts[3]
    assert "Goals you set aside" not in prompts[3]
    recs = records(trial)
    assert recs[2].extra["place_changed"] is True and "place_changed" not in recs[1].extra
    [change] = recs[2].extra["knowledge"]["changes"]
    assert (change["kind"], change["reason"], change["new"]) == ("goals", "done", [])
    saved = json.loads(trial.knowledge_path.read_text())
    assert saved["goals"] == [] and "set_aside" not in saved and "goals_written" not in saved


def test_the_loop_logs_stale_goals_and_the_prompt_asks(tmp_path):
    turns = [kb_reply(goals=["Reach the end"]), kb_reply()]
    _, _, model, trial = kb_run(tmp_path, turns, reflection=False, budget=4, prompt={"goal_stale_turns": 2})
    recs = records(trial)
    assert [r.extra.get("stale_goals") for r in recs] == [None, None, ["Reach the end"], ["Reach the end"]]
    assert "1. Reach the end  [written turn 1, while in Corridor, 2 turns ago, still not done?]" in last_user_text(model.of("turn")[2])


def test_a_reflection_can_finish_a_goal(tmp_path):
    turns = [kb_reply(goals=["Reach the end"])] + [kb_reply()] * 3
    reflections = [json.dumps({"reasoning": "That is done.", "done": ["Reach the end"]})]
    _, _, model, trial = kb_run(tmp_path, turns, reflections, budget=4, prompt={"reflection_interval": 2})
    [first] = model.of("reflection")
    text = last_user_text(first)
    assert "1. Reach the end  [written turn 1, while in Corridor, 1 turn ago]" in text
    info = next(r.extra["reflection"] for r in records(trial) if "reflection" in r.extra)
    assert [(c["kind"], c["reason"], c["new"]) for c in info["changes"]] == [("goals", "done", [])]
    assert "Reach the end" not in last_user_text(model.of("turn")[-1])


def test_goal_stale_turns_is_validated_with_a_default_of_zero():
    assert PromptConfig().goal_stale_turns == 0 and PromptConfig(goal_stale_turns=60).goal_stale_turns == 60
    with pytest.raises(ConfigError):
        PromptConfig(goal_stale_turns=-1)


# ---- 4. a write with numbers the facts do not have ------------------------------------


FACTS = ("Location: Pallet Town - Professor Oak's Lab\nPosition: x=6, y=12, facing up\nMoney: 3000\n"
         "Party:\n1. Charmeleon Lv 18, HP 40/55, Scratch 0/35, Growl 35/40, Ember 0/25, Metal Claw 6/35")


def test_unshown_numbers():
    assert unshown_numbers("Professor Oak's Lab is located at (16,13) in Pallet Town.", FACTS) == ["(16,13)", "16", "13"]
    assert unshown_numbers("The exit is at x=6, y=12.", FACTS) == []                     # the position shown
    assert unshown_numbers("The exit is at (12,6).", FACTS) == ["(12,6)"]               # not that pair
    assert unshown_numbers("Charmeleon Lv18, HP 40/55, Growl (36/40).", FACTS) == []      # one stale number of five
    assert unshown_numbers("HP 13/35.", FACTS) == []                                      # a slash is not a coordinate
    assert unshown_numbers("No numbers here.", FACTS) == []


def test_a_note_with_a_coordinate_not_shown_is_kept_and_status_copies_are_still_refused():
    k = KnowledgeBase(restate_share=0.5)
    changes = k.apply_place("Pallet Town - Professor Oak's Lab", "Professor Oak's Lab is located at (16,13) in Pallet Town.", 59,
                           shown=FACTS)
    assert [c.kind for c in changes] == ["place_added"]
    [c] = k.apply(None, [MemoryWrite("status", "Charmeleon Lv 18, HP 40/55, Growl 36/40.")], turn=60, shown=FACTS)
    assert (c.kind, c.reason) == ("refused", "restates")
    [c] = k.apply(None, [MemoryWrite("where", "I am in Professor Oak's Lab at x=6, y=12.")], turn=61, shown=FACTS)
    assert (c.kind, c.reason) == ("refused", "restates")


# ---- 5. a walk with a button -----------------------------------------------------------


def test_a_walk_item_with_a_button_is_the_walk_then_the_press():
    text = json.dumps({"reasoning": "talk", "actions": [{"walk_to": [3, 11], "button": "A"}, {"button": "B"}]})
    p = parse_reply(text, pathfinder=True)
    assert p.presses == (WalkTo(3, 11), Press(Button.A, 1), Press(Button.B, 1)) and p.split_items == (1,)
    p = parse_reply(json.dumps({"reasoning": "r", "actions": [{"go_to": "Inn", "button": "A", "count": 2}]}), pathfinder=True)
    assert p.presses == (GoTo("Inn"), Press(Button.A, 2)) and p.split_items == (1,)
    assert parse_reply(json.dumps({"reasoning": "r", "actions": [{"walk_to": [1, 2]}]}), pathfinder=True).split_items == ()
    for bad in ({"walk_to": [1, 2], "count": 2}, {"walk_to": [1, 2], "go_to": "Inn"}, {"walk_to": [1, 2], "button": "A", "x": 1}):
        with pytest.raises(InvalidReply) as e:
            parse_reply(json.dumps({"reasoning": "r", "actions": [bad]}), pathfinder=True)
        assert e.value.reason == "extra_field"
    with pytest.raises(InvalidReply) as e:   # without the pathfinder nothing changes
        parse_reply(text)
    assert e.value.reason == "extra_field"
    # 11 presses and a walk with a button: the press goes past 12 and is cut whole
    over = json.dumps({"reasoning": "r", "actions": [{"button": "RIGHT", "count": 11}, {"walk_to": [1, 2], "button": "A"}]})
    p = parse_reply(over, pathfinder=True)
    assert p.presses == (Press(Button.RIGHT, 11), WalkTo(1, 2)) and p.presses_cut == (13, 12)


def test_the_loop_logs_the_split_and_replays_it(tmp_path):
    data = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 4}, "help": {"pathfinder": True}}
    config = parse_config(data, base_dir=tmp_path)
    game = WalkGame(60)
    first = json.dumps({"reasoning": "talk", "actions": [{"walk_to": [3, 0], "button": "A", "count": 2}]})
    model = ScriptedModel([first, json.dumps({"reasoning": "go", "actions": [{"button": "RIGHT"}]})])
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, 2)
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    recs = read_trial(trial.turns_path.parent).records
    assert recs[0].actions == (WalkTo(3, 0), Press(Button.A, 2)) and recs[0].presses_requested == 3
    assert recs[0].extra["actions_split"] == [1] and recs[0].invalid_reason is None and not recs[0].attempts
    replayed = replay_trial(trial.turns_path.parent, WalkGame(60), scenario, idle_frames=30)
    assert replayed.reproduced, replayed.describe()


# ---- WP4.10: what a goal is about, and tags the model copies back ---------------------


class PlacesGame(RoomsGame):
    """The rooms, with an adapter that knows one sign: "(5,14)" in a text points at the Corridor."""

    def __init__(self):
        super().__init__()
        self.asked: list[str] = []

    def place_of(self, text):
        self.asked.append(text)
        return "Corridor" if "(5,14)" in text else None


class BrokenPlacesGame(RoomsGame):
    def place_of(self, text):
        raise RuntimeError("the adapter's memory is not ready")


def test_a_goal_about_another_place_is_tagged_with_that_place(tmp_path):
    turns = [kb_reply(), kb_reply(),                                        # turns 1-2: into the room (x=2)
             kb_reply(goals=["Read the sign at (5,14)", "Talk to the man"]),  # turn 3: written in the Room
             kb_reply()]
    _, game, model, trial = kb_run(tmp_path, turns, reflection=False, budget=4, game=PlacesGame())
    shown = last_user_text(model.of("turn")[3])
    assert "1. Read the sign at (5,14)  [in Corridor; written turn 3]\n" in shown
    assert "2. Talk to the man  [written turn 3, while in Room]" in shown
    assert game.asked == ["Read the sign at (5,14)", "Talk to the man"]       # asked once, when first written
    saved = json.loads(trial.knowledge_path.read_text())["goals_written"]
    assert saved["Read the sign at (5,14)"] == {"turn": 3, "place": "Room", "about": "Corridor"}
    assert "about" not in saved["Talk to the man"]


def test_an_adapter_without_place_of_or_with_a_broken_one_gives_the_written_while_tag(tmp_path):
    for game in (RoomsGame(), BrokenPlacesGame()):
        turns = [kb_reply(goals=["Read the sign at (5,14)"]), kb_reply()]
        _, _, model, _ = kb_run(tmp_path / type(game).__name__, turns, reflection=False, budget=2, game=game)
        assert "1. Read the sign at (5,14)  [written turn 1, while in Corridor]" in last_user_text(model.of("turn")[1])


def test_old_stamps_without_about_load_and_a_rewording_asks_again():
    k = KnowledgeBase()
    k.apply(["Read the sign at (5,14) in town"], [], turn=3, place="House", about=lambda t: None)
    k.apply(["Read the sign at (5,14) in the town"], [], turn=9, place="Town", about=lambda t: "Town")
    assert k.goal_stamp("Read the sign at (5,14) in the town") == GoalStamp(3, "House", "Town")


def test_tags_copied_back_into_goals_are_stripped_and_the_goal_keeps_its_stamp(tmp_path):
    old_tag = " (written in Pallet Town - Player's House 1F, turn 44)"
    turns = [
        kb_reply(goals=["Talk to Oak"], side_goals=["Talk to the woman at (5,15)"]),
        # turn 2: the goals sent back with every kind of tag, doubled, one of them cut short
        kb_reply(goals=["Talk to Oak  [written turn 1, while in Corridor]  [written turn 1, while in Corridor]",
                        "Talk to Oak (written in Corridor, turn 1: 61 turns ago, still not done?)"],
                 side_goals=["Talk to the woman at (5,15)" + old_tag * 2 + " (written in Pallet To"]),
        kb_reply(done=["Talk to Oak (written on turn 1: 2 turns ago)"]),
    ]
    data = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 4},
            "help": {"notes": False, "knowledge_base": True, "side_goals": True}}
    config = parse_config(data, base_dir=tmp_path)
    from tests.test_knowledge_loop import RoutingModel
    model = RoutingModel(turns)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    run_trial(config, CorridorGame(20), model, trial, Scenario("c", "walk", tmp_path / "none.state", None, 3),
              seed=11, idle_frames=30, sleep=lambda s: None)
    recs = records(trial)
    assert not [c for c in recs[1].extra["knowledge"]["changes"] if c["kind"] in ("goals", "side_goals")]  # nothing changed
    third = last_user_text(model.of("turn")[2])
    assert "1. Talk to Oak  [written turn 1, while in Corridor]\n" in third and "(written" not in third
    assert "- Talk to the woman at (5,15)  [written turn 1, while in Corridor]" in third
    saved = json.loads(trial.knowledge_path.read_text())
    assert saved["goals"] == [] and saved["side_goals"] == ["Talk to the woman at (5,15)"]   # done found the bare goal


def test_goals_with_tags_in_an_older_knowledge_json_are_cleaned_on_load(tmp_path):
    tag = " (written in Pallet Town, turn 3: 94 turns ago, still not done?)"
    path = tmp_path / "knowledge.json"
    path.write_text(json.dumps({
        "v": 1, "goals": ["Talk to Oak" + tag + tag.replace("94", "95"), "Talk to Oak" + tag], "entries": [],
        "side_goals": ["Read the sign  [set aside on turn 4]"],
        "goals_written": {"Talk to Oak" + tag + tag.replace("94", "95"): {"turn": 3, "place": "Pallet Town"}},
    }))
    k = KnowledgeBase.load(path)
    assert k.goals == ("Talk to Oak",) and k.side_goals == ("Read the sign",)
    assert k.goal_stamp("Talk to Oak") == GoalStamp(3, "Pallet Town")


def test_the_goals_rule_says_the_bracketed_part_is_added():
    assert ("The part in square brackets after a goal is added for you; do not write it."
            in rules_text(False, knowledge=True))
