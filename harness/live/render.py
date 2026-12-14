"""Drawing the watch window: the game on the left, the thought log on the right.

Both the live window and the finished-trial viewer draw through ``Painter.draw`` from a
``PanelState``. Nothing here opens a window: it draws on whatever surface it is given,
so it can be tested with SDL's dummy video driver and saved to a PNG.

The window can be any size from ``MIN_SIZE`` up. ``compute_layout`` works out the
rectangles from the size of the surface it is drawn on. Layout at 1280x720, the default::

    +----------------------------+--------------------------------+
    | game, 3x (720x480)         | header                         |
    |                            | status: thinking... 7.2 s      |
    +----------------------------+ GOALS / MILESTONES | MODEL     |
    | PARTY: icon, level, HP     +--------------------------------+
    | bar, status; the foe at    | THOUGHTS                       |
    | the right in a battle      |   Turn 42  reasoning, actions, |
    +----------------------------+            note, result        |
    | DIALOGUE, the last talk,   |   Turn 43  ...                 |
    | over TURNS, one line each  |   Turn 44  (typing out live)   |
    | | HARNESS SEES, MEMORY     |                                |
    +----------------------------+--------------------------------+

The party row sits right under the picture because that is where the eye is: up to six
cells (a 32 px icon read from the ROM, name, level, an HP bar that is green, yellow or red,
the HP numbers, a coloured tag for poison, burn, sleep, paralysis or freeze; a fainted member
is grey with FNT). In a battle the opposing Pokémon is a cell at the right end of the row, with
its HP as a percent as the game's own bar shows it. The row wraps onto a second line when the
picture is narrow (the minimum size), and it always reserves room for a full team and a foe, so
the panels under it do not jump when a battle starts. The goals, the milestones with the turn
each was reached, and the model's numbers (context used, reading and writing speed, seconds per
turn, tokens, reply problems) are small boxes in the right-hand panel under the status line,
where the width is: the strip under the picture is only 720 px wide and has no room left. They
grow with the window's height, and each scrolls and says "more: Tab" when its text does not fit.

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
three columns, what the harness sees, the goals, milestones, model numbers and whole memory, and
the turns in full, with the party row under the header.

The dialogue panel (WP8.8) sits right under the party row, at the left of the strip, above the
turn list (it takes ``DIALOGUE_SHARE`` of that column's rows, at least ``DIALOGUE_MIN_ROWS``): next
to the picture, where the eye is, and never at the cost of the thought log. It shows the last
conversation box by box as the loop's ``text_box`` events bring it in (live, while the buttons are
pressed, not only at the end of a turn), the newest box bright and the earlier ones dimmer, and
keeps it until the next conversation begins, so a viewer who looked away can still read it. It
always takes its room, so nothing jumps when the first words are said, and scrolls like the other
panels. The detail view has the trial's whole record of text, with turn numbers, under the turn
list in its last column.

The thought log is a running list of the last turns, newest at the bottom: for each turn
its number, the reasoning in full, the actions, what was written to memory and the result.
It scrolls up as turns pass and can be scrolled back. The live entry fills in as the reply
streams in. The status line sits above the log, never inside it, so the log never has to
move for it.
"""
from __future__ import annotations

import io
import json
import math
import os
import re
from dataclasses import dataclass, field
from typing import NamedTuple, Sequence

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame  # noqa: E402

from harness.core.interfaces import TeamMember  # noqa: E402
from harness.core.memory import aside_text  # noqa: E402
from harness.core.reply import action_from_json, action_text  # noqa: E402
from harness.live.protocol import speed_label  # noqa: E402
from harness.live.state import MemChange, ModelStats, PanelState, ThoughtEntry, TurnLine  # noqa: E402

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
SMALL_PX = 12  # the party row's own, smaller type
BIG_PX = 26  # the banner over the game while paused or while the person plays
PARTY_CELL_H = 58  # one party cell: icon, name, level, HP bar, HP numbers
PARTY_CELL_MAX_W = 120
PARTY_CELL_MIN_W = 100  # narrower than this and the row wraps onto another line
PARTY_SLOTS = 7  # six party members and one opposing Pokémon: what the row always has room for
PARTY_NOTE_H = 26  # the row's height when it only says the party was not recorded
ICON_PX = 32
INFO_ROW_PX = 80  # the goals / model boxes get one text row for every this many pixels of window height
INFO_MIN_ROWS = 7
INFO_MAX_ROWS = 10  # a taller window gives the thought log the rest
DIALOGUE_SHARE = 0.62  # of the rows at the left of the strip under the game: the dialogue; the turn list gets the rest
DIALOGUE_MIN_ROWS = 3  # heading included
DETAIL_TEXT_SHARE = 0.45  # of the detail view's last column (under its picture): the record of text; the turns get the rest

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
BG_CELL = (30, 34, 44)
BG_FOE = (46, 30, 36)
HP_BACK = (14, 16, 22)
HP_GREEN = (88, 200, 112)
HP_YELLOW = (236, 196, 76)
HP_RED = (232, 84, 84)
FAINT_GREY = (96, 100, 112)
STATUS_TAGS = {  # condition name -> (tag, tag colour)
    "poison": ("PSN", (178, 108, 214)),
    "bad poison": ("PSN", (150, 82, 190)),
    "burn": ("BRN", (240, 128, 52)),
    "sleep": ("SLP", (120, 142, 190)),
    "paralysis": ("PAR", (232, 204, 60)),
    "freeze": ("FRZ", (96, 208, 232)),
}

STATUS_COLORS = {"thinking": WARN, "pressing": GOOD, "invalid": BAD, "error": BAD, "done": HEAD, "idle": DIM}

