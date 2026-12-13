"""People met (WP7.5): the people part of the exploration memory in ``harness/gen3/explore.py``.

The unit tests drive ``Explorer`` with hand-made tile maps and ``PeopleReading``s. The ``rom``
tests play the real game through ``Gen3Adapter`` only: the two townspeople and Mom in Pallet
Town, Oak, an aide and the last Poké Ball in his lab, a bookshelf and a sign (which mark nobody),
a checkpoint round trip and a resume, and a Viridian Forest trainer who sees the player and comes
over (state ``tests/fixtures/people/near_bug_catcher.state``). Who stood where, and what was
said, was checked by eye against saved frames while writing them.
"""
from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press
from harness.core.memory import estimate_tokens
from harness.gen3.explore import MAX_PEOPLE, Explorer, MapMemory, PeopleReading
from harness.gen3.tilemap import Thing, TileMap

U, D, L, R, A, B = Button.UP, Button.DOWN, Button.LEFT, Button.RIGHT, Button.A, Button.B
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "people"


# --- units (no ROM) ---------------------------------------------------------------------

def window(things, player=(2, 1)):
    return TileMap(map_id=(1, 1), left=0, top=0, rows=(".....", ".....", "....."), player=player,
                   facing="up", under=".", things=tuple(things))


def reading(talking=None, removed=(), scripted=(1, 2, 3, 4, 5, 6, 7, 8, 9), at=None):
    return PeopleReading("1.1", frozenset(scripted), frozenset(removed), talking, at)


def people_line(text):
    return next((line for line in text.splitlines() if line.startswith("People")), None)


def test_seen_talked_and_one_identity_for_a_walker():
    ex = Explorer()
    tm = window([Thing(0, 0, "old man", "person", 1), Thing(4, 2, "girl", "person", 2)])
    assert ex.update("1.1", "Town", 2, 1, tm, (20, 20), None, reading()) == set()
    assert people_line(ex.text("1.1", 2, 1)) == \
        "People seen here (where last seen), nearest first: old man (0,0) not talked to yet; girl (4,2) not talked to yet."
    # a conversation with the girl starts: the first reading that shows it marks her, once
    assert ex.update("1.1", "Town", 2, 1, tm, (20, 20), "right", reading(talking=2)) == {"talked:1.1:2"}
    assert ex.update("1.1", "Town", 2, 1, tm, (20, 20), None, reading(talking=2)) == set()
    ex.update("1.1", "Town", 2, 1, tm, (20, 20), None, reading())
    assert ex.update("1.1", "Town", 2, 1, tm, (20, 20), None, reading(talking=2)) == set()   # again: nothing new
    # the girl walks away: still one person, shown where she was last seen
    moved = window([Thing(0, 0, "old man", "person", 1), Thing(3, 0, "girl", "person", 2)])
    ex.update("1.1", "Town", 2, 1, moved, (20, 20), None, reading())
    assert sorted(ex.maps["1.1"].people) == [1, 2]
    assert people_line(ex.text("1.1", 2, 1)).endswith("girl (3,0) talked to; old man (0,0) not talked to yet.")


def test_no_mark_for_a_conversation_running_when_a_state_was_loaded():
    ex = Explorer()
    tm = window([Thing(0, 0, "old man", "person", 1)])
    assert ex.update("1.1", "Town", 2, 1, tm, (20, 20), None, reading(talking=1)) == set()
    assert "not talked to yet" in ex.text("1.1", 2, 1)
    ex.update("1.1", "Town", 2, 1, tm, (20, 20), None, reading())
    ex.forget_position()                                  # a checkpoint load, mid-conversation
    assert ex.update("1.1", "Town", 2, 1, tm, (20, 20), None, reading(talking=1)) == set()
    ex.update("1.1", "Town", 2, 1, tm, (20, 20), None, reading())
    assert ex.update("1.1", "Town", 2, 1, tm, (20, 20), None, reading(talking=1)) == {"talked:1.1:1"}


