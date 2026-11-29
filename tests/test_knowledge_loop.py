"""The turn loop with the knowledge base and reflection (WP8.1). Fake game, scripted model."""
import dataclasses
import json
from pathlib import Path

from harness.core.config import parse_config
from harness.core.interfaces import Scenario
from harness.core.loop import REFLECTION_SEED_OFFSET, Operator, call_seed, run_trial
from harness.core.model_client import ModelError
from harness.core.runlog import RunLog, read_trial
from tests.test_loop import RIGHT, CorridorGame, ScriptedModel, last_user_text, reply

REFLECT_OK = json.dumps({"reasoning": "RIGHT walks on.", "goals": ["reach the end"],
                         "remember": [{"name": "walking", "text": "RIGHT moves me one tile."}]})


def kb_reply(actions=None, **fields):
    body = {"reasoning": "go", "actions": actions or [{"button": "RIGHT"}]}
    body.update(fields)
    return json.dumps(body)


class RoutingModel:
    """Turn calls and reflection calls (those with a max_tokens override) each
    follow their own script; every call is recorded in order."""

    def __init__(self, turns, reflections=(REFLECT_OK,)):
        self.turns = ScriptedModel(turns)
        self.reflections = ScriptedModel(reflections)
        self.calls = []

    def complete(self, messages, *, seed, schema=None, max_tokens=None):
        kind = "turn" if max_tokens is None else "reflection"
        self.calls.append({"kind": kind, "seed": seed, "schema": schema, "max_tokens": max_tokens, "messages": messages})
        target = self.turns if kind == "turn" else self.reflections
        return target.complete(messages, seed=seed, schema=schema, max_tokens=max_tokens)

    def of(self, kind):
        return [c for c in self.calls if c["kind"] == kind]


class ReflectingGame(CorridorGame):
    """The corridor, whose act marks a reflection point on the given act numbers."""

    def __init__(self, reflect_on=(), **kw):
        super().__init__(**kw)
        self.reflect_on = set(reflect_on)
        self.acts = 0

    def act(self, presses, *, auto_advance_text=False):
        result = super().act(presses, auto_advance_text=auto_advance_text)
        self.acts += 1
        return dataclasses.replace(result, reflect="a battle ended") if self.acts in self.reflect_on else result


def kb_run(tmp_path, turns, reflections=(REFLECT_OK,), *, reflection=True, knowledge=True, game=None, budget=4,
           pass_milestone=None, length=20, prompt=None, operator=None, observer=None):
    help_ = {"notes": False, "knowledge_base": True, "reflection": reflection} if knowledge else {}
    data = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 4}, "help": help_, "prompt": prompt or {}}
    config = parse_config(data, base_dir=tmp_path)
    game = game or CorridorGame(length)
    model = RoutingModel(turns, reflections)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", pass_milestone, budget)
    op = operator(trial, game) if operator else None
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None,
                       operator=op, observer=observer)
    return result, game, model, trial


def records(trial):
    return read_trial(trial.turns_path.parent).records


# ---- writes -----------------------------------------------------------------------


def test_writes_are_applied_logged_and_shown_on_the_next_turn(tmp_path):
    turns = [
        kb_reply(goals=["reach the end"], remember=[{"name": "corridor", "text": "RIGHT moves me along."}]),
        kb_reply(remember=[{"name": "Corridor", "text": "RIGHT moves one tile."}]),
        RIGHT,
    ]
    result, game, model, trial = kb_run(tmp_path, turns, reflection=False, budget=3)
    recs = records(trial)
    assert [c["kind"] for c in recs[0].extra["knowledge"]["changes"]] == ["goals", "added"]
    added = recs[0].extra["knowledge"]["changes"][1]
    assert (added["name"], added["old"], added["new"], added["turn"]) == ("corridor", None, "RIGHT moves me along.", 1)
    [replaced] = recs[1].extra["knowledge"]["changes"]
    assert (replaced["kind"], replaced["old"], replaced["new"]) == ("replaced", "RIGHT moves me along.", "RIGHT moves one tile.")
    assert recs[2].extra["knowledge"] == {"changes": [], "recall": [], "notice": None}
    assert recs[0].note is None and not (trial.path / "notes.md").exists()
    saved = json.loads(trial.knowledge_path.read_text())
    assert saved["goals"] == ["reach the end"]
    assert saved["entries"] == [{"name": "Corridor", "text": "RIGHT moves one tile.", "written": 1, "changed": 2, "place": "Corridor"}]
    second = last_user_text(model.calls[1])
    assert "## Your goals\n1. reach the end" in second and "- corridor" in second
    assert "## Your notes" not in second and '"remember"' in model.calls[1]["messages"][0]["content"]
    assert game.x == 3 and result.invalid_replies == 0


