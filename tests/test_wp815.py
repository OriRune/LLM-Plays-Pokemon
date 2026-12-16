"""WP8.15: memory that knows where it was written, and messages that say the true thing.

1. an entry carries the place of the turn that wrote it, shown only under ``ram_facts``;
2. a refused write says that the old entry is still in memory and how to remove it;
3. a skipped turn says why (a server that did not answer is not the model's fault);
4. a reply over the press limit is used up to the limit, not retried;
5. an operator's hint is shown for ``prompt.hint_turns`` turns;
6. a comment that repeats the previous turn's is shown as a pointer.

Fake game and scripted models; no ROM, no emulator, no server.
"""
import dataclasses
import json
from pathlib import Path

import pytest

from harness.core.config import ConfigError, PromptConfig, parse_config
from harness.core.interfaces import ActResult, Scenario, WalkTo
from harness.core.loop import Operator, ResumeFrom, run_trial
from harness.core.memory import Entry, History, HistoryEntry, KnowledgeBase, TranscriptTurn
from harness.core.model_client import ModelError
from harness.core.prompt import ReflectionReason, build_prompt, build_reflection_prompt, rules_text
from harness.core.reply import MemoryWrite, presses_cut_text
from harness.core.runlog import RunLog, read_trial
from harness.core.runner import replay_trial
from tests.test_knowledge_loop import kb_reply, kb_run, records
from tests.test_loop import RIGHT, CorridorGame, ScriptedModel, last_user_text, reply
from tests.test_prompt import ADAPTER_TEXT, make_config, make_history, observation
from tests.test_resume import SaveGame


def W(name, text, basis=None):
    return MemoryWrite(name, text, basis)


# ---- 1. the place an entry was written in -------------------------------------------


def test_a_write_stamps_the_entry_with_the_place_and_a_rewrite_replaces_it():
    k = KnowledgeBase()
    [c] = k.apply(None, [W("exit", "The way north is at x=7, y=1.")], turn=5, place="Route 2 gate")
    assert (c.kind, c.place) == ("added", "Route 2 gate") and k.get("exit").place == "Route 2 gate"
    [c] = k.apply(None, [W("exit", "The way north is a door.")], turn=9, place="Forest")
    assert c.kind == "replaced" and k.get("exit").place == "Forest" and k.get("exit").changed == 9
    [c] = k.apply(None, [W("exit", "The way north is a door and a ladder.")], turn=10)  # no location: no claim
    assert k.get("exit").place is None


def test_the_place_is_kept_in_knowledge_json_and_older_files_load_without_it(tmp_path):
    path = tmp_path / "knowledge.json"
    k = KnowledgeBase(path=path)
    k.apply(None, [W("exit", "North door.", "saw"), W("nowhere", "No place known.")], turn=5, place="Route 2 gate")
    k.apply(None, [W("nowhere", "No place known either.")], turn=6)
    data = json.loads(path.read_text())
    by_name = {e["name"]: e for e in data["entries"]}
    assert by_name["exit"]["place"] == "Route 2 gate" and "place" not in by_name["nowhere"]
    again = KnowledgeBase.load(path)
    assert again.get("exit").place == "Route 2 gate" and again.get("nowhere").place is None
    # a file from before entries carried a place
    old = {"v": 1, "goals": [], "entries": [{"name": "old", "text": "Something.", "written": 2, "changed": 3}]}
    path.write_text(json.dumps(old))
    assert KnowledgeBase.load(path).get("old") == Entry("old", "Something.", 2, 3, None, None)


def kb_prompt(kb, **help_):
    config = make_config(**{"knowledge_base": True, "notes": False, **help_})
    return build_prompt(config, ADAPTER_TEXT, observation(), "", make_history(config, ()), None, knowledge=kb,
                        recall=[e.name for e in kb.entries]).text


def test_the_place_is_shown_with_the_entry_only_under_ram_facts():
    k = KnowledgeBase()
    k.apply(None, [W("exit", "The way north is a door."), W("idea", "Maybe the east side opens.", "guess")], turn=1467,
            place="Route 2 gate")
    k.apply(None, [W("old", "Written without a place.")], turn=3)
    shown = kb_prompt(k, ram_facts=True)
    assert "- exit: The way north is a door. (written in Route 2 gate, turn 1467)" in shown
    assert "- idea: Maybe the east side opens. (written in Route 2 gate, turn 1467)" in shown  # the guess too
    assert "- old: Written without a place." in shown and "Written without a place. (" not in shown
    hidden = kb_prompt(k, ram_facts=False)
    assert "(written in" not in hidden and "Route 2 gate" not in hidden
    assert "- idea: Maybe the east side opens. (written on turn 1467)" in hidden  # a guess always showed its turn


