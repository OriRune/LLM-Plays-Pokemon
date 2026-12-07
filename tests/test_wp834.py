"""Recaps of earlier play (WP8.34): the harness's recap, its cadence, the prompt section, the model's recap,
the sidecar across a checkpoint and a resume, the Gen 3 points and the ``recap`` command. A fake game and
scripted models only: no ROM, no server."""
from __future__ import annotations

import json
import zlib
from pathlib import Path

import pytest

from harness.__main__ import main
from harness.core.config import ConfigError, parse_config
from harness.core.interfaces import Scenario
from harness.core.loop import STORY_SEED_OFFSET, call_seed, run_trial
from harness.core.prompt import build_prompt
from harness.core.recap import (
    RECAP_SUFFIX,
    RECAP_TITLE,
    Recap,
    RecapKeeper,
    build_recap,
    recap_section_lines,
    recaps_from_log,
)
from harness.core.memory import History, KnowledgeBase
from harness.core.runlog import RunLog, TurnRecord, read_trial
from harness.core.runner import resume_run, run_scenario
from harness.core.saves import resolve_source
from harness.core.story import RECAP_RULES, Stretch
from harness.gen3.recap import recap_points
from tests.test_loop import RIGHT, CorridorGame
from tests.test_resume import Factory, SaveGame
from tests.test_runner import STAY
from tests.test_story import response

RECAP_TEXT = "You walked the corridor and bumped into its end twice."


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def corridor_points(record, state):
    """A pure points function for the corridor: a blocked press is a failure at the tile it was made from."""
    x = (record.get("facts") or {}).get("x")
    points = []
    if record.get("stop_event") == "blocked":
        points.append({"cat": "Blocked at", "text": f"x={x}", "rank": 2, "tally": True})
    if (record.get("extra") or {}).get("seen_text"):
        points.append({"cat": "Read", "text": "a sign", "rank": 30})
    return points, {"seen": (state or {}).get("seen", 0) + 1}


class PointsGame(SaveGame):
    """The corridor with checkpoints and the optional ``recap_points``."""

    def recap_points(self, record, state=None):
        return corridor_points(record, state)


class Model:
    """Answers the recap prompt with ``recap`` (a text, an Exception to raise, or None for an empty reply) and
    any other prompt with a reply keyed on the prompt's own text, so the same prompt gets the same answer."""

    def __init__(self, recap=RECAP_TEXT):
        self.recap = recap
        self.recap_calls: list[dict] = []
        self.play_calls: list[dict] = []

    def complete(self, messages, *, seed, schema=None, max_tokens=None, **_):
        if messages[0]["content"] == RECAP_RULES:
            self.recap_calls.append({"messages": messages, "seed": seed, "max_tokens": max_tokens})
            if isinstance(self.recap, Exception):
                raise self.recap
            return response(self.recap or "")
        self.play_calls.append({"messages": messages, "seed": seed})
        user = messages[1]["content"]
        text = user if isinstance(user, str) else json.dumps(user, sort_keys=True)
        return response(RIGHT if zlib.crc32(text.encode()) % 4 else STAY)


def make_config(tmp_path, *, recap=False, source="harness", turns=5, entries=4, kb=True, **run):
    data = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 4, **run},
            "help": {"notes": not kb, "knowledge_base": kb, "recap": recap},
            "prompt": {"recap_turns": turns, "recap_entries": entries, "recap_source": source}}
    return parse_config(data, base_dir=tmp_path)


def play(tmp_path, model, *, game=None, budget=12, length=40, **cfg):
    config = make_config(tmp_path, **cfg)
    game = game or PointsGame(length)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    scenario = Scenario("corridor", "walk", tmp_path / "none.state", None, budget)
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    return result, game, trial


def record(turn, *, place="Town", feedback="Moved 2 steps right.", stop=None, extra=None, facts=None, **over):
    base = dict(turn=turn, time="2026-12-06T08:00:00.000+00:00", frame=turn * 10, mode="overworld", prompt="p",
                reply_raw=json.dumps({"reasoning": f"reasoning {turn}", "actions": []}), feedback=feedback,
                stop_event=stop, facts=facts or {})
    base.update(over)
    r = TurnRecord(**base)
    r.extra = {"location": place, "seen_text": [], "stuck": {"events": []}, **(extra or {})}
    return r


def section(prompt: str) -> str | None:
    head = f"## {RECAP_TITLE}\n"
    if head not in prompt:
        return None
    body = prompt.split(head, 1)[1]
    return body.split("\n## ", 1)[0]


# --------------------------------------------------------------------------
# The harness's recap
# --------------------------------------------------------------------------


