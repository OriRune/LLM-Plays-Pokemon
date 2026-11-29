"""WP1.2: the mGBA bridge.

The done test is ``SCRIPT``: power on, play through the new-game intro to the
bedroom by script, then 1,000 presses in the start menu and the Options menu,
where every press has a countable effect in RAM. Each press is checked twice:
the menu cursor or option value moved exactly as one press should, and the
game's own edge detector (``gMain.newKeys``) saw exactly one new press of that
button and none of any other. The script then runs again after reset() and in
two fresh processes, and all four must end byte-identical.

Addresses are from the pret pokefirered symbol file for FireRed US v1.0
(vendor/pret/pokefirered-symbols/pokefirered.sym) and struct offsets from the
pret source named beside each one.

Run as a script, this file is also the worker for the fresh-process checks:
    python tests/test_bridge.py script <rom>
    python tests/test_bridge.py continue <rom> <state file>
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # for the worker processes
    sys.path.insert(0, str(ROOT))

from harness.core.interfaces import Bridge, Button  # noqa: E402

pytestmark = pytest.mark.rom

# --- addresses (pret symbol file) --------------------------------------------
G_MAIN = 0x030030F0  # gMain (struct Main, include/main.h)
MAIN_CALLBACK2 = G_MAIN + 0x04  # gMain.callback2
MAIN_VBLANK_COUNTER2 = G_MAIN + 0x24  # gMain.vblankCounter2
MAIN_HELD_KEYS = G_MAIN + 0x2C  # gMain.heldKeys
MAIN_NEW_KEYS = G_MAIN + 0x2E  # gMain.newKeys
G_SAVE_BLOCK1_PTR = 0x03005008  # gSaveBlock1Ptr; SaveBlock1.pos (Coords16) at +0
G_PLAYER_AVATAR = 0x02037078  # gPlayerAvatar; objectEventId at +5 (include/global.fieldmap.h)
G_OBJECT_EVENTS = 0x02036E38  # gObjectEvents[16], 0x24 bytes each; facingDirection: low nibble of +0x18
S_START_MENU_CURSOR_POS = 0x020370F4  # sStartMenuCursorPos (src/start_menu.c)
S_NUM_START_MENU_ITEMS = 0x020370F5  # sNumStartMenuItems
S_START_MENU_ORDER = 0x020370F6  # sStartMenuOrder[9]
S_OPTION_MENU_PTR = 0x02039620  # sOptionMenuPtr -> struct OptionMenu (src/option_menu.c):
#   +0x00 u16 option[7], +0x0E u16 cursorPos, +0x10 u8 loadState (2 = taking input)
S_OPTION_MENU_ITEM_COUNTS = 0x083CC304  # sOptionMenuItemCounts, u16[7] in ROM

# Thumb function addresses as stored in gMain.callback2 (bit 0 set)
CB2_TITLE_SCREEN_RUN = 0x08078B9C | 1
CB2_NAMING_SCREEN = 0x0809FB70 | 1
CB2_OVERWORLD = 0x080565B4 | 1

STARTMENU_OPTION = 5  # enum in src/start_menu.c: POKEDEX, POKEMON, BAG, PLAYER, SAVE, OPTION, EXIT
MENUITEM_COUNT = 7
DPAD = (Button.UP, Button.DOWN, Button.LEFT, Button.RIGHT)

_KEY_MASK = {  # GBA KEYINPUT bit order, as gMain stores it
    Button.A: 1 << 0, Button.B: 1 << 1, Button.SELECT: 1 << 2, Button.START: 1 << 3,
    Button.RIGHT: 1 << 4, Button.LEFT: 1 << 5, Button.UP: 1 << 6, Button.DOWN: 1 << 7,
}

# Raw-state ranges that differ after a load even when the game does not
# (include/mgba/internal/gba/serialize.h): PSG channel/envelope bookkeeping and
# audio FIFO/rendered samples. See test_state_file_continues_in_fresh_process.
AUDIO_STATE_RANGES = ((0x130, 0x1F0), (0x370, 0x3D0))


def _bridge(rom):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom)


# --- the scripted sequence ---------------------------------------------------

class EdgeCounter:
    """Counts the game's own new-press events (gMain.newKeys) per button.

    ReadKeys() computes newKeys once per main-loop pass and starts by reading
    KEYINPUT. So at each KEYINPUT read, gMain.newKeys still holds the result of
    the previous pass: sampling it there sees every pass exactly once, lag frames
    or not. FireRed was measured to read KEYINPUT at most once per frame.
    """

    def __init__(self, bridge):
        self.bridge = bridge
        self.counts = {b: 0 for b in Button}
        bridge._core._callbacks.keys_read.append(self._sample)  # test-only hook

    def _sample(self):
        new = self.bridge.read16(MAIN_NEW_KEYS)
        for button, mask in _KEY_MASK.items():
            if new & mask:
                self.counts[button] += 1

    def take(self):
        counts, self.counts = self.counts, {b: 0 for b in Button}
        return counts


def wait_for(b, condition, cap, what):
    for _ in range(cap):
        if condition():
            return
        b.step(1)
    raise AssertionError(f"no {what} within {cap} frames; callback2={b.read32(MAIN_CALLBACK2):#x}")


def boot_to_bedroom(b):
    """Power-on to the player's bedroom: title, then the new-game intro.

    A is pressed through the intro; on each naming screen the script types one
    letter, moves to OK with START and confirms, so the player and rival are
    both called "A". Gender is the default (boy).
    """
    cb2 = lambda: b.read32(MAIN_CALLBACK2)  # noqa: E731
    wait_for(b, lambda: cb2() == CB2_TITLE_SCREEN_RUN, 3000, "title screen")
    for _ in range(20):  # the first START skips the title animation, a later one leaves
        if cb2() != CB2_TITLE_SCREEN_RUN:
            break
        b.press(Button.START)
        b.step(30)
    assert cb2() != CB2_TITLE_SCREEN_RUN, "title screen did not take START"
    while cb2() != CB2_OVERWORLD:  # with no save, the main menu passes straight to the intro
        assert b.frame_count() < 20000, f"intro did not reach the overworld; callback2={cb2():#x}"
        if cb2() == CB2_NAMING_SCREEN:
            b.step(60)
            for button in (Button.A, Button.START, Button.A):
                b.press(button, 12, 30)
            wait_for(b, lambda: cb2() != CB2_NAMING_SCREEN, 600, "naming screen to close")
            continue
        b.press(Button.A)
        b.step(8)
    b.step(120)


def menu_presses(b, total=1000, seed=20261123):
    """``total`` default presses in the start menu and the Options menu, each checked.

    Returns (presses, failures). A failure records the press number, the button,
    what one press should have done and what the game did instead.
    """
    rng = random.Random(seed)
    edges = EdgeCounter(b)
    failures, presses = [], 0

    def press(button, expected=None, actual=None):
        nonlocal presses
        b.press(button)
        presses += 1
        seen = edges.take()
        want = {x: int(x == button) for x in Button}
        if seen != want:
            failures.append((presses, button.value, "edges", want, seen))
        if expected is not None and actual() != expected:
            failures.append((presses, button.value, "effect", expected, actual()))

    # Start menu: 5 entries in a fresh game, the cursor wraps. Each move costs the
    # game 2-4 frames without reading keys, so this phase exercises lag frames.
    press(Button.START)
    b.step(30)
    edges.take()
    n = b.read8(S_NUM_START_MENU_ITEMS)
    order = list(b.read_range(S_START_MENU_ORDER, n))
    assert n == 5 and STARTMENU_OPTION in order, (n, order)
    cursor = lambda: b.read8(S_START_MENU_CURSOR_POS)  # noqa: E731
    for _ in range(200):
        button = rng.choice((Button.UP, Button.DOWN))
        expected = (cursor() + (1 if button == Button.DOWN else -1)) % n
        press(button, expected, cursor)
    while order[cursor()] != STARTMENU_OPTION:
        press(Button.DOWN, (cursor() + 1) % n, cursor)
    press(Button.A)  # open OPTION
    wait_for(b, lambda: b.read32(S_OPTION_MENU_PTR) and b.read8(b.read32(S_OPTION_MENU_PTR) + 0x10) == 2,
             300, "Options menu")
    edges.take()

    # Options menu: UP/DOWN move a wrapping cursor over 7 rows, LEFT/RIGHT cycle
    # the value on that row (OptionMenu_ProcessInput); START and SELECT do nothing.
    ptr = b.read32(S_OPTION_MENU_PTR)
    raw = b.read_range(S_OPTION_MENU_ITEM_COUNTS, 2 * MENUITEM_COUNT)
    counts = [int.from_bytes(raw[i:i + 2], "little") for i in range(0, len(raw), 2)]

    def menu():
        data = b.read_range(ptr, 0x10)
        return [int.from_bytes(data[i:i + 2], "little") for i in range(0, 0x10, 2)]  # option[7] + cursorPos

    while presses < total - 1:
        button = rng.choice(DPAD + (Button.START, Button.SELECT))
        model = menu()
        cur = model[7]
        if button == Button.UP:
            model[7] = (cur - 1) % MENUITEM_COUNT
        elif button == Button.DOWN:
            model[7] = (cur + 1) % MENUITEM_COUNT
        elif button == Button.RIGHT:  # u16 arithmetic, as the game does it
            model[cur] = 0 if model[cur] == counts[cur] - 1 else (model[cur] + 1) & 0xFFFF
        elif button == Button.LEFT:
            model[cur] = (counts[cur] - 1) & 0xFFFF if model[cur] == 0 else model[cur] - 1
        press(button, model, menu)
    press(Button.B)  # close the Options menu
    wait_for(b, lambda: b.read32(MAIN_CALLBACK2) == CB2_OVERWORLD and b.read32(S_OPTION_MENU_PTR) == 0,
             600, "return to the overworld")
    b.step(60)
    b._core._callbacks.keys_read.clear()
    return presses, failures


def digest(b):
    from harness.emu.bridge import _png_state_parts
    state = b.state_bytes()
    raw, _ = _png_state_parts(state)
    masked = bytearray(raw)
    for lo, hi in AUDIO_STATE_RANGES:
        masked[lo:hi] = bytes(hi - lo)
    ram = b"".join(b.read_range(a, n) for a, n in (
        (0x02000000, 0x40000), (0x03000000, 0x8000), (0x05000000, 0x400), (0x06000000, 0x18000), (0x07000000, 0x400)))
    return {
        "frame_count": b.frame_count(),
        "frame": hashlib.sha1(b.frame().tobytes()).hexdigest(),
        "state": hashlib.sha1(state).hexdigest(),
        "state_without_audio": hashlib.sha1(bytes(masked)).hexdigest(),
        "ram": hashlib.sha1(ram).hexdigest(),
    }


def run_script(b):
    """SCRIPT: power-on to bedroom, then 1,000 checked presses."""
    boot_to_bedroom(b)
    bedroom = b.state_bytes()
    presses, failures = menu_presses(b)
    return bedroom, presses, failures


CONTINUATION = [Button.LEFT, Button.LEFT, Button.DOWN, Button.RIGHT, Button.START, Button.DOWN,
                Button.B, Button.UP, Button.RIGHT, Button.LEFT] * 4


def continue_from_bedroom(b):
    """A fixed walk and menu sequence, then idle long enough for music to play on."""
    for button in CONTINUATION:
        b.press(button)
        b.step(20)
    b.step(3000)


def _worker(args):
    mode, rom = args[0], args[1]
    b = _bridge(rom)
    if mode == "script":
        _, presses, failures = run_script(b)
        out = digest(b) | {"presses": presses, "failures": len(failures)}
    elif mode == "continue":
        b.load_state(Path(args[2]))
        continue_from_bedroom(b)
        out = digest(b)
    else:
        raise SystemExit(f"unknown mode {mode}")
    print(json.dumps(out))


def _spawn(*args):
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    return subprocess.Popen([sys.executable, __file__, *map(str, args)], cwd=ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _collect(proc):
    out, err = proc.communicate(timeout=600)
    assert proc.returncode == 0, err
    return json.loads(out.strip().splitlines()[-1])


# --- fixtures ----------------------------------------------------------------

@pytest.fixture(scope="session")
def script_runs(rom_path):
    """SCRIPT run four times: fresh bridge, same bridge after reset(), two fresh processes."""
    workers = [_spawn("script", rom_path) for _ in range(2)]
    b = _bridge(rom_path)
    bedroom, presses, failures = run_script(b)
    first = digest(b) | {"presses": presses, "failures": len(failures)}
    b.reset()
    assert b.frame_count() == 0
    _, presses2, failures2 = run_script(b)
    second = digest(b) | {"presses": presses2, "failures": len(failures2)}
    return {
        "bedroom": bedroom,
        "failures": failures,
        "runs": [first, second] + [_collect(w) for w in workers],
    }


@pytest.fixture()
def bedroom(rom_path, script_runs):
    b = _bridge(rom_path)
    b.load_state_bytes(script_runs["bedroom"])
    return b


# --- the done test -----------------------------------------------------------

def test_1000_presses_none_dropped_or_doubled(script_runs):
    first = script_runs["runs"][0]
    assert first["presses"] == 1000
    assert script_runs["failures"] == [], script_runs["failures"][:10]


def test_same_script_is_byte_identical_after_reset_and_in_fresh_processes(script_runs):
    first, *others = script_runs["runs"]
    for other in others:
        assert other == first  # frame, full state bytes, RAM, frame count, press checks


# --- input timing ------------------------------------------------------------

def test_press_advances_exactly_hold_plus_release_frames(bedroom):
    native = bedroom._native
    for hold, release in [(1, 0), (1, 1), (12, 12), (3, 40)]:
        before, core_before = bedroom.frame_count(), native.frameCounter(native)
        bedroom.press(Button.B, hold, release)
        assert bedroom.frame_count() - before == hold + release
        assert native.frameCounter(native) - core_before == hold + release
    bedroom.step(0)
    for bad in [(0, 5), (-1, 5), (5, -1), (1.5, 5)]:
        with pytest.raises(ValueError):
            bedroom.press(Button.A, *bad)
    with pytest.raises(ValueError):
        bedroom.step(-1)


def test_keys_are_seen_in_the_first_frame_of_the_next_step(bedroom):
    # The bedroom is lag-free: FireRed reads keys early in each frame's VBlank,
    # inside the next runFrame, so step(1) after set_keys() delivers the key.
    assert bedroom.read16(MAIN_HELD_KEYS) == 0
    bedroom.set_keys([Button.B])
    assert bedroom.read16(MAIN_HELD_KEYS) == 0  # nothing happens until a step
    bedroom.step(1)
    assert bedroom.read16(MAIN_HELD_KEYS) == _KEY_MASK[Button.B]
    assert bedroom.read16(MAIN_NEW_KEYS) == _KEY_MASK[Button.B]
    bedroom.step(1)
    assert bedroom.read16(MAIN_NEW_KEYS) == 0  # an edge, not a level
    bedroom.set_keys([])
    bedroom.step(1)
    assert bedroom.read16(MAIN_HELD_KEYS) == 0
    assert bedroom.held_keys() == ()


def _player(b):
    sb1 = b.read32(G_SAVE_BLOCK1_PTR)
    obj = G_OBJECT_EVENTS + 0x24 * b.read8(G_PLAYER_AVATAR + 5)
    return b.read16(sb1), b.read16(sb1 + 2), b.read8(obj + 0x18) & 0xF


def test_default_press_walks_exactly_one_tile_whichever_way_the_player_faced(bedroom):
    # The bedroom script leaves the player at (6,6) facing north (2).
    assert _player(bedroom) == (6, 6, 2)
    moves = {Button.LEFT: (-1, 0, 3), Button.DOWN: (0, 1, 1), Button.RIGHT: (1, 0, 4), Button.UP: (0, -1, 2)}
    for button in [Button.LEFT, Button.LEFT, Button.DOWN, Button.RIGHT, Button.RIGHT, Button.UP]:
        x, y, _ = _player(bedroom)
        dx, dy, facing = moves[button]
        bedroom.press(button)  # turns first when facing elsewhere, then one step
        bedroom.step(20)
        assert _player(bedroom) == (x + dx, y + dy, facing), button


# --- memory ------------------------------------------------------------------

def test_reads_match_rom_header_and_each_other(bedroom):
    assert bedroom.read_range(0x080000A0, 16) == b"POKEMON FIREBPRE"
    assert bedroom.read8(0x080000BC) == 0
    rng = random.Random(1)
    for base, size in [(0x02000000, 0x40000), (0x03000000, 0x8000), (0x08000000, 0x1000000)]:
        for _ in range(200):
            a = base + rng.randrange(size - 4)
            raw = bedroom.read_range(a, 4)
            assert bedroom.read8(a) == raw[0]
            assert bedroom.read16(a) == int.from_bytes(raw[:2], "little")
            assert bedroom.read32(a) == int.from_bytes(raw, "little")
    assert len(bedroom.read_range(0x0203F000, 0x1000)) == 0x1000  # up to the last EWRAM byte
    for address, length in [(0x0203FFFF, 2), (0x00000000, 1), (0x04000000, 2), (0x01FFFFFF, 1),
                            (0x09000000, 1), (0x0E000000, 1)]:
        with pytest.raises(ValueError):
            bedroom.read_range(address, length)


def test_reads_are_live_not_cached(bedroom):
    before = bedroom.read32(MAIN_VBLANK_COUNTER2)
    bedroom.step(5)
    assert bedroom.read32(MAIN_VBLANK_COUNTER2) - before == 5


def test_read_range_of_4096_bytes_is_one_copy(bedroom):
    n = 2000
    start = time.perf_counter()
    for _ in range(n):
        bedroom.read_range(0x02024284, 4096)
    per_call = (time.perf_counter() - start) / n
    assert per_call < 100e-6, f"{per_call * 1e6:.1f} us per 4 KB read"  # a per-byte loop takes ~1 ms


# --- video -------------------------------------------------------------------

def test_frame_is_a_new_rgb_image_that_does_not_alias_the_video_buffer(bedroom):
    first = bedroom.frame()
    assert first.size == (240, 160) and first.mode == "RGB"
    pixels = first.tobytes()
    bedroom.press(Button.START)  # opens the start menu: the screen changes
    bedroom.step(30)
    second = bedroom.frame()
    assert second.tobytes() != pixels
    assert first.tobytes() == pixels  # an image already returned did not change
    assert second is not bedroom.frame()


def test_frame_channel_order_matches_palette_ram(bedroom):
    # Every pixel of a plain overworld frame is some palette colour. Convert the
    # BGR555 entries the way mGBA does (5 bits to 8: c << 3 | c >> 2) and check the
    # frame's RGB bytes against them, and against the same with red and blue swapped.
    pal = bedroom.read_range(0x05000000, 0x400)
    rgb, bgr = set(), set()
    for i in range(0, 0x400, 2):
        c = int.from_bytes(pal[i:i + 2], "little")
        r, g, b = ((c >> s & 0x1F) for s in (0, 5, 10))
        r, g, b = ((v << 3) | (v >> 2) for v in (r, g, b))
        rgb.add((r, g, b))
        bgr.add((b, g, r))
    data = bedroom.frame().tobytes()
    pixels = [tuple(data[i:i + 3]) for i in range(0, len(data), 3)]
    assert all(p in rgb for p in pixels)
    # Only pixels whose red and blue differ can tell the two orders apart.
    telling = [p for p in pixels if p[0] != p[2]]
    assert len(telling) > len(pixels) // 4
    swapped = sum(p in bgr for p in telling) / len(telling)
    assert swapped < 0.2, swapped


# --- states ------------------------------------------------------------------

def test_state_round_trip_restores_frame_keys_and_count(bedroom):
    bedroom.step(10)
    saved, frame = bedroom.state_bytes(), bedroom.frame().tobytes()
    bedroom.press(Button.START)
    bedroom.step(30)
    after = bedroom.state_bytes()
    bedroom.set_keys([Button.A, Button.B])
    bedroom.load_state_bytes(saved)
    assert bedroom.frame().tobytes() == frame  # not the start-menu frame from before the load
    assert bedroom.frame_count() == 0
    assert bedroom.held_keys() == ()
    assert bedroom._native.getKeys(bedroom._native) == 0
    bedroom.press(Button.START)
    bedroom.step(30)
    once = bedroom.state_bytes()
    bedroom.load_state_bytes(saved)
    bedroom.press(Button.START)
    bedroom.step(30)
    assert bedroom.state_bytes() == once  # loading the same state twice replays byte for byte
    from harness.emu.bridge import _png_state_parts
    assert _masked(_png_state_parts(once)[0]) == _masked(_png_state_parts(after)[0])


def _masked(raw):
    raw = bytearray(raw)
    for lo, hi in AUDIO_STATE_RANGES:
        raw[lo:hi] = bytes(hi - lo)
    return bytes(raw)


def test_state_file_continues_identically_in_fresh_processes(rom_path, script_runs, tmp_path):
    # Reference: a bridge that plays from power-on to the bedroom and continues
    # without ever loading. Two fresh processes load the saved file instead.
    path = tmp_path / "bedroom.ss"
    path.write_bytes(script_runs["bedroom"])
    workers = [_spawn("continue", rom_path, path) for _ in range(2)]
    b = _bridge(rom_path)
    boot_to_bedroom(b)
    assert b.state_bytes() == script_runs["bedroom"]
    continue_from_bedroom(b)
    unloaded = digest(b)
    loaded = [_collect(w) for w in workers]
    assert loaded[0] == loaded[1]  # two processes loading the same file: byte-identical
    for key in ("frame", "ram", "state_without_audio"):
        assert loaded[0][key] == unloaded[key], key
    # The full state bytes differ from a run that never loaded, but only in mGBA's
    # PSG audio bookkeeping, which does not round-trip exactly through a state.


def test_refuses_states_it_cannot_load_faithfully(bedroom):
    from harness.emu.bridge import StateError
    good = bedroom.state_bytes()
    for bad in [b"", b"not a state", good[:200], good[:8] + b"\0" * 100]:
        with pytest.raises(StateError):
            bedroom.load_state_bytes(bad)
    raw = bytes(bedroom._native.stateSize(bedroom._native))
    with pytest.raises(StateError):  # a raw state has no screenshot and no flash
        bedroom.load_state_bytes(raw)
    bedroom.load_state_bytes(good)


def test_save_state_file_round_trip(bedroom, tmp_path):
    path = tmp_path / "s.ss"
    bedroom.save_state(path)
    frame = bedroom.frame().tobytes()
    assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"  # an mGBA state is a PNG of the screen
    bedroom.step(50)
    bedroom.load_state(path)
    assert bedroom.frame().tobytes() == frame


# --- identity and machine independence ---------------------------------------

def test_identity(rom_path):
    b = _bridge(rom_path)
    assert isinstance(b, Bridge)
    assert b.game_code() == "BPRE"
    assert b.rom_revision() == 0
    assert b.rom_sha1() == "41cb23d8dccc8ebd7c649cd8fbb58eeace6e2fdc"
    assert b.core_version().startswith("mGBA 0.10.5 (26b7884")


def test_nothing_comes_from_the_machine(rom_path):
    from mgba._pylib import ffi
    b = _bridge(rom_path)
    gba = ffi.cast("struct GBA*", b._native.board)
    assert gba.biosVf == ffi.NULL  # mGBA's built-in BIOS, never a file
    assert gba.memory.hw.devices == 0  # no RTC or other cartridge hardware
    assert gba.memory.savedata.vf == ffi.NULL  # flash lives only in memory
    b.step(1000)
    # Flash is erased at power-on and the game does not write it before a save.
    assert _flash(b.state_bytes()) == b"\xff" * 0x20000


def _flash(state):
    import struct
    import zlib
    pos = 8
    while pos < len(state):
        length, kind = struct.unpack(">I4s", state[pos:pos + 8])
        body = state[pos + 8:pos + 8 + length]
        if kind == b"gbAx" and struct.unpack("<I", body[:4])[0] == 2:
            return zlib.decompress(body[8:])
        pos += 12 + length
    raise AssertionError("no flash in state")


def test_stray_files_next_to_the_rom_are_ignored(rom_path, tmp_path):
    link = tmp_path / "game.gba"
    link.symlink_to(Path(rom_path).resolve())  # a link, never a copy of the ROM
    junk = bytes(random.Random(2).randrange(256) for _ in range(0x20000))
    for name in ("game.sav", "game.ips", "game.ups", "game.bps", "game.cheats", "game.ss1"):
        (tmp_path / name).write_bytes(junk)
    beside, plain = _bridge(link), _bridge(rom_path)
    beside.step(2000)
    plain.step(2000)
    assert beside.state_bytes() == plain.state_bytes()


def test_reset_is_a_fresh_power_on(rom_path):
    b = _bridge(rom_path)
    b.step(300)
    b.press(Button.START)
    b.reset()
    assert b.frame_count() == 0 and b.held_keys() == ()
    b.step(1500)
    fresh = _bridge(rom_path)
    fresh.step(1500)
    assert b.state_bytes() == fresh.state_bytes()


if __name__ == "__main__":
    _worker(sys.argv[1:])
