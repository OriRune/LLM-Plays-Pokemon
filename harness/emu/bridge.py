"""The emulator bridge: an in-process mGBA 0.10.5 core behind the ``Bridge`` protocol.

Facts this module relies on, each checked in the emulator (see tests/test_bridge.py
and the WP1.2 report):

- ``runFrame`` runs from the start of one VBlank (VCOUNT 160) to the start of the
  next, so the video buffer holds a complete frame when it returns. FireRed reads
  KEYINPUT once per main-loop pass, at VCOUNT 165-201, i.e. early in the next
  ``runFrame``. Keys set before ``step()`` are therefore seen in that step's first
  frame, unless the game is lagging (a frame with no read; never two reads).
- The ROM is loaded from an in-memory copy, never by path, so mGBA never learns
  the ROM's directory and cannot autoload a ``.sav``, patch or cheat file next
  to it. Flash starts erased (0xFF) and lives only in memory.
- No BIOS file is loaded; mGBA's built-in high-level BIOS is used, the same on
  every machine. The cartridge has no RTC, and the RTC source is pinned anyway.
- State files are mGBA's own PNG state format: the screenshot, the raw core state
  and the flash contents. The screenshot is what makes ``frame()`` right after a
  load show the loaded frame instead of the frame from before the load.
- A load does not round-trip mGBA's PSG audio bookkeeping exactly, so a run that
  loaded a state and one that never did can differ in those state bytes (and in
  sound) while RAM, VRAM, I/O and frames stay identical. Two loads of the same
  state always replay byte for byte.
"""
from __future__ import annotations

import collections
import hashlib
import struct
import sys
import zlib
from pathlib import Path
from typing import Sequence

import mgba
import mgba.core
import mgba.image
import mgba.log
from mgba._pylib import ffi, lib  # the bindings' cffi module
from PIL import Image

from harness.core.interfaces import Button

WIDTH, HEIGHT = 240, 160

# Default press timing, in frames, from measurements in FireRed (WP1.2 report):
# - The game reads keys once per main-loop pass. A pass usually takes one frame,
#   but each start-menu cursor move costs 2-4 frames with no key read, and scene
#   changes up to 12. A hold or release shorter than such a gap can be missed
#   (200 DOWN presses in the start menu at 1+1 frames moved the cursor 77 times).
# - In the overworld, a direction held 1-16 frames while facing that way walks
#   exactly one tile (17+ walks two). Facing another way, 1-8 frames only turns,
#   9-24 turns and walks one tile. 12 is inside both one-tile windows, so a
#   direction press is one step whichever way the player faced.
# - Key repeat in menus starts after 40 held reads, far above 12.
DEFAULT_HOLD_FRAMES = 12
DEFAULT_RELEASE_FRAMES = 12

_KEY_BITS = {
    Button.A: 1 << lib.GBA_KEY_A,
    Button.B: 1 << lib.GBA_KEY_B,
    Button.SELECT: 1 << lib.GBA_KEY_SELECT,
    Button.START: 1 << lib.GBA_KEY_START,
    Button.RIGHT: 1 << lib.GBA_KEY_RIGHT,
    Button.LEFT: 1 << lib.GBA_KEY_LEFT,
    Button.UP: 1 << lib.GBA_KEY_UP,
    Button.DOWN: 1 << lib.GBA_KEY_DOWN,
}

# Regions readable through read8/16/32/read_range, by the top byte of the address:
# (mGBA block id, base address, name). Each is a flat array inside the core, read
# directly rather than through the CPU bus, so a read never has side effects (bus
# reads of I/O registers or flash do). The block pointer is looked up on every read:
# mGBA replaces the ROM buffer with a copy about 12 frames after power-on (FireRed
# writes to the AGB-print area of the cartridge space), so a cached ROM pointer
# would dangle.
_REGIONS = {
    0x02: (lib.REGION_WORKING_RAM, 0x02000000, "EWRAM"),
    0x03: (lib.REGION_WORKING_IRAM, 0x03000000, "IWRAM"),
    0x05: (lib.REGION_PALETTE_RAM, 0x05000000, "palette RAM"),
    0x06: (lib.REGION_VRAM, 0x06000000, "VRAM"),
    0x07: (lib.REGION_OAM, 0x07000000, "OAM"),
    0x08: (lib.REGION_CART0, 0x08000000, "ROM"),
}

