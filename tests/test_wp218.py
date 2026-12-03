"""WP2.18: the facts say how long each party member has had its status condition (``conditions.py``).

In the 12B's 3,083-turn game (``runs/20261203-053515_gemma-4-12b-it-qat-q4_0_resume_full`` and the runs it
resumed from) Wartortle was paralysed on 64% of the turns, in stretches of 93 to 503 turns, and the model
wrote of it as new. The facts now give the age only: ``paralysis (since 312 turns ago)``, never what the
condition does or how it ends.

Fixtures in ``tests/fixtures/wp218/`` (rebuilt by ``python -m tests.test_wp218``, which replays the logged
actions of the source runs from their checkpoints through the adapter; each sidecar is cut to what the
adapter needs to load: milestones, settle, the event log's clock and ``status_ages``):

- ``paras_battle.state``: the 12B game at turn 2845, Mt. Moon B2F, a wild Paras battle at the action menu,
  Wartortle not paralysed yet. The logged turn 2845 paralyses it; 2846 to 2849 win the battle.
- ``magikarp_whiteout.state``: the same game at turn 3122, Mt. Moon B1F, Wartortle fainted, Magikarp
  paralysed in the act before (``status_ages`` known, act 2658). Turns 3122 to 3124 end in a white-out.
- ``nurse_heal.state``: the Qwen 3.8 game (``runs/20261129-013156_qwen3.8-flash-next-unsloth-ud-q4_k_xl_resume_full``)
  at turn 1365, Viridian City's Pokémon Center, Charmander paralysed 31 turns earlier by a Pikachu in
  Viridian Forest. Turns 1365 and 1366 talk to the nurse and answer YES.
"""
from __future__ import annotations

import json
import shutil
import types
from pathlib import Path

import pytest

from harness.gen3.conditions import Since, StatusClock, ago_text, kind_of
from harness.gen3.party import party_line

FX = Path(__file__).resolve().parent / "fixtures" / "wp218"


# ---- the clock, on made-up party members ---------------------------------------------------------------


def _mon(personality, status=(), state="ok", ot_id=7, slot=0):
    return types.SimpleNamespace(personality=personality, ot_id=ot_id, status_names=tuple(status), state=state,
                                 slot=slot)


def test_a_condition_seen_to_start_is_dated_from_that_act():
    clock = StatusClock()
    clock.see([_mon(1), _mon(2)], 10)
    clock.see([_mon(1, ["paralysis"]), _mon(2)], 11)
    assert clock.ages(11) == {(1, 7): "since 1 turn ago"}
    clock.see([_mon(2), _mon(1, ["paralysis"])], 40)     # the party menu reordered them: the age stays
    assert clock.ages(40) == {(1, 7): "since 30 turns ago"}


def test_a_condition_already_there_at_the_first_reading_says_at_least():
    clock = StatusClock()
    clock.see([_mon(1, ["poison"])], 0)
    assert clock.ages(0) == {(1, 7): "since at least 1 turn ago"}
    assert clock.ages(12) == {(1, 7): "since at least 13 turns ago"}
    clock.see([_mon(1, ["poison"]), _mon(3, ["paralysis"])], 12)    # caught while paralysed: start unknown
    assert clock.ages(12)[(3, 7)] == "since at least 1 turn ago"


def test_it_ends_when_the_condition_clears_changes_kind_or_the_member_leaves():
    clock = StatusClock()
    clock.see([_mon(1), _mon(2)], 1)
    clock.see([_mon(1, ["poison"]), _mon(2, ["sleep"])], 2)
    clock.see([_mon(1, ["bad poison"]), _mon(2, ["sleep"])], 5)        # another kind: a new age
    assert clock.ages(5) == {(1, 7): "since 1 turn ago", (2, 7): "since 4 turns ago"}
    clock.see([_mon(1, ["bad poison"]), _mon(2)], 6)                   # woke up
    assert set(clock.ages(6)) == {(1, 7)}
    clock.see([_mon(2, ["sleep"])], 9)                                 # 1 left the party; 2 asleep again
    assert clock.ages(9) == {(2, 7): "since 1 turn ago"}
    clock.see([_mon(2), _mon(1, ["bad poison"])], 10)                  # 1 back: seen again with no start
    assert clock.ages(10) == {(1, 7): "since at least 1 turn ago"}


