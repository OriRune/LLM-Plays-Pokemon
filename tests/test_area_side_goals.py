"""WP4.7: the untried text in the area notice, a reflection when the area notice fires, and side goals.

Fake game and scripted models only (the emulator side of ``untried_text`` is tested in
``tests/test_explore.py``)."""
import dataclasses
import json

import pytest

from harness.core.config import HELP_SWITCHES, OPT_IN_SWITCHES, PRESETS, ConfigError, HelpConfig, parse_config
from harness.core.interfaces import Scenario
from harness.core.loop import run_trial
from harness.core.memory import MAX_SIDE_GOALS, KnowledgeBase
from harness.core.prompt import ReflectionReason, build_prompt, build_reflection_prompt, reflection_rules_text, rules_text
from harness.core.reply import (
    InvalidReply,
    parse_reflection,
    parse_reply,
    reply_schema,
    retry_message,
)
from harness.core.runlog import RunLog, read_trial
from tests.test_knowledge import ADAPTER_TEXT, build_kb, kb_config, sample_kb, transcript
from tests.test_loop import CorridorGame, ScriptedModel, last_user_text, reply
from tests.test_prompt import check_snapshot, make_history, observation

UNTRIED = "Not tried yet here: the door at (36,19). The old man at (34,11) has not been talked to."


def body(**fields):
    base = {"reasoning": "go", "actions": [{"button": "RIGHT"}]}
    base.update(fields)
    return json.dumps(base)


# ---- config -----------------------------------------------------------------------


def test_side_goals_is_an_opt_in_switch_in_no_preset_and_needs_the_knowledge_base():
    assert "side_goals" in HELP_SWITCHES and "side_goals" in OPT_IN_SWITCHES
    assert all(not preset["side_goals"] for preset in PRESETS.values())
    assert HelpConfig(preset="baseline", notes=False, knowledge_base=True, side_goals=True).side_goals
    assert not HelpConfig(preset="full").side_goals
    with pytest.raises(ConfigError, match="side_goals needs help.knowledge_base"):
        HelpConfig(preset="baseline", side_goals=True)
    with pytest.raises(ConfigError, match="side_goals needs help.knowledge_base"):
        HelpConfig(preset="full", side_goals=True)


# ---- reply ------------------------------------------------------------------------


def test_side_goals_in_a_reply_replace_the_list_and_are_cleaned():
    parsed = parse_reply(body(side_goals=["  Try the green   door ", "", "Talk to the man"]), knowledge=True, side_goals=True)
    assert parsed.side_goals == ("Try the green door", "Talk to the man") and parsed.side_goals_problem is None
    assert parse_reply(body(side_goals=[]), knowledge=True, side_goals=True).side_goals == ()   # clears the list
    absent = parse_reply(body(), knowledge=True, side_goals=True)
    assert absent.side_goals is None and absent.side_goals_problem is None
    assert parse_reply(body(side_goals=None), knowledge=True, side_goals=True).side_goals is None


@pytest.mark.parametrize("value, word", [
    ("go north", "must be a list of text, not a string"),
    ({"a": 1}, "not an object"),
    (["fine", 3], "side goal 2 must be text, not a number"),
    ([f"g{i}" for i in range(MAX_SIDE_GOALS + 1)], f"limit is {MAX_SIDE_GOALS}"),
])
def test_bad_side_goals_are_dropped_with_a_reason_and_the_presses_are_kept(value, word):
    parsed = parse_reply(body(side_goals=value, goals=["a goal"]), knowledge=True, side_goals=True)
    assert parsed.side_goals is None and word in parsed.side_goals_problem
    assert [p.button.value for p in parsed.presses] == ["RIGHT"] and parsed.goals == ("a goal",)


def test_side_goals_are_an_extra_field_when_the_switch_is_off():
    for kwargs in ({"knowledge": True}, {"knowledge": True, "side_goals": False}, {}):
        with pytest.raises(InvalidReply) as err:
            parse_reply(body(side_goals=["x"]), **kwargs)
        assert err.value.reason == "extra_field"
    with pytest.raises(InvalidReply):
        parse_reply(body(side_goals=["x"]), side_goals=True)        # without the knowledge base it is not offered


