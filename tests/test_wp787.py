"""How often a goal was set aside (item 142), a place entered on ground its boulders shut in (143), boulders counted where
they were moved (144) and thin ice not fallen through yet (147): WP7.87, Terra's game of Dec 14, 2026, T30501 to T31500.

Item 142: two goals swapped about every 40 turns, each offered back by "Goals you set aside" as if set aside once."""
import gzip
import json
import shutil
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround
from harness.core.memory import MAX_PARKED, KnowledgeBase, clean_goal
from harness.core.prompt import _set_aside_section, _stamped_goal_lines
from harness.core.reply import _parse_item
from harness.gen3.places import SHUT_IN

FIX = Path(__file__).resolve().parent / "fixtures"

EMBER = "Explore the eastern part of Mt. Ember - Summit"
CAVE = "Investigate the unchecked area in Icefall Cave - B1F (south-east part)"


def swap(kb, turns):
    for i, turn in enumerate(turns):
        kb.apply([EMBER if i % 2 == 0 else CAVE], (), turn, place="Four Island")


def aside(kb):
    return _set_aside_section(kb)[0][1]


def goal_line(kb, now=600):
    return _stamped_goal_lines(kb, True, now, 0)[0]


def test_a_goal_set_aside_once_reads_as_before():
    kb = KnowledgeBase()
    swap(kb, [100, 140])
    assert f"- {EMBER}  [set aside on turn 140]" in aside(kb)
    swap(kb, [180])
    assert goal_line(kb) == f"1. {EMBER}  [written turn 180, while in Four Island]"


def test_a_goal_swapped_again_and_again_says_so_in_both_lists():
    kb = KnowledgeBase()
    swap(kb, [100, 140, 180, 220, 260, 300])          # EMBER set aside on 140, 220, 300; CAVE on 180, 260
    assert f"- {EMBER}  [set aside 3 times, first on turn 140, last on turn 300]" in aside(kb)
    assert goal_line(kb) == (f"1. {CAVE}  [written turn 300, while in Four Island; set aside 2 times before, "
                             "first on turn 180]")


def test_a_rewording_keeps_the_count_and_other_numbers_do_not():
    kb = KnowledgeBase()
    swap(kb, [100, 140, 180, 220])
    assert kb.parked("Explore the eastern part of the Mt. Ember Summit").times == 2
    kb._count_parked("Read the sign at (5,14)", 230)
    assert kb.parked("Read the sign at (5,14) again").times == 1 and kb.parked("Read the sign at (5,15)") is None


def test_done_ends_the_count():
    kb = KnowledgeBase()
    swap(kb, [100, 140, 180, 220, 260])
    kb.apply(None, (), 270, done=[EMBER])
    assert kb.parked(EMBER) is None and kb.parked(CAVE).times == 2


def test_the_count_is_saved_and_older_files_load(tmp_path):
    kb = KnowledgeBase()
    swap(kb, [100, 140, 180, 220])
    path = tmp_path / "k.json"
    kb.save(path)
    data = json.loads(path.read_text())
    assert data["parked"][-1] == {"text": EMBER, "times": 2, "first": 140, "last": 220}
    assert KnowledgeBase.load(path).parked(EMBER).times == 2
    del data["parked"]
    path.write_text(json.dumps(data))
    assert KnowledgeBase.load(path).parked(EMBER) is None
    data["parked"] = [7, {"text": EMBER}, {"text": EMBER, "times": True, "first": 1, "last": 2}]
    path.write_text(json.dumps(data))
    assert KnowledgeBase.load(path).parked(EMBER) is None


def test_the_count_stays_short():
    kb = KnowledgeBase()
    for i in range(MAX_PARKED + 5):
        kb.apply([f"Reach tile ({i},{i})"], (), 10 + i)
    assert len(kb._parked) == MAX_PARKED


def test_the_new_tags_are_taken_off_a_goal_sent_back():
    for tag in ("[set aside 3 times, first on turn 140, last on turn 300]",
                "[written turn 300, while in Four Island; set aside 2 times before, first on turn 180]",
                "[in Icefall Cave - B1F; written turn 300; set aside 2 times before, first on turn 180]",
                "[set aside 3 times, first on tu"):
        assert clean_goal(f"{EMBER}  {tag}") == EMBER, tag


# ---- 143, 144, 147: on the game ----------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


@pytest.fixture
def play(bridge, tmp_path):
    def start(name):
        from harness.gen3.adapter import Gen3Adapter
        adapter = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
        state = tmp_path / "start.state"
        shutil.copy(FIX / f"{name}.state", state)
        Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / f"{name}.state.adapter.json.gz").read_bytes()))
        adapter.resume(state, keep_memory=True)
        return adapter, adapter.observe()
    return start


def act(adapter, *items):
    parsed = [y for i, x in enumerate(items) for y in _parse_item(x, i, pathfinder=True, menu_choice=True)]
    result = adapter.act(parsed, auto_advance_text=True, walk_around=WalkAround())
    return result.feedback, adapter.observe()


