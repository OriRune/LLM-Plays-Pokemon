"""Watching a run: a window in its own process, a live bus any local process may subscribe to
(``bus``: ``run --serve``, ``python -m harness watch``), and a viewer for finished trials.

``harness.core`` must not import this package, and this package must not import
``harness.gen3``. The parent process never imports pygame; only the window does.
"""
