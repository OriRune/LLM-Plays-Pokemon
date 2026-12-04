"""WP7.41: what the Dec 3, 2026 skills bench found (hosted Qwen3.8 Flash, Gemma 4 26B, Claude Haiku 5.5
on the Mt. Moon saves H1 to H4).

1. A status cure used from the field bag ("Chose WARTORTLE: the screen changed", then ``unknown``) was
   a fault of the code those runs used (99d5b51, before WP2.20's item scene); on today's code the scene
   is read and the result now also says, from the party's status field, "Wartortle's paralysis was
   cured." (``actions._status_sentences``).
2. A switch's result named no HP for the Pokémon sent out, which took a hit in the same turn
   (``actions._switched_hp``): "Your Magikarp HP 17→10/17."
3. SHIFT on the Pokémon already in battle: the result quotes the game's message, 'The game said:
   "WARTORTLE is already in battle!"' (``actions._menu_message_sentence``).
4. A choose may name a bag pocket ("POKé BALLS", "key items pocket"): the bag changes to it, "The
   pocket changed to POKé BALLS." (``actions.pocket_named``); "POKé BALL" stays the item.
5. A ball that did not hold: "The wild Zubat broke free." (``actions._ball_sentence``).
6. A thinking call whose thinking passed the cap unseen (a hosted stream sends no count until the end)
   and left the reply a few tokens is retried with thinking off (``loop._thinking_ran_long``).

Every text below was compared with the frame on screen (set ``WP741_FRAMES=DIR`` to save the frames).
Saves: ``states/bench/h1_parlyz_heal.state`` (Wartortle paralysed, Parlyz Heal and Antidote in the bag),
``tests/fixtures/wp741/geodude_battle.state`` (H4's save walked into a wild Geodude Lv 9: Wartortle out,
Magikarp second) and ``tests/fixtures/wp741/zubat_battle.state`` (H3's save walked into a wild Zubat Lv
9, Poké Ball x5).
"""
from __future__ import annotations

import json
import os
import struct
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from harness.core.config import parse_config
from harness.core.interfaces import Button, Choose, Press, Scenario, WalkAround
from harness.core.loop import THINKING_CUT_RETRY, _thinking_ran_long, run_trial
from harness.core.model_client import ModelClient, ModelResponse
from harness.core.runlog import RunLog, read_trial
from harness.gen3.actions import _status_sentences, pocket_named
from harness.gen3.mode import Choice, Menu, read_mode
from tests.test_loop import CorridorGame, reply
from tests.test_model_client import Reply, chat, chunk, ev, serve  # noqa: F401  (serve is a fixture)

ROOT = Path(__file__).resolve().parent.parent
H1 = ROOT / "states" / "bench" / "h1_parlyz_heal.state"
GEODUDE = ROOT / "tests" / "fixtures" / "wp741" / "geodude_battle.state"
ZUBAT = ROOT / "tests" / "fixtures" / "wp741" / "zubat_battle.state"


# --- without the ROM ---------------------------------------------------------------------------

BAG = Menu((Choice("POKé BALL", "x5"), Choice("CANCEL"), Choice("ANTIDOTE", "x1", pocket=0)), 0, pocket=2,
           pocket_name="POKé BALLS", pockets=("ITEMS", "KEY ITEMS", "POKé BALLS"))


def test_a_pocket_is_named_by_its_name_with_or_without_pocket_and_never_in_place_of_an_item():
    assert pocket_named(BAG, "POKé BALLS") == 2
    assert pocket_named(BAG, "poke balls pocket") == 2
    assert pocket_named(BAG, "Key Items") == 1
    assert pocket_named(BAG, "ITEMS POCKET") == 0
    assert pocket_named(BAG, "POKé BALL") is None          # the item
    assert pocket_named(BAG, "pocket") is None
    assert pocket_named(BAG, "BALLS") is None
    # a menu without pockets (the battle's action menu, a bag that cannot change pockets)
    assert pocket_named(Menu((Choice("FIGHT"),), 0), "ITEMS") is None
    # an entry with the pocket's name stays the entry
    odd = Menu((Choice("ITEMS"), Choice("CANCEL")), 0, pocket=0, pocket_name="ITEMS", pockets=BAG.pockets)
    assert pocket_named(odd, "items") is None


