"""The one place that talks to a model server.

``ModelClient(config.model).complete(messages, seed=..., schema=...)`` posts the
messages the prompt builder made to an OpenAI-compatible
``{base_url}/chat/completions`` endpoint and returns a ``ModelResponse``.
Standard library only.

Everything a runtime does differently ends up as explicit data on the
response, never as a silent difference between runs:

* **Thinking text.** Some runtimes return it in a separate field
  (``reasoning_content``, or ``reasoning`` on Ollama); others leave it in the
  content between ``<think>`` and ``</think>``. Qwen-style templates open the
  think block in the prompt, so the content may hold only the closing tag.
  All of these are split out here: ``text`` is what ``parse_reply`` should see
  and ``thinking`` is everything else, with ``thinking_source`` saying where
  it came from. Thinking is never discarded.
* **Truncation.** ``truncated`` is true when ``finish_reason`` is ``length``.
* **Token counts** are ``None`` when the server does not report them.
* **What was asked.** ``request_options`` holds every request field except the
  messages (temperature, seed, how thinking was asked for, the schema).

How thinking is requested depends on the runtime and is chosen by
``model.thinking_style`` (see ``THINKING_STYLES`` in config.py).

Errors are ``ModelError`` with a ``kind``: ``connection``, ``timeout``,
``http``, ``malformed`` or ``config``. Connection-level failures are retried up
to ``model.connection_retries`` times; timeouts and anything that arrived as an
HTTP response are not, since whether a reply is usable is the turn loop's call.
The attempts are on the response and on the error.

The API key is read from the environment variable named in the config. It is
sent only in the ``Authorization`` header, and is removed from the raw
response, error messages and bodies before they leave this module.

Streaming (``model.stream = true``). The request asks for server-sent events
(``stream: true`` plus ``stream_options.include_usage``). Each piece of the
reply is passed to the optional ``on_delta(kind, text)`` callback as it arrives
(``kind`` is ``"thinking"`` for ``reasoning_content`` pieces and ``"text"`` for
``content`` pieces; an exception in the callback is swallowed, a watcher never
breaks a call). The result is the same ``ModelResponse``, assembled the same
way, with these differences: ``raw`` is the event stream as received;
``latency_s`` runs to the end of the stream; ``first_token_s`` is set; and
``prompt_tokens``, ``completion_tokens``, ``cached_tokens`` and
``server_timings`` are ``None`` when the server leaves them out of the stream
(some only send usage when asked, some never do). A stream that ends without a
``finish_reason`` is an error, since a cut-off reply could not be told from a
finished one. ``request_timeout_s`` is then the longest silence between two
events. A failure before the first byte is retried like any other; a failure
after it is not, because the callback has already seen part of a reply.

Proxies named in the environment are ignored and redirects are not followed:
a request goes to ``base_url`` and nowhere else.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from harness.core.config import ModelConfig

__all__ = [
    "ERROR_KINDS",
    "ModelClient",
    "ModelError",
    "ModelResponse",
    "SCHEMA_NAME",
    "split_thinking",
]

ERROR_KINDS = ("connection", "timeout", "http", "malformed", "config")

#: ``name`` in the ``response_format`` json_schema object.
SCHEMA_NAME = "reply"

#: Longest error body kept on a ``ModelError`` (characters).
_BODY_CAP = 4000
_REDACTED = "[redacted]"

#: The same piece of text this many times in a row is not a reply: the model server is broken
#: (seen Nov 29, 2026: a llama.cpp server on ROCm whose every answer was one token repeated to the
#: token cap, 70 s a call, until it was restarted). The call fails at once as ``malformed``.
REPEAT_LIMIT = 100
_REPEATED = re.compile(r"(\S.{0,30}?)\1{%d,}" % (REPEAT_LIMIT - 1), re.S)


def _stuck_server(piece: str, times: int) -> "ModelError":
    return ModelError(
        "malformed",
        f"the server sent the same piece {times} times in a row ({piece[:40]!r}): it is not producing text and "
        "probably has to be restarted",
        body=piece[:200],
    )


#: ``finish_reason`` values that mean the output token cap was hit.
_LENGTH_REASONS = frozenset({"length", "max_tokens"})
#: Message fields that may hold thinking text, in order of preference.
_REASONING_FIELDS = ("reasoning_content", "reasoning", "thinking")


# --------------------------------------------------------------------------
# Result and error types
# --------------------------------------------------------------------------


@dataclass
class _Streamed:
    """What one event stream added up to."""

    content: list[str] = field(default_factory=list)
    thinking: list[str] = field(default_factory=list)
    finish: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    timings: Any = None
    served_by: Any = None
    events: int = 0
    done: bool = False
    first_token_s: float | None = None
    lines: list[str] = field(default_factory=list)
    """Every ``data:`` payload, for ``raw``."""
    stray: list[str] = field(default_factory=list)
    """Lines that were not server-sent events, kept in case the server ignored ``stream``."""


@dataclass(frozen=True)
class ModelResponse:
    """What came back from one ``complete`` call."""

    text: str
    """The reply, with thinking removed and whitespace trimmed. Give this to ``parse_reply``."""
    thinking: str
    """Thinking text, from a separate field and/or inline tags; empty if none."""
    thinking_source: str
    """``none``, ``field``, ``inline`` or ``field+inline``."""
    truncated: bool
    """The output token cap cut the reply off (``finish_reason`` was ``length``)."""
    finish_reason: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    """As reported by the server. ``None`` when not reported; never estimated."""
    cached_tokens: int | None
    """Prompt tokens the server says it served from its cache, if it says."""
    server_timings: dict[str, Any] | None
    """The server's own ``timings`` object (llama.cpp names: ``prompt_per_second`` and so on), if any."""
    latency_s: float
    """Wall-clock seconds for the successful attempt, from sending to the whole body read."""
    attempts: int
    """Connection attempts made, 1 when the first worked."""
    raw: str
    """The response body as received, with the API key removed."""
    request_options: dict[str, Any] = field(default_factory=dict)
    """Every request field except ``messages``, as sent."""
    model: str | None = None
    """The model name the server says answered, if it says."""
    first_token_s: float | None = None
    """Streaming only: seconds from sending to the first piece of the reply (thinking or text)."""


