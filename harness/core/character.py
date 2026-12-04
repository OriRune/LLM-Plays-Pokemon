"""The character sheet the model writes itself (help switch ``character``, WP8.21).

The user's wish of Dec 3, 2026: a run should be entertaining to watch, with a model that has a personality
and says what it thinks in its comments. Before its first turn, when the trial's memory holds no sheet (a
fresh game, or a resume whose memory has none), the model is asked once to make up the character it will
be (since WP8.22, after the user's persona findings): who it is with a concrete anchor or two (and why it plays,
``[character] backstory``), its disposition with a flaw, its moves ("when ..., I ..."), what it does under
pressure, an optional concrete limit, and how it speaks, described as a manner. Until WP8.22 the parts were
traits, likes, dislikes, backstory and voice: lists of likes that the model then dragged everything back to. ``[character] voice`` is a voice the person running the game chose (the model then writes the rest
of the sheet around it); ``[character] presets`` are short outlines it may take, mix or ignore. With the
``screenshot`` switch on the call also shows the game as it looks now, which the first turn would show
anyway, so the tastes can be about what the game has.

The sheet is plain text, one part a line, held to ``[character] sheet_tokens`` (``memory.cut_sheet``) and
kept in the knowledge base (``KnowledgeBase.character``, ``knowledge.json`` key ``character``), so
checkpoints and resumes carry it. ``harness.core.prompt`` shows it every turn ("Your character") and in the
reflection, which may rewrite it; a turn's reply may not.

``write_sheet`` makes the call: its own seed (``CHARACTER_SEED_OFFSET``, never one of a play call's), its
own token cap (``[character] max_tokens``), one retry with the reason when the reply cannot be used (empty,
JSON that holds no sheet, a few words) or is over the cap (since WP8.23: how many words it had, and the limit),
no retry after a server error, and it never raises: a trial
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
from harness.core.memory import clean_line, drop_name_lines, sheet_from_value, sheet_over_cap, sheet_words
from harness.core.model_client import ModelError

__all__ = [
    "CHARACTER_FILE",
    "CHARACTER_SEED_OFFSET",
    "CHARACTER_TITLE",
    "SHEET_PARTS",
    "SheetOutcome",
    "append_log",
    "build_sheet_prompt",
    "clean_sheet_reply",
    "sheet_rules",
    "sheet_prompt_text",
    "sheet_word_limit",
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

# The sheet's parts follow the user's multi-persona chat project (PERSONA_GUIDE.md, WP8.22): characters
# written as what they do when something happens stayed alive, while lists of likes ("fiery creatures, mountain
# paths") made the model drag everything back to its own nouns; "when X, I do Y" fires where "may" does not;
# one or two concrete anchors beat trait lists; a stated reaction under pressure; a limit only when concrete;
# and a voice described as a manner, never as a list of words, which a small model reads as a checklist.
# Generic: no game, creature, place or rule of any game is named.
_SHEET_RULES = """\
You are about to play a video game through an emulator, and people will watch you play. Before you start, make up the character you will be while you play: a player with their own ways of reacting and their own way of speaking. While you play you will comment in this character's voice when something is worth it; your reasoning and your button presses stay plain.

Write your character sheet in these parts, each on its own line and starting with its name:
Who: one sentence about who you are, with one or two concrete anchors, such as a place you come from, something you carry or a person you think of.{backstory}
Disposition: two or three traits, at least one of them a flaw that gets you into trouble.
Moves: what you do when things happen, written as "when ..., I ...": your main way of reacting and a second one, such as what you do when you meet someone and when you find something new.
Pressure: what you do when things go badly: when you lose, when you are stuck, when someone on your side is hurt.
Limits: optional. One concrete thing you never talk about or never do.
Voice: how you speak, described as a manner (short or long sentences, plain or grand words, what you joke about), with one short example line. Do not list words or phrases to use.

