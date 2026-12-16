"""The practice turns (WP8.63) against stand-ins for the real programs; the ten game turns need the ROM."""
from __future__ import annotations

import json
import os
import random
from dataclasses import replace
from pathlib import Path

import pytest

from harness.app import gameconfig
from harness.app.gameconfig import Player
from harness.app.practice import LONG, PRACTICE_LIMIT, STEPS, TURNS, Practice, explain, hourly, long_text
from harness.core.config import ConfigError, load_config
from harness.core.model_client import ModelError, estimate_tokens
from tests.fake_models import FakeModels

ROOT = Path(__file__).resolve().parents[1]
STATES = ROOT / "states" / "firered"


def player(fake, name, program="llama.cpp", **kw):
    return Player("here", f"{fake.root}/v1", name, name, program, **kw)


def practice(tmp_path, who, *, rom="unused.gba", seed=3):
    told = []
    paths = {"rom": Path(rom), "states": STATES, "out": tmp_path / "practice"}
    made = Practice(who, paths, told.append, rng=random.Random(seed))
    return made, told


@pytest.mark.parametrize("way, thinks, style", [
    ("no", "never", "reasoning_effort"), ("reasoning_effort", "when_asked", "reasoning_effort"),
    ("chat_template_kwargs", "when_asked", "chat_template_kwargs"), ("always", "always", "none")])
def test_it_finds_how_thinking_is_switched(tmp_path, way, thinks, style):
    with FakeModels("llamacpp", [{"name": "m", "thinks": way}]) as fake:
        p, _ = practice(tmp_path, player(fake, "m"))
        p.thinking()
    assert (p.player.thinks, p.player.thinking_style) == (thinks, style)
    config = p.config()  # and the game's config can be written with it
    # thinking is off at every level since Dec 15, 2026; the style found is kept for a model whose thinking can be switched
    assert config.help.thinking_on_demand is False and config.model.thinking == "off"
    assert config.model.thinking_style == style
    assert config.model.max_tokens == (gameconfig.ALWAYS_THINKS_TOKENS if thinks == "always" else 500)


def test_a_program_that_says_it_sees_gets_three_tries_and_each_answer_is_logged(tmp_path, capfd):
    """Dec 15, 2026: Qwen3.6 on llama.cpp with its picture reader failed the test once and played a whole game from
    text, with nothing in the log to say why; asked again later it read the number at once."""
    with FakeModels("llamacpp", [{"name": "blind", "vision": False}]) as fake:
        told, _ = practice(tmp_path, player(fake, "blind"))
        told.says_pictures = True
        assert told.picture() is False
        assert sum(1 for _, path, body in fake.requests if path.endswith("/chat/completions")
                   and isinstance(body["messages"][0]["content"], list)) == 3
        plain, _ = practice(tmp_path, player(fake, "blind"))
        assert plain.picture() is False  # a program that said nothing: no second try after a refusal
    err = capfd.readouterr().err
    assert err.count("picture test") == 4 and "the server refused it" in err


def test_pictures_seen_or_not(tmp_path):
    with FakeModels("llamacpp", [{"name": "eyes"}, {"name": "blind", "vision": False}]) as fake:
        seen, _ = practice(tmp_path, player(fake, "eyes"))
        blind, _ = practice(tmp_path, player(fake, "blind"))
        assert seen.picture() is True and blind.picture() is False
        blind.player = replace(blind.player, pictures=False)
        assert blind.config().help.screenshot is False and seen.config().help.screenshot is True


@pytest.mark.parametrize("program, cut, room, want", [
    ("Ollama", "front", 4096, "small"), ("LM Studio", "middle", 4096, "small"), ("llama.cpp", "error", 8192, "small"),
    ("llama.cpp", "error", 16384, "tight"), ("Ollama", "front", 32768, "whole")])
