"""A logged game taken up again at turn T as if it had never stopped (WP5.11; step 0 of P9's continuation battery).

    .venv/bin/python tools/continue_from.py fidelity [--points A,B | --set vr2f] [--out DIR] [--md FILE] [--keep]
    .venv/bin/python tools/continue_from.py fidelity --trial RUN/trial_1 --turn T
    .venv/bin/python tools/continue_from.py scripted --points A [--window 40] [--out DIR]

A trial resumed from a save starts with no turn history and a stuck detector at zero, so what reacts to a stall or
reads recent turns is missing from its own test. Here the trial starts some turns earlier and the logged replies are
handed back up to T, by the harness's own loop on today's code; at T the live client takes over (``play_from``).

**The start** (``starts``): the newest checkpoint of the trial that played T that is at least ``lead`` turns before it
(the history and episode lengths of the config, and ``LEAD_SPARE``), so that history, feedback, reminders and the
last acts' texts are played again. What reaches further back (the detector's windows, the turns a reflection
recounts, the gaps of reflections and menus) is put back by ``harness.core.continuation``. A checkpoint whose turn was
followed by a reflection is passed over (the save is older than the reflection). When the log's own run was resumed
fewer than ``lead`` turns before T, the trial starts from that run's ``start/`` copy as an ordinary resume: the log's
game really had no history there either. Today's code may play an old prefix otherwise (a walk round a stop, a stuck
notice on another turn); then the later checkpoints are tried, with the history lines put back from the log.

**The prefix** (``LoggedModel``): every logged call in its own place, found by its seed: play replies with their
rejected tries, reflections, goal menus, ladder questions, sheets, model recaps. The operator's hints, pins, goals
and tips are given again at the same turn (``OperatorReplay``). The trial is ended, before any live call, as soon as
it leaves the logged game: other facts (``probe_score.facts_key``), a call the log does not hold, or a logged side
call nobody asked for. No idle frames.

**fidelity** plays to T, compares the prompt at T with the logged one section by section, and the facts, the frame,
the stuck status and the goals; the code has changed since the logs, so each difference is put into a class of
``DIFFERENCES``, which names the change. A cut is admitted when the game is the log's and no difference is left
unexplained. **scripted** plays the logged replies past T as well (a canned client in the live client's place) and
lists the events ``continue_score`` finds, next to the turn where today's code leaves the log, if it does.

Nothing is written into a source run. Nothing here calls a model or a server.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parent.parent
for _p in (str(ROOT), str(ROOT / "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import continue_score as cs  # noqa: E402
import probe_dp_replay as dp  # noqa: E402

POINTS = ROOT / "tools" / "continue_points.json"
LEAD_SPARE = 5
MEMORY_TURNS = 1000
"""Logged turns before the checkpoint that are read for the reflection transcript and the goal menu's record."""
SAVES_OFF = {"run.event_checkpoints": False, "run.checkpoint_interval": 1_000_000}
PREFIX_OPS = ("hint", "pinned", "goals", "side_goals", "set_aside", "tip", "tip_edit", "tip_on", "tip_off", "tip_remove")
SEED_STEP = 7
"""``loop.call_seed``: seeds of two turns differ by this a turn."""


class Diverged(RuntimeError):
    """The replayed prefix is not the logged game any more."""


# --------------------------------------------------------------------------------------
# The log and the start
# --------------------------------------------------------------------------------------

_TURN = re.compile(rb'"turn": (\d+)')


def read_turns(trial: Path, first: int, last: int) -> dict[int, dict[str, Any]]:
    """The records of turns ``first``..``last`` of one trial (the other lines are not parsed)."""
    out: dict[int, dict[str, Any]] = {}
    with open(Path(trial) / "turns.jsonl", "rb") as fh:
        for raw in fh:
            m = _TURN.search(raw[:64])
            if m is None:
                continue
            t = int(m.group(1))
            if t > last:
                break
            if t >= first and raw.endswith(b"\n"):
                out[t] = json.loads(raw)
    return out


