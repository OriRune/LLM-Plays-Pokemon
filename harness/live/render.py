"""Drawing the watch window: the game on the left, the thought log on the right.

Both the live window and the finished-trial viewer draw through ``Painter.draw`` from a
``PanelState``. Nothing here opens a window: it draws on whatever surface it is given,
so it can be tested with SDL's dummy video driver and saved to a PNG.

The window can be any size from ``MIN_SIZE`` up. ``compute_layout`` works out the
rectangles from the size of the surface it is drawn on. Layout at 1280x720, the default::

    +----------------------------+--------------------------------+
    | game, 3x (720x480)         | header                         |
    |                            | status: thinking... 7.2 s      |
    |                            | THOUGHTS                       |
    |                            |   Turn 42  reasoning, actions, |
    |                            |            note, result        |
    +----------------------------+   Turn 43  ...                 |
    | TURNS: one line per turn   |   Turn 44  (typing out live)   |
    | | HARNESS SEES, MEMORY     |                                |
    +----------------------------+--------------------------------+

The game is scaled by a whole number (nearest-neighbour, so pixels stay sharp): the
largest one that leaves it at most 60% of the width and two thirds of the height. A
bigger window therefore gets a bigger picture and, with it, much more room for text: the
thought log gets wider, the strip under the game gets taller, and from 900 px of game
width the strip splits into three columns (turns, harness sees, memory).

Every panel under the game and the thought log scroll (``LogScroll``, one per panel,
kept in a ``ViewState``). Text is wrapped to the panel, never cut. A panel whose content
does not fit says so in its heading ("more: Tab") instead of ending in an ellipsis. The
one exception is the one-line-per-turn list under the game, whose long lines end in an
ellipsis and say "full text: Tab".

``Tab`` switches to the detail view (``ViewState.detail``): the whole window shows text in
three columns, what the harness sees, the goals and whole memory, and the turns in full.

The thought log is a running list of the last turns, newest at the bottom: for each turn
its number, the reasoning in full, the actions, what was written to memory and the result.
It scrolls up as turns pass and can be scrolled back. The live entry fills in as the reply
streams in. The status line sits above the log, never inside it, so the log never has to
move for it.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import NamedTuple, Sequence

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame  # noqa: E402

from harness.live.protocol import speed_label  # noqa: E402
from harness.live.state import MemChange, PanelState, ThoughtEntry, TurnLine  # noqa: E402

WINDOW_SIZE = (1280, 720)  # the size the window opens at
MIN_SIZE = (1024, 640)  # the smallest size the window is kept at
NATIVE_W, NATIVE_H = 240, 160  # the game's own picture
GAME_W, GAME_H = 720, 480  # the game at 3x: its size in a 1280x720 window
PANEL_X = GAME_W
PANEL_W = WINDOW_SIZE[0] - GAME_W
PAD = 12
FONT_PX = 15
GAP = 7  # pixels between sections
TURNS_W = 420  # width of the turn list under the game at 1280x720; the rest of that strip shows what the harness reads
ACCENT_W = 4  # the bar at the left edge of the selected or live entry
BAR_W = 4  # the scroll bar at the right edge of a panel
THINK_LINES_LIVE = 8  # lines of the model's own thinking kept while it streams in
THINK_LINES_DONE = 5  # and for a finished turn
GAME_MAX_W = 0.6  # the game takes at most this share of the width...
GAME_MAX_H = 0.67  # ...and of the height
COLUMNS_FROM = 900  # game width from which the strip under it has three columns

BG = (18, 20, 26)
BG_PANEL = (24, 27, 35)
BG_BAR = (12, 14, 18)
BG_SELECT = (44, 52, 78)
BG_SELECT_HEAD = (58, 70, 104)
RULE = (52, 58, 74)
TEXT = (226, 229, 236)
DIM = (146, 152, 168)
DIMMER = (112, 118, 134)  # the model's own thinking: quieter than its reply
HEAD = (112, 170, 255)
GOOD = (124, 214, 144)
WARN = (242, 192, 92)
COMMENT = (206, 164, 255)  # the model's own commentary for the people watching: not reasoning, not an action
BAD = (244, 114, 114)

STATUS_COLORS = {"thinking": WARN, "pressing": GOOD, "invalid": BAD, "error": BAD, "done": HEAD, "idle": DIM}

HELP_LINES = (
    "Space          pause or resume the run (it stops at the next step)",
    "+ / -          faster / slower (x0.5 ... x16, max)",
    "F5             save: a checkpoint at the end of this turn (resume it with run --resume)",
    "Tab            detail view: the whole window shows the text in full; Tab again to leave",
    "F11            full screen on / off (the window can also be resized or maximised)",
    "Mouse wheel    scroll the panel under the pointer, three lines a notch",
    "PgUp / PgDn    scroll the thought log (the column under the pointer in the detail view)",
    "Up / Down      scroll that panel three lines",
    "Home / End     its oldest line / back to the newest",
    "[ / ]          detail view: choose the previous / next column",
    "F1             this help",
    "Esc            close the window (the run goes on without it)",
)
VIEWER_HELP_LINES = (
    "Left / Right   previous / next turn",
    "PageUp / Down  ten turns back / forward",
    "Home / End     first / last turn",
    "Tab            detail view: the whole window shows the text in full; Tab again to leave",
    "F11            full screen on / off (the window can also be resized or maximised)",
    "Mouse wheel    scroll the panel under the pointer, three lines a notch",
    "Up / Down      scroll the thought log (the column under the pointer in the detail view)",
    "[ / ]          detail view: choose the previous / next column",
    "Space          play through, about one turn a second",
    "number, Enter  jump to that turn",
    "F1             this help          Esc  close",
)

Line = tuple[str, tuple[int, int, int]]
Color = tuple[int, int, int]


class LogLine(NamedTuple):
    text: str
    color: Color
    bold: bool = False
    bg: Color | None = None


# ------------------------------------------------------------------ layout


def pick_scale(width: int, height: int) -> int:
    """The whole-number scale for the game picture: the largest that leaves it at most 60% of the
    window's width and two thirds of its height (3 at 1280x720, 2 at the minimum size, 4 at 1920x1080)."""
    return max(1, min(int(width * GAME_MAX_W) // NATIVE_W, int(height * GAME_MAX_H) // NATIVE_H))


@dataclass(frozen=True)
class Layout:
    """Where everything goes in the normal view, for one window size."""

    size: tuple[int, int]
    scale: int
    game: pygame.Rect
    panel: pygame.Rect  # the column at the right: header, status, thought log
    bottom: pygame.Rect  # everything under the game
    turns: pygame.Rect  # the turn list
    strip: pygame.Rect  # what the harness sees and the memory
    columns: bool  # the strip is two columns side by side instead of two panels one above the other


def compute_layout(size: tuple[int, int]) -> Layout:
    width, height = size
    scale = pick_scale(width, height)
    gw, gh = NATIVE_W * scale, NATIVE_H * scale
    game = pygame.Rect(0, 0, gw, gh)
    panel = pygame.Rect(gw, 0, max(0, width - gw), height)
    top = min(height, gh + 4)
    bottom = pygame.Rect(0, top, gw, max(0, height - top))
    columns = gw >= COLUMNS_FROM
    turns_w = int(gw * 0.4) if columns else int(gw * 7 / 12)
    turns = pygame.Rect(0, top, turns_w, bottom.h)
    strip = pygame.Rect(turns_w, top, gw - turns_w, bottom.h)
    return Layout(size, scale, game, panel, bottom, turns, strip, columns)


class LogScroll:
    """How far a panel is scrolled, in lines.

    A bottom-anchored panel (the thought log, the turn list, the memory feed) is measured
    from its newest line: new text at the bottom does not move one that has been scrolled
    back, because the offset grows with it, so what the person is reading stays where it is.
    At offset 0 it follows the newest line. A top-anchored panel (what the harness sees) is
    measured from its first line. ``scroll`` is the same for both: positive scrolls toward the
    start of the text, negative toward its end."""

    def __init__(self, anchor: str = "bottom") -> None:
        self.anchor = anchor
        self.offset = 0
        self.total = 0  # lines in the panel when it was last drawn
        self.rows = 1  # lines the panel holds

    def scroll(self, lines: int) -> None:
        """Positive scrolls toward the start (older turns), negative toward the end (the newest)."""
        self.offset = max(0, self.offset + (lines if self.anchor == "bottom" else -lines))

    def page(self, direction: int) -> None:
        self.scroll(direction * max(1, self.rows - 2))

    def to_top(self) -> None:
        self.offset = 10**9 if self.anchor == "bottom" else 0

    def to_bottom(self) -> None:
        self.offset = 0 if self.anchor == "bottom" else 10**9

    def sync(self, total: int, rows: int) -> None:
        """Called by the painter with the panel's size: keep a scrolled-back view anchored."""
        if self.anchor == "bottom" and self.offset > 0 and total > self.total:
            self.offset += total - self.total
        self.total, self.rows = total, max(1, rows)
        self.offset = max(0, min(self.offset, total - rows))

    def span(self) -> tuple[int, int]:
        """The first and one past the last line to draw (after ``sync``)."""
        if self.anchor == "bottom":
            end = self.total - self.offset
            return max(0, end - self.rows), end
        return self.offset, min(self.total, self.offset + self.rows)


DETAIL_PANELS = ("d_sees", "d_memory", "d_turns")


class ViewState:
    """Which view is showing and how far each panel is scrolled."""

    def __init__(self) -> None:
        self.detail = False
        self.focus = DETAIL_PANELS[0]  # the detail column that PgUp/PgDn scroll
        self.scrolls: dict[str, LogScroll] = {
            "log": LogScroll(), "turns": LogScroll(), "sees": LogScroll("top"), "memory": LogScroll(),
            "d_sees": LogScroll("top"), "d_memory": LogScroll("top"), "d_turns": LogScroll(),
        }

    @property
    def target(self) -> str:
        """The panel the keys scroll."""
        return self.focus if self.detail else "log"

    def scroll_of(self, name: str) -> LogScroll:
        return self.scrolls[name]

    def cycle_focus(self, step: int) -> None:
        self.focus = DETAIL_PANELS[(DETAIL_PANELS.index(self.focus) + step) % len(DETAIL_PANELS)]


class Painter:
    def __init__(self) -> None:
        pygame.font.init()
        path = pygame.font.match_font("dejavusansmono,liberationmono,couriernew,monospace")
        self.font = pygame.font.Font(path, FONT_PX)
        self.bold = pygame.font.Font(path, FONT_PX)
        self.bold.set_bold(True)
        self.lh = self.font.get_linesize() + 1
        self.cw = self.font.size("M")[0]
        self._cache: dict[tuple, pygame.Surface] = {}
        self._widths: dict[str, int] = {}
        self._entry_cache: dict[int, tuple[ThoughtEntry, int, int, list[LogLine]]] = {}
        self._turn_cache: dict[tuple, tuple[TurnLine, list[LogLine]]] = {}
        self._scaled: tuple[pygame.Surface, tuple[int, int], pygame.Surface] | None = None
        self.log_rows = 1  # lines the log area held at the last draw
        self.layout = compute_layout(WINDOW_SIZE)
        self.regions: dict[str, pygame.Rect] = {}  # the scrollable panels as last drawn, for the mouse

    # --------------------------------------------------------------- text

    def text_surface(self, text: str, color: Color, bold: bool = False) -> pygame.Surface:
        key = (text, color, bold)
        surf = self._cache.get(key)
        if surf is None:
            if len(self._cache) > 3000:
                self._cache.clear()
            surf = self._cache[key] = (self.bold if bold else self.font).render(text or " ", True, color)
        return surf

    def width(self, text: str) -> int:
        w = self._widths.get(text)
        if w is None:
            if len(self._widths) > 60000:
                self._widths.clear()
            w = self._widths[text] = self.font.size(text)[0]
        return w

    def fit(self, text: str, width: int) -> str:
        """``text`` cut to ``width`` pixels, with an ellipsis if it was cut."""
        if self.width(text) <= width:
            return text
        while text and self.width(text + "…") > width:
            text = text[:-1]
        return text + "…"

    def wrap(self, text: str, width: int, first_prefix: str = "", indent: str = "") -> list[str]:
        """Word-wrap ``text`` (explicit newlines kept) to ``width`` pixels."""
        lines: list[str] = []
        prefix = first_prefix
        width = max(width, 4 * self.cw)  # a window squeezed to nothing still gets lines of a few characters
        for paragraph in str(text).split("\n"):
            current, has_word = prefix, False
            for word in paragraph.split():
                sep = " " if has_word else ""
                if self.width(current + sep + word) <= width:
                    current, has_word = current + sep + word, True
                    continue
                if has_word:
                    lines.append(current)
                    current = indent
                while self.width(current + word) > width and len(word) > 1:  # a word wider than a line is split
                    take = len(word)
                    while take > 1 and self.width(current + word[:take]) > width:
                        take -= 1
                    lines.append(current + word[:take])
                    word, current = word[take:], indent
                current, has_word = current + word, True
            lines.append(current)
            prefix = indent
        return lines

    def wrap_keep(self, text: str, width: int, indent: str = "  ") -> list[str]:
        """Lines of ``text`` that fit stay exactly as they are (spacing is part of a map); longer ones are wrapped."""
        out: list[str] = []
        for line in str(text).split("\n"):
            out += [line] if self.width(line) <= width else self.wrap(line, width, "", indent)
        return out

    # --------------------------------------------------------------- draw

    def draw(
        self,
        surface: pygame.Surface,
        state: PanelState,
        game: pygame.Surface | None,
        *,
        now: float | None = None,
        selected_turn: int | None = None,
        bar: str | Sequence[str] = "",
        help_lines: Sequence[str] | None = None,
        view: ViewState | None = None,
    ) -> None:
        """Draw the window on ``surface`` (its size decides the layout). ``game`` is the game's own
        picture at any size; it is scaled here. ``bar`` is the hint line, or several of different
        lengths from which the longest that fits is shown."""
        view = view or ViewState()
        surface.set_clip(None)
        surface.fill(BG)
        self.regions = {}
        if view.detail:
            self._draw_detail(surface, state, game, now, selected_turn, bar, view)
        else:
            self.layout = compute_layout(surface.get_size())
            self._draw_game(surface, state, game, bar)
            self._draw_panel(surface, state, now, selected_turn, view)
            self._draw_bottom(surface, state, selected_turn, now, view)
        if help_lines:
            self._draw_help(surface, help_lines)
        surface.set_clip(None)

    def panel_at(self, pos: tuple[int, int]) -> str | None:
        """The scrollable panel drawn under ``pos`` (as of the last draw), or None."""
        for name, rect in self.regions.items():
            if rect.collidepoint(pos):
                return name
        return None

    def pick_bar(self, bar: str | Sequence[str], width: int) -> str:
        options = [bar] if isinstance(bar, str) else list(bar)
        for option in options:
            if self.width(option) <= width:
                return option
        return self.fit(options[-1], width) if options else ""

    def scaled_game(self, game: pygame.Surface, size: tuple[int, int]) -> pygame.Surface:
        """``game`` at ``size``: by a whole-number scale with no smoothing when it divides evenly."""
        if self._scaled is not None and self._scaled[0] is game and self._scaled[1] == size:
            return self._scaled[2]
        gw, gh = game.get_size()
        if (gw, gh) == size:
            out = game
        elif size[0] % gw == 0 and size[1] % gh == 0:
            out = pygame.transform.scale(game, size)
        else:
            out = pygame.transform.smoothscale(game, size)
        self._scaled = (game, size, out)
        return out

    def run_tag(self, state: PanelState) -> tuple[str, Color] | None:
        if state.ended:
            return "FINISHED", HEAD
        if state.paused:
            return ("PAUSED", BAD) if state.blocked else ("PAUSING after the model replies", WARN)
        return None

    def _draw_game(self, surface, state, game, bar) -> None:
        area = self.layout.game
        gw = area.w
        if game is None:
            surface.fill(BG_BAR, area)
            msg = self.text_surface("no picture yet", DIM)
            surface.blit(msg, msg.get_rect(center=area.center))
        else:
            surface.blit(self.scaled_game(game, area.size), area.topleft)
        strip = pygame.Surface((gw, self.lh + 6), pygame.SRCALPHA)
        strip.fill((0, 0, 0, 170))
        surface.blit(strip, (0, area.h - strip.get_height()))
        y = area.h - strip.get_height() + 3
        held_w = 160 if state.held else 0
        surface.blit(self.text_surface(self.pick_bar(bar, gw - 2 * PAD - held_w), DIM), (PAD, y))
        if state.held:
            held = self.text_surface("held: " + " ".join(state.held), GOOD, True)
            surface.blit(held, (gw - PAD - held.get_width(), y))
        tag = self.run_tag(state)
        if tag is not None:
            label = self.text_surface(" " + tag[0] + " ", tag[1], True)
            back = pygame.Surface((label.get_width() + 4, label.get_height() + 4), pygame.SRCALPHA)
            back.fill((0, 0, 0, 200))
            surface.blit(back, (PAD, PAD))
            surface.blit(label, (PAD + 2, PAD + 2))

    def _draw_help(self, surface, help_lines) -> None:
        width = max(self.width(line) for line in help_lines) + 2 * PAD
        height = (len(help_lines) + 2) * self.lh
        box = pygame.Rect(0, 0, width, height)
        box.center = (surface.get_width() // 2, surface.get_height() // 2)
        box.clamp_ip(surface.get_rect())
        pygame.draw.rect(surface, BG_BAR, box)
        pygame.draw.rect(surface, HEAD, box, 1)
        surface.blit(self.text_surface("Keys", HEAD, True), (box.x + PAD, box.y + self.lh // 2))
        for i, line in enumerate(help_lines):
            surface.blit(self.text_surface(line, TEXT), (box.x + PAD, box.y + int((i + 1.5) * self.lh)))

    # ------------------------------------------------------------- header

    def header_lines(self, state: PanelState, now: float | None, width: int = PANEL_W - 2 * PAD, all_milestones: bool = False) -> list[Line]:
        where = " · ".join(p for p in (state.scenario, state.preset) if p)
        trial = f"trial {state.trial}" + (f"/{state.trials}" if state.trials and state.trials >= state.trial else "")
        bits = [trial, f"turn {state.turn}" + (f"/{state.budget}" if state.budget else "")]
        if state.elapsed_s is not None:
            seconds = int(state.elapsed_s)
            bits.append(f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}")
        if state.speed is not None:
            bits.append("speed " + speed_label(state.speed))
        milestones = ", ".join(state.milestones) if state.milestones else "none yet"
        color = GOOD if state.milestones else DIM
        reached = self.wrap(milestones, width, "milestones: ", "  ")
        return [
            (state.model or "(model)", TEXT),
            (where, DIM),
            ("  ·  ".join(bits), TEXT),
            *[(line, color) for line in (reached if all_milestones else reached[:1])],
        ]

    # ------------------------------------------------------- scrolling panels

    def text_width(self, rect: pygame.Rect) -> int:
        """The width lines are wrapped to in a panel drawn in ``rect``."""
        return rect.w - BAR_W - 4

    def _marker(self, scroll: LogScroll, total: int, rows: int, key: str) -> tuple[list[str], Color]:
        """What a panel's heading says when its text does not fit, longest wording first."""
        if total <= rows:
            return [], DIM
        if scroll.anchor == "bottom":
            if scroll.offset > 0:
                return [f"scrolled back {scroll.offset} lines · End: latest", f"back {scroll.offset} · End", f"back {scroll.offset}"], WARN
            return [f"older: {key}", "older"], DIM
        below = total - rows - scroll.offset
        if below > 0:
            return [f"more: {key} (+{below})", f"more: {key}", "more"], WARN
        return ["end of text", "end"], DIM

    def _panel(self, surface: pygame.Surface, name: str, rect: pygame.Rect, title: str, lines: Sequence[LogLine],
               scroll: LogScroll, *, key: str = "Tab", focus: bool = False, bleed: int = 0, note: str = "",
               title_color: Color = HEAD) -> None:
        """A titled panel of text that scrolls. Nothing is drawn outside ``rect`` (plus ``bleed`` at the sides)."""
        if rect.w <= 0 or rect.h <= 0:
            return
        outer = surface.get_clip()
        surface.set_clip(rect.inflate(2 * bleed, 0).clip(outer))
        head = self.text_surface(title, title_color, True)
        surface.blit(head, (rect.x, rect.y))
        rows = max(0, (rect.h - self.lh - 2) // self.lh)
        scroll.sync(len(lines), max(1, rows))
        if rows == 0:
            surface.set_clip(outer)
            return
        markers, color = self._marker(scroll, len(lines), rows, key)
        free = rect.w - head.get_width() - 2 * self.cw
        shown = next((m for m in markers if self.width(m) <= free), "")
        if not shown and not markers and note and self.width(note) <= free:
            shown, color = note, DIM
        if shown:
            tag = self.text_surface(shown, color, scroll.anchor == "bottom" and scroll.offset > 0)
            surface.blit(tag, (rect.right - tag.get_width(), rect.y))
        if focus:
            pygame.draw.line(surface, HEAD, (rect.x, rect.y + self.lh), (rect.right - 1, rect.y + self.lh))
        y = rect.y + self.lh + 2
        if not lines:
            self.regions[name] = rect
            surface.set_clip(outer)
            return
        start, end = scroll.span()
        clip_text = pygame.Rect(rect.x, rect.y, rect.w - BAR_W - 2, rect.h)
        for line in lines[start:end]:
            if line.bg is not None:
                surface.fill(line.bg, pygame.Rect(rect.x - bleed, y - 1, rect.w + 2 * bleed, self.lh))
            surface.set_clip(clip_text.inflate(2 * bleed, 0).clip(outer))
            surface.blit(self.text_surface(line.text, line.color, line.bold), (rect.x, y))
            surface.set_clip(rect.inflate(2 * bleed, 0).clip(outer))
            y += self.lh
        if len(lines) > rows:  # the scroll bar
            track = pygame.Rect(rect.right - BAR_W, rect.y + self.lh + 2, BAR_W, rows * self.lh)
            surface.fill(RULE, track)
            thumb_h = max(10, track.h * rows // len(lines))
            thumb_y = track.y + (track.h - thumb_h) * start // max(1, len(lines) - rows)
            surface.fill(DIM, pygame.Rect(track.x, thumb_y, BAR_W, thumb_h))
        self.regions[name] = rect
        surface.set_clip(outer)

    # ----------------------------------------------------------- thought log

    def entry_lines(self, entry: ThoughtEntry, width: int) -> list[LogLine]:
        """The lines of one log entry, laid out for ``width`` pixels (cached until it changes)."""
        cached = self._entry_cache.get(id(entry))
        if cached is not None and cached[0] is entry and cached[1] == entry.rev and cached[2] == width:
            return cached[3]
        lines = self._build_entry(entry, width)
        if len(self._entry_cache) > 800:
            self._entry_cache.clear()
        self._entry_cache[id(entry)] = (entry, entry.rev, width, lines)
        return lines

    def _build_entry(self, e: ThoughtEntry, width: int) -> list[LogLine]:
        wrap = lambda text, prefix="", indent="": self.wrap(text, width, prefix, indent)  # noqa: E731
        if e.kind == "reflection":
            title = f"Looking back after turn {e.turn}" + (f"  ({e.trigger})" if e.trigger else "")
        else:
            title = f"Turn {e.turn}"
        if e.latency_s is not None:
            title += f"  ·  {e.latency_s:.1f} s"
        out: list[LogLine] = [LogLine(self.fit(title, width), HEAD, True, BG_BAR)]

        for problem in e.problems:
            out += [LogLine(l, BAD) for l in wrap(problem)]
        if e.problems and e.invalid_raw:
            out += [LogLine(l, DIM) for l in wrap(e.invalid_raw, "got: ", "     ")[:3]]

        if e.stream is not None:
            view = e.stream.view()
            thinking, reasoning, writing, started = view.thinking, view.reasoning, view.writing, view.started
            comment = view.comment
            cap = THINK_LINES_LIVE
        else:
            thinking, reasoning, writing, started = e.thinking, e.reasoning, None, bool(e.reasoning or e.actions)
            comment = e.comment
            cap = THINK_LINES_DONE
        if comment.strip():
            out += [LogLine(l, COMMENT) for l in wrap(comment.strip(), "Says: ", "      ")]
        if thinking.strip():
            rows = wrap(thinking.strip())
            out.append(LogLine("Thinking" + (" (the end of it)" if len(rows) > cap else ""), DIMMER, True))
            shown = rows[-cap:]
            if len(rows) > cap:
                shown[0] = "…" + shown[0]
            out += [LogLine(l, DIMMER) for l in shown]
        if reasoning.strip():
            out += [LogLine(l, TEXT) for l in wrap(reasoning.strip())]
        elif e.pending and not started and not e.problems:
            out.append(LogLine("(waiting for the model)", DIM))
        if writing:
            out.append(LogLine(f"writing {writing}…", DIM))
        if e.actions:
            out += [LogLine(l, GOOD) for l in wrap(e.actions, "Actions: ", "         ")]
        if e.note:
            out += [LogLine(l, WARN) for l in wrap(e.note, "Note: ", "      ")]
        for change in e.changes:
            out += [LogLine(l, HEAD) for l in wrap(change, "Memory: ", "        ")]
        if e.kind == "turn":
            if e.result or e.skipped:
                text = e.result or "(turn skipped)"
                if e.stop_event:
                    text += f"  [{e.stop_event}]"
                out += [LogLine(l, BAD if e.skipped else TEXT) for l in wrap(text, "Result: ", "        ")]
            elif e.pending and e.actions and e.stream is None:
                out.append(LogLine("Result: …", DIM))
        return out

    def log_lines(self, entries: Sequence[ThoughtEntry], width: int) -> list[tuple[LogLine, int]]:
        """Every line of the log, each with the index of the entry it belongs to."""
        flat: list[tuple[LogLine, int]] = []
        for index, entry in enumerate(entries):
            flat += [(line, index) for line in self.entry_lines(entry, width)]
        return flat

    def _draw_status_bar(self, surface: pygame.Surface, state: PanelState, y: int, now: float | None) -> int:
        area = self.layout.panel
        x = area.x + 1
        surface.fill(BG_BAR, pygame.Rect(x, y - 3, area.w - 1, self.lh + 6))
        color = STATUS_COLORS.get(state.status_kind, TEXT)
        surface.fill(color, pygame.Rect(x, y - 3, ACCENT_W, self.lh + 6))
        text = self.fit(state.status_line(now), area.w - 2 * PAD)
        surface.blit(self.text_surface(text, color, True), (area.x + PAD, y))
        return y + self.lh + 6 + 4

    def _draw_panel(self, surface: pygame.Surface, state: PanelState, now: float | None,
                    selected_turn: int | None, view: ViewState) -> None:
        area = self.layout.panel
        height = surface.get_height()
        scroll = view.scroll_of("log")
        surface.set_clip(area)
        surface.fill(BG_PANEL, area)
        pygame.draw.line(surface, RULE, (area.x, 0), (area.x, height))
        x = area.x + PAD
        width = area.w - 2 * PAD
        y = PAD
        for i, (text, color) in enumerate(self.header_lines(state, now, width)):
            surface.blit(self.text_surface(self.fit(text, width), color, i == 0), (x, y))
            y += self.lh
        y += 3
        pygame.draw.line(surface, RULE, (x, y), (x + width, y))
        y += GAP + 3
        y = self._draw_status_bar(surface, state, y, now)

        # the log's heading row, with the scroll hint at its right
        surface.blit(self.text_surface("THOUGHTS", HEAD, True), (x, y))
        entries = list(state.log)
        text_w = width - ACCENT_W - 4
        flat = self.log_lines(entries, text_w)
        rows = max(1, (height - (y + self.lh + 2) - PAD) // self.lh)
        scroll.sync(len(flat), rows)
        self.log_rows = rows
        if scroll.offset > 0:
            hint, hint_color = f"scrolled back {scroll.offset} lines · End: latest", WARN
        elif len(flat) > rows:
            hint, hint_color = "PgUp/PgDn: earlier turns", DIM
        else:
            hint, hint_color = "", DIM
        if hint:
            tag = self.text_surface(hint, hint_color, scroll.offset > 0)
            surface.blit(tag, (x + width - tag.get_width(), y))
        self.regions["log"] = pygame.Rect(area.x, y, area.w, height - y)
        y += self.lh + 2

        if not flat:
            surface.blit(self.text_surface("(no turns yet)", DIM), (x, y))
            surface.set_clip(None)
            return
        start, end = scroll.span()
        for line, index in flat[start:end]:
            entry = entries[index]
            selected = selected_turn is not None and entry.kind == "turn" and entry.turn == selected_turn
            live = selected_turn is None and entry.pending
            bg = line.bg
            if selected:
                bg = BG_SELECT_HEAD if line.bg is not None else BG_SELECT
            if bg is not None:
                surface.fill(bg, pygame.Rect(area.x + 1, y - 1, area.w - 1, self.lh))
            if selected or live:
                surface.fill(HEAD if selected else WARN, pygame.Rect(area.x + 1, y - 1, ACCENT_W, self.lh))
            surface.blit(self.text_surface(self.fit(line.text, text_w), line.color, line.bold), (x + ACCENT_W + 4, y))
            y += self.lh
        surface.set_clip(None)

    # ----------------------------------------------- the strip under the game

    def sees_lines(self, s: PanelState, width: int) -> list[LogLine]:
        """What the harness reads, for the small panel: nothing is left out or cut."""
        wrap = lambda text, color, prefix="", indent="": [LogLine(l, color) for l in self.wrap(text, width, prefix, indent)]  # noqa: E731
        place = " · ".join(p for p in (s.mode, s.location) if p) or "(nothing yet)"
        out = wrap(place, TEXT)
        if s.dialog_text:
            out += wrap(s.dialog_text, DIM, "text: ", "      ")
        for g in s.goals:
            out += wrap(g, TEXT, "goal: ", "      ")
        if s.nudge:
            out += wrap(f"Stuck level {s.stuck_level}: {s.nudge}", WARN)
        if s.hint:
            out += wrap("Hint: " + s.hint, WARN)
        return out

    def memory_lines(self, s: PanelState, width: int) -> list[LogLine]:
        return [LogLine(l, TEXT) for line in s.memory for l in self.wrap(line, width, "", "  ")]

    def turn_line_text(self, line: TurnLine) -> tuple[str, Color]:
        actions = line.actions if len(line.actions) <= 14 else line.actions[:13] + "…"
        mark = f" [{line.stop_event}]" if line.stop_event else ""
        return f"{line.turn:>4}  {actions:<14}  {line.result}{mark}", (BAD if line.skipped else TEXT)

    def turn_list_lines(self, state: PanelState, width: int, selected_turn: int | None, now: float | None) -> tuple[list[LogLine], bool]:
        """One line per turn (the long ones end in an ellipsis; the flag says whether any did) and the turn in progress."""
        lines: list[LogLine] = []
        cut = False
        for tl in state.turns:
            text, color = self.turn_line_text(tl)
            fitted = self.fit(text, width)
            cut = cut or fitted != text
            lines.append(LogLine(fitted, color, False, BG_SELECT if selected_turn is not None and tl.turn == selected_turn else None))
        last = state.turns[-1].turn if state.turns else 0
        if selected_turn is None and state.turn and last < state.turn and state.ended is None:
            lines.append(LogLine(self.fit(f"{state.turn:>4}  {state.status_line(now)}", width), WARN))
        return lines, cut

    def _split_rows(self, need_a: int, need_b: int, avail: int) -> tuple[int, int]:
        """Rows for two stacked panels (headings included): each gets what it needs when both fit,
        otherwise the smaller need is met first and the other panel gets the rest."""
        if need_a + need_b <= avail:
            return need_a, need_b
        half = avail // 2
        if need_a <= half:
            return need_a, avail - need_a
        if need_b <= avail - half:
            return avail - need_b, need_b
        return half, avail - half

    def _draw_bottom(self, surface: pygame.Surface, state: PanelState, selected_turn: int | None, now: float | None, view: ViewState) -> None:
        L = self.layout
        surface.fill(BG_BAR, L.bottom)
        surface.set_clip(L.bottom)
        # the turn list
        pad_rect = pygame.Rect(PAD, L.bottom.y + 4, L.turns.w - 2 * PAD, L.bottom.h - 8)
        lines, cut = self.turn_list_lines(state, self.text_width(pad_rect), selected_turn, now)
        if not lines:
            lines = [LogLine("(no turns yet)", DIM)]
        self._panel(surface, "turns", pad_rect, "TURNS", lines, view.scroll_of("turns"), bleed=PAD, note="full text: Tab" if cut else "")
        pygame.draw.line(surface, RULE, (L.turns.w, L.bottom.y + 4), (L.turns.w, L.bottom.bottom - 4))
        # what the harness sees, and the memory
        strip = L.strip
        x, y0 = strip.x + PAD, strip.y + 4
        memory_on = bool(state.memory)
        if L.columns:
            half = strip.w // 2
            if memory_on:
                pygame.draw.line(surface, RULE, (strip.x + half, y0), (strip.x + half, strip.bottom - 4))
            sees_rect = pygame.Rect(x, y0, (half if memory_on else strip.w) - 2 * PAD, strip.h - 8)
            mem_rect = pygame.Rect(strip.x + half + PAD, y0, strip.w - half - 2 * PAD, strip.h - 8)
        else:
            width = strip.w - 2 * PAD
            probe = pygame.Rect(x, y0, width, 0)
            sees_probe = self.sees_lines(state, self.text_width(probe))
            mem_probe = self.memory_lines(state, self.text_width(probe)) if memory_on else []
            avail = max(2, (strip.h - 8 - (GAP if memory_on else 0)) // self.lh)
            if memory_on:
                a, b = self._split_rows(len(sees_probe) + 1, len(mem_probe) + 1, avail)
            else:
                a, b = avail, 0
            sees_rect = pygame.Rect(x, y0, width, a * self.lh + 2)
            mem_rect = pygame.Rect(x, sees_rect.bottom + GAP, width, strip.bottom - 4 - sees_rect.bottom - GAP)
        self._panel(surface, "sees", sees_rect, "HARNESS SEES", self.sees_lines(state, self.text_width(sees_rect)), view.scroll_of("sees"))
        if memory_on:
            self._panel(surface, "memory", mem_rect, state.memory_title.upper(), self.memory_lines(state, self.text_width(mem_rect)), view.scroll_of("memory"))
        surface.set_clip(None)

    # --------------------------------------------------------- the detail view

    @staticmethod
    def _grid_rows(text: str) -> int:
        """How many lines of a rendered map, right after its header line, are the grid (the x labels
        and the rows): they start with a number and are never wrapped."""
        count = 0
        for line in text.split("\n")[1:]:
            if not re.match(r"^\s*-?\d+(\s|$)", line):
                break
            count += 1
        return count

    def _grid_width(self, state: PanelState) -> int:
        lines = (state.map_text or "").split("\n")
        return max((self.width(l) for l in lines[1:1 + self._grid_rows(state.map_text or "")]), default=0)

    def detail_sees_lines(self, state: PanelState, width: int) -> list[LogLine]:
        out: list[LogLine] = []

        def head(title: str) -> None:
            if out:
                out.append(LogLine("", TEXT))
            out.append(LogLine(title, HEAD, True))

        def body(text: str, color: Color = TEXT, prefix: str = "", indent: str = "") -> None:
            out.extend(LogLine(l, color) for l in self.wrap(text, width, prefix, indent))

        head("WHERE")
        body(" · ".join(p for p in (state.mode, state.location) if p) or "(nothing yet)")
        if state.facts_text:
            head("FACTS")
            out.extend(LogLine(l, TEXT) for l in self.wrap_keep(state.facts_text, width, "   "))
        if state.dialog_text:
            head("DIALOG ON SCREEN")
            body(state.dialog_text, DIM)
        if state.seen_text:
            head("TEXT SEEN DURING THE LAST ACTION")
            for text in state.seen_text:
                body(text, DIM)
        if state.map_text:
            head("MAP OF THE SCREEN")
            lines = state.map_text.split("\n")
            grid_rows = self._grid_rows(state.map_text)
            for i, l in enumerate(lines):
                if 0 < i <= grid_rows:
                    out.append(LogLine(l, TEXT))  # a grid row: never wrapped
                else:
                    out.extend(LogLine(w, DIM if i else TEXT) for w in self.wrap_keep(l, width))
        if state.explored_text:
            head("EXPLORED AREAS")
            out.extend(LogLine(l, TEXT) for l in self.wrap_keep(state.explored_text, width))
        if state.nudge:
            head(f"STUCK NOTICE (level {state.stuck_level})")
            body(state.nudge, WARN)
        if state.hint:
            head("HINT FROM A HUMAN")
            body(state.hint, WARN)
        return out

    def _change_block(self, change: MemChange, width: int) -> list[LogLine]:
        what = {"goals": "goals", "added": f"wrote '{change.name}'", "replaced": f"rewrote '{change.name}'",
                "deleted": f"deleted '{change.name}'", "refused": f"refused '{change.name or ''}'"}.get(change.kind, change.kind)
        out = [LogLine(f"t{change.turn}  {what}" + (f" ({change.reason})" if change.kind == "refused" and change.reason else ""), HEAD, True)]

        def side(label: str, value, color: Color) -> None:
            if isinstance(value, (list, tuple)):
                text = "\n".join(f"{i}. {v}" for i, v in enumerate(value, 1)) or "(none)"
            else:
                text = str(value)
            out.extend(LogLine(l, color) for l in self.wrap(text, width, f"  {label}: ", "      "))

        if change.kind in ("goals", "added", "replaced") and change.new is not None:
            side("now", change.new, TEXT)
        if change.kind in ("goals", "replaced", "deleted") and change.old is not None:
            side("was", change.old, DIM)
        return out

    def detail_memory_lines(self, state: PanelState, width: int) -> list[LogLine]:
        out: list[LogLine] = []

        def head(title: str) -> None:
            if out:
                out.append(LogLine("", TEXT))
            out.append(LogLine(title, HEAD, True))

        known = state.knowledge
        goals = known["goals"] if known is not None else state.goals
        head("GOALS")
        if goals:
            for i, g in enumerate(goals, 1):
                out.extend(LogLine(l, TEXT) for l in self.wrap(g, width, f"{i}. ", "   "))
        else:
            out.append(LogLine("(none)", DIM))
        head("MEMORY")
        if known is None:
            out.extend(LogLine(l, DIM) for l in self.wrap("The whole memory is not available here; only what changed is shown below.", width))
        elif not known["entries"]:
            out.append(LogLine("(no entries)", DIM))
        for entry in (known["entries"] if known is not None else []):
            out.append(LogLine(str(entry["name"]), WARN, True))
            out.extend(LogLine(l, TEXT) for l in self.wrap(entry["text"], width, "  ", "  "))
        head("RECENT CHANGES, NEWEST FIRST")
        if state.memory_changes:
            for change in reversed(state.memory_changes):
                out += self._change_block(change, width)
        elif state.memory:
            for line in reversed(state.memory):
                out.extend(LogLine(l, TEXT) for l in self.wrap(line, width, "", "  "))
        else:
            out.append(LogLine("(nothing yet)", DIM))
        return out

    def detail_turn_lines(self, state: PanelState, width: int, selected_turn: int | None, now: float | None) -> list[LogLine]:
        out: list[LogLine] = []
        for tl in state.turns:
            key = (tl.turn, width, selected_turn == tl.turn)
            cached = self._turn_cache.get(key)
            if cached is not None and cached[0] is tl:
                out += cached[1]
                continue
            bg = BG_SELECT if selected_turn is not None and tl.turn == selected_turn else None
            color = BAD if tl.skipped else TEXT
            mark = f"  [{tl.stop_event}]" if tl.stop_event else ""
            lines = [LogLine(l, HEAD, True, bg) for l in self.wrap(f"{tl.turn:>4}  {tl.actions}{mark}", width, "", "      ")]
            lines += [LogLine(l, color, False, bg) for l in self.wrap(tl.result or "(no feedback)", width, "      ", "      ")]
            if len(self._turn_cache) > 3000:
                self._turn_cache.clear()
            self._turn_cache[key] = (tl, lines)
            out += lines
        last = state.turns[-1].turn if state.turns else 0
        if selected_turn is None and state.turn and last < state.turn and state.ended is None:
            out += [LogLine(l, WARN) for l in self.wrap(f"{state.turn:>4}  {state.status_line(now)}", width, "", "      ")]
        if not out:
            out.append(LogLine("(no turns yet)", DIM))
        return out

    def _draw_detail(self, surface, state, game, now, selected_turn, bar, view) -> None:
        W, H = surface.get_size()
        # the header: who, where in the run, how the run is doing
        x, y = PAD, PAD
        width = W - 2 * PAD
        head = self.header_lines(state, now, width, all_milestones=True)
        first = "   ·   ".join(t for t, _ in head[:3] if t)
        for i, line in enumerate(self.wrap(first, width - 220)):
            surface.blit(self.text_surface(line, TEXT, True), (x, y))
            y += self.lh
        tag = self.run_tag(state)
        if tag is not None:
            label = self.text_surface(tag[0], tag[1], True)
            surface.blit(label, (W - PAD - label.get_width(), PAD))
        y += 3  # room for the underscores and descenders of the line above
        color = STATUS_COLORS.get(state.status_kind, TEXT)
        status = self.wrap(state.status_line(now), width - ACCENT_W - 8)
        surface.fill(BG_BAR, pygame.Rect(0, y - 3, W, len(status) * self.lh + 6))
        surface.fill(color, pygame.Rect(0, y - 3, ACCENT_W, len(status) * self.lh + 6))
        for line in status:
            surface.blit(self.text_surface(line, color, True), (x + ACCENT_W, y))
            y += self.lh
        y += 3
        for text, mcolor in head[3:]:
            surface.blit(self.text_surface(text, mcolor), (x, y))
            y += self.lh
        y += 2
        pygame.draw.line(surface, RULE, (0, y), (W, y))
        y += 2
        # the hint line at the bottom
        bar_h = self.lh + 6
        bar_rect = pygame.Rect(0, H - bar_h, W, bar_h)
        surface.fill(BG_BAR, bar_rect)
        held_w = 160 if state.held else 0
        surface.blit(self.text_surface(self.pick_bar(bar, W - 2 * PAD - held_w), DIM), (PAD, bar_rect.y + 3))
        if state.held:
            held = self.text_surface("held: " + " ".join(state.held), GOOD, True)
            surface.blit(held, (W - PAD - held.get_width(), bar_rect.y + 3))
        # the three columns
        body = pygame.Rect(0, y, W, max(0, bar_rect.y - y))
        surface.fill(BG_PANEL, body)
        wa = min(int(W * 0.5), max(int(W * 0.36), self._grid_width(state) + 2 * PAD + BAR_W + 6))
        wb = int(W * 0.32)
        wc = W - wa - wb
        cols = {"d_sees": pygame.Rect(0, body.y, wa, body.h), "d_memory": pygame.Rect(wa, body.y, wb, body.h),
                "d_turns": pygame.Rect(wa + wb, body.y, wc, body.h)}
        for xx in (wa, wa + wb):
            pygame.draw.line(surface, RULE, (xx, body.y + 4), (xx, body.bottom - 4))
        inner = {n: pygame.Rect(r.x + PAD, r.y + 4, r.w - 2 * PAD, r.h - 8) for n, r in cols.items()}

        # a small picture of the game at the top of the last column, when there is room
        turns_rect = inner["d_turns"]
        if game is not None:
            for scale in (2, 1):
                pw, ph = NATIVE_W * scale, NATIVE_H * scale
                if turns_rect.w >= pw + 2 and turns_rect.h >= ph + 12 * self.lh:
                    surface.blit(self.scaled_game(game, (pw, ph)), (turns_rect.x, turns_rect.y))
                    pygame.draw.rect(surface, RULE, pygame.Rect(turns_rect.x, turns_rect.y, pw, ph), 1)
                    turns_rect = pygame.Rect(turns_rect.x, turns_rect.y + ph + GAP, turns_rect.w, turns_rect.h - ph - GAP)
                    break
        inner["d_turns"] = turns_rect

        sees = self.detail_sees_lines(state, self.text_width(inner["d_sees"]))
        memory = self.detail_memory_lines(state, self.text_width(inner["d_memory"]))
        turns = self.detail_turn_lines(state, self.text_width(inner["d_turns"]), selected_turn, now)
        outer = surface.get_clip()
        surface.set_clip(body)
        for name, title, lines in (("d_sees", "HARNESS SEES", sees), ("d_memory", "GOALS AND MEMORY", memory), ("d_turns", "TURNS", turns)):
            self._panel(surface, name, inner[name], title, lines, view.scroll_of(name), key="wheel", focus=view.focus == name,
                        title_color=HEAD if view.focus == name else DIM)
        surface.set_clip(outer)


def frame_surface(width: int, height: int, rgb: bytes) -> pygame.Surface:
    """A game frame from raw RGB bytes, at the game's own size (the painter scales it)."""
    return pygame.image.frombuffer(rgb, (width, height), "RGB").copy()
