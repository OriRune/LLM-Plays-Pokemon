"""Fix pack 2 of the Dec 12 to 13, 2026 audits (WP7.76): map, walk, explore and target texts.

The ROM tests resume fixtures of ``tools/build_wp776_fixtures.py`` (``tests/fixtures/wp776/``): checkpoints of the
Luna and Terra games of Dec 12, 2026 played on with the actions the runs logged, so each test starts on the turn
whose text was wrong and acts the turn's logged actions where the fault was in its result."""
import shutil
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkAround
from harness.gen3.explore import Explorer, MapMemory, _named_in

FIX = Path(__file__).parent / "fixtures" / "wp776"


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


def _resume(adapter, tmp_path, name):
    state = tmp_path / f"{name}.state"
    shutil.copy(FIX / f"{name}.state", state)
    shutil.copy(FIX / f"{name}.state.adapter.json", f"{state}.adapter.json")
    adapter.resume(state, keep_memory=True)
    return adapter.observe()


def _act(adapter, actions):
    from harness.core.reply import _parse_item
    items = [y for i, x in enumerate(actions)
             for y in _parse_item(x, i, pathfinder=True, menu_choice=True, explore=True, naming=True)]
    return adapter.act(items, auto_advance_text=True, walk_around=WalkAround())


# ---- 12: a label written without its " - " ---------------------------------------------------------------------------

def _memory(key, name, width=30, height=30):
    return MapMemory(key, name, width, height)


def test_a_label_written_without_its_dash_is_named():
    places = [_memory("1.39", "Victory Road - 1F"), _memory("3.1", "Viridian City"), _memory("1.40", "Victory Road - 2F")]
    for text in ("cross into Victory Road 1F's north part", "Victory Road - 1F", "Victory Road-1F", "victory road: 1f"):
        assert [m.name for m in _named_in(text, places)] == ["Victory Road - 1F"], text
    assert [m.name for m in _named_in("from Victory Road 2F down to Victory Road 1F", places)] == \
        ["Victory Road - 2F", "Victory Road - 1F"]
    assert _named_in("Victory Road is long", places) == []


@pytest.mark.rom
def test_rom_a_goal_written_in_victory_road_is_tagged_there(adapter, tmp_path):
    """Luna T40151: the goal of T40107, written inside Victory Road - 1F, was tagged "[in Viridian City]" with a note
    about Viridian's sign at (20,16), on 824 prompts."""
    _resume(adapter, tmp_path, "luna_vr1f_40150")
    goal = ("Find a way to press the switch at (20,16) with the boulder from (7,18) and cross into Victory Road 1F's "
            "north part.")
    assert adapter.place_of(goal) == "Victory Road - 1F"
    note = adapter.spot_of(goal, adapter.place_of(goal), reach=True)
    assert note.startswith("Here in Victory Road - 1F, (20,16) is a floor switch"), note
    assert "VIRIDIAN" not in note
    # without the place's name, two coordinates inside the current place, one of them Viridian's sign
    assert adapter.place_of("press the switch at (20,16) with the boulder from (7,18)") == "Victory Road - 1F"


# ---- 13: Victory Road's boulders and switches -------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_ground_past_a_boulder_is_drawn_as_ground(adapter, tmp_path):
    """Luna T39646: "up: b boulder 1 step away (7,16), then blocked 2 steps away (7,15)", and the turn's UP pushed the
    boulder onto (7,15). The floor past the boulder is on another level, reached by a walk through the boulder."""
    o = _resume(adapter, tmp_path, "luna_vr1f_39645")
    up = next(x for x in o.map_memory_text.splitlines() if x.startswith("up: "))
    assert up.startswith("up: b boulder 1 step away (7,16), then open 2 to"), up
    assert "Next to you: up (7,16) b boulder" in o.map_memory_text      # the player's neighbours as they are
    r = adapter.act([Press(Button.UP)], auto_advance_text=True, walk_around=WalkAround())
    assert r.feedback == "Pushed the boulder from (7,16) to (7,15), and you stayed at (7,17)."


