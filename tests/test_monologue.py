"""``[character] monologue`` (the user's decision of Dec 15, 2026): how much the character speaks. Which moment kinds
ask a comment at each level, a missed ask that never costs the reply, the plain turns of ``always``, ``min_gap`` and
the quiet invitation per level, the comment rule that names the level's moments, and the default ``moments`` that
keeps every prompt as it was. A fake game and scripted models only; the adapter's kinds are in
tests/test_moment_kinds.py."""
from __future__ import annotations

import dataclasses

import pytest

from harness.core import monologue
from harness.core.config import CharacterConfig, ConfigError, parse_config, to_toml, load_config
from harness.core.interfaces import MOMENT_KINDS, Moment
from harness.core.loop import COMMENT_INVITE, MOMENT_ASK, MOMENT_MISSED
from harness.core.prompt import _FIELD_COMMENT_CHARACTER, rules_text
from tests.test_character import CharacterModel, body, play, records, user_text
from tests.test_loop import CorridorGame
from tests.test_prompt import ADAPTER_TEXT

WORDS = {
    "battle_start": "a battle with a wild PIDGEY began",
    "battle_turn": "a battle turn played out",
    "battle_end": "the battle ended: you won",
    "faint": "CHARMANDER fainted",
    "catch": "you caught PIDGEY",
    "new_place": "you came to Route 1 for the first time",
    "new_person": "you talked with the fat man for the first time",
    "conversation": "a conversation with the fat man ended",
    "item": "POTION went into your bag",
    "badge": "you received the BOULDER BADGE",
    "new_member": "PIDGEY joined your team",
}
LOW = {"battle_end", "new_place", "badge", "new_member"}
HIGH = LOW | {"battle_start", "faint", "catch", "new_person", "item"}


# --------------------------------------------------------------------------
# The level table
# --------------------------------------------------------------------------


def test_every_kind_has_words_here_and_the_vocabulary_is_the_interfaces():
    assert set(WORDS) == set(MOMENT_KINDS)
    assert monologue.ASKED_KINDS["low"] == LOW
    assert monologue.ASKED_KINDS["high"] == HIGH
    assert monologue.ASKED_KINDS["always"] == set(MOMENT_KINDS)


@pytest.mark.parametrize("level,asks", [("low", LOW), ("high", HIGH), ("always", set(MOMENT_KINDS))])
def test_which_kinds_ask_at_each_level(level, asks):
    for kind, words in WORDS.items():
        got = monologue.ask_words(level, [Moment(kind, words)])
        assert (got == words) is (kind in asks), (level, kind, got)


def test_high_does_not_ask_at_every_battle_turn_nor_at_a_later_conversation():
    assert monologue.ask_words("high", [Moment("battle_turn", WORDS["battle_turn"])]) is None
    assert monologue.ask_words("high", [Moment("conversation", WORDS["conversation"])]) is None


def test_several_moments_are_named_together_and_the_kinds_not_asked_are_left_out():
    moments = [Moment("battle_turn", WORDS["battle_turn"]), Moment("battle_end", WORDS["battle_end"]),
               Moment("item", WORDS["item"]), Moment("badge", WORDS["badge"])]
    assert monologue.ask_words("low", moments) == "the battle ended: you won and you received the BOULDER BADGE"
    assert monologue.ask_words("high", moments) == ("the battle ended: you won, POTION went into your bag and you "
                                                    "received the BOULDER BADGE")


def test_always_asks_on_every_turn_but_a_plain_one():
    assert monologue.ask_words("always", []) is None                         # a walk over ground walked before
    assert monologue.ask_words("always", [], seen_text=True) == monologue.WORDS_TEXT
    assert monologue.ask_words("always", [], place_changed=True) == monologue.WORDS_PLACE
    assert monologue.ask_words("always", [], episode=True) == monologue.WORDS_EPISODE
    assert monologue.ask_words("always", [], novel=True) == monologue.WORDS_NEW
    assert monologue.ask_words("always", [Moment("item", WORDS["item"])], seen_text=True) == WORDS["item"]
    for level in ("low", "high"):          # only the levels' kinds ask there
        assert monologue.ask_words(level, [], seen_text=True, place_changed=True, episode=True, novel=True) is None


