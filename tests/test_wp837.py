"""WP8.37: an intent that survives interruptions (the opt-in switch ``intent``).

Evidence: the user's live Qwen 4 35B game of Dec 6, 2026 (runs/20261206-190256_*). The operator hinted "you need
to catch more pokemon!" at T8060 (shown on three prompts); the model walked north into Route 6 to catch on T8061
and T8062, and on T8063, the hint gone and nothing new on screen, reasoned "I'm on Route 6 and need to get to
Vermilion City west part to find the Gym" and walked 20 steps back. Fake game and scripted models; no ROM, no
server. The last test rebuilds T8063's logged prompt with the step the model would have been shown had it sent
one at T8060 (``tests/fixtures/wp837/``; the result is the snapshot ``wp837_t8063.txt``)."""
import dataclasses
import json
from pathlib import Path

import pytest

from harness.core.config import ConfigError, HelpConfig, PromptConfig, parse_config
from harness.core.intent import STEP_TITLE, StepInput, StepKeeper, parse_step, step_line
from harness.core.interfaces import Scenario
from harness.core.loop import Operator, run_trial
from harness.core.memory import KnowledgeBase
from harness.core.operator import write_command
from harness.core.prompt import _EXAMPLE_GOALS, _EXAMPLE_STEP, _FIELD_STEP, _knowledge_sections, rules_text
from harness.core.reply import InvalidReply, parse_reflection, parse_reply, reflection_schema, reply_schema
from harness.core.runlog import RunLog, read_trial
from tests.test_knowledge_loop import REFLECT_OK, RoutingModel
from tests.test_loop import CorridorGame, last_user_text
from tests.test_prompt import build, check_snapshot, make_config, observation

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "wp837"
PINNED = ["Catch a new pokemon", "catch pokemon until you have a full party", "Catch an oddish"]
GYM = ["Explore Vermilion City west part to find the Gym", "Battle Lt. Surge in Vermilion City Gym"]


def reply(actions=None, **fields):
    body = {"reasoning": "go", "actions": actions or [{"button": "RIGHT"}]}
    body.update(fields)
    return json.dumps(body)


STEP = {"goal": 1, "do": "Walk to the end of the corridor", "until": "the corridor ends", "status": "new"}


class ScreenGame(CorridorGame):
    """The corridor, with something on screen after given acts: ``screens[n]`` is ``(episode, dialog)`` for the
    observations after the n-th act (0: before the first)."""

    def __init__(self, screens=None, reflect_on=(), **kw):
        super().__init__(length=kw.pop("length", 40), **kw)
        self.screens = dict(screens or {})
        self.reflect_on = set(reflect_on)
        self.acts = 0

    def observe(self):
        episode, dialog = self.screens.get(self.acts, (None, None))
        return dataclasses.replace(super().observe(), episode=episode, dialog_text=dialog)

    def act(self, presses, *, auto_advance_text=False):
        result = super().act(presses, auto_advance_text=auto_advance_text)
        self.acts += 1
        return dataclasses.replace(result, reflect="a battle ended") if self.acts in self.reflect_on else result


def step_run(tmp_path, turns, *, game=None, budget=4, intent=True, prompt=None, reflections=(REFLECT_OK,),
             reflection=False, operator=None, knowledge=None):
    help_ = {"notes": False, "knowledge_base": True, "reflection": reflection, "intent": intent}
    data = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 2}, "help": help_,
            "prompt": prompt or {}}
    config = parse_config(data, base_dir=tmp_path)
    game = game or ScreenGame()
    model = RoutingModel(turns, reflections)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    if knowledge is not None:   # the memory a resumed trial starts with
        knowledge.save(trial.knowledge_path)
    op = operator(trial, game) if operator else None
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, budget)
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None, operator=op)
    return game, model, trial


def prompts(model):
    return [last_user_text(c) for c in model.of("turn")]


def step_section(text):
    head = f"## {STEP_TITLE}\n"
    return text.split(head, 1)[1].split("\n\n", 1)[0] if head in text else None


def records(trial):
    return read_trial(trial.turns_path.parent).records


# ---- reading the field ------------------------------------------------------------------------