def test_an_unreadable_slot_changes_nothing():
    clock = StatusClock()
    clock.see([_mon(1), _mon(2)], 1)
    clock.see([_mon(1, ["burn"]), _mon(2, ["freeze"])], 2)
    clock.see([_mon(1, ["burn"]), _mon(2, state="bad_checksum")], 3)   # mid-update: not cleared, not gone
    assert set(clock.ages(3)) == {(1, 7), (2, 7)}


def test_the_sidecar_round_trip_and_an_old_sidecar():
    clock = StatusClock()
    clock.see([_mon(0xDEADBEEF, ot_id=0x12345678)], 4)
    clock.see([_mon(0xDEADBEEF, ["paralysis"], ot_id=0x12345678)], 5)
    data = json.loads(json.dumps(clock.to_json()))
    assert data == {"deadbeef:12345678": {"kind": "paralysis", "act": 5, "known": True}}
    other = StatusClock()
    other.load_json(data)
    other.see([_mon(0xDEADBEEF, ["paralysis"], ot_id=0x12345678)], 300)
    assert other.ages(300) == {(0xDEADBEEF, 0x12345678): "since 296 turns ago"}
    old = StatusClock()
    old.load_json(None)                                                # a sidecar from before WP2.18
    old.see([_mon(0xDEADBEEF, ["paralysis"], ot_id=0x12345678)], 300)
    assert old.ages(300) == {(0xDEADBEEF, 0x12345678): "since at least 1 turn ago"}
    old.load_json({"bad": {"kind": "x"}, "1:2": {"act": 3}})           # unreadable entries are skipped
    assert old.entries == {}


def test_the_words():
    assert kind_of(("sleep",)) == "sleep" and kind_of(()) == ""
    assert ago_text(10, 10) == "1 turn ago" and ago_text(10, 3) == "8 turns ago"
    assert Since("paralysis", 3, False).text(10) == "since at least 8 turns ago"


def test_the_party_line_puts_the_age_in_the_status_parentheses():
    from harness.gen3.party import MoveSlot, PartyMon
    mon = PartyMon(slot=0, state="ok", checksum_valid=True, personality=1, ot_id=2, level=30, hp=84, max_hp=86,
                   status=0x40, status_names=("paralysis",), sleep_turns=None, stats={}, species_id=8,
                   species="Wartortle", nickname="WARTORTLE", moves=(MoveSlot(55, "Water Gun", 20, 25),))
    assert party_line(mon) == "Wartortle Lv 30, HP 84/86, paralysis, Water Gun 20/25"
    assert party_line(mon, status_age="since 3 turns ago") == \
        "Wartortle Lv 30, HP 84/86, paralysis (since 3 turns ago), Water Gun 20/25"
    asleep = PartyMon(**{**mon.__dict__, "status": 2, "status_names": ("sleep",), "sleep_turns": 2})
    assert party_line(asleep, status_age="since 1 turn ago") == \
        "Wartortle Lv 30, HP 84/86, sleep (2 turns left, since 1 turn ago), Water Gun 20/25"


# ---- the real game, through act ------------------------------------------------------------------------

GEMMA = "20261203-053515_gemma-4-12b-it-qat-q4_0_resume_full"
QWEN = "20261129-013156_qwen3.8-flash-next-unsloth-ud-q4_k_xl_resume_full"

# the logged actions of the turns the tests play, as the runs sent them
PARAS = {2845: [{"choose": "FIGHT"}, {"choose": "Water Gun"}], 2846: [{"choose": "FIGHT"}, {"choose": "Withdraw"}],
         2847: [{"choose": "FIGHT"}], 2848: [{"choose": "WITHDRAW"}],
         2849: [{"choose": "FIGHT"}, {"choose": "Water Gun"}], 2850: [{"button": "UP", "count": 1}]}
