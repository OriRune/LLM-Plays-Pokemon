"""The story of a run (WP8.9): cutting stretches, the digest, the live calls, the command line, resuming
and the story view. A fake game and scripted models only: no ROM, no server."""
from __future__ import annotations

import json
import os
import zlib
from dataclasses import replace
from pathlib import Path

import pytest

from harness.__main__ import main
from harness.core.config import StoryConfig, parse_config
from harness.core.interfaces import Scenario
from harness.core.loop import STORY_SEED_OFFSET, call_seed, run_trial
from harness.core.model_client import ModelError, ModelResponse
from harness.core.runlog import Intervention, RunLog, TurnRecord, read_trial
from harness.core.runner import resume_run, run_scenario
from harness.core.saves import resolve_source
from harness.core.story import (
    MIN_FINAL_TURNS,
    STORY_DATA_FILE,
    STORY_FILE,
    STORY_RULES,
    STORY_SUFFIX,
    Beat,
    StoryEntry,
    StoryTracker,
    Stretch,
    beat_from_record,
    build_digest,
    build_story_prompt,
    clean_entry_text,
    collect_beats,
    cut_stretches,
    follow_chain,
    format_story,
    read_story,
    read_story_chain,
    rebuild_story,
    write_entry,
)
from tests.test_loop import RIGHT, CorridorGame, reply
from tests.test_resume import Factory, SaveGame
from tests.test_runner import STAY

STORY_TEXT = "The player walked along the corridor and read a sign."


def response(text, **over):
    fields = dict(text=text, thinking="", thinking_source="none", truncated=False, finish_reason="stop",
                  prompt_tokens=100, completion_tokens=20, cached_tokens=None, server_timings=None,
                  latency_s=0.5, attempts=1, raw="{}")
    fields.update(over)
    return ModelResponse(**fields)


def is_story(messages) -> bool:
    return messages[0]["content"] == STORY_RULES


class KeyedModel:
    """Answers the story prompt with a story text and every other prompt with a reply chosen from the
    prompt's own text, so the same prompt always gets the same answer whatever else was asked before."""

    def __init__(self, story=STORY_TEXT, story_failures=()):
        self.story = story
        self.story_failures = list(story_failures)  # one item per story call, in order: an Exception to raise, or None
        self.story_calls: list[dict] = []
        self.play_calls: list[dict] = []

    def complete(self, messages, *, seed, schema=None, max_tokens=None):
        if is_story(messages):
            self.story_calls.append({"messages": messages, "seed": seed, "max_tokens": max_tokens})
            failure = self.story_failures.pop(0) if self.story_failures else None
            if failure is not None:
                raise failure
            text = self.story(messages) if callable(self.story) else self.story
            return response(text, prompt_tokens=700, completion_tokens=40, latency_s=2.0)
        self.play_calls.append({"messages": messages, "seed": seed})
        user = messages[1]["content"]
        text = user if isinstance(user, str) else json.dumps(user, sort_keys=True)
        return response(RIGHT if zlib.crc32(text.encode()) % 4 else STAY)


def make_config(tmp_path, *, story=None, **run):
    data = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 4, **run}}
    if story is not None:
        data["story"] = story
    return parse_config(data, base_dir=tmp_path)


def play(tmp_path, model, *, story=None, budget=12, length=40, observer=None, game=None, **run):
    config = make_config(tmp_path, story=story, **run)
    game = game or CorridorGame(length)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    scenario = Scenario("corridor", "walk", tmp_path / "none.state", None, budget)
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None, observer=observer)
    return result, game, trial


# --------------------------------------------------------------------------
# Records for the digest
# --------------------------------------------------------------------------


def record(turn, *, place="Town", feedback="Moved 2 steps right.", stop=None, seen=(), extra=None, **over):
    base = dict(turn=turn, time="2026-11-29T08:00:00.000+00:00", frame=turn * 10, mode="overworld", prompt="p",
                reply_raw=json.dumps({"reasoning": f"reasoning {turn}", "actions": []}), feedback=feedback, stop_event=stop)
    base.update(over)
    r = TurnRecord(**base)
    r.extra = {"location": place, "seen_text": list(seen), "stuck": {"events": []}, **(extra or {})}
    return r


def beats_of(records):
    return [beat_from_record(r) for r in records]


def test_a_beat_keeps_only_what_a_digest_needs():
    r = record(7, seen=["Hello there!\nWelcome."], milestones_new=["left_house"],
               extra={"stuck": {"events": ["nudge"]}, "comment": {"text": "a remark", "cut": False},
                      "knowledge": {"changes": [{"kind": "goals", "new": ["find the door"]},
                                                {"kind": "added", "name": "door", "new": "it is south"}]},
                      "team": [{"name": "Hero", "level": 5, "hp": 20, "hp_max": 22}]},
               note="walls are solid", intervention=Intervention("hint", "try the left door"))
    r.extra["operator"] = [{"kind": "hint", "text": "try the left door"}]
    b = beat_from_record(r)
    assert b.place == "Town" and b.seen == ["Hello there! Welcome."] and b.milestones == ["left_house"]
    assert b.events == ["nudge"] and b.goals == ["find the door"] and b.comment == "a remark"
    assert b.memory == ["door: it is south", "note: walls are solid"] and b.team == [["Hero", 5, 20, 22]]
    assert b.operator == ["a person gave a hint: try the left door"] and b.reasoning == "reasoning 7"
    assert Beat.from_json(json.loads(json.dumps(b.to_json()))) == b  # it survives the sidecar


