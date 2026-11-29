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
whatever the switches say. Three switches reach past the prompt:
``auto_advance_text``, which the loop hands to ``Adapter.act`` (see ``_turn``),
and ``knowledge_base`` and ``reflection``, which decide whether the loop keeps
a knowledge base and makes reflection calls. What the model is shown of the
knowledge base is still decided in the prompt builder.
Text that went by during the last act (``ActResult.seen_text``) is carried to
the next prompt the same way the feedback line is.

Knowledge base (``knowledge_base``). A valid reply's ``goals`` and ``remember``
are applied to the trial's ``KnowledgeBase`` (``knowledge.json``) before the
presses run; its ``recall`` names are shown in full on the next turn. What the
model should hear about its writes (a refusal because the store is full, a
text that was cut, a name it cannot recall) is passed to the next prompt as a
notice on the feedback line. Every change is logged in the turn record under
``extra["knowledge"]`` with the old and the new text. The knowledge base is
not touched by an operator's checkpoint load: what was learned stays learned.
A copy is saved beside each checkpoint for the record only.

Commentary (``commentary``). A valid reply's ``comment`` is the model's own remark
for people watching. It is cut to ``prompt.comment_tokens`` (the model is told on
its next turn, as for a cut knowledge entry), kept in the turn's history entry so
the prompt can show it back, sent to the observer with the ``reply`` event, and
logged in the turn record under ``extra["comment"]`` (``text``, ``cut``, the
``original`` when cut, and ``problem`` when a comment that was not text was
dropped). A comment can never cost a turn its presses: it is only ever cut or
dropped. The unmodified reply is in ``reply_raw`` as always.

Reflection (``reflection``). After a turn in which the adapter set
``ActResult.reflect``, a milestone was reached, ``prompt.reflection_interval``
turns passed without a reflection, or the stuck detector's area notice fired on it (only with
``loop_detection`` on, since that switch is what lets the model see the notice), the loop makes one extra model call with no
image and no buttons that may only update the goals and entries. It runs at
the start of the NEXT turn, right after that turn's ``observe``, so it sees
the game as the turn left it without any extra call to the adapter (reading
facts can step the emulator, and a replay must not differ). The record of the
turn it follows is therefore held back and written just after the reflection,
with the reflection under ``extra["reflection"]`` and its latency and tokens
added to that turn's totals: still one record per turn, in order. If the
trial ends first (pass, budget, stop, error) the held record is written with
the reflection marked as skipped; if the operator loads a checkpoint in
between, the reflection is skipped too, since the game it would describe is
gone. A failed reflection never changes the turn.

Checkpoints. Every ``run.checkpoint_interval`` turns (``turn_<n>.state``), at each
milestone (``milestone_<name>.state``) and on the operator's request
(``manual_<n>.state``, see ``Operator``) the loop asks the adapter for a checkpoint and
writes beside it ``.loop.json`` (turn, frames, the stuck detector's state, the state
file's SHA-1 and the adapter's ``save_info()`` when it has one), a copy of the knowledge
base (``.knowledge.json``) and a copy of the notes (``.notes.md``). At the end of every
turn it also rewrites ``latest.state`` with the same sidecars (written under a temporary
name and renamed into place), so a run that is stopped, killed or crashes can be resumed
having lost at most the turn in progress. Writing a checkpoint never steps the emulator.

