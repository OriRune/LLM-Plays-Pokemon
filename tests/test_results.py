"""WP2.14: battle and menu results that say what happened.

Each case comes from a real run where the model was misled (turn numbers of the Nov 29, 2026 run
in the comments). The ROM tests play states through ``Gen3Adapter.act`` and check the exact line
produced; each was compared with the frame when it was written. The states in
``tests/fixtures/results/`` are from that run's checkpoints (see the README there). The mode
reader's readings of the new screens are recorded in ``moments.json`` (regenerate with
``UPDATE_RESULTS_FIXTURES=1``) and replayed without the ROM.
"""
from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkTo
from harness.gen3 import actions as act
from harness.gen3.actions import TextLog, View, decide
from harness.gen3.mode import ModeState, read_mode
from harness.gen3.profiles import FIRERED_US_V10 as PROFILE

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "fixtures" / "results"
MOMENTS = RESULTS / "moments.json"
STATES = ROOT.parent / "states" / "firered"
A, B, UP, DOWN, LEFT, RIGHT = Button.A, Button.B, Button.UP, Button.DOWN, Button.LEFT, Button.RIGHT


# --- without the ROM ---------------------------------------------------------------------

def box(text, detail="dialog", mode="other", idle=True):
    return ModeState(mode, detail, idle, "advance_text" if idle else None, text, not idle)


def test_a_box_that_scrolls_is_one_box():
    # T245: "Thank you for waiting. We've restored your POKéMON to" then "We've restored your
    # POKéMON to full health." were two texts; the box scrolled one line (0xFA).
    log = TextLog(box("Okay, I'll take your POKéMON for a\nfew seconds."))
    for text in ("T", "Thank you for waiting.", "Thank you for waiting.\nWe've restored your POKéMON to",
                 "We've restored your POKéMON to", "We've restored your POKéMON to\nfull",
                 "We've restored your POKéMON to\nfull health.", "W", "We hope to see you again!"):
        log.see(box(text, idle=False))
    assert log.boxes == 2
    seen = log.finish(ModeState("overworld", "free", True, "movement", None))
    assert seen == ("Thank you for waiting.\nWe've restored your POKéMON to\nfull health.",
                    "We hope to see you again!")


def test_a_scroll_of_the_box_on_screen_gives_only_what_is_new():
    log = TextLog(box("Thank you for waiting.\nWe've restored your POKéMON to"))
    log.see(box("We've restored your POKéMON to", idle=False))
    log.see(box("We've restored your POKéMON to\nfull health."))
    # The act ends on the scrolled box: nothing new went out of sight, so nothing is listed.
    assert log.finish(box("We've restored your POKéMON to\nfull health.")) == ()
    log = TextLog(box("Thank you for waiting.\nWe've restored your POKéMON to"))
    for text in ("We've restored your POKéMON to", "We've restored your POKéMON to\nfull health.",
                 "We hope to see you again!"):
        log.see(box(text))
    # From the last line already read, so that the new line reads on from it.
    assert log.finish(box("We hope to see you again!")) == ("We've restored your POKéMON to\nfull health.",)


def test_a_scroll_on_screen_at_the_end_lists_the_lines_gone_out_of_sight():
    log = TextLog(None)
    for text in ("Hey! You have POKéMON!\nCome on!", "Come on!", "Come on!\nLet's battle 'em!"):
        log.see(box(text))
    assert log.finish(box("Come on!\nLet's battle 'em!")) == ("Hey! You have POKéMON!",)


def test_a_new_page_is_a_new_box():
    log = TextLog(None)
    for text in ("Wild WEEDLE appeared!", "Go! CHARMANDER!"):
        log.see(box(text, detail="battle_message", mode="battle"))
    assert log.boxes == 2
    assert log.finish(ModeState("battle", "battle_action_menu", True, "menu", "x")) == \
        ("Wild WEEDLE appeared!", "Go! CHARMANDER!")


