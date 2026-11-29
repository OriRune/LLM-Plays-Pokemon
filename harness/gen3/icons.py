"""Party icons, read from the game's own data (the ROM) at run time (WP8.6).

The party-menu icons of FireRed are uncompressed 4 bits-per-pixel pictures in the ROM
(pret ``src/pokemon_icon.c``): ``gMonIconTable`` holds a pointer to each species' image, which
is 32 by 64 pixels, two animation frames of 32 by 32 one above the other, stored as the
sprite's tiles in order (4 by 4 tiles of 8 by 8 pixels, each tile row by row, the left pixel
in the low nibble). ``gMonIconPaletteIndices`` says which of the three 16-colour palettes in
``gMonIconPalettes`` (15-bit BGR) a species uses; colour 0 of every palette is transparent.

Nothing here is stored in the repository: ``read_icon`` turns the first frame into a small RGBA
PNG when asked and the caller keeps it under ``runs/``. Reads only; never steps the emulator.

The icon is chosen as ``GetIconSpecies`` does: an egg shows the egg, Unown shows its letter
(from the personality value), and anything past the last real species the question mark.
"""
from __future__ import annotations

import io
import struct
from typing import Sequence

from PIL import Image

from harness.gen3.profiles.profile import Profile

ICON_COUNT = 440                   # gMonIconTable: 0x6E0 bytes of pointers
ICON_SIZE = 32                     # one frame is 32 by 32 pixels
FRAME_BYTES = ICON_SIZE * ICON_SIZE // 2   # 4 bits per pixel: 512 bytes
TILES_PER_ROW = ICON_SIZE // 8
PALETTE_COUNT = 3                  # gMonIconPalettes[3][16]; the game never uses another
NUM_SPECIES = 412                  # SPECIES_EGG, which is also the number of species (constants/species.h)
SPECIES_EGG = 412
SPECIES_UNOWN = 201
SPECIES_UNOWN_B = NUM_SPECIES + 1  # the letters B to Z and ! ? follow the egg in the icon table
ROM_START, ROM_END = 0x08000000, 0x0A000000


def icon_index(species: int, personality: int = 0, is_egg: bool = False) -> int:
    """The ``gMonIconTable`` index for a Pokémon (pret ``GetIconSpecies``)."""
    if is_egg:
        return SPECIES_EGG
    if species == SPECIES_UNOWN:
        letter = 0
        if personality:
            letter = (((personality & 0x3000000) >> 18) | ((personality & 0x30000) >> 12)
                      | ((personality & 0x300) >> 6) | (personality & 0x3)) % 0x1C
        return SPECIES_UNOWN if letter == 0 else letter + SPECIES_UNOWN_B - 1
    return 0 if species > NUM_SPECIES else species


def color_rgb(value: int) -> tuple[int, int, int]:
    """A 15-bit BGR colour (``0bbbbbgggggrrrrr``) as 8-bit RGB, the way the GBA's picture would show it."""
    r, g, b = value & 31, (value >> 5) & 31, (value >> 10) & 31
    return (r << 3 | r >> 2, g << 3 | g >> 2, b << 3 | b >> 2)


def decode_frame(tiles: bytes, palette: Sequence[int]) -> Image.Image:
    """The 32 by 32 RGBA picture of one frame of tile data, colour 0 transparent."""
    if len(tiles) < FRAME_BYTES:
        raise ValueError(f"an icon frame is {FRAME_BYTES} bytes, got {len(tiles)}")
    if len(palette) < 16:
        raise ValueError("a palette has 16 colours")
    colors = [color_rgb(c) + (255,) for c in palette[:16]]
    colors[0] = (0, 0, 0, 0)
    image = Image.new("RGBA", (ICON_SIZE, ICON_SIZE))
    pixels = image.load()
    for tile in range(TILES_PER_ROW * TILES_PER_ROW):
        tx, ty = (tile % TILES_PER_ROW) * 8, (tile // TILES_PER_ROW) * 8
        base = tile * 32
        for row in range(8):
            for pair in range(4):
                byte = tiles[base + row * 4 + pair]
                pixels[tx + pair * 2, ty + row] = colors[byte & 15]
                pixels[tx + pair * 2 + 1, ty + row] = colors[byte >> 4]
    return image


def read_icon(bridge, profile: Profile, index: int) -> bytes | None:
    """The first frame of icon ``index`` as RGBA PNG bytes, or None when the ROM has no such icon
    (an index out of range, or a pointer that is not into the ROM)."""
    if not 0 <= index < ICON_COUNT:
        return None
    pointer = bridge.read32(profile.symbol("gMonIconTable") + 4 * index)
    if not ROM_START <= pointer < ROM_END - FRAME_BYTES:
        return None
    palette_index = bridge.read8(profile.symbol("gMonIconPaletteIndices") + index)
    if palette_index >= PALETTE_COUNT:
        palette_index = 0
    palette = struct.unpack("<16H", bridge.read_range(profile.symbol("gMonIconPalettes") + 32 * palette_index, 32))
    image = decode_frame(bridge.read_range(pointer, FRAME_BYTES), palette)
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


class IconCache:
    """``read_icon`` remembered per index, for one adapter (the ROM does not change)."""

    def __init__(self, bridge, profile: Profile):
        self._bridge, self._profile = bridge, profile
        self._cache: dict[int, bytes | None] = {}

    def get(self, key: str) -> bytes | None:
        """The picture for an icon key (the table index as text), or None for anything unknown."""
        try:
            index = int(key)
        except (TypeError, ValueError):
            return None
        if index not in self._cache:
            self._cache[index] = read_icon(self._bridge, self._profile, index)
        return self._cache[index]
