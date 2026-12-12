"""How spread a team's training was over a run (the team diversity experiment of Dec 11, 2026).

Reads a trial's turns.jsonl only (never writes anything) and reports, for the turns from --from-turn on:
the party at the start and the end (species and level), the levels and experience each member gained, the turns
each member was first in the party, the battle turns and distinct battles each member was on the field (both
player battlers of a double battle count), the share of experience gained by members other than the starter (the
first member at the start, so a reorder cannot change who counts), how many members end within
--within (10) levels of the strongest, and the lines of the model's reasoning that speak of training,
levelling, the party order or the team.

Members are told apart by personality and OT id, so an evolved member stays one member and two of the same
species are two. A record's facts are read before its act, so the end is the facts of the last record.

    .venv/bin/python tools/team_spread.py runs/teamdiv/20261211-120000_gpt-6-luna_resume_full
    .venv/bin/python tools/team_spread.py RUN_OR_TRIAL_DIR --from-turn 3950 --to-turn 4250 [--json OUT.json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

_TURN = re.compile(rb'^\{"v":\s*\d+,\s*"turn":\s*(\d+)')
TALK = re.compile(
    r"\btrain(?:s|ed|ing)?\b|\blevel(?:l?ing|l?ed)\b|\blevels? (?:up|gap)\b|\blevel[- ]up|\bgrind\w*|\bexp\b|\bexperience\b|\bxp\b|"
    r"\bparty order\b|\breorder\w*|\bfirst (?:slot|in (?:my|the) party|place in)\b|\blead(?:s|ing)? (?:with|off)\b|"
    r"\bput \w+ (?:first|in front|at the front)\b|\bswap train\w*|\bteam\b(?!\s+rocket)|\bunder-?level\w*|\bover-?level\w*|"
    r"\bweak (?:member|pokémon)s?\b|\bbench\w*",
    re.I)
"""Words of a reasoning line about training, levelling, the party order or the team."""


def trial_dir(path: Path) -> Path:
    """A trial folder from a run or trial folder (a run's last trial)."""
    if (path / "turns.jsonl").is_file():
        return path
    trials = sorted(path.glob("trial_*/turns.jsonl"), key=lambda p: int(p.parent.name.split("_")[-1]))
    if not trials:
        raise SystemExit(f"{path}: no turns.jsonl here or in a trial_N folder")
    return trials[-1].parent


def reasoning_of(record: dict) -> str:
    raw = record.get("reply_raw") or ""
    try:
        return str(json.loads(raw).get("reasoning", "") or "")
    except (ValueError, AttributeError):
        match = re.search(r'"reasoning"\s*:\s*"((?:[^"\\]|\\.)*)"', raw)
        return match.group(1) if match else ""


def key_of(member: dict) -> tuple | None:
    if not isinstance(member, dict) or member.get("personality") is None:
        return None
    return (member.get("personality"), member.get("ot_id"))


def party_of(record: dict) -> list[dict]:
    party = (record.get("facts") or {}).get("party") or []
    return [m for m in party if isinstance(m, dict) and m.get("state", "ok") == "ok" and key_of(m)
            and not m.get("is_egg")]


def active_players(record: dict) -> list[tuple]:
    """The keys of the player's Pokémon on the field in a battle record (every player battler that is not absent:
    one in a single battle, two in a double), else []."""
    facts = record.get("facts") or {}
    if facts.get("mode") != "battle":
        return []
    battle = facts.get("battle") or {}
    keys = []
    for b in battle.get("battlers") or []:
        if isinstance(b, dict) and b.get("side") == "player" and not b.get("absent"):
            k = key_of(b)
            if k is not None and k not in keys:
                keys.append(k)
    return keys


def analyse(records, within: int = 10, talk_limit: int | None = None) -> dict:
    """The report as a dict (see the module docstring). ``records`` is an iterable of turn records, in order."""
    first_party = last_party = None
    first_turn = last_turn = None
    names: dict[tuple, str] = {}          # key -> latest species
    start_level: dict[tuple, int] = {}
    last_level: dict[tuple, int] = {}
    start_exp: dict[tuple, int] = {}
    last_exp: dict[tuple, int] = {}
    battles: dict[tuple, set] = {}
    battle_no = 0
    was_battle = False
    lead = Counter()
    active = Counter()
    battle_turns = 0
    lead_changes_field = 0
    prev_lead = None
    talk = []
    talk_count = 0
    for r in records:
        party = party_of(r)
        if not party:
            continue
        turn = r.get("turn")
        if first_party is None:
            first_party, first_turn = party, turn
        last_party, last_turn = party, turn
        for m in party:
            k = key_of(m)
            names[k] = m.get("species") or names.get(k) or "?"
            start_level.setdefault(k, m.get("level"))
            last_level[k] = m.get("level")
            if isinstance(m.get("experience"), int):
                start_exp.setdefault(k, m["experience"])
                last_exp[k] = m["experience"]
        k0 = key_of(party[0])
        lead[k0] += 1
        in_battle = (r.get("facts") or {}).get("mode") == "battle"
        if prev_lead is not None and k0 != prev_lead and not in_battle:
            lead_changes_field += 1
        prev_lead = k0
        if in_battle and not was_battle:
            battle_no += 1
        was_battle = in_battle
        if in_battle:
            battle_turns += 1
            for a in active_players(r):
                active[a] += 1
                battles.setdefault(a, set()).add(battle_no)
        text = reasoning_of(r)
        if text and TALK.search(text):
            talk_count += 1
            if talk_limit is None or len(talk) < talk_limit:
                talk.append({"turn": turn, "reasoning": " ".join(text.split())})
    if first_party is None:
        return {"turns": 0}

    def row(m):
        k = key_of(m)
        return {"species": m.get("species"), "level": m.get("level"), "key": list(k)}

    end = [row(m) for m in last_party]
    top = max((m["level"] or 0) for m in end)
    starter = key_of(first_party[0])
    exp_gain = {k: max(0, last_exp.get(k, 0) - start_exp.get(k, 0)) for k in names}
    total_exp = sum(exp_gain.values())
    members = []
    for k in names:
        members.append({
            "key": list(k), "species": names[k], "start_level": start_level[k], "end_level": last_level[k],
            "gained": (last_level[k] or 0) - (start_level[k] or 0),
            "in_party_at_end": any(key_of(m) == k for m in last_party),
            "turns_first": lead[k], "battle_turns_active": active[k],
            "battles_fought": len(battles.get(k, ())), "exp_gained": exp_gain[k], "starter": k == starter,
        })
    members.sort(key=lambda m: (-m["end_level"], m["species"]))
    return {
        "first_turn": first_turn, "last_turn": last_turn, "turns": sum(lead.values()),
        "battle_turns": battle_turns, "battles": battle_no, "lead_changes_outside_battle": lead_changes_field,
        "exp_total": total_exp, "exp_share_not_starter": round(1 - exp_gain[starter] / total_exp, 3) if total_exp else None,
        "members_in_3_battles": sum(1 for k in names if len(battles.get(k, ())) >= 3),
        "start": [row(m) for m in first_party], "end": end,
        "members": members, "top_level_end": top, "within": within,
        "within_of_top_end": sum(1 for m in end if top - (m["level"] or 0) <= within),
        "trained_members": sum(1 for m in members if m["gained"] > 0),
        "talk_count": talk_count, "talk": talk,
    }


def read_records(path: Path, from_turn: int | None, to_turn: int | None):
    with path.open("rb") as f:
        for line in f:
            m = _TURN.match(line)
            if m:
                turn = int(m.group(1))
                if from_turn is not None and turn < from_turn:
                    continue
                if to_turn is not None and turn > to_turn:
                    break
            try:
                record = json.loads(line)
            except ValueError:
                continue
            yield record


def format_report(rep: dict, show_talk: int = 40, width: int = 240) -> str:
    if not rep.get("turns"):
        return "No turn with a readable party."
    party = lambda rows: ", ".join(f"{r['species']} {r['level']}" for r in rows)
    lines = [f"Turns {rep['first_turn']} to {rep['last_turn']}: {rep['turns']} turns with a party, "
             f"{rep['battle_turns']} in battle ({rep['battles']} battles); the lead changed "
             f"{rep['lead_changes_outside_battle']} times outside battle.",
             f"Experience gained: {rep['exp_total']}; share by members other than the starter: "
             f"{'-' if rep['exp_share_not_starter'] is None else format(rep['exp_share_not_starter'], '.1%')}. "
             f"Members on the field in 3+ battles: {rep['members_in_3_battles']}.",
             f"Party at the start: {party(rep['start'])}",
             f"Party at the end:   {party(rep['end'])}",
             f"Within {rep['within']} levels of the strongest ({rep['top_level_end']}) at the end: "
             f"{rep['within_of_top_end']} of {len(rep['end'])}. Members that gained a level: {rep['trained_members']}.",
             "",
             f"{'member':<14}{'start':>6}{'end':>5}{'gained':>8}{'exp':>8}{'first':>7}{'active':>8}{'battles':>8}  in party at end"]
    for m in rep["members"]:
        name = m['species'] + ('*' if m.get('starter') else '')
        lines.append(f"{name:<14}{m['start_level']:>6}{m['end_level']:>5}{m['gained']:>8}{m['exp_gained']:>8}"
                     f"{m['turns_first']:>7}{m['battle_turns_active']:>8}{m['battles_fought']:>8}  "
                     f"{'yes' if m['in_party_at_end'] else 'no'}")
    lines.append("(* the starter: the first member at the start)")
    lines.append("")
    lines.append(f"Reasoning that speaks of training, levels, the party order or the team: {rep['talk_count']} turns"
                 + (f" (the first {min(show_talk, len(rep['talk']))} shown)" if rep['talk_count'] else ""))
    for t in rep["talk"][:show_talk]:
        text = t["reasoning"]
        lines.append(f"  T{t['turn']}: {text[:width]}{'...' if len(text) > width else ''}")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path, help="a run folder (its last trial) or a trial folder")
    parser.add_argument("--from-turn", type=int, help="first turn counted (default: the first in the log)")
    parser.add_argument("--to-turn", type=int, help="last turn counted (default: the last in the log)")
    parser.add_argument("--within", type=int, default=10, help="levels from the strongest that count as close (10)")
    parser.add_argument("--talk", type=int, default=40, help="reasoning lines shown (40; all are in --json)")
    parser.add_argument("--json", type=Path, metavar="OUT", help="also write the whole report as JSON")
    args = parser.parse_args(argv)
    trial = trial_dir(args.run)
    rep = analyse(read_records(trial / "turns.jsonl", args.from_turn, args.to_turn), within=args.within)
    rep["trial"] = str(trial)
    print(f"{trial}")
    print(format_report(rep, show_talk=args.talk))
    if args.json:
        args.json.write_text(json.dumps(rep, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
