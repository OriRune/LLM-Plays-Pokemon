"""WP8.22: a character that remembers what it said. Under ``character``: its own comments in the recent turns,
"What you said here before" (kept in the knowledge base, so checkpoints and resumes carry it), examples with
comments of their own, an optional comment with an invitation after quiet turns, a flag on a comment that
rewords a recent one, no second name on the sheet, and a sheet cut at a whole sentence. Nothing of this without
the switch. A fake game and scripted models only."""
from __future__ import annotations

import dataclasses
import json
import re

from harness.core.config import CharacterConfig, Config, HelpConfig, comments_in_history, parse_config
from harness.core.loop import (COMMENT_INVITE, COMMENT_MISSING, COMMENT_REWORDED, MOMENT_ASK, MOMENT_MISSED,
                               SAME_OPENER, opening_word)
from harness.core.memory import MAX_SAID_PER_PLACE, CharacterSheet, KnowledgeBase, cut_sheet, drop_name_lines
from harness.core.prompt import SAID_HERE_LINE, SAID_HERE_TITLE, rules_text
from harness.core.runlog import read_trial
from harness.core.runner import resume_run, run_scenario
from harness.core.saves import resolve_source
from tests.test_character import (
    HELP_ON,
    SHEET,
    CharacterModel,
    body,
    play,
    records,
    user_text,
)
from tests.test_loop import CorridorGame
from tests.test_prompt import ADAPTER_TEXT
from tests.test_resume import Factory

# Six comments with no words in common to speak of, so none rewords another.
SAID = [
    "Ha! A corridor! Let's see where it goes!",
    "Purple walls everywhere, how odd.",
    "My boots squeak on this shiny floor.",
    "Somebody painted stars on the ceiling!",
    "A draft blows from the far end.",
    "I can hear water dripping somewhere.",
]


def said_turns():
    return [body(comment=c) for c in SAID]


def section(text: str) -> str | None:
    m = re.search(r"## What you said here before\n(.*?)(?:\n\n## |\Z)", text, re.S)
    return m.group(1) if m else None


# --------------------------------------------------------------------------
# A: the comments in the recent turns
# --------------------------------------------------------------------------


def test_under_character_the_comments_are_in_the_recent_turns_by_default(tmp_path):
    cfg = parse_config({"help": {**HELP_ON}})
    assert comments_in_history(cfg) and not cfg.prompt.comments_in_history
    off = parse_config({"help": {**HELP_ON}, "character": {"comments_in_history": False}})
    assert not comments_in_history(off)
    plain = parse_config({"help": {**HELP_ON, "character": False}})
    assert not comments_in_history(plain)   # no change without the switch
    model = CharacterModel(turns=said_turns())
    play(tmp_path, model, budget=3)
    assert f'You said: "{SAID[0]}"' in user_text(model.of("turn")[1])   # 'Your comment' before WP8.23
    model_off = CharacterModel(turns=said_turns())
    play(tmp_path / "off", model_off, budget=3, on=False)
    assert "Your comment:" not in user_text(model_off.of("turn")[1])
    assert "You said:" not in user_text(model_off.of("turn")[1])


def test_character_comments_in_history_false_hides_them(tmp_path):
    model = CharacterModel(turns=said_turns())
    play(tmp_path, model, budget=3, character={"comments_in_history": False})
    assert "Your comment:" not in user_text(model.of("turn")[2])
    assert "Your recent comments are listed" not in model.of("turn")[0]["messages"][0]["content"]


# --------------------------------------------------------------------------
# B: what you said here before
# --------------------------------------------------------------------------


