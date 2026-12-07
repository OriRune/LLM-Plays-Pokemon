"""The UI server (WP8.32): ``python -m harness ui [RUN_OR_RUNS_DIR] [--port N]``.

One process, standard library only (``http.server.ThreadingHTTPServer``; Pillow for the frames):

- **One subscription.** A watcher thread finds the live run (``harness.live.bus.find_live``: a run folder,
  a trial folder, or a folder of runs, the newest live one), attaches one ``BusClient`` and feeds every
  message to a ``ViewState`` (``harness.web.view``). When the run ends it keeps the end on show and goes
  on looking, so a run started later in the same folder is picked up; with no live run the page says why.
- **Any number of tabs.** Each browser tab holds one Server-Sent Events stream (``GET /events``): first the
  whole view (``event: view``) and the newest frame, then patches (``event: patch``, the sections of the
  view that changed, at most 10 a second) and frames (``event: frame``, a PNG as base64, at most
  ``frame_rate`` a second, encoded once for every tab and only while a tab is open). A tab that cannot
  keep up loses frames, never patches; one far behind is closed and its page reconnects.
- **Controls** are ``POST /api/...`` with a JSON body. Everything that changes the trial is written to the
  trial's operator queue with ``harness.core.operator.write_command``, exactly as the window and the CLI
  do; the speed is the bus's own ``speed`` message. Nothing here touches an emulator.
- **This computer only.** It binds 127.0.0.1, and every request needs the token printed with the URL: in the
  query (``?token=``), the ``X-Token`` header, or the cookie the page gets with its first load. A ``POST``
  needs the header (so no other page can send one with the cookie). The ``Host`` header must name this
  address, against DNS rebinding.

Endpoints: ``GET /display`` (``?layout=stream`` for no controls), ``/static/<file>``, ``/events``,
``/api/view`` (the whole view as JSON), ``/api/frame.png``, ``/icon/<key>``, ``/api/story``; ``POST
/api/pause``, ``resume``, ``step``, ``speed`` (``{"speed": x}``, 0 as fast as possible), ``hint``
(``{"text", "turns"}``), ``goals``, ``side_goals``, ``pinned`` (``{"goals": [...]}``), ``control``
(``{"mode": "pause" | "play" | "release"}``), ``press`` (``{"button": "UP"}``, only while playing).
"""
from __future__ import annotations

import base64
import collections
import hmac
import io
import json
import math
import mimetypes
import secrets
import sys
import threading
import time
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlsplit

from harness.core.operator import write_command
from harness.core.story import read_story_chain
from harness.live.bus import BusClient, NoLiveRun, find_live, read_live_info
from harness.web.view import GONE_TEXT, SECTIONS, ViewState, clean

STATIC = Path(__file__).resolve().parent / "static"
COOKIE = "llmplays_token"
FRAME_RATE = 30
PATCH_RATE = 10
POLL_S = 1.0
MAX_BODY = 64 << 10
MAX_GOALS = 5
MAX_HINT_TURNS = 500
MAX_SPEED = 64.0
BUTTONS = ("UP", "DOWN", "LEFT", "RIGHT", "A", "B", "START", "SELECT")
CLIENT_MAX_PATCHES = 400
ACTIVE_S = 600  # a run folder whose log changed this recently, with no bus, is named as "going on without --serve"
_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
          ".ttf": "font/ttf", ".txt": "text/plain; charset=utf-8", ".png": "image/png", ".svg": "image/svg+xml"}


def encode_png(width: int, height: int, rgb: bytes) -> bytes:
    """A frame's raw RGB as PNG (fast compression: it is sent at once and never kept)."""
    from PIL import Image

    out = io.BytesIO()
    Image.frombytes("RGB", (width, height), rgb).save(out, format="PNG", compress_level=1)
    return out.getvalue()