def test_parse_step_is_lenient():
    assert parse_step(None) == (None, None)
    step, problem = parse_step("Walk north to the grass")
    assert (step.do, step.goal, step.status, problem) == ("Walk north to the grass", None, None, None)
    step, _ = parse_step({"goal": "goal 2", "do": " Talk  to\nthe man ", "until": "he answers", "status": "NEW"})
    assert (step.goal, step.do, step.until, step.status) == (2, "Talk to the man", "he answers", "new")
    step, _ = parse_step({"goal": "Catch a new pokemon", "status": "done"})
    assert (step.goal, step.status, step.do) == ("Catch a new pokemon", "done", None)
    step, problem = parse_step({"do": "x", "status": "finished"})
    assert step.status is None and "must be one of" in problem
    assert parse_step({"until": None})[0] is None and "no \"do\"" in parse_step({"until": None})[1]
    assert parse_step(["a list"])[0] is None and "must be an object" in parse_step(["a list"])[1]
    assert parse_step({"goal": True, "do": "x"})[0].goal is None


def test_the_field_is_parsed_only_with_the_switch():
    text = reply(step=STEP)
    with pytest.raises(InvalidReply) as error:
        parse_reply(text, knowledge=True)
    assert error.value.reason == "extra_field"
    parsed = parse_reply(text, knowledge=True, intent=True)
    assert parsed.step.do == STEP["do"] and parsed.step.goal == 1 and parsed.step_problem is None
    assert parse_reply(reply(step=7), knowledge=True, intent=True).step_problem   # never invalid
    assert parse_reflection(json.dumps({"reasoning": "r", "step": "Go"}), intent=True).step.do == "Go"
    with pytest.raises(InvalidReply):
        parse_reflection(json.dumps({"reasoning": "r", "step": "Go"}))
    assert "step" not in reply_schema(knowledge=True)["properties"]
    assert "step" in reply_schema(knowledge=True, intent=True)["properties"]
    assert list(reply_schema(knowledge=True)["properties"]) == [
        p for p in reply_schema(knowledge=True, intent=True)["properties"] if p != "step"]
    assert "step" in reflection_schema(intent=True)["properties"] and "step" not in reflection_schema()["properties"]


def test_config_needs_the_knowledge_base_and_is_in_no_preset(tmp_path):
    for preset in ("pixels_only", "baseline", "full", "text_only"):
        assert HelpConfig(preset=preset).intent is False
    with pytest.raises(ConfigError, match="help.intent needs help.knowledge_base"):
        HelpConfig(preset="baseline", intent=True)
    assert PromptConfig().step_turns == 30
    with pytest.raises(ConfigError):
        PromptConfig(step_turns=-1)


# ---- the default is byte-identical -------------------------------------------------------------


def test_off_the_rules_and_the_prompt_are_as_before(tmp_path):
    config = make_config(knowledge_base=True, notes=False)
    kb = KnowledgeBase()
    kb.apply(["Reach the end"], [], turn=1)
    plain = build(config, tmp_path, knowledge=kb, turn=3)
    with_text = build(config, tmp_path, knowledge=kb, turn=3, step_text="Your current step (set turn 1): \"x\".")
    assert plain.text == with_text.text and STEP_TITLE not in plain.text and '"step"' not in plain.text
    on = make_config(knowledge_base=True, notes=False, intent=True)
    shown = build(on, tmp_path, knowledge=kb, turn=3, step_text="Your current step (set turn 1): \"x\".")
    assert f"## {STEP_TITLE}\n" in shown.text and '- "step": optional.' in shown.text
    names = [n for n, _ in shown.sections]
    assert names[names.index("goals") + 1] == "step"
    assert rules_text(False, knowledge=True) == rules_text(False, knowledge=True, intent=False)
    assert rules_text(False, intent=True) == rules_text(False)   # nothing without the knowledge base


