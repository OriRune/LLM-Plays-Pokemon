"""WP8.28: the goal menu. Under ``goal_menu`` the reflection an area notice or an escalation starts is preceded,
for a goal held long enough, by one closed question: keep it, take one of a few goals made only from texts the
prompt of that turn showed, or write one's own. Fake game and scripted models; no ROM, no emulator, no server."""
import dataclasses
import json
from types import SimpleNamespace

import pytest

from harness.core.config import ConfigError, parse_config
from harness.core.goal_menu import (GOAL_MENU_SEED_OFFSET, Candidate, HeldGoal, choose_candidates, chosen_text,
                                    held_goals, menu_prompt)
from harness.core.interfaces import Scenario
from harness.core.loop import _Trial, call_seed, run_trial
from harness.core.memory import KnowledgeBase
from harness.core.model_client import ModelError
from harness.core.runlog import RunLog, read_trial
from harness.core.runner import summarise
from tests.test_loop import CorridorGame, ScriptedModel, last_user_text

MENU = {"notes": False, "knowledge_base": True, "reflection": True, "exploration_map": True, "goal_menu": True}

UNTRIED = "Not tried yet here: the door at (0,0) (3 steps from here)."
DOOR = "the door at (0,0) (3 steps from here)"
DOOR_GOAL = "Use the door at (0,0) in Corridor, not used yet"