def _dumps(value: Any) -> str:
    return json.dumps(clean(value), ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def unserved_runs(path: Path, now: float | None = None) -> list[Path]:
    """Run folders under ``path`` (or ``path`` itself) whose trial log changed in the last ``ACTIVE_S``
    seconds and that have no live bus: runs started without ``--serve`` (with ``--watch`` only, say)."""
    now = time.time() if now is None else now
    out: list[Path] = []
    candidates = [path] + ([p for p in path.iterdir() if p.is_dir()] if path.is_dir() else [])
    for run in candidates:
        if read_live_info(run) is not None:
            continue
        try:
            logs = list(run.glob("trial_*/turns.jsonl"))
        except OSError:
            continue
        if any(now - log.stat().st_mtime < ACTIVE_S for log in logs if log.exists()):
            out.append(run)
    return out


class _Client:
    """One browser tab's stream: patches in order, and at most one frame waiting (a newer one replaces it)."""

    def __init__(self) -> None:
        self.items: collections.deque[str] = collections.deque()
        self.frame: str | None = None
        self.cond = threading.Condition()
        self.closed = False

    def put(self, text: str) -> None:
        with self.cond:
            self.items.append(text)
            if len(self.items) > CLIENT_MAX_PATCHES:
                self.closed = True  # far behind: its page reconnects and starts from the whole view
            self.cond.notify()

    def put_frame(self, text: str) -> None:
        with self.cond:
            self.frame = text
            self.cond.notify()

    def get(self, timeout: float) -> str | None:
        with self.cond:
            if not self.items and self.frame is None and not self.closed:
                self.cond.wait(timeout)
            if self.items:
                return self.items.popleft()
            if self.frame is not None:
                frame, self.frame = self.frame, None
                return frame
            return None

    def close(self) -> None:
        with self.cond:
            self.closed = True
            self.cond.notify()


def _sse(event: str, data: str) -> str:
    return f"event: {event}\ndata: {data}\n\n"


class UiServer:
    """The server; ``start()`` runs it in background threads, ``stop()`` ends them.

    ``path`` is what to watch (a run, a trial or a folder of runs). ``port`` 0 picks a free port."""

    def __init__(self, path: Path | str, *, port: int = 0, token: str | None = None, frame_rate: float = FRAME_RATE,
                 poll_s: float = POLL_S, say: Callable[[str], None] | None = None,
                 client_factory: Callable[[Path], Any] = BusClient):
        self.path = Path(path)
        self.token = token or secrets.token_urlsafe(18)
        self.frame_rate = max(1.0, min(float(frame_rate), FRAME_RATE))
        self.poll_s = poll_s
        self.say = say or (lambda text: print(text, file=sys.stderr, flush=True))
        self.client_factory = client_factory
        self.lock = threading.Lock()
        self.view = ViewState()
        self.bus: Any = None
        self.clients: set[_Client] = set()
        self.clients_lock = threading.Lock()
        self.frame_png: bytes | None = None
        self.frame_b64: str | None = None
        self._frame_seq_sent = -1
        self._sent: dict[str, str] = {}
        self._full: str = "{}"
        self._ended_runs: set[tuple[str, str]] = set()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._was_paused = False  # whether the run was paused when a person took the controls
        handler = type("Handler", (_Handler,), {"ui": self})
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]

    # ------------------------------------------------------------------ lifecycle

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/display?token={self.token}"

    def start(self) -> "UiServer":
        for target, name in ((self.httpd.serve_forever, "ui-http"), (self._watch, "ui-bus"), (self._publish, "ui-publish")):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)
        return self

    def stop(self) -> None:
        self._stop.set()
        bus = self.bus
        if bus is not None:
            try:
                bus.close()
            except OSError:
                pass
        with self.clients_lock:
            for c in self.clients:
                c.close()
        self.httpd.shutdown()
        self.httpd.server_close()
        for thread in self._threads:
            thread.join(3.0)

    # ---------------------------------------------------------------- the bus side

    def _watch(self) -> None:
        while not self._stop.is_set():
            try:
                info = find_live(self.path)
            except NoLiveRun as exc:
                self._waiting(str(exc))
                self._stop.wait(self.poll_s)
                continue
            except OSError as exc:
                self._waiting(f"{self.path}: {exc}")
                self._stop.wait(self.poll_s)
                continue
            key = (str(info.run_dir), str(info.started))
            if key in self._ended_runs:  # its end came through already; live.json is about to say so
                self._stop.wait(self.poll_s)
                continue
            try:
                client = self.client_factory(info.socket)
            except OSError as exc:
                self._waiting(f"could not connect to the live run in {info.run_dir} ({exc})")
                self._stop.wait(self.poll_s)
                continue
            with self.lock:
                self.view.attached(info.run_dir, info.started, info.cwd)
                self.frame_png = self.frame_b64 = None
                self._frame_seq_sent = -1
            self.say(f"ui: watching {info.run_dir}")
            self.bus = client
            ended = self._follow(client)
            self.bus = None
            try:
                client.close()
            except OSError:
                pass
            if ended:
                self._ended_runs.add(key)
            with self.lock:
                self.view.detached("The run has ended." if ended else GONE_TEXT)

    def _waiting(self, why: str) -> None:
        others = unserved_runs(self.path) if self.path.is_dir() else []
        if others:
            names = ", ".join(p.name for p in others[:3])
            why += (f". A run is going on in {names} without a live bus (it was started without --serve): "
                    "the web viewer cannot attach to it. Save and stop it (Ctrl+Q in its window), then continue it "
                    "with --serve added to the command it prints.")
        with self.lock:
            self.view.waiting(why)

    def _follow(self, client: Any) -> bool:
        """Read the bus until it ends; True when the run's ``end`` arrived."""
        ended = False
        while not self._stop.is_set():
            try:
                message = client.recv(timeout=0.5)
            except TimeoutError:
                continue
            except (OSError, ValueError):
                break
            if message is None:
                break
            header, blob = message
            if header.get("kind") == "end":
                ended = True
            with self.lock:
                self.view.handle(header, blob)
        return ended

    # -------------------------------------------------------------- the page side

    def _publish(self) -> None:
        frame_every = 1.0 / self.frame_rate
        patch_every = 1.0 / PATCH_RATE
        next_patch = 0.0
        while not self._stop.is_set():
            t = time.monotonic()
            try:
                self._publish_frame()
                if t >= next_patch:
                    next_patch = t + patch_every
                    self._publish_patch()
            except Exception as exc:  # noqa: BLE001 - one bad frame or view must not end the server
                self.say(f"ui: {type(exc).__name__}: {exc}")
            self._stop.wait(max(0.0, frame_every - (time.monotonic() - t)))

    def _publish_frame(self) -> None:
        with self.lock:
            frame, seq = self.view.frame, self.view.frame_seq
        if frame is None or seq == self._frame_seq_sent:
            return
        with self.clients_lock:
            listening = bool(self.clients)
        if not listening:
            return  # nobody is watching: encode only when asked (``/api/frame.png``) or a tab opens
        png = encode_png(*frame)
        self._frame_seq_sent = seq
        self.frame_png = png
        self.frame_b64 = base64.b64encode(png).decode("ascii")
        text = _sse("frame", self.frame_b64)
        with self.clients_lock:
            for c in self.clients:
                c.put_frame(text)

    def _publish_patch(self) -> None:
        with self.lock:
            self.view.tick()
            view = self.view.view()
        patch: dict[str, Any] = {}
        for name in SECTIONS:
            text = _dumps(view.get(name))
            if self._sent.get(name) != text:
                self._sent[name] = text
                patch[name] = view.get(name)
        self._full = _dumps(view)
        if not patch:
            return
        text = _sse("patch", _dumps(patch))
        with self.clients_lock:
            for c in list(self.clients):
                c.put(text)

    def full_view(self) -> str:
        with self.lock:
            self.view.tick()
            return _dumps(self.view.view())

    def frame_now(self) -> bytes | None:
        with self.lock:
            frame, seq = self.view.frame, self.view.frame_seq
        if frame is None:
            return None
        if self.frame_png is None or seq != self._frame_seq_sent:
            return encode_png(*frame)
        return self.frame_png

    def add_client(self) -> _Client:
        c = _Client()
        c.put(_sse("view", self.full_view()))
        frame = self.frame_now()
        if frame is not None:
            c.put_frame(_sse("frame", base64.b64encode(frame).decode("ascii")))
        with self.clients_lock:
            self.clients.add(c)
        return c

    def drop_client(self, c: _Client) -> None:
        with self.clients_lock:
            self.clients.discard(c)

    # ------------------------------------------------------------------ controls

    def operator(self, kind: str, text: str = "") -> None:
        """Queue one operator command for the trial on show. Raises ``LookupError`` when there is none."""
        with self.lock:
            folder = self.view.operator_dir
        if not folder:
            raise LookupError("no trial is running")
        write_command(folder, kind, text)

    def control(self, action: str, body: dict[str, Any]) -> dict[str, Any]:
        """One ``POST /api/<action>``: what it did, or raises ``ValueError`` (bad request) / ``LookupError``."""
        v = self.view
        if action == "pause":
            self.operator("pause")
            with self.lock:
                v.live.paused = True
            return {"ok": True, "said": "Pausing after this turn."}
        if action == "resume":
            with self.lock:
                playing = v.control
            if playing:
                self.operator("release")
                with self.lock:
                    v.control = False
            self.operator("resume")
            with self.lock:
                v.live.paused = v.live.stepping = False
            return {"ok": True, "said": "Resumed: the model plays on."}
        if action == "step":
            self.operator("step")
            with self.lock:
                v.live.stepping = True
            return {"ok": True, "said": "One turn, then it holds again."}
        if action == "speed":
            speed = body.get("speed")
            if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not math.isfinite(speed) or not 0 <= speed <= MAX_SPEED:
                raise ValueError(f"speed must be a number from 0 (as fast as possible) to {MAX_SPEED:g}")
            bus = self.bus
            if bus is None:
                raise LookupError("no run is attached")
            bus.send_speed(float(speed))
            return {"ok": True, "said": "Speed sent."}
        if action == "hint":
            text = " ".join(str(body.get("text") or "").split())
            if not text:
                raise ValueError("a hint needs some text")
            turns = body.get("turns")
            line = ""
            if turns not in (None, ""):
                if isinstance(turns, bool) or not isinstance(turns, int) or not 1 <= turns <= MAX_HINT_TURNS:
                    raise ValueError(f"turns must be a whole number from 1 to {MAX_HINT_TURNS}")
                line = f"\nturns: {turns}"
            self.operator("hint", text + line)
            return {"ok": True, "said": "Hint sent: it goes into the next prompt. Hints count as help."}
        if action in ("goals", "side_goals", "pinned"):
            goals = body.get("goals")
            if not isinstance(goals, list) or not all(isinstance(g, str) for g in goals):
                raise ValueError("goals must be a list of texts")
            lines = [" ".join(g.split()) for g in goals]
            lines = [g for g in lines if g][:MAX_GOALS]
            self.operator(action, "\n".join(lines))
            return {"ok": True, "said": "Goals sent: they apply before the next turn. Changing goals counts as help."}
        if action == "control":
            mode = body.get("mode")
            if mode == "pause":
                return self.control("pause", {})
            if mode == "play":
                with self.lock:
                    was = bool(v.live.paused or v.live.blocked or v.live.stepping)
                    playing = v.control
                if not playing:
                    if not was:
                        self.operator("pause")
                    self._was_paused = was
                    with self.lock:
                        v.control = True
                        v.live.paused = True
                return {"ok": True, "said": "You have the controls: arrows, Z (A), X (B), Enter (START), Backspace (SELECT). Your presses count as help."}
            if mode == "release":
                with self.lock:
                    playing = v.control
                    v.control = False
                if playing:
                    self.operator("release")
                    if not self._was_paused:
                        self.operator("resume")
                        with self.lock:
                            v.live.paused = v.live.stepping = False
                return {"ok": True, "said": "The controls are the model's again." if not self._was_paused else "Controls given back; still paused."}
            raise ValueError("mode must be pause, play or release")
        if action == "press":
            button = str(body.get("button") or "").upper()
            if button not in BUTTONS:
                raise ValueError(f"button must be one of {', '.join(BUTTONS)}")
            with self.lock:
                playing = v.control
            if not playing:
                raise ValueError("take the controls first (Take control, Play by hand)")
            self.operator("press", button)
            return {"ok": True}
        raise KeyError(action)

    def story(self) -> list[dict[str, Any]]:
        with self.lock:
            folder = self.view.live.operator_dir
            entries = list(self.view.live.story)
        if folder:
            try:
                chain = read_story_chain(Path(folder).parent)
            except (OSError, ValueError):
                chain = []
            if chain:
                entries = chain
        return [{"first_turn": e.first_turn, "last_turn": e.last_turn, "places": list(e.places), "text": e.text}
                for e in entries]


