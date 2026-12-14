"""The settings page's logic (WP8.40): the switch table, the ``[model]`` and ``[prompt]`` fields, a form checked by the
config loader itself, writing a new config file, and what each switch cost in logged prompts.

Nothing here knows a game. The form is plain JSON from the page::

    {"base": "bench_x.toml" or "", "preset": "full", "switches": {"pathfinder": true, ...},
     "values": {"model.name": "...", "prompt.history_length": 10, ...}}

``build_form`` starts from the base file's own TOML (every section the page does not edit is carried as it is), puts
the preset, the switches that differ from it and the edited values in, and checks the result with
``harness.core.config``: each section on its own first, so several bad fields are named at once next to their
fields, then the whole config (``parse_config``) for the checks across sections. ``write_config_file`` writes a new
file under ``configs/`` that ``load_config`` reads back equal to what was checked.
"""
from __future__ import annotations

import ast
import copy
import inspect
import json
import math
import os
import re
import statistics
import threading
import time
import tomllib
from dataclasses import MISSING, dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from harness.core import config as cfg
from harness.core.config import (
    HELP_SWITCHES,
    NEEDS_DEFAULT_SWITCHES,
    NOT_IMPLEMENTED_SWITCHES,
    PRESETS,
    THINKING_LEVELS,
    THINKING_REFLECTIONS,
    THINKING_STYLES,
    Config,
    ConfigError,
    HelpConfig,
    ModelConfig,
    PromptConfig,
    parse_config,
)
from harness.core.switch_info import GROUPS, switch_rows
from harness.core.tips import Tip

EDITED: dict[str, type] = {"model": ModelConfig, "prompt": PromptConfig}
"""The sections whose values the page edits field by field."""
CHOICES: dict[str, tuple[str, ...]] = {
    "model.thinking": THINKING_LEVELS,
    "model.thinking_style": THINKING_STYLES,
    "model.thinking_reflections": THINKING_REFLECTIONS,
    "prompt.knowledge_full": ("refuse", "archive"),
    "prompt.recap_source": ("harness", "model"),
    "prompt.goal_review_limit": ("plan", "drop"),
}
SUGGEST: dict[str, tuple[str, ...]] = {
    "prompt.map_style": ("grid", "spans", "sparse", "rays", "cells", "compass"),   # the FireRed adapter's styles
    "prompt.tips_voice": ("operator", "thought", "voice", "memory"),
}
NAME_OK = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,80}\.toml\Z")
PATH_KEYS = ("rom_path", "runs_dir", "saves_dir")
SECTION_ORDER = tuple(cfg._SECTIONS)  # model, help, prompt, stuck, story, character, walk, run


class SettingsError(Exception):
    """A request the settings page refuses: ``status`` is the HTTP status (400 bad, 404 none, 409 exists)."""

    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status = status


# ------------------------------------------------------------------------------------------- plain values


def plain(value: Any) -> Any:
    """A config value as JSON: paths as text, tuples as lists, a tip with places as ``{"text", "places"}``."""
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Tip):
        return {"text": value.text, "places": list(value.places)} if value.places else value.text
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, Mapping):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


# ------------------------------------------------------------------------------------------- the fields


