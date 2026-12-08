"""Rebuild the "What you have learned in this game" section (WP8.33) for a logged turn of a run made before it.

    .venv/bin/python tools/learned_from_log.py RUN_DIR TURN [--from-turn N] [--tokens 400] [--json OUT]

The ledger of battles and item uses (``harness.gen3.learned.Learned``) is rebuilt by replaying the turn
records of the run's chain (``resumed_from`` followed back) from ``--from-turn`` (default: the first turn of
the oldest run followed, at most ``--runs`` runs back) up to TURN: each record's facts are the reading the act
began on, the next record's the reading it ended on, and the act's text boxes are its ``seen_text`` (the box
on screen at the end of an act is not in the log, so a result that was on screen when the act ended is
missed). Then the checkpoint of TURN (``turn_NNNNNN.state`` or ``manual_NNNNNN.state`` in the trial's
``checkpoints/``) is loaded into a fresh adapter (the exploration memory and the event log are the
sidecar's), the replayed ledger is merged in, and the section is printed for the goals of that checkpoint's
knowledge sidecar. ``--json OUT`` writes the adapter sidecar with the ledger added, for a test fixture.

``learned_prefix`` (WP5.7, the bench's ``Recipe.learned_prefix``) rebuilds the ledger from a prefix of the log only:
the records before a cut turn, the act clock counted with ``clues_from_log.acts_in``, and the last act's ending
reading taken from the start state the prefix ends at, never from a later record.

Needs the ROM (``POKEMON_ROM`` or the project root). Reads the run folders only; writes nothing else.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.gen3.learned import Learned, reading_from_data  # noqa: E402


def chain(run: Path, runs: int) -> list[Path]:
    """The run folders of the chain, oldest first (``run.json`` ``resumed_from``), at most ``runs``."""
    out = [run]
    while len(out) < runs:
        info = json.loads((out[0] / "run.json").read_text(encoding="utf-8"))
        src = (info.get("resumed_from") or {}).get("run")
        if not src or not (run.parent / src).is_dir():
            break
        out.insert(0, run.parent / src)
    return out


def records(runs: list[Path], first: int, last: int) -> list[dict]:
    """The turn records from ``first`` to ``last`` (a later run's record wins a tie)."""
    by_turn: dict[int, dict] = {}
    for run in runs:
        with open(run / "trial_1" / "turns.jsonl", encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if first <= r["turn"] <= last:
                    by_turn[r["turn"]] = r
    return [by_turn[t] for t in sorted(by_turn)]


def replay(recs: list[dict], learned: Learned, end_act: int, last_turn: int) -> Learned:
    """Feed the records to ``learned`` (see the module docstring), acting the turns up to ``last_turn`` (a
    record after it only gives the reading the last act ended on); the act clock ends at ``end_act``."""
    acts = [r for r in recs if not r.get("skipped") and r["turn"] <= last_turn]
    act = end_act - len(acts)
    for i, r in enumerate(recs):
        start = reading_from_data(r.get("facts") or {})
        learned.see(start, act)
        if r.get("skipped") or r["turn"] > last_turn:
            continue
        act += 1
        learned.begin_act()
        if i + 1 < len(recs):
            learned.see(reading_from_data(recs[i + 1].get("facts") or {}), act)
        extra = r.get("extra") or {}
        learned.end_act(extra.get("seen_text") or [], r.get("feedback"), act)
    return learned


def _acts_in(record: dict) -> int:
    """``clues_from_log.acts_in``: the act calls a logged turn made (skipped 0, a manual burst one per press)."""
    tools = str(ROOT / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    from clues_from_log import acts_in
    return acts_in(record)


def replay_prefix(recs: list[dict], learned: Learned, end_act: int, final: dict) -> Learned:
    """As ``replay``, for the records of a prefix only (WP5.7, ``learned_prefix``): every record in ``recs`` is acted,
    the act clock moved by ``acts_in`` per record (skipped turns 0, the operator's manual bursts one per press) so
    that it ends at ``end_act`` after the last one, and the reading the last act ended on is ``final`` (the facts of
    the frozen start state the prefix ends at), never a later record's."""
    act = end_act - sum(_acts_in(r) for r in recs)
    for i, r in enumerate(recs):
        learned.see(reading_from_data(r.get("facts") or {}), act)
        n = _acts_in(r)
        if not n:
            continue
        act += n
        learned.begin_act()
        end = recs[i + 1].get("facts") if i + 1 < len(recs) else final
        learned.see(reading_from_data(end or {}), act)
        extra = r.get("extra") or {}
        learned.end_act(extra.get("seen_text") or [], r.get("feedback"), act)
    return learned


def learned_prefix(trial_dir: Path, cut_turn: int, final: dict, end_act: int, profile) -> tuple[Learned, list[str]]:
    """The ledger (``Learned``) of the records of turns before ``cut_turn`` of ``trial_dir`` and the runs it
    descends from (``recap.prefix_dicts``: branch-aware, nothing at or after the cut read), acted onto an act clock
    that reads ``end_act`` at the cut, the last act ending on ``final`` (the start state's facts, as the adapter
    observes them). Returns the ledger and notes (``tests/test_prefix_leakage.py``: later records change nothing)."""
    from harness.core.recap import prefix_dicts

    recs, notes, fresh = prefix_dicts(trial_dir, cut_turn)
    start = max(fresh, default=0)       # a run resumed with fresh memory began its ledger anew (adapter.resume)
    if start:
        notes.append(f"the ledger starts at turn {recs[start].get('turn')}: that run was resumed with fresh memory")
    return replay_prefix(recs[start:], Learned.for_profile(profile), end_act, final), notes


def checkpoint(run: Path, turn: int) -> Path:
    cps = run / "trial_1" / "checkpoints"
    for name in (f"turn_{turn:06d}.state", f"manual_{turn:06d}.state"):
        if (cps / name).is_file():
            return cps / name
    raise SystemExit(f"no checkpoint for turn {turn} in {cps}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", type=Path)
    ap.add_argument("turn", type=int)
    ap.add_argument("--from-turn", type=int, default=None)
    ap.add_argument("--runs", type=int, default=2, help="runs of the chain to follow back (default 2)")
    ap.add_argument("--tokens", type=int, default=400)
    ap.add_argument("--json", type=Path, default=None, help="write the sidecar with the ledger here")
    args = ap.parse_args(argv)

    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter

    rom = Path(os.environ.get("POKEMON_ROM", ROOT / "Pokemon Fire Red.gba"))
    adapter = Gen3Adapter(MgbaBridge(rom))
    state = checkpoint(args.run, args.turn)
    sidecar = json.loads(state.with_name(state.name + ".adapter.json").read_text(encoding="utf-8"))
    end_act = int((sidecar.get("events") or {}).get("acts", 0))
    runs = chain(args.run, args.runs)
    first = args.from_turn if args.from_turn is not None else min(
        json.loads(line)["turn"] for line in open(runs[0] / "trial_1" / "turns.jsonl", encoding="utf-8"))
    # a checkpoint is written after its turn's act: the record after it holds the reading it was saved on
    recs = records(runs, first, args.turn + 1)
    ledger = replay(recs, Learned.for_profile(adapter.profile), end_act, args.turn)

    adapter.load_checkpoint(state)
    adapter.learned.load_json(ledger.to_json())
    adapter.learned.take_events(adapter.events.events)
    adapter.observe()
    know_path = state.with_name(state.name + ".knowledge.json")
    goals: list[str] = []
    if know_path.is_file():
        k = json.loads(know_path.read_text(encoding="utf-8"))
        goals = list(k.get("pinned") or []) + list(k.get("goals") or []) + list(k.get("side_goals") or [])
    text = adapter.game_knowledge(goals, args.tokens)
    print(f"# {args.run.name} turn {args.turn} ({adapter._reading[0].location}); replayed turns {first}..{args.turn}")
    print(f"# goals: {goals}")
    print(text or "(none)")
    if text:
        print(f"# about {-(-len(text) // 4)} tokens")
    if args.json is not None:
        sidecar["learned"] = adapter.learned.to_json()
        args.json.write_text(json.dumps(sidecar, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