def test_a_skipped_turn_and_an_odd_record_do_not_break_a_beat():
    b = beat_from_record(record(3, skipped=True, invalid_reason="not_json", reply_raw="nope", extra={"stuck": None, "team": "x"}))
    assert b.skipped == "not_json" and b.reasoning is None and b.team is None


# --------------------------------------------------------------------------
# Stretches
# --------------------------------------------------------------------------


def test_stretches_close_after_the_interval_and_at_a_milestone():
    tracker = StoryTracker(5)
    closed = []
    for n in range(1, 14):
        beat = Beat(n, milestones=["m"] if n == 7 else [])
        stretch = tracker.add(beat)
        if stretch:
            closed.append((stretch.first_turn, stretch.last_turn))
    assert closed == [(1, 5), (6, 7), (8, 12)] and [b.turn for b in tracker.beats] == [13]


def test_goals_and_team_known_at_the_start_of_each_stretch():
    tracker = StoryTracker(2)
    tracker.add(Beat(1, goals=["a"], team=[["Hero", 5, 10, 10]]))
    first = tracker.add(Beat(2))
    tracker.add(Beat(3, goals=["b"]))
    second = tracker.add(Beat(4))
    assert first.goals_before is None and second.goals_before == ["a"] and second.team_before == [["Hero", 5, 10, 10]]


def test_a_stretch_put_back_waits_another_interval_and_comes_back_whole():
    tracker = StoryTracker(3)
    for n in (1, 2):
        tracker.add(Beat(n))
    stretch = tracker.add(Beat(3))
    tracker.put_back(stretch)
    assert [tracker.add(Beat(n)) for n in (4, 5)] == [None, None]
    again = tracker.add(Beat(6))
    assert (again.first_turn, again.last_turn) == (1, 6)  # the failed stretch is in front of the next one


# --------------------------------------------------------------------------
# The digest
# --------------------------------------------------------------------------


def test_runs_of_plain_turns_fold_into_one_line_and_events_keep_theirs():
    recs = [record(n, stop="blocked", feedback="Could not move up: blocked at (3,4).") for n in range(1, 15)]
    recs.insert(7, record(8, place="Town", feedback="A dialog opened.", seen=["Stop right there!"], stop="mode_changed"))
    recs = recs[:7] + [replace(r, turn=r.turn + 1) if r.turn >= 8 and r.feedback != "A dialog opened." else r for r in recs[7:]]
    for i, r in enumerate(recs, 1):
        r.turn = i
    stretch = Stretch(beats_of(recs))
    digest = build_digest(stretch, 3000)
    lines = [l for l in digest.text.splitlines() if l.startswith("- ")]
    assert len(lines) == 3, digest.text  # fold, the dialog, fold
    assert "7 plain turns" in digest.text and "7 blocked" in digest.text
    assert 'the most common result, 7 times: "Could not move up: blocked at (3,4)."' in digest.text
    assert '"Stop right there!"' in digest.text and "14 of the 15 turns ended with a blocked move" in digest.text
    assert digest.places == ["Town"] and digest.first_turn == 1 and digest.last_turn == 15 and digest.level == 0


def test_identical_events_in_a_row_are_one_line_and_a_place_change_breaks_a_fold():
    recs = [record(n, feedback="Pressed UP: a dialog opened.", seen=["Heal your POKéMON!"]) for n in range(1, 6)]
    recs += [record(n, place="Route 2") for n in range(6, 9)]
    digest = build_digest(Stretch(beats_of(recs)))
    assert "turns 1 to 5 (5 times in a row)" in digest.text
    assert "turns 6 to 8 in Route 2: 3 plain turns" in digest.text
    assert "Town (turns 1-5, 5 turns); Route 2 (turns 6-8, 3 turns)" in digest.text


def test_milestones_goals_team_changes_and_a_persons_hint_are_in_the_digest():
    recs = [record(1, extra={"team": [{"name": "Hero", "level": 5, "hp": 20, "hp_max": 22}],
                             "knowledge": {"changes": [{"kind": "goals", "new": ["reach the gym"]}]}}),
            record(2, extra={"team": [{"name": "Hero", "level": 6, "hp": 3, "hp_max": 25}]}, seen=["Hero grew to level 6!"]),
            record(3, intervention=Intervention("hint", "use the east door"), extra={"operator": [{"kind": "hint", "text": "use the east door"}]}),
            record(4, milestones_new=["reached_city"], extra={"stuck": {"events": ["area"]}}),
            record(5, skipped=True, invalid_reason="not_json")]
    stretch = Stretch(beats_of(recs), goals_before=["old goal"], team_before=[["Hero", 5, 22, 22]])
    text = build_digest(stretch).text
    assert "The model's goals at the start: old goal." in text and "Team at the start: Hero level 5 (22/22 HP)." in text
    assert "goals now: reach the gym" in text and "team: Hero level 5 to 6" in text
    assert "a person gave a hint: use the east door" in text
    assert "Milestones reached in this stretch: reached_city (turn 4)." in text and "MILESTONE reached_city" in text
    assert "1 area notice" in text and "1 turn skipped" in text and "skipped, no usable reply (not_json)" in text


