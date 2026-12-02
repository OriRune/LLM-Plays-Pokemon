"""WP8.18: the goal ladder. Under ``goal_ladder`` the reflection an area notice or an escalation starts is
replaced, for a goal held long enough, by closed questions asked one at a time, each checked against the
record or carried out by the harness. Fake game and scripted models; no ROM, no emulator, no server."""
import dataclasses
import json

import pytest

from harness.core.config import ConfigError, parse_config
from harness.core.interfaces import Scenario
from harness.core.loop import LADDER_SEED_OFFSET, call_seed, ladder_candidates, repeated_actions, run_ladder, run_trial
from harness.core.memory import KnowledgeBase, LadderRecord, TranscriptTurn, WaitingGoal
from harness.core.interfaces import Button, Press
from harness.core.model_client import ModelError
from harness.core.prompt import LADDER_SYSTEM, build_prompt, ladder_question
from harness.core.reply import InvalidReply, parse_ladder_answer
from harness.core.runlog import RunLog, read_trial
from harness.core.runner import summarise
from tests.test_loop import CorridorGame, ScriptedModel, last_user_text

LADDER = {"notes": False, "knowledge_base": True, "reflection": True, "goal_ladder": True}


def ans(answer, text=None):
    body = {"answer": answer}
    if text is not None:
        body["text"] = text
    return json.dumps(body)


def config(**prompt):
    base = {"ladder_min_age": 2, "ladder_gap": 3, "ladder_unreal": True}
    base.update(prompt)
    return parse_config({"help": dict(LADDER), "prompt": base})


def kb(goals=("Find the exit", "Talk to the guard"), turn=1, seen=""):
    k = KnowledgeBase()
    k.apply(list(goals), [], turn=turn, place="Town A", seen=seen)
    return k


EVIDENCE = {
    "events": ["5 turns ago, Town A: the bag gained Key.", "3 turns ago, Town A: a scene played."],
    "blocks": ['At (3,4) in Town A a step stopped you by "Wait!" (2 times, last 1 turn ago).'],
    "names": ["Places you have been: Town A; Town B."],
}


def ladder(k, script, *, goal="Find the exit", evidence=EVIDENCE, cfg=None, mark="m1", candidates=None, turn=40,
           repeats=(("LEFT", 5),), spot=None):
    model = ScriptedModel(script)
    out = run_ladder(cfg or config(), k, model, seed=11, turn=turn, location="Town A",
                     candidates=candidates if candidates is not None else [goal], goal=goal if candidates is None else None,
                     evidence=lambda g, about, ago: evidence, spot=spot, mark=mark, repeats=repeats, repeats_turns=30)
    return out, model


# ---- parsing --------------------------------------------------------------------------------


def test_answers_are_read_leniently_where_nothing_is_guessed():
    assert parse_ladder_answer(ans(2), "number", 3) == (2, None)
    assert parse_ladder_answer(ans("2: the key"), "number", 3) == (2, None)
    assert parse_ladder_answer('Sure. {"answer": 0}', "number", 3) == (0, None)
    assert parse_ladder_answer(ans(True), "yes_no") == ("yes", None)
    assert parse_ladder_answer(ans("No."), "yes_text") == ("no", None)
    assert parse_ladder_answer(ans("yes", "Get the key."), "yes_text") == ("yes", "Get the key.")
    assert parse_ladder_answer(ans("Walk west instead."), "text") == ("Walk west instead.", None)
    assert parse_ladder_answer(json.dumps({"text": "Walk west."}), "text") == ("Walk west.", None)
    for text, kind, n, reason in ((ans(4), "number", 3, "bad_type"), (ans(0), "pick", 2, "bad_type"),
                                  (ans("maybe"), "yes_no", 0, "bad_type"), (ans("yes"), "yes_text", 0, "missing_field"),
                                  ("{}", "number", 2, "missing_field"), ("no json", "yes_no", 0, "not_json"),
                                  (ans("yes"), "text", 0, "missing_field")):
        with pytest.raises(InvalidReply) as err:
            parse_ladder_answer(text, kind, n)
        assert err.value.reason == reason


# ---- the rungs ------------------------------------------------------------------------------


