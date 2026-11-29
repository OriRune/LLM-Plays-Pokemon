"""WP8.10: goals set aside. When the model's own write leaves a goal out, the knowledge base keeps it.

Unit tests for the moves, the file, the reply parser, the prompt, the loop on the fake game (log,
checkpoint, reflection, operator) and the watch window and viewer. No ROM, no server."""
import json
import os
from pathlib import Path

import pytest

from harness.core.loop import GOAL_LISTS, Operator
from harness.core.memory import MAX_SET_ASIDE, Change, KnowledgeBase
from harness.core.prompt import ReflectionReason, build_reflection_prompt, reflection_rules_text, rules_text
from harness.core.reply import InvalidReply, parse_reflection, parse_reply
from harness.core.runlog import ASSISTING_KINDS, INTERVENTION_KINDS, read_trial
from tests.test_knowledge import ADAPTER_TEXT, build_kb, kb_config, sample_kb, transcript
from tests.test_knowledge_loop import REFLECT_OK, ReflectingGame, kb_reply, kb_run, records
from tests.test_loop import RIGHT, last_user_text
from tests.test_operator import KB, play
from tests.test_prompt import check_snapshot, observation

TITLE = "## Goals you set aside"
HINT = "Put one of these back in your goals to take it up again."


def texts(kb):
    return [a.text for a in kb.set_aside]


# ---- the moves ----------------------------------------------------------------------


def test_a_goal_left_out_is_set_aside_with_its_turn_and_logged_as_a_change():
    k = KnowledgeBase()
    k.apply(["Deliver the parcel", "Catch some creatures"], [], turn=3)
    assert k.set_aside == ()
    goals, moved = k.apply(["Find the way through the gate", "Catch some creatures"], [], turn=40)
    assert goals.kind == "goals" and moved.kind == "set_aside" and moved.turn == 40
    assert [(a.text, a.turn) for a in k.set_aside] == [("Deliver the parcel", 40)]
    assert moved.old == [] and moved.new == [{"text": "Deliver the parcel", "turn": 40}]
    assert moved.line() == "set aside: Deliver the parcel"
    assert moved.applied and json.dumps(moved.to_json())


def test_clearing_the_goals_sets_them_all_aside_in_order():
    k = KnowledgeBase()
    k.apply(["one", "two", "three"], [], turn=1)
    k.apply([], [], turn=2)
    assert texts(k) == ["one", "two", "three"]


def test_a_goal_that_is_back_in_the_goals_is_taken_off_the_list():
    k = KnowledgeBase()
    k.apply(["A", "B"], [], turn=1)
    k.apply(["C"], [], turn=2)                      # A and B set aside
    assert texts(k) == ["A", "B"]
    changes = k.apply(["C", "a"], [], turn=3)       # the case does not matter
    assert texts(k) == ["B"] and [c.kind for c in changes] == ["goals", "set_aside"]
    assert changes[1].line() == "no longer set aside: A"


def test_a_goal_set_aside_twice_is_listed_once_with_the_newer_turn():
    k = KnowledgeBase()
    k.apply(["A"], [], turn=1)
    k.apply(["B"], [], turn=2)
    k.apply(["A"], [], turn=3)                      # A taken up again, B set aside
    k.apply(["B"], [], turn=4)                      # A again; B taken up
    assert [(a.text, a.turn) for a in k.set_aside] == [("A", 4)]


def test_the_list_holds_five_and_the_oldest_falls_off():
    k = KnowledgeBase()
    for n in range(1, 9):
        k.apply([f"goal {n}"], [], turn=n)
    assert MAX_SET_ASIDE == 5
    assert texts(k) == ["goal 3", "goal 4", "goal 5", "goal 6", "goal 7"]
    assert k.goals == ("goal 8",)


def test_goals_that_do_not_change_set_nothing_aside_and_case_alone_is_a_change_of_text_only_for_the_goals():
    k = KnowledgeBase()
    k.apply(["Find the shop"], [], turn=1)
    assert k.apply(["Find the shop"], [], turn=2) == []
    k.apply(["FIND THE SHOP"], [], turn=3)          # the same goal in other letters: not set aside
    assert k.set_aside == ()


