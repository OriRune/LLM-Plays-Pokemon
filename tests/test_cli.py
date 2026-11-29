"""The command line against the fake corridor game. No ROM, no emulator; the only server is a fake one started here."""
from __future__ import annotations

import json
import os
import signal
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from harness.__main__ import main
from harness.core.runlog import read_trial
from tests.test_loop import RIGHT, ScriptedModel, reply
from tests.test_runner import STAY, Game


def write_config(tmp_path, extra="", run_extra=""):
    path = tmp_path / "cfg.toml"
    path.write_text(
        f'[run]\nrom_path = "unused.gba"\nruns_dir = "runs"\nscenario = "c1_walk"\ntrials = 3\nbase_seed = 100\n{run_extra}\n{extra}\n'
    )
    return path


def run_cli(args, *, model=None, game_class=Game, length=5, capsys=None, games=None):
    def adapter_factory(config):
        game = game_class(length)
        if games is not None:
            games.append(game)
        return game

    code = main([str(a) for a in args], adapter_factory=adapter_factory,
                model_factory=(lambda cfg: model) if model is not None else None)
    out, err = capsys.readouterr() if capsys else ("", "")
    return code, out, err


def only_run(tmp_path) -> Path:
    runs = [p for p in (tmp_path / "runs").iterdir() if p.is_dir()]
    assert len(runs) == 1
    return runs[0]


def test_run_end_to_end_with_overrides(tmp_path, capsys):
    cfg = write_config(tmp_path)
    code, out, err = run_cli(
        ["run", cfg, "--scenario", "c1", "--trials", "2", "--preset", "pixels_only", "--model-name", "m1",
         "--seed", "50", "--budget", "9"],
        model=ScriptedModel([RIGHT]), capsys=capsys,
    )
    assert code == 0, err
    run_dir = only_run(tmp_path)
    assert f"Run folder: {run_dir}" in out
    assert "trial 1/2: passed after 5 turns (seed 51," in out and "trial 2/2: passed after 5 turns (seed 52," in out
    assert "Passed     2 / 2 (100.0%)" in out and "Scenario   c1_walk" in out and "pixels_only" in out
    config_text = (run_dir / "config.toml").read_text()  # overrides are validated and recorded
    for line in ('name = "m1"', "base_seed = 50", "trials = 2", 'scenario = "c1_walk"', 'preset = "pixels_only"'):
        assert line in config_text
    assert "ram_facts = false" in config_text
    summary = json.loads((run_dir / "summary.json").read_text())
    assert summary["identity"]["scenario"]["budget_turns"] == 9 and summary["identity"]["scenario"]["budget_overridden"]
    assert summary["identity"]["help"]["preset"] == "pixels_only" and summary["identity"]["trials"]["base_seed"] == 50
    assert [r["seed"] for r in summary["trials"]] == [51, 52]
    assert "[t1 #1]" not in out  # no per-turn lines without --verbose


def test_verbose_prints_a_line_per_turn(tmp_path, capsys):
    code, out, _ = run_cli(["run", write_config(tmp_path), "--trials", "1", "-v"],
                           model=ScriptedModel([reply([{"button": "UP"}]), RIGHT]), capsys=capsys)
    assert code == 0
    turn_lines = [line for line in out.splitlines() if line.startswith("  [t1 #")]
    assert len(turn_lines) == 6  # UP (blocked), then five RIGHT
    assert "UP !blocked" in turn_lines[0] and "overworld" in turn_lines[0] and "Now at x=0." in turn_lines[0]
    assert "RIGHT" in turn_lines[1] and "*reached_end" in turn_lines[-1]


def test_a_split_result_runs_the_extra_trials_from_the_command_line(tmp_path, capsys):
    class FirstTrialPasses:
        def __init__(self):
            self.models = {}

        def complete(self, messages, *, seed, schema=None, max_tokens=None):  # trial 1's seeds are all derived from seed 101
            from harness.core.loop import call_seed

            trial1 = any(seed == call_seed(101, t, a) for t in range(1, 20) for a in (0, 1))
            return ScriptedModel([RIGHT if trial1 else STAY]).complete(messages, seed=seed)

    code, out, _ = run_cli(["run", write_config(tmp_path)], model=FirstTrialPasses(), capsys=capsys)
    assert code == 0 and "Split result (1 of 3 counted trials passed): running 2 extra trials" in out
    assert "trial 5/5:" in out and "Passed     1 / 5" in out


def test_summary_command_regenerates_and_prints(tmp_path, capsys):
    run_cli(["run", write_config(tmp_path), "--trials", "1"], model=ScriptedModel([RIGHT]), capsys=capsys)
    run_dir = only_run(tmp_path)
    (run_dir / "summary.json").unlink()
    code, out, _ = run_cli(["summary", run_dir], capsys=capsys)
    assert code == 0 and "Passed     1 / 1" in out and (run_dir / "summary.json").exists()
    code, _, err = run_cli(["summary", tmp_path / "nowhere"], capsys=capsys)
    assert code == 2 and "not a folder" in err
    code, _, err = run_cli(["summary", tmp_path], capsys=capsys)  # a folder with no config.toml
    assert code == 2 and "config.toml" in err


