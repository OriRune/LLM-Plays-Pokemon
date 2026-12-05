#!/usr/bin/env python3
"""Serve one of the user's local models with llama.cpp for the harness (WP6.1).

    .venv/bin/python tools/serve_model.py list
    .venv/bin/python tools/serve_model.py show KEY [--ctx N] [--mmproj PATH|auto|none] [--port 8081]
                                           [--parallel N [--kv-unified]]
    .venv/bin/python tools/serve_model.py start KEY [same options] [--write-config]

``list`` prints the registry's models. ``show`` prints the exact ``llama-server`` command
and environment, which runtime and placement row were chosen and why, and whether the
memory it needs is free right now; it starts nothing. ``--parallel N`` gives the server N slots
(``-np N``) and makes ``-c`` N times ``--ctx``, so ``--ctx`` stays the context of one run; with
``--kv-unified`` the slots share one KV pool and ``-c`` is ``--ctx`` as given (WP6.4). ``start`` does the same checks and then
runs the server in the foreground until Ctrl-C. ``--write-config`` (on ``show`` or ``start``)
writes ``configs/models/KEY.toml``, a complete harness config for the server.

The registry is the one the user's own tool ``moe`` reads (``agent_models.linux.json``):
named runtimes, a runtime order, and per model the GGUF file, threads, the runtimes it may
use and measured placements per runtime. This file mirrors how ``moe`` turns an entry into a
command line (moe/backends.py: ``runtimes``, ``pick_place``, ``server_argv``, ``server_env``,
``check_ram``, ``check_vram``) without importing it. Differences are listed in
``tools/serve_model.md``. Standard library only.

Nothing here talks to a model server, and nothing here is run by the harness itself.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_REGISTRY = Path("/home/orion/Documents/agent-harness/agent_models.linux.json")
REGISTRY_ENV = "MOE_REGISTRY"

#: Models this project serves that the user's registry does not list (the registry is the user's
#: and is never written). Same entry format; an entry whose key the registry already has is ignored.
EXTRA_MODELS = REPO_ROOT / "tools" / "models_extra.json"

#: Where picture readers are looked for, besides the folder of the model file itself.
MMPROJ_ROOTS: tuple[Path, ...] = (
    Path("/media/orion/WD Elements/Models_archive"),
    Path("~/strata-models/models").expanduser(),
)
MMPROJ_SCAN_DEPTH = 3

DEFAULT_CTX = 16384
DEFAULT_PORT = 8081
RESERVED_PORTS = {8080: "Strata", 11434: "Ollama"}

# Same numbers as moe (moe/plan.py SPARE_MIB, moe/backends.py GPU_SPARE_MIB).
RAM_SPARE_MIB = 500
GPU_SPARE_MIB = 256
DEFAULT_RAM_NEED_MIB = 4096  # moe's guess for a model with no measured RAM figure

# Environment variables that must not leak into the server (moe/backends.py server_env).
SCRUBBED_ENV_PREFIXES = ("LLAMA_", "GGML_", "HSA_", "HIP_", "ROCR_")

MODEL_PROGRAMS = ("llama-server", "llama-cli", "llama-bench", "llama-mtmd-cli", "strata", "strata-engine")


class ServeError(Exception):
    """A problem the user can fix; the message is printed as is."""


# --------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------


def registry_path(arg: str | None) -> Path:
    return Path(os.path.expanduser(arg or os.environ.get(REGISTRY_ENV) or str(DEFAULT_REGISTRY)))


def load_registry(path: Path, extra: Path | None = None) -> dict[str, Any]:
    """The registry, plus the project's own entries from ``extra`` (default ``EXTRA_MODELS``; a
    missing file adds nothing) for keys the registry does not have."""
    if not path.is_file():
        raise ServeError(
            f"model registry not found: {path}\n"
            f"Pass --registry PATH or set {REGISTRY_ENV} (the file is moe's agent_models.linux.json)."
        )
    try:
        reg = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ServeError(f"cannot read the model registry {path}: {exc}") from exc
    if not isinstance(reg, dict) or not isinstance(reg.get("_runtimes"), dict):
        raise ServeError(f"{path} does not look like a moe model registry (no '_runtimes' table)")
    extra = EXTRA_MODELS if extra is None else extra
    if extra.is_file():
        try:
            more = json.loads(extra.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ServeError(f"cannot read the project's extra models {extra}: {exc}") from exc
        if not isinstance(more, dict):
            raise ServeError(f"{extra} must hold one JSON object of model entries")
        for key, entry in more.items():
            if not key.startswith("_") and isinstance(entry, dict):
                reg.setdefault(key, entry)
    return reg


def model_keys(reg: Mapping[str, Any]) -> list[str]:
    """Same rule as moe: every dict entry with a 'backend' field."""
    return [k for k, v in reg.items() if isinstance(v, dict) and "backend" in v and not k.startswith("_")]


def expand(path: str) -> Path:
    return Path(os.path.expanduser(path))


def is_strata_model(m: Mapping[str, Any]) -> bool:
    return m.get("engine") == "strata"


def usable_runtimes(reg: Mapping[str, Any], only: str | None, order: Sequence[str] | None) -> dict[str, dict[str, Any]]:
    """{name: settings} of the llama-server builds usable now, in the order to try them
    (moe ``runtimes``): the executable and every file in ``needs`` must exist."""
    out: dict[str, dict[str, Any]] = {}
    for name in [only] if only else (order or reg.get("_runtime_order", ())):
        rt = reg.get("_runtimes", {}).get(name)
        if rt and expand(rt["exe"]).exists() and all(expand(p).exists() for p in rt.get("needs", ())):
            out[name] = {**rt, "exe": expand(rt["exe"])}
    return out


def missing_runtimes(reg: Mapping[str, Any], only: str | None, order: Sequence[str] | None) -> str:
    """What is missing for each runtime that is not usable, as one sentence (moe ``_missing_runtimes``)."""
    parts = []
    for name in [only] if only else (order or reg.get("_runtime_order", ())):
        rt = reg.get("_runtimes", {}).get(name)
        if not rt:
            parts.append(f"{name} is not defined in the registry")
            continue
        lacking = [str(expand(p)) for p in [rt["exe"], *rt.get("needs", ())] if not expand(p).exists()]
        if lacking:
            parts.append(f"{rt.get('label', name)} needs {', '.join(lacking)}")
    return "; ".join(parts)


def pick_place(m: Mapping[str, Any], runtime: str, ctx: int) -> dict[str, Any] | None:
    """The smallest calibrated placement for this runtime that covers ctx, or None, in which case
    llama.cpp places the model itself (moe ``pick_place``)."""
    rows = sorted(m.get("place", {}).get(runtime, []), key=lambda p: p["ctx"])
    return next((p for p in rows if p["ctx"] >= ctx), None)


def model_files(m: Mapping[str, Any]) -> list[Path]:
    """The model file, or every shard when the name ends in -00001-of-0000N."""
    first = expand(m["file"])
    match = re.search(r"-(\d{5})-of-(\d{5})(\.gguf)$", first.name)
    if not match:
        return [first]
    stem = first.name[: match.start()]
    pattern = glob.escape(str(first.parent / stem)) + "-*-of-" + match.group(2) + match.group(3)
    shards = sorted(Path(p) for p in glob.glob(pattern))
    return shards or [first]


def file_size_bytes(m: Mapping[str, Any]) -> int | None:
    try:
        return sum(p.stat().st_size for p in model_files(m))
    except OSError:
        return None


def parse_ctx(text: str) -> int:
    t = str(text).strip().lower()
    try:
        value = int(t[:-1]) * 1024 if t.endswith("k") else int(t)
    except ValueError:
        raise ServeError(f"--ctx must be a number of tokens such as 16384 or 16k, got {text!r}") from None
    if value < 512:
        raise ServeError(f"--ctx {text} is too small")
    return value


# --------------------------------------------------------------------------
# Machine probes (replaced in tests)
# --------------------------------------------------------------------------


def _read(path: str) -> str | None:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def mem_available_mib() -> int:
    """MemAvailable from /proc/meminfo, as moe's linsys.mem_available_mib."""
    text = _read("/proc/meminfo") or ""
    match = re.search(r"^MemAvailable:\s*(\d+)", text, re.M)
    return int(match.group(1)) >> 10 if match else 0


