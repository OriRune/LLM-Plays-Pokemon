"""WP7.23: a side target that follows the player, a side that leads on kept when walked away from,
and direction words on every target line (``Explorer.target``).

Met in the Qwen 3.6 35B-A3B run of Nov 30, 2026, 07:03 (``runs/20261130-070337_*``; fixtures
``tests/fixtures/target/qwen36_turn50`` and ``qwen36_turn100``, its checkpoints, and
``qwen36_turns_101_150.json``, the actions it logged on turns 101 to 150):

1. Route 1, turns 72 to 121: "The north side of this place has not been seen: (12,25), ..." for 50
   turns, also on turn 121 with the player at (17,22), north of (12,25). What (12,25) still showed was
   9 tiles of trees to the west; the rows to the north were on no screen it named. Now a side target
   whose tile the player has gone past toward the side is picked again from where the player is.
2. Turns 140 to 142: after the model jumped the ledges south the walk to the north grew on 3 acts in
   a row (5, 29, 34 steps), the north ended as walked away from (WP7.18) and was set aside for 30
   acts, and the west side (trees, nothing past the map's edge) was named for the rest of the stay.
   Now a side walked away from is set aside only when a way out or a side that ranks as well (edge
   not crossed, tiles past an edge not seen) is left.
3. The side and way-out lines had no direction word, unlike "Ground you have not walked".

Without the ROM: both rules on a made-up field. With the ROM (marked ``rom``): the run's turns 101
to 150 replayed from the turn-100 checkpoint, and a walker that follows only the line from the turn-50
and turn-100 checkpoints to Viridian City.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkAround, WalkTo
from harness.core.reply import action_from_json
from harness.gen3.explore import AWAY_STEPS, Explorer, MapMemory
from tests.test_target_rooms import old_words
from tests.test_target import FIELD, _place, _Reach, _target

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "target"


def _field(west_leads_on: bool = False) -> tuple[Explorer, MapMemory]:
    """A field whose rows 0 to 7 were never on screen, nor the tiles past the north edge (the north
    leads on), and whose columns 0 to 2 were never on screen either, with the tiles past the west edge
    seen (the west leads nowhere) unless ``west_leads_on``."""
    ex = Explorer()
    m = _place(ex, "2.2", "Field", FIELD, seen={(x, y) for x in range(3, 30) for y in range(8, 20)})
    m.rim = {(x, 20) for x in range(30)} | {(30, y) for y in range(20)}
    if not west_leads_on:
        m.rim |= {(-1, y) for y in range(20)}
    return ex, m


def _step(ex: Explorer, at: tuple[int, int]):
    ex.acts += 1
    return _target(ex, "2.2", FIELD, at)


# --- 1: a side target gone past ---------------------------------------------------------------

def test_a_side_target_gone_past_toward_its_side_is_picked_again_from_where_the_player_is():
    ex, m = _field()
    t = _target(ex, "2.2", FIELD, (15, 15))
    assert t.text == ("The north side of this place has not been seen: (15,10), 5 steps from here (north of you), "
                      "brings more of it into view.")
    assert _step(ex, (15, 12)).tile == (15, 10)          # still south of it: kept
    assert _step(ex, (20, 10)).tile == (15, 10)          # level with it: kept
    t = _step(ex, (20, 9))                               # north of it: picked again from here
    assert t.kind == "side" and t.text.startswith("The north side") and t.tile != (15, 10) and t.tile[1] < 10
    assert ex.targets_done == [] and ex.held["2.2"].given == ex.acts      # no penalty, a new target
    held = t.tile
    assert _step(ex, (20, 9)).tile == held               # the same tile from the same place: kept


def test_a_side_target_gone_past_is_kept_when_picking_again_from_here_names_nothing_else():
    ex, m = _field()
    first = _target(ex, "2.2", FIELD, (15, 15))
    shown = ex.held["2.2"].shown
    ex.acts += 1
    m.stood.add((16, 9))
    north = {(x, y) for x in range(30) for y in range(8)} | {(16, 8)}    # ground not seen, reached (WP7.36)
    t = ex.target("2.2", 16, 9, _Reach({(16, 9), (16, 10), (15, 10)} | north, (16, 9)))   # only (15,10) to walk to
    assert t.tile == first.tile and ex.held["2.2"].shown == shown + 1 and ex.targets_done == []


# --- 2: a side that leads on, walked away from -------------------------------------------------

def test_a_side_that_leads_on_walked_away_from_is_not_set_aside_for_one_that_does_not():
    ex, m = _field()
    assert _target(ex, "2.2", FIELD, (15, 15)).tile == (15, 10)
    for at in [(17, 16), (20, 17), (24, 18)]:            # 8, 12, 17 steps: walked away on 3 acts
        t = _step(ex, at)
    assert 17 >= 5 + AWAY_STEPS
    assert ex.targets_done == [] and t.text.startswith("The north side") and t.tile != (15, 10)
    # With a west side that may lead on too, the north is set aside as before (WP7.18).
    ex, m = _field(west_leads_on=True)
    assert _target(ex, "2.2", FIELD, (15, 15)).tile == (15, 10)
    for at in [(17, 16), (20, 17), (24, 18)]:
        t = _step(ex, at)
    assert [d[:3] for d in ex.targets_done] == [("2.2", 2, "up")] and t.text.startswith("The west side")


# --- 3: direction words ------------------------------------------------------------------------

def test_every_target_line_says_which_way_its_tile_lies():
    ex, m = _field()
    assert "(north of you)" in _target(ex, "2.2", FIELD, (15, 15)).text
    from harness.gen3.explore import Exit
    m.exits[(5, 0)] = Exit("edge", "up")
    m.seen |= {(5, y) for y in range(8)}
    t = _step(ex, (15, 15))
    assert t.kind == "exit" and "to (5,0) (north-west of you), then UP crosses it." in t.text


# --- the real game ------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


def _at(a) -> tuple[int, int]:
    facts, _ = a.executor.facts()
    return facts.snapshot.x, facts.snapshot.y


@pytest.mark.rom
def test_rom_turns_101_to_150_the_north_follows_the_player_and_outlasts_the_ledges(adapter):
    """The run's own actions (walk_around on, as it ran): the game goes as logged, and the line
    differs only where these rules say."""
    log = json.loads((FIX / "qwen36_turns_101_150.json").read_text())["turns"]
    adapter.resume(FIX / "qwen36_turn100.state")
    lines, where = {}, {}
    for rec in log:
        adapter.observe()
        lines[rec["turn"]] = adapter.target_text or ""
        where[rec["turn"]] = _at(adapter)
        r = adapter.act([action_from_json(x, "actions") for x in rec["actions"]], auto_advance_text=True,
                        walk_around=WalkAround(2.0, 4))
        want = rec["feedback"]
        if rec["turn"] == 121:      # the refusal for length now names the walk_to (WP7.23)
            assert want.endswith("too long for these presses (at most 14).")
            want = want[:-1] + '; {"walk_to": [17, 17]} walks it.'
        if rec["turn"] == 134:      # the person walked to stepped off the tile: followed (WP2.17)
            assert want == "Walked 21 steps to (19,16), then nothing changed."
            want = ("Walked 21 steps to (19,16), next to (18,16) (the one you walked to moved there from (19,16)), "
                    "facing left, then a dialog opened. The text was advanced for you (3 boxes), and you can move again.")
        if rec["turn"] <= 144:      # after it the frames differ (the talk at T134), and with them encounters
            assert old_words(r.feedback) == want, rec["turn"]
        else:
            break
    # 1: at (17,22), north of (12,25), the north is named from the gap at (10,20) the way on goes through.
    assert where[120] == (17, 27) and lines[120].startswith("The north side of this place has not been seen: (12,25)")
    assert where[121] == (17, 22)
    assert lines[121] == ("The north side of this place has not been seen: (10,19), 10 steps from here (west of you), "
                          "brings more of it into view.")             # (10,20), 9 steps, before WP7.36
    # 2: below the ledges, the north again (logged: "The west side ... (7,21)" from turn 142).
    assert where[142] == (19, 29)
    after = [lines[t] for t in range(142, 146) if lines[t]]
    assert after and all(line.startswith("The north side of this place has not been seen: (16,13)") for line in after)


def _walk(a, limit: int) -> tuple[list[str], int]:
    """Act on nothing but the target until Viridian City; in a battle press A, and heal the party when
    it is over (the walker must not black out). The lines, and the acts in battles."""
    lines, battle = [], 0
    for _ in range(limit):
        o = a.observe()
        if o.location == "Viridian City":
            break
        t = a.last_target
        if t is None:
            assert o.mode != "overworld", lines
            battle += 1
            a.act([Press(Button.A)], auto_advance_text=True)
            if a.observe().mode == "overworld":
                a.operator_command("heal")
            continue
        lines.append(t.text)
        a.act([WalkTo(*t.tile)] + ([Press(Button[t.press.upper()])] if t.press else []), auto_advance_text=True)
    return lines, battle


@pytest.mark.rom
def test_rom_a_walker_on_the_line_reaches_viridian_city_from_turn_50(adapter):
    adapter.resume(FIX / "qwen36_turn50.state")
    lines, _ = _walk(adapter, 60)
    assert adapter.observe().location == "Viridian City"
    assert len(lines) == 14, lines                 # 15 before WP7.36 (and before WP7.23): the walker never goes past its tile
    assert lines[0] == ("A way out of here you have not used: the north edge at x=12..13, 16 steps from here to "
                        "(12,0) (north-east of you), then UP crosses it.")
    assert all(line.startswith("The north side") for line in lines[1:-1])


@pytest.mark.rom
def test_rom_a_walker_on_the_line_reaches_viridian_city_from_turn_100(adapter):
    adapter.resume(FIX / "qwen36_turn100.state")
    for keys in (["A"], ["LEFT", "A"], ["A"], ["A"], ["A"], ["A"], ["A"]):   # the run's turns 101 to 107
        adapter.act([Press(Button[k]) for k in keys], auto_advance_text=True)  # win the battle it is in
    lines, _ = _walk(adapter, 60)
    assert adapter.observe().location == "Viridian City"
    assert len(lines) == 9, lines                  # 10 before WP7.36 (and before WP7.23)
    assert all(line.startswith("The north side") for line in lines[:-1])
    assert lines[-1].startswith("A way out of here you have not used: the north edge at x=10..13")