def test_unscripted_other_map_and_removed_objects_are_left_out():
    ex = Explorer()
    tm = window([Thing(0, 0, "professor", "person", 3), Thing(1, 0, "item ball", "thing", 5),
                 Thing(2, 0, "item ball", "thing", 6), Thing(3, 0, "boy", "person", -1),
                 Thing(4, 0, "girl (on another level)", "person", 7)])
    ex.update("1.1", "Lab", 2, 1, tm, (20, 20), None, reading(scripted=(5, 6, 7)))
    line = people_line(ex.text("1.1", 2, 1))
    assert line.startswith("People and things seen here")
    assert "item ball (1,0) not checked yet" in line and "girl (4,0) not talked to yet" in line
    assert "professor" not in line and "boy" not in line      # no script; another map's object
    ex.update("1.1", "Lab", 2, 1, tm, (20, 20), None, reading(scripted=(5, 6, 7), removed=(6,)))
    assert people_line(ex.text("1.1", 2, 1)).count("item ball") == 1   # the one taken is gone
    # a trainer who came over from off screen is added from the reading itself
    tokens = ex.update("1.1", "Lab", 2, 1, None, None, None, reading(talking=9, at=(9, 9, "bug catcher", "person")))
    assert tokens == {"talked:1.1:9"} and "bug catcher (9,9) talked to" in ex.text("1.1", 2, 1)


def test_other_places_count_and_bounds():
    ex = Explorer()
    tm = window([Thing(x, 0, f"person{x}", "person", x + 1) for x in range(5)]
                + [Thing(x, 2, f"thing{x}", "thing", x + 6) for x in range(4)])
    ex.update("1.1", "Town", 2, 1, tm, (20, 20), None, reading(scripted=range(1, 10)))
    line = people_line(ex.text("1.1", 2, 1))
    assert line.count(" not ") == MAX_PEOPLE and line.endswith("; and 3 more further away.")
    room = TileMap(map_id=(2, 1), left=0, top=0, rows=("...",), player=(1, 0), facing="up", under=".")
    ex.update("2.1", "Town - House", 1, 0, room, (3, 1), "up", PeopleReading("2.1", frozenset(), frozenset(), None))
    assert ex.text("2.1", 1, 0).endswith("Town (none; 5 people not talked to).")   # things are not counted
    big = Explorer()
    m = big.maps["9.9"] = MapMemory("9.9", "A Very Long Place Name", 100, 100, seen={(0, 0)}, visit=1)
    for i in range(40):
        m.people[i] = type(ex.maps["1.1"].people[1])("small red device", "thing", i, i)
    assert estimate_tokens(people_line(big.text("9.9", 0, 0))) < 100


def test_saved_and_merged_and_old_memories_load():
    ex = Explorer()
    tm = window([Thing(0, 0, "old man", "person", 1), Thing(4, 2, "girl", "person", 2)])
    ex.update("1.1", "Town", 2, 1, tm, (20, 20), None, reading())
    ex.update("1.1", "Town", 2, 1, tm, (20, 20), None, reading(talking=1))
    saved = json.loads(json.dumps(ex.to_json()))
    fresh = Explorer()
    fresh.merge_json(saved)
    assert fresh.text("1.1", 2, 1) == ex.text("1.1", 2, 1)
    # a talk that happened only in the live memory is kept when the saved one is merged in
    live = Explorer()
    live.merge_json(saved)
    live.maps["1.1"].people[2].talked = True
    live.merge_json(saved)
    assert live.maps["1.1"].people[2].talked and live.maps["1.1"].people[1].talked
    # a memory from before WP7.5 (no "people") loads with nobody in it
    for m in saved["maps"].values():
        del m["people"]
    old = Explorer()
    old.merge_json(saved)
    assert old.maps["1.1"].people == {} and "People" not in old.text("1.1", 2, 1)


