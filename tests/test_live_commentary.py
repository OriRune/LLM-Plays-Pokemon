"""WP8.4: the comment in the watch window (live and streamed) and in the trial viewer."""
from __future__ import annotations

import json
import os

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
pygame = pytest.importorskip("pygame")

from harness.live import protocol as P  # noqa: E402
from harness.live.render import COMMENT, PANEL_W, PANEL_X, PAD, WINDOW_SIZE  # noqa: E402
from harness.live.state import LiveState  # noqa: E402
from harness.live.stream import StreamBuffer, partial_reply  # noqa: E402
from harness.live.viewer import TrialView, ViewerWindow  # noqa: E402
from tests.test_live import FIXTURES, save, shrink, stream_window, surface, synthetic_trial  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _pygame():
    pygame.display.init()
    pygame.font.init()
    yield


LOG_WIDTH = PANEL_W - 2 * PAD - 8

# ---- the stream extractor ----------------------------------------------------------


@pytest.mark.parametrize(
    "text, comment, comment_done, reasoning",
    [
        ('{"comment": "A new', "A new", False, None),  # cut in the middle of the comment
        ('{"comment": "A new place."', "A new place.", True, None),
        ('{"comment": "A new place.", "reasoning": "I go', "A new place.", True, "I go"),  # the comment comes first
        ('{"comment": "A new place.", "reasoning": "I go on.", "actions": [', "A new place.", True, "I go on."),
        ('{"reasoning": "I go on.", "actions": [{"button": "A"}], "comment": "Late', "Late", False, "I go on."),  # not first
        ('{"reasoning": "I go on."}', None, False, "I go on."),  # no comment at all
        ('{"comment": "say \\"hi\\"\\nthen \\\\ \\u00e9', "say \"hi\"\nthen \\ é", False, None),  # escapes
        ('{"comment": "abc\\', "abc", False, None),  # a lone backslash at the end
        ('{"comment": "abc\\u00e', "abc", False, None),  # an escape cut short
        ('{"comment": "x\\ud83d\\ude00 y"', "x\U0001f600 y", True, None),
        ('{"comment": null, "reasoning": "r"', None, False, "r"),  # null is no comment
        ('{"comment": 5, "reasoning": "r"', None, False, "r"),  # nor is a number
        ('{"comment"', None, False, None),
        ('{"comment":', None, False, None),
        ('```json\n{"comment": "fenced', "fenced", False, None),
    ],
)
def test_the_comment_is_read_out_of_unfinished_json(text, comment, comment_done, reasoning):
    part = partial_reply(text)
    assert (part.comment, part.comment_done, part.reasoning) == (comment, comment_done, reasoning)
    assert part.is_json


def test_a_reply_with_the_comment_first_shows_the_comment_before_the_reasoning_exists():
    buffer = StreamBuffer()
    text = '{"comment": "Something new here.", "reasoning": "I step up.", "actions": [{"button": "UP"}]}'
    seen = []
    for i in range(0, len(text), 7):
        buffer.feed("text", text[i:i + 7])
        view = buffer.view()
        seen.append((view.comment, view.reasoning))
    first_reasoning = next(i for i, (_, r) in enumerate(seen) if r)
    assert any(c == "Something new here." and not r for c, r in seen[:first_reasoning])  # comment complete, no reasoning yet
    assert all(len(b[0]) >= len(a[0]) for a, b in zip(seen, seen[1:]))  # it only grows
    assert seen[-1] == ("Something new here.", "I step up.")


def test_a_reply_without_a_comment_has_an_empty_view_comment_and_prose_is_not_a_comment():
    buffer = StreamBuffer()
    buffer.feed("text", '{"reasoning": "r", "actions": []}')
    assert buffer.view().comment == "" and buffer.view().reasoning == "r"
    prose = StreamBuffer()
    prose.feed("text", "I think I should go.")
    assert prose.view().comment == "" and prose.view().reasoning == "I think I should go."


# ---- the window's state and its log -------------------------------------------------


def start(s: LiveState, turn=5, now=100.0):
    s.apply("trial_start", dict(trial=1, scenario="s1", budget_turns=10, milestones=[]), now - 1)
    s.apply("turn_start", dict(turn=turn, mode="overworld", location="Pallet Town", dialog_text=None), now)
    s.apply("model_call", dict(turn=turn, attempt=0), now)


