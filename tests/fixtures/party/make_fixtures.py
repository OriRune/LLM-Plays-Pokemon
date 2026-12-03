"""Build states.json and party6.state (run from the project root, needs the ROM).

    .venv/bin/python tests/fixtures/party/make_fixtures.py

states.json: raw gPlayerParty, gEnemyParty, battle structures and the ROM table entries the
decoder reads, captured from states/firered/*.state. party6.state: fx_start_menu patched so the
party is six Pokemon (RAM bytes edited in the state file; the game's own party menu and summary
screens then draw them, which is how the decoder was checked by eye):

  slot 0  the real Charmander, PP Ups 3/2/1 on its three moves, poisoned
  slot 1-5  wild structures from wild_sample.json with personality % 24 = 9, 17, 23, 5, 12,
            status sleep (3 turns), burn, paralysis, bad poison, freeze; slot 2 gets a new
            nickname; slot 5 is turned into an egg (Misc isEgg bit, checksum recomputed)
"""
import json
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
from codec import ORDERS, edit_mon, png_patch  # noqa: E402
from harness.emu.bridge import MgbaBridge  # noqa: E402
from harness.gen3 import party as P  # noqa: E402
from harness.gen3.profiles import profile_for  # noqa: E402

STATES = ["s1_bedroom", "s3_lab_starter_chosen", "fx_rival_battle_menu", "s4_lab_after_rival",
          "fx_wild_battle_menu", "fx_battle_move_menu", "fx_wild_battle_message", "fx_start_menu",
          "fx_party_menu"]

b = MgbaBridge(ROOT / "Pokemon Fire Red.gba")
p = profile_for(b)
MOVES, SPECIES = P._sym(p, "gBattleMoves"), P._sym(p, "gSpeciesInfo")


def capture(name):
    b.load_state(ROOT / f"states/firered/{name}.state")
    return dict(
        party_count=b.read8(p.symbol("gPlayerPartyCount")),
        party=b.read_range(p.symbol("gPlayerParty"), 600).hex(),
        enemy_party=b.read_range(p.symbol("gEnemyParty"), 600).hex(),
        battlers_count=b.read8(p.symbol("gBattlersCount")),
        type_flags=b.read32(p.symbol("gBattleTypeFlags")),
        battle_mons=b.read_range(p.symbol("gBattleMons"), 0x160).hex(),
        party_indexes=b.read_range(P._sym(p, "gBattlerPartyIndexes"), 8).hex(),
        positions=b.read_range(P._sym(p, "gBattlerPositions"), 4).hex(),
        absent=b.read8(P._sym(p, "gAbsentBattlerFlags")),
        disable_structs=b.read_range(P._sym(p, "gDisableStructs"), 0x70).hex())     # since WP7.36


states = {n: capture(n) for n in STATES}
wild = json.load(open(HERE / "wild_sample.json"))["samples"]
b.load_state(ROOT / "states/firered/fx_start_menu.state")
mine = b.read_range(p.symbol("gPlayerParty"), 100)
mons = [edit_mon(mine, secure_edits=[(0, 8, bytes([0x1B]))], plain_edits=[(0x50, struct.pack("<I", 0x8))])]
for i, order in enumerate((9, 17, 23, 5, 12)):
    raw = bytes.fromhex(next(s["party"] for s in wild
                             if int.from_bytes(bytes.fromhex(s["party"])[:4], "little") % 24 == order))
    edits = [(0x50, struct.pack("<I", (0x3, 0x10, 0x40, 0x80, 0x20)[i]))]
    if i == 1:
        edits.append((8, b"\xBB\xC4\xC8\xC7\xBF\xFF\xFF\xFF\xFF\xFF"))
    mons.append(edit_mon(raw, plain_edits=edits))
personality, ot_id = struct.unpack_from("<II", mons[5], 0)
key = (personality ^ ot_id) & 0xFFFFFFFF
sec = struct.pack("<12I", *(w ^ key for w in struct.unpack("<12I", mons[5][32:80])))
at = ORDERS[personality % 24][3] * 12 + 4
word = struct.unpack_from("<I", sec, at)[0] | (1 << 30)
mons[5] = edit_mon(mons[5], secure_edits=[(3, 4, struct.pack("<I", word))])
data = (ROOT / "states/firered/fx_start_menu.state").read_bytes()
(HERE / "party6.state").write_bytes(png_patch(data, {p.symbol("gPlayerParty"): b"".join(mons),
                                                     p.symbol("gPlayerPartyCount"): bytes([6])}))
b.load_state(HERE / "party6.state")
states["party6"] = dict(party_count=6, party=b.read_range(p.symbol("gPlayerParty"), 600).hex(),
                        enemy_party="00" * 600, battlers_count=0, type_flags=0, battle_mons="00" * 0x160,
                        party_indexes="00" * 8, positions="00" * 4, absent=0)

# ROM table entries for every species and move any captured structure mentions
tables = P.RomTables(b, p)
moves, species = set(), set()
wild_raw = [bytes.fromhex(s["party"]) for s in wild]
for st in states.values():
    for key_ in ("party", "enemy_party"):
        wild_raw += [bytes.fromhex(st[key_])[i * 100:(i + 1) * 100] for i in range(6)]
for raw in wild_raw:
    m = P.decode_mon(raw, 0, p, tables)
    if m.state == "ok":
        species.add(m.species_id)
        moves.update(x.id for x in m.moves)
json.dump(dict(
    how="Captured by make_fixtures.py from states/firered/*.state and party6.state. rom: raw bytes of the "
        "gBattleMoves (12 bytes) and gSpeciesInfo (28 bytes) entries the structures use, keyed by id.",
    states=states,
    rom=dict(moves={str(i): b.read_range(MOVES + i * 12, 12).hex() for i in sorted(moves)},
             species={str(i): b.read_range(SPECIES + i * 28, 28).hex() for i in sorted(species)})),
    open(HERE / "states.json", "w"))
print("wrote states.json and party6.state;", len(species), "species,", len(moves), "moves")
