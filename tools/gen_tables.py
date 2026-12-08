#!/usr/bin/env python3
"""Generate the FireRed name and constant tables from the pret decompilation source.

Run from the project root:

    python3 tools/gen_tables.py \\
        --pret vendor/pret/pokefirered \\
        --out harness/gen3/profiles/firered_us_v10_data

Everything is parsed as text. Nothing in vendor/ is built or run. The generated
modules are:

    names.py    species, move, item, ability, type and nature names
    maps.py     (group, number) -> map constant, display name, map section
    flags.py    flag and var name -> id, from the constants headers
    consts.py   status condition bits, party substructure orders
    field.py    metatile behaviour values, object graphics id -> plain word

The tool stops with an error (and writes nothing) if a table is not dense, a
name does not resolve, or a constant expression cannot be evaluated. It never
skips an entry quietly.

Constant expressions in the headers use C macro arithmetic such as
``(SYS_FLAGS + 0x20)`` or ``(1 + FLAG_A - FLAG_B)``. ``CEvaluator`` below
handles integers, names defined earlier or later in the loaded headers, and
the operators ``+ - * / % << >> & | ^ ~`` with C precedence. Anything else
(casts, comparisons, function-like macros, an undefined name) raises
``EvalError``.

Standard library only.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys


class GenError(Exception):
    """Raised for anything the generator cannot handle. No output is written."""


class EvalError(GenError):
    """A constant expression the evaluator cannot evaluate."""


# ---------------------------------------------------------------------------
# C constant expression evaluator
# ---------------------------------------------------------------------------

_TOKEN = re.compile(
    r"""\s*(?:
        (?P<num>0[xX][0-9a-fA-F]+|[0-9]+)(?P<suffix>[uUlL]*)(?![A-Za-z0-9_])
      | (?P<id>[A-Za-z_][A-Za-z0-9_]*)
      | (?P<op><<|>>|[-+*/%&|^~()])
    )""",
    re.X,
)

# Binary operator precedence, as in C (higher binds tighter).
_BINARY = {
    "*": 7, "/": 7, "%": 7,
    "+": 6, "-": 6,
    "<<": 5, ">>": 5,
    "&": 4,
    "^": 3,
    "|": 2,
}


def _tokenize(expr):
    tokens = []
    pos = 0
    expr = expr.rstrip()
    while pos < len(expr):
        m = _TOKEN.match(expr, pos)
        if not m or m.end() == pos:
            raise EvalError("cannot tokenize %r at %r" % (expr, expr[pos:]))
        if m.group("num") is not None:
            tokens.append(("num", int(m.group("num"), 0)))
        elif m.group("id") is not None:
            tokens.append(("id", m.group("id")))
        else:
            tokens.append(("op", m.group("op")))
        pos = m.end()
    return tokens


class CEvaluator:
    """Evaluate integer #define constants, resolving names between defines.

    ``defines`` maps a name to its replacement text. Function-like macros are
    kept in ``function_like`` so that using one in an expression fails loudly.
    """

    def __init__(self):
        self.defines = {}
        self.function_like = set()
        self._cache = {}
        self._stack = []

    def add(self, name, text):
        if name in self.defines and self.defines[name] != text:
            raise EvalError("%s defined twice with different text: %r and %r" % (name, self.defines[name], text))
        self.defines[name] = text

    def value(self, name):
        """The integer value of a defined name."""
        if name in self._cache:
            return self._cache[name]
        if name in self.function_like:
            raise EvalError("%s is a function-like macro, not a constant" % name)
        if name not in self.defines:
            raise EvalError("undefined name %s" % name)
        if name in self._stack:
            raise EvalError("circular definition: %s" % " -> ".join(self._stack + [name]))
        self._stack.append(name)
        try:
            result = self.evaluate(self.defines[name], context=name)
        finally:
            self._stack.pop()
        self._cache[name] = result
        return result

    def evaluate(self, expr, context=None):
        """Evaluate one expression string to an int. Raises EvalError on anything unsupported."""
        try:
            tokens = _tokenize(expr)
            if not tokens:
                raise EvalError("empty expression")
            parser = _Parser(tokens, self)
            result = parser.parse_expression(0)
            if parser.pos != len(tokens):
                raise EvalError("unexpected %r after complete expression" % (tokens[parser.pos][1],))
            return result
        except EvalError as e:
            where = " (in %s)" % context if context else ""
            raise EvalError("%s: %r%s" % (e, expr, where)) from None


class _Parser:
    def __init__(self, tokens, evaluator):
        self.tokens = tokens
        self.pos = 0
        self.ev = evaluator

    def _peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def parse_expression(self, min_prec):
        left = self.parse_unary()
        while True:
            tok = self._peek()
            if tok is None or tok[0] != "op" or tok[1] not in _BINARY:
                return left
            op = tok[1]
            prec = _BINARY[op]
            if prec < min_prec:
                return left
            self.pos += 1
            right = self.parse_expression(prec + 1)
            left = self._apply(op, left, right)

    @staticmethod
    def _apply(op, a, b):
        if op == "+":
            return a + b
        if op == "-":
            return a - b
        if op == "*":
            return a * b
        if op in ("/", "%"):
            if b == 0:
                raise EvalError("division by zero")
            q = abs(a) // abs(b)
            if (a < 0) != (b < 0):
                q = -q
            return q if op == "/" else a - q * b
        if op == "<<":
            if b < 0:
                raise EvalError("negative shift")
            return a << b
        if op == ">>":
            if b < 0:
                raise EvalError("negative shift")
            return a >> b
        if op == "&":
            return a & b
        if op == "^":
            return a ^ b
        if op == "|":
            return a | b
        raise EvalError("unsupported operator %s" % op)

    def parse_unary(self):
        tok = self._peek()
        if tok is None:
            raise EvalError("expression ends early")
        self.pos += 1
        kind, val = tok
        if kind == "num":
            return val
        if kind == "id":
            nxt = self._peek()
            if nxt == ("op", "("):
                raise EvalError("function-like use of %s(...)" % val)
            return self.ev.value(val)
        if val == "(":
            inner = self.parse_expression(0)
            closing = self._peek()
            if closing != ("op", ")"):
                raise EvalError("missing closing parenthesis")
            self.pos += 1
            return inner
        if val == "-":
            return -self.parse_unary()
        if val == "+":
            return self.parse_unary()
        if val == "~":
            return ~self.parse_unary()
        raise EvalError("unexpected operator %r" % val)


# ---------------------------------------------------------------------------
# Header loading
# ---------------------------------------------------------------------------

_COMMENT_BLOCK = re.compile(r"/\*.*?\*/", re.S)
_COMMENT_LINE = re.compile(r"//.*$")
_DEFINE = re.compile(r"^#\s*define\s+([A-Za-z_][A-Za-z0-9_]*)(\(?)\s*(.*)$")
_INCLUDE = re.compile(r'^#\s*include\s+"([^"]+)"\s*$')
_GUARD_IFNDEF = re.compile(r"^#\s*ifndef\s+(GUARD_[A-Z0-9_]+)\s*$")


class Sources:
    """Reads files under the pret tree and remembers which ones were used."""

    def __init__(self, root):
        self.root = root
        self.used = {}

    def path(self, rel):
        return os.path.join(self.root, rel)

    def read(self, rel):
        p = self.path(rel)
        try:
            with open(p, "rb") as f:
                raw = f.read()
        except OSError as e:
            raise GenError("cannot read %s: %s" % (p, e))
        self.used[rel] = hashlib.sha1(raw).hexdigest()
        return raw.decode("utf-8")


def load_header(sources, rel, evaluator, loaded=None, include_root="include"):
    """Add every #define in a header (and the headers it includes) to the evaluator.

    Conditional compilation is not supported; any #if, #ifdef, #else, #elif or
    #undef (other than the include guard on the first line) is an error.
    """
    loaded = set() if loaded is None else loaded
    if rel in loaded:
        return
    loaded.add(rel)
    text = _COMMENT_BLOCK.sub(" ", sources.read(rel))
    lines = text.split("\n")
    joined = []
    buf = ""
    for line in lines:
        if line.rstrip().endswith("\\"):
            buf += line.rstrip()[:-1] + " "
            continue
        joined.append(buf + line)
        buf = ""
    guard_seen = False
    for lineno, line in enumerate(joined, 1):
        line = _COMMENT_LINE.sub("", line).strip()
        if not line.startswith("#"):
            continue
        where = "%s:%d" % (rel, lineno)
        if not guard_seen:
            if not _GUARD_IFNDEF.match(line):
                raise GenError("%s: expected an include guard first, got %r" % (where, line))
            guard_seen = True
            continue
        directive = re.match(r"^#\s*(\w+)", line)
        directive = directive.group(1) if directive else ""
        if directive == "define":
            m = _DEFINE.match(line)
            if not m:
                raise GenError("%s: cannot parse %r" % (where, line))
            name, paren, rest = m.groups()
            if re.match(r"GUARD_[A-Z0-9_]+$", name) and not rest.strip():
                continue
            if paren:
                evaluator.function_like.add(name)
            else:
                evaluator.add(name, rest.strip())
        elif directive == "include":
            m = _INCLUDE.match(line)
            if not m:
                raise GenError("%s: cannot parse include %r" % (where, line))
            load_header(sources, os.path.join(include_root, m.group(1)), evaluator, loaded, include_root)
        elif directive == "endif":
            continue
        else:
            raise GenError("%s: unsupported preprocessor directive %r" % (where, line))


def defines_with_prefix(evaluator, prefix):
    """Evaluate every object-like define whose name starts with prefix.

    Raises EvalError if any one of them cannot be evaluated.
    """
    out = {}
    for name in evaluator.defines:
        if name.startswith(prefix):
            out[name] = evaluator.value(name)
    return out


# ---------------------------------------------------------------------------
# Display-case conversion
# ---------------------------------------------------------------------------

# Words that stay upper case when the ROM's ALL CAPS text is made readable.
_KEEP_UPPER = {"HP", "PP", "TM", "HM", "SS", "S.S.", "X", "EXP", "TV", "PC", "II", "III"}
_DOTTED_INITIALS = re.compile(r"^(?:[A-Z]\.)+$")
_TM_NUMBER = re.compile(r"^(?:TM|HM)\d+$")


def display_case(text):
    """'POKé BALL' -> 'Poké Ball', 'DOUBLE-EDGE' -> 'Double-Edge', 'TM01' stays.

    Machine names like TM01, dotted initials like S.S., and the words in
    _KEEP_UPPER keep their case. Everything else is capitalised.
    """
    def word(w):
        if not w or w in _KEEP_UPPER or _TM_NUMBER.match(w) or _DOTTED_INITIALS.match(w):
            return w
        if not any(c.isalpha() for c in w):
            return w
        return w[0].upper() + w[1:].lower()

    out = []
    for part in text.split(" "):
        out.append("-".join(word(w) for w in part.split("-")))
    return " ".join(out)


# ---------------------------------------------------------------------------
# Text table parsing
# ---------------------------------------------------------------------------

_ENTRY = re.compile(r"\[\s*([A-Za-z_][A-Za-z0-9_]*)\s*\]\s*=\s*_\(\"((?:[^\"\\]|\\.)*)\"\)")


# charmap.txt lists POKEBLOCK as the five glyphs 0x55..0x59, which print "POKéBLOCK".
_TEXT_MACROS = {"{POKEBLOCK}": "POKéBLOCK"}


def _rom_string(raw, where):
    """Plain names only: '$' is the charmap's 0xFF terminator and pads the rest."""
    for macro, text in _TEXT_MACROS.items():
        raw = raw.replace(macro, text)
    if "\\" in raw or "{" in raw:
        raise GenError("%s: control code or escape in a name: %r" % (where, raw))
    return raw.split("$", 1)[0]


