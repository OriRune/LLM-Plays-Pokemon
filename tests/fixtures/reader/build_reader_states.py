"""Rebuild the reader's fixture states and RAM dumps (WP2.2).

    .venv/bin/python tests/fixtures/reader/build_reader_states.py
        Play the stages below from the committed states in states/firered/, write
        each state to tests/fixtures/reader/<name>.state, then write the RAM dumps.
    .venv/bin/python tests/fixtures/reader/build_reader_states.py --dumps-only
        Only rewrite dumps/<name>.json.gz for every state in states/firered/ and here.

The emulator is deterministic, so a rebuild gives the same states as long as the
states in states/firered/ are unchanged. Each stage asserts where it ended up.

Stages (each starts from a committed state, or from the previous stage's output):

- ``r1_potion``: from fx_route1_overworld, walk Route 1 (fighting what jumps out) to
  the Pokémon Mart clerk and take his free Potion. Bag: Potion x1.
- ``viridian_mart_parcel``: on to Viridian City, heal at the Pokémon Center, enter
  the Mart; the clerk's scene gives Oak's Parcel. Standing free in the Mart.
- ``lab_with_parcel``: back down Route 1 and into Oak's lab, parcel in the bag,
  standing free inside the door. The Pokédex scene has not started.
- ``lab_pokedex``: talk to Oak: the parcel is taken, the Pokédex and 5 Poké Balls
  given. Standing free below Oak when the scene ends.
- ``viridian_pokedex``: back to Viridian City, standing free at the south entrance
  facing north, with the Pokédex (a candidate S5 start).
- ``viridian_mart_shopping``: into the Viridian Mart; buy 2 Potions and 1 Antidote.
- ``rival_lost``: from fx_rival_battle_menu, use GROWL every turn until Charmander
  faints; the game heals the party and the scene ends as after a win.
- ``bedroom_options_changed``: from s1_bedroom, set every option away from the one it
  had: text MID, battle scene ON, style SET, sound STEREO, button mode LR, frame TYPE3.

Navigation is a shortest-path search over the live map grid (collision bits, one-way
ledges, tall grass made expensive, other characters avoided), replanned every step.
These RAM reads are scripting aids and are not the reader under test. Addresses are
from vendor/pret/pokefirered-symbols/pokefirered.sym or the generated symbol table; struct layouts from pret's
include/global.fieldmap.h and src/fieldmap.c.
"""
from __future__ import annotations

