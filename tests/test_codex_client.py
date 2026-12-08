"""WP3.11: the codex_cli backend, against a fake ``codex`` executable (no network, no real CLI)."""
from __future__ import annotations

import base64
import json
import os
import stat
import sys
import tempfile
import time
from pathlib import Path

import pytest

from harness.core.codex_client import CHANNEL_NOTE, CodexCliClient, child_env, effort_for, scrub_secrets
from harness.core.config import ConfigError, ModelConfig, load_config
from harness.core.model_client import ModelClient, ModelError

REPO = Path(__file__).resolve().parents[1]

# A 1x1 PNG.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)

FAKE = r'''#!{python}
"""A stand-in for the Codex CLI: records what it was given, answers by mode.json next to it."""
import json, os, sys, time
from pathlib import Path

here = Path(__file__).resolve().parent
if sys.argv[1:] == ["--version"]:
    print("codex-cli 0.0-fake")
    sys.exit(0)
mode = json.loads((here / "mode.json").read_text())
args = sys.argv[1:]
cwd = os.getcwd()
images = [a.split("=", 1)[1] for a in args if a.startswith("--image=")]
def value(flag):
    return args[args.index(flag) + 1] if flag in args else None
record = {{
    "argv": args, "cwd": cwd, "env": dict(os.environ), "stdin": sys.stdin.read(),
    "listing": sorted(os.listdir(cwd)),
    "images": [Path(p).read_bytes().hex() for p in images],
    "instructions": None,
}}
for a in args:
    if a.startswith("model_instructions_file="):
        record["instructions"] = Path(json.loads(a.split("=", 1)[1])).read_text()
(here / "record.json").write_text(json.dumps(record))
kind = mode["kind"]
def emit(obj):
    print(json.dumps(obj), flush=True)
emit({{"type": "thread.started", "thread_id": "t"}})
emit({{"type": "turn.started"}})
if kind == "hang":
    time.sleep(60)
if kind == "limit":
    emit({{"type": "error", "message": "You've hit your usage limit. Try again later."}})
    emit({{"type": "turn.failed", "error": {{"message": "You've hit your usage limit. Try again later."}}}})
    sys.exit(1)
if kind == "broken":
    sys.stderr.write("ERROR: stream disconnected before completion; Authorization: Bearer abcdefghijklmnopqrstuvwxyz\n")
    sys.exit(1)
if kind == "tool":
    emit({{"type": "item.completed", "item": {{"id": "i0", "type": "command_execution", "command": "ls", "exit_code": 0}}}})
if kind in ("ok", "tool"):
    emit({{"type": "item.completed", "item": {{"id": "i1", "type": "reasoning", "text": "**Plan**\nGo up."}}}})
    emit({{"type": "item.completed", "item": {{"id": "i2", "type": "agent_message", "text": mode.get("reply", "{{}}")}}}})
if kind == "file_only":
    Path(value("--output-last-message")).write_text(mode.get("reply", "{{}}"))
emit({{"type": "turn.completed", "usage": {{"input_tokens": 1200, "cached_input_tokens": 300,
       "cache_write_input_tokens": 0, "output_tokens": 40, "reasoning_output_tokens": 25}}}})
'''