def test_stretches_close_every_interval_and_at_a_milestone():
    keeper = RecapKeeper(5, 90)
    closed = [keeper.add_record(record(t, milestones_new=["left_house"] if t == 7 else [])) for t in range(1, 15)]
    spans = [(r.first_turn, r.last_turn) for r in closed if r is not None]
    assert spans == [(1, 5), (6, 7), (8, 12)]           # a milestone closes a stretch early, the count starts again
    assert [(e["first_turn"], e["last_turn"]) for e in keeper.take_unlogged()] == spans and keeper.take_unlogged() == []
    assert "Milestones reached: left_house." in closed[6].harness


def test_a_recap_names_places_and_counts_back_and_forth_failures_and_goals():
    recs = []
    places = ["Town", "Town", "House", "Town", "House", "Town", "Route", "Route", "Route", "Route"]
    for t, place in enumerate(places, start=1):
        extra = {}
        if t == 4:
            extra["knowledge"] = {"changes": [
                {"kind": "goals", "old": ["Find the shop"], "new": ["Talk to the old man in the house"], "reason": "done"}]}
        recs.append(record(t, place=place, extra=extra))
    keeper = RecapKeeper(10, 200, corridor_points)
    for r in recs:
        if r.turn in (8, 9, 10):
            r.stop_event, r.facts = "blocked", {"x": 3 if r.turn != 10 else 4}
        keeper.add_record(r)
    text = keeper.recaps[0].harness
    assert text.startswith("Turns 1-10: Town (4 turns), Route (4), House (2).")
    assert "Back and forth between: House and Town x4." in text
    assert "Blocked at (3 times): x=3 x2; and 1 other." in text     # the repeat listed, the single counted
    assert 'Goals you finished: "Find the shop".' in text
    assert 'Goals you wrote: "Talk to the old man in the house".' in text
    assert text.index("Blocked at") < text.index("Back and forth") < text.index("Goals you finished") < text.index("Goals you wrote")


def test_failures_that_never_came_back_are_one_short_sentence():
    keeper = RecapKeeper(3, 200, corridor_points)
    for t in (1, 2, 3):
        keeper.add_record(record(t, stop="blocked", facts={"x": t}))
    assert keeper.recaps[0].harness == "Turns 1-3: all in Town. Blocked at: 3 times, never twice the same."


def test_a_tight_budget_trims_the_least_important_parts_first():
    recs = [record(t, place="Town" if t % 2 else "House", stop="blocked", facts={"x": 1}) for t in range(1, 11)]
    stretch_keeper = RecapKeeper(10, 1000, corridor_points)
    for r in recs:
        stretch_keeper.add_record(r)
    full = stretch_keeper.recaps[0].harness
    tight = RecapKeeper(10, 22, corridor_points)
    for r in recs:
        tight.add_record(r)
    short = tight.recaps[0].harness
    assert "Back and forth" in full and "Back and forth" not in short   # crossings (rank 7) go before failures (2)
    assert "Blocked at (10 times): x=1 x10." in full
    assert short.startswith("Turns 1-10: Town (5 turns), House (5).") and "Blocked at" in short


def test_a_points_function_that_raises_never_breaks_the_keeper():
    def broken(record, state):
        raise ValueError("odd record")
    keeper = RecapKeeper(2, 90, broken)
    keeper.add_record(record(1))
    assert keeper.add_record(record(2)) is not None and keeper.errors == 2


# --------------------------------------------------------------------------
# The prompt section
# --------------------------------------------------------------------------


def _observation():
    return CorridorGame(5).observe()


def test_the_section_is_absent_without_the_switch_and_byte_identical(tmp_path):
    lines = ["- Turns 1-5: all in Corridor."]
    for kb in (True, False):
        config = make_config(tmp_path, recap=False, kb=kb)
        args = (config, "rules", _observation(), None, History.from_config(config))
        kwargs = {"knowledge": KnowledgeBase()} if kb else {}
        assert build_prompt(*args, recaps=lines, **kwargs).text == build_prompt(*args, **kwargs).text


def test_the_section_comes_after_the_goals_and_their_lists(tmp_path):
    config = make_config(tmp_path, recap=True)
    kb = KnowledgeBase()
    recaps = [Recap(1, 5, ["Corridor"], "Turns 1-5: all in Corridor."), Recap(6, 10, ["Corridor"], "Turns 6-10: all in Corridor.")]
    text = build_prompt(config, "rules", _observation(), None, History.from_config(config), knowledge=kb,
                        recaps=recap_section_lines(recaps, "harness", 4)).text
    assert section(text) == "- Turns 1-5: all in Corridor.\n- Turns 6-10: all in Corridor.\n"
    assert text.index("## Your goals") < text.index(f"## {RECAP_TITLE}") < text.index("## What you know that matches now")
    # no recap yet: no section at all
    assert f"## {RECAP_TITLE}" not in build_prompt(config, "rules", _observation(), None, History.from_config(config),
                                                    knowledge=kb, recaps=[]).text
    assert recap_section_lines(recaps, "harness", 1) == ["- Turns 6-10: all in Corridor."]


