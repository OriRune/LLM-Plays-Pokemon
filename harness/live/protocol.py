"""The messages between the run (parent process) and the watch window (child process).

Every message is a ``(kind, payload)`` tuple, pickled to bytes with ``encode`` so the
data is frozen at the moment it is sent. Both ends are our own code, so pickle is fine.

Parent to window:

- ``hello``  dict: model, preset, scenario, trials, speed, stream (replies arrive as deltas), context_window
  (the model server's context size in tokens, or None)
- ``frame``  (width, height, rgb bytes)
- ``event``  (name, data): one of the loop's observer events, see ``harness.core.loop.Observer``
- ``delta``  (kind, text): a piece of the reply the model is writing, ``kind`` ``"thinking"`` or
  ``"text"`` (the model client's ``on_delta``). Only with ``model.stream``. Pieces queued
  behind each other are merged before they are sent, so a window that draws slower than the
  model writes just gets longer pieces.
- ``keys``   list of button names held right now
- ``blocked`` bool: the run is stopped at a step because the window asked for a pause
- ``end``    str: the run's final report
- ``pacing`` dict: speed, read_speed (another watcher changed the pacing: see ``harness.live.bus``)

Window to parent:

- ``ready`` / ``failed`` (str): the window opened, or why it could not
- ``pause`` bool, ``speed`` float: what the person asked for. ``pause`` stops the bridge at its next
  step; the window no longer sends it (since WP8.7 Space pauses the turn loop through the trial's
  operator folder, so the game can still be played by hand while paused), but the run still obeys it
- ``quit``: the window is closing
- ``seen_end``: the window has drawn the final report (the run may now shut it down)
"""
from __future__ import annotations

import pickle
from typing import Any

# parent -> window
HELLO, FRAME, EVENT, KEYS, BLOCKED, END = "hello", "frame", "event", "keys", "blocked", "end"
DELTA = "delta"
PACING = "pacing"
# window -> parent
READY, FAILED, PAUSE, SPEED, QUIT, SEEN_END = "ready", "failed", "pause", "speed", "quit", "seen_end"

#: Speeds the +/- keys step through, in game seconds per real second. 0 is "as fast as possible".
SPEEDS: tuple[float, ...] = (0.5, 1.0, 2.0, 4.0, 8.0, 16.0, 0.0)

Message = tuple[str, Any]


def encode(kind: str, payload: Any = None) -> bytes:
    return pickle.dumps((kind, payload), protocol=pickle.HIGHEST_PROTOCOL)


def decode(blob: bytes) -> Message:
    kind, payload = pickle.loads(blob)
    return kind, payload


def _rank(speed: float) -> float:
    return 1e9 if speed <= 0 else speed  # 0 means unlimited: the fastest


def next_speed(current: float, direction: int) -> float:
    """The speed one step faster (``direction`` +1) or slower (-1) than ``current``.
    A speed that is not in ``SPEEDS`` counts as the nearest listed one."""
    nearest = min(range(len(SPEEDS)), key=lambda i: abs(_rank(SPEEDS[i]) - _rank(current)))
    return SPEEDS[max(0, min(len(SPEEDS) - 1, nearest + direction))]


def speed_label(speed: float) -> str:
    return "max" if speed <= 0 else f"x{speed:g}"