@pytest.fixture()
def fake(tmp_path: Path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    script = bindir / "codex"
    script.write_text(FAKE.format(python=sys.executable))
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    home = tmp_path / "home"
    (home / ".codex").mkdir(parents=True)

    def set_mode(kind: str, **more) -> None:
        (bindir / "mode.json").write_text(json.dumps({"kind": kind, **more}))

    def record() -> dict:
        return json.loads((bindir / "record.json").read_text())

    env = {
        "PATH": f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(home),
        "LANG": "C.UTF-8",
        "OPENROUTER_API_KEY": "sk-or-v1-secretsecretsecret",
        "OPENAI_API_KEY": "sk-openai-secretsecret",
        "CODEX_API_KEY": "secret-codex",
        "SOME_TOKEN": "abc",
    }
    set_mode("ok", reply='{"reasoning": "hi", "actions": ["UP"]}')
    return type("Fake", (), {"bindir": bindir, "home": home, "env": env, "set_mode": staticmethod(set_mode),
                             "record": staticmethod(record)})


def _config(**kw) -> ModelConfig:
    base = dict(backend="codex_cli", allow_remote_url=True, name="gpt-6-luna", thinking="medium")
    base.update(kw)
    return ModelConfig(**base)


def _client(fake, **kw) -> CodexCliClient:
    return CodexCliClient(_config(**kw), env=fake.env)


def _messages(image: bool = True) -> list[dict]:
    user = [{"type": "text", "text": "HEAD TEXT"}]
    if image:
        url = "data:image/png;base64," + base64.b64encode(PNG).decode()
        user.append({"type": "image_url", "image_url": {"url": url}})
    user.append({"type": "text", "text": "TAIL TEXT"})
    return [{"role": "system", "content": "SYSTEM RULES"}, {"role": "user", "content": user}]


# -- config ------------------------------------------------------------------


def test_config_defaults_and_checks():
    assert ModelConfig().backend == "http" and ModelConfig().reasoning_effort == ""
    with pytest.raises(ConfigError, match="allow_remote_url"):
        ModelConfig(backend="codex_cli")
    with pytest.raises(ConfigError, match="api_key_env"):
        _config(api_key_env="OPENAI_API_KEY")
    with pytest.raises(ConfigError, match="thinking_max_tokens"):
        _config(thinking_max_tokens=2000)
    with pytest.raises(ConfigError, match="provider"):
        _config(provider=("Featherless",))
    with pytest.raises(ConfigError, match="reasoning_effort"):
        ModelConfig(reasoning_effort="high")
    with pytest.raises(ConfigError, match="reasoning_effort"):
        _config(reasoning_effort="ultra")
    with pytest.raises(ConfigError, match="backend"):
        ModelConfig(backend="grpc")


def test_effort_from_thinking_level():
    cfg = _config(thinking="medium")
    assert effort_for(cfg) == "medium"
    assert effort_for(cfg, "off") == "low" and effort_for(cfg, "low") == "low" and effort_for(cfg, "high") == "high"
    assert effort_for(_config(reasoning_effort="xhigh"), "off") == "xhigh"


def test_model_client_dispatches_to_codex():
    assert isinstance(ModelClient(_config()), CodexCliClient)
    assert type(ModelClient(ModelConfig())) is ModelClient


def test_committed_codex_configs_load():
    for name in ("codex_luna", "codex_terra", "codex_sol", "codex_astra",
                 "bench_codex_luna", "bench_codex_terra", "bench_codex_sol", "bench_codex_astra"):
        cfg = load_config(REPO / "configs" / f"{name}.toml")
        assert cfg.model.backend == "codex_cli" and cfg.model.allow_remote_url


# -- the command line, the folder and the environment ---------------------------


def test_command_line_and_isolation(fake):
    client = _client(fake)
    response = client.complete(_messages(), seed=1234, thinking="off")
    rec = fake.record()
    argv = rec["argv"]
    assert argv[0] == "exec"
    for flag in ("--json", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules"):
        assert flag in argv
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert argv[argv.index("-m") + 1] == "gpt-6-luna"
    assert 'model_reasoning_effort="low"' in argv          # thinking off asks the least effort
    assert "skills.include_instructions=false" in argv and "include_environment_context=false" in argv
    assert argv[argv.index("--disable") + 1] == "shell_tool"
    folder = argv[argv.index("--cd") + 1]
    # a fresh temporary folder, the CLI's working directory, never the repository, removed afterwards
    assert rec["cwd"] == os.path.realpath(folder)
    assert Path(folder).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
    assert not Path(folder).resolve().is_relative_to(REPO)
    assert rec["listing"] == ["image_1.png", "instructions.md", "stderr.txt"]
    assert not Path(folder).exists()
    # system text as the instructions, the rest on stdin with the image's place marked
    assert rec["instructions"] == "SYSTEM RULES\n\n" + CHANNEL_NOTE
    assert rec["stdin"] == "HEAD TEXT\n\n[Image 1 is attached here.]\n\nTAIL TEXT"
    assert rec["images"] == [PNG.hex()]
    assert response.request_options["images"] == 1


def test_environment_is_scrubbed(fake):
    _client(fake).complete(_messages(image=False), seed=1)
    env = fake.record()["env"]
    for key in ("OPENROUTER_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY", "SOME_TOKEN"):
        assert key not in env
    assert env["HOME"] == str(fake.home) and env["LANG"] == "C.UTF-8"
    assert set(child_env({"PATH": "x", "LC_ALL": "C", "XDG_CONFIG_HOME": "y", "GITHUB_TOKEN": "z"})) == {
        "PATH", "LC_ALL", "XDG_CONFIG_HOME"}


def test_transcript_after_invalid_reply(fake):
    messages = [*_messages(image=False), {"role": "assistant", "content": "not json"},
                {"role": "user", "content": "Reply with the JSON object only."}]
    _client(fake).complete(messages, seed=1)
    stdin = fake.record()["stdin"]
    assert stdin.startswith("This conversation so far, oldest first.")
    assert "=== ASSISTANT (your earlier reply) ===\nnot json" in stdin
    assert stdin.endswith("=== USER ===\nReply with the JSON object only.")


# -- the reply -------------------------------------------------------------------


def test_parse_reply_tokens_and_options(fake):
    seen: list[tuple[str, str]] = []
    client = _client(fake, stream=True)
    client.on_delta = lambda kind, text: seen.append((kind, text))
    r = client.complete(_messages(), seed=77, max_tokens=123)
    assert r.text == '{"reasoning": "hi", "actions": ["UP"]}'
    assert r.thinking == "**Plan**\nGo up." and r.thinking_source == "field"
    assert (r.prompt_tokens, r.completion_tokens, r.cached_tokens) == (1200, 40, 300)
    assert r.thinking_tokens == 25 and r.thinking_tokens_estimated is False
    assert r.cost_usd == 0.0 and r.truncated is False and r.finish_reason == "stop"
    assert r.thinking_level == "medium" and r.model == "gpt-6-luna"
    o = r.request_options
    assert o["backend"] == "codex_cli" and "subscription" in o["billing"]
    assert o["seed"] == 77 and o["seed_supported"] is False
    assert o["max_tokens"] == 123 and o["max_tokens_applied"] is False
    assert o["reasoning_effort"] == "medium" and o["codex_version"] == "codex-cli 0.0-fake"
    assert r.server_timings["backend"] == "codex_cli" and "tool_items" not in r.server_timings
    assert seen == [("thinking", "**Plan**\nGo up."), ("text", r.text)]
    assert '"turn.completed"' in r.raw


def test_reply_from_last_message_file(fake):
    fake.set_mode("file_only", reply="{\"a\": 1}")
    assert _client(fake).complete(_messages(), seed=1).text == '{"a": 1}'


def test_tool_use_is_noted(fake):
    fake.set_mode("tool", reply="{}")
    r = _client(fake).complete(_messages(), seed=1)
    assert r.server_timings["tool_items"] == 1
    assert len(r.server_timings["tool_detail"]) == 1 and len(r.server_timings["tool_detail"][0]) <= 600


# -- failures ------------------------------------------------------------------------


def test_usage_limit_is_http_429(fake):
    fake.set_mode("limit")
    with pytest.raises(ModelError) as info:
        _client(fake).complete(_messages(), seed=1)
    assert info.value.kind == "http" and info.value.status == 429
    assert "usage limit" in info.value.message


def test_other_failure_is_connection_with_stderr_scrubbed(fake):
    fake.set_mode("broken")
    with pytest.raises(ModelError) as info:
        _client(fake).complete(_messages(), seed=1)
    err = info.value
    assert err.kind == "connection" and "stream disconnected" in err.message
    assert "abcdefghijklmnopqrstuvwxyz" not in err.body and "[redacted]" in err.body
    assert "stream disconnected" in err.body


def test_no_reply_is_malformed(fake):
    fake.set_mode("empty")
    with pytest.raises(ModelError) as info:
        _client(fake).complete(_messages(), seed=1)
    assert info.value.kind == "malformed"


def test_timeout_ends_the_run(fake):
    fake.set_mode("hang")
    began = time.monotonic()
    with pytest.raises(ModelError) as info:
        _client(fake, request_timeout_s=1.5).complete(_messages(), seed=1)
    assert info.value.kind == "timeout"
    assert time.monotonic() - began < 15


def test_missing_cli_is_config_error(fake):
    client = CodexCliClient(_config(codex_path="no-such-codex-here"), env={"PATH": "/nonexistent", "HOME": "/nonexistent"})
    with pytest.raises(ModelError) as info:
        client.complete(_messages(), seed=1)
    assert info.value.kind == "config"
    with pytest.raises(ModelError):
        client.list_models()


def test_models_from_the_cache_without_network(fake):
    client = _client(fake)
    assert client.list_models() == ["gpt-6-luna"]           # no cache: the configured name
    assert client.context_window() is None
    (fake.home / ".codex" / "models_cache.json").write_text(json.dumps(
        {"models": [{"slug": "gpt-6-luna", "context_window": 272000}, {"slug": "gpt-6.2-sol", "context_window": 500000}]}))
    assert client.list_models() == ["gpt-6-luna", "gpt-6.2-sol"]
    assert client.context_window() == 272000


def test_scrub_secrets():
    text = 'access_token": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.sig" sk-proj-ABCDEFGHIJKL Bearer xyz12345678'
    out = scrub_secrets(text)
    assert "eyJhbGci" not in out and "ABCDEFGHIJKL" not in out and "xyz12345678" not in out
