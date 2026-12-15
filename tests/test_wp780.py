"""Fix pack 4 of the Dec 13, 2026 audits (WP7.80): small prompt faults.

The ROM tests resume fixtures of ``tools/build_wp780_fixtures.py`` (``tests/fixtures/wp780/``): checkpoints of GPT-6.1
Terra's and GPT-6 Luna's games of Dec 12 to 13, 2026, played on with the actions the run logged."""
import gzip
import re
import shutil
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround
from harness.core.memory import KnowledgeBase
from harness.gen3.events import FACT_SCENE, Event, EventLog, _field_scene, _requests
from harness.gen3.explore import Explorer, MapMemory, Person
from harness.gen3.pathfind import blocking_set
from harness.gen3.spots import boulders_note
from tests.test_pathfind import TextTerrain

FIX = Path(__file__).parent / "fixtures" / "wp780"


def wp780_old_words(text):
    """A result or note in the words of the runs logged before this package."""
    if not isinstance(text, str):
        return text
    text = re.sub(r": the way opens when all of these are gone: .*? that does it\.",
                  ": someone or something standing on the way blocks it.", text)
    return re.sub(r"(no way on was found from \(\d+,\d+\)): [^.]*\.", r"\1.", text)


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


def _resume(adapter, tmp_path, name):
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(adapter.bridge, map_style="rays", menu_choice=True)     # no memory of the fixture before
    state = tmp_path / f"{name}.state"
    shutil.copy(FIX / f"{name}.state", state)
    Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / f"{name}.state.adapter.json.gz").read_bytes()))
    adapter.resume(state, keep_memory=True)
    return adapter, adapter.observe()


def _act(adapter, *actions):
    from harness.core.reply import _parse_item
    items = [y for i, x in enumerate(actions)
             for y in _parse_item(x, i, pathfinder=True, menu_choice=True, explore=True, naming=True)]
    return adapter.act(items, auto_advance_text=True, walk_around=WalkAround()), adapter.observe()


# ---- 77: boulders beside the memory entries --------------------------------------------------------------------------

def _road(*tiles):
    return MapMemory("1.39", "Victory Road - 1F", 45, 20,
                     people={i: Person("boulder", "thing", x, y) for i, (x, y) in enumerate(tiles)})


def test_boulders_now_beside_an_entry_with_another_tile():
    old = ("South boulder: in Victory Road - 1F south part, the boulder was pushed north to (7,17).", "Victory Road - 1F")
    assert boulders_note(_road((12, 18), (4, 12)), (7, 18), [old]) == (
        "You last saw the boulders of this place on (12,18) and (4,12); what an entry above says of one may be from "
        "before it moved.")
    assert boulders_note(_road((7, 17)), (7, 18), [old]) is None                         # it is there
    assert boulders_note(_road(), (7, 18), [old]) is None
    assert boulders_note(_road((1, 1)), (7, 18), [("The switch is at (20,16).", "Victory Road - 1F")]) is None
    assert boulders_note(_road((1, 1)), (7, 18), [("A boulder is at (3,3).", "Victory Road - 2F")]) is None
    m = MapMemory("3.19", "Route 1", 10, 10, people={1: Person("boulder", "thing", 1, 1)})
    assert boulders_note(m, (1, 2), [("On Route 10 a boulder is at (3,3).", "Route 10")]) is None


def test_the_line_stands_after_the_entries_under_goal_check():
    from harness.core.prompt import _knowledge_sections
    kb = KnowledgeBase()
    kb.write("boulder", "the boulder is at (7,17)", 5, place="Cave")
    asked = []
    got = dict(_knowledge_sections(kb, "boulder", 500, (), "Known", show_place=True,
                                   entries_note=lambda es: asked.append(es) or "Boulders: (1,1)."))
    assert got["knowledge"].rstrip().endswith("\n(Boulders: (1,1).)") and asked == [[("boulder: the boulder is at (7,17)", "Cave")]]
    assert "Boulders" not in dict(_knowledge_sections(kb, "boulder", 500, (), "Known", show_place=True))["knowledge"]


@pytest.mark.rom
def test_rom_victory_road_boulders(adapter, tmp_path):
    """Luna T48711: three entries gave boulders' tiles of three dates, nothing beside them."""
    a, _ = _resume(adapter, tmp_path, "vroad_48700")
    entry = ("Victory Road south boulder position: In Victory Road - 1F south part, the boulder that started at (7,18) "
             "was pushed north to (7,17).", "Victory Road - 1F")
    assert a.entries_note([entry]).startswith("You last saw the boulders of this place on (12,18), (4,12) and (16,3);")


# ---- 78: rocks, trees and boulders of a kind checked before ----------------------------------------------------------

