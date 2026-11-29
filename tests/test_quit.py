"""Save and quit (WP8.11) on the fake game: the operator's ``quit`` (running and paused), its log and
replay, the closing lines of ``run`` for every way it ends, the command that continues it, and the
watch window's Ctrl+Q and end-of-trial banner (off-screen). No ROM, no emulator, no server.
"""
from __future__ import annotations

import glob
import json
import os
import signal
from pathlib import Path

import pytest

from harness.__main__ import _parser, continue_command, main
from harness.core.interfaces import Scenario
from harness.core.loop import Operator, run_trial
from harness.core.model_client import ModelError
from harness.core.operator import write_command
from harness.core.runlog import RunLog, read_trial
from harness.core.runner import replay_trial, resume_run
from harness.core.saves import closing_lines, last_logged_turn, newest_checkpoint
from tests.test_loop import RIGHT, ScriptedModel
from tests.test_operator import play
from tests.test_resume import SaveGame, cli, config_for, write_cli_config

SCENARIO = Scenario("c", "c", Path("x.state"), None, 6)


class Quitting(ScriptedModel):
    """Sends ``quit`` while the model is thinking about turn ``at`` (the operator found it in the window)."""

    def __init__(self, script, operator_dir, at):
        super().__init__(script)
        self.operator_dir, self.at = operator_dir, at

    def complete(self, messages, **kw):
        if len(self.calls) == self.at - 1:
            write_command(self.operator_dir, "quit")
        return super().complete(messages, **kw)


def quit_while_running(tmp_path, at=2, budget=6):
    config = config_for(tmp_path, kb=False)
    trial = RunLog(config).trial(1, seed=11, idle_frames=0)
    model = Quitting([RIGHT], trial.path / "operator", at)
    game = SaveGame(9)
    events = []
    result = run_trial(config, game, model, trial, Scenario("c", "c", tmp_path / "x.state", None, budget), seed=11,
                       idle_frames=0, sleep=lambda s: None, observer=lambda n, d: events.append((n, d)))
    return config, trial, game, model, result, events


# --------------------------------------------------------------------------
# the operator command
# --------------------------------------------------------------------------


def test_quit_while_running_saves_after_the_turn_in_progress_and_stops_the_trial(tmp_path):
    config, trial, game, model, result, events = quit_while_running(tmp_path)
    assert result.end_reason == "stopped" and result.turns == 2 and len(model.calls) == 2 and game.x == 2
    data = read_trial(trial.path)
    assert data.trial["end_reason"] == "stopped" and data.trial["turns_played"] == 2
    assert data.trial["assisted"] is False and data.trial["intervention_count"] == 0  # a save and a quit help nobody
    assert [(e["kind"], e["turn"]) for e in data.interventions] == [("save", 2), ("quit", 2)]
    assert [r.turn for r in data.records] == [1, 2]
    cp = trial.checkpoints_dir / "manual_000002.state"
    assert cp.exists() and cp.with_name(cp.name + ".loop.json").exists()
    assert json.loads(cp.read_text()) == {"x": 2}
    end = [d for n, d in events if n == "trial_end"][0]
    assert end["end_reason"] == "stopped" and end["quit"] is True and end["last_turn"] == 2
    assert end["saved_turn"] == 2 and end["saved_file"].endswith(".state")
    assert any(n == "checkpoint" and d["reason"] == "manual" and d["turn"] == 2 for n, d in events)


def test_quit_while_paused_acts_at_once_and_leaves_the_game_alone(tmp_path):
    result, game, model, trial, script = play(tmp_path, [RIGHT], [[("step", "")], [("quit", "")]], budget=5)
    assert script.waits == 2 and result.end_reason == "stopped" and result.turns == 1
    assert game.x == 1 and len(model.calls) == 1
    assert (trial.checkpoints_dir / "manual_000001.state").exists()
    data = read_trial(trial.path)
    assert data.trial["assisted"] is False and data.trial["end_reason"] == "stopped"
    assert [e["kind"] for e in data.interventions] == ["save", "quit"]


