"""WP4.6: text in the history lines, a longer history while an episode lasts."""
import dataclasses

from harness.core.config import Config, HelpConfig, PromptConfig
from harness.core.interfaces import Button, Press
from harness.core.memory import History, KnowledgeBase, TranscriptTurn
from harness.core.prompt import ReflectionReason, build_reflection_prompt
from tests.test_prompt import ADAPTER_TEXT, all_text, build, entry, make_config, observation


def texty(turn, text, comment=None, **kw):
    return dataclasses.replace(entry(turn, **kw), seen_text=tuple(text), comment=comment)


def history_section(p) -> list[str]:
    body = dict(p.sections)["history"].splitlines()
    assert body[0] == "## Recent turns, oldest first"
    return body[1:]


def history_with(config, entries):
    h = History.from_config(config)
    for e in entries:
        h.add(e)
    return h


def test_history_line_carries_the_text_with_boxes_joined_and_lines_flattened(tmp_path):
    config = make_config("baseline")
    boxes = ["OAK: RED, raise your\nPOKéMON by making\nit battle.", "It has to battle\nfor it to grow."]
    (line,) = history_section(build(config, tmp_path, history=history_with(config, [texty(1, boxes)])))
    assert line.endswith('Text: "OAK: RED, raise your POKéMON by making it battle. / It has to battle for it to grow."')
    assert "Result: FEEDBACKMARK" in line and line.index("Result:") < line.index("Text:")


def test_history_text_is_hidden_without_dialog_text_and_the_line_is_as_before(tmp_path):
    for preset, switches in (("baseline", {"dialog_text": False}), ("pixels_only", {})):
        config = make_config(preset, **switches)
        p = build(config, tmp_path, history=history_with(config, [texty(1, ["SEENMARK hello"])]))
        assert "SEENMARK" not in all_text(p)
        assert history_section(p) == history_section(build(config, tmp_path, history=history_with(config, [entry(1)])))


def test_history_text_is_cut_visibly_at_the_token_cap(tmp_path):
    config = Config(help=HelpConfig(preset="baseline"), prompt=PromptConfig(history_text_tokens=5))
    h = history_with(config, [texty(1, ["x" * 15 + " tail end"])])
    (line,) = history_section(build(config, tmp_path, history=h))
    assert line.endswith('Text: "' + "x" * 15 + ' tail… (cut)"')  # 5 tokens = 20 characters
    h = history_with(config, [texty(1, ["short text"])])
    (line,) = history_section(build(config, tmp_path, history=h))
    assert line.endswith('Text: "short text"')


def test_a_repeated_text_points_to_the_first_turn_that_shows_it(tmp_path):
    config = make_config("baseline")
    h = history_with(config, [texty(5, ["Hello!"]), texty(6, ["Other."]), texty(7, ["Hello!"]), texty(8, ["Hello!"])])
    lines = history_section(build(config, tmp_path, history=h))
    assert lines[0].endswith('Text: "Hello!"') and lines[1].endswith('Text: "Other."')
    assert lines[2].endswith("Text: the same as turn 5.") and lines[3].endswith("Text: the same as turn 5.")
    # a text whose first showing fell out of the list is shown again in full
    config = Config(help=HelpConfig(preset="baseline"), prompt=PromptConfig(history_length=2, episode_history_length=2))
    h = history_with(config, [texty(5, ["Hello!"]), texty(6, ["Hello!"]), texty(7, ["Hello!"])])
    lines = history_section(build(config, tmp_path, history=h))
    assert lines[0].endswith('Text: "Hello!"') and lines[1].endswith("Text: the same as turn 6.")


def test_comment_comes_after_the_text(tmp_path):
    config = make_config("baseline", commentary=True)
    config = dataclasses.replace(config, prompt=dataclasses.replace(config.prompt, comments_in_history=True))
    h = history_with(config, [texty(1, ["He said hi."], comment="Friendly.")])
    (line,) = history_section(build(config, tmp_path, history=h))
    assert line.endswith('Text: "He said hi." Your comment: "Friendly."')


def test_a_line_with_no_text_has_no_text_part(tmp_path):
    config = make_config("baseline")
    h = history_with(config, [texty(1, []), texty(2, ["", "  "])])
    assert all("Text:" not in line for line in history_section(build(config, tmp_path, history=h)))


def test_episode_extends_the_list_and_says_what_is_not_shown(tmp_path):
    config = Config(help=HelpConfig(preset="baseline"), prompt=PromptConfig(history_length=3, episode_history_length=6))
    h = history_with(config, [dataclasses.replace(entry(t), episode="E1") for t in range(1, 10)])
    lines = history_section(build(config, tmp_path, history=h, observation=observation(episode="E1")))
    assert lines[0] == "(3 earlier turns of what is going on now not shown.)"
    assert [line.split(":")[0] for line in lines[1:]] == [f"Turn {t}" for t in range(4, 10)]
    lines = history_section(build(config, tmp_path, history=h, observation=observation(episode=None)))
    assert [line.split(":")[0] for line in lines] == ["Turn 7", "Turn 8", "Turn 9"]
    one = history_with(config, [dataclasses.replace(entry(t), episode="E1") for t in range(1, 8)])
    first = history_section(build(config, tmp_path, history=one, observation=observation(episode="E1")))[0]
    assert first.startswith("(1 earlier turn of")


def test_reflection_transcript_text_is_cut_at_the_same_cap():
    config = Config(help=HelpConfig(preset="full"), prompt=PromptConfig(history_text_tokens=5))
    turn = TranscriptTurn(1, (Press(Button.A),), (Button.A,), None, "ok", seen_text=("y" * 60,))
    p = build_reflection_prompt(config, ADAPTER_TEXT, observation(), KnowledgeBase(), [turn], ReflectionReason(event="a battle ended"))
    assert "Text shown while pressing: " + "y" * 20 + "… (cut)" in p.text
    assert "y" * 21 not in p.text
