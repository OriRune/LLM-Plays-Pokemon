"""WP7.95 (fix pack 6, four coach notes of Dec 15, 2026, items 170 to 173).

172: the not-run sentence after a choose asked for an action to be sent again on a screen where it cannot work. Luna
T68208 sent FIGHT, CUT and walk_to [5,28]; Venusaur was fully paralysed, the battle menu came back, and the walk was to
be sent "again now that the battle menu is open". Now a walk (walk_to, go_to, explore, a claim's test, a turn) left
unrun at the battle menu is to be sent "once the battle is over", and the other endings ask for a resend only when the
first action left unrun works on the screen that is open.

173: a walk_to whose last step put the player on its tile as a battle started (an exit mat, before the press through
it) was told "Walked 6 steps toward (11,20) ... The walk was cut short by a battle: once it is over, send the same
walk_to again to go on." (Qwen 4 T19344). It is "Walked 6 steps to (11,20), then a battle started ...", with no
cut-short sentence; the not-run sentence for the DOWN after it stays.

171: "Not seen yet: how far this place goes to the north and south (no way found from here)." beside exits with step
counts (Luna T67402 on Route 23): the unseen ends lie past anything a walk reaches, and the line says so: "(beyond
anything a walk reaches here)". The target and untried lines keep "no way found from here", about a thing to walk to.

170: a place note on Pokémon Mansion - 3F naming 1F's stairs (Luna T66656) read "(25,27) is off screen and has not been
on screen yet; no way found from here." A coordinate after which the nearest floor word before it names another floor
of the same building is read on that floor when its memory holds something there, else gets no way mark when it was
never on screen here (``spots.Spotter._floors``).

Fixtures ``tests/fixtures/wp795/`` are built by ``tools/build_wp795_fixtures.py`` from the two runs' checkpoints."""
from __future__ import annotations

import gzip
import re
import shutil
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Choose, GoTo, Press, WalkAround, WalkTo
from harness.gen3.actions import ChooseRun, _cut_sentence

FIX = Path(__file__).parent / "fixtures" / "wp795"

_FORMS = [
    (re.compile(r"(The battle menu was open again after [^,]+, so (?:the action you sent after it was|the \d+ actions "
                r"you sent after it were) not run)(?:: send (?:it|them) again once the battle is over)?\."),
     lambda m: f"{m.group(1)}: send {'it' if 'action you' in m.group(1) else 'them'} again now that the battle menu is "
               "open."),
    (re.compile(r"(The quantity box was open after [^,]+, so (?:the action you sent after it was|the \d+ actions you "
                r"sent after it were) not run)\."),
     lambda m: f"{m.group(1)}: send {'it' if 'action you' in m.group(1) else 'them'} again now that it is open."),
    (re.compile(r"((?:You could move again|The Pokémon list was back) after [^,]+, so (?:the action you sent after it "
                r"was|the \d+ actions you sent after it were) not run)\."),
     lambda m: f"{m.group(1)}: send {'it' if 'action you' in m.group(1) else 'them'} again now."),
]
"""The not-run endings of item 172, back to the words of WP7.92 (in ``tests/test_wp739._OLD_FORMS`` too, before
WP7.92's own form)."""


def wp795_old_words(feedback: str) -> str:
    """A feedback line in the words it had before WP7.95, for the tests that replay logs made before it: the not-run
    endings of item 172 as WP7.92 gave them. Item 173's "Walked N steps to (x,y), then a battle started" is left as it
    is: a walk to a tile whose last step started a battle read so before too (``ended`` "arrived"), and only a walk
    to an exit mat read "toward" with the cut-short sentence; the words cannot tell the two apart. Item 171 and 170
    changed prompt sections, not the feedback."""
    for pattern, old in _FORMS:
        feedback = pattern.sub(old, feedback)
    return feedback


# ---- item 172, the sentence alone ------------------------------------------------------------------------------------

class _MS:
    def __init__(self, detail, mode="battle", text=None):
        self.detail, self.mode, self.text, self.idle, self.waiting_for = detail, mode, text, True, None


