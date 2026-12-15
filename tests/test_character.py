"""WP8.21: the character sheet the model writes itself (help switch ``character``): config, the sheet call,
the prompt sections, the loop (written once, retried once, missing tolerated, carried by checkpoints and
resumes, rewritten by a reflection, never by a turn), play that does not change with the switch, the story
prompt, and the watch window and viewer off-screen. A fake game and scripted models only."""
from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path

import pytest

from harness.core.character import (
    CHARACTER_FILE,
    CHARACTER_SEED_OFFSET,
    build_sheet_prompt,
    clean_sheet_reply,
    sheet_prompt_text,
    write_sheet,
)
from harness.core.config import (
    HELP_SWITCHES,
    OPT_IN_SWITCHES,
    PRESETS,
    CharacterConfig,
    Config,
    ConfigError,
    HelpConfig,
    parse_config,
    to_toml,
)
from harness.core.interfaces import Scenario
from harness.core.loop import COMMENT_MISSING, REFLECTION_SEED_OFFSET, call_seed, run_trial
from harness.core.memory import KnowledgeBase, cut_sheet, estimate_tokens
from harness.core.model_client import ModelError, ModelResponse
from harness.core.prompt import (
    CHARACTER_LINE,
    CHARACTER_NONE,
    REFLECTION_TASK_CHARACTER,
    ReflectionReason,
    build_reflection_prompt,
    rules_text,
)
from harness.core.reply import CHARACTER_IN_TURN, parse_reflection, parse_reply, reflection_schema, reply_schema
from harness.core.runlog import RunLog, read_trial
from harness.core.runner import resume_run, run_scenario
from harness.core.saves import resolve_source
from harness.core.story import STORY_CHARACTER, Stretch, build_digest, build_story_prompt
from tests.test_loop import CorridorGame
from tests.test_prompt import ADAPTER_TEXT, build, check_snapshot, observation
from tests.test_resume import Factory

SHEET = """Traits: bold, curious, outgoing; keeps fighting when things go badly
Likes: fiery creatures, bright red designs, tall grass and caves
Dislikes: anything that stings; long waits
Backstory: A kid from a quiet seaside town who grew up reading about faraway places. Plays to see everything once.
Voice: Loud and cheerful, full of exclamations. "Ha! Another door! Let's see what is behind it!\""""

SHEET_2 = """Traits: still bold, but more careful after that loss; curious; outgoing
Likes: fiery creatures, my first partner, tall grass
Dislikes: anything that stings
Backstory: A kid from a quiet seaside town. Lost a fight and learned to heal first.
Voice: Loud and cheerful, a little wiser. "Heal first, then charge!\""""

COMMENT = "Ha! A corridor! Let's see where it goes!"


def body(comment=COMMENT, actions=None, **fields):
    obj = {"comment": comment, "reasoning": "go", "actions": actions or [{"button": "RIGHT"}]}
    if comment is None:
        del obj["comment"]
    obj.update(fields)
    return json.dumps(obj)


def response(text, **over):
    fields = dict(text=text, thinking="", thinking_source="none", truncated=False, finish_reason="stop",
                  prompt_tokens=100, completion_tokens=20, cached_tokens=None, server_timings=None,
                  latency_s=0.5, attempts=1, raw="{}")
    fields.update(over)
    return ModelResponse(**fields)


def is_sheet_call(messages) -> bool:
    return str(messages[0]["content"]).startswith("You are about to play a video game")


def is_reflection(messages) -> bool:
    return "The game is paused now" in str(messages[0]["content"])


class CharacterModel:
    """Sheet calls, reflections and turns each follow their own script (an item is a reply text, a
    ModelError to raise, or a dict of ModelResponse overrides); the last item repeats."""

    def __init__(self, turns=(None,), sheets=(SHEET,), reflections=('{"reasoning": "nothing new"}',)):
        self.scripts = {"turn": list(turns), "sheet": list(sheets), "reflection": list(reflections)}
        self.calls: list[dict] = []

    def complete(self, messages, *, seed, schema=None, max_tokens=None, **kwargs):
        kind = "sheet" if is_sheet_call(messages) else "reflection" if is_reflection(messages) else "turn"
        n = sum(1 for c in self.calls if c["kind"] == kind)
        self.calls.append({"kind": kind, "seed": seed, "messages": messages, "max_tokens": max_tokens, "schema": schema})
        script = self.scripts[kind]
        item = script[min(n, len(script) - 1)]
        if item is None:
            item = body()
        if isinstance(item, Exception):
            raise item
        return response(item) if isinstance(item, str) else response(**{"text": "", **item})

    def of(self, kind):
        return [c for c in self.calls if c["kind"] == kind]


