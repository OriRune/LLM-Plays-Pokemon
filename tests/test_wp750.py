"""WP7.50: four faults found in Qwen 4 35B's long game of Dec 5, 2026
(``runs/20261205-023304_Qwen4-35B-A3B-UD-Q4_K_M_resume_full``, played on b94ce1c), each reproduced through
``act`` and ``observe`` on the run's saves first (the logged turns replayed the same).

1. "Elsewhere" and "Other places" counted other places' things no walk reaches: "in Route 2 (north part)
   (through 2 exits): 1 exit not tried, 1 sign not read" (Diglett's Cave and its sign, behind a Cut tree),
   "Route 2 (south part): 2 things not checked" (item balls behind trees), "Viridian City (...; 1 person not
   talked to)" (the fat man behind a small tree), "Pewter City (door (25,4))" (behind a Cut tree), "Viridian
   Forest: the south not seen" (no walk shows it). The model went back for them for about 90 turns. Now what
   no walk of the latest visit there reached is left out (``Explorer._reach_of``); a place of several parts
   keeps each part's reach from the latest visit to it (``MapMemory.reach_earlier``).
2. Up the stairs of Viridian City's Pokémon Center 2F the player is on level 4 and the floor on level 3: the
   text map drew the floor blocked ("y4: blocked x0-9") and the receptionists "(on another level)", although
   one step onto the elevation-0 tiles beside the stairs opens it all (``tilemap._levels_reached``).
3. At the locked Viridian Gym door the script walked the player from (36,11) back to (36,13) and nothing said
   so (T4315 and 8 more): "The game moved you to (36,13)." (``actions._script_moved_sentence``).
4. "Answered YES. The text was advanced for you (3 boxes), and you can move again." at the nurse (T4460), and
   the model held that healing does not restore PP: "Your party is fully healed: HP and PP are full and no
   status conditions are left." (``actions._healed_sentence``).

Without the ROM: the rules on made-up memories and readings. With the ROM (``rom``): the run's saves in
``tests/fixtures/wp750/`` (turn 4314 and 4459 made by replaying the logged turns from the turn-4300 and
turn-4450 checkpoints on the original code, every feedback the same; turn 5167 is the run's last save).
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import Button, WalkAround
from harness.core.reply import action_from_json
from harness.gen3.actions import HEALED, _healed_sentence, _script_moved_sentence
from harness.gen3.explore import Exit, Explorer, MapMemory, Person, _left_to_try, _Past
from harness.gen3.party import MoveSlot
from tests.test_parts import _memory as _cave_memory
from tests.test_wp739 import wp739_old_words

FIX = Path(__file__).resolve().parent / "fixtures" / "wp750"


# --- 1. what no walk reached in another place --------------------------------------------------------

def _route() -> MapMemory:
    """A route of 20 x 20 seen whole: a door (5,2) and an item ball (5,10) behind trees, a man (10,10) and
    a nurse (15,3) behind a counter at (15,4), a sign (12,12)."""
    m = MapMemory("3.20", "Route 2", 20, 20)
    m.seen = {(x, y) for x in range(20) for y in range(20)}
    m.edges = {"up", "down", "left", "right"}
    m.exits[(5, 2)] = Exit("door")
    m.people[1] = Person("item ball", "thing", 5, 10)
    m.people[2] = Person("man", "person", 10, 10)
    m.people[3] = Person("nurse", "person", 15, 3)
    m.sign_tiles[(12, 12)] = 7
    return m


def test_another_places_things_no_walk_reached_are_left_out():
    m = _route()
    every = ["1 exit not tried", "2 people not talked to", "1 thing not checked", "the sign at (12,12) not read"]
    assert _left_to_try(m, _Past(set(), set())) == every                       # nothing known: as before
    reach = {(10, 11), (15, 5), (12, 13)}       # below the man, across the counter from the nurse, below the sign
    assert _left_to_try(m, _Past(set(), set(), reach)) == ["2 people not talked to", "the sign at (12,12) not read"]
    assert _left_to_try(m, _Past(set(), set(), reach | {(5, 3), (4, 10)})) == every
    # a sign is read from beside it only, never across
    assert _left_to_try(m, _Past(set(), set(), {(10, 11), (12, 14)})) == ["1 person not talked to"]


def test_a_side_no_reached_tile_brings_into_view_is_not_offered():
    m = MapMemory("1.9", "Viridian Forest", 40, 60)
    m.seen = {(x, y) for x in range(40) for y in range(30)}
    m.edges = {"up", "left", "right"}
    assert _left_to_try(m, _Past(set(), set())) == ["the south not seen"]
    near_top = {(x, y) for x in range(40) for y in range(10)}
    assert _left_to_try(m, _Past(set(), set(), near_top)) == []
    assert _left_to_try(m, _Past(set(), set(), near_top | {(20, 55)})) == ["the south not seen"]


def test_a_place_of_parts_keeps_each_parts_reach_from_the_latest_visit_to_it():
    ex = _cave_memory()
    cave = ex.maps["1.3"]
    north = {(x, y) for x in range(1, 13) for y in range(1, 4)}
    middle = {(x, y) for x in range(1, 13) for y in range(5, 8)}
    cave.visit = 2
    ex._keep_other_parts(cave, north)                  # what target() does with the first reading of a visit
    cave.reach, cave.reach_visit = set(north), 2
    assert cave.reach_earlier == set()
    cave.visit = 3                                     # back later, into the middle part only
    ex._keep_other_parts(cave, middle)
    cave.reach, cave.reach_visit = set(middle), 3
    assert cave.reach_earlier == north                 # the north part's walks are kept
    assert ex._reach_of(cave, 0) == north | middle and ex._reach_of(cave, 2) is None   # the south: never walked
    cave.visit = 4                                     # and into the north part again
    ex._keep_other_parts(cave, {(2, 2)})
    cave.reach, cave.reach_visit = {(2, 2)}, 4
    assert cave.reach_earlier == middle                # the north part's old walks are replaced
    saved = MapMemory.from_json("1.3", cave.to_json())
    assert saved.reach_earlier == middle and saved.reach == {(2, 2)}
    old = cave.to_json()
    del old["reach_earlier"]                           # a memory saved before WP7.50
    assert MapMemory.from_json("1.3", old).reach_earlier == set()


def test_a_place_of_one_part_keeps_nothing_earlier():
    ex = Explorer()
    m = ex.maps["3.20"] = _route()
    m.reach, m.reach_visit, m.visit = {(1, 1)}, 1, 2
    ex._keep_other_parts(m, {(2, 2)})
    assert m.reach_earlier == set() and ex._reach_of(m, None) == {(1, 1)}
    assert ex._reach_of(MapMemory("3.21", "Route 3", 9, 9), None) is None


# --- 3. a script that moved the player -------------------------------------------------------------

def _at(x, y, map_id=(3, 1), mode="overworld", party=()):
    return SimpleNamespace(snapshot=SimpleNamespace(map_group=map_id[0], map_num=map_id[1], x=x, y=y),
                           mode=mode, party=list(party))


def _rec(button, before, after):
    return SimpleNamespace(button=button, before=before, after=after)


def test_the_game_moving_the_player_after_the_last_move_is_told():
    walked = _rec(Button.UP, _at(36, 12), _at(36, 11))         # the walk's last step, into the door's script
    closed = _rec(Button.A, _at(36, 11), _at(36, 13))          # auto-advance closes the text; the script walks
    assert _script_moved_sentence([walked, closed], _at(36, 13)) == "The game moved you from (36,11) to (36,13)."
    assert _script_moved_sentence([walked], _at(36, 11)) is None
    # the model's own move after it: the feedback tells that move
    down = _rec(Button.DOWN, _at(36, 13), _at(36, 14))
    assert _script_moved_sentence([walked, closed, down], _at(36, 14)) is None
    # moved and back where it began, another map, a battle
    back = _rec(Button.A, _at(36, 13), _at(36, 11))
    assert _script_moved_sentence([walked, closed, back], _at(36, 11)) is None
    away = _rec(Button.A, _at(36, 11), _at(5, 5, (4, 1)))
    assert _script_moved_sentence([walked, away], _at(5, 5, (4, 1))) is None
    assert _script_moved_sentence([walked, closed], _at(36, 13, mode="battle")) is None


# --- 4. a heal -----------------------------------------------------------------------------------

def _mon(pid, hp=92, pp=(23, 0), status=0, max_pp=(35, 25)):
    return SimpleNamespace(personality=pid, usable=True, hp=hp, max_hp=92, status=status,
                           moves=tuple(MoveSlot(i + 1, f"M{i}", p, mp) for i, (p, mp) in enumerate(zip(pp, max_pp))))


FULL = dict(pp=(35, 25))


def test_a_party_brought_to_full_hp_pp_and_status_is_told_healed():
    start, end = _at(7, 4, party=[_mon(1)]), _at(7, 4, party=[_mon(1, **FULL)])   # T4460: HP full, Water Gun 0/25
    assert _healed_sentence([], start, end) == HEALED
    hurt = _at(7, 4, party=[_mon(1, hp=40, **FULL), _mon(2, status=0x40, **FULL)])
    healed = _at(7, 4, party=[_mon(1, **FULL), _mon(2, **FULL)])
    assert _healed_sentence([], hurt, healed) == HEALED
    # a Potion that tops up the only thing missing leaves the party fully healed too
    assert _healed_sentence([], _at(1, 1, party=[_mon(1, hp=80, **FULL)]), _at(1, 1, party=[_mon(1, **FULL)])) == HEALED


def test_no_heal_is_told_unless_it_went_from_short_to_full():
    full = _at(7, 4, party=[_mon(1, **FULL)])
    assert _healed_sentence([], full, full) is None                                 # nothing was missing
    assert _healed_sentence([], _at(7, 4, party=[_mon(1)]), _at(7, 4, party=[_mon(1, pp=(35, 24))])) is None
    assert _healed_sentence([], _at(7, 4, party=[_mon(1)]), _at(7, 4, mode="battle", party=[_mon(1, **FULL)])) is None
    joined = _at(7, 4, party=[_mon(1, **FULL), _mon(2, **FULL)])                     # a member joined: not a heal
    assert _healed_sentence([], _at(7, 4, party=[_mon(1)]), joined) is None
    unknown = _at(7, 4, party=[_mon(1, pp=(35, 25), max_pp=(35, None))])
    assert _healed_sentence([], _at(7, 4, party=[_mon(1)]), unknown) is None
    # a white-out: _after_wipe speaks of it
    fainted = _at(9, 9, party=[_mon(1, hp=0)])
    assert _healed_sentence([_rec(Button.A, fainted, full)], fainted, full) is None


def test_the_old_words_drop_the_new_sentences():
    new = ("Walked 50 steps to (36,11), then a dialog opened. The text was advanced for you (1 box), and you can "
           "move again. The game moved you from (36,11) to (36,13). A message appeared after the walk_to, so the action you sent "
           "after it was not run.")
    assert wp739_old_words(new) == ("Walked 50 steps to (36,11), then a dialog opened. The text was advanced for "
                                    "you (1 box), and you can move again.")
    assert wp739_old_words("Answered YES. The text was advanced for you (3 boxes), and you can move again. "
                           + HEALED) == "Answered YES. The text was advanced for you (3 boxes), and you can move again."


# --- On the real game -----------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True, choice_types=False)


def _resume(adapter, name):
    adapter.resume(FIX / f"{name}.state")
    return adapter.observe()


def _act(adapter, actions):
    return adapter.act([action_from_json(x, "actions") for x in actions], auto_advance_text=True,
                       walk_around=WalkAround(2.0, 4))


def _where(adapter):
    s = adapter.executor.facts()[0].snapshot
    return s.x, s.y


@pytest.mark.rom
def test_rom_other_places_leave_out_what_no_walk_reached(adapter):
    o = _resume(adapter, "qwen4_turn4314")
    # before: "Route 2 (north part: stairs or entrance (17,11)); ..." (Diglett's Cave, behind the Cut tree)
    # Since WP7.55 Route 2's Cut trees split it: the cave's entrance is in a part of its own, which no way reaches.
    assert ("Route 2 (north-west part: none); Route 2 (north-east part: stairs or entrance (17,11); not reached by "
            "any way you have used); Route 2 (south-east part: none; not reached by any way you have used); Route 2 "
            "(south-west part: none)") in o.explored_reach_text
    _act(adapter, [{"walk_to": [19, 0]}, {"button": "UP", "count": 1}])
    o = adapter.observe()
    assert o.location == "Route 2"
    # before: "Viridian City (door (36,10); 1 person not talked to)" and "Elsewhere, nearest first: in Viridian
    # City (through 1 exit): 1 exit not tried, 1 person not talked to, 1 sign not read; in Viridian Forest
    # (through 2 exits): the south not seen; ..." (the fat man behind a small tree; the forest's south, which
    # its own text says no walk shows)
    assert "Viridian City (door (36,10)); " in o.explored_reach_text
    assert "in Viridian City (through 1 exit): 1 exit not tried, the sign at (34,19) not read;" in o.untried_reach_text
    assert "Viridian Forest" not in o.untried_reach_text
    route2 = adapter.explorer.maps["3.20"]
    assert route2.reach_earlier and route2.reach          # the north part's walks kept beside the south part's


@pytest.mark.rom
def test_rom_pokemon_center_2f_floor_is_open_from_the_stairs(adapter):
    _resume(adapter, "qwen4_turn5167")
    r = _act(adapter, [{"button": "LEFT", "count": 1}])
    assert r.feedback.startswith("Pressed LEFT: entered Viridian City - Pokémon Center 2F.")
    o = adapter.observe()
    assert _where(adapter) == (2, 6)
    # before: "y4: blocked x0-9", "y5: blocked x0-1; open x2; blocked x3-9", "receptionist (on another level)"
    assert "y4: open x0-9" in o.map_text and "y5: open x0-9" in o.map_text
    assert "y6: blocked x0; stairs or entrance x1; you x2; open x3-9" in o.map_text
    assert "on another level" not in o.map_text
    assert "Next to you: up (2,5) open, down (2,7) open, left (1,6) stairs or entrance, right (3,6) open" in o.map_text
    assert "door (5,1), door (9,1)" in o.map_text     # behind the counter: drawn, and no way there (true)
    # one step onto the elevation-0 tile: the same floor, as it always was from there
    _act(adapter, [{"button": "RIGHT", "count": 1}])
    assert "y4: open x0-10" in adapter.observe().map_text


@pytest.mark.rom
def test_rom_the_gym_doors_script_moving_the_player_back_is_told(adapter):
    _resume(adapter, "qwen4_turn4314")
    r = _act(adapter, [{"walk_to": [36, 11]}, {"button": "UP", "count": 1}])
    # logged (T4315): "Walked 50 steps to (36,11), then a dialog opened. The text was advanced for you (1 box),
    # and you can move again. A message appeared after the walk_to, so the action you sent after it was not run."
    assert r.feedback == ("Walked 50 steps to (36,11), then a dialog opened. The text was advanced for you (1 box), "
                          "and you can move again. The game moved you from (36,11) to (36,13). A message appeared after the "
                          "walk_to, so the action you sent after it was not run.")
    assert _where(adapter) == (36, 13)
    r = _act(adapter, [{"button": "LEFT", "count": 1}])          # the player's own move: nothing more said
    assert "The game moved you" not in r.feedback


@pytest.mark.rom
def test_rom_the_nurses_heal_is_told(adapter):
    _resume(adapter, "qwen4_turn4459")
    r = _act(adapter, [{"choose": "YES"}])
    # logged (T4460): "Answered YES. The text was advanced for you (3 boxes), and you can move again."
    assert r.feedback == ("Answered YES. The text was advanced for you (3 boxes), and you can move again. " + HEALED)
    party = adapter.executor.facts()[0].party
    assert all(m.hp == m.max_hp and all(s.pp == s.max_pp for s in m.moves) for m in party if m.usable)
    r = _act(adapter, [{"walk_to": [7, 8]}])                    # already full: not said again
    assert HEALED not in r.feedback