def test_an_operators_goals_replacement_does_not_set_the_old_goals_aside_but_takes_a_goal_up():
    k = KnowledgeBase()
    k.apply(["A", "B"], [], turn=1)
    k.apply(["C"], [], turn=2)                      # A and B set aside by the model
    changes = GOAL_LISTS["goals"](k, ["X", "B"], 5)
    assert [c.kind for c in changes] == ["goals", "set_aside"]
    assert k.goals == ("X", "B") and texts(k) == ["A"]            # C is gone for good; B was put back
    assert GOAL_LISTS["goals"](k, ["Y"], 6)[0].kind == "goals" and texts(k) == ["A"]


def test_the_operator_list_kind_replaces_the_list_and_keeps_turns_of_texts_it_already_had():
    k = KnowledgeBase()
    k.apply(["A", "B"], [], turn=1)
    k.apply([], [], turn=7)
    [c] = GOAL_LISTS["set_aside"](k, ["B", "new one"], 9)
    assert [(a.text, a.turn) for a in k.set_aside] == [("B", 7), ("new one", 9)]
    assert c.line() == "set aside: new one · no longer set aside: A"
    assert GOAL_LISTS["set_aside"](k, ["B", "new one"], 10) == []
    assert GOAL_LISTS["set_aside"](k, [], 11)[0].line() == "no longer set aside: B; new one" and k.set_aside == ()


def test_a_reflections_list_replaces_the_list_and_the_goals_it_leaves_out_are_kept_on_top():
    k = KnowledgeBase()
    k.apply(["A", "B", "C"], [], turn=1)
    k.apply(["D"], [], turn=2)                                     # A, B, C set aside
    changes = k.apply(["E"], [], turn=9, set_aside=["B", "kept text"])
    assert [c.kind for c in changes] == ["set_aside", "goals", "set_aside"]
    assert [(a.text, a.turn) for a in k.set_aside] == [("B", 2), ("kept text", 9), ("D", 9)]
    k.apply(None, [], turn=10, set_aside=[])
    assert k.set_aside == ()


def test_set_aside_texts_are_cleaned_cut_and_deduplicated():
    k = KnowledgeBase(entry_tokens=5)
    k.apply(None, [], turn=1, set_aside=["  two\n  lines ", "TWO LINES", "", "x" * 100])
    assert texts(k)[0] == "two lines" and len(k.set_aside) == 2 and texts(k)[1].endswith("...")


# ---- the file -------------------------------------------------------------------------


def test_the_file_has_the_key_only_while_the_list_is_not_empty_and_old_files_load(tmp_path):
    path = tmp_path / "knowledge.json"
    k = KnowledgeBase(path=path)
    k.apply(["A"], [], turn=1)
    assert "set_aside" not in json.loads(path.read_text())
    k.apply(["B"], [], turn=5)
    assert json.loads(path.read_text())["set_aside"] == [{"text": "A", "turn": 5}]
    back = KnowledgeBase.load(path)
    assert [(a.text, a.turn) for a in back.set_aside] == [("A", 5)] and back.goals == ("B",)
    back.apply(None, [], turn=6, set_aside=[])
    assert "set_aside" not in json.loads(path.read_text())
    old = tmp_path / "old.json"
    old.write_text(json.dumps({"v": 1, "goals": ["x"], "entries": []}))
    assert KnowledgeBase.load(old).set_aside == ()


def test_a_damaged_list_in_a_file_is_skipped_not_fatal(tmp_path):
    path = tmp_path / "k.json"
    path.write_text(json.dumps({"v": 1, "goals": [], "entries": [], "set_aside": [
        {"text": "good", "turn": 4}, {"text": "", "turn": 1}, {"text": 5, "turn": 1}, "bare", {"text": "no turn"}, {"text": "bad turn", "turn": "x"}]}))
    assert [(a.text, a.turn) for a in KnowledgeBase.load(path).set_aside] == [("good", 4), ("no turn", 0)]
    path.write_text(json.dumps({"v": 1, "goals": [], "entries": [], "set_aside": "nonsense"}))
    assert KnowledgeBase.load(path).set_aside == ()


