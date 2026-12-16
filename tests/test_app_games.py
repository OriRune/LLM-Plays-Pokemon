"""WP8.64: "My games": one entry per game however often it was continued, and going on with one."""
from __future__ import annotations

import io
import json
import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from harness.app import gameconfig
from harness.app.gameconfig import Player
from harness.app.games import Games, record_path, write_record
from harness.app.site import AppError, AppSite
from harness.core.config import load_config, to_toml
from harness.web.models import KEY_ENV, http_json
from tests.fake_models import FakeModels

KEY = "sk-or-test-0123456789"
ENV = {k: v for k, v in os.environ.items() if k != KEY_ENV}
HERE = Player("here", "http://127.0.0.1:9/v1", "gemma4:12b", "Gemma 4 12B", "Ollama")
ONLINE = Player("online", "http://127.0.0.1:9/api/v1", "anthropic/claude-haiku-5.5", "Claude Haiku 5.5", "OpenRouter",
                api_key_env=KEY_ENV, price_in=0.1, price_out=0.5)


@pytest.fixture
def made(tmp_path):
    """A site with a game file it believes in, and a maker of run folders."""
    site = AppSite(tmp_path / "data", places=(), fetch=http_json, roots=[tmp_path], environ=ENV, say=lambda text: None)
    site.game = lambda: SimpleNamespace(ok=True, path="/somewhere/game.gba", sha1="x", public=lambda: {"ok": True, "path": "", "sha1": "x"})
    site._points_ready = lambda sha1: True
    asked = []
    site.launcher.resume = lambda body: asked.append(body) or {"id": "x"}
    clock = [1_800_000_000]

    def run(name, player=HERE, *, level="full", turn=100, origin=None, ended="stopped", because=None, error=None, limit=0.0, spent=None,
            kind="latest", record=True, badges=0, config=None, **game):
        if config is None:
            built = gameconfig.build(level, player, rom=Path("/somewhere/game.gba"), states=site.states, runs=site.runs,
                                     saves=site.data / "saves", monologue="off", limit=limit)
            config = gameconfig.write(built, site.configs)
            if record:
                write_record(config, player, level=level, start="bedroom", character=False, cost_a_turn=0.001)
        folder = site.runs / name
        trial = folder / "trial_1"
        where = trial / ("start" if kind == "start" else "checkpoints")
        where.mkdir(parents=True)
        (folder / "config.toml").write_text(to_toml(load_config(config)))
        source = {"run": origin, "trial": "trial_1", "turn": 1} if origin else None
        (folder / "run.json").write_text(json.dumps({"config_file": config.name, **({"resumed_from": source} if source else {})}))
        picture = io.BytesIO()
        Image.new("RGB", (240, 160), (turn % 255, 9, 9)).save(picture, "PNG")
        state = where / ("checkpoint.state" if kind == "start" else "latest.state")
        state.write_bytes(picture.getvalue() + b"the save itself")
        state.with_name(state.name + ".loop.json").write_text(json.dumps({"turn": turn, "frames": 1, "game": {
            "location": "Viridian City", "badges": badges, "milestones": ["a", "b"], "party": "Charmander Lv 8", **game}}))
        (trial / "turns.jsonl").write_text(json.dumps({"turn": turn, "extra": {"model_calls": [{"cost_usd": 0.5}]}}) + "\n")
        if ended:
            (trial / "trial.json").write_text(json.dumps({"end_reason": ended, "error": error, "resumed_from": source,
                                                          **({"stopped_because": because} if because else {})}))
        if spent is not None:
            (folder / "spending.json").write_text(json.dumps({"spent_usd": spent, "stopped_because": because}))
        clock[0] += 100
        for p in folder.rglob("*"):
            os.utime(p, (clock[0], clock[0]))
        return config

    site.asked, site.make = asked, run
    return site


