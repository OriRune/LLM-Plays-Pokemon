"""WP2.15: the party menu and switching, as the model is told about them.

From a log audit of the Nov 29, 2026 run (turn numbers in the comments): about 30 turns were lost
in the party menu. After SWITCH the menu text did not change (the cursor is ``gPartyMenu.slotId2``
then, and the reader read ``slotId``), a swap or a cancel was reported as "nothing changed"; in
battle the game keeps ``gPlayerParty`` in the menu's order while the menu is open, so the facts'
party list reordered itself and the battle lines said "not available yet"; a switch was reported
only as "the turn played out".

The ROM tests play states from that run's checkpoints (``tests/fixtures/party_menu/``, see the
README there) through ``Gen3Adapter.act`` and check the exact lines; each was compared with the
frame when it was written.
"""
from __future__ import annotations

import dataclasses
import struct
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press
from harness.gen3.facts import _menu_order_text, fingerprint, mode_words
from harness.gen3.mode import ModeState
from harness.gen3.party import (PARTY_MENU_TYPE, SUMMARY_SAVED_CALLBACK, battle_menu_order)
from harness.gen3.profiles import FIRERED_US_V10 as PROFILE

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "party_menu"
A, B, UP, DOWN, LEFT, RIGHT, START = (Button.A, Button.B, Button.UP, Button.DOWN, Button.LEFT,
                                      Button.RIGHT, Button.START)
KEYS = ("UP and DOWN go through the list in order and wrap around: "
        "the one on the left, the right column from the top, then CANCEL.")


# --- without the ROM ------------------------------------------------------------------------

class FakeBridge:
    def __init__(self, regions):
        self.regions = regions

    def read_range(self, address, length):
        for start, blob in self.regions.items():
            if start <= address and address + length <= start + len(blob):
                return blob[address - start:address - start + length]
        raise AssertionError(f"nothing at {address:#x}+{length}")

    def read8(self, address):
        return self.read_range(address, 1)[0]

    def read32(self, address):
        return int.from_bytes(self.read_range(address, 4), "little")


def _fake(menu_type, callback2, order=b"\x21\x03\x45", saved=None):
    sym = PROFILE.symbol
    menu = bytearray(0x14)
    menu[PARTY_MENU_TYPE] = menu_type | (1 << 4)     # layout bits above the type are ignored
    regions = {sym("gPartyMenu"): bytes(menu),
               sym("gMain"): struct.pack("<II", 0, sym(callback2) | 1),
               sym("gBattlePartyCurrentOrder"): order}
    if saved is not None:
        summary = 0x02030000
        regions[sym("sMonSummaryScreen")] = struct.pack("<I", summary)
        regions[summary + SUMMARY_SAVED_CALLBACK] = struct.pack("<I", sym(saved) | 1)
    return FakeBridge(regions)


def test_battle_menu_order_nibbles():
    # GetPartyIdFromBattleSlot: even menu slots in the high nibble, odd ones in the low nibble
    assert battle_menu_order(_fake(1, "CB2_UpdatePartyMenu"), PROFILE) == (2, 1, 0, 3, 4, 5)
    assert battle_menu_order(_fake(1, "CB2_InitPartyMenu"), PROFILE) == (2, 1, 0, 3, 4, 5)
    # the field menu, or the battle menu closed (party back in its own order): nothing to undo
    assert battle_menu_order(_fake(0, "CB2_UpdatePartyMenu"), PROFILE) is None
    assert battle_menu_order(_fake(1, "BattleMainCB2"), PROFILE) is None
    # a summary from the battle's menu keeps the menu order; one a battle script opened does not
    assert battle_menu_order(_fake(1, "CB2_RunPokemonSummaryScreen",
                                   saved="CB2_ReturnToPartyMenuFromSummaryScreen"), PROFILE) == (2, 1, 0, 3, 4, 5)
    assert battle_menu_order(_fake(1, "CB2_RunPokemonSummaryScreen", saved="BattleMainCB2"), PROFILE) is None
    # not a permutation: the array is trusted as it is
    assert battle_menu_order(_fake(1, "CB2_UpdatePartyMenu", order=b"\x00\x00\x00"), PROFILE) is None


