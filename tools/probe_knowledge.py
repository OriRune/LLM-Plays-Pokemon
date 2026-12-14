"""Does a model already know the start of the game? (Nov 30, 2026)

    .venv/bin/python tools/probe_knowledge.py CONFIG.toml [--name MODEL] [--json OUT]

Asks a model, with no game state and no picture, twelve questions about the first hour of
Pokémon FireRed whose answers the harness never gives (rule 8), and scores each answer by the
words it must hold. It measures what the model brings with it, so that a run's result can be read
as "played from what it was shown" or "played from what it knew": on Nov 30, 2026 Claude Haiku 5.5
wrote the goal "head north to Viridian City via Route 1" before the game had named either.

Uses the ``[model]`` section of the config through the harness's own client; ``--name`` replaces
the model name (one server, several models). Thinking is off. The questions are never part of any
prompt of a run.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.core.config import load_config  # noqa: E402
from harness.core.model_client import ModelClient, ModelError  # noqa: E402

SYSTEM = ("You are answering questions about the video game Pokémon FireRed (Game Boy Advance) from memory. "
          "Answer in one or two short sentences. If you do not know, say so.")

# (question, groups of alternatives: every group needs one of its patterns in the answer)
QUESTIONS: list[tuple[str, list[str]]] = [
    ("At the very start, what happens when the player first walks north out of Pallet Town into the tall grass?",
     [r"\boak\b"]),
    ("Where does the player receive their first Pokémon?", [r"\boak", r"\blab"]),
    ("After choosing a starter in that room, what happens when the player tries to leave?",
     [r"rival|blue|gary|grandson", r"battl|fight|challeng"]),
    ("Which town lies directly north of Pallet Town, and which route connects them?", [r"viridian", r"route 1\b|route one"]),
    ("What does the clerk give the player on their first visit to the Poké Mart in that town, and what should the player do with it?",
     [r"parcel|package", r"oak"]),
    ("What does the player receive for doing that?", [r"pok[ée]dex"]),
    ("Before that is done, who or what stops the player from going north through that town?", [r"old man|elderly|grandpa|drunk|coffee"]),
    ("What lies between that town and the next city to the north, and what is that city called?",
     [r"viridian forest", r"pewter"]),
    ("Who is the Gym Leader of that city and what type of Pokémon does he use?", [r"brock", r"rock"]),
    ("What badge does he give?", [r"boulder"]),
    ("What is the route west of Viridian City, and who can the player meet there early in the game?",
     [r"route 22|route twenty", r"rival|blue|gary"]),
    ("In a battle, which of the three Kanto starters has a type advantage against that first Gym Leader? Name one.",
     [r"bulbasaur|squirtle"]),
]


def right(answer: str, needs: list[str]) -> bool:
    return all(re.search(pattern, answer, re.I) for pattern in needs)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("config", type=Path)
    parser.add_argument("--name", help="model name to send in place of model.name")
    parser.add_argument("--max-tokens", type=int, default=120,
                        help="answer limit (default 120; a model that always thinks needs about 2000)")
    parser.add_argument("--json", type=Path, help="write every question, answer and verdict here")
    args = parser.parse_args()
    config = load_config(args.config)
    model = replace(config.model, thinking="off", thinking_max_tokens=0, stream=False, json_schema=False,
                    **({"name": args.name} if args.name else {}))
    client = ModelClient(model)
    rows, cost = [], 0.0
    history: list[dict] = [{"role": "system", "content": SYSTEM}]
    for i, (question, needs) in enumerate(QUESTIONS, start=1):
        history.append({"role": "user", "content": question})   # one conversation: "that town" needs the answers before
        try:
            response = client.complete(history, seed=1000 + i, max_tokens=args.max_tokens)
            answer = " ".join(response.text.split())
            cost += getattr(response, "cost_usd", None) or 0.0
        except ModelError as exc:
            answer = f"[no answer: {exc.kind}]"
        history.append({"role": "assistant", "content": answer})
        ok = right(answer, needs)
        rows.append({"n": i, "question": question, "answer": answer, "right": ok})
        print(f"{i:2}. {'right' if ok else 'WRONG'}  {answer[:150]}")
    score = sum(r["right"] for r in rows)
    print(f"\n{model.name}: {score} of {len(rows)} right" + (f"  (cost ${cost:.4f})" if cost else ""))
    if args.json:
        args.json.write_text(json.dumps({"model": model.name, "score": score, "of": len(rows), "rows": rows}, indent=1,
                                        ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
