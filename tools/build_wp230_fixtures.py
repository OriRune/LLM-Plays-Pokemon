"""Build ``tests/fixtures/wp230/`` (WP2.30: screens the harness could not read).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp230_fixtures.py [NAME ...]

From the Dec 12 to 13, 2026 runs (read only). Each fixture is a checkpoint played on with the actions the run logged
(``first`` to ``last``), then with the ``then`` items, and saved as the emulator state alone: the tests resume it
without memory.

* ``terra_pc_17800``: turn 17800 and a walk to (11,2): Fuchsia City's Pokémon Center, facing the PC, a full party,
  Pokémon in BOX1, BOX2, BOX4, BOX5 and BOX7. From T17804 the run lost 26 turns on the box screens, each press
  answered "little visible change" or "the screen changed".
* ``terra_ferry_21621``: turn 21600 and turns 21601 to 21621: Six Island's harbour. The run's T21622 asked the sailor,
  T21623 chose OTHER ("this screen's entries cannot be chosen by name"), T21624's DOWN x4, A turned the list's page
  and read "Nothing changed".
* ``terra_zubat_16900``, ``terra_exeggcute_17500``: checkpoints in a wild battle, with and without the game's ball
  icon by the foe's name.
* ``terra_fishing_18274``: turn 18250 and turns 18251 to 18274: on a pier with the Super Rod. T18275's cast read "a
  message appeared" with no text, and T18276 "text is on the screen".
* ``terra_egg_19578``: turn 19550 and turns 19551 to 19578: a wild battle three tiles from the man who gives an egg.
* ``terra_hatch_19922``: turn 19900 and turns 19901 to 19922: Five Island's harbour, one step before the egg hatches.
* ``terra_blown_18256``: turn 18250 and turns 18251 to 18256: a wild Pidgey that uses Whirlwind in the turn Lapras is
  sent out for Pidgeotto.
* ``terra_hiker_20050``: turn 20050: Ruin Valley, two tiles above a hiker who stands on lower ground.
* ``terra_dolls_20648``: turn 20600 and turns 20601 to 20648: just inside Lorelei's house on Four Island, full of dolls.
* ``terra_ruby_18871``: turn 18850 and turns 18851 to 18871: Mt. Ember's Ruby room, the Ruby just taken; T18872 read
  the wall's Braille as the text about the Ruby.
* ``terra_braille_21550``: turn 21550: the Sapphire Room; T21551 to T21568 went through 16 pages with no text.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_RUNS = ROOT / "runs" if (ROOT / "runs").is_dir() else ROOT.parents[2] / "runs"     # a worktree has no runs/
TERRA_1 = _RUNS / "20261212-165830_gpt-6.1-terra_resume_full" / "trial_1"
TERRA_2 = _RUNS / "20261212-224510_gpt-6.1-terra_resume_full" / "trial_1"
OUT = ROOT / "tests" / "fixtures" / "wp230"

# name, trial, checkpoint turn, last logged turn played (the checkpoint's own turn: none), items played after them
FIXTURES = (
    ("terra_pc_17800", TERRA_2, 17800, 17800, [{"walk_to": [11, 1]}]),
    ("terra_ferry_21621", TERRA_2, 21600, 21621, None),
    ("terra_zubat_16900", TERRA_2, 16900, 16900, None),
    ("terra_exeggcute_17500", TERRA_2, 17500, 17500, None),
    ("terra_fishing_18274", TERRA_2, 18250, 18274, None),
    ("terra_egg_19578", TERRA_2, 19550, 19578, None),
    ("terra_hatch_19922", TERRA_2, 19900, 19922, None),
    ("terra_blown_18256", TERRA_2, 18250, 18256, None),
    ("terra_hiker_20050", TERRA_2, 20050, 20050, None),
    ("terra_dolls_20648", TERRA_2, 20600, 20648, None),
    ("terra_ruby_18871", TERRA_2, 18850, 18871, None),
    ("terra_braille_21550", TERRA_2, 21550, 21550, None),
)


def logged(trial: Path, first: int, last: int) -> list[list]:
    out = {}
    with open(trial / "turns.jsonl", encoding="utf-8") as f:
        for line in f:
            t = int(re.search(r'"turn": (\d+)', line[:60]).group(1))
            if t > last:
                break
            if first <= t:
                r = json.loads(line)
                if r.get("actions") and not r.get("skipped"):
                    out[t] = r["actions"]
    return [out[t] for t in sorted(out)]


def main(names: list[str]) -> None:
    from harness.core.interfaces import WalkAround
    from harness.core.reply import _parse_item
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter

    bridge = MgbaBridge(os.environ["POKEMON_ROM"])
    OUT.mkdir(parents=True, exist_ok=True)
    for name, trial, turn, last, then in FIXTURES:
        if names and name not in names:
            continue
        a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
        a.resume(trial / "checkpoints" / f"turn_{turn:06d}.state")
        a.observe()
        for actions in logged(trial, turn + 1, last) + ([then] if then else []):
            items = [y for i, x in enumerate(actions)
                     for y in _parse_item(x, i, pathfinder=True, menu_choice=True, explore=True, naming=True)]
            r = a.act(items, auto_advance_text=True, walk_around=WalkAround())
            a.observe()
        dst = OUT / f"{name}.state"
        a.save_checkpoint(dst)
        for extra in OUT.glob(f"{name}.state.*"):
            extra.unlink()
        print(name, dst.stat().st_size, r.feedback if last > turn or then else "")


if __name__ == "__main__":
    main(sys.argv[1:])
