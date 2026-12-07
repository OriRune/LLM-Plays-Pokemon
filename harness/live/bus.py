"""The live bus (WP8.31): a run's frames, events and reply pieces for any number of local watchers.

``BusSink`` sits behind the same interface as ``harness.live.session.PipeSink`` (``send_frame``,
``send_keys``, ``send_event``, ``send_delta``, ``observer``, ``desired_speed``, ``wait_if_paused``,
``alive``), so ``WatchedBridge``, the loop's observer and the model client's ``on_delta`` feed it as
they feed the window's pipe. It listens on a Unix socket in the run folder (``live.sock``, mode 0600)
and writes ``live.json`` beside it (pid, socket, run and trial folders, started; ``ended`` is filled in
when the run ends). The socket opens at the first ``trial_start`` event, which names the run folder.

Rules it keeps (the design's rules for determinism):

- It never reads or steps the emulator: everything it sends was handed to it by the loop thread
  (frames by ``WatchedBridge``, events by the loop's observer, pieces by the model client).
- The loop thread's calls only take a lock, encode the message once (events: one ``json.dumps``) and
  put it on each subscriber's queue. One I/O thread does every socket read and write. A slow or dead
  subscriber never blocks or slows the run: a newer frame replaces one it has not been sent yet
  (counted as skipped), pieces of a reply waiting in its queue are joined, and a subscriber whose queue
  grows past ``queue_max_bytes`` is disconnected (counted as dropped); it may attach again.
- Subscribers can only change pacing: ``speed`` and ``read_speed``. Everything that changes a trial
  goes through the trial's operator queue (``operator/inbox/``), as from the window and the CLI.

Late attach. A subscriber that connects gets, in this order: ``welcome``; ``hello`` (with the current
pacing); the replay buffer (``trial_start``, the latest ``tips``, ``character`` and each ``icon`` event,
and every event of the last ``replay_turns`` turns, at most ``replay_max_bytes``); the pieces of the
reply being written now; the keys held and the ``blocked`` flag; ``end`` when the run is over;
``replay_done``; then the newest frame and the live stream. A new ``trial_start`` empties the buffer
(a new trial).
Anything older comes from the trial folder on disk (``turns.jsonl``).

Framing (both directions). Each message is ``u32 N`` (big-endian) then ``N`` bytes: ``u32 J``, ``J``
bytes of UTF-8 JSON (an object with ``kind``), then ``N - 4 - J`` bytes of binary attachment (only
frames have one). Bytes inside JSON (an ``icon`` event's PNG) are written as ``{"$bytes": base64}`` and
turned back into bytes by ``decode_json``. No pickle: any local process may subscribe.

Bus to subscriber, by ``kind``:

- ``welcome``: v, pid, run_dir, trial_dir, accepts (``["speed", "read_speed"]``), replay_turns
- ``hello``: data (model, preset, scenario, trials, speed, read_speed, stream, context_window)
- ``event``: name, data (one of the loop's observer events, ``harness.core.loop.Observer``)
- ``delta``: part (``thinking`` or ``text``), text (a piece of the reply being written)
- ``frame``: width, height, format (``rgb``: 3 bytes a pixel, rows top to bottom); the attachment is the pixels
- ``keys``: keys (button names held now)
- ``blocked``: blocked (the run is held at a frame by a window's pause; only through the pipe window)
- ``pacing``: speed, read_speed (sent to everyone when a subscriber or the window changes them)
- ``end``: report (the run's final report)
- ``replay_done``: turn (the newest turn the buffer holds)

Subscriber to bus: ``speed`` (``{"kind": "speed", "speed": x}``, x >= 0, 0 is as fast as possible) and
``read_speed`` (``{"kind": "read_speed", "read_speed": cps}``, 0 for no reading pauses). Anything else
is ignored and counted.
"""
from __future__ import annotations

import base64
import collections
import json
import math
import os
import selectors
import socket
import struct
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator

BUS_VERSION = 1
SOCKET_NAME = "live.sock"
INFO_NAME = "live.json"
REPLAY_TURNS = 200
REPLAY_MAX_BYTES = 48 << 20
QUEUE_MAX_BYTES = REPLAY_MAX_BYTES + (32 << 20)
MAX_MESSAGE = 64 << 20  # the largest message either side accepts
MAX_INCOMING = 64 << 10  # a subscriber has no business sending more than this in one message
ACCEPTS = ("speed", "read_speed")
STICKY_EVENTS = ("trial_start", "tips", "character", "cards")  # the latest of each is kept however old (cards: WP8.36)
CALL_EVENTS = ("model_call", "reflection_call", "ladder_call", "menu_call", "story_call", "character_call", "reply", "turn_end")
_SHORT_PATH = 100  # sun_path holds 108 bytes on Linux; longer paths go through /proc/self/fd

