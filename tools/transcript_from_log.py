"""Rebuild the battle transcript (WP8.52, ``harness.gen3.transcript``) from a logged trial, and check it.

    .venv/bin/python tools/transcript_from_log.py rebuild TRIAL_DIR [--from N] [--to N] [--out FILE.json]
    .venv/bin/python tools/transcript_from_log.py check TRIAL_DIR --checkpoint TURN [--turns N]

**rebuild** reads ``turns.jsonl`` only: each record's facts (read before its act) are a reading, the act's
``extra.seen_text`` its boxes (``delivered`` = their index), and the next record's Dialog the box on screen at
its end (``dialog``) when that record waits on a battle message. Every act entry is marked ``source:
"reconstructed"``. A log keeps only what reached the model, so uses are marked ``unknown`` (never counted by
``matchup``): every use of the act for the first, third and fourth reason below, the one use for the second:

- the act holds a send-out or a recall ("Go! X!", "X, come back!", "sent out", "withdrew", "is about to use");
- a message box (a verdict, a critical hit, a one-hit KO, "Hit N time(s)!", "But it failed!") shown before a
  use is not shown again between that use and the next (before WP7.59 a second identical box was dropped: a
  possible dedup loss; a use with no such message cannot be told from one whose message was dropped);
- a change question was on screen (the act began or ended at ``battle_yes_no``);
- the act's text hit the seen-text limit (``act_details.seen_text_dropped``, or 16 texts without auto-advance).

An act a recorded ``extra["transcript"]`` already holds (a run since WP8.52) is taken as recorded: the gold
path. Writes the book (``BattleTranscript.to_json``) and every derived use.

**check** replays the trial from the checkpoint at TURN through ``Gen3Adapter.act`` (the gold path:
``tools/probe_score.Replay``, every turn's facts checked against the log) for ``--turns`` turns, rebuilds the
same turns from the log, and counts, over the uses ``rebuild`` leaves ``ok``, how many the replay gives with the
same side, move, target and messages. Reads ``runs/`` only.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.gen3.transcript import (BattleTranscript, MoveTable, _APPEARED, _BACK, _GO, _SENT_OUT,  # noqa: E402
                                     _USED, _WITHDREW, _ABOUT_TO_USE, _flat, derive)

_MESSAGE = re.compile(r"^It's super effective!$|^It's not very effective…$|^It doesn't affect |^A critical hit!$"
                      r"|^It's a one-hit KO!$|^Hit \d+ time\(s\)!$|^But it failed!$")
_SWITCH = (_GO, _BACK, _WITHDREW, _ABOUT_TO_USE)
TEXT_DETAILS = ("battle_message", "battle_yes_no", "battle_level_up")
SEEN_LIMIT = 16


def records_of(trial: Path) -> list[dict[str, Any]]:
    out = []
    for line in open(Path(trial) / "turns.jsonl", encoding="utf-8"):
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return sorted(out, key=lambda r: r["turn"])


def unknown_reason(texts: list[str], start_detail: str | None, end_detail: str | None, extra: dict[str, Any],
                   auto: bool) -> tuple[str | None, dict[str, str]]:
    """Why the act's uses cannot be trusted: a reason for the whole act, and reasons for single uses by the
    ordinal of their "used" box (see the module docstring)."""
    flat = [_flat(t) for t in texts]
    per_use: dict[str, str] = {}
    used = [i for i, t in enumerate(flat) if _USED.match(t)]
    for k, i in enumerate(used):
        before = {t for t in flat[:i] if _MESSAGE.match(t)}
        after = set(flat[i + 1:used[k + 1] if k + 1 < len(used) else len(flat)])
        if before - after:
            per_use[str(i)] = "possible_dedup_loss"   # a message shown before this use, not after it: maybe dropped
    if any(rx.match(t) for t in flat for rx in _SWITCH) or any(_SENT_OUT.match(t) and not _USED.match(t)
                                                               for t in flat):
        return "send_out_or_recall", per_use
    if "battle_yes_no" in (start_detail, end_detail):
        return "change_question", per_use
    details = extra.get("act_details") or {}
    if details.get("seen_text_dropped") or (not auto and len(flat) >= SEEN_LIMIT):
        return "seen_text_limit", per_use
    return None, per_use


def rebuild(records: Iterable[dict[str, Any]], moves: MoveTable | None = None, auto: bool = True,
            gold: bool = True) -> BattleTranscript:
    """The book a trial's log gives (see the module docstring)."""
    recs = list(records)
    book = BattleTranscript(moves)
    for i, r in enumerate(recs):
        facts = r.get("facts") or {}
        nxt = recs[i + 1] if i + 1 < len(recs) else None
        extra = r.get("extra") or {}
        act = int(r["turn"])
        book.see(facts, act)
        if r.get("skipped"):
            continue
        logged = extra.get("transcript")
        if gold and isinstance(logged, dict):       # recorded live: the gold path
            book.begin_act(facts)
            if nxt is not None:
                book.see(nxt.get("facts") or {}, act)
            book.end_act(logged.get("occurrences") or (), act)
            continue
        texts = [t for t in extra.get("seen_text") or [] if isinstance(t, str)]
        occ = [{"ordinal": k, "frame": None, "mode": "battle", "detail": None, "text": t, "kind": "kept",
                "delivered": k} for k, t in enumerate(texts)]
        end_detail = None
        if nxt is not None:
            nf = nxt.get("facts") or {}
            end_detail = nf.get("mode_detail")
            box = (nxt.get("extra") or {}).get("dialog_text")
            if nf.get("mode") == "battle" and end_detail in TEXT_DETAILS and isinstance(box, str) and box.strip():
                occ.append({"ordinal": len(occ), "frame": None, "mode": "battle", "detail": end_detail,
                            "text": box, "kind": "end", "delivered": "dialog"})
        book.begin_act(facts)
        if nxt is not None:
            book.see(nxt.get("facts") or {}, act)
        if book.end_act(occ, act) is not None:
            entry = book.entries[-1]
            entry["source"] = "reconstructed"
            why, per_use = unknown_reason(texts, facts.get("mode_detail"), end_detail, extra, auto)
            if why:
                entry["unknown"] = why
            if per_use:
                entry["unknown_at"] = per_use
            book._derived = None
    return book


