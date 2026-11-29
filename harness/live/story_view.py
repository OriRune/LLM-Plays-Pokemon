"""The story view (key S): the entries of the run's story, oldest first, newest at the bottom.

A full-window view like the inspector. ``draw_story`` is called by ``Painter.draw`` while
``ViewState.story`` is on; it draws from ``PanelState.story`` (the entries) and ``story_notice``.
Nothing here opens a window.
"""
from __future__ import annotations

from typing import Sequence

import pygame

from harness.core.story import StoryEntry
from harness.live import render as R

EMPTY_LIVE = (
    "No story entries yet. With the story switched on ([story] enabled, or run --story), the model writes a few "
    "sentences about each stretch of play, between turns: after every story.interval_turns turns and at each milestone."
)
EMPTY_VIEWER = (
    "No story was recorded for this trial. Write one from the log with: "
    "python -m harness story TRIAL_DIR --rebuild CONFIG.toml"
)


def story_lines(painter: "R.Painter", entries: Sequence[StoryEntry], width: int, empty: str) -> list["R.LogLine"]:
    """The entries as lines wrapped to ``width`` pixels: a heading, the places, the text, a blank line."""
    if not entries:
        return [R.LogLine(line, R.DIM) for line in painter.wrap(empty, width)]
    out: list[R.LogLine] = []
    for e in entries:
        out.append(R.LogLine(painter.fit(e.heading(), width), R.HEAD, True))
        meta = ", ".join(e.places) + ("  (from an earlier run)" if e.carried else "")
        if meta.strip():
            out += [R.LogLine(line, R.DIM) for line in painter.wrap(meta, width)]
        out += [R.LogLine(line, R.TEXT) for line in painter.wrap(e.text, width)]
        out.append(R.LogLine("", R.TEXT))
    return out


def draw_story(painter: "R.Painter", surface: pygame.Surface, state: "R.PanelState", now: float | None,
               bar: str | Sequence[str], view: "R.ViewState", empty: str = EMPTY_LIVE) -> None:
    W, H = surface.get_size()
    x, y = R.PAD, R.PAD
    title = "STORY  ·  " + (state.model or "(model)") + (f"  ·  turn {state.turn}" if state.turn else "")
    surface.blit(painter.text_surface(painter.fit(title, W - 2 * R.PAD - 240), R.TEXT, True), (x, y))
    tag = painter.run_tag(state)
    if tag is not None:
        label = painter.text_surface(tag[0], tag[1], True)
        surface.blit(label, (W - R.PAD - label.get_width(), y))
    y += painter.lh + 2
    notice = state.current_story_notice(now)
    if notice:
        surface.blit(painter.text_surface(painter.fit(notice, W - 2 * R.PAD), R.WARN, True), (x, y))
    y += painter.lh + 4
    pygame.draw.line(surface, R.RULE, (0, y), (W, y))
    y += 2
    bar_h = painter.lh + 6
    bar_rect = pygame.Rect(0, H - bar_h, W, bar_h)
    surface.fill(R.BG_BAR, bar_rect)
    surface.blit(painter.text_surface(painter.pick_bar(bar, W - 2 * R.PAD), R.DIM), (R.PAD, bar_rect.y + 3))
    body = pygame.Rect(0, y, W, max(0, bar_rect.y - y))
    surface.fill(R.BG_PANEL, body)
    rect = pygame.Rect(R.PAD, body.y + 4, W - 2 * R.PAD, body.h - 8)
    lines = story_lines(painter, state.story, painter.text_width(rect), empty)
    outer = surface.get_clip()
    surface.set_clip(body)
    count = len(state.story)
    painter._panel(surface, "story", rect, f"THE STORY SO FAR  ({count} {'entry' if count == 1 else 'entries'})", lines,
                   view.scroll_of("story"), key="wheel", focus=True)
    surface.set_clip(outer)
