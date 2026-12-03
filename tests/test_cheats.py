"""WP2.10: operator commands (``harness/gen3/cheats.py``, ``Gen3Adapter.operator_command``).

The first tests need neither the ROM nor the emulator: parsing and the error messages of lines
that are refused before anything is read. The ``rom`` tests run each command on real states and
check the result on the game's own screens through the mode reader (the bag, the party menu, the
start menu, a map scene), through the harness's readers (facts, bag, money, progress, milestones),
and after the game has moved the save blocks and renewed the key (a battle, a map change, an
in-game save followed by a soft reset and Continue).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press
from harness.gen3.cheats import HELP_TEXT, Cheats, _norm
from harness.gen3.profiles import FIRERED_US_V10

ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"
READER_STATES = ROOT / "tests" / "fixtures" / "reader"


class NoMemory:
    """A bridge that must not be touched: these lines are refused before any read."""

    def __getattr__(self, name):
        raise AssertionError(f"the bridge was used ({name}) for a line that should be refused first")


@pytest.fixture()
def offline():
    return Cheats(NoMemory(), FIRERED_US_V10)


def _refused(target, line) -> str:
    """The message of the ValueError a ``Cheats`` or an adapter raises for ``line``."""
    run = target.run if isinstance(target, Cheats) else target.operator_command
    with pytest.raises(ValueError) as info:
        run(line)
    return str(info.value)


# --------------------------------------------------------------------------------------------
# Without the ROM
# --------------------------------------------------------------------------------------------


def test_help_lists_every_command(offline):
    text = offline.run("help")
    assert text == HELP_TEXT == offline.run("  HELP ")
    for word in ("give", "take", "bag", "money", "flag", "var", "heal"):
        assert f"\n  {word}" in text


def test_names_are_matched_without_case_accents_or_punctuation():
    assert _norm("OAK'S PARCEL") == _norm("oaks parcel") == _norm("ITEM_OAKS_PARCEL") == "oaksparcel"
    assert _norm("POKé BALL") == _norm("Poke Ball") == "pokeball"
    assert _norm("Itemfinder") == "itemfinder"


@pytest.mark.parametrize("line, expected", [
    ("", "type a command"),
    ("frobnicate", "no command 'frobnicate'"),
    ("gve potion", "did you mean give?"),
    ("give", "name an item"),
    ("give parcell", "no item called PARCELL; did you mean Oak's Parcel"),
    ("give potoin 3", "did you mean Potion"),
    ("give 0", "an item number must be from 1 to 374"),
    ("give 400", "an item number must be from 1 to 374"),
    ("give 52", "item 52 is an unused slot"),
    ("give potion 1000", "the count must be from 1 to 999"),
    ("give potion 0", "the count must be from 1 to 999"),
    ("take", "name an item"),
    ("bag pocket", "'bag' takes nothing"),
    ("money lots", "the money must be a whole number"),
    ("money 1000000", "the money must be from 0 to 999999"),
    ("money 1 2", "takes one number"),
    ("flag", "use 'flag NAME'"),
    ("flag hide_foo on", "no flag called FLAG_HIDE_FOO; did you mean"),
    ("flag badge01_get maybe", "with 'on' or 'off'"),
    ("flag 0 on", "not a flag id"),
    ("flag 0x900", "not a flag id"),
    ("var", "use 'var NAME'"),
    ("var map_scene_viridian_city_mrt 1", "did you mean VAR_MAP_SCENE_VIRIDIAN_CITY_MART"),
    ("var VAR_RESULT 3", "special vars"),
    ("var map_scene_viridian_city_mart 70000", "from 0 to 65535"),
    ("var map_scene_viridian_city_mart x", "a var's value must be a whole number"),
    ("var 0x3000", "not a var id"),
    ("heal 1", "'heal' takes nothing"),
])
def test_bad_lines_are_refused_with_a_message_that_helps(offline, line, expected):
    assert expected in _refused(offline, line)


# --------------------------------------------------------------------------------------------
# On the real game
# --------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, state, settle=True):
    from harness.gen3.adapter import Gen3Adapter
    bridge.load_state(state)
    adapter = Gen3Adapter(bridge)
    if settle:
        adapter.executor.settle()
    return adapter


def _screen(adapter):
    from harness.gen3.mode import read_mode
    return read_mode(adapter.bridge, adapter.profile)


def _press(adapter, *buttons, auto=False):
    return adapter.act([Press(Button(b)) for b in buttons], auto_advance_text=auto)


def _cursor_to(adapter, label, key="DOWN"):
    for _ in range(10):
        if f"> {label}" in (_screen(adapter).text or ""):
            return
        _press(adapter, key)
    raise AssertionError(f"cursor never reached {label}: {_screen(adapter)}")


def _bag(adapter):
    from harness.gen3.reader import Reader
    return {s.name: s.quantity for pocket in Reader(adapter.bridge, adapter.profile).bag().values() for s in pocket}


@pytest.mark.rom
def test_give_and_take_show_on_the_bag_screen(bridge):
    a = _adapter(bridge, STATES / "s5_viridian_pokedex.state")
    progress = a.observe().progress
    milestones = a.milestones()
    assert a.operator_command("give potion 3") == "Potion: 1 → 4 in the Items pocket."
    assert a.operator_command("give ANTIDOTE 2") == "Antidote: 0 → 2 in the Items pocket."
    assert a.operator_command("give poke ball 4") == "Poké Ball: 5 → 9 in the Poké Balls pocket."
    assert a.operator_command("take poké ball 2") == "Poké Ball: 9 → 7 in the Poké Balls pocket."
    tm = a.operator_command("give tm01")
    assert tm.splitlines() == ["TM01 Focus Punch: 0 → 1 in the TM Case pocket.",
                               "TM Case: 0 → 1 in the Key Items pocket (the game adds it with the first item it holds)."]
    berry = a.operator_command("give oran berry 3")
    assert "Berry Pouch: 0 → 1 in the Key Items pocket" in berry and "FLAG_SYS_GOT_BERRY_POUCH: off → on" in berry
    assert "Oak's Parcel: 0 → 1 in the Key Items pocket." in a.operator_command("give oaks parcel")
    assert "already has Oak's Parcel" in _refused(a, "give oak's parcel")
    assert "given one at a time" in _refused(a, "give bicycle 2")
    assert "only 7" in _refused(a, "take poke ball 8")
    assert "no Rare Candy" in _refused(a, "take rare candy")
    assert "more than 999" in _refused(a, "give potion 996")
    assert a.operator_command("bag").splitlines()[0] == "Items: Potion x4, Antidote x2"

    obs = a.observe()       # the harness's own readers agree
    assert "Potion x4" in obs.facts_text and "Oak's Parcel x1" in obs.facts_text
    assert obs.progress != progress
    assert a.milestones() == milestones     # items alone move no milestone

    _press(a, "START")
    _cursor_to(a, "BAG")
    _press(a, "A")
    assert _screen(a).text == ("Bag pocket: ITEMS >\nLEFT and RIGHT change the pocket.\n> POTION x4\n  ANTIDOTE x2\n  CANCEL\n"
                               "POTION: A spray-type wound medicine. It restores the HP of one POKéMON by 20 points.")
    _press(a, "RIGHT")
    assert _screen(a).text == ("Bag pocket: < KEY ITEMS >\nLEFT and RIGHT change the pocket.\n> TM CASE\n  BERRY POUCH\n"
                               "  OAK'S PARCEL\n  CANCEL\nTM CASE: A case that holds TMs and HMs. It is attached to the "
                               "BAG's compartment for important items.")
    _press(a, "RIGHT")
    assert _screen(a).text == ("Bag pocket: < POKé BALLS\nLEFT and RIGHT change the pocket.\n> POKé BALL x7\n  CANCEL\n"
                               "POKé BALL: A BALL thrown to catch a wild POKéMON. It is designed in a capsule style.")


@pytest.mark.rom
def test_take_all_frees_the_slot_and_give_refills_it(bridge):
    a = _adapter(bridge, STATES / "s5_viridian_pokedex.state")
    assert a.operator_command("take potion all") == "Potion: 1 → 0 in the Items pocket."
    assert "Potion" not in _bag(a)
    assert a.operator_command("give 13 2") == "Potion: 0 → 2 in the Items pocket."   # item numbers work too
    assert _bag(a)["Potion"] == 2


@pytest.mark.rom
def test_a_full_pocket_refuses(bridge):
    a = _adapter(bridge, STATES / "s5_viridian_pokedex.state")
    given = 1                                   # the Potion already there
    for item_id in range(14, 120):              # Items-pocket goods after the Potion (13)
        if a.profile.item_name(item_id) == "????????":
            continue
        if "in the Items pocket" in a.operator_command(f"give {item_id}"):
            given += 1
        if given == 42:                         # BAG_ITEMS_COUNT
            break
    assert given == 42
    assert "the Items pocket is full (42 slots)" in _refused(a, "give rare candy")
    assert len(_bag(a)) == 42 + 1               # and the Poké Balls


@pytest.mark.rom
def test_parcel_note_says_the_story_does_not_move(bridge):
    a = _adapter(bridge, STATES / "s4_lab_after_rival.state")
    out = a.operator_command("give oaks parcel")
    assert "VAR_MAP_SCENE_VIRIDIAN_CITY_MART (still 0)" in out
    a.observe()
    assert "parcel_obtained" not in a.milestones()


@pytest.mark.rom
def test_money_shows_in_the_facts_and_survives_a_step(bridge):
    a = _adapter(bridge, STATES / "s5_viridian_pokedex.state")
    assert a.operator_command("money") == "Money: 3080."
    assert a.operator_command("money 123456") == "Money: 3080 → 123456."
    assert a.operator_command("money +44") == "Money: 123456 → 123500."
    assert a.operator_command("money -500") == "Money: 123500 → 123000."
    assert "outside 0..999999" in _refused(a, "money +900000")
    bridge.step(120)
    assert "Money: 123000" in a.observe().facts_text


@pytest.mark.rom
def test_heal_shows_on_the_party_screen(bridge):
    a = _adapter(bridge, STATES / "fx_start_menu.state")     # Charmander 9/24, Scratch 28/35
    assert "start_menu" in _refused(a, "heal")
    _press(a, "B")
    # poison, written into the plain status field, to see it cleared
    bridge.write_range(a.profile.symbol("gPlayerParty") + 0x50, (1 << 3).to_bytes(4, "little"))
    text = a.observe().facts_text   # WP2.18: a status carries its age, "poison (since ... ago)"
    assert "Charmander Lv 7, HP 9/24, poison (since " in text and "ago), Scratch 28/35" in text
    assert a.operator_command("heal") == ("Charmander (slot 1): HP 9/24 → 24/24; status poison → none; "
                                          "PP Scratch 28 → 35.")
    assert "Charmander Lv 7, HP 24/24, Scratch 35/35, Growl 40/40, Ember 25/25" in a.observe().facts_text
    _press(a, "START")
    _cursor_to(a, "POKéMON", "UP")
    _press(a, "A")
    assert _screen(a).text == "> CHARMANDER Lv7 HP 24/24\n                             CANCEL"
    from harness.gen3.party import read_party
    mon = read_party(bridge, a.profile)[0]
    assert mon.state == "ok" and not mon.read_while_decrypted and mon.status == 0


@pytest.mark.rom
def test_flag_changes_the_start_menu_and_the_milestones(bridge):
    a = _adapter(bridge, STATES / "s4_lab_after_rival.state")
    _press(a, "START")
    assert "POKéDEX" not in _screen(a).text
    _press(a, "B")
    assert a.operator_command("flag sys_pokedex_get") == "FLAG_SYS_POKEDEX_GET (0x829): off."
    out = a.operator_command("flag FLAG_SYS_POKEDEX_GET on")
    assert out.splitlines()[0] == "FLAG_SYS_POKEDEX_GET (0x829): off → on."
    assert "pokedex_obtained" in out.splitlines()[1]
    _press(a, "START")
    assert _screen(a).text.startswith("  POKéDEX\n  POKéMON\n")
    assert "pokedex_obtained" in a.milestones()
    _press(a, "B")
    assert a.operator_command("flag 0x829 off").splitlines()[0] == "FLAG_SYS_POKEDEX_GET (0x829): on → off."
    _press(a, "START")
    assert "POKéDEX" not in _screen(a).text


@pytest.mark.rom
def test_var_restarts_the_mart_clerks_scene(bridge):
    a = _adapter(bridge, READER_STATES / "viridian_mart_parcel.state")
    assert a.operator_command("var map_scene_viridian_city_mart") == "VAR_MAP_SCENE_VIRIDIAN_CITY_MART (0x4057): 1."
    out = a.operator_command("var VAR_MAP_SCENE_VIRIDIAN_CITY_MART 0")
    assert out.splitlines()[0] == "VAR_MAP_SCENE_VIRIDIAN_CITY_MART (0x4057): 1 → 0."
    assert "No longer true: parcel_obtained" in out
    for _ in range(60):     # the Mart's frame script sees the var and the clerk speaks
        bridge.step(5)
        if _screen(a).text:
            break
    assert _screen(a).text.startswith("Hey!")


@pytest.mark.rom
@pytest.mark.parametrize("state, detail", [
    ("fx_dialog_open", "dialog"), ("fx_wild_battle_menu", "battle_action_menu"), ("fx_bag_menu", "bag"),
    ("fx_mid_step", "walking"), ("fx_door_transition", "transition"), ("fx_cutscene_escort", "cutscene"),
])
def test_changes_are_refused_unless_the_player_is_free(bridge, state, detail):
    a = _adapter(bridge, STATES / f"{state}.state", settle=False)
    before = bridge.state_bytes()
    for line in ("give potion", "take potion", "money 5", "flag badge01_get on", "var map_scene_viridian_city_mart 3", "heal"):
        assert f"({detail}" in _refused(a, line) or detail in _refused(a, line)
    assert a.operator_command("money").startswith("Money: ")     # reading is fine anywhere
    assert a.operator_command("flag badge01_get") == "FLAG_BADGE01_GET (0x820): off."
    assert bridge.state_bytes() == before                         # nothing written, no frame passed


@pytest.mark.rom
def test_written_values_survive_a_battle_a_map_change_a_save_and_continue(bridge):
    from harness.gen3.mode import read_mode
    from harness.gen3.reader import Reader
    a = _adapter(bridge, STATES / "fx_route1_overworld.state")
    p = a.profile
    r = Reader(bridge, p)
    for line in ("give potion 5", "give poke ball 3", "give tm01", "money 7777", "flag badge01_get on"):
        a.operator_command(line)
    key, sb1 = r.encryption_key(), r.sb1()

    def holds():
        s = r.snapshot()
        bag = {st.name: st.quantity for pocket in s.bag.values() for st in pocket}
        return (s.money, s.badges[0], bag) == (7777, True, {"Potion": 5, "Poké Ball": 3, "TM Case": 1,
                                                              "TM01 Focus Punch": 1})

    assert holds()
    for i in range(60):                 # into the grass until a wild battle starts
        _press(a, "UP" if i % 4 < 2 else ("LEFT" if i % 8 < 4 else "RIGHT"))
        if _screen(a).mode == "battle":
            break
    for _ in range(40):                 # run from it
        m = _screen(a)
        if m.mode == "overworld" and m.detail == "free":
            break
        if m.detail == "battle_action_menu" and "> RUN" not in m.text:
            _press(a, "RIGHT")      # FIGHT BAG / POKéMON RUN: RUN is bottom right
            _press(a, "DOWN")
        _press(a, "A", auto=True)
    assert _screen(a).detail == "free"
    assert (r.encryption_key(), r.sb1()) != (key, sb1)      # the game moved the blocks and renewed the key
    assert holds()

    for _ in range(40):                 # south into Pallet Town
        if r.map_id() == (3, 0):
            break
        if _press(a, "DOWN").stop_event == "blocked":
            _press(a, "LEFT")
    a.executor.settle()
    assert r.map_id() == (3, 0) and holds()

    _press(a, "START")                  # save through the game's own menu
    _cursor_to(a, "SAVE")
    _press(a, "A")
    assert _screen(a).text.startswith("Would you like to save the game?")
    _press(a, "A", auto=True)
    for _ in range(5):
        if _screen(a).detail == "free":
            break
        _press(a, "A", auto=True)
    assert _screen(a).detail == "free"

    # Soft reset, title screen, Continue: the values come back from the flash save.
    ql = p.symbol("gQuestLogState")
    bridge.set_keys([Button.A, Button.B, Button.START, Button.SELECT])
    bridge.step(5)
    bridge.set_keys([])
    bridge.step(300)
    replay = False
    for _ in range(300):
        m = read_mode(bridge, p)
        if bridge.read8(ql) in (2, 3) and m.mode == "overworld" and not replay:
            replay = True       # "Previously on your quest": the save block holds the replay's copy
            assert "replaying" in _refused(a, "money 1")
        if replay and bridge.read8(ql) not in (2, 3) and m.detail == "free" and m.idle:
            break
        bridge.press(Button.B if replay else Button.A, 6, 30)
        bridge.step(30)
    assert replay and read_mode(bridge, p).detail == "free"
    assert r.map_id() == (3, 0) and holds()
