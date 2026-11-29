"""The live watch window: messages in, a drawn surface out. No pipe and no display here.

``LiveWindow`` keeps the state of the watched run, turns the parent's messages into
updates, turns key presses into requests (pause, speed) and draws itself on any
surface. ``harness.live.child`` owns the real window and the pipe around it.
"""
from __future__ import annotations

from typing import Any, Callable

import pygame

from harness.live import protocol as P
from harness.live.render import HELP_LINES, LogScroll, Painter, frame_surface
from harness.live.state import LiveState

BAR_TEXT = "Space pause   +/- speed   PgUp/PgDn scroll thoughts   F1 help"


class LiveWindow:
    def __init__(self, send: Callable[[str, Any], None]):
        self.send = send  # tells the run what the person asked for
        self.painter = Painter()
        self.state = LiveState()
        self.show_help = False
        self.scroll = LogScroll()  # how far the thought log is scrolled back
        self._frame: tuple[int, int, bytes] | None = None
        self._game: pygame.Surface | None = None
        self.dirty = True

    # ----------------------------------------------------------- messages

    def handle_message(self, kind: str, payload: Any) -> None:
        self.dirty = True
        if kind == P.FRAME:
            self._frame = payload
        elif kind == P.EVENT:
            name, data = payload
            self.state.apply(name, data)
        elif kind == P.DELTA:
            if isinstance(payload, (tuple, list)) and len(payload) == 2:
                self.state.apply_delta(str(payload[0]), str(payload[1]))
        elif kind == P.HELLO:
            self.state.apply_hello(payload)
        elif kind == P.KEYS:
            self.state.held = list(payload)
        elif kind == P.BLOCKED:
            self.state.blocked = bool(payload)
        elif kind == P.END:
            self.state.report = str(payload or "")
            if self.state.ended is None:
                self.state.ended = "the run is over"
            self.state.paused = self.state.blocked = False
            self.state.held = []
        # anything else is a message from a newer harness: ignore it

    # --------------------------------------------------------------- keys

    def handle_key(self, key: int) -> bool:
        """React to a key. True means the person wants the window closed."""
        self.dirty = True
        if key == pygame.K_ESCAPE:
            return True
        if key == pygame.K_PAGEUP:
            self.scroll.page(1)
        elif key == pygame.K_PAGEDOWN:
            self.scroll.page(-1)
        elif key == pygame.K_UP:
            self.scroll.scroll(3)
        elif key == pygame.K_DOWN:
            self.scroll.scroll(-3)
        elif key == pygame.K_HOME:
            self.scroll.to_top()
        elif key == pygame.K_END:
            self.scroll.to_bottom()
        elif key == pygame.K_F1:
            self.show_help = not self.show_help
        elif key == pygame.K_SPACE and self.state.ended is None:
            self.state.paused = not self.state.paused
            if not self.state.paused:
                self.state.blocked = False
            self.send(P.PAUSE, self.state.paused)
        elif key in (pygame.K_PLUS, pygame.K_EQUALS, pygame.K_KP_PLUS, pygame.K_MINUS, pygame.K_KP_MINUS):
            direction = 1 if key in (pygame.K_PLUS, pygame.K_EQUALS, pygame.K_KP_PLUS) else -1
            self.state.speed = P.next_speed(self.state.speed if self.state.speed is not None else 2.0, direction)
            self.send(P.SPEED, self.state.speed)
        return False

    def handle_wheel(self, dy: int) -> None:
        """The mouse wheel: ``dy`` notches up (positive) scroll back, three lines a notch."""
        self.dirty = True
        self.scroll.scroll(3 * dy)

    # ------------------------------------------------------------ drawing

    def draw(self, surface: pygame.Surface, now: float | None = None) -> None:
        if self._frame is not None:
            self._game = frame_surface(*self._frame)
            self._frame = None
        self.state.tick(now)
        self.painter.draw(
            surface,
            self.state,
            self._game,
            now=now,
            bar=BAR_TEXT,
            help_lines=HELP_LINES if self.show_help else None,
            scroll=self.scroll,
        )
        self.dirty = False
