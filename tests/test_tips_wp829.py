"""WP8.29: tips scoped to places, the operator's tips during a run, the section's voice, and the tip library.

Unit tests for the place matcher, the config, the prompt, the operator's payloads and the tip book; the
loop on the fake game (shown only in their places, turns that run out, on and off, removal, refusals, the
assisted mark, checkpoints, resume, checkpoint_load); the command line; the library. No ROM, no server."""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from harness.__main__ import main
from harness.core.config import Config, ConfigError, HelpConfig, PromptConfig, load_config, parse_config, write_config
from harness.core.interfaces import Observation, Scenario
from harness.core.loop import TIP_KINDS, Operator, ResumeFrom, run_trial
from harness.core.memory import KnowledgeBase
from harness.core.operator import KINDS, read_commands, read_status, write_command
from harness.core.prompt import TIPS_TITLE, ReflectionReason, build_reflection_prompt
from harness.core.runlog import ASSISTING_KINDS, INTERVENTION_KINDS, RunLog, read_trial
from harness.core.tips import (
    VOICES, Tip, TipBook, TipEntry, load_library, operator_tip, place_matches, plain_form, tip_payload,
    tip_ref, tips_title,
)
from tests.test_loop import RIGHT, CorridorGame, ScriptedModel, last_user_text, setup
from tests.test_operator import Script
from tests.test_prompt import ADAPTER_TEXT, build, observation

ROOT = Path(__file__).resolve().parent.parent
MOON = "Mt. Moon, the way through: take the ladder at (5,10)."
CATCH = "Throw a Poké Ball when the foe's HP is low."


# ---- the place matcher --------------------------------------------------------------------------------


@pytest.mark.parametrize("place, location, expected", [
    ("Mt. Moon", "Mt. Moon", True),
    ("Mt. Moon", "Mt. Moon - B1F (north-west part)", True),
    ("Mt. Moon", "Mt. Moon - 1F", True),
    ("Route 4", "Route 4 (middle part)", True),
    ("Route 4", "Route 4 - Pokémon Center 1F", True),
    ("route 4", "ROUTE 4 (west part)", True),                       # case
    ("Pokemon Center", "Pokémon Center 1F", False),                  # not a part: another name
    ("Viridian City - Pokemon Center 1F", "Viridian City - Pokémon Center 1F", True),   # accents
    ("Viridian City - Pokémon Center 1F", "viridian city - pokemon center 1f", True),
    ("Route 2", "Route 22", False),                                  # never a false prefix
    ("Route 2", "Route 22 (east part)", False),
    ("Route 2", "Route 2 - Viridian Forest North Entrance", True),
    ("Mt. Moon", "Mt. Moonlight", False),
    ("Mt. Moon - B1F", "Mt. Moon - B1F (south-east part)", True),
    ("Mt. Moon - B2F", "Mt. Moon - B1F (south-east part)", False),
    ("Mt.  Moon", "Mt. Moon - 1F", True),                            # white space folded
    ("Mt. Moon", None, False),
    ("Mt. Moon", "", False),
    ("Route 4 (west part)", "Route 4 (west part)", True),
    ("Route 4 (west part)", "Route 4", True),                        # no part named yet: may be it
    ("Route 4 (west part)", "Route 4 (middle part)", False),         # another part
    ("Route 4 (west part)", "Route 4 - Pokémon Center 1F", False),   # a sub-place, not the part
    ("Route 4 (west part)", "Route 44", False),
])
def test_place_matches(place, location, expected):
    assert place_matches(place, location) is expected


def test_a_tip_without_places_is_shown_everywhere_and_one_with_places_only_there():
    assert Tip("x").shown_at(None) and Tip("x").shown_at("Anywhere")
    t = Tip("x", ("Mt. Moon", "Route 4"))
    assert t.shown_at("Route 4 (west part)") and t.shown_at("Mt. Moon - B2F") and not t.shown_at("Pewter City")
    assert not t.shown_at(None)


# ---- the config ---------------------------------------------------------------------------------------


