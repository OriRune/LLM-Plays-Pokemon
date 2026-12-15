"""Shared machinery of the point-of-decision replay probes (``probe_said_pressed.py``, WP8.54; ``probe_catch_facts.py``,
WP8.53). Not a command.

The two probes ask whether a line the harness builds at a decision changes what the model does there. Both follow
``probe_bundle_retreat.py`` (WP5.8): each arm is **played** from a checkpoint of the logged trial through the real
loop (``runner.resume_run``) with the trial's logged replies handed back turn by turn (``TurnReplayModel``), so
the line is built by the harness's own code from the save and from what happened in the replay, and from nothing
later. Unlike B0, the decision points come from every logged trial (the game's runs and the bench's), not from bench
saves, so this module also holds what both need to find them: the trials and their logs (with a hash of each),
the trial's checkpoints, the window of logged replies from a checkpoint to a decision, and the arm configs.

**Arm configs.** Derived from the source run's own recorded ``config.toml`` (``runner.read_run_config``): the
sampler's ``[model]`` block put in (``--model CONFIG``: local Strata or hosted Qwen 4, the same probe), the
switches that would call the model during a replay turned off (``OFF_FOR_REPLAY``, the story, a model-written
recap), the ROM path set, then arm ``A`` with the probed switch off and ``B`` with it on. The two arms' resolved
values must differ in exactly ``--expect-diff`` keys (1: the switch), checked for every source config.

**Rollouts.** ``HybridModel`` hands back the logged replies up to a decision turn and then asks the real client
(thinking off, the probe's own seeds, the same in both arms) for at most a given number of decisions, while an
observer says the game is still where the probe wants it (a battle). ``rollout`` runs that through ``resume_run``.

Statistics: ``paired_interval`` (a percentile bootstrap over the independent units, the battles, with a fixed RNG
seed: the "paired 95% interval" of the pre-set bars) and the exact sign test from ``probe_score``.
"""
from __future__ import annotations

import dataclasses
import hashlib
import importlib.util
import json
import os
import random
import re
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_TOOLS = str(Path(__file__).resolve().parent)
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)


def _load_tool(name: str):
    key = f"_dpreplay_{name}"
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, ROOT / "tools" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[key] = mod
    spec.loader.exec_module(mod)
    return mod


pb = _load_tool("probe_bundle_retreat")   # ReplayModel's shape, default_upscale, sections_of
sc = pb.sc                                # probe_skillcue: ask
ps = pb.ps                                # probe_score: split_prompt, messages_for, facts_key, key_diff, sign_test, wilson
import bench_pairs as bp  # noqa: E402

OFF_FOR_REPLAY = ("reflection", "goal_menu", "goal_ladder", "goal_review", "character", "thinking_on_demand")
"""Help switches turned off in both arms: each would call the model during a replay (a replay has no reply for it)."""
NOOP_REPLY = json.dumps({"reasoning": "probe: nothing to do on this turn", "actions": [{"button": "B"}]})
BOOT_RESAMPLES = 20000
MAX_CONSECUTIVE_ERRORS = 5
BATTLE = "battle"


class ProbeError(ValueError):
    pass


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def sha1_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------------------
# Logged trials
# --------------------------------------------------------------------------------------


def trials(runs_root: Path, *, bench: bool = True, games: bool = True, finished: bool | None = True) -> list[Path]:
    """Every trial folder with a ``turns.jsonl``: the game's runs (``runs/<run>/trial_N``) and, with ``bench``, the
    bench's (``runs/bench/<run>/trial_N``). ``runs/bench_exp`` (paired experiments, a fixed start per pair) and the
    dot folders are left out. ``finished`` True: only trials with a ``trial.json`` (written once, at the trial's end,
    so a live trial whose log is still growing is not read); False: only those without; None: both. Sorted by path,
    so the order is fixed."""
    root = Path(runs_root)
    found: list[Path] = []
    if games and root.is_dir():
        for run in sorted(root.iterdir()):
            if not run.is_dir() or run.name.startswith(".") or run.name in ("bench", "bench_exp"):
                continue
            found += [t for t in sorted(run.glob("trial_*")) if (t / "turns.jsonl").is_file()]
    if bench and (root / "bench").is_dir():
        for run in sorted((root / "bench").iterdir()):
            if run.is_dir() and not run.name.startswith("."):
                found += [t for t in sorted(run.glob("trial_*")) if (t / "turns.jsonl").is_file()]
    if finished is None:
        return found
    return [t for t in found if (t / "trial.json").is_file() == finished]


