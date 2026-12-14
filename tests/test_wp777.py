"""Victory Road (WP7.77, fix pack 3 of Dec 13, 2026): ground walked and forgotten at each boulder push, "the place you
just left" under a part's new name, what leaving undid, and a boulder in the way that can be pushed.

The ROM tests resume fixtures of ``tools/build_wp777_fixtures.py`` (``tests/fixtures/wp777/``) and act the turns the runs
logged next."""
import json
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import WalkAround
from harness.gen3 import explore
from harness.gen3.explore import MAX_REGIONS, Explorer, MapMemory
from harness.gen3.ground import LeaveRecord, closed_places_words

FIX = Path(__file__).parent / "fixtures" / "wp777"


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


def _resume(adapter, tmp_path, name):
    state = tmp_path / f"{name}.state"
    shutil.copy(FIX / f"{name}.state", state)
    shutil.copy(FIX / f"{name}.state.adapter.json", f"{state}.adapter.json")
    adapter.resume(state, keep_memory=True)
    return adapter.observe()


def _act(adapter, actions):
    from harness.core.reply import _parse_item
    items = [y for i, x in enumerate(actions)
             for y in _parse_item(x, i, pathfinder=True, menu_choice=True, explore=True, naming=True)]
    return adapter.act(items, auto_advance_text=True, walk_around=WalkAround())


def _line(text, start):
    return next(x for x in text.splitlines() if x.startswith(start))


# ---- 1: ground walked, kept through boulder pushes -------------------------------------------------------------------

class _OnePart:
    """A map whose part of the moment is ``tiles``, whatever the tile asked."""

    def __init__(self):
        self.tiles = frozenset()

    def raw(self, key):
        part = SimpleNamespace(tiles=self.tiles)
        return SimpleNamespace(parts=[part], part_of=lambda t: 0, near=lambda t: 0)


def _block(x0, y0, w, h, *without):
    return frozenset((x, y) for x in range(x0, x0 + w) for y in range(y0, y0 + h)) - set(without)


def _noted(*readings):
    ex = Explorer()
    ex.parts = _OnePart()
    m = ex.maps["1.39"] = MapMemory("1.39", "Victory Road - 1F", 48, 22)
    for tiles in readings:
        ex.acts += 1
        ex.parts.tiles = tiles
        ex._note_region(m, 0, 0)
    return ex


def test_boulder_pushes_do_not_forget_ground_that_was_joined():
    south, north = _block(0, 10, 10, 8), _block(0, 0, 10, 8)
    pushes = [south - {(x, 12)} for x in range(10)]
    ex = _noted(south | north | _block(4, 8, 1, 2), *pushes)
    ex.maps["1.39"].stood |= {(3, 3)}
    assert ex.walked_joined("1.39", south, north) == 1
    assert len(ex.regions["1.39"]) == 2                       # the joined ground and the latest push, not one a push
    assert ex.regions["1.39"][-1] == [pushes[-1], 11]


def test_a_full_list_drops_what_another_entry_holds_first():
    joined = _block(0, 0, 30, 4)
    inside = [_block(6 * i, 0, 5, 4) for i in range(MAX_REGIONS + 1)]
    ex = _noted(joined, *inside)
    kept = [r[0] for r in ex.regions["1.39"]]
    assert len(kept) == MAX_REGIONS and kept[0] == joined and kept[-1] == inside[-1]


def test_separate_ground_is_still_kept_latest_first():
    apart = [_block(6 * i, 0, 5, 4) for i in range(MAX_REGIONS + 2)]
    assert [r[0] for r in _noted(*apart).regions["1.39"]] == apart[-MAX_REGIONS:]


@pytest.mark.rom
def test_rom_the_walked_ground_survives_the_pushes(adapter, tmp_path):
    """Luna T29379 to T29383: the boulder pushed from (6,17) to (2,17), and the prompt no longer said the player had
    walked the middle part (432 of 483 Victory Road 1F prompts between T45687 and T46622)."""
    _resume(adapter, tmp_path, "luna_vr2f_29378")
    for actions in ([{"button": "LEFT", "count": 4}], [{"button": "LEFT", "count": 2}],
                    [{"button": "LEFT", "count": 1}, {"walk_to": [2, 16]}, {"button": "DOWN", "count": 3}]):
        r = _act(adapter, actions)
        assert "Pushed the boulder" in r.feedback
        o = adapter.observe()
    line = _line(o.explored_reach_text, "This place is")
    assert re.search(r"no way you have used reaches the middle part now; you have walked there, and until \d+ turns ago "
                     r"a walk joined it to this part", line), line
    assert len(adapter.explorer.regions["1.40"]) <= MAX_REGIONS


