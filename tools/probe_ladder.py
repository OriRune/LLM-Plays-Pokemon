"""Run the goal ladder (WP8.18) once on a checkpoint's goal, outside any run.

    .venv/bin/python tools/probe_ladder.py CONFIG.toml --resume CHECKPOINT [--goal N] [--which]
        [--dry-run] [--json OUT]

Loads the checkpoint with its memory (the adapter's sidecar, ``<checkpoint>.knowledge.json`` and the turn in
``<checkpoint>.loop.json``), then runs ``harness.core.loop.run_ladder`` now, after that turn, on one goal:
``--goal N`` (the N-th of the goals), else the oldest; ``--which`` asks rung 0 among all goals instead. Age and
the gap do not apply. The repeated actions of the last question come from the run's ``turns.jsonl`` when the
checkpoint is in a trial folder (the last ``stuck.escalation_turns`` turns up to the checkpoint's), else none.

Prints every rung's prompt, the raw reply, the answer and what came of it, then the outcome, the changes and
what the model would be told. Plays nothing and writes nothing into the run: the knowledge base is a copy in
memory, and the emulator is this process's own.

``--dry-run`` calls no model: each rung gets the answer that leads on to the next (0, "no"; rung 0 the oldest;
the last question a placeholder), so every prompt is shown with its evidence. Without it the config's
``[model]`` is called through the harness's client with thinking off, as the loop calls it.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.core.config import load_config  # noqa: E402
from harness.core.loop import describe_presses, ladder_candidates, oldest_goal, run_ladder  # noqa: E402
from harness.core.memory import KnowledgeBase  # noqa: E402
from harness.core.model_client import ModelResponse  # noqa: E402

_FORM = re.compile(r"Reply with only this JSON object: (.*)$", re.M)


class DryModel:
    """Answers each ladder question so that the ladder goes on to the next one; calls nothing."""

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, messages, *, seed, schema=None, max_tokens=None, thinking=None):
        self.calls += 1
        form = _FORM.findall(messages[-1]["content"] if isinstance(messages[-1]["content"], str) else "")
        form = form[-1] if form else ""
        if "<a number from 1" in form:
            text = json.dumps({"answer": 1})
        elif "<a number from 0" in form:
            text = json.dumps({"answer": 0})
        elif '"yes"' in form or '"no"' in form:
            text = json.dumps({"answer": "no"})
        else:
            text = json.dumps({"answer": "(dry run: no answer)"})
        return ModelResponse(text=text, thinking="", thinking_source="none", truncated=False, finish_reason="stop",
                             prompt_tokens=None, completion_tokens=None, cached_tokens=None, server_timings=None,
                             latency_s=0.0, attempts=1, raw="{}")


def _repeats(checkpoint: Path, turn: int, last: int) -> tuple[list[tuple[str, int]], int]:
    """The action lists sent twice or more over the last ``last`` turns up to ``turn``, from the trial's log."""
    log = checkpoint.parent.parent / "turns.jsonl"
    if not log.is_file():
        return [], 0
    from harness.core.runlog import read_trial
    records = [r for r in read_trial(log.parent).records if r.turn <= turn and not r.skipped and r.actions][-last:]
    counts = Counter(describe_presses(r.actions) for r in records)
    return [(a, n) for a, n in counts.most_common(3) if n >= 2], len(records)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("config")
    ap.add_argument("--resume", required=True, type=Path, help="a checkpoint .state with its sidecars")
    ap.add_argument("--goal", type=int, help="the goal's number (1 for the first goal)")
    ap.add_argument("--which", action="store_true", help="ask rung 0 (which goal) among all the goals")
    ap.add_argument("--dry-run", action="store_true", help="call no model; answer so that every rung is shown")
    ap.add_argument("--json", type=Path, help="write the ladder's log entry here")
    args = ap.parse_args(argv)

    config = load_config(args.config)
    cp = args.resume
    loop = json.loads(cp.with_name(cp.name + ".loop.json").read_text(encoding="utf-8"))
    turn = int(loop["turn"])
    p = config.prompt
    k = KnowledgeBase.load(cp.with_name(cp.name + ".knowledge.json"), p.knowledge_max_entries, p.knowledge_entry_tokens,
                           restate_share=p.knowledge_restate_share, when_full=p.knowledge_full, place_notes_max=p.place_notes_max,
                           place_note_tokens=p.place_note_tokens, next_tokens=p.next_tokens)
    k.path = None                       # a copy: nothing is written back
    if not k.goals:
        print("The checkpoint's knowledge base holds no goal.")
        return 2

    from harness.__main__ import gen3_adapter_factory
    adapter = gen3_adapter_factory(config)
    adapter.resume(cp, keep_memory=True)
    obs = adapter.observe()

    goal = None
    candidates = ladder_candidates(config, k, turn, any_age=True)
    if args.goal is not None:
        if not 1 <= args.goal <= len(k.goals):
            print(f"--goal must be from 1 to {len(k.goals)}")
            return 2
        goal = k.goals[args.goal - 1]
    elif not args.which:
        goal = oldest_goal(k, list(k.goals))

    def spot(text: str) -> str | None:
        stamp = k.goal_stamp(text)
        return adapter.spot_of(text, about=stamp.about if stamp else None)

    repeats, counted = _repeats(cp, turn, config.stuck.escalation_turns)
    model = DryModel() if args.dry_run else _client(config)
    print(f"Checkpoint {cp} after turn {turn}; location {obs.location}; story mark {obs.story_mark}")
    print("Goals: " + "; ".join(f"{i}. {g}" for i, g in enumerate(k.goals, start=1)))
    out = run_ladder(config, k, model, seed=config.run.base_seed, turn=turn, location=obs.location,
                     candidates=candidates, goal=goal, evidence=adapter.goal_evidence, spot=spot,
                     mark=obs.story_mark, repeats=repeats, repeats_turns=counted, about=adapter.place_of,
                     trigger="probe")
    info = out.info
    print(f"\nGoal: {info['goal']!r} (age {info['age']} turns)")
    for r in info["rungs"]:
        print(f"\n===== rung {r['rung']} ({r['name']}) =====")
        if "skipped" in r:
            print(f"skipped: {r['skipped']}")
            continue
        print(r["prompt"])
        for a in r.get("attempts", []):
            print(f"-- invalid ({a['invalid_reason']}): {a['raw']!r}")
        print(f"-- reply: {r['raw']!r}")
        print(f"-- answer: {r['answer']!r}" + (f", text {r['text']!r}" if r.get("text") else "")
              + (" (unanswered)" if r.get("unanswered") else ""))
        print(f"-- check: {r.get('check')}; outcome: {r.get('outcome')}")
    print(f"\nOutcome: {info['outcome']}")
    for c in out.changes:
        print(f"  change: {c.line()}")
    print(f"Told: {out.notice}")
    if args.json:
        args.json.write_text(json.dumps(info, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


def _client(config):
    from harness.core.model_client import ModelClient
    return ModelClient(config.model)


if __name__ == "__main__":
    raise SystemExit(main())