def test_fifty_busy_turns_fit_the_budget_and_a_tight_budget_cuts_wording_then_the_middle():
    def word(n):  # digits are folded away when comparing turns, so make the turns differ in letters
        return "".join(chr(97 + (n * k) % 26) for k in range(1, 6))

    recs = [record(n, place=f"Place {n % 7}", feedback=f"Walked {word(n)} and then a long thing happened called {word(n + 3)}. " * 3,
                   seen=[f"Some text about {word(n + 5)} that is fairly long " * 3, f"More text {word(n + 9)}"],
                   extra={"knowledge": {"changes": [{"kind": "added", "name": f"e{n}", "new": "x" * 150}]}}) for n in range(1, 51)]
    stretch = Stretch(beats_of(recs))
    roomy = build_digest(stretch, 20000)
    assert roomy.level == 0
    tight = build_digest(stretch, 1200)
    assert tight.tokens <= 1200 and tight.level > 0
    tighter = build_digest(stretch, 500)
    assert tighter.tokens <= 600 and "left out to keep this short" in tighter.text
    assert "Turns 1 to 50 (50 turns)." in tighter.text  # the header survives


def test_the_story_prompt_has_the_rules_the_digest_and_only_the_latest_entries():
    stretch = Stretch(beats_of([record(n) for n in range(1, 4)]))
    digest = build_digest(stretch)
    older = [StoryEntry(1, 10, ["Town"], f"Entry {i}.", "t") for i in range(5)]
    system, user = build_story_prompt(stretch, digest, older, recent=2)
    assert system["role"] == "system" and system["content"] == STORY_RULES and user["role"] == "user"
    assert user["content"].count("- Turns 1 to 10: Entry") == 2 and "Entry 4." in user["content"] and "Entry 2." not in user["content"]
    assert digest.text in user["content"] and "only what the digest shows" in user["content"]
    assert "One to four plain sentences" in system["content"] and "third person" in system["content"]
    none = build_story_prompt(stretch, digest, [], recent=3)[1]["content"]
    assert "already written" not in none


# --------------------------------------------------------------------------
# The reply
# --------------------------------------------------------------------------


@pytest.mark.parametrize("raw, truncated, expected", [
    ("The player walked right.", False, "The player walked right."),
    ('"The player walked right."', False, "The player walked right."),
    ("```\nThe player walked\nright, twice.\n```", False, "The player walked right, twice."),
    ("Entry: The player walked right.", False, "The player walked right."),
    ("- The player walked right.", False, "The player walked right."),
    ("The player walked right. Then the player stopped and loo", True, "The player walked right."),
    ("The player walked right and then stopped and looked", True, "The player walked right and then stopped and looked…"),
    ("", False, None), ("   ", False, None), ('{"entry": "x"}', False, None), ("ok", False, None),
])
def test_clean_entry_text(raw, truncated, expected):
    text, reason = clean_entry_text(raw, truncated)
    assert text == expected and (reason is None) == (expected is not None)


def test_write_entry_retries_an_unusable_reply_once_and_logs_everything():
    answers = ["", "The player did something worth telling."]

    class Model:
        def __init__(self):
            self.calls = []

        def complete(self, messages, *, seed, schema=None, max_tokens=None):
            self.calls.append((list(messages), seed, max_tokens))
            return response(answers[len(self.calls) - 1])

    model = Model()
    stretch = Stretch(beats_of([record(n) for n in range(1, 4)]))
    out = write_entry(model, StoryConfig(max_tokens=222), stretch, [], seed_for=lambda a: 900 + a)
    assert out.entry is not None and out.entry.text == "The player did something worth telling." and out.entry.places == ["Town"]
    assert [c[1] for c in model.calls] == [900, 901] and model.calls[0][2] == 222
    assert "could not be used (empty)" in model.calls[1][0][-1]["content"] and model.calls[1][0][-2]["role"] == "assistant"
    info = out.info
    assert info["seeds"] == [900, 901] and info["prompt_tokens"] == 200 and info["completion_tokens"] == 40
    assert info["attempts"][0]["invalid_reason"] == "empty" and "=== SYSTEM ===" in info["prompt"] and info["latency_s"] == 1.0


def test_write_entry_reports_a_server_error_or_two_bad_replies_and_never_raises():
    stretch = Stretch(beats_of([record(1)]))

    class Down:
        def complete(self, *a, **k):
            raise ModelError("connection", "refused")

    out = write_entry(Down(), StoryConfig(), stretch, [], seed_for=lambda a: a)
    assert out.entry is None and out.failure == "model_error:connection" and out.info["latency_s"] is None

    class Broken:
        def complete(self, *a, **k):
            raise RuntimeError("boom")

    assert write_entry(Broken(), StoryConfig(), stretch, [], seed_for=lambda a: a).failure == "error:RuntimeError"

    class Mute:
        def complete(self, *a, **k):
            return response("")

    out = write_entry(Mute(), StoryConfig(), stretch, [], seed_for=lambda a: a)
    assert out.entry is None and out.failure == "empty" and out.info["raw"] == ""