def test_the_reflection_shows_the_place_too():
    k = KnowledgeBase()
    k.apply(None, [W("exit", "The way north is a door.")], turn=7, place="Route 2 gate")
    config = make_config(**{"knowledge_base": True, "notes": False, "reflection": True, "ram_facts": True})
    prompt = build_reflection_prompt(config, ADAPTER_TEXT, observation(), k, [], ReflectionReason(turns=40))
    assert "(written in Route 2 gate, turn 7)" in prompt.text


def test_the_rules_say_coordinates_start_again_only_under_ram_facts():
    with_facts = rules_text(False, knowledge=True, facts=True)
    assert "Coordinates start again in every place." in with_facts and "name of the place" in with_facts
    assert "Coordinates start again" not in rules_text(False, knowledge=True, facts=False)
    assert "Coordinates start again" not in rules_text(False, knowledge=False, facts=True)


def test_the_loop_stamps_each_write_with_the_observed_location(tmp_path):
    turns = [kb_reply(remember=[{"name": "corridor", "text": "RIGHT moves me along."}], recall=["corridor"]), RIGHT]
    _, _, model, trial = kb_run(tmp_path, turns, reflection=False, budget=2)
    entries = json.loads(trial.knowledge_path.read_text())["entries"]
    assert entries[0]["place"] == "Corridor"
    assert records(trial)[0].extra["knowledge"]["changes"][0]["place"] == "Corridor"
    assert "- corridor: RIGHT moves me along. (written in Corridor, turn 1)" in last_user_text(model.of("turn")[1])


# ---- 2. a refused write leaves the old text, and says so ----------------------------


FACTS = "Location: Town A\nPosition: x=6, y=4, facing up\nParty:\n1. Hero Lv 17, HP 40/52, Kick 12/35, Shout 38/40"


def test_a_refused_rewrite_says_the_old_text_is_still_there_and_how_to_remove_it():
    k = KnowledgeBase(restate_share=0.5)
    k.apply(None, [W("hero_status", "HP 41/55, both attacks are out of PP.")], turn=1)
    [c] = k.apply(None, [W("hero_status", "Hero Lv 17, HP 40/52, Kick 12/35.")], turn=2, shown=FACTS)
    assert c.kind == "refused" and c.reason == "restates"
    assert 'The old entry "hero_status" is still in your memory, unchanged: "HP 41/55, both attacks are out of PP."' in c.notice
    assert 'remove it by writing "hero_status" with an empty text' in c.notice
    assert k.get("hero_status").text == "HP 41/55, both attacks are out of PP."  # nothing deleted automatically
    # a refused write of a new name has no old entry to talk about
    [c] = k.apply(None, [W("fresh", "Hero Lv 17, HP 40/52, Kick 12/35.")], turn=3, shown=FACTS)
    assert c.notice == '"fresh" was not kept: it only says how things stand right now, and the facts show you that. What happened and what you learned are kept.'


def test_deleting_by_an_empty_text_is_the_way_the_notice_names():
    k = KnowledgeBase(restate_share=0.5)
    k.apply(None, [W("hero_status", "HP 41/55.")], turn=1)
    [c] = k.apply(None, [W("hero_status", "")], turn=2, shown=FACTS)
    assert c.kind == "deleted" and k.get("hero_status") is None


def test_the_refusal_notice_reaches_the_next_prompt(tmp_path):
    turns = [
        kb_reply(remember=[{"name": "state", "text": "Walls on both sides of the corridor."}]),
        kb_reply(remember=[{"name": "state", "text": "Position x=1."}]),  # restates the facts: refused
        RIGHT,
    ]
    _, _, model, trial = kb_run(tmp_path, turns, reflection=False, budget=3)
    assert records(trial)[1].extra["knowledge"]["changes"][0]["reason"] == "restates"
    third = last_user_text(model.of("turn")[2])
    assert 'The old entry "state" is still in your memory, unchanged: "Walls on both sides of the corridor."' in third
    assert 'remove it by writing "state" with an empty text' in third


# ---- 3. a skipped turn says why -----------------------------------------------------


