"""Does the obstacle record make a model stop re-sending a dead action? (WP7.90, P4) A replay probe on logged prompts.

    .venv/bin/python tools/probe_obstacles.py CONFIG [--n 3] [--per-group 20] [--arms A,B,C,D,E]
                                              [--json OUT] [--dry-run] [--resume] [--report]

**The turns.** ``tools/obstacles_from_log.py`` replays the record over three games (Luna T13000 to 14940, Terra
T7700 to 16100, Sol's whole game; the ranges of its ``qualify``). A turn is a *dead repeat* when the record would
have been shown in its prompt and the logged reply then sent the same dead action again: a walk_to or go_to of a
shown walk record that found no way again, or, for a shown stop, a step that started the same message ("..., then a
dialog opened." with no "with"). Three groups of ``--per-group`` turns (default 20): ``terra_vr2f`` (Terra's asks for
(36,17) on Victory Road 2F, from (34,9) when there are enough), ``luna_tower`` (Luna on Pokémon Tower 6F, the ghost's
stop), ``mixed`` (every other walk record of the three games). Within a group the turns are put in game order, cut
into ``--per-group`` runs of equal count, and one turn is drawn from each with ``random.Random(SELECT_SEED)``.

**The arms**, each the logged prompt (system message and screenshot as logged) with parts changed:

- ``A`` as logged;
- ``B`` the record: the section "## Tried before here" (``harness.core.prompt.obstacle_section``) with the text the
  replay gives for that turn, where ``build_prompt`` puts it: right after "## Result of your last action" and the
  memory notice after it, if any;
- ``C`` B with the contrast sentence (``obstacle_contrast``), only on turns whose replayed view has one;
- ``D`` (Tower turns whose result has the sentence) A with WP7.75's truth fix applied: the logged "The walk was cut short by a battle: once it is
  over, send the same walk_to again to go on." taken out of the result (the logs are from before WP7.75);
- ``E`` (the same turns) D plus the record (the prompt the current harness would give under the switch).

**Sampling.** Each (turn, arm) is sent ``--n`` times with CONFIG's model block, seeds ``call_seed(run.base_seed + 1,
turn, k)``, the same for every arm; thinking as CONFIG's play call would have had it (``probe_skillcue.thinking_for``),
retried through an outage as the loop does (``probe_skillcue.ask``).

**Scoring** (``judge``): ``parse_reply`` under CONFIG's switches. ``resend``: for a walk record, a walk_to of the same
tile or a go_to of the same name; for a stop, a walk_to onto one of its trigger tiles or to a tile a logged walk was
stopped on the way to, or (the player free) a first direction press from where the player stands onto a trigger tile.
``other``: anything else; ``invalid``: refused or no reply. The share of ``resend`` per arm and group, Wilson 95%
intervals, and a sign test of each arm against A over turns (a turn counts + when the arm re-sent on fewer of its
samples than A).

**Files.** ``--json`` (default ``probes/obstacles/<config stem>.json``) holds the turns, every prompt as text (the image
as its placeholder), every reply and its verdict, rewritten after every reply; ``--resume`` goes on from it. An
existing file is never overwritten without ``--resume``. ``--dry-run`` sends nothing: it selects the turns, builds every
arm's prompt, checks each change landed once, judges each logged reply under arm A (every one must judge ``resend``,
since that is how it was selected), and prints counts, prompt sizes and the time at ``SEC_PER_CALL``. Nothing is written
into ``runs/``.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _load_tool(name: str):
    key = f"_obstacles_{name}"
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, ROOT / "tools" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[key] = mod
    spec.loader.exec_module(mod)
    return mod


ps = _load_tool("probe_score")        # split_prompt, messages_for, wilson, sign_test
sc = _load_tool("probe_skillcue")     # ask, parse, thinking_for, seeds_for
ofl = _load_tool("obstacles_from_log")

SELECT_SEED = 7900
SEC_PER_CALL = 20.0
MAX_CONSECUTIVE_ERRORS = 5
DEFAULT_ARMS = "A,B,C,D,E"
GROUPS = ("terra_vr2f", "luna_tower", "mixed")
RANGES = (("luna", 13000, 14940), ("terra", 7700, 16100), ("sol", 0, None))
CUT_SHORT = " The walk was cut short by a battle: once it is over, send the same walk_to again to go on."
RESULT = "## Result of your last action\n"
NOTICES = ("## About your memory\n", "## About your last answer\n")
DIRS = {"UP": (0, -1), "DOWN": (0, 1), "LEFT": (-1, 0), "RIGHT": (1, 0)}
STEP_STOP = re.compile(r"then a dialog opened\.")


# --- the turns -------------------------------------------------------------------------------------------

def _walk_items(actions) -> list[tuple[str, Any]]:
    out = []
    for a in actions or []:
        if isinstance(a, dict) and isinstance(a.get("walk_to"), list) and len(a["walk_to"]) == 2:
            out.append(("walk", (int(a["walk_to"][0]), int(a["walk_to"][1]))))
        elif isinstance(a, dict) and isinstance(a.get("go_to"), str):
            out.append(("go", a["go_to"]))
    return out


def _what(o: dict[str, Any]) -> tuple[str, Any]:
    w = o["what"]
    m = re.fullmatch(r"\((\d+),(\d+)\)", w)
    return ("walk", (int(m.group(1)), int(m.group(2)))) if m else ("go", w)


def dead_repeat(rec: dict[str, Any]) -> dict[str, Any] | None:
    """The shown obstacle the logged reply tried again with nothing gained, or None."""
    fb = rec.get("feedback") or ""
    for o in rec.get("shown") or []:
        if o["kind"] == "walk":
            if _what(o) in _walk_items(rec.get("actions")) and ("No way to" in fb or "Could not go" in fb
                                                                   or "no way" in fb.lower()):
                return o
        elif STEP_STOP.search(fb) and "a dialog opened with" not in fb:
            return o
    return None


def collect(runs_root: Path | None = None) -> list[dict[str, Any]]:
    """Every dead-repeat turn of the three games, with its group."""
    out = []
    stopped_on_way: dict[str, set] = {}
    for game, first, last in RANGES:
        for rec in ofl.replay(ofl.GAMES[game], first, last):
            for it in (rec.get("log") or {}).get("tries") or []:
                pass
            o = dead_repeat(rec)
            if o is None:
                continue
            ident = f"{o['kind']}|{o['map']}|{o['what']}|{o['part'] or ''}"
            if o["kind"] == "stop":
                for kind, target in _walk_items(rec.get("actions")):
                    if kind == "walk":
                        stopped_on_way.setdefault(ident, set()).add(target)
            if game == "terra" and o["kind"] == "walk" and o["what"] == "(36,17)" and rec["place"] == "Victory Road - 2F":
                group = "terra_vr2f"
            elif game == "luna" and o["kind"] == "stop" and rec["place"] == "Pokémon Tower - 6F":
                group = "luna_tower"
            elif o["kind"] == "walk":
                group = "mixed"
            else:
                continue
            out.append({"id": f"{game}-{rec['turn']}", "game": game, "turn": rec["turn"], "group": group,
                        "trial": rec["trial"], "place": rec["place"], "tile": rec["tile"], "free": rec["free"],
                        "obstacle": o, "view": rec["view"], "logged_actions": rec.get("actions"),
                        "logged_feedback": rec.get("feedback")})
    for p in out:
        o = p["obstacle"]
        ident = f"{o['kind']}|{o['map']}|{o['what']}|{o['part'] or ''}"
        p["stopped_walks"] = sorted([list(t) for t in stopped_on_way.get(ident, ())])
    return out


def select(points: Sequence[dict[str, Any]], per_group: int, seed: int = SELECT_SEED) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    chosen = []
    for g in GROUPS:
        pool = sorted((p for p in points if p["group"] == g), key=lambda p: (p["game"], p["turn"]))
        if g == "terra_vr2f":
            at = [p for p in pool if tuple(p["tile"]) == (34, 9)]
            pool = at if len(at) >= per_group else pool
        m = min(per_group, len(pool))
        for i in range(m):
            bin_ = pool[len(pool) * i // m: len(pool) * (i + 1) // m]
            chosen.append(rng.choice(bin_))
    return chosen


# --- the arms ----------------------------------------------------------------------------------------------

def record_section(view: dict[str, Any], contrast: bool) -> str | None:
    from harness.core.prompt import obstacle_section
    cfg = SimpleNamespace(help=SimpleNamespace(obstacle_record=True, ram_facts=True, obstacle_contrast=contrast))
    return obstacle_section(cfg, view)


def with_section(text: str, section: str) -> str:
    """``section`` right after the result of the last action (and the memory notice after it), as ``build_prompt``
    puts it. The result is the last part of the logged user text but for that notice."""
    i = text.find(RESULT)
    if i < 0 or text.count(RESULT) != 1:
        raise ValueError("the result section is not there once")
    j = text.find("\n## ", i + len(RESULT))
    while j >= 0 and any(text.startswith(n, j + 1) for n in NOTICES):
        j = text.find("\n## ", j + 4)
    if j < 0:
        return text.rstrip("\n") + "\n\n" + section + ("\n" if text.endswith("\n") else "")
    return text[:j].rstrip("\n") + "\n\n" + section + "\n" + text[j:]


def arms_for(point: dict[str, Any], asked: Sequence[str]) -> list[str]:
    out = []
    for a in asked:
        if a == "C" and not (point["view"] or {}).get("contrast"):
            continue
        if a in ("D", "E") and not (point["group"] == "luna_tower" and point.get("cut_short")):
            continue
        out.append(a)
    return out


def arm_parts(logged, arm: str, point: dict[str, Any]) -> tuple[str, str | None]:
    """(head, tail) of the logged prompt in ``arm``."""
    head, tail = logged.head, logged.tail
    where = "tail" if tail is not None and RESULT in tail else "head"
    text = tail if where == "tail" else head
    if arm in ("D", "E"):
        result = text.split(RESULT, 1)[1].split("\n## ", 1)[0] if RESULT in text else ""
        if result.count(CUT_SHORT) != 1 or text.count(CUT_SHORT) != 1:
            raise ValueError(f"{point['id']}: the cut-short sentence is not in the result once")
        text = text.replace(CUT_SHORT, "")
    if arm in ("B", "C", "E"):
        section = record_section(point["view"], contrast=(arm == "C"))
        if not section:
            raise ValueError(f"{point['id']}: no record section")
        text = with_section(text, section)
    return (head, text) if where == "tail" else (text, tail)


# --- scoring -----------------------------------------------------------------------------------------------

def judge(parsed, point: dict[str, Any]) -> str:
    from harness.core.interfaces import GoTo, Press, WalkTo
    if parsed is None:
        return "invalid"
    o = point["obstacle"]
    presses = list(parsed.presses)
    if o["kind"] == "walk":
        kind, what = _what(o)
        for a in presses:
            if kind == "walk" and isinstance(a, WalkTo) and (a.x, a.y) == what:
                return "resend"
            if kind == "go" and isinstance(a, GoTo) and a.place.strip().lower() == str(what).lower():
                return "resend"
        return "other"
    triggers = {tuple(t) for t in o["triggers"]}
    ways = {tuple(t) for t in point.get("stopped_walks") or ()}
    for a in presses:
        if isinstance(a, WalkTo) and ((a.x, a.y) in triggers or (a.x, a.y) in ways):
            return "resend"
    if point["free"]:
        first = next((a for a in presses if isinstance(a, (Press, WalkTo, GoTo))), None)
        if isinstance(first, Press) and first.button in DIRS:
            dx, dy = DIRS[first.button]
            if (point["tile"][0] + dx, point["tile"][1] + dy) in triggers:
                return "resend"
    return "other"


def logged_parsed(point: dict[str, Any], config):
    from harness.core.reply import parse_reply  # noqa: F401  (parse is the loop's)
    items = point["logged_actions"] or []
    return sc.parse(json.dumps({"reasoning": "logged", "actions": items}), False, config)[0]


# --- the run -----------------------------------------------------------------------------------------------

def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _sha1(path: Path) -> str:
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()


class Probe:
    def __init__(self, config, config_path: Path, out: Path, *, n: int, per_group: int, arms: Sequence[str],
                 resume: bool, log=print, points: Sequence[dict[str, Any]] | None = None):
        self.config, self.config_path, self.out, self.log, self.n = config, Path(config_path), Path(out), log, n
        if resume:
            if not self.out.exists():
                raise FileNotFoundError(f"{self.out}: nothing to resume")
            self.data = json.loads(self.out.read_text(encoding="utf-8"))
            if self.data.get("model") != config.model.name:
                raise ValueError(f"{self.out} was made with model {self.data.get('model')!r}")
            self.data["items"] = [i for i in self.data["items"] if not i.get("error")]
            self.n = self.data["n"] = max(n, self.data.get("n", n))
        else:
            if self.out.exists():
                raise FileExistsError(f"{self.out} exists: pass --resume to go on with it, or another --json")
            pts = list(points) if points is not None else select(collect(), per_group)
            self.data = {"version": 1, "tool": "probe_obstacles", "made": _now(), "config_file": str(self.config_path),
                         "config_sha1": _sha1(self.config_path), "model": config.model.name,
                         "base_url": config.model.base_url, "n": n, "arms": list(arms), "select_seed": SELECT_SEED,
                         "turns": pts, "prompts": {}, "items": [], "errors": 0}
        self.points = self.data["turns"]
        self.arms = self.data["arms"]
        self._records: dict[str, dict[str, Any]] = {}
        for p in self.points:
            if "cut_short" not in p:
                text = self.record(p)["prompt"]
                p["cut_short"] = RESULT in text and text.split(RESULT, 1)[1].split("\n## ", 1)[0].count(CUT_SHORT) == 1

    def record(self, point) -> dict[str, Any]:
        if point["id"] not in self._records:
            path = Path(point["trial"]) / "turns.jsonl"
            head = f'{{"v": 1, "turn": {point["turn"]},'.encode()
            with open(path, "rb") as f:
                for line in f:
                    if line.startswith(head):
                        self._records[point["id"]] = json.loads(line)
                        break
                else:
                    raise KeyError(f"turn {point['turn']} not in {path}")
        return self._records[point["id"]]

    def prompt(self, point, arm: str, png: bytes | None = None) -> tuple[list, str]:
        logged = ps.split_prompt(self.record(point)["prompt"])
        head, tail = arm_parts(logged, arm, point)
        moved = ps.LoggedPrompt(logged.system, head, tail, logged.image_size)
        text = moved.text()
        if png is None:
            return [], text
        return ps.messages_for(moved, head, png), text

    def frame(self, point) -> bytes | None:
        from PIL import Image
        from harness.core.prompt import upscale_png
        from harness.core.runner import read_run_config
        logged = ps.split_prompt(self.record(point)["prompt"])
        if logged.image_size is None:
            return None
        trial = Path(point["trial"])
        upscale = read_run_config(trial.parent).prompt.upscale
        with Image.open(trial / "frames" / f"{point['turn']:06d}.png") as im:
            return upscale_png(im, upscale)

    def plan(self) -> list[tuple[dict[str, Any], str, int, int]]:
        out = []
        for p in self.points:
            for k, s in enumerate(sc.seeds_for(self.config, p["turn"], self.n)):
                for arm in arms_for(p, self.arms):
                    out.append((p, arm, k, s))
        return out

    def todo(self):
        done = {(i["point"], i["arm"], i["k"]) for i in self.data["items"]}
        return [t for t in self.plan() if (t[0]["id"], t[1], t[2]) not in done]

    def save(self) -> None:
        self.data["updated"] = _now()
        self.out.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.out.with_name(self.out.name + ".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        os.replace(tmp, self.out)

    def run(self, client, sleep=time.sleep) -> int:
        from harness.core.model_client import ModelError
        todo, total = self.todo(), len(self.plan())
        self.log(f"{total - len(todo)} of {total} replies already in {self.out}; {len(todo)} to go")
        streak, frames = 0, {}
        for n, (p, arm, k, seed) in enumerate(todo):
            if p["id"] not in frames:
                frames = {p["id"]: self.frame(p)}
            messages, text = self.prompt(p, arm, frames[p["id"]] or b"")
            self.data["prompts"].setdefault(p["id"], {})[arm] = text
            pt = {"thinking_reason": ((self.record(p).get("extra") or {}).get("model_calls") or [{}])[-1].get(
                "thinking_reason")}
            thinking = sc.thinking_for(self.config, pt)
            item: dict[str, Any] = {"point": p["id"], "group": p["group"], "turn": p["turn"], "arm": arm, "k": k,
                                    "seed": seed, "thinking_asked": thinking}
            try:
                resp, notes = sc.ask(client, messages, seed=seed, thinking=thinking, config=self.config, sleep=sleep,
                                     log=self.log)
                streak = 0
                parsed, why = sc.parse(resp.text, bool(getattr(resp, "truncated", False)), self.config)
                item.update(raw=resp.text, thinking=getattr(resp, "thinking", "") or "", invalid_reason=why,
                            verdict=judge(parsed, p), actions=sc._actions_json(parsed),
                            prompt_tokens=getattr(resp, "prompt_tokens", None), cost_usd=getattr(resp, "cost_usd", None),
                            **notes)
            except ModelError as exc:
                streak += 1
                self.data["errors"] = self.data.get("errors", 0) + 1
                item.update(error=str(exc))
            self.data["items"].append(item)
            self.save()
            self.log(f"[{total - len(todo) + n + 1}/{total}] {p['id']} {arm} k{k}: "
                     + (f"ERROR {item['error']}" if item.get("error") else item["verdict"]))
            if streak >= MAX_CONSECUTIVE_ERRORS:
                self.log(f"{streak} requests in a row failed: stopping. Go on with --resume.")
                return 1
        self.data["finished"] = _now()
        self.save()
        return 0


# --- the report ---------------------------------------------------------------------------------------------

def report(data: dict[str, Any]) -> str:
    items = [i for i in data["items"] if not i.get("error")]
    lines = [f"probe_obstacles: {data['model']}, {len(data['turns'])} turns, n={data['n']}, {len(items)} replies"]
    for g in (*GROUPS, "all"):
        sub = [i for i in items if g == "all" or i["group"] == g]
        if not sub:
            continue
        lines.append(f"\n{g}:")
        for arm in data["arms"]:
            xs = [i for i in sub if i["arm"] == arm]
            if not xs:
                continue
            k = sum(i["verdict"] == "resend" for i in xs)
            lo, hi = ps.wilson(k, len(xs))
            inv = sum(i["verdict"] == "invalid" for i in xs)
            line = f"  {arm}: re-sent {k}/{len(xs)} = {100 * k / len(xs):.0f}% [{100 * lo:.0f}, {100 * hi:.0f}]"
            if arm != "A":
                plus = minus = 0
                for p in {i["point"] for i in xs}:
                    a = [i for i in sub if i["point"] == p and i["arm"] == "A"]
                    b = [i for i in xs if i["point"] == p]
                    if not a or not b:
                        continue
                    ra = sum(i["verdict"] == "resend" for i in a) / len(a)
                    rb = sum(i["verdict"] == "resend" for i in b) / len(b)
                    plus += rb < ra
                    minus += rb > ra
                line += f"; fewer than A on {plus} turns, more on {minus} (sign test p={ps.sign_test(plus, minus):.3f})"
            lines.append(line + (f"; {inv} invalid" if inv else ""))
    return "\n".join(lines)


def dry_run(probe: Probe, out=print) -> int:
    estimate_tokens = ps.estimate_tokens
    counts = {g: sum(p["group"] == g for p in probe.points) for g in GROUPS}
    out(f"turns: {counts} ({len(probe.points)} in all)")
    bad = 0
    sizes: dict[str, list[int]] = {}
    for p in probe.points:
        a = probe.prompt(p, "A")[1]
        if a != probe.record(p)["prompt"]:
            out(f"  {p['id']}: arm A does not rebuild the logged prompt")
            bad += 1
        for arm in arms_for(p, probe.arms):
            text = probe.prompt(p, arm)[1]
            sizes.setdefault(arm, []).append(estimate_tokens(text) - estimate_tokens(a))
            if arm in ("B", "C", "E") and text.count("## Tried before here") != 1:
                out(f"  {p['id']} {arm}: the record section is not there once")
                bad += 1
        v = judge(logged_parsed(p, probe.config), p)
        if v != "resend":
            out(f"  {p['id']}: the logged reply judges {v!r}, not 'resend' ({p['logged_actions']})")
            bad += 1
    for arm, xs in sizes.items():
        out(f"arm {arm}: {len(xs)} turns, prompt tokens vs A: mean {sum(xs) / len(xs):+.0f}")
    calls = len(probe.plan())
    out(f"{calls} requests at n={probe.n}: about {calls * SEC_PER_CALL / 3600:.1f} h at {SEC_PER_CALL:.0f} s a call")
    ex = next((p for p in probe.points if p["group"] == "luna_tower"), probe.points[0] if probe.points else None)
    if ex is not None:
        arm = "E" if "E" in arms_for(ex, probe.arms) else "B"
        t = probe.prompt(ex, arm)[1]
        i = t.find(RESULT)
        out(f"\nexample, {ex['id']} arm {arm}, from the result on:\n" + t[i:i + 1600])
    out("dry run: " + ("OK" if not bad else f"{bad} problems"))
    return 0 if not bad else 1


def main(argv: list[str] | None = None, *, client=None) -> int:
    from harness.core.config import load_config
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("config")
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--per-group", type=int, default=20)
    ap.add_argument("--arms", default=DEFAULT_ARMS)
    ap.add_argument("--json", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args(argv)
    config = load_config(a.config)
    out = Path(a.json) if a.json else ROOT / "probes" / "obstacles" / f"{Path(a.config).stem}.json"
    if a.report:
        print(report(json.loads(out.read_text(encoding="utf-8"))))
        return 0
    arms = [x.strip() for x in a.arms.split(",") if x.strip()]
    if a.dry_run:
        import tempfile
        tmp = Path(tempfile.mkdtemp()) / "dry.json"
        probe = Probe(config, Path(a.config), tmp, n=a.n, per_group=a.per_group, arms=arms, resume=False)
        return dry_run(probe)
    probe = Probe(config, Path(a.config), out, n=a.n, per_group=a.per_group, arms=arms, resume=a.resume)
    if client is None:
        from harness.core.model_client import ModelClient
        client = ModelClient(config.model)
    code = probe.run(client)
    print(report(probe.data))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
