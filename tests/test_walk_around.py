"""WP7.10: walking around what blocks a run of direction presses (``walk_around``), and saying why
no way was found.

Without the ROM: the config, ``WalkAround.cap``, where a straight run ends, the detour planner's
ledge rule, the reasons for no way on maps drawn as text, the feedback words, the prompt lines and
that the loop passes the switch only when it is on.

With the ROM (``rom``): through ``Gen3Adapter.act`` on a real run's checkpoint (the Viridian City
fence row), the s2, s5 and Route 1 states: a blocked run walked around, the rest of the answer run
after it, runs into a door, a sign and a person exactly as without the switch, a ledge never jumped
by a detour, a battle stopping one, the cap; the reasons for no way; and a trial with detours that
``python -m harness replay`` reproduces.
"""
from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path

import pytest

from harness.core.config import PRESETS, Config, ConfigError, HelpConfig, WalkConfig, parse_config
from harness.core.interfaces import ActResult, Button, Press, WalkAround, WalkTo
from harness.core.loop import run_trial, walk_around_for
from harness.core.prompt import rules_text
from harness.core.runlog import RunLog, read_trial
from harness.gen3 import pathfind
from harness.gen3.actions import DetourRun, WalkRun, _detour_phrase, _refusal_sentence, _walk_phrase, _why_words
from tests.test_loop import CorridorGame, ScriptedModel, reply
from tests.test_wp739 import wp748_old_words
from tests.test_pathfind import TextTerrain
from tests.test_prompt import ADAPTER_TEXT, build, check_snapshot, make_config

ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"
PLACES = ROOT / "tests" / "fixtures" / "places"


# --- Config and the loop ------------------------------------------------------------------

def test_walk_around_is_opt_in_needs_the_pathfinder_and_has_its_numbers():
    assert all(not values["walk_around"] for values in PRESETS.values())
    assert HelpConfig(preset="baseline", pathfinder=True, walk_around=True).walk_around
    with pytest.raises(ConfigError, match="walk_around needs help.pathfinder"):
        HelpConfig(preset="full", walk_around=True)
    assert (WalkConfig().around_steps_per_press, WalkConfig().around_extra_steps) == (2.0, 4)
    with pytest.raises(ConfigError):
        WalkConfig(around_extra_steps=-1)
    config = parse_config({"help": {"pathfinder": True, "walk_around": True},
                           "walk": {"around_steps_per_press": 1.5, "around_extra_steps": 2}})
    assert walk_around_for(config) == WalkAround(1.5, 2) and WalkAround(1.5, 2).cap(5) == 9
    assert walk_around_for(Config()) is None
    assert WalkAround().cap(4) == 12


class RecordingCorridor(CorridorGame):
    def __init__(self):
        super().__init__()
        self.kwargs = []

    def act(self, presses, *, auto_advance_text=False, **kwargs):
        self.kwargs.append(kwargs)
        return super().act(presses, auto_advance_text=auto_advance_text)


def _run(tmp_path, help_):
    config = parse_config({"run": {"runs_dir": str(tmp_path / "runs")}, "help": help_}, base_dir=tmp_path)
    game, model = RecordingCorridor(), ScriptedModel([reply([{"button": "RIGHT"}])])
    trial = RunLog(config).trial(1, seed=1, idle_frames=0)
    from harness.core.interfaces import Scenario
    run_trial(config, game, model, trial, Scenario("c", "c", tmp_path / "x", None, 2), seed=1, idle_frames=0,
              sleep=lambda s: None)
    return game, model


def test_the_loop_passes_the_switch_only_when_it_is_on(tmp_path):
    game, model = _run(tmp_path / "off", {"preset": "baseline", "pathfinder": True})
    assert game.kwargs == [{}, {}]                                   # called exactly as before
    off_rules = model.calls[0]["messages"][0]["content"]
    game, model = _run(tmp_path / "on", {"preset": "baseline", "pathfinder": True, "walk_around": True})
    assert game.kwargs == [{"walk_around": WalkAround(2.0, 4)}] * 2
    on_rules = model.calls[0]["messages"][0]["content"]
    assert "you are walked around what is in the way" in on_rules and "walked around what is in the way" not in off_rules


