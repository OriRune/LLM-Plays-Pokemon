"""WP8.17: the goal review. Under ``goal_review`` a reflection gives every goal and side goal a verdict
(keep, done, drop), a goal left without a usable one is asked about once more and then kept as
``unreviewed``, and a goal kept through ``prompt.goal_review_keeps`` reviews in a row with no progress is
kept again only with a new plan. Fake game and scripted models; no ROM, no emulator, no server."""
import json

import pytest

from harness.core.config import ConfigError, parse_config
from harness.core.interfaces import Scenario
from harness.core.loop import run_trial
from harness.core.memory import GOAL, SIDE, GoalReview, KnowledgeBase, Verdict, resolve_review
from harness.core.prompt import GoalReviewContext, reflection_rules_text, review_retry_text
from harness.core.reply import InvalidReply, parse_reflection, parse_review_reply, reflection_schema
from harness.core.runlog import RunLog, read_trial
from tests.test_knowledge import reflect, refl_config, sample_kb
from tests.test_knowledge_loop import ReflectingGame, RoutingModel, kb_reply
from tests.test_loop import RIGHT, last_user_text


def answer(review=None, **fields):
    body = {"reasoning": "I looked back."}
    if review is not None:
        body["review"] = review
    body.update(fields)
    return json.dumps(body)


def item(goal, verdict, because=None, **more):
    out = {"goal": goal, "verdict": verdict}
    if because is not None:
        out["because"] = because
    out.update(more)
    return out


def kb(goals=("Find the exit", "Talk to the guard"), side=()):
    k = KnowledgeBase()
    k.apply(list(goals), [], turn=2, place="Town A", side_goals=list(side) or None)
    return k


# ---- parsing -------------------------------------------------------------------------------


def test_review_items_are_read_with_their_labels_and_nothing_in_them_makes_the_reply_invalid():
    text = answer([item(1, "keep", "The exit is north."), item("goal 2", "Done"), item("B", "drop"),
                   item("Side goal c", "keep", "x"), item("Talk to the guard", "maybe"), "junk", item(True, "keep")])
    parsed = parse_reflection(text, side_goals=True, review=True)
    got = [(i.label, i.text, i.verdict, i.because, i.bad_verdict) for i in parsed.review]
    assert got == [("1", None, "keep", "The exit is north.", None), ("2", None, "done", None, None),
                   ("B", None, "drop", None, None), ("C", None, "keep", "x", None),
                   (None, "Talk to the guard", None, None, "maybe"), (None, None, "keep", None, None)]
    assert parse_reflection(answer("not a list"), review=True).review_problem.startswith("your review must be a list")


def test_without_the_switch_review_is_an_extra_field_and_goals_keep_their_limit():
    with pytest.raises(InvalidReply) as err:
        parse_reflection(answer([item(1, "keep", "x")]))
    assert err.value.reason == "extra_field"
    six = answer(goals=[f"goal {n}" for n in range(6)])
    with pytest.raises(InvalidReply):
        parse_reflection(six)
    assert len(parse_reflection(six, review=True).goals) == 6     # under review "goals" only adds; the base caps


def test_the_follow_up_answer_is_read_alone_or_as_a_bare_list():
    items, plan = parse_review_reply(json.dumps({"review": [item(2, "drop")], "next": "Try the west road."}))
    assert [(i.label, i.verdict) for i in items] == [("2", "drop")] and plan == "Try the west road."
    items, _ = parse_review_reply(json.dumps([item("A", "done")]))
    assert items[0].label == "A"
    items, _ = parse_review_reply('Sure: {"review": [{"goal": 1, "verdict": "keep", "because": "x"}]}', rescue=True)
    assert items[0].verdict == "keep"
    for bad in ("no json", json.dumps({"reasoning": "x"})):
        with pytest.raises(InvalidReply):
            parse_review_reply(bad)


def test_schema_adds_review_only_with_the_switch():
    assert "review" not in reflection_schema()["properties"]
    schema = reflection_schema(review=True)
    assert list(schema["properties"])[:2] == ["reasoning", "review"]
    assert schema["properties"]["goals"]["maxItems"] == 10


# ---- resolving -----------------------------------------------------------------------------


def targets(k, side=True):
    return k.review_targets(side)


