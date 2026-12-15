"""Doors used again and again, untried lists that point somewhere, the same text again and what
people said (WP7.12): ``explore.py`` (counts, unread signs, "Elsewhere", ``where_else``, quotes),
``actions.py`` (the way-back note, a walk_to off the map), ``adapter.py`` (the same-text sentence)
and ``tilemap.render`` (what people said, in "On screen").

The unit tests drive ``Explorer`` with hand-made tile maps and a real sidecar of the Gemma run of
Nov 29, 2026 (``tests/fixtures/repeats/``). The ``rom`` tests play through ``Gen3Adapter`` from that
run's turn-100 checkpoint in Oak's lab; frames of each step were checked by eye while writing them
(the player beside the three balls facing down, at the red devices, on the lab's mat, outside the
lab's door, beside Blue).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkTo
from harness.core.memory import estimate_tokens
from harness.gen3.explore import Exit, Explorer, MapMemory, Person, PeopleReading
from harness.gen3.tilemap import MapNotes, PersonNote, Thing, TileMap, render

U, D, L, R, A = Button.UP, Button.DOWN, Button.LEFT, Button.RIGHT, Button.A
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "repeats"


def window(map_id, rows, player, under=".", press=None, things=(), signs=None, sign_ids=None):
    return TileMap(map_id=map_id, left=0, top=0, rows=tuple(rows), player=player, facing="up", under=under,
                   press=press or {}, things=tuple(things), signs=signs or {}, sign_ids=sign_ids or {})


# --- 1. passes through an exit ----------------------------------------------------------

def _in_and_out(ex: Explorer, times: int) -> None:
    out = window((1, 1), ["..D..", "..@.."], (2, 1))
    room = window((2, 1), ["....", ".@.."], (1, 1), under="X", press={(1, 1): "down"})
    ex.begin_act()
    ex.update("1.1", "Town", 2, 1, out, (20, 20), None)
    for _ in range(times):
        ex.begin_act()
        ex.update("2.1", "Town - House", 1, 1, room, (4, 2), "up")
        ex.begin_act()
        ex.update("1.1", "Town", 2, 1, out, (20, 20), "down")


def test_exit_uses_are_counted_both_ways_and_shown_from_three():
    ex = Explorer()
    _in_and_out(ex, 1)
    door = ex.exit_at("1.1", (2, 0))
    assert (door.uses, door.passes) == (2, [2, 3])                       # in (act 2) and out (act 3)
    assert "- door (2,0): leads to Town - House\n" in ex.text("1.1", 2, 1) + "\n"     # WP7.49: full labels
    _in_and_out(ex, 1)
    assert ex.exit_at("1.1", (2, 0)).uses == 4 and ex.exit_at("2.1", (1, 1)).uses == 4
    assert "- door (2,0): leads to Town - House, used 4 times\n" in ex.text("1.1", 2, 1) + "\n"
    assert "- exit mat (1,1), press DOWN: leads to Town, used 4 times\n" in ex.text("2.1", 1, 1) + "\n"
    # passes older than the window are dropped as new ones come; the count of uses stays
    for _ in range(25):
        ex.begin_act()
    _in_and_out(ex, 1)
    door = ex.exit_at("1.1", (2, 0))
    assert door.uses == 6 and door.recent(ex.acts) == door.passes == [33, 34]


def test_counts_are_saved_and_old_memories_load_with_none():
    ex = Explorer()
    _in_and_out(ex, 2)
    saved = json.loads(json.dumps(ex.to_json()))
    assert saved["acts"] == 5
    assert saved["maps"]["1.1"]["exits"] == [[2, 0, "door", None, True, "Town - House", "Town - House", "2.1", "2.1",
                                              False, 4, [2, 3, 4, 5]]]
    fresh = Explorer()
    fresh.merge_json(saved)
    assert fresh.to_json() == ex.to_json() and fresh.acts == 5
    # a sidecar from before WP7.12: eight items per exit, seven per person, no acts
    old = Exit.from_json(["door", None, True, "A", None, "1.1", None, False])
    assert (old.uses, old.passes) == (0, [])
    person = Person.from_json(["boy", "person", 1, 2, True, False, False])
    assert (person.talks, person.same, person.said, person.quote, person.speaker) == (0, 0, None, None, None)
    real = json.loads((FIXTURES / "lab_turn100.state.adapter.json").read_text())["exploration"]
    loaded = Explorer()
    loaded.merge_json(real)
    assert loaded.acts == 0 and loaded.exit_at("4.3", (6, 12)).uses == 0
    assert ", used" not in loaded.text("4.3", 4, 2) and " times" not in loaded.text("4.3", 4, 2)


# --- 3. unread signs, and the places elsewhere ----------------------------------------------

def _two_places():
    town = MapMemory("3.0", "Pallet Town", 24, 20, seen={(x, y) for x in range(24) for y in range(20)},
                     edges={"left", "right"}, visit=2)
    town.exits = {(16, 13): Exit("door", used=True, leads_to="Pallet Town - Lab", leads_key="4.3",
                                 came_from="Pallet Town - Lab", came_key="4.3"),
                  (6, 7): Exit("door")}
    town.people = {2: Person("fat man", "person", 13, 17)}
    town.sign_tiles = {(9, 11): 111, (16, 16): 222}
    town.signs = {(16, 16): "OAK POKéMON RESEARCH LAB"}
    lab = MapMemory("4.3", "Pallet Town - Lab", 13, 14, seen={(x, y) for x in range(13) for y in range(14)},
                    edges={"up", "down", "left", "right"}, visit=3)
    lab.exits = {(6, 12): Exit("mat", "down", used=True, leads_to="Pallet Town", leads_key="3.0",
                               came_from="Pallet Town", came_key="3.0")}
    lab.people = {5: Person("item ball", "thing", 8, 4, talked=True)}
    lab.sign_tiles = {(6, 1): 333, (7, 1): 444}
    lab.signs = {(7, 1): "The SAVE option is on the MENU."}
    house = MapMemory("4.0", "Pallet Town - House", 12, 9, seen={(1, 1)}, edges={"up", "down", "left", "right"},
                      visit=1)
    house.people = {1: Person("woman", "person", 8, 4)}
    ex = Explorer()
    ex.maps = {"3.0": town, "4.3": lab, "4.0": house}
    return ex, town, lab


def test_unread_signs_are_named_and_a_place_with_nothing_left_points_elsewhere():
    ex, town, lab = _two_places()
    # two signs side by side with their own scripts are two signs; the read one is not offered
    assert lab.unread_signs() == [(6, 1)]
    assert ex.untried_text("4.3", 6, 12) == (
        "The sign at (6,1) has not been read. "
        "Elsewhere, nearest first: in Pallet Town (through 1 exit): 1 exit not tried, 1 person not talked to, "
        "the sign at (9,11) not read, the north and south not seen.")    # WP7.49: full labels
    # (until WP7.89 also "; in Pallet Town - House (no way there known yet): 1 person not talked to": another place no
    # known way leads to is not near)
    lab.signs[(6, 1)] = "PROF. OAK's notes"
    assert ex.untried_text("4.3", 6, 12).startswith("Elsewhere, nearest first: in Pallet Town (through 1 exit)")
    # one sign over two tiles (the same script), or a Center sign (no script) two tiles wide, is one
    town.sign_tiles.update({(10, 11): 111, (20, 3): 0, (21, 3): 0})
    assert town.unread_signs() == [(20, 3), (9, 11)]
    # a place with an exit, person or thing still to try does not point elsewhere
    lab.people[6] = Person("item ball", "thing", 9, 4)
    assert ex.untried_text("4.3", 6, 12) == "The item ball at (9,4) has not been checked."
    # the sign line goes only to the untried text; the explored text is as before
    assert "sign" not in ex.text("3.0", 16, 14).split("Signs read here")[0]


def test_the_real_memory_of_turn_150_points_out_of_the_lab():
    """At turn 150 of the run everything in the lab had been checked: the area notice fired there
    with an empty list (turns 121 to 181); now it names the town and the rival's house."""
    data = json.loads((FIXTURES / "turn150_memory.adapter.json").read_text())["exploration"]
    ex = Explorer()
    ex.merge_json(data)
    text = ex.untried_text("4.3", 6, 12)
    assert text == ("Elsewhere, nearest first: in Pallet Town (through 1 exit): 1 person not talked to, "
                    "the north and south not seen; in Pallet Town - Rival's House (through 2 exits): 1 person not talked to, "
                    "1 thing not checked, the north and east not seen.")
    assert estimate_tokens(text) < 60
    # in the town itself there is someone to talk to: no "Elsewhere"
    assert ex.untried_text("3.0", 16, 14) == ("The fat man at (13,17) has not been talked to. "
                                              "How far this place goes to the north and south has not been seen.")


