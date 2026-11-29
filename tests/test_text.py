"""Gen 3 text decoding (WP2.5).

Unit tests run without the ROM. ``tests/fixtures/text/rom_strings.json`` holds byte strings
captured from the FireRed US v1.0 ROM together with the pret source text each one is
compiled from; the expected output is derived from that source text by
``source_to_expected`` below, never from the decoder. The ``rom`` tests re-read the same
addresses from the ROM and also check whole tables (species and move names) and every
text label of Pallet Town against pret's sources.
"""
from __future__ import annotations

import json
import random
import re
import unicodedata
from pathlib import Path

import pytest

from harness.gen3 import charmap_data as cm
from harness.gen3.text import EXT_CTRL_ARGS, decode, decode_pages, encode

ROOT = Path(__file__).resolve().parent.parent
PRET = ROOT / "vendor" / "pret"
SYM_FILE = PRET / "pokefirered-symbols" / "pokefirered.sym"
FIXTURE_FILE = Path(__file__).resolve().parent / "fixtures" / "text" / "rom_strings.json"

# Battle strings use the battle meaning of 0xFD <id>; the Japanese one uses the kana table.
BATTLE_LABELS = {"sText_PkmnGrewToLv", "sText_PlayerPanicked"}
JAPANESE_LABELS = {"gText_BirchInTrouble"}


# ---------------------------------------------------------------------------
# Expected text from pret source strings (independent of the decoder)
# ---------------------------------------------------------------------------

# {NAME} tokens that stay visible as placeholders in the decoded text.
_PLACEHOLDER = re.compile(r"^(PLAYER|RIVAL|KUN|STR_VAR_[123]|B_[A-Z0-9_]+)$")
# Tokens that print nothing: control codes with and without arguments, fonts, sound ids.
_SILENT = re.compile(
    r"^(COLOR|HIGHLIGHT|SHADOW|COLOR_HIGHLIGHT_SHADOW|PALETTE|FONT|RESET_FONT|PAUSE|PAUSE_UNTIL_PRESS|"
    r"WAIT_SE|PLAY_BGM|PLAY_SE|SHIFT_RIGHT|SHIFT_DOWN|FILL_WINDOW|PAUSE_MUSIC|RESUME_MUSIC|CLEAR|"
    r"SKIP|CLEAR_TO|MIN_LETTER_SPACING|FONT_[A-Z_0-9]+|MUS_[A-Z0-9_]+|SE_[A-Z0-9_]+)$"
)
_TOKEN = re.compile(r"\\[nlp]|\{[^}]*\}|.", re.S)


def source_to_expected(src: str) -> str:
    """Turn a pret ``.string`` / ``_()`` literal into the text a correct decode shows."""
    pages, buf = [], []
    for tok in _TOKEN.findall(src):
        if tok in ("\\n", "\\l"):
            buf.append("\n")
        elif tok == "\\p":
            pages.append("".join(buf))
            buf = []
        elif tok.startswith("{"):
            body = tok[1:-1].strip()
            name = body.split()[0] if body else ""
            if name.endswith("_BUTTON"):      # before the B_* placeholders: B_BUTTON is a keypad icon
                buf.append("[%s]" % name[: -len("_BUTTON")])
            elif _PLACEHOLDER.match(name):
                buf.append("{%s}" % name)
            elif _SILENT.match(name):
                continue
            elif name == "NO":
                buf.append("No")
            elif name.startswith("DPAD_"):
                buf.append("[%s]" % name)
            elif name == "ESCAPE":
                buf.append("Â")   # FC 0C 03: the literal glyph 0x03, which is Â in the Latin table
            else:
                raise AssertionError("test helper does not know source token %r" % tok)
        else:
            buf.append(tok)
    last = "".join(buf)
    if last or not pages:
        pages.append(last)
    return "\n\n".join(pages)


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def _fixtures():
    return json.loads(FIXTURE_FILE.read_text(encoding="utf-8"))


def _decode_fixture(entry) -> str:
    return decode(bytes.fromhex(entry["bytes"]), battle=entry["label"] in BATTLE_LABELS,
                  japanese=entry["label"] in JAPANESE_LABELS)


