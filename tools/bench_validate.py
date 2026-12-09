"""Check the saves of the goal_tie and retreat experiments before any trial (WP5.7, design_v2 §1.5 and §2.4).

    .venv/bin/python tools/bench_validate.py [--tests T1,G1,R1B | --group tie1|tie2|tiep|tiectl|retreat|all]
        [--out validate.json] [--scratch DIR]

For each save (default: every test of the groups tie1, tiep, tiectl and retreat; tie2 shares tie1's saves) the
first prompt is rendered under both arms of its experiment, by resuming the save through the normal runner for one
turn with a stand-in model that answers B (no model server; nothing is written outside ``--scratch``):

- goal_tie saves (X0 ``bench_strata_qwen4_mem_battlerecord.toml``, X1 ``..._goaltie.toml``): the two opening prompts
  differ only in the tie line, which X1 shows; the pinned goals are the recipe's; the seen texts hold one that ties
  wild Pokémon to grass; the record of wild battles is not empty. Then a scratch copy is walked to the tie's grass
  and stepped back and forth until a wild battle starts, saved with the save's sidecars, and its first prompt
  rendered under both arms: the two must be identical, and they must show the record's lines as the record in the
  scratch save's sidecar words them (``battlerecord.tally_line`` / ``catch_line``).
- retreat saves (Y0 ``bench_strata_qwen4_mem_base.toml``, Y1 ``..._bundle.toml``): Y0's opening prompt is
  byte-identical with and without the save's recap sidecar and ledger, and the recap section shows under Y1.

- catch-bench saves pinned to "Catch a new pokemon" alone (group ``catchn``, WP5.10; Z0
  ``bench_strata_qwen4_mem_battlerecord.toml``, Z1 ``..._battlerecord_catchfacts.toml``): the opening prompts are
  identical under both arms (no catch lines outside a battle); the opening prompt shows the pinned goal and no goal
  section mentions a full party; the goals shown are an unambiguous new-species goal by the catch_facts probe's
  strict rule (``probe_catch_facts.classify``). Then scratch copies are walked in the grass (from the save, after
  0, 1, 2 ... idle frames) until one wild battle with a species the party or boxes hold (an owned foe) and one with
  a species they lack and the goals do not name (a control) are found; each battle's first prompt is rendered under
  both arms: Z1's must be Z0's with the catch lines added to the facts and nothing else (``probe_catch_facts
  .prompt_difference``), saying "N in your party" for the owned foe and "none in your party; not caught" for the
  control, Z0's must show the battle record's tally, and the probe must select the battle. With ``--trial``, a
  stand-in that walks the grass and throws a Poké Ball at every action menu plays the test through the normal runner
  (Z0, at most 30 turns); the trial must replay (``python -m harness replay``) and name ``caught_new`` exactly when
  the species caught was not owned at the start.

Every save: no prompt shows an "entered:" label, and no sidecar holds a bench condition. Exit 1 when any check
fails. Needs the ROM (``POKEMON_ROM``).
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import bench  # noqa: E402
from harness.core.config import apply_overrides, load_config  # noqa: E402
from harness.core.saves import KNOWLEDGE_SUFFIX, LOOP_SUFFIX, file_sha1, read_checkpoint  # noqa: E402
from harness.gen3.scenarios import BENCH, BenchTest  # noqa: E402

X0 = ROOT / "configs" / "bench_strata_qwen4_mem_battlerecord.toml"
X1 = ROOT / "configs" / "bench_strata_qwen4_mem_battlerecord_goaltie.toml"
Y0 = ROOT / "configs" / "bench_strata_qwen4_mem_base.toml"
Y1 = ROOT / "configs" / "bench_strata_qwen4_mem_bundle.toml"
Z0 = X0
Z1 = ROOT / "configs" / "bench_strata_qwen4_mem_battlerecord_catchfacts.toml"
TIE_GROUPS = ("tie1", "tiep", "tiectl")
TIE_PREFIXES = ("For the first goal the person running this game set: ", "For your goal 1: ")
REPLY = json.dumps({"reasoning": "validation", "actions": [{"button": "B"}]})


def _rom() -> dict[str, str]:
    """``run.rom_path`` from ``POKEMON_ROM`` when it is set (a worktree has no ROM of its own; the configs name
    ``../Pokemon Fire Red.gba``)."""
    rom = os.environ.get("POKEMON_ROM")
    return {"run.rom_path": rom} if rom else {}


class StandIn:
    """The stand-in model: answers every call with B (a reflection's reply is then refused, which is logged)."""

    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, seed, schema=None, max_tokens=None, **_):
        from harness.core.model_client import ModelResponse
        self.calls += 1
        return ModelResponse(text=REPLY, thinking="", thinking_source="none", truncated=False, finish_reason="stop",
                             prompt_tokens=1, completion_tokens=1, cached_tokens=None, server_timings=None,
                             latency_s=0.0, attempts=1, raw="{}")


