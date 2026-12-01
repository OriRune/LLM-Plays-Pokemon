"""``goal_check`` and ``event_log``: the core half (the fake game stands in for the adapter).

``goal_check``: under each goal or side goal, what the adapter says is at its coordinates now
(``Adapter.spot_of``). ``event_log``: ``Observation.events_text`` in a section before the goals. Both
are asked for and logged whatever the switches say, and shown only under their switch, in the turn's
prompt and in the reflection's.
"""
from __future__ import annotations

import dataclasses

import pytest

from harness.core.config import ConfigError, HelpConfig, parse_config
from harness.core.interfaces import Scenario
from harness.core.loop import run_trial
from harness.core.memory import KnowledgeBase
from harness.core.prompt import EVENTS_TITLE, ReflectionReason, build_reflection_prompt
from harness.core.runlog import RunLog, read_trial
from tests.test_goal_upkeep import RoomsGame
from tests.test_knowledge_loop import REFLECT_OK, RoutingModel, kb_reply
from tests.test_loop import last_user_text
from tests.test_prompt import ADAPTER_TEXT, build, make_config, observation, section

NOTE = "Here, (5,14) is open ground with nobody on it."
EVENTS = 'turn 3, Room: the bag gained PARCEL. "Take this to the professor."'
KB_ON = dict(notes=False, knowledge_base=True, side_goals=True)


def kb():
    k = KnowledgeBase()
    k.apply(["Read the sign at (5,14)", "Talk to the man"], [], turn=3, place="Room", side_goals=["Look at (5,14) again"])
    return k


def test_the_note_is_a_line_under_its_goal_only_with_the_switch(tmp_path):
    notes = {"Read the sign at (5,14)": NOTE, "Look at (5,14) again": "Here, (5,14)  is\nopen ground."}
    on = build(make_config(**KB_ON, goal_check=True), tmp_path, knowledge=kb(), goal_notes=notes, turn=9)
    goals = section(on, "goals")
    assert f"1. Read the sign at (5,14)  [written turn 3, while in Room]\n     ({NOTE})\n2. Talk to the man" in goals
    assert "- Look at (5,14) again  [written turn 3, while in Room]\n     (Here, (5,14) is open ground.)" in section(on, "side_goals")
    off = build(make_config(**KB_ON), tmp_path, knowledge=kb(), goal_notes=notes, turn=9)
    assert "open ground" not in off.text
    assert "open ground" not in build(make_config(**KB_ON, goal_check=True), tmp_path, knowledge=kb(), turn=9).text


def test_the_events_come_before_the_goals_only_with_the_switch(tmp_path):
    obs = observation(events_text=EVENTS)
    on = build(make_config(**KB_ON, event_log=True), tmp_path, knowledge=kb(), observation=obs)
    names = [name for name, _ in on.sections]
    assert section(on, "events") == f"## {EVENTS_TITLE}\n{EVENTS}" and names.index("events") < names.index("goals")
    assert "PARCEL" not in build(make_config(**KB_ON), tmp_path, knowledge=kb(), observation=obs).text
    assert "events" not in dict(build(make_config(**KB_ON, event_log=True), tmp_path, knowledge=kb()).sections)   # nothing yet
    plain = build(make_config(event_log=True), tmp_path, observation=obs)       # no knowledge base: still shown
    assert EVENTS in section(plain, "events")


def test_the_reflection_shows_both(tmp_path):
    obs, reason = observation(events_text=EVENTS), ReflectionReason(turns=4)
    notes = {"Read the sign at (5,14)": NOTE}
    config = make_config(**KB_ON, reflection=True, goal_check=True, event_log=True)
    on = build_reflection_prompt(config, ADAPTER_TEXT, obs, kb(), [], reason, turn=9, goal_notes=notes)
    assert f"\n     ({NOTE})" in dict(on.sections)["goals"] and EVENTS in dict(on.sections)["events"]
    off = build_reflection_prompt(make_config(**KB_ON, reflection=True), ADAPTER_TEXT, obs, kb(), [], reason, turn=9,
                                  goal_notes=notes)
    assert "open ground" not in off.text and "PARCEL" not in off.text


def test_each_switch_needs_what_it_reads():
    for bad in (dict(goal_check=True), dict(goal_check=True, notes=False, knowledge_base=True, ram_facts=False),
                dict(event_log=True, ram_facts=False)):
        with pytest.raises(ConfigError):
            HelpConfig(**bad)
    HelpConfig(goal_check=True, notes=False, knowledge_base=True)
    HelpConfig(event_log=True)


# ---- through the loop ---------------------------------------------------------------