def test_a_chain_of_runs_is_one_game_with_its_money_together(made):
    made.make("r1", ONLINE, turn=100, limit=1.0, spent=0.9)
    made.make("other", turn=40, badges=2)
    made.make("r2", ONLINE, turn=200, origin="r1", limit=3.0, spent=0.25, place="Viridian City (west part)")
    made.make("r3", ONLINE, turn=200, origin="r2", limit=3.0, kind="start", ended=None)   # an attempt that never played a turn
    (made.runs / "r4").mkdir()                                                            # and one that never got that far
    games = made.get("games")["games"]
    assert [g["id"] for g in games] == ["r1", "other"]
    g = games[0]
    assert (g["turn"], g["spent"], g["limit"], g["place"]) == (200, 1.15, 3.0, "Viridian City (west part)")
    assert g["ai"]["name"] == "Claude Haiku 5.5" and g["level_name"] == "Full help" and g["steps"] == [2, 8] and not g["going"]
    assert games[1]["badges"] == 2 and games[1]["steps"] is None and games[1]["spent"] == 0  # a local game costs nothing
    assert g["picture"].startswith("data:image/png;base64,") and "the save itself" not in g["picture"]
    import base64

    assert b"the save itself" not in base64.b64decode(g["picture"].split(",", 1)[1])
    assert KEY not in json.dumps(games)


def test_why_a_game_stopped(made):
    made.make("a", ended="stopped")
    made.make("b", ended="error", error="the model server failed on 5 turns in a row")
    made.make("c", ended="error", error="KeyError: 'x'")
    made.make("d", ended=None)
    made.make("e", ONLINE, ended="stopped", because="The spending limit of $1 is used up.", limit=1.0, spent=1.0)
    why = {g["id"]: g["why"] for g in made.list_games()}
    assert why["a"] == "You stopped it." and why["b"] == "The AI stopped answering." and "our side" in why["c"]
    assert "broke off" in why["d"] and why["e"] == "The spending limit of $1 is used up."


def test_a_game_without_our_record_still_shows_its_ai(made):
    made.make("a", ONLINE, record=False, level="some")
    g = made.list_games()[0]
    assert g["ai"]["name"] == "claude-haiku-5.5" and g["ai"]["way"] == "online" and g["level"] == "some"


def test_continue_needs_the_ai_to_be_there(made):
    made.make("a")
    with pytest.raises(AppError) as err:
        made.post("games/continue", {"id": "a"})
    assert err.value.title == "Ollama is not running" and "Gemma 4 12B" in err.value.text
    with FakeModels("ollama", [{"name": "another"}]) as fake:
        made.places = ((fake.port, "Ollama"),)
        made.make("b", replace(HERE, base_url=f"{fake.root}/v1"))
        with pytest.raises(AppError) as err:
            made.post("games/continue", {"id": "b"})
        assert err.value.title == "Gemma 4 12B is not there"
        assert {r[0] for r in fake.requests} == {"GET"}
    made.make("c", ONLINE)
    with pytest.raises(AppError) as err:
        made.post("games/continue", {"id": "c"})
    assert "key" in err.value.title
    with pytest.raises(AppError):
        made.post("games/continue", {"id": "../a"})
    assert made.asked == []


def test_continue_as_it_was_uses_the_same_config_and_the_newest_save(made):
    with FakeModels("ollama", [{"name": "gemma4:12b"}]) as fake:
        made.places = ((fake.port, "Ollama"),)
        config = made.make("a", replace(HERE, base_url=f"{fake.root}/v1"))
        before = sorted(p.name for p in made.configs.iterdir())
        made.post("games/continue", {"id": "a"})
        assert made.asked == [{"checkpoint": "a/trial_1/checkpoints/latest.state", "config": config.name, "budget": 1_000_000}]
        assert sorted(p.name for p in made.configs.iterdir()) == before
        # the game file moved: the same game with the new address
        game = made.game()
        game.path = "/elsewhere/game.gba"
        made.game = lambda: game
        made.post("games/continue", {"id": "a"})
        new = load_config(made.configs / made.asked[1]["config"])
        old = load_config(config)
        assert str(new.run.rom_path) == "/elsewhere/game.gba" and replace(new.run, rom_path=old.run.rom_path) == old.run
        # help and personality
        made.post("games/continue", {"id": "a", "level": "full", "character": True})
        new = load_config(made.configs / made.asked[2]["config"])
        assert new.help.character and new.model == load_config(config).model
        assert json.loads(record_path(made.configs / made.asked[2]["config"]).read_text())["character"] is True
        for bad in ({"level": "x"}, {"character": "yes"}, {"more": -1}, {"more": True}):
            with pytest.raises(AppError):
                made.post("games/continue", {"id": "a", **bad})
        made.playing = lambda: {"going": True}
        with pytest.raises(AppError) as err:
            made.post("games/continue", {"id": "a"})
        assert err.value.title == "A game is going on already"