def test_plain_string_tips_load_as_before_and_tables_add_places():
    config = parse_config({"help": {"tips": True}, "prompt": {"tips": [
        " A tip. ", {"text": MOON, "places": ["Mt. Moon", "Route 4"]}, {"text": "No places."}]}})
    assert config.prompt.tips == ("A tip.", Tip(MOON, ("Mt. Moon", "Route 4")), "No places.")
    assert config.prompt.tips_voice == "operator"
    # the same Config as a list of strings when no table has places
    plain = parse_config({"help": {"tips": True}, "prompt": {"tips": ["A tip.", "No places."]}})
    assert plain == parse_config({"help": {"tips": True}, "prompt": {"tips": ["A tip.", {"text": "No places."}]}})
    assert PromptConfig().tips == () and PromptConfig().tips_voice == "operator"


@pytest.mark.parametrize("bad, words", [
    ({"places": ["Mt. Moon"]}, "needs text"),
    ({"text": "x", "turns": 5}, "turns is for the operator"),
    ({"text": "x", "where": ["a"]}, "unknown key 'where'"),
    ({"text": "x", "places": []}, "empty list"),
    ({"text": "x", "places": [3]}, "expected a string"),
    ({"text": "x", "places": [""]}, "must not be empty"),
    ({"text": "two\nlines"}, "one tip is one line"),
    ({"text": ""}, "must not be empty"),
    (5, "expected a string or a table"),
])
def test_bad_tip_tables_are_refused_with_a_clear_error(bad, words):
    with pytest.raises(ConfigError, match="prompt.tips") as err:
        parse_config({"help": {"tips": True}, "prompt": {"tips": ["fine", bad]}})
    assert words in str(err.value) and "prompt.tips[1]" in str(err.value)


def test_a_tip_table_is_written_to_config_toml_and_read_back_equal(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[help]\npreset = "full"\ntips = true\n\n[prompt]\ntips_voice = "thought"\n'
                    'tips = ["Plain.", { text = "Say \\"hi\\".", places = ["Mt. Moon", "Route 4"] }]\n', encoding="utf-8")
    first = load_config(path)
    write_config(first, tmp_path / "out.toml")
    text = (tmp_path / "out.toml").read_text(encoding="utf-8")
    assert 'tips = ["Plain.", { text = "Say \\"hi\\".", places = ["Mt. Moon", "Route 4"] }]' in text
    assert 'tips_voice = "thought"' in text
    assert load_config(tmp_path / "out.toml") == first


def test_the_voice_must_be_one_line_of_text():
    for bad in ("", "  ", "two\nlines", 3):
        with pytest.raises(ConfigError, match="prompt.tips_voice"):
            PromptConfig(tips_voice=bad)
    assert PromptConfig(tips_voice="  Whispers   in the dark ").tips_voice == "Whispers in the dark"


def test_every_config_in_configs_loads_and_writes_as_before_but_for_the_voice_line(tmp_path):
    """Each committed config loads; its written TOML holds ``tips_voice = "operator"`` and its tips exactly as
    the file gives them (the full before/after comparison was made by hand for WP8.29: 111 files, only that
    line added)."""
    from harness.core.config import to_toml

    for path in sorted((ROOT / "configs").rglob("*.toml")):
        config = load_config(path)
        text = to_toml(config)
        assert text.count('tips_voice = "operator"') == 1, path
        # a config with a scoped tip (configs/long_strata_qwen4_moon_menu.toml) writes it back as a table that reads equal
        again = tmp_path / path.name
        again.write_text(text, encoding="utf-8")
        assert load_config(again).prompt.tips == config.prompt.tips, path


# ---- the prompt ---------------------------------------------------------------------------------------


def tips_config(*tips, voice="operator", **switches) -> Config:
    return Config(help=HelpConfig(preset="full", tips=True, **switches), prompt=PromptConfig(tips=tips, tips_voice=voice))


def test_a_scoped_config_tip_is_shown_only_in_its_places(tmp_path):
    config = tips_config("Everywhere.", Tip(MOON, ("Mt. Moon",)))
    inside = build(config, tmp_path, observation=observation(location="Mt. Moon - B1F (north part)"))
    outside = build(config, tmp_path, observation=observation(location="Pewter City"))
    assert dict(inside.sections)["tips"] == f"## {TIPS_TITLE}\n- Everywhere.\n- {MOON}"
    assert dict(outside.sections)["tips"] == f"## {TIPS_TITLE}\n- Everywhere."
    only_moon = tips_config(Tip(MOON, ("Mt. Moon",)))
    assert "tips" not in dict(build(only_moon, tmp_path, observation=observation(location="Pewter City")).sections)


