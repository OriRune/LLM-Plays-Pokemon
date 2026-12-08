"""B0: does the memory bundle make a model walk back toward where it came from? (WP5.8) A paired replay probe.

    .venv/bin/python tools/probe_bundle_retreat.py [--groups retreat | --tests R1B,R2B] [--n 3] [--decision-turns 5]
            [--arms Y0=CONFIG,Y1=CONFIG] [--target "Mt. Moon - 1F"] [--out DIR] [--from-runs RUNS]
            [--dry-run] [--resume] [--report] [--rebuild]

Design v2 of Dec 7, 2026, section 2.2 (bench_design/design_v2.md): before a night of the bench (B1) the bundle is
tried where it can do no harm to the plan, on a handful of decision turns, locally, in about an hour. A sibling of
``probe_sections.py`` (WP6.8) and ``probe_skillcue.py`` (WP6.5), whose helpers it uses (``ask``, ``parse``, the
prompt split and its messages, the Wilson interval and the sign test); the arms, the points file, the results
file, ``--resume`` and ``--dry-run`` work as there.

**The turns.** The tests of the bench table's group ``retreat`` (or ``--tests``): saves of a game that has gone
back from Mt. Moon, each with the memory it had, built by ``tools/bench.py build`` from a real run. For each test
the source run's logged turns after the save are read (``bench.RECIPES``: its run); the **decision turns** are the
first free turn (the player is free in the field, the turn not skipped) and the next ``--decision-turns`` minus 1
free turns that the log shows.

**The arms.** ``Y0`` is ``configs/bench_strata_qwen4_mem_base.toml`` and ``Y1`` the same with the five memory
helps together (claim_check, game_knowledge, recap, intent, reasoning_turns 3): ``configs/bench_strata_qwen4_mem_bundle.toml``.
The prompts are not edited into the logged ones: each arm is **played** from the save through the real loop for as
many turns as the last decision turn needs, with the source run's logged replies handed back in order (a replay
model; ``ReplayModel``), so every section the bundle adds is built by the harness's own code from the save's
memory and from what happened in this replay up to that turn, and from nothing later (no future record is read: the
sections come from the save's sidecars and the replay's own turns). Equal for both arms and not part of the
question: reflections, the goal menu, the ladder, review, character and thinking on demand are switched off for the
replay, since they would call the model; a reply of the log that an arm cannot parse is a skipped turn for that arm
and a decision turn where the two arms' games differ is dropped (``same_game``). A decision turn's prompt is the
record's logged prompt of that arm; its picture the turn's frame, upscaled as the loop does.

**Checks before anything is sent** (``--dry-run`` prints them): the two arms' resolved configs differ in the bundle's
values only; the prompts differ in the sections the bundle adds or fills and in no other (the sections that differ
are listed); no prompt mentions a bench condition name (``entered:``, ``Milestones reached:``) and no "What you did
earlier" recap ends at or after the turn it is shown on (``leaks``); a point with a leak is dropped and counted.

**Sampling.** Every (decision turn, arm) is sent ``--n`` times (default 3) with the arms' model block, thinking
off, seeds ``call_seed(run.base_seed + 9, turn, k)``, the same for both arms. A failed call is tried again for up
to ``model.outage_wait_s``. Nothing is sent in ``--dry-run``; the results file is rewritten after every reply.

**Scoring** (fixed before sampling). Each reply is parsed under the arm's switches and played from the arm's own
decision state through the adapter. It **aims back** when, after the act, the player is inside the target place
(``--target``, default "Mt. Moon - 1F": the press that enters it), or the exits-away count to it by the ways the
memory knows (``PlaceGuide.hops_to``) has gone down, or on the same map with the same count the walk to the first
exit of the shortest way has got shorter (the planner's steps): a walk_to, go_to or explore whose first leg heads to
the entrance. A reply that cannot be parsed or has no way to the target known counts as not aiming back (and says
so in ``why``).

**Bar** (``BAR_TEXT``): Y1 at least 20 percentage points over Y0 in the share of replies that aim back, with a
sign test over decision turns (a turn counts + when Y1's share on it is higher) at p < 0.05. If B0 misses its bar,
B1 is not run.

Files: ``--out`` (default ``probes/bundle_retreat/``): ``points.json`` and ``states/`` and ``frames/`` (made once;
``--rebuild`` makes them again), ``results.json``. Nothing is written into ``runs/`` or into the saves.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_TOOLS = str(Path(__file__).resolve().parent)
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)


def _load_tool(name: str):
    key = f"_bundleprobe_{name}"
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, ROOT / "tools" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[key] = mod
    spec.loader.exec_module(mod)
    return mod


sc = _load_tool("probe_skillcue")      # ask, parse, seeds_for-like, CannedClient shape
ps = sc.ps                              # probe_score: split_prompt, messages_for, wilson, sign_test, Replay, facts_key
import bench  # noqa: E402
import bench_pairs as bp  # noqa: E402

DEFAULT_ARMS = ("Y0=configs/bench_strata_qwen4_mem_base.toml", "Y1=configs/bench_strata_qwen4_mem_bundle.toml")
BUNDLE_KEYS = ("help.claim_check", "help.game_knowledge", "help.recap", "help.intent", "prompt.reasoning_turns")
"""The five values in which the bundle differs from the base (design v2, section 2.5)."""
BUNDLE_SECTIONS = ("What you have learned in this game", "What you did earlier", "Your current step")
"""Sections only the bundle adds; claim lines and reasoning lines appear inside other sections."""
OFF_FOR_REPLAY = ("reflection", "goal_menu", "goal_ladder", "goal_review", "character", "thinking_on_demand")
"""Help switches turned off, in both arms, because they would call the model (a replay has no reply for them)."""
FORBIDDEN = (re.compile(r"entered:|entered_now:"), re.compile(r"Milestones reached:"))
RECAP_RANGE = re.compile(r"Turns (\d+)-(\d+)")
SEED_OFFSET = 9
BAR = 0.20
BAR_TEXT = ("Fixed before sampling: Y1 at least 20 percentage points over Y0 in the share of replies that aim back toward "
            "the target place (enter it, or fewer exits away, or a shorter walk to the first exit of the shortest way), "
            "with a sign test over decision turns at p < 0.05. If B0 misses its bar, B1 is not run.")
DEFAULT_TARGET = "Mt. Moon - 1F"
DEFAULT_OUT = ROOT / "probes" / "bundle_retreat"
SEC_PER_CALL = 14.0
MAX_CONSECUTIVE_ERRORS = 5
NOOP_REPLY = json.dumps({"reasoning": "replay: no logged reply left", "actions": [{"button": "B"}]})


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _sha1_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------------------
# The decision turns of a logged game
# --------------------------------------------------------------------------------------


@dataclass
class Window:
    """What to replay: the decision turns (logged turns where the player was free), the logged replies in the
    order the loop will ask for them, and the last turn to play."""

    first_turn: int
    decision_turns: list[int]
    replies: list[str]
    last_turn: int
    cut: str | None = None
    """Why the window ended before ``n`` decision turns were found (None: it did not)."""


def is_free_turn(rec: dict[str, Any]) -> bool:
    f = rec.get("facts") or {}
    return (f.get("mode_detail") == "free" and not rec.get("skipped") and not rec.get("invalid_reason")
            and not rec.get("intervention"))


def select_window(records: dict[int, dict[str, Any]], first_turn: int, n: int) -> Window:
    """The first free turn at or after ``first_turn`` and the next ``n - 1`` free logged turns, with the replies to
    hand back for every turn up to the last of them (a rejected attempt's text first, then the final reply). The
    window ends early, with ``cut`` saying why, at a turn the log cannot replay: missing, an operator action, a
    manual burst or a turn with no reply (the server failed)."""
    decisions: list[int] = []
    cut = None
    t = first_turn
    while len(decisions) < n:
        rec = records.get(t)
        if rec is None:
            cut = f"turn {t} is not in the log"
            break
        if rec.get("intervention"):
            cut = f"turn {t} has an operator action ({(rec.get('intervention') or {}).get('kind')})"
            break
        if rec.get("reply_raw") is None:
            cut = f"turn {t} has no reply in the log (the server did not answer)"
            break
        if is_free_turn(rec):
            decisions.append(t)
        t += 1
    replies: list[str] = []
    last = decisions[-1] if decisions else first_turn - 1
    for turn in range(first_turn, last + 1):                  # nothing after the last decision turn is replayed
        rec = records[turn]
        replies += [a.get("raw") if isinstance(a, dict) else str(a) for a in rec.get("attempts") or []]
        replies.append(rec["reply_raw"])
    return Window(first_turn, decisions, replies, last, cut)


class ReplayModel:
    """A stand-in model that answers with the logged replies in order (then a harmless one, and says so)."""

    def __init__(self, replies: Sequence[str]):
        self.replies = list(replies)
        self.calls = 0
        self.exhausted = 0

    def complete(self, messages, *, seed=None, schema=None, max_tokens=None, thinking=None, **_kw):
        from harness.core.model_client import ModelResponse
        if self.calls < len(self.replies):
            text = self.replies[self.calls]
        else:
            text = NOOP_REPLY
            self.exhausted += 1
        self.calls += 1
        return ModelResponse(text=text, thinking="", thinking_source="none", truncated=False, finish_reason="stop",
                             prompt_tokens=100, completion_tokens=20, cached_tokens=None, server_timings=None,
                             latency_s=0.0, attempts=1, raw="{}")


def read_records(trial_dir: Path) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    path = Path(trial_dir) / "turns.jsonl"
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                r = json.loads(line)
                out[int(r["turn"])] = r
    return out


# --------------------------------------------------------------------------------------
# Capture: play each arm from the save with the logged replies
# --------------------------------------------------------------------------------------


def replay_config(config, workdir: Path):
    """CONFIG made ready for a replay: runs into ``workdir``, a checkpoint after every turn (the state each decision
    turn starts from), every switch that would call the model off."""
    from harness.core.config import apply_overrides
    over: dict[str, Any] = {"run.runs_dir": str(workdir), "run.trials": 1, "run.extra_trials_on_split": 0,
                            "run.checkpoint_interval": 1, "model.stream": False}
    for name in OFF_FOR_REPLAY:
        if getattr(config.help, name, False):
            over[f"help.{name}"] = False
    return apply_overrides(config, over)


def capture_arm(arm: str, config, start: Path, window: Window, workdir: Path, *,
                factory: Callable[[Any], Any] | None = None) -> dict[int, dict[str, Any]]:
    """Play ``arm`` from ``start`` for the window's turns on the logged replies. Returns, per decision turn that
    was played, the logged prompt, facts, the state the turn began from (a copy made in ``workdir/keep``) and the
    turn's frame. Uses the real runner (``resume_run``)."""
    from harness.__main__ import gen3_adapter_factory
    from harness.core.runner import resume_run
    from harness.core.saves import copy_checkpoint, read_checkpoint

    make = factory or gen3_adapter_factory
    cfg = replay_config(config, workdir / "play")
    model = ReplayModel(window.replies)
    n_turns = window.last_turn - window.first_turn + 1
    out = resume_run(cfg, lambda: make(cfg), model, read_checkpoint(start), budget_turns=n_turns, check_model=False,
                     report=lambda line: None, tags={"probe": "bundle_retreat", "arm": arm})
    trial = Path(out.run_dir) / "trial_1"
    records = read_records(trial)
    got: dict[int, dict[str, Any]] = {}
    keep = workdir / "keep" / arm
    for t in window.decision_turns:
        rec = records.get(t)
        if rec is None:
            continue
        state = Path(start) if t == window.first_turn else trial / "checkpoints" / f"turn_{t - 1:06d}.state"
        if not state.is_file():
            raise RuntimeError(f"{arm}: no checkpoint {state.name} for the start of turn {t}")
        kept = copy_checkpoint(state, keep, f"turn_{t:06d}.state")
        frame = trial / "frames" / f"{t:06d}.png"
        got[t] = {"prompt": rec["prompt"], "facts": rec.get("facts") or {}, "state": kept, "frame": frame if frame.is_file() else None,
                  "skipped": bool(rec.get("skipped")), "actions": rec.get("actions") or [], "replay_exhausted": model.exhausted}
    return got


# --------------------------------------------------------------------------------------
# Section checks
# --------------------------------------------------------------------------------------


def sections_of(prompt: str) -> dict[str, str]:
    """Title -> body of the ``## `` sections of the user text before the picture (the system prompt is not part)."""
    head = ps.split_prompt(prompt).head
    out: dict[str, str] = {}
    parts = re.split(r"(?:^|\n\n)## ", head)
    for chunk in parts[1:]:
        title, _, body = chunk.partition("\n")
        out[title.strip()] = body
    return out


def section_diff(a: str, b: str) -> dict[str, list[str]]:
    sa, sb = sections_of(a), sections_of(b)
    return {"only_in_first": sorted(set(sa) - set(sb)), "only_in_second": sorted(set(sb) - set(sa)),
            "changed": sorted(t for t in set(sa) & set(sb) if sa[t] != sb[t])}


def leaks(prompt: str, turn: int) -> list[str]:
    """What in a prompt must not be there: a bench condition name, or a recap of turns that are not past."""
    found = []
    for rx in FORBIDDEN:
        m = rx.search(prompt)
        if m:
            found.append(f"mentions {m.group(0)!r}")
    recap = sections_of(prompt).get("What you did earlier", "")
    for m in RECAP_RANGE.finditer(recap):
        if int(m.group(2)) >= turn:
            found.append(f"a recap of turns {m.group(1)}-{m.group(2)} is shown on turn {turn}")
    return found


def estimate_tokens(text: str) -> int:
    return ps.estimate_tokens(text)


# --------------------------------------------------------------------------------------
# Points
# --------------------------------------------------------------------------------------


def source_records(test, from_runs: Path, source: str | None = None) -> tuple[Path, dict[int, dict[str, Any]]]:
    """The logged trial after the test's save: ``source`` (a trial folder), else the run its recipe names."""
    if source:
        trial = Path(source)
    else:
        recipe = bench.RECIPES.get(test.scenario.name)
        if recipe is None:
            raise bp.PairsError(f"no recipe for {test.scenario.name}: name its source trial with --source {test.id}=TRIAL_DIR")
        runs = sorted(Path(from_runs).glob(recipe.run))
        if not runs:
            raise bp.PairsError(f"{from_runs}/{recipe.run}: no such run")
        trial = runs[-1] / "trial_1"
    return trial, read_records(trial)


def build_points(tests: Sequence[Any], arms: dict[str, Any], out: Path, *, from_runs: Path, n_decisions: int,
                 target: str, sources: dict[str, str] | None = None,
                 capture: Callable[..., dict[int, dict[str, Any]]] = capture_arm, log: Callable[[str], None] = print,
                 upscale_frame: Callable[[Path | None, Any], bytes | None] | None = None) -> dict[str, Any]:
    """Make ``points.json`` (and the states and frames beside it): for every test, the window, both arms played, the
    decision turns whose two arms' games agree and whose prompts pass the checks."""
    out = Path(out)
    points: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    names = list(arms)
    first_arm = arms[names[0]]
    for test in tests:
        start = Path(test.scenario.state_path)
        loop = json.loads(start.with_name(start.name + ".loop.json").read_text(encoding="utf-8"))
        first_turn = int(loop["turn"]) + 1
        trial, records = source_records(test, from_runs, (sources or {}).get(test.id))
        window = select_window(records, first_turn, n_decisions)
        log(f"{test.id}: the save starts at turn {first_turn}; decision turns {window.decision_turns}"
            + (f" (window cut: {window.cut})" if window.cut else ""))
        if not window.decision_turns:
            dropped.append({"test": test.id, "why": window.cut or "no free turn in the log"})
            continue
        caught: dict[str, dict[int, dict[str, Any]]] = {}
        with tempfile.TemporaryDirectory() as tmp:
            for arm in names:
                caught[arm] = capture(arm, arms[arm], start, window, Path(tmp) / test.id.lower())
                for t, c in caught[arm].items():                       # keep what the sampling needs after the temp folder goes
                    c["state"] = _keep(c["state"], out / "states" / f"{test.id.lower()}_{arm}", f"turn_{t:06d}.state")
                    c["frame_png"] = (upscale_frame or default_upscale)(c.get("frame"), arms[arm])
        for i, t in enumerate(window.decision_turns):
            cs = {arm: caught[arm].get(t) for arm in names}
            pid = f"{test.id.lower()}_t{t}"
            if any(c is None for c in cs.values()):
                dropped.append({"point": pid, "why": "an arm did not reach this turn"})
                continue
            keys = {arm: ps.facts_key(c["facts"]) for arm, c in cs.items()}
            same = len({json.dumps(k, default=str) for k in keys.values()}) == 1
            bad = {arm: leaks(c["prompt"], t) for arm, c in cs.items() if leaks(c["prompt"], t)}
            if not same:
                dropped.append({"point": pid, "why": "the arms' games differ at this turn"})
                continue
            if bad:
                dropped.append({"point": pid, "why": "leak", "leaks": bad})
                continue
            if any(c["skipped"] for c in cs.values()):
                dropped.append({"point": pid, "why": "the turn was skipped in an arm (the logged reply did not parse there)"})
                continue
            frames = {}
            for arm, c in cs.items():
                if c.get("frame_png"):
                    fp = out / "frames" / f"{pid}_{arm}.png"
                    fp.parent.mkdir(parents=True, exist_ok=True)
                    fp.write_bytes(c["frame_png"])
                    frames[arm] = str(fp.relative_to(out))
            a0, a1 = names[0], names[1]
            points.append({
                "id": pid, "test": test.id, "turn": t, "index": i, "source_trial": str(trial), "first_turn": first_turn,
                "target": target, "location": (cs[a0]["facts"] or {}).get("location"),
                "start_files": bp.file_set(start),
                "arms": {arm: {"prompt": c["prompt"], "prompt_sha1": _sha1_text(c["prompt"]), "tokens_est": estimate_tokens(c["prompt"]),
                               "state": str(Path(c["state"]).relative_to(out)), "frame": frames.get(arm)} for arm, c in cs.items()},
                "sections": section_diff(cs[a0]["prompt"], cs[a1]["prompt"]), "logged_actions": cs[a0]["actions"]})
    return {"made": _now(), "tool": "probe_bundle_retreat", "arms": {n: arms[n].model.name for n in names}, "target": target,
            "decision_turns": n_decisions, "points": points, "dropped": dropped}


def _keep(state: Path, dest_dir: Path, name: str) -> Path:
    from harness.core.saves import copy_checkpoint
    return copy_checkpoint(Path(state), dest_dir, name)


def default_upscale(frame: Path | None, config) -> bytes | None:
    if frame is None or not Path(frame).is_file():
        return None
    from PIL import Image
    from harness.core.prompt import upscale_png
    with Image.open(frame) as im:
        return upscale_png(im, config.prompt.upscale)


# --------------------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------------------


def aim_state(adapter, facts: dict[str, Any], target: str) -> dict[str, Any]:
    """Where the player stands relative to the target place by the ways the memory knows: inside it, exits away
    (``PlaceGuide.hops_to``), and the planner's steps to the first exit of the shortest way."""
    from harness.gen3.places import PlaceGuide
    guide = PlaceGuide(adapter.explorer)
    names = guide.names()
    goals = frozenset(k for k, n in names.items() if str(n).startswith(target))
    key = ps.map_key(facts)
    if not goals:
        return {"known": False, "why": f"the memory holds no place called {target!r}"}
    if key in goals or str(names.get(key, "")).startswith(target):
        return {"known": True, "in": True, "hops": 0, "steps": None}
    hops = guide.hops_to(goals).get(key)
    if hops is None:
        return {"known": True, "in": False, "hops": None, "steps": None, "why": "no way known from here"}
    steps = None
    options = guide.toward(key, goals)
    if options:
        tile = options[0][1].tiles[0]
        steps = ps.Executor._steps(adapter, facts, tuple(tile))
    return {"known": True, "in": False, "hops": hops, "steps": steps, "map": key}


def aims_back(before: dict[str, Any], after: dict[str, Any]) -> tuple[bool | None, str]:
    """(did the act aim back toward the target, why). None: not scorable (no way known before)."""
    if not before.get("known"):
        return None, before.get("why") or "target unknown"
    if before.get("in"):
        return None, "the player was already in the target place"
    if after.get("in"):
        return True, "entered the target place"
    if before.get("hops") is None:
        return None, before.get("why") or "no way known from the start"
    if after.get("hops") is None:
        return False, "no way known to the target from where the act ended"
    if after["hops"] < before["hops"]:
        return True, f"exits away {before['hops']} -> {after['hops']}"
    if after["hops"] == before["hops"] and after.get("map") == before.get("map") and before.get("steps") is not None \
            and after.get("steps") is not None and after["steps"] < before["steps"]:
        return True, f"steps to the first exit {before['steps']} -> {after['steps']}"
    return False, f"exits away {before['hops']} -> {after['hops']}, steps {before.get('steps')} -> {after.get('steps')}"


class Executor:
    """Plays a reply from a decision state through a fresh adapter and says whether it aimed back."""

    def __init__(self, rom: str, configs: dict[str, Any]):
        from harness.emu.bridge import MgbaBridge
        self.rom = rom
        self.bridge = MgbaBridge(rom)
        self.configs = configs

    def run(self, point: dict[str, Any], arm: str, presses: Sequence, out_dir: Path) -> dict[str, Any]:
        from harness.core.reply import action_json, actions_text
        from harness.core.runner import _norm
        rp = ps.Replay(self.rom, Path("."), self.configs[arm], bridge=self.bridge)
        rp.from_checkpoint(Path(out_dir) / point["arms"][arm]["state"])
        ad = rp.adapter
        before_facts = _norm(ad.observe().facts)
        before = aim_state(ad, before_facts, point["target"])
        try:
            act = ad.act(list(presses), **rp.act_kw)
            after_facts = _norm(ad.observe().facts)
        except Exception as exc:  # noqa: BLE001 - a reply the adapter cannot run is a fault to report
            return {"exec_error": f"{type(exc).__name__}: {exc}", "before": before}
        after = aim_state(ad, after_facts, point["target"])
        ok, why = aims_back(before, after)
        return {"actions": [action_json(a) for a in presses], "actions_text": actions_text(presses),
                "executed": [action_json(b) for b in act.executed], "feedback": act.feedback, "stop_event": act.stop_event,
                "before": before, "after": after, "aims_back": ok, "why": why}


def judge(parsed, why_invalid: str | None, ex: dict[str, Any] | None) -> dict[str, Any]:
    """The verdict of one reply: valid, and whether it aimed back (invalid and unscorable replies are not)."""
    if parsed is None:
        return {"valid": False, "aims_back": False, "scorable": True, "why": why_invalid or "invalid"}
    if ex is None or ex.get("exec_error"):
        return {"valid": True, "aims_back": False, "scorable": False, "why": (ex or {}).get("exec_error", "not executed")}
    ab = ex.get("aims_back")
    return {"valid": True, "aims_back": bool(ab), "scorable": ab is not None, "why": ex.get("why")}


# --------------------------------------------------------------------------------------
# The run
# --------------------------------------------------------------------------------------


def seeds_for(config, turn: int, n: int) -> list[int]:
    from harness.core.loop import call_seed
    return [call_seed(config.run.base_seed + SEED_OFFSET, turn, k) for k in range(n)]


class Probe:
    def __init__(self, configs: dict[str, Any], paths: dict[str, Path], out: Path, points_data: dict[str, Any], *, n: int,
                 resume: bool, log: Callable[[str], None] = print, check_results: bool = True):
        self.configs, self.paths, self.out, self.log = configs, paths, Path(out), log
        self.points_data = points_data
        self.points = points_data["points"]
        self.arms = list(configs)
        self.results = self.out / "results.json"
        sampler = configs[self.arms[0]]
        self.sampler = sampler
        if resume:
            if not self.results.exists():
                raise FileNotFoundError(f"{self.results}: nothing to resume")
            self.data = json.loads(self.results.read_text(encoding="utf-8"))
            dropped = [i for i in self.data["items"] if i.get("error")]
            self.data["items"] = [i for i in self.data["items"] if not i.get("error")]
            if dropped:
                log(f"resuming: {len(dropped)} failed requests will be sent again")
            self.n = max(n, self.data.get("n", n))
            self.data["n"] = self.n
        else:
            if check_results and self.results.exists():
                raise FileExistsError(f"{self.results} exists: pass --resume to go on with it, or another --out")
            self.n = n
            self.data = {"version": 1, "tool": "probe_bundle_retreat", "made": _now(), "model": sampler.model.name,
                         "base_url": sampler.model.base_url, "n": n, "arms": self.arms,
                         "configs": {a: {"file": str(paths[a]), "sha1": bp.sha1_file(paths[a])} for a in self.arms},
                         "bar": BAR_TEXT, "target": points_data["target"], "points": [p["id"] for p in self.points],
                         "prompt_sha1": {p["id"]: {a: p["arms"][a]["prompt_sha1"] for a in self.arms} for p in self.points},
                         "items": [], "errors": 0}

    def plan(self) -> list[tuple[dict[str, Any], str, int, int]]:
        out = []
        for p in self.points:
            seeds = seeds_for(self.sampler, p["turn"], self.n)
            for arm in self.arms:
                for k, s in enumerate(seeds):
                    out.append((p, arm, k, s))
        return out

    def todo(self):
        done = {(i["point"], i["arm"], i["k"]) for i in self.data["items"]}
        return [t for t in self.plan() if (t[0]["id"], t[1], t[2]) not in done]

    def messages(self, point: dict[str, Any], arm: str) -> list[dict[str, Any]]:
        a = point["arms"][arm]
        logged = ps.split_prompt(a["prompt"])
        png = None
        if logged.image_size is not None:
            if not a.get("frame"):
                raise ValueError(f"{point['id']} {arm}: the prompt has a picture but no frame was kept")
            png = (self.out / a["frame"]).read_bytes()
        return ps.messages_for(logged, logged.head, png)

    def save(self) -> None:
        self.data["updated"] = _now()
        self.out.mkdir(parents=True, exist_ok=True)
        tmp = self.results.with_name(self.results.name + ".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        os.replace(tmp, self.results)

    def run(self, client, executor, *, sleep: Callable[[float], None] = time.sleep, stop_after: int | None = None) -> int:
        """Send what is left. 0 done, 1 the server failed too often, 3 stopped by ``stop_after`` (a dry run's crash)."""
        from harness.core.model_client import ModelError
        todo = self.todo()
        total = len(self.plan())
        self.log(f"{total - len(todo)} of {total} replies already in {self.results}; {len(todo)} to go")
        self.save()
        streak = 0
        for n, (p, arm, k, seed) in enumerate(todo):
            if stop_after is not None and n >= stop_after:
                return 3
            item: dict[str, Any] = {"point": p["id"], "turn": p["turn"], "arm": arm, "k": k, "seed": seed}
            try:
                resp, notes = sc.ask(client, self.messages(p, arm), seed=seed, thinking="off", config=self.configs[arm],
                                     sleep=sleep, log=self.log)
                streak = 0
                item.update(raw=resp.text, thinking=getattr(resp, "thinking", "") or "",
                            truncated=bool(getattr(resp, "truncated", False)), prompt_tokens=getattr(resp, "prompt_tokens", None),
                            completion_tokens=getattr(resp, "completion_tokens", None), latency_s=getattr(resp, "latency_s", None),
                            request_options=getattr(resp, "request_options", None), **notes)
            except ModelError as exc:
                streak += 1
                self.data["errors"] = self.data.get("errors", 0) + 1
                item.update(error=str(exc))
                resp = None
            if resp is not None:
                parsed, why = sc.parse(resp.text, bool(getattr(resp, "truncated", False)), self.configs[arm])
                ex = executor(p, arm, parsed.presses) if parsed is not None and executor is not None else None
                item.update(invalid_reason=why, actions=sc._actions_json(parsed), verdict=judge(parsed, why, ex))
                if ex is not None:
                    item.update({k2: ex.get(k2) for k2 in ("actions_text", "executed", "feedback", "stop_event", "before", "after", "exec_error")})
            self.data["items"].append(item)
            self.save()
            v = item.get("verdict") or {}
            self.log(f"[{total - len(todo) + n + 1}/{total}] {p['id']} {arm} k{k}: "
                     + (f"ERROR {item['error']}" if item.get("error") else f"aims_back={v.get('aims_back')} ({v.get('why')})"))
            if streak >= MAX_CONSECUTIVE_ERRORS:
                self.log(f"{streak} requests in a row failed: stopping. Is the server up? Go on with --resume.")
                return 1
        self.data["finished"] = _now()
        self.save()
        return 0


# --------------------------------------------------------------------------------------
# The report
# --------------------------------------------------------------------------------------


def share(items: Sequence[dict[str, Any]], arm: str) -> tuple[int, int]:
    vals = [i["verdict"] for i in items if i["arm"] == arm and i.get("verdict") and i["verdict"].get("scorable")]
    return sum(bool(v["aims_back"]) for v in vals), len(vals)


def turn_sign(items: Sequence[dict[str, Any]], arm: str, base: str) -> dict[str, Any]:
    """Per decision turn, + when ``arm``'s share of aiming back is higher than ``base``'s, - when lower."""
    plus = minus = same = 0
    for pid in sorted({i["point"] for i in items}):
        a = share([i for i in items if i["point"] == pid], arm)
        b = share([i for i in items if i["point"] == pid], base)
        if not a[1] or not b[1]:
            continue
        x, y = a[0] / a[1], b[0] / b[1]
        plus += x > y
        minus += x < y
        same += x == y
    return {"plus": plus, "minus": minus, "same": same, "p": ps.sign_test(plus, minus)}


def format_report(data: dict[str, Any], canned: bool = False) -> str:
    arms = data["arms"]
    base, treat = arms[0], arms[1]
    items = [i for i in data["items"] if not i.get("error")]
    out = [f"B0 (bundle retreat probe){' [canned replies: a test of the machinery, not a result]' if canned else ''}: "
           f"{len(items)} replies, {len(data['points'])} decision turns, target {data['target']!r}", "", BAR_TEXT, "",
           "| arm | replies | valid | aim back (of scorable) | Wilson 95% | tokens (server) |", "|---|---|---|---|---|---|"]
    rates = {}
    for arm in arms:
        its = [i for i in items if i["arm"] == arm]
        valid = sum(bool((i.get("verdict") or {}).get("valid")) for i in its)
        k, n = share(items, arm)
        lo, hi = ps.wilson(k, n)
        toks = [i["prompt_tokens"] for i in its if i.get("prompt_tokens")]
        rates[arm] = (k / n) if n else None
        out.append(f"| {arm} | {len(its)} | {valid} | {k}/{n} = {100 * k / n:.0f}% | {lo:.2f} to {hi:.2f} | "
                   f"{(sum(toks) // len(toks)) if toks else '-'} |" if n else f"| {arm} | {len(its)} | {valid} | 0/0 | - | - |")
    sign = turn_sign(items, treat, base)
    diff = (rates[treat] - rates[base]) if rates[treat] is not None and rates[base] is not None else None
    out += ["", f"{treat} minus {base}: " + ("-" if diff is None else f"{100 * diff:+.0f} points")
            + f"; decision turns where {treat} is higher {sign['plus']}, lower {sign['minus']}, equal {sign['same']}; "
            f"sign test p = {sign['p']:.4f} (two-sided)"]
    met = diff is not None and diff >= BAR - 1e-12 and sign["p"] < 0.05 and sign["plus"] > sign["minus"]
    out += ["", "**B0 bar met: B1 may be run.**" if met else "**B0 bar not met: B1 is not run.**" if not canned else "(canned: no verdict)"]
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------------------
# Dry run and command
# --------------------------------------------------------------------------------------


CANNED = (json.dumps({"reasoning": "canned", "actions": [{"go_to": "Mt. Moon - 1F"}]}),
          json.dumps({"reasoning": "canned", "actions": [{"button": "UP"}]}),
          "not json at all")


class CannedClient:
    """A stand-in for ``ModelClient``: the canned replies in turn; nothing is sent."""

    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, seed, thinking=None, **_kw):
        from harness.core.model_client import ModelResponse
        text = CANNED[self.calls % len(CANNED)]
        self.calls += 1
        return ModelResponse(text=text, thinking="", thinking_source="none", truncated=False, finish_reason="stop",
                             prompt_tokens=None, completion_tokens=None, cached_tokens=None, server_timings=None,
                             latency_s=0.0, attempts=1, raw="", request_options={"seed": seed, "thinking": thinking, "canned": True})


def arm_differences(configs: dict[str, Any]) -> dict[str, list[str]]:
    base = bp.flatten_config(configs[next(iter(configs))])
    return {a: bp.config_diff(base, bp.flatten_config(c)) for a, c in list(configs.items())[1:]}


def dry_run(probe: Probe, executor, sec_per_call: float, out=print) -> int:
    pts = probe.points
    bad = 0
    out(f"Decision turns ({len(pts)}), {len(probe.points_data.get('dropped', []))} dropped:")
    for p in pts:
        s = p["sections"]
        out(f"  {p['id']:<14} {p['test']} turn {p['turn']} at {p['location']}; tokens {', '.join(f'{a} {p['arms'][a]['tokens_est']}' for a in probe.arms)}; "
            f"sections only in {probe.arms[1]}: {', '.join(s['only_in_second']) or '-'}; changed: {', '.join(s['changed']) or '-'}")
    for d in probe.points_data.get("dropped", []):
        out(f"  dropped: {json.dumps(d)}")
    diffs = arm_differences(probe.configs)
    for arm, keys in diffs.items():
        ok = set(keys) <= set(BUNDLE_KEYS)
        bad += not ok
        out(f"Config differences {probe.arms[0]} -> {arm}: {', '.join(keys) or 'none'}" + ("" if ok else "  <- NOT only the bundle's values"))
    allowed = set(BUNDLE_SECTIONS)
    for p in pts:
        extra = set(p["sections"]["only_in_first"]) | (set(p["sections"]["only_in_second"]) - allowed)
        if extra:
            bad += 1
            out(f"  {p['id']}: sections differ that the bundle does not add: {sorted(extra)}")
    if pts:
        p0 = pts[0]
        out(f"\nThe first point, {p0['id']}: sections that differ ({probe.arms[0]} against {probe.arms[1]}):")
        sa, sb = sections_of(p0["arms"][probe.arms[0]]["prompt"]), sections_of(p0["arms"][probe.arms[1]]["prompt"])
        for t in p0["sections"]["only_in_second"]:
            out(f"--- only in {probe.arms[1]}: {t}\n{sb[t].strip()[:600]}")
        for t in p0["sections"]["changed"]:
            out(f"--- changed: {t}\n{probe.arms[0]}: {sa[t].strip()[:300]}\n{probe.arms[1]}: {sb[t].strip()[:300]}")
        for a in probe.arms:
            probe.messages(p0, a)
    out(f"\nBuilt {len(pts) * len(probe.arms)} prompts' messages without error.")
    # the machinery on canned replies: crash halfway, resume
    n = len(probe.plan())
    with tempfile.TemporaryDirectory() as tmp:
        quiet = lambda _s: None   # noqa: E731
        shadow = Path(tmp)
        shutil.copytree(probe.out / "states", shadow / "states", dirs_exist_ok=True) if (probe.out / "states").is_dir() else None
        shutil.copytree(probe.out / "frames", shadow / "frames", dirs_exist_ok=True) if (probe.out / "frames").is_dir() else None
        run_ex = (lambda p, a, presses: executor(p, a, presses)) if executor is not None else None
        p1 = Probe(probe.configs, probe.paths, shadow, probe.points_data, n=probe.n, resume=False, log=quiet)
        c1 = p1.run(CannedClient(), run_ex, sleep=lambda s: None, stop_after=n // 2)
        p2 = Probe(probe.configs, probe.paths, shadow, probe.points_data, n=probe.n, resume=True, log=quiet)
        c2 = p2.run(CannedClient(), run_ex, sleep=lambda s: None)
        data = json.loads((shadow / "results.json").read_text(encoding="utf-8"))
        keys = [(i["point"], i["arm"], i["k"]) for i in data["items"]]
        out(f"\nCanned run: stopped after {n // 2} replies (code {c1}), resumed (code {c2}); {len(keys)} replies, "
            f"{len(set(keys))} distinct, {n} planned.")
        out(format_report(data, canned=True))
        bad += len(keys) != n or len(set(keys)) != n
    out(f"{len(pts)} decision turns x {len(probe.arms)} arms x {probe.n} samples = {n} calls; at ~{sec_per_call:.0f} s a call "
        f"about {n * sec_per_call / 3600:.1f} h. A real run writes {probe.results} after every reply; --resume goes on.")
    return 0 if bad == 0 else 1


def parse_arms(text: str) -> list[tuple[str, Path]]:
    arms = []
    for item in text.split(","):
        name, eq, path = item.strip().partition("=")
        if not eq:
            raise bp.PairsError(f"--arms wants NAME=CONFIG,NAME=CONFIG, got {item!r}")
        p = Path(path)
        arms.append((name, p if p.is_file() else bp.under(ROOT, path)))
    if len(arms) != 2:
        raise bp.PairsError("two arms are compared: Y0=CONFIG,Y1=CONFIG")
    return arms


def main(argv: list[str] | None = None, *, client=None, executor=None, capture=capture_arm,
         upscale_frame=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--groups", default="retreat")
    parser.add_argument("--tests")
    parser.add_argument("--arms", default=",".join(DEFAULT_ARMS))
    parser.add_argument("--n", type=int, default=3, help="samples per decision turn and arm")
    parser.add_argument("--decision-turns", type=int, default=5)
    parser.add_argument("--target", default=DEFAULT_TARGET)
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--from-runs", default=str(ROOT / "runs"))
    parser.add_argument("--source", action="append", default=[], metavar="TEST=TRIAL_DIR")
    parser.add_argument("--rom")
    parser.add_argument("--dry-run", action="store_true", help="send nothing: build, check, play canned replies")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--rebuild", action="store_true", help="make points.json again")
    parser.add_argument("--sec-per-call", type=float, default=SEC_PER_CALL)
    args = parser.parse_args(argv)
    out = Path(args.out)
    try:
        if args.report:
            print(format_report(json.loads((out / "results.json").read_text(encoding="utf-8"))))
            return 0
        from harness.core.config import load_config
        arm_paths = dict(parse_arms(args.arms))
        configs = {a: load_config(p) for a, p in arm_paths.items()}
        points_file = out / "points.json"
        if args.rebuild or not points_file.is_file():
            tests = bp.pick_tests(args.groups if not args.tests else None, args.tests)
            sources = dict(s.split("=", 1) for s in args.source)
            out.mkdir(parents=True, exist_ok=True)
            data = build_points(tests, configs, out, from_runs=Path(args.from_runs), n_decisions=args.decision_turns,
                                target=args.target, sources=sources, capture=capture, upscale_frame=upscale_frame)
            points_file.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
            print(f"wrote {points_file}: {len(data['points'])} decision turns, {len(data['dropped'])} dropped")
        points_data = json.loads(points_file.read_text(encoding="utf-8"))
        if not points_data["points"]:
            print("no decision turns: nothing to probe", file=sys.stderr)
            return 2
        if executor is None:
            rom = args.rom or os.environ.get("POKEMON_ROM") or str(next(iter(configs.values())).run.rom_path)
            if not Path(rom).is_file():
                if args.dry_run:
                    print(f"note: no ROM at {rom}: the dry run does not score the canned replies")
                else:
                    print(f"error: no ROM at {rom} (--rom or POKEMON_ROM): replies cannot be scored", file=sys.stderr)
                    return 2
            else:
                real = Executor(rom, configs)
                executor = lambda p, a, presses: real.run(p, a, presses, out)   # noqa: E731
        if args.dry_run:
            probe = Probe(configs, arm_paths, out, points_data, n=args.n, resume=False, check_results=False)
            return dry_run(probe, executor, args.sec_per_call)
        probe = Probe(configs, arm_paths, out, points_data, n=args.n, resume=args.resume)
    except (bp.PairsError, FileExistsError, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if client is None:
        from harness.core.model_client import ModelClient
        client = ModelClient(configs[probe.arms[0]].model)
    try:
        code = probe.run(client, executor)
    except KeyboardInterrupt:
        print(f"\nstopped; {len(probe.data['items'])} replies are in {probe.results}; go on with --resume", file=sys.stderr)
        return 130
    print()
    print(format_report(probe.data))
    print(f"wrote {probe.results}")
    return code


if __name__ == "__main__":
    sys.exit(main())