def test_done_takes_the_goal_off_for_good_with_the_event_recorded():
    k = kb()
    out, model = ladder(k, [ans(1)])
    assert out.info["outcome"] == "done" and out.info["event"] == EVIDENCE["events"][0]
    assert k.goals == ("Talk to the guard",) and not k.set_aside
    assert [(c["kind"], c["reason"]) for c in out.info["changes"]] == [("goals", "ladder_done")]
    assert out.notice.startswith('You said "Find the exit" was finished by this: 5 turns ago, Town A: the bag gained Key.')
    [rung] = out.info["rungs"]
    assert rung["check"] == "event 1 of 2 is in the record" and rung["evidence"][-1] == "0: none of these finished it"
    assert model.calls[0]["seed"] == call_seed(11, 40, LADDER_SEED_OFFSET + 2)
    assert model.calls[0]["max_tokens"] == 150 and model.calls[0]["messages"][0]["content"] == LADDER_SYSTEM
    user = model.calls[0]["messages"][1]["content"]
    assert "## Where you are\nTown A" in user and '"Find the exit". You wrote it on turn 1 (39 turns ago), while in Town A.' in user
    assert "1: 5 turns ago, Town A: the bag gained Key." in user and '{"answer": <a number from 0 to 2>}' in user


def test_blocked_makes_it_wait_with_the_item_as_reason():
    k = kb()
    out, _ = ladder(k, [ans(0), ans(1)])
    assert out.info["outcome"] == "blocked"
    [w] = k.waiting
    assert (w.text, w.why, w.mark, w.turn) == ("Find the exit", "blocked", "m1", 40)
    assert w.reason.startswith('blocked by: At (3,4) in Town A a step stopped you by "Wait!"')
    assert w.stamp.turn == 1 and w.ladder.ladders == 1 and k.goals == ("Talk to the guard",)
    assert "now waits for that to change" in out.notice and k.waiting[0].block.startswith("At (3,4) in Town A")


def test_a_missing_step_goes_first_and_the_old_goal_stays_behind():
    k = kb()
    out, _ = ladder(k, [ans(0), ans(0), ans("yes", "Find the key first.")])
    assert out.info["outcome"] == "step"
    assert k.goals == ("Find the key first.", "Find the exit", "Talk to the guard")
    assert k.goal_stamp("Find the key first.").turn == 40
    # a step that is the goal itself changes nothing, and the ladder goes on
    k2 = kb()
    out2, _ = ladder(k2, [ans(0), ans(0), ans("yes", "Find the exit"), ans("no"), ans("no"), ans("no"), ans("Go west.")])
    assert out2.info["rungs"][2]["outcome"] == "refused:same_goal" and out2.info["outcome"] == "plan"


def test_a_full_list_sets_the_last_other_goal_aside_for_the_step():
    k = kb(goals=("A1 goal", "B2 goal", "C3 goal", "D4 goal", "E5 goal"))
    out, _ = ladder(k, [ans(0), ans(0), ans("yes", "Do the first step.")], goal="C3 goal")
    assert k.goals == ("Do the first step.", "A1 goal", "B2 goal", "C3 goal", "D4 goal")
    assert [a.text for a in k.set_aside] == ["E5 goal"]


def test_too_early_waits():
    k = kb()
    out, _ = ladder(k, [ans(0), ans(0), ans("no"), ans("yes")])
    assert out.info["outcome"] == "too_early" and k.waiting[0].why == "too_early"


def test_worded_wrong_rewords_and_keeps_its_stamp_and_count():
    k = kb()
    k._goal_ladders["Find the exit"] = LadderRecord(1, 10, 1, 1, "m0")
    out, model = ladder(k, [ans(0), ans(0), ans("no"), ans("no"), ans("yes", "Find the gate of Town B")],
                        spot=lambda g: "(3,4) is a door.")
    assert out.info["outcome"] == "reworded" and k.goals == ("Find the gate of Town B", "Talk to the guard")
    assert k.goal_stamp("Find the gate of Town B").turn == 1
    assert k.goal_ladder("Find the gate of Town B").ladders == 2
    user = model.calls[4]["messages"][1]["content"]
    assert "## Names the game has shown you\n- Places you have been: Town A; Town B." in user
    assert "- What is at the goal's coordinates: (3,4) is a door." in user


