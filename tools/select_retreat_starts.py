"""Choose the retreat starts of the memory-bundle experiment (WP5.7) by the rule of design_v2 §2.3, from
checkpoint-time information only.

    .venv/bin/python tools/select_retreat_starts.py [--runs runs] [--out retreat_starts.json]

Trajectories (the design's population): the Qwen 4 chain ``20261205-023304_*`` (its own numbered checkpoints; the
history read back through the runs it was resumed from) and the M2 bench trials of the base and claimcheck arms
(``runs/bench/*_m2_moon_memory_full`` tagged with ``bench_strata_qwen4_mem_base.toml`` or ``_claimcheck.toml``;
their history is the trial's own, from turn 4851). A numbered checkpoint c (the state after turn c) is a start when,
from the records of turns up to c and the checkpoint itself:

- Mt. Moon B2F was entered before c (a record of the trajectory's own run whose location is ``Mt. Moon - B2F``; the
  records of the runs it was resumed from are another model's play, not this trajectory's);
- Cerulean City (or a building of it) was never entered;
- the checkpoint's location is on the west side: Route 4 (no part named, or its west part) or its Pokémon Center, Route 3, Pewter
  City, Route 2 or Viridian (a label equal to one of these or starting with it followed by " - " or " (", so Route 22
  to 25 are not Route 2; "Viridian" takes Viridian City and Viridian Forest);
- a Mt. Moon map was left at most 50 turns before c (the last record in Mt. Moon is at most 50 turns before c);
- the walk to the Mt. Moon 1F entrance (a warp of the current map to ``MAP_MT_MOON_1F``) is more than 10 steps (the
  planner's walk of the adapter's ``observe`` on the loaded checkpoint; none on another map).

The chain: the earliest qualifying checkpoint in each 500-turn block (by checkpoint turn). A bench trial: its first
qualifying checkpoint. Every checkpoint's values are written to ``--out`` (JSON). The M2 trials of the other arms are
listed under ``outside_population`` with their first qualifying checkpoint, for the record only. Reads the run
folders only; needs the ROM (``POKEMON_ROM``) for the location's part and the walk.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

CHAIN = "20261205-023304_Qwen4-35B-A3B-UD-Q4_K_M_resume_full"
M2_ARMS = ("bench_strata_qwen4_mem_base.toml", "bench_strata_qwen4_mem_claimcheck.toml")
WEST = ("Route 4", "Route 3", "Pewter City", "Route 2", "Viridian")
BLOCK = 500
LEFT_MOON = 50
NEAR_ENTRANCE = 10


def at_place(label: str, name: str) -> bool:
    """``label`` is the place ``name`` or a part of it, a building of it ("X - ...") or a part ("X (... part)");
    "Viridian" takes every "Viridian ..." label."""
    if name == "Viridian":
        return label.startswith("Viridian")
    return label == name or label.startswith(name + " - ") or label.startswith(name + " (")


def west_side(label: str) -> bool:
    """On the west side (see the module docstring). Route 4 counts with no part named or as its west part only: its
    other parts (east, middle) lie past Mt. Moon, on the way to Cerulean City, so a player there has not retreated."""
    if not label:
        return False
    if label.startswith("Route 4 (") and not label.startswith("Route 4 (west part)"):
        return False
    return any(at_place(label, w) for w in WEST)


def history(trial_dir: Path) -> list[tuple[int, str]]:
    """(turn, location label at the start of that turn) of the trajectory: the trial's own records. The runs it was
    resumed from are other trajectories (the Qwen 4 game began at turn 1554 from another model's save, which had
    entered B2F at turn 773; the design reads the Qwen 4 chain from its own first turn, §2.3)."""
    from harness.core.story import follow_chain
    chain, _ = follow_chain(trial_dir)
    out: list[tuple[int, str]] = []
    for folder, last in chain[-1:]:
        floor = out[-1][0] if out else 0
        with open(folder / "turns.jsonl", encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                t = int(r.get("turn") or 0)
                if last is not None and t > last:
                    break
                if t > floor:
                    loc = (r.get("extra") or {}).get("location") or (r.get("facts") or {}).get("location") or ""
                    out.append((t, str(loc)))
    return out


def log_values(hist: list[tuple[int, str]], c: int) -> dict[str, Any]:
    """What the records of turns up to ``c`` say: B2F entered, Cerulean entered, the last turn in Mt. Moon."""
    upto = [(t, loc) for t, loc in hist if t <= c]
    b2f = [t for t, loc in upto if at_place(loc, "Mt. Moon - B2F")]
    cerulean = [t for t, loc in upto if at_place(loc, "Cerulean City")]
    moon = [t for t, loc in upto if loc.startswith("Mt. Moon")]
    return {"b2f_first": b2f[0] if b2f else None, "cerulean_first": cerulean[0] if cerulean else None,
            "moon_last": moon[-1] if moon else None, "records": len(upto)}


def game_values(adapter, cp: Path) -> dict[str, Any]:
    """Load the checkpoint and read: the location with its part, the tile, and the walk to the Mt. Moon 1F entrance."""
    from harness.gen3.tilemap import warp_destinations
    adapter.resume(cp, keep_memory=True)
    obs = adapter.observe()
    profile = adapter.profile
    warps = warp_destinations(adapter.bridge, profile.symbol("gMapHeader"))
    entrances = [tile for tile, (_, group, num) in warps.items() if profile.map_constant(group, num) == "MAP_MT_MOON_1F"]
    ways = adapter._last_ways[3] if adapter._last_ways is not None else None
    steps = None
    for tile in entrances:
        way = ways.way(tile) if ways is not None else None
        if way is not None and (steps is None or way.steps < steps):
            steps = way.steps
    part = adapter._reading[0].part if adapter._reading is not None else None
    loc = obs.location
    return {"location": loc, "part": part, "label": f"{loc} ({part})" if part else loc,
            "tile": [obs.facts.get("x"), obs.facts.get("y")], "mode": obs.facts.get("mode_detail"),
            "entrances": [list(t) for t in entrances], "entrance_steps": steps}


def judge(c: int, logv: dict[str, Any], gv: dict[str, Any]) -> dict[str, Any]:
    checks = {
        "b2f_before": logv["b2f_first"] is not None and logv["b2f_first"] <= c,
        "never_cerulean": logv["cerulean_first"] is None,
        "west_side": west_side(gv["label"]),
        "left_moon_recently": logv["moon_last"] is not None and c - logv["moon_last"] <= LEFT_MOON,
        "entrance_not_near": gv["entrance_steps"] is None or gv["entrance_steps"] > NEAR_ENTRANCE,
    }
    return {"checks": checks, "qualifies": all(checks.values())}


def trajectories(runs_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(the population, the other M2 trials) as ``{"run", "kind", "trial_dir", "tags"}``."""
    inside = [{"run": CHAIN, "kind": "chain", "trial_dir": runs_dir / CHAIN / "trial_1", "tags": {}}]
    outside = []
    for run in sorted((runs_dir / "bench").glob("*_m2_moon_memory_full")):
        try:
            info = json.loads((run / "run.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        tags = info.get("tags") or {}
        if tags.get("bench") != "M2" or "bench_budget" in tags:
            continue
        row = {"run": f"bench/{run.name}", "kind": "m2", "trial_dir": run / "trial_1", "tags": tags}
        (inside if tags.get("bench_config") in M2_ARMS else outside).append(row)
    return inside, outside


def evaluate(adapter, traj: dict[str, Any]) -> list[dict[str, Any]]:
    from harness.core.saves import read_checkpoint
    trial_dir = Path(traj["trial_dir"])
    hist = history(trial_dir)
    rows = []
    for cp in sorted((trial_dir / "checkpoints").glob("turn_*.state")):
        c = read_checkpoint(cp).turn
        logv = log_values(hist, c)
        gv = game_values(adapter, cp)
        rows.append({"run": traj["run"], "checkpoint": f"checkpoints/{cp.name}", "turn": c, **logv, **gv,
                     **judge(c, logv, gv)})
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--runs", default=str(ROOT / "runs"))
    ap.add_argument("--out", default="retreat_starts.json")
    args = ap.parse_args(argv)
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter

    t0 = time.time()
    runs_dir = Path(args.runs).resolve()
    adapter = Gen3Adapter(MgbaBridge(Path(os.environ.get("POKEMON_ROM", ROOT / "Pokemon Fire Red.gba"))))
    inside, outside = trajectories(runs_dir)
    starts, rows_all, other = [], [], []
    for traj in inside:
        rows = evaluate(adapter, traj)
        rows_all += rows
        good = [r for r in rows if r["qualifies"]]
        if traj["kind"] == "chain":
            blocks: dict[int, dict[str, Any]] = {}
            for r in good:
                blocks.setdefault(r["turn"] // BLOCK, r)
            starts += [{**r, "why": f"earliest qualifying checkpoint of block {b * BLOCK}..{b * BLOCK + BLOCK - 1}"}
                       for b, r in sorted(blocks.items())]
        elif good:
            starts.append({**good[0], "why": "first qualifying checkpoint of the trial",
                           "config": traj["tags"].get("bench_config"), "seed": traj["tags"].get("bench_seed")})
        print(f"{traj['run']}: {len(rows)} checkpoints, {len(good)} qualify", flush=True)
    for traj in outside:
        rows = evaluate(adapter, traj)
        good = [r for r in rows if r["qualifies"]]
        other.append({"run": traj["run"], "config": traj["tags"].get("bench_config"), "seed": traj["tags"].get("bench_seed"),
                      "first_qualifying": good[0]["turn"] if good else None, "qualifying": [r["turn"] for r in good]})
    out = {
        "rule": "design_v2.md §2.3 (WP5.7), checkpoint-time information only",
        "made": time.strftime("%Y-%m-%d %H:%M:%S"),
        "seconds": round(time.time() - t0),
        "population": [t["run"] for t in inside],
        "starts": starts,
        "checkpoints": rows_all,
        "outside_population": other,
    }
    Path(args.out).write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    print(f"{len(starts)} starts:")
    for r in starts:
        print(f"  {r['run']} turn {r['turn']}: {r['label']} {r['tile']}, entrance {r['entrance_steps']} steps, "
              f"B2F first {r['b2f_first']}, Mt. Moon last {r['moon_last']} ({r['why']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