def test_a_run_without_the_switch_plays_and_logs_as_before(tmp_path):
    turns = [reply(goals=["Reach the end"]), reply(), reply()]
    _, off, off_trial = step_run(tmp_path / "off", turns, intent=False, budget=3)
    assert all("step" not in r.extra for r in records(off_trial))
    assert "step" not in json.loads(off_trial.knowledge_path.read_text())
    _, on, _ = step_run(tmp_path / "on", turns, intent=True, budget=3)
    # with the switch the rules differ; the user messages are the same while no step was ever sent
    assert [last_user_text(c) for c in off.of("turn")] == [last_user_text(c) for c in on.of("turn")]


# ---- setting, continuing, ending ----------------------------------------------------------------


def test_a_step_is_set_shown_after_the_goals_and_kept(tmp_path):
    turns = [reply(goals=["Reach the end", "Find the key"], step=STEP), reply(), reply(step={"status": "continue"}),
             reply()]
    _, model, trial = step_run(tmp_path, turns)
    p = prompts(model)
    assert step_section(p[0]) is None
    assert step_section(p[1]) == ('Your current step (set turn 1, 1 turn ago, for goal 1 "Reach the end"): '
                                  '"Walk to the end of the corridor". Done when: "the corridor ends". Keep doing it, '
                                  'or send "step" with status done, blocked or drop.')
    assert p[1].index("## Your goals") < p[1].index(f"## {STEP_TITLE}") < p[1].index("## What you know")
    assert "3 turns ago" in step_section(p[3])
    recs = records(trial)
    assert [c["kind"] for c in recs[0].extra["step"]["changes"]] == ["set"]
    assert recs[1].extra["step"]["active"]["do"] == STEP["do"] and recs[1].extra["step"]["age"] == 1
    assert recs[2].extra["step"]["changes"] == [{"kind": "continued", "turn": 3}]
    assert json.loads(trial.knowledge_path.read_text())["step"]["active"]["do"] == STEP["do"]
    assert KnowledgeBase.load(trial.knowledge_path).goals == ("Reach the end", "Find the key")   # goals untouched


def test_a_plain_string_is_a_new_step_for_goal_1_and_the_same_text_is_no_restart(tmp_path):
    turns = [reply(goals=["Reach the end"], step="Walk right"), reply(), reply(step="walk RIGHT."), reply()]
    _, model, trial = step_run(tmp_path, turns)
    assert 'for goal 1 "Reach the end"): "Walk right".' in step_section(prompts(model)[1])
    assert "(set turn 1, 3 turns ago" in step_section(prompts(model)[3])   # the same step again: not restarted
    assert records(trial)[2].extra["step"]["changes"] == [{"kind": "continued", "turn": 3}]


def test_a_new_step_replaces_the_old_one(tmp_path):
    turns = [reply(goals=["Reach the end"], step=STEP), reply(step={"do": "Count the tiles", "status": "new"}), reply()]
    _, model, trial = step_run(tmp_path, turns, budget=3)
    assert '"Count the tiles"' in step_section(prompts(model)[2]) and "set turn 2" in step_section(prompts(model)[2])
    kinds = [c["kind"] for c in records(trial)[1].extra["step"]["changes"]]
    assert kinds == ["ended", "set"] and records(trial)[1].extra["step"]["changes"][0]["status"] == "replaced"


@pytest.mark.parametrize("status", ["done", "blocked", "drop"])
def test_done_blocked_and_drop_end_the_step(tmp_path, status):
    turns = [reply(goals=["Reach the end"], step=STEP), reply(step={"status": status}), reply()]
    _, model, trial = step_run(tmp_path, turns, budget=3)
    assert step_section(prompts(model)[2]) is None
    [change] = records(trial)[1].extra["step"]["changes"]
    assert change["kind"] == "ended" and change["status"] == status
    assert json.loads(trial.knowledge_path.read_text())["step"]["last"]["status"] == status
    assert KnowledgeBase.load(trial.knowledge_path).goals == ("Reach the end",)   # the harness never finishes a goal


def test_ending_a_step_that_is_not_there_is_told(tmp_path):
    turns = [reply(goals=["Reach the end"], step={"status": "done"}), reply()]
    _, model, _ = step_run(tmp_path, turns, budget=2)
    assert "you had no current step" in prompts(model)[1]


# ---- interruptions -----------------------------------------------------------------------------