# ---------------------------------------------------------------------------
# Unit tests (no ROM)
# ---------------------------------------------------------------------------

def test_basic_names_round_trip():
    for name in ("BULBASAUR", "FARFETCH'D", "MR. MIME", "NIDORAN♂", "NIDORAN♀", "POKéMON", "Ash Ketchum 123"):
        raw = encode(name)
        assert raw[-1] == 0xFF
        assert decode(raw) == name
    assert encode("RED") == bytes([0xCC, 0xBF, 0xBE, 0xFF])
    assert encode("RED", terminate=False) == bytes([0xCC, 0xBF, 0xBE])


def test_decode_stops_at_terminator_or_end():
    assert decode(bytes([0xCC, 0xBF, 0xBE, 0xFF, 0xBB])) == "RED"
    assert decode(bytes([0xCC, 0xBF, 0xBE])) == "RED"
    assert decode(b"") == ""
    assert decode(b"\xff") == ""
    assert decode(bytearray([0xBB, 0xFF])) == "A"


def test_encode_rejects_what_it_cannot_encode():
    with pytest.raises(ValueError):
        encode("日本")
    with pytest.raises(ValueError):
        encode("$")   # the terminator's source spelling is not a character


def test_every_latin_char_round_trips():
    for byte, char in cm.CHARS.items():
        assert encode(char, terminate=False) == bytes([byte]), (byte, char)
    assert encode("’", terminate=False) == b"\xb4"   # typographic alias still encodes


def test_line_structure():
    # FE new line, FA scroll (text continues on the next line), FB new page.
    data = bytes([0xBB, 0xFE, 0xBC, 0xFA, 0xBD, 0xFB, 0xBE, 0xFE, 0xBF, 0xFF])
    assert decode(data) == "A\nB\nC\n\nD\nE"
    assert decode_pages(data) == ["A\nB\nC", "D\nE"]
    # A page break at the very end does not add an empty box; consecutive ones do.
    assert decode_pages(bytes([0xBB, 0xFB, 0xFF])) == ["A"]
    assert decode_pages(bytes([0xBB, 0xFB, 0xFB, 0xBC, 0xFF])) == ["A", "", "B"]
    assert decode_pages(b"") == [""]


# Argument bytes after FC <code>, read by hand from RenderText in vendor/pret/pokefirered/src/text.c
# (the cases of the switch on the extended control code). EXT_CTRL_ARGS is generated from a different
# function (the width measurer), so agreement between the two is itself a check.
PRINTER_ARGS = {
    0x01: 1, 0x02: 1, 0x03: 1,        # COLOR HIGHLIGHT SHADOW: one byte each
    0x04: 3,                           # COLOR_HIGHLIGHT_SHADOW: fg, bg, shadow
    0x05: 1,                           # PALETTE: skips one byte
    0x06: 1,                           # FONT: font id
    0x07: 0,                           # RESET_FONT
    0x08: 1,                           # PAUSE: frame count
    0x09: 0, 0x0A: 0,                  # PAUSE_UNTIL_PRESS, WAIT_SE
    0x0B: 2, 0x10: 2,                  # PLAY_BGM, PLAY_SE: 16-bit id
    0x0C: 1,                           # ESCAPE
    0x0D: 1, 0x0E: 1,                  # SHIFT_RIGHT, SHIFT_DOWN
    0x0F: 0,                           # FILL_WINDOW
    0x11: 1, 0x12: 1, 0x13: 1,         # CLEAR, SKIP, CLEAR_TO
    0x14: 1,                           # MIN_LETTER_SPACING
    0x15: 0, 0x16: 0,                  # JPN, ENG
    0x17: 0, 0x18: 0,                  # PAUSE_MUSIC, RESUME_MUSIC
}


def test_generated_arg_lengths_match_the_printer():
    codes = {c for c in cm.EXT_CTRL if c != 0x00}   # 0x00 is NAME_END, not in the printer's switch
    assert set(PRINTER_ARGS) == codes
    assert {c: EXT_CTRL_ARGS[c] for c in codes} == PRINTER_ARGS
    assert 0x00 not in EXT_CTRL_ARGS   # NAME_END takes no arguments and is handled apart


