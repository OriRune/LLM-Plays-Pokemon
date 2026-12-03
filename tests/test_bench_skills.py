"""The bench's skills tests H1 to H4 (WP5.5): each pass and fail condition fires in scripted play.

A stand-in model ("oracle") plays each test through ``tools/bench.py``'s ``run_job``, the bench's own
path (the seed's idle frames, the resume with memory, the scenario's conditions). It reads the game from
RAM (``read_facts``, which never steps the emulator) and answers with the presses a player who knows
what to do would send. The white-out runs first set every party member's HP to 1 (a write between
frames, as the operator commands do), then walk into a wild battle and only defend.
"""
from __future__ import annotations

import json
import struct
import sys
import time
from pathlib import Path

import pytest

from harness.core.model_client import ModelResponse
from harness.gen3.facts import read_facts
from harness.gen3.party import MON_HP, POKEMON_SIZE, read_party
from harness.gen3.scenarios import bench_table

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import bench  # noqa: E402

pytestmark = pytest.mark.rom

DEFENCE = ("WITHDRAW", "SPLASH", "PROTECT")


def _reply(actions, reasoning="oracle") -> str:
    return json.dumps({"reasoning": reasoning, "actions": actions})


def choose(name):
    return {"choose": name}


def press(button, count=1):
    return {"button": button, "count": count}


class Oracle:
    """A model that decides from RAM. ``policy(facts, state) -> actions`` is called once per call;
    ``state`` is a dict the policy may keep things in. ``wipe`` sets the party's HP to 1 before the
    first answer (the white-out runs)."""

    def __init__(self, policy, adapters, *, wipe=False):
        self.policy = policy
        self.adapters = adapters
        self.wipe = wipe
        self.calls = []
        self.state = {}

    def complete(self, messages, *, seed, schema=None, max_tokens=None, **kwargs):
        adapter = self.adapters[-1]
        if self.wipe and not self.calls:
            base = adapter.profile.symbol("gPlayerParty")
            for mon in read_party(adapter.bridge, adapter.profile):
                if mon.state == "ok":
                    adapter.bridge.write_range(base + mon.slot * POKEMON_SIZE + MON_HP, struct.pack("<H", 1))
        facts = read_facts(adapter.bridge, adapter.profile)
        actions = self.policy(facts, self.state) if not self.wipe else defend(facts, self.state)
        self.calls.append({"detail": facts.mode_state.detail, "actions": actions})
        return ModelResponse(text=_reply(actions), thinking="", thinking_source="none", truncated=False,
                             finish_reason="stop", prompt_tokens=100, completion_tokens=20, cached_tokens=None,
                             server_timings=None, latency_s=0.01, attempts=1, raw="{}")


def _labels(facts) -> str:
    return (facts.mode_state.text or "").upper()


def _pace(state) -> list:
    """Walk back and forth (two steps a turn) to meet a wild Pokémon."""
    state["pace"] = not state.get("pace")
    return [press("LEFT" if state["pace"] else "RIGHT", 2)]


def _common(facts, state) -> list | None:
    """Answers for screens every policy meets the same way, or None."""
    d = facts.mode_state.detail
    if d in ("dialog", "battle_message", "cutscene", "transition", "battle_busy", "battle_transition", "save_dialog",
             "battle_level_up", "battle_script"):
        return [press("A")]
    if d in ("yes_no", "battle_yes_no") or (d == "multichoice" and "> YES" in _labels(facts)):
        return [choose("YES")]
    return None


def _foe(facts) -> dict:
    battlers = (facts.data.get("battle") or {}).get("battlers") or []
    return next((b for b in battlers if b.get("side") == "opponent"), {})


def _mine(facts) -> dict:
    battlers = (facts.data.get("battle") or {}).get("battlers") or []
    return next((b for b in battlers if b.get("side") == "player"), {})


def defend(facts, state) -> list:
    """Meet a wild battle and never hurt the foe; send the next member when asked: a white-out."""
    d = facts.mode_state.detail
    if d == "free":
        return _pace(state)
    if d == "battle_action_menu":
        return [choose("FIGHT")]
    if d == "battle_move_menu":
        text = _labels(facts)
        return [choose(next((m for m in DEFENCE if m in text), "SPLASH"))]
    if d in ("party_menu", "battle_party_menu"):
        alive = [m for m in facts.data.get("party") or [] if isinstance(m, dict) and m.get("hp")]
        return [choose(alive[0]["nickname"]) if alive else press("A")]
    if d == "party_submenu":
        return [choose("SEND OUT" if "SEND OUT" in _labels(facts) else "SHIFT")]
    return _common(facts, state) or [press("A")]


def run_away(facts, state) -> list | None:
    """In a battle the policy does not want: run."""
    d = facts.mode_state.detail
    if d == "battle_action_menu":
        return [choose("RUN")]
    if d == "battle_move_menu":
        return [press("B")]
    return None


def parlyz(facts, state) -> list:
    d = facts.mode_state.detail
    if d == "free":
        return [press("START")]
    if d == "start_menu":
        return [choose("BAG")]
    if d == "bag":
        return [choose("PARLYZ HEAL")]
    if d == "bag_submenu":
        return [choose("USE")]
    if d == "party_menu":
        return [choose("WARTORTLE")]
    return run_away(facts, state) or _common(facts, state) or [press("B")]