def test_a_refused_write_reaches_the_next_feedback_line(tmp_path):
    events = []
    turns = [kb_reply(remember=[{"name": "a", "text": "one"}, {"name": "b", "text": "two"}]), RIGHT]
    _, _, model, trial = kb_run(tmp_path, turns, reflection=False, budget=3, prompt={"knowledge_max_entries": 1},
                                observer=lambda name, data: events.append((name, data)))
    second = last_user_text(model.calls[1])
    assert '## Result of your last action\nNow at x=1. Not saved: "b". Your memory is full (1 entries).' in second
    assert "Not saved" not in last_user_text(model.calls[2])  # said once
    rec = records(trial)[0]
    assert rec.feedback == "Now at x=1."  # the adapter's line is logged unchanged
    assert rec.extra["knowledge"]["changes"][1]["reason"] == "full" and "Not saved" in rec.extra["knowledge"]["notice"]
    [knowledge] = [d for n, d in events if n == "knowledge"]
    assert knowledge == {"turn": 1, "changes": ["wrote 'a': one", "refused 'b': full"]}


def test_note_is_not_allowed_with_the_knowledge_base(tmp_path):
    turns = [reply([{"button": "RIGHT"}], note="hi"), reply([{"button": "RIGHT"}], note="hi"), RIGHT]
    result, game, model, trial = kb_run(tmp_path, turns, reflection=False, budget=2)
    first = records(trial)[0]
    assert first.skipped and first.invalid_reason == "extra_field" and game.x == 1
    assert '"remember"' in model.calls[1]["messages"][-1]["content"]  # the retry shows the knowledge fields


def test_recall_shows_the_entry_once_and_unknown_names_are_reported(tmp_path):
    turns = [
        kb_reply(remember=[{"name": "alpha", "text": "the first letter"}, {"name": "omega", "text": "the last letter"}]),
        kb_reply(recall=["OMEGA", "nothing"]),
        RIGHT,
    ]
    _, _, model, trial = kb_run(tmp_path, turns, reflection=False, budget=4)
    third, fourth = last_user_text(model.calls[2]), last_user_text(model.calls[3])
    assert "## What you know that matches now\n- omega: the last letter" in third
    assert 'You have no entry named "nothing" to recall.' in third
    assert "- omega: the last letter" not in fourth and "- omega" in fourth
    assert records(trial)[1].extra["knowledge"]["recall"] == ["OMEGA", "nothing"]


def test_without_the_switches_nothing_changes(tmp_path):
    _, _, model, trial = kb_run(tmp_path, [RIGHT], knowledge=False, budget=3, game=ReflectingGame(reflect_on={1, 2}))
    assert not trial.knowledge_path.exists()
    for rec in records(trial):
        assert "knowledge" not in rec.extra and "reflection" not in rec.extra
    assert all(c["kind"] == "turn" for c in model.calls) and len(model.calls) == 3
    assert "## Your goals" not in last_user_text(model.calls[1])


# ---- reflection ---------------------------------------------------------------------


