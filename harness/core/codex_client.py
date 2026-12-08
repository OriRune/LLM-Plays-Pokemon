"""Model calls through the user's own Codex CLI (``model.backend = "codex_cli"``, WP3.11).

The user's decision of Dec 7, 2026: try high-end hosted models through their Codex subscription. It is
an exception to AGENTS.md rule 9, like OpenRouter: the prompt and the screenshot go to OpenAI, so the
config must set ``model.allow_remote_url = true``. ``ModelClient(config.model)`` returns a
``CodexCliClient`` for such a config, so every caller (the loop, the runner, the probes) works unchanged.

One ``complete`` call is one ``codex exec`` run:

* in a fresh empty temporary directory (``--cd``; never the repository or ``runs/``), removed afterwards,
  with ``--sandbox read-only``, ``--ephemeral`` (no session files), ``--skip-git-repo-check``,
  ``--ignore-user-config`` and ``--ignore-rules`` (none of the user's MCP servers, plugins, hooks or
  trust settings), approvals off, the shell, apps, plugins, image generation, browser and computer use
  and hooks disabled, web search off;
* the system message replaces Codex's own instructions (``-c model_instructions_file``, a file in that
  directory), with ``CHANNEL_NOTE`` after it; the CLI's skill list, environment block (working directory,
  date, time zone), permissions and collaboration-mode texts are left out. What the model sees is the game
  prompt, a short multi-agent block the CLI always adds, and nothing about the user;
* the rest of the conversation goes on stdin: one user message as it is, or (after an invalid reply) the
  whole exchange as a transcript; each image (the frame the prompt attaches) is written into the
  directory and passed with ``--image``, and the text says where it is attached;
* ``-m model.name`` and ``-c model_reasoning_effort=...`` (``model.reasoning_effort``, else from the call's
  thinking level: see ``effort_for``), ``-c model_reasoning_summary="auto"``, so the thinking summaries
  come back as ``reasoning`` items;
* ``--json`` events on stdout are read as they come (``on_delta`` sees each reasoning summary and the reply
  as it completes, with ``model.stream``), and ``--output-last-message`` is the reply's fallback.

The environment of the child is an allowlist (``ENV_KEEP``: home, path, locale, time zone, temporary and
XDG folders, ``CODEX_HOME``, certificate paths): every other variable, ``OPENROUTER_API_KEY``,
``OPENAI_API_KEY`` and ``CODEX_API_KEY`` among them, is left out, so the CLI uses its own login (the
subscription), never a key, and sees no other secret.

The response: ``text`` is the last agent message, ``thinking`` the reasoning summaries; token counts are
the CLI's ``turn.completed`` usage (``input_tokens`` as prompt tokens, ``cached_input_tokens`` as cached,
``output_tokens`` as completion tokens, ``reasoning_output_tokens`` as thinking tokens, a count, not an
estimate); ``cost_usd`` is 0 (the subscription is not billed per call), and ``request_options`` holds
``backend: "codex_cli"``, the billing note, the effort, the argument list (paths in the temporary
directory included, never a secret), ``seed`` with ``seed_supported: false`` (the CLI takes none) and
``max_tokens`` with ``max_tokens_applied: false`` (nor a token cap). ``truncated`` is always false.

Errors are ``ModelError`` as for the HTTP client: ``timeout`` when the run outlasts
``model.request_timeout_s`` (the whole run, not a silence; its process group is ended); ``http`` with
status 429 for a usage or rate limit and 401 for a login problem, which the loop's outage wait does not
wait on (a limit can last hours); ``http`` 400 for a model or option the CLI refuses; ``connection`` for
any other failed run (the outage wait tries again); ``malformed`` for a run that ended with no reply;
``config`` for a missing CLI or an image it cannot pass. The CLI's stderr and error events are kept in
the error's ``body``, with anything that looks like a token removed. Calls are not retried here.

``list_models`` and ``context_window`` read the CLI's model cache (``$CODEX_HOME/models_cache.json``)
and make no network call.
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from harness.core.config import THINKING_LEVELS, ModelConfig
from harness.core.model_client import ModelError, ModelResponse

__all__ = [
    "BILLING_NOTE",
    "CHANNEL_NOTE",
    "CodexCliClient",
    "ENV_KEEP",
    "child_env",
    "effort_for",
    "scrub_secrets",
]

#: Environment variables the child keeps (``LC_*`` and ``XDG_*`` by prefix). Everything else is dropped.
ENV_KEEP = frozenset({
    "HOME", "PATH", "LANG", "LANGUAGE", "TZ", "TMPDIR", "TERM", "CODEX_HOME", "SSL_CERT_FILE", "SSL_CERT_DIR",
})
_ENV_PREFIXES = ("LC_", "XDG_")

#: Said in ``request_options`` of every call.
BILLING_NOTE = "ChatGPT subscription through the Codex CLI login; no per-call cost (usage counts toward its limits)"

#: Put after the system message, so the model knows the channel and uses no tools.
CHANNEL_NOTE = (
    "(About this channel: you are called as a plain model through a command-line client. Use no tools: run no "
    "commands, read no files, search nothing. Everything you need is in this conversation; a screenshot, when "
    "there is one, is attached as an image. Reply with exactly the text asked for above: where a JSON object is "
    "asked for, the JSON object alone, with no code fence and no words around it.)"
)

#: Features the CLI is told to leave off (names from ``codex features list``, codex-cli 0.174.0).
_DISABLED = ("shell_tool", "apps", "plugins", "image_generation", "browser_use", "browser_use_external",
             "computer_use", "in_app_browser", "hooks", "multi_agent", "memories")

#: Codex's own prompt parts left out (config keys of codex-cli 0.174.0; checked with ``codex debug prompt-input``).
_QUIET = ("skills.include_instructions=false", "include_environment_context=false",
          "include_permissions_instructions=false", "include_collaboration_mode_instructions=false",
          "include_apps_instructions=false", "approval_policy=\"never\"", "web_search=\"disabled\"",
          "model_reasoning_summary=\"auto\"")

_IMAGE_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/webp": ".webp",
                "image/gif": ".gif"}
_BODY_CAP = 4000
_SECRETS = (
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]*"),       # a JWT (the login's tokens)
    re.compile(r"(?i)((?:access|refresh|id)_token|api[_-]?key|authorization)(\W{1,4})[A-Za-z0-9._~+/=-]{8,}"),
)


def scrub_secrets(text: str) -> str:
    """``text`` with anything that looks like a bearer token, an API key or a login token replaced."""
    for pattern in _SECRETS:
        if pattern.groups >= 2:
            text = pattern.sub(lambda m: m.group(1) + m.group(2) + "[redacted]", text)
        else:
            text = pattern.sub("[redacted]", text)
    return text


def _clip(text: str) -> str:
    text = scrub_secrets(text)
    return text if len(text) <= _BODY_CAP else text[:_BODY_CAP] + f"... [{len(text) - _BODY_CAP} more characters]"


def child_env(parent: Mapping[str, str] | None = None) -> dict[str, str]:
    """The child's environment: only ``ENV_KEEP`` and the ``LC_``/``XDG_`` variables of ``parent``
    (default: this process's)."""
    parent = os.environ if parent is None else parent
    return {k: v for k, v in parent.items() if k in ENV_KEEP or k.startswith(_ENV_PREFIXES)}


def effort_for(config: ModelConfig, thinking: str | None = None) -> str:
    """The reasoning effort a call asks the CLI for: ``model.reasoning_effort`` when set, else from the
    call's thinking level (``thinking``, else ``model.thinking``): off and low are ``low``."""
    if config.reasoning_effort:
        return config.reasoning_effort
    level = config.thinking if thinking is None else thinking
    if level not in THINKING_LEVELS:
        raise ModelError("config", f"thinking must be one of {', '.join(THINKING_LEVELS)}, got {level!r}")
    return "low" if level in ("off", "low") else level


def _codex_home(env: Mapping[str, str]) -> Path:
    home = env.get("CODEX_HOME")
    return Path(home).expanduser() if home else Path(env.get("HOME", "~")).expanduser() / ".codex"


def _text_of(content: Any) -> list[tuple[str, Any]]:
    """A message's content as ``("text", str)`` and ``("image", url)`` parts."""
    if content is None:
        return []
    if isinstance(content, str):
        return [("text", content)]
    if not isinstance(content, list):
        raise ModelError("config", f"message content has type {type(content).__name__}, expected a string or a list")
    parts: list[tuple[str, Any]] = []
    for part in content:
        if not isinstance(part, Mapping):
            raise ModelError("config", "message content has a part that is not an object")
        if part.get("type") == "text" and isinstance(part.get("text"), str):
            parts.append(("text", part["text"]))
        elif part.get("type") == "image_url":
            image = part.get("image_url")
            url = image.get("url") if isinstance(image, Mapping) else image
            parts.append(("image", url))
        else:
            raise ModelError("config", f"message content part of type {part.get('type')!r} cannot be passed to the Codex CLI")
    return parts


def _save_image(url: Any, folder: Path, n: int) -> Path:
    if not isinstance(url, str) or not url.startswith("data:") or ";base64," not in url:
        raise ModelError("config", "only images given as base64 data: URLs can be passed to the Codex CLI")
    head, data = url[5:].split(";base64,", 1)
    suffix = _IMAGE_TYPES.get(head.strip().lower())
    if suffix is None:
        raise ModelError("config", f"an image of type {head!r} cannot be passed to the Codex CLI")
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise ModelError("config", "an image's base64 data is not valid") from None
    path = folder / f"image_{n}{suffix}"
    path.write_bytes(raw)
    return path


def build_input(messages: Sequence[Mapping[str, Any]], folder: Path) -> tuple[str, str, list[Path]]:
    """``(instructions, prompt, images)`` for one call: the system messages (with ``CHANNEL_NOTE``), the
    text for stdin and the image files written into ``folder``, in order."""
    system = [m for m in messages if m.get("role") == "system"]
    rest = [m for m in messages if m.get("role") != "system"]
    if not rest:
        raise ModelError("config", "no user message to send")
    instructions = "\n\n".join(
        text for m in system for kind, text in _text_of(m.get("content")) if kind == "text" and text.strip()
    )
    instructions = (instructions + "\n\n" if instructions else "") + CHANNEL_NOTE
    images: list[Path] = []

    def render(content: Any) -> str:
        out: list[str] = []
        for kind, value in _text_of(content):
            if kind == "text":
                out.append(value)
            else:
                images.append(_save_image(value, folder, len(images) + 1))
                out.append(f"[Image {len(images)} is attached here.]")
        return "\n\n".join(p for p in out if p)

    if len(rest) == 1 and rest[0].get("role") == "user":
        return instructions, render(rest[0].get("content")), images
    blocks = ["This conversation so far, oldest first. Answer its last USER message."]
    for m in rest:
        role = m.get("role")
        label = {"user": "USER", "assistant": "ASSISTANT (your earlier reply)"}.get(role)
        if label is None:
            raise ModelError("config", f"a message with role {role!r} cannot be passed to the Codex CLI")
        blocks.append(f"=== {label} ===\n{render(m.get('content'))}")
    return instructions, "\n\n".join(blocks), images


def _classify(message: str) -> tuple[str, int | None]:
    """``(kind, status)`` for a failed run from what it said."""
    low = message.lower()
    if any(w in low for w in ("usage limit", "rate limit", "too many requests", "429", "quota")):
        return "http", 429
    if any(w in low for w in ("401", "unauthorized", "not logged in", "log in", "login", "authenticat")):
        return "http", 401
    if any(w in low for w in ("not supported", "does not exist", "unknown model", "invalid value", "400 bad request",
                              "unsupported", "invalid_request")):
        return "http", 400
    return "connection", None


class CodexCliClient:
    """``codex exec`` as a model client: the same ``complete``, ``list_models`` and ``context_window`` as
    ``ModelClient``, and an ``on_delta`` attribute. One call at a time."""

    def __init__(
        self,
        config: ModelConfig,
        *,
        retry_delay_s: float = 1.0,
        on_delta: Callable[[str, str], None] | None = None,
        env: Mapping[str, str] | None = None,
    ):
        """``env`` replaces this process's environment as the source of the child's (tests)."""
        if config.backend != "codex_cli":
            raise ModelError("config", f"CodexCliClient needs model.backend = \"codex_cli\", got {config.backend!r}")
        self.config = config
        self.retry_delay_s = retry_delay_s  # unused: calls are not retried here
        self.on_delta = on_delta
        self._env = child_env(env)
        self._version: str | None = None

    def __repr__(self) -> str:
        return f"CodexCliClient(name={self.config.name!r}, codex_path={self.config.codex_path!r})"

    # -- the CLI -------------------------------------------------------------

    def executable(self) -> str:
        """The CLI's path. Raises a ``config`` ``ModelError`` when it cannot be found."""
        name = self.config.codex_path
        if os.sep in name or name.startswith("~"):
            path = Path(name).expanduser()
            if path.is_file() and os.access(path, os.X_OK):
                return str(path)
        else:
            found = shutil.which(name, path=self._env.get("PATH"))
            if found:
                return found
            fallback = Path(self._env.get("HOME", "~")).expanduser() / ".local" / "bin" / name
            if fallback.is_file() and os.access(fallback, os.X_OK):
                return str(fallback)
        raise ModelError("config", f"the Codex CLI {name!r} was not found (model.codex_path)")

    def version(self) -> str | None:
        """``codex --version``, asked once (no network call); None when it does not answer."""
        if self._version is None:
            try:
                done = subprocess.run([self.executable(), "--version"], env=self._env, capture_output=True,
                                      text=True, timeout=20, stdin=subprocess.DEVNULL)
                self._version = done.stdout.strip() or "unknown"
            except (OSError, subprocess.SubprocessError, ModelError):
                self._version = "unknown"
        return self._version

    def command(self, folder: Path, *, effort: str, images: Sequence[Path], schema_file: Path | None) -> list[str]:
        """The argument list of one call."""
        args = [
            self.executable(), "exec", "--json", "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only",
            "--ignore-user-config", "--ignore-rules", "--color", "never", "--cd", str(folder),
            "-m", self.config.name,
            "-c", f"model_reasoning_effort={json.dumps(effort)}",
            "-c", f"model_instructions_file={json.dumps(str(folder / 'instructions.md'))}",
        ]
        for item in _QUIET:
            args += ["-c", item]
        for feature in _DISABLED:
            args += ["--disable", feature]
        args += ["--output-last-message", str(folder / "last_message.txt")]
        if schema_file is not None:
            args += ["--output-schema", str(schema_file)]
        args += [f"--image={p}" for p in images]
        return args

    # -- public calls ----------------------------------------------------------

    def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        seed: int,
        schema: Mapping[str, Any] | None = None,
        max_tokens: int | None = None,
        thinking: str | None = None,
    ) -> ModelResponse:
        """Run ``codex exec`` on ``messages`` and return the reply. Raises ``ModelError``."""
        if not messages:
            raise ModelError("config", "no messages to send")
        level = self.config.thinking if thinking is None else thinking
        effort = effort_for(self.config, thinking)
        folder = Path(tempfile.mkdtemp(prefix="harness-codex-"))
        try:
            instructions, prompt, images = build_input(messages, folder)
            (folder / "instructions.md").write_text(instructions, encoding="utf-8")
            schema_file = None
            if self.config.json_schema and schema is not None:
                schema_file = folder / "schema.json"
                schema_file.write_text(json.dumps(dict(schema)), encoding="utf-8")
            args = self.command(folder, effort=effort, images=images, schema_file=schema_file)
            options = {
                "backend": "codex_cli",
                "billing": BILLING_NOTE,
                "model": self.config.name,
                "reasoning_effort": effort,
                "seed": seed,
                "seed_supported": False,
                "max_tokens": self.config.max_tokens if max_tokens is None else max_tokens,
                "max_tokens_applied": False,
                "images": len(images),
                "output_schema": schema_file is not None,
                "codex_version": self.version(),
                "argv": args[1:],
            }
            return self._run(args, prompt, folder, options, level)
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def _cache(self) -> list[dict[str, Any]]:
        try:
            data = json.loads((_codex_home(self._env) / "models_cache.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        models = data.get("models") if isinstance(data, dict) else None
        return [m for m in models if isinstance(m, dict) and isinstance(m.get("slug"), str)] if isinstance(models, list) else []

    def list_models(self) -> list[str]:
        """The models the CLI's cached catalogue lists (no network call), else just ``model.name``. Raises a
        ``config`` ``ModelError`` when the CLI cannot be found."""
        self.executable()
        slugs = [m["slug"] for m in self._cache()]
        return slugs or [self.config.name]

    def context_window(self) -> int | None:
        """The model's context window from the CLI's cached catalogue, or None. Never raises."""
        for m in self._cache():
            if m["slug"] == self.config.name:
                value = m.get("context_window")
                return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None
        return None

    # -- one run -----------------------------------------------------------------

    def _emit(self, kind: str, text: str) -> None:
        callback = self.on_delta
        if callback is None or not text or not self.config.stream:
            return
        try:
            callback(kind, text)
        except Exception:  # a watcher must never break a call
            pass

    def _run(self, args: list[str], prompt: str, folder: Path, options: dict[str, Any], level: str) -> ModelResponse:
        timeout = self.config.request_timeout_s
        err_path = folder / "stderr.txt"
        started = time.perf_counter()
        with open(err_path, "wb") as err:
            try:
                proc = subprocess.Popen(args, cwd=folder, env=self._env, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=err, start_new_session=True)
            except OSError as exc:
                raise ModelError("config", f"the Codex CLI could not be started: {type(exc).__name__}: {exc}") from None
            lines: queue.Queue[bytes | None] = queue.Queue()

            def pump() -> None:
                assert proc.stdout is not None
                for raw in iter(proc.stdout.readline, b""):
                    lines.put(raw)
                lines.put(None)

            reader = threading.Thread(target=pump, daemon=True)
            reader.start()
            try:
                assert proc.stdin is not None
                proc.stdin.write(prompt.encode("utf-8"))
                proc.stdin.close()
            except OSError:
                pass  # the CLI ended early; what it said comes below
            events: list[dict[str, Any]] = []
            raw_lines: list[str] = []
            first: float | None = None
            timed_out = False
            deadline = started + timeout
            while True:
                left = deadline - time.perf_counter()
                if left <= 0:
                    timed_out = True
                    break
                try:
                    raw = lines.get(timeout=left)
                except queue.Empty:
                    timed_out = True
                    break
                if raw is None:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                raw_lines.append(scrub_secrets(line))
                try:
                    event = json.loads(line)
                except ValueError:
                    continue  # not an event; kept in raw
                if not isinstance(event, dict):
                    continue
                events.append(event)
                item = event.get("item") if event.get("type") == "item.completed" else None
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    if first is None:
                        first = time.perf_counter() - started
                    if item.get("type") == "reasoning":
                        self._emit("thinking", item["text"])
                    elif item.get("type") == "agent_message":
                        self._emit("text", item["text"])
            if timed_out:
                self._kill(proc)
            try:
                code = proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._kill(proc)
                code = proc.wait()
            reader.join(timeout=5)
        latency = time.perf_counter() - started
        stderr = _clip(err_path.read_text(encoding="utf-8", errors="replace"))
        raw = "\n".join(raw_lines)
        if timed_out:
            raise ModelError("timeout", f"the Codex CLI gave no reply within model.request_timeout_s = {timeout:g} s",
                             body=_clip(raw + ("\n--- stderr ---\n" + stderr if stderr else "")))
        return self._response(events, raw, stderr, code, folder, latency, first, options, level)

    @staticmethod
    def _kill(proc: subprocess.Popen[bytes]) -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            try:
                proc.kill()
            except OSError:
                pass

    def _response(self, events: list[dict[str, Any]], raw: str, stderr: str, code: int, folder: Path,
                  latency: float, first: float | None, options: dict[str, Any], level: str) -> ModelResponse:
        messages: list[str] = []
        reasoning: list[str] = []
        errors: list[str] = []
        kinds: Counter[str] = Counter()
        tool_detail: list[str] = []   # what a tool item the model used was (Dec 8, 2026: one collab_tool_call in 1,387 calls)
        usage: dict[str, Any] = {}
        for event in events:
            kind = event.get("type")
            if kind == "item.completed" and isinstance(event.get("item"), dict):
                item = event["item"]
                kinds[str(item.get("type"))] += 1
                if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                    messages.append(item["text"])
                elif item.get("type") == "reasoning" and isinstance(item.get("text"), str):
                    reasoning.append(item["text"].strip())
                elif item.get("type") == "error" and isinstance(item.get("message"), str):
                    errors.append(item["message"])
                elif item.get("type") not in ("agent_message", "reasoning") and len(tool_detail) < 3:
                    tool_detail.append(scrub_secrets(json.dumps(item, ensure_ascii=False, default=str))[:600])
            elif kind == "turn.completed" and isinstance(event.get("usage"), dict):
                usage = event["usage"]
            elif kind == "turn.failed":
                error = event.get("error")
                errors.append(error.get("message", str(error)) if isinstance(error, dict) else str(error))
            elif kind == "error":
                errors.append(str(event.get("message", event)))
        body = _clip(raw + ("\n--- stderr ---\n" + stderr if stderr else ""))
        failed = code != 0 or any(e.get("type") == "turn.failed" for e in events)
        if failed:
            tail = stderr.strip().splitlines()[-5:]
            said = scrub_secrets(" | ".join(errors) or (tail[-1] if tail else "") or f"exit code {code}")
            kind, status = _classify(said + "\n" + "\n".join(tail))
            raise ModelError(kind, f"the Codex CLI run failed (exit code {code}): {said[:500]}", status=status, body=body)
        text = messages[-1] if messages else ""
        if not text:
            try:
                text = (folder / "last_message.txt").read_text(encoding="utf-8")
            except OSError:
                text = ""
        if not text.strip():
            raise ModelError("malformed", "the Codex CLI run ended with no reply", body=body)
        thinking = "\n\n".join(r for r in reasoning if r)
        reported = usage.get("reasoning_output_tokens")
        reported = reported if isinstance(reported, int) and not isinstance(reported, bool) and reported >= 0 else None

        def num(key: str) -> int | None:
            value = usage.get(key)
            return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None

        timings: dict[str, Any] = {"backend": "codex_cli", "wall_s": round(latency, 3), "exit_code": code,
                                   "items": dict(kinds)}
        if num("cache_write_input_tokens") is not None:
            timings["cache_write_input_tokens"] = num("cache_write_input_tokens")
        tools_used = sum(n for k, n in kinds.items() if k not in ("agent_message", "reasoning"))
        if tools_used:
            timings["tool_items"] = tools_used  # the model used a tool although told not to
            if tool_detail:
                timings["tool_detail"] = tool_detail
        return ModelResponse(
            text=text.strip(),
            thinking=thinking,
            thinking_source="field" if thinking else "none",
            truncated=False,
            finish_reason="stop",
            prompt_tokens=num("input_tokens"),
            completion_tokens=num("output_tokens"),
            cached_tokens=num("cached_input_tokens"),
            server_timings=timings,
            latency_s=latency,
            attempts=1,
            raw=raw,
            request_options=options,
            model=self.config.name,
            first_token_s=first,
            thinking_level=level,
            thinking_tokens=reported if reported is not None else 0,
            thinking_tokens_estimated=False,
            cost_usd=0.0,
        )
