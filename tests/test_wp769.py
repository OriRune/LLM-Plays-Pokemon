"""WP7.69: two faults of walking around (``walk_around``) found in the GPT-6 Luna games of Dec 9 to 10, 2026
(``runs/20261209-195004_gpt-6-luna_resume_full`` and ``runs/20261210-085814_gpt-6-luna_resume_full``), each
reproduced through ``act`` from the run's checkpoints first (every replayed turn gave its logged feedback).

1. A boulder walked around. On Victory Road 1F, RIGHT into a boulder that could not move (something past it) read
   "turned right but could not move from (11,19) into (12,19), then you were walked around it to (12,17) in 3
   steps", and the model took (12,17) for where the boulder went (T22249); DOWN x2 against a boulder with Strength
   not in use was turned into a walk to its other side (T23146). Now a press blocked by a boulder is never walked
   around (refusal ``boulder``), and the note says why it stayed: the text map's "Strength is on, but ... (13,19)
   past it is not free", or "Strength is not in use here" (``FLAG_SYS_USE_STRENGTH`` clear).
2. A surfer's way around through the tile that blocked it. On Route 21 DOWN x10 was blocked at (11,7) by a
   fisherman on the sandbar (11,8), level 3, which the planner took for "on another level" while the game refuses
   a landing onto anyone on level 0 or 3 (``CanStopSurfing``); the way around planned DDD through (11,8) five
   times and was told "you were walked around it toward (11,10): 0 of 3 steps" (T19401). At Cape Brink UP was
   pushed back by a waterfall (``ForcedMovement_PushedSouthByCurrent``) that the planner took for open water, and
   the way around went "0 of 5 steps" (T21211). Now ``Terrain.step_blocked_by_body`` counts a landing, the player's
   terrain closes waterfalls, every way around keeps off the tile its blocked press failed to enter, any walk
   closes a tile a step of it failed to enter with nobody there to explain it, and a way around that took no step
   is not told as "walked around it".

Fixtures (``tests/fixtures/wp769/``, each adapter sidecar without ``transcript``, ``clues``, ``events``, ``learned``
and ``exploration``), saved before acting on the turn named, by replaying each turn's logged ``actions`` through
``act`` (auto-advance and walk_around on) from the checkpoint named: ``luna_route21_19401`` (the 19:50 run's
``turn_019400`` as it is), ``luna_capebrink_21211`` (the 08:58 run's ``turn_021200``, turns 21201 to 21210),
``luna_vroad_22249`` (``turn_022200``, 22201 to 22248) and ``luna_vroad_23146`` (``turn_023100``, 23101 to 23145).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkAround, WalkTo
from harness.gen3 import pathfind
from harness.gen3.actions import DetourRun, _detour_phrase
from harness.gen3.pathfind import Body, distances, plan
from tests.test_pathfind import TextTerrain

FIX = Path(__file__).resolve().parent / "fixtures" / "wp769"


# --- without the emulator -------------------------------------------------------------------------

class SurfTerrain(TextTerrain):
    """A surfer's map: level 1 water, level 3 land a surfer may land on (``CanStopSurfing``)."""

    surfing = True

    def tile(self, x, y, elevation):
        c = self._char(x, y)
        level = self.elevation(x, y)
        if c in ".," and elevation != 0 and level not in (0, 15) and level != elevation \
                and not (elevation == 1 and level == 3):
            return "#", None
        return c, None


def _shore(fisher=True):
    # water (1) on the left and top; a sandbar (3) at x 2..3 of rows 2..3; the fisherman on (2,2), level 3
    bodies = (Body((2, 2), (2, 2), 3),) if fisher else ()
    return SurfTerrain(["..@.",
                        "....",
                        "....",
                        "...."],
                       levels=["1111",
                               "1111",
                               "1133",
                               "1133"], bodies=bodies)


