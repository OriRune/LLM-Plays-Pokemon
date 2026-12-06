"""Model client: request bodies, response shapes, error kinds, the API key.

A fake OpenAI-compatible server runs in a thread on an ephemeral loopback port.
Response shapes follow what Strata 0.2.11's server front end returns (checked
against its ``--engine mock``): ``reasoning_content`` next to ``content``,
``content: null`` when everything went to thinking, ``usage`` with
``prompt_tokens_details.cached_tokens``, and llama.cpp-style ``timings``.
"""
from __future__ import annotations

import json
import socket
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

import pytest

from harness.core.config import THINKING_LEVELS, THINKING_STYLES, ModelConfig
from harness.core.model_client import (
    ERROR_KINDS,
    ModelClient,
    ModelError,
    ModelResponse,
    split_thinking,
)
from harness.core.reply import REPLY_SCHEMA, parse_reply

REPLY_JSON = '{"reasoning": "walk up", "actions": [{"button": "UP", "count": 2}], "note": null}'
MESSAGES = [
    {"role": "system", "content": "You play a game."},
    {
        "role": "user",
        "content": [
            {"type": "text", "text": "What now?"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
        ],
    },
]


def chat(content: Any = REPLY_JSON, *, finish: str | None = "stop", usage: Any = "default",
         timings: Any = None, **message: Any) -> dict:
    """A chat-completions body in the shape Strata sends."""
    body: dict[str, Any] = {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "model": "served-model",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content, **message}}],
    }
    if finish is not None:
        body["choices"][0]["finish_reason"] = finish
    if usage == "default":
        usage = {"prompt_tokens": 700, "completion_tokens": 40, "total_tokens": 740,
                 "prompt_tokens_details": {"cached_tokens": 600}}
    if usage is not None:
        body["usage"] = usage
    if timings is not None:
        body["timings"] = timings
    return body


# --------------------------------------------------------------------------
# Fake server
# --------------------------------------------------------------------------


class Reply:
    def __init__(self, status: int = 200, body: Any = None, *, raw: bytes | None = None, delay: float = 0.0,
                 hang_up: bool = False, headers: dict[str, str] | None = None,
                 stream: list[bytes | float] | None = None, chunked: bool = False, abort: bool = False):
        self.status, self.body, self.raw, self.delay, self.hang_up = status, body, raw, delay, hang_up
        self.headers = headers or {}
        # stream: bytes are written and flushed one by one; a float is a pause in seconds.
        # chunked: HTTP/1.1 chunked encoding; abort: end it with a chunk that promises more than it sends.
        self.stream, self.chunked, self.abort = stream, chunked, abort


