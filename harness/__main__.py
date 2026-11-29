"""Command line: ``python -m harness <command>``.

The only place that wires the concrete pieces together: the mGBA bridge, the
FireRed adapter, the model client and the core. Everything it does besides
that is in ``harness.core.runner``. ``main`` takes the adapter and model
factories as arguments so the commands can be tested against a fake game.

Commands::

    run CONFIG.toml [--scenario NAME] [--trials N] [--preset NAME] [--model-name NAME]
                    [--base-url URL] [--seed N] [--budget N] [--verbose]
                    [--watch [--watch-speed X]] [--no-stream]
    summary RUN_DIR
    scenarios [CONFIG.toml]
    replay TRIAL_DIR
    compare RUN_DIR [RUN_DIR ...]
    view TRIAL_DIR

``run --watch`` opens a window (in its own process) that shows the game moving beside
the model's reasoning and actions, and turns on ``model.stream`` for that run (recorded in
the run's config.toml) so the reply appears in the window as the model writes it;
``--no-stream`` keeps streaming off. ``view`` opens the same window on a finished trial.

Exit codes: 0 done; 1 a replay diverged; 2 configuration or usage error;
3 unknown scenario; 4 the adapter refused (a ROM it does not know, a missing
file, a missing adapter module); 5 the model server cannot be reached;
130 interrupted (the summary is still written).
"""
from __future__ import annotations

import argparse
import signal
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Sequence

from harness.core.config import Config, ConfigError, apply_overrides, load_config
from harness.core.interfaces import Adapter
from harness.core.model_client import ModelClient, ModelError
from harness.core.runner import (
    AdapterUnavailable,
    RunnerError,
    SummaryError,
    format_compare,
    format_report,
    format_turn_line,
    replay_inputs,
    replay_trial,
    resolve_scenario,
    run_scenario,
    summarise,
    write_summary,
)

EXIT_OK, EXIT_DIVERGED, EXIT_CONFIG, EXIT_INTERRUPTED = 0, 1, 2, 130

AdapterFactory = Callable[[Config], Adapter]
ModelFactory = Callable[[Any], Any]


def gen3_adapter_factory(config: Config, wrap_bridge: Callable[[Any], Any] | None = None) -> Adapter:
    """One FireRed adapter on a fresh emulator. Imported here, not at the top, so
    the other commands work without the emulator or the adapter module.
    ``wrap_bridge`` puts something around the bridge first (the watch window's
    ``WatchedBridge``)."""
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter

    bridge = MgbaBridge(config.run.rom_path)
    return Gen3Adapter(wrap_bridge(bridge) if wrap_bridge is not None else bridge)


def _err(message: str) -> None:
    print(message, file=sys.stderr)


def _out(message: str = "") -> None:
    print(message, flush=True)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m harness", description="LLM Plays Pokémon harness")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run a scenario for N trials and write summary.json")
    run.add_argument("config", type=Path, help="config TOML file")
    run.add_argument("--scenario", help="scenario name or short form (overrides run.scenario)")
    run.add_argument("--trials", type=int, help="number of trials (overrides run.trials)")
    run.add_argument("--preset", help="help preset (overrides help.preset and resets every switch to it)")
    run.add_argument("--model-name", help="model name sent to the server (overrides model.name)")
    run.add_argument("--base-url", help="model server URL (overrides model.base_url)")
    run.add_argument("--seed", type=int, help="base seed (overrides run.base_seed)")
    run.add_argument("--budget", type=int, help="turn budget for each trial, instead of the scenario's")
    run.add_argument("-v", "--verbose", action="store_true", help="print one line per turn")
    run.add_argument("--watch", action="store_true",
                     help="open a window that shows the game and the model's thinking while the run goes on")
    run.add_argument("--watch-speed", type=float, metavar="X",
                     help="game speed in the window, in times real time (default 2; 0 = as fast as possible)")
    run.add_argument("--no-stream", action="store_true",
                     help="read each reply whole, even with --watch (which otherwise streams it into the window); "
                          "overrides model.stream")

    summary = sub.add_parser("summary", help="rebuild summary.json from a run folder and print it")
    summary.add_argument("run_dir", type=Path)

    scenarios = sub.add_parser("scenarios", help="list the scenarios")
    scenarios.add_argument("config", type=Path, nargs="?")

    replay = sub.add_parser("replay", help="re-execute a recorded trial without a model and check it against its log")
    replay.add_argument("trial_dir", type=Path)

    compare = sub.add_parser("compare", help="a table across runs")
    compare.add_argument("run_dirs", type=Path, nargs="+")

    view = sub.add_parser("view", help="open a window on a finished trial, one turn at a time")
    view.add_argument("trial_dir", type=Path, help="a trial folder (runs/<run>/trial_1), or a run folder with one trial")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    adapter_factory: AdapterFactory | None = None,
    model_factory: ModelFactory | None = None,
) -> int:
    """Run one command and return its exit code. ``adapter_factory(config)`` returns a
    fresh adapter (default: the FireRed adapter on mGBA); ``model_factory(config.model)``
    returns a model (default: ``ModelClient``)."""
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:  # argparse exits for --help and for usage errors
        return exc.code if isinstance(exc.code, int) else EXIT_CONFIG
    adapter_factory = adapter_factory or gen3_adapter_factory
    injected = adapter_factory is not gen3_adapter_factory
    try:
        if args.command == "run":
            return _cmd_run(args, adapter_factory, model_factory or ModelClient)
        if args.command == "summary":
            _out(format_report(write_summary(_need_dir(args.run_dir))))
            return EXIT_OK
        if args.command == "scenarios":
            return _cmd_scenarios(args, adapter_factory if injected else None)
        if args.command == "replay":
            return _cmd_replay(args, adapter_factory)
        if args.command == "compare":
            _out(format_compare([summarise(_need_dir(d)) for d in args.run_dirs]))
            return EXIT_OK
        if args.command == "view":
            return _cmd_view(args)
    except ConfigError as exc:
        _err(f"configuration error: {exc}")
        return EXIT_CONFIG
    except RunnerError as exc:
        _err(f"error: {exc}")
        return exc.exit_code
    except KeyboardInterrupt:
        _err("interrupted")
        return EXIT_INTERRUPTED
    return EXIT_CONFIG  # unreachable: argparse requires a command