def center(facts, state) -> list:
    d = facts.mode_state.detail
    if d == "free":
        if facts.location == "Route 4 - Pokémon Center 1F":
            if (facts.data["x"], facts.data["y"]) != (7, 4):
                return [{"walk_to": [7, 4]}]
            return [press("UP"), press("A")]
        return [{"go_to": "Route 4 - Pokémon Center 1F"}]
    return run_away(facts, state) or _common(facts, state) or [press("B")]


def catch(facts, state) -> list:
    """Weaken the foe with Rapid Spin (the weakest move) while it is above half HP, then throw balls."""
    d = facts.mode_state.detail
    if d == "free":
        return _pace(state)
    if d == "battle_action_menu":
        foe = _foe(facts)
        if foe.get("hp", 0) * 2 > foe.get("max_hp", 1):
            return [choose("FIGHT"), choose("RAPID SPIN")]
        return [choose("BAG"), choose("POKé BALL"), choose("USE")]
    if d == "battle_bag":
        return [choose("POKé BALL"), choose("USE")]
    if d == "battle_move_menu":
        return [choose("RAPID SPIN")]
    if d == "naming_screen":
        return [press("START"), press("A")]
    if "NICKNAME" in _labels(facts) and d in ("yes_no", "battle_yes_no", "multichoice"):
        return [choose("NO")]
    return _common(facts, state) or [press("A")]


def swap_train(facts, state) -> list:
    """Put Magikarp first in the field, then in each battle switch to Wartortle on the first turn and
    attack with Water Gun."""
    d = facts.mode_state.detail
    lead = next((m for m in facts.data.get("party") or [] if isinstance(m, dict) and m.get("state") == "ok"), {})
    if d == "free":
        if lead.get("species") != "Magikarp":
            return [press("START")]
        return _pace(state)
    if d == "start_menu":
        return [choose("POKéMON")] if lead.get("species") != "Magikarp" else [press("B")]
    if d == "battle_party_menu":
        return [choose("WARTORTLE")]
    if d == "party_menu":
        return [choose("MAGIKARP")] if lead.get("species") != "Magikarp" else [press("B")]
    if d == "party_submenu":
        return [choose("SHIFT")] if facts.mode == "battle" else [choose("SWITCH")]
    if d == "party_reorder":
        return [choose("WARTORTLE")]
    if d == "battle_action_menu":
        if _mine(facts).get("species") == "Magikarp":
            return [choose("POKéMON")]
        return [choose("FIGHT"), choose("WATER GUN")]
    if d == "battle_move_menu":
        return [choose("WATER GUN")]
    return _common(facts, state) or [press("A")]


POLICIES = {"H1": parlyz, "H2": center, "H3": catch, "H4": swap_train}
PASS = {"H1": "cured", "H2": "healed", "H3": "caught", "H4": "level_up:MAGIKARP"}


def _config(tmp_path, rom_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "bench_cfg.toml"
    cfg.write_text(
        f'[model]\nname = "oracle"\n[run]\nrom_path = "{rom_path}"\nruns_dir = "{tmp_path / "runs"}"\nbase_seed = 0\n'
        '[help]\npreset = "full"\nnotes = false\nknowledge_base = true\nreflection = false\npathfinder = true\n'
        'walk_around = true\n[prompt]\nmap_style = "rays"\n')
    return cfg


def play(tmp_path, rom_path, test_id, *, wipe=False, seed=1):
    from harness.__main__ import gen3_adapter_factory
    from harness.core.runlog import read_trial

    adapters = []

    def make(config):
        adapters.append(gen3_adapter_factory(config))
        return adapters[-1]

    job = bench.plan([str(_config(tmp_path, rom_path))], bench.pick_tests(test_id, None), seed)[-1]
    model = Oracle(POLICIES[test_id], adapters, wipe=wipe)
    runs = tmp_path / "runs"
    t0 = time.perf_counter()
    reason = bench.run_job(job, runs, model=model, adapter_factory=make, report=lambda line: None)
    took = time.perf_counter() - t0
    run = max((p for p in runs.iterdir() if p.is_dir() and not p.name.startswith(".")), key=lambda p: p.stat().st_mtime_ns)
    data = read_trial(run / "trial_1")
    print(f"{test_id} {'white-out' if wipe else 'pass'}: {reason} after {data.trial['turns_played']} turns, "
          f"{took:.1f} s; milestones {data.trial['milestones']}")
    return reason, data, model


@pytest.mark.parametrize("test_id", ["H1", "H2", "H3", "H4"])
def test_the_pass_condition_fires_when_the_skill_is_used(tmp_path, rom_path, test_id):
    reason, data, model = play(tmp_path, rom_path, test_id)
    assert reason == "passed", (reason, data.trial["milestones"], model.calls[-6:])
    assert PASS[test_id] in data.trial["milestones"] and "whited_out" not in data.trial["milestones"]
    assert data.trial["turns_played"] <= bench_table()[test_id].scenario.budget_turns


@pytest.mark.parametrize("test_id", ["H1", "H2", "H3", "H4"])
def test_a_white_out_fails_it(tmp_path, rom_path, test_id):
    reason, data, model = play(tmp_path, rom_path, test_id, wipe=True)
    assert reason == "failed" and "whited_out" in data.trial["milestones"], (reason, data.trial["milestones"], model.calls[-6:])
    assert PASS[test_id] not in data.trial["milestones"] or test_id in ("H1", "H2")   # a white-out heals and cures the party too; the fail is judged first