class Fake:
    """Plays back a queue of ``Reply`` objects (the last one repeats) and records requests."""

    def __init__(self, replies: list[Reply] | Callable[[dict], Reply]):
        self.replies = replies
        self.requests: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _serve(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                payload = self.rfile.read(length) if length else b""
                record = {
                    "method": self.command,
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": json.loads(payload) if payload else None,
                }
                with fake.lock:
                    fake.requests.append(record)
                    n = len(fake.requests)
                reply = fake.replies(record) if callable(fake.replies) else fake.replies[min(n, len(fake.replies)) - 1]
                if reply.delay:
                    time.sleep(reply.delay)
                if reply.hang_up:
                    self.connection.close()
                    return
                if reply.stream is not None:
                    self._serve_stream(reply)
                    return
                raw = reply.raw if reply.raw is not None else json.dumps(reply.body).encode()
                self.send_response(reply.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for k, v in reply.headers.items():
                    self.send_header(k, v)
                self.end_headers()
                try:
                    self.wfile.write(raw)
                except OSError:
                    pass

            def _serve_stream(self, reply: Reply) -> None:
                self.send_response(reply.status)
                self.send_header("Content-Type", "text/event-stream")
                if reply.chunked:
                    self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                try:
                    for piece in reply.stream:
                        if isinstance(piece, float):
                            time.sleep(piece)
                            continue
                        self.wfile.write(b"%x\r\n%s\r\n" % (len(piece), piece) if reply.chunked else piece)
                        self.wfile.flush()
                    if reply.abort:
                        self.wfile.write(b"ff\r\npartial")
                        self.wfile.flush()
                    elif reply.chunked:
                        self.wfile.write(b"0\r\n\r\n")
                except OSError:
                    pass
                self.close_connection = True

            do_GET = do_POST = _serve

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        self.thread = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.02), daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def serve():
    started: list[Fake] = []

    def start(*replies: Reply) -> Fake:
        fake = Fake(list(replies))
        started.append(fake)
        return fake

    yield start
    for fake in started:
        fake.close()


def client_for(fake: Fake, **overrides: Any) -> ModelClient:
    overrides.setdefault("name", "test-model")
    delay = overrides.pop("retry_delay_s", 0.0)
    return ModelClient(ModelConfig(base_url=fake.url, **overrides), retry_delay_s=delay)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# --------------------------------------------------------------------------
# Request bodies
# --------------------------------------------------------------------------


@pytest.mark.parametrize("config_schema", [False, True])
@pytest.mark.parametrize("pass_schema", [False, True])
def test_schema_sent_only_when_config_on_and_schema_given(serve, config_schema, pass_schema):
    fake = serve(Reply(body=chat()))
    client = client_for(fake, json_schema=config_schema)
    client.complete(MESSAGES, seed=7, schema=REPLY_SCHEMA if pass_schema else None)
    body = fake.requests[0]["body"]
    if config_schema and pass_schema:
        assert body["response_format"] == {
            "type": "json_schema",
            "json_schema": {"name": "reply", "strict": True, "schema": REPLY_SCHEMA},
        }
    else:
        assert "response_format" not in body


def test_basic_request_fields(serve):
    fake = serve(Reply(body=chat()))
    client_for(fake, temperature=0.35, max_tokens=123, name="my-model").complete(MESSAGES, seed=1234)
    req = fake.requests[0]
    assert req["method"] == "POST" and req["path"] == "/v1/chat/completions"
    assert req["headers"]["content-type"] == "application/json"
    assert "authorization" not in req["headers"]
    body = req["body"]
    assert body["model"] == "my-model"
    assert body["messages"] == MESSAGES  # the image part goes through untouched
    assert body["temperature"] == 0.35 and body["max_tokens"] == 123 and body["seed"] == 1234
    assert body["stream"] is False


def test_seed_is_per_call(serve):
    fake = serve(Reply(body=chat()))
    client = client_for(fake)
    client.complete(MESSAGES, seed=1000)
    client.complete(MESSAGES, seed=1001)
    assert [r["body"]["seed"] for r in fake.requests] == [1000, 1001]


@pytest.mark.parametrize("level", THINKING_LEVELS)
def test_thinking_reasoning_effort_style(serve, level):
    fake = serve(Reply(body=chat()))
    client_for(fake, thinking=level, thinking_style="reasoning_effort").complete(MESSAGES, seed=1)
    body = fake.requests[0]["body"]
    assert body["reasoning_effort"] == ("none" if level == "off" else level)
    assert "chat_template_kwargs" not in body


@pytest.mark.parametrize("level", THINKING_LEVELS)
def test_thinking_chat_template_kwargs_style(serve, level):
    fake = serve(Reply(body=chat()))
    client_for(fake, thinking=level, thinking_style="chat_template_kwargs").complete(MESSAGES, seed=1)
    body = fake.requests[0]["body"]
    assert "reasoning_effort" not in body
    expected = {"enable_thinking": False} if level == "off" else {"enable_thinking": True, "reasoning_effort": level}
    assert body["chat_template_kwargs"] == expected


def test_thinking_style_none_sends_nothing(serve):
    fake = serve(Reply(body=chat()))
    client_for(fake, thinking="off", thinking_style="none").complete(MESSAGES, seed=1)
    body = fake.requests[0]["body"]
    assert "reasoning_effort" not in body and "chat_template_kwargs" not in body


def test_every_style_and_level_combination_builds():
    for style in THINKING_STYLES:
        for level in THINKING_LEVELS:
            if style == "none" and level != "off":
                continue
            body = ModelClient(ModelConfig(thinking=level, thinking_style=style)).build_request(MESSAGES, seed=1)
            assert body["messages"] == MESSAGES


def test_request_options_record_what_was_sent(serve):
    fake = serve(Reply(body=chat()))
    resp = client_for(fake, thinking="low", json_schema=True, temperature=0.5).complete(
        MESSAGES, seed=9, schema=REPLY_SCHEMA)
    assert "messages" not in resp.request_options
    assert resp.request_options == {k: v for k, v in fake.requests[0]["body"].items() if k != "messages"}
    assert resp.request_options["reasoning_effort"] == "low" and resp.request_options["seed"] == 9


def test_trailing_slash_on_base_url(serve):
    fake = serve(Reply(body=chat()))
    ModelClient(ModelConfig(base_url=fake.url + "/")).complete(MESSAGES, seed=1)
    assert fake.requests[0]["path"] == "/v1/chat/completions"


def test_empty_messages_refused():
    with pytest.raises(ModelError) as exc:
        ModelClient(ModelConfig()).complete([], seed=1)
    assert exc.value.kind == "config"


# --------------------------------------------------------------------------
# Response shapes
# --------------------------------------------------------------------------


def test_normal_reply(serve):
    fake = serve(Reply(body=chat(timings={"prompt_per_second": 55.5, "predicted_per_second": 20.1})))
    resp = client_for(fake).complete(MESSAGES, seed=1)
    assert isinstance(resp, ModelResponse)
    assert resp.text == REPLY_JSON
    assert parse_reply(resp.text, truncated=resp.truncated).presses  # what parse_reply sees is clean
    assert (resp.thinking, resp.thinking_source) == ("", "none")
    assert resp.truncated is False and resp.finish_reason == "stop"
    assert (resp.prompt_tokens, resp.completion_tokens, resp.cached_tokens) == (700, 40, 600)
    assert resp.server_timings == {"prompt_per_second": 55.5, "predicted_per_second": 20.1}
    assert resp.attempts == 1 and resp.latency_s >= 0
    assert resp.model == "served-model"
    assert json.loads(resp.raw)["choices"][0]["message"]["content"] == REPLY_JSON


def test_truncated_reply(serve):
    fake = serve(Reply(body=chat('{"reasoning": "walk up", "act', finish="length")))
    resp = client_for(fake).complete(MESSAGES, seed=1)
    assert resp.truncated is True and resp.finish_reason == "length"
    assert resp.text == '{"reasoning": "walk up", "act'


def test_other_finish_reasons_are_not_truncation(serve):
    fake = serve(Reply(body=chat(finish="content_filter")), Reply(body=chat(finish=None)))
    client = client_for(fake)
    first = client.complete(MESSAGES, seed=1)
    assert (first.truncated, first.finish_reason) == (False, "content_filter")
    second = client.complete(MESSAGES, seed=1)
    assert (second.truncated, second.finish_reason) == (False, None)


@pytest.mark.parametrize("field_name", ["reasoning_content", "reasoning", "thinking"])
def test_separate_reasoning_field(serve, field_name):
    fake = serve(Reply(body=chat(**{field_name: "The door is up."})))
    resp = client_for(fake).complete(MESSAGES, seed=1)
    assert resp.text == REPLY_JSON
    assert resp.thinking == "The door is up." and resp.thinking_source == "field"


def test_content_null_with_all_output_in_reasoning(serve):
    # Strata when the model never closed its thinking: the whole output is reasoning_content.
    fake = serve(Reply(body=chat(None, reasoning_content="still thinking about it", finish="length")))
    resp = client_for(fake).complete(MESSAGES, seed=1)
    assert resp.text == "" and resp.thinking == "still thinking about it" and resp.truncated is True


def test_inline_think_tags(serve):
    fake = serve(Reply(body=chat(f"<think>\nUp is the door.\n</think>\n\n{REPLY_JSON}")))
    resp = client_for(fake).complete(MESSAGES, seed=1)
    assert resp.text == REPLY_JSON
    assert resp.thinking == "Up is the door." and resp.thinking_source == "inline"
    assert parse_reply(resp.text, truncated=False).presses  # prose around the JSON would be rejected


def test_inline_closing_tag_only(serve):
    fake = serve(Reply(body=chat(f"Up is the door.\n</think>\n\n{REPLY_JSON}")))
    resp = client_for(fake).complete(MESSAGES, seed=1)
    assert resp.text == REPLY_JSON and resp.thinking == "Up is the door." and resp.thinking_source == "inline"


def test_inline_unclosed_think_when_cut_off(serve):
    fake = serve(Reply(body=chat("<think>\nLet me see, the player", finish="length")))
    resp = client_for(fake).complete(MESSAGES, seed=1)
    assert resp.text == "" and resp.thinking == "Let me see, the player" and resp.truncated is True


def test_field_and_inline_thinking_are_both_kept(serve):
    fake = serve(Reply(body=chat(f"<think>second</think>{REPLY_JSON}", reasoning_content="first")))
    resp = client_for(fake).complete(MESSAGES, seed=1)
    assert resp.text == REPLY_JSON
    assert resp.thinking == "first\nsecond" and resp.thinking_source == "field+inline"


def test_content_as_list_of_parts(serve):
    fake = serve(Reply(body=chat([{"type": "text", "text": REPLY_JSON}])))
    assert client_for(fake).complete(MESSAGES, seed=1).text == REPLY_JSON


@pytest.mark.parametrize(
    "content, text, thinking",
    [
        ("plain", "plain", ""),
        ("<think>a</think>b", "b", "a"),
        ("<think>a</think>b<think>c</think>d", "bd", "a\nc"),
        ("<thinking>a</thinking>b", "b", "a"),
        ("a</think>b", "b", "a"),
        ("b<think>a", "b", "a"),
        ("<think></think>b", "b", ""),
        ("  <think>\n a \n</think> \n b \n", "b", "a"),
        ("", "", ""),
        ("x </thinks> y", "x </thinks> y", ""),  # not a think tag
    ],
)
def test_split_thinking(content, text, thinking):
    assert split_thinking(content) == (text, thinking)


def test_missing_usage_is_none_never_invented(serve):
    fake = serve(Reply(body=chat(usage=None)))
    resp = client_for(fake).complete(MESSAGES, seed=1)
    assert (resp.prompt_tokens, resp.completion_tokens, resp.cached_tokens, resp.server_timings) == (
        None, None, None, None)


def test_partial_or_garbage_usage_is_none(serve):
    fake = serve(Reply(body=chat(usage={"prompt_tokens": "700", "completion_tokens": True, "total_tokens": 5})),
                 Reply(body=chat(usage={"prompt_tokens": 12})),
                 Reply(body=chat(usage={"prompt_tokens": 12, "completion_tokens": 3, "prompt_tokens_details": None})))
    client = client_for(fake)
    a = client.complete(MESSAGES, seed=1)
    assert (a.prompt_tokens, a.completion_tokens) == (None, None)
    b = client.complete(MESSAGES, seed=1)
    assert (b.prompt_tokens, b.completion_tokens) == (12, None)
    c = client.complete(MESSAGES, seed=1)
    assert (c.prompt_tokens, c.completion_tokens, c.cached_tokens) == (12, 3, None)


def test_latency_measures_the_wait(serve):
    fake = serve(Reply(body=chat(), delay=0.25))
    assert client_for(fake).complete(MESSAGES, seed=1).latency_s >= 0.24


# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------


def test_http_500_is_an_error_and_is_not_retried(serve):
    fake = serve(Reply(500, {"error": {"message": "engine exploded"}}))
    with pytest.raises(ModelError) as exc:
        client_for(fake, connection_retries=3).complete(MESSAGES, seed=1)
    err = exc.value
    assert err.kind == "http" and err.status == 500 and err.attempts == 1
    assert "500" in str(err) and "engine exploded" in str(err)
    assert "engine exploded" in err.body
    assert len(fake.requests) == 1


def test_http_502_structured_output_failure_keeps_the_body(serve):
    # What Strata answers when json_schema is on and the reply does not match.
    fake = serve(Reply(502, {"error": {"type": "structured_output_failed",
                                       "message": "model did not return valid JSON: Expecting value"}}))
    with pytest.raises(ModelError) as exc:
        client_for(fake, json_schema=True).complete(MESSAGES, seed=1, schema=REPLY_SCHEMA)
    assert exc.value.kind == "http" and exc.value.status == 502
    assert "structured_output_failed" in exc.value.body


@pytest.mark.parametrize("status", [400, 401, 404, 429, 503])
def test_other_http_statuses(serve, status):
    fake = serve(Reply(status, raw=b"not json at all"))
    with pytest.raises(ModelError) as exc:
        client_for(fake).complete(MESSAGES, seed=1)
    assert (exc.value.kind, exc.value.status) == ("http", status)
    assert "not json at all" in str(exc.value)
    assert len(fake.requests) == 1


def test_redirect_is_not_followed(serve):
    elsewhere = serve(Reply(body=chat()))
    fake = serve(Reply(307, {}, headers={"Location": elsewhere.url + "/chat/completions"}))
    with pytest.raises(ModelError) as exc:
        client_for(fake).complete(MESSAGES, seed=1)
    assert exc.value.kind == "http" and exc.value.status == 307
    assert elsewhere.requests == []


def test_timeout_is_not_retried(serve):
    fake = serve(Reply(body=chat(), delay=1.0))
    started = time.perf_counter()
    with pytest.raises(ModelError) as exc:
        client_for(fake, request_timeout_s=0.2, connection_retries=3).complete(MESSAGES, seed=1)
    assert exc.value.kind == "timeout" and exc.value.attempts == 1
    assert "request_timeout_s" in str(exc.value)
    assert time.perf_counter() - started < 0.9
    assert len(fake.requests) == 1


def test_connection_refused_retries_then_raises():
    cfg = ModelConfig(base_url=f"http://127.0.0.1:{free_port()}/v1", connection_retries=2)
    with pytest.raises(ModelError) as exc:
        ModelClient(cfg, retry_delay_s=0.0).complete(MESSAGES, seed=1)
    assert exc.value.kind == "connection" and exc.value.attempts == 3
    assert "refused" in str(exc.value) and "3 attempts" in str(exc.value)


def test_connection_retries_zero_means_one_attempt():
    cfg = ModelConfig(base_url=f"http://127.0.0.1:{free_port()}/v1", connection_retries=0)
    with pytest.raises(ModelError) as exc:
        ModelClient(cfg, retry_delay_s=0.0).complete(MESSAGES, seed=1)
    assert exc.value.attempts == 1


def test_retry_after_dropped_connection_shows_attempts_on_the_response(serve):
    fake = serve(Reply(hang_up=True), Reply(hang_up=True), Reply(body=chat()))
    resp = client_for(fake, connection_retries=2).complete(MESSAGES, seed=1)
    assert resp.attempts == 3 and resp.text == REPLY_JSON
    assert len(fake.requests) == 3


def test_dropped_connection_beyond_the_retry_limit(serve):
    fake = serve(Reply(hang_up=True))
    with pytest.raises(ModelError) as exc:
        client_for(fake, connection_retries=1).complete(MESSAGES, seed=1)
    assert exc.value.kind == "connection" and exc.value.attempts == 2
    assert len(fake.requests) == 2


def test_unknown_host_is_a_connection_error():
    cfg = ModelConfig(base_url="http://nonexistent.localhost:1/v1", connection_retries=0)
    with pytest.raises(ModelError) as exc:
        ModelClient(cfg).complete(MESSAGES, seed=1)
    assert exc.value.kind == "connection"


@pytest.mark.parametrize(
    "reply",
    [
        Reply(raw=b"<html>proxy page</html>"),
        Reply(raw=b""),
        Reply(body=[1, 2]),
        Reply(body={"id": "x"}),
        Reply(body={"choices": []}),
        Reply(body={"choices": ["no"]}),
        Reply(body={"choices": [{"finish_reason": "stop"}]}),
        Reply(body={"choices": [{"message": "text"}]}),
        Reply(body=chat(content=42)),
        Reply(body=chat(content=["part"])),
        Reply(body={"error": {"message": "server says no"}}),
    ],
)
def test_malformed_bodies(serve, reply):
    fake = serve(reply)
    with pytest.raises(ModelError) as exc:
        client_for(fake).complete(MESSAGES, seed=1)
    assert exc.value.kind == "malformed" and exc.value.status is None
    assert exc.value.attempts == 1 and len(fake.requests) == 1


def test_error_200_message_is_shown(serve):
    fake = serve(Reply(body={"error": {"message": "server says no"}}))
    with pytest.raises(ModelError) as exc:
        client_for(fake).complete(MESSAGES, seed=1)
    assert "server says no" in str(exc.value)


def test_error_record_is_plain_data(serve):
    fake = serve(Reply(500, {"error": {"message": "boom"}}))
    with pytest.raises(ModelError) as exc:
        client_for(fake).complete(MESSAGES, seed=1)
    record = exc.value.as_record()
    assert record["kind"] == "http" and record["status"] == 500 and record["attempts"] == 1
    json.dumps(record)


def test_error_kinds_are_validated():
    assert set(ERROR_KINDS) == {"connection", "timeout", "http", "malformed", "config"}
    with pytest.raises(ValueError):
        ModelError("nonsense", "x")


def test_proxy_environment_is_ignored(serve, monkeypatch):
    dead = f"http://127.0.0.1:{free_port()}"
    for name in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, dead)
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    fake = serve(Reply(body=chat()))
    assert client_for(fake).complete(MESSAGES, seed=1).text == REPLY_JSON