def test_the_comment_streams_into_the_entry_then_the_final_reply_keeps_it():
    s = LiveState()
    s.apply_hello({"model": "m", "stream": True})
    start(s)
    entry = s.log[-1]
    s.apply_delta("text", '{"comment": "A bakery I have not', 101.0)
    assert entry.stream.view().comment == "A bakery I have not" and entry.comment == ""
    s.apply("reply", dict(turn=5, attempt=0, raw="{}", thinking=None, latency_s=3.0, invalid_reason=None, comment="A bakery I have not seen.",
                          reasoning="Go in.", actions="UP x2", note=None), 103.0)
    assert entry.stream is None and entry.comment == "A bakery I have not seen." and s.comment == "A bakery I have not seen."


def test_a_reply_without_a_comment_or_an_unusable_one_leaves_no_comment():
    s = LiveState()
    start(s)
    s.apply("reply", dict(turn=5, attempt=0, raw="{}", thinking=None, latency_s=1, invalid_reason=None, reasoning="r", actions="A"), 101.0)
    assert s.log[-1].comment == "" and s.comment == ""
    s.apply("reply", dict(turn=5, attempt=1, raw="x", thinking=None, latency_s=1, invalid_reason="not json", comment="ignored"), 102.0)
    assert s.log[-1].comment == "" and s.comment == ""


def test_the_log_entry_puts_the_comment_under_the_title_in_its_own_colour_and_wraps_it():
    window = stream_window()
    s = window.state
    s.apply("turn_start", dict(turn=44, mode="overworld", location="Pallet Town", dialog_text=None), 100.0)
    s.apply("model_call", dict(turn=44, attempt=0), 100.0)
    long = ("This is a brand new kind of room and I have no idea what half of these objects are for, but the one by the window looks "
            "important, so I will go and look at it before anything else.")
    s.apply("reply", dict(turn=44, attempt=0, raw="{}", thinking="hmm", latency_s=2.0, invalid_reason=None, comment=long,
                          reasoning="Walk to the window.", actions="UP x3", note="window"), 102.0)
    lines = window.painter.entry_lines(s.log[-1], LOG_WIDTH)
    texts = [l.text for l in lines]
    assert texts[0].startswith("Turn 44") and texts[1].startswith("Says: ")
    commented = [l for l in lines if l.color == COMMENT]
    assert len(commented) >= 3 and all(l.text.startswith(("Says: ", "      ")) for l in commented)  # wrapped, indented
    assert " ".join(l.text.strip() for l in commented).replace("Says: ", "") == long
    assert [l for l in lines if l.text.startswith(("Actions:", "Note:", "Walk to"))] and all(
        l.color != COMMENT for l in lines if l.text.startswith(("Actions:", "Note:", "Walk to", "Thinking")))
    assert texts.index("Thinking") > max(i for i, l in enumerate(lines) if l.color == COMMENT)  # the comment is at the top
    from harness.live.render import BAD, DIM, DIMMER, GOOD, HEAD, TEXT, WARN
    assert COMMENT not in (BAD, DIM, DIMMER, GOOD, HEAD, TEXT, WARN)
    for l in lines:
        assert window.painter.font.size(l.text)[0] <= LOG_WIDTH + 2


def test_a_streaming_comment_shows_in_the_entry_before_the_reasoning_does():
    window = stream_window()
    s = window.state
    s.apply("turn_start", dict(turn=44, mode="overworld", location="Pallet Town", dialog_text=None), 100.0)
    s.apply("model_call", dict(turn=44, attempt=0), 100.0)
    window.handle_message(P.DELTA, ("text", '{"comment": "Never seen this machine before'))
    texts = [l.text for l in window.painter.entry_lines(s.log[-1], LOG_WIDTH)]
    assert any(t.startswith("Says: Never seen this machine before") for t in texts)
    assert not any("{" in t or "comment" in t for t in texts)  # never raw JSON
    window.handle_message(P.DELTA, ("text", '", "reasoning": "I walk up'))
    texts = [l.text for l in window.painter.entry_lines(s.log[-1], LOG_WIDTH)]
    assert texts[1].startswith("Says: Never seen this machine before") and "I walk up" in texts


# ---- the viewer ---------------------------------------------------------------------