# --- 2. a tile of another place -----------------------------------------------------------

def test_where_else_names_what_the_memory_holds_at_that_tile():
    ex, town, lab = _two_places()
    assert ex.where_else("4.3", (16, 13)) == "In Pallet Town, (16,13) is a door that leads here."
    # Since WP7.71 another place is named only when its thing leads here, or when the text the coordinates came
    # from names it (``named``; a town covers its buildings).
    assert ex.where_else("4.3", (6, 7)) is None
    assert ex.where_else("4.3", (6, 7), named="the door in Pallet Town") == "In Pallet Town, (6,7) is a door."
    assert ex.where_else("4.3", (9, 11), named="Pallet Town") == "In Pallet Town, (9,11) is a sign."
    assert ex.where_else("4.3", (13, 17), named="Pallet Town") == \
        "In Pallet Town, (13,17) is where you last saw the fat man."
    assert ex.where_else("3.0", (8, 4)) is None
    assert ex.where_else("3.0", (8, 4), named="Pallet Town") == (
        "In Pallet Town - Lab, (8,4) is the item ball; "   # latest visited first
        "in Pallet Town - House, (8,4) is where you last saw the woman.")
    assert ex.where_else("3.0", (6, 12)) == "In Pallet Town - Lab, (6,12) is an exit mat that leads here."
    assert ex.where_else("4.3", (40, 40)) is None