def test_reflection_follows_an_event_and_counts_toward_that_turn(tmp_path):
    result, _, model, trial = kb_run(tmp_path, [RIGHT], game=ReflectingGame(reflect_on={2}), budget=4)
    assert [c["kind"] for c in model.calls] == ["turn", "turn", "reflection", "turn", "turn"]
    refl = model.of("reflection")[0]
    assert refl["seed"] == call_seed(11, 2, REFLECTION_SEED_OFFSET) and refl["max_tokens"] == 600
    assert refl["schema"] is None and len(refl["messages"]) == 2
    assert [p["type"] for p in refl["messages"][1]["content"]] == ["text"]  # no image
    text = refl["messages"][1]["content"][0]["text"]
    assert "The game is paused because a battle ended." in text
    assert "Turn 1: asked RIGHT." in text and "Turn 2: asked RIGHT." in text
    assert "Position: x=2" in text  # the game as the turn left it
    recs = records(trial)
    assert [r.turn for r in recs] == [1, 2, 3, 4]
    info = recs[1].extra["reflection"]
    assert info["trigger"] == "event" and info["reasoning"] == "RIGHT walks on." and info["invalid_reason"] is None
    assert [c["kind"] for c in info["changes"]] == ["goals", "added"] and info["prompt"].startswith("=== SYSTEM ===")
    assert info["raw"] == REFLECT_OK and info["latency_s"] == 0.5 and info["seeds"] == [refl["seed"]]
    assert recs[1].latency_s == 1.0 and recs[1].prompt_tokens == 200 and recs[1].completion_tokens == 40
    assert recs[1].extra["reflect"] == "a battle ended"
    assert "reflection" not in recs[0].extra and "reflection" not in recs[2].extra
    third = last_user_text(model.of("turn")[2])
    assert "## Your goals\n1. reach the end" in third
    assert result.reflections == 1 and result.model_calls == 4  # reflection calls are counted apart


def test_reflection_follows_a_milestone(tmp_path):
    _, _, model, trial = kb_run(tmp_path, [RIGHT], length=3, budget=5)
    recs = records(trial)
    assert recs[2].milestones_new == ["reached_end"] and recs[2].extra["reflection"]["trigger"] == "milestone"
    assert "important point" in model.of("reflection")[0]["messages"][1]["content"][0]["text"]
    assert len(model.of("reflection")) == 1


def test_reflection_follows_the_interval_and_covers_only_the_turns_since(tmp_path):
    _, _, model, trial = kb_run(tmp_path, [RIGHT], budget=7, prompt={"reflection_interval": 3})
    recs = records(trial)
    assert [r.turn for r in recs if "reflection" in r.extra] == [3, 6]
    assert recs[2].extra["reflection"]["trigger"] == "interval"
    first, second = (c["messages"][1]["content"][0]["text"] for c in model.of("reflection"))
    assert "3 turns went by since the start." in first and "Turn 1:" in first
    assert "3 turns went by since you last looked back." in second
    assert "Turn 3:" not in second and "Turn 4:" in second and "Turn 6:" in second


def test_no_reflection_without_a_trigger_or_with_the_switch_off(tmp_path):
    _, _, model, trial = kb_run(tmp_path / "a", [RIGHT], budget=5)
    assert all(c["kind"] == "turn" for c in model.calls)
    assert all("reflection" not in r.extra for r in records(trial))
    _, _, model, _ = kb_run(tmp_path / "b", [RIGHT], reflection=False, game=ReflectingGame(reflect_on={1, 2}), length=3, budget=4)
    assert all(c["kind"] == "turn" for c in model.calls)


def test_a_failed_reflection_does_not_disturb_the_turn(tmp_path):
    result, game, model, trial = kb_run(tmp_path, [RIGHT], ["I learned things.", "still prose"],
                                        game=ReflectingGame(reflect_on={1}), budget=3)
    recs = records(trial)
    info = recs[0].extra["reflection"]
    assert info["invalid_reason"] == "not_json" and len(info["attempts"]) == 1 and info["reasoning"] is None
    assert info["seeds"] == [call_seed(11, 1, 100), call_seed(11, 1, 101)]
    retry = model.of("reflection")[1]["messages"]
    assert retry[-2]["content"] == "I learned things." and "no actions" in retry[-1]["content"]
    assert recs[0].invalid_reason is None and not recs[0].skipped and recs[0].latency_s == 1.5
    assert result.invalid_replies == 0 and result.reflection_failures == 1 and game.x == 3
    assert not trial.knowledge_path.exists()  # nothing was written
    # a server error during a reflection does not count toward ending the trial
    down = ModelError("connection", "refused", attempts=3)
    result, game, _, trial = kb_run(tmp_path / "b", [RIGHT], [down], budget=7,
                                    game=ReflectingGame(reflect_on={1, 2, 3, 4, 5, 6}, length=20))
    assert result.end_reason == "budget" and game.x == 7
    assert records(trial)[0].extra["reflection"]["invalid_reason"] == "model_error:connection"


