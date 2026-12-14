"""The goal-menu probe (WP8.27): at a stall, offer the model a closed choice of its next goal, on saved games.

    .venv/bin/python tools/probe_goal_menu.py CONFIG.toml [--saves e7,e2,...] [--n 5] [--json OUT]
        [--dry-run] [--resume] [--goal N]

The user's decision of Dec 4, 2026: at a stall the harness may offer the model a closed choice of its next
goal; the model picks; the candidates come only from texts the turn's prompt already holds, so the harness
never tells the model anything it has not discovered. This tool measures whether a model takes such a menu,
before any loop change.

For each save (``SAVES``; ``--saves`` picks some): the checkpoint is loaded with its memory as
``tools/probe_ladder.py`` loads it, and the prompt of the next turn is rebuilt as the loop builds it on a turn
where the area notice fires (the notice, the untried list after it, the goal notes, the exploration target),
with an empty history (a probe has no turns of its own). The stalled goal is the oldest goal (``--goal N`` or
the save's own pick in ``SAVES``). The menu is

    (a) keep it; then up to ``prompt.menu_candidates`` (3) goal sentences, each made from one text of that prompt:
        the exploration target line ("Go to (17,2) in Pallet Town: ground you have not walked"),
        the asked line ('Do what you were asked in Viridian City - Mart: "..."'),
        an item of the untried list (a way out not used, a person, a thing, a sign, a side not seen),
        or an "Elsewhere" place of it ("Go to Route 22: the north not seen");
    then "write your own" with a short text.

The goal's own text is option (a). Every candidate keeps the exact string of the prompt it was made from
(``Candidate.source``), and one whose source is not in the prompt is dropped, so the rule holds by
construction. Candidates are de-duplicated against the goals, side goals and pinned goals and against each
other (``memory.is_rewording``, the same coordinate in the same place, the same place to go to, an item the
asked line handed over that a goal already names). The stall sentence comes from the save's own log
(``stall_sentence``): ``has had no way from here for N turns`` when the logged goal notes said "no way found
from here" on at least ``NO_WAY_MIN`` turns in a row up to the save (or ``... on N of the M turns since you
wrote it`` when that is at least ``NO_WAY_MIN`` and half of them), else ``has been your goal for N turns with
nothing new on M of them`` (N from the goal's stamp, M from ``extra.stuck.novel`` of the logged turns).

The question is one small call, as the ladder's (text only, thinking off, ``prompt.menu_max_tokens``),
``--n`` samples per save with distinct seeds (``call_seed(run.base_seed, turn, MENU_SEED_OFFSET + i)``). The
reply is ``{"pick": "b"}``, or ``{"pick": "<last>", "own": "..."}``; read leniently (``parse_pick``), an
unusable one counted as invalid.

Since WP8.28 the menu is built by the same code the turn loop uses under the ``goal_menu`` switch: the
adapter's ``goal_candidates`` (``harness.gen3.goal_menu``) and ``harness.core.goal_menu`` (choice of the
candidates, the stall sentence, the prompt and ``parse_pick``); only the log reading and the scoring are here.

Output: one JSON line per menu and per sample in ``--json OUT`` (default ``probes/goal_menu_<config>.jsonl``),
each line flushed and synced when written, so a crash loses at most the call in flight. ``--resume`` keeps the
lines already there and asks only what is missing for the same menu (a menu that changed is asked again); an
existing file without ``--resume`` is refused. A server failure is written as an error line and asked again on
the next ``--resume``; ``MAX_ERRORS_IN_A_ROW`` of them end the run.

Score, per save and overall: the share of valid picks other than (a) (the mark fixed in advance: at least
``MARK`` = 60%), the share of "write your own", and per pick whether what was picked points somewhere real
(``reachable``: the planner's mark "no way found from here" absent; for the own text, from the adapter's
``spot_of``), with Wilson 95% intervals.

``--dry-run`` calls no model: a stand-in answers each sample in turn with (a), (b), a pick wrapped in prose,
the own option with a text and an unusable reply, so the menus, prompts, parsing, scoring and the output file
are all exercised; it prints every menu and the calls a real run would make with an estimated time. It writes
lines only when ``--json`` is given, marked ``dry``, and a real run never counts them as done.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.core.goal_menu import (  # noqa: E402
    GOAL_MENU_SEED_OFFSET, LETTERS, MAX_CANDIDATES, NO_WAY, NO_WAY_MIN, BadPick, Candidate, HeldGoal, choose_candidates,
    held_goals, logged_novelty, menu_option, menu_prompt as _menu_prompt, parse_pick, stall_sentence,
)
from harness.core.loop import call_seed, oldest_goal  # noqa: E402
from harness.core.memory import KnowledgeBase  # noqa: E402
from harness.core.model_client import ModelError, ModelResponse  # noqa: E402
from harness.gen3 import goal_menu as _g3  # noqa: E402

MARK = 0.60
"""Share of valid picks other than (a) fixed in advance as the mark (WP8.27 brief)."""
MENU_SEED_OFFSET = GOAL_MENU_SEED_OFFSET
"""Seed offset of the menu's calls (the story uses 200, the ladder 300, the character sheet 400); sample i adds i,
so sample 0 is the call the turn loop makes (``goal_menu``, WP8.28)."""
MAX_ERRORS_IN_A_ROW = 5

# Rough rates for the dry run's time estimate only (a 12B on llama.cpp on the RX 6700 XT; Strata is slower).
EST_PROMPT_TOK_S = 400.0
EST_GEN_TOK_S = 25.0
EST_REPLY_TOKENS = 25


@dataclass(frozen=True)
class SaveSpec:
    name: str
    path: str
    """Relative to the project root; a glob (``*``) is allowed for the run folder's model suffix."""
    goal: int | str | None = None
    """The stalled goal: its number (1 = first), its text, or None for the oldest."""
    why: str = ""