def test_schema_and_retry_message_name_side_goals_only_with_the_switch():
    assert "side_goals" not in reply_schema(knowledge=True)["properties"]
    schema = reply_schema(knowledge=True, side_goals=True)
    assert schema["properties"]["side_goals"] == {"type": "array", "maxItems": MAX_SIDE_GOALS, "items": {"type": "string"}}
    assert list(schema["properties"]).index("side_goals") < list(schema["properties"]).index("remember")
    error = InvalidReply("not_json", "x")
    assert "side_goals" not in retry_message(error, knowledge=True)
    assert 'side_goals' in retry_message(error, knowledge=True, side_goals=True)


def test_a_reflection_may_set_side_goals_when_the_switch_is_on():
    text = json.dumps({"reasoning": "r", "side_goals": ["the shop"], "goals": ["g"]})
    assert parse_reflection(text, side_goals=True).side_goals == ("the shop",)
    with pytest.raises(InvalidReply):
        parse_reflection(text)
    bad = parse_reflection(json.dumps({"reasoning": "r", "side_goals": "x"}), side_goals=True)
    assert bad.side_goals is None and bad.side_goals_problem


# ---- memory -----------------------------------------------------------------------


def test_side_goals_are_stored_replaced_capped_and_saved(tmp_path):
    k = KnowledgeBase(path=tmp_path / "knowledge.json", entry_tokens=5)
    changes = k.apply(["main goal"], [], turn=1, side_goals=["look at the door", "y" * 40])
    assert [x.kind for x in changes] == ["goals", "side_goals"] and changes[1].cut
    assert k.side_goals == ("look at the door", "y" * 17 + "...") and k.goals == ("main goal",)
    changes = KnowledgeBase(entry_tokens=5).apply(["g"], [], 1, side_goals=["a"])
    assert [(c.kind, c.old, c.new) for c in changes] == [("goals", [], ["g"]), ("side_goals", [], ["a"])]
    [c] = k.apply(None, [], turn=2, side_goals=["look at the door"])
    assert (c.kind, c.old, c.new) == ("side_goals", ["look at the door", "y" * 17 + "..."], ["look at the door"])
    assert c.line() == "side goals: look at the door"
    assert k.apply(None, [], turn=3, side_goals=["look at the door"]) == []          # unchanged
    [c] = k.apply(None, [], turn=4, side_goals=[f"g{i}" for i in range(8)])
    assert len(k.side_goals) == MAX_SIDE_GOALS and c.cut and "cut short" in c.notice
    [c] = k.apply(None, [], turn=5, side_goals=[])
    assert k.side_goals == () and c.line() == "side goals cleared"
    k.apply(None, [], turn=6, side_goals=["one"])
    back = KnowledgeBase.load(tmp_path / "knowledge.json")
    assert back.side_goals == ("one",) and back.goals == k.goals


def test_the_file_has_no_side_goals_key_until_there_are_some_and_old_files_load(tmp_path):
    k = KnowledgeBase(path=tmp_path / "knowledge.json")
    k.apply(["g"], [], turn=1)
    assert "side_goals" not in json.loads((tmp_path / "knowledge.json").read_text())      # byte-identical to before
    k.apply(None, [], turn=2, side_goals=["s"])
    assert json.loads((tmp_path / "knowledge.json").read_text())["side_goals"] == ["s"]
    old = tmp_path / "old.json"
    old.write_text(json.dumps({"v": 1, "goals": ["g"], "entries": []}))
    assert KnowledgeBase.load(old).side_goals == ()
    old.write_text(json.dumps({"v": 1, "goals": [], "entries": [], "side_goals": "nonsense"}))
    assert KnowledgeBase.load(old).side_goals == ()
    old.write_text(json.dumps({"v": 1, "goals": [], "entries": [], "side_goals": ["ok", 3, " "]}))
    assert KnowledgeBase.load(old).side_goals == ("ok",)


# ---- prompt -----------------------------------------------------------------------

SIDE_TITLE = "## Side goals: things to look at when you are near them"


