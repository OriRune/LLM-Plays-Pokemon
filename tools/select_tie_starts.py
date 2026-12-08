"""Choose the held-out starts of the goal_tie experiment (WP5.7) by the rule of design_v2 §1.2, fixed before any
outcome is seen.

    .venv/bin/python tools/select_tie_starts.py [--runs runs] [--out tie_starts.json] [--jobs 4] [--only GLOB]
        [--scan-only]

The population (§1.3) is every logged turn of ``RUNS/2026*/trial_1/turns.jsonl`` (the bench's own runs are not in
it) whose prompt shows the player free in the field and whose first pinned goal, else goal 1, is about catching
(``battlerecord.catch_goal``). Each such turn T is rebuilt as the bench's ``build_one`` rebuilds a start: the run's
latest checkpoint before T is resumed through the adapter with its memory, the seen texts are rebuilt from the log
(``seen_texts_from_log``), and the logged actions are replayed turn by turn, every turn's position, facing, mode and
party HP checked against the log (a mismatch rejects every later turn of that segment). At the start of T the
checks run on the live game, the tie's goal text and tag taken from T's logged prompt:

1. free: overworld and free, not on tall grass, none of the four neighbours tall grass;
2. catch goal: ``goal_tie(goal)["kind"] == "grass"``; a place or thing line puts T on the place-precedence list;
3. distance: the tie's tile 5 to 40 steps away;
4. the exploration target's walk crosses no tall grass: every planned ``Step.to`` of ``pathfind.plan`` to the
   target's tile off grass; for a way out (``exit``) or another place (``elsewhere``), in a scratch copy the walk is
   made and the exit crossed, the landing tile must be off grass and, for ``elsewhere``, the walk on the next map to
   the target line shown there (its first ``tie steps - leg - 1`` steps) must cross none;
5. no nearer grass next door: for every exit of the map the memory holds whose walk d is under the tie's steps, in a
   scratch copy the walk is made and the exit crossed; the nearest tall grass the memory has seen on the next map is
   w steps away (0 on landing in it); d + 1 + w <= tie steps rejects T;
6. a seen text ties wild Pokémon to grass (``goal_tie.grass_text``; the grass line needs it);
7. independence: no operator hint shown or given in T-3..T; at most 2 starts a source game (the root of its resume
   chain), at least 20 turns apart. A model goal 1 at or after the operator's first edit of the goals, side goals
   or pins in that run (``"by": "operator"``) is labelled ``operator_goal`` (assisted, §1.3) and kept out.

Preference: the model's own catch goal with no pin, then pinned starts; within each, the earliest turns first
(then the run). At most 10 starts. If fewer than 6 pass, the design's fallback, in order: rule 3 loosened to 4 to
60 steps; then a third start a game; then stop and say the bench cannot pose the question cleanly. Every value is
written to ``--out`` (JSON), the selection last. Scratch walks (``adapter.snapshot`` / ``restore``) change nothing
in the replay. Reads the run folders only; needs the ROM (``POKEMON_ROM``).
"""
from __future__ import annotations

import argparse
import functools
import json
import multiprocessing
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from harness.gen3.battlerecord import catch_goal  # noqa: E402

PIN_TITLE = "Goals set by the person running this game"
TAG = re.compile(r"^(?P<text>.*?)  \[(?P<tag>[^\]]*)\]$")
GOAL_LINE = re.compile(r"^(\d+)\. (.*)$")
MIN_STEPS, MAX_STEPS = 5, 40
LOOSE_MIN, LOOSE_MAX = 4, 60
MAX_STARTS, MIN_STARTS = 10, 6
PER_GAME, GAP = 2, 20
HINT_WINDOW = 3


# --------------------------------------------------------------------------------------
# The log scan (no emulator)
# --------------------------------------------------------------------------------------


def section(prompt: str, title: str) -> str | None:
    head = f"\n## {title}\n"
    if head not in prompt:
        return None
    return prompt.split(head, 1)[1].split("\n## ", 1)[0]


def numbered(body: str | None) -> list[tuple[str, str | None]]:
    """(goal text, tag) of the numbered lines of a section body."""
    out = []
    for line in (body or "").split("\n"):
        m = GOAL_LINE.match(line)
        if not m:
            continue
        t = TAG.match(m.group(2))
        out.append((t.group("text"), t.group("tag")) if t else (m.group(2), None))
    return out


