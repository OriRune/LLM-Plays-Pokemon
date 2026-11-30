"""WP8.4: the optional ``comment`` in a reply (switch ``commentary``): config, reply, prompt, history, loop."""
import dataclasses
import json

import pytest

from harness.core.config import (
    HELP_SWITCHES,
    OPT_IN_SWITCHES,
    PRESETS,
    ConfigError,
    HelpConfig,
    PromptConfig,
    parse_config,
)
from harness.core.interfaces import Button, Press
from harness.core.loop import run_trial
from harness.core.memory import History, HistoryEntry, cut_text
from harness.core.prompt import build_prompt, rules_text
from harness.core.reply import REPLY_SCHEMA, InvalidReply, parse_reply, reply_schema
from harness.core.runlog import read_trial
from tests.test_loop import RIGHT, last_user_text, reply, run
from tests.test_prompt import M_FEEDBACK, M_STOP, ADAPTER_TEXT, build, check_snapshot, make_config, make_history, make_notes, observation

COMMENT = "A bakery I have not seen before, and the door is open."


def shown_back(config):
    """``config`` with ``prompt.comments_in_history`` on (off by default since WP4.10)."""
    return dataclasses.replace(config, prompt=dataclasses.replace(config.prompt, comments_in_history=True))


def body(**fields):
    obj = {"comment": COMMENT, "reasoning": "Walk in.", "actions": [{"button": "UP", "count": 2}]}
    obj.update(fields)
    return json.dumps(obj)


# ---- config -----------------------------------------------------------------------


def test_commentary_is_an_opt_in_switch_in_no_preset():
    assert "commentary" in HELP_SWITCHES and "commentary" in OPT_IN_SWITCHES
    assert all(not preset["commentary"] for preset in PRESETS.values())


def test_commentary_needs_no_other_switch_and_works_with_notes_or_the_knowledge_base():
    assert HelpConfig(preset="baseline", commentary=True).commentary
    assert HelpConfig(preset="baseline", commentary=True).notes
    assert HelpConfig(preset="baseline", notes=False, knowledge_base=True, commentary=True).commentary
    assert not HelpConfig(preset="full").commentary
    with pytest.raises(ConfigError):
        HelpConfig(preset="baseline", commentary="yes")


def test_comment_cap_has_a_default_and_is_validated():
    assert PromptConfig().comment_tokens == 60
    assert PromptConfig(comment_tokens=20).comment_tokens == 20
    with pytest.raises(ConfigError):
        PromptConfig(comment_tokens=0)
    with pytest.raises(ConfigError):
        parse_config({"prompt": {"comment_token": 20}})  # a misspelt key is still an error
    with pytest.raises(ConfigError):
        parse_config({"help": {"comentary": True}})


# ---- reply ------------------------------------------------------------------------


def test_a_comment_is_read_and_flattened():
    parsed = parse_reply(body(comment="  A bakery.\n\nThe door   is open. "), commentary=True)
    assert parsed.comment == "A bakery. The door is open." and parsed.comment_problem is None
    assert [(p.button, p.count) for p in parsed.presses] == [(Button.UP, 2)]


@pytest.mark.parametrize("fields", [{"comment": None}, {"comment": ""}, {"comment": "  \n "}])
def test_an_empty_or_null_comment_means_no_comment(fields):
    parsed = parse_reply(body(**fields), commentary=True)
    assert parsed.comment is None and parsed.comment_problem is None


def test_a_reply_without_a_comment_is_fine():
    text = json.dumps({"reasoning": "r", "actions": [{"button": "A"}]})
    parsed = parse_reply(text, commentary=True)
    assert parsed.comment is None and parsed.comment_problem is None


@pytest.mark.parametrize("value, kind", [(7, "a number"), (["a"], "a list"), ({"x": 1}, "an object"), (True, "a boolean")])
def test_a_comment_of_the_wrong_type_is_dropped_and_the_presses_are_kept(value, kind):
    parsed = parse_reply(body(comment=value), commentary=True)
    assert parsed.comment is None and kind in parsed.comment_problem and "left out" in parsed.comment_problem
    assert parsed.presses == (Press(Button.UP, 2),)


