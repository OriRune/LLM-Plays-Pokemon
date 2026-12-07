"""The web viewer (WP8.32, UI phase B): ``python -m harness ui`` serves the display page to browsers on
this computer, fed by one subscription to a live run's bus (``harness.live.bus``).

- ``view``: the reducer (``LiveState`` plus what the page needs besides) and the view model as JSON.
- ``server``: the HTTP server (Server-Sent Events out, POST in), the bus watcher and the frame encoder.
- ``static/``: the page itself (plain HTML, CSS and JavaScript, no build step, no CDN) and its fonts
  (SIL Open Font License, each with its licence file).

Like ``harness.live``, nothing here knows the game or touches an emulator: everything shown was sent by
the run on its bus or is on disk in the run folder.
"""