class _Handler(BaseHTTPRequestHandler):
    ui: UiServer
    server_version = "LLMPlays/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - quiet: the terminal is the run's
        pass

    # -------------------------------------------------------------- checks

    def _token_ok(self, *, header_only: bool = False) -> bool:
        want = self.ui.token.encode()
        given = self.headers.get("X-Token")
        if given and hmac.compare_digest(given.encode(), want):
            return True
        if header_only:
            return False
        query = parse_qs(urlsplit(self.path).query).get("token")
        if query and hmac.compare_digest(query[0].encode(), want):
            return True
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie") or "")
        except Exception:  # noqa: BLE001 - a malformed cookie is no token
            return False
        got = cookie.get(COOKIE)
        return bool(got) and hmac.compare_digest(got.value.encode(), want)

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        return host in (f"127.0.0.1:{self.ui.port}", f"localhost:{self.ui.port}")

    def _refuse(self, status: HTTPStatus, text: str) -> None:
        self._send(status, text.encode(), "text/plain; charset=utf-8")

    def _send(self, status: HTTPStatus, body: bytes, ctype: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, val in (extra or {}).items():
            self.send_header(k, val)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: HTTPStatus, value: Any) -> None:
        self._send(status, _dumps(value).encode(), "application/json; charset=utf-8")

    # -------------------------------------------------------------- GET

    def do_GET(self) -> None:  # noqa: N802
        if not self._host_ok():
            return self._refuse(HTTPStatus.FORBIDDEN, "This server answers on 127.0.0.1 only.")
        if not self._token_ok():
            return self._refuse(HTTPStatus.FORBIDDEN, "A token is needed: open the URL `python -m harness ui` printed.")
        url = urlsplit(self.path)
        route = url.path
        if route in ("/", ""):
            return self._send(HTTPStatus.FOUND, b"", "text/plain", {"Location": f"/display?token={self.ui.token}"})
        if route == "/display":
            return self._page()
        if route.startswith("/static/"):
            return self._static(unquote(route[len("/static/"):]))
        if route == "/events":
            return self._events()
        if route == "/api/view":
            return self._send(HTTPStatus.OK, self.ui.full_view().encode(), "application/json; charset=utf-8")
        if route == "/api/frame.png":
            png = self.ui.frame_now()
            if png is None:
                return self._refuse(HTTPStatus.NOT_FOUND, "no frame yet")
            return self._send(HTTPStatus.OK, png, "image/png")
        if route.startswith("/icon/"):
            with self.ui.lock:
                png = self.ui.view.icon(unquote(route[len("/icon/"):]))
            if not png:
                return self._refuse(HTTPStatus.NOT_FOUND, "no such icon")
            return self._send(HTTPStatus.OK, png, "image/png", {"Cache-Control": "private, max-age=3600"})
        if route == "/api/story":
            return self._json(HTTPStatus.OK, {"entries": self.ui.story()})
        return self._refuse(HTTPStatus.NOT_FOUND, "not found")

    do_HEAD = do_GET

    def _page(self) -> None:
        html = (STATIC / "display.html").read_text(encoding="utf-8")
        html = html.replace("{{TOKEN}}", self.ui.token)
        cookie = f"{COOKIE}={self.ui.token}; Path=/; HttpOnly; SameSite=Strict"
        self._send(HTTPStatus.OK, html.encode(), _TYPES[".html"], {"Set-Cookie": cookie})

    def _static(self, name: str) -> None:
        path = (STATIC / name).resolve()
        if STATIC not in path.parents or not path.is_file() or path.suffix not in _TYPES:
            return self._refuse(HTTPStatus.NOT_FOUND, "not found")
        ctype = _TYPES.get(path.suffix) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self._send(HTTPStatus.OK, path.read_bytes(), ctype)

    def _events(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        self.close_connection = True
        client = self.ui.add_client()
        try:
            self.wfile.write(b"retry: 1500\n\n")
            while not self.ui._stop.is_set() and not client.closed:
                item = client.get(15.0)
                self.wfile.write((item if item is not None else ": keep-alive\n\n").encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.ui.drop_client(client)

    # -------------------------------------------------------------- POST

    def do_POST(self) -> None:  # noqa: N802
        if not self._host_ok():
            return self._json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "This server answers on 127.0.0.1 only."})
        if not self._token_ok(header_only=True):
            return self._json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "A token is needed in the X-Token header."})
        url = urlsplit(self.path)
        if not url.path.startswith("/api/"):
            return self._refuse(HTTPStatus.NOT_FOUND, "not found")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            return self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"ok": False, "error": "body too large"})
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, ValueError):
            return self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "the body is not JSON"})
        if not isinstance(body, dict):
            return self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "the body must be a JSON object"})
        try:
            result = self.ui.control(url.path[len("/api/"):], body)
        except KeyError:
            return self._json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "no such control"})
        except ValueError as exc:
            return self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
        except LookupError as exc:
            return self._json(HTTPStatus.CONFLICT, {"ok": False, "error": str(exc)})
        except OSError as exc:
            return self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"could not write the command: {exc}"})
        self._json(HTTPStatus.OK, result)


def serve(path: Path | str, *, port: int = 0, say: Callable[[str], None] | None = None,
          out: Callable[[str], None] | None = None) -> int:
    """``python -m harness ui``: run the server until Ctrl-C. Returns the exit code."""
    say = say or (lambda text: print(text, file=sys.stderr, flush=True))
    out = out or (lambda text: print(text, flush=True))
    try:
        ui = UiServer(path, port=port, say=say)
    except OSError as exc:
        say(f"error: could not listen on 127.0.0.1:{port} ({exc})")
        return 2
    ui.start()
    out(f"LLM Plays viewer: {ui.url}")
    out(f"Stream layout (no controls): {ui.url}&layout=stream")
    say("Open the address in a browser on this computer. Ctrl-C stops the viewer; the run goes on.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        ui.stop()
    return 0
