"""WP7.46: a sign whose box scrolled is kept with each line once; the Pewter City target line checked.

Met in the Gemma 4 12B game resumed after the Boulder Badge (``runs/20261203-233701_gemma-4-12b-it-qat-q4_0
_resume_full``, turns 455 to 554, fresh exploration memory). On turn 471 the game showed the Pewter Gym sign
at (11,16), "PEWTER CITY POKéMON GYM / LEADER: BROCK", then, after the box scrolled up a line (0xFA, ``\\l``
in pret), "LEADER: BROCK / The Rock-Solid POKéMON TRAINER!". The memory joined the two boxes as they were on
screen, so "Signs read here" said "PEWTER CITY POKéMON GYM LEADER: BROCK LEADER: BROCK The..." on every
later Pewter City prompt. Every Gym sign of the game scrolls this way. Now ``read_sign`` keeps the box's
lines (``SignReading.lines``) and ``_sign_boxes`` leaves out the lines a scrolled box repeats; a sign text
kept before is repaired on load (``_undoubled``: of the 33 sign texts in every kept memory, only this one
has a run of words given twice in a row).

The target line of the same turns was checked and is not changed: after the player reached "The east side
of this place has not been seen: (18,17)", the three columns that came into view moved 43 unseen tiles of
the town from the east side to the south (east 196 to 163, south 167 to 210), so by the WP7.18 order (most
tiles first) the south was named; the way to Route 3 (the east edge at y=20..22) had never been on screen,
so no exit could be offered. A line-only walker from there reaches Route 3 in 17 walks.

Fixtures (``tests/fixtures/wp746/``): ``gemma12_turn471.state``, made by replaying the run's logged actions of
turns 455 to 470 from its start save with fresh memory, as the run did (all 100 logged target lines of turns
455 to 554 are reproduced that way); ``gemma12_turn550.adapter.json``, the run's own turn-550 sidecar.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkTo
from harness.gen3.explore import Explorer, MapMemory, SignReading, _sign_boxes, _undoubled
from harness.gen3.tilemap import TileMap

FIX = Path(__file__).resolve().parent / "fixtures" / "wp746"

TM = TileMap(map_id=(1, 1), left=0, top=0, rows=(".S...", ".@...", "....."), player=(1, 1), facing="up", under=".")

GYM_SIGN = "PEWTER CITY POKéMON GYM LEADER: BROCK The Rock-Solid POKéMON TRAINER!"


def _read(ex: Explorer, *boxes: tuple[str, ...]) -> str:
    ex.begin_act()
    for box in boxes:
        ex.update("1.1", "Town", 1, 1, TM, (20, 20), "A", sign=SignReading(1, 0, " ".join(box), box))
    ex.update("1.1", "Town", 1, 1, TM, (20, 20), "A")
    return ex.maps["1.1"].signs[(1, 0)]


# --- without the ROM ---------------------------------------------------------------------------

def test_a_box_that_scrolled_gives_its_repeated_line_once():
    assert _sign_boxes([("PEWTER CITY POKéMON GYM", "LEADER: BROCK"),
                        ("LEADER: BROCK", "The Rock-Solid POKéMON TRAINER!")]) == GYM_SIGN


def test_new_pages_and_printing_on_are_as_before():
    # Two pages (0xFB, the Gym statue): nothing in common, both kept whole.
    assert _sign_boxes([("PEWTER POKéMON GYM", "LEADER: BROCK"), ("WINNING TRAINERS:", "BLUE, RED")]) == \
        "PEWTER POKéMON GYM LEADER: BROCK WINNING TRAINERS: BLUE, RED"
    # A box read while still printing, then whole: the whole one only, also after a scroll.
    assert _sign_boxes([("PEWTER CITY POK",), ("PEWTER CITY POKéMON GYM", "LEADER: BROCK"),
                        ("LEADER: BROCK",), ("LEADER: BROCK", "The Rock")]) == \
        "PEWTER CITY POKéMON GYM LEADER: BROCK The Rock"
    # A reading made without lines (one line each) joins as it did.
    assert _sign_boxes([("TRAINER TIPS",), ("Catch POKéMON and expand your collection.",)]) == \
        "TRAINER TIPS Catch POKéMON and expand your collection."


def test_the_memory_keeps_the_scrolled_sign_once():
    ex = Explorer()
    ex.update("1.1", "Town", 1, 1, TM, (20, 20), None)
    kept = _read(ex, ("PEWTER CITY POKéMON GYM", "LEADER: BROCK"), ("LEADER: BROCK", "The Rock-Solid POKéMON TRAINER!"))
    assert kept == "PEWTER CITY POKéMON GYM LEADER: BROCK The Rock-Solid POKéMON..."
    # Read again: the same reading (the digest of what was on screen is as before WP7.46).
    _read(ex, ("PEWTER CITY POKéMON GYM", "LEADER: BROCK"), ("LEADER: BROCK", "The Rock-Solid POKéMON TRAINER!"))
    r = ex.maps["1.1"].sign_reads[(1, 0)]
    assert (r.reads, r.same) == (2, 2)


def test_a_sign_kept_doubled_is_repaired_on_load():
    assert _undoubled("PEWTER CITY POKéMON GYM LEADER: BROCK LEADER: BROCK The...") == \
        "PEWTER CITY POKéMON GYM LEADER: BROCK The..."
    for text in ("PEWTER POKéMON GYM LEADER: BROCK WINNING TRAINERS: BLUE, RED", "RED's house",
                 "TRAINER TIPS Press START to open the MENU!", "NO NO way"):
        assert _undoubled(text) == text
    data = json.loads((FIX / "gemma12_turn550.adapter.json").read_text(encoding="utf-8"))
    raw = {tuple(s[:2]): s[2] for s in data["exploration"]["maps"]["3.2"]["signs"]}
    assert raw[(11, 16)] == "PEWTER CITY POKéMON GYM LEADER: BROCK LEADER: BROCK The..."   # as the run kept it
    m = MapMemory.from_json("3.2", data["exploration"]["maps"]["3.2"])
    assert m.signs[(11, 16)] == "PEWTER CITY POKéMON GYM LEADER: BROCK The..."
    gym = MapMemory.from_json("6.2", data["exploration"]["maps"]["6.2"])
    assert gym.signs[(4, 12)] == "PEWTER POKéMON GYM LEADER: BROCK WINNING TRAINERS: BLUE, RED"


# --- the real game ------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _turn471(bridge):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays")
    a.resume(FIX / "gemma12_turn471.state")
    return a


@pytest.mark.rom
def test_rom_the_gym_sign_is_kept_as_the_game_showed_it(bridge):
    a = _turn471(bridge)
    a.observe()
    r = a.act([WalkTo(11, 16), Press(Button.A)], auto_advance_text=True)
    assert list(r.seen_text) == ["PEWTER CITY POKéMON GYM\nLEADER: BROCK\nThe Rock-Solid POKéMON TRAINER!"]
    assert a.explorer.maps["3.2"].signs[(11, 16)] == "PEWTER CITY POKéMON GYM LEADER: BROCK The Rock-Solid POKéMON..."
    o = a.observe()
    assert 'Signs read here, nearest first: (11,16) "PEWTER CITY POKéMON GYM LEADER: BROCK The Rock-Solid ' \
           'POKéMON...".' in o.explored_reach_text
    assert "LEADER: BROCK LEADER" not in o.map_memory_text


@pytest.mark.rom
def test_rom_the_turn_471_target_line_is_reproduced_and_does_not_contradict_not_seen_yet(bridge):
    a = _turn471(bridge)
    o = a.observe()
    assert o.target_text.strip() == ("The south side of this place has not been seen: (22,21), 38 steps from here "
                                     "(south-east of you, though only 8 tiles away), brings more of it into view.")
    assert "Not seen yet: how far this place goes to the north, south, west and east." in o.explored_reach_text
    assert "east edge" not in o.explored_reach_text           # the way to Route 3 was never on screen


@pytest.mark.rom
def test_rom_a_walker_on_the_line_alone_reaches_route_3(bridge):
    a = _turn471(bridge)
    walks = 0
    for _ in range(25):
        o = a.observe()
        if o.location.startswith("Route"):
            break
        walks += 1
        t = a.last_target
        a.act([WalkTo(*t.tile)] + ([Press(Button[t.press.upper()])] if t.press else []), auto_advance_text=True)
    # 17 until WP7.50: the Pokémon Center's stairs, on another level than its floor, were drawn blocked from it
    # and never known as a way out; now the walker goes up to 2F and back first (5 walks there, 1 fewer on 1F)
    assert o.location == "Route 3" and walks == 21
    assert re.search(r"east edge at y=20\.\.22", a.explorer.text("3.2", 0, 0) or "")