@pytest.mark.parametrize("code", sorted(PRINTER_ARGS))
def test_control_code_consumes_exactly_its_arguments(code):
    argc = PRINTER_ARGS[code]
    # Arguments that would each do damage if read as text: terminator, newline, page break.
    args = bytes([0xFF, 0xFE, 0xFB][:argc])
    if code == 0x0C:
        args = bytes([0xBB])   # ESCAPE's argument is a literal glyph ('A'); covered separately below
    tail = bytes([0xFC, 0x16]) if code == 0x15 else b""   # JPN switches tables: switch back
    raw = bytes([0xBB, 0xFC, code]) + args + tail + bytes([0xBC, 0xFF])
    if code == 0x0C:
        assert decode(raw) == "AAB"
    else:
        assert decode(raw) == "AB", "FC %02X desynchronised the stream" % code
        assert decode_pages(raw) == ["AB"]
    # With the code at the very end of the buffer and no terminator.
    assert decode(raw[:-1]) == decode(raw)


def test_codes_with_arguments_are_not_mistaken_for_structure():
    # PAUSE 0xFE and PAUSE 0xFB (PewterCity_Gym_Text_BrockDefeat has PAUSE 0xFE).
    assert decode_pages(bytes([0xBB, 0xFC, 0x08, 0xFE, 0xFC, 0x08, 0xFB, 0xBC, 0xFF])) == ["AB"]
    # PLAY_SE low and high byte, including a high byte that looks like a page break.
    assert decode(bytes([0xBB, 0xFC, 0x10, 0xFB, 0xFE, 0xBC, 0xFF])) == "AB"
    assert decode(bytes([0xBB, 0xFC, 0x0B, 0x01, 0x01, 0xBC, 0xFF])) == "AB"


def test_show_codes_markers():
    raw = bytes([0xFC, 0x04, 0x0D, 0x0E, 0x0F, 0xBB, 0xFC, 0x07, 0xFC, 0x10, 0x11, 0x00, 0xFF])
    assert decode(raw, show_codes=True) == "{COLOR_HIGHLIGHT_SHADOW 0D 0E 0F}A{RESET_FONT}{PLAY_SE 11 00}"
    assert decode(raw) == "A"


def test_truncated_and_unknown_codes_are_visible():
    assert decode(bytes([0xBB, 0xFC])) == "A[?FC]"
    assert decode(bytes([0xBB, 0xFC, 0x04, 0x01, 0x02])) == "A[?FC 04 01 02]"
    assert decode(bytes([0xFC, 0x7F, 0xBB, 0xFF])) == "[?FC 7F]A"
    assert decode(bytes([0xFD])) == "[?FD]"
    assert decode(bytes([0xFD, 0x63, 0xBB])) == "[?FD 63]A"
    assert decode(bytes([0xF8, 0x7F])) == "[?F8 7F]"
    assert decode(bytes([0xF9, 0x7F])) == "[?F9 7F]"


def test_name_end_prints_nothing():
    assert decode(bytes([0xBB, 0xFC, 0x00, 0xBC, 0xFF])) == "AB"


def test_placeholders_and_mapping():
    raw = bytes([0xFD, 0x01, 0xB4, 0xE7, 0x00, 0xFD, 0x06, 0x00, 0xFD, 0x02, 0xFF])
    assert decode(raw) == "{PLAYER}'s {RIVAL} {STR_VAR_1}"
    got = decode(raw, mapping={"PLAYER": "RED", "RIVAL": encode("BLUE", terminate=False)})
    assert got == "RED's BLUE {STR_VAR_1}"
    assert decode(bytes([0xFD, 0x05, 0xFD, 0x00, 0xFF])) == "{KUN}{UNKNOWN_STR}"
    # In battle strings the same ids name different things.
    assert decode(bytes([0xFD, 0x00, 0xFD, 0x23, 0xFD, 0x30, 0xFF]), battle=True) == "{B_BUFF1}{B_PLAYER_NAME}{B_BUFF3}"
    assert decode(bytes([0xFD, 0x00, 0xFF]), battle=True, mapping={"B_BUFF1": "PIDGEY"}) == "PIDGEY"
    # F7 <id>: dynamic placeholder
    assert decode(bytes([0xF7, 0x03, 0xFF])) == "{DYNAMIC_3}"
    assert decode(bytes([0xF7, 0x03, 0xFF]), mapping={"DYNAMIC_3": "X"}) == "X"
    # Placeholder arguments are consumed even if they look like structure bytes.
    assert decode_pages(bytes([0xFD, 0xFE, 0xBB, 0xFF])) == ["[?FD FE]A"]


