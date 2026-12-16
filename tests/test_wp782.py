"""What the audit of Terra's game of Dec 13, 2026 found (WP7.82, items 91 and 93 to 99).

The ROM tests resume fixtures of ``tools/build_wp782_fixtures.py`` (``tests/fixtures/wp782/``), played on with the
actions the run logged; the actions below are the model's own or what a player would try there."""
import gzip
import json
import shutil
from pathlib import Path

import pytest

from harness.core.config import HELP_SWITCHES, OPT_IN_SWITCHES, HelpConfig
from harness.core.interfaces import Button, Press, Turn, WalkAround
from harness.core.prompt import rules_text
from harness.core.reply import (InvalidReply, _parse_item, action_from_json, action_json, action_text, parse_reply,
                                reply_schema, retry_message)
from harness.gen3.explore import Exit, Explorer, MapMemory

FIX = Path(__file__).parent / "fixtures" / "wp782"
ITEMFINDER = [{"button": "START"}, {"choose": "BAG"}, {"choose": "KEY ITEMS"}, {"choose": "ITEMFINDER"}, {"choose": "USE"}]
OFF_BICYCLE = [{"button": "START"}, {"choose": "BAG"}, {"choose": "KEY ITEMS"}, {"choose": "BICYCLE"}]


@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


@pytest.fixture
def play(bridge, tmp_path):
    """``play(fixture)`` -> (adapter, observation), with no memory but the fixture's."""
    def start(name):
        from harness.gen3.adapter import Gen3Adapter
        adapter = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
        state = tmp_path / f"{name}.state"
        shutil.copy(FIX / f"{name}.state", state)
        Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / f"{name}.state.adapter.json.gz").read_bytes()))
        adapter.resume(state, keep_memory=True)
        return adapter, adapter.observe()
    return start


def _act(adapter, *actions):
    items = [y for i, x in enumerate(actions) for y in _parse_item(
        x, i, pathfinder=True, menu_choice=True, explore=True, naming=True, turn_action=True)]
    return adapter.act(items, auto_advance_text=True, walk_around=WalkAround()), adapter.observe()


# ---- 93: a turn in place ---------------------------------------------------------------------------------------------

def _reply(*actions):
    return json.dumps({"reasoning": "r", "actions": list(actions)})


def test_the_turn_item_is_read_only_with_its_switch():
    assert parse_reply(_reply({"turn": "down"}, {"button": "A"}), turn_action=True).presses == (
        Turn(Button.DOWN), Press(Button.A))
    assert parse_reply(_reply({"turn": "LEFT", "button": "A"}), turn_action=True).presses == (
        Turn(Button.LEFT), Press(Button.A))
    with pytest.raises(InvalidReply) as off:
        parse_reply(_reply({"turn": "DOWN"}))
    with pytest.raises(InvalidReply) as bad:
        parse_reply(_reply({"turn": "A"}), turn_action=True)
    with pytest.raises(InvalidReply) as extra:
        parse_reply(_reply({"turn": "DOWN", "step": 1}), turn_action=True)
    assert (off.value.reason, bad.value.reason, extra.value.reason) == ("missing_field", "bad_type", "extra_field")


def test_the_turn_item_in_logs_and_schemas():
    turn = Turn(Button.DOWN)
    assert action_json(turn) == {"turn": "DOWN"} and action_from_json({"turn": "DOWN"}, "x") == turn
    assert action_text(turn) == "turn DOWN"
    assert '"turn"' in json.dumps(reply_schema(turn_action=True)) and '"turn"' not in json.dumps(reply_schema())
    assert '{"turn": "DOWN"}' in retry_message(InvalidReply("not_json", "x"), turn_action=True)
    assert '"turn"' not in retry_message(InvalidReply("not_json", "x"))


def test_turn_action_is_opt_in_and_adds_one_sentence_to_the_rules():
    assert "turn_action" in HELP_SWITCHES and "turn_action" in OPT_IN_SWITCHES
    assert not HelpConfig(preset="full").turn_action
    off, on = rules_text(True), rules_text(True, turn_action=True)
    added = [line for line in on.splitlines() if line not in off.splitlines()]
    assert len(added) == 1 and added[0].strip().startswith('An item can also be {"turn": "DOWN"}')
    assert "\n".join(line for line in on.splitlines() if line not in added) == off