@pytest.mark.rom
def test_rom_a_boulder_on_an_elevation_0_tile_can_be_pushed_off_the_way(adapter, tmp_path):
    """Luna T39302: walk_to (11,20) read "the boulder at (7,16) closes the way, and pushing it cannot clear it"; the
    next turns pushed it down twice and walked through. The boulder stands on the ramp's elevation-0 tile, where the
    game keeps its level at 0 (``ObjectEventUpdateElevation``)."""
    _resume(adapter, tmp_path, "luna_vr1f_39301")
    r = _act(adapter, [{"walk_to": [11, 20]}, {"button": "DOWN"}])
    assert "cannot clear" not in r.feedback and "no run of up to" not in r.feedback, r.feedback
    assert r.feedback.startswith("No way to (11,20) was found from here: a boulder at (7,16) is in the way"), r.feedback


def test_boulder_words_say_what_the_search_tried():
    from harness.gen3.actions import boulder_words
    assert boulder_words([(4, 12)]) == ("the boulder at (4,12) closes the way, and no run of up to 4 pushes from where "
                                        "you can walk opens it")
    assert boulder_words([(4, 12), (7, 16)]).startswith("the boulders at (4,12) and (7,16) close the way, and no run")


def test_old_words_map_the_boulder_sentence_back():
    from tests.test_wp739 import wp739_old_words
    new = "No way: the boulder at (4,12) closes the way, and no run of up to 4 pushes from where you can walk opens it."
    assert wp739_old_words(new) == "No way: the boulder at (4,12) closes the way, and pushing it cannot clear it."


@pytest.mark.rom
def test_rom_a_goal_note_names_the_floor_switch(adapter, tmp_path):
    """Luna T39793: the goal note called the switch (20,16) "open ground with nothing on it" beside the facts line
    "Floor switches on the screen: (20,16) not pressed." (112 such notes)."""
    _resume(adapter, tmp_path, "luna_vr1f_39792")
    goal = ("Open the Victory Road 1F barrier at (12,14–15) by moving the same boulder that starts at (7,18) onto the "
            "floor switch at (20,16).")
    note = adapter.spot_of(goal, adapter.place_of(goal), reach=True)
    assert "(20,16) is a floor switch with nothing on it, not pressed now" in note, note
    assert "open ground" not in note


@pytest.mark.rom
def test_rom_a_push_changes_the_fingerprint(adapter, tmp_path):
    """Luna T39356: right after a push the nudge said "You have been in this exact situation 3 times recently": the
    fingerprint held map, tile, facing and mode, not where the boulder was."""
    _resume(adapter, tmp_path, "luna_vr1f_39355")
    assert adapter.fingerprint().endswith("12,19"), adapter.fingerprint()    # the run's T39356: (12,19) just pushed
    _resume(adapter, tmp_path, "luna_vr1f_39645")
    before = adapter.fingerprint()
    r = adapter.act([Press(Button.UP)], auto_advance_text=True, walk_around=WalkAround())
    assert r.feedback == "Pushed the boulder from (7,16) to (7,15), and you stayed at (7,17)."
    after = adapter.fingerprint()
    assert before.split("|o:")[0] == after.split("|o:")[0]          # the same tile, facing and screen
    assert "7,16" in before.split("|o:")[1] and "7,15" in after.split("|o:")[1]


def test_the_fingerprint_without_boulders_is_unchanged():
    from tests.test_facts import _fake_facts
    from harness.gen3.facts import fingerprint
    assert fingerprint(_fake_facts(), None) == fingerprint(_fake_facts(), None, boulders=())
    assert fingerprint(_fake_facts(), None, boulders=((3, 4),)).endswith("|o:3,4")


# ---- 21: ground opened in an act that ends in a battle -------------------------------------------------------------------

