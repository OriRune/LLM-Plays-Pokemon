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

Reading pauses (WP8.8). ``text_box(event)`` takes the loop's ``text_box`` observer event (see
``harness.core.loop.Observer``). When a finished box is about to be advanced by the model or by
auto-advance (``advance`` True, ``by`` ``model`` or ``auto``), it holds the picture for a reading
time before returning, and the press goes out after it: the newest frame is sent first, then the
wrapper sleeps. Not for a person's own press (``by`` ``operator``), a box going by on its own, or
the screen an act ended on. The time is ``reading_seconds``: the box's characters (without a
line it repeats from the box before, when it scrolled on) at ``read_speed`` characters a second,
at least ``READ_MIN_S`` and at most ``READ_MAX_S``, scaled by the speed the person chose: whole at
x2 (``READ_FULL_SPEED``, the default) and slower, shorter in proportion above it (x4 half, x16 an
eighth), none at "max" (speed 0). The speed is asked again while holding, so + and - act at once.
A hold ends early when nobody watches any more (``alive`` False) or ``should_stop()`` says the run
is stopping. ``read_speed`` 0 (the constructor's default) turns holds off. Like the pacing sleep,
a hold is between frames and changes nothing in the emulator. A sink with ``desired_read_speed()``
(the live bus, whose subscribers may change it) gives the reading speed in place of ``read_speed``.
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
DEFAULT_READ_SPEED = 25.0  # characters a second a viewer reads a text box at (run --watch-read-speed)
READ_MIN_S = 0.8  # the shortest hold on a box, at full scale
READ_MAX_S = 4.0  # the longest
READ_FULL_SPEED = 2.0  # game speeds up to this get the whole reading time; faster ones less, in proportion
HOLD_SLICE_S = 0.05  # a hold sleeps in slices this long, looking again at the window and the stop flag


def reading_seconds(chars: int, read_speed: float, speed: float) -> float:
    """How long to hold a box of ``chars`` characters for a viewer reading ``read_speed`` characters a
    second, at game ``speed`` (0: as fast as possible, no hold)."""
    if read_speed <= 0 or chars <= 0 or speed <= 0:
        return 0.0
    base = min(READ_MAX_S, max(READ_MIN_S, chars / read_speed))
    return base * min(1.0, READ_FULL_SPEED / speed)


def unread_chars(previous: str | None, text: str) -> int:
    """The characters of ``text`` a viewer has not read yet: a box that scrolled on from ``previous``
    starts with that box's last line, which is not counted. Line breaks are not counted."""
    lines = text.split("\n")
    if previous and len(lines) > 1 and lines[0] == previous.split("\n")[-1]:
        lines = lines[1:]
    return sum(len(line) for line in lines)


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
        read_speed: float = 0.0,
        should_stop: Callable[[], bool] | None = None,
    ):
        if speed < 0:
            raise ValueError(f"speed must be 0 (unlimited) or positive, got {speed!r}")
        if read_speed < 0:
            raise ValueError(f"read_speed must be 0 (no reading pauses) or positive, got {read_speed!r}")
        self.read_speed = read_speed
        self.should_stop = should_stop
        self.inner = inner
        self.sink = sink
        self.speed = speed
        self._clock = clock
        self._sleep = sleep
        self._next_due: float | None = None  # wall time the next frame is due, when paced
        self._since_sent = 0  # frames stepped since the last frame sent (paced sending)
        self._last_sent_at = -1e9  # wall time of the last frame sent (unpaced sending)
        self._unsent = False  # the newest frame has not been sent
        self._last_box: str | None = None  # the last text box the loop reported, to see a box scroll on
        self.held_s = 0.0  # reading pauses so far, in seconds (for tests and the curious)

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

    def _read_speed(self) -> float:
        wanted = getattr(self.sink, "desired_read_speed", None)
        if wanted is not None:
            value = wanted()
            if value is not None:
                return value
        return self.read_speed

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

    # ------------------------------------------------------------ reading pauses

    def text_box(self, event: dict[str, Any]) -> float:
        """The loop's ``text_box`` event: hold for reading when a finished box is about to be
        advanced by the model or by auto-advance (see the module docstring). Returns the seconds held."""
        text = str(event.get("text") or "")
        previous = None if event.get("new") else self._last_box
        self._last_box = text
        if not event.get("advance") or event.get("by") not in ("model", "auto"):
            return 0.0
        return self.hold_for_reading(unread_chars(previous, text))

    def _stopping(self) -> bool:
        if self.should_stop is None:
            return False
        try:
            return bool(self.should_stop())
        except Exception:
            return False

    def hold_for_reading(self, chars: int) -> float:
        """Show the newest frame and wait a reading time for ``chars`` characters; returns the seconds
        waited. Nothing is held while nobody watches, the run is stopping, or ``read_speed`` is 0."""
        if self._read_speed() <= 0 or chars <= 0 or not self._watching() or self._stopping():
            return 0.0
        self._flush()
        start = self._clock()
        while self._watching() and not self._stopping():
            left = reading_seconds(chars, self._read_speed(), self._speed()) - (self._clock() - start)
            if left < 0.001:  # done (a sliver left over from rounding is not worth a sleep)
                break
            self._sleep(min(left, HOLD_SLICE_S))
        self._next_due = None  # the game goes on paced from now, not racing to catch up
        held = max(0.0, self._clock() - start)
        self.held_s += held
        return held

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