def test_older_comments_in_this_place_are_shown_newest_first_and_logged(tmp_path):
    model = CharacterModel(turns=said_turns())
    _, _, trial = play(tmp_path, model, budget=6, prompt={"history_length": 2})
    turn6 = user_text(model.of("turn")[5])
    lines = section(turn6).splitlines()
    assert lines[0] == SAID_HERE_LINE
    # turns 4 and 5 are in the recent turns with their comments; 3, 2, 1 here, newest first
    # each with what its reply asked for, which ran right after it (WP8.66)
    assert lines[1:] == [f'- 3 turns ago: "{SAID[2]}" (then you asked RIGHT)',
                         f'- 4 turns ago: "{SAID[1]}" (then you asked RIGHT)',
                         f'- 5 turns ago: "{SAID[0]}" (then you asked RIGHT)']
    assert turn6.index("## Your character") < turn6.index(f"## {SAID_HERE_TITLE}") < turn6.index("## Recent turns")
    recs = records(trial)
    assert recs[5].extra["said_here"] == [{"turn": 3, "text": SAID[2], "asked": "RIGHT"},
                                          {"turn": 2, "text": SAID[1], "asked": "RIGHT"},
                                          {"turn": 1, "text": SAID[0], "asked": "RIGHT"}]
    assert section(user_text(model.of("turn")[2])) is None and "said_here" not in recs[2].extra  # turns 1, 2 listed
    assert f'"{SAID[0]}"' in section(user_text(model.of("turn")[3]))
    said = json.loads(trial.knowledge_path.read_text())["said"]["Corridor"]
    assert [s["turn"] for s in said] == [1, 2, 3, 4, 5, 6]


def test_not_shown_without_the_switch_or_without_the_facts(tmp_path):
    model = CharacterModel(turns=said_turns())
    _, _, trial = play(tmp_path, model, budget=5, on=False, prompt={"history_length": 2})
    assert all(section(user_text(c)) is None for c in model.of("turn"))
    assert not trial.knowledge_path.exists() or "said" not in json.loads(trial.knowledge_path.read_text())
    assert all("said_here" not in r.extra for r in records(trial))
    blind = CharacterModel(turns=said_turns())
    play(tmp_path / "blind", blind, budget=5, prompt={"history_length": 2}, extra_help={"ram_facts": False})
    assert all(section(user_text(c)) is None for c in blind.of("turn"))   # the place is read from RAM


def test_said_here_0_shows_none(tmp_path):
    model = CharacterModel(turns=said_turns())
    play(tmp_path, model, budget=5, prompt={"history_length": 2}, character={"said_here": 0})
    assert all(section(user_text(c)) is None for c in model.of("turn"))


def resume_config(tmp_path, runs="runs", history=2):
    help_ = {**HELP_ON, "reflection": False}
    values = {"runs_dir": str(tmp_path / runs), "scenario": "c1_walk", "trials": 1, "base_seed": 100, "checkpoint_interval": 2}
    return parse_config({"run": values, "help": help_, "prompt": {"history_length": history},
                         "character": {"min_gap": 0}}, base_dir=tmp_path)


def test_checkpoints_and_resumes_carry_what_was_said(tmp_path):
    turns = [body(comment=c, actions=[{"button": "A"}]) for c in SAID[:4]]
    outcome = run_scenario(resume_config(tmp_path), Factory(length=9), CharacterModel(turns=turns), budget_turns=4,
                           check_model=False)
    trial_dir = outcome.run_dir / "trial_1"
    sidecar = json.loads((trial_dir / "checkpoints" / "turn_000004.state.knowledge.json").read_text())
    assert [s["text"] for s in sidecar["said"]["Corridor"]] == SAID[:4]
    again = CharacterModel(turns=[body(comment=SAID[4], actions=[{"button": "A"}])])
    cfg = resume_config(tmp_path, runs="runs2")
    cp = resolve_source(str(trial_dir / "checkpoints" / "turn_000004.state"), cfg.run.saves_dir)
    resumed = resume_run(cfg, Factory(length=9), again, cp, budget_turns=1, report=lambda line: None, check_model=False)
    # the resumed history is empty, so the newest three are shown
    lines = section(user_text(again.of("turn")[0])).splitlines()[1:]
    assert lines == [f'- 1 turn ago: "{SAID[3]}" (then you asked A)', f'- 2 turns ago: "{SAID[2]}" (then you asked A)',
                     f'- 3 turns ago: "{SAID[1]}" (then you asked A)']
    rec = read_trial(resumed.run_dir / "trial_1").records[0]
    assert rec.turn == 5 and [s["turn"] for s in rec.extra["said_here"]] == [4, 3, 2]


