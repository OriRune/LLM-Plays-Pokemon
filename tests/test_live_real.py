"""A whole run on the real emulator with ``--watch``, through the real window process (dummy video driver)."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
pytest.importorskip("pygame")
from PIL import Image  # noqa: E402

from harness.live.render import WINDOW_SIZE  # noqa: E402


@pytest.mark.rom
@pytest.mark.parametrize("speed", ["0", "16"])
def test_a_real_game_run_with_watch_ends_the_same_as_without(tmp_path, monkeypatch, capsys, rom_path, speed):
    """The real FireRed adapter, a scripted stand-in model, and the real window process."""
    from harness.__main__ import main
    from harness.core.runlog import read_trial
    from tests.test_loop import ScriptedModel, reply

    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    script = [
        reply([{"button": "UP", "count": 3}, {"button": "RIGHT", "count": 2}], note="stairs?"),
        reply([{"button": "A"}, {"button": "START"}, {"button": "B"}]),
        reply([{"button": "DOWN", "count": 6}]),
        reply([{"button": "LEFT", "count": 4}, {"button": "A", "count": 2}]),
    ]
    records = {}
    for name, extra in (("plain", []), ("watched", ["--watch", "--watch-speed", speed])):
        cfg = tmp_path / f"{name}.toml"
        cfg.write_text(
            f'[run]\nrom_path = "{rom_path}"\nruns_dir = "{tmp_path / name}"\nscenario = "s1"\ntrials = 1\nbase_seed = 3\n'
            '[help]\npreset = "baseline"\nauto_advance_text = false\n'
        )
        monkeypatch.setenv("HARNESS_WATCH_SNAPSHOT", str(tmp_path / f"{name}.png"))
        code = main(["run", str(cfg), "--budget", "4", *extra], model_factory=lambda cfg: ScriptedModel(script))
        assert code == 0, capsys.readouterr().err
        run_dir = next(p for p in (tmp_path / name).iterdir() if p.is_dir())
        records[name] = read_trial(run_dir / "trial_1")
    err = capsys.readouterr().err
    assert "not watched" not in err and "without it" not in err
    plain, watched = records["plain"], records["watched"]
    assert plain.trial["turns_played"] == watched.trial["turns_played"] == 4
    assert plain.trial["idle_frames"] == watched.trial["idle_frames"]
    for a, b in zip(plain.records, watched.records):
        assert (a.reply_raw, a.executed, a.stop_event, a.feedback, a.frame, a.facts, a.prompt) == (
            b.reply_raw, b.executed, b.stop_event, b.feedback, b.frame, b.facts, b.prompt)
    assert any(r.executed for r in plain.records)  # the script really pressed things
    for turn in range(1, 5):
        assert (plain.path / "frames" / f"{turn:06d}.png").read_bytes() == (watched.path / "frames" / f"{turn:06d}.png").read_bytes()
    picture = Image.open(tmp_path / "watched.png").convert("RGB")  # the window's last picture: the game and the panel
    assert picture.size == WINDOW_SIZE and len(picture.getcolors(1 << 24)) > 100
