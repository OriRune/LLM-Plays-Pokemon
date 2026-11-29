"""The story view (key S) in the watch window and the viewer, drawn on offscreen surfaces. The picture it makes
is saved to the folder in ``STORY_PICTURES`` (a temporary folder unless that is set) so a person can look at it."""
from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
pygame = pytest.importorskip("pygame")

from harness.core.story import StoryEntry  # noqa: E402
from harness.live import protocol as P  # noqa: E402
from harness.live.render import HELP_LINES, VIEWER_HELP_LINES, WINDOW_SIZE, Painter, ViewState  # noqa: E402
from harness.live.state import STORY_NOTICE_S, LiveState  # noqa: E402
from harness.live.story_view import EMPTY_LIVE, EMPTY_VIEWER, story_lines  # noqa: E402
from harness.live.viewer import TrialView, ViewerWindow  # noqa: E402
from harness.live.window import STORY_BAR_TEXTS, LiveWindow  # noqa: E402
from tests.test_live import rgb_frame  # noqa: E402
from tests.test_story import STORY_TEXT, KeyedModel, play  # noqa: E402

TEXTS = [
    "The player left the lab and walked south through Pallet Town. Spent 34 turns walking into a fence before finding the gap, "
    "then crossed onto Route 1.",
    "Battled two wild Pidgey and a Rattata on Route 1, with Charmander growing from level 6 to 7. Reached Viridian City at turn 216.",
    "Explored the city and spoke to six people. Found that the road north is blocked by an old man who will not move.",
    "Tried to talk to the old man at the gym door. Spent about 40 turns walking round him and concluded he cannot be reached from the south. "
    "A person then gave a hint to try the doors not yet used.",
]


def entries(n=4):
    return [StoryEntry(1 + 50 * i, 50 * (i + 1), ["Pallet Town", "Route 1"] if i == 0 else ["Viridian City"], TEXTS[i % 4],
                       "2026-11-29T08:00:00+00:00", carried=(i == 0)) for i in range(n)]


@pytest.fixture(scope="module", autouse=True)
def _pygame():
    pygame.display.init()
    pygame.font.init()
    yield


def pictures_dir(tmp_path) -> Path:
    where = Path(os.environ.get("STORY_PICTURES", tmp_path))
    where.mkdir(parents=True, exist_ok=True)
    return where


def live_window(story=(), notice=True) -> LiveWindow:
    w = LiveWindow(lambda *a: None)
    w.handle_message(P.HELLO, {"model": "qwen3.8-flash-next", "preset": "full", "scenario": "s4_pokedex", "trials": 1, "speed": 2.0})
    w.handle_message(P.FRAME, rgb_frame())
    w.state.apply("trial_start", dict(trial=1, scenario="s4_pokedex", budget_turns=400, milestones=[], first_turn=1), 0.0)
    for e in story:
        w.state.apply("story", dict(turn=e.last_turn, first_turn=e.first_turn, last_turn=e.last_turn, places=e.places, text=e.text,
                                    written_at=e.written_at), 100.0)
    if not notice:
        w.state.story_notice = None
    return w


def draw(window, size=WINDOW_SIZE, now=101.0):
    surf = pygame.Surface(size)
    window.draw(surf, now)
    return surf


def test_the_story_events_fill_the_state_and_a_notice_fades():
    s = LiveState()
    s.apply("trial_start", dict(trial=1, scenario="x", budget_turns=10, milestones=[]), 0.0)
    s.apply("story_call", dict(turn=50, first_turn=1, last_turn=50), 1.0)
    assert "writing the story: turns 1 to 50" in s.status_line(1.0) and s.status_kind == "thinking"
    s.apply("story", dict(turn=50, first_turn=1, last_turn=50, places=["Town"], text="The player walked.", written_at="t"), 5.0)
    assert [(e.first_turn, e.last_turn, e.text) for e in s.story] == [(1, 50, "The player walked.")]
    assert "new story entry, turns 1 to 50 (S to read)" in s.status_line(6.0)
    assert "new story entry" not in s.status_line(5.0 + STORY_NOTICE_S + 1)
    s.apply("story_failed", dict(turn=100, first_turn=51, last_turn=100, reason="model_error:timeout"), 200.0)
    assert "skipped: model_error:timeout" in s.status_line(201.0) and len(s.story) == 1


def test_a_trial_that_starts_with_a_carried_story_shows_it(tmp_path):
    trial = tmp_path / "trial_1"
    (trial / "operator").mkdir(parents=True)
    (trial / "story.jsonl").write_text(
        "".join(json.dumps(replace(e, carried=True).to_json()) + "\n" for e in entries(2)), encoding="utf-8")
    s = LiveState()
    s.apply("trial_start", dict(trial=1, scenario="x", budget_turns=10, milestones=[], first_turn=101, operator_dir=str(trial / "operator")), 0.0)
    assert [(e.first_turn, e.last_turn, e.carried) for e in s.story] == [(1, 50, True), (51, 100, True)]
    # a new entry the keeper has already written is not added twice
    s.apply("story", dict(turn=150, first_turn=101, last_turn=150, places=[], text="New.", written_at="t"), 1.0)
    assert [e.last_turn for e in s.story] == [50, 100, 150]