def side_kb():
    k = sample_kb()
    k.apply(None, [], turn=10, side_goals=["Try the green door next to the shop", "Talk to the old man by the fountain"])
    return k


def test_rules_describe_the_side_goals_field_only_with_the_switch():
    off = rules_text(False, ADAPTER_TEXT, knowledge=True)
    on = rules_text(False, ADAPTER_TEXT, knowledge=True, side_goals=True)
    assert "side_goals" not in off and off == rules_text(False, ADAPTER_TEXT, knowledge=True, side_goals=False)
    assert '"side_goals": optional. A second list, apart from your goals' in on
    assert "They do not replace your goals" in on and "Take an entry off once you have looked at it" in on
    assert f"At most {MAX_SIDE_GOALS}" in on
    assert on.index('"goals": optional') < on.index('"side_goals": optional') < on.index('"remember": optional')
    example = next(line for line in on.splitlines() if line.startswith("{") and '"side_goals"' in line)
    parse_reply(example, knowledge=True, side_goals=True)                  # the example is itself valid
    assert rules_text(False, ADAPTER_TEXT, side_goals=True) == rules_text(False, ADAPTER_TEXT)   # needs knowledge
    assert '"side_goals"' not in reflection_rules_text(ADAPTER_TEXT)
    assert '"side_goals"' in reflection_rules_text(ADAPTER_TEXT, side_goals=True)


def test_side_goals_section_comes_right_after_the_goals():
    config = kb_config(side_goals=True)
    p = build_kb(config, None, knowledge=side_kb())
    names = [n for n, _ in p.sections]
    assert names.index("side_goals") == names.index("goals") + 1 == names.index("knowledge") - 1
    assert f"{SIDE_TITLE}\n- Try the green door next to the shop\n- Talk to the old man by the fountain\n\n## What you know" in p.text
    empty = build_kb(config, None, knowledge=KnowledgeBase())
    assert f"{SIDE_TITLE}\n(none)" in empty.text


def test_without_the_switch_the_prompt_is_the_same_whatever_the_knowledge_holds():
    config = kb_config()
    plain = build_kb(config, None, knowledge=sample_kb())
    with_side = build_kb(config, None, knowledge=side_kb())
    assert plain.text == with_side.text and "ide goals" not in plain.text
    assert "side_goals" not in [n for n, _ in with_side.sections]


def test_snapshot_side_goals_turn():
    config = kb_config(side_goals=True)
    obs = observation(facts_text="Location: Town A\nPosition: x=6, y=4, facing up\nMode: overworld",
                      dialog_text="Hello! The shop is closed today.")
    p = build_kb(config, None, knowledge=side_kb(), observation=obs, feedback="Moved 2 of 5 steps up, then blocked at (6,4).")
    check_snapshot("side_goals_turn", p.text)


def test_the_reflection_shows_and_may_set_the_side_goals_under_the_switch():
    config = kb_config(reflection=True, side_goals=True)
    reason = ReflectionReason(event="a battle ended", turns=3, first=False)
    on = build_reflection_prompt(config, ADAPTER_TEXT, observation(), side_kb(), transcript(), reason)
    assert SIDE_TITLE in on.text and '"side_goals"' in on.messages[0]["content"]
    off = build_reflection_prompt(kb_config(reflection=True), ADAPTER_TEXT, observation(), side_kb(), transcript(), reason)
    assert "ide goals" not in off.text and "side_goals" not in off.messages[0]["content"]


# ---- the notice and the reflection ------------------------------------------------


def test_untried_text_joins_the_notice_only_with_loop_detection_and_the_exploration_map():
    for switches, shown in ((dict(), True), (dict(exploration_map=False), False), (dict(loop_detection=False), False)):
        config = kb_config("full", notes=False, **switches)
        p = build_kb(config, None, nudge="Area notice.", untried=UNTRIED)
        assert (f"## Notice\nArea notice. {UNTRIED}" in p.text) is shown
        assert (UNTRIED in p.text) is shown
    config = kb_config("full", notes=False)
    assert UNTRIED not in build_kb(config, None, nudge="Area notice.").text           # not given: not shown
    assert UNTRIED not in build_kb(config, None, untried=UNTRIED).text                # no notice, no text


