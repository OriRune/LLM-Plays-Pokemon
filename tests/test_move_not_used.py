"""WP2.21 (a move not used): a chosen move the game did not use is said so, from RAM.

Met in the Gemma 4 12B game of Dec 3, 2026 (``runs/bench/20261203-222857_*``, the H3 catch test): a
fully paralysed WARTORTLE read "chose BUBBLE and the turn played out" while the game printed
"WARTORTLE is paralyzed! It can't move!", which went by only in the text seen.

Fixture ``tests/fixtures/move_not_used/paras_turn2654.state`` (with its adapter sidecar, so the replay
starts settled exactly as the run did): that trial's game at the start of turn 2654, the battle menu
against a wild Paras Lv 12, WARTORTLE paralysed for real. It was made by loading the trial's
``turn_002650`` checkpoint and replaying the logged actions of turns 2651 to 2653 (each gave the
logged feedback). Replaying turns 2654 to 2660 gives the logged feedback on the two turns the move was
used and the new words on the five it was not, each matching the game's own text.

Sleep, freeze, confusion, flinch and infatuation are injected into ``gBattleMons[0]`` on the same
state (status1 / status2), with a few idle frames first to pick the game's random outcome; every
injected case is checked against the game's text seen in the same act.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.core.interfaces import Button, Choose, Press
from harness.gen3 import actions as A
from harness.gen3 import party as P
from harness.gen3.profiles.firered_us_v10_symbols import SYMBOLS

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "move_not_used"
STATE = FIX / "paras_turn2654.state"
ENCORE = ROOT / "tests" / "fixtures" / "encore" / "encore_turn749.state"


# --- no ROM ---------------------------------------------------------------------------------------------

def test_every_cause_has_words_and_the_script_ranges_are_the_short_scripts_pret_gives():
    causes = {c for _, _, c in A.PROTECT_STRUCT_FLAGS} | {c for _, _, c in A.NOT_USED_SCRIPTS} | {"fainted"}
    assert causes == set(A.NOT_USED_WORDS) == {"paralysis", "sleep", "freeze", "confusion", "flinch", "love",
                                               "scared",   # WP7.68: a GHOST the game cannot identify
                                               "fainted"}  # WP7.88: knocked out before its move (turn order)
    for first, after, _ in A.NOT_USED_SCRIPTS:
        start, end = SYMBOLS[first][0], SYMBOLS[after][0]
        assert 0 < end - start < 0x20            # printstring, waitmessage, statusanimation, goto
    assert SYMBOLS["gProtectStructs"][1] == 4 * 0x10


# --- the real game --------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, path: Path = STATE):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    if Path(str(path) + ".adapter.json").is_file():
        a.load_checkpoint(path)
    else:
        bridge.load_state(path)
        a.explorer.forget_position()
    return a


PARALYSED = "WARTORTLE was fully paralysed and did not move"

# turn -> (actions as the run sent them, the feedback now); None: the logged feedback, unchanged
REPLAY = {
    2654: ([Choose("FIGHT"), Press(Button.A)],
           f"Chose FIGHT: the move list opened, then chose RAPID SPIN, but {PARALYSED}, and the turn played out. "
           "Your Wartortle HP 50→48/86."),
    2655: ([Choose("FIGHT"), Press(Button.DOWN), Press(Button.A)],
           f"Chose FIGHT: the move list opened, then cursor is now on BUBBLE, then chose BUBBLE, but {PARALYSED}, "
           "and the turn played out."),
    2656: ([Choose("FIGHT"), Press(Button.DOWN), Press(Button.A)],
           "Chose FIGHT: the move list opened, then nothing changed, then chose BUBBLE and the turn played out. "
           "Foe Paras HP 100%→65%."),
    2657: ([Choose("FIGHT"), Choose("BUBBLE")],
           f"Chose FIGHT: the move list opened, then chose BUBBLE, but {PARALYSED}, and the turn played out."),
    2658: ([Choose("FIGHT"), Choose("BUBBLE")],
           f"Chose FIGHT: the move list opened, then chose BUBBLE, but {PARALYSED}, and the turn played out."),
    2659: ([Choose("FIGHT"), Choose("BUBBLE")],
           f"Chose FIGHT: the move list opened, then chose BUBBLE, but {PARALYSED}, and the turn played out. "
           "Your Wartortle HP 48→46/86."),
    2660: ([Choose("FIGHT"), Choose("BUBBLE")],
           "Chose FIGHT: the move list opened, then chose BUBBLE and the turn played out. "
           "Your Wartortle HP 46→40/86, foe Paras HP 65%→26%."),
}


@pytest.mark.rom
def test_rom_full_paralysis_in_the_real_game_is_said_and_a_move_used_is_not(bridge):
    a = _adapter(bridge)
    for turn, (actions, feedback) in REPLAY.items():
        r = a.act(actions, auto_advance_text=True)
        assert r.feedback == feedback, turn
        paralysed = "WARTORTLE is paralyzed!\nIt can't move!" in r.seen_text
        assert paralysed == (PARALYSED in r.feedback), turn            # the game's own text agrees
        assert ("not_used" in r.details) == paralysed, turn
        if paralysed:
            assert [n["why"] for n in r.details["not_used"]] == ["paralysis"]
            assert r.details["not_used"][0]["auto"] is False
        assert r.stop_event is None


# case -> (status1, status2 bits ORed in, idle frames first, the game's text, words in the feedback or None)
INJECTED = {
    "sleep": (3, 0, 0, "WARTORTLE is fast\nasleep.", "WARTORTLE was asleep and did not move"),
    "woke_up": (1, 0, 0, "WARTORTLE used\nBUBBLE!", None),        # wakes and moves in the same turn
    "freeze": (0x20, 0, 0, "WARTORTLE is\nfrozen solid!", "WARTORTLE was frozen and did not move"),
    "thawed": (0x20, 0, 3, "WARTORTLE was\ndefrosted!", None),
    "confusion": (0, 2, 2, "It hurt itself in its\nconfusion!", "WARTORTLE hurt itself in its confusion instead"),
    "confused_moved": (0, 2, 0, "WARTORTLE used\nBUBBLE!", None),
    "flinch": (0, 8, 0, "WARTORTLE flinched!", "WARTORTLE flinched and did not move"),
    "love": (0, 1 << 17, 2, "WARTORTLE is\nimmobilized by love!", "WARTORTLE was immobilised by love and did not move"),
    "love_moved": (0, 1 << 17, 0, "WARTORTLE used\nBUBBLE!", None),
}


def _inject(bridge, a, status1: int, status2: int, delay: int) -> None:
    bridge.set_keys([])
    bridge.step(delay)
    base = a.profile.symbol("gBattleMons")              # battler 0, the player's
    bridge.write32(base + P.BM_STATUS1, status1)
    bridge.write32(base + P.BM_STATUS2, bridge.read32(base + P.BM_STATUS2) | status2)


@pytest.mark.rom
@pytest.mark.parametrize("case", list(INJECTED))
def test_rom_injected_causes_are_said_only_when_the_game_says_the_move_was_not_used(bridge, case):
    status1, status2, delay, game_text, words = INJECTED[case]
    a = _adapter(bridge)
    _inject(bridge, a, status1, status2, delay)
    r = a.act([Choose("FIGHT"), Choose("BUBBLE")], auto_advance_text=True)
    assert game_text in r.seen_text
    if words is None:
        assert r.feedback.startswith("Chose FIGHT: the move list opened, then chose BUBBLE and the turn played out.")
        assert "not_used" not in r.details
    else:
        assert r.feedback.startswith(f"Chose FIGHT: the move list opened, then chose BUBBLE, but {words}, "
                                     "and the turn played out.")
        assert len(r.details["not_used"]) == 1


@pytest.mark.rom
def test_rom_with_buttons_the_a_on_the_move_list_carries_the_cause(bridge):
    a = _adapter(bridge)
    _inject(bridge, a, 0, 8, 0)
    r = a.act([Press(Button.A), Press(Button.DOWN), Press(Button.A)], auto_advance_text=True)
    assert "then chose BUBBLE, but WARTORTLE flinched and did not move, and the turn played out." in r.feedback
    assert r.details["not_used"] == [{"press": 2, "auto": False, "why": "flinch"}]


@pytest.mark.rom
def test_rom_under_encore_a_move_not_used_is_said_too(bridge):
    a = _adapter(bridge, ENCORE)
    _inject(bridge, a, 0, 8, 0)
    r = a.act([Choose("FIGHT")], auto_advance_text=True)
    assert "WARTORTLE flinched!" in r.seen_text
    assert r.feedback.startswith("Chose FIGHT: WARTORTLE is under Encore, so FIGHT chose BUBBLE at once, with no "
                                 "move list, but WARTORTLE flinched and did not move, and the turn played out.")
