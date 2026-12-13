"""Build ``tests/fixtures/wp778/`` (WP7.78: ways and ground, fix pack 3, Dec 13, 2026).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp778_fixtures.py [NAME ...]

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
LUNA = _RUNS / "20261213-110318_gpt-6-luna_resume_full" / "trial_1"
ORNITH = _RUNS / "20261213-002058_Ornith-1.5-9B-Q4_K_M_open_run_text_only" / "trial_1"
OUT = ROOT / "tests" / "fixtures" / "wp778"

# name, trial, checkpoint, first turn played, last turn played (last < first: the checkpoint as it is)
FIXTURES = (
    # item 66: Lost Cave - Room 1, the rooms beyond entered once or twice; its sidecar (saved before WP7.78) holds the
    # exit mats arrived on as ways back
    ("lost_cave_20300", TERRA, "turn_020300", 0, -1),
    # item 72 and 71: Ruin Valley in a battle, its cave door (24,24) and its north side
    ("ruin_valley_21500", TERRA, "turn_021500", 0, -1),
    # items 47, 68, 69: Icefall Cave 1F's stairs (12,12), after the ice (8,10) broke; B1F after the fall at (8,3)
    ("icefall_18969", TERRA, "turn_018950", 18951, 18969),
    ("icefall_18977", TERRA, "turn_018950", 18951, 18977),
    # item 73: Dotted Hole B1F, the Sapphire Room visited
    ("dotted_hole_21350", TERRA, "turn_021350", 0, -1),
    # item 64: Icefall Cave - Entrance, right below the waterfall (15,20), WATERFALL's question on the screen
    ("icefall_entrance_22000", TERRA, "turn_022000", 0, -1),
    # item 63: Water Path (17,85), its west edge crossed into Six Island at (0,53) before
    ("water_path_21776", TERRA, "turn_021750", 21751, 21776),
    # item 55: Route 17's foot, two turns before the slope is ridden up over the north edge
    ("route17_18030", TERRA, "turn_018000", 18001, 18030),
    # item 41: a Pokémon Center 1F, whose side stairs (1,6) are entered from (2,6) only
    ("center_250", ORNITH, "turn_000250", 0, -1),
    # item 74: Victory Road 1F with a boulder pushed onto its exit mat (11,20)
    ("vroad_47100", LUNA, "turn_047100", 0, -1),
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
