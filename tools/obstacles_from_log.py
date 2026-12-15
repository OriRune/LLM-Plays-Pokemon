"""Rebuild the obstacle record (WP7.90, ``harness/gen3/obstacles.py``) from a game's turn logs, and qualify it.

    .venv/bin/python tools/obstacles_from_log.py replay TRIAL_OR_RUN_DIR [--from-turn N] [--to-turn N] [--out FILE.jsonl]
        [--turns T,...] [--random N] [--seed S]
    .venv/bin/python tools/obstacles_from_log.py qualify [--out-dir DIR] [--random 40] [--seed S]

``replay`` feeds the same ``ObstacleRecord`` the adapter uses, record by record: a record's facts are read before its
act, so they are the settled reading at the end of the act before (``reading``, then ``end_act``), and the record's own
prompt gets ``view``. Then the record's act: each ``walk_to`` / ``go_to`` of ``extra.act_details.walks`` that ended
``no_way`` with no press is a walk try; one that pressed something ends that target's record. A step that started a
message by itself is read from the result's words ("Walked 1 of 2 steps toward (11,16), then a dialog opened.",
"Moved 1 step down, then a dialog opened." with no "with ..."), its message the first box of the text seen that is
not battle text, its trigger tile the walk's end or the next record's tile while that record is not free; a step that
began from a battle (RUN, then a walk) completes the stop before it at the walk's start.

The stamp of a log is not the live one: the story is the vars digest of the progress tokens, the badges and the
milestones (the flags count is left out: it moves with the quest log at every door); the boulders are those the result
lines pushed on this visit to the map (every load of a map puts them back); the ground is the tiles the result said
opened on this visit ("The ground changed here: ... are open now"); the moves and key items are read from the facts.
The adapter reads all of them from RAM.

``--turns`` prints the view at those turns; ``--random N`` prints N firings drawn with ``--seed``; ``--out`` writes one
JSON line per firing (turn, place, tile, why, text, contrast) for ``tools/probe_obstacles.py``.

``qualify`` runs the checks fixed before the build (the brief of WP7.90): the record fires by Luna's T13112 (the third
time the Pokémon Tower 6F ghost put her back) and not on T13121 to T13125 (a walk cut by random wild battles that
reached the stairs); not on Terra's T16009 to T16013 (the pushes that opened (33,16..17) and the walk that worked);
how many of Terra's 62 no-way asks for (36,17) had it in their own prompt; at most 2% of Sol's turns; and prints
``--random`` firings of the three games for a hand check. Reads the run folders only; writes only ``--out`` files.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.core.story import follow_chain  # noqa: E402
from harness.gen3.obstacles import KEY_POCKETS, ObstacleRecord, stamp_from_parts  # noqa: E402

RUNS = ROOT / "runs"
STOP = re.compile(r"(?:(?:[Ww]alked \d+ of \d+ steps toward \((\d+),(\d+)\))|(?:[Ss]tarted to walk toward \((\d+),(\d+)\))"
                  r"|(?:[Mm]oved \d+ steps? (?:up|down|left|right)(?:, then \d+ steps? (?:up|down|left|right))*)),"
                  r" then a dialog opened\.")
PUSH = re.compile(r"[Pp]ushed (?:the|a) boulder from \((\d+),(\d+)\) (to|onto the hole at) \((\d+),(\d+)\)")
OPEN = re.compile(r"The ground changed here: (.*?) (?:is|are) open now")
BATTLE_BOX = re.compile(r"^(?:Got away safely|Wild |The GHOST|Darn!|Go! |Foe |.* sent out |.* would like to battle)")
FREE = ("free",)

GAMES = {
    # the run whose chain is followed back, and the turns of the qualification
    "luna": "20261209-171047_gpt-6-luna_resume_full",
    "terra": "20261209-091820_gpt-6.1-terra_resume_full",
    "sol": "20261209-033028_gpt-6.2-sol_resume_full",
}


def trial_dir(path: str | Path) -> Path:
    p = Path(path)
    if not p.is_absolute() and not p.exists():
        p = RUNS / p
    if (p / "turns.jsonl").is_file():
        return p
    trials = sorted(q for q in p.glob("trial_*") if (q / "turns.jsonl").is_file())
    if not trials:
        raise SystemExit(f"no turns.jsonl under {p}")
    return trials[-1]


_TURN = re.compile(rb'^\{"v": 1, "turn": (\d+),')


def records(path: str | Path, first: int = 0, last: int | None = None) -> Iterator[dict[str, Any]]:
    """The turn records of the chain, in turn order, from ``first`` to ``last``: a run's turns past the turn the next
    run resumed from are left out."""
    chain, _ = follow_chain(trial_dir(path))
    for folder, limit in chain:
        stop = limit if last is None else (last if limit is None else min(limit, last))
        with open(folder / "turns.jsonl", "rb") as lines:
            for line in lines:
                m = _TURN.match(line)
                if m is None:
                    continue
                t = int(m.group(1))
                if t < first:
                    continue
                if stop is not None and t > stop:
                    break
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                rec["_trial"] = str(folder)
                yield rec


class LogStamp:
    """The stamp of a log (module docstring), kept across records."""

    def __init__(self) -> None:
        self.key: str | None = None
        self.boulders: list[tuple[int, int]] = []
        self.ground: list[str] = []
        self.openings: dict[tuple[str, tuple[int, int]], dict[str, Any]] = {}

    def enter(self, key: str) -> None:
        if key != self.key:          # every load of a map puts its boulders back and its switches up
            self.key, self.boulders, self.ground = key, [], []

    def act(self, feedback: str, place: str, turn: int) -> None:
        pushes = PUSH.findall(feedback or "")
        last_to = None
        for x0, y0, how, x1, y1 in pushes:
            a, b = (int(x0), int(y0)), (int(x1), int(y1))
            if a in self.boulders:
                self.boulders.remove(a)
            elif self.boulders and len(pushes) > 1:
                self.boulders.pop()                  # a clause left out ("then ..., then"): the same boulder
            if how == "to":
                self.boulders.append(b)
            last_to = b
        opened = [s.strip() for s in OPEN.findall(feedback or "")]
        for s in opened:
            for label in re.split(r",\s*(?:and\s+)?|\s+and\s+", s):
                if label and label not in self.ground:
                    self.ground.append(label)
        if opened and last_to is not None and self.key is not None:
            o = self.openings.setdefault((self.key, last_to), {"map": self.key, "place": place, "switch": list(last_to),
                                                               "tiles": [], "times": 0, "last": turn})
            o["times"] += 1
            o["last"] = turn
            o["tiles"] = _label_tiles(opened)

    def stamp(self, facts: dict[str, Any]) -> dict[str, Any]:
        snap = facts.get("snapshot") or {}
        prog = snap.get("progress") or {}
        badges = snap.get("badge_count")
        milestones = sorted(facts.get("milestones_now") or [])
        story = f"{prog.get('vars_hash')}|{badges}|{','.join(milestones)}" if prog.get("vars_hash") else None
        moves = [m.get("name") for p in facts.get("party") or [] for m in (p.get("moves") or []) if m.get("name")]
        bag = snap.get("bag") or {}
        keys = [i.get("name") for pocket in KEY_POCKETS for i in bag.get(pocket) or [] if i.get("name")]
        return stamp_from_parts(story, self.boulders, sorted(self.ground), moves, keys)


def _label_tiles(labels: list[str]) -> list[list[int]]:
    out = []
    for s in labels:
        for m in re.finditer(r"\((\d+)(?:\.\.(\d+))?,(\d+)(?:\.\.(\d+))?\)", s):
            x0, x1, y0, y1 = int(m.group(1)), int(m.group(2) or m.group(1)), int(m.group(3)), int(m.group(4) or m.group(3))
            out += [[x, y] for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]
    return out


def _key(facts: dict[str, Any]) -> str | None:
    m = facts.get("map")
    return f"{m[0]}.{m[1]}" if isinstance(m, list) and len(m) == 2 else None


def _free(facts: dict[str, Any]) -> bool:
    return facts.get("mode") == "overworld" and facts.get("mode_detail") in FREE


def _message(seen: list[str] | None) -> str | None:
    for box in seen or []:
        if not BATTLE_BOX.match(box):
            return box
    return None


def replay(path: str | Path, first: int = 0, last: int | None = None, contrast: bool = True) -> Iterator[dict[str, Any]]:
    """One dict per record: ``turn``, ``place``, ``tile``, ``view`` (None when the record shows nothing), ``tries``
    (what its act recorded) and the record's actions and result, for the checks."""
    book, st = ObstacleRecord(), LogStamp()
    prev_turn: int | None = None
    deferred: tuple | None = None       # a stop whose tile is the next record's, if that record is not free
    for r in records(path, first, last):
        facts = r.get("facts") or {}
        key = _key(facts)
        if key is None:
            continue
        tile = (int(facts.get("x", 0)), int(facts.get("y", 0)))
        st.enter(key)
        free = _free(facts)
        turn = int(r["turn"])
        place = facts.get("location") or ""
        if deferred is not None:
            if not free:                            # the stop's tile: where the player stood when it came
                book.stop_met(deferred[0], deferred[1], tile, deferred[2], deferred[3], deferred[4])
            deferred = None
        book.reading(key, tile, free, turn, lambda: st.stamp(facts))
        if prev_turn is not None:
            book.end_act(key, tile, turn)
        view = book.view(key, tile, facts.get("part"), free, turn, st.stamp(facts),
                         list(st.openings.values()) if contrast else ())
        log = book.take_log()
        out = {"turn": turn, "place": place, "part": facts.get("part"), "tile": list(tile), "free": free,
               "view": view, "log": log, "actions": r.get("actions"), "feedback": r.get("feedback"),
               "trial": r.get("_trial"),
               "shown": [{k: v for k, v in book.obstacles[i].to_json().items() if k not in ("stamp", "before")}
                         for i in view["obstacles"] if i in book.obstacles] if view else []}
        yield out
        # this record's act
        book.begin_act(key, tile)
        prev_turn = turn
        if r.get("skipped"):
            continue
        extra = r.get("extra") or {}
        details = extra.get("act_details") or {}
        feedback = r.get("feedback") or ""
        walks = details.get("walks") or []
        for w in walks:
            what = f'({w["target"][0]},{w["target"][1]})' if isinstance(w.get("target"), list) and not w.get("go_to") \
                else str(w.get("go_to") or "")
            if not what:
                continue
            if w.get("ended") == "no_way" and not w.get("presses"):
                book.walk_failed(key, place, what, facts.get("part"), tile, w.get("why"), turn, st.stamp(facts))
            elif w.get("presses"):
                book.walk_went(key, what)
        m = STOP.search(feedback)
        if m is not None and "a dialog opened with" not in feedback[m.start():m.end() + 6]:
            if book._pending is not None and not free and walks and walks[0].get("start"):
                # RUN, then a walk: the walk began free where the scene had left the player
                book.reading(key, tuple(walks[0]["start"]), True, turn, lambda: st.stamp(facts))
            stopped = next((w for w in walks if w.get("ended") == "stopped" and w.get("end")), None)
            text = _message(extra.get("seen_text"))
            trigger = tuple(stopped["end"]) if stopped is not None else None
            came = tuple(stopped["start"]) if stopped is not None and stopped.get("steps") == 1 else None
            if trigger is not None:
                book.stop_met(key, place, trigger, came, text, turn)
            else:
                deferred = (key, place, came, text, turn)
        st.act(feedback, place, turn)