# ---- parsing --------------------------------------------------------------------------


def body(**fields):
    base = {"reasoning": "ok"}
    base.update(fields)
    return json.dumps(base)


def test_a_reflection_may_carry_set_aside_and_it_is_parsed_like_the_side_goals():
    parsed = parse_reflection(body(set_aside=["  one  ", "", "two"]))
    assert parsed.set_aside == ("one", "two") and parsed.set_aside_problem is None
    assert parse_reflection(body(set_aside=[])).set_aside == ()               # clears the list
    assert parse_reflection(body()).set_aside is None and parse_reflection(body(set_aside=None)).set_aside is None
    for bad, why in (("text", "must be a list"), ([1], "must be text"), (["a"] * 6, "the limit is 5")):
        got = parse_reflection(body(set_aside=bad, goals=["still used"]))
        assert got.set_aside is None and why in got.set_aside_problem and got.goals == ("still used",)


def test_a_normal_turns_reply_has_no_such_field():
    for knowledge in (True, False):
        with pytest.raises(InvalidReply) as err:
            parse_reply(body(actions=[{"button": "A"}], set_aside=["x"]), knowledge=knowledge, side_goals=True)
        assert err.value.reason == "extra_field"


# ---- the prompt -----------------------------------------------------------------------


def aside_kb():
    k = sample_kb()
    k.apply(["Find the way out of Town A", "Ask about the shop"], [], turn=12)     # "Learn what ..." is set aside
    return k


def test_the_rules_say_a_goal_left_out_is_kept_and_the_reflection_rules_say_what_the_list_is_for():
    rules = rules_text(False, ADAPTER_TEXT, knowledge=True)
    assert "A goal you leave out of the list is kept in a list of goals set aside, so nothing is lost." in rules
    assert '"set_aside"' not in rules and '"set_aside"' not in rules_text(False, ADAPTER_TEXT, knowledge=True, side_goals=True)
    assert "set aside" not in rules_text(False, ADAPTER_TEXT)
    for side in (False, True):
        refl = reflection_rules_text(ADAPTER_TEXT, side_goals=side)
        assert '- "set_aside": optional. Goals that an earlier answer left out of your goals are kept, so nothing is lost' in refl
        assert refl.index('"goals": optional') < refl.index('"set_aside"') < refl.index('"remember"')


def test_the_section_follows_the_goals_and_the_side_goals_and_exists_only_with_entries():
    plain = build_kb(kb_config(), None)
    assert TITLE not in plain.text and "set_aside" not in [n for n, _ in plain.sections]
    p = build_kb(kb_config(side_goals=True), None, knowledge=aside_kb())
    names = [n for n, _ in p.sections]
    assert names[1:5] == ["goals", "side_goals", "set_aside", "knowledge"]
    assert (f"{TITLE}\n- Learn what the people here want (set aside on turn 12)\n{HINT}\n\n## What you know") in p.text
    p2 = build_kb(kb_config(), None, knowledge=aside_kb())
    assert [n for n, _ in p2.sections][1:4] == ["goals", "set_aside", "knowledge"]


def test_nothing_changes_without_the_knowledge_base(tmp_path):
    from tests.test_prompt import build, make_config
    config = make_config("baseline")
    assert TITLE not in build(config, tmp_path, knowledge=aside_kb()).text


def test_snapshot_goals_set_aside_turn():
    config = kb_config(side_goals=True)
    obs = observation(facts_text="Location: Town A\nPosition: x=6, y=4, facing up\nMode: overworld",
                      dialog_text="Hello! The shop is closed today.")
    k = aside_kb()
    k.apply(None, [], turn=14, set_aside=["Learn what the people here want", "Find a way across the water"])
    k.apply(None, [], turn=16, side_goals=["Try the green door next to the shop"])
    p = build_kb(config, None, knowledge=k, observation=obs, feedback="Moved 2 of 5 steps up, then blocked at (6,4).")
    check_snapshot("goals_set_aside_turn", p.text)