def test_quit_before_the_first_turn_saves_the_start(tmp_path):
    result, game, model, trial, _ = play(tmp_path, [RIGHT], [[("quit", "")]], budget=5)
    assert result.end_reason == "stopped" and result.turns == 0 and model.calls == []
    assert (trial.checkpoints_dir / "manual_000000.state").exists()
    assert read_trial(trial.path).trial["assisted"] is False


def test_quit_ends_a_manual_burst_first(tmp_path):
    result, game, model, trial, _ = play(tmp_path, [RIGHT], [[("press", "RIGHT RIGHT"), ("quit", "")]], budget=5)
    data = read_trial(trial.path)
    assert result.end_reason == "stopped" and [r.turn for r in data.records] == [1]
    assert data.records[0].intervention.kind == "manual"
    assert (trial.checkpoints_dir / "manual_000001.state").exists() and game.x == 2


def test_the_trial_stopped_by_quit_resumes_and_replays(tmp_path):
    config, trial, game, model, result, _ = quit_while_running(tmp_path, at=3)
    cp = newest_checkpoint(trial.path)
    assert cp.turn == 3
    outcome = resume_run(config, lambda: SaveGame(9), ScriptedModel([RIGHT]), cp, budget_turns=2, check_model=False)
    assert [r.turn for r in read_trial(outcome.run_dir / "trial_1").records] == [4, 5]
    replayed = replay_trial(trial.path, SaveGame(9), Scenario("c", "c", tmp_path / "x.state", None, 6), idle_frames=0)
    assert replayed.reproduced, replayed.describe()
    assert replayed.turns_replayed == 3


