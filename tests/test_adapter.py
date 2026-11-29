"""Gen3Adapter: the Adapter protocol, run control, checkpoints and the prompt text (WP3.4).

Press execution itself is tested in tests/test_actions.py.
"""
from __future__ import annotations

import json

import pytest

from harness.core.interfaces import Adapter, Button, Observation, Press, Scenario
from harness.gen3.adapter import PROMPT_TEXT, Gen3Adapter
from harness.gen3.profiles import UnsupportedRomError
from harness.gen3.scenarios import STATES, find_scenario


class OtherRom:
    def game_code(self):
        return "AXVE"

    def rom_revision(self):
        return 0

    def rom_sha1(self):
        return "0" * 40


def test_unknown_rom_is_refused_with_a_clear_message():
    with pytest.raises(UnsupportedRomError, match="unsupported ROM: found game code 'AXVE'"):
        Gen3Adapter(OtherRom())


def test_prompt_text_is_short_and_mechanical():
    words = PROMPT_TEXT.split()
    assert 50 <= len(words) <= 120                # about 130 tokens with the sentence about people (WP7.5)
    for button in Button:
        assert button.value in PROMPT_TEXT
    for hint in ("Oak", "Pallet", "grass", "starter", "north", "should", "badge"):
        assert hint.lower() not in PROMPT_TEXT.lower()


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    return Gen3Adapter(MgbaBridge(rom_path))


@pytest.mark.rom
def test_protocol_and_describe(adapter):
    assert isinstance(adapter, Adapter)
    d = adapter.describe()
    assert d["game_code"] == "BPRE" and d["revision"] == 0
    assert d["rom_sha1"] == "41cb23d8dccc8ebd7c649cd8fbb58eeace6e2fdc"
    assert d["core_version"].startswith("mGBA 0.10.5") and d["profile"] == "Pokemon FireRed (US) v1.0"
    json.dumps(d)
    assert set(adapter.scenarios()) >= {"s1_leave_home", "s5_first_badge", "open_run"}
    assert adapter.prompt_text() == PROMPT_TEXT


@pytest.mark.rom
def test_start_observe_and_milestones(adapter):
    adapter.start(find_scenario("S3"), 17)
    assert adapter.milestones() == []                    # starter and left_house were true at start
    b = adapter.bridge
    frames = b.frame_count()
    assert frames >= 17
    obs = adapter.observe()
    assert isinstance(obs, Observation)
    assert b.frame_count() == frames                      # a clean read does not step
    again = adapter.observe()
    assert again.facts == obs.facts and again.screenshot.tobytes() == obs.screenshot.tobytes()
    assert obs.mode == "overworld" and obs.location == "Pallet Town - Professor Oak's Lab"
    assert obs.facts["settled"] == "idle" and obs.facts["retry_unresolved"] is False
    assert obs.screenshot.size == (240, 160)
    assert "Location: Pallet Town - Professor Oak's Lab" in obs.facts_text
    assert adapter.fingerprint() == adapter.fingerprint()
    json.dumps(obs.facts)


@pytest.mark.rom
def test_idle_offset_changes_frames_not_the_start_screen(adapter):
    adapter.start(find_scenario("S1"), 0)
    first = adapter.observe()
    adapter.start(find_scenario("S1"), 300)
    later = adapter.observe()
    assert first.facts["x"] == later.facts["x"] and first.facts["mode_detail"] == later.facts["mode_detail"] == "free"


@pytest.mark.rom
def test_checkpoint_keeps_milestones_and_settle_state(adapter, tmp_path):
    adapter.start(find_scenario("S1"), 0)
    for spec in (("RIGHT", 4), ("UP", 4), ("LEFT", 1), ("DOWN", 3), ("LEFT", 2), ("DOWN", 3), ("LEFT", 4),
                 ("DOWN", 1)):
        adapter.act([Press(Button(spec[0]), spec[1])])
    assert adapter.milestones() == ["left_house"]
    path = tmp_path / "turn_0007.state"
    adapter.save_checkpoint(path)
    side = json.loads((tmp_path / "turn_0007.state.adapter.json").read_text())
    assert side["milestones_reached"] == ["left_house"] and side["settled"] is True
    obs = adapter.observe()
    r1 = adapter.act([Press(Button.RIGHT, 2), Press(Button.A)])
    adapter.start(find_scenario("S1"), 5)                 # a different trial in between
    assert adapter.milestones() == []
    adapter.load_checkpoint(path)
    assert adapter.milestones() == ["left_house"]
    assert adapter.observe().facts == obs.facts
    r2 = adapter.act([Press(Button.RIGHT, 2), Press(Button.A)])
    assert r1 == r2


@pytest.mark.rom
def test_act_with_nothing_and_bad_requests(adapter):
    adapter.start(Scenario("x", "x", STATES / "s1_bedroom.state", None, 1), 0)
    r = adapter.act([])
    assert r.executed == () and r.requested == 0 and r.stop_event is None and r.frames == 0
    with pytest.raises(ValueError):
        adapter.act([Press(Button.A, 13)])
    adapter.close()