def _mon(*status: str):
    return SimpleNamespace(species="Wartortle", nickname="WARTORTLE", status_names=tuple(status))


def test_a_status_that_ended_is_told_in_its_own_words():
    assert _status_sentences(_mon("paralysis"), _mon()) == ["Wartortle's paralysis was cured."]
    assert _status_sentences(_mon("poison"), _mon()) == ["Wartortle's poison was cured."]
    assert _status_sentences(_mon("sleep"), _mon()) == ["Wartortle woke up."]
    assert _status_sentences(_mon("freeze"), _mon()) == ["Wartortle thawed out."]
    assert _status_sentences(_mon("paralysis"), _mon("paralysis")) == []
    assert _status_sentences(_mon(), _mon("poison")) == []             # one that began is not "cured"


def _response(**kw: Any) -> ModelResponse:
    fields = dict(text='```json\n{"reasoning": "wa', thinking="I think. " * 50, thinking_source="field",
                  truncated=True, finish_reason="length", prompt_tokens=100, completion_tokens=2500,
                  cached_tokens=None, server_timings=None, latency_s=1.0, attempts=1, raw="")
    fields.update(kw)
    return ModelResponse(**fields)


def test_a_truncated_reply_after_thinking_that_ate_the_budget_ran_long():
    # Gemma T2720: 2,468 thinking tokens (the server's count) under a cap of 2,000, 32 left for the reply
    gemma = _response(thinking_tokens=2468, thinking_tokens_estimated=False)
    assert _thinking_ran_long(gemma, "medium", cap=2000, reply_cap=500) == "max_tokens"
    # the cap alone, or the reply's share alone, is enough
    assert _thinking_ran_long(gemma, "medium", cap=0, reply_cap=500) == "max_tokens"
    assert _thinking_ran_long(_response(thinking_tokens=2100, thinking_tokens_estimated=True), "medium",
                              cap=2000, reply_cap=500) == "max_tokens"
    # the reply itself ran to its own cap: that is the reply's truncation, as before
    long_reply = _response(thinking_tokens=1200, thinking_tokens_estimated=False, completion_tokens=1700)
    assert _thinking_ran_long(long_reply, "medium", cap=2000, reply_cap=500) is None
    # no thinking asked, no thinking, or not truncated: never
    assert _thinking_ran_long(gemma, "off", cap=2000, reply_cap=500) is None
    assert _thinking_ran_long(_response(thinking="", thinking_tokens=0), "medium", cap=2000, reply_cap=500) is None
    assert _thinking_ran_long(_response(truncated=False, finish_reason="stop", thinking_tokens=2468), "medium",
                              cap=2000, reply_cap=500) is None
    # as before: no reply text at all, and the client's own cut
    assert _thinking_ran_long(_response(text="", thinking_tokens=10, thinking_tokens_estimated=True), "high") \
        == "max_tokens"
    assert _thinking_ran_long(_response(text="", truncated=False, thinking_cut=True, thinking_cut_by="loop"),
                              "high") == "loop"


