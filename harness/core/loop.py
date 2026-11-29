"""The turn loop: one trial of one scenario, from start state to pass, budget or stop.

Each turn follows the spec's seven steps:

1. observe (facts and screenshot);
2. the feedback line for the last action is already in hand from ``act``;
3. check milestones and the stuck detector;
4. build the prompt and call the model;
5. validate the reply, retrying once on an invalid one, then skip the turn;
6. execute the presses through the adapter, which settles and stops early;
7. log the turn.

The loop knows nothing about the game. It checks no help switch to decide what
the model is shown: the prompt builder does that, and everything is logged
whatever the switches say. The one switch that reaches past the prompt is
``auto_advance_text``, which the loop hands to ``Adapter.act`` (see ``_turn``).
Text that went by during the last act (``ActResult.seen_text``) is carried to
the next prompt the same way the feedback line is.
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol, Sequence

from harness.core.config import Config
from harness.core.interfaces import Adapter, Press, Scenario
from harness.core.memory import History, HistoryEntry, Notes
from harness.core.model_client import ModelError, ModelResponse
from harness.core.prompt import build_prompt
from harness.core.reply import REPLY_SCHEMA, InvalidReply, ParsedReply, parse_reply, retry_message
from harness.core.runlog import Attempt, Intervention, TrialLog, TurnRecord, now_iso
from harness.core.stuck import StuckDetector

# A trial ends with an error after this many turns in a row where the model
# server could not be reached or answered with an error.
MAX_CONSECUTIVE_MODEL_ERRORS = 5

HINT_FILE = "hint.txt"
LOAD_CHECKPOINT_FILE = "load_checkpoint.txt"
NEEDS_HELP_FILE = "NEEDS_HELP"


class Model(Protocol):
    """What the loop needs from a model client."""

    def complete(self, messages: Sequence[Any], *, seed: int, schema: Any = None) -> ModelResponse: ...


@dataclass(frozen=True)
class Command:
    """One operator intervention: a typed hint or a checkpoint to load."""

    kind: str  # "hint" or "checkpoint_load"
    detail: str


class Operator:
    """Operator interventions through two files in the trial's ``operator/`` folder.

    - ``hint.txt``: its text is added to the next prompt, labelled as coming
      from a human, and the file is removed.
    - ``load_checkpoint.txt``: holds the file name of a checkpoint in the
      trial's ``checkpoints/`` folder; the loop loads it and removes the file.
    """

    def __init__(self, trial: TrialLog):
        self.dir = trial.turns_path.parent / "operator"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._checkpoints = trial.checkpoints_dir

    def poll(self) -> list[Command]:
        commands: list[Command] = []
        load = self._take(LOAD_CHECKPOINT_FILE)
        if load:
            commands.append(Command("checkpoint_load", str(self._checkpoints / Path(load).name)))
        hint = self._take(HINT_FILE)
        if hint:
            commands.append(Command("hint", hint))
        return commands

    def _take(self, name: str) -> str | None:
        path = self.dir / name
        try:
            text = path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return None
        path.unlink(missing_ok=True)
        return text or None

    def ask_for_help(self, turn: int, reason: str) -> None:
        (self.dir / NEEDS_HELP_FILE).write_text(f"turn {turn}: {reason}\n", encoding="utf-8")
        print(f"[harness] trial needs help at turn {turn}: {reason} (write {self.dir / HINT_FILE})", file=sys.stderr)

    def clear_help(self) -> None:
        (self.dir / NEEDS_HELP_FILE).unlink(missing_ok=True)


@dataclass
class TrialResult:
    passed: bool
    end_reason: str  # passed | budget | error | stopped
    turns: int
    milestones: dict[str, int] = field(default_factory=dict)
    error: str | None = None
    skipped_turns: int = 0
    invalid_replies: int = 0
    model_calls: int = 0
    stuck: dict[str, Any] = field(default_factory=dict)


def call_seed(trial_seed: int, turn: int, attempt: int) -> int:
    """The sampling seed for one model call: fixed by trial, turn and attempt, so a
    trial replays exactly, yet no two calls in a trial share a seed."""
    return (trial_seed * 1_000_003 + turn * 7 + attempt) % (2**31)


def describe_presses(presses: Sequence[Press]) -> str:
    return ", ".join(p.button.value if p.count == 1 else f"{p.button.value} x{p.count}" for p in presses)


Observer = Callable[[str, dict[str, Any]], None]
"""A live watcher of a trial, called as ``observer(name, data)``. Events, in order:

