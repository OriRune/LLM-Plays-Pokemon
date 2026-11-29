"""WP8.6: party icons read from the ROM and the team shown in the watch window.

Without the ROM: the icon decoder on made-up tiles, the species-to-icon rule, and the team
tracker on made-up facts. With the ROM (marked ``rom``): the real icons (colours checked, not
stored anywhere), and the team of real states, with statuses and a fainted member made by
patching the plain fields of the party in RAM (a state with a poisoned or fainted Pokémon does
not exist in the repository; the status and HP words are not encrypted, so patching them is
exactly what the game would hold).
"""
from __future__ import annotations

import io
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from harness.core.interfaces import TeamMember
from harness.gen3 import icons
from harness.gen3.facts import read_facts
from harness.gen3.party import Battler, PartyMon, POKEMON_SIZE
from harness.gen3.profiles import FIRERED_US_V10 as PROFILE
from harness.gen3.team import TeamTracker, member_of, opponent_of

ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"

# --------------------------------------------------------------------------------------
# Without the ROM
# --------------------------------------------------------------------------------------


def test_colours_are_expanded_from_15_bit_bgr():
    assert icons.color_rgb(0x0000) == (0, 0, 0)
    assert icons.color_rgb(0x7FFF) == (255, 255, 255)
    assert icons.color_rgb(0x001F) == (255, 0, 0)       # red is the low five bits
    assert icons.color_rgb(0x03E0) == (0, 255, 0)
    assert icons.color_rgb(0x7C00) == (0, 0, 255)


def test_a_frame_is_32_by_32_tiles_in_order_with_colour_0_clear():
    tiles = bytearray(icons.FRAME_BYTES)
    tiles[0] = 0x21          # tile 0, row 0: left pixel colour 1, right pixel colour 2
    tiles[32 * 5 + 4] = 0x03  # tile 5 (second row of tiles, second column), pixel row 1, x 0 and 1
    palette = [0x7FFF, 0x001F, 0x03E0, 0x7C00] + [0] * 12
    image = icons.decode_frame(bytes(tiles), palette)
    assert image.size == (32, 32) and image.mode == "RGBA"
    assert image.getpixel((0, 0)) == (255, 0, 0, 255) and image.getpixel((1, 0)) == (0, 255, 0, 255)
    assert image.getpixel((8 + 0, 8 + 1)) == (0, 0, 255, 255)   # colour 3, low nibble is the left pixel
    assert image.getpixel((8 + 1, 8 + 1))[3] == 0                # colour 0: transparent, whatever the palette says
    assert image.getpixel((31, 31))[3] == 0
    with pytest.raises(ValueError):
        icons.decode_frame(b"\0" * 10, palette)


def test_the_icon_index_follows_the_game_rule():
    assert icons.icon_index(4) == 4 and icons.icon_index(25, 0x12345678) == 25
    assert icons.icon_index(25, is_egg=True) == icons.SPECIES_EGG == 412
    assert icons.icon_index(413) == 0 and icons.icon_index(0) == 0          # nothing real: the question mark
    assert icons.icon_index(icons.SPECIES_UNOWN, 0) == icons.SPECIES_UNOWN   # no personality: the plain A
    # the four low 2-bit groups of each personality byte, as 0b01_01_00_01 = 81, modulo 28 (pret GetUnownLetterByPersonality)
    personality = 0b01 << 24 | 0b01 << 16 | 0b00 << 8 | 0b01
    assert icons.icon_index(icons.SPECIES_UNOWN, personality) == 413 + (81 % 28) - 1


