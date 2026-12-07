"""WP8.12: goals only the operator can change (``pinned``), and a set-aside list that keeps real goals.

Unit tests for the knowledge base, the prompt, the loop on the fake game (operator, reflection,
checkpoint load, resume, replay), the command line and the watch window and viewer. No ROM, no server."""
import json
import os
from pathlib import Path

import pytest

from harness.core.loop import GOAL_LISTS, Operator
from harness.core.memory import (
    MAX_PINNED,
    MAX_SET_ASIDE,
    REWORDING_THRESHOLD,
    KnowledgeBase,
    is_rewording,
    same_words,
    strip_aside_suffix,
)
from harness.core.operator import KINDS, read_commands, write_command
from harness.core.prompt import ReflectionReason, build_reflection_prompt
from harness.core.reply import REFLECTION_SCHEMA, InvalidReply, parse_reflection, parse_reply
from harness.core.runlog import ASSISTING_KINDS, INTERVENTION_KINDS, read_trial
from tests.test_knowledge import ADAPTER_TEXT, build_kb, kb_config, sample_kb, transcript
from tests.test_knowledge_loop import ReflectingGame, kb_reply, kb_run, records
from tests.test_loop import RIGHT, last_user_text
from tests.test_operator import KB, play
from tests.test_prompt import check_snapshot, observation

TITLE = "## Goals set by the person running this game"
HINT = "These stay until that person takes them off. Work toward them alongside your own goals."
PIN = "Catch wild Pokemon to fill the Pokedex"


def aside(kb):
    return [(a.text, a.turn) for a in kb.set_aside]


# ---- Part 1: the list itself ------------------------------------------------------------


def test_the_operator_sets_and_clears_the_pinned_goals_and_the_change_is_logged():
    k = KnowledgeBase()
    [c] = GOAL_LISTS["pinned"](k, ["  Catch   them all ", "", "Be kind"], 4)
    assert k.pinned == ("Catch them all", "Be kind")
    assert c.kind == "pinned" and c.old == [] and c.new == ["Catch them all", "Be kind"] and c.turn == 4
    assert c.line() == "pinned goals: Catch them all; Be kind" and json.dumps(c.to_json())
    assert GOAL_LISTS["pinned"](k, ["Catch them all", "Be kind"], 5) == []                 # nothing changed
    [c] = GOAL_LISTS["pinned"](k, [], 6)                                                 # no text clears it
    assert k.pinned == () and c.old == ["Catch them all", "Be kind"] and c.line() == "pinned goals cleared"


def test_at_most_five_are_kept_and_the_file_has_the_key_only_while_the_list_is_not_empty(tmp_path):
    path = tmp_path / "knowledge.json"
    k = KnowledgeBase(path=path)
    k.apply(["A"], [], turn=1)
    assert "pinned" not in json.loads(path.read_text())
    k.apply(None, [], turn=2, pinned=[f"pin {n}" for n in range(8)])
    assert MAX_PINNED == 5 and len(k.pinned) == 5
    assert json.loads(path.read_text())["pinned"] == [f"pin {n}" for n in range(5)]
    assert KnowledgeBase.load(path).pinned == k.pinned
    k.apply(None, [], turn=3, pinned=[])
    assert "pinned" not in json.loads(path.read_text())
    old = tmp_path / "old.json"
    old.write_text(json.dumps({"v": 1, "goals": ["x"], "entries": []}))
    assert KnowledgeBase.load(old).pinned == ()
    old.write_text(json.dumps({"v": 1, "goals": [], "entries": [], "pinned": "nonsense"}))
    assert KnowledgeBase.load(old).pinned == ()


def test_pinned_goals_survive_every_write_the_model_can_make():
    k = KnowledgeBase()
    k.apply(None, [], turn=1, pinned=[PIN])
    k.apply(["Go north"], [], turn=2)
    k.apply(["Go south"], [], turn=3, side_goals=["Look at the sign"], set_aside=[])
    k.apply([], [], turn=4)
    assert k.pinned == (PIN,)


