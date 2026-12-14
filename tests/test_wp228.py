"""WP2.28: the Fly map, the Silph Co. elevator's floor list, and results that left things out.

From the log audit of the Codex games of Dec 8, 2026 (evening), each reproduced through ``act`` from the run's
checkpoint before the fix (the replayed turns gave their logged feedback):

1. The Fly map was read as the town map still loading (``Task_FlyMap``, not ``Task_RegionMap``): every press
   ran to the 1800-frame settle cap, "the screen changed. The game was still busy after LEFT x3, DOWN x2", and
   no text said where the cursor was (sol ``runs/20261208-183455_gpt-6.2-sol_resume_full`` T3702 to T3821,
   106 of 410 turns). A direction held 12 frames also moved the cursor three squares, so some places could not
   be reached with buttons at all; one press is one square now, on the town map too.
2. The Silph Co. elevator's "Which floor do you want?" list (special ``ListMenu``) was "a screen the harness
   cannot read", settled by the quiet rule, and no result said where the doors then led (terra
   ``runs/20261208-174037_gpt-6.1-terra_resume_full`` T3630, T3631).
3. Results: (a) a Revive on a benched, fainted member was told only through the active Pokémon's HP (sol
   ``runs/20261208-173957_gpt-6.2-sol_resume_full`` T3053, T3304); (b) a Full Restore's confusion cure was not
   told (terra T3778); (c) "Foe Charizard left the battle and foe Gyarados came out" after the Charizard
   fainted (sol T3303); (d) a gift Pokémon sent to the PC was told only in the seen text (terra
   ``runs/20261208-183455_gpt-6.1-terra_resume_full`` T4446); (f) "nothing changed after LEFT x2, UP x2"
   while "Got away safely!" was still waiting (sol ``runs/20261208-171149_gpt-6.2-sol_resume_full`` T2764).
4. The Coin Case's coins were in no facts line and no result (terra ``runs/20261208-171228_*`` T3404 to
   T3418).

Fixtures in ``tests/fixtures/wp228/`` (adapter sidecars keep only the milestones, the settle and the battle
watch), each the run's checkpoint replayed through ``act`` to the start of the named turn: ``sol_route16_t3702``
(Route 16, Pidgey knows Fly), ``terra_silph_elevator_t3630`` (inside the Silph Co. elevator at 1F),
``sol_gyarados_t3303`` (a trainer battle's "Will RED change POKéMON?" after the trainer's Charizard fainted,
Venusaur fainted on the bench), ``terra_full_restore_t3778`` (Full Restore's USE / CANCEL, Venusaur paralysed and
confused), ``terra_lapras_t4446`` (Silph Co. 7F with a full party, before the Lapras gift), ``sol_run_t2764``
(a wild Psyduck's action menu) and ``terra_coins_t3411`` (the Game Corner with the Coin Case at 0 coins).
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import Button, Choose, Press, WalkTo
from harness.gen3 import actions as A
from harness.gen3 import facts as F
from harness.gen3 import mode as M

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "wp228"
FLY = FIX / "sol_route16_t3702.state"
ELEVATOR = FIX / "terra_silph_elevator_t3630.state"
GYARADOS = FIX / "sol_gyarados_t3303.state"
FULL_RESTORE = FIX / "terra_full_restore_t3778.state"
LAPRAS = FIX / "terra_lapras_t4446.state"
RUN = FIX / "sol_run_t2764.state"
COINS = FIX / "terra_coins_t3411.state"

FLY_PLACES = [("ROUTE 4", 8, 3), ("CERULEAN CITY", 14, 3), ("ROUTE 10", 18, 3), ("PEWTER CITY", 4, 4),
              ("CELADON CITY", 11, 6), ("SAFFRON CITY", 14, 6), ("LAVENDER TOWN", 18, 6), ("VIRIDIAN CITY", 4, 8),
              ("VERMILION CITY", 14, 9), ("PALLET TOWN", 4, 11), ("FUCHSIA CITY", 12, 12), ("CINNABAR ISLAND", 4, 14)]
FLY_LIST = ", ".join(f"{n} (column {c}, row {r})" for n, c, r in FLY_PLACES)
FLOORS = ["11F", "10F", "9F", "8F", "7F", "6F", "5F", "4F", "3F", "2F", "1F", "EXIT"]


# --- without the ROM ---------------------------------------------------------------------------------

def test_cursor_words_keep_a_place_in_brackets_whole():
    phrase = "the Fly map opened, cursor on ROUTE 16 (column 7, row 6): you cannot fly here"
    assert A._CURSOR_WORDS.sub("", phrase) == "the Fly map opened"
    assert A._CURSOR_WORDS.sub("", "the bag opened, cursor on POTION, then x") == "the bag opened, then x"


def test_the_map_cursor_goes_square_by_square_rows_first():
    menu = M.Menu((M.Choice("VIRIDIAN CITY", at=(8, 4)), M.Choice("PALLET TOWN", at=(11, 4))), None,
                  layout=M.MAP, spot=(6, 7))
    assert A._cursor_toward(menu, 0, set()) == Button.DOWN
    assert A._cursor_toward(menu, 0, {Button.DOWN}) == Button.LEFT
    at = M.Menu(menu.choices, None, layout=M.MAP, spot=(8, 7))
    assert A._cursor_toward(at, 0, set()) == Button.LEFT


def test_the_fly_map_as_choices():
    menu = M.Menu((M.Choice("VIRIDIAN CITY", "(column 4, row 8)", at=(8, 4)),), None,
                  "FLY MAP: the cursor is on ROUTE 16 (column 7, row 6), where you cannot fly. Places you can fly to:",
                  layout=M.MAP, note="B goes back to the Pokémon list.", spot=(6, 7))
    assert M.choice_text(menu) == (
        "FLY MAP: the cursor is on ROUTE 16 (column 7, row 6), where you cannot fly. Places you can fly to:\n"
        "VIRIDIAN CITY (column 4, row 8)\nB goes back to the Pokémon list.\n"
        'Send {"choose": "VIRIDIAN CITY"} to pick one.')


def _battler(side, personality, hp, pct=None, species="Venusaur", status2=0, battler=0):
    return SimpleNamespace(side=side, battler=battler, personality=personality, hp=hp, max_hp=163,
                           hp_percent=pct if pct is not None else hp, species=species, nickname=species.upper(),
                           absent=False, status2=status2)


def _battle(*battlers):
    player = tuple(b for b in battlers if b.side == "player")
    foes = tuple(b for b in battlers if b.side == "opponent")
    return SimpleNamespace(battle=SimpleNamespace(battlers=battlers, player=player, opponents=foes), party=())


def test_a_foe_that_fainted_is_not_told_as_having_left():
    me = _battler("player", 1, 69, species="Fearow")
    first = _battle(me, _battler("opponent", 7, 0, 0, "Charizard", battler=1))
    last = _battle(me, _battler("opponent", 8, 100, 100, "Gyarados", battler=1))
    assert A._battle_changes(first, last) == "foe Charizard had fainted, and foe Gyarados came out (HP 100%)"
    first = _battle(me, _battler("opponent", 7, 40, 30, "Charizard", battler=1))
    assert A._battle_changes(first, last, fainted=frozenset({7})) == (
        "foe Charizard HP 30%→0% (fainted), and foe Gyarados came out (HP 100%)")
    assert A._battle_changes(first, last) == "foe Charizard left the battle and foe Gyarados came out (HP 100%)"


def test_confusion_that_ended_is_told():
    first = _battle(_battler("player", 1, 124, status2=2))
    assert A._confusion_sentences(first, _battle(_battler("player", 1, 180))) == ["Venusaur is no longer confused."]
    assert A._confusion_sentences(first, _battle(_battler("player", 1, 0))) == []          # fainted, not cured
    assert A._confusion_sentences(first, _battle(_battler("player", 1, 90, status2=1))) == []


def test_the_coin_case_carries_its_coins():
    stack = lambda i, n, q: SimpleNamespace(item_id=i, name=n, quantity=q)
    snap = SimpleNamespace(bag={"Key Items": [stack(260, "Coin Case", 1), stack(359, "Town Map", 1)]}, coins=50)
    assert F._bag_text(snap) == "KEY ITEMS: Coin Case x1 (holds 50 coins), Town Map x1"


def test_presses_on_a_waiting_text_box_say_so():
    seg = A._Seg("nothing", button=Button.LEFT, buttons=[Button.LEFT, Button.LEFT, Button.UP], count=3, on_text=True)
    assert A._phrase(seg, {}) == "LEFT x2, UP did nothing, because a text box was still on the screen"
    seg.on_text = False
    assert A._phrase(seg, {}) == "nothing changed after LEFT x2, UP"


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


def _act(a, *items):
    return a.act(list(items), auto_advance_text=True)


OPEN_FLY = (Press(Button.START), Choose("POKéMON"), Choose("PIDGEY"), Choose("FLY"))


@pytest.mark.rom
def test_rom_the_fly_map_is_read_idle(bridge):
    a = _adapter(bridge, FLY)
    r = _act(a, *OPEN_FLY)
    assert r.feedback.endswith("then chose FLY: the Fly map opened.")       # was "the town map opened" and busy
    assert not r.settle_capped and r.details["settles"][-1][0] == "idle"
    ms = M.read_mode(bridge, a.profile, menu=True)
    assert (ms.mode, ms.detail, ms.idle, ms.waiting_for) == ("other", "fly_map", True, "menu")
    assert ms.text == ("FLY MAP. The cursor is on:\n> ROUTE 16 (column 7, row 6): you cannot fly here\n"
                       f"You can fly to: {FLY_LIST}.\n{M.FLY_MAP_KEYS}")
    assert [(c.label, c.at) for c in ms.menu.choices] == [(n, (r, c)) for n, c, r in FLY_PLACES]
    assert ms.menu.cursor is None and ms.menu.spot == (6, 7) and ms.menu.layout == M.MAP
    assert a.observe().dialog_text.startswith(
        "FLY MAP: the cursor is on ROUTE 16 (column 7, row 6), where you cannot fly. Places you can fly to:\n"
        "ROUTE 4 (column 8, row 3)\n")
    assert "Mode: the Fly map is open: choosing where to fly" in a.observe().facts_text


@pytest.mark.rom
def test_rom_flying_with_buttons_one_square_a_press(bridge):
    a = _adapter(bridge, FLY, menu_choice=False)
    _act(a, *OPEN_FLY)
    r = _act(a, Press(Button.LEFT, 3), Press(Button.DOWN, 2))               # T3703's presses
    assert r.feedback == "Pressed LEFT x3, DOWN x2: cursor is now on VIRIDIAN CITY (column 4, row 8): A flies here."
    assert not r.settle_capped
    assert _act(a, Press(Button.UP)).feedback == "Pressed UP: cursor is now on ROUTE 2 (column 4, row 7): you cannot fly here."
    assert _act(a, Press(Button.A)).feedback == "Nothing changed after A."    # not a place to fly to
    _act(a, Press(Button.DOWN))
    r = _act(a, Press(Button.A))
    assert r.feedback == "Pressed A: flew to Viridian City and landed at (26,27)."
    o = a.observe()
    assert o.location == "Viridian City" and o.mode == "overworld"


@pytest.mark.rom
def test_rom_choosing_a_place_on_the_fly_map(bridge):
    a = _adapter(bridge, FLY)
    _act(a, *OPEN_FLY)
    r = _act(a, Choose("INDIGO PLATEAU"))           # not visited: not offered
    assert r.feedback.startswith('"INDIGO PLATEAU" is not an entry of this menu, so nothing was chosen. '
                                 "The entries are: ROUTE 4, CERULEAN CITY,")
    r = _act(a, Choose("CERULEAN CITY"))
    assert r.feedback == "Chose CERULEAN CITY: flew to Cerulean City and landed at (22,20)."
    assert r.details["chooses"][0]["moves"] == ["UP"] * 3 + ["RIGHT"] * 7
    assert a.observe().location == "Cerulean City"


@pytest.mark.rom
def test_rom_b_leaves_the_fly_map(bridge):
    a = _adapter(bridge, FLY)
    _act(a, *OPEN_FLY)
    r = _act(a, Press(Button.B))
    assert r.feedback == "Pressed B: went back to the Pokémon list, cursor on PIDGEY."


@pytest.mark.rom
def test_rom_the_silph_elevator_floor_list(bridge):
    a = _adapter(bridge, ELEVATOR, menu_choice=False)
    r = _act(a, WalkTo(0, 2), Press(Button.A))
    assert r.feedback.endswith("facing up, then a choice menu appeared.")     # was "a screen the harness cannot read"
    ms = M.read_mode(bridge, a.profile, menu=True)
    assert (ms.mode, ms.detail, ms.idle) == ("other", "multichoice", True)
    assert ms.text == "Which floor do you want?\nNow on: 1F\n" + "\n".join(
        ("> " if f == "1F" else "  ") + f for f in FLOORS)
    assert [c.label for c in ms.menu.choices] == FLOORS
    assert _act(a, Press(Button.UP)).feedback == "Pressed UP: cursor is now on 2F."


@pytest.mark.rom
def test_rom_riding_the_elevator_names_where_the_doors_lead(bridge):
    a = _adapter(bridge, ELEVATOR)
    _act(a, WalkTo(0, 2), Press(Button.A))
    r = _act(a, Choose("10F"))
    assert r.feedback == ("Chose 10F: the dialog closed and you can move. "
                          "The elevator went to 10F: its doors now lead to Silph Co. - 10F.")
    r = _act(a, WalkTo(0, 2), Press(Button.A))
    assert "Now on: 10F" in M.read_mode(bridge, a.profile).text
    r = _act(a, Choose("10F"))                          # the same floor: the car does not move
    assert "elevator" not in r.feedback
    r = _act(a, WalkTo(2, 5))
    assert a.observe().location == "Silph Co. - 10F"


@pytest.mark.rom
def test_rom_a_foe_that_fainted_and_a_revive_on_the_bench(bridge):
    a = _adapter(bridge, GYARADOS)
    r = _act(a, Choose("NO"))
    assert r.feedback == "Answered NO. Foe Charizard had fainted, and foe Gyarados came out (HP 100%)."
    r = _act(a, Choose("BAG"), Choose("REVIVE"), Choose("USE"), Choose("VENUSAUR"))   # T3304
    assert r.feedback.endswith("Your Fearow HP 69→49/69. Bag lost Revive x1. "
                               "Venusaur (not on the field) HP 0→81/163 (revived).")


@pytest.mark.rom
def test_rom_a_full_restore_that_ends_confusion(bridge):
    a = _adapter(bridge, FULL_RESTORE)
    r = _act(a, Choose("USE"), Choose("VENUSAUR"))
    assert r.feedback.endswith("Your Venusaur HP 124→180/187. Bag lost Full Restore x1. "
                               "Venusaur's paralysis was cured. Venusaur is no longer confused.")


@pytest.mark.rom
def test_rom_a_gift_sent_to_the_pc(bridge):
    a = _adapter(bridge, LAPRAS)
    r = _act(a, WalkTo(0, 7), Press(Button.A))
    assert r.seen_text[-1] == "RED obtained a LAPRAS from\nthe SILPH employee!"
    assert r.feedback.endswith("now a question is waiting. "
                               'Lapras joined your Pokémon and was sent to the PC, box "BOX1", because the party is full.')
    r = _act(a, Choose("NO"))
    assert "BOX1" in r.seen_text[1] and "PC" not in r.feedback


@pytest.mark.rom
def test_rom_direction_presses_on_a_waiting_box(bridge):
    a = _adapter(bridge, RUN)
    # item 112: after a choose the text is paged first, and the presses then move the player (they had been spent on it)
    r = _act(a, Choose("RUN"), Press(Button.LEFT, 2), Press(Button.UP, 2))
    assert r.feedback.startswith("Chose RUN: battle text appeared, then the text was advanced for you (1 box) and you got "
                                 "away from the battle, then moved 2 steps left")
    a = _adapter(bridge, RUN)
    r = a.act([Choose("RUN"), Press(Button.LEFT, 2), Press(Button.UP, 2)])     # with no auto-advance, as before
    assert "LEFT x2, UP x2 did nothing, because a text box was still on the screen" in r.feedback


@pytest.mark.rom
def test_rom_coins(bridge):
    a = _adapter(bridge, COINS)
    assert "Coin Case x1 (holds 0 coins)" in a.observe().facts_text
    r = _act(a, WalkTo(13, 7), Press(Button.A))
    assert r.seen_text[-1] == "RED received 20 COINS\nfrom the nice guy."
    assert r.feedback.endswith("Coins 0→20.")
    assert "Coin Case x1 (holds 20 coins)" in a.observe().facts_text


@pytest.mark.rom
def test_rom_each_idle_frame_of_the_fly_map_and_the_floor_list_takes_a_press(bridge):
    import struct
    for path, lead, button in ((FLY, OPEN_FLY, Button.LEFT), (ELEVATOR, (WalkTo(0, 2), Press(Button.A)), Button.UP)):
        a = _adapter(bridge, path)
        _act(a, *lead)
        p = a.profile

        def where():
            if path == FLY:
                return struct.unpack("<hh", bridge.read_range(bridge.read32(p.symbol("sMapCursor")), 4))
            return M.read_mode(bridge, p).text
        bridge.set_keys([])
        for _ in range(6):
            bridge.step(1)
            assert M.read_mode(bridge, p).idle
            snap, was = bridge.state_bytes(), where()
            bridge.set_keys([button])
            bridge.step(M.REGION_MAP_HOLD_FRAMES)
            bridge.set_keys([])
            bridge.step(p.press_release_frames)
            assert where() != was
            bridge.load_state_bytes(snap)
