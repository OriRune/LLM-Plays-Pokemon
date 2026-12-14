"""WP8.62: an operator's hint may be shown in some places only, and a usable reply without reasoning is played.

On Dec 13, 2026 the coach told Luna "walk_to [3,2] to take the 1F stairs" for 25 turns. Luna took them at T50235
and followed the same words on 2F, where (3,2) is another tile that cannot be reached, then left the cave."""
from __future__ import annotations

import json

from harness.core.loop import _ActiveHint, hint_places, hint_text_and_turns
from tests.test_loop import CorridorGame, read_trial, reply
from tests.test_wp815 import _hint_run

HINT = "Take the stairs at (3,2).\nturns: 4\nplaces: Corridor 1"


def test_the_places_line_is_no_part_of_the_hint():
    text, places = hint_places("Take the stairs.\nplaces: Victory Road - 1F, Route 23\nturns: 5")
    assert places == ("Victory Road - 1F", "Route 23") and hint_text_and_turns(text) == ("Take the stairs.", 5)
    assert hint_places("Go north: fast.") == ("Go north: fast.", ())


def test_a_place_covers_its_parts_and_not_the_floor_above():
    h = _ActiveHint(1, "x", places=("Victory Road - 1F",))
    assert h.here("Victory Road - 1F (south part)") and not h.here("Victory Road - 2F (west part)")
    assert not h.here(None) and _ActiveHint(1, "x").here(None)
    assert h.to_json()["places"] == ["Victory Road - 1F"] and "places" not in _ActiveHint(1, "x").to_json()


class TwoFloors(CorridorGame):
    """The corridor, whose place is another one from the third prompt to the fourth."""

    def observe(self, *args, **kwargs):
        from dataclasses import replace
        self.seen = getattr(self, "seen", 0) + 1
        return replace(super().observe(*args, **kwargs), location="Corridor 2" if self.seen in (3, 4) else "Corridor 1")


def test_a_hint_is_left_out_elsewhere_and_ends_at_the_same_time(tmp_path):
    _, model, trial, _ = _hint_run(tmp_path, 10, budget=7, text=HINT, game=TwoFloors())
    records = read_trial(trial.turns_path.parent).records
    assert all(("hint given" in json.dumps(c["messages"]) or "Take the stairs" in json.dumps(c["messages"]))
               == bool(r.extra.get("hints_shown")) for c, r in zip(model.calls, records))
    where = [("shown" if r.extra.get("hints_shown") else "elsewhere" if r.extra.get("hints_elsewhere") else "-") for r in records]
    assert "elsewhere" in where and where[0] == "shown"
    assert len([w for w in where if w != "-"]) == 4 and where[4:] == ["-"] * 3
    assert "places:" not in json.dumps([c["messages"] for c in model.calls])
