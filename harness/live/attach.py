"""Today's watch window, attached to a live run's bus (``python -m harness watch RUN_OR_TRIAL_DIR``).

The window is a subscriber like any other (``harness.live.bus``): it gets the replay buffer first, so it
opens on the turns already played (up to the bus's ``replay_turns``), then the live stream. Closing it
leaves the run going; it can be opened again at any time. Its operator keys (Space, N, F2, G, H, C, T,
F5, Ctrl+Q ...) write the operator queue of the trial it watches, exactly as the ``--watch`` window's
do; the only thing it sends on the bus is a speed (+ and -).

``BusLink`` turns bus messages into the window's ``protocol`` messages, so ``harness.live.child``'s
``window_loop`` and ``LiveWindow`` work unchanged. When the run ends the window keeps showing the end
until it is closed; when the run's process goes away without saying so, the band says that.
"""
from __future__ import annotations

import os
import sys
from typing import Any, Callable

from harness.live import protocol as P
from harness.live.bus import BusClient, LiveInfo

GONE_REPORT = "The live run went away: its process ended or closed the bus without a report. Its trial folder holds what was played."
BATCH = 300  # messages handed to the window before it draws again, however fast they come


class BusLink:
    """A bus subscription as the window's link (``poll``, ``recv``, ``send``)."""

    def __init__(self, client: BusClient, info: LiveInfo | None = None, say: Callable[[str], None] | None = None):
        self.client = client
        self.info = info
        self.say = say or (lambda text: print(text, file=sys.stderr, flush=True))
        self.welcome: dict[str, Any] | None = None
        self.ended = False  # the run's ``end`` arrived
        self._gone = False  # the stream ended (``end`` or not); nothing more will come
        self._pending: tuple[str, Any] | None = None
        self._batch = 0
        self.replayed = False  # ``replay_done`` has arrived: what follows is live

    def _translate(self, header: dict[str, Any], blob: bytes) -> tuple[str, Any] | None:
        kind = header.get("kind")
        if kind == "event":
            name, data = str(header.get("name")), header.get("data")
            data = data if isinstance(data, dict) else {}
            if name == "trial_start":
                data = self._absolute_operator_dir(data)
            return P.EVENT, (name, data)
        if kind == "frame":
            return P.FRAME, (int(header.get("width") or 0), int(header.get("height") or 0), blob)
        if kind == "delta":
            return P.DELTA, (str(header.get("part")), str(header.get("text") or ""))
        if kind == "hello":
            return P.HELLO, header.get("data") if isinstance(header.get("data"), dict) else {}
        if kind == "keys":
            return P.KEYS, list(header.get("keys") or [])
        if kind == "blocked":
            return P.BLOCKED, bool(header.get("blocked"))
        if kind == "pacing":
            return P.PACING, {"speed": header.get("speed"), "read_speed": header.get("read_speed")}
        if kind == "end":
            self.ended = True
            return P.END, str(header.get("report") or "")
        if kind == "welcome":
            self.welcome = header
        elif kind == "replay_done":
            self.replayed = True
        return None  # bus bookkeeping, or a kind from a newer harness

    def _absolute_operator_dir(self, data: dict[str, Any]) -> dict[str, Any]:
        """The run may name its operator folder relative to its own working folder: make it reachable
        from this process's."""
        folder = data.get("operator_dir")
        if isinstance(folder, str) and not os.path.isabs(folder) and self.info is not None and self.info.cwd is not None:
            return {**data, "operator_dir": str(self.info.cwd / folder)}
        return data

    def poll(self) -> bool:
        if self._pending is not None:
            return True
        if self._batch >= BATCH:
            self._batch = 0
            return False  # let the window draw
        while not self._gone:
            if not self.client.poll(0.0):
                if self.client.eof:
                    self._gone = True
                    if not self.ended:
                        self._pending = (P.END, GONE_REPORT)
                        self.ended = True
                        return True
                self._batch = 0
                return False
            got = self.client.recv(timeout=0.0)
            if got is None:
                continue
            message = self._translate(*got)
            if message is not None:
                self._pending = message
                self._batch += 1
                return True
        self._batch = 0
        return False

    def recv(self) -> tuple[str, Any]:
        if self._pending is None and not self.poll():
            raise EOFError("nothing waiting")
        message, self._pending = self._pending, None
        assert message is not None
        return message

    def send(self, kind: str, payload: Any) -> None:
        if kind == P.SPEED:
            try:
                self.client.send_speed(float(payload))
            except (OSError, ValueError, TypeError):
                pass
        elif kind == P.FAILED:
            self.say(f"watch: the window could not open: {payload}")
        # READY, SEEN_END, QUIT and PAUSE stay here: the run never waits for this window

    def close(self) -> None:
        self.client.close()


def attach_window(info: LiveInfo, *, say: Callable[[str], None] | None = None) -> int:
    """Open the window on the live run ``info`` describes and run it until it is closed. Returns 0, or 2
    when the bus cannot be reached or the window cannot open."""
    say = say or (lambda text: print(text, file=sys.stderr, flush=True))
    try:
        client = BusClient(info.socket)
    except OSError as exc:
        say(f"error: could not connect to the live run in {info.run_dir} ({exc})")
        return 2
    link = BusLink(client, info, say)
    opened: list[bool] = []
    original_send = link.send

    def send(kind: str, payload: Any) -> None:
        if kind == P.READY:
            opened.append(True)
        elif kind == P.FAILED:
            opened.append(False)
        original_send(kind, payload)

    link.send = send  # type: ignore[method-assign]

    windows: list[Any] = []

    def setup(window: Any) -> None:
        window.attached = True
        windows.append(window)

    from harness.live.child import window_loop

    try:
        window_loop(link, title=f"LLM plays Pokémon: {info.run_dir.name}", setup=setup)
    except KeyboardInterrupt:  # Ctrl-C in this terminal closes the window, as closing it would
        if windows:
            windows[0].on_close()
    finally:
        link.close()
    if opened and not opened[0]:
        return 2
    say("The window is closed; the run goes on." if not link.ended else "The window is closed.")
    return 0
