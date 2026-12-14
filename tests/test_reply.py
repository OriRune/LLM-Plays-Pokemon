"""Reply schema and validation: what counts as a valid model reply."""
import dataclasses
import json

import pytest

from harness.core.interfaces import MAX_PRESSES_PER_TURN, Button, Press
from harness.core.reply import (
    REASON_CODES,
    REPLY_SCHEMA,
    InvalidReply,
    ParsedReply,
    parse_reply,
    retry_message,
)


def _text(obj) -> str:
    return json.dumps(obj)


def _reply(actions, **extra) -> str:
    obj = {"reasoning": "Walk to the door.", "actions": actions}
    obj.update(extra)
    return _text(obj)


def _reason(text: str, truncated: bool = False) -> str:
    with pytest.raises(InvalidReply) as info:
        parse_reply(text, truncated=truncated)
    return info.value.reason


# --- valid replies ---------------------------------------------------------


def test_valid_reply():
    text = _text(
        {
            "reasoning": "Walk up to the door, then enter.",
            "actions": [{"button": "UP", "count": 3}, {"button": "A"}],
            "note": "Door is north of the bed",
        }
    )
    result = parse_reply(text)
    assert isinstance(result, ParsedReply)
    assert result.reasoning == "Walk up to the door, then enter."
    assert result.presses == (Press(Button.UP, 3), Press(Button.A, 1))
    assert all(isinstance(p.button, Button) for p in result.presses)
    assert result.note == "Door is north of the bed"


def test_valid_reply_without_note_has_none():
    result = parse_reply(_reply([{"button": "A"}]))
    assert result.note is None


def test_count_defaults_to_one():
    result = parse_reply(_reply([{"button": "START"}]))
    assert result.presses == (Press(Button.START, 1),)


def test_valid_reply_in_json_code_fence():
    body = _reply([{"button": "A"}])
    assert parse_reply(f"```json\n{body}\n```").presses == (Press(Button.A, 1),)


def test_valid_reply_in_plain_code_fence_with_whitespace():
    body = _reply([{"button": "B", "count": 2}])
    result = parse_reply(f"  \n```\n{body}\n```\n\n")
    assert result.presses == (Press(Button.B, 2),)


def test_fence_tag_is_case_insensitive():
    body = _reply([{"button": "A"}])
    assert parse_reply(f"```JSON\n{body}\n```").presses == (Press(Button.A, 1),)


def test_surrounding_whitespace_is_tolerated():
    body = _reply([{"button": "A"}])
    assert parse_reply(f"\n\t{body}   \n").presses == (Press(Button.A, 1),)


def test_empty_reasoning_is_valid():
    result = parse_reply(_reply([{"button": "A"}], reasoning=""))
    assert result.reasoning == ""


def test_field_order_does_not_matter():
    text = '{"actions": [{"button": "A"}], "note": "n", "reasoning": "r"}'
    result = parse_reply(text)
    assert (result.reasoning, result.note) == ("r", "n")


# --- counts ----------------------------------------------------------------


def test_counts_summing_to_exactly_twelve_are_valid():
    result = parse_reply(_reply([{"button": "UP", "count": 5}, {"button": "A", "count": 7}]))
    assert sum(p.count for p in result.presses) == MAX_PRESSES_PER_TURN == 12


def test_twelve_single_presses_are_valid():
    result = parse_reply(_reply([{"button": "A"}] * 12))
    assert len(result.presses) == 12


def test_a_total_over_the_limit_is_cut_at_a_whole_action():
    # UP x6 fits (6); A x7 would make 13, so it is left out whole: never cut inside one action.
    result = parse_reply(_reply([{"button": "UP", "count": 6}, {"button": "A", "count": 7}]))
    assert [(p.button.value, p.count) for p in result.presses] == [("UP", 6)]
    assert result.presses_cut == (13, 6)


def test_thirteen_single_presses_use_the_first_twelve():
    result = parse_reply(_reply([{"button": "A"}] * 13))
    assert len(result.presses) == 12 and result.presses_cut == (13, 12)


def test_an_action_after_the_one_that_does_not_fit_is_not_used_in_its_place():
    result = parse_reply(_reply([{"button": "UP", "count": 10}, {"button": "A", "count": 5}, {"button": "B"}]))
    assert [(p.button.value, p.count) for p in result.presses] == [("UP", 10)]
    assert result.presses_cut == (16, 10)


