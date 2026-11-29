"""Probe a running model server (WP3.1): does it take images and a JSON schema, and how fast is it?

    .venv/bin/python tools/probe_model.py configs/baseline_strata.toml [--max-tokens N] [--timeout S]

Sends a few requests through the harness's own model client, using the
``[model]`` section of the config, and prints one block per request. The output is
meant to be pasted as is. Nothing here starts a server or loads a model: start the
server yourself first. If the config names ``api_key_env`` the key is read from that
variable and never printed.

Requests:
  1. text only: a plain prompt
  2. image: a generated picture of a red circle on a yellow background, asking for
     its colour and shape
  3. schema: the reply schema (``REPLY_SCHEMA``) sent as ``response_format``,
     whatever ``model.json_schema`` says, then the reply checked with ``parse_reply``
  3b. no schema: the same question asking for JSON in the prompt only, for comparison

Strata answers a schema request by prompting for the schema and validating the
reply (it does not constrain decoding), so a request that "worked" in 3 still says
nothing about how often the reply is valid: compare 3 with 3b over several runs.
"""
from __future__ import annotations

import argparse
import base64
import io
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw  # noqa: E402

from harness.core.config import ConfigError, load_config  # noqa: E402
from harness.core.model_client import ModelClient, ModelError, ModelResponse  # noqa: E402
from harness.core.reply import REPLY_SCHEMA, InvalidReply, parse_reply  # noqa: E402

TEXT_PROMPT = "Reply with one short sentence: what is 2 plus 3?"
IMAGE_PROMPT = "What colour and what shape is the large figure in this picture? Answer in one short sentence."
JSON_PROMPT = (
    "You control a game with buttons UP, DOWN, LEFT, RIGHT, A, B, START, SELECT. "
    "Reply with a JSON object with a one-sentence \"reasoning\" and an \"actions\" list "
    "that presses A once, as {\"button\": \"A\"}."
)
SYSTEM = "You are a careful assistant. Answer briefly."


def test_image() -> bytes:
    """A red circle on a yellow background, 96x96 PNG."""
    image = Image.new("RGB", (96, 96), (250, 220, 40))
    ImageDraw.Draw(image).ellipse((18, 18, 78, 78), fill=(210, 20, 30))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def text_messages(prompt: str) -> list[dict]:
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]


def image_messages(png: bytes) -> list[dict]:
    url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    content = [{"type": "text", "text": IMAGE_PROMPT}, {"type": "image_url", "image_url": {"url": url}}]
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}]


def fmt(value: object, unit: str = "") -> str:
    return "not reported" if value is None else f"{value}{unit}"


def describe_speed(resp: ModelResponse) -> list[str]:
    t = resp.server_timings
    lines = []
    if t:
        lines.append(
            "speed (server timings): prompt processing "
            f"{fmt(t.get('prompt_per_second'), ' tok/s')} over {fmt(t.get('prompt_n'), ' tokens')} "
            f"({fmt(t.get('prompt_ms'), ' ms')}); generation "
            f"{fmt(t.get('predicted_per_second'), ' tok/s')} over {fmt(t.get('predicted_n'), ' tokens')} "
            f"({fmt(t.get('predicted_ms'), ' ms')})"
        )
        if t.get("cache_n"):
            lines.append(f"  the server's cache already held {t['cache_n']} prompt tokens")
    else:
        lines.append("speed: the server reports no timings, so prompt processing and generation cannot be told apart")
        if resp.completion_tokens and resp.latency_s >= 0.05:
            lines.append(
                f"  whole-request rate, prompt and generation together: "
                f"{resp.completion_tokens / resp.latency_s:.1f} completion tokens per second of wall time"
            )
    return lines


def show(label: str, resp: ModelResponse | None, error: ModelError | None, extra: list[str] | None = None) -> bool:
    print(f"--- {label}")
    if error is not None:
        print("result: FAILED")
        print(f"  kind: {error.kind}  status: {fmt(error.status)}  attempts: {error.attempts}")
        print(f"  message: {error.message}")
        if error.body:
            print(f"  body: {' '.join(error.body.split())[:600]}")
        return False
    assert resp is not None
    print("result: ok" + ("  (TRUNCATED by the token cap)" if resp.truncated else ""))
    print(f"latency: {resp.latency_s:.2f} s  attempts: {resp.attempts}  finish_reason: {fmt(resp.finish_reason)}")
    print(
        f"tokens: prompt {fmt(resp.prompt_tokens)}, completion {fmt(resp.completion_tokens)}, "
        f"cached prompt {fmt(resp.cached_tokens)}"
    )
    for line in describe_speed(resp):
        print(line)
    if resp.thinking:
        print(f"thinking: yes, {len(resp.thinking)} characters, from {resp.thinking_source}")
        print(f"  thinking starts: {' '.join(resp.thinking.split())[:160]}")
    else:
        print("thinking: none came back")
    print(f"reply: {' '.join(resp.text.split())[:400] or '(empty)'}")
    for line in extra or []:
        print(line)
    return True


