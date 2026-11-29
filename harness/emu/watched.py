"""A bridge wrapper that lets a person watch: frames go to a sink, paced to a chosen speed.

``WatchedBridge(inner, sink, speed)`` satisfies the ``Bridge`` protocol and delegates
everything to ``inner``. It changes only two things:

- ``step`` runs the inner core one frame at a time, sends the frames to the sink
  (never more than about 60 a second) and sleeps so that the game runs at ``speed``
  times real time (59.7275 frames per second is 1.0; 0 means no pacing).
- ``press`` is ``MgbaBridge.press`` spelled out, call for call: set the key, step the
  hold frames, release, step the release frames.

The sleep is the one wall-clock wait the harness allows itself (AGENTS.md rule 5). It
is safe because it changes nothing in the emulator: the core sees the same keys and
the same number of frames in the same order, with or without this wrapper
(tests/test_watched_bridge.py runs a trial both ways and compares the end state).

The sink is anything with these members; all but ``send_frame`` are optional:

- ``send_frame(width, height, rgb_bytes)``
- ``send_keys(names)``: the buttons held now, as strings
- ``alive``: False once nobody is watching; the wrapper then stops pacing and sending
- ``desired_speed()``: the speed to use now (the person may change it); else ``speed``
- ``wait_if_paused()``: blocks while the person has paused the run; returns True if it blocked

A sink must never raise into the run; if the watcher goes away it sets ``alive`` False.
"""
from __future__ import annotations

import math
import time
from typing import Any, Callable, Protocol, Sequence

from PIL import Image

from harness.core.interfaces import Button

GBA_FRAME_RATE = 16_777_216 / 280_896  # 59.7275 Hz
MAX_SENT_FPS = 62.0  # frames sent to the window per second, at most (a little above 60)
DEFAULT_HOLD_FRAMES = 12  # the same defaults as MgbaBridge.press
DEFAULT_RELEASE_FRAMES = 12
_RESYNC_S = 0.1  # behind schedule by more than this: start the schedule again instead of racing to catch up


class FrameSink(Protocol):
    def send_frame(self, width: int, height: int, rgb: bytes) -> None: ...


