#!/usr/bin/env python3
"""Generate a Python address table from a pret decompilation .sym file.

Run from the project root, for example:

    python3 tools/gen_symbols.py \\
        --sym vendor/pret/pokefirered-symbols/pokefirered.sym \\
        --names tools/symbols_firered.txt \\
        --out harness/gen3/profiles/firered_us_v10_symbols.py \\
        --pret-commit "$(git -C vendor/pret/pokefirered-symbols rev-parse HEAD)" \\
        --source-commit "$(git -C vendor/pret/pokefirered rev-parse HEAD)" \\
        --game-code BPRE --revision 0 \\
        --rom-sha1 41cb23d8dccc8ebd7c649cd8fbb58eeace6e2fdc

The .sym format (one symbol per line) is:

    <address hex> <scope: l or g> <size hex> <name>

The names file lists one symbol name per line; blank lines and '#' comments
(whole-line or trailing) are ignored.

A name that occurs in the sym file at more than one address (static functions
with the same name in several source files, such as the four
HandleInputChooseAction) can be requested by address under an alias:

    HandleInputChooseAction_Player = HandleInputChooseAction@0x0802E438

The alias becomes the table key; the generated line names the original symbol.
The address must be one the sym file lists for that name, and the alias must not
itself be a name in the sym file.

A requested name that is not in the sym file, or that appears in it more than
once at different addresses and is requested without an address, is a hard
error. Nothing is written in that case.

One names file serves several ROMs built from the same source (FireRed and
LeafGreen, WP9.1). Alias addresses are written for one of them; for another ROM
pass that ROM's sym file as ``--alias-sym``, and each alias address is carried
over to the target sym file by its rank among the name's addresses (the link
order is the same). The carry-over is checked: both files must list the name the
same number of times, and the nearest preceding global symbol with a size must
have the same name in both. LeafGreen, for example:

    python3 tools/gen_symbols.py \\
        --sym vendor/pret/pokefirered-symbols/pokeleafgreen.sym \\
        --alias-sym vendor/pret/pokefirered-symbols/pokefirered.sym \\
        --names tools/symbols_firered.txt \\
        --out harness/gen3/profiles/leafgreen_us_v10_symbols.py \\
        --pret-commit 3b401eaf14f193946899eb7c056d5ac02a470126 \\
        --source-commit e93eb12a336fb97df420b0961753d8a3713c9fcc \\
        --game-code BPGE --revision 0 \\
        --rom-sha1 574fa542ffebb14be69902d1d36f1ec0a4afd71e \\
        --rom-label "Pokemon LeafGreen (US) v1.0"

Standard library only.
"""

import argparse
import hashlib
import os
import re
import subprocess
import sys

_SYM_LINE = re.compile(r"^([0-9a-fA-F]{8})\s+(\S)\s+([0-9a-fA-F]+)\s+(\S+)\s*$")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_HEX40 = re.compile(r"^[0-9a-f]{40}$")


