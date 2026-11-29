"""WP2.7: tests for tools/play.py.

The pure logic (input mapping, state naming and overwrite protection, panel text, the
facts provider wrapper, pacing, dumps, the prompt flows) runs without a window or the
emulator. The ``rom`` tests run the real main loop under SDL's dummy video driver with
synthetic key events; what that cannot show (how it looks and feels) is for a person.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import time
import types
from datetime import datetime
from pathlib import Path

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

from PIL import Image  # noqa: E402

pygame = pytest.importorskip("pygame")

from harness.core.interfaces import Button  # noqa: E402

_spec = importlib.util.spec_from_file_location("play_tool", Path(__file__).resolve().parent.parent / "tools" / "play.py")
play = importlib.util.module_from_spec(_spec)
sys.modules["play_tool"] = play
_spec.loader.exec_module(play)


def key(k, mod=0, unicode=""):
    return pygame.event.Event(pygame.KEYDOWN, key=k, mod=mod, unicode=unicode, scancode=0)


def keyup(k):
    return pygame.event.Event(pygame.KEYUP, key=k, mod=0, scancode=0)


class FakeBridge:
    """Just enough bridge for the logic tests; memory is a dict of dwords and byte blocks."""

    def __init__(self):
        self.frames = 0
        self.state = b"STATE0"
        self.loaded = []
        self.keys = []
        self.resets = 0
        self.dwords: dict[int, int] = {}
        self.blocks: dict[int, bytes] = {}
        self.code, self.revision = "BPRE", 0

    def step(self, frames=1):
        self.frames += frames

    def set_keys(self, buttons):
        self.keys = list(buttons)

    def held_keys(self):
        return tuple(self.keys)

    def frame_count(self):
        return self.frames

    def state_bytes(self):
        return self.state

    def load_state(self, path):
        self.loaded.append(Path(path).read_bytes())
        self.frames = 0

    def reset(self):
        self.resets += 1
        self.frames = 0

    def read32(self, address):
        return self.dwords.get(address, 0)

    def read_range(self, address, length):
        return self.blocks[address][:length]

    def frame(self):
        return Image.new("RGB", (240, 160), (10, 20, 30))

    def game_code(self):
        return self.code

    def rom_revision(self):
        return self.revision

    def rom_sha1(self):
        return "ab" * 20

    def core_version(self):
        return "fake"


@pytest.fixture
def app(tmp_path):
    return play.PlayApp(FakeBridge(), states_dir=tmp_path / "states", dump_dir=tmp_path / "dumps")


def type_text(app, text):
    for ch in text:
        app.handle_event(key(ord(ch.lower()), unicode=ch))


# ---------------------------------------------------------------------------
# Input mapping

def test_keymap_covers_the_conventional_defaults():
    km = play.KEYMAP
    assert km[pygame.K_UP] is Button.UP and km[pygame.K_DOWN] is Button.DOWN
    assert km[pygame.K_LEFT] is Button.LEFT and km[pygame.K_RIGHT] is Button.RIGHT
    assert km[pygame.K_z] is Button.A and km[pygame.K_x] is Button.B
    assert km[pygame.K_RETURN] is Button.START
    assert km[pygame.K_BACKSPACE] is Button.SELECT and km[pygame.K_RSHIFT] is Button.SELECT
    assert set(km.values()) == set(Button)


def test_two_keys_held_together_and_released_one_at_a_time():
    s = play.InputState()
    s.key_down(pygame.K_UP)
    s.key_down(pygame.K_z)
    assert set(s.buttons()) == {Button.A, Button.UP}
    s.key_up(pygame.K_UP)
    assert s.buttons() == [Button.A]
    s.key_up(pygame.K_z)
    assert s.buttons() == []


def test_two_keys_for_one_button_stay_held_until_both_are_up():
    s = play.InputState()
    s.key_down(pygame.K_BACKSPACE)
    s.key_down(pygame.K_RSHIFT)
    s.key_up(pygame.K_BACKSPACE)
    assert s.buttons() == [Button.SELECT]
    s.key_up(pygame.K_RSHIFT)
    assert s.buttons() == []


def test_opposite_directions_last_pressed_wins_and_old_one_returns():
    s = play.InputState()
    s.key_down(pygame.K_LEFT)
    s.key_down(pygame.K_RIGHT)
    assert s.buttons() == [Button.RIGHT]
    s.key_up(pygame.K_RIGHT)
    assert s.buttons() == [Button.LEFT]


def test_unmapped_keys_and_repeated_keydown_are_ignored():
    s = play.InputState()
    s.key_down(pygame.K_q)
    s.key_down(pygame.K_z)
    s.key_down(pygame.K_z)
    s.key_up(pygame.K_z)
    assert s.buttons() == []


def test_events_drive_set_keys_and_focus_loss_releases_everything(app):
    app.handle_event(key(pygame.K_z))
    app.handle_event(key(pygame.K_RIGHT))
    app.advance()
    assert set(app.bridge.keys) == {Button.A, Button.RIGHT}
    app.handle_event(pygame.event.Event(pygame.WINDOWFOCUSLOST))
    app.advance()
    assert app.bridge.keys == []


def test_fast_forward_pause_and_single_step(app):
    app.advance()
    assert app.bridge.frames == 1
    app.handle_event(key(pygame.K_SPACE))
    app.advance()
    assert app.bridge.frames == 1 + play.FAST_FORWARD
    app.handle_event(keyup(pygame.K_SPACE))
    app.handle_event(key(pygame.K_p))
    before = app.bridge.frames
    app.advance()
    assert app.bridge.frames == before and app.paused
    app.handle_event(key(pygame.K_PERIOD))
    app.advance()
    assert app.bridge.frames == before + 1
    app.advance()
    assert app.bridge.frames == before + 1


# ---------------------------------------------------------------------------
# State naming, overwrite protection, prompts

@pytest.mark.parametrize("typed,expected", [
    ("route1", "route1"), ("  Route 1 start ", "Route_1_start"), ("viridian.state", "viridian"),
    ("a-b_c.d", "a-b_c.d")])
def test_sanitize_good_names(typed, expected):
    assert play.sanitize_state_name(typed) == expected


@pytest.mark.parametrize("typed", ["", "   ", ".hidden", "../x", "a/b", "x" * 65, ".state", "naïve"])
def test_sanitize_rejects_bad_names(typed):
    with pytest.raises(ValueError):
        play.sanitize_state_name(typed)


def test_save_state_file_refuses_to_overwrite(tmp_path):
    b = FakeBridge()
    p = tmp_path / "d" / "s.state"
    play.save_state_file(b, p)
    assert p.read_bytes() == b"STATE0"
    b.state = b"STATE1"
    with pytest.raises(FileExistsError):
        play.save_state_file(b, p)
    assert p.read_bytes() == b"STATE0"
    play.save_state_file(b, p, overwrite=True)
    assert p.read_bytes() == b"STATE1"
    assert [x.name for x in tmp_path.joinpath("d").iterdir()] == ["s.state"]  # no temp file left


def test_list_states_sorted_and_missing_dir(tmp_path):
    assert play.list_states(tmp_path / "nope") == []
    for n in ("b.state", "A.state", "c.txt"):
        (tmp_path / n).write_bytes(b"x")
    assert [p.name for p in play.list_states(tmp_path)] == ["A.state", "b.state"]


def test_quick_save_load_and_missing_quick(app):
    app.handle_event(key(pygame.K_F8))
    assert "no quick state" in app.message and app.bridge.loaded == []
    app.handle_event(key(pygame.K_F5))
    assert (app.states_dir / "quick.state").read_bytes() == b"STATE0"
    assert "saved quick.state" in app.message and app.state_label == "quick (saved)"
    app.handle_event(key(pygame.K_F8))
    assert app.bridge.loaded == [b"STATE0"] and app.state_label == "quick (loaded)"
    assert "loaded quick.state" in app.message


def test_save_as_flow_and_overwrite_needs_explicit_y(app):
    app.handle_event(key(pygame.K_F6))
    assert app.modal and app.modal.kind == "name"
    app.handle_event(key(pygame.K_z, unicode="z"))  # typing must not reach the emulator
    app.advance()
    assert app.bridge.keys == [] and app.bridge.frames == 0  # and emulation is stopped meanwhile
    app.handle_event(key(pygame.K_BACKSPACE))
    type_text(app, "My State")
    assert app.modal.text == "My State"
    app.handle_event(key(pygame.K_RETURN))
    assert app.modal is None and (app.states_dir / "My_State.state").exists()

    app.bridge.state = b"NEW"

    app.handle_event(key(pygame.K_F6))
    type_text(app, "My State")
    app.handle_event(key(pygame.K_RETURN))
    assert app.modal.kind == "overwrite"
    app.handle_event(key(pygame.K_RETURN))  # Enter is not a confirm
    assert app.modal.kind == "overwrite"
    assert (app.states_dir / "My_State.state").read_bytes() == b"STATE0"
    app.handle_event(key(pygame.K_n))
    assert app.modal is None and (app.states_dir / "My_State.state").read_bytes() == b"STATE0"

    app.handle_event(key(pygame.K_F6))
    type_text(app, "My State")
    app.handle_event(key(pygame.K_RETURN))
    app.handle_event(key(pygame.K_y))
    assert app.modal is None and (app.states_dir / "My_State.state").read_bytes() == b"NEW"


def test_save_as_bad_name_stays_in_prompt_and_escape_cancels(app):
    app.handle_event(key(pygame.K_F6))
    app.handle_event(key(pygame.K_RETURN))
    assert app.modal is not None and app.message_is_error
    app.handle_event(key(pygame.K_ESCAPE))
    assert app.modal is None and not app.states_dir.exists()


def test_picker_loads_selected_state(app):
    app.handle_event(key(pygame.K_F7))
    assert app.modal is None and app.message_is_error  # nothing to pick yet
    for name, data in (("a", b"A"), ("b", b"B"), ("c", b"C")):
        app.bridge.state = data
        app.save_named(app.states_dir / f"{name}.state", overwrite=False)
    app.handle_event(key(pygame.K_F7))
    assert app.modal.kind == "pick" and len(app.modal.items) == 3
    app.handle_event(key(pygame.K_DOWN))
    app.handle_event(key(pygame.K_DOWN))
    app.handle_event(key(pygame.K_DOWN))  # clamps at the end
    app.handle_event(key(pygame.K_UP))
    app.handle_event(key(pygame.K_RETURN))
    assert app.modal is None and app.bridge.loaded == [b"B"] and app.state_label == "b (loaded)"


def test_failed_load_shows_error_and_keeps_running(app):
    (app.states_dir).mkdir()
    (app.states_dir / "quick.state").write_bytes(b"x")

    def boom(path):
        raise RuntimeError("bad state")

    app.bridge.load_state = boom
    app.handle_event(key(pygame.K_F8))
    assert "load failed: RuntimeError: bad state" in app.message and app.message_is_error


def test_reset_needs_confirm(app):
    app.handle_event(key(pygame.K_F2))
    app.handle_event(key(pygame.K_n))
    assert app.bridge.resets == 0
    app.handle_event(key(pygame.K_F2))
    app.handle_event(key(pygame.K_y))
    assert app.bridge.resets == 1


def test_ctrl_q_and_window_close_quit(app):
    assert not app.quit
    app.handle_event(key(pygame.K_q))
    assert not app.quit
    app.handle_event(key(pygame.K_q, mod=pygame.KMOD_CTRL))
    assert app.quit
    app.quit = False
    app.handle_event(pygame.event.Event(pygame.QUIT))
    assert app.quit


# ---------------------------------------------------------------------------
# Facts providers and panel text

def test_safe_facts_formats_and_survives_errors():
    b = FakeBridge()
    assert play.safe_facts(lambda br: ["a", "b"], b) == ["a", "b"]
    assert play.safe_facts(lambda br: "x\ny", b) == ["x", "y"]

    def bad(br):
        raise KeyError("oops")

    out = play.safe_facts(bad, b)
    assert out[0] == "FACTS PROVIDER ERROR" and "KeyError" in out[1] and "oops" in out[1]
    assert play.safe_facts(lambda br: 5, b)[0] == "FACTS PROVIDER ERROR"  # not iterable
    assert "stepped the emulator" in play.safe_facts(lambda br: (br.step(1), ["x"])[1], b)[-1]


def test_load_provider(monkeypatch):
    mod = types.ModuleType("fake_facts_mod")
    mod.facts = lambda bridge: ["hi"]
    mod.not_callable = 3
    monkeypatch.setitem(sys.modules, "fake_facts_mod", mod)
    assert play.load_provider("fake_facts_mod:facts") is mod.facts
    assert play.load_provider("raw") is play.raw_facts
    for bad in ("nocolon", "fake_facts_mod:missing", "fake_facts_mod:not_callable", "no_such_mod_xyz:f", ":f"):
        with pytest.raises(ValueError):
            play.load_provider(bad)


def test_raw_facts_reads_save_block_through_the_pointer_each_time():
    from harness.gen3.profiles.firered_us_v10_symbols import SYMBOLS

    b = FakeBridge()
    ptr, main = SYMBOLS["gSaveBlock1Ptr"][0], SYMBOLS["gMain"][0]
    b.dwords[main + 4] = SYMBOLS["CB2_Overworld"][0] | 1
    b.dwords[ptr] = 0
    assert "not set" in play.raw_facts(b)[0]
    import struct
    b.dwords[ptr] = 0x02025000
    b.blocks[0x02025000] = struct.pack("<hhbb", 6, 8, 3, 0)
    assert play.raw_facts(b) == ["map     3.0   x=6  y=8", f"cb2     CB2_Overworld  ({SYMBOLS['CB2_Overworld'][0] | 1:#010x})"]
    b.dwords[ptr] = 0x02026000  # the block moved: a cached address would now be wrong
    b.blocks[0x02026000] = struct.pack("<hhbb", -1, 2, 5, 7)
    assert play.raw_facts(b)[0] == "map     5.7   x=-1  y=2"
    b.dwords[main + 4] = SYMBOLS["CB2_Overworld"][0]  # no thumb bit: not a stored pointer we know
    assert "unknown" in play.raw_facts(b)[1]
    b.dwords[main + 4] = 0
    assert "(null)" in play.raw_facts(b)[1]


def test_raw_facts_refuses_other_roms():
    b = FakeBridge()
    b.code = "BPGE"
    assert "FireRed US v1.0" in play.raw_facts(b)[0]


def test_build_panel_lines():
    info = play.PanelInfo(frame=120, total_frames=500, fps=59.7, held=["A", "UP"], state_label="quick (loaded)")
    lines = play.build_panel_lines(info, ["map 3.0"])
    text = "\n".join(lines)
    assert "frame    120" in text and "59.7 fps" in text and "A UP" in text and "quick (loaded)" in text
    assert lines[-1] == "map 3.0"
    paused = play.build_panel_lines(play.PanelInfo(0, 0, None, [], "x", "PAUSED"), [])
    assert "paused" in paused[2] and "held     -" in paused[3]


def test_panel_stays_live_with_a_broken_provider(app):
    def bad(br):
        raise RuntimeError("nope")

    app.provider = bad
    app.refresh_facts(time.monotonic(), force=True)
    assert any("RuntimeError: nope" in line for line in app.panel_lines())


def test_dump_writes_a_timestamped_pair_and_never_overwrites(tmp_path):
    img = Image.new("RGB", (4, 4))
    when = datetime(2026, 11, 23, 12, 30, 5)
    a = play.write_dump(tmp_path / "d", ["x", "y"], img, ["hdr"], when=when, frame=42)
    b = play.write_dump(tmp_path / "d", ["x"], img, ["hdr"], when=when, frame=42)
    assert a[0].name == "play_20261123_123005_f0000042.txt" and a[1].suffix == ".png"
    assert a != b and a[0].read_text().splitlines() == ["hdr", "", "x", "y"]
    assert Image.open(a[1]).size == (4, 4)


def test_dump_key_writes_panel_text_and_scaled_screenshot(app):
    app.handle_event(key(pygame.K_F12))
    files = sorted(app.dump_dir.iterdir())
    assert [f.suffix for f in files] == [".png", ".txt"]
    assert Image.open(files[0]).size == (720, 480)
    assert "state    (power-on" in files[1].read_text()


# ---------------------------------------------------------------------------
# Pacing

def test_pacer_holds_the_gba_rate_with_overshooting_sleeps():
    t = [0.0]

    def sleep(d):
        t[0] += d + 0.0004  # a sleep always overshoots

    p = play.Pacer(clock=lambda: t[0], sleep=sleep)
    for _ in range(600):
        t[0] += 0.002  # the work done each tick
        p.wait()
    assert 600 / t[0] == pytest.approx(play.GBA_FRAME_RATE, rel=0.005)


def test_pacer_resyncs_after_a_stall_instead_of_bursting():
    t = [0.0]
    slept = []
    p = play.Pacer(clock=lambda: t[0], sleep=lambda d: (slept.append(d), t.__setitem__(0, t[0] + d)))
    t[0] += 5.0  # window dragged for five seconds
    p.wait()
    assert slept == []
    p.wait()  # next tick waits one normal period instead of skipping 300 frames of sleep
    assert slept and slept[0] == pytest.approx(1 / play.GBA_FRAME_RATE, rel=0.01)


# ---------------------------------------------------------------------------
# The real main loop, headless

@pytest.mark.rom
def test_real_loop_input_save_load_and_render(rom_path, tmp_path):
    from harness.emu.bridge import MgbaBridge

    bridge = MgbaBridge(rom_path)
    app = play.PlayApp(bridge, states_dir=tmp_path / "states", dump_dir=tmp_path / "dumps", scale=3)
    seen: dict = {}
    ewram = lambda: bridge.read_range(0x02000000, 0x40000)  # noqa: E731

    def on_tick(a, n):
        if n == 10:
            pygame.event.post(key(pygame.K_z))
            pygame.event.post(key(pygame.K_UP))
        elif n == 11:
            seen["held_both"] = set(bridge.held_keys())
            pygame.event.post(keyup(pygame.K_UP))
        elif n == 12:
            seen["held_a"] = set(bridge.held_keys())
            pygame.event.post(keyup(pygame.K_z))
        elif n == 13:
            seen["held_none"] = bridge.held_keys()
        elif n == 50:
            seen["frames_at_save"], seen["ram_at_save"] = bridge.frame_count(), ewram()
            seen["img_at_save"] = bridge.frame().tobytes()
            pygame.event.post(key(pygame.K_F5))
        elif n == 51:
            seen["file"] = (tmp_path / "states" / "quick.state").is_file()
        elif n == 148:
            pygame.event.post(key(pygame.K_p))
        elif n == 149:
            seen["ram_before_load"], seen["frames_before_load"] = ewram(), bridge.frame_count()
            pygame.event.post(key(pygame.K_F8))
        elif n == 150:
            seen["ram_after_load"], seen["frames_after_load"] = ewram(), bridge.frame_count()
            seen["img_after_load"] = bridge.frame().tobytes()
            pygame.event.post(key(pygame.K_p))  # resume
        elif n == 200:
            # the window shows what the bridge shows
            seen["window_size"] = a.screen.get_size()
            raw = pygame.image.tobytes(a.screen.subsurface((0, 0, 720, 480)), "RGB")
            expected = bridge.frame().resize((720, 480), Image.NEAREST).tobytes()
            seen["game_area_matches"] = raw == expected
            seen["distinct_bytes"] = len(set(raw))
            seen["panel_has_pixels"] = len(set(pygame.image.tobytes(a.screen.subsurface((720, 0, 380, 480)), "RGB"))) > 4

    ticks = app.run(max_ticks=300, on_tick=on_tick, pace=False)
    assert ticks == 300
    assert bridge.frame_count() == 150  # resumed at tick 151, then one frame per tick to 300

    assert seen["held_both"] == {Button.A, Button.UP}
    assert seen["held_a"] == {Button.A}
    assert seen["held_none"] == ()
    assert seen["frames_at_save"] == 50 and seen["file"]
    assert seen["ram_before_load"] != seen["ram_at_save"]  # the game really ran between save and load
    assert seen["frames_before_load"] == 148  # paused at tick 148's end: no step on tick 149
    assert seen["ram_after_load"] == seen["ram_at_save"]
    assert seen["frames_after_load"] == 0
    assert seen["img_after_load"] == seen["img_at_save"]
    assert seen["window_size"] == (720 + play.PANEL_W, 540)
    assert seen["game_area_matches"] and seen["distinct_bytes"] > 1 and seen["panel_has_pixels"]
    assert app.screen is None  # the window was closed on exit
    # the real raw provider ran against the real core without error
    assert not any("FACTS PROVIDER ERROR" in line for line in app.facts), app.facts
    assert app.facts[0].startswith("map")


@pytest.mark.rom
def test_real_loop_runs_at_the_gba_frame_rate_and_fast_forwards(rom_path):
    from harness.emu.bridge import MgbaBridge

    bridge = MgbaBridge(rom_path)
    app = play.PlayApp(bridge, scale=3)
    t0 = {}

    def on_tick(a, n):
        if n == 1:
            t0["t"] = time.perf_counter()
        if n == 121:
            t0["dt"] = time.perf_counter() - t0["t"]
            pygame.event.post(key(pygame.K_SPACE))
        if n == 124:
            t0["frames_ff"] = bridge.frame_count()

    app.run(max_ticks=124, on_tick=on_tick, pace=True)
    fps = 120 / t0["dt"]
    assert play.GBA_FRAME_RATE * 0.95 < fps < play.GBA_FRAME_RATE * 1.05, fps
    assert t0["frames_ff"] == 121 + 3 * play.FAST_FORWARD
