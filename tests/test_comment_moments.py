"""WP8.23: under ``character``, a sheet over the cap is asked for once more and then cut fairly across its parts,
and comments come at moments: the comment field is a rule, only the examples that show a moment carry a comment,
the recent turns show a comment as 'You said', and ``[character] min_gap`` holds back a comment that comes too
soon after the last one outside a moment. A fake game and scripted models only."""
from __future__ import annotations

import dataclasses
import json

from harness.core.character import write_sheet
from harness.core.config import CharacterConfig, ConfigError, parse_config
from harness.core.memory import HistoryEntry, cut_sheet, estimate_tokens, sheet_words
from harness.core.model_client import ModelError
from harness.core.prompt import _history_line
from tests.test_character import SHEET, CharacterModel, body, play, records, user_text
from tests.test_character_memory import SAID, MomentGame
from tests.test_loop import CorridorGame

# Haiku 5.5's raw sheet of Dec 3, 2026 (runs/20261203-195752_anthropic-claude-haiku-5.5_resume_full, character.jsonl):
# 218 words and about 289 tokens against "under 100 words" and a cap of 200 tokens. Cut before WP8.23 to
# "Who: I grew up in a mining town where the..." and "Moves: When a new person stands in my way...".
HAIKU_RAW = (
    "Who: I grew up in a mining town where the gravel paths outnumbered the paved ones, and I still carry my "
    "grandfather's cracked pocket watch, which I wind every morning before I go out. I play because I like finding "
    "out what a place is hiding before anyone tells me.\n\n"
    "Disposition: Curious and stubborn, with a habit of pushing past a closed door to see what's behind it, which "
    "sometimes lands me in trouble I could have skipped.\n\n"
    "Moves: When a new person stands in my way, I greet them and ask one question before deciding whether they are "
    "friend or obstacle. When I find something new, such as a path, a ledge or an item, I check every direction "
    "twice before I move on.\n\n"
    "Pressure: When I lose, I retrace the last few steps and try again slower. When I am stuck, I walk away from "
    "the problem and come back to it. When someone on my side is hurt, I stop and tend to them before anything "
    "else.\n\n"
    "Limits: I never talk about my family's debts.\n\n"
    "Voice: Measured and a little dry, with short sentences that often end on a question. I joke about my own "
    "clumsiness more than anyone else's. Example line: \"Well, that rock was not in my plans, but neither was the "
    "watch.\""
)
WHO_FIRST = ("Who: I grew up in a mining town where the gravel paths outnumbered the paved ones, and I still carry my "
             "grandfather's cracked pocket watch, which I wind every morning before I go out.")
MOVES_FIRST = ("Moves: When a new person stands in my way, I greet them and ask one question before deciding whether "
               "they are friend or obstacle.")
SHORT = """Who: A miner's kid with her grandfather's cracked pocket watch.
Disposition: Curious and stubborn; pushes past closed doors.
Moves: When I meet someone, I ask one question. When I find something new, I look twice.
Pressure: When I lose, I go back slower.
Voice: Dry, short sentences, often a question."""


# --------------------------------------------------------------------------
# 1: the fair cut
# --------------------------------------------------------------------------


def test_haikus_sheet_keeps_every_parts_first_sentence_whole():
    kept, cut = cut_sheet(HAIKU_RAW, 200)
    lines = kept.splitlines()
    assert cut and estimate_tokens(kept) <= 200
    assert [line.split(":")[0] for line in lines] == ["Who", "Disposition", "Moves", "Pressure", "Limits", "Voice"]
    assert lines[0] == WHO_FIRST and lines[2] == MOVES_FIRST   # the parts the old cut broke
    assert "..." not in kept
    for line in lines:   # only whole sentences of the raw sheet, in order, from each part's start
        assert line in HAIKU_RAW and line[-1] in ".!?\""
    assert lines[5].startswith("Voice: Measured and a little dry, with short sentences that often end on a question.")


def test_a_sheet_under_the_cap_is_kept_whole():
    assert cut_sheet(SHORT, 200) == (SHORT, False)


