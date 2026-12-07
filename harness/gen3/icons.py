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

Badge pictures (WP8.32, for the web viewer's place panel) come from the trainer card's own data
(pret ``src/trainer_card.c``): ``sKantoTrainerCardBadges_Gfx`` is LZ77-compressed 4bpp tiles, 16 tiles
wide and 2 high, badge ``i`` drawn from tiles ``2i``, ``2i + 1``, ``2i + 16`` and ``2i + 17``
(``DrawStarsAndBadgesOnCard``), with ``sKantoTrainerCardBadges_Pal``. Keys ``badge:0`` to ``badge:7``;
like the party icons, never stored in the repository.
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


BADGE_COUNT = 8
BADGE_SIZE = 16
BADGE_SHEET_TILES = 16             # tiles per row of the decompressed sheet
BADGE_PREFIX = "badge:"


def badge_key(index: int) -> str:
    """The icon key of badge ``index`` (0 is the first badge)."""
    return f"{BADGE_PREFIX}{index}"


def lz77_decompress(data: bytes, limit: int = 1 << 20) -> bytes:
    """The GBA BIOS's LZ77 (``LZ77UnCompWram``, type 0x10): a 4-byte header (type, then the size in its
    top 24 bits), then groups of a flag byte and 8 items, high bit first: 0 a literal byte, 1 a copy of
    ``(b0 >> 4) + 3`` bytes from ``((b0 & 15) << 8 | b1) + 1`` back."""
    if len(data) < 4 or data[0] != 0x10:
        raise ValueError("not LZ77 data")
    size = int.from_bytes(data[1:4], "little")
    if size > limit:
        raise ValueError(f"LZ77 data of {size} bytes is more than expected")
    out = bytearray()
    at = 4
    while len(out) < size:
        if at >= len(data):
            raise ValueError("LZ77 data ends early")
        flags = data[at]
        at += 1
        for bit in range(7, -1, -1):
            if len(out) >= size:
                break
            if flags >> bit & 1:
                if at + 1 >= len(data):
                    raise ValueError("LZ77 data ends early")
                b0, b1 = data[at], data[at + 1]
                at += 2
                back = ((b0 & 15) << 8 | b1) + 1
                if back > len(out):
                    raise ValueError("LZ77 copy from before the start")
                for _ in range((b0 >> 4) + 3):
                    out.append(out[-back])
            else:
                if at >= len(data):
                    raise ValueError("LZ77 data ends early")
                out.append(data[at])
                at += 1
    return bytes(out[:size])


def badge_indices(sheet: bytes, index: int) -> list[list[int]]:
    """Badge ``index``'s 16 by 16 palette indices from the decompressed badge sheet."""
    rows = [[0] * BADGE_SIZE for _ in range(BADGE_SIZE)]
    for k, tile in enumerate((2 * index, 2 * index + 1, 2 * index + BADGE_SHEET_TILES, 2 * index + BADGE_SHEET_TILES + 1)):
        tx, ty = (k % 2) * 8, (k // 2) * 8
        base = tile * 32
        for row in range(8):
            for pair in range(4):
                byte = sheet[base + row * 4 + pair]
                rows[ty + row][tx + pair * 2] = byte & 15
                rows[ty + row][tx + pair * 2 + 1] = byte >> 4
    return rows


def read_badges(bridge, profile: Profile) -> list[bytes]:
    """The 8 badge pictures as 16 by 16 RGBA PNG bytes (colour 0 transparent), read from the ROM."""
    address = profile.symbol("sKantoTrainerCardBadges_Gfx")
    sheet = lz77_decompress(bridge.read_range(address, profile.symbol_size("sKantoTrainerCardBadges_Gfx") or 0x2A0))
    if len(sheet) < 32 * BADGE_SHEET_TILES * 2:
        raise ValueError("the badge sheet is too small")
    palette = struct.unpack("<16H", bridge.read_range(profile.symbol("sKantoTrainerCardBadges_Pal"), 32))
    colors = [color_rgb(c) + (255,) for c in palette]
    colors[0] = (0, 0, 0, 0)
    out: list[bytes] = []
    for index in range(BADGE_COUNT):
        image = Image.new("RGBA", (BADGE_SIZE, BADGE_SIZE))
        image.putdata([colors[i] for row in badge_indices(sheet, index) for i in row])
        buf = io.BytesIO()
        image.save(buf, format="PNG", optimize=True)
        out.append(buf.getvalue())
    return out


class IconCache:
    """``read_icon`` remembered per index, for one adapter (the ROM does not change); badge keys
    (``badge:N``) from ``read_badges``."""

    def __init__(self, bridge, profile: Profile):
        self._bridge, self._profile = bridge, profile
        self._cache: dict[int, bytes | None] = {}
        self._badges: list[bytes] | None = None

    def badge(self, index: int) -> bytes | None:
        if not 0 <= index < BADGE_COUNT:
            return None
        if self._badges is None:
            try:
                self._badges = read_badges(self._bridge, self._profile)
            except (ValueError, KeyError, struct.error):
                self._badges = []
        return self._badges[index] if index < len(self._badges) else None

    def get(self, key: str) -> bytes | None:
        """The picture for an icon key (the table index as text, or ``badge:N``), or None for anything unknown."""
        if isinstance(key, str) and key.startswith(BADGE_PREFIX):
            try:
                return self.badge(int(key[len(BADGE_PREFIX):]))
            except ValueError:
                return None
        try:
            index = int(key)
        except (TypeError, ValueError):
            return None
        if index not in self._cache:
            self._cache[index] = read_icon(self._bridge, self._profile, index)
        return self._cache[index]