def parse_sym(path):
    """Return {name: [(address, size, scope), ...]} for every line of the sym file."""
    table = {}
    with open(path, "r", encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            m = _SYM_LINE.match(line)
            if not m:
                raise ValueError("%s:%d: unrecognised sym line: %r" % (path, lineno, line))
            addr, scope, size, name = m.groups()
            entry = (int(addr, 16), int(size, 16), scope)
            entries = table.setdefault(name, [])
            if entry not in entries:
                entries.append(entry)
    return table


_ALIAS_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([A-Za-z_][A-Za-z0-9_]*)\s*@\s*(0x[0-9a-fA-F]{1,8})$")


def read_names(path):
    """Read requests, one per line, '#' comments allowed. Order is kept.

    Returns a list of (key, name, address): ``key`` is the table key, ``name`` the
    sym-file name and ``address`` None, or the address an alias line asks for.
    """
    requests = []
    seen = set()
    with open(path, "r", encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            text = line.split("#", 1)[0].strip()
            if not text:
                continue
            m = _ALIAS_LINE.match(text)
            if m:
                key, name, address = m.group(1), m.group(2), int(m.group(3), 16)
            elif _IDENT.match(text):
                key, name, address = text, text, None
            else:
                raise ValueError("%s:%d: not a symbol name or 'alias = name@0xADDRESS': %r"
                                 % (path, lineno, text))
            if key in seen:
                raise ValueError("%s:%d: duplicate name in list: %s" % (path, lineno, key))
            seen.add(key)
            requests.append((key, name, address))
    return requests


def _anchors(table):
    """Sorted [(address, name)] of global symbols with a size whose name occurs once: the
    landmarks an alias is checked against when it is carried to another sym file."""
    out = [(entries[0][0], name) for name, entries in table.items()
           if len(entries) == 1 and entries[0][2] == "g" and entries[0][1] > 0]
    out.sort()
    return out


def _anchor_before(anchors, address):
    """Name of the last landmark at or before ``address``, or None."""
    lo, hi = 0, len(anchors)
    while lo < hi:
        mid = (lo + hi) // 2
        if anchors[mid][0] <= address:
            lo = mid + 1
        else:
            hi = mid
    return anchors[lo - 1][1] if lo else None


def translate_aliases(requests, alias_table, table):
    """Carry the alias addresses of ``requests`` (written for ``alias_table``'s ROM) over to
    ``table``'s ROM by rank. Return (requests, problems)."""
    src_anchors, dst_anchors = _anchors(alias_table), _anchors(table)
    out, problems = [], []
    for key, name, address in requests:
        if address is None:
            out.append((key, name, address))
            continue
        src = sorted(e[0] for e in alias_table.get(name, ()))
        dst = sorted(e[0] for e in table.get(name, ()))
        if address not in src:
            problems.append("%s: %s has no entry at 0x%08X in the alias sym file" % (key, name, address))
            continue
        if len(src) != len(dst):
            problems.append("%s: %s occurs %d times in the alias sym file and %d in the target"
                            % (key, name, len(src), len(dst)))
            continue
        moved = dst[src.index(address)]
        before_src, before_dst = _anchor_before(src_anchors, address), _anchor_before(dst_anchors, moved)
        if before_src != before_dst:
            problems.append("%s: carried to 0x%08X, but the symbol before it is %s there and %s in the "
                            "alias sym file" % (key, moved, before_dst, before_src))
            continue
        out.append((key, name, moved))
    return out, problems


def resolve(requests, table):
    """Look the requests up. Return (entries, problems); problems is a list of strings.

    ``requests`` is what read_names returns; a bare name string is also accepted.
    Each entry is (key, address, size, scope, original name or None for a plain name).
    """
    entries = []
    missing = []
    ambiguous = []
    bad_alias = []
    for request in requests:
        key, name, address = (request, request, None) if isinstance(request, str) else request
        found = table.get(name)
        if not found:
            missing.append(name)
        elif address is None:
            if len(found) > 1:
                where = ", ".join("0x%08X" % a for a, _, _ in found)
                ambiguous.append("%s (%s; request one as 'alias = %s@0xADDRESS')" % (name, where, name))
            else:
                addr, size, scope = found[0]
                entries.append((key, addr, size, scope, None))
        else:
            match = [e for e in found if e[0] == address]
            if not match:
                where = ", ".join("0x%08X" % a for a, _, _ in found)
                bad_alias.append("%s: %s has no entry at 0x%08X (it is at %s)" % (key, name, address, where))
            elif key in table:
                bad_alias.append("%s: alias is itself a name in the sym file" % key)
            else:
                addr, size, scope = match[0]
                entries.append((key, addr, size, scope, name))
    problems = []
    if missing:
        problems.append("missing from sym file (%d): %s" % (len(missing), ", ".join(missing)))
    if ambiguous:
        problems.append("ambiguous, more than one address (%d): %s" % (len(ambiguous), "; ".join(ambiguous)))
    if bad_alias:
        problems.append("bad alias (%d): %s" % (len(bad_alias), "; ".join(bad_alias)))
    return entries, problems


def sha1_of(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def render(entries, sym_name, sym_sha1, pret_commit, source_commit, game_code, revision, rom_sha1, rom_label):
    width = max(len(e[0]) for e in entries) + 2
    out = []
    out.append("# GENERATED FILE. Do not edit by hand: re-run tools/gen_symbols.py.")
    out.append("#")
    out.append("# Addresses come from the pret decompilation symbol file, not from memory or wikis.")
    out.append("#   Source sym file:       %s" % sym_name)
    out.append("#   Sym file SHA-1:        %s" % sym_sha1)
    out.append("#   pret commit (sym):     %s" % pret_commit)
    if source_commit:
        out.append("#   pret commit (source):  %s" % source_commit)
    out.append("#   Target ROM:            %s" % rom_label)
    out.append("#   Game code / revision:  %s / %s" % (game_code, revision))
    out.append("#   Target ROM SHA-1:      %s" % rom_sha1)
    out.append("#")
    out.append("# Notes:")
    out.append("# - SYMBOLS maps name -> (address, size). size is None when the sym file gives 0.")
    out.append("# - A trailing comment shows the sym scope: 'g' global, 'l' file-local (static).")
    out.append("#   An alias (a name that occurs at several addresses, requested by address) also")
    out.append("#   names the original symbol: '# l HandleInputChooseAction'.")
    out.append("# - Save blocks move in RAM: read through gSaveBlock1Ptr / gSaveBlock2Ptr /")
    out.append("#   gPokemonStoragePtr every time. Never cache what they point at.")
    out.append("# - Functions (addresses 0x08......) are Thumb. A function pointer stored in RAM")
    out.append("#   (for example gMain.callback2) has bit 0 set, so compare it with address | 1.")
    out.append("")
    out.append("SOURCE_SYM_FILE = %r" % sym_name)
    out.append("SOURCE_SYM_SHA1 = %r" % sym_sha1)
    out.append("PRET_COMMIT = %r" % pret_commit)
    out.append("PRET_SOURCE_COMMIT = %r" % (source_commit or None))
    out.append("GAME_CODE = %r" % game_code)
    out.append("REVISION = %d" % revision)
    out.append("ROM_SHA1 = %r" % rom_sha1)
    out.append("")
    out.append("SYMBOLS = {")
    for name, addr, size, scope, original in entries:
        key = ('"%s":' % name).ljust(width + 3)
        size_txt = "0x%X" % size if size else "None"
        note = " %s" % original if original else ""
        out.append("    %s(0x%08X, %s),  # %s%s" % (key, addr, size_txt, scope, note))
    out.append("}")
    out.append("")
    return "\n".join(out)


def git_head(directory):
    try:
        res = subprocess.run(
            ["git", "-C", directory, "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True,
        )
    except (OSError, subprocess.CalledProcessError) as e:
        raise ValueError("cannot read git HEAD of %s: %s" % (directory, e))
    return res.stdout.strip()


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--sym", required=True, help="pret .sym file")
    p.add_argument("--names", required=True, help="text file: one symbol name per line, # comments")
    p.add_argument("--out", required=True, help="Python module to write")
    p.add_argument("--alias-sym", help="the sym file the names file's alias addresses were written for, "
                   "when it is not --sym (they are carried over by rank, and checked)")
    p.add_argument("--pret-commit", help="commit hash of the pret branch the sym file came from "
                   "(default: git HEAD of the sym file's directory)")
    p.add_argument("--source-commit", help="commit hash of the pret source tree it was built from (optional)")
    p.add_argument("--game-code", required=True, help="ROM game code, e.g. BPRE")
    p.add_argument("--revision", required=True, type=int, help="ROM revision number, e.g. 0")
    p.add_argument("--rom-sha1", required=True, help="SHA-1 of the target ROM")
    p.add_argument("--rom-label", default="Pokemon FireRed (US) v1.0", help="human-readable ROM name")
    args = p.parse_args(argv)

    try:
        rom_sha1 = args.rom_sha1.lower()
        if not _HEX40.match(rom_sha1):
            raise ValueError("--rom-sha1 must be 40 hex characters")
        pret_commit = args.pret_commit or git_head(os.path.dirname(os.path.abspath(args.sym)))
        for label, value in (("--pret-commit", pret_commit), ("--source-commit", args.source_commit)):
            if value is not None and not _HEX40.match(value):
                raise ValueError("%s must be a 40-character lowercase hex commit hash: %r" % (label, value))

        table = parse_sym(args.sym)
        names = read_names(args.names)
        if not names:
            raise ValueError("%s lists no symbols" % args.names)
        problems = []
        if args.alias_sym:
            names, problems = translate_aliases(names, parse_sym(args.alias_sym), table)
        entries, more = resolve(names, table)
        problems += more
        if problems:
            for line in problems:
                print("error: " + line, file=sys.stderr)
            print("error: nothing written", file=sys.stderr)
            return 1

        text = render(entries, os.path.basename(args.sym), sha1_of(args.sym), pret_commit,
                      args.source_commit, args.game_code, args.revision, rom_sha1, args.rom_label)
        out_dir = os.path.dirname(os.path.abspath(args.out))
        os.makedirs(out_dir, exist_ok=True)
        tmp = args.out + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, args.out)
    except (OSError, ValueError) as e:
        print("error: %s" % e, file=sys.stderr)
        return 2

    print("wrote %d symbols to %s" % (len(entries), args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
