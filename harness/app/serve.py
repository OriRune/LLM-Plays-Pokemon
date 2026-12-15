"""``python -m harness app``: the viewer's server with the start page, opened in the browser."""
from __future__ import annotations

import sys
import time
import webbrowser
from pathlib import Path
from typing import Any, Callable

from harness.app.site import DEFAULT_DATA, AppSite
from harness.web.server import UiServer


def make_server(data: Path | str = DEFAULT_DATA, *, port: int = 0, say: Callable[[str], None] | None = None,
                token: str | None = None, **site: Any) -> UiServer:
    """The server, not started yet. ``site`` goes to ``AppSite`` (tests give stand-ins)."""
    app = AppSite(data, say=say, **site)
    ui = UiServer(app.runs, port=port, say=say, token=token, configs_dir=app.configs, launcher=app.launcher,
                  environ=app.base_environ, app=app)
    return ui


def serve(data: Path | str | None = None, *, port: int = 0, browser: bool = True, say: Callable[[str], None] | None = None,
          out: Callable[[str], None] | None = None, opener: Callable[[str], Any] = webbrowser.open) -> int:
    say = say or (lambda text: print(text, file=sys.stderr, flush=True))
    out = out or (lambda text: print(text, flush=True))
    try:
        ui = make_server(data or DEFAULT_DATA, port=port, say=say)
    except OSError as exc:
        say(f"LLM Plays Pokemon could not start: {exc}")
        return 2
    ui.start()
    out(f"LLM Plays Pokemon is ready: {ui.start_url}")
    if browser:
        try:
            opened = opener(ui.start_url)
        except Exception:  # noqa: BLE001 - no browser is no reason to stop
            opened = False
        if not opened:
            out("Open that address in your browser.")
    out("Keep this window open. Ctrl-C closes the page; a game that is going on goes on.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        ui.app.close()
        ui.stop()
    return 0