def test_a_long_comment_is_kept_whole_by_the_parser_and_cut_by_the_loop():
    long = "word " * 200
    assert parse_reply(body(comment=long), commentary=True).comment == long.strip()


def test_a_comment_sent_while_the_switch_is_off_is_an_extra_field():
    with pytest.raises(InvalidReply) as info:
        parse_reply(body())
    assert info.value.reason == "extra_field" and "comment" in info.value.message
    with pytest.raises(InvalidReply):
        parse_reply(body(), knowledge=True)


def test_a_comment_works_with_the_knowledge_fields():
    parsed = parse_reply(body(goals=["g"], remember=[{"name": "a", "text": "b"}]), knowledge=True, commentary=True)
    assert parsed.comment == COMMENT and parsed.goals == ("g",) and parsed.note is None
    with pytest.raises(InvalidReply):  # note is still not offered with the knowledge base
        parse_reply(body(note="n"), knowledge=True, commentary=True)


def test_note_still_works_beside_a_comment():
    assert parse_reply(body(note="n"), commentary=True).note == "n"


def test_the_schema_lists_the_comment_first_only_with_the_switch():
    assert reply_schema() is REPLY_SCHEMA and "comment" not in REPLY_SCHEMA["properties"]
    on = reply_schema(commentary=True)
    assert list(on["properties"])[0] == "comment" and on["required"] == ["reasoning", "actions"]
    assert "note" in on["properties"]
    both = reply_schema(knowledge=True, commentary=True)
    assert list(both["properties"])[:3] == ["comment", "reasoning", "actions"] and "note" not in both["properties"]
    assert "goals" in both["properties"]
    assert "comment" not in reply_schema(knowledge=True)["properties"]


# ---- prompt -----------------------------------------------------------------------


def test_the_rules_describe_the_comment_first_and_show_it_in_the_example():
    rules = rules_text(True, ADAPTER_TEXT, commentary=True)
    assert rules.index('- "comment"') < rules.index('- "reasoning"') < rules.index('- "actions"') < rules.index('- "note"')
    example = rules[rules.index("Example of a valid answer:"):]
    assert example.splitlines()[1].startswith('{"comment": "')
    assert "Leave it out when you have nothing new to say" in rules
    assert rules_text(True, ADAPTER_TEXT, commentary=False) == rules_text(True, ADAPTER_TEXT)
    assert "comment" not in rules_text(True, ADAPTER_TEXT).lower()


def test_the_comment_wording_names_no_game():
    on = rules_text(True, "", commentary=True)
    off = rules_text(True, "")
    added = on.replace(off, "") if off in on else on
    for word in ("pokémon", "pokemon", "pikachu", "oak", "gym", "pallet", "ball"):
        assert word not in added.lower()


def test_with_the_switch_off_the_prompt_is_the_same_whatever_the_history_holds(tmp_path):
    config = make_config("baseline")
    plain = build(config, tmp_path)
    history = History.from_config(config)
    for entry in make_history(config).entries:
        history.add(dataclasses.replace(entry, comment="A remark."))
    assert build(config, tmp_path, history=history).text == plain.text
    assert "comment" not in plain.text.lower()


def test_the_history_shows_each_turns_comment_when_the_switch_is_on(tmp_path):
    config = shown_back(make_config("baseline", commentary=True))
    history = History.from_config(config)
    for turn, comment in ((5, "First remark."), (6, None), (7, "Third remark.")):
        history.add(HistoryEntry(turn, (Press(Button.UP, 3),), (Button.UP,), M_STOP, M_FEEDBACK, comment=comment))
    text = build(config, tmp_path, history=history).text
    turns = text.split("## Recent turns, oldest first\n")[1].split("\n\n")[0].splitlines()
    assert turns[0].endswith('Your comment: "First remark."')
    assert "Your comment" not in turns[1]
    assert turns[2].endswith('Your comment: "Third remark."')


def test_the_history_comment_shows_without_the_feedback_switch_too(tmp_path):
    config = shown_back(make_config("baseline", commentary=True, action_feedback=False))
    history = History.from_config(config)
    history.add(HistoryEntry(5, (Press(Button.UP, 3),), (Button.UP,), None, "fb", comment="Hm."))
    text = build(config, tmp_path, history=history).text
    assert 'Turn 5: UP x3 Your comment: "Hm."' in text