def test_gap_invitation_and_misses_per_level():
    assert [monologue.gap(lv, 3) for lv in ("moments", "low", "high", "always")] == [3, 3, 3, 0]
    assert [monologue.invites(lv) for lv in ("moments", "low", "high", "always")] == [True, False, True, True]
    assert [monologue.tells_missed(lv) for lv in ("moments", "low", "high", "always")] == [True, True, True, False]


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------


def test_the_default_is_moments_and_off_or_another_word_is_refused(tmp_path):
    assert CharacterConfig().monologue == "moments"
    for level in ("moments", "low", "high", "always"):
        cfg = parse_config({"character": {"monologue": level}})
        assert cfg.character.monologue == level
        path = tmp_path / f"{level}.toml"
        path.write_text(to_toml(cfg))
        assert load_config(path).character.monologue == level
    with pytest.raises(ConfigError, match="help.character = false"):
        parse_config({"character": {"monologue": "off"}})
    with pytest.raises(ConfigError, match="character.monologue"):
        parse_config({"character": {"monologue": "loud"}})


# --------------------------------------------------------------------------
# The comment rule
# --------------------------------------------------------------------------


def _rules(level=None, character=True):
    kw = {} if level is None else {"monologue": level}
    return rules_text(False, ADAPTER_TEXT, knowledge=True, commentary=True, character=character, **kw)


def test_moments_keeps_the_rule_as_it_was_and_each_level_names_its_own_moments():
    assert monologue.RULE_WHEN_MOMENTS in _FIELD_COMMENT_CHARACTER
    assert _rules("moments") == _rules()
    assert _rules("low", character=False) == _rules(character=False)   # no character: no comment rule of its own
    for level in ("low", "high", "always"):
        text = _rules(level)
        assert monologue.RULE_WHEN[level] in text and monologue.RULE_WHEN_MOMENTS not in text
        assert "A comment is never a copy of an earlier one" in text   # the rest of the rule stays
    low, high, always = _rules("low"), _rules("high"), _rules("always")
    assert "you earned a badge" in low and "a battle began" not in low and "talked with someone" not in low
    assert "a battle began" in high and "you got an item" in high and "an ordinary battle turn" in high
    assert "every turn on which something happened" in always and "walked over ground you had walked before" in always


# --------------------------------------------------------------------------
# The loop
# --------------------------------------------------------------------------


class KindGame(CorridorGame):
    """The corridor, whose acts bring scripted moments by kind (``moments``: act number -> kinds), text
    (``texts``: the acts with seen text), a change of place (``places``: act number -> the new location),
    a battle (``battles``: the acts after which an episode is on) and novelty (``new``: the acts after which
    the observation has a token never seen)."""

    def __init__(self, moments=None, *, texts=(), places=None, battles=(), new=(), length=40):
        super().__init__(length, seen_text=())
        self.moments = dict(moments or {})
        self.texts, self.places, self.battles, self.new = set(texts), dict(places or {}), set(battles), set(new)
        self.acts = 0
        self.location = "Corridor"

    def observe(self):
        o = super().observe()
        return dataclasses.replace(o, location=self.location,
                                   episode="battle 1" if self.acts in self.battles else None,
                                   novelty=frozenset({f"new:{self.acts}"} if self.acts in self.new else {"old"}))

    def act(self, presses, *, auto_advance_text=False):
        self.acts += 1
        result = super().act(presses, auto_advance_text=auto_advance_text)
        self.location = self.places.get(self.acts, self.location)
        kinds = self.moments.get(self.acts, ())
        return dataclasses.replace(result, moments=tuple(Moment(k, WORDS[k]) for k in kinds),
                                   seen_text=("Someone spoke.",) if self.acts in self.texts else ())


SCRIPT = {1: ("battle_start",), 2: ("battle_turn",), 3: ("battle_end", "item"), 4: ("new_person",),
          5: ("new_place",), 6: ("badge",), 7: ("conversation",)}


def _asked(model):
    """The turns (1-based) whose prompt asked a comment, with the words asked about."""
    out = {}
    for i, call in enumerate(model.of("turn"), start=1):
        text = user_text(call)
        head = MOMENT_ASK.split("{moment}")[0]
        if head not in text:
            continue
        asked = text.split(head, 1)[1].split(". Say", 1)[0]
        out[i] = [kind for kind, words in WORDS.items() if words in asked]
    return out