def test_a_hosted_stream_whose_thinking_passed_the_cap_unseen_is_retried_with_thinking_off(serve, tmp_path):
    """The real client against a fake server that streams as OpenRouter does: thinking in ``reasoning``,
    no count until the last chunk, which carries ``finish_reason`` "length" and a reasoning count above
    the cap. The estimate (characters / 3.5) stays under the cap, so the client does not cut; the loop
    retries once with thinking off, and the turn is played."""
    thought = ["Let me look at the map again. "] * 6          # 180 characters: estimated 52 tokens
    usage = {"prompt_tokens": 900, "completion_tokens": 150, "completion_tokens_details": {"reasoning_tokens": 140}}
    first = [ev(chunk(thinking=t, field="reasoning")) for t in thought] \
        + [ev(chunk('```json\n{"reasoning": "wa')), ev(chunk(None, finish="length", usage=usage)), ev("[DONE]")]
    fake = serve(Reply(stream=first), Reply(body=chat(reply([{"button": "RIGHT"}]))))
    data = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 50},
            "model": {"base_url": fake.url, "name": "hosted", "thinking": "medium", "thinking_style": "reasoning_effort",
                      "thinking_max_tokens": 100, "max_tokens": 50}}
    config = parse_config(data, base_dir=tmp_path)
    model = ModelClient(config.model)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, 1)
    run_trial(config, CorridorGame(5), model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)

    sent = [r["body"] for r in fake.requests]
    assert [b["reasoning_effort"] for b in sent] == ["medium", "none"]
    assert sent[0]["max_tokens"] == 150 and sent[1]["max_tokens"] == 50
    assert sent[1]["messages"][-1]["content"] == THINKING_CUT_RETRY
    record = read_trial(trial.turns_path.parent).records[0]
    assert not record.skipped and record.invalid_reason is None
    assert [a.invalid_reason for a in record.attempts] == ["thinking_cut"]
    assert record.extra["thinking_cut"] == [{"attempt": 0, "by": "max_tokens", "thinking_tokens": 140,
                                             "thinking_tokens_estimated": False,
                                             "latency_s": record.extra["thinking_cut"][0]["latency_s"]}]
    calls = record.extra["model_calls"]
    assert [c["thinking_reason"] for c in calls] == ["config", "retry_after_cut"]
    assert calls[0]["thinking_cut"] is False and calls[0]["finish_reason"] == "length"


# --- On the real game -----------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


def _act(adapter, *items, auto: bool = True):
    actions = [Press(i) if isinstance(i, Button) else Choose(i) if isinstance(i, str) else i for i in items]
    return adapter.act(actions, auto_advance_text=auto, walk_around=WalkAround(2.0, 4))


_SHOTS = [0]


def screen(adapter, name: str):
    """The mode reader's reading now (buttons), saving the frame when ``WP741_FRAMES`` is set."""
    frames = os.environ.get("WP741_FRAMES")
    if frames:
        _SHOTS[0] += 1
        Path(frames).mkdir(parents=True, exist_ok=True)
        adapter.bridge.frame().save(Path(frames) / f"{_SHOTS[0]:03d}_{name}.png")
    return read_mode(adapter.bridge, adapter.profile)


def _party(adapter):
    from harness.gen3.party import read_party
    return [m for m in read_party(adapter.bridge, adapter.profile) if m.species]


def _set_status(adapter, slot: int, status: int):
    """A party member's status (``struct Pokemon.status``, plain u32 at 0x50 of its 100 bytes)."""
    adapter.bridge.write_range(adapter.profile.symbol("gPlayerParty") + 100 * slot + 0x50, struct.pack("<I", status))


POISON = 0x8      # STATUS1_POISON


@pytest.mark.rom
def test_rom_a_parlyz_heal_from_the_field_bag_says_the_paralysis_was_cured(adapter):
    adapter.resume(H1)
    adapter.observe()
    assert _party(adapter)[0].status_names == ("paralysis",)
    _act(adapter, Button.START)
    r = _act(adapter, "BAG", "PARLYZ HEAL", "USE")
    assert r.feedback == ("Chose BAG: the bag opened, then chose PARLYZ HEAL: an item submenu opened, "
                          "then chose USE: the Pokémon list opened.")
    r = _act(adapter, "WARTORTLE")
    assert r.feedback == ("Chose WARTORTLE: a message appeared. The text was advanced for you (2 boxes), and now "
                          "the bag is open. Bag lost Parlyz Heal x1. Wartortle's paralysis was cured.")
    assert r.seen_text == ("PARLYZ HEAL was used on\nWARTORTLE.", "WARTORTLE was cured of\nparalysis.")
    assert screen(adapter, "bag_after_cure").detail == "bag"
    assert _party(adapter)[0].status_names == ()


