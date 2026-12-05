"""The visit record (WP7.15): ``explore.py`` ("Visits": counts per place, the last visit of each, the
last map changes, the arrival and departure notes, the route line) and ``adapter.py`` (the visit
note of an act, the route line of an observation, the repeat count it replaces).

The unit tests drive ``Explorer`` with hand-made tile maps. The ``rom`` test plays through
``Gen3Adapter`` from turn 100 of the Gemma 4 12B run of Nov 29, 2026 (17:31), in Oak's lab
(``tests/fixtures/visits/``): lab, town, lab, town, your house, town, lab, with conversations, and a
checkpoint saved and loaded in the middle.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkTo
from harness.gen3.explore import MAX_CROSSINGS, NOTES_CHARS, Explorer, PeopleReading, _fold
from harness.gen3.tilemap import Thing, TileMap

U, D, A = Button.UP, Button.DOWN, Button.A
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "visits"
TOWN, HOUSE, LAB = "1.1", "2.1", "2.2"
NAMES = {TOWN: "Town", HOUSE: "Town - House", LAB: "Town - Lab"}


def window(map_id, rows, player, under=".", press=None, things=()):
    return TileMap(map_id=map_id, left=0, top=0, rows=tuple(rows), player=player, facing="up", under=under,
                   press=press or {}, things=tuple(things))


def town():
    return window((1, 1), ["..D.D..", "..@...."], (2, 1))


def inside(key, things=()):
    return window(tuple(int(v) for v in key.split(".")), ["....", ".@.."], (1, 1), under="X",
                  press={(1, 1): "down"}, things=things)


PEOPLE = {HOUSE: [Thing(3, 0, "woman", "person", 1)],
          LAB: [Thing(3, 0, "spiky-haired boy", "person", 8), Thing(0, 0, "item ball", "thing", 5)]}


def reading(key, talking=None):
    things = {t.local_id: t for t in PEOPLE.get(key, ())}
    at = None if talking is None else (things[talking].x, things[talking].y, things[talking].word,
                                       things[talking].category)
    return PeopleReading(key, frozenset(things), frozenset(), talking, at)


def go(ex: Explorer, key: str, button: str | None) -> None:
    """One act: arrive on ``key`` (into a building with UP onto its mat; out with DOWN below the
    door that leads to it)."""
    ex.begin_act()
    if key == TOWN:
        x = 2 if ex._last is None or ex._last[0] != LAB else 4
        tm = window((1, 1), ["..D.D..", "".join("@" if i == x else "." for i in range(7))], (x, 1))
        ex.update(TOWN, NAMES[TOWN], x, 1, tm, (7, 2), button, reading(TOWN))
    else:
        if ex._last is None or ex._last[0] == TOWN:        # walk under the door first
            ex.update(TOWN, NAMES[TOWN], 2 if key == HOUSE else 4, 1, town(), (7, 2), None, reading(TOWN))
        ex.update(key, NAMES[key], 1, 1, inside(key, PEOPLE[key]), (4, 2), button, reading(key))


def talk(ex: Explorer, key: str, lid: int, text: str) -> None:
    ex.begin_act()
    ex.update(key, NAMES[key], 1, 1, inside(key, PEOPLE[key]), (4, 2), None, reading(key, lid), dialog=True,
              text=text)
    ex.update(key, NAMES[key], 1, 1, inside(key, PEOPLE[key]), (4, 2), None, reading(key))


def started() -> Explorer:
    ex = Explorer()
    ex.begin_act()
    ex.update(TOWN, NAMES[TOWN], 2, 1, town(), (7, 2), None, reading(TOWN))
    return ex


# --- the record ----------------------------------------------------------------------------

def test_the_start_counts_once_and_each_arrival_once():
    ex = started()
    assert ex.stays[TOWN].count == 1 and ex.crossings == [] and ex.visit_note() is None
    ex.update(TOWN, NAMES[TOWN], 3, 1, town(), (7, 2), "right", reading(TOWN))     # a step: nothing
    assert ex.stays[TOWN].count == 1
    go(ex, HOUSE, "up")
    assert (ex.stays[TOWN].count, ex.stays[HOUSE].count) == (1, 1)
    assert ex.crossings == [(TOWN, HOUSE, 2)]
    last = ex.stays[TOWN].last
    assert (last.began, last.ended, last.talks, last.met) == (1, 2, 0, {})
    go(ex, TOWN, "down")
    assert ex.stays[TOWN].count == 2 and ex.crossings[-1] == (HOUSE, TOWN, 3)
    for _ in range(10):
        go(ex, HOUSE, "up")
        go(ex, TOWN, "down")
    assert len(ex.crossings) == MAX_CROSSINGS and ex.crossings[-1] == (HOUSE, TOWN, 23)


def test_conversations_of_a_visit_and_who_was_met_before():
    ex = started()
    go(ex, LAB, "up")
    talk(ex, LAB, 8, "BLUE: What, it's only RED?\nGramps isn't around.")
    talk(ex, LAB, 5, "Those are POKé BALLS.")
    talk(ex, LAB, 8, "BLUE: What, it's only RED?\nGramps isn't around.")
    go(ex, TOWN, "down")
    v = ex.stays[LAB].last
    assert (v.talks, v.checks, v.met) == (2, 1, {8: ("person", False), 5: ("thing", False)})
    assert v.last == [8, "person", "spiky-haired boy", "BLUE", "What, it's only RED? Gramps isn't around."]
    go(ex, LAB, "up")
    talk(ex, LAB, 5, "Those are POKé BALLS.")         # met before this visit now
    go(ex, TOWN, "down")
    v = ex.stays[LAB].last
    assert (v.talks, v.checks, v.met, v.last[3:]) == (0, 1, {5: ("thing", True)}, [None, "Those are POKé BALLS."])


def test_the_arrival_and_departure_notes():
    ex = started()
    for _ in range(2):
        go(ex, LAB, "up")
        talk(ex, LAB, 8, "BLUE: What, it's only RED?\nGramps isn't around.")
        go(ex, TOWN, "down")
    # the lab has 2 visits, the town 3: arriving in the town gives the arrival note alone
    assert ex.visit_note().text == "Town, visit 3. You last left it 2 turns ago. On that visit you talked to nobody."
    saved = json.loads(json.dumps(ex.to_json()))
    go(ex, LAB, "up")                        # lab visit 3; the town (3 visits) was left: both notes
    note = ex.visit_note()
    assert note.text == (        # the quote is left out to keep both under NOTES_CHARS
        "Town - Lab, visit 3. You last left it 1 turn ago. On that visit you talked to 1 person you had talked to before. "
        "The exit mat at (1,1) leads back to Town, which you have now visited 3 times.")
    assert len(note.text) <= NOTES_CHARS and note.door == (1, 1) and note.arrival and note.departure
    alone = Explorer()                       # the same with the town visited less: the arrival note alone
    alone.merge_json(saved)
    alone.stays[TOWN].count = 1
    go(alone, LAB, "up")
    assert alone.visit_note().text == (
        "Town - Lab, visit 3. You last left it 1 turn ago. On that visit you talked to 1 person you had talked to before; "
        "the last, BLUE, said \"What, it's only RED? Gramps isn't around.\"")
    talk(ex, LAB, 8, "BLUE: Gramps isn't around.")
    talk(ex, LAB, 5, "Those are POKé BALLS.")
    ex.stays[TOWN].count = 1                   # (so that only the departure note is given)
    go(ex, TOWN, "down")
    note = ex.visit_note()
    assert note.text == ("The door at (4,0) leads back to Town - Lab, which you have now visited 3 times. On the visit you "
                         "just finished you talked to 1 person you had talked to before, and checked 1 thing you "
                         "had not checked before.")
    assert note.door == (4, 0) and not note.arrival
    ex.begin_act()                             # a later act with no map change: no note
    assert ex.visit_note() is None


def test_both_notes_stay_short_the_quote_goes_first():
    ex = started()
    for _ in range(3):
        go(ex, LAB, "up")
        talk(ex, LAB, 8, "BLUE: " + "Gramps isn't around, he went out to look at something far away. " * 2)
        talk(ex, LAB, 5, "Those are POKé BALLS.")
        go(ex, TOWN, "down")
    go(ex, LAB, "up")
    note = ex.visit_note()
    # WP7.49: the full label "Town - Lab" leaves the most compact form one character over NOTES_CHARS
    assert note.arrival and note.departure and len(note.text) <= NOTES_CHARS + len("Town - ")
    assert '"' not in note.text and note.text.endswith("which you have now visited 4 times.")
    assert "On the visit you just finished" not in note.text            # the departure note's first sentence


def test_the_route_line_folds_a_repeated_cycle():
    ex = started()
    go(ex, HOUSE, "up")
    go(ex, TOWN, "down")
    go(ex, LAB, "up")
    assert ex.route_text(LAB) is None                     # 3 changes
    go(ex, TOWN, "down")
    assert ex.route_text(TOWN) == "Places in order, last 4 turns: Town → Town - House → Town → Town - Lab → Town"
    for _ in range(3):
        go(ex, LAB, "up")
        go(ex, TOWN, "down")
    assert ex.route_text(TOWN) == "Places in order, last 10 turns: Town → Town - House → (Town → Town - Lab) 4 times → Town"
    assert ex.route_text(LAB) == ex.route_text(TOWN)      # every place by its full label (WP7.49)
    for _ in range(27):                                   # thirty acts later only the newest are in the window
        ex.begin_act()
    assert ex.route_text(TOWN) is None


def test_fold():
    assert _fold(list("TLTLTLT")) == [(["T", "L"], 3), (["T"], 1)]
    assert _fold(list("THTLTLTL")) == [(["T"], 1), (["H"], 1), (["T", "L"], 3)]
    assert _fold(list("ABCABCD")) == [(["A", "B", "C"], 2), (["D"], 1)]
    assert _fold(list("ABAC")) == [(["A"], 1), (["B"], 1), (["A"], 1), (["C"], 1)]


def test_saved_and_merged_without_a_new_visit():
    ex = started()
    for _ in range(2):
        go(ex, LAB, "up")
        talk(ex, LAB, 8, "BLUE: Gramps isn't around.")
        go(ex, TOWN, "down")
    go(ex, HOUSE, "up")
    saved = json.loads(json.dumps(ex.to_json()))
    assert set(saved["stays"]) == {"places", "crossings", "current"}
    fresh = Explorer()
    fresh.forget_position()
    fresh.merge_json(saved)
    assert fresh.to_json() == ex.to_json()
    # the first reading after a load is the visit going on: no arrival, no count
    fresh.update(HOUSE, NAMES[HOUSE], 1, 1, inside(HOUSE, PEOPLE[HOUSE]), (4, 2), None, reading(HOUSE))
    assert fresh.to_json() == ex.to_json() and fresh.visit_note() is None
    # the same adapter loading its own checkpoint: forget_position then merge
    ex.forget_position()
    ex.merge_json(saved)
    ex.update(HOUSE, NAMES[HOUSE], 1, 1, inside(HOUSE, PEOPLE[HOUSE]), (4, 2), None, reading(HOUSE))
    assert ex.to_json() == saved
    go(ex, TOWN, "down")
    assert ex.stays[TOWN].count == 4 and ex.stays[HOUSE].last.began == 8


def test_an_old_memory_loads_and_counts_from_now():
    data = json.loads((FIXTURES / "lab_turn100.state.adapter.json").read_text())["exploration"]
    assert "stays" not in data
    ex = Explorer()
    ex.forget_position()
    ex.merge_json(data)
    assert ex.stays == {} and ex.crossings == [] and ex.acts == 100
    tm = window((4, 3), ["....", ".@.."], (1, 1))
    ex.update("4.3", "Pallet Town - Professor Oak's Lab", 6, 12, tm, (13, 14), None)
    assert ex.stays["4.3"].count == 1 and ex.crossings == [] and ex.visit_note() is None
    assert "stays" in ex.to_json()


# --- the real game ------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _act(adapter, *items):
    result = adapter.act(list(items), auto_advance_text=True)
    return result, adapter.observe()


@pytest.mark.rom
def test_rom_lab_town_lab_town_house_town_lab(bridge, tmp_path):
    from harness.gen3.adapter import Gen3Adapter
    ad = Gen3Adapter(bridge)
    ad.load_checkpoint(FIXTURES / "lab_turn100.state")        # a sidecar from before WP7.15
    o = ad.observe()
    assert (o.location, o.facts["x"], o.facts["y"], o.route_text) == ("Pallet Town - Professor Oak's Lab", 4, 11, None)
    assert {k: s.count for k, s in ad.explorer.stays.items()} == {"4.3": 1}
    notes = []
    for items in ([WalkTo(3, 11), Press(A)], [WalkTo(5, 4), Press(A)], [WalkTo(6, 12), Press(D)], [Press(U)],
                  [WalkTo(11, 10), Press(A)], [WalkTo(6, 12), Press(D)]):
        r, o = _act(ad, *items)
        notes.append((r.visit_note, r.visit_note_replaces, o.route_text))
    assert o.location == "Pallet Town" and notes == [(None, None, None)] * 6         # 2 visits each so far
    assert r.blocked_note.startswith("You have gone through the door between Pallet Town and Pallet Town - "
                                     "Professor Oak's Lab 7 times")                    # WP7.12; WP7.19 both ends
    # a checkpoint saved and loaded here keeps every count and makes no visit
    path = tmp_path / "mid.state"
    before = ad.explorer.to_json()
    ad.save_checkpoint(path)
    fresh = Gen3Adapter(bridge)
    fresh.load_checkpoint(path)
    fresh.observe()
    assert fresh.explorer.to_json() == before
    assert {k: s.count for k, s in fresh.explorer.stays.items()} == {"3.0": 2, "4.3": 2}
    ad = fresh

    r, o = _act(ad, WalkTo(6, 7))
    assert o.location == "Pallet Town - your house 1F" and r.visit_note is None
    assert o.route_text == ("Places in order, last 5 turns: (Pallet Town - Professor Oak's Lab → Pallet Town) 2 times → "
                            "Pallet Town - your house 1F")
    r, o = _act(ad, WalkTo(8, 4), Press(A))
    assert r.seen_text and ad.explorer._visit.last[3] == "MOM"
    r, o = _act(ad, WalkTo(4, 8), Press(D))
    assert r.visit_note == "Pallet Town, visit 3. You last left it 2 turns ago. On that visit you talked to nobody."
    r, o = _act(ad, WalkTo(16, 13))
    assert o.location == "Pallet Town - Professor Oak's Lab"
    # WP7.49: with the lab's full label the note takes its compact form to stay near NOTES_CHARS
    assert r.visit_note == ("Pallet Town - Professor Oak's Lab, visit 3. You last left it 4 turns ago. On that visit you "
                            "talked to 1 person (met before). The exit mat at (6,12) leads back to Pallet Town, "
                            "which you have now visited 3 times.")
    # the WP7.12 count for the same mat is in the blocked note, and named as replaced
    assert r.visit_note_replaces == ("You have gone through the door between Pallet Town and Pallet Town - "
                                     "Professor Oak's Lab 6 times in the last 13 turns.")
    assert r.visit_note_replaces in r.blocked_note and r.details["visit_note"] == r.visit_note
    # WP7.49: the full labels leave fewer turns under ROUTE_CHARS
    assert o.route_text == ("Places in order, last 5 turns: Pallet Town - Professor Oak's Lab → Pallet Town → "
                            "Pallet Town - your house 1F → Pallet Town → Pallet Town - Professor Oak's Lab")
    r, o = _act(ad, WalkTo(5, 4), Press(A))
    assert r.visit_note is None and "BLUE" in r.seen_text[0]
    r, o = _act(ad, WalkTo(6, 12), Press(D))
    assert r.visit_note == ("Pallet Town, visit 4. You last left it 2 turns ago. On that visit you talked to nobody. "
                            "The door at (16,13) leads back to Pallet Town - Professor Oak's Lab, which you have now visited 3 "
                            "times.")
    r, o = _act(ad, Press(U))
    assert r.visit_note.startswith("Pallet Town - Professor Oak's Lab, visit 4. You last left it 1 turn ago. On that "
                                   "visit you talked to 1 person (met before).")      # WP7.49: compact form
    assert o.route_text == ("Places in order, last 7 turns: Pallet Town → Pallet Town - your house 1F → "
                            "(Pallet Town → Pallet Town - Professor Oak's Lab) 2 times")     # WP7.49: full labels
    assert ad.explorer.stays["4.0"].last.last == [1, "person", "woman", "MOM", "…Right. All boys leave home someday."]


# ---- core wiring (the orchestrator's part): the switch decides what is shown -------------------

def test_core_shows_the_visit_note_and_the_route_line_only_under_the_switch():
    from types import SimpleNamespace
    from harness.core.config import ConfigError, HelpConfig
    from harness.core.interfaces import ActResult
    from harness.core.loop import _Trial

    def shown(visit_record, note):
        cfg = SimpleNamespace(help=SimpleNamespace(action_feedback=True, tile_grid=True, visit_record=visit_record))
        r = ActResult(executed=(), requested=1, stop_event=None, feedback="pressed UP.", frames=1, blocked_note=note,
                      visit_note="Lab, visit 4.", visit_note_replaces="You have gone through this door 6 times.")
        return _Trial._with_blocked_note(SimpleNamespace(config=cfg), r.feedback, r.blocked_note, r)

    note = "You are outside. You have gone through this door 6 times."
    assert shown(False, note) == "pressed UP. " + note
    assert shown(True, note) == "pressed UP. You are outside. Lab, visit 4."
    assert shown(True, "You have gone through this door 6 times.") == "pressed UP. Lab, visit 4."
    try:
        HelpConfig(visit_record=True, exploration_map=False)
    except ConfigError:
        pass
    else:
        raise AssertionError("visit_record without exploration_map must be refused")


@pytest.mark.rom
def test_rom_the_map_style_is_a_setting_of_the_adapter(bridge):
    from harness.core.config import load_config
    from harness.gen3.adapter import Gen3Adapter

    root = Path(__file__).resolve().parent.parent
    assert load_config(root / "configs/kb_full_explore_gemma12q4_target.toml").prompt.map_style == "rays"
    texts = []
    for style in ("grid", "spans"):
        ad = Gen3Adapter(bridge, map_style=style)
        ad.load_checkpoint(FIXTURES / "lab_turn100.state")
        o = ad.observe()
        texts.append((o.map_text, o.map_memory_text))
    assert texts[0][0] != texts[1][0] and texts[0][1] != texts[1][1] and "x=" in texts[1][0]
    with pytest.raises(ValueError):
        Gen3Adapter(bridge, map_style="hexes")