# --- the real game ----------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _act(adapter, *presses, auto=True):
    adapter.act([Press(b, n) for b, n in presses], auto_advance_text=auto)
    return adapter.observe()


def _talked(o):
    return sorted(t for t in o.novelty if t.startswith("talked:"))


@pytest.mark.rom
def test_pallet_town_townspeople_sign_and_mom(bridge, tmp_path):
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.scenarios import find_scenario
    adapter = Gen3Adapter(bridge)
    adapter.start(find_scenario("S2"), 0)
    assert people_line(adapter.observe().explored_text) is None        # nobody on screen yet
    _act(adapter, (R, 5), (D, 6))
    o = _act(adapter, (D, 3), (R, 1))
    assert (o.facts["x"], o.facts["y"]) == (12, 17) and "fat man (13,17)" in o.map_text
    assert people_line(o.explored_text) == ("People seen here (where last seen), nearest first: "
                                            "fat man (13,17) not talked to yet; woman (5,15) not talked to yet.")
    o = _act(adapter, (R, 1))                                           # bumping into him is not talking
    assert "fat man (13,17) not talked to yet" in o.explored_text and _talked(o) == []
    o = _act(adapter, (A, 1), auto=False)
    assert o.dialog_text == "Technology is incredible!"
    # WP7.12: what he said is kept with him, in the explored text and in the text map's "On screen"
    assert 'fat man (13,17) talked to, said "Technology is incredible!"; woman (5,15) not talked to yet' \
        in o.explored_text
    assert '1 woman (5,15) not talked to yet, 2 fat man (13,17) (wanders around) said "Technology is incredible!", ' \
        in adapter.last_map_memory_text                                 # WP7.13: in the memory's map only
    assert "said" not in o.map_text and "1 woman (5,15), 2 fat man (13,17) (wanders around), " in o.map_text
    assert _talked(o) == ["talked:3.0:2"]
    o = _act(adapter, (A, 1))
    o = _act(adapter, (A, 1))                                           # the same man again: nothing new
    assert o.dialog_text is None and _talked(o) == []
    # The sign by the lab opens when walked into; A at it again marks nobody.
    o = _act(adapter, (D, 1), (R, 4), (U, 1), auto=False)
    assert o.dialog_text == "OAK POKéMON RESEARCH LAB"
    o = _act(adapter, (A, 1))
    o = _act(adapter, (A, 1), auto=False)
    assert o.dialog_text == "OAK POKéMON RESEARCH LAB" and _talked(o) == []
    o = _act(adapter, (A, 1))
    assert '\nSigns read here, nearest first: (16,16) "OAK POKéMON RESEARCH LAB".\n' in o.explored_text   # WP7.9
    # The fat man has wandered off meanwhile: one person, shown where he was seen last.
    people = adapter.explorer.maps["3.0"].people
    fx, fy = people[2].x, people[2].y
    assert sorted(people) == [1, 2] and (fx, fy) != (13, 17) and f"fat man ({fx},{fy})" in o.map_text
    assert f"fat man ({fx},{fy}) talked to" in people_line(o.explored_text)
    assert "woman (5,15) not talked to yet" in people_line(o.explored_text)
    print(f"the fat man walked to ({fx},{fy})")
    if os.environ.get("PEOPLE_FRAMES"):
        adapter.bridge.frame().save(Path(os.environ["PEOPLE_FRAMES"]) / "fat_man_moved.png")

    # Checkpoint round trip; resume with and without the memory.
    cp = tmp_path / "cp.state"
    adapter.save_checkpoint(cp)
    sidecar = json.loads((tmp_path / "cp.state.adapter.json").read_text())
    woman, man = sidecar["exploration"]["maps"]["3.0"]["people"]
    assert woman == [1, "woman", "person", 5, 15, False, False, False, 0, 0, None, None, None, False, None, None, None]
    # WP7.12: talks, how many in a row said the same, a digest of it, the first box, no speaker label
    assert man[:10] == [2, "fat man", "person", fx, fy, True, False, False, 2, 2] and man[11:15] == \
        ["Technology is incredible!", None, False, None]       # WP7.44: not a trainer, no name
    assert isinstance(man[15], int) and man[16] is None        # WP7.74: the act of the last talk, no label
    assert sidecar["exploration"]["maps"]["3.0"]["signs"] == [[16, 16, "OAK POKéMON RESEARCH LAB"]]
    text_now = adapter.observe().explored_text
    fresh = Gen3Adapter(bridge)
    fresh.load_checkpoint(cp)
    assert fresh.observe().explored_text == text_now
    fresh = Gen3Adapter(bridge)
    fresh.resume(cp)
    assert fresh.observe().explored_text == text_now
    fresh = Gen3Adapter(bridge)
    fresh.resume(cp, keep_memory=False)
    assert f"fat man ({fx},{fy}) not talked to yet" in fresh.observe().explored_text   # seen anew, not talked to
    assert fresh.explorer.maps["3.0"].people[2].talked is False
    # A sidecar from before WP7.5 (no people in the memory) still loads and resumes.
    for m in sidecar["exploration"]["maps"].values():
        del m["people"]
    (tmp_path / "cp.state.adapter.json").write_text(json.dumps(sidecar))
    fresh = Gen3Adapter(bridge)
    fresh.resume(cp)
    o = fresh.observe()
    assert o.location == "Pallet Town" and f"fat man ({fx},{fy}) not talked to yet" in o.explored_text

    # Mom, in the house: not talked to, bumped into, talked to; then counted from outside.
    adapter.start(find_scenario("S2"), 0)
    o = _act(adapter, (U, 1))
    o = _act(adapter, (R, 4), (U, 3))
    assert (o.facts["x"], o.facts["y"]) == (8, 5) and people_line(o.explored_text).endswith("woman (8,4) not talked to yet.")
    o = _act(adapter, (D, 3), (L, 4), (D, 1))
    assert o.location == "Pallet Town" and "your house 1F (stairs (10,2), press RIGHT; 1 person not talked to)" in o.explored_text
    _act(adapter, (U, 1))
    o = _act(adapter, (R, 4), (U, 3))
    o = _act(adapter, (U, 1))
    assert _talked(o) == [] and "woman (8,4) not talked to yet" in o.explored_text
    o = _act(adapter, (A, 1), auto=False)
    assert o.dialog_text.startswith("MOM:") and _talked(o) == ["talked:4.0:1"]
    # WP7.12: the label the game printed ("MOM:") goes next to the sprite's word; the box's start is kept
    assert 'woman "MOM" (8,4) talked to, said "…Right. All boys leave home someday."' in o.explored_text
    o = _act(adapter, (A, 1))
    o = _act(adapter, (D, 3), (L, 4), (D, 1))
    assert "your house 1F (stairs (10,2), press RIGHT)." in o.explored_text


