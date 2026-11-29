#!/usr/bin/env python3
"""Generate the Gen 3 character-map tables from pret's charmap.txt.

Run from the project root:

    python3 tools/gen_charmap.py \\
        --pret-dir vendor/pret/pokefirered \\
        --out harness/gen3/charmap_data.py

It reads three files from the pret checkout:

* charmap.txt: the byte for every character, glyph name, control code, placeholder,
  font, colour, sound and button constant. Every line must parse, or the script stops
  and writes nothing.
* include/characters.h: the EXT_CTRL_CODE_* values. They are cross-checked against the
  names in charmap.txt.
* src/text.c: the number of argument bytes after each 0xFC control code. The game's own
  string-measuring function skips arguments with a fall-through chain of "++strPos;"
  statements; this script simulates that chain, so the lengths come from the source
  and are not typed in by hand.

charmap.txt line forms:

    'A'      = BB            one character (quoted, backslash escapes allowed)
    PKMN     = 53 54         a named glyph or byte sequence
    COLOR    = FC 01         a control code, placeholder, font, ...
    @ text                   comment (a whole-line comment may also start a section)
    NAME = FC 04 @ note      trailing comment

The file has no explicit section markers beyond the "@ Hiragana" / "@ colors" style
comments, so entries are classified by section comment plus first byte. An entry that
fits no rule is an error: that is how a pret update that adds something new is noticed.

Standard library only.
"""

import argparse
import os
import re
import subprocess
import sys

_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_QUOTED = re.compile(r"^'((?:[^'\\]|\\.)+)'\s*=\s*((?:[0-9A-Fa-f]{2}\s*)+?)\s*(?:@.*)?$")
_NAMED = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*((?:[0-9A-Fa-f]{2}\s*)+?)\s*(?:@.*)?$")
_SECTION = re.compile(r"^@\s*(.*?)\s*$")

# Whole-line comments that start a new section of charmap.txt. Other whole-line
# comments are plain notes and do not change the section.
_SECTIONS = {
    "hiragana": "jp",
    "katakana": "jp",
    "japanese punctuation": "jp",
    "string placeholders": "placeholders",
    "version-dependent strings": "placeholders",
    "battle macros": "battle_macros",
    "battle string placeholders": "battle_placeholders",
    "more text functions": "ctrl",
    "fonts": "ctrl",
    "colors": "colors",
    "sound": "sound",
}

# The quoted entries that stand for structure and not for a glyph.
_STRUCTURE_ESCAPES = {"\\l": "SCROLL", "\\p": "PAGE", "\\n": "NEWLINE"}
_ESCAPES = {"\\'": "'", "\\\\": "\\", '\\"': '"'}

# Latin entries that legitimately share a byte with an earlier one. The first entry in
# the file is the canonical text for decoding; the later one is kept for encoding.
_ALLOWED_ALIASES = {0xB4: "'"}


def _bytes(hex_text):
    return tuple(int(h, 16) for h in hex_text.split())


