"""WP2.24: two faults of local Qwen 4 35B in bench M2 (Dec 7, 2026; ``runs/bench/20261207-021556_*`` seed 3,
``runs/bench/20261207-004036_*`` seed 1).

A. The Pewter City Pokémon Center woman asks "What's your profile?" (YES / NO / INFO); after YES the game
   opens the Easy Chat screen (``CB2_EasyChatScreen``, src/easy_chat_2.c), which read as "a screen the
   harness cannot read": the model guessed buttons on T4964 to T4972 (seed 3) and T5059 to T5061 (seed 1).
   Now ``mode._easy_chat`` reads it (details ``easy_chat`` and ``easy_chat_yes_no``): the phrase with the
   cursor, the footer DEL. ALL / CANCEL / OK, the groups of words (or the letters) with the box MODE /
   DELETE / CANCEL, the words of a group, the three yes/no questions, the instructions the screen shows and
   what the keys do; and ``actions._easy_chat_event`` says what a press did (a word put in place or emptied,
   the lists opened or left, a question asked or answered, the screen closed with the profile kept or not).
   Under ``menu_choice`` the phrase with its footer and the questions can be chosen from by name.
B. 6 of the 7 skipped turns in those trials were a reply whose ``actions`` held ``{"recall": [...]}``. Such an
   item is now moved to the reply's ``recall`` when other actions are left (``reply`` rule 11b,
   ``ParsedReply.recall_moved``); a reply with nothing else is refused as ``recall_only`` since WP8.56.

Fixtures: ``tests/fixtures/wp224/recall_replies.json`` (the logged reply texts of those six turns, both calls
of each) and ``qwen4_m2_turn4963.state`` (seed 3's turn-4950 checkpoint with turns 4951 to 4963 replayed
through ``act`` on this code, every feedback the same as logged: the profile question waiting).
"""
from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround
from harness.core.reply import InvalidReply, MAX_RECALL, action_from_json, parse_reply, reply_problem

FIX = Path(__file__).resolve().parent / "fixtures" / "wp224"
SWITCHES = dict(knowledge=True, commentary=True, side_goals=True, place_notes=True, pathfinder=True,
                menu_choice=True, rescue=True)
"""The reply switches of the M2 trials' config."""


# --- B. a recall sent as an action ------------------------------------------------------------

def _logged() -> list[dict]:
    return json.loads((FIX / "recall_replies.json").read_text(encoding="utf-8"))


def test_logged_recall_with_another_action_is_played():
    calls = [c for c in _logged() if c["turn"] == 4975]
    assert len(calls) == 2           # the reply and its retry, both refused then
    for call in calls:
        parsed = parse_reply(call["reply"], **SWITCHES)
        assert [(p.button.value, p.count) for p in parsed.presses] == [("UP", 3)]
        assert parsed.recall == ("mt_moon_cerulean_exit", "mt_moon_no_cerulean_exit_confirmed", "cerulean_path_plan",
                                 "route_4_east_blocked_final")
        assert parsed.recall_moved == (1,)
        assert not parsed.rescued


def test_logged_recall_alone_is_refused_as_recall_only():
    """Until WP8.56 these were refused as ``missing_field``; now as ``recall_only`` with the names, so the
    loop answers the retry with the entries (reply rule 11c)."""
    alone = [c for c in _logged() if c["turn"] != 4975]
    assert {c["turn"] for c in alone} == {4887, 4907, 4859, 4872, 4861}
    for call in alone:
        with pytest.raises(InvalidReply) as error:
            parse_reply(call["reply"], **SWITCHES)
        assert error.value.reason == "recall_only"
        assert error.value.names and len(error.value.names) <= MAX_RECALL


def _reply(actions, **top) -> str:
    return json.dumps({"reasoning": "r", "actions": actions, **top})


def test_recall_items_merge_with_the_replys_own_recall():
    parsed = parse_reply(_reply([{"button": "A"}, {"recall": "b"}, {"recall": ["c", "A"]}], recall=["a"]),
                         knowledge=True)
    assert parsed.recall == ("a", "b", "c")          # repeats dropped as rule 11 does, case ignored
    assert parsed.recall_moved == (2, 3)
    assert [p.button.value for p in parsed.presses] == ["A"]


