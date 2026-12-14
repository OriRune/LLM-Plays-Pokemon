"""The Pokédex's pages as the screen draws them (WP7.84).

Until WP7.84 a species' data page (category, height, weight, description) and its AREA page (the map with red
marks) both read "POKéDEX page: ENTEI", and turning from one to the other "Nothing changed after A": Terra spent about
70 turns there looking for where Entei was (Dec 13 to 14, 2026). Everything here is read-only. Layouts and rules from pret
``pokefirered`` (pinned commit), checked against frames:

* The data page: ``DexScreen_DrawMonDexPage``. A species seen but not caught shows question marks and no description.
* The AREA page: ``DexScreen_DrawMonAreaPage``. Its marks are one sprite whose parts ``CreatePokedexAreaMarkers``
  (src/pokedex_area_markers.c) laid out: each part is a row of ``sAreaMarkers`` (kind, x, y), one per ``DEX_AREA_*``.
  ``marked_places`` reads the parts that are drawn and gives each the name the town map has for its place, so it
  can say only what the picture shows. Where the mark comes from is never asked.
* Numbers are the National Dex's on every screen (``DexScreen_PrintMonDexNo``), three digits.
"""
from __future__ import annotations

import struct

from harness.gen3 import text as gtext
from harness.gen3.party import SPECIES_INFO_SIZE
from harness.gen3.reader import DEX_FLAGS_NO, SB1_SEEN1, SB1_SEEN2, SB2_DEX_OWNED, SB2_DEX_SEEN

# struct PokedexScreenData (src/pokedex_screen.c); state, dexSpecies: see mode.py
DEX_AREA_TASK = 0x04            # u8 areaMarkersTaskId
DEX_PAGE_SPECIES = 0x18         # u16 pageSpecies[4]: the species on a habitat's page, 0xFFFF for none
DEX_CATEGORY = 0x28             # u8 category: the habitat
DEX_LAST_PAGE = 0x2A            # u8 lastPageInCategory: one past the last page that shows anything
DEX_PAGE_NUM = 0x2B             # u8 pageNum
DEX_PAGE_COUNT = 0x2C           # u8 numMonsOnPage
DEX_PAGE_CURSOR = 0x2D          # u8 categoryCursorPosInPage
# struct PokedexEntry (include/pokedex.h)
ENTRY_SIZE = 0x24
ENTRY_HEIGHT = 0x0C             # u16 height (decimetres), u16 weight (hectograms), const u8 *description
ENTRY_CATEGORY_LENGTH = 12
DESCRIPTION_READ = 256
SPECIES_INFO_TYPES = 6          # struct SpeciesInfo: u8 types[2]
TYPE_NAME_SIZE = 7              # gTypeNames[][TYPE_NAME_LENGTH + 1]
CHAR_SPACE = 0x00
KANTO_DEX_COUNT = 151
NO_SPECIES = 0xFFFF

#: ``tileOffset`` of each marker's shape (``sSubsprites``, in the order MARKER_CIRCULAR .. MARKER_LARGE_V).
MARKER_TILES = (0, 1, 3, 5, 13, 21, 29)
NUM_DEX_AREAS = 80
MAPSEC_KANTO_START = 88         # MAPSEC_PALLET_TOWN: ``sMapNames`` starts here
#: ``DEX_AREA_*`` (include/pokedex.h) -> the map section (src/data/region_map/region_map_sections.json) whose name the
#: town map shows there. The sections src/wild_pokemon_area.c marks at another's place (the S.S. Anne at Vermilion
#: City, the underground paths at Saffron City) read as that place, which is all the mark shows.
AREA_SECTIONS = (None, *range(88, 99),                # Pallet Town .. Saffron City
                 *range(101, 126),                    # Route 1 .. Route 25
                 126, 131, 127, 141, 138, 142, 140,   # Viridian Forest, Diglett's Cave, Mt. Moon, Cerulean Cave,
                                                      # Rock Tunnel, Power Plant, Pokémon Tower
                 136, 139, 135, 132,                  # Safari Zone, Seafoam Islands, Pokémon Mansion, Victory Road
                 *range(143, 148), 149, 148,          # One Island .. Five Island, Six Island, Seven Island
                 150, 151, 152, 153, 185,             # Kindle Road, Treasure Beach, Cape Brink, Bond Bridge, Three Isle Path
                 159, 160, 161, 162,                  # Resort Gorgeous, Water Labyrinth, Five Isle Meadow, Memorial Pillar
                 *range(163, 171),                    # Outcast Island .. Tanoby Ruins
                 175, 176, 177, 181, 183, 182, 180,   # Mt. Ember, Berry Forest, Icefall Cave, Lost Cave, Altering Cave,
                                                      # Pattern Bush, Dotted Hole
                 170)                                 # DEX_AREA_TANOBY_CHAMBER: the same mark as the ruins


