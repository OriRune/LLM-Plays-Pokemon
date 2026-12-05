"""WP7.37: another place (class 4) that times out is set aside only for a place that ranks as well (the
kind of what it has left, then exits away), and a place set aside behind a worse one is given again
(``_Finder.as_good``, ``_Finder.left_rank``, ``_Finder.aside_better``, ``Explorer.target``).

Met in the Gemma 4 12B run of Dec 2, 2026, 20:10 (``runs/20261202-201027_*``), in Mt. Moon B1F, whose
part the player was in has two exits, both used: the stairs (43,21) to 1F and (26,36) to a closed
pocket of B2F. "Nothing left here. In 1F (through the stairs or entrance at (43,21), ...): the stairs or
entrance at (19,14) has not been used." was given for 25 acts, timed out, and was set aside for 30
because another place with a way out not used was left: "In Pewter City (4 exits away, first through
the stairs or entrance at (43,21), ...): the door at (25,4) has not been used.", a way back past 1F's
unused stairs, given on 139 of the prompts of turns 1200 to 1710. The rule compared only the kind of
what each place had left; ``elsewhere`` orders by kind, then exits away. 1F's (19,14) is a way on: from
where the stairs (43,21) arrive on 1F, (31,16), the planner walks 31 steps to it, and through it lies a
part of B1F not seen before. B2F's unused stairs (25,21) were never reached by a walk from the pocket,
and B2F is rightly not named.

Fixture ``tests/fixtures/target/gemma12_moon_turn1705.state`` (and ``.adapter.json``) is the run's
``manual_001705.state``, in B1F at (37,36), with 1F set aside at act 1695 by the old rule.
``gemma12_moon_turns_1706_1723.json`` is the logged actions, feedback and lines of turns 1706 to 1723
of the run resumed from it (``runs/20261203-004056_*``, the code before this package).

Without the ROM: the rule on made-up places, and the real sidecar's memory. With the ROM (marked
``rom``): the line on the save, the run's turns 1706 to 1723 replayed, and the walk to 1F.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround
from harness.core.reply import action_from_json
from harness.gen3.explore import Exit, Explorer, MapMemory, _exit_reached, _groups
from tests.test_pathfind import TextTerrain
from tests.test_target import _place, _target
from tests.test_target_keep import _time_out
from tests.test_wp739 import wp739_old_words

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "target"

ROOM = TextTerrain(["######",
                    "#@...#",
                    "#....#",
                    "#.X.X#",
                    "######"])


def _place_with_door(ex: Explorer, key: str, name: str, visit: int) -> MapMemory:
    """A place seen, walked and reached whole, with a door at (5,5) never used."""
    o = ex.maps[key] = MapMemory(key, name, 20, 15)
    o.seen = o.reach = o.stood = {(x, y) for x in range(20) for y in range(15)}
    o.rim = {(x, y) for x in range(-1, 21) for y in (-1, 15)} | {(x, y) for x in (-1, 20) for y in range(15)}
    o.exits = {(5, 5): Exit("door")}
    o.visit = visit
    return o


def _cave(side_place: bool = False) -> Explorer:
    """A room whose mat (2,3) leads to Upper, which has a door not used and a mat to Town, which has one
    too: Upper is 1 exit away, Town 2. ``side_place``: the room's mat (4,3) leads to Side, 1 exit away,
    with a door not used as well. Town was visited last, so among equals it would come first."""
    ex = Explorer()
    room = _place(ex, "1.2", "Cave - B1F", ROOM)
    room.stood = {(x, y) for x in range(1, 5) for y in range(1, 4)}
    room.exits = {(2, 3): Exit("mat", "down", True, "Cave - 1F", None, "1.1")}
    upper = _place_with_door(ex, "1.1", "Cave - 1F", visit=2)
    upper.exits[(10, 14)] = Exit("mat", "down", True, "Town", None, "3.2")
    _place_with_door(ex, "3.2", "Town", visit=3)
    if side_place:
        room.exits[(4, 3)] = Exit("mat", "down", True, "Cave - B2F", None, "1.3")
        _place_with_door(ex, "1.3", "Cave - B2F", visit=1)
    return ex


def test_a_place_one_exit_away_is_not_set_aside_for_one_further_away_with_the_same_kind_left():
    ex = _cave()
    t = _target(ex, "1.2", ROOM, (1, 1))
    assert t.text.startswith("Nothing left here. In Cave - 1F (through the exit mat at (2,3)")
    assert t.text.endswith("the door at (5,5) has not been used.")
    _time_out(ex, "1.2")
    t = _target(ex, "1.2", ROOM, (1, 1))
    # Before WP7.37: "Nothing left here. In Town (2 exits away, ...)", and 1F set aside for DONE_ACTS.
    assert t.text.startswith("Nothing left here. In Cave - 1F (") and ex.targets_done == []
    assert ex.held["1.2"].ident == "1.1" and ex.held["1.2"].shown == 1


def test_a_place_that_ranks_as_well_still_takes_over_on_a_timeout():
    ex = _cave(side_place=True)
    t = _target(ex, "1.2", ROOM, (1, 1))
    assert t.text.startswith("Nothing left here. In Cave - 1F (")          # visited later than B2F
    _time_out(ex, "1.2")
    t = _target(ex, "1.2", ROOM, (1, 1))
    assert t.text.startswith("Nothing left here. In Cave - B2F (through the exit mat at (4,3)")
    assert [d[:3] for d in ex.targets_done] == [("1.2", 4, "1.1")]


def test_a_place_set_aside_behind_one_that_ranks_worse_is_given_again():
    ex = _cave()
    ex.targets_done.append(("1.2", 4, "1.1", ex.acts))      # as the rule before WP7.37 left it
    t = _target(ex, "1.2", ROOM, (1, 1))
    assert t.text.startswith("Nothing left here. In Town (2 exits away")   # a fresh pick skips it, as before
    ex.acts += 1
    t = _target(ex, "1.2", ROOM, (1, 1))                    # the held one ranks worse: 1F comes back
    assert t.text.startswith("Nothing left here. In Cave - 1F (") and ex.targets_done == []
    ex = _cave(side_place=True)                             # one that ranks only as well stays aside
    ex.targets_done.append(("1.2", 4, "1.1", ex.acts))
    assert _target(ex, "1.2", ROOM, (1, 1)).text.startswith("Nothing left here. In Cave - B2F (")
    ex.acts += 1
    assert _target(ex, "1.2", ROOM, (1, 1)).text.startswith("Nothing left here. In Cave - B2F (")
    assert [d[:3] for d in ex.targets_done] == [("1.2", 4, "1.1")]


# --- the real memory --------------------------------------------------------------------------------

def _memory() -> Explorer:
    ex = Explorer()
    ex.merge_json(json.loads((FIX / "gemma12_moon_turn1705.state.adapter.json").read_text())["exploration"])
    return ex


def test_the_real_memory_reached_1f_s_unused_stairs_and_not_b2f_s():
    ex = _memory()
    untried = {}
    for key in ("1.1", "1.3"):
        m = ex.maps[key]
        reach = ex._past_stops(m)[1]
        untried[m.name] = [(g.tiles[0], _exit_reached(g, reach)) for g in _groups(m) if g.untried]
    assert untried == {"Mt. Moon - 1F": [((19, 14), True)], "Mt. Moon - B2F": [((25, 21), False)]}
    assert [d[:3] for d in ex.targets_done] == [("1.2", 4, "1.1")] and ex.held["1.2"].ident == "3.2"


# --- the real game ------------------------------------------------------------------------------------

ONE_F = ("Nothing left here. In Mt. Moon - 1F (through the stairs or entrance at (43,21), 20 steps from here to (43,22) "
         "(north of you), then step UP onto it): the stairs or entrance at (19,14) has not been used.")


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


@pytest.mark.rom
def test_rom_the_line_on_the_save_names_1f(adapter):
    adapter.resume(FIX / "gemma12_moon_turn1705.state")
    o = adapter.observe()
    assert o.location == "Mt. Moon - B1F"
    assert adapter.target_text == ONE_F     # before WP7.37: "... In Pewter City (4 exits away, ...)"


@pytest.mark.rom
def test_rom_turns_1706_to_1723_name_1f_where_pewter_city_was_logged(adapter):
    turns = json.loads((FIX / "gemma12_moon_turns_1706_1723.json").read_text())["turns"]
    adapter.resume(FIX / "gemma12_moon_turn1705.state")
    lines = {}
    for rec in turns:
        o = adapter.observe()
        assert o.location == rec["location"], rec["turn"]
        lines[rec["turn"]] = adapter.target_text
        if rec["skipped"] or not rec["actions"]:
            continue
        r = adapter.act([action_from_json(x, "actions") for x in rec["actions"]], auto_advance_text=True,
                        walk_around=WalkAround(2.0, 4))
        assert wp739_old_words(r.feedback) == rec["feedback"], rec["turn"]   # WP7.39 words
    logged = {r["turn"]: r["target_text"] for r in turns}
    shown = [t for t in lines if logged[t]]
    assert len(shown) == 14 and all("In Pewter City (4 exits away" in logged[t] for t in shown)
    assert all(lines[t].startswith("Nothing left here. In Mt. Moon - 1F (through the stairs or entrance at (43,21)")
               for t in shown)


@pytest.mark.rom
def test_rom_from_where_1f_is_entered_a_walk_reaches_its_unused_stairs(adapter):
    adapter.resume(FIX / "gemma12_moon_turn1705.state")
    for _ in range(6):                     # the walk meets wild Pokémon on the way: run from them
        o = adapter.observe()
        if o.location == "Mt. Moon - 1F":
            break
        item = {"choose": "RUN"} if o.episode else {"walk_to": [43, 21]}
        adapter.act([action_from_json(item, "actions")], auto_advance_text=True)
    assert o.location == "Mt. Moon - 1F"
    assert adapter.target_text == ("A way out of here you have not used: the stairs or entrance (19,14), 31 steps "
                                   "from here to (19,13) (west of you, though only 15 tiles away), then step DOWN "
                                   "onto it.")