def user_text(call) -> str:
    content = call["messages"][1]["content"]
    return content if isinstance(content, str) else "\n".join(p.get("text", "") for p in content if p.get("type") == "text")


HELP_ON = {"notes": False, "knowledge_base": True, "commentary": True, "character": True}


def config(tmp_path, *, on=True, reflection=False, extra_help=None, **sections):
    help_ = {**HELP_ON, "character": on, "reflection": reflection, **(extra_help or {})}
    # Most tests send a comment every turn to test other things: [character] min_gap (WP8.23) is off for them and
    # tested on its own in tests/test_comment_moments.py.
    sections["character"] = {"min_gap": 0, **sections.get("character", {})}
    data ={"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 4}, "help": help_, **sections}
    return parse_config(data, base_dir=tmp_path)


def play(tmp_path, model, *, budget=4, game=None, observer=None, **kw):
    cfg = config(tmp_path, **kw)
    game = game or CorridorGame(20)
    trial = RunLog(cfg).trial(1, seed=11, idle_frames=30)
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, budget)
    result = run_trial(cfg, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None, observer=observer)
    return result, game, trial


def records(trial):
    return read_trial(trial.turns_path.parent).records


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------


def test_the_switch_is_opt_in_in_no_preset_and_needs_commentary_and_the_knowledge_base():
    assert "character" in HELP_SWITCHES and "character" in OPT_IN_SWITCHES
    assert all(not preset["character"] for preset in PRESETS.values())
    assert HelpConfig(preset="full", notes=False, knowledge_base=True, commentary=True, character=True).character
    for missing in ({"commentary": False}, {"knowledge_base": False, "notes": True}):
        with pytest.raises(ConfigError, match="character"):
            HelpConfig(**{"preset": "full", "notes": False, "knowledge_base": True, "commentary": True,
                          "character": True, **missing})


def test_the_character_section_has_defaults_and_is_validated(tmp_path):
    c = CharacterConfig()
    assert (c.sheet_tokens, c.voice, c.presets, c.backstory, c.comment_tokens, c.max_tokens) == (200, "", (), True, 80, 500)
    with pytest.raises(ConfigError, match="character.voice"):
        CharacterConfig(voice="two\nlines")
    with pytest.raises(ConfigError, match="character.presets"):
        CharacterConfig(presets=["fine", ""])
    with pytest.raises(ConfigError, match="character.presets"):
        CharacterConfig(presets=[f"outline {i}" for i in range(9)])
    with pytest.raises(ConfigError, match="character.sheet_tokens"):
        CharacterConfig(sheet_tokens=10)
    with pytest.raises(ConfigError):
        parse_config({"character": {"voise": "x"}})  # a misspelt key is an error
    # a voice or presets with the switch off is an error, like tips without their switch
    with pytest.raises(ConfigError, match="help.character is off"):
        parse_config({"character": {"voice": "A pirate."}})
    cfg = config(tmp_path, character={"voice": "A pirate.", "presets": ["A naturalist."]})
    assert cfg.character.voice == "A pirate." and cfg.character.presets == ("A naturalist.",)
    path = tmp_path / "c.toml"
    path.write_text(to_toml(cfg))
    from harness.core.config import load_config
    assert load_config(path).character == cfg.character  # written and read back the same


def test_the_shipped_character_configs_load_with_no_voice_and_no_presets():
    root = Path(__file__).resolve().parent.parent / "configs"
    from harness.core.config import load_config
    for name in ("character_12b.toml", "openrouter_haiku55_character.toml"):
        cfg = load_config(root / name)
        assert cfg.help.character and cfg.help.commentary and cfg.help.knowledge_base and cfg.help.reflection
        assert cfg.character.voice == "" and cfg.character.presets == ()


# --------------------------------------------------------------------------
# The sheet call's prompt and reply
# --------------------------------------------------------------------------


def test_snapshot_the_sheet_prompt_alone():
    messages = build_sheet_prompt(CharacterConfig())
    assert isinstance(messages[1]["content"], str)
    check_snapshot("character_sheet_prompt", sheet_prompt_text(messages))


