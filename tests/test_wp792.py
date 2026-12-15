"""WP7.92 (fix pack 5, Terra's audit 24, items 156 to 159, Dec 14, 2026): a go_to over Pallet Town's water edge told
of two people far from it, FLASH in a dark cave told nothing, "The screen changed after SEND OUT" when the battle menu
was open, and B that closed the start menu cut the walk sent after it. Each was reproduced on Terra's saves
(``runs/20261214-133249_gpt-6.1-terra_resume_full``) first; the fixtures in ``tests/fixtures/wp792/`` are built by
``tools/build_wp792_fixtures.py``."""
from __future__ import annotations

import gzip
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import WalkAround
from harness.gen3.actions import LIT_SENTENCE, START_SCREENS, _cut_sentence

from test_wp739 import wp739_old_words

FIX = Path(__file__).parent / "fixtures" / "wp792"

_WP792 = (
    (re.compile(r" " + re.escape(LIT_SENTENCE)), ""),
    (re.compile(r"(?:The battle menu was open again|The quantity box was open) after ([^,]+), so ((?:the action you sent "
                r"after it was|the \d+ actions you sent after it were) not run): send (?:it|them) again now that (?:the "
                r"battle menu|it) is open\."),
     r"The screen changed after \1, so \2."),
)


def wp792_old_words(feedback: str) -> str:
    """A feedback line in the words it had before WP7.92, for the tests that replay logs made before it: without the
    sentence that a dark place is lit now, and with "The screen changed after SEND OUT, so ..." for the not-run
    sentences at the battle menu and a quantity box (the battle menu's after a yes/no question keeps WP7.74's words).
    WP7.92's B and choose that go on (item 159) change which actions ran, which no words can undo."""
    for pattern, old in _WP792:
        feedback = pattern.sub(old, feedback)
    return feedback


# ---- 158: the words for what is open when a choose's chain was cut -------------------------------------------------

def _run(label, detail, cut=2, held=None):
    return SimpleNamespace(label=label, detail=detail, cut=cut, held=held)


def _end(detail, idle=True, mode="battle", text=None):
    return SimpleNamespace(mode_state=SimpleNamespace(detail=detail, idle=idle, mode=mode, text=text,
                                                      waiting_for=None))


def test_after_send_out_the_open_battle_menu_is_named():
    said = _cut_sentence(_run("SEND OUT", "party_submenu"), _end("battle_action_menu"))
    assert said == ("The battle menu was open again after SEND OUT, so the 2 actions you sent after it were not run: "
                    "send them again now that the battle menu is open.")
    assert _cut_sentence(_run("REVIVE", "battle_party_menu", cut=1), _end("battle_action_menu")) == (
        "The battle menu was open again after REVIVE, so the action you sent after it was not run: send it again now "
        "that the battle menu is open.")
    # after a yes/no question: WP7.74's words stand
    assert _cut_sentence(_run("NO", "battle_yes_no"), _end("battle_action_menu")) == (
        "The battle menu was open again after NO, so the 2 actions you sent after it were not run: send them again now.")
    assert _cut_sentence(_run("SEND OUT", "party_submenu"), _end("battle_action_menu", idle=False)) == (
        "The screen changed after SEND OUT, so the 2 actions you sent after it were not run.")


def test_a_quantity_box_is_named():
    said = _cut_sentence(_run("REVIVE", "shop_list"), _end("quantity", mode="other"))
    assert said == ("The quantity box was open after REVIVE, so the 2 actions you sent after it were not run: send "
                    "them again now that it is open.")


def test_old_words_map_the_new_sentences_back():
    new = ("Sent out PIDGEOT in place of DIGLETT, who had fainted. The battle menu was open again after SEND OUT, so the "
           "2 actions you sent after it were not run: send them again now that the battle menu is open.")
    old = ("Sent out PIDGEOT in place of DIGLETT, who had fainted. The screen changed after SEND OUT, so the 2 actions "
           "you sent after it were not run.")
    assert wp739_old_words(new) == old
    new = ("Chose REVIVE: a quantity box appeared. The quantity box was open after REVIVE, so the 2 actions you sent "
           "after it were not run: send them again now that it is open.")
    assert wp739_old_words(new) == wp792_old_words(new) == (
        "Chose REVIVE: a quantity box appeared. The screen changed after REVIVE, so the 2 actions you sent after it "
        "were not run.")
    lit = f"Pressed START: the start menu opened, then chose FLASH: the menu closed and you can move. {LIT_SENTENCE}"
    assert wp792_old_words(lit) == "Pressed START: the start menu opened, then chose FLASH: the menu closed and you can move."
    kept = ("Answered NO. The battle menu was open again after NO, so the 2 actions you sent after it were not run: "
            "send them again now.")
    assert wp792_old_words(kept) == kept