def test_the_store_keeps_places_apart_skips_a_repeat_and_loads_old_files(tmp_path):
    path = tmp_path / "knowledge.json"
    path.write_text(json.dumps({"v": 1, "goals": [], "entries": []}))
    kb = KnowledgeBase.load(path)
    assert kb.said_in("Town") == ()
    kb.path = path
    assert kb.note_said(1, "Town", "Nice town.") and kb.note_said(2, "Gym", "Big gym.")
    assert not kb.note_said(3, "Town", "nice TOWN")   # the same words as the place's newest
    assert not kb.note_said(4, None, "Nowhere.") and not kb.note_said(5, "Town", "  ")
    for t in range(10, 10 + MAX_SAID_PER_PLACE + 5):
        kb.note_said(t, "Town", f"Remark number {t}.")
    again = KnowledgeBase.load(path)
    assert len(again.said_in("Town")) == MAX_SAID_PER_PLACE and again.said_in("Gym")[0].text == "Big gym."
    assert again.said_in("Town")[-1].turn == 10 + MAX_SAID_PER_PLACE + 4


# --------------------------------------------------------------------------
# C: the examples
# --------------------------------------------------------------------------


def test_each_example_has_its_own_comment_or_none():
    text = rules_text(False, ADAPTER_TEXT, knowledge=True, commentary=True, side_goals=True, pathfinder=True,
                      facts=True, place_notes=True, menu_choice=True, character=True, comments_shown=True)
    examples = [json.loads(line) for line in text.splitlines() if line.startswith('{"')]
    assert len(examples) == 6
    said = [e["comment"] for e in examples if e.get("comment")]
    # WP8.23: only the examples that show a moment the field lists (a conversation that ended, someone new)
    assert len(said) == 2 and len(set(said)) == 2 and "I like this place more and more." not in said
    commented = [e["reasoning"] for e in examples if e.get("comment")]
    assert commented[0].startswith("The woman in the blue house") and commented[1].startswith("The man by the fence")
    plain = [e for e in examples if not e.get("comment")]
    assert plain[0]["reasoning"].startswith("The way ahead is open")   # plain walking carries none
    assert any("go_to" in json.dumps(e) for e in plain) and any("choose" in json.dumps(e) for e in plain)
    assert "more and more" not in rules_text(False, ADAPTER_TEXT, knowledge=True, commentary=True)
    # without the switch the first example keeps its comment, as before
    plain_text = rules_text(False, ADAPTER_TEXT, knowledge=True, commentary=True)
    assert json.loads(next(line for line in plain_text.splitlines() if line.startswith('{"')))["comment"]


def test_the_field_is_a_rule_that_names_the_moments():
    text = rules_text(False, ADAPTER_TEXT, knowledge=True, commentary=True, character=True)
    # WP8.23: an obligation, not a permission (the user's persona guide)
    assert '"comment": optional.' not in text and "Write a comment only on a turn when" in text
    assert 'On every other turn leave "comment" out' in text and "never a copy of an earlier one" in text
    assert "a conversation ended" in text and "the result of your last action asks for a comment" in text
    assert "required" not in text and "You said" not in text   # the comments are not shown back here
    shown = rules_text(False, ADAPTER_TEXT, knowledge=True, commentary=True, character=True, comments_shown=True)
    assert shown.count('after "You said"') == 1


# --------------------------------------------------------------------------
# The quiet turns' invitation and the rewording flag
# --------------------------------------------------------------------------


