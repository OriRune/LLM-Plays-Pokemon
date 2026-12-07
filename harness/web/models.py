"""The settings page's model part (WP8.40): Strata, the llama.cpp registry, OpenRouter.

Nothing here starts a model server or calls a model (the user's decision of Dec 6, 2026: the page shows the command
and the memory check; the person starts the server). What it does:

- **Strata**: the presets named in the configs' comments and the registry's ``strata_profile`` entries, the launch
  command for each, and whether something listens on Strata's port (a bind test that connects to nothing). Asking the
  server for its model list (``GET /models``, no model call) happens only when the person clicks.
- **llama.cpp**: ``tools/serve_model.py``'s registry (``list``), and for one model its ``show``: the exact command,
  the placement chosen and the memory check, as text to copy.
- **OpenRouter**: the model ids the configs use, the cached model list (written only when the person clicks Refresh,
  from ``GET /api/v1/models``, which needs no key), the cost per call and per turn the logs recorded, and the balance on
  click (``GET /api/v1/credits`` with ``OPENROUTER_API_KEY`` from this process's environment; the key is never shown,
  logged or written).
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shlex
import socket
import statistics
import sys
import threading
import time
import tomllib
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import urlsplit

from harness.core.config import is_private_host

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVE_MODEL = REPO_ROOT / "tools" / "serve_model.py"
STRATA_PORT = 8080
STRATA_PRESET = re.compile(r'strata launch --preset "([^"]+)"')
OPENROUTER = "https://openrouter.ai/api/v1"
KEY_ENV = "OPENROUTER_API_KEY"
CACHE_NAME = "openrouter_models.json"
FETCH_TIMEOUT_S = 15.0
LOG_RUNS = 60  # OpenRouter runs read for prices, newest first

Fetch = Callable[[str, Mapping[str, str]], Any]
"""``fetch(url, headers) -> parsed JSON``; raises ``OSError`` or ``ValueError``."""


class ModelsError(Exception):
    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status = status


def http_json(url: str, headers: Mapping[str, str], timeout: float = FETCH_TIMEOUT_S) -> Any:
    req = urllib.request.Request(url, headers={"Accept": "application/json", **headers})  # no header names the project
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https URLs or a local server
        return json.loads(r.read().decode("utf-8"))


# ------------------------------------------------------------------------------------------- configs


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def config_models(configs_dir: Path) -> list[dict[str, Any]]:
    """``{"config", "base_url", "name", "provider", "api_key_env", "where"}`` for every config file (one folder deep)."""
    out = []
    root = Path(configs_dir)
    for path in sorted(list(root.glob("*.toml")) + list(root.glob("*/*.toml"))):
        model = _read_toml(path).get("model")
        model = model if isinstance(model, dict) else {}
        base = str(model.get("base_url") or "http://127.0.0.1:8080/v1")
        out.append({"config": str(path.relative_to(root)), "base_url": base, "name": model.get("name"),
                    "provider": list(model.get("provider") or []), "api_key_env": model.get("api_key_env") or "",
                    "where": where(base)})
    return out


def where(base_url: str) -> str:
    """``local`` for a loopback or private-network server, ``openrouter``, or ``hosted``."""
    try:
        host = urlsplit(base_url).hostname or ""
    except ValueError:
        return "hosted"
    if "openrouter.ai" in host:
        return "openrouter"
    return "local" if is_private_host(host) else "hosted"


def server_key(base_url: str) -> tuple[str, int] | None:
    """``(host, port)`` of a local model server (loopback names made one), None for a hosted one."""
    try:
        parts = urlsplit(base_url)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return None
    if not is_private_host(host):
        return None
    if port is None:
        port = 443 if parts.scheme == "https" else 80
    if host in ("localhost", "::1") or host.startswith("127."):
        host = "127.0.0.1"
    return host, int(port)


# --------------------------------------------------------------------------------------------- Strata


def port_listening(port: int, host: str = "127.0.0.1") -> bool:
    """True when something is bound to ``host:port``: a bind test, connecting to nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
        except OSError:
            return True
    return False


def strata_presets(configs_dir: Path, registry: Mapping[str, Any] | None = None) -> list[str]:
    """Strata presets named in the configs' comments (``strata launch --preset "..."``), most used first."""
    counts: dict[str, int] = {}
    for path in Path(configs_dir).glob("*.toml"):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for name in STRATA_PRESET.findall(text):
            counts[name] = counts.get(name, 0) + 1
    return sorted(counts, key=lambda n: (-counts[n], n))