def test_quantity_and_pp_lines():
    assert act._quantity("POTION? Certainly.\nQuantity: x06, ¥1800\nUP and DOWN ...") == "6 (¥1800)"
    assert act._quantity("Toss out how many\nQuantity: x003\n...") == "3"
    assert act._quantity("> SCRATCH") is None
    assert act._cursor_pp("  SCRATCH    GROWL\n> EMBER      METAL CLAW\nPP 0/25\nTYPE/FIRE") == 0
    assert act._cursor_pp("> SCRATCH    GROWL\nPP 34/35") == 34
    assert act._cursor_pp("What will X do?") is None


def _view(mode, detail, text=None):
    return View(ModeState(mode, detail, True, "menu", text), (1, 0), (5, 5), "up")


def test_b_out_of_the_bag_submenu_goes_on():
    # T1797 "B LEFT x3 A" ran only B: backing out of the item submenu stopped the act.
    for mode, bag in (("other", "bag"), ("battle", "battle_bag")):
        before = _view(mode, "bag_submenu", "POTION is selected.\n> USE\n  CANCEL")
        after = _view(mode, bag, "Bag pocket: ITEMS >\n> POTION x5")
        assert decide(before, after, B, printed=False, changed=True) == (None, 12)
        assert decide(before, after, A, printed=False, changed=True) == (act.DIALOG_CHANGED, 10)
    yes_no = _view("other", "yes_no", "Is that okay?\n> YES\n  NO")
    assert decide(yes_no, _view("other", "shop_list", "> POTION"), B, printed=False, changed=True)[0] \
        == act.DIALOG_CHANGED


def test_battle_dialog_words():
    from harness.gen3.facts import mode_words
    assert mode_words(box("It won't have any effect.", mode="battle")) == "in a battle, a message is on screen"
    assert mode_words(box("Hi!")) == "a dialog box is open"


def summary(m):
    return (m.mode, m.detail, m.idle, m.waiting_for, m.text, m.text_printing)


class RecordingBridge:
    """Wraps a bridge and records every range read (as in tests/test_mode.py)."""

    def __init__(self, bridge):
        self.bridge = bridge
        self.reads: dict[int, bytes] = {}

    def read_range(self, address, length):
        data = self.bridge.read_range(address, length)
        if length and len(self.reads.get(address, b"")) < length:
            self.reads[address] = data
        return data

    def read8(self, address):
        return self.read_range(address, 1)[0]

    def read16(self, address):
        return int.from_bytes(self.read_range(address, 2), "little")

    def read32(self, address):
        return int.from_bytes(self.read_range(address, 4), "little")


class ReplayBridge(RecordingBridge):
    """Serves reads from a recording; a read outside it is an error, not a zero."""

    def __init__(self, reads: dict[int, bytes]):
        self.reads = reads

    def read_range(self, address, length):
        if length == 0:
            return b""
        for start, data in self.reads.items():
            if start <= address and address + length <= start + len(data):
                return data[address - start:address - start + length]
        raise AssertionError(f"read of {length} bytes at {address:#010x} is not in the recording")