WHITEOUT = {3122: [{"choose": "FIGHT"}], 3123: [{"choose": "SPLASH"}],
            3124: [{"choose": "FIGHT"}, {"choose": "SPLASH"}]}
NURSE = {1365: [{"button": "UP", "count": 5}, {"button": "A", "count": 1}], 1366: [{"button": "A", "count": 1}]}


def _actions(items):
    from harness.core.reply import parse_reply
    reply = json.dumps({"reasoning": "-", "actions": items})
    return list(parse_reply(reply, pathfinder=True, menu_choice=True).presses)


def _adapter(rom_path, gemma=True):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    if gemma:
        return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)
    return Gen3Adapter(MgbaBridge(rom_path))


def _act(adapter, items, gemma=True):
    from harness.core.interfaces import WalkAround
    kw = {"walk_around": WalkAround(2.0, 4)} if gemma else {}
    return adapter.act(_actions(items), auto_advance_text=True, **kw)


def _status_lines(obs):
    return [line for line in obs.facts_text.splitlines() if "since" in line]


@pytest.mark.rom
def test_a_paralysis_that_starts_in_battle_lasts_after_it_and_survives_a_checkpoint(rom_path, tmp_path):
    ad = _adapter(rom_path)
    ad.resume(FX / "paras_battle.state")
    obs = ad.observe()
    assert obs.mode == "battle" and _status_lines(obs) == []
    _act(ad, PARAS[2845])
    obs = ad.observe()
    assert obs.mode == "battle"
    assert _status_lines(obs) == ["1. Wartortle Lv 30, HP 84/86, paralysis (since 1 turn ago), Rapid Spin 40/40, "
                                  "Water Gun 20/25, Bubble 30/30, Withdraw 40/40"]
    assert "Your active Pokémon: Wartortle (party member 1, below)" in obs.facts_text   # every fact once
    for turn in (2846, 2847, 2848, 2849):
        _act(ad, PARAS[turn])
    obs = ad.observe()
    assert obs.mode == "overworld"
    assert _status_lines(obs) == ["1. Wartortle Lv 30, HP 84/86, paralysis (since 5 turns ago), Rapid Spin 40/40, "
                                  "Water Gun 19/25, Bubble 30/30, Withdraw 39/40"]
    assert "cure" not in obs.facts_text.lower() and "Pokémon Center" not in obs.facts_text
    path = tmp_path / "turn.state"
    ad.save_checkpoint(path)
    saved = json.loads(Path(str(path) + ".adapter.json").read_text())["status_ages"]
    assert list(saved.values()) == [{"kind": "paralysis", "act": ad.events.acts - 4, "known": True}]
    again = _adapter(rom_path)
    again.load_checkpoint(path)
    assert _status_lines(again.observe()) == _status_lines(obs)
    _act(again, PARAS[2850])
    assert "paralysis (since 6 turns ago)" in again.observe().facts_text


@pytest.mark.rom
def test_a_white_out_clears_it(rom_path):
    ad = _adapter(rom_path)
    ad.resume(FX / "magikarp_whiteout.state")
    obs = ad.observe()
    assert _status_lines(obs) == ["2. Magikarp Lv 5, HP 9/17, paralysis (since 1 turn ago), Splash 38/40"]
    assert "1. Wartortle Lv 31, HP 0/89, fainted, Protect" in obs.facts_text     # the faint cleared its paralysis
    for turn in (3122, 3123, 3124):
        _act(ad, WHITEOUT[turn])
    obs = ad.observe()
    assert obs.location == "Route 4 - Pokémon Center 1F"
    assert _status_lines(obs) == [] and "paralysis" not in obs.facts_text
    assert ad.status_clock.entries == {}