def test_after_quiet_turns_one_invitation(tmp_path):
    model = CharacterModel(turns=[body(comment=None)])
    _, _, trial = play(tmp_path, model, budget=8, character={"quiet_turns": 3})
    recs = records(trial)
    assert [r.turn for r in recs if "comment_invite" in r.extra] == [3, 6]
    invite = COMMENT_INVITE.format(n=3)
    shown = [i + 1 for i, c in enumerate(model.of("turn")) if invite in user_text(c)]
    assert shown == [4, 7]
    assert all(COMMENT_MISSING not in user_text(c) for c in model.of("turn"))
    never = CharacterModel(turns=[body(comment=None)])
    _, _, quiet = play(tmp_path / "never", never, budget=5, character={"quiet_turns": 0})
    assert all("comment_invite" not in r.extra for r in records(quiet))


def test_a_comment_after_quiet_turns_starts_the_count_again(tmp_path):
    turns = [body(comment=None), body(comment=None), body(comment=SAID[0]), body(comment=None), body(comment=None),
             body(comment=None)]
    _, _, trial = play(tmp_path, CharacterModel(turns=turns), budget=6, character={"quiet_turns": 3})
    assert [r.turn for r in records(trial) if "comment_invite" in r.extra] == [6]


def test_a_comment_that_rewords_a_recent_one_is_flagged_and_told(tmp_path):
    turns = [body(comment="This guy keeps repeating the same advice! I've heard it four times now."),
             body(comment="Purple walls everywhere, how odd."),
             body(comment="This guy keeps repeating the same advice! I've heard it five times now."),
             body(comment="A draft blows from the far end.")]
    model = CharacterModel(turns=turns)
    _, _, trial = play(tmp_path, model, budget=4)
    recs = records(trial)
    assert recs[2].extra["comment"]["reworded"] == 1 and "reworded" not in recs[1].extra["comment"]
    assert COMMENT_REWORDED.format(turn=1) in user_text(model.of("turn")[3])
    assert "reworded" not in recs[3].extra["comment"]
    off = CharacterModel(turns=turns)
    _, _, plain = play(tmp_path / "off", off, budget=4, on=False)
    assert all("reworded" not in r.extra.get("comment", {}) for r in records(plain))


# --------------------------------------------------------------------------
# The sheet: no second name, a whole sentence at the cut
# --------------------------------------------------------------------------


def test_a_name_line_is_dropped_and_logged(tmp_path):
    model = CharacterModel(sheets=["Name: Jax\n" + SHEET])
    _, _, trial = play(tmp_path, model, budget=1)
    info = records(trial)[0].extra["character_sheet"]
    assert info["text"] == SHEET and info["name_dropped"] == ["Name: Jax"]
    assert info["change"]["dropped"] == ["Name: Jax"]
    assert "Jax" not in user_text(model.of("turn")[0])
    line = json.loads((trial.path / "character.jsonl").read_text().splitlines()[0])
    assert line["name_dropped"] == ["Name: Jax"]
    # a sheet kept before WP8.22 loses it on load
    old = CharacterSheet.from_json({"text": "Name: Jax\n" + SHEET, "turn": 455})
    assert old.text == SHEET
    assert drop_name_lines("Character name: Bo\nTraits: shy") == ("Traits: shy", ["Character name: Bo"])
    assert drop_name_lines("Traits: names things\nLikes: nicknames: none")[1] == []


HAIKU_RAW = """Traits: bold, curious, sociable, keeps fighting when things turn bad
Likes: creatures with fiery or bright colours, sturdy rock-type or steel-type designs, mountain paths and cave climbs, rivals who challenge you, powers that hit hard
Dislikes: long grinding sessions with no reward, mazes that repeat the same rooms
Backstory: A trainer raised on stories of mountain trails who wants to see every ridge and cave before settling down. Playing is how they test their nerve against strangers and stone alike.
Voice: Warm, eager, a little boastful. "Right, that rock's not moving itself, so let's see who blinks first!\""""


