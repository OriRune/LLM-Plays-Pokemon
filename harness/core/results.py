"""The results page: every run folder side by side (WP5.3).

The experiment asks how small a model can be at each level of help. After a dozen runs of several
models and configs nothing showed them together, so ``python -m harness results [RUNS_DIR]`` reads the
run folders (and only reads them) and writes one page: a ladder of the models, one row per chain of
runs, optional probe scores, and the folders that could not be read.

What it reads, and nothing else: ``run.json``, ``trial.json``, ``config.toml``, ``turns.jsonl`` (a
line at a time, so a hundred runs of two thousand turns need no more memory than one turn record
keeps), and the ``--json`` files of ``tools/probe_map.py`` and ``tools/probe_vision.py``. It never
imports the game side and never calls a model.

Chains. A run resumed from another run's save is one game, so a run and the runs resumed from it
are one row. A run that was resumed from and went on by itself past the resume point (a branch) gets a
row of its own, so no turn that was played is left out. ``harness.core.story.follow_chain`` finds the
earlier runs, as the audit tool does; a link whose run folder is gone ends the chain and the row says so.

Milestone names come from the records (``milestones_new``), never from a list here. To say which
milestone is furthest, the names are put in the order the chains reached them (a name that was
reached before another in most chains that have both comes first).

Probe files. ``tools/probe_vision.py --json`` writes ``{"args": {...}, "items": [{"state", "kind",
"condition", "score", ...}]}``. ``tools/probe_map.py`` has no ``--json`` yet; this module reads
``{"model": NAME, "results": [{"state", "style", "kind", "right"}]}`` (``items`` and a nested
``question.kind`` are also accepted), which is what that tool should write. A probe's model is its
top-level ``model``, else the ``[model] name`` of the config in ``args.config`` when that file still
exists, else the config's file name. Where a model has several files of one kind the newest counts.

Output: ``build_report`` gathers the numbers, ``render_markdown`` and ``render_html`` print the same
document. The HTML is one file with plain CSS and no scripts.
"""
from __future__ import annotations

import html
import json
import re
import statistics
import time
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from itertools import combinations
from pathlib import Path
from typing import Any, Iterable, Iterator

from harness.core.config import HELP_SWITCHES, PRESETS
from harness.core.runlog import ASSISTING_KINDS
from harness.core.story import follow_chain

__all__ = [
    "Chain",
    "ProbeScores",
    "ResultsReport",
    "Unit",
    "build_report",
    "load_unit",
    "milestone_order",
    "read_probes",
    "render_html",
    "render_markdown",
]

#: A trial with no ``trial.json`` whose log changed this recently is called running, not unfinished.
RUNNING_WITHIN_S = 15 * 60

#: A run that went on after the turn another run resumed from has a row of its own when it played at
#: least this many more turns; fewer are named in the notes of the chain that used the earlier turns.
BRANCH_MIN_TURNS = 10

_DATE = re.compile(r"(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})")


# --------------------------------------------------------------------------
# One trial folder, boiled down
# --------------------------------------------------------------------------


@dataclass
class Unit:
    """One trial folder: its small per-turn records and the files around it."""

    path: Path
    run_json: dict[str, Any] = field(default_factory=dict)
    trial_json: dict[str, Any] | None = None
    config: dict[str, Any] | None = None
    turns: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    modified: float | None = None

    @property
    def run(self) -> str:
        return self.path.parent.name

    @property
    def label(self) -> str:
        return f"{self.run}/{self.path.name}"

    @property
    def model(self) -> str:
        name = ((self.config or {}).get("model") or {}).get("name")
        return str(name) if name else "?"


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _read_toml(path: Path) -> dict[str, Any] | None:
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return None


def _epoch(text: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(text)).timestamp()
    except (TypeError, ValueError):
        return None


def _thinking_counts(calls: Any) -> tuple[int, int]:
    """``(calls that thought, of them cut)`` from a list of ``model_calls`` entries."""
    thought = cut = 0
    if isinstance(calls, list):
        for c in calls:
            if isinstance(c, dict) and c.get("thinking_level") not in (None, "off"):
                thought += 1
                cut += bool(c.get("thinking_cut"))
    return thought, cut