class MenuGame(CorridorGame):
    """The corridor with novelty tokens (so pacing raises area notices), an untried list, and goal sentences made
    from it: one whose source is in the prompt and one whose source is not."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.asked = []

    def observe(self):
        return dataclasses.replace(super().observe(), novelty=frozenset({"map:0", f"tile:{self.x}"}),
                                   untried_text=UNTRIED)

    def goal_candidates(self, *, target, asked, untried, location, prompt_text, reach_text):
        self.asked.append({"target": target, "asked": asked, "untried": untried, "location": location,
                           "reach_text": reach_text, "in_prompt": UNTRIED in prompt_text})
        return [{"kind": "exit", "text": DOOR_GOAL, "source": DOOR, "origin": "untried list", "place": "Corridor",
                 "coord": "(0,0)", "reachable": True},
                {"kind": "side", "text": "Find the far end of the corridor", "source": "a text no prompt showed",
                 "origin": "untried list"}]


class NoCandidates(MenuGame):
    goal_candidates = None


class MenuModel:
    """Turn calls, reflection calls and menu calls each follow their own script."""

    def __init__(self, turns, menus=(), reflections=('{"reasoning": "ok"}',)):
        self.scripts = {"turn": ScriptedModel(turns), "menu": ScriptedModel(menus or ['{"pick": "a"}']),
                        "reflection": ScriptedModel(reflections)}
        self.calls = []

    def complete(self, messages, *, seed, schema=None, max_tokens=None):
        user = messages[-1]["content"]
        kind = "menu" if "## Pick one" in user else "reflection" if max_tokens else "turn"
        self.calls.append({"kind": kind, "seed": seed, "messages": messages, "max_tokens": max_tokens})
        return self.scripts[kind].complete(messages, seed=seed, schema=schema, max_tokens=max_tokens)

    def of(self, kind):
        return [c for c in self.calls if c["kind"] == kind]


GOALS = json.dumps({"reasoning": "go", "actions": [{"button": "LEFT"}], "goals": ["Find the exit", "Talk to the guard"]})
LEFT = json.dumps({"reasoning": "go", "actions": [{"button": "LEFT"}]})


def loop_run(tmp_path, menus=(), *, on=True, budget=8, game=None, turns=(GOALS, LEFT), prompt=None, events=None,
             interval=50):
    switches = dict(MENU)
    if not on:
        switches.pop("goal_menu")
    data = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": interval}, "help": switches,
            "stuck": {"area_turns": 3, "area_min_new": 1},
            "prompt": {"menu_min_age": 2, "menu_gap": 3, **(prompt or {})}}
    config = parse_config(data, base_dir=tmp_path)
    game = game or MenuGame()
    model = MenuModel(list(turns), menus)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    scenario = Scenario("corridor", "walk", tmp_path / "none.state", None, budget)
    observer = (lambda name, d: events.append((name, d))) if events is not None else None
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None, observer=observer)
    return model, trial, read_trial(trial.path).records, game


def menu_records(recs):
    return [r for r in recs if "goal_menu" in r.extra]


# ---- the loop -------------------------------------------------------------------------------


def test_a_candidate_pick_comes_first_sets_the_old_goal_aside_and_skips_the_reflection(tmp_path):
    events = []
    model, trial, recs, game = loop_run(tmp_path, ['{"pick": "b"}'], events=events)
    area = menu_records(recs)[0]
    assert "area" in area.extra["stuck"]["events"]
    info = area.extra["goal_menu"]
    assert info["offered"] is True and info["trigger"] == "area" and info["goal"] == "Find the exit"
    assert info["pick"] == "b" and info["picked"] == "exit" and info["text"] == DOOR_GOAL and info["source"] == DOOR
    assert info["reflection_skipped"] is True and "reflection" not in area.extra
    assert [c["text"] for c in info["candidates"]] == [DOOR_GOAL] and info["candidates"][0]["source"] == DOOR
    assert info["dropped"] == [{"text": "Find the far end of the corridor", "kind": "side",
                                "why": "its source is not in the prompt"}]
    assert info["menu"] == {"a": "keep", "b": DOOR_GOAL, "c": "own"}
    assert [(c["kind"], c["reason"]) for c in info["changes"]] == [("goals", "menu"), ("set_aside", "menu")]
    # the texts were those of the prompt of the notice's turn
    assert game.asked[0] == {"target": None, "asked": None, "untried": UNTRIED, "location": "Corridor",
                             "reach_text": False, "in_prompt": True}
    assert UNTRIED in area.prompt
    [call] = model.of("menu")
    assert call["seed"] == call_seed(11, area.turn, GOAL_MENU_SEED_OFFSET) and call["max_tokens"] == 150
    user = call["messages"][1]["content"]
    assert '(a) keep it: "Find the exit"' in user and f"(b) {DOOR_GOAL}" in user and "(c) write your own" in user
    assert '## A goal that is not moving\n"Find the exit" has been your goal for' in user
    assert all(c["seed"] != call_seed(11, area.turn, 100) for c in model.of("reflection"))   # later ones only
    # the model is told on its next turn, and the memory holds the change
    nxt = model.of("turn")[area.turn]
    expected = chosen_text(DOOR_GOAL, "Find the exit")
    assert expected == ('You chose a new goal: "Use the door at (0,0) in Corridor, not used yet". "Find the exit" was '
                        'set aside; write it again to take it back.')
    assert expected in last_user_text(nxt)
    assert expected not in last_user_text(model.of("turn")[area.turn + 1])
    saved = json.loads(trial.knowledge_path.read_text())
    assert saved["goals"][:2] == [DOOR_GOAL, "Talk to the guard"]
    assert [a["text"] for a in saved["set_aside"]] == ["Find the exit"]
    assert saved["goals_written"][DOOR_GOAL]["turn"] == area.turn
    assert [n for n, _ in events if n.startswith("menu")] == ["menu_call", "menu"]
    menu_event = next(d for n, d in events if n == "menu")
    assert menu_event["picked"] == "exit" and menu_event["reflection_skipped"] is True
    metrics = summarise(trial.path.parent)["trials"][0]["metrics"]["goal_menu"]
    assert metrics["offered"] == 1 and metrics["picks"]["candidate"] == 1 and metrics["goal_changed"] == 1
    assert area.latency_s == pytest.approx(1.0)                 # the play call and the menu call


def test_keep_runs_the_reflection_as_before_and_says_nothing(tmp_path):
    model, trial, recs, _ = loop_run(tmp_path, ['{"pick": "a"}'])
    area = menu_records(recs)[0]
    info = area.extra["goal_menu"]
    assert info["offered"] and info["picked"] == "keep" and not info["changes"] and info["notice"] is None
    assert info["reflection_skipped"] is False and "reflection" in area.extra
    assert json.loads(trial.knowledge_path.read_text())["goals"] == ["Find the exit", "Talk to the guard"]
    assert not any("You chose a new goal" in last_user_text(c) for c in model.of("turn"))
    metrics = summarise(trial.path.parent)["trials"][0]["metrics"]["goal_menu"]
    assert metrics["picks"]["keep"] >= 1 and metrics["goal_changed"] == 0


def test_an_own_goal_comes_first(tmp_path):
    model, trial, recs, _ = loop_run(tmp_path, ['I will try. {"pick": "c", "own": "  Walk to the right end  "}'])
    info = menu_records(recs)[0].extra["goal_menu"]
    assert info["picked"] == "own" and info["text"] == "Walk to the right end" and info["reflection_skipped"]
    saved = json.loads(trial.knowledge_path.read_text())
    assert saved["goals"][0] == "Walk to the right end" and "Find the exit" not in saved["goals"]


@pytest.mark.parametrize("reply,reason", [("I pick the door", "not_json"), ('{"pick": "z"}', "bad_pick"),
                                          ('{"pick": "c"}', "missing_own")])
def test_an_unusable_reply_runs_the_reflection(tmp_path, reply, reason):
    model, trial, recs, _ = loop_run(tmp_path, [reply])
    area = menu_records(recs)[0]
    info = area.extra["goal_menu"]
    assert info["offered"] and info["invalid_reason"] == reason and info["picked"] is None
    assert "reflection" in area.extra   # asked once, not again:
    assert sum(c["seed"] == call_seed(11, area.turn, GOAL_MENU_SEED_OFFSET) for c in model.of("menu")) == 1
    assert len({c["seed"] for c in model.of("menu")}) == len(model.of("menu"))
    assert json.loads(trial.knowledge_path.read_text())["goals"] == ["Find the exit", "Talk to the guard"]
    assert summarise(trial.path.parent)["trials"][0]["metrics"]["goal_menu"]["picks"]["invalid"] >= 1


def test_a_server_failure_runs_the_reflection(tmp_path):
    model, _, recs, _ = loop_run(tmp_path, [ModelError("connection", "down")])
    area = menu_records(recs)[0]
    assert area.extra["goal_menu"]["error"]["kind"] == "connection" and "reflection" in area.extra


def test_too_young_and_no_candidates_ask_nothing(tmp_path):
    model, _, recs, _ = loop_run(tmp_path / "young", prompt={"menu_min_age": 100})
    area = menu_records(recs)[0]
    assert area.extra["goal_menu"] == {"offered": False, "trigger": "area", "why_not": "too_young"}
    assert "reflection" in area.extra and not model.of("menu")
    model, _, recs, _ = loop_run(tmp_path / "none", game=NoCandidates())
    area = menu_records(recs)[0]
    assert area.extra["goal_menu"]["why_not"] == "no_candidates" and area.extra["goal_menu"]["goal"] == "Find the exit"
    assert "reflection" in area.extra and not model.of("menu")


def test_the_gap_holds_between_menus(tmp_path):
    model, trial, recs, _ = loop_run(tmp_path, ['{"pick": "a"}'], budget=16, prompt={"menu_gap": 100})
    infos = [r.extra["goal_menu"] for r in menu_records(recs)]
    assert len(infos) >= 2 and infos[0]["offered"]
    first = menu_records(recs)[0].turn
    assert all(i["why_not"] == "gap" and i["last_menu"] == first for i in infos[1:])
    assert len(model.of("menu")) == 1
    # the gap is kept with the checkpoints
    sidecar = json.loads((trial.path / "checkpoints" / "latest.state.loop.json").read_text())
    assert sidecar["goal_menu"] == {"last": first}
    metrics = summarise(trial.path.parent)["trials"][0]["metrics"]["goal_menu"]
    assert metrics["not_offered"] == {"gap": len(infos) - 1}
    # with a short gap the menu is asked again
    model2, _, recs2, _ = loop_run(tmp_path / "short", ['{"pick": "a"}'], budget=16, prompt={"menu_gap": 0})
    assert len(model2.of("menu")) == len(menu_records(recs2)) >= 2


def test_a_resume_keeps_the_gap(tmp_path):
    cp = tmp_path / "turn_000010.state"
    cp.with_name(cp.name + ".loop.json").write_text(json.dumps({"turn": 10, "goal_menu": {"last": 7}}))
    holder = SimpleNamespace(_menu_turn=None)
    _Trial._inherit_menu(holder, cp)
    assert holder._menu_turn == 7
    other = tmp_path / "old.state"
    other.with_name(other.name + ".loop.json").write_text(json.dumps({"turn": 10}))
    holder2 = SimpleNamespace(_menu_turn=None)
    _Trial._inherit_menu(holder2, other)
    assert holder2._menu_turn is None


def test_play_is_identical_with_the_switch_off_and_with_keep(tmp_path):
    on, _, recs_on, _ = loop_run(tmp_path / "on", ['{"pick": "a"}'], budget=10)
    off, _, recs_off, _ = loop_run(tmp_path / "off", on=False, budget=10)
    assert menu_records(recs_on) and not menu_records(recs_off)
    assert [(c["seed"], c["messages"]) for c in on.of("turn")] == [(c["seed"], c["messages"]) for c in off.of("turn")]
    assert [(c["seed"], c["messages"]) for c in on.of("reflection")] == \
        [(c["seed"], c["messages"]) for c in off.of("reflection")]
    for a, b in zip(recs_on, recs_off):
        assert (a.prompt, a.executed, a.feedback) == (b.prompt, b.executed, b.feedback)


# ---- the knowledge base ---------------------------------------------------------------------


def kb(goals=("Find the exit", "Talk to the guard"), turn=1):
    k = KnowledgeBase()
    k.apply(list(goals), [], turn=turn, place="Town A")
    return k


def test_menu_replace_and_its_refusals():
    k = kb()
    changes = k.menu_replace("Find the exit", "Go to the north edge", 40, place="Town B")
    assert k.goals == ("Go to the north edge", "Talk to the guard")
    assert [a.text for a in k.set_aside] == ["Find the exit"]
    assert k.goal_stamp("Go to the north edge").turn == 40 and k.goal_stamp("Go to the north edge").place == "Town B"
    assert k.goal_stamp("Talk to the guard").turn == 1
    assert {c.reason for c in changes} == {"menu"}
    # writing the old goal again takes it back
    k.apply(["Go to the north edge", "Talk to the guard", "Find the exit"], [], turn=41)
    assert "Find the exit" in k.goals and not k.set_aside
    # refusals change nothing
    k2 = kb()
    for text, reason in (("Find the exit", "same_goal"), ("", "no_goal")):
        [c] = k2.menu_replace("Find the exit", text, 40)
        assert (c.kind, c.reason) == ("refused", reason)
    [c] = k2.menu_replace("Not a goal", "Go north", 40)
    assert c.reason == "not_a_goal"
    # WP8.30: a pinned goal's words are no longer refused: they become the model's own first goal (the
    # Dec 6, 2026 Qwen 4 game: pinned goals the model listed were dropped from its list, unsaid)
    k2.set_pinned(["Catch a Pokemon"], 1)
    k2.menu_replace("Find the exit", "Catch a Pokemon", 40)
    assert k2.goals == ("Catch a Pokemon", "Talk to the guard") and k2.pinned == ("Catch a Pokemon",)
    assert [a.text for a in k2.set_aside] == ["Find the exit"]
    # a pick that is another goal moves it first
    k3 = kb()
    k3.menu_replace("Find the exit", "Talk to the guard", 40)
    assert k3.goals == ("Talk to the guard",) and [a.text for a in k3.set_aside] == ["Find the exit"]


def test_pinned_goals_are_never_offered_or_replaced():
    k = kb()
    k.set_pinned(["Catch a Pokemon in Town A"], 1)
    held = held_goals(k)
    assert HeldGoal("Catch a Pokemon in Town A", None) in held
    pool = [Candidate("thing", "Catch a Pokemon in Town A", "src", "untried list")]
    kept, dropped = choose_candidates(pool, "src", held)
    assert not kept and "rewords" in dropped[0]["why"]
    # the stalled goal is chosen among the goals, where a pinned goal never is
    assert "Catch a Pokemon in Town A" not in k.goals


def test_the_menu_prompt_names_every_option():
    k = kb()
    cands = [Candidate("exit", DOOR_GOAL, DOOR, "untried list")]
    messages, text = menu_prompt(location="Corridor", goal="Find the exit", stall='"Find the exit" is stuck.',
                                 candidates=cands, knowledge=k, turn=40, notes=None)
    assert messages[1]["content"] in text
    assert '{"pick": "<a, b or c>"}' in text and '"pick": "c", "own"' in text


# ---- config ---------------------------------------------------------------------------------


@pytest.mark.parametrize("off", ["knowledge_base", "reflection", "ram_facts", "loop_detection"])
def test_the_switch_needs_its_switches(off):
    switches = {**MENU, off: False}
    if off == "knowledge_base":
        switches["reflection"] = False
    with pytest.raises(ConfigError, match="goal_menu"):
        parse_config({"help": switches})


def test_the_switch_is_refused_with_the_ladder_is_opt_in_and_checks_its_numbers():
    with pytest.raises(ConfigError, match="goal_ladder"):
        parse_config({"help": {**MENU, "goal_ladder": True}})
    for preset in ("baseline", "full", "text_only", "pixels_only"):
        assert parse_config({"help": {"preset": preset}}).help.goal_menu is False
    p = parse_config({"help": MENU}).prompt
    assert (p.menu_min_age, p.menu_gap, p.menu_max_tokens, p.menu_candidates) == (30, 30, 150, 3)
    for key, value in (("menu_candidates", 0), ("menu_candidates", 7), ("menu_max_tokens", 0), ("menu_gap", -1)):
        with pytest.raises(ConfigError, match=key):
            parse_config({"prompt": {key: value}})