# --------------------------------------------------------------------------
# Live: the story during a run
# --------------------------------------------------------------------------


def test_a_run_with_the_story_on_writes_entries_between_turns(tmp_path):
    events = []
    model = KeyedModel()
    result, game, trial = play(tmp_path, model, story={"enabled": True, "interval_turns": 6}, budget=11,
                               observer=lambda name, data: events.append((name, data)))
    assert result.end_reason == "budget" and result.story_entries == 2 and result.story_failures == 0
    entries = read_story(trial.path)
    assert [(e.first_turn, e.last_turn) for e in entries] == [(1, 6), (7, 11)]  # the last stretch is written at the end
    assert all(e.text == STORY_TEXT and e.places == ["Corridor"] and not e.carried for e in entries)
    md = (trial.path / STORY_FILE).read_text()
    assert md.index("## Turns 1 to 6") < md.index("## Turns 7 to 11") and STORY_TEXT in md
    line = json.loads((trial.path / STORY_DATA_FILE).read_text().splitlines()[0])
    assert line["kind"] == "entry" and line["call"]["prompt_tokens"] == 700 and line["call"]["completion_tokens"] == 40
    assert "=== SYSTEM ===" in line["call"]["prompt"] and "Turns 1 to 6" in line["call"]["prompt"]
    # the story's own seeds, never a play call's
    assert [c["seed"] for c in model.story_calls] == [call_seed(11, t, STORY_SEED_OFFSET) for t in (6, 11)]
    assert not {c["seed"] for c in model.story_calls} & {c["seed"] for c in model.play_calls}
    assert all(c["max_tokens"] == 300 for c in model.story_calls)
    # the second prompt shows the first entry, the first shows none
    assert "already written" not in model.story_calls[0]["messages"][1]["content"]
    assert STORY_TEXT in model.story_calls[1]["messages"][1]["content"]
    # what the observer was told, in order, between turns
    story_events = [(n, d["last_turn"]) for n, d in events if n in ("story_call", "story")]
    assert story_events == [("story_call", 6), ("story", 6), ("story_call", 11), ("story", 11)]
    names = [n for n, _ in events]
    assert names.index("turn_end") < names.index("story_call") < names.index("turn_start", names.index("story_call"))
    assert [d["entries"] for n, d in events if n == "story"] == [1, 2]
    assert next(d for n, d in events if n == "story")["text"] == STORY_TEXT


def test_a_short_tail_at_the_end_of_a_trial_is_left_out_of_the_story_but_kept_for_a_resume(tmp_path):
    model = KeyedModel()
    result, _, trial = play(tmp_path, model, story={"enabled": True, "interval_turns": 6}, budget=6 + MIN_FINAL_TURNS - 1)
    assert [(e.first_turn, e.last_turn) for e in read_story(trial.path)] == [(1, 6)]
    state = json.loads((trial.checkpoints_dir / ("latest.state" + STORY_SUFFIX)).read_text())
    assert [b["turn"] for b in state["open"]] == list(range(7, 6 + MIN_FINAL_TURNS))