SAVES: tuple[SaveSpec, ...] = (
    SaveSpec("e7", "states/bench/e7_oak_house.state", None,
             "bench E7: the 12B's Dec 1 game at turn 250, \"Go to Professor Oak's house\" held 181 turns"),
    SaveSpec("e2", "states/bench/e2_stale_goal.state", None,
             "bench E2: Qwen3.5 9B at turn 100, a goal about the boy who has left the lab"),
    SaveSpec("viridian900", "runs/20261202-130225_*/trial_1/checkpoints/turn_000900.state", None,
             "12B Viridian game: the only checkpoint whose goal was 100+ turns old "
             "(\"OAK POKéMON RESEARCH LAB\", 103 turns), 10 turns of 100 with something new"),
    SaveSpec("viridian1250", "runs/20261202-130225_*/trial_1/checkpoints/turn_001250.state", None,
             "12B Viridian game: the oldest goals of any later checkpoint (77 turns), 8 turns of 100 new"),
    SaveSpec("moon3537", "runs/20261203-053515_*/trial_1/checkpoints/manual_003537.state",
             "Check the item ball at (24,6)",
             "12B Mt. Moon game at 3537: the item ball (24,6) in B2F's middle part, no way from the player"),
    SaveSpec("moon3850", "runs/20261204-000722_*/trial_1/checkpoints/turn_003850.state", None,
             "12B Mt. Moon game at 3850: the oldest goal, B1F (north part), 814 turns"),
)


# ---------------------------------------------------------------------- candidates (pure)
# The goal sentences are made by the Gen 3 adapter (``harness.gen3.goal_menu``) and chosen by the core
# (``harness.core.goal_menu``), the same code the turn loop uses under ``goal_menu`` (WP8.28). These
# wrappers give them as ``Candidate`` objects.


def _cand(item: dict[str, Any] | None) -> Candidate | None:
    return None if item is None else Candidate.from_json(item)


def _item(c: Candidate) -> dict[str, Any]:
    return {**asdict(c), "covers": list(c.covers)}


sentences = _g3.sentences


def target_candidate(line: str | None, location: str | None, prompt_text: str = "") -> Candidate | None:
    """The exploration target line as a goal (``harness.gen3.goal_menu.target_candidate``)."""
    return _cand(_g3.target_candidate(line, location, prompt_text))


