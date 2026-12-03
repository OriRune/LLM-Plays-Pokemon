"""WP7.22: a target is kept until something as good replaces it, a side is named from the nearest
tile that shows it, and a sign read before is walked around (``Explorer.target``, ``Executor.run``).

Met in the Gemma 4 26B-A4B run of Nov 30, 2026, 04:56, which never left Pallet Town (fixtures
``tests/fixtures/target/gemma26_turn100.state`` and ``gemma26_turn150.state``, its checkpoints):

1. "The north side of this place has not been seen" timed out at turn 173 after 25 acts the model
   ignored it, and "Ground you have not walked: (20,10)" was given for the rest of the run; in Oak's
   lab "In Pallet Town ...: the north side" timed out at turn 121 and "In Rival's House ...: ground
   not walked" came next.
2. At (12,6) on turn 124 the line named (11,4), 3 steps (no tile under ``TARGET_MIN_STEPS`` counted),
   where (12,4), 2 steps, shows the tiles past the north edge and with them the way out.
3. Turns 168 to 179: UP x4 from (16,17) walked into the sign at (16,16) twelve times; ``walk_around``
   was not asked, since a sign opening is not a block.

Without the ROM: the rules on made-up maps and on the real sidecars. With the ROM (marked ``rom``):
a line-only walker from the turn-100 checkpoint, and the sign walked around from the turn-150 one.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from harness.core.interfaces import ActResult, Button, Press, WalkAround, WalkTo
from harness.gen3.explore import TARGET_ACTS, Exit, Explorer, MapMemory, _Held
from tests.test_pathfind import TextTerrain
from tests.test_target import _place, _Reach, _target

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "target"


def _time_out(ex: Explorer, key: str) -> None:
    """Make the held target of ``key`` one that has been given in ``TARGET_ACTS`` acts."""
    h = ex.held[key]
    ex.acts += 1
    h.shown, h.last = TARGET_ACTS, ex.acts - 1


# --- class 2: the only side left is kept ------------------------------------------------------

FIELD = TextTerrain(["." * 30] * 20)


def _north_only() -> tuple[Explorer, MapMemory]:
    """A field whose rows 0 to 7 were never on screen; every other side was."""
    ex = Explorer()
    m = _place(ex, "2.2", "Field", FIELD, seen={(x, y) for x in range(30) for y in range(8, 20)})
    m.rim = {(x, 20) for x in range(30)} | {(x, y) for x in (-1, 30) for y in range(20)} | \
            {(x, -1) for x in range(30)}
    return ex, m


def test_a_side_that_times_out_with_no_other_side_or_way_out_is_kept():
    ex, m = _north_only()
    t = _target(ex, "2.2", FIELD, (15, 15))
    assert t.kind == "side" and t.text.startswith("The north side")
    _time_out(ex, "2.2")
    t = _target(ex, "2.2", FIELD, (15, 15))        # ground not walked is left, but it is worse
    assert t.kind == "side" and t.text.startswith("The north side") and ex.targets_done == []
    assert ex.held["2.2"].shown == 1               # given again, counted anew
    m.exits[(0, 12)] = Exit("edge", "left")        # a way out appears: better, it takes over at once
    assert _target(ex, "2.2", FIELD, (15, 15)).kind == "exit"


def test_a_side_that_times_out_is_set_aside_when_another_side_as_good_is_left():
    ex, m = _north_only()
    m.rim -= {(30, y) for y in range(20)} | {(x, -1) for x in range(30)}    # past east and north: never seen
    t = _target(ex, "2.2", FIELD, (15, 15))
    assert t.text.startswith("The north side")     # both may lead on (WP7.18); the north is bigger
    _time_out(ex, "2.2")
    t = _target(ex, "2.2", FIELD, (15, 15))
    assert t.text.startswith("The east side") and [d[:3] for d in ex.targets_done] == [("2.2", 2, "up")]


def test_a_side_that_leads_on_and_times_out_is_not_set_aside_for_one_that_does_not():
    """WP7.24: as for a side walked away from (WP7.23). Before, the east here (only it has tiles past
    the edge not seen) was set aside for the north."""
    ex, m = _north_only()
    m.rim -= {(30, y) for y in range(20)}           # the tiles past the east edge: never on screen
    t = _target(ex, "2.2", FIELD, (15, 15))
    assert t.text.startswith("The east side")      # the way on can only be past an edge (WP7.18)
    _time_out(ex, "2.2")
    t = _target(ex, "2.2", FIELD, (15, 15))
    assert t.text.startswith("The east side") and ex.targets_done == [] and ex.held["2.2"].shown == 1


def test_ground_that_times_out_is_kept_when_it_is_the_only_target():
    ex = Explorer()
    ground = TextTerrain(["." * 6] * 10)            # rows 7 to 9 not walked: one patch of 18
    m = _place(ex, "3.3", "Meadow", ground)
    m.stood = {(x, y) for x in range(6) for y in range(5)}
    t = _target(ex, "3.3", ground, (2, 2))
    assert t.kind == "ground"
    _time_out(ex, "3.3")
    t = _target(ex, "3.3", ground, (2, 2))
    assert t.kind == "ground" and ex.targets_done == []
    wide = TextTerrain(["." * 20] * 10)             # the same rows 20 wide: other ground is left
    ex = Explorer()
    m = _place(ex, "3.3", "Meadow", wide)
    m.stood = {(x, y) for x in range(20) for y in range(5)}
    first = _target(ex, "3.3", wide, (2, 2))
    _time_out(ex, "3.3")
    t = _target(ex, "3.3", wide, (2, 2))
    assert t.kind == "ground" and t.tile != first.tile and [d[:3] for d in ex.targets_done] == [("3.3", 3, first.tile)]


# --- class 4: a place with something better left is kept ---------------------------------------

ROOM = TextTerrain(["######",
                    "#@...#",
                    "#....#",
                    "#.X.X#",
                    "######"])


def _two_places(yard_side: bool) -> Explorer:
    """A room with two mats: to a town whose north side was never seen, and to a yard with ground not
    walked (or, ``yard_side``, a west side not seen too). The town was visited last, so it comes first."""
    ex = Explorer()
    room = _place(ex, "4.1", "Town - House", ROOM)
    room.stood = {(x, y) for x in range(1, 5) for y in range(1, 4)}
    room.exits = {(2, 3): Exit("mat", "down", True, "Town", None, "3.0"),
                  (4, 3): Exit("mat", "down", True, "Yard", None, "5.0")}
    town = ex.maps["3.0"] = MapMemory("3.0", "Town", 20, 15)
    town.seen = town.stood = {(x, y) for x in range(20) for y in range(5, 15)}
    town.reach = {(x, y) for x in range(20) for y in range(15)}      # the planner's walks reach the north too
    town.rim = {(x, 15) for x in range(20)} | {(x, y) for x in (-1, 20) for y in range(15)}
    town.visit = 2
    yard = ex.maps["5.0"] = MapMemory("5.0", "Yard", 20, 15)
    yard.seen = yard.reach = {(x, y) for x in range(20) for y in range(15)}
    yard.rim = {(x, -1) for x in range(20)} | {(x, 15) for x in range(20)} | {(20, y) for y in range(15)}
    if not yard_side:
        yard.rim |= {(-1, y) for y in range(15)}
    yard.stood = {(1, 1)}
    yard.visit = 1
    return ex


def test_another_place_whose_side_was_not_seen_is_not_replaced_by_ground_elsewhere_on_a_timeout():
    ex = _two_places(yard_side=False)
    t = _target(ex, "4.1", ROOM, (1, 1))
    assert t.text.startswith("Nothing left here. In Town (") and t.text.endswith("the north side has not been seen.")
    _time_out(ex, "4.1")
    t = _target(ex, "4.1", ROOM, (1, 1))              # the yard has only ground not walked: worse
    assert t.text.startswith("Nothing left here. In Town (") and ex.targets_done == []
    ex = _two_places(yard_side=True)
    _target(ex, "4.1", ROOM, (1, 1))
    _time_out(ex, "4.1")
    t = _target(ex, "4.1", ROOM, (1, 1))              # the yard has a side not seen: as good
    assert t.text.startswith("Nothing left here. In Yard (") and t.text.endswith("the west side has not been seen.")
    assert [d[:3] for d in ex.targets_done] == [("4.1", 4, "3.0")]


# --- the real memories ---------------------------------------------------------------------------

def _memory(name: str) -> Explorer:
    ex = Explorer()
    ex.merge_json(json.loads((FIX / f"{name}.state.adapter.json").read_text())["exploration"])
    return ex


def test_turn_173_the_north_of_pallet_town_is_kept_when_it_times_out():
    """The turn-150 memory, the north side held at (11,4); at (16,17) after 25 acts given."""
    ex = _memory("gemma26_turn150")
    m = ex.maps["3.0"]
    assert ex.held["3.0"].cls == 2 and ex.held["3.0"].ident == "up"
    ex.held["3.0"].shown, ex.held["3.0"].last = TARGET_ACTS, ex.acts - 1
    t = ex.target("3.0", 16, 17, _Reach(m.reach, (16, 17)))
    assert t.text.startswith("The north side of this place has not been seen: ")
    assert not any(d[:3] == ("3.0", 2, "up") for d in ex.targets_done)


def test_turn_121_in_the_lab_pallet_town_is_kept_over_ground_in_rivals_house():
    """The turn-100 memory: in Oak's lab, the class-4 target is Pallet Town (its north side). Rival's
    House, two exits away, has only ground not walked."""
    ex = _memory("gemma26_turn100")
    lab = ex.maps["4.3"]
    held = ex.held["4.3"]
    assert (held.cls, held.ident) == (4, "3.0")
    held.shown, held.last = TARGET_ACTS, ex.acts - 1
    t = ex.target("4.3", 6, 10, _Reach(lab.reach, (6, 10)))
    assert t.text.startswith("Nothing left here. In Pallet Town (") and t.text.endswith("the north side has not been seen.")
    assert ex.targets_done == []


def test_turn_124_the_north_is_named_from_two_steps_where_the_tiles_past_the_edge_show():
    """At (12,6): no tile under 3 steps counted before, so the line named (11,4), 3 steps."""
    ex = _memory("gemma26_turn150")
    m = ex.maps["3.0"]
    del ex.held["3.0"]
    t = ex.target("3.0", 12, 6, _Reach(m.reach, (12, 6)))
    assert t.text == ("The north side of this place has not been seen: (12,4), 2 steps from here (north of you), "
                      "brings more of it into view.")
    ex.acts += 1
    t = ex.target("3.0", 12, 5, _Reach(m.reach, (12, 5)))   # beside it: not reached, still to stand on
    assert t.tile == (12, 4) and t.steps == 1


def test_a_held_side_named_from_old_sidecars_loads():
    h = _Held.from_json([2, "up", [11, 4], 123, 13, 146, 8, 1, 8, 0])
    assert (h.cls, h.ident, h.tile, h.shown) == (2, "up", (11, 4), 13)


# --- the real game ------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


def _follow(a, limit: int) -> tuple[list[str], int | None]:
    """Act on nothing but the target line until Oak speaks: the lines, and the act he spoke in."""
    lines = []
    for _ in range(limit):
        a.observe()
        t = a.last_target
        if t is None:
            break
        lines.append(t.text)
        r = a.act([WalkTo(*t.tile)] + ([Press(Button[t.press.upper()])] if t.press else []), auto_advance_text=True)
        if any("OAK:" in s for s in r.seen_text):
            return lines, len(lines)
    return lines, None


@pytest.mark.rom
def test_rom_from_turn_100_the_walker_sees_the_north_edge_from_two_steps_and_meets_oak(adapter):
    adapter.resume(FIX / "gemma26_turn100.state")
    lines, met = _follow(adapter, 8)
    assert met == 3, lines
    assert lines == [
        "The north side of this place has not been seen: (12,6), 12 steps from here (north of you), brings more "
        "of it into view.",
        "The north side of this place has not been seen: (12,4), 2 steps from here (north of you), brings more "
        "of it into view.",
        "A way out of here you have not used: the north edge at x=12..13, 4 steps from here to (12,0) (north of "
        "you), then UP crosses it.",
    ]
    assert adapter.observe().location == "Pallet Town - Professor Oak's Lab"


def _where(a):
    facts, _ = a.executor.facts()
    return (facts.snapshot.x, facts.snapshot.y), facts.mode


def _below_the_lab_sign(a):
    """The turn-150 checkpoint (in Oak's lab), then out and to (16,17), below the sign at (16,16) the
    memory has read 3 times."""
    a.resume(FIX / "gemma26_turn150.state")
    a.observe()
    a.act([WalkTo(6, 12), Press(Button.DOWN)], auto_advance_text=True)
    for _ in range(3):
        a.act([WalkTo(16, 17)], auto_advance_text=True)
        if _where(a)[0] == (16, 17):
            break
    assert _where(a) == ((16, 17), "overworld")
    assert a.explorer.maps["3.0"].sign_reads[(16, 16)].reads >= 1


def _both(a, actions, *, auto=True):
    snap = a.bridge.state_bytes()
    settled = (a.executor.settled, a.executor.last_settle)
    memory = json.dumps(a.explorer.to_json())

    def back():
        a.bridge.load_state_bytes(snap)
        a.executor.settled, a.executor.last_settle = settled
        a.explorer.reset()
        a.explorer.merge_json(json.loads(memory))
        a.explorer.forget_position()
        a.observe()
    back()
    off = a.act(actions, auto_advance_text=auto)
    off_at = _where(a)
    back()
    on = a.act(actions, auto_advance_text=auto, walk_around=WalkAround())
    on_at = _where(a)
    back()
    return off, off_at, on, on_at


def _same(x: ActResult, y: ActResult) -> bool:
    return (x.executed, x.stop_event, x.feedback, x.frames, x.seen_text) == \
           (y.executed, y.stop_event, y.feedback, y.frames, y.seen_text)


@pytest.mark.rom
def test_rom_a_sign_read_before_is_walked_around(adapter):
    _below_the_lab_sign(adapter)
    off, off_at, on, on_at = _both(adapter, [Press(Button.UP, 2)])
    assert off.feedback == ("Pressed UP: walked into the sign at (16,16) and read it, without moving. The text was "
                            "advanced for you (1 box), and you can move again.")
    assert off_at == ((16, 17), "overworld") and off.stop_event == "mode_changed"
    assert on.feedback == ("Pressed UP: walked into the sign at (16,16) and read it, without moving, then its text "
                           "was closed and you were walked around the sign to (16,15) in 8 steps. The text was "
                           "advanced for you (1 box), and you can move again.")
    assert on_at == ((16, 15), "overworld") and on.stop_event is None
    assert on.executed == (Button.UP, WalkTo(16, 15)) and on.seen_text == off.seen_text
    (d,) = on.details["detours"]
    assert (d["ended"], d["sign"], d["way"], d["cap"]) == ("arrived", [16, 16], 8, 8)
    assert on.details["auto_advance"]["presses"] == 1 and on.details["auto_advance"]["boxes"] == 1
    # The rest of the answer runs after the way around.
    off, _, on, on_at = _both(adapter, [Press(Button.UP, 3), Press(Button.A)])
    assert on.executed == (Button.UP, WalkTo(16, 14), Button.A) and on_at == ((16, 14), "overworld")


@pytest.mark.rom
def test_rom_up_x4_toward_the_lab_door_is_refused_and_told(adapter):
    """Turns 168 to 179: the run would have ended on the door at (16,13)."""
    _below_the_lab_sign(adapter)
    off, off_at, on, on_at = _both(adapter, [Press(Button.UP, 4)])
    assert on.feedback == off.feedback + (" You were not walked around the sign: (16,13), where these presses would "
                                          "have ended had nothing been in the way, is a door, and a way around never "
                                          "goes through one.")      # WP7.39: "had nothing been in the way"
    assert _same(off, dataclasses.replace(on, feedback=off.feedback)) and off_at == on_at == ((16, 17), "overworld")
    assert on.details["detours"][0]["refusal"] == "end_not_standable"


@pytest.mark.rom
def test_rom_a_first_reading_a_last_press_and_no_auto_advance_change_nothing(adapter):
    _below_the_lab_sign(adapter)
    adapter.explorer.maps["3.0"].sign_reads.pop((16, 16))          # never read: a first reading stays one
    off, off_at, on, on_at = _both(adapter, [Press(Button.UP, 2)])
    assert _same(off, on) and off_at == on_at and "detours" not in on.details
    _below_the_lab_sign(adapter)
    off, off_at, on, on_at = _both(adapter, [Press(Button.UP)])      # the run's last press: meant
    assert _same(off, on) and off_at == on_at and "detours" not in on.details
    off, off_at, on, on_at = _both(adapter, [Press(Button.UP, 2)], auto=False)   # the text stays open
    assert _same(off, on) and off_at == on_at and "detours" not in on.details