@dataclass
class Log:
    trial: Path
    records: list[dict[str, Any]]
    sha1: str
    lines: int

    @property
    def by_turn(self) -> dict[int, dict[str, Any]]:
        return {int(r["turn"]): r for r in self.records if isinstance(r.get("turn"), int)}

    @property
    def name(self) -> str:
        return rel_trial(self.trial)


def rel_trial(trial: Path) -> str:
    """``<run>/trial_N`` or ``bench/<run>/trial_N``: a trial's name under the runs folder."""
    trial = Path(trial)
    run = trial.parent
    return f"{'bench/' if run.parent.name == 'bench' else ''}{run.name}/{trial.name}"


def read_log(trial: Path) -> Log:
    """The trial's records (a torn last line ends the read) and the sha1 of the whole file as read."""
    h = hashlib.sha1()
    records: list[dict[str, Any]] = []
    n = 0
    with open(Path(trial) / "turns.jsonl", "rb") as fh:
        for raw in fh:
            h.update(raw)
            n += 1
            line = raw.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                break
    return Log(Path(trial), records, h.hexdigest(), n)


def log_sha1(trial: Path) -> str:
    return bp.sha1_file(Path(trial) / "turns.jsonl")


def reasoning_of(rec: Mapping[str, Any]) -> str:
    """The reasoning of the reply the turn played (the final one), or ""."""
    try:
        obj = json.loads(rec.get("reply_raw") or "{}")
    except (json.JSONDecodeError, TypeError):
        return ""
    if not isinstance(obj, dict):
        return ""
    r = obj.get("reasoning")
    return r if isinstance(r, str) else ""


def battle_ids(records: Sequence[Mapping[str, Any]]) -> list[int | None]:
    """For each record, the number of the battle stretch it belongs to (records whose facts say mode battle, in a
    row; a record with no facts breaks nothing), else None."""
    out: list[int | None] = []
    n = 0
    inside = False
    for r in records:
        f = r.get("facts") if isinstance(r.get("facts"), dict) else {}
        mode = f.get("mode")
        if mode == BATTLE:
            if not inside:
                n += 1
            inside = True
            out.append(n)
        else:
            if mode is not None:
                inside = False
            out.append(None)
    return out


# --------------------------------------------------------------------------------------
# Checkpoints and windows
# --------------------------------------------------------------------------------------


def checkpoints(trial: Path) -> list[tuple[int, Path]]:
    """``(turn, state)`` of every checkpoint of the trial that the loop wrote (numbered, milestone, manual) and of
    its ``start/checkpoint.state`` (a resumed trial's start), by turn. ``latest.state`` is left out: it is rewritten
    every turn and holds the trial's end."""
    out = list(ps.logged_checkpoints(trial))
    start = Path(trial) / "start" / "checkpoint.state"
    if start.is_file():
        t = ps.checkpoint_turn(start)
        if t is not None:
            out.append((t, start))
    return sorted(out, key=lambda x: (x[0], str(x[1])))


