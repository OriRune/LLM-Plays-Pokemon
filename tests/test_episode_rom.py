"""WP4.6: the Gen 3 adapter labels each battle as an episode, on the real game."""
import pytest

from harness.core.interfaces import Button, Press, Scenario
from harness.gen3.adapter import Gen3Adapter
from harness.gen3.scenarios import STATES

A = Press(Button.A)


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    return Gen3Adapter(MgbaBridge(rom_path))


def begin(adapter, state):
    adapter.start(Scenario(state, state, STATES / f"{state}.state", None, 1), 0)


def fight(adapter):
    """Play A A turns until the battle is over. Returns the episode label of each
    observation taken on the way, the first one before any press."""
    labels = [adapter.observe().episode]
    for _ in range(60):
        adapter.act([A, A])
        obs = adapter.observe()
        labels.append(obs.episode)
        if obs.mode != "battle":
            return labels
    raise AssertionError("the battle did not end")


@pytest.mark.rom
def test_episode_is_one_label_per_battle_and_none_outside(adapter):
    begin(adapter, "fx_wild_battle_menu")
    frames = adapter.bridge.frame_count()
    first = adapter.observe().episode
    assert first is not None and adapter.bridge.frame_count() == frames      # a reading never steps
    assert adapter.observe().episode == first                                # repeatable
    labels = fight(adapter)
    assert labels[:-1] == [first] * (len(labels) - 1) and len(labels) >= 2   # constant through the battle
    assert labels[-1] is None                                                # None once it is over
    assert adapter.observe().episode is None

    # the next battle: walk in the grass of Route 1 until one starts
    begin(adapter, "fx_route1_overworld")
    assert adapter.observe().episode is None
    second = None
    for _ in range(12):
        adapter.act([Press(Button.UP, 2), Press(Button.DOWN, 2), Press(Button.UP, 2), Press(Button.DOWN, 2)])
        second = adapter.observe().episode
        if second is not None:
            break
    assert second is not None and second != first
    labels = fight(adapter)
    assert labels[:-1] == [second] * (len(labels) - 1) and labels[-1] is None


@pytest.mark.rom
def test_a_new_start_forgets_the_battle_in_progress(adapter):
    begin(adapter, "fx_wild_battle_menu")
    adapter.observe()
    begin(adapter, "s1_bedroom")
    assert adapter.observe().episode is None
    begin(adapter, "fx_wild_battle_menu")
    assert adapter.observe().episode is not None