# --------------------------------------------------------------------------
# API key
# --------------------------------------------------------------------------

KEY = "sk-test-9f8e7d6c5b4a-SECRET"


def test_key_is_sent_as_bearer_header(serve, monkeypatch):
    monkeypatch.setenv("MODEL_TEST_KEY", KEY)
    fake = serve(Reply(body=chat()))
    client_for(fake, api_key_env="MODEL_TEST_KEY").complete(MESSAGES, seed=1)
    assert fake.requests[0]["headers"]["authorization"] == f"Bearer {KEY}"
    assert KEY not in json.dumps(fake.requests[0]["body"])  # never in the request body


def test_missing_key_variable_is_a_config_error(monkeypatch):
    monkeypatch.delenv("MODEL_TEST_KEY", raising=False)
    with pytest.raises(ModelError) as exc:
        ModelClient(ModelConfig(api_key_env="MODEL_TEST_KEY"))
    assert exc.value.kind == "config" and "MODEL_TEST_KEY" in str(exc.value)
    monkeypatch.setenv("MODEL_TEST_KEY", "   ")
    with pytest.raises(ModelError):
        ModelClient(ModelConfig(api_key_env="MODEL_TEST_KEY"))


def test_key_never_appears_in_any_output(serve, monkeypatch):
    monkeypatch.setenv("MODEL_TEST_KEY", KEY)
    # A server that echoes the Authorization header into its bodies: the worst case.
    echoing = serve(
        Reply(body=chat(f"echo {KEY}", reasoning_content=f"my key is {KEY}")),
        Reply(401, {"error": {"message": f"bad key {KEY}"}}),
        Reply(500, raw=f"oops {KEY}".encode()),
        Reply(raw=f"garbage {KEY}".encode()),
        Reply(body={"error": {"message": f"shown {KEY}"}}),
    )
    client = client_for(echoing, api_key_env="MODEL_TEST_KEY")
    outputs: list[str] = [repr(client), str(client.config)]
    resp = client.complete(MESSAGES, seed=1)
    outputs += [resp.raw, resp.text, resp.thinking, repr(resp.request_options), json.dumps(resp.request_options)]
    for _ in range(4):
        with pytest.raises(ModelError) as exc:
            client.complete(MESSAGES, seed=1)
        outputs += [str(exc.value), exc.value.message, exc.value.body, json.dumps(exc.value.as_record())]
    assert not any(KEY in text for text in outputs)
    assert "[redacted]" in resp.raw and "[redacted]" in resp.thinking


def test_key_not_in_connection_error(monkeypatch):
    monkeypatch.setenv("MODEL_TEST_KEY", KEY)
    cfg = ModelConfig(base_url=f"http://127.0.0.1:{free_port()}/v1", api_key_env="MODEL_TEST_KEY", connection_retries=0)
    with pytest.raises(ModelError) as exc:
        ModelClient(cfg).complete(MESSAGES, seed=1)
    assert KEY not in str(exc.value) and KEY not in repr(exc.value)


