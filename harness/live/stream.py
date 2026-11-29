"""A reply that is still being written, made readable.

The model writes a JSON object such as ``{"comment": "...", "reasoning": "...", "actions": [...], "note": "..."}``
one piece at a time. A person watching should read the comment and the reasoning as they appear,
not a half-finished JSON text, so ``partial_reply`` pulls the ``comment`` (with the ``commentary``
switch the model writes it first) and the ``reasoning`` strings out of whatever has arrived so far
(escapes decoded, a string that is not finished yet included).

No pygame here: plain functions and data, tested without a display.

``StreamBuffer`` collects the pieces the model client's ``on_delta`` callback delivers
(``"thinking"`` pieces from the server's reasoning field, ``"text"`` pieces of the reply) and
says what to show: the thinking so far, the comment and the reasoning so far and, once the
reasoning is done, which other part of the reply is being written.
"""
from __future__ import annotations

from dataclasses import dataclass

from harness.core.model_client import split_thinking

__all__ = ["PartialReply", "StreamBuffer", "StreamView", "partial_reply"]

_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
_HEX = set("0123456789abcdefABCDEF")


@dataclass(frozen=True)
class PartialReply:
    """What can be read from the start of a reply."""

    reasoning: str | None
    """The ``reasoning`` string so far (decoded), or None if that key has not started."""
    reasoning_done: bool
    """The closing quote of ``reasoning`` has arrived."""
    writing: str | None
    """The name of another key whose value is being written (``actions``, ``note`` ...), if any."""
    is_json: bool
    """The text starts like a JSON object. False for prose or anything else."""
    plain: str = ""
    """For text that is not JSON: the text itself, trimmed."""
    comment: str | None = None
    """The ``comment`` string so far (decoded), or None if that key has not started (or is not text)."""
    comment_done: bool = False
    """The closing quote of ``comment`` has arrived."""


def _read_string(s: str, i: int) -> tuple[str, int, bool]:
    """Decode the JSON string whose opening quote is at ``s[i]``.

    Returns ``(text, index after the string, closed)``. A string that has not ended yet
    gives what could be decoded so far; an escape cut in the middle is left out until the
    rest arrives."""
    out: list[str] = []
    n = len(s)
    i += 1
    while i < n:
        ch = s[i]
        if ch == '"':
            return "".join(out), i + 1, True
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        if i + 1 >= n:
            break  # a lone backslash at the end: the rest has not arrived
        nxt = s[i + 1]
        if nxt != "u":
            out.append(_ESCAPES.get(nxt, nxt))
            i += 2
            continue
        digits = s[i + 2:i + 6]
        if len(digits) < 4:
            break  # \u cut short
        if not all(c in _HEX for c in digits):
            out.append("\\u")  # not an escape after all: keep it as written
            i += 2
            continue
        code = int(digits, 16)
        i += 6
        if 0xD800 <= code < 0xDC00:  # the first half of a surrogate pair
            tail = s[i:i + 6]
            if len(tail) < 6 and "\\u".startswith(tail[:2]) :
                i -= 6  # the second half has not arrived: wait for it
                break
            if tail[:2] == "\\u" and all(c in _HEX for c in tail[2:]) and 0xDC00 <= int(tail[2:], 16) < 0xE000:
                code = 0x10000 + ((code - 0xD800) << 10) + (int(tail[2:], 16) - 0xDC00)
                i += 6
        out.append(chr(code) if not 0xD800 <= code < 0xE000 else "�")
    return "".join(out), n, False


def _skip_value(s: str, i: int) -> tuple[int, bool]:
    """Skip the JSON value that starts at ``s[i]``. Returns ``(index after it, complete)``."""
    n = len(s)
    if i >= n:
        return n, False
    if s[i] == '"':
        _, j, closed = _read_string(s, i)
        return j, closed
    if s[i] in "[{":
        depth = 0
        while i < n:
            ch = s[i]
            if ch == '"':
                _, i, closed = _read_string(s, i)
                if not closed:
                    return n, False
                continue
            if ch in "[{":
                depth += 1
            elif ch in "]}":
                depth -= 1
                if depth == 0:
                    return i + 1, True
            i += 1
        return n, False
    j = i  # a number, true, false or null: ends at a delimiter
    while j < n and s[j] not in ",}] \t\r\n":
        j += 1
    return j, j < n