def _attribute_docs(cls: type) -> dict[str, str]:
    """The docstring under each field of a dataclass (the string literal after it), one paragraph."""
    try:
        tree = ast.parse(inspect.getsource(cls))
    except (OSError, TypeError, SyntaxError):
        return {}
    body = tree.body[0].body if tree.body and isinstance(tree.body[0], ast.ClassDef) else []
    out: dict[str, str] = {}
    for prev, node in zip(body, body[1:]):
        if (isinstance(prev, ast.AnnAssign) and isinstance(prev.target, ast.Name) and isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
            out[prev.target.id] = " ".join(node.value.value.split())
    return out


def _kind(annotation: Any) -> str:
    text = str(annotation)
    if "Tip" in text:
        return "tips"
    if text.startswith("tuple"):
        return "list"
    return {"bool": "bool", "int": "int", "float": "float", "str": "str"}.get(text, "str")


_SCHEMA: list[dict[str, Any]] | None = None


def field_schema() -> list[dict[str, Any]]:
    """The edited fields: ``{"id": "model.name", "section", "key", "kind", "default", "doc", "choices"?,
    "suggest"?}`` in the order of the dataclasses."""
    global _SCHEMA
    if _SCHEMA is None:
        out = []
        for section, cls in EDITED.items():
            docs = _attribute_docs(cls)
            for f in fields(cls):
                ident = f"{section}.{f.name}"
                default = f.default if f.default is not MISSING else (f.default_factory() if f.default_factory is not MISSING else None)  # type: ignore[misc]
                item = {"id": ident, "section": section, "key": f.name, "kind": _kind(f.type), "default": plain(default),
                        "doc": docs.get(f.name, "")}
                if ident in CHOICES:
                    item["choices"] = list(CHOICES[ident])
                if ident in SUGGEST:
                    item["suggest"] = list(SUGGEST[ident])
                out.append(item)
        _SCHEMA = out
    return _SCHEMA


def _schema_by_id() -> dict[str, dict[str, Any]]:
    return {f["id"]: f for f in field_schema()}


def coerce(kind: str, value: Any) -> Any:
    """A value from the page as the loader wants it. Text that does not read as the kind is passed on as it is,
    so the loader refuses it with its own message."""
    if kind == "int" and isinstance(value, str) and re.fullmatch(r"\s*-?\d+\s*", value):
        return int(value)
    if kind == "float" and isinstance(value, str):
        try:
            return float(value) if value.strip() else value
        except ValueError:
            return value
    if kind == "float" and isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    if kind == "bool" and isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    if kind == "list":
        if isinstance(value, str):
            return [p.strip() for p in value.split(",") if p.strip()]
        return value
    if kind == "tips":
        if isinstance(value, str):
            return parse_tips_text(value)
        return value
    return value


def parse_tips_text(text: str) -> list[Any]:
    """Tips as the page's text box gives them: one tip a line; ``text || Place A, Place B`` limits it to places."""
    out: list[Any] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        words, sep, places = line.partition("||")
        names = [p.strip() for p in places.split(",") if p.strip()] if sep else []
        out.append({"text": words.strip(), "places": names} if names else words.strip())
    return out


# ---------------------------------------------------------------------------------------- base configs


def resolve_config_file(configs_dir: Path, name: str) -> Path:
    """The config file ``name`` (relative to ``configs_dir``) names; ``SettingsError`` 400 for a name outside it
    or not ``.toml``, 404 when there is no such file."""
    text = str(name or "").strip()
    if not text or "\x00" in text or os.path.isabs(text):
        raise SettingsError(400, "name a config file under configs/")
    root = Path(os.path.realpath(configs_dir))
    path = Path(os.path.realpath(root / text))
    if root not in path.parents or path.suffix != ".toml":
        raise SettingsError(400, "a config file is a .toml file under configs/")
    if not path.is_file():
        raise SettingsError(404, f"no config file {text}")
    return path


def list_configs(configs_dir: Path) -> list[dict[str, Any]]:
    """Every ``.toml`` under ``configs_dir`` (one folder deep), newest first: ``{"name", "mtime"}``."""
    root = Path(configs_dir)
    out = []
    for path in list(root.glob("*.toml")) + list(root.glob("*/*.toml")):
        try:
            out.append({"name": str(path.relative_to(root)), "mtime": path.stat().st_mtime})
        except (OSError, ValueError):
            continue
    out.sort(key=lambda c: (-c["mtime"], c["name"]))
    return out


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise SettingsError(400, f"{path.name}: not valid TOML: {exc}") from None
    except OSError as exc:
        raise SettingsError(404, f"{path.name}: {exc}") from None


def _rebase_paths(raw: dict[str, Any], from_dir: Path, to_dir: Path) -> dict[str, Any]:
    """``[run]`` paths of a file in ``from_dir`` written so they mean the same from ``to_dir``."""
    run = raw.get("run")
    if not isinstance(run, dict) or Path(os.path.realpath(from_dir)) == Path(os.path.realpath(to_dir)):
        return raw
    out = dict(raw)
    run = dict(run)
    for key in PATH_KEYS:
        value = run.get(key)
        if isinstance(value, str) and value.strip() and not os.path.isabs(os.path.expanduser(value)):
            run[key] = os.path.relpath(os.path.abspath(from_dir / value), os.path.abspath(to_dir))
    out["run"] = run
    return out


def base_raw(configs_dir: Path, name: str | None) -> tuple[dict[str, Any], str]:
    """The base file's own TOML, its ``[run]`` paths written for ``configs_dir``, and its name ("" for none)."""
    if not name:
        return {}, ""
    path = resolve_config_file(configs_dir, name)
    return _rebase_paths(_read_toml(path), path.parent, Path(configs_dir)), str(path.relative_to(Path(os.path.realpath(configs_dir))))


def base_values(configs_dir: Path, name: str | None) -> dict[str, Any]:
    """What the page fills its form with for a base file (or the defaults): preset, final switch values, the edited
    fields' values, and whether the base loads at all."""
    raw, label = base_raw(configs_dir, name)
    problem = ""
    try:
        config = parse_config(raw, base_dir=configs_dir)
    except ConfigError as exc:
        problem = str(exc)
        config = Config()
    values = {f["id"]: plain(getattr(getattr(config, f["section"]), f["key"])) for f in field_schema()}
    sections = sorted(k for k in raw if k not in ("help", *EDITED))
    return {"base": label, "preset": config.help.preset, "switches": config.help.switches(), "values": values,
            "carried": sections, "problem": problem}


# ------------------------------------------------------------------------------------------- the form


@dataclass
class FormResult:
    data: dict[str, Any]
    """The TOML data to write: the base's sections, the help preset and differing switches, the edited values."""
    config: Config | None
    errors: dict[str, str] = field(default_factory=dict)
    """``"model.name"`` or ``"help.pathfinder"`` -> the loader's message."""
    general: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    base: str = ""

    @property
    def ok(self) -> bool:
        return self.config is not None and not self.errors and not self.general


_KEY = re.compile(r"\A(model|prompt|help|stuck|story|character|walk|run)\.([A-Za-z_]+)")
_SWITCH = re.compile(r"help\.([a-z_]+)")


def _where(message: str) -> str | None:
    """The ``section.key`` a loader message is about, or None."""
    m = _KEY.match(message)
    if m:
        return f"{m.group(1)}.{m.group(2)}"
    if message.startswith("help:"):
        names = [n for n in _SWITCH.findall(message) if n in HELP_SWITCHES]
        if names:
            return f"help.{names[0]}"
    return None


def _check_section(cls: type, section: str, values: dict[str, Any], errors: dict[str, str]) -> None:
    """Build ``cls`` from ``values``; a field the loader refuses is named in ``errors`` and left at its default, and
    the rest is tried again, so every bad field of the section is found."""
    vals = dict(values)
    for _ in range(len(vals) + 1):
        try:
            cls(**vals)
            return
        except ConfigError as exc:
            where = _where(str(exc))
            key = where.split(".", 1)[1] if where and where.startswith(section + ".") else None
            if key is None or key not in vals:
                errors.setdefault(f"{section}", str(exc))
                return
            errors.setdefault(f"{section}.{key}", str(exc))
            del vals[key]
        except TypeError as exc:
            errors.setdefault(section, str(exc))
            return


def build_form(form: Mapping[str, Any], configs_dir: Path) -> FormResult:
    """The config the form describes, checked by the loader (see the module docstring)."""
    if not isinstance(form, Mapping):
        raise SettingsError(400, "the form must be a JSON object")
    raw, label = base_raw(configs_dir, form.get("base") or None)
    data: dict[str, Any] = copy.deepcopy(raw)
    result = FormResult(data, None, base=label)
    schema = _schema_by_id()

    # help: the preset, then each switch the form sets differently from it
    preset = form.get("preset") or (raw.get("help") or {}).get("preset") or "baseline"
    if preset not in PRESETS:
        result.errors["help.preset"] = f"help.preset: unknown preset {preset!r}, expected one of {', '.join(PRESETS)}"
        preset = "baseline"
    switches = form.get("switches") or {}
    if not isinstance(switches, Mapping):
        raise SettingsError(400, "switches must be an object of switch names and true or false")
    help_table: dict[str, Any] = {"preset": preset}
    base_help = raw.get("help") if isinstance(raw.get("help"), dict) else {}
    if base_help.get("preset", "baseline") == preset:  # switches the form leaves out keep the base's own values
        help_table.update({k: v for k, v in base_help.items() if k in HELP_SWITCHES})
    for name, value in switches.items():
        if name not in HELP_SWITCHES:
            result.errors[f"help.{name}"] = f"help.{name}: no such switch"
            continue
        if not isinstance(value, bool):
            result.errors[f"help.{name}"] = f"help.{name}: expected true or false, got {value!r}"
            continue
        if value != PRESETS[preset][name]:
            help_table[name] = value
        else:
            help_table.pop(name, None)
    # a switch that follows its needs (``battle_record``) is written when it differs from what the needs give
    effective = {**PRESETS[preset], **{k: v for k, v in help_table.items() if k in HELP_SWITCHES}}
    for name in NEEDS_DEFAULT_SWITCHES:
        value = switches.get(name)
        if isinstance(value, bool):
            if value != bool(effective["ram_facts"] and effective["knowledge_base"]):
                help_table[name] = value
            else:
                help_table.pop(name, None)
    data["help"] = help_table

    # model and prompt: the base's own keys, then each value the form gives
    values = form.get("values") or {}
    if not isinstance(values, Mapping):
        raise SettingsError(400, "values must be an object of field ids and values")
    for section in EDITED:
        table = dict(raw.get(section) or {})
        data[section] = table
    for ident, value in values.items():
        spec = schema.get(ident)
        if spec is None:
            result.errors[str(ident)] = f"{ident}: not a field this page edits"
            continue
        value = coerce(spec["kind"], value)
        table = data[spec["section"]]
        if spec["key"] in table or plain(value) != spec["default"]:
            table[spec["key"]] = value
    for section in EDITED:
        if not data[section]:
            del data[section]

    # each section alone, so every bad field is named; then the whole config
    for section, cls in EDITED.items():
        _check_section(cls, section, dict(data.get(section) or {}), result.errors)
    try:
        HelpConfig(**help_table)
    except ConfigError as exc:
        where = _where(str(exc)) or "help"
        result.errors.setdefault(where, str(exc))
    except TypeError as exc:
        result.errors.setdefault("help", str(exc))
    if not result.errors:
        try:
            result.config = parse_config(data, base_dir=configs_dir)
        except ConfigError as exc:
            where = _where(str(exc))
            if where:
                result.errors[where] = str(exc)
            else:
                result.general.append(str(exc))
        except TypeError as exc:
            result.general.append(str(exc))
    if result.config is not None:
        final = result.config.help.switches()
        for name, value in switches.items():
            if name in final and final[name] != value:
                result.notes.append(f"help.{name} is {str(final[name]).lower()} in the loaded config: "
                                    f"the preset {preset!r} turns it off while help.dialog_text is off")
    return result


# ------------------------------------------------------------------------------------------ writing


def _toml_key(key: str) -> str:
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else cfg._toml_str(key)


def _toml_value(value: Any) -> str:
    if isinstance(value, Mapping):
        return "{ " + ", ".join(f"{_toml_key(str(k))} = {_toml_value(v)}" for k, v in value.items()) + " }"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return cfg._toml_value(value)


def render_toml(data: Mapping[str, Any], header: Iterable[str] = ()) -> str:
    """``data`` (sections of plain values) as TOML, sections in the config's own order."""
    lines = [f"# {' '.join(str(h).split())}" if h else "#" for h in header]
    for section in [s for s in SECTION_ORDER if s in data] + sorted(s for s in data if s not in SECTION_ORDER):
        table = data[section]
        if not isinstance(table, Mapping):
            continue
        if lines:
            lines.append("")
        lines.append(f"[{section}]")
        for key, value in table.items():
            lines.append(f"{_toml_key(str(key))} = {_toml_value(value)}")
    return "\n".join(lines) + "\n"


def header_lines(result: FormResult, now: datetime | None = None) -> list[str]:
    stamp = (now or datetime.now()).strftime("%Y-%m-%d %H:%M")
    changed = [k for k in (result.data.get("help") or {}) if k != "preset"]
    preset = (result.data.get("help") or {}).get("preset")
    return [
        f"Made in the settings page (python -m harness ui) on {stamp}.",
        (f"Base: configs/{result.base}; its comments are not copied." if result.base else
         "Base: none (the loader's defaults)."),
        f"Preset: {preset}" + (f"; switches changed from it: {', '.join(changed)}." if changed else "; no switch changed."),
    ]


def preview(result: FormResult, now: datetime | None = None) -> str:
    return render_toml(result.data, header_lines(result, now))


def write_config_file(form: Mapping[str, Any], configs_dir: Path, name: str, *, overwrite: bool = False,
                      now: datetime | None = None) -> tuple[Path, FormResult]:
    """Check the form and write it to ``configs_dir/name``. ``SettingsError`` 400 for a bad name or a form the loader
    refuses, 409 when the file exists and ``overwrite`` is not true. The file is read back with ``load_config`` before
    this returns."""
    name = str(name or "").strip()
    if not NAME_OK.match(name):
        raise SettingsError(400, "a config name is letters, digits, '.', '_' and '-' ending in .toml (no folders)")
    result = build_form(form, configs_dir)
    if not result.ok:
        raise SettingsError(400, "the settings do not load: " + "; ".join([*result.errors.values(), *result.general]))
    path = Path(configs_dir) / name
    if path.exists() and overwrite is not True:
        raise SettingsError(409, f"configs/{name} exists; confirm to overwrite it")
    text = preview(result, now)
    tmp = path.with_name(f".{name}.writing")
    tmp.write_text(text, encoding="utf-8")
    try:
        loaded = cfg.load_config(tmp)
    except ConfigError as exc:
        tmp.unlink(missing_ok=True)
        raise SettingsError(400, f"the written file does not load back: {exc}") from None
    if loaded != result.config:
        tmp.unlink(missing_ok=True)
        raise SettingsError(400, "the written file loads back different from the form; nothing was written")
    os.replace(tmp, path)
    return path, result


# ------------------------------------------------------------------------------------- comparing configs


SKIP_IN_DIFF = frozenset({"run.scenario", "run.trials", "model.stream"})
"""What every resume or ``--serve`` sets by itself, so it is no change of settings."""


def config_values(config: Config) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for section in SECTION_ORDER:
        part = getattr(config, section)
        for f in fields(part):
            out[f"{section}.{f.name}"] = plain(getattr(part, f.name))
    return out


def config_diff(old: Config, new: Config, skip: frozenset[str] = SKIP_IN_DIFF) -> dict[str, dict[str, Any]]:
    """``{"section.key": {"from": old, "to": new}}`` for every value that differs (help switches by final value)."""
    a, b = config_values(old), config_values(new)
    return {k: {"from": a.get(k), "to": b.get(k)} for k in b if k not in skip and a.get(k) != b.get(k)}


# --------------------------------------------------------------------------------- what switches cost


TAIL_BYTES = 4 << 20
MAX_TRIALS = 6
MAX_RECORDS = 200
COST_TTL_S = 60.0


def _tail_records(path: Path, tail_bytes: int = TAIL_BYTES, most: int = MAX_RECORDS) -> list[dict[str, Any]]:
    """The last whole lines of a ``turns.jsonl`` as dicts (at most ``most``), reading only its last ``tail_bytes``."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            start = max(0, size - tail_bytes)
            fh.seek(start)
            blob = fh.read()
    except OSError:
        return []
    lines = blob.split(b"\n")
    if start > 0:
        lines = lines[1:]  # the first piece is a part of a line
    out = []
    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
        if len(out) >= most:
            break
    out.reverse()
    return out


def recent_trials(runs_dirs: Iterable[Path]) -> list[Path]:
    """Trial folders under the run folders (and ``bench/``), newest log first."""
    seen: set[str] = set()
    found: list[tuple[float, Path]] = []
    for root in runs_dirs:
        root = Path(root)
        for pattern in ("*/trial_*/turns.jsonl", "*/*/trial_*/turns.jsonl"):
            try:
                logs = list(root.glob(pattern))
            except OSError:
                continue
            for log in logs:
                key = os.path.realpath(log)
                if key in seen:
                    continue
                seen.add(key)
                try:
                    found.append((log.stat().st_mtime, log.parent))
                except OSError:
                    continue
    found.sort(key=lambda p: p[0], reverse=True)
    return [p for _, p in found]


def section_costs(runs_dirs: Iterable[Path], *, max_trials: int = MAX_TRIALS, max_records: int = MAX_RECORDS,
                  tail_bytes: int = TAIL_BYTES) -> dict[str, Any]:
    """Prompt tokens per part and per switch from ``extra["prompt_sections"]`` of the newest logged turns:
    ``{"by_switch": {switch: {"median", "turns", "sections"}}, "by_section": {name: {"median", "turns", "switch"}},
    "trials": [...], "turns": N}``. A switch is measured on the turns whose prompt held one of its parts; its
    figure is the median over those turns of the tokens of all its parts together."""
    per_section: dict[str, list[int]] = {}
    section_switch: dict[str, str | None] = {}
    per_switch: dict[str, list[int]] = {}
    switch_sections: dict[str, set[str]] = {}
    trials_used: list[str] = []
    turns = 0
    for n, trial in enumerate(recent_trials(runs_dirs)):
        if len(trials_used) >= max_trials or n >= max_trials * 5:  # older logs have no sections: stop looking soon
            break
        used = False
        for rec in _tail_records(trial / "turns.jsonl", tail_bytes, max_records):
            spans = (rec.get("extra") or {}).get("prompt_sections") if isinstance(rec.get("extra"), dict) else None
            if not isinstance(spans, list) or not spans:
                continue
            used = True
            turns += 1
            sums: dict[str, int] = {}
            for span in spans:
                if not isinstance(span, dict) or not isinstance(span.get("tokens"), int):
                    continue
                name = str(span.get("name"))
                switch = span.get("switch") if isinstance(span.get("switch"), str) else None
                per_section.setdefault(name, []).append(span["tokens"])
                section_switch.setdefault(name, switch)
                if switch:
                    sums[switch] = sums.get(switch, 0) + span["tokens"]
                    switch_sections.setdefault(switch, set()).add(name)
            for switch, total in sums.items():
                per_switch.setdefault(switch, []).append(total)
        if used:
            trials_used.append(f"{trial.parent.name}/{trial.name}")
    return {
        "by_switch": {s: {"median": int(statistics.median(v)), "turns": len(v), "sections": sorted(switch_sections[s])}
                      for s, v in per_switch.items()},
        "by_section": {n: {"median": int(statistics.median(v)), "turns": len(v), "switch": section_switch.get(n)}
                       for n, v in per_section.items()},
        "trials": trials_used,
        "turns": turns,
    }


class CostCache:
    """``section_costs`` kept for ``COST_TTL_S`` seconds (reading the logs takes up to a second)."""

    def __init__(self, runs_dirs: Iterable[Path], ttl: float = COST_TTL_S, clock=time.monotonic):
        self.runs_dirs = [Path(p) for p in runs_dirs]
        self.ttl = ttl
        self.clock = clock
        self.lock = threading.Lock()
        self._at: float | None = None
        self._value: dict[str, Any] | None = None

    def get(self) -> dict[str, Any]:
        with self.lock:
            now = self.clock()
            if self._value is None or self._at is None or now - self._at > self.ttl:
                self._value = section_costs(self.runs_dirs)
                self._at = now
            return self._value


def settings_info(costs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Everything the page needs to draw its form: groups, switch rows (with measured cost or "not measured"),
    presets, the edited fields."""
    by_switch = (costs or {}).get("by_switch") or {}
    rows = []
    for row in switch_rows():
        measured = by_switch.get(row["name"])
        row = dict(row)
        row["cost"] = ({"median_tokens": measured["median"], "turns": measured["turns"], "sections": measured["sections"]}
                       if measured else None)
        row["cost_text"] = (f"about {measured['median']} tokens a turn (median of {measured['turns']} logged turns)"
                            if measured else "not measured")
        rows.append(row)
    return {
        "groups": [{"key": k, "title": t} for k, t in GROUPS],
        "switches": rows,
        "presets": {name: {k: v for k, v in values.items() if k not in NOT_IMPLEMENTED_SWITCHES}
                    for name, values in PRESETS.items()},
        "fields": field_schema(),
        "costs": {"trials": (costs or {}).get("trials") or [], "turns": (costs or {}).get("turns") or 0,
                  "by_section": (costs or {}).get("by_section") or {}},
    }


def form_answer(result: FormResult, now: datetime | None = None, base_config: Config | None = None) -> dict[str, Any]:
    """The page's answer to a check: ok, errors by field, general errors, notes, the TOML that would be written, and
    the differences from the base."""
    out: dict[str, Any] = {"ok": result.ok, "errors": result.errors, "general": result.general, "notes": result.notes,
                           "toml": preview(result, now)}
    if result.config is not None and base_config is not None:
        out["diff"] = config_diff(base_config, result.config, frozenset())
    return out


def base_config(configs_dir: Path, name: str | None) -> Config | None:
    """The base file loaded as the loader would (None for no base or one that does not load)."""
    raw, _ = base_raw(configs_dir, name)
    try:
        return parse_config(raw, base_dir=configs_dir)
    except ConfigError:
        return None


__all__ = ["CostCache", "FormResult", "SettingsError", "base_config", "base_values", "build_form", "config_diff",
           "config_values", "field_schema", "form_answer", "list_configs", "parse_tips_text", "plain", "preview",
           "render_toml", "resolve_config_file", "section_costs", "settings_info", "write_config_file"]