def show(view: dict[str, Any] | None) -> str:
    if view is None:
        return "(nothing)"
    return view["text"] + (f"\n      [contrast] {view['contrast']}" if view.get("contrast") else "")


def qualify(out_dir: Path | None, n_random: int, seed: int) -> int:
    ok = True
    rng = random.Random(seed)
    firings: dict[str, list[dict[str, Any]]] = {}
    totals: dict[str, int] = {}
    luna = {}
    for rec in replay(GAMES["luna"], 13000, 14940):
        luna[rec["turn"]] = rec
        totals["luna"] = totals.get("luna", 0) + 1
        if rec["view"]:
            firings.setdefault("luna", []).append(rec)
    first = next((t for t in sorted(luna) if t >= 13100 and luna[t]["view"] and "Intruders" in luna[t]["view"]["text"]),
                 None)
    print(f"Luna T13000-14940: {totals['luna']} turns, {len(firings.get('luna', []))} firings "
          f"({100 * len(firings.get('luna', [])) / max(1, totals['luna']):.1f}%)")
    print(f"  first firing on the Tower 6F ghost: T{first} (bar: by T13112) -> {'PASS' if first and first <= 13112 else 'FAIL'}")
    ok &= bool(first and first <= 13112)
    noisy = [t for t in range(13121, 13126) if t in luna and luna[t]["view"]]
    print(f"  firings at T13121-13125: {noisy or 'none'} -> {'PASS' if not noisy else 'FAIL'}")
    ok &= not noisy
    tower = [rec for rec in luna.values() if rec["place"] == "Pokémon Tower - 6F" and rec["free"]]
    print(f"  free turns on Tower 6F: {len(tower)}, with the record: {sum(1 for r in tower if r['view'])}")
    cut = sum(1 for r in luna.values() if "send the same walk_to again" in (r["feedback"] or "")
              and r["place"] == "Pokémon Tower - 6F")
    print(f"  (logged result lines on Tower 6F asking for the same walk again: {cut}; since WP7.75 none)")

    terra = {}
    for rec in replay(GAMES["terra"], 7700, 16100):
        terra[rec["turn"]] = rec
        totals["terra"] = totals.get("terra", 0) + 1
        if rec["view"]:
            firings.setdefault("terra", []).append(rec)
    noisy = [t for t in range(16009, 16014) if t in terra and terra[t]["view"]]
    print(f"Terra T7700-16100: {totals['terra']} turns, {len(firings.get('terra', []))} firings "
          f"({100 * len(firings.get('terra', [])) / max(1, totals['terra']):.1f}%)")
    print(f"  firings at T16009-16013: {noisy or 'none'} -> {'PASS' if not noisy else 'FAIL'}")
    ok &= not noisy
    asks = [rec for rec in terra.values() if rec["place"] == "Victory Road - 2F"
            and any(isinstance(a, dict) and a.get("walk_to") == [36, 17] for a in rec["actions"] or [])
            and (rec["feedback"] or "").startswith("No way to (36,17)")]
    shown = [rec for rec in asks if rec["view"] and "(36,17)" in rec["view"]["text"]]
    print(f"  no-way asks for (36,17): {len(asks)}; with the record in their own prompt: {len(shown)} "
          f"(Fable's bar: at least 30)")
    pending = [rec for rec in terra.values() if rec["view"] and "Nothing of these changed" in rec["view"]["text"]]
    print(f"  firings saying nothing changed: {len(pending)}")
    t16013 = terra.get(16013)
    print(f"  T16013 view: {show(t16013['view']) if t16013 else '(no record)'}")

    sol_turns = 0
    for rec in replay(GAMES["sol"]):
        sol_turns += 1
        if rec["view"]:
            firings.setdefault("sol", []).append(rec)
    share = 100 * len(firings.get("sol", [])) / max(1, sol_turns)
    print(f"Sol whole game: {sol_turns} turns, {len(firings.get('sol', []))} firings ({share:.2f}%; bar at most 2%) -> "
          f"{'PASS' if share <= 2 else 'FAIL'}")
    ok &= share <= 2

    pool = [(g, rec) for g, recs in firings.items() for rec in recs]
    pick = rng.sample(pool, min(n_random, len(pool)))
    print(f"\n{len(pick)} random firings (seed {seed}) of {len(pool)}:")
    for g, rec in sorted(pick, key=lambda x: (x[0], x[1]["turn"])):
        print(f"- {g} T{rec['turn']} {rec['place']}{' (' + rec['part'] + ')' if rec['part'] else ''} "
              f"at ({rec['tile'][0]},{rec['tile'][1]}) [{rec['view']['why']}]: {show(rec['view'])}")
        print(f"    then sent {json.dumps(rec['actions'], ensure_ascii=False)} -> {(rec['feedback'] or '')[:160]}")
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        for g, recs in firings.items():
            with open(out_dir / f"{g}.jsonl", "w", encoding="utf-8") as f:
                for rec in recs:
                    f.write(json.dumps({k: rec[k] for k in ("turn", "place", "part", "tile", "view")},
                                       ensure_ascii=False) + "\n")
        print(f"\nfirings written to {out_dir}")
    print("\nqualification:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("replay")
    r.add_argument("trial")
    r.add_argument("--from-turn", type=int, default=0)
    r.add_argument("--to-turn", type=int, default=None)
    r.add_argument("--out", default=None)
    r.add_argument("--turns", default=None)
    r.add_argument("--random", type=int, default=0)
    r.add_argument("--seed", type=int, default=790)
    q = sub.add_parser("qualify")
    q.add_argument("--out-dir", default=None)
    q.add_argument("--random", type=int, default=40)
    q.add_argument("--seed", type=int, default=790)
    a = ap.parse_args(argv)
    if a.cmd == "qualify":
        return qualify(Path(a.out_dir) if a.out_dir else None, a.random, a.seed)
    wanted = {int(t) for t in a.turns.split(",")} if a.turns else set()
    fired, n = [], 0
    out = open(a.out, "w", encoding="utf-8") if a.out else None
    for rec in replay(a.trial, a.from_turn, a.to_turn):
        n += 1
        if rec["turn"] in wanted:
            print(f"T{rec['turn']} {rec['place']} ({rec['tile'][0]},{rec['tile'][1]}): {show(rec['view'])}")
        if rec["view"]:
            fired.append(rec)
            if out is not None:
                out.write(json.dumps({k: rec[k] for k in ("turn", "place", "part", "tile", "view")}, ensure_ascii=False) + "\n")
    if out is not None:
        out.close()
    print(f"{n} records, {len(fired)} firings ({100 * len(fired) / max(1, n):.2f}%)")
    for rec in random.Random(a.seed).sample(fired, min(a.random, len(fired))):
        print(f"- T{rec['turn']} {rec['place']} ({rec['tile'][0]},{rec['tile'][1]}) [{rec['view']['why']}]: {show(rec['view'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