def _moments():
    if not MOMENTS.is_file():
        return {}
    return json.loads(MOMENTS.read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", sorted(_moments()))
def test_replay_moment(name):
    moment = _moments()[name]
    reads = {int(k, 16): bytes.fromhex(v) for k, v in moment["reads"].items()}
    m = read_mode(ReplayBridge(reads), PROFILE)
    assert list(summary(m)) == moment["expect"]
    assert m.debug.get("battle_type") == moment.get("battle_type")


# --- the real game --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def adapter_at(bridge, path):
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.scenarios import find_scenario
    adapter = Gen3Adapter(bridge)
    adapter.start(dataclasses.replace(find_scenario("S5"), state_path=Path(path)), 0)
    return adapter


def run(adapter, *items, auto=True):
    presses = [i if isinstance(i, WalkTo) else Press(*i) if isinstance(i, tuple) else Press(i) for i in items]
    return adapter.act(presses, auto_advance_text=auto)


def mode_now(adapter):
    return adapter.executor.facts()[0].mode_state


@pytest.mark.rom
def test_no_pp_and_the_move_chosen(bridge):
    # T1320-T1342: "There's no PP left for this move!" was only in the text; the model thought the
    # cursor was stuck. Charmeleon has Scratch 0/35 and Ember 0/25 here.
    adapter = adapter_at(bridge, RESULTS / "forest_no_pp_battle.state")
    assert mode_now(adapter).text.endswith("FIGHT opens the move list with the cursor on SCRATCH")
    r = run(adapter, A, DOWN, A)
    assert r.feedback == ("Pressed A, DOWN, A: the move list opened, cursor on SCRATCH, then cursor is now on "
                          "EMBER, then EMBER has no PP left, so no move was used. The text was advanced for "
                          "you (1 box), and now the move list is open.")
    assert r.seen_text == ("There's no PP left for\nthis move!",)
    r = run(adapter, UP, A, auto=False)
    assert r.feedback == ("Pressed UP, A: cursor is now on SCRATCH, then SCRATCH has no PP left, so no move "
                          "was used.")
    run(adapter, A)
    # T267-T273: the move list opens where its cursor was left in this battle.
    r = run(adapter, RIGHT, A)
    assert r.feedback.startswith("Pressed RIGHT, A: cursor is now on GROWL, then chose GROWL and the turn "
                                 "played out.")
    assert mode_now(adapter).text.endswith("FIGHT opens the move list with the cursor on GROWL")
    r = run(adapter, A, DOWN, B)        # B keeps the cursor where it was moved to
    assert mode_now(adapter).text.endswith("FIGHT opens the move list with the cursor on METAL CLAW")
    r = run(adapter, A)
    assert r.feedback == "Pressed A: the move list opened, cursor on METAL CLAW."


@pytest.mark.rom
def test_mart_quantity_box(bridge):
    # T858-T872: "RIGHT x2, A" gave "the screen changed, then nothing changed". Money 2380: at
    # most 7 Potions at 300.
    adapter = adapter_at(bridge, RESULTS / "mart_quantity.state")
    m = mode_now(adapter)
    assert m.text == ("POTION? Certainly.\nHow many would you like?\nQuantity: x01, ¥300\n"
                      "UP and DOWN change the amount by 1, RIGHT and LEFT by 10 (from 1 to 7). A chooses it, B cancels.")
    assert run(adapter, UP).feedback == "Pressed UP: the amount is now 2 (¥600)."
    assert run(adapter, RIGHT).feedback == "Pressed RIGHT: the amount is now 7 (¥2100)."   # up to the most
    assert run(adapter, UP).feedback == "Pressed UP: the amount is now 1 (¥300)."          # round to 1
    assert run(adapter, DOWN).feedback == "Pressed DOWN: the amount is now 7 (¥2100)."     # round to the most
    assert run(adapter, LEFT).feedback == "Pressed LEFT: the amount is now 1 (¥300)."      # down to 1
    r = run(adapter, (RIGHT, 2), A)
    assert r.feedback == ("Pressed RIGHT x2, A: the amount is now 7 (¥2100), then nothing changed, then a yes/no "
                          "question appeared.")
    assert mode_now(adapter).text == "POTION, and you want 7.\nThat will be ¥2100. Okay?\n> YES\n  NO"


@pytest.mark.rom
def test_bag_submenu_back_out_and_pockets(bridge):
    # T1797 "B LEFT x3 A" ran only B. The facts group the bag by pocket.
    adapter = adapter_at(bridge, RESULTS / "forest_no_pp_battle.state")
    assert "Bag: ITEMS: Potion x5, Antidote x1; KEY ITEMS: Teachy TV x1; POKé BALLS: Poké Ball x11" \
        in adapter.observe().facts_text
    run(adapter, RIGHT, A)
    assert mode_now(adapter).text == ("Bag pocket: < KEY ITEMS >\nLEFT and RIGHT change the pocket.\n> TEACHY TV\n  CANCEL\n"
                                      "TEACHY TV: A television set that is tuned to a program with useful tips for "
                                      "novice TRAINERS.")
    run(adapter, A)
    r = run(adapter, B, LEFT, A)
    assert r.stop_event is None
    assert r.feedback == ("Pressed B, LEFT, A: went back to the bag, cursor on TEACHY TV, then the pocket changed "
                          "to ITEMS, cursor on POTION x5, then an item submenu opened.")


@pytest.mark.rom
def test_wont_have_any_effect(bridge):
    # T1822: a Potion on a Pokémon at full HP; the message was not read and the mode said the
    # Pokémon menu. In battle, then in the field.
    adapter = adapter_at(bridge, RESULTS / "forest_full_hp_battle.state")
    run(adapter, RIGHT, A)
    run(adapter, LEFT, A)
    run(adapter, A)
    r = run(adapter, A, auto=False)
    # WP7.39: the bag still holds as many Potions, so the line says it was not used
    assert r.feedback == "Pressed A: a message appeared. Potion was not used: it is still in your bag (x5)."
    o = adapter.observe()
    assert o.dialog_text == "It won't have any effect." and "Mode: in a battle, a message is on screen" in o.facts_text
    r = run(adapter, A)
    assert r.feedback == "Pressed A: the bag opened, cursor on POTION x5."
    adapter = adapter_at(bridge, RESULTS / "forest_full_hp_field.state")
    run(adapter, Button.START)
    run(adapter, UP, A)
    assert run(adapter, LEFT, A).feedback == ("Pressed LEFT, A: the pocket changed to ITEMS, cursor on POTION x5, "
                                              "then an item submenu opened.")
    r = run(adapter, A)
    assert r.feedback == "Pressed A: answered USE."
    r = run(adapter, A)
    assert r.feedback == ("Pressed A: a message appeared. The text was advanced for you (1 box), and now the bag "
                          "is open. Potion was not used: it is still in your bag (x5).")    # WP7.39
    assert r.seen_text == ("It won't have any effect.",)


@pytest.mark.rom
def test_old_mans_demonstration(bridge):
    # T728-T729: the scene ran into the settle cap; then "the battle ended: the Pokémon was caught",
    # and the model wrote that it had a second Pokémon.
    adapter = adapter_at(bridge, RESULTS / "viridian_before_old_man.state")
    r = run(adapter, WalkTo(36, 10))
    # 37 since WP7.20: the plain way (27) went through (34,11), where a man not yet loaded stands
    assert r.feedback == ("Walked 10 of 37 steps toward (36,10), then a dialog opened. The text was advanced for "
                          "you (16 boxes); along the way the old man's catching demonstration played out (his "
                          "battle, not yours: your party did not change), and you can move again. Bag gained "
                          "Teachy TV x1.")
    assert not r.settle_capped and r.reflect is None
    assert "Gotcha!\nWEEDLE was caught!" in r.seen_text
    adapter = adapter_at(bridge, RESULTS / "viridian_before_old_man.state")
    run(adapter, WalkTo(36, 10), auto=False)
    run(adapter, (A, 7), auto=False)
    r = run(adapter, A, auto=False)
    assert r.feedback == ("Pressed A: advanced the text, then the old man's catching demonstration played out "
                          "(his battle, not yours: your party did not change).")
    assert r.seen_text == ("Wild WEEDLE appeared!", "The old man used\nPOKé BALL!", "Gotcha!\nWEEDLE was caught!")
    assert not r.settle_capped and len(adapter.observe().facts["party"]) == 1


def test_demonstration_words():
    from types import SimpleNamespace as NS

    def facts(mode, flags, outcome=None):
        ms = ModeState(mode, "battle_message", True, "advance_text", None)
        ms.debug["battle_type"] = flags
        return NS(mode_state=ms, mode=mode, battle=None, snapshot=NS(last_battle_outcome=outcome))
    assert act._battle_start_words(facts("battle", 0x204)) == \
        "the old man's catching demonstration started: he battles and you only watch"
    assert act._battle_end_words(facts("battle", 0x204), facts("overworld", 0x204, "caught")) == \
        "the old man's catching demonstration ended, the old man caught the Pokémon (his battle, not yours: " \
        "your party did not change)"
    assert act._battle_end_words(facts("battle", 0x4), facts("overworld", 0x204, "caught")) == \
        "the battle ended: the Pokémon was caught"


def test_battle_watch_ignores_a_demonstration():
    from types import SimpleNamespace as NS
    from harness.gen3.battles import BattleWatch
    ms = ModeState("battle", "battle_message", True, "advance_text", None)
    ms.debug["battle_type"] = 0x204
    watch = BattleWatch()
    weedle = NS(absent=False, species_id=13)
    watch.see(NS(mode="battle", mode_state=ms, party=(), battle=NS(is_trainer=False, opponents=(weedle,))))
    end = ModeState("overworld", "free", True, "movement", None)
    watch.see(NS(mode="overworld", mode_state=end, party=(), snapshot=NS(last_battle_outcome="caught")))
    assert watch.take() is None and watch.fought == set()


@pytest.mark.rom
def test_trainer_who_sees_the_player(bridge):
    # T1174, T1185: "a screen the harness cannot read opened", then "A cutscene is playing".
    adapter = adapter_at(bridge, ROOT / "fixtures" / "people" / "near_bug_catcher.state")
    r = run(adapter, UP, auto=False)
    assert r.feedback == "Moved 1 step up, then a trainer saw you and walked over to you, then a dialog opened."
    assert adapter.observe().dialog_text == "Hey! You have POKéMON!\nCome on!"
    adapter = adapter_at(bridge, ROOT / "fixtures" / "people" / "near_bug_catcher.state")
    r = run(adapter, UP)
    assert r.feedback == ("Moved 1 step up, then a trainer saw you and walked over to you, then a dialog opened with "
                          "BUG CATCHER RICK (bug catcher) at (43,45). The text was "
                          "advanced for you (4 boxes); along the way a battle started (trainer's Weedle Lv 6), and "
                          "now the battle menu is open.")
    assert r.seen_text[0] == "Hey! You have POKéMON!\nCome on!\nLet's battle 'em!"


@pytest.mark.rom
def test_nurse_text_is_three_boxes(bridge):
    # T245: the nurse's scrolled box was listed twice and the count said 2 for 4 texts.
    adapter = adapter_at(bridge, STATES / "s5_viridian_pokedex.state")
    run(adapter, (UP, 2))
    r = run(adapter, (UP, 4), A)
    assert mode_now(adapter).detail == "multichoice"
    r = run(adapter, A)
    assert r.feedback == ("Pressed A: answered YES. The text was advanced for you (3 boxes), and you can move "
                          "again.")
    assert r.seen_text == ("Okay, I'll take your POKéMON for a\nfew seconds.",
                           "Thank you for waiting.\nWe've restored your POKéMON to\nfull health.",
                           "We hope to see you again!")


@pytest.mark.rom
def test_evolution(bridge):
    # T1541-T1543: the settle hit the cap, no evolution text anywhere, names mixed.
    adapter = adapter_at(bridge, RESULTS / "forest_before_evolution.state")
    r = run(adapter, RIGHT, DOWN, A)
    assert not r.settle_capped
    assert r.seen_text[-2:] == ("What?\nCHARMANDER is evolving!", "Congratulations! Your CHARMANDER\nevolved into CHARMELEON!")
    assert r.feedback == ("Pressed RIGHT, DOWN, A: cursor is now on METAL CLAW, then chose METAL CLAW and battle "
                          "text appeared. The text was advanced for you (8 boxes); along the way the battle ended: "
                          "you won, then an evolution started, and you can move again. Your Charmander HP 26→28/43, "
                          "foe Caterpie HP 100%→0% (fainted). Charmander evolved into Charmeleon. Charmeleon grew "
                          "to Lv 16.")
    adapter = adapter_at(bridge, RESULTS / "forest_before_evolution.state")
    run(adapter, RIGHT, DOWN, A, auto=False)
    for _ in range(4):
        run(adapter, A, auto=False)
    r = run(adapter, A, auto=False)
    assert r.feedback == ("Pressed A: the battle ended: you won, then an evolution started. "
                          "Charmander evolved into Charmeleon.")
    o = adapter.observe()
    assert o.dialog_text == "Congratulations! Your CHARMANDER\nevolved into CHARMELEON!"
    assert "Mode: a Pokémon is evolving" in o.facts_text


# --- recording the readings (run on purpose with UPDATE_RESULTS_FIXTURES=1) ------------------

@pytest.mark.rom
@pytest.mark.skipif(not os.environ.get("UPDATE_RESULTS_FIXTURES"), reason="set UPDATE_RESULTS_FIXTURES=1 to regenerate")
def test_capture(bridge):
    moments = {}

    def capture(name):
        rec = RecordingBridge(bridge)
        m = read_mode(rec, PROFILE)
        moments[name] = {"expect": list(summary(m)), "battle_type": m.debug.get("battle_type"),
                         "reads": {"%08x" % k: v.hex() for k, v in sorted(rec.reads.items())}}

    def until(adapter, test, cap=4000):
        for _ in range(cap):
            if test(read_mode(bridge, PROFILE)):
                return
            bridge.set_keys([])
            bridge.step(1)
        raise AssertionError("not reached")

    adapter = adapter_at(bridge, RESULTS / "forest_no_pp_battle.state")
    capture("action_menu_fight_cursor")
    adapter = adapter_at(bridge, RESULTS / "mart_quantity.state")
    capture("mart_quantity_controls")
    adapter = adapter_at(bridge, RESULTS / "forest_full_hp_battle.state")
    run(adapter, RIGHT, A)
    capture("battle_bag_pockets")
    run(adapter, LEFT, A)
    run(adapter, A)
    run(adapter, A, auto=False)
    capture("battle_wont_have_any_effect")
    adapter = adapter_at(bridge, ROOT / "fixtures" / "people" / "near_bug_catcher.state")
    bridge.set_keys([UP])
    bridge.step(1)
    bridge.set_keys([])
    until(adapter, lambda m: m.detail == "trainer_approach")
    capture("trainer_approach")
    adapter = adapter_at(bridge, RESULTS / "viridian_before_old_man.state")
    run(adapter, WalkTo(36, 10), auto=False)
    run(adapter, (A, 8), auto=False)
    adapter = adapter_at(bridge, RESULTS / "viridian_before_old_man.state")
    run(adapter, WalkTo(36, 10), auto=False)
    run(adapter, (A, 7), auto=False)
    bridge.set_keys([A])
    bridge.step(12)
    bridge.set_keys([])
    until(adapter, lambda m: m.mode == "battle" and m.detail == "battle_message" and m.text)
    capture("old_man_battle_message")
    adapter = adapter_at(bridge, RESULTS / "forest_before_evolution.state")
    run(adapter, RIGHT, DOWN, A, auto=False)
    for _ in range(5):
        run(adapter, A, auto=False)
    capture("evolution_congratulations")
    MOMENTS.write_text(json.dumps(moments, indent=0, sort_keys=True) + "\n", encoding="utf-8")


def test_a_badge_received_is_told():
    """Dec 8, 2026: gym wins told money and TMs but never the badge (Codex continuation audit, sol T508, T956)."""
    from types import SimpleNamespace
    from harness.gen3 import actions

    class F:
        def __init__(self, badges):
            self.data, self.party, self.battle = {}, (), None
            self.snapshot = SimpleNamespace(money=100, badges=badges, bag={})

        def __getattr__(self, name):
            return None

    before, after = (True,) + (False,) * 7, (True, True) + (False,) * 6
    assert actions._changes([], F(before), F(after)) == ["You received the Cascade Badge."]
    assert actions._changes([], F(after), F(after)) == []
