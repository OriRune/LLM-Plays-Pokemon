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
                 hang_up: bool = False, headers: dict[str, str] | None = None):
        self.status, self.body, self.raw, self.delay, self.hang_up = status, body, raw, delay, hang_up
        self.headers = headers or {}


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