HELP_LINES = (
    "Space          pause or resume the run (it holds before the next turn)",
    "N              while paused: play one turn, then pause again",
    "F2             take the controls (pauses the run) / give them back",
    "  playing:     arrows, Z = A, X = B, Enter = START, Backspace = SELECT",
    "G              edit the model's goals (Ctrl+Enter saves, Esc cancels)",
    "Shift+G        edit the model's side goals (runs with the side_goals switch)",
    "P              edit the pinned goals: only you can change them (Ctrl+Enter saves, Esc cancels)",
    "H              type a hint for the next prompt (Enter sends)",
    "T              tips: list them (on/off, where, turns left, shown now); A add, E edit, Space on/off, Del remove,",
    "                 L the tip library (tips/); every change applies before the next turn and marks the trial assisted",
    "C              send a command to the game, such as a cheat (Enter sends; 'help' lists them)",
    "I              inspector: the last turn's prompt, reply, stuck status and press details",
    "S              story: the model's short account of each stretch of play (runs with [story] enabled)",
    "+ / -          faster / slower (x0.5 ... x16, max); reading pauses on text get shorter above x2, none at max",
    "F5             save: a checkpoint at the end of this turn, or now while paused",
    "Ctrl+Q         save and stop: a checkpoint at the end of this turn (now while paused), then the run ends",
    "Tab            detail view: the whole window shows the text in full; Tab again to leave",
    "F11            full screen on / off (the window can also be resized or maximised)",
    "Mouse wheel    scroll the panel under the pointer, three lines a notch",
    "PgUp / PgDn    scroll the thought log (the column under the pointer in the detail view)",
    "Up / Down      scroll that panel three lines",
    "Home / End     its oldest line / back to the newest",
    "[ / ]          detail view: choose the previous / next column",
    "F1             this help",
    "Esc            give the controls back while playing; otherwise close the window (the run goes on, unpaused)",
)
VIEWER_HELP_LINES = (
    "Left / Right   previous / next turn",
    "PageUp / Down  ten turns back / forward",
    "Home / End     first / last turn",
    "Tab            detail view: the whole window shows the text in full; Tab again to leave",
    "I              inspector: this turn's prompt, reply, stuck status and press details",
    "S              story: the short account of each stretch of play, up to this turn",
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
    frac: float | None = None  # a bar behind the line, this share of the width wide (the context used)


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
    party: pygame.Rect = field(default_factory=lambda: pygame.Rect(0, 0, 0, 0))  # the party row, right under the picture


def party_grid(width: int) -> tuple[int, int]:
    """Columns and rows of the party row for ``width`` pixels: room for a full team and a foe, wrapping
    onto more lines when the cells would get narrower than ``PARTY_CELL_MIN_W``."""
    cols = max(1, min(PARTY_SLOTS, width // PARTY_CELL_MIN_W))
    return cols, math.ceil(PARTY_SLOTS / cols)


def party_height(width: int, recorded: bool = True) -> int:
    """How tall the party row is for ``width`` pixels: always room for a full team and a foe, so the
    panels under it never move; one short line when the party was not recorded."""
    return party_grid(width)[1] * PARTY_CELL_H + 6 if recorded else PARTY_NOTE_H


def party_cells(width: int, members: int, foes: int) -> list[pygame.Rect]:
    """The cells of the party row, relative to its top left: the party in order from the left, the
    opposing Pokémon (if any) at the right end of the row (the end of the last line when it wraps)."""
    cols, rows = party_grid(width)
    out: list[pygame.Rect] = []
    if rows == 1:
        cell_w = min(PARTY_CELL_MAX_W, width // max(1, members + foes))
        out += [pygame.Rect(i * cell_w, 0, cell_w, PARTY_CELL_H) for i in range(members)]
        out += [pygame.Rect(width - (foes - j) * cell_w, 0, cell_w, PARTY_CELL_H) for j in range(foes)]
        return out
    cell_w = min(PARTY_CELL_MAX_W, width // cols)
    slots = cols * rows
    spots = list(range(members)) + [slots - foes + j for j in range(foes)]
    return [pygame.Rect((i % cols) * cell_w, (i // cols) * PARTY_CELL_H, cell_w, PARTY_CELL_H) for i in spots]


def compute_layout(size: tuple[int, int], party: bool = True) -> Layout:
    """The rectangles for a window of ``size``. ``party`` says whether the party row has a team to
    show (False: it is one thin line saying so)."""
    width, height = size
    scale = pick_scale(width, height)
    gw, gh = NATIVE_W * scale, NATIVE_H * scale
    game = pygame.Rect(0, 0, gw, gh)
    panel = pygame.Rect(gw, 0, max(0, width - gw), height)
    top = min(height, gh + 4)
    party_rect = pygame.Rect(0, top, gw, min(party_height(gw, party), max(0, height - top)))
    top = party_rect.bottom
    bottom = pygame.Rect(0, top, gw, max(0, height - top))
    columns = gw >= COLUMNS_FROM
    turns_w = int(gw * 0.4) if columns else int(gw * 7 / 12)
    turns = pygame.Rect(0, top, turns_w, bottom.h)
    strip = pygame.Rect(turns_w, top, gw - turns_w, bottom.h)
    return Layout(size, scale, game, panel, bottom, turns, strip, columns, party_rect)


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


DETAIL_PANELS = ("d_sees", "d_memory", "d_turns", "d_text")
INSPECT_PANELS = ("i_prompt", "i_details")


class ViewState:
    """Which view is showing and how far each panel is scrolled. ``inspect`` (the inspector,
    key I) is shown instead of the normal or the detail view while it is on."""

    def __init__(self) -> None:
        self.detail = False
        self.inspect = False
        self.story = False  # the story view (key S); shown instead of any other while it is on
        self.focus = DETAIL_PANELS[0]  # the detail column that PgUp/PgDn scroll
        self.inspect_focus = INSPECT_PANELS[1]
        self.scrolls: dict[str, LogScroll] = {
            "log": LogScroll(), "turns": LogScroll(), "sees": LogScroll("top"), "memory": LogScroll(),
            "d_sees": LogScroll("top"), "d_memory": LogScroll("top"), "d_turns": LogScroll(),
            "goals": LogScroll("top"), "milestones": LogScroll(), "model": LogScroll("top"),
            "dialogue": LogScroll(), "d_text": LogScroll(),
            "i_prompt": LogScroll("top"), "i_details": LogScroll("top"), "story": LogScroll(),
        }

    @property
    def target(self) -> str:
        """The panel the keys scroll."""
        if self.story:
            return "story"
        if self.inspect:
            return self.inspect_focus
        return self.focus if self.detail else "log"

    def shows(self, name: str) -> bool:
        """Whether the panel ``name`` belongs to the view that is showing."""
        if self.story:
            return name == "story"
        if self.inspect:
            return name.startswith("i_")
        return name.startswith("d_") if self.detail else not name.startswith(("d_", "i_", "story"))

    def scroll_of(self, name: str) -> LogScroll:
        return self.scrolls[name]

    def cycle_focus(self, step: int) -> None:
        if self.inspect:
            self.inspect_focus = INSPECT_PANELS[(INSPECT_PANELS.index(self.inspect_focus) + step) % len(INSPECT_PANELS)]
            return
        self.focus = DETAIL_PANELS[(DETAIL_PANELS.index(self.focus) + step) % len(DETAIL_PANELS)]

    def toggle_story(self) -> None:
        self.story = not self.story
        if self.story:
            self.inspect = False
            self.scrolls["story"].to_bottom()

    def toggle_inspect(self) -> None:
        self.story = False
        self.inspect = not self.inspect
        if self.inspect:
            for name in INSPECT_PANELS:
                self.scrolls[name].to_top()


@dataclass
class EditorView:
    """An open text editor of the watch window, as the painter draws it."""

    title: str
    text: str
    help: str
    multiline: bool = False
    result: list[str] = field(default_factory=list)  # lines shown under the text (a command's answer)
    caret: int | None = None  # index into text where typing goes; None means the end


@dataclass
class TipsPanelView:
    """The tips panel of the watch window (WP8.29), as the painter draws it: a title, a help line, rows of
    (head, text, colour), the row under the cursor, and notes under the list (library problems, a notice)."""

    title: str
    help: str
    rows: list[tuple[str, str, Color]] = field(default_factory=list)
    selected: int | None = None
    empty: str = ""
    notes: list[str] = field(default_factory=list)


class EditorRow(NamedTuple):
    """One drawn row of an editor's text: a slice of one line of the text, wrapped to the box."""

    line: int  # which line of the text (0 from the top)
    start: int  # index of the slice's first character in the whole text
    text: str  # the slice, every character kept (spaces included)
    prefix: str  # "N. " or "> " on a line's first row, blanks on the rest
    last: bool  # the last row of its line


class Painter:
    def __init__(self) -> None:
        pygame.font.init()
        path = pygame.font.match_font("dejavusansmono,liberationmono,couriernew,monospace")
        self.font = pygame.font.Font(path, FONT_PX)
        self.bold = pygame.font.Font(path, FONT_PX)
        self.bold.set_bold(True)
        self.small = pygame.font.Font(path, SMALL_PX)
        self.small_bold = pygame.font.Font(path, SMALL_PX)
        self.small_bold.set_bold(True)
        self.big_font = pygame.font.Font(path, BIG_PX)  # the PAUSED / YOU ARE PLAYING banner
        self.big_font.set_bold(True)
        self.slh = self.small.get_linesize() + 1
        self.lh = self.font.get_linesize() + 1
        self.cw = self.font.size("M")[0]
        self._cache: dict[tuple, pygame.Surface] = {}
        self._small_cache: dict[tuple, pygame.Surface] = {}
        self._icon_cache: dict[tuple, pygame.Surface | None] = {}
        self._widths: dict[str, int] = {}
        self._entry_cache: dict[int, tuple[ThoughtEntry, int, int, list[LogLine]]] = {}
        self._turn_cache: dict[tuple, tuple[TurnLine, list[LogLine]]] = {}
        self._scaled: tuple[pygame.Surface, tuple[int, int], pygame.Surface] | None = None
        self.log_rows = 1  # lines the log area held at the last draw
        self.layout = compute_layout(WINDOW_SIZE)
        self.regions: dict[str, pygame.Rect] = {}  # the scrollable panels as last drawn, for the mouse
        self._editor_top = 0  # first editor row drawn (the editor scrolls to keep its caret in view)
        self._tips_top = 0  # first tips-panel line drawn (scrolled to keep the selected tip in view)
        self._editor_hit: tuple[pygame.Rect, int, list[EditorRow]] | None = None  # field, text x, drawn rows

    # --------------------------------------------------------------- text

    def text_surface(self, text: str, color: Color, bold: bool = False) -> pygame.Surface:
        key = (text, color, bold)
        surf = self._cache.get(key)
        if surf is None:
            if len(self._cache) > 3000:
                self._cache.clear()
            surf = self._cache[key] = (self.bold if bold else self.font).render(text or " ", True, color)
        return surf

    def small_surface(self, text: str, color: Color, bold: bool = False) -> pygame.Surface:
        key = (text, color, bold)
        surf = self._small_cache.get(key)
        if surf is None:
            if len(self._small_cache) > 1500:
                self._small_cache.clear()
            surf = self._small_cache[key] = (self.small_bold if bold else self.small).render(text or " ", True, color)
        return surf

    def small_fit(self, text: str, width: int) -> str:
        if self.small.size(text)[0] <= width:
            return text
        while text and self.small.size(text + "…")[0] > width:
            text = text[:-1]
        return text + "…"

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
                    # Start from about two lines' worth, never the whole word: a 23,000-character word (a broken
                    # server's reply, Nov 29, 2026) measured whole at every step froze the window.
                    take = min(len(word), max(2, 2 * width // max(1, self.cw)))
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
        editor: EditorView | None = None,
        record: dict | None = None,
        tips_panel: TipsPanelView | None = None,
    ) -> None:
        """Draw the window on ``surface`` (its size decides the layout). ``game`` is the game's own
        picture at any size; it is scaled here. ``bar`` is the hint line, or several of different
        lengths from which the longest that fits is shown. ``editor`` is an open text editor, drawn
        over everything; ``record`` is the turn record (``TurnRecord.to_json``) the inspector shows."""
        view = view or ViewState()
        surface.set_clip(None)
        surface.fill(BG)
        self.regions = {}
        if view.story:
            from harness.live.story_view import EMPTY_LIVE, EMPTY_VIEWER, draw_story

            draw_story(self, surface, state, now, bar, view, EMPTY_VIEWER if state.mode_label == "viewing" else EMPTY_LIVE)
        elif view.inspect:
            self._draw_inspect(surface, state, record, now, bar, view)
        elif view.detail:
            self._draw_detail(surface, state, game, now, selected_turn, bar, view)
        else:
            self.layout = compute_layout(surface.get_size(), state.team is not None)
            self._draw_game(surface, state, game, bar)
            self._draw_party(surface, state, self.layout.party)
            self._draw_panel(surface, state, now, selected_turn, view)
            self._draw_bottom(surface, state, selected_turn, now, view)
        self._editor_hit = None
        if tips_panel is not None:
            self._draw_tips(surface, tips_panel)
        if editor is not None:
            self._draw_editor(surface, editor)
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
        if state.quit_requested:
            return "STOPPING", WARN
        if state.control:
            return ("YOU ARE PLAYING", GOOD) if state.blocked else ("YOU ARE PLAYING after this turn", GOOD)
        if state.stepping:
            return "STEPPING one turn", WARN
        if state.paused:
            return ("PAUSED", BAD) if state.blocked else ("PAUSING at the end of this turn", WARN)
        return None

    def banner(self, state: PanelState) -> tuple[str, str, Color] | None:
        """The band across the top of the game while the run is paused or the person plays:
        (headline, what the keys do, colour)."""
        if state.ended:
            if state.end_banner is None:
                return None
            head, text, ok = state.end_banner
            return head, text, GOOD if ok else BAD
        if state.quit_requested:
            return "STOPPING", "Saving and stopping now…" if state.blocked else "Saving and stopping after this turn…", WARN
        if state.control:
            keys = "arrows move · Z = A · X = B · Enter = START · Backspace = SELECT · F2 give back"
            if state.blocked:
                return "YOU ARE PLAYING", keys, GOOD
            return "YOU ARE PLAYING after this turn", "the run holds when the model's turn is over; " + keys, GOOD
        if state.stepping:
            return "STEPPING", "one turn, then paused again", WARN
        if state.paused:
            if state.blocked:
                return "PAUSED", "Space resume · N one turn · F2 play · G goals · H hint · C command", BAD
            return "PAUSING", "the run holds at the end of this turn", WARN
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
        banner = self.banner(state)
        if banner is not None:
            self._draw_banner(surface, area, *banner)
        elif state.ended:
            label = self.text_surface(" FINISHED ", HEAD, True)
            back = pygame.Surface((label.get_width() + 4, label.get_height() + 4), pygame.SRCALPHA)
            back.fill((0, 0, 0, 200))
            surface.blit(back, (PAD, PAD))
            surface.blit(label, (PAD + 2, PAD + 2))

    def _draw_banner(self, surface: pygame.Surface, area: pygame.Rect, head: str, keys: str, color: Color) -> None:
        """A band across the top of ``area``: a coloured edge, the headline in large letters, the keys under it."""
        big = self.big_font.render(head, True, color)
        lines = self.wrap(keys, area.w - 2 * PAD)
        height = big.get_height() + len(lines) * self.lh + 12
        band = pygame.Surface((area.w, height), pygame.SRCALPHA)
        band.fill((0, 0, 0, 215))
        surface.blit(band, area.topleft)
        surface.fill(color, pygame.Rect(area.x, area.y + height - 3, area.w, 3))
        surface.blit(big, (area.x + PAD, area.y + 4))
        y = area.y + 4 + big.get_height()
        for line in lines:
            surface.blit(self.text_surface(line, TEXT), (area.x + PAD, y))
            y += self.lh

    # ---------------------------------------------------------- the party row

    def icon_surface(self, state: PanelState, key: str | None, fainted: bool) -> pygame.Surface | None:
        """The icon for ``key`` as a surface (greyed and darkened when ``fainted``), or None without a picture."""
        png = state.icons.get(key) if key is not None else None
        if not png:
            return None
        ck = (key, len(png), hash(png), fainted)
        if ck in self._icon_cache:
            return self._icon_cache[ck]
        try:
            surf = pygame.image.load(io.BytesIO(png), "icon.png")
        except (pygame.error, ValueError):
            surf = None
        if surf is not None:
            try:
                surf = surf.convert_alpha()  # needs a video mode; a PNG with alpha draws fine without
            except pygame.error:
                pass
        if surf is not None and fainted:
            surf = surf.copy()
            for x in range(surf.get_width()):
                for y in range(surf.get_height()):
                    r, g, b, a = surf.get_at((x, y))
                    grey = int((r * 3 + g * 6 + b) / 10 * 0.55)
                    surf.set_at((x, y), (grey, grey, grey, a))
        if len(self._icon_cache) > 600:
            self._icon_cache.clear()
        self._icon_cache[ck] = surf
        return surf

    @staticmethod
    def hp_color(hp: int, hp_max: int) -> Color:
        share = hp / hp_max if hp_max else 0.0
        return HP_GREEN if share > 0.5 else HP_YELLOW if share > 0.2 else HP_RED

    def _tag(self, surface: pygame.Surface, text: str, color: Color, right: int, bottom: int) -> None:
        """A small coloured label whose bottom right corner is at (``right``, ``bottom``)."""
        label = self.small_surface(text, (14, 16, 22), True)
        box = pygame.Rect(0, 0, label.get_width() + 4, label.get_height())
        box.bottomright = (right, bottom)
        pygame.draw.rect(surface, color, box, border_radius=2)
        surface.blit(label, (box.x + 2, box.y))

    def _draw_member(self, surface: pygame.Surface, state: PanelState, rect: pygame.Rect, m: TeamMember, foe: bool = False) -> None:
        """One party cell: icon (with a status tag over its corner), name, level, HP bar and numbers."""
        card = rect.inflate(-4, -2)
        pygame.draw.rect(surface, BG_FOE if foe else BG_CELL, card, border_radius=4)
        text_color = FAINT_GREY if m.fainted else TEXT
        icon = self.icon_surface(state, m.icon_key, m.fainted)
        ix, iy = card.x + 3, card.y + 3
        if icon is not None:
            surface.blit(icon, (ix, iy))
        else:
            pygame.draw.rect(surface, HP_BACK, (ix, iy, ICON_PX, ICON_PX), border_radius=4)
            q = self.small_surface("?", DIM, True)
            surface.blit(q, q.get_rect(center=(ix + ICON_PX // 2, iy + ICON_PX // 2)))
        tags = [STATUS_TAGS.get(name, (name[:3].upper(), DIM)) for name in m.status]
        if m.fainted:
            tags = [("FNT", (150, 154, 168))]
        if tags:
            self._tag(surface, tags[0][0], tags[0][1], ix + ICON_PX, iy + ICON_PX)
        tx = ix + ICON_PX + 4
        tw = card.right - 3 - tx
        surface.blit(self.small_surface(self.small_fit(m.name, tw), text_color, True), (tx, card.y + 3))
        egg = m.hp_max <= 0 and m.level <= 0
        if not egg:
            level = self.small_surface(f"Lv {m.level}" if m.level else "", DIM if m.fainted else TEXT)
            surface.blit(level, (tx, card.y + 3 + self.slh))
        if len(tags) > 1:  # a second condition (rare): its tag beside the level
            self._tag(surface, tags[1][0], tags[1][1], card.right - 3, card.y + 3 + 2 * self.slh)
        if egg:
            return
        bar = pygame.Rect(card.x + 3, card.y + 3 + ICON_PX + 3, card.w - 6, 6)
        pygame.draw.rect(surface, HP_BACK, bar, border_radius=2)
        share = 0.0 if m.hp_max <= 0 else max(0.0, min(1.0, m.hp / m.hp_max))
        if share > 0 and not m.fainted:
            fill = pygame.Rect(bar.x, bar.y, max(2, int(bar.w * share)), bar.h)
            pygame.draw.rect(surface, self.hp_color(m.hp, m.hp_max), fill, border_radius=2)
        if foe:  # the game shows the opponent's HP as a bar only: a percent here, never exact numbers
            numbers = "?" if m.hp_max <= 0 else f"{max(1 if m.hp > 0 else 0, round(100 * m.hp / m.hp_max))}%"
        else:
            numbers = f"{m.hp}/{m.hp_max}"
        surface.blit(self.small_surface(numbers, DIM if m.fainted else TEXT), (bar.x, bar.bottom + 1))

    def _draw_party(self, surface: pygame.Surface, state: PanelState, area: pygame.Rect) -> None:
        """The party row in ``area`` (the opposing Pokémon at its right end during a battle)."""
        if area.w <= 0 or area.h <= 0:
            return
        outer = surface.get_clip()
        surface.set_clip(area.clip(outer))
        surface.fill(BG_BAR, area)
        if state.team is None:
            note = self.text_surface(self.fit("party: not recorded in this trial", area.w - 2 * PAD), DIM)
            surface.blit(note, (area.x + PAD, area.y + (area.h - note.get_height()) // 2))
        elif not state.team and not state.opposing:
            note = self.text_surface("no Pokémon yet", DIM)
            surface.blit(note, (area.x + PAD, area.y + 4))
        else:
            team, foes = list(state.team[:6]), list((state.opposing or ())[:1])
            cells = party_cells(area.w, len(team), len(foes))
            for rect, member, is_foe in zip(cells, team + foes, [False] * len(team) + [True] * len(foes)):
                self._draw_member(surface, state, rect.move(area.x, area.y + 3), member, is_foe)
        surface.set_clip(outer)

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
            if line.frac is not None:
                surface.fill(BG_SELECT, pygame.Rect(rect.x, y - 1, rect.w - BAR_W - 2, self.lh))
                surface.fill(BG_SELECT_HEAD, pygame.Rect(rect.x, y - 1, int((rect.w - BAR_W - 2) * max(0.0, min(1.0, line.frac))), self.lh))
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
        if e.kind == "character":
            title = ("Character sheet" if e.trigger != "reflection"
                     else f"Character sheet rewritten after turn {e.turn}")
        elif e.kind == "reflection":
            title = f"Looking back after turn {e.turn}" + (f"  ({e.trigger})" if e.trigger else "")
        elif e.kind == "manual":
            title = f"Turn {e.turn}  ·  played by a human"
        else:
            title = f"Turn {e.turn}"
        if e.latency_s is not None:
            title += f"  ·  {e.latency_s:.1f} s"
        out: list[LogLine] = [LogLine(self.fit(title, width), HEAD, True, BG_BAR)]

        for problem in e.problems:
            out += [LogLine(l, BAD) for l in wrap(problem)]
        if e.problems and e.invalid_raw:
            out += [LogLine(l, DIM) for l in wrap(e.invalid_raw, "got: ", "     ")[:3]]
        if e.kind == "character":  # the sheet, line by line, in the colour of the voice it gives the comments
            for line in e.sheet.splitlines():
                out += [LogLine(l, COMMENT) for l in wrap(line, "", "  ")]
            return out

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
        elif e.kind == "manual":
            out.append(LogLine("(no model call: the person at the window pressed the buttons)", DIM))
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
        if e.kind in ("turn", "manual"):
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
        for i, (text, color) in enumerate(self.header_lines(state, now, width)[:3]):  # the milestones have their own box
            surface.blit(self.text_surface(self.fit(text, width), color, i == 0), (x, y))
            y += self.lh
        y += 3
        pygame.draw.line(surface, RULE, (x, y), (x + width, y))
        y += GAP + 3
        y = self._draw_status_bar(surface, state, y, now)
        y = self._draw_info(surface, state, x, y, width, height, view)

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
            selected = selected_turn is not None and entry.kind in ("turn", "manual") and entry.turn == selected_turn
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

    # ------------------------------------- goals, milestones and model numbers

    @staticmethod
    def tokens_text(n: int | float) -> str:
        n = int(n)
        if n < 1000:
            return str(n)
        if n < 100_000:
            return f"{n / 1000:.1f}".removesuffix(".0") + "k"
        if n < 1_000_000:
            return f"{n / 1000:.0f}k"
        return f"{n / 1_000_000:.1f}M".replace(".0M", "M")

    def _pack(self, items: Sequence[str], width: int, color: Color, sep: str = " · ") -> list[LogLine]:
        """Short items side by side on lines that fit ``width``; one wider than a line is wrapped."""
        lines: list[str] = []
        current = ""
        for item in items:
            joined = item if not current else current + sep + item
            if current and self.width(joined) > width:
                lines.append(current)
                current = item
            else:
                current = joined
        if current:
            lines.append(current)
        return [LogLine(w, color) for line in lines for w in self.wrap(line, width, "", "  ")]

    def character_line(self, state: PanelState, width: int) -> list[LogLine]:
        """The short form of the character sheet (``help.character``): its first line, cut to one row; nothing
        when the run has none. The whole sheet is in the detail view's memory column."""
        sheet = str((state.knowledge or {}).get("character") or "").strip()
        if not sheet:
            return []
        return [LogLine(self.fit("Playing as: " + sheet.splitlines()[0], width), COMMENT)]

    def goal_lines(self, state: PanelState, width: int) -> list[LogLine]:
        goals = state.knowledge["goals"] if state.knowledge is not None else state.goals
        pinned = self.character_line(state, width) + self._pinned_lines(state, width)
        if not goals:
            text = "(none set yet)" if state.knowledge is not None else "(this run keeps no goals)"
            return pinned + [LogLine(text, DIM)] + self._side_goal_lines(state, width) + self._set_aside_lines(state, width)
        return pinned + [LogLine(l, TEXT) for i, g in enumerate(goals, 1) for l in self.wrap(g, width, f"{i}. ", "   ")] \
            + self._side_goal_lines(state, width) + self._set_aside_lines(state, width)

    def _pinned_lines(self, state: PanelState, width: int) -> list[LogLine]:
        """The goals the operator pinned, first and marked (nothing when there are none)."""
        pinned = (state.knowledge or {}).get("pinned")
        if not pinned:
            return []
        return [LogLine("Pinned by you:", WARN, True)] + [LogLine(l, WARN) for g in pinned for l in self.wrap(g, width, "* ", "  ")]

    def _set_aside_lines(self, state: PanelState, width: int) -> list[LogLine]:
        """The goals the model set aside, under the goals and dimmer than them (nothing when there are none)."""
        aside = (state.knowledge or {}).get("set_aside")
        if not aside:
            return []
        return [LogLine("Set aside:", DIM)] + [
            LogLine(l, DIM) for a in aside for l in self.wrap(f"{a.get('text', '')} (turn {a.get('turn')})", width, "- ", "  ")
        ]

    def _side_goal_lines(self, state: PanelState, width: int) -> list[LogLine]:
        """The side goals under the goals (nothing when the run keeps none)."""
        side = state.knowledge.get("side_goals") if state.knowledge is not None else state.side_goals
        if not side:
            return []
        return [LogLine("Side goals:", DIM)] + [LogLine(l, TEXT) for g in side for l in self.wrap(g, width, "- ", "  ")]

    def milestone_lines(self, state: PanelState, width: int) -> list[LogLine]:
        if not state.milestones:
            return [LogLine("(none yet)", DIM)]
        out: list[LogLine] = []
        for name in state.milestones:
            turn = state.milestone_turns.get(name)
            when = f"turn {turn}" if turn is not None else "at the start"
            out += [LogLine(l, GOOD) for l in self.wrap(f"{name}  {when}", width, "", "  ")]
        return out

    def model_lines(self, state: PanelState, width: int) -> list[LogLine]:
        """The model's numbers for the small box: short items packed side by side."""
        st = state.model_stats
        if st is None:
            return [LogLine("(not recorded in this trial)", DIM)]
        if not st.calls and not st.failed:
            return [LogLine("(no reply yet)", DIM)]
        out: list[LogLine] = []
        if st.last_in is not None:
            if state.context_window:
                share = st.last_in / state.context_window
                out.append(LogLine(f"context {self.tokens_text(st.last_in)} / {self.tokens_text(state.context_window)}  {round(100 * share)}%", TEXT, False, None, share))
            else:
                out.append(LogLine(f"last prompt {self.tokens_text(st.last_in)} tokens", TEXT))
        items: list[str] = []
        for label, rate in (("read", st.read_rate()), ("write", st.write_rate())):
            items.append(f"{label} {'~' if rate[1] else ''}{rate[0]:.0f} tok/s" if rate else f"{label} n/a")
        per_turn = st.seconds_per_turn()
        if per_turn is not None:
            items.append(f"{per_turn:.1f} s/turn")
        first = st.first_token()
        if first is not None:
            items.append(f"1st token {first:.1f} s")
        if st.turn_in or st.turn_out:
            items.append(f"turn in {self.tokens_text(st.turn_in)} out {self.tokens_text(st.turn_out)}")
        if st.total_in or st.total_out:
            items.append(f"total in {self.tokens_text(st.total_in)} out {self.tokens_text(st.total_out)}")
        out += self._pack(items, width, TEXT)
        problems = st.invalid or st.failed
        text = "no reply problems" if not problems else f"unusable {st.invalid}" + (f" (cut off {st.truncated})" if st.truncated else "") + f" · failed {st.failed}"
        out += [LogLine(l, WARN if problems else DIM) for l in self.wrap(text, width, "", "  ")]
        return out

    def model_detail_lines(self, state: PanelState, width: int) -> list[LogLine]:
        """The model's numbers in full, one to a line with what each is based on."""
        st = state.model_stats
        out: list[LogLine] = []

        def add(text: str, color: Color = TEXT, frac: float | None = None) -> None:
            lines = self.wrap(text, width, "", "   ")
            out.extend(LogLine(l, color, False, None, frac if i == 0 else None) for i, l in enumerate(lines))

        add(f"Model: {state.model or '(unknown)'}")
        add(f"Context window: {state.context_window:,} tokens" if state.context_window else "Context window: unknown (the server did not say)",
            TEXT if state.context_window else DIM)
        if st is None:
            add("(the model's numbers were not recorded in this trial)", DIM)
            return out
        if st.last_in is not None:
            used = f"Last prompt: {st.last_in:,} tokens"
            if st.last_cached:
                used += f" ({st.last_cached:,} of them from the server's cache)"
            if state.context_window:
                share = st.last_in / state.context_window
                used += f", {round(100 * share)}% of the context window"
                add(used, TEXT, share)
            else:
                add(used)
        else:
            add("Last prompt: not reported by the server", DIM)
        for label, rate, how in (("Reading the prompt", st.read_rate(), "prompt tokens per second"),
                                 ("Writing the reply", st.write_rate(), "tokens per second")):
            if rate is None:
                add(f"{label}: no speed known (the server gave no timings)", DIM)
            elif rate[1]:
                add(f"{label}: about {rate[0]:.0f} {how} (estimated from the call's own timing, not the server's)")
            else:
                add(f"{label}: {rate[0]:.0f} {how} (the server's own timings)")
        per_turn = st.seconds_per_turn()
        add(f"Model time per turn: {per_turn:.1f} s (mean of {st.turns} turns)" if per_turn is not None else "Model time per turn: unknown", TEXT if per_turn else DIM)
        first = st.first_token()
        add(f"First token after: {first:.1f} s (mean of {st.ttft_n} streamed calls)" if first is not None else "First token: not measured (the reply is not streamed)", TEXT if first else DIM)
        add(f"Last turn: {st.turn_in:,} tokens in, {st.turn_out:,} out")
        add(f"Total: {st.total_in:,} tokens in, {st.total_out:,} out, over {st.calls} calls")
        problems = st.invalid or st.failed
        add(f"Replies that could not be used: {st.invalid}" + (f" ({st.truncated} cut off by the token limit)" if st.truncated else ""), WARN if st.invalid else TEXT)
        add(f"Failed calls: {st.failed}", WARN if st.failed else TEXT)
        if not problems:
            out.append(LogLine("No reply problems so far.", DIM))
        return out

    def info_rows(self, height: int) -> int:
        """Text rows (headings included) the goals and model boxes get in a window ``height`` pixels tall."""
        return max(INFO_MIN_ROWS, min(INFO_MAX_ROWS, round(height / INFO_ROW_PX)))

    @staticmethod
    def _goal_rows(need_goals: int, need_miles: int, avail: int) -> tuple[int, int]:
        """Rows for the goals and the milestones (headings included): each gets what it needs when both
        fit; otherwise the goals, which say what the model is doing now, get at least 3/5 of the rows."""
        if need_goals + need_miles <= avail:
            return need_goals, need_miles
        a = max(min(need_goals, (avail * 3 + 2) // 5), avail - need_miles)
        a = max(2, min(a, avail - 2))
        return a, avail - a

    def _draw_info(self, surface: pygame.Surface, state: PanelState, x: int, y: int, width: int, height: int, view: ViewState) -> int:
        """Goals and milestones at the left, the model's numbers at the right, under the status line.
        Returns the y of what follows."""
        rows = self.info_rows(height)
        left_w = int((width - PAD) * 0.46)
        right_w = width - PAD - left_w
        probe = pygame.Rect(0, 0, left_w, 0)
        goals = self.goal_lines(state, self.text_width(probe))
        miles = self.milestone_lines(state, self.text_width(probe))
        a, b = self._goal_rows(len(goals) + 1, len(miles) + 1, rows)
        total_h = rows * self.lh + GAP + 4
        goals_rect = pygame.Rect(x, y, left_w, a * self.lh + 2)
        miles_rect = pygame.Rect(x, goals_rect.bottom + GAP, left_w, total_h - goals_rect.h - GAP)
        model_rect = pygame.Rect(x + left_w + PAD, y, right_w, total_h)
        n = len(state.milestones)
        self._panel(surface, "goals", goals_rect, "GOALS", self.goal_lines(state, self.text_width(goals_rect)), view.scroll_of("goals"))
        self._panel(surface, "milestones", miles_rect, f"MILESTONES ({n})" if n else "MILESTONES",
                    self.milestone_lines(state, self.text_width(miles_rect)), view.scroll_of("milestones"))
        self._panel(surface, "model", model_rect, "MODEL", self.model_lines(state, self.text_width(model_rect)), view.scroll_of("model"))
        pygame.draw.line(surface, RULE, (model_rect.x - PAD // 2, y + 2), (model_rect.x - PAD // 2, y + total_h - 2))
        y += total_h + 2
        pygame.draw.line(surface, RULE, (x, y), (x + width, y))
        return y + GAP

    # ------------------------------------------------------------ the dialogue

    @staticmethod
    def dialogue_rows(avail: int) -> int:
        """Rows (the heading included) the dialogue gets of the ``avail`` rows at the left of the strip."""
        return min(avail, max(DIALOGUE_MIN_ROWS, round(avail * DIALOGUE_SHARE)))

    def dialogue_lines(self, state: PanelState, width: int) -> list[LogLine]:
        """The conversation, box by box: each box starts with a mark, the newest is bright."""
        if not state.dialogue:
            return [LogLine("(nothing said yet)", DIM)]
        last = len(state.dialogue) - 1
        return [LogLine(l, TEXT if i == last else DIM) for i, box in enumerate(state.dialogue)
                for l in self.wrap(box, width, "› ", "  ")]

    def _draw_dialogue(self, surface: pygame.Surface, state: PanelState, rect: pygame.Rect, view: ViewState) -> None:
        title = "DIALOGUE" + (f" · {state.dialogue_note}" if state.dialogue_note else "")
        self._panel(surface, "dialogue", rect, title, self.dialogue_lines(state, self.text_width(rect)), view.scroll_of("dialogue"),
                    bleed=PAD)

    def text_seen_lines(self, state: PanelState, width: int) -> list[LogLine]:
        """The record of every box seen in the trial, with the turn it was shown in; a gap between conversations."""
        out: list[LogLine] = []
        shown: int | None = None  # the turn number is written where it changes and where a conversation starts
        for item in state.text_seen:
            if item.new and out:
                out.append(LogLine("", TEXT))
            turn = f"{item.turn:>4}  " if item.turn is not None and (item.new or item.turn != shown) else "      "
            shown = item.turn
            lines = self.wrap(item.text, width, turn, "      ")
            out += [LogLine(l, TEXT) for l in lines]
        if not out:
            out.append(LogLine("(no text seen yet)", DIM))
        return out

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
        for g in s.side_goals:
            out += wrap(g, TEXT, "side goal: ", "           ")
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
        # the dialogue, and the turn list under it
        left = pygame.Rect(PAD, L.bottom.y + 4, L.turns.w - 2 * PAD, L.bottom.h - 8)
        avail = max(0, (left.h - GAP) // self.lh)
        talk = pygame.Rect(left.x, left.y, left.w, self.dialogue_rows(avail) * self.lh + 2)
        self._draw_dialogue(surface, state, talk, view)
        pygame.draw.line(surface, RULE, (0, talk.bottom + GAP // 2), (L.turns.w - 1, talk.bottom + GAP // 2))
        pad_rect = pygame.Rect(left.x, talk.bottom + GAP, left.w, max(0, left.bottom - talk.bottom - GAP))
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
        what = {"goals": "goals", "side_goals": "side goals", "pinned": "pinned goals", "set_aside": "goals set aside",
                "character": "character sheet" if change.old is None else "character sheet rewritten",
                "added": f"wrote '{change.name}'", "replaced": f"rewrote '{change.name}'",
                "deleted": f"deleted '{change.name}'", "refused": f"refused '{change.name or ''}'",
                "archived": f"put away '{change.name}'", "restored": f"brought back '{change.name}' ({change.reason})",
                "place_added": f"noted on {change.place}", "place_replaced": f"renoted on {change.place}",
                "place_dropped": f"dropped a note on {change.place}"}.get(change.kind, change.kind)
        out = [LogLine(f"t{change.turn}  {what}" + (f" ({change.reason})" if change.kind == "refused" and change.reason else ""), HEAD, True)]

        def side(label: str, value, color: Color) -> None:
            if isinstance(value, (list, tuple)):
                text = "\n".join(f"{i}. {v}" for i, v in enumerate(value, 1)) or "(none)"
            else:
                text = str(value)
            out.extend(LogLine(l, color) for l in self.wrap(text, width, f"  {label}: ", "      "))

        new, old = change.new, change.old
        if change.kind == "set_aside":
            new = [aside_text(x) for x in new] if isinstance(new, list) else new
            old = [aside_text(x) for x in old] if isinstance(old, list) else old
        if change.kind in ("goals", "side_goals", "pinned", "set_aside", "added", "replaced", "restored", "place_added", "place_replaced") and new is not None:
            side("now", new, TEXT)
        if change.kind in ("goals", "side_goals", "pinned", "set_aside", "replaced", "deleted", "archived", "place_replaced", "place_dropped") and old is not None:
            side("was", old, DIM)
        if change.kind == "character":  # the whole sheet, line by line, then what it replaced
            for label, value, color in (("now", new, COMMENT), ("was", old, DIM)):
                if value:
                    out.append(LogLine(f"  {label}:", color))
                    for line in str(value).splitlines():
                        out.extend(LogLine(l, color) for l in self.wrap(line, width, "    ", "      "))
        return out

    def detail_memory_lines(self, state: PanelState, width: int) -> list[LogLine]:
        out: list[LogLine] = []

        def head(title: str) -> None:
            if out:
                out.append(LogLine("", TEXT))
            out.append(LogLine(title, HEAD, True))

        known = state.knowledge
        goals = known["goals"] if known is not None else state.goals
        if known is not None and str(known.get("character") or "").strip():   # help.character
            head("CHARACTER (the model's own sheet)")
            for line in str(known["character"]).splitlines():
                out.extend(LogLine(l, COMMENT) for l in self.wrap(line, width, "", "  "))
        if known is not None and known.get("pinned"):
            head("PINNED GOALS (set by you)")
            for g in known["pinned"]:
                out.extend(LogLine(l, WARN) for l in self.wrap(g, width, "* ", "  "))
        head("GOALS")
        if goals:
            for i, g in enumerate(goals, 1):
                out.extend(LogLine(l, TEXT) for l in self.wrap(g, width, f"{i}. ", "   "))
        else:
            out.append(LogLine("(none)" if known is not None else "(this run keeps no goals)", DIM))
        side_goals = known.get("side_goals") if known is not None else state.side_goals
        if side_goals:
            head("SIDE GOALS")
            for g in side_goals:
                out.extend(LogLine(l, TEXT) for l in self.wrap(g, width, "- ", "  "))
        if known is not None and known.get("set_aside"):
            head("GOALS SET ASIDE")
            for a in known["set_aside"]:
                out.extend(LogLine(l, DIM) for l in self.wrap(f"{a.get('text', '')} (turn {a.get('turn')})", width, "- ", "  "))
        head(f"MILESTONES ({len(state.milestones)})" if state.milestones else "MILESTONES")
        out.extend(self.milestone_lines(state, width))
        head("MODEL")
        out.extend(self.model_detail_lines(state, width))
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
        party = pygame.Rect(0, y, W, party_height(W, state.team is not None))
        self._draw_party(surface, state, party)
        y = party.bottom + 2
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
        # the turns, and under them the record of the text seen in the trial
        text_h = max(3 * self.lh, int(turns_rect.h * DETAIL_TEXT_SHARE))
        inner["d_turns"] = pygame.Rect(turns_rect.x, turns_rect.y, turns_rect.w, max(0, turns_rect.h - text_h - GAP))
        inner["d_text"] = pygame.Rect(turns_rect.x, inner["d_turns"].bottom + GAP, turns_rect.w,
                                      max(0, turns_rect.bottom - inner["d_turns"].bottom - GAP))

        sees = self.detail_sees_lines(state, self.text_width(inner["d_sees"]))
        memory = self.detail_memory_lines(state, self.text_width(inner["d_memory"]))
        turns = self.detail_turn_lines(state, self.text_width(inner["d_turns"]), selected_turn, now)
        seen = self.text_seen_lines(state, self.text_width(inner["d_text"]))
        outer = surface.get_clip()
        surface.set_clip(body)
        for name, title, lines in (("d_sees", "HARNESS SEES", sees), ("d_memory", "GOALS, MODEL AND MEMORY", memory), ("d_turns", "TURNS", turns),
                                   ("d_text", "TEXT SEEN IN THIS TRIAL", seen)):
            self._panel(surface, name, inner[name], title, lines, view.scroll_of(name), key="wheel", focus=view.focus == name,
                        title_color=HEAD if view.focus == name else DIM)
        surface.set_clip(outer)


    # ----------------------------------------------------------- the editors

    def _spans(self, row: str, width: int) -> list[tuple[int, int]]:
        """Slices (start, end) of ``row`` that together hold every character once, each at most ``width``
        pixels wide (trailing spaces do not count). A break goes after a space where it can, else inside a word."""
        spans: list[tuple[int, int]] = []
        start, n = 0, len(row)
        while True:
            if self.width(row[start:].rstrip(" ")) <= width:
                spans.append((start, n))
                return spans
            lo, hi = start + 1, n  # the most characters that fit, at least one
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if self.width(row[start:mid].rstrip(" ")) <= width:
                    lo = mid
                else:
                    hi = mid - 1
            end = lo
            if row[end] == " ":  # the word ends exactly at the edge: the spaces after it stay on this row
                while end < n and row[end] == " ":
                    end += 1
            else:
                k = row.rfind(" ", start, end)
                if k >= start:
                    end = k + 1
            spans.append((start, end))
            start = end

    def editor_rows(self, editor: EditorView, width: int) -> list[EditorRow]:
        """The editor's text as drawn rows, ``width`` pixels wide counting the "N. " prefix."""
        out: list[EditorRow] = []
        base = 0
        for i, row in enumerate(editor.text.split("\n"), 1):
            prefix = f"{i}. " if editor.multiline else "> "
            inner = max(width - self.width(prefix), 4 * self.cw)
            spans = self._spans(row, inner)
            for j, (a, b) in enumerate(spans):
                out.append(EditorRow(i - 1, base + a, row[a:b], prefix if j == 0 else " " * len(prefix), j == len(spans) - 1))
            base += len(row) + 1
        return out

    def editor_lines(self, editor: EditorView, width: int) -> list[LogLine]:
        """The text being typed, wrapped, with a numbered line per goal in a multi-line editor."""
        return [LogLine(r.prefix + r.text.rstrip(" "), TEXT) for r in self.editor_rows(editor, width)]

    @staticmethod
    def _caret_row(rows: list[EditorRow], caret: int) -> int:
        """Index of the row the caret is drawn on (at a soft wrap, the start of the lower row)."""
        for i, r in enumerate(rows):
            if r.start <= caret < r.start + len(r.text) or (r.last and caret == r.start + len(r.text)):
                return i
        return len(rows) - 1

    def editor_hit(self, pos: tuple[int, int]) -> int | None:
        """The index in the editor's text nearest the point ``pos`` (as of the last draw), or None when the
        point is not in the text field."""
        if self._editor_hit is None:
            return None
        field_rect, x, rows = self._editor_hit
        if not field_rect.collidepoint(pos) or not rows:
            return None
        row = rows[max(0, min(len(rows) - 1, (pos[1] - field_rect.y - 2) // self.lh))]
        text = row.text if row.last else row.text.rstrip(" ")
        rel = pos[0] - x - self.width(row.prefix)
        best = min(range(len(text) + 1), key=lambda k: abs(self.width(text[:k]) - rel))
        return row.start + best

    def tips_lines(self, panel: TipsPanelView, width: int) -> tuple[list[LogLine], list[int]]:
        """The tips panel's list, wrapped to ``width`` pixels: each row's head (with "> " on the selected
        one) and its text indented under it; and the index of each row's first line."""
        lines: list[LogLine] = []
        starts: list[int] = []
        if not panel.rows:
            lines += [LogLine(l, DIM) for l in self.wrap(panel.empty, width)]
        for i, (head, text, color) in enumerate(panel.rows):
            starts.append(len(lines))
            mark = "> " if i == panel.selected else "  "
            lines += [LogLine(l, color, i == panel.selected) for l in self.wrap(head, width, mark, "    ")]
            lines += [LogLine(l, color if color != GOOD else TEXT) for l in self.wrap(text, width, "    ", "    ")]
        for note in panel.notes:
            lines += [LogLine(l, WARN) for l in self.wrap(note, width, "", "  ")]
        return lines, starts

    def _draw_tips(self, surface: pygame.Surface, panel: TipsPanelView) -> None:
        W, H = surface.get_size()
        width = max(min(W - 2 * PAD, 260), min(W - 2 * PAD, max(720, int(W * 0.7))))
        inner = width - 2 * PAD
        lines, starts = self.tips_lines(panel, inner)
        helps = self.wrap(panel.help, inner)
        fixed = (1 + len(helps)) * self.lh + self.lh // 2 + 2 * PAD
        visible = max(1, min(len(lines), (H - 2 * PAD - fixed) // self.lh))
        height = min(H - 2 * PAD, fixed + visible * self.lh)
        box = pygame.Rect((W - width) // 2, max(PAD, (H - height) // 2), width, height)
        top = self._tips_top
        if panel.selected is not None and 0 <= panel.selected < len(starts):
            first = starts[panel.selected]
            last = (starts[panel.selected + 1] if panel.selected + 1 < len(starts) else len(lines)) - 1
            if first < top:
                top = first
            elif last >= top + visible:
                top = max(first, last - visible + 1) if last - first < visible else first
        top = self._tips_top = max(0, min(top, len(lines) - visible))
        outer = surface.get_clip()
        surface.set_clip(box)
        surface.fill(BG_BAR, box)
        pygame.draw.rect(surface, HEAD, box, 2)
        x, y = box.x + PAD, box.y + PAD
        surface.blit(self.text_surface(self.fit(panel.title, inner), HEAD, True), (x, y))
        y += self.lh
        for line in helps:
            surface.blit(self.text_surface(line, DIM), (x, y))
            y += self.lh
        y += self.lh // 2
        for line in lines[top:top + visible]:
            surface.blit(self.text_surface(line.text, line.color, line.bold), (x, y))
            y += self.lh
        surface.set_clip(outer)

    def _draw_editor(self, surface: pygame.Surface, editor: EditorView) -> None:
        W, H = surface.get_size()
        width = max(min(W - 2 * PAD, 260), min(W - 2 * PAD, max(640, int(W * 0.6))))
        inner = width - 2 * PAD
        rows = self.editor_rows(editor, inner - self.cw)
        result = [LogLine(l, WARN) for r in editor.result for l in self.wrap(r, inner, "", "  ")]
        helps = self.wrap(editor.help, inner)
        fixed = (1 + len(helps)) * self.lh + self.lh // 2 + 4 + 2 * PAD + ((self.lh // 2 + len(result) * self.lh) if result else 0)
        visible = max(1, min(len(rows), (H - 2 * PAD - fixed) // self.lh))
        height = min(H - 2 * PAD, fixed + visible * self.lh)
        box = pygame.Rect((W - width) // 2, max(PAD, min(H // 4, H - height - PAD)), width, height)
        caret = len(editor.text) if editor.caret is None else max(0, min(editor.caret, len(editor.text)))
        caret_row = self._caret_row(rows, caret)
        top = self._editor_top
        if caret_row < top:
            top = caret_row
        elif caret_row >= top + visible:
            top = caret_row - visible + 1
        top = self._editor_top = max(0, min(top, len(rows) - visible))
        shown = rows[top:top + visible]
        outer = surface.get_clip()
        surface.set_clip(box)
        surface.fill(BG_BAR, box)
        pygame.draw.rect(surface, HEAD, box, 2)
        x, y = box.x + PAD, box.y + PAD
        surface.blit(self.text_surface(self.fit(editor.title, inner), HEAD, True), (x, y))
        y += self.lh
        for line in helps:
            surface.blit(self.text_surface(line, DIM), (x, y))
            y += self.lh
        y += self.lh // 2
        field = pygame.Rect(x - 4, y - 2, inner + 8, len(shown) * self.lh + 4)
        surface.fill(BG_PANEL, field)
        self._editor_hit = (field, x, shown)
        for r in shown:
            surface.blit(self.text_surface(r.prefix + r.text.rstrip(" "), TEXT), (x, y))
            if r is rows[caret_row]:
                caret_x = x + self.width(r.prefix + r.text[: caret - r.start])
                surface.fill(GOOD, pygame.Rect(caret_x + 1, y + 1, max(2, self.cw // 2), self.lh - 3))
            y += self.lh
        if result:
            y += self.lh // 2
            for line in result:
                surface.blit(self.text_surface(line.text, line.color), (x, y))
                y += self.lh
        surface.set_clip(outer)

    # ---------------------------------------------------------- the inspector

    def _json_lines(self, value, width: int, color: Color = TEXT) -> list[LogLine]:
        text = json.dumps(value, indent=1, ensure_ascii=False) if not isinstance(value, str) else value
        return [LogLine(l, color) for l in self.wrap_keep(text, width, "   ")]

    def inspect_lines(self, record: dict | None, width_prompt: int, width_details: int) -> tuple[list[LogLine], list[LogLine]]:
        """The inspector's two columns for a turn record (``TurnRecord.to_json``): the prompt as sent, and
        everything else about the turn: the reply and thinking, the model calls with their numbers, the
        stuck detector's status, the presses with their details, what the operator did."""
        if record is None:
            none = [LogLine("(no turn has been written yet)", DIM)]
            return none, list(none)
        key = (id(record), record.get("turn"), width_prompt, width_details)
        cached = getattr(self, "_inspect_cache", None)
        if cached is not None and cached[0] == key and cached[1] is record:
            return cached[2], cached[3]
        extra = record.get("extra") if isinstance(record.get("extra"), dict) else {}
        manual = isinstance(record.get("intervention"), dict) and record["intervention"].get("kind") == "manual"

        prompt: list[LogLine] = []
        text = str(record.get("prompt") or "")
        if manual or not text:
            prompt.append(LogLine("(no model call: a human played this turn)" if manual else "(no prompt recorded)", DIM))
        for line in text.split("\n"):
            if line.startswith("=== ") and line.endswith(" ==="):
                prompt.append(LogLine(line, HEAD, True))
            elif line.startswith("## "):
                prompt.append(LogLine(line, WARN, True))
            else:
                prompt += [LogLine(l, TEXT) for l in self.wrap_keep(line, width_prompt, "  ")]

        out: list[LogLine] = []
        w = width_details

        def head(title: str) -> None:
            if out:
                out.append(LogLine("", TEXT))
            out.append(LogLine(title, HEAD, True))

        def body(value: str, color: Color = TEXT, prefix: str = "", indent: str = "  ") -> None:
            out.extend(LogLine(l, color) for l in self.wrap(value, w, prefix, indent))

        bits = [f"turn {record.get('turn')}", str(record.get("mode") or ""), f"frame {record.get('frame')}", str(record.get("time") or "")]
        head("TURN")
        body("  ·  ".join(b for b in bits if b))
        iv = record.get("intervention")
        if isinstance(iv, dict):
            body(f"intervention: {iv.get('kind')}: {iv.get('detail')}", WARN)
        if record.get("skipped"):
            body(f"skipped: {record.get('invalid_reason')}", BAD)

        if not manual:
            head("REPLY (raw)")
            body(str(record.get("reply_raw") or "(none)"), TEXT if record.get("reply_raw") else DIM)
            for i, attempt in enumerate(record.get("attempts") or [], 1):
                if isinstance(attempt, dict):
                    body(f"earlier reply {i} ({attempt.get('invalid_reason')}): {attempt.get('raw')}", BAD)
            head("THINKING")
            body(str(record.get("thinking") or "(none)"), DIMMER if record.get("thinking") else DIM)
            head("MODEL CALLS")
            body(f"total: {record.get('prompt_tokens')} tokens in, {record.get('completion_tokens')} out, "
                 f"{record.get('latency_s')} s" + ("  (cut off)" if record.get("truncated") else ""))
            for i, call in enumerate(extra.get("model_calls") or [], 1):
                out.extend(self._json_lines(call, w) if not isinstance(call, dict) else
                           [LogLine(f"call {i}", WARN, True)] + self._json_lines(call, w))

        head("ACTIONS AND RESULT")
        actions = ", ".join(_logged_action(a) for a in record.get("actions") or [] if isinstance(a, dict))
        n = record.get('presses_requested')
        body(f"asked: {actions or '(nothing)'}  ({n} press{'' if n == 1 else 'es'})")
        body(f"executed: {', '.join(_logged_action(b) for b in record.get('executed') or []) or '(nothing)'}")
        body(f"stop event: {record.get('stop_event') or 'none'}")
        body(f"feedback: {record.get('feedback') or '(none)'}")
        if extra.get("seen_text"):
            body("text that went by: " + " / ".join(str(t) for t in extra["seen_text"]), DIM)

        if manual and isinstance(extra.get("manual"), list):
            head("EACH PRESS (the operator's)")
            for i, press in enumerate(extra["manual"], 1):
                out.append(LogLine(f"press {i}: {press.get('button')}", WARN, True))
                out.extend(self._json_lines({k: v for k, v in press.items() if k != "button"}, w))
        elif "act_details" in extra:
            head("PRESS DETAILS (act_details)")
            out.extend(self._json_lines(extra.get("act_details"), w))

        if "stuck" in extra:
            head("STUCK DETECTOR")
            stuck = extra["stuck"]
            if isinstance(stuck, dict):
                for k, v in stuck.items():
                    out.extend(LogLine(l, TEXT) for l in self.wrap(f"{k}: {v if isinstance(v, str) else json_text(v)}", w, "", "    "))
            else:
                out.extend(self._json_lines(stuck, w))
        if record.get("nudge"):
            body("nudge shown: " + str(record["nudge"]), WARN)
        if extra.get("operator"):
            head("WHAT THE OPERATOR DID BEFORE THIS TURN")
            out.extend(self._json_lines(extra["operator"], w, WARN))
        if isinstance(extra.get("knowledge"), dict) and extra["knowledge"].get("changes"):
            head("MEMORY WRITES")
            out.extend(self._json_lines(extra["knowledge"]["changes"], w))
        if isinstance(extra.get("reflection"), dict):
            head("LOOKING BACK AFTER THIS TURN")
            info = extra["reflection"]
            if info.get("skipped"):
                body(f"skipped: {info['skipped']}", DIM)
            else:
                body(f"trigger: {info.get('trigger')}  ·  {info.get('prompt_tokens')} in, {info.get('completion_tokens')} out, {info.get('latency_s')} s")
                body("reply: " + str(info.get("raw") or "(none)"))
                if info.get("thinking"):
                    body("thinking: " + str(info["thinking"]), DIMMER)
                if info.get("prompt"):
                    out.append(LogLine("prompt:", DIM))
                    out += [LogLine(l, DIM) for l in self.wrap_keep(str(info["prompt"]), w, "  ")]
        self._inspect_cache = (key, record, prompt, out)
        return prompt, out

    def _draw_inspect(self, surface, state: PanelState, record: dict | None, now: float | None, bar, view: ViewState) -> None:
        W, H = surface.get_size()
        x, y = PAD, PAD
        turn = record.get("turn") if isinstance(record, dict) else None
        title = "INSPECTOR" + (f"  ·  turn {turn}" if turn is not None else "") + "  ·  " + (state.model or "(model)")
        surface.blit(self.text_surface(self.fit(title, W - 2 * PAD - 240), TEXT, True), (x, y))
        tag = self.run_tag(state)
        if tag is not None:
            label = self.text_surface(tag[0], tag[1], True)
            surface.blit(label, (W - PAD - label.get_width(), y))
        y += self.lh + 6
        pygame.draw.line(surface, RULE, (0, y), (W, y))
        y += 2
        bar_h = self.lh + 6
        bar_rect = pygame.Rect(0, H - bar_h, W, bar_h)
        surface.fill(BG_BAR, bar_rect)
        surface.blit(self.text_surface(self.pick_bar(bar, W - 2 * PAD), DIM), (PAD, bar_rect.y + 3))
        body = pygame.Rect(0, y, W, max(0, bar_rect.y - y))
        surface.fill(BG_PANEL, body)
        wa = W // 2
        pygame.draw.line(surface, RULE, (wa, body.y + 4), (wa, body.bottom - 4))
        rects = {"i_prompt": pygame.Rect(PAD, body.y + 4, wa - 2 * PAD, body.h - 8),
                 "i_details": pygame.Rect(wa + PAD, body.y + 4, W - wa - 2 * PAD, body.h - 8)}
        prompt, details = self.inspect_lines(record, self.text_width(rects["i_prompt"]), self.text_width(rects["i_details"]))
        outer = surface.get_clip()
        surface.set_clip(body)
        for name, title, lines in (("i_prompt", "PROMPT SENT (system and user, as logged)", prompt),
                                   ("i_details", "REPLY, MODEL CALLS, PRESSES, STUCK DETECTOR", details)):
            self._panel(surface, name, rects[name], title, lines, view.scroll_of(name), key="wheel",
                        focus=view.inspect_focus == name, title_color=HEAD if view.inspect_focus == name else DIM)
        surface.set_clip(outer)


def json_text(value) -> str:
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def frame_surface(width: int, height: int, rgb: bytes) -> pygame.Surface:
    """A game frame from raw RGB bytes, at the game's own size (the painter scales it)."""
    return pygame.image.frombuffer(rgb, (width, height), "RGB").copy()


def _logged_action(item) -> str:
    """An action or executed item of a turn record in the history's words (``UP x3``, ``walk to
    (3,4)``, ``go to "Mart"``); anything else as it was logged."""
    try:
        return action_text(action_from_json(item, "action"))
    except (ValueError, TypeError, KeyError):
        return str(item.get("button")) if isinstance(item, dict) and "button" in item else str(item)