def test_s_opens_the_story_view_and_esc_tab_or_s_close_it():
    w = live_window(entries())
    assert not w.view.story
    w.handle_key(pygame.K_s)
    assert w.view.story and w.view.target == "story" and w.view.shows("story") and not w.view.shows("log")
    assert w.handle_key(pygame.K_ESCAPE) is False and not w.view.story  # Esc closes the view, not the window
    w.handle_key(pygame.K_s)
    w.handle_key(pygame.K_TAB)
    assert not w.view.story and w.view.detail
    w.handle_key(pygame.K_TAB)
    w.handle_key(pygame.K_s)
    w.handle_key(pygame.K_i)
    assert w.view.inspect and not w.view.story  # one full-window view at a time
    w.handle_key(pygame.K_i)
    w.handle_key(pygame.K_s)
    w.handle_key(pygame.K_s)
    assert not w.view.story
    assert any(line.startswith("S ") and "story" in line for line in HELP_LINES)
    assert any(line.startswith("S ") and "story" in line for line in VIEWER_HELP_LINES)


def test_s_is_text_not_a_window_key_while_an_editor_is_open():
    w = live_window(entries())
    w.handle_key(pygame.K_h)
    w.handle_key(pygame.K_s, "s")
    assert w.editor is not None and w.editor.text == "s" and not w.view.story


def test_the_story_view_draws_the_entries_oldest_first_newest_last(tmp_path):
    w = live_window(entries())
    painter = Painter()
    lines = story_lines(painter, entries(), 900, EMPTY_LIVE)
    texts = [l.text for l in lines]
    assert texts[0] == "Turns 1 to 50" and "Pallet Town, Route 1 (from an earlier run)" in texts
    flat = " ".join(texts)
    assert flat.index("left the lab") < flat.index("Battled two wild Pidgey") < flat.index("old man at the gym door")
    assert texts[-1] == "" and texts[-2].endswith("doors not yet used.")
    # the window shows it, and a picture is kept for a person to look at
    normal = draw(w)
    w.handle_key(pygame.K_s)
    story = draw(w)
    assert pygame.image.tobytes(normal, "RGB") != pygame.image.tobytes(story, "RGB")
    pygame.image.save(story, str(pictures_dir(tmp_path) / "story_live.png"))
    assert w.painter.panel_at((300, 300)) == "story"


def test_an_empty_story_says_how_to_get_one():
    painter = Painter()
    assert " ".join(l.text for l in story_lines(painter, [], 900, EMPTY_LIVE)).startswith("No story entries yet.")
    assert "--rebuild" in " ".join(l.text for l in story_lines(painter, [], 900, EMPTY_VIEWER))
    w = live_window()
    w.handle_key(pygame.K_s)
    draw(w)  # an empty view draws without trouble


def test_the_view_scrolls_back_and_stays_put_when_a_new_entry_arrives():
    many = [StoryEntry(1 + 10 * i, 10 * (i + 1), ["Town"], TEXTS[i % 4], "t") for i in range(40)]
    w = live_window(many)
    w.handle_key(pygame.K_s)
    draw(w)
    scroll = w.view.scroll_of("story")
    assert scroll.offset == 0 and scroll.total > scroll.rows  # at the newest entry
    w.handle_key(pygame.K_PAGEUP)
    draw(w)
    back = scroll.offset
    assert back > 0
    more = StoryEntry(401, 410, ["Town"], TEXTS[0], "t")
    w.state.apply("story", dict(first_turn=401, last_turn=410, places=["Town"], text=more.text, written_at="t"), 200.0)
    draw(w)
    assert scroll.offset > back  # what is being read stays where it is
    w.handle_key(pygame.K_END)
    draw(w)
    assert scroll.offset == 0
    w.handle_key(pygame.K_HOME)
    draw(w)
    assert scroll.offset == scroll.total - scroll.rows
    assert w.painter.pick_bar(STORY_BAR_TEXTS, 400) != ""


def test_the_story_view_works_at_the_smallest_size_and_while_resized(tmp_path):
    w = live_window(entries())
    w.handle_key(pygame.K_s)
    for size in ((1024, 640), (1920, 1080), (1100, 900)):
        draw(w, size)


def test_the_viewer_shows_the_story_up_to_the_turn_being_viewed(tmp_path):
    _, _, trial = play(tmp_path, KeyedModel(), story={"enabled": True, "interval_turns": 4}, budget=9, length=30)
    view = TrialView(trial.path)
    assert [e.last_turn for e in view.state_at(2).story] == []  # turn 3: nothing written yet
    assert [e.last_turn for e in view.state_at(3).story] == [4]
    assert [e.last_turn for e in view.state_at(8).story] == [4, 8]
    viewer = ViewerWindow(view)
    viewer.goto(8)
    assert viewer.handle_key(pygame.K_s) is False and viewer.panels.story
    surf = pygame.Surface(WINDOW_SIZE)
    viewer.draw(surf, 0.0)
    pygame.image.save(surf, str(pictures_dir(tmp_path) / "story_viewer.png"))
    assert viewer.panels.target == "story"
    assert viewer.handle_key(pygame.K_ESCAPE) is False and not viewer.panels.story
    assert viewer.handle_key(pygame.K_ESCAPE) is True  # a second Esc closes the viewer as before


def test_the_viewer_of_a_trial_without_a_story_says_so(tmp_path):
    _, _, trial = play(tmp_path, KeyedModel(), budget=4, length=30)
    viewer = ViewerWindow(TrialView(trial.path))
    viewer.handle_key(pygame.K_s)
    assert viewer.view.state_at(0).story == []
    surf = pygame.Surface(WINDOW_SIZE)
    viewer.draw(surf, 0.0)
    assert STORY_TEXT not in str(viewer.view.state_at(0).story)