def test_a_server_failure_is_worded_as_one_in_the_feedback_and_the_history(tmp_path):
    turns = [ModelError("timeout", "slow"), RIGHT, RIGHT]
    config, game, model, trial, scenario = _setup(tmp_path, turns, 3)
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    recs = read_trial(trial.turns_path.parent).records
    assert recs[0].skipped and recs[0].feedback == "The model server did not answer, so nothing was pressed."
    second = last_user_text(model.calls[1])
    assert "Result of your last action\nThe model server did not answer, so nothing was pressed." in second
    third = last_user_text(model.calls[2])
    assert "Turn 1: The model server did not answer, so nothing was pressed." in third
    assert "could not be used" not in third and "model_error" not in third


def test_other_reasons_are_still_named_and_not_json_says_what_to_do():
    from harness.core.reply import skipped_turn_text

    assert skipped_turn_text("bad_count") == "Your last reply could not be used (bad_count), so nothing was pressed."
    assert skipped_turn_text("not_json").endswith("Reply with only the JSON object.")


def test_the_reflection_transcript_names_the_cause_of_a_skipped_turn():
    config = make_config(**{"knowledge_base": True, "notes": False, "reflection": True})
    turns = [TranscriptTurn(4, (), (), None, "The model server did not answer, so nothing was pressed.", skipped=True,
                            skip_reason="model_error:timeout")]
    prompt = build_reflection_prompt(config, ADAPTER_TEXT, observation(), KnowledgeBase(), turns, ReflectionReason(turns=1))
    assert "Turn 4: The model server did not answer, so nothing was pressed." in prompt.text


def test_a_skipped_turn_is_in_the_history_only_with_action_feedback():
    entries = [HistoryEntry.skipped_turn(3, "model_error:timeout")]
    history = History(10)
    for e in entries:
        history.add(e)
    on = build_prompt(make_config(), ADAPTER_TEXT, observation(), "", history, None).text
    off = build_prompt(make_config(preset="pixels_only"), ADAPTER_TEXT, observation(), "", history, None).text
    assert "Turn 3: The model server did not answer" in on and "Turn 3" not in off


# ---- 4. more than 12 presses: the first 12 are used ---------------------------------


def _setup(tmp_path, script, budget, overrides=None):
    data = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 4}}
    for section, values in (overrides or {}).items():
        data.setdefault(section, {}).update(values)
    config = parse_config(data, base_dir=tmp_path)
    game = CorridorGame(40)
    model = ScriptedModel(script)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    return config, game, model, trial, Scenario("corridor", "walk right", tmp_path / "none.state", None, budget)


def test_a_reply_over_the_limit_costs_no_retry_and_keeps_its_goals(tmp_path):
    over = kb_reply([{"button": "RIGHT", "count": 9}, {"button": "RIGHT", "count": 5}], goals=["reach the end"])
    config, game, model, trial, scenario = _setup(tmp_path, [over, RIGHT, RIGHT], 3,
                                                  {"help": {"knowledge_base": True, "notes": False}})
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    recs = read_trial(trial.turns_path.parent).records
    first = recs[0]
    assert result.invalid_replies == 0 and not first.attempts and not first.skipped
    assert len(model.calls) == 3  # no second call for turn 1
    assert first.extra["presses_cut"] == {"asked": 14, "used": 9, "dropped": "RIGHT x5"}   # never cut inside RIGHT x5
    assert first.presses_requested == 14 and len(first.executed) == 9 and game.x == 9 + 1 + 1
    assert [(a.button.value, a.count) for a in first.actions] == [("RIGHT", 9)]
    assert json.loads(trial.knowledge_path.read_text())["goals"] == ["reach the end"]  # the goals were kept
    assert "presses_cut" not in recs[1].extra
    second = last_user_text(model.calls[1])
    assert presses_cut_text(14, 9, "RIGHT x5") in second and "only the first 9 were used" in second
    assert "Ran all of it." in second  # the history line of what was played
    assert "Result of your last action" in second


class WalkGame(CorridorGame):
    """The corridor where a walk item is one step right (the real adapter's walk is the pathfinder's)."""

    def act(self, presses, *, auto_advance_text=False):
        self.act_flags.append(auto_advance_text)
        executed = []
        for item in presses:
            for _ in range(1 if isinstance(item, WalkTo) else item.count):
                executed.append(item if isinstance(item, WalkTo) else item.button)
                self.x += 1
        return ActResult(tuple(executed), len(executed), None, f"Now at x={self.x}.", frames=24 * len(executed))