@pytest.mark.rom
def test_a_turn_faces_open_ground_so_that_a_finds_what_lies_there(play):
    adapter, _ = play("hidden_24087")
    result, _ = _act(adapter, {"walk_to": [23, 13]}, {"turn": "DOWN"}, {"button": "A"})
    assert result.stop_event == "turn_failed"
    assert "did not turn down: a turn is only made on foot, so get off the bicycle first (nothing was pressed)" in result.feedback
    assert "The action you sent after it was not run either." in result.feedback
    _act(adapter, *OFF_BICYCLE)
    result, observation = _act(adapter, {"choose": "WALK"}, {"turn": "DOWN"}, {"button": "A"})
    assert "turned down, without a step" in result.feedback and "PP Up x1" in result.feedback
    assert "Position: x=23, y=13, facing down" in observation.facts_text
    assert adapter.last_details["turns"] == [{"turn": "DOWN", "ended": "turned", "event": None}]
    # the way the player faces already: a tap would take the step
    result, observation = _act(adapter, {"turn": "DOWN"}, {"turn": "UP"})
    assert result.feedback.startswith("You face down already, so nothing was pressed, then turned up, without a step")
    assert "Position: x=23, y=13, facing up" in observation.facts_text


@pytest.mark.rom
def test_a_turn_on_cycling_road_does_not_ask_to_get_off(play):
    result, _ = _act(play("sign_24409")[0], {"turn": "LEFT"})
    assert "Did not turn left: a turn is only made on foot, and you are on the bicycle (nothing was pressed)." == result.feedback


@pytest.mark.rom
def test_a_turn_toward_a_door_is_refused_and_one_toward_a_sign_reads_it(bridge):
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    adapter.resume(FIX.parent / "signs" / "e4b_turn150.state")        # Pallet Town (6,8), a door above, facing right
    adapter.observe()
    result, observation = _act(adapter, {"turn": "UP"})
    assert result.stop_event == "turn_failed" and "Position: x=6, y=8, facing right" in observation.facts_text
    assert result.feedback == ("Did not turn up: the door is right there, and any press toward it takes you through it "
                               "(nothing was pressed).")
    _act(adapter, {"button": "UP"})
    result, _ = _act(adapter, {"turn": "LEFT"}, {"turn": "DOWN"})
    assert "Turned left, without a step, then did not turn down: you are standing on the way out" in result.feedback
    _act(adapter, {"button": "DOWN"})
    _act(adapter, {"walk_to": [4, 8]})
    result, _ = _act(adapter, {"turn": "UP"}, {"turn": "DOWN"})
    assert result.feedback.startswith("Turned up, then walked into the sign at (4,7) and read it, without moving.")


# ---- 94, 95: water no one can Surf on, ground nothing leads to -------------------------------------------------------

@pytest.mark.rom
def test_surf_is_not_promised_on_cycling_road(play):
    adapter, observation = play("sign_24409")
    for action in ({"walk_to": [14, 35]}, {"button": "DOWN"}):
        result, _ = _act(adapter, action)
        assert "press A to Surf" not in result.feedback + (result.blocked_note or "")
    assert result.blocked_note == ("Water is in the way at (11,98): it cannot be walked on. Surf cannot be started on this "
                                   "water.")


@pytest.mark.rom
def test_ground_nothing_leads_to_is_no_part_to_reach(play):
    adapter, observation = play("parts_24531")
    texts = " ".join(filter(None, (observation.explored_reach_text, observation.untried_reach_text, observation.target_text)))
    assert "some other way, such as Fly" not in texts and "Route 17 (east part)" not in texts
    parts = adapter.explorer.parts
    assert parts.sealed("3.35", (15, 31)) and not parts.sealed("3.35", (11, 97))
    result, _ = _act(adapter, {"go_to": "Route 17 (east part)"})
    assert "can only be seen from elsewhere: nothing leads onto that ground" in result.feedback
    assert "Route 17" in _act(adapter, {"go_to": "Route 17 (west part)"})[0].feedback       # a name given before


# ---- 96, 97: signs on the slope --------------------------------------------------------------------------------------