def test_rules_text(tmp_path):
    on = rules_text(False, ADAPTER_TEXT, pathfinder=True, walk_around=True)
    off = rules_text(False, ADAPTER_TEXT, pathfinder=True)
    assert "around things the screen does not show" in off
    assert on.replace(on[on.index("\n- When the direction presses"):on.index("Then the rest of your answer runs.") + 34], "") == off
    assert rules_text(False, ADAPTER_TEXT, walk_around=True) == rules_text(False, ADAPTER_TEXT)  # needs the pathfinder
    check_snapshot("walk_around", build(make_config("full", pathfinder=True, walk_around=True), tmp_path).text)


# --- The planner --------------------------------------------------------------------------

def test_where_a_straight_run_ends():
    t = TextTerrain(["#....",
                     "#.@..",
                     "#vvvv",
                     "#....",
                     "#...."])
    run = pathfind.straight_run(t, (2, 1), 3, ["right", "down", "down"])
    assert run.end == (3, 4) and run.jumps == frozenset({(3, 1)})        # the ledge takes one press, two tiles
    assert pathfind.straight_run(t, (2, 1), 3, ["up", "up"]) is None     # off the map
    assert pathfind.straight_run(t, (2, 1), 3, ["left", "left"]).end == (0, 1)   # walls do not matter


def test_a_detour_jumps_only_the_ledges_the_run_would_have_jumped():
    t = TextTerrain(["#.....",
                     "#.@#..",
                     "#vvvvv",
                     "#.....",
                     "#....."])
    assert pathfind.plan(t, (2, 1), 3, (2, 4)) is not None
    assert pathfind.plan_around(t, (2, 1), 3, (2, 4)) is None            # every way down is a ledge
    route = pathfind.plan_around(t, (2, 1), 3, (2, 4), frozenset({(2, 1)}))
    assert route is not None and route.steps[0].kind == "jump"
    t = TextTerrain(["#.@.#",
                     "#v#.#",
                     "#...#"])
    route = pathfind.plan_around(t, (2, 0), 3, (1, 2))                   # the long way round, no jump
    assert route is not None and all(s.kind == "move" for s in route.steps) and len(route.steps) == 5


def test_why_no_way():
    t = TextTerrain(["#####",
                     "#@#.#",
                     "#.#.#",
                     "#####"])
    assert pathfind.why_no_way(t, (1, 1), 3, (3, 2)) == pathfind.NoWay("closed_off")
    assert pathfind.why_no_way(t, (1, 1), 3, (4, 1)) == pathfind.NoWay("not_standable", (1, 1))
    assert pathfind.why_no_way(t, (1, 1), 3, (4, 3)) == pathfind.NoWay("not_standable")
    t = TextTerrain(["#@P.#"])
    assert pathfind.plan(t, (1, 0), 3, (3, 0)) is None
    assert pathfind.why_no_way(t, (1, 0), 3, (3, 0)) == pathfind.NoWay("people", (2, 0))


def test_words_for_no_way_and_for_a_detour():
    w = WalkRun(0, 0, (8, 26), ended="no_way", why=pathfind.NoWay("closed_off"))
    assert _walk_phrase(w) == ("no way to (8,26) was found from here: that tile can be stood on, but nothing on this "
                               "map connects it to where you are")
    w.why = pathfind.NoWay("not_standable", (25, 15))
    assert _walk_phrase(w).endswith(": that tile cannot be stood on, and no tile next to it can be reached from here; "
                                    "the nearest tile that can be reached is (25,15)")
    assert _why_words(pathfind.NoWay("people"), None) == ": someone or something standing on the way blocks it"
    assert _why_words(pathfind.NoWay("people", (2, 0)), None) == ": what stands at (2,0) is in the way"
    assert _why_words(pathfind.NoWay("closed_off"), None) == ": nothing on this map connects it to where you are"
    d = DetourRun(0, 0, (28, 19), ended="arrived", steps=16, planned=16)
    assert _detour_phrase(d) == "you were walked around it to (28,19) in 16 steps"
    # the one walked to moved away and back: no "moved there from (33,26)" (E1 asked seed 1, turn 431)
    w = WalkRun(0, 0, (33, 26), ended="arrived", steps=9, planned=9, kind="beside", stand=(32, 26), end=(32, 26),
                facing="right", moved=(33, 26))
    assert _walk_phrase(w) == "walked 9 steps to (32,26), next to (33,26), facing right"
    # someone stepped onto the tile on the way: E1 base seed 2, turn 388, told "to (7,6)" beside it
    d = DetourRun(0, 0, (7, 6), ended="arrived", steps=3, planned=3, kind="beside", stand=(7, 5), end=(7, 5))
    assert _detour_phrase(d) == ("you were walked around it to (7,5) in 3 steps, next to (7,6), where someone or "
                                 "something now stands")
    d = DetourRun(0, 0, (28, 19), ended="blocked", steps=3, planned=16, end=(25, 16))
    assert _detour_phrase(d) == ("you were walked around it toward (28,19): 3 of 16 steps, then the way on from "
                                 "(25,16), where you stopped, was blocked")   # WP7.39: was "then blocked at (25,16)"