def test_a_used_up_limit_asks_for_a_new_one_that_counts_from_now(made):
    with FakeModels("openrouter", [{"name": "anthropic/claude-haiku-5.5"}, {"name": "gone", "room": 100}], key=KEY) as fake:
        made.openrouter = f"{fake.root}/api/v1"
        made.keys.save(KEY)
        online = replace(ONLINE, base_url=made.openrouter)
        made.make("a", online, limit=1.0, spent=0.995, because="The spending limit of $1 is used up.")
        assert made.list_games()[0]["limit_reached"]
        with pytest.raises(AppError) as err:
            made.post("games/continue", {"id": "a"})
        assert err.value.title == "How much may it still spend?" and made.asked == []
        made.post("games/continue", {"id": "a", "more": 2})
        new = load_config(made.configs / made.asked[0]["config"])
        assert new.run.spend_limit_usd == pytest.approx(2.995) and new.run.spend_limit_includes_earlier
        made.post("games/continue", {"id": "a", "more": 0})
        assert load_config(made.configs / made.asked[1]["config"]).run.spend_limit_usd == 0
        for path in made.configs.iterdir():
            assert KEY not in path.read_text()
        made.make("b", replace(online, model="gone", name="Gone"))
        with pytest.raises(AppError) as err:
            made.post("games/continue", {"id": "b"})
        assert "does not offer Gone" in err.value.title


def test_how_much_it_talks_is_kept_and_can_be_changed_when_going_on(made):
    """[character] monologue (Dec 15, 2026): a game shows its setting; one made before it (``moments``) shows as
    High and goes on unchanged unless the page sends another choice; ``character`` from an older page still works."""
    with FakeModels("ollama", [{"name": "gemma4:12b"}]) as fake:
        made.places = ((fake.port, "Ollama"),)
        here = replace(HERE, base_url=f"{fake.root}/v1")
        config = made.make("a", here)
        assert made.list_games()[0]["monologue"] == "off"
        made.post("games/continue", {"id": "a", "monologue": "low"})
        new = load_config(made.configs / made.asked[0]["config"])
        assert new.help.character and new.character.monologue == "low"
        assert json.loads(record_path(made.configs / made.asked[0]["config"]).read_text())["monologue"] == "low"
        made.post("games/continue", {"id": "a", "character": True})               # an older page
        assert load_config(made.configs / made.asked[1]["config"]).character.monologue == "high"
        for bad in ({"monologue": "moments"}, {"monologue": True}, {"character": "yes"}):
            with pytest.raises(AppError):
                made.post("games/continue", {"id": "a", **bad})
        # a game made before the setting: its config says moments
        old = load_config(config)
        old = replace(old, help=replace(old.help, character=True, commentary=True, knowledge_base=True, notes=False))
        made.make("b", here, config=gameconfig.write(old, made.configs))
        g = next(g for g in made.list_games() if g["id"] == "b")
        assert g["monologue"] == "high" and g["character"]
        made.post("games/continue", {"id": "b"})
        assert made.asked[-1]["config"] == next(p for p in made.configs.iterdir()
                                                if p.suffix == ".toml" and load_config(p).help.character
                                                and load_config(p).character.monologue == "moments").name