def run(client: ModelClient, messages: list[dict], seed: int, schema: dict | None = None):
    try:
        return client.complete(messages, seed=seed, schema=schema), None
    except ModelError as exc:
        return None, exc


def reply_check(resp: ModelResponse | None) -> list[str]:
    if resp is None:
        return []
    try:
        parsed = parse_reply(resp.text, truncated=resp.truncated)
    except InvalidReply as exc:
        return [f"parse_reply: INVALID ({exc})"]
    return [f"parse_reply: valid, {len(parsed.presses)} press(es)"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config", type=Path)
    ap.add_argument("--max-tokens", type=int, help="override model.max_tokens for the probe")
    ap.add_argument("--timeout", type=float, help="override model.request_timeout_s for the probe")
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args(argv)

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"config error: {exc}")
        return 2
    model = config.model
    if args.max_tokens is not None:
        model = replace(model, max_tokens=args.max_tokens)
    if args.timeout is not None:
        model = replace(model, request_timeout_s=args.timeout)
    try:
        client = ModelClient(model)
    except ModelError as exc:
        print(f"cannot start: {exc.message}")
        return 2

    print("model probe")
    print(f"config: {args.config}")
    print(
        f"server: {model.base_url}  model name sent: {model.name}  temperature: {model.temperature}  "
        f"max_tokens: {model.max_tokens}  timeout: {model.request_timeout_s:g} s"
    )
    print(
        f"thinking: {model.thinking} (style {model.thinking_style})  "
        f"api key: {'from $' + model.api_key_env if model.api_key_env else 'none'}"
    )

    results: dict[str, bool] = {}
    try:
        names = client.list_models()
        print(f"server reports models: {', '.join(names) or '(none)'}")
    except ModelError as exc:
        print(f"server model list: unavailable ({exc.kind}{' ' + str(exc.status) if exc.status else ''}: {exc.message})")
        if exc.kind in ("connection", "timeout"):
            print("The server is not answering; nothing more to probe.")
            return 1
    print()

    resp, err = run(client, text_messages(TEXT_PROMPT), args.seed)
    results["text"] = show("1. text prompt", resp, err)
    print()

    resp, err = run(client, image_messages(test_image()), args.seed)
    text = (resp.text.lower() if resp else "")
    seen = [w for w in ("red", "circle", "round") if w in text]
    extra = [f"image check: the reply mentions {', '.join(seen) or 'none of red / circle / round'} (the picture is a red circle on yellow)"]
    results["image"] = show("2. image prompt", resp, err, extra if resp else None)
    if resp:
        results["image_understood"] = "red" in text and ("circle" in text or "round" in text)
    print()

    schema_client = ModelClient(replace(model, json_schema=True))
    resp, err = run(schema_client, text_messages(JSON_PROMPT), args.seed, schema=REPLY_SCHEMA)
    sent = resp.request_options.get("response_format") if resp else None
    extra = reply_check(resp) + ([f"response_format sent: {sent['type']}"] if sent else [])
    results["schema"] = show("3. schema-constrained request (REPLY_SCHEMA as response_format)", resp, err, extra)
    print()

    resp, err = run(client, text_messages(JSON_PROMPT), args.seed)
    results["json_prompt"] = show("3b. same question, JSON asked for in the prompt only", resp, err, reply_check(resp))
    print()

    print("--- summary")
    print(f"text input:            {'works' if results['text'] else 'FAILED'}")
    if "image_understood" in results:
        print(f"image input:           accepted; {'the model identified the picture' if results['image_understood'] else 'the model did NOT identify it (check the reply above)'}")
    else:
        print(f"image input:           {'accepted' if results['image'] else 'FAILED'}")
    print(f"json_schema request:   {'accepted' if results['schema'] else 'FAILED or rejected'}")
    print(f"JSON from prompt only: {'request worked' if results['json_prompt'] else 'FAILED'}")
    return 0 if all(v for k, v in results.items() if k != "image_understood") else 1


if __name__ == "__main__":
    sys.exit(main())
