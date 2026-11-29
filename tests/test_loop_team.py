"""WP8.6: what the loop tells the watch window about the team and the model, and what it keeps for the viewer.

A fake game with a team and icons (``TeamGame``) runs through ``run_trial`` with a scripted model. The
model-server query for the context window is tested against a local fake server.
"""
from __future__ import annotations

import io
import json

from PIL import Image

from harness.core.interfaces import Adapter, TeamMember
from harness.core.loop import run_trial
from harness.core.model_client import ModelClient
from harness.core.config import ModelConfig
from harness.core.runlog import read_trial
from tests.test_loop import CorridorGame, RIGHT, ScriptedModel, reply, setup
from tests.test_model_client import Fake, Reply, chat, serve  # noqa: F401  (serve is a fixture)


def png(color) -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", (32, 32), color).save(out, format="PNG")
    return out.getvalue()


class TeamGame(CorridorGame):
    """The corridor game with a party: the first member loses 1 HP for every step."""

    def __init__(self, *args, fail_icons=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.icon_calls: list[str] = []
        self.fail_icons = set(fail_icons)

    def _team(self):
        a = TeamMember("Charmander", 12, 30 - self.x, 36, ("poison",) if self.x else (), False, "4")
        b = TeamMember("Rattata", 3, 0, 14, (), True, "19")
        return (a, b), ((TeamMember("Pidgey", 4, 9, 18, (), False, "16"),) if self.x >= 2 else ())

    def observe(self):
        base = super().observe()
        team, opposing = self._team()
        from dataclasses import replace
        return replace(base, team=team, opposing=opposing)

    def team_now(self):
        return self._team()

    def icon(self, key):
        self.icon_calls.append(key)
        if key in self.fail_icons:
            raise RuntimeError("no such icon")
        return png((int(key) * 5 % 255, 80, 80, 255)) if key != "19" else None


def events_of(tmp_path, game, script=None, **kwargs):
    config, _, model, trial, scenario = setup(tmp_path, script or [RIGHT], **kwargs)
    events = []
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, sleep=lambda s: None,
                       observer=lambda name, data: events.append((name, dict(data))))
    return result, events, trial


def test_the_fake_game_is_still_an_adapter():
    assert isinstance(TeamGame(), Adapter)


def test_turn_events_carry_the_team_and_the_foe_as_plain_dicts(tmp_path):
    _, events, _ = events_of(tmp_path, TeamGame(length=4), budget=3, pass_milestone=None)
    starts = [d for n, d in events if n == "turn_start"]
    ends = [d for n, d in events if n == "turn_end"]
    assert starts[0]["team"][0] == {"name": "Charmander", "level": 12, "hp": 30, "hp_max": 36, "status": [], "fainted": False, "icon_key": "4"}
    assert starts[0]["team"][1]["fainted"] is True and starts[0]["opposing"] == []
    assert starts[1]["team"][0]["status"] == ["poison"] and starts[1]["team"][0]["hp"] == 29
    assert starts[2]["opposing"][0]["name"] == "Pidgey"                    # x is 2 at the start of turn 3
    assert ends[0]["team"][0]["hp"] == 29 and ends[0]["opposing"] == []     # as of the end of turn 1 (x is 1)
    assert ends[1]["opposing"][0]["name"] == "Pidgey"                       # the foe appears when x reaches 2
    json.dumps(starts[0]["team"])                                          # nothing but plain data


def test_each_icon_is_sent_once_per_trial_and_kept_in_the_trial_folder(tmp_path):
    game = TeamGame(length=6)
    _, events, trial = events_of(tmp_path, game, budget=5, pass_milestone=None)
    icons = [d for n, d in events if n == "icon"]
    assert sorted(d["key"] for d in icons) == ["16", "4"]                   # "19" has no picture: asked for once, not sent
    assert game.icon_calls.count("4") == 1 and game.icon_calls.count("19") == 1 and game.icon_calls.count("16") == 1
    assert all(d["png"].startswith(b"\x89PNG") for d in icons)
    # an icon event comes before the first event that mentions its key
    names = [n for n, _ in events]
    assert names.index("icon") < names.index("turn_start") + 1 and names[:3] == ["trial_start", "icon", "turn_start"]
    files = sorted(p.name for p in trial.icons_dir.iterdir())
    assert files == ["16.png", "4.png"]
    assert (trial.icons_dir / "4.png").read_bytes() == next(d["png"] for d in icons if d["key"] == "4")