def same_game(replayed: Mapping[str, Any], logged: Mapping[str, Any]) -> str | None:
    """``probe_dp_replay.same_game``, but for the one fact today's code hides: since WP7.68 a GHOST the game cannot
    identify has no species in the facts, where older logs name it. Its level and HP are still compared."""
    battle = (replayed or {}).get("battle") or {}
    theirs = ((logged or {}).get("battle") or {}).get("battlers") or []
    ours = battle.get("battlers") or []
    if any(b.get("ghost") for b in ours) and len(ours) == len(theirs):
        ours = [{**b, "species_id": t.get("species_id")} if b.get("ghost") else b for b, t in zip(ours, theirs)]
        replayed = {**replayed, "battle": {**battle, "battlers": ours}}
    return dp.same_game(replayed, logged)


@dataclass(frozen=True)
class Start:
    checkpoint: Path
    turn: int
    """The last turn before the checkpoint; the replay's first turn is the one after it."""
    how: str
    """``replayed``: far enough back that the turns replayed rebuild the recent lines; ``own``: the log's own resume
    (``start/``), taken up as an ordinary resume; ``logged``: closer, the recent lines put back from the log."""


def lead_for(*configs: Any) -> int:
    return max(max(c.prompt.history_length, c.prompt.episode_history_length) for c in configs) + LEAD_SPARE


def starts(trial: Path, turn: int, lead: int) -> list[Start]:
    """Where the replay for ``turn`` may start, in the order to try them: the newest checkpoint at least ``lead``
    turns back (``replayed``) or, with none after the log's own start, that start (``own``); then every later one,
    the earliest first (``logged``)."""
    usable, own = [], None
    for t, state in sorted(dp.checkpoints(trial), key=lambda c: c[0]):
        if t >= turn:
            continue
        if state.parent.name == "start":
            own = Start(state, t, "own")
            continue
        rec = read_turns(trial, t, t).get(t)
        if rec is not None and not any((rec.get("extra") or {}).get(k) for k in ("reflection", "goal_menu", "ladder")):
            usable.append((t, state))
    far = [c for c in usable if c[0] <= turn - 1 - lead]
    out = [Start(far[-1][1], far[-1][0], "replayed")] if far else [own] if own else []
    seen = {s.turn for s in out}
    for t, state in usable:
        if t > turn - 1 - lead and t not in seen:
            seen.add(t)
            out.append(Start(state, t, "logged"))
    return out


def problems(by_turn: Mapping[int, Mapping[str, Any]], first: int, last: int) -> str | None:
    """Why the logged turns cannot be handed back, or None."""
    for t in range(first, last + 1):
        r = by_turn.get(t)
        if r is None:
            return f"turn {t} is not in the log"
        kind = (r.get("intervention") or {}).get("kind")
        if kind is not None and kind not in PREFIX_OPS:
            return f"turn {t} has an operator action ({kind})"
        for op in (r.get("extra") or {}).get("operator") or []:
            if op.get("kind") not in PREFIX_OPS + ("save",) or op.get("refused"):
                return f"turn {t} has an operator action ({op.get('kind')})"
        if str(r.get("invalid_reason") or "").startswith("model_error"):
            return f"turn {t} got no answer from its server"
    return None


# --------------------------------------------------------------------------------------
# The logged calls
# --------------------------------------------------------------------------------------


def _texts(info: Mapping[str, Any]) -> list[tuple[str | None, dict[str, Any]]]:
    """The answers one logged side call holds, in the order of its tries: ``(text or None for a server error, the
    try's record)``."""
    tries = [a for a in info.get("attempts") or [] if isinstance(a, dict)]
    out = [(a.get("raw"), a) for a in tries]
    calls = info.get("model_calls") or info.get("calls") or []
    failed = calls and isinstance(calls[-1], dict) and calls[-1].get("error")
    if failed or info.get("error"):
        out.append((None, calls[-1]["error"] if failed else info["error"]))
    elif info.get("raw") is not None and len(out) < len(info.get("seeds") or [0]):
        out.append((info["raw"], dict(info)))
    return out


