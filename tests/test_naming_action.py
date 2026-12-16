"""WP7.40: the ``type`` action under the ``naming`` switch: a reply item ``{"type": "NAME"}`` that the
adapter types on the naming screen and confirms (``actions._type``), the switch's config, its rules
sentence and reply schema, and the naming screen reached after taking a starter and after a catch.

Without the ROM: parsing, words, schema, config and prompt, and the typing helpers on a keyboard read
once from the game (``KEYS``). With the ROM (marked ``rom``): a starter's nickname from ``fx_yes_no``
typed, the refusals (too long, a letter the keyboard lacks, no naming screen), letters typed by buttons
cleared first, an empty name, and a wild Paras caught and nicknamed in the 12B's later game
(``tests/fixtures/wp219/battle_turn2845.state``). ``WP740_FRAMES=DIR`` saves the frames checked.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from harness.core.config import ConfigError, HelpConfig, OPT_IN_SWITCHES, PRESETS
from harness.core.interfaces import WALKS, Button, Choose, Press, Scenario, TypeName
from harness.core.prompt import rules_text
from harness.core.reply import (InvalidReply, action_from_json, action_json, action_text, actions_text, parse_reply,
                                press_count, reply_schema, retry_message)
from harness.gen3 import actions as act
from harness.gen3.mode import NamingState

ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"
WP219 = ROOT / "tests" / "fixtures" / "wp219"

SENTENCE = ('When the game asks you to name something (yourself, a rival, a creature), the name is yours to '
            'choose: send {"type": "NAME"} on the naming screen.')

# The three keyboards as the game holds them (sKeyboardChars, read by mode.naming_state): lower, UPPER, others.
KEYS = (
    (tuple("abcdef ."), tuple("ghijkl ,"), tuple("mnopqrs "), tuple("tuvwxyz ")),
    (tuple("ABCDEF ."), tuple("GHIJKL ,"), tuple("MNOPQRS "), tuple("TUVWXYZ ")),
    (tuple("01234 "), tuple("56789 "), tuple("!?♂♀/-"), ("…", "“", "”", "‘", "'", " ")),
)


def _reply(item, naming=True):
    return parse_reply('{"reasoning": "r", "actions": [%s]}' % item, naming=naming)


# --- without the ROM ----------------------------------------------------------------------------

def test_a_type_item_is_parsed_only_with_the_switch():
    assert _reply('{"type": "Ada"}').presses == (TypeName("Ada"),)
    assert _reply('{"type": "  Sparky\\n "}').presses == (TypeName("Sparky"),)   # one line, outer spaces gone
    assert _reply('{"type": ""}').presses == (TypeName(""),)                      # nothing typed: the default
    with pytest.raises(InvalidReply) as off:
        _reply('{"type": "Ada"}', naming=False)
    assert off.value.reason == "missing_field"
    for bad, reason in (('{"type": 7}', "bad_type"), ('{"type": null}', "bad_type"),
                        ('{"type": "Ada", "button": "A"}', "extra_field")):
        with pytest.raises(InvalidReply) as e:
            _reply(bad)
        assert e.value.reason == reason, bad


def test_a_type_counts_as_one_press_and_has_its_words():
    t = TypeName("Ada")
    assert isinstance(t, WALKS) and press_count(t) == 1
    assert action_text(t) == 'type "Ada"'
    assert actions_text([t, Press(Button.A)]) == 'type "Ada", A'
    assert action_json(t) == {"type": "Ada"} and action_from_json({"type": "Ada"}, "x") == t
    assert action_from_json({"type": ""}, "x") == TypeName("")


def test_the_schema_and_the_retry_name_the_item_only_with_the_switch():
    items = reply_schema(naming=True)["properties"]["actions"]["items"]["anyOf"]
    assert {"type": "object", "properties": {"type": {"type": "string"}}, "required": ["type"],
            "additionalProperties": False} in items
    assert "anyOf" not in str(reply_schema()["properties"]["actions"]["items"])
    error = InvalidReply("bad_type", "action 1 type must be text")
    assert '{"type": "NAME"} items' in retry_message(error, naming=True)
    assert '{"choose": "NAME"} or {"type": "NAME"} items' in retry_message(error, naming=True, menu_choice=True)
    assert '{"type"' not in retry_message(error)


def test_the_switch_is_opt_in_and_needs_the_text_on_screen():
    assert "naming" in OPT_IN_SWITCHES and not any(p["naming"] for p in PRESETS.values())
    assert HelpConfig(preset="full", naming=True).naming
    with pytest.raises(ConfigError, match="naming needs help.dialog_text"):
        HelpConfig(preset="full", naming=True, dialog_text=False, menu_choice=False)


def test_the_rules_say_the_sentence_and_the_item_only_with_the_switch():
    """Rule 1: the core's words name no game's things (the user's first sentence named Pokémon and the rival)."""
    on = rules_text(False, naming=True, auto_advance_text=True)
    off = rules_text(False, auto_advance_text=True)
    assert "\n- " + SENTENCE + "\n" in on and SENTENCE not in off
    assert 'An item can also be {"type": "NAME"}' in on and '{"type"' not in off
    assert on.index('{"type": "NAME"}: on a screen') < on.index("Rules for the actions") < on.index(SENTENCE)
    assert on.replace("\n- " + SENTENCE, "").replace(act_field(on), "") == off


def test_snapshot_full_with_naming(tmp_path):
    """The whole prompt of the ``full`` preset with the switch on (``tests/snapshots/naming_full.txt``):
    the item after the choose item, the sentence after the auto-advance rule."""
    from tests.test_prompt import M_SEEN, build, check_snapshot, make_config
    text = build(make_config("full", naming=True), tmp_path, seen_text=M_SEEN).text
    check_snapshot("naming_full", text)
    assert text.replace("\n- " + SENTENCE, "").replace(act_field(text), "") == \
        build(make_config("full"), tmp_path, seen_text=M_SEEN).text


def act_field(text: str) -> str:
    start = text.index('\n  An item can also be {"type": "NAME"}')
    return text[start:text.index("\n", start + 1)]


def _screen(name="", keyboard=1, cursor=(0, 0), most=10) -> NamingState:
    return NamingState("PIDGEY's nickname?", name, most, keyboard, 8 if keyboard < 2 else 6, cursor, KEYS, 3,
                       0x02000000, 16, 1, True)


def test_each_character_is_found_on_the_keyboard_shown_first():
    up, low, other = _screen(), _screen(keyboard=0), _screen(keyboard=2)
    assert act._key_for(up, "R") == (1, 2, 5) and act._key_for(up, "r") == (0, 2, 5)
    assert act._key_for(up, " ") == (1, 0, 6) and act._key_for(low, " ") == (0, 0, 6)
    assert act._key_for(other, " ") == (2, 0, 5)
    assert act._key_for(up, "♀") == (2, 2, 3) and act._key_for(up, "'") == (2, 3, 4)
    assert act._key_for(up, "é") is None and act._key_for(up, "_") is None


def test_what_the_keyboard_has_in_words():
    assert act._keyboard_words(KEYS) == "A to Z, a to z, 0 to 9, space, . , ! ? ♂ ♀ / - … “ ” ‘ '"


def _run(text, **kw) -> act.TypeRun:
    return act.TypeRun(0, 0, text, title="YOUR NAME?", most=7, **kw)


def test_the_phrases_of_a_type():
    assert act._type_phrase(_run("Ada", ended="typed", name="Ada", result="Ada")) == \
        'typed "Ada": the naming screen closed with the name "Ada"'
    assert act._type_phrase(_run("", ended="typed", name="", result="MOMO")) == \
        'confirmed with nothing typed: the naming screen closed, and the name is "MOMO"'
    assert act._type_phrase(_run("Ada", ended="no_screen", reason="no naming screen is open")) == \
        'could not type "Ada" because no naming screen is open'
    assert act._type_phrase(_run("Bartholomew", ended="refused", reason="too_long")) == \
        '"Bartholomew" has 11 letters, but YOUR NAME? takes at most 7, so nothing was typed'
    assert act._type_phrase(_run("Zoë", ended="refused", reason="letters", missing=["ë"],
                                 allowed=act._keyboard_words(KEYS))) == \
        ('the keyboard of this screen has no "ë", so nothing was typed. It has A to Z, a to z, 0 to 9, space, '
         ". , ! ? ♂ ♀ / - … “ ” ‘ ', and the name takes at most 7 letters")
    assert act._type_phrase(_run("Ada", ended="stuck", reason="A did not type \"d\"", name="A")) == \
        'while typing "Ada", A did not type "d", so no name was confirmed; the name on the screen is "A"'


# --- the real game ------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), menu_choice=True)


def _frame(adapter, name: str) -> None:
    out = os.environ.get("WP740_FRAMES")
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
        adapter.bridge.frame().save(Path(out) / f"naming_{name}.png")


def _starter_naming_screen(adapter):
    adapter.start(Scenario("fx_yes_no", "fx_yes_no", STATES / "fx_yes_no.state", None, 1), 0)
    r = adapter.act([Choose("YES")], auto_advance_text=True)     # Charmander, then "...give a nickname...?"
    assert adapter.observe().dialog_text.startswith("Do you want to give a nickname to\nthis CHARMANDER?")
    assert r.stop_event is None
    r = adapter.act([Choose("YES")])
    assert r.feedback == "Answered YES: the naming screen opened."     # WP7.29's words, and the screen (Dec 15, 2026)
    assert adapter.observe().facts["mode_detail"] == "naming_screen"


@pytest.mark.rom
def test_rom_a_starters_nickname_is_typed_and_given(adapter):
    _starter_naming_screen(adapter)
    _frame(adapter, "starter_screen")
    r = adapter.act([TypeName("Sparky")], auto_advance_text=True)
    assert r.feedback.startswith('Typed "Sparky": the naming screen closed with the name "Sparky".')
    assert r.executed == (TypeName("Sparky"),) and r.stop_event is None
    t = r.details["types"][0]
    assert (t["ended"], t["title"], t["most"], t["typed"], t["result"], t["template"]) == \
        ("typed", "CHARMANDER's nickname?", 10, "Sparky", "Sparky", 3)
    assert t["moves"][-2:] == ["START", "A"] and "SELECT" in t["moves"]
    o = adapter.observe()
    _frame(adapter, "starter_named")
    assert "1. Sparky (Charmander) Lv 5" in o.facts_text


@pytest.mark.rom
def test_rom_what_the_screen_cannot_take_presses_nothing(adapter):
    _starter_naming_screen(adapter)
    frame = adapter.bridge.frame_count()
    r = adapter.act([TypeName("Bartholomew1"), Press(Button.A)])
    assert r.feedback == ('"Bartholomew1" has 12 letters, but CHARMANDER\'s nickname? takes at most 10, so nothing was '
                          'typed. The action you sent after it was not run either.')   # WP7.48
    assert r.stop_event == "name_failed" and r.executed == (TypeName("Bartholomew1"),)
    r = adapter.act([TypeName("Zoë")])
    assert r.feedback == ('The keyboard of this screen has no "ë", so nothing was typed. It has A to Z, a to z, 0 to 9, '
                          "space, . , ! ? ♂ ♀ / - … “ ” ‘ ', and the name takes at most 10 letters.")
    assert r.stop_event == "name_failed"
    assert not [d for d in r.details["types"] if d["presses"]]
    assert adapter.observe().dialog_text.startswith("CHARMANDER's nickname?\nName so far: (empty) (0 of 10 letters)")
    assert adapter.bridge.frame_count() - frame < 10        # nothing pressed, only the settles' frames


@pytest.mark.rom
def test_rom_letters_typed_by_buttons_are_deleted_first(adapter):
    _starter_naming_screen(adapter)
    adapter.act([Press(Button.A, 3)])                        # "AAA" by buttons
    assert "Name so far: AAA (3 of 10 letters)" in adapter.observe().dialog_text
    r = adapter.act([TypeName("Ember")])
    t = r.details["types"][0]
    assert (t["cleared"], t["moves"][:3], t["result"]) == ("AAA", ["B", "B", "B"], "Ember")
    assert r.feedback.startswith('Typed "Ember": the naming screen closed with the name "Ember"')


@pytest.mark.rom
def test_rom_an_empty_name_keeps_the_games_own(adapter):
    _starter_naming_screen(adapter)
    r = adapter.act([TypeName("")])
    assert r.feedback.startswith('Confirmed with nothing typed: the naming screen closed, and the name is "CHARMANDER"')
    assert r.details["types"][0]["moves"] == ["START", "A"]
    assert "1. Charmander Lv 5" in adapter.observe().facts_text


@pytest.mark.rom
def test_rom_a_type_with_no_naming_screen_presses_nothing(adapter):
    adapter.start(Scenario("s1", "s1", STATES / "s1_bedroom.state", None, 1), 0)
    r = adapter.act([TypeName("Ada"), Press(Button.UP)])
    assert r.feedback == ('Could not type "Ada" because no naming screen is open: you are free to walk in the field. '
                          'The action you sent after it was not run either.')   # WP7.48; what is on screen (Dec 15)
    assert r.stop_event == "name_failed" and r.executed == (TypeName("Ada"),)


@pytest.mark.rom
def test_rom_a_caught_pokemon_is_nicknamed(adapter):
    """The 12B's later game, a wild Paras: Poké Balls until it is caught, YES to the nickname, then a type."""
    adapter.resume(WP219 / "battle_turn2845.state")
    adapter.observe()
    for _ in range(12):
        r = adapter.act([Choose("BAG"), Choose("POKé BALL"), Choose("USE")], auto_advance_text=True)
        o = adapter.observe()
        if o.dialog_text and o.dialog_text.startswith("Give a nickname to the"):
            break
    assert o.dialog_text.startswith("Give a nickname to the\ncaptured PARAS?"), o.dialog_text
    _frame(adapter, "catch_question")
    r = adapter.act([Choose("YES")])
    assert adapter.observe().dialog_text.startswith("PARAS's nickname?\nName so far: (empty) (0 of 10 letters)")
    _frame(adapter, "catch_screen")
    r = adapter.act([TypeName("Spore")], auto_advance_text=True)
    assert r.feedback.startswith('Typed "Spore": the naming screen closed with the name "Spore"')
    assert r.details["types"][0]["template"] == 2      # NAMING_SCREEN_CAUGHT_MON
    o = adapter.observe()
    _frame(adapter, "catch_named")
    assert "Spore (Paras)" in o.facts_text