def test_not_real_sets_it_aside_and_guards_it_until_something_changes():
    k = kb(seen="MOM: Go see the guard.")
    out, model = ladder(k, [ans(0), ans(0), ans("no"), ans("no"), ans("no"), ans("yes")])
    assert out.info["outcome"] == "unreal"
    user = model.calls[5]["messages"][1]["content"]
    assert 'The game\'s text you were shown on that turn: "MOM: Go see the guard."' in user
    assert [a.text for a in k.set_aside] == ["Find the exit"]
    assert [(f.text, f.why) for f in k.forced_off] == [("Find the exit", "ladder")]
    refused = [c for c in k.apply(["Find the exit", "Talk to the guard"], [], turn=41) if c.kind == "refused"]
    assert refused[0].reason == "forced_off" and "you said it did not come from the game" in refused[0].notice
    assert k.clear_forced() == ["Find the exit"]
    # no text on the turn it was written
    k2 = kb()
    out2, model2 = ladder(k2, [ans(0), ans(0), ans("no"), ans("no"), ans("no"), ans("no"), ans("Go west.")])
    assert "No game text was on screen when you wrote it." in model2.calls[5]["messages"][1]["content"]
    # no record of the text (written before the switch, or by the operator): the question is not asked
    k3 = kb(seen=None)
    out3, model3 = ladder(k3, [ans(0), ans(0), ans("no"), ans("no"), ans("no"), ans("Go west.")])
    assert out3.info["outcome"] == "plan" and len(model3.calls) == 6
    assert {"rung": 6, "name": "unreal", "skipped": "no record of the game's text on the turn it was written"} in out3.info["rungs"]
    assert not any("Is it real" in c["messages"][1]["content"] or "No game text" in c["messages"][1]["content"]
                   for c in model3.calls)


def test_not_real_is_not_asked_unless_the_config_says_so():
    cfg = parse_config({"help": dict(LADDER), "prompt": {"ladder_min_age": 2, "ladder_gap": 3}})
    out, model = ladder(kb(seen="MOM: Go see the guard."), [ans(0), ans(0), ans("no"), ans("no"), ans("no"), ans("Go west.")],
                        cfg=cfg)
    assert out.info["outcome"] == "plan" and len(model.calls) == 6
    assert {"rung": 6, "name": "unreal", "skipped": "not asked (prompt.ladder_unreal is off)"} in out.info["rungs"]


def test_a_waiting_goal_listed_and_sent_in_done_goes_on_waiting():
    k = kb()
    ladder(k, [ans(0), ans(1)])                                  # "Find the exit" waits (blocked)
    assert [w.text for w in k.waiting] == ["Find the exit"]
    changes = k.apply(["Find the exit", "Talk to the guard"], [], turn=41, done=["Find the exit"])
    assert [(c.kind, c.reason) for c in changes if c.kind in ("refused", "waiting")] == [("refused", "waiting")]
    assert [w.text for w in k.waiting] == ["Find the exit"] and k.waiting[0].stamp.turn == 1
    assert k.goals == ("Talk to the guard",)
    # "done" alone still finishes it for good
    k.apply(None, [], turn=42, done=["Find the exit"])
    assert not k.waiting


def test_all_no_asks_for_a_plan_and_the_limit_makes_it_wait():
    k = kb()
    no = [ans(0), ans(0), ans("no"), ans("no"), ans("no"), ans("no")]
    out, model = ladder(k, [*no, ans("Search the north side.")])
    assert out.info["outcome"] == "plan" and k.next_plan.text == "Search the north side." and k.next_plan.start == 41
    assert 'You sent "LEFT" on 5 of the last 30 turns.' in model.calls[6]["messages"][1]["content"]
    assert k.goal_ladder("Find the exit") == LadderRecord(1, 40, 1, 1, "m1")
    # the second time with the same mark: it waits, and the last question is not asked
    out2, model2 = ladder(k, no, turn=80)
    assert out2.info["outcome"] == "ladder_limit" and len(model2.calls) == 6
    assert k.waiting[0].why == "ladder_limit" and k.waiting[0].ladder.streak == 2
    # WP7.34 F6: the limit is counted on the story mark, and the ladder's own evidence lists events
    # since then ("you entered X for the first time"), so the words say the story, not the game
    assert "nothing new in the game" not in out2.notice and "the game's story did not move on" in out2.notice
    assert "nothing changed in the game" not in k.waiting[0].reason
    # with another mark between, the count starts again
    k3 = kb()
    ladder(k3, [*no, ans("A.")])
    out3, _ = ladder(k3, [*no, ans("B.")], turn=80, mark="m2")
    assert out3.info["outcome"] == "plan" and k3.goal_ladder("Find the exit").streak == 1