def test_a_cut_counts_a_walk_as_one_and_replay_reproduces_the_trial(tmp_path):
    config, game, model, trial, scenario = _setup(
        tmp_path, [RIGHT], 3, {"help": {"pathfinder": True}})
    game = WalkGame(60)
    walk = {"walk_to": [3, 0]}
    first = json.dumps({"reasoning": "go", "actions": [walk, {"button": "RIGHT", "count": 10}, {"button": "A"}, {"button": "B"}]})
    # 1 + 10 + 1 = 12 fit; the fourth item would make 13
    model = ScriptedModel([first, RIGHT, RIGHT])
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    recs = read_trial(trial.turns_path.parent).records
    assert recs[0].extra["presses_cut"] == {"asked": 13, "used": 12, "dropped": "B"} and recs[0].presses_requested == 13
    assert len(recs[0].actions) == 3 and game.x == 12 + 1 + 1
    # the trial replays identically, the cut included
    replayed = replay_trial(trial.turns_path.parent, WalkGame(60), scenario, idle_frames=30)
    assert replayed.reproduced, replayed.describe()


# ---- 5. a hint stays for a few turns ------------------------------------------------


def _hint_run(tmp_path, hint_turns, budget=6, *, script=None, game=None, text="Use the north door."):
    config, game_, model, trial, scenario = _setup(tmp_path, script or [RIGHT], budget, {"prompt": {"hint_turns": hint_turns}})
    operator = Operator(trial)
    (operator.dir / "hint.txt").write_text(text + "\n")
    result = run_trial(config, game or game_, model, trial, scenario, seed=11, idle_frames=30, operator=operator,
                       sleep=lambda s: None)
    return result, model, trial, config


def test_hint_turns_is_validated_with_a_default_of_ten():
    assert PromptConfig().hint_turns == 10 and PromptConfig(hint_turns=1).hint_turns == 1
    with pytest.raises(ConfigError):
        PromptConfig(hint_turns=0)
    with pytest.raises(ConfigError):
        parse_config({"prompt": {"hint_turn": 2}})


def test_a_hint_is_shown_for_exactly_hint_turns_turns_labelled_with_the_turn_it_was_given_on(tmp_path):
    _, model, trial, _ = _hint_run(tmp_path, 3)
    shown = ["Use the north door." in json.dumps(c["messages"]) for c in model.calls]
    assert shown == [True, True, True, False, False, False]
    assert "## Hint from a human\nUse the north door." in last_user_text(model.calls[0])  # the turn it is given: as before
    assert "## Hint from a human\n(hint given on turn 1) Use the north door." in last_user_text(model.calls[2])
    data = read_trial(trial.turns_path.parent)
    assert data.trial["assisted"] is True and data.trial["intervention_count"] == 1
    assert [r.intervention.kind if r.intervention else None for r in data.records[:4]] == ["hint", None, None, None]
    assert [[h["nth"] for h in r.extra.get("hints_shown", [])] for r in data.records] == [[1], [2], [3], [], [], []]
    assert data.records[1].extra["hints_shown"][0] == {"turn": 1, "text": "Use the north door.", "nth": 2}


def test_with_hint_turns_one_a_hint_is_shown_once_as_before(tmp_path):
    _, model, _, _ = _hint_run(tmp_path, 1, budget=3)
    assert ["Use the north door." in json.dumps(c["messages"]) for c in model.calls] == [True, False, False]


def test_several_hints_are_joined_newest_last(tmp_path):
    config, game, model, trial, scenario = _setup(tmp_path, [RIGHT], 5, {"prompt": {"hint_turns": 2}})

    class TwoHints(Operator):
        def __init__(self, trial):
            super().__init__(trial)
            self.polls = 0

        def poll(self):
            self.polls += 1
            if self.polls == 1:
                (self.dir / "hint.txt").write_text("First hint.\n")
            elif self.polls == 2:
                (self.dir / "hint.txt").write_text("Second hint.\n")
            return Operator.poll(self)

    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, operator=TwoHints(trial), sleep=lambda s: None)
    second = last_user_text(model.calls[1])
    assert "## Hint from a human\n(hint given on turn 1) First hint. Second hint." in second
    third = last_user_text(model.calls[2])
    assert "## Hint from a human\n(hint given on turn 2) Second hint." in third and "First hint" not in third
    assert "Hint from a human" not in last_user_text(model.calls[3])