def parse_name_array(sources, rel, array_name, evaluator, count_name=None):
    """Parse ``const u8 array_name[...] = { [CONST] = _("TEXT"), ... };`` to {id: text}.

    Raises if the array is not found, an index does not resolve, an index is
    repeated, or (when count_name is given) the ids are not exactly 0..count-1.
    """
    text = sources.read(rel)
    m = re.search(r"\b%s\s*\[[^\]]*\](?:\s*\[[^\]]*\])?\s*=\s*\{" % re.escape(array_name), text)
    if not m:
        raise GenError("%s: array %s not found" % (rel, array_name))
    end = text.find("};", m.end())
    if end < 0:
        raise GenError("%s: array %s is not closed" % (rel, array_name))
    body = text[m.end():end]
    names = {}
    for em in _ENTRY.finditer(body):
        key, raw = em.groups()
        ident = evaluator.value(key)
        if ident in names:
            raise GenError("%s: %s lists id %d (%s) twice" % (rel, array_name, ident, key))
        names[ident] = _rom_string(raw, "%s %s" % (rel, key))
    # Every "[" entry must have been matched, or an entry has an unexpected shape.
    brackets = len(re.findall(r"^\s*\[", body, re.M))
    if brackets != len(names):
        raise GenError("%s: %s has %d entries but %d parsed" % (rel, array_name, brackets, len(names)))
    if count_name is not None:
        want = evaluator.value(count_name)
        if sorted(names) != list(range(want)):
            missing = sorted(set(range(want)) - set(names))
            raise GenError("%s: %s is not dense 0..%d (missing %s)" % (rel, array_name, want - 1, missing[:10]))
    return names


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------

