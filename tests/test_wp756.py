"""WP7.56: the last few tiles of a room's side, and a parting line that is no request.

1. A side was named only from a tile that brought ``MIN_GAIN`` (6) of its unseen ground on screen, so a
   side with fewer such tiles left was no target at all. In Qwen 4 35B's game of Dec 6, 2026
   (``runs/20261206-165517_*``) the north end of S.S. Anne 2F's corridor, (30,2) (the captain's door)
   and (30,3), was never on screen: once the player had seen the rest of the corridor from (28,9) the
   north side had 2 tiles left, and at T7465 the target became "Nothing left here. In S.S. Anne - 1F
   Corridor (...): the south side has not been seen." The model set its goal aside and never found the
   captain. Now a side whose unseen ground weighs less than ``MIN_GAIN`` is named from a tile that shows
   all of it (``_Window.least``), after ground not walked and before another place (``_small_side``).
2. The Cerulean Rocket's "I better get moving! Bye!" read as a request ("get moving"), so the asked line
   quoted it with TM28 Dig "still in your bag" for 1,500 turns, and every goal menu from T7151 to T7703
   offered 'Do what you were asked in Cerulean City: "Bye!"'. Now "get moving" said of the speaker is
   no request (``events._asks``), a TM or HM handed over holds up no request (``EventLog._for_errand``),
   and the goal menu's asked candidate quotes the sentence that asks, or is not offered.

Without the ROM: a made-up room, and the words. With the ROM (marked ``rom``): the run's turn-7450
checkpoint (``tests/fixtures/wp756/``), the player in S.S. Anne 3F's corridor at (1,4).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from harness.gen3 import events as ev
from harness.gen3 import goal_menu as gm
from harness.gen3.explore import SIDES, Explorer, MapMemory
from harness.gen3.pathfind import Distances
from tests.test_pathfind import TextTerrain

FIX = Path(__file__).resolve().parent / "fixtures" / "wp756"

# A corridor three tiles wide whose north end narrows to one tile, (2,2) and (2,3), never on screen.
CORRIDOR = TextTerrain(["######",
                        "######",
                        "##.###",
                        "##.###"] + ["##...#"] * 11 + ["######"])


def test_a_side_with_fewer_than_min_gain_tiles_left_is_still_named():
    ex = Explorer()
    m = ex.maps["1.6"] = MapMemory("1.6", "Corridor", CORRIDOR.width, CORRIDOR.height)
    m.seen = {(x, y) for x in range(m.width) for y in range(4, m.height)}
    m.closed = set(SIDES)
    m.edges = set(SIDES)
    m.stood.add((3, 12))
    t = ex.target("1.6", 3, 12, Distances(CORRIDOR, (3, 12), 3))
    # Ground not walked comes first: the last tiles of a side are named after it, before another place.
    assert t.text == "Ground you have not walked: (3,9), 3 steps from here (north of you)."
    ex.acts += 1
    m.stood.add((3, 9))
    t = ex.target("1.6", 3, 9, Distances(CORRIDOR, (3, 9), 3))
    # before: no side (2 tiles < MIN_GAIN) and no ground left: no target
    assert t is not None and t.text == ("The north side of this place has not been seen: (3,6), 3 steps from here "
                                        "(north of you), brings more of it into view.")
    m.seen |= {(2, 2), (2, 3)}                              # once on screen, nothing is left
    ex.acts += 1
    m.stood.add((3, 6))
    assert ex.target("1.6", 3, 6, Distances(CORRIDOR, (3, 6), 3)) is None


def test_a_small_side_is_what_weighs_less_than_min_gain():
    from harness.gen3.explore import _sides_by_size, _small_side
    m = MapMemory("3.1", "Town", 30, 20)
    sides = {"up": {(5, 0), (6, 0)}, "down": {(x, 19) for x in range(10)}, "left": set(), "right": set()}
    assert _small_side(sides["up"], m) and not _small_side(sides["down"], m)
    assert _small_side({(5, 0)}, m) and not _small_side({(5, -1)}, m)      # a tile past the edge weighs 6
    assert _sides_by_size(sides, m) == ["down", "up"]                         # by size (WP7.18), as before


ROCKET = ["GRUNT: Stop! I give up!\nI'll leave quietly!", "RED got ¥544\nfor winning!",
          "…Okay.\nI'll return the TM I stole.", "RED recovered TM28 from\nthe TEAM ROCKET GRUNT.",
          "RED put the TM28\nin the TM CASE.", "I better get moving!\nBye!"]


def test_get_moving_of_the_speaker_is_no_request():
    assert not ev._asks(ev._flat("I better get moving!\nBye!"))
    assert not ev._asks("I've got to get moving.") and not ev._asks("We'd better get moving!")
    assert ev._asks("Get moving, you two.") and ev._asks("You'd better get moving!")
    e = ev.Event(act=5358, place="Cerulean City", facts=["you won a battle with a trainer", "the bag gained TM28 Dig"],
                 kinds=["trainer", "item_gained"], texts=ROCKET, open=False)
    assert ev._asking_box(e) is None


def test_a_tm_handed_over_holds_up_no_request():
    log = ev.EventLog()
    e = ev.Event(act=10, place="Cerulean City", facts=["the bag gained TM28 Dig"], kinds=["item_gained"],
                 texts=["Here, take this TM!", "Please, take it to BILL in CERULEAN CITY."], open=False)
    # (a box that asks to carry something: since WP8.57 a key item held up only such a request or one naming it)
    log.events.append(e)
    log.acts = 11
    log._keys.add("TM28 Dig")                           # (as if read in Key Items: only key items hold a request)
    assert log.asked() == (e, ["TM28 Dig"])            # nothing says yet where the item is kept
    log._to_use.add("TM28 Dig")                         # a reading saw it in the TM Case pocket
    assert log.asked() == (e, [])                       # a request that handed nothing over ...
    log.events.append(ev.Event(act=14, place="Route 5", facts=["you won a battle with a trainer"],
                               kinds=["trainer"], texts=["Player defeated\nYOUNGSTER!"], open=False))
    log.acts = 15
    assert log.asked() is None                          # ... lapses at the next event LAPSE_ACTS later


OLD_LINE = ('1288 turns ago, in Cerulean City: "RED recovered TM28 from the TEAM ROCKET GRUNT. RED put the TM28 in '
            'the TM CASE. I better get moving! Bye!" You were given TM28 Dig, which is still in your bag.')
PARCEL = ('54 turns ago, in Viridian City - Mart: "Okay! Say hi to PROF. OAK for me! His order came in. Can I get '
          'you to take it to him?" You were given Oak\'s Parcel, which is still in your bag.')


def test_the_asked_candidate_quotes_the_sentence_that_asks():
    assert gm.asked_candidate(OLD_LINE) is None          # before: 'Do what you were asked ...: "Bye!"'
    c = gm.asked_candidate(PARCEL)
    assert c["text"] == ('Do what you were asked in Viridian City - Mart: "Can I get you to take it to him?" '
                         "(you were given Oak's Parcel)")
    oak = gm.asked_candidate('3 turns ago, in Pallet Town: "OAK: Hey! Wait! Don\'t go out! It\'s unsafe! I know! '
                             'Here, come with me!"')
    assert oak["text"] == 'Do what you were asked in Pallet Town: "Here, come with me!"'


# --- the game ---------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.resume(FIX / "qwen4_ssanne_turn7450.state")
    return a


def _act(a, *items):
    from harness.core.interfaces import WalkAround
    from harness.core.reply import action_from_json
    r = a.act([action_from_json(i, "actions") for i in items], auto_advance_text=True, walk_around=WalkAround())
    o = a.observe()
    return r, o, re.search(r"Position: x=(\d+), y=(\d+)", o.facts_text).groups()


@pytest.mark.rom
def test_rom_the_north_end_of_the_2f_corridor_stays_a_target_until_seen(bridge):
    a = _adapter(bridge)
    o = a.observe()
    assert o.asked_text is None          # before: the Rocket's "I better get moving! Bye!" with TM28 Dig
    _act(a, {"walk_to": [18, 2]})                                  # the stairs down to 2F, as at T7453
    _, o, at = _act(a, {"walk_to": [28, 12]})
    assert o.location == "S.S. Anne - 2F Corridor" and at == ("28", "12")
    assert a.target_text == ("The north side of this place has not been seen: (28,9), 3 steps from here (north of "
                             "you), brings more of it into view.")
    _, o, at = _act(a, {"button": "UP", "count": 3})
    assert at == ("28", "9")                    # 12 tiles of the north end now seen; 2 left: (30,2) and (30,3)
    assert a.target_text == "Ground you have not walked: (31,9), 3 steps from here (east of you)."   # as at T7464
    _, o, at = _act(a, {"walk_to": [31, 9]})
    # before (T7465): "Nothing left here. In S.S. Anne - 1F Corridor (through the stairs at (2,2), 40 steps
    # from here (west of you), then press RIGHT): the south side has not been seen."
    assert a.target_text == ("The north side of this place has not been seen: (31,6), 3 steps from here (north of "
                             "you), brings more of it into view.")
    # Following it meets the rival's scene (pret's coord events at (30..32,6)), the way to the captain.
    r, o, _ = _act(a, {"walk_to": [31, 6]})
    assert "a battle started (trainer's Pidgeotto Lv 19)" in r.feedback and o.mode == "battle"


@pytest.mark.rom
def test_rom_from_the_end_of_the_corridor_the_way_on_is_named(bridge):
    a = _adapter(bridge)
    a.observe()
    _act(a, {"walk_to": [18, 2]})
    _, o, at = _act(a, {"walk_to": [30, 7]})            # (30,7): (30,2) and (30,3) come on screen, no scene
    assert at == ("30", "7") and "(30,2)" in o.map_text
    assert a.target_text == ("A way out of here you have not used: the stairs (30,2), press RIGHT (walk_to goes through); 5 steps "
                             "from here to (30,2) (north of you).")
