"""Build ``tests/fixtures/wp776/`` (WP7.76: map, walk and target texts of fix pack 2, Dec 12 to 13, 2026).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp776_fixtures.py [NAME ...]

From the Dec 12, 2026 runs (read only), built as ``tools/build_wp774_fixtures.py`` builds its own: each fixture is a
checkpoint played on with the actions the run logged and saved by ``save_checkpoint``; each adapter sidecar is kept
without ``transcript``, ``clues`` and ``learned``.

* ``luna_vr1f_39645``: LUNA ``turn_039600`` and turns 39601 to 39645: Victory Road 1F at (7,17), the boulder at (7,16);
  the run's T39646 prompt read "up: b boulder 1 step away (7,16), then blocked 2 steps away (7,15)" and its act pushed
  the boulder to (7,15).
* ``luna_vr1f_39301``: LUNA ``turn_039300`` and turn 39301: the run's T39302 sent walk_to (11,20) and was told that
  pushing the boulder at (7,16) cannot clear the way.
* ``luna_vr1f_39355``: LUNA ``turn_039350`` and turns 39351 to 39355: the boulder just pushed to (12,19); the run's
  T39356 nudge said "You have been in this exact situation 3 times recently".
* ``luna_vr1f_39792``: LUNA ``turn_039750`` and turns 39751 to 39792: the run's T39793 goal note called the floor
  switch (20,16) "open ground with nothing on it".
* ``luna_vr1f_40150``: LUNA ``turn_040150`` as it is: Victory Road 1F, where the goal of T40107 naming (20,16) and
  (7,18) was tagged "[in Viridian City]".
* ``luna_vr2f_36841``: LUNA_1212 ``turn_036800`` and turns 36801 to 36841: Victory Road 2F, the boulder at (3,19);
  the run's T36842 pushed it onto the switch (2,19) and walked into a wild battle, and the opened ground was not told.
* ``luna_vr1f_40670``: LUNA ``turn_040550`` and turns 40551 to 40670: back in Victory Road 1F after 2F's barrier was
  opened (T40602), a white-out and Route 23 (T40662, which sets 2F's scene var to 0); from T40671 the run's exit line
  for the stairs (3,2) read "leads to Victory Road - 2F (middle part)", every arrival there "west part".
* ``terra_ember_14701``: TERRA ``turn_014700`` and turn 14701: Mt. Ember - Exterior; the run's T14702 sent go_to
  "Mt. Ember - Summit Path 1F" and was told "never a trip by Fly or by boat".
* ``terra_summit_15910``: TERRA ``turn_015900`` and turns 15901 to 15910: Mt. Ember - Summit; the run's T15911 sent
  go_to "One Island - House 1" and was refused the same way, and one DOWN later (T15913) the go_to walked 50 steps.
* ``terra_kindle_15708``, ``terra_kindle_16086``, ``terra_kindle_16153``: TERRA ``turn_015700``, ``turn_016050`` and
  ``turn_016150`` played to the turn before T15709, T16087 and T16154: Kindle Road, the beaten Black Belts pacing y64.
* ``terra_rock_15232``, ``terra_rock_15249``: TERRA ``turn_015200`` played to turns 15232 and 15249: Rock Tunnel B1F,
  dark; the run's next prompts named the north side "brings more of it into view" from (22,11) and (26,4).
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
TERRA = _RUNS / "20261212-165830_gpt-6.1-terra_resume_full" / "trial_1"
LUNA_1212 = _RUNS / "20261212-064339_gpt-6-luna_resume_full" / "trial_1"
LUNA = _RUNS / "20261212-165901_gpt-6-luna_resume_full" / "trial_1"
OUT = ROOT / "tests" / "fixtures" / "wp776"
DROP = ("transcript", "clues", "learned")

# name, trial, checkpoint, first turn played, last turn played (last < first: the checkpoint as it is)
FIXTURES = (
    ("luna_vr1f_39645", LUNA, "turn_039600", 39601, 39645),
    ("luna_vr1f_39301", LUNA, "turn_039300", 39301, 39301),
    ("luna_vr1f_39355", LUNA, "turn_039350", 39351, 39355),
    ("luna_vr1f_39792", LUNA, "turn_039750", 39751, 39792),
    ("luna_vr1f_40150", LUNA, "turn_040150", 0, -1),
    ("luna_vr2f_36841", LUNA_1212, "turn_036800", 36801, 36841),
    ("luna_vr1f_40670", LUNA, "turn_040550", 40551, 40670),
    ("terra_ember_14701", TERRA, "turn_014700", 14701, 14701),
    ("terra_summit_15910", TERRA, "turn_015900", 15901, 15910),
    ("terra_kindle_15708", TERRA, "turn_015700", 15701, 15708),
    ("terra_kindle_16086", TERRA, "turn_016050", 16051, 16086),
    ("terra_kindle_16153", TERRA, "turn_016150", 16151, 16153),
    ("terra_rock_15232", TERRA, "turn_015200", 15201, 15232),
    ("terra_rock_15249", TERRA, "turn_015200", 15201, 15249),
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
