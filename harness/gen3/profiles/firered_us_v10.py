"""The Pokemon FireRed US v1.0 profile (game code BPRE, revision 0)."""
from __future__ import annotations

from . import firered_us_v10_symbols as _symbols
from .firered_us_v10_data import consts as _consts
from .firered_us_v10_data import flags as _flags
from .firered_us_v10_data import maps as _maps
from .profile import Profile
from .rom_names import NameBook

# Measured in the bedroom and menus (AGENTS.md, "Input timing"): 12 frames inside both
# one-tile walking windows and longer than the game's busiest no-key-read gap.
PRESS_HOLD_FRAMES = 12
PRESS_RELEASE_FRAMES = 12
# WP7.61: surfing moves a tile in 8 frames and the bicycle in 6, so a 12-frame hold went 2 tiles. Measured on
# Route 19's water and Route 18 on the bicycle: surfing the way the player faces, 1 to 8 frames go one tile
# (a turn then a tile needs 10 to 17, so a surfer turning keeps PRESS_HOLD_FRAMES); on the bicycle 2 to 6
# frames go one tile, turning or not.
FAST_HOLD_FRAMES = 4
# WP7.63: on Route 17's slope the bicycle rolls down (a tile every 5 frames) whenever no direction but DOWN is
# held, and goes up or across a tile every 16 frames while UP, LEFT or RIGHT is held (measured from the foot,
# (12,159): the step onto the slope takes 6 frames, each tile after it 16; let go, it rolls back to the foot).
SLOPE_TILE_FRAMES = 16

# The generated name tables (tools/gen_tables.py), kept in the lab only: the names are read from the loaded
# ROM (profile_for, WP8.68) and this copy is used before a ROM is loaded (tests over RAM dumps) and to check
# the ROM reader entry by entry (tests/test_profile.py). The public export leaves it out.
LAB_NAMES = "harness.gen3.profiles.firered_us_v10_data.names"

# Save states in states/firered/ were made with this core.
CORE_VERSION = "mGBA 0.10.5"

FIRERED_US_V10 = Profile(
    name="Pokemon FireRed (US) v1.0",
    game_code=_symbols.GAME_CODE,
    revision=_symbols.REVISION,
    rom_sha1=_symbols.ROM_SHA1,
    core_version=CORE_VERSION,
    press_hold_frames=PRESS_HOLD_FRAMES,
    press_release_frames=PRESS_RELEASE_FRAMES,
    fast_hold_frames=FAST_HOLD_FRAMES,
    slope_tile_frames=SLOPE_TILE_FRAMES,
    symbols=_symbols.SYMBOLS,
    names=NameBook(_symbols.SYMBOLS, fallback=LAB_NAMES),
    maps=_maps.MAPS,
    map_sections=_maps.MAP_SECTIONS,
    map_types=_maps.MAP_TYPES,
    flags=_flags.FLAGS,
    vars=_flags.VARS,
    status1=_consts.STATUS1,
    substruct_orders=_consts.SUBSTRUCT_ORDERS,
)
