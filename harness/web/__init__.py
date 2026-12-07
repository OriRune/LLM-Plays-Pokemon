"""The web viewer (WP8.32, UI phase B): ``python -m harness ui`` serves the display page to browsers on
this computer, fed by one subscription to a live run's bus (``harness.live.bus``).

- ``view``: the reducer (``LiveState`` plus what the page needs besides) and the view model as JSON.
- ``server``: the HTTP server (Server-Sent Events out, POST in), the bus watcher and the frame encoder.
- ``console``: the console's view models (WP8.35).
- ``settings``, ``models``, ``launcher``: the settings page (WP8.40): switches and values checked by the config
  loader, model servers shown (never started), and runs started or resumed as ``python -m harness run ... --serve``.
- ``static/``: the page itself (plain HTML, CSS and JavaScript, no build step, no CDN) and its fonts
  (SIL Open Font License, each with its licence file).

Like ``harness.live``, nothing here knows the game or touches an emulator: everything shown was sent by
the run on its bus or is on disk in the run folder.
"""