def test_a_model_goal_with_the_same_words_is_kept_in_its_own_list_and_never_set_aside():
    # WP8.30 changed this: until Dec 6, 2026 such a goal was left out of the model's list, unsaid. In the
    # user's Qwen 4 35B game (runs/20261206-190256_*, T8060) the model listed the three pinned catch goals
    # first and its Gym goals after them; the three were dropped, so its own list stayed Gym-first, and once
    # the hint expired (T8063) it walked back south for the Gym. The model's copy now stays where it put it.
    k = KnowledgeBase()
    k.apply(None, [], turn=1, pinned=[PIN])
    changes = k.apply([PIN.lower() + ".", "Go north"], [], turn=2, side_goals=["catch wild pokemon, to fill the pokedex", "Read sign"])
    # the side goal equal to the main goal is taken off the side goals (WP8.26), as for any goal
    assert k.goals == (PIN.lower() + ".", "Go north") and k.side_goals == ("Read sign",) and k.pinned == (PIN,)
    assert [c.kind for c in changes] == ["goals", "side_goals", "side_goals"]
    k.apply(["Go south"], [], turn=3)
    assert aside(k) == [("Go north", 3)]                     # the pinned goal's copy is never set aside
    # a reflection's set-aside list cannot hold it either
    k.apply(None, [], turn=4, set_aside=[PIN, "Something else"])
    assert aside(k) == [("Something else", 4)]
    # a goal the model already had as its own stays in its lists when the operator pins it
    k2 = KnowledgeBase()
    k2.apply(["Alpha beta", "Gamma"], [], turn=1)
    changes = k2.apply(None, [], turn=2, pinned=["Alpha beta"])
    assert [c.kind for c in changes] == ["pinned"]
    assert k2.goals == ("Alpha beta", "Gamma") and k2.set_aside == ()
    k3 = KnowledgeBase()
    k3.apply(["Gamma"], [], turn=1, side_goals=["alpha  BETA", "Delta"])
    changes = k3.apply(None, [], turn=2, pinned=["Alpha beta"])
    assert [c.kind for c in changes] == ["pinned"]
    assert k3.goals == ("Gamma",) and k3.side_goals == ("alpha BETA", "Delta") and k3.set_aside == ()


def test_same_words_means_the_same_tokens_in_order():
    assert same_words("Catch wild Pokemon!", "catch  wild pokemon") and not same_words("a b", "b a") and not same_words("", "")


def test_pinned_is_an_operator_kind_in_every_list_the_docstring_names():
    assert "pinned" in KINDS and "pinned" in INTERVENTION_KINDS and "pinned" in ASSISTING_KINDS and "pinned" in GOAL_LISTS


def test_no_reply_can_carry_pinned():
    for knowledge in (True, False):
        with pytest.raises(InvalidReply) as err:
            parse_reply(json.dumps({"reasoning": "x", "actions": [{"button": "A"}], "pinned": ["y"]}), knowledge=knowledge, side_goals=True)
        assert err.value.reason == "extra_field"
    with pytest.raises(InvalidReply):
        parse_reflection(json.dumps({"reasoning": "x", "pinned": ["y"]}))
    assert "pinned" not in REFLECTION_SCHEMA["properties"]


def test_the_reflection_schema_lists_side_goals_and_set_aside():
    props = REFLECTION_SCHEMA["properties"]
    assert list(props) == ["reasoning", "goals", "side_goals", "done", "next", "set_aside", "remember"]
    assert props["set_aside"]["maxItems"] == MAX_SET_ASIDE == 8 and props["side_goals"]["maxItems"] == 5
    json.dumps(REFLECTION_SCHEMA)


# ---- the prompt -------------------------------------------------------------------------


def pinned_kb(*goals):
    k = sample_kb()
    k.apply(None, [], turn=1, pinned=list(goals or [PIN, "Be kind"]))
    return k


def test_the_section_comes_before_the_goals_and_exists_only_while_there_are_pinned_goals():
    plain = build_kb(kb_config(), None)
    assert TITLE not in plain.text and "pinned" not in [n for n, _ in plain.sections]
    p = build_kb(kb_config(side_goals=True), None, knowledge=pinned_kb())
    names = [n for n, _ in p.sections]
    assert names[1:4] == ["pinned", "goals", "side_goals"]
    assert f"{TITLE}\n1. {PIN}\n2. Be kind\n{HINT}\n\n## Your goals" in p.text