def parse_charmap(path):
    """Return a dict of the parsed tables. Any unparseable or unclassifiable line is a ValueError."""
    out = {
        "chars": {},            # byte -> text, Latin
        "encode_extra": {},     # text -> byte, alias spellings accepted by encode()
        "jp_chars": {},         # byte -> text, Japanese
        "glyph_names": {},      # tuple of bytes -> name (SUPER_ER, PKMN, POKEBLOCK, TALL_PLUS ...)
        "ext_ctrl": {},         # FC code -> name
        "fonts": {},            # FC 06 arg -> name
        "colors": {},           # colour id -> name
        "sounds": {},           # 16-bit little-endian id -> name
        "placeholders": {},     # FD id -> name (script text)
        "battle_placeholders": {},  # FD id -> name (battle strings)
        "keypad": {},           # F8 arg -> name
        "extra_symbols": {},    # F9 arg -> name
        "structure": {},        # NEWLINE/SCROLL/PAGE -> byte
        "terminator": None,     # (char, byte) of the end-of-string entry
        "dynamic": None,        # byte of F7
        "string_byte": None,    # byte of FD
    }
    section = "latin"
    seen_hiragana = False
    with open(path, "r", encoding="utf-8") as f:
        lines = f.read().split("\n")
    for lineno, raw in enumerate(lines, 1):
        line = raw.strip()
        where = "%s:%d" % (path, lineno)
        if not line:
            continue
        if line.startswith("@"):
            m = _SECTION.match(line)
            key = m.group(1).lower()
            if key in _SECTIONS:
                section = _SECTIONS[key]
                if key == "hiragana":
                    seen_hiragana = True
            continue
        m = _QUOTED.match(line)
        if m:
            text, bytes_ = m.group(1), _bytes(m.group(2))
            _add_quoted(out, section, text, bytes_, where, line)
            continue
        m = _NAMED.match(line)
        if m:
            _add_named(out, section, m.group(1), _bytes(m.group(2)), where, line)
            continue
        raise ValueError("%s: cannot parse charmap line: %r" % (where, raw))
    if not seen_hiragana:
        raise ValueError("%s: no '@ Hiragana' marker; cannot separate Latin from Japanese" % path)
    for key in ("terminator", "dynamic", "string_byte"):
        if out[key] is None:
            raise ValueError("%s: expected entry for %s not found" % (path, key))
    if set(out["structure"]) != {"NEWLINE", "SCROLL", "PAGE"}:
        raise ValueError("%s: missing \\n, \\l or \\p entry" % path)
    return out


def _unescape(text, where, line):
    if text in _ESCAPES:
        return _ESCAPES[text]
    if len(text) == 1:
        return text
    raise ValueError("%s: unknown quoted character %r in %r" % (where, text, line))


def _add_quoted(out, section, text, bytes_, where, line):
    if text in _STRUCTURE_ESCAPES:
        if len(bytes_) != 1:
            raise ValueError("%s: %s must be one byte: %r" % (where, text, line))
        out["structure"][_STRUCTURE_ESCAPES[text]] = bytes_[0]
        return
    char = _unescape(text, where, line)
    if len(bytes_) != 1:
        raise ValueError("%s: quoted character with %d bytes: %r" % (where, len(bytes_), line))
    b = bytes_[0]
    if section == "latin":
        if char == "$":
            if b != 0xFF:
                raise ValueError("%s: '$' is expected to be the terminator FF: %r" % (where, line))
            out["terminator"] = (char, b)
            return
        if b in out["chars"]:
            if b not in _ALLOWED_ALIASES or _ALLOWED_ALIASES[b] != char:
                raise ValueError("%s: byte %02X already mapped to %r: %r" % (where, b, out["chars"][b], line))
            # The ASCII spelling is canonical for decoding; the typographic one stays encodable.
            out["encode_extra"][out["chars"][b]] = b
            out["chars"][b] = char
            return
        out["chars"][b] = char
    elif section == "jp":
        if b in out["jp_chars"]:
            raise ValueError("%s: Japanese byte %02X already mapped: %r" % (where, b, line))
        out["jp_chars"][b] = char
    else:
        raise ValueError("%s: quoted character outside the character sections: %r" % (where, line))