def _compact(r: dict[str, Any]) -> dict[str, Any]:
    """The few numbers of a turn record the page needs (the prompt and the rest are dropped)."""
    extra = r.get("extra") if isinstance(r.get("extra"), dict) else {}
    stuck = extra.get("stuck") if isinstance(extra.get("stuck"), dict) else {}
    events = stuck.get("events") if isinstance(stuck.get("events"), list) else []
    reasons = [a.get("invalid_reason") for a in (r.get("attempts") or []) if isinstance(a, dict) and a.get("invalid_reason")]
    if r.get("invalid_reason"):
        reasons.append(r["invalid_reason"])
    refl = extra.get("reflection")
    refl_state, refl_latency, refl_calls = None, 0.0, None
    if isinstance(refl, dict):
        refl_state = "notrun" if "skipped" in refl else ("failed" if refl.get("invalid_reason") else "ok")
        refl_latency = float(refl.get("latency_s") or 0.0)
        refl_calls = refl.get("model_calls")
    think, cut = _thinking_counts(extra.get("model_calls"))
    rt, rc = _thinking_counts(refl_calls)
    intervention = r.get("intervention") if isinstance(r.get("intervention"), dict) else {}
    kind = intervention.get("kind")
    return {
        "turn": r.get("turn"),
        "time": _epoch(r.get("time")),
        "manual": kind == "manual",
        "assist": kind in ASSISTING_KINDS,
        "skipped": bool(r.get("skipped")),
        "reasons": reasons,
        "events": [e for e in events if isinstance(e, str)],
        "latency": r.get("latency_s") if isinstance(r.get("latency_s"), (int, float)) else None,
        "ptok": r.get("prompt_tokens") if isinstance(r.get("prompt_tokens"), int) else None,
        "new": [m for m in (r.get("milestones_new") or []) if isinstance(m, str)],
        "refl": refl_state,
        "refl_latency": refl_latency,
        "think": think + rt,
        "cut": cut + rc,
        "gap": None,
    }


def _stream_turns(path: Path) -> Iterator[tuple[dict[str, Any] | None, bool]]:
    """Each line of ``turns.jsonl`` as ``(record or None when it did not parse, is_last_line)``."""
    previous: bytes | None = None
    with open(path, "rb") as fh:
        for line in fh:
            if previous is not None:
                yield _loads(previous), False
            previous = line
    if previous is not None:
        yield _loads(previous), True


def _loads(line: bytes) -> dict[str, Any] | None:
    if not line.strip():
        return {}
    try:
        obj = json.loads(line)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def load_unit(trial_dir: Path | str) -> Unit:
    """Read one trial folder. Never raises for damaged content; ``problems`` says what was skipped."""
    trial_dir = Path(trial_dir)
    unit = Unit(path=trial_dir)
    run_dir = trial_dir.parent
    rj = _read_json(run_dir / "run.json")
    unit.run_json = rj if isinstance(rj, dict) else {}
    tj = _read_json(trial_dir / "trial.json")
    unit.trial_json = tj if isinstance(tj, dict) else None
    unit.config = _read_toml(run_dir / "config.toml")
    if unit.config is None:
        unit.problems.append("no readable config.toml, so the model and the help are unknown")
    turns_path = trial_dir / "turns.jsonl"
    try:
        unit.modified = turns_path.stat().st_mtime
    except OSError:
        return unit
    bad = 0
    torn = False
    previous_time: float | None = None
    for obj, last in _stream_turns(turns_path):
        if obj is None:
            if last:
                torn = True
            else:
                bad += 1
            continue
        if not obj:
            continue  # a blank line
        if not isinstance(obj.get("turn"), int):
            bad += 1
            continue
        c = _compact(obj)
        if previous_time is not None and c["time"] is not None and c["time"] >= previous_time:
            c["gap"] = c["time"] - previous_time
        if c["time"] is not None:
            previous_time = c["time"]
        unit.turns.append(c)
    if bad:
        unit.problems.append(f"{bad} unreadable line(s) in turns.jsonl left out")
    if torn:
        unit.problems.append("the last line of turns.jsonl is torn and was left out")
    return unit


# --------------------------------------------------------------------------
# Chains
# --------------------------------------------------------------------------