def test_each_goal_is_matched_by_label_or_text_and_problems_are_named():
    k = kb(side=["Read the sign"])
    items = parse_reflection(answer([item(1, "keep"), item("Talk to the guard", "drop"), item("Z", "done"),
                                     item(2, "done", "again")]), review=True).review
    answers, problems, stray = resolve_review(items, targets(k))
    assert answers == {(GOAL, "Talk to the guard"): Verdict(GOAL, "2", "Talk to the guard", "drop", by="reply",
                                                             raw=items[1].raw)}
    assert problems[(GOAL, "Find the exit")][0] == "no_reason"                # a keep says why
    assert problems[(SIDE, "Read the sign")] == ("no_verdict", None)
    assert [s["why"] for s in stray] == ["names no goal", "a second item for the same goal"]
    bad = parse_reflection(answer([item(1, "postpone", "x")]), review=True).review
    assert resolve_review(bad, targets(k))[1][(GOAL, "Find the exit")][0] == "bad_verdict"


def test_at_the_limit_a_keep_needs_a_new_plan():
    k = kb()
    key = (GOAL, "Find the exit")
    plans = {key: "Walk north to the gate."}

    def keep(**more):
        items = parse_reflection(answer([item(1, "keep", "Still there.", **more)]), review=True).review
        return resolve_review(items, targets(k)[:1], at_limit={key}, plans=plans, top_next=more.pop("top", None))

    assert keep()[1][key][0] == "no_new_next"
    assert keep(next="Walk north to the gate")[1][key][0] == "no_new_next"          # the same plan again
    answers, problems, _ = keep(next="Ask the woman in the shop about another way out.")
    assert not problems and answers[key].plan == "Ask the woman in the shop about another way out."
    items = parse_reflection(answer([item(1, "keep", "x")], next="Try the west road."), review=True).review
    answers, _, _ = resolve_review(items, targets(k)[:1], at_limit={key}, plans=plans, top_next="Try the west road.")
    assert answers[key].plan == "Try the west road."                                 # the reply's own next counts
    # done and drop need nothing at the limit
    items = parse_reflection(answer([item(1, "drop")]), review=True).review
    assert resolve_review(items, targets(k)[:1], at_limit={key}, plans=plans)[0][key].verdict == "drop"


# ---- the knowledge base --------------------------------------------------------------------


def v(k, label, verdict, kind=GOAL, **more):
    goal = dict((lb, g) for kd, lb, g in k.review_targets(True) if kd == kind)[label]
    return Verdict(kind, label, goal, verdict, **more)


def test_keep_done_drop_and_the_counts(tmp_path):
    k = kb(goals=("Find the exit", "Talk to the guard", "Read the map"))
    k.path = tmp_path / "knowledge.json"
    changes, ignored = k.apply_review([v(k, "1", "keep", because="x"), v(k, "2", "done"), v(k, "3", "drop")],
                                      10, progressed=False)
    assert k.goals == ("Find the exit",) and [a.text for a in k.set_aside] == ["Read the map"]   # done: not set aside
    assert {(c.kind, c.reason) for c in changes} == {("goals", "review"), ("set_aside", "review")}
    assert k.goal_review(GOAL, "Find the exit") == GoalReview(1, 1, 10, None, None)
    k.apply_review([v(k, "1", "keep", plan="Go west.")], 20, progressed=False)
    k.apply_review([v(k, "1", "unreviewed", why="no_verdict")], 30, progressed=False)   # not answering counts
    assert k.goal_review(GOAL, "Find the exit") == GoalReview(3, 3, 10, "Go west.", 20)
    assert k.at_review_limit(GOAL, "Find the exit", 3, progressed=False)
    assert not k.at_review_limit(GOAL, "Find the exit", 3, progressed=True)
    assert not k.at_review_limit(GOAL, "Find the exit", 0, progressed=False)          # 0: no limit
    k.apply_review([v(k, "1", "keep")], 40, progressed=True)                            # progress starts the streak again
    assert k.goal_review(GOAL, "Find the exit") == GoalReview(4, 1, 10, "Go west.", 20)
    saved = json.loads(k.path.read_text())
    assert saved["goals_reviewed"] == {"Find the exit": {"kept": 4, "streak": 1, "first": 10, "plan": "Go west.",
                                                         "plan_turn": 20, "since": 40}}
    again = KnowledgeBase.load(k.path)
    assert again.goal_review(GOAL, "Find the exit") == GoalReview(4, 1, 10, "Go west.", 20)