def test_snapshot_the_sheet_prompt_with_a_voice_presets_and_the_picture():
    cfg = CharacterConfig(voice="A cheerful old sailor who calls every creature 'matey'.",
                          presets=["A cautious naturalist.", "A loud, reckless show-off.", "A shy collector."],
                          backstory=False)
    messages = build_sheet_prompt(cfg, b"\x89PNG fake")
    kinds = [p["type"] for p in messages[1]["content"]]
    assert kinds == ["text", "image_url", "text"]
    text = sheet_prompt_text(messages)
    assert "Backstory" not in text and "[image: the game as it looks now]" in text
    check_snapshot("character_sheet_prompt_voice", text)


@pytest.mark.parametrize("raw, truncated, ok, reason", [
    (SHEET, False, True, None),
    ("```\n" + SHEET + "\n```", False, True, None),
    ("**Character sheet**\n" + SHEET, False, True, None),
    (json.dumps({"traits": "bold, curious and outgoing", "likes": ["fire", "caves"], "voice": "Loud and cheerful, with jokes."}),
     False, True, None),
    (json.dumps({"character": {"traits": "bold, curious and outgoing", "voice": "Loud and cheerful, with many jokes."}}),
     False, True, None),
    ("", False, False, "empty"),
    ("Traits: bold.", False, False, "too_short"),
    (SHEET, True, True, None),  # the last, cut line is dropped
    ("Traits: bold, curious and outgoing, likes everything", True, False, "truncated"),
])
def test_a_sheet_reply_is_cleaned_or_refused(raw, truncated, ok, reason):
    sheet, why = clean_sheet_reply(raw, truncated)
    assert (sheet is not None, why) == (ok, reason)
    if ok:
        assert "```" not in sheet and "**" not in sheet and not sheet.lower().startswith("character sheet")
    if ok and truncated:
        assert not sheet.splitlines()[-1].startswith("Voice")


def test_a_long_sheet_is_cut_to_the_cap_and_keeps_every_part():
    long = SHEET.replace("Plays to see everything once.", "Plays to see everything once. " * 20)
    kept, cut = cut_sheet(long, 150)
    assert cut and estimate_tokens(kept) <= 150
    assert [line.split(":")[0] for line in kept.splitlines()] == ["Traits", "Likes", "Dislikes", "Backstory", "Voice"]
    assert cut_sheet(SHEET, 150) == (SHEET, False)


def test_write_sheet_retries_once_and_never_raises():
    model = CharacterModel(sheets=["ok", SHEET])
    outcome = write_sheet(model, CharacterConfig(), seed_for=lambda a: 1000 + a)
    assert outcome.sheet == SHEET and outcome.failure is None
    assert [c["seed"] for c in model.calls] == [1000, 1001] and outcome.info["attempts"][0]["invalid_reason"] == "too_short"
    assert "That could not be used (too_short)" in model.calls[1]["messages"][-1]["content"]
    assert all(c["max_tokens"] == 500 for c in model.calls)
    two_bad = write_sheet(CharacterModel(sheets=["", "no"]), CharacterConfig(), seed_for=lambda a: a)
    assert two_bad.sheet is None and two_bad.failure == "too_short"
    down = write_sheet(CharacterModel(sheets=[ModelError("connection", "refused")]), CharacterConfig(), seed_for=lambda a: a)
    assert down.sheet is None and down.failure == "model_error:connection" and len(down.info["seeds"]) == 1

    class Broken:
        def complete(self, *a, **k):
            raise RuntimeError("boom")
    assert write_sheet(Broken(), CharacterConfig(), seed_for=lambda a: a).failure == "error:RuntimeError"


# --------------------------------------------------------------------------
# The prompt
# --------------------------------------------------------------------------


def prompt_config(**switches):
    return Config(help=HelpConfig(preset="baseline", notes=False, knowledge_base=True, commentary=True, **switches))


def sheet_kb() -> KnowledgeBase:
    kb = KnowledgeBase()
    kb.apply(["see the town"], [], 1)
    kb.set_character(SHEET, 1, 150)
    return kb


def test_snapshot_a_turn_with_a_character(tmp_path):
    prompt = build(prompt_config(character=True), tmp_path, knowledge=sheet_kb())
    names = [name for name, _ in prompt.sections]
    assert names.index("character") == 1  # first in the user message (rules are 0)
    section = dict(prompt.sections)["character"]
    assert section == f"## Your character\n{SHEET}\n{CHARACTER_LINE}"
    system = prompt.messages[0]["content"]
    assert '"comment": one or two sentences in your character\'s voice' in system   # WP8.23: a rule
    assert "Write a comment only on a turn when" in system and 'On every other turn leave "comment" out' in system
    assert 'shown in your recent turns after "You said"' in system   # [character] comments_in_history
    check_snapshot("character_turn", prompt.text)