@pytest.mark.rom
def test_a_sign_the_slope_rolls_into_is_not_paged_again_and_again(play):
    adapter, _ = play("sign_24409")
    result, _ = _act(adapter, {"button": "UP"}, {"button": "RIGHT"}, {"button": "DOWN"})
    assert "the same text is open again: each time it closes, the slope rolls you into the sign once more (LEFT" in result.feedback
    assert adapter.last_details["auto_advance"]["presses"] < 10
    result, _ = _act(adapter, {"button": "LEFT"})
    assert "same text is open again" not in result.feedback


@pytest.mark.rom
def test_a_sign_beside_the_rider_on_the_slope_is_out_of_reach_of_a(play):
    adapter, _ = play("slope_25210")
    result, _ = _act(adapter, {"walk_to": [12, 97]})
    said = result.feedback + (result.blocked_note or "")
    assert "turns you down as soon as you let go, so A does not reach it from this side" in said
    assert "Press A while facing it" not in said


# ---- 98: the Itemfinder ----------------------------------------------------------------------------------------------

@pytest.mark.rom
@pytest.mark.parametrize("tile, dings, way", [((20, 13), 4, "right"), ((21, 11), 4, "down"), ((27, 13), 2, "left"),
                                              ((14, 13), None, None)])
def test_the_itemfinder_says_its_dings_and_where_its_arrow_points(play, tile, dings, way):
    adapter, _ = play("hidden_24087")
    _act(adapter, {"walk_to": list(tile)})
    result, _ = _act(adapter, *ITEMFINDER)
    if dings is None:
        assert "arrow" not in result.feedback
    else:
        assert f"The Itemfinder dinged {dings} times, each time with an arrow pointing {way}" in result.feedback


@pytest.mark.rom
def test_on_the_items_own_tile_the_arrow_turns_with_the_player(play):
    """Item 113: at (23,14) itself the arrow only follows the player's facing (Terra T26250)."""
    adapter, _ = play("hidden_24087")
    _act(adapter, *OFF_BICYCLE, {"choose": "WALK"})
    _act(adapter, {"walk_to": [23, 14]})
    for way, compass in (("up", "north"), ("left", "west")):
        _act(adapter, {"turn": way.upper()})
        result, _ = _act(adapter, *ITEMFINDER)
        assert f"dinged 4 times, each time with an arrow pointing {way} ({compass}), the way you are facing." in result.feedback


# ---- 99: two battles in one settle -----------------------------------------------------------------------------------

@pytest.mark.rom
def test_a_battle_that_rolls_into_the_next_is_two_battles(play):
    adapter, _ = play("battles_24401")
    result, _ = _act(adapter, {"choose": "RUN"}, {"go_to": "Route 16 (south-west part)"})
    assert "left the battle and" not in result.feedback
    assert "that battle ended, and another battle started (wild Spearow" in result.feedback


# ---- 91: the stairs of the place just left ---------------------------------------------------------------------------

def test_led_here_names_only_a_way_of_the_place_just_left():
    ex = Explorer()
    for key, name in (("1.39", "Victory Road - 1F"), ("1.40", "Victory Road - 2F"), ("1.41", "Victory Road - 3F")):
        ex.maps[key] = MapMemory(key, name, 40, 20)
    ex.maps["1.39"].exits[(3, 2)] = Exit("entrance", None, used=True, leads_to="Victory Road - 2F", leads_key="1.40")
    ex.maps["1.41"].exits[(5, 2)] = Exit("entrance", None, used=True, leads_to="Victory Road - 2F", leads_key="1.40")
    ex.crossings = [("1.41", "1.40", 1), ("1.40", "1.39", 5), ("1.39", "1.40", 9)]
    assert ex.led_here("1.40", (3, 2)) == "In Victory Road - 1F, (3,2) is stairs or an entrance that leads here."
    assert ex.led_here("1.40", (5, 2)) is None          # a way here, but not of the place just left
    assert ex.led_here("1.39", (3, 2)) is None
    ex.crossings = []
    assert ex.led_here("1.40", (3, 2)) is None