def test_goals_only_add_and_a_rewording_of_a_dropped_goal_keeps_its_count():
    k = kb()
    k.apply_review([v(k, "1", "keep", because="x"), v(k, "2", "keep", because="y")], 10, progressed=False)
    changes, ignored = k.apply_review(
        [v(k, "1", "keep", because="x"), v(k, "2", "drop")], 20, progressed=False,
        add_goals=["Find the exit", "Find the exit of the town", "Talk to the guard at the gate", "Buy bread"])
    assert k.goals == ("Find the exit", "Talk to the guard at the gate", "Buy bread")
    assert ignored == [{"goal": "Find the exit", "why": "already_held", "as": "goal 1"},
                       {"goal": "Find the exit of the town", "why": "already_held", "as": "goal 1"}]
    # the dropped goal written again in other words: its stamp and count go with it, and it is not set aside
    assert k.goal_review(GOAL, "Talk to the guard at the gate").kept == 2
    assert k.goal_stamp("Talk to the guard at the gate").turn == 2
    assert k.goal_review(GOAL, "Buy bread") is None and not k.set_aside
    full = kb(goals=[f"Goal number {w}" for w in ("one", "two", "three", "four", "five")])
    _, ignored = full.apply_review([], 5, progressed=False, add_goals=["Something else entirely"])
    assert ignored == [{"goal": "Something else entirely", "why": "full"}]


def test_side_goals_are_reviewed_and_pinned_goals_never():
    k = kb(side=["Read the sign", "Try the green door"])
    k.apply(None, [], turn=3, pinned=["Catch a bird"])
    assert [(kd, lb) for kd, lb, _ in k.review_targets(True)] == [(GOAL, "1"), (GOAL, "2"), (SIDE, "A"), (SIDE, "B")]
    assert all(g != "Catch a bird" for _, _, g in k.review_targets(True))
    assert [lb for _, lb, _ in k.review_targets(False)] == ["1", "2"]
    k.apply_review([v(k, "A", "done", kind=SIDE), v(k, "B", "drop", kind=SIDE)], 9, progressed=False,
                   add_side=["Look behind the well"], add_goals=["Catch a bird"])
    assert k.side_goals == ("Look behind the well",) and [a.text for a in k.set_aside] == ["Try the green door"]
    # WP8.30: the model's copy of a pinned goal stays in its goals (it was ignored before), never reviewed
    assert k.pinned == ("Catch a bird",) and k.goals[-1] == "Catch a bird"
    assert all(g != "Catch a bird" for _, _, g in k.review_targets(True))


def test_older_knowledge_files_load_and_review_data_is_written_only_when_there_is_some(tmp_path):
    path = tmp_path / "knowledge.json"
    path.write_text(json.dumps({"v": 1, "goals": ["Old goal"], "entries": [],
                                "goals_reviewed": {"Old goal": {"kept": "x"}, "Gone": {"kept": 1}}}))
    k = KnowledgeBase.load(path)
    assert k.goals == ("Old goal",) and k.goal_review(GOAL, "Old goal") is None
    assert "goals_reviewed" not in kb().to_json()


# ---- the prompt ----------------------------------------------------------------------------


def test_switch_off_or_nothing_to_review_leaves_the_prompt_as_it_was():
    plain = reflect(refl_config()).text
    reviewed = sample_kb()
    reviewed.apply_review([v(reviewed, "1", "keep", plan="Go north.")], 3, progressed=False)
    assert reflect(refl_config(), knowledge=reviewed).text == plain        # records stored, switch off: not shown
    empty = KnowledgeBase()
    assert (reflect(refl_config(goal_review=True), knowledge=empty).text
            == reflect(refl_config(), knowledge=empty).text)
    assert reflection_rules_text("x") == reflection_rules_text("x", review=False)


