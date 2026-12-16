"""Model reply schema and validation.

A reply is one JSON object shaped as in the spec's "Actions and turn loop"
section. ``parse_reply`` returns a ``ParsedReply`` or raises ``InvalidReply``
with a machine-readable reason code. Nothing here repairs broken JSON.

Rules, in the order they are checked:

1. ``truncated=True`` is always invalid, whatever the text says.
2. The text, minus surrounding whitespace and an optional single Markdown code
   fence, must be exactly one JSON object with no duplicate keys and no NaN or
   Infinity. Anything else (prose, two objects, trailing commas) is ``not_json``.
   With ``rescue=True`` one exception is made: when the text holds exactly one complete
   JSON object (found anywhere in it, between prose or inside a fence) and that object
   has a ``reasoning`` field, the object is taken as the reply and checked by the rules
   below, and the parsed reply says ``rescued`` so the log can count it. The text is
   repaired in one case only: an object missing nothing but its final ``}`` gets it
   (``_closed``). Any other broken object stays ``not_json``, and its message (shown on the retry,
   and in the next turn's feedback when the turn is skipped) says what is wrong with it rather than
   "one JSON object and nothing else" (``json_problem``, WP8.20).
3. Top-level fields: ``reasoning`` and ``actions`` required, ``note`` optional,
   nothing else. Each action: ``button`` required, ``count`` optional, nothing else.
4. Field types: ``reasoning`` string; ``actions`` list of objects; ``note``
   string or null.
5. ``button`` is one of the eight ``Button`` values, matched case-insensitively.
6. ``count`` defaults to 1 and must be an integer of at least 1. Booleans,
   floats and numeric strings are rejected.
7. Presses summed over all actions must be at least 1 (an empty ``actions`` list is
   ``no_actions``). A total over ``MAX_PRESSES_PER_TURN`` does not make the reply invalid: the
   actions are used in order for as long as the running total stays within the limit, the rest
   are dropped, and ``ParsedReply.presses_cut`` says ``(asked, used)`` so the loop can log it and tell
   the model. An action is never cut inside (``UP`` with a count of 8 is used whole or not at all; a
   walk counts as one), so the used total can be under the limit. Only a first action that alone is over
   the limit leaves nothing to use: that is ``too_many_presses``. (Until Nov 29, 2026 every total over the
   limit was ``too_many_presses`` and cost a retry; 17 turns of the longest real run, and the retry dropped
   the ``goals`` the first reply carried.)
8. A ``note`` that is empty or whitespace-only becomes ``None``.

With the knowledge base on (``parse_reply(..., knowledge=True)``) the reply
may also carry ``goals``, ``remember`` and ``recall``, and ``note`` is not
allowed (the knowledge base replaces the notes, and the rules do not offer
it). With it off those three are ``extra_field`` and everything above is
unchanged, so a run without the feature behaves as before.

9. ``goals``: a list of strings, at most ``MAX_GOALS`` after blank items are
   dropped (``too_many_goals``). An empty list clears the goals; leaving the
   field out, or null, keeps them.
10. ``remember``: a list of objects; past ``MAX_REMEMBER`` the first ones are kept and
    ``writes_cut`` says ``(sent, kept)`` (until Nov 29, 2026 such an answer was refused whole as
    ``too_many_writes``, and three reflections of one run lost their goals to it),
    each with exactly ``name`` (1 to ``MAX_NAME_CHARS`` characters after
    flattening, else ``bad_name``) and ``text`` (a string or null; empty or
    null deletes the entry), and optionally ``basis``: ``saw``, ``told`` or
    ``guess`` (any case). Any other basis value, of any type, means no basis;
    it never makes the reply invalid.
11. ``recall``: a list of names, at most ``MAX_RECALL`` after blank items and
    repeats are dropped (more are cut to the first ``MAX_RECALL``, rule 11c), each at most
    ``MAX_NAME_CHARS`` characters (``bad_name``).
11b. A ``recall`` sent as an action (an item ``{"recall": [...]}`` or ``{"recall": "name"}`` in
    ``actions``, with no other key) is taken out of the actions and its names are added after the
    reply's own ``recall``, which rule 11 then checks; ``ParsedReply.recall_moved`` names the items so
    the loop can log it. Only when other actions are left: a reply whose actions are all such items
    falls under rule 11c (until WP8.56 it was refused as ``missing_field``). WP2.24: 6 of the 7 skipped
    turns of Qwen 4 35B in bench M2 (Dec 7, 2026) were such a reply, 5 of them with no other action.
11c. A reply whose actions are only such items, or empty, and that names at least one entry to recall
    is refused as ``recall_only`` with the names on ``InvalidReply.names``: the loop answers the retry with
    those entries in full and asks for the actions (WP8.56; 9 of the 11 skipped turns of Qwen 4's long game
    at T8914-10004 were such replies, each a whole turn lost). More than ``MAX_RECALL`` names keep the first
    ones (``ParsedReply.recall_cut``); until WP8.56 the whole reply was refused (``too_many_recalls``,
    2 turns there) and the model was never told the limit.

Text length is not a reply limit: the knowledge base cuts a long text or goal
and tells the model so on its next turn.

With commentary on (``parse_reply(..., commentary=True)``, the ``commentary``
switch) the reply may also carry ``comment``, the model's own remarks for people
watching. It works with the notes or with the knowledge base. With the switch
off, ``comment`` is ``extra_field`` like any other field the rules do not offer.

12. ``comment``: a string or null. Flattened to one line; empty, blank or null
    means no comment. A comment is never a reason to reject the reply and lose
    the presses: one that is not a string is dropped and ``ParsedReply.comment_problem``
    says why, so the loop can tell the model. A comment that is too long is
    kept whole here, like a knowledge text; the loop cuts it to
    ``prompt.comment_tokens`` and tells the model.

With side goals on (``parse_reply(..., side_goals=True)``, the ``side_goals`` switch, which needs the
knowledge base) the reply may also carry ``side_goals``: a list of at most ``MAX_SIDE_GOALS`` strings
that replaces the whole list. Like ``comment`` it is never a reason to reject the reply and lose the
presses: a value that is not a list of strings, or is too long a list, is dropped whole and
``ParsedReply.side_goals_problem`` says why, so the loop can log it and tell the model. With the
switch off, ``side_goals`` is ``extra_field`` like any other field the rules do not offer.

A reflection reply (``parse_reflection``) may also carry ``set_aside``: a list of at most
``MAX_SET_ASIDE`` strings that replaces the list of goals the harness keeps for the model (goals left
out of its goals list). It is parsed like ``side_goals``: a value that cannot be used is dropped whole
and ``ParsedReflection.set_aside_problem`` says why. A normal turn's reply has no such field: it is
``extra_field`` there.

With place notes on (``parse_reply(..., place_notes=True)``, the ``place_notes`` switch, which needs the
knowledge base) the reply may also carry ``place_note``: one lasting thing about the current place, as
text. Like ``comment`` it is never a reason to reject the reply: one that is not text is dropped and
``ParsedReply.place_note_problem`` says why. A reflection may also carry ``place_note`` and
``drop_place_notes`` (a list of note numbers; anything else is dropped whole, with
``drop_place_notes_problem``). With the switch off both are ``extra_field``.

With the pathfinder on (``parse_reply(..., pathfinder=True)``, the
``pathfinder`` switch) an action may instead be ``{"walk_to": [x, y]}``: walk
to that tile of the current place (``WalkTo``), or ``{"go_to": "name"}``: walk to a
place it knows by name (``GoTo``). With the switch off such an item is rejected
exactly as before (``missing_field``: it has no ``button``).

13. ``walk_to``: a list of exactly two integers
    (booleans, floats and strings are ``bad_type``). Any integers are accepted;
    whether the tile is in the place is the adapter's to say. It counts as one
    press toward ``MAX_PRESSES_PER_TURN``.
14. ``go_to`` (same switch): a string that is not blank
    once flattened to one line (anything else is ``bad_type``), kept flattened (``GoTo``).
    Whether the adapter knows the place is its to say: an unknown name is never an
    invalid reply. It counts as one press.
15. A walk item may also carry ``button`` (and ``count``): ``{"walk_to": [3, 11], "button": "A"}`` is
    read as the walk followed by the press, two actions, each counted as usual (so the presses asked for
    stay honest), and ``ParsedReply.split_items`` lists the numbers of such items so the loop can log
    them. Any other extra field, or ``walk_to`` with ``go_to``, is still ``extra_field``. (Until Nov 29,
    2026 such an item was ``extra_field`` and cost a retry; a real run did it on its first turn in a
    new place.)

With menu choice on (``parse_reply(..., menu_choice=True)``, the ``menu_choice`` switch) an action
may also be ``{"choose": "NAME"}``: pick the entry of the menu on screen named NAME (``Choose``).
With the switch off such an item is rejected exactly as before (``missing_field``: it has no
``button``).

16. ``choose``: a string that is not blank once flattened to one line (anything else is
    ``bad_type``), kept flattened. No other field may go with it (``extra_field``). Whether the menu
    on screen has such an entry is the adapter's to say: an unknown name is never an invalid reply.
    It counts as one press.

With the explore action on (``parse_reply(..., explore=True)``, the ``explore_action`` switch, WP7.33) an
action may also be ``{"explore": true}``: walk by itself to what the adapter's exploration memory names
next (``Explore``). With the switch off such an item is rejected exactly as before (``missing_field``).

17. ``explore``: the value must be ``true`` (anything else is ``bad_type``). Like a walk it may also carry
    ``button`` (and ``count``), read as the explore followed by the press (rule 15). Any other field is
    ``extra_field``. Whether it may run on this turn is not the parser's to say: an explore sent on a
    turn it is not offered is a valid reply (the adapter presses nothing and says so). It counts as one
    press.

With naming on (``parse_reply(..., naming=True)``, the ``naming`` switch, WP7.40) an action may also be
``{"type": "NAME"}``: type NAME on the naming screen and confirm it (``TypeName``). With the switch off
such an item is rejected exactly as before (``missing_field``).

18. ``type``: a string, flattened to one line (``clean_line``: outer spaces dropped); an empty string is
    allowed and means "confirm with nothing typed". Anything that is not a string is ``bad_type``. No other
    field may go with it (``extra_field``). Whether the screen can take the name (its characters, its
    length) is the adapter's to say: a name it cannot type is never an invalid reply. It counts as one
    press.

With the claim test on (``parse_reply(..., claim_test=True)``, the ``claim_test`` switch, WP8.43) an action
may also be ``{"test": 1}``: be walked toward what the open offer names (``ClaimTest``). With the switch off
such an item is rejected exactly as before (``missing_field``).

19. ``test``: the value must be ``1`` (``true`` is read as 1 too; anything else is ``bad_type``). No other
    field may go with it (``extra_field``). Whether an offer is open is not the parser's to say: a test sent
    with no offer open is a valid reply (the adapter presses nothing and says so). It counts as one press.

With the turn action on (``parse_reply(..., turn_action=True)``, the ``turn_action`` switch, WP7.82) an action
may also be ``{"turn": "DOWN"}``: turn to face that way without a step (``Turn``). With the switch off such an item
is rejected exactly as before (``missing_field``).

20. ``turn``: UP, DOWN, LEFT or RIGHT in any case (anything else is ``bad_type``). Like a walk it may also carry
    ``button`` (and ``count``), read as the turn followed by the press (rule 15). Any other field is ``extra_field``.
    Whether the player can turn in place is the adapter's to say. It counts as one press.

With the knowledge base on, a reply (and a reflection) may also carry ``done``: the goals that are
finished or no longer make sense, as a list of text (at most ``MAX_GOALS + MAX_SIDE_GOALS``). It is
parsed like ``side_goals``: never a reason to reject the reply; a value that cannot be used is dropped
whole and ``done_problem`` says why. The knowledge base takes those goals off for good
(``KnowledgeBase.finish``); goals left out of ``goals`` are set aside instead.

With the ``intent`` switch (WP8.37, with the knowledge base) a reply (and a reflection, ``intent=True``)
may also carry ``step``: ``{"goal", "do", "until", "status"}`` or a plain string, read by
``intent.parse_step``. Like ``next`` it is never a reason to reject the reply; what cannot be used is left
out and ``step_problem`` says why.

With the knowledge base on, a reply (and a reflection) may also carry ``next`` (WP4.10): one sentence
saying what the model will do differently and what it expects to see, asked for by the escalated
notice. A string or null, flattened to one line; like ``comment`` it is never a reason to reject the
reply: one that is not text is dropped and ``next_problem`` says why. The knowledge base keeps it
(``KnowledgeBase.set_next``), cut to ``prompt.next_tokens``.

``action_text`` and ``actions_text`` word actions for the history and logs
("UP x3", "walk to (36,20)", 'go to "Mart"', 'choose "FIGHT"', "explore"); ``action_json`` and ``action_from_json``
are the turn log's form of an action and of an executed item.

A reflection reply (``parse_reflection``) has ``reasoning`` and optional
``goals`` and ``remember`` only, with the same rules, and no ``actions``.

Goal review (``parse_reflection(..., review=True)``, the ``goal_review`` switch, WP8.17). A reflection
may also carry ``review``: a list with one item per goal, ``{"goal": 1, "verdict": "keep", "because":
"...", "next": "..."}``. ``goal`` is the label the prompt showed (a number for a goal, a letter for a side
goal; ``"goal 2"``, ``"2."`` or ``"Side goal B"`` are read as the label too) or else the goal's text;
``verdict`` is ``keep``, ``done`` or ``drop`` (any case); ``because`` and ``next`` are text. Like
``side_goals``, nothing in ``review`` makes the reply invalid: every item is kept as a ``ReviewItem``
(what could not be read is None) and the loop decides, per goal, whether the answer can be used
(``memory.resolve_review``) and asks again for the goals left without one. A ``review`` that is not a
list is dropped whole (``review_problem``). Under the switch ``goals`` only adds goals, so a list of up to
twice ``MAX_GOALS`` (the old goals sent back with the new ones) is not ``too_many_goals``: the knowledge
base keeps what fits. ``parse_review_reply`` reads the answer to that follow-up question: one JSON object
with ``review`` (a bare list is taken as the review), anything else in it ignored but ``next``.

Character (``parse_reply(..., character=True)`` and ``parse_reflection(..., character=True)``, the
``character`` switch, WP8.21). A turn's reply may not change the character sheet: a ``character`` field in it
is dropped, never an invalid reply, and ``character_problem`` says so. A reflection may carry ``character``:
the whole new sheet as text (an object of parts or a list of lines is read too, ``memory.sheet_from_value``);
one that cannot be used is dropped (``character_problem``). With the switch the reply schema makes
``comment`` required (from WP8.21, when the comment was asked for every turn); a reply without one is still
valid. Since WP8.66 the schema lists it right after ``actions``, as the rules do; the parser takes any order.

Standard library only, apart from ``harness.core.interfaces`` and
``harness.core.memory``.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from harness.core.interfaces import (MAX_PRESSES_PER_TURN, WALKS, Action, Button, Choose, ClaimTest, Explore, GoTo,
                                     Press, Turn, TypeName, WalkTo)
from harness.core.intent import STATUSES, StepInput, parse_step
from harness.core.memory import MAX_GOALS, MAX_SET_ASIDE, MAX_SIDE_GOALS, clean_line, parse_basis, sheet_from_value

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

#: Reason codes that only the knowledge-base fields produce.
KNOWLEDGE_REASON_CODES = (
    "too_many_goals",
    "too_many_writes",
    "too_many_recalls",
    "bad_name",
    "recall_only",
)

MAX_REMEMBER = 5
"""Entries one reply may write."""
MAX_RECALL = 5
"""Names one reply may recall."""
MAX_NAME_CHARS = 60
"""Longest entry name, in characters after flattening."""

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

_GOALS_SCHEMA: dict[str, Any] = {"type": "array", "maxItems": MAX_GOALS, "items": {"type": "string"}}
_REMEMBER_SCHEMA: dict[str, Any] = {
    "type": "array",
    "maxItems": MAX_REMEMBER,
    "items": {
        "type": "object",
        "properties": {
            "name": {"type": "string"}, "text": {"type": ["string", "null"]}, "basis": {"type": ["string", "null"]},
        },
        "required": ["name", "text"],
        "additionalProperties": False,
    },
}
_RECALL_SCHEMA: dict[str, Any] = {"type": "array", "maxItems": MAX_RECALL, "items": {"type": "string"}}


_COMMENT_SCHEMA: dict[str, Any] = {"type": ["string", "null"]}
_PLACE_NOTE_SCHEMA: dict[str, Any] = {"type": ["string", "null"]}
_DROP_PLACE_NOTES_SCHEMA: dict[str, Any] = {"type": "array", "items": {"type": "integer", "minimum": 1}}
_SIDE_GOALS_SCHEMA: dict[str, Any] = {"type": "array", "maxItems": MAX_SIDE_GOALS, "items": {"type": "string"}}
_SET_ASIDE_SCHEMA: dict[str, Any] = {"type": "array", "maxItems": MAX_SET_ASIDE, "items": {"type": "string"}}
MAX_DONE = MAX_GOALS + MAX_SIDE_GOALS
"""Goals one ``done`` may name."""
_DONE_SCHEMA: dict[str, Any] = {"type": "array", "maxItems": MAX_DONE, "items": {"type": "string"}}
_NEXT_SCHEMA: dict[str, Any] = {"type": ["string", "null"]}
_STEP_SCHEMA: dict[str, Any] = {
    "type": ["object", "string", "null"],
    "properties": {
        "goal": {"type": ["integer", "string"]},
        "do": {"type": "string"},
        "until": {"type": "string"},
        "status": {"type": "string", "enum": list(STATUSES)},
    },
    "additionalProperties": False,
}
_REVIEW_SCHEMA: dict[str, Any] = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "goal": {"type": ["integer", "string"]},
            "verdict": {"type": "string", "enum": ["keep", "done", "drop"]},
            "because": {"type": "string"},
            "next": {"type": "string"},
        },
        "required": ["goal", "verdict"],
        "additionalProperties": False,
    },
}

_WALK_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"walk_to": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2}},
    "required": ["walk_to"],
    "additionalProperties": False,
}
_GO_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"go_to": {"type": "string", "minLength": 1}},
    "required": ["go_to"],
    "additionalProperties": False,
}
# A walk item may also carry a press for after it (rule 15). The schema keeps offering the plain forms only.
_WALK_THEN_PRESS = ("button", "count")
_CHOOSE_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"choose": {"type": "string", "minLength": 1}},
    "required": ["choose"],
    "additionalProperties": False,
}
_TYPE_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"type": {"type": "string"}},
    "required": ["type"],
    "additionalProperties": False,
}
_EXPLORE_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"explore": {"type": "boolean", "enum": [True]}},
    "required": ["explore"],
    "additionalProperties": False,
}
_TURN_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"turn": {"type": "string", "enum": ["UP", "DOWN", "LEFT", "RIGHT"]}},
    "required": ["turn"],
    "additionalProperties": False,
}
_TEST_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"test": {"type": "integer", "enum": [1]}},
    "required": ["test"],
    "additionalProperties": False,
}


def reply_schema(
    *, knowledge: bool = False, commentary: bool = False, side_goals: bool = False, pathfinder: bool = False,
    place_notes: bool = False, menu_choice: bool = False, explore: bool = False, character: bool = False,
    naming: bool = False, intent: bool = False, claim_test: bool = False, turn_action: bool = False,
) -> dict[str, Any]:
    """The reply schema for the ``knowledge_base``, ``commentary``, ``side_goals``, ``pathfinder``,
    ``place_notes`` and ``menu_choice`` switches. All off, it is ``REPLY_SCHEMA`` itself. ``comment``
    comes first, as it is written first; under ``character`` it comes right after ``actions`` (WP8.66). ``explore`` adds the explore item: the loop passes it only on a
    turn the explore action is offered (WP7.33), so the schema never names it otherwise. ``naming`` adds the
    type item (WP7.40). ``intent`` (with ``knowledge``) adds ``step`` after ``next`` (WP8.37). ``claim_test``
    adds the test item: the loop passes it only while a claim's test is offered (WP8.43). ``turn_action``
    adds the turn item (WP7.82)."""
    if not knowledge and not commentary and not pathfinder and not menu_choice and not explore and not naming \
            and not claim_test and not turn_action:
        return REPLY_SCHEMA
    properties = dict(REPLY_SCHEMA["properties"])
    if pathfinder or menu_choice or explore or naming or claim_test or turn_action:
        actions = dict(properties["actions"])
        items = [actions["items"]] + ([_WALK_ITEM_SCHEMA, _GO_ITEM_SCHEMA] if pathfinder else []) \
            + ([_CHOOSE_ITEM_SCHEMA] if menu_choice else []) + ([_TYPE_ITEM_SCHEMA] if naming else []) \
            + ([_TURN_ITEM_SCHEMA] if turn_action else []) \
            + ([_EXPLORE_ITEM_SCHEMA] if explore else []) + ([_TEST_ITEM_SCHEMA] if claim_test else [])
        actions["items"] = {"anyOf": items}
        properties["actions"] = actions
    if knowledge:
        del properties["note"]
        properties.update(goals=_GOALS_SCHEMA)
        if side_goals:
            properties.update(side_goals=_SIDE_GOALS_SCHEMA)
        properties.update(done=_DONE_SCHEMA, next=_NEXT_SCHEMA)
        if intent:
            properties.update(step=_STEP_SCHEMA)
        properties.update(remember=_REMEMBER_SCHEMA, recall=_RECALL_SCHEMA)
        if place_notes:
            properties.update(place_note=_PLACE_NOTE_SCHEMA)
    if commentary and character:
        # written after the actions are chosen (WP8.66); not required: since WP8.23 a comment is sent only at a
        # moment, and a required field would force one on every turn under strict schema decoding
        ordered: dict[str, Any] = {}
        for key, value in properties.items():
            ordered[key] = value
            if key == "actions":
                ordered["comment"] = {"type": "string"}
        return {**REPLY_SCHEMA, "properties": ordered}
    if commentary:
        properties = {"comment": _COMMENT_SCHEMA, **properties}
    return {**REPLY_SCHEMA, "properties": properties}


#: Schema of a reflection reply: no actions.
REFLECTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "reasoning": {"type": "string"},
        "goals": _GOALS_SCHEMA,
        "side_goals": _SIDE_GOALS_SCHEMA,
        "done": _DONE_SCHEMA,
        "next": _NEXT_SCHEMA,
        "set_aside": _SET_ASIDE_SCHEMA,
        "remember": _REMEMBER_SCHEMA,
    },
    "required": ["reasoning"],
    "additionalProperties": False,
}


def reflection_schema(*, place_notes: bool = False, review: bool = False, character: bool = False,
                      intent: bool = False) -> dict[str, Any]:
    """The reflection schema; with ``place_notes`` it also has ``place_note`` and ``drop_place_notes``,
    with ``review`` (the ``goal_review`` switch) ``review``, right after ``reasoning``, and ``goals``
    with twice the length limit; with ``character`` (the ``character`` switch) ``character``, a text; with
    ``intent`` (WP8.37) ``step``."""
    if intent:
        base = reflection_schema(place_notes=place_notes, review=review, character=character)
        return {**base, "properties": {**base["properties"], "step": _STEP_SCHEMA}}
    if character:
        base = reflection_schema(place_notes=place_notes, review=review)
        return {**base, "properties": {**base["properties"], "character": {"type": ["string", "null"]}}}
    if not place_notes and not review:
        return REFLECTION_SCHEMA
    properties = dict(REFLECTION_SCHEMA["properties"])
    if review:
        reasoning = properties.pop("reasoning")
        properties = {"reasoning": reasoning, "review": _REVIEW_SCHEMA, **properties,
                      "goals": {**_GOALS_SCHEMA, "maxItems": 2 * MAX_GOALS}}
    if place_notes:
        properties.update(place_note=_PLACE_NOTE_SCHEMA, drop_place_notes=_DROP_PLACE_NOTES_SCHEMA)
    return {**REFLECTION_SCHEMA, "properties": properties}


class InvalidReply(Exception):
    """A model reply that failed validation.

    ``reason`` is one of ``REASON_CODES`` or ``KNOWLEDGE_REASON_CODES`` and is
    meant for the turn log and the invalid-reply metric. ``message`` is a
    short plain-English explanation.
    """

    def __init__(self, reason: str, message: str):
        if reason not in REASON_CODES and reason not in KNOWLEDGE_REASON_CODES:
            raise ValueError(f"unknown reply reason code: {reason!r}")
        super().__init__(f"{reason}: {message}")
        self.reason = reason
        self.names: tuple[str, ...] = ()
        """For ``recall_only`` (rule 11c): the names the reply asked to recall, checked by rule 11."""
        self.message = message


@dataclass(frozen=True)
class MemoryWrite:
    """One item of ``remember``. A ``text`` that is None or blank deletes the entry."""

    name: str
    text: str | None
    basis: str | None = None
    """``saw``, ``told`` or ``guess`` (``memory.BASES``); None when the item had none or another value."""


@dataclass(frozen=True)
class ParsedReply:
    reasoning: str
    presses: tuple[Action, ...]
    """The actions: ``Press`` items, and ``WalkTo`` and ``GoTo`` items under the pathfinder switch."""
    note: str | None
    goals: tuple[str, ...] | None = None
    """The new goal list, or None when the reply did not send one."""
    remember: tuple[MemoryWrite, ...] = ()
    recall: tuple[str, ...] = ()
    comment: str | None = None
    """The model's comment, flattened to one line, or None (none sent, or not usable)."""
    comment_problem: str | None = None
    """Why a ``comment`` that was sent could not be used (it was dropped), or None."""
    side_goals: tuple[str, ...] | None = None
    """The new side-goal list, or None when the reply did not send one (or it was dropped)."""
    side_goals_problem: str | None = None
    """Why ``side_goals`` that were sent could not be used (they were dropped), or None."""
    place_note: str | None = None
    """The note on the current place (``place_notes`` switch), flattened, or None."""
    place_note_problem: str | None = None
    """Why a ``place_note`` that was sent could not be used (it was dropped), or None."""
    no_reasoning: bool = False
    """True when the reply sent actions and no ``reasoning`` (``reasoning`` is then empty; WP8.62)."""
    rescued: bool = False
    """True when the object was taken out of a text that was not JSON alone (``rescue=True``)."""
    writes_cut: tuple[int, int] | None = None
    """``(sent, kept)`` when ``remember`` held more items than ``MAX_REMEMBER``: the first ones were kept."""
    presses_cut: tuple[int, int] | None = None
    """``(asked, used)`` when the actions came to more than ``MAX_PRESSES_PER_TURN`` presses and
    ``presses`` holds only the first whole actions that fit (see rule 7); None otherwise."""
    presses_dropped: tuple[Action, ...] = ()
    """The actions left out by that cut, in order (empty when none were): the next feedback names them (the app's
    first game, item 4: 12 replies were cut, and "the rest were dropped" said nothing of which)."""
    done: tuple[str, ...] = ()
    """The goals the reply says are finished (``done``), flattened; empty when none were sent."""
    done_problem: str | None = None
    """Why a ``done`` that was sent could not be used (it was dropped), or None."""
    split_items: tuple[int, ...] = ()
    """The numbers (from 1) of the reply's action items that carried a walk and a button, each read as
    the walk followed by the press (rule 15)."""
    next: str | None = None
    """What the model says it will do differently (``next``), flattened; None when none was sent."""
    next_problem: str | None = None
    """Why a ``next`` that was sent could not be used (it was dropped), or None."""
    character_problem: str | None = None
    """With the ``character`` switch: why a ``character`` sent in a turn's reply was left out, or None."""
    step: StepInput | None = None
    """With the ``intent`` switch: the ``step`` as sent (``intent.parse_step``), or None when none was sent."""
    step_problem: str | None = None
    """Why a ``step`` that was sent could not be used whole (it, or its status, was left out), or None."""
    recall_moved: tuple[int, ...] = ()
    """The numbers (from 1) of the reply's action items that were a ``recall`` sent as an action, taken
    out of the actions and added to ``recall`` (rule 11b); empty when there was none."""
    recall_cut: tuple[int, int] | None = None
    """``(sent, kept)`` when ``recall`` named more than ``MAX_RECALL`` entries: the first ones were kept
    (rule 11); None otherwise."""