Write what you do, not lists of things you like. Your traits tip a choice only between options that are otherwise close, and never rule one out: a careful player still fights when it must.
The game gives the player a name of its own, which you will see while you play: that name is yours, so give yourself no other name and write no Name line.
Keep the whole sheet under {words} words, each part a sentence or two. Do not plan the game or guess what is in it.
Answer with the sheet only, as plain text: no JSON, no title, no Markdown."""

_BACKSTORY = " Add in a second sentence why you play."

SHEET_PARTS = ("Who", "Disposition", "Moves", "Pressure", "Limits", "Voice")
"""The parts the sheet call asks for, in order (``Limits`` optional)."""


def sheet_word_limit(cfg: CharacterConfig) -> int:
    """The words the sheet call asks for at most. Half a word a token: a sheet runs near 6 characters (1.5
    tokens) a word, so the 100 words asked for at 150 tokens before WP8.22 came to about 160 tokens and were
    cut (Haiku's sheet of Dec 3, 2026)."""
    return max(20, cfg.sheet_tokens // 2)


def sheet_rules(cfg: CharacterConfig) -> str:
    """The system message of the sheet call."""
    return _SHEET_RULES.format(backstory=_BACKSTORY if cfg.backstory else "", words=sheet_word_limit(cfg))


# The request after a sheet over the cap (WP8.23). Haiku's sheet of Dec 3, 2026 was 218 words against "under 100".
_TOO_LONG = ("That sheet is {n} words long, too long to show you every turn. Write it again, shorter: under {words} "
             "words in all, each part one or two short sentences. Reply with only the sheet.")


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


def _too_long(sheet: str, cfg: CharacterConfig) -> bool:
    """Whether the sheet (without the name line ``set_character`` drops) is over ``[character] sheet_tokens``."""
    return sheet_over_cap(drop_name_lines(sheet)[0], cfg.sheet_tokens)


def write_sheet(
    model: Any,
    cfg: CharacterConfig,
    *,
    seed_for: Callable[[int], int],
    screenshot_png: bytes | None = None,
) -> SheetOutcome:
    """Ask ``model`` for the character sheet. A reply that cannot be used is tried once more with the reason;
    a server error is not retried. Never raises. ``seed_for(attempt)`` gives each call's seed.

    A sheet over ``[character] sheet_tokens`` (WP8.23) is asked for once more in the same conversation, saying
    how many words it had and the limit (``_TOO_LONG``); the shorter of the two usable sheets is kept, and
    ``set_character`` cuts it fairly if it is still over (``memory.cut_sheet``). Logged as ``length_retry``
    (``words``, ``limit``, then ``retry_words`` or ``retry_failed``, and ``kept``: ``first`` or ``retry``) and
    as an ``attempts`` entry with ``invalid_reason`` ``too_long``. At most two calls in all: a sheet that came
    on the retry for an unusable first reply is not asked for again."""
    messages = build_sheet_prompt(cfg, screenshot_png)
    info: dict[str, Any] = {
        "prompt": sheet_prompt_text(messages), "raw": None, "thinking": None, "truncated": False,
        "invalid_reason": None, "attempts": [], "seeds": [], "calls": [], "latency_s": None,
        "prompt_tokens": None, "completion_tokens": None,
    }
    latency, answered, failure, sheet = 0.0, False, None, None
    long_sheet: str | None = None   # a first sheet over the cap, kept while the retry is asked for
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
        if long_sheet is not None:   # the answer to _TOO_LONG
            retry = info["length_retry"]
            if sheet is None:
                retry["retry_failed"] = reason
            else:
                retry["retry_words"] = sheet_words(sheet)
            if sheet is None or len(sheet) > len(long_sheet):
                sheet, reason = long_sheet, None
                info["invalid_reason"] = None
            retry["kept"] = "first" if sheet is long_sheet else "retry"
            failure = None
            break
        if sheet is not None and attempt == 0 and _too_long(sheet, cfg):
            long_sheet, words, sheet = sheet, sheet_words(sheet), None
            info["length_retry"] = {"words": words, "limit": sheet_word_limit(cfg)}
            info["attempts"].append({"raw": response.text, "invalid_reason": "too_long", "words": words,
                                     "truncated": response.truncated})
            messages = [
                *messages,
                {"role": "assistant", "content": response.text},
                {"role": "user", "content": _TOO_LONG.format(n=words, words=sheet_word_limit(cfg))},
            ]
            continue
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
    if sheet is None and long_sheet is not None:   # the retry met a server error: the first sheet stands
        info["length_retry"].update(retry_failed=failure, kept="first")
        sheet, failure = long_sheet, None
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
