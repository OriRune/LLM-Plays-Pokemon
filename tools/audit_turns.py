"""Turn logs boiled down for a log audit, and one turn in full.

After a run, readers (agents or people) go through every turn looking for what the harness said
wrongly, unclearly or not at all. A turn record is far too long to read by the hundred (the whole
prompt is in it), so ``digest`` writes one short block per turn: where the player was and where the
turn left them, what was on screen, what the model asked for and what ran, the result line, the text
seen, the model's reasoning, its memory changes, and flags (skipped, retried, rescued, a nudge, a
person's intervention, a settle cap, a slow call). ``show`` prints one turn in full when a finding
depends on the exact prompt.

    .venv/bin/python tools/audit_turns.py digest RUN_OR_TRIAL_DIR OUT_DIR [--parts N] [--first T] [--last T]
    .venv/bin/python tools/audit_turns.py show RUN_OR_TRIAL_DIR TURN [prompt|reply|facts|extra|all]

A resumed trial is followed back through the runs it was resumed from (``harness.core.story.
follow_chain``), so one command covers a whole game. Nothing is written into a run folder.
How an audit is run is in AGENTS.md ("Log audit").
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.core.story import follow_chain  # noqa: E402


def trial_dir(path: str) -> Path:
    p = Path(path)
    if (p / "turns.jsonl").is_file():
        return p
    trials = sorted(q for q in p.glob("trial_*") if (q / "turns.jsonl").is_file())
    if not trials:
        raise SystemExit(f"no turns.jsonl under {p}")
    return trials[-1]


def records(path: str) -> dict[int, dict]:
    """Every turn record of the trial and of the trials it was resumed from, by turn number."""
    chain, notes = follow_chain(trial_dir(path))
    for note in notes:
        print("note:", note, file=sys.stderr)
    out: dict[int, dict] = {}
    for folder, limit in chain:
        with open(folder / "turns.jsonl", encoding="utf-8") as lines:
            for line in lines:
                try:
                    r = json.loads(line)
                except ValueError:  # a torn last line of a run that is still being written
                    continue
                if limit is None or r["turn"] <= limit:
                    r["_run"] = folder.parent.name[:15]
                    out[r["turn"]] = r
    return out


def cut(text, n: int) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def actions_text(actions) -> str:
    out = []
    for x in actions or []:
        if isinstance(x, dict) and "walk_to" in x:
            out.append(f"walk{tuple(x['walk_to'])}")
        elif isinstance(x, dict) and "choose" in x:
            out.append(f"choose({x['choose']})")
        elif isinstance(x, dict) and "go_to" in x:
            out.append(f"goto({x['go_to']})")
        elif isinstance(x, dict) and "explore" in x:
            out.append("explore")
        elif isinstance(x, dict) and "turn" in x:
            out.append(f"turn({x['turn']})")
        elif isinstance(x, dict):
            n = x.get("count", 1)
            out.append(f"{x.get('button')}{n if n != 1 else ''}")
        else:
            out.append(str(x))
    return " ".join(out)


def block(r: dict, nxt: dict | None) -> str:
    f, x = r["facts"], r["extra"]
    try:
        reply = json.loads(r["reply_raw"]) if (r["reply_raw"] or "").strip().startswith("{") else {}
    except ValueError:
        reply = {}
    pos = f"({f.get('x')},{f.get('y')})"
    if nxt is None:
        after = ""
    elif nxt["facts"].get("location") == f.get("location"):
        after = f">({nxt['facts'].get('x')},{nxt['facts'].get('y')})"
    else:
        after = f">[{nxt['facts'].get('location')}]"
    party = " ".join(f"{str(p.get('species', '?'))[:5]}L{p.get('level')}:{p.get('hp')}/{p.get('max_hp')}"
                     for p in (f.get("party") or []) if isinstance(p, dict))
    body = [f"T{r['turn']} [{r['_run'][9:]}] {f.get('location')} {pos}{after} {r['mode']}/{f.get('mode_detail')} | {party}"]
    flags = []
    if r["skipped"]:
        flags.append("SKIPPED")
    flags += [f"retry({a.get('invalid_reason')})" for a in r["attempts"]]
    if r["invalid_reason"]:
        flags.append(f"invalid({r['invalid_reason']})")
    if x.get("reply_rescued"):
        flags.append("rescued")
    if x.get("presses_cut"):
        flags.append(f"presses cut {x['presses_cut']}")
    if r["truncated"]:
        flags.append("truncated")
    if x.get("settle_capped"):
        flags.append("SETTLE_CAP")
    if r["intervention"]:
        flags.append(f"HUMAN {r['intervention']['kind']}: {cut(r['intervention'].get('detail'), 140)}")
    if x.get("operator"):
        flags.append("operator:" + cut(json.dumps(x["operator"]), 120))
    if r["nudge"]:
        flags.append("NUDGE: " + cut(r["nudge"], 110))
    if x.get("walk_reminder"):
        flags.append(f"walk reminder {x['walk_reminder']}")
    if r.get("milestones_new"):
        flags.append(f"MILESTONE {r['milestones_new']}")
    if (r.get("latency_s") or 0) > 60:
        flags.append(f"slow {r['latency_s']:.0f}s")
    errors = [c for c in x.get("model_calls", []) if c.get("error")]
    if errors:
        flags.append(f"model_errors x{len(errors)}")
    if x.get("dialog_text"):
        body.append("  on screen: " + cut(x["dialog_text"], 110))
    body.append(f"  asked: {actions_text(r.get('actions'))} | ran: {actions_text(r.get('executed'))} | stop: {r['stop_event']}")
    note = f" [+note: {cut(x.get('blocked_note'), 90)}]" if x.get("blocked_note") else ""
    body.append("  result: " + cut(r["feedback"], 260) + note)
    if x.get("seen_text"):
        body.append("  text seen: " + cut(" / ".join(x["seen_text"]), 170))
    if reply.get("reasoning"):
        body.append("  reasoning: " + cut(reply["reasoning"], 230))
    if reply.get("comment"):
        body.append("  comment: " + cut(reply["comment"], 120))
    memory = []
    k = x.get("knowledge")
    for c in (k.get("changes", []) if isinstance(k, dict) else (k or [])):
        reason = "/" + c["reason"] if c.get("reason") else ""
        memory.append(f"{c.get('kind')}{reason} {c.get('name') or c.get('place') or ''}: {cut(c.get('new') or ('was: ' + str(c.get('old')) if c.get('old') else ''), 110)}")
    if isinstance(k, dict) and k.get("recall"):
        memory.append(f"recall {k['recall']}")
    if memory:
        body.append("  memory: " + " || ".join(memory))
    reflection = x.get("reflection")
    if reflection:
        changes = " || ".join(f"{c.get('kind')} {c.get('name') or c.get('place') or ''}: {cut(c.get('new'), 90)}"
                              for c in (reflection.get("changes") or []))
        body.append(f"  REFLECTION ({reflection.get('trigger')}: {reflection.get('event')}) {changes}")
    if flags:
        body.append("  flags: " + "; ".join(flags))
    return "\n".join(body)


def digest(args) -> None:
    recs = records(args.source)
    turns = [t for t in sorted(recs) if (args.first is None or t >= args.first) and (args.last is None or t <= args.last)]
    if not turns:
        raise SystemExit("no turns in that range")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    blocks = [(t, block(recs[t], recs.get(t + 1))) for t in turns]
    size = -(-len(blocks) // args.parts)
    for p in range(args.parts):
        chunk = blocks[p * size:(p + 1) * size]
        if not chunk:
            continue
        path = out / f"turns_{chunk[0][0]:04d}_{chunk[-1][0]:04d}.txt"
        path.write_text("\n".join(b for _, b in chunk) + "\n", encoding="utf-8")
        print(f"{path}  {len(chunk)} turns  {path.stat().st_size // 1000} KB")


def show(args) -> None:
    r = records(args.source).get(args.turn)
    if r is None:
        raise SystemExit("turn not found")
    what = args.what
    if what in ("prompt", "all"):
        print(r["prompt"])
    if what in ("reply", "all"):
        for a in r["attempts"]:
            print("ATTEMPT", a.get("invalid_reason"), "\n", a.get("raw"))
        print("REPLY RAW:\n", r["reply_raw"], "\nTHINKING:\n", r.get("thinking"))
    if what in ("facts", "all"):
        print(json.dumps(r["facts"], indent=1, ensure_ascii=False)[:6000])
    if what in ("extra", "all"):
        extra = {k: v for k, v in r["extra"].items() if k not in ("team", "opposing")}
        print(json.dumps(extra, indent=1, ensure_ascii=False)[:12000])
    if what == "all":
        print({k: r[k] for k in ("stop_event", "feedback", "executed", "actions", "nudge", "intervention", "frame", "latency_s")})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    d = sub.add_parser("digest", help="one short block per turn, split into files")
    d.add_argument("source", help="a run or trial folder (earlier runs it was resumed from are included)")
    d.add_argument("out", help="folder for the files (never a run folder)")
    d.add_argument("--parts", type=int, default=1, help="how many files to split into (one reader each; about 400 turns a file reads well)")
    d.add_argument("--first", type=int, help="first turn to include")
    d.add_argument("--last", type=int, help="last turn to include")
    d.set_defaults(run=digest)
    s = sub.add_parser("show", help="one turn in full")
    s.add_argument("source")
    s.add_argument("turn", type=int)
    s.add_argument("what", nargs="?", default="prompt", choices=["prompt", "reply", "facts", "extra", "all"])
    s.set_defaults(run=show)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