def side_calls(record: Mapping[str, Any]) -> dict[int, tuple[str, str | None, dict[str, Any]]]:
    """Seed -> (kind, text, record) of every logged call of a turn besides its play calls. A recap's call is logged
    with the turn after its stretch."""
    x = record.get("extra") or {}
    blocks: list[tuple[str, Mapping[str, Any]]] = []
    if isinstance(x.get("reflection"), dict) and not x["reflection"].get("skipped"):
        blocks.append(("reflection", x["reflection"]))
    if isinstance(x.get("goal_menu"), dict) and x["goal_menu"].get("offered"):
        blocks.append(("goal_menu", {**x["goal_menu"], "seeds": [x["goal_menu"]["seed"]]}))
    for rung in (x.get("ladder") or {}).get("rungs") or []:
        if rung.get("seeds"):
            blocks.append(("ladder", rung))
    if isinstance(x.get("character_sheet"), dict):
        blocks.append(("character", x["character_sheet"]))
    for built in (x.get("recap") or {}).get("built") or []:
        if isinstance(built.get("call"), dict):
            blocks.append(("recap", built["call"]))
    out: dict[int, tuple[str, str | None, dict[str, Any]]] = {}
    for kind, info in blocks:
        for seed, (text, a) in zip(info.get("seeds") or [], _texts(info)):
            out[int(seed)] = (kind, text, a)
    return out


def _answer(text: str | None, a: Mapping[str, Any]):
    """The logged answer as the client gave it: a ``ModelResponse``, or the logged ``ModelError`` raised."""
    from harness.core.model_client import ModelError
    if text is None:
        raise ModelError(a.get("kind") or "connection", str(a.get("message") or "logged failure"), status=a.get("status"))
    cut = a.get("invalid_reason") == "thinking_cut"
    return dp._response(text, truncated=bool(a.get("truncated")), thinking=a.get("thinking") or "", thinking_cut=cut,
                        prompt_tokens=a.get("prompt_tokens"), completion_tokens=a.get("completion_tokens"))


class LoggedModel:
    """The logged answers of the turns before ``live_from``, each in its own place (by the loop's seed), then
    ``live``. ``live_seed(turn, seed)`` gives the seed the live client is asked with (default: the loop's own)."""

    def __init__(self, by_turn: Mapping[int, Mapping[str, Any]], tracker: dp.TurnTracker, trial_seed: int, *,
                 first: int, live_from: int, live: Any = None, live_seed: Callable[[int, int], int] | None = None,
                 check: Callable[[bool], str | None] = lambda play: None):
        from harness.core.loop import call_seed
        self.by_turn, self.tracker, self.trial_seed = by_turn, tracker, trial_seed
        self.first, self.live_from, self.live = first, live_from, live
        self.live_seed = live_seed or (lambda turn, seed: seed)
        self.check = check
        self.base = lambda turn: call_seed(trial_seed, turn, 0)
        self.side: dict[int, tuple[int, str, str | None, dict[str, Any]]] = {}
        for t, r in by_turn.items():
            for seed, (kind, text, a) in side_calls(r).items():
                self.side[seed] = (t, kind, text, a)
        self.used: set[int] = set()
        self.live_calls: list[dict[str, Any]] = []
        self.diverged: str | None = None

    def _stop(self, why: str) -> None:
        self.diverged = why
        raise Diverged(why)

    def unused(self, last: int) -> str | None:
        """A logged side call of turns up to ``last`` that nobody asked for."""
        for seed, (t, kind, _, _) in sorted(self.side.items(), key=lambda i: i[1][0]):
            if self.first <= t <= last and seed not in self.used:
                return f"turn {t}: the log holds a {kind} call the replay did not make"
        return None

    def complete(self, messages, *, seed=None, **kw):
        now = self.tracker.turn if self.tracker.turn is not None else self.first - 1
        try_ = seed - self.base(now)
        play = try_ in (0, 1) and now >= self.first
        if now >= self.live_from and self.live is not None:
            if not self.live_calls:
                why = self.check(play) or self.unused(self.live_from - 1)
                if why:
                    self._stop(why)
            asked = self.live_seed(now, seed)
            self.live_calls.append({"turn": now, "seed": asked, "play": play})
            return self.live.complete(messages, seed=asked, **kw)
        why = self.check(play) or (self.unused(now - 1) if play else None)
        if why:
            self._stop(why)
        if play:
            r = self.by_turn.get(now)
            if r is None:
                self._stop(f"turn {now} is not in the log")
            tries = list(r.get("attempts") or [])
            if try_ < len(tries):
                return _answer(tries[try_].get("raw"), tries[try_])
            if try_ > len(tries):
                self._stop(f"turn {now}: a reply the log's code took was refused now")
            return _answer(r.get("reply_raw"), r)
        found = self.side.get(seed)
        if found is None:
            self._stop(f"after turn {now}: a side call the log does not hold (seed offset {try_})")
        self.used.add(seed)
        return _answer(found[2], found[3])