def test_a_battle_does_not_end_it_and_after_it_the_line_says_back_to_your_step(tmp_path):
    game = ScreenGame({2: ("battle 1", "FIGHT  BAG"), 3: ("battle 1", "Wild thing fainted!")})
    turns = [reply(goals=["Reach the end"], step=STEP), reply(), reply(), reply(), reply(), reply()]
    _, model, trial = step_run(tmp_path, turns, game=game, budget=6)
    p = prompts(model)
    assert step_section(p[2]).startswith("Your current step (set turn 1, 2 turns ago")   # shown in the battle too
    assert step_section(p[4]).startswith('Back to your step, now that battle 1 is over (set turn 1, 4 turns ago, '
                                         'for goal 1 "Reach the end"): "Walk to the end of the corridor".')
    assert step_section(p[5]).startswith("Your current step (set turn 1, 5 turns ago")   # once only
    recs = records(trial)
    assert recs[4].extra["step"]["changes"] == [{"kind": "back", "turn": 5, "reason": "battle 1 is over"}]
    # the battle's turns are not counted on the expiry clock
    assert [r.extra["step"]["active"]["shown"] for r in recs[1:]] == [1, 1, 1, 2, 3]


def test_a_dialog_closing_is_an_interruption_too(tmp_path):
    game = ScreenGame({2: (None, "Hello there! Welcome.")})
    turns = [reply(goals=["Reach the end"], step=STEP), reply(), reply(), reply()]
    _, model, _ = step_run(tmp_path, turns, game=game)
    assert step_section(prompts(model)[3]).startswith("Back to your step, now that the text on screen has closed ")


def test_the_end_of_a_hint_brings_the_step_back(tmp_path):
    def hint(trial, game):
        op = Operator(trial)
        write_command(op.dir, "hint", "go right")
        return op

    turns = [reply(goals=["Reach the end"], step=STEP), reply(), reply(), reply()]
    _, model, trial = step_run(tmp_path, turns, operator=hint, prompt={"hint_turns": 2})
    p = prompts(model)
    assert "## Hint from a human" in p[1] and "## Hint from a human" not in p[2]
    assert step_section(p[1]).startswith("Your current step")
    assert step_section(p[2]).startswith("Back to your step, now that the hint from the person running this game "
                                         "has ended (set turn 1, 2 turns ago")


def test_a_place_change_or_a_menu_alone_does_not_end_it(tmp_path):
    # a menu is text on screen: the step stays through it; walking (another tile, another place) never ends it
    game = ScreenGame({1: (None, "> ITEMS\n  EXIT")})
    turns = [reply(goals=["Reach the end"], step=STEP)] + [reply()] * 4
    _, model, _ = step_run(tmp_path, turns, game=game, budget=5)
    assert all(step_section(p) for p in prompts(model)[1:])


# ---- running out --------------------------------------------------------------------------------


def test_it_runs_out_after_step_turns_free_turns_and_says_so_once(tmp_path):
    turns = [reply(goals=["Reach the end"], step=STEP)] + [reply()] * 6
    _, model, trial = step_run(tmp_path, turns, budget=7, prompt={"step_turns": 3})
    p = prompts(model)
    assert all(step_section(x).startswith("Your current step") for x in p[1:4])
    assert step_section(p[4]) == ('Your step from turn 1, "Walk to the end of the corridor", has run 3 turns without '
                                  'being done; set a new one or say it is blocked.')
    assert step_section(p[5]) is None and step_section(p[6]) is None
    [change] = records(trial)[4].extra["step"]["changes"]
    assert change["kind"] == "ended" and change["status"] == "expired"


def test_blocked_after_it_ran_out_is_recorded_on_the_last_step(tmp_path):
    turns = [reply(goals=["Reach the end"], step=STEP), reply(), reply(step={"status": "blocked"}), reply()]
    _, model, trial = step_run(tmp_path, turns, prompt={"step_turns": 1})
    expired, said = records(trial)[2].extra["step"]["changes"]
    assert expired["status"] == "expired"
    assert said["kind"] == "said" and said["status"] == "blocked"
    assert "had no current step" not in prompts(model)[3]