def vram_mib() -> tuple[int, int] | None:
    """(total MiB, used MiB) of the GPU's own memory (amdgpu), or None without one (moe linsys.vram)."""
    for d in sorted(glob.glob("/sys/class/drm/card*/device")):
        if os.path.exists(d + "/mem_info_vram_total"):
            total, used = _read(d + "/mem_info_vram_total"), _read(d + "/mem_info_vram_used")
            if total and used and total.isdigit() and used.isdigit():
                return int(total) >> 20, int(used) >> 20
            return None
    return None


def model_servers(exclude: Sequence[int] = ()) -> list[tuple[int, str, int]]:
    """[(pid, name, resident MiB)] of other model programs running now: each holds RAM and GPU memory."""
    out = []
    for d in glob.glob("/proc/[0-9]*"):
        pid = int(d.rsplit("/", 1)[1])
        if pid in exclude:
            continue
        comm = _read(f"/proc/{pid}/comm")
        if comm is None:
            continue
        match = comm in MODEL_PROGRAMS or comm.startswith("strata")
        if not match and comm == "ollama":
            try:
                match = b"runner" in Path(f"/proc/{pid}/cmdline").read_bytes()
            except OSError:
                match = False
            comm = "ollama runner"
        if not match:
            continue
        rss = re.search(r"^VmRSS:\s*(\d+)", _read(f"/proc/{pid}/status") or "", re.M)
        out.append((pid, comm, (int(rss.group(1)) >> 10) if rss else 0))
    return sorted(out)


