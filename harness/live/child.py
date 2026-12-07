"""The window process: opens the window, then shows whatever the run sends.

``window_main(conn)`` is the target of the process ``harness.live.session`` starts. It
imports pygame only here, so the run's own process never does. It ignores Ctrl-C (the
terminal sends it to the whole process group; the run handles it and the window keeps
showing the final state) and leaves when the person closes the window or the pipe ends.

``window_loop(link, ...)`` is the window itself, fed by any ``link``: the pipe above, or a
live bus subscription (``harness.live.attach``, ``python -m harness watch``). A link has
``poll() -> bool`` (a message is waiting), ``recv() -> (kind, payload)`` (the messages of
``harness.live.protocol``; ``EOFError`` or ``OSError`` when the other end is gone) and
``send(kind, payload)`` (what the window asks for).
"""
from __future__ import annotations

import os
import signal
from typing import Any, Callable

from harness.live import protocol as P

TICK_FPS = 60
KEY_REPEAT = (400, 35)  # ms before a held key repeats, ms between repeats (editors only)
REDRAW_EVERY_S = 0.1  # the clock and the "thinking... 7.2 s" timer move even when nothing arrives


class PipeLink:
    """The window's end of the run's pipe (pickled ``protocol`` messages)."""

    def __init__(self, conn: Any):
        self.conn = conn

    def poll(self) -> bool:
        return self.conn.poll()

    def recv(self) -> tuple[str, Any]:
        return P.decode(self.conn.recv_bytes())

    def send(self, kind: str, payload: Any) -> None:
        _send(self.conn, kind, payload)


def window_main(conn: Any) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    window_loop(PipeLink(conn))


def window_loop(link: Any, *, title: str = "LLM plays Pokémon: live",
                setup: Callable[[Any], None] | None = None) -> None:
    """Open the window and run it until the person closes it or the link ends. ``setup(window)`` runs
    once the ``LiveWindow`` exists (the attached window marks itself as such)."""
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    try:
        import pygame

        from harness.live.display import Display
        from harness.live.window import LiveWindow

        display = Display(title)  # resizable; F11 for full screen
        window = LiveWindow(link.send)
        if setup is not None:
            setup(window)
    except Exception as exc:  # no display, no pygame, no font: tell the run and go
        link.send(P.FAILED, f"{type(exc).__name__}: {exc}")
        return
    link.send(P.READY, None)

    import time

    clock = pygame.time.Clock()
    last_draw = 0.0
    repeating = False

    def sync_repeat() -> None:
        # held keys repeat only while an editor is open: a held game key, Space or Esc must not
        nonlocal repeating
        if window.wants_key_repeat != repeating:
            repeating = window.wants_key_repeat
            pygame.key.set_repeat(*KEY_REPEAT) if repeating else pygame.key.set_repeat()

    try:
        while True:
            try:
                ended = False
                while link.poll():
                    kind, payload = link.recv()
                    window.handle_message(kind, payload)
                    ended = ended or kind == P.END
            except (EOFError, OSError):
                return  # the run's process is gone
            if ended:
                window.draw(display.surface, time.monotonic())
                pygame.display.flip()
                snapshot = os.environ.get("HARNESS_WATCH_SNAPSHOT")  # for tests: what the window showed at the end
                if snapshot:
                    pygame.image.save(display.surface, snapshot)
                link.send(P.SEEN_END, None)
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    window.on_close()
                    link.send(P.QUIT, None)
                    return
                if display.handle(event):  # a resize or F11
                    window.dirty = True
                elif event.type == pygame.MOUSEWHEEL:
                    window.handle_wheel(event.y, pygame.mouse.get_pos())
                elif event.type == pygame.MOUSEMOTION:
                    window.handle_motion(event.pos)
                elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    window.handle_motion(event.pos)
                    window.handle_click(event.pos)
                elif event.type == pygame.KEYDOWN:
                    # Ctrl+Q is the window's own key now: save and stop the run (it no longer closes the window)
                    if window.handle_key(event.key, getattr(event, "unicode", ""), event.mod):
                        window.on_close()
                        link.send(P.QUIT, None)
                        return
                    sync_repeat()
            sync_repeat()
            now = time.monotonic()
            if window.dirty or now - last_draw >= REDRAW_EVERY_S:
                window.draw(display.surface, now)
                pygame.display.flip()
                last_draw = now
            clock.tick(TICK_FPS)
    finally:
        pygame.quit()


def _send(conn: Any, kind: str, payload: Any) -> None:
    try:
        conn.send_bytes(P.encode(kind, payload))
    except (OSError, ValueError):
        pass