# --- 4 and 5. the same text again, and what each person said --------------------------------

def _talk(ex, text, talking=True):
    tm = window((1, 1), [".....", ".....", "....."], (2, 1),
                things=[Thing(3, 1, "spiky-haired boy", "person", 8), Thing(0, 0, "item ball", "thing", 5)])
    reading = PeopleReading("1.1", frozenset({5, 8}), frozenset(), 8 if talking else None,
                            (3, 1, "spiky-haired boy", "person") if talking else None)
    return ex.update("1.1", "Lab", 2, 1, tm, (13, 14), None, reading, text=text if talking else None,
                     dialog=talking)


def test_each_talk_is_counted_and_the_same_text_is_seen():
    ex = Explorer()
    _talk(ex, None, talking=False)
    for n in range(1, 6):
        ex.begin_act()
        _talk(ex, "BLUE: What, it's only RED?\nGramps isn't around.")
        _talk(ex, None, talking=False)
        assert ex.talks_done == [("1.1", 8, n)]
    boy = ex.maps["1.1"].people[8]
    assert (boy.talks, boy.same, boy.speaker, boy.quote) == (5, 5, "BLUE", "What, it's only RED? Gramps isn't around.")
    ex.begin_act()
    _talk(ex, "BLUE: Something else now.")                         # a different first box: kept instead
    _talk(ex, None, talking=False)
    assert ex.talks_done == [("1.1", 8, 1)] and boy.quote == "Something else now."
    assert 'spiky-haired boy "BLUE" (3,1) talked to 6 times, said "Something else now."' in ex.text("1.1", 2, 1)


def test_what_people_said_goes_into_on_screen():
    tm = window((1, 1), ["O....", "..@P.", "....P"], (2, 1),
                things=[Thing(0, 0, "item ball", "thing", 5), Thing(3, 1, "spiky-haired boy", "person", 8),
                        Thing(4, 2, "girl", "person", 9)])
    notes = MapNotes(people={8: PersonNote("BLUE", "What, it's only RED? Gramps isn't around.", "talked to"),
                             5: PersonNote(None, "Those are POKé BALLS.", "checked"),
                             9: PersonNote(None, None, "not talked to yet")})
    assert render(tm, notes).splitlines()[-2] == (
        'On screen: a item ball (0,0) checked, 1 spiky-haired boy "BLUE" (3,1) said "What, it\'s only RED? Gramps '
        'isn\'t around.", 2 girl (4,2) not talked to yet')          # a thing's text is in the explored text only
    assert render(tm) == render(tm, MapNotes())                    # nothing known: the screen alone
    assert "said" not in render(tm)                                # WP7.13: the plain map quotes nobody