@pytest.mark.parametrize("level,expected", [
    ("low", {4: ["battle_end"], 6: ["new_place"], 7: ["badge"]}),
    ("high", {2: ["battle_start"], 4: ["battle_end", "item"], 5: ["new_person"], 6: ["new_place"], 7: ["badge"]}),
    ("always", {2: ["battle_start"], 3: ["battle_turn"], 4: ["battle_end", "item"], 5: ["new_person"],
                6: ["new_place"], 7: ["badge"], 8: ["conversation"]}),
])
def test_each_level_asks_on_the_turn_after_its_moments(tmp_path, level, expected):
    model = CharacterModel(turns=[body()])
    _, _, trial = play(tmp_path, model, budget=9, game=KindGame(SCRIPT), character={"monologue": level})
    assert _asked(model) == expected
    recs = records(trial)
    assert [r.extra.get("moments") is not None for r in recs[:7]] == [True] * 7   # logged whatever the level
    assert recs[0].extra["moments"] == [{"kind": "battle_start", "words": WORDS["battle_start"]}]


def test_moments_reads_the_adapters_phrase_only_and_kinds_alone_ask_nothing(tmp_path):
    model = CharacterModel(turns=[body()])
    _, _, trial = play(tmp_path, model, budget=9, game=KindGame(SCRIPT))
    assert _asked(model) == {}
    assert all("moment_asked" not in r.extra for r in records(trial))
    assert records(trial)[2].extra["moments"][1] == {"kind": "item", "words": WORDS["item"]}


def test_off_asks_nothing_and_logs_the_moments(tmp_path):
    model = CharacterModel(turns=[body()])
    _, _, trial = play(tmp_path, model, budget=9, game=KindGame(SCRIPT), on=False, character={"monologue": "high"})
    assert _asked(model) == {}
    assert records(trial)[0].extra["moments"] == [{"kind": "battle_start", "words": WORDS["battle_start"]}]


def test_a_missed_ask_still_plays_and_is_logged_and_told_except_under_always(tmp_path):
    for level, told in (("high", True), ("always", False)):
        model = CharacterModel(turns=[body(comment=None)])
        result, game, trial = play(tmp_path / level, model, budget=4, game=KindGame({1: ("item",)}),
                                   character={"monologue": level})
        recs = records(trial)
        assert recs[1].extra["moment_asked"] == WORDS["item"] and recs[1].extra["moment_missed"] == WORDS["item"]
        assert recs[1].skipped is False and game.x == 4                      # every reply played
        assert (MOMENT_MISSED.format(moment=WORDS["item"]) in user_text(model.of("turn")[2])) is told


def test_always_asks_after_text_a_new_place_a_battle_or_something_new_but_not_after_a_plain_walk(tmp_path):
    game = KindGame(texts={1}, places={2: "Hall"}, battles={3}, new={6})
    model = CharacterModel(turns=[body()])
    play(tmp_path, model, budget=8, game=game, character={"monologue": "always"})
    asked = {i: user_text(c) for i, c in enumerate(model.of("turn"), start=1)}
    want = {2: monologue.WORDS_TEXT, 3: monologue.WORDS_PLACE, 4: monologue.WORDS_EPISODE,
            5: monologue.WORDS_EPISODE,   # the act began in the battle
            7: monologue.WORDS_NEW}
    for turn, words in want.items():
        assert MOMENT_ASK.format(moment=words) in asked[turn], turn
    for turn in (1, 6, 8):   # plain walks over ground walked before
        assert "A moment worth a comment" not in asked[turn], turn


def test_min_gap_holds_nothing_under_always_and_holds_under_high(tmp_path):
    turns = [body(comment=f"Comment number {i} about stone.") for i in range(1, 6)]
    for level, held in (("high", True), ("always", False)):
        model = CharacterModel(turns=turns)
        _, _, trial = play(tmp_path / level, model, budget=5, game=KindGame(new={1, 2, 3, 4, 5}),
                           character={"monologue": level, "min_gap": 3})
        gaps = [r.extra["comment"].get("held") is not None for r in records(trial)]
        assert any(gaps) is held, level


def test_low_gives_no_quiet_invitation_and_high_does(tmp_path):
    for level, invited in (("low", False), ("high", True)):
        model = CharacterModel(turns=[body(comment=None)])
        _, _, trial = play(tmp_path / level, model, budget=5, game=KindGame(), character={"monologue": level,
                                                                                         "quiet_turns": 3})
        assert any("comment_invite" in r.extra for r in records(trial)) is invited, level
        assert any(COMMENT_INVITE.format(n=3) in user_text(c) for c in model.of("turn")) is invited
