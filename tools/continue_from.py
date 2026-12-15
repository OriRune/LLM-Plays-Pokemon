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


def same_pick(messages: Any, menu: Mapping[str, Any]) -> str:
    """The logged answer to a goal menu, for the menu asked now: the options come from the prompt and may stand under
    other letters (or be gone) where today's texts differ, so the pick is given by what it chose; a goal no longer
    offered is written as the model's own. An answer the log could not use is given back as it was."""
    picked = (menu.get("menu") or {}).get(menu.get("pick"))
    if picked is None:
        return menu["raw"]
    content = messages[-1]["content"]
    text = content if isinstance(content, str) else "\n".join(c.get("text", "") for c in content)
    options = re.findall(r"^\(([a-z])\) (.*)$", text.split("## Pick one")[-1], re.M)
    if picked == "keep":
        return json.dumps({"pick": options[0][0]})
    for letter, goal in options[1:-1]:
        if goal == menu["text"]:
            return json.dumps({"pick": letter})
    return json.dumps({"pick": options[-1][0], "own": menu["text"]})


class LoggedModel:
    """The logged answers of the turns before ``live_from``, each in its own place (by the loop's seed), then
    ``live``. ``live_seed(turn, seed)`` gives the seed the live client is asked with (default: the loop's own)."""

    def __init__(self, by_turn: Mapping[int, Mapping[str, Any]], tracker: dp.TurnTracker, trial_seed: int, *,
                 first: int, live_from: int, live: Any = None, live_seed: Callable[[int, int], int] | None = None,
                 check: Callable[[bool], str | None] = lambda play: None, hand_over: Callable[[], None] = lambda: None):
        from harness.core.loop import call_seed
        self.by_turn, self.tracker, self.trial_seed = by_turn, tracker, trial_seed
        self.first, self.live_from, self.live = first, live_from, live
        self.live_seed = live_seed or (lambda turn, seed: seed)
        self.check, self.hand_over = check, hand_over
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
                self.hand_over()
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
        text = same_pick(messages, found[3]) if found[1] == "goal_menu" and found[2] is not None else found[2]
        return _answer(text, found[3])


class CannedLive:
    """A live client that gives the logged replies of the turns from T on: it is handed over to as a model is, and what
    today's loop asks that the log does not hold (a notice on another turn) is a failed side call, counted."""

    def __init__(self, by_turn: Mapping[int, Mapping[str, Any]], trial_seed: int):
        from harness.core.loop import call_seed
        self.answers: dict[int, tuple[str, str | None, Mapping[str, Any]]] = {}
        self.plays = set()
        for t, r in by_turn.items():
            self.answers.update(side_calls(r))
            tries = [(a.get("raw"), a) for a in r.get("attempts") or []] + [(r.get("reply_raw"), r)]
            self.plays |= {call_seed(trial_seed, t, i) for i in (0, 1)}
            self.answers.update({call_seed(trial_seed, t, i): ("play", text, a) for i, (text, a) in enumerate(tries[:2])})
        self.unknown = 0

    def complete(self, messages, *, seed=None, **kw):
        from harness.core.model_client import ModelError
        if seed not in self.answers:
            if seed in self.plays:
                raise Diverged("a reply the log's code took was refused now")
            self.unknown += 1
            raise ModelError("config", "not in the log")
        kind, text, a = self.answers[seed]
        return _answer(same_pick(messages, a) if kind == "goal_menu" and text is not None else text, a)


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


BOULDER_FINGERPRINT = "9b268b2"
"""WP7.76 #13: from this commit on the stuck detector's fingerprint holds the boulders' tiles."""
CHANGED_STATE = "58a942c"
"""WP8.59: from this commit on it also holds what an action changed for good (experience, bag, species owned), and
round trips to different places are no repeat."""


def log_commit(trial: Path) -> str | None:
    try:
        run = json.loads((Path(trial).parent / "run.json").read_text(encoding="utf-8"))
        return (run.get("provenance") or {}).get("harness_git_commit")
    except (OSError, ValueError):
        return None


def logged_before(trial: Path, change: str) -> bool:
    """The log's code is older than commit ``change``."""
    import subprocess
    commit = log_commit(trial)
    if not commit:
        return False
    return subprocess.run(["git", "merge-base", "--is-ancestor", change, commit], cwd=ROOT,
                          capture_output=True).returncode == 1


class Fingerprints:
    """The detector is fed the fingerprints of the log's code up to T, or it would give its notices on other turns
    than the log did (four cuts on Victory Road left their log that way), and today's from then on. ``hand_over``
    rewrites what the detector holds of the replayed turns in today's form, so a place met before T still counts as
    met; a turn from before the checkpoint keeps the old form."""

    def __init__(self, boulders: bool, changed: bool):
        """``boulders``, ``changed``: the log's code lacked ``BOULDER_FINGERPRINT``, ``CHANGED_STATE``."""
        self.no_boulders, self.no_changed = boulders, changed
        self.old = boulders or changed
        self.given: list[tuple[str, str]] = []

    def attach_detector(self, detector: Any) -> None:
        if self.no_changed and detector is not None:
            detector._repeats = lambda digest: sum(1 for d, _ in detector._window if d == digest)

    def attach(self, adapter: Any) -> None:
        if not self.old or not hasattr(adapter, "executor"):
            return
        from harness.gen3.actions import frame_fingerprint
        today = adapter.fingerprint

        def fingerprint() -> str:
            new = today()
            if not self.old:
                return new
            old = frame_fingerprint(adapter.executor.facts()[0], adapter.bridge) if self.no_boulders else new
            if self.no_changed:
                old = re.sub(r"\|c:[^|]*", "", old)
            self.given.append((old, new))
            return self.given[-1][0]

        adapter.fingerprint = fingerprint

    def hand_over(self, detector: Any) -> None:
        if not self.old or detector is None:
            return
        from harness.core.stuck import _digest
        self.old = False
        detector.__dict__.pop("_repeats", None)
        pairs = [(_digest(a), _digest(b)) for a, b in self.given]
        before = [(None, None), *pairs]

        def today(digest: Any, pair: tuple[Any, Any]) -> Any:
            return pair[1] if digest is not None and digest == pair[0] else digest

        for name in ("_window", "_stretch"):
            kept = getattr(detector, name)
            n = min(len(kept), len(pairs))
            for i in range(1, n + 1):
                entry = list(kept[-i])
                entry[0] = today(entry[0], pairs[-i])
                if len(entry) > 3:
                    entry[3] = today(entry[3], before[-i - 1])      # the situation the actions were sent from
                kept[-i] = tuple(entry)
        if pairs:
            detector._last_digest = today(detector._last_digest, pairs[-1])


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


