"""WP2.26: the double battle's target choice is read, and a Pokémon that fainted in a double battle is told.

Both from the log audit of Dec 8, 2026, of ``runs/20261208-025240_gpt-6.2-sol_resume_full`` (Codex Sol), the
YOUNG COUPLE LEA & JED double battle on Route 16, turns 1460 to 1490:

* The target choice (``HandleInputChooseTarget``) was read as ``battle_target_menu`` with no text, never idle:
  it settled by the quiet rule 16 times, and LEFT, A read "the screen changed, then went back to the battle
  menu" (T1471, 1475, 1479, 1484), which was LEECH SEED or SLEEP POWDER aimed at NINETALES and the other
  Pokémon's menu opening.
* ``_battle_changes`` skipped a battler absent at the end: SPEAROW fainted at T1486 and RAPIDASH at T1488 (each
  left its place empty, ``gAbsentBattlerFlags``), and neither was in the result.

Fixtures, made by loading the trial's ``turn_001450`` checkpoint and replaying the logged actions through
``act`` (every replayed turn gave its logged feedback on the code before this package): the start of turn 1463
(the target choice of PIDGEY's SAND-ATTACK, SPEAROW's SHIFT to VENUSAUR queued), 1470 (VENUSAUR's battle menu,
FIGHT on LEECH SEED), 1486 (SPEAROW's AERIAL ACE target choice) and 1488 (VENUSAUR's TACKLE target choice,
SPEAROW absent). Their adapter sidecars keep only the milestones, the settle and the battle watch. The text
seen after each A below is the one the run logged: the game played out as it did.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import Button, Choose, Press
from harness.gen3 import actions as A
from harness.gen3 import mode as M

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "wp226"
SAND = FIX / "sol_turn1463.state"
MENU = FIX / "sol_turn1470.state"
SPEAROW_FAINTS = FIX / "sol_turn1486.state"
RAPIDASH_FAINTS = FIX / "sol_turn1488.state"

KEYS = ("DOWN or RIGHT moves the cursor to the next one, UP or LEFT to the one before (the list wraps); "
        "A uses SAND-ATTACK on it; B goes back to the move list.")
SAND_TEXT = "\n".join([
    "Choose the target of SAND-ATTACK:",
    "  foe NINETALES (left)",
    "> foe RAPIDASH (right)",
    "  your SPEAROW (left)",
    M.TARGET_NOTE,
    KEYS,
])


# --- without the ROM ---------------------------------------------------------------------------------

def _b(side, battler, species, hp, max_hp, absent=False, pid=None):
    pct = 0 if hp == 0 else max(1, min(100, (hp * 100 + max_hp // 2) // max_hp))
    return SimpleNamespace(side=side, battler=battler, species=species, nickname=species.upper(), hp=hp,
                           max_hp=max_hp, hp_percent=pct, absent=absent, personality=pid or hash(species) & 0xFFFF)


def _facts(*battlers):
    return SimpleNamespace(battle=SimpleNamespace(battlers=battlers), party=())


def test_a_battler_absent_at_the_end_with_hp_0_is_told_as_fainted_on_both_sides():
    first = _facts(_b("player", 0, "Venusaur", 74, 119), _b("opponent", 1, "Rapidash", 15, 76),
                   _b("player", 2, "Spearow", 34, 53), _b("opponent", 3, "Ninetales", 71, 81))
    last = _facts(_b("player", 0, "Venusaur", 93, 119), _b("opponent", 1, "Rapidash", 0, 76, absent=True),
                  _b("player", 2, "Spearow", 0, 53, absent=True), _b("opponent", 3, "Ninetales", 61, 81))
    assert A._battle_changes(first, last) == ("your Venusaur HP 74→93/119, foe Rapidash HP 20%→0% (fainted), "
                                              "your Spearow HP 34→0/53 (fainted), foe Ninetales HP 88%→75%")


def test_a_battler_already_absent_or_already_at_0_is_not_told_again():
    first = _facts(_b("player", 0, "Venusaur", 93, 119), _b("player", 2, "Spearow", 0, 53, absent=True),
                   _b("opponent", 1, "Rapidash", 0, 76))
    last = _facts(_b("player", 0, "Venusaur", 93, 119), _b("player", 2, "Spearow", 0, 53, absent=True),
                  _b("opponent", 1, "Rapidash", 0, 76, absent=True))
    assert A._battle_changes(first, last) is None


def test_target_words():
    assert M.target_label("opponent", "RAPIDASH", 1) == "foe RAPIDASH (right)"      # drawn at x 200
    assert M.target_label("opponent", "NINETALES", 3) == "foe NINETALES (left)"     # drawn at x 152
    assert M.target_label("player", "MEOWTH", 2) == "your MEOWTH (right)"
    assert A.target_move(SAND_TEXT) == "SAND-ATTACK"
    assert A.target_move("What will VENUSAUR do?") is None
    assert A._menu_for(SimpleNamespace(text="What will MEOWTH do?\n> FIGHT      BAG")) == "MEOWTH"


# --- in the emulator ---------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, path: Path, menu_choice: bool = True):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=menu_choice)
    a.load_checkpoint(path)
    return a


@pytest.mark.rom
def test_rom_the_target_choice_is_read_idle_with_the_cursor(bridge):
    a = _adapter(bridge, SAND)
    ms = M.read_mode(bridge, a.profile, menu=True)
    assert (ms.mode, ms.detail, ms.idle, ms.waiting_for) == ("battle", "battle_target_menu", True, "menu")
    assert ms.text == SAND_TEXT
    assert [c.label for c in ms.menu.choices] == ["foe NINETALES (left)", "foe RAPIDASH (right)", "your SPEAROW (left)"]
    assert ms.menu.cursor == 1 and ms.menu.wraps
    assert M.choice_text(ms.menu).endswith('Send {"choose": "foe NINETALES (left)"} to pick one.')


@pytest.mark.rom
def test_rom_each_idle_frame_takes_a_press(bridge):
    """Probed: on every frame the reader calls the target choice idle, a LEFT press moves the cursor."""
    a = _adapter(bridge, SAND)
    p = a.profile
    cursor = p.symbol("gMultiUsePlayerCursor")
    bridge.set_keys([])
    for _ in range(12):
        bridge.step(1)
        assert M.read_mode(bridge, p).idle
        snap, was = bridge.state_bytes(), bridge.read8(cursor)
        bridge.set_keys([Button.LEFT])
        bridge.step(p.press_hold_frames)
        bridge.set_keys([])
        bridge.step(p.press_release_frames)
        assert bridge.read8(cursor) != was
        bridge.load_state_bytes(snap)


@pytest.mark.rom
def test_rom_the_cursor_goes_round_in_the_listed_order(bridge):
    a = _adapter(bridge, SAND)
    cursor = a.profile.symbol("gMultiUsePlayerCursor")
    got = []
    for button in (Button.LEFT, Button.LEFT, Button.DOWN, Button.RIGHT):
        r = a.act([Press(button)])
        got.append((r.feedback, bridge.read8(cursor)))
    assert got == [
        ("Pressed LEFT: cursor is now on foe NINETALES (left).", 3),
        ("Pressed LEFT: cursor is now on your SPEAROW (left).", 0),     # UP or LEFT before the first wraps
        ("Pressed DOWN: cursor is now on foe NINETALES (left).", 3),    # DOWN after the last wraps
        ("Pressed RIGHT: cursor is now on foe RAPIDASH (right).", 1),
    ]


@pytest.mark.rom
def test_rom_a_on_the_target_names_move_and_target_and_the_queued_switch(bridge):
    a = _adapter(bridge, SAND)
    r = a.act([Press(Button.A)], auto_advance_text=True)        # turn 1463 as the run sent it
    assert r.feedback == (
        "Pressed A: chose SAND-ATTACK on foe RAPIDASH (right); sent out VENUSAUR in place of SPEAROW, then battle "
        "text appeared. The text was advanced for you (4 boxes), and now the Pokémon list is open. Your Pidgey HP "
        "22→0/22 (fainted). The game said: \"PIDGEY fainted!\"")
    # was "Pressed A: sent out VENUSAUR in place of SPEAROW, then battle text appeared. ..."
    assert r.seen_text == ("SPEAROW, that's enough!\nCome back!", "Go! VENUSAUR!", "Foe RAPIDASH used\nSTOMP!",
                           "PIDGEY\nfainted!")


@pytest.mark.rom
def test_rom_b_goes_back_to_the_move_list(bridge):
    a = _adapter(bridge, SAND)
    r = a.act([Press(Button.B)])
    assert r.feedback == "Pressed B: went back to the move list, cursor on SAND-ATTACK."
    assert M.read_mode(bridge, a.profile).detail == "battle_move_menu"


@pytest.mark.rom
def test_rom_buttons_aim_at_the_other_foe_and_open_the_partners_menu(bridge):
    a = _adapter(bridge, MENU, menu_choice=False)
    r = a.act([Press(Button.A), Press(Button.A)])
    assert r.feedback == ("Pressed A x2: the move list opened, cursor on LEECH SEED, then chose LEECH SEED and a "
                          "target choice appeared, cursor on foe RAPIDASH (right).")
    r = a.act([Press(Button.LEFT), Press(Button.A)])           # turn 1471: "the screen changed, then went back
    assert r.feedback == ("Pressed LEFT, A: cursor is now on foe NINETALES (left), then chose LEECH SEED on foe "
                          "NINETALES (left) and the battle menu opened for MEOWTH, cursor on FIGHT.")
    r = a.act([Press(Button.B)])
    assert r.feedback == "Pressed B: went back to the battle menu for VENUSAUR, cursor on FIGHT."


@pytest.mark.rom
def test_rom_one_reply_of_chooses_plays_a_whole_double_turn(bridge):
    a = _adapter(bridge, MENU)
    r = a.act([Choose("FIGHT"), Choose("LEECH SEED"), Choose("Ninetales"),
               Choose("FIGHT"), Choose("WATER PULSE"), Choose("RAPIDASH")], auto_advance_text=True)
    assert r.feedback == (
        "Chose FIGHT: the move list opened, then chose LEECH SEED and a target choice appeared, then chose LEECH "
        "SEED on foe NINETALES (left) and the battle menu opened for MEOWTH, then chose FIGHT: the move list "
        "opened, then chose WATER PULSE and a target choice appeared, then chose WATER PULSE on foe RAPIDASH "
        "(right) and the turn played out. Your Venusaur HP 108→116/119, foe Rapidash HP 78%→54%, your Meowth "
        "HP 37→20/37, foe Ninetales HP 100%→88%.")
    assert "Foe NINETALES was seeded!" in r.seen_text and "MEOWTH used\nWATER PULSE!" in r.seen_text


@pytest.mark.rom
def test_rom_a_name_that_fits_two_targets_is_refused(bridge):
    a = _adapter(bridge, SAND)
    r = a.act([Choose("foe")])
    assert r.feedback == ('"foe" could mean foe NINETALES (left) or foe RAPIDASH (right); nothing was chosen. '
                          "Send one of these.")
    assert r.stop_event == A.CHOICE_FAILED
    assert M.read_mode(bridge, a.profile).detail == "battle_target_menu"     # nothing pressed


@pytest.mark.rom
@pytest.mark.parametrize("path, feedback, seen", [
    (SPEAROW_FAINTS,
     "Pressed A: chose AERIAL ACE on foe RAPIDASH (right) and battle text appeared. The text was advanced for you "
     "(8 boxes), and now the battle menu is open. Your Venusaur HP 74→93/119, foe Rapidash HP 20%→8%, your Spearow "
     "HP 34→0/53 (fainted), foe Ninetales HP 88%→75%.",
     "SPEAROW\nfainted!"),
    (RAPIDASH_FAINTS,
     "Pressed A: chose TACKLE on foe RAPIDASH (right) and battle text appeared. The text was advanced for you "
     "(5 boxes), and now the battle menu is open. Your Venusaur HP 93→87/119, foe Rapidash HP 8%→0% (fainted), "
     "foe Ninetales HP 75%→63%.",
     "Foe RAPIDASH\nfainted!"),
])
def test_rom_a_pokemon_that_fainted_and_left_its_place_is_told(bridge, path, feedback, seen):
    """Turns 1486 and 1488 as the run sent them; the run's results had left SPEAROW and RAPIDASH out."""
    a = _adapter(bridge, path)
    r = a.act([Press(Button.A)], auto_advance_text=True)
    assert r.feedback == feedback
    assert seen in r.seen_text
