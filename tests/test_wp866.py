"""WP8.66: a monologue that fits the play (switch ``character``). The comment is listed after ``reasoning`` and
``actions`` in the rules, the schema and the examples, so the line is written once the actions are chosen; the
rule asks it to carry on from what was said before and to say so in character when the play turns from it;
"What you said here before" shows what each older line's reply asked for; ``tools/monologue_check.py`` screens
logs for lines the play did not keep. ``commentary`` without ``character`` is unchanged. No emulator, no model."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from harness.core.memory import KnowledgeBase, SaidComment
from harness.core.prompt import said_here_section, rules_text
from harness.core.reply import parse_reply, reply_schema
from tests.test_prompt import ADAPTER_TEXT

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import monologue_check as mono  # noqa: E402

ALL = dict(knowledge=True, commentary=True, side_goals=True, pathfinder=True, menu_choice=True, naming=True,
           place_notes=True, walk_around=True, comments_shown=True)


def _example_lines(text: str) -> list[dict]:
    return [json.loads(line) for line in text.splitlines() if line.startswith('{"')]


# --------------------------------------------------------------------------
# The order: after the actions under character, first without it
# --------------------------------------------------------------------------

def test_under_character_the_comment_field_comes_after_the_actions_and_their_items():
    text = rules_text(False, ADAPTER_TEXT, character=True, **ALL)
    comment = text.index('\n- "comment":')
    assert text.index('\n- "reasoning":') < text.index('\n- "actions":') < comment
    for item in ('{"walk_to": [x, y]}', '{"choose": "NAME"}', '{"type": "NAME"}'):   # the actions' own items first
        assert text.index("An item can also be " + item) < comment
    assert comment < text.index('\n- "goals":')


def test_without_character_the_comment_field_still_comes_first():
    text = rules_text(False, ADAPTER_TEXT, **ALL)
    assert text.index('\n- "comment":') < text.index('\n- "reasoning":')
    first = _example_lines(text)[0]
    assert list(first)[0] == "comment"   # the commentary example is unchanged


def test_every_example_comment_follows_the_actions_list():
    text = rules_text(False, ADAPTER_TEXT, character=True, **ALL)
    with_comment = [e for e in _example_lines(text) if "comment" in e]
    assert len(with_comment) == 2   # the talk in the blue house and the man by the fence (WP8.23)
    for example in with_comment:
        keys = list(example)
        assert keys.index("reasoning") < keys.index("actions") == keys.index("comment") - 1
    assert '{"comment"' not in text


def test_the_rule_asks_the_line_to_fit_the_play_and_say_so_when_it_turns():
    text = rules_text(False, ADAPTER_TEXT, knowledge=True, commentary=True, character=True)
    assert 'written after "reasoning" and "actions": it is how your character sees what you do in this answer' in text
    assert "carries on from what you said before" in text
    assert "(a vow, a plan, a grudge), say so in your character's voice" in text
    assert "never as if the earlier line was not said" in text
    assert "Your character colours your words; it never makes you choose a worse action." in text
    assert "You said" not in text   # still only with comments_shown (WP8.23)
    assert "carries on from" not in rules_text(False, ADAPTER_TEXT, knowledge=True, commentary=True)


def test_the_schema_lists_the_comment_after_the_actions_only_under_character():
    on = reply_schema(knowledge=True, commentary=True, character=True, pathfinder=True)
    assert list(on["properties"])[:3] == ["reasoning", "actions", "comment"]
    assert on["required"] == ["reasoning", "actions"]   # optional: comments only at moments (WP8.23)
    off = reply_schema(knowledge=True, commentary=True, pathfinder=True)
    assert list(off["properties"])[0] == "comment" and off["required"] == ["reasoning", "actions"]


def test_the_parser_takes_either_order():
    first = '{"comment": "Ha!", "reasoning": "go", "actions": [{"button": "UP"}]}'
    last = '{"reasoning": "go", "actions": [{"button": "UP"}], "comment": "Ha!"}'
    for text in (first, last):
        for character in (False, True):
            parsed = parse_reply(text, knowledge=True, commentary=True, character=character)
            assert parsed.comment == "Ha!" and parsed.reasoning == "go"


# --------------------------------------------------------------------------
# What followed an older line
# --------------------------------------------------------------------------

def test_an_older_line_shows_what_its_reply_asked_for(tmp_path):
    kb = KnowledgeBase(path=tmp_path / "knowledge.json")
    assert kb.note_said(10, "Route 1", "I must avenge my partner!", "choose \"RUN\"")
    assert kb.note_said(12, "Route 1", "Back to the grass.")
    said = kb.said_in("Route 1")
    assert said[0] == SaidComment(10, "I must avenge my partner!", 'choose "RUN"') and said[1].asked == ""
    text = said_here_section(list(reversed(said)), turn=15)
    assert text.splitlines()[-2:] == ['- 3 turns ago: "Back to the grass."',
                                      '- 5 turns ago: "I must avenge my partner!" (then you asked choose "RUN")']
    again = KnowledgeBase.load(tmp_path / "knowledge.json")   # kept by the file, so by checkpoints too
    assert again.said_in("Route 1") == said
    stored = json.loads((tmp_path / "knowledge.json").read_text())["said"]["Route 1"]
    assert stored == [{"turn": 10, "text": "I must avenge my partner!", "asked": 'choose "RUN"'},
                      {"turn": 12, "text": "Back to the grass."}]


def test_a_file_from_before_loads_without_actions(tmp_path):
    path = tmp_path / "knowledge.json"
    path.write_text(json.dumps({"v": 1, "goals": [], "entries": [], "said": {"Town": [{"turn": 3, "text": "Hi."}]}}))
    assert KnowledgeBase.load(path).said_in("Town") == (SaidComment(3, "Hi.", ""),)


# --------------------------------------------------------------------------
# The log checker
# --------------------------------------------------------------------------

def rec(turn, comment=None, actions=(), feedback="", mode="battle", episode="battle 1", location="Route 1",
        seen=()):
    extra = {"episode": episode, "seen_text": list(seen)}
    if comment is not None:
        extra["comment"] = {"text": comment, "cut": False}
    return {"turn": turn, "mode": mode, "actions": [dict(a) for a in actions], "feedback": feedback,
            "facts": {"location": location}, "extra": extra}


FIGHT = [{"choose": "FIGHT"}, {"choose": "TACKLE"}]
RUN = [{"choose": "RUN"}]


def kinds(items):
    return [(f["kind"], f["where"]) for i in items for f in i["flags"]]


def test_the_checker_flags_a_vow_broken_by_running():
    same = mono.check([rec(5, "I must avenge Bulbasaur!", RUN, "Chose RUN: you got away")])
    assert kinds(same) == [("fight_then_run", "same")]
    nxt = mono.check([rec(5, "I must avenge Bulbasaur!", FIGHT, "chose TACKLE and the turn played out"),
                      rec(6, None, RUN, "Chose RUN: you got away")])
    assert kinds(nxt) == [("fight_then_run", "next")]
    item = nxt[0]
    assert (item["actions"], item["next_actions"]) == ('choose "FIGHT", choose "TACKLE"', 'choose "RUN"')
    other_battle = mono.check([rec(5, "I must avenge Bulbasaur!", FIGHT), rec(6, None, RUN, episode="battle 2")])
    assert kinds(other_battle) == []   # a RUN in the next battle breaks nothing
    kept = mono.check([rec(5, "Let's finish it!", FIGHT), rec(6, None, FIGHT)])
    assert kinds(kept) == [] and kept[0]["hits"] == ["fight"]


def test_the_checker_flags_heal_then_fight_and_catch_then_knockout():
    heal = mono.check([rec(5, "Time to heal up first.", FIGHT, "chose TACKLE and the turn played out")])
    assert kinds(heal) == [("heal_then_fight", "same")]
    healed = mono.check([rec(5, "Time to heal up first.", [{"choose": "BAG"}, {"choose": "POTION"}]),
                         rec(6, None, FIGHT)])
    assert kinds(healed) == []
    catch = mono.check([rec(5, "I'll catch it!", FIGHT, seen=["Wild PIDGEY\nfainted!"])])
    assert kinds(catch) == [("catch_then_knockout", "same")]
    thrown = mono.check([rec(5, "I'll catch it!", [{"choose": "BALL"}], seen=["RED used\nPOKé BALL!"])])
    assert kinds(thrown) == []


def test_the_checker_flags_leaving_words_with_no_leaving():
    stay = [rec(5, "Time to head out!", [{"button": "A"}], mode="overworld", episode=None, location="Gym")] + \
        [rec(t, None, [{"button": "A"}], mode="overworld", episode=None, location="Gym") for t in range(6, 10)]
    assert kinds(mono.check(stay)) == [("leave_then_stay", "next")]
    left = stay[:2] + [rec(7, None, mode="overworld", episode=None, location="Town")] + stay[3:]
    assert kinds(mono.check(left)) == []


def test_the_checker_ignores_words_that_only_look_alike():
    for words in ("I saw the rest of it.", "No little ball beside this one's health bar.", "I'll leave it be.",
                  "He keeps telling me to go to Cerulean.", "I am not walking off to Cerulean."):
        items = mono.check([rec(5, words, FIGHT, mode="overworld", episode=None, location="Gym")] +
                           [rec(t, None, mode="overworld", episode=None, location="Gym") for t in range(6, 10)])
        assert kinds(items) == [], words


def test_the_checker_reads_run_folders(tmp_path, capsys):
    run = tmp_path / "20261214-000000_m_resume_full"
    (run / "trial_1").mkdir(parents=True)
    (run / "config.toml").write_text("[help]\ncharacter = true\n")
    lines = [rec(5, "I must avenge Bulbasaur!", RUN, "you got away"), rec(6)]
    (run / "trial_1" / "turns.jsonl").write_text("".join(json.dumps(r) + "\n" for r in lines))
    other = tmp_path / "20261214-000001_m"
    other.mkdir()
    (other / "config.toml").write_text("[help]\ncharacter = false\n")
    assert mono.character_runs(tmp_path) == [run]
    out = tmp_path / "out.json"
    assert mono.main(["--character-runs", str(tmp_path), "--json", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "1 comments (1 shown), 1 with words to check, 1 flagged" in printed and "avenge" in printed
    data = json.loads(out.read_text())
    assert data["runs"][0]["counts"]["fight_then_run"] == {"same": 1, "next": 0}