def test_the_longest_part_loses_its_last_sentence_first():
    sheet = ("A: One. Two. Three. Four is a long sentence that goes on and on and on.\n"
             "B: Short one. Short two.")
    kept, cut = cut_sheet(sheet, (len(sheet) - 30) // 4)
    assert cut and kept == "A: One. Two. Three.\nB: Short one. Short two."


def test_an_abbreviation_does_not_end_a_sentence():
    sheet = "Who: I carry tools, e.g. a hammer and a lamp. I like caves.\nVoice: Plain."
    kept, _ = cut_sheet(sheet, (len(sheet) - 5) // 4)
    assert kept.splitlines()[0] == "Who: I carry tools, e.g. a hammer and a lamp."


def test_only_a_first_sentence_alone_over_the_cap_is_cut_inside():
    alone = "Who: " + ", ".join(f"thing{i}" for i in range(80)) + ".\nVoice: Plain."
    kept, cut = cut_sheet(alone, 40)
    assert cut and kept.splitlines()[0].endswith("...") and estimate_tokens(kept) <= 40
    # first sentences that fit one by one but not together: whole parts go from the end, none is cut inside
    parts = "\n".join(f"P{i}: " + "word " * 20 + "end." for i in range(6))
    kept, cut = cut_sheet(parts, 100)
    assert cut and "..." not in kept and all(line.endswith("end.") for line in kept.splitlines())
    assert kept.splitlines()[0].startswith("P0:") and len(kept.splitlines()) < 6


# --------------------------------------------------------------------------
# 2: the sheet call asks once more when the sheet is too long
# --------------------------------------------------------------------------


def test_a_long_sheet_is_asked_for_again_with_its_length():
    model = CharacterModel(sheets=[HAIKU_RAW, SHORT])
    outcome = write_sheet(model, CharacterConfig(), seed_for=lambda a: 1000 + a)
    assert outcome.sheet == SHORT and outcome.failure is None
    assert [c["seed"] for c in model.calls] == [1000, 1001]
    ask = model.calls[1]["messages"]
    assert ask[-2] == {"role": "assistant", "content": HAIKU_RAW}   # the same conversation
    assert ask[-1]["content"].startswith(f"That sheet is {sheet_words(HAIKU_RAW)} words long")
    assert "under 100 words" in ask[-1]["content"]
    info = outcome.info
    assert info["length_retry"] == {"words": 218, "limit": 100, "retry_words": sheet_words(SHORT), "kept": "retry"}
    assert info["attempts"] == [{"raw": HAIKU_RAW, "invalid_reason": "too_long", "words": 218, "truncated": False}]
    assert info["raw"] == SHORT and info["invalid_reason"] is None


def test_a_sheet_within_the_cap_takes_one_call():
    model = CharacterModel(sheets=[SHEET])
    outcome = write_sheet(model, CharacterConfig(), seed_for=lambda a: 1000 + a)
    assert outcome.sheet == SHEET and len(model.calls) == 1 and "length_retry" not in outcome.info


def test_a_retry_that_is_still_long_keeps_the_shorter_and_is_cut_fairly(tmp_path):
    longer = HAIKU_RAW + "\nExtra: " + "More words here. " * 10
    model = CharacterModel(sheets=[HAIKU_RAW, longer])
    outcome = write_sheet(model, CharacterConfig(), seed_for=lambda a: a)
    assert outcome.sheet.startswith("Who: I grew up") and outcome.info["length_retry"]["kept"] == "first"
    # through the loop: the retry is logged and the kept sheet is cut fairly
    model = CharacterModel(sheets=[HAIKU_RAW, HAIKU_RAW], turns=[body(comment=None)])
    _, _, trial = play(tmp_path, model, budget=1)
    line = json.loads((trial.path / "character.jsonl").read_text().splitlines()[0])
    assert line["length_retry"]["words"] == 218 and line["cut"] is True
    assert line["text"].splitlines()[0] == WHO_FIRST and line["text"].splitlines()[2] == MOVES_FIRST
    assert len([c for c in model.calls if c["kind"] == "sheet"]) == 2
    assert WHO_FIRST in user_text(model.of("turn")[0])


def test_a_retry_that_fails_keeps_the_first_sheet():
    for second, why in (("ok", "too_short"), (ModelError("connection", "down"), "connection")):
        model = CharacterModel(sheets=[HAIKU_RAW, second])
        outcome = write_sheet(model, CharacterConfig(), seed_for=lambda a: a)
        assert outcome.sheet is not None and outcome.sheet.startswith("Who: I grew up") and outcome.failure is None
        retry = outcome.info["length_retry"]
        assert retry["kept"] == "first" and why in retry["retry_failed"]


def test_an_unusable_first_reply_then_a_long_sheet_makes_no_third_call():
    model = CharacterModel(sheets=["ok", HAIKU_RAW])
    outcome = write_sheet(model, CharacterConfig(), seed_for=lambda a: a)
    assert len(model.calls) == 2 and outcome.sheet.startswith("Who: I grew up") and "length_retry" not in outcome.info


# --------------------------------------------------------------------------
# 3: the recent turns say "You said"
# --------------------------------------------------------------------------


def test_the_history_line_labels():
    entry = HistoryEntry(turn=4, requested=(), executed=(), stop_event=None, feedback="Moved.", comment="Nice hall.")
    assert _history_line(entry, True, True).endswith('Your comment: "Nice hall."')
    assert _history_line(entry, True, True, label="You said").endswith('You said: "Nice hall."')
    again = dataclasses.replace(entry, comment_repeat=3)
    assert _history_line(again, True, True, label="You said").endswith("You said: (the same as turn 3)")
    assert _history_line(again, True, True).endswith("Your comment: (the same comment as turn 3)")


# --------------------------------------------------------------------------
# 4: [character] min_gap
# --------------------------------------------------------------------------


def test_min_gap_config():
    assert CharacterConfig().min_gap == 3
    assert parse_config({"character": {"min_gap": 0}}).character.min_gap == 0
    try:
        parse_config({"character": {"min_gap": -1}})
    except ConfigError:
        pass
    else:
        raise AssertionError("a negative min_gap is refused")


class Watcher:
    def __init__(self):
        self.events = []

    def __call__(self, name, data):
        self.events.append((name, data))

    def comments(self):
        return [(d.get("turn"), d.get("comment")) for n, d in self.events if n == "reply" and "invalid_reason" in d
                and d.get("invalid_reason") is None]


def test_a_comment_every_turn_is_shown_every_third_turn(tmp_path):
    watcher = Watcher()
    model = CharacterModel(turns=[body(comment=c) for c in SAID])
    _, _, trial = play(tmp_path, model, budget=6, character={"min_gap": 3}, observer=watcher)
    recs = records(trial)
    held = {r.turn: r.extra["comment"].get("held") for r in recs}
    assert held == {1: None, 2: 1, 3: 1, 4: None, 5: 4, 6: 4}
    assert all(r.extra["comment"]["text"] == SAID[r.turn - 1] for r in recs)   # every comment is logged
    shown = [c for _, c in watcher.comments()]
    assert shown == [SAID[0], None, None, SAID[3], None, None]
    turn6 = user_text(model.of("turn")[5])
    assert f'You said: "{SAID[0]}"' in turn6 and f'You said: "{SAID[3]}"' in turn6
    assert SAID[1] not in turn6 and SAID[4] not in turn6   # a held comment is not shown back
    said = json.loads(trial.knowledge_path.read_text())["said"]["Corridor"]
    assert [s["turn"] for s in said] == [1, 4]
    assert all("reworded" not in r.extra["comment"] for r in recs)


def test_a_moment_or_a_change_of_goals_is_never_held(tmp_path):
    talk = "a conversation just ended"
    turns = [body(comment=SAID[0]), body(comment=SAID[1]), body(comment=SAID[2], goals=["Find the end"]),
             body(comment=SAID[3]), body(comment=SAID[4])]
    _, _, trial = play(tmp_path, CharacterModel(turns=turns), budget=5, game=MomentGame({1: talk}),
                       character={"min_gap": 3})
    held = {r.turn: r.extra["comment"].get("held") for r in records(trial)}
    # turn 2 answers the moment, turn 3 changes the goals; 4 and 5 come within 3 turns of turn 3
    assert held == {1: None, 2: None, 3: None, 4: 3, 5: 3}


def test_a_new_place_is_never_held(tmp_path):
    class Rooms(CorridorGame):
        def observe(self):
            return dataclasses.replace(super().observe(), location="Hall" if self.x >= 1 else "Corridor")

    _, _, trial = play(tmp_path, CharacterModel(turns=[body(comment=c) for c in SAID[:3]]), budget=3,
                       game=Rooms(20), character={"min_gap": 3})
    held = {r.turn: r.extra["comment"].get("held") for r in records(trial)}
    assert held == {1: None, 2: None, 3: 2}   # turn 2's prompt was the first in the Hall


def test_min_gap_0_and_the_switch_off_hold_nothing(tmp_path):
    for name, kw in (("zero", {"character": {"min_gap": 0}}), ("off", {"on": False, "character": {"min_gap": 3}})):
        _, _, trial = play(tmp_path / name, CharacterModel(turns=[body(comment=c) for c in SAID[:4]]), budget=4, **kw)
        assert all("held" not in (r.extra.get("comment") or {}) for r in records(trial))


def test_the_viewer_skips_a_held_comment():
    from types import SimpleNamespace

    from harness.live.viewer import _comment
    assert _comment(SimpleNamespace(extra={"comment": {"text": "Hi.", "held": 4}})) == ""
    assert _comment(SimpleNamespace(extra={"comment": {"text": "Hi."}})) == "Hi."
