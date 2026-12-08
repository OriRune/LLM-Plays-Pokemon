"""WP8.52, stage 1: the ``matchup_record`` switch in the core (fake game and scripted models).

The adapter's optional ``matchup_line`` is asked on every prompt; its answer is logged as ``extra["matchups"]``
whatever the switch says, and its line goes into the facts, right after the opponent and active rows and after
``battle_record``'s lines, only under the switch (with ``ram_facts`` and ``dialog_text``). With the switch off
every prompt is byte-identical to a run whose adapter has no such method, and no extra model call is made.
"""
from __future__ import annotations

import dataclasses

import pytest

from harness.core.config import ConfigError, HelpConfig
from harness.core.interfaces import Observation
from harness.core.prompt import shown_every_turn, shown_facts, with_matchup
from tests.test_goal_check import run
from tests.test_goal_upkeep import RoomsGame
from tests.test_knowledge_loop import kb_reply
from tests.test_loop import last_user_text

FACTS = ("Name: RED\nMode: in a battle, choosing an action\nOpponent (trainer): Starmie Lv 21, HP 54%\n"
         "Your active Pokémon: Wartortle (party member 1, below), confused\nParty:\n1. Wartortle Lv 34")
ANCHOR = "Your active Pokémon: Wartortle (party member 1, below), confused"
LINE = ('What the game said earlier after your Wartortle\'s moves hit Starmie, in menu order: TACKLE: no use seen. '
        'WATER GUN: 4 uses; "It\'s not very effective…" after 4. BUBBLE: no use seen. WITHDRAW: 1 use; '
        'no effect message.')
RECORD = ["Your last catch: in the Oddish battle 9 turns ago."]


def obs() -> Observation:
    from tests.test_prompt import observation
    return dataclasses.replace(observation(), facts_text=FACTS)


def test_the_switch_needs_the_facts_and_the_text():
    assert HelpConfig(matchup_record=True).matchup_record
    assert not HelpConfig(preset="full").matchup_record      # opt-in: in no preset
    with pytest.raises(ConfigError, match="matchup_record needs"):
        HelpConfig(matchup_record=True, dialog_text=False)
    with pytest.raises(ConfigError, match="matchup_record needs"):
        HelpConfig(matchup_record=True, ram_facts=False)


def test_the_line_goes_after_the_battle_rows_and_the_record():
    m = {"line": LINE, "anchor": ANCHOR}
    rows = with_matchup(FACTS, m).split("\n")
    assert rows[rows.index(ANCHOR) + 1] == LINE and rows[rows.index(LINE) + 1] == "Party:"
    with_record = FACTS.replace(ANCHOR, ANCHOR + "\n" + RECORD[0])
    rows = with_matchup(with_record, {**m, "after": RECORD}).split("\n")
    assert rows[rows.index(RECORD[0]) + 1] == LINE
    assert with_matchup(FACTS, {"line": None, "anchor": ANCHOR}) is None
    assert with_matchup(FACTS, {"line": LINE, "anchor": "Opponent (wild): Pidgey"}) is None


def test_shown_facts_only_under_the_switch():
    on, off = HelpConfig(matchup_record=True), HelpConfig()
    m = {"line": LINE, "anchor": ANCHOR}
    assert LINE in shown_facts(on, obs(), None, matchup=m)
    assert shown_facts(off, obs(), None, matchup=m) == FACTS
    assert shown_facts(on, obs(), None, matchup=None) == FACTS
    # a copied line is refused as a restatement only when the prompt showed it
    assert LINE in shown_every_turn(on, obs(), (LINE,)) and shown_every_turn(on, obs()) == FACTS


def test_with_catch_facts_and_a_remedy_the_line_follows_the_catch_lines():
    on = HelpConfig(matchup_record=True, catch_facts=True, remedy_record=True, knowledge_base=True, notes=False)
    catch = ["Party: 2 of 6."]
    cf = {"lines": catch, "facts_text": FACTS.replace(ANCHOR, ANCHOR + "\n" + catch[0]),
          "facts_text_record": FACTS.replace(ANCHOR, ANCHOR + "\n" + catch[0])}
    text = shown_facts(on, obs(), None, cf, "Last healing: a Potion.", {"line": LINE, "anchor": ANCHOR,
                                                                         "after": catch})
    assert f"{ANCHOR}\n{catch[0]}\n{LINE}\nParty:" in text and text.endswith("Last healing: a Potion.")


class MatchupGame(RoomsGame):
    """The corridor, in a battle at the action menu: the facts carry the opponent and active rows, and the adapter
    answers ``matchup_line`` (and ``game_knowledge`` with ``foe_line``)."""

    def __init__(self, line=LINE):
        super().__init__()
        self.line = line
        self.asked: list[list[str]] = []
        self.knowledge_asked: list[bool] = []

    def observe(self):
        return dataclasses.replace(super().observe(), facts_text=FACTS)

    def matchup_line(self, channels):
        self.asked.append(list(channels))
        return {"line": self.line, "anchor": ANCHOR, "why_not": None if self.line else "no_effect_message",
                "legal": ["TACKLE", "WATER GUN", "BUBBLE", "WITHDRAW"], "cited": [["b1", 3, 1]],
                "counts": {"WATER GUN": {"uses": 4, "weak": {"n": 4, "text": "It's not very effective…"}}},
                "stratum": "W", "damaging": ["TACKLE", "WATER GUN", "BUBBLE"]}

    def game_knowledge(self, words, tokens, foe_line=True):
        self.knowledge_asked.append(foe_line)
        return "Starmie: you met it 3 times." if foe_line else "Places: Cerulean City."


