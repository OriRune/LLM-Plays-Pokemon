"""Rebuild the record of ground opened with boulders (WP8.60, ``harness/gen3/progress.py``) from a game's logs.

    .venv/bin/python tools/progress_from_log.py build [--points ID,...]      # writes tools/continue_progress.json
    .venv/bin/python tools/progress_from_log.py show RUN TURN
    .venv/bin/python tools/progress_from_log.py texts [--points ID,...] [--trial RUN --checkpoint C --turns T,...]
    .venv/bin/python tools/progress_from_log.py check RUN CHECKPOINT LAST     # the same turns through ``act``

Games played before WP8.60 have no ``progress`` key in their sidecars, so a start of the continuation battery would
begin with an empty record. ``Rebuild`` reads the turn records of the trial and of the trials it was resumed from, up to
a turn and nothing after it, and feeds the same ``ProgressRecord`` the adapter uses: the reading each record
begins on, and each push its result line names ("pushed the boulder from (19,15) to (20,15)").

What a log does not hold comes from the ROM: where a map's boulders start (object templates), which tile has a coord
event, its var, and the tiles its script makes passable (``setmetatile``). The var is tracked: 100 once the script ran,
0 on entering Route 23 (``RESETS``, checked against pret's ``Route23_OnTransition``). Where the log itself says which
tiles opened ("The ground changed here: ..."), that is compared.

Two kinds of pushes are not in the log's words and are put back, and counted. ``filled``: a result line leaves out middle
clauses ("then ..., then"); the boulder then went from its last known tile to the next push's in one straight line, or
first on as it was going and then the way of the next push, and the act held at least that many presses each way.
``unsaid``: in older logs a walk's last press, turning to a boulder, could push it untold (Luna's T31915 and T39418;
today's ``act`` tells it); put back when the boulder is found one tile on and a walk since had ended facing it that way.
Any other gap starts a new run that is not whole, so it is never told as a way (``gaps``). ``ProgressRecord`` holds a run as one letter a push, so a rebuilt run cannot have a hole.

``continue_from.play_from`` gives a start the record of its checkpoint from the committed JSON
(``record_for``), where the checkpoint's own sidecar has none; the turns from there to T are played through ``act`` and
recorded as they happen. Act ages are put on the checkpoint's own act clock. Reads the run folders only."""
from __future__ import annotations

import argparse
import json
import os
import re
import struct
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Iterator