@pytest.mark.parametrize("voice, title", [
    ("operator", "Tips from the person running this game"),
    ("thought", "A thought comes to you"),
    ("voice", "A voice from the deep tells you"),
    ("memory", "Something your grandma told you comes back to you"),
    ("Your rival's taunt echoes", "Your rival's taunt echoes"),
])
def test_the_voice_names_the_section_in_the_prompt_and_the_reflection(tmp_path, voice, title):
    assert tips_title(voice) == title and (voice not in VOICES or VOICES[voice] == title)
    config = tips_config("A tip.", voice=voice, notes=False, knowledge_base=True, reflection=True)
    p = build(config, tmp_path)
    assert dict(p.sections)["tips"] == f"## {title}\n- A tip."
    kb = KnowledgeBase()
    kb.apply(["Find the nurse"], [], 1)
    r = build_reflection_prompt(config, ADAPTER_TEXT, observation(), kb, [], ReflectionReason("a battle ended"), turn=9)
    assert f"## {title}\n- A tip." in r.messages[1]["content"][0]["text"]


def test_tips_given_to_build_prompt_replace_the_configs_and_need_no_switch(tmp_path):
    config = Config(help=HelpConfig(preset="full"))
    p = build(config, tmp_path, tips=[Tip("From the operator.", source="operator")])
    assert dict(p.sections)["tips"] == f"## {TIPS_TITLE}\n- From the operator."
    assert [n for n, _ in p.sections][1] == "tips"
    assert "tips" not in dict(build(config, tmp_path, tips=[]).sections)


# ---- the operator's payloads and the tip book ---------------------------------------------------------


def test_operator_tip_reads_json_and_plain_text():
    t = operator_tip(tip_payload(MOON, ("Mt. Moon", "Route 4"), 50), 7)
    assert t == Tip(MOON, ("Mt. Moon", "Route 4"), 50, "operator", 7)
    t = operator_tip("Go north.\nplaces: Route 22, Route 2\nturns: 3", 2)
    assert (t.text, t.places, t.turns) == ("Go north.", ("Route 22", "Route 2"), 3)
    assert operator_tip(plain_form(Tip("Plain.")), 1) == Tip("Plain.", (), None, "operator", 1)  # empty lines: nothing
    assert operator_tip("  Two\nlines  ", 1).text == "Two lines"
    for bad, words in [("", "must not be empty"), ('{"text": "x", "turns": 0}', "at least 1"),
                       ('{"text": "x", "colour": 1}', "unknown fields"), ("{broken", "not valid JSON"),
                       ("x\nturns: many", "turns"), ("places: A\nturns: 2", "must not be empty")]:
        with pytest.raises(ValueError, match=words):
            operator_tip(bad, 1)
    assert tip_ref("#3") == 3 and tip_ref(" 12 ") == 12 and tip_ref("ALL", allow_all=True) == "all"
    for bad in ("all", "0", "x", ""):
        with pytest.raises(ValueError):
            tip_ref(bad)


def test_the_tip_book_numbers_turns_off_edits_counts_and_ends_tips():
    book = TipBook(["Config one.", Tip("Config two.", ("Mt. Moon",))], config_on=True)
    assert [e.id for e in book.entries] == [1, 2] and not book.changed
    assert [e.id for e in book.shown_at("Mt. Moon - 1F")] == [1, 2] and [e.id for e in book.shown_at("Town")] == [1]
    added = book.add(Tip("For two turns.", turns=2, source="operator", added=3))
    assert added.id == 3 and book.changed and added.turns_left == 2
    book.set_on(1, False)
    assert [e.id for e in book.shown_at("Town")] == [3]
    assert book.set_on(1, False)[1] is False
    assert book.count(book.shown_at("Town")) == [] and book.get(3).shown == 1
    [ended] = book.count(book.shown_at("Town"))
    assert ended.id == 3 and [e.id for e in book.entries] == [1, 2]
    before, after = book.edit(2, Tip("Edited.", turns=4), 9)
    assert before.tip.text == "Config two." and after.tip == Tip("Edited.", (), 4, "config", None) and after.edited == 9
    assert book.add(Tip("New.", source="operator")).id == 4  # numbers are never given again
    assert [e.id for e in book.remove("all")] == [1, 2, 4] and book.entries == []
    with pytest.raises(ValueError, match="no tip #7"):
        book.get(7)
    assert TipBook(["x"], config_on=False).entries == []


def test_the_book_is_restored_whole_under_the_same_config_and_only_the_operators_otherwise():
    book = TipBook(["A.", "B."], config_on=True)
    book.set_on(2, False)
    book.add(Tip("Op.", ("Route 4",), 5, "operator", 3)).shown = 2
    state = json.loads(json.dumps(book.state()))
    same = TipBook(["A.", "B."], config_on=True)
    carried = same.restore(state)
    assert [(e.id, e.on, e.shown) for e in same.entries] == [(1, True, 0), (2, False, 0), (3, True, 2)]
    assert [e.id for e in carried] == [2, 3] and same.changed and same.next_id == 4
    other = TipBook(["Other."], config_on=True)
    other.restore(state)
    assert [(e.id, e.tip.text, e.on) for e in other.entries] == [(1, "Other.", True), (2, "Op.", True)]
    assert TipBook().restore({"entries": "nonsense"}) == [] and TipEntry.from_json({"id": "x"}) is None
    assert TipEntry.from_json({"id": 3, "text": "x", "turns": 2, "shown": 2}) is None  # used up


def test_tip_kinds_are_in_every_list_the_operator_console_names():
    for kind in TIP_KINDS:
        assert kind in KINDS and kind in INTERVENTION_KINDS and kind in ASSISTING_KINDS
    assert "tip_ended" in INTERVENTION_KINDS and "tip_ended" not in ASSISTING_KINDS and "tip_ended" not in KINDS


# ---- the loop on the fake game ------------------------------------------------------------------------


class PlacesGame(CorridorGame):
    """The corridor whose first tiles are Route 4 and the rest Mt. Moon."""

    def observe(self):
        obs = super().observe()
        place = "Route 4 (west part)" if self.x < 2 else "Mt. Moon - B1F (north part)"
        return dataclasses.replace(obs, location=place)


def play(tmp_path, batches, *, budget=5, overrides=None, game=None, script=(RIGHT,), events=None, **kw):
    config, default_game, model, trial, scenario = setup(tmp_path, list(script), budget=budget, pass_milestone=None,
                                                         length=20, overrides=overrides)
    game = game or PlacesGame(20)
    operator = Operator(trial)
    for kind, text in batches:
        write_command(operator.dir, kind, text)
    observer = (lambda name, data: events.append((name, dict(data)))) if events is not None else None
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, operator=operator,
                       sleep=lambda s: None, observer=observer, **kw)
    return result, game, model, trial


def shown(model, text):
    return [text in last_user_text(c) for c in model.calls]


def test_an_operator_tip_is_shown_with_tips_off_only_in_its_places_and_marks_the_trial_assisted(tmp_path):
    events: list = []
    _, _, model, trial = play(tmp_path, [("tip", tip_payload(MOON, ["Mt. Moon"]))], events=events)
    # turns 1 and 2 begin on Route 4 (x=0, 1), turns 3.. in Mt. Moon
    assert shown(model, MOON) == [False, False, True, True, True]
    assert f"## {TIPS_TITLE}\n- {MOON}" in last_user_text(model.calls[2])
    data = read_trial(trial.turns_path.parent)
    assert data.trial["assisted"] is True
    assert [i["kind"] for i in data.interventions] == ["tip"] and "#1 [operator]" in data.interventions[0]["detail"]
    assert data.records[0].intervention.kind == "tip" and data.records[0].extra["operator"][0]["kind"] == "tip"
    assert data.records[0].extra["tips_shown"] == [] and data.records[2].extra["tips_shown"] == [
        {"id": 1, "text": MOON, "source": "operator", "places": ["Mt. Moon"]}]
    starts = [d for n, d in events if n == "turn_start"]
    assert starts[0]["tips"][0]["shown_now"] is False and starts[2]["tips"][0]["shown_now"] is True
    [op] = [d for n, d in events if n == "operator"]
    assert op["kind"] == "tip" and op["tips"][0]["text"] == MOON and op["refused"] is None


def test_a_trial_with_tip_commands_replays(tmp_path):
    from harness.core.runner import replay_trial

    _, _, _, trial = play(tmp_path, [("tip", "Go on.\nturns: 2"), ("tip_off", "1")], budget=3)
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, 3)
    replayed = replay_trial(trial.turns_path.parent, PlacesGame(20), scenario, idle_frames=0)
    assert replayed.reproduced, replayed.describe()