@pytest.mark.rom
def test_rom_an_antidote_by_buttons_box_by_box(adapter):
    adapter.resume(H1)
    adapter.observe()
    _set_status(adapter, 1, POISON)            # Magikarp poisoned (written before the first reading)
    _act(adapter, Button.START)
    _act(adapter, "BAG", "ANTIDOTE", "USE")
    if "> MAGIKARP" not in screen(adapter, "use_on").text:     # the list keeps its cursor from the last use
        _act(adapter, Button.DOWN)
    assert "> MAGIKARP" in screen(adapter, "on_magikarp").text
    r = _act(adapter, Button.A, auto=False)
    assert r.feedback == "Pressed A: a message appeared."
    m = screen(adapter, "antidote_used")
    assert (m.detail, m.text) == ("item_scene", "ANTIDOTE was used on\nMAGIKARP.")
    r = _act(adapter, Button.A, auto=False)
    assert r.feedback == "Pressed A: advanced the text. Bag lost Antidote x1. Magikarp's poison was cured."
    m = screen(adapter, "antidote_cured")
    assert (m.detail, m.text) == ("dialog", "MAGIKARP was cured of its\npoisoning.")
    r = _act(adapter, Button.A, auto=False)
    assert r.feedback == "Pressed A: the bag opened, cursor on ESCAPE ROPE x1."
    screen(adapter, "bag_after_antidote")
    assert _party(adapter)[1].status_names == ()


@pytest.mark.rom
def test_rom_shift_on_the_pokemon_already_in_battle_quotes_the_game(adapter):
    adapter.resume(GEODUDE)
    adapter.observe()
    r = _act(adapter, "POKéMON", "WARTORTLE")
    assert r.feedback == "Chose POKéMON: the Pokémon list opened, then chose WARTORTLE: a Pokémon submenu opened."
    r = _act(adapter, "SHIFT")
    assert r.feedback == ("Chose SHIFT: a message appeared. The text was advanced for you (1 box), and now the "
                          'Pokémon list is open. The game said: "WARTORTLE is already in battle!"')
    assert screen(adapter, "list_again").detail == "battle_party_menu"
    # box by box: the message is on screen, and A closes it back to the list (said as before)
    _act(adapter, "WARTORTLE")
    assert _act(adapter, "SHIFT", auto=False).feedback == "Chose SHIFT: a message appeared."
    m = screen(adapter, "already_in_battle")
    assert (m.mode, m.detail, m.text) == ("battle", "dialog", "WARTORTLE is already\nin battle!")
    assert _act(adapter, Button.A, auto=False).feedback == \
        "Pressed A: the message closed, back to the Pokémon list, cursor on WARTORTLE."


@pytest.mark.rom
def test_rom_a_switch_says_what_the_pokemon_sent_out_lost(adapter):
    adapter.resume(GEODUDE)
    adapter.observe()
    r = _act(adapter, "FIGHT", "WITHDRAW")
    assert r.feedback == "Chose FIGHT: the move list opened, then chose WITHDRAW and the turn played out."
    r = _act(adapter, "POKéMON", "MAGIKARP", "SHIFT")
    assert r.feedback == ("Chose POKéMON: the Pokémon list opened, then chose MAGIKARP: a Pokémon submenu opened, "
                          "then sent out MAGIKARP in place of WARTORTLE, and the turn played out. "
                          "Your Magikarp HP 17→10/17.")
    assert r.seen_text == ("WARTORTLE, that's enough!\nCome back!", "Go! MAGIKARP!", "Wild GEODUDE used\nTACKLE!")
    m = screen(adapter, "magikarp_out")
    assert m.text.startswith("What will MAGIKARP do?")
    assert [(p.species, p.hp) for p in _party(adapter)] == [("Wartortle", 76), ("Magikarp", 10)]
    # the next turn's damage is said as before
    r = _act(adapter, "FIGHT", "SPLASH")
    assert r.feedback.startswith("Chose FIGHT: the move list opened, then chose SPLASH")