class _End:
    def __init__(self, ms):
        self.mode_state = ms


def _chose(first, n=1, detail="battle_move_menu"):
    c = ChooseRun(0, 0, "CUT", ended="chosen", detail=detail, label="CUT")
    c.cut, c.cut_first = n, first
    return c


def test_172_a_walk_left_at_the_battle_menu_waits_for_the_battles_end():
    end = _End(_MS("battle_action_menu"))
    assert _cut_sentence(_chose(WalkTo(5, 28)), end) == ("The battle menu was open again after CUT, so the action you "
                                                        "sent after it was not run: send it again once the battle is "
                                                        "over.")
    assert _cut_sentence(_chose(GoTo("Route 23"), 2), end).endswith("send them again once the battle is over.")
    assert _cut_sentence(_chose(Choose("FIGHT")), end).endswith("send it again now that the battle menu is open.")
    assert _cut_sentence(_chose(Button.A), end).endswith("send it again now that the battle menu is open.")


def test_172_other_endings_ask_again_only_for_what_works_there():
    assert _cut_sentence(_chose(WalkTo(1, 2), detail="shop_list"), _End(_MS("quantity", mode="other"))) == (
        "The quantity box was open after CUT, so the action you sent after it was not run.")
    assert _cut_sentence(_chose(Button.UP, detail="shop_list"), _End(_MS("quantity", mode="other"))).endswith(
        "send it again now that it is open.")
    field = _End(_MS("free", mode="overworld"))
    assert _cut_sentence(_chose(Choose("POTION"), detail="yes_no"), field) == (
        "You could move again after CUT, so the action you sent after it was not run.")
    assert _cut_sentence(_chose(WalkTo(3, 4), detail="yes_no"), field).endswith("send it again now.")
    party = _End(_MS("party_menu", mode="other"))
    assert _cut_sentence(_chose(WalkTo(3, 4), detail="party_reorder"), party) == (
        "The Pokémon list was back after CUT, so the action you sent after it was not run.")
    assert _cut_sentence(_chose(Button.A, detail="party_reorder"), party).endswith("send it again now.")


def test_old_words():
    from tests.test_wp739 import wp739_old_words
    new = ("Chose CUT. The battle menu was open again after CUT, so the action you sent after it was not run: send it "
           "again once the battle is over.")
    assert wp795_old_words(new) == ("Chose CUT. The battle menu was open again after CUT, so the action you sent after "
                                    "it was not run: send it again now that the battle menu is open.")
    assert wp739_old_words(new) == "Chose CUT. The screen changed after CUT, so the action you sent after it was not run."
    two = "Chose BUY. The quantity box was open after BUY, so the 2 actions you sent after it were not run."
    assert wp795_old_words(two) == ("Chose BUY. The quantity box was open after BUY, so the 2 actions you sent after it "
                                    "were not run: send them again now that it is open.")
    assert wp739_old_words(two) == "Chose BUY. The screen changed after BUY, so the 2 actions you sent after it were not run."
    for line in ("Chose NO. You could move again after NO, so the action you sent after it was not run.",
                 "Chose X. The Pokémon list was back after X, so the action you sent after it was not run."):
        assert wp739_old_words(line).endswith("The screen changed after " + line.split(" after ")[1].split(",")[0]
                                              + ", so the action you sent after it was not run.")
    assert wp795_old_words("Moved 2 steps up.") == "Moved 2 steps up."


# ---- through act -----------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _resume(bridge, tmp_path, name):
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    state = tmp_path / f"{name}.state"
    shutil.copy(FIX / f"{name}.state", state)
    Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / f"{name}.state.adapter.json.gz").read_bytes()))
    adapter.resume(state, keep_memory=True)
    return adapter, adapter.observe()


def _act(adapter, *items):
    return adapter.act(list(items), auto_advance_text=True, walk_around=WalkAround())