def test_a_tip_with_turns_ends_after_that_many_turns_that_showed_it(tmp_path):
    payload = tip_payload(MOON, ["Mt. Moon"], 2)
    events: list = []
    _, _, model, trial = play(tmp_path, [("tip", payload)], budget=6, events=events)
    assert shown(model, MOON) == [False, False, True, True, False, False]   # not counted on Route 4
    data = read_trial(trial.turns_path.parent)
    assert [r.extra["tips_shown"][0]["turns_left"] for r in data.records[2:4]] == [2, 1]
    assert data.records[3].extra["tips_ended"][0]["id"] == 1 and "tips_shown" not in data.records[4].extra
    assert [i["kind"] for i in data.interventions] == ["tip", "tip_ended"]
    assert data.trial["intervention_count"] == 1   # the end does not help the model
    assert any(n == "tips" and d["tips"] == [] and "ended" in d["note"] for n, d in events)


def test_a_config_tip_turned_off_and_on_and_removed_by_the_operator(tmp_path):
    overrides = {"help": {"tips": True}, "prompt": {"tips": ["Config tip."]}}
    config, game, model, trial, scenario = setup(tmp_path, [RIGHT], budget=5, pass_milestone=None, length=20,
                                                 overrides=overrides)
    operator = Operator(trial)

    class Turns(Operator):
        polls = 0

        def poll(self):
            Turns.polls += 1
            cmd = {2: ("tip_off", "1"), 3: ("tip_on", "1"), 4: ("tip_remove", "1")}.get(Turns.polls)
            if cmd:
                write_command(self.dir, *cmd)
            return Operator.poll(self)

    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, operator=Turns(trial), sleep=lambda s: None)
    assert shown(model, "Config tip.") == [True, False, True, False, False]
    data = read_trial(trial.turns_path.parent)
    assert [i["kind"] for i in data.interventions] == ["tip_off", "tip_on", "tip_remove"]
    assert data.trial["assisted"] is True
    assert data.records[0].extra["tips_shown"] == [{"id": 1, "text": "Config tip.", "source": "config"}]
    assert "tips_shown" not in data.records[4].extra   # the book is empty


def test_config_tips_alone_do_not_assist_and_runs_without_tips_log_nothing_new(tmp_path):
    _, _, model, trial = play(tmp_path / "a", [], overrides={"help": {"tips": True}, "prompt": {"tips": ["Config tip."]}})
    data = read_trial(trial.turns_path.parent)
    assert data.trial["assisted"] is False and all(r.extra["tips_shown"][0]["text"] == "Config tip." for r in data.records)
    _, _, model, trial = play(tmp_path / "b", [])
    data = read_trial(trial.turns_path.parent)
    assert not any("tips_shown" in r.extra or "tips_ended" in r.extra for r in data.records)
    assert "## Tips" not in last_user_text(model.calls[0])


def test_refused_tip_commands_change_nothing_and_do_not_assist(tmp_path):
    _, _, model, trial = play(tmp_path, [("tip_off", "4"), ("tip", "places: Mt. Moon"), ("tip_remove", "all"),
                                         ("tip_edit", "2\nNew text.")], budget=2)
    data = read_trial(trial.turns_path.parent)
    assert data.trial["assisted"] is False and data.interventions == []
    refused = [op["refused"] for op in data.records[0].extra["operator"]]
    assert refused == ["no tip #4 (tips now: none)", "text: must not be empty", "there are no tips to remove",
                       "no tip #2 (tips now: none)"]


def test_an_edit_replaces_the_tip_and_counts_its_turns_again(tmp_path):
    _, _, model, trial = play(tmp_path, [("tip", "Old words.\nturns: 1"), ("tip_edit", "1\n" + tip_payload("New words.", (), 3))],
                              budget=5)
    assert shown(model, "Old words.") == [False] * 5 and shown(model, "New words.") == [True, True, True, False, False]
    data = read_trial(trial.turns_path.parent)
    assert [i["kind"] for i in data.interventions] == ["tip", "tip_edit", "tip_ended"]
    edit = data.records[0].extra["operator"][1]
    assert edit["before"]["text"] == "Old words." and edit["tip"]["text"] == "New words." and edit["tip"]["edited"] == 1