@dataclass
class Chain:
    """One game: a trial and the trials it was resumed from, as far as it used them."""

    n: int = 0
    units: list[Unit] = field(default_factory=list)
    limits: list[int | None] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    branch: bool = False
    turns: list[dict[str, Any]] = field(default_factory=list)
    config_file: str = "-"

    @property
    def last(self) -> Unit:
        return self.units[-1]

    @property
    def first(self) -> Unit:
        return self.units[0]

    @property
    def models(self) -> list[str]:
        out: list[str] = []
        for u in self.units:
            if u.model not in out:
                out.append(u.model)
        return out

    @property
    def model(self) -> str:
        return short_model("→".join(self.models)) if len(self.models) > 1 else short_model(self.models[0])

    @property
    def ladder_model(self) -> str:
        return short_model(self.last.model)

    # --- numbers ---------------------------------------------------------

    @property
    def milestones(self) -> dict[str, int]:
        found: dict[str, int] = {}
        for t in self.turns:
            for name in t["new"]:
                found.setdefault(name, t["turn"])
        return found

    @property
    def model_turns(self) -> list[dict[str, Any]]:
        return [t for t in self.turns if not t["manual"]]

    @property
    def skipped(self) -> int:
        return sum(t["skipped"] for t in self.model_turns)

    @property
    def invalid(self) -> Counter[str]:
        c: Counter[str] = Counter()
        for t in self.model_turns:
            c.update(t["reasons"])
        return c

    @property
    def notices(self) -> tuple[int, int, int]:
        c: Counter[str] = Counter()
        for t in self.model_turns:
            c.update(t["events"])
        return c["area"], c["nudge"], c["escalation"]

    @property
    def reflections(self) -> tuple[int, int, int]:
        c = Counter(t["refl"] for t in self.model_turns if t["refl"])
        return c["ok"], c["failed"], c["notrun"]

    @property
    def thinking(self) -> tuple[int, int]:
        return sum(t["think"] for t in self.model_turns), sum(t["cut"] for t in self.model_turns)

    @property
    def model_time_s(self) -> float:
        return sum((t["latency"] or 0.0) + t["refl_latency"] for t in self.model_turns)

    @property
    def seconds_per_turn(self) -> float | None:
        gaps = [t["gap"] for t in self.turns if t["gap"] is not None]
        return statistics.median(gaps) if gaps else None

    @property
    def prompt_tokens(self) -> float | None:
        values = [t["ptok"] for t in self.model_turns if t["ptok"] is not None]
        return statistics.median(values) if values else None

    @property
    def assisted(self) -> bool:
        if any(t["assist"] for t in self.turns):
            return True
        return any(bool((u.trial_json or {}).get("assisted")) for u in self.units)

    @property
    def end(self) -> str:
        tj = self.last.trial_json
        if tj is not None:
            reason = tj.get("end_reason")
            return str(reason) if reason else "ended"
        if self.last.modified is not None and time.time() - self.last.modified <= RUNNING_WITHIN_S:
            return "running"
        return "unfinished (no trial.json)"

    @property
    def commit(self) -> str:
        out: list[str] = []
        for u in self.units:
            prov = u.run_json.get("provenance") if isinstance(u.run_json.get("provenance"), dict) else {}
            sha = str(prov.get("harness_git_commit") or "")[:7]
            if sha and prov.get("harness_git_dirty"):
                sha += "*"
            if sha and sha not in out:
                out.append(sha)
        return "→".join(out) or "?"

    @property
    def dates(self) -> str:
        a, b = _run_date(self.first.run), _run_date(self.last.run)
        if a is None:
            return "?"
        if b is None or b == a:
            return a
        return f"{a} → {b[5:] if a[:4] == b[:4] else b}"

    @property
    def help(self) -> str:
        sigs = [help_summary(u.config) for u in self.units if u.config is not None]
        if not sigs:
            return "?"
        text = sigs[-1]
        if len(set(sigs)) > 1:
            text += " (changed along the chain)"
        return text

    @property
    def start_scenario(self) -> str:
        scenario = self.first.run_json.get("scenario")
        return str(scenario.get("name")) if isinstance(scenario, dict) and scenario.get("name") else "?"


def short_model(name: str) -> str:
    """The model name without its folder and ``.gguf``."""
    parts = [Path(p).name for p in name.split("→")]
    return "→".join(p[:-5] if p.lower().endswith(".gguf") else p for p in parts)


def _run_date(run_name: str) -> str | None:
    m = _DATE.match(run_name)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None


def help_summary(cfg: dict[str, Any]) -> str:
    """What differs from the ``full`` preset, as one line: the preset when it is another one, the
    switches turned on (``+name``) or off (``-name``) against that preset, the thinking setting and
    cap, ``prompt.map_style`` when it is not the grid. A switch the config does not list is off."""
    table = cfg.get("help") if isinstance(cfg.get("help"), dict) else {}
    preset = str(table.get("preset") or "full")
    base = PRESETS.get(preset) or PRESETS["full"]
    parts: list[str] = []
    if preset != "full":
        parts.append(f"preset {preset}")
    for name in HELP_SWITCHES:
        value = bool(table.get(name, False))
        if value and not base.get(name, False):
            parts.append(f"+{name}")
        elif base.get(name, False) and not value:
            parts.append(f"-{name}")
    model = cfg.get("model") if isinstance(cfg.get("model"), dict) else {}
    level = str(model.get("thinking") or "off")
    if level == "off":
        parts.append("think off")
    else:
        cap = model.get("thinking_max_tokens")
        text = f"think {level}" + (f"/{cap}" if cap else "")
        if model.get("thinking_reflections") not in (None, "all"):
            text += f" refl={model['thinking_reflections']}"
        parts.append(text)
    prompt = cfg.get("prompt") if isinstance(cfg.get("prompt"), dict) else {}
    if prompt.get("map_style") not in (None, "grid"):
        parts.append(f"map {prompt['map_style']}")
    return " ".join(parts)