def test_by_default_comments_are_not_shown_back_and_the_rules_do_not_say_they_are(tmp_path):
    config = make_config("baseline", commentary=True)
    assert config.prompt.comments_in_history is False
    history = History.from_config(config)
    history.add(HistoryEntry(5, (Press(Button.UP, 3),), (Button.UP,), M_STOP, M_FEEDBACK, comment="I see the man."))
    prompt = build(config, tmp_path, history=history)
    assert "I see the man" not in prompt.text and "Your comment" not in prompt.text
    rules = prompt.messages[0]["content"]
    assert '"comment": optional.' in rules and "listed with your recent turns" not in rules
    on = build(shown_back(config), tmp_path, history=history)
    assert 'Your comment: "I see the man."' in on.text
    assert "Your recent comments are listed with your recent turns, so you do not repeat yourself." in on.messages[0]["content"]


def commented_history(config) -> History:
    history = History.from_config(config)
    for turn, comment in ((5, "A bakery I have not seen before."), (6, None), (7, "Stuck against this wall again; time to try something new.")):
        history.add(HistoryEntry(turn, (Press(Button.UP, 3), Press(Button.A)), (Button.UP, Button.UP), M_STOP, M_FEEDBACK, comment=comment))
    return history


def test_snapshot_commentary_with_notes(tmp_path):
    config = shown_back(make_config("baseline", commentary=True))
    prompt = build(config, tmp_path, history=commented_history(config))
    check_snapshot("commentary_notes", prompt.text)


def test_snapshot_commentary_with_the_knowledge_base(tmp_path):
    from harness.core.memory import KnowledgeBase

    config = shown_back(make_config("baseline", notes=False, knowledge_base=True, commentary=True))
    kb = KnowledgeBase()
    kb.apply(["see the town"], [], 1)
    prompt = build(config, tmp_path, history=commented_history(config), knowledge=kb, knowledge_notice="Your comment was too long and was cut short.")
    check_snapshot("commentary_knowledge", prompt.text)


def test_a_notice_about_the_comment_is_shown_with_only_commentary_on(tmp_path):
    config = make_config("baseline", commentary=True, action_feedback=False)
    text = build(config, tmp_path, knowledge_notice="Your comment was too long and was cut short.").text
    assert "## About your last answer\nYour comment was too long" in text
    assert "## About your memory" not in text
    off = build(make_config("baseline", action_feedback=False), tmp_path, knowledge_notice="x").text
    assert "About your" not in off


# ---- loop -------------------------------------------------------------------------


def with_commentary(**prompt):
    return {"help": {"commentary": True}, "prompt": prompt}


def comment_reply(comment, actions=None, **fields):
    obj = {"comment": comment, "reasoning": "go", "actions": actions or [{"button": "RIGHT"}]}
    obj.update(fields)
    return json.dumps(obj)


def records(trial):
    return read_trial(trial.turns_path.parent).records


def test_a_comment_is_logged_shown_back_in_the_history_and_sent_to_the_observer(tmp_path):
    from tests.test_loop import ScriptedModel, setup

    config, game, _, trial, scenario = setup(tmp_path, [], budget=3, pass_milestone=None, length=20,
                                             overrides=with_commentary(comments_in_history=True))
    model = ScriptedModel([comment_reply("A long corridor, and it goes on."), RIGHT, comment_reply("Still the corridor. Same as before.")])
    events = []
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None,
                       observer=lambda name, data: events.append((name, dict(data))))
    recs = records(trial)
    assert recs[0].extra["comment"] == {"text": "A long corridor, and it goes on.", "cut": False}
    assert "comment" not in recs[1].extra
    assert recs[2].extra["comment"]["text"] == "Still the corridor. Same as before."
    assert "A long corridor" in recs[0].reply_raw  # the reply is logged as it came
    assert game.x == 3 and result.invalid_replies == 0
    replies = [d for n, d in events if n == "reply"]
    assert [d["comment"] for d in replies] == ["A long corridor, and it goes on.", None, "Still the corridor. Same as before."]
    second, third = (last_user_text(c) for c in model.calls[1:3])
    assert 'Your comment: "A long corridor, and it goes on."' in second
    assert second.count("Your comment") == 1 and third.count("Your comment") == 1  # turn 2 had none
    assert "comment" in model.calls[0]["messages"][0]["content"]


