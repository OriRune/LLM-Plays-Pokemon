"""Rebuild the battle-transcript proof fixtures (WP8.52) from the runs they come from.

    .venv/bin/python tools/build_transcript_fixtures.py [--out tests/fixtures/transcript]

Each fixture is the game at the start of one logged turn: the run's nearest earlier checkpoint is loaded as
the loop resumes one (``tools/probe_score.Replay``) and the logged actions are played through
``Gen3Adapter.act`` up to that turn, every turn's facts checked against the log first. The state is saved
with ``save_checkpoint`` and its adapter sidecar is cut to what a load needs (milestones, settled, the
transcript built on the way): the battle acts these fixtures test read no exploration memory. Reads ``runs/``
only.
"""
from __future__ import annotations

import argparse
import glob
import importlib.util
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# name -> (run, checkpoint turn, the turn the fixture starts)
CASES = {
    "absorb_turn7962": ("20261206-190256", 7950, 7962),     # SHIFT to Blastoise, then Oddish's Absorb on it
    "metapod_turn2110": ("20261129-125250", 2100, 2110),    # Metapod KO, the change question, Caterpie sent out
    "magnemite_turn7806": ("20261206-190256", 7800, 7806),  # Tackle, not very effective, a knockout
    "fury_turn8191": ("20261206-205735", 8150, 8191),       # Fury Attack hit 2 times
    "powder_turn8503": ("20261206-215512", 8500, 8503),     # the foe's POISONPOWDER doesn't affect ODDISH
}
KEEP = ("version", "milestones_at_start", "milestones_reached", "settled", "settle_how", "transcript")


def _probe_score():
    spec = importlib.util.spec_from_file_location("probe_score", ROOT / "tools" / "probe_score.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["probe_score"] = mod
    spec.loader.exec_module(mod)
    return mod


def _key(ps, facts: dict) -> str:
    """``probe_score.facts_key`` with the last battle's outcome label as the reader writes it today (a run of
    Dec 6, 2026 logged "teleported", the reader now says "mon teleported")."""
    return json.dumps(ps.facts_key(facts), default=str).replace('\\"mon teleported\\"', '\\"teleported\\"')


def trim_sidecar(state: Path) -> None:
    side = Path(str(state) + ".adapter.json")
    data = json.loads(side.read_text(encoding="utf-8"))
    side.write_text(json.dumps({k: data[k] for k in KEEP if k in data}, indent=1) + "\n", encoding="utf-8")


def build(name: str, out: Path) -> None:
    from harness.core.runner import _norm
    ps = _probe_score()
    run, ckpt, start = CASES[name]
    trial = Path(glob.glob(str(ROOT / "runs" / f"{run}*" / "trial_1"))[0])
    recs = {}
    for line in open(trial / "turns.jsonl", encoding="utf-8"):
        r = json.loads(line)
        recs[r["turn"]] = r
    rp = ps.Replay(os.environ["POKEMON_ROM"], trial)
    t = rp.from_checkpoint(trial / "checkpoints" / f"turn_{ckpt:06d}.state")
    while True:
        obs = rp.adapter.observe()
        if _key(ps, _norm(obs.facts)) != _key(ps, recs[t].get("facts") or {}):
            raise SystemExit(f"{name}: turn {t} does not match the log")
        if t == start:
            break
        rp.act(recs[t])
        t += 1
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{name}.state"
    rp.adapter.save_checkpoint(path)
    trim_sidecar(path)
    print(f"{name}: {path} ({run} turn {start})")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=str(ROOT / "tests" / "fixtures" / "transcript"))
    ap.add_argument("names", nargs="*", default=list(CASES))
    a = ap.parse_args(argv)
    for name in a.names:
        build(name, Path(a.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