def test_a_cut_prompt_is_noticed_however_the_program_cuts(tmp_path, program, cut, room, want):
    kind = {"Ollama": "ollama", "LM Studio": "lmstudio"}.get(program, "llamacpp")
    with FakeModels(kind, [{"name": "m", "room": room, "cut": cut}]) as fake:
        p, _ = practice(tmp_path, player(fake, "m", program, pictures=False))
        result = None
        try:
            p.room()
        except Exception as stop:  # noqa: BLE001 - Stop carries the problem
            result = stop.problem
    assert p.result.room == want
    if want == "small":
        assert result.title == "This model has too little room" and "about 20,000" in result.text
        assert ("Give it more room" in result.fix) is (program == "Ollama") is p.result.more_room
        if program != "LM Studio":
            assert f"about {round(room * 0.7 / 500) * 500:,} words" in result.text
        else:
            assert "Context Length" in result.fix
    elif want == "tight":
        assert result is None and p.result.problems[0].kind == "tight"


def test_the_long_text_is_long_enough_and_starts_with_the_secret():
    text = long_text(LONG, "LANTERN")
    assert text.startswith("The secret word is LANTERN.") and text.count("LANTERN") == 1
    assert LONG * 0.75 < estimate_tokens(text) < LONG * 1.5


def test_failures_are_told_with_what_to_do():
    here = Player("here", "http://127.0.0.1:1/v1", "m", "m", "Ollama")
    online = replace(here, way="online", program="OpenRouter")
    for error, who, kind in ((ModelError("connection", "refused"), here, "silent"), (ModelError("timeout", "x"), here, "slow"),
                             (ModelError("http", "x", status=401), online, "key"), (ModelError("http", "x", status=402), online, "credit"),
                             (ModelError("http", "x", status=429), online, "busy"), (ModelError("http", "x", status=404), here, "gone"),
                             (ModelError("http", "model requires more system memory (9 GiB)", status=500), here, "memory"),
                             (ModelError("http", "HTTP 500 from the model server: boom", status=500), here, "refused")):
        problem = explain(error, who)
        assert problem.kind == kind and problem.title and problem.text and problem.fix
        assert not any(word in f"{problem.title} {problem.text} {problem.fix}" for word in ("HTTP", "JSON", "config", "harness"))


def test_the_speed_is_a_range():
    assert hourly(12.0) == (200, 400) and hourly(4.0) == (600, 1300)
    low, high = hourly(900.0)
    assert 1 <= low < high


def test_a_dead_server_is_one_plain_problem(tmp_path):
    with FakeModels("llamacpp", [{"name": "m"}]) as fake:
        who = player(fake, "m")
    p, told = practice(tmp_path, who)
    result = p.run()
    assert not result.ok and [x.kind for x in result.problems] == ["silent"] and result.title == "llama.cpp does not answer"
    assert told[0]["steps"] == STEPS


def test_a_game_config_is_written_and_loads(tmp_path):
    who = Player("online", "https://openrouter.ai/api/v1", "anthropic/claude-haiku-5.5", "Claude Haiku 5.5", "OpenRouter",
                 api_key_env="OPENROUTER_API_KEY", price_in=0.1, price_out=0.5)
    paths = dict(rom=tmp_path / "my game.gba", states=tmp_path / "states", runs=tmp_path / "runs", saves=tmp_path / "saves")
    for level in ("full", "some", "own"):
        for start in gameconfig.STARTS:
            config = gameconfig.build(level, who, start=start, monologue="high", limit=1.0, **paths)
            path = gameconfig.write(config, tmp_path / "configs")
            assert load_config(path) == config and config.run.spend_limit_usd == 1.0 and config.run.spend_limit_includes_earlier
            assert config.help.character and config.help.commentary and config.help.knowledge_base and not config.help.notes
            assert config.character.monologue == "high"
            assert config.help.naming is (level == "full" and start == "beginning")
            assert config.run.scenario == {"beginning": "new_game_run", "bedroom": "open_run"}[start]
    assert len(list((tmp_path / "configs").glob("*.toml"))) == 6
    # a personality is on by default; off, every level is its own config again (the notepad back where it was)
    assert gameconfig.build("own", who, **paths).help.character
    for talk in ("low", "high", "always"):   # how much it talks (Dec 15, 2026); high by default
        made = gameconfig.build("full", who, monologue=talk, **paths)
        assert made.help.character and made.character.monologue == talk
    assert gameconfig.build("full", who, **paths).character.monologue == "high"
    with pytest.raises(KeyError):
        gameconfig.build("full", who, monologue="moments", **paths)
    for level, notes in (("full", False), ("some", True), ("own", False)):
        plain = gameconfig.build(level, who, monologue="off", **paths)
        assert not plain.help.character and plain.help.notes is notes
        assert plain.help.knowledge_base is (level == "full") and plain.help.commentary is (level == "full")
    blind = replace(who, pictures=False)
    assert gameconfig.build("some", blind, **paths).help.screenshot is False
    with pytest.raises(ConfigError):  # nothing would be left to play from
        gameconfig.build("own", blind, **paths)
    local = gameconfig.build("full", replace(who, way="here", base_url="http://127.0.0.1:1234/v1"), limit=1.0, **paths)
    assert local.run.spend_limit_usd == 0 and local.model.api_key_env == ""