def test_the_switch_needs_the_knowledge_base_and_a_known_source(tmp_path):
    with pytest.raises(ConfigError, match="help.recap needs help.knowledge_base"):
        make_config(tmp_path, recap=True, kb=False)
    with pytest.raises(ConfigError, match="recap_source"):
        make_config(tmp_path, recap=True, source="story")


# --------------------------------------------------------------------------
# Live
# --------------------------------------------------------------------------


def test_recaps_are_built_and_logged_in_every_run_and_shown_only_with_the_switch(tmp_path):
    off = play(tmp_path / "off", Model(), budget=12, length=40)[2]
    on = play(tmp_path / "on", Model(), budget=12, length=40, recap=True)[2]
    for trial, shown in ((off, False), (on, True)):
        records = read_trial(trial.path).records
        logged = {r.turn: r.extra["recap"] for r in records if "recap" in r.extra}
        # built when the record that closes a stretch is logged, logged in the next turn's record
        assert sorted(logged) == [6, 11]
        assert [(b["first_turn"], b["last_turn"]) for t in (6, 11) for b in logged[t]["built"]] == [(1, 5), (6, 10)]
        assert all(v["shown"] is shown and v["source"] == "harness" for v in logged.values())
        first = logged[6]["built"][0]
        assert first["harness"].startswith("Turns 1-5: all in Corridor.") and first["harness_tokens"] > 0
        prompts = {r.turn: r.prompt for r in records}
        assert (section(prompts[6]) is not None) is shown and section(prompts[5]) is None
    on_records = {r.turn: r for r in read_trial(on.path).records}
    assert section(on_records[12].prompt).count("\n- ") + 1 == 2   # both recaps so far, oldest first
    assert "Read: a sign x5." in section(on_records[12].prompt)    # the adapter's points come through


def test_an_adapter_with_recap_points_plays_exactly_like_one_without(tmp_path):
    """With the switch off, the recaps built (and the adapter's points) change no prompt, reply, press or seed."""
    def run_once(where):
        model = Model()
        _, game, trial = play(tmp_path / where, model, budget=15, length=40, game=SaveGame(40) if where == "plain" else None)
        records = [{k: v for k, v in r.to_json().items() if k not in ("time",)} for r in read_trial(trial.path).records]
        for r in records:
            r["extra"].pop("recap", None)
        return records, game.x, [(c["seed"], json.dumps(c["messages"], default=str)) for c in model.play_calls]
    a, b = run_once("points"), run_once("plain")
    assert a == b                                     # an adapter with recap_points plays the same as one without


def test_the_model_writes_the_recap_with_the_story_seeds(tmp_path):
    model = Model()
    _, _, trial = play(tmp_path, model, budget=12, length=40, recap=True, source="model")
    assert [c["seed"] for c in model.recap_calls] == [call_seed(11, t, STORY_SEED_OFFSET) for t in (5, 10)]
    assert not {c["seed"] for c in model.recap_calls} & {c["seed"] for c in model.play_calls}
    assert all(c["max_tokens"] == 200 for c in model.recap_calls)
    assert "## The stretch to recap: turns 1 to 5" in model.recap_calls[0]["messages"][1]["content"]
    assert RECAP_TEXT in model.recap_calls[1]["messages"][1]["content"]       # the earlier recap is shown to it
    records = {r.turn: r for r in read_trial(trial.path).records}
    logged = records[6].extra["recap"]
    assert logged["source"] == "model" and logged["built"][0]["model"] == RECAP_TEXT
    assert logged["built"][0]["harness"].startswith("Turns 1-5") and "prompt" in logged["built"][0]["call"]
    assert section(records[6].prompt) == f"- {RECAP_TEXT}\n"


def test_a_failed_model_recap_shows_the_harness_recap(tmp_path):
    model = Model(recap=None)                       # an empty reply, twice
    _, _, trial = play(tmp_path, model, budget=8, length=40, recap=True, source="model")
    assert len(model.recap_calls) == 2                # one retry
    records = {r.turn: r for r in read_trial(trial.path).records}
    built = records[6].extra["recap"]["built"][0]
    assert built["model_failure"] == "empty" and "model" not in built
    assert section(records[6].prompt).startswith("- Turns 1-5: all in Corridor.")