@pytest.mark.rom
def test_rom_ground_opened_before_a_battle_is_told(adapter, tmp_path):
    """Luna T36842: the push onto Victory Road 2F's switch opened (13,10..11), the walk after it met a wild Onix, and
    the result never said the ground changed (the act ended where the blocks cannot be read)."""
    _resume(adapter, tmp_path, "luna_vr2f_36841")
    r = _act(adapter, [{"button": "LEFT"}, {"walk_to": [34, 9]}])
    assert "a battle started (wild Onix Lv 45)" in r.feedback, r.feedback
    assert "Before the battle, the ground changed here: (13,10..11) are open now." in r.feedback, r.feedback


# ---- 30: sides in the dark -------------------------------------------------------------------------------------------

def test_in_the_dark_only_a_tile_whose_light_reaches_the_edge_shows_a_side():
    from harness.gen3.explore import _end_in_view
    m = _memory("1.82", "Rock Tunnel - B1F", 40, 36)
    m.dark = 1
    m.closed = {"up", "down", "left", "right"}
    assert not _end_in_view(m, "up", (22, 11))
    assert _end_in_view(m, "up", (22, 1)) and not _end_in_view(m, "up", (22, 2))
    assert _end_in_view(m, "down", (5, 34)) and _end_in_view(m, "right", (38, 5)) and _end_in_view(m, "left", (1, 5))
    m.dark = 0          # lit: the whole screen (5 tiles up)
    assert _end_in_view(m, "up", (22, 5)) and not _end_in_view(m, "up", (22, 6))


@pytest.mark.rom
@pytest.mark.parametrize("name, logged", [
    ("terra_rock_15232", "The north side of this place has not been seen: (22,11), 33 steps from here"),
    ("terra_rock_15249", "The north side of this place has not been seen: (26,4), 2 steps from here"),
])
def test_rom_no_side_is_named_from_where_the_dark_hides_it(adapter, tmp_path, name, logged, monkeypatch):
    """Terra T15233 and T15250, Rock Tunnel B1F without Flash ("It is dark here: you can see only about 1 tile around
    you."): the logged lines named the north side from (22,11) and (26,4), whose light showed only the rock above
    them, and the line moved on a tile or two each time (about 28 such lines, a 400-turn stall)."""
    monkeypatch.setattr("harness.gen3.explore.NEAR_EXITS", 10 ** 6)   # WP7.89: far places named, as when written
    o = _resume(adapter, tmp_path, name)
    assert o.map_memory_text.startswith("It is dark here")
    assert not o.target_text.startswith(logged.split(":")[0])
    assert "side of this place has not been seen" not in o.target_text.split(". In ")[0], o.target_text
    assert o.target_text.startswith("Nothing left here that the light shows. In Route 10 - Pokémon Center 1F"), \
        o.target_text


# ---- 28: go_to's reasons for finding no way ------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_an_exit_in_the_pocket_the_player_stands_in_is_followed(adapter, tmp_path):
    """Terra T15911: on Mt. Ember's summit, standing on the exit mat (9,15) in a pocket under four boulders (too small
    to be a part), go_to "One Island - House 1" read "No way ... never a trip by Fly or by boat"; one DOWN later (T15913)
    the same go_to walked 50 steps."""
    o = _resume(adapter, tmp_path, "terra_summit_15910")
    assert o.location == "Mt. Ember - Summit"
    assert "not reached by any way you have used" not in o.explored_reach_text.split("Other places")[1][:200]
    r = _act(adapter, [{"go_to": "One Island - House 1"}])
    assert r.feedback == ("Entered Mt. Ember - Exterior (north part). On the way to One Island - House 1: next through "
                          "Kindle Road. Send the same go_to again to go on."), r.feedback