def pick_checkpoint(cps: Sequence[tuple[int, Path]], before: int, max_replay: int) -> tuple[tuple[int, Path] | None, str | None]:
    """The latest checkpoint whose turn is below ``before`` (the first turn the replay must play is the turn after
    it) and at most ``max_replay`` turns before it; (None, why) when there is none."""
    ok = [c for c in cps if c[0] < before]
    if not ok:
        return None, "no checkpoint before it"
    best = max(ok, key=lambda c: (c[0], c[1].name == "checkpoint.state"))
    if before - best[0] > max_replay:
        return None, f"the nearest checkpoint (turn {best[0]}) is {before - best[0]} turns before it (more than {max_replay})"
    return best, None


def window_problem(by_turn: Mapping[int, Mapping[str, Any]], first: int, last: int) -> str | None:
    """Why the logged turns ``first``..``last`` cannot be handed back to a replay, or None: a missing turn, an
    operator action or note (manual presses, hints, commands the replay cannot repeat), or a turn whose server failed."""
    for t in range(first, last + 1):
        r = by_turn.get(t)
        if r is None:
            return f"turn {t} is not in the log"
        if r.get("intervention"):
            return f"turn {t} has an operator action ({(r.get('intervention') or {}).get('kind')})"
        if (r.get("extra") or {}).get("operator"):
            return f"turn {t} has an operator note"
        if (r.get("extra") or {}).get("hints_shown"):
            return f"turn {t} shows an operator hint"
        if r.get("reply_raw") is None:
            return f"turn {t} has no reply in the log (the server did not answer)"
    return None


def replies_by_turn(by_turn: Mapping[int, Mapping[str, Any]], first: int, last: int) -> dict[int, list[str]]:
    """Per turn, the logged texts the loop asked for in order: each rejected attempt, then the final reply."""
    out: dict[int, list[str]] = {}
    for t in range(first, last + 1):
        r = by_turn[t]
        texts = [a.get("raw") if isinstance(a, dict) else str(a) for a in r.get("attempts") or []]
        out[t] = [x for x in texts + [r.get("reply_raw")] if isinstance(x, str)]
    return out


# --------------------------------------------------------------------------------------
# Arm configs
# --------------------------------------------------------------------------------------


def derive_arms(source, model_config, switch: str, *, rom: str, both: Mapping[str, Any] | None = None,
                expect_diff: int = 1) -> tuple[dict[str, Any], list[str]]:
    """``({"A": cfg, "B": cfg}, the keys they differ in)`` from a run's recorded config ``source``: the
    replay overrides and the sampler's ``[model]`` block in both, then ``help.<switch>`` off in A and on in B.
    ``both`` adds values set in both arms (``help.battle_record``). Raises ``ProbeError`` when a config cannot carry
    the switch (its needs are off) or the arms differ in another number of keys than ``expect_diff``."""
    from harness.core.config import ConfigError, apply_overrides
    over: dict[str, Any] = {"run.rom_path": rom, "run.trials": 1, "run.extra_trials_on_split": 0,
                            "run.checkpoint_interval": 1, "story.enabled": False, "prompt.recap_source": "harness"}
    for name in OFF_FOR_REPLAY:
        if getattr(source.help, name, False):
            over[f"help.{name}"] = False
    try:
        common = apply_overrides(source, {**over, **dict(both or {})})
        common = dataclasses.replace(common, model=dataclasses.replace(model_config.model, stream=False))
        a = apply_overrides(common, {f"help.{switch}": False})
        b = apply_overrides(common, {f"help.{switch}": True})
    except ConfigError as exc:
        raise ProbeError(f"the config cannot carry {switch}: {exc}") from None
    diff = bp.config_diff(bp.flatten_config(a), bp.flatten_config(b))
    if len(diff) != expect_diff:
        raise ProbeError(f"the arms differ in {len(diff)} keys ({', '.join(diff)}), expected {expect_diff}")
    return {"A": a, "B": b}, diff


def load_run_config(trial: Path):
    from harness.core.runner import read_run_config
    return read_run_config(Path(trial).parent)


def flat_sha1(config) -> str:
    return sha1_text(json.dumps(bp.flatten_config(config), sort_keys=True, default=str))


