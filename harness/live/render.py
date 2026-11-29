"""Drawing the watch window: the game on the left, a text panel on the right, a turn list below the game.

Both the live window and the finished-trial viewer draw through ``Painter.draw`` from a
``PanelState``. Nothing here opens a window: it draws on whatever surface it is given,
so it can be tested with SDL's dummy video driver and saved to a PNG.

Layout (1280x720)::

    +----------------------------+--------------------------------+
    | game, 3x (720x480)         | header                         |
    |                            | MODEL: status, reasoning,      |
    |                            |   actions, note, thinking      |
    +----------------------------+ RESULT                         |
    | TURNS: one line per turn   | HARNESS SEES                   |
    |                            | MEMORY                         |
    +----------------------------+--------------------------------+

The panel has a fixed number of lines. Each block gets its minimum first, then the rest
goes to the blocks in priority order, so a long reasoning text wraps and only runs out of
room (shown with an ellipsis) when the whole panel is full.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Sequence

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame  # noqa: E402

from harness.live.protocol import speed_label  # noqa: E402
from harness.live.state import PanelState, TurnLine  # noqa: E402

WINDOW_SIZE = (1280, 720)
GAME_W, GAME_H = 720, 480
PANEL_X = GAME_W
PANEL_W = WINDOW_SIZE[0] - GAME_W
PAD = 12
FONT_PX = 15
GAP = 7  # pixels between sections

BG = (18, 20, 26)
BG_PANEL = (24, 27, 35)
BG_BAR = (12, 14, 18)
BG_SELECT = (44, 52, 78)
RULE = (52, 58, 74)
TEXT = (226, 229, 236)
DIM = (146, 152, 168)
HEAD = (112, 170, 255)
GOOD = (124, 214, 144)
WARN = (242, 192, 92)
BAD = (244, 114, 114)

STATUS_COLORS = {"thinking": WARN, "pressing": GOOD, "invalid": BAD, "error": BAD, "done": HEAD, "idle": DIM}

HELP_LINES = (
    "Space          pause or resume the run (it stops at the next step)",
    "+ / -          faster / slower (x0.5 ... x16, max)",
    "F1             this help",
    "Esc            close the window (the run goes on without it)",
)
VIEWER_HELP_LINES = (
    "Left / Right   previous / next turn",
    "PageUp / Down  ten turns back / forward",
    "Home / End     first / last turn",
    "Space          play through, about one turn a second",
    "number, Enter  jump to that turn",
    "F1             this help          Esc  close",
)

Line = tuple[str, tuple[int, int, int]]


@dataclass
class Block:
    lines: list[Line]
    minimum: int
    priority: int = 0
    keep: str = "head"  # which end survives when the block is cut: "head" or "tail"
    heading: bool = False
    gap_before: bool = False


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

    # -------------------------------------------------------------- panel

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
    ) -> None:
        surface.fill(BG)
        self._draw_game(surface, state, game, bar, help_lines)
        self._draw_panel(surface, state, now)
        self._draw_turn_list(surface, state, selected_turn, now)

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
        reached = [(line, GOOD if state.milestones else DIM) for line in self.wrap(milestones, width, "milestones: ", "  ")[:2]]
        return [(state.model or "(model)", TEXT), (where, DIM), ("  ·  ".join(bits), TEXT), *reached]

    def _blocks(self, s: PanelState, now: float | None, width: int) -> list[Block]:
        wrap = lambda text, prefix="", indent="": self.wrap(text, width, prefix, indent)  # noqa: E731
        blocks: list[Block] = [Block([("MODEL", HEAD)], 1, heading=True)]
        status = self.fit(s.status_line(now), width)
        blocks.append(Block([(status, STATUS_COLORS.get(s.status_kind, TEXT))], 1))
        if s.goals:
            lines = [("Goals", DIM)] + [(l, TEXT) for g in s.goals for l in wrap(g, "- ", "  ")]
            blocks.append(Block(lines[:5], min(2, len(lines)), priority=6))
        if s.invalid_reason:
            blocks.append(Block([(l, BAD) for l in wrap(f"The reply could not be used: {s.invalid_reason}")], 1, priority=2))
            if s.invalid_raw:
                blocks.append(Block([(l, DIM) for l in wrap(s.invalid_raw)][:6], 1, priority=5))
        if s.reasoning:
            blocks.append(Block([(l, TEXT) for l in wrap(s.reasoning)][:16], 2, priority=1))
        if s.actions:
            blocks.append(Block([(l, GOOD) for l in wrap(s.actions, "Actions: ", "         ")][:3], 1, priority=2))
        if s.note:
            blocks.append(Block([(l, WARN) for l in wrap(s.note, "Note: ", "      ")][:3], 1, priority=4))
        if s.thinking:
            tail = [(l, DIM) for l in wrap(s.thinking.strip())]
            blocks.append(Block([("Thinking (last lines)", DIM)] + tail[-5:], 2, priority=6, keep="tail"))
        blocks.append(Block([("RESULT", HEAD)], 1, heading=True, gap_before=True))
        if s.feedback or s.skipped:
            text = s.feedback or "(turn skipped)"
            if s.stop_event:
                text += f"  [{s.stop_event}]"
            blocks.append(Block([(l, WARN if s.skipped else TEXT) for l in wrap(text)][:4], 1, priority=2))
        else:
            blocks.append(Block([("(nothing yet)", DIM)], 1))
        blocks.append(Block([("HARNESS SEES", HEAD)], 1, heading=True, gap_before=True))
        place = " · ".join(p for p in (s.mode, s.location) if p) or "(nothing yet)"
        blocks.append(Block([(l, TEXT) for l in wrap(place)][:2], 1, priority=3))
        if s.dialog_text:
            blocks.append(Block([(l, DIM) for l in wrap(s.dialog_text, "text: ", "      ")][:6], 2, priority=3))
        if s.nudge or s.hint:
            what = ("Hint: " + s.hint) if s.hint else f"Stuck level {s.stuck_level}: {s.nudge}"
            blocks.append(Block([(l, WARN) for l in wrap(what)][:3], 1, priority=7))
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

    def _draw_panel(self, surface: pygame.Surface, state: PanelState, now: float | None) -> None:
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
        y += GAP

        blocks = self._blocks(state, now, width)
        gaps = sum(GAP for b in blocks if b.gap_before)
        lines_available = (WINDOW_SIZE[1] - y - PAD - gaps) // self.lh
        for block, lines in zip(blocks, self.allocate(blocks, lines_available)):
            if block.gap_before:
                y += GAP
            for text, color in lines:
                surface.blit(self.text_surface(self.fit(text, width), color, block.heading), (x, y))
                y += self.lh

    # ---------------------------------------------------------- turn list

    def turn_line_text(self, line: TurnLine) -> tuple[str, tuple[int, int, int]]:
        actions = line.actions if len(line.actions) <= 16 else line.actions[:15] + "…"
        mark = f" [{line.stop_event}]" if line.stop_event else ""
        return f"{line.turn:>4}  {actions:<16}  {line.result}{mark}", (BAD if line.skipped else TEXT)

    def _draw_turn_list(self, surface: pygame.Surface, state: PanelState, selected_turn: int | None, now: float | None) -> None:
        top = GAME_H + 4
        area = pygame.Rect(0, top, GAME_W, WINDOW_SIZE[1] - top)
        surface.fill(BG_BAR, area)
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
                surface.fill(BG_SELECT, pygame.Rect(0, y - 1, GAME_W, self.lh))
            text, color = self.turn_line_text(line)
            surface.blit(self.text_surface(self.fit(text, GAME_W - 2 * PAD), color), (PAD, y))
            y += self.lh
        if pending:
            surface.blit(self.text_surface(self.fit(pending, GAME_W - 2 * PAD), WARN), (PAD, y))
        if not lines and not pending:
            surface.blit(self.text_surface("(no turns yet)", DIM), (PAD, y0))


def frame_surface(width: int, height: int, rgb: bytes) -> pygame.Surface:
    """A game frame from raw RGB bytes, scaled 3x with no smoothing."""
    small = pygame.image.frombuffer(rgb, (width, height), "RGB")
    return pygame.transform.scale(small, (GAME_W, GAME_H))
