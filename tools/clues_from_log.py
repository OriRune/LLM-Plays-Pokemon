"""Rebuild the clue index (WP8.39) from a run's logs and show what the matcher finds at logged turns.

    .venv/bin/python tools/clues_from_log.py TRIAL_OR_RUN_DIR [--turns 7695,7992] [--triggers] [--random N]
        [--seed S] [--from-turn N] [--to-turn N] [--json OUT]

The chain of runs is followed back (``story.follow_chain``). Every turn's ``seen_text`` that is not battle
text (``clue_watch.battle_box``; the log keeps no box modes) goes into a ``ClueIndex`` as one text, with the
place the act ended in (the next record's location) and the turn as the act clock. A logged turn has no
exploration memory, so the triggers are approximated from the record:

- ``stop``: the act showed field text with no A from the model and its result says "The game moved you", or a
  dialog opened during a walk or a step (no trainer battle, no sign);
- ``checked``: the model pressed A and the prompt's "Next to you" names a ``BLOCKER_THINGS`` thing or a
  Pokémon on the side faced (its texts get the source ``tile:<place>:<x>,<y>``);
- ``blocked``: the blocked note names such a thing in the way, whose text was checked before at that tile;
- ``phrase``: a field box matching ``BLOCK_PHRASE`` with a word in capitals.

``--turns`` prints the trigger and every candidate at those turns (the index holds the turns before each);
``--triggers`` lists every turn that triggers and what would be shown; ``--random N`` picks N turns with
field text (``--seed``) and reports each one's trigger and line, to be judged by hand.
``--index-json OUT`` writes the index after ``--to-turn`` (a test fixture); ``--into-sidecar SIDECAR OUT``
copies a checkpoint's adapter sidecar made before WP8.39 to OUT with the rebuilt texts in it, their acts
moved onto that sidecar's act clock, so a fork of an old save starts with what the player had seen.
Reads the run folders only; writes only the files named.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.core.clues import ClueIndex, flat, note, text_key  # noqa: E402
from harness.core.story import follow_chain  # noqa: E402
from harness.gen3.clue_watch import (BLOCKER_THINGS, IGNORE_TERMS, battle_box, blocking_sentences,  # noqa: E402
                                     party_names)

_NEXT = re.compile(r"(up|down|left|right) \((\d+),(\d+)\) ([^,]+?)(?=, (?:up|down|left|right) \(|$)")
_OBJECT_IN_WAY = re.compile(r"An object \(([^)]+)\) (?:is in the way|is) at \((\d+),(\d+)\)")


def load(trial: Path) -> list[dict]:
    """Compact records of the chain, oldest first (a later run's record wins a tie)."""
    chain, notes = follow_chain(trial)
    for n in notes:
        print("note:", n, file=sys.stderr)
    by_turn: dict[int, dict] = {}
    for folder, last in chain:
        with open(folder / "turns.jsonl", encoding="utf-8") as f:
            for line in f:
                d = json.loads(line)
                if last is not None and d["turn"] > last:
                    break
                e = d.get("extra") or {}
                facts = d.get("facts") or {}
                prompt = d.get("prompt")
                prompt = prompt if isinstance(prompt, str) else json.dumps(prompt)
                nxt = re.search(r"Next to you: ([^\n]*)", prompt)
                name = re.search(r"Name: (\S+)", prompt)
                by_turn[d["turn"]] = {
                    "turn": d["turn"], "loc": e.get("location"), "seen": e.get("seen_text") or [],
                    "fb": d.get("feedback") or "", "bn": e.get("blocked_note"),
                    "executed": d.get("executed") or [], "facing": facts.get("facing"),
                    "x": facts.get("x"), "y": facts.get("y"), "next": nxt.group(1) if nxt else None,
                    "skipped": d.get("skipped"), "player": name.group(1) if name else None,
                    "party": sorted(party_names(facts.get("party") or [])),
                    "reply": d.get("reply_raw") or "", "acts": acts_in(d)}
    return [by_turn[t] for t in sorted(by_turn)]


def acts_in(record: dict) -> int:
    """How many times a logged turn called the adapter's ``act`` (one tick each of its act clock, ``EventLog.acts``):
    none for a skipped turn, one per press for the operator's manual burst (``Operator``: each button is one
    ``act``), else one. Checked on the Dec 6 Qwen 4 chain: the count agrees with the clock of every pair of numbered
    checkpoints that both hold one (WP8.48)."""
    if record.get("skipped"):
        return 0
    iv = record.get("intervention")
    if isinstance(iv, dict) and iv.get("kind") == "manual":
        return len((record.get("extra") or {}).get("manual") or record.get("actions") or ())
    return 1


def act_clock(recs: list[dict], to_turn: int, acts_now: int) -> dict[int, int]:
    """By turn up to ``to_turn``: the act clock after that turn's acts, counted back record by record from
    ``acts_now`` (the clock at ``to_turn``) with ``acts_in``, so skipped turns and the operator's bursts move it as
    they did in play. A one-offset shift (the clock taken as the turn plus a constant) put the R1 to R3 saves' Mom
    and Oak texts hundreds of acts off (WP8.48)."""
    clock, out = acts_now, {}
    for r in sorted((r for r in recs if r["turn"] <= to_turn), key=lambda r: r["turn"], reverse=True):
        out[r["turn"]] = clock
        clock -= int(r.get("acts", 1))
    return out


def rows_on_clock(index: ClueIndex, clock: dict[int, int]) -> list[list]:
    """The index's texts as ``ClueWatch.load_json`` rows, their acts (turns in the index) moved onto ``clock``."""
    def at(turn: int) -> int:
        if turn in clock:
            return clock[turn]
        earlier = [t for t in clock if t <= turn]
        return clock[max(earlier)] if earlier else min(clock.values(), default=0) - 1
    return [[e.text, e.place, at(e.act), at(e.first_act), e.who, e.source, e.times]
            for e in sorted(index.entries.values(), key=lambda e: e.act)]


def _faced(r: dict) -> tuple[tuple[int, int], str] | None:
    if not r["next"] or not r["facing"]:
        return None
    for side, x, y, what in _NEXT.findall(r["next"]):
        if side == r["facing"]:
            return (int(x), int(y)), what.strip()
    return None


def _blocking_word(what: str) -> bool:
    w = re.sub(r"^(an?|the) ", "", what.strip())
    return w in BLOCKER_THINGS or what.startswith("a Pokémon")


def trigger(r: dict, boxes: list[str], index: ClueIndex, place: str, skip: set[str]):
    """(kind, words, blocker key, own sources, source of this act's text) for a record (kind None: none)."""
    pressed_a = any(b == "A" for b in r["executed"] if isinstance(b, str))
    sign = "sign" in r["fb"]
    battle = any("would like to battle" in t for t in r["seen"])
    faced = _faced(r)
    src = None
    if pressed_a and faced is not None and _blocking_word(faced[1]):
        src = f"tile:{place}:{faced[0][0]},{faced[0][1]}"
    if src is not None and boxes:
        return "checked", boxes, src, {src}, src
    shut = blocking_sentences(boxes)
    if shut and not pressed_a and not sign and not battle and (
            "The game moved you" in r["fb"] or re.search(r"(Walked|step).*then a dialog opened", r["fb"])):
        return "stop", shut, "text:" + text_key(" ".join(shut))[:80], set(), None
    found = _OBJECT_IN_WAY.search(r["bn"] or "")
    if found is not None and found.group(1) in BLOCKER_THINGS:
        s = f"tile:{place}:{found.group(2)},{found.group(3)}"
        texts = [e for e in index.entries.values() if e.source == s]
        if texts:
            return "blocked", [max(texts, key=lambda e: e.act).text], s, {s}, None
    shut = [s for s in shut if index.terms(s) - skip]
    if shut:
        return "phrase", shut, "text:" + text_key(" ".join(shut))[:80], set(), src
    return None, None, None, None, src


def replay(recs: list[dict], want=None, upto: int | None = None):
    """Run the index over the records; yield (record, trigger kind, found dict, note) for every turn."""
    index = ClueIndex(ignore=IGNORE_TERMS)
    for i, r in enumerate(recs):
        if upto is not None and r["turn"] > upto:
            break
        skip = {w for n in [r.get("player"), *r.get("party", ())] if n
                for w in re.findall(r"[a-z0-9']+", str(n).lower()) if len(w) >= 2}
        place = (recs[i + 1]["loc"] if i + 1 < len(recs) else None) or r["loc"] or ""
        boxes = [t for t in r["seen"] if flat(t) and not battle_box(t)]
        kind, texts, blocker, own, src = trigger(r, boxes, index, place, skip) \
            if boxes or r["bn"] else (None,) * 5
        found = line = None
        if kind is not None:
            found = index.find(texts, r["turn"], blocker, kind, own,
                               own_texts=boxes if kind != "blocked" else (), skip=skip)
            line = note(found, r["turn"])
            if line:
                index.commit(blocker, found["shown"], r["turn"])    # as if shown (find records nothing, WP8.42)
        yield r, kind, found, line, index
        if boxes:
            index.add(" ".join(flat(b) for b in boxes), place, r["turn"], None, src)


def seen_rows(trial: Path, to_turn: int, acts_now: int) -> list[list]:
    """The texts the player saw outside battle in the logged turns up to ``to_turn`` of ``trial`` and the runs it
    was resumed from, as ``ClueWatch.load_json`` takes them (``{"texts": rows}``): their acts moved onto an act clock
    that reads ``acts_now`` at ``to_turn``, counted back record by record (``act_clock``; before WP8.48 one act per
    turn). What ``--into-sidecar`` writes; the bench's build uses it for saves made from a game logged before WP8.39
    (``Recipe.seen_texts_from_log``)."""
    recs = load(trial)
    index = None
    for _r, _kind, _found, _line, index in replay(recs, upto=to_turn):
        pass
    if index is None:
        return []
    return rows_on_clock(index, act_clock(recs, to_turn, acts_now))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("trial")
    ap.add_argument("--turns", default="")
    ap.add_argument("--triggers", action="store_true")
    ap.add_argument("--random", type=int, default=0)
    ap.add_argument("--seed", type=int, default=839)
    ap.add_argument("--from-turn", type=int, default=0)
    ap.add_argument("--to-turn", type=int, default=None)
    ap.add_argument("--json", default=None)
    ap.add_argument("--index-json", default=None,
                    help="write the index as it stands after --to-turn (ClueIndex.to_json; acts are turns)")
    ap.add_argument("--into-sidecar", nargs=2, metavar=("SIDECAR", "OUT"), default=None,
                    help="copy an adapter sidecar (.adapter.json of the checkpoint of --to-turn) to OUT with the "
                         "rebuilt texts as its 'clues', their acts moved onto its act clock (events.acts)")
    a = ap.parse_args()
    trial = Path(a.trial)
    if (trial / "trial_1").is_dir():
        trial = trial / "trial_1"
    recs = load(trial)
    turns = {int(t) for t in a.turns.split(",") if t.strip()}
    out = []
    plain = []
    index = None
    for r, kind, found, line, index in replay(recs, upto=a.to_turn):
        if r["turn"] < a.from_turn:
            continue
        if r["seen"] and any(not battle_box(t) for t in r["seen"]):
            plain.append((r["turn"], r["loc"], kind, line, [flat(t) for t in r["seen"] if not battle_box(t)]))
        if r["turn"] in turns or (a.triggers and kind is not None):
            row = {"turn": r["turn"], "place": r["loc"], "kind": kind, "found": found, "note": line}
            out.append(row)
            print(f"== T{r['turn']} {r['loc']} kind={kind} entries={len(index.entries)}")
            if found is not None:
                print("   trigger:", found["trigger"])
                print("   rare terms:", found["rare"], " all:", found["terms"])
                if r["turn"] in turns:
                    for c in found["candidates"]:
                        print(f"   {c['score']:.2f} T{c['act']} {c['place']} {c['shared']} ptr={c['pointers'][:5]} | {c['text'][:140]}")
            print("   NOTE:", line)
    if a.random:
        rng = random.Random(a.seed)
        picked = sorted(rng.sample(plain, min(a.random, len(plain))))
        print(f"\n{len(picked)} random turns with field text:")
        for turn, loc, kind, line, boxes in picked:
            print(f"  T{turn} {loc} kind={kind} shown={line is not None} | {' / '.join(boxes)[:150]}")
            if line:
                print("     NOTE:", line)
        out.append({"random": [{"turn": t, "place": l, "kind": k, "note": n, "boxes": b} for t, l, k, n, b in picked]})
    if a.json:
        Path(a.json).write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    if a.index_json and index is not None:
        data = index.to_json()
        data["shown"] = {}      # what a rebuild would have shown is not a record of what was shown
        Path(a.index_json).write_text(json.dumps(data, indent=0, ensure_ascii=False) + "\n", encoding="utf-8")
    if a.into_sidecar and index is not None:
        if a.to_turn is None:
            ap.error("--into-sidecar needs --to-turn (the checkpoint's turn)")
        side = json.loads(Path(a.into_sidecar[0]).read_text(encoding="utf-8"))
        acts_now = int((side.get("events") or {}).get("acts", a.to_turn))
        rows = rows_on_clock(index, act_clock(recs, a.to_turn, acts_now))
        side["clues"] = {"texts": rows}
        Path(a.into_sidecar[1]).write_text(json.dumps(side, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {len(rows)} texts into {a.into_sidecar[1]} (acts counted back from {acts_now} at turn "
              f"{a.to_turn})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