def build_species(sources, ev):
    names = parse_name_array(sources, "src/data/text/species_names.h", "gSpeciesNames", ev)
    egg = ev.value("SPECIES_EGG")
    if sorted(names) != list(range(egg)):
        raise GenError("gSpeciesNames is not dense 0..%d" % (egg - 1))
    # Every real species constant (below SPECIES_EGG) must have a name.
    consts = {n: v for n, v in defines_with_prefix(ev, "SPECIES_").items()}
    for n, v in consts.items():
        if v < egg and v not in names:
            raise GenError("%s = %d has no entry in gSpeciesNames" % (n, v))
    rom = dict(names)
    # SPECIES_EGG exists as a constant but not in the name table (GetMonData returns it
    # for eggs). Its text is derived from the constant name, not from the ROM.
    rom[egg] = "EGG"
    return rom, egg


def build_moves(sources, ev):
    return parse_name_array(sources, "src/data/text/move_names.h", "gMoveNames", ev, "MOVES_COUNT")


def build_abilities(sources, ev):
    return parse_name_array(sources, "src/data/text/abilities.h", "gAbilityNames", ev, "ABILITIES_COUNT")


def build_types(sources, ev):
    rom = parse_name_array(sources, "src/battle_main.c", "gTypeNames", ev, "NUMBER_OF_MON_TYPES")
    # The ROM abbreviates (FIGHT, ELECTR, PSYCHC) to fit a menu; display names come from
    # the constant names instead (TYPE_FIGHTING -> Fighting).
    shown = {}
    for name, value in defines_with_prefix(ev, "TYPE_").items():
        if name == "TYPE_NONE" or value >= ev.value("NUMBER_OF_MON_TYPES"):
            continue
        if value in shown:
            raise GenError("two TYPE_ constants have value %d" % value)
        shown[value] = display_case(name[len("TYPE_"):].replace("_", " "))
    if sorted(shown) != sorted(rom):
        raise GenError("TYPE_ constants and gTypeNames disagree")
    return rom, shown


def build_natures(sources, ev):
    rel = "src/data/text/nature_names.h"
    text = sources.read(rel)
    strings = dict(re.findall(r"static const u8 (s\w+)\[\] = _\(\"([^\"\\{]*)\"\);", text))
    m = re.search(r"gNatureNamePointers\s*\[[^\]]*\]\s*=\s*\{(.*?)\};", text, re.S)
    if not m:
        raise GenError("%s: gNatureNamePointers not found" % rel)
    out = {}
    for key, var in re.findall(r"\[\s*(\w+)\s*\]\s*=\s*(\w+)\s*,", m.group(1)):
        if var not in strings:
            raise GenError("%s: nature string %s not found" % (rel, var))
        ident = ev.value(key)
        if ident in out:
            raise GenError("%s: nature %d listed twice" % (rel, ident))
        out[ident] = strings[var]
    want = ev.value("NUM_NATURES")
    if sorted(out) != list(range(want)):
        raise GenError("%s: natures are not dense 0..%d" % (rel, want - 1))
    return out