def milestone_order(chains: Iterable[Chain]) -> list[str]:
    """Milestone names in the order games reach them. ``a`` comes before ``b`` when, in more of the
    chains that reached both, ``a`` came first. The names are then sorted so that every such
    "before" holds, and where the chains say nothing (two names no chain reached together) the one
    reached earlier on average in turn numbers goes first. A contradiction (a cycle) is broken the
    same way."""
    reached = [c.milestones for c in chains]
    names = sorted({n for m in reached for n in m})
    if not names:
        return []
    mean_turn = {n: statistics.mean(m[n] for m in reached if n in m) for n in names}
    before: dict[str, set[str]] = {n: set() for n in names}  # name -> names that must come first
    for a, b in combinations(names, 2):
        first = sum(1 for m in reached if a in m and b in m and m[a] < m[b])
        second = sum(1 for m in reached if a in m and b in m and m[a] > m[b])
        if first > second:
            before[b].add(a)
        elif second > first:
            before[a].add(b)
    out: list[str] = []
    left = set(names)
    while left:
        ready = [n for n in left if not (before[n] & left)]
        pool = ready or sorted(left, key=lambda n: len(before[n] & left))[:1]  # a cycle: fewest waiting on others
        pick = min(pool, key=lambda n: (mean_turn[n], n))
        out.append(pick)
        left.discard(pick)
    return out


# --------------------------------------------------------------------------
# Which config file a run came from
# --------------------------------------------------------------------------

#: Keys a command line can change or that name this machine; never compared.
_IGNORED = {("model", "base_url"), ("model", "api_key_env"), ("model", "allow_remote_url")}


def _load_configs(configs_dir: Path | None) -> list[tuple[str, dict[str, Any]]]:
    out = []
    if configs_dir is not None and configs_dir.is_dir():
        for path in sorted(configs_dir.glob("*.toml")):
            data = _read_toml(path)
            if isinstance(data, dict):
                out.append((path.name, data))
    return out


def _effective_help(table: dict[str, Any]) -> dict[str, bool]:
    base = PRESETS.get(str(table.get("preset") or "full"), PRESETS["full"])
    return {n: bool(table.get(n, base.get(n, False))) for n in HELP_SWITCHES}


def guess_config_file(
    run_cfg: dict[str, Any] | None,
    candidates: list[tuple[str, dict[str, Any]]],
    run_json: dict[str, Any],
) -> str:
    """The config file a run was started from. ``run.json`` may name it (``config_file``); the
    harness has not recorded it so far, so otherwise the files in ``configs/`` are compared with the
    run's saved config: a file matches when the help switches it gives (preset included) come out the
    same and every model, prompt, stuck, story and walk key it sets has the run's value. The files with
    the most keys that match are named, marked ``~`` because the file may have changed since."""
    for key in ("config_file", "config_path", "config"):
        v = run_json.get(key)
        if isinstance(v, str) and v:
            return Path(v).name
    if not run_cfg or not candidates:
        return "-"
    run_help = {n: bool((run_cfg.get("help") or {}).get(n, False)) for n in HELP_SWITCHES}
    scored: list[tuple[int, str]] = []
    for name, cfg in candidates:
        if _effective_help(cfg.get("help") or {}) != run_help:
            continue
        keys = 0
        ok = True
        for section in ("model", "prompt", "stuck", "story", "walk"):
            mine = cfg.get(section)
            theirs = run_cfg.get(section) or {}
            for k, v in (mine.items() if isinstance(mine, dict) else []):
                if (section, k) in _IGNORED:
                    continue
                if theirs.get(k) != v:
                    ok = False
                    break
                keys += 1
            if not ok:
                break
        if ok:
            scored.append((keys, name))
    if not scored:
        return "-"
    top = max(k for k, _ in scored)
    names = sorted(n for k, n in scored if k == top)
    return "~" + ", ".join(names[:2]) + (f" (+{len(names) - 2})" if len(names) > 2 else "")


# --------------------------------------------------------------------------
# Probes
# --------------------------------------------------------------------------


@dataclass
class ProbeScores:
    """Scores of one model. ``map``: style to ``(right, asked)``. ``vision``: condition to
    ``(right, asked)``. ``conflict``: ``image``/``text``/``neither``/``unscorable`` counts."""

    model: str
    map: dict[str, tuple[int, int]] = field(default_factory=dict)
    vision: dict[str, tuple[int, int]] = field(default_factory=dict)
    conflict: dict[str, int] = field(default_factory=dict)
    files: list[str] = field(default_factory=list)


def _probe_model(data: dict[str, Any], probes_dir: Path, path: Path) -> str:
    named = data.get("model")
    if isinstance(named, str) and named:
        return short_model(named)
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    if isinstance(meta.get("model"), str) and meta["model"]:  # tools/probe_map.py --json
        return short_model(meta["model"])
    args = data.get("args") if isinstance(data.get("args"), dict) else {}
    config = args.get("config")
    if isinstance(config, str) and config:
        for candidate in (Path(config), probes_dir / config, probes_dir.parent / config):
            cfg = _read_toml(candidate) if candidate.is_file() else None
            name = ((cfg or {}).get("model") or {}).get("name")
            if isinstance(name, str) and name:
                return short_model(name)
        return Path(config).stem
    return path.stem


