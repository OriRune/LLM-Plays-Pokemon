"""The friendly front end (WP8.63): ``python -m harness app``, for a person who has never used a terminal.

It is the viewer's server (``harness.web.server.UiServer``) with a start page before it, ``/start``: the person's own
game file, the AI that plays, how much help it gets, and Play. Everything it keeps lives in one folder of the person's
own (``--data DIR``), never in this repository.

- ``gamefile``: is this file the right game? (checked by SHA-1; the file is only ever read)
- ``starting_points``: the saves a game starts from, made from that file
- ``levels``: the three help levels as plain configs (``levels/*.toml``)
- ``finder``: model programs running on this computer, asked for their lists only
- ``practice``: ten practice turns that show whether a model can play, and how fast
- ``keys``: the OpenRouter key, kept in a file only the person can read
- ``site``: what the page shows and asks for, over ``/api/app/...``
"""