def test_the_reflection_shows_the_pinned_goals_too():
    config = kb_config(reflection=True)
    reason = ReflectionReason(event="a battle ended", turns=3, first=False)
    on = build_reflection_prompt(config, ADAPTER_TEXT, observation(), pinned_kb(), transcript(), reason)
    assert f"{TITLE}\n1. {PIN}" in on.text
    off = build_reflection_prompt(config, ADAPTER_TEXT, observation(), sample_kb(), transcript(), reason)
    assert TITLE not in off.text


def test_snapshot_pinned_goals():
    obs = observation(facts_text="Location: Town A\nPosition: x=6, y=4, facing up\nMode: overworld",
                      dialog_text="Hello! The shop is closed today.")
    p = build_kb(kb_config(side_goals=True), None, knowledge=pinned_kb(), observation=obs, feedback="Moved 2 of 5 steps up.")
    check_snapshot("pinned_goals", p.text)


# ---- the loop on the fake game ----------------------------------------------------------


def pin_at_start(*goals):
    """A ``kb_run`` operator that has the pinned command waiting before turn 1."""
    def make(trial, game):
        op = Operator(trial)
        write_command(op.dir, "pinned", "\n".join(goals))
        return op
    return make


def test_the_operator_pins_goals_through_the_loop_and_the_model_is_told_once(tmp_path):
    events = []
    _, _, model, trial, _ = play(tmp_path, [RIGHT], [[("pinned", f"{PIN}\nBe kind")], [("resume", "")]], budget=2,
                                 overrides=KB, events=events)
    data = read_trial(trial.path)
    record = data.records[0]
    change = record.extra["knowledge"]["changes"][0]
    assert change["kind"] == "pinned" and change["by"] == "operator" and change["old"] == [] and change["new"] == [PIN, "Be kind"]
    assert record.intervention.kind == "pinned" and record.extra["operator"][0]["goals"] == [PIN, "Be kind"]
    assert data.trial["assisted"] is True and [e["kind"] for e in data.interventions] == ["pinned"]
    first, second = last_user_text(model.calls[0]), last_user_text(model.calls[1])
    assert f"{TITLE}\n1. {PIN}\n2. Be kind\n{HINT}" in first and f"{TITLE}\n1. {PIN}" in second   # kept on every turn
    assert "A human changed the goals under Goals set by the person running this game" in first
    assert "## Change made by a human" not in second                                      # told once
    op = next(d for n, d in events if n == "operator")
    assert op["after"]["pinned"] == [PIN, "Be kind"] and "pinned" not in op["before"]
    assert json.loads(trial.knowledge_path.read_text())["pinned"] == [PIN, "Be kind"]
    starts = [d for n, d in events if n == "turn_start"]
    assert starts[1]["knowledge"]["pinned"] == [PIN, "Be kind"]


def test_pinned_goals_survive_the_models_goal_rewrites_and_a_reflection(tmp_path):
    turns = [kb_reply(goals=["A"]), kb_reply(goals=["B", PIN]), RIGHT, RIGHT]
    refl = json.dumps({"reasoning": "Tidy up.", "goals": ["C", PIN], "set_aside": [PIN, "Keep"]})
    _, _, model, trial = kb_run(tmp_path, turns, [refl], game=ReflectingGame(reflect_on={2}), budget=4,
                                prompt=None, operator=pin_at_start(PIN))
    k = KnowledgeBase.load(trial.knowledge_path)
    assert k.pinned == (PIN,) and all(not same_words(a.text, PIN) for a in k.set_aside)
    assert k.goals == ("C", PIN)               # the model's copy, where it put it (WP8.30; it was left out before)
    for call in model.calls:                                    # turns and the reflection show them
        assert f"{TITLE}\n1. {PIN}" in last_user_text(call)
    kinds = [c["kind"] for c in records(trial)[1].extra["reflection"]["changes"]]
    assert "pinned" not in kinds


def test_a_trial_with_an_empty_pinned_list_plays_exactly_like_one_without(tmp_path):
    turns = [kb_reply(goals=["A"]), kb_reply(goals=["B"]), RIGHT, RIGHT]

    def clear_at_start(trial, game):
        op = Operator(trial)
        write_command(op.dir, "pinned", "")                    # clears nothing: there is nothing to clear
        return op

    _, _, plain, trial_a = kb_run(tmp_path / "a", turns, reflection=False, budget=4)
    _, _, other, trial_b = kb_run(tmp_path / "b", turns, reflection=False, budget=4, operator=clear_at_start)
    assert [last_user_text(c) for c in plain.calls] == [last_user_text(c) for c in other.calls]
    assert all(TITLE not in last_user_text(c) for c in other.calls)
    a, b = records(trial_a), records(trial_b)
    assert [(r.actions, r.reply_raw if hasattr(r, "reply_raw") else None, r.facts) for r in a] == \
        [(r.actions, r.reply_raw if hasattr(r, "reply_raw") else None, r.facts) for r in b]
    assert read_trial(trial_b.path).trial["assisted"] is False
    assert (json.loads(trial_a.knowledge_path.read_text()) == json.loads(trial_b.knowledge_path.read_text()))


