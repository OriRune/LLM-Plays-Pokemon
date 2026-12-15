"""Build ``tests/fixtures/wp790/`` (WP7.90, P4: the obstacle record).

    .venv/bin/python tools/build_wp790_fixtures.py

From the Dec 9, 2026 runs (read only):

* ``terra_vr2f_15996``: Terra's ``event_015996_stall`` checkpoint as it is: Victory Road 2F (middle part) at (34,19),
  free, just after the 59th logged no-way ask for (36,17) (the ground at (33,16..17) closed); the adapter sidecar
  without ``transcript`` and ``clues``.
* ``luna_tower_13100_13130/turns.jsonl`` and ``terra_vr2f_15480_16016/turns.jsonl`` (turns 15480 to 15530, which hold
  three no-way asks for (36,17), then 15985 to 16016): those turns of the logs, each
  record cut to what ``tools/obstacles_from_log.py`` reads (the facts it stamps with, the actions, the result, the
  act's walks and the text seen), so the record's lines over the named turns are tested without the run folders.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_RUNS = ROOT / "runs" if (ROOT / "runs").is_dir() else ROOT.parents[2] / "runs"
LUNA = _RUNS / "20261209-091820_gpt-6-luna_resume_full" / "trial_1"
TERRA = _RUNS / "20261209-091820_gpt-6.1-terra_resume_full" / "trial_1"
OUT = ROOT / "tests" / "fixtures" / "wp790"
DROP = ("transcript", "clues")
SLICES = (("luna_tower_13100_13130", LUNA, ((13100, 13130),)),
          ("terra_vr2f_15480_16016", TERRA, ((15480, 15530), (15985, 16016))))


def cut(r: dict) -> dict:
    f = r.get("facts") or {}
    snap = f.get("snapshot") or {}
    bag = snap.get("bag") or {}
    facts = {k: f.get(k) for k in ("location", "map", "x", "y", "mode", "mode_detail", "part", "milestones_now")}
    facts["party"] = [{"moves": [{"name": m.get("name")} for m in p.get("moves") or []]} for p in f.get("party") or []]
    facts["snapshot"] = {"badge_count": snap.get("badge_count"),
                         "progress": {"vars_hash": (snap.get("progress") or {}).get("vars_hash")},
                         "bag": {k: [{"name": i.get("name")} for i in bag.get(k) or []] for k in ("Key Items", "TM Case")}}
    extra = r.get("extra") or {}
    walks = (extra.get("act_details") or {}).get("walks") or []
    return {"v": r["v"], "turn": r["turn"], "facts": facts, "actions": r.get("actions"), "feedback": r.get("feedback"),
            "skipped": r.get("skipped"), "extra": {"act_details": {"walks": walks}, "seen_text": extra.get("seen_text")}}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    src = TERRA / "checkpoints" / "event_015996_stall.state"
    dst = OUT / "terra_vr2f_15996.state"
    shutil.copyfile(src, dst)
    data = json.loads(Path(str(src) + ".adapter.json").read_text(encoding="utf-8"))
    for k in DROP:
        data.pop(k, None)
    Path(str(dst) + ".adapter.json").write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")
    for name, trial, ranges in SLICES:
        folder = OUT / name
        folder.mkdir(exist_ok=True)
        last = max(b for _, b in ranges)
        with open(trial / "turns.jsonl", encoding="utf-8") as f, open(folder / "turns.jsonl", "w", encoding="utf-8") as w:
            for line in f:
                t = int(line[17:30].split(",")[0])
                if any(a <= t <= b for a, b in ranges):
                    w.write(json.dumps(cut(json.loads(line)), ensure_ascii=False) + "\n")
                elif t > last:
                    break
        print(name, (folder / "turns.jsonl").stat().st_size)
    print(dst.name, dst.stat().st_size, Path(str(dst) + ".adapter.json").stat().st_size)


if __name__ == "__main__":
    main()