def test_key_not_in_written_config(monkeypatch, tmp_path):
    from harness.core.config import load_config, write_config
    monkeypatch.setenv("MODEL_TEST_KEY", KEY)
    src = tmp_path / "c.toml"
    src.write_text('[model]\napi_key_env = "MODEL_TEST_KEY"\n')
    out = tmp_path / "copy.toml"
    write_config(load_config(src), out)
    assert KEY not in out.read_text() and "MODEL_TEST_KEY" in out.read_text()


# --------------------------------------------------------------------------
# list_models
# --------------------------------------------------------------------------


def test_list_models(serve):
    fake = serve(Reply(body={"object": "list", "data": [{"id": "a"}, {"id": "b"}, {"nope": 1}]}))
    assert client_for(fake).list_models() == ["a", "b"]
    assert fake.requests[0]["method"] == "GET" and fake.requests[0]["path"] == "/v1/models"
    assert fake.requests[0]["body"] is None


def test_list_models_errors(serve):
    fake = serve(Reply(body={"object": "list"}), Reply(404, {"error": {"message": "no"}}))
    client = client_for(fake)
    with pytest.raises(ModelError) as exc:
        client.list_models()
    assert exc.value.kind == "malformed"
    with pytest.raises(ModelError) as exc:
        client.list_models()
    assert exc.value.kind == "http"


# --------------------------------------------------------------------------
# Address rule (the rule itself is tested in test_config.py; this is the client's side)
# --------------------------------------------------------------------------


def test_client_cannot_be_built_for_a_public_address():
    from harness.core.config import ConfigError
    with pytest.raises(ConfigError):
        ModelClient(ModelConfig(base_url="https://api.openai.com/v1"))
    # ...and the config object cannot be changed into one afterwards.
    cfg = ModelConfig()
    with pytest.raises(ConfigError):
        replace(cfg, base_url="https://api.openai.com/v1")


# --------------------------------------------------------------------------
# tools/probe_model.py
# --------------------------------------------------------------------------


def test_probe_tool_runs_against_a_fake_server(serve, tmp_path, capsys, monkeypatch):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "probe_model", Path(__file__).resolve().parent.parent / "tools" / "probe_model.py")
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)

    def reply_for(record: dict) -> Reply:
        if record["method"] == "GET":
            return Reply(body={"data": [{"id": "fake-model"}]})
        user = record["body"]["messages"][1]["content"]
        if isinstance(user, list):  # the image request
            return Reply(body=chat("A red circle on yellow.", reasoning_content="Looking."))
        content = REPLY_JSON if "JSON" in user else "5"
        return Reply(body=chat(content, timings={"prompt_per_second": 80.0, "prompt_n": 100, "prompt_ms": 1250.0,
                                                 "predicted_per_second": 20.0, "predicted_n": 40,
                                                 "predicted_ms": 2000.0}))

    fake = Fake(reply_for)
    try:
        cfg = tmp_path / "c.toml"
        cfg.write_text(f'[model]\nbase_url = "{fake.url}"\nname = "m"\n')
        assert probe.main([str(cfg)]) == 0
    finally:
        fake.close()
    out = capsys.readouterr().out
    assert "fake-model" in out and "prompt processing 80.0 tok/s" in out and "generation 20.0 tok/s" in out
    assert "the model identified the picture" in out and "json_schema request:   accepted" in out
    assert "thinking: yes" in out and "parse_reply: valid" in out
    schema_requests = [r for r in fake.requests if r["body"] and "response_format" in r["body"]]
    assert len(schema_requests) == 1  # only request 3 sends the schema, whatever json_schema says


def test_probe_tool_reports_a_dead_server(tmp_path, capsys):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "probe_model", Path(__file__).resolve().parent.parent / "tools" / "probe_model.py")
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    cfg = tmp_path / "c.toml"
    cfg.write_text(f'[model]\nbase_url = "http://127.0.0.1:{free_port()}/v1"\nconnection_retries = 0\n')
    assert probe.main([str(cfg)]) == 1
    assert "not answering" in capsys.readouterr().out


# --------------------------------------------------------------------------
# Streaming (server-sent events)
# --------------------------------------------------------------------------


def ev(data: Any, *, crlf: bool = False) -> bytes:
    """One server-sent event carrying ``data`` (a dict, sent as JSON, or a string, sent as is)."""
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    nl = "\r\n" if crlf else "\n"
    return f"data: {text}{nl}{nl}".encode("utf-8")


def chunk(content: str | None = None, *, thinking: str | None = None, finish: str | None = None,
          field: str = "reasoning_content", **extra: Any) -> dict:
    delta: dict[str, Any] = {}
    if content is not None:
        delta["content"] = content
    if thinking is not None:
        delta[field] = thinking
    return {"id": "c1", "object": "chat.completion.chunk", "model": "served-model",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}], **extra}


USAGE = {"prompt_tokens": 700, "completion_tokens": 40, "total_tokens": 740, "prompt_tokens_details": {"cached_tokens": 600}}
TIMINGS = {"prompt_n": 100, "prompt_ms": 1250.0, "prompt_per_second": 80.0, "predicted_n": 40, "predicted_ms": 2000.0,
           "predicted_per_second": 20.0, "cache_n": 600}
REPLY_PARTS = ['{"reasoning": "walk', ' up", "actions": [', '{"button": "UP", "count": 2}', '], "note": null}']


class Pieces:
    def __init__(self) -> None:
        self.items: list[tuple[str, str]] = []

    def __call__(self, kind: str, text: str) -> None:
        self.items.append((kind, text))

    def joined(self, kind: str) -> str:
        return "".join(t for k, t in self.items if k == kind)


def stream_client(fake: Fake, on_delta=None, **overrides: Any) -> ModelClient:
    overrides.setdefault("stream", True)
    client = client_for(fake, **overrides)
    client.on_delta = on_delta
    return client


def test_a_streamed_reply_is_the_same_response_and_the_callback_sees_every_piece_in_order(serve):
    events = [ev(chunk(part)) for part in REPLY_PARTS] + [ev(chunk(None, finish="stop")), ev({"choices": [], "usage": USAGE, "timings": TIMINGS}), ev("[DONE]")]
    fake = serve(Reply(stream=events))
    pieces = Pieces()
    resp = stream_client(fake, pieces).complete(MESSAGES, seed=5)
    assert [t for k, t in pieces.items] == REPLY_PARTS and {k for k, _ in pieces.items} == {"text"}
    assert pieces.joined("text") == resp.text == "".join(REPLY_PARTS)
    assert parse_reply(resp.text).presses[0].count == 2
    assert (resp.thinking, resp.thinking_source, resp.finish_reason, resp.truncated) == ("", "none", "stop", False)
    assert (resp.prompt_tokens, resp.completion_tokens, resp.cached_tokens) == (700, 40, 600)
    assert resp.server_timings == TIMINGS and resp.model == "served-model" and resp.attempts == 1
    assert resp.request_options["stream"] is True and resp.request_options["stream_options"] == {"include_usage": True}
    assert resp.first_token_s is not None and 0 <= resp.first_token_s <= resp.latency_s
    assert resp.raw.count("data: ") == len(events) - 1  # the stream as received, [DONE] not kept
    req = fake.requests[0]
    assert req["body"]["stream"] is True and req["body"]["stream_options"] == {"include_usage": True}
    assert req["headers"]["accept"] == "text/event-stream"


def test_streaming_gives_the_same_response_as_a_whole_body_for_the_same_reply(serve):
    whole = serve(Reply(body=chat(REPLY_JSON, usage=USAGE, timings=TIMINGS)))
    streamed = serve(Reply(stream=[ev(chunk(REPLY_JSON[:30])), ev(chunk(REPLY_JSON[30:], finish="stop", usage=USAGE, timings=TIMINGS)), ev("[DONE]")]))
    a = client_for(whole).complete(MESSAGES, seed=1)
    b = stream_client(streamed).complete(MESSAGES, seed=1)
    for name in ("text", "thinking", "thinking_source", "truncated", "finish_reason", "prompt_tokens", "completion_tokens",
                 "cached_tokens", "server_timings", "model"):
        assert getattr(a, name) == getattr(b, name), name
    assert a.first_token_s is None and b.first_token_s is not None