def test_the_reflection_shows_the_list_and_only_when_there_is_one():
    config = kb_config(reflection=True)
    reason = ReflectionReason(event="a battle ended", turns=3, first=False)
    on = build_reflection_prompt(config, ADAPTER_TEXT, observation(), aside_kb(), transcript(), reason)
    assert f"{TITLE}\n- Learn what the people here want (set aside on turn 12)\n{HINT}" in on.text
    assert [n for n, _ in on.sections].index("set_aside") == [n for n, _ in on.sections].index("goals") + 1
    off = build_reflection_prompt(config, ADAPTER_TEXT, observation(), sample_kb(), transcript(), reason)
    assert TITLE not in off.text


# ---- the loop on the fake game ----------------------------------------------------------


def test_a_goal_the_model_drops_is_set_aside_logged_shown_and_sent_to_the_observer(tmp_path):
    events = []
    turns = [kb_reply(goals=["Deliver the parcel", "Catch creatures"]),
             kb_reply(goals=["Find the way through the gate", "Catch creatures"]), RIGHT, RIGHT]
    _, _, model, trial = kb_run(tmp_path, turns, reflection=False, budget=4,
                                observer=lambda name, data: events.append((name, dict(data))))
    recs = records(trial)
    assert [c["kind"] for c in recs[0].extra["knowledge"]["changes"]] == ["goals"]
    changes = recs[1].extra["knowledge"]["changes"]
    assert [c["kind"] for c in changes] == ["goals", "set_aside"]
    assert changes[1]["old"] == [] and changes[1]["new"] == [{"text": "Deliver the parcel", "turn": 2}]
    assert TITLE not in last_user_text(model.calls[1])
    third = last_user_text(model.calls[2])
    assert f"{TITLE}\n- Deliver the parcel (set aside on turn 2)\n{HINT}" in third
    assert json.loads(trial.knowledge_path.read_text())["set_aside"] == [{"text": "Deliver the parcel", "turn": 2}]
    knowledge_events = [d for n, d in events if n == "knowledge"]
    assert knowledge_events[1]["changes"] == ["goals: Find the way through the gate; Catch creatures", "set aside: Deliver the parcel"]
    starts = [d for n, d in events if n == "turn_start"]
    assert "set_aside" not in starts[0]["knowledge"] and "set_aside" not in starts[1]["knowledge"]     # runs without it look as before
    assert starts[2]["knowledge"]["set_aside"] == [{"text": "Deliver the parcel", "turn": 2}]


def test_the_model_takes_a_goal_up_again_by_writing_it_back(tmp_path):
    turns = [kb_reply(goals=["A", "B"]), kb_reply(goals=["C"]), kb_reply(goals=["C", "a"]), RIGHT]
    _, _, model, trial = kb_run(tmp_path, turns, reflection=False, budget=4)
    last = last_user_text(model.calls[3])
    assert "(set aside on turn 2)" in last and "- B (set aside on turn 2)" in last and "- A (set aside" not in last
    assert [c["kind"] for c in records(trial)[2].extra["knowledge"]["changes"]] == ["goals", "set_aside"]