def test_a_failing_icon_never_stops_the_trial(tmp_path):
    game = TeamGame(fail_icons=("4",))
    result, events, trial = events_of(tmp_path, game, budget=2, pass_milestone=None)
    assert result.end_reason == "budget" and not [d for n, d in events if n == "icon" and d["key"] == "4"]
    assert game.icon_calls.count("4") == 1                                   # not asked again every turn


def test_turn_records_log_the_team_without_image_data(tmp_path):
    _, _, trial = events_of(tmp_path, TeamGame(length=6), budget=3, pass_milestone=None)
    records = read_trial(trial.path).records
    assert records[0].extra["team"][0] == {"name": "Charmander", "level": 12, "hp": 30, "hp_max": 36, "status": [], "fainted": False, "icon_key": "4"}
    assert records[2].extra["opposing"][0]["name"] == "Pidgey" and records[0].extra["opposing"] == []
    text = (trial.path / "turns.jsonl").read_text()
    assert "iVBOR" not in text and "\\u0089PNG" not in text and "png" not in json.dumps(records[0].extra["team"])


def test_the_prompt_never_shows_the_team(tmp_path):
    config, game, model, trial, scenario = setup(tmp_path, [RIGHT], budget=1, pass_milestone=None)
    game = TeamGame()
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, sleep=lambda s: None)
    sent = json.dumps(model.calls[0]["messages"])
    assert "Charmander" not in sent and "Pidgey" not in sent


def test_a_game_without_teams_or_icons_changes_nothing(tmp_path):
    _, events, trial = events_of(tmp_path, CorridorGame(), budget=2, pass_milestone=None)
    assert [d["team"] for n, d in events if n == "turn_start"] == [[], []] and not [n for n, _ in events if n == "icon"]
    assert not trial.icons_dir.exists()


def test_the_reply_event_carries_the_numbers_of_its_call(tmp_path):
    timings = {"prompt_n": 90, "prompt_ms": 450.0, "predicted_n": 20, "predicted_ms": 800.0}
    script = [dict(text="not json", prompt_tokens=120, completion_tokens=5, cached_tokens=30, server_timings=timings, latency_s=0.7, first_token_s=0.2),
              dict(text=RIGHT, prompt_tokens=150, completion_tokens=22, latency_s=0.9, first_token_s=0.3)]
    _, events, _ = events_of(tmp_path, CorridorGame(), script, budget=1, pass_milestone=None)
    first, second = [d for n, d in events if n == "reply"]
    assert (first["prompt_tokens"], first["completion_tokens"], first["cached_tokens"], first["server_timings"]) == (120, 5, 30, timings)
    assert (first["first_token_s"], first["invalid_reason"], first["truncated"]) == (0.2, "not_json", False)
    assert (second["prompt_tokens"], second["completion_tokens"], second["cached_tokens"], second["first_token_s"]) == (150, 22, None, 0.3)
    assert second["invalid_reason"] is None


# ---- the context window --------------------------------------------------------------


def client_for(fake, **kw):
    return ModelClient(ModelConfig(base_url=fake.url, name=kw.pop("name", "m"), **kw), retry_delay_s=0.0)


def test_the_context_window_comes_from_the_server_when_it_says(serve):
    fake = serve(Reply(body={"data": [{"id": "other", "meta": {"n_ctx": 4096}}, {"id": "m", "meta": {"n_ctx": 32768, "n_ctx_train": 262144}}]}))
    assert client_for(fake).context_window() == 32768            # the entry named like the configured model wins
    assert fake.requests[0]["method"] == "GET" and fake.requests[0]["path"].endswith("/models")
    assert client_for(serve(Reply(body={"data": [{"id": "x", "meta": {"n_ctx": 8192}}]}))).context_window() == 8192
    assert client_for(serve(Reply(body={"data": [{"id": "x", "context_length": 16000}]}))).context_window() == 16000


def test_the_context_window_is_unknown_when_the_server_does_not_say_or_fails(serve):
    assert client_for(serve(Reply(body={"data": [{"id": "m"}]}))).context_window() is None
    assert client_for(serve(Reply(body={"data": [{"id": "m", "meta": {"n_ctx": "big"}}]}))).context_window() is None
    assert client_for(serve(Reply(body={"nope": 1}))).context_window() is None
    assert client_for(serve(Reply(status=404, body={"error": "no"}))).context_window() is None
    assert client_for(serve(Reply(raw=b"not json"))).context_window() is None
    assert client_for(serve(Reply(hang_up=True))).context_window() is None