@pytest.mark.rom
def test_rom_172_luna_68208(bridge, tmp_path):
    """FIGHT, CUT, walk_to [5,28] at a wild Psyduck; logged: "... send it again now that the battle menu is open."."""
    a, _ = _resume(bridge, tmp_path, "battle_68207")
    r = _act(a, Choose("FIGHT"), Choose("CUT"), WalkTo(5, 28))
    assert r.feedback == ("Chose FIGHT: the move list opened, then chose CUT, but VENUSAUR was fully paralysed and did "
                          "not move, and the turn played out. Your Venusaur HP 176→171/314. The battle menu was open "
                          "again after CUT, so the action you sent after it was not run: send it again once the battle "
                          "is over.")
    assert wp795_old_words(r.feedback) == ("Chose FIGHT: the move list opened, then chose CUT, but VENUSAUR was fully "
                                           "paralysed and did not move, and the turn played out. Your Venusaur HP "
                                           "176→171/314. The battle menu was open again after CUT, so the action you "
                                           "sent after it was not run: send it again now that the battle menu is open.")


@pytest.mark.rom
def test_rom_173_qwen_19344(bridge, tmp_path):
    """walk_to [11,20], DOWN: the last step onto the exit mat starts a wild Onix's battle."""
    a, _ = _resume(bridge, tmp_path, "vroad_19343")
    r = _act(a, WalkTo(11, 20), Press(Button.DOWN))
    assert r.feedback == ("Walked 6 steps to (11,20), then a battle started (wild Onix Lv 40). The text was advanced "
                          "for you (2 boxes), and now the battle menu is open. A battle started after the walk_to, so "
                          "the action you sent after it was not run.")
    walk = r.details["walks"][0]
    assert walk["ended"] == "stopped" and tuple(walk["end"]) == (11, 20)


@pytest.mark.rom
def test_rom_171_route23_67400(bridge, tmp_path):
    a, o = _resume(bridge, tmp_path, "route23_67400")
    assert o.location == "Route 23"
    lines = [ln for ln in o.explored_reach_text.splitlines() if ln.startswith("Not seen yet")]
    assert lines == ["Not seen yet: how far this place goes to the north and south (beyond anything a walk reaches "
                     "here)."]
    assert "Not seen yet: how far this place goes to the north and south." in o.explored_text.splitlines()


NOTE = ("In Pokémon Mansion - 3F east, RED is at (18,17); the current goal route is to go down to 1F east and then "
        "reach the stairs at (25,27) for B1F.")


@pytest.mark.rom
def test_rom_170_luna_66656(bridge, tmp_path):
    """The place note of T66656, as the loop asks for it (written in the current place, with the way marks)."""
    a, o = _resume(bridge, tmp_path, "mansion_66655")
    assert o.location == "Pokémon Mansion - 3F"
    # logged: "Here in Pokémon Mansion - 3F, (18,17) is off screen now; (25,27) is off screen and has not been on
    # screen yet; no way found from here."
    assert a.spot_of(NOTE, about=None, written=o.location, reach=True) == (
        "Here in Pokémon Mansion - 3F, (18,17) is off screen now. In Pokémon Mansion - 1F, (25,27) is stairs to "
        "Pokémon Mansion - B1F, used 41 times.")


@pytest.mark.rom
def test_rom_170_a_floor_that_holds_nothing_there(bridge, tmp_path):
    """2F's memory holds nothing at (25,27): the tile is read here, without the way mark, since it was never on screen."""
    a, o = _resume(bridge, tmp_path, "mansion_66655")
    note = "From 3F, go down to 2F and step on (25,27)."     # two floors named: not item 131's one floor
    assert a.spot_of(note, about=None, written=o.location, reach=True) == (
        "Here in Pokémon Mansion - 3F, (25,27) is off screen and has not been on screen yet.")
    # the same tile with no other floor named keeps the mark
    assert a.spot_of("Step on (25,27).", about=None, written=o.location, reach=True) == (
        "Here in Pokémon Mansion - 3F, (25,27) is off screen and has not been on screen yet; no way found from here.")
    # this floor's own word changes nothing
    assert a.spot_of("From 2F, go up to 3F and step on (25,27).", about=None, written=o.location, reach=True).endswith(
        "no way found from here.")