def give_progress(adapter: Any, trial: Path, start: "Start") -> None:
    """A checkpoint saved before WP8.60 has no record of what the player opened with boulders: put in the one rebuilt
    from the log up to that turn (``tools/progress_from_log.py build``), if there is one for it. What is played from
    there to T is recorded as it happens."""
    from progress_from_log import record_for
    side = Path(str(start.checkpoint) + ".adapter.json")
    if not hasattr(adapter, "progress") or (side.is_file() and "progress" in json.loads(side.read_text(encoding="utf-8"))):
        return
    record = record_for(trial, start.turn)
    if record is not None:
        adapter.progress.load_json(record)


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
    put_back = None
    if start.how != "own":
        before = [TurnRecord.from_json(by_turn[t]) for t in sorted(by_turn) if t <= start.turn]
        put_back = restorer(start.checkpoint, before, recent=start.how == "logged")
    prints, loops = Fingerprints(logged_before(trial, BOULDER_FINGERPRINT), logged_before(trial, CHANGED_STATE)), []

    def restore(loop: Any) -> None:
        loops.append(loop)
        if put_back is not None:
            put_back(loop)
        give_progress(loop.adapter, trial, start)
        prints.attach_detector(loop.detector)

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
                        live_seed=live_seed, check=check,
                        hand_over=lambda: prints.hand_over(loops[0].detector if loops else None))
    make = dp.adapter_factory(config, factory)

    def adapter():
        a = make()
        tap.attach(a)
        prints.attach(a)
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

_SENTENCE = re.compile(r"(?<=[.!?;])\s+|\s+(?=\[)")

def _numbers(old: str, new: str) -> bool:
    """The same words with other numbers."""
    return bool(old) and re.sub(r"\d+", "0", old) == re.sub(r"\d+", "0", new)


def _opened(old: str, new: str) -> bool:
    """Two readings of one map row ("y9: blocked x13-17;") that differ only in tiles blocked then and open now."""
    def tiles(text: str) -> dict[int, str] | None:
        out: dict[int, str] = {}
        for part in re.sub(r"^y\d+:", "", text).split(";"):
            if part.strip():
                m = re.fullmatch(r"\s*(blocked|open) x([\d, x-]+)", part)
                if m is None:
                    return None
                for run in re.findall(r"(\d+)(?:-(\d+))?", m[2]):
                    out.update({x: m[1] for x in range(int(run[0]), int(run[1] or run[0]) + 1)})
        return out
    was, now = tiles(old), tiles(new)
    return bool(was) and now is not None and was.keys() == now.keys() and was != now \
        and all(now[x] == "open" for x in was if was[x] != now[x])


def _reason(old: str, new: str) -> bool:
    """The same refused walk with another reason after "from here:" (and so another count of the same answer)."""
    cut = re.compile(r"(no way to .{1,80}? (?:was found|is known) from (?:here|\(\d+,\d+\))): ", re.I)
    was, now = cut.search(old), cut.search(new)
    return was is not None and now is not None and old[:was.end()] == new[:now.end()]


def _places(text: str) -> list[str]:
    """The place names of an "and N more: ..." list, after a place listed with its exits before it."""
    head, _, rest = text.partition(" more: ")
    return re.findall(r"^(.*?) \(.*; and \d+$", head) + rest.split(", ")


_UNSEEABLE = r"Not seen yet: how far this place goes to the \w+(?: \([^()]*\))?\.\n?"


def _unseeable(old: str, new: str) -> bool:
    """The line of a side nobody can see is gone; the places after it, in one hunk with it, differ as ``place_count``
    and ``walk_line`` say."""
    rest = re.sub("^" + _UNSEEABLE, "", old)
    walk = re.compile(r"You can walk by yourself .*", re.S)
    rest, now = walk.sub("", rest), walk.sub("", new)
    return rest != old and (not rest and not new or _numbers(rest, now) or _same_places(rest, now))


def _same_places(old: str, new: str) -> bool:
    """Two "Other places you have been" lines that name the same places in the same order, Route 23 by parts in the old
    one (``route23_listed``); the later places move up into the room that leaves, so the last names may differ."""
    def names(text: str) -> list[str]:
        head, _, places = text.partition("not used yet: ")
        found = re.split(r"; |, ", re.sub(r"and \d+ more[:.]", "", re.sub(r" \((?:[^()]|\([^()]*\))*\)(?=;)", "", places)))
        out = [" ".join(x.split()) for x in found if x.strip()]
        return [x for i, x in enumerate(out) if x != "Route 23" or "Route 23" not in out[:i]]
    was, now = names(old), names(new)
    n = min(len(was), len(now)) - 1
    return "Route 23 (" in old and n > 5 and was[:n] == now[:n]


def _been_there(old: str, new: str) -> bool:
    """Parts no used way reaches are said to have been walked before; a boulder's new tile may be told after them."""
    said = re.sub(r"\n?The boulder you last saw at \(\d+,\d+\) is at \(\d+,\d+\) now\.", "", new)
    plain = re.sub(r" now, though you have been there", "", said)
    return plain != said and (plain == old or "the ground here has changed since" in old and _numbers(old, plain))


_WENT_BACK = r"(?:While you were away, [^.]*\. ?|The boulders have gone back [^.]*\. ?)+"
"""What leaving a place undid (WP7.77)."""