class FakeBridge:
    """A ROM with an icon table of two entries, for the PNG path."""

    def __init__(self):
        self.mem = {}
        table = PROFILE.symbol("gMonIconTable")
        self.mem[table + 4 * 1] = struct.pack("<I", 0x08900000)
        self.mem[table + 4 * 2] = struct.pack("<I", 0x00001234)        # not into the ROM
        self.mem[PROFILE.symbol("gMonIconPaletteIndices") + 1] = bytes([2])
        palette = struct.pack("<16H", *([0x7FFF, 0x001F] + [0] * 14))
        self.mem[PROFILE.symbol("gMonIconPalettes") + 64] = palette
        self.mem[0x08900000] = bytes([0x11]) * icons.FRAME_BYTES

    def read32(self, address):
        return struct.unpack("<I", self.read_range(address, 4))[0]

    def read8(self, address):
        return self.read_range(address, 1)[0]

    def read_range(self, address, length):
        for start, data in self.mem.items():
            if start <= address and address + length <= start + len(data):
                return data[address - start:address - start + length]
        return bytes(length)


def test_read_icon_makes_a_small_rgba_png_and_refuses_what_is_not_in_the_rom():
    bridge = FakeBridge()
    png = icons.read_icon(bridge, PROFILE, 1)
    image = Image.open(io.BytesIO(png))
    assert image.size == (32, 32) and image.mode == "RGBA" and image.getpixel((5, 5)) == (255, 0, 0, 255)
    assert icons.read_icon(bridge, PROFILE, 2) is None           # a pointer outside the ROM
    assert icons.read_icon(bridge, PROFILE, icons.ICON_COUNT) is None and icons.read_icon(bridge, PROFILE, -1) is None
    cache = icons.IconCache(bridge, PROFILE)
    assert cache.get("1") == png and cache.get("nope") is None and cache.get("2") is None


def mon(slot=0, **over):
    fields = dict(slot=slot, state="ok", checksum_valid=True, personality=7, ot_id=1, level=12, hp=30, max_hp=36, status=0,
                  status_names=(), sleep_turns=None, stats={}, species_id=4, species="Charmander", nickname="CHARMANDER",
                  is_egg=False)
    fields.update(over)
    return PartyMon(**fields)


def facts_of(*party, battle=None):
    return SimpleNamespace(party=tuple(party), battle=battle)


def test_a_party_pokemon_becomes_a_team_member():
    m = member_of(mon(status_names=("poison",), hp=0))
    assert m == TeamMember("Charmander", 12, 0, 36, ("poison",), True, "4")
    assert member_of(mon(nickname="Sparky")).name == "Sparky"         # a nickname that is not the species name
    egg = member_of(mon(species_id=19, species="Rattata", is_egg=True))
    assert egg.name == "Egg" and egg.icon_key == "412" and egg.hp_max == 0 and not egg.fainted
    assert member_of(mon(state="empty")) is None and member_of(mon(state="bad_checksum")) is None


def test_a_torn_slot_keeps_the_last_clean_value_and_a_gone_slot_goes():
    tracker = TeamTracker()
    first, _ = tracker.update(facts_of(mon(0), mon(1, species_id=19, species="Rattata", nickname="RATTATA", hp=5)))
    assert [m.name for m in first] == ["Charmander", "Rattata"]
    torn, _ = tracker.update(facts_of(mon(0, hp=20), mon(1, state="bad_checksum", species_id=None, species=None, nickname=None)))
    assert [(m.name, m.hp) for m in torn] == [("Charmander", 20), ("Rattata", 5)]       # slot 1 as it last read cleanly
    fewer, _ = tracker.update(facts_of(mon(0)))
    assert len(fewer) == 1
    again, _ = tracker.update(facts_of(mon(0), mon(1, state="bad_checksum", species_id=None)))
    assert len(again) == 1                                                               # nothing remembered for a slot that went
    never, _ = TeamTracker().update(facts_of(mon(0, state="bad_checksum", species_id=None)))
    assert never == ()                                                                   # and nothing is invented


def battler(**over):
    fields = dict(battler=1, position=1, side="opponent", party_slot=0, absent=False, species_id=19, species="Rattata", nickname="RATTATA",
                  level=3, hp=6, max_hp=10, hp_percent=60, status=0, status_names=("burn",), sleep_turns=None, status2=0, stats={},
                  stat_stages={}, types=(), type_ids=(0, 0), moves=(), ability_id=0, ability="", ability_slot=0, held_item_id=0,
                  held_item=None, experience=0, friendship=0, pp_bonuses=0, personality=9, ot_id=0, is_egg=False)
    fields.update(over)
    return Battler(**fields)


