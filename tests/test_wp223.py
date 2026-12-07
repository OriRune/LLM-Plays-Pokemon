"""WP2.23: a battle ended by Teleport, Roar or Whirlwind is told by whose move it was.

FireRed sets ``gBattleOutcome = B_OUTCOME_PLAYER_TELEPORTED`` (5) for every successful Teleport, whoever used
it (``BattleScript_EffectTeleport``), and for a Roar or Whirlwind of either side that ends a wild battle
(``BattleScript_SuccessForceOut``); ``B_OUTCOME_MON_TELEPORTED`` (10) is never set. The harness named 5
"teleported": the feedback said "the battle ended: you teleported away", the bench condition was
``battle_ran`` and the learned ledger counted it as the player running. In the local Qwen 4 game of Dec 6,
2026 (``runs/20261206-215512_*``, Route 25, turns 8449, 8495, 8498, 8543, 8660) a wild ABRA teleported away
five times and each read as the player's own Teleport.

``reader.OUTCOME_5`` names 5 by the sides of ``gBattlerAttacker`` and ``gBattlerTarget``, which the battle
keeps until the next one starts (Teleport targets its user; a force-out the other side).

Fixture ``tests/fixtures/wp223/abra_turn8660.state`` (with its adapter sidecar): that game at the start of
turn 8660, the battle menu against a wild Abra Lv 11 with ODDISH out. It was made by loading the trial's
``turn_008650`` checkpoint and replaying the logged actions of turns 8651 to 8659 through ``act`` (each gave
its logged feedback); turn 8660 as sent gave the logged feedback on the code before this package. The
player's Teleport, the player's Whirlwind and the foe's Roar are injected into ``gBattleMons`` on the same
state (every move slot, and for Roar the foe's level, since a force-out by a lower-level user may fail).
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from harness.core.interfaces import Button, Choose, Press
from harness.gen3 import party as P
from harness.gen3.learned import Learned
from harness.gen3.milestones import CONDITIONS, GameNow, MilestoneTracker, Reading
from harness.gen3.profiles import FIRERED_US_V10 as PROFILE
from harness.gen3.reader import OUTCOME_5, Reader
from tests.test_wp739 import wp739_old_words

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "tests" / "fixtures" / "wp223" / "abra_turn8660.state"
TELEPORT, WHIRLWIND, ROAR, SPLASH = 100, 18, 46, 150          # include/constants/moves.h


# --- no ROM ---------------------------------------------------------------------------------------------

class _Ram:
    def __init__(self, values: dict[int, int]):
        self.values = values

    def read8(self, address: int) -> int:
        return self.values.get(address, 0)


def _named(outcome: int, attacker: int, target: int) -> str:
    sym = PROFILE.symbol
    ram = _Ram({sym("gBattleOutcome"): outcome, sym("gBattlerAttacker"): attacker, sym("gBattlerTarget"): target})
    return Reader(ram, PROFILE).last_battle_outcome()


@pytest.mark.parametrize("attacker, target, name", [
    (0, 0, "teleported"), (1, 1, "mon teleported"), (1, 0, "blown away"), (0, 1, "mon blown away"),
    (2, 2, "teleported"), (3, 3, "mon teleported"), (3, 2, "blown away"), (2, 3, "mon blown away"),
])
def test_outcome_5_is_named_by_whose_move_ended_the_battle(attacker, target, name):
    assert _named(5, attacker, target) == name


def test_other_outcomes_do_not_look_at_the_battlers():
    assert _named(4, 1, 1) == "ran" and _named(6, 0, 0) == "mon fled" and _named(1, 1, 1) == "won"
    assert set(OUTCOME_5.values()) == {"teleported", "mon teleported", "blown away", "mon blown away"}


def _now(battle: bool = False, outcome: str = "none") -> Reading:
    return Reading((), GameNow((3, 0), "MAP_ROUTE25", battle, outcome, ((10, 20),)))


@pytest.mark.parametrize("outcome, expected, not_expected", [
    ("teleported", "battle_ran", "battle_fled"), ("mon blown away", "battle_ran", "battle_fled"),
    ("mon teleported", "battle_fled", "battle_ran"), ("blown away", "battle_fled", "battle_ran"),
])
def test_the_foe_leaving_is_battle_fled_and_the_player_leaving_battle_ran(outcome, expected, not_expected):
    t = MilestoneTracker()
    t.watch(CONDITIONS)
    t.reset(_now(battle=True))
    got = t.update(_now(outcome=outcome))
    assert "battle_ended" in got and expected in got and not_expected not in got


def _ledger_after(outcome: str) -> Learned:
    led = Learned()
    led._battle = {"trainer": False, "place": "Route 25", "foes": ["Abra"], "act": 1}
    led._end_battle(outcome, 2)
    return led


@pytest.mark.parametrize("outcome, key", [
    ("teleported", "ran"), ("ran", "ran"), ("mon teleported", "foe fled"), ("mon fled", "foe fled"),
    ("blown away", "other"), ("mon blown away", "other"),
])
def test_the_ledger_counts_the_foe_leaving_apart_from_the_player_running(outcome, key):
    led = _ledger_after(outcome)
    assert led.battles["wild"] == {key: 1} and led.foes["Abra"].wild == {key: 1}


def test_old_words_map_every_new_ending_back_to_the_logged_one():
    old = "Chose FIGHT: the move list opened, then chose ABSORB: the battle ended: you teleported away."
    for new in ("the wild Abra teleported away", "the wild Abra blew your Oddish out of the battle",
                "your Oddish blew the wild Abra away", "you teleported away"):
        assert wp739_old_words(f"Chose FIGHT: the move list opened, then chose ABSORB: the battle ended: {new}.") == old


# --- the real game --------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.load_checkpoint(STATE)
    a.watch_milestones(["battle_ended", "battle_ran", "battle_fled", "battle_won"])
    return a


def _moves(bridge, a, battler: int, move: int) -> None:
    base = a.profile.symbol("gBattleMons") + battler * P.BATTLE_MON_SIZE
    for i in range(4):
        bridge.write16(base + P.BM_MOVES + 2 * i, move)
        bridge.write8(base + P.BM_PP + i, 10)


def _ended(a) -> tuple[str, set[str]]:
    return a.executor.facts()[0].snapshot.last_battle_outcome, set(a.milestones())


LOGGED_8660 = "Chose FIGHT: the move list opened, then chose ABSORB: the battle ended: you teleported away."


@pytest.mark.rom
def test_rom_the_wild_abra_teleporting_away_is_its_own_doing(bridge):
    a = _adapter(bridge)
    a.observe()
    r = a.act([Choose("FIGHT"), Choose("ABSORB")], auto_advance_text=True)     # turn 8660 as the run sent it
    assert r.seen_text[-2:] == ("Wild ABRA used\nTELEPORT!", "Wild ABRA fled from\nbattle!")   # the game's text
    assert r.feedback == ("Chose FIGHT: the move list opened, then chose ABSORB: the battle ended: the wild Abra "
                          "teleported away.")
    assert wp739_old_words(r.feedback) == LOGGED_8660
    outcome, reached = _ended(a)
    assert outcome == "mon teleported"
    assert {"battle_ended", "battle_fled"} <= reached and not reached & {"battle_ran", "battle_won"}
    assert a.learned.battles["wild"].get("foe fled") and "ran" not in a.learned.battles["wild"]


@pytest.mark.rom
def test_rom_the_players_own_teleport_still_reads_you_teleported_away(bridge):
    a = _adapter(bridge)
    _moves(bridge, a, 0, TELEPORT)
    _moves(bridge, a, 1, SPLASH)
    a.observe()
    r = a.act([Choose("FIGHT"), Press(Button.A)], auto_advance_text=True)
    assert r.seen_text[-2:] == ("ODDISH used\nTELEPORT!", "ODDISH fled from\nbattle!")
    assert r.feedback == "Chose FIGHT: the move list opened, then the battle ended: you teleported away."
    outcome, reached = _ended(a)
    assert outcome == "teleported" and "battle_ran" in reached and "battle_fled" not in reached


@pytest.mark.rom
def test_rom_the_players_whirlwind_blows_the_wild_pokemon_away(bridge):
    a = _adapter(bridge)
    _moves(bridge, a, 0, WHIRLWIND)
    _moves(bridge, a, 1, SPLASH)
    a.observe()
    r = a.act([Choose("FIGHT"), Press(Button.A)], auto_advance_text=True)
    assert r.seen_text[-1] == "ODDISH used\nWHIRLWIND!"         # the game prints nothing after it
    assert r.feedback == "Chose FIGHT: the move list opened, then the battle ended: your Oddish blew the wild Abra away."
    outcome, reached = _ended(a)
    assert outcome == "mon blown away" and "battle_ran" in reached and "battle_fled" not in reached


@pytest.mark.rom
def test_rom_a_wild_roar_blows_the_players_pokemon_out(bridge):
    a = _adapter(bridge)
    _moves(bridge, a, 1, ROAR)
    # TryDoForceSwitchOut: a user at or above the target's level always succeeds (ODDISH is above Abra's 11)
    bridge.write8(a.profile.symbol("gBattleMons") + P.BATTLE_MON_SIZE + P.BM_LEVEL, 60)
    a.observe()
    r = a.act([Choose("FIGHT"), Press(Button.A)], auto_advance_text=True)
    assert r.seen_text[-1] == "Wild ABRA used\nROAR!"
    assert r.feedback == ("Chose FIGHT: the move list opened, then the battle ended: the wild Abra blew your Oddish "
                          "out of the battle.")
    outcome, reached = _ended(a)
    assert outcome == "blown away" and "battle_fled" in reached and "battle_ran" not in reached
    # the battlers that tell it apart are kept after the battle, also after walking
    bridge.set_keys([])
    bridge.step(600)
    a.act([Press(Button.DOWN)], auto_advance_text=True)
    assert a.executor.facts()[0].snapshot.last_battle_outcome == "blown away"
