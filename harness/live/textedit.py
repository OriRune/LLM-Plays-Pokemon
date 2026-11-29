"""The text of a watch-window editor and its caret, with no pygame in it.

``TextBuffer`` holds the text and the caret (an index between characters, so 0 is before the first
character and ``len(text)`` after the last; Python strings count characters, so an accented letter
is one step whatever its bytes). Each editing key is one method. "Line" means a line of the text
(split at ``\\n``), not a line the painter wrapped. Up and Down keep the column the caret had where
the neighbouring line is long enough (and go back to it after a short line); every other move or
edit forgets it.

A word is a run of letters and digits (and ``_``); everything else, line breaks included, is
between words. Ctrl+Left goes to the start of the word at or before the caret, Ctrl+Right to the
end of the word at or after it.
"""
from __future__ import annotations


def is_word_char(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


class TextBuffer:
    def __init__(self, text: str = "", caret: int | None = None, max_chars: int | None = None):
        self._text = text
        self.caret = len(text) if caret is None else max(0, min(caret, len(text)))
        self.max_chars = max_chars
        self._want_col: int | None = None

    # --------------------------------------------------------------- the text

    @property
    def text(self) -> str:
        return self._text

    @text.setter
    def text(self, value: str) -> None:
        """Replacing the text puts the caret at its end."""
        self._text = value
        self.caret = len(value)
        self._want_col = None

    def line_start(self, index: int | None = None) -> int:
        i = self.caret if index is None else index
        return self._text.rfind("\n", 0, i) + 1

    def line_end(self, index: int | None = None) -> int:
        i = self.caret if index is None else index
        end = self._text.find("\n", i)
        return len(self._text) if end < 0 else end

    def position(self) -> tuple[int, int]:
        """The caret as (line, column), both counted from 0."""
        return self._text.count("\n", 0, self.caret), self.caret - self.line_start()

    # ------------------------------------------------------------------ moves

    def _go(self, index: int, keep_column: bool = False) -> None:
        self.caret = max(0, min(index, len(self._text)))
        if not keep_column:
            self._want_col = None

    def set_caret(self, index: int) -> None:
        self._go(index)

    def left(self) -> None:
        self._go(self.caret - 1)

    def right(self) -> None:
        self._go(self.caret + 1)

    def home(self) -> None:
        self._go(self.line_start())

    def end(self) -> None:
        self._go(self.line_end())

    def text_start(self) -> None:
        self._go(0)

    def text_end(self) -> None:
        self._go(len(self._text))

    def word_left_index(self) -> int:
        i, t = self.caret, self._text
        while i > 0 and not is_word_char(t[i - 1]):
            i -= 1
        while i > 0 and is_word_char(t[i - 1]):
            i -= 1
        return i

    def word_right_index(self) -> int:
        i, t = self.caret, self._text
        while i < len(t) and not is_word_char(t[i]):
            i += 1
        while i < len(t) and is_word_char(t[i]):
            i += 1
        return i

    def word_left(self) -> None:
        self._go(self.word_left_index())

    def word_right(self) -> None:
        self._go(self.word_right_index())

    def up(self) -> None:
        start = self.line_start()
        if start == 0:
            return  # first line (or a one-line text): nowhere to go
        col = self.caret - start if self._want_col is None else self._want_col
        prev_start = self.line_start(start - 1)
        self._go(min(prev_start + col, start - 1), keep_column=True)
        self._want_col = col

    def down(self) -> None:
        end = self.line_end()
        if end >= len(self._text):
            return
        start = self.line_start()
        col = self.caret - start if self._want_col is None else self._want_col
        next_start = end + 1
        self._go(min(next_start + col, self.line_end(next_start)), keep_column=True)
        self._want_col = col

    # ------------------------------------------------------------------ edits

    def _cut(self, a: int, b: int) -> None:
        self._text = self._text[:a] + self._text[b:]
        self._go(a)

    def backspace(self) -> None:
        if self.caret > 0:
            self._cut(self.caret - 1, self.caret)

    def delete(self) -> None:
        if self.caret < len(self._text):
            self._cut(self.caret, self.caret + 1)

    def backspace_word(self) -> None:
        self._cut(self.word_left_index(), self.caret)

    def delete_word(self) -> None:
        self._cut(self.caret, self.word_right_index())

    def insert(self, s: str) -> int:
        """Type ``s`` at the caret, as much of it as the limit allows; returns how many characters went in."""
        if not s:
            return 0
        if self.max_chars is not None:
            s = s[: max(0, self.max_chars - len(self._text))]
        if not s:
            return 0
        self._text = self._text[: self.caret] + s + self._text[self.caret:]
        self._go(self.caret + len(s))
        return len(s)

    def paste(self, s: str, multiline: bool) -> int:
        """Insert a clipboard text: its line breaks stay line breaks in a multi-line editor and become
        spaces in a one-line one; other control characters are dropped."""
        s = s.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
        if not multiline:
            s = " ".join(s.split("\n"))
        kept = "".join(ch for ch in s if ch == "\n" or ch.isprintable())
        return self.insert(kept)