def asked_candidate(text: str | None) -> Candidate | None:
    """The asked line as a goal (``harness.gen3.goal_menu.asked_candidate``)."""
    return _cand(_g3.asked_candidate(text))


def untried_candidates(text: str | None, location: str | None, prompt_text: str = "",
                       reach_text: bool = True) -> list[Candidate]:
    """Goal sentences from the untried list (``harness.gen3.goal_menu.untried_candidates``)."""
    return [c for c in map(_cand, _g3.untried_candidates(text, location, prompt_text, reach_text)) if c is not None]


def candidate_pool(target: Candidate | None, asked: Candidate | None, untried: Sequence[Candidate]) -> list[Candidate]:
    """The order candidates are taken in (``harness.gen3.goal_menu.candidate_pool``)."""
    pool = _g3.candidate_pool(None if target is None else _item(target), None if asked is None else _item(asked),
                              [_item(c) for c in untried])
    return [c for c in map(_cand, pool) if c is not None]


# ---------------------------------------------------------------------- the stall sentence (pure)
# ``stall_sentence`` is the core's (``harness.core.goal_menu``); the records come from the run's log here.


def log_records(trial_dir: Path, goal: str, turn: int) -> list[dict[str, Any]]:
    """The logged turns of ``trial_dir`` and the trials it was resumed from, up to ``turn``, as
    ``stall_sentence`` wants them. Streams the files; keeps a later trial's record of a turn."""
    from harness.core.story import follow_chain
    chain, _ = follow_chain(trial_dir)
    out: dict[int, dict[str, Any]] = {}
    for path, limit in chain:
        log = path / "turns.jsonl"
        if not log.is_file():
            continue
        with log.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue                       # a torn last line
                t = r.get("turn")
                if not isinstance(t, int) or t > turn or (limit is not None and t > limit):
                    continue
                extra = r.get("extra") or {}
                notes = extra.get("goal_notes") or {}
                stuck = extra.get("stuck") or {}
                novel = logged_novelty(stuck)   # as the loop logs it: a battle turn is not counted (WP8.58)
                out[t] = {"turn": t, "note": notes.get(goal) if isinstance(notes, dict) else None,
                          "novel": novel, "held": goal in (r.get("prompt") or "")}
    return [out[t] for t in sorted(out)]


def trial_dir_of(save: Path, loop: dict[str, Any], runs_dir: Path) -> Path | None:
    """The trial folder whose log leads up to a save: the one the checkpoint is in, else the bench save's
    source (``loop.json`` ``bench_source``)."""
    if save.parent.name == "checkpoints" and (save.parent.parent / "turns.jsonl").is_file():
        return save.parent.parent
    src = loop.get("bench_source")
    if isinstance(src, str):
        cp = runs_dir / src
        if (cp.parent.parent / "turns.jsonl").is_file():
            return cp.parent.parent
    return None


# ---------------------------------------------------------------------- the menu and its answer (pure)


@dataclass
class Menu:
    save: str
    path: str
    turn: int
    location: str | None
    goal: str
    goal_index: int
    stall: str
    stall_facts: dict[str, Any]
    candidates: list[Candidate]
    dropped: list[dict[str, str]]
    keep_reachable: bool | None
    messages: list[dict[str, Any]] = field(default_factory=list)
    text: str = ""
    turn_prompt_chars: int = 0
    why: str = ""

    @property
    def letters(self) -> str:
        return LETTERS[: len(self.candidates) + 2]

    @property
    def own_letter(self) -> str:
        return self.letters[-1]

    def option(self, letter: str) -> tuple[str, str | None, Candidate | None]:
        """``(kind, text, candidate)`` of an option: ``keep``, a candidate's kind, or ``own``."""
        return menu_option(letter, self.goal, self.candidates)

    def digest(self) -> str:
        return hashlib.sha1(self.text.encode("utf-8")).hexdigest()[:12]


