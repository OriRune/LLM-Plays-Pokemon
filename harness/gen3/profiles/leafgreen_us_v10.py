"""The Pokemon LeafGreen US v1.0 profile (game code BPGE, revision 0), WP9.1.

pret ``pokefirered`` builds both games from one source (``make leafgreen``); the addresses come from
``pokeleafgreen.sym`` through the same names list as FireRed's (``tools/symbols_firered.txt``). Every
RAM symbol the harness reads sits at the same address in both games; only ROM addresses differ.

The map, flag, constant and field tables are FireRed's (``firered_us_v10_data``): the source
files they are parsed from have no ``FIRERED`` / ``LEAFGREEN`` conditional (checked at commit
e93eb12a). What does differ between the versions is ROM data the harness reads through symbols
(the intro's name lists, the title screen, wild encounters, the Game Corner prizes, Deoxys' form).
The names are read from the LeafGreen ROM itself (WP8.68); before a ROM is loaded, FireRed's lab copy.
"""
from __future__ import annotations

from . import leafgreen_us_v10_symbols as _symbols
from .firered_us_v10 import (CORE_VERSION, FAST_HOLD_FRAMES, LAB_NAMES, PRESS_HOLD_FRAMES, PRESS_RELEASE_FRAMES,
                             SLOPE_TILE_FRAMES)
from .firered_us_v10_data import consts as _consts
from .firered_us_v10_data import flags as _flags
from .firered_us_v10_data import maps as _maps
from .profile import Profile
from .rom_names import NameBook

# The ROM in roms/ (a 2004 scene release, with "Leaf Green.ips" beside it) is not the clean dump:
# it differs from it in 7 bytes at 0x1DED35, inside IdentifyFlash (src/agb_flash.c), where the
# loop that matches the flash chip's id against gFlashTypes was cut so the first entry is always
# taken. Applying the 20-byte IPS (one record: those 7 bytes) gives exactly the clean dump
# (SHA-1 574fa542..., CRC32 d69c96cc). Saving to flash was checked on this dump in mGBA (WP9.1).
SCENE_DUMP_SHA1 = "7e9b473205b244f92b57bca6703468d9985c2219"

LEAFGREEN_US_V10 = Profile(
    name="Pokemon LeafGreen (US) v1.0",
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
    states_name="leafgreen",
    rom_sha1_variants={SCENE_DUMP_SHA1: "scene dump: 7 bytes of IdentifyFlash at 0x1DED35 differ "
                                        "(the clean dump is this one with 'Leaf Green.ips' applied)"},
)