def test_mode_words_in_battle_and_while_moving():
    assert mode_words(ModeState("battle", "party_submenu", True, "menu", None)) \
        == "in a battle, a Pokémon submenu is open"
    assert mode_words(ModeState("other", "party_submenu", True, "menu", None)) == "a Pokémon submenu is open"
    assert mode_words(ModeState("other", "party_reorder", True, "menu", None, debug={"moving": "CATERPIE"})) \
        == "the Pokémon menu is open, choosing where to move CATERPIE"


# --- the real game --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def adapter_at(bridge, name):
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.scenarios import find_scenario
    adapter = Gen3Adapter(bridge)
    adapter.start(dataclasses.replace(find_scenario("S5"), state_path=FIXTURES / name), 0)
    return adapter


def run(adapter, *items):
    return adapter.act([Press(*i) if isinstance(i, tuple) else Press(i) for i in items],
                       auto_advance_text=True)


def facts(adapter):
    return adapter.executor.facts()[0]


def lines(f, *starts):
    return [line for line in f.text.split("\n") if line.startswith(starts)]


PARTY_2050 = ["1. Charmeleon Lv 19, HP 54/58, Scratch 30/35, Growl 40/40, Ember 25/25, Metal Claw 27/35",
              "2. Caterpie Lv 4, HP 13/17, Tackle 30/35, String Shot 40/40",
              "3. Weedle Lv 3, HP 16/16, Poison Sting 35/35, String Shot 40/40",
              "4. Pikachu Lv 5, HP 4/18, Thundershock 28/30, Growl 39/40"]
LIST_ON_CATERPIE = ("  CHARMELEON Lv19 HP 54/58  > CATERPIE Lv4 HP 13/17\n"
                    "                              WEEDLE Lv3 HP 16/16\n"
                    "                              PIKACHU Lv5 HP 4/18\n"
                    "                              CANCEL")
MOVING = "Move to where?\nMoving CATERPIE: A on another Pokémon swaps the two; B, or A on CATERPIE or CANCEL, cancels.\n"


@pytest.mark.rom
def test_field_reorder(bridge):
    # T2062-T2071: SWITCH, then A on the same slot ("Nothing changed after A."), then a swap
    # reported as "nothing changed, then the screen changed".
    adapter = adapter_at(bridge, "turn_002050.state")
    assert run(adapter, START).feedback == "Pressed START: the start menu opened, cursor on RED."
    assert run(adapter, (UP, 2), A).feedback == \
        "Pressed UP x2, A: cursor is now on POKéMON, then the Pokémon list opened, cursor on CHARMELEON."
    f = facts(adapter)
    assert f.dialog_text == ("> CHARMELEON Lv19 HP 54/58    CATERPIE Lv4 HP 13/17\n"
                             "                              WEEDLE Lv3 HP 16/16\n"
                             "                              PIKACHU Lv5 HP 4/18\n"
                             "                              CANCEL\n" + KEYS)
    assert run(adapter, DOWN, A).feedback == \
        "Pressed DOWN, A: cursor is now on CATERPIE, then a Pokémon submenu opened, cursor on SUMMARY."
    assert facts(adapter).dialog_text == "CATERPIE Lv4 HP 13/17\n> SUMMARY\n  SWITCH\n  ITEM\n  CANCEL"

    assert run(adapter, DOWN, A).feedback == ('Pressed DOWN, A: cursor is now on SWITCH, then the game asks '
                                              '"Move to where?": choose where to move CATERPIE, cursor on CATERPIE.')
    moving = facts(adapter)
    assert moving.mode_state.detail == "party_reorder"
    assert lines(moving, "Mode:") == ["Mode: the Pokémon menu is open, choosing where to move CATERPIE"]
    assert moving.dialog_text == MOVING + LIST_ON_CATERPIE + "\n" + KEYS
    # the cursor is slotId2 now: a move is seen (before WP2.15: "Nothing changed after DOWN.")
    assert run(adapter, DOWN).feedback == "Pressed DOWN: cursor is now on WEEDLE."
    assert "\n                            > WEEDLE Lv3 HP 16/16\n" in facts(adapter).dialog_text
    assert run(adapter, UP).feedback == "Pressed UP: cursor is now on CATERPIE."

    # A on the Pokémon being moved cancels
    assert run(adapter, A).feedback == \
        "Pressed A: the move of CATERPIE was cancelled, nothing changed places, cursor on CATERPIE."
    plain = facts(adapter)
    assert plain.mode_state.detail == "party_menu"
    assert lines(plain, "Mode:") == ["Mode: the Pokémon menu is open"]
    assert plain.dialog_text == LIST_ON_CATERPIE + "\n" + KEYS
    assert fingerprint(plain) != fingerprint(moving)    # same cursor, not the same situation
    assert lines(plain, "1.", "2.", "3.", "4.") == PARTY_2050

    assert run(adapter, A).feedback == "Pressed A: a Pokémon submenu opened, cursor on SUMMARY."
    run(adapter, DOWN, A)
    # UP from the top of the right column goes to the Pokémon on the left
    assert run(adapter, UP, A).feedback == ("Pressed UP, A: cursor is now on CHARMELEON, then CATERPIE and "
                                            "CHARMELEON changed places: CATERPIE is now first and CHARMELEON second.")
    swapped = facts(adapter)
    assert swapped.dialog_text == ("> CATERPIE Lv4 HP 13/17    CHARMELEON Lv19 HP 54/58\n"
                                   "                           WEEDLE Lv3 HP 16/16\n"
                                   "                           PIKACHU Lv5 HP 4/18\n"
                                   "                           CANCEL\n" + KEYS)
    assert lines(swapped, "1.", "2.") == [PARTY_2050[1].replace("2.", "1.", 1), PARTY_2050[0].replace("1.", "2.", 1)]