def port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    """True when something is already bound to the port. Binds only; connects to nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
        except OSError:
            return True
    return False


# --------------------------------------------------------------------------
# Picture readers (mmproj)
# --------------------------------------------------------------------------

_QUANT = re.compile(r"[-_.](?:ud[-_])?(?:i?q\d+(?:_[a-z0-9]+)*|bf16|f16|f32|fp16)(?=[-_.]|$)", re.I)
_SHARD = re.compile(r"-\d{5}-of-\d{5}$")
_NOISE = {"it", "instruct", "mmproj", "gguf", "mtp"}
_SIZE = re.compile(r"^e?\d+b$")


def name_tokens(stem: str) -> list[str]:
    """Lower-case name tokens of a model or picture-reader file name without quantisation, precision,
    shard and generic words: ``gemma-4-26B-A4B-it-UD-Q4_K_M`` gives gemma, 4, 26b, a4b."""
    s = _SHARD.sub("", stem)
    s = _QUANT.sub("", s)
    return [t for t in re.split(r"[^a-z0-9]+", s.lower()) if t and t not in _NOISE]


@dataclass(frozen=True)
class MmprojCandidate:
    path: Path
    identity: tuple[str, ...]
    size: int


@dataclass
class MmprojChoice:
    mode: str                      # auto, none, path
    path: Path | None = None
    found: bool = False
    note: str = ""                 # which was picked and why, or why there is none
    others: tuple[Path, ...] = ()


def scan_gguf(roots: Sequence[Path], depth: int = MMPROJ_SCAN_DEPTH) -> tuple[list[Path], list[Path], list[str]]:
    """(picture readers, other .gguf files, notes on roots that could not be read). Looks `depth` folder
    levels down; skips hidden folders such as .cache."""
    readers: list[Path] = []
    others: list[Path] = []
    notes: list[str] = []
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            notes.append(f"{root} is not available")
            continue
        base = str(root).rstrip(os.sep).count(os.sep)
        for dirpath, dirnames, filenames in os.walk(root):
            if dirpath.count(os.sep) - base >= depth:
                dirnames[:] = []
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for fn in sorted(filenames):
                if not fn.lower().endswith(".gguf"):
                    continue
                p = Path(dirpath) / fn
                if str(p) in seen:
                    continue
                seen.add(str(p))
                (readers if fn.lower().startswith("mmproj") else others).append(p)
    return readers, others, notes


def _candidate(p: Path) -> MmprojCandidate:
    ident = name_tokens(p.stem)
    if not ident:  # a bare mmproj-BF16.gguf: the folder it sits in names the model
        ident = name_tokens(p.parent.name)
    try:
        size = p.stat().st_size
    except OSError:
        size = 0
    return MmprojCandidate(p, tuple(ident), size)


def find_mmproj(m: Mapping[str, Any], roots: Sequence[Path], scan: tuple[list[Path], list[Path], list[str]] | None = None) -> MmprojChoice:
    """Look for a picture reader that belongs to this model. A reader matches when its name tokens
    (family, version, size) are all among the model's and include a size such as 27b or e4b. With
    several matches the one beside the archive copy of the model wins, then the one whose own file
    name carries the model name, then the smaller file."""
    model_path = expand(m["file"])
    model_toks = set(name_tokens(model_path.stem))
    scan_roots = [*roots, model_path.parent]
    readers, others, notes = scan or scan_gguf(scan_roots)
    matches = []
    for p in readers:
        cand = _candidate(p)
        ident = set(cand.identity)
        if len(ident) >= 2 and any(_SIZE.match(t) for t in ident) and ident <= model_toks:
            matches.append(cand)
    if not matches:
        extra = f" ({'; '.join(notes)})" if notes else ""
        return MmprojChoice("auto", None, False, "no picture reader with this model's family and size was found" + extra)
    archive_dirs = {
        p.parent for p in others
        if p.name == model_path.name or set(name_tokens(p.stem)) == model_toks
    }
    matches.sort(key=lambda c: (
        c.path.parent not in archive_dirs,
        not name_tokens(c.path.stem),   # file name itself carries the model name
        c.size,
        str(c.path),
    ))
    best = matches[0]
    why = []
    if best.path.parent in archive_dirs:
        why.append("beside the archive copy of the model")
    why.append("matched on " + " ".join(best.identity))
    extra_tokens = sorted(model_toks - set(best.identity))
    if extra_tokens:
        why.append(f"it belongs to the base model; this model's name adds: {' '.join(extra_tokens)}")
    note = f"picked {best.path.name} ({'; '.join(why)})"
    if len(matches) > 1:
        note += f"; {len(matches) - 1} other match(es) not used"
    return MmprojChoice("auto", best.path, True, note, tuple(c.path for c in matches[1:]))


def resolve_mmproj(m: Mapping[str, Any], choice: str, roots: Sequence[Path], scan: Any = None) -> MmprojChoice:
    if choice == "none":
        return MmprojChoice("none", None, False, "--mmproj none: text only")
    if choice != "auto":
        path = expand(choice)
        if not path.is_file():
            raise ServeError(f"--mmproj file not found: {path}")
        return MmprojChoice("path", path, True, "given with --mmproj")
    return find_mmproj(m, roots, scan)


# --------------------------------------------------------------------------
# The plan: command, environment, checks
# --------------------------------------------------------------------------

#: Per-model facts about the harness config that the registry does not carry. Keyed by registry key;
#: a model not listed gets the defaults in ``harness_settings``.
CONFIG_HINTS: dict[str, dict[str, Any]] = {
    "nemotron35_super": {
        "json_schema": False,
        "note": "Nemotron's template switches thinking with /think or /no_think in the system prompt, "
                "which the harness does not send; whether it thinks, and whether a grammar then breaks "
                "its reply, is unchecked. Run tools/probe_model.py before turning json_schema on.",
    },
}


@dataclass
class Plan:
    key: str
    model: dict[str, Any]
    ctx: int                    # context of one run (one slot)
    port: int
    parallel: int = 1           # server slots (-np)
    kv_unified: bool = False    # one KV pool shared by the slots: -c is then ctx as given
    runtime: str | None = None
    runtime_label: str = ""
    exe: Path | None = None
    env_add: dict[str, str] = field(default_factory=dict)
    env_removed: list[str] = field(default_factory=list)
    argv: list[str] = field(default_factory=list)
    place: dict[str, Any] | None = None
    why_runtime: str = ""
    why_place: str = ""
    mmproj: MmprojChoice = field(default_factory=lambda: MmprojChoice("none"))
    template_kwargs: dict[str, Any] = field(default_factory=dict)
    thinking: str = "off"
    problems: list[str] = field(default_factory=list)   # `start` refuses on these unless --force
    warnings: list[str] = field(default_factory=list)
    memory_lines: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)   # the full environment for `start`

    @property
    def server_ctx(self) -> int:
        """The value of -c: llama-server splits it evenly between the slots, unless the KV is unified."""
        return self.ctx if self.kv_unified else self.ctx * self.parallel

    @property
    def can_read_pictures(self) -> bool:
        return self.mmproj.found and self.mmproj.path is not None


def server_argv(exe: Path, m: Mapping[str, Any], ctx: int, port: int, place: Mapping[str, Any] | None,
                mmproj: Path | None, mmproj_on_gpu: bool, template_kwargs: Mapping[str, Any],
                parallel: int = 1, kv_unified: bool = False) -> list[str]:
    """llama-server's command line, in moe's order (moe/backends.py ``server_argv``) with the
    picture reader and chat-template defaults at the end. ``ctx`` is the context of one run: ``-c`` is
    ``ctx * parallel`` (llama-server splits it between the slots), or ``ctx`` itself with ``kv_unified``,
    which adds ``--kv-unified`` so the slots share one pool."""
    total = ctx if kv_unified else ctx * parallel
    a = [str(exe), "-m", os.path.expanduser(m["file"]), "-c", str(total), "-np", str(parallel), "--cache-ram", "0",
         "--host", "127.0.0.1", "--port", str(port), "--reasoning", "auto", "--temp", "0", "--seed", "42",
         "-fa", m.get("flash_attn", "on"), "-b", str(m.get("batch", 2048)), "-ub", str(m.get("ubatch", 512))]
    p = place or {}
    t = p.get("threads", m.get("threads", 6))
    a += ["-t", str(t), "-tb", str(p.get("threads_batch", m.get("threads_batch", t)))]
    if place:
        a += ["-ngl", str(p.get("ngl", 99)), "--fit", "off"]
        if p.get("ncmoe"):
            a += ["-ncmoe", str(p["ncmoe"])]
    load_mode = m.get("load_mode") or ("none" if p.get("ncmoe") else None)
    if load_mode:
        a += ["-lm", load_mode]
    if m.get("cache_type"):
        a += ["-ctk", m["cache_type"], "-ctv", m["cache_type"]]
    if kv_unified:
        a.append("--kv-unified")
    a += list(m.get("extra_args", ()))
    if mmproj is not None:
        a += ["--mmproj", str(mmproj)]
        if not mmproj_on_gpu:
            a.append("--no-mmproj-offload")  # moe's default: the projector runs on the CPU, VRAM stays free
    if template_kwargs:
        a += ["--chat-template-kwargs", json.dumps(dict(template_kwargs), separators=(",", ":"))]
    return a


def server_env(rt: Mapping[str, Any], environ: Mapping[str, str]) -> tuple[dict[str, str], dict[str, str], list[str]]:
    """(full environment, variables added by the runtime, names removed), as moe ``server_env``."""
    removed = sorted(k for k in environ if k.startswith(SCRUBBED_ENV_PREFIXES))
    env = {k: v for k, v in environ.items() if k not in removed}
    added = {k: v.replace("{exe_dir}", str(rt["exe"].parent)) for k, v in rt.get("env", {}).items()}
    env.update(added)
    return env, added, removed


def can_disable_thinking(m: Mapping[str, Any]) -> bool:
    """False for a model whose only switch is a reasoning_effort level with no 'off' (GPT-OSS)."""
    kw = m.get("template_kwargs") or {}
    return not ("reasoning_effort" in kw and "think_off" not in m)


def default_thinking(m: Mapping[str, Any]) -> str:
    return "off" if can_disable_thinking(m) else "low"


def chat_template_defaults(m: Mapping[str, Any], thinking: str) -> dict[str, Any]:
    """The chat-template variables moe sends with every request for this thinking setting. The harness
    sends only enable_thinking (and a reasoning_effort when thinking is on), so the rest is given to the
    server as its default."""
    kw = dict(m.get("template_kwargs") or {})
    switch = m.get("think_off" if thinking == "off" else "think_on") or {}
    kw.update(switch.get("template_kwargs") or {})
    if "reasoning_effort" in kw and "think_on" not in m and "think_off" not in m and thinking != "off":
        kw["reasoning_effort"] = thinking  # GPT-OSS: the level the harness config asks for
    return kw


def build_plan(reg: Mapping[str, Any], key: str, *, ctx: int = DEFAULT_CTX, port: int = DEFAULT_PORT,
               runtime: str | None = None, mmproj: str = "auto", mmproj_on_gpu: bool = False,
               thinking: str = "auto", roots: Sequence[Path] = MMPROJ_ROOTS,
               environ: Mapping[str, str] | None = None, parallel: int = 1, kv_unified: bool = False) -> Plan:
    if parallel < 1:
        raise ServeError("--parallel must be 1 or more")
    if kv_unified and parallel < 2:
        raise ServeError("--kv-unified shares one KV pool between slots, so it needs --parallel 2 or more")
    keys = model_keys(reg)
    if key not in keys:
        raise ServeError(f"unknown model {key!r}; choose from: {', '.join(keys)}")
    m = reg[key]
    if is_strata_model(m):
        raise ServeError(
            f"{key} ({m['name']}) is served by Strata, not llama.cpp. Start it with: "
            f"strata launch --preset {m.get('strata_profile', '...')} --no-tui"
        )
    if m.get("max_ctx") and ctx > m["max_ctx"]:
        raise ServeError(f"{m['name']} is configured for at most {m['max_ctx']:,} context tokens; use --ctx {m['max_ctx']}")
    plan = Plan(key, dict(m), ctx, port, parallel=parallel, kv_unified=kv_unified)

    # Runtime: the first usable one in the model's own list, else the registry order (moe _planned).
    order = m.get("runtimes")
    rts = usable_runtimes(reg, runtime, order)
    if not rts:
        raise ServeError("no llama-server build can run here: " + (missing_runtimes(reg, runtime, order) or "none is defined"))
    name, rt = next(iter(rts.items()))
    plan.runtime, plan.runtime_label, plan.exe = name, rt.get("label", name), rt["exe"]
    source = f"--runtime {runtime}" if runtime else (f"the model's own list ({', '.join(order)})" if order else
                                                      f"the registry order ({', '.join(reg.get('_runtime_order', ()))})")
    plan.why_runtime = f"{plan.runtime_label} ({name}): first usable runtime in {source}"
    order_list = list(order or reg.get("_runtime_order", ()))
    earlier = order_list[: order_list.index(name)] if (not runtime and name in order_list) else []
    skipped = missing_runtimes(reg, None, earlier) if earlier else ""
    if skipped:
        plan.why_runtime += f"; earlier ones are not usable: {skipped}"

    # Placement: smallest calibrated row that covers ctx (moe pick_place); otherwise llama.cpp places it.
    plan.place = pick_place(m, name, ctx)
    if plan.place:
        p = plan.place
        moe = f"ngl {p.get('ngl', 99)}" + (f", ncmoe {p['ncmoe']}" if p.get("ncmoe") else "") + f", threads {p.get('threads', m.get('threads', 6))}"
        plan.why_place = f"registry placement for {name}, smallest row covering {ctx}: row ctx {p['ctx']} ({moe})"
        if p.get("measured"):
            plan.why_place += f", measured {p['measured']}"
    else:
        rows = [p["ctx"] for p in m.get("place", {}).get(name, [])]
        plan.why_place = (f"no registry placement for {name} covers {ctx} (rows: {', '.join(map(str, rows)) or 'none'}): "
                          "llama.cpp places the model itself (no -ngl, no --fit off)")
        plan.warnings.append(f"no measured placement covers context {ctx}; llama.cpp will place the model "
                             "itself and the memory figures below are guesses")

    plan.mmproj = resolve_mmproj(m, mmproj, roots)
    plan.thinking = default_thinking(m) if thinking == "auto" else thinking
    if plan.thinking == "off" and not can_disable_thinking(m):
        plan.warnings.append("this model cannot turn reasoning off; thinking = off only stops the harness from asking for it")
    plan.template_kwargs = chat_template_defaults(m, plan.thinking)

    env, added, removed = server_env(rt, os.environ if environ is None else environ)
    plan.env_add, plan.env_removed = added, removed
    plan.argv = server_argv(plan.exe, m, ctx, port, plan.place, plan.mmproj.path, mmproj_on_gpu, plan.template_kwargs,
                            parallel=parallel, kv_unified=kv_unified)
    if parallel > 1:
        # Placement rows are measured with one slot at their own ctx. The row is picked for one run's ctx, so
        # -ngl stays, but its memory figures say nothing about the KV of the other slots.
        kv = (f"the slots share one KV pool of {ctx} tokens" if kv_unified
              else f"the KV cache holds {plan.server_ctx} tokens, {parallel} times one run's {ctx}")
        plan.warnings.append(
            f"{parallel} slots: no measured placement covers this setting (placement rows are measured with one slot); "
            f"{kv}, and the memory checks below assume one slot of {ctx} tokens")
    plan.env = env
    check_resources(plan, reg)
    return plan


def mib(n: int | float) -> str:
    return f"{int(n):,} MiB"


def check_resources(plan: Plan, reg: Mapping[str, Any]) -> None:
    """Memory, files, port and other servers. Fills plan.memory_lines, plan.problems, plan.warnings."""
    m = plan.model
    missing = [str(p) for p in model_files(m) if not p.is_file()]
    if missing:
        plan.problems.append("model file not found: " + ", ".join(missing))

    ram_need = (plan.place or {}).get("ram_mib") or m.get("ram_mib_auto") or DEFAULT_RAM_NEED_MIB
    guessed = not ((plan.place or {}).get("ram_mib") or m.get("ram_mib_auto"))
    proj_mib = 0
    if plan.mmproj.path is not None:
        try:
            proj_mib = plan.mmproj.path.stat().st_size >> 20
        except OSError:
            pass
    need = ram_need + proj_mib
    avail = mem_available_mib()
    short = need + RAM_SPARE_MIB - avail
    src = "placement row" if (plan.place or {}).get("ram_mib") else ("registry ram_mib_auto" if m.get("ram_mib_auto") else "moe's default guess")
    detail = f"{mib(ram_need)} ({src}{', a guess' if guessed else ''})" + (f" + {mib(proj_mib)} picture reader" if proj_mib else "")
    plan.memory_lines.append(f"RAM:  needs {detail} = {mib(need)}, plus {mib(RAM_SPARE_MIB)} spare; available now {mib(avail)}")
    others = model_servers(exclude=[os.getpid()])
    if short > 0:
        plan.problems.append(f"not enough free RAM: short by {mib(short)}")

    place_vram = (plan.place or {}).get("vram_mib")
    v = vram_mib()
    if v is None:
        plan.memory_lines.append("VRAM: no GPU memory figures available on this machine")
    elif not place_vram:
        plan.memory_lines.append(f"VRAM: the placement has no measured figure; free now {mib(v[0] - v[1])} of {mib(v[0])}")
        if v[0] - v[1] < 2048 and (plan.place or {}).get("ngl", 99) > 0:
            plan.warnings.append(f"the GPU has only {mib(v[0] - v[1])} free and this placement has no measured VRAM figure; "
                                 "it will probably not load while another model server holds the GPU")
    else:
        free = v[0] - v[1]
        vshort = place_vram + GPU_SPARE_MIB - free
        plan.memory_lines.append(f"VRAM: needs {mib(place_vram)} plus {mib(GPU_SPARE_MIB)} spare; free now {mib(free)} of {mib(v[0])}")
        if vshort > 0:
            plan.problems.append(f"not enough free VRAM: short by {mib(vshort)}")
    if others:
        listing = ", ".join(f"{name} (pid {pid}, {mib(rss)} resident)" for pid, name, rss in others)
        plan.memory_lines.append(f"Other model servers running: {listing}")
        if any(n.startswith("strata") for _p, n, _r in others):
            hint = "stop it first (strata launch --stop)"
        else:
            hint = "stop it first"
        if plan.problems:
            plan.problems.append(f"another model server is running: {listing}; {hint}")
    if port_in_use(plan.port):
        plan.problems.append(f"port {plan.port} is already in use")
    if plan.port in RESERVED_PORTS:
        plan.problems.append(f"port {plan.port} is where {RESERVED_PORTS[plan.port]} listens; use another port")
    if plan.mmproj.path is not None and not plan.mmproj.path.is_file():
        plan.problems.append(f"picture reader not found: {plan.mmproj.path}")


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------


def format_command(plan: Plan) -> str:
    """The command as a shell snippet that can be pasted: env part, then flags one group per line."""
    lines = []
    env_parts = [f"-u {shlex.quote(k)}" for k in plan.env_removed] + [f"{k}={shlex.quote(v)}" for k, v in plan.env_add.items()]
    head = "env " + " ".join(env_parts) + " \\" if env_parts else ""
    if head:
        lines.append(head)
    argv = plan.argv
    lines.append(f"  {shlex.quote(argv[0])} \\")
    i = 1
    groups = []
    while i < len(argv):
        if i + 1 < len(argv) and argv[i].startswith("-") and not argv[i + 1].startswith("-"):
            groups.append(f"{argv[i]} {shlex.quote(argv[i + 1])}")
            i += 2
        else:
            groups.append(shlex.quote(argv[i]))
            i += 1
    for n, g in enumerate(groups):
        lines.append("  " + g + (" \\" if n + 1 < len(groups) else ""))
    return "\n".join(lines)


def picture_line(plan: Plan) -> str:
    if plan.can_read_pictures:
        return f"YES: the server will load the picture reader {plan.mmproj.path} ({plan.mmproj.note}); it runs on the CPU unless --mmproj-gpu"
    return f"NO: text only ({plan.mmproj.note}); use help.preset = text_only with this model"


def describe(plan: Plan) -> str:
    m = plan.model
    out = [
        f"Model:    {plan.key}  {m['name']}",
        f"File:     {m['file']}",
        f"Context:  {plan.ctx} tokens" + (
            "" if plan.parallel == 1 else
            f" per run; {plan.parallel} slots (-np {plan.parallel}), -c {plan.server_ctx}"
            + (" in one shared KV pool (--kv-unified)" if plan.kv_unified else f" ({plan.ctx} each)")),
        f"Runtime:  {plan.why_runtime}",
        f"Place:    {plan.why_place}",
        f"Pictures: {picture_line(plan)}",
        f"Thinking: harness default for this server: {plan.thinking}"
        + (f"; chat-template defaults given to the server: {json.dumps(plan.template_kwargs)}" if plan.template_kwargs else ""),
        f"Listens:  http://127.0.0.1:{plan.port}/v1",
        "",
        "Command:",
        format_command(plan),
        "",
        "Memory:",
        *[f"  {line}" for line in plan.memory_lines],
    ]
    if plan.warnings:
        out += ["", *[f"WARNING: {w}" for w in plan.warnings]]
    if plan.problems:
        out += ["", "WILL NOT START (use --force to try anyway):", *[f"  - {p}" for p in plan.problems]]
    else:
        out += ["", "Checks passed: the model files exist, the port is free and the memory looks sufficient."]
    return "\n".join(out)


def human_size(n: int | None) -> str:
    if n is None:
        return "-"
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def list_models(reg: Mapping[str, Any], roots: Sequence[Path] = MMPROJ_ROOTS) -> str:
    keys = model_keys(reg)
    scan = scan_gguf(roots)
    order = ", ".join(reg.get("_runtime_order", ()))
    out = [f"{len(keys)} models in the registry (runtime order: {order}; default key: {reg.get('default', '-')})", ""]
    for key in keys:
        m = reg[key]
        if is_strata_model(m):
            out.append(f"{key:18} {m['name']}")
            out.append(f"{'':18} served by Strata (not llama.cpp); this tool does not start it")
            out.append("")
            continue
        size = file_size_bytes(m)
        present = all(p.is_file() for p in model_files(m))
        rts = ", ".join(m.get("runtimes") or reg.get("_runtime_order", ()))
        mm = find_mmproj(m, roots, (scan[0], scan[1], []))
        pic = f"yes ({mm.path.name})" if mm.found and mm.path else "no, text only"
        out.append(f"{key:18} {m['name']}")
        out.append(f"{'':18} {human_size(size):>8}   file: {'present' if present else 'MISSING'}   runtimes: {rts}   pictures: {pic}")
        out.append(f"{'':18} {m.get('about', '')}")
        out.append("")
    notes = scan[2]
    if notes:
        out.append("Picture reader search: " + "; ".join(notes))
    return "\n".join(out).rstrip() + "\n"


# --------------------------------------------------------------------------
# Harness config
# --------------------------------------------------------------------------


def toml_str(s: str) -> str:
    return json.dumps(s)  # a JSON string is a valid TOML basic string


def harness_settings(plan: Plan) -> dict[str, Any]:
    """The [model] and [help] values for this server. The reasons are written into the file."""
    hint = CONFIG_HINTS.get(plan.key, {})
    thinking = plan.thinking
    on = thinking != "off"
    schema = hint.get("json_schema", not on)
    big = (plan.model.get("ram_mib_auto") or (plan.place or {}).get("ram_mib") or 0) > 30000
    return {
        "name": _SHARD.sub("", Path(plan.model["file"]).name.removesuffix(".gguf")),
        "thinking": thinking,
        "max_tokens": 1500 if on else 300,
        "json_schema": schema,
        "request_timeout_s": 600.0 if big else 120.0,
        "preset": "baseline" if plan.can_read_pictures else "text_only",
        "note": hint.get("note", ""),
    }


def config_toml(plan: Plan) -> str:
    s = harness_settings(plan)
    m = plan.model
    on = s["thinking"] != "off"
    lines = [
        f"# Harness config for {plan.key} ({m['name']}) served by llama.cpp. Written by tools/serve_model.py;",
        "# rewrite it with --write-config rather than editing the generated values by hand.",
        f"# Start the server:  .venv/bin/python tools/serve_model.py start {plan.key} --port {plan.port}",
        f"# Check it:          .venv/bin/python tools/probe_model.py configs/models/{plan.key}.toml",
        f"# Runtime: {plan.runtime_label}.  Context {plan.ctx}"
        + ("." if plan.parallel == 1 else f" per run, {plan.parallel} slots."),
        "# Picture reader: " + (str(plan.mmproj.path) if plan.can_read_pictures else "none found, so this model gets text only (preset text_only)."),
        "# Every omitted key takes its default (see example.toml).",
        "",
        "[model]",
        f'base_url = "http://127.0.0.1:{plan.port}/v1"',
        f"name = {toml_str(s['name'])}",
        "temperature = 0.2",
        f"max_tokens = {s['max_tokens']}" + ("   # thinking tokens count against this" if on else ""),
        f"thinking = {toml_str(s['thinking'])}"
        + ("   # this model cannot turn reasoning off; the level is a request to the template" if on and not can_disable_thinking(m) else ""),
        '# llama-server reads chat_template_kwargs.enable_thinking per request (what moe sends); thinking comes back',
        '# in reasoning_content.',
        'thinking_style = "chat_template_kwargs"',
        f"request_timeout_s = {s['request_timeout_s']}",
        f"json_schema = {'true' if s['json_schema'] else 'false'}"
        + ("   # llama.cpp turns the schema into a grammar, so the reply is valid JSON" if s["json_schema"] else ""),
    ]
    if not s["json_schema"]:
        lines.append("# json_schema is off: " + ("a grammar and a reasoning model's thinking phase may conflict" if on
                                                  else "not checked for this model") + "; try true after tools/probe_model.py.")
    if s["note"]:
        lines.append(f"# Note: {s['note']}")
    lines += [
        "",
        "[help]",
        f"preset = {toml_str(s['preset'])}",
        "",
        "[run]",
        'scenario = "S1"',
        "trials = 3",
        'rom_path = "../../Pokemon Fire Red.gba"',
        'runs_dir = "../../runs"',
        "base_seed = 1000",
        "",
    ]
    return "\n".join(lines)


def write_config(plan: Plan, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{plan.key}.toml"
    path.write_text(config_toml(plan), encoding="utf-8")
    return path


def validate_config(path: Path) -> str:
    """Load the written file with the harness's own loader. Returns '' when fine, else the problem."""
    sys.path.insert(0, str(REPO_ROOT))
    try:
        from harness.core.config import ConfigError, load_config
    except ImportError as exc:
        return f"not checked (cannot import the harness: {exc})"
    finally:
        sys.path.remove(str(REPO_ROOT))
    try:
        load_config(path)
    except ConfigError as exc:
        return f"INVALID: {exc}"
    return ""