def test_the_opposing_side_comes_only_from_a_battle_that_checks_out():
    tracker = TeamTracker()
    battle = SimpleNamespace(opponents=(battler(), battler(absent=True, species="Pidgey")))
    team, opposing = tracker.update(facts_of(mon(0), battle=battle))
    assert opposing == (TeamMember("Rattata", 3, 6, 10, ("burn",), False, "19"),) and opponent_of(battler(hp=0)).fainted
    assert tracker.update(facts_of(mon(0), battle=None))[1] == ()    # facts.battle is None when the data is stale


# --------------------------------------------------------------------------------------
# With the ROM
# --------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def png_pixels(png):
    image = Image.open(io.BytesIO(png)).convert("RGBA")
    pixels = [image.getpixel((x, y)) for y in range(image.height) for x in range(image.width)]
    return [p for p in pixels if p[3] == 255]


def mostly(png, test):
    pixels = png_pixels(png)
    return sum(1 for r, g, b, _ in pixels if test(r, g, b)) / max(1, len(pixels))


@pytest.mark.rom
def test_the_real_icons_are_small_transparent_and_coloured_like_their_pokemon(bridge):
    assert PROFILE.symbol("gMonIconTable") == 0x083D37A0 and PROFILE.symbol("gMonIconPalettes") == 0x083D3740
    got = {s: icons.read_icon(bridge, PROFILE, icons.icon_index(s)) for s in (1, 4, 7, 16, 19, 25, 150, 412)}
    assert all(got.values())
    for png in got.values():
        image = Image.open(io.BytesIO(png))
        assert image.size == (32, 32) and image.mode == "RGBA"
        assert image.getpixel((0, 0))[3] == 0 and 100 < len(png_pixels(png)) < 900     # a sprite on a clear background
    assert len(set(got.values())) == len(got)                                          # all different
    assert mostly(got[4], lambda r, g, b: r > 180 and g < 170 and b < 90) > 0.3        # Charmander: orange
    assert mostly(got[1], lambda r, g, b: g > r and g > b) > 0.3                       # Bulbasaur: green
    assert mostly(got[7], lambda r, g, b: b > r) > 0.3                                 # Squirtle: blue
    assert mostly(got[25], lambda r, g, b: r > 200 and g > 170 and b < 120) > 0.3      # Pikachu: yellow
    assert mostly(got[412], lambda r, g, b: g > 150 and b > 100) > 0.2                 # the egg: pale green
    assert icons.read_icon(bridge, PROFILE, icons.ICON_COUNT) is None


@pytest.mark.rom
def test_icons_read_nothing_from_the_emulator_but_the_rom(bridge):
    bridge.load_state(STATES / "s4_lab_after_rival.state")
    frames, ram = bridge.frame_count(), bridge.read_range(0x02000000, 0x40000)
    for s in range(1, 413):
        icons.read_icon(bridge, PROFILE, s)
    assert bridge.frame_count() == frames and bridge.read_range(0x02000000, 0x40000) == ram


@pytest.mark.rom
def test_every_icon_of_the_table_decodes(bridge):
    bad = [i for i in range(icons.ICON_COUNT) if icons.read_icon(bridge, PROFILE, i) is None]
    assert bad == []


def adapter_at(bridge, state):
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(bridge)
    bridge.load_state(STATES / state)
    return adapter


@pytest.mark.rom
def test_the_team_of_a_real_state_matches_the_party_and_has_no_foe(bridge):
    adapter = adapter_at(bridge, "s4_lab_after_rival.state")
    team, opposing = adapter.team_now()
    f = read_facts(bridge, PROFILE)
    assert len(team) == len(f.party) == 1 and opposing == ()
    m, p = team[0], f.party[0]
    assert (m.name, m.level, m.hp, m.hp_max) == ("Charmander", p.level, p.hp, p.max_hp) and not m.fainted and m.status == ()
    assert adapter.icon(m.icon_key) and adapter.icon("nope") is None and adapter.icon("9999") is None


