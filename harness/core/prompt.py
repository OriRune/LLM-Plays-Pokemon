"""Prompt assembly. This is the one place where help switches take effect.

``build_prompt`` returns the messages for the model, a plain-text rendering for
the turn log and the PNG bytes of the image that was sent. Each switch is
checked in this file and nowhere else; a part that a switch turns off is not
built at all, so nothing derived from it can leak into the text.

Parts, in order, from the least to the most often changing (so a runtime can
reuse its prompt cache)::

    system message
      1. Rules, then the adapter's game text         always; the "note" field
                                                     is offered only if notes is on
    user message
      2. ## Summary of earlier turns                 only when turn_summary is on and
                                                     a summary exists; otherwise absent
      3. ## Your notes                               present iff notes is on; "(none)" if empty
      4. ## Recent turns, oldest first               always; "(none)" before turn 1
      5. ## Facts                                    present iff ram_facts is on
         ## Map of the screen                        present iff tile_grid is on; "(none)" if the
                                                     adapter has no map for this screen
         ## Text shown during your last action       only when dialog_text is on and some text
                                                     appeared and went by while acting; otherwise absent
         ## Dialog                                   present iff dialog_text is on; "(none)" if no text
      6. ## Current screenshot + the image           present iff screenshot is on
         ## Result of your last action               present iff action_feedback is on; "(none)" on turn 1
         ## Notice                                   only when loop_detection is on and a nudge is passed
         ## Hint from a human                        only when a hint is passed

The rule for an empty section: a section that a switch controls is either
absent (switch off) or present with the marker ``(none)`` (switch on, nothing
to show). Only the summary, the text seen while acting, the nudge and the hint
are absent when empty, because they appear rarely.

Two switches also change the rules text. With ``screenshot`` off the rules say
the model gets a text description of the game instead of a picture. With
``auto_advance_text`` on they add one sentence saying that text which only
waits for a button is continued automatically (and, when ``dialog_text`` is
on, shown on the next turn). The adapter does the continuing; the loop passes
the switch to ``Adapter.act`` and this module only words the rules.

``mode``, ``location``, ``facts`` and ``progress`` of the ``Observation`` are
never read here. The facts block is the adapter's ``facts_text`` and nothing
else; the map is the adapter's ``map_text``, shown as it is. Note stamps
carry a location, which comes from RAM: with ``ram_facts`` off the stamp is shown as ``[turn 12]`` with no place. The notes file and the
cap are unaffected, so the stored notes do not depend on the switch.

Standard library plus Pillow.
"""
from __future__ import annotations

import base64
import io
from dataclasses import dataclass
from typing import Any, Sequence

from PIL import Image

from harness.core.config import Config
from harness.core.interfaces import MAX_PRESSES_PER_TURN, Button, Observation, Press
from harness.core.memory import History, HistoryEntry, Notes, clean_line

__all__ = ["Prompt", "build_prompt", "rules_text", "upscale_png", "NONE_MARKER"]

NONE_MARKER = "(none)"


# --------------------------------------------------------------------------
# Rules (part 1)
# --------------------------------------------------------------------------

_RULES_HEAD = """\
You are playing a video game through an emulator. Play the game and make progress through it.

Each turn you see the game and you answer with button presses.
The buttons are A, B, UP, DOWN, LEFT, RIGHT, START and SELECT.

Answer with one JSON object and nothing else. It has these fields:
- "reasoning": one or two short sentences about what you see and what to do.
- "actions": a list of presses. Each item has "button" and may have "count", the number of times to press it. The default count is 1."""

_RULES_NOTE_FIELD = """
- "note": optional. A short text to remember. You will see your notes on later turns."""

_RULES_EXAMPLE = """

Example of a valid answer:
{"reasoning": "The way ahead is open, so I walk up and then press A.", "actions": [{"button": "UP", "count": 3}, {"button": "A"}]}"""

_RULES_EXAMPLE_WITH_NOTE = """

Example of a valid answer:
{"reasoning": "The way ahead is open, so I walk up and then press A.", "actions": [{"button": "UP", "count": 3}, {"button": "A"}], "note": "The door on the left did not open."}"""