# --------------------------------------------------------------------------
# start
# --------------------------------------------------------------------------


def run_server(plan: Plan) -> int:
    """Run llama-server in the foreground until it exits or Ctrl-C. The child gets its own process group,
    so Ctrl-C reaches it only through us, and dies with this process (setpriv) even after a crash."""
    argv = list(plan.argv)
    setpriv = shutil.which("setpriv")
    if setpriv:
        argv = [setpriv, "--pdeathsig", "TERM", "--", *argv]
    env = plan.env
    try:
        proc = subprocess.Popen(argv, env=env, start_new_session=True)
    except OSError as exc:
        raise ServeError(f"could not start {plan.exe}: {exc}") from exc
    print(f"\nllama-server started (pid {proc.pid}). Ctrl-C stops it. Harness config: configs/models/{plan.key}.toml\n", flush=True)
    try:
        return proc.wait()
    except KeyboardInterrupt:
        print("\nStopping the server...", flush=True)
        for sig, wait in ((signal.SIGTERM, 30), (signal.SIGKILL, 10)):
            try:
                os.killpg(proc.pid, sig)
            except (ProcessLookupError, PermissionError):
                break
            try:
                proc.wait(wait)
                break
            except subprocess.TimeoutExpired:
                continue
        return 130


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="serve_model.py", description=__doc__.split("\n\n")[0])
    p.add_argument("--registry", help=f"model registry (default: ${REGISTRY_ENV} or {DEFAULT_REGISTRY})")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list the registry's models")
    for name, help_ in (("show", "print the command and checks; start nothing"), ("start", "run the server in the foreground")):
        s = sub.add_parser(name, help=help_)
        s.add_argument("key", help="registry key, see `list`")
        s.add_argument("--ctx", default=str(DEFAULT_CTX), help=f"context tokens (default {DEFAULT_CTX})")
        s.add_argument("--mmproj", default="auto", help="PATH, auto (search the model folders) or none")
        s.add_argument("--mmproj-gpu", action="store_true", help="run the picture reader on the GPU (default: CPU, as moe)")
        s.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"default {DEFAULT_PORT}")
        s.add_argument("--parallel", type=int, default=1, metavar="N",
                       help="server slots (-np N); -c becomes ctx x N so --ctx stays per run (default 1)")
        s.add_argument("--kv-unified", action="store_true",
                       help="with --parallel: one KV pool shared by the slots, -c = --ctx as given")
        s.add_argument("--runtime", help="force one registry runtime (moe's `only`)")
        s.add_argument("--thinking", choices=("auto", "off", "low", "medium", "high"), default="auto",
                       help="thinking level the written config asks for (default: off, or low if the model cannot turn it off)")
        s.add_argument("--write-config", action="store_true", help="write configs/models/KEY.toml")
        s.add_argument("--config-dir", type=Path, default=REPO_ROOT / "configs" / "models", help=argparse.SUPPRESS)
        s.add_argument("--mmproj-dir", action="append", default=[], type=Path, help="extra folder to search for picture readers")
        if name == "start":
            s.add_argument("--force", action="store_true", help="start even if a check fails")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        reg = load_registry(registry_path(args.registry))
        if args.cmd == "list":
            print(list_models(reg), end="")
            return 0
        plan = build_plan(
            reg, args.key, ctx=parse_ctx(args.ctx), port=args.port, runtime=args.runtime, mmproj=args.mmproj,
            mmproj_on_gpu=args.mmproj_gpu, thinking=args.thinking, roots=(*MMPROJ_ROOTS, *args.mmproj_dir),
            parallel=args.parallel, kv_unified=args.kv_unified,
        )
        print(describe(plan))
        if args.write_config:
            path = write_config(plan, args.config_dir)
            problem = validate_config(path)
            print(f"\nWrote {path}" + (f"\n  config check: {problem}" if problem else " (loads with load_config)"))
            if problem.startswith("INVALID"):
                return 2
        if args.cmd == "show":
            return 0
        if plan.problems and not args.force:
            print("\nNot starting. Fix the problems above, or pass --force.", file=sys.stderr)
            return 1
        return run_server(plan)
    except ServeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
