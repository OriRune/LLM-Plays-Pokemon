"""WP7.68: four battle-text faults of the Dec 9, 2026 audit of the GPT-6 Luna and GPT-6.1 Terra games
(``runs/20261209-091820_gpt-6-luna_resume_full``, ``runs/20261209-091820_gpt-6.1-terra_resume_full``, played on
3011abb), each reproduced through ``act`` from the run's checkpoints first (every replayed turn gave its logged
feedback).

1. GH1: in Pokémon Tower without the Silph Scope the game shows "GHOST Lv16" and says "Darn! The GHOST can't be
   ID'd!", but the result read "a battle started (wild Gastly Lv 16)" and the facts "Opponent (wild): Gastly Lv 16"
   (Luna T13038 and 32 more starts; the model then reasoned about Cubone and Marowak). Now the foe is read as the
   screen shows it (``party.unidentified_ghost`` / ``mask_ghost``): "GHOST", its level and HP, nothing of its kind.
2. GH2: "VENUSAUR is too scared to move!" was told as "chose RAZOR LEAF and the turn played out" (T13039, T13067
   and 22 more). Now "chose RAZOR LEAF, but VENUSAUR was too scared to move, and the turn played out" (WP2.21's
   way: ``BattleScript_TooScaredToMove`` while the player's battler attacks).
3. WH1: the player sent out VENUSAUR, then the foe's Whirlwind dragged a DIGLETT in: "sent out DIGLETT in place of
   DIGLETT" (T12277); at T12259 the drag brought back the very DIGLETT switched out, and the switch read "chose
   SHIFT: battle text appeared". Now the switch names what the player sent out, a sentence says what the foe's move
   dragged out, and a name two party members share gets the party member number.
4. FI1: a foe trainer's item was told only by the net HP: "Foe Tentacruel HP 5%→72%" after a Hyper Potion (Terra
   T15959), "Foe Dewgong HP 12%→11%" after a Full Restore (T16045). Now "COOLTRAINER COLBY used Hyper Potion on
   Tentacruel at the start of the turn."

Fixtures (``tests/fixtures/wp768/``, each sidecar without ``transcript``, ``clues``, ``events``, ``learned`` and
``exploration``), saved before acting on the turn named: ``luna_ghost_turn13038`` and ``luna_ghost_turn13039``
(``turn_013000`` replayed), ``luna_whirlwind_turn12259`` and ``luna_whirlwind_turn12277`` (``turn_012250``),
``terra_item_turn15959`` (``event_015943_stall``) and ``terra_item_turn16045`` (``event_016042_before_boss``).
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import Button, Choose, Press, WalkTo
from harness.gen3.actions import member_name
from harness.gen3.party import (BATTLE_TYPE_GHOST, BATTLE_TYPE_GHOST_UNVEILED, GHOST_LINE, Battler, mask_ghost,
                                opponent_line, unidentified_ghost)

FIX = Path(__file__).resolve().parent / "fixtures" / "wp768"

SCARED = "chose RAZOR LEAF, but VENUSAUR was too scared to move, and the turn played out"
GET_OUT = "GHOST: Get out…… Get out……"


def _battler(**kw) -> Battler:
    base = dict(battler=1, position=1, side="opponent", party_slot=0, absent=False, species_id=92, species="Gastly",
                nickname="GHOST", level=16, hp=38, max_hp=38, hp_percent=100, status=0, status_names=(),
                sleep_turns=None, status2=0, stats={}, stat_stages={}, types=("Ghost", "Poison"), type_ids=(7, 3),
                moves=(), ability_id=26, ability="Levitate", ability_slot=0, held_item_id=0, held_item=None,
                experience=0, friendship=70, pp_bonuses=0, personality=1, ot_id=2, is_egg=False)
    base.update(kw)
    return Battler(**base)


# --- without the emulator -------------------------------------------------------------------------

def test_a_ghost_is_unidentified_only_without_the_scope_and_on_the_foes_side():
    b = _battler()
    assert unidentified_ghost(BATTLE_TYPE_GHOST, b)
    assert not unidentified_ghost(BATTLE_TYPE_GHOST | BATTLE_TYPE_GHOST_UNVEILED, b)     # "The GHOST was MAROWAK!"
    assert not unidentified_ghost(0, b)
    assert not unidentified_ghost(BATTLE_TYPE_GHOST, replace(b, side="player"))
    assert not unidentified_ghost(BATTLE_TYPE_GHOST, replace(b, nickname="GASTLY"))


def test_a_masked_ghost_keeps_only_what_the_screen_shows():
    m = mask_ghost(_battler())
    assert (m.species, m.species_id, m.types, m.moves, m.ability, m.ghost) == ("GHOST", 0, (), (), "", True)
    assert (m.level, m.hp, m.max_hp, m.personality) == (16, 38, 38, 1)
    assert opponent_line(m) == f"Opponent: GHOST Lv 16, HP 100%, {GHOST_LINE}"
    assert m.to_json()["ghost"] is True and "Gastly" not in str(m.to_json())


def test_a_battler_that_is_no_ghost_has_no_ghost_key_so_older_logs_still_compare():
    assert "ghost" not in _battler(nickname="GASTLY").to_json()


def test_a_shared_name_gets_the_party_member_number():
    party = [SimpleNamespace(usable=True, nickname=n) for n in ("VENUSAUR", "DIGLETT", "DIGLETT")]
    assert member_name("DIGLETT", 2, party) == "DIGLETT (party member 3)"
    assert member_name("VENUSAUR", 0, party) == "VENUSAUR"


# --- through act ------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, name: str):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.load_checkpoint(FIX / f"{name}.state")
    return a


@pytest.mark.rom
def test_rom_a_ghost_battle_starts_with_the_ghost_named_as_the_game_names_it(bridge):
    a = _adapter(bridge, "luna_ghost_turn13038")
    r = a.act([WalkTo(9, 9)], auto_advance_text=True)            # turn 13038 as the run sent it (its A not run)
    assert r.feedback.startswith("Walked 11 of 13 steps toward (9,9), then a battle started (wild GHOST Lv 16).")
    # was "(wild Gastly Lv 16)"
    assert r.seen_text == ("The GHOST appeared!", "Darn!\nThe GHOST can't be ID'd!", "Go! VENUSAUR!")
    o = a.observe()
    assert "Opponent (wild): GHOST Lv 16, HP 100%, the game cannot identify it" in o.facts_text.split("\n")
    foe = next(b for b in o.facts["battle"]["battlers"] if b["side"] == "opponent")
    assert (foe["species"], foe["species_id"], foe["types"], foe["moves"], foe["ghost"]) == ("GHOST", 0, [], [], True)
    assert [m.name for m in o.opposing] == ["GHOST"]
    texts = [getattr(o, f) for f in ("facts_text", "dialog_text", "map_text", "explored_text", "events_text")]
    assert not any("astly" in t for t in texts if isinstance(t, str))


@pytest.mark.rom
@pytest.mark.parametrize("actions, auto, feedback", [
    ([Choose("FIGHT"), Choose("RAZOR LEAF")], True, f"Chose FIGHT: the move list opened, then {SCARED}."),
    ([Press(Button.A), Press(Button.A)], False,
     f"Pressed A x2: the move list opened, cursor on RAZOR LEAF, then {SCARED}."),
])
def test_rom_too_scared_to_move_is_told(bridge, actions, auto, feedback):
    a = _adapter(bridge, "luna_ghost_turn13039")
    r = a.act(actions, auto_advance_text=auto)
    assert r.feedback == feedback          # was "... then chose RAZOR LEAF and the turn played out."
    assert r.seen_text == ("VENUSAUR is too scared to move!", GET_OUT)      # the GHOST's turn is in the text seen
    assert r.details["not_used"][0]["why"] == "scared"


@pytest.mark.rom
def test_rom_running_from_the_ghost_asks_for_no_reflection_about_something_new(bridge):
    a = _adapter(bridge, "luna_ghost_turn13039")
    a._battle_watch.reset()                # nothing fought yet: a Gastly read as itself would be new
    a.act([Choose("FIGHT"), Choose("RAZOR LEAF")], auto_advance_text=True)
    r = a.act([Choose("RUN")], auto_advance_text=True)
    assert "got away from the battle" in r.feedback
    assert r.reflect is None
    assert 92 not in a._battle_watch.fought          # SPECIES_GASTLY was never shown
    o = a.observe()
    assert "astly" not in o.facts_text


@pytest.mark.rom
@pytest.mark.parametrize("auto, feedback", [
    (True, "Chose POKéMON: the Pokémon list opened, then chose VENUSAUR: a Pokémon submenu opened, then sent out "
           "VENUSAUR in place of DIGLETT (party member 6), then battle text appeared. The text was advanced for you "
           "(4 boxes), and now the battle menu is open. Foe Pidgey's WHIRLWIND dragged out DIGLETT (party member 4) "
           "in place of VENUSAUR."),
    (False, "Chose POKéMON: the Pokémon list opened, then chose VENUSAUR: a Pokémon submenu opened, then sent out "
            "VENUSAUR in place of DIGLETT (party member 6), then battle text appeared. Foe Pidgey's WHIRLWIND dragged "
            "out DIGLETT (party member 4) in place of VENUSAUR."),
])
def test_rom_a_switch_undone_by_whirlwind_says_both(bridge, auto, feedback):
    a = _adapter(bridge, "luna_whirlwind_turn12277")
    r = a.act([Choose("POKéMON"), Choose("VENUSAUR Lv57 HP 175/185"), Choose("SHIFT")], auto_advance_text=auto)
    assert r.feedback == feedback          # was "... then sent out DIGLETT in place of DIGLETT, then battle text ..."
    assert "Foe PIDGEY used\nWHIRLWIND!" in r.seen_text


@pytest.mark.rom
def test_rom_whirlwind_that_brings_back_the_pokemon_switched_out(bridge):
    a = _adapter(bridge, "luna_whirlwind_turn12259")
    r = a.act([Choose("POKéMON"), Choose("DIGLETT Lv18 HP 37/37"), Choose("SHIFT")], auto_advance_text=True)
    assert r.feedback == (       # was "... then chose SHIFT: battle text appeared. ..."
        "Chose POKéMON: the Pokémon list opened, then chose DIGLETT: a Pokémon submenu opened, then sent out DIGLETT "
        "(party member 6) in place of DIGLETT (party member 5), then battle text appeared. The text was advanced for "
        "you (4 boxes), and now the battle menu is open. Foe Pidgey's WHIRLWIND dragged out DIGLETT (party member 5) "
        "in place of DIGLETT (party member 6).")
    assert r.seen_text[-1] == "DIGLETT was\ndragged out!"


@pytest.mark.rom
@pytest.mark.parametrize("name, actions, feedback", [
    ("terra_item_turn15959", [Choose("FIGHT"), Choose("CUT")],
     "Chose FIGHT: the move list opened, then chose CUT and the turn played out. COOLTRAINER COLBY used Hyper Potion "
     "on Tentacruel at the start of the turn. Foe Tentacruel HP 5%→72%."),
    ("terra_item_turn16045", [Choose("FIGHT"), Choose("RAZOR LEAF")],
     "Chose FIGHT: the move list opened, then chose RAZOR LEAF and the turn played out. ELITE FOUR LORELEI used "
     "Full Restore on Dewgong at the start of the turn. Foe Dewgong HP 12%→11%."),
])
@pytest.mark.parametrize("auto", [True, False])
def test_rom_a_foe_trainers_item_is_told(bridge, name, actions, feedback, auto):
    a = _adapter(bridge, name)
    r = a.act(actions, auto_advance_text=auto)
    assert r.feedback == feedback          # was only the HP change
    assert r.seen_text[0].endswith(("used HYPER POTION!", "used FULL RESTORE!"))
    [d] = r.details["foe_turn"]              # logged for audits
    assert d["kind"] == "item" and d["item"] in ("Hyper Potion", "Full Restore")


@pytest.mark.rom
def test_rom_a_turn_with_no_foe_item_says_nothing_of_one(bridge):
    a = _adapter(bridge, "terra_item_turn15959")
    a.act([Choose("FIGHT"), Choose("CUT")], auto_advance_text=True)
    r = a.act([Choose("FIGHT"), Choose("CUT")], auto_advance_text=True)
    assert "used Hyper Potion" not in r.feedback and "dragged out" not in r.feedback