def _add_named(out, section, name, bytes_, where, line):
    first = bytes_[0]
    # Sound ids are two arbitrary bytes (SE_HELP_ERROR is FC 00, SE_SHOP is F8 00), so they
    # are recognised by section and name, before looking at the first byte.
    if section == "sound" and name.startswith(("SE_", "MUS_")):
        if len(bytes_) != 2 or bytes_[1] not in (0, 1):
            raise ValueError("%s: sound id is not two bytes ending in 00 or 01: %r" % (where, line))
        _put(out["sounds"], bytes_[0] | (bytes_[1] << 8), name, where, line)
        return
    if len(bytes_) == 1 and first == 0xFD and name == "STRING":
        out["string_byte"] = first
        return
    if len(bytes_) == 1 and first == 0xF7 and name == "DYNAMIC":
        out["dynamic"] = first
        return
    if section == "latin":
        if name in out["glyph_names"].values():
            raise ValueError("%s: duplicate glyph name %s" % (where, name))
        out["glyph_names"][bytes_] = name
        return
    if section == "jp":
        raise ValueError("%s: named entry inside a Japanese section: %r" % (where, line))
    if first == 0xFC:
        _add_fc(out, name, bytes_, where, line)
        return
    if first == 0xFD:
        _add_fd(out, section, name, bytes_, where, line)
        return
    if first == 0xF8 and len(bytes_) == 2:
        _put(out["keypad"], bytes_[1], name, where, line)
        return
    if first == 0xF9 and len(bytes_) == 2:
        _put(out["extra_symbols"], bytes_[1], name, where, line)
        return
    if section == "colors" and len(bytes_) == 1:
        _put(out["colors"], first, name, where, line)
        return
    raise ValueError("%s: charmap entry fits no known category: %r" % (where, line))


def _put(table, key, name, where, line):
    if key in table:
        raise ValueError("%s: id %02X already used by %s: %r" % (where, key, table[key], line))
    table[key] = name


def _add_fc(out, name, bytes_, where, line):
    if len(bytes_) == 2:
        _put(out["ext_ctrl"], bytes_[1], name, where, line)
    elif len(bytes_) == 3 and bytes_[1] == 0x06:
        _put(out["fonts"], bytes_[2], name, where, line)
    elif len(bytes_) == 3:
        # TALL_PLUS = FC 0C FB: an ESCAPE followed by a literal byte, named as a glyph.
        out["glyph_names"][bytes_] = name
    else:
        raise ValueError("%s: unexpected FC entry shape: %r" % (where, line))


def _add_fd(out, section, name, bytes_, where, line):
    if len(bytes_) != 2:
        raise ValueError("%s: FD entry must be two bytes: %r" % (where, line))
    pid = bytes_[1]
    if section == "placeholders":
        _put(out["placeholders"], pid, name, where, line)
    elif section == "battle_placeholders":
        _put(out["battle_placeholders"], pid, name, where, line)
    elif section == "battle_macros":
        # Aliases of the script placeholders above, except FD 00, which only appears here.
        if name == "UNKNOWN_STR":
            _put(out["placeholders"], pid, name, where, line)
        elif name not in ("ATTACKING_TRAINER", "DEFENDING_TRAINER", "ATTACKING_MON", "DEFENDING_MON"):
            raise ValueError("%s: unexpected battle macro: %r" % (where, line))
    else:
        raise ValueError("%s: FD entry outside a placeholder section: %r" % (where, line))


def parse_ext_ctrl_values(path):
    """EXT_CTRL_CODE_<NAME> -> value from include/characters.h."""
    values = {}
    pat = re.compile(r"^#define\s+EXT_CTRL_CODE_([A-Z0-9_]+)\s+(0x[0-9A-Fa-f]+)\b")
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            m = pat.match(line)
            if m and m.group(1) != "BEGIN":
                values[m.group(1)] = int(m.group(2), 16)
    if not values:
        raise ValueError("%s: no EXT_CTRL_CODE_ defines found" % path)
    return values


