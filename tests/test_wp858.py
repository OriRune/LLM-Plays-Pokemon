"""Fix pack 2, core items (WP8.58; Dec 12, 2026, from the night's two-model review and the Luna and Terra audits).

1. A model-written recap's digest never holds an operator's testing command or a checkpoint's file name (the Dec 6
   Qwen 4 game: "a person ran a testing command: help" before turn 7750, in the digest the model recaps from).
2. A step sent with ``continue`` and a goal number stays with the goal it served when the same reply renumbered the
   goals.
3. A prompt the server never answered uses up nothing of the step: its free turn, "Back to your step", the expiry line.
4. A ``remember`` whose text is only a copied claim line is refused and leaves the entry as it was (it had deleted it).
6. ``recaps_from_log`` (``python -m harness recap``) rebuilds every recap, not only the newest 200.
7. The skipped-turn diagnosis parses the reply with the trial's own switches.
8. The console counts a reflection's, the goal menu's and the ladder's tokens once, as their own calls.
17. The goal menu's stall sentence does not count turns the area notice does not count (a battle's) as "nothing new".
23. The line after the explored text names only places a used way reaches when the text marks one it does not.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from PIL import Image

from harness.core.config import parse_config
from harness.core.goal_menu import logged_novelty, stall_sentence
from harness.core.intent import StepInput, StepKeeper
from harness.core.interfaces import Scenario
from harness.core.memory import KnowledgeBase
from harness.core.model_client import ModelError
from harness.core.operator import write_command
from harness.core.prompt import EXPLORED_WALK_LINE, EXPLORED_WALK_LINE_REACHED
from harness.core.recap import (COMMAND_SHOWN, KEPT, RecapKeeper, allowed_views, recap_beat, recaps_from_log,
                                screen_stretch)
from harness.core.reply import reply_problem, skip_reason, skipped_turn_text
from harness.core.runlog import RunLog, TurnRecord, read_trial
from harness.core.story import Stretch, build_digest
from harness.core.loop import run_trial
from harness.web.console import TrialIndex, build_tab, play_calls, side_calls
from tests.test_prompt import build, make_config, observation
from tests.test_wp834 import PointsGame, Model as RecapModel, record as recap_record
from tests.test_wp837 import STEP, ScreenGame, prompts, records, reply, step_run, step_section

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "wp858"
FRAME = Image.new("RGB", (4, 4))


def _fixture_records(name: str) -> list[TurnRecord]:
    return [TurnRecord.from_json(json.loads(line))
            for line in (FIXTURES / name).read_text(encoding="utf-8").splitlines() if line.strip()]


# ---- 1. operator commands and checkpoint names never reach a recap the model sees -------------------------


def test_the_recap_digest_of_real_turns_has_no_testing_command():
    recs = _fixture_records("qwen4_command_turns.jsonl")
    [command] = [op for r in recs for op in r.extra.get("operator") or [] if op.get("kind") == "command"]
    assert command["text"] == "help"
    stretch = Stretch([recap_beat(r) for r in recs])
    assert "a person ran a testing command: help" in build_digest(stretch, 3000).text   # the story keeps it
    config = parse_config({"help": {"notes": False, "knowledge_base": True, "recap": True}})
    for allow in (None, allowed_views(config.help)):
        digest = build_digest(screen_stretch(stretch, allow), 3000).text
        assert "testing command" not in digest and COMMAND_SHOWN in digest


def test_a_checkpoint_load_is_named_without_its_file():
    r = recap_record(3, extra={"operator": [{"kind": "checkpoint_load", "file": "turn_007700.state"},
                                            {"kind": "command", "text": "give MASTER BALL", "result": ["ok"]}]})
    stretch = Stretch([recap_beat(recap_record(1)), recap_beat(recap_record(2)), recap_beat(r)])
    digest = build_digest(screen_stretch(stretch, None), 3000).text
    assert "turn_007700" not in digest and "MASTER BALL" not in digest
    assert "a person loaded an earlier checkpoint" in digest and COMMAND_SHOWN in digest


class CommandGame(PointsGame):
    """The corridor with an operator command that does nothing."""

    def operator_command(self, text):
        return f"ran {text}"


def test_a_live_model_recap_never_sees_the_command(tmp_path):
    config = parse_config({"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 4},
                           "help": {"notes": False, "knowledge_base": True, "recap": True},
                           "prompt": {"recap_turns": 5, "recap_source": "model"}}, base_dir=tmp_path)
    game, model = CommandGame(40), RecapModel()
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    write_command(trial.path / "operator", "command", "give MASTER BALL")
    run_trial(config, game, model, trial, Scenario("corridor", "walk", tmp_path / "none.state", None, 6),
              seed=11, idle_frames=30, sleep=lambda s: None)
    assert any(op.get("kind") == "command" for r in read_trial(trial.path).records
               for op in r.extra.get("operator") or [])
    asked = model.recap_calls[0]["messages"][1]["content"]
    assert "MASTER BALL" not in asked and "testing command" not in asked and COMMAND_SHOWN in asked


# ---- 2. a continued step stays with its goal --------------------------------------------------------------


def test_a_continue_with_a_number_reads_it_as_the_prompt_numbered_the_goals():
    kb = KnowledgeBase()
    kb.set_goals(["Reach the end"], 1)
    keeper = StepKeeper(kb)
    keeper.apply(StepInput(do="Walk right", goal=1, status="new"), 1)
    assert keeper.step.goal == "Reach the end"
    shown = list(kb.goals)
    kb.set_goals(["Find the key", "Reach the end"], 2)   # the same reply put a new goal first
    changes, _ = keeper.apply(StepInput(goal=1, status="continue"), 2, shown_goals=shown)
    assert keeper.step.goal == "Reach the end" and changes == [{"kind": "continued", "turn": 2}]
    # without the list as shown (the old behaviour) the number bound the step to the new goal 1
    old = StepKeeper(kb, step=keeper.step)
    old.apply(StepInput(goal=1, status="continue"), 3)
    assert old.step.goal == "Find the key"
    # a number that names another goal of the list as shown still moves the step there
    kb.set_goals(["Find the key", "Reach the end", "Talk to the man"], 4)
    keeper.apply(StepInput(goal=2, status="continue"), 4, shown_goals=["Reach the end", "Talk to the man"])
    assert keeper.step.goal == "Talk to the man"


def test_through_the_loop_a_reordered_reply_keeps_the_step(tmp_path):
    turns = [reply(goals=["Reach the end"], step=STEP),
             reply(goals=["Find the key", "Reach the end"], step={"goal": 1, "status": "continue"}),
             reply()]
    _, model, trial = step_run(tmp_path, turns, budget=3)
    recs = records(trial)
    assert recs[1].extra["step"]["after"]["goal"] == "Reach the end"
    assert 'for goal 2 "Reach the end"' in step_section(prompts(model)[2])


# ---- 3. a prompt the server never answered uses up nothing of the step ------------------------------------


def test_a_failed_call_leaves_the_back_line_and_the_clock(tmp_path):
    game = ScreenGame({2: ("battle 1", "FIGHT  BAG")})
    failure = ModelError("connection", "down")
    turns = [reply(goals=["Reach the end"], step=STEP), reply(), reply(), failure, reply(), reply()]
    _, model, trial = step_run(tmp_path, turns, game=game, budget=6)
    recs = records(trial)
    p = prompts(model)
    # turn 4's prompt (after the battle) said "Back to your step", but the server never answered it
    assert recs[3].skipped and recs[3].extra["step"]["uncounted"] is True
    assert step_section(p[3]).startswith("Back to your step, now that battle 1 is over")
    assert step_section(p[4]).startswith("Back to your step, now that battle 1 is over")   # said again on turn 5
    shown = [r.extra["step"]["active"]["shown"] for r in recs[1:]]
    assert shown == [1, 1, 2, 2, 3]   # turn 4's free turn (logged before the call) was put back: turn 5 is 2 again


def test_a_failed_call_does_not_use_up_the_expiry_line(tmp_path):
    failure = ModelError("connection", "down")
    turns = [reply(goals=["Reach the end"], step=STEP), reply(), failure, reply(), reply()]
    _, model, trial = step_run(tmp_path, turns, budget=5, prompt={"step_turns": 1})
    p = prompts(model)
    expired = ('Your step from turn 1, "Walk to the end of the corridor", has run 1 turns without being done; '
               'set a new one or say it is blocked.')
    assert step_section(p[2]) == expired and records(trial)[2].skipped
    assert step_section(p[3]) == expired   # shown again: the model never saw it
    assert step_section(p[4]) is None


# ---- 4. a remember of only a copied claim line ------------------------------------------------------------

# A claim line as the Qwen 4 bench trial of Dec 6 (claim_check on, V1 start) was shown it under an entry.
CLAIM_LINE = ("(The game shows ways not tried yet: In Vermilion City, its west side was never seen; the way on past "
              "the east edge at y=16 and the door at (14,25) have not been used; you have never stood in its west part "
              "(no way you have used reaches it) (you are there now).)")


def test_a_write_of_only_a_claim_line_keeps_the_entry():
    kb = KnowledgeBase()
    kb.write("vermilion_gym_entrance_blocked", "The gym entrance around (33,12) is blocked.", 7398)
    change = kb.write("vermilion_gym_entrance_blocked", CLAIM_LINE, 7400)
    assert change.kind == "refused" and change.reason == "copied"
    assert kb.get("vermilion_gym_entrance_blocked").text == "The gym entrance around (33,12) is blocked."
    assert "still in your memory, unchanged" in change.notice
    # a write with the entry's own words and the line after it is kept without the line
    kept = kb.write("vermilion_gym_entrance_blocked", "The gym door is locked. " + CLAIM_LINE, 7401)
    assert kept.kind == "replaced" and kept.new == "The gym door is locked."
    # an empty text still deletes
    assert kb.write("vermilion_gym_entrance_blocked", "", 7402).kind == "deleted"
    # a new name with only the line is not saved
    assert kb.write("route_4_note", CLAIM_LINE, 7403).reason == "copied" and kb.get("route_4_note") is None


# ---- 6. the offline rebuild keeps every recap ---------------------------------------------------------------


def test_recaps_from_log_keeps_more_than_the_live_cap(tmp_path):
    config = parse_config({"run": {"runs_dir": str(tmp_path / "runs")}}, base_dir=tmp_path)
    trial = RunLog(config).trial(1, seed=1, idle_frames=0)
    n = (KEPT + 5) * 2
    for t in range(1, n + 1):
        trial.log_turn(recap_record(t, place="Town" if t % 4 else "Road"), frame=FRAME)
    trial.finalize("budget")
    recaps, _ = recaps_from_log(trial.path, interval=2)
    assert len(recaps) == KEPT + 5 and recaps[0].first_turn == 1 and recaps[-1].last_turn == n
    live = RecapKeeper(2, 90)
    for r in read_trial(trial.path).records:
        live.add_record(r)
    assert len(live.recaps) == KEPT   # a live sidecar stays small


# ---- 7. the skipped-turn diagnosis uses the trial's switches -----------------------------------------------


def test_the_diagnosis_parses_with_the_trials_switches():
    raw = json.dumps({"reasoning": "go", "actions": [{"button": "A"}], "step": "talk to him"})
    off = {"knowledge": True, "commentary": False, "intent": False}
    problem = reply_problem(raw, "extra_field", off)
    assert problem is not None and "step" in problem
    assert reply_problem(raw, "extra_field") is None   # every switch on: the step is allowed, nothing found
    assert "step" in skipped_turn_text("extra_field", reply=raw, switches=off)
    assert skip_reason("extra_field", raw, off).startswith("extra_field:")
    assert skip_reason("extra_field", raw) == "extra_field"


# ---- 8. the console counts each call once -------------------------------------------------------------------

# Luna's turn 39165: the record's totals hold the play call and the reflection after it.
LUNA_39165 = {"turn": 39165, "prompt_tokens": 27646, "completion_tokens": 395, "latency_s": 20.0,
              "reflection": {"trigger": "a battle ended", "prompt_tokens": 13267, "completion_tokens": 274,
                             "latency_s": 8.0}}


def _luna_record():
    r = recap_record(LUNA_39165["turn"], extra={"model_calls": [{"thinking": "off"}],
                                                "reflection": dict(LUNA_39165["reflection"])})
    r.prompt_tokens, r.completion_tokens, r.latency_s = (LUNA_39165["prompt_tokens"], LUNA_39165["completion_tokens"],
                                                         LUNA_39165["latency_s"])
    return r


def test_the_play_call_no_longer_holds_the_reflections_tokens():
    r = _luna_record()
    [play] = play_calls(r)
    assert (play["prompt_tokens"], play["completion_tokens"]) == (27646 - 13267, 395 - 274)
    assert play["latency_s"] == 12.0
    assert side_calls(r) == [("reflection", {"prompt_tokens": 13267, "completion_tokens": 274, "latency_s": 8.0,
                                             "cached_tokens": None})]


def test_the_model_tab_totals_by_kind(tmp_path):
    config = parse_config({"run": {"runs_dir": str(tmp_path / "runs")}}, base_dir=tmp_path)
    trial = RunLog(config).trial(1, seed=1, idle_frames=0)
    trial.log_turn(_luna_record(), frame=FRAME)
    trial.finalize("budget")
    index = TrialIndex(trial.path)
    blocks = {b.get("title"): b for b in build_tab(index, "model", 39165)["blocks"]}
    rows = blocks["Calls on turn 39165"]["rows"]
    assert [r[1] for r in rows] == ["play", "reflection"]
    assert sum(int(r[2] or 0) for r in rows) == 27646
    totals = dict(blocks["Up to turn 39165"]["rows"])
    assert totals["play tokens in"] == f"{27646 - 13267:,}"
    assert totals["reflection calls"] == "1, tokens in 13,267, out 274"


# ---- 17. battle turns are not "nothing new" ----------------------------------------------------------------


def test_terras_menu_counts_only_the_turns_that_counted():
    data = json.loads((FIXTURES / "terra_t15244_menu.json").read_text(encoding="utf-8"))
    menu, stuck = data["menu"], {int(t): s for t, s in data["stuck"].items()}
    assert menu["stall"].endswith("has been your goal for 216 turns with nothing new on 166 of them.")   # as logged
    records_ = [{"turn": t, "note": None, "novel": logged_novelty(s), "held": True} for t, s in sorted(stuck.items())]
    sentence, facts = stall_sentence(menu["goal"], 15028, 15244, records_)
    assert facts["novel_counted"] == 156 and facts["nothing_new"] == 106
    assert sentence == (f'"{menu["goal"]}" has been your goal for 216 turns, with nothing new on 106 of the 156 '
                        "that counted.")


def test_logged_novelty():
    assert logged_novelty({"novel": True, "area_counted": False}) is True
    assert logged_novelty({"novel": False, "area_counted": False}) is None
    assert logged_novelty({"novel": False, "area_counted": True}) is False
    assert logged_novelty({"novel": False}) is False and logged_novelty(None) is None
    # a log that covers only the latest turns keeps its words
    recs = [{"turn": t, "note": None, "novel": False if t > 60 else None, "held": True} for t in range(1, 101)]
    assert stall_sentence("G", 0, 100, recs)[0] == '"G" has been your goal for 100 turns, with nothing new on 40 of the last 40.'


# ---- 23. the walk line beside a place no used way reaches ---------------------------------------------------

# Luna's turn 40674: the "Other places" line of the explored text (cut).
LUNA_40674 = ("Other places you have been, latest first, with the exits seen there but not used yet: Victory Road - 1F "
              "(north part: none; not reached by any way you have used); Victory Road - 1F (south part: none); "
              "Route 22 - North Entrance (none).")


def test_the_walk_line_says_which_places_a_walk_reaches(tmp_path):
    config = make_config("full", pathfinder=True)
    plain = dict(build(config, tmp_path).sections)["explored"]
    assert plain.endswith("\n" + EXPLORED_WALK_LINE)   # nothing marked: as before
    marked = dict(build(config, tmp_path, observation=observation(explored_text=LUNA_40674)).sections)["explored"]
    assert marked.endswith("\n" + EXPLORED_WALK_LINE_REACHED) and EXPLORED_WALK_LINE not in marked
    parts = observation(explored_text="This place is 2 parts with no walk between them; no way you have used "
                                      "reaches the north part.")
    assert dict(build(config, tmp_path, observation=parts).sections)["explored"].endswith(EXPLORED_WALK_LINE_REACHED)