@pytest.mark.rom
def test_field_reorder_cancel_and_wrap(bridge):
    adapter = adapter_at(bridge, "turn_002050.state")
    run(adapter, START)
    run(adapter, (UP, 2), A)
    run(adapter, DOWN, A)
    run(adapter, DOWN, A)
    assert run(adapter, B).feedback == \
        "Pressed B: the move of CATERPIE was cancelled, nothing changed places, cursor on CATERPIE."
    run(adapter, A)
    run(adapter, DOWN, A)
    # UP twice from CATERPIE: CHARMELEON, then around to CANCEL; A there cancels too
    assert run(adapter, (UP, 2), A).feedback == ("Pressed UP x2, A: cursor is now on CANCEL, then the move of "
                                                 "CATERPIE was cancelled, nothing changed places, cursor on CANCEL.")
    # UP from CANCEL goes to the last Pokémon
    assert run(adapter, UP, A).feedback == \
        "Pressed UP, A: cursor is now on PIKACHU, then a Pokémon submenu opened, cursor on SUMMARY."
    # the submenu's ITEM entry opens its own entries in the same box
    assert run(adapter, (DOWN, 2), A).feedback == ("Pressed DOWN x2, A: cursor is now on ITEM, then chose ITEM: "
                                                  "its entries GIVE, TAKE, CANCEL are shown, cursor on GIVE.")
    assert run(adapter, B).feedback == "Pressed B: went back to the Pokémon submenu, cursor on SUMMARY."
    assert run(adapter, UP).feedback == "Pressed UP: cursor is now on CANCEL."     # four entries: it wraps
    assert run(adapter, A).feedback == "Pressed A: went back to the Pokémon list, cursor on PIKACHU."


