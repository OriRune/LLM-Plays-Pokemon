"""The character sheet the model writes itself (help switch ``character``, WP8.21).

The user's wish of Dec 3, 2026: a run should be entertaining to watch, with a model that has a personality
and says what it thinks in its comments. Before its first turn, when the trial's memory holds no sheet (a
fresh game, or a resume whose memory has none), the model is asked once to make up the character it will
be: traits as leanings, likes and dislikes, a few lines of backstory (``[character] backstory``) and how it
speaks. ``[character] voice`` is a voice the person running the game chose (the model then writes the rest
of the sheet around it); ``[character] presets`` are short outlines it may take, mix or ignore. With the
``screenshot`` switch on the call also shows the game as it looks now, which the first turn would show
anyway, so the tastes can be about what the game has.

The sheet is plain text, one part a line, held to ``[character] sheet_tokens`` (``memory.cut_sheet``) and
kept in the knowledge base (``KnowledgeBase.character``, ``knowledge.json`` key ``character``), so
checkpoints and resumes carry it. ``harness.core.prompt`` shows it every turn ("Your character") and in the
reflection, which may rewrite it; a turn's reply may not.

``write_sheet`` makes the call: its own seed (``CHARACTER_SEED_OFFSET``, never one of a play call's), its
own token cap (``[character] max_tokens``), one retry with the reason when the reply cannot be used (empty,
JSON that holds no sheet, a few words), no retry after a server error, and it never raises: a trial
without a sheet plays on, and a reflection may write one. Everything about the call (prompt, raw reply,
thinking, seeds, tokens, time) is returned for the log: the loop writes it to ``character.jsonl`` in the
trial folder and to the first turn's ``extra["character_sheet"]``.

Generic: nothing here names a game.
"""
from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from harness.core.config import CharacterConfig
from harness.core.memory import clean_line, sheet_from_value
from harness.core.model_client import ModelError

__all__ = [
    "CHARACTER_FILE",
    "CHARACTER_SEED_OFFSET",
    "CHARACTER_TITLE",
    "SheetOutcome",
    "append_log",
    "build_sheet_prompt",
    "clean_sheet_reply",
    "sheet_rules",
    "sheet_prompt_text",
    "write_sheet",
]

CHARACTER_SEED_OFFSET = 400
"""The sheet call's seed is ``call_seed(trial_seed, first_turn, CHARACTER_SEED_OFFSET + attempt)``: never one of
a play call's (attempts 0 and 1), a reflection's (100) or the goal ladder's (300 to 315) on the same turn."""

CHARACTER_FILE = "character.jsonl"
"""In the trial folder: one line per sheet call and per sheet a reflection wrote."""

CHARACTER_TITLE = "Your character"
"""The title of the section that shows the sheet, in the play prompt and the reflection."""

MIN_WORDS = 12
"""A reply with fewer words than this is not a sheet."""

_SHEET_RULES = """\
You are about to play a video game through an emulator, and people will watch you play. Before you start, make up the character you will be while you play: a player with leanings, tastes and a way of speaking of their own. While you play you will write a short comment every turn in this character's voice; your reasoning and your button presses stay plain.

Write your character sheet in these parts, each on its own line and starting with its name:
Traits: three or four leanings, such as bold or careful, loves to explore or keeps to the path, outgoing or shy, keeps fighting or plays it safe when things go badly.
Likes: what you are drawn to among what a game can show you: kinds of creatures or characters, looks and designs, colours, places, kinds of powers.
Dislikes: one or two things you are less fond of.{backstory}
Voice: how you speak in your comments, with one short example line.

These are leanings, not rules: they may tip a choice between options that are otherwise close, and they never rule one out. A careful player still fights when it must, and something you dislike may still be the best thing to have.
Keep the whole sheet under {words} words. Do not plan the game or guess what is in it.
Answer with the sheet only, as plain text: no JSON, no title, no Markdown."""