def test_a_reflection_can_set_goals_aside_and_curate_the_list(tmp_path):
    turns = [kb_reply(goals=["A", "B"]), kb_reply(goals=["C"]), RIGHT, RIGHT]
    refl = json.dumps({"reasoning": "B is done.", "goals": ["C", "D"], "set_aside": ["A", "Keep this"]})
    events = []
    _, _, model, trial = kb_run(tmp_path, turns, [refl], game=ReflectingGame(reflect_on={2}), budget=4,
                                observer=lambda name, data: events.append((name, dict(data))))
    info = records(trial)[1].extra["reflection"]
    assert [c["kind"] for c in info["changes"]] == ["set_aside", "goals"]     # nothing left out of "C, D" that was not already kept
    assert [(a["text"], a["turn"]) for a in info["changes"][0]["new"]] == [("A", 2), ("Keep this", 2)]
    assert json.loads(trial.knowledge_path.read_text())["set_aside"] == [{"text": "A", "turn": 2}, {"text": "Keep this", "turn": 2}]
    assert [d["changes"] for n, d in events if n == "reflection"][0][0] == "set aside: Keep this · no longer set aside: B"
    refl_prompt = last_user_text(model.of("reflection")[0])
    assert f"{TITLE}\n- A (set aside on turn 2)\n- B (set aside on turn 2)\n{HINT}" in refl_prompt
    assert '- "set_aside": optional' in model.of("reflection")[0]["messages"][0]["content"]
    assert "- Keep this (set aside on turn 2)" in last_user_text(model.of("turn")[2])


def test_a_bad_set_aside_in_a_reflection_is_dropped_and_logged_not_an_invalid_reply(tmp_path):
    turns = [kb_reply(goals=["A"]), kb_reply(goals=["B"]), RIGHT]
    refl = json.dumps({"reasoning": "Hmm.", "set_aside": "A", "remember": [{"name": "n", "text": "t"}]})
    _, _, _, trial = kb_run(tmp_path, turns, [refl], game=ReflectingGame(reflect_on={2}), budget=3)
    info = records(trial)[1].extra["reflection"]
    assert info["invalid_reason"] is None and "must be a list" in info["set_aside_problem"]
    assert [c["kind"] for c in info["changes"]] == ["added"]
    assert json.loads(trial.knowledge_path.read_text())["set_aside"] == [{"text": "A", "turn": 2}]


def test_a_checkpoint_load_keeps_the_list_and_the_checkpoint_copy_holds_it(tmp_path):
    def operator(trial, game):
        base = Operator(trial)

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
    assert KnowledgeBase.load(beside).set_aside[0].text == "first" and len(KnowledgeBase.load(beside).set_aside) == 1
    live = KnowledgeBase.load(trial.knowledge_path)
    assert [a.text for a in live.set_aside] == ["first", "second"]        # what happened after the checkpoint stays
    assert "- second (set aside on turn 5)" in last_user_text(model.of("turn")[5])


def test_a_resumed_run_starts_with_the_carried_list(tmp_path):
    k = KnowledgeBase(path=tmp_path / "k.json")
    k.apply(["A"], [], turn=1)
    k.apply(["B"], [], turn=3)
    config_kb = KnowledgeBase.load(tmp_path / "k.json", 200, 60)
    assert [(a.text, a.turn) for a in config_kb.set_aside] == [("A", 3)]
    p = build_kb(kb_config(), None, knowledge=config_kb)
    assert "- A (set aside on turn 3)" in p.text


# ---- the operator ---------------------------------------------------------------------


def test_the_operator_kind_is_in_the_lists_the_docstring_names():
    from harness.core.operator import KINDS
    assert "set_aside" in KINDS and "set_aside" in INTERVENTION_KINDS and "set_aside" in ASSISTING_KINDS


def test_the_operator_edits_the_list_and_the_model_is_told(tmp_path):
    events = []
    turns = [kb_reply(goals=["Old goal"]), kb_reply(goals=["Newer goal"]), RIGHT]
    _, _, model, trial, _ = play(tmp_path, turns, [[("step", "")], [("set_aside", "Read the sign\nTry the door")], [("resume", "")]],
                                 budget=3, overrides=KB, events=events)
    data = read_trial(trial.path)
    record = data.records[1]
    first = record.extra["knowledge"]["changes"][0]
    assert first["kind"] == "set_aside" and first["by"] == "operator" and [a["text"] for a in first["new"]] == ["Read the sign", "Try the door"]
    assert record.intervention.kind == "set_aside" and data.trial["assisted"] is True
    assert record.extra["operator"][0]["goals"] == ["Read the sign", "Try the door"]
    prompt = last_user_text(model.calls[1])
    assert "A human replaced your list of goals set aside" in prompt and "- Try the door (set aside on turn 2)" in prompt
    op = next(d for n, d in events if n == "operator" and d["kind"] == "set_aside")
    assert [a["text"] for a in op["after"]["set_aside"]] == ["Read the sign", "Try the door"]
    assert op["after"]["goals"] == ["Old goal"] and "set_aside" not in op["before"]
    assert any("operator set aside: Read the sign; Try the door" in r for r in op["result"])
    # the model's own write after that still sets its old goal aside, on top of the human's list
    assert texts(KnowledgeBase.load(trial.knowledge_path)) == ["Read the sign", "Try the door", "Old goal"]


def test_an_operators_goals_replacement_does_not_set_the_goals_aside(tmp_path):
    turns = [kb_reply(goals=["Model goal"]), kb_reply(), RIGHT]
    _, _, _, trial, _ = play(tmp_path, turns, [[("step", "")], [("goals", "Human goal")], [("resume", "")]], budget=3, overrides=KB)
    k = KnowledgeBase.load(trial.knowledge_path)
    assert k.goals == ("Human goal",) and k.set_aside == ()


def test_the_command_line_accepts_the_kind(tmp_path):
    from harness.__main__ import main
    trial = tmp_path / "trial_1"
    (trial / "operator").mkdir(parents=True)
    assert main(["operator", str(trial), "set_aside", "First", "Second"]) == 0
    from harness.core.operator import read_commands
    [cmd] = read_commands(trial / "operator")
    assert cmd.kind == "set_aside" and cmd.text == "First\nSecond"


# ---- the watch window and the viewer ---------------------------------------------------

pygame = pytest.importorskip("pygame")
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

from harness.live.render import PAD, PANEL_W, Painter  # noqa: E402
from harness.live.state import LiveState, MemChange, diff_knowledge  # noqa: E402
from harness.live.viewer import TrialView  # noqa: E402
from tests.test_live import synthetic_trial  # noqa: E402

ASIDE = [{"text": "Deliver the parcel to the shop in the next town", "turn": 21}, {"text": "Catch a creature", "turn": 30}]


def test_the_live_state_and_painter_show_the_goals_set_aside_dimmer_under_the_goals():
    s = LiveState()
    s.apply("turn_start", dict(turn=31, goals=["Leave town"],
                               knowledge={"goals": ["Leave town"], "set_aside": ASIDE, "entries": []}), 1.0)
    assert s.knowledge["set_aside"] == ASIDE
    painter, width = Painter(), PANEL_W - 2 * PAD
    lines = painter.goal_lines(s, width)
    assert [l.text for l in lines][:2] == ["1. Leave town", "Set aside:"]
    assert [l.text for l in lines][2].startswith("- Deliver the parcel") and "(turn 21)" in " ".join(l.text for l in lines)
    goal_color, aside_color = lines[0].color, lines[2].color
    assert aside_color == lines[1].color and aside_color != goal_color
    detail = [l.text for l in painter.detail_memory_lines(s, width)]
    assert detail[detail.index("GOALS SET ASIDE") + 1].startswith("- Deliver the parcel")
    # the list goes away with the next snapshot that has none, and a run without it looks as before
    s.apply("turn_start", dict(turn=32, goals=["Leave town"], knowledge={"goals": ["Leave town"], "entries": []}), 2.0)
    assert [l.text for l in painter.goal_lines(s, width)] == ["1. Leave town"]
    assert "GOALS SET ASIDE" not in [l.text for l in painter.detail_memory_lines(s, width)]


