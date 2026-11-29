"""Encoder, mon editor and state patcher for synthetic party structures.

Written from pret include/pokemon.h and src/pokemon.c, not from harness/gen3/party.py: the
substruct order table is parsed out of pokemon.c's SUBSTRUCT_CASE lines at import.
"""
import re, struct, zlib
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
_SRC = (ROOT / "vendor/pret/pokefirered/src/pokemon.c").read_text()
# SUBSTRUCT_CASE(n, v1, v2, v3, v4): the slot each of substruct types 0..3 is stored in.
ORDERS = {int(n): tuple(int(x) for x in rest) for n, *rest in
          re.findall(r"SUBSTRUCT_CASE\(\s*(\d+),(\d+),(\d+),(\d+),(\d+)\)", _SRC)}

def encode_mon(*, personality, ot_id, species, level, hp, max_hp, stats=(10, 10, 10, 10, 10), status=0,
               nickname=b"\xBD\xC2\xBB\xCC\xC7\xBB\xC8\xBE\xBF\xCC", ot_name=b"\xCC\xBF\xBE\xFF\xFF\xFF\xFF",
               language=2, item=0, exp=0, pp_bonuses=0, friendship=70, moves=(), pps=(),
               ability_num=0, is_egg=False, ivs=(0, 0, 0, 0, 0, 0), evs=(0,)*6, bad_egg_flag=False):
    moves = tuple(moves) + (0,) * (4 - len(moves)); pps = tuple(pps) + (0,) * (4 - len(pps))
    g = struct.pack("<HHIBBH", species, item, exp, pp_bonuses, friendship, 0)
    a = struct.pack("<4H4B", *moves, *pps)
    e = struct.pack("<12B", *evs, 0, 0, 0, 0, 0, 0)
    word = 0
    for i, iv in enumerate(ivs): word |= (iv & 31) << (5 * i)
    word |= int(is_egg) << 30 | (ability_num & 1) << 31
    m = struct.pack("<BBHI", 0, 0, 0x0A00 | level, word) + b"\x00" * 4
    subs = [g, a, e, m]
    order = ORDERS[personality % 24]
    secure = bytearray(48)
    for kind, slot in enumerate(order): secure[slot * 12:(slot + 1) * 12] = subs[kind]
    checksum = sum(struct.unpack("<24H", bytes(secure))) & 0xFFFF
    key = (personality ^ ot_id) & 0xFFFFFFFF
    enc = struct.pack("<12I", *(w ^ key for w in struct.unpack("<12I", bytes(secure))))
    flags = (1 if bad_egg_flag else 0) | 2
    box = struct.pack("<II10sBB7sBHH", personality, ot_id, nickname.ljust(10, b"\xFF")[:10], language, flags,
                      ot_name, 0, checksum, 0) + enc
    assert len(box) == 80
    return box + struct.pack("<IBBH6H", status, level, 0, hp, max_hp, *stats)

def png_patch(data, edits):
    """Return a copy of an mGBA PNG state with bytes at EWRAM addresses replaced."""
    out, pos = bytearray(data[:8]), 8
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if kind == b"gbAs":
            raw = bytearray(zlib.decompress(body))
            for addr, blob in edits.items():
                assert 0x02000000 <= addr < 0x02040000
                raw[0x21000 + addr - 0x02000000:0x21000 + addr - 0x02000000 + len(blob)] = blob
            body = zlib.compress(bytes(raw), 9); length = len(body)
        out += struct.pack(">I4s", length, kind) + body + struct.pack(">I", zlib.crc32(kind + body))
        pos += 12 + (struct.unpack(">I", data[pos:pos + 4])[0])
    return bytes(out)

def edit_mon(raw, *, secure_edits=(), plain_edits=()):
    """Decrypt a real 100-byte mon with the right order, apply edits, fix checksum, re-encrypt.
    secure_edits: (kind, offset, bytes) with kind 0 Growth, 1 Attacks, 2 EVs, 3 Misc."""
    raw = bytearray(raw)
    personality, ot_id = struct.unpack_from("<II", raw, 0)
    key = (personality ^ ot_id) & 0xFFFFFFFF
    sec = bytearray(struct.pack("<12I", *(w ^ key for w in struct.unpack("<12I", bytes(raw[32:80])))))
    order = ORDERS[personality % 24]
    for kind, off, blob in secure_edits:
        at = order[kind] * 12 + off
        sec[at:at + len(blob)] = blob
    raw[28:30] = struct.pack("<H", sum(struct.unpack("<24H", bytes(sec))) & 0xFFFF)
    raw[32:80] = struct.pack("<12I", *(w ^ key for w in struct.unpack("<12I", bytes(sec))))
    for off, blob in plain_edits:
        raw[off:off + len(blob)] = blob
    return bytes(raw)