def transcript_prefix(trial_dir: Path, cut_turn: int, moves: MoveTable | None = None
                      ) -> tuple[BattleTranscript, list[str]]:
    """The book of the records of turns before ``cut_turn`` of ``trial_dir`` and of the runs it descends from
    (``recap.prefix_dicts``: branch-aware, nothing at or after the cut read; a run resumed with fresh memory
    starts the book anew), for a bench start (``Recipe.transcript_prefix``). Returns the book and notes
    (``tests/test_transcript_prefix.py``: later records change nothing)."""
    from harness.core.recap import prefix_dicts
    recs, notes, fresh = prefix_dicts(Path(trial_dir), cut_turn)
    start = max(fresh, default=0)
    if start:
        notes.append(f"the transcript starts at turn {recs[start].get('turn')}: that run was resumed with fresh memory")
    return rebuild(recs[start:], moves), notes


def _moves(rom: str | None) -> MoveTable | None:
    if not rom:
        return None
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.profiles import profile_for
    bridge = MgbaBridge(rom)
    return MoveTable.from_rom(bridge, profile_for(bridge))


def _key(u: dict[str, Any]) -> tuple:
    return (u["side"], u["move"], (u.get("target") or "").upper(), tuple(m["kind"] for m in u["messages"]))


def check(trial: Path, checkpoint: int, turns: int, log=print) -> dict[str, Any]:
    """Replay ``turns`` turns from the checkpoint (gold) and compare with the rebuild of the same turns."""
    spec = importlib.util.spec_from_file_location("probe_score", ROOT / "tools" / "probe_score.py")
    ps = importlib.util.module_from_spec(spec)
    sys.modules["probe_score"] = ps
    spec.loader.exec_module(ps)
    from harness.core.runner import _norm
    recs = {r["turn"]: r for r in records_of(trial)}
    rp = ps.Replay(os.environ["POKEMON_ROM"], trial)
    t = rp.from_checkpoint(Path(trial) / "checkpoints" / f"turn_{checkpoint:06d}.state")
    first, gold = t, {}
    while t in recs and t < first + turns:
        obs = rp.adapter.observe()
        if json.dumps(ps.facts_key(_norm(obs.facts)), default=str).replace('\\"mon teleported\\"', '\\"teleported\\"') != \
                json.dumps(ps.facts_key(recs[t].get("facts") or {}), default=str):
            log(f"turn {t}: the replay left the log; stopping there")
            break
        res = rp.act(recs[t])
        tr = (res.details or {}).get("transcript") if res is not None else None
        gold[t] = [_key(u) for u in (tr or {}).get("uses") or () if u["attribution"] == "ok"]
        t += 1
    moves = rp.adapter.transcript.moves
    book = rebuild([recs[k] for k in sorted(recs) if first - 1 <= k < t], moves, gold=False)
    uses, _ = book.derived()
    out = {"turns": t - first, "ok": 0, "matched": 0, "unknown": 0, "ambiguous": 0, "gold_ok": sum(map(len, gold.values())),
           "mismatches": []}
    for u in uses:
        turn = u["id"][1]
        if turn not in gold:
            continue
        if u["attribution"] == "unknown":
            out["unknown"] += 1
            continue
        if u["attribution"] != "ok":
            out["ambiguous"] += 1
            continue
        out["ok"] += 1
        if _key(u) in gold[turn]:
            out["matched"] += 1
        else:
            out["mismatches"].append({"turn": turn, "rebuilt": _key(u), "gold": gold[turn]})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    rb = sub.add_parser("rebuild")
    rb.add_argument("trial")
    rb.add_argument("--from", dest="first", type=int, default=None)
    rb.add_argument("--to", dest="last", type=int, default=None)
    rb.add_argument("--out", default=None)
    rb.add_argument("--rom", default=os.environ.get("POKEMON_ROM"), help="for the move classes (optional)")
    ck = sub.add_parser("check")
    ck.add_argument("trial")
    ck.add_argument("--checkpoint", type=int, required=True)
    ck.add_argument("--turns", type=int, default=50)
    a = ap.parse_args(argv)
    if a.cmd == "rebuild":
        recs = [r for r in records_of(Path(a.trial)) if (a.first is None or r["turn"] >= a.first)
                and (a.last is None or r["turn"] <= a.last)]
        book = rebuild(recs, _moves(a.rom))
        uses, _ = book.derived()
        counts: dict[str, int] = {}
        for u in uses:
            counts[u["attribution"]] = counts.get(u["attribution"], 0) + 1
        print(f"{len(book.entries)} battle acts, {len(book.battles)} battles, uses: {counts}")
        if a.out:
            Path(a.out).write_text(json.dumps({"book": book.to_json(), "uses": uses}, indent=1) + "\n", encoding="utf-8")
            print(f"written {a.out}")
        return 0
    res = check(Path(a.trial), a.checkpoint, a.turns)
    print(json.dumps({k: v for k, v in res.items() if k != "mismatches"}))
    for m in res["mismatches"][:20]:
        print("  mismatch", m)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
