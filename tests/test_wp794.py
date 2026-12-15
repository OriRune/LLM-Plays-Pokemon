"""WP7.94 (fix pack 6, two coach notes of Dec 15, 2026, items 168 and 169).

168: a blocked move's note that a later press of the same act made stale. Qwen 4 T17252 (Pokémon Mansion B1F) sent
walk_to [4,7], RIGHT, A: RIGHT was blocked by the item ball at (5,7), the A checked it and the Secret Key went into the
bag, and the note still said "An object (item ball) is in the way at (5,7): face it and press A to check it." A note
whose advice to press A at its tile was followed by an A there that opened something is left out (an object, a
boulder, a sign, a counter, a tile that can be looked at), and so is a note on someone or something no longer on its
tile at the act's end. A person's note gives no advice and stays while the person stands there.

169: a field move the game refused on the Pokémon list. Luna T63406 and T63412 (Victory Road 1F) chose STRENGTH facing
no boulder and read only the game's "Can't use that here."; the result now adds the condition the game's setup
function checks, one sentence per move (``actions.FIELD_MOVE_RULES``).

Fixtures ``tests/fixtures/wp794/`` are built by ``tools/build_wp794_fixtures.py`` from the two runs' checkpoints."""
from __future__ import annotations

import gzip
import re
import shutil
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Choose, Press, WalkAround, WalkTo
from harness.gen3 import actions
from harness.gen3.actions import FIELD_MOVE_RULES, _advice_followed, _advises_a

FIX = Path(__file__).parent / "fixtures" / "wp794"
WP776 = Path(__file__).parent / "fixtures" / "wp776"
ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"
READER = ROOT / "tests" / "fixtures" / "reader"

_RULES = re.compile(" (?:" + "|".join(re.escape(s) for s in FIELD_MOVE_RULES.values()) + ")")


def wp794_old_words(feedback: str) -> str:
    """A feedback line in the words it had before WP7.94, for the tests that replay logs made before it: without the
    sentence on what the game checks before a field move it refused (item 169). Item 168 changed only the blocked
    note, which is not part of the feedback."""
    return _RULES.sub("", feedback)


def test_old_words_drop_the_field_move_sentence():
    new = ("Chose STRENGTH: a message appeared. The text was advanced for you (1 box), and now the Pokémon list is "
           "open. " + FIELD_MOVE_RULES["STRENGTH"])
    assert wp794_old_words(new) == ("Chose STRENGTH: a message appeared. The text was advanced for you (1 box), and "
                                    "now the Pokémon list is open.")
    assert wp794_old_words("Moved 2 steps up.") == "Moved 2 steps up."
    from tests.test_wp739 import wp739_old_words
    for sentence in FIELD_MOVE_RULES.values():
        assert wp739_old_words("Chose X: a message appeared. " + sentence) == "Chose X: a message appeared."


def test_notes_that_tell_the_player_to_press_a():
    assert _advises_a("An object (item ball) is in the way at (5,7): face it and press A to check it.")
    assert _advises_a("A sign is in the way at (4,7): signs cannot be walked onto. Press A while facing it to read it.")
    assert _advises_a("A counter is in the way at (3,3): talk across it.")
    assert _advises_a("The tile at (6,5) is blocked (? on the map): it cannot be walked on. Something there can be "
                      "looked at: press A while facing it.")
    assert _advises_a("A boulder is in the way at (7,16): Strength is not in use here, so pressing into it does not "
                      "move it. Face it and press A to check it.")
    assert not _advises_a("A person (clerk) is in the way at (6,27).")
    assert not _advises_a("Water is in the way at (7,17): it cannot be walked on.")
    assert not _advises_a("The tile at (6,5) is blocked (? on the map): it cannot be walked on. Something there can be "
                          "looked at with A from below.")
    assert not _advises_a(None)


def test_what_is_left_of_a_followed_note_is_the_stairs_sentence():
    assert _advice_followed("An object (item ball) is in the way at (5,7): face it and press A to check it.") is None
    assert _advice_followed("A counter is in the way at (3,3): talk across it. You are on stairs: press RIGHT to use "
                            "it.") == "You are on stairs: press RIGHT to use it."


def test_every_field_move_has_one_sentence_naming_what_is_checked():
    assert set(FIELD_MOVE_RULES) == {"STRENGTH", "CUT", "ROCK SMASH", "FLASH", "FLY", "TELEPORT", "DIG", "SURF",
                                     "WATERFALL", "SOFTBOILED", "MILK DRINK"}
    for move, sentence in FIELD_MOVE_RULES.items():
        assert sentence.startswith(f"{move} can be used from this menu ") and sentence.count(".") == 1, sentence


# ---- through act -----------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _resume(bridge, tmp_path, name, fix=FIX):
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    state = tmp_path / f"{name}.state"
    shutil.copy(fix / f"{name}.state", state)
    packed = fix / f"{name}.state.adapter.json.gz"
    if packed.exists():
        Path(f"{state}.adapter.json").write_bytes(gzip.decompress(packed.read_bytes()))
    else:
        shutil.copy(fix / f"{name}.state.adapter.json", f"{state}.adapter.json")
    adapter.resume(state, keep_memory=True)
    return adapter, adapter.observe()


def _act(adapter, *items):
    return adapter.act(list(items), auto_advance_text=True, walk_around=WalkAround())


def _bump(bridge, state: Path, items):
    """``items`` from a plain state, as ``tests/test_blocked_note.py`` runs them (no auto-advance)."""
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(bridge)
    adapter.bridge.load_state(state)
    adapter.executor.settled, adapter.executor.last_settle = False, None
    return adapter.act(items)