def test_a_total_within_the_limit_is_not_cut():
    assert parse_reply(_reply([{"button": "UP", "count": 12}])).presses_cut is None


def test_a_cut_reply_keeps_its_other_fields():
    text = '{"reasoning": "r", "actions": [{"button": "A", "count": 8}, {"button": "B", "count": 6}], "goals": ["g"]}'
    result = parse_reply(text, knowledge=True)
    assert result.goals == ("g",) and result.presses_cut == (14, 8)


def test_a_cut_counts_a_walk_as_one():
    text = '{"reasoning": "r", "actions": [{"walk_to": [1, 2]}, {"button": "A", "count": 11}, {"button": "B"}]}'
    result = parse_reply(text, pathfinder=True)
    assert len(result.presses) == 2 and result.presses_cut == (13, 12)


def test_the_text_for_a_skipped_turn_names_the_cause():
    from harness.core.reply import skipped_turn_text

    assert "model server did not answer" in skipped_turn_text("model_error:timeout")
    assert "not_json" not in skipped_turn_text("not_json") and "only the JSON object" in skipped_turn_text("not_json")
    assert "(bad_count)" in skipped_turn_text("bad_count")
    assert skipped_turn_text("bad_count", history=True).startswith("Your reply ")


def test_single_large_count_over_limit_is_invalid():
    assert _reason(_reply([{"button": "DOWN", "count": 13}])) == "too_many_presses"


# --- reason codes ----------------------------------------------------------


def test_truncated_flag_makes_reply_invalid_even_when_valid():
    assert _reason(_reply([{"button": "A"}]), truncated=True) == "truncated"


def test_truncated_prefix_that_parses_is_still_truncated():
    assert _reason('{"reasoning": "x", "actions": [{"button": "A"}]}', truncated=True) == "truncated"


def test_truncated_broken_prefix_reports_truncated_not_not_json():
    prefix = '{"reasoning": "walk", "actions": [{"button": "UP"'
    assert _reason(prefix, truncated=True) == "truncated"
    assert _reason(prefix) == "not_json"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "Sure! " + _reply([{"button": "A"}]),
        _reply([{"button": "A"}]) + "\nHope this helps.",
        "```json\n" + _reply([{"button": "A"}]) + "\n```\nDone.",
        _reply([{"button": "A"}]) + _reply([{"button": "B"}]),
        _reply([{"button": "A"}]) + "\n" + _reply([{"button": "B"}]),
        '{"reasoning": "x", "actions": [{"button": "A"},]}',
        "{'reasoning': 'x', 'actions': [{'button': 'A'}]}",
        '{"reasoning": "x", "actions": [{"button": "A", "count": NaN}]}',
        '{"reasoning": "x", "reasoning": "y", "actions": [{"button": "A"}]}',
        "```json\n" + _reply([{"button": "A"}]),
    ],
)
def test_text_that_is_not_exactly_one_json_object(text):
    assert _reason(text) == "not_json"


@pytest.mark.parametrize("text", ["[]", '["UP"]', '"A"', "5", "null", "true"])
def test_top_level_not_object(text):
    assert _reason(text) == "not_object"


def test_missing_reasoning():
    # Since WP8.62 a reply whose only fault is the missing reasoning is played; without usable actions it is not.
    parsed = parse_reply(_text({"actions": [{"button": "A"}]}))
    assert parsed.no_reasoning and parsed.reasoning == "" and len(parsed.presses) == 1
    assert not parse_reply(_text({"reasoning": "x", "actions": [{"button": "A"}]})).no_reasoning
    assert _reason(_text({"actions": []})) == "missing_field"
    assert _reason(_text({"note": "x"})) == "missing_field"
    assert _reason(_text({"actions": [{"button": "Q"}]})) == "bad_button"


def test_missing_actions():
    assert _reason(_text({"reasoning": "x"})) == "missing_field"


def test_action_missing_button():
    assert _reason(_text({"reasoning": "x", "actions": [{"count": 2}]})) == "missing_field"


def test_extra_top_level_field():
    assert _reason(_reply([{"button": "A"}], score=3)) == "extra_field"


def test_extra_field_inside_action():
    assert _reason(_reply([{"button": "A", "hold": 5}])) == "extra_field"