@pytest.mark.parametrize("field", ["reasoning_content", "reasoning"])
def test_thinking_pieces_come_first_with_their_own_kind(serve, field):
    events = [ev(chunk(None, thinking="The door ", field=field)), ev(chunk(None, thinking="is north.", field=field)),
              ev(chunk(REPLY_JSON[:20])), ev(chunk(REPLY_JSON[20:], finish="stop")), ev("[DONE]")]
    pieces = Pieces()
    resp = stream_client(serve(Reply(stream=events)), pieces).complete(MESSAGES, seed=1)
    assert [k for k, _ in pieces.items] == ["thinking", "thinking", "text", "text"]
    assert pieces.joined("thinking") == "The door is north." == resp.thinking and resp.thinking_source == "field"
    assert pieces.joined("text") == resp.text == REPLY_JSON


def test_inline_think_tags_in_streamed_content_are_split_out_of_the_text(serve):
    events = [ev(chunk("<think>hmm, ")), ev(chunk("north</think>")), ev(chunk(REPLY_JSON, finish="stop")), ev("[DONE]")]
    resp = stream_client(serve(Reply(stream=events))).complete(MESSAGES, seed=1)
    assert resp.text == REPLY_JSON and resp.thinking == "hmm, north" and resp.thinking_source == "inline"


def test_usage_and_timings_may_ride_on_the_chunk_with_the_finish_reason(serve):
    events = [ev(chunk(REPLY_JSON)), ev(chunk(None, finish="stop", usage=USAGE, timings=TIMINGS)), ev("[DONE]")]
    resp = stream_client(serve(Reply(stream=events))).complete(MESSAGES, seed=1)
    assert (resp.prompt_tokens, resp.completion_tokens, resp.cached_tokens, resp.server_timings) == (700, 40, 600, TIMINGS)


def test_a_stream_with_no_usage_and_no_timings_leaves_them_unreported(serve):
    events = [ev(chunk(REPLY_JSON)), ev(chunk(None, finish="stop")), ev("[DONE]")]
    resp = stream_client(serve(Reply(stream=events))).complete(MESSAGES, seed=1)
    assert (resp.prompt_tokens, resp.completion_tokens, resp.cached_tokens, resp.server_timings) == (None, None, None, None)
    assert resp.text == REPLY_JSON


def test_a_stream_cut_off_by_the_token_cap_is_reported_truncated(serve):
    events = [ev(chunk('{"reasoning": "I walk up and then')), ev(chunk(None, finish="length")), ev("[DONE]")]
    resp = stream_client(serve(Reply(stream=events))).complete(MESSAGES, seed=1)
    assert resp.truncated and resp.finish_reason == "length"


def test_an_error_object_in_the_middle_of_the_stream_is_a_model_error_after_the_pieces_so_far(serve):
    events = [ev(chunk("abc")), ev({"error": {"message": "out of memory", "type": "server_error", "code": 500}})]
    pieces = Pieces()
    with pytest.raises(ModelError) as exc:
        stream_client(serve(Reply(stream=events)), pieces).complete(MESSAGES, seed=1)
    assert exc.value.kind == "malformed" and "out of memory" in exc.value.message and "middle of the stream" in exc.value.message
    assert pieces.items == [("text", "abc")]


def test_an_event_that_is_not_json_is_malformed(serve):
    with pytest.raises(ModelError) as exc:
        stream_client(serve(Reply(stream=[ev(chunk("a")), ev("{oops")]))).complete(MESSAGES, seed=1)
    assert exc.value.kind == "malformed"


def test_a_connection_that_ends_mid_stream_is_a_connection_error(serve):
    pieces = Pieces()
    with pytest.raises(ModelError) as exc:
        stream_client(serve(Reply(stream=[ev(chunk("abc")), ev(chunk("def"))])), pieces).complete(MESSAGES, seed=1)
    assert exc.value.kind == "connection" and "before the reply was complete" in exc.value.message
    assert pieces.joined("text") == "abcdef"


def test_a_chunked_response_that_breaks_off_is_a_connection_error_and_is_not_retried(serve):
    fake = serve(Reply(stream=[ev(chunk("abc"))], chunked=True, abort=True))
    with pytest.raises(ModelError) as exc:
        stream_client(fake, connection_retries=3).complete(MESSAGES, seed=1)
    assert exc.value.kind == "connection" and "dropped" in exc.value.message
    assert len(fake.requests) == 1  # the watcher already saw part of a reply: no silent second try


def test_done_without_a_finish_reason_is_malformed(serve):
    with pytest.raises(ModelError) as exc:
        stream_client(serve(Reply(stream=[ev(chunk(REPLY_JSON)), ev("[DONE]")]))).complete(MESSAGES, seed=1)
    assert exc.value.kind == "malformed" and "finish_reason" in exc.value.message


def test_a_finish_reason_without_done_is_enough(serve):
    resp = stream_client(serve(Reply(stream=[ev(chunk(REPLY_JSON, finish="stop"))]))).complete(MESSAGES, seed=1)
    assert resp.text == REPLY_JSON and resp.finish_reason == "stop"


def test_nothing_after_done_is_read(serve):
    events = [ev(chunk("a", finish="stop")), ev("[DONE]"), ev(chunk("LATE")), ev({"error": "late"})]
    pieces = Pieces()
    resp = stream_client(serve(Reply(stream=events)), pieces).complete(MESSAGES, seed=1)
    assert resp.text == "a" and pieces.items == [("text", "a")]


def test_an_empty_stream_is_malformed(serve):
    with pytest.raises(ModelError) as exc:
        stream_client(serve(Reply(stream=[ev("[DONE]")]))).complete(MESSAGES, seed=1)
    assert exc.value.kind == "malformed"


def test_a_multibyte_character_split_across_network_chunks_comes_through_whole(serve):
    one = ev(chunk("café 日本 \U0001f600!", finish="stop")) + ev("[DONE]")
    cut_a = one.index("é".encode()) + 1  # in the middle of the two bytes of é
    cut_b = one.index("日".encode()) + 1  # and of a three-byte character
    cut_c = one.index("\U0001f600".encode()) + 2  # and of a four-byte one
    parts: list[bytes | float] = []
    previous = 0
    for cut in (cut_a, cut_b, cut_c):
        parts += [one[previous:cut], 0.02]
        previous = cut
    parts.append(one[previous:])
    pieces = Pieces()
    resp = stream_client(serve(Reply(stream=parts)), pieces).complete(MESSAGES, seed=1)
    assert resp.text == "café 日本 \U0001f600!" == pieces.joined("text") and "�" not in resp.text


def test_events_split_anywhere_comments_crlf_and_data_without_a_space_are_all_fine(serve):
    body = (b": keep-alive\n\n" + ev(chunk("one "), crlf=True) + b"event: message\ndata:"
            + json.dumps(chunk("two", finish="stop")).encode() + b"\n\ndata: [DONE]\n\n")
    parts = [body[i:i + 7] for i in range(0, len(body), 7)]
    resp = stream_client(serve(Reply(stream=parts))).complete(MESSAGES, seed=1)
    assert resp.text == "one two"


def test_a_last_event_with_no_blank_line_after_it_still_counts(serve):
    last = b"data: " + json.dumps(chunk(None, finish="stop")).encode()
    resp = stream_client(serve(Reply(stream=[ev(chunk("x")), last]))).complete(MESSAGES, seed=1)
    assert resp.text == "x" and resp.finish_reason == "stop"


def test_a_server_that_goes_silent_mid_stream_times_out(serve):
    fake = serve(Reply(stream=[ev(chunk("abc")), 1.5, ev(chunk("def", finish="stop"))]))
    pieces = Pieces()
    with pytest.raises(ModelError) as exc:
        stream_client(fake, pieces, request_timeout_s=0.3).complete(MESSAGES, seed=1)
    assert exc.value.kind == "timeout" and "silent" in exc.value.message and pieces.joined("text") == "abc"


def test_a_slow_stream_is_fine_as_long_as_pieces_keep_coming(serve):
    events: list[bytes | float] = []
    for i in range(6):
        events += [ev(chunk(f"{i}")), 0.12]
    events += [ev(chunk(None, finish="stop")), ev("[DONE]")]
    resp = stream_client(serve(Reply(stream=events)), request_timeout_s=0.4).complete(MESSAGES, seed=1)
    assert resp.text == "012345" and resp.latency_s > 0.6  # longer than one timeout in all