class SpotGame(RoomsGame):
    """Says what is at (5,14), and lists one event from its third observation on."""

    def __init__(self):
        super().__init__()
        self.asked: list[str] = []
        self.observed = 0

    def spot_of(self, text):
        self.asked.append(text)
        return NOTE if "(5,14)" in text else None

    def observe(self):
        self.observed += 1
        obs = super().observe()
        return dataclasses.replace(obs, events_text=EVENTS) if self.observed >= 3 else obs


class BrokenSpotGame(RoomsGame):
    def spot_of(self, text):
        raise RuntimeError("the map is not read yet")


def run(tmp_path, game, turns, reflections=(REFLECT_OK,), budget=3, **help_):
    data = {"run": {"runs_dir": str(tmp_path / "runs")}, "help": {"notes": False, "knowledge_base": True, **help_}}
    config = parse_config(data, base_dir=tmp_path)
    model = RoutingModel(turns, reflections)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, budget)
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    return model, read_trial(trial.turns_path.parent).records


TURNS = [kb_reply(goals=["Read the sign at (5,14)", "Talk to the man"]), kb_reply(), kb_reply()]


def test_the_loop_asks_logs_and_shows_under_the_switches(tmp_path):
    model, records = run(tmp_path / "on", SpotGame(), TURNS, goal_check=True, event_log=True)
    shown = last_user_text(model.of("turn")[2])
    assert f"1. Read the sign at (5,14)  [written turn 1, while in Corridor]\n     ({NOTE})\n2. Talk to the man" in shown
    assert f"## {EVENTS_TITLE}\n{EVENTS}" in shown and EVENTS not in last_user_text(model.of("turn")[1])
    assert records[2].extra["goal_notes"] == {"Read the sign at (5,14)": NOTE}
    assert "goal_notes" not in records[0].extra                       # no goal yet on the first prompt
    assert records[2].extra["events_text"] == EVENTS and records[0].extra["events_text"] is None

    model, records = run(tmp_path / "off", SpotGame(), TURNS)
    shown = last_user_text(model.of("turn")[2])
    assert "open ground" not in shown and "PARCEL" not in shown       # the switches rule what is shown,
    assert records[2].extra["goal_notes"] == {"Read the sign at (5,14)": NOTE}   # not what is logged
    assert records[2].extra["events_text"] == EVENTS


def test_an_adapter_without_spot_of_or_with_a_broken_one_shows_nothing(tmp_path):
    for game in (RoomsGame(), BrokenSpotGame()):
        model, records = run(tmp_path / type(game).__name__, game, TURNS, goal_check=True)
        assert "1. Read the sign at (5,14)  [written turn 1, while in Corridor]\n2. Talk to the man" in last_user_text(
            model.of("turn")[2])
        assert all("goal_notes" not in r.extra for r in records)


class AboutGame(RoomsGame):
    """Records the place it is given with each goal."""

    def __init__(self):
        super().__init__()
        self.given: list[tuple[str, str | None]] = []

    def place_of(self, text):
        return "Corridor" if "(5,14)" in text else None

    def spot_of(self, text, about=None):
        self.given.append((text, about))
        return f"In {about}, (5,14) is a sign." if about else None


def test_the_goals_place_is_passed_to_the_adapter(tmp_path):
    game = AboutGame()
    model, records = run(tmp_path, game, TURNS, goal_check=True)
    assert ("Read the sign at (5,14)", "Corridor") in game.given and ("Talk to the man", None) in game.given
    assert "\n     (In Corridor, (5,14) is a sign.)" in last_user_text(model.of("turn")[2])


ASKED = '54 turns ago, in Viridian City - Mart, the clerk: "Can I get you to take it to him?" (Oak\'s Parcel is still in your bag.)'


def test_what_the_game_asked_sits_right_before_the_goals_only_with_the_switch(tmp_path):
    from harness.core.prompt import ASKED_TITLE
    obs = observation(asked_text=ASKED, events_text=EVENTS)
    on = build(make_config(**KB_ON, asked_line=True, event_log=True), tmp_path, knowledge=kb(), observation=obs)
    names = [name for name, _ in on.sections]
    assert section(on, "asked") == f"## {ASKED_TITLE}\n{ASKED}"
    assert names.index("events") < names.index("asked") == names.index("goals") - 1
    assert "take it to him" not in build(make_config(**KB_ON), tmp_path, knowledge=kb(), observation=obs).text
    refl = build_reflection_prompt(make_config(**KB_ON, reflection=True, asked_line=True), ADAPTER_TEXT, obs, kb(), [],
                                   ReflectionReason(turns=4), turn=9)
    assert ASKED in dict(refl.sections)["asked"]
    with pytest.raises(ConfigError):
        HelpConfig(asked_line=True, ram_facts=False)
    with pytest.raises(ConfigError):
        HelpConfig(goal_review=True, notes=False, knowledge_base=True)      # needs reflection