def test_by_default_a_comment_is_logged_and_sent_to_the_observer_but_never_shown_back(tmp_path):
    from tests.test_loop import ScriptedModel, setup

    config, game, _, trial, scenario = setup(tmp_path, [], budget=3, pass_milestone=None, length=20, overrides=with_commentary())
    said = "I see a man who looks like the professor."
    model = ScriptedModel([comment_reply(said), comment_reply(said), RIGHT])
    events = []
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None,
              observer=lambda name, data: events.append((name, dict(data))))
    recs = records(trial)
    assert recs[0].extra["comment"] == {"text": said, "cut": False}
    assert recs[1].extra["comment"]["repeated"] is True and recs[1].extra["comment"]["same_as_turn"] == 1
    replies = [d for n, d in events if n == "reply"]
    assert replies[0]["comment"] == said and replies[1]["comment"] is None and replies[1]["comment_repeat"] == 1
    assert all("looks like the professor" not in last_user_text(c) for c in model.calls)
    assert all("Your comment" not in last_user_text(c) for c in model.calls)


def test_without_the_switch_the_rules_do_not_ask_for_a_comment_and_nothing_is_logged(tmp_path):
    result, game, model, trial = run(tmp_path, [RIGHT], budget=1, pass_milestone=None, length=20)
    assert '"comment"' not in model.calls[0]["messages"][0]["content"]
    assert "comment" not in records(trial)[0].extra


def test_a_too_long_comment_is_cut_logged_in_full_and_the_model_is_told(tmp_path):
    long = "This is a very long remark about the corridor. " * 6
    result, game, model, trial = run(tmp_path, [comment_reply(long), RIGHT], budget=2, pass_milestone=None, length=20,
                                     overrides=with_commentary(comment_tokens=10, comments_in_history=True))
    info = records(trial)[0].extra["comment"]
    kept, was_cut = cut_text(long.strip(), 10)
    assert was_cut and info == {"text": kept, "cut": True, "original": long.strip()} and len(kept) <= 40
    assert game.x == 2  # the presses ran
    second = last_user_text(model.calls[1])
    assert "Your comment was too long and was cut short" in second
    assert f'Your comment: "{kept}"' in second and long.strip() not in second
    assert "Your comment was too long" not in last_user_text(model.calls[1]).split("Result of your last action")[0]


def test_a_comment_that_is_not_text_is_dropped_but_the_presses_still_run(tmp_path):
    result, game, model, trial = run(tmp_path, [comment_reply(["a", "b"]), RIGHT], budget=2, pass_milestone=None, length=20,
                                     overrides=with_commentary())
    rec = records(trial)[0]
    assert rec.invalid_reason is None and not rec.skipped and rec.attempts == []
    assert rec.extra["comment"]["text"] is None and "a list" in rec.extra["comment"]["problem"]
    assert game.x == 2 and result.invalid_replies == 0 and result.skipped_turns == 0
    second = last_user_text(model.calls[1])
    assert "Your comment must be text, not a list, so it was left out." in second
    assert "Your comment:" not in second.split("Recent turns")[1].split("##")[0]


def test_a_comment_while_the_switch_is_off_is_an_invalid_reply_like_any_unlisted_field(tmp_path):
    result, game, model, trial = run(tmp_path, [comment_reply("hello"), RIGHT], budget=1, pass_milestone=None, length=20)
    rec = records(trial)[0]
    assert result.invalid_replies == 1 and rec.attempts[0].invalid_reason == "extra_field"
    assert game.x == 1  # the retry (which has no comment) went through


def test_the_schema_for_a_runtime_that_takes_one_lists_the_comment(tmp_path):
    result, game, model, trial = run(tmp_path, [comment_reply("hi")], budget=1, pass_milestone=None, length=20,
                                     overrides={"help": {"commentary": True}, "model": {"json_schema": True}})
    assert list(model.calls[0]["schema"]["properties"])[0] == "comment"