def test_the_memory_feed_gets_the_change_line_and_the_diff():
    s = LiveState()
    s.apply("turn_start", dict(turn=30, goals=["A"], knowledge={"goals": ["A"], "entries": []}), 1.0)
    s.apply("knowledge", dict(turn=30, changes=["goals: B", "set aside: A"]), 1.5)
    s.apply("turn_start", dict(turn=31, goals=["B"], knowledge={"goals": ["B"], "set_aside": [{"text": "A", "turn": 30}], "entries": []}), 2.0)
    assert [m for m in s.memory][-2:] == ["t30: goals: B", "t30: set aside: A"]
    [change] = [c for c in diff_knowledge(5, {"goals": [], "entries": []}, {"goals": [], "set_aside": [{"text": "A", "turn": 5}], "entries": []})]
    assert change.kind == "set_aside" and change.line() == "set aside: A"
    assert MemChange(5, "set_aside", None, [{"text": "A", "turn": 5}], []).line() == "no longer set aside: A"


def test_the_operator_event_updates_the_list_in_the_window():
    s = LiveState()
    s.apply("turn_start", dict(turn=3, goals=["A"], knowledge={"goals": ["A"], "entries": []}), 1.0)
    s.apply("operator", dict(turn=3, kind="set_aside", text="X", result=["operator set aside: X"], refused=None,
                             before={"goals": ["A"], "entries": []},
                             after={"goals": ["A"], "set_aside": [{"text": "X", "turn": 3}], "entries": []}), 2.0)
    assert s.knowledge["set_aside"] == [{"text": "X", "turn": 3}]
    assert s.memory_changes[-1].kind == "set_aside"


def test_the_viewer_replays_the_list_from_the_recorded_changes(tmp_path):
    trial_dir = synthetic_trial(tmp_path, turns=4)
    lines = [json.loads(l) for l in (trial_dir / "turns.jsonl").read_text().splitlines()]
    lines[1]["extra"] = {"knowledge": {"changes": [
        {"kind": "goals", "turn": 2, "name": None, "old": ["A", "B"], "new": ["B"], "reason": None, "cut": False},
        {"kind": "set_aside", "turn": 2, "name": None, "old": [], "new": [{"text": "A", "turn": 2}], "reason": None, "cut": False}],
        "recall": [], "notice": None}}
    lines[3]["extra"] = {"reflection": {"trigger": "interval", "reasoning": "Done with A.", "invalid_reason": None, "latency_s": 1.0, "changes": [
        {"kind": "set_aside", "turn": 4, "name": None, "old": [{"text": "A", "turn": 2}], "new": [], "reason": None, "cut": False}]}}
    (trial_dir / "turns.jsonl").write_text("".join(json.dumps(l) + "\n" for l in lines))
    view = TrialView(trial_dir)
    assert "set_aside" not in (view.state_at(0).knowledge or {})
    assert view.state_at(1).knowledge["set_aside"] == [{"text": "A", "turn": 2}]
    assert view.state_at(2).knowledge["set_aside"] == [{"text": "A", "turn": 2}]
    last = view.state_at(3)
    assert "set_aside" not in last.knowledge
    assert [c.line() for c in last.memory_changes][-2:] == ["set aside: A", "no longer set aside: A"] or \
        [c.line() for c in last.memory_changes][-1] == "no longer set aside: A"


def test_a_picture_of_the_goals_box_with_a_goal_set_aside(tmp_path):
    """Set ASIDE_PICTURES to a folder to keep the pictures and look at them."""
    from tests.test_live import save
    from tests.test_live_layout import K1, WINDOW_SIZE, draw, rich_window
    w = rich_window()
    known = {"goals": ["Leave town", K1["goals"][1]], "set_aside": ASIDE, "entries": K1["entries"]}
    w.state.apply("turn_start", dict(turn=31, mode="other", location="Pallet Town", goals=known["goals"], knowledge=known), 40.0)
    folder = Path(os.environ.get("ASIDE_PICTURES") or tmp_path)
    save(draw(w, WINDOW_SIZE, 113.0), folder / "goals_set_aside_window.png")
    w.handle_key(pygame.K_TAB)
    save(draw(w, WINDOW_SIZE, 113.0), folder / "goals_set_aside_detail.png")
    assert (folder / "goals_set_aside_window.png").stat().st_size > 5_000 and (folder / "goals_set_aside_detail.png").stat().st_size > 5_000