def test_the_review_block_shows_labels_counts_plans_and_the_limit():
    k = sample_kb()
    k.apply(None, [], turn=9, side_goals=["Try the green door"])
    for turn in (20, 30, 40):
        k.apply_review([v(k, "1", "keep", plan="Go north." if turn == 30 else None), v(k, "2", "keep")], turn,
                       progressed=False)
    config = refl_config(side_goals=True, goal_review=True, loop_detection=True)
    p = reflect(config, knowledge=k, turn=50, review=GoalReviewContext(3, False, 7))
    goals = dict(p.sections)["goals"]
    assert goals.splitlines()[:4] == [
        "## Your goals: give each one a verdict",
        "You last met something new (new ground, a person or text) 7 turns ago.",
        "Goal 1: Find the way out of Town A  [written turn 2, 48 turns ago]",
        '     Kept through 3 reviews, the first on turn 20 (30 turns ago). Your plan when you last kept it (turn 30): "Go north."',
    ]
    assert ('     At the limit (kept at your last 3 reviews in a row, with no milestone and little new met in between): '
            'keep it only with "next" in its item, saying what you will do differently from that plan.') in goals
    assert '     At the limit (kept at your last 3 reviews in a row, with no milestone and little new met in between): ' \
           'keep it only with "next" in its item, saying what you will do differently for it.' in goals   # no plan yet
    assert goals.splitlines()[-1] == "Side goal A: Try the green door  [written turn 9, 41 turns ago]"
    task = dict(p.sections)["task"]
    assert 'Then give every goal and side goal above its verdict in "review"' in task
    assert task.endswith('Goal 1 and Goal 2 are at the limit: keep one only with "next" in its item, saying what you '
                         'will do differently.')
    assert '"review": your verdict on every goal and side goal' in p.messages[0]["content"]
    assert '"done": optional' not in p.messages[0]["content"]
    for example in [line for line in p.messages[0]["content"].splitlines() if line.startswith("{")]:
        parse_reflection(example, side_goals=True, review=True)
    # with progress since the last review nothing is at the limit; without loop_detection no novelty line
    calm = reflect(refl_config(goal_review=True, loop_detection=False), knowledge=k, turn=50, review=GoalReviewContext(3, True, 7))
    assert "At the limit:" not in calm.text and "met something new" not in calm.text
    assert "Side goal" not in calm.text                                     # side_goals switch off


def test_the_follow_up_message_names_each_goal_and_why():
    text = review_retry_text([(GOAL, "2", "no_verdict", None, None), (SIDE, "A", "bad_verdict", "later", None),
                              (GOAL, "1", "no_new_next", "keep", "Go north.")])
    assert text.startswith('Your review left these goals without a usable verdict: goal 2 (no verdict); side goal a '
                           '("later" is not a verdict: use "keep", "done" or "drop"); goal 1 (it is at the limit: '
                           '"keep" needs "next" with a plan different from your last one for it, "Go north.").')
    assert '{"review": [{"goal": 2, "verdict": "keep", "because": "..."}]}' in text


# ---- the loop ------------------------------------------------------------------------------


def review_run(tmp_path, turns, reflections, *, reflect_on=(1,), budget=3, help_=None, prompt=None, length=20):
    switches = {"notes": False, "knowledge_base": True, "reflection": True, "goal_review": True}
    switches.update(help_ or {})
    data = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 50}, "help": switches,
            "prompt": prompt or {}}
    config = parse_config(data, base_dir=tmp_path)
    game = ReflectingGame(reflect_on=reflect_on, length=length)
    model = RoutingModel(turns, reflections)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, budget)
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    return model, trial, read_trial(trial.path).records


GOALS = kb_reply(goals=["Reach the end", "Count the tiles", "Find a door"])


def test_every_verdict_end_to_end(tmp_path):
    reflection = answer([item(1, "keep", "The end is still ahead."), item(2, "done", "I counted them."),
                         item(3, "drop", "There are no doors here.")], goals=["Reach the end", "Look for a sign"])
    model, trial, recs = review_run(tmp_path, [GOALS, RIGHT], [reflection])
    info = recs[0].extra["reflection"]
    assert [x["verdict"] for x in info["review"]["verdicts"]] == ["keep", "done", "drop"]
    assert info["review"]["verdicts"][0]["because"] == "The end is still ahead."
    assert info["review"]["unreviewed"] == [] and info["review"]["followup"] is False
    assert info["review"]["ignored_goals"] == [{"goal": "Reach the end", "why": "already_held", "as": "goal 1"}]
    assert {(c["kind"], c["reason"]) for c in info["changes"]} == {("goals", "review"), ("set_aside", "review")}
    saved = json.loads(trial.knowledge_path.read_text())
    assert saved["goals"] == ["Reach the end", "Look for a sign"]
    assert [a["text"] for a in saved["set_aside"]] == ["Find a door"]
    assert saved["goals_reviewed"] == {"Reach the end": {"kept": 1, "streak": 1, "first": 1}}
    assert len(model.of("reflection")) == 1
    prompt = model.of("reflection")[0]["messages"][1]["content"][0]["text"]
    assert "Goal 1: Reach the end" in prompt and "Goal 3: Find a door" in prompt