class OperatorReplay:
    """Gives the logged operator commands again, each before the turn whose record lists it."""

    def __init__(self, by_turn: Mapping[int, Mapping[str, Any]], last: int):
        self.by_turn, self.last = by_turn, last
        self.dir: Path | None = None

    def __call__(self, name: str, data: Mapping[str, Any]) -> None:
        if name == "trial_start":
            self.dir = Path(data["operator_dir"])
            self._give(data["first_turn"])
        elif name == "turn_end":
            self._give(data["turn"] + 1)

    def _give(self, turn: int) -> None:
        from harness.core.operator import write_command
        if turn > self.last:
            return
        for op in ((self.by_turn.get(turn) or {}).get("extra") or {}).get("operator") or []:
            if op["kind"] in PREFIX_OPS:
                write_command(self.dir, op["kind"], op["text"] if "text" in op else "\n".join(op.get("goals") or []))


# --------------------------------------------------------------------------------------
# Playing
# --------------------------------------------------------------------------------------


@dataclass
class Played:
    trial: Path | None
    start: Start
    end_reason: str
    diverged: str | None
    """Why the game left the log before the hand-over (the live client was then never asked)."""
    live_calls: list[dict[str, Any]] = field(default_factory=list)


def continuation_config(config: Any, rom: str, runs_dir: Path):
    """``config`` as a continuation plays it: today's ROM path, its runs folder, no saves of its own on the way."""
    from harness.core.config import apply_overrides
    return apply_overrides(config, {**SAVES_OFF, "run.rom_path": rom, "run.runs_dir": str(runs_dir),
                                    "story.enabled": False})