def test_an_invalid_answer_is_asked_once_more_then_counts_as_no_and_is_logged():
    k = kb()
    out, model = ladder(k, ["what?", ans(7), ans(1)])
    first = out.info["rungs"][0]
    assert first["unanswered"] is True and first["answer"] == 0
    assert [a["invalid_reason"] for a in first["attempts"]] == ["not_json", "bad_type"]
    assert model.calls[1]["messages"][-1]["content"].startswith("Your answer could not be used: the reply is not one JSON object.")
    assert model.calls[1]["seed"] == call_seed(11, 40, LADDER_SEED_OFFSET + 3)
    assert out.info["outcome"] == "blocked"      # the next rung's answer, 1


def test_rungs_without_evidence_are_skipped_and_a_server_failure_ends_the_ladder():
    k = kb()
    out, model = ladder(k, [ans("no"), ans("yes")], evidence={})
    assert [r.get("skipped") is not None for r in out.info["rungs"][:2]] == [True, True]
    assert out.info["outcome"] == "too_early" and len(model.calls) == 2
    k2 = kb()
    out2, _ = ladder(k2, [ModelError("connection", "down")])
    assert out2.info["outcome"] == "error" and k2.goals == ("Find the exit", "Talk to the guard")


def test_rung_zero_picks_among_two_goals_and_falls_back_to_the_oldest():
    k = KnowledgeBase()
    k.apply(["Old goal"], [], turn=1)
    k.apply(["Old goal", "Newer goal"], [], turn=5)
    out, model = ladder(k, [ans(2), ans(1)], candidates=["Old goal", "Newer goal"])
    assert out.info["goal"] == "Newer goal" and out.info["rungs"][0]["check"] == "goal 2 of 2"
    assert "1: Old goal [written turn 1, 39 turns ago]" in model.calls[0]["messages"][1]["content"]
    k2 = KnowledgeBase()
    k2.apply(["Newer goal"], [], turn=5)
    k2.apply(["Newer goal", "Old goal"], [], turn=1)
    out2, _ = ladder(k2, ["?", "?", ans(1)], candidates=["Newer goal", "Old goal"])
    assert out2.info["goal"] == "Old goal"


def test_candidates_need_age_and_the_gap():
    cfg = config(ladder_min_age=10, ladder_gap=20)
    k = kb(turn=5)
    assert ladder_candidates(cfg, k, 14) == [] and ladder_candidates(cfg, k, 15) == ["Find the exit", "Talk to the guard"]
    k.ladder_ran("Find the exit", 15)
    assert ladder_candidates(cfg, k, 34) == ["Talk to the guard"] and "Find the exit" in ladder_candidates(cfg, k, 35)


def test_repeated_actions_from_the_turns():
    turns = [TranscriptTurn(t, (Press(Button.LEFT),), (), None, "") for t in range(1, 5)]
    turns.append(TranscriptTurn(5, (Press(Button.A),), (), None, ""))
    assert repeated_actions(turns, 30) == [("LEFT", 4)]


# ---- waiting goals --------------------------------------------------------------------------