def test_a_milestone_closes_a_stretch_and_the_pass_still_gets_its_entry(tmp_path):
    config = make_config(tmp_path, story={"enabled": True, "interval_turns": 50})
    game = CorridorGame(4)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    scenario = Scenario("corridor", "walk", tmp_path / "none.state", "reached_end", 30)
    # a model that only ever walks right reaches the end at turn 4
    always_right = KeyedModel()
    always_right.complete = lambda messages, *, seed, schema=None, max_tokens=None: (
        response(STORY_TEXT) if is_story(messages) else response(RIGHT))
    result = run_trial(config, game, always_right, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    assert result.passed and result.turns == 4 and result.story_entries == 1
    (entry,) = read_story(trial.path)
    assert (entry.first_turn, entry.last_turn) == (1, 4) and "reached_end" in entry.call["prompt"]


def test_with_the_story_off_nothing_is_written_and_no_call_is_made(tmp_path):
    model = KeyedModel()
    result, _, trial = play(tmp_path, model, budget=6)
    assert not model.story_calls and result.story_entries == 0
    assert not (trial.path / STORY_FILE).exists() and not (trial.path / STORY_DATA_FILE).exists()
    assert not list(trial.checkpoints_dir.glob("*" + STORY_SUFFIX))


def test_the_story_changes_nothing_in_play(tmp_path):
    """A model that answers every prompt the same way gets the same turns with the story on or off: the same
    prompts, replies, presses, frames and game state, the same seeds for the play calls and the same per-turn numbers."""
    def run_once(where, story):
        model = KeyedModel()
        result, game, trial = play(tmp_path / where, model, story=story, budget=20, length=60)
        records = [{k: v for k, v in r.to_json().items() if k != "time"} for r in read_trial(trial.path).records]
        frames = {p.name: p.read_bytes() for p in trial.frames_dir.iterdir()}
        return records, frames, game.x, [(c["seed"], json.dumps(c["messages"], default=str)) for c in model.play_calls], result

    on = run_once("on", {"enabled": True, "interval_turns": 4})
    off = run_once("off", None)
    assert on[0] == off[0] and on[1] == off[1] and on[2] == off[2] and on[3] == off[3]
    assert on[4].story_entries >= 4 and off[4].story_entries == 0
    assert (on[4].model_calls, on[4].invalid_replies, on[4].skipped_turns) == (off[4].model_calls, off[4].invalid_replies, off[4].skipped_turns)
    # the per-turn numbers hold the turn's own calls only; the story's tokens and time are in story.jsonl
    assert {r["prompt_tokens"] for r in on[0]} == {100} and {r["latency_s"] for r in on[0]} == {0.5}
    # (``prompt_sections`` names the prompt's parts, among them "history", which holds the letters "story")
    assert not any("story" in json.dumps({k: v for k, v in r["extra"].items() if k != "prompt_sections"}) for r in on[0])


def test_the_story_is_never_in_what_the_playing_model_sees(tmp_path):
    model = KeyedModel()
    play(tmp_path, model, story={"enabled": True, "interval_turns": 3}, budget=8)
    for call in model.play_calls:
        assert STORY_TEXT not in json.dumps(call["messages"], default=str)
        assert "story" not in call["messages"][0]["content"].lower()


def test_a_failed_story_call_is_logged_skipped_and_the_turns_go_into_the_next_entry(tmp_path):
    model = KeyedModel(story_failures=[ModelError("connection", "refused")])
    events = []
    result, game, trial = play(tmp_path, model, story={"enabled": True, "interval_turns": 4}, budget=13,
                               observer=lambda n, d: events.append((n, d)))
    assert result.end_reason == "budget" and result.turns == 13 and result.story_failures == 1 and result.story_entries == 2
    assert result.invalid_replies == 0 and result.skipped_turns == 0  # the play is untouched
    assert len(model.story_calls) == 3  # the first failed (no retry for a server error), the other two worked
    lines = [json.loads(l) for l in (trial.path / STORY_DATA_FILE).read_text().splitlines()]
    failed = [l for l in lines if l["kind"] == "failed"]
    assert len(failed) == 1 and failed[0]["reason"] == "model_error:connection" and (failed[0]["first_turn"], failed[0]["last_turn"]) == (1, 4)
    assert "Turns 1 to 4" in failed[0]["call"]["prompt"] and failed[0]["call"]["latency_s"] is None
    entries = read_story(trial.path)
    assert [(e.first_turn, e.last_turn) for e in entries] == [(1, 8), (9, 12)]  # it waited a whole interval, then covered both
    assert [(n, d["last_turn"], d["reason"]) for n, d in events if n == "story_failed"] == [("story_failed", 4, "model_error:connection")]
    assert read_trial(trial.path).trial["end_reason"] == "budget"


def test_two_failures_in_a_row_widen_the_stretch_until_a_call_works(tmp_path):
    model = KeyedModel(story_failures=[ModelError("connection", "refused"), ModelError("timeout", "slow")])
    result, _, trial = play(tmp_path, model, story={"enabled": True, "interval_turns": 4}, budget=13)
    assert result.story_failures == 2 and result.story_entries == 1
    (entry,) = read_story(trial.path)
    assert (entry.first_turn, entry.last_turn) == (1, 12)  # nothing is lost: one entry covers all twelve turns


def test_an_unusable_story_reply_twice_is_skipped_too(tmp_path):
    model = KeyedModel(story=lambda messages: "")
    result, _, trial = play(tmp_path, model, story={"enabled": True, "interval_turns": 5}, budget=10)
    assert result.end_reason == "budget" and result.story_entries == 0 and result.story_failures >= 2
    assert not (trial.path / STORY_FILE).exists()
    kinds = {json.loads(l)["kind"] for l in (trial.path / STORY_DATA_FILE).read_text().splitlines()}
    assert kinds == {"failed"}


def test_a_story_model_that_raises_anything_never_ends_the_trial(tmp_path):
    model = KeyedModel(story_failures=[RuntimeError("kaboom")])
    result, _, _ = play(tmp_path, model, story={"enabled": True, "interval_turns": 3}, budget=7)
    assert result.end_reason == "budget" and result.turns == 7 and result.story_failures == 1 and result.story_entries >= 1


def test_the_story_call_does_not_use_the_streaming_callback(tmp_path):
    seen = []

    class Streaming(KeyedModel):
        on_delta = staticmethod(lambda kind, text: seen.append((kind, text)))

        def complete(self, messages, **kw):
            if is_story(messages):
                assert self.on_delta is None  # a story is not the model's thought for a turn
            return super().complete(messages, **kw)

    model = Streaming()
    play(tmp_path, model, story={"enabled": True, "interval_turns": 3}, budget=4)
    assert model.story_calls and model.on_delta is not None  # put back afterwards


def test_a_stopped_trial_skips_the_final_call_but_keeps_the_open_turns_in_the_sidecar(tmp_path):
    model = KeyedModel()
    config = make_config(tmp_path, story={"enabled": True, "interval_turns": 50})
    game = CorridorGame(40)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    scenario = Scenario("corridor", "walk", tmp_path / "none.state", None, 30)
    stop = {"n": 0}

    def should_stop():
        stop["n"] += 1
        return stop["n"] > 7

    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None, should_stop=should_stop)
    assert result.end_reason == "stopped" and not model.story_calls
    state = json.loads((trial.checkpoints_dir / ("latest.state" + STORY_SUFFIX)).read_text())
    assert state["entries"] == [] and [b["turn"] for b in state["open"]] == list(range(1, result.turns + 1))