def test_speaker_labels_are_only_what_the_game_printed():
    p = Person("man", "person", 0, 0)
    for box, speaker, quote in (("OAK: Hey! Wait! Don't go out!", "OAK", "Hey! Wait! Don't go out!"),
                                ("PROF. OAK: Now, RED!", "PROF. OAK", "Now, RED!"),
                                ("Those are POKé BALLS.\nThey contain POKéMON!", None,
                                 "Those are POKé BALLS. They contain POKéMON!"),
                                ("I study POKéMON as PROF. OAK's\nAIDE.", None, "I study POKéMON as PROF. OAK's AIDE."),
                                ("Hey! You have POKéMON! Come on! Let's battle 'em! " * 2, None,
                                 "Hey! You have POKéMON! Come on! Let's battle...")):
        p.heard(box)
        assert (p.speaker, p.quote) == (speaker, quote), box


# --- the real game ------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _lab(bridge):
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(bridge)
    adapter.load_checkpoint(FIXTURES / "lab_turn100.state")
    return adapter


def _act(adapter, *items):
    result = adapter.act(list(items), auto_advance_text=True)
    return result, adapter.observe()


@pytest.mark.rom
def test_rom_a_walk_to_a_tile_of_another_place(bridge):
    adapter = _lab(bridge)
    o = adapter.observe()
    assert o.location == "Pallet Town - Professor Oak's Lab" and (o.facts["x"], o.facts["y"]) == (4, 2)
    r, o = _act(adapter, WalkTo(16, 13))                     # the run's turns 101 and 118
    assert r.feedback == ("(16,13) is not in this place, which goes from (0,0) to (12,13). "
                          "In Pallet Town, (16,13) is a door that leads here.")
    assert r.stop_event is None and (o.facts["x"], o.facts["y"]) == (4, 2)
    assert r.details["walks"][0]["size"] == [13, 14]
    r, _ = _act(adapter, WalkTo(3, 40))
    assert r.feedback == "(3,40) is not in this place, which goes from (0,0) to (12,13)."


@pytest.mark.rom
def test_rom_the_same_ball_again_and_the_lab_points_elsewhere(bridge):
    adapter = _lab(bridge)
    o = adapter.observe()
    assert o.untried_text == "The item ball at (10,4) has not been checked. The sign at (6,1) has not been read."
    r, o = _act(adapter, WalkTo(10, 4), Press(A))
    assert (o.facts["x"], o.facts["y"], o.facts["facing"]) == (10, 3, "down")
    assert r.seen_text == ("Those are POKé BALLS.\nThey contain POKéMON!",) and r.blocked_note is None
    notes = [_act(adapter, Press(A))[0].blocked_note for _ in range(4)]
    assert notes == [None, None, "The item ball at (10,4) showed the same text as the last 3 times.",
                     "The item ball at (10,4) showed the same text as the last 4 times."]
    o = adapter.observe()
    # checked: off the untried list, which now names the places with something left
    assert o.untried_text == (
        "The sign at (6,1) has not been read. Elsewhere, nearest first: in Pallet Town (through 1 exit): "
        "1 person not talked to, the north and south not seen; in Pallet Town - Rival's House (through 2 exits): "
        "1 person not talked to, 1 thing not checked, the north and east not seen.")
    assert 'item ball (10,4) checked 5 times, showed "Those are POKé BALLS. They contain POKéMON!"' in o.explored_text
    assert "item ball (10,4)," in o.map_text and "showed" not in o.map_text