ROOT = Path(__file__).resolve().parent.parent
for _p in (str(ROOT), str(ROOT / "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from clues_from_log import acts_in  # noqa: E402
from harness.gen3.progress import STEPS, WORDS, ProgressRecord, tiles_words  # noqa: E402

RECORDS = ROOT / "tools" / "continue_progress.json"
POINTS = ROOT / "tools" / "continue_points.json"
ROUTE_23 = "3.42"
PUSH = re.compile(r"[Pp]ushed (?:the|a) boulder from \((\d+),(\d+)\) (to|onto the hole at) \((\d+),(\d+)\)|, then \.\.\.,")
OPEN = re.compile(r"The ground changed here: ([^.]*(?:\.\.[^.]*)*) (?:is|are) open now")
_TURN = re.compile(rb'"turn": (\d+)')
_DOOR = 0x400            # a collision bit, as ``ground._blocked`` reads it


def rom_path() -> str:
    return os.environ.get("POKEMON_ROM") or str(ROOT / "Pokemon Fire Red.gba")


class RomMaps:
    """What the rebuild needs of a map from the ROM: boulder starts and switches."""

    def __init__(self, bridge: Any = None):
        from harness.emu.bridge import MgbaBridge
        from harness.gen3.profiles import profile_for
        self.bridge = bridge or MgbaBridge(rom_path())
        if bridge is None:
            self.bridge.step(60)
        self.profile = profile_for(self.bridge)
        self._maps: dict[str, tuple[dict, dict, tuple[int, int]]] = {}

    def of(self, key: str) -> tuple[dict[int, tuple[int, int]], dict[tuple[int, int], tuple[int, list]], tuple[int, int]]:
        """(local id -> start tile, switch tile -> (var, tiles its script opens), (width, height))."""
        if key not in self._maps:
            from harness.gen3.explore import HEADER_LAYOUT, LAYOUT_SIZE
            from harness.gen3.parts import rom_templates
            from harness.gen3.stopwatch import (COORD_EVENT_SIZE, EVENTS_COORD_COUNT, EVENTS_COORDS, HEADER_EVENTS,
                                                coord_events_at, header_of)
            b = self.bridge
            header = header_of(b, self.profile, key)
            homes = {t.local_id: (t.x, t.y) for t in rom_templates(b, header)}
            events = b.read32(header + HEADER_EVENTS)
            at = b.read32(events + EVENTS_COORDS)
            switches = {}
            for i in range(b.read8(events + EVENTS_COORD_COUNT)):
                tile = struct.unpack("<HH", b.read_range(at + i * COORD_EVENT_SIZE, 4))
                for var, _, script in coord_events_at(b, header, tile):
                    opened = opened_by(b, script)
                    if opened:
                        switches[tile] = (var, opened)
            size = struct.unpack("<ii", b.read_range(b.read32(header + HEADER_LAYOUT) + LAYOUT_SIZE, 8))
            self._maps[key] = homes, switches, size
        return self._maps[key]


def opened_by(bridge: Any, pc: int) -> list[tuple[int, int]]:
    """The tiles a script's ``setmetatile`` commands make passable, along its straight path."""
    from harness.gen3.stopwatch import _PLAIN
    out = []
    for _ in range(60):
        op = bridge.read8(pc)
        if op == 0xA2:                         # setmetatile x, y, metatile, impassable
            x, y, _tile, shut = struct.unpack("<4H", bridge.read_range(pc + 1, 8))
            if not shut:
                out.append((x, y))
            pc += 9
        elif op in (0x06, 0x07):               # goto_if, call_if: the straight path goes on
            pc += 6
        elif op == 0x21:                       # compare_var_to_value var, value
            pc += 5
        elif op in _PLAIN:
            pc += _PLAIN[op]
        else:
            break
    return sorted(out, key=lambda t: (t[1], t[0]))


def records(trial: Path, last: int | None = None) -> Iterator[dict[str, Any]]:
    """The turn records of the trial's chain, oldest first, each turn once, through ``last``."""
    from harness.core.story import follow_chain
    chain, _ = follow_chain(trial)
    for folder, until in chain:
        with open(Path(folder) / "turns.jsonl", "rb") as fh:
            for raw in fh:
                m = _TURN.search(raw[:64])
                if m is None or not raw.endswith(b"\n"):
                    continue
                t = int(m.group(1))
                if (until is not None and t > until) or (last is not None and t > last):
                    break
                yield slim(raw)


def slim(raw: bytes) -> dict[str, Any]:
    """The fields the rebuild reads, without parsing the prompt and the reply: a record is 20 to 60 KB."""
    d = json.loads(raw)
    f = d.get("facts") or {}
    extra = d.get("extra") or {}
    return {"turn": d["turn"], "map": f.get("map"), "location": f.get("location"), "x": f.get("x"), "y": f.get("y"),
            "mode": f.get("mode"), "detail": f.get("mode_detail"),
            "hp": [m.get("hp") for m in f.get("party") or [] if isinstance(m, dict)],
            "feedback": d.get("feedback") or "", "seen": extra.get("seen_text") or [],
            "presses": Counter(b for b in d.get("executed") or [] if isinstance(b, str)),
            "walks": (extra.get("act_details") or {}).get("walks") or [],
            "acts": acts_in(d)}


class Rebuild:
    """A ``ProgressRecord`` fed from turn records in order (``feed``)."""

    def __init__(self, maps: Any):
        self.maps = maps
        self.record = ProgressRecord()
        self.acts = 0
        self.turn: int | None = None
        self.vars: dict[int, int] = {}
        self.key: str | None = None
        self.at: dict[int, tuple[int, int]] = {}
        """Local id -> where the boulder stands, on the current map."""
        self.filled = 0
        """Pushes put back where a result line left out middle clauses."""
        self.unsaid = 0
        """Pushes put back that a walk's last, facing press made and the log's code did not tell."""
        self.faced: set[tuple[str, tuple[int, int], str]] = set()
        """(map, tile, direction) of the walks since the last push that ended facing something."""
        self.gaps: list[dict[str, Any]] = []
        self.openings: list[dict[str, Any]] = []
        """Every push onto a switch that had not been pressed: turn, map, switch, the run, whether it is whole."""
        self.unlike: list[str] = []
        """Openings whose "The ground changed here" text in the log names other tiles."""

    def rows(self, key: str) -> list[list[int]]:
        _, switches, (w, h) = self.maps.of(key)
        rows = [[0] * w for _ in range(h)]
        for var, tiles in switches.values():
            if not self.vars.get(var):
                for x, y in tiles:
                    rows[y][x] = _DOOR
        return rows

    def see(self, r: dict[str, Any], tile: tuple[int, int] | None = None) -> None:
        key = "{}.{}".format(*r["map"])
        if key != self.key:
            self.key = key
            self.at = dict(self.maps.of(key)[0])
            if key == ROUTE_23:
                self.vars.clear()
        field = r["mode"] == "overworld"
        self.record.see(key, r["location"], tile or (r["x"], r["y"]), self.rows(key) if field else None, self.acts,
                        lambda v: self.vars.get(v, 0), bool(r["hp"]) and not any(r["hp"]))

    def feed(self, r: dict[str, Any]) -> None:
        """One turn: the reading it began on, the pushes its result line names, the tiles its walks went over."""
        self.turn = r["turn"]
        if r["map"] is None or r["location"] is None:
            self.acts += r["acts"]
            return
        self.see(r)
        self.acts += r["acts"]
        if not r["acts"]:
            return
        key, elided = self.key, False
        self.faced |= {(key, tuple(w["end"]), w["face"]) for w in r["walks"] if w.get("face") and w.get("end")}
        for m in PUSH.finditer(r["feedback"]):
            if m.group(1) is None:
                elided = True
                continue
            start, to = (int(m[1]), int(m[2])), (int(m[4]), int(m[5]))
            self._push(r, start, to, "hole" in m[3], elided)
            elided = False
        told = OPEN.search(r["feedback"])
        if told and self.maps.of(key)[1] and (not self.openings or self.openings[-1]["turn"] != r["turn"]
                     or told[1] != self.openings[-1]["tiles"]):
            self.unlike.append(f"T{r['turn']}: the log says {told[1]} opened")
        opened = {t for o in self.record.openings.values() if o.key == key and o.standing is not None for t in o.tiles}
        for tile in walked(r["walks"]):
            if tile in opened:
                self.see({**r, "mode": "overworld", "hp": []}, tile)
        if any("whited out" in t for t in r["seen"]) or "whited out" in r["feedback"]:
            self.record.wiped()

    def _push(self, r: dict[str, Any], start, to, fell: bool, elided: bool) -> None:
        homes, switches, _ = self.maps.of(self.key)
        move = next((m for m, d in STEPS.items() if (start[0] + d[0], start[1] + d[1]) == to), None)
        if move is None:
            self.gaps.append({"turn": r["turn"], "why": f"{start} to {to} is not one step"})
            return
        who = next((i for i, t in self.at.items() if t == start), None)
        if who is None:
            for i, at in self.at.items():
                moves = self._left_out(r, i, at, start, move, elided)
                if moves:
                    for m in moves:
                        to_ = (at[0] + STEPS[m][0], at[1] + STEPS[m][1])
                        self._one(r, i, at, to_, False)
                        at = to_
                    who = i
                    break
        if who is None:
            who = next((i for i, t in homes.items() if t == start), None)      # it had gone back to its start
        if who is None:
            near = min(self.record.run, key=lambda i: abs(self.at[i][0] - start[0]) + abs(self.at[i][1] - start[1]),
                       default=None)
            self.gaps.append({"turn": r["turn"], "why": f"no boulder known at {start}", "last": self.at.get(near)})
            who = near if near is not None else -1
            self.record.run.pop(who, None)
        self._one(r, who, start, to, fell)

    def _left_out(self, r: dict[str, Any], i: int, at, start, move: str, elided: bool) -> str:
        """The pushes the log does not tell that brought boulder ``i`` from ``at`` to ``start``, or "" where the log
        does not settle them."""
        dx, dy = start[0] - at[0], start[1] - at[1]
        ways = {m: max(0, dx * STEPS[m][0] + dy * STEPS[m][1]) for m in STEPS}
        need = {m: n for m, n in ways.items() if n}
        if not need:
            return ""
        if elided and sum(need.values()) <= 14 and all(r["presses"].get(WORDS[m], 0) >= n for m, n in need.items()):
            last = self.record.run[i].moves[-1:] if i in self.record.run else ""
            if len(need) == 1 or (last in need and move in need and last != move):
                order = sorted(need, key=lambda m: (m != last, m == move))
                self.filled += sum(need.values())
                return "".join(m * need[m] for m in order)
        step = STEPS[move]
        if need == {move: 1} and (self.key, (at[0] - step[0], at[1] - step[1]), WORDS[move].lower()) in self.faced:
            self.unsaid += 1
            return move
        return ""

    def _one(self, r: dict[str, Any], who: int, start, to, fell: bool) -> None:
        homes, switches, _ = self.maps.of(self.key)
        press = switches.get(to)
        opens = press is not None and not self.vars.get(press[0])
        if opens:
            self.vars[press[0]] = 100
        self.see({**r, "mode": "overworld", "hp": []})
        self.record.pushed(who, start, to, homes.get(who), self.acts, lambda t: switches[t][0] if t in switches else None, fell)
        self.at[who] = to
        self.faced.clear()
        if opens:
            run = self.record.run[who]
            self.openings.append({"turn": r["turn"], "map": self.key, "switch": list(to), "from": list(run.start),
                                  "moves": run.moves, "whole": run.whole, "tiles": tiles_words(press[1])})

    def json_at(self, clock: int | None = None) -> dict[str, Any]:
        """The sidecar entry, its ages moved onto the act clock ``clock`` reads at this point."""
        out = json.loads(json.dumps(self.record.to_json()))
        shift = 0 if clock is None else clock - self.acts
        for o in out["openings"]:
            o["last"] += shift
            for r in o["runs"]:
                r["act"] += shift
            if o["standing"]:
                o["standing"]["act"] += shift
        for r in out["runs"]:
            r["act"] += shift
        return out


def walked(walks: Iterable[dict[str, Any]]) -> Iterator[tuple[int, int]]:
    """The tiles the act's walks went over, from their first planned path up to where each ended."""
    for w in walks:
        start, end, paths = w.get("start"), w.get("end"), w.get("paths") or []
        if not start or not end or not paths:
            continue
        x, y = start
        for m in paths[0]:
            if [x, y] == list(end) and w.get("ended") != "arrived":
                break
            if m not in STEPS:
                break
            x, y = x + STEPS[m][0], y + STEPS[m][1]
            yield x, y
            if [x, y] == list(end):
                break


def clock_of(checkpoint: Path) -> int | None:
    side = Path(str(checkpoint) + ".adapter.json")
    if not side.is_file():
        return None
    return ((json.loads(side.read_text(encoding="utf-8")).get("events")) or {}).get("acts")


def rebuild(trial: Path, turns: Iterable[int], maps: Any, clocks: dict[int, int | None] | None = None
            ) -> tuple[dict[int, dict[str, Any]], Rebuild]:
    """``{turn: sidecar entry after that turn}`` for each of ``turns``, and the rebuild as it ended."""
    want, out, rb = sorted(set(turns)), {}, Rebuild(maps)
    clocks = clocks or {}
    for r in records(trial, want[-1] + 1):
        while want and want[0] < r["turn"]:
            if r["map"] is not None and r["location"] is not None:
                rb.see(r)                       # the reading the checkpoint was saved on
            out[want[0]] = rb.json_at(clocks.get(want[0]))
            want.pop(0)
        if want:
            rb.feed(r)
    return out, rb


def record_for(trial: Path, turn: int, path: Path = RECORDS) -> dict[str, Any] | None:
    """The rebuilt record of ``trial`` after ``turn`` from the committed file, or None."""
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return (data.get("records") or {}).get(f"{Path(trial).parent.name}/{Path(trial).name}:{turn}")


def build(ids: set[str] | None = None, path: Path = RECORDS, extra: Iterable[tuple[str, int]] = ()) -> dict[str, Any]:
    points = [p for p in json.loads(POINTS.read_text(encoding="utf-8"))["points"]
              if p.get("start") and (not ids or p["id"] in ids)]
    wanted: dict[str, dict[int, str]] = {}
    for p in points:
        wanted.setdefault(p["trial"], {})[p["start"]["turn"]] = p["start"]["checkpoint"]
    maps, records_, notes = RomMaps(), {}, {}
    for trial, turns in sorted(wanted.items()):
        clocks = {t: clock_of(ROOT / trial / c) for t, c in turns.items()}
        got, rb = rebuild(ROOT / trial, turns, maps, clocks)
        name = "/".join(Path(trial).parts[-2:])
        for t, entry in got.items():
            records_[f"{name}:{t}"] = entry
        notes[name] = {"filled": rb.filled, "unsaid": rb.unsaid, "gaps": rb.gaps, "unlike": rb.unlike, "openings": len(rb.openings),
                       "whole": sum(o["whole"] for o in rb.openings)}
        print(name, sorted(turns), json.dumps(notes[name]))
    out = {"v": 1, "about": "The progress record (WP8.60) each start of tools/continue_points.json had at its checkpoint, "
                            "rebuilt from the logs up to that turn by tools/progress_from_log.py build.",
           "records": dict(sorted(records_.items()))}
    if path is not None:
        path.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")).replace('"records":{', '"records":{\n')
                        .replace('},"202', '},\n"202') + "\n", encoding="utf-8")
    return out


def replayed(trial: Path, checkpoint: str, last: int, record: dict[str, Any] | None = None) -> Iterator[tuple[int, Any, dict[str, Any], dict[str, Any] | None]]:
    """The logged actions of the turns after ``checkpoint`` through ``act`` on today's code:
    (turn, adapter, its record, the act's ``progress`` details), until ``last`` or until the game is not the log's."""
    import continue_from as cf
    from harness.core.runlog import TurnRecord
    from harness.core.runner import _norm, read_run_config, walk_around_for
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    config = read_run_config(Path(trial).parent)
    adapter = Gen3Adapter(MgbaBridge(rom_path()))
    state = Path(trial) / "checkpoints" / checkpoint
    adapter.resume(state, keep_memory=True)
    if record is not None:
        adapter.progress.load_json(record)
    first = json.loads(Path(str(state) + ".loop.json").read_text(encoding="utf-8"))["turn"] + 1
    around = walk_around_for(config)
    kw: dict[str, Any] = {"walk_around": around} if around else {}
    for turn, d in cf.read_turns(Path(trial), first, last).items():
        r = TurnRecord.from_json(d)
        off = cf.same_game(_norm(adapter.observe().facts), r.facts)
        if off:
            print(f"T{turn}: not the logged game any more ({off})")
            return
        if r.skipped:
            continue
        if config.help.explore_action:
            kw["explore"] = bool((r.extra.get("explore") or {}).get("offered"))
        if getattr(config.help, "claim_test", False):
            c = r.extra.get("claim_test") or {}
            kw["claim_test"] = c["target"] if c.get("offered") and isinstance(c.get("target"), dict) else False
        act = adapter.act(list(r.actions), auto_advance_text=config.help.auto_advance_text, **kw)
        yield turn, adapter, d, act.details.get("progress")


def check(trial: Path, checkpoint: str, last: int) -> bool:
    """Compare the record the adapter makes of the replayed turns with the one rebuilt from their log lines."""
    maps, pushes, live = RomMaps(), [], None
    done = None
    for turn, adapter, _, progress in replayed(trial, checkpoint, last):
        pushes += [(turn, *p) for p in (progress or {}).get("pushes", [])]
        live, done = adapter.progress.to_json(), turn
    first = json.loads(Path(str(Path(trial) / "checkpoints" / checkpoint) + ".loop.json").read_text(encoding="utf-8"))["turn"]
    rb = Rebuild(maps)
    ours: list[tuple] = []
    plain = rb.record.pushed

    def noted(who, start, to, *a, **k):
        ours.append((rb.turn, who, *start, *to))
        plain(who, start, to, *a, **k)
    rb.record.pushed = noted                                   # type: ignore[method-assign]
    for r in records(trial, (done or first) + 1):
        if first < r["turn"] <= (done or first):
            rb.feed(r)
        elif r["turn"] == (done or first) + 1:
            rb.see(r)

    def bare(data):
        return [{k: v for k, v in o.items() if k not in ("last", "standing")}
                | {"runs": [(x["boulder"], x["from"], x["moves"], x["whole"]) for x in o["runs"]],
                   "standing": {k: v for k, v in (o["standing"] or {}).items() if k != "act"}} for o in data["openings"]]
    # a boulder already moved when the checkpoint was saved has no known start here (-1)
    same_pushes = [(p[0], *p[2:]) if o[1] == -1 else tuple(p) for p, o in zip(pushes, ours)] == \
        [(o[0], *o[2:]) if o[1] == -1 else o for o in ours] and len(pushes) == len(ours)
    same = live is not None and bare(live) == bare(rb.record.to_json())
    print(f"{Path(trial).parent.name} {checkpoint} to T{done}: {len(pushes)} pushes played, {len(ours)} rebuilt, "
          f"{'the same' if same_pushes else 'NOT the same'}; openings {'the same' if same else 'NOT the same'}")
    if not (same and same_pushes):
        print(" played :", pushes, json.dumps(live and bare(live)))
        print(" rebuilt:", ours, json.dumps(bare(rb.record.to_json())))
    return same and same_pushes


def texts(trial: Path, checkpoint: str, record: dict[str, Any] | None, turns: list[int]) -> Iterator[tuple[int, dict | None]]:
    """The record's answer at the prompt of each of ``turns``: the checkpoint with ``record``, then the logged turns
    through ``act``."""
    first = json.loads(Path(str(Path(trial) / "checkpoints" / checkpoint) + ".loop.json").read_text(encoding="utf-8"))["turn"]
    if first + 1 in turns:
        raise ValueError(f"T{first + 1} is the checkpoint's own next turn: take an earlier checkpoint")
    for turn, adapter, _, _ in replayed(trial, checkpoint, max(turns) - 1, record):
        if turn + 1 in turns:
            adapter.observe()
            yield turn + 1, adapter.progress_record()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build")
    p.add_argument("--points", default="")
    p = sub.add_parser("texts")
    p.add_argument("--points", default="")
    p.add_argument("--trial")
    p.add_argument("--checkpoint")
    p.add_argument("--turns", default="")
    p = sub.add_parser("show")
    p.add_argument("run")
    p.add_argument("turn", type=int)
    p = sub.add_parser("check")
    p.add_argument("run")
    p.add_argument("checkpoint")
    p.add_argument("last", type=int)
    a = ap.parse_args(argv)
    if a.cmd == "build":
        build({x for x in a.points.split(",") if x})
        return 0
    if a.cmd == "texts":
        if a.trial:
            trial = Path(a.trial) / "trial_1"
            at = json.loads((trial / "checkpoints" / (a.checkpoint + ".loop.json")).read_text(encoding="utf-8"))["turn"]
            got, _ = rebuild(trial, [at], RomMaps(), {at: clock_of(trial / "checkpoints" / a.checkpoint)})
            jobs = [("", trial, a.checkpoint, got[at], [int(t) for t in a.turns.split(",")])]
        else:
            ids = {x for x in a.points.split(",") if x}
            jobs = [(q["id"], ROOT / q["trial"], Path(q["start"]["checkpoint"]).name,
                     record_for(ROOT / q["trial"], q["start"]["turn"]), [q["turn"]])
                    for q in json.loads(POINTS.read_text(encoding="utf-8"))["points"]
                    if q.get("start") and (q["id"] in ids or not ids and q["set"].startswith("vr"))]
        from harness.core.prompt import HERE_BEFORE_TITLE, STANDING_TITLE
        from harness.core.memory import estimate_tokens
        for name, trial, checkpoint, record, turns in jobs:
            for turn, out in texts(trial, checkpoint, record, turns):
                body = "\n\n".join(f"## {t}\n{out[k]}" for k, t in (("here", HERE_BEFORE_TITLE), ("standing", STANDING_TITLE))
                                   if out and out.get(k))
                print(f"\n### {name or Path(trial).parent.name} T{turn}: {estimate_tokens(body) if body else 0} tokens"
                      + (f"; not told: {out['why_not']}" if out and out.get("why_not") else "") + f"\n\n{body or '(nothing)'}",
                      flush=True)
        return 0
    trial = Path(a.run) if (Path(a.run) / "turns.jsonl").is_file() else Path(a.run) / "trial_1"
    if a.cmd == "check":
        return 0 if check(trial, a.checkpoint, a.last) else 1
    got, rb = rebuild(trial, [a.turn], RomMaps())
    for o in rb.openings:
        print(json.dumps(o))
    print(json.dumps({"filled": rb.filled, "unsaid": rb.unsaid, "gaps": rb.gaps, "unlike": rb.unlike}))
    print(json.dumps(got.get(a.turn), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
