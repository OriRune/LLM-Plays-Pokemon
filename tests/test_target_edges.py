"""WP7.25: an unused map edge held as the target gives way only to another edge, never to a door
(``Explorer.target``, ``_Finder.as_good``).

Met in the Qwen 3.5 9B run of Nov 30, 2026, 13:24 (``runs/20261130-132436_*``; fixtures
``tests/fixtures/target/qwen35_9b_turn150``, its checkpoint, and ``qwen35_9b_turns_151_200.json``, the
actions it logged on turns 151 to 200): in Pallet Town "A way out of here you have not used: the north
edge at x=12..13" was given on turns 13 to 15 and 147 to 168 (25 acts; on turn 152 the player stood one
step from it), timed out, and was set aside because another way out was left: the door (15,7) of the
Rival's House, given on turns 169 to 200. Within class 1 edges come before doors, so by the rule of
WP7.22 (set aside only when something as good is left) an edge gives way only to another edge; a door
may give way to an edge or another door, and a held door yields at once to an unused edge.

Without the ROM: the rules on a made-up town. With the ROM (marked ``rom``): the run's turns 151 to 200
replayed from the turn-150 checkpoint.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround
from harness.core.reply import action_from_json
from harness.gen3.explore import TARGET_ACTS, Exit, Explorer
from tests.test_target import TOWN, _place, _target
from tests.test_wp739 import wp739_old_words
from tests.test_wp859 import wp859_old_words

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "target"


def _town(*doors: tuple[int, int]) -> Explorer:
    ex = Explorer()
    m = _place(ex, "1.1", "Town", TOWN)
    m.exits = {(10, 0): Exit("edge", "up"), (11, 0): Exit("edge", "up")}
    for d in doors:
        m.exits[d] = Exit("door")
    return ex


def _time_out(ex: Explorer, at=(1, 2)):
    t = None
    for _ in range(TARGET_ACTS):
        ex.acts += 1
        t = _target(ex, "1.1", TOWN, at)
    return t


def test_an_edge_that_times_out_with_only_a_door_left_is_given_again():
    ex = _town((3, 1))
    assert _target(ex, "1.1", TOWN, (1, 2)).text.startswith("A way out of here you have not used: the north edge")
    t = _time_out(ex)
    assert t.text.startswith("A way out of here you have not used: the north edge")
    assert ex.targets_done == [] and ex.held["1.1"].shown < TARGET_ACTS


def test_an_edge_that_times_out_gives_way_to_another_edge():
    ex = _town((3, 1))
    ex.maps["1.1"].exits[(11, 3)] = Exit("edge", "right")
    _target(ex, "1.1", TOWN, (1, 2))
    t = _time_out(ex)
    assert t.text.startswith("A way out of here you have not used: the east edge")
    assert [d[:3] for d in ex.targets_done] == [("1.1", 1, (10, 0))]


def test_a_door_that_times_out_gives_way_to_another_door():
    ex = _town((3, 1), (7, 1))
    m = ex.maps["1.1"]
    m.exits[(10, 0)].used = m.exits[(11, 0)].used = True            # the edge used: doors only
    assert _target(ex, "1.1", TOWN, (1, 2)).text.startswith("A way out of here you have not used: the door (3,1)")
    t = _time_out(ex)
    assert t.text.startswith("A way out of here you have not used: the door (7,1)")
    assert [d[:3] for d in ex.targets_done] == [("1.1", 1, (3, 1))]


def test_a_held_door_yields_to_an_edge_once_one_is_offered():
    ex = _town((3, 1))
    m = ex.maps["1.1"]
    edges = {t: m.exits.pop(t) for t in [(10, 0), (11, 0)]}          # the edge not recorded yet
    assert _target(ex, "1.1", TOWN, (1, 2)).text.startswith("A way out of here you have not used: the door (3,1)")
    m.exits.update(edges)                                             # it comes into view
    ex.acts += 1
    assert _target(ex, "1.1", TOWN, (1, 2)).text.startswith("A way out of here you have not used: the north edge")
    assert ex.targets_done == []                                      # the door is not set aside


def test_a_held_door_is_kept_when_the_only_edge_was_set_aside():
    ex = _town((3, 1))
    ex.targets_done.append(("1.1", 1, (10, 0), 0))
    assert _target(ex, "1.1", TOWN, (1, 2)).text.startswith("A way out of here you have not used: the door (3,1)")
    ex.acts += 1
    assert _target(ex, "1.1", TOWN, (1, 2)).text.startswith("A way out of here you have not used: the door (3,1)")


# --- the real game ------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


@pytest.mark.rom
def test_rom_turns_151_to_200_the_north_edge_is_never_replaced_by_the_rivals_door(adapter):
    """The run's own actions (walk_around on, as it ran): the game goes as logged (every feedback
    line the same), and the line differs only from turn 169, where the edge timed out."""
    log = json.loads((FIX / "qwen35_9b_turns_151_200.json").read_text())["turns"]
    adapter.resume(FIX / "qwen35_9b_turn150.state")
    lines = {}
    for rec in log:
        adapter.observe()
        lines[rec["turn"]] = adapter.target_text
        r = adapter.act([action_from_json(x, "actions") for x in rec["actions"]], auto_advance_text=True,
                        walk_around=WalkAround(2.0, 4))
        assert wp859_old_words(wp739_old_words(r.feedback)) == rec["feedback"], rec["turn"]   # WP7.39 words
    logged = {rec["turn"]: rec["target_text"] for rec in log}
    assert all(lines[t] == logged[t] for t in range(151, 169))
    assert all(logged[t].startswith("A way out of here you have not used: the door (15,7)") for t in range(169, 201))
    edge = "A way out of here you have not used: the north edge at x=12..13, "
    assert all(lines[t].startswith(edge) for t in range(151, 201)), lines
