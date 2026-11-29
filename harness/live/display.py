"""The real window's size and full-screen state, shared by the live window and the viewer.

The window opens at ``WINDOW_SIZE`` and can be resized and maximised with the mouse; F11
switches to full screen and back. It is kept at least ``MIN_SIZE``. Everything is drawn from
the size of the surface the display hands out, so nothing else needs to know.
"""
from __future__ import annotations

import os

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame  # noqa: E402

from harness.live.render import MIN_SIZE, WINDOW_SIZE  # noqa: E402

RESIZE_EVENTS = tuple(getattr(pygame, name) for name in ("VIDEORESIZE", "WINDOWRESIZED", "WINDOWSIZECHANGED") if hasattr(pygame, name))


class Display:
    def __init__(self, caption: str = "", size: tuple[int, int] = WINDOW_SIZE):
        pygame.display.init()
        self.fullscreen = False
        self.windowed = (max(size[0], MIN_SIZE[0]), max(size[1], MIN_SIZE[1]))
        pygame.display.set_mode(self.windowed, pygame.RESIZABLE)
        if caption:
            pygame.display.set_caption(caption)

    @property
    def surface(self) -> pygame.Surface:
        """The window's surface as it is now (it changes when the window is resized)."""
        return pygame.display.get_surface()

    def toggle_fullscreen(self) -> None:
        if not self.fullscreen:
            self.windowed = self.surface.get_size()
            sizes = pygame.display.get_desktop_sizes()
            pygame.display.set_mode(sizes[0] if sizes else self.windowed, pygame.FULLSCREEN)
        else:
            pygame.display.set_mode(self.windowed, pygame.RESIZABLE)
            if self.surface.get_size() != self.windowed:  # SDL can keep the full-screen size on the first call
                pygame.display.set_mode(self.windowed, pygame.RESIZABLE)
        self.fullscreen = not self.fullscreen

    def resized(self) -> None:
        """The window was resized: keep it from getting smaller than ``MIN_SIZE`` and remember its size."""
        if self.fullscreen:
            return
        width, height = self.surface.get_size()
        if width < MIN_SIZE[0] or height < MIN_SIZE[1]:
            width, height = max(width, MIN_SIZE[0]), max(height, MIN_SIZE[1])
            pygame.display.set_mode((width, height), pygame.RESIZABLE)
        self.windowed = (width, height)

    def handle(self, event: pygame.event.Event) -> bool:
        """Deal with a resize or F11. True when the event was one of those (the caller should redraw)."""
        if event.type in RESIZE_EVENTS:
            self.resized()
            return True
        if event.type == pygame.KEYDOWN and event.key == pygame.K_F11:
            self.toggle_fullscreen()
            return True
        return False