Resuming (``resume``). A trial can start from a checkpoint instead of a scenario's
start state: the adapter loads it (``Adapter.resume`` when the adapter has one, else
``load_checkpoint``), no idle frames are added, the frame count continues from the
checkpoint's, and turns are numbered on from it (a checkpoint after turn 200 gives a
first turn of 201; the budget counts turns played in this trial). Milestones reached
before the checkpoint are never reported again. The knowledge base and the notes are
whatever the trial folder holds when the loop starts (the runner copies them in, or
not); the history and the stuck detector always start empty.
"""
from __future__ import annotations

import json
import shutil
import sys
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Protocol, Sequence

from harness.core.config import Config
from harness.core.interfaces import Adapter, Press, Scenario
from harness.core.memory import History, HistoryEntry, KnowledgeBase, Notes, TranscriptTurn, cut_text
from harness.core.model_client import ModelError, ModelResponse
from harness.core.prompt import ReflectionReason, build_prompt, build_reflection_prompt
from harness.core.reply import (
    REFLECTION_SCHEMA,
    InvalidReply,
    ParsedReply,
    parse_reflection,
    parse_reply,
    reply_schema,
    retry_message,
    retry_reflection_message,
)
from harness.core.runlog import Attempt, Intervention, TrialLog, TurnRecord, now_iso
from harness.core.saves import (
    KNOWLEDGE_SUFFIX,
    LOOP_SUFFIX,
    NOTES_SUFFIX,
    SaveError,
    file_sha1,
    move_checkpoint,
    read_checkpoint,
    write_save,
)
from harness.core.stuck import StuckDetector

# A trial ends with an error after this many turns in a row where the model
# server could not be reached or answered with an error.
MAX_CONSECUTIVE_MODEL_ERRORS = 5

HINT_FILE = "hint.txt"
LOAD_CHECKPOINT_FILE = "load_checkpoint.txt"
SAVE_REQUEST_FILE = "save.txt"
NEEDS_HELP_FILE = "NEEDS_HELP"

# Reflection calls take seeds call_seed(trial_seed, turn, REFLECTION_SEED_OFFSET + attempt),
# so they never share a seed with the turn's own calls (attempts 0 and 1).
REFLECTION_SEED_OFFSET = 100

# Turns kept for the reflection transcript at most; the prompt keeps fewer.
_TRANSCRIPT_KEEP = 500


class Model(Protocol):
    """What the loop needs from a model client. ``max_tokens`` replaces the
    configured output cap for one call (the reflection call has its own)."""

    def complete(
        self, messages: Sequence[Any], *, seed: int, schema: Any = None, max_tokens: int | None = None
    ) -> ModelResponse: ...


@dataclass(frozen=True)
class Command:
    """One operator intervention: a typed hint or a checkpoint to load."""

    kind: str  # "hint" or "checkpoint_load"
    detail: str


class Operator:
    """Operator interventions through files in the trial's ``operator/`` folder.

    - ``hint.txt``: its text is added to the next prompt, labelled as coming
      from a human, and the file is removed.
    - ``load_checkpoint.txt``: holds the file name of a checkpoint in the
      trial's ``checkpoints/`` folder; the loop loads it and removes the file.
    - ``save.txt``: at the end of the turn being played the loop writes a
      checkpoint ``manual_<turn>.state``; when the file holds a name, also a
      named save of it (``harness.core.saves``). The file is removed and the
      save is logged in ``interventions.jsonl`` as kind ``save``. A save does not
      help the model, so it does not make the trial assisted.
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

    def take_save(self) -> str | None:
        """None when no save was asked for, else the save name asked for ("" for none)."""
        path = self.dir / SAVE_REQUEST_FILE
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        path.unlink(missing_ok=True)
        return " ".join(text.split())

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
    reflections: int = 0
    """Reflection calls that produced a valid reply. Not counted in ``model_calls``
    or ``invalid_replies``, which describe the turns' own calls."""
    reflection_failures: int = 0
    """Reflections skipped after two invalid replies or a server error."""
    first_turn: int = 1
    """The number of the first turn: 1, or one more than the checkpoint a resumed trial started from.
    ``turns`` counts the turns played in this trial."""
    milestones_before: list[str] = field(default_factory=list)
    """Milestones already reached in the checkpoint a resumed trial started from."""


@dataclass(frozen=True)
class ResumeFrom:
    """Start a trial from a checkpoint instead of the scenario's start state (see the module docstring)."""

    checkpoint: Path
    """The state file (in a resumed run, the copy in the trial's ``start/`` folder)."""
    turn: int
    """The last turn played before the checkpoint; the trial's first turn is one more."""
    frames: int = 0
    """The frame count at the checkpoint; the trial's count continues from it."""
    keep_memory: bool = True
    """Keep the adapter's own memory saved with the checkpoint (exploration memory)."""


def start_from_checkpoint(adapter: Adapter, path: Path, *, keep_memory: bool = True) -> list[str]:
    """Load ``path`` into ``adapter`` as the start of a new trial and return the milestones
    already reached in it. Uses the adapter's ``resume(path, keep_memory=...)`` when it has
    one (it latches those milestones as at the start, so ``milestones()`` is then empty);
    otherwise ``load_checkpoint``, and the milestones it reports at once are the ones
    already reached."""
    resume = getattr(adapter, "resume", None)
    if callable(resume):
        return list(resume(Path(path), keep_memory=keep_memory))
    adapter.load_checkpoint(Path(path))
    return list(adapter.milestones())


def call_seed(trial_seed: int, turn: int, attempt: int) -> int:
    """The sampling seed for one model call: fixed by trial, turn and attempt, so a
    trial replays exactly, yet no two calls in a trial share a seed."""
    return (trial_seed * 1_000_003 + turn * 7 + attempt) % (2**31)


def describe_presses(presses: Sequence[Press]) -> str:
    return ", ".join(p.button.value if p.count == 1 else f"{p.button.value} x{p.count}" for p in presses)


