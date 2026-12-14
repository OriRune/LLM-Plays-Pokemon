"""Build ``tests/fixtures/wp860/`` (WP8.60: the record of ground opened with boulders).

    POKEMON_ROM="/path/Pokemon Fire Red.gba" .venv/bin/python tools/build_wp860_fixtures.py

From the Luna and Terra games in ``runs/`` (read only).

* ``luna_vr1f_40401``: ``turn_040350`` of 20261212-165901 with its rebuilt record, played to the start of T40401: the
  boulder at (19,15), 17 pushes into a whole run; T40401 and T40402 push it onto (20,16).
* ``luna_vr2f_36840``: ``turn_036800`` of 20261212-064339, played to the start of T36840: the boulder on its starting
  tile; T36840 to T36842 push it onto (2,19), and T36842 ends in a battle.
  Each state's sidecar keeps only what a load needs and ``progress``.
* ``log.json``: the fields ``tools/progress_from_log.py`` reads of T36836 to T36850 and T40376 to T40412 (Luna) and of
  T7526 to T7545 (Terra, a line with left-out pushes), and what it takes from the ROM of the maps there.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import progress_from_log as pl  # noqa: E402

OUT = ROOT / "tests" / "fixtures" / "wp860"
LUNA_A = ROOT / "runs" / "20261212-064339_gpt-6-luna_resume_full" / "trial_1"
LUNA_B = ROOT / "runs" / "20261212-165901_gpt-6-luna_resume_full" / "trial_1"
TERRA = ROOT / "runs" / "20261208-183455_gpt-6.1-terra_resume_full" / "trial_1"
STATES = (("luna_vr1f_40401", LUNA_B, "turn_040350.state", 40350, 40401),
          ("luna_vr2f_36840", LUNA_A, "turn_036800.state", 36800, 36840))
LOGS = (("luna_2f", LUNA_A, 36836, 36850), ("luna_1f", LUNA_B, 40376, 40412), ("terra_1f", TERRA, 7526, 7545))
KEEP = ("version", "progress", "milestones_at_start", "milestones_reached", "settled", "settle_how", "events")


def main() -> None:
    import continue_from as cf
    OUT.mkdir(parents=True, exist_ok=True)
    maps = pl.RomMaps()
    for name, trial, checkpoint, at, turn in STATES:
        got, _ = pl.rebuild(trial, [at], maps, {at: pl.clock_of(trial / "checkpoints" / checkpoint)})
        for t, adapter, _, _ in pl.replayed(trial, checkpoint, turn - 1, got[at]):
            if t == turn - 1:
                adapter.observe()
                adapter.save_checkpoint(OUT / f"{name}.state")
        side = OUT / f"{name}.state.adapter.json"
        data = {k: v for k, v in json.loads(side.read_text(encoding="utf-8")).items() if k in KEEP}
        data["events"] = {"acts": data["events"]["acts"]}
        side.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
    log: dict = {}
    keys = set()
    for name, trial, first, last in LOGS:
        rows = [pl.slim(json.dumps(r).encode()) for r in cf.read_turns(trial, first, last).values()]
        log[name] = [{**r, "walks": [{k: w.get(k) for k in ("start", "end", "paths", "ended", "face")}
                                     for w in r["walks"]]} for r in rows]
        keys |= {"{}.{}".format(*r["map"]) for r in rows}
    log["maps"] = {k: [list(maps.of(k)[0].items()), [[list(t), v, o] for t, (v, o) in maps.of(k)[1].items()], maps.of(k)[2]]
                   for k in sorted(keys)}
    (OUT / "log.json").write_text(json.dumps(log, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