def test_special_glyphs():
    assert decode(bytes([0xB5, 0xB6])) == "♂♀"
    assert decode(bytes([0x1B])) == "é"
    assert decode(bytes([0xB7, 0xA3, 0xA1, 0xA1])) == "¥200"
    assert decode(bytes([0x34, 0xA2, 0xA6])) == "[Lv]15"
    assert decode(bytes([0x53, 0x54])) == "[PK][MN]"
    assert decode(bytes([0x53])) == "[PK]"
    assert decode(bytes([0x54])) == "[MN]"
    assert decode(bytes([0x55, 0x56, 0x57, 0x58, 0x59])) == "POKéBLOCK"
    assert decode(bytes([0x79, 0x7A, 0x7B, 0x7C])) == "↑↓←→"
    assert decode(bytes([0xB0, 0xB1, 0xB2, 0xB4])) == "…“”'"
    assert decode(bytes([0xEF])) == "▶"
    assert decode(bytes([0xF1, 0xF2, 0xF3, 0xF4, 0xF5, 0xF6])) == "ÄÖÜäöü"
    assert decode(bytes([0x2C, 0x84, 0xA0])) == "[er][e][re]"
    assert decode(bytes([0xFC, 0x0C, 0xFB])) == "+"   # TALL_PLUS
    assert decode(bytes([0xF8, 0x00, 0xF8, 0x04, 0xF8, 0x0A])) == "[A][START][DPAD_UPDOWN]"
    assert decode(bytes([0xF9, 0x00, 0xF9, 0x05, 0xF9, 0x0A, 0xF9, 0xE7])) == "↑[Lv]①[EMOJI_HEART]"


def test_unknown_bytes_render_as_hex_never_raise_never_drop():
    assert decode(bytes([0xBB, 0x78, 0xBC, 0xFF])) == "A[?78]B"
    assert decode(bytes([0x2F])) == "[?2F]"
    assert decode(bytes([0xFA, 0xFF])) == "\n"


def test_no_private_use_characters_and_never_raises():
    rng = random.Random(1234)
    for byte in range(256):
        out = decode(bytes([byte]))
        assert isinstance(out, str)
    for _ in range(2000):
        raw = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 40)))
        for kwargs in ({}, {"battle": True}, {"japanese": True}, {"show_codes": True}):
            out = decode(raw, **kwargs)
            assert not any(0xE000 <= ord(c) <= 0xF8FF for c in out)
    for table in (cm.CHARS, cm.JP_CHARS):
        for char in table.values():
            assert not any(0xE000 <= ord(c) <= 0xF8FF for c in char)


def test_japanese_does_not_break_decoding():
    # Kana bytes read through the Latin table give whatever those bytes mean there (this ROM is
    # the US release); nothing raises and nothing is dropped.
    kana = bytes([0x01, 0x02, 0x03, 0x51, 0x52, 0xFF])
    assert decode(kana) == "ÀÁÂ¿¡"
    assert decode(kana, japanese=True) == "あいうアイ"
    assert decode(bytes([0x53, 0x54, 0xFF]), japanese=True) == "ウエ"
    # Bytes with no kana mapping stay visible in Japanese mode too.
    assert decode(bytes([0xBB, 0xFF]), japanese=True) == "[?BB]"
    # FC 15 switches to the Japanese table, FC 16 back, inside one string (text.c: textPrinter->japanese).
    mixed = bytes([0xBB, 0xFC, 0x15, 0x01, 0xFC, 0x16, 0xBC, 0xFF])
    assert decode(mixed) == "AあB"