def test_a_missing_verdict_is_asked_once_more_then_kept_as_unreviewed(tmp_path):
    first = answer([item(1, "keep", "Ahead.")], remember=[{"name": "walls", "text": "The walls are grey."}])
    # the follow-up answers goal 2 only; goal 3 stays without a verdict
    follow = json.dumps({"review": [item(2, "done", "Counted.")]})
    model, trial, recs = review_run(tmp_path, [GOALS, RIGHT], [first, follow])
    info = recs[0].extra["reflection"]
    assert info["review"]["followup"] is True and info["invalid_reason"] is None
    assert [a["invalid_reason"] for a in info["attempts"]] == ["review_incomplete"]
    assert info["raw"] == follow and info["reasoning"] == "I looked back."
    retry = model.of("reflection")[1]["messages"][-1]["content"]
    assert retry.startswith("Your review left these goals without a usable verdict: goal 2 (no verdict); goal 3 (no verdict).")
    assert [(x["label"], x["verdict"], x.get("by"), x.get("why")) for x in info["review"]["verdicts"]] == [
        ("1", "keep", "reply", None), ("2", "done", "retry", None), ("3", "unreviewed", None, "no_verdict")]
    saved = json.loads(trial.knowledge_path.read_text())
    assert saved["goals"] == ["Reach the end", "Find a door"]
    assert saved["entries"][0]["name"] == "walls"                    # the first answer's writes are kept
    assert saved["goals_reviewed"]["Find a door"]["kept"] == 1        # unanswered still counts
    assert 'Your review gave no usable verdict for goal 3 ("Find a door"), so it was kept.' in last_user_text(model.of("turn")[1])


def test_a_follow_up_that_cannot_be_read_leaves_the_goals_unreviewed(tmp_path):
    model, trial, recs = review_run(tmp_path, [GOALS, RIGHT], [answer([]), "no idea"])
    info = recs[0].extra["reflection"]
    assert info["review"]["followup_invalid"] == "not_json" and info["invalid_reason"] is None
    assert info["review"]["unreviewed"] == ["1", "2", "3"]
    assert json.loads(trial.knowledge_path.read_text())["goals"] == ["Reach the end", "Count the tiles", "Find a door"]


def test_done_in_the_old_field_counts_as_the_verdict(tmp_path):
    reflection = answer([item(1, "keep", "Ahead."), item(3, "keep", "Maybe.")], done=["Count the tiles"])
    model, trial, recs = review_run(tmp_path, [GOALS, RIGHT], [reflection])
    review = recs[0].extra["reflection"]["review"]
    assert review["followup"] is False and review["done_as_verdict"] == ["Count the tiles"]
    assert json.loads(trial.knowledge_path.read_text())["goals"] == ["Reach the end", "Find a door"]


def test_the_keep_limit_asks_for_a_new_plan(tmp_path):
    keep = answer([item(1, "keep", "Ahead.", next="Walk right.")])
    turns = [kb_reply(goals=["Reach the end"]), RIGHT]
    # four reviews; the stretch has no milestone, and the corridor game sets no novelty: no progress
    plain = answer([item(1, "keep", "Ahead.")])
    newplan = answer([item(1, "keep", "Ahead.", next="Count each step this time.")])
    script = [keep, keep, keep, plain, newplan]
    model, trial, recs = review_run(tmp_path, turns, script, reflect_on=(1, 2, 3, 4), budget=5,
                                    prompt={"goal_review_keeps": 3})
    reviews = [r.extra["reflection"]["review"] for r in recs if "reflection" in r.extra]
    assert [r["at_limit"] for r in reviews] == [[], [], [], ["1"]]
    assert reviews[1]["verdicts"][0]["verdict"] == "keep"     # the same plan is fine below the limit
    fourth = reviews[3]
    assert fourth["followup"] is True and fourth["verdicts"][0]["plan"] == "Count each step this time."
    asked = model.of("reflection")[3]["messages"][1]["content"][0]["text"]
    assert 'keep it only with "next" in its item, saying what you will do differently from that plan.' in asked
    assert 'Your plan when you last kept it (turn 3): "Walk right."' in asked
    retry = model.of("reflection")[4]["messages"][-1]["content"]
    assert '"keep" needs "next" with a plan different from your last one for it, "Walk right."' in retry
    saved = json.loads(trial.knowledge_path.read_text())["goals_reviewed"]["Reach the end"]
    assert saved == {"kept": 4, "streak": 4, "first": 1, "plan": "Count each step this time.", "plan_turn": 4}
    assert json.loads(trial.knowledge_path.read_text())["next"]["text"] == "Count each step this time."