def build_items(sources, ev, move_display):
    rel = "src/data/items.json"
    items = json.loads(sources.read(rel))["items"]
    count = ev.value("ITEMS_COUNT")
    if len(items) != count:
        raise GenError("%s lists %d items, ITEMS_COUNT is %d" % (rel, len(items), count))
    rom = {}
    for index, item in enumerate(items):
        ident = ev.value(item["itemId"])
        if item["itemId"] == "ITEM_NONE" and index != 0 and item["english"] == "????????":
            ident = index  # an unused slot: the JSON says ITEM_NONE, the position is the id
        if ident != index:
            raise GenError("%s: %s has id %d but sits at index %d" % (rel, item["itemId"], ident, index))
        rom[index] = _rom_string(item["english"], "%s %s" % (rel, item["itemId"]))
    # TMs and HMs are named TM01 in the ROM. The constants header has aliases such as
    # ITEM_TM01_FOCUS_PUNCH, from which the move can be named for the reader.
    shown = {i: display_case(n) for i, n in rom.items()}
    alias = re.compile(r"^ITEM_((?:TM|HM)\d\d)_([A-Z0-9_]+)$")
    for name in ev.defines:
        m = alias.match(name)
        if not m:
            continue
        base = "ITEM_" + m.group(1)
        ident = ev.value(name)
        if ident != ev.value(base):
            raise GenError("%s does not alias %s" % (name, base))
        move_const = "MOVE_" + m.group(2)
        move_id = ev.value(move_const)
        shown[ident] = "%s %s" % (m.group(1), move_display[move_id])
    return rom, shown


# --- maps -------------------------------------------------------------------

# Words in map folder names that are possessives or lack the accent the game text has.
# Everything else about a map's display name comes from the map data.
_WORD_FIXES = {
    "Players": "Player's", "Rivals": "Rival's", "Oaks": "Oak's", "Bills": "Bill's",
    "Loreleis": "Lorelei's", "Brunos": "Bruno's", "Agathas": "Agatha's", "Lances": "Lance's",
    "Copycats": "Copycat's", "Mr": "Mr.", "Pokemon": "Pokémon", "Fishing": "Fishing",
    "Wardens": "Warden's", "Captains": "Captain's", "Champions": "Champion's",
    "Psychics": "Psychic's", "Dr": "Dr.", "Mt": "Mt.",
    "Of": "of", "The": "the", "And": "and",
}
_FLOOR = re.compile(r"^(?:B?\d+F|\d+[A-Z])$")  # 1F, B1F, and 2P (2-player) stay whole
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=[A-Za-z])(?=[0-9])")


def split_camel(token):
    """'ProfessorOaksLab' -> ['Professor', 'Oaks', 'Lab']; floors like '1F' or 'B1F' stay whole."""
    if _FLOOR.match(token):
        return [token]
    return [p for p in _CAMEL.split(token) if p]


def words_from_folder(tokens):
    words = []
    for token in tokens:
        for w in split_camel(token):
            words.append(_WORD_FIXES.get(w, w))
    return " ".join(words)


def build_maps(sources, ev):
    groups_rel = "data/maps/map_groups.json"
    groups = json.loads(sources.read(groups_rel))
    order = groups["group_order"]
    sections = json.loads(sources.read("src/data/region_map/region_map_sections.json"))["map_sections"]
    section_names = {}
    section_const = {}
    for index, sec in enumerate(sections):
        section_const[index] = sec["id"]
        # MAPSEC_SPECIAL_AREA has a name ("CELADON DEPT.") but zero width and height: it is a
        # placeholder the game replaces at run time, so it is not a place name for its maps.
        if "name" in sec and sec.get("width", 1) > 0 and sec.get("height", 1) > 0:
            section_names[index] = display_case(sec["name"])
    section_index = {sec["id"]: i for i, sec in enumerate(sections)}
    kanto_start = section_index["MAPSEC_PALLET_TOWN"]
    load_header(sources, "include/constants/map_types.h", ev)

    maps = {}
    seen_folders = set()
    for g, group in enumerate(order):
        for n, folder in enumerate(groups[group]):
            if folder in seen_folders:
                raise GenError("%s: %s appears in two groups" % (groups_rel, folder))
            seen_folders.add(folder)
            info = json.loads(sources.read("data/maps/%s/map.json" % folder))
            if info["name"] != folder:
                raise GenError("data/maps/%s/map.json names itself %r" % (folder, info["name"]))
            sec = section_index.get(info["region_map_section"])
            if sec is None:
                raise GenError("%s: unknown region map section %s" % (folder, info["region_map_section"]))
            maps[(g, n)] = (info["id"], folder, sec, ev.value(info["map_type"]))
    return maps, order, section_names, section_const, kanto_start


def _norm_words(text):
    return [re.sub(r"[.'’]", "", w).lower() for w in text.split()]


def _find_run(haystack, needle):
    """Index where the word list needle occurs inside haystack, or -1."""
    for i in range(len(haystack) - len(needle) + 1):
        if haystack[i:i + len(needle)] == needle:
            return i
    return -1


def display_names_for_maps(maps, section_names):
    """Display name per map: the region map section's name, plus the room for interiors.

    A map folder is 'Place' or 'Place_Room...'. A single-part folder (PalletTown,
    Route1, ViridianForest) is shown as its region map section name ('Pallet Town',
    'Route 1'). A folder with more parts is an interior, shown as the section name, a
    colon, then the remaining parts split into words ('Pallet Town: Player's House 2F').

    Where the room words only repeat the section name the section name is used alone
    ('OneIsland_KindleRoad' in section 'Kindle Road' is 'Kindle Road'). Where the section
    name occurs inside the room words, the words before it are dropped
    ('SevenIsland_TanobyRuins_MoneanChamber' is 'Monean Chamber'). A map with no section
    name of its own (link rooms) uses the words of the folder's first part as the place.
    """
    result = {}
    for key, (const, folder, sec, _maptype) in maps.items():
        parts = folder.split("_")
        place = section_names.get(sec)
        if len(parts) == 1:
            result[key] = place if place else words_from_folder(parts)
            continue
        room = words_from_folder(parts[1:])
        if not place:
            result[key] = "%s: %s" % (words_from_folder(parts[:1]), room)
            continue
        room_words, place_words = _norm_words(room), _norm_words(place)
        raw_room = room.split()
        if all(w in place_words for w in room_words):
            result[key] = place
            continue
        at = _find_run(room_words, place_words)
        if at >= 0:
            rest = " ".join(raw_room[at + len(place_words):])
            result[key] = "%s: %s" % (place, rest) if rest else place
            continue
        # Section name inside the room words only partly, or not at all: keep the room words.
        result[key] = "%s: %s" % (place, room)
    return result