def dex_number(bridge, profile, species: int) -> int:
    """``SpeciesToNationalPokedexNum``; 0 for no species."""
    return bridge.read16(profile.symbol("sSpeciesToNationalPokedexNum") + 2 * (species - 1)) if species else 0


def number(n: int) -> str:
    """A Pokédex number as the screens draw it."""
    return f"No. {n:03d}"


def seen_caught(bridge, profile, n: int) -> tuple[bool, bool]:
    """(seen, caught) of National Dex number ``n``, as ``DexScreen_GetSetPokedexFlag`` answers: a seen bit counts
    only when both copies agree, a caught bit only when all the seen bits are set too."""
    i, bit = divmod(n - 1, 8)
    if not 0 <= i < DEX_FLAGS_NO:
        return False, False
    sb1, sb2 = bridge.read32(profile.symbol("gSaveBlock1Ptr")), bridge.read32(profile.symbol("gSaveBlock2Ptr"))
    seen = all(bridge.read8(at + i) >> bit & 1 for at in (sb2 + SB2_DEX_SEEN, sb1 + SB1_SEEN1, sb1 + SB1_SEEN2))
    return seen, seen and bool(bridge.read8(sb2 + SB2_DEX_OWNED + i) >> bit & 1)


def title(bridge, profile, species: int) -> str | None:
    """"No. 244 ENTEI", as both pages head themselves."""
    name = profile.species_rom_names.get(species)
    return f"{number(dex_number(bridge, profile, species))} {name}" if name else None


def height_words(decimetres: int) -> str:
    """``DexScreen_PrintMonHeight``: feet and inches, rounded as the game rounds them."""
    tenths = 10000 * decimetres // 254
    if tenths % 10 >= 5:
        tenths += 10
    feet = tenths // 120
    return f"{feet}'{(tenths - feet * 120) // 10:02d}\""


def weight_words(hectograms: int) -> str:
    """``DexScreen_PrintMonWeight``: pounds to one decimal, rounded as the game rounds them."""
    hundredths = hectograms * 100000 // 4536
    if hundredths % 10 >= 5:
        hundredths += 10
    return f"{hundredths // 100}.{hundredths % 100 // 10} lbs."


def data_lines(bridge, profile, species: int) -> list[str]:
    """What the data page prints below the name: the category, HT, WT and, for a caught species, its description."""
    n = dex_number(bridge, profile, species)
    if not seen_caught(bridge, profile, n)[1]:
        return ["??????????? POKéMON", "HT ??'??\"", "WT ????.? lbs."]
    raw = bridge.read_range(profile.symbol("gPokedexEntries") + ENTRY_SIZE * n, ENTRY_SIZE)
    # Revision 0 stops at the first space: BEEDRILL's "POISON BEE" is drawn "POISON".
    category = raw[:ENTRY_CATEGORY_LENGTH - 1]
    for stop in (CHAR_SPACE, gtext.EOS):
        category = category.split(bytes([stop]))[0]
    height, weight, description = struct.unpack_from("<HHI", raw, ENTRY_HEIGHT)
    lines = [f"{gtext.decode(category)} POKéMON", f"HT {height_words(height)}", f"WT {weight_words(weight)}"]
    if description >> 24 in (0x08, 0x09):
        text = bridge.read_range(description, DESCRIPTION_READ)
        end = text.find(bytes([gtext.EOS]))
        lines.append(gtext.decode(text[:end + 1]).strip() if end >= 0 else "")
    return [line for line in lines if line]