# --------------------------------------------------------------------------------------
# Models handed to the loop
# --------------------------------------------------------------------------------------


def _response(text: str, **kw):
    from harness.core.model_client import ModelResponse
    base = dict(text=text, thinking="", thinking_source="none", truncated=False, finish_reason="stop",
                prompt_tokens=100, completion_tokens=20, cached_tokens=None, server_timings=None, latency_s=0.0,
                attempts=1, raw="{}")
    base.update(kw)
    return ModelResponse(**base)


class TurnTracker:
    """An observer for ``resume_run``: the turn being played and the mode its observation showed (``turn_start``).
    Another observer may be chained after it."""

    def __init__(self, then: Callable[[str, dict[str, Any]], None] | None = None):
        self.turn: int | None = None
        self.mode: str | None = None
        self.then = then

    def __call__(self, name: str, data: dict[str, Any]) -> None:
        if name == "turn_start":
            self.turn = data.get("turn")
            self.mode = data.get("mode")
        if self.then is not None:
            self.then(name, data)


class TurnReplayModel:
    """A stand-in model that answers each turn with that turn's logged texts in order (rejected attempts first),
    keyed by the turn the observer saw start, so an extra call cannot shift the replies of later turns. A turn with
    no logged text, or a call past the logged ones, gets ``NOOP_REPLY`` and is counted in ``off_log``."""

    def __init__(self, replies: Mapping[int, Sequence[str]], tracker: TurnTracker):
        self.replies = {int(k): list(v) for k, v in replies.items()}
        self.tracker = tracker
        self.used: dict[int, int] = {}
        self.off_log: list[int | None] = []

    def complete(self, messages, *, seed=None, schema=None, max_tokens=None, thinking=None, **_kw):
        t = self.tracker.turn
        texts = self.replies.get(t) if t is not None else None
        k = self.used.get(t, 0) if t is not None else 0
        if t is not None:
            self.used[t] = k + 1
        if not texts or k >= len(texts):
            self.off_log.append(t)
            return _response(NOOP_REPLY)
        return _response(texts[k])


class HybridModel(TurnReplayModel):
    """The logged replies for the turns in ``replies``; from ``live_from`` on, the real ``client`` for at most
    ``decisions`` turns while ``keep_going()`` holds (the probe's condition, e.g. the battle is still on), then
    ``NOOP_REPLY`` and ``done``. Real calls go through ``probe_skillcue.ask`` (outage waits, a cut thinking asked
    again) with thinking off and seed ``seed_for(turn, call_index)``. A failed call sets ``error`` and ``done``."""

    def __init__(self, replies: Mapping[int, Sequence[str]], tracker: TurnTracker, *, live_from: int, client, config,
                 decisions: int, seed_for: Callable[[int, int], int], keep_going: Callable[[TurnTracker], bool],
                 sleep: Callable[[float], None] = time.sleep, log: Callable[[str], None] = lambda s: None):
        super().__init__(replies, tracker)
        self.live_from = live_from
        self.client, self.config = client, config
        self.decisions = decisions
        self.seed_for = seed_for
        self.keep_going = keep_going
        self.sleep, self.log = sleep, log
        self.live_turns: list[int] = []
        self.calls: list[dict[str, Any]] = []
        self.done = False
        self.error: str | None = None

    def complete(self, messages, *, seed=None, schema=None, max_tokens=None, thinking=None, **kw):
        from harness.core.model_client import ModelError
        t = self.tracker.turn
        if t is None or t < self.live_from:
            return super().complete(messages, seed=seed, schema=schema, max_tokens=max_tokens, thinking=thinking, **kw)
        if self.done:
            return _response(NOOP_REPLY)
        if t not in self.live_turns:
            if len(self.live_turns) >= self.decisions or not self.keep_going(self.tracker):
                self.done = True
                return _response(NOOP_REPLY)
            self.live_turns.append(t)
        k = sum(1 for c in self.calls if c["turn"] == t)
        seed_used = self.seed_for(t, k)
        try:
            resp, notes = sc.ask(self.client, messages, seed=seed_used, thinking="off", config=self.config,
                                 sleep=self.sleep, log=self.log)
        except ModelError as exc:
            self.error = str(exc)
            self.done = True
            self.calls.append({"turn": t, "k": k, "seed": seed_used, "error": str(exc)})
            return _response(NOOP_REPLY)
        self.calls.append({"turn": t, "k": k, "seed": seed_used, "raw": resp.text,
                           "thinking": getattr(resp, "thinking", "") or "", "truncated": bool(getattr(resp, "truncated", False)),
                           "prompt_tokens": getattr(resp, "prompt_tokens", None),
                           "completion_tokens": getattr(resp, "completion_tokens", None),
                           "latency_s": getattr(resp, "latency_s", None), "cost_usd": getattr(resp, "cost_usd", None),
                           "request_options": getattr(resp, "request_options", None), **notes})
        return resp


