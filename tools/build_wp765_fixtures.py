"""Build ``tests/fixtures/wp765/`` (WP7.65: floor switches, ground a script opened or closed).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp765_fixtures.py

From the Codex Terra game of Dec 9, 2026 (``runs/20261209-033028_gpt-6.1-terra_resume_full``, read only). Each
adapter sidecar keeps the milestones, the settle, the battle watch and the exploration memory of Victory Road and
Route 23 only (as ``tests/fixtures/wp764/``):

* ``terra_vr1f_battle``: checkpoint ``turn_010300`` as it is: Victory Road 1F, a wild battle on (19,14) with the
  boulder at (20,15), one push from the floor switch (20,16) (the run's turn 10301 ran away, walked to (20,14) and
  pushed it on).
* ``terra_vr3f_switch``: checkpoint ``turn_009900`` (3F, on the stairs (34,9)), then ``walk_to (7,6)`` (36 steps,
  no battle): the floor switch (7,7) is below the player.
* ``terra_route23_left``: ``terra_vr1f_battle``, then RUN, ``walk_to (20,14)``, DOWN (the boulder onto the switch:
  the barrier (12,14..15) opens), ``walk_to (11,20)``, which goes through the exit mat into Route 23 (running from any
  battle on the way): saved by ``save_checkpoint``, so the sidecar holds 1F as last seen (the layout: ``[]``).
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_RUNS = ROOT / "runs" if (ROOT / "runs").is_dir() else ROOT.parents[2] / "runs"     # a worktree has no runs/
RUN = _RUNS / "20261209-033028_gpt-6.1-terra_resume_full" / "trial_1" / "checkpoints"
OUT = ROOT / "tests" / "fixtures" / "wp765"
KEEP = ("version", "milestones_at_start", "milestones_reached", "settled", "settle_how", "battles")
MAPS = ("1.39", "1.40", "1.41", "3.42")       # Victory Road 1F, 2F, 3F; Route 23


def trim(state: Path) -> None:
    side = Path(str(state) + ".adapter.json")
    data = json.loads(side.read_text(encoding="utf-8"))
    out = {k: data[k] for k in KEEP if k in data}
    ex = data["exploration"]
    out["exploration"] = {k: ex[k] for k in ("version", "visits", "acts", "stays") if k in ex}
    out["exploration"]["maps"] = {k: v for k, v in ex["maps"].items() if k in MAPS}
    live = {k: v for k, v in ex.get("live_blocks", {}).items() if k in MAPS}
    if live:
        out["exploration"]["live_blocks"] = live
    side.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")


def copy(src: Path, name: str) -> Path:
    dst = OUT / f"{name}.state"
    shutil.copyfile(src, dst)
    shutil.copyfile(Path(str(src) + ".adapter.json"), Path(str(dst) + ".adapter.json"))
    trim(dst)
    return dst


def main() -> None:
    from harness.core.interfaces import Button, Choose, Press, WalkTo
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter

    OUT.mkdir(parents=True, exist_ok=True)
    bridge = MgbaBridge(Path(os.environ["POKEMON_ROM"]))

    def adapter(path: Path) -> Gen3Adapter:
        a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
        a.load_checkpoint(path)
        return a

    def act(a, *items):
        r = a.act(list(items), auto_advance_text=True)
        print("  ", r.feedback)
        return r

    def walk(a, x, y, place=None):
        """walk_to (x, y) until the player stands there (or is in ``place``), running from any battle."""
        for _ in range(6):
            r = act(a, WalkTo(x, y))
            if "battle menu is open" in r.feedback:
                act(a, Choose("RUN"))
                continue
            s = a.executor.facts()[0].snapshot
            if (s.x, s.y) == (x, y) if place is None else a.observe().location == place:
                return r
        raise SystemExit(f"could not walk to ({x},{y})")

    battle = copy(RUN / "turn_010300.state", "terra_vr1f_battle")
    print(battle)

    a = adapter(copy(RUN / "turn_009900.state", "terra_vr3f_switch"))
    walk(a, 7, 6)
    a.save_checkpoint(OUT / "terra_vr3f_switch.state")
    trim(OUT / "terra_vr3f_switch.state")
    print(OUT / "terra_vr3f_switch.state")

    a = adapter(battle)
    act(a, Choose("RUN"))
    walk(a, 20, 14)
    r = act(a, Press(Button.DOWN))
    assert "(12,14..15) are open now" in r.feedback, r.feedback
    walk(a, 11, 20, place="Route 23")          # a walk to the exit mat goes through it
    a.save_checkpoint(OUT / "terra_route23_left.state")
    trim(OUT / "terra_route23_left.state")
    print(OUT / "terra_route23_left.state")


if __name__ == "__main__":
    main()