def test_a_milestone_since_the_last_review_means_no_limit(tmp_path):
    keep = answer([item(1, "keep", "Ahead.", next="Walk right.")])
    model, trial, recs = review_run(tmp_path, [kb_reply(goals=["Reach the end"]), RIGHT], [keep],
                                    reflect_on=(1,), budget=4, prompt={"goal_review_keeps": 1})
    # the corridor of length 20 has no milestone in 4 turns; a short one has it at turn 3
    reviews = [r.extra["reflection"]["review"] for r in recs if "reflection" in r.extra]
    assert reviews[0]["at_limit"] == []
    switches = {"notes": False, "knowledge_base": True, "reflection": True, "goal_review": True}
    data = {"run": {"runs_dir": str(tmp_path / "b"), "checkpoint_interval": 50}, "help": switches,
            "prompt": {"goal_review_keeps": 1, "reflection_interval": 1}}
    config = parse_config(data, base_dir=tmp_path)
    from tests.test_loop import CorridorGame
    game = CorridorGame(3)
    model = RoutingModel([kb_reply(goals=["Reach the end"]), RIGHT], [keep])
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    run_trial(config, game, model, trial, Scenario("c", "w", tmp_path / "x", None, 4), seed=11, idle_frames=30,
              sleep=lambda s: None)
    by_turn = {r.turn: r.extra["reflection"]["review"] for r in read_trial(trial.path).records
               if "review" in r.extra.get("reflection", {})}
    assert sorted(by_turn) == [1, 2, 3]                         # turn 4's reflection: the trial ended first
    assert by_turn[2]["at_limit"] == ["1"]                     # kept at turn 1, no progress since: at the limit
    assert by_turn[2]["unreviewed"] == ["1"]                   # the same plan twice: kept, unreviewed
    assert by_turn[3]["progressed"] is True and by_turn[3]["at_limit"] == []   # reached_end on turn 3


def test_side_goals_end_to_end_and_pinned_goals_are_not_asked_about(tmp_path):
    turns = [kb_reply(goals=["Reach the end"], side_goals=["Read the sign"]), RIGHT]
    reflection = answer([item(1, "keep", "Ahead."), item("A", "done", "Read it.")])
    model, trial, recs = review_run(tmp_path, turns, [reflection], help_={"side_goals": True})
    review = recs[0].extra["reflection"]["review"]
    assert [(t["kind"], t["label"]) for t in review["targets"]] == [("goal", "1"), ("side", "A")]
    assert json.loads(trial.knowledge_path.read_text()).get("side_goals") is None


def test_without_goals_the_reflection_is_the_old_one(tmp_path):
    reflection = json.dumps({"reasoning": "x", "goals": ["Reach the end"]})
    model, trial, recs = review_run(tmp_path, [RIGHT], [reflection])
    info = recs[0].extra["reflection"]
    assert "review" not in info and info["invalid_reason"] is None
    assert json.loads(trial.knowledge_path.read_text())["goals"] == ["Reach the end"]   # goals set the list
    prompt = model.of("reflection")[0]["messages"]
    assert '"review"' not in prompt[0]["content"]


def test_the_switch_needs_reflection():
    with pytest.raises(ConfigError):
        parse_config({"help": {"notes": False, "knowledge_base": True, "goal_review": True}})
    with pytest.raises(ConfigError):
        parse_config({"prompt": {"goal_review_new_share": 1.5}})


def test_a_resumed_trial_keeps_the_review_counts(tmp_path):
    from tests.test_resume import resume, source_run
    run_dir, _ = source_run(tmp_path)
    record = {"kept": 3, "streak": 2, "first": 1, "plan": "Walk on.", "plan_turn": 2}
    for sidecar in (run_dir / "trial_1" / "checkpoints").glob("*.knowledge.json"):
        data = json.loads(sidecar.read_text())
        data["goals"] = ["Reach the end"]
        data["goals_reviewed"] = {"Reach the end": record}
        sidecar.write_text(json.dumps(data))
    outcome, _, _, _ = resume(tmp_path, run_dir / "trial_1", script=[RIGHT])
    k = KnowledgeBase.load(outcome.run_dir / "trial_1" / "knowledge.json")
    assert k.goal_review(GOAL, "Reach the end") == GoalReview(3, 2, 1, "Walk on.", 2)