def test_words_for_a_refused_way_around():
    """WP7.11: the refusals that are news get one sentence; pressing into something at the end of the
    run, not being free, another map or already standing there get none."""
    def says(refusal, target=(21, 39), **kw):
        return _refusal_sentence(DetourRun(0, 0, target, ended="refused", refusal=refusal, **kw))
    # WP7.39: "had nothing been in the way", and what stands there named when it is read
    assert says("end_not_standable", end_class="#") == ("You were not walked around it: (21,39), where these presses "
                                                        "would have ended had nothing been in the way, cannot be "
                                                        "stood on.")
    assert says("end_not_standable", end_class="P") == ("You were not walked around it: someone or something stands "
                                                        "on (21,39), where these presses would have ended had nothing "
                                                        "been in the way.")
    assert says("end_not_standable", end_class="P", end_object=("item ball", "thing")) == (
        "You were not walked around it: an item ball is on (21,39), where these presses would have ended had nothing "
        "been in the way.")
    assert says("end_not_standable", end_class="D") == ("You were not walked around it: (21,39), where these presses "
                                                        "would have ended had nothing been in the way, is a door, and "
                                                        "a way around never goes through one.")
    assert says("leaves_map", None) == ("You were not walked around it: had nothing been in the way, these presses "
                                        "would have ended past the edge of this place, and a way around stays in it.")
    assert says("no_way") == ("You were not walked around it: no way to (21,39), where these presses would have ended "
                              "had nothing been in the way, was found from here.")
    assert says("cap", way=16, cap=12) == ("You were not walked around it: the way around to (21,39) is 16 steps, too "
                                           "long for these presses (at most 12); "
                                           '{"walk_to": [21, 39]} walks it.')
    for quiet in ("last_press", "not_free", "other_map", "already_there", None):
        assert says(quiet) is None


# --- On the real game ---------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


def at(adapter, state: Path, tmp_path=None):
    """Load a scenario state, or the real run's checkpoint (with its memory, party healed)."""
    adapter.explorer.reset()
    adapter.executor.settled, adapter.executor.last_settle = False, None
    if state.name == "viridian_run.state":
        shutil.copy(state, tmp_path / "run.state")
        shutil.copy(PLACES / "viridian_run.state.adapter.json", tmp_path / "run.state.adapter.json")
        adapter.load_checkpoint(tmp_path / "run.state")
        adapter.observe()
        adapter.operator_command("heal")
    else:
        adapter.bridge.load_state(state)
        adapter.observe()


def where(adapter):
    facts, _ = adapter.executor.facts()
    return (facts.snapshot.x, facts.snapshot.y), facts.mode


def run_away(adapter):
    for _ in range(10):
        if where(adapter)[1] != "battle":
            return
        adapter.act([Press(Button.RIGHT), Press(Button.DOWN), Press(Button.A)], auto_advance_text=True)


def walk(adapter, x, y):
    for _ in range(10):
        adapter.act([WalkTo(x, y)], auto_advance_text=True)
        run_away(adapter)
        if where(adapter)[0] == (x, y):
            return
    raise AssertionError(f"could not get to ({x},{y})")