def test_a_checkpoint_load_keeps_the_pinned_goals(tmp_path):
    def operator(trial, game):
        base = Operator(trial)
        write_command(base.dir, "pinned", PIN)

        class LoadAtTurnSix(Operator):
            def poll(self_inner):
                if game.x == 5 and not game.loaded:
                    (base.dir / "load_checkpoint.txt").write_text(trial.checkpoint_path(turn=4).name)
                return Operator.poll(self_inner)

        return LoadAtTurnSix(trial)

    turns = [kb_reply(goals=["first"]), kb_reply(goals=["second"]), RIGHT, RIGHT, kb_reply(goals=["third"]), RIGHT]
    _, game, model, trial = kb_run(tmp_path, turns, reflection=False, game=ReflectingGame(), budget=7, operator=operator)
    assert game.loaded == ["turn_000004.state"]
    beside = trial.checkpoint_path(turn=4).with_name("turn_000004.state.knowledge.json")
    assert KnowledgeBase.load(beside).pinned == (PIN,)
    assert KnowledgeBase.load(trial.knowledge_path).pinned == (PIN,)
    assert f"{TITLE}\n1. {PIN}" in last_user_text(model.of("turn")[5])


def test_a_resume_with_memory_carries_the_pinned_goals(tmp_path):
    from tests.test_resume import resume, source_run
    run_dir, _ = source_run(tmp_path)
    checkpoints = run_dir / "trial_1" / "checkpoints"
    for sidecar in checkpoints.glob("*.knowledge.json"):
        data = json.loads(sidecar.read_text())
        data["pinned"] = [PIN]
        sidecar.write_text(json.dumps(data))
    outcome, _, model, _ = resume(tmp_path, run_dir / "trial_1", script=[RIGHT])
    assert f"{TITLE}\\n1. {PIN}" in json.dumps(model.calls[0]["messages"])
    assert KnowledgeBase.load(outcome.run_dir / "trial_1" / "knowledge.json").pinned == (PIN,)


def test_replay_of_a_trial_with_a_pinned_command_reproduces_and_the_command_is_in_the_log(tmp_path):
    from harness.core.interfaces import Scenario
    from harness.core.runner import replay_trial
    _, _, _, trial, _ = play(tmp_path, [RIGHT], [[("pinned", PIN)], [("resume", "")]], budget=3, overrides=KB)
    records_ = read_trial(trial.path).records
    assert records_[0].extra["operator"] == [{"kind": "pinned", "goals": [PIN], "changed": True}]
    from tests.test_loop import CorridorGame
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, 3)
    result = replay_trial(trial.path, CorridorGame(20), scenario, idle_frames=0)
    assert result.reproduced, result.describe()


def test_pinned_without_a_knowledge_base_is_refused(tmp_path):
    _, _, model, trial, _ = play(tmp_path, [RIGHT], [[("pinned", PIN)], [("resume", "")]], budget=1)
    assert "knowledge_base" in read_trial(trial.path).records[0].extra["operator"][0]["refused"]
    assert TITLE not in last_user_text(model.calls[0]) and read_trial(trial.path).trial["assisted"] is False


def test_the_command_line_sends_and_clears(tmp_path):
    from harness.__main__ import main
    trial = tmp_path / "trial_1"
    (trial / "operator").mkdir(parents=True)
    assert main(["operator", str(trial), "pinned", "First", "Second"]) == 0
    assert main(["operator", str(trial), "pinned"]) == 0            # no text: clears the list
    got = [(c.kind, c.text) for c in read_commands(trial / "operator")]
    assert got == [("pinned", "First\nSecond"), ("pinned", "")]


# ---- Part 2: the set-aside list ---------------------------------------------------------


