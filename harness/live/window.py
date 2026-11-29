"""The live watch window: messages in, a drawn surface out. No pipe and no display here.

``LiveWindow`` keeps the state of the watched run, turns the parent's messages into
updates, turns key presses and the mouse into requests (pause, speed) and scrolling, and
draws itself on any surface. ``harness.live.child`` owns the real window and the pipe around it.

F5 asks for a save without going through the pipe: it writes ``save.txt`` into the
trial's operator folder, which the ``trial_start`` event names (``operator_dir``), and
the loop's ``checkpoint`` event then turns "save requested" into "saved at turn N".
"""
from __future__ import annotations

from typing import Any, Callable

import pygame

from harness.live import protocol as P
from harness.live.render import HELP_LINES, LogScroll, Painter, ViewState, frame_surface
from harness.live.state import LiveState

BAR_TEXTS = (
    "Space pause   +/- speed   F5 save   Tab detail view   F11 full screen   wheel scroll   F1 help",
    "Space pause  +/- speed  F5 save  Tab detail  F11 full  F1 help",
    "F5 save  Tab detail  F1 help",
)
BAR_TEXT = BAR_TEXTS[0]
DETAIL_BAR_TEXTS = (
    "Tab back   wheel or PgUp/PgDn scroll the column under the pointer   [ ] column   F11 full screen   Space pause   F5 save   F1 help",
    "Tab back   wheel scroll   [ ] column   F11 full   Space pause   F5 save   F1 help",
    "Tab back   wheel scroll   F1 help",
)
WHEEL_LINES = 3  # lines a notch of the mouse wheel scrolls


class LiveWindow:
    def __init__(self, send: Callable[[str, Any], None]):
        self.send = send  # tells the run what the person asked for
        self.painter = Painter()
        self.state = LiveState()
        self.show_help = False
        self.view = ViewState()  # which view is showing, and how far each panel is scrolled
        self._frame: tuple[int, int, bytes] | None = None
        self._game: pygame.Surface | None = None
        self.dirty = True

    @property
    def scroll(self) -> LogScroll:
        """How far the thought log is scrolled back."""
        return self.view.scroll_of("log")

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
        target = self.view.scroll_of(self.view.target)
        if key == pygame.K_ESCAPE:
            return True
        if key == pygame.K_TAB:
            self.view.detail = not self.view.detail
        elif key == pygame.K_LEFTBRACKET and self.view.detail:
            self.view.cycle_focus(-1)
        elif key == pygame.K_RIGHTBRACKET and self.view.detail:
            self.view.cycle_focus(1)
        elif key == pygame.K_PAGEUP:
            target.page(1)
        elif key == pygame.K_PAGEDOWN:
            target.page(-1)
        elif key == pygame.K_UP:
            target.scroll(WHEEL_LINES)
        elif key == pygame.K_DOWN:
            target.scroll(-WHEEL_LINES)
        elif key == pygame.K_HOME:
            target.to_top()
        elif key == pygame.K_END:
            target.to_bottom()
        elif key == pygame.K_F1:
            self.show_help = not self.show_help
        elif key == pygame.K_F5:
            self.state.request_save()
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

    # -------------------------------------------------------------- mouse

    def handle_wheel(self, dy: int, pos: tuple[int, int] | None = None) -> None:
        """The mouse wheel: ``dy`` notches up (positive) scroll back, three lines a notch. It scrolls the
        panel under the pointer at ``pos``; with no position, or none under it, the thought log (or the
        chosen column in the detail view)."""
        self.dirty = True
        name = self.painter.panel_at(pos) if pos is not None else None
        if name is None or (name in self.view.scrolls and name.startswith("d_") != self.view.detail):
            name = self.view.target
        self.view.scroll_of(name).scroll(WHEEL_LINES * dy)

    def handle_motion(self, pos: tuple[int, int]) -> None:
        """The pointer moved: in the detail view the column under it is the one PgUp/PgDn scroll."""
        name = self.painter.panel_at(pos)
        if self.view.detail and name in ("d_sees", "d_memory", "d_turns") and name != self.view.focus:
            self.view.focus = name
            self.dirty = True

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
            bar=DETAIL_BAR_TEXTS if self.view.detail else BAR_TEXTS,
            help_lines=HELP_LINES if self.show_help else None,
            view=self.view,
        )
        self.dirty = False
