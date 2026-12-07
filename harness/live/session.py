"""The run's side of watching: spawn the window, feed it frames and events, take its commands.

The window is a separate process, so it stays responsive during a model call and can
never stall or crash the run. Two small threads in this process only move bytes through
the pipe (one writes, one reads); neither touches the emulator. If the window is closed
or dies, ``PipeSink.alive`` turns False, the run says so once and carries on unwatched.
"""
from __future__ import annotations

import collections
import multiprocessing
import os
import sys
import threading
import time
from typing import Any, Callable

from harness.live import protocol as P


class PipeSink:
    """Frames, keys and events out to a window; pause and speed requests back in.

    Satisfies the sink interface of ``harness.emu.watched.WatchedBridge`` and is also
    the loop's observer (``sink.observer``). Sending never blocks the caller: messages
    go on a queue and a thread writes them, newer frames replacing older ones that have
    not been sent yet.
    """

    def __init__(self, conn: Any, *, speed: float = 2.0, warn: Callable[[str], None] | None = None):
        self._conn = conn
        self._warn = warn or (lambda text: print(text, file=sys.stderr, flush=True))
        self._queue: collections.deque[tuple[str, bytes]] = collections.deque()
        self._cv = threading.Condition()
        self._closing = False
        self._warned = False
        self._speed = speed
        self._running = threading.Event()  # set while the run may go on; cleared by a pause
        self._running.set()
        self.alive = True
        self.end_seen = threading.Event()  # the window has drawn the final report
        self._threads = [
            threading.Thread(target=self._write_loop, name="watch-writer", daemon=True),
            threading.Thread(target=self._read_loop, name="watch-reader", daemon=True),
        ]
        for thread in self._threads:
            thread.start()

    # ------------------------------------------------------------ sending

    def _put(self, kind: str, payload: Any = None, *, replace: bool = False) -> None:
        if not self.alive:
            return
        blob = P.encode(kind, payload)
        with self._cv:
            if replace and self._queue and self._queue[-1][0] == kind:
                self._queue[-1] = (kind, blob)
            else:
                self._queue.append((kind, blob))
            self._cv.notify()

    def send_hello(self, hello: dict[str, Any]) -> None:
        self._put(P.HELLO, hello)

    def send_frame(self, width: int, height: int, rgb: bytes) -> None:
        self._put(P.FRAME, (width, height, rgb), replace=True)

    def send_keys(self, names: list[str]) -> None:
        self._put(P.KEYS, list(names))

    def send_event(self, name: str, data: dict[str, Any]) -> None:
        self._put(P.EVENT, (name, data))

    def send_delta(self, kind: str, text: str) -> None:
        """A piece of the reply the model is writing. A piece that finds another of the same
        kind still waiting in the queue is joined to it, so a slow window never falls behind."""
        if not self.alive or not text:
            return
        with self._cv:
            if self._queue and self._queue[-1][0] == P.DELTA:
                _, last = P.decode(self._queue[-1][1])
                if last[0] == kind:
                    self._queue[-1] = (P.DELTA, P.encode(P.DELTA, (kind, last[1] + text)))
                    self._cv.notify()
                    return
            self._queue.append((P.DELTA, P.encode(P.DELTA, (kind, text))))
            self._cv.notify()

    def send_end(self, report: str) -> None:
        self._put(P.END, report)

    def send_pacing(self, speed: float, read_speed: float) -> None:
        """Another watcher (a bus subscriber, ``harness.live.bus.TeeSink``) changed the pacing: the window
        shows the new speed. The run already uses it."""
        self._speed = float(speed)
        self._put(P.PACING, {"speed": float(speed), "read_speed": float(read_speed)})

    def observer(self, name: str, data: dict[str, Any]) -> None:
        """The loop's observer (``run_scenario(observer=...)``): forward every event."""
        self.send_event(name, data)

    def _write_loop(self) -> None:
        while True:
            with self._cv:
                while not self._queue and not self._closing:
                    self._cv.wait()
                if not self._queue:
                    return
                _, blob = self._queue.popleft()
            try:
                self._conn.send_bytes(blob)
            except (OSError, ValueError, EOFError):
                self._die("The watch window stopped answering; the run goes on without it.")
                return

    # ---------------------------------------------------------- receiving

    def _read_loop(self) -> None:
        while True:
            try:
                kind, payload = P.decode(self._conn.recv_bytes())
            except (OSError, ValueError, EOFError):
                self._die("The watch window went away; the run goes on without it.")
                return
            if kind == P.PAUSE:
                (self._running.clear if payload else self._running.set)()
            elif kind == P.SPEED:
                self._speed = float(payload)
            elif kind == P.SEEN_END:
                self.end_seen.set()
            elif kind == P.QUIT:
                self._die("The watch window was closed; the run goes on without it.")
                return

    def _die(self, message: str) -> None:
        with self._cv:
            was_alive, self.alive = self.alive, False
            self._queue.clear()
            self._cv.notify_all()
        self._running.set()  # a run waiting at a pause must not wait for a window that is gone
        if was_alive and not self._closing and not self._warned:
            self._warned = True
            self._warn(message)

    # ------------------------------------------------- what the bridge asks

    def desired_speed(self) -> float:
        return self._speed

    @property
    def paused(self) -> bool:
        return not self._running.is_set()

    def wait_if_paused(self) -> bool:
        """Block while the person has paused the run. True if it had to wait."""
        if self._running.is_set():
            return False
        self._put(P.BLOCKED, True)
        self._running.wait()
        self._put(P.BLOCKED, False)
        return True

    # ------------------------------------------------------------ closing

    def close(self, flush_s: float = 1.0) -> None:
        """Send what is queued (for up to ``flush_s`` seconds), then stop the threads."""
        deadline = time.monotonic() + flush_s
        while self.alive and self._queue and time.monotonic() < deadline:
            time.sleep(0.01)
        with self._cv:
            self._closing = True
            self._cv.notify_all()
        self.alive = False
        self._running.set()


