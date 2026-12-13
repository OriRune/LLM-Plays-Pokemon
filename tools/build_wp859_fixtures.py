"""Build ``tests/fixtures/wp859/`` (WP8.59: notices, replies, goal menu and small results of fix pack 3, Dec 13, 2026).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp859_fixtures.py [NAME ...]

From the Dec 12 to 13, 2026 runs (read only), built as ``tools/build_wp776_fixtures.py`` builds its own: each state is
a checkpoint played on with the actions the run logged and saved by ``save_checkpoint``; each adapter sidecar is kept
without the keys of ``DROP`` and with only the maps named here, so it stays small.

* ``terra_safari_17484``: TERRA ``turn_017450`` played to turn 17484: the Safari Zone, a wild Parasect after two balls;
  the run's T17485 prompt said "You have been in this exact situation 3 times recently ... Already tried from here:
  choose "BALL". Try something different." and the reply was ROCK.
* ``safari_records.json``: what the fingerprint reads of the records of TERRA T17478 to T17490 (``tests/test_wp859.py``).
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
TERRA = _RUNS / "20261212-224510_gpt-6.1-terra_resume_full" / "trial_1"
OUT = ROOT / "tests" / "fixtures" / "wp859"
DROP = ("transcript", "clues", "learned", "remedies", "events", "battle_record")
DROP_MEMORY = ("stays", "targets", "live_blocks", "retired", "regions")     # keys the memory loads without

# name, trial, checkpoint, first turn played, last turn played (last < first: the checkpoint as it is), maps kept
FIXTURES = (
    ("terra_safari_17484", TERRA, "turn_017450", 17451, 17484, ("1.63",)),
)
RECORDS = (("safari_records", TERRA, 17478, 17490),)


def trim(state: Path, maps: tuple[str, ...]) -> None:
    side = Path(str(state) + ".adapter.json")
    data = json.loads(side.read_text(encoding="utf-8"))
    for k in DROP:
        data.pop(k, None)
    ex = data["exploration"]
    for k in DROP_MEMORY:
        ex.pop(k, None)
    ex["maps"] = {k: v for k, v in ex["maps"].items() if k in maps} if isinstance(ex["maps"], dict) else \
        [m for m in ex["maps"] if m.get("key") in maps]
    side.write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")


def records(trial: Path, first: int, last: int) -> list[dict]:
    out = []
    with open(trial / "turns.jsonl", encoding="utf-8") as f:
        for line in f:
            t = int(re.search(r'"turn": (\d+)', line[:60]).group(1))
            if first <= t <= last:
                out.append(json.loads(line))
    return out


def logged(trial: Path, first: int, last: int) -> list[list]:
    return [r["actions"] for r in records(trial, first, last) if r.get("actions") and not r.get("skipped")]


def fingerprint_record(r: dict) -> dict:
    """What ``facts.fingerprint`` and the detector read of a logged turn."""
    f = r["facts"]
    battle = f.get("battle")
    return {"turn": r["turn"], "map": f["map"], "x": f["x"], "y": f["y"], "facing": f["facing"], "mode": f["mode"],
            "detail": f["mode_detail"], "text": f["mode_text"], "waiting_for": f["waiting_for"],
            "battlers": None if not battle else
            [{k: b[k] for k in ("side", "battler", "species_id", "level", "hp", "max_hp", "status")}
             | {"pp": [m["pp"] for m in b["moves"]]} for b in battle["battlers"]],
            "progress": [t for t in f["progress"] if t.startswith(("exp:", "bag:", "tile:"))],
            "owned": f["snapshot"]["dex_owned"], "safari": f.get("safari"), "location": f["location"],
            "actions": r["actions"], "feedback": r["feedback"], "nudge": r["nudge"]}


def main(names: list[str]) -> None:
    import os

    from harness.core.interfaces import WalkAround
    from harness.core.reply import _parse_item
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter

    OUT.mkdir(parents=True, exist_ok=True)
    for name, trial, first, last in RECORDS:
        if names and name not in names:
            continue
        (OUT / f"{name}.json").write_text(
            "[\n" + ",\n".join(json.dumps(fingerprint_record(r), ensure_ascii=False, separators=(",", ":"))
                               for r in records(trial, first, last)) + "\n]\n", encoding="utf-8")
        print(name)
    bridge = None
    for name, trial, source, first, last, maps in FIXTURES:
        if names and name not in names:
            continue
        bridge = bridge or MgbaBridge(os.environ["POKEMON_ROM"])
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
        trim(dst, maps)
        print(name, dst.stat().st_size, Path(str(dst) + ".adapter.json").stat().st_size)


if __name__ == "__main__":
    main(sys.argv[1:])
