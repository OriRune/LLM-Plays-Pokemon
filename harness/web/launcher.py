"""The launcher of the settings page (WP8.40): start a run, resume one from any checkpoint, and go on with other
settings, each as ``python -m harness run ... --serve`` in a process of its own.

Rules it keeps:

- **Only ``run``.** The program is always this Python with ``-m harness run``; the arguments are built here from
  checked fields only: a config file under ``configs/`` (or a run folder's own ``config.toml``) that the loader reads,
  a checkpoint under the runs folder or a named save, whole numbers and numbers in range, a scenario name from the
  scenario table. No shell, and no free text reaches the command line.
- **``--serve`` always**, so the viewer can attach; ``--watch`` (the pygame window) only when asked.
- **One local model server at a time.** A run whose ``model.base_url`` is a local server (loopback or a private
  network) is refused while another run on the same host and port is live: a run with a live bus, a run this launcher
  started that has not ended, or a run whose log moved in the last ten minutes and has no ``trial.json`` yet (one
  started without ``--serve``). The answer names that run.
- **Settings change by a new run.** A change of switches or model is never made inside a trial (the user's decision of
  Dec 6, 2026): the run is resumed from a checkpoint with the new config, and its ``run.json`` records
  ``changed_from`` (the old config file and every value that differs, ``--changed-from``). ``change_live`` first asks
  the live trial to save and stop (operator ``quit``), waits for it to end, then resumes from the checkpoint it kept.
- **Detached.** The process gets its own session and survives the viewer; its output goes to a log in
  ``<runs>/.launcher/`` that is moved to ``<run folder>/launch.log`` once the run names its folder. A record of each
  launch (``<id>.json``: the command, pid, run folder, how it ended) stays beside it. The key of a hosted model is
  never written anywhere: it reaches the run only through the environment this process was started with.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import tomllib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from harness.core.config import Config, ConfigError, load_config
from harness.core.operator import write_command
from harness.core.saves import SaveError, list_saves, newest_checkpoint, read_checkpoint, trial_checkpoints
from harness.web.models import server_key
from harness.web.settings import SettingsError, config_diff, resolve_config_file

INFO_NAME = "live.json"
STATE_DIR = ".launcher"
LOG_NAME = "launch.log"
ACTIVE_S = 600
SCENARIO_OK = re.compile(r"\A[A-Za-z0-9_]{1,40}\Z")
RUN_FOLDER = re.compile(r"^Run folder: (.+)$", re.M)
CHANGE_WAIT_S = 3600.0
POLL_S = 0.25
MAX_TRIALS = 50
MAX_BUDGET = 1_000_000
MAX_SPEED = 64.0
MAX_READ_SPEED = 1000.0


class LaunchError(Exception):
    """A launch the launcher refuses: ``status`` is the HTTP status (400 bad field, 404 none, 409 refused now)."""

    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status = status


def _pid_alive(pid: Any) -> bool:
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _read_json(path: Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _real(path: Path | str) -> Path:
    return Path(os.path.realpath(path))


def inside(root: Path, path: Path) -> bool:
    root, path = _real(root), _real(path)
    return path == root or root in path.parents


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------------------- checked fields


def _int(body: Mapping[str, Any], key: str, lo: int, hi: int) -> int | None:
    value = body.get(key)
    if value in (None, ""):
        return None
    if isinstance(value, str) and re.fullmatch(r"\s*\d+\s*", value):
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise LaunchError(400, f"{key} must be a whole number from {lo} to {hi}")
    return value


def _float(body: Mapping[str, Any], key: str, lo: float, hi: float) -> float | None:
    value = body.get(key)
    if value in (None, ""):
        return None
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            raise LaunchError(400, f"{key} must be a number from {lo:g} to {hi:g}") from None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= float(value) <= hi:
        raise LaunchError(400, f"{key} must be a number from {lo:g} to {hi:g}")
    return float(value)


def _flag(body: Mapping[str, Any], key: str) -> bool:
    value = body.get(key, False)
    if value in (None, ""):
        return False
    if not isinstance(value, bool):
        raise LaunchError(400, f"{key} must be true or false")
    return value


def _num(value: float) -> str:
    return f"{value:g}"


@dataclass
class RunOptions:
    """The checked options shared by a start and a resume."""

    scenario: str | None = None
    trials: int | None = None
    budget: int | None = None
    seed: int | None = None
    watch: bool = False
    watch_speed: float | None = None
    read_speed: float | None = None
    story: bool = False
    paused: bool = False
    fresh_memory: bool = False

    def argv(self) -> list[str]:
        out: list[str] = []
        if self.scenario:
            out += ["--scenario", self.scenario]
        if self.trials is not None:
            out += ["--trials", str(self.trials)]
        if self.budget is not None:
            out += ["--budget", str(self.budget)]
        if self.seed is not None:
            out += ["--seed", str(self.seed)]
        out.append("--serve")
        if self.watch:
            out.append("--watch")
        if self.watch_speed is not None:
            out += ["--watch-speed", _num(self.watch_speed)]
        if self.read_speed is not None:
            out += ["--watch-read-speed", _num(self.read_speed)]
        if self.story:
            out.append("--story")
        if self.paused:
            out.append("--paused")
        if self.fresh_memory:
            out.append("--fresh-memory")
        return out


# ------------------------------------------------------------------------------------------- launches


@dataclass
class Launch:
    id: str
    kind: str
    """``start``, ``resume`` or ``change``."""
    argv: list[str]
    config: str
    base_url: str
    started: str
    log: Path
    status: str = "starting"
    """``waiting`` (a change waits for the live run to stop), ``starting``, ``running``, ``ended``, ``failed``."""
    pid: int | None = None
    run_dir: Path | None = None
    exit_code: int | None = None
    message: str = ""
    changed_from: dict[str, Any] | None = None
    proc: Any = field(default=None, repr=False)

    def public(self, root: Path | None = None) -> dict[str, Any]:
        run = None
        if self.run_dir is not None:
            run = (str(_real(self.run_dir).relative_to(_real(root))) if root is not None and inside(root, self.run_dir)
                   else str(self.run_dir))
        return {"id": self.id, "kind": self.kind, "argv": list(self.argv), "config": self.config, "base_url": self.base_url,
                "started": self.started, "status": self.status, "pid": self.pid, "run": run, "exit_code": self.exit_code,
                "message": self.message, "log": str(self.log), "changed": sorted((self.changed_from or {}).get("changed") or {})}


def _log_tail(path: Path, most: int = 4000) -> str:
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - most))
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return ""


class Launcher:
    """Starts runs for the settings page. ``runs_dir`` is the folder of run folders the page lists and resumes from;
    ``module`` is the package run with ``-m`` (tests give a stand-in that plays a fake game)."""

    def __init__(self, *, repo_root: Path, configs_dir: Path, runs_dir: Path, saves_dir: Path | None = None,
                 python: str = sys.executable, module: str = "harness", environ: Mapping[str, str] | None = None,
                 say: Callable[[str], None] | None = None, on_run: Callable[[Path], None] | None = None,
                 scenarios: Callable[[], list[str]] | None = None, extra_roots: Iterable[Path] = ()):
        self.repo_root = Path(repo_root)
        self.configs_dir = Path(configs_dir)
        self.runs_dir = Path(runs_dir)
        self.saves_dir = Path(saves_dir) if saves_dir is not None else self.runs_dir.parent / "saves"
        self.python = python
        self.module = module
        self.environ = environ
        self.say = say or (lambda text: print(text, file=sys.stderr, flush=True))
        self.on_run = on_run
        self.extra_roots = [Path(p) for p in extra_roots]
        self._scenario_source = scenarios
        self._scenarios: list[str] | None = None
        self.lock = threading.Lock()
        self.launches: dict[str, Launch] = {}

    @property
    def state_dir(self) -> Path:
        return self.runs_dir / STATE_DIR

    # ---------------------------------------------------------------- what the page lists

    def scenarios(self) -> list[str]:
        """The scenario names (``python -m harness scenarios``, which needs no ROM), asked once."""
        if self._scenarios is None:
            if self._scenario_source is not None:
                names = list(self._scenario_source())
            else:
                names = []
                try:
                    out = subprocess.run([self.python, "-m", self.module, "scenarios"], cwd=self.repo_root,
                                         capture_output=True, text=True, timeout=60, env=self._env())
                    for line in out.stdout.splitlines()[1:]:
                        parts = line[2:].split()
                        if parts and SCENARIO_OK.match(parts[0]):
                            names.append(parts[0])
                except (OSError, subprocess.SubprocessError) as exc:
                    self.say(f"launcher: could not list the scenarios ({exc})")
            self._scenarios = names
        return list(self._scenarios)

    def roots(self) -> list[Path]:
        out: list[Path] = []
        for root in [self.runs_dir, *self.extra_roots]:
            for r in (root, root / "bench"):
                if r.is_dir() and not any(_real(r) == _real(o) for o in out):
                    out.append(r)
        return out

    def live_runs(self, now: float | None = None) -> list[dict[str, Any]]:
        """The runs going on now, each with its model server: ``{"run", "pid", "base_url", "server", "how"}``."""
        now = time.time() if now is None else now
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        with self.lock:
            launches = list(self.launches.values())
        for launch in launches:
            if launch.status in ("starting", "running") and launch.proc is not None and launch.proc.poll() is None:
                key = str(_real(launch.run_dir)) if launch.run_dir is not None else f"launch:{launch.id}"
                seen.add(key)
                out.append({"run": str(launch.run_dir or "(starting)"), "pid": launch.pid, "base_url": launch.base_url,
                            "server": server_key(launch.base_url), "how": "started here"})
        for root in self.roots():
            try:
                children = [c for c in root.iterdir() if c.is_dir() and not c.name.startswith(".")]
            except OSError:
                continue
            for run in children:
                key = str(_real(run))
                if key in seen:
                    continue
                info = _read_json(run / INFO_NAME)
                how = None
                pid = None
                if isinstance(info, dict) and not info.get("ended") and _pid_alive(info.get("pid")):
                    how, pid = "live bus", info.get("pid")
                elif not isinstance(info, dict):
                    for log in run.glob("trial_*/turns.jsonl"):
                        try:
                            fresh = now - log.stat().st_mtime < ACTIVE_S
                        except OSError:
                            continue
                        if fresh and not (log.parent / "trial.json").exists():
                            how = "log moving, no --serve"
                            break
                if how is None:
                    continue
                seen.add(key)
                base = self._run_base_url(run)
                out.append({"run": str(run), "pid": pid, "base_url": base, "server": server_key(base) if base else None,
                            "how": how})
        return out

    @staticmethod
    def _run_base_url(run: Path) -> str:
        try:
            with open(run / "config.toml", "rb") as fh:
                model = tomllib.load(fh).get("model") or {}
            return str(model.get("base_url") or "")
        except (OSError, ValueError):
            return ""

    def check_server(self, config: Config) -> None:
        """``LaunchError`` 409 when a live run uses the local model server ``config`` would use."""
        key = server_key(config.model.base_url)
        if key is None:
            return
        for live in self.live_runs():
            if live["server"] == key:
                pid = f", process {live['pid']}" if live.get("pid") else ""
                raise LaunchError(409, (
                    f"A run is already using the local model server at {key[0]}:{key[1]}: {live['run']} ({live['how']}{pid}). "
                    "One local model server serves one run at a time here: wait for that run to end, or save and stop "
                    "it first (its console's Save and stop), then start this one."))

    def check_key(self, config: Config) -> None:
        name = config.model.api_key_env
        env = os.environ if self.environ is None else self.environ
        if name and not env.get(name):
            raise LaunchError(409, f"the config reads its API key from {name}, which is not set in the environment of "
                                   "`python -m harness ui`; start the viewer with it set (the page never asks for the key)")

    # ---------------------------------------------------------------- checking a request

    def _config(self, name: Any) -> tuple[Path, Config, str]:
        """A config file under ``configs/``, or ``run:<run folder>`` for a run folder's own ``config.toml``."""
        text = str(name or "")
        if text.startswith("run:"):
            run = self._run_folder(text[4:])
            path = run / "config.toml"
            label = f"{run.name}/config.toml"
        else:
            try:
                path = resolve_config_file(self.configs_dir, text)
            except SettingsError as exc:
                raise LaunchError(exc.status, str(exc)) from None
            label = str(path.relative_to(_real(self.configs_dir)))
        try:
            return path, load_config(path), label
        except ConfigError as exc:
            raise LaunchError(400, f"the config does not load: {exc}") from None

    def _run_folder(self, text: str) -> Path:
        for root in self.roots():
            candidate = root / text
            if text and "\x00" not in text and not os.path.isabs(text) and inside(root, candidate) \
                    and (candidate / "config.toml").is_file():
                return _real(candidate)
        raise LaunchError(404, f"no run folder {text!r} under the runs folder")

    def _scenario(self, value: Any) -> str | None:
        if value in (None, ""):
            return None
        if not isinstance(value, str) or not SCENARIO_OK.match(value):
            raise LaunchError(400, "a scenario is a name from the scenario list")
        known = self.scenarios()
        if known and value not in known:
            raise LaunchError(400, f"no scenario {value!r}; choose one of the list")
        return value

    def _options(self, body: Mapping[str, Any], *, resume: bool) -> RunOptions:
        opts = RunOptions(
            scenario=self._scenario(body.get("scenario")),
            budget=_int(body, "budget", 1, MAX_BUDGET),
            seed=None if resume else _int(body, "seed", 0, 2**32 - 1),
            watch=_flag(body, "watch"),
            watch_speed=_float(body, "watch_speed", 0.0, MAX_SPEED),
            read_speed=_float(body, "read_speed", 0.0, MAX_READ_SPEED),
            story=_flag(body, "story"),
            paused=_flag(body, "paused"),
            fresh_memory=_flag(body, "fresh_memory") if resume else False,
        )
        if not resume:
            opts.trials = _int(body, "trials", 1, MAX_TRIALS)
        elif body.get("trials") not in (None, "", 1):
            raise LaunchError(400, "a resumed run plays one trial")
        return opts

    def checkpoint(self, body: Mapping[str, Any]) -> Any:
        """The checkpoint a resume names: ``{"checkpoint": "<run>/trial_1/checkpoints/x.state"}`` under the runs folder,
        or ``{"save": "NAME"}`` a named save."""
        save = body.get("save")
        if save not in (None, ""):
            if not isinstance(save, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", save):
                raise LaunchError(400, "a save name is letters, digits, '.', '_' and '-'")
            path = self.saves_dir / save / "checkpoint.state"
        else:
            text = str(body.get("checkpoint") or "")
            if not text or "\x00" in text or os.path.isabs(text) or not text.endswith(".state"):
                raise LaunchError(400, "name a checkpoint (a .state file under the runs folder) or a save")
            path = None
            for root in self.roots():
                candidate = root / text
                if inside(root, candidate) and candidate.is_file():
                    path = _real(candidate)
                    break
            if path is None:
                raise LaunchError(404, f"no checkpoint {text} under the runs folder")
        try:
            return read_checkpoint(path)
        except SaveError as exc:
            raise LaunchError(400, str(exc)) from None

    # ---------------------------------------------------------------- argv

    def base_argv(self, config_path: Path) -> list[str]:
        return [self.python, "-m", self.module, "run", str(config_path)]

    def start_argv(self, body: Mapping[str, Any]) -> tuple[list[str], Config, str]:
        path, config, label = self._config(body.get("config"))
        return self.base_argv(path) + self._options(body, resume=False).argv(), config, label

    def resume_argv(self, body: Mapping[str, Any], checkpoint: Any = None, changed_file: Path | None = None
                    ) -> tuple[list[str], Config, str, Any]:
        cp = checkpoint if checkpoint is not None else self.checkpoint(body)
        path, config, label = self._config(body.get("config") or self.default_config(cp))
        argv = self.base_argv(path) + ["--resume", str(cp.state)] + self._options(body, resume=True).argv()
        if changed_file is not None:
            argv += ["--changed-from", str(changed_file)]
        return argv, config, label, cp

    def default_config(self, cp: Any) -> str:
        """The config a resume uses when none is named: the source run's config file under ``configs/`` when
        ``run.json`` names one that is there, else the source run's own ``config.toml``."""
        if cp.run_dir is None:
            raise LaunchError(400, "name the config to resume a save with")
        info = _read_json(cp.run_dir / "run.json")
        name = info.get("config_file") if isinstance(info, dict) else None
        if isinstance(name, str) and (self.configs_dir / name).is_file():
            return name
        root = next((r for r in self.roots() if inside(r, cp.run_dir)), None)
        if root is None:
            raise LaunchError(400, "the checkpoint's run is not under the runs folder")
        return "run:" + str(_real(cp.run_dir).relative_to(_real(root)))

    def changed_from(self, cp: Any, new: Config, new_label: str) -> dict[str, Any] | None:
        """What differs between the config that played up to ``cp`` (its run's ``config.toml``) and ``new``; None
        when nothing does (or the old config cannot be read)."""
        if cp.run_dir is None:
            return None
        try:
            old = load_config(cp.run_dir / "config.toml")
        except ConfigError:
            return None
        diff = config_diff(old, new)
        if not diff:
            return None
        info = _read_json(cp.run_dir / "run.json")
        return {
            "config_file": (info.get("config_file") if isinstance(info, dict) else None) or f"{cp.run_dir.name}/config.toml",
            "run": cp.run_dir.name,
            "trial": cp.trial_dir.name if cp.trial_dir is not None else None,
            "turn": cp.turn,
            "checkpoint": cp.state.name,
            "config": new_label,
            "changed": diff,
        }

    # ---------------------------------------------------------------- starting

    def start(self, body: Mapping[str, Any]) -> dict[str, Any]:
        argv, config, label = self.start_argv(body)
        self.check_key(config)
        self.check_server(config)
        launch = self._new("start", argv, label, config)
        self._spawn(launch)
        return launch.public(self.runs_dir)

    def resume(self, body: Mapping[str, Any]) -> dict[str, Any]:
        cp = self.checkpoint(body)
        _, config, label = self._config(body.get("config") or self.default_config(cp))
        changed = self.changed_from(cp, config, label)
        launch_id = self._id()
        changed_file = self._write_changed(launch_id, changed) if changed else None
        argv, config, label, cp = self.resume_argv(body, cp, changed_file)
        self.check_key(config)
        self.check_server(config)
        launch = self._new("resume", argv, label, config, launch_id)
        launch.changed_from = changed
        self._spawn(launch)
        return launch.public(self.runs_dir)

    def change_live(self, body: Mapping[str, Any], trial_dir: Path) -> dict[str, Any]:
        """Save and stop the live trial in ``trial_dir``, then resume from the checkpoint it keeps with the config the
        body names. Returns at once; the launch waits in the background."""
        trial_dir = Path(trial_dir)
        _, config, label = self._config(body.get("config"))
        self._options(body, resume=True)  # refused now, not after the wait
        self.check_key(config)
        run_dir = trial_dir.parent
        operator = trial_dir / "operator"
        if not operator.is_dir():
            raise LaunchError(404, "the live trial has no operator folder")
        launch = self._new("change", [], label, config)
        launch.status = "waiting"
        launch.message = "Asked the live trial to save and stop after this turn; waiting for it to end."
        launch.run_dir = None
        write_command(operator, "quit")
        thread = threading.Thread(target=self._change_after_stop, args=(launch, dict(body), run_dir, trial_dir),
                                  name=f"launch-{launch.id}", daemon=True)
        thread.start()
        return launch.public(self.runs_dir)

    def _change_after_stop(self, launch: Launch, body: dict[str, Any], run_dir: Path, trial_dir: Path) -> None:
        deadline = time.monotonic() + CHANGE_WAIT_S
        while time.monotonic() < deadline:
            info = _read_json(run_dir / INFO_NAME)
            alive = isinstance(info, dict) and not info.get("ended") and _pid_alive(info.get("pid"))
            with self.lock:  # a run this launcher started: also wait for its process to exit
                own = [x for x in self.launches.values() if x.run_dir is not None and _real(x.run_dir) == _real(run_dir)
                       and x.proc is not None and x.proc.poll() is None]
            if not alive and not own:
                break
            time.sleep(POLL_S)
        else:
            self._fail(launch, "the live run did not stop within an hour; nothing was started")
            return
        try:
            cp = newest_checkpoint(trial_dir)
            body["checkpoint"] = str(_real(cp.state).relative_to(_real(next(r for r in self.roots() if inside(r, cp.state)))))
            body.pop("save", None)
            _, config, label = self._config(body.get("config"))
            changed = self.changed_from(cp, config, label)
            changed_file = self._write_changed(launch.id, changed) if changed else None
            argv, config, label, cp = self.resume_argv(body, cp, changed_file)
            self.check_server(config)
        except (LaunchError, SaveError, StopIteration) as exc:
            self._fail(launch, f"the live run stopped, but the new run was not started: {exc}")
            return
        launch.argv, launch.changed_from = argv, changed
        launch.message = f"The live run stopped at turn {cp.turn}; going on from {cp.state.name} with {label}."
        self._spawn(launch)

    def _id(self) -> str:
        return datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)

    def _new(self, kind: str, argv: list[str], label: str, config: Config, launch_id: str | None = None) -> Launch:
        launch_id = launch_id or self._id()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        launch = Launch(launch_id, kind, argv, label, config.model.base_url, _now(), self.state_dir / f"{launch_id}.log")
        with self.lock:
            self.launches[launch_id] = launch
        self._record(launch)
        return launch

    def _write_changed(self, launch_id: str, changed: dict[str, Any]) -> Path:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        path = self.state_dir / f"{launch_id}.changed.json"
        path.write_text(json.dumps(changed, ensure_ascii=False, indent=1), encoding="utf-8")
        return path

    def _env(self) -> dict[str, str]:
        env = dict(os.environ if self.environ is None else self.environ)
        env["PYTHONUNBUFFERED"] = "1"
        return env

    def _spawn(self, launch: Launch) -> None:
        try:
            with open(launch.log, "ab") as log:
                proc = subprocess.Popen(launch.argv, cwd=self.repo_root, stdin=subprocess.DEVNULL, stdout=log,
                                        stderr=subprocess.STDOUT, env=self._env(), start_new_session=True, close_fds=True)
        except OSError as exc:
            self._fail(launch, f"could not start the run: {exc}")
            raise LaunchError(500, f"could not start the run: {exc}") from None
        launch.proc, launch.pid, launch.status = proc, proc.pid, "starting"
        self._record(launch)
        self.say(f"launcher: started {' '.join(launch.argv[2:5])} ... (pid {proc.pid}); log {launch.log}")
        threading.Thread(target=self._follow, args=(launch,), name=f"launch-{launch.id}", daemon=True).start()

    def _follow(self, launch: Launch) -> None:
        """Find the run folder in the log, move the log into it, and note how the process ended."""
        proc = launch.proc
        while True:
            code = proc.poll()
            if launch.run_dir is None:
                found = RUN_FOLDER.search(_log_tail(launch.log, 1 << 16)) if launch.log.exists() else None
                if found:
                    self._found_run(launch, Path(os.path.expanduser(found.group(1).strip())))
            if code is not None:
                break
            time.sleep(POLL_S)
        if launch.run_dir is None:  # the last lines may have come with the exit
            found = RUN_FOLDER.search(_log_tail(launch.log, 1 << 16))
            if found:
                self._found_run(launch, Path(os.path.expanduser(found.group(1).strip())))
        launch.exit_code = code
        launch.status = "ended" if code in (0, 130) else "failed"
        if code not in (0, 130):
            tail = [line for line in _log_tail(launch.log).splitlines() if line.strip()]
            launch.message = f"The run exited with code {code}: " + (tail[-1] if tail else "(no output)")
        else:
            launch.message = "The run has ended."
        self._record(launch)

    def _found_run(self, launch: Launch, run_dir: Path) -> None:
        if not run_dir.is_absolute():
            run_dir = self.repo_root / run_dir
        launch.run_dir = _real(run_dir)
        launch.status = "running"
        target = launch.run_dir / LOG_NAME
        try:
            os.replace(launch.log, target)  # the process keeps writing to the same file
            launch.log = target
        except OSError as exc:
            self.say(f"launcher: the log stays in {launch.log} ({exc})")
        self._record(launch)
        if self.on_run is not None:
            try:
                self.on_run(launch.run_dir)
            except Exception as exc:  # noqa: BLE001 - the viewer's trouble must not stop the launch record
                self.say(f"launcher: could not attach the viewer: {exc}")

    def _fail(self, launch: Launch, message: str) -> None:
        launch.status, launch.message = "failed", message
        self._record(launch)

    def _record(self, launch: Launch) -> None:
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            data = launch.public(self.runs_dir)
            data["changed_from"] = launch.changed_from
            tmp = self.state_dir / f".{launch.id}.json.writing"
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.state_dir / f"{launch.id}.json")
        except OSError as exc:
            self.say(f"launcher: could not write the launch record: {exc}")

    # ---------------------------------------------------------------- lists for the page

    def state(self) -> dict[str, Any]:
        with self.lock:
            launches = sorted(self.launches.values(), key=lambda launch: launch.started, reverse=True)
        return {
            "launches": [launch.public(self.runs_dir) for launch in launches],
            "live": [{**r, "server": f"{r['server'][0]}:{r['server'][1]}" if r.get("server") else None,
                      "name": self._name(r["run"])} for r in self.live_runs()],
            "scenarios": self.scenarios(),
            "saves": [{"name": s.get("name"), "turn": (s.get("source") or {}).get("turn"), "created": s.get("created_at")}
                      for s in list_saves(self.saves_dir)],
        }

    def _name(self, run: str) -> str | None:
        """A run folder's path under the runs folder (what ``/api/launch/watch`` takes), None when it is not there."""
        path = Path(run)
        if not path.is_dir() or not inside(self.runs_dir, path):
            return None
        return str(_real(path).relative_to(_real(self.runs_dir)))

    def trial_checkpoints(self, trial_dir: Path) -> list[dict[str, Any]]:
        """A trial's checkpoints, newest first, with the turn, the place and the milestones the loop noted."""
        root = next((r for r in self.roots() if inside(r, trial_dir)), None)
        out = []
        for cp in reversed(trial_checkpoints(trial_dir)):
            game = cp.game
            out.append({
                "checkpoint": str(_real(cp.state).relative_to(_real(root))) if root is not None else str(cp.state),
                "file": cp.state.name if cp.kind != "start" else f"start/{cp.state.name}",
                "kind": cp.kind, "turn": cp.turn,
                "place": game.get("location"), "milestones": list(game.get("milestones") or []),
                "party": game.get("party"), "badges": game.get("badges"),
            })
        return out
