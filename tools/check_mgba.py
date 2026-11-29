"""Smoke test (WP1.1): prove the libmgba Python bindings load the ROM, step frames and give a frame.

Usage: .venv/bin/python tools/check_mgba.py "<rom path>" <out dir>
"""
import hashlib
import sys
import time
from pathlib import Path

import mgba.core
import mgba.image
import mgba.log

rom, out = sys.argv[1], Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
mgba.log.silence()

core = mgba.core.load_path(rom)
assert core is not None, "ROM did not load"
width, height = core.desired_video_dimensions()
image = mgba.image.Image(width, height)
core.set_video_buffer(image)
core.reset()
print("platform", core.platform, "size", (width, height), "title", core.game_title, "code", core.game_code)


def snap(name):
    pil = image.to_pil().convert("RGB")
    pil.save(out / f"{name}.png")
    return hashlib.sha1(pil.tobytes()).hexdigest()[:12]


t = time.perf_counter()
for _ in range(600):
    core.run_frame()
dt = time.perf_counter() - t
print(f"600 frames in {dt:.3f}s = {600/dt:.0f} fps; frame counter {core.frame_counter}")
print("frame 600 hash", snap("frame_0600"))

# Press A/START a few times to get past the title screens, to show input works.
for i in range(12):
    core.set_keys(core.KEY_A if i % 2 else core.KEY_START)
    for _ in range(6):
        core.run_frame()
    core.clear_keys(core.KEY_A, core.KEY_START)
    for _ in range(114):
        core.run_frame()
print("frame", core.frame_counter, "hash", snap("frame_after_input"))

# Memory read and save-state round trip.
print("ROM header bytes at 0x080000A0:", bytes(core.memory.u8[0x080000A0 + i] for i in range(12)))
state = core.save_raw_state()
before = snap("state_before")
for _ in range(300):
    core.run_frame()
core.load_raw_state(state)
core.run_frame()
print("state bytes", len(bytes(mgba.core.ffi.buffer(state))) if hasattr(mgba.core, "ffi") else "n/a")
