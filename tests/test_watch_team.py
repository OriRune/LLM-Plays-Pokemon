"""WP8.6 end to end: the team and the icons from the real game through the CLI, and the context window plumbing.

The real-game test runs a scripted stand-in model from S3 (Charmander is in the party) once plain and once with
``--watch`` (the real window process, dummy video driver). It shows that the turn events carry the team, the
icon is written once per trial from the ROM, the watched run is byte-identical in what it records, and the
window's last picture shows the party row. Nothing here calls a real model server.
"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
pygame = pytest.importorskip("pygame")
from PIL import Image  # noqa: E402

from harness.__main__ import _context_window, main  # noqa: E402
from harness.core.runlog import read_trial  # noqa: E402
from tests.test_loop import ScriptedModel, reply  # noqa: E402


def test_the_context_window_is_asked_of_models_that_can_say_and_never_breaks_the_run():
    class Says:
        def context_window(self):
            return 32768

    class Fails:
        def context_window(self):
            raise RuntimeError("no server")

    class Odd:
        def __init__(self, value):
            self.value = value

        def context_window(self):
            return self.value

    assert _context_window(Says()) == 32768
    assert _context_window(object()) is None and _context_window(ScriptedModel([""])) is None   # a stand-in model has no server
    assert _context_window(Fails()) is None
    assert [_context_window(Odd(v)) for v in (None, 0, -5, True, "big", 1.5)] == [None] * 6


def test_the_window_is_told_the_context_window_only_with_watch(tmp_path, monkeypatch):
    from tests.test_runner import Game

    asked, hello = [], []

    class Model(ScriptedModel):
        def context_window(self):
            asked.append(1)
            return 65536

    import harness.__main__ as entry

    monkeypatch.setattr(entry, "open_watch_session", lambda config, speed, stream=None, context_window=None: hello.append(context_window))
    cfg = tmp_path / "c.toml"
    cfg.write_text(f'[run]\nrom_path = "unused.gba"\nruns_dir = "{tmp_path / "runs"}"\nscenario = "c1_walk"\ntrials = 1\nbase_seed = 7\n')
    assert main(["run", str(cfg)], adapter_factory=lambda c: Game(5), model_factory=lambda c: Model([reply([{"button": "RIGHT"}])])) == 0
    assert asked == [] and hello == []                                      # no --watch: no request to the server
    assert main(["run", str(cfg), "--watch"], adapter_factory=lambda c: Game(5), model_factory=lambda c: Model([reply([{"button": "RIGHT"}])])) == 0
    assert asked == [1] and hello == [65536]


@pytest.mark.rom
def test_a_real_run_logs_the_team_writes_each_icon_once_and_shows_the_party_row(tmp_path, monkeypatch, capsys, rom_path):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    script = [reply([{"button": "A"}]), reply([{"button": "B"}]), reply([{"button": "DOWN"}]), reply([{"button": "A"}])]
    runs = {}
    for name, extra in (("plain", []), ("watched", ["--watch", "--watch-speed", "0"])):
        cfg = tmp_path / f"{name}.toml"
        cfg.write_text(f'[run]\nrom_path = "{rom_path}"\nruns_dir = "{tmp_path / name}"\nscenario = "s3"\ntrials = 1\nbase_seed = 3\n'
                       '[help]\npreset = "baseline"\n')
        monkeypatch.setenv("HARNESS_WATCH_SNAPSHOT", str(tmp_path / f"{name}.png"))
        code = main(["run", str(cfg), "--budget", "4", *extra], model_factory=lambda c: ScriptedModel(script))
        assert code == 0, capsys.readouterr().err
        run_dir = next(p for p in (tmp_path / name).iterdir() if p.is_dir())
        runs[name] = read_trial(run_dir / "trial_1")
    err = capsys.readouterr().err
    assert "not watched" not in err and "without it" not in err
    plain, watched = runs["plain"], runs["watched"]
    for run in (plain, watched):
        assert len(run.records) == 4
        for r in run.records:
            team = r.extra["team"]
            assert len(team) == 1 and team[0]["name"] == "Charmander" and team[0]["hp"] == team[0]["hp_max"] > 0 and team[0]["status"] == []
            assert team[0]["icon_key"] == "4" and r.extra["opposing"] == []
        names = sorted(p.name for p in (run.path / "icons").iterdir())                  # once per trial, not once per turn
        assert [n for n in names if not n.startswith("badge")] == ["4.png"]
        assert [n for n in names if n.startswith("badge")] == [f"badge-{i}.png" for i in range(8)]   # the hud's badges (WP8.32)
    a, b = plain.records, watched.records
    assert [(r.reply_raw, r.executed, r.feedback, r.frame, r.prompt, r.extra["team"]) for r in a] == \
           [(r.reply_raw, r.executed, r.feedback, r.frame, r.prompt, r.extra["team"]) for r in b]
    assert (plain.path / "icons" / "4.png").read_bytes() == (watched.path / "icons" / "4.png").read_bytes()
    icon = Image.open(watched.path / "icons" / "4.png")
    assert icon.size == (32, 32) and icon.mode == "RGBA"
    assert all("icon" not in r.prompt.lower() for r in a)                    # the picture and the party row are for the watcher only
    # the window's last picture: the party row under the game holds a green HP bar and the orange of Charmander's icon
    picture = Image.open(tmp_path / "watched.png").convert("RGB")
    row = picture.crop((0, 486, 720, 546))
    pixels = [row.getpixel((x, y)) for y in range(row.height) for x in range(row.width)]
    assert any(p == (88, 200, 112) for p in pixels), "no green HP bar in the party row"
    assert any(p[0] > 200 and 90 < p[1] < 170 and p[2] < 90 for p in pixels), "no orange icon in the party row"
    picture.save(tmp_path / "watched_s3.png")