def test_the_status_file_lists_the_tips(tmp_path):
    config, game, model, trial, scenario = setup(tmp_path, [RIGHT], budget=2, pass_milestone=None, length=20)
    operator = Operator(trial)
    script = Script(operator.dir, game, [[("tip", "Look north.\nturns: 9")], [("resume", "")]])
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, operator=operator, sleep=script,
              start_paused=True)
    status = read_status(operator.dir)   # written when the loop paused and resumed, as before
    assert status["tips"] == ["#1 [operator, 9 turns left] Look north."]


# ---- checkpoints, resume, checkpoint_load -------------------------------------------------------------


def test_tips_survive_a_checkpoint_and_a_resume_keeps_them_unless_memory_is_fresh(tmp_path):
    from tests.test_resume import SaveGame

    config = parse_config({"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 2},
                           "help": {"notes": False, "tips": True}, "prompt": {"tips": ["Config tip."]}}, base_dir=tmp_path)
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, 2)
    log = RunLog(config)
    first = log.trial(1, seed=11, idle_frames=30)
    operator = Operator(first)
    write_command(operator.dir, "tip", tip_payload("Operator tip.", (), 5))
    write_command(operator.dir, "tip_off", "1")
    run_trial(config, SaveGame(40), ScriptedModel([RIGHT]), first, scenario, seed=11, idle_frames=30, operator=operator,
              sleep=lambda s: None)
    latest = first.latest_checkpoint_path
    sidecar = json.loads(latest.with_name(latest.name + ".loop.json").read_text())
    assert sidecar["tips"]["config"] == ["Config tip."]
    assert [(e["id"], e["on"], e["shown"]) for e in sidecar["tips"]["entries"]] == [(1, False, 0), (2, True, 2)]

    second = log.trial(2, seed=12, idle_frames=0)
    model = ScriptedModel([RIGHT])
    scenario4 = dataclasses.replace(scenario, budget_turns=4)
    run_trial(config, SaveGame(40), model, second, scenario4, seed=12, idle_frames=0, sleep=lambda s: None,
              resume=ResumeFrom(latest, 2, 0, True))
    assert shown(model, "Operator tip.") == [True, True, True, False] and shown(model, "Config tip.") == [False] * 4
    data = read_trial(second.turns_path.parent)
    assert data.trial["assisted"] is True   # carried tips were given by a human
    assert sorted(i["kind"] for i in data.interventions) == ["tip", "tip_ended", "tip_off"]
    assert all(i["turn"] == 3 for i in data.interventions if i["kind"] != "tip_ended")

    third = log.trial(3, seed=13, idle_frames=0)
    model = ScriptedModel([RIGHT])
    run_trial(config, SaveGame(40), model, third, scenario4, seed=13, idle_frames=0, sleep=lambda s: None,
              resume=ResumeFrom(latest, 2, 0, False))
    assert shown(model, "Operator tip.") == [False] * 4 and shown(model, "Config tip.") == [True] * 4
    assert read_trial(third.turns_path.parent).trial["assisted"] is False

    # a checkpoint made before the operator touched the tips keeps no book
    plain = log.trial(4, seed=14, idle_frames=0)
    run_trial(config, SaveGame(40), ScriptedModel([RIGHT]), plain, scenario, seed=14, idle_frames=0, sleep=lambda s: None)
    cp = plain.latest_checkpoint_path
    assert "tips" not in json.loads(cp.with_name(cp.name + ".loop.json").read_text())


def test_a_checkpoint_load_sets_the_tips_back_to_the_configs(tmp_path):
    overrides = {"help": {"tips": True}, "prompt": {"tips": ["Config tip."]}, "run": {"checkpoint_interval": 1}}
    config, game, model, trial, scenario = setup(tmp_path, [RIGHT], budget=4, pass_milestone=None, length=20,
                                                 overrides=overrides)

    class Turns(Operator):
        polls = 0

        def poll(self):
            Turns.polls += 1
            if Turns.polls == 1:
                write_command(self.dir, "tip", "Operator tip.")
                write_command(self.dir, "tip_off", "1")
            elif Turns.polls == 3:
                write_command(self.dir, "checkpoint_load", "turn_000001.state")
            return Operator.poll(self)

    events: list = []
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, operator=Turns(trial), sleep=lambda s: None,
              observer=lambda n, d: events.append((n, dict(d))))
    assert shown(model, "Operator tip.") == [True, True, False, False]
    assert shown(model, "Config tip.") == [False, False, True, True]
    data = read_trial(trial.turns_path.parent)
    load = [op for op in data.records[2].extra["operator"] if op["kind"] == "checkpoint_load"][0]
    assert load["tips_reset"] == 2
    [loaded] = [d for n, d in events if n == "operator" and d["kind"] == "checkpoint_load"]
    assert [t["text"] for t in loaded["tips"]] == ["Config tip."]


