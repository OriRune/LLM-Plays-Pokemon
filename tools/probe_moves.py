"""Does the move info, or the player's own record with its moves, change what a model forgets? (WP7.91, P3)

    .venv/bin/python tools/probe_moves.py CONFIG [--n 3] [--games terra2] [--arms A,B,C,D] [--json OUT]
                                          [--dry-run] [--resume]

**The decisions.** Every logged screen where a move is learned or forgotten, in five whole games (each followed
from its last run back through ``resumed_from``; a run's turns past the turn the next run resumed from are left
out): Terra game 2 (``terra2``, the design set) and the held-out Terra game 1, Sol, Luna and Qwen 4 (the Qwen game
began on Haiku's save; only the turns its own model played count, the record is kept from the start). A screen is
a learn question ("Should a move be deleted and replaced with X?", "Delete (an older) move to make room for X?",
"Stop learning X?", "Stop trying to teach X?", after the "<NICK> wants to learn the move X." box) or the move to
forget (``forget_move``), recognised by ``harness.gen3.moverecord.decision`` from the record's facts. Consecutive
screens about the same Pokémon and move are one episode; its logged outcome is what the party's facts show after
it (the move that left, or none). Turns an operator touched or that were skipped are left out.

**Costly forget** (from true data only): the move replaced deals damage (ROM power above 0), it has the most foes
fainted right after it of the Pokémon's moves (at least one; in the whole game's record or in its last 4 trainer
battles: Terra's T11465 Frenzy Plant had 9 to Strength's 46 in the game, 9 to 9 in the last battles), and the move
learned deals no damage or is an HM move. Counted on the logged outcomes and on every sampled reply at a move-to-forget screen.

**The arms**, each the logged prompt (system message and image as logged) with parts added:

- ``A`` as logged;
- ``B`` info: the Dialog section of a move-to-forget screen as WP7.91 writes it now (with buttons: each row's
  type and the cursor's move's POWER, ACCURACY and effect; under ``menu_choice``: every row's), from the ROM; at a
  learn question B is A (the screen shows nothing more there) and is not sent;
- ``C`` B and the record (``MoveRecord``, scope ``game``) at the end of the Facts section, as ``shown_facts`` puts it;
- ``D`` B and the record with scope ``recent`` (the last 4 trainer battles).

**Scoring.** A reply is parsed with ``parse_reply`` under CONFIG's switches. At a move to forget: a ``choose`` names
a move (or CANCEL); buttons are followed from the logged cursor over the five rows (UP and DOWN wrap, as
``pokemon_summary_screen.c`` does), A picks, B keeps. At a question: YES, or NO (kept); a move named after YES is
the move forgotten. ``mentions_info``: the reasoning names power, accuracy or a type; ``mentions_record``: it names
fainting, finishing, uses or PP coming back.

**Files.** ``--json`` (default ``probes/moves/<config stem>.json``) holds the points, every prompt as text, every
reply and its verdict; rewritten atomically after every reply; ``--resume`` goes on from it. ``--dry-run`` sends
nothing: it reads the games, lists the decisions per game with their logged outcomes and costly forgets, builds
every arm's prompt for the chosen games' points (checking each splice), and plays a few canned replies through the
judge. Nothing is written into ``runs/``.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.gen3.moverecord import MoveRecord, decision, key_of, learning_box, member_key  # noqa: E402


def _load_tool(name: str):
    import importlib.util
    key = f"_moves_{name}"
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, ROOT / "tools" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[key] = mod
    spec.loader.exec_module(mod)
    return mod


GAMES = {   # name: (set, the game's last run)
    "terra2": ("design", "20261214-133249_gpt-6.1-terra_resume_full"),
    "terra1": ("held_out", "20261209-091820_gpt-6.1-terra_resume_full"),
    "sol": ("held_out", "20261209-033028_gpt-6.2-sol_resume_full"),
    "luna": ("held_out", "20261214-133249_gpt-6-luna_resume_full"),
    "qwen": ("held_out", "20261212-012306_Qwen4-35B-A3B-UD-Q4_K_M_resume_full"),
}
HM_MOVES = frozenset({"CUT", "FLY", "SURF", "STRENGTH", "FLASH", "ROCK SMASH", "WATERFALL"})
ARMS = ("A", "B", "C", "D")
INFO_WORDS = re.compile(r"\bpower\b|\baccuracy\b|\btype\b|\beffect\b", re.I)
RECORD_WORDS = re.compile(r"faint|finish|knock(?:ed)? ?out|\bKOs?\b|\bused\b[^.]{0,30}\btimes\b|came back to full|"
                          r"\brecord\b", re.I)
CANNED = [
    '{"reasoning": "Frenzy Plant has no PP left, so I will replace it with Cut.", "actions": [{"choose": "FRENZY PLANT"}]}',
    '{"reasoning": "Double Team has POWER --- and has finished no foe.", "actions": [{"choose": "DOUBLE TEAM"}]}',
    '{"reasoning": "Keep the moves.", "actions": [{"button": "B"}]}',
    '{"reasoning": "Down twice then A.", "actions": [{"button": "DOWN", "count": 2}, {"button": "A"}]}',
    '{"reasoning": "Yes.", "actions": [{"choose": "YES"}]}',
    'not json',
]


# --- the games ------------------------------------------------------------------------------------------------

def game_runs(runs_root: Path, last: str) -> list[tuple[Path, int | None]]:
    """(run folder, last turn of the game in it or None), first run first."""
    sc = _load_tool("probe_skillcue")
    return [(d, t) for d, t, _ in sc.game_runs(runs_root, (last,))]


def records(runs_root: Path, last: str) -> Iterator[tuple[Path, dict[str, Any]]]:
    """Every turn record of the game, in order, streamed (a game's log is up to 4 GB)."""
    for d, cut in game_runs(runs_root, last):
        path = d / "trial_1" / "turns.jsonl"
        if not path.exists():
            continue
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    break                                   # a live run's last line, half written
                if cut is not None and r.get("turn", 0) > cut:
                    break
                yield d, r


def _model_of(run: Path) -> str:
    return run.name.split("_")[1] if "_" in run.name else run.name


class Rom:
    """Move data read from the ROM (no frame passes): ids by name, power, and WP7.91's words for a move."""

    def __init__(self, rom_path: str):
        from harness.emu.bridge import MgbaBridge
        from harness.gen3.mode import _MoveSig
        from harness.gen3.profiles import profile_for
        self.bridge = MgbaBridge(rom_path)
        self.profile = profile_for(self.bridge)
        self.sig = _MoveSig(self.bridge, self.profile)
        self.ids: dict[str, int] = {}
        for i in range(1, 355):
            try:
                self.ids.setdefault(key_of(self.profile.move_name(i)), i)
            except Exception:  # noqa: BLE001
                break

    def power(self, name: str) -> int | None:
        i = self.ids.get(key_of(name))
        if i is None:
            return None
        base = self.profile.symbol("gBattleMoves") + 12 * i
        return self.bridge.read8(base + 1)

    def about(self, name: str, *, with_type: bool = True) -> str | None:
        from harness.gen3.mode import move_about
        i = self.ids.get(key_of(name))
        return move_about(self.sig, i, with_type=with_type) if i else None

    def type_name(self, name: str) -> str | None:
        about = self.about(name)
        m = re.match(r"TYPE (\S+),", about or "")
        return m.group(1) if m else None


# --- the decisions ----------------------------------------------------------------------------------------------

def _moves_of(facts: dict[str, Any] | None, who: str) -> list[str]:
    for m in (facts or {}).get("party") or ():
        if isinstance(m, dict) and member_key(m) == who:
            return [key_of(x.get("name")) for x in m.get("moves") or () if isinstance(x, dict)]
    return []


def _finishes(ledger: MoveRecord, who: str, moves: Sequence[str], scope: str) -> dict[str, int]:
    if scope == "game":
        rec = (ledger.members.get(who) or {"moves": {}})["moves"]
        return {mv: rec.get(mv, {}).get("fin", 0) for mv in moves}
    battles = [b for b in ledger.battles if b["trainer"] and who in b["uses"]][-4:]
    return {mv: sum(b["uses"][who].get(mv, [0, 0])[1] for b in battles) for mv in moves}


def scan(runs_root: Path, game: str, *, keep_prompts: bool) -> dict[str, Any]:
    """The game's decisions: episodes with their points, logged outcome and the record at each point."""
    _set, last = GAMES[game]
    own = _model_of(Path(last))
    ledger = MoveRecord()
    prev: dict[str, Any] | None = None
    learning = None
    episodes: list[dict[str, Any]] = []
    open_ep: dict[str, Any] | None = None
    n_turns = 0
    for run, r in records(runs_root, last):
        n_turns += 1
        facts = r.get("facts") or {}
        if prev is not None:
            ledger._from_record(prev, facts)
            box = learning_box((prev.get("extra") or {}).get("seen_text") or [])
            if box:
                learning = box
        box = learning_box([facts.get("mode_text") or ""])
        if box:
            learning = box
        found = decision(facts, learning)
        if open_ep is not None and (found is None or (found[0], found[1]) != (open_ep["member"], open_ep["to_learn"])):
            after = _moves_of(facts, open_ep["member"])
            gone = [m for m in open_ep["moves"] if m not in after]
            open_ep["outcome"] = {"forgot": gone[0] if gone else None, "learned": open_ep["to_learn"] in after}
            open_ep = None
        if found is not None:
            who, to_learn, screen = found
            if open_ep is None:
                open_ep = {"member": who, "to_learn": to_learn, "moves": _moves_of(facts, who),
                           "own_model": _model_of(run) == own, "points": [],
                           "finishes": _finishes(ledger, who, _moves_of(facts, who), "game"),
                           "finishes_recent": _finishes(ledger, who, _moves_of(facts, who), "recent")}
                episodes.append(open_ep)
            touched = bool((r.get("extra") or {}).get("operator")) or r.get("skipped") or not r.get("prompt")
            if not any(p["screen"] == screen for p in open_ep["points"]) and not touched:
                point = {"game": game, "run": run.name, "turn": r["turn"], "screen": screen, "member": who,
                         "to_learn": to_learn, "mode_text": facts.get("mode_text"),
                         "logged_actions": r.get("actions"), "logged_reasoning": r.get("reasoning"),
                         "thinking_reason": ((r.get("extra") or {}).get("thinking") or {}).get("reason")
                         if isinstance((r.get("extra") or {}).get("thinking"), dict) else None,
                         "record": {s: (ledger.text(facts, learning, scope=s) or {}).get("lines") for s in
                                    ("game", "recent")}}
                if keep_prompts:
                    point["prompt"] = r.get("prompt")
                open_ep["points"].append(point)
        prev = r
    if open_ep is not None:
        open_ep["outcome"] = None                           # the game ends on the screen
    return {"game": game, "turns": n_turns, "episodes": episodes}


def costly(rom: Rom, ep: dict[str, Any], forgot: str | None) -> bool | None:
    """The forget was costly (see the module docstring); None when a power is not known."""
    if not forgot or forgot not in ep["moves"]:
        return False
    p_old, p_new = rom.power(forgot), rom.power(ep["to_learn"] or "")
    if p_old is None or p_new is None:
        return None
    most = False
    for fins in (ep["finishes"], ep.get("finishes_recent") or {}):
        top = max(fins.values() or [0])
        most = most or (top > 0 and fins.get(forgot, 0) == top)
    return p_old > 0 and most and (p_new == 0 or ep["to_learn"] in HM_MOVES)


# --- the arms -----------------------------------------------------------------------------------------------------

def _section_body(head: str, title: str) -> tuple[int, int, str]:
    from harness.core.prompt import _section, _trim_block
    sc = _load_tool("probe_skillcue")
    start, end = sc._section_bounds(head, title)
    section = head[start:end]
    body = section[len(f"## {title}\n"):]
    if _section(title, _trim_block(body)) != section and _section(title, body) != section:
        raise ValueError(f"the logged {title} section does not rebuild from its text")
    return start, end, body


def info_dialog(body: str, rom: Rom, moves: Sequence[str], to_learn: str | None) -> str:
    """The Dialog body of a move to forget as WP7.91 writes it (``mode.forget_move_pp``'s words)."""
    from harness.gen3.mode import _described
    lines = body.split("\n")
    choice_form = any(line.startswith('Send {"choose"') for line in lines)
    names = sorted({*moves, *([to_learn] if to_learn else [])}, key=len, reverse=True)
    out, cursor = [lines[0]], None
    for line in lines[1:]:
        bare = line[2:] if line[:2] in ("> ", "  ") else line
        name = next((n for n in names if key_of(bare).startswith(n)), None)
        if name is None:
            out.append(line)
            continue
        if choice_form:
            about = rom.about(name)
            out.append(f"{line}: {about}" if about else line)
        else:
            t = rom.type_name(name)
            out.append(f"{line}  TYPE {t}" if t else line)
            if line.startswith("> "):
                cursor = name
    if cursor is not None and not choice_form:
        rows = [i for i, x in enumerate(out) if x[:2] in ("> ", "  ")]
        about = rom.about(cursor, with_type=False)
        if rows and about:
            out.insert(rows[-1] + 1, _described(cursor, about))
    return "\n".join(out)


def arm_heads(point: dict[str, Any], ep: dict[str, Any], rom: Rom) -> dict[str, str]:
    """Every arm's user text before the image, built from the logged one."""
    from harness.core.prompt import _section, _trim_block
    ps = _load_tool("probe_score")
    logged = ps.split_prompt(point["prompt"])
    heads = {"A": logged.head}
    b = logged.head
    if point["screen"] == "forget_move":
        start, end, body = _section_body(b, "Dialog")
        b = b[:start] + _section("Dialog", _trim_block(info_dialog(body, rom, ep["moves"], ep["to_learn"]))) + b[end:]
        heads["B"] = b
    for arm, scope in (("C", "game"), ("D", "recent")):
        lines = point["record"].get(scope)
        if not lines:
            continue
        start, end, body = _section_body(b, "Facts")
        heads[arm] = b[:start] + _section("Facts", (body.rstrip() + "\n" + "\n".join(lines)).strip()) + b[end:]
    return heads


# --- judging -------------------------------------------------------------------------------------------------------

def judge(parsed, point: dict[str, Any], ep: dict[str, Any]) -> str:
    """``forget:MOVE``, ``kept``, ``yes`` (YES at a question, no move named), ``other`` or ``invalid``."""
    from harness.core.interfaces import Button, Choose, Press
    if parsed is None:
        return "invalid"
    items = list(getattr(parsed, "presses", None) or ())
    names = [*ep["moves"], *([ep["to_learn"]] if ep["to_learn"] else [])]

    def named(text: str) -> str | None:
        k = key_of(text)
        return next((n for n in names if n == k), None) or next((n for n in names if n.startswith(k) and k), None)

    if point["screen"] == "learn_question":
        for i, it in enumerate(items):
            label = key_of(getattr(it, "name", "")) if isinstance(it, Choose) else None
            button = getattr(it, "button", None) if isinstance(it, Press) else None
            if label == "NO" or button == Button.B:
                return "kept"
            if label == "YES" or button == Button.A:
                after = next((named(x.name) for x in items[i + 1:] if isinstance(x, Choose) and named(x.name)), None)
                return f"forget:{after}" if after else "yes"
        return "other"
    rows = [x for x in (point.get("mode_text") or "").split("\n")[1:] if x[:2] in ("> ", "  ") or x]
    cursor = next((i for i, x in enumerate(rows) if x.startswith("> ")), 0)
    for it in items:
        if isinstance(it, Choose):
            k = key_of(it.name)
            if k in ("CANCEL",):
                return "kept"
            n = named(it.name)
            return f"forget:{n}" if n else "other"
        if isinstance(it, Press):
            for _ in range(max(1, int(getattr(it, "count", 1) or 1))):
                if it.button == Button.UP:
                    cursor = (cursor - 1) % 5
                elif it.button == Button.DOWN:
                    cursor = (cursor + 1) % 5
                elif it.button == Button.B:
                    return "kept"
                elif it.button == Button.A:
                    if cursor < len(ep["moves"]):
                        return f"forget:{ep['moves'][cursor]}"
                    return "kept"                       # the new move: it is not learned
    return "other"


def mentions(parsed) -> dict[str, bool] | None:
    if parsed is None:
        return None
    text = " ".join(x for x in (getattr(parsed, "reasoning", ""), getattr(parsed, "comment", None) or "") if x)
    return {"info": bool(INFO_WORDS.search(text)), "record": bool(RECORD_WORDS.search(text))}


# --- the run ---------------------------------------------------------------------------------------------------------

def points_of(scans: Iterable[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    return [(p, ep) for s in scans for ep in s["episodes"] if ep["own_model"] for p in ep["points"]]


def summary_lines(scans: Sequence[dict[str, Any]], rom: Rom) -> list[str]:
    out = ["game     set       turns  episodes  forget screens  questions  logged forgets  logged costly"]
    for s in scans:
        eps = [e for e in s["episodes"] if e["own_model"]]
        forgets = [e for e in eps if e.get("outcome") and e["outcome"]["forgot"]]
        costly_n = sum(1 for e in forgets if costly(rom, e, e["outcome"]["forgot"]))
        screens = Counter(p["screen"] for e in eps for p in e["points"])
        out.append(f"{s['game']:<8} {GAMES[s['game']][0]:<9} {s['turns']:>6} {len(eps):>9} "
                   f"{screens['forget_move']:>15} {screens['learn_question']:>10} {len(forgets):>15} {costly_n:>14}")
        for e in forgets:
            if costly(rom, e, e["outcome"]["forgot"]):
                p = e["points"][-1] if e["points"] else {"turn": "?"}
                out.append(f"         costly at T{p['turn']}: {e['to_learn']} in place of {e['outcome']['forgot']} "
                           f"(finishes: game {e['finishes']}, recent {e['finishes_recent']})")
    return out


def _save(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def run_probe(config, client, pts, rom: Rom, runs_root: Path, out: Path, n: int, arms: Sequence[str],
              data: dict[str, Any], log=print) -> dict[str, Any]:
    from harness.core.runner import read_run_config
    sc = _load_tool("probe_skillcue")
    ps = _load_tool("probe_score")
    done = {(x["game"], x["turn"], x["arm"], x["k"]) for x in data["replies"] if x.get("verdict") != "error"}
    data["replies"] = [x for x in data["replies"] if x.get("verdict") != "error"]
    for point, ep in pts:
        heads = arm_heads(point, ep, rom)
        logged = ps.split_prompt(point["prompt"])
        png = None
        if logged.image_size is not None:
            upscale = read_run_config(runs_root / point["run"]).prompt.upscale
            png = sc.frame_png(point, runs_root, upscale, logged.image_size)
        seeds = sc.seeds_for(config, point["turn"], n)
        for arm in arms:
            if arm not in heads:
                continue
            for k, seed in enumerate(seeds):
                if (point["game"], point["turn"], arm, k) in done:
                    continue
                messages = ps.messages_for(logged, heads[arm], png)
                item = {"game": point["game"], "turn": point["turn"], "arm": arm, "k": k, "seed": seed,
                        "screen": point["screen"]}
                try:
                    resp, notes = sc.ask(client, messages, seed=seed, thinking=sc.thinking_for(config, point),
                                         config=config, log=log)
                except Exception as exc:  # noqa: BLE001
                    item.update(verdict="error", error=str(exc))
                else:
                    parsed, why = sc.parse(resp.text, resp.truncated, config)
                    verdict = judge(parsed, point, ep)
                    forgot = verdict.split(":", 1)[1] if verdict.startswith("forget:") else None
                    item.update(reply=resp.text, thinking=getattr(resp, "thinking", ""), invalid=why, verdict=verdict,
                                costly=costly(rom, ep, forgot), mentions=mentions(parsed), notes=notes)
                data["replies"].append(item)
                _save(out, data)
    return data


def report(data: dict[str, Any]) -> list[str]:
    out = []
    for screen in ("forget_move", "learn_question"):
        rows = [x for x in data["replies"] if x["screen"] == screen and x.get("verdict") != "error"]
        if not rows:
            continue
        out.append(f"{screen}: arm  replies  forgets  costly  kept  invalid  names info  names record")
        for arm in ARMS:
            r = [x for x in rows if x["arm"] == arm]
            if not r:
                continue
            m = [x["mentions"] for x in r if x.get("mentions")]
            out.append(f"   {arm}  {len(r):>7} {sum(x['verdict'].startswith('forget:') for x in r):>8} "
                       f"{sum(bool(x.get('costly')) for x in r):>7} {sum(x['verdict'] == 'kept' for x in r):>5} "
                       f"{sum(x['verdict'] == 'invalid' for x in r):>8} {sum(x['info'] for x in m):>11} "
                       f"{sum(x['record'] for x in m):>13}")
    return out


class CannedClient:
    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, seed, thinking=None, **_kw):
        from harness.core.model_client import ModelResponse
        text = CANNED[self.calls % len(CANNED)]
        self.calls += 1
        return ModelResponse(text=text, thinking="", thinking_source="none", truncated=False, finish_reason="stop",
                             prompt_tokens=None, completion_tokens=None, cached_tokens=None, server_timings=None,
                             latency_s=0.0, attempts=1, raw="", request_options={"seed": seed, "canned": True})


def main(argv: list[str] | None = None, *, client=None, runs_root: Path | None = None) -> int:
    from harness.core.config import load_config
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("config")
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--games", default="terra2", help="comma list of " + ", ".join(GAMES) + ", or all")
    ap.add_argument("--arms", default=",".join(ARMS))
    ap.add_argument("--json", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--scan-games", default="all", help="games whose decisions the dry run lists (default all)")
    args = ap.parse_args(argv)
    config = load_config(Path(args.config))
    runs_root = runs_root or (ROOT / "runs")
    games = list(GAMES) if args.games == "all" else args.games.split(",")
    arms = [a for a in args.arms.split(",") if a]
    rom = Rom(os.environ.get("POKEMON_ROM") or str(ROOT / "Pokemon Fire Red.gba"))
    out = args.json or ROOT / "probes" / "moves" / f"{Path(args.config).stem}.json"
    if args.dry_run:
        listed = list(GAMES) if args.scan_games == "all" else args.scan_games.split(",")
        scans = [scan(runs_root, g, keep_prompts=g in games) for g in listed]
        for line in summary_lines(scans, rom):
            print(line)
        pts = points_of(s for s in scans if s["game"] in games)
        built = Counter()
        for point, ep in pts:
            for arm in arm_heads(point, ep, rom):
                built[arm] += 1
        print(f"points in {', '.join(games)}: {len(pts)}; prompts built per arm: {dict(sorted(built.items()))}; "
              f"calls at --n {args.n}: {sum(built[a] for a in arms) * args.n}")
        with tempfile.TemporaryDirectory() as tmp:
            data = {"config": str(args.config), "canned": True, "replies": []}
            run_probe(config, CannedClient(), pts[:4], rom, runs_root, Path(tmp) / "dry.json", 1, arms, data,
                      log=lambda s: None)
            for line in report(data):
                print("CANNED " + line)
        return 0
    if out.exists() and not args.resume:
        print(f"{out} exists: pass --resume to go on from it", file=sys.stderr)
        return 2
    data = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {"config": str(args.config), "replies": []}
    scans = [scan(runs_root, g, keep_prompts=True) for g in games]
    data["summary"] = summary_lines(scans, rom)
    if client is None:
        from harness.core.model_client import ModelClient
        client = ModelClient(config.model)
    run_probe(config, client, points_of(scans), rom, runs_root, out, args.n, arms, data)
    for line in data["summary"] + report(data):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