def test_a_kind_checked_once_is_nothing_left_to_check():
    ex = Explorer()
    ex.maps["1.1"] = MapMemory("1.1", "Path", 10, 10, people={
        1: Person("cracked rock", "thing", 1, 1), 2: Person("item ball", "thing", 2, 2), 3: Person("boy", "person", 3, 3)})
    assert ex._checked_kinds() == frozenset()
    from harness.gen3.explore import _left_to_try
    assert "2 things not checked" in _left_to_try(ex.maps["1.1"], checked=ex._checked_kinds())
    ex.maps["1.2"] = MapMemory("1.2", "Tunnel", 10, 10, people={
        1: Person("cracked rock", "thing", 1, 1, talked=True), 2: Person("item ball", "thing", 2, 2, talked=True)})
    assert ex._checked_kinds() == {"cracked rock"}
    assert "1 thing not checked" in _left_to_try(ex.maps["1.1"], checked=ex._checked_kinds())


@pytest.mark.rom
def test_rom_ruby_path_rocks_are_not_offered(adapter, tmp_path, monkeypatch):
    """Terra T22148, T22259: "in Mt. Ember - Ruby Path 1F ...: 5 things not checked" was five cracked rocks."""
    monkeypatch.setattr("harness.gen3.explore.NEAR_EXITS", 10 ** 6)   # WP7.89: far places named, as when written
    _, o = _resume(adapter, tmp_path, "ruby_path_22150")
    for text in (o.untried_reach_text, o.untried_text):
        assert "Ruby Path 1F" not in text and "Ruby Path B1F" not in text
        # until WP7.89 "Elsewhere" named places no known way leads to here; it names only places near now


# ---- 79: more than one thing closes the way --------------------------------------------------------------------------

def test_blocking_set_names_the_few_that_close_the_way():
    t = TextTerrain(["@.P.P..", "#######"])
    bodies = t.bodies
    assert [b.current for b in blocking_set(t, (0, 0), 3, (6, 0))] == [(2, 0), (4, 0)] and t.bodies == bodies
    assert blocking_set(TextTerrain(["@.P#P..", "#######"]), (0, 0), 3, (6, 0)) == ()


@pytest.mark.rom
def test_rom_two_boulders_are_both_named(adapter, tmp_path):
    """Terra T22326: "someone or something standing on the way blocks it" named neither boulder."""
    a, _ = _resume(adapter, tmp_path, "together_22326")
    r, _ = _act(a, {"walk_to": [5, 19]})
    assert ("No way to (5,19) was found from here: the way opens when all of these are gone: a boulder is on (10,4); a "
            "boulder is on (15,13); for the boulder at (15,13) no run of up to 4 pushes was found that does it."
            in r.feedback)


# ---- 80, 82, 84: ground in no part -----------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_go_to_crosses_where_the_way_goes_on(adapter, tmp_path):
    """Terra T22755: the crossing of Resort Gorgeous' south edge landed in a closed piece of Water Labyrinth."""
    a, _ = _resume(adapter, tmp_path, "labyrinth_22755")
    r, o = _act(a, {"go_to": "Five Island"})
    assert "entered Water Labyrinth. Five Island is through the next exit" in r.feedback
    r, o = _act(a, {"go_to": "Five Island"})
    assert o.location == "Five Island" and "entered Five Island" in r.feedback


@pytest.mark.rom
def test_rom_go_to_lands_on_ground_that_leads_on(adapter, tmp_path):
    """Terra T23583: from Cerulean City "Cerulean Cave - B1F is through the next exit", and the next go_to found no way."""
    a, _ = _resume(adapter, tmp_path, "cerulean_23583")
    r, o = _act(a, {"choose": "RUN"}, {"go_to": "Cerulean Cave - B1F"})
    assert o.location == "Cerulean Cave - 1F"
    assert "On the way to Cerulean Cave - B1F: next through Cerulean Cave - 2F (middle part)." in r.feedback


@pytest.mark.rom
def test_rom_part_clause_from_ground_in_no_part(adapter, tmp_path):
    """Terra T23662, standing at (26,9), shut off by a cracked rock."""
    a, _ = _resume(adapter, tmp_path, "cerulean_23662")
    r, _ = _act(a, {"walk_to": [33, 4]})
    assert ("(33,4) is in the north-east part of this place: no way you have used reaches the north-east part."
            in r.feedback)


# ---- 81: people who pace ---------------------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_a_press_at_a_pacing_trainer(adapter, tmp_path):
    """Terra T22617 and after: A met open ground, and nothing said the trainer walks."""
    a, _ = _resume(adapter, tmp_path, "pacers_22617")
    r, _ = _act(a, {"button": "UP"}, {"button": "A"})
    assert r.blocked_note == ("Nobody was on the tile in front of you, (13,64), when A was pressed: BLACK BELT HUGH "
                              "(fighter) has only just stepped onto it from (12,64).")