def test_recall_items_keep_the_item_numbers():
    parsed = parse_reply(_reply([{"recall": ["a"]}, {"walk_to": [1, 2], "button": "A"}]), knowledge=True,
                         pathfinder=True)
    assert parsed.split_items == (2,)                 # numbered as sent
    with pytest.raises(InvalidReply) as error:
        parse_reply(_reply([{"recall": ["a"]}, {"butto": "A"}]), knowledge=True)
    assert error.value.message.startswith("action 2 ")


def test_recall_items_only_with_the_knowledge_base():
    with pytest.raises(InvalidReply) as error:
        parse_reply(_reply([{"recall": ["a"]}, {"button": "A"}]))
    assert error.value.reason == "missing_field"


def test_recall_items_follow_the_recall_rules():
    names = [f"n{i}" for i in range(MAX_RECALL)]
    parsed = parse_reply(_reply([{"recall": ["extra"]}, {"button": "A"}], recall=names), knowledge=True)
    assert parsed.recall == tuple(names)              # WP8.56: cut to the first MAX_RECALL, not refused
    with pytest.raises(InvalidReply) as error:          # a top-level recall that is not a list: as before
        parse_reply(_reply([{"recall": ["a"]}, {"button": "A"}], recall="x"), knowledge=True)
    assert error.value.reason == "missing_field"
    for odd in ({"recall": {"a": 1}}, {"recall": ["a"], "button": "A"}):   # not a recall item: as before
        with pytest.raises(InvalidReply):
            parse_reply(_reply([odd, {"button": "A"}]), knowledge=True)
    parsed = parse_reply(_reply([{"button": "A"}]), knowledge=True)
    assert parsed.recall_moved == () and parsed.recall == ()


# --- A. the Easy Chat screen, on the real game ----------------------------------------------------

PROFILE = 0x2CA0      # SaveBlock1.easyChatProfile (include/global.h), the four words the profile keeps
START_WORDS = (0x0A29, 0x1020, 0x020E, 0x0A33)    # I AM, A, POKéMON, FRIEND (the game's default profile)


def _adapter(rom_path, menu_choice: bool):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=menu_choice, choice_types=False)
    adapter.resume(FIX / "qwen4_m2_turn4963.state")
    adapter.observe()
    return adapter


def _act(adapter, *actions):
    actions = [{"count": 1} | x if "button" in x else x for x in actions]
    return adapter.act([action_from_json(x, "actions") for x in actions], auto_advance_text=True,
                       walk_around=WalkAround(2.0, 4))


def _mode(adapter, menu: bool = False):
    from harness.gen3.mode import read_mode
    return read_mode(adapter.bridge, adapter.profile, menu=menu)


def _profile(adapter) -> tuple[int, ...]:
    b = adapter.bridge
    return struct.unpack("<4H", b.read_range(b.read32(adapter.profile.symbol("gSaveBlock1Ptr")) + PROFILE, 8))