def _went_back(old: str, new: str) -> bool:
    """The same line but for what leaving undid (and the stairs sentence, as ``stairs_back``)."""
    def plain(text: str) -> str:
        return " ".join(re.sub(r"(You are standing on stairs or an entrance that leads back to .*?)(?:: step off it, .*?\)\."
                               r"|\. Standing on it does nothing; .*? back there\.)", r"\1.", text).split())
    cut = re.sub(_WENT_BACK, "", new)
    return cut != new and plain(cut) == plain(old)


def _left_here(old: str, new: str) -> bool:
    """The target line with what is left in the place (``lefthere.LeftHere.words``, WP7.79), in place of another place's
    or before it; or the untried list with it, where "Elsewhere, nearest first" may not be given."""
    if new.startswith("Left here: "):
        head, found, rest = new.partition(" Apart from that, n")
        return old in ("", "N" + rest) or _walk_through(old, "N" + rest) if found else \
            not old or old.startswith(("Nothing left here", "Part of the "))
    said = re.sub(r"(?:^|(?<=\.) )(?:The floor switch(?:es)? at |\(\d)[^\n]*?\.(?= |$)", "", new).strip()
    return said != new and said in (old, re.sub(r" ?Elsewhere, (?:nearest first|no way there known yet).*", "", old).strip())


def _walk_through(old: str, new: str) -> bool:
    """The same text but for "walk_to goes through" after the press of an exit mat or side stairs."""
    return old != new and re.sub(r" \(walk_to goes through\)|; walk_to goes through", "", new) == old


_BOULDERS_NOW = r"\(You last saw the boulders? of this place on .*\)"
"""The line after the memory entries of WP7.80."""

_EVENT = r"- \d+ turns? ago, .*"
"""A line of "What has happened in the game"."""


def _field_scenes(old: str, new: str) -> bool:
    """The list of events without the scenes of Strength and Flash: such a line gone, others moved up into the room, the
    count of those not shown, and the quotes, whose room is shared out anew. No other event may leave the list: that is
    unexplained. The comparison cuts between sentences, so a piece may be a heading or a quote alone."""
    count = re.compile(r"\(\d+ other events? (?:is|are) not shown\.\)")
    event = re.compile(r"(- \d+ turns? ago, .*?)(?: (\".*))?")
    scene = re.compile(r".*(?:use STRENGTH\?|used (?:STRENGTH|FLASH)!|STRENGTH made it possible).*")

    def read(text: str) -> tuple[dict[str, str], list[str]]:
        heads, words = {}, []
        for line in text.splitlines():
            m = event.fullmatch(line)
            if m:
                heads[m[1]] = m[2] or ""
            elif not count.fullmatch(line):
                words.append(line)
        return heads, words
    (was, said), (now, says) = read(old), read(new)
    if any(not (h.endswith(": a scene played.") and (not q or scene.fullmatch(q))) for h, q in was.items() if h not in now):
        return False
    quote = lambda x: x.endswith('"')  # noqa: E731
    return old != new and all(scene.fullmatch(x) or x.startswith('"') and quote(x) for x in said) and all(map(quote, says))


def _exit_words(old: str, new: str) -> bool:
    """One line in which two or three of these changed at once: "walk_to goes through" (WP7.79), "leaving that way has put
    moved boulders back" (WP7.77), Route 23 without the name of a part (WP7.64)."""
    def plain(text: str) -> str:
        text = re.sub(r" \(walk_to goes through\)|; walk_to goes through|; leaving that way has [^;]*\(last [^()]*\)", "", text)
        return re.sub(r"Route 23 \([a-z-]+ part\)", "Route 23", text)
    return old != new and plain(old) == plain(new)


def _checked_kinds(old: str, new: str) -> bool:
    """An untried list whose "N things not checked" counted rocks, trees or boulders: that place, or that sentence, is
    gone or counts fewer, and later places move up into the room."""
    things = re.compile(r"\b(\d+) things? not checked")
    was, now = things.findall(old), things.findall(new)
    return ("Elsewhere" in old or "cannot be reached from where you are" in old) and bool(was) \
        and sum(map(int, now)) < sum(map(int, was))


_SEA_PLACES = r"Route (?:6|14|15|16|17|18)|Vermilion City|Treasure Beach"
_RIDE = r"(?:\d+ steps from here(?: to \(\d+,\d+\))?|no way found from here)"


def _sea(text: str) -> str:
    """``text`` without the names of the parts of the places where WP7.82 took away a part nothing leads to."""
    text = re.sub(rf"({_SEA_PLACES}) \((?:[a-z-]+ part|part around \(\d+,\d+\))\)", r"\1", text)
    text = re.sub(rf" ?(?:{_SEA_PLACES}) has (?:another part|other parts), [^.]*\.", "", text)
    return re.sub(r", in the [a-z-]+ part(?=:)", "", text)


def _sea_parts(old: str, new: str) -> bool:
    """The same text but for those names; or the sentence on the parts of such a place is gone or counts one fewer."""
    if re.match(r"This place is \d+ parts with no walk between them", old):
        return not new or new.startswith(("This place is ", "Not seen yet"))
    return old != new and _sea(old) == _sea(new) and (_sea(old) != old or _sea(new) != new)


def _sea_list(old: str, new: str) -> bool:
    """The "Other places you have been" line (or one sentence of it) with a part nothing leads to left out, and the later
    places moved up into the room."""
    part = r"(?:[a-z-]+ part|part around \(\d+,\d+\))"
    if not new:
        return re.fullmatch(rf"(?:{_SEA_PLACES}) \({part}: none; not reached by any way you have used\);", old) is not None

    def names(text: str) -> list[str]:
        return [n.strip() for n in re.findall(rf"[A-Z][^();,:]*(?:\({part})?", text)]
    gone = [n for n in names(old) if n not in names(new)]
    return old.startswith(("Other places you have been", "and ")) and ("more: " in old or "not used yet" in old) \
        and any(re.match(_SEA_PLACES, n) for n in gone) and all(re.match(_SEA_PLACES, n) for n in gone[:-2])


