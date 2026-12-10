"""WP2.29: four screens the harness did not read, found by the log audit of Dec 9, 2026.

Each was reproduced through ``act`` from the run's checkpoint before the fix (the replayed turns gave their logged
feedback):

1. RC2, Rare Candy from the bag: "X was elevated to Lv. N." and the two level-up boxes after it (the stats gained,
   then the new totals) were "a screen the harness cannot read" in the party menu (``Task_DisplayLevelUpStatsPg1``,
   ``Pg2``, ``Task_TryLearnNewMoves``), every press settled by the quiet rule, and B pressed while the fanfare played
   did nothing (Codex Terra ``runs/20261209-091820_gpt-6.1-terra_resume_full`` T16062 to T16125, about 25 turns).
2. BP1, the Berry Pouch (``CB2_BerryPouchIdle``) was "callback2 not recognised": "Chose OPEN: answered OPEN.",
   then "the screen changed" (the same run, T16099 to T16131, about 28 turns).
3. HM1, A on an HM's move on the move to forget: "Chose CUT, but nothing changed." while the game wrote "HM moves
   can't be forgotten now." in the box below the moves (the same run, T16375).
4. TR1, the in-game trade scene (``CB2_InGameTrade``) was unknown, settled by the quiet rule in the middle of the
   scene: "the screen changed" eight times, and the Pokémon sent away was told nowhere (Qwen 4 35B
   ``runs/20261209-091820_Qwen4-35B-A3B-UD-Q4_K_M_resume_full`` T9792 to T9801, the Vermilion Farfetch'd trade).

Fixtures in ``tests/fixtures/wp229/`` (adapter sidecars keep only the milestones, the settle and the battle watch),
each the run's checkpoint replayed through ``act`` with the run's settings to the start of the named turn:
``terra_bag_t16062`` (``turn_016050``: Lorelei's room after her battle, the bag open on the ITEMS pocket, 6 Rare
Candies, an Iapapa Berry in the Berry Pouch), ``terra_forget_t16375`` (``turn_016350``: TM22 SOLARBEAM being taught
to Venusaur, "Which move should be forgotten?" with the cursor on CUT), ``qwen_trade_t9792`` (``turn_009750``:
Vermilion City House 2, YES to "Want to trade it for my FARFETCH'D?", the party menu open) and
``terra_lorelei_t16050`` (``turn_016050`` as it is: Lorelei's battle, the action menu).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.core.interfaces import Button, Choose, Press
from harness.gen3 import actions as A
from harness.gen3 import facts as F
from harness.gen3 import mode as M

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "wp229"
BAG = FIX / "terra_bag_t16062.state"
FORGET = FIX / "terra_forget_t16375.state"
TRADE = FIX / "qwen_trade_t9792.state"
LORELEI = FIX / "terra_lorelei_t16050.state"

GAINS = "MAX. HP +3\nATTACK +2\nDEFENSE +2\nSP. ATK +2\nSP. DEF +2\nSPEED +2"
TOTALS = "MAX. HP 237\nATTACK 151\nDEFENSE 172\nSP. ATK 170\nSP. DEF 163\nSPEED 184"   # as the frame shows them
IAPAPA = "IAPAPA BERRY: A hold item that restores HP but may cause confusion when used."


# --- without the ROM ---------------------------------------------------------------------------------

def _ms(mode, detail, *, idle=True, waiting="advance_text", text="x"):
    return M.ModeState(mode, detail, idle, waiting if idle else None, text, False, {}, None)


def test_the_new_details_are_known_and_worded():
    for detail in ("level_up", "berry_pouch", "berry_pouch_submenu", "trade"):
        assert detail in M.DETAILS
        assert detail in F._MODE_WORDS and detail in A._OPEN_WORDS


def test_the_new_screens_are_text_menus_and_questions():
    assert A.kind(_ms("other", "level_up")) == A.TEXT
    assert A.kind(_ms("other", "trade")) == A.TEXT
    assert A.kind(_ms("other", "trade", idle=False)) == A.TEXT          # the scene: TEXT_DETAILS, not a screen
    assert A.kind(_ms("other", "berry_pouch", waiting="menu")) == A.MENU_KIND
    assert A.kind(_ms("other", "berry_pouch_submenu", waiting="menu")) == A.QUESTION
    assert "berry_pouch_submenu" in A.BACK_OUT_QUESTIONS
    # the level-up boxes and the trade's messages are seen text; the pouch's list is not
    assert A.box_text(_ms("other", "level_up", text=GAINS)) == GAINS
    assert A.box_text(_ms("other", "berry_pouch", waiting="menu", text="BERRY POUCH")) is None
    assert A.auto_stop(_ms("other", "level_up", text=GAINS), "idle", True) is None
    assert A.auto_stop(_ms("other", "trade", text="Take good care of CH'DING!"), "idle", True) is None


# --- in the emulator ---------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, path: Path, menu_choice: bool = True):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=menu_choice)
    a.load_checkpoint(path)
    return a


def _act(a, *items, auto=True):
    return a.act(list(items), auto_advance_text=auto)


def _mode(bridge, a):
    return M.read_mode(bridge, a.profile, menu=True)


@pytest.mark.rom
def test_rom_rare_candy_pages_its_level_up_boxes(bridge):
    a = _adapter(bridge, BAG)
    r = _act(a, Choose("RARE CANDY"), Choose("USE"), Choose("VENUSAUR"))      # T16062's reply
    # was: "... (2 boxes), and now a screen the harness cannot read is open. Bag lost Rare Candy x1. ..."
    assert r.feedback == ("Chose RARE CANDY: an item submenu opened, then chose USE: the Pokémon list opened, then "
                          "chose VENUSAUR: a message appeared. The text was advanced for you (4 boxes), and now the bag "
                          "is open. Bag lost Rare Candy x1. Venusaur grew to Lv 77. Venusaur HP 104→107/237.")
    assert list(r.seen_text) == ["RARE CANDY was used on\nVENUSAUR.", "VENUSAUR was elevated to\nLv. 77.",
                                 GAINS + "\nA or B shows the new totals.", TOTALS + "\nA or B closes the box."]
    assert not r.settle_capped and r.details["auto_advance"]["on"].count("level_up") == 2
    assert _mode(bridge, a).detail == "bag"


@pytest.mark.rom
def test_rom_rare_candy_box_by_box_with_buttons(bridge):
    a = _adapter(bridge, BAG, menu_choice=False)
    _act(a, Choose("RARE CANDY"), Choose("USE"))
    _act(a, Press(Button.A), auto=False)                     # VENUSAUR: "RARE CANDY was used on VENUSAUR."
    r = _act(a, Press(Button.A), auto=False)
    assert "Venusaur grew to Lv 77" in r.feedback
    ms = _mode(bridge, a)        # the settle waited for the level-up fanfare: B or A now works (B did nothing, T16063)
    assert (ms.detail, ms.idle, ms.waiting_for, ms.text) == ("dialog", True, "advance_text",
                                                              "VENUSAUR was elevated to\nLv. 77.")
    assert bridge.read16(a.profile.symbol("sFanfareCounter")) == 0
    r = _act(a, Press(Button.B), auto=False)
    assert r.feedback == "Pressed B: advanced the text."
    ms = _mode(bridge, a)
    assert (ms.detail, ms.idle, ms.text) == ("level_up", True, GAINS + "\nA or B shows the new totals.")
    assert "Mode: a level-up box is open" in a.observe().facts_text
    _act(a, Press(Button.A), auto=False)
    ms = _mode(bridge, a)
    assert (ms.detail, ms.idle, ms.text) == ("level_up", True, TOTALS + "\nA or B closes the box.")
    r = _act(a, Press(Button.A), auto=False)
    assert r.feedback.startswith("Pressed A: the bag opened")
    assert not r.settle_capped


@pytest.mark.rom
def test_rom_rare_candy_into_a_move_to_learn(bridge):
    a = _adapter(bridge, BAG)
    r = _act(a, Choose("RARE CANDY"), Choose("USE"), Choose("JIGGLYPUFF"))
    assert r.feedback.endswith("and now a question is waiting. Bag lost Rare Candy x1. Jigglypuff grew to Lv 9. "
                               "Jigglypuff HP 37→40/40.")
    assert list(r.seen_text)[-2:] == ["JIGGLYPUFF wants to learn the\nmove POUND.",
                                      "However, JIGGLYPUFF already\nknows four moves."]
    ms = _mode(bridge, a)
    assert (ms.detail, ms.text) == ("yes_no", "Should a move be deleted and\nreplaced with POUND?\n> YES\n  NO")


@pytest.mark.rom
def test_rom_the_berry_pouch_is_read(bridge):
    a = _adapter(bridge, BAG)
    r = _act(a, Choose("BERRY POUCH"), Choose("OPEN"))
    assert r.feedback == ("Chose BERRY POUCH from the KEY ITEMS pocket: an item submenu opened, then chose OPEN: "
                          "the Berry Pouch opened.")         # was "answered OPEN", then an unknown screen
    ms = _mode(bridge, a)
    assert (ms.mode, ms.detail, ms.idle, ms.waiting_for) == ("other", "berry_pouch", True, "menu")
    assert ms.text == f"BERRY POUCH\n> IAPAPA BERRY x1\n  CLOSE\n{IAPAPA}"
    assert [(c.label, c.info) for c in ms.menu.choices] == [("IAPAPA BERRY", "x1"), ("CLOSE", "")]
    assert ms.menu.choices[1].about == "The BERRY POUCH will be put away."
    assert "Mode: the Berry Pouch is open" in a.observe().facts_text
    r = _act(a, Choose("IAPAPA BERRY"))                  # T16110 sent it from the bag: "not an entry of this menu"
    assert r.feedback == "Chose IAPAPA BERRY: its box opened (USE, GIVE, TOSS, EXIT)."
    ms = _mode(bridge, a)
    assert (ms.detail, ms.text) == ("berry_pouch_submenu", "IAPAPA BERRY is selected.\n> USE\n  GIVE\n  TOSS\n  EXIT")
    r = _act(a, Choose("USE"))
    assert r.feedback == ("Chose USE: a message appeared. The text was advanced for you (1 box), and now the Berry "
                          "Pouch is open.")
    assert list(r.seen_text) == ["OAK: RED!\nThis isn't the time to use that!"]
    _act(a, Choose("IAPAPA BERRY"))
    r = _act(a, Press(Button.B))
    assert r.feedback == "Pressed B: went back to the Berry Pouch, cursor on IAPAPA BERRY x1."
    r = _act(a, Press(Button.B))
    assert r.feedback == "Pressed B: the Berry Pouch closed, back to the bag, cursor on BERRY POUCH."


@pytest.mark.rom
def test_rom_tossing_a_berry(bridge):
    a = _adapter(bridge, BAG)
    _act(a, Choose("BERRY POUCH"), Choose("OPEN"), Choose("IAPAPA BERRY"))
    r = _act(a, Choose("TOSS"))
    assert r.feedback == "Chose TOSS: a yes/no question appeared."
    ms = _mode(bridge, a)
    assert (ms.detail, ms.idle, ms.text) == ("yes_no", True, "Throw away 1 of\nthis item?\n> YES\n  NO")
    r = _act(a, Choose("YES"))
    assert r.feedback == ("Answered YES. The text was advanced for you (1 box), and now the Berry Pouch is open. "
                          "Bag lost Iapapa Berry x1.")
    assert list(r.seen_text) == ["Threw away 1\nIAPAPA BERRY(s)."]
    assert _mode(bridge, a).text == "BERRY POUCH\n> CLOSE\nCLOSE: The BERRY POUCH will be put away."
    r = _act(a, Choose("CLOSE"))
    assert r.feedback == "Chose CLOSE: the Berry Pouch closed, back to the bag."


@pytest.mark.rom
def test_rom_giving_a_berry(bridge):
    a = _adapter(bridge, BAG)
    _act(a, Choose("BERRY POUCH"), Choose("OPEN"), Choose("IAPAPA BERRY"))
    r = _act(a, Choose("GIVE"), Choose("VENUSAUR"))
    assert r.feedback == ("Chose GIVE: the Pokémon list opened, then chose VENUSAUR: a message appeared. The text was "
                          "advanced for you (1 box), and now the Berry Pouch is open. Bag lost Iapapa Berry x1.")
    assert list(r.seen_text) == ["VENUSAUR was given the\nIAPAPA BERRY to hold."]


@pytest.mark.rom
def test_rom_the_berry_pouch_in_battle(bridge):
    a = _adapter(bridge, LORELEI)
    r = _act(a, Choose("BAG"), Choose("BERRY POUCH"), Choose("OPEN"), Choose("IAPAPA BERRY"))
    assert r.feedback.endswith("then chose IAPAPA BERRY: its box opened (USE, TOSS, EXIT).")
    ms = _mode(bridge, a)
    assert (ms.mode, ms.detail, ms.idle) == ("battle", "berry_pouch_submenu", True)
    r = _act(a, Choose("USE"))
    assert list(r.seen_text) == ["OAK: RED!\nThis isn't the time to use that!"]
    assert _mode(bridge, a).detail == "berry_pouch"


@pytest.mark.rom
def test_rom_hm_move_constants_match_the_rom(bridge):
    a = _adapter(bridge, FORGET)
    sig = M._Signals(bridge, a.profile, M._addresses(a.profile))
    assert set(M._hm_moves(sig)) == M.HM_MOVES


@pytest.mark.rom
def test_rom_an_hm_cannot_be_forgotten(bridge):
    a = _adapter(bridge, FORGET)
    ms = _mode(bridge, a)
    assert ms.detail == "forget_move" and ms.debug["cannot_forget"] == "HM moves can't be forgotten now."
    r = _act(a, Choose("CUT"))
    # was: "Chose CUT, but nothing changed."
    assert r.feedback == 'Chose CUT: the game said "HM moves can\'t be forgotten now." and the list stayed open.'
    _act(a, Press(Button.DOWN))
    assert "cannot_forget" not in _mode(bridge, a).debug          # REST is no HM
    _act(a, Press(Button.UP))
    r = _act(a, Press(Button.A))
    assert r.feedback == 'Pressed A: the game said "HM moves can\'t be forgotten now." and the list stayed open.'
    r = _act(a, Choose("LEECH SEED"))
    assert "Venusaur learned Solarbeam, forgetting Leech Seed." in r.feedback


@pytest.mark.rom
def test_rom_the_trade_is_read_and_told(bridge):
    a = _adapter(bridge, TRADE)
    r = _act(a, Choose("SPEAROW"))        # T9792's reply; was "Chose SPEAROW: the screen changed."
    assert r.feedback == ("Chose SPEAROW: the trade started. The text was advanced for you (5 boxes), and you can "
                          "move again. You traded Spearow for CH'DING (Farfetch'd).")
    assert list(r.seen_text) == ["SPEAROW will be\nsent to ELYSSA.", "Bye-bye, SPEAROW!",
                                 "ELYSSA sent over CH'DING.", "Take good care of CH'DING!", "Thank you!"]
    assert not r.settle_capped and not any(how == "quiet" for how, _ in r.details["settles"])
    assert a.observe().mode == "overworld"


@pytest.mark.rom
def test_rom_the_trade_with_buttons(bridge):
    a = _adapter(bridge, TRADE, menu_choice=False)
    _act(a, Press(Button.RIGHT), auto=False)
    r = _act(a, Press(Button.A), auto=False)
    assert r.feedback == "Pressed A: chose SPEAROW: the trade started."
    assert list(r.seen_text) == ["SPEAROW will be\nsent to ELYSSA.", "Bye-bye, SPEAROW!", "ELYSSA sent over CH'DING."]
    assert r.details["settles"][-1][0] == "idle" and not r.settle_capped
    ms = _mode(bridge, a)
    assert (ms.mode, ms.detail, ms.idle, ms.waiting_for, ms.text) == (
        "other", "trade", True, "advance_text", "Take good care of CH'DING!")
    assert "Mode: a trade is under way" in a.observe().facts_text
    r = _act(a, Press(Button.A), auto=False)
    assert r.feedback == "Pressed A: advanced the text. You traded Spearow for CH'DING (Farfetch'd)."