# --------------------------------------------------------------------------------------
# Playing an arm
# --------------------------------------------------------------------------------------


def adapter_factory(config, factory: Callable[[Any], Any] | None = None):
    if factory is not None:
        return lambda: factory(config)
    from harness.__main__ import gen3_adapter_factory
    return lambda: gen3_adapter_factory(config)


def play(config, start: Path, model, tracker: TurnTracker, n_turns: int, workdir: Path, *,
         factory: Callable[[Any], Any] | None = None, should_stop: Callable[[], bool] | None = None,
         tags: Mapping[str, Any] | None = None) -> Path:
    """Resume ``start`` with ``config`` into ``workdir`` for at most ``n_turns`` turns (the real runner and loop);
    the trial folder of the new run."""
    from harness.core.config import apply_overrides
    from harness.core.runner import resume_run
    from harness.core.saves import read_checkpoint
    cfg = apply_overrides(config, {"run.runs_dir": str(Path(workdir))})
    out = resume_run(cfg, adapter_factory(cfg, factory), model, read_checkpoint(Path(start)), budget_turns=n_turns,
                     check_model=False, report=lambda line: None, observer=tracker, should_stop=should_stop,
                     tags=dict(tags or {}))
    return Path(out.run_dir) / "trial_1"


def read_records(trial: Path) -> dict[int, dict[str, Any]]:
    return pb.read_records(trial)


def keep_state(trial: Path, start: Path, first_turn: int, turn: int, dest_dir: Path, name: str) -> Path:
    """A copy (with its sidecars) of the state turn ``turn`` began from: the start itself, or the checkpoint the
    replay wrote after the turn before."""
    from harness.core.saves import copy_checkpoint
    state = Path(start) if turn == first_turn else Path(trial) / "checkpoints" / f"turn_{turn - 1:06d}.state"
    if not state.is_file():
        raise ProbeError(f"no checkpoint {state.name} for the start of turn {turn}")
    return copy_checkpoint(state, Path(dest_dir), name)


def aligned(records: Mapping[int, Mapping[str, Any]], logged: Mapping[int, Mapping[str, Any]], first: int, last: int) -> str | None:
    """Why the replayed turns did not play the logged replies, or None: each replayed turn's final reply text must be
    the logged one."""
    for t in range(first, last + 1):
        r, l = records.get(t), logged.get(t)
        if r is None:
            return f"turn {t} was not played in the replay"
        if l is not None and r.get("reply_raw") != l.get("reply_raw"):
            return f"turn {t} played another reply than the log's"
    return None


def same_game(replayed: Mapping[str, Any], logged: Mapping[str, Any]) -> str | None:
    """What differs between a replayed turn's facts and the logged ones (``probe_score.facts_key``), or None."""
    if ps.facts_key(replayed or {}) == ps.facts_key(logged or {}):
        return None
    return ps.key_diff(logged or {}, replayed or {}) or "the facts differ"


