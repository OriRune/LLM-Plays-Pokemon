"""Looking around (WP8.36): info cards with no press, and a sandbox the game is put back from exactly.

On the fake game: the operator kinds, what is logged, the not-assisted and assisted outcomes, and that a trial
with a look-around plays exactly as one without. On the real game (``rom``): the bag, the party and a summary page
opened in the sandbox from a battle, the field and a menu, put back with RAM, video memory, the picture and the
adapter's sidecar unchanged, and the game then playing on exactly as a copy that never looked; a scripted trial
with a look-around in the middle is the same as one without and its replay verifies. Over HTTP: the new controls.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, Scenario
from harness.core.operator import KINDS, read_commands, write_command
from harness.core.runlog import ASSISTING_KINDS, INTERVENTION_KINDS, read_trial
from tests.test_loop import RIGHT, CorridorGame, reply
from tests.test_operator import play
from tests.test_web import ui_on  # noqa: F401 - the fixture


class LookGame(CorridorGame):
    """The corridor with a snapshot it can be put back from (``broken``: the put-back fails) and one card."""

    def __init__(self, *args, broken=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.broken = broken
        self.snapshots = 0

    def snapshot(self):
        self.snapshots += 1
        return {"x": self.x, "reached": list(self.reached)}

    def restore(self, snap):
        if not self.broken:
            self.x, self.reached = snap["x"], list(snap["reached"])
        same = self.x == snap["x"]
        return {"restored": same, "checks": {"x": {"before": str(snap["x"]), "after": str(self.x), "same": same}}, "tries": 1}

    def inspect_cards(self):
        return [{"key": "pos", "title": "Position", "groups": [{"title": None, "lines": [f"x={self.x}"]}]}]


def _comparable(record) -> dict:
    data = json.loads(json.dumps(record.to_json()))  # a copy: to_json shares the record's dicts
    data.pop("time")
    data.pop("latency_s")
    for attempt in data["attempts"]:
        attempt["latency_s"] = None
    data["extra"].pop("operator", None)  # what the operator did is logged there, and only there
    return json.loads(json.dumps(data))


LOOK = [("inspect_start", ""), ("inspect_press", "RIGHT RIGHT"), ("cards", ""), ("inspect_press", "RIGHT"),
        ("inspect_end", ""), ("resume", "")]


def test_the_kinds_and_what_counts_as_help():
    assert {"cards", "inspect_start", "inspect_press", "inspect_end"} <= set(KINDS)
    assert {"inspect", "inspect_unrestored"} <= set(INTERVENTION_KINDS)
    assert "inspect_unrestored" in ASSISTING_KINDS and "inspect" not in ASSISTING_KINDS


def test_a_look_around_put_back_is_not_help_and_the_trial_plays_as_without(tmp_path):
    events: list = []
    result_a, game_a, _, trial_a, _ = play(tmp_path / "a", [RIGHT], [[("resume", "")]], game=LookGame(20))
    result_b, game_b, _, trial_b, _ = play(tmp_path / "b", [RIGHT], [LOOK], game=LookGame(20), events=events)
    a, b = read_trial(trial_a.turns_path.parent), read_trial(trial_b.turns_path.parent)
    assert [_comparable(r) for r in a.records] == [_comparable(r) for r in b.records]
    assert game_a.x == game_b.x == 4 and game_b.snapshots == 1
    assert b.trial["assisted"] is False and b.trial["intervention_count"] == 0
    look = [e for e in b.interventions if e["kind"].startswith("inspect")]
    assert [e["kind"] for e in look] == ["inspect"] and look[0]["turn"] == 1
    assert look[0]["detail"] == "3 presses: RIGHT RIGHT RIGHT; put back exactly"
    info = look[0]["info"]
    assert [p["button"] for p in info["presses"]] == ["RIGHT"] * 3 and info["why"] == "done" and info["check"]["restored"]
    assert [p["feedback"] for p in info["presses"]] == ["Now at x=1.", "Now at x=2.", "Now at x=3."]
    ops = b.records[0].extra["operator"]
    assert {"kind": "cards"} in ops and any(o["kind"] == "inspect" and o["restored"] for o in ops)
    names = [n for n, _ in events]
    assert names.index("inspect_start") < names.index("inspect_press") < names.index("inspect_end") < names.index("turn_start")
    cards = [d for n, d in events if n == "cards"]
    assert cards[0]["cards"][0]["groups"][0]["lines"] == ["x=0"] and not cards[0]["sandbox"]       # at the pause
    asked = [d for d in cards if d["sandbox"]]
    assert asked and asked[0]["cards"][0]["groups"][0]["lines"] == ["x=2"]                         # in the copy, after two presses
    assert cards[-1]["cards"][0]["groups"][0]["lines"] == ["x=0"] and not cards[-1]["sandbox"]   # the model's game again
    assert all("x=1" not in r.prompt and "x=3" not in r.prompt for r in b.records[:1])            # the model saw none of it


def test_a_look_around_not_put_back_counts_as_help(tmp_path):
    result, game, _, trial, _ = play(tmp_path, [RIGHT], [LOOK], game=LookGame(20, broken=True))
    data = read_trial(trial.turns_path.parent)
    assert data.trial["assisted"] is True and data.trial["intervention_count"] == 1
    assert [e["kind"] for e in data.interventions if e["kind"].startswith("inspect")] == ["inspect_unrestored"]
    first = data.records[0]
    assert first.intervention is not None and first.intervention.kind == "inspect_unrestored"
    assert "NOT put back exactly" in first.intervention.detail
    assert game.x == 3 + 4                                                       # the presses stayed in the game


def test_any_other_command_puts_the_game_back_first_and_bad_requests_are_refused(tmp_path):
    events: list = []
    batches = [[("inspect_press", "A"), ("inspect_end", ""), ("inspect_start", ""), ("inspect_start", ""),
                ("inspect_press", "RIGHT JUMP"), ("hint", "go right")]]          # the hint ends the look-around
    result, game, _, trial, _ = play(tmp_path, [RIGHT], batches, game=LookGame(20), events=events)
    refused = [d["refused"] for n, d in events if n == "operator" and d.get("refused")]
    assert refused[:2] == ["look around first (inspect_start)", "nobody is looking around"]
    assert "already looking around" in refused and any("not a button: JUMP" in r for r in refused)
    data = read_trial(trial.turns_path.parent)
    look = [e for e in data.interventions if e["kind"] == "inspect"]
    assert len(look) == 1 and look[0]["info"]["why"] == "put back before hint" and look[0]["detail"].startswith("1 press: RIGHT")
    assert game.x == 4 and data.records[0].facts == {"x": 0}                     # put back before the first turn


def test_an_adapter_that_cannot_put_the_game_back_is_not_looked_around_in(tmp_path):
    events: list = []
    result, game, _, trial, _ = play(tmp_path, [RIGHT], [[("inspect_start", ""), ("inspect_press", "RIGHT"), ("cards", "")]],
                                     events=events)
    refused = [d["refused"] for n, d in events if n == "operator" and d.get("refused")]
    assert any("cannot put the game back" in r for r in refused)
    assert game.x == 4                                                          # the press was refused too
    cards = [d for n, d in events if n == "cards"]
    assert cards and cards[-1]["cards"] == [] and "no info cards" in cards[-1]["error"]


def test_the_trial_ending_mid_look_puts_the_game_back(tmp_path):
    stop = {"now": False}
    batches = [[("inspect_start", ""), ("inspect_press", "RIGHT RIGHT")], []]
    events: list = []

    def observer_stop(name, data):
        events.append((name, data))
        if name == "inspect_press" and data["n"] == 2:
            stop["now"] = True

    from harness.core.loop import Operator, run_trial
    from tests.test_loop import setup
    from tests.test_operator import Script

    config, _, model, trial, scenario = setup(tmp_path, [RIGHT], budget=4, pass_milestone=None, length=20)
    game = LookGame(20)
    operator = Operator(trial)
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, operator=operator,
                       sleep=Script(operator.dir, game, batches), start_paused=True, observer=observer_stop,
                       should_stop=lambda: stop["now"])
    assert result.end_reason == "stopped" and game.x == 0
    data = read_trial(trial.turns_path.parent)
    look = [e for e in data.interventions if e["kind"] == "inspect"]
    assert len(look) == 1 and look[0]["info"]["why"] == "put back as the run stops"
    assert data.trial["assisted"] is False


# ----------------------------------------------------------------------- the real game


def _digests(bridge) -> dict[str, str]:
    from harness.gen3.adapter import INSPECT_CHECKS

    out = {}
    for name, regions in INSPECT_CHECKS:
        h = hashlib.sha1()
        for base, size in regions:
            h.update(bridge.read_range(base, size))
        out[name] = h.hexdigest()
    out["frame"] = hashlib.sha1(bridge.frame().tobytes()).hexdigest()
    return out


def _sidecar(adapter, path: Path) -> str:
    adapter.save_checkpoint(path)
    return path.with_name(path.name + ".adapter.json").read_text(encoding="utf-8")


def _started(rom_path, state: str):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter

    adapter = Gen3Adapter(MgbaBridge(rom_path))
    path = Path(__file__).resolve().parent.parent / "states" / "firered" / f"{state}.state"
    adapter.start(Scenario(state, state, path, None, 5), 0)
    adapter.observe()
    return adapter


SANDBOX_CASES = [
    # (state, presses in the sandbox, screens they must reach, presses afterwards in both games)
    ("fx_wild_battle_menu", "RIGHT A B LEFT DOWN A A A B B", {"battle_bag", "battle_party_menu", "summary"}, "A A"),
    ("s5_viridian_pokedex", "START UP UP A A A B B B DOWN A B B LEFT LEFT", {"party_menu", "summary", "bag"}, "UP RIGHT START"),
    ("fx_start_menu", "UP UP A B UP A A A B B", {"bag", "party_menu", "summary"}, "B DOWN DOWN"),
]


@pytest.mark.rom
@pytest.mark.parametrize("state,presses,screens,after", SANDBOX_CASES, ids=[c[0] for c in SANDBOX_CASES])
def test_the_bag_the_party_and_a_summary_opened_in_the_sandbox_are_put_back_exactly(tmp_path, rom_path, state, presses, screens, after):
    from harness.emu.bridge import _png_state_parts

    looked = _started(rom_path, state)
    plain = _started(rom_path, state)
    before = _digests(looked.bridge)
    sidecar_before = _sidecar(looked, tmp_path / "before.state")
    raw_before, _ = _png_state_parts(looked.bridge.state_bytes())
    cards_before = looked.inspect_cards()
    assert [c["key"] for c in cards_before] == ["party", "bag", "trainer", "place"]
    assert _digests(looked.bridge) == before                                     # the cards changed nothing

    snap = looked.snapshot()
    seen = set()
    for button in presses.split():
        looked.act([Press(Button(button))])
        seen.add(looked.observe().facts["mode_detail"])
    assert screens <= seen, seen
    assert _digests(looked.bridge) != before                                     # the sandbox really moved the game
    check = looked.restore(snap)
    assert check["restored"] is True and check["tries"] == 1, check
    assert set(check["checks"]) == {"ram", "video", "frame", "memory"}
    assert _digests(looked.bridge) == before
    assert _sidecar(looked, tmp_path / "after.state") == sidecar_before          # the adapter's memories, as saved
    raw_after, _ = _png_state_parts(looked.bridge.state_bytes())
    assert len(raw_after) == len(raw_before)
    assert sum(1 for x, y in zip(raw_before, raw_after) if x != y) < 64          # only the audio bookkeeping of a load
    assert looked.inspect_cards() == cards_before

    # and the game plays on exactly as a copy that never looked around
    assert _digests(plain.bridge) == before
    for button in after.split():
        ra, rb = looked.act([Press(Button(button))]), plain.act([Press(Button(button))])
        assert (ra.feedback, ra.frames, ra.stop_event, ra.seen_text) == (rb.feedback, rb.frames, rb.stop_event, rb.seen_text)
        oa, ob = looked.observe(), plain.observe()
        assert (oa.facts, oa.dialog_text, oa.explored_text) == (ob.facts, ob.dialog_text, ob.explored_text)
        assert _digests(looked.bridge) == _digests(plain.bridge)
    assert _sidecar(looked, tmp_path / "a.state") == _sidecar(plain, tmp_path / "b.state")


@pytest.mark.rom
def test_the_cards_on_the_real_game(rom_path):
    adapter = _started(rom_path, "s5_viridian_pokedex")
    cards = {c["key"]: c for c in adapter.inspect_cards()}
    mon = cards["party"]["groups"][0]
    assert mon["title"] == "CHARMANDER Lv 8"
    assert "HP 26/26" in mon["lines"] and "Status: none" in mon["lines"] and "Type: Fire" in mon["lines"]
    assert "Move: Ember, PP 25/25 (Fire, power 40, accuracy 100%)" in mon["lines"]
    assert any(line.startswith("Ability: ") for line in mon["lines"]) and any(line.startswith("Nature: ") for line in mon["lines"])
    items = {g["title"]: g["lines"] for g in cards["bag"]["groups"]}
    assert items["Items (1)"][0].startswith("Potion x1: ") and "20 points" in items["Items (1)"][0]
    assert items["Poké Balls (1)"][0].startswith("Poké Ball x5: ")
    trainer = cards["trainer"]["groups"][0]["lines"]
    assert "Money: ¥3,080" in trainer and "Badges: 0 of 8" in trainer and any(line.startswith("Pokédex: ") for line in trainer)
    place = cards["place"]["groups"]
    assert place[0]["lines"][0].startswith("Viridian City, at (")
    battle = {c["key"]: c for c in _started(rom_path, "fx_wild_battle_menu").inspect_cards()}
    assert battle["party"]["groups"][0]["title"] == "In battle now"
    assert any(line.startswith("Opponent: ") for line in battle["party"]["groups"][0]["lines"])


def _real_trial(tmp_path, rom_path, name, observer=None):
    from harness.core.config import parse_config
    from harness.core.loop import run_trial
    from harness.core.runlog import RunLog
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    from tests.test_loop import ScriptedModel

    config = parse_config({"run": {"runs_dir": str(tmp_path / name), "checkpoint_interval": 50},
                           "help": {"preset": "baseline", "auto_advance_text": False}}, base_dir=tmp_path)
    bridge = MgbaBridge(rom_path)
    adapter = Gen3Adapter(bridge)
    scenario = replace(adapter.scenarios()["s1_leave_home"], budget_turns=6)
    script = [reply([{"button": "UP", "count": 3}, {"button": "RIGHT", "count": 2}]),
              reply([{"button": "A"}, {"button": "START"}, {"button": "B"}]),
              reply([{"button": "DOWN", "count": 4}, {"button": "LEFT", "count": 5}]),
              "not json at all",
              reply([{"button": "UP", "count": 6}]),
              reply([{"button": "RIGHT", "count": 2}, {"button": "A", "count": 3}])]
    trial = RunLog(config).trial(1, seed=21, idle_frames=37)
    if observer is not None:
        observer = observer(trial.turns_path.parent / "operator")
    result = run_trial(config, adapter, ScriptedModel(script), trial, scenario, seed=21, idle_frames=37,
                       sleep=lambda s: None, observer=observer)
    return result, read_trial(trial.turns_path.parent), trial, bridge, scenario


@pytest.mark.rom
def test_a_real_trial_with_a_look_around_in_the_middle_is_the_same_and_replays(tmp_path, rom_path):
    from harness.core.runner import replay_trial
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter

    events: list = []

    def looking(op_dir):
        def observer(name, data):
            events.append((name, data))
            if name == "turn_end" and data.get("turn") == 2:   # a look-around at the boundary before turn 3
                for kind, text in [("inspect_start", ""), ("inspect_press", "A B LEFT LEFT START"), ("cards", ""),
                                   ("inspect_press", "B B B"), ("inspect_end", ""), ("resume", "")]:
                    write_command(op_dir, kind, text)
        return observer

    result_a, a, trial_a, bridge_a, scenario = _real_trial(tmp_path, rom_path, "plain")
    result_b, b, trial_b, bridge_b, _ = _real_trial(tmp_path, rom_path, "looked", looking)
    assert result_a.turns == result_b.turns == 6
    assert [_comparable(r) for r in a.records] == [_comparable(r) for r in b.records]
    for turn in range(1, 7):
        assert trial_a.frame_path(turn).read_bytes() == trial_b.frame_path(turn).read_bytes()
    assert _digests(bridge_a) == _digests(bridge_b)
    assert b.trial["assisted"] is False
    look = [e for e in b.interventions if e["kind"].startswith("inspect")]
    assert [(e["kind"], e["turn"]) for e in look] == [("inspect", 3)]
    info = look[0]["info"]
    assert [p["button"] for p in info["presses"]] == ["A", "B", "LEFT", "LEFT", "START", "B", "B", "B"]
    assert [p["feedback"] for p in info["presses"]][2:5] == ["Moved 1 step left.", "Moved 1 step left.",       # really moved
                                                             "Pressed START: the start menu opened, cursor on OPTION."]
    assert info["check"]["restored"] and all(c["same"] for c in info["check"]["checks"].values())
    assert any(p["mode"] == "other" or p["screen"] for p in info["presses"])   # the reader's text of the screens
    assert [o["kind"] for o in b.records[2].extra["operator"]] == ["cards", "inspect"]
    names = [n for n, _ in events]
    assert "inspect_end" in names and any(n == "cards" and d.get("sandbox") for n, d in events)
    assert all(d.get("inspect") for n, d in events if n == "text_box" and d.get("turn") == 3 and d.get("by") == "operator")

    replayed = replay_trial(trial_b.turns_path.parent, Gen3Adapter(MgbaBridge(rom_path)), scenario, idle_frames=37,
                            auto_advance_text=False)
    assert replayed.reproduced and replayed.turns_replayed == 6 and replayed.frames_checked == 6, replayed.describe()


# ----------------------------------------------------------------------- the server


def test_the_view_follows_a_look_around_and_the_cards():
    from harness.web.view import ViewState
    from tests.test_web import Clock

    view = ViewState(clock=Clock(), wall=lambda: 0.0)
    view.handle({"kind": "event", "name": "trial_start", "data": {"trial": 1, "operator_dir": "/x/operator"}})
    view.handle({"kind": "event", "name": "cards", "data": {"turn": 3, "cards": [{"key": "bag", "title": "Bag", "groups": []}],
                                                            "sandbox": False, "time": "t"}})
    assert view.view()["cards"]["cards"][0]["title"] == "Bag" and view.view()["cards"]["turn"] == 3
    view.look_asked()
    assert view.view()["control"]["looking"] and not view.view()["control"]["look_live"]
    view.handle({"kind": "event", "name": "inspect_start", "data": {"turn": 3}})
    view.handle({"kind": "event", "name": "text_box", "data": {"turn": 3, "text": "a box in the copy", "new": True, "inspect": True}})
    view.handle({"kind": "event", "name": "inspect_press", "data": {"turn": 3, "n": 1, "button": "START",
                                                                    "feedback": "Pressed START: the start menu opened.",
                                                                    "screen": "> BAG\n  EXIT"}})
    v = view.view()
    assert v["control"]["looking"] and v["control"]["look_live"]
    assert v["inspect"]["screen"] == "> BAG\n  EXIT" and v["inspect"]["count"] == 1
    assert view.live.dialogue == []                                              # a look-around's box is in no turn
    view.handle({"kind": "event", "name": "inspect_end", "data": {"turn": 3, "restored": True, "presses": ["START"],
                                                                  "why": "done", "check": {"restored": True, "checks": {
                                                                      "ram": {"same": True}, "frame": {"same": True}}}}})
    v = view.view()
    assert not v["control"]["looking"] and v["inspect"]["result"] == {
        "restored": True, "why": "done", "presses": ["START"], "turn": 3, "checks": {"ram": True, "frame": True}, "error": None}


def test_the_look_around_controls_write_the_operator_queue(tmp_path, ui_on):
    from tests.test_web import _bus_run, _wait

    bus, run_dir, trial = _bus_run(tmp_path, "run1")
    ui, http = ui_on(tmp_path / "runs")
    _wait(lambda: http.view()["control"]["can_send"])
    op = trial / "operator"
    assert http.post("/api/cards", {})[0] == 200
    assert http.post("/api/inspect", {"mode": "sideways"})[0] == 400
    assert http.post("/api/inspect", {"mode": "start"})[0] == 200               # the run was playing: Done resumes it
    assert http.view()["control"]["looking"] is True and http.view()["control"]["playing"] is False
    assert http.post("/api/control", {"mode": "play"})[0] == 400               # not while looking around
    assert http.post("/api/press", {"button": "start"})[0] == 200               # into the look-around's game
    assert http.post("/api/press", {"button": "X"})[0] == 400
    assert http.post("/api/inspect", {"mode": "end"})[0] == 200
    assert http.view()["control"]["looking"] is False
    assert http.post("/api/press", {"button": "A"})[0] == 400                   # neither looking nor playing
    assert http.post("/api/control", {"mode": "look"})[0] == 200                # the take-control sheet's way in
    assert http.post("/api/control", {"mode": "release"})[0] == 200             # Esc / Done
    got = [(c.kind, c.text) for c in read_commands(op)]
    assert got == [("cards", ""), ("inspect_start", ""), ("inspect_press", "START"), ("inspect_end", ""), ("resume", ""),
                   ("inspect_start", ""), ("inspect_end", ""), ("resume", "")]
    # a run that was paused stays paused after Done
    assert http.post("/api/pause", {})[0] == 200
    assert http.post("/api/inspect", {"mode": "start"})[0] == 200
    assert http.post("/api/resume", {})[0] == 200                                # Resume while looking: put back first
    got = [(c.kind, c.text) for c in read_commands(op)]
    assert got == [("pause", ""), ("inspect_start", ""), ("inspect_end", ""), ("resume", "")]
    bus.close()


def test_the_console_shows_the_look_arounds_of_a_trial(tmp_path):
    from harness.web.console import TrialIndex, build_tab

    events: list = []
    result, game, _, trial, _ = play(tmp_path, [RIGHT], [LOOK], game=LookGame(20), events=events)
    index = TrialIndex(trial.turns_path.parent)
    tab = build_tab(index, "operator", None)
    looks = [b for b in tab["blocks"] if b["kind"] == "table" and b["title"].startswith("Look-arounds")]
    assert looks and looks[0]["rows"][0][:4] == ["1", "RIGHT RIGHT RIGHT", "done", "yes"]   # table cells are text
    assert "x same" in looks[0]["rows"][0][4]
    ops = [b for b in tab["blocks"] if b["kind"] == "table" and b["title"].startswith("What the operator did")]
    assert any(r[1] == "inspect" and r[2] == "RIGHT RIGHT RIGHT" for r in ops[0]["rows"])