def type_words(bridge, profile, species: int) -> str | None:
    """The type icons the AREA page draws for a caught species ("FIRE/FLYING"), or None."""
    if not seen_caught(bridge, profile, dex_number(bridge, profile, species))[1]:
        return None
    kinds = bridge.read_range(profile.symbol("gSpeciesInfo") + SPECIES_INFO_SIZE * species + SPECIES_INFO_TYPES, 2)
    names = profile.symbol("gTypeNames")
    return "/".join(gtext.decode(bridge.read_range(names + TYPE_NAME_SIZE * k, TYPE_NAME_SIZE))
                    for k in dict.fromkeys(kinds))


def marked_places(bridge, profile, task_data: bytes) -> list[str] | None:
    """The places with a red mark on the AREA page now, by the town map's names, each once and in the order the
    game laid the marks out; [] when there is none (the page says AREA UNKNOWN). ``task_data`` is the data of
    ``Task_ShowAreaMarkers`` (struct PAM_TaskData: the subsprite count, then the pointer to the subsprites). None
    when the marks cannot be read."""
    count, parts = task_data[0], struct.unpack_from("<I", task_data, 4)[0]
    if not count:
        return []
    if parts >> 24 != 0x02 or count > 120:
        return None
    table = bridge.read_range(profile.symbol("sAreaMarkers"), 4 * NUM_DEX_AREAS)
    areas: dict[tuple[int, int, int], int] = {}
    for area in range(1, NUM_DEX_AREAS):
        shape, x, y = struct.unpack_from("<3b", table, 4 * area)
        areas.setdefault((MARKER_TILES[shape], x, y), area)
    names = profile.symbol("sMapNames")
    out: list[str] = []
    raw = bridge.read_range(parts, 4 * count)
    for i in range(count):
        x, y, word = struct.unpack_from("<bbH", raw, 4 * i)
        area = areas.get((word >> 4 & 0x3FF, x, y))
        if area is None:
            return None
        at = bridge.read32(names + 4 * (AREA_SECTIONS[area] - MAPSEC_KANTO_START))
        name = gtext.decode(bridge.read_range(at, 24).split(bytes([gtext.EOS]))[0])
        if name not in out:
            out.append(name)
    return out


def habitat_page(bridge, profile, ptr: int, national: bool) -> tuple[str, list[int], int]:
    """(heading, species, cursor) of a habitat's page, such as ("Mountain POKéMON, PAGE 1/10", [74, 75, 76], 0). Pages
    with nothing seen on them are not counted (``DexScreen_PageNumberToRenderablePages``)."""
    data = bridge.read_range(ptr, DEX_PAGE_CURSOR + 1)
    category, page, last = data[DEX_CATEGORY], data[DEX_PAGE_NUM], data[DEX_LAST_PAGE]
    label = bridge.read32(profile.symbol("sDexCategoryNamePtrs") + 4 * category)
    name = gtext.decode(bridge.read_range(label, 32).split(bytes([gtext.EOS]))[0])
    pages = bridge.read32(profile.symbol("gDexCategories") + 8 * category)

    def shows(i: int) -> bool:          # DexScreen_IsPageUnlocked
        species, count = struct.unpack("<IB", bridge.read_range(pages + 8 * i, 5))
        for s in struct.unpack(f"<{count}H", bridge.read_range(species, 2 * count)):
            n = dex_number(bridge, profile, s)
            if (national or n <= KANTO_DEX_COUNT) and seen_caught(bridge, profile, n)[0]:
                return True
        return False

    shown = [i for i in range(last) if shows(i)]
    species = [s for s in struct.unpack_from("<4H", data, DEX_PAGE_SPECIES) if s != NO_SPECIES][:data[DEX_PAGE_COUNT]]
    return (f"{name}, PAGE {sum(i < page for i in shown) + 1}/{sum(i < last - 1 for i in shown) + 1}", species,
            data[DEX_PAGE_CURSOR])
