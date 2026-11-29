"""Collect wild Pokemon from Route 1 encounters (how tests/fixtures/party/wild_sample.json was made).

Usage: python collect_wild.py FIRST_TRIAL LAST_TRIAL OUT.json   (run from the project root)

Each trial loads states/firered/fx_route1_overworld.state, idles a trial-dependent number of
frames (so the game's RNG differs), walks UP/DOWN in the grass until a wild battle starts, waits
for the battle structures to fill, and records gEnemyParty[0] and gBattleMons[1] raw.
"""
import json
import random
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from harness.core.interfaces import Button  # noqa: E402
from harness.emu.bridge import MgbaBridge  # noqa: E402
from harness.gen3 import party as P  # noqa: E402
from harness.gen3.profiles import profile_for  # noqa: E402

first, last, out_path = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
b = MgbaBridge(ROOT / "Pokemon Fire Red.gba")
p = profile_for(b)
MAIN = p.symbol("gMain")
out = []
for trial in range(first, last):
    b.load_state(ROOT / "states/firered/fx_route1_overworld.state")
    b.step(random.Random(trial).randrange(0, 3000))
    for i in range(80):
        b.press(Button.UP if i % 2 == 0 else Button.DOWN, 12, 12)
        if b.read8(MAIN + 0x439) & 2:  # gMain.inBattle
            break
    else:
        continue
    for _ in range(900):
        b.step(1)
        if b.read8(p.symbol("gBattlersCount")) >= 2:
            bm = b.read_range(p.symbol("gBattleMons") + P.BATTLE_MON_SIZE, P.BATTLE_MON_SIZE)
            ep = b.read_range(p.symbol("gEnemyParty"), 100)
            if struct.unpack_from("<H", bm, 0)[0] and struct.unpack_from("<I", bm, P.BM_PERSONALITY)[0] == struct.unpack_from("<I", ep, 0)[0]:
                break
    else:
        continue
    b.step(120)
    out.append(dict(trial=trial, party=b.read_range(p.symbol("gEnemyParty"), 100).hex(),
                    battler=b.read_range(p.symbol("gBattleMons") + P.BATTLE_MON_SIZE, P.BATTLE_MON_SIZE).hex()))
json.dump(out, open(out_path, "w"))
print(len(out), "samples")