def _sea_edges(old: str, new: str) -> bool:
    """The lines of a place's exits without the edges only such ground holds, without the parts' names, and with as many
    later ones moved up into the room."""
    plain = [[re.sub(r" \(walk_to goes through\)", "", _sea(x)) for x in text.splitlines()] for text in (old, new)]
    more = re.compile(r"- and \d+ more further away")
    gone = [x for x in plain[0] if x not in plain[1] and not more.fullmatch(x)]
    come = [x for x in plain[1] if x not in plain[0] and not more.fullmatch(x)]
    return bool(gone) and len(come) <= len(gone) and all(
        re.fullmatch(r"- \w+ edge at [^:]*: not used yet; no way found from here", x) for x in gone)


def _ride_steps(old: str, new: str) -> bool:
    """The same line but for how far something on the slope is, counted in presses of a ride, or that no ride stops there."""
    def plain(text: str) -> str:
        return re.sub(r"[ .;]+(?=[).]|$)", "", re.sub(rf";? ?{_RIDE};?", "", _sea(text)))
    return old != new and plain(old) == plain(new) and re.search(_RIDE, new) is not None


_SIDE_LIST = r"(?:the )?(?:north|south|west|east)(?:(?:, | and )(?:north|south|west|east))*"


def _less_left(old: str, new: str) -> bool:
    """The "Elsewhere" list of the untried text without what WP7.83 says no more: a place whose only thing left was a side
    nobody can stop in view of, or that lies past a stop that turns everybody back (the S.S. Anne); fewer sides, or the
    biker on Cycling Road's slope, of a place that stays. Later places move up and the count of the others is lower."""
    head = r"^Elsewhere, (?:nearest first|no way there known yet \(latest visited first\)): "        # or a piece of the list

    def read(text: str) -> tuple[list[tuple[str, str]], int]:
        more = re.search(r"(?:; |^)and (\d+) more places?\.$", text)
        body = re.sub(head, "", text[:more.start()] if more else text.rstrip(".;"))
        found = [x.removeprefix("in ").partition(": ") for x in re.split(r"; (?=in )", body)]
        return [(re.sub(r" \((?:through \d+ exits?|no way there known yet|not reached by any way you have used)\)", "", a), b)
                for a, _, b in found if a], int(more[1]) if more else 0

    def plain(place: str, left: str) -> str:
        left = re.sub(rf"(?:^|, ){_SIDE_LIST} not seen$", "", left)
        return re.sub(r"^1 person not talked to(?:, |$)", "", left) if place.startswith("Route 17") else left
    side = re.compile(r"^How far this place goes to [^.]* not been seen\. ")
    here = [(m[0].strip() if (m := side.match(x)) else "") for x in (old, new)]
    old, new = side.sub("", old), side.sub("", new)
    if here[0] != here[1] and not _fewer_sides(*here):
        return False
    if not all(re.match(rf"(?:{head}|in [A-Z])", x) for x in (old, new) if x) or not old:
        return False
    (was, n), (now, k) = read(old), read(new) if new else ([], 0)
    after = dict(now)
    for place, left in was:
        if place in after:
            if plain(place, left) != plain(place, after[place]):
                return False
        elif plain(place, left) and not place.startswith("S.S. Anne"):
            return False
    return was != now and (n > k or not n)


def _fewer_sides(old: str, new: str) -> bool:
    """A sentence on the sides of this place not seen yet that is gone, or names fewer of them."""
    line = re.compile(rf"(?:Not seen yet: how|How) far this place goes to ({_SIDE_LIST})(?: \([^()]*\)| has not been seen)?\.")
    was, now = line.fullmatch(old), line.fullmatch(new)
    sides = lambda m: set(re.findall("north|south|west|east", m[1]))  # noqa: E731
    return was is not None and (not new or (now is not None and sides(now) < sides(was)))