@pytest.mark.rom
def test_rom_go_to_says_what_keeps_the_way_shut(adapter, tmp_path):
    """Terra T14702: Mt. Ember - Exterior's east part, where the player stood, and its west part, with the stairs to
    Summit Path 1F, are kept apart by boulders standing again; the answer had been the Fly-or-boat sentence. Since
    WP7.80 it is the walk's own reason, with the two boulders whose absence opens the way."""
    _resume(adapter, tmp_path, "terra_ember_14701")
    r = _act(adapter, [{"go_to": "Mt. Ember - Summit Path 1F"}])
    assert r.feedback == ("No way was found from here to the stairs or entrance (14,24), toward Mt. Ember - Summit Path "
                          "1F: the way opens when all of these are gone: a boulder is on (22,45); a boulder is on "
                          "(17,46)."), r.feedback
    # a place the ways used never join to this one: the trip was by boat (Three Island, from the Seagallop)
    r = _act(adapter, [{"go_to": "Three Island"}])
    assert r.feedback == ("No way to Three Island is known from here: no exits you have used join this place to Three "
                          "Island: you went between them some other way, such as Fly or a boat, and go_to only follows "
                          "exits and the ground between them."), r.feedback


def test_old_words_map_the_no_route_reasons_back():
    from tests.test_wp739 import _GO774, wp739_old_words
    old = "No way to X is known from here: go_to only follows ways you have already used."
    for new in ("No way to X is known from here: on the ways you have used, things standing now in Y keep its east "
                "part and its west part apart.",
                "No way to X is known from here: no exits you have used join this place to X: you went between them "
                "some other way, such as Fly or a boat, and go_to only follows exits and the ground between them."):
        assert wp739_old_words(new) == old, wp739_old_words(new)
    assert _GO774.endswith("never a trip by Fly or by boat")


# ---- 29: people who walk back and forth -----------------------------------------------------------------------------------

def test_moving_words_come_from_the_movement_type():
    from harness.gen3.tilemap import moving_words, on_tile_words
    assert moving_words(0x1B) == moving_words(0x1C) == "walks left and right"       # MOVEMENT_TYPE_WALK_LEFT_AND_RIGHT
    assert moving_words(0x19) == "walks up and down" and moving_words(0x20) == "walks a round"
    assert moving_words(0x02) == "wanders around" and moving_words(0x50) == "wanders around"
    assert moving_words(0x08) is None and moving_words(0x01) is None and moving_words(0x35) is None    # faces, looks, copies
    assert on_tile_words(("fighter", "person"), (14, 64), "walks left and right") == \
        "a person (fighter) who walks left and right stands on (14,64) now"
    assert on_tile_words(("fighter", "person"), (14, 64)) == "a person (fighter) stands on (14,64)"


@pytest.mark.rom
def test_rom_the_black_belts_who_pace_kindle_road_are_told_as_such(adapter, tmp_path):
    """Terra, Kindle Road y64 (T14786 to T16184, about 100 turns): two beaten Black Belts (MOVEMENT_TYPE_WALK_LEFT_AND_RIGHT)
    were told as fixed blockers, the T15709 walk result was incoherent, and T16155 blamed a ledge."""
    o = _resume(adapter, tmp_path, "terra_kindle_15708")
    assert "1 BLACK BELT HUGH (fighter) (13,64) (walks left and right) trainer, already beaten" in o.map_memory_text
    assert "3 CRUSH KIN MIK & KIA (fighter) (8,68) trainer" in o.map_memory_text      # one who stays: no words
    r = _act(adapter, [{"walk_to": [13, 64]}, {"button": "A"}])
    # before: "Walked 9 steps to (11,63), next to (11,64) (the one you walked to moved there from (13,64)), facing
    # left; the one you walked to has moved on to (12,64), then nothing changed."
    assert r.feedback.startswith("Walked 9 steps to (11,63), next to (11,64), where the one you walked to had moved "
                                 "from (13,64); they walk left and right and have moved on to (12,64), so you are not "
                                 "facing them (you face left)"), r.feedback