# ---- the command line ---------------------------------------------------------------------------------


def test_the_command_line_sends_each_tip_command(tmp_path, capsys):
    trial = tmp_path / "trial_1"
    (trial / "operator").mkdir(parents=True)
    assert main(["operator", str(trial), "tip", "Go", "north.", "--places", "Mt. Moon, Route 4", "--turns", "50"]) == 0
    assert main(["operator", str(trial), "tip_edit", "3", "New", "words."]) == 0
    assert main(["operator", str(trial), "tip_off", "2"]) == 0
    assert main(["operator", str(trial), "tip_on", "#2"]) == 0
    assert main(["operator", str(trial), "tip_remove", "all"]) == 0
    got = [(c.kind, c.text) for c in read_commands(trial / "operator")]
    assert got[0] == ("tip", json.dumps({"text": "Go north.", "places": ["Mt. Moon", "Route 4"], "turns": 50}))
    assert got[1] == ("tip_edit", "3\n" + json.dumps({"text": "New words."}))
    assert got[2:] == [("tip_off", "2"), ("tip_on", "#2"), ("tip_remove", "all")]
    assert operator_tip(got[0][1], 1).places == ("Mt. Moon", "Route 4")
    for args in (["tip"], ["tip_edit", "x", "words"], ["tip_off", "all"], ["tip_on"], ["tip", "x", "--turns", "0"]):
        assert main(["operator", str(trial), *args]) == 2
    assert read_commands(trial / "operator") == []


# ---- the library --------------------------------------------------------------------------------------


def test_the_seeded_library_holds_the_bench_tips_as_written(tmp_path):
    lib, problems = load_library(ROOT / "tips")
    assert problems == []
    by_file = {t.file: t for t in lib}
    assert {"catch.toml", "mt_moon_route.toml", "swap_training.toml"} <= set(by_file)   # measured tips may join
    sources = {"mt_moon_route.toml": "bench_or_qwen4_tip_moon.toml", "catch.toml": "bench_strata_qwen4_tip_catch.toml",
               "swap_training.toml": "bench_strata_qwen4_tip_swap.toml"}
    for name, config in sources.items():
        assert load_config(ROOT / "configs" / config).prompt.tips == (by_file[name].tip.text,)
    assert by_file["mt_moon_route.toml"].tip.places == ("Mt. Moon", "Route 4 (west part)", "Route 4 - Pokémon Center 1F")
    assert by_file["catch.toml"].tip.places == () and by_file["swap_training.toml"].tip.places == ()
    assert all(t.tip.source == "operator" and t.tip.turns is None for t in lib)


def test_a_library_file_may_hold_a_list_and_bad_entries_are_reported_and_skipped(tmp_path):
    (tmp_path / "a.toml").write_text('[[tip]]\nname = "One"\ntext = "First."\nturns = 3\n\n'
                                     '[[tip]]\ntext = "Second."\nplaces = ["Route 4"]\n\n[[tip]]\ntext = ""\n', encoding="utf-8")
    (tmp_path / "b.toml").write_text("not = [valid", encoding="utf-8")
    (tmp_path / "c.toml").write_text('text = "x"\ncolour = 1\n', encoding="utf-8")
    lib, problems = load_library(tmp_path)
    assert [(t.name, t.tip.text, t.tip.places, t.tip.turns) for t in lib] == [
        ("One", "First.", (), 3), ("a", "Second.", ("Route 4",), None)]
    assert len(problems) == 3 and problems[0].startswith("a.toml tip 3") and problems[1].startswith("b.toml")
    assert "unknown keys colour" in problems[2]
    assert load_library(tmp_path / "missing") == ([], [])
