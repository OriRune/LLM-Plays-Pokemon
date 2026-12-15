"""WP7.64: warp pads of one map, Surf in walks and in the parts of a place, go_to's arrival in a place of parts.

From the Dec 8, 2026 evening audit of the Codex games (``runs/20261208-174037_gpt-6.1-terra_resume_full``,
``runs/20261208-183455_gpt-6.1-terra_resume_full`` (terra), ``runs/20261208-173957_gpt-6.2-sol_resume_full`` (sol),
``runs/20261208-174016_gpt-6.2-astra_resume_full`` (astra)), each reproduced through ``act`` on the run's
checkpoint first; the old words are quoted beside each test.

1. A warp pad whose destination is the same map (Silph Co. 3F (29,14) and (32,20), the Saffron City Gym's 30 pads)
   moves the player with no change of map. A walk counted the pad done only on a map change, so it planned again
   from where the pad put the player, stepped on it again and went round to the cap: "Walked 64 of 79 steps toward
   (29,14); one walk goes at most 64 steps." (terra T3662, T3986 to T4069), or "Walked 6 steps toward (18,20),
   then no way on was found from (28,23)" (sol T3358). The pads were never recorded as used, and go_to and the
   parts line knew no way through them.
2. go_to into a place of several parts: the parts a map is seen as from another floor can differ from those seen on
   it (Silph Co.'s doors are set by a script on every load), and "Walked 38 steps and entered Silph Co. - 3F (part
   around (22,12)). No way on to Silph Co. - 3F is known from here." was said 46 times (terra T4033 and on).
3. An elevator's door (``MAP_DYNAMIC``) was "leads to Silph Co. - 3F, used 5 times" and go_to routed through it.
4. Surf: rocks in the water were drawn and told as water (terra T3217 to T3236: "No SURFING here!"); a walk planned
   while surfing went on over the water past a sandbar and replanned five times (sol T3604, T3613: "then the way on
   from (77,6), where you stopped, was blocked"); go_to on foot said nothing of Surf; the parts of a place ignored
   Surf, so go_to on Route 20 named "next through Cinnabar Island", which only Seafoam Islands leads to (sol T3549).
5. "The game moved you to (60,12)." after every Surf start (sol, 10 times), and "the place you just left" on entering
   another part of a map just left (terra T3442, T3646).

Fixtures in ``tests/fixtures/wp764/`` (adapter sidecars keep the milestones, the settle, the battle watch and the
exploration memory; the Silph and Gym ones only the memory of the building): ``terra_silph_3f`` (terra
``turn_004000``: Silph Co. 3F at (30,2)), ``sol_saffron_gym`` (sol ``event_003365_new_part``: the Gym at (28,4), on
the pad from (20,20)), ``sol_route20`` (sol ``event_003601_stall``: Route 20 at (60,9) on foot, by Seafoam's east
mouth, a Goldeen with SURF and the Soul Badge) and ``astra_seafoam_b3f`` (astra ``event_002314_stall``: Seafoam
Islands B3F at (31,16)).
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import Button, Choose, GoTo, Press, WalkTo
from harness.gen3 import actions as A
from harness.gen3.explore import Exit, Explorer, MapMemory
from harness.gen3.parts import MapParts, Part, PartsBook
from harness.gen3.places import PlaceGuide, Resolution

FIX = Path(__file__).resolve().parent / "fixtures" / "wp764"
SILPH = FIX / "terra_silph_3f.state"
GYM = FIX / "sol_saffron_gym.state"
ROUTE20 = FIX / "sol_route20.state"
SEAFOAM = FIX / "astra_seafoam_b3f.state"


# --- without the ROM ---------------------------------------------------------------------------------

def _facts(group=1, num=49, x=0, y=0, part=None, travel=None, badges=(False,) * 8, party=()):
    snap = SimpleNamespace(map_group=group, map_num=num, x=x, y=y, badges=badges)
    ms = SimpleNamespace(mode="overworld", detail="free")
    return SimpleNamespace(snapshot=snap, part=part, data={"travel": travel} if travel else {}, mode="overworld",
                           mode_state=ms, party=list(party))


def test_the_place_just_left_is_told_by_part():
    ex = A.Executor.__new__(A.Executor)
    ex._left, ex._acts, ex._trail = {}, 5, None

    def press(before, after):
        r = SimpleNamespace(before=before, after=after, slide=1, back=False, button=Button.UP)
        ex._mark(r)
        return r.back
    # terra T3646: left Silph Co. 2F from its middle part, back into its north-west part: not "the place you just left"
    assert not press(_facts(1, 48, 28, 2, "middle part"), _facts(1, 49, 28, 2))
    assert not press(_facts(1, 49, 33, 5), _facts(1, 48, 2, 6, "north-west part"))
    # the same part is
    assert press(_facts(1, 48, 2, 6, "north-west part"), _facts(1, 49, 33, 5))


def test_no_game_moved_you_after_the_surf_jump():
    def rec(button, b, a):
        return SimpleNamespace(button=button, before=b, after=a)
    land, water = _facts(3, 38, 60, 11), _facts(3, 38, 60, 12, travel={"way": "surfing"})
    end = water
    # sol T3516: "Answered YES. ... You are surfing now. The game moved you to (56,12)."
    assert A._script_moved_sentence([rec(Button.A, land, water)], end) is None
    # a push-back that is not the jump onto the water is still told
    back = _facts(3, 38, 60, 13)
    assert A._script_moved_sentence([rec(Button.A, land, back)], back) == "The game moved you from (60,11) to (60,13)."


def _mon(*moves):
    return SimpleNamespace(state="ok", moves=[SimpleNamespace(name=m) for m in moves])


def test_surf_needs_the_soul_badge_and_a_member_that_knows_it():
    soul = (True,) * 5 + (False,) * 3
    assert A.surf_usable(_facts(badges=soul, party=[_mon("Tackle"), _mon("Peck", "Surf")]))
    assert not A.surf_usable(_facts(badges=(True,) * 4 + (False,) * 4, party=[_mon("Surf")]))
    assert not A.surf_usable(_facts(badges=soul, party=[_mon("Tackle")]))


def _two_rooms():
    """A map of two parts, west (0) and east (1), joined only by a pad at (2,1) that puts the player on (7,1)."""
    west = frozenset((x, y) for x in range(0, 4) for y in range(0, 3) if (x, y) != (2, 1))
    east = frozenset((x, y) for x in range(6, 10) for y in range(0, 3) if (x, y) != (7, 1))
    mp = MapParts("9.1", 10, 3, (Part(0, west, "west part"), Part(1, east, "east part")),
                  {**{t: 0 for t in west}, **{t: 1 for t in east}})
    book = PartsBook.from_maps({"9.1": mp}, {("9.1", (2, 1)): ("9.1", (7, 1)), ("9.1", (7, 1)): ("9.1", (2, 1))})
    ex = Explorer()
    ex.parts = book
    m = ex.maps["9.1"] = MapMemory("9.1", "Lab", 10, 3)
    m.seen = set(west | east)
    m.exits = {(2, 1): Exit("entrance"), (7, 1): Exit("entrance")}
    return ex, m


def test_a_pad_used_is_recorded_and_joins_the_parts():
    ex, m = _two_rooms()
    ex.update("9.1", "Lab", 2, 0, None, (10, 3), None)
    assert PlaceGuide(ex).reached_parts("9.1")["9.1"] == {0: 0}
    ex.update("9.1", "Lab", 7, 1, None, (10, 3), "down")          # the pad moved the player, no map change
    assert m.exits[(2, 1)].used and m.exits[(2, 1)].leads_key == "9.1"
    assert m.exits[(7, 1)].came_key == "9.1" and m.exits[(7, 1)].uses == 1
    g = PlaceGuide(ex)
    assert g.reached_parts("9.1")["9.1"] == {1: 0, 0: 1}            # back west through the pad arrived on
    links = g.links_of("9.1")
    assert [(link.tiles, link.part, link.dest_part) for link in links] == [(((2, 1),), 0, 1), (((7, 1),), 1, 0)]


def test_arrival_in_a_part_goes_by_the_tile():
    ex, _ = _two_rooms()
    ex._last = ("9.1", 8, 2)
    g = PlaceGuide(ex)
    res = Resolution("x", "9.0", "go", goal="Lab (east part)", goal_keys=frozenset({"9.1"}),
                     goal_nodes=frozenset({("9.1", 1)}), goal_tiles=frozenset({("9.1", 8, 0)}))
    assert g.arrived("9.1", res, (8, 0)) and g.arrived("9.1", res, (8, 1))   # on it, or beside it
    assert not g.arrived("9.1", res, (1, 1))
    whole = Resolution("x", "9.0", "go", goal="Lab", goal_keys=frozenset({"9.1"}),
                       goal_nodes=frozenset({("9.1", None), ("9.1", 0), ("9.1", 1)}))
    assert g.arrived("9.1", whole, (1, 1))         # a whole map meant is reached anywhere on it


# --- with the ROM ------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, path: Path):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.load_checkpoint(path)
    return a


def _pos(a):
    s = a.executor.facts()[0].snapshot
    return s.x, s.y


def _act(a, *items):
    return a.act(list(items), auto_advance_text=True)


def _line(text, start):
    return next(line for line in text.splitlines() if line.startswith(start))


@pytest.mark.rom
def test_rom_a_walk_onto_a_pad_of_this_map_arrives(bridge):
    a = _adapter(bridge, SILPH)
    r = _act(a, WalkTo(29, 14))
    # terra T3662: "Walked 64 of 79 steps toward (29,14); one walk goes at most 64 steps." (paths UURRRDR, then
    # UULLLLLLLUUUUURRRDR four times: each time the pad put the player on (32,20) and the walk went round again)
    assert r.feedback == "Walked 22 steps and stepped onto (29,14), which moved you to (32,20) in this same place."
    walk = r.details["walks"][0]
    assert walk["ended"] == "arrived" and walk["replans"] == 0 and walk["pads"] == [[[29, 14], [32, 20]]]
    assert _pos(a) == (32, 20) and r.stop_event is None
    text = a.observe().explored_reach_text
    # before: "- stairs or entrance (29,14), in the part around (22,12): not used yet; 15 steps ..." for 400 turns
    assert "- stairs or entrance (29,14), in the part around (22,12): leads to (32,20) in this place;" in text
    assert "- stairs or entrance (32,20), in the part around (22,12): you came in here from (29,14) in this place;" in text
    assert "(32,20)" not in (a.target_text or "")
    r = _act(a, Press(Button.UP), Press(Button.DOWN))    # terra T3665: "Moved 1 step down, then moved to (29,14)."
    assert r.feedback == "Moved 1 step up, then stepped onto (32,20), which moved you to (29,14) in this same place."


@pytest.mark.rom
def test_rom_go_to_counts_the_tile_not_the_part_number(bridge):
    a = _adapter(bridge, SILPH)
    r = _act(a, GoTo("Silph Co. - 4F"))
    # before: "Entered Silph Co. - 4F (east part). On the way to Silph Co. - 4F: next through Silph Co. - Elevator."
    assert r.feedback.startswith("Entered Silph Co. - 4F (east part).")
    assert "On the way" not in r.feedback and "No way on" not in r.feedback
    r = _act(a, GoTo("Silph Co. - 3F"))
    # terra T4033: "... entered Silph Co. - 3F (part around (22,12)). No way on to Silph Co. - 3F is known from here."
    assert r.feedback.startswith("Entered Silph Co. - 3F (part around (22,12)). Silph Co. - 3F has other parts: "
                                 "the west part (no way you have used reaches it), the part around (14,13) (no way")


@pytest.mark.rom
def test_rom_the_elevator_door_leads_to_the_floor_chosen_inside(bridge):
    a = _adapter(bridge, SILPH)
    r = _act(a, GoTo("Silph Co. - Elevator"))
    assert "entered Silph Co. - Elevator" in r.feedback
    text = a.observe().explored_reach_text
    # before: "- exit mat (2,5), press DOWN: leads to Silph Co. - 3F, used 5 times" (terra T3926), and go_to went in
    assert "- exit mat (2,5), press DOWN: leads to the floor chosen inside, used " in text
    assert a.executor.places.links_of("1.58") == []
    r = _act(a, GoTo("Silph Co. - 10F"))
    assert r.feedback.startswith("No way to Silph Co. - 10F is known from here")


@pytest.mark.rom
def test_rom_go_to_through_the_gym_pads(bridge):
    a = _adapter(bridge, GYM)
    r = _act(a, WalkTo(28, 7))
    assert r.feedback == "Walked 2 steps and stepped onto (28,7), which moved you to (0,20) in this same place."
    r = _act(a, WalkTo(0, 23))
    assert r.feedback == "Walked 2 steps and stepped onto (0,23), which moved you to (16,7) in this same place."
    text = a.observe().explored_reach_text
    # sol T3383: every other part read "no way you have used reaches" after the pads were walked
    assert "the north-east part is 2 exits away by ways you have used" in _line(text, "This place is")
    r = _act(a, GoTo("Saffron City - Gym (north-east part)"))
    assert r.feedback == ("Walked 1 step and stepped onto (16,7), which moved you to (0,23) in this same place. "
                          "Saffron City - Gym (north-east part) is through the next exit: send the same go_to again "
                          "to go on.")
    r = _act(a, GoTo("Saffron City - Gym (north-east part)"))
    assert r.feedback == "Walked 2 steps and stepped onto (0,20), which moved you to (28,7) in this same place."
    assert _pos(a) == (28, 7)


@pytest.mark.rom
def test_rom_rocks_in_the_water(bridge):
    a = _adapter(bridge, ROUTE20)
    _act(a, WalkTo(55, 9))
    r = _act(a, Press(Button.LEFT))
    # terra T3217: told as water, the model tried Surf on it twice ("No SURFING here!")
    assert r.blocked_note == "Rocks in the water are in the way at (54,9): nobody can swim or walk there."
    a = _adapter(bridge, ROUTE20)
    r = _act(a, Press(Button.DOWN, 3))
    assert r.blocked_note == ("Water is in the way at (60,12): it cannot be walked on. You face it now: press A to "
                              "Surf.")
    _act(a, Press(Button.A))
    r = _act(a, Choose("YES"))
    # sol T3516: "... You are surfing now. The game moved you to (56,12)."
    assert r.feedback.endswith("You are surfing now.") and _pos(a) == (60, 12)
    _act(a, WalkTo(53, 12))
    r = _act(a, Press(Button.LEFT))
    # terra T3225: "Water is in the way ... cannot be walked on" said to a surfer
    assert r.blocked_note == "Rocks in the water are in the way at (52,12): nobody can swim or walk there."


@pytest.mark.rom
def test_rom_a_walk_over_a_sandbar_stops_at_the_shore_and_says_how(bridge):
    a = _adapter(bridge, ROUTE20)
    _act(a, Press(Button.DOWN, 3), Press(Button.A))
    _act(a, Choose("YES"))
    r = _act(a, GoTo("Route 19"))
    # sol T3572: "Walked 32 of 74 steps toward Route 19, then the way on from (77,6), where you stopped, was blocked.
    # You got out of the water and are on foot." (the plan went on over the water past the island: 5 replans)
    assert r.feedback.startswith("Walked 25 steps to (77,6), where the way toward Route 19")
    assert r.feedback.endswith("You got out of the water and are on foot. To go on over the water, face it and "
                               "press A to Surf.")
    walk = r.details["walks"][0]
    assert walk["ended"] == "surf" and walk["surf"] == [78, 6] and walk["replans"] == 0
    _act(a, Press(Button.A))
    r = _act(a, Choose("YES"))
    assert "The game moved you" not in r.feedback
    r = _act(a, GoTo("Route 19"))
    assert r.feedback.startswith("Walked 44 steps and entered Route 19")


@pytest.mark.rom
def test_rom_go_to_on_route_20_goes_through_seafoam(bridge):
    a = _adapter(bridge, ROUTE20)
    r = _act(a, GoTo("Viridian City"))
    # sol T3598: "No way was found from here to the west edge at y=8..17, toward Cinnabar Island on the way to
    # Viridian City: nothing on this map connects it to where you are." (Route 20 was one place, Surf ignored)
    assert r.feedback.startswith("Entered Seafoam Islands - 1F")


@pytest.mark.rom
def test_rom_water_joins_the_parts_of_a_place_when_surf_can_be_used(bridge):
    a = _adapter(bridge, SEAFOAM)
    text = a.observe().explored_reach_text
    # astra T2304 to T2311: B3F was three parts on foot, and go_to its west part went back up through B2F, B1F, 1F and
    # Route 20; a surf from the stairs (31,16) crosses to it
    assert _line(text, "This place is") == ("This place is 2 parts with no walk between them, each named by where it "
                                            "lies; you are in the west part; the east part is 2 exits away by ways you "
                                            "have used.")
    assert "- stairs or entrance (8,14), in the west part: leads to Seafoam Islands - B2F (south part), used 5 times; " \
           "38 steps from here to (9,14)" in text
    r = _act(a, GoTo("Seafoam Islands - B3F (west part)"))
    assert r.feedback == "You are already in Seafoam Islands - B3F (west part)."