def key_of(adapter, name):
    return next(k for k, m in adapter.explorer.maps.items() if m.name == name)


@pytest.mark.rom
def test_a_place_entered_among_its_boulders_is_reached(play):
    """T30512 and 8 more: "No way to Mt. Ember - Summit is known from here: ... things standing now in Mt. Ember -
    Exterior shut off its exit mat (29,7), press UP.", while the 23-step walk there was open."""
    adapter, _ = play("wp787/path_31300")
    guide, summit = adapter.executor.places, key_of(adapter, "Mt. Ember - Summit")
    assert guide.resolve("Mt. Ember - Summit", key_of(adapter, "Mt. Ember - Summit Path 2F")).outcome == "go"
    feedback, _ = act(adapter, {"go_to": "Mt. Ember - Summit"})
    assert "No way" not in feedback and "on the way to Mt. Ember - Summit" in feedback, feedback
    ends = [link for link in guide.links() if link.dest_node == (summit, SHUT_IN)]
    assert [(link.tiles, link.kind) for link in ends] == [(((29, 7),), "mat")]
    assert not [link for link in guide.links() if link.node == (summit, SHUT_IN)]        # no way goes on from there


@pytest.mark.rom
def test_the_boulders_that_went_back_are_those_of_this_place(play):
    """T31251: four pushes on the summit, then on entering the Exterior "the boulder you had moved went back": the one
    moved in the Exterior (T31242)."""
    adapter, _ = play("wp787/summit_31250")
    feedback, _ = act(adapter, {"go_to": "Mt. Ember - Exterior (north part)"})
    assert "While you were away, the boulder you had moved here went back to where it started." in feedback, feedback


@pytest.mark.rom
def test_ice_once_taken_for_ground_is_no_changed_ground(play):
    """Item 148: Icefall Cave B1F's parts were one ground in readings from before the ice was read; the Pokémon Mansion's
    switches did change its ground."""
    from harness.gen3.parts import changed_words
    adapter, _ = play("wp785/icefall_29250")
    ex = adapter.explorer

    def said(name):
        key = key_of(adapter, name)
        mp = ex.parts.of(key)
        return [w for h in mp.parts for p in mp.parts if h.index != p.index
                for w in [changed_words(ex, key, mp, h.index, p.index)] if w]

    assert said("Icefall Cave - B1F") == []
    assert all("a walk joined it to this part: the ground here has changed since" in w for w in said("Pokémon Mansion - 2F"))
    assert said("Pokémon Mansion - 2F")


@pytest.mark.rom
def test_thin_ice_not_fallen_through_is_listed(play):
    """Icefall Cave 1F: the exits named only the five tiles already fallen through, which all drop into one part."""
    adapter, obs = play("wp785/icefall_29250")
    line = ("Thin ice seen here with no fall through it on record: (8,3); (10,5); (15,5), no way found from here; "
            "(16,9), no way found from here.")
    assert line in obs.explored_reach_text.split("\n")
    for m in adapter.explorer.maps.values():                  # nobody who never fell is told what thin ice does
        for tile in [t for t, e in m.exits.items() if e.direction == "broken ice" or "ice" in str(e.direction)]:
            del m.exits[tile]
    adapter._last_ways = None
    assert "Thin ice seen here" not in adapter.observe().explored_reach_text


@pytest.mark.rom
def test_a_swim_within_one_act_is_told(play):
    """Item 149: YES to Surf and 8 steps up in one act (Luna T58472) said nothing of getting out again, and the next reply
    began "I'm on the water route"."""
    adapter, _ = play("wp785/surfing_56536")
    feedback, _ = act(adapter, {"button": "DOWN", "count": 2})
    assert "You got out of the water and are on foot." in feedback, feedback
    act(adapter, {"walk_to": [12, 118]})
    act(adapter, {"button": "UP", "count": 1}, {"button": "A", "count": 1})
    feedback, _ = act(adapter, {"choose": "YES"}, {"button": "DOWN", "count": 3})
    assert "You surfed, then got out of the water and are on foot." in feedback, feedback
    feedback, _ = act(adapter, {"button": "DOWN", "count": 1})
    assert "surf" not in feedback.lower() and "water" not in feedback, feedback


def test_item151_choose_example_skips_a_move_with_no_pp():
    from harness.gen3.mode import Choice, Menu, choice_text
    moves = [Choice("STRENGTH", "(PP 0/15)"), Choice("SLEEP POWDER", "(PP 7/15)"),
             Choice("LEECH SEED", "(PP 3/10)"), Choice("CUT", "(PP 13/30)")]
    text = choice_text(Menu(choices=tuple(moves), cursor=0))
    assert text.endswith('Send {"choose": "SLEEP POWDER"} to pick one.')
    none_left = [Choice("TACKLE", "(PP 0/35)"), Choice("GROWL", "(PP 0/40)")]
    assert choice_text(Menu(choices=tuple(none_left), cursor=0)).endswith('Send {"choose": "TACKLE"} to pick one.')