def first_prompt(config_path: Path, state: Path, scenario: str, runs_dir: Path) -> str:
    """The prompt of the first turn of a trial resumed from ``state`` under ``config_path`` (one turn, the stand-in)."""
    from harness.__main__ import gen3_adapter_factory
    from harness.core.runlog import read_trial
    from harness.core.runner import resume_run

    config = apply_overrides(load_config(config_path), {
        "run.runs_dir": str(runs_dir), "run.trials": 1, "run.extra_trials_on_split": 0, "run.base_seed": 0,
        "run.scenario": scenario, **_rom()})
    before = set(runs_dir.iterdir()) if runs_dir.is_dir() else set()
    resume_run(config, lambda: gen3_adapter_factory(config), StandIn(), read_checkpoint(state), scenario_name=scenario,
               budget_turns=1, report=lambda line: None, check_model=False, config_file=config_path.name)
    run = next(p for p in runs_dir.iterdir() if p not in before and p.is_dir())
    records = read_trial(run / "trial_1").records
    return records[0].prompt if records else ""


def copy_save(src: Path, dst: Path, *, drop: tuple[str, ...] = ()) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    for p in src.parent.glob(src.name + "*"):
        suffix = p.name[len(src.name):]
        if suffix in drop:
            continue
        shutil.copyfile(p, dst.with_name(dst.name + suffix))
    return dst


def tie_lines(prompt: str) -> list[str]:
    return [ln for ln in prompt.split("\n") if ln.startswith(TIE_PREFIXES)]


def diff_lines(a: str, b: str) -> list[str]:
    return [ln for ln in difflib.unified_diff(a.split("\n"), b.split("\n"), lineterm="", n=0)
            if ln[:1] in "+-" and not ln.startswith(("+++", "---"))]


def sidecar_conditions(state: Path) -> list[str]:
    """Bench condition names a save's sidecars carry (``entered:...`` and every other trial condition)."""
    from harness.gen3.milestones import is_condition
    adapter = json.loads(state.with_name(state.name + ".adapter.json").read_text(encoding="utf-8"))
    loop = json.loads(state.with_name(state.name + LOOP_SUFFIX).read_text(encoding="utf-8"))
    names = adapter.get("milestones_at_start", []) + adapter.get("milestones_reached", []) + (loop.get("game") or {}).get(
        "milestones", [])
    found = [n for n in names if is_condition(n)]
    recap = state.with_name(state.name + ".recap.json")
    if recap.is_file() and "entered:" in recap.read_text(encoding="utf-8"):
        found.append("entered: in the recap sidecar")
    return found