def trial_with_comments(tmp_path):
    trial_dir = synthetic_trial(tmp_path, turns=4)
    path = trial_dir / "turns.jsonl"
    lines = [json.loads(l) for l in path.read_text().splitlines()]
    lines[1]["extra"]["comment"] = {"text": "A door I have not tried yet.", "cut": False}
    lines[2]["extra"]["comment"] = {"text": "A long remark that was cut...", "cut": True, "original": "A long remark that was cut at the end."}
    lines[3]["extra"]["comment"] = {"text": None, "problem": "your comment must be text, not a list, so it was left out"}
    path.write_text("".join(json.dumps(l) + "\n" for l in lines))
    return trial_dir


def test_the_viewer_shows_the_comment_a_turn_kept_and_nothing_for_the_others(tmp_path):
    view = TrialView(trial_with_comments(tmp_path))
    assert [e.comment for e in view.state_at(3).log] == ["", "A door I have not tried yet.", "A long remark that was cut...", ""]
    assert view.state_at(1).comment == "A door I have not tried yet." and view.state_at(0).comment == ""
    assert view.state_at(3).comment == ""  # a comment that was dropped is not shown
    window = ViewerWindow(view)
    window.goto(1)
    texts = [l.text for l, _ in window.painter.log_lines(list(view.state_at(1).log), LOG_WIDTH)]
    assert "Says: A door I have not tried yet." in texts


# ---- the picture --------------------------------------------------------------------

EARLIER_WITH_COMMENTS = [
    (None, "I am in my bedroom. The stairs are at the top right, so I walk up and then right.", "UP x3, RIGHT x2",
     "Moved 3 steps up, then 2 right. Blocked by the table."),
    ("A TV in the corner, showing something. I have a feeling I have seen one of these before.", "A dialog opened when I pressed A, so I read on.",
     "A x3", "Pressed A: a dialog opened."),
    ("Walking into the same table again. I have done this twice now, so I need to try something new.",
     "The table blocks the way up. I go left along the wall instead.", "LEFT x4, UP", "Moved 4 steps left."),
]


def build_comment_picture(window) -> None:
    s = window.state
    t = 100.0
    for n, (comment, reasoning, actions, result) in enumerate(EARLIER_WITH_COMMENTS, 41):
        s.apply("turn_start", dict(turn=n, mode="overworld", location="Pallet Town - Red's House 2F", dialog_text=None), t)
        s.apply("model_call", dict(turn=n, attempt=0), t)
        s.apply("reply", dict(turn=n, attempt=0, raw="{}", comment=comment, reasoning=reasoning, actions=actions, note=None, thinking=None,
                              latency_s=14.2, invalid_reason=None), t + 14)
        s.apply("turn_end", dict(turn=n, skipped=False, feedback=result, stop_event=None, executed=[], seen_text=[], milestones_new=[],
                                 milestones=["left_house"], frames=0), t + 16)
        t += 17
    s.apply("turn_start", dict(turn=44, mode="overworld", location="Pallet Town - Red's House 2F", dialog_text="It's a TV.\nIt's showing a movie."), t)
    s.apply("model_call", dict(turn=44, attempt=0), t)
    window.handle_message(P.DELTA, ("thinking", "The stairs should be near the top left."))
    text = ('{"comment": "Stairs at last. I was starting to think this room had no way out, and I am glad to be done with that table.", '
            '"reasoning": "The stairs are at the top left, so I walk up and')
    for i in range(0, len(text), 13):
        window.handle_message(P.DELTA, ("text", text[i:i + 13]))


def test_the_window_shows_the_comment_in_its_own_colour_above_the_thought(tmp_path):
    window = stream_window()
    build_comment_picture(window)
    surf = surface()
    window.draw(surf, 120.0)
    save(surf, tmp_path / "comment.png")
    if os.environ.get("UPDATE_LIVE_PICTURES"):
        shrink(surf, FIXTURES / "live_comment.png")
    assert (FIXTURES / "live_comment.png").stat().st_size > 5_000
    panel = surf.subsurface(pygame.Rect(PANEL_X, 0, PANEL_W, WINDOW_SIZE[1]))
    colours = {tuple(panel.get_at((x, y)))[:3] for x in range(0, PANEL_W, 1) for y in range(0, WINDOW_SIZE[1], 1)}
    near = [c for c in colours if sum(abs(a - b) for a, b in zip(c, COMMENT)) < 90]
    assert near, "no comment-coloured pixels in the log"
    s = window.state
    assert [e.comment for e in s.log][:3] == ["", "A TV in the corner, showing something. I have a feeling I have seen one of these before.",
                                              "Walking into the same table again. I have done this twice now, so I need to try something new."]