class ModelError(Exception):
    """A call to the model server failed. ``kind`` is one of ``ERROR_KINDS``."""

    def __init__(
        self,
        kind: str,
        message: str,
        *,
        status: int | None = None,
        attempts: int = 1,
        body: str = "",
    ):
        if kind not in ERROR_KINDS:
            raise ValueError(f"unknown model error kind: {kind!r}")
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self.message = message
        self.status = status
        """HTTP status for kind ``http``."""
        self.attempts = attempts
        self.body = body
        """The error response body (key removed, capped), for the log."""

    def as_record(self) -> dict[str, Any]:
        """A plain dict for the turn log."""
        return {
            "kind": self.kind,
            "message": self.message,
            "status": self.status,
            "attempts": self.attempts,
            "body": self.body,
        }


# --------------------------------------------------------------------------
# Splitting thinking from the reply
# --------------------------------------------------------------------------

_TAGS = r"(?:think|thinking)"
_CLOSED = re.compile(rf"<({_TAGS})>(.*?)</\1>", re.DOTALL)
_OPEN = re.compile(rf"<{_TAGS}>")
_CLOSE = re.compile(rf"</{_TAGS}>")


def split_thinking(content: str) -> tuple[str, str]:
    """Split inline thinking out of ``content``; returns ``(reply, thinking)``.

    Handles ``<think>..</think>`` blocks anywhere, a block that is opened and
    never closed (the reply was cut off while thinking: everything after the
    opener is thinking), and a closing tag with no opener (the template put the
    opener in the prompt: everything before it is thinking). ``<thinking>`` is
    treated the same as ``<think>``. Both parts are trimmed.
    """
    pieces: list[str] = []

    def take(match: re.Match[str]) -> str:
        pieces.append(match.group(2))
        return ""

    text = _CLOSED.sub(take, content)
    opened = _OPEN.search(text)
    if opened:
        pieces.append(text[opened.end():])
        text = text[: opened.start()]
    closed = _CLOSE.search(text)
    if closed:
        pieces.insert(0, text[: closed.start()])
        text = text[closed.end():]
    thinking = "\n".join(p.strip() for p in pieces if p.strip())
    return text.strip(), thinking