def reason_text(config, **fields):
    reason = ReflectionReason(turns=12, first=False, **fields)
    return dict(build_reflection_prompt(config, ADAPTER_TEXT, observation(), sample_kb(), transcript(), reason).sections)["reason"]


def test_area_reflection_reason_says_what_happened_and_the_untried_text_follows_the_switch():
    full = kb_config("full", notes=False, reflection=True)
    text = reason_text(full, area=12, untried=UNTRIED)
    assert ("You have stayed around the same part of this place for 12 turns and met almost nothing new. "
            "The idea behind what you are trying may be wrong. " + UNTRIED) in text
    assert UNTRIED not in reason_text(kb_config("full", notes=False, reflection=True, exploration_map=False), area=12, untried=UNTRIED)
    assert "12 turns" not in reason_text(kb_config("full", notes=False, reflection=True, loop_detection=False), area=12, untried=UNTRIED)


class AreaGame(CorridorGame):
    """The corridor with novelty tokens (one per tile) and an untried text."""

    def observe(self):
        return dataclasses.replace(super().observe(), novelty=frozenset({"map:0", f"tile:{self.x}"}),
                                   explored_text=f"EXPLORED up to x={self.x}", untried_text=UNTRIED)


REFLECT_OK = json.dumps({"reasoning": "I have been pacing.", "goals": ["leave the corridor"], "remember": []})


class Routing:
    """Turn calls and reflection calls (those with a max_tokens override) follow their own scripts."""

    def __init__(self, turns, reflections=(REFLECT_OK,)):
        self.turns, self.reflections, self.calls = ScriptedModel(turns), ScriptedModel(reflections), []

    def complete(self, messages, *, seed, schema=None, max_tokens=None):
        kind = "turn" if max_tokens is None else "reflection"
        self.calls.append({"kind": kind, "messages": messages, "schema": schema})
        return (self.turns if kind == "turn" else self.reflections).complete(messages, seed=seed, schema=schema, max_tokens=max_tokens)

    def of(self, kind):
        return [c for c in self.calls if c["kind"] == kind]


def play(tmp_path, turns, *, help_=None, stuck=None, budget=8, reflections=(REFLECT_OK,), observer=None, game=None):
    data = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 4},
            "help": {"preset": "full", "notes": False, "knowledge_base": True, **(help_ or {})},
            "stuck": {"area_turns": 3, "area_min_new": 1, **(stuck or {})}}
    config = parse_config(data, base_dir=tmp_path)
    game = game or AreaGame(length=20)
    model = Routing(turns, reflections)
    trial = RunLog(config).trial(1, seed=11, idle_frames=0)
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, budget)
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, sleep=lambda s: None, observer=observer)
    return result, game, model, read_trial(trial.turns_path.parent).records, trial


PACE = [reply([{"button": "RIGHT"}]), reply([{"button": "LEFT"}])]
KB_RIGHT = json.dumps({"reasoning": "go", "actions": [{"button": "RIGHT"}]})
KB_LEFT = json.dumps({"reasoning": "go", "actions": [{"button": "LEFT"}]})
KB_PACE = [KB_RIGHT, KB_LEFT]


def test_the_area_notice_carries_the_untried_text_into_the_prompt_and_the_log(tmp_path):
    _, _, model, records, _ = play(tmp_path, KB_PACE, help_={"reflection": False})
    fired = [r for r in records if "area" in r.extra["stuck"]["events"]]
    assert fired and all(r.extra["untried_text"] == UNTRIED for r in fired)
    first = fired[0].turn
    notice = f"For the last 3 turns you have stayed around the same part of this place and met almost nothing new."
    prompt = last_user_text(model.of("turn")[first - 1])
    assert f"## Notice\n{notice}" in prompt and UNTRIED in prompt and "idea behind what you are trying may be wrong" in prompt
    assert records[first - 1].nudge.endswith("may be wrong.")                 # what the detector said, without the untried text
    quiet = last_user_text(model.of("turn")[first - 2])
    assert UNTRIED not in quiet and "extra" and "untried_text" not in records[first - 2].extra