def test_scenarios_command_lists_names_states_milestones_and_budgets(tmp_path, capsys):
    code, out, _ = run_cli(["scenarios", write_config(tmp_path)], capsys=capsys)
    assert code == 0
    assert "c1_walk" in out and "walk.state" in out and "reached_end" in out and "(none: open run)" in out
    line = next(line for line in out.splitlines() if "c1_walk" in line)
    assert line.startswith("*") and line.split()[3:5] == ["reached_end", "8"]
    assert "* selected by" in out


def test_real_scenarios_table_needs_no_emulator(capsys):
    code = main(["scenarios"])  # the default path reads harness.gen3.scenarios directly
    out = capsys.readouterr().out
    assert code == 0 and "s1_leave_home" in out and "left_house" in out and "open_run" in out and "5000" in out


def test_replay_command_reproduces_and_reports_a_divergence(tmp_path, capsys):
    run_cli(["run", write_config(tmp_path), "--trials", "1"],
            model=ScriptedModel([reply([{"button": "UP"}]), RIGHT]), capsys=capsys)
    trial_dir = only_run(tmp_path) / "trial_1"
    games: list[Game] = []
    code, out, err = run_cli(["replay", trial_dir], capsys=capsys, games=games)
    assert code == 0, err
    assert "Trial reproduces: 6 turns replayed" in out
    assert games[0].started_with == ("c1_walk", read_trial(trial_dir).trial["idle_frames"])

    path = trial_dir / "turns.jsonl"
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    lines[2]["feedback"] = "Now at x=7."
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    code, out, _ = run_cli(["replay", trial_dir], capsys=capsys)
    assert code == 1
    assert "DIVERGES" in out and "turn 3: feedback: log has 'Now at x=7.', replay got 'Now at x=2.'" in out
    code, _, err = run_cli(["replay", tmp_path / "nowhere"], capsys=capsys)
    assert code == 2


def test_compare_command_prints_one_row_per_run(tmp_path, capsys):
    cfg = write_config(tmp_path)
    run_cli(["run", cfg, "--model-name", "alpha", "--trials", "2"], model=ScriptedModel([RIGHT]), capsys=capsys)
    run_cli(["run", cfg, "--model-name", "beta", "--preset", "pixels_only", "--trials", "2"],
            model=ScriptedModel([STAY]), capsys=capsys)
    dirs = sorted((tmp_path / "runs").iterdir())
    code, out, _ = run_cli(["compare", *dirs], capsys=capsys)
    assert code == 0
    rows = out.splitlines()
    assert rows[0].split()[:6] == ["model", "preset", "scenario", "passed", "median", "turns"]
    alpha = next(r for r in rows if r.startswith("alpha")).split()
    beta = next(r for r in rows if r.startswith("beta")).split()
    assert alpha[1:4] == ["baseline", "c1_walk", "2/2"] and alpha[4] == "5.0"
    assert beta[1:4] == ["pixels_only", "c1_walk", "0/2"] and beta[4] == "n/a"
    code, _, err = run_cli(["compare", dirs[0], tmp_path / "nowhere"], capsys=capsys)
    assert code == 2


# --------------------------------------------------------------------------
# Failures: exit codes and messages
# --------------------------------------------------------------------------


def test_unknown_scenario_exits_3_and_lists_the_names(tmp_path, capsys):
    code, _, err = run_cli(["run", write_config(tmp_path), "--scenario", "s9"], model=ScriptedModel([RIGHT]), capsys=capsys)
    assert code == 3 and "unknown scenario 's9'" in err and "c1_walk, c2_other, open_run" in err
    assert not (tmp_path / "runs").exists()


@pytest.mark.parametrize("args, needle", [
    (["--trials", "0"], "run.trials"),
    (["--preset", "mega"], "help.preset"),
    (["--base-url", "http://example.com/v1"], "model.base_url"),
    (["--seed", "-1"], "run.base_seed"),
    (["--budget", "0"], "budget"),
])
def test_configuration_errors_exit_2(tmp_path, capsys, args, needle):
    code, _, err = run_cli(["run", write_config(tmp_path), *args], model=ScriptedModel([RIGHT]), capsys=capsys)
    assert code == 2 and needle in err
    assert not (tmp_path / "runs").exists()


def test_a_bad_config_file_and_a_usage_error_exit_2(tmp_path, capsys):
    bad = tmp_path / "bad.toml"
    bad.write_text("[run]\ntrails = 3\n")
    code, _, err = run_cli(["run", bad], capsys=capsys)
    assert code == 2 and "Did you mean 'trials'" in err
    code, _, err = run_cli(["run", tmp_path / "missing.toml"], capsys=capsys)
    assert code == 2 and "not found" in err
    assert run_cli(["frobnicate"], capsys=capsys)[0] == 2