# --------------------------------------------------------------------------
# Checkpoints and resuming
# --------------------------------------------------------------------------


def chain_config(tmp_path, *, recap=True, turns=3):
    return parse_config({"run": {"runs_dir": str(tmp_path / "runs"), "scenario": "c1_walk", "trials": 1, "base_seed": 100,
                                 "checkpoint_interval": 2},
                         "help": {"notes": False, "knowledge_base": True, "reflection": False, "recap": recap},
                         "prompt": {"recap_turns": turns}}, base_dir=tmp_path)


def test_the_checkpoints_carry_the_recaps_and_a_resume_with_memory_shows_them(tmp_path):
    source = run_scenario(chain_config(tmp_path), Factory(cls=PointsGame, length=30), Model(), budget_turns=5,
                          check_model=False)
    cp_dir = source.run_dir / "trial_1" / "checkpoints"
    state = json.loads((cp_dir / ("turn_000004.state" + RECAP_SUFFIX)).read_text())
    assert [(r["first_turn"], r["last_turn"]) for r in state["recaps"]] == [(1, 3)]
    assert [b["turn"] for b in state["open"]] == [4] and state["points_state"] == {"seen": 4}
    # resumed with its memory: the recap of turns 1-3 is shown from the first turn, and turns 4-5 close with 6
    config = chain_config(tmp_path)
    cp = resolve_source(source.run_dir, config.run.saves_dir)
    outcome = resume_run(config, Factory(cls=PointsGame, length=30), Model(), cp, budget_turns=4, check_model=False)
    records = {r.turn: r for r in read_trial(outcome.run_dir / "trial_1").records}
    assert min(records) == 6
    assert section(records[6].prompt) == f"- {state['recaps'][0]['harness']}\n"
    assert [(b["first_turn"], b["last_turn"]) for b in records[7].extra["recap"]["built"]] == [(4, 6)]
    assert section(records[7].prompt).count("\n- ") + 1 == 2
    # a fresh memory starts without them
    fresh = resume_run(config, Factory(cls=PointsGame, length=30), Model(), cp, budget_turns=4, check_model=False,
                       fresh_memory=True)
    first = min(read_trial(fresh.run_dir / "trial_1").records, key=lambda r: r.turn)
    assert section(first.prompt) is None


# --------------------------------------------------------------------------
# From a log: the command, and the Gen 3 points
# --------------------------------------------------------------------------


def test_the_recap_command_rebuilds_what_the_run_logged(tmp_path, capsys):
    _, _, trial = play(tmp_path, Model(), budget=12, length=40, turns=50)
    logged = [b["harness"] for r in read_trial(trial.path).records for b in (r.extra.get("recap") or {}).get("built", [])]
    assert logged == []                              # 12 turns: no stretch of 50 closed
    recaps, notes = recaps_from_log(trial.path, interval=5, points_fn=None, include_open=True)
    assert [(r.first_turn, r.last_turn) for r in recaps] == [(1, 5), (6, 10), (11, 12)] and notes == []
    assert main(["recap", str(trial.path.parent), "--turns", "5", "--partial"]) == 0
    out = capsys.readouterr().out
    assert "3 recaps ===" in out and "Turns 11-12: all in Corridor." in out and "tokens]" in out
    target = tmp_path / "recaps.jsonl"
    assert main(["recap", str(trial.path), "--turns", "5", "--out", str(target)]) == 0
    rows = [json.loads(line) for line in target.read_text().splitlines()]
    assert [(r["first_turn"], r["last_turn"]) for r in rows] == [(1, 5), (6, 10)] and all(r["tokens"] > 0 for r in rows)


def test_a_live_recap_and_one_rebuilt_from_the_log_agree(tmp_path):
    _, _, trial = play(tmp_path, Model(), budget=12, length=40)
    live = [b["harness"] for r in read_trial(trial.path).records for b in (r.extra.get("recap") or {}).get("built", [])]
    rebuilt, _ = recaps_from_log(trial.path, interval=5, points_fn=corridor_points)
    assert live == [r.harness for r in rebuilt] and len(live) == 2


def _gen3(turn, *, mode="overworld", place="Route 6", bag=None, party=None, outcome="none", feedback="",
          opposing=(), trainer=False, seen=(), note=None):
    facts = {"mode": mode, "location": place,
             "snapshot": {"bag": {"Items": [{"name": n, "quantity": q} for n, q in (bag or {}).items()]},
                          "last_battle_outcome": outcome},
             "party": [{"state": "ok", "personality": i, "ot_id": 1, "species": s, "level": lv}
                       for i, (s, lv) in enumerate(party or [("Blastoise", 41)])]}
    if mode == "battle":
        facts["battle"] = {"is_trainer": trainer}
    extra = {"location": place, "opposing": [{"name": n} for n in opposing], "seen_text": list(seen)}
    if note:
        extra["blocked_note"] = note
    return {"turn": turn, "facts": facts, "extra": extra, "feedback": feedback, "stop_event": None, "skipped": False}