def test_continue_with_a_different_ai(made):
    with FakeModels("openrouter", [{"name": "anthropic/claude-haiku-5.5"}], key=KEY) as fake:
        made.openrouter = f"{fake.root}/api/v1"
        made.keys.save(KEY)
        made.make("a")
        with pytest.raises(AppError) as err:
            made.post("games/continue", {"id": "a", "other": True})
        assert "try it out" in err.value.title
        new = replace(ONLINE, base_url=made.openrouter)
        made._keep(ai={"player": new.__dict__, "id": new.model, "result": {"ok": True, "cost_a_turn": 0.002}})
        with pytest.raises(AppError) as err:  # what it may cost is always asked when money starts to count
            made.post("games/continue", {"id": "a", "other": True})
        assert err.value.title == "How much may it still spend?"
        made.post("games/continue", {"id": "a", "other": True, "more": 1})
        config = load_config(made.configs / made.asked[0]["config"])
        assert config.model.name == new.model and config.model.allow_remote_url and config.run.spend_limit_usd == 1.0
        assert config.help.knowledge_base and not config.help.naming  # the help of before


def test_reading_the_list_changes_nothing_and_asks_nobody(made):
    made.make("a", ONLINE, limit=1.0, spent=0.1)
    files = {p: p.stat().st_mtime_ns for p in made.data.rglob("*")}
    made.fetch = lambda *a: 1 / 0
    Games(made.runs, made.configs).all()
    made.get("games")
    assert {p: p.stat().st_mtime_ns for p in made.data.rglob("*")} == files


def test_money_without_a_limit_is_read_on_from_where_it_stopped(tmp_path):
    run = tmp_path / "runs" / "r"
    (run / "trial_1").mkdir(parents=True)
    log = run / "trial_1" / "turns.jsonl"
    line = lambda c: json.dumps({"extra": {"model_calls": [{"cost_usd": c}]}}) + "\n"
    log.write_text(line(0.25) + line(0.5))
    games = Games(tmp_path / "runs", tmp_path / "configs")
    assert games._money(run) == pytest.approx(0.75)
    with open(log, "a") as fh:
        fh.write(line(1.0) + '{"extra": {"model_calls": [{"cost_usd": 2')  # the last one is being written
    assert games._money(run) == pytest.approx(1.75) and games._read_to[log][1] < log.stat().st_size
    with open(log, "a") as fh:
        fh.write('}]}}\n')
    assert games._money(run) == pytest.approx(3.75)
    log.write_text(line(0.1))  # a new file in its place
    assert games._money(run) == pytest.approx(0.1)


def test_a_game_made_with_thinking_goes_on_without_it(made):
    """The app's first game (Dec 15, 2026): full help had thinking on demand, and "My games" goes on with a game's own
    config when nothing on the page changed, so an old game would have gone on thinking. It goes on with thinking off,
    in a new config the launcher records as changed; a model that always thinks keeps what it had."""
    with FakeModels("ollama", [{"name": "gemma4:12b"}]) as fake:
        made.places = ((fake.port, "Ollama"),)
        player = replace(HERE, base_url=f"{fake.root}/v1")
        built = gameconfig.build("full", player, rom=Path("/somewhere/game.gba"), states=made.states, runs=made.runs,
                                 saves=made.data / "saves", monologue="off")
        assert built.model.thinking == "off" and not built.help.thinking_on_demand and built.model.thinking_max_tokens == 0
        old = replace(built, model=replace(built.model, thinking="medium", thinking_max_tokens=2000),
                      help=replace(built.help, thinking_on_demand=True))   # as full help was before Dec 15
        path = gameconfig.write(old, made.configs)
        write_record(path, player, level="full", start="bedroom", character=False, cost_a_turn=0.001)
        made.make("a", player, config=path)
        made.post("games/continue", {"id": "a"})
        name = made.asked[0]["config"]
        assert name != path.name
        new = load_config(made.configs / name)
        assert (new.model.thinking, new.model.thinking_max_tokens, new.help.thinking_on_demand) == ("off", 0, False)
        assert replace(new, model=old.model, help=old.help) == replace(old, run=new.run) and new.run == old.run
    always = replace(HERE, thinks="always", thinking_style="none")
    kept = gameconfig.build("full", always, rom=Path("/g.gba"), states=made.states, runs=made.runs, saves=made.data / "s",
                            monologue="off")
    assert gameconfig.without_thinking(kept, always) is kept and kept.model.max_tokens == gameconfig.ALWAYS_THINKS_TOKENS
