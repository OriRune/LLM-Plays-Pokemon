"""Does the character's line fit the play? An offline screen of logged comments (WP8.66; no model, no emulator).

    .venv/bin/python tools/monologue_check.py RUN [RUN ...] [--json OUT] [--examples N] [--hits N]
    .venv/bin/python tools/monologue_check.py --character-runs runs [--json OUT] [--examples N] [--hits N]

RUN is a run folder (all its trials) or a trial folder. ``--character-runs DIR`` takes every run folder in DIR
(or one folder below it) whose ``config.toml`` turns ``character`` on.

For each comment the model sent (``extra["comment"]["text"]``, held ones included and marked) it lists the
comment, the actions of the same reply and their result, and the next reply's actions and result, and flags
simple contradictions found with generic word lists kept here, never in a prompt:

- ``fight_then_run``: words of fighting on (avenge, finish it, take it down, not running, ...) and a RUN in the
  same battle (a ``choose`` of RUN, or the result "got away" / "chose RUN").
- ``heal_then_fight``: words of healing or retreating (heal, rest, retreat, patch up, play it safe, ...) and a
  move chosen in the same battle with no item used first.
- ``catch_then_knockout``: words of catching (catch, capture, throw a ball, ...) and the foe fainted in the same
  battle with no ball thrown.
- ``leave_then_stay``: out of battle, words of leaving the place (leave this room, head out, time to go, head to
  a named place) and the place still the same after this reply and the next ``STAY_TURNS``, with no battle
  on the way.

A comment whose words fall in a list (in battle for the first three, out of battle for the last) is counted as
one "with words to check" whether or not a flag follows; ``--hits N`` quotes them. Each flag says whether the act that broke the words was the same reply (``same``: under the old reply order the
comment was written before its actions) or the next one (``next``). A rough screen for a later model judge:
it counts word matches, not meaning, so read the examples before trusting a count. Nothing of a game is named
beyond the button and menu words every log carries (RUN, FIGHT, BAG) and the generic battle words of the
result lines ("fainted", "got away", "BALL").
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path
from typing import Any, Iterable

STAY_TURNS = 3
"""After a comment about leaving, the place must still be the same after this many more replies to count."""

_NEG = r"(?<!not )(?<!n't )(?<!never )(?<!no )"
FIGHT_WORDS = re.compile(
    r"\b(avenge\w*|revenge|payback|pay (?:it|him|her|them) back|finish (?:it|him|her|them|this|the job)\b(?! later)|"
    r"take (?:it|him|her|them|this one) down|take down|knock (?:it|him|her|them) out|fight on|keep fighting|"
    r"stand (?:my|our) ground|no running|not running|won'?t run|never run|no retreat|not backing down|"
    r"settle this|see this through|go down fighting|won'?t back down|beat (?:it|him|her|them|this)|"
    r"defeat (?:it|him|her|them|this)|end (?:it|this) now)\b", re.I)
HEAL_WORDS = re.compile(
    r"\b(heal(?:ed|ing)?|heal (?:up|it|him|her|them)|rest (?:up|a bit|for a|first)|get some rest|take a rest|"
    r"retreat\w*|recover\w*|patch (?:\w+ )?up|play it safe|pull back|fall back|regroup|back off|"
    r"get (?:us |them |him |her )?healed|top (?:\w+ )?up|catch (?:my|our) breath)\b", re.I)
CATCH_WORDS = re.compile(
    rf"{_NEG}\b(catch|catching|capture|capturing|(?:throw|toss) (?:a |my |the )?\w* ?ball|try a (?:\w+ )?ball|"
    r"try (?:a )?throw|add (?:it|him|her|this one) to (?:my|the) (?:team|party)|make (?:it|him|her) mine)\b",
    re.I)
CATCH_NEGATED = re.compile(r"\b(?:no need to|not|won'?t|never|don'?t|no point|already) (?:\w+ ){0,2}(?:catch|capture)", re.I)
LEAVE_WORDS = re.compile(
    r"(?i:\b(?:leave|leaving) (?:this (?:place|room|building|town|city|cave|floor)|here|now|town)\b|"
    r"\bhead(?:ing)? out\b|\bget(?:ting)? out of here\b|\btime to (?:go|leave)\b|"
    r"\b(?:go|going|head|heading|walk|walking|off|back|on) (?:to|for|toward|towards)) (?:the )?(?-i:[A-Z][a-z]+)|"
    r"(?i:\b(?:leave|leaving) (?:this (?:place|room|building|town|city|cave|floor)|here|now|town)\b|"
    r"\bhead(?:ing)? out\b|\bget(?:ting)? out of here\b|\btime to (?:go|leave)\b)")
"""Words of leaving the place: "leave this room", "head out", "time to go", or going to a named place ("head to
Cerulean": a capital letter after it). "Leave it be", "back to the grass" and "going to read" do not count."""
LEAVE_NEGATED = re.compile(
    r"\b(?:before|won'?t|not|never|don'?t|can'?t|cannot|instead of)\b(?:\s+\w+){0,2}\s+(?:leav|go|head|walk|move)|"
    r"\b(?:tell|tells|told|telling)(?: me)? to\b", re.I)

NOT_MOVES = {"RUN", "BAG", "POKéMON", "POKEMON", "CANCEL", "FIGHT", "YES", "NO", "SHIFT", "SWITCH", "SUMMARY", "USE",
             "GIVE", "TOSS", "BAIT", "ROCK"}
"""Entries chosen in a battle that are not a move (FIGHT opens the list; the move is what counts)."""


def _choices(actions: Iterable[Any]) -> list[str]:
    return [str(a["choose"]) for a in actions or () if isinstance(a, dict) and isinstance(a.get("choose"), str)]


def actions_words(actions: Iterable[Any]) -> str:
    out = []
    for a in actions or ():
        if isinstance(a, dict) and "button" in a:
            n = a.get("count", 1)
            out.append(f"{a['button']}" + (f" x{n}" if isinstance(n, int) and n > 1 else ""))
        elif isinstance(a, dict) and len(a) == 1:
            (k, v), = a.items()
            out.append(f"{k} {json.dumps(v, ensure_ascii=False)}")
        else:
            out.append(json.dumps(a, ensure_ascii=False))
    return ", ".join(out) or "nothing"


def _texts(rec: dict) -> str:
    """The result line and the text seen in the act, flattened."""
    seen = rec.get("extra", {}).get("seen_text") or []
    return " ".join([str(rec.get("feedback") or "")] + [str(t) for t in seen]).replace("\n", " ")


def ran_away(rec: dict) -> bool:
    words = _texts(rec).lower()
    return (any(c.upper() == "RUN" for c in _choices(rec.get("actions")))
            or "got away" in words or "chose run" in words)


def item_used(rec: dict) -> bool:
    words = _texts(rec)
    return (any(c.upper() == "BAG" for c in _choices(rec.get("actions")))
            or bool(re.search(r"\bused [A-Z][A-Za-z.' é]*(?:POTION|HEAL|RESTORE|REVIVE|ETHER|ELIXIR|BERRY)", words, re.I)))


def ball_thrown(rec: dict) -> bool:
    return bool(re.search(r"\bused\s+\S*\s*BALL\b|BALL!|was caught|Gotcha", _texts(rec), re.I)) \
        or any("BALL" in c.upper() for c in _choices(rec.get("actions")))


def move_chosen(rec: dict) -> bool:
    chosen = [c for c in _choices(rec.get("actions")) if c.upper() not in NOT_MOVES and "BALL" not in c.upper()]
    if chosen and not item_used(rec):
        return True
    return bool(re.search(r"\bchose ([A-Z][A-Z0-9 \-'.é]+?) and the turn played out", str(rec.get("feedback") or ""))) \
        and not re.search(r"\bchose (RUN|BAG|POKéMON)\b", str(rec.get("feedback") or ""))


def foe_fainted(rec: dict) -> bool:
    return bool(re.search(r"\b(?:Wild|Foe)\s+\S+(?:\s+\S+)?\s+fainted", _texts(rec)))


def _same_battle(a: dict, b: dict | None) -> bool:
    if b is None:
        return False
    ea, eb = a.get("extra", {}).get("episode"), b.get("extra", {}).get("episode")
    return bool(ea) and ea == eb


def _location(rec: dict | None) -> str | None:
    if rec is None:
        return None
    facts = rec.get("facts") or {}
    return facts.get("location") or rec.get("extra", {}).get("location")


def check(records: list[dict]) -> list[dict]:
    """One item per comment, with its flags."""
    by_index = [r for r in records if isinstance(r, dict) and "turn" in r]
    out: list[dict] = []
    for i, rec in enumerate(by_index):
        info = rec.get("extra", {}).get("comment")
        if not (isinstance(info, dict) and isinstance(info.get("text"), str) and info["text"].strip()):
            continue
        text = info["text"]
        nxt = by_index[i + 1] if i + 1 < len(by_index) else None
        battle = rec.get("mode") == "battle" or bool(str(rec.get("extra", {}).get("episode") or "").startswith("battle"))
        item: dict[str, Any] = {
            "turn": rec["turn"], "comment": text, "held": info.get("held") is not None, "mode": rec.get("mode"),
            "location": _location(rec), "actions": actions_words(rec.get("actions")),
            "result": str(rec.get("feedback") or ""),
            "next_turn": nxt["turn"] if nxt else None,
            "next_actions": actions_words(nxt.get("actions")) if nxt else None,
            "next_result": str(nxt.get("feedback") or "") if nxt else None,
            "flags": [],
        }
        nxt_same = nxt if (nxt is not None and battle and _same_battle(rec, nxt)) else None
        item["hits"] = [kind for kind, rx, mode in (("fight", FIGHT_WORDS, True), ("heal", HEAL_WORDS, True),
                                                     ("catch", CATCH_WORDS, True), ("leave", LEAVE_WORDS, False))
                        if mode == battle and rx.search(text)]

        def flag(kind: str, where: str, why: str) -> None:
            item["flags"].append({"kind": kind, "where": where, "why": why})

        if battle and FIGHT_WORDS.search(text):
            if ran_away(rec):
                flag("fight_then_run", "same", f"said {FIGHT_WORDS.search(text).group(0)!r}, then ran")
            elif nxt_same is not None and ran_away(nxt_same):
                flag("fight_then_run", "next", f"said {FIGHT_WORDS.search(text).group(0)!r}, ran the next turn")
        if battle and HEAL_WORDS.search(text) and not item_used(rec) and not ran_away(rec):
            if move_chosen(rec):
                flag("heal_then_fight", "same", f"said {HEAL_WORDS.search(text).group(0)!r}, then chose a move")
            elif nxt_same is not None and move_chosen(nxt_same) and not item_used(nxt_same):
                flag("heal_then_fight", "next", f"said {HEAL_WORDS.search(text).group(0)!r}, chose a move next turn")
        if battle and CATCH_WORDS.search(text) and not CATCH_NEGATED.search(text) and not ball_thrown(rec):
            if foe_fainted(rec):
                flag("catch_then_knockout", "same", f"said {CATCH_WORDS.search(text).group(0)!r}, the foe fainted")
            elif nxt_same is not None and not ball_thrown(nxt_same) and foe_fainted(nxt_same):
                flag("catch_then_knockout", "next",
                     f"said {CATCH_WORDS.search(text).group(0)!r}, the foe fainted the next turn")
        if not battle and LEAVE_WORDS.search(text) and not LEAVE_NEGATED.search(text):
            later = by_index[i + 1:i + 2 + STAY_TURNS]
            here = _location(rec)
            calm = not any(r.get("mode") == "battle" for r in later)   # a battle on the way is no stay
            if here and calm and len(later) == 1 + STAY_TURNS and all(_location(r) == here for r in later):
                flag("leave_then_stay", "next",
                     f"said {LEAVE_WORDS.search(text).group(0)!r}, still in {here} {STAY_TURNS + 1} turns later")
        out.append(item)
    return out


def trial_dirs(path: Path) -> list[Path]:
    if (path / "turns.jsonl").is_file():
        return [path]
    return sorted(p for p in path.glob("trial_*") if (p / "turns.jsonl").is_file())


def read_turns(trial: Path) -> list[dict]:
    out = []
    with open(trial / "turns.jsonl", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return out


def character_runs(runs: Path) -> list[Path]:
    """Run folders in ``runs`` or one folder below it (``runs/teamdiv/...``) whose config turns ``character`` on,
    each once (a link back into the same folder is not followed twice)."""
    found, seen = [], set()
    for cfg in sorted([*runs.glob("*/config.toml"), *runs.glob("*/*/config.toml")]):
        real = cfg.resolve()
        if real in seen:
            continue
        seen.add(real)
        try:
            data = tomllib.loads(cfg.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            continue
        if (data.get("help") or {}).get("character") is True:
            found.append(cfg.parent)
    return found


KINDS = ("fight_then_run", "heal_then_fight", "catch_then_knockout", "leave_then_stay")


def summarise(name: str, items: list[dict], turns: int) -> dict:
    flagged = [i for i in items if i["flags"]]
    counts = {k: {"same": 0, "next": 0} for k in KINDS}
    for i in flagged:
        for f in i["flags"]:
            counts[f["kind"]][f["where"]] += 1
    return {"run": name, "turns": turns, "comments": len(items), "shown": sum(1 for i in items if not i["held"]),
            "hits": sum(1 for i in items if i["hits"]), "flagged": len(flagged), "counts": counts}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("runs", nargs="*", type=Path, help="run or trial folders")
    ap.add_argument("--character-runs", type=Path, help="every run folder here whose config turns character on")
    ap.add_argument("--json", type=Path, help="write every comment with its flags here")
    ap.add_argument("--examples", type=int, default=15, help="flagged examples to quote (default 15)")
    ap.add_argument("--hits", type=int, default=0, help="also quote this many comments whose words were checked")
    args = ap.parse_args(argv)
    paths = list(args.runs) + (character_runs(args.character_runs) if args.character_runs else [])
    if not paths:
        ap.error("give a run folder or --character-runs DIR")
    report: list[dict] = []
    every: list[dict] = []
    for path in paths:
        items: list[dict] = []
        turns = 0
        for trial in trial_dirs(path):
            recs = read_turns(trial)
            turns += len(recs)
            for item in check(recs):
                item["run"] = path.name
                item["trial"] = trial.name
                items.append(item)
        report.append(summarise(path.name, items, turns))
        every += items
    for s in report:
        c = s["counts"]
        parts = ", ".join(f"{k} {c[k]['same']}+{c[k]['next']}" for k in KINDS)
        print(f"{s['run']}: {s['turns']} turns, {s['comments']} comments ({s['shown']} shown), "
              f"{s['hits']} with words to check, {s['flagged']} flagged [{parts}] (same+next)")
    total = {k: sum(s["counts"][k]["same"] + s["counts"][k]["next"] for s in report) for k in KINDS}
    print(f"All: {sum(s['comments'] for s in report)} comments, {sum(s['flagged'] for s in report)} flagged; "
          + ", ".join(f"{k} {v}" for k, v in total.items()))
    flagged = [i for i in every if i["flags"]]
    if flagged and args.examples:
        print("\nFlagged examples:")
        for i in flagged[:args.examples]:
            f = "; ".join(f"{x['kind']} ({x['where']}): {x['why']}" for x in i["flags"])
            print(f"- {i['run']} T{i['turn']}{' (held)' if i['held'] else ''}: \"{i['comment']}\"\n"
                  f"    same reply: {i['actions']} -> {i['result'][:160]}\n"
                  f"    next reply T{i['next_turn']}: {i['next_actions']} -> {(i['next_result'] or '')[:160]}\n"
                  f"    {f}")
    if args.hits:
        print("\nComments with words to check (flagged or not):")
        for i in [i for i in every if i["hits"]][:args.hits]:
            mark = "FLAGGED" if i["flags"] else "fits"
            print(f"- {i['run']} T{i['turn']} [{', '.join(i['hits'])}; {mark}]: \"{i['comment']}\"\n"
                  f"    same reply: {i['actions']} | next T{i['next_turn']}: {i['next_actions']}")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps({"runs": report, "comments": every}, ensure_ascii=False, indent=1),
                             encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