def test_gen3_points_from_consecutive_records():
    seq = [
        _gen3(1, bag={"Potion": 3}),
        _gen3(2, mode="battle", opposing=["Pidgey"], bag={"Potion": 3}),
        _gen3(3, mode="battle", opposing=["Spearow"], trainer=False, bag={"Potion": 2}),
        _gen3(4, bag={"Potion": 2, "Nugget": 1}, outcome="won", party=[("Blastoise", 42)],
              feedback="Moved 1 step down, then turned left but could not move from (8,6) into (7,6).",
              note="A person (fat man) is in the way at (7,6)."),
        _gen3(5, bag={"Potion": 2, "Nugget": 1}, outcome="won", party=[("Blastoise", 43)],
              feedback="No way to (15,24) was found from here: that tile cannot be stood on."),
        _gen3(6, bag={"Potion": 2, "Nugget": 1}, outcome="won", party=[("Blastoise", 43)],
              feedback="Pressed A: a dialog opened. The game moved you to (36,13).",
              seen=["I'm on guard duty.\nGee, I'm thirsty, though!"]),
        _gen3(7, bag={"Potion": 2, "Nugget": 1}, party=[("Blastoise", 43), ("Drowzee", 11)],
              feedback='Then a dialog opened with CAMPER JEFF (camper) at (13,4). "POKé MON" is not an entry of this menu'),
    ]
    state, points = None, []
    for rec in seq:
        got, state = recap_points(rec, state)
        points.append([(p["cat"], p["text"], p.get("n", 1)) for p in got])
    assert points[0] == [] and points[1] == []
    assert points[2] == [("Items gone from the bag", "Potion", 1)]
    assert ("Battles won", "wild Pidgey, Spearow", 1) in points[3] and ("Items gained", "Nugget", 1) in points[3]
    assert ("Levels now", "Blastoise 42", 1) in points[3]
    assert ("Blocked moving into", "(7,6), a person (fat man)", 1) in points[3]
    assert ("No way found to", "(15,24)", 1) in points[4]
    assert points[5] == [("Stopped by a message", '"I\'m on guard duty. Gee, I\'m…"', 1)]
    assert ("Joined your party", "Drowzee", 1) in points[6] and ("Talked to", "CAMPER JEFF (camper)", 1) in points[6]
    assert ("Could not choose", '"POKé MON"', 1) in points[6]
    # a level is keyed, so a stretch lists only the last one
    keeper = RecapKeeper(10, 500, recap_points)
    for i, rec in enumerate(seq, start=1):
        keeper.add_record(TurnRecord(turn=i, time="t", frame=0, mode=rec["facts"]["mode"], prompt="", reply_raw="",
                                     facts=rec["facts"], feedback=rec["feedback"]))
    tail = keeper.tracker.take_open()
    text = build_recap(tail, 500)
    assert "Levels now: Blastoise 43." in text and "Blastoise 42" not in text


def test_a_torn_reading_changes_no_bag_or_party():
    first = _gen3(1, bag={"Potion": 3})
    torn = _gen3(2, bag={})
    torn["facts"]["retry_advised"] = True
    _, state = recap_points(first, None)
    got, state = recap_points(torn, state)
    assert got == [] and state["bag"] == {"Potion": 3}


def test_the_recap_command_asks_a_model_with_the_story_seeds(tmp_path, capsys):
    _, _, trial = play(tmp_path, Model(), budget=12, length=40)
    cfg = tmp_path / "model.toml"
    cfg.write_text('[model]\nname = "scripted"\n', encoding="utf-8")
    model = Model()
    assert main(["recap", str(trial.path), "--turns", "5", "--model", str(cfg)], model_factory=lambda m: model) == 0
    out = capsys.readouterr().out
    assert out.count(f"model: {RECAP_TEXT}") == 2 and "Turns 1-5: all in Corridor." in out
    seed = json.loads((trial.path / "trial.json").read_text())["seed"]
    assert [c["seed"] for c in model.recap_calls] == [call_seed(seed, t, STORY_SEED_OFFSET) for t in (5, 10)]
    assert RECAP_TEXT in model.recap_calls[1]["messages"][1]["content"]   # the earlier recap is shown