DIFFERENCES: tuple[tuple[str, str, Any, str], ...] = (
    ("shut_goal", "goals|side_goals", (r"", r"\s*\(The way to .* was stopped at \(\d+,\d+\).*\)"),
     "WP7.83 item 103: a goal that names a place past a stop that turns everybody back says what stopped the player"),
    ("less_left", "nudge|notice", _less_left,
     "WP7.83 items 103 to 105: places past such a stop, sides no tile one can stop on shows and sides with nothing on "
     "them are not listed among what is left elsewhere"),
    ("blank_side", "explored|nudge|notice", _fewer_sides,
     "WP7.83 item 105: a side of walls only is not listed once all there is in the place was seen"),
    ("ride_person", "explored", (r".*Route 17 \(none; 1 person not talked to\);.*", r".*Route 17 \(none\);.*"),
     "WP7.83 item 104: the slope tiles an older version saved as reached are no ground to stand on"),
    ("act_start", "history|feedback", lambda old, new: old != new and old.replace(", where you started", "") == new,
     "WP7.83 item 106: \"where you started\" is said of the tile the act began on only"),
    ("sealed_parts", ".*", _sea_parts,
     "WP7.82 item 95: ground that nothing leads to is no part of a place, and a place with one part left has no part name"),
    ("sealed_list", "explored", _sea_list,
     "WP7.82 item 95, as sealed_parts: such a part is not listed among the other places, and later ones move up"),
    ("sealed_edges", "explored", _sea_edges, "WP7.82 item 95: a map edge only such ground holds is no way out"),
    ("sealed_tile", "history|feedback",
     (r"\(\d+,\d+\) is in the [a-z-]+ part of this place: no way you have used reaches the [a-z-]+ part\.", r""),
     "WP7.82 item 95, as sealed_parts"),
    ("sealed_count", "nudge|notice", lambda old, new: (not new and re.fullmatch(
        r"\d+ exits? not tried yet here cannot be reached from where you are\.", old) is not None)
     or (re.fullmatch(r"and \d+ more places?\.", old) is not None and re.sub(r"\d+", "", old) == re.sub(r"\d+", "", new)),
     "WP7.82 item 95: such edges and parts are not counted among what is left to try; nor what WP7.83 leaves out "
     "(less_left)"),
    ("sealed_walk_line", "explored", (r"You can walk by yourself with \{\"go_to\".* to any tile of this place a walk reaches\.",
                                      r"You can walk by yourself to any place named here with .*"),
     "WP7.82 item 95: with no ground left that no walk reaches, the line is the plain one"),
    ("ride_steps", "explored|place_notes|goals|side_goals", _ride_steps,
     "WP7.82 item 94: with Surf usable too, the steps on Cycling Road's slope count the presses of a ride (WP7.63)"),
    ("no_surf_there", "history|feedback", (r".*(?:face it and press A to Surf|went between them some other way).*",
                                           r"(?!.*(?:press A to Surf|some other way)).*"),
     "WP7.82 items 94 and 95: Surf is not offered on Cycling Road's water, nor Fly to ground only seen from elsewhere"),
    ("no_surf_said", "history|feedback", (r"", r"Surf cannot be started on this water\."),
     "WP7.82 item 94: the water of Cycling Road is told as it is"),
    ("ride_target", "explored", (r"The \w+ side of this place has not been seen: .*", r"Nothing left here\. In .*"),
     "WP7.82 item 94, as ride_steps: a side no ride stops in view of is not named on Cycling Road"),
    ("sea_target", "explored", (r"(?:Nothing left here\. )?In (?:Route 1[78]|Vermilion City).*: the \w+ side has not "
                                r"been seen\.", r"(?:Nothing left here\. )?In .*"),
     "WP7.82 items 94 and 95, WP7.83 item 104: a side only ground nothing leads to would show is not named from elsewhere"),
    ("same_sign_again", "history|feedback", (r".*and the text is still going\..*", r".*the same text is open again: .*"),
     "WP7.82 item 96: a sign the slope rolls the bicycle into again is paged once"),
    ("slope_sign", "explored|history|feedback|map", (r".*(?:Press A while facing it to read it|A reads it).*",
                                                     r".*so A does not reach it from this side.*"),
     "WP7.82 item 97: the slope turns the bicycle down before A reaches a sign beside it"),
    ("two_battles", "history|feedback", (r".*left the battle and .* came out.*", r".*another battle started.*"),
     "WP7.82 item 99: a wild battle met while rolling on from another is a battle of its own"),
    ("itemfinder", "history|feedback", (r"", r"The Itemfinder dinged \d+ times.*"),
     "WP7.82 item 98: the Itemfinder's dings and its arrow are told"),
    ("looked_at", "history|feedback", (r".*[Aa] dialog opened.*",
                                       r".*[Aa] dialog opened from looking at the tile \(\d+,\d+\), where no person stands.*"),
     "WP7.82: a dialog opened by looking at a tile says so"),
    ("past_mat", "history|feedback", (r".*no tile next to it can be reached from here.*",
                                      r".*it is past the (?:exit mat|stairs) you stand on: press \w+ to go out.*"),
     "WP7.82: the tile past the mat underfoot is the way out"),
    ("journey_repeats", "nudge|notice", (r".*go to .*\(?\d+ times\)?.*", r".*"),
     "WP7.82: the legs of one go_to journey are no repeats"),
    ("led_here", "history|feedback", (r"", r"In [^.]*, \(\d+,\d+\) is .* that leads here\."),
     "WP7.82 item 91: a refused walk_to to the coordinates of the way just come through names it"),
    ("boulders_now", "knowledge", (r"", _BOULDERS_NOW),
     "WP7.80 item 77: entries that give a boulder of this place a tile are followed by where the boulders were last seen"),
    ("field_scenes", "events", _field_scenes,
     "WP7.80 item 85: a scene that only put Strength or Flash in use is no event, so older events are listed again"),
    ("checked_kinds", "explored|nudge|notice", _checked_kinds,
     "WP7.80 item 78: rocks, trees and boulders of a kind checked before are not counted as things not checked"),
    ("closes_together", "history|feedback",
     (r"(?:(.* |)[Nn]o way to .* was found from here: someone or something standing on the way blocks it\..*|"
      r".*no way on was found from \(\d+,\d+\)\.(?: .*)?)",
      r".*(?:the way opens when all of these are gone: |no way on was found from \(\d+,\d+\): ).*"),
     "WP7.80 items 79 and 81: what closes a way together, and who stands where a go_to stopped, is named"),
    ("used_exit", "history|feedback",
     (r".*No way to .* is known from here: .*", r".*(?:No way was found from here to the .*, toward |"
      r": the known way (?:to .* leaves|there goes by) ).*"),
     "WP7.80 items 82 and 87: a go_to that finds no way names the used exit and what closes the walk to it"),
    ("shore", "history|feedback",
     (r".*(?:could not move|was blocked|The tile at \(\d+,\d+\) is blocked).*", r".* goes on over the water at \(\d+,\d+\)\..*"),
     "WP7.80 item 83: a go_to whose way goes on over the water stops at the shore and names the water tile"),
    ("part_clause", "history|feedback",
     (r"", r"\(\d+,\d+\) is in the .* part of this place: no way you have used reaches the .* part(?: now, .*)?\."),
     "WP7.80 item 84: the part a tile is in is also said from ground in no part"),
    ("who_stepped", "history|feedback",
     (r"(?:Nothing to interact with: the tile in front of you, \(\d+,\d+\), is .*)?",
      r".*(?:has only just stepped onto it from|was on it and had stepped off before A was pressed).*"),
     "WP7.80 item 81: an A that met someone walking says where they went"),
    ("walk_through", "explored|nudge", _walk_through,
     "WP7.79 item 76: an exit mat or side stairs say that a walk_to them goes through"),
    ("walk_rule", "rules", lambda old, new: "it is a door, stairs or an exit mat, you go" in new
     and new.replace("it is a door, stairs or an exit mat, you go", "it is a door or stairs, you go") == old,
     "WP7.79 item 76: the rules name exit mats among what a walk_to goes through"),
    ("left_here", "explored|nudge", _left_here,
     "WP7.79 item 75: a floor switch not pressed and ground closed again are named before another place"),
    ("status_notice", "history|feedback|knowledge_notice",
     (r"(?:\"[^\"]*\" was|Your place note was) not kept: it repeats what you are shown every turn\.(?: The old entry .*)?",
      r"(?:(?:\"[^\"]*\" was|Your place note was) not kept: it only says how things stand right now, .*)?"),
     "WP8.61: a refused copy of the status is told in true words, and a write that is no such copy is kept"),
    ("lesson_kept", "knowledge|guesses|knowledge_names|place_notes", (r"", r"(?:- |\d+\. ).*"),
     "WP8.61: what happened or was learned is no longer refused, so the memory holds an entry the log's refused"),
    ("strength_fact", "facts", (r"", r"Strength: (?:not )?in use .*"),
     "WP7.77: a map with a boulder says whether Strength is in use"),
    ("place_notes_what", "place_notes", (r"(?:\s*\((?:Here in|In) .*\))?", r"\s*\((?:Here in|In) .*\)"),
     "WP8.59: a place note that names coordinates gets the line of what is there now, as goals do"),
    ("exit_words", "explored", _exit_words, "WP7.79 item 76, WP7.77 and WP7.64 in one line about an exit"),
    ("leaving_undoes", "explored",
     lambda old, new: old != new and re.sub(r"; leaving that way has [^;]*\(last [^()]*\)", "", new) == old,
     "WP7.77: an exit says that leaving by it put moved boulders back"),
    ("went_back", "history|feedback", _went_back,
     "WP7.77: coming back to a place says what leaving it undid"),
    ("been_there", "explored", _been_there,
     "WP7.77: the ground walked is kept through boulder pushes, so a part no way reaches now is said to have been "
     "walked (and the turn it was last joined is a later one)"),
    ("unseeable", "explored", _unseeable,
     "WP7.78 item 71: a side where no map connects and whose end no ground shows is not listed"),
    ("push_frees", "history|feedback",
     (r"you checked it, and it showed \".*\"\.(?: The same answer as the last .*)?", r"Strength is in use: .* pushes it\."),
     "WP7.77: a refused walk names the push that moves the boulder in its way"),
    # name, sections, what only the log says and what only today's prompt says (full matches, or a test of the two),
    # the harness change
    ("stairs_back", "history|feedback",
     (r"You are standing on stairs or an entrance that leads back to .*: step off it, .*",
      r"You are standing on stairs or an entrance that leads back to .*\. Standing on it does nothing; .*"),
     "WP7.75 #20: arriving on stairs no longer ends in an instruction to walk back"),
    ("just_left", "history|feedback",
     (r"(?:Result: )?(.*), the place you just left\.( You are standing on stairs .*)?",
      r"(?:Result: )?(.*)\.( You are standing on stairs .*)?"),
     "WP7.74: parts read a pushed boulder at its live tile, so the part left can have another name than the part "
     "entered one act later, and \"the place you just left\" (kept by map and part) is not said"),
    ("walk_line", "explored",
     (r"You can walk by yourself to any place named here with .*",
      r"You can walk by yourself with .* to any place named here that a way you have used reaches, .*"),
     "WP8.58: the walk line says go_to follows ways already used, where a named part is not reached"),
    ("two_battles", "history|feedback", (r"Foe .* left the battle and foe .* came out \(HP \d+%\)\.", r""),
     "WP7.75 #14: an escape and a new battle in one act are no longer told as a change of foe"),
    ("place_count", "explored", lambda old, new: old.startswith("and ") and _numbers(old, new),
     "WP7.74: fast water closes Surf starts, so Seafoam Islands - B3F is three parts and not two (one more place)"),
    ("changed_ground", "explored",
     (r"no way you have used reaches the .* part now; you have walked there, and until .*",
      r"no way you have used reaches the .* part;"),
     "WP7.74: parts read a pushed boulder at its live tile, so each push is another ground and the four grounds kept "
     "per map (MAX_REGIONS) no longer reach back to the one with the barrier open"),
    ("changed_when", "explored",
     lambda old, new: "a walk joined it to this part: the ground here has changed since" in old and _numbers(old, new),
     "WP7.74, as changed_ground: the ground remembered as joined is an older one"),
    ("one_sign", "nudge|explored", lambda old, new: "1 sign not read" in old
     and re.sub(r"the sign at \(\d+,\d+\) not read", "1 sign not read", new) == old,
     "WP7.74 B15: another place's one unread sign is named with its tile"),
    ("goal_place", "goals|side_goals|set_aside", (r"\[in [^;]*;", r"\[in [^;]*;"),
     "WP7.76 #12: a place written without its \" - \" (\"Victory Road 3F\") is taken as the goal's place"),
    ("goal_note", "goals|side_goals", (r"\s*\((?:Here in|In) .*\)", r"\s*\((?:Here in|In) .*\)"),
     "WP7.76 #12: the note under such a goal speaks of that place"),
    ("asked_ended", "asked", (r"## What the game last asked of you.*You were given Berry Pouch, which is still in your bag\.\s*", r""),
     "WP8.57: a request that handed over a key item it does not name lapses"),
    ("pokedex_counts", "facts", (r"Has Pokédex: yes", r"Has Pokédex: yes \(owned \d+ kinds, seen \d+\)"),
     "WP7.66: the facts give the Pokédex counts"),
    ("coins", "facts", lambda old, new: old != new and re.sub(r" \(holds \d+ coins\)", "", new) == old,
     "WP2.28: the Coin Case's coins are in the facts"),
    ("levels", "map", _opened,
     "WP7.70: tiles blocked only by their level are drawn from a walk over the whole map"),
    ("levels_wall", "map", (r"", r"Wall between: .*"),
     "WP7.70: a tile drawn open by that rule with no step to its neighbour is listed with the walls between"),
    ("boulder_moved", "explored", (r"", r"The boulder you last saw at \(\d+,\d+\) is at \(\d+,\d+\) now\."),
     "WP7.71: a boulder back on another tile is told"),
    ("boulder_strength", "history|feedback",
     (r"An object \(boulder\) is in the way at \(\d+,\d+\): face it and press A to check it\.",
      r"A boulder is in the way at \(\d+,\d+\): Strength is not in use here, .*"),
     "WP7.69: a boulder in the way says whether Strength is in use"),
    ("no_way_reason", "history|feedback", _reason,
     "WP7.67, WP7.71, WP7.73 and WP7.76 #28: a refused walk names what closes the way; its count of the same answer "
     "starts again with the new words"),
    ("ground_opened", "history|feedback", (r"", r"The ground changed here: .* (?:open|blocked) now\."),
     "WP7.65: ground that a floor switch opened is told"),
    ("box_still_open", "history|feedback",
     (r"(Result: .*), then nothing changed\.", r"(Result: .*), then [A-Z]+ did nothing, because a text box was still on the screen\."),
     "WP2.28: a press on a finished text box is told as such"),
    ("route23_parts", "explored",
     lambda old, new: "Route 23 (" in old and re.sub(r"Route 23 \((?:middle|south|north) part\)", "Route 23", old) == new,
     "WP7.64: ground joined by water to Surf over is one part, so Route 23 is no longer named by parts"),
    ("route23_listed", "explored", (r"(?:Other places you have been.*)?Route 23 \(middle part: none\); Route 23 \(south part: .*",
                                    r"(?:Other places you have been.*)?Route 23 \(none\);"),
     "WP7.64, as route23_parts"),
    ("route23_room", "explored", lambda old, new: old.startswith("and ") and "; and " in new
     and all(x == y for x, y in zip(_places(old)[:-1], _places(new)[:-1])),
     "WP7.64, as route23_parts: with one entry less before it, the next place is listed with its exits"),
)
"""Why today's prompt reads otherwise than the logged one. A difference that fits none of these (and is not only the
order of lines) is unexplained, and its cut is rejected. ``docs`` of each: the named package in AGENTS.md."""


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


