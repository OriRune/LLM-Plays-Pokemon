"""WP7.57: a gate guard's whole row is a stop, and the guard whose words it printed is talked to.

In the Qwen 4 35B game (``runs/20261206-205735_*``, played on c3af63f) the guard of Route 6's north entrance (the
Saffron gate) stopped the player at turns 8070, 8101, 8124 and 8125 with "I'm on guard duty. Gee, I'm thirsty,
though! / Oh, wait there, the road's closed.", and Route 5's south entrance five times between 7992 and 8048. The
T8125 prompt still said "stairs or entrance (4,1): not used yet; 7 steps from here to (4,2), then step UP onto it"
and "1 policeman (7,5) not talked to yet", and the model went to talk to him "who I haven't spoken to before".

Why: the gate's three trigger tiles (3,5), (4,5), (5,5) each run their own script (``GuardTriggerLeft``, ``Mid``,
``Right``: ``lockall``, ``setvar VAR_TEMP_1``, ``goto GuardTrigger``), so ``tilemap.coord_row`` (WP7.52, one row per
script) made a row of one tile. The stops were recorded, but tile by tile: (4,5) met twice was firm, (3,5) and
(5,5) met once lapsed after ``STOP_ACTS``, and every walk, the exit list, the untried list and the target went
round through the neighbour. And a coord event's script sets no ``gSpecialVar_LastTalked``, so the policeman,
whose scene turned the player to face him before he spoke, stayed "not talked to yet" (WP7.5).

Now (``coord_row``) events next to one another on the same var and value whose scripts lead into the same scene are
one row, met as often as its most met tile; a memory kept before is repaired at the first reading of the map, for a
stop whose event fires now (``Explorer._whole_rows``). ``stopwatch.stop_speaker`` reads who the scene turns to
before its first message (an object it moves or turns, or the way it turns the player), and the person on screen
there (``Explorer._stop_speaker``: the object, or the nearest person on that line within ``SPEAKER_REACH``) is
counted as talked to with the message's first box (``_stop_said``). Replayed: at turns 8104 to 8117 the old code
named "the stairs or entrance at (4,1) has not been used" in Route 6 - North Entrance as the target on 13 prompts
(turns 8104 to 8117) and listed it with the policeman in Route 6's "Elsewhere" on 13 more; this code on none.

``tests/fixtures/wp757/qwen4_turn8123.state`` is the run's ``manual_008117`` checkpoint replayed through turn 8123
with the code it was played on (e935378 matches it turn for turn), saved with that code's sidecar: the player has
just come into the gatehouse, with (4,5) a firm stop and its neighbours not stops.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.reply import action_from_json
from harness.gen3.explore import Explorer, MapMemory, StopInfo

FIX = Path(__file__).resolve().parent / "fixtures" / "wp757"
GUARD = "I'm on guard duty. Gee, I'm thirsty, though!"
ROW = {(3, 5), (4, 5), (5, 5)}


# --- the explorer, with stand-ins ---------------------------------------------------------------

def _things(*items):
    return SimpleNamespace(things=[SimpleNamespace(local_id=i, x=x, y=y, category=c) for i, x, y, c in items])


def test_the_speaker_is_the_person_the_scene_turned_the_player_to():
    ex = Explorer()
    right = SimpleNamespace(local_id=None, faces="right")
    tiles = _things((1, 7, 5, "person"), (2, 9, 5, "person"), (3, 4, 6, "person"))
    assert ex._stop_speaker(tiles, (3, 5), right) == 1                    # the nearest on that line
    assert ex._stop_speaker(tiles, (3, 5), SimpleNamespace(local_id=None, faces="left")) is None
    assert ex._stop_speaker(_things((1, 11, 5, "person")), (3, 5), right) is None      # 8 tiles: too far
    assert ex._stop_speaker(_things((1, 5, 5, "thing")), (3, 5), right) is None        # an item ball says nothing
    assert ex._stop_speaker(tiles, (3, 5), SimpleNamespace(local_id=3, faces=None)) == 3
    assert ex._stop_speaker(tiles, (3, 5), SimpleNamespace(local_id=4, faces=None)) is None   # not on screen
    assert ex._stop_speaker(tiles, (3, 5), None) is None


def _gate() -> tuple[Explorer, MapMemory]:
    ex = Explorer()
    m = ex.maps["18.0"] = MapMemory("18.0", "Route 6 - North Entrance", 9, 11)
    m.stops = {(4, 5): 40, (3, 5): 30}
    m.stop_info = {(4, 5): StopInfo(GUARD, 2), (3, 5): StopInfo(GUARD, 1)}
    m.stop_watch = {(4, 5): {0x2A6: 0, 0x4062: 0}, (3, 5): {0x2A6: 0, 0x4062: 0}}
    return ex, m


def test_a_memory_kept_before_gets_the_whole_row_met_as_often_as_its_most_met_tile():
    ex, m = _gate()
    ex._whole_rows(m, lambda t: ROW)
    assert set(m.stops) == ROW and {m.stops[t] for t in ROW} == {40}
    assert {m.stop_info[t].times for t in ROW} == {2} and m.stop_info[(5, 5)].text == GUARD
    ex._whole_rows(m, lambda t: pytest.fail("asked again"))        # once per stop and session


def test_a_stop_whose_event_does_not_fire_now_is_left_as_it_is():
    ex, m = _gate()
    m.stop_watch = {(4, 5): None, (3, 5): None}                    # read: its event does not fire now
    ex._whole_rows(m, lambda t: ROW)
    assert set(m.stops) == {(3, 5), (4, 5)} and m.stop_info[(3, 5)].times == 1
    del m.stop_watch[(4, 5)], m.stop_watch[(3, 5)]                 # not read yet (a lag frame): later
    ex._whole_rows(m, lambda t: ROW)
    assert (5, 5) not in m.stops


# --- the ROM ------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


@pytest.mark.rom
def test_rows_and_speakers_read_from_the_rom(bridge):
    from harness.gen3.profiles import profile_for
    from harness.gen3.stopwatch import StopSpeaker, header_of, stop_speaker
    from harness.gen3.tilemap import coord_row
    p = profile_for(bridge)

    def row(key, tile):
        return coord_row(bridge, p, tile, header=header_of(bridge, p, key))
    # the four Saffron gates: one script per tile, one scene
    assert row("18.0", (4, 5)) == ROW                                       # Route 6 - North Entrance
    assert row("17.1", (3, 5)) == ROW                                       # Route 5 - South Entrance
    assert row("19.0", (6, 5)) == row("20.0", (6, 4)) == {(6, 4), (6, 5), (6, 6)}    # Route 7 east, Route 8 west
    # rows of one script are as before, and two guards' rows on Route 23 stay apart (another var value each)
    assert row("3.42", (13, 149)) == {(10, 148), (11, 148), (12, 148), (13, 149), (14, 149)}
    assert row("3.42", (4, 139)) == {(4, 139), (5, 139), (6, 140), (7, 140)}
    assert row("3.1", (36, 11)) == {(36, 11)}                               # the Viridian Gym door
    assert stop_speaker(bridge, p, "18.0", (3, 5)) == StopSpeaker(None, "right")
    assert stop_speaker(bridge, p, "17.1", (5, 5)) == StopSpeaker(None, "left")
    assert stop_speaker(bridge, p, "3.42", (13, 149)) == StopSpeaker(1, None)    # the guard, through VAR_0x8009
    # Oak's lab: two events at each tile of the door row, one per scene; only the one that fires counts
    assert stop_speaker(bridge, p, "4.3", (6, 8)) is None
    oak = stop_speaker(bridge, p, "4.3", (6, 8), lambda var: 2)                  # "Hey! Don't go away yet!"
    rival = stop_speaker(bridge, p, "4.3", (6, 8), lambda var: 3)                # the rival's challenge
    assert oak.local_id is not None and rival.local_id is not None and oak != rival
    assert stop_speaker(bridge, p, "3.1", (22, 11)) is None                     # the old man prints first
    assert stop_speaker(bridge, p, "3.0", (13, 1)) is None                      # Oak's "Hey! Wait!" too
    assert stop_speaker(bridge, p, "3.1", (36, 11)) == StopSpeaker(None, "up")  # the door: nobody stands there


@pytest.fixture(scope="module")
def adapter(bridge):
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(bridge, map_style="rays", menu_choice=True, choice_types=False)


def _act(adapter, *items):
    from harness.core.interfaces import WalkAround
    r = adapter.act([action_from_json(i, "actions") for i in items], auto_advance_text=True,
                    walk_around=WalkAround(2.0, 4))
    return r, adapter.observe()


def _line(text, start):
    return next((line for line in (text or "").splitlines() if line.startswith(start)), None)


def _stairs(o):
    return _line(o.explored_reach_text, "- stairs or entrance (4,1)")


@pytest.mark.rom
def test_t8124_and_t8125_the_guard_row_holds_and_the_policeman_spoke(adapter):
    adapter.resume(FIX / "qwen4_turn8123.state")
    o = adapter.observe()
    assert o.location == "Route 6 - North Entrance"
    # logged at T8124: "- stairs or entrance (4,1): not used yet; 9 steps from here to (4,2), then step UP onto it"
    assert _stairs(o) == ('- stairs or entrance (4,1): not used yet; the way there was stopped at (4,5) by '
                          f'"{GUARD}" (2 times, last 23 turns ago)')
    assert sorted(adapter.explorer.maps["18.0"].stops) == sorted(ROW)

    r, o = _act(adapter, {"walk_to": [4, 2]}, {"button": "UP", "count": 1})            # turn 8124
    # logged: "Walked 5 of 9 steps toward (4,2), then a dialog opened. ... The game moved you to (3,6). ..."
    assert r.feedback.startswith("Walked 4 of 7 steps toward (4,2), then a dialog opened.")
    assert "The only way found crosses (4,5), where you were stopped before by" in r.feedback
    # logged at T8125: "- stairs or entrance (4,1): not used yet; 7 steps from here to (4,2), then step UP onto it",
    # "People seen here ...: policeman (7,5) not talked to yet." and "On screen: 1 policeman (7,5) not talked to yet, ..."
    assert _stairs(o) == ('- stairs or entrance (4,1): not used yet; the way there was stopped at (4,5) by '
                          f'"{GUARD}" (3 times, last 1 turn ago)')
    assert _line(o.explored_reach_text, "People seen here") == \
        f'People seen here (where last seen), nearest first: policeman (7,5) talked to, said "{GUARD}".'
    assert _line(o.map_memory_text, "On screen").startswith(f'On screen: 1 policeman (7,5) said "{GUARD}"')
    assert o.untried_reach_text.startswith(f'The way to 1 exit not tried yet was stopped at (4,5) by "{GUARD}"')
    assert "talked:18.0:1" in o.novelty
    guard = adapter.explorer.maps["18.0"].people[1]
    assert guard.talked and guard.talks == 1 and guard.quote == GUARD

    r, o = _act(adapter, {"walk_to": [7, 5]}, {"button": "A", "count": 1})             # turn 8125
    assert _stairs(o).endswith("(4 times, last 1 turn ago)")
    assert guard.talks == 2 and guard.same == 2
    assert "(4,1)" not in (o.target_text or "")

    r, o = _act(adapter, {"button": "DOWN", "count": 3}, {"walk_to": [4, 9]})          # turn 8126: out to Route 6
    assert o.location == "Route 6"
    texts = " ".join(getattr(o, f) or "" for f in ("target_text", "untried_reach_text", "explored_reach_text"))
    assert "Route 6 - North Entrance (none)" in texts
    assert "in Route 6 - North Entrance" not in texts                    # no "1 exit not tried, 1 person ..."


@pytest.mark.rom
def test_the_row_goes_when_the_tea_the_guard_asks_about_is_had(adapter):
    """WP7.54 still decides: the scene reads FLAG_GOT_TEA (and its trigger var), so the row goes with it."""
    adapter.resume(FIX / "qwen4_turn8123.state")
    adapter.observe()
    _act(adapter, {"button": "B", "count": 1})
    assert sorted(adapter.explorer.maps["18.0"].stops) == sorted(ROW)
    assert "off → on" in adapter.operator_command("flag FLAG_GOT_TEA on")           # in memory only
    _act(adapter, {"button": "B", "count": 1})
    assert not adapter.explorer.maps["18.0"].stops