@dataclass(frozen=True)
class ReviewItem:
    """One item of a reflection's ``review`` as sent. ``label`` is the goal's label read from ``goal``
    (``"2"``, ``"B"``), else None; ``text`` the goal named by its words when ``goal`` was text and not a
    label; ``verdict`` ``keep``, ``done`` or ``drop`` (lower case), else None and ``bad_verdict`` holds
    what was sent; ``because`` and ``next`` flattened, None when absent or not text. ``raw`` is the item
    as it came, for the log."""

    label: str | None
    text: str | None
    verdict: str | None
    because: str | None = None
    next: str | None = None
    bad_verdict: object = None
    raw: object = None


@dataclass(frozen=True)
class ParsedReflection:
    reasoning: str
    goals: tuple[str, ...] | None = None
    remember: tuple[MemoryWrite, ...] = ()
    side_goals: tuple[str, ...] | None = None
    side_goals_problem: str | None = None
    set_aside: tuple[str, ...] | None = None
    """The new list of goals set aside, or None when the reflection did not send one (or it was dropped)."""
    set_aside_problem: str | None = None
    place_note: str | None = None
    place_note_problem: str | None = None
    drop_place_notes: tuple[int, ...] = ()
    """Numbers of the current place's notes to delete (``place_notes`` switch)."""
    drop_place_notes_problem: str | None = None
    rescued: bool = False
    """True when the object was taken out of a text that was not JSON alone (``rescue=True``)."""
    writes_cut: tuple[int, int] | None = None
    """``(sent, kept)`` when ``remember`` held more items than ``MAX_REMEMBER``: the first ones were kept."""
    done: tuple[str, ...] = ()
    """The goals the reflection says are finished or no longer make sense."""
    done_problem: str | None = None
    next: str | None = None
    """What the model says it will do differently (``next``), flattened; None when none was sent."""
    next_problem: str | None = None
    review: tuple[ReviewItem, ...] | None = None
    """The goal review (``review=True``): the items as sent, None when no ``review`` was sent (or it was
    not a list)."""
    review_problem: str | None = None
    character: str | None = None
    """The new character sheet (``character=True``), cleaned, or None when none was sent (or it was dropped)."""
    character_problem: str | None = None
    step: StepInput | None = None
    """The ``step`` (``intent=True``), as in ``ParsedReply``."""
    step_problem: str | None = None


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