# ---- 2: the place just left, under another name ----------------------------------------------------------------------

@pytest.mark.rom
def test_rom_the_place_just_left_though_its_part_is_named_anew(adapter, tmp_path):
    """Terra T8069: back up the stairs (1,9) one act after leaving by them, the boulder back at its start, the part
    "middle part" again and not "west part"."""
    _resume(adapter, tmp_path, "terra_vr2f_8067")
    _act(adapter, [{"choose": "RUN"}, {"walk_to": [1, 9]}])
    adapter.observe()
    r = _act(adapter, [{"button": "RIGHT", "count": 1}, {"button": "LEFT", "count": 1}])
    assert r.feedback.startswith("Moved 1 step right, then entered Victory Road - 2F (middle part), the place you just "
                                 "left."), r.feedback


# ---- 3: what leaving undid -------------------------------------------------------------------------------------------

OPEN, SHUT = ((0, 0),), ((0, 0x0400),)        # one row of two tiles; the second open, blocked (its collision bits)


def test_the_record_counts_only_what_coming_back_showed():
    rec = LeaveRecord()
    assert rec.exit_words("a", "b") is None
    for n in (1, 2):
        rec.on("a", {1: ((5, 5), (2, 2))}, [(1, 0)])
        rec.on("b", {}, [])
        assert rec.exit_words("a", "b") == (None if n == 1 else "leaving that way has put moved boulders back to their "
                                            "start (last time) and closed (1,0) (last time)")
        found = rec.entered("a", {1: ((2, 2), (2, 2))}, SHUT)
        assert (found["boulders"], found["closed"], found["row"][:2]) == (1, [(1, 0)], [n, n])
        rec.on("a", {1: ((2, 2), (2, 2))}, [])
    # left with nothing changed: not counted, and the count stands
    rec.on("b", {}, [])
    assert rec.entered("a", {1: ((2, 2), (2, 2))}, SHUT) is None
    words = ("leaving that way has put moved boulders back to their start (last 2 times) and closed (1,0) (last 2 "
             "times)")
    assert rec.exit_words("a", "b") == words and rec.exit_words("a", "c") is None
    # saved and read back; a sidecar without it loads
    again = LeaveRecord()
    again.merge_json(json.loads(json.dumps(rec.to_json())))
    assert again.exit_words("a", "b") == words
    again.merge_json(None)
    assert again.exit_words("a", "b") == words
    # a boulder still where it was put, and ground still open, end the row
    rec.on("a", {1: ((5, 5), (2, 2))}, [(1, 0)])
    rec.on("b", {}, [])
    rec.entered("a", {1: ((5, 5), (2, 2))}, OPEN)
    assert rec.exit_words("a", "b") is None and not rec.times


def test_what_stood_changed_is_kept_while_away():
    rec = LeaveRecord()
    rec.on("a", {1: ((5, 5), (2, 2))}, [])
    rec.on("b", {}, [])
    again = LeaveRecord()
    again.merge_json(json.loads(json.dumps(rec.to_json())))
    again.on("c", {}, [])                             # the first place after "a" stays the one it was left for
    assert again.entered("a", {1: ((2, 2), (2, 2))}, OPEN)["to"] == "b"


def test_closed_places_words():
    assert closed_places_words("Route 23", []) is None
    assert closed_places_words("Route 23", [("Victory Road - 1F", [(12, 14), (12, 15)]),
                                            ("Victory Road - 2F", [(13, 10)])]) == \
        ("When you entered Route 23, the game closed again what had opened in Victory Road - 1F: (12,14..15); in "
         "Victory Road - 2F: (13,10).")