@pytest.mark.rom
def test_oaks_lab_aide_oak_and_the_last_ball(bridge):
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.scenarios import find_scenario
    adapter = Gen3Adapter(bridge)
    adapter.start(find_scenario("S3"), 0)          # the rival has taken his ball: one is left
    o = adapter.observe()
    assert people_line(o.explored_text).count("item ball") == 1
    adapter.start(find_scenario("S4"), 0)
    o = adapter.observe()
    assert people_line(o.explored_text) == (
        "People and things seen here (where last seen), nearest first: item ball (8,4) not checked yet; "
        "professor (6,3) not talked to yet; worker (2,9) not talked to yet; scientist (11,10) not talked to yet; "
        "scientist (3,11) not talked to yet.")
    # A bookshelf (a wall read with A) marks nobody.
    _act(adapter, (R, 1))
    o = _act(adapter, (A, 1), auto=False)
    assert o.dialog_text == "It's crammed full of POKéMON\nbooks." and _talked(o) == []
    o = _act(adapter, (A, 1))
    assert "talked to;" not in o.explored_text and " checked;" not in o.explored_text
    o = _act(adapter, (D, 2), (R, 3))
    assert (o.facts["x"], o.facts["y"]) == (10, 10)
    o = _act(adapter, (A, 1), auto=False)
    assert o.dialog_text == "I study POKéMON as PROF. OAK's\nAIDE." and _talked(o) == ["talked:4.3:3"]
    assert "scientist (11,10) talked to" in o.explored_text and "scientist (3,11) not talked to yet" in o.explored_text
    _act(adapter, (A, 1))
    _act(adapter, (L, 3), (U, 7))
    o = _act(adapter, (L, 1))
    assert (o.facts["x"], o.facts["y"]) == (7, 3) and "professor (6,3) not talked to yet" in o.explored_text
    o = _act(adapter, (A, 1), auto=False)
    assert o.dialog_text.startswith("OAK:") and _talked(o) == ["talked:4.3:4"]
    _act(adapter, (A, 1))
    o = _act(adapter, (D, 1), (R, 1))
    assert (o.facts["x"], o.facts["y"]) == (7, 4)
    o = _act(adapter, (A, 1), auto=False)
    assert o.dialog_text == "That's PROF. OAK's last POKéMON." and _talked(o) == ["talked:4.3:5"]
    o = _act(adapter, (B, 1))
    line = people_line(o.explored_text)
    assert 'item ball (8,4) checked, showed "That\'s PROF. OAK\'s last POKéMON."' in line
    assert 'professor "OAK" (6,3) talked to, said "' in line                      # the label the game printed
    assert "worker (2,9) not talked to yet" in line