# --- flags and vars ---------------------------------------------------------

def build_flags_vars(sources):
    ev = CEvaluator()
    load_header(sources, "include/constants/flags.h", ev)
    load_header(sources, "include/constants/vars.h", ev)
    flags = defines_with_prefix(ev, "FLAG_")
    vars_ = defines_with_prefix(ev, "VAR_")
    if not flags or not vars_:
        raise GenError("no flags or vars found")
    # Every flag id must fit the save block's flag area or the special range; every var
    # id must lie in the var range. A wrong evaluation would show up here.
    for name, v in flags.items():
        if not 0 <= v < 0x4000 + 0x100:
            raise GenError("%s = 0x%X is outside the flag range" % (name, v))
    for name, v in vars_.items():
        if not 0x4000 <= v < 0x8100:
            raise GenError("%s = 0x%X is outside the var range" % (name, v))
    return flags, vars_


# --- consts -----------------------------------------------------------------

def build_status(sources):
    ev = CEvaluator()
    load_header(sources, "include/constants/battle.h", ev)
    out = {}
    for name in ev.defines:
        if name.startswith("STATUS1_"):
            out[name] = ev.value(name)
    if "STATUS1_PARALYSIS" not in out:
        raise GenError("STATUS1_ constants not found in battle.h")
    return out


#: Plain words for object graphics whose constant name is not already one (gen_tables
#: makes the rest from the name: OBJ_EVENT_GFX_OLD_MAN_1 -> "old man"). They describe what
#: the sprite looks like, never who it is in the story: the text map shows the model only
#: what a player can see. Keys are the constant names without OBJ_EVENT_GFX_.
OBJECT_WORDS = {
    "RED_NORMAL": "boy", "RED_BIKE": "boy on a bike", "RED_SURF": "boy surfing",
    "RED_FIELD_MOVE": "boy", "RED_FISH": "boy fishing", "RED_VS_SEEKER": "boy",
    "RED_VS_SEEKER_BIKE": "boy on a bike",
    "GREEN_NORMAL": "girl", "GREEN_BIKE": "girl on a bike", "GREEN_SURF": "girl surfing",
    "GREEN_FIELD_MOVE": "girl", "GREEN_FISH": "girl fishing", "GREEN_VS_SEEKER": "girl",
    "GREEN_VS_SEEKER_BIKE": "girl on a bike",
    "RS_BRENDAN": "boy", "RS_MAY": "girl",
    "SITTING_BOY": "boy sitting", "CRUSH_GIRL": "woman fighter", "LASS": "girl", "BEAUTY": "woman",
    "FISHER": "fisherman",
    "TUBER_M_WATER": "boy in a swim ring", "TUBER_F": "girl in a swimsuit",
    "TUBER_M_LAND": "boy in a swimsuit",
    "COOLTRAINER_M": "young man", "COOLTRAINER_F": "young woman",   # never "trainer" (WP7.44: a trainer is named once found out)
    "SWIMMER_M_WATER": "swimmer", "SWIMMER_F_WATER": "swimmer",
    "SWIMMER_M_LAND": "swimmer", "SWIMMER_F_LAND": "swimmer",
    "WORKER_M": "worker", "WORKER_F": "worker",
    "ROCKET_M": "man in black", "ROCKET_F": "woman in black",
    "GBA_KID": "boy with a game", "POKE_MANIAC": "man in a costume", "BLACK_BELT": "fighter",
    "CHANNELER": "woman in a robe", "CABLE_CLUB_RECEPTIONIST": "receptionist",
    "UNION_ROOM_RECEPTIONIST": "receptionist", "UNUSED_MALE_RECEPTIONIST": "receptionist",
    "MG_DELIVERYMAN": "delivery man", "TRAINER_TOWER_DUDE": "man",
    "PROF_OAK": "professor", "BLUE": "spiky-haired boy", "BILL": "young man",
    "LANCE": "man in a cape", "AGATHA": "old woman", "DAISY": "young woman",
    "LORELEI": "woman with glasses", "MR_FUJI": "old man", "BRUNO": "big man",
    "BROCK": "young man", "MISTY": "girl", "LT_SURGE": "soldier", "ERIKA": "woman in a kimono",
    "KOGA": "ninja", "SABRINA": "woman", "BLAINE": "bald man", "GIOVANNI": "man in a suit",
    "MOM": "woman", "CELIO": "young man", "TEACHY_TV_HOST": "man", "GYM_GUY": "man",
    "TOWN_MAP": "map", "POKEDEX": "small red device", "CUT_TREE": "small tree",
    "ROCK_SMASH_ROCK": "cracked rock", "PUSHABLE_BOULDER": "boulder",
    "RUBY": "red gem", "SAPPHIRE": "blue gem", "OLD_AMBER": "amber", "GYM_SIGN": "sign",
    "TRAINER_TIPS": "sign", "LAPRAS_DOLL": "doll", "SEAGALLOP": "ferry", "SS_ANNE": "ship",
}