def test_a_surfer_does_not_land_where_someone_stands_on_the_shore():
    t = _shore()
    assert t.lands(2, 2, 1) and not t.lands(1, 2, 1) and not t.lands(2, 2, 3)
    assert t.step_blocked_by_body(2, 2, 1)          # level 3 against the surfer's 1: still in the way
    assert not t.blocked_by_body(2, 2, 1)           # DoesObjectCollideWithObjectAt alone would let it through
    r = plan(t, (2, 0), 1, (2, 3))
    assert r is not None and (2, 2) not in [s.to for s in r.steps]
    assert len(r.steps) == 5
    d = distances(t, (2, 0), 1)
    assert (2, 2, 3) not in d and d[(2, 3, 3)] == len(r.steps)
    free = _shore(fisher=False)
    assert "".join(s.direction[0].upper() for s in plan(free, (2, 0), 1, (2, 3)).steps) == "DDD"


def test_a_body_on_level_zero_also_keeps_a_surfer_off_the_shore():
    t = _shore(fisher=False)
    t.bodies = (Body((2, 2), (2, 2), 0),)
    assert t.step_blocked_by_body(2, 2, 1)


def test_a_way_around_that_took_no_step_is_not_told_as_walked_around():
    d = DetourRun(0, 0, (11, 10), ended="blocked", steps=0, planned=3, end=(11, 7))
    assert _detour_phrase(d) == ("a way around it toward (11,10) was tried, but its first step was blocked too, "
                                 "so you are still at (11,7)")
    d = DetourRun(0, 0, (11, 10), ended="blocked", steps=2, planned=3, end=(11, 9))
    assert _detour_phrase(d).startswith("you were walked around it toward (11,10): 2 of 3 steps")
    d = DetourRun(0, 0, (11, 10), ended="no_way", steps=0, planned=3, end=(11, 7))
    assert _detour_phrase(d) == "a way around it toward (11,10) was tried, but no step of it could be taken from (11,7)"


# --- through act ------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, name: str):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.load_checkpoint(FIX / f"{name}.state")
    a.observe()
    return a


def _act(a, presses):
    return a.act([Press(Button[b], n) for b, n in presses], auto_advance_text=True, walk_around=WalkAround())


@pytest.mark.rom
def test_rom_a_boulder_that_cannot_be_pushed_is_not_walked_around(bridge):
    a = _adapter(bridge, "luna_vroad_22249")
    r = _act(a, [("UP", 1), ("RIGHT", 1), ("UP", 2)])           # turn 22249 as the run sent it
    # was "..., then you were walked around it to (12,17) in 3 steps."
    assert r.feedback == ("Moved 1 step up, then turned right but could not move from (11,19) into (12,19). "
                          "RIGHT was blocked, so the action you sent after it was not run.")
    assert r.blocked_note == ("A boulder is in the way at (12,19): Strength is on, but it cannot be pushed right "
                              "from here, because (13,19) past it is not free.")
    assert not any(isinstance(e, WalkTo) for e in r.executed)
    assert [d["refusal"] for d in r.details["detours"]] == ["boulder"]
    assert "Position: x=11, y=19, facing right" in a.observe().facts_text


@pytest.mark.rom
def test_rom_a_boulder_without_strength_is_not_walked_around_and_the_note_says_why(bridge):
    a = _adapter(bridge, "luna_vroad_23146")
    r = _act(a, [("DOWN", 2)])                                   # turn 23146
    # was "..., then you were walked around it toward (7,19): 3 of 4 steps, then a battle started ..."
    assert r.feedback == "Turned down but could not move from (7,17) into (7,18)."
    assert r.blocked_note == ("A boulder is in the way at (7,18): Strength is not in use here, so pressing into it "
                              "does not move it. Face it and press A to check it.")
    assert [d["refusal"] for d in r.details["detours"]] == ["boulder"]