@pytest.mark.rom
def test_ten_turns_of_the_real_game(tmp_path, rom_path):
    with FakeModels("ollama", [{"name": "good", "thinks": "reasoning_effort"}]) as fake:
        p, told = practice(tmp_path, player(fake, "good", "Ollama"), rom=rom_path)
        result = p.run()
    assert result.ok and result.title == "This one can play" and result.problems == []
    assert (result.usable, result.played, result.pictures, result.room) == (10, 10, True, "whole")
    assert result.cost is None and result.turns_an_hour[0] < result.turns_an_hour[1]
    assert result.example.startswith("The road goes on")
    # each turn is told twice: before (its start's picture, while the model thinks) and after (what it did)
    turns = [t for t in told if "turn" in t]
    assert [t["turn"] for t in turns] == [n for n in range(1, len(TURNS) + 1) for _ in (0, 1)]
    assert all(t["step"] < t["steps"] for t in told)
    assert [t["picture"] for t in turns] == list(range(1, 2 * len(TURNS) + 1))
    assert all(not t["thought"] and not t["happened"] for t in turns[0::2])
    assert all(t["thought"] and t["happened"] for t in turns[1::2])
    assert "last_thought" not in turns[0]  # the turn before stays up while the next one thinks
    assert all(b["last_thought"] == a["thought"] and b["last_happened"] == a["happened"]
               for a, b in zip(turns[1::2], turns[2::2]))
    from PIL import Image
    from harness.app.practice import PREVIEW
    with Image.open(tmp_path / "practice" / PREVIEW) as shown:
        assert shown.size == (240, 160)


@pytest.mark.rom
def test_a_model_that_only_talks_and_one_that_stumbles(tmp_path, rom_path):
    with FakeModels("llamacpp", [{"name": "talker", "good": 0.0}]) as fake:
        p, _ = practice(tmp_path, player(fake, "talker"), rom=rom_path)
        result = p.run()
    assert not result.ok and result.played == 4 and result.usable == 0
    assert result.title == "This model does not answer in a usable way"


@pytest.mark.rom
def test_a_hosted_model_says_what_it_costs_and_stops_when_it_is_expensive(tmp_path, rom_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test-0123456789")
    with FakeModels("openrouter", [{"name": "cheap", "cost": 0.001}, {"name": "dear", "cost": 0.06}],
                    key="sk-or-test-0123456789") as fake:
        base = Player("online", f"{fake.root}/api/v1", "cheap", "Cheap", "OpenRouter", api_key_env="OPENROUTER_API_KEY")
        p, _ = practice(tmp_path, base, rom=rom_path)
        result = p.run()
        assert result.ok and result.cost == pytest.approx(0.001 * len([r for r in fake.requests if r[0] == "POST"]))
        assert result.cost_a_turn == pytest.approx(0.001 / 0.75)
        p, _ = practice(tmp_path / "dear", replace(base, model="dear"), rom=rom_path)
        result = p.run()
    assert not result.ok and result.title == "This model is expensive" and result.cost <= PRACTICE_LIMIT + 0.06
    for path in (tmp_path / "practice").rglob("*"):
        if path.is_file():
            assert b"sk-or-test" not in path.read_bytes()