def _selection(a: Mapping[str, str], b: Mapping[str, str]) -> bool:
    """Whether two prompts hold the same memory entries, some shown in full in one and by name only in the other: which
    are shown goes by their words in common with the rest of the prompt (``memory.match_entries``)."""
    full = [{y for y in x.get("knowledge", "").splitlines() if not re.fullmatch(_BOULDERS_NOW, y)} for x in (a, b)]
    names = [set(x.get("knowledge_names", "").splitlines()) for x in (a, b)]
    for i in (0, 1):
        only = sorted(line for line in full[i] - full[1 - i])
        listed = sorted(names[1 - i] - names[i])
        if len(only) != len(listed) or not all(line.startswith(name + ":") for line, name in zip(only, listed)):
            return False
    return full[0] != full[1]


def prompt_differences(logged: Mapping[str, Any], now: Mapping[str, Any]) -> list[Difference]:
    """Every difference between two records' prompts: by section, then line, then (where as many lines stand against
    each other) sentence."""
    a, b = sections(logged), sections(now)
    out: list[Difference] = []
    selection = _selection(a, b)
    for name in list(a) + [n for n in b if n not in a]:
        if name not in a or name not in b:
            out.append(Difference(name, a.get(name, ""), b.get(name, "")))
            continue
        moved = sorted(a[name].splitlines()) == sorted(b[name].splitlines())
        for old, new in _hunks(a[name].splitlines(), b[name].splitlines()):
            if selection and name in ("knowledge", "knowledge_names"):
                out.append(Difference(name, "\n".join(old), "\n".join(new), "selection"))
            elif moved:
                out.append(Difference(name, "\n".join(old), "\n".join(new), "order"))
            elif len(old) == len(new):
                for x, y in zip(old, new):
                    out += [Difference(name, " ".join(p), " ".join(q))
                            for p, q in _hunks(_SENTENCE.split(x), _SENTENCE.split(y))]
            else:
                out.append(Difference(name, "\n".join(old), "\n".join(new)))
    return out