@pytest.mark.parametrize(
    "text",
    [
        _text({"reasoning": 5, "actions": [{"button": "A"}]}),
        _text({"reasoning": None, "actions": [{"button": "A"}]}),
        _text({"reasoning": "x", "actions": "UP"}),
        _text({"reasoning": "x", "actions": {"button": "A"}}),
        _text({"reasoning": "x", "actions": ["A"]}),
        _reply([{"button": "A"}], note=5),
        _reply([{"button": "A"}], note=["x"]),
        _reply([{"button": "A"}], note=True),
    ],
)
def test_bad_types(text):
    assert _reason(text) == "bad_type"


@pytest.mark.parametrize("button", ["JUMP", "", " A", "A ", "START2", "L", "R", None, 5, ["A"]])
def test_bad_button(button):
    assert _reason(_reply([{"button": button}])) == "bad_button"


def test_bad_button_later_in_list_is_reported():
    assert _reason(_reply([{"button": "A"}, {"button": "Z"}])) == "bad_button"


@pytest.mark.parametrize("count", [0, -1, 1.0, 2.5, "2", "", True, False, None, [2]])
def test_bad_count(count):
    assert _reason(_reply([{"button": "A", "count": count}])) == "bad_count"


def test_empty_actions_is_no_actions():
    assert _reason(_reply([])) == "no_actions"


def test_button_names_are_case_insensitive():
    names = ["up", "a", "Start", "select", "DoWn", "b", "Left", "RIGHT"]
    result = parse_reply(_reply([{"button": name} for name in names]))
    assert [p.button for p in result.presses] == [
        Button.UP, Button.A, Button.START, Button.SELECT,
        Button.DOWN, Button.B, Button.LEFT, Button.RIGHT,
    ]


# --- notes -----------------------------------------------------------------


@pytest.mark.parametrize("note", ["", "   ", "\n\t \n", None])
def test_empty_or_null_note_becomes_none(note):
    assert parse_reply(_reply([{"button": "A"}], note=note)).note is None


def test_whitespace_only_note_becomes_none():
    assert parse_reply(_reply([{"button": "A"}], note=" \t\n ")).note is None


def test_note_text_is_kept_as_written():
    assert parse_reply(_reply([{"button": "A"}], note="  Door north  ")).note == "  Door north  "


# --- result object ---------------------------------------------------------


def test_parsed_reply_is_frozen():
    result = parse_reply(_reply([{"button": "A"}]))
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.note = "changed"


def test_invalid_reply_carries_reason_and_message():
    with pytest.raises(InvalidReply) as info:
        parse_reply(_reply([{"button": "JUMP"}]))
    assert info.value.reason == "bad_button"
    assert "JUMP" in info.value.message
    assert info.value.reason in str(info.value)


def test_unknown_reason_code_is_rejected():
    with pytest.raises(ValueError):
        InvalidReply("mostly_fine", "x")


def test_every_reason_code_is_exercised_by_a_test():
    assert set(REASON_CODES) == {
        "truncated", "not_json", "not_object", "missing_field", "extra_field",
        "bad_type", "bad_button", "bad_count", "no_actions", "too_many_presses",
    }


# --- schema ----------------------------------------------------------------


def test_schema_is_json_serialisable():
    assert json.loads(json.dumps(REPLY_SCHEMA)) == REPLY_SCHEMA


def test_schema_buttons_match_button_enum():
    buttons = REPLY_SCHEMA["properties"]["actions"]["items"]["properties"]["button"]["enum"]
    assert buttons == [b.value for b in Button]
    assert set(buttons) == {b.value for b in Button}


def test_schema_property_order():
    assert list(REPLY_SCHEMA["properties"]) == ["reasoning", "actions", "note"]


def test_schema_required_and_no_extra_properties():
    assert REPLY_SCHEMA["required"] == ["reasoning", "actions"]
    assert REPLY_SCHEMA["additionalProperties"] is False
    assert REPLY_SCHEMA["properties"]["actions"]["items"]["additionalProperties"] is False
    assert REPLY_SCHEMA["properties"]["actions"]["items"]["required"] == ["button"]


def test_schema_count_is_integer_at_least_one():
    count = REPLY_SCHEMA["properties"]["actions"]["items"]["properties"]["count"]
    assert count == {"type": "integer", "minimum": 1}