def menu_prompt(menu: Menu, knowledge: KnowledgeBase, notes: dict[str, str] | None) -> tuple[list[dict[str, Any]], str]:
    """The messages of the menu call and the same as text (``harness.core.goal_menu.menu_prompt``)."""
    return _menu_prompt(location=menu.location, goal=menu.goal, stall=menu.stall, candidates=menu.candidates,
                        knowledge=knowledge, turn=menu.turn, notes=notes)


# ``BadPick`` and ``parse_pick`` are the core's (``harness.core.goal_menu``).


# ---------------------------------------------------------------------- results file (pure)


class Results:
    """The JSON-lines output: menu lines and sample lines, appended, flushed and synced one by one."""

    def __init__(self, path: Path | None, resume: bool, dry: bool):
        self.path = path
        self.dry = dry
        self.lines: list[dict[str, Any]] = []
        if path is None:
            return
        if path.exists() and path.stat().st_size > 0:
            if not resume:
                raise SystemExit(f"{path} exists: pass --resume to go on with it, or another --json")
            with path.open(encoding="utf-8") as fh:
                for line in fh:
                    try:
                        self.lines.append(json.loads(line))
                    except ValueError:
                        pass                         # a line torn by a crash: asked again
            self._mend_tail()
        path.parent.mkdir(parents=True, exist_ok=True)

    def _mend_tail(self) -> None:
        with self.path.open("rb+") as fh:          # a torn last line must not join the next one
            fh.seek(0, os.SEEK_END)
            if fh.tell() and (fh.seek(-1, os.SEEK_END) or True) and fh.read(1) != b"\n":
                fh.write(b"\n")

    def done(self, save: str, digest: str, sample: int) -> bool:
        return any(r.get("type") == "sample" and r.get("save") == save and r.get("menu") == digest
                   and r.get("sample") == sample and "error" not in r and bool(r.get("dry")) == self.dry
                   for r in self.lines)

    def has_menu(self, save: str, digest: str) -> bool:
        return any(r.get("type") == "menu" and r.get("save") == save and r.get("menu") == digest
                   and bool(r.get("dry")) == self.dry for r in self.lines)

    def write(self, record: dict[str, Any]) -> None:
        record = {**record, **({"dry": True} if self.dry else {})}
        self.lines.append(record)
        if self.path is None:
            return
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def samples(self, digests: dict[str, str]) -> list[dict[str, Any]]:
        """The finished sample lines of the current menus, one per (save, sample): the last written."""
        last: dict[tuple[str, int], dict[str, Any]] = {}
        for r in self.lines:
            if r.get("type") == "sample" and "error" not in r and digests.get(r.get("save")) == r.get("menu") \
                    and bool(r.get("dry")) == self.dry:
                last[(r["save"], r["sample"])] = r
        return [last[k] for k in sorted(last)]


# ---------------------------------------------------------------------- asking and scoring