def test_an_http_error_before_the_stream_starts_is_an_http_error(serve):
    fake = serve(Reply(status=502, body={"error": {"message": "schema mismatch"}}))
    with pytest.raises(ModelError) as exc:
        stream_client(fake).complete(MESSAGES, seed=1)
    assert exc.value.kind == "http" and exc.value.status == 502 and "schema mismatch" in exc.value.message


def test_a_refused_connection_is_still_retried_before_the_first_byte():
    cfg = ModelConfig(base_url=f"http://127.0.0.1:{free_port()}/v1", stream=True, connection_retries=1)
    with pytest.raises(ModelError) as exc:
        ModelClient(cfg, retry_delay_s=0.0).complete(MESSAGES, seed=1)
    assert exc.value.kind == "connection" and exc.value.attempts == 2


def test_a_server_that_ignores_stream_and_sends_one_body_still_works(serve):
    fake = serve(Reply(body=chat(REPLY_JSON, reasoning_content="thought", usage=USAGE)))
    pieces = Pieces()
    resp = stream_client(fake, pieces).complete(MESSAGES, seed=1)
    assert resp.text == REPLY_JSON and resp.thinking == "thought" and resp.prompt_tokens == 700
    assert pieces.items == [("thinking", "thought"), ("text", REPLY_JSON)] and resp.request_options["stream"] is True


def test_a_failing_callback_never_breaks_the_call(serve):
    def boom(kind: str, text: str) -> None:
        raise RuntimeError("the window is gone")

    fake = serve(Reply(stream=[ev(chunk(REPLY_JSON, finish="stop")), ev("[DONE]")]))
    assert stream_client(fake, boom).complete(MESSAGES, seed=1).text == REPLY_JSON


def test_the_callback_can_be_given_to_the_constructor_or_set_later_and_streaming_works_without_one(serve):
    fake = serve(Reply(stream=[ev(chunk(REPLY_JSON, finish="stop")), ev("[DONE]")]))
    pieces = Pieces()
    cfg = ModelConfig(base_url=fake.url, stream=True)
    assert ModelClient(cfg, on_delta=pieces).complete(MESSAGES, seed=1).text == REPLY_JSON and pieces.items
    client = ModelClient(cfg)
    assert client.on_delta is None and client.complete(MESSAGES, seed=1).text == REPLY_JSON  # collects, says nothing
    client.on_delta = later = Pieces()
    client.complete(MESSAGES, seed=1)
    assert later.joined("text") == REPLY_JSON


def test_the_api_key_never_reaches_the_callback_or_the_raw_stream(serve, monkeypatch):
    monkeypatch.setenv("STREAM_KEY", "sk-very-secret")
    events = [ev(chunk("my key is sk-very-secret", finish="stop")), ev("[DONE]")]
    pieces = Pieces()
    resp = stream_client(serve(Reply(stream=events)), pieces, api_key_env="STREAM_KEY").complete(MESSAGES, seed=1)
    assert "sk-very-secret" not in resp.text and "sk-very-secret" not in resp.raw and "sk-very-secret" not in pieces.joined("text")


def test_without_streaming_the_request_has_no_stream_options_and_the_callback_stays_quiet(serve):
    fake = serve(Reply(body=chat()))
    pieces = Pieces()
    client = client_for(fake)
    client.on_delta = pieces
    resp = client.complete(MESSAGES, seed=1)
    assert fake.requests[0]["body"]["stream"] is False and "stream_options" not in fake.requests[0]["body"]
    assert resp.request_options["stream"] is False and resp.first_token_s is None and pieces.items == []


def test_a_reflection_sized_max_tokens_works_while_streaming(serve):
    fake = serve(Reply(stream=[ev(chunk(REPLY_JSON, finish="stop"))]))
    stream_client(fake).complete(MESSAGES, seed=1, max_tokens=77)
    assert fake.requests[0]["body"]["max_tokens"] == 77


def test_probe_tool_compares_a_stream_with_the_whole_reply(serve, tmp_path, capsys):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "probe_model", Path(__file__).resolve().parent.parent / "tools" / "probe_model.py")
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)

    def reply_for(record: dict) -> Reply:
        if record["method"] == "GET":
            return Reply(body={"data": [{"id": "fake-model"}]})
        body = record["body"]
        user = body["messages"][1]["content"]
        if body["stream"]:  # the streamed answer: no usage at all, timings only on the last chunk
            events = [ev(chunk(REPLY_JSON[i:i + 12])) for i in range(0, len(REPLY_JSON), 12)]
            return Reply(stream=events + [ev(chunk(None, finish="stop", timings={"predicted_n": 40})), ev("[DONE]")])
        if isinstance(user, list):
            return Reply(body=chat("A red circle on yellow."))
        return Reply(body=chat(REPLY_JSON if "JSON" in user else "5", timings={"predicted_n": 40, "prompt_n": 100}))

    fake = Fake(reply_for)
    try:
        cfg = tmp_path / "c.toml"
        cfg.write_text(f'[model]\nbase_url = "{fake.url}"\nname = "m"\n')
        assert probe.main([str(cfg)]) == 0
    finally:
        fake.close()
    out = capsys.readouterr().out
    assert "same seed, same text as 3b: IDENTICAL" in out and "time to first piece:" in out
    assert "usage and timing fields in the stream: timings.predicted_n" in out
    assert "fields lost by streaming: cached_tokens, completion_tokens, prompt_tokens, timings.prompt_n" in out
    assert "streaming:             works" in out
    streamed = [r for r in fake.requests if r["body"] and r["body"]["stream"]]
    assert len(streamed) == 1 and streamed[0]["body"]["seed"] == 1


def test_a_stream_whose_reasoning_and_content_are_the_same_text_counts_it_once_like_a_whole_body(serve):
    events = [ev(chunk(None, thinking=REPLY_JSON)), ev(chunk(REPLY_JSON, finish="stop")), ev("[DONE]")]
    resp = stream_client(serve(Reply(stream=events))).complete(MESSAGES, seed=1)
    assert resp.text == REPLY_JSON and resp.thinking == "" and resp.thinking_source == "none"


def test_a_stream_of_one_piece_repeated_fails_at_once_as_a_broken_server(serve):
    from harness.core.model_client import REPEAT_LIMIT
    events = [ev(chunk("<unused49>")) for _ in range(REPEAT_LIMIT + 50)] + [ev(chunk(None, finish="length")), ev("[DONE]")]
    pieces = Pieces()
    with pytest.raises(ModelError) as exc:
        stream_client(serve(Reply(stream=events)), pieces).complete(MESSAGES, seed=1)
    assert exc.value.kind == "malformed" and "same piece 100 times" in exc.value.message and "restart the model server" in exc.value.message
    assert len(pieces.items) == REPEAT_LIMIT - 1  # stopped reading there, not at the token cap


def test_a_whole_body_of_one_piece_repeated_is_a_broken_server_and_ordinary_repeats_are_not(serve):
    with pytest.raises(ModelError) as exc:
        client_for(serve(Reply(body=chat("<unused49>" * 300)))).complete(MESSAGES, seed=1)
    assert exc.value.kind == "malformed"
    fine = '{"reasoning": "no no no no no, ha ha ha", "actions": [{"button": "A"}, {"button": "A"}, {"button": "A"}]}'
    assert client_for(serve(Reply(body=chat(fine)))).complete(MESSAGES, seed=1).text == fine


# --------------------------------------------------------------------------
# Thinking per call, the thinking cap and its counting (WP3.9)
# --------------------------------------------------------------------------


@pytest.mark.parametrize("config_level", ["off", "high"])
@pytest.mark.parametrize("level", THINKING_LEVELS)
def test_a_call_can_ask_for_its_own_thinking_level_in_the_reasoning_effort_style(serve, config_level, level):
    fake = serve(Reply(body=chat()))
    resp = client_for(fake, thinking=config_level, thinking_style="reasoning_effort").complete(MESSAGES, seed=1, thinking=level)
    assert fake.requests[0]["body"]["reasoning_effort"] == ("none" if level == "off" else level)
    assert resp.thinking_level == level and resp.request_options["reasoning_effort"] == fake.requests[0]["body"]["reasoning_effort"]