# ---- goals, pinned goals ------------------------------------------------------------------------


def test_a_goal_taken_off_ends_its_step_and_the_model_is_told(tmp_path):
    turns = [reply(goals=["Reach the end", "Find the key"], step=STEP), reply(done=["Reach the end"]), reply()]
    _, model, trial = step_run(tmp_path, turns, budget=3)
    p = prompts(model)
    assert step_section(p[2]) is None
    assert ('Your step "Walk to the end of the corridor" ended: the goal it served, "Reach the end", is no longer '
            'one of your goals.') in p[2]
    assert records(trial)[1].extra["step"]["changes"][-1]["reason"] == "goal_gone"


def test_a_reworded_goal_is_followed(tmp_path):
    turns = [reply(goals=["Reach the end of the corridor"], step=STEP),
             reply(goals=["Reach the far end of the corridor"]), reply()]
    _, model, _ = step_run(tmp_path, turns, budget=3)
    assert 'for goal 1 "Reach the far end of the corridor"' in step_section(prompts(model)[2])


def test_pinned_goals_are_never_touched_and_a_step_may_serve_one(tmp_path):
    def pin(trial, game):
        op = Operator(trial)
        write_command(op.dir, "pinned", "\n".join(PINNED))
        return op

    turns = [reply(goals=GYM, step={"goal": "Catch a new pokemon", "do": "Walk into the grass", "status": "new"}),
             reply(step={"status": "continue"}), reply(), reply()]
    _, model, trial = step_run(tmp_path, turns, operator=pin)
    k = KnowledgeBase.load(trial.knowledge_path)
    assert k.pinned == tuple(PINNED) and k.goals == tuple(GYM)
    assert ('for the goal "Catch a new pokemon" set by the person running this game): "Walk into the grass"'
            in step_section(prompts(model)[3]))
    # the model's copy of the pinned goal (WP8.30) is named by its number
    keeper = StepKeeper.from_kb(k)
    k.apply([*PINNED, *GYM], [], turn=5)
    keeper.reconcile(5)
    assert 'for goal 1 "Catch a new pokemon"' in keeper.prompt_text(6) and k.pinned == tuple(PINNED)


# ---- reflections, resumes -------------------------------------------------------------------------


def test_a_reflection_may_set_the_step(tmp_path):
    reflected = json.dumps({"reasoning": "r", "goals": ["Reach the end"],
                            "step": {"do": "Keep walking right", "until": "a wall", "status": "new"}})
    game = ScreenGame(reflect_on=(1,))
    turns = [reply(goals=["Reach the end"]), reply(), reply()]
    _, model, trial = step_run(tmp_path, turns, game=game, reflection=True, reflections=(reflected,), budget=3)
    reflection_prompt = last_user_text(model.of("reflection")[0])
    assert '- "step": optional.' in model.of("reflection")[0]["messages"][0]["content"]
    assert step_section(reflection_prompt) is None
    assert step_section(prompts(model)[1]).startswith('Your current step (set turn 1, 1 turn ago, for goal 1 "Reach the '
                                                      'end"): "Keep walking right". Done when: "a wall".')
    assert records(trial)[0].extra["reflection"]["step"][0]["kind"] == "set"


def test_the_step_is_in_every_checkpoint_and_a_resume_shows_it(tmp_path):
    turns = [reply(goals=["Reach the end"], step=STEP), reply(), reply(), reply()]
    _, _, trial = step_run(tmp_path / "first", turns)
    sidecar = trial.path / "checkpoints" / "turn_000002.state.knowledge.json"
    saved = json.loads(sidecar.read_text())
    assert saved["step"]["active"]["do"] == STEP["do"] and saved["step"]["active"]["turn"] == 1
    # a trial that starts from that memory shows the step on its first prompt
    _, model, _ = step_run(tmp_path / "resumed", [reply()], knowledge=KnowledgeBase.load(sidecar), budget=1)
    assert step_section(prompts(model)[0]).startswith('Your current step (set turn 1, this turn, for goal 1 "Reach')