def test_a_sheet_over_the_cap_is_cut_at_a_whole_sentence():
    kept, cut = cut_sheet(HAIKU_RAW, 150)
    assert cut and len(kept) <= 600
    backstory = next(line for line in kept.splitlines() if line.startswith("Backstory"))
    assert backstory.endswith("before settling down.") and "strange" not in kept
    assert kept.splitlines()[-1] == HAIKU_RAW.splitlines()[-1]   # the voice is whole
    # a line with no sentence end is cut at a clause, never mid-word
    long_likes = "Likes: " + ", ".join(f"thing{i}" for i in range(80))
    kept, cut = cut_sheet("Traits: bold\n" + long_likes, 40)
    assert cut and kept.splitlines()[1].endswith("...") and re.search(r"thing\d+\.\.\.$", kept)


def test_the_sheet_prompt_asks_for_no_name_and_fewer_words():
    from harness.core.character import sheet_rules
    rules = sheet_rules(CharacterConfig())
    assert "write no Name line" in rules and "under 100 words" in rules


def test_config_defaults():
    c = CharacterConfig()
    assert (c.comments_in_history, c.said_here, c.quiet_turns) == (True, 3, 15)
    assert not comments_in_history(Config(help=HelpConfig(preset="baseline", notes=False, knowledge_base=True,
                                                          commentary=True)))


# --------------------------------------------------------------------------
# Moments (ActResult.moment) and the opening word
# --------------------------------------------------------------------------


class MomentGame(CorridorGame):
    """The corridor, whose acts on the turns in ``moments`` end on a moment."""

    def __init__(self, moments, length=20):
        super().__init__(length)
        self.moments = dict(moments)
        self.acts = 0

    def act(self, presses, *, auto_advance_text=False):
        self.acts += 1
        result = super().act(presses, auto_advance_text=auto_advance_text)
        return dataclasses.replace(result, moment=self.moments.get(self.acts))


def test_a_moment_asks_for_a_comment_next_turn_and_a_missed_one_is_told(tmp_path):
    talk = "a conversation just ended"
    game = MomentGame({1: talk, 3: talk})
    turns = [body(comment=SAID[0]), body(comment=SAID[1]), body(comment=SAID[2]), body(comment=None), None]
    model = CharacterModel(turns=turns)
    _, _, trial = play(tmp_path, model, budget=5, game=game)
    recs = records(trial)
    ask = MOMENT_ASK.format(moment=talk)
    assert [r.extra.get("moment") for r in recs] == [talk, None, talk, None, None]
    assert [i + 1 for i, c in enumerate(model.of("turn")) if ask in user_text(c)] == [2, 4]
    assert recs[1].extra["moment_asked"] == talk and "moment_missed" not in recs[1].extra   # it commented
    assert recs[3].extra["moment_missed"] == talk
    assert MOMENT_MISSED.format(moment=talk) in user_text(model.of("turn")[4])
    off = CharacterModel(turns=turns)
    _, _, plain = play(tmp_path / "off", off, budget=5, game=MomentGame({1: talk, 3: talk}), on=False)
    assert [r.extra.get("moment") for r in records(plain)] == [talk, None, talk, None, None]   # logged
    assert all(ask not in user_text(c) for c in off.of("turn"))
    assert all("moment_asked" not in r.extra and "moment_missed" not in r.extra for r in records(plain))


def test_two_comments_in_a_row_that_open_with_the_same_word_are_flagged(tmp_path):
    assert opening_word('"Right," she said.') == "right" and opening_word("I'm here.") == "i'm"
    turns = [body(comment="Right, a corridor of purple stone."), body(comment="Right, my boots squeak loudly."),
             body(comment="Somebody painted stars up there."), body(comment="Stars again? No, those are lamps.")]
    model = CharacterModel(turns=turns)
    _, _, trial = play(tmp_path, model, budget=4)
    recs = records(trial)
    assert recs[1].extra["comment"]["same_opener"] == "right"
    assert "same_opener" not in recs[2].extra["comment"] and "same_opener" not in recs[3].extra["comment"]
    assert SAME_OPENER.format(word="right") in user_text(model.of("turn")[2])
    off = CharacterModel(turns=turns)
    _, _, plain = play(tmp_path / "off", off, budget=4, on=False)
    assert all("same_opener" not in r.extra.get("comment", {}) for r in records(plain))
