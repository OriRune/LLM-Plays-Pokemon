"""Scenario runner, run summary and replay: the pieces that turn the turn loop into a result.

Nothing here knows a game. The caller hands in an adapter *factory* (zero
arguments, one fresh adapter per call) and a model; ``harness/__main__.py`` is
the one place that builds the real ones.

What a run is
-------------
``run_scenario`` resolves the scenario, creates the run folder, plays
``config.run.trials`` trials with ``harness.core.loop.run_trial``, plays
``config.run.extra_trials_on_split`` more when the result is split, and leaves
``summary.json`` behind. Beside ``config.toml`` it writes ``run.json``: the
resolved scenario (name, pass milestone, budget), the adapter's identity
(ROM hash, emulator version, profile) and the harness's git commit. Together
with each ``trial_<n>/`` folder that is everything ``summarise`` reads, so a
summary can be rebuilt for a crashed run, or years later, from the folder alone.

Trials
------
Trial ``n`` (1, 2, 3 ...) uses seed ``base_seed + n`` and idles
``idle_frames_for(seed, max_idle_frames)`` frames before its first turn. That
function is a pure hash of the seed (not Python's ``random`` module, whose
output may change between versions), so the offset is a function of base seed
and trial number only, and ``replay_trial`` can rebuild it even when
``trial.json`` is missing.

Which trials count
------------------
A trial is *counted* in the pass rate unless it is excluded. Excluded:

* ``error``: the trial ended in an error (the model server failed on five turns
  in a row, or the harness or emulator raised);
* ``stopped``: the operator interrupted the run;
* ``assisted``: any human intervention (a hint or a checkpoint load);
* ``unfinished``: no ``trial.json`` (the process died mid-trial).

None of these is a failed trial. A trial can fall in more than one category;
the per-category counts are for each category and ``excluded.total`` counts
distinct trials.

Split result (the rule chosen)
------------------------------
After the first ``trials`` trials, among the *counted* ones: the result is
split when at least one passed and at least one did not
(``0 < passed < counted``). For the default 3 trials that is 1 or 2 passes out
of 3, as the spec says; with 2 counted trials it is 1 of 2; with 1 counted
trial, or none, it is never split; a run of all passes or all fails is never
split. Excluded trials do not count towards "counted", so 3 trials with one
errored and one pass, one fail is split. Extra trials are not repeated: the
check happens once, after the initial batch, and the extras are not replacements
for excluded trials. A scenario with no pass milestone (the open run) has no
pass or fail and is never split.

Replay
------
``replay_trial`` re-executes one recorded trial without any model, from its
scenario start and idle offset, feeding the adapter the logged actions, and
compares every turn with the log. See ``ReplayResult``.

Resumed runs
------------
``resume_run`` starts a new run folder with one trial that continues from a
checkpoint (``harness.core.saves``) with whatever model and switches the config
says. The checkpoint and its sidecars are copied into ``trial_1/start/`` first,
so the run stands on its own: it can be replayed, and resumed again, after the
source is deleted. Memory: by default the knowledge base is carried over when
the config has ``knowledge_base`` on, and the notes when it has ``notes`` on,
the story so far when it has ``[story] enabled`` (the checkpoint's ``.story.json``
sidecar, see ``harness.core.story``),
and the adapter keeps its own memory (exploration); ``fresh_memory`` carries
none of them. The history and the stuck detector always start empty. Without a
scenario the trial is an open continuation (no pass milestone, scenario name
``resume``, budget ``DEFAULT_RESUME_BUDGET`` unless given), so it never enters a
pass rate; with one, that scenario's pass milestone and budget apply, and a
save that has already reached the milestone is refused. ``run.json`` and
``trial.json`` hold ``resumed_from``: the source (run, trial, turn, checkpoint
or save name, model, preset, switches, scenario, commit, and the source's own
``resumed_from``), ``start``, ``frames``, ``memory`` (``inherited`` or
``fresh``), what was carried, and the milestones reached before. Turn numbers
continue from the checkpoint, so a summary or a replay of such a trial starts
at that turn plus one.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import statistics
import subprocess
import tomllib
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from PIL import Image

from harness.core.config import Config, ConfigError, apply_overrides, parse_config
from harness.core.interfaces import Adapter, Button, Press, Scenario
from harness.core.loop import (
    Model, ResumeFrom, describe_presses, run_trial, start_from_checkpoint, walk_around_for, watch_scenario,
)
from harness.core.reply import action_json
from harness.core.memory import KnowledgeBase, Notes
from harness.core.model_client import ModelError
from harness.core.recap import RECAP_SUFFIX
from harness.core.story import STORY_SUFFIX
from harness.core.runlog import ASSISTING_KINDS, RunLog, TrialData, TrialLog, TurnRecord, read_trial, scrub_home
from harness.core.spending import SPENDING_FILE, dollars, earlier_spent, metered
from harness.core.saves import (
    KNOWLEDGE_SUFFIX,
    NOTES_SUFFIX,
    START_NAME,
    Checkpoint,
    copy_checkpoint,
    describe_source,
    notes_at_checkpoint,
    source_info,
)

__all__ = [
    "AdapterUnavailable",
    "Divergence",
    "ModelUnavailable",
    "ReplayResult",
    "RunOutcome",
    "RunnerError",
    "ScenarioError",
    "SummaryError",
    "TrialOutcome",
    "format_compare",
    "format_report",
    "format_turn_line",
    "idle_frames_for",
    "is_split",
    "preflight_model",
    "read_run_config",
    "replay_inputs",
    "replay_trial",
    "resolve_scenario",
    "resume_inputs",
    "resume_run",
    "run_scenario",
    "summarise",
    "write_summary",
]

SUMMARY_VERSION = 1
SUMMARY_FILE = "summary.json"
RUN_FILE = "run.json"
RESUME_SCENARIO = "resume"
"""The scenario name of a resumed run played without ``--scenario``: an open continuation."""
DEFAULT_RESUME_BUDGET = 1000
START_NAME_DIR = "start"
"""The folder of a resumed trial that holds the copy of the checkpoint it started from."""
SOURCE_FILE = "source.json"
"""``trial_<n>/start/source.json``: the trial's ``resumed_from``, kept beside the copied
checkpoint so it survives a crash before ``trial.json`` is written."""
_PROJECT_ROOT = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------------
# Errors. Each carries the exit code the command line uses.
# --------------------------------------------------------------------------


class RunnerError(Exception):
    exit_code = 1


class ScenarioError(RunnerError):
    """The configured scenario is not one the adapter offers."""

    exit_code = 3


class AdapterUnavailable(RunnerError):
    """The adapter could not be created (a ROM it refuses, a missing file ...)."""

    exit_code = 4


class ModelUnavailable(RunnerError):
    """The model server could not be reached before the first turn."""

    exit_code = 5


class SummaryError(RunnerError):
    """A run folder cannot be summarised (no readable ``config.toml``)."""

    exit_code = 2


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_name("." + path.name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(text.encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _json_text(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2) + "\n"


def _round(x: float | None, digits: int = 3) -> float | None:
    return None if x is None else round(x, digits)


def _ratio(num: int | float, den: int | float) -> float | None:
    return round(num / den, 4) if den else None


def _stats(values: Sequence[float]) -> dict[str, Any] | None:
    if not values:
        return None
    return {
        "n": len(values),
        "mean": _round(statistics.fmean(values)),
        "median": _round(statistics.median(values)),
        "min": _round(min(values)),
        "max": _round(max(values)),
    }


def idle_frames_for(seed: int, max_idle_frames: int) -> int:
    """The number of frames trial ``seed`` idles before its first turn, in
    ``[0, max_idle_frames]``. A pure function of the seed: one draw from a
    generator seeded with it (a BLAKE2 hash, stable across Python versions)."""
    digest = hashlib.blake2b(f"idle-frames:{seed}".encode(), digest_size=8).digest()
    return int.from_bytes(digest, "big") % (max_idle_frames + 1)


def is_split(counted_passes: Sequence[bool]) -> bool:
    """The split-result rule: among the counted trials of the initial batch, some
    passed and some did not. See the module docstring."""
    passed = sum(1 for p in counted_passes if p)
    return 0 < passed < len(counted_passes)


def harness_git_info() -> dict[str, Any]:
    """The harness's own git commit, or ``None`` values when there is no commit
    (not a repository, or a repository with no commits yet)."""

    def git(*args: str) -> str | None:
        try:
            done = subprocess.run(
                ["git", *args], cwd=_PROJECT_ROOT, capture_output=True, text=True, timeout=10, check=False
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    commit = git("rev-parse", "HEAD")
    if not commit:
        return {"harness_git_commit": None, "harness_git_dirty": None}
    return {"harness_git_commit": commit, "harness_git_dirty": bool(git("status", "--porcelain"))}


def resolve_scenario(adapter: Adapter, name: str) -> Scenario:
    """The scenario ``name`` from ``adapter.scenarios()``.

    If the adapter has a ``find_scenario`` method (the game's own short forms,
    such as ``S1``) it is tried first. Otherwise, in order: exact name, name
    ignoring case, the part before the first underscore (``s1`` for
    ``s1_leave_home``), a unique prefix. ``ScenarioError`` lists the valid names.
    """
    table = adapter.scenarios()
    lookup = getattr(adapter, "find_scenario", None)
    if callable(lookup):
        try:
            found = lookup(name)
            if isinstance(found, Scenario):
                return found
        except KeyError:
            pass
    key = name.strip().casefold()
    if name in table:
        return table[name]
    for matcher in (
        lambda n: n.casefold() == key,
        lambda n: n.casefold().split("_")[0] == key,
        lambda n: n.casefold().startswith(key),
    ):
        hits = [s for n, s in table.items() if key and matcher(n)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            names = ", ".join(s.name for s in hits)
            raise ScenarioError(f"scenario {name!r} is ambiguous: it matches {names}")
    raise ScenarioError(f"unknown scenario {name!r}; valid names: {', '.join(table) or '(none)'}")


def preflight_model(model: Any) -> list[str] | None:
    """Check the model server answers before the first trial starts. Uses
    ``model.list_models()`` when the model has one (``ModelClient`` does) and
    returns the names it lists; a model without it is assumed reachable.
    Raises ``ModelUnavailable``."""
    lister = getattr(model, "list_models", None)
    if not callable(lister):
        return None
    try:
        return list(lister())
    except ModelError as exc:
        raise ModelUnavailable(f"the model server cannot be reached ({exc.kind}): {exc.message}") from exc


# --------------------------------------------------------------------------
# Running
# --------------------------------------------------------------------------


@dataclass
class TrialOutcome:
    """What the runner knows about a finished trial while the run is going."""

    n: int
    seed: int
    idle_frames: int
    end_reason: str
    passed: bool
    assisted: bool
    turns: int
    error: str | None = None
    milestones: dict[str, int] = field(default_factory=dict)
    stopped_because: str | None = None

    @property
    def counted(self) -> bool:
        return self.end_reason not in ("error", "stopped") and not self.assisted


@dataclass
class RunOutcome:
    run_dir: Path
    scenario: Scenario
    trials: list[TrialOutcome]
    interrupted: bool
    summary: dict[str, Any]


def _close(adapter: Any) -> None:
    closer = getattr(adapter, "close", None)
    if callable(closer):
        try:
            closer()
        except Exception:  # a failed close must not hide the trial's result
            pass


def run_scenario(
    config: Config,
    adapter_factory: Callable[[], Adapter],
    model: Model,
    *,
    budget_turns: int | None = None,
    report: Callable[[str], None] | None = None,
    on_turn: Callable[[TrialLog, TurnRecord], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    check_model: bool = True,
    observer: Callable[[str, dict[str, Any]], None] | None = None,
    start_paused: bool = False,
    config_file: str | None = None,
    tags: Mapping[str, Any] | None = None,
) -> RunOutcome:
    """Run the scenario named in ``config.run.scenario`` for its trials.

    ``adapter_factory()`` gives a fresh adapter each call; the first one is also
    used to read the scenario table and the adapter's identity, and then plays
    trial 1 (nothing has run on it). ``budget_turns`` replaces the scenario's
    turn budget (recorded in ``run.json``). ``report`` receives one line per
    event (run folder, each finished trial); ``on_turn`` is called after each
    logged turn. ``should_stop`` is polled between turns and trials: a true
    value ends the trial as ``stopped`` and the run there.

    Raises ``ScenarioError``, ``AdapterUnavailable`` or ``ModelUnavailable``
    before anything is written to ``runs_dir``. Once trials are running, nothing
    is raised for game or model trouble: it is recorded in the trial, and the
    summary is written whatever happens, including on Ctrl-C (which ends the
    current trial as ``stopped``).
    """
    say = report or (lambda line: None)
    try:
        probe = adapter_factory()
        scenario = resolve_scenario(probe, config.run.scenario)
        identity = dict(probe.describe())
    except RunnerError:
        raise
    except Exception as exc:
        raise AdapterUnavailable(f"{type(exc).__name__}: {exc}") from exc

    overridden_budget = budget_turns is not None
    if budget_turns is not None:
        if isinstance(budget_turns, bool) or not isinstance(budget_turns, int) or budget_turns < 1:
            raise ConfigError(f"budget: must be an integer of at least 1, got {budget_turns!r}")
        scenario = replace(scenario, budget_turns=budget_turns)
    config = apply_overrides(config, {"run.scenario": scenario.name})  # canonical name in config.toml and the folder

    if check_model:
        listed = preflight_model(model)
        if listed is not None and config.model.name not in listed:
            say(f"warning: the server lists {', '.join(listed) or 'no models'}, not {config.model.name!r}; "
                "continuing (some servers answer to any name)")

    git = harness_git_info()
    provenance = {**{k: v for k, v in identity.items()}, **git}
    run = RunLog(config, {k: "" if v is None else v for k, v in {**provenance, "budget_turns": scenario.budget_turns}.items()})
    run_info = {
        "v": SUMMARY_VERSION,
        "scenario": {
            "name": scenario.name,
            "description": scenario.description,
            "pass_milestone": scenario.pass_milestone,
            **_fail_record(scenario),
            "budget_turns": scenario.budget_turns,
            "budget_overridden": overridden_budget,
            "start_state": Path(scenario.state_path).name,
        },
        "provenance": _plain(provenance),
        **({"config_file": config_file} if config_file else {}),  # the name only, for the results page
        **({"tags": _plain(tags)} if tags else {}),  # what a caller such as tools/bench.py marks the run with
    }
    _atomic_write_text(run.path / RUN_FILE, _json_text(run_info))
    say(f"Run folder: {scrub_home(str(run.path))}")
    model = metered(model, config, path=run.path / SPENDING_FILE)  # the spending limit, if the run has one (WP8.63)

    stop = should_stop or (lambda: False)
    outcomes: list[TrialOutcome] = []
    interrupted = False
    planned = config.run.trials
    split_checked = False
    n = 1
    try:
        while n <= planned:
            if stop():
                interrupted = True
                break
            adapter = probe if n == 1 else None
            outcome = _run_one_trial(config, run, n, scenario, adapter, adapter_factory, model, on_turn, stop, observer,
                                     start_paused=start_paused and n == 1)
            outcomes.append(outcome)
            say(_trial_line(outcome, planned, scenario))
            write_summary(run.path)
            if outcome.end_reason == "stopped":
                interrupted = True
                break
            if n == config.run.trials and not split_checked:
                split_checked = True
                if scenario.pass_milestone is not None and config.run.extra_trials_on_split > 0:
                    counted = [o for o in outcomes if o.counted]
                    if is_split([o.passed for o in counted]):
                        planned += config.run.extra_trials_on_split
                        say(
                            f"Split result ({sum(o.passed for o in counted)} of {len(counted)} counted trials passed): "
                            f"running {config.run.extra_trials_on_split} extra trials"
                        )
            n += 1
    except KeyboardInterrupt:
        interrupted = True
    finally:
        summary = write_summary(run.path)
    return RunOutcome(run.path, scenario, outcomes, interrupted, summary)


def _fail_record(scenario: Scenario) -> dict[str, Any]:
    """The scenario's fail and recorded milestones for ``run.json``, only when it has any."""
    out: dict[str, Any] = {}
    if scenario.fail_milestones:
        out["fail_milestones"] = list(scenario.fail_milestones)
    if scenario.record_milestones:
        out["record_milestones"] = list(scenario.record_milestones)
    return out