def test_the_checkpoints_carry_the_story_sidecar(tmp_path):
    model = KeyedModel()
    _, _, trial = play(tmp_path, model, story={"enabled": True, "interval_turns": 3}, budget=9, checkpoint_interval=3)
    state = json.loads(trial.checkpoint_path(turn=6).with_name("turn_000006.state" + STORY_SUFFIX).read_text())
    assert [(e["first_turn"], e["last_turn"]) for e in state["entries"]] == [(1, 3), (4, 6)] and state["open"] == []
    assert "call" not in state["entries"][0] or "prompt" not in state["entries"][0]["call"]  # no prompts in a sidecar


# --------------------------------------------------------------------------
# Resuming: the story comes along
# --------------------------------------------------------------------------


def chain_config(tmp_path, *, story=True, interval=3):
    return parse_config({"run": {"runs_dir": str(tmp_path / "runs"), "scenario": "c1_walk", "trials": 1, "base_seed": 100,
                                 "checkpoint_interval": 2},
                         "help": {"notes": False, "knowledge_base": False, "reflection": False},
                         "story": {"enabled": story, "interval_turns": interval}}, base_dir=tmp_path)


def first_run(tmp_path, *, story=True, budget=5):
    return run_scenario(chain_config(tmp_path, story=story), Factory(length=30), KeyedModel(), budget_turns=budget, check_model=False)


def resume_chain(tmp_path, source, *, fresh=False, budget=4, story=True):
    config = chain_config(tmp_path, story=story)
    model = KeyedModel()
    cp = resolve_source(source, config.run.saves_dir)
    lines = []
    outcome = resume_run(config, Factory(length=30), model, cp, fresh_memory=fresh, budget_turns=budget, report=lines.append,
                         check_model=False)
    return outcome, model, lines


def test_a_resumed_run_continues_the_story_so_far(tmp_path):
    source = first_run(tmp_path)  # turns 1 to 5: an entry for 1-3, turns 4 and 5 still open
    assert [(e.first_turn, e.last_turn) for e in read_story(source.run_dir / "trial_1")] == [(1, 3)]
    outcome, model, lines = resume_chain(tmp_path, source.run_dir)
    trial = outcome.run_dir / "trial_1"
    entries = read_story(trial)
    assert [(e.first_turn, e.last_turn, e.carried) for e in entries] == [(1, 3, True), (4, 6, False), (7, 9, False)]
    assert "the story so far is carried over (1 entries)" in " ".join(lines)
    # the turns the earlier run had not written up yet (4 and 5) are in the first new entry's digest
    assert "Turns 4 to 6 (3 turns)" in model.story_calls[0]["messages"][1]["content"]
    assert "Turns 1 to 3" in model.story_calls[0]["messages"][1]["content"]  # shown as an earlier entry
    md = (trial / STORY_FILE).read_text()
    assert md.index("Turns 1 to 3") < md.index("Turns 4 to 6") and "from an earlier run" in md
    meta = json.loads((outcome.run_dir / "run.json").read_text())["resumed_from"]
    assert meta["memory_carried"]["story"] is True
    # and the earlier story is not changed
    assert [(e.first_turn, e.last_turn) for e in read_story(source.run_dir / "trial_1")] == [(1, 3)]


def test_a_fresh_memory_resume_starts_the_story_empty(tmp_path):
    source = first_run(tmp_path)
    outcome, model, lines = resume_chain(tmp_path, source.run_dir, fresh=True)
    entries = read_story(outcome.run_dir / "trial_1")
    assert [(e.first_turn, e.last_turn, e.carried) for e in entries] == [(6, 8, False)]
    assert "Turns 1 to 3" not in model.story_calls[0]["messages"][1]["content"]
    assert not any("story" in line for line in lines)


def test_a_resume_from_a_run_without_a_story_starts_empty_and_says_so(tmp_path):
    source = first_run(tmp_path, story=False)
    outcome, model, lines = resume_chain(tmp_path, source.run_dir)
    assert [(e.first_turn, e.last_turn, e.carried) for e in read_story(outcome.run_dir / "trial_1")] == [(6, 8, False)]
    assert any("the save holds no story" in line for line in lines)


# --------------------------------------------------------------------------
# From the log: the chain, the command line
# --------------------------------------------------------------------------