@pytest.mark.parametrize("config_level", ["off", "high"])
@pytest.mark.parametrize("level", THINKING_LEVELS)
def test_a_call_can_ask_for_its_own_thinking_level_in_the_chat_template_kwargs_style(serve, config_level, level):
    fake = serve(Reply(body=chat()))
    resp = client_for(fake, thinking=config_level, thinking_style="chat_template_kwargs").complete(MESSAGES, seed=1, thinking=level)
    sent = fake.requests[0]["body"]["chat_template_kwargs"]
    assert sent == ({"enable_thinking": False} if level == "off" else {"enable_thinking": True, "reasoning_effort": level})
    assert "reasoning_effort" not in fake.requests[0]["body"] and resp.thinking_level == level


def test_style_none_takes_only_off_per_call_and_refuses_a_level_without_sending(serve):
    fake = serve(Reply(body=chat()))
    client = client_for(fake, thinking="off", thinking_style="none")
    assert client.complete(MESSAGES, seed=1, thinking="off").thinking_level == "off"
    assert not {"reasoning_effort", "chat_template_kwargs"} & set(fake.requests[0]["body"])
    for level in ("low", "high", "max"):
        with pytest.raises(ModelError) as exc:
            client.complete(MESSAGES, seed=1, thinking=level)
        assert exc.value.kind == "config"
    assert len(fake.requests) == 1


def test_the_response_says_the_configured_level_when_the_call_names_none(serve):
    fake = serve(Reply(body=chat()))
    assert client_for(fake, thinking="medium").complete(MESSAGES, seed=1).thinking_level == "medium"


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("style,level", [("reasoning_effort", "off"), ("reasoning_effort", "high"),
                                         ("chat_template_kwargs", "off"), ("chat_template_kwargs", "low"),
                                         ("none", "off")])
def test_without_a_cap_or_a_per_call_level_the_request_is_what_it_always_was(serve, stream, style, level):
    events = [ev(chunk(REPLY_JSON, finish="stop")), ev("[DONE]")]
    fake = serve(Reply(stream=events) if stream else Reply(body=chat()))
    client = client_for(fake, thinking=level, thinking_style=style, stream=stream, max_tokens=321, temperature=0.2)
    client.complete(MESSAGES, seed=99)
    client.complete(MESSAGES, seed=99, thinking=level)  # naming the configured level changes nothing
    expected: dict[str, Any] = {"model": "test-model", "messages": MESSAGES, "temperature": 0.2, "max_tokens": 321,
                                "seed": 99, "stream": stream}
    if stream:
        expected["stream_options"] = {"include_usage": True}
    if style == "reasoning_effort":
        expected["reasoning_effort"] = "none" if level == "off" else level
    elif style == "chat_template_kwargs":
        expected["chat_template_kwargs"] = (
            {"enable_thinking": False} if level == "off" else {"enable_thinking": True, "reasoning_effort": level})
    for req in fake.requests:
        assert json.dumps(req["body"]) == json.dumps(expected)  # same fields, same order, same values


def test_a_cap_gives_a_thinking_call_its_room_on_top_of_the_reply_and_a_call_without_thinking_none(serve):
    events = [ev(chunk(REPLY_JSON, finish="stop")), ev("[DONE]")]
    fake = serve(Reply(stream=events), Reply(stream=events), Reply(body=chat()))
    client = client_for(fake, thinking="high", thinking_style="chat_template_kwargs", max_tokens=500, thinking_max_tokens=1000)
    client.complete(MESSAGES, seed=1)
    client.complete(MESSAGES, seed=1, max_tokens=600)  # a reflection's own reply cap
    client.complete(MESSAGES, seed=1, thinking="off")
    thinking, reflection, plain = (r["body"] for r in fake.requests)
    assert thinking["max_tokens"] == 1500 and thinking["stream"] is True and thinking["stream_options"] == {"include_usage": True}
    assert reflection["max_tokens"] == 1600
    assert plain["max_tokens"] == 500 and plain["stream"] is False and "stream_options" not in plain


THOUGHTS = [f"Wait, the map says row {i:02d}. " for i in range(40)]  # 27 characters a piece


def capped_client(fake: Fake, on_delta=None, **overrides: Any) -> ModelClient:
    overrides.setdefault("thinking", "high")
    overrides.setdefault("thinking_max_tokens", 10)
    client = client_for(fake, **overrides)
    client.on_delta = on_delta
    return client


def test_the_cap_cuts_a_stream_of_thinking_and_keeps_what_came(serve):
    events = [ev(chunk(None, thinking=t)) for t in THOUGHTS] + [ev(chunk(REPLY_JSON, finish="stop")), ev("[DONE]")]
    fake = serve(Reply(stream=events))
    pieces = Pieces()
    resp = capped_client(fake, pieces, thinking_max_tokens=60).complete(MESSAGES, seed=1)
    # 27 characters a piece, counted as characters / 3.5: 54 after 7 pieces, 62 (past 60) after 8
    assert resp.thinking_cut and resp.text == "" and not resp.truncated and resp.finish_reason is None
    assert resp.thinking == "".join(THOUGHTS[:8]).strip() and resp.thinking_source == "field"
    assert (resp.thinking_tokens, resp.thinking_tokens_estimated) == (62, True)
    assert resp.thinking_level == "high" and resp.request_options["stream"] is True
    assert pieces.items == []  # streaming was not asked for: nobody watching sees the pieces
    assert resp.raw.count("data: ") == 8


def test_the_cut_does_not_wait_for_the_rest_of_the_stream(serve):
    events = [ev(chunk(None, thinking=t)) for t in THOUGHTS[:9]] + [3.0] + [ev(chunk(REPLY_JSON, finish="stop")), ev("[DONE]")]
    began = time.perf_counter()
    resp = capped_client(serve(Reply(stream=events)), thinking_max_tokens=60).complete(MESSAGES, seed=1)
    assert resp.thinking_cut and time.perf_counter() - began < 2.0


def test_with_streaming_on_the_watcher_sees_the_thinking_up_to_the_cut(serve):
    events = [ev(chunk(None, thinking=t)) for t in THOUGHTS] + [ev(chunk(REPLY_JSON, finish="stop")), ev("[DONE]")]
    pieces = Pieces()
    resp = capped_client(serve(Reply(stream=events)), pieces, stream=True, thinking_max_tokens=60).complete(MESSAGES, seed=1)
    assert resp.thinking_cut and pieces.joined("thinking") == "".join(THOUGHTS[:8]) and pieces.joined("text") == ""


def test_no_cut_once_reply_text_has_started(serve):
    events = ([ev(chunk(None, thinking=t)) for t in THOUGHTS[:2]] + [ev(chunk(REPLY_JSON[:10]))]
              + [ev(chunk(None, thinking=t)) for t in THOUGHTS[2:]] + [ev(chunk(REPLY_JSON[10:], finish="stop")), ev("[DONE]")])
    resp = capped_client(serve(Reply(stream=events)), thinking_max_tokens=20).complete(MESSAGES, seed=1)
    assert not resp.thinking_cut and resp.text == REPLY_JSON and resp.finish_reason == "stop"
    assert (resp.thinking_tokens, resp.thinking_tokens_estimated) == (16, True)  # counted when the reply began


def test_a_thinking_call_under_the_cap_is_not_cut_and_says_how_much_it_thought(serve):
    events = [ev(chunk(None, thinking=t)) for t in THOUGHTS[:3]] + [ev(chunk(REPLY_JSON, finish="stop")), ev("[DONE]")]
    resp = capped_client(serve(Reply(stream=events)), thinking_max_tokens=1000).complete(MESSAGES, seed=1)
    assert not resp.thinking_cut and resp.text == REPLY_JSON and resp.thinking == "".join(THOUGHTS[:3]).strip()
    assert (resp.thinking_tokens, resp.thinking_tokens_estimated) == (24, True)


def test_short_pieces_are_counted_as_one_token_each(serve):
    events = [ev(chunk(None, thinking=c)) for c in "abcdefghijklmnop"] + [ev(chunk(REPLY_JSON, finish="stop")), ev("[DONE]")]
    resp = capped_client(serve(Reply(stream=events)), thinking_max_tokens=10).complete(MESSAGES, seed=1)
    assert resp.thinking_cut and resp.thinking == "abcdefghijk" and (resp.thinking_tokens, resp.thinking_tokens_estimated) == (11, True)