@pytest.mark.rom
def test_rom_a_surfer_is_walked_around_the_fisherman_on_the_shore(bridge):
    a = _adapter(bridge, "luna_route21_19401")
    r = _act(a, [("DOWN", 10)])                                  # turn 19401
    # was "..., then you were walked around it toward (11,10): 0 of 3 steps, then the way on from (11,7), where you
    # stopped, was blocked." (DDD through (11,8) five times)
    assert r.feedback.startswith("Moved 7 of 10 steps down, then could not move from (11,7) into (11,8), then you "
                                 "were walked around it to (11,10) in 5 steps.")
    # WP7.72: the text map's note, which names a trainer already beaten (WP7.44) as every note of the map does
    assert r.blocked_note == ("FISHERMAN CLAUDE (fisherman) stands on (11,8), at the edge of the water: you cannot "
                              "get out of the water onto a tile where someone stands.")
    (d,) = r.details["detours"]
    assert d["closed"] == [[11, 8]] and d["ended"] == "arrived" and d["replans"] == 0
    assert (11, 8) not in _tiles((11, 7), d["paths"][0])


def _tiles(start, path):
    x, y = start
    out = []
    for c in path:
        dx, dy = {"U": (0, -1), "D": (0, 1), "L": (-1, 0), "R": (1, 0)}[c]
        x, y = x + dx, y + dy
        out.append((x, y))
    return out


@pytest.mark.rom
def test_rom_a_walk_closes_a_tile_the_planner_took_for_open(bridge, monkeypatch):
    # The planner as it was before the landing rule: the fisherman's tile looks free to a surfer. The walk's first
    # step fails with nobody there to explain it, so the tile is closed for its replans and the walk goes round.
    monkeypatch.setattr(pathfind.Terrain, "step_blocked_by_body", pathfind.Terrain.blocked_by_body)
    a = _adapter(bridge, "luna_route21_19401")
    _act(a, [("DOWN", 7)])
    r = a.act([WalkTo(11, 10)], auto_advance_text=True)
    (w,) = r.details["walks"]
    assert w["paths"][0] == "DDD" and w["closed"] == [[11, 8]]
    assert w["ended"] == "arrived" and w["end"] == [11, 10] and w["replans"] == 1


@pytest.mark.rom
def test_rom_a_waterfall_is_not_planned_through_and_the_note_says_what_happened(bridge):
    a = _adapter(bridge, "luna_capebrink_21211")
    t = pathfind.read_terrain(a.bridge, a.profile)
    assert t.falls(11, 25) and pathfind.slide(t, (11, 25), t.player_elevation, "up").end == (11, 26)   # MB_WATERFALL (WP7.78)
    assert t.tile(11, 26, t.player_elevation)[0] == pathfind.OPEN
    r = _act(a, [("UP", 5)])                                     # turn 21211
    # was "..., then you were walked around it toward (11,21): 0 of 5 steps, then the way on from (11,26), where
    # you stopped, was blocked."
    assert r.feedback == ("Turned up but could not move from (11,26) into (11,25). You were not walked around it: "
                          "no way to (11,21), where these presses would have ended had nothing been in the way, was "
                          "found from here.")
    assert r.blocked_note == "A waterfall is at (11,25): you moved onto it and its current pushed you back. You face down now, away from it."
    (d,) = r.details["detours"]
    assert d["refusal"] == "no_way" and d["closed"] == [[11, 25]]


@pytest.mark.rom
def test_rom_the_parts_of_a_place_keep_waterfalls_open(bridge):
    # only the player's own terrain closes them: parts.py builds its GridTerrain with none
    a = _adapter(bridge, "luna_capebrink_21211")
    t = pathfind.read_terrain(a.bridge, a.profile)
    t.waterfalls = frozenset()
    t._cache.clear()
    assert t.tile(11, 25, t.player_elevation)[0] == pathfind.OPEN
    assert json.dumps(sorted(pathfind.waterfall_behaviors(a.profile))) == "[19]"