#: Object graphics that are things rather than people (shown as such in the text map).
OBJECT_THINGS = {
    "ITEM_BALL", "TOWN_MAP", "POKEDEX", "CUT_TREE", "ROCK_SMASH_ROCK", "PUSHABLE_BOULDER",
    "FOSSIL", "RUBY", "SAPPHIRE", "OLD_AMBER", "GYM_SIGN", "SIGN", "TRAINER_TIPS", "CLIPBOARD",
    "METEORITE", "LAPRAS_DOLL", "SEAGALLOP", "SS_ANNE",
}


def build_field(sources, species_shown, species_ids):
    """Metatile behaviour values and object graphics words.

    Returns (behaviors {MB_name: value}, objects {gfx id: (constant, word, category)}).
    A graphics constant named after a species (OBJ_EVENT_GFX_PIKACHU, ..._DEOXYS_A,
    ..._NIDORAN_F) is a Pokémon and gets the species' display name.
    """
    ev = CEvaluator()
    load_header(sources, "include/constants/metatile_behaviors.h", ev)
    # event_objects.h includes a header the build generates (map_event_ids.h), so only its
    # OBJ_EVENT_GFX_ defines are read, line by line.
    for line in sources.read("include/constants/event_objects.h").splitlines():
        m = re.match(r"^\s*#\s*define\s+(OBJ_EVENT_GFX_[A-Z0-9_]+)\s+(.+?)\s*(?://.*)?$", line)
        if m:
            ev.add(m.group(1), m.group(2))
    behaviors = defines_with_prefix(ev, "MB_")
    if behaviors.get("MB_TALL_GRASS") != 2 or behaviors.get("MB_WARP_DOOR") != 0x69:
        raise GenError("metatile behaviours do not look right")
    objects = {}
    for name, value in defines_with_prefix(ev, "OBJ_EVENT_GFX_").items():
        short = name[len("OBJ_EVENT_GFX_"):]
        if short.startswith("VAR") or value >= ev.value("OBJ_EVENT_GFX_VARS"):
            continue   # resolved through VAR_OBJ_GFX_ID_* at run time
        if value in objects:
            raise GenError("two graphics constants for id %d: %s, %s" % (value, objects[value][0], name))
        base = short
        for suffix in ("_D", "_A", "_N"):
            if base.endswith(suffix) and "SPECIES_" + base[:-2] in species_ids:
                base = base[:-2]
        if "SPECIES_" + base in species_ids:
            word, category = species_shown[species_ids["SPECIES_" + base]], "pokemon"
        else:
            word = OBJECT_WORDS.get(short)
            if word is None:
                word = re.sub(r"(_\d+)$", "", short).replace("_", " ").lower()
            category = "thing" if short in OBJECT_THINGS else "person"
        objects[value] = (name, word, category)
    unknown = set(OBJECT_WORDS) | OBJECT_THINGS
    unknown -= {objects[v][0][len("OBJ_EVENT_GFX_"):] for v in objects}
    if unknown:
        raise GenError("OBJECT_WORDS / OBJECT_THINGS name unknown graphics: %s" % sorted(unknown))
    if sorted(objects) != list(range(len(objects))):
        raise GenError("object graphics ids are not dense")
    return behaviors, objects, ev.value("OBJ_EVENT_GFX_VARS")


def render_field(sources, commit, command, behaviors, objects, gfx_vars):
    out = header(
        "Metatile behaviours and object graphics words, for the text map (harness/gen3/tilemap.py).",
        commit, sources.used,
        [
            "METATILE_BEHAVIORS: MB_* name -> value (metatile_behaviors.h).",
            "OBJECT_GFX[graphics id] = (OBJ_EVENT_GFX_* constant, plain word, category), where the",
            "category is 'person', 'pokemon' or 'thing'. Words describe what the sprite looks like",
            "(OBJECT_WORDS in gen_tables.py, else the constant's own words); Pokémon get their",
            "species name. Ids from OBJ_EVENT_GFX_VARS up are resolved through VAR_OBJ_GFX_ID_*.",
        ],
        command,
    )
    out += render_named_ints("METATILE_BEHAVIORS", behaviors)
    out.append("OBJECT_GFX_VARS = 0x%X  # OBJ_EVENT_GFX_VARS: id n >= this reads VAR_OBJ_GFX_ID_0 + (n - this)" % gfx_vars)
    out.append("")
    out.append("OBJECT_GFX = {")
    for k in sorted(objects):
        out.append("    %d: %r," % (k, objects[k]))
    out.append("}")
    out.append("")
    return "\n".join(out)


def build_substruct_orders(sources):
    text = sources.read("src/pokemon.c")
    rows = re.findall(r"^\s*SUBSTRUCT_CASE\(\s*(\d+)\s*,\s*(\d)\s*,\s*(\d)\s*,\s*(\d)\s*,\s*(\d)\s*\)\s*$", text, re.M)
    orders = {}
    for n, a, b, c, d in rows:
        n = int(n)
        if n in orders:
            raise GenError("SUBSTRUCT_CASE(%d) appears twice" % n)
        orders[n] = tuple(int(x) for x in (a, b, c, d))
    if sorted(orders) != list(range(24)):
        raise GenError("expected SUBSTRUCT_CASE 0..23, found %s" % sorted(orders))
    seen = set()
    for n, order in orders.items():
        if sorted(order) != [0, 1, 2, 3]:
            raise GenError("SUBSTRUCT_CASE(%d) is not a permutation: %s" % (n, order))
        if order in seen:
            raise GenError("SUBSTRUCT_CASE(%d) repeats an earlier permutation" % n)
        seen.add(order)
    return orders


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def header(title, commit, sources_used, description, command):
    out = [
        "# GENERATED FILE. Do not edit by hand: re-run tools/gen_tables.py.",
        "#",
        "# %s" % title,
        "#",
        "# Source: the pret decompilation of Pokemon FireRed, parsed as text.",
        "#   pret commit (source):  %s" % commit,
        "#   Source files (SHA-1):",
    ]
    for rel in sorted(sources_used):
        out.append("#     %s  %s" % (sources_used[rel][:12], rel))
    out.append("#")
    for line in description:
        out.append("# " + line if line else "#")
    out.append("#")
    out.append("# Regenerate: " + command)
    out.append("")
    return out