- ``trial_start``: scenario, budget_turns, seed, idle_frames, milestones
- ``turn_start``: turn, mode, location, facts_text, dialog_text, map_text, stuck_level, nudge, hint
- ``model_call``: turn, attempt (0 or 1), just before the model is asked
- ``reply``: turn, attempt, raw, thinking, latency_s, invalid_reason, and for a valid
  reply reasoning, actions (as text) and note. Sent before any button is pressed.
- ``model_error``: turn, attempt, kind, message
- ``turn_end``: turn, skipped, feedback, stop_event, executed, seen_text,
  milestones_new, milestones, frames
- ``trial_end``: end_reason, turns, error

An observer must not touch the adapter or the emulator. The data is what the
harness knows, not what the model is shown, so it ignores the help switches."""


def run_trial(
    config: Config,
    adapter: Adapter,
    model: Model,
    trial: TrialLog,
    scenario: Scenario,
    *,
    seed: int,
    idle_frames: int,
    operator: Operator | None = None,
    should_stop: Callable[[], bool] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    observer: Observer | None = None,
) -> TrialResult:
    """Play one trial and finalise its log. Never raises for model or game trouble;
    an unexpected exception is recorded as end reason ``error`` and re-raised.

    ``observer(name, data)`` is told what the loop is doing as it happens (see
    ``Observer``). It only watches: nothing it does or raises changes the trial."""
    loop = _Trial(config, adapter, model, trial, scenario, seed, idle_frames, operator or Operator(trial), should_stop, sleep, observer)
    try:
        loop.run()
    except KeyboardInterrupt:
        loop.result.end_reason = "stopped"
    except Exception as exc:
        loop.result.end_reason = "error"
        loop.result.error = f"{type(exc).__name__}: {exc}"
        loop.finish()
        raise
    loop.finish()
    return loop.result


class _Trial:
    def __init__(self, config, adapter, model, trial, scenario, seed, idle_frames, operator, should_stop, sleep, observer=None):
        self.config: Config = config
        self.adapter: Adapter = adapter
        self.model: Model = model
        self.trial: TrialLog = trial
        self.scenario: Scenario = scenario
        self.seed: int = seed
        self.idle_frames: int = idle_frames
        self.operator: Operator = operator
        self.should_stop = should_stop or (lambda: False)
        self.sleep = sleep
        self.observer = observer

        self.history = History(config.prompt.history_length)
        self.notes = Notes.from_config(config, trial.notes_path)
        self.detector = StuckDetector(config.stuck)
        self.result = TrialResult(passed=False, end_reason="budget", turns=0)
        self.frames = 0
        self.feedback: str | None = None
        self.seen_text: tuple[str, ...] = ()
        self.last_actions: str | None = None
        self.last_skipped = False
        self.model_errors_in_a_row = 0
        self.finished = False

    def notify(self, name: str, **data: Any) -> None:
        """Tell the observer, if there is one. A watcher can never break a trial."""
        if self.observer is None:
            return
        try:
            self.observer(name, data)
        except Exception:
            pass

    # ------------------------------------------------------------------ run

    def run(self) -> None:
        self.adapter.start(self.scenario, self.idle_frames)
        self.frames = self.idle_frames
        self._note_milestones(0)
        self.notify(
            "trial_start",
            scenario=self.scenario.name,
            budget_turns=self.scenario.budget_turns,
            seed=self.seed,
            idle_frames=self.idle_frames,
            milestones=list(self.result.milestones),
        )
        for turn in range(1, self.scenario.budget_turns + 1):
            if self.should_stop():
                self.result.end_reason = "stopped"
                return
            self._turn(turn)
            self.result.turns = turn
            if self.result.end_reason in ("passed", "error"):
                return
            if turn % self.config.run.checkpoint_interval == 0:
                self._checkpoint(self.trial.checkpoint_path(turn=turn), turn)
        self.result.end_reason = "budget"

    def finish(self) -> None:
        if self.finished:
            return
        self.finished = True
        self.result.passed = self.result.end_reason == "passed"
        self.result.stuck = self.detector.summary()
        self.trial.finalize(self.result.end_reason, error=self.result.error, turns_played=self.result.turns)
        self.notify("trial_end", end_reason=self.result.end_reason, turns=self.result.turns, error=self.result.error)

    # ----------------------------------------------------------------- turn

    def _turn(self, turn: int) -> None:
        intervention, hint = self._interventions(turn)

        observation = self.adapter.observe()
        status = self.detector.observe(
            turn,
            self.adapter.fingerprint(),
            observation.progress,
            skipped=self.last_skipped,
            actions=None if self.last_actions is None else [self.last_actions],
        )
        if "help" in status.events:
            hint, intervention = self._ask_for_help(turn, status.turns_since_progress, hint, intervention)

        prompt = build_prompt(
            self.config,
            self.adapter.prompt_text(),
            observation,
            self.feedback,
            self.history,
            self.notes,
            nudge=status.nudge,
            hint=hint,
            seen_text=self.seen_text,
        )

        record = TurnRecord(
            turn=turn,
            time=now_iso(),
            frame=self.frames,
            mode=observation.mode,
            prompt=prompt.text,
            reply_raw="",
            facts=observation.facts,
            stuck_level=status.level,
            nudge=status.nudge,
            intervention=intervention,
        )
        record.extra["stuck"] = status.to_dict()
        record.extra["dialog_text"] = observation.dialog_text
        record.extra["location"] = observation.location
        self.notify(
            "turn_start",
            turn=turn,
            mode=observation.mode,
            location=observation.location,
            facts_text=observation.facts_text,
            dialog_text=observation.dialog_text,
            map_text=observation.map_text,
            stuck_level=status.level,
            nudge=status.nudge,
            hint=hint,
        )

        parsed = self._ask_model(turn, prompt.messages, record)

        if parsed is None:
            record.skipped = True
            self.result.skipped_turns += 1
            self.last_skipped = True
            self.last_actions = None
            reason = record.invalid_reason or "no reply"
            self.feedback = f"Your last reply could not be used ({reason}), so nothing was pressed."
            self.seen_text = ()  # nothing was pressed, so nothing new went by
            record.feedback = self.feedback
        else:
            # The one help switch that reaches the adapter. Every other switch only
            # decides what the prompt shows; this one is help that acts (the adapter
            # pages through text on the model's behalf, as the planned pathfinder
            # would walk for it), so the adapter has to be told.
            result = self.adapter.act(parsed.presses, auto_advance_text=self.config.help.auto_advance_text)
            self.frames += result.frames
            self.feedback = result.feedback
            self.seen_text = tuple(result.seen_text)
            self.last_skipped = False
            self.last_actions = describe_presses(parsed.presses)
            self.history.add(HistoryEntry.from_act(turn, parsed.presses, result))
            record.actions = tuple(parsed.presses)
            record.presses_requested = result.requested
            record.executed = tuple(result.executed)
            record.stop_event = result.stop_event
            record.feedback = result.feedback
            record.extra["seen_text"] = list(result.seen_text)
            record.extra["act_frames"] = result.frames
            record.extra["settle_capped"] = result.settle_capped
            record.extra["act_details"] = result.details
            if parsed.note:
                stored = self.notes.add(parsed.note, turn, observation.location)
                record.note = None if stored is None else stored.text

        record.milestones_new = self._note_milestones(turn)
        self.trial.log_turn(record, observation.screenshot)
        self.notify(
            "turn_end",
            turn=turn,
            skipped=record.skipped,
            feedback=record.feedback,
            stop_event=record.stop_event,
            executed=[b.value for b in record.executed],
            seen_text=list(record.extra.get("seen_text", [])),
            milestones_new=list(record.milestones_new),
            milestones=list(self.result.milestones),
            frames=self.frames,
        )

        for name in record.milestones_new:
            self._checkpoint(self.trial.checkpoint_path(milestone=name), turn)
        if self.scenario.pass_milestone and self.scenario.pass_milestone in self.result.milestones:
            self.result.end_reason = "passed"
        elif self.model_errors_in_a_row >= MAX_CONSECUTIVE_MODEL_ERRORS:
            self.result.end_reason = "error"
            self.result.error = f"the model server failed on {self.model_errors_in_a_row} turns in a row"

    # ---------------------------------------------------------------- model

    def _ask_model(self, turn: int, messages: list[dict[str, Any]], record: TurnRecord) -> ParsedReply | None:
        """Call the model, retrying once on an invalid reply. Fills the record's
        reply fields and returns the parsed reply, or None when the turn is skipped."""
        schema = REPLY_SCHEMA if self.config.model.json_schema else None
        calls: list[dict[str, Any]] = []
        latency = 0.0
        prompt_tokens: int | None = None
        completion_tokens: int | None = None
        parsed: ParsedReply | None = None

        for attempt in range(2):
            self.notify("model_call", turn=turn, attempt=attempt)
            try:
                response = self.model.complete(messages, seed=call_seed(self.seed, turn, attempt), schema=schema)
            except ModelError as exc:
                self.notify("model_error", turn=turn, attempt=attempt, kind=exc.kind, message=exc.message)
                self.model_errors_in_a_row += 1
                calls.append({"error": exc.as_record()})
                record.invalid_reason = f"model_error:{exc.kind}"
                break
            self.model_errors_in_a_row = 0
            self.result.model_calls += 1
            latency += response.latency_s
            prompt_tokens = _add(prompt_tokens, response.prompt_tokens)
            completion_tokens = _add(completion_tokens, response.completion_tokens)
            calls.append(
                {
                    "finish_reason": response.finish_reason,
                    "thinking_source": response.thinking_source,
                    "cached_tokens": response.cached_tokens,
                    "server_timings": response.server_timings,
                    "connection_attempts": response.attempts,
                    "request_options": response.request_options,
                    "model": response.model,
                }
            )
            record.reply_raw = response.text
            record.thinking = response.thinking or None
            record.truncated = response.truncated
            seen = dict(turn=turn, attempt=attempt, raw=response.text, thinking=response.thinking or None, latency_s=response.latency_s)
            try:
                parsed = parse_reply(response.text, truncated=response.truncated)
                record.invalid_reason = None
                self.notify(
                    "reply",
                    **seen,
                    invalid_reason=None,
                    reasoning=parsed.reasoning,
                    actions=describe_presses(parsed.presses),
                    note=parsed.note,
                )
                break
            except InvalidReply as invalid:
                self.notify("reply", **seen, invalid_reason=invalid.reason)
                self.result.invalid_replies += 1
                record.invalid_reason = invalid.reason
                if attempt == 0:
                    record.attempts.append(
                        Attempt(
                            raw=response.text,
                            invalid_reason=invalid.reason,
                            thinking=response.thinking or None,
                            truncated=response.truncated,
                            latency_s=response.latency_s,
                            prompt_tokens=response.prompt_tokens,
                            completion_tokens=response.completion_tokens,
                        )
                    )
                    messages = [
                        *messages,
                        {"role": "assistant", "content": response.text or "(empty reply)"},
                        {"role": "user", "content": retry_message(invalid)},
                    ]

        record.latency_s = latency if calls else None
        record.prompt_tokens = prompt_tokens
        record.completion_tokens = completion_tokens
        record.extra["model_calls"] = calls
        return parsed

    # ----------------------------------------------- milestones, checkpoints

    def _note_milestones(self, turn: int) -> list[str]:
        new = [name for name in self.adapter.milestones() if name not in self.result.milestones]
        for name in new:
            self.result.milestones[name] = turn
            self.trial.add_milestone(name, turn)
        return new

    def _checkpoint(self, path: Path, turn: int) -> None:
        self.adapter.save_checkpoint(path)
        sidecar = {"turn": turn, "frames": self.frames, "stuck": self.detector.state()}
        path.with_name(path.name + ".loop.json").write_text(json.dumps(sidecar), encoding="utf-8")

    # -------------------------------------------------------- interventions

    def _interventions(self, turn: int) -> tuple[Intervention | None, str | None]:
        """Apply any operator commands. Returns the intervention for the turn
        record (the last one, if several) and the hint text for the prompt."""
        intervention: Intervention | None = None
        hint: str | None = None
        for command in self.operator.poll():
            if command.kind == "checkpoint_load":
                self.adapter.load_checkpoint(Path(command.detail))
                self.history = History(self.config.prompt.history_length)
                self.feedback = None
                self.seen_text = ()
                self.last_actions = None
                self.last_skipped = False
                detail = Path(command.detail).name
            else:
                hint = command.detail
                detail = command.detail
            self.detector.intervene(command.kind)
            self.trial.log_intervention(turn, command.kind, detail)
            self.operator.clear_help()
            intervention = Intervention(command.kind, detail)
        return intervention, hint

    def _ask_for_help(self, turn, turns_since_progress, hint, intervention):
        """Level 3: checkpoint, flag the trial, tell the operator, and pause if configured."""
        self._checkpoint(self.trial.checkpoint_path(turn=turn), turn)
        self.operator.ask_for_help(turn, f"no progress for {turns_since_progress} turns")
        if not self.config.stuck.level3_pauses:
            return hint, intervention
        while hint is None and intervention is None and not self.should_stop():
            self.sleep(1.0)
            intervention, hint = self._interventions(turn)
        return hint, intervention


def _add(total: int | None, value: int | None) -> int | None:
    if value is None:
        return total
    return value if total is None else total + value