def test_a_rom_the_adapter_refuses_exits_4(tmp_path, capsys):
    def refuse(config):
        raise RuntimeError("unsupported ROM: found game code 'XXXX'")

    code = main(["run", str(write_config(tmp_path))], adapter_factory=refuse, model_factory=lambda cfg: ScriptedModel([RIGHT]))
    err = capsys.readouterr().err
    assert code == 4 and "unsupported ROM" in err and not (tmp_path / "runs").exists()


def test_missing_gen3_adapter_or_rom_is_an_adapter_error_not_a_traceback(tmp_path, capsys):
    code = main(["run", str(write_config(tmp_path)), "--trials", "1"], model_factory=lambda cfg: ScriptedModel([RIGHT]))
    err = capsys.readouterr().err
    assert code == 4 and err.startswith("error: ") and "Traceback" not in err


class FakeServer:
    """A fake OpenAI-compatible server: /models lists one model, /chat/completions answers with RIGHT."""

    def __init__(self):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, body):
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                outer.requests.append(("GET", self.path))
                self._send({"data": [{"id": "fake-model"}]})

            def do_POST(self):
                outer.requests.append(("POST", self.path))
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                self._send({"model": "fake-model", "choices": [{"index": 0, "finish_reason": "stop",
                            "message": {"role": "assistant", "content": RIGHT}}],
                            "usage": {"prompt_tokens": 500, "completion_tokens": 20}})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def test_the_real_model_client_against_a_fake_server(tmp_path, capsys):
    with FakeServer() as server:
        cfg = write_config(tmp_path, extra=f'[model]\nbase_url = "{server.url}"\nname = "fake-model"\nconnection_retries = 0\n')
        code, out, err = run_cli(["run", cfg, "--trials", "1"], capsys=capsys)  # default model factory: ModelClient
    assert code == 0, err
    assert server.requests[0] == ("GET", "/v1/models")  # reachability is checked before the first turn
    assert sum(1 for method, _ in server.requests if method == "POST") == 5
    assert "Passed     1 / 1" in out and "prompt 500, completion 20 per turn" in out


def test_a_server_that_is_not_there_exits_5_before_any_trial(tmp_path, capsys):
    server = FakeServer()
    server.thread.start()
    url = server.url
    server.stop()  # the address now refuses connections
    cfg = write_config(tmp_path, extra=f'[model]\nbase_url = "{url}"\nconnection_retries = 0\n')
    code, out, err = run_cli(["run", cfg], capsys=capsys)
    assert code == 5 and "cannot be reached" in err and "Run folder" not in out
    assert not (tmp_path / "runs").exists()  # no trial was burned, no folder made


def test_ctrl_c_finishes_the_turn_writes_the_summary_and_exits(tmp_path, capsys):
    class CtrlCOnThirdCall(ScriptedModel):
        def complete(self, messages, *, seed, schema=None, max_tokens=None):
            response = super().complete(messages, seed=seed, schema=schema)
            if len(self.calls) == 3:
                os.kill(os.getpid(), signal.SIGINT)  # the operator presses Ctrl-C during turn 3
            return response

    previous = signal.getsignal(signal.SIGINT)
    code, out, err = run_cli(["run", write_config(tmp_path)], model=CtrlCOnThirdCall([RIGHT]), capsys=capsys)
    assert signal.getsignal(signal.SIGINT) is previous  # the handler is put back
    assert code == 130 and "finishing the current turn" in err and "interrupted" in err
    run_dir = only_run(tmp_path)
    trial = read_trial(run_dir / "trial_1")
    assert trial.trial["end_reason"] == "stopped" and trial.trial["turns_played"] == 3
    assert [r.turn for r in trial.records] == [1, 2, 3]  # the turn in progress was logged first
    summary = json.loads((run_dir / "summary.json").read_text())
    assert summary["run"]["complete"] is False and not (run_dir / "trial_2").exists()
    assert summary["aggregate"]["trials"]["excluded"]["stopped"] == 1 and "INCOMPLETE" in out


def test_no_stream_overrides_the_configs_stream_setting_and_nothing_else_changes_without_watch(tmp_path, capsys):
    cfg = write_config(tmp_path, extra="[model]\nstream = true\n")
    code, _, err = run_cli(["run", cfg, "--trials", "1"], model=ScriptedModel([RIGHT]), capsys=capsys)
    assert code == 0, err
    assert "stream = true" in (only_run(tmp_path) / "config.toml").read_text()  # no --watch: the config's own setting stands
    code, _, err = run_cli(["run", cfg, "--trials", "1", "--no-stream"], model=ScriptedModel([RIGHT]), capsys=capsys)
    assert code == 0, err
    runs = [p for p in (tmp_path / "runs").iterdir() if p.is_dir()]
    assert len(runs) == 2 and sorted("stream = true" in (r / "config.toml").read_text() for r in runs) == [False, True]