def upscaled_frame(trial: Path, turn: int, config) -> bytes | None:
    return pb.default_upscale(Path(trial) / "frames" / f"{turn:06d}.png", config)


def messages(prompt: str, png: bytes | None) -> list[dict[str, Any]]:
    logged = ps.split_prompt(prompt)
    if logged.image_size is not None and png is None:
        raise ProbeError("the prompt has a picture but no frame was kept")
    return ps.messages_for(logged, logged.head, png if logged.image_size is not None else None)


def parse_like_loop(text: str, truncated: bool, config):
    """``parse_reply`` with the switches the loop passes (``loop._play``); (parsed or None, why)."""
    from harness.core.reply import InvalidReply, parse_reply
    h = config.help
    try:
        return parse_reply(text, truncated=truncated, knowledge=h.knowledge_base, commentary=h.commentary,
                           side_goals=h.side_goals, pathfinder=h.pathfinder, place_notes=h.place_notes,
                           rescue=config.prompt.reply_rescue, menu_choice=bool(h.menu_choice),
                           explore=bool(h.explore_action), character=bool(getattr(h, "character", False)),
                           naming=bool(h.naming), turn_action=bool(getattr(h, "turn_action", False)), intent=bool(getattr(h, "intent", False)),
                           claim_test=bool(getattr(h, "claim_test", False))), None
    except InvalidReply as exc:
        return None, f"{getattr(exc, 'reason', 'invalid')}: {exc}"


def act_kwargs(config) -> dict[str, Any]:
    """What the loop passes to ``Adapter.act`` besides the presses on a turn with no explore window or claim test."""
    from harness.core.loop import walk_around_for
    kw: dict[str, Any] = {"auto_advance_text": config.help.auto_advance_text}
    wa = walk_around_for(config)
    if wa is not None:
        kw["walk_around"] = wa
    if config.help.explore_action:
        kw["explore"] = False
    return kw


# --------------------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------------------


def paired_interval(diffs: Sequence[float], *, seed: int, resamples: int = BOOT_RESAMPLES, level: float = 0.95) -> tuple[float, float] | None:
    """A percentile bootstrap interval of the mean of ``diffs`` (one per independent unit), the RNG seeded, so a
    report gives the same interval every time. None for no units."""
    xs = list(diffs)
    if not xs:
        return None
    rng = random.Random(seed)
    n = len(xs)
    means = sorted(sum(xs[rng.randrange(n)] for _ in range(n)) / n for _ in range(resamples))
    lo = means[int((1 - level) / 2 * resamples)]
    hi = means[min(resamples - 1, int((1 + level) / 2 * resamples))]
    return lo, hi


def sign_counts(diffs: Sequence[float]) -> dict[str, Any]:
    plus = sum(1 for d in diffs if d > 0)
    minus = sum(1 for d in diffs if d < 0)
    return {"plus": plus, "minus": minus, "same": len(diffs) - plus - minus, "p": ps.sign_test(plus, minus)}


def mean(xs: Sequence[float]) -> float | None:
    xs = list(xs)
    return sum(xs) / len(xs) if xs else None


def pct(x: float | None) -> str:
    return "-" if x is None else f"{100 * x:+.1f}"


# --------------------------------------------------------------------------------------
# Results file
# --------------------------------------------------------------------------------------