@pytest.mark.rom
def test_a_trainer_who_comes_over_counts(bridge):
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.scenarios import find_scenario
    adapter = Gen3Adapter(bridge)
    adapter.start(dataclasses.replace(find_scenario("S5"), state_path=FIXTURES / "near_bug_catcher.state"), 0)
    o = adapter.observe()
    assert o.location == "Viridian Forest" and (o.facts["x"], o.facts["y"]) == (42, 46)
    # WP7.44: a trainer not battled yet is not called one
    assert people_line(o.explored_text).endswith("bug catcher (47,45) not talked to yet.")
    o = _act(adapter, (U, 1), auto=False)              # into his sight: he sees the player and walks over
    # (WP2.14: the press now settles at his speech, after the walk, not part way by the quiet rule)
    assert _talked(o) == ["talked:1.0:3"]
    assert 'bug catcher (43,45) talked to, said "Hey! You have POKéMON! Come on!"' in o.explored_text  # no battle yet
    for _ in range(60):                                # his words, the battle, his words after it
        if o.mode == "overworld" and o.dialog_text is None:
            break
        o = _act(adapter, (A, 1))
    assert o.location == "Viridian Forest" and o.mode == "overworld"
    # He walked over; he is beaten now (his trainer flag, WP7.9), and the game agrees: A at him
    # gives his words after the battle and no battle.
    # WP7.12 the quote; WP7.44 the name the battle gave him, and his state beside the quote on the map
    assert people_line(o.explored_text).endswith(
        'BUG CATCHER RICK (bug catcher) (43,45) trainer, already beaten, said "Hey! You have POKéMON! Come on!".')
    assert ('1 BUG CATCHER RICK (bug catcher) (43,45) trainer, already beaten, said "Hey! You have POKéMON! Come on!"'
            in adapter.last_map_memory_text)
    o = _act(adapter, (R, 1))                          # turn to him (he stands in the way)
    assert o.facts["facing"] == "right" and (o.facts["x"], o.facts["y"]) == (42, 45)
    o = _act(adapter, (A, 1), auto=False)
    assert o.mode != "battle" and o.dialog_text.startswith("Ssh! You'll scare the bugs away."), (o.mode, o.dialog_text)
    assert adapter.explorer.untried_text("1.0", 42, 45) is not None and "bug catcher" not in adapter.explorer.untried_text("1.0", 42, 45)
