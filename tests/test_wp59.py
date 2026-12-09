"""Checkpoints at moments worth a test, and the index of a trial's checkpoints (WP5.9).

Against a fake game whose ``save_moments`` names moments at fixed tiles of the corridor (no ROM): the
``now`` and ``before`` rules, the wait for a free turn end, ``.lastfree.state``, the gap and the cap, moments
put on an interval checkpoint, the core's stall moment, the index across a resumed chain and the
``checkpoints`` command, and that a trial plays the same with event saves on and off. The Gen 3 rules on
plain facts dicts (``savepoints.py``) and the backfill tool on a small log. One ROM test drives the lab's
rival battle through the real loop and loads the checkpoint saved before it.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.__main__ import main
from harness.core.eventsaves import (
    EventSaver, chain_index, event_name, format_index, link_checkpoint, read_index,
)
from harness.core.interfaces import SaveMoment
from harness.core.runlog import read_trial
from harness.core.runner import resume_run, run_scenario
from harness.core.saves import move_checkpoint, newest_checkpoint, read_checkpoint, resolve_source, trial_checkpoints
from harness.gen3.savepoints import SavePoints, boss_from_text, changes, is_free, summary
from tests.test_loop import RIGHT, ScriptedModel
from tests.test_resume import Factory, SaveGame, config_for
from tests.test_runner import STAY

NEW_MAP = SaveMoment("new_map", "first time in room 2", limited=True)
BOSS = SaveMoment("before_boss", "before the battle with LEADER X", "before")
BADGE = SaveMoment("badge", "got a badge")


class MomentGame(SaveGame):
    """The corridor with moments: stepping onto a tile of ``plan`` for the first time gives its moments, and
    the game on a tile of ``busy`` is not a free start (a battle or a text, say)."""

    plan: dict[int, list[SaveMoment]] = {2: [NEW_MAP], 4: [BOSS], 5: [BADGE]}
    busy: frozenset[int] = frozenset({4, 5})

    def __init__(self, length=9):
        super().__init__(length)
        self.found: list[SaveMoment] = []
        self.done: set[int] = set()
        self.asked = 0

    def act(self, presses, *, auto_advance_text=False):
        result = super().act(presses, auto_advance_text=auto_advance_text)
        if self.x in self.plan and self.x not in self.done:
            self.done.add(self.x)
            self.found += self.plan[self.x]
        return result

    def save_moments(self):
        self.asked += 1
        out, self.found = self.found, []
        return {"free": self.x not in self.busy, "moments": out}


def play(tmp_path, cls=MomentGame, script=(RIGHT,), budget=6, runs="runs", **run):
    factory = Factory(cls=cls, length=9)
    config = config_for(tmp_path, kb=False, runs_dir=str(tmp_path / runs), **{"checkpoint_interval": 50, **run})
    outcome = run_scenario(config, factory, ScriptedModel(list(script)), budget_turns=budget, check_model=False)
    return outcome.run_dir / "trial_1", factory


def state_x(path: Path) -> int:
    return json.loads(Path(path).read_text())["x"]


def by_file(trial: Path) -> dict[str | None, dict]:
    return {e["file"]: e for e in read_index(trial) if e["file"]}


# --------------------------------------------------------------------------- the rules in a trial


def test_now_before_and_waiting_moments_are_saved_and_indexed(tmp_path):
    trial, factory = play(tmp_path)
    cps = trial / "checkpoints"
    index = by_file(trial)
    # turn 2: the new map, the game then free: saved as the game after turn 2
    e = index["event_000002_new_map.state"]
    assert e["kind"] == "event" and e["labels"] == ["new_map"] and e["turn"] == 2
    assert e["moments"] == [{**NEW_MAP.to_json(), "turn": 2}] and e["place"] == "Corridor x=2"
    assert state_x(cps / "event_000002_new_map.state") == 2
    # turn 4: a boss battle begins (the game then busy): the save is of the last free turn end, turn 3
    e = index["event_000003_before_boss.state"]
    assert e["turn"] == 3 and e["moments"][0]["turn"] == 4 and e["game"]["location"] == "Corridor x=3"
    cp = read_checkpoint(cps / "event_000003_before_boss.state")
    assert cp.turn == 3 and cp.kind == "event" and cp.intact() and state_x(cp.state) == 3
    # turn 5: a badge while still busy waits for turn 6, the first free turn end
    e = index["event_000006_badge.state"]
    assert e["turn"] == 6 and e["moments"][0]["turn"] == 5 and state_x(cps / "event_000006_badge.state") == 6
    assert sorted(p.name for p in cps.glob("event_*.state")) == [
        "event_000002_new_map.state", "event_000003_before_boss.state", "event_000006_badge.state"]
    assert factory.games[0].asked == 6
    # the event checkpoints are ordinary checkpoints: listed, resumable, never newer than latest
    kinds = {c.state.name: c.kind for c in trial_checkpoints(trial)}
    assert kinds["event_000006_badge.state"] == "event"
    assert newest_checkpoint(trial).turn == 6
    assert (cps / ".lastfree.state").is_file()      # kept at turn 4 (latest then held turn 3, free)
    assert state_x(cps / ".lastfree.state") == 3


class LastFreeGame(MomentGame):
    plan = {5: [BOSS]}
    busy = frozenset({4, 5})


def test_a_battle_after_a_busy_turn_saves_the_last_free_game(tmp_path):
    trial, _ = play(tmp_path, cls=LastFreeGame)
    e = by_file(trial)["event_000003_before_boss.state"]
    assert e["moments"][0]["turn"] == 5 and e["turn"] == 3      # turn 4 ended busy: .lastfree.state (turn 3)
    assert state_x(trial / "checkpoints" / "event_000003_before_boss.state") == 3


class NeverFreeGame(MomentGame):
    plan = {2: [BADGE]}
    busy = frozenset(range(2, 10))


def test_a_moment_never_free_is_given_up_after_the_wait(tmp_path):
    trial, _ = play(tmp_path, cls=NeverFreeGame, event_checkpoint_wait=2)
    entries = read_index(trial)
    assert not list((trial / "checkpoints").glob("event_*"))
    (gone,) = [e for e in entries if e["file"] is None]
    assert gone["why"] == "not_free_in_time" and gone["turn"] == 4 and gone["labels"] == ["badge"]


class EveryTileGame(MomentGame):
    plan = {x: [SaveMoment("new_map", f"first time in room {x}", limited=True)] for x in range(1, 10)}
    busy = frozenset()


def test_common_moments_keep_the_gap_and_the_cap(tmp_path):
    trial, _ = play(tmp_path, cls=EveryTileGame, event_checkpoint_gap=2, event_checkpoint_max=2)
    assert sorted(p.name for p in (trial / "checkpoints").glob("event_*.state")) == [
        "event_000001_new_map.state", "event_000003_new_map.state"]
    held = [(e["turn"], e["why"]) for e in read_index(trial) if e["file"] is None]
    assert held == [(2, "gap"), (4, "gap"), (5, "cap"), (6, "cap")]


class BossAtThree(MomentGame):
    plan = {2: [NEW_MAP], 3: [BOSS]}
    busy = frozenset({3})


def test_moments_on_a_turn_with_its_own_checkpoint_name_that_file(tmp_path):
    trial, _ = play(tmp_path, cls=BossAtThree, checkpoint_interval=2, budget=4)
    assert not list((trial / "checkpoints").glob("event_*"))
    e = by_file(trial)["turn_000002.state"]
    assert e["kind"] == "interval" and e["labels"] == ["new_map", "before_boss"]
    assert [m["turn"] for m in e["moments"]] == [2, 3]
    assert [e["file"] for e in read_index(trial)] == ["turn_000002.state", "turn_000004.state"]


class NoveltyGame(SaveGame):
    """The corridor with novelty tokens (the tile stood on), so the area notice can arm and then fire."""

    def observe(self):
        from dataclasses import replace
        return replace(super().observe(), novelty=frozenset({f"tile:{self.x}"}))


def test_a_stall_saves_the_game_its_prompt_showed(tmp_path):
    factory = Factory(cls=NoveltyGame, length=9)
    config = config_for(tmp_path, kb=False, checkpoint_interval=50)
    from dataclasses import replace
    config = replace(config, stuck=replace(config.stuck, area_turns=3, area_min_new=1))
    outcome = run_scenario(config, factory, ScriptedModel([STAY]), budget_turns=12, check_model=False)
    trial = outcome.run_dir / "trial_1"
    records = read_trial(trial).records
    fired = [r.turn for r in records if "area" in (r.extra.get("stuck") or {}).get("events", [])]
    assert fired, "the area notice should fire in a corridor where nothing is new"
    stalls = [e for e in read_index(trial) if "stall" in e["labels"]]
    saved = [e for e in stalls if e["file"]]
    assert saved[0]["turn"] == fired[0] - 1 and saved[0]["file"] == event_name(fired[0] - 1, ["stall"])
    assert "area notice" in saved[0]["moments"][0]["detail"]
    assert all(e["why"] == "gap" for e in stalls if not e["file"])


def test_a_trial_plays_the_same_with_event_saves_on_and_off(tmp_path):
    on, f_on = play(tmp_path, runs="on", budget=7)
    off, f_off = play(tmp_path, runs="off", budget=7, event_checkpoints=False)
    a, b = read_trial(on).records, read_trial(off).records
    keys = ("turn", "prompt", "reply_raw", "executed", "feedback", "facts", "stop_event", "milestones_new")
    assert [[getattr(r, k) for k in keys] for r in a] == [[getattr(r, k) for k in keys] for r in b]
    assert f_on.games[0].x == f_off.games[0].x and f_off.games[0].asked == 0
    assert not (off / "checkpoints" / "index.jsonl").exists() and not list((off / "checkpoints").glob("event_*"))
    assert sorted(p.name for p in (off / "checkpoints").glob("*.state")) == ["latest.state"]
    assert read_checkpoint(on / "checkpoints" / "latest.state").loop["stuck"] == \
        read_checkpoint(off / "checkpoints" / "latest.state").loop["stuck"]


# --------------------------------------------------------------------------- the index across a chain, the CLI


def test_the_checkpoints_command_lists_a_resumed_chain(tmp_path, capsys):
    source, _ = play(tmp_path, budget=4)
    config = config_for(tmp_path, kb=False, runs_dir=str(tmp_path / "runs"), checkpoint_interval=50)  # chains follow one runs folder
    cp = resolve_source(str(source.parent), config.run.saves_dir)
    outcome = resume_run(config, Factory(cls=MomentGame, length=9), ScriptedModel([RIGHT]), cp, budget_turns=3,
                         report=lambda line: None, check_model=False)
    second = outcome.run_dir
    capsys.readouterr()
    assert main(["checkpoints", str(second)]) == 0
    out = capsys.readouterr().out
    assert "event_000002_new_map.state" in out and "event_000003_before_boss.state" in out  # the source run's
    assert "event_000006_badge.state" in out                                                # this run's (turn 5, free at 6)
    assert main(["checkpoints", str(second), "--label", "before_boss"]) == 0
    out = capsys.readouterr().out
    assert "event_000003_before_boss.state" in out and "new_map.state" not in out
    assert main(["checkpoints", str(second / "trial_1"), "--json"]) == 0
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert [x["turn"] for x in lines] == sorted(x["turn"] for x in lines)
    assert {x["trial"].split("/")[0] for x in lines} == {source.parent.name, second.name}
    # an event checkpoint can be resumed from like any other
    cp = resolve_source(str(source / "checkpoints" / "event_000003_before_boss.state"), tmp_path / "saves")
    assert cp.turn == 3 and cp.kind == "event"


def test_a_trial_without_an_index_is_listed_from_its_files(tmp_path, capsys):
    trial, _ = play(tmp_path, cls=SaveGame, budget=4, checkpoint_interval=2, event_checkpoints=False)
    entries, _ = chain_index(trial)
    assert [(e["file"], e["kind"], e["indexed"]) for e in entries] == [
        ("turn_000002.state", "interval", False), ("turn_000004.state", "interval", False)]
    assert main(["checkpoints", str(trial)]) == 0
    assert "turn_000004.state" in capsys.readouterr().out
    assert "interval" in format_index(entries)


# --------------------------------------------------------------------------- files


def test_linked_checkpoints_keep_their_game_when_latest_moves_on(tmp_path):
    d = tmp_path / "cp"
    d.mkdir()
    for name, x in (("latest.state", 1), (".tmp.state", 2)):
        (d / name).write_text(json.dumps({"x": x}))
        (d / (name + ".loop.json")).write_text(json.dumps({"turn": x}))
    link_checkpoint(d / "latest.state", d / "event_000001_x.state")
    move_checkpoint(d / ".tmp.state", d / "latest.state")
    assert state_x(d / "event_000001_x.state") == 1 and state_x(d / "latest.state") == 2
    assert read_checkpoint(d / "event_000001_x.state").turn == 1


def test_a_rare_moment_takes_a_held_back_common_one_along(tmp_path):
    saver = EventSaver(tmp_path, gap=50)
    write = lambda p: (p.write_text("{}"), p.with_name(p.name + ".loop.json").write_text('{"turn": 1}'))  # noqa: E731
    latest = tmp_path / "latest.state"
    saver.end_turn(1, [NEW_MAP], True, write=write, latest_path=latest, interval_due=False)
    lines = saver.end_turn(2, [NEW_MAP, BADGE], True, write=write, latest_path=latest, interval_due=False)
    assert [(x["file"], x["labels"]) for x in lines] == [("event_000002_new_map+badge.state", ["new_map", "badge"])]


# --------------------------------------------------------------------------- the Gen 3 rules on facts dicts


def _data(**kw):
    base = {"mode": "overworld", "mode_detail": "free", "map": [3, 0], "location": "Pallet Town", "x": 5, "y": 5,
            "badges": 0, "retry_advised": False,
            "party": [{"state": "ok", "personality": 7, "nickname": "BULBA", "species": "Bulbasaur", "hp": 20,
                       "max_hp": 20, "moves": [{"name": "Tackle"}]}],
            "snapshot": {"badges": [False] * 8, "bag": {"Key Items": [], "TM Case": []}}}
    base.update(kw)
    return base


def test_gen3_rules_find_badges_items_moves_and_parts():
    sp = SavePoints(("Boulder", "Cascade"))
    start = _data()
    end = _data(badges=1, snapshot={"badges": [True] + [False] * 7, "bag": {
        "Key Items": [{"item_id": 350, "name": "Oak's Parcel"}],
        "TM Case": [{"item_id": 339, "name": "HM01 Cut"}, {"item_id": 327, "name": "TM39 Rock Tomb"}]}},
        party=[{"state": "ok", "personality": 7, "nickname": "BULBA", "hp": 20, "moves": [{"name": "Cut"}]}])
    got = {m.label: m.detail for m in sp.act(start, end)}
    assert got == {"badge": "got the Boulder Badge (1 badges)", "key_item": "got Oak's Parcel", "hm": "got HM01 Cut",
                   "tm": "got TM39 Rock Tomb", "field_move": "BULBA learned Cut"}
    assert sp.act(end, end) == []                      # nothing new the second time
    # a part of a known place: the first word a place's parts get is the part walked into, not the one left
    a = _data(map=[1, 59], location="Mt. Moon - B2F", part=None)
    b = _data(map=[1, 59], location="Mt. Moon - B2F", part="south part", x=20)
    got = sp.act(a, b, start_part="north part")
    assert [m.label for m in got] == ["new_part"] and got[0].limited
    assert sp.act(b, _data(map=[1, 59], location="Mt. Moon - B2F", part="north part")) == []
    # a new map says so, and its part is not a new part as well
    c = _data(map=[1, 60], location="Mt. Moon - B1F", part="west part")
    assert [m.label for m in sp.act(b, c, new_maps=["Mt. Moon - B1F"])] == ["new_map"]
    # a lag frame is never compared: the change is found at the next good reading
    lag = _data(retry_advised=True, badges=0, snapshot={"badges": [False] * 8, "bag": {}})
    assert sp.act(c, lag) == []
    got = sp.act(lag, _data(badges=2, snapshot={"badges": [True, True] + [False] * 6, "bag": {}}))
    assert [(m.label, m.detail) for m in got] == [("badge", "got the Boulder Badge, the Cascade Badge (2 badges)")]


def test_gen3_free_boss_text_and_whiteout():
    assert is_free(_data()) and not is_free(_data(mode_detail="dialog")) and not is_free(_data(mode="battle"))
    assert not is_free(_data(retry_advised=True)) and not is_free(None)
    assert boss_from_text(["Some text", "LEADER BROCK\nwould like to battle!"]) == "LEADER BROCK"
    assert boss_from_text(["BUG CATCHER RICK\nwould like to battle!"]) is None
    sp = SavePoints()
    got = sp.act(_data(), _data(location="Viridian City - Pokémon Center 1F"), whited_out=True)
    assert [(m.label, m.detail) for m in got] == [("whiteout", "whited out: woke in Viridian City - Pokémon Center 1F")]
    assert changes(summary(_data()), summary(_data())) == []


# --------------------------------------------------------------------------- the backfill tool


def test_backfill_labels_existing_checkpoints_and_lists_what_would_be_saved(tmp_path, capsys):
    import importlib.util
    spec = importlib.util.spec_from_file_location("backfill", Path(__file__).resolve().parent.parent / "tools"
                                                  / "backfill_checkpoint_index.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    trial = tmp_path / "run" / "trial_1"
    (trial / "checkpoints").mkdir(parents=True)
    (trial.parent / "config.toml").write_text("[run]\ncheckpoint_interval = 4\n")
    for t in (4,):
        (trial / "checkpoints" / f"turn_{t:06d}.state").write_text("x")
        (trial / "checkpoints" / f"turn_{t:06d}.state.loop.json").write_text(json.dumps({"turn": t, "game": {"location": "B"}}))
    facts = {1: _data(), 2: _data(), 3: _data(map=[3, 1], location="Viridian City"),
             4: _data(map=[3, 1], location="Viridian City"), 5: _data(map=[3, 1], location="Viridian City", mode="battle",
                                                                      mode_detail="battle_message"),
             6: _data(map=[3, 1], location="Viridian City", badges=1, snapshot={"badges": [True] + [False] * 7, "bag": {}}),
             7: _data(map=[3, 1], location="Viridian City", badges=1, snapshot={"badges": [True] + [False] * 7, "bag": {}})}
    seen = {4: ["LEADER BROCK\nwould like to battle!"]}
    with open(trial / "turns.jsonl", "w") as fh:
        for t, f in facts.items():
            fh.write(json.dumps({"turn": t, "facts": f, "feedback": "", "extra": {"seen_text": seen.get(t, [])}}) + "\n")
    lines = tool.backfill(trial, gap=25, cap=120, wait=10)
    got = [(x["turn"], x["file"], x.get("would_be"), x["labels"]) for x in lines]
    # turn 2 enters Viridian City (read at the start of turn 3); turn 4 starts the boss battle: the save is
    # of turn 3, free; the badge (read at the start of turn 6, free) goes on the game after turn 5
    assert got == [(2, None, "event_000002_new_map.state", ["new_map"]),
                   (3, None, "event_000003_before_boss.state", ["before_boss"]),
                   (4, "turn_000004.state", None, []),
                   (5, None, "event_000005_badge.state", ["badge"])]
    assert all(x["backfilled"] for x in lines)
    capsys.readouterr()
    assert main(["checkpoints", str(trial.parent), "--backfill"]) == 0      # lists without writing anything
    out = capsys.readouterr().out
    assert "event saves would have made event_000003_before_boss.state" in out and "LEADER BROCK" in out
    assert not (trial / "checkpoints" / "index.jsonl").exists()
    assert tool.main([str(trial.parent), "--write"]) == 0
    assert read_index(trial)[0]["would_be"] == "event_000002_new_map.state"
    assert tool.main([str(trial.parent), "--write"]) == 0 and "exists; not written" in capsys.readouterr().err


# --------------------------------------------------------------------------- the real game


@pytest.mark.rom
def test_the_lab_rival_battle_is_saved_from_the_turn_before_it(tmp_path, rom_path, capsys):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter

    cfg = tmp_path / "cfg.toml"
    cfg.write_text(f'[model]\nname = "scripted"\n[run]\nrom_path = "{rom_path}"\nruns_dir = "{tmp_path / "runs"}"\n'
                   'scenario = "s3"\ntrials = 1\nbase_seed = 3\nmax_idle_frames = 0\ncheckpoint_interval = 50\n'
                   '[help]\npreset = "full"\nknowledge_base = false\nreflection = false\n')
    walk = [json.dumps({"reasoning": "scripted", "actions": [{"button": b, "count": n}]})
            for b, n in (("DOWN", 2), ("LEFT", 3), ("DOWN", 1), ("A", 1))]
    assert main(["run", str(cfg), "--budget", "4"], model_factory=lambda c: ScriptedModel(walk)) == 0, \
        capsys.readouterr().err
    run = next((tmp_path / "runs").iterdir())
    trial = run / "trial_1"
    records = read_trial(trial).records
    assert records[2].facts["mode"] == "overworld" and records[3].facts["mode"] == "battle"   # turn 3 began it
    e = by_file(trial)["event_000002_before_boss.state"]
    assert e["moments"][0]["detail"] == "before the battle with RIVAL BLUE" and e["moments"][0]["turn"] == 3
    assert e["game"]["place"] == "Pallet Town - Professor Oak's Lab"
    cp = read_checkpoint(trial / "checkpoints" / "event_000002_before_boss.state")
    assert cp.turn == 2 and cp.intact()
    adapter = Gen3Adapter(MgbaBridge(rom_path))
    adapter.resume(cp.state)
    obs = adapter.observe()
    assert obs.mode == "overworld" and obs.free and (obs.facts["x"], obs.facts["y"]) == (7, 7)
    assert records[2].facts["x"] == 7 and records[2].facts["y"] == 7
    capsys.readouterr()
    assert main(["checkpoints", str(run), "--label", "before_boss"]) == 0
    assert "RIVAL BLUE" in capsys.readouterr().out

    # the same trial with event saves off plays the same on the real game
    off = tmp_path / "off.toml"
    off.write_text(cfg.read_text().replace(f'runs_dir = "{tmp_path / "runs"}"', f'runs_dir = "{tmp_path / "off"}"')
                   .replace("checkpoint_interval = 50\n", "checkpoint_interval = 50\nevent_checkpoints = false\n"))
    assert main(["run", str(off), "--budget", "4"], model_factory=lambda c: ScriptedModel(walk)) == 0
    other = read_trial(next((tmp_path / "off").iterdir()) / "trial_1").records
    keys = ("prompt", "reply_raw", "executed", "feedback", "facts", "stop_event", "frame")
    assert [[getattr(r, k) for k in keys] for r in records] == [[getattr(r, k) for k in keys] for r in other]