def test_the_keeper_round_trips_through_the_knowledge_file(tmp_path):
    kb = KnowledgeBase(path=tmp_path / "k.json")
    kb.apply(["A goal"], [], turn=1)
    keeper = StepKeeper.from_kb(kb, 30)
    keeper.apply(StepInput(do="Do a thing", until="it is done"), 1)
    keeper.observe(2, episode="battle 4", dialog=None)
    again = StepKeeper.from_kb(KnowledgeBase.load(tmp_path / "k.json"), 30)
    assert again.step == keeper.step and again.away == {"episode": "battle 4", "dialog": False, "hints": []}
    assert again.observe(3, episode=None, dialog=None) == [{"kind": "back", "turn": 3, "reason": "battle 4 is over"}]


# ---- the T8060 to T8063 case ----------------------------------------------------------------------


def test_t8063_rebuilt_with_the_step_the_model_would_have_had(tmp_path):
    """T8063's logged prompt, with its goals section rebuilt by today's code (WP8.30 keeps the three catch goals
    first, as the T8060 reply listed them) and the step section the harness would have shown had the T8060 reply
    carried a step, scripted from its logged reasoning ("I need to catch more Pokemon. Route 6 is right above me
    ... Let me head there to find wild Pokemon to catch."). The hint was shown on T8060 to T8062 and is gone at
    T8063, so the line starts "Back to your step"."""
    logged = (FIXTURES / "t8063_prompt.txt").read_text(encoding="utf-8")
    kb = KnowledgeBase()
    kb.apply(GYM, [], turn=8025, place="Route 5")
    kb.apply(None, [], turn=8050, pinned=PINNED)
    keeper = StepKeeper.from_kb(kb, 30)
    hint = ["8060:you need to catch more pokemon!"]
    keeper.observe(8060, episode=None, dialog="", hints=hint)
    kb.apply([*PINNED, *GYM], [], turn=8060, place="Vermilion City")
    sent, _ = parse_step({"goal": 1, "do": "Walk north into Route 6's grass and catch a wild Pokemon",
                          "until": "a new Pokemon joins my party", "status": "new"})
    keeper.apply(sent, 8060, "Vermilion City")
    for turn in (8061, 8062):
        keeper.observe(turn, episode=None, dialog="", hints=hint)
        keeper.prompt_text(turn)
    keeper.observe(8063, episode=None, dialog="", hints=[])
    text = keeper.prompt_text(8063)
    assert text == ('Back to your step, now that the hint from the person running this game has ended (set turn 8060, '
                    '3 turns ago, for goal 1 "Catch a new pokemon"): "Walk north into Route 6\'s grass and catch a '
                    'wild Pokemon". Done when: "a new Pokemon joins my party". Keep doing it, or send "step" with '
                    'status done, blocked or drop.')
    goals = dict(_knowledge_sections(kb, "", 600, (), "What you know that matches now", side_goals=True,
                                     show_place=True, now=8063))["goals"]
    logged = logged.replace("If it is a door or stairs, you go", "If it is a door, stairs or an exit mat, you go", 1)   # WP7.79
    # the rules as the switch words them: the field after "next", and the learning example with a step
    field = '\n- "remember": optional.'
    assert logged.count(field) == 1 and logged.count(_EXAMPLE_GOALS) == 1
    logged = logged.replace(field, _FIELD_STEP + field, 1).replace(_EXAMPLE_GOALS, _EXAMPLE_GOALS + _EXAMPLE_STEP, 1)
    on = rules_text(False, knowledge=True, side_goals=True, pathfinder=True, facts=True, place_notes=True,
                    walk_around=True, commentary=True, next_field=True, menu_choice=True, auto_advance_text=True,
                    dialog_text=True, intent=True)
    assert on in logged   # the rules of the run's switches with intent on, word for word
    head, rest = logged.split("## Your goals\n", 1)
    rest = rest.split("\n\n", 1)[1]
    rebuilt = f"{head}{goals}\n\n## {STEP_TITLE}\n{text}\n\n{rest}"
    assert rebuilt.count("## Your goals") == 1 and "1. Catch a new pokemon  [written turn 8060" in rebuilt
    check_snapshot("wp837_t8063", rebuilt)