def chain_of_three(tmp_path):
    """Three runs of one game: 1-5, 6-9 (resumed from the first), 10-12 (resumed from the second), no story kept."""
    first = first_run(tmp_path, story=False, budget=5)
    second, _, _ = resume_chain(tmp_path, first.run_dir, story=False, budget=4)
    third, _, _ = resume_chain(tmp_path, second.run_dir, story=False, budget=3)
    return first, second, third


def test_the_chain_follows_resumed_from_back_through_earlier_runs(tmp_path):
    first, second, third = chain_of_three(tmp_path)
    chain, notes = follow_chain(third.run_dir / "trial_1")
    assert [p.parent.name for p, _ in chain] == [first.run_dir.name, second.run_dir.name, third.run_dir.name]
    assert [limit for _, limit in chain] == [5, 9, None] and notes == []
    beats, notes, meta = collect_beats(third.run_dir / "trial_1")
    assert [b.turn for b in beats] == list(range(1, 13)) and meta["finished"] and meta["seed"] == 101


def test_the_chain_stops_with_a_note_when_an_earlier_run_is_gone(tmp_path):
    first, second, third = chain_of_three(tmp_path)
    import shutil

    shutil.rmtree(first.run_dir)
    beats, notes, _ = collect_beats(third.run_dir / "trial_1")
    assert [b.turn for b in beats] == list(range(6, 13))
    assert any("is gone; the story starts at turn 6" in n for n in notes)


def test_only_the_turns_up_to_the_save_count_from_an_earlier_run(tmp_path):
    first = first_run(tmp_path, story=False, budget=8)
    config = chain_config(tmp_path, story=False)
    cp = resolve_source(first.run_dir / "trial_1" / "checkpoints" / "turn_000004.state", config.run.saves_dir)
    second = resume_run(config, Factory(length=30), KeyedModel(), cp, budget_turns=3, check_model=False)
    beats, _, _ = collect_beats(second.run_dir / "trial_1")
    assert [b.turn for b in beats] == [1, 2, 3, 4, 5, 6, 7]  # not the first run's turns 5 to 8, which the game forgot


def story_main(argv, model=None):
    return main(["story", *map(str, argv)], model_factory=(lambda cfg: model) if model is not None else None)


def write_cli_config(tmp_path, interval=4):
    path = tmp_path / "story.toml"
    path.write_text(f"[story]\ninterval_turns = {interval}\nmax_tokens = 100\n[run]\nruns_dir = \"{tmp_path / 'runs'}\"\n", encoding="utf-8")
    return path


def test_the_story_command_prints_what_the_run_wrote_and_says_when_there_is_none(tmp_path, capsys):
    result, _, trial = play(tmp_path, KeyedModel(), story={"enabled": True, "interval_turns": 5}, budget=6)
    assert story_main([trial.path]) == 0
    out = capsys.readouterr().out
    assert "## Turns 1 to 5" in out and STORY_TEXT in out and "Turns 6" not in out  # the 1-turn tail is left out
    assert story_main([trial.path.parent]) == 0  # a run folder with one trial
    assert STORY_TEXT in capsys.readouterr().out
    plain, _, trial2 = play(tmp_path / "b", KeyedModel(), budget=3)
    assert story_main([trial2.path]) == 0
    captured = capsys.readouterr()
    assert captured.out == "" and "no story was written" in captured.err and "--rebuild" in captured.err


def test_digest_only_prints_the_digests_and_calls_no_model(tmp_path, capsys):
    _, _, trial = play(tmp_path, KeyedModel(), budget=13)
    model = KeyedModel()
    assert story_main([trial.path, "--digest-only", "--interval", "4"], model) == 0
    out = capsys.readouterr().out
    assert out.count("===== turns") == 3 and "===== turns 1 to 4: about" in out and "===== turns 9 to 12" in out
    assert "Where the turns went: Corridor" in out and "What happened:" in out and not model.story_calls
    assert story_main([trial.path, "--digest-only", "--prompts", "--interval", "5"]) == 0
    prompts = capsys.readouterr().out
    assert "=== SYSTEM ===" in prompts and "=== USER ===" in prompts and "## The stretch to write about: turns 1 to 5" in prompts


def test_rebuild_writes_the_story_from_the_log_with_the_model_in_the_config(tmp_path, capsys):
    _, _, trial = play(tmp_path, KeyedModel(), budget=13)
    model = KeyedModel(story=lambda messages: "The player walked along the corridor for a while.")
    cfg = write_cli_config(tmp_path, interval=4)
    assert story_main([trial.path, "--rebuild", cfg], model) == 0
    captured = capsys.readouterr()
    assert captured.out.count("## Turns") == 3 and "The player walked along the corridor for a while." in captured.out
    assert [c["seed"] for c in model.story_calls] == [call_seed(11, t, STORY_SEED_OFFSET) for t in (4, 8, 12)]
    assert all(c["max_tokens"] == 100 for c in model.story_calls)
    assert "Turns 1 to 4" in model.story_calls[0]["messages"][1]["content"]
    assert "Turns 1 to 4:" in model.story_calls[1]["messages"][1]["content"]  # the second sees the first entry
    assert not (trial.path / STORY_FILE).exists()  # nothing written into the run by default