def test_quit_ends_the_run_with_no_further_trials(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    cfg = write_cli_config(tmp_path, "knowledge_base = false\nreflection = false\nnotes = false")
    cfg.write_text(cfg.read_text().replace("trials = 1", "trials = 3"))
    model = QuitFromRun(tmp_path, at=2)
    code, out, err = cli(["run", cfg.name, "--budget", "6"], model, capsys=capsys)
    assert code == 130, err  # interrupted, as after a first Ctrl-C
    run_dir = next(p for p in (tmp_path / "runs").iterdir() if p.is_dir())
    assert sorted(p.name for p in run_dir.glob("trial_*")) == ["trial_1"]
    assert read_trial(run_dir / "trial_1").trial["end_reason"] == "stopped"
    assert (run_dir / "summary.json").exists()


class QuitFromRun(ScriptedModel):
    """A model that asks the running trial (found under ``runs/``) to quit while it thinks about turn ``at``."""

    def __init__(self, root, at, script=(RIGHT,)):
        super().__init__(list(script))
        self.root, self.at = Path(root), at

    def complete(self, messages, **kw):
        if len(self.calls) == self.at - 1:
            for op in glob.glob(str(self.root / "runs" / "*" / "trial_1" / "operator")):
                write_command(op, "quit")
        return super().complete(messages, **kw)


# --------------------------------------------------------------------------
# the closing lines
# --------------------------------------------------------------------------


def lines_of(out):
    return [line for line in out.splitlines() if line.strip()]


def closing_of(out):
    """The closing lines: from "Saved"/"Nothing" to the end of the output."""
    got = lines_of(out)
    start = next(i for i, line in enumerate(got) if line.startswith(("Saved through", "Nothing was saved", "No turn of this")))
    return got[start:]


@pytest.fixture
def here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


def run_cli(here, capsys, extra=(), model=None, config_text=None):
    cfg = write_cli_config(here, "knowledge_base = false\nreflection = false\nnotes = false")
    return cli(["run", cfg.name, *extra], model or ScriptedModel([RIGHT]), capsys=capsys)


def run_dir_of(here) -> Path:
    return next(p for p in (here / "runs").iterdir() if p.is_dir())


def test_closing_lines_after_the_budget(here, capsys):
    code, out, err = run_cli(here, capsys, ["--budget", "4", "-v", "--story"])
    assert code == 0, err
    run = run_dir_of(here)
    tail = closing_of(out)
    assert tail[0] == "Saved through turn 4 (trial_1/checkpoints/turn_000004.state)."  # a tie: the numbered one is preferred
    assert tail[1] == f"To continue: .venv/bin/python -m harness run cfg.toml --resume runs/{run.name} -v --story"
    assert len(tail) == 2 and lines_of(out)[-1] == tail[1]  # last of all


def test_closing_lines_after_a_pass(here, capsys):
    code, out, err = run_cli(here, capsys, ["--budget", "12"])
    assert code == 0, err
    assert closing_of(out)[0].startswith("Saved through turn 9 (trial_1/checkpoints/")
    assert "To continue: .venv/bin/python -m harness run cfg.toml --resume runs/" in closing_of(out)[1]


def test_closing_lines_after_quit(here, capsys):
    code, out, err = run_cli(here, capsys, ["--budget", "6"], model=QuitFromRun(here, 3))
    assert code == 130
    tail = closing_of(out)
    assert tail[0].startswith("Saved through turn 3 (trial_1/checkpoints/") and tail[0].endswith(".state).")
    assert len(tail) == 2 and tail[1].startswith("To continue: ")
    assert "Run folder" in out and "stopped after 3 turns" in out


def test_closing_lines_after_a_first_ctrl_c(here, capsys):
    class FirstCtrlC(ScriptedModel):
        def complete(self, messages, **kw):
            if len(self.calls) == 1:
                os.kill(os.getpid(), signal.SIGINT)  # the handler only sets the flag: the turn finishes
            return super().complete(messages, **kw)

    code, out, err = run_cli(here, capsys, ["--budget", "6"], model=FirstCtrlC([RIGHT]))
    assert code == 130 and "finishing the current turn" in err
    assert closing_of(out)[0] == "Saved through turn 2 (trial_1/checkpoints/turn_000002.state)."


def test_closing_lines_after_a_second_ctrl_c(here, capsys):
    class SecondCtrlC(ScriptedModel):
        def complete(self, messages, **kw):
            if len(self.calls) == 2:  # in the middle of turn 3
                os.kill(os.getpid(), signal.SIGINT)
                os.kill(os.getpid(), signal.SIGINT)
            return super().complete(messages, **kw)

    code, out, err = run_cli(here, capsys, ["--budget", "6"], model=SecondCtrlC([RIGHT]))
    assert code == 130
    tail = closing_of(out)
    assert tail[0] == "Saved through turn 2 (trial_1/checkpoints/turn_000002.state)."  # turn 3 never finished
    assert tail[-1].startswith("To continue: ")


def test_closing_lines_after_an_error(here, capsys):
    err_reply = ModelError("connection", "the server is down")
    code, out, err = run_cli(here, capsys, ["--budget", "10"], model=ScriptedModel([RIGHT, err_reply]))
    run = run_dir_of(here)
    assert read_trial(run / "trial_1").trial["end_reason"] == "error"
    tail = closing_of(out)
    assert tail[0].startswith("Saved through turn ") and tail[-1].startswith("To continue: ")


def test_a_second_ctrl_c_mid_turn_reports_the_lost_turns(tmp_path):
    config = config_for(tmp_path, kb=False)
    trial = RunLog(config).trial(1, seed=11, idle_frames=0)
    run_trial(config, SaveGame(9), ScriptedModel([RIGHT]), trial, Scenario("c", "c", tmp_path / "x.state", None, 4),
              seed=11, idle_frames=0, sleep=lambda s: None)
    for name in ("turn_000004.state", "latest.state"):  # what a kill during turn 4's write would have left out
        for path in trial.checkpoints_dir.glob(name + "*"):
            path.unlink()
    assert last_logged_turn(trial.path) == 4 and newest_checkpoint(trial.path).turn == 2
    got = closing_lines(trial.path, "CMD")
    assert got[0] == "Saved through turn 2 (trial_1/checkpoints/turn_000002.state)."
    assert got[1] == "Lost: turns 3 to 4 were played but not saved; continuing plays them again from turn 2."
    assert got[2] == "To continue: CMD"
    for path in trial.checkpoints_dir.glob("turn_000002.state*"):
        path.unlink()
    assert closing_lines(trial.path, "CMD") == ["Nothing was saved: trial_1 has no checkpoint (no turn was finished)."]


def test_nothing_is_printed_when_no_trial_started(here, capsys):
    cfg = write_cli_config(here)
    code, out, err = cli(["run", cfg.name, "--resume", "nowhere"], ScriptedModel([RIGHT]), capsys=capsys)
    assert code != 0 and "To continue" not in out + err


# --------------------------------------------------------------------------
# the continue command
# --------------------------------------------------------------------------


def test_the_continue_command_repeats_the_flags_and_leaves_out_the_one_shot_ones(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    args = _parser().parse_args([
        "run", "configs/kb full.toml", "--scenario", "S1", "--trials", "1", "--preset", "full", "--model-name", "m",
        "--base-url", "http://x:1/v1", "--seed", "5", "--budget", "10", "-v", "--watch", "--watch-speed", "4",
        "--watch-read-speed", "0", "--no-stream", "--story", "--paused", "--resume", "old", "--fresh-memory"])
    got = continue_command(args, tmp_path / "runs" / "2026_x")
    assert got == (".venv/bin/python -m harness run 'configs/kb full.toml' --resume runs/2026_x --preset full "
                   "--model-name m --base-url http://x:1/v1 --seed 5 --watch-speed 4.0 --watch-read-speed 0.0 -v "
                   "--watch --no-stream --story")
    for left_out in ("--budget", "--paused", "--trials", "--scenario", "--fresh-memory"):
        assert left_out not in got
    plain = _parser().parse_args(["run", "c.toml"])
    assert continue_command(plain, Path("/elsewhere/runs/r")) == ".venv/bin/python -m harness run c.toml --resume /elsewhere/runs/r"


def test_the_printed_command_continues_the_run(here, capsys):
    code, out, err = run_cli(here, capsys, ["--budget", "4"])
    command = next(line for line in out.splitlines() if line.startswith("To continue: "))
    argv = command.split(" -m harness ", 1)[1].split()
    code, out2, err2 = cli([*argv, "--budget", "2", "-v"], ScriptedModel([RIGHT]), capsys=capsys)
    assert code == 0, err2
    assert "[t1 #5]" in out2 and "[t1 #6]" in out2  # the turn numbers go on from the save


def test_the_operator_cli_sends_quit(tmp_path, capsys):
    run_dir = tmp_path / "run"
    (run_dir / "trial_1" / "operator").mkdir(parents=True)
    assert main(["operator", str(run_dir), "quit"]) == 0
    from harness.core.operator import read_commands

    assert [(c.kind, c.text) for c in read_commands(run_dir / "trial_1" / "operator")] == [("quit", "")]
    assert "sent quit" in capsys.readouterr().out


# --------------------------------------------------------------------------
# the watch window
# --------------------------------------------------------------------------

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")


def window_tests():
    pygame = pytest.importorskip("pygame")
    pygame.display.init()
    pygame.font.init()
    return pygame


def started_window(tmp_path):
    from harness.live.window import LiveWindow

    window = LiveWindow(lambda kind, payload: None)
    op = tmp_path / "trial_1" / "operator"
    op.mkdir(parents=True)
    window.state.apply("trial_start", {"trial": 1, "budget_turns": 10, "first_turn": 1, "operator_dir": str(op)}, now=1.0)
    return window, op


def test_ctrl_q_sends_quit_and_the_window_says_it_is_saving(tmp_path):
    pygame = window_tests()
    from harness.core.operator import read_commands
    from tests.test_live_layout import draw

    window, op = started_window(tmp_path)
    assert window.handle_key(pygame.K_q, "q", 0) is False  # a plain q does nothing
    assert read_commands(op) == []
    assert window.handle_key(pygame.K_q, "\x11", pygame.KMOD_LCTRL) is False  # and does not close the window
    assert [(c.kind, c.text) for c in read_commands(op)] == [("quit", "")]
    s = window.state
    assert s.quit_requested and "Saving and stopping after this turn…" in s.status_line(2.0)
    banner = window.painter.banner(s)
    assert banner is not None and banner[0] == "STOPPING" and banner[1] == "Saving and stopping after this turn…"
    draw(window)
    assert window.painter.run_tag(s)[0] == "STOPPING"
    window.handle_key(pygame.K_q, "\x11", pygame.KMOD_RCTRL)  # asked twice: sent once
    assert read_commands(op) == []
    s.blocked = True  # a paused run saves at once
    assert window.painter.banner(s)[1] == "Saving and stopping now…"


def test_a_paused_window_says_it_stops_now(tmp_path):
    pygame = window_tests()
    window, op = started_window(tmp_path)
    window.state.apply("paused", {"paused": True, "turn": 3, "why": "request"}, 2.0)
    window.handle_key(pygame.K_q, "\x11", pygame.KMOD_CTRL)
    assert "Saving and stopping now…" in window.state.status_line(3.0)


@pytest.mark.parametrize("data, head, text, ok", [
    ({"end_reason": "stopped", "turns": 12, "last_turn": 12, "saved_turn": 12, "quit": True}, "STOPPED",
     "Stopped at turn 12. Saved. This window can be closed.", True),
    ({"end_reason": "passed", "turns": 9, "last_turn": 9, "saved_turn": 9}, "PASSED",
     "Passed at turn 9. Saved. This window can be closed.", True),
    ({"end_reason": "budget", "turns": 50, "last_turn": 250, "saved_turn": 250}, "BUDGET REACHED",
     "Budget reached at turn 250. Saved. This window can be closed.", True),
    ({"end_reason": "error", "turns": 5, "last_turn": 5, "saved_turn": 5, "error": "boom"}, "STOPPED BY AN ERROR",
     "Stopped by an error at turn 5. Saved. This window can be closed.", False),
    ({"end_reason": "stopped", "turns": 7, "last_turn": 7, "saved_turn": 5}, "STOPPED",
     "Stopped at turn 7. Saved through turn 5; the turns after it were not saved. This window can be closed.", False),
    ({"end_reason": "stopped", "turns": 0, "last_turn": 0, "saved_turn": None}, "STOPPED",
     "Stopped at turn 0. Nothing was saved. This window can be closed.", False),
])
def test_the_banner_when_the_trial_ends_stays_until_the_window_is_closed(tmp_path, data, head, text, ok):
    pygame = window_tests()
    from harness.live.render import BAD, GOOD
    from tests.test_live_layout import draw

    window, op = started_window(tmp_path)
    window.state.quit_requested = True
    window.state.apply("trial_end", data, now=5.0)
    s = window.state
    assert s.end_banner == (head, text, ok)
    banner = window.painter.banner(s)
    assert banner == (head, text, GOOD if ok else BAD)  # in place of "Saving and stopping"
    for size in ((1280, 720), (1920, 1080)):
        draw(window, size, now=500.0)  # still there long after: nothing fades it
    assert window.painter.banner(s) == banner
    assert window.handle_key(pygame.K_q, "\x11", pygame.KMOD_CTRL) is True  # nothing left to stop: Ctrl+Q closes it


def test_the_key_bar_and_help_name_ctrl_q():
    window_tests()
    from harness.live.render import HELP_LINES
    from harness.live.window import BAR_TEXTS

    assert "Ctrl+Q" in BAR_TEXTS[0] and any(line.startswith("Ctrl+Q") for line in HELP_LINES)
    assert sum("Ctrl+Q" in bar for bar in BAR_TEXTS) >= 4


def test_the_loops_real_events_make_the_window_banner(tmp_path):
    window_tests()
    from harness.live.window import LiveWindow

    config, trial, game, model, result, events = quit_while_running(tmp_path / "q", at=2)
    window = LiveWindow(lambda kind, payload: None)
    for name, data in events:
        window.state.apply(name, data, now=1.0)
    assert window.state.end_banner == ("STOPPED", "Stopped at turn 2. Saved. This window can be closed.", True)