def test_the_character_comes_right_after_the_tips(tmp_path):
    cfg = Config(help=HelpConfig(preset="baseline", notes=False, knowledge_base=True, commentary=True, character=True,
                                 tips=True),
                 prompt=dataclasses.replace(Config().prompt, tips=("Talk to everyone.",)))
    names = [name for name, _ in build(cfg, tmp_path, knowledge=sheet_kb()).sections]
    assert names[1:3] == ["tips", "character"]


def test_with_the_switch_off_the_prompt_is_what_it_was(tmp_path):
    kb = sheet_kb()
    off = build(prompt_config(), tmp_path, knowledge=kb)
    plain = KnowledgeBase()
    plain.apply(["see the town"], [], 1)
    assert off.text == build(prompt_config(), tmp_path, knowledge=plain).text
    assert "Your character" not in off.text and "character's voice" not in off.text
    assert rules_text(False, ADAPTER_TEXT, knowledge=True, commentary=True) == rules_text(
        False, ADAPTER_TEXT, knowledge=True, commentary=True, character=False)


def test_a_trial_without_a_sheet_says_so(tmp_path):
    kb = KnowledgeBase()
    section = dict(build(prompt_config(character=True), tmp_path, knowledge=kb).sections)["character"]
    assert section == f"## Your character\n{CHARACTER_NONE}"


def test_snapshot_the_reflection_with_a_character(tmp_path):
    cfg = Config(help=HelpConfig(preset="baseline", notes=False, knowledge_base=True, commentary=True, reflection=True,
                                 character=True))
    prompt = build_reflection_prompt(cfg, ADAPTER_TEXT, observation(), sheet_kb(), [], ReflectionReason(event="a battle ended"), turn=9)
    text = prompt.text
    assert f"## Your character\n{SHEET}" in text and text.rstrip().endswith(REFLECTION_TASK_CHARACTER.strip())
    assert '- "character": optional. Your whole character sheet, rewritten' in prompt.messages[0]["content"]
    check_snapshot("character_reflection", text)
    off = Config(help=HelpConfig(preset="baseline", notes=False, knowledge_base=True, commentary=True, reflection=True))
    plain = build_reflection_prompt(off, ADAPTER_TEXT, observation(), sheet_kb(), [], ReflectionReason(event="a battle ended"), turn=9)
    assert "character" not in plain.text.lower()


# --------------------------------------------------------------------------
# Replies
# --------------------------------------------------------------------------


def test_a_turn_reply_may_not_change_the_character_but_keeps_its_presses():
    parsed = parse_reply(body(character="Traits: shy"), knowledge=True, commentary=True, character=True)
    assert parsed.character_problem == CHARACTER_IN_TURN and len(parsed.presses) == 1
    from harness.core.reply import InvalidReply
    with pytest.raises(InvalidReply):   # with the switch off it is an unknown field, as before
        parse_reply(body(character="Traits: shy"), knowledge=True, commentary=True)


def test_a_reflection_may_send_the_whole_sheet():
    parsed = parse_reflection(json.dumps({"reasoning": "I lost.", "character": SHEET_2}), character=True)
    assert parsed.character == SHEET_2 and parsed.character_problem is None
    as_object = parse_reflection(json.dumps({"reasoning": "r", "character": {"traits": "careful now", "voice": "quiet"}}),
                                 character=True)
    assert as_object.character == "Traits: careful now\nVoice: quiet"
    bad = parse_reflection(json.dumps({"reasoning": "r", "character": 5}), character=True)
    assert bad.character is None and "could not be used" in bad.character_problem


def test_the_schemas_list_the_comment_and_offer_the_sheet_to_reflections():
    schema = reply_schema(knowledge=True, commentary=True, character=True)
    assert "comment" not in schema["required"] and "comment" in schema["properties"]
    # written once the actions are chosen (WP8.66): right after "actions"
    assert list(schema["properties"])[:3] == ["reasoning", "actions", "comment"]
    assert "comment" not in reply_schema(knowledge=True, commentary=True)["required"]
    assert "character" in reflection_schema(character=True)["properties"]
    assert "character" not in reflection_schema()["properties"]


# --------------------------------------------------------------------------
# The loop
# --------------------------------------------------------------------------