def both(adapter, actions):
    """The same actions from the same moment with the switch off, then on: (off, on) results."""
    snap = adapter.bridge.state_bytes()
    settled = (adapter.executor.settled, adapter.executor.last_settle)
    off = adapter.act(actions, auto_advance_text=True)
    off_at = where(adapter)
    adapter.bridge.load_state_bytes(snap)
    adapter.executor.settled, adapter.executor.last_settle = settled
    on = adapter.act(actions, auto_advance_text=True, walk_around=WalkAround())
    return off, off_at, on, where(adapter)


def same(a: ActResult, b: ActResult) -> bool:
    return (a.executed, a.stop_event, a.feedback, a.frames, a.seen_text, a.blocked_note) == \
           (b.executed, b.stop_event, b.feedback, b.frames, b.seen_text, b.blocked_note)


def refused(off: ActResult, on: ActResult, sentence: str) -> bool:
    """``on`` is ``off`` with one sentence saying why the run was not walked around (WP7.11): the
    game did exactly the same. WP7.48's sentence on the actions not run stays last."""
    base = wp748_old_words(off.feedback)
    rest = off.feedback[len(base):]
    return on.feedback == f"{base} {sentence}{rest}" and same(off, dataclasses.replace(on, feedback=off.feedback))


@pytest.mark.rom
def test_rom_around_the_fence_row_in_viridian_city(adapter, tmp_path):
    at(adapter, PLACES / "viridian_run.state", tmp_path)              # (25,15), the fence row below
    off, off_at, on, on_at = both(adapter, [Press(Button.RIGHT, 3), Press(Button.DOWN, 4)])
    assert off.feedback == "Moved 3 steps right, then turned down but could not move from (28,15) into (28,16)."
    assert off.stop_event == "blocked" and off_at == ((28, 15), "overworld")
    assert on.feedback == ("Moved 3 steps right, then turned down but could not move from (28,15) into (28,16), then you "
                           "were walked around it to (28,19) in 16 steps.")
    assert on.blocked_note == "The tile at (28,16) is blocked (# on the map): it cannot be walked on."
    assert on.stop_event is None and on_at == ((28, 19), "overworld") and on.requested == 7
    assert on.executed == (Button.RIGHT,) * 3 + (Button.DOWN, WalkTo(28, 19))
    (d,) = on.details["detours"]
    assert (d["ended"], d["blocked_at"], d["way"], d["cap"], d["paths"], d["jumps"]) == \
           ("arrived", [28, 15], 16, 18, ["LLLLLLDDDDRRRRRR"], [])
    # the rest of the answer runs after the way around
    at(adapter, PLACES / "viridian_run.state", tmp_path)
    off, _, on, on_at = both(adapter, [Press(Button.DOWN, 4), Press(Button.A)])
    assert off.feedback == "Could not move down from (25,15) into (25,16), then nothing changed."
    assert on.feedback == ("Could not move down from (25,15) into (25,16), then you were walked around it to (25,19) in 10 "
                           "steps, then nothing changed.")         # the A after the run ran too
    assert on.executed == (Button.DOWN, WalkTo(25, 19), Button.A) and on_at == ((25, 19), "overworld")


@pytest.mark.rom
def test_rom_the_cap_holds(adapter, tmp_path):
    at(adapter, PLACES / "viridian_run.state", tmp_path)
    adapter.act([Press(Button.RIGHT, 3)])                                 # (28,15)
    off, off_at, on, on_at = both(adapter, [Press(Button.DOWN, 4)])        # 16 steps round; a 4-press run may take 12
    assert off.feedback == "Turned down but could not move from (28,15) into (28,16)."
    assert refused(off, on, "You were not walked around it: the way around to (28,19) is 16 steps, too long for "
                            'these presses (at most 12); {"walk_to": [28, 19]} walks it.')
    assert off_at == on_at == ((28, 15), "overworld")
    (d,) = on.details["detours"]
    assert (d["refusal"], d["way"], d["cap"]) == ("cap", 16, 12) and "detours" not in off.details