def test_rebuild_out_and_write(tmp_path, capsys):
    _, _, trial = play(tmp_path, KeyedModel(), budget=8)
    cfg = write_cli_config(tmp_path, interval=4)
    out = tmp_path / "elsewhere"
    assert story_main([trial.path, "--rebuild", cfg, "--out", out], KeyedModel()) == 0
    assert [(e.first_turn, e.last_turn) for e in read_story(out)] == [(1, 4), (5, 8)]
    assert (out / STORY_FILE).read_text().count("## Turns") == 2 and not (trial.path / STORY_FILE).exists()
    assert story_main([trial.path, "--rebuild", cfg, "--write"], KeyedModel()) == 0
    assert len(read_story(trial.path)) == 2
    assert story_main([trial.path, "--rebuild", cfg, "--write"], KeyedModel("A different story, told again.")) == 0
    assert read_story(trial.path)[0].text == "A different story, told again."
    assert (trial.path / "story.old-1.md").exists() and (trial.path / "story.old-1.jsonl").exists()  # the first was kept aside
    capsys.readouterr()


def test_rebuild_reports_a_model_that_never_answers(tmp_path, capsys):
    _, _, trial = play(tmp_path, KeyedModel(), budget=6)
    cfg = write_cli_config(tmp_path)
    model = KeyedModel(story_failures=[ModelError("connection", "refused")] * 10)
    assert story_main([trial.path, "--rebuild", cfg, "--write"], model) == 5
    assert "no usable entry" in capsys.readouterr().err


def test_rebuild_follows_a_resumed_chain_into_one_story(tmp_path, capsys):
    first, second, third = chain_of_three(tmp_path)
    cfg = write_cli_config(tmp_path, interval=4)
    model = KeyedModel(story=lambda m: "The player kept walking along the corridor.")
    assert story_main([third.run_dir / "trial_1", "--rebuild", cfg, "--out", tmp_path / "chain"], model) == 0
    entries = read_story(tmp_path / "chain")
    assert [(e.first_turn, e.last_turn) for e in entries] == [(1, 4), (5, 8), (9, 12)]  # one story across three runs
    assert "Turns 1 to 4" in model.story_calls[1]["messages"][1]["content"]


def test_story_without_rebuild_reads_the_whole_chain_when_each_run_kept_its_part(tmp_path, capsys):
    source = first_run(tmp_path)
    outcome, _, _ = resume_chain(tmp_path, source.run_dir)
    entries = read_story_chain(outcome.run_dir / "trial_1")
    assert [(e.first_turn, e.last_turn) for e in entries] == [(1, 3), (4, 6), (7, 9)]  # the carried entry is shown once
    assert story_main([outcome.run_dir / "trial_1"]) == 0
    assert capsys.readouterr().out.count("## Turns 1 to 3") == 1


def test_story_command_usage_errors(tmp_path, capsys):
    _, _, trial = play(tmp_path, KeyedModel(), budget=3)
    cfg = write_cli_config(tmp_path)
    assert story_main([trial.path, "--out", tmp_path / "x"]) == 2
    assert story_main([trial.path, "--prompts"]) == 2
    assert story_main([trial.path, "--rebuild", cfg, "--out", tmp_path / "x", "--write"], KeyedModel()) == 2
    assert story_main([trial.path, "--digest-only", "--interval", "0"]) == 2
    assert story_main([tmp_path / "nothing-here"]) == 2
    err = capsys.readouterr().err
    assert "--out and --write need --rebuild" in err and "--prompts needs --digest-only" in err


def test_run_story_flag_turns_the_switch_on_and_prints_where_the_story_is(tmp_path, capsys):
    from tests.test_cli import write_config
    from tests.test_runner import Game

    cfg = write_config(tmp_path)
    model = KeyedModel()
    code = main(["run", str(cfg), "--budget", "6", "--story", "--scenario", "open_run"],
                adapter_factory=lambda config: Game(30), model_factory=lambda cfg: model)
    out = capsys.readouterr().out
    assert code == 0 and "Story: " in out and [l for l in out.splitlines() if l.startswith("Story: ")][-1].endswith("story.md") and out.strip().splitlines()[-1].startswith("To continue: ")
    stories = list((tmp_path / "runs").glob("*/trial_1/story.md"))
    assert len(stories) == 1 and STORY_TEXT in stories[0].read_text()
    resolved = next((tmp_path / "runs").glob("*/config.toml")).read_text()
    assert "[story]" in resolved and "enabled = true" in resolved


def test_the_config_section_is_validated_and_defaults_are_off():
    assert parse_config({}).story == StoryConfig() and not StoryConfig().enabled
    assert (StoryConfig().interval_turns, StoryConfig().max_tokens) == (50, 300)
    for bad in ({"interval_turns": 0}, {"max_tokens": 3}, {"enabled": "yes"}, {"nope": 1}):
        with pytest.raises(Exception):
            parse_config({"story": bad})