def test_a_held_record_is_written_when_the_trial_ends(tmp_path):
    result, _, model, trial = kb_run(tmp_path, [RIGHT], length=5, pass_milestone="reached_end", budget=10)
    recs = records(trial)
    assert result.passed and [r.turn for r in recs] == [1, 2, 3, 4, 5]
    assert recs[4].extra["reflection"] == {"trigger": "milestone", "skipped": "the trial ended before it could run"}
    assert not model.of("reflection")


def test_checkpoint_reload_keeps_the_knowledge_base_and_skips_a_pending_reflection(tmp_path):
    def operator(trial, game):
        base = Operator(trial)

        class LoadAtTurnSix(Operator):
            def poll(self_inner):
                if game.x == 5 and not game.loaded:
                    (base.dir / "load_checkpoint.txt").write_text(trial.checkpoint_path(turn=4).name)
                return Operator.poll(self_inner)

        return LoadAtTurnSix(trial)

    turns = [kb_reply(remember=[{"name": "start", "text": "The corridor starts at x=0."}]), RIGHT, RIGHT, RIGHT,
             kb_reply(remember=[{"name": "five", "text": "I reached x=5."}]), RIGHT]
    game = ReflectingGame(reflect_on={5})
    _, game, model, trial = kb_run(tmp_path, turns, game=game, budget=7, operator=operator)
    assert game.loaded == ["turn_000004.state"]
    names = [e["name"] for e in json.loads(trial.knowledge_path.read_text())["entries"]]
    assert names == ["start", "five"]  # what was learned after the checkpoint stays learned
    beside = trial.checkpoint_path(turn=4).with_name("turn_000004.state.knowledge.json")
    assert [e["name"] for e in json.loads(beside.read_text())["entries"]] == ["start"]
    recs = records(trial)
    assert recs[4].extra["reflection"]["skipped"] == "a checkpoint was loaded before it could run"
    assert recs[5].intervention.kind == "checkpoint_load"
    assert "- five" in last_user_text(model.of("turn")[5])


def test_seeds_are_reproducible(tmp_path):
    runs = [kb_run(tmp_path / name, [RIGHT], game=ReflectingGame(reflect_on={2, 3}), budget=4)[2] for name in ("a", "b")]
    seeds = [[(c["kind"], c["seed"]) for c in m.calls] for m in runs]
    assert seeds[0] == seeds[1]
    assert ("reflection", call_seed(11, 2, 100)) in seeds[0] and ("reflection", call_seed(11, 3, 100)) in seeds[0]
    assert len({s for _, s in seeds[0]}) == len(seeds[0])


def test_observer_events_in_order(tmp_path):
    events = []
    turns = [kb_reply(goals=["walk"], remember=[{"name": "a", "text": "one"}]), RIGHT]
    kb_run(tmp_path, turns, game=ReflectingGame(reflect_on={1}), budget=2,
           observer=lambda name, data: events.append((name, dict(data))))
    assert [n for n, _ in events] == [
        "trial_start",
        "turn_start", "model_call", "reply", "knowledge", "turn_end",
        "reflection_call", "reflection",
        "turn_start", "model_call", "reply", "turn_end",
        "trial_end",
    ]
    data = dict(events)
    assert events[1][1]["goals"] == [] and events[8][1]["goals"] == ["reach the end"]
    assert events[4][1] == {"turn": 1, "changes": ["goals: walk", "wrote 'a': one"]}
    assert events[6][1] == {"turn": 1, "trigger": "event"}
    refl = events[7][1]
    assert refl["turn"] == 1 and refl["trigger"] == "event" and refl["reasoning"] == "RIGHT walks on."
    assert refl["changes"] == ["goals: reach the end", "set aside: walk", "wrote 'walking': RIGHT moves me one tile."]
    assert refl["invalid_reason"] is None and refl["latency_s"] == 0.5
    assert data["trial_end"]["end_reason"] == "budget"


def test_baseline_observer_turn_start_carries_empty_goals(tmp_path):
    events = []
    kb_run(tmp_path, [RIGHT], knowledge=False, budget=1, observer=lambda name, data: events.append((name, data)))
    assert [d for n, d in events if n == "turn_start"][0]["goals"] == []