def test_the_sheet_is_written_once_before_the_first_turn_and_logged(tmp_path):
    events = []
    model = CharacterModel()
    result, _, trial = play(tmp_path, model, budget=4, observer=lambda n, d: events.append((n, d)))
    assert result.end_reason == "budget"
    assert [c["kind"] for c in model.calls] == ["sheet", "turn", "turn", "turn", "turn"]
    sheet_call = model.of("sheet")[0]
    assert sheet_call["seed"] == call_seed(11, 1, CHARACTER_SEED_OFFSET) and sheet_call["max_tokens"] == 500
    assert [p["type"] for p in sheet_call["messages"][1]["content"]] == ["text", "image_url", "text"]  # the screenshot switch is on
    play_seeds = {c["seed"] for c in model.of("turn")}
    assert sheet_call["seed"] not in play_seeds
    # the sheet in every prompt, in the knowledge base, in the log
    for call in model.of("turn"):
        assert f"## Your character\n{SHEET}" in user_text(call)
    kb = json.loads(trial.knowledge_path.read_text())
    assert kb["character"] == {"text": SHEET, "turn": 1, "by": "start", "place": "Corridor"}
    lines = [json.loads(x) for x in (trial.path / CHARACTER_FILE).read_text().splitlines()]
    assert len(lines) == 1 and lines[0]["kind"] == "sheet" and lines[0]["written"] and lines[0]["raw"] == SHEET
    assert "=== SYSTEM ===" in lines[0]["prompt"] and "[image: the game as it looks now]" in lines[0]["prompt"]
    recs = records(trial)
    info = recs[0].extra["character_sheet"]
    assert info["text"] == SHEET and info["seeds"] == [call_seed(11, 1, CHARACTER_SEED_OFFSET)] and info["prompt"] == lines[0]["prompt"]
    assert recs[0].extra["knowledge"]["changes"][0]["kind"] == "character"
    assert all("character_sheet" not in r.extra for r in recs[1:])
    # the observer: the call and the sheet, before the first turn starts
    names = [n for n, _ in events]
    assert names.index("character_call") < names.index("character") < names.index("turn_start")
    sheet_event = dict(events)["character"]
    assert sheet_event["text"] == SHEET and sheet_event["by"] == "start" and sheet_event["old"] is None
    assert dict(events)["turn_start"]["knowledge"]["character"] == SHEET
    # the per-turn numbers hold the turn's own calls only
    assert {r.prompt_tokens for r in recs} == {100}


def test_a_sheet_reply_that_cannot_be_used_is_asked_for_once_more(tmp_path):
    model = CharacterModel(sheets=["ok", SHEET])
    _, _, trial = play(tmp_path, model, budget=2)
    assert [c["seed"] for c in model.of("sheet")] == [call_seed(11, 1, CHARACTER_SEED_OFFSET + a) for a in (0, 1)]
    info = records(trial)[0].extra["character_sheet"]
    assert info["written"] and len(info["attempts"]) == 1


@pytest.mark.parametrize("sheets", [["no", "no"], [ModelError("connection", "refused")]])
def test_a_missing_sheet_never_stops_the_trial_and_is_not_asked_for_again(tmp_path, sheets):
    events = []
    model = CharacterModel(sheets=sheets)
    result, game, trial = play(tmp_path, model, budget=3, observer=lambda n, d: events.append((n, d)))
    assert result.end_reason == "budget" and game.x == 3
    assert len(model.of("sheet")) == (2 if isinstance(sheets[0], str) else 1)
    assert all(CHARACTER_NONE in user_text(c) for c in model.of("turn"))
    assert not trial.knowledge_path.exists() or "character" not in json.loads(trial.knowledge_path.read_text())
    assert "character_failed" in [n for n, _ in events] and "character" not in [n for n, _ in events]
    info = records(trial)[0].extra["character_sheet"]
    assert not info["written"] and info["failure"]