@pytest.mark.rom
def test_rom_leaving_for_route_23_is_told_in_plain_words(adapter, tmp_path):
    """Luna T42915, T42916: the barrier opened at T42887 and left open; the run was told "the game set its scene values
    for Victory Road - 1F back to 0" and "Since you were last here, (12,14..15) are blocked now"."""
    o = _resume(adapter, tmp_path, "luna_vr1f_42914")
    assert "leaving that way has put" not in _line(o.explored_reach_text, "- exit mat (11,20)")
    r = _act(adapter, [{"walk_to": [11, 20]}])
    assert r.feedback.endswith("into Route 23. When you entered Route 23, the game closed again what had opened in "
                               "Victory Road - 1F: (12,14..15)."), r.feedback
    adapter.observe()
    saved = tmp_path / "away.state"
    adapter.save_checkpoint(saved)                    # what stood changed is kept through a checkpoint
    adapter.resume(saved, keep_memory=True)
    adapter.observe()
    r = _act(adapter, [{"walk_to": [5, 28]}])
    assert r.feedback.endswith("While you were away, the boulder you had moved here went back to where it started, and "
                               "(12,14..15), open when you left, are blocked now."), r.feedback
    text = adapter.observe().explored_reach_text
    assert _line(text, "- exit mat (11,20)").endswith(
        "; leaving that way has put moved boulders back to their start (last time) and closed (12,14..15) (last time)")
    assert text.count("leaving that way") == 2        # up to 2F (T42895) the boulder went back, the barrier stayed open
    assert _line(text, "- stairs or entrance (3,2)").endswith(
        "leaving that way has put moved boulders back to their start (last time)")


# ---- 4: a boulder in the way that can be pushed ----------------------------------------------------------------------

@pytest.mark.rom
def test_rom_a_boulder_in_the_way_says_which_push_moves_it(adapter, tmp_path):
    """Luna T46707 (and T46695): "a boulder at (12,17) is in the way; you checked it, and it showed "It's a big
    boulder..."", and the model left the cave, which put the boulder back."""
    o = _resume(adapter, tmp_path, "luna_vr1f_46706")
    assert "Strength: in use on this map" in o.facts_text
    r = _act(adapter, [{"walk_to": [19, 17]}])
    assert r.feedback.startswith("No way to (19,17) was found from here: a boulder at (12,17) is in the way; Strength is "
                                 "in use: standing at (11,17), which a walk_to reaches from here, RIGHT pushes it."), r.feedback
    r = _act(adapter, [{"walk_to": [11, 17]}, {"button": "RIGHT", "count": 1}])
    assert "ushed the boulder from (12,17) to (13,17)" in r.feedback, r.feedback


@pytest.mark.rom
def test_rom_with_strength_not_in_use_the_words_stay_and_the_facts_say_so(adapter, tmp_path):
    """Back from Route 23 (T46709, T46710) the game has cleared FLAG_SYS_USE_STRENGTH."""
    from harness.gen3.facts import STRENGTH_OFF_WORDS
    _resume(adapter, tmp_path, "luna_vr1f_46706")
    _act(adapter, [{"walk_to": [11, 20]}])
    assert "Strength:" not in adapter.observe().facts_text            # no boulder on Route 23
    _act(adapter, [{"walk_to": [5, 28]}])
    facts = adapter.observe().facts_text
    assert facts.count(STRENGTH_OFF_WORDS) == 1 and "Strength: in use" not in facts
    r = _act(adapter, [{"walk_to": [11, 17]}, {"walk_to": [7, 20]}])
    assert "Strength is in use" not in r.feedback


def test_a_part_stood_in_before_says_so():
    """Where no joined ground is remembered: the old words had denied ground the memory holds steps on."""
    from harness.gen3.parts import part_reach_words
    here, there = _block(0, 0, 5, 4), _block(10, 0, 5, 4)
    mp = SimpleNamespace(parts=[SimpleNamespace(tiles=here, word="south part"),
                                SimpleNamespace(tiles=there, word="north part")], part_of=lambda t: 0)
    ex = SimpleNamespace(parts=None, maps={"1.39": SimpleNamespace(stood={(11, 1)})})
    assert part_reach_words(ex, "1.39", mp, (0, 0), 0, 1, None) == \
        "no way you have used reaches the north part now, though you have been there"
    ex.maps["1.39"].stood = {(1, 1)}
    assert part_reach_words(ex, "1.39", mp, (0, 0), 0, 1, None) == "no way you have used reaches the north part"
    assert explore._parts.reach_words("north part", 2) == "the north part is 2 exits away by ways you have used"