@pytest.mark.rom
def test_stale_battle_data_never_becomes_a_foe(bridge):
    # after the rival battle gBattleMons still holds the fight; outside a battle it must not show
    adapter = adapter_at(bridge, "s4_lab_after_rival.state")
    assert read_facts(bridge, PROFILE).mode == "overworld" and adapter.team_now()[1] == ()


@pytest.mark.rom
def test_the_foe_of_a_real_wild_battle(bridge):
    adapter = adapter_at(bridge, "fx_wild_battle_menu.state")
    team, opposing = adapter.team_now()
    f = read_facts(bridge, PROFILE)
    assert f.mode == "battle" and len(opposing) == 1
    foe, b = opposing[0], f.battle.opponents[0]
    assert (foe.name, foe.level, foe.hp, foe.hp_max) == (b.species, b.level, b.hp, b.max_hp) and not foe.fainted
    assert adapter.icon(foe.icon_key) is not None and team[0].name == "Charmander"


class Patched:
    """A bridge that returns patched bytes for some addresses (the emulator cannot be put in these conditions)."""

    def __init__(self, bridge, patches):
        self._bridge, self._patches = bridge, patches

    def __getattr__(self, name):
        return getattr(self._bridge, name)

    def read_range(self, address, length):
        data = bytearray(self._bridge.read_range(address, length))
        for start, new in self._patches:
            lo, hi = max(address, start), min(address + length, start + len(new))
            if lo < hi:
                data[lo - address:hi - address] = new[lo - start:hi - start]
        return bytes(data)

    def read8(self, address):
        return self.read_range(address, 1)[0]

    def read16(self, address):
        return int.from_bytes(self.read_range(address, 2), "little")

    def read32(self, address):
        return int.from_bytes(self.read_range(address, 4), "little")


@pytest.mark.rom
@pytest.mark.parametrize("word, names", [(0x08, ("poison",)), (0x10, ("burn",)), (0x20, ("freeze",)), (0x40, ("paralysis",)),
                                         (0x03, ("sleep",)), (0x80, ("bad poison",))])
def test_each_status_condition_reaches_the_team(bridge, word, names):
    bridge.load_state(STATES / "s4_lab_after_rival.state")
    patched = Patched(bridge, [(PROFILE.symbol("gPlayerParty") + 0x50, struct.pack("<I", word))])
    team, _ = TeamTracker().update(read_facts(patched, PROFILE))
    assert team[0].status == names and not team[0].fainted


@pytest.mark.rom
def test_a_fainted_member_and_a_second_slot_made_in_ram(bridge):
    bridge.load_state(STATES / "s4_lab_after_rival.state")
    base = PROFILE.symbol("gPlayerParty")
    clean = bytes(bridge.read_range(base, POKEMON_SIZE))
    # a second Pokémon: a copy of the first in slot 2 (the checksum covers the encrypted part only, and it is the same bytes)
    patches = [(base + 0x56, struct.pack("<H", 0)), (base + POKEMON_SIZE, clean), (PROFILE.symbol("gPlayerPartyCount"), bytes([2]))]
    patched = Patched(bridge, patches)
    team, _ = TeamTracker().update(read_facts(patched, PROFILE))
    assert len(team) == 2 and team[0].fainted and team[0].hp == 0 and not team[1].fainted and team[1].hp > 0
    assert team[0].name == team[1].name == "Charmander"


@pytest.mark.rom
def test_a_torn_slot_in_a_real_state_keeps_the_last_reading(bridge):
    bridge.load_state(STATES / "s4_lab_after_rival.state")
    tracker = TeamTracker()
    clean, _ = tracker.update(read_facts(bridge, PROFILE))
    torn = Patched(bridge, [(PROFILE.symbol("gPlayerParty") + 0x1C, bytes([0x34, 0x12]))])
    held, _ = tracker.update(read_facts(torn, PROFILE))
    assert held == clean
    cold, _ = TeamTracker().update(read_facts(torn, PROFILE))
    assert cold == ()