_RULES_TAIL_LIST = f"""

Rules for the actions:
- Use at most {MAX_PRESSES_PER_TURN} presses in total in one answer. A count of 3 is 3 presses.
- The presses are sent one after another.
- The sequence stops early when something changes. For example, you walk into a wall, a battle starts, a new area loads or the text on the screen changes.
- When you are not sure, send fewer presses."""

_RULES_AUTO_ADVANCE = """
- Text that only waits for a button is continued automatically, so you never need to press A just to read on."""

_RULES_AUTO_ADVANCE_SHOWN = """
- Text that only waits for a button is continued automatically and shown to you on your next turn, so you never need to press A just to read on."""

_RULES_TAIL_END = """

Your memory of this game may be wrong. Trust what you observe."""

# With the screenshot switch off the model gets text only; the first rules
# paragraph must not promise a picture.
_RULES_HEAD_PICTURE = "Each turn you see the game and you answer with button presses."
_RULES_HEAD_TEXT = "Each turn you get a text description of the game and you answer with button presses."


def rules_text(
    notes_enabled: bool,
    adapter_text: str = "",
    *,
    screenshot: bool = True,
    auto_advance_text: bool = False,
    dialog_text: bool = True,
) -> str:
    """The system message: the fixed rules, then the adapter's game text.

    What varies with the help switches: the ``note`` field (offered when
    ``notes_enabled``), the wording about what the model sees (a picture, or a
    text description when ``screenshot`` is false) and one sentence about
    automatic text continuing (when ``auto_advance_text`` is true; it says the
    text is shown on the next turn only if ``dialog_text`` is true).
    """
    head = _RULES_HEAD if screenshot else _RULES_HEAD.replace(_RULES_HEAD_PICTURE, _RULES_HEAD_TEXT)
    parts = [head]
    if notes_enabled:
        parts.append(_RULES_NOTE_FIELD)
    parts.append(_RULES_EXAMPLE_WITH_NOTE if notes_enabled else _RULES_EXAMPLE)
    parts.append(_RULES_TAIL_LIST)
    if auto_advance_text:
        parts.append(_RULES_AUTO_ADVANCE_SHOWN if dialog_text else _RULES_AUTO_ADVANCE)
    parts.append(_RULES_TAIL_END)
    text = "".join(parts)
    game = adapter_text.strip()
    if game:
        text += "\n\n" + game
    return text


# --------------------------------------------------------------------------
# Image
# --------------------------------------------------------------------------


def upscale_png(image: Image.Image, factor: int) -> bytes:
    """Upscale by an integer factor with nearest-neighbour and encode as PNG."""
    rgb = image.convert("RGB")
    if factor != 1:
        rgb = rgb.resize((rgb.width * factor, rgb.height * factor), Image.NEAREST)
    buf = io.BytesIO()
    rgb.save(buf, format="PNG")
    return buf.getvalue()


def _png_size(png: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(png)) as im:
        return im.size


# --------------------------------------------------------------------------
# History lines
# --------------------------------------------------------------------------


def _press_text(press: Press) -> str:
    return press.button.value if press.count == 1 else f"{press.button.value} x{press.count}"


def _requested_text(entry: HistoryEntry) -> str:
    return ", ".join(_press_text(p) for p in entry.requested) or "nothing"


def _executed_text(executed: tuple[Button, ...]) -> str:
    runs: list[Press] = []
    for button in executed:
        if runs and runs[-1].button == button:
            runs[-1] = Press(button, runs[-1].count + 1)
        else:
            runs.append(Press(button, 1))
    return ", ".join(_press_text(p) for p in runs) or "nothing"


def _history_line(entry: HistoryEntry, with_feedback: bool) -> str:
    if not with_feedback:
        return f"Turn {entry.turn}: {_requested_text(entry)}"
    asked = tuple(b for p in entry.requested for b in [p.button] * p.count)
    if entry.stop_event is None and entry.executed == asked:
        ran = "Ran all of it."
    elif entry.stop_event is None:
        ran = f"Ran {_executed_text(entry.executed)}."
    else:
        ran = f"Ran {_executed_text(entry.executed)}, stopped early ({clean_line(entry.stop_event)})."
    line = f"Turn {entry.turn}: asked {_requested_text(entry)}. {ran}"
    feedback = clean_line(entry.feedback)
    if feedback:
        line += f" Result: {feedback}"
    return line