class PlainGame(RoomsGame):
    def observe(self):
        return dataclasses.replace(super().observe(), facts_text=FACTS)


class Reflecting:
    """A game whose second act asks for a reflection, so that reflection messages are compared too."""

    def act(self, presses, **kw):
        self.n_acts = getattr(self, "n_acts", 0) + 1
        result = super().act(presses, **kw)
        return dataclasses.replace(result, reflect="a battle ended") if self.n_acts == 2 else result


class ReflectingPlain(Reflecting, PlainGame):
    pass


class ReflectingMatchup(Reflecting, MatchupGame):
    pass


TURNS = [kb_reply(goals=["Beat Misty"]), kb_reply(), kb_reply()]


def test_the_loop_logs_always_and_shows_only_under_the_switch(tmp_path):
    game = MatchupGame()
    model, records = run(tmp_path / "on", game, TURNS, matchup_record=True, game_knowledge=True)
    assert all(LINE in last_user_text(c) for c in model.of("turn"))
    assert game.asked[0] == ["dialog", "screenshot"]
    assert all(r.extra["matchups"]["rendered"] is True and r.extra["matchups"]["section"] == "facts"
               for r in records)
    # the ledger's line on the foe now is left out only where the matchup line rendered
    assert "Places: Cerulean City." in last_user_text(model.of("turn")[0])
    assert "Starmie: you met it 3 times." not in last_user_text(model.of("turn")[0])
    calls_on = len(model.of("turn"))

    game_off = MatchupGame()
    model, records = run(tmp_path / "off", game_off, TURNS, game_knowledge=True)
    assert all(r.extra["matchups"]["rendered"] is False and r.extra["matchups"]["line"] == LINE for r in records)
    assert game_off.knowledge_asked and all(game_off.knowledge_asked)      # never asked without the foe line
    assert len(model.of("turn")) == calls_on                               # no extra model call either way

    plain_model, records = run(tmp_path / "none", ReflectingPlain(), TURNS, reflection=True)
    plain = [r.prompt for r in records]
    assert all("matchups" not in r.extra for r in records)
    assert plain_model.of("reflection")                                    # a reflection ran
    model, records = run(tmp_path / "off2", ReflectingMatchup(), TURNS, reflection=True)
    assert [r.prompt for r in records] == plain                           # switch off: byte for byte
    assert model.calls == plain_model.calls                               # turns and reflections, every message


def test_with_battle_record_on_and_off_the_off_switch_prompts_do_not_change(tmp_path):
    class Both(MatchupGame):
        def battle_record(self, words):
            facts = self.observe().facts_text.replace(ANCHOR, ANCHOR + "\n" + RECORD[0])
            return {"lines": RECORD, "goal": "Catch a new pokemon", "facts_text": facts}

    class RecordOnly(PlainGame):
        def battle_record(self, words):
            facts = self.observe().facts_text.replace(ANCHOR, ANCHOR + "\n" + RECORD[0])
            return {"lines": RECORD, "goal": "Catch a new pokemon", "facts_text": facts}

    for record in (True, False):
        _, a = run(tmp_path / f"a{record}", Both(), TURNS, battle_record=record)
        _, b = run(tmp_path / f"b{record}", RecordOnly(), TURNS, battle_record=record)
        assert [r.prompt for r in a] == [r.prompt for r in b]
    model, records = run(tmp_path / "on", Both(), TURNS, battle_record=True, matchup_record=True)
    text = last_user_text(model.of("turn")[0])
    assert f"{ANCHOR}\n{RECORD[0]}\n{LINE}\nParty:" in text


def test_a_retried_call_is_the_same_with_the_switch_off(tmp_path):
    turns = [kb_reply(goals=["Beat Misty"]), "not json at all", kb_reply(), kb_reply()]
    plain_model, plain = run(tmp_path / "p", PlainGame(), turns)
    model, records = run(tmp_path / "m", MatchupGame(), turns)
    assert any(r.extra.get("model_calls") and len(r.extra["model_calls"]) > 1 for r in records)   # a retry ran
    assert [r.prompt for r in records] == [r.prompt for r in plain] and model.calls == plain_model.calls
    model, records = run(tmp_path / "on", MatchupGame(), turns, matchup_record=True)
    assert all(LINE in last_user_text(c) for c in model.of("turn"))         # the retry's prompt shows it too


def test_no_line_nothing_shown_but_logged(tmp_path):
    model, records = run(tmp_path / "x", MatchupGame(line=None), TURNS, matchup_record=True)
    assert all(r.extra["matchups"]["why_not"] == "no_effect_message" and not r.extra["matchups"]["rendered"]
               for r in records)
    _, plain = run(tmp_path / "p", PlainGame(), TURNS, matchup_record=True)
    assert [r.prompt for r in records] == [r.prompt for r in plain]