def test_a_prompt_the_server_never_answered_does_not_use_up_a_hint_show(tmp_path):
    script = [ModelError("timeout", "slow"), RIGHT]
    _, model, trial, _ = _hint_run(tmp_path, 2, budget=4, script=script)
    shown = ["Use the north door." in json.dumps(c["messages"]) for c in model.calls]
    assert shown == [True, True, True, False]  # the lost prompt did not count
    recs = read_trial(trial.turns_path.parent).records
    assert recs[0].extra["hints_uncounted"] is True and "hints_uncounted" not in recs[1].extra


def test_pending_hints_survive_a_checkpoint_and_a_resume_keeps_them(tmp_path):
    config = parse_config({"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 2}, "help": {"notes": False},
                           "prompt": {"hint_turns": 3}}, base_dir=tmp_path)
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, 2)
    log = RunLog(config)
    first = log.trial(1, seed=11, idle_frames=30)
    operator = Operator(first)
    (operator.dir / "hint.txt").write_text("Use the north door.\n")
    run_trial(config, SaveGame(40), ScriptedModel([RIGHT]), first, scenario, seed=11, idle_frames=30, operator=operator,
              sleep=lambda s: None)
    latest = first.latest_checkpoint_path
    sidecar = json.loads(latest.with_name(latest.name + ".loop.json").read_text())
    assert sidecar["hints"] == [{"turn": 1, "text": "Use the north door.", "shown": 2}]   # shown twice so far

    second = log.trial(2, seed=12, idle_frames=0)
    model = ScriptedModel([RIGHT])
    scenario3 = dataclasses.replace(scenario, budget_turns=3)
    run_trial(config, SaveGame(40), model, second, scenario3, seed=12, idle_frames=0, sleep=lambda s: None,
              resume=ResumeFrom(latest, 2, 0, True))
    shown = ["Use the north door." in json.dumps(c["messages"]) for c in model.calls]
    assert shown == [True, False, False]  # the third and last show, then it is gone
    assert "(hint given on turn 1) Use the north door." in last_user_text(model.calls[0])
    data = read_trial(second.turns_path.parent)
    assert data.trial["assisted"] is True  # a hint was shown in this trial
    assert data.records[0].intervention.kind == "hint" and data.records[0].extra["hints_shown"][0]["nth"] == 3

    # resumed with fresh memory the hint is not carried
    third = log.trial(3, seed=13, idle_frames=0)
    model = ScriptedModel([RIGHT])
    run_trial(config, SaveGame(40), model, third, scenario3, seed=13, idle_frames=0, sleep=lambda s: None,
              resume=ResumeFrom(latest, 2, 0, False))
    assert "Use the north door." not in json.dumps(model.calls[0]["messages"])


# ---- 6. a comment copied from the last turn ------------------------------------------

SAID = "I've been stuck on this small tree for many turns."


def commented(comment, **fields):
    body = {"comment": comment, "reasoning": "go", "actions": [{"button": "RIGHT"}]}
    body.update(fields)
    return json.dumps(body)


def test_a_repeated_comment_is_shown_as_a_pointer_logged_and_not_sent_as_new(tmp_path):
    events = []
    config, game, model, trial, scenario = _setup(
        tmp_path, [commented(SAID), commented(SAID.upper() + " "), commented("A new thought."), commented(SAID)], 4,
        {"help": {"commentary": True}, "prompt": {"comments_in_history": True}})
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None,
              observer=lambda name, data: events.append((name, data)))
    recs = read_trial(trial.turns_path.parent).records
    assert recs[0].extra["comment"] == {"text": SAID, "cut": False}
    assert recs[1].extra["comment"]["repeated"] is True and recs[1].extra["comment"]["same_as_turn"] == 1
    assert recs[1].extra["comment"]["text"] == SAID.upper()  # kept in the log
    assert "repeated" not in recs[2].extra["comment"] and "repeated" not in recs[3].extra["comment"]  # 4 follows 3
    third = last_user_text(model.calls[2])
    assert f'Your comment: "{SAID}"' in third and "Your comment: (the same comment as turn 1)" in third
    assert third.count(SAID) == 1 and SAID.upper() not in third  # shown whole once
    replies = [d for name, d in events if name == "reply"]
    assert [r["comment"] for r in replies] == [SAID, None, "A new thought.", SAID]
    assert replies[1]["comment_repeat"] == 1 and "comment_repeat" not in replies[0]


def test_a_repeated_comment_never_costs_the_presses(tmp_path):
    config, game, model, trial, scenario = _setup(tmp_path, [commented(SAID)], 3, {"help": {"commentary": True}})
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    recs = read_trial(trial.turns_path.parent).records
    assert all(len(r.executed) == 1 and not r.skipped for r in recs) and game.x == 3