def parse_ext_arg_lengths(path, ext_values):
    """Simulate the "++strPos" fall-through chain in text.c. Returns {code value: arg bytes}.

    The chain lives in the function that measures a string. It looks like:

        case EXT_CTRL_CODE_BEGIN:
            temp2 = strLocal[strPos++];
            switch (temp2)
            {
            case EXT_CTRL_CODE_COLOR_HIGHLIGHT_SHADOW:
                ++strPos;
            case EXT_CTRL_CODE_PLAY_BGM:
            ...
    """
    with open(path, "r", encoding="utf-8") as f:
        src = f.read()
    anchor = re.search(r"temp2 = strLocal\[strPos\+\+\];\s*switch \(temp2\)\s*\{", src)
    if not anchor:
        raise ValueError("%s: cannot find the control-code skipping switch" % path)
    depth, i = 1, anchor.end()
    while depth and i < len(src):
        depth += {"{": 1, "}": -1}.get(src[i], 0)
        i += 1
    body = src[anchor.end():i - 1]
    tokens = []
    for m in re.finditer(r"case\s+EXT_CTRL_CODE_([A-Z0-9_]+)\s*:|(\+\+strPos\s*;)|(break\s*;)|(default\s*:)", body):
        if m.group(1):
            tokens.append(("case", m.group(1)))
        elif m.group(2):
            tokens.append(("inc", None))
        elif m.group(3):
            tokens.append(("break", None))
        else:
            tokens.append(("default", None))
    lengths = {}
    for idx, (kind, name) in enumerate(tokens):
        if kind != "case":
            continue
        count = 0
        for kind2, _ in tokens[idx + 1:]:
            if kind2 == "inc":
                count += 1
            elif kind2 == "break":
                break
        if name not in ext_values:
            raise ValueError("%s: switch names unknown control code EXT_CTRL_CODE_%s" % (path, name))
        lengths[ext_values[name]] = count
    # Codes the chain does not name (PAUSE_MUSIC, RESUME_MUSIC) take the switch's `default:`,
    # which skips nothing. The printer in the same file reads no argument for them either.
    if ("default", None) not in tokens:
        raise ValueError("%s: the control-code skipping switch has no default label" % path)
    for value in ext_values.values():
        lengths.setdefault(value, 0)
    return lengths


def cross_check(tables, ext_values):
    """charmap.txt's FC names must agree with characters.h."""
    by_code = tables["ext_ctrl"]
    for name, value in ext_values.items():
        got = by_code.get(value)
        if got != name:
            raise ValueError("charmap.txt names FC %02X %r but characters.h names it EXT_CTRL_CODE_%s" % (value, got, name))
    extra = {c: n for c, n in by_code.items() if c not in ext_values.values()}
    if extra != {0x00: "NAME_END"}:
        raise ValueError("charmap.txt has FC codes unknown to characters.h: %r" % (extra,))


def git_head(directory):
    try:
        res = subprocess.run(["git", "-C", directory, "rev-parse", "HEAD"],
                             check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError) as e:
        raise ValueError("cannot read git HEAD of %s: %s" % (directory, e))
    return res.stdout.strip()


def _dict_lines(name, table, fmt_key):
    lines = ["%s = {" % name]
    for key in sorted(table):
        lines.append("    %s: %r," % (fmt_key(key), table[key]))
    lines.append("}")
    lines.append("")
    return lines