class WatchedBridge:
    def __init__(
        self,
        inner: Any,
        sink: FrameSink,
        speed: float = 2.0,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if speed < 0:
            raise ValueError(f"speed must be 0 (unlimited) or positive, got {speed!r}")
        self.inner = inner
        self.sink = sink
        self.speed = speed
        self._clock = clock
        self._sleep = sleep
        self._next_due: float | None = None  # wall time the next frame is due, when paced
        self._since_sent = 0  # frames stepped since the last frame sent (paced sending)
        self._last_sent_at = -1e9  # wall time of the last frame sent (unpaced sending)
        self._unsent = False  # the newest frame has not been sent

    # ------------------------------------------------------------------ helpers

    def _watching(self) -> bool:
        return getattr(self.sink, "alive", True)

    def _speed(self) -> float:
        wanted = getattr(self.sink, "desired_speed", None)
        if wanted is not None:
            value = wanted()
            if value is not None:
                return value
        return self.speed

    def _send(self) -> None:
        image = self.inner.frame()
        self.sink.send_frame(image.width, image.height, image.tobytes())
        self._unsent = False
        self._since_sent = 0
        self._last_sent_at = self._clock()

    def _flush(self) -> None:
        """Send the newest frame if it was skipped by the rate limit."""
        if self._unsent and self._watching():
            self._send()

    def _gate(self, speed: float) -> None:
        """Before each frame: wait out a pause, then wait until the frame is due."""
        waiter = getattr(self.sink, "wait_if_paused", None)
        if waiter is not None and waiter():
            self._next_due = None
        if speed <= 0:
            self._next_due = None
            return
        now = self._clock()
        if self._next_due is None or self._next_due < now - _RESYNC_S:
            self._next_due = now
        delay = self._next_due - now
        if delay > 0:
            self._sleep(delay)
        self._next_due += 1.0 / (GBA_FRAME_RATE * speed)

    def _after_frame(self, speed: float) -> None:
        self._since_sent += 1
        if speed > 0:
            due = self._since_sent >= max(1, math.ceil(GBA_FRAME_RATE * speed / MAX_SENT_FPS))
        else:
            due = self._clock() - self._last_sent_at >= 1.0 / MAX_SENT_FPS
        if due:
            self._send()
        else:
            self._unsent = True

    # ------------------------------------------------------------------ Bridge

    def step(self, frames: int = 1) -> None:
        if not isinstance(frames, int) or frames < 0:
            raise ValueError(f"frames must be a non-negative int, got {frames!r}")
        if not self._watching():
            self.inner.step(frames)
            self._unsent = False
            return
        for done in range(frames):
            if not self._watching():  # the window went away mid-step: finish at full speed
                self.inner.step(frames - done)
                self._unsent = False
                return
            speed = self._speed()
            self._gate(speed)
            self.inner.step(1)
            self._after_frame(speed)

    def set_keys(self, buttons: Sequence[Button]) -> None:
        self.inner.set_keys(buttons)
        sender = getattr(self.sink, "send_keys", None)
        if sender is not None and self._watching():
            sender([Button(b).value for b in buttons])

    def press(self, button: Button, hold_frames: int = DEFAULT_HOLD_FRAMES,
              release_frames: int = DEFAULT_RELEASE_FRAMES) -> None:
        if not isinstance(hold_frames, int) or hold_frames < 1:
            raise ValueError(f"hold_frames must be an int >= 1, got {hold_frames!r}")
        if not isinstance(release_frames, int) or release_frames < 0:
            raise ValueError(f"release_frames must be an int >= 0, got {release_frames!r}")
        self.set_keys([button])
        self.step(hold_frames)
        self.set_keys([])
        self.step(release_frames)

    def frame(self) -> Image.Image:
        image = self.inner.frame()
        if self._unsent and self._watching():  # the person sees what the model is shown
            self.sink.send_frame(image.width, image.height, image.tobytes())
            self._unsent = False
            self._since_sent = 0
            self._last_sent_at = self._clock()
        return image

    def load_state(self, path) -> None:
        self.inner.load_state(path)
        self._after_load()

    def load_state_bytes(self, data: bytes) -> None:
        self.inner.load_state_bytes(data)
        self._after_load()

    def _after_load(self) -> None:
        self._next_due = None
        if self._watching():
            self._send()

    # The rest of the Bridge protocol is the inner bridge's, written out so that
    # isinstance(watched, Bridge) holds (a runtime protocol check does not see __getattr__).

    def read8(self, address: int) -> int:
        return self.inner.read8(address)

    def read16(self, address: int) -> int:
        return self.inner.read16(address)

    def read32(self, address: int) -> int:
        return self.inner.read32(address)

    def read_range(self, address: int, length: int) -> bytes:
        return self.inner.read_range(address, length)

    def write_range(self, address: int, data: bytes) -> None:
        self.inner.write_range(address, data)

    def frame_count(self) -> int:
        return self.inner.frame_count()

    def save_state(self, path) -> None:
        self.inner.save_state(path)

    def state_bytes(self) -> bytes:
        return self.inner.state_bytes()

    def game_code(self) -> str:
        return self.inner.game_code()

    def rom_revision(self) -> int:
        return self.inner.rom_revision()

    def rom_sha1(self) -> str:
        return self.inner.rom_sha1()

    def core_version(self) -> str:
        return self.inner.core_version()

    def __getattr__(self, name: str) -> Any:
        # Anything else the inner bridge offers (held_keys, reset, ...).
        # Everything else (reads, frame_count, save_state, identity, reset, ...) is the inner bridge's.
        if name == "inner":  # not set yet: avoid recursing while the object is being built
            raise AttributeError(name)
        return getattr(self.inner, name)
