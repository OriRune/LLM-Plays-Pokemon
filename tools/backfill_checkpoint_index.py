"""Backfill ``checkpoints/index.jsonl`` (WP5.9) for trials played before event checkpoints existed.

Reads a trial's ``turns.jsonl`` and finds the moments the live harness would have saved at (the Gen 3 rules
of ``harness/gen3/savepoints.py`` over the logged start-of-turn facts, and the stalls in ``extra.stuck``),
then runs the core's own rules (``harness/core/eventsaves.py``, in its dry mode: the same gap, cap and wait)
over them. The index it gives has one line per checkpoint already on disk (interval, milestone, manual),
labelled with the moments of its turn, and one line per moment that had no checkpoint of its own, with
``file`` null, ``why`` ``backfill`` and ``would_be`` the event file it would have been. Nothing is ever
written but the index, and that only with ``--write`` (refused when the trial has an index already).

    .venv/bin/python tools/backfill_checkpoint_index.py RUN_OR_TRIAL [...] [--chain] [--write | --out DIR]
                                                        [--gap 25] [--cap 120] [--wait 10] [--summary]

A run folder means each of its trials; ``--chain`` adds the trials a trial was resumed from
(``story.follow_chain``). Without ``--write`` or ``--out`` it prints a table (``eventsaves.format_index``)
and the counts; ``--out DIR`` writes ``DIR/<run>__<trial>.index.jsonl``. ``python -m harness checkpoints``
lists an index written with ``--write``.

What a log cannot show: maps passed through within one turn (only each turn's first reading is logged), a
boss battle whose intro text was not in the turn's text seen or the next turn's screen, and the parts of a
place before WP7.43 logged ``part``. A trial resumed from a save learns the maps known before it from the
save's adapter sidecar (``arrivals``) when ``start/checkpoint.state.adapter.json`` is there.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.core.eventsaves import INDEX_NAME, format_index  # noqa: E402
from harness.core.eventsaves import backfill as _backfill  # noqa: E402
from harness.core.story import follow_chain  # noqa: E402
from harness.gen3.backfill import log_moments, rows  # noqa: E402


def backfill(trial: Path, *, gap: int = 25, cap: int = 120, wait: int = 10) -> list[dict]:
    """The backfilled index lines of one trial: the Gen 3 moments of its log under the core's rules."""
    return _backfill(trial, *log_moments(trial), gap=gap, cap=cap, wait=wait)

def trials_of(source: Path, chain: bool) -> list[Path]:
    if (source / "turns.jsonl").is_file():
        found = [source]
    else:
        found = sorted((p for p in source.glob("trial_*") if (p / "turns.jsonl").is_file()),
                       key=lambda p: int(p.name[6:]) if p.name[6:].isdigit() else 0)
    if not chain:
        return found
    out: list[Path] = []
    for t in found:
        for path, _ in follow_chain(t)[0]:
            if path not in out:
                out.append(path)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("sources", nargs="+", type=Path, help="run or trial folders")
    ap.add_argument("--chain", action="store_true", help="also the trials each was resumed from")
    ap.add_argument("--write", action="store_true", help="write checkpoints/index.jsonl into each trial (not over one)")
    ap.add_argument("--out", type=Path, help="write DIR/<run>__<trial>.index.jsonl instead")
    ap.add_argument("--gap", type=int, default=25)
    ap.add_argument("--cap", type=int, default=120)
    ap.add_argument("--wait", type=int, default=10)
    ap.add_argument("--summary", action="store_true", help="only the counts, no table")
    args = ap.parse_args(argv)
    trials = [t for s in args.sources for t in trials_of(s, args.chain)]
    if not trials:
        print("no trial with a turns.jsonl found", file=sys.stderr)
        return 2
    for trial in trials:
        name = f"{trial.parent.name}/{trial.name}"
        lines = backfill(trial, gap=args.gap, cap=args.cap, wait=args.wait)
        counts = Counter()
        for line in lines:
            kind = "existing checkpoint" if line.get("file") else ("would be saved" if line.get("would_be") else
                                                                   f"held back ({line.get('why')})")
            for label in line.get("labels") or ["(none)"]:
                counts[(kind, label)] += 1
        turns = sum(1 for _ in rows(trial / "turns.jsonl")) if args.summary else None
        print(f"== {name}" + (f" ({turns} turns)" if turns is not None else ""))
        for (kind, label), n in sorted(counts.items()):
            print(f"   {kind:20} {label:12} {n}")
        if args.write:
            target = trial / "checkpoints" / INDEX_NAME
            if target.exists():
                print(f"   {target} exists; not written", file=sys.stderr)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines), encoding="utf-8")
                print(f"   wrote {target}")
        elif args.out:
            args.out.mkdir(parents=True, exist_ok=True)
            target = args.out / f"{trial.parent.name}__{trial.name}.index.jsonl"
            target.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines), encoding="utf-8")
            print(f"   wrote {target}")
        if not args.summary and not args.out and not args.write:
            entries = [{**x, "trial": name} for x in lines]
            print(format_index(entries, unsaved=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