@pytest.mark.rom
def test_wild_battle_switch_and_menu_order(bridge):
    # T2126-T2142: with the active Pokémon not first, the menu's order leaked into the party list
    # and the battle lines said "not available yet" while choosing; a switch was only "the turn
    # played out".
    adapter = adapter_at(bridge, "turn_002150.state")
    for button in (LEFT, RIGHT, LEFT):
        run(adapter, button)
    assert run(adapter, RIGHT).feedback == ("Moved 1 step right, then a battle started (wild Caterpie Lv 4). "
                                            "The text was advanced for you (2 boxes), and now the battle menu is open.")
    party = ["1. Caterpie Lv 6, HP 14/21, Tackle 16/35, String Shot 40/40",
             "2. Charmeleon Lv 19, HP 49/58, Scratch 30/35, Growl 40/40, Ember 21/25, Metal Claw 23/35",
             "3. Weedle Lv 3, HP 8/16, Poison Sting 30/35, String Shot 40/40",
             "4. Pikachu Lv 5, HP 4/18, Thundershock 28/30, Growl 39/40"]
    run(adapter, DOWN, A)
    assert run(adapter, (DOWN, 2), A).feedback == \
        "Pressed DOWN x2, A: cursor is now on WEEDLE, then a Pokémon submenu opened, cursor on SHIFT."
    sub = facts(adapter)
    assert lines(sub, "Mode:") == ["Mode: in a battle, a Pokémon submenu is open"]
    assert sub.dialog_text == "WEEDLE Lv3 HP 8/16\n> SHIFT\n  SUMMARY\n  CANCEL"
    assert run(adapter, A).feedback == "Pressed A: sent out WEEDLE in place of CATERPIE, and the turn played out."
    after = facts(adapter)
    assert lines(after, "Opponent", "Your") == ["Opponent (wild): Caterpie Lv 4, HP 100%, already caught (the ball by its name)",   # WP2.30
                                                "Your active Pokémon: Weedle (party member 3, below), Speed -1"]
    assert lines(after, "1.", "2.", "3.", "4.") == party

    # the menu again: Weedle first on screen, the party list unchanged, the battle lines kept
    assert run(adapter, DOWN, A).feedback == \
        "Pressed DOWN, A: cursor is now on POKéMON, then the Pokémon list opened, cursor on WEEDLE."
    menu = facts(adapter)
    assert menu.dialog_text == ("> WEEDLE Lv3 HP 8/16    CHARMELEON Lv19 HP 49/58\n"
                                "                        CATERPIE Lv6 HP 14/21\n"
                                "                        PIKACHU Lv5 HP 4/18\n"
                                "                        CANCEL\n" + KEYS)
    assert lines(menu, "Opponent", "Your") == lines(after, "Opponent", "Your")
    assert lines(menu, "1.", "2.", "3.", "4.") == party
    assert lines(menu, "The Pokémon menu") == [
        "The Pokémon menu on screen lists them in another order: Weedle (in battle), Charmeleon, Caterpie, Pikachu."]
    assert menu.menu_order == (2, 1, 0, 3)
    run(adapter, DOWN, A)
    sub = facts(adapter)
    assert sub.dialog_text == "CHARMELEON Lv19 HP 49/58\n> SHIFT\n  SUMMARY\n  CANCEL"
    assert lines(sub, "1.", "2.", "3.", "4.") == party
    assert lines(sub, "Opponent", "Your") == lines(after, "Opponent", "Your")
    assert run(adapter, UP).feedback == "Nothing changed after UP."     # three entries: no wrap
    assert run(adapter, B).feedback == "Pressed B: went back to the Pokémon list, cursor on CHARMELEON."
    assert run(adapter, B).feedback == "Pressed B: went back to the battle menu, cursor on POKéMON."
    assert lines(facts(adapter), "The Pokémon menu") == []      # closed: the party is in its own order


@pytest.mark.rom
def test_trainer_switch_when_asked(bridge):
    # T2140-T2143: "Will RED change POKéMON?" YES, then SHIFT: no turn is used.
    adapter = adapter_at(bridge, "turn_002100.state")
    run(adapter, DOWN, A)
    run(adapter, DOWN, A)
    assert run(adapter, A).feedback == "Pressed A: sent out CHARMELEON in place of CATERPIE, and the turn played out."
    for _ in range(6):      # Scratch until Metapod faints and the trainer is about to send the next one
        feedback = run(adapter, A, A).feedback
        if facts(adapter).mode_state.detail == "battle_yes_no":
            break
    assert "and now a question is waiting." in feedback and "Foe Metapod HP" in feedback
    assert facts(adapter).dialog_text == "Will RED change\nPOKéMON?\n> YES\n  NO"
    assert run(adapter, A).feedback == "Pressed A: answered YES, then the Pokémon list opened, cursor on CHARMELEON."
    run(adapter, DOWN, A)
    assert run(adapter, A).feedback == ("Pressed A: sent out CATERPIE in place of CHARMELEON; the foe's Caterpie "
                                        "Lv 7 came out in place of Metapod.")


def test_menu_order_line():
    from harness.gen3.party import PartyMon

    def mon(slot, species):
        return PartyMon(slot=slot, state="ok", checksum_valid=True, personality=slot, ot_id=0, level=5, hp=10,
                        max_hp=10, status=0, status_names=(), sleep_turns=None, stats={}, species_id=1,
                        species=species, nickname=species.upper())
    party = (mon(0, "Caterpie"), mon(1, "Charmeleon"), mon(2, "Weedle"))
    assert _menu_order_text(party, None, None) is None
    assert _menu_order_text(party, (0, 1, 2), None) is None
    assert _menu_order_text(party, (2, 1, 0), None) == \
        "The Pokémon menu on screen lists them in another order: Weedle, Charmeleon, Caterpie."