def render_int_dict(name, mapping, comment=None):
    out = []
    if comment:
        out.append("# " + comment)
    out.append("%s = {" % name)
    for k in sorted(mapping):
        out.append("    %d: %r," % (k, mapping[k]))
    out.append("}")
    out.append("")
    return out


def render_named_ints(name, mapping, comment=None, hex_values=True):
    out = []
    if comment:
        out.append("# " + comment)
    out.append("%s = {" % name)
    width = max(len(k) for k in mapping) + 3
    for k in sorted(mapping, key=lambda n: (mapping[n], n)):
        v = mapping[k]
        out.append("    %s %s," % (('"%s":' % k).ljust(width), "0x%X" % v if hex_values else v))
    out.append("}")
    out.append("")
    return out


def render_names(sources, commit, command, species_rom, egg, species_shown, moves, abilities,
                 types_rom, types_shown, natures, items_rom, items_shown):
    used = sources.used
    out = header(
        "Species, move, item, ability, type and nature names.",
        commit, used,
        [
            "*_ROM_NAMES hold the text exactly as the game stores it (ALL CAPS, '$' padding",
            "removed). *_NAMES are the same names made readable (display_case in gen_tables.py).",
            "Species 252..276 are the 'Old Unown' slots; the ROM names them '?'.",
            "SPECIES_EGG (%d) is not in the ROM's name table; 'EGG' is taken from its constant." % egg,
            "TYPE_NAMES come from the TYPE_ constant names because the ROM abbreviates them",
            "(FIGHT, ELECTR, PSYCHC) to fit a menu. TM and HM items are shown with their move.",
        ],
        command,
    )
    out.append("NUM_SPECIES_SLOTS = %d  # ids 0 .. %d, including SPECIES_EGG" % (egg + 1, egg))
    out.append("")
    out += render_int_dict("SPECIES_ROM_NAMES", species_rom)
    out += render_int_dict("SPECIES_NAMES", species_shown)
    out += render_int_dict("MOVE_ROM_NAMES", moves[0])
    out += render_int_dict("MOVE_NAMES", moves[1])
    out += render_int_dict("ITEM_ROM_NAMES", items_rom)
    out += render_int_dict("ITEM_NAMES", items_shown)
    out += render_int_dict("ABILITY_ROM_NAMES", abilities[0])
    out += render_int_dict("ABILITY_NAMES", abilities[1])
    out += render_int_dict("TYPE_ROM_NAMES", types_rom)
    out += render_int_dict("TYPE_NAMES", types_shown)
    out += render_int_dict("NATURE_ROM_NAMES", natures[0])
    out += render_int_dict("NATURE_NAMES", natures[1])
    return "\n".join(out)


def render_maps(sources, commit, command, maps, display, order, section_names, section_const, kanto_start,
                map_types):
    out = header(
        "Map (group, number) -> map constant, display name and region map section.",
        commit, sources.used,
        [
            "A map's group is its position in group_order of map_groups.json and its number is",
            "its position within that group's list (the same rule the game's mapjson tool uses).",
            "Display names: a single-part map folder is shown as its region map section name",
            "('PalletTown' -> 'Pallet Town', 'Route1' -> 'Route 1'). An interior (folder",
            "'Place_Room...') is shown as '<section name>: <room words>', for example",
            "'Pallet Town: Player's House 2F'. See display_names_for_maps in gen_tables.py.",
            "",
            "MAPS[(group, number)] = (map constant, display name, region map section id, map type).",
            "The map type is the MAP_TYPE_* value (map_types.h) the game keeps in the map header;",
            "MAP_TYPES maps those constant names to their values.",
            "MAP_SECTIONS maps a region map section id to its display name (only those with a name).",
            "SECTION_KANTO_START is the first section id the ROM's sMapNames table covers.",
        ],
        command,
    )
    out.append("GROUP_NAMES = (")
    for g in order:
        out.append("    %r," % g)
    out.append(")")
    out.append("")
    out.append("SECTION_KANTO_START = %d  # %s" % (kanto_start, section_const[kanto_start]))
    out.append("")
    out.append("MAP_SECTIONS = {")
    for k in sorted(section_names):
        out.append("    %d: %r,  # %s" % (k, section_names[k], section_const[k]))
    out.append("}")
    out.append("")
    out.append("MAP_TYPES = {")
    for k in sorted(map_types, key=lambda n: (map_types[n], n)):
        out.append("    %r: %d," % (k, map_types[k]))
    out.append("}")
    out.append("")
    out.append("MAPS = {")
    for key in sorted(maps):
        const, folder, sec, maptype = maps[key]
        out.append("    (%d, %d): (%r, %r, %d, %d)," % (key[0], key[1], const, display[key], sec, maptype))
    out.append("}")
    out.append("")
    return "\n".join(out)


def render_flags(sources, commit, command, flags, vars_):
    out = header(
        "Flag and var names -> ids.",
        commit, sources.used,
        [
            "Evaluated from include/constants/flags.h and vars.h with the macro evaluator in",
            "gen_tables.py. Names keep their FLAG_ / VAR_ prefix. Several names can share an id",
            "(aliases); the tables are name -> id. Flag ids are numbers for GetFlag/SetFlag, not",
            "bit positions; a var id is an index into the save block's var array offset by 0x4000.",
        ],
        command,
    )
    out += render_named_ints("FLAGS", flags, "%d flags" % len(flags))
    out += render_named_ints("VARS", vars_, "%d vars" % len(vars_))
    return "\n".join(out)