def test_a_reflection_may_rewrite_the_sheet_and_the_change_is_logged(tmp_path):
    class Game(CorridorGame):
        def act(self, presses, *, auto_advance_text=False):
            result = super().act(presses, auto_advance_text=auto_advance_text)
            return dataclasses.replace(result, reflect="you lost a battle") if self.x == 2 else result

    events = []
    rewrite = json.dumps({"reasoning": "I lost and learned.", "character": SHEET_2})
    model = CharacterModel(reflections=[rewrite])
    _, _, trial = play(tmp_path, model, budget=4, reflection=True, game=Game(20),
                       observer=lambda n, d: events.append((n, d)))
    refl = model.of("reflection")[0]
    assert f"## Your character\n{SHEET}" in user_text(refl) and REFLECTION_TASK_CHARACTER.strip() in user_text(refl)
    assert refl["seed"] == call_seed(11, 2, REFLECTION_SEED_OFFSET)
    later = model.of("turn")[2:]
    assert later and all(f"## Your character\n{SHEET_2}" in user_text(c) for c in later)
    recs = records(trial)
    changes = [c for c in recs[1].extra["reflection"]["changes"] if c["kind"] == "character"]
    assert changes == [{"kind": "character", "turn": 2, "name": None, "old": SHEET, "new": SHEET_2, "reason": "reflection",
                        "cut": False, "place": "Corridor"}]
    kb = json.loads(trial.knowledge_path.read_text())
    assert kb["character"]["text"] == SHEET_2 and kb["character"]["by"] == "reflection"
    lines = [json.loads(x) for x in (trial.path / CHARACTER_FILE).read_text().splitlines()]
    assert [x["kind"] for x in lines] == ["sheet", "rewritten"] and lines[1]["old"] == SHEET
    rewritten = [d for n, d in events if n == "character" and d["by"] == "reflection"]
    assert rewritten and rewritten[0]["old"] == SHEET and rewritten[0]["text"] == SHEET_2
    names = [n for n, _ in events]
    assert names.index("reflection") < len(names) - 1 - names[::-1].index("character")


def test_a_turn_reply_cannot_change_the_sheet_and_is_told_so(tmp_path):
    model = CharacterModel(turns=[body(character="Traits: shy and quiet, likes nothing at all, ever, anywhere."), None])
    _, game, trial = play(tmp_path, model, budget=2)
    assert game.x == 2  # the presses of that reply ran
    assert json.loads(trial.knowledge_path.read_text())["character"]["text"] == SHEET
    recs = records(trial)
    assert recs[0].extra["character_problem"] == CHARACTER_IN_TURN
    assert "can be changed only while the game is paused" in user_text(model.of("turn")[1])


def test_a_missing_comment_costs_nothing_and_is_not_told_every_turn(tmp_path):
    """Optional since WP8.22: a reply without a comment is marked in the log but not told so (the quiet
    turns' invitation is tested in test_character_memory.py)."""
    long_comment = "Ha! " + "What a long corridor this is, and I love it! " * 12
    model = CharacterModel(turns=[body(comment=None), body(comment=long_comment), None])
    _, game, trial = play(tmp_path, model, budget=3)
    assert game.x == 3
    recs = records(trial)
    assert recs[0].extra["comment_missing"] is True and "comment_missing" not in recs[1].extra
    assert COMMENT_MISSING not in user_text(model.of("turn")[1])
    assert COMMENT_MISSING not in user_text(model.of("turn")[2])
    kept = recs[1].extra["comment"]["text"]
    assert recs[1].extra["comment"]["cut"] and 70 * 4 < len(kept) <= 80 * 4  # character.comment_tokens, not 60


def test_without_the_switch_no_sheet_call_is_made_and_a_missing_comment_is_not_noted(tmp_path):
    model = CharacterModel(turns=[body(comment=None)])
    _, _, trial = play(tmp_path, model, budget=2, on=False)
    assert not model.of("sheet") and not (trial.path / CHARACTER_FILE).exists()
    assert all("comment_missing" not in r.extra and "character_sheet" not in r.extra for r in records(trial))
    assert COMMENT_MISSING not in user_text(model.of("turn")[1])


def test_the_switch_changes_nothing_in_play(tmp_path):
    """A model whose replies do not depend on the prompt plays the same presses with the same seeds, frames
    and game state with the switch on and off (both with commentary and the knowledge base)."""
    def run_once(where, character):
        script = [body(actions=[{"button": b}]) for b in ("RIGHT", "RIGHT", "A", "LEFT", "RIGHT", "UP", "RIGHT")]
        model = CharacterModel(turns=script)
        result, game, trial = play(tmp_path / where, model, budget=12, on=character)
        recs = records(trial)
        frames = {p.name: p.read_bytes() for p in trial.frames_dir.iterdir()}
        presses = [(r.turn, [str(a) for a in r.actions], [str(e) for e in r.executed], r.stop_event, r.feedback, r.frame)
                   for r in recs]
        return presses, frames, game.x, [c["seed"] for c in model.of("turn")], result

    on, off = run_once("on", True), run_once("off", False)
    assert on[0] == off[0] and on[1] == off[1] and on[2] == off[2] and on[3] == off[3]
    assert (on[4].model_calls, on[4].invalid_replies, on[4].skipped_turns) == (off[4].model_calls, off[4].invalid_replies,
                                                                              off[4].skipped_turns)


