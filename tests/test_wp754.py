"""WP7.54: a stop is forgotten only when a flag or var that decides it changes (the user's decision of Dec 6,
2026).

In the Qwen 4 35B game (``runs/20261206-070609_*``) Daisy handing over the Town Map at turn 5240 changed the
story (``evidence.stop_story``: one flag more, a var) and ``Explorer.update`` forgot every stop on every map:
Route 23's Cascade Badge guard row, met again at turn 5223, and the locked Viridian Gym door's stop. The door was
then named unused from turn 5246, and Route 23's north came back. Now each stop keeps the values of its coord
events' trigger vars and of the flags and vars their scripts read (``stopwatch``), and goes only when one of
them changes or its event no longer fires.

Replayed (turns 5201 to 5310 from the turn-5200 checkpoint with the logged actions): the old code names Route
23's north or the door (36,10) on 25 prompts of turns 5241 to 5310; this code on none after the row was met
again at turn 5223 (the row is firm from then, met twice in a row, and its five tiles are closed together:
``_StopWays.behind``).

The save ``tests/fixtures/wp754/qwen4_turn5239.state`` is that checkpoint replayed through turn 5239 (in the
Rival's House, the Town Map not yet given), saved with this code's sidecar.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from harness.core.reply import action_from_json
from harness.gen3.explore import Explorer, MapMemory

FIX = Path(__file__).resolve().parent / "fixtures" / "wp754"
ROW = [(10, 148), (11, 148), (12, 148), (13, 149), (14, 149)]


# --- the explorer, with a stand-in reader -----------------------------------------------------

class _Watch:
    """(map key, tile) -> (values, fires), from a table a test edits."""

    def __init__(self):
        self.table: dict[tuple[str, tuple[int, int]], tuple[dict[int, int], bool] | None] = {}

    def __call__(self, key, tile):
        return self.table.get((key, tile))


def _explorer() -> Explorer:
    ex = Explorer()
    ex.maps["1.1"] = MapMemory("1.1", "Here", 20, 20)
    ex.maps["1.2"] = MapMemory("1.2", "There", 20, 20)
    return ex


def _step(ex: Explorer, story, watch, key="1.1", xy=(1, 1)):
    ex.begin_act()
    ex.update(key, ex.maps[key].name, *xy, None, None, None, story=story, watch=watch)


def test_a_stop_is_kept_through_a_story_change_that_does_not_touch_it():
    ex, w = _explorer(), _Watch()
    w.table[("1.2", (5, 5))] = ({0x821: 0, 0x405F: 1}, True)
    w.table[("1.2", (6, 6))] = ({0x405A: 0}, True)
    _step(ex, "a", w, key="1.2", xy=(5, 6))
    ex._stopped(ex.maps["1.2"], (5, 5), "You can pass here only if you have the CASCADEBADGE.")
    ex._stopped(ex.maps["1.2"], (6, 6), "VIRIDIAN GYM's doors are locked...")
    _step(ex, "a", w)
    _step(ex, "b", w)                          # the Town Map: the story moved, nothing these stops read
    assert sorted(ex.maps["1.2"].stops) == [(5, 5), (6, 6)]
    w.table[("1.2", (5, 5))] = ({0x821: 1, 0x405F: 1}, True)    # the Cascade Badge
    _step(ex, "c", w)
    assert sorted(ex.maps["1.2"].stops) == [(6, 6)]
    w.table[("1.2", (6, 6))] = ({0x405A: 0}, False)             # its event no longer fires
    _step(ex, "c", w)
    assert not ex.maps["1.2"].stops


def test_values_are_taken_again_in_the_act_the_stop_was_met():
    """The guard who recognises the badge sets his scene var after his message: the values taken while the
    message was up are replaced by those at the end of the act, and from the next act the stop goes."""
    ex, w = _explorer(), _Watch()
    w.table[("1.1", (2, 2))] = ({0x405F: 1}, True)
    _step(ex, "a", w, xy=(2, 3))
    ex.update("1.1", "Here", 2, 2, None, None, "up", dialog=True, text="Oh! That's the BOULDERBADGE!",
              story="a", watch=w)                       # the step onto (2,2) started the message
    assert ex.maps["1.1"].stop_watch[(2, 2)] == {0x405F: 1}
    w.table[("1.1", (2, 2))] = ({0x405F: 2}, False)
    ex.update("1.1", "Here", 2, 2, None, None, None, dialog=True, text="Oh! That's the BOULDERBADGE!",
              story="a", watch=w)                       # same act, the scene set its var
    assert ex.maps["1.1"].stop_watch[(2, 2)] == {0x405F: 2}
    assert (2, 2) in ex.maps["1.1"].stops
    _step(ex, "b", w)
    assert not ex.maps["1.1"].stops


def test_a_stop_nothing_readable_decides_goes_with_the_story():
    ex, w = _explorer(), _Watch()
    w.table[("1.1", (3, 3))] = ({0x4061: 0}, False)    # an event there, but it does not fire: not its stop
    _step(ex, "a", w)
    ex._stopped(ex.maps["1.1"], (3, 3), "a message")
    ex._stopped(ex.maps["1.1"], (4, 4), "another")      # no coord event at all (watch gives None)
    assert ex.maps["1.1"].stop_watch == {(3, 3): None, (4, 4): None}
    _step(ex, "a", w)
    assert sorted(ex.maps["1.1"].stops) == [(3, 3), (4, 4)]
    _step(ex, "b", w)
    assert not ex.maps["1.1"].stops


def test_without_a_reader_every_stop_goes_with_the_story_as_before():
    ex = _explorer()
    _step(ex, "a", None)
    ex._stopped(ex.maps["1.2"], (5, 5), "a")
    _step(ex, "a", None)
    assert ex.maps["1.2"].stops
    _step(ex, "b", None)
    assert not ex.maps["1.2"].stops


def test_a_memory_saved_before_takes_the_values_at_the_first_reading():
    ex, w = _explorer(), _Watch()
    _step(ex, "a", None)
    ex._stopped(ex.maps["1.2"], (5, 5), "a")              # met without a reader: no values
    data = ex.to_json()
    assert "stop_watch" not in data["maps"]["1.2"]
    again = Explorer()
    again.merge_json(json.loads(json.dumps(data)))
    w.table[("1.2", (5, 5))] = ({0x821: 0}, True)
    again.maps["1.1"] = MapMemory("1.1", "Here", 20, 20)
    _step(again, "b", w)                                   # the first reading after the load: values taken
    assert again.maps["1.2"].stop_watch == {(5, 5): {0x821: 0}}
    _step(again, "c", w)
    assert (5, 5) in again.maps["1.2"].stops
    round_trip = Explorer()
    round_trip.merge_json(json.loads(json.dumps(again.to_json())))
    assert round_trip.maps["1.2"].stop_watch == {(5, 5): {0x821: 0}}


# --- the ROM ----------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


@pytest.mark.rom
def test_what_decides_the_stops_met_so_far(bridge):
    from harness.gen3.profiles import profile_for
    from harness.gen3.stopwatch import stop_watch
    p = profile_for(bridge)
    v, f = p.var_id, p.flag_id
    for tile in ROW:
        w = stop_watch(bridge, p, "3.42", tile)             # Route 23, the Cascade Badge guard
        assert w.ids == {v("VAR_MAP_SCENE_ROUTE23"), f("FLAG_BADGE02_GET")}
        assert w.triggers == ((v("VAR_MAP_SCENE_ROUTE23"), 1),)
    assert stop_watch(bridge, p, "3.1", (36, 11)).ids == {v("VAR_MAP_SCENE_VIRIDIAN_CITY_GYM_DOOR")}
    assert stop_watch(bridge, p, "3.1", (22, 11)).ids == {v("VAR_MAP_SCENE_VIRIDIAN_CITY_OLD_MAN")}
    # the Boulder Badge guard in the Route 22 gate shares Route 23's scene var
    assert stop_watch(bridge, p, "28.0", (7, 2)).ids == {v("VAR_MAP_SCENE_ROUTE23"), f("FLAG_BADGE01_GET")}
    assert stop_watch(bridge, p, "3.0", (13, 1)).ids == {v("VAR_MAP_SCENE_PALLET_TOWN_OAK")}
    lab = stop_watch(bridge, p, "4.3", (7, 8)).ids              # Oak's lab: "Hey! Don't go away yet!"
    assert v("VAR_MAP_SCENE_PALLET_TOWN_PROFESSOR_OAKS_LAB") in lab and v("VAR_STARTER_MON") in lab
    # the Pewter Museum's fee is decided by the money, the S.S. Anne check by the bag: the story rule
    assert stop_watch(bridge, p, "6.0", (12, 5)) is None
    assert stop_watch(bridge, p, "3.5", (22, 33)) is None
    assert stop_watch(bridge, p, "3.1", (20, 20)) is None        # no coord event there


@pytest.fixture(scope="module")
def adapter(bridge):
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(bridge, map_style="rays", menu_choice=True, choice_types=False)


def _act(adapter, *items):
    r = adapter.act([action_from_json(i, "actions") for i in items], auto_advance_text=True)
    return r, adapter.observe()


def _daisy(adapter, path):
    adapter.resume(path)
    o = adapter.observe()
    assert o.location == "Pallet Town - Rival's House"
    assert sorted(adapter.explorer.maps["3.42"].stops) == ROW
    assert list(adapter.explorer.maps["3.1"].stops) == [(36, 11)]
    r, o = _act(adapter, {"walk_to": [5, 4]}, {"button": "A", "count": 1})     # turn 5240
    assert "Town Map" in r.feedback
    r, o = _act(adapter, {"walk_to": [4, 8]})                                  # turn 5241
    assert o.location == "Pallet Town"
    assert sorted(adapter.explorer.maps["3.42"].stops) == ROW
    assert adapter.explorer.active_stops("3.42") == sorted(ROW, key=lambda t: (t[1], t[0]))
    assert list(adapter.explorer.maps["3.1"].stops) == [(36, 11)]
    assert "(36,10)" not in (o.target_text or "")


@pytest.mark.rom
def test_the_town_map_does_not_clear_the_guard_row_or_the_gym_door(adapter):
    _daisy(adapter, FIX / "qwen4_turn5239.state")


@pytest.mark.rom
def test_a_memory_saved_before_keeps_its_stops_too(adapter, tmp_path):
    for suffix in ("", ".adapter.json"):
        shutil.copy(FIX / f"qwen4_turn5239.state{suffix}", tmp_path / f"old.state{suffix}")
    side = tmp_path / "old.state.adapter.json"
    data = json.loads(side.read_text())
    for m in data["exploration"]["maps"].values():
        m.pop("stop_watch", None)
    side.write_text(json.dumps(data))
    _daisy(adapter, tmp_path / "old.state")


@pytest.mark.rom
def test_the_badge_the_guard_checks_clears_his_row_and_only_his(adapter):
    adapter.resume(FIX / "qwen4_turn5239.state")
    adapter.observe()
    assert "off → on" in adapter.operator_command("flag FLAG_BADGE02_GET on")    # in memory only
    _act(adapter, {"button": "B", "count": 1})
    assert not adapter.explorer.maps["3.42"].stops
    assert list(adapter.explorer.maps["3.1"].stops) == [(36, 11)]
    assert "0 → 1" in adapter.operator_command("var VAR_MAP_SCENE_VIRIDIAN_CITY_GYM_DOOR 1")
    _act(adapter, {"button": "B", "count": 1})
    assert not adapter.explorer.maps["3.1"].stops


@pytest.mark.rom
def test_reading_the_values_is_cheap(adapter):
    import time
    adapter.resume(FIX / "qwen4_turn5239.state")
    adapter.observe()
    watch = adapter._stop_watch()
    watch("3.42", (10, 148))                     # the walk of the script, once per ROM
    t0 = time.perf_counter()
    for _ in range(200):
        watch = adapter._stop_watch()
        for t in ROW:
            watch("3.42", t)
        watch("3.1", (36, 11))
    per_reading = (time.perf_counter() - t0) / 200
    assert per_reading < 0.002, per_reading


# --- the bench's M2 saves (the second part) ----------------------------------------------------

BENCH = Path(__file__).resolve().parents[1] / "states" / "bench"
PAIRS = (("m1_moon_memory", "m2_moon_memory"), ("m1c_moon_corrected", "m2c_moon_corrected"),
         ("m1f_moon_no_knowledge", "m2f_moon_no_knowledge"))


def test_the_m2_saves_are_the_m1_saves_with_the_gym_door_stop():
    for m1, m2 in PAIRS:
        for suffix in ("", ".knowledge.json", ".loop.json"):
            assert (BENCH / f"{m1}.state{suffix}").read_bytes() == (BENCH / f"{m2}.state{suffix}").read_bytes(), m2
        a = json.loads((BENCH / f"{m1}.state.adapter.json").read_text())
        b = json.loads((BENCH / f"{m2}.state.adapter.json").read_text())
        viridian_a, viridian_b = a["exploration"]["maps"].pop("3.1"), b["exploration"]["maps"].pop("3.1")
        assert a == b, m2
        assert {k: v for k, v in viridian_b.items() if not k.startswith("stop")} == viridian_a
        acts = b["exploration"]["acts"]
        assert viridian_b["stops"] == [[36, 11, acts]]
        stop = MapMemory.from_json("3.1", viridian_b)
        assert stop.stop_info[(36, 11)].text == "VIRIDIAN GYM's doors are locked…"
        assert stop.stop_info[(36, 11)].times == 2
        assert stop.stop_info[(36, 11)].behind == {(35, 11)}
        assert stop.stop_watch == {(36, 11): {0x405A: 0}}      # VAR_MAP_SCENE_VIRIDIAN_CITY_GYM_DOOR


def test_the_m2_tests_are_the_m1_tests_on_the_m2_saves():
    from harness.gen3.scenarios import bench_table
    table = bench_table()
    for one, two in (("M1", "M2"), ("M1C", "M2C"), ("M1F", "M2F")):
        a, b = table[one], table[two]
        assert b.group == a.group == "memory" and b.memory and a.memory
        assert b.scenario.pass_milestone == a.scenario.pass_milestone
        assert b.scenario.budget_turns == a.scenario.budget_turns
        assert b.scenario.record_milestones == a.scenario.record_milestones
        assert b.scenario.state_path.name == a.scenario.state_path.name.replace("m1", "m2", 1)


@pytest.mark.rom
def test_from_the_m2_save_the_door_is_no_target_from_afar(adapter, monkeypatch):
    monkeypatch.setattr("harness.gen3.explore.NEAR_EXITS", 10 ** 6)   # WP7.89: far places named, as when written
    adapter.resume(BENCH / "m1c_moon_corrected.state")
    o = adapter.observe()
    assert o.location == "Pewter City"
    assert "the door at (36,10) has not been used" in (o.target_text or "")       # before
    adapter.resume(BENCH / "m2c_moon_corrected.state")
    o = adapter.observe()
    assert o.location == "Pewter City"
    assert "(36,10)" not in (o.target_text or "")
    for _ in range(10):
        o = _act(adapter, {"go_to": "Route 3"})[1]
        for _ in range(60):
            if o.mode != "battle":
                break
            o = _act(adapter, {"button": "A", "count": 1})[1]
        if o.location == "Route 3":
            break
    assert o.location == "Route 3"
    texts = " ".join(getattr(o, f) or "" for f in ("target_text", "untried_text", "untried_reach_text",
                                                    "explored_text", "explored_reach_text"))
    assert "(36,10)" not in texts
