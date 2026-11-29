"""WP2.10: memory writes in the bridge (``MgbaBridge.write_range``, passed through ``WatchedBridge``).

A write is read back, survives emulation and is in a saved state; anything outside work RAM
(the ROM above all) is refused with nothing written.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.core.interfaces import Bridge
from harness.emu.watched import WatchedBridge

STATES = Path(__file__).resolve().parent.parent / "states" / "firered"


class _Inner:
    def __init__(self):
        self.writes = []

    def write_range(self, address, data):
        self.writes.append((address, bytes(data)))


class _Sink:
    alive = False

    def send_frame(self, width, height, rgb):
        pass


def test_watched_bridge_passes_writes_through():
    inner = _Inner()
    WatchedBridge(inner, _Sink(), speed=0).write_range(0x02000010, b"\x01\x02")
    assert inner.writes == [(0x02000010, b"\x01\x02")]


def test_the_bridge_protocol_has_write_range():
    assert "write_range" in Bridge.__dict__


@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    b = MgbaBridge(rom_path)
    b.load_state(STATES / "s1_bedroom.state")
    return b


@pytest.mark.rom
def test_a_write_reads_back_survives_steps_and_is_in_a_saved_state(bridge):
    from harness.gen3.profiles import profile_for
    from harness.gen3.reader import SB1_MONEY, Reader
    assert isinstance(bridge, Bridge)
    reader = Reader(bridge, profile_for(bridge))
    money = reader.sb1() + SB1_MONEY
    key = reader.encryption_key()
    frames = bridge.frame_count()
    bridge.write_range(money, (4321 ^ key).to_bytes(4, "little"))
    assert bridge.frame_count() == frames                     # no frame passed
    assert bridge.read32(money) == 4321 ^ key and reader.money() == 4321
    bridge.step(600)
    assert reader.money() == 4321
    saved = bridge.state_bytes()
    bridge.write32(reader.sb1() + SB1_MONEY, 99 ^ reader.encryption_key())
    assert reader.money() == 99
    bridge.load_state_bytes(saved)
    assert reader.money() == 4321
    iwram = 0x03007F00                                          # top of IWRAM (the stack area)
    bridge.write_range(iwram, b"\xAA\x55")
    assert bridge.read_range(iwram, 2) == b"\xAA\x55"
    bridge.write_range(money, b"")                              # nothing to write is fine


@pytest.mark.rom
@pytest.mark.parametrize("address, length", [
    (0x08000000, 4),        # ROM
    (0x080000AC, 1),        # ROM header (game code)
    (0x04000000, 2),        # I/O registers
    (0x05000000, 2),        # palette RAM
    (0x06000000, 2),        # VRAM
    (0x07000000, 2),        # OAM
    (0x0E000000, 1),        # flash
    (0x00000000, 4),        # BIOS
    (0x0203FFFF, 2),        # runs past the end of EWRAM
    (0x03008000, 1),        # past the end of IWRAM
])
def test_writes_outside_work_ram_are_refused(bridge, address, length):
    before = bridge.state_bytes()
    rom = bridge.read_range(0x08000000, 0xC0)
    with pytest.raises(ValueError):
        bridge.write_range(address, b"\xFF" * length)
    assert bridge.read_range(0x08000000, 0xC0) == rom
    assert bridge.state_bytes() == before