# ---- prompt.goal_review_limit "drop": at the limit only done or drop, else the harness sets it aside ----


def test_drop_mode_refuses_a_keep_at_the_limit():
    k = kb()
    key = (GOAL, "Find the exit")
    items = parse_reflection(answer([item(1, "keep", "Still there.", next="A new plan.")]), review=True).review
    _, problems, _ = resolve_review(items, targets(k)[:1], at_limit={key}, limit_mode="drop")
    assert problems[key][0] == "limit_keep"
    for verdict in ("done", "drop"):
        items = parse_reflection(answer([item(1, verdict)]), review=True).review
        assert resolve_review(items, targets(k)[:1], at_limit={key}, limit_mode="drop")[0][key].verdict == verdict
    # below the limit a keep is a keep in either mode
    items = parse_reflection(answer([item(1, "keep", "x")]), review=True).review
    assert resolve_review(items, targets(k)[:1], limit_mode="drop")[0][key].verdict == "keep"
    assert 'answer "done" or "drop"' in review_retry_text([(GOAL, "1", "limit_keep", "keep", None)])


def test_a_forced_goal_is_set_aside_and_stays_off_until_progress(tmp_path):
    k = kb(goals=("Find the exit", "Talk to the guard"))
    k.path = tmp_path / "knowledge.json"
    changes, ignored = k.apply_review(
        [v(k, "1", "forced", why="limit_keep", by="harness"), v(k, "2", "keep", because="x")], 10, progressed=False,
        add_goals=["Find the exit of the town", "Buy some bread"])
    assert [(c.kind, c.reason) for c in changes] == [("goals", "review_limit"), ("set_aside", "review_limit"),
                                                     ("goals", "review")]
    assert k.goals == ("Talk to the guard", "Buy some bread")      # a different new goal is taken in the same reply
    assert ignored == [{"goal": "Find the exit of the town", "why": "forced_off", "as": "Find the exit"}]
    assert [a.text for a in k.set_aside] == ["Find the exit"] and [f.text for f in k.forced_off] == ["Find the exit"]
    # an ordinary turn's goals cannot take it back either, in the same words or others
    refused = [c for c in k.apply(["Find the exit", "Talk to the guard"], [], turn=11) if c.kind == "refused"]
    assert [(c.reason, c.name) for c in refused] == [("forced_off", "Find the exit")]
    assert "set aside at the review limit on turn 10" in refused[0].notice and k.goals == ("Talk to the guard",)
    assert json.loads(k.path.read_text())["forced_off"] == [{"text": "Find the exit", "turn": 10}]
    assert [f.text for f in KnowledgeBase.load(k.path).forced_off] == ["Find the exit"]
    # progress lifts it: a review that follows progress, or clear_forced (the loop calls it on a milestone)
    k.apply_review([v(k, "1", "keep", because="x")], 20, progressed=True, add_goals=["Find the exit"])
    assert "Find the exit" in k.goals and not k.forced_off
    k2 = kb()
    k2.apply_review([v(k2, "1", "forced")], 5, progressed=False)
    assert k2.clear_forced() == ["Find the exit"] and not k2.forced_off
    k2.apply(["Find the exit"], [], turn=6)
    assert "Find the exit" in k2.goals
    assert "forced_off" not in kb().to_json()


def test_drop_mode_prompt_says_so_beforehand():
    k = sample_kb()
    for turn in (20, 30, 40):
        k.apply_review([v(k, "1", "keep"), v(k, "2", "keep")], turn, progressed=False)
    config = refl_config(goal_review=True, loop_detection=True)
    p = reflect(config, knowledge=k, turn=50, review=GoalReviewContext(3, False, 7, "drop"))
    goals = dict(p.sections)["goals"]
    assert ('     At the limit (kept at your last 3 reviews in a row, with no milestone and little new met in between): '
            '"keep" is not accepted now. Answer "done" or "drop"; if it is kept, it is set aside for you.') in goals
    assert dict(p.sections)["task"].endswith('Goal 1 and Goal 2 are at the limit: answer "done" or "drop" for each; '
                                             '"keep" is not accepted.')
    rules = p.messages[0]["content"]
    assert 'A goal marked "At the limit" cannot be kept: answer "done" or "drop" for it.' in rules
    assert "is kept only if its item also has" not in rules
    plan = reflect(config, knowledge=k, turn=50, review=GoalReviewContext(3, False, 7))
    assert "is kept only if its item also has" in plan.messages[0]["content"]      # "plan" mode as before
    # the set-aside list marks a goal the harness set aside
    k.apply_review([v(k, "1", "forced")], 50, progressed=False)
    shown = reflect(config, knowledge=k, turn=51, review=GoalReviewContext(3, False, 7, "drop")).text
    assert "- Find the way out of Town A  [set aside on turn 50 at the review limit]" in shown
    assert "can be taken up again only after a milestone or more that is new." in shown