def test_only_the_start_menus_screens_let_b_go_on():
    assert "start_menu" in START_SCREENS and "pokedex" in START_SCREENS and "bag" in START_SCREENS
    assert not START_SCREENS & {"dialog", "yes_no", "multichoice", "battle_bag", "battle_party_menu", "shop_list",
                                "pc_menu", "quantity"}


# ---- through act, on Terra's saves -----------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


def _resume(adapter, tmp_path, name):
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(adapter.bridge, map_style="rays", menu_choice=True)
    state = tmp_path / f"{name}.state"
    shutil.copy(FIX / f"{name}.state", state)
    Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / f"{name}.state.adapter.json.gz").read_bytes()))
    adapter.resume(state, keep_memory=True)
    return adapter, adapter.observe()


def _act(adapter, *actions):
    from harness.core.reply import _parse_item
    items = [y for i, x in enumerate(actions)
             for y in _parse_item(x, i, pathfinder=True, menu_choice=True, explore=True, naming=True, turn_action=True)]
    return adapter.act(items, auto_advance_text=True, walk_around=WalkAround()), adapter.observe()


@pytest.mark.rom
def test_rom_156_a_go_to_over_the_water_edge_walks_to_the_shore(adapter, tmp_path):
    """Terra T33705 (and T32845): "No way was found from here to the south edge at x=7..10, toward Route 21 - North:
    the way opens if any one of these is gone: a person (woman) who wanders around stands on (3,10) now; a person (fat
    man) ... (13,17) now." The edge is water and the party can Surf; nobody stood in the way."""
    from harness.gen3 import pathfind
    a, o = _resume(adapter, tmp_path, "pallet_33704")
    assert o.location == "Pallet Town"
    t = a.executor._terrain()
    assert pathfind.why_no_way(t, (6, 8), t.player_elevation, (7, 19)).reason == "not_standable"     # was "people"
    r, _ = _act(a, {"go_to": "Route 21 - North"})
    assert re.fullmatch(r"Walked \d+ steps to \((?:6|11),19\), where the way toward Route 21 - North goes on over the "
                        r"water at \((?:7|10),19\)\. To go on over the water, face it and press A to Surf\.", r.feedback), \
        r.feedback
    assert not r.details["walks"][0].get("waited")         # nobody who wanders about was waited for
    r, _ = _act(a, {"button": "A"})
    assert "yes/no question" in r.feedback
    r, _ = _act(a, {"choose": "YES"})
    assert "You are surfing now." in r.feedback
    r, o = _act(a, {"go_to": "Route 21 - North"})
    assert r.feedback == "Walked 1 step and entered Route 21 - North." and o.location == "Route 21 - North"


@pytest.mark.rom
def test_rom_157_flash_in_the_dark_says_the_place_is_lit(adapter, tmp_path):
    """Terra T33748: "... then chose FLASH: the menu closed and you can move." and nothing of the light."""
    from harness.gen3.tilemap import flash_level
    a, o = _resume(adapter, tmp_path, "dark_33747")
    assert flash_level(a.bridge, a.profile) == 4 and o.map_text.startswith("It is dark here")
    r, o = _act(a, {"button": "START"}, {"choose": "POKéMON"}, {"choose": "BUTTERFREE"}, {"choose": "FLASH"})
    assert r.feedback == ("Pressed START: the start menu opened, cursor on BAG, then chose POKéMON: the Pokémon list "
                          "opened, then chose BUTTERFREE: a Pokémon submenu opened, then chose FLASH: the menu closed and "
                          f"you can move. {LIT_SENTENCE}")
    assert r.details["lit"] is True and flash_level(a.bridge, a.profile) == 0
    assert "dark" not in o.map_text
    r, _ = _act(a, {"walk_to": [45, 25]})                 # the dark-cave walk sentence is gone, and no second "lit"
    assert "it is dark here" not in r.feedback and LIT_SENTENCE not in r.feedback and "lit" not in r.details


