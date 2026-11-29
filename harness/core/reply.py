"""Model reply schema and validation.

A reply is one JSON object shaped as in the spec's "Actions and turn loop"
section. ``parse_reply`` returns a ``ParsedReply`` or raises ``InvalidReply``
with a machine-readable reason code. Nothing here repairs broken JSON.

Rules, in the order they are checked:

1. ``truncated=True`` is always invalid, whatever the text says.
2. The text, minus surrounding whitespace and an optional single Markdown code
   fence, must be exactly one JSON object with no duplicate keys and no NaN or
   Infinity. Anything else (prose, two objects, trailing commas) is ``not_json``.
3. Top-level fields: ``reasoning`` and ``actions`` required, ``note`` optional,
   nothing else. Each action: ``button`` required, ``count`` optional, nothing else.
4. Field types: ``reasoning`` string; ``actions`` list of objects; ``note``
   string or null.
5. ``button`` is one of the eight ``Button`` values, matched case-insensitively.
6. ``count`` defaults to 1 and must be an integer of at least 1. Booleans,
   floats and numeric strings are rejected.
7. Presses summed over all actions must be between 1 and
   ``MAX_PRESSES_PER_TURN``. An empty ``actions`` list is ``no_actions``; a
   total over the limit is ``too_many_presses``, and the list is never cut short.
8. A ``note`` that is empty or whitespace-only becomes ``None``.

Standard library only, apart from ``harness.core.interfaces``.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from harness.core.interfaces import MAX_PRESSES_PER_TURN, Button, Press

REASON_CODES = (
    "truncated",
    "not_json",
    "not_object",
    "missing_field",
    "extra_field",
    "bad_type",
    "bad_button",
    "bad_count",
    "no_actions",
    "too_many_presses",
)

_BUTTON_BY_NAME = {button.value: button for button in Button}

# JSON Schema for the reply, sent to runtimes that support schema-constrained
# output. ``maxItems`` is only a necessary bound (every action is at least one
# press); the 12-press total is enforced by parse_reply.
REPLY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "reasoning": {"type": "string"},
        "actions": {
            "type": "array",
            "minItems": 1,
            "maxItems": MAX_PRESSES_PER_TURN,
            "items": {
                "type": "object",
                "properties": {
                    "button": {"type": "string", "enum": [b.value for b in Button]},
                    "count": {"type": "integer", "minimum": 1},
                },
                "required": ["button"],
                "additionalProperties": False,
            },
        },
        "note": {"type": ["string", "null"]},
    },
    "required": ["reasoning", "actions"],
    "additionalProperties": False,
}


class InvalidReply(Exception):
    """A model reply that failed validation.

    ``reason`` is one of ``REASON_CODES`` and is meant for the turn log and the
    invalid-reply metric. ``message`` is a short plain-English explanation.
    """

    def __init__(self, reason: str, message: str):
        if reason not in REASON_CODES:
            raise ValueError(f"unknown reply reason code: {reason!r}")
        super().__init__(f"{reason}: {message}")
        self.reason = reason
        self.message = message


@dataclass(frozen=True)
class ParsedReply:
    reasoning: str
    presses: tuple[Press, ...]
    note: str | None


# A single Markdown fence around the whole reply, with an optional "json" tag.
_FENCE = re.compile(r"\A```[ \t]*(?:json)?[ \t]*\n?(.*?)\n?[ \t]*```\Z", re.DOTALL | re.IGNORECASE)


def _unwrap(text: str) -> str:
    stripped = text.strip()
    match = _FENCE.match(stripped)
    return match.group(1).strip() if match else stripped


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-standard JSON constant {name}")


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def _kind(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, str):
        return "a string"
    if isinstance(value, list):
        return "a list"
    return "an object"


def _describe(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= 40 else text[:37] + "..."


def _check_keys(obj: dict[str, Any], required: tuple[str, ...], optional: tuple[str, ...], where: str) -> None:
    missing = [key for key in required if key not in obj]
    if missing:
        names = ", ".join(repr(key) for key in missing)
        raise InvalidReply("missing_field", f"{where} is missing {names}")
    extra = [key for key in obj if key not in required and key not in optional]
    if extra:
        names = ", ".join(repr(key) for key in extra)
        raise InvalidReply("extra_field", f"{where} has fields that are not allowed: {names}")


def _parse_button(raw: Any, index: int) -> Button:
    button = _BUTTON_BY_NAME.get(raw.upper()) if isinstance(raw, str) else None
    if button is None:
        allowed = ", ".join(_BUTTON_BY_NAME)
        raise InvalidReply("bad_button", f"action {index} has button {_describe(raw)}; allowed buttons are {allowed}")
    return button


def _parse_count(raw: Any, index: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise InvalidReply("bad_count", f"action {index} count must be an integer, not {_describe(raw)}")
    if raw < 1:
        raise InvalidReply("bad_count", f"action {index} count must be at least 1, not {raw}")
    return raw


def _parse_action(item: Any, index: int) -> Press:
    if not isinstance(item, dict):
        raise InvalidReply("bad_type", f"action {index} must be an object, not {_kind(item)}")
    where = f"action {index}"
    _check_keys(item, required=("button",), optional=("count",), where=where)
    button = _parse_button(item["button"], index)
    count = _parse_count(item.get("count", 1), index)
    return Press(button=button, count=count)


def parse_reply(text: str, truncated: bool = False) -> ParsedReply:
    """Validate a model reply and return its parts, or raise ``InvalidReply``."""
    if truncated:
        raise InvalidReply("truncated", "the reply hit the output token limit before it finished")

    body = _unwrap(text)
    try:
        data = json.loads(
            body,
            object_pairs_hook=_no_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except ValueError as exc:
        raise InvalidReply("not_json", f"the reply is not one valid JSON object ({exc})") from None

    if not isinstance(data, dict):
        raise InvalidReply("not_object", f"the top level is {_kind(data)}, not an object")

    _check_keys(data, required=("reasoning", "actions"), optional=("note",), where="the reply")

    reasoning = data["reasoning"]
    if not isinstance(reasoning, str):
        raise InvalidReply("bad_type", f"reasoning must be a string, not {_kind(reasoning)}")

    actions = data["actions"]
    if not isinstance(actions, list):
        raise InvalidReply("bad_type", f"actions must be a list, not {_kind(actions)}")

    presses = tuple(_parse_action(item, index) for index, item in enumerate(actions, start=1))
    if not presses:
        raise InvalidReply("no_actions", "actions is empty; give at least one press")
    total = sum(press.count for press in presses)
    if total > MAX_PRESSES_PER_TURN:
        raise InvalidReply(
            "too_many_presses",
            f"the actions add up to {total} presses; the limit is {MAX_PRESSES_PER_TURN}",
        )

    note = data.get("note")
    if note is not None and not isinstance(note, str):
        raise InvalidReply("bad_type", f"note must be a string or null, not {_kind(note)}")
    if note is not None and note.strip() == "":
        note = None

    return ParsedReply(reasoning=reasoning, presses=presses, note=note)


_SHAPE = (
    '{"reasoning": "one or two sentences", '
    '"actions": [{"button": "UP", "count": 3}, {"button": "A"}], '
    '"note": "optional text"}'
)


def retry_message(error: InvalidReply) -> str:
    """Two plain sentences to send back to the model on its single retry."""
    if error.reason == "truncated":
        first = "Your last reply was cut off before it finished, so it could not be used; keep the reasoning to one or two sentences"
    else:
        first = f"Your last reply was not valid: {error.message}"
    return (
        f"{first}. Reply again with only one JSON object shaped like {_SHAPE}, "
        f"using buttons A, B, UP, DOWN, LEFT, RIGHT, START or SELECT and at most "
        f"{MAX_PRESSES_PER_TURN} presses in total."
    )