def test_a_waiting_goal_cannot_be_taken_back_and_comes_back_when_the_mark_changes(tmp_path):
    k = kb()
    k.path = tmp_path / "knowledge.json"
    k.ladder_wait("Find the exit", 40, "blocked", "blocked by: a locked door", "m1")
    refused = [c for c in k.apply(["Find the exit", "Talk to the guard"], [], turn=41) if c.kind == "refused"]
    assert refused[0].reason == "waiting" and "comes back to your goals by itself" in refused[0].notice
    assert k.goals == ("Talk to the guard",)
    data = json.loads(k.path.read_text())
    assert data["waiting"][0]["why"] == "blocked" and data["waiting"][0]["stamp"]["turn"] == 1
    assert KnowledgeBase.load(k.path).waiting == k.waiting
    assert k.wake_waiting("m1", 42) == ([], [])
    changes, woken = k.wake_waiting("m2", 43)
    assert [w.text for w in woken] == ["Find the exit"] and k.goals == ("Talk to the guard", "Find the exit")
    assert k.goal_stamp("Find the exit").turn == 1 and not k.waiting
    assert [(c.kind, c.reason) for c in changes] == [("goals", "woken"), ("waiting", "woken")]
    # an operator's goals take a waiting goal back at once; "done" takes it off for good
    k.ladder_wait("Find the exit", 44, "too_early", "too early", "m2")
    k.apply(["Find the exit"], [], turn=45, park_old=False)
    assert "Find the exit" in k.goals and not k.waiting
    k.ladder_wait("Find the exit", 46, "too_early", "too early", "m2")
    k.apply(None, [], turn=47, done=["Find the exit"])
    assert not k.waiting and "Find the exit" not in k.goals


def test_the_waiting_section_is_shown_after_the_goals():
    from tests.test_loop import CorridorGame as Game
    from harness.core.memory import History
    k = kb()
    k.ladder_wait("Find the exit", 40, "blocked", "blocked by: a locked door", "m1")
    cfg = config()
    p = build_prompt(cfg, "rules", Game().observe(), "fb", History.from_config(cfg), knowledge=k, turn=50)
    assert ("## Goals waiting for something in the game to change\n- Find the exit  [waiting since turn 40: "
            "blocked by: a locked door]\nThese come back to your goals by themselves when something in the game "
            "changes.") in p.text
    assert p.text.index("## Your goals") < p.text.index("## Goals waiting")


# ---- config ---------------------------------------------------------------------------------


@pytest.mark.parametrize("off", ["knowledge_base", "reflection", "ram_facts", "loop_detection"])
def test_the_switch_needs_its_switches(off):
    switches = dict(LADDER)
    switches[off] = False
    if off == "knowledge_base":
        switches["reflection"] = False
    with pytest.raises(ConfigError):
        parse_config({"help": switches})


def test_the_switch_is_refused_with_goal_review_and_opt_in():
    with pytest.raises(ConfigError, match="goal_review"):
        parse_config({"help": {**LADDER, "goal_review": True}})
    assert parse_config({"help": {"preset": "full"}}).help.goal_ladder is False
    with pytest.raises(ConfigError):
        parse_config({"prompt": {"ladder_limit": 0}})


# ---- the loop -------------------------------------------------------------------------------