Observer = Callable[[str, dict[str, Any]], None]
"""A live watcher of a trial, called as ``observer(name, data)``. Events, in order:

- ``trial_start``: scenario, budget_turns, seed, idle_frames, milestones, first_turn
  (1, or the turn after the checkpoint a resumed trial starts from; the last turn is
  ``first_turn + budget_turns - 1``), resumed_from (None, or ``{"turn", "checkpoint"}``),
  operator_dir (the trial's ``operator/`` folder, where a watcher may write ``save.txt``)
- ``reflection_call``: turn, trigger. Only with the ``reflection`` switch: just
  before the reflection call that follows ``turn``. It comes after that turn's
  ``turn_end`` and before the next ``turn_start``. ``trigger`` is ``event``,
  ``milestone`` or ``interval``, or several joined by ``+``.
- ``reflection``: turn, trigger, reasoning (None if no valid reply), changes
  (one plain line per change), invalid_reason (None, a reply reason code, or
  ``model_error:<kind>``), latency_s
- ``turn_start``: turn, mode, location, facts_text, dialog_text, map_text, explored_text
  (``Observation.explored_text``: what has been seen of the current place, whatever the
  ``exploration_map`` switch says), stuck_level, nudge (the level 1 nudge and the area
  notice, joined when both fire), hint, goals (the knowledge base's goals; empty without it),
  side_goals (the knowledge base's side goals; present only with the ``side_goals`` switch),
  knowledge (None without the knowledge base, else ``{"goals": [...], "entries": [{"name", "text"}, ...]}``, plus
  ``"side_goals": [...]`` with the switch: the whole memory as the turn starts), team and opposing (lists of ``TeamMember`` as dicts:
  ``name, level, hp, hp_max, status (list), fainted, icon_key``; the player's team, and the side
  being fought while a fight is on; empty for an adapter that does not say)
- ``icon``: key, png (bytes). A picture for a ``icon_key``, sent once per trial, before the first
  ``turn_start`` or ``turn_end`` that mentions the key. Only when the adapter has ``icon()`` and
  knows the key. The same file is kept in the trial folder's ``icons/``.
- ``model_call``: turn, attempt (0 or 1), just before the model is asked
- ``reply``: turn, attempt, raw, thinking, latency_s, invalid_reason, prompt_tokens,
  completion_tokens, cached_tokens, server_timings, first_token_s (this call's numbers; None
  where the server did not say), truncated, and for a valid
  reply reasoning, actions (as text), note and comment (the comment as kept, after any
  cut; None when none was made or the ``commentary`` switch is off). Sent before any
  button is pressed.
- ``model_error``: turn, attempt, kind, message
- ``knowledge``: turn, changes (with the ``side_goals`` switch also goals and side_goals as they are after the writes; one plain line per change, such as
  ``wrote 'x': ...``, ``deleted 'x'``, ``refused 'x': full``). Only with the
  knowledge base, and only when the reply wrote something; after ``reply``
  and before the buttons are pressed.
- ``turn_end``: turn, skipped, feedback, stop_event, executed, seen_text,
  milestones_new, milestones, frames, team, opposing (as of the end of the turn)
- ``checkpoint``: turn, file (the checkpoint's file name), reason (``interval``,
  ``milestone`` or ``manual``), and for ``manual`` also save_name (None when none was
  asked for) and error (None, or why the named save could not be made). A manual
  checkpoint is written before the turn's ``turn_end``; the others after it. The rolling
  ``latest.state`` sends no event.
- ``trial_end``: end_reason, turns, error

An observer must not touch the adapter or the emulator. The data is what the
harness knows, not what the model is shown, so it ignores the help switches.

The pieces of a streamed reply do not come through here: the model client hands
them to its own ``on_delta`` callback while a call is running. A reflection's
second try sends no event of its own."""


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
    resume: ResumeFrom | None = None,
    rolling_checkpoint: bool = True,
) -> TrialResult:
    """Play one trial and finalise its log. Never raises for model or game trouble;
    an unexpected exception is recorded as end reason ``error`` and re-raised.

    ``observer(name, data)`` is told what the loop is doing as it happens (see
    ``Observer``). It only watches: nothing it does or raises changes the trial.
    ``resume`` starts the trial from a checkpoint (``idle_frames`` is then ignored and
    should be 0). ``rolling_checkpoint`` False leaves out ``latest.state`` (for tests that
    show it changes nothing)."""
    loop = _Trial(config, adapter, model, trial, scenario, seed, idle_frames, operator or Operator(trial), should_stop, sleep, observer)
    loop.resume = resume
    loop.rolling_checkpoint = rolling_checkpoint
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


