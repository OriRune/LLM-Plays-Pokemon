"""Names read from the loaded ROM (WP8.68).

The species, move, item, ability, type and nature names are the game's own text, so the public harness
reads them from the person's ROM (``harness/gen3/profiles/rom_names.py``) and ships no name tables. The
lab keeps the tables generated from pret (``firered_us_v10_data/names.py``) and checks here that the
ROM reader gives exactly them, entry by entry, so prompts do not change by a byte.
"""
from __future__ import annotations

import importlib.util

import pytest

from harness.gen3.profiles import FIRERED_US_V10 as P
from harness.gen3.profiles import profile_for
from harness.gen3.profiles.rom_names import (TABLE_KEYS, NameBook, NamesNotLoaded, display_case,
                                             read_tables)

LAB = "harness.gen3.profiles.firered_us_v10_data.names"
HAVE_LAB = importlib.util.find_spec(LAB) is not None


class ZeroRom:
    """A bridge whose memory reads all zeros: what a RAM-dump fixture gives for ROM addresses."""

    def read_range(self, address, length):
        return bytes(length)

    def read32(self, address):
        return 0x08000000


def test_display_case_keeps_the_generator_rule():
    assert display_case("POKé BALL") == "Poké Ball"
    assert display_case("DOUBLE-EDGE") == "Double-Edge"
    assert display_case("TM01") == "TM01" and display_case("HP UP") == "HP Up"
    assert display_case("S.S. TICKET") == "S.S. Ticket"
    assert display_case("PORYGON2") == "Porygon2" and display_case("?????") == "?????"


def test_a_book_with_no_rom_and_no_lab_copy_says_so():
    book = NameBook(P.symbols, fallback="harness.gen3.profiles.no_such_module")
    with pytest.raises(NamesNotLoaded, match="read from the ROM"):
        book.tables()
    view = book.view("species_names")
    with pytest.raises(NamesNotLoaded):
        view.get(4)
    assert book.view("species_names") is view


def test_tables_read_from_zeros_are_refused():
    with pytest.raises(ValueError, match="real ROM"):
        read_tables(ZeroRom(), P.symbols)
    book = NameBook(P.symbols, fallback=None)
    with pytest.raises(ValueError):
        book.try_load(ZeroRom())
    assert book.source is None


@pytest.mark.skipif(not HAVE_LAB, reason="lab copy of the name tables not present")
def test_a_failed_read_falls_back_to_the_lab_copy():
    book = NameBook(P.symbols, fallback=LAB)
    assert book.try_load(ZeroRom()) is False
    assert book.view("species_names")[4] == "Charmander" and book.source == "lab copy"


def test_a_bridge_that_cannot_read_memory_loads_nothing():
    book = NameBook(P.symbols, fallback=None)
    assert book.try_load(object()) is False and book.source is None


@pytest.mark.rom
@pytest.mark.skipif(not HAVE_LAB, reason="lab copy of the name tables not present")
def test_names_read_from_the_rom_equal_the_lab_copy_entry_by_entry(rom_path):
    from harness.emu.bridge import MgbaBridge
    lab = importlib.import_module(LAB)
    tables = read_tables(MgbaBridge(rom_path), P.symbols)
    for key in TABLE_KEYS:
        got, want = dict(getattr(tables, key)), getattr(lab, key.upper())
        assert got == want, (key, [(i, got.get(i), want.get(i)) for i in set(got) | set(want)
                                   if got.get(i) != want.get(i)][:5])


@pytest.mark.rom
def test_profile_for_reads_the_names_from_the_rom(rom_path):
    from harness.emu.bridge import MgbaBridge
    profile = profile_for(MgbaBridge(rom_path))
    assert profile is P and P.names.source == "rom"
    assert P.species_name(4) == "Charmander" and P.species_rom_names[4] == "CHARMANDER"
    assert P.species_name(412) == "Egg" and P.move_name(0) == "-"
    assert P.item_name(289) == "TM01 Focus Punch" and P.item_rom_names[289] == "TM01"
    assert P.type_name(13) == "Electric" and P.type_rom_names[13] == "ELECTR"
    assert P.nature_name(0) == "Hardy" and P.species_name(999).startswith("unknown species")
    assert len(P.species_names) == 413 and len(P.item_names) == 375
