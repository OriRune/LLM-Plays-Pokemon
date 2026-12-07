"""The watch window's editors with a caret (WP8.14): keys through handle_key, the caret on the picture.

Off-screen under SDL's dummy driver. The window's key handler takes the modifier keys as an argument,
so none of this depends on the keyboard state.
"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
pygame = pytest.importorskip("pygame")

import harness.live.window as window_module  # noqa: E402
from harness.live.render import GOOD, MIN_SIZE, WINDOW_SIZE, EditorView, Painter  # noqa: E402
from tests.test_live_layout import draw, rich_window  # noqa: E402
from tests.test_live_operator import console, key, sent, type_text  # noqa: E402

CTRL = pygame.KMOD_LCTRL
SIZES = [WINDOW_SIZE, (1920, 1080), MIN_SIZE]


@pytest.fixture(scope="module", autouse=True)
def _pygame():
    pygame.display.init()
    pygame.font.init()
    yield


def goals(tmp_path, text: str):
    window, op = console(tmp_path)
    key(window, pygame.K_g)
    window.editor.text = text
    return window, op


def caret_boxes(surface, window) -> list[pygame.Rect]:
    """The bounding box of the caret colour inside the text field (the caret is a small bar of GOOD)."""
    field = window.painter._editor_hit[0]
    xs, ys = [], []
    for x in range(field.left, field.right):
        for y in range(field.top, field.bottom):
            if tuple(surface.get_at((x, y)))[:3] == GOOD:
                xs.append(x)
                ys.append(y)
    return [pygame.Rect(min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)] if xs else []


# ------------------------------------------------------------------ keys through the window


def test_typing_and_backspace_act_at_the_caret_in_the_goals_editor(tmp_path):
    window, op = goals(tmp_path, "walk north\nsee Oak")
    key(window, pygame.K_HOME)
    key(window, pygame.K_UP)  # first line, column 0
    assert window.editor.buffer.position() == (0, 0)
    key(window, pygame.K_END)
    type_text(window, " now")
    key(window, pygame.K_RETURN)  # Enter inserts a line break at the caret, not at the end
    type_text(window, "ok")
    assert window.editor.text == "walk north now\nok\nsee Oak"
    key(window, pygame.K_DOWN)
    key(window, pygame.K_END)
    for _ in range(3):
        key(window, pygame.K_LEFT)
    key(window, pygame.K_BACKSPACE)  # the space before "Oak"
    key(window, pygame.K_DELETE)  # the "O"
    assert window.editor.text == "walk north now\nok\nseeak"
    key(window, pygame.K_s, "s", CTRL)
    assert sent(op) == [("goals", "walk north now\nok\nseeak")]


def test_every_key_reaches_the_editor(tmp_path):
    window, _ = goals(tmp_path, "one two\nthree")
    buf = window.editor.buffer
    key(window, pygame.K_HOME, mod=CTRL)
    assert buf.caret == 0
    key(window, pygame.K_RIGHT, mod=CTRL)
    assert buf.caret == 3
    key(window, pygame.K_RIGHT)
    assert buf.caret == 4
    key(window, pygame.K_LEFT, mod=CTRL)
    assert buf.caret == 0
    key(window, pygame.K_DOWN)
    assert buf.position() == (1, 0)
    key(window, pygame.K_END)
    assert buf.caret == len("one two\nthree")
    key(window, pygame.K_HOME)
    assert buf.position() == (1, 0)
    key(window, pygame.K_END, mod=CTRL)
    assert buf.caret == len(window.editor.text)
    key(window, pygame.K_BACKSPACE, mod=CTRL)
    assert window.editor.text == "one two\n"
    key(window, pygame.K_UP)
    key(window, pygame.K_HOME, mod=CTRL)
    key(window, pygame.K_DELETE, mod=CTRL)
    assert window.editor.text == " two\n"
    key(window, pygame.K_DELETE)
    assert window.editor.text == "two\n"
    # none of them closed the editor or acted as a window key
    assert window.editor is not None and not window.view.detail


def test_a_one_line_editor_ignores_up_and_down_and_enter_sends_the_whole_text(tmp_path):
    window, op = console(tmp_path)
    key(window, pygame.K_c)  # the command editor (the hint editor takes lines since Dec 6, 2026)
    type_text(window, "try the dor")
    for _ in range(2):
        key(window, pygame.K_LEFT)
    type_text(window, "o")
    caret = window.editor.caret
    key(window, pygame.K_UP)
    key(window, pygame.K_DOWN)
    assert window.editor.caret == caret and window.editor.text == "try the door"
    key(window, pygame.K_RETURN)
    assert sent(op) == [("command", "try the door")]


def test_the_command_editor_edits_at_the_caret_and_still_starts_afresh_after_an_answer(tmp_path):
    window, op = console(tmp_path)
    key(window, pygame.K_c)
    type_text(window, "give potion")
    key(window, pygame.K_HOME)
    key(window, pygame.K_RIGHT, mod=CTRL)
    type_text(window, "x")
    assert window.editor.text == "givex potion"
    key(window, pygame.K_RETURN)
    assert sent(op) == [("command", "givex potion")] and window.editor.sent
    key(window, pygame.K_LEFT)  # moving does not start afresh
    assert window.editor.text == "givex potion" and window.editor.sent
    type_text(window, "y")
    assert window.editor.text == "y" and not window.editor.sent


def test_non_ascii_text_moves_by_characters(tmp_path):
    window, _ = console(tmp_path)
    key(window, pygame.K_h)
    type_text(window, "Pokémon")
    for _ in range(4):
        key(window, pygame.K_LEFT)  # before the é
    key(window, pygame.K_DELETE)
    assert window.editor.text == "Pokmon"
    key(window, pygame.K_HOME)
    key(window, pygame.K_RIGHT, mod=CTRL)
    type_text(window, "é")
    assert window.editor.text == "Pokmoné"


def test_ctrl_with_a_control_character_types_nothing_and_keys_do_not_leak(tmp_path):
    window, _ = goals(tmp_path, "ab")
    key(window, pygame.K_a, "\x01", CTRL)
    assert window.editor.text == "ab"
    key(window, pygame.K_F2)
    key(window, pygame.K_TAB, "\t")
    assert not window.state.control and not window.view.detail and window.editor.text == "ab"


def test_the_character_limit_still_holds(tmp_path):
    window, _ = goals(tmp_path, "x" * (window_module.EDITOR_MAX_CHARS - 1))
    key(window, pygame.K_HOME, mod=CTRL)
    type_text(window, "abc")
    assert len(window.editor.text) == window_module.EDITOR_MAX_CHARS and window.editor.text.startswith("a")


def test_key_repeat_is_wanted_only_while_an_editor_is_open(tmp_path):
    window, _ = console(tmp_path)
    assert not window.wants_key_repeat
    key(window, pygame.K_h)
    assert window.wants_key_repeat
    key(window, pygame.K_ESCAPE)
    assert not window.wants_key_repeat


# --------------------------------------------------------------------------- paste


def test_ctrl_v_pastes_at_the_caret(tmp_path, monkeypatch):
    monkeypatch.setattr(window_module, "clipboard_text", lambda: "A\nB")
    window, _ = goals(tmp_path, "xy")
    key(window, pygame.K_LEFT)
    key(window, pygame.K_v, "\x16", CTRL)
    assert window.editor.text == "xA\nBy" and window.editor.caret == 4
    key(window, pygame.K_ESCAPE)
    key(window, pygame.K_c)
    type_text(window, "ab")
    key(window, pygame.K_LEFT)
    key(window, pygame.K_v, "\x16", CTRL)
    assert window.editor.text == "aA Bb"  # a one-line editor: the break is a space


def test_ctrl_v_with_no_clipboard_does_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(window_module, "clipboard_text", lambda: None)
    window, _ = goals(tmp_path, "keep")
    key(window, pygame.K_v, "\x16", CTRL)
    assert window.editor.text == "keep"


def test_the_real_clipboard_reader_never_raises():
    result = window_module.clipboard_text()
    assert result is None or isinstance(result, str)


# --------------------------------------------------------------------------- the picture


@pytest.mark.parametrize("size", SIZES)
def test_the_caret_is_drawn_where_the_text_goes(tmp_path, size):
    window, _ = goals(tmp_path, "walk north\nsee Oak")
    at_end = caret_boxes(draw(window, size), window)
    assert len(at_end) == 1
    key(window, pygame.K_HOME, mod=CTRL)
    at_start = caret_boxes(draw(window, size), window)
    assert len(at_start) == 1
    assert at_start[0].y < at_end[0].y  # the first line is above the last
    key(window, pygame.K_RIGHT)
    key(window, pygame.K_RIGHT)
    two = caret_boxes(draw(window, size), window)
    assert two[0].x == at_start[0].x + 2 * window.painter.cw and two[0].y == at_start[0].y
    for kind in ("hint", "command"):
        key(window, pygame.K_ESCAPE)
        key(window, pygame.K_h if kind == "hint" else pygame.K_c)
        type_text(window, "ab")
        key(window, pygame.K_LEFT)
        assert len(caret_boxes(draw(window, size), window)) == 1


@pytest.mark.parametrize("size", SIZES)
def test_the_caret_stays_in_view_in_long_and_tall_text(tmp_path, size):
    lines = [f"goal number {i} " + "and more words " * 6 for i in range(120)]
    window, _ = goals(tmp_path, "\n".join(lines))
    painter = window.painter
    for step in ("end", "start", "middle", "line end", "end again"):
        if step == "start":
            key(window, pygame.K_HOME, mod=CTRL)
        elif step == "middle":
            for _ in range(60):
                key(window, pygame.K_DOWN)
        elif step == "line end":
            key(window, pygame.K_END)
        elif step == "end again":
            key(window, pygame.K_END, mod=CTRL)
        surface = draw(window, size)
        boxes = caret_boxes(surface, window)
        assert len(boxes) == 1, step
        field, _, rows = painter._editor_hit
        assert field.contains(boxes[0]) and field.bottom <= size[1]
        assert rows and rows[0].line <= window.editor.buffer.position()[0] <= rows[-1].line
    # going back to the start scrolls back up: the first drawn row is the first row of the text
    last_first = painter._editor_hit[2][0].start
    key(window, pygame.K_HOME, mod=CTRL)
    draw(window, size)
    assert painter._editor_hit[2][0].start == 0 < last_first


def test_a_long_line_wraps_without_losing_a_character_and_the_caret_follows_it(tmp_path):
    text = "word " * 40 + "x" * 200 + "  two  spaces é"
    window, _ = goals(tmp_path, text)
    painter = window.painter
    rows = painter.editor_rows(window.editor.view([]), 300)
    assert len(rows) > 5
    assert "".join(r.text for r in rows) == text  # every character, spaces included, in order
    assert [r.start for r in rows] == [sum(len(x.text) for x in rows[:i]) for i in range(len(rows))]
    assert all(painter.width(r.prefix + r.text.rstrip(" ")) <= 300 for r in rows)
    for i in range(0, len(text) + 1, 7):  # the caret is on a row that contains its index
        row = rows[painter._caret_row(rows, i)]
        assert row.start <= i <= row.start + len(row.text)
    assert len(caret_boxes(draw(window, WINDOW_SIZE), window)) == 1


def test_a_click_places_the_caret(tmp_path):
    window, _ = goals(tmp_path, "walk north\nsee Oak\nthird goal")
    draw(window, WINDOW_SIZE)
    painter = window.painter
    field, x, rows = painter._editor_hit
    cw = painter.cw
    prefix = painter.width(rows[1].prefix)
    y = field.y + 2 + painter.lh + 3  # second row
    window.handle_click((x + prefix + 4 * cw + cw // 3, y))
    assert window.editor.buffer.position() == (1, 4)
    window.handle_click((field.right - 2, y))  # beyond the end of the row: its end
    assert window.editor.buffer.position() == (1, len("see Oak"))
    window.handle_click((x + 1, field.y + 3))  # in the number prefix of the first row: column 0
    assert window.editor.buffer.position() == (0, 0)
    window.handle_click((2, 2))  # outside the field: nothing
    assert window.editor.buffer.position() == (0, 0)
    key(window, pygame.K_ESCAPE)
    window.handle_click((x + prefix, y))  # no editor: nothing, no error
    assert window.editor is None


def test_an_editor_view_without_a_caret_puts_it_at_the_end():
    painter = Painter()
    surface = pygame.Surface(WINDOW_SIZE)
    painter.draw(surface, rich_window().state, None, editor=EditorView("t", "abc", "h"))
    assert len(caret_boxes(surface, type("W", (), {"painter": painter})())) == 1
