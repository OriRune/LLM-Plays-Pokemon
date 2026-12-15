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
(``{"mode": "pause" | "play" | "release"}``), ``press`` (``{"button": "UP"}``, only while playing), ``save``,
``quit`` (``{"confirm": true}``: save and stop), ``command`` (``{"text"}``, the adapter's testing command),
``tip`` (``{"text", "places", "turns"}``), ``tip_edit`` (the same with ``"id"``), ``tip_on``, ``tip_off``,
``tip_remove`` (``{"id"}``; remove also ``"all"``), ``checkpoint_load`` (``{"file", "confirm": true}``).

Polish (WP8.44): ``/display`` also takes ``layout=obs`` (a fixed 1920x1080 broadcast screen), ``layout=obs-game``
(the game picture alone at a whole-number scale) and ``layout=obs-chat`` (the model's words, goals and milestones
only), none with controls, and ``bg=transparent`` (or ``solid``, or a ``#rrggbb`` colour); the page's own settings
(comment dwell, milestone cards) come from ``localStorage`` and may be given in the URL (``display.js``).
``/api/story`` gives the entries, the sections of the story sheet (the chapters of a book from ``tools/story_book.py``
found under ``<runs>/.books`` or ``ui --books DIR``, else parts cut at milestones) and the milestones
(``harness.web.storybook``).

Looking around (WP8.36): ``POST /api/cards`` asks the run for its info cards (operator kind ``cards``; they come as
the ``cards`` section of the view, at the next turn boundary or at once while paused). ``POST /api/inspect``
(``{"mode": "start" | "end"}``; also ``control`` with ``{"mode": "look"}``, and ``release`` while looking) starts a
look-around (``inspect_start``: the run holds and snapshots the game) or ends it (``inspect_end``: the game is put back
and checked; when the run was playing when it was asked for, ``resume`` follows). While looking, ``press`` sends
``inspect_press`` instead of ``press``. The view's ``control.looking`` and the ``inspect`` section say how it goes; the
server never touches the emulator for any of it.

The console (WP8.35): ``GET /console`` (``?trial=PATH`` for any trial folder under the folder the server was
given; none: the live trial), ``/api/console/trials``, ``/api/console/index?trial=&since=N`` (the turn list from
the N-th turn on), ``/api/console/tab?trial=&tab=&turn=`` (one tab's view model, ``harness.web.console``),
``/api/console/frame?trial=&turn=`` (the picture the model was given), ``/api/console/live`` (what only the live
trial has: the turn in progress, the tip book, the last command's answer). ``trial=live`` is the trial the server
is attached to. A trial is read from disk (``turns.jsonl``), so a finished one opens the same way; a path outside
the server's folder is refused (403).

The settings page (WP8.40): ``GET /settings``; ``/api/settings/info`` (switch table with measured cost, presets, the
``[model]`` and ``[prompt]`` fields), ``/api/settings/configs``, ``/api/settings/base?name=``; ``POST
/api/settings/check`` (``{"form": {...}}``: errors by field from the config loader, the TOML, the differences from the
base) and ``/api/settings/write`` (``{"form", "name", "overwrite"}``: a new file under ``configs/``, 409 when it exists
and ``overwrite`` is not true). Models: ``GET /api/models/strata``, ``/api/models/registry``,
``/api/models/registry/show?key=&ctx=&port=&parallel=``, ``/api/models/openrouter``; ``POST /api/models/probe``
(``{"base_url"}``, a local server's model list), ``/api/models/openrouter/refresh``, ``/api/models/openrouter/balance``.
Launcher (``harness.web.launcher``): ``GET /api/launch/state``, ``/api/launch/trials``,
``/api/launch/checkpoints?trial=``; ``POST /api/launch/start``, ``/api/launch/resume``, ``/api/launch/change`` (save and
stop the attached trial, then resume it with another config) and ``/api/launch/watch`` (``{"run"}``; none: the newest
live run). A run the launcher starts is watched once it names its folder (``follow``).
"""
from __future__ import annotations

import base64
import collections
import hmac
import io
import json
import math
import mimetypes
import os
import secrets
import sys
import threading
import time
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Sequence
from urllib.parse import parse_qs, unquote, urlsplit

from harness.core.operator import write_command
from harness.core.story import read_story_chain
from harness.core.tips import LIBRARY_DIR, operator_tip, tip_payload, tip_ref
from harness.live.bus import BusClient, NoLiveRun, find_live, read_live_info
from harness.web import console, models, settings, storybook
from harness.web.launcher import LaunchError, Launcher
from harness.web.view import GONE_TEXT, SECTIONS, ViewState, clean

STATIC = Path(__file__).resolve().parent / "static"
REPO_ROOT = Path(__file__).resolve().parents[2]
TIPS_DIR = REPO_ROOT / LIBRARY_DIR
CONFIGS_DIR = REPO_ROOT / "configs"
CACHE_DIR = ".ui_cache"
COOKIE = "llmplays_token"
FRAME_RATE = 30
PATCH_RATE = 10
POLL_S = 1.0
MAX_BODY = 64 << 10
MAX_GOALS = 5
MAX_HINT_TURNS = 500
MAX_COMMAND = 400
MAX_TIP = 2000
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


def runs_root(path: Path) -> Path:
    """The folder of run folders for ``path``: ``path`` itself, or the folder holding the run (or trial) it names."""
    path = Path(path)
    if (path / "turns.jsonl").exists() or (path / "trial.json").exists():
        return path.parent.parent
    if (path / "config.toml").is_file() or (path / "live.json").exists():
        return path.parent
    return path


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
                 client_factory: Callable[[Path], Any] = BusClient, configs_dir: Path | str | None = None,
                 launcher: Launcher | None = None, environ: dict[str, str] | None = None,
                 fetch: Callable[[str, Any], Any] | None = None, books: Sequence[Path | str] = (), app: Any = None):
        self.path = Path(path)
        self.app = app  # the start page's site (``harness.app.site.AppSite``, WP8.63), or None: no start page
        self.prefer: Path | None = None  # a run the launcher started: watched in place of the newest live one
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
        self._was_paused_look = True  # whether it was paused when a look-around was asked for (else Done resumes it)
        self.book = console.IndexBook()  # the trials the console has open (WP8.35)
        self.tips_dir = TIPS_DIR
        # the settings page (WP8.40)
        self.configs_dir = Path(configs_dir) if configs_dir is not None else CONFIGS_DIR
        self.runs_dir = runs_root(self.path)
        # story books (``tools/story_book.py chapters --out``) for the story sheet (WP8.44)
        self.books_dirs = [self.runs_dir / storybook.BOOKS_DIR] + [Path(b) for b in books]
        self.environ = environ
        self.fetch = fetch or models.http_json
        self.launcher = launcher or Launcher(repo_root=REPO_ROOT, configs_dir=self.configs_dir, runs_dir=self.runs_dir,
                                             environ=environ, say=self.say)
        if self.launcher.on_run is None:
            self.launcher.on_run = self.follow
        self.costs = settings.CostCache([self.runs_dir])
        self.prices = models.PriceCache([self.runs_dir])
        handler = type("Handler", (_Handler,), {"ui": self})
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]

    # ------------------------------------------------------------------ lifecycle

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/display?token={self.token}"

    @property
    def console_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/console?token={self.token}"

    @property
    def start_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/start?token={self.token}"

    @property
    def settings_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/settings?token={self.token}"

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

    def follow(self, run_dir: Path | None) -> None:
        """Watch ``run_dir`` (a run the launcher just started) in place of the newest live run; None goes back to the
        newest. The run being watched now is let go, so the bus thread looks again at once."""
        self.prefer = Path(run_dir) if run_dir is not None else None
        bus = self.bus
        if bus is not None:
            try:
                bus.close()
            except OSError:
                pass

    def _watch(self) -> None:
        while not self._stop.is_set():
            try:
                info = find_live(self.prefer or self.path)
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
        if self.prefer is not None:
            why = f"Waiting for the run the settings page started ({self.prefer.name}): {why}"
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
        self._earlier_milestones()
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
                looking = bool(v.look.get("active") or v.look_wanted)
            if playing:
                self.operator("release")
                with self.lock:
                    v.control = False
            if looking:  # the run puts the game back before it plays on (the loop's rule); said here too
                self.operator("inspect_end")
                with self.lock:
                    v.look_done_asked()
            self.operator("resume")
            with self.lock:
                v.live.paused = v.live.stepping = False
            return {"ok": True, "said": "Resumed: the model plays on." + (" The game was put back first." if looking else "")}
        if action == "cards":
            self.operator("cards")
            with self.lock:
                held = bool(v.live.blocked)
            return {"ok": True, "said": "Cards asked for: they come " + ("now." if held else "at the end of this turn.")}
        if action == "inspect":
            mode = body.get("mode")
            if mode == "start":
                with self.lock:
                    if v.control:
                        raise ValueError("give the controls back first: looking around and playing by hand do not mix")
                    was = bool(v.live.paused or v.live.blocked or v.live.stepping)
                    already = bool(v.look.get("active") or v.look_wanted)
                if not already:
                    self.operator("inspect_start")
                    self._was_paused_look = was
                    with self.lock:
                        v.look_asked()
                return {"ok": True, "said": ("Looking around " + ("now" if was else "after this turn") +
                                             ": open the bag, the party or a summary. The game is put back exactly when you "
                                             "press Done, so this does not count as help.")}
            if mode == "end":
                with self.lock:
                    looking = bool(v.look.get("active") or v.look_wanted)
                    v.look_done_asked()
                if not looking:
                    return {"ok": True, "said": "Not looking around."}
                self.operator("inspect_end")
                if not self._was_paused_look:
                    self.operator("resume")
                    with self.lock:
                        v.live.paused = v.live.stepping = False
                return {"ok": True, "said": "Putting the game back" + (", then the model plays on." if not self._was_paused_look else "; still paused.")}
            raise ValueError("mode must be start or end")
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
            if mode == "look":
                return self.control("inspect", {"mode": "start"})
            if mode == "play":
                with self.lock:
                    if v.look.get("active") or v.look_wanted:
                        raise ValueError("press Done first: looking around and playing by hand do not mix")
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
                    looking = bool(v.look.get("active") or v.look_wanted)
                if looking:
                    return self.control("inspect", {"mode": "end"})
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
            raise ValueError("mode must be pause, look, play or release")
        if action == "press":
            button = str(body.get("button") or "").upper()
            if button not in BUTTONS:
                raise ValueError(f"button must be one of {', '.join(BUTTONS)}")
            with self.lock:
                playing = v.control
                looking = bool(v.look.get("active") or v.look_wanted)
            if looking:
                self.operator("inspect_press", button)  # into the look-around's game, put back afterwards
                return {"ok": True}
            if not playing:
                raise ValueError("take the controls first (Take control: Look around, or Play by hand)")
            self.operator("press", button)
            return {"ok": True}
        if action == "save":
            with self.lock:
                folder = self.view.operator_dir
            if not folder:
                raise LookupError("no trial is running")
            (Path(folder) / "save.txt").write_text("", encoding="utf-8")
            with self.lock:
                v.live.save_notice, v.live.save_notice_at = "save requested", None
            return {"ok": True, "said": "Save requested: a checkpoint is written at the end of this turn (at once while paused)."}
        if action == "quit":
            if body.get("confirm") is not True:
                raise ValueError('save and stop needs {"confirm": true}')
            self.operator("quit")
            with self.lock:
                v.live.quit_requested = True
                v.live.save_notice, v.live.save_notice_at = ("Saving and stopping now…" if v.live.blocked else
                                                             "Saving and stopping after this turn…"), None
            return {"ok": True, "said": "Saving and stopping: a kept checkpoint, then the trial ends as stopped."}
        if action == "command":
            line = " ".join(str(body.get("text") or "").split())
            if not line:
                raise ValueError("a command needs some text (try: help)")
            if len(line) > MAX_COMMAND:
                raise ValueError(f"a command is at most {MAX_COMMAND} characters")
            self.operator("command", line)
            with self.lock:
                v.live.command_result = []
            return {"ok": True, "said": "Command sent: it runs before the next turn. Commands count as help."}
        if action in ("tip", "tip_edit"):
            payload = self._tip_payload(body)
            if action == "tip_edit":
                payload = f"{self._tip_id(body)}\n{payload}"
            self.operator(action, payload)
            return {"ok": True, "said": "Tip sent: it applies before the next turn. A tip from you counts as help."}
        if action in ("tip_on", "tip_off", "tip_remove"):
            self.operator(action, str(self._tip_id(body, allow_all=action == "tip_remove")))
            said = {"tip_on": "Tip turned on.", "tip_off": "Tip turned off (kept, not shown).", "tip_remove": "Tip removed."}
            return {"ok": True, "said": said[action] + " It applies before the next turn."}
        if action == "checkpoint_load":
            if body.get("confirm") is not True:
                raise ValueError('loading a checkpoint needs {"confirm": true}')
            name = str(body.get("file") or "")
            with self.lock:
                folder = self.view.operator_dir
            if not folder:
                raise LookupError("no trial is running")
            if (not name or "/" in name or "\\" in name or name.startswith(".") or not name.endswith(".state")
                    or not (Path(folder).parent / "checkpoints" / name).is_file()):
                raise ValueError("name a checkpoint of this trial (a .state file in its checkpoints folder)")
            self.operator("checkpoint_load", name)
            return {"ok": True, "said": f"Loading {name} before the next turn. Loading a checkpoint counts as help."}
        raise KeyError(action)

    @staticmethod
    def _tip_payload(body: dict[str, Any]) -> str:
        """A tip from the page in the queue's JSON form, read here first as the window does, so a tip the loop
        would refuse is refused now, with its reason."""
        text = " ".join(str(body.get("text") or "").split())
        if len(text) > MAX_TIP:
            raise ValueError(f"a tip is at most {MAX_TIP} characters")
        places = body.get("places") or []
        if isinstance(places, str):
            places = places.split(",")
        if not isinstance(places, list) or not all(isinstance(p, str) for p in places):
            raise ValueError("places must be a list of place names")
        turns = body.get("turns")
        if turns in ("", None):
            turns = None
        elif isinstance(turns, bool) or not isinstance(turns, int) or turns < 1:
            raise ValueError("turns must be a whole number of 1 or more, or empty")
        tip = operator_tip(tip_payload(text, [p.strip() for p in places if p.strip()], turns), 0)
        return tip_payload(tip.text, tip.places, tip.turns)

    @staticmethod
    def _tip_id(body: dict[str, Any], allow_all: bool = False) -> int | str:
        ident = body.get("id")
        return tip_ref("" if ident is None else str(ident), allow_all=allow_all)

    # ----------------------------------------------------------------- the console

    def live_trial(self) -> Path | None:
        """The folder of the trial the server is attached to (None: none)."""
        with self.lock:
            folder = self.view.live.operator_dir
        return Path(folder).parent if folder else None

    def console_trial(self, given: str | None) -> tuple[Path, bool]:
        """The trial a console request names, and whether it is the live one. ``live`` or nothing: the attached
        trial; anything else must lie under the server's folder (``console.resolve_trial``)."""
        live = self.live_trial()
        if not given or given == "live":
            if live is None:
                raise console.ConsoleError(404, "no live trial: open one from the list")
            if not (live / "turns.jsonl").exists():
                raise console.ConsoleError(404, "the live trial has no turns yet")
            return live, True
        trial = console.resolve_trial(self.path, given)
        return trial, live is not None and console.inside(live, trial) and console.inside(trial, live)

    def console_live(self) -> dict[str, Any]:
        """``console.live_extras`` for the trial on show, with its name as the console's list gives it."""
        with self.lock:
            self.view.tick()
            out = console.live_extras(self.view, self.tips_dir)
        live = self.live_trial()
        out["trial"] = console.relative_name(self.path, live) if live is not None else None
        return out

    # ---------------------------------------------------------- settings, models, launcher

    def settings_get(self, what: str, q: dict[str, str]) -> Any:
        """``GET /api/settings/...``, ``/api/models/...`` and ``/api/launch/...``: plain data. Raises
        ``SettingsError``, ``ModelsError`` or ``LaunchError`` with the status to give."""
        if what == "settings/info":
            return settings.settings_info(self.costs.get())
        if what == "settings/configs":
            return {"configs": settings.list_configs(self.configs_dir)}
        if what == "settings/base":
            return settings.base_values(self.configs_dir, q.get("name") or None)
        if what == "models/strata":
            try:
                registry = models.load_registry()
            except models.ModelsError:
                registry = {}
            return models.strata_info(self.configs_dir, registry)
        if what == "models/registry":
            return {"models": models.registry_rows(models.load_registry())}
        if what == "models/registry/show":
            def num(key: str) -> int | None:
                text = q.get(key)
                if text in (None, ""):
                    return None
                if not str(text).isdigit():
                    raise models.ModelsError(400, f"{key} must be a whole number")
                return int(str(text))
            return models.registry_show(models.load_registry(), str(q.get("key") or ""), ctx=num("ctx"), port=num("port"),
                                        parallel=num("parallel") or 1, kv_unified=q.get("kv_unified") in ("1", "true"))
        if what == "models/openrouter":
            return models.openrouter_info(self.configs_dir, self.runs_dir / CACHE_DIR / models.CACHE_NAME, self.prices.get(),
                                          self.environ)
        if what == "launch/state":
            out = self.launcher.state()
            out["configs"] = settings.list_configs(self.configs_dir)
            out["watching"] = str(self.prefer) if self.prefer is not None else None
            return out
        if what == "launch/trials":
            return {"trials": console.list_trials(self.runs_dir, limit=200)}
        if what == "launch/checkpoints":
            try:
                trial = console.resolve_trial(self.runs_dir, str(q.get("trial") or ""))
            except console.ConsoleError as exc:
                raise LaunchError(exc.status, str(exc)) from None
            return {"trial": console.relative_name(self.runs_dir, trial), "checkpoints": self.launcher.trial_checkpoints(trial),
                    "config": self._default_config_for(trial)}
        raise KeyError(what)

    def _default_config_for(self, trial: Path) -> str | None:
        cps = self.launcher.trial_checkpoints(trial)
        if not cps:
            return None
        try:
            return self.launcher.default_config(self.launcher.checkpoint({"checkpoint": cps[0]["checkpoint"]}))
        except LaunchError:
            return None

    def settings_post(self, action: str, body: dict[str, Any]) -> dict[str, Any]:
        if action == "settings/check":
            form = body.get("form") if isinstance(body.get("form"), dict) else body
            result = settings.build_form(form, self.configs_dir)
            return settings.form_answer(result, base_config=settings.base_config(self.configs_dir, form.get("base") or None))
        if action == "settings/write":
            form = body.get("form")
            if not isinstance(form, dict):
                raise settings.SettingsError(400, "send the form as {\"form\": {...}, \"name\": \"x.toml\"}")
            path, result = settings.write_config_file(form, self.configs_dir, str(body.get("name") or ""),
                                                      overwrite=body.get("overwrite") is True)
            return {"ok": True, "name": path.name, "said": f"Wrote configs/{path.name}; it loads with the harness's own loader."}
        if action == "models/probe":
            return models.probe_server(str(body.get("base_url") or ""), self.fetch)
        if action == "models/openrouter/refresh":
            data = models.refresh_models(self.runs_dir / CACHE_DIR / models.CACHE_NAME, self.fetch)
            return {"ok": True, "said": f"{len(data['models'])} models listed by OpenRouter.", "cache": data}
        if action == "models/openrouter/balance":
            return {"ok": True, **models.balance(self.environ, self.fetch)}
        if action == "launch/start":
            launch = self.launcher.start(body)
            return {"ok": True, "launch": launch, "said": "Started; the viewer attaches to it once it has begun its trial."}
        if action == "launch/resume":
            launch = self.launcher.resume(body)
            said = "Resumed in a new run" + (" with other settings (recorded as changed_from)." if launch["changed"] else ".")
            return {"ok": True, "launch": launch, "said": said}
        if action == "launch/change":
            trial = self.live_trial()
            if trial is None:
                raise LaunchError(409, "no live trial is attached to change")
            launch = self.launcher.change_live(body, trial)
            return {"ok": True, "launch": launch,
                    "said": "The live trial saves and stops after this turn; then a new run goes on from its checkpoint with "
                            "the new settings."}
        if action == "launch/watch":
            run = body.get("run")
            if run in (None, ""):
                self.follow(None)
                return {"ok": True, "said": "Watching the newest live run."}
            target = self.runs_dir / str(run)
            if (not isinstance(run, str) or "\x00" in run or os.path.isabs(run) or not console.inside(self.runs_dir, target)
                    or not target.is_dir()):
                raise LaunchError(404, "no such run folder under the runs folder")
            self.follow(target)
            return {"ok": True, "said": f"Watching {target.name}."}
        raise KeyError(action)

    def story_entries(self) -> list[Any]:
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
        return entries

    def story(self) -> list[dict[str, Any]]:
        return [{"first_turn": e.first_turn, "last_turn": e.last_turn, "places": list(e.places), "text": e.text}
                for e in self.story_entries()]

    def story_sheet(self) -> dict[str, Any]:
        """``GET /api/story``: the entries (oldest first, as before), the book written from this game if one is found
        (``storybook.find_book``), the sheet's sections (book chapters, else parts cut at milestones), the milestones,
        and the chapter of the newest entry for the story strip (WP8.44)."""
        entries = self.story_entries()
        trial = self.live_trial()
        try:
            folder = storybook.find_book(self.books_dirs, trial)
            book = storybook.read_book(folder) if folder is not None else None
        except OSError:
            book = None
        with self.lock:
            miles = [dict(m) for m in self.view.miles]
        latest = entries[-1] if entries else None
        if latest is not None:
            chapter = storybook.chapter_of(book, latest.first_turn)
        else:  # no entries in this run: the book's last chapter
            chapter = storybook.chapter_of(book, book["chapters"][-1]["first"]) if book and book["chapters"] else None
        return {
            "entries": [{"first_turn": e.first_turn, "last_turn": e.last_turn, "places": list(e.places), "text": e.text}
                        for e in entries],
            "book": None if book is None else {k: book[k] for k in ("name", "model", "first_turn", "last_turn")}
            | {"chapters": len(book["chapters"])},
            "sections": storybook.sections(entries, book, miles),
            "milestones": miles,
            "latest_chapter": chapter,
        }

    def _earlier_milestones(self) -> None:
        """Fill in the turn and place of the milestones the trial started with, from earlier checkpoints (once)."""
        with self.lock:
            wanted = self.view.earlier_wanted()
        if wanted is None:
            return
        trial, names = wanted
        found = storybook.earlier_milestones(trial, names)
        if found:
            with self.lock:
                if self.view.live.operator_dir and Path(self.view.live.operator_dir).parent == trial:
                    self.view.set_earlier(found)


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
            first = "/start" if self.ui.app is not None else "/display"
            return self._send(HTTPStatus.FOUND, b"", "text/plain", {"Location": f"{first}?token={self.ui.token}"})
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
            return self._json(HTTPStatus.OK, self.ui.story_sheet())
        if route == "/console":
            return self._page("console.html")
        if route.startswith("/api/console/"):
            return self._console(route[len("/api/console/"):], parse_qs(url.query))
        if route == "/settings":
            return self._page("settings.html")
        if route in ("/start", "/games") and self.ui.app is not None:
            return self._page("start.html")
        if route == "/api/app/practice.png" and self.ui.app is not None:
            png = self.ui.app.practice_picture()
            if png is None:
                return self._refuse(HTTPStatus.NOT_FOUND, "no practice turn going on")
            return self._send(HTTPStatus.OK, png, "image/png", {"Cache-Control": "no-store"})
        if route.startswith("/api/app/") and self.ui.app is not None:
            return self._app(lambda: self.ui.app.get(route[len("/api/app/"):]))
        for prefix in ("/api/settings/", "/api/models/", "/api/launch/"):
            if route.startswith(prefix):
                q = {k: v[-1] for k, v in parse_qs(url.query).items() if v}
                return self._settings(lambda: self.ui.settings_get(route[len("/api/"):], q))
        return self._refuse(HTTPStatus.NOT_FOUND, "not found")

    def _app(self, call: Callable[[], Any]) -> None:
        """Answer a request of the start page. Its errors say what to do (``public()``); anything unexpected goes to
        the terminal and is told in one plain sentence."""
        try:
            return self._json(HTTPStatus.OK, call())
        except KeyError:
            return self._json(HTTPStatus.NOT_FOUND, {"ok": False, "title": "Not found", "text": ""})
        except ConnectionError:
            return None  # the page was closed before the answer
        except Exception as exc:  # noqa: BLE001
            public = getattr(exc, "public", None)
            if callable(public):
                return self._json(HTTPStatus(getattr(exc, "status", 409)), public())
            self.ui.say(f"app: {type(exc).__name__}: {exc}")
            return self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {
                "ok": False, "title": "Something went wrong on our side", "text": "Try it once more."})

    def _settings(self, call: Callable[[], Any]) -> None:
        """Answer a settings, models or launcher request: its data, or its error with the status it carries."""
        try:
            value = call()
        except KeyError:
            return self._json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not found"})
        except (settings.SettingsError, models.ModelsError, LaunchError) as exc:
            return self._json(HTTPStatus(exc.status), {"ok": False, "error": str(exc)})
        except OSError as exc:
            return self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        if isinstance(value, dict) and "ok" not in value:
            value = {"ok": True, **value}
        return self._json(HTTPStatus.OK, value)

    def _console(self, what: str, query: dict[str, list[str]]) -> None:
        q = {k: v[-1] for k, v in query.items() if v}
        ui = self.ui
        try:
            if what == "trials":
                live = ui.live_trial()
                return self._json(HTTPStatus.OK, {"root": ui.path.name, "trials": console.list_trials(ui.path),
                                                  "live": console.relative_name(ui.path, live) if live is not None else None})
            if what == "live":
                return self._json(HTTPStatus.OK, ui.console_live())
            if what not in ("index", "tab", "frame"):
                return self._refuse(HTTPStatus.NOT_FOUND, "not found")
            trial, is_live = ui.console_trial(q.get("trial"))
            # every file read stays under the server's folder (the live trial: under its own runs folder)
            index = ui.book.get(trial, None if is_live and not console.inside(ui.path, trial) else ui.path)
            if what == "index":
                since = max(0, _int(q.get("since"), 0) or 0)
                return self._json(HTTPStatus.OK, {"header": index.header(), "live": is_live, "since": since,
                                                  "path": console.relative_name(ui.path, trial), "rows": index.turn_rows(since)})
            turn = _int(q.get("turn"), None)
            if what == "tab":
                live = ui.console_live() if is_live else None
                with index.lock:
                    out = console.build_tab(index, str(q.get("tab") or "turn"), turn, live)
                out["live"] = is_live
                return self._json(HTTPStatus.OK, out)
            if turn is None:
                raise console.ConsoleError(404, "name a turn")
            path = index.file(index.dir / "frames" / f"{turn:06d}.png")     # 403 for a link out of the runs
            if not path.is_file():
                raise console.ConsoleError(404, "no picture for that turn")
            return self._send(HTTPStatus.OK, path.read_bytes(), "image/png", {"Cache-Control": "private, max-age=3600"})
        except console.ConsoleError as exc:
            return self._json(HTTPStatus(exc.status), {"ok": False, "error": str(exc)})
        except (OSError, ValueError) as exc:
            return self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"could not read the trial: {exc}"})

    do_HEAD = do_GET

    def _page(self, name: str = "display.html") -> None:
        html = (STATIC / name).read_text(encoding="utf-8")
        html = html.replace("{{TOKEN}}", self.ui.token).replace("{{APP}}", "1" if self.ui.app is not None else "")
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
        action = url.path[len("/api/"):]
        if action.startswith("app/") and self.ui.app is not None:
            return self._app(lambda: self.ui.app.post(action[len("app/"):], body))
        if action.startswith(("settings/", "models/", "launch/")):
            return self._settings(lambda: self.ui.settings_post(action, body))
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


def _int(text: str | None, default: int | None) -> int | None:
    try:
        return int(str(text)) if text not in (None, "") else default
    except ValueError:
        raise console.ConsoleError(400, f"not a whole number: {text!r}") from None


def serve(path: Path | str, *, port: int = 0, say: Callable[[str], None] | None = None,
          out: Callable[[str], None] | None = None, books: Sequence[Path | str] = ()) -> int:
    """``python -m harness ui``: run the server until Ctrl-C. Returns the exit code."""
    say = say or (lambda text: print(text, file=sys.stderr, flush=True))
    out = out or (lambda text: print(text, flush=True))
    try:
        ui = UiServer(path, port=port, say=say, books=books)
    except OSError as exc:
        say(f"error: could not listen on 127.0.0.1:{port} ({exc})")
        return 2
    ui.start()
    out(f"LLM Plays Pokemon viewer: {ui.url}")
    out(f"Stream layout (no controls): {ui.url}&layout=stream")
    out(f"OBS at 1920x1080: {ui.url}&layout=obs (also layout=obs-game, layout=obs-chat; &bg=transparent)")
    out(f"Console: {ui.console_url}")
    out(f"Settings and launcher: {ui.settings_url}")
    say("Open the address in a browser on this computer. Ctrl-C stops the viewer; the run goes on.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        ui.stop()
    return 0