@pytest.mark.rom
def test_an_old_sidecar_says_at_least(rom_path, tmp_path):
    for name in ("magikarp_whiteout.state",):
        shutil.copy(FX / name, tmp_path / name)
        data = json.loads((FX / (name + ".adapter.json")).read_text())
        del data["status_ages"]
        (tmp_path / (name + ".adapter.json")).write_text(json.dumps(data))
    ad = _adapter(rom_path)
    ad.resume(tmp_path / "magikarp_whiteout.state")
    assert _status_lines(ad.observe()) == ["2. Magikarp Lv 5, HP 9/17, paralysis (since at least 1 turn ago), "
                                           "Splash 38/40"]
    _act(ad, WHITEOUT[3122])
    assert "paralysis (since at least 2 turns ago)" in ad.observe().facts_text
    fresh = _adapter(rom_path)
    fresh.resume(FX / "magikarp_whiteout.state", keep_memory=False)    # the clock starts again
    assert "paralysis (since at least 1 turn ago)" in fresh.observe().facts_text


@pytest.mark.rom
def test_the_nurse_clears_it(rom_path):
    ad = _adapter(rom_path, gemma=False)
    ad.resume(FX / "nurse_heal.state")
    obs = ad.observe()
    assert _status_lines(obs) == ["1. Charmander Lv 14, HP 32/39, paralysis (since 31 turns ago), Scratch 34/35, "
                                  "Growl 39/40, Ember 0/25, Metal Claw 26/35"]
    _act(ad, NURSE[1365], gemma=False)
    obs = ad.observe()
    assert obs.facts["mode_detail"] == "multichoice" and "paralysis (since 32 turns ago)" in obs.facts_text
    result = _act(ad, NURSE[1366], gemma=False)
    assert "HP 32→39/39" in result.feedback
    obs = ad.observe()
    assert obs.location == "Viridian City - Pokémon Center 1F"
    assert _status_lines(obs) == [] and "paralysis" not in obs.facts_text


# ---- rebuilding the fixtures ---------------------------------------------------------------------------


def _build(rom_path, run, start, turn, name, gemma=True):
    """Replay ``run``'s logged actions from its turn-``start`` checkpoint to the observation of ``turn``, then
    save it as ``name`` with a cut-down sidecar."""
    from harness.core.runlog import read_trial
    root = Path(__file__).resolve().parent.parent / "runs" / run / "trial_1"
    records = {r.turn: r for r in read_trial(root).records}
    ad = _adapter(rom_path, gemma)
    ad.resume(root / "checkpoints" / f"turn_{start:06d}.state")
    from harness.core.interfaces import WalkAround
    kw = {"walk_around": WalkAround(2.0, 4)} if gemma else {}
    for t in range(start + 1, turn):
        ad.observe()
        rec = records[t]
        if not rec.skipped:
            ad.act(list(rec.actions), auto_advance_text=True, **kw)
    ad.observe()
    FX.mkdir(parents=True, exist_ok=True)
    path = FX / name
    ad.save_checkpoint(path)
    side = Path(str(path) + ".adapter.json")
    data = json.loads(side.read_text())
    keep = {k: data[k] for k in ("version", "milestones_at_start", "milestones_reached", "settled", "settle_how",
                                 "status_ages")}
    keep["events"] = {"acts": data["events"]["acts"], "events": []}
    side.write_text(json.dumps(keep, indent=1) + "\n")
    print(name, keep["events"]["acts"], keep["status_ages"])


def build_fixtures() -> None:
    import os
    rom = Path(os.environ.get("POKEMON_ROM", Path(__file__).resolve().parent.parent / "Pokemon Fire Red.gba"))
    _build(rom, GEMMA, 2800, 2845, "paras_battle.state")
    _build(rom, GEMMA, 3100, 3122, "magikarp_whiteout.state")
    _build(rom, QWEN, 1300, 1365, "nurse_heal.state", gemma=False)


if __name__ == "__main__":
    build_fixtures()