@pytest.mark.rom
def test_rom_168_the_item_ball_checked_in_the_same_act_has_no_note(bridge, tmp_path):
    """Qwen 4 T17252: walk_to [4,7], RIGHT, A. The feedback is the logged one; the note is gone."""
    a, o = _resume(bridge, tmp_path, "mansion_17251")
    assert o.location.startswith("Pokémon Mansion - B1F")
    r = _act(a, WalkTo(4, 7), Press(Button.RIGHT), Press(Button.A))
    assert r.feedback == ("Walked 2 steps to (4,7), then turned right but could not move from (4,7) into (5,7), then a "
                          "dialog opened. The text was advanced for you (2 boxes), and you can move again. Bag gained "
                          "Secret Key x1.")
    assert r.blocked_note is None


@pytest.mark.rom
def test_rom_168_the_note_stays_when_nothing_followed_it(bridge, tmp_path):
    a, _ = _resume(bridge, tmp_path, "mansion_17251")
    r = _act(a, WalkTo(4, 7), Press(Button.RIGHT))
    assert r.blocked_note == "An object (item ball) is in the way at (5,7): face it and press A to check it."


@pytest.mark.rom
def test_rom_168_an_object_gone_by_the_acts_end_has_no_note(bridge, tmp_path, monkeypatch):
    """The other half of the rule alone: with the advice rule off, the ball taken by the act's A still ends the note."""
    monkeypatch.setattr(actions, "_advises_a", lambda note: False)
    a, _ = _resume(bridge, tmp_path, "mansion_17251")
    r = _act(a, WalkTo(4, 7), Press(Button.RIGHT), Press(Button.A))
    assert "Bag gained Secret Key x1." in r.feedback and r.blocked_note is None


@pytest.mark.rom
def test_rom_168_a_sign_read_and_a_counter_talked_across_in_the_same_act(bridge):
    r = _bump(bridge, STATES / "s2_pallet_outdoors.state", [WalkTo(3, 7), Press(Button.RIGHT)])
    assert r.blocked_note.startswith("A sign is in the way at (4,7)")
    r = _bump(bridge, STATES / "s2_pallet_outdoors.state", [WalkTo(3, 7), Press(Button.RIGHT), Press(Button.A)])
    assert "a dialog opened" in r.feedback and r.blocked_note is None
    r = _bump(bridge, READER / "viridian_mart_shopping.state", [Press(Button.LEFT), Press(Button.A)])
    assert r.blocked_note is None and r.stop_event is None


@pytest.mark.rom
def test_rom_168_a_person_talked_to_who_still_stands_there_keeps_the_note(bridge):
    """The note on a person gives no advice, and the clerk is still on (6,27) after talking."""
    r = _bump(bridge, READER / "r1_potion.state", [Press(Button.UP), Press(Button.A)])
    assert "a dialog opened" in r.feedback
    assert r.blocked_note == "A person (clerk) is in the way at (6,27)."


@pytest.mark.rom
def test_rom_169_strength_refused_says_what_the_game_checks(bridge, tmp_path):
    """Luna T63403 to T63406, in one act as T63412 sent it: START, POKéMON, VENUSAUR, STRENGTH at (19,16), facing no
    boulder."""
    a, o = _resume(bridge, tmp_path, "vroad_63402")
    assert o.location.startswith("Victory Road - 1F")
    _act(a, WalkTo(19, 16))
    a.observe()
    r = _act(a, Press(Button.START), Choose("POKéMON"), Choose("VENUSAUR"), Choose("STRENGTH"))
    assert r.seen_text == ("Can't use that here.",)
    assert r.feedback.endswith("then chose STRENGTH: a message appeared. The text was advanced for you (1 box), and "
                               "now the Pokémon list is open. STRENGTH can be used from this menu only while facing a "
                               "boulder, not while surfing.")
    assert wp794_old_words(r.feedback).endswith("and now the Pokémon list is open.")


@pytest.mark.rom
@pytest.mark.parametrize("mon,move,said", [
    ("VENUSAUR", "CUT", "There's nothing to CUT."),
    ("HORSEA", "SURF", "No SURFING here!"),
    ("PIDGEOTTO", "FLY", "Can't use that here."),
])
def test_rom_169_other_field_moves_refused_in_victory_road(bridge, tmp_path, mon, move, said):
    a, _ = _resume(bridge, tmp_path, "vroad_63402")
    r = _act(a, Press(Button.START), Choose("POKéMON"), Choose(mon), Choose(move))
    assert r.seen_text == (said,)
    assert r.feedback.endswith(" " + FIELD_MOVE_RULES[move]) and r.feedback.count(" can be used from this menu") == 1


@pytest.mark.rom
def test_rom_169_a_field_move_the_game_takes_gets_no_sentence(bridge, tmp_path):
    """DIG in Victory Road (an Escape Rope works there) asks its yes/no; STRENGTH facing the boulder at (7,16) runs."""
    a, _ = _resume(bridge, tmp_path, "vroad_63402")
    r = _act(a, Press(Button.START), Choose("POKéMON"), Choose("DIGLETT"), Choose("DIG"))
    assert "a yes/no question appeared" in r.feedback and "can be used from this menu" not in r.feedback
    a, o = _resume(bridge, tmp_path, "luna_vr1f_39645", fix=WP776)
    assert "Next to you: up (7,16) b boulder" in o.map_memory_text
    r = _act(a, Press(Button.START), Choose("POKéMON"), Choose("VENUSAUR"), Choose("STRENGTH"))
    assert "can be used from this menu" not in r.feedback, r.feedback
    assert not any(t.startswith(actions.FIELD_MOVE_REFUSALS) for t in r.seen_text), r.seen_text
