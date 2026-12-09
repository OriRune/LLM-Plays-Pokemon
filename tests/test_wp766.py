"""WP7.66: seven faults of the Codex GPT-6 Luna game (``runs/20261209-033028_gpt-6-luna_resume_full``, played on
a13ca9c), each reproduced on the run's checkpoints first.

1. "No way to (26,2) was found from here: what stands at (28,4) is in the way" (T6000 to T6252, 46 walks): the item
   ball on Route 25 is reached past the beaten camper at (28,4) or past the small tree at (30,3), and
   ``pathfind.why_no_way`` named the first whose absence opened the way. Now every such one, a tree or a rock
   first, at most ``pathfind.MAX_BLOCKERS`` (``Executor._why``).
2. "Walked 3 steps and entered Route 24 (north-east part). No way on to Route 24 (west part) is known from here."
   (T6049, T6181, T6225): the north-east part jumps a ledge into the west part, a walk with no exit, and
   ``PlaceGuide.toward`` gave only exits. Now ``toward(..., walks=True)`` gives a ``K_WALK`` link and go_to walks
   onto the part's nearest ground.
3. ``{"choose": "DIGLETT Lv15"}`` on a party of two Digletts was "not an entry of this menu" with the entries listed
   "VENUSAUR, MAGIKARP, DIGLETT, DIGLETT, CANCEL" (T5128, T5429, T5499): a whole-word prefix of a line now matches,
   and a list whose labels repeat names the lines.
4. The goal menu offered "Go to Route 2: 3 things not checked", ``reachable`` true, from "in Route 2 (south-east
   part) (not reached by any way you have used): 3 things not checked" (T5476, picked): the pattern read "Route 2"
   and took the part and the caveat for how far it is. Now the part stays in the name and such a place is skipped.
5. With no PP left in any move the action menu said "FIGHT opens the move list with the cursor on RAZOR LEAF", the
   game used Struggle at once, and the move sent after FIGHT read 'could not choose "CUT" because no menu is open'
   (T5165 to T5871). Now ``mode.STRUGGLE_LINE``, and the result says Struggle was used, as for Encore (WP7.36).
6. The small tree (19,24) in Vermilion City, cut at T5357, stood again from T5438 (its flag is a temporary one) and
   was named only "checked"; a CUT from the party menu read "Chose CUT: the menu closed and you can move."
   (T5485, T5587). Now "The small tree at (19,24) is gone." and, once it stands again, "you cut it N turns ago, and
   it stands again" in the explored text and the notes on what blocked a move.
7. The facts said "Has Pokédex: yes" only; Luna threw its last balls at kinds it owned while chasing "10 kinds".
   Now "Has Pokédex: yes (owned 5 kinds, seen 61)", as the Pokédex's table of contents shows (checked on screen).

Fixtures (``tests/fixtures/wp766/``, each sidecar without ``transcript``, ``clues``, ``events`` and ``learned``):
``luna_turn6150`` (the run's ``turn_006150``, Route 25), ``luna_turn6182`` (``event_006182_stall``, Route 25's west
edge), ``luna_turn5355`` (``event_005355_field_move``, Vermilion City just after HM01 was taught) and
``luna_struggle`` (the run's ``turn_005800`` played on with Cut until no move had PP and the next wild battle's menu
was open, saved with this package's code).
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.gen3.actions import _offered, _why_words, match_choice
from harness.gen3.explore import MapMemory, Person, cleared_words
from harness.gen3.goal_menu import target_candidate, untried_candidates
from harness.gen3.mode import Choice
from harness.gen3.pathfind import Body, NoWay, why_no_way
from tests.test_pathfind import TextTerrain

FIX = Path(__file__).resolve().parent / "fixtures" / "wp766"


# --- 1. every single blocker --------------------------------------------------------------------

def test_every_one_whose_absence_alone_opens_the_way_is_named():
    t = TextTerrain(["#######",
                     "#@...##",
                     "#.##.##",
                     "#.##..#",
                     "#.###.#",
                     "#.....#"], bodies=(Body((1, 3), (1, 3), 3), Body((4, 2), (4, 2), 3)))
    # (5,3) is reached down the left past (1,3), or down the right past (4,2): either one gone opens it
    why = why_no_way(t, (1, 1), 3, (5, 3))
    assert why.reason == "people" and why.blockers == ((1, 3), (4, 2)) and why.near == (1, 3)
    assert _why_words(why, "(5,3)") == (": the way opens if any one of these is gone: something stands on (1,3); "
                                        "something stands on (4,2)")
    # a tree or a rock (``Body.fixed``, off the screen) is named first
    t.soft = (Body((5, 5), (5, 5), 3, fixed=True),)
    t.bodies = (Body((4, 2), (4, 2), 3),)
    assert why_no_way(t, (1, 1), 3, (5, 3)).blockers == ((5, 5), (4, 2))
    # one alone: as before
    one = TextTerrain(["#####",
                       "#@..#",
                       "##.##",
                       "##.##"], bodies=(Body((2, 2), (2, 2), 3),))
    assert why_no_way(one, (1, 1), 3, (2, 3)) == NoWay("people", (2, 2))


def test_named_words_are_used_when_a_caller_read_them():
    why = NoWay("people", (30, 3), blockers=((30, 3), (28, 4)),
                words=("a small tree is on (30,3)", "a person (camper) stands on (28,4)"))
    assert _why_words(why, "(26,2)") == (": the way opens if any one of these is gone: a small tree is on (30,3); "
                                         "a person (camper) stands on (28,4)")


# --- 3. a line's prefix, and repeated labels ------------------------------------------------------

PARTY = [Choice("VENUSAUR", "Lv47 HP 147/154"), Choice("MAGIKARP", "Lv6 HP 23/23"),
         Choice("DIGLETT", "Lv15 HP 32/32"), Choice("DIGLETT", "Lv16 HP 32/32"), Choice("CANCEL")]


def test_a_whole_word_prefix_of_a_line_finds_the_entry():
    assert match_choice(PARTY, "DIGLETT Lv15") == ("found", [2])
    assert match_choice(PARTY, "diglett lv16") == ("found", [3])
    assert match_choice(PARTY, "DIGLETT") == ("ambiguous", [2, 3])      # as before
    assert match_choice(PARTY, "DIGLETT Lv1") == ("unknown", [])          # not a whole word
    twins = [Choice("DIGLETT", "Lv15 HP 32/32"), Choice("DIGLETT", "Lv15 HP 20/32")]
    assert match_choice(twins, "DIGLETT Lv15") == ("ambiguous", [0, 1])
    assert match_choice([Choice("POTION", "x5")], "POTION") == ("found", [0])


def test_a_list_whose_labels_repeat_names_the_lines():
    assert _offered(SimpleNamespace(choices=PARTY)) == ["VENUSAUR Lv47 HP 147/154", "MAGIKARP Lv6 HP 23/23",
                                                        "DIGLETT Lv15 HP 32/32", "DIGLETT Lv16 HP 32/32", "CANCEL"]
    assert _offered(SimpleNamespace(choices=PARTY[:3])) == ["VENUSAUR", "MAGIKARP", "DIGLETT"]


# --- 4. the goal menu's places ----------------------------------------------------------------------

T5476 = ("The sign at (3,17) has not been read. Elsewhere, nearest first: in Vermilion City - House 1 (no way there "
         "known yet): the north not seen; in Route 2 (south-east part) (not reached by any way you have used): 3 "
         "things not checked; and 13 more places.")


def test_a_part_no_used_way_reaches_is_no_candidate():
    found = untried_candidates(T5476, "Vermilion City - Gym")
    assert [c["kind"] for c in found] == ["sign"]          # before: also "Go to Route 2: 3 things not checked"
    reached = untried_candidates(T5476.replace("not reached by any way you have used", "through 2 exits"),
                                 "Vermilion City - Gym")
    assert [(c["text"], c["reachable"]) for c in reached if c["kind"] == "elsewhere"] == \
        [("Go to Route 2 (south-east part): 3 things not checked", True)]
    around = untried_candidates("Elsewhere, nearest first: in Rock Tunnel - 1F (part around (22,12)) (through 1 "
                                "exit): 1 sign not read.", "Route 5")
    assert [c["text"] for c in around] == ["Go to Rock Tunnel - 1F (part around (22,12)): 1 sign not read"]


def test_the_target_line_keeps_the_part():
    line = ("Nothing left here. In Cerulean City (east part) (2 exits away, first through the door at (30,11), 5 "
            "steps from here (north of you)): the south side has not been seen.")
    c = target_candidate(line, "Route 5")
    assert c["text"] == "Go to Cerulean City (east part): the south side has not been seen"
    assert c["place"] == "Cerulean City (east part)"
    plain = target_candidate("Nothing left here. In Pallet Town (through the exit mat at (6,12), 5 steps from "
                             "here, then press DOWN): the north side has not been seen.", "Route 1")
    assert plain["text"] == "Go to Pallet Town: the north side has not been seen"


# --- 6. a tree that stands again ------------------------------------------------------------------

def test_a_tree_cut_before_that_stands_again_is_said_so():
    m = MapMemory("3.5", "Vermilion City", 40, 40)
    m.people[7] = Person("small tree", "thing", 19, 24, talked=True)
    m.cleared[7] = 10
    assert cleared_words(m, 7, 91) == "you cut it 81 turns ago, and it stands again"
    assert cleared_words(m, 7, 11) == "you cut it 1 turn ago, and it stands again"
    m.people[7].gone = True
    assert cleared_words(m, 7, 91) is None                    # gone now: not shown at all
    m.people[8] = Person("cracked rock", "thing", 5, 5)
    m.cleared[8] = 3
    assert cleared_words(m, 8, 5) == "you smashed it 2 turns ago, and it stands again"
    assert cleared_words(m, 9, 5) is None
    again = MapMemory.from_json("3.5", m.to_json())
    assert again.cleared == {7: 10, 8: 3}


# --- 7. the Pokédex counts --------------------------------------------------------------------------

def test_the_pokedex_line_counts_owned_and_seen():
    from harness.gen3.facts import _dex_text
    snap = SimpleNamespace(story=SimpleNamespace(has_pokedex=True), dex_owned=5, dex_seen=61)
    assert _dex_text(snap) == "yes (owned 5 kinds, seen 61)"
    assert _dex_text(SimpleNamespace(story=SimpleNamespace(has_pokedex=True), dex_owned=1, dex_seen=4)) == \
        "yes (owned 1 kind, seen 4)"
    assert _dex_text(SimpleNamespace(story=SimpleNamespace(has_pokedex=False), dex_owned=0, dex_seen=0)) == "no"


# --- the game ---------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, name):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.resume(FIX / name)
    return a


def _act(a, *items):
    from harness.core.interfaces import WalkAround
    from harness.core.reply import action_from_json
    r = a.act([action_from_json(i, "actions") for i in items], auto_advance_text=True, walk_around=WalkAround())
    o = a.observe()
    return r, o, re.search(r"Position: x=(\d+), y=(\d+)", o.facts_text).groups()


@pytest.mark.rom
def test_rom_both_blockers_of_the_route_25_item_ball_are_named(bridge):
    a = _adapter(bridge, "luna_turn6150.state")
    a.observe()
    r, _, at = _act(a, {"walk_to": [26, 2]})
    # before: "... no way on was found from (28,5): what stands at (28,4) is in the way."
    assert r.feedback == ("Walked 29 of 34 steps toward (26,2), then no way on was found from (28,5): the way opens if "
                          "any one of these is gone: a small tree is on (30,3); a person (camper) stands on (28,4).")
    assert r.details["walks"][0]["blockers"] == [[30, 3], [28, 4]] and at == ("28", "5")


@pytest.mark.rom
def test_rom_go_to_walks_over_the_ledge_into_the_west_part(bridge):
    a = _adapter(bridge, "luna_turn6182.state")
    a.observe()
    r, o, _ = _act(a, {"go_to": "Route 24 (west part)"})
    # before: "Walked 1 step and entered Route 24 (north-east part). No way on to Route 24 (west part) is known
    # from here."
    assert r.feedback == ("Walked 1 step and entered Route 24 (north-east part). Route 24 (west part) is a walk from "
                          "here, with no exit: send the same go_to again to go on.")
    r, o, at = _act(a, {"go_to": "Route 24 (west part)"})
    assert r.feedback == ("Walked 3 steps to (23,7), into Route 24 (west part). On the way you jumped down the ledge "
                          "at (23,6): it can only be jumped down from above.")
    assert at == ("23", "7")
    r, _, _ = _act(a, {"go_to": "Route 24 (west part)"})
    assert r.feedback == "You are already in Route 24 (west part)."


@pytest.mark.rom
def test_rom_no_pp_left_fight_uses_struggle(bridge):
    from harness.gen3.mode import STRUGGLE_LINE
    a = _adapter(bridge, "luna_struggle.state")
    o = a.observe()
    assert o.mode == "battle" and STRUGGLE_LINE in o.dialog_text
    assert "Razor Leaf 0/25, Sleep Powder 0/15, Leech Seed 0/10, Cut 0/30" in o.facts_text
    r, o, _ = _act(a, {"choose": "FIGHT"}, {"choose": "CUT"})
    # before: "Chose FIGHT: battle text appeared, ..., then could not choose "CUT" because no menu is open."
    assert r.feedback.startswith("Chose FIGHT: VENUSAUR has no PP left in any move, so FIGHT used STRUGGLE at once, "
                                 "with no move list, then \"CUT\" was not used: no move has PP left, so FIGHT used "
                                 "STRUGGLE. ")
    assert [c["ended"] for c in r.details["chooses"]] == ["chosen", "struggle"]
    a = _adapter(bridge, "luna_struggle.state")
    a.observe()
    r, _, _ = _act(a, {"choose": "FIGHT"}, {"choose": "STRUGGLE"})
    assert r.feedback.startswith("Chose FIGHT: VENUSAUR has no PP left in any move, so FIGHT used STRUGGLE at once, "
                                 "with no move list. The text was advanced")


@pytest.mark.rom
def test_rom_a_cut_tree_is_gone_and_later_stands_again(bridge):
    a = _adapter(bridge, "luna_turn5355.state")
    a.observe()
    _act(a, {"walk_to": [19, 24]}, {"button": "A", "count": 1})
    r, _, _ = _act(a, {"choose": "YES"})
    # before (T5357): "Answered YES. The text was advanced for you (1 box), and you can move again."
    assert r.feedback.endswith("and you can move again. The small tree at (19,24) is gone.")
    _act(a, {"button": "DOWN", "count": 2})
    _act(a, {"go_to": "Vermilion City - Pokémon Center 1F"})
    _act(a, {"button": "DOWN", "count": 2})                     # back out: the map is loaded again
    r, o, at = _act(a, {"walk_to": [19, 24]})
    assert at == ("19", "23")
    assert r.blocked_note == ("An object (small tree) is at (19,24): face it and press A to check it. You cut the "
                              "small tree at (19,24) 4 turns ago, and it stands again.")
    assert 'small tree (19,24) checked, showed "This tree looks like it can be CUT down!", you cut it 4 turns ago, ' \
           'and it stands again' in o.explored_reach_text
    # CUT from the party menu (T5485, T5587: "Chose CUT: the menu closed and you can move.")
    _act(a, {"button": "START", "count": 1}, {"choose": "POKéMON"}, {"choose": "VENUSAUR"})
    r, o, _ = _act(a, {"choose": "CUT"})
    assert r.feedback == "Chose CUT: the menu closed and you can move. The small tree at (19,24) is gone."
    assert r.details["cleared"] == ["The small tree at (19,24) is gone."]
    assert "small tree (19,24)" not in (o.explored_reach_text or "")


@pytest.mark.rom
def test_rom_the_facts_count_the_pokedex_as_its_screen_does(bridge):
    a = _adapter(bridge, "luna_turn6150.state")
    o = a.observe()
    # the Pokédex's table of contents on this save: "Seen: 61", "Owned: 5" (looked at on its screenshot)
    assert "Has Pokédex: yes (owned 5 kinds, seen 61)" in o.facts_text.splitlines()