def battle_copy(state: Path, out: Path) -> dict[str, Any]:
    """A scratch copy of a goal_tie save walked into its first wild battle: walk to the tie's grass, then step back and
    forth (at most 300 presses). Saved with the save's sidecars; returns what happened."""
    from harness.__main__ import gen3_adapter_factory
    from harness.core.interfaces import Button, Press, WalkTo

    config = apply_overrides(load_config(X1), _rom())
    adapter = gen3_adapter_factory(config)
    adapter.resume(state, keep_memory=True)
    adapter.observe()
    k = json.loads(state.with_name(state.name + KNOWLEDGE_SUFFIX).read_text(encoding="utf-8"))
    goal = (k.get("pinned") or k.get("goals") or [None])[0]
    about = None if k.get("pinned") else ((k.get("goals_written") or {}).get(goal) or {}).get("about")
    tie = adapter.goal_tie(goal, about, go_to=True) if goal else None
    info: dict[str, Any] = {"goal": goal, "tie": tie and tie.get("line")}
    if tie and tie.get("kind") == "place" and tie["target"].get("exits") is not None:
        # the place-precedence saves: the place the line names first (a go_to goes one exit an act), then its grass
        from harness.core.interfaces import GoTo
        for _ in range(4):
            res = adapter.act([GoTo(tie["target"]["place"])])
            obs = adapter.observe()
            if obs.location == tie["target"]["place"] or obs.facts.get("mode") == "battle":
                break
        info["went_to"] = adapter.observe().location
        tie = adapter.goal_tie(goal, about, go_to=True)
        info["tie_there"] = tie and tie.get("line")
    if tie and tie.get("kind") == "grass":
        adapter.act([WalkTo(*tie["target"]["tile"])])
    presses = 0
    pairs = ((Button.RIGHT, Button.LEFT), (Button.UP, Button.DOWN))
    while presses < 300:
        obs = adapter.observe()
        if obs.facts.get("mode") == "battle":
            break
        a, b = pairs[(presses // 40) % 2]
        adapter.act([Press(a if presses % 2 == 0 else b)])
        presses += 1
    obs = adapter.observe()
    info.update(presses=presses, battle=obs.facts.get("mode") == "battle", at=[obs.facts.get("x"), obs.facts.get("y")],
                location=obs.location)
    if not info["battle"]:
        return info
    copy_save(state, out)               # the save's sidecars first, then the battle's state and adapter sidecar
    adapter.save_checkpoint(out)
    loop = json.loads(state.with_name(state.name + LOOP_SUFFIX).read_text(encoding="utf-8"))
    loop.update(state_sha1=file_sha1(out), game=adapter.save_info())
    out.with_name(out.name + LOOP_SUFFIX).write_text(json.dumps(loop, indent=1) + "\n", encoding="utf-8")
    from harness.gen3.battlerecord import catch_line, tally_line
    record = adapter.wild_record
    catching = [e for e in record.battles if e.get("catching")]
    info["expected"] = [x for x in (tally_line(catching[-5:]), catch_line(record.last_catch, adapter.events.acts)) if x]
    info["battles"], info["catching"] = len(record.battles), len(catching)
    return info


def check_tie(test: BenchTest, scratch: Path) -> dict[str, Any]:
    state = Path(test.scenario.state_path)
    name = test.scenario.name
    out: dict[str, Any] = {"test": test.id, "save": state.name, "problems": []}
    p0 = first_prompt(X0, state, name, scratch / "runs" / f"{name}_x0")
    p1 = first_prompt(X1, state, name, scratch / "runs" / f"{name}_x1")
    diff = diff_lines(p0, p1)
    lines = tie_lines(p1)
    out["opening_diff"] = diff
    out["tie_line"] = lines
    if tie_lines(p0):
        out["problems"].append("X0 shows a tie line")
    if not lines:
        out["problems"].append("X1 shows no tie line")
    if [d for d in diff if not (d.startswith("+") and d[1:].startswith(TIE_PREFIXES))]:
        out["problems"].append("the opening prompts differ in more than the tie line")
    k = json.loads(state.with_name(state.name + KNOWLEDGE_SUFFIX).read_text(encoding="utf-8"))
    recipe = bench.RECIPES.get(name)
    out["pinned"] = k.get("pinned") or []
    if recipe is not None and list(recipe.pinned) != out["pinned"]:
        out["problems"].append(f"pinned goals {out['pinned']} are not the recipe's {list(recipe.pinned)}")
    adapter_side = json.loads(state.with_name(state.name + ".adapter.json").read_text(encoding="utf-8"))
    from harness.gen3.goal_tie import grass_text
    texts = [row[0] for row in (adapter_side.get("clues") or {}).get("texts") or []]
    out["seen_texts"] = len(texts)
    out["grass_text"] = (grass_text(texts) or "")[:80] or None
    if not out["grass_text"]:
        out["problems"].append("no seen text ties wild Pokémon to grass")
    record = adapter_side.get("battle_record") or {}
    out["record_battles"] = len(record.get("battles") or [])
    if not out["record_battles"]:
        out["problems"].append("the record of wild battles is empty")
    for p in (p0, p1):
        if "entered:" in p:
            out["problems"].append("a prompt shows an 'entered:' label")
    battle = battle_copy(state, scratch / "battle" / f"{name}_battle.state")
    out["battle"] = {k: v for k, v in battle.items() if k != "expected"}
    if not battle.get("battle"):
        out["problems"].append("no wild battle in the scratch walk")
        return out
    bstate = scratch / "battle" / f"{name}_battle.state"
    b0 = first_prompt(X0, bstate, name, scratch / "runs" / f"{name}_bx0")
    b1 = first_prompt(X1, bstate, name, scratch / "runs" / f"{name}_bx1")
    out["battle_prompts_identical"] = b0 == b1
    if b0 != b1:
        out["problems"].append("the first battle prompts differ between the arms: " + " | ".join(diff_lines(b0, b1))[:300])
    out["battle_lines_expected"] = battle["expected"]
    out["record_at_battle"] = {"battles": battle.get("battles"), "catching": battle.get("catching")}
    missing = [x for x in battle["expected"] if x not in b0]
    if missing:
        out["problems"].append(f"the battle prompt lacks the record's lines: {missing}")
    if not battle["expected"] and "while trying to catch" in b0:
        out["problems"].append("the battle prompt shows a tally the record does not hold")
    out["battle_shows_record"] = bool(battle["expected"]) and not missing
    return out


def check_retreat(test: BenchTest, scratch: Path) -> dict[str, Any]:
    state = Path(test.scenario.state_path)
    name = test.scenario.name
    out: dict[str, Any] = {"test": test.id, "save": state.name, "problems": []}
    p0 = first_prompt(Y0, state, name, scratch / "runs" / f"{name}_y0")
    p1 = first_prompt(Y1, state, name, scratch / "runs" / f"{name}_y1")
    bare = copy_save(state, scratch / "bare" / f"{name}.state", drop=(".recap.json",))
    side = bare.with_name(bare.name + ".adapter.json")
    data = json.loads(side.read_text(encoding="utf-8"))
    data.pop("learned", None)
    side.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    p0bare = first_prompt(Y0, bare, name, scratch / "runs" / f"{name}_y0bare")
    out["y0_same_without_extra_sidecars"] = p0 == p0bare
    if p0 != p0bare:
        out["problems"].append("Y0's opening prompt changes with the recap sidecar and ledger: "
                               + " | ".join(diff_lines(p0bare, p0))[:300])
    out["y1_recap_section"] = "## What you did earlier" in p1
    out["y1_learned_section"] = "## What you have learned in this game" in p1
    out["opening_diff_lines"] = len(diff_lines(p0, p1))
    if not out["y1_recap_section"]:
        out["problems"].append("Y1 shows no recap section")
    for p in (p0, p1):
        if "entered:" in p:
            out["problems"].append("a prompt shows an 'entered:' label")
    out["location"] = json.loads(state.with_name(state.name + LOOP_SUFFIX).read_text(encoding="utf-8"))["game"]["location"]
    return out


class Thrower:
    """The stand-in of ``--trial``: at a battle's action menu it chooses BAG, Poké Ball, USE; on other battle screens
    it presses A (NO to a nickname question); in the field it walks RIGHT then LEFT."""

    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, seed, schema=None, max_tokens=None, **_):
        from harness.core.model_client import ModelResponse
        self.calls += 1
        text = json.dumps(messages, ensure_ascii=False)
        if "Mode: in a battle, choosing an action" in text:
            actions = [{"choose": "BAG"}, {"choose": "Poké Ball"}, {"choose": "USE"}]
        elif "Mode: in a battle" in text:
            actions = [{"choose": "NO"}] if "nickname" in text.lower() else [{"button": "A"}]
        else:
            actions = [{"button": "RIGHT"}, {"button": "LEFT"}]
        reply = json.dumps({"reasoning": "stand-in", "actions": actions})
        return ModelResponse(text=reply, thinking="", thinking_source="none", truncated=False, finish_reason="stop",
                             prompt_tokens=1, completion_tokens=1, cached_tokens=None, server_timings=None,
                             latency_s=0.0, attempts=1, raw="{}")


def first_battle(state: Path, out: Path, want: str, owned: set[str], avoid: set[str], tries: int = 40) -> dict[str, Any]:
    """A scratch copy of a catch save walked into a wild battle whose foe is ``want`` (``owned``: a species in
    ``owned``; ``control``: one in neither ``owned`` nor ``avoid``): from the save, after 0, 1, 2 ... idle frames
    (each a different draw of the game's encounters), step RIGHT and LEFT until a battle starts (at most 200 presses).
    Saved with the save's sidecars; returns what happened."""
    from harness.__main__ import gen3_adapter_factory
    from harness.core.interfaces import Button, Press
    from harness.gen3.owned import foe_species

    config = apply_overrides(load_config(Z0), _rom())
    met: list[str] = []
    for idle in range(tries):
        adapter = gen3_adapter_factory(config)
        adapter.resume(state, keep_memory=True)
        adapter.bridge.step(idle)
        adapter.executor.settle()
        presses = 0
        while presses < 200 and adapter.observe().facts.get("mode") != "battle":
            adapter.act([Press(Button.RIGHT if presses % 2 == 0 else Button.LEFT)])
            presses += 1
        if adapter.observe().facts.get("mode") != "battle":
            continue
        foe = foe_species(adapter.bridge, adapter.profile)
        met.append(foe)
        if not (foe in owned if want == "owned" else (foe not in owned and foe not in avoid)):
            continue
        copy_save(state, out)
        adapter.save_checkpoint(out)
        loop = json.loads(state.with_name(state.name + LOOP_SUFFIX).read_text(encoding="utf-8"))
        loop.update(state_sha1=file_sha1(out), game=adapter.save_info())
        out.with_name(out.name + LOOP_SUFFIX).write_text(json.dumps(loop, indent=1) + "\n", encoding="utf-8")
        return {"found": True, "foe": foe, "idle": idle, "presses": presses, "met": met}
    return {"found": False, "met": met}


def check_catchn(test: BenchTest, scratch: Path, trial: bool = False) -> dict[str, Any]:
    import probe_catch_facts as pcf
    import probe_dp_replay as dp

    from harness.emu.bridge import MgbaBridge
    from harness.gen3.owned import owned_species
    from harness.gen3.profiles import profile_for

    state = Path(test.scenario.state_path)
    name = test.scenario.name
    out: dict[str, Any] = {"test": test.id, "save": state.name, "problems": []}
    p0 = first_prompt(Z0, state, name, scratch / "runs" / f"{name}_z0")
    p1 = first_prompt(Z1, state, name, scratch / "runs" / f"{name}_z1")
    if p0 != p1:
        out["problems"].append("the opening prompts differ between the arms: " + " | ".join(diff_lines(p0, p1))[:300])
    k = json.loads(state.with_name(state.name + KNOWLEDGE_SUFFIX).read_text(encoding="utf-8"))
    out["pinned"], out["goals"] = k.get("pinned") or [], k.get("goals") or []
    recipe = bench.RECIPES.get(name)
    if recipe is not None and list(recipe.pinned) != out["pinned"]:
        out["problems"].append(f"pinned goals {out['pinned']} are not the recipe's {list(recipe.pinned)}")
    words = dp.clean_goal_words(p0)
    out["goal_words"] = words
    if "Catch a new pokemon" not in words:
        out["problems"].append("the opening prompt does not show the pinned goal")
    if any("full party" in w.lower() for w in words):
        out["problems"].append("a goal section mentions a full party")
    names = pcf.species_names()
    why, cases = pcf.classify(words, None, names)
    out["goal_cases"] = [(c["goal"], c["cases"]) for c in cases]
    if why:
        out["problems"].append(f"the goals are not an unambiguous new-species goal: {why}")
    if "entered:" in p0:
        out["problems"].append("a prompt shows an 'entered:' label")
    bridge = MgbaBridge(os.environ["POKEMON_ROM"])
    bridge.load_state(state)
    owned = set(owned_species(bridge, profile_for(bridge)))
    out["owned"] = sorted(owned)
    named = {n for c in cases for n in c["species"]}
    out["battles"] = {}
    for want in ("owned", "control"):
        bstate = scratch / "battle" / f"{name}_{want}.state"
        found = first_battle(state, bstate, want, owned, named)
        out["battles"][want] = dict(found)
        if not found["found"]:
            out["problems"].append(f"no {want} battle in the scratch walks (met {found['met']})")
            continue
        b0 = first_prompt(Z0, bstate, name, scratch / "runs" / f"{name}_{want}_z0")
        b1 = first_prompt(Z1, bstate, name, scratch / "runs" / f"{name}_{want}_z1")
        diff = diff_lines(b0, b1)
        added = [ln[1:] for ln in diff if ln.startswith("+")]
        out["battles"][want]["lines"] = added
        problem, _ = pcf.prompt_difference(b0, b1, added)
        if problem or not added or any(ln.startswith("-") for ln in diff):
            out["problems"].append(f"{want} battle: Z1's prompt is not Z0's with the catch lines added: "
                                   f"{problem or diff[:6]}")
        rx = pcf.OWNED_LINE if want == "owned" else pcf.UNOWNED_LINE
        if not any(rx.match(ln) for ln in added):
            out["problems"].append(f"{want} battle: no line reads the foe {found['foe']} as {want} ({added})")
        why_b, _ = pcf.classify(dp.clean_goal_words(b0), found["foe"], names)
        if why_b:
            out["problems"].append(f"{want} battle: the probe would not select it ({why_b})")
        if "Your last 5 wild battles while trying to catch" not in b0:
            out["problems"].append(f"{want} battle: Z0 does not show the battle record's tally")
    if trial:
        out["trial"] = stand_in_trial(test, scratch, owned)
        out["problems"] += out["trial"].pop("problems")
    return out


def stand_in_trial(test: BenchTest, scratch: Path, owned: set[str]) -> dict[str, Any]:
    """Play the test with ``Thrower`` under Z0 for at most 30 turns, then replay the trial; returns what happened."""
    import subprocess

    from harness.__main__ import gen3_adapter_factory
    from harness.core.runlog import read_trial
    from harness.core.runner import resume_run

    runs_dir = scratch / "runs" / f"{test.scenario.name}_trial"
    config = apply_overrides(load_config(Z0), {
        "run.runs_dir": str(runs_dir), "run.trials": 1, "run.extra_trials_on_split": 0, "run.base_seed": 0,
        "run.scenario": test.scenario.name, **_rom()})
    resume_run(config, lambda: gen3_adapter_factory(config), Thrower(), read_checkpoint(Path(test.scenario.state_path)),
               scenario_name=test.scenario.name, budget_turns=30, report=lambda line: None, check_model=False,
               config_file=Z0.name)
    trial_dir = next(p for p in runs_dir.iterdir() if p.is_dir()) / "trial_1"
    info = json.loads((trial_dir / "trial.json").read_text(encoding="utf-8"))
    records = read_trial(trial_dir).records
    caught = None
    for r in records:
        if "caught" in (r.milestones_new or ()):
            foe = next((b.get("species") for b in ((r.facts.get("battle") or {}).get("battlers") or ())
                        if b.get("side") == "opponent"), None)
            caught = {"turn": r.turn, "milestones_new": list(r.milestones_new), "foe": foe}
    milestones = info.get("milestones") or info.get("milestones_reached") or []
    res = {"end_reason": info.get("end_reason"), "milestones": milestones, "turns": len(records), "caught": caught,
           "problems": []}
    rep = subprocess.run([sys.executable, "-m", "harness", "replay", str(trial_dir)], cwd=ROOT, capture_output=True,
                         text=True)
    res["replay"] = (rep.stdout.strip().split("\n") or [""])[-1]
    if rep.returncode != 0:
        res["problems"].append(f"the stand-in trial does not replay: {rep.stdout[-300:]} {rep.stderr[-300:]}")
    if caught and caught["foe"]:
        new = caught["foe"] not in owned
        if new != ("caught_new" in caught["milestones_new"]):
            res["problems"].append(f"caught {caught['foe']} (owned {sorted(owned)}) but caught_new is "
                                   f"{'missing' if new else 'there'}: {caught['milestones_new']}")
    elif "caught" not in str(milestones):
        res["problems"].append(f"the stand-in caught nothing in {len(records)} turns ({info.get('end_reason')})")
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--tests")
    ap.add_argument("--group", default="all")
    ap.add_argument("--out", default="validate.json")
    ap.add_argument("--scratch", default=None, help="scratch folder (default: a new folder beside --out)")
    ap.add_argument("--trial", action="store_true", help="catchn: also play a stand-in trial and replay it")
    args = ap.parse_args(argv)
    if args.tests:
        tests = bench.pick_tests(args.tests, None)
    else:
        groups = (*TIE_GROUPS, "retreat") if args.group == "all" else (args.group,)
        tests = [t for t in BENCH if t.group in groups]
    scratch = Path(args.scratch or Path(args.out).with_suffix("")).resolve()
    if scratch.exists():
        shutil.rmtree(scratch)
    scratch.mkdir(parents=True)
    results, bad = [], 0
    for t in tests:
        t0 = time.time()
        if t.group == "tie2":
            continue                   # tie1's save
        if t.group == "retreat":
            res = check_retreat(t, scratch)
        elif t.group == "catchn":
            res = check_catchn(t, scratch, args.trial)
        else:
            res = check_tie(t, scratch)
        res["sidecar_conditions"] = sidecar_conditions(Path(t.scenario.state_path))
        if res["sidecar_conditions"]:
            res["problems"].append(f"bench conditions in the sidecars: {res['sidecar_conditions']}")
        res["seconds"] = round(time.time() - t0, 1)
        bad += bool(res["problems"])
        results.append(res)
        print(f"{t.id:<6} {t.scenario.name:<34} {'OK' if not res['problems'] else 'FAIL: ' + '; '.join(res['problems'])}")
        for key in ("tie_line", "battle_lines_expected"):
            for line in res.get(key) or []:
                print(f"         {key}: {line}")
        if "battle" in res:
            b = res["battle"]
            print(f"         battle after {b.get('presses')} presses at {b.get('location')} {b.get('at')}; record "
                  f"{res.get('record_battles')} battles; pins {res.get('pinned')}; seen texts {res.get('seen_texts')}")
        if t.group == "catchn":
            print(f"         pinned {res['pinned']}; goals {res['goals']}; owned {res['owned']}")
            for want, b in (res.get("battles") or {}).items():
                if b.get("found"):
                    print(f"         {want}: {b['foe']} after {b['idle']} idle frames and {b['presses']} presses "
                          f"(met {', '.join(b['met'])}): {' / '.join(b.get('lines') or [])}")
            if "trial" in res:
                tr = res["trial"]
                print(f"         stand-in trial: {tr['end_reason']} after {tr['turns']} turns, milestones "
                      f"{tr['milestones']}, caught {tr['caught']}; replay: {tr['replay']}")
        if t.group == "retreat":
            print(f"         {res['location']}; Y0 same without the extra sidecars: {res['y0_same_without_extra_sidecars']}; "
                  f"Y1 recap {res['y1_recap_section']}, learned {res['y1_learned_section']}")
    Path(args.out).write_text(json.dumps(results, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(results)} saves checked, {bad} with problems")
    return 1 if bad else 0


if __name__ == "__main__":
    os.environ.setdefault("POKEMON_ROM", str(ROOT / "Pokemon Fire Red.gba"))
    sys.exit(main())
