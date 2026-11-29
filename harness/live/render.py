"""Drawing the watch window: the game on the left, the thought log on the right.

Both the live window and the finished-trial viewer draw through ``Painter.draw`` from a
``PanelState``. Nothing here opens a window: it draws on whatever surface it is given,
so it can be tested with SDL's dummy video driver and saved to a PNG.

Layout (1280x720)::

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

The thought log is a running list of the last turns, newest at the bottom: for each turn
its number, the reasoning in full, the actions, what was written to memory and the result.
It scrolls up as turns pass and can be scrolled back (``LogScroll``). The live entry fills
in as the reply streams in. The status line sits above the log, never inside it, so the
log never has to move for it.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import NamedTuple, Sequence

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame  # noqa: E402

from harness.live.protocol import speed_label  # noqa: E402
from harness.live.state import PanelState, ThoughtEntry, TurnLine  # noqa: E402

WINDOW_SIZE = (1280, 720)
GAME_W, GAME_H = 720, 480
PANEL_X = GAME_W
PANEL_W = WINDOW_SIZE[0] - GAME_W
PAD = 12
FONT_PX = 15
GAP = 7  # pixels between sections
TURNS_W = 420  # width of the turn list under the game; the rest of that strip shows what the harness reads
ACCENT_W = 4  # the bar at the left edge of the selected or live entry
THINK_LINES_LIVE = 8  # lines of the model's own thinking kept while it streams in
THINK_LINES_DONE = 5  # and for a finished turn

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
    "PgUp / PgDn    scroll the thought log back / forward (also the mouse wheel)",
    "Up / Down      scroll the log three lines",
    "Home / End     oldest turn in the log / back to the newest",
    "F1             this help",
    "Esc            close the window (the run goes on without it)",
)
VIEWER_HELP_LINES = (
    "Left / Right   previous / next turn",
    "PageUp / Down  ten turns back / forward",
    "Home / End     first / last turn",
    "Up / Down      scroll the thought log (also the mouse wheel)",
    "Space          play through, about one turn a second",
    "number, Enter  jump to that turn",
    "F1             this help          Esc  close",
)

Line = tuple[str, tuple[int, int, int]]


class LogLine(NamedTuple):
    text: str
    color: tuple[int, int, int]
    bold: bool = False
    bg: tuple[int, int, int] | None = None


@dataclass
class Block:
    lines: list[Line]
    minimum: int
    priority: int = 0
    keep: str = "head"  # which end survives when the block is cut: "head" or "tail"
    heading: bool = False
    gap_before: bool = False


class LogScroll:
    """How far the thought log is scrolled back, in lines from the newest.

    New text at the bottom does not move a log that has been scrolled back: the offset
    grows with it, so what the person is reading stays where it is. At offset 0 the log
    follows the newest line."""

    def __init__(self) -> None:
        self.offset = 0
        self.total = 0  # lines in the log when it was last drawn
        self.rows = 1  # lines the log area holds

    def scroll(self, lines: int) -> None:
        """Positive scrolls back toward older turns, negative toward the newest."""
        self.offset = max(0, self.offset + lines)

    def page(self, direction: int) -> None:
        self.scroll(direction * max(1, self.rows - 2))

    def to_top(self) -> None:
        self.offset = 10**9

    def to_bottom(self) -> None:
        self.offset = 0

    def sync(self, total: int, rows: int) -> None:
        """Called by the painter with the log's size: keep a scrolled-back view anchored."""
        if self.offset > 0 and total > self.total:
            self.offset += total - self.total
        self.total, self.rows = total, max(1, rows)
        self.offset = max(0, min(self.offset, total - rows))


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
        self._entry_cache: dict[int, tuple[ThoughtEntry, int, int, list[LogLine]]] = {}
        self.log_rows = 1  # lines the log area held at the last draw

    # --------------------------------------------------------------- text

    def text_surface(self, text: str, color: tuple[int, int, int], bold: bool = False) -> pygame.Surface:
        key = (text, color, bold)
        surf = self._cache.get(key)
        if surf is None:
            if len(self._cache) > 3000:
                self._cache.clear()
            surf = self._cache[key] = (self.bold if bold else self.font).render(text or " ", True, color)
        return surf

    def width(self, text: str) -> int:
        return self.font.size(text)[0]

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

    # --------------------------------------------------------------- draw

    def draw(
        self,
        surface: pygame.Surface,
        state: PanelState,
        game: pygame.Surface | None,
        *,
        now: float | None = None,
        selected_turn: int | None = None,
        bar: str = "",
        help_lines: Sequence[str] | None = None,
        scroll: LogScroll | None = None,
    ) -> None:
        surface.fill(BG)
        self._draw_game(surface, state, game, bar, help_lines)
        self._draw_panel(surface, state, now, selected_turn, scroll or LogScroll())
        self._draw_bottom(surface, state, selected_turn, now)

    def _draw_game(self, surface, state, game, bar, help_lines) -> None:
        area = pygame.Rect(0, 0, GAME_W, GAME_H)
        if game is None:
            surface.fill(BG_BAR, area)
            msg = self.text_surface("no picture yet", DIM)
            surface.blit(msg, msg.get_rect(center=area.center))
        else:
            surface.blit(game, area)
        strip = pygame.Surface((GAME_W, self.lh + 6), pygame.SRCALPHA)
        strip.fill((0, 0, 0, 170))
        surface.blit(strip, (0, GAME_H - strip.get_height()))
        y = GAME_H - strip.get_height() + 3
        surface.blit(self.text_surface(self.fit(bar, GAME_W - 2 * PAD - (160 if state.held else 0)), DIM), (PAD, y))
        if state.held:
            held = self.text_surface("held: " + " ".join(state.held), GOOD, True)
            surface.blit(held, (GAME_W - PAD - held.get_width(), y))
        if state.paused or state.ended:
            if state.ended:
                label, color = "FINISHED", HEAD
            elif state.blocked:
                label, color = "PAUSED", BAD
            else:
                label, color = "PAUSING after the model replies", WARN
            tag = self.text_surface(" " + label + " ", color, True)
            back = pygame.Surface((tag.get_width() + 4, tag.get_height() + 4), pygame.SRCALPHA)
            back.fill((0, 0, 0, 200))
            surface.blit(back, (PAD, PAD))
            surface.blit(tag, (PAD + 2, PAD + 2))
        if help_lines:
            self._draw_help(surface, help_lines)

    def _draw_help(self, surface, help_lines) -> None:
        width = max(self.width(line) for line in help_lines) + 2 * PAD
        height = (len(help_lines) + 2) * self.lh
        box = pygame.Rect(0, 0, width, height)
        box.center = (GAME_W // 2, GAME_H // 2)
        pygame.draw.rect(surface, BG_BAR, box)
        pygame.draw.rect(surface, HEAD, box, 1)
        surface.blit(self.text_surface("Keys", HEAD, True), (box.x + PAD, box.y + self.lh // 2))
        for i, line in enumerate(help_lines):
            surface.blit(self.text_surface(line, TEXT), (box.x + PAD, box.y + int((i + 1.5) * self.lh)))

    # ------------------------------------------------------------- header

    def header_lines(self, state: PanelState, now: float | None, width: int = PANEL_W - 2 * PAD) -> list[Line]:
        where = " · ".join(p for p in (state.scenario, state.preset) if p)
        trial = f"trial {state.trial}" + (f"/{state.trials}" if state.trials and state.trials >= state.trial else "")
        bits = [trial, f"turn {state.turn}" + (f"/{state.budget}" if state.budget else "")]
        if state.elapsed_s is not None:
            seconds = int(state.elapsed_s)
            bits.append(f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}")
        if state.speed is not None:
            bits.append("speed " + speed_label(state.speed))
        milestones = ", ".join(state.milestones) if state.milestones else "none yet"
        reached = self.wrap(milestones, width, "milestones: ", "  ")[0]
        return [
            (state.model or "(model)", TEXT),
            (where, DIM),
            ("  ·  ".join(bits), TEXT),
            (reached, GOOD if state.milestones else DIM),
        ]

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
        x = PANEL_X + 1
        surface.fill(BG_BAR, pygame.Rect(x, y - 3, PANEL_W - 1, self.lh + 6))
        color = STATUS_COLORS.get(state.status_kind, TEXT)
        surface.fill(color, pygame.Rect(x, y - 3, ACCENT_W, self.lh + 6))
        text = self.fit(state.status_line(now), PANEL_W - 2 * PAD)
        surface.blit(self.text_surface(text, color, True), (PANEL_X + PAD, y))
        return y + self.lh + 6 + 4

    def _draw_panel(self, surface: pygame.Surface, state: PanelState, now: float | None,
                    selected_turn: int | None, scroll: LogScroll) -> None:
        area = pygame.Rect(PANEL_X, 0, PANEL_W, WINDOW_SIZE[1])
        surface.fill(BG_PANEL, area)
        pygame.draw.line(surface, RULE, (PANEL_X, 0), (PANEL_X, WINDOW_SIZE[1]))
        x = PANEL_X + PAD
        width = PANEL_W - 2 * PAD
        y = PAD
        for i, (text, color) in enumerate(self.header_lines(state, now)):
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
        rows = max(1, (WINDOW_SIZE[1] - (y + self.lh + 2) - PAD) // self.lh)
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
        y += self.lh + 2

        if not flat:
            surface.blit(self.text_surface("(no turns yet)", DIM), (x, y))
            return
        end = len(flat) - scroll.offset
        visible = flat[max(0, end - rows):end]
        for line, index in visible:
            entry = entries[index]
            selected = selected_turn is not None and entry.kind == "turn" and entry.turn == selected_turn
            live = selected_turn is None and entry.pending
            bg = line.bg
            if selected:
                bg = BG_SELECT_HEAD if line.bg is not None else BG_SELECT
            if bg is not None:
                surface.fill(bg, pygame.Rect(PANEL_X + 1, y - 1, PANEL_W - 1, self.lh))
            if selected or live:
                surface.fill(HEAD if selected else WARN, pygame.Rect(PANEL_X + 1, y - 1, ACCENT_W, self.lh))
            surface.blit(self.text_surface(self.fit(line.text, text_w), line.color, line.bold), (x + ACCENT_W + 4, y))
            y += self.lh

    # ----------------------------------------------- the strip under the game

    def _sees_blocks(self, s: PanelState, width: int) -> list[Block]:
        wrap = lambda text, prefix="", indent="": self.wrap(text, width, prefix, indent)  # noqa: E731
        blocks: list[Block] = [Block([("HARNESS SEES", HEAD)], 1, heading=True)]
        place = " · ".join(p for p in (s.mode, s.location) if p) or "(nothing yet)"
        blocks.append(Block([(l, TEXT) for l in wrap(place)][:2], 1, priority=3))
        if s.dialog_text:
            blocks.append(Block([(l, DIM) for l in wrap(s.dialog_text, "text: ", "      ")][:6], 2, priority=3))
        if s.goals:
            lines = [(l, TEXT) for g in s.goals for l in wrap(g, "goal: ", "      ")]
            blocks.append(Block(lines[:3], 1, priority=6))
        if s.nudge or s.hint:
            what = ("Hint: " + s.hint) if s.hint else f"Stuck level {s.stuck_level}: {s.nudge}"
            blocks.append(Block([(l, WARN) for l in wrap(what)][:3], 1, priority=2))
        if s.memory:
            tail = [(l, TEXT) for line in s.memory for l in wrap(line, "", "  ")]
            blocks.append(Block([(s.memory_title.upper(), HEAD)], 1, heading=True, gap_before=True))
            blocks.append(Block(tail[-8:], min(2, len(tail)), priority=5, keep="tail"))
        return blocks

    def allocate(self, blocks: list[Block], lines_available: int) -> list[list[Line]]:
        """Each block's visible lines. Minimums first, then the rest in priority order."""
        shown = [min(b.minimum, len(b.lines)) for b in blocks]
        spare = lines_available - sum(shown)
        for index in sorted(range(len(blocks)), key=lambda i: (blocks[i].priority, i)):
            want = len(blocks[index].lines) - shown[index]
            grant = max(0, min(want, spare))
            shown[index] += grant
            spare -= grant
        out: list[list[Line]] = []
        for block, count in zip(blocks, shown):
            lines = block.lines
            if count >= len(lines):
                out.append(list(lines))
            elif block.keep == "tail":
                part = list(lines[len(lines) - count:])
                if part:
                    part[0] = ("…" + part[0][0], part[0][1])
                out.append(part)
            else:
                part = list(lines[:count])
                if part:
                    part[-1] = (part[-1][0] + " …", part[-1][1])
                out.append(part)
        return out

    def turn_line_text(self, line: TurnLine) -> tuple[str, tuple[int, int, int]]:
        actions = line.actions if len(line.actions) <= 14 else line.actions[:13] + "…"
        mark = f" [{line.stop_event}]" if line.stop_event else ""
        return f"{line.turn:>4}  {actions:<14}  {line.result}{mark}", (BAD if line.skipped else TEXT)

    def _draw_bottom(self, surface: pygame.Surface, state: PanelState, selected_turn: int | None, now: float | None) -> None:
        top = GAME_H + 4
        surface.fill(BG_BAR, pygame.Rect(0, top, GAME_W, WINDOW_SIZE[1] - top))
        self._draw_turn_list(surface, state, selected_turn, now, top)
        pygame.draw.line(surface, RULE, (TURNS_W, top + 4), (TURNS_W, WINDOW_SIZE[1] - 4))
        x = TURNS_W + PAD
        width = GAME_W - x - PAD
        y0 = top + 4
        blocks = self._sees_blocks(state, width)
        gaps = sum(GAP for b in blocks if b.gap_before)
        lines_available = (WINDOW_SIZE[1] - y0 - 4 - gaps) // self.lh
        y = y0
        for block, lines in zip(blocks, self.allocate(blocks, lines_available)):
            if block.gap_before:
                y += GAP
            for text, color in lines:
                surface.blit(self.text_surface(self.fit(text, width), color, block.heading), (x, y))
                y += self.lh

    def _draw_turn_list(self, surface: pygame.Surface, state: PanelState, selected_turn: int | None,
                        now: float | None, top: int) -> None:
        width = TURNS_W - 2 * PAD
        surface.blit(self.text_surface("TURNS", HEAD, True), (PAD, top + 4))
        y0 = top + 4 + self.lh
        rows = (WINDOW_SIZE[1] - y0 - 4) // self.lh
        lines = list(state.turns)
        pending: str | None = None
        if selected_turn is None and state.turn and (not lines or lines[-1].turn < state.turn) and state.ended is None:
            pending = f"{state.turn:>4}  {state.status_line(now)}"
        shown = lines[-(rows - (1 if pending else 0)):] if rows > 0 else []
        y = y0
        for line in shown:
            if selected_turn is not None and line.turn == selected_turn:
                surface.fill(BG_SELECT, pygame.Rect(0, y - 1, TURNS_W - 1, self.lh))
            text, color = self.turn_line_text(line)
            surface.blit(self.text_surface(self.fit(text, width), color), (PAD, y))
            y += self.lh
        if pending:
            surface.blit(self.text_surface(self.fit(pending, width), WARN), (PAD, y))
        if not lines and not pending:
            surface.blit(self.text_surface("(no turns yet)", DIM), (PAD, y0))


def frame_surface(width: int, height: int, rgb: bytes) -> pygame.Surface:
    """A game frame from raw RGB bytes, scaled 3x with no smoothing."""
    small = pygame.image.frombuffer(rgb, (width, height), "RGB")
    return pygame.transform.scale(small, (GAME_W, GAME_H))