def test_the_display_suffix_is_stripped_wherever_a_reply_is_applied():
    assert strip_aside_suffix("Go north (set aside on turn 12)") == "Go north"
    assert strip_aside_suffix("Go north (set aside on turn 12) (set aside on turn 40)") == "Go north"
    assert strip_aside_suffix("Go (set aside on turn 12) north") == "Go (set aside on turn 12) north"
    k = KnowledgeBase()
    k.apply(["Go north (set aside on turn 12)"], [], turn=1, side_goals=["Read sign (set aside on turn 3)"],
            set_aside=["Old one (set aside on turn 9)"])
    assert k.goals == ("Go north",) and k.side_goals == ("Read sign",) and aside(k) == [("Old one", 1)]
    k.apply(["Other (set aside on turn 2)"], [], turn=5)
    assert aside(k) == [("Old one", 1), ("Go north", 5)]
    assert not any("set aside on turn" in t for t, _ in aside(k))


def test_the_suffix_in_an_old_file_is_stripped_on_load(tmp_path):
    path = tmp_path / "k.json"
    path.write_text(json.dumps({"v": 1, "goals": ["A (set aside on turn 3)"], "entries": [],
                                "set_aside": [{"text": "B (set aside on turn 4)", "turn": 4}]}))
    k = KnowledgeBase.load(path)
    assert k.goals == ("A",) and aside(k) == [("B", 4)]


def test_rewording_is_word_overlap_with_a_named_threshold():
    assert REWORDING_THRESHOLD == 0.7
    assert is_rewording("Navigate Viridian Forest maze toward the north exit",
                        "Navigate Viridian Forest maze toward the north exit at (7,1)")
    assert is_rewording("catch wild pokemon!", "Catch Wild Pokemon to fill the Pokedex")
    assert not is_rewording(PIN, "Navigate Viridian Forest maze toward the north exit")
    assert not is_rewording("Go to the Pokemon Center and heal", "Go to the Pokemon Mart and buy potions")
    assert not is_rewording("", "anything") and not is_rewording("!!!", "???")
    assert is_rewording("a b c d", "a b c x", threshold=0.7) is True and is_rewording("a b c d", "a b x y", threshold=0.7) is False
    assert is_rewording("a b c d", "a b x y", threshold=0.5)


def test_a_goal_the_model_rewords_is_not_set_aside():
    k = KnowledgeBase()
    k.apply(["Navigate Viridian Forest maze toward the north exit", "Catch creatures"], [], turn=1)
    changes = k.apply(["Navigate Viridian Forest maze toward the north exit at (7,1)", "Catch creatures"], [], turn=2)
    assert [c.kind for c in changes] == ["goals"] and k.set_aside == ()


def test_a_reworded_goal_takes_the_entry_set_aside_up_again():
    k = KnowledgeBase()
    k.apply(["Navigate Viridian Forest maze toward the north exit"], [], turn=1)
    k.apply(["Heal at the Pokemon Center"], [], turn=5)
    assert aside(k) == [("Navigate Viridian Forest maze toward the north exit", 5)]
    k.apply(["Navigate Viridian Forest maze toward the north exit at (7,1)"], [], turn=9)
    assert aside(k) == [("Heal at the Pokemon Center", 9)]


def test_a_newly_set_aside_goal_that_rewords_an_entry_replaces_it_with_the_newer_turn():
    k = KnowledgeBase()
    k.apply(["Navigate Viridian Forest maze toward the north exit at (7,1)"], [], turn=1)
    k.apply(None, [], turn=2, set_aside=["Navigate Viridian Forest maze toward the north exit", "Other thing"])
    k.apply(["Walk east"], [], turn=9)
    assert aside(k) == [("Other thing", 2), ("Navigate Viridian Forest maze toward the north exit at (7,1)", 9)]


def test_the_list_holds_eight():
    k = KnowledgeBase()
    names = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india", "juliet"]
    for n in names:
        k.apply([n], [], turn=1)
    assert MAX_SET_ASIDE == 8 and [t for t, _ in aside(k)] == names[1:9]


# ---- the watch window and the viewer ----------------------------------------------------

pygame = pytest.importorskip("pygame")
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

