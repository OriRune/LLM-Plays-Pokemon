"""The window process: opens the window, then shows whatever the run sends.

``window_main(conn)`` is the target of the process ``harness.live.session`` starts. It
imports pygame only here, so the run's own process never does. It ignores Ctrl-C (the
terminal sends it to the whole process group; the run handles it and the window keeps
showing the final state) and leaves when the person closes the window or the pipe ends.
"""
from __future__ import annotations

import os
import signal
from typing import Any

from harness.live import protocol as P

TICK_FPS = 60
KEY_REPEAT = (400, 35)  # ms before a held key repeats, ms between repeats (editors only)
REDRAW_EVERY_S = 0.1  # the clock and the "thinking... 7.2 s" timer move even when nothing arrives


def window_main(conn: Any) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    try:
        import pygame

        from harness.live.display import Display
        from harness.live.window import LiveWindow

        display = Display("LLM plays Pokémon: live")  # resizable; F11 for full screen
        window = LiveWindow(lambda kind, payload: _send(conn, kind, payload))
    except Exception as exc:  # no display, no pygame, no font: tell the run and go
        _send(conn, P.FAILED, f"{type(exc).__name__}: {exc}")
        return
    _send(conn, P.READY, None)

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
                while conn.poll():
                    kind, payload = P.decode(conn.recv_bytes())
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
                _send(conn, P.SEEN_END, None)
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    window.on_close()
                    _send(conn, P.QUIT, None)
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
                        _send(conn, P.QUIT, None)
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