# Regions write_range may change: the two work RAMs only (see write_range).
_WRITABLE = frozenset({0x02, 0x03})

# SAVESTATE_SCREENSHOT | SAVESTATE_SAVEDATA from include/mgba/core/serialize.h
# (#defines, so cffi does not expose them).
_SAVESTATE_FLAGS = 1 | 2
_LOG_LEVELS = lib.mLOG_WARN | lib.mLOG_ERROR | lib.mLOG_FATAL


class _Log(mgba.log.Logger):
    """Keeps mGBA's warnings and errors in memory instead of printing them.

    mGBA logs several debug lines per frame (DMA starts, BIOS calls). A C-level
    filter drops everything below WARN before it reaches Python.
    """

    def __init__(self):
        super().__init__()
        self._filter = ffi.new("struct mLogFilter*")
        lib.mLogFilterInit(self._filter)
        self._filter.defaultLevels = _LOG_LEVELS
        self._native.filter = self._filter
        self.messages: collections.deque[str] = collections.deque(maxlen=200)

    def log(self, category, level, message):
        self.messages.append(f"{self.category_name(category)}: {ffi.string(message).decode('utf-8', 'replace')}")


_log = _Log()
mgba.log.install_default(_log)  # process-wide in mGBA; this module is its only user


class StateError(RuntimeError):
    """A state was refused. If mGBA had already started loading it, the core is in an
    unknown condition: load a good state or reset() before using the bridge again."""


