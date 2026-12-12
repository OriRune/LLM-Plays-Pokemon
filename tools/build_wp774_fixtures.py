"""Build ``tests/fixtures/wp774/`` (WP7.74: the fix pack of the Dec 10 to 12, 2026 audits).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp774_fixtures.py [NAME ...]

From the Dec 10 to 12, 2026 runs (read only). Each fixture is a checkpoint, played on with the actions the run
logged (``actions`` of each turn, auto-advancing text and walking around as the run did) and saved by
``save_checkpoint``; each adapter sidecar is kept without ``transcript``, ``clues`` and ``learned`` (``events`` is
kept where a test reads it). The positions and screens the tests need were checked after each build.

* ``terra_lorelei_12477``: TERRA ``turn_012450`` and turns 12451 to 12477: Lorelei's Room, Beedrill the last member
  standing against Lorelei's Lapras Lv 54; the run's turn 12478 lost the battle (POISON STING) and whited out.
* ``terra_lostelle_10290``: TERRA ``turn_010250`` and turns 10251 to 10290: Three Island - House 1, just after the
  player talked to LOSTELLE at home (T10289, "LOSTELLE: Hi, RED!"), rescued at T10103.
* ``terra_vr3f_7773``: TERRA ``turn_007750`` and turns 7751 to 7773: Victory Road 3F at (19,15), the boulder just
  pushed from (19,15) to (19,16) and loaded there (its template stays at (19,15)).
* ``luna_vr1f_34570``: LUNA_1211 ``turn_034550`` and turns 34551 to 34570: Victory Road 1F at (20,16), the floor
  switch's gate (12,14..15) closed; the run's T34571 walked to (20,14) and asked for (20,11).
* ``luna_vr1f_35583``: LUNA ``turn_035550`` and turns 35551 to 35583: Victory Road 1F in a wild battle, the floor
  switch pressed (``VAR_MAP_SCENE_VICTORY_ROAD_1F`` 100); the run's T35584 ran and walked out to Route 23.
* ``qwen_seafoam_15592``: QWEN ``event_015591_stall`` and turn 15592: Seafoam Islands B4F; the run's T15593 sent
  walk_to (12,15) and was told to Surf from (12,12) onto the fast water (12,13).
* ``terra_champion_8741``: TERRA ``turn_008700`` and turns 8701 to 8741: the Champion's Room, Venusaur at 71 HP against
  Charizard, the four Elite Four flags set; the run's T8742 lost and whited out.
* ``terra_lorelei_room_8754``: the same played on to turn 8754: Lorelei's Room after the white-out, its door (6,2)
  closed again; the run's T8755 sent go_to "Pokémon League - Champion's Room".
* ``terra_vr3f_no_8097``, ``terra_faint_10218``, ``terra_no_12263``, ``terra_protect_12491``, ``terra_reorder_13162``:
  TERRA, the turn before T8098 (a Strength yes/no answered NO, then a walk), T10219 (a send-out after a faint that
  followed a voluntary switch), T12264 (NO to "Will RED change POKéMON?" before FIGHT), T12492 (the foe's Protect)
  and T13163 (a field SWITCH, then B and a walk).
* ``qwen_double_15937``: QWEN ``turn_015900`` and turns 15901 to 15937: a double battle with SIS AND BRO LIA & LUC,
  BLASTOISE's submenu open; the run's T15938 chose SHIFT.
* ``qwen_seafoam_15512``: QWEN ``turn_015500`` and turns 15501 to 15512: Seafoam Islands B3F at (16,13), on a level-4
  ledge of land; the run's T15513 sent walk_to (24,9).
* ``terra_deleter_9821``: TERRA ``turn_009800`` and turns 9801 to 9821: Fuchsia City House 3, the Move Deleter's
  Pokémon list; the run's T9822 chose VENUSAUR and the move list to forget opened.
* ``terra_hole_8285``: TERRA ``turn_008250`` and turns 8251 to 8285: Victory Road 3F, a wild battle next to the hole
  (34,18); the run's T8286 ran and walked into the hole.
* ``terra_vsseeker_12211``: TERRA ``turn_012200`` and turns 12201 to 12211: Route 20, the beaten trainers in view; the
  run's T12212 used the Vs Seeker from the bag.
* ``terra_give_12767``: TERRA ``turn_012750`` and turns 12751 to 12767: Bruno's Room, the Berry Pouch open; the run's
  T12768 gave the Iapapa Berry to VENUSAUR, who held an item.
* ``terra_flute_9142``: TERRA ``turn_009100`` and turns 9101 to 9142: Lorelei's Room, the bag open, Lapras asleep;
  the run's T9143 used the Poké Flute from the bag.
* ``terra_ferry_11125``: TERRA ``turn_011100`` and turns 11101 to 11125: Three Isle Port's harbor, the Seagallop's
  destination menu; the run's T11126 chose TWO ISLAND.
* ``terra_credits_14438``: TERRA ``latest`` as it is (turn 14438): the end credits' map tour after the Hall of Fame;
  the next act ends on the title screen with ``gPokemonStoragePtr`` cleared, and the run ended there with a ValueError.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_RUNS = ROOT / "runs" if (ROOT / "runs").is_dir() else ROOT.parents[2] / "runs"     # a worktree has no runs/
TERRA = _RUNS / "20261210-222413_gpt-6.1-terra_resume_full" / "trial_1"
LUNA_1211 = _RUNS / "20261211-182026_gpt-6-luna_resume_full" / "trial_1"
LUNA = _RUNS / "20261212-064339_gpt-6-luna_resume_full" / "trial_1"
QWEN = _RUNS / "20261212-012306_Qwen4-35B-A3B-UD-Q4_K_M_resume_full" / "trial_1"
OUT = ROOT / "tests" / "fixtures" / "wp774"
DROP = ("transcript", "clues", "learned")

# name, trial, checkpoint, first turn played, last turn played (last < first: the checkpoint as it is)
FIXTURES = (
    ("terra_lorelei_12477", TERRA, "turn_012450", 12451, 12477),
    ("terra_lostelle_10290", TERRA, "turn_010250", 10251, 10290),
    ("terra_vr3f_7773", TERRA, "turn_007750", 7751, 7773),
    ("luna_vr1f_34570", LUNA_1211, "turn_034550", 34551, 34570),
    ("luna_vr1f_35583", LUNA, "turn_035550", 35551, 35583),
    ("qwen_seafoam_15592", QWEN, "event_015591_stall", 15592, 15592),
    ("terra_champion_8741", TERRA, "turn_008700", 8701, 8741),
    ("terra_lorelei_room_8754", TERRA, "turn_008700", 8701, 8754),
    ("terra_vr3f_no_8097", TERRA, "turn_008050", 8051, 8097),
    ("terra_faint_10218", TERRA, "turn_010200", 10201, 10218),
    ("terra_no_12263", TERRA, "turn_012250", 12251, 12263),
    ("terra_protect_12491", TERRA, "event_012478_whiteout", 12479, 12491),
    ("terra_reorder_13162", TERRA, "turn_013150", 13151, 13162),
    ("qwen_double_15937", QWEN, "turn_015900", 15901, 15937),
    ("qwen_seafoam_15512", QWEN, "turn_015500", 15501, 15512),
    ("terra_deleter_9821", TERRA, "turn_009800", 9801, 9821),
    ("terra_hole_8285", TERRA, "turn_008250", 8251, 8285),
    ("terra_vsseeker_12211", TERRA, "turn_012200", 12201, 12211),
    ("terra_give_12767", TERRA, "turn_012750", 12751, 12767),
    ("terra_flute_9142", TERRA, "turn_009100", 9101, 9142),
    ("terra_ferry_11125", TERRA, "turn_011100", 11101, 11125),
    ("terra_credits_14438", TERRA, "latest", 0, -1),
)


def trim(state: Path) -> None:
    side = Path(str(state) + ".adapter.json")
    data = json.loads(side.read_text(encoding="utf-8"))
    for k in DROP:
        data.pop(k, None)
    side.write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")


def logged(trial: Path, first: int, last: int) -> list[list]:
    out = {}
    with open(trial / "turns.jsonl", encoding="utf-8") as f:
        for line in f:
            t = int(re.search(r'"turn": (\d+)', line[:60]).group(1))
            if first <= t <= last:
                r = json.loads(line)
                if r.get("actions") and not r.get("skipped"):
                    out[t] = r["actions"]
    return [out[t] for t in sorted(out)]


def main(names: list[str]) -> None:
    import os

    from harness.core.interfaces import WalkAround
    from harness.core.reply import _parse_item
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter

    bridge = MgbaBridge(os.environ["POKEMON_ROM"])
    OUT.mkdir(parents=True, exist_ok=True)
    for name, trial, source, first, last in FIXTURES:
        if names and name not in names:
            continue
        src = trial / "checkpoints" / f"{source}.state"
        dst = OUT / f"{name}.state"
        if last < first:
            shutil.copyfile(src, dst)
            shutil.copyfile(Path(str(src) + ".adapter.json"), Path(str(dst) + ".adapter.json"))
        else:
            a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
            a.resume(src)
            a.observe()
            for actions in logged(trial, first, last):
                items = [y for i, x in enumerate(actions)
                         for y in _parse_item(x, i, pathfinder=True, menu_choice=True, explore=True, naming=True)]
                a.act(items, auto_advance_text=True, walk_around=WalkAround())
                a.observe()
            a.save_checkpoint(dst)
            for extra in (".knowledge.json", ".loop.json", ".notes.md", ".recap.json", ".story.json"):
                Path(str(dst) + extra).unlink(missing_ok=True)
        trim(dst)
        print(name, dst.stat().st_size, Path(str(dst) + ".adapter.json").stat().st_size)


if __name__ == "__main__":
    main(sys.argv[1:])