def test_fixture_strings_decode_to_their_pret_source_text():
    entries = _fixtures()
    assert len(entries) >= 15
    for entry in entries:
        got = _decode_fixture(entry)
        want = source_to_expected(entry["source"])
        if entry["label"] in JAPANESE_LABELS:
            got, want = _norm(got), _norm(want)
        assert got == want, entry["label"]


def test_literal_expectations_from_pret():
    by_label = {e["label"]: e for e in _fixtures()}

    def dec(label, **kw):
        return decode(bytes.fromhex(by_label[label]["bytes"]), **kw)

    assert dec("PalletTown_Text_OakDontGoOut") == "OAK: Hey! Wait!\nDon't go out!"
    assert dec("PalletTown_Text_OakGrassUnsafeNeedMon") == (
        "OAK: It's unsafe!\nWild POKéMON live in tall grass!\n\n"
        "You need your own POKéMON for\nyour protection.\n\n"
        "I know!\nHere, come with me!")
    assert decode_pages(bytes.fromhex(by_label["PalletTown_Text_OakGrassUnsafeNeedMon"]["bytes"]))[0] == (
        "OAK: It's unsafe!\nWild POKéMON live in tall grass!")
    assert dec("PalletTown_Text_PlayersHouse") == "{PLAYER}'s house"
    assert dec("PalletTown_Text_PlayersHouse", mapping={"PLAYER": "RED"}) == "RED's house"
    assert dec("PalletTown_Text_RivalsHouse") == "{RIVAL}'s house"
    assert dec("sText_PkmnGrewToLv", battle=True) == "{B_BUFF1} grew to\nLV. {B_BUFF2}!"
    assert dec("sText_PkmnGrewToLv", battle=True, mapping={"B_BUFF1": "PIDGEY", "B_BUFF2": "6"}) == "PIDGEY grew to\nLV. 6!"
    assert dec("gText_FreshWater_200") == "FRESH WATER¥200"
    assert dec("gText_BattleMenu") == "FIGHTBAG\nPOKéMONRUN"
    assert dec("gText_UPDOWNPick_ABUTTONNext_BBUTTONBack") == "[DPAD_UPDOWN]PICK [A]NEXT [B]CANCEL"
    # the pause arguments of the gym leader's defeat text: PAUSE 0xFE, PAUSE 0x56
    raw = bytes.fromhex(by_label["PewterCity_Gym_Text_BrockDefeat"]["bytes"])
    assert b"\xfc\x08\xfe\xfc\x08\x56" in raw
    pages = decode_pages(raw)
    assert pages[0] == "I took you for granted, and so\nI lost."
    assert pages[2] == "{PLAYER} received the BOULDERBADGE\nfrom BROCK!"
    assert pages[1] == ("As proof of your victory, I confer\non you this…the official POKéMON\n"
                        "LEAGUE BOULDERBADGE.")
    assert len(pages) == 6   # six boxes: the source has five \p plus the final box


# ---------------------------------------------------------------------------
# ROM cross-checks
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _symbols() -> dict[str, list[int]]:
    syms: dict[str, list[int]] = {}
    for line in SYM_FILE.read_text().splitlines():
        parts = line.split()
        if len(parts) == 4:
            syms.setdefault(parts[3], []).append(int(parts[0], 16))
    return syms


GSPECIESNAMES = 0x08245EE0   # gSpeciesNames, entry width POKEMON_NAME_LENGTH + 1 = 11
GMOVENAMES = 0x08247094      # gMoveNames, entry width MOVE_NAME_LENGTH + 1 = 13


def _constants(path: Path, prefix: str) -> dict[str, int]:
    out = {}
    for m in re.finditer(r"^#define\s+(%s_[A-Z0-9_]+)\s+(\d+)\s*$" % prefix, path.read_text(), re.M):
        out[m.group(1)] = int(m.group(2))
    return out