def _need_dir(path: Path) -> Path:
    if not path.is_dir():
        raise SummaryError(f"{path}: not a folder")
    return path


# --------------------------------------------------------------------------
# run
# --------------------------------------------------------------------------


class _StopFlag:
    """First Ctrl-C: finish the current turn, end the trial as stopped, write the
    summary. A second Ctrl-C raises KeyboardInterrupt at once (the loop then still
    finalises the trial as stopped)."""

    def __init__(self) -> None:
        self.requested = False
        self._previous: Any = None
        self._installed = False

    def __call__(self) -> bool:
        return self.requested

    def _handler(self, signum: int, frame: Any) -> None:
        if self.requested:
            raise KeyboardInterrupt
        self.requested = True
        _err("\nCtrl-C: finishing the current turn, then stopping (press Ctrl-C again to stop at once)")

    def __enter__(self) -> "_StopFlag":
        if threading.current_thread() is threading.main_thread():
            self._previous = signal.signal(signal.SIGINT, self._handler)
            self._installed = True
        return self

    def __exit__(self, *exc: Any) -> None:
        if self._installed:
            signal.signal(signal.SIGINT, self._previous)


def _cmd_run(args: argparse.Namespace, adapter_factory: AdapterFactory, model_factory: ModelFactory) -> int:
    config = load_config(args.config)
    overrides = {
        key: value
        for key, value in {
            "run.scenario": args.scenario,
            "run.trials": args.trials,
            "help.preset": args.preset,
            "model.name": args.model_name,
            "model.base_url": args.base_url,
            "run.base_seed": args.seed,
            # --watch streams the reply into the window; --no-stream (or no --watch) leaves the config's own setting
            "model.stream": False if args.no_stream else (True if args.watch else None),
        }.items()
        if value is not None
    }
    config = apply_overrides(config, overrides)
    if args.watch_speed is not None and not args.watch:
        raise ConfigError("--watch-speed needs --watch")
    if args.watch_speed is not None and args.watch_speed < 0:
        raise ConfigError("--watch-speed must be 0 (as fast as possible) or positive")
    try:
        model = model_factory(config.model)
    except ModelError as exc:
        _err(f"error: {exc.message}")
        return EXIT_CONFIG if exc.kind == "config" else 5

    def on_turn(trial: Any, record: Any) -> None:
        _out(format_turn_line(trial.n, record))

    session = None
    make_adapter: Callable[[], Adapter] = lambda: adapter_factory(config)  # noqa: E731
    if args.watch:
        streaming = config.model.stream and hasattr(model, "on_delta")  # a stand-in model has no stream
        session = open_watch_session(config, 2.0 if args.watch_speed is None else args.watch_speed, stream=streaming)
        if session is not None and streaming:
            model.on_delta = session.on_delta  # the reply, piece by piece, into the window
        if session is not None and adapter_factory is gen3_adapter_factory:
            from harness.emu.watched import WatchedBridge

            def make_adapter() -> Adapter:
                return gen3_adapter_factory(config, lambda bridge: WatchedBridge(bridge, session.sink, session.speed))

    report_text = ""
    try:
        with _StopFlag() as stop:
            outcome = run_scenario(
                config,
                make_adapter,
                model,
                budget_turns=args.budget,
                report=_out,
                on_turn=on_turn if args.verbose else None,
                should_stop=stop,
                observer=session.observer if session is not None else None,
            )
        report_text = format_report(outcome.summary)
        _out()
        _out(report_text)
    finally:
        if session is not None:
            interactive = sys.stdout.isatty() and sys.stdin.isatty()
            linger = bool(report_text) and interactive and session.sink.alive
            if linger:
                _err("The run is over. The watch window stays open; close it (or press Ctrl-C) to exit.")
            session.finish(report_text, wait=linger)
    if outcome.interrupted:
        _err("The run was interrupted; the summary covers the trials that finished.")
        return EXIT_INTERRUPTED
    return EXIT_OK