def _png_state_parts(data: bytes) -> tuple[bytes, set[int]]:
    """The raw core state and the extdata tags inside an mGBA PNG state file."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise StateError("not an mGBA PNG state (raw states carry no screenshot or flash)")
    raw, tags, pos = None, set(), 8
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if kind == b"IHDR" and struct.unpack(">II", body[:8]) != (WIDTH, HEIGHT):
            raise StateError("state screenshot is not 240x160")
        if kind == b"gbAs":
            raw = zlib.decompress(body)
        elif kind == b"gbAx":
            tags.add(struct.unpack("<I", body[:4])[0])
        pos += 12 + length
    if raw is None:
        raise StateError("PNG has no gbAs chunk: not an mGBA state")
    return raw, tags


class MgbaBridge:
    """A paused-by-default mGBA core. Time only advances inside step() and press()."""

    def __init__(self, rom_path: str | Path):
        if sys.byteorder != "little":
            raise RuntimeError("reads assume a little-endian host")
        self._rom = Path(rom_path).read_bytes()
        self._sha1 = hashlib.sha1(self._rom).hexdigest()
        self._core = None
        self._boot()

    # ------------------------------------------------------------------
    # Power and time

    def _boot(self) -> None:
        """Build a fresh core from the in-memory ROM and power it on."""
        vf = lib.VFileMemChunk(ffi.from_buffer(self._rom), len(self._rom))
        if vf == ffi.NULL:
            raise RuntimeError("could not allocate the ROM buffer")
        native = lib.mCoreFindVF(vf)
        if native == ffi.NULL:
            vf.close(vf)
            raise RuntimeError("mGBA does not recognise this ROM")
        core = mgba.core.Core._init(native)
        if not isinstance(core, mgba.core.Core) or core.platform != lib.mPLATFORM_GBA:
            raise RuntimeError("not a GBA ROM")
        if not core._core.loadROM(core._core, vf):  # the core now owns vf
            vf.close(vf)
            raise RuntimeError("mGBA could not load the ROM")
        # Pin everything that could otherwise come from the machine.
        core._core.opts.useBios = False  # never look for gba_bios.bin in ~/.config/mgba
        core._core.opts.skipBios = False  # the built-in BIOS jumps straight to the cartridge
        core._core.rtc.override = lib.RTC_FIXED  # the cart has no RTC; pinned regardless
        core._core.rtc.value = 0
        self._image = mgba.image.Image(WIDTH, HEIGHT)
        core.set_video_buffer(self._image)
        core.reset()

        self._core = core
        self._native = core._core
        self._run_frame = self._native.runFrame
        self._keys = 0
        self._native.setKeys(self._native, 0)
        self._frames = 0
        self._size_out = ffi.new("size_t*")

    def reset(self) -> None:
        """Power-cycle: a brand-new core, flash erased, keys released, frame_count() 0.

        After reset() the bridge is indistinguishable from a newly created one.
        """
        self._core = None
        self._boot()

    def step(self, frames: int = 1) -> None:
        if not isinstance(frames, int) or frames < 0:
            raise ValueError(f"frames must be a non-negative int, got {frames!r}")
        native, run = self._native, self._run_frame
        before = native.frameCounter(native)
        for _ in range(frames):
            run(native)
        after = native.frameCounter(native)
        if (after - before) & 0xFFFFFFFF != frames:  # runFrame has a cycle cap; never seen to hit it
            raise RuntimeError(f"core ran {after - before} video frames for step({frames})")
        self._frames += frames

    def set_keys(self, buttons: Sequence[Button]) -> None:
        keys = 0
        for button in buttons:
            keys |= _KEY_BITS[Button(button)]
        self._keys = keys
        self._native.setKeys(self._native, keys)

    def press(self, button: Button, hold_frames: int = DEFAULT_HOLD_FRAMES,
              release_frames: int = DEFAULT_RELEASE_FRAMES) -> None:
        if not isinstance(hold_frames, int) or hold_frames < 1:
            raise ValueError(f"hold_frames must be an int >= 1, got {hold_frames!r}")
        if not isinstance(release_frames, int) or release_frames < 0:
            raise ValueError(f"release_frames must be an int >= 0, got {release_frames!r}")
        self.set_keys([button])
        self.step(hold_frames)
        self.set_keys([])
        self.step(release_frames)

    def held_keys(self) -> tuple[Button, ...]:
        """The buttons currently held, for the manual-play window."""
        return tuple(b for b, bit in _KEY_BITS.items() if self._keys & bit)

    def frame_count(self) -> int:
        return self._frames

    # ------------------------------------------------------------------
    # Memory

    def _pointer(self, address: int, length: int, verb: str = "read"):
        """A char* to ``address`` in the core's live memory, after a bounds check."""
        region = _REGIONS.get(address >> 24)
        if region is not None and length >= 0:
            block, base, name = region
            ptr = self._native.getMemoryBlock(self._native, block, self._size_out)
            if ptr != ffi.NULL and address + length <= base + self._size_out[0]:
                return ffi.cast("char*", ptr) + (address - base)
        raise ValueError(f"cannot {verb} {length} bytes at {address:#010x}: not inside one of "
                         "EWRAM, IWRAM, palette RAM, VRAM, OAM or ROM (mirrors are not mapped)")

    def read8(self, address: int) -> int:
        return ffi.unpack(self._pointer(address, 1), 1)[0]

    def read16(self, address: int) -> int:
        return int.from_bytes(ffi.unpack(self._pointer(address, 2), 2), "little")

    def read32(self, address: int) -> int:
        return int.from_bytes(ffi.unpack(self._pointer(address, 4), 4), "little")

    def read_range(self, address: int, length: int) -> bytes:
        return ffi.unpack(self._pointer(address, length), length)

    def write_range(self, address: int, data: bytes) -> None:
        """Write ``data`` to RAM at ``address``, between frames, for operator commands.

        Only EWRAM and IWRAM can be written. The bytes go straight into the core's own
        arrays, the same ones reads come from and states are saved from, never through the
        CPU bus: a bus store to an I/O register or the cartridge has side effects, and a
        write to the ROM would change the game itself. Anything outside the two RAM regions
        (I/O, palette RAM, VRAM, OAM, ROM, mirrors) is refused with ValueError and nothing
        is written. No frame passes; the game sees the new bytes on the next step()."""
        data = bytes(data)
        if address >> 24 not in _WRITABLE:
            raise ValueError(f"cannot write {len(data)} bytes at {address:#010x}: only EWRAM "
                             "(0x02000000) and IWRAM (0x03000000) are writable")
        ptr = self._pointer(address, len(data), "write")
        if data:
            ffi.memmove(ptr, data, len(data))

    def write8(self, address: int, value: int) -> None:
        self.write_range(address, int(value).to_bytes(1, "little"))

    def write16(self, address: int, value: int) -> None:
        self.write_range(address, int(value).to_bytes(2, "little"))

    def write32(self, address: int, value: int) -> None:
        self.write_range(address, int(value).to_bytes(4, "little"))

    # ------------------------------------------------------------------
    # Video

    def frame(self) -> Image.Image:
        # The core writes 32-bit pixels as R, G, B, X bytes; frombytes copies.
        return Image.frombytes("RGB", (WIDTH, HEIGHT), ffi.buffer(self._image.buffer), "raw", "RGBX")

    # ------------------------------------------------------------------
    # States

    def state_bytes(self) -> bytes:
        vf = lib.VFileMemChunk(ffi.NULL, 0)
        try:
            if not lib.mCoreSaveStateNamed(self._native, vf, _SAVESTATE_FLAGS):
                raise StateError("mGBA could not save the state")
            size = vf.size(vf)
            buf = ffi.new("char[]", size)
            vf.seek(vf, 0, 0)
            if vf.read(vf, buf, size) != size:
                raise StateError("short read of the saved state")
            return ffi.buffer(buf, size)[:]
        finally:
            vf.close(vf)

    def load_state_bytes(self, data: bytes) -> None:
        """Load a state. Releases all keys and resets frame_count() to 0.

        Refuses, before touching the core, a state that is not this bridge's format,
        lacks the screenshot or flash contents, or was made by another savestate
        version, BIOS or ROM. mGBA itself only warns about the last two.
        """
        data = bytes(data)
        try:
            raw, tags = _png_state_parts(data)
        except (zlib.error, struct.error) as error:
            raise StateError(f"corrupt state: {error}") from error
        if 2 not in tags:  # EXTDATA_SAVEDATA (the screenshot is the PNG image itself)
            raise StateError("state has no flash contents (EXTDATA_SAVEDATA)")
        size = self._native.stateSize(self._native)
        ours = ffi.new("char[]", size)
        self._native.saveState(self._native, ours)
        ours = ffi.buffer(ours, 0x20)[:]
        # 0x00 version magic, 0x04 BIOS checksum, 0x08 ROM CRC32, 0x10 title and game code
        if len(raw) != size or raw[:0x0C] != ours[:0x0C] or raw[0x10:0x20] != ours[0x10:0x20]:
            raise StateError("state was made by another mGBA savestate version, BIOS or ROM")
        vf = lib.VFileFromConstMemory(ffi.from_buffer(data), len(data))
        _log.messages.clear()
        try:
            ok = lib.mCoreLoadStateNamed(self._native, vf, _SAVESTATE_FLAGS)
        finally:
            vf.close(vf)
        if not ok or _log.messages:
            raise StateError("state refused by mGBA: " + ("; ".join(_log.messages) or "load failed"))
        self.set_keys([])
        self._frames = 0

    def save_state(self, path: Path) -> None:
        Path(path).write_bytes(self.state_bytes())

    def load_state(self, path: Path) -> None:
        self.load_state_bytes(Path(path).read_bytes())

    # ------------------------------------------------------------------
    # Identity

    def game_code(self) -> str:
        return self._rom[0xAC:0xB0].decode("ascii")

    def rom_revision(self) -> int:
        return self._rom[0xBC]

    def rom_sha1(self) -> str:
        return self._sha1

    def core_version(self) -> str:
        return f"mGBA {mgba.__version__} ({ffi.string(lib.gitCommitShort).decode()})"