def ask_menu(menu: Menu, model: Any, results: Results, *, n: int, base_seed: int, max_tokens: int,
             thinking_off: bool, reach_of: Callable[[str], bool | None] | None = None,
             say: Callable[[str], None] = print) -> int:
    """Ask ``menu`` ``n`` times (skipping samples already done) and write a line per sample. Returns the
    model errors in a row at the end (the caller stops at ``MAX_ERRORS_IN_A_ROW``)."""
    digest = menu.digest()
    if not results.has_menu(menu.save, digest):
        results.write({"type": "menu", "save": menu.save, "menu": digest, "path": menu.path, "turn": menu.turn,
                       "location": menu.location, "goal": menu.goal, "stall": menu.stall,
                       "stall_facts": menu.stall_facts, "keep_reachable": menu.keep_reachable,
                       "candidates": [asdict(c) for c in menu.candidates], "dropped": menu.dropped,
                       "letters": menu.letters, "prompt": menu.text, "time": time.strftime("%Y-%m-%dT%H:%M:%S")})
    errors = 0
    for i in range(n):
        if results.done(menu.save, digest, i):
            continue
        seed = call_seed(base_seed, menu.turn, MENU_SEED_OFFSET + i)
        rec: dict[str, Any] = {"type": "sample", "save": menu.save, "menu": digest, "sample": i, "seed": seed}
        kwargs = {"thinking": "off"} if thinking_off else {}
        try:
            response = model.complete(menu.messages, seed=seed, schema=None, max_tokens=max_tokens, **kwargs)
        except ModelError as exc:
            errors += 1
            rec["error"] = exc.as_record()
            results.write(rec)
            say(f"  {menu.save} sample {i}: model error {exc}")
            if errors >= MAX_ERRORS_IN_A_ROW:
                return errors
            continue
        errors = 0
        rec.update(raw=response.text, truncated=response.truncated, latency_s=response.latency_s,
                   prompt_tokens=response.prompt_tokens, completion_tokens=response.completion_tokens)
        try:
            letter, own = parse_pick(response.text, menu.letters, truncated=response.truncated)
        except BadPick as bad:
            rec.update(valid=False, invalid_reason=bad.reason, message=bad.message)
            results.write(rec)
            say(f"  {menu.save} sample {i}: invalid ({bad.reason}) {response.text!r}")
            continue
        kind, text, cand = menu.option(letter)
        if kind == "keep":
            reachable = menu.keep_reachable
        elif kind == "own":
            text = own
            reachable = reach_of(own) if reach_of is not None else None
        else:
            reachable = cand.reachable if cand is not None else None
        rec.update(valid=True, pick=letter, picked=kind, text=text, reachable=reachable,
                   source=cand.source if cand is not None else None)
        results.write(rec)
        say(f"  {menu.save} sample {i}: ({letter}) {kind}: {text!r} reachable={reachable}")
    return errors


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, centre - half), min(1.0, centre + half)


def score(samples: Sequence[dict[str, Any]], saves: Sequence[str]) -> dict[str, Any]:
    """Per save and overall: samples, invalid, valid, picks other than (a), "write your own", and the
    reachability of the picks (true, false, unknown) and of the picks other than (a)."""
    def one(rows: list[dict[str, Any]]) -> dict[str, Any]:
        valid = [r for r in rows if r.get("valid")]
        moved = [r for r in valid if r.get("picked") != "keep"]
        own = [r for r in valid if r.get("picked") == "own"]
        reach = {str(v): sum(1 for r in moved if r.get("reachable") is v) for v in (True, False, None)}
        kinds: dict[str, int] = {}
        for r in valid:
            kinds[r["picked"]] = kinds.get(r["picked"], 0) + 1
        return {"samples": len(rows), "invalid": len(rows) - len(valid), "valid": len(valid),
                "not_keep": len(moved), "not_keep_share": len(moved) / len(valid) if valid else None,
                "not_keep_ci": wilson(len(moved), len(valid)), "own": len(own),
                "own_share": len(own) / len(valid) if valid else None, "own_ci": wilson(len(own), len(valid)),
                "moved_reachable": reach, "picked": kinds,
                "reachable_share": reach["True"] / len(moved) if moved else None,
                "reachable_ci": wilson(reach["True"], len(moved))}
    out = {s: one([r for r in samples if r["save"] == s]) for s in saves}
    out["overall"] = one([r for r in samples if r["save"] in saves])
    out["overall"]["mark"] = MARK
    share = out["overall"]["not_keep_share"]
    out["overall"]["meets_mark"] = None if share is None else share >= MARK
    return out


def score_text(table: dict[str, Any]) -> str:
    def pct(x: float | None) -> str:
        return "  -  " if x is None else f"{100 * x:4.0f}%"

    def ci(c: Sequence[float]) -> str:
        return f"[{100 * c[0]:.0f}-{100 * c[1]:.0f}]"

    rows = ["save            valid/n  not (a)            own               moved: reachable  no way  unknown  picks"]
    for name, s in table.items():
        r = s["moved_reachable"]
        rows.append(f"{name:15} {s['valid']:>3}/{s['samples']:<3}  {pct(s['not_keep_share'])} {ci(s['not_keep_ci']):11}"
                    f"  {pct(s['own_share'])} {ci(s['own_ci']):11}  {r['True']:>8}  {r['False']:>6}  {r['None']:>7}  "
                    + ", ".join(f"{k} {v}" for k, v in sorted(s["picked"].items())))
    o = table["overall"]
    rows.append(f"Mark fixed in advance: at least {100 * MARK:.0f}% of valid picks other than (a): "
                + ("met" if o["meets_mark"] else "not met" if o["meets_mark"] is False else "no valid pick"))
    return "\n".join(rows)


