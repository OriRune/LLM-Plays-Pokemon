"""Command line: ``python -m harness <command>``.

The only place that wires the concrete pieces together: the mGBA bridge, the
FireRed adapter, the model client and the core. Everything it does besides
that is in ``harness.core.runner``. ``main`` takes the adapter and model
factories as arguments so the commands can be tested against a fake game.

Commands::

    run CONFIG.toml [--scenario NAME] [--trials N] [--preset NAME] [--model-name NAME]
                    [--base-url URL] [--seed N] [--budget N] [--verbose]
                    [--watch] [--serve] [--watch-speed X] [--watch-read-speed CPS] [--no-stream] [--story]
                    [--resume SOURCE [--fresh-memory] [--changed-from FILE.json]] [--paused]
    watch RUN_OR_TRIAL_DIR
    ui [RUN_OR_RUNS_DIR] [--port N]
    summary RUN_DIR
    scenarios [CONFIG.toml]
    replay TRIAL_DIR
    compare RUN_DIR [RUN_DIR ...]
    view TRIAL_DIR
    save SOURCE NAME [--force] [--config CONFIG.toml]
    saves [CONFIG.toml]
    checkpoints RUN_OR_TRIAL_DIR [--label X] [--unsaved] [--json] [--backfill]
    operator TRIAL_OR_RUN_DIR KIND [TEXT ...]
    story RUN_OR_TRIAL_DIR [--rebuild CONFIG.toml [--out DIR | --write]] [--digest-only [--prompts]]
                           [--interval N] [--partial]
    results [RUNS_DIR] [--out FILE.md] [--html FILE.html] [--probes DIR] [--since YYYYMMDD]

``run --story`` turns on the story of the run (``[story]`` in the config): between turns the model
writes a few plain sentences about each stretch of play into ``trial_N/story.md`` (see
``harness.core.story``). ``story`` prints it; with ``--rebuild CONFIG`` it writes the story of a
finished or running trial from its log instead (following ``resumed_from`` back through earlier runs),
printing it, or writing it to ``--out DIR`` or, with ``--write``, into the trial folder (a story already
there is kept aside). ``--digest-only`` prints what the model would be shown and calls no model.

``run --paused`` starts the (first) trial paused before its first turn. ``operator`` sends a
command to a running trial through its ``operator/`` folder (see ``harness.core.loop.Operator``):
``pause``, ``resume``, ``step``, ``release``, ``press A B UP``, ``hint TEXT``, ``goals "one" "two"``
(one goal per argument; none clears them), ``command TEXT``, ``load CHECKPOINT``, ``save [NAME]``,
``tip TEXT [--places "Mt. Moon,Route 4"] [--turns N]``, ``tip_edit N TEXT [--places ...] [--turns N]``,
``tip_on N``, ``tip_off N``, ``tip_remove N|all`` (WP8.29; the numbers ``status`` lists),
or ``status``. Given a run folder, it uses the newest trial in it.

``run --resume SOURCE`` starts a new run folder with one trial that continues from a
checkpoint, with the model and switches CONFIG says. SOURCE is a save name, a ``.state``
checkpoint, a trial folder (its newest checkpoint) or a run folder (its last trial's
newest checkpoint); see ``harness.core.saves`` and "Resumed runs" in
``harness.core.runner``. The memory of the source (knowledge base or notes, and the
adapter's exploration memory) is carried over unless ``--fresh-memory`` is given.
``--budget`` counts turns after the resume (default: the scenario's with ``--scenario``,
else 1000). ``save`` copies a checkpoint into ``run.saves_dir/NAME``; ``saves`` lists them.
``checkpoints`` lists a trial's checkpoints from ``checkpoints/index.jsonl`` with what each was
saved for (WP5.9: ``harness.core.eventsaves``), back through the runs it was resumed from.

``run --watch`` opens a window (in its own process) that shows the game moving beside
the model's reasoning and actions, and turns on ``model.stream`` for that run (recorded in
the run's config.toml) so the reply appears in the window as the model writes it;
``--no-stream`` keeps streaming off. ``view`` opens the same window on a finished trial.
With the FireRed adapter the window also gets each text box as the game shows it, and before A or B
advances a finished box (pressed by the model or by auto-advance) the picture is held for a
reading time: ``--watch-read-speed`` characters a second (default 25, 0 for no pauses), see
``harness.emu.watched``. The pauses change nothing in the game.

``run --serve`` shares the run on its live bus (``harness.live.bus``): a Unix socket ``live.sock`` in the
run folder and ``live.json`` beside it, with no window. It paces the game and streams the reply as
``--watch`` does, whether or not anyone is attached. ``watch RUN_OR_TRIAL_DIR`` (or a folder of runs: the
newest live one) opens the watch window on such a run: it shows the last 200 turns first, then the live
game; closing it leaves the run going, and it can be opened again. Its keys write the trial's operator
queue as the ``--watch`` window's do. ``--watch --serve`` gives both: the window as before, and the bus.

``app`` (WP8.63, ``harness.app``) is the same server for a person who has never used a terminal: a start page
(``/start``) for the game file, the AI, the help level and Play, with everything it keeps in ``--data DIR``.

``ui [RUN_OR_RUNS_DIR]`` (default ``runs``) serves the web viewer (``harness.web``) on 127.0.0.1: it prints
an address with a token to open in a browser on this computer, attaches to the live run (a run started with
``--serve``; in a folder of runs, the newest live one), shows the end when the run ends and attaches to a run
started later. Ctrl-C stops the viewer; the run goes on. ``--port`` picks the port (default: a free one).

Exit codes: 0 done; 1 a replay diverged; 2 configuration or usage error;
3 unknown scenario; 4 the adapter refused (a ROM it does not know, a missing
file, a missing adapter module); 5 the model server cannot be reached;
130 interrupted (the summary is still written).
"""
from __future__ import annotations