_HEAD = struct.Struct(">II")
_U32 = struct.Struct(">I")


# ----------------------------------------------------------------------------- framing


def _json_default(obj: Any) -> Any:
    if isinstance(obj, (bytes, bytearray, memoryview)):
        return {"$bytes": base64.b64encode(bytes(obj)).decode("ascii")}
    if isinstance(obj, (set, frozenset)):
        return list(obj)
    if isinstance(obj, Path):
        return str(obj)
    return str(obj)


def _bytes_hook(obj: dict) -> Any:
    if len(obj) == 1 and "$bytes" in obj and isinstance(obj["$bytes"], str):
        try:
            return base64.b64decode(obj["$bytes"])
        except ValueError:
            return obj
    return obj


def encode_json(header: dict[str, Any]) -> bytes:
    return json.dumps(header, default=_json_default, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def decode_json(data: bytes) -> Any:
    return json.loads(data.decode("utf-8"), object_hook=_bytes_hook)


def encode(header: dict[str, Any], blob: bytes = b"") -> bytes:
    """One whole message: the length, the JSON header's length, the header, the attachment."""
    j = encode_json(header)
    return _HEAD.pack(4 + len(j) + len(blob), len(j)) + j + bytes(blob)


def _frame_prefix(width: int, height: int, size: int) -> bytes:
    j = encode_json({"kind": "frame", "width": width, "height": height, "format": "rgb"})
    return _HEAD.pack(4 + len(j) + size, len(j)) + j


class Decoder:
    """Bytes in, whole messages out (``(header, blob)``), however the stream was cut."""

    def __init__(self, max_message: int = MAX_MESSAGE):
        self._buf = bytearray()
        self.max_message = max_message

    def feed(self, data: bytes) -> list[tuple[dict[str, Any], bytes]]:
        self._buf += data
        out: list[tuple[dict[str, Any], bytes]] = []
        buf, at = self._buf, 0
        try:
            while len(buf) - at >= 4:
                (n,) = _U32.unpack_from(buf, at)
                if n < 4 or n > self.max_message:
                    raise ValueError(f"a message of {n} bytes")
                if len(buf) - at < 4 + n:
                    break
                (j,) = _U32.unpack_from(buf, at + 4)
                if j > n - 4:
                    raise ValueError("a header longer than its message")
                header = decode_json(bytes(buf[at + 8:at + 8 + j]))
                blob = bytes(buf[at + 8 + j:at + 4 + n])
                at += 4 + n
                if not isinstance(header, dict) or not isinstance(header.get("kind"), str):
                    raise ValueError("a message without a kind")
                out.append((header, blob))
        finally:
            del buf[:at]  # once per feed, not once per message
        return out


# ----------------------------------------------------------------------- socket paths


@contextmanager
def unix_address(path: Path | str) -> Iterator[str]:
    """An address for ``bind`` or ``connect`` that reaches ``path`` even when it is longer than a Unix
    socket address may be: then the folder is opened and named through ``/proc/self/fd``."""
    text = os.fspath(path)
    if len(os.fsencode(text)) <= _SHORT_PATH:
        yield text
        return
    folder, name = os.path.split(os.path.abspath(text))
    fd = os.open(folder, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_PATH", 0))
    try:
        yield f"/proc/self/fd/{fd}/{name}"
    finally:
        os.close(fd)


# ------------------------------------------------------------------------ replay buffer


@dataclass
class _Entry:
    blob: bytes
    turn: int
    sticky: Any  # the key of a kept-however-old event, or None


class ReplayBuffer:
    """What a late subscriber is sent: the sticky events (the latest ``trial_start``, ``tips`` and
    ``character``, each ``icon`` by key) and every event of the last ``turns`` turns, at most
    ``max_bytes`` (the oldest go first). An event without a turn counts as the newest turn seen."""

    def __init__(self, turns: int = REPLAY_TURNS, max_bytes: int = REPLAY_MAX_BYTES):
        self.turns = turns
        self.max_bytes = max_bytes
        self._entries: collections.OrderedDict[int, _Entry] = collections.OrderedDict()
        self._latest: dict[Any, int] = {}  # sticky key -> seq of its newest entry
        self._seq = 0
        self.bytes = 0
        self.turn = 0  # the newest turn seen

    def clear(self) -> None:
        self._entries.clear()
        self._latest.clear()
        self.bytes = 0
        self.turn = 0

    def add(self, name: str, data: Any, blob: bytes) -> None:
        if name == "trial_start":
            self.clear()
            first = data.get("first_turn") if isinstance(data, dict) else None
            self.turn = first - 1 if isinstance(first, int) and first > 0 else 0
        turn = data.get("turn") if isinstance(data, dict) else None
        if isinstance(turn, int) and not isinstance(turn, bool):
            self.turn = max(self.turn, turn)
        else:
            turn = self.turn
        sticky: Any = None
        if name in STICKY_EVENTS:
            sticky = name
        elif name == "icon" and isinstance(data, dict):
            sticky = ("icon", str(data.get("key")))
        self._seq += 1
        if sticky is not None:
            old = self._latest.get(sticky)
            self._latest[sticky] = self._seq
            if old is not None and old in self._entries and self._expired(self._entries[old]):
                self._drop(old)  # superseded and out of the window: no longer needed
        self._entries[self._seq] = _Entry(blob, turn, sticky)
        self.bytes += len(blob)
        self._evict()

    def _expired(self, entry: _Entry) -> bool:
        return entry.turn <= self.turn - self.turns

    def _kept(self, seq: int, entry: _Entry) -> bool:
        return entry.sticky is not None and self._latest.get(entry.sticky) == seq

    def _drop(self, seq: int) -> None:
        entry = self._entries.pop(seq)
        self.bytes -= len(entry.blob)

    def _evict(self) -> None:
        for seq in list(self._entries):
            entry = self._entries[seq]
            if self._kept(seq, entry):
                continue
            if self._expired(entry) or self.bytes > self.max_bytes:
                self._drop(seq)
                continue
            break

    def blobs(self) -> list[bytes]:
        return [e.blob for e in self._entries.values()]

    def __len__(self) -> int:
        return len(self._entries)


# ------------------------------------------------------------------------- subscribers


class _Delta:
    __slots__ = ("part", "text")

    def __init__(self, part: str, text: str):
        self.part, self.text = part, text

    def blob(self) -> bytes:
        return encode({"kind": "delta", "part": self.part, "text": self.text})


class _Sub:
    def __init__(self, sock: socket.socket, ident: int):
        self.sock = sock
        self.id = ident
        self.out: collections.deque[Any] = collections.deque()  # bytes or _Delta
        self.frame: tuple[int, int, bytes] | None = None
        self.cur: list[memoryview] = []  # the message being written
        self.queued = 0  # bytes in ``out`` (frames not counted: there is at most one)
        self.decoder = Decoder(MAX_INCOMING)
        self.frames_skipped = 0
        self.overflow = False
        self.want_write = False

    def pending(self) -> bool:
        return bool(self.cur or self.out or self.frame is not None)


def _now_text() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _pid_alive(pid: Any) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class BusSink:
    """The run's live bus. See the module docstring.

    ``hello`` is what a window is told first (model, preset, scenario ...). ``speed`` and
    ``read_speed`` are the pacing until a subscriber changes them. ``say`` gets one line when the bus
    opens (where it is and how to watch it) and when something goes wrong with it; nothing here ever
    raises into the run."""

    def __init__(
        self,
        hello: dict[str, Any] | None = None,
        *,
        speed: float = 2.0,
        read_speed: float = 0.0,
        say: Callable[[str], None] | None = None,
        replay_turns: int = REPLAY_TURNS,
        replay_max_bytes: int = REPLAY_MAX_BYTES,
        queue_max_bytes: int = QUEUE_MAX_BYTES,
    ):
        self._say = say or (lambda text: print(text, file=sys.stderr, flush=True))
        self._hello = dict(hello or {})
        self._speed = float(speed)
        self._read_speed = float(read_speed)
        self.queue_max_bytes = queue_max_bytes
        self._lock = threading.Lock()
        self._replay = ReplayBuffer(replay_turns, replay_max_bytes)
        self._stream: dict[str, list[str]] = {"thinking": [], "text": []}
        self._frame: tuple[int, int, bytes] | None = None
        self._keys: bytes | None = None
        self._blocked: bytes | None = None
        self._end: bytes | None = None
        self._subs: dict[int, _Sub] = {}
        self._next_id = 0
        self._listener: socket.socket | None = None
        self._selector: selectors.BaseSelector | None = None
        self._wake_r: socket.socket | None = None
        self._wake_w: socket.socket | None = None
        self._wake_pending = False
        self._thread: threading.Thread | None = None
        self._closing = False
        self.closed = False
        self.run_dir: Path | None = None
        self.trial_dir: Path | None = None
        self.socket_path: Path | None = None
        self.info_path: Path | None = None
        self.started: str | None = None
        self.stats = {"subscribers": 0, "attached_total": 0, "left": 0, "dropped_slow": 0, "dropped_bad": 0,
                      "frames_skipped": 0, "events": 0, "encode_errors": 0, "ignored_messages": 0, "io_errors": 0}

    # ------------------------------------------------------------ the sink interface

    @property
    def alive(self) -> bool:
        """True until the bus is closed: a run being served keeps its pacing whether or not anyone is
        attached right now, since a watcher may attach at any time."""
        return not self.closed

    @property
    def paused(self) -> bool:
        return False

    def wait_if_paused(self) -> bool:
        return False  # a subscriber cannot pause the run; pausing is the operator queue's

    def desired_speed(self) -> float:
        return self._speed

    def desired_read_speed(self) -> float:
        return self._read_speed

    def send_hello(self, hello: dict[str, Any]) -> None:
        with self._lock:
            self._hello = dict(hello)

    def send_frame(self, width: int, height: int, rgb: bytes) -> None:
        if self.closed:
            return
        frame = (int(width), int(height), rgb)
        with self._lock:
            self._frame = frame
            woke = False
            for sub in self._subs.values():
                if sub.frame is not None:
                    sub.frames_skipped += 1
                    self.stats["frames_skipped"] += 1
                sub.frame = frame
                woke = True
            if woke:
                self._wake_locked()

    def send_keys(self, names: list[str]) -> None:
        if self.closed:
            return
        blob = encode({"kind": "keys", "keys": [str(n) for n in names]})
        with self._lock:
            self._keys = blob
            self._push_locked(blob)

    def send_blocked(self, blocked: bool) -> None:
        if self.closed:
            return
        blob = encode({"kind": "blocked", "blocked": bool(blocked)})
        with self._lock:
            self._blocked = blob
            self._push_locked(blob)

    def send_event(self, name: str, data: dict[str, Any]) -> None:
        if self.closed:
            return
        if name == "trial_start":
            self._open_for(data)
        try:
            blob = encode({"kind": "event", "name": name, "data": data})
        except (TypeError, ValueError):
            self.stats["encode_errors"] += 1
            return
        with self._lock:
            self.stats["events"] += 1
            self._replay.add(name, data, blob)
            if name in CALL_EVENTS:
                for parts in self._stream.values():
                    parts.clear()
            self._push_locked(blob)

    def send_delta(self, kind: str, text: str) -> None:
        if self.closed or not text:
            return
        part = "thinking" if kind == "thinking" else "text"
        with self._lock:
            self._stream[part].append(text)
            woke = False
            for sub in self._subs.values():
                if sub.overflow:
                    continue
                last = sub.out[-1] if sub.out else None
                if isinstance(last, _Delta) and last.part == part:
                    last.text += text
                else:
                    sub.out.append(_Delta(part, text))
                sub.queued += len(text)
                woke = True
                self._check_overflow_locked(sub)
            if woke:
                self._wake_locked()

    def send_end(self, report: str) -> None:
        if self.closed:
            return
        blob = encode({"kind": "end", "report": str(report or "")})
        with self._lock:
            self._end = blob
            self._push_locked(blob)

    def observer(self, name: str, data: dict[str, Any]) -> None:
        """The loop's observer: every event goes out (and into the replay buffer)."""
        self.send_event(name, data)

    def set_pacing(self, speed: float | None = None, read_speed: float | None = None) -> None:
        """Change the pacing (a window of this run did) and tell every subscriber."""
        with self._lock:
            if speed is not None:
                self._speed = float(speed)
            if read_speed is not None:
                self._read_speed = float(read_speed)
            self._push_locked(self._pacing_blob_locked())

    # ------------------------------------------------------------------ loop-thread helpers

    def _pacing_blob_locked(self) -> bytes:
        return encode({"kind": "pacing", "speed": self._speed, "read_speed": self._read_speed})

    def _push_locked(self, blob: bytes) -> None:
        if not self._subs:
            return
        for sub in self._subs.values():
            if sub.overflow:
                continue
            sub.out.append(blob)
            sub.queued += len(blob)
            self._check_overflow_locked(sub)
        self._wake_locked()

    def _check_overflow_locked(self, sub: _Sub) -> None:
        if sub.queued > self.queue_max_bytes:
            sub.overflow = True  # the I/O thread disconnects it; it may attach again
            sub.out.clear()
            sub.frame = None
            sub.queued = 0

    def _wake_locked(self) -> None:
        if self._wake_pending or self._wake_w is None:
            return
        self._wake_pending = True
        try:
            self._wake_w.send(b"\0")
        except OSError:
            pass

    # ------------------------------------------------------------------------ opening

    def _open_for(self, data: dict[str, Any]) -> None:
        """At a ``trial_start``: open the socket in the run folder (the first time), and (every time)
        write ``live.json`` naming the trial being played."""
        operator_dir = data.get("operator_dir") if isinstance(data, dict) else None
        if not operator_dir:
            return
        trial_dir = Path(operator_dir).resolve().parent
        run_dir = trial_dir.parent
        try:
            if self._listener is None:
                self._listen(run_dir)
            self.trial_dir = trial_dir
            self._write_info()
        except OSError as exc:
            self._say(f"--serve: the live bus could not open in {run_dir} ({exc}); the run goes on without it.")
            self._shutdown(info_ended=False)

    def _listen(self, run_dir: Path) -> None:
        path = run_dir / SOCKET_NAME
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            with unix_address(path) as address:
                listener.bind(address)
            os.chmod(path, 0o600)  # before listen(): nobody can connect while it is still open to others
            listener.listen(8)
            listener.setblocking(False)
        except OSError:
            listener.close()
            raise
        self._wake_r, self._wake_w = socket.socketpair()
        self._wake_r.setblocking(False)
        self._wake_w.setblocking(False)
        self._selector = selectors.DefaultSelector()
        self._selector.register(listener, selectors.EVENT_READ, "listen")
        self._selector.register(self._wake_r, selectors.EVENT_READ, "wake")
        self._listener = listener
        self.run_dir = run_dir
        self.socket_path = path
        self.info_path = run_dir / INFO_NAME
        self.started = _now_text()
        self._thread = threading.Thread(target=self._io_loop, name="live-bus", daemon=True)
        self._thread.start()
        watch_dir = run_dir
        try:
            watch_dir = run_dir.relative_to(Path.cwd())
        except ValueError:
            pass
        self._say(f"Live bus: watch with: .venv/bin/python -m harness watch {watch_dir}"
                  f" (or in a browser: .venv/bin/python -m harness ui {watch_dir})")

    def _info(self, ended: str | None = None) -> dict[str, Any]:
        return {
            "v": BUS_VERSION,
            "pid": os.getpid(),
            "socket": str(self.socket_path) if self.socket_path else None,
            "run_dir": str(self.run_dir) if self.run_dir else None,
            "trial_dir": str(self.trial_dir) if self.trial_dir else None,
            "cwd": os.getcwd(),
            "started": self.started,
            "ended": ended,
        }

    def _write_info(self, ended: str | None = None) -> None:
        if self.info_path is None:
            return
        tmp = self.info_path.with_name(f".{INFO_NAME}.tmp")
        tmp.write_text(json.dumps(self._info(ended), indent=1) + "\n", encoding="utf-8")
        tmp.replace(self.info_path)

    # ------------------------------------------------------------------------- I/O thread

    def _io_loop(self) -> None:
        selector = self._selector
        assert selector is not None
        while not self._closing:
            try:
                ready = selector.select(timeout=0.5)
            except OSError:
                break
            try:
                self._io_once(ready)
            except Exception:  # noqa: BLE001 - a fault here must never end the bus thread, let alone the run
                self.stats["io_errors"] += 1
                time.sleep(0.01)

    def _io_once(self, ready: list) -> None:
        for key, mask in ready:
            if key.data == "listen":
                self._accept()
            elif key.data == "wake":
                try:
                    while self._wake_r is not None and self._wake_r.recv(4096):
                        pass
                except (BlockingIOError, OSError):
                    pass
            elif mask & selectors.EVENT_READ:
                self._read(key.data)
        with self._lock:
            self._wake_pending = False
            subs = list(self._subs.values())
        for sub in subs:
            self._flush(sub)

    def _accept(self) -> None:
        assert self._listener is not None and self._selector is not None
        while True:
            try:
                conn, _ = self._listener.accept()
            except (BlockingIOError, InterruptedError):
                return
            except OSError:
                return
            conn.setblocking(False)
            with self._lock:
                self._next_id += 1
                sub = _Sub(conn, self._next_id)
                hello = {**self._hello, "speed": self._speed, "read_speed": self._read_speed}
                welcome = {"kind": "welcome", "v": BUS_VERSION, "pid": os.getpid(),
                           "run_dir": str(self.run_dir) if self.run_dir else None,
                           "trial_dir": str(self.trial_dir) if self.trial_dir else None,
                           "accepts": list(ACCEPTS), "replay_turns": self._replay.turns}
                first = [encode(welcome), encode({"kind": "hello", "data": hello}), *self._replay.blobs()]
                for blob in first:
                    sub.out.append(blob)
                    sub.queued += len(blob)
                for part in ("thinking", "text"):
                    if self._stream[part]:
                        sub.out.append(_Delta(part, "".join(self._stream[part])))
                for blob in (self._keys, self._blocked, self._end):
                    if blob is not None:
                        sub.out.append(blob)
                sub.out.append(encode({"kind": "replay_done", "turn": self._replay.turn}))
                sub.frame = self._frame
                self._subs[sub.id] = sub
                self.stats["subscribers"] = len(self._subs)
                self.stats["attached_total"] += 1
            self._selector.register(conn, selectors.EVENT_READ, sub)

    def _read(self, sub: _Sub) -> None:
        try:
            data = sub.sock.recv(65536)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            data = b""
        if not data:
            self._drop(sub, "left")
            return
        try:
            messages = sub.decoder.feed(data)
        except ValueError:
            self._drop(sub, "dropped_bad")
            return
        for header, _ in messages:
            self._command(header)

    def _command(self, header: dict[str, Any]) -> None:
        kind = header.get("kind")
        value = header.get(kind) if kind in ACCEPTS else None
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            with self._lock:
                self.stats["ignored_messages"] += 1
            return
        if kind == "speed":
            self.set_pacing(speed=float(value))
        else:
            self.set_pacing(read_speed=float(value))

    def _next_buffers(self, sub: _Sub) -> list[memoryview]:
        """The next message for ``sub`` (queued messages before the frame), taken off its queue."""
        with self._lock:
            if sub.out:
                item = sub.out.popleft()
                if isinstance(item, _Delta):
                    sub.queued -= len(item.text)
                    item = item.blob()
                else:
                    sub.queued -= len(item)
                return [memoryview(item)]
            if sub.frame is not None:
                width, height, rgb = sub.frame
                sub.frame = None
                return [memoryview(_frame_prefix(width, height, len(rgb))), memoryview(rgb)]
        return []

    def _flush(self, sub: _Sub) -> None:
        if sub.overflow:
            self._drop(sub, "dropped_slow")
            return
        while True:
            if not sub.cur:
                sub.cur = self._next_buffers(sub)
                if not sub.cur:
                    break
            try:
                sent = sub.sock.sendmsg(sub.cur)
            except (BlockingIOError, InterruptedError):
                self._want_write(sub, True)
                return
            except OSError:
                self._drop(sub, "left")
                return
            while sent and sub.cur:
                head = sub.cur[0]
                if sent >= len(head):
                    sent -= len(head)
                    sub.cur.pop(0)
                else:
                    sub.cur[0] = head[sent:]
                    sent = 0
            if sub.overflow:
                self._drop(sub, "dropped_slow")
                return
        self._want_write(sub, False)

    def _want_write(self, sub: _Sub, want: bool) -> None:
        if sub.want_write == want or self._selector is None:
            return
        sub.want_write = want
        try:
            self._selector.modify(sub.sock, selectors.EVENT_READ | (selectors.EVENT_WRITE if want else 0), sub)
        except (KeyError, ValueError, OSError):
            pass

    def _drop(self, sub: _Sub, why: str) -> None:
        with self._lock:
            if self._subs.pop(sub.id, None) is None:
                return
            self.stats[why] += 1
            self.stats["subscribers"] = len(self._subs)
        if self._selector is not None:
            try:
                self._selector.unregister(sub.sock)
            except (KeyError, ValueError, OSError):
                pass
        try:
            sub.sock.close()
        except OSError:
            pass

    # ------------------------------------------------------------------------- closing

    def subscribers(self) -> int:
        with self._lock:
            return len(self._subs)

    def flushed(self) -> bool:
        with self._lock:
            return all(not s.pending() for s in self._subs.values())

    def finish(self, report: str = "", flush_s: float = 2.0) -> None:
        """The run is over: send ``end`` to everyone, give them up to ``flush_s`` seconds to take what
        is queued, then close the socket and mark ``live.json`` ended."""
        if self.closed:
            return
        self.send_end(report)
        deadline = time.monotonic() + flush_s
        while self._thread is not None and not self.flushed() and time.monotonic() < deadline:
            time.sleep(0.01)
        self._shutdown(info_ended=True)

    def close(self) -> None:
        self._shutdown(info_ended=True)

    def _shutdown(self, info_ended: bool) -> None:
        if self.closed:
            return
        self.closed = True
        self._closing = True
        with self._lock:
            self._wake_locked()
        if self._thread is not None:
            self._thread.join(2.0)
        with self._lock:
            subs = list(self._subs.values())
            self._subs.clear()
            self.stats["subscribers"] = 0
        for sub in subs:
            try:
                sub.sock.close()
            except OSError:
                pass
        for closable in (self._listener, self._wake_r, self._wake_w, self._selector):
            try:
                if closable is not None:
                    closable.close()
            except OSError:
                pass
        if self.socket_path is not None:
            try:
                self.socket_path.unlink()
            except OSError:
                pass
        if info_ended and self.info_path is not None:
            try:
                self._write_info(ended=_now_text())
            except OSError:
                pass


# ------------------------------------------------------------------- both: window and bus


class TeeSink:
    """The pipe window (``--watch``) and the bus (``--serve``) at once: frames, keys, events and pieces
    go to both. A pause comes from the pipe window only (the bus has none). The pacing is the one
    changed last, by either side, and the other side is told."""

    def __init__(self, pipe: Any, bus: BusSink):
        self.pipe = pipe
        self.bus = bus
        self._last_pipe = pipe.desired_speed()
        self._last_bus = (bus.desired_speed(), bus.desired_read_speed())

    @property
    def alive(self) -> bool:
        return bool(getattr(self.pipe, "alive", False)) or self.bus.alive

    @property
    def paused(self) -> bool:
        return bool(getattr(self.pipe, "paused", False))

    def wait_if_paused(self) -> bool:
        if getattr(self.pipe, "alive", False):
            return self.pipe.wait_if_paused()
        return False

    def desired_speed(self) -> float:
        pipe_speed = self.pipe.desired_speed()
        bus_now = (self.bus.desired_speed(), self.bus.desired_read_speed())
        if pipe_speed != self._last_pipe:  # the window's +/- keys
            self._last_pipe = pipe_speed
            self.bus.set_pacing(speed=pipe_speed)
            self._last_bus = (pipe_speed, bus_now[1])
            return pipe_speed
        if bus_now != self._last_bus:  # a subscriber's
            self._last_bus = bus_now
            send = getattr(self.pipe, "send_pacing", None)
            if send is not None:
                send(bus_now[0], bus_now[1])
                self._last_pipe = self.pipe.desired_speed()  # the window now holds the bus's speed
        return self.bus.desired_speed()

    def desired_read_speed(self) -> float:
        return self.bus.desired_read_speed()

    def send_frame(self, width: int, height: int, rgb: bytes) -> None:
        self.pipe.send_frame(width, height, rgb)
        self.bus.send_frame(width, height, rgb)

    def send_keys(self, names: list[str]) -> None:
        self.pipe.send_keys(names)
        self.bus.send_keys(names)

    def send_event(self, name: str, data: dict[str, Any]) -> None:
        self.pipe.send_event(name, data)
        self.bus.send_event(name, data)

    def send_delta(self, kind: str, text: str) -> None:
        self.pipe.send_delta(kind, text)
        self.bus.send_delta(kind, text)

    def observer(self, name: str, data: dict[str, Any]) -> None:
        self.send_event(name, data)


# ----------------------------------------------------------------------------- clients


class BusClient:
    """A subscriber's end of the bus: connect, read messages, ask for a speed. Blocking reads with a
    timeout, or ``poll`` for a loop that does other things (the window)."""

    def __init__(self, socket_path: Path | str, timeout: float = 5.0):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(timeout)
        try:
            with unix_address(socket_path) as address:
                self.sock.connect(address)
        except OSError:
            self.sock.close()
            raise
        self._decoder = Decoder()
        self._ready: collections.deque[tuple[dict[str, Any], bytes]] = collections.deque()
        self.eof = False

    def fileno(self) -> int:
        return self.sock.fileno()

    def _fill(self, timeout: float | None) -> None:
        if self.eof:
            return
        self.sock.settimeout(timeout)
        try:
            data = self.sock.recv(1 << 20)
        except (socket.timeout, BlockingIOError):
            return
        except OSError:
            data = b""
        if not data:
            self.eof = True
            return
        self._ready.extend(self._decoder.feed(data))

    def poll(self, timeout: float = 0.0) -> bool:
        """True when a whole message is waiting (reading what has arrived, for up to ``timeout`` s)."""
        if self._ready:
            return True
        deadline = time.monotonic() + timeout
        while not self._ready and not self.eof:
            left = deadline - time.monotonic()
            self._fill(max(0.0, left) if left > 0 else 0.0)
            if left <= 0:
                break
        return bool(self._ready)

    def recv(self, timeout: float | None = 5.0) -> tuple[dict[str, Any], bytes] | None:
        """The next message, or None at the end of the stream. Raises ``TimeoutError`` after ``timeout``."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while not self._ready:
            if self.eof:
                return None
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                raise TimeoutError("no message from the live bus")
            self._fill(left)
        return self._ready.popleft()

    def send(self, header: dict[str, Any]) -> None:
        self.sock.settimeout(5.0)
        self.sock.sendall(encode(header))

    def send_speed(self, speed: float) -> None:
        self.send({"kind": "speed", "speed": float(speed)})

    def send_read_speed(self, read_speed: float) -> None:
        self.send({"kind": "read_speed", "read_speed": float(read_speed)})

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


# ---------------------------------------------------------------------------- discovery


class NoLiveRun(Exception):
    """There is no live run to attach to at that path (none, ended, or its process is gone)."""


@dataclass(frozen=True)
class LiveInfo:
    run_dir: Path
    socket: Path
    trial_dir: Path | None
    pid: int
    cwd: Path | None
    started: str | None


def read_live_info(run_dir: Path) -> dict[str, Any] | None:
    try:
        data = json.loads((run_dir / INFO_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _usable(run_dir: Path) -> tuple[LiveInfo | None, str]:
    data = read_live_info(run_dir)
    if data is None:
        return None, f"{run_dir} has no {INFO_NAME}: it was not started with --serve (or has not started a trial yet)"
    if data.get("ended"):
        return None, f"the run in {run_dir} has ended ({data['ended']}); open it with: python -m harness view {run_dir}"
    if not _pid_alive(data.get("pid")):
        return None, f"the run in {run_dir} is not running any more (process {data.get('pid')} is gone)"
    sock = data.get("socket")
    if not isinstance(sock, str) or not Path(sock).exists():
        return None, f"the run in {run_dir} has no live socket"
    trial = data.get("trial_dir")
    cwd = data.get("cwd")
    return LiveInfo(run_dir, Path(sock), Path(trial) if isinstance(trial, str) else None, int(data["pid"]),
                    Path(cwd) if isinstance(cwd, str) else None, data.get("started")), ""


def find_live(path: Path) -> LiveInfo:
    """The live run at ``path``: a run folder, a trial folder in one, or a folder of run folders (the
    newest live one). Raises ``NoLiveRun`` saying why there is none."""
    path = Path(path)
    if not path.is_dir():
        raise NoLiveRun(f"{path}: not a folder")
    for candidate in (path, path.parent):
        if (candidate / INFO_NAME).exists():
            info, why = _usable(candidate)
            if info is None:
                raise NoLiveRun(why)
            return info
    found: list[tuple[str, LiveInfo]] = []
    for child in path.iterdir():
        if child.is_dir() and (child / INFO_NAME).exists():
            info, _ = _usable(child)
            if info is not None:
                found.append((info.started or "", info))
    if not found:
        raise NoLiveRun(f"no live run in {path} (a run shares itself with --serve)")
    return max(found, key=lambda pair: (pair[0], str(pair[1].run_dir)))[1]
