"""Build ``tests/fixtures/wp780/`` (WP7.80: small prompt faults, fix pack 4, Dec 13, 2026).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp780_fixtures.py [NAME ...]

From the Terra game of Dec 12 to 13, 2026 (``runs/20261212-224510_gpt-6.1-terra_resume_full``, read only) and one save
of the Luna game of Dec 13, built as
``tools/build_wp776_fixtures.py`` builds its own: each fixture is a checkpoint played on with the actions the run
logged and saved by ``save_checkpoint``, its adapter sidecar kept without ``transcript``, ``clues`` and ``learned`` and
gzipped (``.adapter.json.gz``: these sidecars hold 400 places). See ``FIXTURES`` for what each one is."""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.build_wp776_fixtures import DROP, logged  # noqa: E402

_RUNS = ROOT / "runs" if (ROOT / "runs").is_dir() else ROOT.parents[2] / "runs"     # a worktree has no runs/
TERRA = _RUNS / "20261212-224510_gpt-6.1-terra_resume_full" / "trial_1"
LUNA = _RUNS / "20261213-115037_gpt-6-luna_resume_full" / "trial_1"
LUNA2 = _RUNS / "20261213-161541_gpt-6-luna_resume_full" / "trial_1"
OUT = ROOT / "tests" / "fixtures" / "wp780"

# name, trial, checkpoint, first turn played, last turn played (last < first: the checkpoint as it is)
FIXTURES = (
    # item 78: Vermilion City, Ruby Path 1F's five cracked rocks and B1F's three not checked, others of the kind checked
    ("ruby_path_22150", TERRA, "turn_022150", 0, -1),
    # item 79: Icefall Cave, two boulders close the way together
    ("together_22326", TERRA, "turn_022300", 22301, 22325),
    # item 81: a room with pacing trainers
    ("pacers_22612", TERRA, "turn_022600", 22601, 22611),
    ("pacers_22617", TERRA, "turn_022600", 22601, 22616),
    # item 80: Resort Gorgeous's south edge over Water Labyrinth
    ("labyrinth_22755", TERRA, "turn_022750", 22751, 22754),
    # item 85: old sidecar with three STRENGTH scenes among the events
    ("events_23350", TERRA, "turn_023350", 0, -1),
    # items 82 and 84: Cerulean Cave 2F
    ("cerulean_23583", TERRA, "turn_023550", 23551, 23582),
    ("cerulean_23662", TERRA, "turn_023650", 23651, 23661),
    # item 83: Pallet Town, the way south over the water
    ("pallet_24003", TERRA, "turn_024000", 24001, 24002),
    # item 77: Victory Road 1F, three entries about boulders moved since
    ("vroad_48700", LUNA, "turn_048700", 0, -1),
    # item 87: Victory Road 1F behind the boulder at (7,19), the exit mat (11,20) used many times
    ("vroad_49574", LUNA2, "turn_049550", 49551, 49573),
)


def main(names: list[str]) -> None:
    import os
    import shutil

    from harness.core.interfaces import WalkAround
    from harness.core.reply import _parse_item
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter

    bridge = MgbaBridge(os.environ["POKEMON_ROM"])
    OUT.mkdir(parents=True, exist_ok=True)
    for name, trial, source, first, last in FIXTURES:
        if names and name not in names:
            continue
        src, dst = trial / "checkpoints" / f"{source}.state", OUT / f"{name}.state"
        side = Path(f"{dst}.adapter.json")
        if last < first:
            shutil.copyfile(src, dst)
            shutil.copyfile(f"{src}.adapter.json", side)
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
                Path(f"{dst}{extra}").unlink(missing_ok=True)
        data = {k: v for k, v in json.loads(side.read_text(encoding="utf-8")).items() if k not in DROP}
        side.unlink()
        packed = gzip.compress(json.dumps(data, separators=(",", ":")).encode(), mtime=0)
        Path(f"{side}.gz").write_bytes(packed)
        print(name, dst.stat().st_size, len(packed))


if __name__ == "__main__":
    main(sys.argv[1:])