# --- retry message ---------------------------------------------------------


@pytest.mark.parametrize("reason", REASON_CODES)
def test_retry_message_is_plain_and_restates_shape(reason):
    error = InvalidReply(reason, "something specific went wrong")
    message = retry_message(error)
    assert isinstance(message, str)
    assert "\n" not in message
    assert "one JSON object" in message
    assert '"reasoning"' in message and '"actions"' in message
    assert str(MAX_PRESSES_PER_TURN) in message


def test_retry_message_names_the_problem():
    error = InvalidReply("bad_button", "action 1 has button 'JUMP'")
    assert "JUMP" in retry_message(error)


def test_retry_message_for_truncated_says_cut_off():
    message = retry_message(InvalidReply("truncated", "the reply hit the output token limit"))
    assert "cut off" in message


# --- rescue: one complete object inside other text (prompt.reply_rescue) ---

_GOOD = '{"reasoning": "go up", "actions": [{"button": "UP", "count": 2}]}'


def test_rescue_is_off_unless_asked_for():
    with pytest.raises(InvalidReply) as err:
        parse_reply("I will go up.\n\n" + _GOOD)
    assert err.value.reason == "not_json"
    assert parse_reply(_GOOD, rescue=True).rescued is False  # plain JSON is never marked


@pytest.mark.parametrize("text", [
    "I will go up.\n\n" + _GOOD,
    "The menu is a grid.\n\n```json\n" + _GOOD + "\n```",
    _GOOD + "\n\nThat should do it.",
    "Thinking {about it\n" + _GOOD,
])
def test_rescue_takes_the_one_object_out_of_the_text(text):
    parsed = parse_reply(text, rescue=True)
    assert parsed.rescued is True and parsed.reasoning == "go up" and len(parsed.presses) == 1


@pytest.mark.parametrize("text", [
    "I need to press B, then go up to the bag.",                    # no object at all
    "First " + _GOOD + " or maybe " + _GOOD,                         # two objects: which one is meant?
    'I will go up. {"reasoning": "go up", "actions": [{"button": "UP"}',  # cut off: only an inner piece is whole
    'Something like {"button": "A"} should work.',                    # an object, but not a reply
])
def test_rescue_refuses_what_is_not_one_whole_reply(text):
    with pytest.raises(InvalidReply) as err:
        parse_reply(text, rescue=True)
    assert err.value.reason == "not_json"


def test_a_rescued_object_is_still_checked_and_a_cut_reply_is_never_rescued():
    with pytest.raises(InvalidReply) as err:
        parse_reply('Here: {"reasoning": "r", "actions": [{"button": "UP", "count": 40}]}', rescue=True)
    assert err.value.reason == "too_many_presses"
    with pytest.raises(InvalidReply) as err:
        parse_reply("I will go up.\n\n" + _GOOD, truncated=True, rescue=True)
    assert err.value.reason == "truncated"


def test_rescue_in_a_reflection():
    from harness.core.reply import parse_reflection
    parsed = parse_reflection('Let me think.\n```json\n{"reasoning": "r", "goals": ["a"]}\n```', rescue=True)
    assert parsed.rescued is True and parsed.goals == ("a",)


def test_rescue_closes_a_reply_missing_only_its_last_brace():
    text = '{"reasoning": "go up", "actions": [{"button": "UP"}] '
    with pytest.raises(InvalidReply):
        parse_reply(text)
    parsed = parse_reply(text, rescue=True)
    assert parsed.rescued is True and parsed.reasoning == "go up" and len(parsed.presses) == 1


@pytest.mark.parametrize("text", [
    '{"reasoning": "go up", "actions": [{"button": "UP"}',          # a list left open
    '{"reasoning": "go up", "actions": [{"button": "UP"}], "next": "then',   # a string left open
    '{"reasoning": "go up", "actions": [{"button": "UP"}], ',       # ends on a comma
    'Sure: {"reasoning": "go up", "actions": [{"button": "UP"}]',   # prose first
])
def test_rescue_adds_nothing_but_one_last_brace(text):
    with pytest.raises(InvalidReply):
        parse_reply(text, rescue=True)


def test_a_truncated_reply_is_never_closed():
    with pytest.raises(InvalidReply):
        parse_reply('{"reasoning": "go up", "actions": [{"button": "UP"}]', truncated=True, rescue=True)
