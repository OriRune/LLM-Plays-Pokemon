"""WP7.33: the ``explore`` action (``explore_action``), offered only for a few turns after a stuck notice.

Without the ROM: the config, the reply item, the window (``stuck.ExploreWindow``), and through the loop
with a fake game and a scripted model: offered only on a notice's turn and the next ``prompt.explore_turns``,
the sentence in the prompt only then (never in the rules), one explore that walked closing the window, an
explore sent outside the window costing no retry and told why, the window kept by a checkpoint and a resume,
the summary's counts, and replay.

With the ROM (``rom``): ``Gen3Adapter.act`` with an ``Explore`` on real saves: the walk ends where the target
line said (ground, a side, a way out that is crossed), the target in another place (through one exit),
no target, not offered, and twice in one act.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from harness.core.config import PRESETS, ConfigError, HelpConfig, parse_config
from harness.core.interfaces import ActResult, Button, Explore, Observation, Press, Scenario, WalkTo
from harness.core.loop import ResumeFrom, run_trial
from harness.core.prompt import EXPLORE_UNAVAILABLE_TEXT, explore_offer_text, rules_text
from harness.core.reply import InvalidReply, action_from_json, action_json, actions_text, parse_reply, reply_schema
from harness.core.runlog import RunLog, read_trial
from harness.core.runner import _Metrics, replay_trial
from harness.core.stuck import ExploreWindow
from tests.test_loop import CorridorGame, ScriptedModel, last_user_text, reply
from tests.test_prompt import ADAPTER_TEXT

ROOT = Path(__file__).resolve().parent.parent
OFFER = '{"explore": true}'
HELP = {"preset": "full", "pathfinder": True, "explore_action": True}


# --- Config, reply, window ------------------------------------------------------------------

def test_the_switch_is_opt_in_and_needs_the_pathfinder_the_memory_and_the_notices():
    assert all(not values["explore_action"] for values in PRESETS.values())
    assert HelpConfig(preset="full", pathfinder=True, explore_action=True).explore_action
    for missing in ({"pathfinder": False}, {"exploration_map": False}, {"loop_detection": False}):
        with pytest.raises(ConfigError, match="explore_action needs"):
            HelpConfig(**{"preset": "full", "pathfinder": True, "explore_action": True, **missing})
    assert parse_config({}).prompt.explore_turns == 2
    with pytest.raises(ConfigError):
        parse_config({"prompt": {"explore_turns": -1}})


def test_the_reply_item():
    text = json.dumps({"reasoning": "r", "actions": [{"explore": True}, {"button": "A"}]})
    assert parse_reply(text, explore=True).presses == (Explore(), Press(Button.A))
    with pytest.raises(InvalidReply, match="missing_field"):
        parse_reply(text, pathfinder=True)                                   # switch off: as before
    for bad in (False, 1, "yes", None):
        with pytest.raises(InvalidReply, match="bad_type"):
            parse_reply(json.dumps({"reasoning": "r", "actions": [{"explore": bad}]}), explore=True)
    with pytest.raises(InvalidReply, match="extra_field"):
        parse_reply(json.dumps({"reasoning": "r", "actions": [{"explore": True, "x": 1}]}), explore=True)
    split = parse_reply(json.dumps({"reasoning": "r", "actions": [{"explore": True, "button": "A"}]}), explore=True)
    assert split.presses == (Explore(), Press(Button.A)) and split.split_items == (1,)
    assert action_json(Explore()) == {"explore": True} and action_from_json({"explore": True}, "x") == Explore()
    assert actions_text([Explore(), Press(Button.UP, 2)]) == "explore, UP x2"
    many = [{"explore": True}] + [{"button": "UP"}] * 11
    assert len(parse_reply(json.dumps({"reasoning": "r", "actions": many}), explore=True).presses) == 12  # counts 1
    schema = json.dumps(reply_schema(pathfinder=True, explore=True))
    assert '"explore"' in schema and '"explore"' not in json.dumps(reply_schema(pathfinder=True))


def test_the_window():
    w = ExploreWindow(2)
    assert w.begin(False) == (False, 0, False)
    w.end(False)
    assert w.begin(True) == (True, 2, True)
    w.end(False)
    assert w.begin(False) == (True, 1, False)
    w.end(False)
    assert w.begin(True) == (True, 2, False)          # a notice in the window fills it again: not a new window
    w.end(True)                                        # used: closed
    assert w.begin(False) == (False, 0, False)
    w.end(False)
    assert w.begin(True) == (True, 2, True) and w.windows == 2
    copy = ExploreWindow(2)
    copy.load(w.state())
    assert (copy.left, copy.windows) == (3, 2)
    copy.load({"left": True, "windows": "x"})          # unreadable: left as it was
    assert (copy.left, copy.windows) == (3, 2)
    assert ExploreWindow(0).begin(True) == (True, 0, True)


def test_the_sentence_says_what_the_action_does_and_no_more():
    assert explore_offer_text(2).startswith('Offered now: the action {"explore": true}.')
    assert "on this turn or one of the next 2;" in explore_offer_text(2)
    assert "on this turn or the next one;" in explore_offer_text(1)
    assert "on this turn only;" in explore_offer_text(0)
    for t in (0, 1, 2):
        assert all(word not in explore_offer_text(t).lower() for word in ("north", "door", "oak", "route", "town"))
    # the rules never name it, whatever the switches
    assert "explore" not in rules_text(False, ADAPTER_TEXT, pathfinder=True).lower()


# --- Through the loop, with a fake game ---------------------------------------------------------

class ExploreCorridor(CorridorGame):
    """The corridor (LEFT at x=0 is blocked, so a model pressing LEFT is looping), with an ``Explore`` that
    moves 3 tiles right when offered, and checkpoints in files."""

    def __init__(self):
        super().__init__(length=20, seen_text=())
        self.kwargs: list[dict] = []

    def act(self, presses, *, auto_advance_text=False, **kwargs):
        self.kwargs.append(dict(kwargs))
        executed, info, stop, feedback = [], None, None, []
        for p in presses:
            if isinstance(p, Explore):
                executed.append(p)
                if kwargs.get("explore") is not True or (info is not None and info["used"]):
                    info = info or {"used": False, "outcome": "unavailable", "target": None, "kind": None}
                    stop, feedback = "explore_unavailable", feedback + ["explore pressed nothing: it is not offered on this turn."]
                    break
                self.x = min(self.x + 3, self.length)
                info = {"used": True, "outcome": "arrived", "target": f"Ground you have not walked: x={self.x}.",
                        "kind": "ground"}
                feedback.append(f"Explored toward x={self.x}.")
                continue
            r = super().act([p], auto_advance_text=auto_advance_text)
            executed += list(r.executed)
            feedback.append(r.feedback)
            if r.stop_event:
                stop = r.stop_event
                break
        return ActResult(tuple(executed), len(presses), stop, " ".join(feedback), frames=24 * len(executed),
                         explore=info)

    def save_checkpoint(self, path):
        Path(path).write_text(json.dumps({"x": self.x}))

    def load_checkpoint(self, path):
        self.x = json.loads(Path(path).read_text())["x"]


LEFT = reply([{"button": "LEFT"}])
EXPLORE = reply([{"explore": True}])


def _run(tmp_path, script, *, budget=8, help_=None, prompt=None, resume=None, trial_no=1, json_schema=False):
    data = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 4},
            "help": dict(HELP if help_ is None else help_), "model": {"json_schema": json_schema}}
    if prompt:
        data["prompt"] = prompt
    config = parse_config(data, base_dir=tmp_path)
    game, model = ExploreCorridor(), ScriptedModel(script)
    log = RunLog(config)
    trial = log.trial(trial_no, seed=trial_no, idle_frames=0)
    scenario = Scenario("c", "c", tmp_path / "none.state", None, budget)
    result = run_trial(config, game, model, trial, scenario, seed=trial_no, idle_frames=0, sleep=lambda s: None,
                       resume=resume)
    return result, game, model, trial, scenario


def _offers(model):
    return [OFFER in last_user_text(c) for c in model.calls]


def test_offered_only_on_a_notice_turn_and_the_next_two(tmp_path):
    result, game, model, trial, _ = _run(tmp_path, [LEFT], budget=8)
    recs = read_trial(trial.turns_path.parent).records
    assert [r.extra["stuck"]["events"] for r in recs][:3] == [[], [], ["nudge"]]
    assert [r.extra["explore"]["offered"] for r in recs] == [False, False, True, True, True, False, False, False]
    assert [r.extra["explore"]["turns_left"] for r in recs][2:5] == [2, 1, 0]
    assert [r.extra["explore"]["opened"] for r in recs] == [False, False, True] + [False] * 5
    assert _offers(model) == [False, False, True, True, True, False, False, False]
    assert explore_offer_text(2) in last_user_text(model.calls[2]) and explore_offer_text(0) in last_user_text(model.calls[4])
    notice = last_user_text(model.calls[3]).split("## Notice")[1]
    assert notice.strip().endswith(explore_offer_text(1))     # the last sentence of the Notice section
    assert all("explore" not in c["messages"][0]["content"].lower() for c in model.calls)   # never in the rules
    assert [k.get("explore") for k in game.kwargs] == [False, False, True, True, True, False, False, False]
    assert result.stuck["explore_windows"] == 1


def test_switch_off_changes_nothing(tmp_path):
    _, game, model, trial, _ = _run(tmp_path, [LEFT], budget=4, help_={"preset": "full", "pathfinder": True})
    assert game.kwargs == [{}] * 4
    assert not any(OFFER in json.dumps(c["messages"]) for c in model.calls)
    assert all("explore" not in r.extra for r in read_trial(trial.turns_path.parent).records)


def test_the_schema_names_it_only_when_offered(tmp_path):
    _, _, model, _, _ = _run(tmp_path, [LEFT], budget=4, json_schema=True)
    assert ['"explore"' in json.dumps(c["schema"]) for c in model.calls] == [False, False, True, True]


def test_one_explore_that_walked_closes_the_window_until_the_next_notice(tmp_path):
    script = [LEFT, LEFT, EXPLORE, LEFT, LEFT, EXPLORE] + [LEFT] * 20
    result, game, model, trial, _ = _run(tmp_path, script, budget=16)
    recs = read_trial(trial.turns_path.parent).records
    third = recs[2].extra["explore"]
    assert third["offered"] and third["sent"] and third["used"] and third["kind"] == "ground"
    assert third["target"] == "Ground you have not walked: x=3." and third["outcome"] == "arrived"
    assert recs[2].executed == (Explore(),) and recs[2].stop_event is None
    assert [r.extra["explore"]["offered"] for r in recs[3:6]] == [False, False, False]   # closed by the use
    sixth = recs[5].extra["explore"]
    assert sixth["sent"] and not sixth["offered"] and not sixth["used"] and sixth["outcome"] == "unavailable"
    assert recs[5].stop_event == "explore_unavailable" and recs[5].invalid_reason is None and not recs[5].attempts
    assert recs[5].feedback == "explore pressed nothing: it is not offered on this turn."      # the adapter's line
    assert last_user_text(model.calls[6]).count(EXPLORE_UNAVAILABLE_TEXT) >= 1                # what the model is told
    later = [r.turn for r in recs if r.extra["explore"]["opened"]]
    assert later[0] == 3 and len(later) == 2                                                   # a later notice reopens it
    metrics = _Metrics()
    metrics.add(recs)
    ex = metrics.result()["explore"]
    assert ex["windows"] == 2 and ex["sent_offered"] == 1 and ex["used"] == 1 and ex["sent_unavailable"] == 1
    assert ex["turns_offered"] == sum(r.extra["explore"]["offered"] for r in recs) and ex["turns_logged"] == 16


def test_sent_outside_the_window_costs_no_retry(tmp_path):
    result, game, model, trial, _ = _run(tmp_path, [EXPLORE, LEFT], budget=2)
    recs = read_trial(trial.turns_path.parent).records
    assert recs[0].stop_event == "explore_unavailable" and not recs[0].skipped and len(model.calls) == 2
    assert result.invalid_replies == 0
    assert EXPLORE_UNAVAILABLE_TEXT in last_user_text(model.calls[1])
    assert OFFER not in last_user_text(model.calls[1])          # the feedback says when; the action is not offered


def test_the_window_survives_a_checkpoint_and_a_resume(tmp_path):
    # turns 3 to 5 are offered; the checkpoint after turn 4 holds one more offered turn
    _, _, _, trial, scenario = _run(tmp_path, [LEFT], budget=4)
    cp = trial.checkpoint_path(turn=4)
    sidecar = json.loads(cp.with_name(cp.name + ".loop.json").read_text())
    assert sidecar["explore"] == {"left": 1, "windows": 1}
    _, game, model, second, _ = _run(tmp_path, [LEFT], budget=2, trial_no=2, resume=ResumeFrom(cp, 4, 0, True))
    recs = read_trial(second.turns_path.parent).records
    assert [r.turn for r in recs] == [5, 6]
    assert [r.extra["explore"]["offered"] for r in recs] == [True, False]
    assert _offers(model) == [True, False]
    _, _, model, third, _ = _run(tmp_path, [LEFT], budget=1, trial_no=3, resume=ResumeFrom(cp, 4, 0, False))
    assert _offers(model) == [False]                            # fresh memory: closed


def test_a_trial_with_explores_replays(tmp_path):
    script = [LEFT, EXPLORE, LEFT, EXPLORE, LEFT, LEFT, LEFT]
    _, _, _, trial, scenario = _run(tmp_path, script, budget=10)
    recs = read_trial(trial.turns_path.parent).records
    assert {r.extra["explore"]["outcome"] for r in recs if r.extra["explore"]["sent"]} >= {"unavailable"}
    replayed = replay_trial(trial.turns_path.parent, ExploreCorridor(), scenario, idle_frames=0)
    assert replayed.reproduced, replayed.describe()
    # a log whose offers were changed does not replay: the flag is taken from the log, turn by turn
    lines = trial.turns_path.read_text().splitlines()
    first_sent = next(i for i, r in enumerate(recs) if r.extra["explore"]["sent"])
    rec = json.loads(lines[first_sent])
    rec["extra"]["explore"]["offered"] = not rec["extra"]["explore"]["offered"]
    lines[first_sent] = json.dumps(rec)
    trial.turns_path.write_text("\n".join(lines) + "\n")
    assert not replay_trial(trial.turns_path.parent, ExploreCorridor(), scenario, idle_frames=0).reproduced


# --- On the real game ---------------------------------------------------------------------------

FIX = ROOT / "tests" / "fixtures" / "target"


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


def _where(a):
    facts, _ = a.executor.facts()
    return facts.location, (facts.snapshot.x, facts.snapshot.y)


def _explore(a, actions=(Explore(),), offered=True):
    """Observe (the target line the model would be shown), then act; returns (line, target, result)."""
    obs = a.observe()
    target = a.last_target
    return obs.target_text, target, a.act(list(actions), auto_advance_text=True, explore=offered)


@pytest.mark.rom
def test_rom_a_side_is_walked_to_where_the_line_says_and_the_rest_of_the_actions_run(adapter):
    adapter.resume(FIX / "gemma26_turn100.state")                     # Pallet Town at (16,14), before the starter
    line, target, r = _explore(adapter, [Explore(), Press(Button.UP)])
    assert line == ("The north side of this place has not been seen: (12,6), 12 steps from here (north of you), "
                    "brings more of it into view.")
    assert target.kind == "side" and tuple(target.tile) == (12, 6)
    assert r.executed == (Explore(), Button.UP) and r.stop_event is None
    assert r.feedback.startswith(
        'Explored toward "The north side of this place has not been seen: (12,6), 12 steps from here (north of '
        'you), brings more of it into view": walked 12 steps to (12,6), then moved 1 step up')
    assert _where(adapter) == ("Pallet Town", (12, 5))
    assert r.explore == {"used": True, "outcome": "arrived", "target": line, "kind": "side", "tile": [12, 6],
                         "press": None, "steps": 12, "event": None, "entered": None, "end": [12, 6], "again": False}
    walk = r.details["walks"][0]
    assert walk["explore"] is True and walk["target_kind"] == "side" and walk["end"] == [12, 6]


@pytest.mark.rom
def test_rom_a_way_out_is_walked_to_and_crossed(adapter):
    adapter.resume(FIX / "qwen36_turn50.state")                       # Pallet Town at (3,7), with the starter
    line, target, r = _explore(adapter)
    assert line == ("A way out of here you have not used: the north edge at x=12..13, 16 steps from here to (12,0) "
                    "(north-east of you), then UP crosses it.")
    assert (target.kind, tuple(target.tile), target.press) == ("exit", (12, 0), "up")
    assert r.feedback == ('Explored toward "A way out of here you have not used: the north edge at x=12..13, 16 steps '
                          'from here to (12,0) (north-east of you), then UP crosses it": walked 16 steps to (12,0), '
                          'then crossed into Route 1.')
    assert r.executed == (Explore(),) and r.stop_event is None                # the last item: as a walk_to
    assert r.explore["entered"] == "Route 1" and r.explore["steps"] == 17 and r.explore["used"]
    assert _where(adapter)[0] == "Route 1"


@pytest.mark.rom
def test_rom_the_target_in_another_place_goes_through_one_exit(adapter):
    adapter.resume(FIX / "gemma26_turn150.state")                     # Oak's lab at (10,12)
    line, target, r = _explore(adapter, [Explore(), Press(Button.UP)])
    assert line.startswith("Nothing left here. In Pallet Town (through the exit mat at (6,12), 4 steps from here")
    assert target.kind == "elsewhere"
    assert r.feedback.startswith('Explored toward "Nothing left here. In Pallet Town (through the exit mat at (6,12), '
                                 '4 steps from here (west of you), then press DOWN; walk_to goes through): the north '
                                 'side has not been seen": '
                                 'walked 4 steps to the exit at (6,12) and went through it into Pallet Town.')
    assert r.stop_event == "map_changed" and r.executed == (Explore(),)      # the UP after it did not run
    assert r.explore["entered"] == "Pallet Town" and _where(adapter) == ("Pallet Town", (16, 14))


@pytest.mark.rom
def test_rom_a_scripted_stop_on_the_way_is_told(adapter):
    adapter.resume(FIX / "pallet_turn150.state")
    _explore(adapter)               # the north side, seen in one walk (two before WP7.36: the trees of (20,5) first)
    line, target, r = _explore(adapter)
    assert line.startswith("A way out of here you have not used: the north edge")
    assert r.explore["outcome"] == "stopped" and r.explore["event"] == "mode_changed" and r.explore["used"]
    assert "then a dialog opened" in r.feedback and any("OAK: Hey! Wait!" in t for t in r.seen_text)


@pytest.mark.rom
def test_rom_no_target_presses_nothing(adapter):
    adapter.resume(FIX / "lab_rival_done.state")                      # in the lab, right after the rival battle
    line, target, r = _explore(adapter, [Explore(), Press(Button.UP)])
    assert line is None and target is None
    assert r.feedback == ("Explore found nothing left to explore that can be walked to from here, so nothing was "
                          "pressed. The action you sent after it was not run either.")   # WP7.48
    assert r.stop_event == "walk_failed" and r.executed == (Explore(),) and r.frames == 0
    assert r.explore["outcome"] == "no_target" and not r.explore["used"]
    # the next reading (after an act) names ground in the lab, and an explore walks there
    line, target, r = _explore(adapter)
    assert target.kind == "ground" and line == "Ground you have not walked: (3,7), 5 steps from here (west of you)."
    assert r.feedback.endswith(": walked 5 steps to (3,7).") and _where(adapter)[1] == (3, 7)


@pytest.mark.rom
def test_rom_not_offered_or_twice_in_one_act_presses_nothing(adapter):
    adapter.resume(FIX / "gemma26_turn100.state")
    adapter.observe()
    for offered in (False, None):
        r = adapter.act([Press(Button.LEFT), Explore(), Press(Button.UP)], auto_advance_text=True, explore=offered)
        assert r.executed == (Button.LEFT, Explore()) and r.stop_event == "explore_unavailable"
        assert r.feedback.endswith("explore pressed nothing: it is not offered on this turn. The action you sent "
                                   "after it was not run either.")   # WP7.48
        assert r.explore["outcome"] == "unavailable" and not r.explore["used"]
    at = _where(adapter)[1]
    r = adapter.act([Explore()], auto_advance_text=True, explore=False)       # also as the last item
    assert r.stop_event == "explore_unavailable" and _where(adapter)[1] == at
    adapter.observe()
    r = adapter.act([Explore(), Explore()], auto_advance_text=True, explore=True)
    assert r.stop_event == "explore_unavailable" and r.explore["used"]
    assert r.feedback.endswith("then explore pressed nothing: it walks only once, and it already did in this action.")
    assert [w["ended"] for w in r.details["walks"]] == ["arrived", "unavailable"]


@pytest.mark.rom
def test_rom_not_free(adapter):
    adapter.resume(FIX / "route1_turn150.state")
    line, target, r = _explore(adapter)                               # a wild battle starts on the way
    assert "then a battle started" in r.feedback and r.explore["used"]
    line, target, r = _explore(adapter)
    assert line is None and r.feedback == "Could not explore because a battle is on."
    assert r.stop_event == "walk_failed" and not r.explore["used"]


def _turn(actions):
    return json.dumps({"reasoning": "scripted", "actions": actions})


@pytest.mark.rom
def test_rom_a_trial_with_explores_replays(tmp_path, rom_path, capsys):
    from harness.__main__ import main

    cfg = tmp_path / "cfg.toml"
    cfg.write_text(
        f'[model]\nname = "explorer"\n'
        f'[run]\nrom_path = "{rom_path}"\nruns_dir = "{tmp_path / "runs"}"\nscenario = "s5"\ntrials = 1\n'
        'base_seed = 3\nmax_idle_frames = 0\ncheckpoint_interval = 50\n'
        '[help]\npreset = "full"\npathfinder = true\nexplore_action = true\n'
    )
    b = _turn([{"button": "B"}])
    script = [_turn([{"explore": True}]), b, b, _turn([{"explore": True}, {"button": "B"}]), _turn([{"explore": True}])]
    model = ScriptedModel(script)
    assert main(["run", str(cfg), "--budget", "6"], model_factory=lambda c: model) == 0, capsys.readouterr().err
    run_dir = max((p for p in (tmp_path / "runs").iterdir() if p.is_dir()), key=lambda p: p.name)
    recs = read_trial(run_dir / "trial_1").records
    ex = [r.extra["explore"] for r in recs]
    assert ex[0]["sent"] and not ex[0]["offered"] and recs[0].stop_event == "explore_unavailable"
    offered = [r.turn for r in recs if r.extra["explore"]["offered"]]
    used = [r.turn for r in recs if r.extra["explore"]["used"]]
    assert offered and used and used[0] in offered, [(r.turn, r.extra["stuck"]["events"], r.extra["explore"]) for r in recs]
    assert all(OFFER in r.prompt for r in recs if r.extra["explore"]["offered"])
    assert all(OFFER not in r.prompt for r in recs if not r.extra["explore"]["offered"])
    capsys.readouterr()
    assert main(["replay", str(run_dir / "trial_1")]) == 0
    assert "Trial reproduces: 6 turns replayed" in capsys.readouterr().out
    summary = json.loads((run_dir / "summary.json").read_text())
    agg = json.dumps(summary)
    assert '"explore"' in agg and '"windows"' in agg