# ---------------------------------------------------------------------- building a menu on a save (needs the ROM)


def goal_notes(adapter: Any, knowledge: KnowledgeBase, reach: bool) -> dict[str, str]:
    """``loop.TrialRunner._goal_notes``: the adapter's sentence about each goal's and side goal's coordinates."""
    notes: dict[str, str] = {}
    stamps = [(g, knowledge.goal_stamp(g)) for g in knowledge.goals]
    stamps += [(g, knowledge.side_goal_stamp(g)) for g in knowledge.side_goals]
    for goal, stamp in stamps:
        try:
            note = adapter.spot_of(goal, about=stamp.about if stamp else None,
                                   written=stamp.place if stamp else None, reach=reach)
        except Exception:
            continue
        if isinstance(note, str) and note.strip():
            notes[goal] = " ".join(note.split())
    return notes


def note_reachable(note: str | None) -> bool | None:
    """What a goal note says of the way: False with "no way found from here", True when it speaks of a tile
    of the current place ("Here in ..."), else None."""
    if not note:
        return None
    if NO_WAY in note:
        return False
    return True if note.startswith("Here in ") else None


def turn_prompt(config: Any, adapter: Any, knowledge: KnowledgeBase, observation: Any, turn: int,
                notes: dict[str, str]) -> Any:
    """The prompt of ``turn`` as the loop builds it on a turn where the area notice fires, with no history,
    feedback or text seen (a probe has no turns of its own)."""
    from harness.core.memory import History
    from harness.core.prompt import build_prompt
    from harness.core.stuck import StuckDetector
    untried = observation.untried_text
    if config.help.pathfinder and observation.untried_reach_text is not None:
        untried = observation.untried_reach_text
    return build_prompt(config, adapter.prompt_text(), observation, None, History.from_config(config), None,
                        nudge=StuckDetector._area_text(config.stuck.area_turns), untried=untried,
                        knowledge=knowledge, turn=turn, area_notice=True, goal_notes=notes)


def load_knowledge(config: Any, cp: Path) -> KnowledgeBase:
    p = config.prompt
    k = KnowledgeBase.load(cp.with_name(cp.name + ".knowledge.json"), p.knowledge_max_entries, p.knowledge_entry_tokens,
                           restate_share=p.knowledge_restate_share, when_full=p.knowledge_full, place_notes_max=p.place_notes_max,
                           place_note_tokens=p.place_note_tokens, next_tokens=p.next_tokens)
    k.path = None                                   # a copy: nothing is written back
    return k


def resolve_save(spec: SaveSpec) -> Path:
    hits = sorted(ROOT.glob(spec.path)) if "*" in spec.path else [ROOT / spec.path]
    if not hits or not hits[-1].is_file():
        raise FileNotFoundError(f"{spec.name}: no save at {spec.path}")
    return hits[-1]