@dataclass
class _Pending:
    """A turn record held back until the reflection that follows it has run."""

    record: TurnRecord
    screenshot: Any
    reason: ReflectionReason
    trigger: str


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

        self.history = History.from_config(config)
        self.notes = Notes.from_config(config, trial.notes_path)
        self.knowledge: KnowledgeBase | None = (
            KnowledgeBase.from_config(config, trial.knowledge_path) if config.help.knowledge_base else None
        )
        self.detector = StuckDetector(config.stuck)
        self.result = TrialResult(passed=False, end_reason="budget", turns=0)
        self.frames = 0
        self.feedback: str | None = None
        self.seen_text: tuple[str, ...] = ()
        self.last_actions: str | None = None
        self.last_skipped = False
        self.model_errors_in_a_row = 0
        self.finished = False

        # knowledge base and reflection
        self.recall: tuple[str, ...] = ()
        self.knowledge_notice: str | None = None
        self.adapter_text = ""
        self.transcript: list[TranscriptTurn] = []
        self.last_reflection_turn = 0
        self.pending: _Pending | None = None
        self._loaded_this_turn = False
        self._icon_keys: set[str] = set()  # keys whose icon has been asked for in this trial

        # resuming and checkpoints
        self.resume: ResumeFrom | None = None
        self.rolling_checkpoint = True
        self.prior_milestones: set[str] = set()

    def notify(self, name: str, **data: Any) -> None:
        """Tell the observer, if there is one. A watcher can never break a trial."""
        if self.observer is None:
            return
        try:
            self.observer(name, data)
        except Exception:
            pass

    def _icons_for(self, *sides: Sequence[Any]) -> None:
        """Send each new icon key's picture once and keep it in the trial folder. Reads the game's
        data through the adapter, never steps it; any failure is ignored (a picture is a nicety)."""
        icon = getattr(self.adapter, "icon", None)
        if icon is None:
            return
        for side in sides:
            for member in side:
                key = getattr(member, "icon_key", None)
                if not key or key in self._icon_keys:
                    continue
                self._icon_keys.add(key)
                try:
                    png = icon(key)
                    if png:
                        self.trial.save_icon(key, png)
                        self.notify("icon", key=key, png=png)
                except Exception:
                    pass

    # ------------------------------------------------------------------ run

    def run(self) -> None:
        if self.resume is None:
            self.adapter.start(self.scenario, self.idle_frames)
            self.frames = self.idle_frames
            first = 1
        else:
            before = start_from_checkpoint(self.adapter, self.resume.checkpoint, keep_memory=self.resume.keep_memory)
            self.prior_milestones = set(before)
            self.result.milestones_before = list(before)
            self.frames = self.resume.frames
            first = self.resume.turn + 1
            self.last_reflection_turn = self.resume.turn
        self.result.first_turn = first
        self._note_milestones(first - 1)
        self.notify(
            "trial_start",
            scenario=self.scenario.name,
            budget_turns=self.scenario.budget_turns,
            seed=self.seed,
            idle_frames=self.idle_frames,
            milestones=list(self.result.milestones),
            first_turn=first,
            resumed_from=None if self.resume is None else {"turn": self.resume.turn, "checkpoint": str(self.resume.checkpoint)},
            operator_dir=str(self.operator.dir),
        )
        for turn in range(first, first + self.scenario.budget_turns):
            if self.should_stop():
                self.result.end_reason = "stopped"
                return
            self._turn(turn)
            self.result.turns = turn - first + 1
            if self.result.end_reason in ("passed", "error"):
                return
            if turn % self.config.run.checkpoint_interval == 0:
                self._checkpoint(self.trial.checkpoint_path(turn=turn), turn, "interval")
        self.result.end_reason = "budget"

    def finish(self) -> None:
        if self.finished:
            return
        self.finished = True
        if self.pending is not None:
            pending, self.pending = self.pending, None
            pending.record.extra.setdefault(
                "reflection", {"trigger": pending.trigger, "skipped": "the trial ended before it could run"}
            )
            self.trial.log_turn(pending.record, pending.screenshot)
        self.result.passed = self.result.end_reason == "passed"
        self.result.stuck = self.detector.summary()
        self.trial.finalize(self.result.end_reason, error=self.result.error, turns_played=self.result.turns)
        self.notify("trial_end", end_reason=self.result.end_reason, turns=self.result.turns, error=self.result.error)

    # ----------------------------------------------------------------- turn

    def _turn(self, turn: int) -> None:
        self._loaded_this_turn = False
        intervention, hint = self._interventions(turn)

        observation = self.adapter.observe()
        if self.pending is not None:
            self._finish_pending(observation)

        status = self.detector.observe(
            turn,
            self.adapter.fingerprint(),
            observation.progress,
            skipped=self.last_skipped,
            actions=None if self.last_actions is None else [self.last_actions],
            novelty=observation.novelty,
        )
        if "help" in status.events:
            hint, intervention = self._ask_for_help(turn, status.turns_since_progress, hint, intervention)

        # What the model has not tried here goes with the area notice only (build_prompt checks the switches).
        area_fired = "area" in status.events
        area_untried = observation.untried_text if area_fired else None
        self.adapter_text = self.adapter.prompt_text()
        prompt = build_prompt(
            self.config,
            self.adapter_text,
            observation,
            self.feedback,
            self.history,
            self.notes,
            nudge=status.nudge,
            hint=hint,
            seen_text=self.seen_text,
            untried=area_untried,
            knowledge=self.knowledge,
            recall=self.recall,
            knowledge_notice=self.knowledge_notice,
        )
        self.recall = ()
        self.knowledge_notice = None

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
        if area_fired:
            record.extra["untried_text"] = observation.untried_text  # logged whatever the switches say
        record.extra["dialog_text"] = observation.dialog_text
        record.extra["location"] = observation.location
        record.extra["episode"] = observation.episode
        record.extra["explored_text"] = observation.explored_text  # logged whatever exploration_map says
        team, opposing = _members(observation.team), _members(observation.opposing)
        record.extra["team"] = team  # for the watch window and viewer; never in the prompt
        record.extra["opposing"] = opposing
        self._icons_for(observation.team, observation.opposing)
        self.notify(
            "turn_start",
            turn=turn,
            mode=observation.mode,
            location=observation.location,
            facts_text=observation.facts_text,
            dialog_text=observation.dialog_text,
            map_text=observation.map_text,
            explored_text=observation.explored_text,
            team=team,
            opposing=opposing,
            stuck_level=status.level,
            nudge=status.nudge,
            hint=hint,
            goals=list(self.knowledge.goals) if self.knowledge is not None else [],
            knowledge=(
                {
                    "goals": list(self.knowledge.goals),
                    "entries": [{"name": e.name, "text": e.text} for e in self.knowledge.entries],
                    **self._side_goals_payload(),
                }
                if self.knowledge is not None
                else None
            ),
            **self._side_goals_payload(),
        )

        parsed = self._ask_model(turn, prompt.messages, record)

        reflect_label: str | None = None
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
            if self.knowledge is not None:
                self._apply_knowledge(turn, parsed, record)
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
            self.history.add(HistoryEntry.from_act(turn, parsed.presses, result, comment=parsed.comment, episode=observation.episode))
            record.actions = tuple(parsed.presses)
            record.presses_requested = result.requested
            record.executed = tuple(result.executed)
            record.stop_event = result.stop_event
            record.feedback = result.feedback
            record.extra["seen_text"] = list(result.seen_text)
            record.extra["act_frames"] = result.frames
            record.extra["settle_capped"] = result.settle_capped
            record.extra["act_details"] = result.details
            if result.reflect:
                record.extra["reflect"] = result.reflect
                reflect_label = result.reflect
            if parsed.note:
                stored = self.notes.add(parsed.note, turn, observation.location)
                record.note = None if stored is None else stored.text

        record.milestones_new = self._note_milestones(turn)
        save_request = self.operator.take_save()
        if save_request is not None:
            self._manual_save(turn, save_request, record)
        if self.config.help.reflection:
            self._remember_turn(record, observation.dialog_text)
            self._maybe_hold_for_reflection(
                record, observation.screenshot, reflect_label,
                area=self.config.stuck.area_turns if area_fired and self.config.help.loop_detection else 0,
                untried=area_untried,
            )
        if self.pending is None or self.pending.record is not record:
            self.trial.log_turn(record, observation.screenshot)
        end_team, end_opposing = observation.team, observation.opposing
        team_now = getattr(self.adapter, "team_now", None)
        if team_now is not None:
            try:
                end_team, end_opposing = team_now()  # RAM reads only: what the window shows after the presses
            except Exception:
                pass
        self._icons_for(end_team, end_opposing)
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
            team=_members(end_team),
            opposing=_members(end_opposing),
        )

        for name in record.milestones_new:
            self._checkpoint(self.trial.checkpoint_path(milestone=name), turn, "milestone")
        if self.scenario.pass_milestone and self.scenario.pass_milestone in self.result.milestones:
            self.result.end_reason = "passed"
        elif self.model_errors_in_a_row >= MAX_CONSECUTIVE_MODEL_ERRORS:
            self.result.end_reason = "error"
            self.result.error = f"the model server failed on {self.model_errors_in_a_row} turns in a row"
        if self.rolling_checkpoint:
            self._latest(turn)

    # ---------------------------------------------------------------- model

    def _ask_model(self, turn: int, messages: list[dict[str, Any]], record: TurnRecord) -> ParsedReply | None:
        """Call the model, retrying once on an invalid reply. Fills the record's
        reply fields and returns the parsed reply, or None when the turn is skipped."""
        knowledge = self.config.help.knowledge_base
        commentary = self.config.help.commentary
        side_goals = self.config.help.side_goals
        schema = (
            reply_schema(knowledge=knowledge, commentary=commentary, side_goals=side_goals)
            if self.config.model.json_schema else None
        )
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
            calls.append(_call_info(response))
            record.reply_raw = response.text
            record.thinking = response.thinking or None
            record.truncated = response.truncated
            seen = dict(
                turn=turn,
                attempt=attempt,
                raw=response.text,
                thinking=response.thinking or None,
                latency_s=response.latency_s,
                prompt_tokens=response.prompt_tokens,
                completion_tokens=response.completion_tokens,
                cached_tokens=response.cached_tokens,
                server_timings=response.server_timings,
                first_token_s=response.first_token_s,
                truncated=response.truncated,
            )
            try:
                parsed = parse_reply(
                    response.text, truncated=response.truncated, knowledge=knowledge, commentary=commentary, side_goals=side_goals
                )
                if commentary:
                    parsed = self._tidy_comment(parsed, record)
                record.invalid_reason = None
                self.notify(
                    "reply",
                    **seen,
                    invalid_reason=None,
                    reasoning=parsed.reasoning,
                    actions=describe_presses(parsed.presses),
                    note=parsed.note,
                    comment=parsed.comment,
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
                        {"role": "user", "content": retry_message(invalid, knowledge=knowledge, side_goals=side_goals)},
                    ]

        record.latency_s = latency if calls else None
        record.prompt_tokens = prompt_tokens
        record.completion_tokens = completion_tokens
        record.extra["model_calls"] = calls
        return parsed

    # ----------------------------------------------------------- commentary

    def _tidy_comment(self, parsed: ParsedReply, record: TurnRecord) -> ParsedReply:
        """Cut a long comment, log what became of the comment and tell the model about a
        cut or a dropped one on its next turn. Returns the reply with the comment as kept."""
        original = parsed.comment
        notices: list[str] = []
        info: dict[str, Any] = {}
        if parsed.comment_problem:
            info = {"text": None, "problem": parsed.comment_problem}
            notices.append(parsed.comment_problem[0].upper() + parsed.comment_problem[1:] + ".")
        elif original:
            kept, was_cut = cut_text(original, self.config.prompt.comment_tokens)
            info = {"text": kept, "cut": was_cut}
            if was_cut:
                info["original"] = original
                notices.append("Your comment was too long and was cut short. Keep a comment to one or two sentences.")
                parsed = replace(parsed, comment=kept)
        if info:
            record.extra["comment"] = info
        else:
            record.extra.pop("comment", None)
        self.knowledge_notice = _join_notices(self.knowledge_notice, notices)
        return parsed

    # ------------------------------------------------------- knowledge base

    def _side_goals_payload(self) -> dict[str, Any]:
        """``{"side_goals": [...]}`` for the observer's payloads, only with the ``side_goals`` switch on."""
        if self.knowledge is None or not self.config.help.side_goals:
            return {}
        return {"side_goals": list(self.knowledge.side_goals)}

    def _apply_knowledge(self, turn: int, parsed: ParsedReply, record: TurnRecord) -> None:
        """Apply a valid reply's goals, remember and recall; log and announce them."""
        assert self.knowledge is not None
        changes = self.knowledge.apply(parsed.goals, parsed.remember, turn, side_goals=parsed.side_goals)
        known: list[str] = []
        notices = [c.notice for c in changes if c.notice]
        if parsed.side_goals_problem:
            notices.append(parsed.side_goals_problem[0].upper() + parsed.side_goals_problem[1:] + ".")
        for name in parsed.recall:
            entry = self.knowledge.get(name)
            if entry is None:
                notices.append(f'You have no entry named "{name}" to recall.')
            else:
                known.append(entry.name)
        self.recall = tuple(known)
        self.knowledge_notice = _join_notices(self.knowledge_notice, notices)
        record.extra["knowledge"] = {
            "changes": [c.to_json() for c in changes],
            "recall": list(parsed.recall),
            "notice": self.knowledge_notice,
        }
        if parsed.side_goals_problem:
            record.extra["knowledge"]["side_goals_problem"] = parsed.side_goals_problem
        if changes:
            self.notify(
                "knowledge", turn=turn, changes=[c.line() for c in changes],
                **({"goals": list(self.knowledge.goals), **self._side_goals_payload()} if self.config.help.side_goals else {}),
            )

    # ----------------------------------------------------------- reflection

    def _remember_turn(self, record: TurnRecord, dialog: str | None) -> None:
        """Keep what happened this turn for the next reflection."""
        self.transcript.append(
            TranscriptTurn(
                turn=record.turn,
                requested=tuple(record.actions),
                executed=tuple(record.executed),
                stop_event=record.stop_event,
                feedback=record.feedback,
                seen_text=tuple(record.extra.get("seen_text", ())),
                dialog=dialog,
                skipped=record.skipped,
            )
        )
        del self.transcript[:-_TRANSCRIPT_KEEP]

    def _maybe_hold_for_reflection(
        self, record: TurnRecord, screenshot: Any, label: str | None, area: int = 0, untried: str | None = None
    ) -> None:
        """``area`` is the length of the window of an area notice that fired on this turn (0:
        none, or ``loop_detection`` is off, which hides the notice and so its reflection too)."""
        since = record.turn - self.last_reflection_turn
        milestone = bool(record.milestones_new)
        interval = since >= self.config.prompt.reflection_interval
        triggers = [
            name for name, on in (("event", bool(label)), ("milestone", milestone), ("interval", interval), ("area", bool(area)))
            if on
        ]
        if not triggers:
            return
        reason = ReflectionReason(
            event=label,
            milestone=milestone,
            interval=interval,
            turns=since,
            first=self.result.reflections + self.result.reflection_failures == 0,
            area=area,
            untried=untried if area else None,
        )
        self.pending = _Pending(record, screenshot, reason, "+".join(triggers))

    def _finish_pending(self, observation) -> None:
        """Run the held-back reflection against ``observation``, then write the
        record of the turn it follows."""
        pending = self.pending
        assert pending is not None
        if self._loaded_this_turn:
            pending.record.extra["reflection"] = {
                "trigger": pending.trigger,
                "skipped": "a checkpoint was loaded before it could run",
            }
        else:
            self._reflect(pending, observation)
        self.pending = None
        self.trial.log_turn(pending.record, pending.screenshot)

    def _reflect(self, pending: _Pending, observation) -> None:
        assert self.knowledge is not None
        record = pending.record
        turn = record.turn
        prompt = build_reflection_prompt(
            self.config, self.adapter_text, observation, self.knowledge, self.transcript, pending.reason
        )
        schema = REFLECTION_SCHEMA if self.config.model.json_schema else None
        max_tokens = self.config.prompt.reflection_max_tokens
        info: dict[str, Any] = {
            "trigger": pending.trigger,
            "event": pending.reason.event,
            "turns_covered": pending.reason.turns,
            "prompt": prompt.text,
            "raw": None,
            "thinking": None,
            "truncated": False,
            "reasoning": None,
            "invalid_reason": None,
            "attempts": [],
            "changes": [],
            "seeds": [],
            "latency_s": None,
            "prompt_tokens": None,
            "completion_tokens": None,
            "model_calls": [],
        }
        self.notify("reflection_call", turn=turn, trigger=pending.trigger)
        messages = prompt.messages
        latency = 0.0
        answered = False
        prompt_tokens: int | None = None
        completion_tokens: int | None = None
        parsed = None
        for attempt in range(2):
            seed = call_seed(self.seed, turn, REFLECTION_SEED_OFFSET + attempt)
            info["seeds"].append(seed)
            try:
                response = self.model.complete(messages, seed=seed, schema=schema, max_tokens=max_tokens)
            except ModelError as exc:
                info["model_calls"].append({"error": exc.as_record()})
                info["invalid_reason"] = f"model_error:{exc.kind}"
                break
            answered = True
            latency += response.latency_s
            prompt_tokens = _add(prompt_tokens, response.prompt_tokens)
            completion_tokens = _add(completion_tokens, response.completion_tokens)
            info["model_calls"].append(_call_info(response))
            info["raw"] = response.text
            info["thinking"] = response.thinking or None
            info["truncated"] = response.truncated
            try:
                parsed = parse_reflection(
                    response.text, truncated=response.truncated, side_goals=self.config.help.side_goals
                )
                info["invalid_reason"] = None
                break
            except InvalidReply as invalid:
                info["invalid_reason"] = invalid.reason
                if attempt == 0:
                    info["attempts"].append(
                        Attempt(
                            raw=response.text,
                            invalid_reason=invalid.reason,
                            thinking=response.thinking or None,
                            truncated=response.truncated,
                            latency_s=response.latency_s,
                            prompt_tokens=response.prompt_tokens,
                            completion_tokens=response.completion_tokens,
                        ).to_json()
                    )
                    messages = [
                        *messages,
                        {"role": "assistant", "content": response.text or "(empty reply)"},
                        {"role": "user", "content": retry_reflection_message(invalid)},
                    ]

        changes = []
        if parsed is not None:
            info["reasoning"] = parsed.reasoning
            changes = self.knowledge.apply(parsed.goals, parsed.remember, turn, side_goals=parsed.side_goals)
            info["changes"] = [c.to_json() for c in changes]
            if parsed.side_goals_problem:
                info["side_goals_problem"] = parsed.side_goals_problem
            self.knowledge_notice = _join_notices(self.knowledge_notice, [c.notice for c in changes if c.notice])
            self.result.reflections += 1
            self.transcript.clear()
        else:
            self.result.reflection_failures += 1
        self.last_reflection_turn = turn
        if answered:
            info["latency_s"] = latency
            info["prompt_tokens"] = prompt_tokens
            info["completion_tokens"] = completion_tokens
            record.latency_s = latency if record.latency_s is None else record.latency_s + latency
            record.prompt_tokens = _add(record.prompt_tokens, prompt_tokens)
            record.completion_tokens = _add(record.completion_tokens, completion_tokens)
        record.extra["reflection"] = info
        self.notify(
            "reflection",
            turn=turn,
            trigger=pending.trigger,
            reasoning=info["reasoning"],
            changes=[c.line() for c in changes],
            invalid_reason=info["invalid_reason"],
            latency_s=info["latency_s"],
        )

    # ----------------------------------------------- milestones, checkpoints

    def _note_milestones(self, turn: int) -> list[str]:
        new = [
            name for name in self.adapter.milestones()
            if name not in self.result.milestones and name not in self.prior_milestones
        ]
        for name in new:
            self.result.milestones[name] = turn
            self.trial.add_milestone(name, turn)
        return new

    def _checkpoint(self, path: Path, turn: int, reason: str | None = None) -> None:
        self._write_checkpoint(path, turn)
        if reason is not None:
            self.notify("checkpoint", turn=turn, file=path.name, reason=reason)

    def _write_checkpoint(self, path: Path, turn: int) -> None:
        """The adapter's checkpoint and the loop's sidecars (see the module docstring)."""
        self.adapter.save_checkpoint(path)
        sidecar: dict[str, Any] = {"turn": turn, "frames": self.frames, "stuck": self.detector.state()}
        if path.is_file():
            sidecar["state_sha1"] = file_sha1(path)
        game = self._save_info()
        if game:
            sidecar["game"] = game
        path.with_name(path.name + LOOP_SUFFIX).write_text(json.dumps(sidecar), encoding="utf-8")
        if self.knowledge is not None:
            # A checkpoint load keeps the live knowledge base; the copy is what a resumed run starts with.
            self.knowledge.save(path.with_name(path.name + KNOWLEDGE_SUFFIX))
        if self.notes.path is not None and self.notes.path.is_file():
            shutil.copyfile(self.notes.path, path.with_name(path.name + NOTES_SUFFIX))

    def _save_info(self) -> dict[str, Any]:
        """What the adapter says about the game now, for a save's listing (``save_info``, optional).
        It must only read; a failure here never touches the trial."""
        info = getattr(self.adapter, "save_info", None)
        if not callable(info):
            return {}
        try:
            data = info()
            json.dumps(data)
            return dict(data)
        except Exception:
            return {}

    def _latest(self, turn: int) -> None:
        """Rewrite ``latest.state`` through a temporary name, so a kill leaves the old one whole."""
        final = self.trial.latest_checkpoint_path
        tmp = final.with_name(".latest.tmp.state")
        self._write_checkpoint(tmp, turn)
        move_checkpoint(tmp, final)

    def _manual_save(self, turn: int, name: str, record: TurnRecord) -> None:
        """The operator's ``save.txt``: a checkpoint, and a named save when a name was given."""
        path = self.trial.manual_checkpoint_path(turn)
        self._write_checkpoint(path, turn)
        info: dict[str, Any] = {"file": path.name, "name": name or None, "save": None, "error": None}
        if name:
            try:
                info["save"] = str(write_save(read_checkpoint(path), self.config.run.saves_dir, name))
            except (SaveError, OSError) as exc:
                info["error"] = str(exc)
                print(f"[harness] the save {name!r} was not made: {exc}", file=sys.stderr)
        record.extra["operator_save"] = info
        self.trial.log_intervention(turn, "save", name or path.name)
        self.notify("checkpoint", turn=turn, file=path.name, reason="manual", save_name=name or None, error=info["error"])

    # -------------------------------------------------------- interventions

    def _interventions(self, turn: int) -> tuple[Intervention | None, str | None]:
        """Apply any operator commands. Returns the intervention for the turn
        record (the last one, if several) and the hint text for the prompt."""
        intervention: Intervention | None = None
        hint: str | None = None
        for command in self.operator.poll():
            if command.kind == "checkpoint_load":
                self.adapter.load_checkpoint(Path(command.detail))
                self.history = History.from_config(self.config)
                self.feedback = None
                self.seen_text = ()
                self.last_actions = None
                self.last_skipped = False
                self._loaded_this_turn = True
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


def _members(members: Sequence[Any]) -> list[dict[str, Any]]:
    """Team members as plain dicts for the turn log and the observer (no image data)."""
    out = []
    for m in members:
        d = asdict(m)
        d["status"] = list(d["status"])
        out.append(d)
    return out


def _call_info(response: ModelResponse) -> dict[str, Any]:
    return {
        "finish_reason": response.finish_reason,
        "thinking_source": response.thinking_source,
        "cached_tokens": response.cached_tokens,
        "server_timings": response.server_timings,
        "connection_attempts": response.attempts,
        "request_options": response.request_options,
        "model": response.model,
        "first_token_s": response.first_token_s,
    }


def _join_notices(existing: str | None, notices: Sequence[str]) -> str | None:
    parts = ([existing] if existing else []) + [n for n in notices if n]
    return " ".join(parts) or None


def _add(total: int | None, value: int | None) -> int | None:
    if value is None:
        return total
    return value if total is None else total + value