def read_probes(probes_dir: Path | str, notes: list[str] | None = None) -> dict[str, ProbeScores]:
    """The newest probe file of each kind per model. A file that does not parse, or has neither a
    map nor a vision shape, is named in ``notes`` and left out."""
    probes_dir = Path(probes_dir)
    notes = notes if notes is not None else []
    files = sorted((p for p in probes_dir.rglob("*.json") if p.is_file()), key=lambda p: (p.stat().st_mtime, p.name))
    newest: dict[tuple[str, str], tuple[Path, list[dict[str, Any]]]] = {}
    for path in files:
        data = _read_json(path)
        if not isinstance(data, dict):
            notes.append(f"{path.name}: not a probe file (not a JSON object)")
            continue
        raw = data.get("items") if isinstance(data.get("items"), list) else data.get("results")
        items = [i for i in raw if isinstance(i, dict)] if isinstance(raw, list) else []
        kind = None
        if any("condition" in i for i in items):
            kind = "vision"
        elif any("style" in i for i in items):
            kind = "map"
        if kind is None:
            notes.append(f"{path.name}: no probe items found (empty, or not a probe_map / probe_vision file)")
            continue
        newest[(_probe_model(data, probes_dir, path), kind)] = (path, items)
    out: dict[str, ProbeScores] = {}
    for (model, kind), (path, items) in sorted(newest.items()):
        scores = out.setdefault(model, ProbeScores(model))
        scores.files.append(path.name)
        if kind == "map":
            for style in sorted({str(i.get("style")) for i in items if i.get("style")}):
                rs = [i for i in items if i.get("style") == style]
                scores.map[style] = (sum(bool(i.get("right")) for i in rs), len(rs))
        else:
            for cond in ("image", "text", "both", "blank"):
                cs = [i for i in items if i.get("condition") == cond]
                if cs:
                    scores.vision[cond] = (sum(i.get("score") == "right" for i in cs), len(cs))
            conflicts = [i for i in items if i.get("condition") == "conflict"]
            if conflicts:
                scores.conflict = {s: sum(i.get("score") == s for i in conflicts) for s in ("image", "text", "neither", "unscorable")}
    return out


def _model_matches(a: str, b: str) -> bool:
    a, b = a.lower(), b.lower()
    return a == b or a in b or b in a


# --------------------------------------------------------------------------
# Gathering
# --------------------------------------------------------------------------


@dataclass
class ResultsReport:
    runs_dir: Path
    chains: list[Chain] = field(default_factory=list)
    unreadable: list[tuple[str, str]] = field(default_factory=list)
    run_folders: int = 0
    order: list[str] = field(default_factory=list)
    probes: dict[str, ProbeScores] = field(default_factory=dict)
    probe_notes: list[str] = field(default_factory=list)
    since: str | None = None
    hidden_by_since: int = 0

    def best_chains(self) -> list[Chain]:
        """The best chain of each model: furthest milestone, then fewest turns to it, then most turns."""
        rank = {n: i for i, n in enumerate(self.order)}
        best: dict[str, Chain] = {}

        def key(c: Chain) -> tuple[int, int, int]:
            ms = c.milestones
            if not ms:
                return (-1, 0, -len(c.turns))
            top = max(ms, key=lambda n: rank.get(n, -1))
            return (-rank.get(top, -1), ms[top], -len(c.turns))

        for c in self.chains:
            m = c.ladder_model
            if m not in best or key(c) < key(best[m]):
                best[m] = c
        return sorted(best.values(), key=lambda c: (key(c), c.ladder_model))

    def furthest(self, chain: Chain) -> tuple[str, int] | None:
        ms = chain.milestones
        if not ms:
            return None
        rank = {n: i for i, n in enumerate(self.order)}
        top = max(ms, key=lambda n: rank.get(n, -1))
        return top, ms[top]


def _trial_folders(run_dir: Path) -> list[Path]:
    found = []
    try:
        children = list(run_dir.iterdir())
    except OSError:
        return []
    for child in children:
        name = child.name
        if child.is_dir() and name.startswith("trial_") and name[6:].isdigit():
            found.append((int(name[6:]), child))
    return [p for _, p in sorted(found)]


def _run_date_key(run_name: str) -> str:
    m = _DATE.match(run_name)
    return "".join(m.groups()[:3]) if m else ""