def test_the_untried_text_is_not_shown_without_the_exploration_map(tmp_path):
    _, _, model, records, _ = play(tmp_path, KB_PACE, help_={"reflection": False, "exploration_map": False})
    assert any("area" in r.extra["stuck"]["events"] for r in records)
    assert UNTRIED not in json.dumps([c["messages"] for c in model.calls])
    assert "For the last 3 turns" in json.dumps([c["messages"] for c in model.calls])
    assert all(r.extra.get("untried_text") == UNTRIED for r in records if "area" in r.extra["stuck"]["events"])   # still logged


def test_an_area_notice_starts_a_reflection_on_the_next_turn(tmp_path):
    events = []
    result, _, model, records, _ = play(tmp_path, KB_PACE, help_={"reflection": True}, budget=8,
                                        observer=lambda name, data: events.append((name, dict(data))))
    fired = [r.turn for r in records if "area" in r.extra["stuck"]["events"]]
    reflected = {r.turn: r.extra["reflection"] for r in records if "reflection" in r.extra}
    assert fired[0] in reflected and "area" in reflected[fired[0]]["trigger"].split("+")
    info = reflected[fired[0]]
    assert "You have stayed around the same part of this place for 3 turns and met almost nothing new." in info["prompt"]
    assert UNTRIED in info["prompt"] and info["changes"] and info["invalid_reason"] is None
    calls = [n for n, _ in events]
    i = calls.index("reflection_call")
    assert calls[i - 1] == "turn_end" and calls[i + 2] == "turn_start"             # between the turns, like the others
    assert events[i][1]["trigger"] == info["trigger"] and result.reflections >= 1
    # the reflection runs after the notice's turn: the next prompt already holds what it changed
    assert "1. leave the corridor" in last_user_text(model.of("turn")[fired[0]])


def test_no_area_reflection_without_the_switch_or_with_loop_detection_off(tmp_path):
    _, _, model, records, _ = play(tmp_path / "a", KB_PACE, help_={"reflection": False})
    assert not model.of("reflection") and all("reflection" not in r.extra for r in records)
    _, _, model, records, _ = play(tmp_path / "b", KB_PACE, help_={"reflection": True, "loop_detection": False})
    assert any("area" in r.extra["stuck"]["events"] for r in records)          # the detector still counts it
    assert all("area" not in r.extra["reflection"]["trigger"] for r in records if "reflection" in r.extra)
    assert not [r for r in records if "reflection" in r.extra and r.extra["reflection"]["trigger"] == "area"]
    assert "3 turns and met almost nothing new" not in json.dumps([c["messages"] for c in model.calls])


def test_the_area_reflection_does_not_disturb_the_press_count_or_the_log_order(tmp_path):
    _, game, _, records, _ = play(tmp_path, KB_PACE, help_={"reflection": True}, budget=8)
    assert [r.turn for r in records] == list(range(1, 9)) and game.x in (0, 1)


# ---- side goals through the loop ----------------------------------------------------


def side_reply(side_goals, **fields):
    return json.dumps({"reasoning": "go", "actions": [{"button": "RIGHT"}], "side_goals": side_goals, **fields})