class LadderGame(CorridorGame):
    """The corridor with novelty tokens (so pacing raises area notices), a story mark the test sets, and
    evidence for the ladder."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.mark = "m1"
        self.evidence_asked = []

    def observe(self):
        return dataclasses.replace(super().observe(), novelty=frozenset({"map:0", f"tile:{self.x}"}),
                                   story_mark=self.mark)

    blocks = ("The door at (0,0) did not open when you tried it 2 times.",)

    def goal_evidence(self, text, about=None, turns_ago=None):
        self.evidence_asked.append((text, about, turns_ago))
        return {"events": [], "blocks": list(self.blocks), "names": []}


class LadderModel:
    """Turn calls, reflection calls and ladder calls each follow their own script."""

    def __init__(self, turns, ladders=(), reflections=('{"reasoning": "ok"}',)):
        self.scripts = {"turn": ScriptedModel(turns), "ladder": ScriptedModel(ladders), "reflection": ScriptedModel(reflections)}
        self.calls = []

    def complete(self, messages, *, seed, schema=None, max_tokens=None):
        kind = ("ladder" if messages[0]["content"] == LADDER_SYSTEM else "reflection" if max_tokens else "turn")
        self.calls.append({"kind": kind, "seed": seed, "messages": messages})
        return self.scripts[kind].complete(messages, seed=seed, schema=schema, max_tokens=max_tokens)

    def of(self, kind):
        return [c for c in self.calls if c["kind"] == kind]


GOALS = json.dumps({"reasoning": "go", "actions": [{"button": "LEFT"}], "goals": ["Find the exit"]})
LEFT = json.dumps({"reasoning": "go", "actions": [{"button": "LEFT"}]})


def loop_run(tmp_path, ladders, *, on=True, budget=8, game=None, turns=(GOALS, LEFT), prompt=None, events=None):
    switches = dict(LADDER) if on else {"notes": False, "knowledge_base": True, "reflection": True}
    data = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 50}, "help": switches,
            "stuck": {"area_turns": 3, "area_min_new": 1},
            "prompt": {"ladder_min_age": 2, "ladder_gap": 3, **(prompt or {})}}
    config = parse_config(data, base_dir=tmp_path)
    game = game or LadderGame()
    model = LadderModel(list(turns), ladders)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    scenario = Scenario("corridor", "walk", tmp_path / "none.state", None, budget)
    observer = (lambda name, d: events.append((name, d))) if events is not None else None
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None, observer=observer)
    return model, trial, read_trial(trial.path).records, game


def test_the_ladder_replaces_the_area_reflection_and_the_model_is_told(tmp_path):
    events = []
    model, trial, recs, game = loop_run(tmp_path, [ans(1)], events=events)
    [area] = [r for r in recs if "ladder" in r.extra][:1]
    assert "area" in area.extra["stuck"]["events"]
    info = area.extra["ladder"]
    assert info["outcome"] == "blocked" and info["goal"] == "Find the exit" and info["trigger"] == "area"
    assert "reflection" not in area.extra
    assert all(c["seed"] != call_seed(11, area.turn, 100) for c in model.of("reflection"))
    assert game.evidence_asked[0] == ("Find the exit", None, area.turn - 1)
    nxt = [c for c in model.of("turn")][area.turn]          # the play call of the turn after
    assert "now waits for that to change" in last_user_text(nxt)
    assert "## Goals waiting for something in the game to change\n- Find the exit" in last_user_text(nxt)
    assert recs[0].extra["story_mark"] == "m1"
    assert [n for n, _ in events if n.startswith("ladder")] == ["ladder_call", "ladder"]
    metrics = summarise(trial.path.parent)["trials"][0]["metrics"]["ladder"]
    assert metrics["runs"] == 1 and metrics["by_outcome"] == {"blocked": 1} and metrics["calls"] == 1
    assert area.latency_s == pytest.approx(1.0)                 # the play call and the ladder call


def test_a_waiting_goal_wakes_when_the_story_mark_changes(tmp_path):
    class Changing(LadderGame):
        def act(self, presses, *, auto_advance_text=False):
            result = super().act(presses, auto_advance_text=auto_advance_text)
            if self.waiting_since is not None:
                self.mark = "m2"
                self.blocks = self.after
            return result

        after = ()                                  # the door's line is gone from the record

        waiting_since = None

    game = Changing()
    reply_back = json.dumps({"reasoning": "go", "actions": [{"button": "LEFT"}], "goals": ["Find the exit"]})
    original = game.goal_evidence

    def evidence(*a, **kw):
        game.waiting_since = 1
        return original(*a, **kw)

    game.goal_evidence = evidence
    model, trial, recs, _ = loop_run(tmp_path, [ans(1)], game=game, turns=(GOALS, LEFT, LEFT, LEFT, reply_back),
                                  budget=6)
    ladder_turn = next(r.turn for r in recs if "ladder" in r.extra)
    woke = next(r for r in recs if "waiting_woken" in r.extra)
    assert woke.turn == ladder_turn + 2 and woke.extra["waiting_woken"]["goals"] == ["Find the exit"]
    assert woke.extra["waiting_woken"]["mark_now"] == "m2"
    assert ('"Find the exit" is back on your goals: something in the game has changed since it was set to wait.'
            in last_user_text(model.of("turn")[woke.turn - 1]))
    saved = json.loads(trial.knowledge_path.read_text())
    assert saved["goals"] == ["Find the exit"] and "waiting" not in saved

    # the story mark changes but the record still holds what blocks it (its count moved): it goes on waiting
    held = Changing()
    held.after = ("The door at (0,0) did not open when you tried it 3 times.",)
    original2 = held.goal_evidence

    def evidence2(*a, **kw):
        held.waiting_since = 1
        return original2(*a, **kw)

    held.goal_evidence = evidence2
    _, trial2, recs2, _ = loop_run(tmp_path / "held", [ans(1)], game=held, turns=(GOALS, LEFT), budget=6)
    assert not any("waiting_woken" in r.extra for r in recs2)
    saved2 = json.loads(trial2.knowledge_path.read_text())
    assert [w["text"] for w in saved2["waiting"]] == ["Find the exit"] and saved2["waiting"][0]["mark"] == "m2"
    assert saved2["waiting"][0]["block"] == "The door at (0,0) did not open when you tried it 2 times."


def test_no_qualifying_goal_keeps_the_reflection(tmp_path):
    model, trial, recs, _ = loop_run(tmp_path, [ans(1)], prompt={"ladder_min_age": 100})
    area = next(r for r in recs if "ladder" in r.extra)
    assert area.extra["ladder"] == {"trigger": "area", "skipped": "no goal qualifies"}
    assert "reflection" in area.extra and not model.of("ladder")


def test_play_is_identical_up_to_the_first_ladder_with_the_switch_on_and_off(tmp_path):
    on, _, recs_on, _ = loop_run(tmp_path / "on", [ans(0)] * 3 + [ans("no")] * 4 + [ans("Try A.")])
    off, _, recs_off, _ = loop_run(tmp_path / "off", [], on=False)
    first = next(r.turn for r in recs_on if "ladder" in r.extra and "outcome" in r.extra["ladder"])
    plays_on = [(c["seed"], c["messages"]) for c in on.of("turn")][:first]
    plays_off = [(c["seed"], c["messages"]) for c in off.of("turn")][:first]
    assert plays_on == plays_off and len(plays_on) == first
    for a, b in zip(recs_on[:first - 1], recs_off[:first - 1]):
        assert (a.prompt, a.executed, a.feedback) == (b.prompt, b.executed, b.feedback)


def test_a_resumed_trial_keeps_the_waiting_goals_and_ladder_counts(tmp_path):
    from tests.test_resume import resume, source_run
    run_dir, _ = source_run(tmp_path)
    waiting = WaitingGoal("Open the door", 2, "blocked", "blocked by: a lock", "m1").to_json()
    for sidecar in (run_dir / "trial_1" / "checkpoints").glob("*.knowledge.json"):
        data = json.loads(sidecar.read_text())
        data["goals"] = ["Reach the end"]
        data["goals_laddered"] = {"Reach the end": {"ladders": 2, "last": 3, "ends": 1, "streak": 1, "mark": "m1"}}
        data["waiting"] = [waiting]
        sidecar.write_text(json.dumps(data))
    outcome, _, _, _ = resume(tmp_path, run_dir / "trial_1", script=[json.dumps({"reasoning": "x", "actions": [{"button": "RIGHT"}]})])
    k = KnowledgeBase.load(outcome.run_dir / "trial_1" / "knowledge.json")
    assert k.goal_ladder("Reach the end") == LadderRecord(2, 3, 1, 1, "m1")
    assert [w.text for w in k.waiting] == ["Open the door"]


def test_a_goal_written_under_the_switch_keeps_the_games_text_of_that_turn(tmp_path):
    second = json.dumps({"reasoning": "go", "actions": [{"button": "LEFT"}], "goals": ["Find the exit", "Read the sign"]})
    _, trial, _, _ = loop_run(tmp_path / "on", [ans(1)], turns=(GOALS, second, LEFT), budget=3)
    saved = json.loads(trial.knowledge_path.read_text())["goals_written"]
    assert saved["Find the exit"]["seen"] == ""                 # turn 1: no text had gone by yet (recorded)
    assert saved["Read the sign"]["seen"] == "a sign"           # the text the last act showed
    _, trial, _, _ = loop_run(tmp_path / "off", [], on=False, turns=(GOALS, second, LEFT), budget=3)
    assert "seen" not in json.loads(trial.knowledge_path.read_text())["goals_written"]["Read the sign"]