import argparse
import json
import shlex
import signal
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Sequence

from harness.core.config import Config, ConfigError, apply_overrides, load_config
from harness.core.interfaces import Adapter
from harness.core.model_client import ModelClient, ModelError
from harness.core.interfaces import Scenario
from harness.core.loop import call_seed, start_from_checkpoint
from harness.core.runlog import scrub_home
from harness.core.story import (
    STORY_DATA_FILE,
    STORY_SEED_OFFSET,
    build_digest,
    build_story_prompt,
    collect_beats,
    cut_stretches,
    format_story,
    prompt_text,
    read_story_chain,
    rebuild_story,
    write_story_files,
)
from harness.core.runner import (
    RESUME_SCENARIO,
    AdapterUnavailable,
    RunnerError,
    SummaryError,
    format_compare,
    format_report,
    format_turn_line,
    read_run_config,
    replay_inputs,
    replay_trial,
    resolve_scenario,
    resume_inputs,
    resume_run,
    run_scenario,
    summarise,
    write_summary,
)
from harness.core.saves import SaveError, closing_lines, describe_source, format_saves, list_saves, resolve_source, source_info, write_save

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
    return Gen3Adapter(wrap_bridge(bridge) if wrap_bridge is not None else bridge, map_style=config.prompt.map_style,
                       menu_choice=config.help.menu_choice, choice_types=config.prompt.choice_types,
                       states_dir=config.run.states_dir, naming=config.help.naming)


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
    run.add_argument("--serve", action="store_true",
                     help="share the run on a live bus (live.sock and live.json in the run folder), with no window: "
                          "`python -m harness watch RUN_DIR` opens a window on it at any time, and closing that "
                          "window leaves the run going. With --watch: the window as before, and the bus too")
    run.add_argument("--watch-speed", type=float, metavar="X",
                     help="with --watch or --serve: game speed, in times real time (default 2; 0 = as fast as possible)")
    run.add_argument("--watch-read-speed", type=float, metavar="CPS",
                     help="with --watch or --serve: before a finished text box is advanced, hold the picture long enough to read "
                          "it at this many characters a second (0.8 to 4 s a box, less above speed x2, none at max; "
                          "default 25; 0 = no pauses)")
    run.add_argument("--no-stream", action="store_true",
                     help="read each reply whole, even with --watch or --serve (which otherwise stream it to the watchers); "
                          "overrides model.stream")
    run.add_argument("--resume", metavar="SOURCE",
                     help="continue from a save: a save name, a .state checkpoint, a trial folder or a run folder "
                          "(one trial, in a new run folder; turn numbers go on from the save)")
    run.add_argument("--fresh-memory", action="store_true",
                     help="with --resume: start with empty goals, memory entries, notes and exploration memory")
    run.add_argument("--story", action="store_true",
                     help="write the story of the run: a few sentences per stretch of play in trial_N/story.md "
                          "(turns on [story] enabled)")
    run.add_argument("--paused", action="store_true",
                     help="hold before the first turn until resumed (Space in the watch window, or `operator DIR resume`)")
    run.add_argument("--changed-from", type=Path, metavar="FILE.json",
                     help="with --resume: a JSON object recorded in run.json as changed_from (the settings page writes it "
                          "when a run goes on with other settings: the old config file and what differs)")

    operator = sub.add_parser("operator", help="send a command to a running trial (pause, resume, step, press, hint, goals, ...)")
    operator.add_argument("trial_dir", type=Path, help="the running trial's folder, or its run folder (the newest trial)")
    operator.add_argument("kind", choices=("pause", "resume", "step", "release", "press", "hint", "hint_end", "goals", "side_goals", "set_aside", "pinned", "command",
                                           "load", "save", "quit", "status", "tip", "tip_edit", "tip_on", "tip_off", "tip_remove",
                                           "cards", "inspect_start", "inspect_press", "inspect_end"))
    operator.add_argument("text", nargs="*", help="buttons for press; the text for hint and command; one goal per argument "
                                                  "for goals, side_goals, set_aside and pinned; a checkpoint file name for load; a save name for save "
                                                  "(quit: save and stop the run after this turn); the tip's text for tip; a tip's number "
                                                  "then its new text for tip_edit; a tip's number for tip_on, tip_off and tip_remove (or all)")
    operator.add_argument("--places", default=None,
                          help="tip, tip_edit, hint: show it only in these places, comma-separated (\"Mt. Moon,Route 4\")")
    operator.add_argument("--turns", type=int, default=None,
                          help="tip, tip_edit: the tip ends after it was shown on this many model turns; "
                               "hint: show it in this many prompts (default prompt.hint_turns, 10)")

    summary = sub.add_parser("summary", help="rebuild summary.json from a run folder and print it")
    summary.add_argument("run_dir", type=Path)

    scenarios = sub.add_parser("scenarios", help="list the scenarios")
    scenarios.add_argument("config", type=Path, nargs="?")

    replay = sub.add_parser("replay", help="re-execute a recorded trial without a model and check it against its log")
    replay.add_argument("trial_dir", type=Path)

    compare = sub.add_parser("compare", help="a table across runs")
    compare.add_argument("run_dirs", type=Path, nargs="+")

    watch = sub.add_parser("watch", help="open the watch window on a live run started with --serve; closing it leaves the run going")
    watch.add_argument("run_dir", type=Path,
                       help="the run folder (or a trial folder in it, or a folder of runs: the newest live one)")

    ui = sub.add_parser("ui", help="serve the web viewer of a live run (started with --serve) on 127.0.0.1")
    ui.add_argument("run_dir", type=Path, nargs="?", default=Path("runs"),
                    help="a run folder, a trial folder, or a folder of runs (the newest live one; default: runs)")
    ui.add_argument("--port", type=int, default=0, help="the port to listen on (default: a free one)")
    ui.add_argument("--books", type=Path, action="append", default=[],
                    help="a folder of story books (tools/story_book.py chapters --out) for the story sheet; "
                         "<runs>/.books is always looked in (may be given more than once)")

    app = sub.add_parser("app", help="LLM Plays Pokemon, the start page for everyone: your game file, your AI, how much help, Play (opens "
                                     "the browser; 127.0.0.1 only)")
    app.add_argument("--data", type=Path, default=None,
                     help="folder for everything the app keeps (default: ~/.local/share/llm-plays)")
    app.add_argument("--port", type=int, default=0, help="the port to listen on (default: a free one)")
    app.add_argument("--no-browser", action="store_true", help="only print the address")

    view = sub.add_parser("view", help="open a window on a finished trial, one turn at a time")
    view.add_argument("trial_dir", type=Path, help="a trial folder (runs/<run>/trial_1), or a run folder with one trial")

    save = sub.add_parser("save", help="copy a checkpoint into the saves folder under a name")
    save.add_argument("source", help="a save name, a .state checkpoint, a trial folder or a run folder")
    save.add_argument("name", help="the save's name: letters, digits, '.', '_' and '-'")
    save.add_argument("--force", action="store_true", help="replace a save of that name")
    save.add_argument("--config", type=Path,
                      help="config whose run.saves_dir to use (default: the source run's, else ./saves)")

    checkpoints = sub.add_parser("checkpoints", help="list a trial's checkpoints with what each was saved for "
                                 "(index.jsonl, WP5.9), back through the runs it was resumed from")
    checkpoints.add_argument("source", type=Path, help="a run folder (its last trial) or a trial folder")
    checkpoints.add_argument("--label", action="append", default=[], metavar="X",
                             help="only checkpoints with this label, kind or milestone (badge, before_boss, "
                                  "new_map, stall, interval, boulder_badge, ...); may be given more than once")
    checkpoints.add_argument("--unsaved", action="store_true",
                             help="also the moments that were not saved (held back by the gap or the cap, or never free)")
    checkpoints.add_argument("--json", action="store_true", help="one JSON line per entry instead of a table")
    checkpoints.add_argument("--backfill", action="store_true",
                             help="for a trial with no index (played before WP5.9): find its moments in turns.jsonl "
                                  "(FireRed rules) and name the turns event saves would have saved; writes nothing")

    story = sub.add_parser("story", help="print the story of a run, or write it from the log")
    story.add_argument("trial_dir", type=Path, help="a trial folder, or a run folder (every trial in it)")
    story.add_argument("--rebuild", type=Path, metavar="CONFIG",
                       help="write the story from turns.jsonl with the model in this config (the run's own story is not read)")
    story.add_argument("--out", type=Path, metavar="DIR", help="with --rebuild: write story.md and story.jsonl here")
    story.add_argument("--write", action="store_true",
                       help="with --rebuild: write into the trial folder (a story already there is kept aside)")
    story.add_argument("--digest-only", action="store_true",
                       help="print the digest of each stretch (what the model would be shown); calls no model")
    story.add_argument("--prompts", action="store_true", help="with --digest-only: print the whole prompt, not just the digest")
    story.add_argument("--interval", type=int, metavar="N", help="turns per stretch (default: the config's story.interval_turns, 50)")
    story.add_argument("--partial", action="store_true",
                       help="also write an entry for the turns after the last whole stretch (done anyway for a finished trial)")

    recap = sub.add_parser("recap", help="the harness's recaps of earlier play a run would have built (WP8.34); calls no model")
    recap.add_argument("trial_dir", type=Path, help="a trial folder, or a run folder (every trial in it)")
    recap.add_argument("--out", type=Path, metavar="FILE",
                       help="write here instead of printing (FILE.jsonl: one recap per line as JSON)")
    recap.add_argument("--turns", type=int, metavar="N", help="turns per stretch (default: prompt.recap_turns, 50)")
    recap.add_argument("--tokens", type=int, metavar="N", help="about this many tokens per recap (default: prompt.recap_tokens, 80)")
    recap.add_argument("--partial", action="store_true", help="also recap the turns after the last whole stretch")
    recap.add_argument("--model", type=Path, metavar="CONFIG",
                       help="also ask the model in this config for its recap of each stretch (the story call in its "
                            "recap style, the story's seeds); prints both")
    recap.add_argument("--all", action="store_true",
                       help="also the recaps of the runs this one was resumed from (default: only those ending in this run)")

    results = sub.add_parser("results", help="one page with every run side by side: a ladder of the models and a row per chain of runs")
    results.add_argument("runs_dir", type=Path, nargs="?", default=Path("runs"), help="the folder of run folders (default: runs)")
    results.add_argument("--out", type=Path, metavar="FILE.md", help="write the markdown here instead of printing it")
    results.add_argument("--html", type=Path, metavar="FILE.html", help="also write the page as one self-contained HTML file (nothing is printed unless --out is absent and --html is too)")
    results.add_argument("--probes", type=Path, metavar="DIR", help="read the --json files of tools/probe_map.py and tools/probe_vision.py from here")
    results.add_argument("--since", metavar="YYYYMMDD", help="leave out chains whose last run is older than this date")

    saves = sub.add_parser("saves", help="list the named saves, newest first")
    saves.add_argument("config", type=Path, nargs="?", help="config whose run.saves_dir to list (default: ./saves)")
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
        if args.command == "watch":
            return _cmd_watch(args)
        if args.command == "ui":
            from harness.web.server import serve

            if not 0 <= args.port <= 65535:
                _err("error: --port must be from 0 to 65535")
                return EXIT_CONFIG
            return serve(args.run_dir, port=args.port, say=_err, out=_out, books=args.books)
        if args.command == "app":
            from harness.app.serve import serve as serve_app

            if not 0 <= args.port <= 65535:
                _err("error: --port must be from 0 to 65535")
                return EXIT_CONFIG
            return serve_app(args.data, port=args.port, browser=not args.no_browser, say=_err, out=_out)
        if args.command == "save":
            return _cmd_save(args, adapter_factory)
        if args.command == "saves":
            return _cmd_saves(args)
        if args.command == "checkpoints":
            return _cmd_checkpoints(args)
        if args.command == "operator":
            return _cmd_operator(args)
        if args.command == "story":
            return _cmd_story(args, model_factory or ModelClient)
        if args.command == "results":
            return _cmd_results(args)
        if args.command == "recap":
            return _cmd_recap(args, model_factory or ModelClient)
    except SaveError as exc:
        _err(f"error: {exc}")
        return exc.exit_code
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
    resuming = args.resume is not None
    if args.fresh_memory and not resuming:
        raise ConfigError("--fresh-memory needs --resume")
    changed_from = None
    if args.changed_from is not None:
        if not resuming:
            raise ConfigError("--changed-from needs --resume")
        try:
            changed_from = json.loads(Path(args.changed_from).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ConfigError(f"--changed-from: cannot read {args.changed_from}: {exc}") from None
        if not isinstance(changed_from, dict):
            raise ConfigError("--changed-from: the file must hold one JSON object")
    if resuming and args.trials is not None and args.trials != 1:
        raise ConfigError("--resume plays one trial; leave out --trials")
    overrides = {
        key: value
        for key, value in {
            "run.scenario": None if resuming else args.scenario,
            "run.trials": None if resuming else args.trials,
            "help.preset": args.preset,
            "model.name": args.model_name,
            "model.base_url": args.base_url,
            "run.base_seed": args.seed,
            "story.enabled": True if args.story else None,
            # --watch and --serve stream the reply to watchers; --no-stream (or neither) leaves the config's own setting
            "model.stream": False if args.no_stream else (True if args.watch or args.serve else None),
        }.items()
        if value is not None
    }
    config = apply_overrides(config, overrides)
    if args.watch_speed is not None and not (args.watch or args.serve):
        raise ConfigError("--watch-speed needs --watch or --serve")
    if args.watch_speed is not None and args.watch_speed < 0:
        raise ConfigError("--watch-speed must be 0 (as fast as possible) or positive")
    if args.watch_read_speed is not None and not (args.watch or args.serve):
        raise ConfigError("--watch-read-speed needs --watch or --serve")
    if args.watch_read_speed is not None and args.watch_read_speed < 0:
        raise ConfigError("--watch-read-speed must be 0 (no reading pauses) or positive")
    source = resolve_source(args.resume, config.run.saves_dir) if resuming else None
    try:
        model = model_factory(config.model)
    except ModelError as exc:
        _err(f"error: {exc.message}")
        return EXIT_CONFIG if exc.kind == "config" else 5

    def on_turn(trial: Any, record: Any) -> None:
        _out(format_turn_line(trial.n, record))

    session = None
    bus = None
    observer: Callable[[str, dict[str, Any]], None] | None = None
    stop = _StopFlag()
    make_adapter: Callable[[], Adapter] = lambda: adapter_factory(config)  # noqa: E731
    if args.watch or args.serve:
        from harness.emu.watched import DEFAULT_READ_SPEED

        streaming = config.model.stream and hasattr(model, "on_delta")  # a stand-in model has no stream
        shown = config
        if source is not None:
            shown = apply_overrides(config, {"run.scenario": args.scenario or RESUME_SCENARIO, "run.trials": 1})
        speed = 2.0 if args.watch_speed is None else args.watch_speed
        read_speed = DEFAULT_READ_SPEED if args.watch_read_speed is None else args.watch_read_speed
        context_window = _context_window(model)
        if args.watch:
            session = open_watch_session(shown, speed, stream=streaming, context_window=context_window)
        if args.serve:
            from harness.live.bus import BusSink

            hello = {**watch_hello(shown, streaming, context_window), "speed": speed, "read_speed": read_speed}
            bus = BusSink(hello, speed=speed, read_speed=read_speed, say=_err)
        sink: Any = None
        if session is not None and bus is not None:
            from harness.live.bus import TeeSink

            sink = TeeSink(session.sink, bus)
        else:
            sink = session.sink if session is not None else bus
        if sink is not None and streaming:
            model.on_delta = sink.send_delta  # the reply, piece by piece, to the watchers
        observer = sink.observer if sink is not None else None
        if sink is not None and adapter_factory is gen3_adapter_factory:
            from harness.emu.watched import WatchedBridge

            watched: list[WatchedBridge] = []  # the bridge of the trial being played

            def make_adapter() -> Adapter:
                def wrap(bridge: Any) -> WatchedBridge:
                    watched[:] = [WatchedBridge(bridge, sink, speed, read_speed=read_speed, should_stop=stop)]
                    return watched[0]
                return gen3_adapter_factory(config, wrap)

            if read_speed > 0 or bus is not None:  # a bus subscriber may turn reading pauses on later
                forward = sink.observer

                def observer(name: str, data: dict[str, Any]) -> None:
                    forward(name, data)  # to the watchers first, so the box is on its way while the picture is held
                    if name == "text_box" and watched:
                        watched[0].text_box(data)  # the reading pause, before the press that advances the box

    trial_dirs: list[Path] = []  # the trials that started, from the loop's trial_start events
    observer = _tap_trials(observer, trial_dirs)
    report_text = ""
    closed = False
    try:
        with stop:
            common = dict(
                budget_turns=args.budget,
                report=_out,
                on_turn=on_turn if args.verbose else None,
                should_stop=stop,
                observer=observer,
                start_paused=args.paused,
                config_file=Path(args.config).name,
            )
            if source is not None:
                outcome = resume_run(config, make_adapter, model, source, fresh_memory=args.fresh_memory,
                                     scenario_name=args.scenario, changed_from=changed_from, **common)
            else:
                outcome = run_scenario(config, make_adapter, model, **common)
        report_text = format_report(outcome.summary)
        _out()
        _out(report_text)
        if config.story.enabled:
            for story_file in sorted(outcome.run_dir.glob("trial_*/story.md")):
                _out(f"Story: {scrub_home(str(story_file))}")
        _print_closing(args, trial_dirs)
        closed = True
    finally:
        if not closed:  # the run ended some other way (an exception): still say what is on disk
            _print_closing(args, trial_dirs)
        if bus is not None:  # attached windows keep showing the end; live.json says the run has ended
            bus.finish(report_text or "The run stopped before it could write its report.")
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


def _tap_trials(observer: Callable[[str, dict[str, Any]], None] | None, trial_dirs: list[Path]) -> Callable[[str, dict[str, Any]], None]:
    """An observer that notes each started trial's folder (from ``trial_start``'s ``operator_dir``), then
    passes every event on to ``observer``."""
    def tap(name: str, data: dict[str, Any]) -> None:
        if name == "trial_start" and data.get("operator_dir"):
            trial_dirs.append(Path(data["operator_dir"]).parent)
        if observer is not None:
            observer(name, data)
    return tap


def continue_command(args: argparse.Namespace, run_dir: Path) -> str:
    """The command that continues this run from its newest checkpoint: the same config and flags,
    ``--resume`` pointing at ``run_dir``, without ``--budget``, ``--paused``, ``--trials``, ``--scenario``
    and ``--fresh-memory`` (a continuation keeps the memory the run had)."""
    try:
        shown_dir = run_dir.resolve().relative_to(Path.cwd().resolve())
    except ValueError:
        shown_dir = run_dir.resolve()
    parts = [".venv/bin/python", "-m", "harness", "run", str(args.config), "--resume", str(shown_dir)]
    for flag, value in (("--preset", args.preset), ("--model-name", args.model_name), ("--base-url", args.base_url),
                        ("--seed", args.seed), ("--watch-speed", args.watch_speed),
                        ("--watch-read-speed", args.watch_read_speed)):
        if value is not None:
            parts += [flag, str(value)]
    for flag, on in (("-v", args.verbose), ("--watch", args.watch), ("--serve", args.serve), ("--no-stream", args.no_stream),
                     ("--story", args.story)):
        if on:
            parts.append(flag)
    return " ".join(shlex.quote(p) for p in parts)


def _print_closing(args: argparse.Namespace, trial_dirs: list[Path]) -> None:
    """The last lines of ``run``: what is saved on disk and how to continue. Silent when no trial started."""
    if not trial_dirs:
        return
    try:
        trial = trial_dirs[-1]
        _out()
        for line in closing_lines(trial, continue_command(args, trial.parent)):
            _out(line)
    except Exception as exc:  # the closing lines must never hide the run's own result
        _err(f"(could not read what was saved: {type(exc).__name__}: {exc})")


def _context_window(model: Any) -> int | None:
    """The model server's context size for the watch window's model box, or None. One ``GET /models``,
    only with ``--watch``; a stand-in model, a server that does not say and any failure all give None."""
    ask = getattr(model, "context_window", None)
    if ask is None:
        return None
    try:
        value = ask()
    except Exception:
        return None
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def open_watch_session(config: Config, speed: float, stream: bool | None = None, context_window: int | None = None) -> Any:
    """The watch window for a run, or None (after saying why) when it cannot open.
    ``stream`` says whether replies will arrive piece by piece (default: ``model.stream``);
    ``context_window`` is the model's context size in tokens when the server said."""
    from harness.live.session import open_session

    return open_session(watch_hello(config, stream, context_window), speed=speed, warn=_err)


def watch_hello(config: Config, stream: bool | None = None, context_window: int | None = None) -> dict[str, Any]:
    """What a watch window is told first about the run (``protocol``'s ``hello``). ``where`` is ``local`` for a
    model server on this computer or the home network, else ``hosted`` (the web viewer's top bar, WP8.32)."""
    from urllib.parse import urlsplit

    from harness.core.config import is_private_host

    host = urlsplit(config.model.base_url).hostname or ""
    return {
        "model": config.model.name,
        "where": "local" if is_private_host(host) else "hosted",
        "preset": config.help.preset,
        "scenario": config.run.scenario,
        "trials": config.run.trials,
        "stream": config.model.stream if stream is None else stream,
        "context_window": context_window,
    }


# --------------------------------------------------------------------------
# watch
# --------------------------------------------------------------------------


def _cmd_watch(args: argparse.Namespace) -> int:
    from harness.live.attach import attach_window
    from harness.live.bus import NoLiveRun, find_live
    from harness.live.session import display_available

    try:
        info = find_live(args.run_dir)
    except NoLiveRun as exc:
        _err(f"error: {exc}")
        return EXIT_CONFIG
    if not display_available():
        _err("error: no display found (DISPLAY is not set), so there is nowhere to open the window")
        return EXIT_CONFIG
    _err(f"Watching {scrub_home(str(info.run_dir))}: closing the window leaves the run going.")
    return attach_window(info, say=_err)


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
    resume = resume_inputs(trial_dir)
    try:
        adapter = adapter_factory(config)
    except Exception as exc:
        raise AdapterUnavailable(f"{type(exc).__name__}: {exc}") from exc
    if resume is not None:  # it started from its copy of a save, not from the scenario's state
        if not resume.checkpoint.is_file():
            raise SummaryError(f"{trial_dir}: the copy of the save it started from is missing ({resume.checkpoint})")
        # the conditions the trial watched (a bench test's pass, fail and recorded conditions, run.json's scenario):
        # without them a resumed bench trial's ``caught`` or ``entered:`` was never judged and the replay diverged at
        # the turn the log reached one (WP5.10)
        try:
            sc = json.loads((trial_dir.parent / "run.json").read_text(encoding="utf-8")).get("scenario") or {}
        except (OSError, ValueError):
            sc = {}
        scenario = Scenario(scenario_name, "resumed", resume.checkpoint, sc.get("pass_milestone"), 0,
                            tuple(sc.get("fail_milestones") or ()), tuple(sc.get("record_milestones") or ()))
    else:
        scenario = resolve_scenario(adapter, scenario_name)
    result = replay_trial(trial_dir, adapter, scenario, idle_frames=idle, resume=resume)
    _out(result.describe())
    for note in result.notes:
        _out(f"note: {note}")
    return EXIT_OK if result.reproduced else EXIT_DIVERGED


# --------------------------------------------------------------------------
# save, saves
# --------------------------------------------------------------------------


def _cmd_save(args: argparse.Namespace, adapter_factory: AdapterFactory) -> int:
    config = load_config(args.config) if args.config else None
    default_saves = config.run.saves_dir if config is not None else Path("saves").absolute()
    cp = resolve_source(args.source, default_saves)
    run_config = None
    if cp.run_dir is not None:
        try:
            run_config = read_run_config(cp.run_dir)
        except SummaryError:
            run_config = None
    saves_dir = config.run.saves_dir if config is not None else (
        run_config.run.saves_dir if run_config is not None else default_saves)
    for note in cp.notes:
        _out(f"note: {note}")
    game = dict(cp.game)
    if not game:  # a checkpoint from before the loop recorded the game beside it: ask the adapter
        game = _game_info(cp.state, adapter_factory, config or run_config or Config())
    folder = write_save(cp, saves_dir, args.name, game=game, force=args.force)
    _out(f"Saved {args.name!r}: {describe_source(source_info(cp))}")
    where = ", ".join(str(game[k]) for k in ("location", "party") if game.get(k))
    if where:
        _out(f"  {where}")
    _out(f"  in {folder}")
    return EXIT_OK


def _game_info(state: Path, adapter_factory: AdapterFactory, config: Config) -> dict[str, Any]:
    """What the adapter says about the game in a checkpoint (``save_info``), or {} with a warning."""
    try:
        adapter = adapter_factory(config)
        start_from_checkpoint(adapter, state)
        info = getattr(adapter, "save_info", None)
        return dict(info()) if callable(info) else {}
    except Exception as exc:
        _err(f"warning: the game in the checkpoint could not be read ({type(exc).__name__}: {exc}); "
             "the save is listed without location and party")
        return {}


def _cmd_saves(args: argparse.Namespace) -> int:
    saves_dir = load_config(args.config).run.saves_dir if args.config else Path("saves").absolute()
    found = list_saves(saves_dir)
    if not found:
        _out(f"No saves in {saves_dir}")
        return EXIT_OK
    _out(format_saves(found))
    return EXIT_OK


def _cmd_checkpoints(args: argparse.Namespace) -> int:
    """The index of a trial's checkpoints, across the runs it was resumed from (``eventsaves.chain_index``)."""
    from harness.core.eventsaves import chain_index, format_index, matches

    source = Path(args.source)
    trial = source
    if not (source / "turns.jsonl").exists() and not (source / "checkpoints").is_dir():
        trials = sorted((p for p in source.glob("trial_*") if p.is_dir() and p.name[6:].isdigit()),
                        key=lambda p: int(p.name[6:])) if source.is_dir() else []
        if not trials:
            _err(f"error: {source} is not a trial folder or a run folder")
            return EXIT_CONFIG
        trial = trials[-1]
    fallback = None
    if args.backfill:
        from harness.core.eventsaves import backfill
        from harness.gen3.backfill import log_moments

        def fallback(path: Path) -> list[dict]:
            return backfill(path, *log_moments(path))
    entries, notes = chain_index(trial, fallback)
    if args.label:
        entries = [e for e in entries if any(matches(e, x) for x in args.label)]
    if not args.unsaved:   # a backfill's "would have been saved" lines stay: they are the point of it
        entries = [e for e in entries if e.get("file") or e.get("would_be")]
    for note in notes:
        _err(note)
    if any(not e.get("indexed", True) for e in entries) and not args.backfill:
        _err("(trials without an index.jsonl are listed from their checkpoint files, with no labels; "
             "tools/backfill_checkpoint_index.py writes one from turns.jsonl)")
    if args.json:
        for e in entries:
            _out(json.dumps(e, ensure_ascii=False))
    elif not entries:
        _out("No checkpoints" + (f" with the label {', '.join(args.label)}" if args.label else "") + ".")
    else:
        _out(format_index(entries, unsaved=True))
    return EXIT_OK


# --------------------------------------------------------------------------
# results
# --------------------------------------------------------------------------


def _cmd_results(args: argparse.Namespace) -> int:
    from harness.core.results import build_report, render_html, render_markdown

    if args.since is not None and not (len(args.since) == 8 and args.since.isdigit()):
        _err("error: --since takes a date as YYYYMMDD")
        return EXIT_CONFIG
    if args.probes is not None:
        _need_dir(args.probes)
    report = build_report(_need_dir(args.runs_dir), since=args.since, probes_dir=args.probes)
    text = render_markdown(report)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        _err(f"wrote {args.out}")
    if args.html is not None:
        args.html.parent.mkdir(parents=True, exist_ok=True)
        args.html.write_text(render_html(report), encoding="utf-8")
        _err(f"wrote {args.html}")
    if args.out is None and args.html is None:
        _out(text.rstrip("\n"))
    return EXIT_OK


# --------------------------------------------------------------------------
# story
# --------------------------------------------------------------------------


def _story_trials(path: Path) -> list[Path]:
    """The trial folders for ``story``: the folder itself, or every ``trial_N`` in a run folder."""
    if (path / "turns.jsonl").exists() or (path / STORY_DATA_FILE).exists():
        return [path]
    trials = sorted((p for p in path.glob("trial_*") if p.is_dir() and p.name[6:].isdigit()), key=lambda p: int(p.name[6:]))
    if not trials:
        raise ConfigError(f"{path}: not a trial folder and holds no trial_N folders")
    return trials


def _cmd_recap(args: argparse.Namespace, model_factory: ModelFactory) -> int:
    """``recap``: the harness's recaps of a run from its log, as a live run with ``help.recap`` would have
    built them (stretches counted over the whole chain of resumed runs; the game's points from the Gen 3
    adapter's pure ``recap_points``, which reads only the records)."""
    import json as _json

    from harness.core.config import PromptConfig
    from harness.core.memory import estimate_tokens
    from harness.core.recap import ALL_VIEWS, allowed_views, recaps_from_log, screen_stretch
    from harness.core.runlog import read_trial
    from harness.gen3.recap import recap_points

    defaults = PromptConfig()
    turns = defaults.recap_turns if args.turns is None else args.turns
    tokens = defaults.recap_tokens if args.tokens is None else args.tokens
    if turns < 1 or tokens < 1:
        raise ConfigError("--turns and --tokens must be at least 1")
    config = load_config(args.model) if args.model else None
    model = model_factory(config.model) if config is not None else None
    allow = allowed_views(config.help) if config is not None else ALL_VIEWS
    lines: list[str] = []
    rows: list[dict] = []
    for trial in _story_trials(_need_dir(args.trial_dir)):
        data = read_trial(trial)
        records = data.records
        first = None if args.all or not records else records[0].turn
        writer = None
        if model is not None and config is not None:
            from harness.core.config import StoryConfig
            from harness.core.loop import STORY_SEED_OFFSET, call_seed
            from harness.core.story import StoryEntry, write_entry

            seed = int((data.trial or {}).get("seed") or 0) if isinstance(data.trial, dict) else 0
            cfg = StoryConfig(interval_turns=turns, max_tokens=config.prompt.recap_max_tokens,
                              digest_tokens=config.story.digest_tokens, recent_entries=2)

            def writer(stretch, earlier, *, _seed=seed, _cfg=cfg):
                # As the live loop: the digest holds only what the switches show the model, and never an
                # operator's testing command or a checkpoint's file name (WP8.58).
                shown = [StoryEntry(r.first_turn, r.last_turn, r.places if "facts" in allow else [], r.model, "")
                         for r in earlier if r.model]
                last = stretch.last_turn
                outcome = write_entry(model, _cfg, screen_stretch(stretch, allow), shown, style="recap",
                                      seed_for=lambda attempt: call_seed(_seed, last, STORY_SEED_OFFSET + attempt))
                return (outcome.entry.text, None) if outcome.entry is not None else (None, outcome.failure or "no reply")
        recaps, notes = recaps_from_log(trial, interval=turns, budget_tokens=tokens, points_fn=recap_points,
                                        first_turn=first, include_open=args.partial, write_model=writer,
                                        allow=None if config is None else allow)
        lines.append(f"=== {trial.parent.name}/{trial.name}: {len(recaps)} recaps ===")
        lines += [f"({n})" for n in notes]
        for r in recaps:
            lines += [r.harness, f"  [~{estimate_tokens(r.harness)} tokens]"]
            if writer is not None:
                lines += [f"model: {r.model}" if r.model else f"model: (failed: {r.model_failure})",
                          f"  [~{estimate_tokens(r.model or '')} tokens]"]
            lines.append("")
            rows.append({"trial": f"{trial.parent.name}/{trial.name}", **r.to_json(),
                         "tokens": estimate_tokens(r.harness)})
    if args.out is None:
        _out("\n".join(lines).rstrip())
    elif args.out.suffix == ".jsonl":
        args.out.write_text("".join(_json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        _err(f"wrote {len(rows)} recaps to {args.out}")
    else:
        args.out.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
        _err(f"wrote {len(rows)} recaps to {args.out}")
    return EXIT_OK


def _cmd_story(args: argparse.Namespace, model_factory: ModelFactory) -> int:
    from dataclasses import replace

    from harness.core.config import StoryConfig

    trials = _story_trials(_need_dir(args.trial_dir))
    if (args.out or args.write) and args.rebuild is None:
        raise ConfigError("--out and --write need --rebuild")
    if args.prompts and not args.digest_only:
        raise ConfigError("--prompts needs --digest-only")
    if args.out and args.write:
        raise ConfigError("give --out or --write, not both")
    if args.interval is not None and args.interval < 1:
        raise ConfigError("--interval must be at least 1")
    if args.rebuild is None and not args.digest_only:  # print what the run wrote
        for trial in trials:
            entries = read_story_chain(trial)
            if len(trials) > 1:
                _out(f"=== {trial.name} ===")
            if entries:
                _out(format_story(entries, f"The story of {trial.parent.name}/{trial.name}"))
            else:
                _err(f"{trial}: no story was written for this trial (it ran without --story). "
                     f"Write one from the log with: python -m harness story {args.trial_dir} --rebuild CONFIG.toml")
        return EXIT_OK
    config = load_config(args.rebuild) if args.rebuild else None
    cfg = config.story if config is not None else StoryConfig()
    if args.interval is not None:
        cfg = replace(cfg, interval_turns=args.interval)
    if len(trials) > 1 and args.rebuild:
        raise ConfigError(f"{args.trial_dir} holds several trials; name one of them with --rebuild")
    model = None
    if config is not None:
        try:
            model = model_factory(config.model)
        except ModelError as exc:
            _err(f"error: {exc.message}")
            return EXIT_CONFIG if exc.kind == "config" else 5
    for trial in trials:
        beats, notes, meta = collect_beats(trial)
        for note in notes:
            _err(f"note: {note}")
        if not beats:
            _err(f"{trial}: no complete turns in turns.jsonl")
            continue
        include_open = bool(meta["finished"] or args.partial)
        if args.digest_only:
            if len(trials) > 1:
                _out(f"##### {trial.name}")
            for stretch in cut_stretches(beats, cfg.interval_turns, include_open=include_open):
                digest = build_digest(stretch, cfg.digest_tokens)
                _out(f"===== turns {stretch.first_turn} to {stretch.last_turn}: about {digest.tokens} tokens"
                     + (f", wording cut to level {digest.level}" if digest.level else "") + " =====")
                if args.prompts:
                    _out(prompt_text(build_story_prompt(stretch, digest, [], recent=cfg.recent_entries)))
                else:
                    _out(digest.text)
                _out()
            continue
        assert model is not None and config is not None
        seed = int(meta["seed"])
        title = f"The story of {trial.parent.name}/{trial.name}"
        _err(f"writing the story of {len(beats)} turns ({beats[0].turn} to {beats[-1].turn}) with {config.model.name}")
        failures: list[str] = []
        to_files = bool(args.out or args.write)

        def show(entry: Any) -> None:
            if to_files:
                _err(f"wrote {entry.heading().lower()}")
            else:
                _out(f"## {entry.heading()}  ({', '.join(entry.places)})\n{entry.text}\n")

        entries = rebuild_story(
            beats, model, cfg,
            seed_for=lambda last, attempt: call_seed(seed, last, STORY_SEED_OFFSET + attempt),
            include_open=include_open,
            on_entry=show,
            on_failure=lambda stretch, why: failures.append(f"turns {stretch.first_turn} to {stretch.last_turn}: {why}"),
        )
        for line in failures:
            _err(f"note: the model gave no usable entry for {line}; those turns went into the next entry")
        if to_files:
            for path in write_story_files(Path(args.out) if args.out else trial, entries, title):
                _out(f"wrote {scrub_home(str(path))}")
        if not entries:
            _err("error: no story entry could be written (is the model server running?)")
            return 5
    return EXIT_OK


# --------------------------------------------------------------------------
# operator
# --------------------------------------------------------------------------


def _operator_trial(path: Path) -> Path:
    """The trial folder for ``operator``: the folder itself, or the newest ``trial_N`` in a run folder."""
    if (path / "operator").is_dir() or (path / "turns.jsonl").exists():
        return path
    trials = sorted((p for p in path.glob("trial_*") if p.is_dir() and p.name[6:].isdigit()), key=lambda p: int(p.name[6:]))
    if not trials:
        raise ConfigError(f"{path}: not a trial folder and holds no trial_N folders")
    return trials[-1]


def _cmd_operator(args: argparse.Namespace) -> int:
    from harness.core.operator import read_status, write_command

    trial = _operator_trial(_need_dir(args.trial_dir))
    folder = trial / "operator"
    if args.kind == "status":
        status = read_status(folder)
        if status is None:
            _out(f"{trial}: no status yet (the trial has not paused, or it is not running)")
        else:
            state = "paused" if status.get("paused") else "running"
            _out(f"{trial}: {state} before turn {status.get('turn')}" + (f", {status['presses']} presses in this burst" if status.get("presses") else ""))
            for line in status.get("tips") or []:
                _out(f"  tip {line}")
        return EXIT_OK
    if not trial.joinpath("trial.json").exists():
        folder.mkdir(exist_ok=True)
    else:
        _err(f"note: {trial} has finished (trial.json exists); the command will not be read")
    if args.kind == "save":
        path = folder / "save.txt"
        tmp = folder / ".save.txt.tmp"
        tmp.write_text(" ".join(args.text), encoding="utf-8")
        tmp.replace(path)
    elif args.kind in ("tip", "tip_edit"):
        from harness.core.tips import tip_payload, tip_places, tip_ref, tip_turns

        words = list(args.text)
        ref = ""
        if args.kind == "tip_edit":
            if not words:
                raise ConfigError("operator tip_edit needs the tip's number, then its text")
            try:
                ref = f"{tip_ref(words.pop(0))}\n"
            except ValueError as exc:
                raise ConfigError(f"operator tip_edit: {exc}") from None
        text = " ".join(" ".join(words).split())
        if not text:
            raise ConfigError(f"operator {args.kind} needs the tip's text")
        try:
            places = tip_places("--places", [p for p in args.places.split(",") if p.strip()] or [""]) if args.places is not None else ()
            turns = tip_turns("--turns", args.turns)
        except ValueError as exc:
            raise ConfigError(f"operator {args.kind}: {exc}") from None
        write_command(folder, args.kind, ref + tip_payload(text, places, turns))
    else:
        kind = "checkpoint_load" if args.kind == "load" else args.kind
        if kind in ("tip_on", "tip_off", "tip_remove"):
            from harness.core.tips import tip_ref

            try:
                tip_ref(" ".join(args.text), allow_all=kind == "tip_remove")
            except ValueError as exc:
                raise ConfigError(f"operator {args.kind}: {exc}") from None
        text = "\n".join(args.text) if kind in ("goals", "side_goals", "set_aside", "pinned") else " ".join(args.text)
        if kind in ("press", "hint", "command", "checkpoint_load", "inspect_press") and not text.strip():
            raise ConfigError(f"operator {args.kind} needs text")
        if kind == "hint" and args.turns is not None:
            if args.turns < 1:
                raise ConfigError("operator hint: --turns must be at least 1")
            text = f"{text}\nturns: {args.turns}"
        if kind == "hint" and args.places is not None and args.places.strip(" ,"):
            text = f"{text}\nplaces: {args.places}"
        write_command(folder, kind, text)
        if kind == "pinned":    # the operator's words: say now what will be shown cut (WP8.57)
            from harness.core.operator import pinned_notes
            for line in pinned_notes(text):
                _out(f"note: {line}")
    _out(f"sent {args.kind} to {trial}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