# --------------------------------------------------------------------------
# Checkpoints and resuming
# --------------------------------------------------------------------------


def resume_config(tmp_path, runs="runs"):
    help_ = {**HELP_ON, "reflection": False}
    values = {"runs_dir": str(tmp_path / runs), "scenario": "c1_walk", "trials": 1, "base_seed": 100, "checkpoint_interval": 2}
    return parse_config({"run": values, "help": help_}, base_dir=tmp_path)


STAY = body(actions=[{"button": "A"}])


def test_checkpoints_carry_the_sheet_and_a_resume_keeps_it_without_a_new_call(tmp_path):
    model = CharacterModel(turns=[STAY])
    outcome = run_scenario(resume_config(tmp_path), Factory(length=9), model, budget_turns=4, check_model=False)
    trial_dir = outcome.run_dir / "trial_1"
    sidecar = json.loads((trial_dir / "checkpoints" / "turn_000002.state.knowledge.json").read_text())
    assert sidecar["character"]["text"] == SHEET
    assert len(model.of("sheet")) == 1

    again = CharacterModel(turns=[STAY], sheets=[SHEET_2])
    cfg = resume_config(tmp_path, runs="runs2")
    cp = resolve_source(str(trial_dir / "checkpoints" / "turn_000004.state"), cfg.run.saves_dir)
    resumed = resume_run(cfg, Factory(length=9), again, cp, budget_turns=2, report=lambda line: None, check_model=False)
    assert not again.of("sheet")
    assert all(f"## Your character\n{SHEET}" in user_text(c) for c in again.of("turn"))
    rec = read_trial(resumed.run_dir / "trial_1").records[0]
    assert rec.turn == 5 and "character_sheet" not in rec.extra


def test_a_fresh_memory_resume_writes_a_new_sheet(tmp_path):
    outcome = run_scenario(resume_config(tmp_path), Factory(length=9), CharacterModel(turns=[STAY]), budget_turns=2,
                           check_model=False)
    again = CharacterModel(turns=[STAY], sheets=[SHEET_2])
    cfg = resume_config(tmp_path, runs="runs2")
    cp = resolve_source(str(outcome.run_dir / "trial_1" / "checkpoints" / "turn_000002.state"), cfg.run.saves_dir)
    resumed = resume_run(cfg, Factory(length=9), again, cp, fresh_memory=True, budget_turns=1, report=lambda line: None,
                         check_model=False)
    (sheet_call,) = again.of("sheet")
    rec = read_trial(resumed.run_dir / "trial_1").records[0]
    assert rec.turn == 3 and rec.extra["character_sheet"]["text"] == SHEET_2
    trial_seed = json.loads((resumed.run_dir / "trial_1" / "trial.json").read_text())["seed"]
    assert sheet_call["seed"] == call_seed(trial_seed, 3, CHARACTER_SEED_OFFSET)


def test_a_knowledge_file_without_a_sheet_loads_and_one_with_a_sheet_round_trips(tmp_path):
    path = tmp_path / "knowledge.json"
    path.write_text(json.dumps({"v": 1, "goals": ["x"], "entries": []}))
    assert KnowledgeBase.load(path).character is None
    kb = KnowledgeBase(path=path)
    change = kb.set_character(SHEET, 3, 150, place="Town")
    assert change.kind == "character" and change.old is None and change.line().startswith("character sheet written: Traits")
    again = KnowledgeBase.load(path)
    assert again.character == kb.character and again.character.place == "Town"
    assert kb.set_character(SHEET, 9, 150) is None  # the same sheet again changes nothing
    second = kb.set_character(SHEET_2, 9, 150, by="reflection")
    assert second.old == SHEET and second.line().startswith("character sheet rewritten")


# --------------------------------------------------------------------------
# The story
# --------------------------------------------------------------------------


def test_the_story_prompt_names_the_character_only_when_there_is_one():
    from harness.core.story import Beat
    stretch = Stretch([Beat(turn=1, place="Town"), Beat(turn=2, place="Town")])
    digest = build_digest(stretch)
    plain = build_story_prompt(stretch, digest, [])
    with_sheet = build_story_prompt(stretch, digest, [], character=SHEET)
    assert "character" not in plain[1]["content"].lower()
    assert with_sheet[0] == plain[0] and with_sheet[1]["content"].startswith("## The player's character\n" + SHEET)
    assert STORY_CHARACTER in with_sheet[1]["content"]


