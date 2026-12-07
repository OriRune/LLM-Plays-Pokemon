"""Hints shown for 10 prompts by default, and a hint that sets its own count (Dec 6, 2026: the user found
that one errand, putting a Pokémon first in the party, spans more than the old 3 turns)."""
from __future__ import annotations

import json

from harness.core.config import PromptConfig
from harness.core.loop import _ActiveHint, hint_text_and_turns
from tests.test_wp815 import _hint_run


def test_the_default_is_ten_prompts():
    assert PromptConfig().hint_turns == 10


def test_a_turns_line_sets_the_count_and_is_not_part_of_the_hint():
    assert hint_text_and_turns("Put Drowzee first.\nturns: 25") == ("Put Drowzee first.", 25)
    assert hint_text_and_turns("TURNS: 4\nGo north.") == ("Go north.", 4)
    assert hint_text_and_turns("Go north.") == ("Go north.", None)
    # A line that does not parse is kept as text, and the default applies.
    assert hint_text_and_turns("Go north.\nturns: soon") == ("Go north. turns: soon", None)
    assert hint_text_and_turns("Go north.\nturns: 0") == ("Go north. turns: 0", None)


def test_an_active_hint_keeps_its_own_count_through_a_checkpoint():
    h = _ActiveHint(12, "Go north.", 2, turns=5)
    assert h.to_json() == {"turn": 12, "text": "Go north.", "shown": 2, "turns": 5}
    assert h.limit(10) == 5 and _ActiveHint(1, "x").limit(10) == 10
    assert "turns" not in _ActiveHint(1, "x").to_json()


def test_a_hint_with_a_turns_line_is_shown_that_many_times(tmp_path):
    _, model, _, _ = _hint_run(tmp_path, 3, budget=8, text="Use the north door.\nturns: 5")
    shown = ["Use the north door." in json.dumps(c["messages"]) for c in model.calls]
    assert shown == [True] * 5 + [False] * 3
    assert not any("turns: 5" in json.dumps(c["messages"]) for c in model.calls)
