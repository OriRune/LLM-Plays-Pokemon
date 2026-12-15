"""WP7.61: moving while surfing, on the bicycle and with Strength, told as the game did it.

From the log audit of Dec 8, 2026, of the Codex games ``runs/20261208-055106_gpt-6.2-sol_resume_full`` (sol),
``runs/20261208-055127_gpt-6.2-astra_resume_full`` (astra) and ``runs/20261208-055147_gpt-6.1-terra_resume_full``
(terra), each reproduced through ``act`` from the run's checkpoint first:

1. Surfing moves a tile in 8 frames and the bicycle in 6, so the 12-frame press went two tiles, and the feedback
   read any two-tile move as a ledge jump: "Moved 12 steps left (jumped down a ledge)" for 24 tiles (sol T2522),
   44 such false jumps in the three games. A press now holds ``fast_hold_frames`` (4) on the bicycle and while
   surfing the way the player faces (a surfer's turn takes 8 frames first, so a turning surfer keeps 12), and a
   two-tile move is a ledge jump only when the player object went over a ledge tile.
2. Walks overshot every step and gave up after ``MAX_REPLANS`` ("Walked 5 of 25 steps ... was blocked", sol
   T2566; 38 walks in all), and walk_around counted one tile a press on water (sol T2508).
3. A Strength push was told as a failure ("could not move from (13,17) into (13,16) ... a boulder is on (13,15)",
   sol T2598), the ``blocked`` stop dropped the rest of the reply, walk_around walked round the pushed boulder
   (astra T2115), and the note still said "face it and press A". A push is now told, does not stop the act, a
   detour after a push is refused, and the note says Strength is on.
4. SURF chosen from the party menu on the bicycle read ``other/unknown`` with no text (terra T3029): the party
   menu's "Let's enjoy cycling!" (``Task_CancelAfterAorBPress``) is read as a dialog.
5. A Cycling Road slope that carried the bicycle back was "could not move".
6. The parts of the current map came from the ROM layout alone, so after a Pokémon Mansion switch "no way you have
   used reaches the south-east part" stood beside "stairs (18,18) ... 17 steps from here" (astra T2187 to T2189).
7. A caught Pokémon's event took the battle's boxes, and "Come back! Go for it, VENUSAUR!" was the asked line for
   23 turns (sol T2476 to T2498).

Fixtures in ``tests/fixtures/wp761/`` (adapter sidecars keep only the milestones, the settle and the battle watch;
the fishing one also its events), each the named run's checkpoint replayed through ``act`` to the turn:
``sol_route19_surf`` (T2508's start: surfing at (16,9) on Route 19), ``terra_route18_bike`` (T3029's start: on the
bicycle at (14,10), Route 18), ``terra_fuchsia_bike_ledge`` (from there by go_to: on the bicycle at (6,33) above the
ledge (6,35) in Fuchsia City), ``terra_route17_slope`` (on the bicycle at the foot of Route 17's slope),
``sol_seafoam_strength`` (T2598's start: Seafoam B3F, Strength just used), ``sol_seafoam_hole`` (T2623's start:
facing a boulder above a hole), ``astra_seafoam_push_run`` (T2115's start: B2F, Strength on, a boulder to the
left), ``astra_mansion_switch`` (T2187's start: Pokémon Mansion 3F before the switch) and ``sol_fuchsia_fishing``
(T2461's start: Fuchsia City, the bag open before the fishing that ends in Goldeen's catch).
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import Button, Choose, Press, WalkAround, WalkTo
from harness.gen3 import actions as A
from harness.gen3 import events as E
from harness.gen3 import facts as F
from harness.gen3.tilemap import predict_step

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "wp761"
SURF = FIX / "sol_route19_surf.state"
BIKE = FIX / "terra_route18_bike.state"
BIKE_LEDGE = FIX / "terra_fuchsia_bike_ledge.state"
SLOPE = FIX / "terra_route17_slope.state"
STRENGTH = FIX / "sol_seafoam_strength.state"
HOLE = FIX / "sol_seafoam_hole.state"
PUSH_RUN = FIX / "astra_seafoam_push_run.state"
MANSION = FIX / "astra_mansion_switch.state"
FISHING = FIX / "sol_fuchsia_fishing.state"


# --- without the ROM ---------------------------------------------------------------------------------

def _view(pos):
    from harness.gen3.mode import ModeState
    ms = ModeState("overworld", "free", True, None, None, False, {})
    return A.View(ms, (1, 1), pos, "up")


def test_a_push_is_not_a_block():
    before, after = _view((13, 17)), _view((13, 17))
    assert A.decide(before, after, Button.UP, printed=False, changed=False) == (A.BLOCKED, 3)
    assert A.decide(before, after, Button.UP, printed=False, changed=False, pushed=True) == (None, 4)


def test_push_and_roll_words():
    assert A._push_phrase(A.BoulderPush((13, 16), (13, 15))) == "pushed the boulder from (13,16) to (13,15)"
    assert A._push_phrase(A.BoulderPush((6, 17), (6, 18), fell=True)) == (
        "pushed the boulder from (6,17) onto the hole at (6,18), and it fell through")
    snap = SimpleNamespace(x=12, y=159)
    r = SimpleNamespace(roll=((12, 158), (12, 159)), button=Button.UP, before=SimpleNamespace(snapshot=snap))
    assert A._roll_phrase(r) == "moved up to (12,158), then the slope carried you down to (12,159), where you started"


def test_two_tiles_are_a_ledge_jump_only_over_a_ledge():
    assert A._hopped(SimpleNamespace(ledge=True))
    assert A._hopped(SimpleNamespace(ledge=None))          # tiles not read: as before
    assert not A._hopped(SimpleNamespace(ledge=False))     # two steps on a bicycle or in the water


def test_travel_lines():
    assert F.travel_lines({"way": "surfing"}) == [
        "Travel: surfing (each direction press moves one tile over the water)"]
    assert F.travel_lines({"way": "bicycle", "strength": True}) == [
        "Travel: riding the bicycle (each direction press moves one tile)", F.STRENGTH_WORDS]
    assert F.travel_lines({}) == []


def test_battle_boxes_never_make_an_asked_line():
    texts = ["Wild GOLDEEN used PECK!", "PIDGEY, OK! Come back! Go for it, VENUSAUR!", "Gotcha! GOLDEEN was caught!"]
    e = E.Event(act=5, place="Fuchsia City", facts=["Goldeen joined the party"], kinds=["party"], texts=list(texts))
    assert E._asking_box(e) is not None                    # the words alone would ask (sol T2476)
    e.battle_texts = list(texts)
    assert E._asking_box(e) is None
    back = E.Event.from_json(e.to_json())
    assert back.battle_texts == texts and E._asking_box(back) is None


def test_surfers_blocked_water_is_blocked():
    from tests.test_tilemap import _corridor
    tm = _corridor(["~.~", "~@~", "..."], (1, 1), surfing=True)
    assert predict_step(tm, "up") == "move" and predict_step(tm, "left") == "blocked"


# --- with the ROM ------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, path: Path):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.load_checkpoint(path)
    return a


def _pos(a):
    s = a.executor.facts()[0].snapshot
    return s.x, s.y


def _press(a, button: Button, n: int = 1, walk_around: WalkAround | None = None):
    return a.act([Press(button, n)], auto_advance_text=True, walk_around=walk_around)


@pytest.mark.rom
def test_rom_surfing_one_press_is_one_tile(bridge):
    a = _adapter(bridge, SURF)
    assert "Travel: surfing (each direction press moves one tile over the water)" in a.observe().facts_text
    r = _press(a, Button.DOWN, 10)                         # sol T2508: was 6 presses for 12 tiles, then a detour
    assert r.feedback == "Moved 10 steps down." and _pos(a) == (16, 19)
    a = _adapter(bridge, SURF)
    _press(a, Button.DOWN, 6)
    for button, want in ((Button.RIGHT, (17, 15)), (Button.RIGHT, (18, 15)), (Button.LEFT, (17, 15)),
                         (Button.LEFT, (16, 15)), (Button.UP, (16, 14)), (Button.UP, (16, 13)),
                         (Button.DOWN, (16, 14)), (Button.LEFT, (15, 14)), (Button.DOWN, (15, 15))):
        r = _press(a, button)                              # turning (12 frames) or not (4): one tile each
        assert _pos(a) == want, (button, r.feedback)
        assert "ledge" not in r.feedback


@pytest.mark.rom
def test_rom_getting_in_and_out_of_the_water_is_told(bridge):
    a = _adapter(bridge, SURF)
    r = _press(a, Button.LEFT)                             # (15,9) is land: the surfer turns and gets off
    assert r.feedback == "Moved 1 step left. You got out of the water and are on foot." and _pos(a) == (15, 9)
    assert "Travel:" not in a.observe().facts_text
    _press(a, Button.RIGHT)
    a.act([Press(Button.A)], auto_advance_text=True)
    r = a.act([Choose("YES")], auto_advance_text=True)
    assert "You are surfing now." in r.feedback and _pos(a) == (16, 9)


@pytest.mark.rom
def test_rom_a_walk_while_surfing_arrives(bridge):
    a = _adapter(bridge, SURF)
    r = a.act([WalkTo(20, 30)], auto_advance_text=True)    # sol T2566: "Walked 5 of 25 steps ... was blocked"
    walk = r.details["walks"][0]
    assert r.feedback == "Walked 25 steps to (20,30)."
    assert walk["steps"] == walk["planned"] == 25 and walk["replans"] == 0


@pytest.mark.rom
def test_rom_blocked_water_is_told_blocked(bridge):
    from harness.gen3.tilemap import read_tilemap
    a = _adapter(bridge, SURF)
    _press(a, Button.DOWN, 4)                              # (16,13): (17,13) is water with a wall in it
    tm = read_tilemap(bridge, a.profile)
    assert predict_step(tm, "right") == "blocked"
    r = _press(a, Button.RIGHT)
    assert _pos(a) == (16, 13) and r.feedback.startswith("Turned right but could not move")


@pytest.mark.rom
def test_rom_bicycle_one_press_is_one_tile(bridge):
    a = _adapter(bridge, BIKE)
    assert "Travel: riding the bicycle (each direction press moves one tile)" in a.observe().facts_text
    for button, n, want in ((Button.RIGHT, 1, (15, 10)), (Button.RIGHT, 2, (17, 10)), (Button.LEFT, 3, (14, 10)),
                            (Button.UP, 1, (14, 9)), (Button.DOWN, 1, (14, 10))):
        r = _press(a, button, n)
        assert _pos(a) == want, (button, n, r.feedback)
        assert "ledge" not in r.feedback                   # terra T3044: "Moved 1 step right (jumped down a ledge)"
    a = _adapter(bridge, BIKE)
    r = a.act([WalkTo(13, 0)], auto_advance_text=True)
    assert r.feedback == "Walked 11 steps to (13,0)." and r.details["walks"][0]["replans"] == 0


@pytest.mark.rom
def test_rom_a_ledge_on_the_bicycle_is_still_a_jump(bridge):
    a = _adapter(bridge, BIKE_LEDGE)
    r = _press(a, Button.DOWN, 3)
    assert r.feedback == "Moved 3 steps down (jumped down a ledge)." and _pos(a) == (6, 37)


@pytest.mark.rom
def test_rom_a_slope_that_carries_the_bicycle_back_is_told(bridge):
    a = _adapter(bridge, SLOPE)
    _press(a, Button.LEFT)
    r = _press(a, Button.UP)
    # WP7.63: UP on the slope is held for as long as the bicycle climbs (to (12,138), below the wall at (12,137))
    assert r.feedback == ("Pressed UP: rode up the slope to (12,138), where the way up was blocked, then the slope "
                          "carried you down to (12,159), where you started.")
    assert r.stop_event is None and _pos(a) == (12, 159)


@pytest.mark.rom
def test_rom_surf_chosen_on_the_bicycle_is_a_message(bridge):
    from harness.gen3 import mode as M
    a = _adapter(bridge, BIKE)
    r = a.act([Press(Button.START), Choose("POKéMON"), Choose("GYARADOS"), Choose("SURF")], auto_advance_text=False)
    ms = M.read_mode(bridge, a.profile)
    assert (ms.mode, ms.detail, ms.idle, ms.text) == ("other", "dialog", True, "Let's enjoy cycling!")
    assert not r.settle_capped and "the screen changed" not in r.feedback


@pytest.mark.rom
def test_rom_a_push_is_told_and_the_act_goes_on(bridge):
    a = _adapter(bridge, STRENGTH)
    assert F.STRENGTH_WORDS in a.observe().facts_text
    r = a.act([Press(Button.RIGHT), Press(Button.UP, 2)], auto_advance_text=True,
              walk_around=WalkAround(2, 4))                # sol T2598
    assert r.feedback == ("Moved 1 step right, then pushed the boulder from (13,16) to (13,15), "
                          "then moved 1 step up.")
    assert _pos(a) == (13, 16)
    r = _press(a, Button.UP, 4, walk_around=WalkAround(2, 4))
    assert r.feedback == ("Pushed the boulder from (13,15) to (13,14), then moved 1 step up, "
                          "then could not move from (13,15) into (13,14).")
    assert r.blocked_note == ("A boulder is in the way at (13,14): Strength is on, but it cannot be pushed up "
                              "from here, because (13,13) past it is not free.")
    assert [d["refusal"] for d in r.details["detours"]] == ["pushed"]


@pytest.mark.rom
def test_rom_a_boulder_falls_through_a_hole(bridge):
    a = _adapter(bridge, HOLE)
    r = _press(a, Button.DOWN)                             # sol T2623: "Could not move down from (6,16) into (6,17)."
    assert r.feedback == "Pushed the boulder from (6,17) onto the hole at (6,18), and it fell through, and you stayed at (6,16)."


@pytest.mark.rom
def test_rom_no_walk_around_a_pushed_boulder(bridge):
    a = _adapter(bridge, PUSH_RUN)
    r = _press(a, Button.LEFT, 3, walk_around=WalkAround(2, 4))   # astra T2115: walked round it to (28,8)
    assert r.feedback == ("Pushed the boulder from (30,8) to (29,8), then moved 1 step left, "
                          "then pushed the boulder from (29,8) to (28,8), and you stayed at (30,8).")
    assert _pos(a) == (30, 8) and not r.details.get("detours")


@pytest.mark.rom
def test_rom_parts_follow_a_mansion_switch(bridge):
    from harness.gen3.parts import PartsBook
    a = _adapter(bridge, MANSION)
    s = a.executor.facts()[0].snapshot
    key = f"{s.map_group}.{s.map_num}"
    book = PartsBook.from_rom(bridge, a.profile)
    assert len(book.of(key).parts) == 3
    a.act([WalkTo(12, 6), Press(Button.UP), Press(Button.A)], auto_advance_text=True)
    a.act([Choose("YES")], auto_advance_text=True)        # the switch: gates open and close (setmetatile)
    book.refresh()
    mp = book.of(key)
    assert mp is not None and len(mp.parts) == 2
    stairs, here = mp.part_of((18, 17)), mp.part_of(_pos(a))       # (18,17): the tile above the stairs
    assert stairs is not None and stairs == here           # astra T2189: walked 17 steps to the stairs


@pytest.mark.rom
def test_rom_a_catch_leaves_the_battle_out_of_the_asked_line(bridge):
    a = _adapter(bridge, FISHING)
    turns = [[Choose("BAG")], [Choose("GOOD ROD"), Choose("USE")],
             [Press(Button.B), Press(Button.START), Choose("BAG"), Choose("GOOD ROD"), Choose("USE")],
             [Choose("FIGHT"), Choose("SLEEP POWDER")], [Choose("FIGHT"), Choose("SLEEP POWDER")],
             [Choose("BAG"), Choose("POKé BALL"), Choose("USE")], [Choose("FIGHT"), Choose("LEECH SEED")],
             [Choose("FIGHT"), Choose("SLEEP POWDER")],
             [Choose("POKéMON"), Choose("PIDGEY"), Choose("SHIFT")], [Choose("FIGHT"), Choose("TACKLE")],
             [Choose("POKéMON"), Choose("VENUSAUR"), Choose("SHIFT")],
             [Choose("BAG"), Choose("POKé BALL"), Choose("USE")], [Choose("NO")]]
    for actions in turns:                                  # sol T2461 to T2475, about as logged (WP2.30 pages the
                                                           # fishing texts, so the battle starts two turns sooner)
        a.observe()
        r = a.act(actions, auto_advance_text=True)
    assert "Goldeen joined the party" in r.feedback
    asked = a.observe().asked_text or ""
    assert "Go for it" not in asked and "Come back" not in asked
    ev = next(e for e in reversed(a.events.events) if "party" in e.kinds)
    assert any("Go for it, VENUSAUR!" in t for t in ev.battle_texts)
