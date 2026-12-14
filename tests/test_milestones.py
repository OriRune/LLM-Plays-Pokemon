"""WP2.6: milestones (harness/gen3/milestones.py) and the scenario table (harness/gen3/scenarios.py).

Without the ROM: the latch semantics and the signal logic on made-up snapshots.

With the ROM (marked ``rom``): every scenario's start state against its pass milestone, and real
transitions driven in the emulator with the facts read on every frame, so a milestone is
checked at the frame it fires and not only when the game has settled:

- S1's bedroom out of the front door: ``left_house`` fires exactly once, on the frame the map
  becomes Pallet Town;
- ``fx_yes_no`` through Oak's scene: ``starter_obtained``, on the frame the starter is in the party;
- ``fx_rival_battle_menu`` to the end of the battle: ``rival_battle_done`` once, after the battle;
- the fixture chain (Route 1 to the Viridian Mart to the lab): ``reached_viridian_city``,
  ``parcel_obtained`` at the frame the parcel enters the bag, ``pokedex_obtained``.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import Button as K
from harness.core.interfaces import Scenario
from harness.gen3.milestones import MILESTONES, MilestoneTracker, current_milestones
from harness.gen3.profiles import FIRERED_US_V10 as PROFILE
from harness.gen3.scenarios import ROOT as PROJECT_ROOT
from harness.gen3.scenarios import BENCH, find_scenario, scenario_table

ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"
FIXTURES = ROOT / "tests" / "fixtures" / "reader"


# --------------------------------------------------------------------------------------
# Without the ROM
# --------------------------------------------------------------------------------------


def _snapshot(map_id=(4, 1), starter=False, rival=False, parcel=False, dex=False, badge=False):
    story = SimpleNamespace(starter_chosen=starter, rival_battle_done=rival, parcel_obtained=parcel,
                            has_pokedex=dex)
    return SimpleNamespace(map_group=map_id[0], map_num=map_id[1], story=story,
                           badges=(badge,) + (False,) * 7)


PALLET, VIRIDIAN, VIRIDIAN_MART, PEWTER, ROUTE1, LAB = (3, 0), (3, 1), (5, 3), (3, 2), (3, 19), (4, 3)


def test_start_of_the_game_has_nothing():
    assert current_milestones(_snapshot((4, 1)), PROFILE) == frozenset()
    assert current_milestones(_snapshot((4, 0)), PROFILE) == frozenset()  # downstairs is not outdoors


def test_left_house_is_outdoors_in_pallet_town():
    assert current_milestones(_snapshot(PALLET), PROFILE) == {"left_house"}
    assert current_milestones(_snapshot((4, 2)), PROFILE) == {"left_house"}  # the rival's house: out of ours
    assert current_milestones(_snapshot(LAB), PROFILE) == {"left_house"}
    assert current_milestones(_snapshot((99, 99)), PROFILE) == frozenset()  # not a known map (a read gone wrong)


def test_signals_each_milestone():
    assert current_milestones(_snapshot(LAB, starter=True), PROFILE) == {"left_house", "starter_obtained"}
    assert "rival_battle_done" in current_milestones(_snapshot(LAB, starter=True, rival=True), PROFILE)
    assert current_milestones(_snapshot(VIRIDIAN), PROFILE) == {"left_house", "reached_viridian_city"}
    assert "reached_viridian_city" in current_milestones(_snapshot(VIRIDIAN_MART), PROFILE)  # a building in it
    assert "parcel_obtained" in current_milestones(_snapshot(ROUTE1, parcel=True), PROFILE)
    assert "pokedex_obtained" in current_milestones(_snapshot(LAB, dex=True), PROFILE)
    assert "reached_pewter_city" in current_milestones(_snapshot(PEWTER), PROFILE)
    assert "reached_pewter_city" in current_milestones(_snapshot((6, 2)), PROFILE)  # the gym is in Pewter
    assert "boulder_badge" in current_milestones(_snapshot((6, 2), badge=True), PROFILE)


def test_later_steps_imply_earlier_places_for_start_states():
    """A start state that is later in the story has been through the earlier places."""
    assert current_milestones(_snapshot(ROUTE1, badge=True), PROFILE) == frozenset(MILESTONES) - {
        "starter_obtained", "rival_battle_done", "parcel_obtained", "pokedex_obtained"}
    # Not the reverse: reaching Viridian says nothing about the starter.
    assert "starter_obtained" not in current_milestones(_snapshot(VIRIDIAN), PROFILE)


def test_every_milestone_name_is_snake_case_and_listed_once():
    assert len(set(MILESTONES)) == len(MILESTONES) == 8
    assert all(m == m.lower() and " " not in m for m in MILESTONES)


def test_tracker_latches_in_order_reached():
    t = MilestoneTracker()
    t.reset()
    assert t.update([]) == []
    assert t.update({"left_house"}) == ["left_house"]
    assert t.update({"left_house"}) == []  # not reported twice
    assert t.update(set()) == []  # condition no longer true (back indoors): still reached
    assert t.reached == ("left_house",)
    assert t.update({"starter_obtained", "left_house"}) == ["starter_obtained"]
    assert t.is_reached("left_house") and not t.is_reached("pokedex_obtained")
    assert t.reached == ("left_house", "starter_obtained")


def test_tracker_orders_simultaneous_milestones_canonically():
    t = MilestoneTracker()
    t.reset()
    assert t.update({"parcel_obtained", "reached_viridian_city", "left_house"}) == [
        "left_house", "reached_viridian_city", "parcel_obtained"]
    assert t.reached == ("left_house", "reached_viridian_city", "parcel_obtained")


def test_tracker_start_state_milestones_are_not_reached_in_the_trial():
    t = MilestoneTracker()
    start = {"left_house", "starter_obtained"}
    t.reset(start)
    assert t.at_start == start
    assert t.reached == ()
    assert t.update(start) == []  # nothing is "newly reached at turn 0"
    assert t.update(start | {"rival_battle_done"}) == ["rival_battle_done"]
    assert t.reached == ("rival_battle_done",)
    assert t.all_true() == ("left_house", "starter_obtained", "rival_battle_done")
    assert not t.is_reached("left_house")  # handed over by the scenario, not earned


def test_tracker_reset_clears_the_trial():
    t = MilestoneTracker()
    t.reset()
    t.update({"left_house"})
    t.reset()
    assert t.reached == () and t.at_start == frozenset()
    assert t.update({"left_house"}) == ["left_house"]


# --------------------------------------------------------------------------------------
# The scenario table (no ROM needed for its shape)
# --------------------------------------------------------------------------------------

SPEC_TABLE = {
    # name: (state file, pass milestone, budget in turns)
    "s1_leave_home": ("s1_bedroom", "left_house", 100),
    "s2_get_starter": ("s2_pallet_outdoors", "starter_obtained", 300),
    "s3_first_battle": ("s3_lab_starter_chosen", "rival_battle_done", 100),
    "s4_pokedex": ("s4_lab_after_rival", "pokedex_obtained", 1000),
    "s5_first_badge": ("s5_viridian_pokedex", "boulder_badge", 5000),
    "open_run": ("s1_bedroom", None, None),  # budget set per run
}


def test_scenario_table_matches_the_spec():
    table = scenario_table()
    assert list(table)[:len(SPEC_TABLE)] == list(SPEC_TABLE)
    assert list(table)[len(SPEC_TABLE):] == ["s0_new_game", "new_game_run"] + [t.scenario.name for t in BENCH]   # S0 (WP7.40), WP8.63, the bench (WP5.4)
    for name, (state, milestone, budget) in SPEC_TABLE.items():
        s = table[name]
        assert isinstance(s, Scenario) and s.name == name
        assert s.state_path == PROJECT_ROOT / "states" / "firered" / f"{state}.state"
        assert s.pass_milestone == milestone
        if budget is not None:
            assert s.budget_turns == budget
        assert s.description
    assert all(table[n].pass_milestone in MILESTONES for n in SPEC_TABLE if table[n].pass_milestone)


def test_scenario_paths_do_not_depend_on_the_working_directory(tmp_path, monkeypatch):
    before = {n: s.state_path for n, s in scenario_table().items()}
    monkeypatch.chdir(tmp_path)
    assert {n: s.state_path for n, s in scenario_table().items()} == before
    assert all(p.is_absolute() for p in before.values())


def test_find_scenario_accepts_short_ids():
    assert find_scenario("S1").name == "s1_leave_home"
    assert find_scenario("s5").name == "s5_first_badge"
    assert find_scenario("open").name == "open_run"
    assert find_scenario("s3_first_battle").name == "s3_first_battle"
    with pytest.raises(KeyError, match="known"):
        find_scenario("s9")


def test_the_existing_start_states_are_named_in_the_readme():
    for scenario in scenario_table().values():
        if scenario.name != "s5_first_badge":  # created by another package; may not exist yet
            assert scenario.state_path.is_file(), scenario.state_path


# --------------------------------------------------------------------------------------
# With the ROM
# --------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


@pytest.fixture(scope="module")
def helpers():
    """The scripting helpers of the fixture builder: pathfinding over the live map grid and the waits."""
    for path in (ROOT, ROOT / "tools", FIXTURES):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    import build_reader_states as brs
    import build_states as bs
    return brs, bs


class Watch:
    """Reads the facts after every frame the bridge steps, feeds a tracker and records when milestones fire.

    ``events`` holds ``(frame, new milestones, facts)``. The bridge's ``step`` is replaced for the
    duration (``press`` calls it), so this sees every frame, not only the settled ones."""

    def __init__(self, bridge, tracker=None):
        from harness.gen3.facts import read_facts
        self.bridge, self.read = bridge, read_facts
        self.tracker = tracker or MilestoneTracker()
        self.events = []
        self.frames = 0

    def __enter__(self):
        self._step = self.bridge.step
        self.tracker.reset(self.read(self.bridge, PROFILE).milestones_now)
        self.bridge.step = self._stepper
        return self

    def __exit__(self, *exc):
        self.bridge.step = self._step

    def _stepper(self, frames=1):
        for _ in range(frames):
            self._step(1)
            self.frames += 1
            facts = self.read(self.bridge, PROFILE)
            new = self.tracker.update(facts.milestones_now)
            if new:
                self.events.append((self.frames, tuple(new), facts))

    def fired(self, name):
        return [e for e in self.events if name in e[1]]


@pytest.mark.rom
@pytest.mark.parametrize("name", list(SPEC_TABLE))
def test_pass_milestone_is_not_true_in_the_start_state(bridge, name):
    from harness.gen3.facts import read_facts
    scenario = scenario_table()[name]
    if not scenario.state_path.is_file():
        pytest.skip(f"{scenario.state_path.name} has not been created yet")
    bridge.load_state(scenario.state_path)
    now = read_facts(bridge, PROFILE).milestones_now
    if scenario.pass_milestone:
        assert scenario.pass_milestone not in now
    expected = {
        "s1_leave_home": set(),
        "s2_get_starter": {"left_house"},
        "s3_first_battle": {"left_house", "starter_obtained"},
        "s4_pokedex": {"left_house", "starter_obtained", "rival_battle_done"},
        "s5_first_badge": {"left_house", "starter_obtained", "rival_battle_done", "reached_viridian_city",
                           "parcel_obtained", "pokedex_obtained"},
        "open_run": set(),
    }[name]
    assert set(now) == expected
    tracker = MilestoneTracker()
    tracker.reset(now)
    assert tracker.update(now) == [] and tracker.reached == ()  # nothing newly reached at turn 0


@pytest.mark.rom
def test_s1_out_of_the_front_door_fires_left_house_once(bridge, helpers, tmp_path):
    brs, bs = helpers
    g = bs.Game(bridge, tmp_path)
    bridge.load_state(STATES / "s1_bedroom.state")
    with Watch(bridge) as watch:
        brs.go(g, (10, 2))
        g.press(K.RIGHT)
        brs.settle(g)
        g.press(K.LEFT)  # back onto the stairs tile
        brs.settle(g)
        g.press(K.LEFT)  # the stairs warp when pressed toward from the tile itself
        brs.settle(g)
        assert g.pos()[2:] == (4, 0)
        assert watch.events == []  # downstairs is not outdoors
        brs.go(g, (4, 8))
        g.press(K.DOWN)
        brs.settle(g)
        g.press(K.DOWN)  # walking on outdoors changes nothing more
        brs.settle(g)
    assert g.pos()[2:] == (3, 0)
    assert len(watch.events) == 1
    frame, new, facts = watch.events[0]
    assert new == ("left_house",)
    # The frame the map becomes Pallet Town: the player stands in the doorway, the screen is still
    # fading in (AGENTS.md, "Leaving a house").
    assert (facts.snapshot.map_group, facts.snapshot.map_num) == (3, 0)
    assert facts.location == "Pallet Town"
    assert facts.mode_state.detail == "transition"
    assert watch.tracker.reached == ("left_house",)


@pytest.mark.rom
def test_yes_at_oaks_box_fires_starter_obtained_when_it_joins_the_party(bridge, helpers, tmp_path):
    brs, bs = helpers
    g = bs.Game(bridge, tmp_path)
    bridge.load_state(STATES / "fx_yes_no.state")
    assert g.party_count() == 0
    with Watch(bridge) as watch:
        g.press(K.A)  # YES
        for _ in range(40):  # on through Oak's text until the Pokémon is in the party (not as far as the nickname box)
            if g.party_count() == 1:
                break
            g.press(K.A)
        g.step(30)
    fired = watch.fired("starter_obtained")
    assert len(fired) == 1 and fired[0][1] == ("starter_obtained",)
    facts = fired[0][2]
    assert facts.snapshot.party_count == 1 and len(facts.party) == 1  # the Pokémon is there on that frame
    assert facts.party[0].species == "Charmander"
    assert watch.tracker.reached == ("starter_obtained",)  # nothing else on the way (still in the lab)


@pytest.mark.rom
def test_rival_battle_to_the_end_fires_rival_battle_done_once(bridge, helpers, tmp_path):
    brs, bs = helpers
    g = bs.Game(bridge, tmp_path)
    bridge.load_state(STATES / "fx_rival_battle_menu.state")
    with Watch(bridge) as watch:
        for _ in range(400):
            if g.free():
                break
            g.press(K.A)  # FIGHT, then the first move, then through the messages
        assert g.free()
    fired = watch.fired("rival_battle_done")
    assert len(fired) == 1 and fired[0][1] == ("rival_battle_done",)
    facts = fired[0][2]
    assert facts.mode != "battle"  # the battle is over by then (the rival has to leave first)
    assert facts.snapshot.last_battle_outcome == "won"
    assert watch.tracker.reached == ("rival_battle_done",)
    # And never during the battle: nothing was reported while the battle ran.
    assert min(e[0] for e in watch.events) > 30


@pytest.mark.rom
def test_a_lost_rival_battle_counts_too(bridge):
    from harness.gen3.facts import read_facts
    bridge.load_state(FIXTURES / "rival_lost.state")
    facts = read_facts(bridge, PROFILE)
    assert facts.snapshot.last_battle_outcome == "lost"
    assert "rival_battle_done" in facts.milestones_now


@pytest.mark.rom
def test_fixture_chain_latches_viridian_parcel_and_pokedex(bridge):
    """The fixture states in story order, as a trial would pass through them."""
    from harness.gen3.facts import read_facts

    def now(path):
        bridge.load_state(path)
        return read_facts(bridge, PROFILE)

    t = MilestoneTracker()
    t.reset(now(FIXTURES / "r1_potion.state").milestones_now)
    assert t.at_start == {"left_house", "starter_obtained", "rival_battle_done"}
    assert t.update(now(FIXTURES / "viridian_mart_parcel.state").milestones_now) == [
        "reached_viridian_city", "parcel_obtained"]
    assert t.update(now(FIXTURES / "lab_with_parcel.state").milestones_now) == []
    assert t.update(now(FIXTURES / "lab_pokedex.state").milestones_now) == ["pokedex_obtained"]
    # The parcel is gone from the bag by now, but parcel_obtained stays reached.
    delivered = now(FIXTURES / "lab_pokedex.state")
    assert not delivered.snapshot.story.parcel_in_bag and "parcel_obtained" in delivered.milestones_now
    assert t.update(now(FIXTURES / "viridian_pokedex.state").milestones_now) == []
    assert t.reached == ("reached_viridian_city", "parcel_obtained", "pokedex_obtained")


@pytest.mark.rom
def test_driven_chain_parcel_and_pokedex_at_the_frame_they_happen(bridge, helpers, tmp_path):
    """Replay the fixture builder's stages with the facts read on every frame."""
    brs, bs = helpers
    from harness.gen3.reader import ITEM_OAKS_PARCEL, Reader
    g = bs.Game(bridge, tmp_path)
    bridge.load_state(FIXTURES / "r1_potion.state")
    reader = Reader(bridge, PROFILE)
    with Watch(bridge) as watch:
        for stage in (brs.stage_viridian_mart_parcel, brs.stage_lab_with_parcel, brs.stage_lab_pokedex):
            g.stage = stage.__name__
            stage(g)
    assert [e[1] for e in watch.events] == [("reached_viridian_city",), ("parcel_obtained",),
                                            ("pokedex_obtained",)]
    viridian, parcel, dex = (e[2] for e in watch.events)
    assert (viridian.snapshot.map_group, viridian.snapshot.map_num) == (3, 1)
    # parcel_obtained is set on the frame the parcel enters the bag.
    assert viridian.snapshot.story.parcel_in_bag is False
    assert parcel.snapshot.story.parcel_in_bag is True
    assert parcel.location == "Viridian City - Mart"
    assert dex.snapshot.story.has_pokedex and dex.location == "Pallet Town - Professor Oak's Lab"
    assert reader.item_count(ITEM_OAKS_PARCEL) == 0  # delivered; still reached
    assert watch.tracker.reached == ("reached_viridian_city", "parcel_obtained", "pokedex_obtained")