def render(tables, arg_lengths, source, commit):
    hx = lambda k: "0x%02X" % k
    hx16 = lambda k: "0x%04X" % k
    out = [
        "# GENERATED FILE. Do not edit by hand: re-run tools/gen_charmap.py.",
        "#",
        "# The Gen 3 character map, as pret writes it. Nothing here comes from memory or wikis.",
        "#   Source file:          %s" % source["charmap"],
        "#   Also read:            %s, %s" % (source["characters_h"], source["text_c"]),
        "#   pret commit (source): %s" % commit,
        "#",
        "# Notes:",
        "# - CHARS is the Latin (English) table. JP_CHARS is the Japanese table; the same byte",
        "#   means a different character there, and this ROM is the US release.",
        "# - EXT_CTRL_ARGS (argument bytes after 0xFC <code>) is simulated from the fall-through",
        "#   chain in src/text.c, not typed in. CODE 0x00 (NAME_END) is not in that chain.",
        "# - Sound ids are the 16-bit little-endian value of the two bytes after PLAY_SE/PLAY_BGM.",
        "",
        "SOURCE_FILE = %r" % source["charmap"],
        "PRET_SOURCE_COMMIT = %r" % commit,
        "",
        "# Structure bytes and markers",
        "TERMINATOR = 0x%02X  # %r in charmap.txt" % (tables["terminator"][1], tables["terminator"][0]),
        "NEWLINE = %s" % hx(tables["structure"]["NEWLINE"]),
        "SCROLL = %s  # '\\l': wait for a button, scroll the box up one line" % hx(tables["structure"]["SCROLL"]),
        "PAGE = %s  # '\\p': wait for a button, clear the box" % hx(tables["structure"]["PAGE"]),
        "EXT_CTRL_BEGIN = 0xFC",
        "PLACEHOLDER_BEGIN = %s" % hx(tables["string_byte"]),
        "DYNAMIC_BEGIN = %s" % hx(tables["dynamic"]),
        "KEYPAD_BEGIN = 0xF8",
        "EXTRA_SYMBOL_BEGIN = 0xF9",
        "",
    ]
    out += _dict_lines("CHARS", tables["chars"], hx)
    out += ["# Spellings that encode() accepts in addition to CHARS (aliases in charmap.txt)",
            "ENCODE_ALIASES = %r" % (tables["encode_extra"],), ""]
    out += _dict_lines("JP_CHARS", tables["jp_chars"], hx)
    out += ["# Named glyphs: bytes -> charmap name. Multi-byte entries are matched longest first."]
    out += _dict_lines("GLYPH_NAMES", tables["glyph_names"], lambda k: "(" + ", ".join(hx(b) for b in k) + ("," if len(k) == 1 else "") + ")")
    out += ["# Control codes: FC <code> [args]"]
    out += _dict_lines("EXT_CTRL", tables["ext_ctrl"], hx)
    out += ["# Argument bytes after FC <code>, simulated from src/text.c"]
    out += _dict_lines("EXT_CTRL_ARGS", {k: arg_lengths.get(k, 0) for k in tables["ext_ctrl"] if k in arg_lengths}, hx)
    out += ["# FC 06 <id>"]
    out += _dict_lines("FONTS", tables["fonts"], hx)
    out += _dict_lines("COLORS", tables["colors"], hx)
    out += ["# FD <id> in script text (StringExpandPlaceholders)"]
    out += _dict_lines("PLACEHOLDERS", tables["placeholders"], hx)
    out += ["# FD <id> in battle strings (BattleStringExpandPlaceholders)"]
    out += _dict_lines("BATTLE_PLACEHOLDERS", tables["battle_placeholders"], hx)
    out += ["# F8 <id>: keypad icons"]
    out += _dict_lines("KEYPAD", tables["keypad"], hx)
    out += ["# F9 <id>: extra symbols (the 0x100 glyph page)"]
    out += _dict_lines("EXTRA_SYMBOLS", tables["extra_symbols"], hx)
    out += _dict_lines("SOUNDS", tables["sounds"], hx16)
    return "\n".join(out)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--pret-dir", required=True, help="pret pokefirered checkout")
    p.add_argument("--out", required=True, help="Python module to write")
    p.add_argument("--pret-commit", help="commit of the checkout (default: its git HEAD)")
    args = p.parse_args(argv)
    try:
        base = args.pret_dir
        charmap = os.path.join(base, "charmap.txt")
        characters_h = os.path.join(base, "include", "characters.h")
        text_c = os.path.join(base, "src", "text.c")
        commit = args.pret_commit or git_head(base)
        if not _HEX40.match(commit):
            raise ValueError("--pret-commit must be a 40-character lowercase hex hash: %r" % commit)
        tables = parse_charmap(charmap)
        ext_values = parse_ext_ctrl_values(characters_h)
        cross_check(tables, ext_values)
        arg_lengths = parse_ext_arg_lengths(text_c, ext_values)
        source = {"charmap": "charmap.txt", "characters_h": "include/characters.h", "text_c": "src/text.c"}
        text = render(tables, arg_lengths, source, commit)
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        tmp = args.out + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, args.out)
    except (OSError, ValueError) as e:
        print("error: %s" % e, file=sys.stderr)
        return 2
    print("wrote %s: %d Latin chars, %d Japanese chars, %d control codes, %d placeholders, %d battle placeholders"
          % (args.out, len(tables["chars"]), len(tables["jp_chars"]), len(tables["ext_ctrl"]),
             len(tables["placeholders"]), len(tables["battle_placeholders"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