def play_from(trial: Path, turn: int, config: Any, *, window: int, live: Any = None,
              live_seed: Callable[[int, int], int] | None = None, factory: Callable[[Any], Any] | None = None,
              tags: Mapping[str, Any] | None = None, lead: int | None = None,
              should_stop: Callable[[], bool] | None = None, start: Start | None = None) -> Played:
    """Continue ``trial`` at ``turn`` with ``config`` (already ``continuation_config``'s) for ``window`` turns, into a
    new run folder under ``config.run.runs_dir``, from ``start`` (default: the first of ``starts``). With ``live``
    None the logged replies are played to the end."""
    from harness.core.continuation import restorer
    from harness.core.runlog import TurnRecord
    from harness.core.runner import resume_run
    from harness.core.saves import read_checkpoint
    trial = Path(trial)
    if start is None:
        start = next(iter(starts(trial, turn, lead if lead is not None else lead_for(config))), None)
        if start is None:
            raise Diverged(f"{dp.rel_trial(trial)} has no checkpoint before turn {turn}")
    first = start.turn + 1
    by_turn = read_turns(trial, start.turn - MEMORY_TURNS, turn + window)
    why = problems(by_turn, first, turn - 1)
    if why:
        return Played(None, start, "rejected", why)
    restore = None
    if start.how != "own":
        before = [TurnRecord.from_json(by_turn[t]) for t in sorted(by_turn) if t <= start.turn]
        restore = restorer(start.checkpoint, before, recent=start.how == "logged")
    tap = cs.RamTap()
    operator = OperatorReplay(by_turn, turn - 1 if live is not None else turn + window - 1)
    state: dict[str, Any] = {"why": None, "turn": None}

    def watch(name: str, data: dict[str, Any]) -> None:
        operator(name, data)
        tap(name, data)

    tracker = dp.TurnTracker(watch)

    def compare(_trial: Any, record: Any) -> None:
        logged = by_turn.get(record.turn)
        if state["why"] is None and logged is not None and (live is None or record.turn <= turn):
            off = same_game(record.facts, logged.get("facts") or {})
            if off:
                state["why"], state["turn"] = f"turn {record.turn}: {off}", record.turn

    def check(play: bool) -> str | None:
        if state["why"] or not play:          # a side call is made after the next turn's reading
            return state["why"]
        data = getattr(tap.adapter, "_observe_data", None)     # the facts of the turn being asked about
        logged = by_turn.get(tracker.turn) if tracker.turn is not None else None
        if data is not None and logged is not None and tracker.turn <= turn:
            off = same_game(data, logged.get("facts") or {})
            return f"turn {tracker.turn}: {off}" if off else None
        return None

    model = LoggedModel({t: r for t, r in by_turn.items() if t >= first}, tracker, config.run.base_seed + 1,
                        first=first, live_from=turn if live is not None else turn + window, live=live,
                        live_seed=live_seed, check=check)
    make = dp.adapter_factory(config, factory)

    def adapter():
        a = make()
        tap.attach(a)
        return a

    out = resume_run(config, adapter, model, read_checkpoint(start.checkpoint), budget_turns=turn - start.turn - 1 + window,
                     check_model=False, report=lambda line: None, on_turn=compare, observer=tracker,
                     should_stop=lambda: bool(state["why"]) or bool(should_stop and should_stop()),
                     tags={"continue": {"trial": dp.rel_trial(trial), "turn": turn, "window": window}, **dict(tags or {})},
                     restore=restore)
    end = out.trials[0].end_reason if out.trials else "stopped"
    return Played(Path(out.run_dir) / "trial_1", start, end, model.diverged or state["why"], model.live_calls)


# --------------------------------------------------------------------------------------
# Fidelity: the prompt at T against the logged one
# --------------------------------------------------------------------------------------

_SENTENCE = re.compile(r"(?<=[.!?:;])\s+|\s+(?=\[)")


def sections(record: Mapping[str, Any]) -> dict[str, str]:
    """Name -> text of each part of a logged prompt (``extra.prompt_sections``, in characters)."""
    return {s["name"]: record["prompt"][s["start"]:s["end"]] for s in record["extra"].get("prompt_sections") or []}


@dataclass
class Difference:
    section: str
    old: str
    """What only the logged prompt says ("" when nothing was taken out)."""
    new: str
    """What only today's prompt says."""
    cause: str | None = None
    """A name of ``DIFFERENCES``, or None: unexplained."""

    def to_json(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def _hunks(old: Sequence[str], new: Sequence[str]) -> Iterable[tuple[list[str], list[str]]]:
    import difflib
    for op, a, b, c, d in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if op != "equal":
            yield list(old[a:b]), list(new[c:d])


def prompt_differences(logged: Mapping[str, Any], now: Mapping[str, Any]) -> list[Difference]:
    """Every difference between two records' prompts: by section, then line, then (where as many lines stand against
    each other) sentence."""
    a, b = sections(logged), sections(now)
    out: list[Difference] = []
    for name in list(a) + [n for n in b if n not in a]:
        if name not in a or name not in b:
            out.append(Difference(name, a.get(name, ""), b.get(name, "")))
            continue
        moved = sorted(a[name].splitlines()) == sorted(b[name].splitlines())
        for old, new in _hunks(a[name].splitlines(), b[name].splitlines()):
            if moved:
                out.append(Difference(name, "\n".join(old), "\n".join(new), "order"))
            elif len(old) == len(new):
                for x, y in zip(old, new):
                    out += [Difference(name, " ".join(p), " ".join(q))
                            for p, q in _hunks(_SENTENCE.split(x), _SENTENCE.split(y))]
            else:
                out.append(Difference(name, "\n".join(old), "\n".join(new)))
    return out