def open_watch_session(config: Config, speed: float, stream: bool | None = None) -> Any:
    """The watch window for a run, or None (after saying why) when it cannot open.
    ``stream`` says whether replies will arrive piece by piece (default: ``model.stream``)."""
    from harness.live.session import open_session

    hello = {
        "model": config.model.name,
        "preset": config.help.preset,
        "scenario": config.run.scenario,
        "trials": config.run.trials,
        "stream": config.model.stream if stream is None else stream,
    }
    return open_session(hello, speed=speed, warn=_err)


# --------------------------------------------------------------------------
# view
# --------------------------------------------------------------------------


def _cmd_view(args: argparse.Namespace) -> int:
    from harness.live.session import display_available
    from harness.live.viewer import ViewError, resolve_trial_dir, run_viewer

    try:
        trial_dir = resolve_trial_dir(args.trial_dir)
        if not display_available():
            _err("error: no display found (DISPLAY is not set), so there is nowhere to open the window")
            return EXIT_CONFIG
        run_viewer(trial_dir)
    except ViewError as exc:
        _err(f"error: {exc}")
        return EXIT_CONFIG
    return EXIT_OK


# --------------------------------------------------------------------------
# scenarios, replay
# --------------------------------------------------------------------------


def _cmd_scenarios(args: argparse.Namespace, adapter_factory: AdapterFactory | None) -> int:
    config = load_config(args.config) if args.config else None
    if adapter_factory is not None:
        try:
            table = adapter_factory(config or Config()).scenarios()
        except Exception as exc:
            raise AdapterUnavailable(f"{type(exc).__name__}: {exc}") from exc
    else:
        from harness.gen3.scenarios import scenario_table  # the table needs no ROM or emulator

        table = scenario_table()
    selected = None
    if config is not None:
        try:
            class _Table:
                def scenarios(self_inner):
                    return table

            selected = resolve_scenario(_Table(), config.run.scenario).name  # type: ignore[arg-type]
        except RunnerError:
            selected = None
    rows = [["", "name", "start state", "passes when", "budget", "description"]]
    for name, s in table.items():
        rows.append([
            "*" if name == selected else "",
            name,
            Path(s.state_path).name,
            s.pass_milestone or "(none: open run)",
            str(s.budget_turns),
            s.description,
        ])
    widths = [max(len(r[i]) for r in rows) for i in range(5)]
    for r in rows:
        _out("  ".join(c.ljust(w) for c, w in zip(r[:5], widths)) + "  " + r[5])
    if selected:
        _out(f"\n* selected by {args.config}")
    return EXIT_OK


def _cmd_replay(args: argparse.Namespace, adapter_factory: AdapterFactory) -> int:
    trial_dir = _need_dir(args.trial_dir)
    config, scenario_name, idle = replay_inputs(trial_dir)
    try:
        adapter = adapter_factory(config)
    except Exception as exc:
        raise AdapterUnavailable(f"{type(exc).__name__}: {exc}") from exc
    scenario = resolve_scenario(adapter, scenario_name)
    result = replay_trial(trial_dir, adapter, scenario, idle_frames=idle)
    _out(result.describe())
    for note in result.notes:
        _out(f"note: {note}")
    return EXIT_OK if result.reproduced else EXIT_DIVERGED


if __name__ == "__main__":
    sys.exit(main())