@pytest.mark.parametrize("carrier", ["usage", "reasoning_tokens", "timings"])
def test_a_count_from_the_server_mid_stream_is_used_and_not_an_estimate(serve, carrier):
    def counted(text: str, n: int) -> dict:
        if carrier == "usage":
            extra: dict[str, Any] = {"usage": {"completion_tokens": n}}
        elif carrier == "reasoning_tokens":
            extra = {"usage": {"completion_tokens_details": {"reasoning_tokens": n}}}
        else:
            extra = {"timings": {"predicted_n": n}}
        return chunk(None, thinking=text, **extra)
    # each piece is 5 tokens by the server's count, 1 by pieces and 2 by characters
    events = [ev(counted(f"t{i}  ", 5 * (i + 1))) for i in range(10)] + [ev(chunk(REPLY_JSON, finish="stop")), ev("[DONE]")]
    resp = capped_client(serve(Reply(stream=events)), thinking_max_tokens=12).complete(MESSAGES, seed=1)
    assert resp.thinking_cut and (resp.thinking_tokens, resp.thinking_tokens_estimated) == (15, False)
    assert resp.thinking.startswith("t0") and "t2" in resp.thinking and "t3" not in resp.thinking


def test_a_server_count_below_the_pieces_received_is_not_trusted(serve):
    events = [ev(chunk(None, thinking=c, usage={"completion_tokens": 1})) for c in "abcdefgh"] + [ev(chunk(REPLY_JSON, finish="stop")), ev("[DONE]")]
    resp = capped_client(serve(Reply(stream=events)), thinking_max_tokens=5).complete(MESSAGES, seed=1)
    assert resp.thinking_cut and (resp.thinking_tokens, resp.thinking_tokens_estimated) == (6, True)


def test_an_open_inline_think_block_counts_as_thinking_and_is_cut(serve):
    events = [ev(chunk("<think>"))] + [ev(chunk(t)) for t in THOUGHTS] + [ev(chunk("</think>" + REPLY_JSON, finish="stop")), ev("[DONE]")]
    resp = capped_client(serve(Reply(stream=events)), thinking_max_tokens=30).complete(MESSAGES, seed=1)
    assert resp.thinking_cut and resp.text == "" and resp.thinking_source == "inline" and resp.thinking.startswith("Wait")


def test_a_call_without_thinking_is_never_cut(serve):
    events = [ev(chunk(None, thinking=t)) for t in THOUGHTS] + [ev(chunk(REPLY_JSON, finish="stop")), ev("[DONE]")]
    fake = serve(Reply(stream=events))
    resp = capped_client(fake, stream=True, thinking_max_tokens=10).complete(MESSAGES, seed=1, thinking="off")
    assert not resp.thinking_cut and resp.text == REPLY_JSON and fake.requests[0]["body"]["max_tokens"] == 300


def test_a_whole_body_estimates_its_thinking_and_takes_the_servers_reasoning_tokens(serve):
    thought = "x" * 70
    resp = client_for(serve(Reply(body=chat(reasoning_content=thought)))).complete(MESSAGES, seed=1)
    assert (resp.thinking_tokens, resp.thinking_tokens_estimated, resp.thinking_cut) == (20, True, False)
    usage = {**USAGE, "completion_tokens_details": {"reasoning_tokens": 33}}
    resp = client_for(serve(Reply(body=chat(reasoning_content=thought, usage=usage)))).complete(MESSAGES, seed=1)
    assert (resp.thinking_tokens, resp.thinking_tokens_estimated) == (33, False)
    resp = client_for(serve(Reply(body=chat()))).complete(MESSAGES, seed=1)
    assert (resp.thinking_tokens, resp.thinking_tokens_estimated) == (0, False)


def test_config_takes_the_cap_and_which_reflections_think():
    from harness.core.config import ConfigError
    assert ModelConfig().thinking_max_tokens == 0 and ModelConfig().thinking_reflections == "all"
    assert ModelConfig(thinking_max_tokens=1000, thinking_reflections="escalation_milestone").thinking_max_tokens == 1000
    for bad in ({"thinking_max_tokens": -1}, {"thinking_max_tokens": 1.5}, {"thinking_reflections": "some"}):
        with pytest.raises(ConfigError):
            ModelConfig(**bad)


def test_the_cost_a_gateway_reports_is_kept_and_a_local_server_has_none(serve):
    usage = {"prompt_tokens": 700, "completion_tokens": 40, "cost": 0.00009}
    assert client_for(serve(Reply(body=chat(usage=usage)))).complete(MESSAGES, seed=1).cost_usd == 0.00009
    assert client_for(serve(Reply(body=chat()))).complete(MESSAGES, seed=1).cost_usd is None
    for bad in ("0.1", True, -1, None):
        body = chat(usage={"prompt_tokens": 7, "completion_tokens": 4, "cost": bad})
        assert client_for(serve(Reply(body=body))).complete(MESSAGES, seed=1).cost_usd is None


# --- thinking that goes round in a loop (model.thinking_loop_cut) ---

LOOP = ['Wait, I should check if I should update the "goals" section. ', "I'll keep them as they are now. ",
        'Wait, I should check if I should update the "side_goals" section. ', "I'll keep those as well for now. ",
        'Wait, I should check if I should update the "remember" section. ', "I'll add the three new things there. "]
START = [f"On turn {n} I walked to the door at ({n},{n + 3}) and nothing new was shown there. " for n in range(30)]


def test_thinking_loops_tells_a_loop_from_a_long_thought():
    from harness.core.model_client import thinking_loops
    assert not thinking_loops("".join(START))                       # long, every sentence its own
    assert not thinking_loops("".join(START) + "".join(LOOP))        # one round is not a loop yet
    assert thinking_loops("".join(START) + "".join(LOOP * 4))
    assert not thinking_loops("".join(LOOP))                         # too short to say


def test_a_loop_cuts_the_thinking_long_before_the_cap(serve):
    thoughts = START + LOOP * 40                                      # about 9,700 characters, 2,800 tokens
    events = [ev(chunk(None, thinking=t)) for t in thoughts] + [ev(chunk(REPLY_JSON, finish="stop")), ev("[DONE]")]
    resp = capped_client(serve(Reply(stream=events)), thinking_max_tokens=6000).complete(MESSAGES, seed=1)
    assert resp.thinking_cut and resp.thinking_cut_by == "loop" and resp.text == ""
    assert len("".join(START)) < len(resp.thinking) < len("".join(START)) + len("".join(LOOP)) * 6
    assert resp.thinking_tokens < 1500


def test_a_long_thought_that_does_not_repeat_is_left_alone_and_the_setting_turns_the_rule_off(serve):
    events = [ev(chunk(None, thinking=t)) for t in START * 1] + [ev(chunk(REPLY_JSON, finish="stop")), ev("[DONE]")]
    resp = capped_client(serve(Reply(stream=events)), thinking_max_tokens=6000).complete(MESSAGES, seed=1)
    assert not resp.thinking_cut and resp.thinking_cut_by is None and resp.text == REPLY_JSON
    looping = [ev(chunk(None, thinking=t)) for t in START + LOOP * 40] + [ev(chunk(REPLY_JSON, finish="stop")), ev("[DONE]")]
    off = capped_client(serve(Reply(stream=looping)), thinking_max_tokens=6000, thinking_loop_cut=False).complete(MESSAGES, seed=1)
    assert not off.thinking_cut and off.text == REPLY_JSON
    capped = capped_client(serve(Reply(stream=looping)), thinking_max_tokens=300, thinking_loop_cut=False).complete(MESSAGES, seed=1)
    assert capped.thinking_cut and capped.thinking_cut_by == "cap"


def test_provider_pin_is_sent_only_when_set(serve):
    """``model.provider`` (Dec 5, 2026): OpenRouter's provider order with no fallback, nothing when empty."""
    fake = serve(Reply(body=chat()), Reply(body=chat()))
    client_for(fake).complete(MESSAGES, seed=1)
    client_for(fake, provider=("featherless",)).complete(MESSAGES, seed=1)
    assert "provider" not in fake.requests[0]["body"]
    assert fake.requests[1]["body"]["provider"] == {"order": ["featherless"], "allow_fallbacks": False}


@pytest.mark.parametrize("bad", ["featherless", [""], [3]])
def test_provider_must_be_a_list_of_names(bad):
    from harness.core.config import ConfigError, ModelConfig
    with pytest.raises(ConfigError, match="model.provider"):
        ModelConfig(provider=bad)
