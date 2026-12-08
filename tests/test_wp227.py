"""WP2.27: screens and results a frontier model's late game met that the harness read wrong.

All from the log audit of Dec 8, 2026, of the Codex games ``runs/20261208-043425_gpt-6.2-sol_resume_full``
(sol), ``runs/20261208-045103_gpt-6.1-terra_resume_full`` (terra) and
``runs/20261208-035128_gpt-6.2-astra_resume_full`` (astra), each reproduced through ``act`` from the named
checkpoint before the fix (the replayed turns gave their logged feedback):

1. A fainted Pokémon was told as cured: "Your Venusaur HP 20→0/125 (fainted). Venusaur's paralysis was
   cured." (sol T1740; T2214 poison). Fainting clears the status field.
2. The PP item's move chooser ("Restore which move?", ``Task_HandleRestoreWhichMoveInput``) was "party menu
   with no known input task": no text, the settle ran to the 1800-frame cap, "the screen changed. The game
   was still busy", then 'Could not choose "CUT" because the menu is not ready yet' (terra T2553 to T2555,
   T2578, T2598; sol T2135). It is now ``pp_move_menu``, idle, with the moves, their PP and the cursor, and a
   rise in PP is told ("Venusaur's Cut PP 0→10/30.").
3. DIG's "Want to escape from here and return to CELADON CITY?" (``Task_HandleFieldMoveExitAreaYesNoInput``)
   read "chose DIG: the screen changed" and settled by the quiet rule (astra T1457); now a ``yes_no``.
4. A bag message that waits for A ran every settle to the cap: the Poké Flute's "Played the POKé FLUTE.
   \\pNow, that's a catchy tune!" (sol T2009, T2010) and an X item's "VENUSAUR's accuracy rose!" (terra
   T2522; the next choose of FIGHT, T2523, read "text is on the screen").
5. Safari Balls and steps left were in no facts line (terra, Safari Zone East).

Fixtures in ``tests/fixtures/wp227/`` (adapter sidecars keep only the milestones, the settle and the battle
watch): ``terra_turn2553`` (T2553's start: ETHER's USE / CANCEL in a trainer battle on Route 15, VENUSAUR's
CUT at 0/30), ``terra_turn2550`` (that run's ``turn_002550`` checkpoint: Route 15, free), ``terra_turn2522``
(X ACCURACY's USE / CANCEL in a battle), ``terra_turn2794`` (a Safari battle with a wild Exeggcute),
``astra_turn1457`` (that run's T1457 start: Rocket Hideout, DIGLETT knows DIG) and ``sol_turn2009_flute``
(T2009's reply replayed up to the Poké Flute's USE / REGISTER / CANCEL box). Each was made by loading the
run's checkpoint and replaying its logged actions through ``act``.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import Button, Choose, Press
from harness.gen3 import actions as A
from harness.gen3 import facts as F
from harness.gen3 import mode as M

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "wp227"
ETHER_BATTLE = FIX / "terra_turn2553.state"
FIELD = FIX / "terra_turn2550.state"
X_ITEM = FIX / "terra_turn2522.state"
SAFARI = FIX / "terra_turn2794.state"
DIG = FIX / "astra_turn1457.state"
FLUTE = FIX / "sol_turn2009_flute.state"

ETHER_KEYS = M.PP_MOVE_KEYS.format(item="ETHER")
ETHER_TEXT = "\n".join([
    "Restore which move?",
    "Using ETHER on VENUSAUR Lv49.",
    "> CUT PP 0/30",
    "  SLEEP POWDER PP 15/15",
    "  LEECH SEED PP 10/10",
    "  RAZOR LEAF PP 2/25",
    ETHER_KEYS,
])


# --- without the ROM ---------------------------------------------------------------------------------

def _mon(hp, status=(), moves=()):
    return SimpleNamespace(species="Venusaur", nickname="VENUSAUR", hp=hp, max_hp=125, status_names=tuple(status),
                           moves=tuple(moves))


def _move(mid, name, pp, max_pp):
    return SimpleNamespace(id=mid, name=name, pp=pp, max_pp=max_pp)


def test_a_member_that_fainted_is_not_told_as_cured():
    assert A._status_sentences(_mon(20, ["paralysis"]), _mon(0)) == []          # sol T1740
    assert A._status_sentences(_mon(5, ["poison"]), _mon(0)) == []              # sol T2214
    assert A._status_sentences(_mon(20, ["paralysis"]), _mon(20)) == ["Venusaur's paralysis was cured."]


def test_pp_that_rose_is_told_per_move():
    old = _mon(50, moves=[_move(15, "Cut", 0, 30), _move(75, "Razor Leaf", 2, 25), _move(79, "Sleep Powder", 15, 15)])
    new = _mon(50, moves=[_move(15, "Cut", 10, 30), _move(75, "Razor Leaf", 7, 30), _move(79, "Sleep Powder", 15, 15)])
    assert A._pp_sentences(old, new) == ["Venusaur's Cut PP 0→10/30.", "Venusaur's Razor Leaf PP 2/25→7/30."]
    assert A._pp_sentences(new, old) == []                                     # PP used is not told here
    swapped = _mon(50, moves=[_move(75, "Razor Leaf", 9, 25), _move(15, "Cut", 3, 30)])
    assert A._pp_sentences(old, swapped) == []                                 # moves reordered: not the same slot


def test_safari_words():
    assert F.safari_text({"balls": 27, "steps": 453}) == "Safari Zone: 27 Safari Balls left, 453 of 600 steps left."
    assert F.safari_text({"balls": 1, "steps": 2}) == "Safari Zone: 1 Safari Ball left, 2 of 600 steps left."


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


def _to_pp_menu(a):
    return a.act([Choose("USE"), Choose("VENUSAUR")], auto_advance_text=True)


@pytest.mark.rom
def test_rom_the_pp_move_chooser_is_read_idle_with_the_cursor(bridge):
    a = _adapter(bridge, ETHER_BATTLE)
    r = _to_pp_menu(a)
    assert r.feedback == "Chose USE: the Pokémon list opened, then chose VENUSAUR: the list of its moves opened."
    assert not r.settle_capped
    ms = M.read_mode(bridge, a.profile, menu=True)
    assert (ms.mode, ms.detail, ms.idle, ms.waiting_for) == ("battle", "pp_move_menu", True, "menu")
    assert ms.text == ETHER_TEXT
    assert [c.label for c in ms.menu.choices] == ["CUT", "SLEEP POWDER", "LEECH SEED", "RAZOR LEAF"]
    assert ms.menu.cursor == 0 and ms.menu.wraps
    assert F.read_facts(bridge, a.profile).text.count(
        "Mode: in a battle, choosing the move an item restores or boosts the PP of") == 1


@pytest.mark.rom
def test_rom_each_idle_frame_of_the_chooser_takes_a_press(bridge):
    a = _adapter(bridge, ETHER_BATTLE)
    _to_pp_menu(a)
    p = a.profile
    cursor = p.symbol("sMenu_Menu") + M.MENU_CURSOR_POS
    bridge.set_keys([])
    for _ in range(8):
        bridge.step(1)
        assert M.read_mode(bridge, p).idle
        snap, was = bridge.state_bytes(), bridge.read8(cursor)
        bridge.set_keys([Button.DOWN])
        bridge.step(p.press_hold_frames)
        bridge.set_keys([])
        bridge.step(p.press_release_frames)
        assert bridge.read8(cursor) != was
        bridge.load_state_bytes(snap)


@pytest.mark.rom
def test_rom_choosing_the_move_restores_its_pp_and_says_so(bridge):
    """T2554 with the fix: one choose, and the result names the PP restored."""
    a = _adapter(bridge, ETHER_BATTLE)
    _to_pp_menu(a)
    r = a.act([Choose("CUT")], auto_advance_text=True)
    assert r.feedback.startswith("Chose CUT: a message appeared. The text was advanced for you")
    assert "Bag lost Ether x1. Venusaur's Cut PP 0→10/30." in r.feedback
    assert "busy" not in r.feedback and not r.settle_capped
    assert r.seen_text[0] == "PP was restored."


@pytest.mark.rom
def test_rom_the_chooser_with_buttons(bridge):
    a = _adapter(bridge, ETHER_BATTLE, menu_choice=False)
    got = [a.act([Press(Button.A)]).feedback for _ in range(2)]
    assert got == ["Pressed A: answered USE, then the Pokémon list opened, cursor on VENUSAUR.",
                   "Pressed A: the list of its moves opened, cursor on CUT PP 0/30."]
    assert a.act([Press(Button.UP)]).feedback == "Pressed UP: cursor is now on RAZOR LEAF PP 2/25."   # it wraps
    assert a.act([Press(Button.B)]).feedback == "Pressed B: went back to the Pokémon list, cursor on VENUSAUR."
    a.act([Press(Button.A)])
    r = a.act([Press(Button.DOWN), Press(Button.A)], auto_advance_text=True)
    assert r.feedback == ("Pressed DOWN, A: cursor is now on SLEEP POWDER PP 15/15, then a message appeared. "
                          "The text was advanced for you (1 box), and now the bag is open. "
                          "Ether was not used: it is still in your bag (x2).")


@pytest.mark.rom
def test_rom_an_ether_and_a_pp_up_in_the_field(bridge):
    a = _adapter(bridge, FIELD)
    r = a.act([Press(Button.START), Choose("BAG"), Choose("ETHER"), Choose("USE"), Choose("VENUSAUR")],
              auto_advance_text=True)
    assert r.feedback.endswith("then chose VENUSAUR: the list of its moves opened.")
    ms = M.read_mode(bridge, a.profile)
    assert (ms.mode, ms.detail, ms.idle) == ("other", "pp_move_menu", True)
    r = a.act([Choose("RAZOR LEAF")], auto_advance_text=True)
    assert r.seen_text == ("ETHER was used on\nVENUSAUR.", "PP was restored.")
    assert r.feedback.endswith("and now the bag is open. Bag lost Ether x1. Venusaur's Razor Leaf PP 2→12/25.")

    a = _adapter(bridge, FIELD)
    a.operator_command("give PP UP")
    a.act([Press(Button.START), Choose("BAG"), Choose("PP UP"), Choose("USE"), Choose("VENUSAUR")],
          auto_advance_text=True)
    ms = M.read_mode(bridge, a.profile)
    assert ms.detail == "pp_move_menu" and ms.text.startswith("Boost PP of which?\nUsing PP UP on VENUSAUR Lv49.")
    r = a.act([Choose("RAZOR LEAF")], auto_advance_text=True)
    assert r.feedback.endswith("Bag lost PP Up x1. Venusaur's Razor Leaf PP 2/25→7/30.")


@pytest.mark.rom
def test_rom_digs_question_is_a_yes_no(bridge):
    lead = [Press(Button.START), Choose("POKéMON"), Choose("DIGLETT"), Choose("DIG")]
    a = _adapter(bridge, DIG)
    r = a.act(lead, auto_advance_text=True)
    assert r.feedback.endswith("then chose DIG: a yes/no question appeared.")      # was "the screen changed"
    assert r.details["settles"][-1][0] == "idle"                                  # was the quiet rule
    ms = M.read_mode(bridge, a.profile, menu=True)
    assert (ms.mode, ms.detail, ms.idle) == ("other", "yes_no", True)
    assert ms.text == "Want to escape from here and return\nto CELADON CITY?\n> YES\n  NO"
    assert a.act([Choose("NO")], auto_advance_text=True).feedback == "Answered NO."
    assert M.read_mode(bridge, a.profile).detail == "party_menu"

    a = _adapter(bridge, DIG)
    a.act(lead, auto_advance_text=True)
    # the part ("north part") needs the exploration memory, which the fixture does not keep
    assert a.act([Choose("YES")], auto_advance_text=True).feedback == "Chose YES: entered Celadon City."


@pytest.mark.rom
def test_rom_the_poke_flutes_message_settles_without_the_cap(bridge):
    a = _adapter(bridge, FLUTE)
    r = a.act([Choose("USE")])
    assert not r.settle_capped and "busy" not in r.feedback
    ms = M.read_mode(bridge, a.profile)
    assert (ms.detail, ms.idle, ms.waiting_for, ms.text) == ("dialog", True, "advance_text", "Played the POKé FLUTE.")

    a = _adapter(bridge, FLUTE)
    r = a.act([Choose("USE")], auto_advance_text=True)
    assert r.feedback == ("Chose USE: a message appeared. The text was advanced for you (2 boxes), "
                          "and now the bag is open.")
    assert r.seen_text == ("Played the POKé FLUTE.", "Now, that's a catchy tune!")


@pytest.mark.rom
def test_rom_an_x_items_message_waits_and_is_told(bridge):
    a = _adapter(bridge, X_ITEM)
    r = a.act([Choose("USE")])
    assert not r.settle_capped and "busy" not in r.feedback
    ms = M.read_mode(bridge, a.profile)
    assert (ms.mode, ms.detail, ms.idle, ms.waiting_for) == ("battle", "dialog", True, "advance_text")
    assert ms.text == "VENUSAUR's accuracy\nrose!"
    assert r.feedback.endswith('Bag lost X Accuracy x1. The game said: "VENUSAUR\'s accuracy rose!"')
    assert a.act([Press(Button.A)]).feedback.startswith("Pressed A: ")
    a = _adapter(bridge, X_ITEM)
    r = a.act([Choose("USE")], auto_advance_text=True)       # T2522 with the fix
    assert r.feedback == ("Chose USE: a message appeared. The text was advanced for you (3 boxes), and now the "
                          "battle menu is open. Bag lost X Accuracy x1. The game said: \"VENUSAUR's accuracy rose!\"")
    r = a.act([Choose("FIGHT"), Choose("RAZOR LEAF")], auto_advance_text=True)       # T2523 with the fix
    assert r.feedback.startswith("Chose FIGHT: the move list opened, then chose RAZOR LEAF")


@pytest.mark.rom
def test_rom_safari_balls_and_steps_are_in_the_facts(bridge):
    a = _adapter(bridge, SAFARI)
    f = F.read_facts(bridge, a.profile)
    assert "\nSafari Zone: 30 Safari Balls left, 490 of 600 steps left.\n" in f.text
    assert f.data["safari"] == {"balls": 30, "steps": 490}
    ms = M.read_mode(bridge, a.profile)
    assert ms.text == "> BALL    BAIT\n  ROCK    RUN"                  # the Safari battle menu as before
    a.act([Choose("BALL")], auto_advance_text=True)
    assert F.read_facts(bridge, a.profile).data["safari"]["balls"] == 29
    a = _adapter(bridge, FIELD)                                       # out of the Safari Zone: no line
    f = F.read_facts(bridge, a.profile)
    assert "Safari" not in f.text and "safari" not in f.data