from harness.live.render import PAD, PANEL_W, Painter  # noqa: E402
from harness.live.state import LiveState, MemChange  # noqa: E402
from harness.live.viewer import TrialView  # noqa: E402
from tests.test_live import synthetic_trial  # noqa: E402
from tests.test_live_operator import console, key, sent, type_text  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _pygame():
    pygame.display.init()
    pygame.font.init()
    yield


def test_the_goals_box_shows_pinned_goals_first_and_marked():
    s = LiveState()
    s.apply("turn_start", dict(turn=31, goals=["Leave town"],
                               knowledge={"goals": ["Leave town"], "pinned": [PIN], "entries": []}), 1.0)
    painter, width = Painter(), PANEL_W - 2 * PAD
    lines = painter.goal_lines(s, width)
    texts_ = [l.text for l in lines]
    assert texts_[0] == "Pinned by you:" and texts_[1].startswith("* Catch wild Pokemon") and "1. Leave town" in texts_
    assert lines[1].color != lines[texts_.index("1. Leave town")].color
    detail = [l.text for l in painter.detail_memory_lines(s, width)]
    assert detail[0] == "PINNED GOALS (set by you)" and detail.index("GOALS") > 0
    s.apply("turn_start", dict(turn=32, goals=["Leave town"], knowledge={"goals": ["Leave town"], "entries": []}), 2.0)
    assert [l.text for l in painter.goal_lines(s, width)] == ["1. Leave town"]     # a run without them looks as before


def test_the_operator_event_updates_the_pinned_list_in_the_window():
    s = LiveState()
    s.apply("turn_start", dict(turn=3, goals=["A"], knowledge={"goals": ["A"], "entries": []}), 1.0)
    s.apply("operator", dict(turn=3, kind="pinned", text=PIN, result=["operator pinned goals: " + PIN], refused=None,
                             before={"goals": ["A"], "entries": []},
                             after={"goals": ["A"], "pinned": [PIN], "entries": []}), 2.0)
    assert s.knowledge["pinned"] == [PIN]
    change = s.memory_changes[-1]
    assert change.kind == "pinned" and change.line() == f"pinned goals: {PIN}"
    assert MemChange(5, "pinned", None, [PIN], []).line() == "pinned goals cleared"


def test_the_p_key_opens_a_prefilled_editor_that_sends_pinned(tmp_path):
    window, op = console(tmp_path)
    window.state.apply("turn_start", dict(turn=3, goals=["A"], knowledge={"goals": ["A"], "pinned": [PIN], "entries": []}), 1.0)
    key(window, pygame.K_p)
    assert window.editor is not None and window.editor.kind == "pinned" and window.editor.text == PIN
    type_text(window, "\nBe kind")
    key(window, pygame.K_RETURN, mod=pygame.KMOD_LCTRL)
    assert window.editor is None and sent(op) == [("pinned", f"{PIN}\nBe kind")]
    key(window, pygame.K_p)
    window.editor.text = ""
    key(window, pygame.K_s, "s", pygame.KMOD_LCTRL)                 # empty clears the list
    assert sent(op) == [("pinned", "")]
    key(window, pygame.K_p)
    key(window, pygame.K_ESCAPE)
    assert window.editor is None and sent(op) == []


def test_the_viewer_replays_the_pinned_list_from_the_recorded_changes(tmp_path):
    trial_dir = synthetic_trial(tmp_path, turns=4)
    lines = [json.loads(l) for l in (trial_dir / "turns.jsonl").read_text().splitlines()]
    lines[1]["extra"] = {"knowledge": {"changes": [
        {"kind": "pinned", "turn": 2, "name": None, "old": [], "new": [PIN], "reason": None, "cut": False, "by": "operator"}],
        "recall": [], "notice": None}}
    lines[3]["extra"] = {"knowledge": {"changes": [
        {"kind": "pinned", "turn": 4, "name": None, "old": [PIN], "new": [], "reason": None, "cut": False, "by": "operator"}],
        "recall": [], "notice": None}}
    (trial_dir / "turns.jsonl").write_text("".join(json.dumps(l) + "\n" for l in lines))
    view = TrialView(trial_dir)
    assert "pinned" not in (view.state_at(0).knowledge or {})
    assert view.state_at(1).knowledge["pinned"] == [PIN] and view.state_at(2).knowledge["pinned"] == [PIN]
    assert "pinned" not in view.state_at(3).knowledge
    assert [c.line() for c in view.state_at(3).memory_changes][-1] == "pinned goals cleared"