def about_of(tag: str | None) -> str | None:
    """The place a goal's tag says the goal is about (``[in X; written turn N]``), else None."""
    m = re.match(r"in (.*); written turn \d+", tag or "")
    return m.group(1) if m else None


def game_of(run: Path) -> str:
    """The run folder that starts the resume chain ``run`` belongs to."""
    from harness.core.story import follow_chain
    chain, _ = follow_chain(run / "trial_1")
    return chain[0][0].parent.name


def checkpoints(run: Path) -> list[tuple[int, str]]:
    """(turn, path inside trial_1) of the run's numbered checkpoints and its start checkpoint."""
    from harness.core.saves import read_checkpoint
    out = []
    t1 = run / "trial_1"
    for p in sorted((t1 / "checkpoints").glob("turn_*.state")) + [t1 / "start" / "checkpoint.state"]:
        if p.is_file() and p.with_name(p.name + ".loop.json").is_file() and p.with_name(p.name + ".adapter.json").is_file():
            try:
                out.append((read_checkpoint(p).turn, str(p.relative_to(t1))))
            except Exception:  # noqa: BLE001 - an unreadable checkpoint is not a start
                continue
    return sorted(set(out))


def scan_log(run: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The candidate turns of one run (the population) with what the log says of each, and run-level counts."""
    records = []
    with open(run / "trial_1" / "turns.jsonl", encoding="utf-8") as fh:
        for line in fh:
            try:
                records.append(json.loads(line))
            except ValueError:
                continue
    hints = set()
    operator_goals: dict[str, int] = {}
    for r in records:
        extra = r.get("extra") or {}
        iv = r.get("intervention") or {}
        if extra.get("hints_shown") or (isinstance(iv, dict) and iv.get("kind") == "hint"):
            hints.add(int(r["turn"]))
        for src in (extra.get("knowledge"), extra.get("reflection")):
            for c in (src or {}).get("changes") or [] if isinstance(src, dict) else []:
                if isinstance(c, dict) and c.get("by") == "operator" and c.get("kind") in ("goals", "side_goals", "pinned"):
                    operator_goals.setdefault(str(c.get("kind")), int(r["turn"]))
    out = []
    for r in records:
        prompt = r.get("prompt")
        facts = r.get("facts") or {}
        if not isinstance(prompt, str) or not prompt or facts.get("mode") != "overworld" or facts.get("mode_detail") != "free":
            continue
        pins = numbered(section(prompt, PIN_TITLE))
        goals = numbered(section(prompt, "Your goals"))
        subject = pins[0] if pins else (goals[0] if goals else None)
        if subject is None or not catch_goal([subject[0]]):
            continue
        turn = int(r["turn"])
        assisted = min(operator_goals.values(), default=None)
        kind = "pinned" if pins else ("operator_goal" if assisted is not None and assisted <= turn else "own")
        out.append({
            "run": run.name, "turn": turn, "class": kind, "goal": subject[0],
            "about": None if pins else about_of(subject[1]), "pins": [p[0] for p in pins],
            "logged": {"map": facts.get("map"), "x": facts.get("x"), "y": facts.get("y"),
                       "location": (r.get("extra") or {}).get("location")},
            "hint_near": sorted(t for t in hints if turn - HINT_WINDOW <= t <= turn),
        })
    return out, {"records": len(records), "candidates": len(out)}


# --------------------------------------------------------------------------------------
# The checks on the rebuilt game (one worker per run)
# --------------------------------------------------------------------------------------


def _grass_at(terrain, tile, level) -> bool:
    from harness.gen3.tilemap import GRASS
    try:
        return terrain.tile(tile[0], tile[1], level)[0] == GRASS
    except Exception:  # noqa: BLE001 - off the terrain: no grass
        return False


def _here(adapter) -> tuple[str, tuple[int, int]]:
    s = adapter._reading[0].snapshot
    return f"{s.map_group}.{s.map_num}", (s.x, s.y)


def _route_grass(adapter, target, limit: int | None = None) -> dict[str, Any]:
    """The planned walk from where the player stands to ``target``: steps, and the grass tiles its ``Step.to``s land on
    (only the first ``limit`` steps when given)."""
    from harness.gen3 import pathfind
    terrain = pathfind.read_terrain(adapter.bridge, adapter.profile)
    _, at = _here(adapter)
    route = pathfind.plan(terrain, at, terrain.player_elevation, tuple(target))
    if route is None:
        return {"route": None}
    steps = route.steps if limit is None else route.steps[:max(0, limit)]
    grass = [list(s.to) for s in steps if _grass_at(terrain, s.to, s.elevation)]
    return {"route": route.kind, "steps": len(route.steps), "checked": len(steps), "grass": grass}


def _cross(adapter, tile, press: str | None, kind: str | None = None) -> dict[str, Any]:
    """In the scratch copy: walk to ``tile`` and go through (``press``, or UP into a door); the new map, the landing
    tile and whether it is grass, or why it did not cross."""
    from harness.core.interfaces import Button, Press, WalkTo
    from harness.gen3 import pathfind
    start = adapter.observe()
    before = (start.facts.get("map"), start.facts.get("x"), start.facts.get("y"))
    res = adapter.act([WalkTo(int(tile[0]), int(tile[1]))])
    obs = adapter.observe()
    if obs.facts.get("map") == before[0] and obs.facts.get("mode") == "overworld":
        button = press or ("up" if kind == "door" else None)
        if button:
            res = adapter.act([Press(Button[button.upper()])])
            obs = adapter.observe()
    out = {"feedback": res.feedback[:200], "map": obs.facts.get("map"), "location": obs.location,
           "at": [obs.facts.get("x"), obs.facts.get("y")], "mode": obs.facts.get("mode_detail")}
    out["crossed"] = obs.facts.get("map") != before[0]
    if out["crossed"] and obs.facts.get("mode") == "overworld":
        terrain = pathfind.read_terrain(adapter.bridge, adapter.profile)
        out["landing_grass"] = _grass_at(terrain, tuple(out["at"]), terrain.player_elevation)
    return out


def _nearest_seen_grass(adapter) -> dict[str, Any] | None:
    """The nearest tall grass tile the exploration memory has seen on the map the player is on, by the walks of the
    last observe (``goal_tie._grass``)."""
    from harness.gen3.goal_tie import _grass
    key, at = _here(adapter)
    last = adapter._last_ways
    if last is None or last[:3] != (key, at[0], at[1]):
        return None
    m = adapter.explorer.maps.get(key)
    return _grass(last[3], at, m.seen if m is not None else frozenset())


def check_start(adapter, cand: dict[str, Any]) -> dict[str, Any]:
    """Rules 1 to 6 at the start of the candidate's turn (the adapter just observed it). Values for every rule
    reached; ``failed`` names the first rule that failed (None: all six hold)."""
    from harness.gen3 import pathfind
    from harness.gen3.goal_tie import grass_text
    v: dict[str, Any] = {}
    obs_facts = adapter._reading[0]
    s = obs_facts.snapshot
    key, at = _here(adapter)
    terrain = pathfind.read_terrain(adapter.bridge, adapter.profile)
    level = terrain.player_elevation
    v["free"] = obs_facts.mode_state.mode == "overworld" and obs_facts.mode_state.detail == "free"
    v["on_grass"] = _grass_at(terrain, at, level)
    v["neighbour_grass"] = [list(n) for n in ((at[0], at[1] - 1), (at[0], at[1] + 1), (at[0] - 1, at[1]),
                                              (at[0] + 1, at[1])) if _grass_at(terrain, n, level)]
    v["location"] = obs_facts.location
    v["tile"] = [s.x, s.y]
    target = adapter.last_target
    v["target"] = None if target is None else {"text": target.text, "kind": target.kind, "tile": list(target.tile),
                                                "press": target.press, "steps": target.steps}
    texts = [row[0] for row in adapter.clues.rows()]
    gt = grass_text(texts)
    v["grass_text"] = gt[:100] if gt else None
    if not (v["free"] and not v["on_grass"] and not v["neighbour_grass"]):
        return {**v, "failed": 1}
    tie = adapter.goal_tie(cand["goal"], cand.get("about"), go_to=True)
    v["tie"] = tie and {k: tie[k] for k in ("kind", "line", "target")}
    if tie is None:
        return {**v, "failed": 2, "why": "no tie line"}
    if tie["kind"] != "grass":
        return {**v, "failed": 2, "place_precedence": True}
    steps = tie["target"]["steps"]
    v["tie_steps"] = steps
    if not LOOSE_MIN <= steps <= LOOSE_MAX:
        return {**v, "failed": 3}
    # rule 4: the exploration target's walk
    r4: dict[str, Any] = {"ok": None}
    if target is None:
        r4.update(ok=True, why="no target line")
    else:
        leg = _route_grass(adapter, target.tile)
        r4["leg"] = leg
        if leg.get("route") is None:
            r4.update(ok=True, why="no planned walk to the target")
        elif leg["grass"]:
            r4["ok"] = False
        elif target.kind in ("exit", "elsewhere"):
            snap = adapter.snapshot()
            try:
                cross = _cross(adapter, target.tile, target.press)
                r4["cross"] = cross
                if not cross["crossed"]:
                    r4["ok"] = True
                    r4["why"] = "the walk did not cross (stopped on the way)"
                elif cross.get("landing_grass"):
                    r4["ok"] = False
                elif target.kind == "elsewhere":
                    nxt = adapter.last_target
                    left = steps - leg["steps"] - 1
                    r4["next_target"] = None if nxt is None else {"text": nxt.text, "tile": list(nxt.tile)}
                    if nxt is None or left <= 0:
                        r4["ok"] = True
                    else:
                        leg2 = _route_grass(adapter, nxt.tile, limit=left)
                        r4["leg2"] = leg2
                        r4["ok"] = not leg2.get("grass")
                else:
                    r4["ok"] = True
            finally:
                r4["restored"] = adapter.restore(snap)["restored"]
        else:
            r4["ok"] = True
    v["rule4"] = r4
    # rule 5: exits nearer than the tie, and grass beyond them
    r5: dict[str, Any] = {"exits": [], "ok": True}
    m = adapter.explorer.maps.get(key)
    ways = adapter._last_ways[3] if adapter._last_ways is not None else None
    for tile, e in sorted((m.exits if m is not None else {}).items()):
        way = ways.way(tile) if ways is not None else None
        if way is None or way.steps >= steps:
            continue
        row: dict[str, Any] = {"tile": list(tile), "kind": e.kind, "d": way.steps, "leads_to": e.leads_to}
        snap = adapter.snapshot()
        try:
            cross = _cross(adapter, tile, e.direction, e.kind)
            row["cross"] = {k: cross.get(k) for k in ("crossed", "location", "at", "landing_grass")}
            if cross["crossed"]:
                if cross.get("landing_grass"):
                    row["w"] = 0
                else:
                    found = _nearest_seen_grass(adapter)
                    row["w"] = None if found is None else found["target"]["steps"]
                    row["grass_tile"] = None if found is None else found["target"]["tile"]
                if row["w"] is not None and way.steps + 1 + row["w"] <= steps:
                    row["nearer"] = True
                    r5["ok"] = False
        finally:
            row["restored"] = adapter.restore(snap)["restored"]
        r5["exits"].append(row)
    v["rule5"] = r5
    v["rule6"] = gt is not None
    if r4["ok"] is False:
        return {**v, "failed": 4}
    if not r5["ok"]:
        return {**v, "failed": 5}
    if not v["rule6"]:
        return {**v, "failed": 6}
    return {**v, "failed": None}


def check_run(job: tuple[str, str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Replay one run's segments and check each candidate turn (a worker)."""
    runs_dir, run_name, cands = job
    run = Path(runs_dir) / run_name
    import bench
    from harness.__main__ import gen3_adapter_factory
    from harness.core.loop import walk_around_for
    from harness.core.runner import read_run_config
    from harness.core.saves import read_checkpoint

    cm = bench._clues_module()
    if not hasattr(cm.load, "cache_info"):
        cm.load = functools.lru_cache(maxsize=4)(cm.load)     # the chain's log is read once per process
    run_config = read_run_config(run)
    trial_dir = run / "trial_1"
    cps = checkpoints(run)
    records: dict[int, Any] | None = None
    out = []
    by_cp: dict[tuple[int, str], list[dict[str, Any]]] = {}
    for c in cands:
        before = [cp for cp in cps if cp[0] < c["turn"]]
        if not before:
            out.append({**c, "failed": 0, "why": "no checkpoint before this turn"})
            continue
        by_cp.setdefault(before[-1], []).append(c)
    for (cp_turn, cp_path), group in sorted(by_cp.items()):
        if records is None:
            from harness.core.runlog import read_trial
            records = {r.turn: r for r in read_trial(trial_dir).records}
        adapter = gen3_adapter_factory(run_config)
        auto = run_config.help.auto_advance_text
        walk = walk_around_for(run_config)
        kw = {"walk_around": walk} if walk is not None else {}
        cp = trial_dir / cp_path
        adapter.resume(cp, keep_memory=True)
        bench.seed_seen_texts(adapter, trial_dir, read_checkpoint(cp).turn)
        wanted = {c["turn"]: c for c in group}
        diverged = None
        for t in range(cp_turn + 1, max(wanted) + 1):
            rec = records.get(t)
            if rec is None:
                diverged = f"turn {t}: not in the log"
                break
            obs = adapter.observe()
            diffs = bench._same(rec.facts, obs.facts)
            if diffs:
                diverged = f"turn {t}: " + "; ".join(diffs)
                break
            if t in wanted:
                c = wanted[t]
                t0 = time.time()
                try:
                    res = check_start(adapter, c)
                except Exception as exc:  # noqa: BLE001 - a check that breaks rejects the turn, said so
                    res = {"failed": 0, "why": f"check raised {type(exc).__name__}: {exc}"}
                out.append({**c, "checkpoint": cp_path, "checkpoint_turn": cp_turn, **res,
                            "check_s": round(time.time() - t0, 2)})
            if not rec.skipped and rec.actions:
                adapter.act(list(rec.actions), auto_advance_text=auto, **kw)
        if diverged is not None:
            for t, c in wanted.items():
                if not any(o["turn"] == t and o["run"] == c["run"] for o in out):
                    out.append({**c, "checkpoint": cp_path, "checkpoint_turn": cp_turn, "failed": 0,
                                "why": f"the replay diverged from the log at {diverged}"})
    return out


# --------------------------------------------------------------------------------------
# The selection
# --------------------------------------------------------------------------------------


def eligible(c: dict[str, Any], lo: int, hi: int) -> bool:
    """Rules 1 to 6 hold with the distance bounds ``lo``..``hi`` and no hint near (rule 7's first half)."""
    if c.get("class") == "operator_goal" or c.get("hint_near"):
        return False
    if c.get("failed") not in (None, 3) or "tie_steps" not in c:
        return False
    if not lo <= c["tie_steps"] <= hi:
        return False
    return bool(c.get("rule4", {}).get("ok") is not False and c.get("rule5", {}).get("ok") and c.get("rule6"))


def pick(cands: list[dict[str, Any]], per_game: int, limit: int) -> list[dict[str, Any]]:
    """Rule 7 and the preference order: own goals before pins, earliest turns first; at most ``per_game`` a game,
    ``GAP`` turns apart; at most ``limit``."""
    order = sorted(cands, key=lambda c: (0 if c["class"] == "own" else 1, c["turn"], c["run"]))
    chosen: list[dict[str, Any]] = []
    for c in order:
        same = [d for d in chosen if d["game"] == c["game"]]
        if len(same) >= per_game or any(abs(d["turn"] - c["turn"]) < GAP for d in same):
            continue
        chosen.append(c)
        if len(chosen) >= limit:
            break
    return chosen


def select(results: list[dict[str, Any]]) -> dict[str, Any]:
    steps = [("rule as written", MIN_STEPS, MAX_STEPS, PER_GAME),
             ("fallback 1: rule 3 loosened to 4..60 steps", LOOSE_MIN, LOOSE_MAX, PER_GAME),
             ("fallback 2: a third start a game", LOOSE_MIN, LOOSE_MAX, PER_GAME + 1)]
    tried = []
    for label, lo, hi, per in steps:
        chosen = pick([c for c in results if eligible(c, lo, hi)], per, MAX_STARTS)
        tried.append({"step": label, "starts": len(chosen)})
        if len(chosen) >= MIN_STARTS:
            return {"applied": label, "tried": tried, "starts": chosen, "enough": True}
    return {"applied": None, "tried": tried, "starts": chosen, "enough": False,
            "verdict": "fewer than 6 starts pass even after the fallback: the bench cannot pose this question cleanly "
                       "with the existing games (design_v2 §1.3); stage 1 does not run"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--runs", default=str(ROOT / "runs"))
    ap.add_argument("--out", default="tie_starts.json")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--only", default="2026*")
    ap.add_argument("--scan-only", action="store_true", help="the log scan only: candidate counts per run")
    ap.add_argument("--summary", default=None, help="also write a compact copy: the selection in full, every other "
                    "candidate as (run, turn, class, first failed rule, why, tie steps)")
    ap.add_argument("--from-json", default=None, help="select again from an earlier --out file (no replay)")
    args = ap.parse_args(argv)
    runs_dir = Path(args.runs).resolve()
    t0 = time.time()
    population = {}
    jobs = []
    for run in sorted(p for p in runs_dir.glob(args.only) if (p / "trial_1" / "turns.jsonl").is_file()):
        cands, counts = scan_log(run)
        population[run.name] = counts
        if cands:
            game = game_of(run)
            for c in cands:
                c["game"] = game
            jobs.append((str(runs_dir), run.name, cands))
    total = sum(len(j[2]) for j in jobs)
    print(f"population: {total} candidate turns in {len(jobs)} runs (of {len(population)} scanned)")
    for _, name, cands in jobs:
        kinds = {k: sum(1 for c in cands if c["class"] == k) for k in ("own", "pinned", "operator_goal")}
        print(f"  {name}: {len(cands)} {kinds}")
    if args.scan_only:
        return 0
    jobs.sort(key=lambda j: -len(j[2]))
    results: list[dict[str, Any]] = []
    if args.from_json:
        results = json.loads(Path(args.from_json).read_text(encoding="utf-8"))["candidates"]
    else:
        with multiprocessing.get_context("spawn").Pool(max(1, args.jobs)) as pool:
            for part in pool.imap_unordered(check_run, jobs):
                results += part
                print(f"  checked {len(results)}/{total} ({time.time() - t0:.0f} s)", flush=True)
    results.sort(key=lambda c: (c["run"], c["turn"]))
    failed = {}
    for c in results:
        failed[str(c.get("failed"))] = failed.get(str(c.get("failed")), 0) + 1
    efficacy = select(results)
    place = pick([c for c in results if c.get("place_precedence") and c.get("class") != "operator_goal"
                  and not c.get("hint_near")], PER_GAME, MAX_STARTS)
    out = {
        "rule": "design_v2.md §1.2 (WP5.7), fixed before any outcome",
        "made": time.strftime("%Y-%m-%d %H:%M:%S"),
        "seconds": round(time.time() - t0),
        "runs_dir": str(runs_dir),
        "population": population,
        "first_failed_rule": failed,
        "selection": efficacy,
        "place_precedence": place,
        "candidates": results,
    }
    Path(args.out).write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.summary:
        short = {k: v for k, v in out.items() if k != "candidates"}
        runs = sorted({c["run"] for c in results})
        whys = sorted({c["why"] for c in results if c.get("why")})
        short["runs"], short["whys"] = runs, whys
        short["candidate_columns"] = ["run (index into runs)", "turn", "class", "first failed rule (null: none)",
                                      "why (index into whys)", "tie steps", "hint near", "place precedence"]
        short["candidates"] = [[runs.index(c["run"]), c["turn"], c["class"], c.get("failed"),
                                whys.index(c["why"]) if c.get("why") else None, c.get("tie_steps"),
                                int(bool(c.get("hint_near"))), int(bool(c.get("place_precedence")))] for c in results]
        text = json.dumps({k: v for k, v in short.items() if k != "candidates"}, indent=1, ensure_ascii=False)
        rows = ",\n".join(" " + json.dumps(row, ensure_ascii=False) for row in short["candidates"])
        Path(args.summary).write_text(text[:-2] + ',\n "candidates": [\n' + rows + "\n ]\n}\n", encoding="utf-8")
    print(f"first failed rule: {failed}")
    print(f"selection: {efficacy['applied']}; {len(efficacy['starts'])} starts; place-precedence {len(place)}")
    for c in efficacy["starts"]:
        print(f"  {c['run']} T{c['turn']} {c['class']} {c['location']} {c['tile']} tie {c['tie_steps']} steps: {c['goal']!r}")
    return 0 if efficacy["enough"] else 1


if __name__ == "__main__":
    os.environ.setdefault("POKEMON_ROM", str(ROOT / "Pokemon Fire Red.gba"))
    sys.exit(main())