def test_drop_mode_end_to_end(tmp_path):
    keep = answer([item(1, "keep", "Ahead.", next="Walk right.")])
    second = answer([item(1, "keep", "Still ahead.", next="Run right.")], goals=["Reach the end of it", "Count the tiles"])
    turns = [kb_reply(goals=["Reach the end"]), RIGHT, kb_reply(goals=["Reach the end", "Count the tiles"]), RIGHT]
    model, trial, recs = review_run(tmp_path, turns, [keep, second, second], reflect_on=(1, 2), budget=4,
                                    prompt={"goal_review_keeps": 1, "goal_review_limit": "drop"})
    first, forced = recs[0].extra["reflection"]["review"], recs[1].extra["reflection"]["review"]
    assert first["forced"] == [] and forced["at_limit"] == ["1"] and forced["followup"] is True
    assert forced["forced"] == ["1"]
    verdict = dict(forced["verdicts"][0])
    verdict.pop("raw")
    assert verdict == {"kind": "goal", "label": "1", "goal": "Reach the end", "verdict": "forced", "why": "limit_keep",
                       "by": "harness"}
    assert forced["ignored_goals"] == [{"goal": "Reach the end of it", "why": "forced_off", "as": "Reach the end"}]
    reasons = [(c["kind"], c["reason"]) for c in recs[1].extra["reflection"]["changes"]]
    assert ("goals", "review_limit") in reasons and ("set_aside", "review_limit") in reasons
    asked = model.of("reflection")[1]["messages"]
    assert '"keep" is not accepted now' in asked[1]["content"][0]["text"]
    assert '"keep" is not accepted, answer "done" or "drop"' in model.of("reflection")[2]["messages"][-1]["content"]
    told = last_user_text(model.of("turn")[2])
    assert ('Goal 1 ("Reach the end") was set aside for you at the review limit: you kept it through 1 review in a row '
            'with no milestone and little new met in between.') in told
    saved = json.loads(trial.knowledge_path.read_text())
    assert saved["goals"] == ["Count the tiles"] and saved["forced_off"][0]["text"] == "Reach the end"
    # turn 3 sends the goal set aside back in its goals: refused, and the model is told
    refused = [c for c in recs[2].extra["knowledge"]["changes"] if c["kind"] == "refused"]
    assert [c["reason"] for c in refused] == ["forced_off"]


def test_a_milestone_lifts_the_forced_goals(tmp_path):
    keep = answer([item(1, "keep", "Ahead.")])
    turns = [kb_reply(goals=["Reach the end"]), RIGHT]
    model, trial, recs = review_run(tmp_path, turns, [keep], reflect_on=(1, 2), budget=4, length=4,
                                    prompt={"goal_review_keeps": 1, "goal_review_limit": "drop"})
    assert recs[1].extra["reflection"]["review"]["forced"] == ["1"]
    assert recs[3].extra["review_forced_cleared"] == ["Reach the end"]       # reached_end on turn 4
    assert "forced_off" not in json.loads(trial.knowledge_path.read_text())


def test_goal_review_limit_is_checked():
    with pytest.raises(ConfigError):
        parse_config({"prompt": {"goal_review_limit": "delete"}})


def test_the_limit_also_needs_the_reviews_to_span_the_turns(tmp_path):
    k = kb(goals=("Find the exit",))
    k.path = tmp_path / "knowledge.json"
    for turn in (10, 14, 17):
        k.apply_review([v(k, "1", "keep")], turn, progressed=False)
    at = lambda k, now, n=40: k.at_review_limit(GOAL, "Find the exit", 3, False, now, n)
    assert at(k, 20, 0) and not at(k, 20) and not at(k, 49) and at(k, 50)
    k.apply_review([v(k, "1", "keep")], 60, progressed=True)                # progress: counted from here
    for turn in (70, 80):
        k.apply_review([v(k, "1", "keep")], turn, progressed=False)
    for held in (k, KnowledgeBase.load(k.path)):
        assert not at(held, 90) and at(held, 100)