_BACKSTORY = "\nBackstory: two or three sentences about who you are and why you play."


def sheet_rules(cfg: CharacterConfig) -> str:
    """The system message of the sheet call."""
    words = max(20, cfg.sheet_tokens * 2 // 3)   # about 100 words for 150 tokens, with room before the cut
    return _SHEET_RULES.format(backstory=_BACKSTORY if cfg.backstory else "", words=words)


def _user_text(cfg: CharacterConfig, with_picture: bool) -> tuple[str, str]:
    """The user message's text before and after the picture."""
    parts: list[str] = []
    if cfg.voice:
        parts.append(f"## Your voice\nThe person running this game chose how you speak:\n{cfg.voice}\n"
                     "Use it as your Voice line, and write the rest of the sheet to fit it.")
    if cfg.presets:
        lines = "\n".join(f"- {p}" for p in cfg.presets)
        parts.append("## Characters you may start from\n" + lines +
                     "\nTake one and make it your own, mix them, or leave them and make up your own.")
    if with_picture:
        parts.append("## The game as it looks now")
    return "\n\n".join(parts), "Write your character sheet now."


def build_sheet_prompt(cfg: CharacterConfig, screenshot_png: bytes | None = None) -> list[dict[str, Any]]:
    """The messages of the sheet call: the rules, then the voice and presets when set, the picture when
    ``screenshot_png`` is given (the ``screenshot`` switch), and the request."""
    head, ask = _user_text(cfg, screenshot_png is not None)
    if screenshot_png is None:
        user: Any = "\n\n".join(t for t in (head, ask) if t)
    else:
        url = "data:image/png;base64," + base64.b64encode(screenshot_png).decode("ascii")
        user = [{"type": "text", "text": head}, {"type": "image_url", "image_url": {"url": url}},
                {"type": "text", "text": ask}]
    return [{"role": "system", "content": sheet_rules(cfg)}, {"role": "user", "content": user}]


def sheet_prompt_text(messages: Sequence[dict[str, Any]]) -> str:
    """The call's messages as plain text for the log, a picture as a placeholder."""
    out = []
    for m in messages:
        content = m.get("content")
        if isinstance(content, list):
            pieces = [c.get("text", "") if c.get("type") == "text" else "[image: the game as it looks now]"
                      for c in content if isinstance(c, dict)]
            content = "\n\n".join(p for p in pieces if p)
        out.append(f"=== {str(m.get('role', '')).upper()} ===\n{content}")
    return "\n\n".join(out) + "\n"


_FENCE = re.compile(r"\A```[a-zA-Z]*\s*\n?(.*?)\n?\s*```\Z", re.DOTALL)
_TITLE = re.compile(r"\A(?:#+\s*)?(?:\*\*)?(?:my\s+|your\s+)?character(?:\s+sheet)?(?:\*\*)?\s*:?\s*(?:\*\*)?\Z", re.I)


def clean_sheet_reply(raw: str | None, truncated: bool = False) -> tuple[str | None, str | None]:
    """``(sheet, None)`` or ``(None, reason)``. A fence around the reply and a title line are taken off; a JSON
    object or list of parts is read as ``Part: text`` lines (``memory.sheet_from_value``). A reply cut off at
    the token cap keeps its whole lines when it has at least two. Reasons: ``empty``, ``too_short``,
    ``truncated``."""
    text = (raw or "").strip()
    match = _FENCE.match(text)
    if match:
        text = match.group(1).strip()
    if text[:1] in "{[":
        try:
            value = json.loads(text)
        except ValueError:
            value = None
        if value is not None:
            if isinstance(value, dict) and len(value) == 1 and isinstance(next(iter(value.values())), (dict, str, list)):
                value = next(iter(value.values()))   # {"character": {...}} or {"sheet": "..."}
            text = sheet_from_value(value) or ""
    lines = [line for line in text.splitlines() if line.strip()]
    while lines and _TITLE.match(lines[0].strip()):
        lines.pop(0)
    if truncated:
        if len(lines) < 2:
            return None, "truncated"
        lines.pop()   # the line the cap cut off
    sheet = sheet_from_value("\n".join(lines)) or ""
    if not sheet:
        return None, "empty"
    if len(clean_line(sheet).split()) < MIN_WORDS:
        return None, "too_short"
    return sheet, None


@dataclass
class SheetOutcome:
    """What the sheet call came to: the sheet (cleaned, not yet cut to the cap) or None and why, and the
    call's record for the log."""

    sheet: str | None
    failure: str | None
    info: dict[str, Any] = field(default_factory=dict)


def _add(a: int | None, b: int | None) -> int | None:
    return b if a is None else a if b is None else a + b


def write_sheet(
    model: Any,
    cfg: CharacterConfig,
    *,
    seed_for: Callable[[int], int],
    screenshot_png: bytes | None = None,
) -> SheetOutcome:
    """Ask ``model`` for the character sheet. A reply that cannot be used is tried once more with the reason;
    a server error is not retried. Never raises. ``seed_for(attempt)`` gives each call's seed."""
    messages = build_sheet_prompt(cfg, screenshot_png)
    info: dict[str, Any] = {
        "prompt": sheet_prompt_text(messages), "raw": None, "thinking": None, "truncated": False,
        "invalid_reason": None, "attempts": [], "seeds": [], "calls": [], "latency_s": None,
        "prompt_tokens": None, "completion_tokens": None,
    }
    latency, answered, failure, sheet = 0.0, False, None, None
    for attempt in range(2):
        seed = seed_for(attempt)
        info["seeds"].append(seed)
        try:
            response = model.complete(messages, seed=seed, schema=None, max_tokens=cfg.max_tokens)
        except ModelError as exc:
            info["calls"].append({"error": exc.as_record()})
            failure = f"model_error:{exc.kind}"
            break
        except Exception as exc:  # the sheet is a nicety: it never ends a trial
            info["calls"].append({"error": f"{type(exc).__name__}: {exc}"})
            failure = f"error:{type(exc).__name__}"
            break
        answered = True
        latency += float(getattr(response, "latency_s", 0.0) or 0.0)
        info["prompt_tokens"] = _add(info["prompt_tokens"], getattr(response, "prompt_tokens", None))
        info["completion_tokens"] = _add(info["completion_tokens"], getattr(response, "completion_tokens", None))
        info["calls"].append({"latency_s": getattr(response, "latency_s", None),
                              "prompt_tokens": getattr(response, "prompt_tokens", None),
                              "completion_tokens": getattr(response, "completion_tokens", None),
                              "finish_reason": getattr(response, "finish_reason", None),
                              "cost_usd": getattr(response, "cost_usd", None)})
        info["raw"], info["thinking"], info["truncated"] = response.text, response.thinking or None, response.truncated
        sheet, reason = clean_sheet_reply(response.text, response.truncated)
        info["invalid_reason"] = reason
        if sheet is not None:
            failure = None
            break
        failure = reason
        if attempt == 0:
            info["attempts"].append({"raw": response.text, "invalid_reason": reason, "truncated": response.truncated})
            messages = [
                *messages,
                {"role": "assistant", "content": response.text or "(empty reply)"},
                {"role": "user", "content": f"That could not be used ({reason}). Reply with only the sheet: "
                                            "a few short lines, each starting with its part's name."},
            ]
    if answered:
        info["latency_s"] = latency
    return SheetOutcome(sheet, None if sheet is not None else (failure or "no reply"), info)


def append_log(trial_dir: Path | str, item: dict[str, Any]) -> None:
    """Add one line to the trial's ``character.jsonl``. A failure to write never touches the trial."""
    try:
        with open(Path(trial_dir) / CHARACTER_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(item, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass
