"""WatchedBridge: frames to a sink, paced to a speed, and no effect on the emulator.

Most tests use a fake inner bridge and a fake clock (no sleeping, no ROM). The ``rom``
tests run the real emulator with and without the wrapper and compare the results byte
for byte: that is the proof that the pacing sleep changes nothing in the game.
"""
from __future__ import annotations

import json
from dataclasses import replace

import pytest
from PIL import Image

from harness.core.config import parse_config
from harness.core.interfaces import Bridge, Button, Scenario
from harness.core.loop import run_trial
from harness.core.runlog import RunLog, read_trial
from harness.emu.watched import DEFAULT_HOLD_FRAMES, DEFAULT_RELEASE_FRAMES, GBA_FRAME_RATE, WatchedBridge
from tests.test_loop import ScriptedModel, reply


class FakeInner:
    """Records, for each frame stepped, which keys were held."""

    def __init__(self):
        self.keys: list[Button] = []
        self.held_per_frame: list[tuple[str, ...]] = []
        self.calls: list[tuple] = []
        self.size = (240, 160)

    def step(self, frames=1):
        self.calls.append(("step", frames))
        self.held_per_frame.extend([tuple(b.value for b in self.keys)] * frames)

    def set_keys(self, buttons):
        self.calls.append(("keys", tuple(b.value for b in buttons)))
        self.keys = list(buttons)

    def frame(self):
        shade = len(self.held_per_frame) % 256
        return Image.new("RGB", self.size, (shade, 0, 0))

    def frame_count(self):
        return len(self.held_per_frame)

    def load_state_bytes(self, data):
        self.calls.append(("load", data))

    def read8(self, address):
        return 7


class Sink:
    def __init__(self, speed=None, alive=True):
        self.frames: list[tuple[int, int, bytes]] = []
        self.keys: list[list[str]] = []
        self.alive = alive
        self._speed = speed
        self.waits = 0
        self.paused_for = 0  # how many of the next wait_if_paused calls report a pause

    def send_frame(self, width, height, rgb):
        self.frames.append((width, height, rgb))

    def send_keys(self, names):
        self.keys.append(list(names))

    def desired_speed(self):
        return self._speed

    def wait_if_paused(self):
        self.waits += 1
        if self.paused_for:
            self.paused_for -= 1
            return True
        return False


class Clock:
    """A clock that only moves when the wrapper sleeps."""

    def __init__(self):
        self.now = 1000.0
        self.slept = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        assert seconds > 0
        self.now += seconds
        self.slept += seconds


def make(speed, sink=None, inner=None):
    clock = Clock()
    inner = inner or FakeInner()
    sink = sink or Sink()
    return WatchedBridge(inner, sink, speed, clock=clock, sleep=clock.sleep), inner, sink, clock


def test_delegates_everything_it_does_not_wrap():
    watched, inner, _, _ = make(2.0)
    assert watched.read8(0x02000000) == 7  # not wrapped: straight to the inner bridge
    with pytest.raises(AttributeError):
        watched.no_such_method


def test_press_is_the_same_key_and_step_sequence_as_the_real_bridge():
    watched, inner, _, _ = make(0)
    watched.press(Button.A)
    assert inner.held_per_frame == [("A",)] * DEFAULT_HOLD_FRAMES + [()] * DEFAULT_RELEASE_FRAMES
    assert (DEFAULT_HOLD_FRAMES, DEFAULT_RELEASE_FRAMES) == (12, 12)
    assert inner.calls[0] == ("keys", ("A",)) and inner.calls[-1] == ("step", 1)
    assert [c for c in inner.calls if c[0] == "keys"] == [("keys", ("A",)), ("keys", ())]
    inner.held_per_frame.clear()
    watched.press(Button.UP, 3, 0)
    assert inner.held_per_frame == [("UP",)] * 3
    for bad in ((Button.A, 0, 1), (Button.A, 1, -1), (Button.A, 1.5, 1)):
        with pytest.raises(ValueError):
            watched.press(*bad)
    with pytest.raises(ValueError):
        watched.step(-1)


def test_the_defaults_match_the_real_bridge():
    pytest.importorskip("mgba")
    from harness.emu import bridge

    assert (bridge.DEFAULT_HOLD_FRAMES, bridge.DEFAULT_RELEASE_FRAMES) == (DEFAULT_HOLD_FRAMES, DEFAULT_RELEASE_FRAMES)


def test_speed_one_runs_in_real_time_and_sends_every_frame():
    watched, inner, sink, clock = make(1.0)
    watched.step(120)
    assert len(inner.held_per_frame) == 120 and len(sink.frames) == 120
    assert clock.slept == pytest.approx(119 / GBA_FRAME_RATE, rel=1e-6)  # the first frame is not waited for


def test_speed_two_is_twice_as_fast_and_sends_every_other_frame():
    watched, inner, sink, clock = make(2.0)
    watched.step(120)
    assert clock.slept == pytest.approx(119 / GBA_FRAME_RATE / 2, rel=1e-6)
    assert len(sink.frames) == 60  # never more than about 60 frames a second of game time at speed 1... here 60 in 1 s


def test_high_speeds_send_at_most_about_sixty_frames_a_second_of_wall_time():
    watched, inner, sink, clock = make(8.0)
    watched.step(480)
    wall = clock.slept
    assert wall == pytest.approx(479 / GBA_FRAME_RATE / 8, rel=1e-6)
    assert len(sink.frames) / wall <= 62.5 and len(sink.frames) >= 55 * wall


def test_unlimited_speed_never_sleeps_and_the_last_frame_is_still_delivered():
    watched, inner, sink, clock = make(0.0)
    watched.step(50)
    assert clock.slept == 0 and len(inner.held_per_frame) == 50
    assert len(sink.frames) == 1  # the clock did not move, so the rate limit allowed one
    image = watched.frame()  # an observation flushes the newest frame to the window
    assert len(sink.frames) == 2 and sink.frames[-1][2] == image.tobytes()
    watched.frame()
    assert len(sink.frames) == 2  # nothing new to send


def test_frame_size_and_content_reach_the_sink():
    watched, inner, sink, _ = make(1.0)
    watched.step(1)
    width, height, rgb = sink.frames[0]
    assert (width, height, len(rgb)) == (240, 160, 240 * 160 * 3)


def test_the_sink_can_change_the_speed():
    sink = Sink(speed=1.0)
    watched, inner, _, clock = make(2.0, sink=sink)
    watched.step(61)
    assert clock.slept == pytest.approx(60 / GBA_FRAME_RATE, rel=1e-6)  # the sink's 1.0, not the constructor's 2.0
    sink._speed = 0
    before = clock.slept
    watched.step(100)
    assert clock.slept == before


def test_a_slow_stretch_is_not_caught_up_by_racing():
    watched, inner, sink, clock = make(1.0)
    watched.step(10)
    clock.now += 30.0  # a 30-second model call
    before = clock.slept
    watched.step(10)
    assert clock.slept - before == pytest.approx(9 / GBA_FRAME_RATE, rel=1e-6)  # paced again from now, no burst


def test_a_pause_is_asked_before_every_frame_and_restarts_the_schedule():
    sink = Sink()
    watched, inner, _, clock = make(1.0, sink=sink)
    sink.paused_for = 1
    watched.step(5)
    assert sink.waits == 5 and len(inner.held_per_frame) == 5


def test_a_dead_sink_means_full_speed_and_no_sending():
    sink = Sink(alive=False)
    watched, inner, _, clock = make(1.0, sink=sink)
    watched.step(300)
    watched.press(Button.A)
    watched.set_keys([Button.B])
    assert clock.slept == 0 and sink.frames == [] and sink.keys == [] and sink.waits == 0
    assert len(inner.held_per_frame) == 300 + 24
    assert inner.calls[0] == ("step", 300)  # one call, not 300


def test_a_sink_that_dies_mid_step_lets_the_rest_run_at_full_speed():
    sink = Sink()
    watched, inner, _, clock = make(1.0, sink=sink)
    original = sink.send_frame

    def die_after_ten(*args):
        original(*args)
        if len(sink.frames) == 10:
            sink.alive = False

    sink.send_frame = die_after_ten
    watched.step(100)
    assert len(inner.held_per_frame) == 100 and len(sink.frames) == 10
    assert clock.slept == pytest.approx(9 / GBA_FRAME_RATE, rel=1e-6)


def test_held_keys_are_reported_and_loading_a_state_shows_its_frame():
    watched, inner, sink, _ = make(1.0)
    watched.press(Button.START, 2, 1)
    assert sink.keys == [["START"], []]
    sink.frames.clear()
    watched.load_state_bytes(b"x")
    assert inner.calls[-1] == ("load", b"x") and len(sink.frames) == 1