@pytest.mark.rom
def test_rom_a_go_to_stopped_by_pacers_names_them(adapter, tmp_path):
    """Terra T22612: "then no way on was found from (12,65)." and no more."""
    a, _ = _resume(adapter, tmp_path, "pacers_22612")
    r, _ = _act(a, {"choose": "RUN"}, {"go_to": "Mt. Ember - Ruby Path 1F (west part)"})
    assert ("no way on was found from (12,65): the way opens if any one of these is gone: a person (fighter) who walks "
            "left and right stands on (14,64) now; a person (fighter) who walks left and right stands on (13,64) now."
            in r.feedback)


# ---- 83: the tile the route goes to ----------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_go_to_over_the_water_names_the_shore(adapter, tmp_path):
    """Terra T24003: "The tile at (6,20) is blocked", though the way goes over the water beside it."""
    a, _ = _resume(adapter, tmp_path, "pallet_24003")
    r, _ = _act(a, {"go_to": "Cinnabar Island"})
    assert r.feedback == ("Walked 20 steps to (11,19), where the way toward Route 21 - North on the way to Cinnabar "
                          "Island goes on over the water at (10,19). To go on over the water, face it and press A to Surf.")
    assert not r.blocked_note


# ---- 85: a field move's question -------------------------------------------------------------------------------------

STRENGTH = ["It's a big boulder, but a POKéMON may be able to push it aside. Would you like to use STRENGTH?",
            "VENUSAUR used STRENGTH!"]


def _ev(act, fact, kind, texts, place="Cave", **debug):
    return Event(act=act, place=place, facts=[fact], kinds=[kind], texts=texts, anchor=texts[-1] if texts else None,
                 open=False, debug=debug)


def test_field_move_questions_are_no_requests():
    for box in (STRENGTH[0], "Would you like to use ROCK SMASH?", "Would you like to SURF?", "Would you like to CUT it?",
                "The water is dyed a deep blue... Would you like to SURF?", "Would you like to use WATERFALL?"):
        assert not _requests(box), box
    assert _requests("Would you like to come with me?") and _requests("Can I get you to deliver this?")


def test_a_scene_that_only_set_strength_is_no_event():
    assert _field_scene({"flags": ["+FLAG_SYS_USE_STRENGTH"]})
    assert not _field_scene({"flags": ["+FLAG_SYS_USE_STRENGTH", "+FLAG_HIDE_OAK_IN_HIS_LAB"]})
    assert not _field_scene({}) and not _field_scene({"flags": ["+FLAG_HIDE_OAK_IN_HIS_LAB"]})


def test_old_strength_scenes_leave_the_list_and_the_newest_catch_stays():
    asks = [_ev(100 + i, "the bag gained Key %d" % i, "item_gained", ["Please, take this to my friend."], f"House {i}")
            for i in range(5)]
    catch = _ev(300, "you caught a wild Mewtwo Lv 70", "caught", ["Gotcha! MEWTWO was caught!"])
    scenes = [_ev(310 + i, FACT_SCENE, "scene", STRENGTH, f"Cave {i}", flags=["+FLAG_SYS_USE_STRENGTH"]) for i in range(3)]
    old = EventLog()
    old.acts, old.events = 400, [*asks, catch, *scenes]
    log = EventLog()
    log.load_json(old.to_json())
    assert [e.kinds for e in log.events] == [["item_gained"]] * 5 + [["caught"]]
    log.events.append(_ev(390, "the bag gained Potion", "item_gained", ["RED found one POTION!"], "Route 1"))
    text = log.text()
    assert "STRENGTH" not in text and "you caught a wild Mewtwo" in text and "gained Potion" in text
    again = EventLog()
    again.load_json(log.to_json())
    assert again._field_act == 312 and again.text() == text


@pytest.mark.rom
def test_rom_terra_events_without_strength_scenes(adapter, tmp_path):
    """Terra T23350: three STRENGTH scenes held half of the list; gifts, the story and the request stay."""
    _, o = _resume(adapter, tmp_path, "events_23350")
    assert "STRENGTH" not in o.events_text
    assert "One Island - Pokémon Center 1F: the bag gained Rainbow Pass" in o.events_text
    assert "the bag gained Max Elixir" in o.events_text


# ---- the causes named for the continuation tool ----------------------------------------------------------------------