def strata_info(configs_dir: Path, registry: Mapping[str, Any] | None = None,
                listening: Callable[[int], bool] = port_listening) -> dict[str, Any]:
    presets = strata_presets(configs_dir)
    profiles = sorted({str(v.get("strata_profile")) for v in (registry or {}).values()
                       if isinstance(v, dict) and v.get("strata_profile")})
    users = [c["config"] for c in config_models(configs_dir) if server_key(c["base_url"]) == ("127.0.0.1", STRATA_PORT)]
    return {
        "port": STRATA_PORT,
        "listening": listening(STRATA_PORT),
        "commands": [f'strata launch --preset {shlex.quote(p)} --no-tui' for p in presets],
        "presets": presets,
        "registry_profiles": profiles,
        "stop": "strata launch --stop",
        "configs": users,
        "note": "Strata holds about 80 GB of RAM and the GPU: stop it before starting a llama.cpp server.",
    }


def probe_server(base_url: str, fetch: Fetch = http_json) -> dict[str, Any]:
    """Ask a local server which models it serves (``GET <base_url>/models``): no model call. Only local servers."""
    if server_key(base_url) is None:
        raise ModelsError(400, "only a local model server is asked here")
    url = base_url.rstrip("/") + "/models"
    started = time.monotonic()
    try:
        data = fetch(url, {})
    except (OSError, ValueError) as exc:
        return {"ok": False, "url": url, "error": f"no answer: {exc}"}
    names = [str(m.get("id")) for m in (data.get("data") or []) if isinstance(m, dict)] if isinstance(data, dict) else []
    return {"ok": True, "url": url, "models": names, "seconds": round(time.monotonic() - started, 3)}


# ----------------------------------------------------------------------------------- llama.cpp registry


_SERVE: ModuleType | None = None


def serve_model() -> ModuleType:
    """``tools/serve_model.py`` as a module (it is a script, not a package)."""
    global _SERVE
    if _SERVE is None:
        spec = importlib.util.spec_from_file_location("harness_web_serve_model", SERVE_MODEL)
        if spec is None or spec.loader is None:
            raise ModelsError(500, f"cannot load {SERVE_MODEL}")
        module = importlib.util.module_from_spec(spec)
        sys.modules.setdefault("harness_web_serve_model", module)
        spec.loader.exec_module(module)
        _SERVE = module
    return _SERVE


def load_registry(path: str | None = None) -> dict[str, Any]:
    sm = serve_model()
    try:
        return sm.load_registry(sm.registry_path(path))
    except sm.ServeError as exc:
        raise ModelsError(404, str(exc)) from None