def _name_table(path: Path, constants: dict[str, int]) -> dict[int, str]:
    table = {}
    for m in re.finditer(r"^\s*\[([A-Z0-9_]+)\]\s*=\s*_\(\"(.*)\"\),", path.read_text(), re.M):
        if m.group(1) in constants:
            table[constants[m.group(1)]] = m.group(2)
    return table


@pytest.mark.rom
def test_rom_known_names(bridge):
    cases = [(1, "BULBASAUR"), (4, "CHARMANDER"), (7, "SQUIRTLE"), (25, "PIKACHU"), (29, "NIDORAN♀"),
             (32, "NIDORAN♂"), (83, "FARFETCH'D"), (122, "MR. MIME"), (151, "MEW")]
    for index, name in cases:
        raw = bridge.read_range(GSPECIESNAMES + 11 * index, 11)
        assert decode(raw) == name, (index, raw.hex())
    assert decode(bridge.read_range(GMOVENAMES + 13 * 1, 13)) == "POUND"


@pytest.mark.rom
def test_rom_symbol_addresses_match_hard_coded(bridge):
    syms = _symbols()
    assert syms["gSpeciesNames"] == [GSPECIESNAMES]
    assert syms["gMoveNames"] == [GMOVENAMES]


@pytest.mark.rom
def test_rom_all_species_names_match_pret_source(bridge):
    consts = _constants(PRET / "pokefirered" / "include" / "constants" / "species.h", "SPECIES")
    table = _name_table(PRET / "pokefirered" / "src" / "data" / "text" / "species_names.h", consts)
    assert len(table) >= 400
    block = bridge.read_range(GSPECIESNAMES, 412 * 11)
    for index, want in table.items():
        got = decode(block[index * 11:(index + 1) * 11])
        assert got == want, (index, want, got)


@pytest.mark.rom
def test_rom_all_move_names_match_pret_source(bridge):
    consts = _constants(PRET / "pokefirered" / "include" / "constants" / "moves.h", "MOVE")
    table = _name_table(PRET / "pokefirered" / "src" / "data" / "text" / "move_names.h", consts)
    assert len(table) >= 350
    block = bridge.read_range(GMOVENAMES, 355 * 13)
    for index, want in table.items():
        got = decode(block[index * 13:(index + 1) * 13])
        if index == 0:
            want = "-"     # source is _("-$$$$$$"): '$' is the terminator character
        assert got == want, (index, want, got)


@pytest.mark.rom
def test_rom_fixture_strings_are_the_rom_strings(bridge):
    for entry in _fixtures():
        raw = bytes.fromhex(entry["bytes"])
        rom = bridge.read_range(entry["address"], len(raw))
        assert rom == raw, entry["label"]
        got = _decode_fixture({**entry, "bytes": rom.hex()})
        want = source_to_expected(entry["source"])
        if entry["label"] in JAPANESE_LABELS:
            got, want = _norm(got), _norm(want)
        assert got == want, entry["label"]


@pytest.mark.rom
def test_rom_every_pallet_town_text_matches_its_source(bridge):
    syms = _symbols()
    lines = (PRET / "pokefirered" / "data" / "maps" / "PalletTown" / "text.inc").read_text().splitlines()
    checked = 0
    i = 0
    while i < len(lines):
        m = re.match(r"^(\w+)::$", lines[i])
        i += 1
        if not m:
            continue
        label, parts = m.group(1), []
        while i < len(lines) and lines[i].strip().startswith(".string"):
            parts.append(re.match(r'\s*\.string "(.*)"\s*$', lines[i]).group(1))
            i += 1
        src = "".join(parts)
        assert src.endswith("$"), label
        want = source_to_expected(src[:-1])
        raw = bridge.read_range(syms[label][0], 400)
        assert decode(raw) == want, label
        checked += 1
    assert checked >= 12


@pytest.mark.rom
def test_rom_script_placeholders_survive_and_substitute(bridge):
    addr = _symbols()["PalletTown_Text_OakLetMeSeePokedex"][0]
    raw = bridge.read_range(addr, 300)
    assert decode(raw).startswith("OAK: Ah, {PLAYER}!\nYou're back, are you?")
    assert decode(raw, mapping={"PLAYER": "RED"}).startswith("OAK: Ah, RED!\n")