def test_a_sink_with_only_send_frame_works():
    class Bare:
        def __init__(self):
            self.n = 0

        def send_frame(self, w, h, rgb):
            self.n += 1

    bare = Bare()
    watched = WatchedBridge(FakeInner(), bare, 0)
    watched.set_keys([Button.A])
    watched.step(3)
    assert bare.n >= 1


def test_negative_speed_is_refused():
    with pytest.raises(ValueError):
        WatchedBridge(FakeInner(), Sink(), -1)


# --------------------------------------------------------------------------
# With the real emulator
# --------------------------------------------------------------------------


def _scripted_trial(tmp_path, bridge, name):
    from harness.gen3.adapter import Gen3Adapter

    config = parse_config(
        {
            "run": {"runs_dir": str(tmp_path / name), "checkpoint_interval": 50},
            "help": {"preset": "baseline", "auto_advance_text": False},
        },
        base_dir=tmp_path,
    )
    adapter = Gen3Adapter(bridge)
    scenario = adapter.scenarios()["s1_leave_home"]
    script = [
        reply([{"button": "UP", "count": 3}, {"button": "RIGHT", "count": 2}], note="stairs?"),
        reply([{"button": "A"}, {"button": "START"}, {"button": "B"}]),
        reply([{"button": "DOWN", "count": 4}, {"button": "LEFT", "count": 5}]),
        "not json at all",
        reply([{"button": "UP", "count": 12}]),
        reply([{"button": "RIGHT", "count": 2}, {"button": "A", "count": 3}]),
    ]
    trial = RunLog(config).trial(1, seed=21, idle_frames=37)
    result = run_trial(config, adapter, ScriptedModel(script), trial, replace(scenario, budget_turns=7),
                       seed=21, idle_frames=37, sleep=lambda s: None)
    return result, read_trial(trial.turns_path.parent), trial, bridge


def _comparable(record):
    data = record.to_json()
    data.pop("time")
    data.pop("latency_s")
    for attempt in data["attempts"]:
        attempt["latency_s"] = None
    return json.loads(json.dumps(data))


@pytest.mark.rom
def test_a_trial_ends_in_the_same_emulator_state_with_and_without_the_wrapper(tmp_path, rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.scenarios import STATES

    if not (STATES / "s1_bedroom.state").is_file():     # the public export ships no save states (WP8.68)
        pytest.skip(f"no start state at {STATES / 's1_bedroom.state'}")

    plain = MgbaBridge(rom_path)
    result_a, data_a, trial_a, _ = _scripted_trial(tmp_path, plain, "plain")

    sleeps: list[float] = []
    sink = Sink(speed=0)
    inner = MgbaBridge(rom_path)
    watched = WatchedBridge(inner, sink, 0, sleep=sleeps.append)
    result_b, data_b, trial_b, _ = _scripted_trial(tmp_path, watched, "watched")

    assert isinstance(watched, Bridge) and len(sink.frames) > 50  # frames really went to the sink
    assert result_a.turns == result_b.turns == 7 and result_a.end_reason == result_b.end_reason
    assert plain.frame_count() == inner.frame_count()
    assert plain.state_bytes() == inner.state_bytes()  # the whole emulator state, byte for byte
    assert plain.frame().tobytes() == inner.frame().tobytes()
    assert [_comparable(r) for r in data_a.records] == [_comparable(r) for r in data_b.records]
    for turn in range(1, 8):
        assert trial_a.frame_path(turn).read_bytes() == trial_b.frame_path(turn).read_bytes()


@pytest.mark.rom
def test_paced_play_with_a_fake_sleep_is_also_identical_and_takes_the_expected_time(tmp_path, rom_path):
    from harness.emu.bridge import MgbaBridge

    plain, inner = MgbaBridge(rom_path), MgbaBridge(rom_path)
    clock = Clock()
    watched = WatchedBridge(inner, Sink(), 4.0, clock=clock, sleep=clock.sleep)
    for bridge in (plain, watched):
        bridge.step(30)
        bridge.press(Button.START)
        bridge.press(Button.DOWN)
        bridge.press(Button.B, 5, 7)
        bridge.step(100)
    assert plain.state_bytes() == inner.state_bytes()
    assert plain.frame_count() == watched.frame_count() == 30 + 24 + 24 + 12 + 100
    assert clock.slept == pytest.approx((watched.frame_count() - 1) / GBA_FRAME_RATE / 4, rel=1e-3)