def partial_reply(text: str) -> PartialReply:
    """Read what there is of a reply's ``comment`` and ``reasoning`` and say what else is being written."""
    s = text
    n = len(s)
    i = 0
    reasoning: str | None = None
    done = False
    comment: str | None = None
    comment_done = False

    def make(writing: str | None, is_json: bool, plain: str = "") -> PartialReply:
        return PartialReply(reasoning, done, writing, is_json, plain, comment, comment_done)

    while i < n and s[i].isspace():
        i += 1
    if s.startswith("```", i):  # a markdown fence before the JSON
        newline = s.find("\n", i)
        if newline < 0:
            return make(None, True)
        i = newline + 1
        while i < n and s[i].isspace():
            i += 1
    if i >= n:
        return make(None, True)
    if s[i] != "{":
        return make(None, False, s[i:].strip())
    i += 1
    while True:
        while i < n and (s[i].isspace() or s[i] == ","):
            i += 1
        if i >= n or s[i] == "}":
            return make(None, True)
        if s[i] != '"':  # not a key: this is not the JSON we know
            return make(None, False, text.strip())
        key, i, closed = _read_string(s, i)
        if not closed:
            return make(None, True)
        while i < n and s[i].isspace():
            i += 1
        if i >= n:
            return make(key, True)
        if s[i] != ":":
            return make(None, False, text.strip())
        i += 1
        while i < n and s[i].isspace():
            i += 1
        if i >= n:
            return make(key, True)
        if key == "reasoning" and s[i] == '"':
            value, i, closed = _read_string(s, i)
            reasoning, done = value, closed
            if not closed:
                return make(None, True)
            continue
        if key == "comment" and s[i] == '"':
            value, i, closed = _read_string(s, i)
            comment, comment_done = value, closed
            if not closed:
                return make(None, True)
            continue
        i, complete = _skip_value(s, i)
        if not complete:
            return make(key, True)


@dataclass(frozen=True)
class StreamView:
    """What a window shows of a reply being written."""

    thinking: str = ""
    """The model's own thinking so far (from the server's reasoning field and any inline think tags)."""
    reasoning: str = ""
    """The reasoning text so far; for a reply that is not JSON, the text itself."""
    comment: str = ""
    """The comment so far (empty when the reply has none, or has not reached it)."""
    writing: str | None = None
    """``actions``, ``note`` ...: the part of the reply being written after the reasoning."""
    started: bool = False
    """Any piece has arrived."""


class StreamBuffer:
    """The pieces of one model call, and the readable view of them."""

    def __init__(self) -> None:
        self._thinking: list[str] = []
        self._text: list[str] = []
        self._cached: StreamView | None = None

    def feed(self, kind: str, text: str) -> None:
        if not text:
            return
        if self._starts_a_new_call(kind, text):
            self._thinking.clear()
            self._text.clear()
        (self._thinking if kind == "thinking" else self._text).append(str(text))
        self._cached = None

    def _starts_a_new_call(self, kind: str, text: str) -> bool:
        """A retry (the reflection call is asked twice and nothing tells the window) streams into
        the same buffer. Thinking never follows the reply within one call, and one reply never
        holds a second JSON object after the first has closed."""
        if not self._text:
            return False
        if kind == "thinking":
            return True
        return self.text.rstrip().endswith("}") and text.lstrip()[:1] in ("{", "`")

    @property
    def text(self) -> str:
        return "".join(self._text)

    def view(self) -> StreamView:
        if self._cached is not None:
            return self._cached
        field_thinking = "".join(self._thinking)
        content = self.text
        reply, inline = split_thinking(content)
        if reply.startswith("<") and ">" not in reply and len(reply) < 12:
            reply = ""  # the start of a think tag that has not finished arriving
        thinking = "\n".join(p for p in (field_thinking.strip(), inline) if p)
        part = partial_reply(reply)
        if part.is_json:
            reasoning, writing, comment = part.reasoning or "", part.writing, part.comment or ""
        else:
            reasoning, writing, comment = part.plain, None, ""
        self._cached = StreamView(thinking, reasoning, writing=writing, started=bool(field_thinking or content), comment=comment)
        return self._cached
