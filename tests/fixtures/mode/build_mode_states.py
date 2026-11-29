"""Build the extra save states the mode reader's tests start from (WP2.4b).

    .venv/bin/python tests/fixtures/mode/build_mode_states.py

Every state is played from ``states/firered/s5_viridian_pokedex.state`` through
``Gen3Adapter.act`` (the harness's own press-and-settle), so the emulator reproduces it
exactly; two are patched in RAM first, as ``tests/fixtures/party/codec.py`` does, where
reaching the situation by play would take hundreds of battles. Each stage asserts where it
ended up. About 30 s.

- ``mode_wild_pidgey``: Route 1, a wild PIDGEY battle at the action menu, with 5 Poké Balls
  and a Potion (catching, the bag and the summary screen in battle, the Pokédex page, the
  nickname question and the naming screen).
- ``mode_two_mons``: the same Pidgey caught with the second ball (no nickname); standing
  free in Route 1's grass with CHARMANDER and PIDGEY.
- ``mode_low_hp_battle``: from ``mode_two_mons``, both Pokémon patched to 1 HP (the
  party struct's plain ``hp`` field, no checksum covers it), then a wild battle at the
  action menu: CHARMANDER faints first ("Use next POKéMON?", the forced switch), then
  PIDGEY (out of usable Pokémon, white out).
- ``mode_learn_move_battle``: from s5, CHARMANDER patched to Lv 12 one experience point
  short of Lv 13, knowing SCRATCH, GROWL, EMBER and TACKLE (a fourth move, so METAL CLAW at
  Lv 13 needs one forgotten), then a wild battle at the action menu.

Navigation uses the shortest-path helper of tests/fixtures/reader/build_reader_states.py.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
for path in (ROOT, ROOT / "tools", ROOT / "tests" / "fixtures" / "reader", ROOT / "tests" / "fixtures" / "party"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import build_reader_states as brs  # noqa: E402
import codec  # noqa: E402  (tests/fixtures/party/codec.py: png_patch, edit_mon)
from harness.core.interfaces import Button, Press, Scenario  # noqa: E402

STATES = ROOT / "states" / "firered"
ROM = ROOT / "Pokemon Fire Red.gba"
A, B, UP, DOWN, LEFT, RIGHT = Button.A, Button.B, Button.UP, Button.DOWN, Button.LEFT, Button.RIGHT
GRASS = ((12, 6), (12, 7))           # two Route 1 tall-grass tiles near Viridian City

# struct Pokemon (include/pokemon.h): plain fields after the 80-byte BoxPokemon
MON_LEVEL, MON_HP = 0x54, 0x56
MON_SIZE = 100
MOVE_SCRATCH, MOVE_GROWL, MOVE_EMBER, MOVE_TACKLE = 10, 45, 52, 33   # include/constants/moves.h
GROWTH_MEDIUM_SLOW = 3               # Charmander's growth rate (include/constants/pokemon.h)
EXP_TABLE_STRIDE = 101 * 4           # gExperienceTables: u32[GROWTH_COUNT][MAX_LEVEL + 1]


def act(ad, *buttons):
    for button in buttons:
        ad.act([Press(button, 1)])
    return ad.observe()


def facts(ad):
    return ad.observe().facts


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def go(ad, target, cap=200):
    """Walk to ``target`` on the current map; False if something else (a battle) took over."""
    for _ in range(cap):
        f = facts(ad)
        if (f["x"], f["y"]) == tuple(target):
            return True
        steps = brs.plan(ad.bridge, (f["x"], f["y"]), tuple(target))
        check(steps, f"no path to {target}")
        o = act(ad, steps[0])
        if o.facts["mode"] != "overworld":
            return False
    raise AssertionError(f"did not reach {target}")


def to_route1(ad):
    w, h, _ = brs.grid(ad.bridge)
    go(ad, (23, h - 1))
    for _ in range(5):
        if tuple(facts(ad)["map"]) == (3, 19):
            return
        act(ad, DOWN)
    raise AssertionError("did not reach Route 1")


def find_battle(ad, cap=80):
    """Pace between two grass tiles until a wild battle starts; then A to the action menu."""
    for i in range(cap):
        if not go(ad, GRASS[i % 2]):
            break
    else:
        raise AssertionError("no wild battle")
    for _ in range(10):
        if facts(ad)["mode_detail"] == "battle_action_menu":
            return
        act(ad, A)
    raise AssertionError("never reached the action menu")


def patch_party(ad, edits):
    """Replace party bytes: ``edits`` maps (slot, offset) to bytes, applied to the saved state."""
    sym = ad.profile.symbol("gPlayerParty")
    data = ad.bridge.state_bytes()
    ad.bridge.load_state_bytes(codec.png_patch(data, {sym + slot * MON_SIZE + off: blob
                                                      for (slot, off), blob in edits.items()}))


def save(ad, name, shows):
    path = HERE / f"{name}.state"
    ad.bridge.save_state(path)
    f = facts(ad)
    print(f"  {name}: map {f['map']} ({f['x']},{f['y']}) {f['mode_detail']}: {shows}", flush=True)


def stage_wild_pidgey(ad):
    ad.start(Scenario("s5", "s5", STATES / "s5_viridian_pokedex.state", None, 1), 0)
    to_route1(ad)
    find_battle(ad)
    foes = [x["species"] for x in facts(ad)["battle"]["battlers"] if x["side"] == "opponent"]
    check(foes == ["Pidgey"], f"the first battle is not a Pidgey: {foes}")
    save(ad, "mode_wild_pidgey", "wild Pidgey battle at the action menu, 5 Poké Balls")


def stage_two_mons(ad):
    for _ in range(5):                               # BAG, POKé BALLS pocket, USE
        f = facts(ad)
        if f["mode"] != "battle":
            break
        if f["mode_detail"] == "battle_action_menu":
            act(ad, RIGHT, A, RIGHT, RIGHT, A, A)
        while facts(ad)["mode_detail"] in ("battle_message", "pokedex"):
            act(ad, A)
        if facts(ad)["mode_detail"] == "battle_yes_no":   # nickname: NO
            act(ad, B)
            while facts(ad)["mode"] == "battle":
                act(ad, A)
    f = facts(ad)
    check(f["mode"] == "overworld" and len(f["party"]) == 2, f"not caught: {f['mode_detail']} party {len(f['party'])}")
    save(ad, "mode_two_mons", "Route 1 grass with Charmander and the Pidgey caught")


def stage_low_hp_battle(ad):
    ad.start(Scenario("t", "t", HERE / "mode_two_mons.state", None, 1), 0)
    patch_party(ad, {(0, MON_HP): struct.pack("<H", 1), (1, MON_HP): struct.pack("<H", 1)})
    ad.start(Scenario("t", "t", _scratch(ad), None, 1), 0)
    find_battle(ad)
    check([m["hp"] for m in facts(ad)["party"]] == [1, 1], "patch did not hold")
    save(ad, "mode_low_hp_battle", "wild battle, Charmander and Pidgey at 1 HP")


def stage_learn_move_battle(ad):
    ad.start(Scenario("s5", "s5", STATES / "s5_viridian_pokedex.state", None, 1), 0)
    b, p = ad.bridge, ad.profile
    exp13 = b.read32(p.symbol("gExperienceTables") + GROWTH_MEDIUM_SLOW * EXP_TABLE_STRIDE + 13 * 4)
    raw = b.read_range(p.symbol("gPlayerParty"), MON_SIZE)
    mon = codec.edit_mon(raw, secure_edits=[
        (0, 4, struct.pack("<I", exp13 - 1)),                                          # Growth: experience
        (1, 0, struct.pack("<4H", MOVE_SCRATCH, MOVE_GROWL, MOVE_EMBER, MOVE_TACKLE)),  # Attacks: moves
        (1, 8, bytes([35, 40, 25, 35])),                                                # Attacks: PP
    ], plain_edits=[(MON_LEVEL, bytes([12]))])
    patch_party(ad, {(0, 0): mon})
    ad.start(Scenario("t", "t", _scratch(ad), None, 1), 0)
    to_route1(ad)
    find_battle(ad)
    f = facts(ad)
    check(f["party"][0]["level"] == 12 and len(f["party"][0]["moves"]) == 4, "patch did not hold")
    save(ad, "mode_learn_move_battle", "wild battle, Charmander Lv 12 one point short of Lv 13, four moves")


def _scratch(ad):
    """Save the patched emulator to a temporary file so that ``start`` (which loads a path)
    runs its usual settle from it."""
    path = HERE / "_patched.tmp.state"
    ad.bridge.save_state(path)
    return path


def main():
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    ad = Gen3Adapter(MgbaBridge(ROM))
    try:
        for stage in (stage_wild_pidgey, stage_two_mons, stage_low_hp_battle, stage_learn_move_battle):
            print(stage.__name__, flush=True)
            stage(ad)
    finally:
        (HERE / "_patched.tmp.state").unlink(missing_ok=True)


if __name__ == "__main__":
    main()
