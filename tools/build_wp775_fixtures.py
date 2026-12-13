"""Build ``tests/fixtures/wp775/`` (WP7.75: fix pack 2, game results, events, battles and screens).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp775_fixtures.py [NAME ...]

From the Dec 9 to 12, 2026 runs (read only). Each fixture is a checkpoint, played on with the actions the run logged
(``actions`` of each turn, auto-advancing text and walking around as the run did) and saved by ``save_checkpoint``;
each adapter sidecar is kept without ``transcript`` and ``clues`` (``learned`` and ``events`` are kept: tests read
them).

* ``luna_tower6f_14910``: LUNA_1209's start checkpoint as it is (turn 14910): Pokémon Tower 6F, in the Marowak
  ghost's scripted battle (``StartMarowakBattle``); the run's T14911 ran, T14912 walked into the ghost's coord event
  again, T14914 sent walk_to (11,16) and was told "The walk was cut short by a battle ... send the same walk_to
  again", and T14917 ran and walked into it again in one act: "Foe GHOST left the battle and foe GHOST came out".
* ``terra_box_16000``: TERRA_1212 ``turn_016000`` as it is: the PC's box screen open; the run's T16001 pressed A and
  was told "Pikachu joined your Pokémon and was sent to the PC, box "BOX7", because the party is full."
* ``terra_moltres_14667``: TERRA_1212 ``turn_014650`` and turns 14651 to 14667: Mt. Ember Summit, Moltres caught with
  the Master Ball, the nickname question open, the party full; the run's T14668 answered NO, and the event log kept
  only "the bag no longer holds Master Ball".
* ``terra_tutor_15198``: TERRA_1212 ``turn_015150`` and turns 15151 to 15198: Rock Tunnel B1F at (1,29) facing the
  Rock Slide tutor (2,29), the first YES given; the run's T15199 answered YES to "This move can be learned only once.
  Is that okay?" (``EventScript_CanOnlyBeLearnedOnce`` draws it with ``signmsg``), stored as a sign at (2,29).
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
LUNA_1209 = _RUNS / "20261209-195004_gpt-6-luna_resume_full" / "trial_1"
TERRA_1212 = _RUNS / "20261212-165830_gpt-6.1-terra_resume_full" / "trial_1"
OUT = ROOT / "tests" / "fixtures" / "wp775"
DROP = ("transcript", "clues")

# name, checkpoint file, first turn played, last turn played (last < first: the checkpoint as it is)
FIXTURES = (
    ("luna_tower6f_14910", LUNA_1209 / "start" / "checkpoint.state", 0, -1),
    ("terra_box_16000", TERRA_1212 / "checkpoints" / "turn_016000.state", 0, -1),
    ("terra_moltres_14667", TERRA_1212 / "checkpoints" / "turn_014650.state", 14651, 14667),
    ("terra_tutor_15198", TERRA_1212 / "checkpoints" / "turn_015150.state", 15151, 15198),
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
    for name, src, first, last in FIXTURES:
        if names and name not in names:
            continue
        dst = OUT / f"{name}.state"
        if last < first:
            shutil.copyfile(src, dst)
            shutil.copyfile(Path(str(src) + ".adapter.json"), Path(str(dst) + ".adapter.json"))
        else:
            trial = src.parent.parent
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