@pytest.mark.rom
def test_rom_a_closure_by_people_who_walk_about_is_not_a_ledge_or_unstandable_water(adapter, tmp_path):
    """Terra T16154 (and T16087): a walk by Surf to (7,54) read "that tile cannot be stood on, and no tile next to it can
    be reached from here" on its replan; T16155: "the only way to (13,63) ... jumps a ledge these presses would not
    have jumped". Both ways were closed by the Black Belts who walk left and right along y64."""
    _resume(adapter, tmp_path, "terra_kindle_16153")
    r = _act(adapter, [{"walk_to": [7, 54]}])
    assert r.feedback.startswith("Walked 7 of 23 steps toward (7,54), then no way on was found from (14,65): the way "
                                 "opens if any one of these is gone: a person (fighter) who walks left and right"), \
        r.feedback
    assert "cannot be stood on" not in r.feedback
    r = _act(adapter, [{"button": "LEFT"}, {"button": "UP"}, {"button": "UP"}])
    assert "jumps a ledge" not in r.feedback, r.feedback
    assert ("You were not walked around it: the way around to (13,63), where these presses would have ended had nothing "
            "been in the way, is closed now: a person (fighter) who walks left and right") in r.feedback, r.feedback


# ---- 11: a side only a walk past a stop shows -------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_a_side_past_a_stop_in_force_says_so(adapter, tmp_path):
    """Viridian City before the Pokédex (``tests/fixtures/stops/``, the WP7.19 fixture): the old man's stop at (22,11)
    holds; the city's north is past it, its west is not. Exits and people past the stop said so; "Not seen yet" and
    the untried sides did not."""
    src = Path(__file__).parent / "fixtures" / "stops" / "viridian_turn450.state"
    state = tmp_path / "viridian.state"
    shutil.copy(src, state)
    shutil.copy(f"{src}.adapter.json", f"{state}.adapter.json")
    adapter.resume(state, keep_memory=True)
    o = adapter.observe()
    line = next(x for x in o.explored_reach_text.splitlines() if x.startswith("Not seen yet"))
    assert line == "Not seen yet: how far this place goes to the west, and to the north (the way there was stopped at " \
                   "(22,11) too).", line
    assert ("How far this place goes to the west has not been seen. How far this place goes to the north has not been "
            "seen; the way there was stopped at (22,11) by a message") in o.untried_reach_text, o.untried_reach_text


@pytest.mark.rom
def test_rom_the_exit_line_and_the_arrival_name_the_same_part(adapter, tmp_path):
    """Luna T40671 to T41100: Victory Road 1F's stairs (3,2) read "leads to Victory Road - 2F (middle part)" after the
    player opened 2F's barrier (13,10..11) and left (2F's parts computed with the barrier open, as last seen), while
    every arrival at (1,9) read "west part": Route 23 sets 2F's scene var to 0 (T40662), and 2F's script closes the
    barrier on the next entry. The fixture's replay ran through that entry, so its sidecar holds the reset."""
    o = _resume(adapter, tmp_path, "luna_vr1f_40670")
    assert o.location == "Victory Road - 1F"
    line = next(x for x in o.explored_reach_text.splitlines() if x.startswith("- stairs or entrance (3,2)"))
    assert "leads to Victory Road - 2F (west part)" in line, line


def test_a_map_whose_scene_was_reset_reads_its_arrival_blocks():
    from harness.gen3.parts import ObjectState
    o = ObjectState.__new__(ObjectState)
    o.remembered, o.arrival, o.reset, o._visit = {"1.40": ("open",)}, {"1.40": ("closed",)}, set(), None
    o._snapshot = lambda: ("1.39", b"", b"", 0, (0, 0, 0, b""))
    assert o.live("1.40") == ("open",)              # as last seen
    o.scenes_reset(["1.40", "9.9"])                  # 9.9: never seen arriving, nothing to go by
    assert o.reset == {"1.40"} and o.live("1.40") == ("closed",)