def test_a_story_call_gets_the_sheet(tmp_path):
    seen = []

    class Model(CharacterModel):
        def complete(self, messages, **kw):
            if str(messages[0]["content"]).startswith("You are writing a short running story"):
                seen.append(messages[1]["content"])
                return response("The player walked along the corridor and liked it.")
            return super().complete(messages, **kw)

    play(tmp_path, Model(), budget=4, story={"enabled": True, "interval_turns": 2})
    assert seen and all(c.startswith("## The player's character\n" + SHEET) for c in seen)


# --------------------------------------------------------------------------
# The watch window and the viewer, off-screen
# --------------------------------------------------------------------------


@pytest.fixture()
def pg():
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    pygame = pytest.importorskip("pygame")
    pygame.display.init()
    pygame.font.init()
    return pygame


def live_events(tmp_path):
    events = []

    class Game(CorridorGame):
        def act(self, presses, *, auto_advance_text=False):
            result = super().act(presses, auto_advance_text=auto_advance_text)
            return dataclasses.replace(result, reflect="you lost a battle") if self.x == 2 else result

    model = CharacterModel(reflections=[json.dumps({"reasoning": "I lost.", "character": SHEET_2})])
    _, _, trial = play(tmp_path, model, budget=4, reflection=True, game=Game(20), observer=lambda n, d: events.append((n, d)))
    return events, trial


def test_the_window_shows_the_sheet_and_its_change(tmp_path, pg):
    from harness.live import protocol as P
    from harness.live.render import COMMENT, WINDOW_SIZE
    from harness.live.window import LiveWindow
    from tests.test_live import rgb_frame

    events, _ = live_events(tmp_path)
    window = LiveWindow(lambda *a: None)
    window.handle_message(P.HELLO, {"model": "scripted", "preset": "baseline", "scenario": "corridor", "trials": 1})
    window.handle_message(P.FRAME, rgb_frame())
    for name, data in events:
        window.handle_message(P.EVENT, (name, json.loads(json.dumps(data, default=str))))
    state = window.state
    kinds = [(e.kind, e.trigger) for e in state.log if e.kind == "character"]
    assert kinds == [("character", "start"), ("character", "reflection")]
    assert [e.sheet for e in state.log if e.kind == "character"] == [SHEET, SHEET_2]
    assert state.knowledge["character"] == SHEET_2
    sheet_changes = [c for c in state.memory_changes if c.kind == "character"]
    assert [(c.old, c.new) for c in sheet_changes] == [(None, SHEET), (SHEET, SHEET_2)]  # each change once
    painter = window.painter
    goals = painter.goal_lines(state, 400)
    assert goals[0].text.startswith("Playing as: Traits") and goals[0].color == COMMENT
    memory = [line.text for line in painter.detail_memory_lines(state, 600)]
    assert memory[0] == "CHARACTER (the model's own sheet)" and "Voice: Loud and cheerful, a little wiser." in " ".join(memory)
    entry = next(e for e in state.log if e.kind == "character" and e.trigger == "reflection")
    lines = painter.entry_lines(entry, 500)
    assert lines[0].text.startswith("Character sheet rewritten after turn 2")
    assert all(line.color == COMMENT for line in lines[1:])
    block = painter._change_block(sheet_changes[1], 600)
    assert block[0].text == "t2  character sheet rewritten" and any("was:" in line.text for line in block)
    surf = pg.Surface(WINDOW_SIZE)
    window.draw(surf, 10.0)
    window.view.detail = True
    window.draw(surf, 11.0)


def test_the_viewer_replays_the_sheet_and_its_change(tmp_path, pg):
    from harness.live.viewer import TrialView

    _, trial = live_events(tmp_path)
    view = TrialView(trial.path)
    first = view.state_at(0)
    assert first.knowledge["character"] == SHEET
    assert [e.kind for e in first.log][:2] == ["character", "turn"] and first.log[0].sheet == SHEET
    later = view.state_at(len(view) - 1)
    assert later.knowledge["character"] == SHEET_2
    assert [e.trigger for e in later.log if e.kind == "character"] == ["start", "reflection"]
    assert [c.kind for c in later.memory_changes].count("character") == 2