def explain(differences: Sequence[Difference]) -> list[Difference]:
    """The differences with their ``cause`` filled in from ``DIFFERENCES``."""
    for d in differences:
        for name, where, test, _ in DIFFERENCES:
            if d.cause is None and re.fullmatch(where, d.section) and (
                    test(d.old, d.new) if callable(test)
                    else all(re.fullmatch(p, t, re.S) for p, t in zip(test, (d.old, d.new)))):
                d.cause = name
    return list(differences)


def compare_turn(source: Path, replay: Path, turn: int) -> dict[str, Any]:
    """Turn ``turn`` of the replay against the log: ``problems`` (each rejects the start), the differences of the
    prompt, and which of the two frames, facts and stuck statuses agree."""
    logged, now = read_turns(source, turn, turn)[turn], read_turns(replay, turn, turn)[turn]
    if not sections(logged):
        raise Diverged(f"turn {turn} was logged without prompt_sections (before WP8.35): its prompt cannot be compared")
    found = explain(prompt_differences(logged, now))
    frames = [Path(t) / "frames" / f"{turn:06d}.png" for t in (source, replay)]
    same_frame = None
    if all(f.is_file() for f in frames):
        from PIL import Image
        with Image.open(frames[1]) as image:
            same_frame = dp.ps.frame_matches(source, turn, image)
    stuck = [k for k, v in now["extra"]["stuck"].items() if logged["extra"]["stuck"].get(k) != v]
    off = same_game(now["facts"], logged["facts"])
    problems_ = [f"facts: {off}"] if off else []
    problems_ += ["the picture is another one"] if same_frame is False else []
    problems_ += [f"stuck status: {k} {logged['extra']['stuck'].get(k)} in the log, {now['extra']['stuck'][k]} now" for k in stuck]
    open_ = [d for d in found if d.cause is None]
    if open_:
        problems_.append(f"{len(open_)} unexplained difference(s) in {', '.join(sorted({d.section for d in open_}))}")
    return {"problems": problems_, "same_frame": same_frame, "same_prompt": logged["prompt"] == now["prompt"],
            "differences": [d.to_json() for d in found]}


def fidelity(trial: Path, turn: int, runs_dir: Path, *, rom: str | None = None,
             factory: Callable[[Any], Any] | None = None) -> dict[str, Any]:
    """The starts of ``turn`` tried in order until one rebuilds the logged prompt. ``admitted``, the ``start`` that did
    it, its ``compared`` turn, and the ``tries`` before it with the reason each was turned down."""
    config = continuation_config(dp.load_run_config(trial), dp.default_rom(rom), runs_dir)
    tries: list[dict[str, Any]] = []
    for start in starts(trial, turn, lead_for(config)):
        played = play_from(trial, turn, config, window=1, factory=factory, start=start)
        row = {"checkpoint": str(start.checkpoint.relative_to(trial)), "turn": start.turn, "how": start.how}
        compared = None if played.diverged else compare_turn(trial, played.trial, turn)
        why = [played.diverged] if played.diverged else compared["problems"]
        if not why:
            try:
                pressed = [k for k, v in cs.read_rows(played.trial)[-1]["vars"].items() if v]
            except FileNotFoundError:      # a fake game
                pressed = []
            return {"admitted": True, "start": row, "compared": compared, "tries": tries, "switches_pressed": pressed}
        tries.append({**row, "why": why, "differences": compared["differences"] if compared else []})
    return {"admitted": False, "start": None, "compared": None, "tries": tries}