import argparse
import gzip
import heapq
import json
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
for path in (ROOT, ROOT / "tools"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import build_states as bs  # noqa: E402  (tools/build_states.py: Game, waits, menus)
from harness.core.interfaces import Button as K  # noqa: E402

STATES = ROOT / "states" / "firered"
ROM = ROOT / "Pokemon Fire Red.gba"
DUMPS = HERE / "dumps"

VMAP = bs.SYMBOLS["VMap"][0]  # VMap (src/fieldmap.c): s32 Xsize, s32 Ysize, u16 *map
G_MAP_HEADER = 0x02036DFC  # gMapHeader: const struct MapLayout *mapLayout at +0
OBJECT_EVENTS = 0x02036E38  # gObjectEvents[16], struct ObjectEvent 0x24 bytes
MAP_OFFSET = 7  # include/fieldmap.h: VMap and object coordinates are map coords + 7
NUM_METATILES_IN_PRIMARY = 640
MB_TALL_GRASS = 0x02
LEDGES = {0x38: (1, 0), 0x39: (-1, 0), 0x3A: (0, -1), 0x3B: (0, 1)}  # MB_JUMP_EAST/WEST/NORTH/SOUTH
DIRS = {(0, -1): K.UP, (0, 1): K.DOWN, (-1, 0): K.LEFT, (1, 0): K.RIGHT}
OAK_MOVE_MENU = bs.cb("OakOldManHandleInputChooseMove")  # src/battle_controller_oak_old_man.c


# --- navigation ----------------------------------------------------------------------

def grid(b):
    """(width, height, cell) for the current map; cell(x, y) -> (collision, behavior)."""
    xs, ys, ptr = struct.unpack("<iiI", b.read_range(VMAP, 12))
    raw = struct.unpack(f"<{xs * ys}H", b.read_range(ptr, xs * ys * 2))
    layout = b.read32(G_MAP_HEADER)
    primary, secondary = struct.unpack("<II", b.read_range(layout + 0x10, 8))  # MapLayout tilesets
    attrs = (b.read32(primary + 0x14), b.read32(secondary + 0x14))  # Tileset.metatileAttributes
    cache = {}

    def behavior(mt):
        if mt not in cache:
            base, index = (attrs[0], mt) if mt < NUM_METATILES_IN_PRIMARY else (attrs[1], mt - NUM_METATILES_IN_PRIMARY)
            cache[mt] = b.read32(base + index * 4) & 0x1FF  # METATILE_ATTRIBUTE_BEHAVIOR
        return cache[mt]

    def cell(x, y):
        v = raw[(x + MAP_OFFSET) + (y + MAP_OFFSET) * xs]
        return (v >> 10) & 3, behavior(v & 0x3FF)  # MAPGRID_COLLISION_MASK, METATILE_ID_MASK
    return xs - 2 * MAP_OFFSET - 1, ys - 2 * MAP_OFFSET, cell


def characters(b):
    """Tiles held by other characters: current and previous coords of active object events."""
    out = set()
    for i in range(16):
        d = b.read_range(OBJECT_EVENTS + i * 0x24, 0x24)
        if d[0] & 1 and not d[2] & 1:  # active, not isPlayer
            cx, cy, px, py = struct.unpack_from("<hhhh", d, 0x10)
            out |= {(cx - MAP_OFFSET, cy - MAP_OFFSET), (px - MAP_OFFSET, py - MAP_OFFSET)}
    return out


def character_from(b, start):
    """Current tile of the character whose map template put it at ``start``."""
    for i in range(16):
        d = b.read_range(OBJECT_EVENTS + i * 0x24, 0x24)
        if d[0] & 1 and not d[2] & 1:
            ix, iy, cx, cy = struct.unpack_from("<hhhh", d, 0x0C)
            if (ix - MAP_OFFSET, iy - MAP_OFFSET) == tuple(start):
                return cx - MAP_OFFSET, cy - MAP_OFFSET
    return None


def plan(b, start, goal, grass_cost=6):
    """Cheapest list of direction buttons from start to goal, or None."""
    w, h, cell = grid(b)
    blocked = characters(b)
    dist, prev, queue = {start: 0}, {}, [(0, start)]
    while queue:
        d, p = heapq.heappop(queue)
        if p == goal:
            break
        if d > dist[p]:
            continue
        for (dx, dy), button in DIRS.items():
            nx, ny = p[0] + dx, p[1] + dy
            if not (0 <= nx < w and 0 <= ny < h):
                continue
            collision, behavior = cell(nx, ny)
            if behavior in LEDGES:
                if LEDGES[behavior] != (dx, dy):
                    continue
                nx, ny = nx + dx, ny + dy  # hop over the ledge
                if not (0 <= nx < w and 0 <= ny < h) or cell(nx, ny)[0]:
                    continue
            elif collision or (nx, ny) in blocked:
                continue
            cost = d + 1 + (grass_cost if cell(nx, ny)[1] == MB_TALL_GRASS else 0)
            if cost < dist.get((nx, ny), 1 << 30):
                dist[(nx, ny)], prev[(nx, ny)] = cost, (p, button)
                heapq.heappush(queue, (cost, (nx, ny)))
    if goal not in dist:
        return None
    steps, p = [], goal
    while p != start:
        p, button = prev[p]
        steps.append(button)
    return steps[::-1]


def settle(g, cap=600):
    """Wait until the player is free; press A through anything that locks the field
    on the way (a wild battle is fought with the first move, text is advanced)."""
    for _ in range(cap):
        if g.free():
            return
        if g.in_battle():
            g.press_until(K.A, g.free, 400, "end of a battle")
            g.check(g.b.read8(bs.BATTLE_OUTCOME) == bs.B_OUTCOME_WON, "a battle on the way was not won")
            continue
        if g.script_waits_for_button():
            g.press(K.A)
            continue
        g.step(1)
    g.fail("player never came free")


def go(g, target, cap=400):
    for _ in range(cap):
        x, y = g.pos()[:2]
        if (x, y) == tuple(target):
            return
        steps = plan(g.b, (x, y), tuple(target))
        if not steps:
            g.fail(f"no path from {(x, y)} to {target}")
        g.press(steps[0])
        settle(g)
    g.fail(f"did not reach {target}")


def leave(g, button, group, num, cap=20):
    """Press toward a map edge or door until free on map group.num."""
    for _ in range(cap):
        if g.pos()[2:] == (group, num) and g.free():
            return
        g.press(button)
        settle(g)
    g.fail(f"did not arrive on map {group}.{num}")


def talk(g, start, cap=60):
    """Stand next to the character that started at ``start``, face it, press A."""
    for _ in range(cap):
        npc = character_from(g.b, start)
        g.check(npc is not None, f"no character from {start} on screen")
        x, y = g.pos()[:2]
        d = (npc[0] - x, npc[1] - y)
        if d in DIRS:
            g.press(DIRS[d])  # turns only: the character blocks the step
            g.wait(lambda: g.free() or g.fields_locked(), 60, "turn")
            if character_from(g.b, start) == npc:
                g.press(K.A)
                g.step(10)
                if g.fields_locked() or g.printing():
                    return
            continue
        options = [plan(g.b, (x, y), (npc[0] - dx, npc[1] - dy)) for dx, dy in DIRS]
        options = [o for o in options if o]
        if not options:
            g.step(30)
            continue
        g.press(min(options, key=len)[0])
        settle(g)
    g.fail(f"could not talk to the character from {start}")


def a_through(g, cap=300):
    """Advance a script with A until the player is free."""
    g.press_until(K.A, g.free, cap, "end of the script")


def watch_script(g, cap=6000):
    """Run a cutscene frame by frame, pressing A only when the script waits for a
    button or a yes/no box is up, until the player is free."""
    for i in range(cap):
        if i > 30 and g.free():
            return
        if g.script_waits_for_button() or g.has_task(bs.TASK_YES_NO) or (g.printing() and i % 40 == 39):
            g.press(K.A)
        else:
            g.step(1)
    g.fail("cutscene did not end")


# --- stages ----------------------------------------------------------------------------

def stage_r1_potion(g):
    g.b.load_state(STATES / "fx_route1_overworld.state")
    go(g, (7, 28))  # the clerk starts at (6,28) and wanders
    talk(g, (6, 28))
    a_through(g)
    g.expect(3, 19, party=1)
    g.save("r1_potion", "Route 1, just after the Mart clerk's free Potion")


def stage_viridian_mart_parcel(g):
    go(g, (11, 0))
    leave(g, K.UP, 3, 1)  # Viridian City
    go(g, (26, 27))
    leave(g, K.UP, 5, 4)  # Pokémon Center
    go(g, (7, 4))
    g.press(K.UP)  # face the nurse across the counter
    g.wait(g.free, 60, "turn to the nurse")
    g.press(K.A)
    a_through(g)
    level, hp, max_hp = g.party()[0]
    g.check(hp == max_hp, "not healed")
    go(g, (7, 8))
    leave(g, K.DOWN, 3, 1)
    go(g, (36, 20))
    g.press(K.UP)  # the Mart door; the parcel scene starts on arrival
    g.wait(lambda: g.pos()[2:] == (5, 3), 300, "arrival in the Mart")
    g.wait(lambda: g.free(), 300, "the door to close")
    g.wait(g.fields_locked, 60, "the parcel scene to start")  # an on-frame map script
    watch_script(g)
    g.expect(5, 3, (4, 3))
    g.save("viridian_mart_parcel", "Viridian Mart after the clerk's scene: Oak's Parcel in the bag")


def stage_lab_with_parcel(g):
    go(g, (4, 7))
    leave(g, K.DOWN, 3, 1)
    w, h, _ = grid(g.b)
    go(g, (23, h - 1))
    leave(g, K.DOWN, 3, 19)  # Route 1
    go(g, (12, 39))
    leave(g, K.DOWN, 3, 0)  # Pallet Town
    go(g, (16, 14))
    leave(g, K.UP, 4, 3)  # Oak's lab
    g.expect(4, 3, (6, 12))
    g.save("lab_with_parcel", "Oak's lab, just inside the door, Oak's Parcel in the bag")


def stage_lab_pokedex(g):
    go(g, (6, 6))  # Oak (template at (6,3)) is only spawned once on screen
    talk(g, (6, 3))
    watch_script(g)
    g.expect(4, 3, (6, 4))
    g.save("lab_pokedex", "Oak's lab after the Pokédex scene: Pokédex and 5 Poké Balls received")


def stage_viridian_pokedex(g):
    go(g, (6, 12))
    leave(g, K.DOWN, 3, 0)
    go(g, (12, 0))
    leave(g, K.UP, 3, 19)
    go(g, (11, 0))
    leave(g, K.UP, 3, 1)
    g.wait(lambda: not g.has_task(bs.TASK_MAP_NAME_POPUP), 300, "the map name popup to go")
    g.expect(3, 1, (23, 39))
    g.save("viridian_pokedex", "Viridian City south entrance, facing north, with the Pokédex")


def stage_viridian_mart_shopping(g):
    go(g, (36, 20))
    leave(g, K.UP, 5, 3)
    go(g, (4, 3))
    g.press(K.LEFT)  # the clerk is across the counter
    g.wait(g.free, 60, "turn to the clerk")
    money = g.b.read32(g.b.read32(bs.SAVE_BLOCK1_PTR) + 0x290)  # raw; only compared below
    g.press(K.A)
    g.step(60)  # "May I help you?" BUY / SELL / SEE YA!
    g.press(K.A)  # BUY
    g.wait(lambda: g.cb2() == bs.cb("CB2_BuyMenu"), 300, "buy menu")
    g.wait(lambda: not g.fade_active(), 300, "buy menu fade")
    g.step(30)
    # The list is POKé BALL, POTION, ANTIDOTE, PARLYZ HEAL (ViridianCity_Mart_Items).
    for moves, quantity_ups in ((1, 1), (1, 0)):  # 2 Potions, then 1 Antidote
        for _ in range(moves):
            g.press(K.DOWN)
            g.step(10)
        g.press(K.A)  # quantity box at x01
        g.step(30)
        for _ in range(quantity_ups):
            g.press(K.UP)
            g.step(10)
        g.press(K.A)  # "..., and you want N. That will be ..., OK?"
        g.step(60)
        g.press(K.A)  # YES
        g.step(60)
        g.press(K.A)  # "Here you are! Thank you!"
        g.step(60)
    g.check(g.b.read32(g.b.read32(bs.SAVE_BLOCK1_PTR) + 0x290) != money, "nothing was bought")
    for _ in range(30):  # out of the list, SEE YA!, "Please come again!"
        if g.free():
            break
        g.press(K.B)
    g.wait(g.free, 300, "control after shopping")
    g.expect(5, 3, (4, 3))
    g.save("viridian_mart_shopping", "Viridian Mart after buying 2 Potions and 1 Antidote")


def stage_rival_lost(g):
    g.b.load_state(STATES / "fx_rival_battle_menu.state")
    for _ in range(400):
        if g.free():
            break
        controller = g.controller()
        if g.in_battle() and controller == bs.OAK_CHOOSE_ACTION:
            g.press(K.A)  # FIGHT
            g.step(5)
        elif g.in_battle() and controller == OAK_MOVE_MENU:
            g.press(K.RIGHT)  # GROWL (top right)
            g.press(K.A)
        else:
            g.press(K.A)
    g.check(g.free(), "the lost battle never ended")
    g.check(g.b.read8(bs.BATTLE_OUTCOME) == 2, "the rival battle was not lost")  # B_OUTCOME_LOST
    g.expect(4, 3, (7, 8), party=1)
    g.save("rival_lost", "Oak's lab after LOSING the rival battle (GROWL every turn); rival gone")


def stage_bedroom_options_changed(g):
    g.b.load_state(STATES / "s1_bedroom.state")
    bs.open_start_menu(g)
    bs.start_menu_select(g, bs.MENU_OPTION)
    g.wait(lambda: g.cb2() == bs.CB2_OPTION_MENU_RUN, 300, "option menu")
    g.wait(lambda: g.b.read8(g.b.read32(bs.S_OPTION_MENU_PTR) + 0x10) == 2, 300, "option menu input")
    # rows: TEXT SPEED, BATTLE SCENE, BATTLE STYLE, SOUND, BUTTON MODE, FRAME
    for button in (K.LEFT, K.DOWN, K.RIGHT, K.DOWN, K.RIGHT, K.DOWN, K.RIGHT, K.DOWN, K.RIGHT,
                   K.DOWN, K.RIGHT, K.RIGHT):
        g.press(button)
    g.press(K.B)
    g.wait(g.start_menu_ready, 600, "start menu after the option menu")
    bs.close_start_menu(g)
    g.expect(4, 1, (6, 6), party=0)
    g.save("bedroom_options_changed", "bedroom; every option changed: MID, ON, SET, STEREO, LR, TYPE3")


STAGES = [stage_r1_potion, stage_viridian_mart_parcel, stage_lab_with_parcel, stage_lab_pokedex,
          stage_viridian_pokedex, stage_viridian_mart_shopping, stage_rival_lost,
          stage_bedroom_options_changed]


# --- RAM dumps ----------------------------------------------------------------------------

class Recorder:
    """Passes reads through to the bridge and remembers every range read."""

    def __init__(self, bridge):
        self.bridge, self.ranges = bridge, []

    def read_range(self, address, length):
        self.ranges.append((address, length))
        return self.bridge.read_range(address, length)

    def read8(self, address):
        return self.read_range(address, 1)[0]

    def read16(self, address):
        return int.from_bytes(self.read_range(address, 2), "little")

    def read32(self, address):
        return int.from_bytes(self.read_range(address, 4), "little")


def write_dump(bridge, profile, name):
    """Save exactly the memory one Reader.snapshot() reads, for tests without the ROM."""
    from harness.gen3.reader import Reader
    recorder = Recorder(bridge)
    Reader(recorder, profile).snapshot()
    regions = {f"{a:#010x}": bridge.read_range(a, n).hex() for a, n in sorted(set(recorder.ranges))}
    DUMPS.mkdir(exist_ok=True)
    data = json.dumps({"state": name, "regions": regions}, indent=0, sort_keys=True).encode()
    (DUMPS / f"{name}.json.gz").write_bytes(gzip.compress(data, mtime=0))


def write_dumps():
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.profiles import profile_for
    bridge = MgbaBridge(ROM)
    profile = profile_for(bridge)
    for path in sorted(STATES.glob("*.state")) + sorted(HERE.glob("*.state")):
        bridge.load_state(path)
        write_dump(bridge, profile, path.stem)
        print(f"  dump {path.stem}", flush=True)


def build():
    from harness.emu.bridge import MgbaBridge
    bridge = MgbaBridge(ROM)
    game = bs.Game(bridge, HERE)
    for stage in STAGES:
        game.stage = stage.__name__.removeprefix("stage_")
        print(f"stage {game.stage}", flush=True)
        stage(game)
    notes = {s.name: {"map": [s.pos[2], s.pos[3]], "pos": [s.pos[0], s.pos[1]], "shows": s.shows,
                      "frame_sha256": s.frame_sha256, "ram_sha256": s.ram_sha256} for s in game.saved}
    (HERE / "manifest.json").write_text(json.dumps(notes, indent=1) + "\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dumps-only", action="store_true", help="only rewrite the RAM dumps")
    args = parser.parse_args(argv)
    try:
        if not args.dumps_only:
            build()
        write_dumps()
    except bs.StageError as error:
        raise SystemExit(f"FAILED {error}")


if __name__ == "__main__":
    main()