def _plain(obj: Any) -> Any:
    """JSON-safe copy of provenance: only str, int, float, bool, None, lists and dicts."""
    if isinstance(obj, Mapping):
        return {str(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    return str(obj)


def resume_run(
    config: Config,
    adapter_factory: Callable[[], Adapter],
    model: Model,
    source: Checkpoint,
    *,
    fresh_memory: bool = False,
    scenario_name: str | None = None,
    budget_turns: int | None = None,
    report: Callable[[str], None] | None = None,
    on_turn: Callable[[TrialLog, TurnRecord], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    check_model: bool = True,
    observer: Callable[[str, dict[str, Any]], None] | None = None,
    start_paused: bool = False,
    config_file: str | None = None,
    tags: Mapping[str, Any] | None = None,
    changed_from: Mapping[str, Any] | None = None,
    restore: Callable[[Any], None] | None = None,
) -> RunOutcome:
    """A new run of one trial that continues from ``source`` (see "Resumed runs" above).

    ``restore`` (``ResumeFrom.restore``, WP5.11) is given only by ``tools/continue_from.py``.

    ``changed_from`` (WP8.40, the settings page's "change settings") is recorded in ``run.json`` as it is: the run
    resumed from this checkpoint was started with other settings than the one before it (the old config file and the
    values that differ), so a chain of runs says where its conditions changed.

    ``scenario_name`` gives the trial that scenario's pass milestone and budget;
    ``budget_turns`` (turns played after the checkpoint) replaces the budget. Raises
    ``ScenarioError`` (unknown scenario, or its milestone already reached in the save),
    ``AdapterUnavailable`` (no adapter, or it cannot load the checkpoint) or
    ``ModelUnavailable`` before anything is written to ``runs_dir``."""
    say = report or (lambda line: None)
    if budget_turns is not None and (isinstance(budget_turns, bool) or not isinstance(budget_turns, int) or budget_turns < 1):
        raise ConfigError(f"budget: must be an integer of at least 1, got {budget_turns!r}")
    try:
        probe = adapter_factory()
        identity = dict(probe.describe())
        scenario = resolve_scenario(probe, scenario_name) if scenario_name is not None else Scenario(
            RESUME_SCENARIO,
            f"continue from {describe_source(source_info(source))}",
            source.state,
            None,
            DEFAULT_RESUME_BUDGET,
        )
    except RunnerError:
        raise
    except Exception as exc:
        raise AdapterUnavailable(f"{type(exc).__name__}: {exc}") from exc
    overridden_budget = budget_turns is not None
    if budget_turns is not None:
        scenario = replace(scenario, budget_turns=budget_turns)
    try:
        before = start_from_checkpoint(probe, source.state, keep_memory=not fresh_memory)
    except Exception as exc:
        raise AdapterUnavailable(f"the adapter cannot load {source.state}: {type(exc).__name__}: {exc}") from exc
    if scenario.pass_milestone is not None and scenario.pass_milestone in before:
        raise ScenarioError(
            f"the save already has {scenario.pass_milestone!r}, the milestone scenario {scenario.name} passes on "
            f"(reached by turn {source.turn}); resume without --scenario, or name a later scenario"
        )
    config = apply_overrides(config, {"run.scenario": scenario.name, "run.trials": 1})
    origin = source_info(source)
    limit, spent = config.run.spend_limit_usd, 0.0
    if limit > 0 and config.run.spend_limit_includes_earlier:
        runs = source.run_dir.parent if source.run_dir is not None else Path(config.run.runs_dir)
        spent = earlier_spent(origin, runs)
        if spent >= limit:
            raise ConfigError(f"run.spend_limit_usd: this game has already spent {dollars(spent)}, and its limit is "
                              f"{dollars(limit)}; raise the limit to go on")

    if check_model:
        listed = preflight_model(model)
        if listed is not None and config.model.name not in listed:
            say(f"warning: the server lists {', '.join(listed) or 'no models'}, not {config.model.name!r}; "
                "continuing (some servers answer to any name)")

    git = harness_git_info()
    provenance = {**identity, **git}
    run = RunLog(config, {k: "" if v is None else v for k, v in {
        **provenance, "budget_turns": scenario.budget_turns,
        "resumed_from": describe_source(origin), "memory": "fresh" if fresh_memory else "inherited"}.items()})
    resumed: dict[str, Any] = {
        **origin,
        "start": f"{START_NAME_DIR}/{START_NAME}",
        "frames": source.frames,
        "memory": "fresh" if fresh_memory else "inherited",
        "memory_carried": {},
        "memory_notes": [],
        "milestones_before": list(before),
        "with_scenario": scenario_name is not None,
    }
    say(f"Run folder: {scrub_home(str(run.path))}")
    say(f"Resuming from {describe_source(origin)}: the first turn is {source.turn + 1}")
    for note in source.notes:
        say(f"note: {note}")

    def setup(trial: TrialLog) -> ResumeFrom:
        start = copy_checkpoint(source.state, trial.start_dir, START_NAME)
        carried, lines = _carry_memory(config, source, start, trial, fresh_memory)
        resumed["memory_carried"], resumed["memory_notes"] = carried, lines
        for line in lines:
            say(f"memory: {line}")
        (trial.start_dir / SOURCE_FILE).write_text(_json_text(_plain(resumed)), encoding="utf-8")
        trial.resumed_from = _plain(resumed)
        _atomic_write_text(run.path / RUN_FILE, _json_text(run_info()))
        return ResumeFrom(start, source.turn, source.frames, keep_memory=not fresh_memory, restore=restore)

    def run_info() -> dict[str, Any]:
        return {
            "v": SUMMARY_VERSION,
            "scenario": {
                "name": scenario.name,
                "description": scenario.description,
                "pass_milestone": scenario.pass_milestone,
                **_fail_record(scenario),
                "budget_turns": scenario.budget_turns,
                "budget_overridden": overridden_budget,
                "start_state": f"trial_1/{START_NAME_DIR}/{START_NAME}",
            },
            "provenance": _plain(provenance),
            "resumed_from": _plain(resumed),
            **({"config_file": config_file} if config_file else {}),
            **({"tags": _plain(tags)} if tags else {}),
            **({"changed_from": _plain(changed_from)} if changed_from else {}),
        }

    _atomic_write_text(run.path / RUN_FILE, _json_text(run_info()))
    model = metered(model, config, earlier=spent, path=run.path / SPENDING_FILE)
    if spent:
        say(f"This game has spent {dollars(spent)} of its limit of {dollars(limit)} so far")
    stop = should_stop or (lambda: False)
    outcomes: list[TrialOutcome] = []
    interrupted = False
    try:
        if stop():
            interrupted = True
        else:
            outcome = _run_one_trial(config, run, 1, scenario, probe, adapter_factory, model, on_turn, stop, observer,
                                     start_paused=start_paused,
                                     resume_setup=setup)
            outcomes.append(outcome)
            say(_trial_line(outcome, 1, scenario))
            interrupted = outcome.end_reason == "stopped"
    except KeyboardInterrupt:
        interrupted = True
    finally:
        summary = write_summary(run.path)
    return RunOutcome(run.path, scenario, outcomes, interrupted, summary)


def _carry_memory(
    config: Config, source: Checkpoint, start: Path, trial: TrialLog, fresh: bool
) -> tuple[dict[str, bool], list[str]]:
    """Put the memory the resumed trial starts with into its folder. Returns what was
    carried (``knowledge``, ``notes``, ``exploration``) and one plain line per decision."""
    carried = {"knowledge": False, "notes": False, "exploration": not fresh}
    if fresh:
        return carried, ["fresh (--fresh-memory): no goals, memory entries, notes or exploration memory are carried over"]
    lines: list[str] = []
    knowledge = start.with_name(start.name + KNOWLEDGE_SUFFIX)
    notes = start.with_name(start.name + NOTES_SUFFIX)
    if not notes.is_file():
        found = notes_at_checkpoint(source, notes)  # an older checkpoint: the trial's notes up to its turn
        if found is not None and found[1]:
            lines.append(found[1])
    has_kb, has_notes = knowledge.is_file(), notes.is_file()
    if config.help.knowledge_base:
        if has_kb:
            shutil.copyfile(knowledge, trial.knowledge_path)
            kb = KnowledgeBase.load(trial.knowledge_path)
            lines.append(f"the knowledge base is carried over ({len(kb.goals)} goals, {len(kb.entries)} entries)")
            carried["knowledge"] = True
        elif has_notes:
            lines.append("the save holds notes, not a knowledge base, and this config uses the knowledge base: it starts empty")
        else:
            lines.append("the save holds no knowledge base: it starts empty")
    if config.help.notes:
        if has_notes:
            shutil.copyfile(notes, trial.notes_path)
            lines.append(f"{len(Notes.load(trial.notes_path, 10**9))} notes are carried over")
            carried["notes"] = True
        elif has_kb:
            lines.append("the save holds a knowledge base, not notes, and this config uses notes: they start empty")
        else:
            lines.append("the save holds no notes: they start empty")
    if config.story.enabled:
        story = start.with_name(start.name + STORY_SUFFIX)
        if story.is_file():
            try:
                count = len(json.loads(story.read_text(encoding="utf-8")).get("entries") or [])
            except (OSError, ValueError, AttributeError):
                count = 0
            lines.append(f"the story so far is carried over ({count} entries); this run's story goes on from it")
            carried["story"] = True
        else:
            lines.append("the save holds no story: it starts empty")
    if getattr(config.help, "recap", False):
        recap = start.with_name(start.name + RECAP_SUFFIX)
        try:
            count = len(json.loads(recap.read_text(encoding="utf-8")).get("recaps") or [])
        except (OSError, ValueError, AttributeError):
            count = 0
        lines.append(f"the recaps of earlier play are carried over ({count})" if count
                     else "the save holds no recaps of earlier play: they start empty")
    lines.append("the game adapter's own memory (what has been explored) is carried over")
    return carried, [line for line in lines if line]


def resume_inputs(trial_dir: Path | str) -> ResumeFrom | None:
    """How a resumed trial started (from its ``trial.json``, else ``start/source.json``, else
    the run's ``run.json``), or None for a trial that started from its scenario."""
    trial_dir = Path(trial_dir)
    info = None
    for path in (trial_dir / "trial.json", trial_dir / START_NAME_DIR / SOURCE_FILE):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            info = data.get("resumed_from") if path.name == "trial.json" else data
            if info is not None or path.name != "trial.json":
                break
    if info is None:
        warnings: list[str] = []
        info = _read_run_info(trial_dir.parent, warnings).get("resumed_from")
    if not isinstance(info, dict):
        return None
    start = trial_dir / str(info.get("start") or f"{START_NAME_DIR}/{START_NAME}")
    return ResumeFrom(start, int(info.get("turn") or 0), int(info.get("frames") or 0),
                      keep_memory=info.get("memory") != "fresh")


def _run_one_trial(
    config: Config,
    run: RunLog,
    n: int,
    scenario: Scenario,
    first_adapter: Adapter | None,
    adapter_factory: Callable[[], Adapter],
    model: Model,
    on_turn: Callable[[TrialLog, TurnRecord], None] | None,
    should_stop: Callable[[], bool],
    observer: Callable[[str, dict[str, Any]], None] | None = None,
    resume_setup: Callable[[TrialLog], ResumeFrom] | None = None,
    start_paused: bool = False,
) -> TrialOutcome:
    seed = config.run.base_seed + n
    watch = None
    if observer is not None:  # the loop's events (see loop.Observer), with the trial number added
        def watch(name: str, data: dict[str, Any]) -> None:
            observer(name, {"trial": n, **data})
    idle = 0 if resume_setup is not None else idle_frames_for(seed, config.run.max_idle_frames)
    trial = run.trial(n, seed, idle)
    resume = resume_setup(trial) if resume_setup is not None else None
    if on_turn is not None:
        original = trial.log_turn

        def log_turn(record: TurnRecord, frame: Any = None) -> None:
            original(record, frame)
            on_turn(trial, record)

        trial.log_turn = log_turn  # type: ignore[method-assign]
    adapter: Adapter | None = first_adapter
    result = None
    error: str | None = None
    try:
        if adapter is None:
            adapter = adapter_factory()
        result = run_trial(config, adapter, model, trial, scenario, seed=seed, idle_frames=idle, should_stop=should_stop,
                           observer=watch, resume=resume, start_paused=start_paused)
    except KeyboardInterrupt:
        error = None
        if not trial.trial_json_path.exists():
            trial.finalize("stopped", turns_played=None)
        return _outcome_from_disk(trial, "stopped")
    except Exception as exc:  # run_trial has already logged a loop failure; this covers the rest
        error = f"{type(exc).__name__}: {exc}"
        if not trial.trial_json_path.exists():
            trial.finalize("error", error=error)
    finally:
        _close(adapter)
    if result is not None:
        return TrialOutcome(
            n=n,
            seed=seed,
            idle_frames=idle,
            end_reason=result.end_reason,
            passed=result.passed,
            assisted=trial.intervention_count > 0,
            turns=result.turns,
            error=result.error,
            milestones=dict(result.milestones),
            stopped_because=result.stopped_because,
        )
    return _outcome_from_disk(trial, "error", error)


def _outcome_from_disk(trial: TrialLog, end_reason: str, error: str | None = None) -> TrialOutcome:
    data = json.loads(trial.trial_json_path.read_text(encoding="utf-8"))
    return TrialOutcome(
        n=trial.n,
        seed=trial.seed,
        idle_frames=trial.idle_frames,
        end_reason=data.get("end_reason", end_reason),
        passed=bool(data.get("passed")),
        assisted=bool(data.get("assisted")),
        turns=int(data.get("turns_played", 0)),
        error=data.get("error") or error,
        milestones=dict(data.get("milestones", {})),
    )


def _trial_line(o: TrialOutcome, planned: int, scenario: Scenario) -> str:
    if o.end_reason == "passed":
        what = f"passed after {o.turns} turns"
    elif o.end_reason == "budget":
        what = (
            f"ran its {o.turns}-turn budget (open run)"
            if scenario.pass_milestone is None
            else f"did not pass in {o.turns} turns"
        )
    elif o.end_reason == "failed":
        hit = [m for m in scenario.fail_milestones if m in o.milestones]
        what = f"failed after {o.turns} turns ({', '.join(hit) or 'a fail milestone'})"
    elif o.end_reason == "error":
        what = f"ERROR after {o.turns} turns: {o.error}"
    else:
        what = f"stopped after {o.turns} turns" + (f" ({o.stopped_because})" if o.stopped_because else "")
    extras = []
    if o.assisted:
        extras.append("assisted, not counted")
    if o.end_reason in ("error", "stopped"):
        extras.append("not counted")
    if o.milestones:
        extras.append("milestones " + ", ".join(f"{k}@{v}" for k, v in o.milestones.items()))
    tail = f" [{'; '.join(extras)}]" if extras else ""
    return f"trial {o.n}/{planned}: {what} (seed {o.seed}, idle {o.idle_frames} frames){tail}"


def format_turn_line(trial_n: int, record: TurnRecord) -> str:
    """One compact line for ``--verbose``: trial, turn, mode, actions, stop event, feedback."""
    if record.skipped:
        acts = f"(skipped: {record.invalid_reason})"
    else:
        acts = describe_presses(record.actions) or "(no presses)"
    stop = f" !{record.stop_event}" if record.stop_event else ""
    feedback = " ".join(record.feedback.split())
    if len(feedback) > 90:
        feedback = feedback[:89] + "…"
    ms = f" *{','.join(record.milestones_new)}" if record.milestones_new else ""
    return f"  [t{trial_n} #{record.turn}] {record.mode:<9} {acts}{stop}{ms} | {feedback}"


# --------------------------------------------------------------------------
# Summary
# --------------------------------------------------------------------------


#: Switches added after the first run folders were written; read as off when absent.
_LATER_SWITCHES = ("auto_advance_text", "knowledge_base", "reflection", "commentary")


def read_run_config(run_dir: Path | str) -> Config:
    """The run's saved ``config.toml``. A run folder lists every switch it had, so a
    ``[help]`` table without ``auto_advance_text``, ``knowledge_base``,
    ``reflection`` or ``commentary`` was written before that switch existed: it is read as off, not
    as the preset's value, so an old trial is replayed and summarised as it was
    played."""
    run_dir = Path(run_dir)
    path = run_dir / "config.toml"
    try:
        try:
            with open(path, "rb") as fh:
                data = tomllib.load(fh)
        except FileNotFoundError:
            raise ConfigError(f"{path}: config file not found") from None
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{path}: not valid TOML: {exc}") from None
        help_table = data.get("help")
        if isinstance(help_table, dict):
            missing = {name: False for name in _LATER_SWITCHES if name not in help_table}
            if missing:
                data = {**data, "help": {**help_table, **missing}}
        try:
            return parse_config(data, base_dir=path.resolve().parent)
        except ConfigError as exc:
            raise ConfigError(f"{path}: {exc}") from None
    except ConfigError as exc:
        raise SummaryError(f"{run_dir}: cannot read the run's config.toml: {exc}") from exc


def _read_run_info(run_dir: Path, warnings: list[str]) -> dict[str, Any]:
    path = run_dir / RUN_FILE
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
        return data
    except (OSError, ValueError) as exc:
        warnings.append(f"{RUN_FILE} unreadable ({exc}); scenario details and provenance are missing")
        return {}


def _trial_dirs(run_dir: Path) -> list[tuple[int, Path]]:
    found = []
    for child in run_dir.iterdir() if run_dir.is_dir() else []:
        name = child.name
        if child.is_dir() and name.startswith("trial_") and name[6:].isdigit():
            found.append((int(name[6:]), child))
    return sorted(found)


def _starts(text: str, prefix: str) -> bool:
    return (text or "").startswith(prefix)


def _reply_counts(r: TurnRecord) -> tuple[int, int, bool]:
    """``(replies received, failed calls, final call returned a reply)`` for one turn."""
    calls = r.extra.get("model_calls")
    if isinstance(calls, list):
        failed = sum(1 for c in calls if isinstance(c, dict) and "error" in c)
        received = len(calls) - failed
    else:
        model_error = _starts(r.invalid_reason or "", "model_error")
        received = len(r.attempts) + (0 if model_error else 1)
        failed = 1 if model_error else 0
    return received, failed, received > len(r.attempts)


def _parse_time(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None


class _Metrics:
    """Turn-level counters, summed over any number of trials. ``result()`` is the
    dict stored under ``metrics`` for a trial and under ``aggregate`` for a run."""

    def __init__(self) -> None:
        self.turns = 0
        self.received = 0
        self.invalid = 0
        self.invalid_by_reason: Counter[str] = Counter()
        self.truncated = 0
        self.model_errors = 0
        self.skipped = 0
        self.model_error_turns = 0
        self.nudges = self.areas = self.rethinks = self.helps = self.walk_reminders = self.escalations = 0
        self.stop_events: Counter[str] = Counter()
        self.latency: list[float] = []
        self.wall: list[float] = []
        self.prompt_tokens: list[int] = []
        self.completion_tokens: list[int] = []
        self.cap_turns = 0
        self.unknown_turns = 0
        # thinking (WP3.9), from the calls' thinking fields; logs from before them count nothing
        self.thinking_logged = 0
        self.thinking_calls = 0
        self.thinking_by_reason: Counter[str] = Counter()
        self.thinking_cut = 0
        self.thinking_tokens = 0
        self.thinking_estimated = 0
        # the goal ladder (WP8.18): ladders run, by outcome, and waiting goals that came back
        self.ladders = 0
        self.ladder_outcomes: Counter[str] = Counter()
        self.ladder_calls = 0
        self.ladder_unanswered = 0
        self.waiting_woken = 0
        # the explore action (WP7.33): turns logged with it, windows opened, turns offered, explores sent
        # in a window and outside one, and those that walked
        self.explore_logged = self.explore_windows = self.explore_offered = 0
        self.explore_sent = self.explore_used = self.explore_unavailable = 0
        # a claim's test (WP8.43): turns logged with it, offers made, turns offered, tests sent, walked, done,
        # sent with no offer open
        self.test_logged = self.test_made = self.test_offered = 0
        self.test_sent = self.test_used = self.test_done = self.test_unavailable = 0
        # the goal menu (WP8.28): triggers seen, menus asked, picks by kind (keep, candidate, own, invalid),
        # picks that changed the goals, and why no menu was asked
        self.menu_triggers = self.menu_offered = self.menu_applied = 0
        self.menu_picks: Counter[str] = Counter()
        self.menu_not_offered: Counter[str] = Counter()
        # the matchup record (WP8.52): decision readings, lines rendered, the P1 strata, and the move each
        # decision's act executed by what the line said of it
        self.matchups: Counter[str] = Counter()
        self.matchup_executed: Counter[str] = Counter()

    def _add_thinking(self, calls: Any) -> None:
        for c in calls if isinstance(calls, list) else []:
            if not isinstance(c, dict) or "thinking_level" not in c:
                continue
            self.thinking_logged += 1
            if c.get("thinking_level") not in (None, "off"):
                self.thinking_calls += 1
                self.thinking_by_reason[str(c.get("thinking_reason"))] += 1
            self.thinking_cut += bool(c.get("thinking_cut"))
            tokens = c.get("thinking_tokens")
            if isinstance(tokens, int) and not isinstance(tokens, bool):
                self.thinking_tokens += tokens
                self.thinking_estimated += bool(c.get("thinking_tokens_estimated")) and tokens > 0

    def _add_matchup(self, matchup: dict[str, Any], transcript: Any) -> None:
        """One decision reading's ``extra["matchups"]`` (WP8.52) and its act's ``extra["transcript"]``."""
        self.matchups["decision_readings"] += 1
        self.matchups["lines"] += bool(matchup.get("line"))
        self.matchups["rendered"] += bool(matchup.get("rendered"))
        if matchup.get("line") and matchup.get("stratum") in ("S", "W"):
            self.matchups[f"stratum_{matchup['stratum']}"] += 1
        uses = transcript.get("uses") if isinstance(transcript, dict) else None
        mine = [u for u in uses or () if isinstance(u, dict) and u.get("side") == "player"
                and u.get("attribution") == "ok"]
        if not mine or not matchup.get("line"):
            return
        row = (matchup.get("counts") or {}).get(mine[0].get("move")) or {}
        kind = next((k for k in ("super", "weak", "none") if k in row), "no_message" if row else "no_use")
        self.matchup_executed[kind] += 1

    def add(self, records: Sequence[TurnRecord]) -> None:
        previous: datetime | None = None
        for r in sorted(records, key=lambda rec: rec.turn):
            if r.intervention is not None and r.intervention.kind == "manual":
                continue  # a turn the operator played: no model call, nothing to measure about the model
            self.turns += 1
            received, failed, final = _reply_counts(r)
            self.received += received
            self.model_errors += failed
            for a in r.attempts:
                self.invalid += 1
                self.invalid_by_reason[a.invalid_reason] += 1
                self.truncated += bool(a.truncated)
            if final:
                self.truncated += bool(r.truncated)
                if r.invalid_reason and not _starts(r.invalid_reason, "model_error"):
                    self.invalid += 1
                    self.invalid_by_reason[r.invalid_reason] += 1
            if r.skipped:
                self.skipped += 1
                self.model_error_turns += _starts(r.invalid_reason or "", "model_error")
            stuck = r.extra.get("stuck")
            events = stuck.get("events", []) if isinstance(stuck, dict) else []
            for e in events if isinstance(events, list) else []:
                self.nudges += e == "nudge"
                self.areas += e == "area"
                self.rethinks += e == "rethink"
                self.helps += e == "help"
                self.escalations += e == "escalation"
            reminder = r.extra.get("walk_reminder")
            self.walk_reminders += bool(isinstance(reminder, dict) and reminder.get("shown"))
            if r.stop_event:
                self.stop_events[r.stop_event] += 1
            if received and r.latency_s is not None:
                self.latency.append(float(r.latency_s))
            if r.prompt_tokens is not None:
                self.prompt_tokens.append(r.prompt_tokens)
            if r.completion_tokens is not None:
                self.completion_tokens.append(r.completion_tokens)
            self.cap_turns += bool(
                r.extra.get("settle_capped") or r.extra.get("cap_hit") or "cap" in (r.stop_event or "")
            )
            self.unknown_turns += r.facts.get("mode_detail") == "unknown"
            self._add_thinking(r.extra.get("model_calls"))
            reflection = r.extra.get("reflection")
            if isinstance(reflection, dict):
                self._add_thinking(reflection.get("model_calls"))
            ladder = r.extra.get("ladder")
            if isinstance(ladder, dict) and ladder.get("outcome"):
                self.ladders += 1
                self.ladder_outcomes[str(ladder["outcome"])] += 1
                self.ladder_calls += int(ladder.get("calls") or 0)
                self.ladder_unanswered += sum(1 for x in ladder.get("rungs") or () if isinstance(x, dict) and x.get("unanswered"))
            woken = r.extra.get("waiting_woken")
            if isinstance(woken, dict):
                self.waiting_woken += len(woken.get("goals") or ())
            menu = r.extra.get("goal_menu")
            if isinstance(menu, dict):
                self.menu_triggers += 1
                if menu.get("offered"):
                    self.menu_offered += 1
                    picked = menu.get("picked")
                    kind = ("error" if menu.get("error") else "invalid" if picked is None
                            else picked if picked in ("keep", "own") else "candidate")
                    self.menu_picks[kind] += 1
                    self.menu_applied += bool(menu.get("reflection_skipped"))
                else:
                    self.menu_not_offered[str(menu.get("why_not"))] += 1
            matchup = r.extra.get("matchups")
            if isinstance(matchup, dict):
                self._add_matchup(matchup, r.extra.get("transcript"))
            explore = r.extra.get("explore")
            if isinstance(explore, dict):
                self.explore_logged += 1
                self.explore_windows += bool(explore.get("opened"))
                self.explore_offered += bool(explore.get("offered"))
                sent = bool(explore.get("sent"))
                self.explore_sent += sent and bool(explore.get("offered"))
                self.explore_unavailable += sent and not explore.get("offered")
                self.explore_used += bool(explore.get("used"))
            test = r.extra.get("claim_test")
            if isinstance(test, dict):
                self.test_logged += 1
                self.test_made += bool(test.get("made"))
                self.test_offered += bool(test.get("offered"))
                sent = bool(test.get("sent"))
                self.test_sent += sent and bool(test.get("offered"))
                self.test_unavailable += sent and not test.get("offered")
                self.test_used += bool(test.get("used"))
                self.test_done += bool(test.get("done"))
            now = _parse_time(r.time)
            if previous is not None and now is not None:
                gap = (now - previous).total_seconds()
                if gap >= 0:
                    self.wall.append(gap)
            previous = now if now is not None else previous

    def merge(self, other: "_Metrics") -> None:
        self.turns += other.turns
        for attr in ("received", "invalid", "truncated", "model_errors", "skipped", "model_error_turns",
                     "nudges", "areas", "rethinks", "helps", "walk_reminders", "escalations", "cap_turns",
                     "unknown_turns", "thinking_logged", "thinking_calls", "thinking_cut", "thinking_tokens",
                     "thinking_estimated", "ladders", "ladder_calls", "ladder_unanswered", "waiting_woken",
                     "explore_logged", "explore_windows", "explore_offered", "explore_sent", "explore_used",
                     "explore_unavailable", "menu_triggers", "menu_offered", "menu_applied",
                     "test_logged", "test_made", "test_offered", "test_sent", "test_used", "test_done",
                     "test_unavailable"):
            setattr(self, attr, getattr(self, attr) + getattr(other, attr))
        self.ladder_outcomes.update(other.ladder_outcomes)
        self.menu_picks.update(other.menu_picks)
        self.menu_not_offered.update(other.menu_not_offered)
        self.matchups.update(other.matchups)
        self.matchup_executed.update(other.matchup_executed)
        self.invalid_by_reason.update(other.invalid_by_reason)
        self.thinking_by_reason.update(other.thinking_by_reason)
        self.stop_events.update(other.stop_events)
        for attr in ("latency", "wall", "prompt_tokens", "completion_tokens"):
            getattr(self, attr).extend(getattr(other, attr))

    def result(self) -> dict[str, Any]:
        events = self.nudges + self.areas + self.rethinks + self.helps
        lat, wall = _stats(self.latency), _stats(self.wall)
        out = {
            "turns": self.turns,
            "replies": {
                "received": self.received,
                "invalid": self.invalid,
                "invalid_rate": _ratio(self.invalid, self.received),
                "invalid_by_reason": dict(sorted(self.invalid_by_reason.items())),
                "truncated": self.truncated,
                "model_errors": self.model_errors,
            },
            "skipped": {
                "turns": self.skipped,
                "rate": _ratio(self.skipped, self.turns),
                "model_error_turns": self.model_error_turns,
            },
            "stuck": {
                "events": events,
                "per_100_turns": _round(100 * events / self.turns) if self.turns else None,
                "nudges": self.nudges,
                "area_notices": self.areas,
                "escalations": self.escalations,
                "rethinks": self.rethinks,
                "help_requests": self.helps,
                "walk_reminders": self.walk_reminders,
            },
            "latency_s": {
                "turns_measured": len(self.latency),
                "mean": lat and lat["mean"],
                "median": lat and lat["median"],
            },
            "wall_clock_s": {
                "intervals": len(self.wall),
                "mean": wall and wall["mean"],
                "median": wall and wall["median"],
            },
            "tokens_per_turn": {
                "server_reported": bool(self.prompt_tokens or self.completion_tokens),
                "prompt_mean": _round(statistics.fmean(self.prompt_tokens), 1) if self.prompt_tokens else None,
                "prompt_turns_reporting": len(self.prompt_tokens),
                "completion_mean": _round(statistics.fmean(self.completion_tokens), 1) if self.completion_tokens else None,
                "completion_turns_reporting": len(self.completion_tokens),
            },
            "stop_events": dict(sorted(self.stop_events.items())),
            "indicators": {"settle_cap_turns": self.cap_turns, "unknown_screen_turns": self.unknown_turns},
            "thinking": {
                "calls_logged": self.thinking_logged,
                "calls": self.thinking_calls,
                "by_reason": dict(sorted(self.thinking_by_reason.items())),
                "cut": self.thinking_cut,
                "tokens": self.thinking_tokens,
                "calls_estimated": self.thinking_estimated,
            },
            "ladder": {
                "runs": self.ladders,
                "by_outcome": dict(sorted(self.ladder_outcomes.items())),
                "calls": self.ladder_calls,
                "unanswered": self.ladder_unanswered,
                "waiting_woken": self.waiting_woken,
            },
        }
        if self.explore_logged:   # only for runs with the explore action, so other summaries stay as they were
            out["explore"] = {
                "turns_logged": self.explore_logged,
                "windows": self.explore_windows,
                "per_100_turns": _round(100 * self.explore_windows / self.explore_logged),
                "turns_offered": self.explore_offered,
                "sent_offered": self.explore_sent,
                "used": self.explore_used,
                "sent_unavailable": self.explore_unavailable,
            }
        if self.test_logged:   # only for runs with the claim's test (WP8.43), so other summaries stay as they were
            out["claim_test"] = {
                "turns_logged": self.test_logged,
                "offers": self.test_made,
                "turns_offered": self.test_offered,
                "sent_offered": self.test_sent,
                "used": self.test_used,
                "done": self.test_done,
                "sent_unavailable": self.test_unavailable,
            }
        if self.matchups:   # only for runs whose adapter logs matchups (WP8.52), so other summaries stay as they were
            out["matchups"] = {
                **{k: self.matchups.get(k, 0) for k in ("decision_readings", "lines", "rendered", "stratum_S",
                                                        "stratum_W")},
                "executed_by_message": {k: self.matchup_executed.get(k, 0)
                                        for k in ("super", "weak", "none", "no_message", "no_use")},
            }
        if self.menu_triggers:   # only for runs with the goal menu, so other summaries stay as they were
            out["goal_menu"] = {
                "triggers": self.menu_triggers,
                "offered": self.menu_offered,
                "picks": {k: self.menu_picks.get(k, 0) for k in ("keep", "candidate", "own", "invalid", "error")},
                "goal_changed": self.menu_applied,
                "not_offered": dict(sorted(self.menu_not_offered.items())),
            }
        return out


def _trial_row(
    n: int, data: TrialData, config: Config, pass_milestone: str | None, open_run: bool, warnings: list[str],
    run_resumed: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], _Metrics]:
    trial = data.trial
    records = data.records
    seed = config.run.base_seed + n
    resumed = (trial or {}).get("resumed_from") if isinstance((trial or {}).get("resumed_from"), dict) else run_resumed
    start_turn = int(resumed.get("turn") or 0) if isinstance(resumed, dict) else 0
    derived_idle = 0 if resumed else idle_frames_for(seed, config.run.max_idle_frames)
    reasons: list[str] = []
    if trial is None:
        end_reason = "unfinished"
        reasons.append("unfinished")
        passed: bool | None = None
        milestones: dict[str, int] = {}
        for rec in records:
            for name in rec.milestones_new:
                milestones.setdefault(name, rec.turn)
        turns_played = records[-1].turn - start_turn if records else 0
        helped = [e for e in data.interventions if e.get("kind") in ASSISTING_KINDS]
        assisted = bool(helped) or any(r.intervention for r in records)
        intervention_count = len(helped)
        started = ended = None
        error = data.trial_error
        row_seed, idle = seed, derived_idle
    else:
        end_reason = trial.get("end_reason", "error")
        passed = bool(trial.get("passed")) if not open_run else None
        milestones = dict(trial.get("milestones", {}))
        turns_played = int(trial.get("turns_played", len(records)))
        assisted = bool(trial.get("assisted"))
        intervention_count = int(trial.get("intervention_count", 0))
        started, ended = trial.get("started_at"), trial.get("ended_at")
        error = trial.get("error")
        row_seed, idle = trial.get("seed", seed), trial.get("idle_frames", derived_idle)
        if row_seed != seed:
            warnings.append(f"trial {n}: seed {row_seed} is not base_seed + {n} = {seed}")
        elif idle != derived_idle:
            warnings.append(f"trial {n}: idle offset {idle} differs from the one derived from its seed ({derived_idle})")
    if end_reason == "error":
        reasons.append("error")
    if end_reason == "stopped":
        reasons.append("stopped")
    if assisted:
        reasons.append("assisted")
    if end_reason == "unfinished":
        outcome = "unfinished"
    elif end_reason in ("error", "stopped"):
        outcome = end_reason
    elif open_run:
        outcome = "completed"
    else:
        outcome = "passed" if passed else "failed"
    counted = not reasons
    turns_to_pass = None
    if passed:
        turns_to_pass = milestones.get(pass_milestone) if pass_milestone else None
        if turns_to_pass is None:
            turns_to_pass = turns_played
        else:
            turns_to_pass -= start_turn  # a resumed trial's turns are numbered on from its checkpoint
    wall = None
    t0, t1 = _parse_time(started or ""), _parse_time(ended or "")
    if t0 and t1:
        wall = _round((t1 - t0).total_seconds(), 1)
    if data.torn_tail is not None or data.bad_lines:
        warnings.append(
            f"trial {n}: turns.jsonl is damaged ({len(data.bad_lines)} unreadable lines"
            f"{', a torn last line' if data.torn_tail is not None else ''}); the damaged turns are not counted"
        )
    metrics = _Metrics()
    metrics.add(records)
    row = {
        "trial": n,
        "seed": row_seed,
        "idle_frames": idle,
        "outcome": outcome,
        "end_reason": end_reason,
        "passed": passed,
        "counted": counted,
        "excluded_because": reasons,
        "assisted": assisted,
        "intervention_count": intervention_count,
        "error": error,
        "turns": turns_played,
        "turns_logged": len(records),
        "first_turn": start_turn + 1,
        "turns_to_pass": turns_to_pass,
        "milestones": milestones,
        "started_at": started,
        "ended_at": ended,
        "wall_clock_s": wall,
        "log_problems": {"bad_lines": len(data.bad_lines), "torn_tail": data.torn_tail is not None},
        "metrics": metrics.result(),
    }
    return row, metrics


def summarise(run_dir: Path | str) -> dict[str, Any]:
    """Build the run summary from the run folder alone and return it.

    Reads ``config.toml``, ``run.json`` (optional) and each ``trial_<n>/``
    (``trial.json`` and ``turns.jsonl``, via ``read_trial``). Nothing else is
    consulted, no clock is read, and the result has no timestamp of its own, so
    summarising the same folder twice gives the same bytes. A trial with no
    ``trial.json`` is reported as ``unfinished`` and excluded. Raises
    ``SummaryError`` when the folder has no readable ``config.toml``.

    Structure:

    ``schema_version``; ``run`` (``name``, ``complete``, ``incomplete_reasons``,
    ``warnings``); ``identity`` (``model``, ``help``, ``scenario``, ``trials``,
    ``prompt``, ``stuck``, ``provenance``, ``resumed_from``: None, or the
    ``resumed_from`` of ``run.json`` for a run resumed from a save); ``aggregate``;
    ``trials`` (one row per trial).

    A resumed trial's turns are numbered on from its checkpoint: ``turns`` and
    ``turns_to_pass`` count turns played in the trial, ``first_turn`` is the
    first turn's number, and milestone turns are the turn numbers as logged.

    Definitions used throughout:

    * *counted* trial: finished, not ``error``, not ``stopped``, not assisted,
      not unfinished. Pass rate, turns to pass, milestones and every rate in
      ``aggregate`` use counted trials only; ``aggregate.excluded_turns`` says
      how many logged turns that left out.
    * ``replies.received``: model calls that returned a reply (retries
      included). ``replies.invalid``: those replies that failed validation
      (a reply cut off at the token cap counts as invalid). ``invalid_rate`` is
      invalid / received. Calls that failed outright (connection refused,
      timeout, HTTP error) are ``replies.model_errors`` and are not in either.
    * ``skipped.rate``: turns where nothing was pressed because no usable reply
      came (two invalid replies, or a failed call) over turns played.
    * ``stuck.per_100_turns``: stuck events (nudges + area notices + rethinks +
      help requests, counted from each turn's ``extra.stuck.events``) per 100
      turns. ``stuck.area_notices`` counts the area notices on their own;
      ``stuck.escalations`` the escalations (notices ignored, WP4.9; not stuck events of their own, since
      the notice on the same turn already counts); ``stuck.rethinks`` the detector's level 2 signal, which
      the loop logs and acts on in no way (the escalation is the rethink it performs);
      ``stuck.walk_reminders`` the walk reminders shown (not stuck events; ``extra.walk_reminder``).
    * ``explore`` (only when some turn logged ``extra.explore``, the ``explore_action`` switch, WP7.33):
      ``windows`` opened by a notice (and ``per_100_turns`` of the turns logged), ``turns_offered``,
      ``sent_offered`` (explores sent on an offered turn), ``used`` (those that walked) and
      ``sent_unavailable`` (sent on a turn it was not offered).
    * ``claim_test`` (only when some turn logged ``extra.claim_test``, the ``claim_test`` switch, WP8.43):
      ``offers`` made, ``turns_offered``, ``sent_offered`` (tests sent with an offer open), ``used`` (those
      that walked), ``done`` (those that got as far as a test can) and ``sent_unavailable``.
    * ``latency_s``: the turn's total model time over its calls, for turns where
      the server answered; mean and median per turn.
    * ``wall_clock_s``: the gap between consecutive turns' start times within a
      trial (the last turn of a trial has no gap), so it includes game time,
      model time and any pause for an operator.
    * ``tokens_per_turn``: mean over turns where the server reported usage;
      ``server_reported`` is false (and the means null) when it never did.
    * ``indicators``: turns whose settle hit its cap (``extra.settle_capped``,
      ``extra.cap_hit`` or a stop event containing ``cap``) and turns that began
      on a screen the adapter calls ``unknown`` (``facts.mode_detail``); zero
      when the adapter does not log them.
    """
    run_dir = Path(run_dir)
    config = read_run_config(run_dir)
    warnings: list[str] = []
    info = _read_run_info(run_dir, warnings)
    sc = info.get("scenario") if isinstance(info.get("scenario"), dict) else {}
    pass_milestone = sc.get("pass_milestone")
    open_run = bool(sc) and pass_milestone is None
    run_resumed = info.get("resumed_from") if isinstance(info.get("resumed_from"), dict) else None

    rows: list[dict[str, Any]] = []
    all_metrics: list[_Metrics] = []
    for n, path in _trial_dirs(run_dir):
        row, metrics = _trial_row(n, read_trial(path), config, pass_milestone, open_run, warnings, run_resumed)
        rows.append(row)
        all_metrics.append(metrics)

    by_n = {r["trial"]: r for r in rows}
    initial = [r for n, r in by_n.items() if n <= config.run.trials]
    split = (not open_run) and is_split([bool(r["passed"]) for r in initial if r["counted"]])
    extra_planned = config.run.extra_trials_on_split if split else 0

    reasons: list[str] = []
    missing = [n for n in range(1, config.run.trials + extra_planned + 1) if n not in by_n]
    if missing:
        label = "trials" if len(missing) > 1 else "trial"
        what = "extra trials after the split result" if missing[0] > config.run.trials else ""
        reasons.append(f"{label} {', '.join(map(str, missing))} not run" + (f" ({what})" if what else ""))
    for r in rows:
        if r["end_reason"] == "unfinished":
            reasons.append(f"trial {r['trial']} did not finish (no trial.json)")
        elif r["end_reason"] == "stopped":
            reasons.append(f"trial {r['trial']} was stopped before it ended")

    counted_rows = [r for r in rows if r["counted"]]
    agg_metrics = _Metrics()
    for r, m in zip(rows, all_metrics):
        if r["counted"]:
            agg_metrics.merge(m)
    excluded_turns = sum(r["turns_logged"] for r in rows if not r["counted"])

    excluded = {
        "assisted": sum("assisted" in r["excluded_because"] for r in rows),
        "error": sum("error" in r["excluded_because"] for r in rows),
        "stopped": sum("stopped" in r["excluded_because"] for r in rows),
        "unfinished": sum("unfinished" in r["excluded_because"] for r in rows),
        "total": sum(not r["counted"] for r in rows),
    }
    passed = sum(bool(r["passed"]) for r in counted_rows)
    ttp = [r["turns_to_pass"] for r in counted_rows if r["passed"] and r["turns_to_pass"] is not None]
    reached: dict[str, list[int]] = {}
    for r in counted_rows:
        for name, turn in r["milestones"].items():
            reached.setdefault(name, []).append(turn)

    aggregate = {
        "metrics_scope": "counted trials only",
        "trials": {
            "planned": config.run.trials,
            "extra_planned": extra_planned,
            "started": len(rows),
            "finished": sum(r["end_reason"] != "unfinished" for r in rows),
            "counted": len(counted_rows),
            "excluded": excluded,
            "split": split,
        },
        "passes": {
            "applicable": not open_run,
            "passed": None if open_run else passed,
            "counted": len(counted_rows),
            "rate": None if open_run else _ratio(passed, len(counted_rows)),
        },
        "turns_to_pass": _stats(ttp) and {k: v for k, v in _stats(ttp).items() if k != "mean"},
        "milestones": [
            {
                "name": name,
                "trials_reached": len(turns),
                "of_counted": len(counted_rows),
                "median_turn": _round(statistics.median(turns)),
                "min_turn": min(turns),
                "max_turn": max(turns),
            }
            for name, turns in reached.items()
        ],
        "excluded_turns": excluded_turns,
        **agg_metrics.result(),
    }

    model = asdict(config.model)
    # model.provider (Dec 5, 2026): a list as JSON has it, and left out when empty, so summaries of runs without
    # it are as before
    if model.get("provider"):
        model["provider"] = list(model["provider"])
    else:
        model.pop("provider", None)
    # the codex_cli backend's fields (WP3.11, Dec 7, 2026): left out for the HTTP backend, so its summaries are as before
    if model.get("backend", "http") == "http":
        for key in ("backend", "codex_path", "reasoning_effort"):
            model.pop(key, None)
    identity = {
        "model": model,
        "help": {
            "preset": config.help.preset,
            "switches": config.help.switches(),
            "overridden": list(config.help.overridden),
        },
        "scenario": {
            "name": sc.get("name", config.run.scenario),
            "description": sc.get("description"),
            "pass_milestone": pass_milestone,
            "open_run": open_run,
            "budget_turns": sc.get("budget_turns"),
            "budget_overridden": sc.get("budget_overridden"),
            "start_state": sc.get("start_state"),
        },
        "trials": {
            "trials": config.run.trials,
            "extra_trials_on_split": config.run.extra_trials_on_split,
            "max_idle_frames": config.run.max_idle_frames,
            "base_seed": config.run.base_seed,
            "seeds": [r["seed"] for r in rows],
            "checkpoint_interval": config.run.checkpoint_interval,
        },
        "prompt": _plain(asdict(config.prompt)),   # tuples (prompt.tips) as JSON lists, as read back
        "stuck": asdict(config.stuck),
        "provenance": info.get("provenance", {}),
        "resumed_from": run_resumed,
    }
    return {
        "schema_version": SUMMARY_VERSION,
        "run": {
            "name": run_dir.name,
            "complete": not reasons,
            "incomplete_reasons": reasons,
            "warnings": warnings,
        },
        "identity": identity,
        "aggregate": aggregate,
        "trials": rows,
    }


def write_summary(run_dir: Path | str) -> dict[str, Any]:
    """``summarise`` the folder and write ``summary.json`` into it atomically."""
    summary = summarise(run_dir)
    _atomic_write_text(Path(run_dir) / SUMMARY_FILE, _json_text(summary))
    return summary


# --------------------------------------------------------------------------
# Text report and compare table
# --------------------------------------------------------------------------


def _n(x: Any, digits: int = 1, unit: str = "") -> str:
    if x is None:
        return "n/a"
    if isinstance(x, float):
        return f"{x:.{digits}f}{unit}"
    return f"{x}{unit}"


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.1f}%"


def format_report(s: Mapping[str, Any]) -> str:
    """A one-screen plain-text report of a summary dict (from ``summarise``)."""
    run, ident, agg = s["run"], s["identity"], s["aggregate"]
    m, h, sc, tr = ident["model"], ident["help"], ident["scenario"], ident["trials"]
    prov = ident.get("provenance") or {}
    t = agg["trials"]
    state = "complete" if run["complete"] else "INCOMPLETE: " + "; ".join(run["incomplete_reasons"])
    on = [k for k, v in h["switches"].items() if v]
    lines = [
        f"Run        {run['name']}  [{state}]",
        f"Model      {m['name']}  temp {m['temperature']}, thinking {m['thinking']}, max_tokens {m['max_tokens']}",
        f"Help       {h['preset']}" + (f", changed from preset: {', '.join(h['overridden'])}" if h["overridden"] else "")
        + f"  (on: {', '.join(on) or 'none'})",
        f"Scenario   {sc['name']}  " + ("open run, no pass milestone" if sc["open_run"] else f"pass = {sc['pass_milestone']}")
        + f"  budget {_n(sc['budget_turns'])} turns" + ("  (overridden)" if sc.get("budget_overridden") else ""),
        f"Seeds      base {tr['base_seed']}, trials 1..{t['planned']}" + (f" + {t['extra_planned']} extra" if t["extra_planned"] else "")
        + f", idle 0..{tr['max_idle_frames']} frames   ROM {str(prov.get('rom_sha1', 'n/a'))[:8]}  "
        f"emulator {prov.get('core_version', prov.get('emulator', 'n/a'))}  commit {str(prov.get('harness_git_commit') or 'n/a')[:8]}",
    ]
    resumed = ident.get("resumed_from")
    if isinstance(resumed, dict):
        lines.append(
            f"Resumed    from {describe_source(resumed)}, so the first turn is {int(resumed.get('turn') or 0) + 1}; "
            f"memory {resumed.get('memory', 'inherited')}"
            + (f"; source preset {resumed['preset']}" if resumed.get("preset") else "")
        )
    ex = t["excluded"]
    lines.append(
        f"Trials     {t['counted']} counted of {t['started']} run; excluded: assisted {ex['assisted']}, "
        f"error {ex['error']}, stopped {ex['stopped']}, unfinished {ex['unfinished']}"
        + ("   (split result: extra trials run)" if t["split"] else "")
    )
    p = agg["passes"]
    if p["applicable"]:
        ttp = agg["turns_to_pass"]
        lines.append(
            f"Passed     {p['passed']} / {p['counted']} ({_pct(p['rate'])})   turns to pass: "
            + (f"median {_n(ttp['median'])}, min {_n(ttp['min'])}, max {_n(ttp['max'])}" if ttp else "n/a")
        )
    else:
        lines.append(f"Passed     n/a (open run: no pass milestone); {p['counted']} trials played to budget")
    r, sk, st = agg["replies"], agg["skipped"], agg["stuck"]
    lines += [
        f"Replies    invalid {r['invalid']} / {r['received']} received ({_pct(r['invalid_rate'])}), truncated {r['truncated']}, "
        f"failed calls {r['model_errors']};  skipped turns {sk['turns']} / {agg['turns']} ({_pct(sk['rate'])})",
        f"Stuck      {_n(st['per_100_turns'], 2)} events / 100 turns  (nudges {st['nudges']}, area notices {st.get('area_notices', 0)}, escalations {st.get('escalations', 0)}, "
        f"level 2 signals {st['rethinks']}, "
        f"help requests {st['help_requests']})",
        f"Time       model {_n(agg['latency_s']['mean'], 2, ' s')} mean / {_n(agg['latency_s']['median'], 2, ' s')} median per turn; "
        f"wall clock {_n(agg['wall_clock_s']['mean'], 2, ' s')} mean / {_n(agg['wall_clock_s']['median'], 2, ' s')} median",
    ]
    tok = agg["tokens_per_turn"]
    lines.append(
        "Tokens     the server reported none" if not tok["server_reported"] else
        f"Tokens     prompt {_n(tok['prompt_mean'], 0)}, completion {_n(tok['completion_mean'], 0)} per turn "
        f"(reported on {tok['prompt_turns_reporting']} / {agg['turns']} turns)"
    )
    stops = ", ".join(f"{k} {v}" for k, v in agg["stop_events"].items()) or "none"
    ind = agg["indicators"]
    lines.append(f"Stops      {stops};  settle cap hit {ind['settle_cap_turns']}, unknown screen {ind['unknown_screen_turns']} turns")
    if agg["milestones"]:
        lines.append(
            "Milestones " + ", ".join(f"{x['name']} {x['trials_reached']}/{x['of_counted']} (median turn {_n(x['median_turn'])})"
                                      for x in agg["milestones"])
        )
    lines += ["", " #  seed   idle  outcome     turns  counted  milestones"]
    for row in s["trials"]:
        ms = ", ".join(f"{k}@{v}" for k, v in row["milestones"].items()) or "-"
        why = "yes" if row["counted"] else "no: " + "+".join(row["excluded_because"])
        lines.append(f"{row['trial']:>2}  {row['seed']:<6} {row['idle_frames']:<5} {row['outcome']:<11} {row['turns']:<6} {why:<8} {ms}")
        if row["error"]:
            lines.append(f"      error: {' '.join(str(row['error']).split())[:100]}")
    for w in run["warnings"]:
        lines.append(f"warning: {w}")
    return "\n".join(lines)


def format_compare(summaries: Sequence[Mapping[str, Any]]) -> str:
    """A table with one row per run: model, preset, scenario, passes over counted
    trials, median turns to pass, invalid-reply rate, stuck events per 100 turns,
    seconds per turn. ``*`` after the pass count marks an incomplete run."""
    head = ["model", "preset", "scenario", "passed", "median turns", "invalid", "stuck/100", "s/turn", "run"]
    body = []
    for s in summaries:
        agg, ident = s["aggregate"], s["identity"]
        p = agg["passes"]
        if p["applicable"]:
            passed = f"{p['passed']}/{p['counted']}"
        else:
            passed = f"open ({p['counted']})"
        if not s["run"]["complete"]:
            passed += "*"
        if agg["trials"]["excluded"]["total"]:
            passed += f" (+{agg['trials']['excluded']['total']} excl.)"
        ttp = agg["turns_to_pass"]
        resumed = ident.get("resumed_from")
        body.append([
            ident["model"]["name"],
            ident["help"]["preset"] + ("+" if ident["help"]["overridden"] else ""),
            ident["scenario"]["name"] + (f" (resumed t{resumed.get('turn')})" if isinstance(resumed, dict) else ""),
            passed,
            _n(ttp["median"] if ttp else None),
            _pct(agg["replies"]["invalid_rate"]),
            _n(agg["stuck"]["per_100_turns"], 2),
            _n(agg["latency_s"]["mean"], 2),
            s["run"]["name"],
        ])
    widths = [max(len(head[i]), *(len(r[i]) for r in body)) if body else len(head[i]) for i in range(len(head))]
    fmt = lambda row: "  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip()  # noqa: E731
    out = [fmt(head), fmt(["-" * w for w in widths]), *map(fmt, body)]
    notes = []
    if any(not s["run"]["complete"] for s in summaries):
        notes.append("* run is incomplete (see its summary)")
    if any(s["identity"]["help"]["overridden"] for s in summaries):
        notes.append("+ preset with switches changed")
    if notes:
        out.append("  ".join(notes))
    return "\n".join(out)


# --------------------------------------------------------------------------
# Replay
# --------------------------------------------------------------------------


@dataclass
class Divergence:
    """The first turn where the replay differs from the log."""

    turn: int | None
    """The turn number, or None for something about the trial as a whole."""
    field: str
    expected: Any
    actual: Any
    also: list[str] = field(default_factory=list)
    """Further fields that differ on the same turn, as ``name: expected -> actual``."""

    def describe(self) -> str:
        where = "the trial" if self.turn is None else f"turn {self.turn}"
        text = f"{where}: {self.field}: log has {self.expected!r}, replay got {self.actual!r}"
        if self.also:
            text += " (also differing: " + "; ".join(self.also) + ")"
        return text


@dataclass
class ReplayResult:
    reproduced: bool
    turns_replayed: int
    turns_logged: int
    frames_checked: int
    idle_frames: int
    divergence: Divergence | None = None
    notes: list[str] = field(default_factory=list)

    def describe(self) -> str:
        if self.reproduced:
            return (
                f"Trial reproduces: {self.turns_replayed} turns replayed from idle offset {self.idle_frames}; "
                f"executed presses, stop events, feedback, facts and {self.frames_checked} frames all match the log."
            )
        assert self.divergence is not None
        return (
            f"Trial DIVERGES after {self.turns_replayed} of {self.turns_logged} logged turns.\n"
            f"First divergence: {self.divergence.describe()}"
        )


def replay_inputs(trial_dir: Path | str) -> tuple[Config, str, int]:
    """``(run config, scenario name, idle frames)`` for the trial folder. The idle
    offset is the one in ``trial.json``, or, if the trial never finished, the one
    its seed implies."""
    trial_dir = Path(trial_dir)
    run_dir = trial_dir.parent
    config = read_run_config(run_dir)
    warnings: list[str] = []
    info = _read_run_info(run_dir, warnings)
    sc = info.get("scenario") if isinstance(info.get("scenario"), dict) else {}
    data = read_trial(trial_dir)
    if data.trial is not None and isinstance(data.trial.get("idle_frames"), int):
        idle = data.trial["idle_frames"]
    else:
        digits = trial_dir.name[6:] if trial_dir.name.startswith("trial_") else ""
        if not digits.isdigit():
            raise SummaryError(f"{trial_dir}: not a trial folder (expected trial_<n>) and it has no trial.json")
        idle = idle_frames_for(config.run.base_seed + int(digits), config.run.max_idle_frames)
    return config, sc.get("name", config.run.scenario), idle


def _png_digest(image: Image.Image) -> str:
    return hashlib.sha1(image.convert("RGB").tobytes()).hexdigest()


def _norm(value: Any) -> Any:
    """JSON round trip, so tuples compare equal to the lists read from the log."""
    return json.loads(json.dumps(value, ensure_ascii=False))


def _replay_operator(turn: int, ops: list[Any], adapter: Adapter, trial_dir: Path) -> Divergence | None:
    """Repeat what the operator did to the game before ``turn`` (``extra["operator"]``): checkpoint
    loads, and adapter commands, whose outcome must be what was logged. Hints, goals, saves and
    refused entries changed nothing in the game and are skipped."""
    for op in ops:
        if not isinstance(op, dict) or ("refused" in op and op.get("kind") != "command"):
            continue
        kind = op.get("kind")
        if kind == "checkpoint_load":
            name = str(op.get("file") or "")
            try:
                adapter.load_checkpoint(trial_dir / "checkpoints" / Path(name).name)
            except Exception as exc:
                return Divergence(turn, "checkpoint_load", name, f"{type(exc).__name__}: {exc}")
        elif kind == "command":
            line = str(op.get("text") or "")
            run_command = getattr(adapter, "operator_command", None)
            if not callable(run_command):
                return Divergence(turn, "operator command", line, "this adapter has no operator_command, so the trial cannot be replayed")
            want = ("result", op["result"]) if "result" in op else ("refused", op["refused"]) if "refused" in op else ("failed", op.get("failed"))
            try:
                got: tuple[str, Any] = ("result", [ln for ln in str(run_command(line)).splitlines() if ln.strip()] or ["done"])
            except ValueError as exc:
                got = ("refused", str(exc))
            except Exception as exc:
                got = ("failed", f"{type(exc).__name__}: {exc}")
            if got != want:
                return Divergence(turn, f"operator command {line!r}", f"{want[0]}: {want[1]!r}", f"{got[0]}: {got[1]!r}")
    return None


def replay_trial(
    trial_dir: Path | str,
    adapter: Adapter,
    scenario: Scenario,
    *,
    idle_frames: int,
    auto_advance_text: bool | None = None,
    resume: ResumeFrom | None = None,
) -> ReplayResult:
    """Re-execute a recorded trial through ``adapter`` and compare it with its log.

    No model is involved. The adapter is started on ``scenario`` with
    ``idle_frames`` (see ``replay_inputs``), then for each logged turn, as the
    turn loop does: apply a logged checkpoint load, observe, and, unless the
    turn was skipped, feed the adapter the logged ``actions``. Compared for each
    turn, in this order, with the first mismatch reported:

    * before acting: the mode, the facts, the frame count, and the picture
      against ``frames/<turn>.png`` (a digest of the pixels);
    * after acting: presses executed, presses requested, stop event, feedback
      line, frames used, text seen while acting, new milestones.

    At the end the milestones are compared with ``trial.json`` if it exists.
    Operator hints and goals change only the prompt and need no action; a logged
    checkpoint load is repeated from the trial's ``checkpoints/`` folder, and an
    adapter command (``extra["operator"]``, operator console) is run again at the
    same point, before the turn's observation, and its result must match the log
    (an adapter without ``operator_command`` cannot replay such a trial: that is
    reported as a divergence). A turn the operator played (intervention ``manual``)
    is replayed press by press from ``extra["manual"]``, one ``act`` per press with
    no auto-advance, each press's executed buttons, stop event, feedback, frames
    and text compared.

    ``act`` is called with the ``auto_advance_text`` value the trial ran with:
    ``help.auto_advance_text`` of the run's saved ``config.toml`` (off for a
    run saved before the switch existed), unless ``auto_advance_text`` is given.
    The flag changes what the adapter does, so a replay with a different value
    would diverge. ``help.walk_around`` (with the ``[walk]`` numbers) is passed the same way,
    only when it was on, and so is ``help.explore_action``: each turn's ``explore`` is whether the
    action was offered on it, as ``extra["explore"]["offered"]`` logged it.

    ``resume`` (see ``resume_inputs``) replays a resumed trial: the adapter starts from
    the trial's copy of its checkpoint instead of the scenario (``scenario`` and
    ``idle_frames`` are then not used), the frame count starts at the checkpoint's and
    the first turn is the one after it.
    """
    trial_dir = Path(trial_dir)
    data = read_trial(trial_dir)
    records = data.records
    notes: list[str] = []
    if data.torn_tail is not None or data.bad_lines:
        notes.append("turns.jsonl is damaged; only its readable turns were replayed")

    def result(div: Divergence | None, replayed: int, frames: int) -> ReplayResult:
        return ReplayResult(div is None, replayed, len(records), frames, idle_frames, div, notes)

    walk_around = None
    try:
        run_config = read_run_config(trial_dir.parent)
        walk_around = walk_around_for(run_config)       # help that acts: replayed as it ran
    except SummaryError as exc:
        run_config = None
        if auto_advance_text is None:
            notes.append(f"{exc}; replayed with auto_advance_text off")
    if auto_advance_text is None:
        auto_advance_text = run_config.help.auto_advance_text if run_config is not None else False
    walk_kw = {"walk_around": walk_around} if walk_around is not None else {}
    explore_on = run_config is not None and run_config.help.explore_action
    test_on = run_config is not None and bool(getattr(run_config.help, "claim_test", False))

    before: set[str] = set()
    if resume is None:
        adapter.start(scenario, idle_frames)
        frame_count = idle_frames
        first = 1
    else:
        before = set(start_from_checkpoint(adapter, resume.checkpoint, keep_memory=resume.keep_memory))
        frame_count = resume.frames
        first = resume.turn + 1
    watch_scenario(adapter, scenario)
    known = [m for m in adapter.milestones() if m not in before]
    reached: dict[str, int] = {name: first - 1 for name in known}
    frames_checked = 0
    frames_missing = 0

    for index, rec in enumerate(records):
        if rec.turn != first + index:
            return result(Divergence(rec.turn, "log", f"turn {first + index}", f"turn {rec.turn}", []), index, frames_checked)
        ops = rec.extra.get("operator")
        if isinstance(ops, list):  # the operator's commands before this turn, in the order applied
            div = _replay_operator(rec.turn, ops, adapter, trial_dir)
            if div is not None:
                return result(div, index, frames_checked)
        elif rec.intervention is not None and rec.intervention.kind == "checkpoint_load":
            try:
                adapter.load_checkpoint(trial_dir / "checkpoints" / Path(rec.intervention.detail).name)
            except Exception as exc:
                return result(
                    Divergence(rec.turn, "checkpoint_load", rec.intervention.detail, f"{type(exc).__name__}: {exc}"),
                    index, frames_checked,
                )
        diffs: list[tuple[str, Any, Any]] = []
        obs = adapter.observe()
        if obs.mode != rec.mode:
            diffs.append(("mode", rec.mode, obs.mode))
        if _norm(obs.facts) != rec.facts:
            diffs.append(("facts", rec.facts, _norm(obs.facts)))
        if frame_count != rec.frame:
            diffs.append(("frame_count", rec.frame, frame_count))
        frame_file = trial_dir / "frames" / f"{rec.turn:06d}.png"
        if frame_file.exists():
            try:
                with Image.open(frame_file) as img:
                    logged = _png_digest(img)
            except Exception as exc:
                logged = f"unreadable ({type(exc).__name__})"
                notes.append(f"frame {frame_file.name} could not be read")
            frames_checked += 1
            now = _png_digest(obs.screenshot)
            if now != logged:
                diffs.append(("frame", f"sha1 {logged[:12]}", f"sha1 {now[:12]}"))
        else:
            frames_missing += 1

        manual = rec.extra.get("manual") if rec.intervention is not None and rec.intervention.kind == "manual" else None
        if isinstance(manual, list):  # the operator's presses: one act per press, no auto-advance
            for k, logged in enumerate(manual):
                act = adapter.act([Press(Button(logged["button"]))], auto_advance_text=False)
                frame_count += act.frames
                where = f"manual press {k + 1} ({logged['button']}): "
                for name, want, got in (
                    ("executed", logged.get("executed"), [b.value for b in act.executed]),
                    ("stop_event", logged.get("stop_event"), act.stop_event),
                    ("feedback", logged.get("feedback"), act.feedback),
                    ("frames_used", logged.get("frames"), act.frames),
                    ("seen_text", logged.get("seen_text"), list(act.seen_text)),
                ):
                    if want != got:
                        diffs.append((where + name, want, got))
        elif not rec.skipped:
            act_kw = dict(walk_kw)
            if explore_on:   # help that acts: offered or not, as the turn ran
                logged_explore = rec.extra.get("explore")
                act_kw["explore"] = bool(isinstance(logged_explore, dict) and logged_explore.get("offered"))
            if test_on:   # help that acts: the open offer's target as the turn ran, or False (WP8.43)
                logged_test = rec.extra.get("claim_test")
                offered = isinstance(logged_test, dict) and logged_test.get("offered") \
                    and isinstance(logged_test.get("target"), dict)
                act_kw["claim_test"] = logged_test["target"] if offered else False
            act = adapter.act(list(rec.actions), auto_advance_text=auto_advance_text, **act_kw)
            frame_count += act.frames
            got = [action_json(b) for b in act.executed]
            want = [action_json(b) for b in rec.executed]
            if got != want:
                diffs.append(("executed", want, got))
            cut = rec.extra.get("presses_cut")  # a reply over the limit: the record keeps what was asked
            want_requested = cut["used"] if isinstance(cut, dict) and isinstance(cut.get("used"), int) else rec.presses_requested
            if act.requested != want_requested:
                diffs.append(("presses_requested", want_requested, act.requested))
            if act.stop_event != rec.stop_event:
                diffs.append(("stop_event", rec.stop_event, act.stop_event))
            if act.feedback != rec.feedback:
                diffs.append(("feedback", rec.feedback, act.feedback))
            if "act_frames" in rec.extra and act.frames != rec.extra["act_frames"]:
                diffs.append(("frames_used", rec.extra["act_frames"], act.frames))
            if "seen_text" in rec.extra and list(act.seen_text) != rec.extra["seen_text"]:
                diffs.append(("seen_text", rec.extra["seen_text"], list(act.seen_text)))
        new = [m for m in adapter.milestones() if m not in reached and m not in before]
        for m in new:
            reached[m] = rec.turn
        if new != list(rec.milestones_new):
            diffs.append(("milestones_new", list(rec.milestones_new), new))
        if diffs:
            first, rest = diffs[0], diffs[1:]
            return result(
                Divergence(rec.turn, first[0], first[1], first[2], [f"{n}: {e!r} -> {a!r}" for n, e, a in rest]),
                index + 1, frames_checked,
            )

    if frames_missing:
        notes.append(f"{frames_missing} frame files are missing; those pictures were not checked")
    if data.trial is not None and not data.torn_tail and not data.bad_lines:
        want_ms = {k: v for k, v in data.trial.get("milestones", {}).items()}
        if want_ms != reached:
            return result(Divergence(None, "milestones", want_ms, reached), len(records), frames_checked)
    elif data.trial is None:
        notes.append("trial.json is missing (the trial did not finish); milestones were not checked at the end")
    return result(None, len(records), frames_checked)