@pytest.mark.rom
def test_rom_runs_into_a_door_a_sign_and_a_person_are_as_without_the_switch(adapter, tmp_path):
    at(adapter, STATES / "s5_viridian_pokedex.state")                     # (26,28), the Center's door at (26,26)
    off, off_at, on, on_at = both(adapter, [Press(Button.UP, 3), Press(Button.A)])
    assert same(off, on) and off.stop_event == "map_changed" and off_at == on_at
    at(adapter, PLACES / "viridian_run.state", tmp_path)
    walk(adapter, 20, 14)                                                 # the sign at (20,16)
    off, off_at, on, on_at = both(adapter, [Press(Button.DOWN, 2), Press(Button.LEFT, 2)])
    assert same(off, on) and off_at == on_at and "read the sign at (20,16) by walking into it" in off.feedback
    at(adapter, STATES / "s2_pallet_outdoors.state")
    walk(adapter, 11, 17)                                                 # the man at (13,17)
    off, off_at, on, on_at = both(adapter, [Press(Button.RIGHT, 2), Press(Button.A)])
    assert same(off, on) and off_at == on_at and "a dialog opened" in off.feedback
    walk(adapter, 11, 17)
    off, off_at, on, on_at = both(adapter, [Press(Button.RIGHT, 2)])
    assert same(off, on) and off_at == on_at == ((12, 17), "overworld")
    assert on.details["detours"][0]["refusal"] == "last_press"


@pytest.mark.rom
def test_rom_a_refused_way_around_is_told(adapter, tmp_path):
    """T2040 to 2044 in Viridian Forest (``forest_run.state``, turn 2150 of the same run): RIGHT x7
    from (14,39) stops at (17,39) and would have ended at (21,39), a blocked tile. With the switch
    on the feedback says the run was not walked around and why; with it off nothing changes. The
    run up the west side of Viridian City that would leave the map, too."""
    at(adapter, PLACES / "forest_run.state")
    for _ in range(6):
        walk(adapter, 14, 39)
        off, off_at, on, on_at = both(adapter, [Press(Button.RIGHT, 7)])
        if off_at[1] != "battle":
            break
        run_away(adapter)
    assert off.feedback == "Moved 3 of 7 steps right, then could not move from (17,39) into (18,39)."
    assert refused(off, on, "You were not walked around it: (21,39), where these presses would have ended had nothing "
                            "been in the way, cannot be stood on.")
    assert off_at == on_at == ((17, 39), "overworld") and "detours" not in off.details
    (d,) = on.details["detours"]
    assert (d["refusal"], d["target"], d["end_class"]) == ("end_not_standable", [21, 39], "#")
    at(adapter, PLACES / "viridian_run.state", tmp_path)
    walk(adapter, 2, 16)
    off, off_at, on, on_at = both(adapter, [Press(Button.UP), Press(Button.LEFT, 3)])
    assert off.feedback == ("Turned up but could not move from (2,16) into (2,15). UP was blocked, so the action "
                            "you sent after it was not run.")   # WP7.48
    # the west edge there leads to Route 22: the walk to it is given (the app's first game, item 6)
    assert refused(off, on, "You were not walked around it: had nothing been in the way, these presses would have "
                            'ended past the edge of this place, and a way around stays in it; {"walk_to": [0, 16]} '
                            "walks to the edge, then press LEFT to cross it.")


@pytest.mark.rom
def test_rom_a_detour_never_jumps_a_ledge_the_run_did_not(adapter):
    at(adapter, STATES / "fx_route1_overworld.state")
    walk(adapter, 7, 9)
    off, _, on, on_at = both(adapter, [Press(Button.RIGHT, 3)])             # (10,9) only over a ledge from here
    assert on.details["detours"][0]["refusal"] == "no_way" and on_at == ((7, 9), "overworld")
    assert refused(off, on, "You were not walked around it: the only way to (10,9), where these presses would have "
                            "ended had nothing been in the way, jumps a ledge these presses would not have jumped.")
    # (7,14) RIGHT x5, DOWN x3: blocked on the way; over a ledge the way round would be 8 steps, the
    # detour takes the 11 without one (tall grass: a battle may cut it, then it is sent again)
    at(adapter, STATES / "fx_route1_overworld.state")
    for _ in range(6):
        walk(adapter, 7, 14)
        on = adapter.act([Press(Button.RIGHT, 5), Press(Button.DOWN, 3)], walk_around=WalkAround())
        (d,) = on.details["detours"]
        assert d["jumps"] == [] and d["way"] == 11
        if d["ended"] == "arrived":
            break
        run_away(adapter)
    assert d["ended"] == "arrived" and where(adapter)[0] == (12, 17) and d["steps"] == 11
    assert on.feedback.endswith("then you were walked around it to (12,17) in 11 steps.")
    terrain = pathfind.read_terrain(adapter.bridge, adapter.profile)
    blocked_at = tuple(d["blocked_at"])
    assert len(pathfind.plan(terrain, blocked_at, 3, (12, 17)).steps) == 8       # with the ledge