def test_side_goals_are_applied_logged_shown_and_sent_to_the_observer(tmp_path):
    events = []
    turns = [side_reply(["Try the door at the end"], goals=["walk right"]), KB_RIGHT,
             side_reply(["Talk to the sign"]), KB_RIGHT]
    _, _, model, records, trial = play(tmp_path, turns, help_={"reflection": False, "side_goals": True}, budget=4,
                                       stuck={"area_turns": 40}, observer=lambda name, data: events.append((name, dict(data))))
    first = records[0].extra["knowledge"]["changes"]
    assert [(c["kind"], c["old"], c["new"]) for c in first] == [
        ("goals", [], ["walk right"]), ("side_goals", [], ["Try the door at the end"])]
    [second] = [c for c in records[2].extra["knowledge"]["changes"]]
    assert (second["kind"], second["old"], second["new"]) == ("side_goals", ["Try the door at the end"], ["Talk to the sign"])
    assert records[1].extra["knowledge"]["changes"] == []
    assert f"{SIDE_TITLE}\n(none)" in last_user_text(model.calls[0])
    assert f"{SIDE_TITLE}\n- Try the door at the end" in last_user_text(model.calls[1])
    assert f"{SIDE_TITLE}\n- Talk to the sign" in last_user_text(model.calls[3])
    assert '"side_goals": optional' in model.calls[0]["messages"][0]["content"]
    assert json.loads(trial.knowledge_path.read_text())["side_goals"] == ["Talk to the sign"]
    starts = [d for n, d in events if n == "turn_start"]
    assert [d["side_goals"] for d in starts] == [[], ["Try the door at the end"], ["Try the door at the end"], ["Talk to the sign"]]
    assert starts[3]["knowledge"]["side_goals"] == ["Talk to the sign"]
    knowledge = [d for n, d in events if n == "knowledge"]
    assert knowledge[0]["changes"] == ["goals: walk right", "side goals: Try the door at the end"]
    assert knowledge[0]["side_goals"] == ["Try the door at the end"] and knowledge[0]["goals"] == ["walk right"]


def test_bad_side_goals_never_cost_the_presses_and_the_model_is_told(tmp_path):
    turns = [side_reply("go north"), KB_RIGHT]
    _, game, model, records, _ = play(tmp_path, turns, help_={"reflection": False, "side_goals": True}, budget=2,
                                      stuck={"area_turns": 40})
    assert game.x == 2 and not records[0].skipped and records[0].invalid_reason is None
    assert "must be a list of text" in records[0].extra["knowledge"]["side_goals_problem"]
    assert "Your side goals must be a list of text" in last_user_text(model.calls[1])
    assert records[0].extra["knowledge"]["changes"] == []


def test_without_the_switch_a_side_goals_field_is_an_invalid_reply_and_nothing_else_changes(tmp_path):
    events = []
    _, _, model, records, _ = play(tmp_path, [side_reply(["x"]), KB_RIGHT], help_={"reflection": False}, budget=1,
                                   stuck={"area_turns": 40}, observer=lambda n, d: events.append((n, d)))
    assert records[0].attempts[0].invalid_reason == "extra_field"
    assert "side_goals" not in json.dumps(model.calls[0]["messages"])
    start = [d for n, d in events if n == "turn_start"][0]
    assert "side_goals" not in start and "side_goals" not in start["knowledge"]


def test_a_reflection_can_set_the_side_goals(tmp_path):
    turns = [KB_RIGHT, KB_RIGHT, KB_RIGHT]
    refl = json.dumps({"reasoning": "r", "side_goals": ["the sign", "the end"]})
    _, _, model, records, trial = play(tmp_path, turns, help_={"reflection": True, "side_goals": True}, budget=3,
                                       reflections=(refl,), stuck={"area_turns": 40}, game=_Reflecting())
    info = next(r.extra["reflection"] for r in records if "reflection" in r.extra)
    assert [(c["kind"], c["new"]) for c in info["changes"]] == [("side_goals", ["the sign", "the end"])]
    assert json.loads(trial.knowledge_path.read_text())["side_goals"] == ["the sign", "the end"]


class _Reflecting(AreaGame):
    def __init__(self):
        super().__init__(length=20)
        self.acts = 0

    def act(self, presses, *, auto_advance_text=False):
        self.acts += 1
        result = super().act(presses, auto_advance_text=auto_advance_text)
        return dataclasses.replace(result, reflect="a battle ended") if self.acts == 1 else result


def test_side_goals_travel_with_a_checkpoint(tmp_path):
    _, _, _, _, trial = play(tmp_path, [side_reply(["a door"])] + [KB_RIGHT] * 3, help_={"reflection": False, "side_goals": True},
                             budget=4, stuck={"area_turns": 40})
    checkpoint = trial.checkpoint_path(turn=4)
    saved = json.loads(checkpoint.with_name(checkpoint.name + ".knowledge.json").read_text())
    assert saved["side_goals"] == ["a door"]
    assert KnowledgeBase.load(checkpoint.with_name(checkpoint.name + ".knowledge.json")).side_goals == ("a door",)