@pytest.mark.rom
def test_rom_profile_screen_read_and_left_unchanged_by_buttons(rom_path):
    a = _adapter(rom_path, menu_choice=False)
    r = _act(a, {"button": "A"})
    # before: "Answered YES. The text was advanced for you (1 box), and now a screen the harness cannot read is open."
    assert r.feedback == ("Pressed A: answered YES. The text was advanced for you (1 box), and now the screen for "
                          "choosing words is open.")
    ms = _mode(a)
    assert (ms.detail, ms.idle) == ("easy_chat", True)
    assert ms.text.split("\n")[:5] == [
        "PROFILE (a profile made of words chosen from lists):",
        "> I AM        A",
        "  POKéMON     FRIEND",
        "  DEL. ALL    CANCEL    OK",
        "Combine four words or phrases and make your profile."]
    assert 'B, or A on CANCEL, asks "Quit editing?": YES there closes this screen and leaves your profile unchanged.' \
        in ms.text
    assert a.observe().facts_text.count("a screen for making a phrase from words chosen from lists is open") == 1

    r = _act(a, {"button": "A"})
    assert r.feedback == "Pressed A: chose I AM: the lists of words opened to replace word 1, cursor on POKéMON."
    assert _mode(a).text.split("\n")[1:4] == ["Groups of words:", "> POKéMON      TRAINER    MODE",
                                              "  STATUS       BATTLE     DELETE"]
    r = _act(a, {"button": "DOWN"}, {"button": "RIGHT"}, {"button": "A"})
    assert r.feedback == ("Pressed DOWN, RIGHT, A: cursor is now on BATTLE, then chose BATTLE: its list of words "
                          "opened, cursor on ACCEPT.")
    assert _mode(a).text.split("\n")[1:3] == ["Words in BATTLE (63):", "> ACCEPT       AIM"]
    r = _act(a, {"button": "DOWN"}, {"button": "A"})
    assert r.feedback.endswith('then chose "ATTACK" for word 1: the profile on screen now reads "ATTACK A POKéMON '
                               'FRIEND" (kept only after OK, then YES).')
    assert 'Not kept yet: your profile stays "I AM A POKéMON FRIEND" unless you choose OK, then YES.' in _mode(a).text
    r = _act(a, {"button": "B"})
    assert r.feedback == 'Pressed B: the question "Quit editing?" appeared, cursor on NO.'
    ms = _mode(a)
    assert ms.detail == "easy_chat_yes_no"
    assert ms.text.split("\n")[:4] == ['PROFILE: "ATTACK A POKéMON FRIEND"', "Quit editing?", "  YES", "> NO"]
    r = _act(a, {"button": "UP"}, {"button": "A"})
    assert r.feedback.startswith("Pressed UP, A: cursor is now on YES, then answered YES: the PROFILE screen closed "
                                 "and your profile was not changed, then a message appeared.")
    assert r.seen_text[0] == "Oh, you've decided not to?\nYou're fickle, aren't you?"
    assert _profile(a) == START_WORDS


@pytest.mark.rom
def test_rom_profile_kept_by_choose(rom_path):
    a = _adapter(rom_path, menu_choice=True)
    _act(a, {"choose": "YES"})
    ms = _mode(a, menu=True)
    assert [c.label for c in ms.menu.choices] == ["I AM", "A", "POKéMON", "FRIEND", "DEL. ALL", "CANCEL", "OK"]
    r = _act(a, {"choose": "CANCEL"})
    assert r.feedback == 'Chose CANCEL: the question "Quit editing?" appeared.'
    r = _act(a, {"choose": "NO"})
    assert r.feedback == "Answered NO: back to the profile."
    r = _act(a, {"choose": "A"})           # the second word
    assert r.feedback == "Chose A: the lists of words opened to replace word 2."
    _act(a, {"button": "DOWN"}, {"button": "RIGHT"}, {"button": "A"}, {"button": "A"})    # BATTLE, ACCEPT
    assert _mode(a).text.split("\n")[1] == "  I AM      > ACCEPT"
    r = _act(a, {"choose": "OK"})
    assert r.feedback == 'Chose OK: the question "Your profile is as shown. Okay?" appeared.'
    r = _act(a, {"choose": "YES"})
    assert r.feedback.startswith('Answered YES: the PROFILE screen closed and your profile is now "I AM ACCEPT '
                                 'POKéMON FRIEND", then a message appeared.')
    assert _profile(a)[0::2] == START_WORDS[0::2] and _profile(a)[1] != START_WORDS[1]


@pytest.mark.rom
def test_rom_an_empty_profile_says_ok_asks_to_quit_under_menu_choice(rom_path):
    """WP7.75 (fix list 10): after DEL. ALL the menu's note still said "OK asks whether to keep the profile as shown",
    while the game asks "Quit editing?" for an empty phrase (Confirm_CreateYesNoMenu, IsEcWordBufferUninitialized);
    the text by buttons said so, the menu_choice note did not."""
    a = _adapter(rom_path, menu_choice=True)
    _act(a, {"choose": "YES"})
    _act(a, {"choose": "DEL. ALL"})
    _act(a, {"choose": "YES"})
    ms = _mode(a, menu=True)
    assert [c.label for c in ms.menu.choices][:4] == ["EMPTY SLOT 1", "EMPTY SLOT 2", "EMPTY SLOT 3", "EMPTY SLOT 4"]
    dialog = a.observe().dialog_text
    assert 'With every word empty, OK asks "Quit editing?" too.' in dialog
    assert "OK asks whether to keep" not in dialog
    r = _act(a, {"choose": "OK"})
    assert r.feedback == 'Chose OK: the question "Quit editing?" appeared.'