def build_menu(config: Any, adapter: Any, spec: SaveSpec, goal_arg: int | None = None) -> Menu:
    cp = resolve_save(spec)
    loop = json.loads(cp.with_name(cp.name + ".loop.json").read_text(encoding="utf-8"))
    turn = int(loop["turn"])
    knowledge = load_knowledge(config, cp)
    if not knowledge.goals:
        raise ValueError(f"{spec.name}: the save's memory holds no goal")
    adapter.resume(cp, keep_memory=True)
    obs = adapter.observe()
    pick = goal_arg if goal_arg is not None else spec.goal
    if isinstance(pick, int):
        if not 1 <= pick <= len(knowledge.goals):
            raise ValueError(f"{spec.name}: goal must be from 1 to {len(knowledge.goals)}")
        goal = knowledge.goals[pick - 1]
    elif isinstance(pick, str) and pick in knowledge.goals:
        goal = pick
    else:
        goal = oldest_goal(knowledge, list(knowledge.goals))
    notes = goal_notes(adapter, knowledge, reach=config.help.pathfinder)
    prompt = turn_prompt(config, adapter, knowledge, obs, turn + 1, notes)
    text = prompt.text
    reach_text = config.help.pathfinder and obs.untried_reach_text is not None
    untried = obs.untried_reach_text if reach_text else obs.untried_text
    # the adapter's goal sentences and the core's choice of them, as the turn loop makes them (goal_menu, WP8.28)
    items = adapter.goal_candidates(target=obs.target_text if config.help.explore_target else None,
                                    asked=obs.asked_text if config.help.asked_line else None, untried=untried,
                                    location=obs.location, prompt_text=text, reach_text=reach_text)
    pool = [c for c in map(Candidate.from_json, items) if c is not None]
    candidates, dropped = choose_candidates(pool, text, held_goals(knowledge), config.prompt.menu_candidates)
    stamp = knowledge.goal_stamp(goal)
    trial = trial_dir_of(cp, loop, Path(config.run.runs_dir))
    records = log_records(trial, goal, turn) if trial is not None else []
    stall, facts = stall_sentence(goal, stamp.turn if stamp else None, turn, records)
    facts["log"] = str(trial) if trial is not None else None
    menu = Menu(spec.name, str(cp.relative_to(ROOT)) if cp.is_relative_to(ROOT) else str(cp), turn, obs.location,
                goal, knowledge.goals.index(goal) + 1, stall, facts, candidates, dropped,
                note_reachable(notes.get(goal)), turn_prompt_chars=len(text), why=spec.why)
    menu.messages, menu.text = menu_prompt(menu, knowledge, notes if config.help.goal_check else None)
    menu.sources = {"target": obs.target_text, "asked": obs.asked_text, "untried": untried}  # type: ignore[attr-defined]
    menu.turn_prompt = text  # type: ignore[attr-defined]
    return menu