@pytest.mark.rom
def test_rom_a_battle_stops_a_detour(adapter):
    at(adapter, STATES / "fx_route1_overworld.state")
    adapter.act([Press(Button.UP)])                                       # (12,38)
    r = adapter.act([Press(Button.LEFT, 4), Press(Button.UP, 3), Press(Button.A)], walk_around=WalkAround())
    assert r.feedback == ("Turned left but could not move from (12,38) into (11,38), then you were walked around it toward "
                          "(8,35): 3 of 7 steps, then a battle started (wild Pidgey Lv 2). A battle started after "
                          "the walk around the block, so the action you sent after it was not run.")   # WP7.48
    assert r.stop_event == "mode_changed" and r.executed == (Button.LEFT, WalkTo(8, 35)) and where(adapter)[1] == "battle"


@pytest.mark.rom
def test_rom_why_no_way_was_found(adapter, tmp_path):
    at(adapter, PLACES / "viridian_run.state", tmp_path)
    r = adapter.act([WalkTo(25, 17)])                                     # a wall beside the School's door
    assert r.feedback == ("No way to (25,17) was found from here: that tile cannot be stood on, and no tile next to it "
                          "can be reached from here; the nearest tile that can be reached is (25,15).")
    assert r.details["walks"][0]["why"] == "not_standable"
    at(adapter, STATES / "fx_route1_overworld.state")
    r = adapter.act([WalkTo(5, 37)])
    assert r.feedback.startswith("No way to (5,37) was found from here: ")


def _turn(actions):
    return json.dumps({"reasoning": "scripted", "actions": actions})


@pytest.mark.rom
def test_rom_a_trial_with_detours_replays(tmp_path, rom_path, capsys):
    from harness.__main__ import main

    cfg = tmp_path / "cfg.toml"
    cfg.write_text(
        f'[model]\nname = "around"\n'
        f'[run]\nrom_path = "{rom_path}"\nruns_dir = "{tmp_path / "runs"}"\nscenario = "s5"\ntrials = 1\n'
        'base_seed = 3\nmax_idle_frames = 0\ncheckpoint_interval = 50\n'
        '[help]\npreset = "full"\npathfinder = true\nwalk_around = true\n'
    )
    script = [
        _turn([{"walk_to": [25, 15]}]),
        _turn([{"button": "RIGHT", "count": 3}, {"button": "DOWN", "count": 4}]),
        _turn([{"button": "UP", "count": 4}, {"button": "LEFT", "count": 3}]),
        _turn([{"button": "DOWN", "count": 4}, {"button": "A"}]),
    ]
    model = ScriptedModel(script)
    assert main(["run", str(cfg), "--budget", "4"], model_factory=lambda c: model) == 0, capsys.readouterr().err
    run_dir = max((p for p in (tmp_path / "runs").iterdir() if p.is_dir()), key=lambda p: p.name)
    recs = read_trial(run_dir / "trial_1").records
    detoured = [r for r in recs if any(d["ended"] == "arrived" for d in r.extra["act_details"].get("detours", []))]
    assert detoured and any(isinstance(b, WalkTo) for b in detoured[0].executed)
    assert "walked around what is in the way" in recs[0].prompt
    capsys.readouterr()
    assert main(["replay", str(run_dir / "trial_1")]) == 0
    assert "Trial reproduces: 4 turns replayed" in capsys.readouterr().out