@pytest.mark.rom
def test_rom_a_ball_that_did_not_hold_says_the_pokemon_broke_free(adapter):
    adapter.resume(ZUBAT)
    adapter.observe()
    r = _act(adapter, "BAG", "POKé BALL", "USE")
    assert r.feedback == ("Chose BAG: the bag opened, then chose POKé BALL from the POKé BALLS pocket: an item "
                          "submenu opened, then chose USE and the turn played out. Your Wartortle HP 80→78/84. "
                          "Bag lost Poké Ball x1. The wild Zubat broke free.")
    assert r.seen_text == ("RED used\nPOKé BALL!", "Aww!\nIt appeared to be caught!", "Wild ZUBAT used\nLEECH LIFE!",
                           "WARTORTLE had its\nenergy drained!")
    # by buttons, A on USE
    _act(adapter, Button.A)
    _act(adapter, Button.A)
    r = _act(adapter, Button.A)
    assert r.feedback == ("Pressed A: answered USE. Your Wartortle HP 78→76/84. Bag lost Poké Ball x1. "
                          "The wild Zubat broke free.")
    assert r.seen_text[1] == "Aargh!\nAlmost had it!"
    # the third holds: no "broke free"
    r = _act(adapter, "BAG", "POKé BALL", "USE")
    assert r.seen_text[1] == "Gotcha!\nZUBAT was caught!"
    assert "broke free" not in r.feedback


@pytest.mark.rom
def test_rom_a_pocket_chosen_by_name_in_the_field_and_in_battle(adapter):
    adapter.resume(H1)
    adapter.observe()
    _act(adapter, Button.START)
    _act(adapter, "BAG")
    r = _act(adapter, "POKé BALLS")
    assert r.feedback == "The pocket changed to POKé BALLS."
    assert r.details["chooses"][0] | {} == {"choose": "POKé BALLS", "ended": "pocket", "detail": "bag",
                                            "label": "POKé BALLS", "event": None, "moves": ["RIGHT", "RIGHT"],
                                            "presses": 2, "pocket": "POKé BALLS"}
    assert screen(adapter, "balls").text.startswith("Bag pocket: < POKé BALLS\n")
    r = _act(adapter, "key items pocket")
    assert r.feedback == "The pocket changed to KEY ITEMS."
    assert screen(adapter, "key_items").text.startswith("Bag pocket: < KEY ITEMS >\n")
    r = _act(adapter, "Key Items")
    assert r.feedback == "The bag already shows the KEY ITEMS pocket, so nothing was pressed."
    assert r.stop_event is None
    r = _act(adapter, "Items", "PARLYZ HEAL")
    assert r.feedback == "The pocket changed to ITEMS, then chose PARLYZ HEAL: an item submenu opened."
    _act(adapter, Button.B)
    r = _act(adapter, "POKé BALL")              # the item, from another pocket, as before
    assert r.feedback == "Chose POKé BALL from the POKé BALLS pocket: an item submenu opened."
    # in battle
    adapter.resume(ZUBAT)
    adapter.observe()
    _act(adapter, "BAG")
    assert screen(adapter, "battle_bag").text.startswith("Bag pocket: ITEMS >\n")
    r = _act(adapter, "POKé BALLS pocket", "POKé BALL")
    assert r.feedback == "The pocket changed to POKé BALLS, then chose POKé BALL: an item submenu opened."