class Results:
    """``results.json``: the header and one item per (point, arm, k); rewritten after every item. ``resume``
    keeps the items that have no error and drops the rest, to be done again."""

    def __init__(self, path: Path, header: dict[str, Any], *, resume: bool, check: bool = True,
                 log: Callable[[str], None] = print):
        self.path = Path(path)
        if resume:
            if not self.path.exists():
                raise FileNotFoundError(f"{self.path}: nothing to resume")
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
            if self.data.get("manifest_sha1") != header.get("manifest_sha1"):
                raise ProbeError(f"{self.path} was made from another points.json (manifest sha1 differs): use another --out")
            bad = [i for i in self.data["items"] if i.get("error")]
            self.data["items"] = [i for i in self.data["items"] if not i.get("error")]
            if bad:
                log(f"resuming: {len(bad)} items that failed will be done again")
        else:
            if check and self.path.exists():
                raise FileExistsError(f"{self.path} exists: pass --resume to go on with it, or another --out")
            self.data = {**header, "made": now(), "items": [], "errors": 0}

    def done(self) -> set[tuple[str, str, int]]:
        return {(i["point"], i["arm"], i["k"]) for i in self.data["items"]}

    def add(self, item: dict[str, Any]) -> None:
        if item.get("error"):
            self.data["errors"] = self.data.get("errors", 0) + 1
        self.data["items"].append(item)
        self.save()

    def save(self) -> None:
        self.data["updated"] = now()
        bp.atomic_write(self.path, json.dumps(self.data, indent=1, ensure_ascii=False, default=str) + "\n")


def manifest_sha1(points_data: Mapping[str, Any]) -> str:
    return sha1_text(json.dumps({k: points_data.get(k) for k in ("selector", "sources", "points", "funnel")},
                                sort_keys=True, default=str))


def verify_sources(points_data: Mapping[str, Any], runs_root: Path) -> list[str]:
    """The source logs of the points whose sha1 is no longer the one recorded (a log that grew or changed)."""
    used = {p["trial"] for p in points_data.get("points", [])}
    bad = []
    for name in sorted(used):
        want = (points_data.get("sources") or {}).get(name, {}).get("sha1")
        path = Path(runs_root) / name
        if not (path / "turns.jsonl").is_file():
            bad.append(f"{name}: missing")
        elif want and log_sha1(path) != want:
            bad.append(f"{name}: the log changed since points.json was made")
    return bad


class CannedClient:
    """A stand-in for ``ModelClient``: the given replies in turn; nothing is sent."""

    def __init__(self, replies: Sequence[str]):
        self.replies = list(replies)
        self.calls = 0

    def complete(self, messages, *, seed, thinking=None, **_kw):
        text = self.replies[self.calls % len(self.replies)]
        self.calls += 1
        return _response(text, prompt_tokens=None, completion_tokens=None,
                         request_options={"seed": seed, "thinking": thinking, "canned": True})


def no_server(*_a, **_k):
    raise AssertionError("a dry run must not build a model client")


def model_config(path: Path):
    from harness.core.config import load_config
    return load_config(Path(path))


def default_rom(args_rom: str | None) -> str:
    rom = args_rom or os.environ.get("POKEMON_ROM") or str(ROOT / "Pokemon Fire Red.gba")
    return str(Path(rom).resolve())


def temp_dir(parent: Path) -> tempfile.TemporaryDirectory:
    Path(parent).mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=str(parent))


def clean_goal_words(prompt: str) -> list[str]:
    """The goal texts a logged prompt showed (pinned goals, goals, side goals), without numbering and tags."""
    from harness.core.memory import clean_goal
    from harness.gen3.battlerecord import goals_in_prompt
    out = []
    for line in goals_in_prompt(prompt or ""):
        m = re.match(r"^(?:\d+\.|-)\s+(.*)$", line)
        if not m:
            continue
        text = clean_goal(m.group(1)).strip()
        text = re.sub(r"\s+\[[^\]]*\]$", "", text).strip()
        if text:
            out.append(text)
    return out


def forget_point(out: Path, pid: str) -> None:
    """Remove what a capture kept for a point that was then dropped (its states and frames)."""
    shutil.rmtree(Path(out) / "states" / pid, ignore_errors=True)
    for f in (Path(out) / "frames").glob(f"{pid}_*.png"):
        f.unlink(missing_ok=True)


def copy_tree(src: Path, dst: Path) -> None:
    if Path(src).is_dir():
        shutil.copytree(src, dst, dirs_exist_ok=True)
