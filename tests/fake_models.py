"""Stand-ins for the programs the app talks to (WP8.63): Ollama, LM Studio, llama.cpp and OpenRouter, on a free port
of 127.0.0.1. They answer as those programs do and play no better than "press A". Used by tests/test_app_*.py and to
look at the pages by hand; nothing here ever talks to a real one."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

MOVE = json.dumps({"reasoning": "The road goes on to the right, so I try that way first.", "comment": "Off we go!",
                   "actions": [{"button": "RIGHT", "count": 1}]})
_NUMBERS: dict[str, int] = {}


def _read_number(png: bytes) -> int | None:
    """The fake's eyes: it knows what each number's picture looks like."""
    from PIL import Image

    from harness.app.practice import number_picture

    def digest(data: bytes) -> str:
        return hashlib.sha1(Image.open(io.BytesIO(data)).convert("L").resize((90, 60)).tobytes()).hexdigest()

    if not _NUMBERS:
        _NUMBERS.update({digest(number_picture(n)): n for n in range(100, 1000)})
    return _NUMBERS.get(digest(png))


class FakeModels:
    """``kind``: ``ollama``, ``lmstudio``, ``llamacpp`` or ``openrouter``. ``models`` is a list of dicts: ``name``,
    ``room`` (tokens), ``cut`` (``front``, ``middle`` or ``error`` when a prompt does not fit), ``vision``, ``thinks``
    (``no``, ``reasoning_effort``, ``chat_template_kwargs``, ``always``), ``good`` (share of usable answers), ``cost``
    (dollars a call, None: says nothing), ``cloud``, ``chat``."""

    def __init__(self, kind: str, models: list[dict[str, Any]], *, key: str = "", delay: float = 0.0, credit: float = 4.0):
        self.kind, self.key, self.delay, self.credit = kind, key, delay, credit
        self.models = {m["name"]: {"room": 131072, "cut": "front", "vision": True, "thinks": "no", "good": 1.0,
                                   "cost": None, "cloud": False, "chat": True, **m} for m in models}
        self.requests: list[tuple[str, str, Any]] = []
        self.seen_keys: set[str] = set()
        self.moves = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def _answer(self, status: int, value: Any) -> None:
                data = json.dumps(value).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _go(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                fake.requests.append((method, self.path, body))
                given = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
                if given:
                    fake.seen_keys.add(given)
                status, value = fake.answer(method, self.path, body, given)
                if isinstance(body, dict) and body.get("stream") and status == 200 and "choices" in value:
                    return self._stream(value)
                self._answer(status, value)

            def _stream(self, value: dict[str, Any]) -> None:
                message = value["choices"][0]["message"]
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                try:
                    for key in ("reasoning_content", "content"):
                        if message.get(key):
                            self._event({"choices": [{"index": 0, "delta": {key: message[key]}}]})
                    self._event({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": value["usage"]})
                    self.wfile.write(b"data: [DONE]\n\n")
                except OSError:
                    pass

            def _event(self, value: Any) -> None:
                self.wfile.write(b"data: " + json.dumps(value).encode() + b"\n\n")
                self.wfile.flush()

            def do_GET(self) -> None:  # noqa: N802
                self._go("GET")

            def do_POST(self) -> None:  # noqa: N802
                self._go("POST")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.root = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def __enter__(self) -> "FakeModels":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    # ------------------------------------------------------------------------------------------- answers

    def answer(self, method: str, path: str, body: Any, key: str) -> tuple[int, Any]:
        path = path.split("?")[0]
        rows = list(self.models.values())
        if method == "GET":
            if self.kind == "ollama" and path == "/api/tags":
                return 200, {"models": [{
                    "name": m["name"], "size": 300 if m["cloud"] else 7 * 10**9, "details": {"families": ["x"]},
                    **({"remote_host": "https://ollama.com"} if m["cloud"] else {}),
                    "capabilities": (["completion"] + (["vision"] if m["vision"] else [])) if m["chat"] else ["embedding"],
                } for m in rows]}
            if self.kind == "ollama" and path == "/api/ps":
                return 200, {"models": [{"name": m["name"], "context_length": m["room"]} for m in rows]}
            if self.kind == "lmstudio" and path == "/api/v0/models":
                return 200, {"data": [{"id": m["name"], "type": "embeddings" if not m["chat"] else "vlm" if m["vision"] else "llm",
                                       "loaded_context_length": m["room"]} for m in rows]}
            if path == ("/api/v1/models" if self.kind == "openrouter" else "/v1/models"):
                listed: dict[str, Any] = {"data": [self._row(m) for m in rows]}
                if self.kind == "llamacpp":  # recent builds list it the Ollama way too, with capabilities
                    listed["models"] = [{"name": m["name"], "model": m["name"],
                                         "capabilities": ["completion"] + (["multimodal"] if m["vision"] else [])}
                                        for m in rows if m.get("caps", True)]
                return 200, listed
            if self.kind == "openrouter" and path == "/api/v1/credits":
                if key != self.key:
                    return 401, {"error": {"message": "No auth credentials found", "code": 401}}
                return 200, {"data": {"total_credits": self.credit + 1.0, "total_usage": 1.0}}
            return 404, {"error": "not found"}
        if self.kind == "ollama" and path == "/api/create":
            if body["from"] not in self.models:
                return 404, {"error": "model not found"}
            made = {**self.models[body["from"]], "name": body["model"], "room": body["parameters"]["num_ctx"]}
            self.models[body["model"]] = made
            return 200, {"status": "success"}
        if path.endswith("/chat/completions"):
            return self.chat(body, key)
        return 404, {"error": "not found"}

    def _row(self, m: dict[str, Any]) -> dict[str, Any]:
        if self.kind == "openrouter":
            return {"id": m["name"], "name": m.get("title") or m["name"], "context_length": m["room"],
                    "pricing": {"prompt": m.get("prompt", "0.0000001"), "completion": m.get("completion", "0.0000005")},
                    "architecture": {"input_modalities": ["text"] + (["image"] if m["vision"] else []),
                                     "output_modalities": ["text"]}}
        if self.kind == "llamacpp":
            return {"id": m["name"], "owned_by": "llamacpp", "meta": {"n_ctx": m["room"]}}
        return {"id": m["name"], "object": "model", "owned_by": "library"}

    def chat(self, body: dict[str, Any], key: str) -> tuple[int, Any]:
        if self.delay:
            time.sleep(self.delay)
        if self.kind == "openrouter" and key != self.key:
            return 401, {"error": {"message": "No auth credentials found", "code": 401}}
        m = self.models.get(body["model"])
        if m is None:
            return 404, {"error": {"message": f"model {body['model']!r} not found"}}
        text, images = "", []
        for message in body["messages"]:
            content = message["content"]
            for part in content if isinstance(content, list) else [{"type": "text", "text": content}]:
                if part["type"] == "text":
                    text += part["text"] + "\n"
                else:
                    images.append(part["image_url"]["url"])
        if images and not m["vision"]:
            return 500, {"error": {"message": "image input is not supported by this model"}}
        tokens = len(text) // 4 + 170 * len(images)
        room = m["room"] - 200
        if tokens > room:
            if m["cut"] == "error":
                return 400, {"error": {"message": f"the request exceeds the available context size ({m['room']} tokens)"}}
            keep = room * 4
            text = text[-keep:] if m["cut"] == "front" else text[:keep // 2] + text[-keep // 2:]
            tokens = room
        said = self._say(m, text, images)
        effort, kwargs = body.get("reasoning_effort"), body.get("chat_template_kwargs") or {}
        thinks = {"no": False, "always": True, "reasoning_effort": effort != "none",
                  "chat_template_kwargs": kwargs.get("enable_thinking", True)}[m["thinks"]]
        usage: dict[str, Any] = {"prompt_tokens": tokens, "completion_tokens": 40, "total_tokens": tokens + 40}
        if m["cost"] is not None:
            usage["cost"] = m["cost"]
        return 200, {"model": m["name"], "usage": usage, "choices": [{"index": 0, "finish_reason": "stop", "message": {
            "role": "assistant", "content": said, **({"reasoning_content": "Let me see."} if thinks else {})}}]}

    def _say(self, m: dict[str, Any], text: str, images: list[str]) -> str:
        if "Which number is in this picture" in text:
            return str(_read_number(base64.b64decode(images[0].split(",", 1)[1])))
        if "secret word in the first line" in text:
            found = re.search(r"The secret word is (\w+)\.", text)
            return found.group(1) if found else "green"
        if "How many steps up is the door" in text:
            return "3"
        self.moves += 1
        return MOVE if (self.moves * m["good"]) % 1 < m["good"] - 1e-9 or m["good"] >= 1 else "I would go right."