# --------------------------------------------------------------------------
# Transport details
# --------------------------------------------------------------------------


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would send the request, screenshot included, somewhere else."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _opener() -> urllib.request.OpenerDirector:
    # An empty ProxyHandler ignores http_proxy and friends in the environment.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _is_timeout(exc: BaseException) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    return isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError)


def _error_summary(body: str) -> str:
    """A short readable line from an error body: the JSON ``error.message`` if there is one."""
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict) and isinstance(err.get("message"), str):
            return err["message"]
        if isinstance(err, str):
            return err
        if isinstance(data.get("message"), str):
            return data["message"]
    return " ".join(body.split())[:300]


def _first_reasoning(message: Mapping[str, Any], strip: bool = True) -> str:
    """The thinking text in a message or delta: the first reasoning field that holds any."""
    for name in _REASONING_FIELDS:
        value = message.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip() if strip else value
    return ""


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


# --------------------------------------------------------------------------
# The client
# --------------------------------------------------------------------------


class ModelClient:
    """Chat-completions client for one model config. One request at a time."""

    def __init__(
        self,
        config: ModelConfig,
        *,
        retry_delay_s: float = 1.0,
        on_delta: Callable[[str, str], None] | None = None,
    ):
        """``retry_delay_s`` is the pause between connection retries. ``on_delta(kind, text)``
        is called for each piece of a streamed reply (see the module docstring); it can be
        set or changed later as an attribute."""
        self.config = config
        self.retry_delay_s = retry_delay_s
        self.on_delta = on_delta
        self._url = config.base_url.rstrip("/")
        self._key = ""
        if config.api_key_env:
            key = os.environ.get(config.api_key_env, "").strip()
            if not key:
                raise ModelError(
                    "config",
                    f"model.api_key_env names {config.api_key_env!r}, but that environment variable is not set or is empty",
                )
            self._key = key

    def __repr__(self) -> str:  # never shows the key
        return f"ModelClient(base_url={self.config.base_url!r}, name={self.config.name!r})"

    # -- request building --------------------------------------------------

    def thinking_options(self) -> dict[str, Any]:
        """The request fields that carry ``model.thinking``, for ``model.thinking_style``."""
        level, style = self.config.thinking, self.config.thinking_style
        if style == "reasoning_effort":
            return {"reasoning_effort": "none" if level == "off" else level}
        if style == "chat_template_kwargs":
            if level == "off":
                return {"chat_template_kwargs": {"enable_thinking": False}}
            return {"chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": level}}
        return {}  # "none": the config already requires thinking = "off"

    def build_request(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        seed: int,
        schema: Mapping[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """The JSON body ``complete`` would send. ``max_tokens`` replaces
        ``model.max_tokens`` for this one request (the reflection call has its own cap)."""
        cfg = self.config
        if max_tokens is not None and (isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens < 1):
            raise ModelError("config", f"max_tokens must be a positive integer, got {max_tokens!r}")
        body: dict[str, Any] = {
            "model": cfg.name,
            "messages": list(messages),
            "temperature": cfg.temperature,
            "max_tokens": cfg.max_tokens if max_tokens is None else max_tokens,
            "seed": seed,
            "stream": cfg.stream,
        }
        if cfg.stream:
            body["stream_options"] = {"include_usage": True}
        body.update(self.thinking_options())
        if cfg.json_schema and schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": SCHEMA_NAME, "strict": True, "schema": dict(schema)},
            }
        return body

    # -- public calls ------------------------------------------------------

    def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        seed: int,
        schema: Mapping[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> ModelResponse:
        """Send ``messages`` and return the reply. Raises ``ModelError``.
        ``max_tokens``, if given, replaces ``model.max_tokens`` for this call."""
        if not messages:
            raise ModelError("config", "no messages to send")
        body = self.build_request(messages, seed=seed, schema=schema, max_tokens=max_tokens)
        options = {k: v for k, v in body.items() if k != "messages"}
        if body["stream"]:
            return self._complete_stream(body, options)
        raw, latency, attempts = self._exchange("POST", "/chat/completions", body)
        return self._parse(raw, latency, attempts, options)

    def list_models(self) -> list[str]:
        """Model ids from ``GET {base_url}/models``. Raises ``ModelError``."""
        raw, _latency, attempts = self._exchange("GET", "/models", None)
        data = self._load(raw, attempts)
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ModelError("malformed", "the model list has no 'data' array", attempts=attempts, body=self._clip(raw))
        return [m["id"] for m in items if isinstance(m, dict) and isinstance(m.get("id"), str)]

    def context_window(self) -> int | None:
        """The context size in tokens the server reports for the model, or None.

        Asks ``GET {base_url}/models`` once; llama.cpp and Strata give ``meta.n_ctx`` (some give
        ``context_length`` or ``max_model_len``). The entry named ``model.name`` is used, else
        the first one that says. Never raises: any failure, or a server that does not say, is
        None. For the watch window only."""
        try:
            raw, _latency, attempts = self._exchange("GET", "/models", None)
            data = self._load(raw, attempts)
        except ModelError:
            return None
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return None
        found: list[tuple[bool, int]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
            for source in (meta, item):
                for key in ("n_ctx", "context_length", "max_model_len", "context_window"):
                    value = source.get(key)
                    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                        found.append((item.get("id") == self.config.name, value))
                        break
                else:
                    continue
                break
        named = [v for is_ours, v in found if is_ours]
        return named[0] if named else (found[0][1] if found else None)

    # -- transport ---------------------------------------------------------

    def _scrub(self, text: str) -> str:
        return text.replace(self._key, _REDACTED) if self._key else text

    def _clip(self, text: str) -> str:
        text = self._scrub(text)
        return text if len(text) <= _BODY_CAP else text[:_BODY_CAP] + f"... [{len(text) - _BODY_CAP} more characters]"

    def _exchange(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None,
        read: Callable[[Any, float], Any] | None = None,
    ) -> tuple[Any, float, int]:
        """One logical request with bounded connection retries; returns ``(result, seconds, attempts)``.

        The result is the whole body as text, or what ``read(response, started)`` makes of the
        open response (it must raise ``ModelError``, not ``OSError``, for a failure that is not
        safe to retry)."""
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {"Accept": "text/event-stream" if read is not None else "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        opener = _opener()
        attempts = 0
        while True:
            attempts += 1
            request = urllib.request.Request(self._url + path, data=data, headers=headers, method=method)
            started = time.perf_counter()
            try:
                with opener.open(request, timeout=self.config.request_timeout_s) as resp:
                    if read is not None:
                        result = read(resp, started)
                        return result, time.perf_counter() - started, attempts
                    raw = resp.read().decode("utf-8", errors="replace")
                return self._scrub(raw), time.perf_counter() - started, attempts
            except urllib.error.HTTPError as exc:
                text = ""
                try:
                    text = exc.read(65536).decode("utf-8", errors="replace")
                except (OSError, http.client.HTTPException):
                    pass
                finally:
                    exc.close()
                text = self._clip(text)
                if 300 <= exc.code < 400:
                    summary = "redirect not followed (the harness only talks to the configured base_url)"
                else:
                    summary = _error_summary(text) or exc.reason or "no body"
                raise ModelError(
                    "http", f"HTTP {exc.code} from the model server: {summary}",
                    status=exc.code, attempts=attempts, body=text,
                ) from None
            except ModelError as exc:  # from a stream reader: say which attempt it was
                exc.attempts = attempts
                raise
            except (OSError, http.client.HTTPException) as exc:
                if _is_timeout(exc):
                    raise ModelError(
                        "timeout",
                        f"no reply within model.request_timeout_s = {self.config.request_timeout_s:g} s",
                        attempts=attempts,
                    ) from None
                if attempts > self.config.connection_retries:
                    raise ModelError(
                        "connection",
                        f"could not reach {self._url} after {attempts} attempt{'s' if attempts != 1 else ''}: "
                        f"{self._scrub(self._describe(exc))}",
                        attempts=attempts,
                    ) from None
                time.sleep(self.retry_delay_s)

    @staticmethod
    def _describe(exc: BaseException) -> str:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        if isinstance(reason, ConnectionRefusedError):
            return "connection refused (is the server running?)"
        if isinstance(reason, http.client.RemoteDisconnected):
            return "the server closed the connection without replying"
        text = str(reason) or type(reason).__name__
        return f"{type(reason).__name__}: {text}"

    # -- response parsing --------------------------------------------------

    def _load(self, raw: str, attempts: int) -> Any:
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise ModelError(
                "malformed", f"the response body is not JSON ({exc})", attempts=attempts, body=self._clip(raw)
            ) from None

    def _parse(self, raw: str, latency: float, attempts: int, options: dict[str, Any]) -> ModelResponse:
        def bad(message: str) -> ModelError:
            return ModelError("malformed", message, attempts=attempts, body=self._clip(raw))

        data = self._load(raw, attempts)
        if not isinstance(data, dict):
            raise bad("the response body is not a JSON object")
        if "error" in data and not data.get("choices"):
            raise bad(f"the server answered 200 with an error: {_error_summary(raw)}")
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise bad("the response has no 'choices'")
        choice = choices[0]
        message = choice.get("message") if isinstance(choice, dict) else None
        if not isinstance(message, dict):
            raise bad("the first choice has no 'message' object")

        content = message.get("content")
        if content is None:
            content = ""  # Strata sends null when everything went to reasoning_content
        elif isinstance(content, list):
            if not all(isinstance(p, dict) for p in content):
                raise bad("message.content is a list with parts that are not objects")
            content = "".join(p["text"] for p in content if isinstance(p.get("text"), str))
        elif not isinstance(content, str):
            raise bad(f"message.content has type {type(content).__name__}, expected a string")

        field_thinking = _first_reasoning(message)
        finish = choice.get("finish_reason") if isinstance(choice, dict) else None
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        timings = data.get("timings")
        return self._assemble(
            content=content,
            field_thinking=field_thinking,
            finish=finish,
            usage=usage,
            timings=timings,
            served_by=data.get("model"),
            latency=latency,
            attempts=attempts,
            raw=raw,
            options=options,
        )

    @staticmethod
    def _assemble(
        *,
        content: str,
        field_thinking: str,
        finish: Any,
        usage: Mapping[str, Any],
        timings: Any,
        served_by: Any,
        latency: float,
        attempts: int,
        raw: str,
        options: dict[str, Any],
        first_token_s: float | None = None,
    ) -> ModelResponse:
        """The one place a ``ModelResponse`` is made, for a whole body and for a stream alike."""
        stuck = _REPEATED.match(content.strip())
        if stuck is not None:  # a body that came whole; a stream is caught piece by piece
            raise _stuck_server(stuck.group(1), len(stuck.group(0)) // len(stuck.group(1)))
        text, inline = split_thinking(content)
        thinking = "\n".join(p for p in (field_thinking, inline) if p)
        source = {(False, False): "none", (True, False): "field", (False, True): "inline", (True, True): "field+inline"}[
            (bool(field_thinking), bool(inline))
        ]
        finish = finish if isinstance(finish, str) else None
        details = usage.get("prompt_tokens_details")
        cached = _int_or_none(details.get("cached_tokens")) if isinstance(details, dict) else None
        return ModelResponse(
            text=text,
            thinking=thinking,
            thinking_source=source,
            truncated=finish in _LENGTH_REASONS,
            finish_reason=finish,
            prompt_tokens=_int_or_none(usage.get("prompt_tokens")),
            completion_tokens=_int_or_none(usage.get("completion_tokens")),
            cached_tokens=cached,
            server_timings=dict(timings) if isinstance(timings, dict) else None,
            latency_s=latency,
            attempts=attempts,
            raw=raw,
            request_options=options,
            model=served_by if isinstance(served_by, str) else None,
            first_token_s=first_token_s,
        )

    # -- streaming ---------------------------------------------------------

    def _emit(self, kind: str, text: str) -> None:
        callback = self.on_delta
        if callback is None or not text:
            return
        try:
            callback(kind, text)
        except Exception:  # a watcher must never break a call
            pass

    def _complete_stream(self, body: dict[str, Any], options: dict[str, Any]) -> ModelResponse:
        streamed, latency, attempts = self._exchange("POST", "/chat/completions", body, read=self._read_stream)
        if streamed.events == 0 and streamed.stray:
            # The server answered with one ordinary body and ignored ``stream``: use it, and show it
            # to the watcher in one piece.
            raw = self._scrub("\n".join(streamed.stray))
            response = self._parse(raw, latency, attempts, options)
            self._emit("thinking", response.thinking)
            self._emit("text", response.text)
            return response
        if streamed.events == 0:
            raise ModelError("malformed", "the server sent an empty stream", attempts=attempts)
        if streamed.finish is None:
            raise ModelError(
                "malformed" if streamed.done else "connection",
                "the stream ended without a finish_reason, so the reply cannot be told from a cut-off one"
                if streamed.done
                else "the stream ended before the reply was complete (no finish_reason, no [DONE])",
                attempts=attempts,
                body=self._clip("\n".join(streamed.lines)),
            )
        content = "".join(streamed.content)
        field_thinking = "".join(streamed.thinking).strip()
        if field_thinking and field_thinking == content.strip():
            # Strata sends the text of a turn that never closed its think block as reasoning and as
            # content alike, and drops the duplicate from a whole body; do the same here.
            field_thinking = ""
        return self._assemble(
            content=content,
            field_thinking=field_thinking,
            finish=streamed.finish,
            usage=streamed.usage,
            timings=streamed.timings,
            served_by=streamed.served_by,
            latency=latency,
            attempts=attempts,
            raw="\n".join(f"data: {line}" for line in streamed.lines),
            options=options,
            first_token_s=streamed.first_token_s,
        )

    def _read_stream(self, resp: Any, started: float) -> _Streamed:
        """Read server-sent events from an open response until ``[DONE]`` or the end."""
        st = _Streamed()
        pending: list[str] = []
        last_piece, repeats = "", 0

        def dispatch() -> bool:
            """Handle one event; True once the stream is over."""
            data = "\n".join(pending)
            pending.clear()
            if not data.strip():
                return False
            data = self._scrub(data)
            if data.strip() == "[DONE]":
                st.done = True
                return True
            st.lines.append(data)
            try:
                event = json.loads(data)
            except ValueError as exc:
                raise ModelError(
                    "malformed", f"a stream event is not JSON ({exc})", body=self._clip(data)
                ) from None
            if not isinstance(event, dict):
                raise ModelError("malformed", "a stream event is not a JSON object", body=self._clip(data))
            if "error" in event and not event.get("choices"):
                raise ModelError(
                    "malformed",
                    f"the server sent an error in the middle of the stream: {_error_summary(data)}",
                    body=self._clip(data),
                )
            st.events += 1
            if isinstance(event.get("usage"), dict) and event["usage"]:
                st.usage = event["usage"]
            if isinstance(event.get("timings"), dict):
                st.timings = event["timings"]
            if st.served_by is None and isinstance(event.get("model"), str):
                st.served_by = event["model"]
            choices = event.get("choices")
            choice = choices[0] if isinstance(choices, list) and choices else None
            if not isinstance(choice, dict):
                return False
            delta = choice.get("delta")
            if isinstance(delta, dict):
                thinking = _first_reasoning(delta, strip=False)
                piece = delta.get("content")
                nonlocal last_piece, repeats
                said = (thinking or "") + (piece if isinstance(piece, str) else "")
                if said.strip():
                    repeats = repeats + 1 if said == last_piece else 1
                    last_piece = said
                    if repeats >= REPEAT_LIMIT:
                        raise _stuck_server(said, repeats)
                for kind, text, store in (("thinking", thinking, st.thinking),
                                          ("text", piece if isinstance(piece, str) else "", st.content)):
                    if text:
                        if st.first_token_s is None:
                            st.first_token_s = time.perf_counter() - started
                        store.append(text)
                        self._emit(kind, text)
            finish = choice.get("finish_reason")
            if isinstance(finish, str) and finish:
                st.finish = finish
            return False

        try:
            while True:
                raw_line = resp.readline()
                if not raw_line:
                    break  # the server closed the stream
                line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                if line == "":
                    if dispatch():
                        break
                elif line.startswith(":"):
                    continue  # an SSE comment (keep-alive)
                elif line.startswith("data:"):
                    value = line[5:]
                    pending.append(value[1:] if value.startswith(" ") else value)
                elif line.startswith(("event:", "id:", "retry:")):
                    continue
                else:
                    st.stray.append(line)
            if pending and not st.done:
                dispatch()  # a last event with no blank line after it
        except (OSError, http.client.HTTPException) as exc:
            if _is_timeout(exc):
                raise ModelError(
                    "timeout",
                    f"the stream went silent for model.request_timeout_s = {self.config.request_timeout_s:g} s",
                ) from None
            raise ModelError(
                "connection", f"the connection dropped in the middle of the stream: {self._scrub(self._describe(exc))}"
            ) from None
        return st