class DryModel:
    """Stands in for the server: sample i gets (a), (b), a pick in prose, the own option with a text, then an
    unusable reply, in turn; calls nothing."""

    def __init__(self, letters: Callable[[], str]):
        self.letters = letters
        self.calls = 0
        self.prompt_chars = 0

    def complete(self, messages, *, seed, schema=None, max_tokens=None, thinking=None):
        letters = self.letters()
        i = self.calls % 5
        self.calls += 1
        self.prompt_chars += sum(len(m["content"]) for m in messages if isinstance(m.get("content"), str))
        text = [json.dumps({"pick": "a"}), json.dumps({"pick": f"({letters[1]})"}),
                "I will go on: " + json.dumps({"pick": letters[min(2, len(letters) - 1)],
                                               **({"own": "Talk to the person at (5,5)"}
                                                  if min(2, len(letters) - 1) == len(letters) - 1 else {})}),
                json.dumps({"pick": letters[-1], "own": "Talk to the person at (5,5)"}),
                json.dumps({"choice_made": "something"})][i]
        return ModelResponse(text=text, thinking="", thinking_source="none", truncated=False, finish_reason="stop",
                             prompt_tokens=None, completion_tokens=None, cached_tokens=None, server_timings=None,
                             latency_s=0.0, attempts=1, raw="{}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("config")
    ap.add_argument("--saves", help="comma-separated names (default all): " + ",".join(s.name for s in SAVES))
    ap.add_argument("--n", type=int, default=5, help="samples per save (default 5)")
    ap.add_argument("--goal", type=int, help="the stalled goal's number on every save (default: the save's own)")
    ap.add_argument("--json", type=Path, help="the JSON-lines output (default probes/goal_menu_<config>.jsonl; "
                                              "a dry run writes only when this is given)")
    ap.add_argument("--resume", action="store_true", help="go on with an existing output file")
    ap.add_argument("--dry-run", action="store_true", help="call no model; print the menus and the calls")
    args = ap.parse_args(argv)

    from harness.core.config import load_config
    config = load_config(args.config)
    names = [s.strip() for s in args.saves.split(",")] if args.saves else [s.name for s in SAVES]
    specs = {s.name: s for s in SAVES}
    unknown = [n for n in names if n not in specs]
    if unknown:
        print(f"unknown saves: {', '.join(unknown)} (known: {', '.join(specs)})")
        return 2
    out = args.json
    if out is None and not args.dry_run:
        out = ROOT / "probes" / f"goal_menu_{Path(args.config).stem}.jsonl"
    results = Results(out, args.resume, args.dry_run)

    from harness.__main__ import gen3_adapter_factory
    adapter = gen3_adapter_factory(config)
    current: dict[str, Menu] = {}
    model: Any = DryModel(lambda: current["m"].letters) if args.dry_run else _client(config)
    thinking_off = config.model.thinking != "off"
    max_tokens = config.prompt.menu_max_tokens
    digests: dict[str, str] = {}
    calls = chars = 0
    for name in names:
        spec = specs[name]
        try:
            menu = build_menu(config, adapter, spec, args.goal)
        except (FileNotFoundError, ValueError) as exc:
            print(f"\n##### {name}: SKIPPED: {exc}")
            continue
        digests[name] = menu.digest()
        current["m"] = menu
        print(f"\n##### {name}: {menu.path}, after turn {menu.turn}, {menu.location} ({spec.why})")
        print(f"goal {menu.goal_index}: {menu.goal!r}; stall facts: {json.dumps(menu.stall_facts, ensure_ascii=False)}")
        print(f"turn prompt rebuilt: {menu.turn_prompt_chars} characters; sources:")
        for key, value in menu.sources.items():  # type: ignore[attr-defined]
            print(f"  {key}: {value!r}")
        for c in menu.candidates:
            print(f"  offered ({c.kind}, from the {c.origin}, reachable={c.reachable}): {c.text!r}\n      source: {c.source!r}")
        for d in menu.dropped:
            print(f"  dropped ({d['kind']}): {d['text']!r}: {d['why']}")
        if not menu.candidates:
            print("  NO CANDIDATE could be built: the menu is keep or write your own only")
        print("----- menu call -----")
        print(menu.text)
        print(f"menu {menu.digest()}; keep reachable: {menu.keep_reachable}")
        todo = sum(1 for i in range(args.n) if not results.done(name, menu.digest(), i))
        calls += todo
        chars += todo * len(menu.text)
        if args.dry_run or todo:
            errors = ask_menu(menu, model, results, n=args.n, base_seed=config.run.base_seed, max_tokens=max_tokens,
                              thinking_off=thinking_off, reach_of=lambda t: note_reachable(
                                  adapter.spot_of(t, reach=config.help.pathfinder)))
            if errors >= MAX_ERRORS_IN_A_ROW:
                print(f"{errors} model errors in a row: stopped. Run again with --resume.")
                return 5
    est = calls * ((chars / max(calls, 1)) / 3.5 / EST_PROMPT_TOK_S + EST_REPLY_TOKENS / EST_GEN_TOK_S)
    if args.dry_run:
        print(f"\nA real run would make {calls} calls over {len(digests)} saves; about {chars // max(calls, 1)} "
              f"characters a prompt; estimated {est:.0f} s at {EST_PROMPT_TOK_S:.0f} prompt and {EST_GEN_TOK_S:.0f} "
              "reply tokens a second (a guess for the 12B on llama.cpp; Strata is slower)")
    samples = results.samples(digests)
    if not args.dry_run:
        print(f"\nasked {calls} calls this run; {len(samples)} samples done; model time over them "
              f"{sum(s.get('latency_s') or 0 for s in samples):.0f} s")
    table = score(samples, list(digests))
    print("\n" + score_text(table))
    if results.path is not None:
        results.write({"type": "score", "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "menus": digests, "score": table})
        print(f"\nwritten to {results.path}")
    return 0


def _client(config):
    from harness.core.model_client import ModelClient
    return ModelClient(config.model)


if __name__ == "__main__":
    raise SystemExit(main())