@pytest.mark.rom
def test_rom_158_after_send_out_the_battle_menu_is_named(adapter, tmp_path):
    """Terra T33449: "Sent out PIDGEOT in place of DIGLETT, who had fainted. The screen changed after SEND OUT, so the 2
    actions you sent after it were not run." The act ended at the battle's action menu."""
    a, _ = _resume(adapter, tmp_path, "agatha_33448")
    r, _ = _act(a, {"choose": "SEND OUT"}, {"choose": "FIGHT"}, {"choose": "WING ATTACK"})
    assert r.feedback == ("Sent out PIDGEOT in place of DIGLETT, who had fainted. The battle menu was open again after "
                          "SEND OUT, so the 2 actions you sent after it were not run: send them again now that the battle "
                          "menu is open.")
    assert a._reading[0].mode_state.detail == "battle_action_menu"


@pytest.mark.rom
def test_rom_158_a_quantity_box_after_a_mart_item_is_named(adapter, tmp_path):
    """Terra T33480: "Chose REVIVE: a quantity box appeared. The screen changed after REVIVE, ..." """
    a, _ = _resume(adapter, tmp_path, "mart_33479")
    r, _ = _act(a, {"choose": "REVIVE"}, {"button": "UP", "count": 7}, {"button": "A"})
    assert r.feedback == ("Chose REVIVE: a quantity box appeared. The quantity box was open after REVIVE, so the 2 "
                          "actions you sent after it were not run: send them again now that it is open.")
    assert a._reading[0].mode_state.detail == "quantity"


@pytest.mark.rom
def test_rom_159_closing_the_pokedex_and_the_start_menu_goes_on_to_the_walk(adapter, tmp_path):
    """Terra T33106 and T33107: CLOSE POKéDEX, B, a walk_to and A took three turns ("The screen changed after CLOSE
    POKéDEX", then "The menu closed after B, so the 2 actions you sent after it were not run")."""
    a, _ = _resume(adapter, tmp_path, "dex_33105")
    r, _ = _act(a, {"choose": "CLOSE POKéDEX"}, {"button": "B"}, {"walk_to": [24, 33]}, {"button": "A"})
    assert r.feedback.startswith("Chose CLOSE POKéDEX: went back to the start menu, then the menu closed and you can "
                                 "move, then walked 1 step to (24,32), next to (24,33)"), r.feedback
    assert "not run" not in r.feedback and r.stop_event is None
    assert r.details["went_on"] == [1] and r.details["chooses"][0]["went_on"] == "start_menu"


@pytest.mark.rom
def test_rom_159_b_on_the_start_menu_goes_on_to_a_go_to_and_a_button(adapter, tmp_path):
    """Terra T33174 and T33186: "Pressed B: the menu closed and you can move. The menu closed after B, so the action you
    sent after it was not run: send it again now that you can move." """
    a, _ = _resume(adapter, tmp_path, "dex_33105")
    r, _ = _act(a, {"choose": "CLOSE POKéDEX"})
    assert a._reading[0].mode_state.detail == "start_menu"
    r, o = _act(a, {"button": "B"}, {"go_to": "Vermilion City - Pokémon Center 1F"})
    assert r.feedback.startswith("Pressed B: the menu closed and you can move, then walked "), r.feedback
    assert r.details["went_on"] == [0] and o.location == "Vermilion City - Pokémon Center 1F"


@pytest.mark.rom
def test_rom_159_b_x2_out_of_the_bag_then_a_press_and_never_a_choose(adapter, tmp_path):
    """The bag goes back to the start menu with B, which B closes: a press after it runs; a choose after it would find
    no menu, so the act stops there as before."""
    a, _ = _resume(adapter, tmp_path, "dex_33105")
    _act(a, {"choose": "CLOSE POKéDEX"}, {"choose": "BAG"})
    r, _ = _act(a, {"button": "B"}, {"button": "B"}, {"button": "UP"})
    assert r.feedback == ("Pressed B x2, UP: went back to the start menu, cursor on BAG, then the menu closed and you can "
                          "move, then moved 1 step up.")
    assert r.details["went_on"] == [1]
    _act(a, {"button": "START"})
    r, _ = _act(a, {"button": "B"}, {"choose": "POKéMON"})
    assert "went_on" not in r.details and "not run" in r.feedback