# --------------------------------------------------------------------------
# Building
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Prompt:
    messages: list[dict[str, Any]]
    """OpenAI chat-completions messages: one system, one user."""
    text: str
    """The whole prompt as plain text, image replaced by a placeholder. For the turn log."""
    image_png: bytes | None
    """The PNG that was sent (after upscaling), or None when there was no image."""
    sections: tuple[tuple[str, str], ...]
    """``(name, text)`` for each part in order, rules first. For size accounting."""


def _section(title: str, body: str) -> str:
    return f"## {title}\n{body}"


def build_prompt(
    config: Config,
    adapter_text: str,
    observation: Observation,
    feedback: str | None,
    history: History,
    notes: Notes | None = None,
    summary: str | None = None,
    nudge: str | None = None,
    hint: str | None = None,
    seen_text: Sequence[str] = (),
) -> Prompt:
    """Assemble one turn's prompt. See the module docstring for the layout.

    ``seen_text`` is ``ActResult.seen_text`` of the previous turn: text that
    went by while acting. It is shown only under ``dialog_text``.
    """
    switches = config.help

    system = rules_text(
        switches.notes,
        adapter_text,
        screenshot=switches.screenshot,
        auto_advance_text=switches.auto_advance_text,
        dialog_text=switches.dialog_text,
    )

    # Parts that come before the image.
    head: list[tuple[str, str]] = []

    if switches.turn_summary and summary and summary.strip():
        head.append(("summary", _section("Summary of earlier turns", summary.strip())))

    if switches.notes:
        lines = notes.render(show_location=switches.ram_facts) if notes is not None else []
        head.append(("notes", _section("Your notes", "\n".join(lines) or NONE_MARKER)))

    turns = [_history_line(e, switches.action_feedback) for e in history.entries]
    head.append(("history", _section("Recent turns, oldest first", "\n".join(turns) or NONE_MARKER)))

    if switches.ram_facts:
        head.append(("facts", _section("Facts", observation.facts_text.strip() or NONE_MARKER)))

    if switches.tile_grid:
        head.append(("map", _section("Map of the screen", (observation.map_text or "").strip("\n") or NONE_MARKER)))

    if switches.dialog_text:
        seen = "\n\n".join(t.strip() for t in seen_text if t and t.strip())
        if seen:
            head.append(("seen_text", _section("Text shown during your last action", seen)))

        dialog = (observation.dialog_text or "").strip()
        head.append(("dialog", _section("Dialog", dialog or NONE_MARKER)))

    image_png: bytes | None = None
    if switches.screenshot:
        image_png = upscale_png(observation.screenshot, config.prompt.upscale)
        head.append(("screenshot", "## Current screenshot"))

    # Parts that come after the image.
    tail: list[tuple[str, str]] = []

    if switches.action_feedback:
        tail.append(("feedback", _section("Result of your last action", clean_line(feedback or "") or NONE_MARKER)))

    if switches.loop_detection and nudge and nudge.strip():
        tail.append(("nudge", _section("Notice", clean_line(nudge))))

    if hint and hint.strip():
        tail.append(("hint", _section("Hint from a human", clean_line(hint))))

    head_text = "\n\n".join(text for _, text in head)
    tail_text = "\n\n".join(text for _, text in tail)

    content: list[dict[str, Any]]
    placeholder = ""
    if image_png is not None:
        url = "data:image/png;base64," + base64.b64encode(image_png).decode("ascii")
        content = [{"type": "text", "text": head_text}, {"type": "image_url", "image_url": {"url": url}}]
        if tail_text:
            content.append({"type": "text", "text": tail_text})
        width, height = _png_size(image_png)
        placeholder = f"[image: current screenshot, {width}x{height} PNG]"
    else:
        content = [{"type": "text", "text": "\n\n".join(t for t in (head_text, tail_text) if t)}]

    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": content},
    ]

    user_pieces = [head_text]
    if placeholder:
        user_pieces.append(placeholder)
    if tail_text:
        user_pieces.append(tail_text)
    text = "=== SYSTEM ===\n" + system + "\n\n=== USER ===\n" + "\n\n".join(user_pieces) + "\n"

    sections = (("rules", system), *head, *tail)
    return Prompt(messages=messages, text=text, image_png=image_png, sections=sections)