class WatchSession:
    """A running window plus the sink that feeds it."""

    def __init__(self, process: Any, conn: Any, sink: PipeSink):
        self.process = process
        self.conn = conn
        self.sink = sink

    @property
    def observer(self) -> Callable[[str, dict[str, Any]], None]:
        return self.sink.observer

    @property
    def speed(self) -> float:
        return self.sink.desired_speed()

    @property
    def on_delta(self) -> Callable[[str, str], None]:
        """For ``ModelClient.on_delta``: the reply as the model writes it."""
        return self.sink.send_delta

    def finish(self, report: str = "", wait: bool = False) -> None:
        """The run is over. Show the report; with ``wait``, keep the window up until the
        person closes it. Then shut everything down."""
        self.sink.send_end(report)
        if self.sink.alive:
            self.sink.end_seen.wait(2.0)  # let it draw the last picture before it is shut down
        if wait and self.sink.alive:
            try:
                self.process.join()
            except KeyboardInterrupt:
                pass
        self.close()

    def close(self) -> None:
        self.sink.close()
        try:
            if self.process.is_alive():
                self.process.terminate()
            self.process.join(2)
        except Exception:
            pass
        try:
            self.conn.close()
        except Exception:
            pass


def display_available() -> bool:
    """A cheap check that a window can plausibly open. The window process reports the
    real answer; this only avoids starting it where there is plainly no display."""
    if sys.platform != "linux":
        return True
    return bool(os.environ.get("SDL_VIDEODRIVER") or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def open_session(
    hello: dict[str, Any],
    *,
    speed: float = 2.0,
    warn: Callable[[str], None] | None = None,
    timeout_s: float = 30.0,
) -> WatchSession | None:
    """Start the window process and wait for it to open. Returns None, after telling
    ``warn`` why, when there is no display or the window could not open."""
    warn = warn or (lambda text: print(text, file=sys.stderr, flush=True))
    if not display_available():
        warn("--watch: no display found (DISPLAY is not set), so the run is not watched.")
        return None
    from harness.live.child import window_main

    ctx = multiprocessing.get_context("spawn")  # pygame and the emulator are not fork-safe
    parent_conn, child_conn = ctx.Pipe(duplex=True)
    process = ctx.Process(target=window_main, args=(child_conn,), name="watch-window", daemon=True)
    process.start()
    child_conn.close()
    deadline = time.monotonic() + timeout_s
    problem = "the window did not open in time"
    while time.monotonic() < deadline:
        if parent_conn.poll(0.1):
            try:
                kind, payload = P.decode(parent_conn.recv_bytes())
            except (EOFError, OSError):
                problem = "the window process ended before it opened"
                break
            if kind == P.READY:
                sink = PipeSink(parent_conn, speed=speed, warn=warn)
                sink.send_hello({**hello, "speed": speed})
                return WatchSession(process, parent_conn, sink)
            if kind == P.FAILED:
                problem = str(payload)
                break
        elif not process.is_alive():
            problem = "the window process ended before it opened"
            break
    warn(f"--watch: {problem}, so the run is not watched.")
    try:
        process.terminate()
        process.join(2)
    except Exception:
        pass
    return None