def registry_rows(registry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The registry's models without the picture-reader search (which reads an archive drive): ``key``, ``name``,
    ``size``, file ``present``, ``runtimes``, ``about``, ``strata``."""
    sm = serve_model()
    rows = []
    for key in sm.model_keys(registry):
        m = registry[key]
        strata = bool(sm.is_strata_model(m) or m.get("strata_profile"))
        try:
            present = all(p.is_file() for p in sm.model_files(m))
            size = sm.file_size_bytes(m)
        except (OSError, KeyError, TypeError):
            present, size = False, None
        rows.append({"key": key, "name": m.get("name") or key, "size": sm.human_size(size), "present": present,
                     "runtimes": list(m.get("runtimes") or registry.get("_runtime_order") or ()),
                     "about": m.get("about") or "", "strata": strata, "strata_profile": m.get("strata_profile")})
    return rows


def one_line(plan: Any) -> str:
    """The plan's command as one line to paste into a shell: the environment changes, then the program."""
    env = [f"-u {shlex.quote(k)}" for k in plan.env_removed] + [f"{k}={shlex.quote(v)}" for k, v in plan.env_add.items()]
    head = ["env", *env] if env else []
    return " ".join(head + [shlex.quote(a) for a in plan.argv])


def registry_show(registry: Mapping[str, Any], key: str, *, ctx: int | None = None, port: int | None = None,
                  parallel: int = 1, kv_unified: bool = False) -> dict[str, Any]:
    """``serve_model.py show KEY`` as data: the description, the command (pretty and on one line), the command that
    starts it through the tool, memory lines, warnings and problems. Starts nothing."""
    sm = serve_model()
    if not isinstance(key, str) or key not in sm.model_keys(registry):
        raise ModelsError(404, f"no model {key!r} in the registry")
    ctx = sm.DEFAULT_CTX if ctx is None else ctx
    port = sm.DEFAULT_PORT if port is None else port
    for label, value, lo, hi in (("ctx", ctx, 512, 1 << 21), ("port", port, 1024, 65535), ("parallel", parallel, 1, 16)):
        if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
            raise ModelsError(400, f"{label} must be a whole number from {lo} to {hi}")
    try:
        plan = sm.build_plan(registry, key, ctx=ctx, port=port, parallel=parallel, kv_unified=bool(kv_unified))
    except sm.ServeError as exc:
        return {"ok": False, "key": key, "error": str(exc),
                "strata": bool(registry[key].get("strata_profile") or sm.is_strata_model(registry[key]))}
    tool = [".venv/bin/python", "tools/serve_model.py", "start", key, "--port", str(port)]
    if ctx != sm.DEFAULT_CTX:
        tool += ["--ctx", str(ctx)]
    if parallel > 1:
        tool += ["--parallel", str(parallel)] + (["--kv-unified"] if kv_unified else [])
    return {"ok": True, "key": key, "text": sm.describe(plan), "command": sm.format_command(plan),
            "command_line": one_line(plan), "tool_command": " ".join(shlex.quote(a) for a in tool),
            "base_url": f"http://127.0.0.1:{port}/v1", "memory": list(plan.memory_lines),
            "warnings": list(plan.warnings), "problems": list(plan.problems), "can_start": not plan.problems}


# ------------------------------------------------------------------------------------------ OpenRouter


def read_cache(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("models"), list) else None


def _price(value: Any) -> float | None:
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return price * 1e6 if price >= 0 else None


def refresh_models(path: Path, fetch: Fetch = http_json, now: datetime | None = None) -> dict[str, Any]:
    """Fetch OpenRouter's model list (no key needed) and cache it at ``path``: per model the id, name, context, price
    per million prompt and completion tokens, and whether it takes images."""
    try:
        data = fetch(f"{OPENROUTER}/models", {})
    except (OSError, ValueError) as exc:
        raise ModelsError(502, f"OpenRouter did not answer: {exc}") from None
    models = []
    for m in (data.get("data") if isinstance(data, dict) else None) or []:
        if not isinstance(m, dict) or not isinstance(m.get("id"), str):
            continue
        pricing = m.get("pricing") if isinstance(m.get("pricing"), dict) else {}
        arch = m.get("architecture") if isinstance(m.get("architecture"), dict) else {}
        inputs = arch.get("input_modalities") or []
        models.append({"id": m["id"], "name": str(m.get("name") or m["id"]), "context": m.get("context_length"),
                       "prompt_per_m": _price(pricing.get("prompt")), "completion_per_m": _price(pricing.get("completion")),
                       "images": "image" in inputs or "image" in str(arch.get("modality") or "")})
    models.sort(key=lambda m: m["id"])
    out = {"fetched": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"), "models": models}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(path).with_name(Path(path).name + ".writing")
    tmp.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return out


def balance(environ: Mapping[str, str] | None = None, fetch: Fetch = http_json) -> dict[str, Any]:
    """The OpenRouter balance (``GET /credits``) with the key from ``OPENROUTER_API_KEY``. The key is never part of
    what is returned or of an error message."""
    env = os.environ if environ is None else environ
    key = env.get(KEY_ENV) or ""
    if not key:
        raise ModelsError(409, f"{KEY_ENV} is not set in the environment of `python -m harness ui`; start the viewer "
                               "with it set to see the balance")
    try:
        data = fetch(f"{OPENROUTER}/credits", {"Authorization": f"Bearer {key}"})
    except urllib.error.HTTPError as exc:
        raise ModelsError(502, f"OpenRouter refused the balance request (HTTP {exc.code})") from None
    except (OSError, ValueError) as exc:
        raise ModelsError(502, f"OpenRouter did not answer: {type(exc).__name__}") from None
    body = data.get("data") if isinstance(data, dict) else None
    if not isinstance(body, dict):
        raise ModelsError(502, "OpenRouter's answer had no balance in it")
    total, used = body.get("total_credits"), body.get("total_usage")
    try:
        left = round(float(total) - float(used), 4)
    except (TypeError, ValueError):
        left = None
    return {"total_credits": total, "total_usage": used, "remaining": left}


def _run_dirs(runs_dirs: Iterable[Path]) -> list[Path]:
    seen: set[str] = set()
    out: list[tuple[float, Path]] = []
    for root in runs_dirs:
        for pattern in ("*/config.toml", "*/*/config.toml"):
            try:
                found = list(Path(root).glob(pattern))
            except OSError:
                continue
            for cfg in found:
                key = os.path.realpath(cfg.parent)
                if key in seen:
                    continue
                seen.add(key)
                try:
                    out.append((cfg.stat().st_mtime, cfg.parent))
                except OSError:
                    continue
    out.sort(key=lambda p: p[0], reverse=True)
    return [p for _, p in out]


def log_prices(runs_dirs: Iterable[Path], most_runs: int = LOG_RUNS, tail_bytes: int = 4 << 20) -> list[dict[str, Any]]:
    """What hosted calls cost, from ``extra.model_calls[].cost_usd`` of the newest OpenRouter runs' turns (the last
    ``tail_bytes`` of each log): per model and provider pin, the calls, the mean cost a call, the mean cost a turn and
    per 100 turns."""
    from harness.web.settings import _tail_records

    groups: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}
    seen = 0
    for run in _run_dirs(runs_dirs):
        if seen >= most_runs:
            break
        model = _read_toml(run / "config.toml").get("model")
        if not isinstance(model, dict) or where(str(model.get("base_url") or "")) != "openrouter":
            continue
        seen += 1
        key = (str(model.get("name")), tuple(model.get("provider") or ()))
        g = groups.setdefault(key, {"calls": [], "turn_costs": [], "runs": 0})
        g["runs"] += 1
        for log in run.glob("trial_*/turns.jsonl"):
            for rec in _tail_records(log, tail_bytes, 100_000):
                calls = (rec.get("extra") or {}).get("model_calls") if isinstance(rec.get("extra"), dict) else None
                costs = [float(c["cost_usd"]) for c in calls or [] if isinstance(c, dict)
                         and isinstance(c.get("cost_usd"), (int, float)) and not isinstance(c.get("cost_usd"), bool)]
                if costs:
                    g["calls"].extend(costs)
                    g["turn_costs"].append(sum(costs))
    out = []
    for (name, provider), g in groups.items():
        if not g["calls"]:
            continue
        per_turn = statistics.fmean(g["turn_costs"])
        out.append({"model": name, "provider": list(provider), "runs": g["runs"], "calls": len(g["calls"]),
                    "per_call": round(statistics.fmean(g["calls"]), 6), "per_turn": round(per_turn, 6),
                    "per_100_turns": round(per_turn * 100, 4)})
    out.sort(key=lambda r: (r["model"], r["provider"]))
    return out


class PriceCache:
    """``log_prices`` kept for a minute."""

    def __init__(self, runs_dirs: Iterable[Path], ttl: float = 60.0):
        self.runs_dirs = [Path(p) for p in runs_dirs]
        self.ttl = ttl
        self.lock = threading.Lock()
        self._at: float | None = None
        self._value: list[dict[str, Any]] = []

    def get(self) -> list[dict[str, Any]]:
        with self.lock:
            if self._at is None or time.monotonic() - self._at > self.ttl:
                self._value = log_prices(self.runs_dirs)
                self._at = time.monotonic()
            return self._value


def openrouter_info(configs_dir: Path, cache_path: Path, prices: list[dict[str, Any]],
                    environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    env = os.environ if environ is None else environ
    configured = [c for c in config_models(configs_dir) if c["where"] == "openrouter"]
    ids = sorted({str(c["name"]) for c in configured if c["name"]})
    return {
        "configured": configured,
        "ids": ids,
        "cache": read_cache(cache_path),
        "cache_file": str(cache_path),
        "prices": prices,
        "key_set": bool(env.get(KEY_ENV)),
        "key_env": KEY_ENV,
        "note": ("Hosted runs send the screenshots to OpenRouter and cost money (rule 9's exception). A config for it "
                 'sets model.allow_remote_url = true and model.api_key_env = "OPENROUTER_API_KEY"; '
                 'model.provider = ["..."] pins one provider with no fallback.'),
    }