@pytest.mark.rom
def test_a_refused_walk_to_the_coordinates_of_the_stairs_just_used_says_so(play):
    result, _ = _act(play("vroad_50240")[0], {"walk_to": [3, 2]})
    assert "(3,2) cannot be stood on, so a walk there would end beside it, and no way to a tile beside it was found from here" in result.feedback   # item 175
    assert "In Victory Road - 1F, (3,2) is stairs or an entrance that leads here." in result.feedback


# ---- the causes of the continuation replays ---------------------------------------------------------------------------

def test_the_new_words_are_explained_in_the_continuation_replays():
    from tools.continue_from import Difference, explain
    cases = (
        ("sealed_parts", "facts", "Location: Route 17 (west part)", "Location: Route 17"),
        ("sealed_parts", "history", "Result: Walked 14 steps and entered Route 17 (west part). Route 17 has another part, the "
         "east part, that no way you have used reaches.", "Result: Walked 14 steps and entered Route 17."),
        ("sealed_parts", "explored", "This place is 2 parts with no walk between them, each named by where it lies; you are in "
         "the west part; no way you have used reaches the east part.", ""),
        ("sealed_list", "explored", "Route 16 (part around (0,8): none; not reached by any way you have used);", ""),
        ("ride_steps", "explored", "- north edge at x=13, in the west part: leads to Route 16 (south-west part), used 5 times; "
         "141 steps from here to (13,0)", "- north edge at x=13: leads to Route 16 (south-west part), used 5 times; 6 steps "
         "from here to (13,0)"),
        ("ride_steps", "place_notes", 'it is a sign that says "Watch out for...".)',
         'it is a sign that says "Watch out for..."; no way found from here.)'),
        ("sealed_edges", "explored", "- north edge at x=12..14, in the west part: not used yet; no way found from here\n"
         "- door (9,6), in the middle part: leads to Vermilion City - House 1; 6 steps from here to (9,7)",
         "- door (9,6): leads to Vermilion City - House 1; 6 steps from here to (9,7)"),
        ("sealed_count", "nudge", "and 57 more places.", "and 49 more places."),
        ("no_surf_there", "history", "To go on over the water, face it and press A to Surf.", "No way to (14,35) was found."),
        ("no_surf_said", "feedback", "", "Surf cannot be started on this water."),
        ("led_here", "feedback", "", "In Victory Road - 1F, (3,2) is stairs or an entrance that leads here."),
        ("itemfinder", "feedback", "", "The Itemfinder dinged 4 times, each time with an arrow pointing right (east)."),
    )
    for cause, section, old, new in cases:
        assert explain([Difference(section, old, new)])[0].cause == cause, (section, old)
    for section, old, new in (
            ("facts", "Location: Route 4 (west part)", "Location: Route 4"),
            ("explored", "- north edge at x=13: leads to Route 16; 6 steps from here", "- south edge at x=13: leads to Route 16"),
            ("feedback", "Result: Walked 14 steps and entered Route 17 (west part).", "Result: Walked 2 steps.")):
        assert explain([Difference(section, old, new)])[0].cause not in (
            "sealed_parts", "sealed_list", "ride_steps", "no_surf_there"), (section, old)


# ---- the turn item through the loop ----------------------------------------------------------------------------------

@pytest.mark.parametrize("on", [True, False])
def test_the_loop_passes_the_turn_item_only_with_its_switch(tmp_path, on):
    from harness.core.runlog import read_trial
    from tests.test_loop import CorridorGame, run
    seen = []
    act = CorridorGame.act

    def spy(self, presses, **kwargs):
        seen.append(tuple(presses))
        return act(self, [p for p in presses if not isinstance(p, Turn)], **kwargs)
    CorridorGame.act = spy
    try:
        _, _, model, trial = run(tmp_path, [_reply({"turn": "DOWN"}, {"button": "A"})], budget=1, pass_milestone=None,
                                 overrides={"help": {"turn_action": on}})
    finally:
        CorridorGame.act = act
    record = read_trial(trial.turns_path.parent).records[0]
    prompt = json.dumps(model.calls[0]["messages"])
    assert ('turn\\\\\\": \\\\\\"DOWN' in prompt or '{\\"turn\\": \\"DOWN\\"}' in prompt) is on
    assert record.skipped is not on and bool(seen) is on
    if on:
        assert seen[0][0] == Turn(Button.DOWN) and record.actions[0] == Turn(Button.DOWN)