def test_the_new_words_have_named_causes():
    from tools.continue_from import Difference, explain
    scene = '- 101 turns ago, Cave: a scene played. "... Would you like to use STRENGTH? VENUSAUR used STRENGTH!"'
    gift = '- 600 turns ago, Cave: the bag gained Potion.'
    was = "No way to (5,19) was found from here: someone or something standing on the way blocks it."
    now = ("No way to (5,19) was found from here: the way opens when all of these are gone: a boulder is on (10,4); "
           "a boulder is on (15,13).")
    for section, old, new, cause in (
            ("knowledge", "", "(You last saw the boulder of this place on (1,2); what an entry above says of it may be "
                              "from before it moved.)", "boulders_now"),
            ("events", scene, gift, "field_scenes"), ("events", "", gift, "field_scenes"),
            ("events", "(33 other events are not shown.)", "(5 other events are not shown.)", "field_scenes"),
            ("events", gift, "", None),
            ("events", gift + ' "... Take it. ..."', gift + ' "Here. Take it. ..."', "field_scenes"),
            ("events", '"... Take it. ..."', "", "field_scenes"),
            ("events", scene.replace("STRENGTH", "MAGIC"), gift, None),
            ("events", scene + "\n" + gift, "", None),
            ("explored", "Elsewhere, nearest first: in Cave (through 1 exit): 5 things not checked; and 9 more places.",
             "Elsewhere, nearest first: in House (through 1 exit): 1 person not talked to; and 8 more places.", "checked_kinds"),
            ("feedback", "then no way on was found from (12,65).",
             "then no way on was found from (12,65): the way opens if any one of these is gone: a person is on (1,2).",
             "closes_together"),
            ("feedback", "No way to Route 23 is known from here: the exits you have used lead from there toward here.",
             "No way was found from here to the exit mat (11,20), press DOWN, toward Route 23: a boulder at (7,19) is in "
             "the way", "used_exit")):
        assert explain([Difference(section, old, new)])[0].cause == cause, (section, old)
    assert explain([Difference("feedback", was, now)])[0].cause in ("closes_together", "no_way_reason")


def test_ground_with_no_way_out_is_no_piece_of_its_own():
    """Lance's Room: the layout shuts its entrance corridor in whole and a script walks the player on, so it is no
    ground that leads nowhere (go_to past it had read "you went between them some other way, such as Fly or a boat")."""
    from harness.gen3.parts import compute_parts
    mp = compute_parts("1.1", TextTerrain([".....#...#...", ".....#...#...", ".....#X#####.", "##X####...###"]))
    assert len(mp.parts) == 1 and (7, 0) in mp.nooks and len(set(mp.nooks.values())) == 1
    assert not {(10, 0), (12, 2), (7, 3)} & set(mp.nooks)          # shut in whole: no mat, no edge


# ---- 87: a used exit that something standing here shuts off ----------------------------------------------------------

@pytest.mark.rom
def test_rom_go_to_gives_the_walks_reason_for_a_used_exit(adapter, tmp_path):
    """Luna T49574 (T49278, T49482): "the exits you have used lead from there toward here, not back (a ledge or a hole
    goes one way)" of an exit used 2,701 times; walk_to the exit mat itself named the boulder a turn later."""
    a, _ = _resume(adapter, tmp_path, "vroad_49574")
    why = "a boulder at (7,19) is in the way; Strength is in use: standing at (6,19), which a walk_to reaches from here, RIGHT pushes it."
    r, _ = _act(a, {"go_to": "Route 23"})
    assert r.feedback == f"No way was found from here to the exit mat (11,20), press DOWN, toward Route 23: {why}"
    r, _ = _act(a, {"walk_to": [11, 20]})
    assert r.feedback.startswith(f"No way to (11,20) was found from here: {why}")


def test_using_strength_or_flash_is_no_story(adapter):
    """Strength and Flash set a flag that every map load clears: neither mark may change with it."""
    from types import SimpleNamespace
    from harness.gen3.events import _FLAG_START
    from harness.gen3.evidence import stop_story, story_mark
    profile, facts = adapter.profile, SimpleNamespace(snapshot=SimpleNamespace(bag={}))

    def flags(*names):
        ids = [profile.flag_id(n) for n in names]
        data = bytearray(0x120 - _FLAG_START)
        for i in ids:
            data[i // 8 - _FLAG_START] |= 1 << i % 8
        return bytes(data)

    none, field = flags(), flags("FLAG_SYS_USE_STRENGTH", "FLAG_SYS_FLASH_ACTIVE")
    badge = flags("FLAG_BADGE01_GET")
    assert none != field
    for mark in (lambda f: story_mark(f, facts, (), profile), lambda f: stop_story(f, bytes(0x200), (), profile)):
        assert mark(none) == mark(field) != mark(badge)