def _parse_button(raw: Any, index: int, menu_choice: bool = False) -> Button:
    button = _BUTTON_BY_NAME.get(raw.upper()) if isinstance(raw, str) else None
    if button is None:
        allowed = ", ".join(_BUTTON_BY_NAME)
        message = f"action {index} has button {_describe(raw)}; allowed buttons are {allowed}"
        name = clean_line(raw) if isinstance(raw, str) else ""
        if menu_choice and len(name) > 1 and name.upper() not in _KEYBOARD_WORDS:
            # "FIGHT" or "TACKLE" sent as a button (Ornith 9B and Qwen3.5 9B, Dec 13, 2026, 11 times; WP8.59)
            message += f'; an entry of a menu is picked with {json.dumps({"choose": name}, ensure_ascii=False)}'
        raise InvalidReply("bad_button", message)
    return button


_KEYBOARD_WORDS = ("OK", "SPACE", "BACK")
"""Words of the naming screen's keyboard, whose keys a choose does not pick."""


def _parse_count(raw: Any, index: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise InvalidReply("bad_count", f"action {index} count must be an integer, not {_describe(raw)}")
    if raw < 1:
        raise InvalidReply("bad_count", f"action {index} count must be at least 1, not {raw}")
    return raw


def _parse_walk(item: dict[str, Any], index: int) -> WalkTo:
    where = f"action {index}"
    _check_keys(item, required=("walk_to",), optional=_WALK_THEN_PRESS if "button" in item else (), where=where)
    raw = item["walk_to"]
    if not isinstance(raw, list) or len(raw) != 2 or any(isinstance(v, bool) or not isinstance(v, int) for v in raw):
        raise InvalidReply("bad_type", f"{where} walk_to must be a list of two whole numbers [x, y], not {_describe(raw)}")
    return WalkTo(raw[0], raw[1])


def _parse_go(item: dict[str, Any], index: int) -> GoTo:
    where = f"action {index}"
    _check_keys(item, required=("go_to",), optional=_WALK_THEN_PRESS if "button" in item else (), where=where)
    raw = item["go_to"]
    place = clean_line(raw) if isinstance(raw, str) else ""
    if not place:
        raise InvalidReply("bad_type", f"{where} go_to must be the name of a place, as text, not {_describe(raw)}")
    return GoTo(place)


def _parse_choose(item: dict[str, Any], index: int) -> Choose:
    where = f"action {index}"
    _check_keys(item, required=("choose",), optional=(), where=where)
    raw = item["choose"]
    name = clean_line(raw) if isinstance(raw, str) else ""
    if not name:
        raise InvalidReply("bad_type", f"{where} choose must be the name of a menu entry, as text, not {_describe(raw)}")
    return Choose(name)


def _parse_type(item: dict[str, Any], index: int) -> TypeName:
    where = f"action {index}"
    _check_keys(item, required=("type",), optional=(), where=where)
    raw = item["type"]
    if not isinstance(raw, str):
        raise InvalidReply("bad_type", f"{where} type must be the name to type, as text, not {_describe(raw)}")
    return TypeName(clean_line(raw))


def _parse_explore(item: dict[str, Any], index: int) -> Explore:
    where = f"action {index}"
    _check_keys(item, required=("explore",), optional=_WALK_THEN_PRESS if "button" in item else (), where=where)
    if item["explore"] is not True:
        raise InvalidReply("bad_type", f"{where} explore must be true, not {_describe(item['explore'])}")
    return Explore()


def _parse_turn(item: dict[str, Any], index: int) -> Turn:
    where = f"action {index}"
    _check_keys(item, required=("turn",), optional=_WALK_THEN_PRESS if "button" in item else (), where=where)
    raw = item["turn"]
    way = raw.strip().upper() if isinstance(raw, str) else None
    if way not in ("UP", "DOWN", "LEFT", "RIGHT"):
        raise InvalidReply("bad_type", f"{where} turn must be UP, DOWN, LEFT or RIGHT, not {_describe(raw)}")
    return Turn(Button(way))


def _parse_test(item: dict[str, Any], index: int) -> ClaimTest:
    where = f"action {index}"
    _check_keys(item, required=("test",), optional=(), where=where)
    value = item["test"]
    if value is not True and not (isinstance(value, int) and not isinstance(value, bool) and value == 1):
        raise InvalidReply("bad_type", f"{where} test must be 1, not {_describe(value)}")
    return ClaimTest()


def _parse_item(item: Any, index: int, pathfinder: bool = False, menu_choice: bool = False,
                explore: bool = False, naming: bool = False, claim_test: bool = False,
                turn_action: bool = False) -> tuple[Action, ...]:
    """One item of ``actions`` as the actions it stands for: one, or a walk and then a press (rule 15)."""
    if not isinstance(item, dict):
        raise InvalidReply("bad_type", f"action {index} must be an object, not {_kind(item)}")
    where = f"action {index}"
    if claim_test and "test" in item:
        return (_parse_test(item, index),)
    if menu_choice and "choose" in item:
        return (_parse_choose(item, index),)
    if naming and "type" in item:
        return (_parse_type(item, index),)
    if (pathfinder and ("walk_to" in item or "go_to" in item)) or (explore and "explore" in item) \
            or (turn_action and "turn" in item):
        walk = (_parse_walk(item, index) if "walk_to" in item else _parse_go(item, index) if "go_to" in item
                else _parse_turn(item, index) if "turn" in item and turn_action else _parse_explore(item, index))
        if "button" not in item:
            return (walk,)
        return walk, Press(button=_parse_button(item["button"], index, menu_choice),
                           count=_parse_count(item.get("count", 1), index))
    _check_keys(item, required=("button",), optional=("count",), where=where)
    button = _parse_button(item["button"], index, menu_choice)
    count = _parse_count(item.get("count", 1), index)
    return (Press(button=button, count=count),)


def _load_object(text: str, truncated: bool) -> dict[str, Any]:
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
        problem = json_problem(text)
        raise InvalidReply("not_json", problem or f"the reply is not one valid JSON object ({exc})") from None

    if not isinstance(data, dict):
        raise InvalidReply("not_object", f"the top level is {_kind(data)}, not an object")
    return data


_DECODER = json.JSONDecoder(object_pairs_hook=_no_duplicate_keys, parse_constant=_reject_constant)


def objects_in(text: str) -> list[dict[str, Any]]:
    """Every complete JSON object that starts at a ``{`` of ``text``, outermost first and not
    overlapping, read with the same strictness as a whole reply (no duplicate keys, no NaN)."""
    found: list[dict[str, Any]] = []
    at = 0
    while (at := text.find("{", at)) >= 0:
        try:
            value, end = _DECODER.raw_decode(text, at)
        except ValueError:
            at += 1
            continue
        found.append(value)
        at = end
    return found


def _load(text: str, truncated: bool, rescue: bool) -> tuple[dict[str, Any], bool]:
    """The reply's object and whether it had to be rescued from the text around it (rule 2)."""
    try:
        return _load_object(text, truncated), False
    except InvalidReply as strict:
        if not rescue or strict.reason != "not_json":
            raise
        found = objects_in(text)
        if not any("reasoning" in one for one in found):    # at most pieces of a reply (an action)
            found = _closed(text) or found
        if len(found) != 1 or "reasoning" not in found[0]:
            raise
        return found[0], True


def _closed(text: str) -> list[dict[str, Any]]:
    """The object of a reply that is whole except for its last ``}``: the text starts with ``{``, holds
    no complete object, and is one valid object once a single ``}`` is put at its end. Nothing else
    is ever added (a list or a string left open stays ``not_json``). Seen from a 9B model whose
    reply stopped by itself right after the last value (Nov 30, 2026, 2 of 5 skipped turns)."""
    body = text.strip()
    if not body.startswith("{"):
        return []
    try:
        value, end = _DECODER.raw_decode(body + "}")
    except ValueError:
        return []
    return [value] if end == len(body) + 1 and isinstance(value, dict) else []


# --------------------------------------------------------------------------
# What is wrong with a reply that is one JSON object with a syntax error
# --------------------------------------------------------------------------
#
# The 12B's 3,083-turn game (Dec 2 to 3, 2026) had 37 not_json calls in 28 turns. None was prose
# around JSON: 21 were one object with a syntax error (``{"DOWN", "count": 1}`` in the actions, a
# goals list not closed before ``"done":``, a stray character before the last ``}``) and 16 were two
# objects one after the other (the reply, then ``{"goals": ...}``). Both were told "it must be one
# JSON object and nothing else", which names a cause that was not there, and the 12B made the same
# error on the retry in all 9 turns that were skipped. ``json_problem`` says what is wrong instead.

# The parser's messages (``json.JSONDecodeError.msg``) in plain words.
_JSON_ERRORS = (
    ("Expecting ':' delimiter", "a text inside an object must be a field name followed by : and a value"),
    ("Expecting property name enclosed in double quotes", "a field name in double quotes was expected (or a comma before } is too many)"),
    ("Expecting value", "a value is missing there, or is not written as JSON"),
    ("Unterminated string", "a text is not closed with a double quote"),
    ("Invalid control character", "a text holds a line break; write it as \\n or leave it out"),
    ("Invalid \\escape", "a backslash in a text is not a valid escape"),
)
_ACTION_HINT = 'each action is an object such as {"button": "DOWN", "count": 2}'
_EXCERPT_CHARS = 60


def _containers(text: str, end: int) -> list[tuple[str, int]]:
    """The brackets (``{`` or ``[`` with their positions) still open at ``end``, outermost first,
    skipping brackets inside strings."""
    stack: list[tuple[str, int]] = []
    in_string = escaped = False
    for at in range(min(end, len(text))):
        ch = text[at]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "{[":
            stack.append((ch, at))
        elif ch in "}]" and stack:
            stack.pop()
    return stack


def _closing(text: str, start: int) -> int | None:
    """The position just past the bracket that closes the one at ``start`` (strings skipped), or None."""
    depth = 0
    in_string = escaped = False
    for at in range(start, len(text)):
        ch = text[at]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
            if depth == 0:
                return at + 1
    return None


def _excerpt(text: str, pos: int, stack: list[tuple[str, int]]) -> str:
    """The innermost object or list the error is in, when it is short; else about ``_EXCERPT_CHARS``
    characters around ``pos``, with ``...`` where it was cut."""
    if stack:
        start = stack[-1][1]
        end = _closing(text, start)
        if end is not None and end - start <= _EXCERPT_CHARS and start <= pos < end:
            return " ".join(text[start:end].split())
    left = max(stack[-1][1] if stack else 0, pos - 40)
    right = min(len(text), pos + 20)
    space = text.find(" ", left, max(left, pos - 25))     # start and end at a space, not inside a word
    left = space + 1 if left > 0 and space >= 0 else left
    space = text.rfind(" ", pos + 8, right)
    right = space if right < len(text) and space >= 0 else right
    piece = " ".join(text[left:right].split())
    return ("..." if left > 0 else "") + piece + ("..." if right < len(text) else "")


def json_problem(text: str) -> str | None:
    """What is wrong with a reply whose text is meant as one JSON object but does not parse, in a
    few plain words with a short excerpt; None when the text is not an object (prose before it, or
    nothing) or parses, so that the caller keeps its "one JSON object and nothing else" sentence.

    Two cases are named: objects one after the other (``"you sent 2 JSON objects one after the
    other: ..."``), and an object with a syntax error (``the JSON is broken near {"DOWN", "count":
    1}: ...``, with how an action is written when the error is inside ``actions``)."""
    body = _unwrap(text)
    if not body.startswith("{"):
        return None
    try:
        _, end = _DECODER.raw_decode(body)
    except json.JSONDecodeError as exc:
        return _broken(body, exc)
    except ValueError as exc:                     # a duplicate key or NaN: the object is whole
        return f"the JSON object is not valid: {exc}"
    rest = body[end:].strip()
    if not rest.startswith("{"):
        return None                               # prose after a whole object
    found = 1 + len(objects_in(rest))
    if found < 2:
        return None
    return (f"you sent {found} JSON objects one after the other; every field (reasoning, actions, goals "
            "and the rest) goes in one object")


def _broken(body: str, exc: json.JSONDecodeError) -> str:
    pos = exc.pos
    stack = _containers(body, pos)
    if pos >= len(body.rstrip()):
        return "the JSON ends before the object is closed"
    why = next((words for start, words in _JSON_ERRORS if exc.msg.startswith(start)), None)
    if exc.msg.startswith("Expecting ',' delimiter"):
        after = body[pos:].lstrip()
        ch = body[pos]
        if stack and stack[-1][0] == "[" and after.startswith(":"):
            why = "a list was not closed with ] before the next field"
        elif ch not in '"{[]},:-0123456789tfn \t\r\n':
            why = f"the character {ch!r} does not belong there"
        else:
            why = "a comma or a closing bracket is missing"
    why = why or exc.msg[0].lower() + exc.msg[1:]
    in_actions = any(kind == "[" and re.search(r'"actions"\s*:\s*$', body[:at]) for kind, at in stack)
    hint = f"; {_ACTION_HINT}" if in_actions else ""
    return f"the JSON is broken near {_excerpt(body, pos, stack)}: {why}{hint}"


def field_problem(reply: str | None, switches: Mapping[str, bool] | None = None) -> str | None:
    """For a reply refused as ``extra_field``: which field was not allowed and where, with the action
    item as it was sent when the field was in one (WP7.42: the Qwen3.8 Flash game's turn 549 sent
    ``{"count": 3, "walk_to": [10, 53]}`` and was told only "(extra_field)"): "action 1, {"count": 3,
    "walk_to": [10, 53]}, has fields that are not allowed: 'count'". The reply is parsed with
    ``switches`` (``reply_problem``); None for any reply that is not such a refusal."""
    return reply_problem(reply, "extra_field", switches)


#: The refusals whose skipped turn names what was wrong (``reply_problem``).
NAMED_PROBLEMS = ("extra_field", "missing_field", "no_actions", "bad_button")

#: The fields of a turn's reply (``parse_reply``) other than ``actions``: one of them sent as an action
#: item is named as such (``reply_problem``).
_REPLY_FIELDS = ("reasoning", "goals", "done", "next", "remember", "recall", "note", "place_note", "side_goals",
                 "comment", "step")


_ALL_SWITCHES = {"knowledge": True, "commentary": True, "side_goals": True, "pathfinder": True, "place_notes": True,
                 "menu_choice": True, "explore": True, "naming": True, "character": True, "intent": True,
                 "turn_action": True}
"""The switches ``reply_problem`` parses with when it is not given the trial's own (a log read afterwards)."""


def reply_problem(reply: str | None, reason: str, switches: Mapping[str, bool] | None = None) -> str | None:
    """For a reply refused for ``reason`` (one of ``NAMED_PROBLEMS``): what was wrong, with the action item
    as it was sent when the fault was in one: "action 1, {"recall": ["mt_moon"]}, is missing 'button'"
    (WP7.42 for ``extra_field``; WP7.49 for ``missing_field`` and ``no_actions``: Qwen 4 35B's game of Dec 5,
    2026 was told only "(missing_field)" on 9 turns, 8 of them a ``recall`` sent as an action). An item
    whose one field is a field of the reply says so, which is the reply's format and nothing more. The
    reply is parsed with ``switches``, the trial's own (``parse_reply``'s keywords, as the loop parsed the
    turn; WP8.58: a ``step`` or ``comment`` sent with its switch off is the extra field it was refused for),
    else with every switch on, which cannot find a fault only a switch that is off makes. None for a fault not
    found and for any reply refused for another reason."""
    if not reply:
        return None
    flags = dict(_ALL_SWITCHES) if switches is None else {k: bool(v) for k, v in switches.items()}
    try:
        parse_reply(reply, rescue=True, **flags)
    except InvalidReply as error:
        if error.reason != reason:
            return None
        if reason == "no_actions":
            return 'the "actions" list is empty: send at least one action'
        found = re.match(r"action (\d+) ((?:has fields that are not allowed|is missing)\b.*)$", error.message)
        if found is None:
            return error.message.replace("the reply is missing", "the reply has no", 1)
        try:
            item = _load(reply, False, True)[0]["actions"][int(found.group(1)) - 1]
            shown = json.dumps(item, ensure_ascii=False)
        except (InvalidReply, LookupError, TypeError, ValueError):
            return error.message
        if len(shown) > 80:
            shown = shown[:77] + "..."
        words = f"action {found.group(1)}, {shown}, {found.group(2)}"
        if isinstance(item, dict) and len(item) == 1 and next(iter(item)) in _REPLY_FIELDS:
            words += f' ("{next(iter(item))}" is a field of the reply, not an action)'
        return words
    return None


_LONG_FIELDS = ("reasoning", "comment", "next", "note", "place_note")


def cut_off_problem(reply: str | None, thinking: str | None = None) -> str | None:
    """For a reply cut off at the token limit (``truncated``): what was long, and what to do about it (WP8.59,
    from the small models' games of Dec 13, 2026). In order: a complete JSON object with more after it (Qwen3.5
    9B wrote the same object up to 15 times), an actions list longer than a turn takes, named with the action it
    repeated ("UP x4" 26 times: Ornith 9B, T203), the hidden thinking (Ornith thinks on calls that ask for none: 94
    of its 101 cut calls held no reply at all), text before the object, else the longest text field. None when the
    text says nothing about it."""
    text = reply or ""
    body = _unwrap(text)
    thought = len(thinking or "")
    whole = sum(1 for o in objects_in(body) if "actions" in o or "reasoning" in o)   # not the items inside one
    if whole:
        many = f"{whole} JSON objects one after the other" if whole > 1 else "more after the JSON object was complete"
        return f"it held {many}. Send one object and stop there"
    start = re.search(r'"actions"\s*:\s*\[', body)
    items = re.findall(r"\{[^{}]*\}", body[start.end():]) if start else []
    if len(items) > MAX_PRESSES_PER_TURN:
        shown, times = Counter(" ".join(i.split()) for i in items).most_common(1)[0]
        try:
            shown = action_text(action_from_json(json.loads(shown), "action"))
        except (ValueError, TypeError):
            pass
        what = f"repeated {shown} {times} times" if times > len(items) // 2 else f"held {len(items)} actions"
        return f'the "actions" list {what}. One answer takes at most {MAX_PRESSES_PER_TURN} presses'
    if thought > len(body):
        return "your thinking before it took up the room. Write the JSON object at once"
    if body and not body.startswith("{"):
        return "there was text before the JSON object. Start with the JSON object"
    lengths = {name: max(len(t) for t in found) for name in _LONG_FIELDS
               if (found := re.findall(rf'"{name}"\s*:\s*"((?:[^"\\]|\\.)*)', body))}
    if not lengths:
        return None
    longest = max(lengths, key=lambda name: lengths[name])
    return f'"{longest}" was long. Keep it to one or two short sentences'


def skip_reason(reason: str | None, reply: str | None, switches: Mapping[str, bool] | None = None,
                thinking: str | None = None) -> str | None:
    """The reason a skipped turn is worded by in the turn history and the reflection's account:
    ``not_json:broken`` for one object with a syntax error, ``not_json:several`` for objects one after
    the other, ``extra_field:<what>`` with ``field_problem``'s words (WP7.42) and likewise
    ``missing_field:<what>``, ``no_actions:<what>`` (``reply_problem``, WP7.49) and ``bad_button:<what>``,
    ``truncated:<what>`` with ``cut_off_problem``'s words (WP8.59), else ``reason`` as it is. The turn record
    keeps the plain code."""
    if reason == "truncated":
        problem = cut_off_problem(reply, thinking)
        return f"truncated:{problem}" if problem else reason
    if reason in NAMED_PROBLEMS and reply:
        problem = reply_problem(reply, reason, switches)
        return f"{reason}:{problem}" if problem else reason
    if reason != "not_json" or not reply:
        return reason
    problem = json_problem(reply)
    if problem is None:
        return reason
    return "not_json:several" if problem.startswith("you sent ") else "not_json:broken"


def _parse_reasoning(data: dict[str, Any]) -> str:
    reasoning = data["reasoning"]
    if not isinstance(reasoning, str):
        raise InvalidReply("bad_type", f"reasoning must be a string, not {_kind(reasoning)}")
    return reasoning


def _parse_name(raw: Any, where: str) -> str:
    if not isinstance(raw, str):
        raise InvalidReply("bad_type", f"{where} must be a string, not {_kind(raw)}")
    name = clean_line(raw)
    if not name:
        raise InvalidReply("bad_name", f"{where} is empty; give every entry a short name")
    if len(name) > MAX_NAME_CHARS:
        raise InvalidReply("bad_name", f"{where} is {len(name)} characters long; a name has at most {MAX_NAME_CHARS}")
    return name


def _parse_goals(data: dict[str, Any], limit: int = MAX_GOALS) -> tuple[str, ...] | None:
    goals = data.get("goals")
    if goals is None:
        return None
    if not isinstance(goals, list):
        raise InvalidReply("bad_type", f"goals must be a list of strings, not {_kind(goals)}")
    for index, goal in enumerate(goals, start=1):
        if not isinstance(goal, str):
            raise InvalidReply("bad_type", f"goal {index} must be a string, not {_kind(goal)}")
    kept = tuple(clean_line(g) for g in goals if clean_line(g))
    if len(kept) > limit:
        raise InvalidReply("too_many_goals", f"there are {len(kept)} goals; the limit is {limit}")
    return kept


def _writes_cut(data: dict[str, Any]) -> tuple[int, int] | None:
    """``(sent, kept)`` when ``remember`` held more than ``MAX_REMEMBER`` items, else None."""
    items = data.get("remember")
    if isinstance(items, list) and len(items) > MAX_REMEMBER:
        return len(items), MAX_REMEMBER
    return None


def _parse_remember(data: dict[str, Any]) -> tuple[MemoryWrite, ...]:
    items = data.get("remember")
    if items is None:
        return ()
    if not isinstance(items, list):
        raise InvalidReply("bad_type", f"remember must be a list of objects, not {_kind(items)}")
    items = items[:MAX_REMEMBER]  # the rest is dropped, never the whole answer: see ``writes_cut``
    writes = []
    for index, item in enumerate(items, start=1):
        where = f"remember item {index}"
        if not isinstance(item, dict):
            raise InvalidReply("bad_type", f"{where} must be an object, not {_kind(item)}")
        _check_keys(item, required=("name", "text"), optional=("basis",), where=where)
        name = _parse_name(item["name"], f"the name of {where}")
        text = item["text"]
        if text is not None and not isinstance(text, str):
            raise InvalidReply("bad_type", f"the text of {where} must be a string or null, not {_kind(text)}")
        # A basis is never a reason to reject the reply: anything but saw, told or guess means none.
        writes.append(MemoryWrite(name=name, text=text, basis=parse_basis(item.get("basis"))))
    return tuple(writes)


def _parse_place_note(data: dict[str, Any]) -> tuple[str | None, str | None]:
    """``(place_note, problem)``. A note that is not text is dropped, never an invalid reply."""
    raw = data.get("place_note")
    if raw is None:
        return None, None
    if not isinstance(raw, str):
        return None, f"your place note must be text, not {_kind(raw)}, so it was left out"
    return clean_line(raw) or None, None


def _parse_drop_place_notes(data: dict[str, Any]) -> tuple[tuple[int, ...], str | None]:
    """``(numbers, problem)`` for a reflection's ``drop_place_notes``. A value that cannot be used is
    dropped whole, never an invalid reply."""
    raw = data.get("drop_place_notes")
    if raw is None:
        return (), None
    if not isinstance(raw, list) or any(isinstance(n, bool) or not isinstance(n, int) for n in raw):
        return (), "drop_place_notes must be a list of note numbers, so nothing was dropped"
    return tuple(dict.fromkeys(raw)), None


def _as_names(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def _recall_items(data: dict[str, Any]) -> tuple[int, ...]:
    """The numbers (from 1) of the action items that are a ``recall`` sent as an action (rule 11b): an
    object whose only key is ``recall``, holding a list or one name. Empty when there is none, when they
    are all the actions there are (the reply stays refused as before: nothing would be pressed), or when the
    reply's own ``recall`` is there and not a list (rule 11 refuses it as before)."""
    actions = data.get("actions")
    if not isinstance(actions, list):
        return ()
    found = tuple(index for index, item in enumerate(actions, start=1)
                  if isinstance(item, dict) and set(item) == {"recall"} and isinstance(item["recall"], (list, str)))
    top = data.get("recall")
    if not found or len(found) == len(actions) or (top is not None and not isinstance(top, list)):
        return ()
    return found


def _parse_recall(data: dict[str, Any]) -> tuple[str, ...]:
    items = data.get("recall")
    if items is None:
        return ()
    if not isinstance(items, list):
        raise InvalidReply("bad_type", f"recall must be a list of names, not {_kind(items)}")
    names: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(items, start=1):
        if not isinstance(item, str):
            raise InvalidReply("bad_type", f"recall item {index} must be a string, not {_kind(item)}")
        if not clean_line(item):
            continue
        name = _parse_name(item, f"recall item {index}")
        if name.casefold() not in seen:
            seen.add(name.casefold())
            names.append(name)
    return tuple(names[:MAX_RECALL])


def _recall_cut(data: dict[str, Any]) -> tuple[int, int] | None:
    """``(sent, kept)`` when the reply's ``recall`` (already checked by ``_parse_recall``) names more than
    ``MAX_RECALL`` different entries, else None."""
    items = data.get("recall")
    if not isinstance(items, list):
        return None
    seen = {clean_line(item).casefold() for item in items if isinstance(item, str) and clean_line(item)}
    return (len(seen), MAX_RECALL) if len(seen) > MAX_RECALL else None


def _recall_only(data: dict[str, Any]) -> tuple[str, ...] | None:
    """Rule 11c: the names to recall when the reply's actions are only ``recall`` items (or none at all)
    and it names at least one entry to recall, else None. The names are the reply's own ``recall``, then
    those of the items, checked and cut by rule 11."""
    actions = data.get("actions")
    top = data.get("recall")
    if not isinstance(actions, list) or (top is not None and not isinstance(top, list)):
        return None
    if not all(isinstance(item, dict) and set(item) == {"recall"} and isinstance(item["recall"], (list, str))
               for item in actions):
        return None
    joined = {"recall": list(top or []) + [name for item in actions for name in _as_names(item["recall"])]}
    names = _parse_recall(joined)
    return names or None


def _parse_comment(data: dict[str, Any]) -> tuple[str | None, str | None]:
    """``(comment, problem)``. A comment that is not text is dropped, never an invalid reply."""
    raw = data.get("comment")
    if raw is None:
        return None, None
    if not isinstance(raw, str):
        return None, f"your comment must be text, not {_kind(raw)}, so it was left out"
    return clean_line(raw) or None, None


CHARACTER_IN_TURN = ("your character sheet can be changed only while the game is paused for you to look back, "
                     'not in a turn\'s answer, so the "character" you sent was left out')
"""``character_problem`` of a turn's reply that carried ``character`` (switch ``character``)."""


def _parse_character(data: dict[str, Any]) -> tuple[str | None, str | None]:
    """``(sheet, problem)`` for a reflection's optional ``character``: never an invalid reply."""
    raw = data.get("character")
    if raw is None:
        return None, None
    sheet = sheet_from_value(raw)
    if sheet is None:
        return None, f"the character sheet you sent could not be used ({_kind(raw)} with no text), so it was left out"
    return sheet, None


def _parse_next(data: dict[str, Any]) -> tuple[str | None, str | None]:
    """``(next, problem)``. A ``next`` that is not text is dropped, never an invalid reply."""
    raw = data.get("next")
    if raw is None:
        return None, None
    if not isinstance(raw, str):
        return None, f'what you wrote in "next" must be text, not {_kind(raw)}, so it was left out'
    return clean_line(raw) or None, None


def _parse_goal_list(
    data: dict[str, Any], key: str, one: str, many: str, limit: int
) -> tuple[tuple[str, ...] | None, str | None]:
    """``(list, problem)`` for an optional list of text (``one`` and ``many`` name it in a problem).
    A value that cannot be used is dropped whole, never an invalid reply."""
    raw = data.get(key)
    if raw is None:
        return None, None
    if not isinstance(raw, list):
        return None, f"your {many} must be a list of text, not {_kind(raw)}, so they were left out"
    for index, goal in enumerate(raw, start=1):
        if not isinstance(goal, str):
            return None, f"{one} {index} must be text, not {_kind(goal)}, so your {many} were left out"
    kept = tuple(clean_line(g) for g in raw if clean_line(g))
    if len(kept) > limit:
        return None, f"you sent {len(kept)} {many} and the limit is {limit}, so your {many} were left out"
    return kept, None


def _parse_side_goals(data: dict[str, Any]) -> tuple[tuple[str, ...] | None, str | None]:
    """``(side_goals, problem)``. A value that cannot be used is dropped whole, never an invalid reply."""
    return _parse_goal_list(data, "side_goals", "side goal", "side goals", MAX_SIDE_GOALS)


def _parse_set_aside(data: dict[str, Any]) -> tuple[tuple[str, ...] | None, str | None]:
    """``(set_aside, problem)``, as ``_parse_side_goals``."""
    return _parse_goal_list(data, "set_aside", "set-aside goal", "set-aside goals", MAX_SET_ASIDE)


def _parse_done(data: dict[str, Any]) -> tuple[tuple[str, ...] | None, str | None]:
    """``(done, problem)``, as ``_parse_side_goals``."""
    return _parse_goal_list(data, "done", "finished goal", "finished goals", MAX_DONE)


_LABEL = re.compile(r"\A\s*(?:side[\s_-]*goal|goal)?\s*#?\s*([0-9]{1,2}|[A-Za-z])\s*[.:)]?\s*\Z", re.IGNORECASE)


def _review_label(raw: Any) -> tuple[str | None, str | None]:
    """``(label, text)`` of a review item's ``goal``: a number (an integer, or text such as ``"2"``,
    ``"goal 2"``, ``"2."``) or a letter (``"B"``, ``"Side goal B"``) is a label; any other text names
    the goal by its words."""
    if isinstance(raw, bool):
        return None, None
    if isinstance(raw, int):
        return str(raw), None
    if isinstance(raw, str):
        match = _LABEL.match(raw)
        if match:
            label = match.group(1)
            return (str(int(label)) if label.isdigit() else label.upper()), None
        return None, clean_line(raw) or None
    return None, None


def _text_or_none(raw: Any) -> str | None:
    return (clean_line(raw) or None) if isinstance(raw, str) else None


def _parse_review(data: Any) -> tuple[tuple[ReviewItem, ...] | None, str | None]:
    """``(items, problem)`` for a ``review`` (``data`` is the reply object, or the list itself). Never an
    invalid reply: a value that is not a list is dropped whole, an item that is not an object is
    skipped, and what an item lacks is None."""
    raw = data.get("review") if isinstance(data, dict) else data
    if raw is None:
        return None, None
    if not isinstance(raw, list):
        return None, f"your review must be a list, not {_kind(raw)}, so it was left out"
    items = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        label, text = _review_label(item.get("goal"))
        verdict = item.get("verdict")
        word = verdict.strip().lower() if isinstance(verdict, str) else None
        ok = word if word in ("keep", "done", "drop") else None
        items.append(ReviewItem(label, text, ok, _text_or_none(item.get("because")), _text_or_none(item.get("next")),
                                None if ok else verdict, item))
    return tuple(items), None


def parse_review_reply(
    text: str, truncated: bool = False, *, rescue: bool = False,
) -> tuple[tuple[ReviewItem, ...], str | None]:
    """Read the answer to the goal review's follow-up question: one JSON object with ``review`` (a bare
    JSON list is taken as the review itself); other fields are ignored but ``next``, returned so that a
    keep that needs a plan can use it. With ``rescue`` the one object holding ``review`` is taken out of
    other text. Raises ``InvalidReply`` when the text is not JSON or holds no review list."""
    if truncated:
        raise InvalidReply("truncated", "the reply was cut off before it finished")
    body = _unwrap(text)
    data: Any
    try:
        data = _DECODER.decode(body)
    except ValueError:
        found = [o for o in objects_in(text) if "review" in o] if rescue else []
        if len(found) != 1:
            raise InvalidReply("not_json", "the reply is not one JSON object") from None
        data = found[0]
    if not isinstance(data, (dict, list)):
        raise InvalidReply("not_object", f"the reply is {_kind(data)}, not a JSON object")
    items, problem = _parse_review(data)
    if items is None:
        raise InvalidReply("missing_field", problem or "the reply has no 'review' list")
    plan = _text_or_none(data.get("next")) if isinstance(data, dict) else None
    return items, plan


def _within_limit(presses: tuple[Action, ...], asked: int) -> tuple[tuple[Action, ...], tuple[int, int] | None]:
    """The leading whole actions whose running press total stays within ``MAX_PRESSES_PER_TURN`` and
    ``(asked, used)`` when some were dropped (None when all fit). The first action that does not fit
    ends the list: later, smaller ones are not used in its place, because the order is the model's
    plan. Raises ``too_many_presses`` when not even the first action fits."""
    if asked <= MAX_PRESSES_PER_TURN:
        return presses, None
    kept: list[Action] = []
    used = 0
    for press in presses:
        count = press_count(press)
        if used + count > MAX_PRESSES_PER_TURN:
            break
        kept.append(press)
        used += count
    if not kept:
        raise InvalidReply(
            "too_many_presses",
            f"the first action alone is {press_count(presses[0])} presses; the limit is {MAX_PRESSES_PER_TURN} in total",
        )
    return tuple(kept), (asked, used)


def parse_reply(
    text: str, truncated: bool = False, *, knowledge: bool = False, commentary: bool = False, side_goals: bool = False,
    pathfinder: bool = False, place_notes: bool = False, rescue: bool = False, menu_choice: bool = False,
    explore: bool = False, character: bool = False, naming: bool = False, intent: bool = False,
    claim_test: bool = False, turn_action: bool = False,
) -> ParsedReply:
    """Validate a model reply and return its parts, or raise ``InvalidReply``.

    ``knowledge`` is the ``knowledge_base`` switch: on, the reply may carry
    ``goals``, ``remember`` and ``recall`` and may not carry ``note``.
    ``commentary`` is the ``commentary`` switch: on, the reply may carry ``comment``.
    ``side_goals`` is the ``side_goals`` switch (with ``knowledge``): on, the reply may carry ``side_goals``.
    ``pathfinder`` is the ``pathfinder`` switch: on, an action may be a ``walk_to`` or a ``go_to``.
    ``place_notes`` is the ``place_notes`` switch (with ``knowledge``): on, the reply may carry ``place_note``.
    ``menu_choice`` is the ``menu_choice`` switch: on, an action may be a ``choose``.
    ``explore`` is the ``explore_action`` switch: on, an action may be an ``explore`` (rule 17).
    ``naming`` is the ``naming`` switch: on, an action may be a ``type`` (rule 18).
    ``claim_test`` is the ``claim_test`` switch: on, an action may be a ``test`` (rule 19).
    ``turn_action`` is the ``turn_action`` switch: on, an action may be a ``turn`` (rule 20).
    ``rescue`` (``prompt.reply_rescue``) accepts one complete object found inside other text; see rule 2.
    ``character`` is the ``character`` switch: a ``character`` field is then dropped, not refused, and
    ``character_problem`` says so (only a reflection changes the sheet).
    ``intent`` is the ``intent`` switch (with ``knowledge``): on, the reply may carry ``step``, read leniently
    (``intent.parse_step``: never a reason to reject the reply)."""
    data, rescued = _load(text, truncated, rescue)
    character_problem = None
    if character and "character" in data:
        data = {k: v for k, v in data.items() if k != "character"}
        character_problem = CHARACTER_IN_TURN
    side_goals = side_goals and knowledge
    place_notes = place_notes and knowledge
    intent = intent and knowledge
    optional = ("goals", "done", "next", "remember", "recall") if knowledge else ("note",)
    if intent:
        optional = (*optional, "step")
    if place_notes:
        optional = (*optional, "place_note")
    if side_goals:
        optional = ("side_goals", *optional)
    if commentary:
        optional = ("comment", *optional)
    # WP8.62: a reply whose only fault is that it gives no reasoning is played (Mistral Small 4 left it out of
    # 9 of its first 12 replies, each a usable action, and each cost a second call).
    no_reasoning = "reasoning" not in data and isinstance(data.get("actions"), list) and bool(data["actions"])
    if no_reasoning:
        data = {"reasoning": "", **data}
    _check_keys(data, required=("reasoning", "actions"), optional=optional, where="the reply")

    reasoning = _parse_reasoning(data)

    actions = data["actions"]
    if not isinstance(actions, list):
        raise InvalidReply("bad_type", f"actions must be a list, not {_kind(actions)}")

    only = _recall_only(data) if knowledge else None
    if only is not None:
        refused = InvalidReply("recall_only", "the reply only asked to recall entries and sent no action to play")
        refused.names = only
        raise refused
    moved = _recall_items(data) if knowledge else ()
    if moved:
        data = dict(data)
        data["recall"] = list(data.get("recall") or []) + [
            name for index in moved for name in _as_names(actions[index - 1]["recall"])]
    items = [(index, _parse_item(item, index, pathfinder, menu_choice, explore, naming, claim_test, turn_action))
             for index, item in enumerate(actions, start=1) if index not in moved]
    presses = tuple(action for _, parts in items for action in parts)
    split_items = tuple(index for index, parts in items if len(parts) > 1)
    if not presses:
        raise InvalidReply("no_actions", "actions is empty; give at least one press")
    asked = sum(press_count(press) for press in presses)
    every = presses
    presses, presses_cut = _within_limit(presses, asked)
    dropped = every[len(presses):]

    comment, comment_problem = _parse_comment(data) if commentary else (None, None)
    side, side_problem = _parse_side_goals(data) if side_goals else (None, None)
    place_note, place_problem = _parse_place_note(data) if place_notes else (None, None)

    if knowledge:
        done, done_problem = _parse_done(data)
        plan, plan_problem = _parse_next(data)
        step, step_problem = parse_step(data.get("step")) if intent else (None, None)
        return ParsedReply(
            reasoning=reasoning,
            presses=presses,
            note=None,
            goals=_parse_goals(data),
            remember=_parse_remember(data),
            writes_cut=_writes_cut(data),
            recall=_parse_recall(data),
            recall_cut=_recall_cut(data),
            comment=comment,
            comment_problem=comment_problem,
            side_goals=side,
            side_goals_problem=side_problem,
            place_note=place_note,
            place_note_problem=place_problem,
            rescued=rescued,
            presses_cut=presses_cut,
            presses_dropped=dropped,
            done=done or (),
            done_problem=done_problem,
            split_items=split_items,
            next=plan,
            next_problem=plan_problem,
            character_problem=character_problem,
            step=step,
            step_problem=step_problem,
            recall_moved=moved,
        )

    note = data.get("note")
    if note is not None and not isinstance(note, str):
        raise InvalidReply("bad_type", f"note must be a string or null, not {_kind(note)}")
    if note is not None and note.strip() == "":
        note = None

    return ParsedReply(reasoning=reasoning, presses=presses, note=note, comment=comment, comment_problem=comment_problem,
                       rescued=rescued, presses_cut=presses_cut, presses_dropped=dropped, split_items=split_items,
                       character_problem=character_problem, no_reasoning=no_reasoning)


def parse_reflection(
    text: str, truncated: bool = False, *, side_goals: bool = False, place_notes: bool = False, rescue: bool = False,
    review: bool = False, character: bool = False, intent: bool = False,
) -> ParsedReflection:
    """Validate a reflection reply: ``reasoning`` and optional ``goals`` and
    ``remember`` (and ``side_goals`` when that switch is on) and ``set_aside``, nothing else
    (and ``place_note`` and ``drop_place_notes`` with the ``place_notes`` switch).
    Raises ``InvalidReply``. Bad side goals, set-aside goals, place notes and note numbers are
    dropped, as in ``parse_reply``. ``rescue`` is as in ``parse_reply``."""
    data, rescued = _load(text, truncated, rescue)
    optional = (("goals", "done", "next", "remember", "side_goals", "set_aside") if side_goals
                else ("goals", "done", "next", "remember", "set_aside"))
    if place_notes:
        optional = (*optional, "place_note", "drop_place_notes")
    if review:
        optional = ("review", *optional)
    if character:
        optional = (*optional, "character")
    if intent:
        optional = (*optional, "step")
    _check_keys(data, required=("reasoning",), optional=optional, where="the reply")
    sheet, sheet_problem = _parse_character(data) if character else (None, None)
    step, step_problem = parse_step(data.get("step")) if intent else (None, None)
    items, review_problem = _parse_review(data) if review else (None, None)
    side, side_problem = _parse_side_goals(data) if side_goals else (None, None)
    aside, aside_problem = _parse_set_aside(data)
    place_note, place_problem = _parse_place_note(data) if place_notes else (None, None)
    drop, drop_problem = _parse_drop_place_notes(data) if place_notes else ((), None)
    done, done_problem = _parse_done(data)
    plan, plan_problem = _parse_next(data)
    return ParsedReflection(
        reasoning=_parse_reasoning(data), goals=_parse_goals(data, 2 * MAX_GOALS if review else MAX_GOALS),
        remember=_parse_remember(data), review=items, review_problem=review_problem,
        side_goals=side, side_goals_problem=side_problem, set_aside=aside, set_aside_problem=aside_problem,
        place_note=place_note, place_note_problem=place_problem, drop_place_notes=drop, drop_place_notes_problem=drop_problem,
        rescued=rescued, done=done or (), done_problem=done_problem, next=plan, next_problem=plan_problem,
        writes_cut=_writes_cut(data), character=sheet, character_problem=sheet_problem,
        step=step, step_problem=step_problem,
    )


_SHAPE = (
    '{"reasoning": "one or two sentences", '
    '"actions": [{"button": "UP", "count": 3}, {"button": "A"}], '
    '"note": "optional text"}'
)

_SHAPE_KNOWLEDGE = (
    '{"reasoning": "one or two sentences", '
    '"actions": [{"button": "UP", "count": 3}, {"button": "A"}]} '
    'plus, only when needed, "goals": ["..."], "remember": [{"name": "...", "text": "..."}] and "recall": ["..."]'
)
_SHAPE_SIDE_GOALS = ', "side_goals": ["..."]'


_SHAPE_REFLECTION = (
    '{"reasoning": "one or two sentences", '
    '"goals": ["..."], "remember": [{"name": "a short name", "text": "a sentence or two"}]}'
)


def _first_sentence(error: InvalidReply, reply: str | None = None, thinking: str | None = None) -> str:
    if error.reason == "truncated":
        problem = cut_off_problem(reply, thinking)
        if problem:
            return f"Your last reply was cut off before it finished, so it could not be used: {problem}"
        return "Your last reply was cut off before it finished, so it could not be used; keep the reasoning to one or two sentences"
    return f"Your last reply was not valid: {error.message}"


def skipped_turn_text(reason: str | None, *, history: bool = False, reply: str | None = None,
                      switches: Mapping[str, bool] | None = None, thinking: str | None = None) -> str:
    """The sentence that tells the model its turn was skipped (nothing was pressed), worded for the cause:
    a server that did not answer is not the model's fault; a reply that was not JSON alone says what to
    do; any other reason code is named. ``thinking_cut`` (the loop's code for hidden thinking that ran
    too long, on the retry without thinking too) says so, since what ran long was not the reply.
    ``history`` words it for a line of the turn history ("Your reply" for "Your last reply").

    For ``extra_field``, ``missing_field``, ``no_actions`` and ``bad_button`` (or ``<code>:<what>`` from
    ``skip_reason``) it names the field or the button and where (``reply_problem``; WP7.42, WP7.49, WP8.59).
    For ``truncated`` it says what was long, from ``reply`` and the hidden ``thinking`` before it
    (``cut_off_problem``, WP8.59).

    For ``not_json``, ``reply`` (the text of the last call) lets it say what was wrong: one object with
    a syntax error, or objects one after the other (``json_problem``); prose around the JSON keeps the
    sentence "it must be one JSON object and nothing else". Without the text, the codes
    ``not_json:broken`` and ``not_json:several`` from ``skip_reason`` say the kind in fewer words."""
    reason = reason or "no reply"
    if reason.startswith("model_error"):
        return "The model server did not answer, so nothing was pressed."
    if reason == "thinking_cut":
        return "Your thinking ran too long and was stopped before you answered, so nothing was pressed."
    problem = json_problem(reply) if reason == "not_json" and reply else None
    if problem is not None:
        text = (f"Your last reply could not be read: {problem}. Nothing was pressed; "
                "send the whole reply again as one valid JSON object.")
    elif reason == "not_json:broken":
        text = "Your last reply could not be read: its JSON had a syntax error, so nothing was pressed."
    elif reason == "not_json:several":
        text = ("Your last reply could not be read: it held several JSON objects one after the other, so nothing "
                "was pressed. Every field goes in one object.")
    elif reason.startswith("not_json"):
        text = "Your last reply could not be read: it must be one JSON object and nothing else, so nothing was pressed. Reply with only the JSON object."
    elif reason == "recall_only":
        text = ("Your last reply only asked to recall entries and sent no action, so nothing was pressed. "
                'Recall is a field of the reply; the actions to play go in "actions".')
    elif reason.partition(":")[0] == "truncated" and \
            (problem := (reason.partition(":")[2] or cut_off_problem(reply, thinking))):
        text = f"Your last reply was cut off before it finished, so nothing was pressed: {problem}."
    elif reason == "truncated":
        text = "Your last reply was cut off before it finished, so nothing was pressed. Keep the reasoning short."
    elif reason.partition(":")[0] in NAMED_PROBLEMS and \
            (problem := (reason.partition(":")[2] or reply_problem(reply, reason.partition(":")[0], switches))):
        text = f"Your last reply could not be used: {problem}, so nothing was pressed."
    else:
        text = f"Your last reply could not be used ({reason}), so nothing was pressed."
    return text.replace("Your last reply", "Your reply", 1) if history else text


DROPPED_CHARS = 80
"""The actions not played are named in the feedback up to about this many characters."""


def presses_cut_text(asked: int, used: int, dropped: str | None = None) -> str:
    """The sentence for the next turn's feedback when a reply asked for more than the limit: with ``dropped`` (the
    actions not played, as ``actions_text`` writes them; logged as ``extra["presses_cut"]["dropped"]``) it names
    them, cut at an action near ``DROPPED_CHARS``; without it (records logged before), the old words."""
    if not dropped:
        return (f"You asked for {asked} presses; only the first {used} were used (at most {MAX_PRESSES_PER_TURN} in "
                "one answer), the rest were dropped.")
    return (f"You asked for {asked} presses; only the first {used} were used (at most {MAX_PRESSES_PER_TURN} in one "
            f"answer); not played: {dropped_text(dropped)}.")


def dropped_text(dropped: str) -> str:
    """``dropped`` cut after the last whole action that fits ``DROPPED_CHARS``, with ", ..." when cut."""
    if len(dropped) <= DROPPED_CHARS:
        return dropped
    cut = dropped[:DROPPED_CHARS].rpartition(", ")[0]
    return (cut or dropped[:DROPPED_CHARS].rstrip()) + ", ..."


def recall_cut_text(sent: int, kept: int) -> str:
    """The sentence for the next turn's feedback when a reply's ``recall`` named more entries than the
    limit (rule 11; WP8.56)."""
    return (f"You asked to recall {sent} entries; only the first {kept} are shown (at most {MAX_RECALL} in one "
            "answer).")


def retry_message(error: InvalidReply, *, knowledge: bool = False, side_goals: bool = False, pathfinder: bool = False,
                  menu_choice: bool = False, naming: bool = False, reply: str | None = None,
                  thinking: str | None = None, turn_action: bool = False) -> str:
    """Two plain sentences to send back to the model on its single retry. ``reply`` and ``thinking`` (the
    refused call's) let a cut-off reply be told what was long (``cut_off_problem``).
    With ``knowledge`` the shape names the knowledge-base fields instead of ``note``
    (and ``side_goals`` with that switch); with ``pathfinder`` it names the ``walk_to`` and ``go_to``
    items too; with ``naming`` the ``type`` item; with ``turn_action`` the ``turn`` item."""
    shape = _SHAPE_KNOWLEDGE if knowledge else _SHAPE
    if knowledge and side_goals:
        shape = shape.replace(', "remember"', _SHAPE_SIDE_GOALS + ', "remember"', 1)
    walk = ', {"walk_to": [x, y]} or {"go_to": "name"} items' if pathfinder else ""
    if menu_choice:
        walk = ', {"walk_to": [x, y]}, {"go_to": "name"} or {"choose": "NAME"} items' if pathfinder \
            else ', {"choose": "NAME"} items'
    if naming:
        walk = (walk.removesuffix(" items") + ' or {"type": "NAME"} items') if walk else ', {"type": "NAME"} items'
    if turn_action:
        walk = (walk.removesuffix(" items") + ' or {"turn": "DOWN"} items') if walk else ', {"turn": "DOWN"} items'
    return (
        f"{_first_sentence(error, reply, thinking)}. Reply again with only one JSON object shaped like {shape}, "
        f"using buttons A, B, UP, DOWN, LEFT, RIGHT, START or SELECT{walk} and at most "
        f"{MAX_PRESSES_PER_TURN} presses in total."
    )


def retry_reflection_message(error: InvalidReply, reply: str | None = None, thinking: str | None = None) -> str:
    """The retry message for a reflection reply, which has no actions."""
    return (
        f"{_first_sentence(error, reply, thinking)}. Reply again with only one JSON object shaped like {_SHAPE_REFLECTION}, "
        f"with at most {MAX_GOALS} goals and {MAX_REMEMBER} remember items, and no actions."
    )


# --------------------------------------------------------------------------
# Actions as text and as JSON
# --------------------------------------------------------------------------


def press_count(action: Action) -> int:
    """Presses an action counts for toward ``MAX_PRESSES_PER_TURN``: its count, or 1 for a walk."""
    return 1 if isinstance(action, WALKS) else action.count


def action_text(action: Action | Button) -> str:
    """``UP``, ``UP x3``, ``walk to (36,20)``, ``go to "Mart"``, ``choose "FIGHT"``, ``type "SPARKY"`` or
    ``explore`` (``test`` for a claim's test); a bare ``Button`` (an executed press) as its name."""
    if isinstance(action, Explore):
        return "explore"
    if isinstance(action, ClaimTest):
        return "test"
    if isinstance(action, TypeName):
        return f'type "{action.text}"'
    if isinstance(action, Turn):
        return f"turn {Button(action.direction).value}"
    if isinstance(action, WalkTo):
        return f"walk to ({action.x},{action.y})"
    if isinstance(action, GoTo):
        return f'go to "{action.place}"'
    if isinstance(action, Choose):
        return f'choose "{action.name}"'
    if isinstance(action, Button):
        return action.value
    button = Button(action.button).value
    return button if action.count == 1 else f"{button} x{action.count}"


def actions_text(actions: Iterable[Action]) -> str:
    """The actions of a reply as one line: ``walk to (36,20), A``."""
    return ", ".join(action_text(a) for a in actions)


def action_json(action: Action | Button) -> Any:
    """The turn log's form: ``{"button", "count"}``, ``{"walk_to": [x, y]}`` or ``{"go_to": "name"}``
    for a requested action, and ``"UP"``, ``{"walk_to": [x, y]}`` or ``{"go_to": "name"}`` for an
    executed item; ``{"explore": true}`` for an explore either way, ``{"test": 1}`` for a claim's test."""
    if isinstance(action, Explore):
        return {"explore": True}
    if isinstance(action, ClaimTest):
        return {"test": 1}
    if isinstance(action, WalkTo):
        return {"walk_to": [action.x, action.y]}
    if isinstance(action, GoTo):
        return {"go_to": action.place}
    if isinstance(action, Choose):
        return {"choose": action.name}
    if isinstance(action, TypeName):
        return {"type": action.text}
    if isinstance(action, Turn):
        return {"turn": Button(action.direction).value}
    if isinstance(action, Button):
        return action.value
    return {"button": Button(action.button).value, "count": action.count}


def action_from_json(obj: Any, where: str) -> Action | Button:
    """Inverse of ``action_json``. Raises ValueError for anything else."""
    if isinstance(obj, str):
        return Button(obj)
    if isinstance(obj, dict) and set(obj) == {"walk_to"}:
        xy = obj["walk_to"]
        if isinstance(xy, list) and len(xy) == 2 and all(isinstance(v, int) and not isinstance(v, bool) for v in xy):
            return WalkTo(xy[0], xy[1])
    elif isinstance(obj, dict) and set(obj) == {"go_to"}:
        if isinstance(obj["go_to"], str) and obj["go_to"]:
            return GoTo(obj["go_to"])
    elif isinstance(obj, dict) and set(obj) == {"choose"}:
        if isinstance(obj["choose"], str) and obj["choose"]:
            return Choose(obj["choose"])
    elif isinstance(obj, dict) and set(obj) == {"explore"}:
        if obj["explore"] is True:
            return Explore()
    elif isinstance(obj, dict) and set(obj) == {"test"}:
        if obj["test"] == 1:
            return ClaimTest()
    elif isinstance(obj, dict) and set(obj) == {"turn"}:
        if obj["turn"] in ("UP", "DOWN", "LEFT", "RIGHT"):
            return Turn(Button(obj["turn"]))
    elif isinstance(obj, dict) and set(obj) == {"type"}:
        if isinstance(obj["type"], str):
            return TypeName(obj["type"])
    elif isinstance(obj, dict) and set(obj) == {"button", "count"}:
        if isinstance(obj["button"], str) and isinstance(obj["count"], int) and not isinstance(obj["count"], bool):
            return Press(Button(obj["button"]), obj["count"])
    raise ValueError(f"{where}: not an action: {obj!r}")


# --------------------------------------------------------------------------
# The goal ladder (switch goal_ladder, WP8.18)
# --------------------------------------------------------------------------

LADDER_KINDS = ("pick", "number", "yes_no", "yes_text", "text")
"""How a ladder question is answered: ``pick`` a number from 1, ``number`` a number from 0 (0: none of the
listed items), ``yes_no``, ``yes_text`` (yes with a sentence in ``text``), ``text`` (a sentence as the answer)."""

_LEADING_NUMBER = re.compile(r"\s*(\d+)\b")


def parse_ladder_answer(
    text: str, kind: str, choices: int = 0, *, truncated: bool = False, rescue: bool = True,
) -> tuple[int | str, str | None]:
    """Read the answer to one ladder question: one JSON object with ``answer`` (and ``text`` for a yes of a
    ``yes_text`` question). Returns ``(answer, text)``: an int for ``pick`` (1 to ``choices``) and ``number``
    (0 to ``choices``), ``"yes"`` or ``"no"`` for the yes/no kinds, the sentence for ``text``; ``text`` is
    the sentence of a ``yes_text`` yes, else None. Lenient where nothing is guessed: a number written as
    text ("2", "2: the door"), true and false for yes and no, ``text`` in place of ``answer`` for a
    ``text`` question. With ``rescue`` the one object holding ``answer`` is taken out of prose around it.
    Raises ``InvalidReply`` (``truncated``, ``not_json``, ``not_object``, ``missing_field``, ``bad_type``)."""
    if kind not in LADDER_KINDS:
        raise ValueError(f"unknown ladder answer kind {kind!r}")
    if truncated:
        raise InvalidReply("truncated", "the reply was cut off before it finished")
    body = _unwrap(text)
    try:
        data = _DECODER.decode(body)
    except ValueError:
        found = [o for o in objects_in(text) if isinstance(o, dict) and ("answer" in o or "text" in o)] if rescue else []
        if len(found) != 1:
            raise InvalidReply("not_json", "the reply is not one JSON object") from None
        data = found[0]
    if not isinstance(data, dict):
        raise InvalidReply("not_object", f"the reply is {_kind(data)}, not a JSON object")
    answer = data.get("answer")
    sentence = data.get("text")
    sentence = clean_line(sentence) if isinstance(sentence, str) else None
    if kind == "text":
        if isinstance(answer, str) and clean_line(answer) and clean_line(answer).casefold() not in ("yes", "no"):
            return clean_line(answer), None
        if sentence:
            return sentence, None
        raise InvalidReply("missing_field", 'the answer must be one sentence in "answer"')
    if answer is None:
        raise InvalidReply("missing_field", 'the reply has no "answer"')
    if kind in ("pick", "number"):
        low = 1 if kind == "pick" else 0
        value: int | None = None
        if isinstance(answer, int) and not isinstance(answer, bool):
            value = answer
        elif isinstance(answer, str) and (m := _LEADING_NUMBER.match(answer)):
            value = int(m.group(1))
        if value is None or not low <= value <= choices:
            raise InvalidReply("bad_type", f'"answer" must be a number from {low} to {choices}, not {json.dumps(answer)}')
        return value, None
    if isinstance(answer, bool):
        said = "yes" if answer else "no"
    elif isinstance(answer, str) and clean_line(answer).casefold().rstrip(".!").split(" ")[0] in ("yes", "no"):
        said = clean_line(answer).casefold().rstrip(".!").split(" ")[0]
    else:
        raise InvalidReply("bad_type", f'"answer" must be "yes" or "no", not {json.dumps(answer)}')
    if kind == "yes_text" and said == "yes":
        if not sentence:
            raise InvalidReply("missing_field", 'a "yes" needs "text": one sentence')
        return said, sentence
    return said, None
