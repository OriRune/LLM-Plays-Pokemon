"""WP8.18: the Gen 3 adapter's evidence for the goal ladder and its story mark, on real saves. Needs the ROM."""
from pathlib import Path

import pytest

from harness.gen3.evidence import named_places

pytestmark = pytest.mark.rom

ROOT = Path(__file__).resolve().parent.parent
LADDER = Path(__file__).resolve().parent / "fixtures" / "ladder"
BENCH = ROOT / "states" / "bench"


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


def load(adapter, path):
    adapter.resume(path, keep_memory=True)
    return adapter.observe()


def test_the_oak_goal_at_turn_250(adapter):
    obs = load(adapter, LADDER / "gemma12_turn_000250.state")
    ev = adapter.goal_evidence("Go to Professor Oak's house", None, 181)
    assert [e.split(": ", 1)[1].split(".")[0] for e in ev["events"]] == [
        "a scene played", "Bulbasaur joined your party", "you won a battle with a trainer"]
    assert ev["events"][0].startswith("169 turns ago, Pallet Town - Professor Oak's Lab:")
    blocks = ev["blocks"]
    # the lab door, gone through 47 times, was blocks[0] until WP8.19: an exit used again and again is the
    # player's own loop, never listed
    assert not any("went through" in b for b in blocks)
    assert blocks[0] == ('You read the sign at (16,16) in Pallet Town 5 times, the same text the last 5 times: '
                         '"OAK POKéMON RESEARCH LAB".')
    assert blocks[1].startswith('The professor "OAK" at (6,3) in Pallet Town - Professor Oak\'s Lab said the same the '
                                'last 2 times')                                     # WP7.49: the full label
    assert len(blocks) == 8
    assert ev["names"][0].startswith("Places you have been: Pallet Town; Pallet Town - your house 1F; "
                                     "Pallet Town - Professor Oak's Lab;")
    assert '"OAK" (the professor in Pallet Town - Professor Oak\'s Lab)' in ev["names"][1]
    assert named_places(adapter, "Go to Professor Oak's house") == ["4.3"]
    # since the turn the goal was written only: a younger goal sees none of those events
    assert adapter.goal_evidence("Go to Professor Oak's house", None, 100)["events"] == []
    assert obs.story_mark is not None


def test_the_story_mark_holds_through_doors_and_changes_with_the_starter(adapter):
    in_lab = load(adapter, LADDER / "gemma12_turn_000200.state").story_mark
    outside = load(adapter, LADDER / "gemma12_turn_000250.state").story_mark
    starter = load(adapter, LADDER / "gemma12_milestone_starter_obtained.state").story_mark
    assert in_lab == outside and starter != outside


def test_a_goal_about_someone_who_left(adapter):
    load(adapter, BENCH / "e2_stale_goal.state")
    ev = adapter.goal_evidence("Talk to the spiky-haired boy at (10,5) in Professor Oak's Lab",
                               "Pallet Town - Professor Oak's Lab", 41)
    assert ev["events"] == []          # the save's event log is from before WP7.27
    assert ev["blocks"][0] == ('The spiky-haired boy "BLUE" you met in Pallet Town - Professor Oak\'s Lab is no '
                                'longer there.')                                   # WP7.49: the full label
    spot = adapter.spot_of("Talk to the spiky-haired boy at (10,5) in Professor Oak's Lab",
                           about="Pallet Town - Professor Oak's Lab")
    assert "the spiky-haired boy has left this place" in spot


def test_the_starter_save_before_oak(adapter):
    load(adapter, BENCH / "e4_starter.state")
    ev = adapter.goal_evidence("Find Professor Oak", None, 40)
    assert ev["events"] == []
    # the house door (13 uses) is the player's own loop and leads nowhere the goal names: not listed
    assert ev["blocks"] == []
    assert ev["names"][1] == 'Names the game printed for people: "MOM" (the woman in Pallet Town - your house 1F).'