def build_report(
    runs_dir: Path | str,
    *,
    since: str | None = None,
    probes_dir: Path | str | None = None,
    configs_dir: Path | str | None = None,
) -> ResultsReport:
    """Read every run folder under ``runs_dir`` (``since``: ``YYYYMMDD``, leaves out chains whose last
    run is older), the probe files under ``probes_dir`` and, to name each run's config file when the
    run folder does not, the ``*.toml`` files in ``configs_dir`` (default ``configs/`` beside the
    runs folder)."""
    runs_dir = Path(runs_dir)
    candidates = _load_configs(Path(configs_dir) if configs_dir is not None else runs_dir.resolve().parent / "configs")
    report = ResultsReport(runs_dir, since=since)
    cache: dict[Path, Unit] = {}
    leaves: list[Path] = []
    branch_limit: dict[Path, int] = {}
    unreadable_all: list[tuple[str, str]] = []

    def unit_of(path: Path) -> Unit:
        key = path.resolve()
        if key not in cache:
            cache[key] = load_unit(path)
        return cache[key]

    for run_dir in sorted(p for p in runs_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
        if run_dir.name == "bench" and not (run_dir / "run.json").exists():
            continue  # tools/bench.py's runs (WP5.4): reported by `bench.py report`, not here
        report.run_folders += 1
        trials = _trial_folders(run_dir)
        if not trials:
            reason = "no trial folder: the run never started a trial" if (run_dir / "config.toml").exists() or (run_dir / "run.json").exists() \
                else "no run.json, config.toml or trial folder: not a run folder"
            unreadable_all.append((run_dir.name, reason))
            continue
        for trial in trials:
            if not (trial / "turns.jsonl").is_file():
                unreadable_all.append((f"{run_dir.name}/{trial.name}", "no turns.jsonl: the trial never logged a turn"))
                continue
            unit = unit_of(trial)
            if not unit.turns:
                unreadable_all.append((unit.label, "turns.jsonl holds no readable turn" + (f" ({'; '.join(unit.problems)})" if unit.problems else "")))
                continue
            leaves.append(trial)

    # which trials were resumed from, and up to which turn
    chains_of: dict[Path, tuple[list[tuple[Path, int | None]], list[str]]] = {}
    for trial in leaves:
        chain, notes = follow_chain(trial)
        chains_of[trial] = (chain, notes)
        for path, limit in chain:
            if limit is not None:
                key = path.resolve()
                branch_limit[key] = max(branch_limit.get(key, 0), limit)

    wanted: list[tuple[Path, bool]] = []
    tails: list[tuple[str, int, int]] = []
    for trial in leaves:
        key = trial.resolve()
        if key not in branch_limit:
            wanted.append((trial, False))
        else:
            unit = unit_of(trial)
            tail = sum(1 for t in unit.turns if t["turn"] > branch_limit[key])
            if tail >= BRANCH_MIN_TURNS:
                wanted.append((trial, True))  # it was played on past where it was resumed from
            elif tail:
                tails.append((unit.label, tail, branch_limit[key]))

    chains: list[Chain] = []
    for trial, is_branch in wanted:
        segments, notes = chains_of[trial]
        chain = Chain(branch=is_branch, notes=list(notes))
        merged: dict[int, dict[str, Any]] = {}
        for path, limit in segments:
            unit = unit_of(path)
            chain.units.append(unit)
            chain.limits.append(limit)
            for t in unit.turns:
                if limit is None or t["turn"] <= limit:
                    merged[t["turn"]] = t
            for p in unit.problems:
                chain.notes.append(f"{unit.label}: {p}")
        chain.turns = [merged[k] for k in sorted(merged)]
        for label, n, at in tails:
            if any(u.label == label for u in chain.units[:-1]):
                chain.notes.append(f"{label} went on for {n} more turn(s) after turn {at}, where this chain left it; they are in no row")
        chain.config_file = guess_config_file(chain.last.config, candidates, chain.last.run_json)
        chains.append(chain)

    chains.sort(key=lambda c: (c.first.run[:15], c.last.label))
    if since:
        keep = [c for c in chains if _run_date_key(c.last.run) >= since]
        report.hidden_by_since = len(chains) - len(keep)
        chains = keep
        unreadable_all = [(n, r) for n, r in unreadable_all if _run_date_key(n.split("/")[0]) >= since]
    for i, c in enumerate(chains, 1):
        c.n = i
    report.chains = chains
    report.unreadable = unreadable_all
    report.order = milestone_order(chains)
    if probes_dir is not None:
        report.probes = read_probes(probes_dir, report.probe_notes)
    return report


# --------------------------------------------------------------------------
# The document
# --------------------------------------------------------------------------


@dataclass
class Table:
    headers: list[str]
    rows: list[list[str]]


@dataclass
class Section:
    title: str
    intro: list[str] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _duration(seconds: float) -> str:
    s = int(round(seconds))
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m{s % 60:02d}s"
    return f"{s // 3600}h{(s % 3600) // 60:02d}m"


def _share(right: int, asked: int) -> str:
    return f"{right}/{asked} ({right / asked:.0%})" if asked else "-"


def _milestones_text(ms: dict[str, int]) -> str:
    return ", ".join(f"{n}@{t}" for n, t in sorted(ms.items(), key=lambda kv: kv[1])) or "none"


def document(report: ResultsReport) -> tuple[str, list[str], list[Section]]:
    """The title, the lines under it and the sections; both renderers print this."""
    title = "Results"
    head = [
        f"Runs folder: `{report.runs_dir}`. {len(report.chains)} chain(s) from {report.run_folders} run folder(s)"
        + (f"; {len(report.unreadable)} could not be read (listed last)" if report.unreadable else "")
        + (f"; {report.hidden_by_since} chain(s) older than {report.since} not shown" if report.hidden_by_since else "")
        + ".",
        "A chain is a run and the runs resumed from it: one game. Turn numbers in a chain continue across its runs.",
    ]
    sections: list[Section] = []

    # ladder
    best = report.best_chains()
    ladder = Section(
        "Ladder: how far each model got",
        ["Each model's best chain: the furthest milestone, then the fewest turns to it."],
    )
    rows = []
    for c in best:
        far = report.furthest(c)
        same = [x for x in report.chains if x.ladder_model == c.ladder_model]
        rows.append([
            c.ladder_model,
            f"{far[0]} (turn {far[1]})" if far else "none yet",
            str(len(c.milestones)),
            str(len(c.turns)),
            f"#{c.n}",
            c.help,
            str(len(same)),
        ])
    ladder.tables.append(Table(["model", "furthest milestone", "milestones", "turns", "chain", "help", "chains of this model"], rows))
    if report.order:
        ladder.notes.append("Milestones in the order games reach them: " + ", ".join(report.order) + ".")
    sections.append(ladder)

    # chains, progress
    prog = Section("Chains: what was run and how far it got")
    prog_rows = []
    for c in report.chains:
        prog_rows.append([
            f"#{c.n}", c.dates, c.model, c.config_file, c.help, str(len(c.turns)), _milestones_text(c.milestones),
            c.end, "yes" if c.assisted else "no", c.commit,
        ])
    prog.tables.append(Table(["#", "date", "model", "config", "help vs full", "turns", "milestones (turn)", "end", "assisted", "commit"], prog_rows))
    prog.notes.append(
        "Help: the preset when it is not `full`, then switches on (+) or off (-) against that preset, the thinking level "
        "and cap, and the map style when it is not the grid. The config file is the one `run.json` names (`config_file`); "
        "runs before Nov 29, 2026 recorded none, so a name with `~` is a file in `configs/` whose settings match the run's saved config, "
        "and `-` means none does."
    )
    sections.append(prog)

    # chains, health
    health = Section("Chains: how the model and the harness behaved")
    hrows = []
    for c in report.chains:
        mt = c.model_turns
        sk = c.skipped
        inv = c.invalid
        area, nudge, esc = c.notices
        ok, bad, notrun = c.reflections
        think, cut = c.thinking
        spt = c.seconds_per_turn
        ptok = c.prompt_tokens
        hrows.append([
            f"#{c.n}",
            f"{sk} ({sk / len(mt):.0%})" if mt else "-",
            ", ".join(f"{k} {v}" for k, v in sorted(inv.items())) or "none",
            f"{area}/{nudge}/{esc}",
            f"{ok}/{bad}" + (f" (+{notrun} not run)" if notrun else ""),
            f"{think} ({cut} cut)",
            _duration(c.model_time_s),
            f"{spt:.1f}" if spt is not None else "-",
            f"{ptok:.0f}" if ptok is not None else "-",
        ])
    health.tables.append(Table(
        ["#", "skipped (share)", "invalid reasons", "notices area/nudge/esc", "reflections ok/failed", "thinking calls (cut)",
         "model time", "median s/turn", "median prompt tokens"], hrows))
    health.notes.append(
        "Invalid reasons count every rejected call (retried or skipped), server failures included. Model time is the sum of "
        "play-call and reflection latency. Median s/turn is the wall-clock gap between turns, so it includes reflection, "
        "story and waits. Turns an operator played by hand are counted in `turns` but not in the model columns."
    )
    sections.append(health)

    legend = Section("Which runs are in each chain")
    lrows = []
    for c in report.chains:
        parts = []
        for u, limit in zip(c.units, c.limits):
            parts.append(u.label + (f" (to turn {limit})" if limit is not None else ""))
        text = " → ".join(parts)
        if c.branch:
            text += "  [branch: this run went on past the turn another run resumed from]"
        lrows.append([f"#{c.n}", c.start_scenario, text])
    legend.tables.append(Table(["#", "first scenario", "run folders (oldest first)"], lrows))
    for c in report.chains:
        for n in c.notes:
            legend.notes.append(f"#{c.n}: {n}")
    sections.append(legend)

    # probes
    if report.probes or report.probe_notes:
        pr = Section("Probe scores")
        pr.intro.append("From `tools/probe_map.py` and `tools/probe_vision.py` (`--json` files). Shares are right / asked.")
        run_models = {c.ladder_model for c in report.chains}
        prow = []
        for model, s in sorted(report.probes.items()):
            matched = next((m for m in sorted(run_models) if _model_matches(model, m)), None)
            conflict = s.conflict
            scored = sum(conflict.get(k, 0) for k in ("image", "text", "neither"))
            prow.append([
                model + ("" if matched else " (no run of this model)"),
                "; ".join(f"{st} {_share(*v)}" for st, v in sorted(s.map.items())) or "-",
                "; ".join(f"{cd} {_share(*s.vision[cd])}" for cd in ("image", "text", "both", "blank") if cd in s.vision) or "-",
                (f"image {conflict.get('image', 0)}, text {conflict.get('text', 0)}, neither {conflict.get('neither', 0)}"
                 + (f" of {scored}" if scored else "")
                 + (f" (+{conflict['unscorable']} unscorable)" if conflict.get("unscorable") else "")) if conflict else "-",
            ])
        pr.tables.append(Table(["model", "map reading, right per style", "vision, right per condition", "vision conflict: whose answer"], prow))
        pr.notes.extend(report.probe_notes)
        sections.append(pr)

    # unreadable
    if report.unreadable:
        un = Section("Could not be read")
        un.tables.append(Table(["folder", "reason"], [[n, r] for n, r in report.unreadable]))
        sections.append(un)
    return title, head, sections


# --------------------------------------------------------------------------
# Markdown and HTML
# --------------------------------------------------------------------------


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def _md_table(t: Table) -> list[str]:
    rows = [[_cell(c) for c in r] for r in t.rows]
    headers = [_cell(h) for h in t.headers]
    widths = [max([len(h)] + [len(r[i]) for r in rows]) for i, h in enumerate(headers)]

    def line(cells: list[str]) -> str:
        return "| " + " | ".join(c.ljust(w) for c, w in zip(cells, widths)) + " |"

    return [line(headers), "| " + " | ".join("-" * w for w in widths) + " |", *[line(r) for r in rows]]


def render_markdown(report: ResultsReport) -> str:
    title, head, sections = document(report)
    out = [f"# {title}", ""]
    for line in head:
        out += [line, ""]
    for s in sections:
        out += [f"## {s.title}", ""]
        for line in s.intro:
            out += [line, ""]
        for t in s.tables:
            out += [*_md_table(t), ""]
        for n in s.notes:
            out += [f"- {n}"]
        if s.notes:
            out.append("")
    return "\n".join(out).rstrip() + "\n"


_CSS = (
    "body{font:14px/1.45 system-ui,sans-serif;margin:2rem auto;max-width:96rem;padding:0 1rem;color:#1c1c1c;background:#fff}"
    "h1{font-size:1.6rem}h2{font-size:1.15rem;margin-top:2rem;border-bottom:1px solid #ccc;padding-bottom:.2rem}"
    "table{border-collapse:collapse;margin:.6rem 0;font-size:13px}"
    "th,td{border:1px solid #ccc;padding:.25rem .5rem;text-align:left;vertical-align:top}"
    "th{background:#f0f0f0}tr:nth-child(even) td{background:#fafafa}code{background:#f0f0f0;padding:0 .2rem}"
    "li{margin:.2rem 0}"
    "@media (prefers-color-scheme:dark){body{background:#181818;color:#e4e4e4}h2{border-color:#444}"
    "th,td{border-color:#444}th{background:#262626}tr:nth-child(even) td{background:#1e1e1e}code{background:#262626}}"
)


def _inline(text: str) -> str:
    out = html.escape(text)
    return re.sub(r"`([^`]*)`", r"<code>\1</code>", out)


def render_html(report: ResultsReport) -> str:
    title, head, sections = document(report)
    out = [
        "<!doctype html>", '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f"<title>{html.escape(title)}</title><style>{_CSS}</style></head><body>", f"<h1>{html.escape(title)}</h1>",
    ]
    out += [f"<p>{_inline(line)}</p>" for line in head]
    for s in sections:
        out.append(f"<h2>{html.escape(s.title)}</h2>")
        out += [f"<p>{_inline(line)}</p>" for line in s.intro]
        for t in s.tables:
            out.append("<table><thead><tr>" + "".join(f"<th>{html.escape(h)}</th>" for h in t.headers) + "</tr></thead><tbody>")
            for r in t.rows:
                out.append("<tr>" + "".join(f"<td>{html.escape(' '.join(str(c).split()))}</td>" for c in r) + "</tr>")
            out.append("</tbody></table>")
        if s.notes:
            out.append("<ul>" + "".join(f"<li>{_inline(n)}</li>" for n in s.notes) + "</ul>")
    out.append("</body></html>")
    return "\n".join(out) + "\n"