@pytest.mark.rom
def test_rom_in_and_out_of_the_lab(bridge):
    adapter = _lab(bridge)
    r, o = _act(adapter, WalkTo(6, 12), Press(D))
    assert o.location == "Pallet Town" and (o.facts["x"], o.facts["y"]) == (16, 14)
    assert r.blocked_note == "You are right outside the door of Pallet Town - Professor Oak's Lab: UP goes back in."
    r, o = _act(adapter, Press(U))
    assert r.blocked_note == "You are on the exit mat back to Pallet Town: DOWN goes back there."
    notes = []
    for _ in range(2):
        notes.append(_act(adapter, Press(D))[0].blocked_note)
        notes.append(_act(adapter, Press(U))[0].blocked_note)
    assert notes == [
        "You have gone through the door between Pallet Town and Pallet Town - Professor Oak's Lab 3 times in the last 3 turns.",
        "You have gone through the door between Pallet Town and Pallet Town - Professor Oak's Lab 4 times in the last 4 turns.",
        "You have gone through the door between Pallet Town and Pallet Town - Professor Oak's Lab 5 times in the last 5 turns.",
        "You have gone through the door between Pallet Town and Pallet Town - Professor Oak's Lab 6 times in the last 6 turns.",
        # WP7.13: the door gone in by; WP7.19: both ends named, the same sentence both ways
    ]
    o = adapter.observe()
    assert "- exit mat (6,12), press DOWN: leads to Pallet Town, used 6 times\n" in o.explored_text
    # after twenty turns away the count is old news; the note is not given again (6 uses)
    for _ in range(20):
        adapter.act([Press(R)], auto_advance_text=True)
        adapter.act([Press(L)], auto_advance_text=True)
    r, o = _act(adapter, Press(D))
    assert o.location == "Pallet Town" and r.blocked_note is None


@pytest.mark.rom
def test_rom_what_people_in_the_lab_said(bridge):
    adapter = _lab(bridge)
    before = adapter.observe()
    for target in ((5, 4), (11, 10), (3, 11)):              # Blue, then the two aides
        r, o = _act(adapter, WalkTo(*target), Press(A))
        assert r.seen_text, target
    assert (o.facts["x"], o.facts["y"]) == (4, 11)
    line = next(x for x in o.explored_text.splitlines() if x.startswith("People"))
    assert 'scientist (3,11) talked to, said "I study POKéMON as PROF. OAK\'s AIDE."' in line
    assert 'scientist (11,10) talked to, said the same' in line          # quoted once per line
    assert 'spiky-haired boy "BLUE" (5,4) talked to, said "What, it\'s only RED? Gramps isn\'t around."' in line
    on_screen = next(x for x in adapter.last_map_memory_text.splitlines() if x.startswith("On screen:"))
    on_screen = on_screen.split("; can be looked at")[0]          # the lab's bookshelves (WP7.14)
    assert on_screen == ('On screen: 1 worker (2,9) (wanders around) talked to, 2 scientist (11,10) said "I study POKéMON as '
                         'PROF. OAK\'s AIDE.", 3 scientist (3,11) said the same, exit mat (6,12) to Pallet Town')
    plain = next(x for x in o.map_text.splitlines() if x.startswith("On screen:"))   # WP7.13: the screen only
    assert plain.split("; can be looked at")[0] == \
        "On screen: 1 worker (2,9) (wanders around), 2 scientist (11,10), 3 scientist (3,11), exit mat (6,12)"
    adapter.act([WalkTo(5, 5)], auto_advance_text=True)
    o = adapter.observe()
    on_screen = next(x for x in adapter.last_map_memory_text.splitlines() if x.startswith("On screen:"))
    assert 'spiky-haired boy "BLUE" (5,4) said "What, it\'s only RED? Gramps isn\'t around."' in on_screen
    assert "item ball (8,4) checked" in on_screen or "item ball (8,4) not checked yet" in on_screen   # no quote
    assert "said" not in o.map_text
    o2 = o
    # the cost: what the memory heard, in both texts
    print("lab tokens before/after: map", estimate_tokens(before.map_text), estimate_tokens(o2.map_text),
          "explored", estimate_tokens(before.explored_text), estimate_tokens(o2.explored_text))
    assert estimate_tokens(o2.explored_text) - estimate_tokens(before.explored_text) < 80