def render_consts(sources, commit, command, status, orders):
    out = header(
        "Status condition bits and party substructure orders.",
        commit, sources.used,
        [
            "STATUS1_* are the bits of a Pokemon's status field (battle.h). STATUS1_SLEEP and",
            "STATUS1_TOXIC_COUNTER are multi-bit masks, STATUS1_ANY and STATUS1_PSN_ANY unions.",
            "",
            "SUBSTRUCT_ORDERS[personality % 24] = (g, a, e, m): the position (0..3) within the",
            "48-byte encrypted block at which the Growth, Attacks, EVs and Misc substructs sit.",
            "From the SUBSTRUCT_CASE table in src/pokemon.c, where case n lists, for substruct",
            "types 0, 1, 2, 3 in that order, the slot each is stored in.",
        ],
        command,
    )
    out += render_named_ints("STATUS1", status, hex_values=True)
    out.append("SUBSTRUCT_ORDERS = {")
    for n in sorted(orders):
        out.append("    %d: %r," % (n, orders[n]))
    out.append("}")
    out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def git_head(directory):
    try:
        res = subprocess.run(["git", "-C", directory, "rev-parse", "HEAD"],
                             check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError) as e:
        raise GenError("cannot read git HEAD of %s: %s" % (directory, e))
    return res.stdout.strip()


def generate(pret_root, commit, command):
    """Return {filename: text} for the generated package. Raises GenError."""
    # Names and maps share one evaluator over the id headers.
    names_sources = Sources(pret_root)
    ev = CEvaluator()
    for rel in ("species", "moves", "items", "abilities", "pokemon"):
        load_header(names_sources, "include/constants/%s.h" % rel, ev)

    species_rom, egg = build_species(names_sources, ev)
    species_shown = {i: display_case(n) for i, n in species_rom.items()}
    moves_rom = build_moves(names_sources, ev)
    moves_shown = {i: display_case(n) for i, n in moves_rom.items()}
    abilities_rom = build_abilities(names_sources, ev)
    abilities_shown = {i: display_case(n) for i, n in abilities_rom.items()}
    types_rom, types_shown = build_types(names_sources, ev)
    natures_rom = build_natures(names_sources, ev)
    natures_shown = {i: display_case(n) for i, n in natures_rom.items()}
    items_rom, items_shown = build_items(names_sources, ev, moves_shown)
    names_text = render_names(
        names_sources, commit, command, species_rom, egg, species_shown,
        (moves_rom, moves_shown), (abilities_rom, abilities_shown),
        types_rom, types_shown, (natures_rom, natures_shown), items_rom, items_shown)

    map_sources = Sources(pret_root)
    maps, order, section_names, section_const, kanto_start = build_maps(map_sources, ev)
    display = display_names_for_maps(maps, section_names)
    seen_display = {}
    for key, text in sorted(display.items()):
        if text in seen_display:
            raise GenError("maps %s and %s have the same display name %r" % (seen_display[text], key, text))
        seen_display[text] = key
    map_types = {n: v for n, v in defines_with_prefix(ev, "MAP_TYPE_").items()}
    maps_text = render_maps(map_sources, commit, command, maps, display, order,
                            section_names, section_const, kanto_start, map_types)

    flag_sources = Sources(pret_root)
    flags, vars_ = build_flags_vars(flag_sources)
    flags_text = render_flags(flag_sources, commit, command, flags, vars_)

    const_sources = Sources(pret_root)
    status = build_status(const_sources)
    orders = build_substruct_orders(const_sources)
    consts_text = render_consts(const_sources, commit, command, status, orders)

    field_sources = Sources(pret_root)
    species_ids = defines_with_prefix(ev, "SPECIES_")
    behaviors, objects, gfx_vars = build_field(field_sources, species_shown, species_ids)
    field_text = render_field(field_sources, commit, command, behaviors, objects, gfx_vars)

    init_text = "\n".join([
        "# GENERATED FILE. Do not edit by hand: re-run tools/gen_tables.py.",
        "# Name and constant tables for Pokemon FireRed US v1.0, from the pret decompilation",
        "# at commit %s. See the header of each module for its source files." % commit,
        "",
    ])
    return {
        "__init__.py": init_text,
        "names.py": names_text,
        "maps.py": maps_text,
        "flags.py": flags_text,
        "consts.py": consts_text,
        "field.py": field_text,
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--pret", required=True, help="pret pokefirered source tree")
    p.add_argument("--out", required=True, help="directory to write the generated package into")
    p.add_argument("--commit", help="pret commit hash (default: git HEAD of --pret)")
    args = p.parse_args(argv)

    try:
        commit = args.commit or git_head(args.pret)
        if not re.match(r"^[0-9a-f]{40}$", commit):
            raise GenError("commit must be a 40-character lowercase hex hash: %r" % commit)
        command = "python3 tools/gen_tables.py --pret %s --out %s" % (args.pret, args.out)
        files = generate(args.pret, commit, command)
        os.makedirs(args.out, exist_ok=True)
        for filename, text in files.items():
            tmp = os.path.join(args.out, filename + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, os.path.join(args.out, filename))
    except GenError as e:
        print("error: %s" % e, file=sys.stderr)
        print("error: nothing written", file=sys.stderr)
        return 1
    except OSError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2
    print("wrote %s to %s" % (", ".join(sorted(files)), args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