def causes(result: Mapping[str, Any]) -> list[str]:
    return sorted({d["cause"] for d in (result["compared"] or {"differences": []})["differences"]})


# --------------------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------------------


def read_points(path: Path = POINTS) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def chosen(points: Sequence[dict[str, Any]], ids: str | None, set_name: str | None) -> list[dict[str, Any]]:
    if ids:
        by_id = {p["id"]: p for p in points}
        return [by_id[i] for i in ids.split(",")]
    return [p for p in points if set_name in (None, p["set"])]


def cmd_fidelity(a: argparse.Namespace) -> int:
    if a.trial:
        points = [{"id": f"T{a.turn}", "set": None, "trial": str(a.trial), "turn": a.turn, "log_sha1": None}]
        book = None
    else:
        book = read_points(a.points_file)
        points = chosen(book["points"], a.points, a.set_name)
    results = {}
    with dp.temp_dir(a.work) as tmp:
        for p in points:
            trial = ROOT / p["trial"]
            if p["log_sha1"] and dp.log_sha1(trial) != p["log_sha1"]:
                r = {"admitted": False, "start": None, "compared": None,
                     "tries": [{"checkpoint": None, "why": ["the log is not the one the points were taken from"]}]}
            else:
                r = fidelity(trial, p["turn"], (a.keep or Path(tmp)).resolve(), rom=a.rom)
            results[p["id"]] = r
            last = r["start"] or (r["tries"][-1] if r["tries"] else {"why": ["no checkpoint"]})
            print(f"{p['id']}: " + (f"admitted from {last['checkpoint']} ({last['how']}): "
                                    + (", ".join(causes(r)) or "the same prompt to the byte") if r["admitted"]
                                    else f"rejected: {'; '.join(last['why'])}"), flush=True)
            for t in r["tries"]:
                print(f"    not from {t['checkpoint']}: {'; '.join(t['why'])}", flush=True)
                if not r["admitted"] or a.verbose:
                    for d in t.get("differences", []):
                        if d["cause"] is None:
                            print(f"      [{d['section']}]\n      - {d['old'][:400]}\n      + {d['new'][:400]}", flush=True)
            if a.out:
                a.out.write_text(json.dumps(results, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            if book is not None and a.freeze:
                p.update(admitted=r["admitted"], start=r["start"], differences=causes(r),
                         switches_pressed=r.get("switches_pressed"),
                         tried=[{"checkpoint": t["checkpoint"], "why": t["why"]} for t in r["tries"]])
                a.points_file.write_text(json.dumps(book, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0 if all(r["admitted"] for r in results.values()) else 1


def cmd_scripted(a: argparse.Namespace) -> int:
    """The logged replies past T from a canned client that takes the live model's place."""
    for p in chosen(read_points(a.points_file)["points"], a.points, a.set_name):
        if not p["admitted"]:
            print(f"{p['id']}: not admitted")
            continue
        trial = ROOT / p["trial"]
        with dp.temp_dir(a.work) as tmp:
            runs = (a.keep or Path(tmp)).resolve()
            config = continuation_config(dp.load_run_config(trial), dp.default_rom(a.rom), runs)
            start = Start(trial / p["start"]["checkpoint"], p["start"]["turn"], p["start"]["how"])
            live = CannedLive(read_turns(trial, p["turn"], p["turn"] + a.window - 1), config.run.base_seed + 1)
            played = play_from(trial, p["turn"], config, window=a.window, start=start, live=live)
            rows = cs.read_rows(played.trial)
            last = rows[-1]["turn"]
            print(f"{p['id']}: T{p['turn']} to T{last}, " + (f"then off the log: {played.diverged}" if played.diverged
                                                             else "the logged game throughout")
                  + f"; {len(played.live_calls)} calls after the hand-over, {live.unknown} of them not in the log")
            score = cs.score_trial(played.trial, p["set"], p["turn"], a.window)
            print("\n".join("  " + cs.event_text(e) for e in score["events"]))
            print("  " + " ".join(f"{k}={v}" for k, v in score.items() if k != "events"))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    f = sub.add_parser("fidelity", help="rebuild the prompt at T and compare it with the logged one")
    f.add_argument("--trial", type=Path, help="a trial folder, with --turn (instead of the points file)")
    f.add_argument("--turn", type=int)
    f.add_argument("--out", type=Path, help="write every difference to this JSON file")
    f.add_argument("--freeze", action="store_true", help="write the verdicts and the starts into the points file")
    f.add_argument("--verbose", action="store_true")
    s = sub.add_parser("scripted", help="play the logged replies past T and list the events the scorer finds")
    s.add_argument("--window", type=int, default=cs.WINDOW)
    for c in (f, s):
        c.add_argument("--points", help="ids, comma separated")
        c.add_argument("--set", dest="set_name")
        c.add_argument("--points-file", type=Path, default=POINTS)
        c.add_argument("--keep", type=Path, help="keep the replays in this folder")
        c.add_argument("--work", type=Path, default=ROOT / "runs" / "bench" / "cont" / "work", help="scratch replays (removed)")
        c.add_argument("--rom")
    a = p.parse_args(argv)
    if a.command == "fidelity" and bool(a.trial) != (a.turn is not None):
        p.error("--trial and --turn go together")
    if a.command == "fidelity" and a.trial:
        a.trial = a.trial.resolve()
    return cmd_fidelity(a) if a.command == "fidelity" else cmd_scripted(a)


if __name__ == "__main__":
    raise SystemExit(main())
