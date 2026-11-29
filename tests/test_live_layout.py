"""The watch window at any size: layout, the detail view, scrolling per panel, and the viewer's memory.

Everything draws on offscreen surfaces under SDL's dummy video driver. Pictures for a person to
look at are saved in tests/fixtures/live/ (rebuild them with UPDATE_LIVE_PICTURES=1).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
pygame = pytest.importorskip("pygame")
from PIL import Image  # noqa: E402

from harness.live import protocol as P  # noqa: E402
from harness.live.display import Display  # noqa: E402
from harness.live.render import (  # noqa: E402
    GAME_H, GAME_W, HELP_LINES, MIN_SIZE, NATIVE_H, NATIVE_W, PANEL_W, PANEL_X, TURNS_W, VIEWER_HELP_LINES, WINDOW_SIZE,
    LogScroll, Painter, ViewState, compute_layout, pick_scale,
)
from harness.live.state import LiveState, MemChange, PanelState, diff_knowledge  # noqa: E402
from harness.live.viewer import TrialView, ViewerWindow, apply_change, prompt_sections  # noqa: E402
from harness.live.window import BAR_TEXTS, DETAIL_BAR_TEXTS, LiveWindow  # noqa: E402
from tests.test_live import FIXTURES, find_real_trial, rgb_frame, save, shrink, synthetic_trial, trial_frame  # noqa: E402

SIZES = [WINDOW_SIZE, (1920, 1080), MIN_SIZE, (1366, 768), (1600, 900), (2560, 1440), (1100, 900), (3000, 700)]


@pytest.fixture(scope="module", autouse=True)
def _pygame():
    pygame.display.init()
    pygame.font.init()
    yield


def region_bytes(surf, rect):
    return pygame.image.tobytes(surf.subsurface(rect), "RGB")


MAP = """Map of the screen (x across, y down). You are at x=7, y=2, facing up. 15 by 11 tiles.
   0  1  2  3  4  5  6  7  8  9 10 11 12 13 14
 0 #  #  #  #  #  #  #  #  #  #  #  #  #  #  #
 1 #  .  .  .  .  .  .  .  .  .  .  .  .  .  #
 2 #  .  .  .  .  .  .  @  .  .  .  .  .  .  #
 3 #  .  .  .  .  .  .  .  .  .  .  .  .  .  #
# wall, . open, @ you
On screen: Oak (7,3), bookshelf (2,1)"""
FACTS = """Location: Pallet Town - Professor Oak's Lab
Position: x=7, y=2, facing up
Mode: free to move
Party:
1. Charmander Lv 6, HP 22/22, Scratch 35/35, Growl 40/40
Badges: 0
Money: 3080"""
GOAL_LONG = "Continue north on Route 1 until the path reaches Viridian City, then find the Poke Mart"
NUDGE = ("You have been in this exact situation 5 times recently. Already tried from here: DOWN, A; A; UP x2, A; LEFT x3, UP; "
         "RIGHT, RIGHT, A. Try something different from all of these.")
OLD = "The southern fence at y=19 appears solid across multiple x-values and the gate cannot be opened from the south."
NEW = "Of Pallet Town: the fence at y=19 is solid, so walk around it through the east side where the grass starts."
K0 = {"goals": [], "entries": []}
K1 = {"goals": [GOAL_LONG, "Get a Pokedex from Professor Oak"], "entries": [{"name": "fence", "text": OLD}, {"name": "door", "text": "The door is south."}]}
K2 = {"goals": K1["goals"], "entries": [{"name": "fence", "text": NEW}, {"name": "door", "text": "The door is south."}]}
SEEN = ["The SAVE option is on the MENU.\nUse it regularly."]
EXPLORED = "Explored: Pallet Town (60% seen)\nOak's Lab: all of it\nRoute 1: south end only"
FEEDBACK = "Pressed UP: a dialog opened. The text was advanced for you (1 box), and you can move again."


def rich_window(turns: int = 30, *, knowledge: bool | None = True, explored: bool = True, extras: bool = True) -> LiveWindow:
    """A live window with ``turns`` finished turns and a turn in progress that has long texts everywhere."""
    w = LiveWindow(lambda *a: None)
    w.handle_message(P.HELLO, {"model": "qwen3.8-flash-next", "preset": "full", "scenario": "s1_leave_home", "trials": 2, "speed": 2.0})
    w.handle_message(P.FRAME, rgb_frame())
    s = w.state
    s.apply("trial_start", dict(trial=1, scenario="s1_leave_home", budget_turns=200, milestones=["left_house"]), 0.0)
    for n in range(1, turns + 1):
        d = dict(turn=n, mode="overworld", location="Pallet Town", dialog_text=None)
        if extras:
            d.update(facts_text=FACTS, map_text=MAP)
        if knowledge:
            d["knowledge"] = K0 if n < 10 else K1 if n < 20 else K2
        s.apply("turn_start", d, float(n))
        s.apply("reply", dict(turn=n, attempt=0, raw="{}", thinking=None, latency_s=3.0, invalid_reason=None,
                              reasoning=f"Reasoning {n}. " * 5, actions="UP x2", note=None), n + 0.5)
        s.apply("turn_end", dict(turn=n, skipped=False, feedback=" ".join([FEEDBACK] * (1 + n % 2)), stop_event="mode_changed", executed=[],
                                 seen_text=SEEN, milestones_new=[], milestones=["left_house"], frames=0), n + 0.9)
    d = dict(turn=turns + 1, mode="other", location="Pallet Town - Professor Oak's Lab", dialog_text="OAK: Hello there!\nWelcome to the world of POKeMON!",
             stuck_level=1, nudge=NUDGE, hint="Walk to the door on the south wall", goals=[GOAL_LONG])
    if extras:
        d.update(facts_text=FACTS, map_text=MAP)
    if explored:
        d["explored_text"] = EXPLORED
    if knowledge:
        d["knowledge"] = K2
    elif knowledge is None:
        d["knowledge"] = None
    s.apply("turn_start", d, turns + 5.0)
    return w


def draw(window, size=WINDOW_SIZE, now=100.0):
    surf = pygame.Surface(size)
    window.draw(surf, now)
    return surf


def squash(text: str) -> str:
    return " ".join(text.split())


# --------------------------------------------------------------------------
# Layout
# --------------------------------------------------------------------------


def test_the_default_size_keeps_its_layout():
    L = compute_layout(WINDOW_SIZE)
    assert L.scale == 3 and L.game == pygame.Rect(0, 0, GAME_W, GAME_H)
    assert L.panel == pygame.Rect(PANEL_X, 0, PANEL_W, 720) and L.turns.w == TURNS_W
    # the party row (one line of cells, 64 px) sits between the picture and the strip
    assert L.party == pygame.Rect(0, 484, GAME_W, 64)
    assert L.strip == pygame.Rect(TURNS_W, 548, GAME_W - TURNS_W, 172) and not L.columns


def test_the_game_scale_is_a_whole_number_and_grows_with_the_window():
    assert [pick_scale(*s) for s in (WINDOW_SIZE, (1920, 1080), MIN_SIZE, (2560, 1440), (400, 300))] == [3, 4, 2, 6, 1]


@pytest.mark.parametrize("size", SIZES)
def test_no_panel_overlaps_another_or_the_game_at_any_size(size):
    L = compute_layout(size)
    w, h = size
    assert L.scale >= 1 and L.game.size == (NATIVE_W * L.scale, NATIVE_H * L.scale) and L.game.w * 2 == L.game.h * 3
    window = pygame.Rect(0, 0, w, h)
    for rect in (L.game, L.panel, L.bottom, L.turns, L.strip):
        assert window.contains(rect), rect
    assert not L.game.colliderect(L.panel) and not L.game.colliderect(L.bottom) and not L.bottom.colliderect(L.panel)
    assert not L.turns.colliderect(L.strip) and L.bottom.contains(L.turns) and L.bottom.contains(L.strip)
    assert L.game.w <= int(w * 0.6) + NATIVE_W and L.game.right == L.panel.left  # no gap to the right of the game
    assert L.bottom.h > 150 or h < 500


@pytest.mark.parametrize("size", SIZES)
def test_long_texts_never_leave_their_panel_at_any_size(size):
    """What goes into the strip under the game cannot change a pixel of the game, the thought log or the turn list."""
    def render(extra: str):
        window = rich_window()
        window.state.goals = [GOAL_LONG + extra] * 6
        window.state.dialog_text = ("dialog " * 80) + "Q" * 300
        window.state.nudge = NUDGE * 4 + "W" * 200
        window.state.memory.extend(["t5: memory " + extra * 3 + " word" * 100, "t6: " + "Z" * 400])
        surf = draw(window, size)
        return window, surf

    a, surf_a = render("")
    b, surf_b = render(" and then some more text that makes it longer " * 3)
    L = a.painter.layout
    for rect in (L.game, L.panel, L.turns):
        assert region_bytes(surf_a, rect) == region_bytes(surf_b, rect), rect
    for name in ("sees", "memory"):  # both panels sit inside the strip and apart from each other
        assert L.strip.contains(b.painter.regions[name]), name
    assert not b.painter.regions["sees"].colliderect(b.painter.regions["memory"])
    # nothing is drawn below the last pixel row or right of the window: the surface is exactly the window
    assert surf_b.get_size() == size


@pytest.mark.parametrize("size", [WINDOW_SIZE, (1920, 1080), MIN_SIZE])
def test_the_thought_log_cannot_reach_beyond_the_right_column(size):
    def render(reasoning):
        window = rich_window()
        window.state.apply("model_call", dict(turn=31, attempt=0), 100.0)
        window.state.apply("reply", dict(turn=31, attempt=0, raw="{}", thinking="think " * 400, latency_s=2.0, invalid_reason=None,
                                         reasoning=reasoning, actions="A", note="n " * 100), 101.0)
        return window, draw(window, size)

    a, surf_a = render("short")
    b, surf_b = render("long " * 500 + "X" * 400)
    outside = pygame.Rect(0, 0, a.painter.layout.panel.x, size[1])
    assert region_bytes(surf_a, outside) == region_bytes(surf_b, outside)


@pytest.mark.parametrize("size", [(240, 160), (400, 300), (960, 540), (700, 2000)])
@pytest.mark.parametrize("detail", [False, True])
def test_a_window_smaller_than_the_minimum_still_draws_without_failing(size, detail):
    window = rich_window()
    if detail:
        window.handle_key(pygame.K_TAB)
    window.show_help = True
    surf = draw(window, size)
    assert surf.get_size() == size


def test_the_picture_is_scaled_by_a_whole_number_with_sharp_edges():
    window = rich_window()
    pattern = Image.new("RGB", (NATIVE_W, NATIVE_H), (0, 0, 0))
    pattern.putpixel((0, 0), (255, 0, 0))
    window.handle_message(P.FRAME, (NATIVE_W, NATIVE_H, pattern.tobytes()))
    for size, scale in ((WINDOW_SIZE, 3), ((1920, 1080), 4), (MIN_SIZE, 2)):
        surf = draw(window, size)
        assert all(tuple(surf.get_at((x, y)))[:3] == (255, 0, 0) for x in range(scale) for y in range(scale))
        assert tuple(surf.get_at((scale, 0)))[:3] == (0, 0, 0)  # one native pixel is exactly scale x scale pixels


# --------------------------------------------------------------------------
# Wrapped, not cut
# --------------------------------------------------------------------------


def test_the_small_panels_wrap_instead_of_cutting_and_say_when_there_is_more():
    window = rich_window()
    window.state.memory.append(f"t19: rewrote 'fence': {NEW} (was: {OLD})")
    draw(window)
    painter, s = window.painter, window.state
    width = painter.text_width(painter.regions["sees"])
    sees = [l.text for l in painter.sees_lines(s, width)]
    assert not any(t.endswith("…") for t in sees)
    joined = squash(" ".join(sees))
    for text in (GOAL_LONG, NUDGE, "Walk to the door on the south wall", "OAK: Hello there! Welcome to the world of POKeMON!"):
        assert squash(text) in joined.replace("goal: ", "").replace("Stuck level 1: ", "").replace("Hint: ", "").replace("text: ", "")
    memory = squash(" ".join(l.text for l in painter.memory_lines(s, width)))
    assert squash(f"rewrote 'fence': {NEW} (was: {OLD})") in memory  # the "(was: ...)" is whole
    assert all(painter.width(l.text) <= width for l in painter.sees_lines(s, width) + painter.memory_lines(s, width))
    # more text than the panel holds: the heading says so, with a key and a count
    scroll = window.view.scroll_of("sees")
    markers, _ = painter._marker(scroll, scroll.total, scroll.rows, "Tab")
    assert scroll.total > scroll.rows and markers[0] == f"more: Tab (+{scroll.total - scroll.rows})"


def test_a_panel_with_room_shows_no_marker_and_a_scrolled_one_says_where_it_is():
    painter = Painter()
    top, bottom = LogScroll("top"), LogScroll()
    for scroll in (top, bottom):
        scroll.sync(5, 10)
        assert painter._marker(scroll, 5, 10, "Tab")[0] == []
        scroll.sync(30, 10)
    assert painter._marker(top, 30, 10, "wheel")[0][0] == "more: wheel (+20)"
    top.scroll(-5)
    top.sync(30, 10)
    assert painter._marker(top, 30, 10, "wheel")[0][0] == "more: wheel (+15)"
    top.to_bottom()
    top.sync(30, 10)
    assert painter._marker(top, 30, 10, "wheel")[0][0] == "end of text"
    assert painter._marker(bottom, 30, 10, "Tab")[0][0] == "older: Tab"
    bottom.scroll(4)
    bottom.sync(30, 10)
    assert painter._marker(bottom, 30, 10, "Tab")[0][0].startswith("scrolled back 4 lines")


def test_the_turn_list_says_when_a_line_was_cut_and_the_detail_view_has_it_whole():
    window = rich_window(turns=3)
    draw(window)
    painter = window.painter
    lines, cut = painter.turn_list_lines(window.state, painter.text_width(painter.regions["turns"]), None, 100.0)
    assert cut and lines[0].text.endswith("…")
    full = painter.detail_turn_lines(window.state, 400, None, 100.0)
    assert squash(" ".join(l.text for l in full)).count(squash(FEEDBACK)) >= 3


# --------------------------------------------------------------------------
# The detail view
# --------------------------------------------------------------------------


def test_tab_switches_to_the_detail_view_and_back():
    window = rich_window()
    assert not window.view.detail
    assert window.handle_key(pygame.K_TAB) is False and window.view.detail
    surf = draw(window, WINDOW_SIZE)
    assert set(window.painter.regions) == {"d_sees", "d_memory", "d_turns", "d_text"}
    window.handle_key(pygame.K_TAB)
    draw(window, WINDOW_SIZE)
    assert not window.view.detail and set(window.painter.regions) == {"log", "turns", "sees", "memory", "goals", "milestones", "model",
                                                                       "dialogue"}
    assert surf.get_size() == WINDOW_SIZE


def test_the_help_and_the_hint_bar_list_the_new_keys():
    for lines in (HELP_LINES, VIEWER_HELP_LINES):
        text = "\n".join(lines)
        assert "Tab" in text and "F11" in text and "wheel" in text
    assert all("Tab" in bar for bar in BAR_TEXTS + DETAIL_BAR_TEXTS) and "F11" in BAR_TEXTS[0]


@pytest.mark.parametrize("size", [WINDOW_SIZE, (1920, 1080), MIN_SIZE])
def test_the_detail_columns_hold_the_full_texts(size):
    window = rich_window()
    window.state.memory_title = "Memory"
    window.handle_key(pygame.K_TAB)
    draw(window, size)
    p, s = window.painter, window.state
    sees = [l.text for l in p.detail_sees_lines(s, p.text_width(p.regions["d_sees"]))]
    text = "\n".join(sees)
    assert not any(t.endswith("…") for t in sees)
    flat = squash(text)
    for needle in (squash(FACTS), "OAK: Hello there! Welcome to the world of POKeMON!", "The SAVE option is on the MENU. Use it regularly.",
                   squash(NUDGE), "Walk to the door on the south wall", "Oak's Lab: all of it", "Route 1: south end only", "other · Pallet Town - Professor Oak's Lab"):
        assert needle in flat, needle
    # the map: the grid rows are exactly as the game gave them (monospace, unwrapped)
    for row in MAP.split("\n")[1:5]:
        assert row in sees
    for title in ("WHERE", "FACTS", "DIALOG ON SCREEN", "TEXT SEEN DURING THE LAST ACTION", "MAP OF THE SCREEN", "EXPLORED AREAS", "STUCK NOTICE (level 1)", "HINT FROM A HUMAN"):
        assert title in sees
    memory = squash("\n".join(l.text for l in p.detail_memory_lines(s, p.text_width(p.regions["d_memory"]))))
    assert squash(GOAL_LONG) in memory and squash(NEW) in memory and squash(OLD) in memory  # entry text, change now/was
    assert "t19 rewrote 'fence'" in memory and "now:" in memory and "was:" in memory
    turns = squash("\n".join(l.text for l in p.detail_turn_lines(s, p.text_width(p.regions["d_turns"]), None, 100.0)))
    assert squash(FEEDBACK + " " + FEEDBACK) in turns and "[mode_changed]" in turns


def test_the_detail_view_draws_each_column_inside_its_own_space(tmp_path):
    def render(extra):
        window = rich_window()
        window.state.memory_changes.append(MemChange(25, "replaced", "x" + extra, "o " * 300 + "Y" * 300, "n " * 300))
        window.handle_key(pygame.K_TAB)
        return window, draw(window, MIN_SIZE)

    a, surf_a = render("")
    b, surf_b = render("long" * 20)
    for name in ("d_sees", "d_turns"):
        r = a.painter.regions[name].inflate(8, 8)
        assert region_bytes(surf_a, r) == region_bytes(surf_b, r), name
    regions = list(b.painter.regions.values())
    assert all(not regions[i].colliderect(regions[j]) for i in range(3) for j in range(i + 1, 3))
    assert all(pygame.Rect((0, 0), MIN_SIZE).contains(r) for r in regions)
    save(surf_b, tmp_path / "detail_min.png")


def test_a_small_picture_of_the_game_sits_in_the_detail_view_when_there_is_room():
    window = rich_window()
    pattern = Image.new("RGB", (NATIVE_W, NATIVE_H), (0, 200, 0))
    window.handle_message(P.FRAME, (NATIVE_W, NATIVE_H, pattern.tobytes()))
    window.handle_key(pygame.K_TAB)
    surf = draw(window, (1920, 1080))
    turns = window.painter.regions["d_turns"]
    assert turns.y > 200  # the turn list starts below a picture
    assert tuple(surf.get_at((turns.x + 5, turns.y - 20)))[:3] == (0, 200, 0)  # the picture, just above the turn list
    draw(window, MIN_SIZE)  # at the minimum size the third column is too narrow for it: the turns take the whole column
    assert window.painter.regions["d_turns"].y < 200


def test_the_detail_view_without_data_does_not_break():
    window = rich_window(turns=1, knowledge=False, explored=False, extras=False)
    window.handle_key(pygame.K_TAB)
    surf = draw(window, WINDOW_SIZE)
    p = window.painter
    text = "\n".join(l.text for l in p.detail_memory_lines(window.state, 300))
    assert "not available here" in squash(text) and "(nothing yet)" in text
    assert "FACTS" not in "\n".join(l.text for l in p.detail_sees_lines(window.state, 300))
    fresh = LiveWindow(lambda *a: None)
    fresh.handle_key(pygame.K_TAB)
    draw(fresh, MIN_SIZE)
    assert surf.get_size() == WINDOW_SIZE


# --------------------------------------------------------------------------
# What the loop sends: knowledge and explored_text absent, None, present
# --------------------------------------------------------------------------


def test_knowledge_and_explored_text_absent_none_or_present():
    s = LiveState()
    s.apply("turn_start", dict(turn=1, goals=["a"]), 1.0)  # an older loop: neither field
    assert s.knowledge is None and s.explored_text is None and s.goals == ["a"] and s.memory_changes == []
    s.apply("turn_start", dict(turn=2, knowledge=None, explored_text=None), 2.0)
    assert s.knowledge is None and s.explored_text is None
    s.apply("turn_start", dict(turn=3, knowledge=K0, explored_text=EXPLORED), 3.0)
    assert s.knowledge == K0 and s.explored_text == EXPLORED
    s.apply("knowledge", dict(turn=3, changes=["wrote 'fence': The southern fence at y=19 appears solid across multiple x-…"]), 3.5)
    assert len(s.memory) == 1 and s.memory_changes == []
    s.apply("turn_start", dict(turn=4, knowledge=K1), 4.0)  # what was written in turn 3, seen in full
    assert [c.kind for c in s.memory_changes] == ["goals", "added", "added"] and s.goals == K1["goals"]
    assert s.memory[-3] == f"t3: goals: {'; '.join(K1['goals'])}" and s.memory[-2] == f"t3: wrote 'fence': {OLD}"
    assert not any(l.endswith("x-…") for l in s.memory)  # the shortened line was replaced by the full one
    s.apply("turn_start", dict(turn=5, knowledge=K2), 5.0)
    assert s.memory_changes[-1] == MemChange(4, "replaced", "fence", OLD, NEW) and s.memory[-1] == f"t4: rewrote 'fence': {NEW} (was: {OLD})"
    s.apply("turn_start", dict(turn=6, knowledge="garbage"), 6.0)  # not a dict: ignored
    assert s.knowledge == K2
    s.apply("trial_start", dict(trial=2, scenario="s", budget_turns=5, milestones=[]), 7.0)
    assert s.knowledge is None and s.memory == [] and s.memory_changes == [] and s.facts_text is None and s.seen_text == []


def test_the_window_reads_facts_map_and_seen_text_from_the_events():
    window = rich_window(turns=2)
    s = window.state
    assert s.facts_text == FACTS and s.map_text == MAP and s.seen_text == SEEN
    window.state.apply("turn_end", dict(turn=3, skipped=False, feedback="x", stop_event=None, executed=[], seen_text=None, milestones_new=[],
                                        milestones=[], frames=0), 200.0)
    assert s.seen_text == []


def test_diff_knowledge_finds_goal_changes_additions_rewrites_and_deletions():
    old = {"goals": ["a"], "entries": [{"name": "x", "text": "1"}, {"name": "y", "text": "2"}]}
    new = {"goals": ["a", "b"], "entries": [{"name": "x", "text": "3"}, {"name": "z", "text": "4"}]}
    got = diff_knowledge(7, old, new)
    assert got == [MemChange(7, "goals", None, ["a"], ["a", "b"]), MemChange(7, "replaced", "x", "1", "3"),
                   MemChange(7, "added", "z", None, "4"), MemChange(7, "deleted", "y", "2", None)]
    assert diff_knowledge(7, new, new) == []
    assert [c.line() for c in got][1] == "rewrote 'x': 3 (was: 1)"


# --------------------------------------------------------------------------
# Scrolling
# --------------------------------------------------------------------------


def test_a_top_anchored_panel_counts_from_its_first_line():
    s = LogScroll("top")
    s.sync(50, 10)
    assert s.span() == (0, 10)
    s.scroll(-3)  # toward the end
    s.sync(50, 10)
    assert s.span() == (3, 13)
    s.scroll(1)
    s.sync(50, 10)
    assert s.span() == (2, 12)
    s.to_bottom()
    s.sync(50, 10)
    assert s.span() == (40, 50)
    s.to_top()
    s.sync(5, 10)
    assert s.span() == (0, 5)
    b = LogScroll()
    b.sync(50, 10)
    assert b.span() == (40, 50)
    b.scroll(5)
    b.sync(50, 10)
    assert b.span() == (35, 45)
    b.sync(60, 10)  # ten lines arrive while scrolled back: the reader's place holds
    assert b.span() == (35, 45)


def test_the_wheel_scrolls_the_panel_under_the_pointer_and_only_that_one():
    window = rich_window(turns=60)
    draw(window)
    r = window.painter.regions
    scrolls = window.view.scrolls

    def offsets():
        return {name: scrolls[name].offset for name in ("log", "turns", "sees", "memory")}

    base = offsets()
    window.handle_wheel(2, r["turns"].center)
    assert offsets() == {**base, "turns": 6}
    window.handle_wheel(1, r["log"].center)
    assert offsets() == {**base, "turns": 6, "log": 3}
    window.handle_wheel(-1, r["sees"].center)  # a top-anchored panel: down the page
    draw(window)
    assert scrolls["sees"].offset == 3 and scrolls["turns"].offset == 6 + 0 and scrolls["log"].offset >= 3
    window.handle_wheel(1, r["memory"].center)
    assert scrolls["memory"].offset == 3
    before = offsets()
    window.handle_wheel(1, (5, 5))  # over the game: the thought log, as before
    assert scrolls["log"].offset == before["log"] + 3 and scrolls["turns"].offset == before["turns"]
    window.handle_wheel(1)  # no position: the thought log
    assert scrolls["log"].offset == before["log"] + 6


def test_in_the_detail_view_the_wheel_and_the_keys_scroll_the_column_under_the_pointer():
    window = rich_window(turns=60)
    window.handle_key(pygame.K_TAB)
    draw(window, MIN_SIZE)
    r = window.painter.regions
    scrolls = window.view.scrolls
    window.handle_motion(r["d_memory"].center)
    assert window.view.focus == "d_memory"
    window.handle_wheel(-2, r["d_memory"].center)
    assert scrolls["d_memory"].offset == 6 and scrolls["d_sees"].offset == 0 and scrolls["d_turns"].offset == 0
    window.handle_key(pygame.K_PAGEDOWN)  # the focused column
    draw(window, MIN_SIZE)
    assert scrolls["d_memory"].offset > 6 and scrolls["log"].offset == 0
    window.handle_motion(r["d_turns"].center)
    window.handle_key(pygame.K_PAGEUP)
    assert scrolls["d_turns"].offset == scrolls["d_turns"].rows - 2
    window.handle_key(pygame.K_LEFTBRACKET)
    assert window.view.focus == "d_memory"
    window.handle_key(pygame.K_RIGHTBRACKET)
    window.handle_key(pygame.K_RIGHTBRACKET)
    assert window.view.focus == "d_text"  # the record of text under the turns
    window.handle_key(pygame.K_RIGHTBRACKET)
    assert window.view.focus == "d_sees"
    window.handle_key(pygame.K_END)  # a top-anchored column: the end of its text
    draw(window, MIN_SIZE)
    assert scrolls["d_sees"].offset == scrolls["d_sees"].total - scrolls["d_sees"].rows
    window.handle_wheel(1, (2, 2))  # over no column (the header): the focused one
    assert scrolls["d_sees"].offset == scrolls["d_sees"].total - scrolls["d_sees"].rows - 3
    window.handle_key(pygame.K_TAB)  # back in the normal view the thought log is the target again
    draw(window)
    window.handle_key(pygame.K_PAGEUP)
    assert scrolls["log"].offset > 0


def visible(window, name):
    p = window.painter
    scroll = window.view.scroll_of(name)
    lines = {
        "turns": lambda: p.turn_list_lines(window.state, p.text_width(p.regions["turns"]), None, 100.0)[0],
        "memory": lambda: p.memory_lines(window.state, p.text_width(p.regions["memory"])),
        "d_turns": lambda: p.detail_turn_lines(window.state, p.text_width(p.regions["d_turns"]), None, 100.0),
    }[name]()
    start, end = scroll.span()
    return [l.text for l in lines[start:end]]


@pytest.mark.parametrize("detail, name", [(False, "turns"), (False, "memory"), (True, "d_turns")])
def test_a_scrolled_back_panel_stays_put_while_new_text_arrives(detail, name):
    window = rich_window(turns=40)
    window.state.memory += [f"t{n}: memory line {n} " + "word " * 12 for n in range(30)]
    if detail:
        window.handle_key(pygame.K_TAB)
    draw(window, MIN_SIZE)
    window.handle_wheel(3, window.painter.regions[name].center)
    draw(window, MIN_SIZE)
    before = visible(window, name)
    assert window.view.scroll_of(name).offset == 9
    # a turn finishes and the memory grows: the same lines are on screen
    window.state.apply("reply", dict(turn=31, attempt=0, raw="{}", thinking=None, latency_s=1.0, invalid_reason=None, reasoning="r", actions="A", note=None), 101.0)
    window.state.apply("turn_end", dict(turn=31, skipped=False, feedback=FEEDBACK, stop_event=None, executed=[], seen_text=[], milestones_new=[],
                                        milestones=[], frames=0), 102.0)
    window.state.memory.append("t31: a new memory line " + "more " * 15)
    draw(window, MIN_SIZE)
    assert window.view.scroll_of(name).offset > 9
    assert visible(window, name) == before
    window.handle_key(pygame.K_END if detail else pygame.K_PAGEDOWN)  # the following view moves with new text
    window.handle_wheel(-30, window.painter.regions[name].center)
    draw(window, MIN_SIZE)
    assert window.view.scroll_of(name).offset == 0


# --------------------------------------------------------------------------
# The real display: resizing and full screen
# --------------------------------------------------------------------------


def test_the_display_opens_resizable_is_kept_above_the_minimum_and_toggles_full_screen():
    display = Display("test")
    try:
        assert display.surface.get_size() == WINDOW_SIZE and display.surface.get_flags() & pygame.RESIZABLE
        pygame.display.set_mode((800, 500), pygame.RESIZABLE)  # the person drags the window too small
        display.resized()
        assert display.surface.get_size() == MIN_SIZE and display.windowed == MIN_SIZE
        pygame.display.set_mode((1500, 800), pygame.RESIZABLE)
        display.resized()
        assert display.windowed == (1500, 800)
        display.toggle_fullscreen()
        assert display.fullscreen
        display.resized()  # ignored while in full screen
        display.toggle_fullscreen()
        assert not display.fullscreen and display.surface.get_size() == (1500, 800)
        assert display.handle(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F11, mod=0)) and display.fullscreen
        assert display.handle(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_a, mod=0)) is False
        assert display.handle(pygame.event.Event(pygame.VIDEORESIZE, size=(1500, 800), w=1500, h=800))
        display.toggle_fullscreen()
        # a window drawn on whatever surface the display hands out
        window = rich_window()
        window.draw(display.surface, 1.0)
    finally:
        pygame.display.set_mode(WINDOW_SIZE)


# --------------------------------------------------------------------------
# The viewer: memory as of the chosen turn
# --------------------------------------------------------------------------


def kb_trial(tmp_path) -> Path:
    trial_dir = synthetic_trial(tmp_path, turns=8)
    rows = [json.loads(l) for l in (trial_dir / "turns.jsonl").read_text().splitlines()]

    def change(kind, turn, name=None, old=None, new=None, reason=None):
        return {"kind": kind, "turn": turn, "name": name, "old": old, "new": new, "reason": reason, "cut": False}

    def prompt(turn):
        return (f"=== SYSTEM ===\nrules\n\n=== USER ===\n## Facts\nLocation: Lab turn {turn}\n\n## Map of the screen\n{MAP}\n\n"
                f"## Text shown during your last action\nsaw {turn}\n\n## Dialog\n(none)\n\n## Explored areas\nlab {turn}\n")

    for row in rows:
        row["prompt"] = prompt(row["turn"])
        row["extra"]["seen_text"] = [f"heard on turn {row['turn']}"]
    rows[1]["extra"]["knowledge"] = {"changes": [change("goals", 2, old=[], new=["Leave the house", "Find Oak"]),
                                                  change("added", 2, "fence", new=OLD)], "recall": [], "notice": None}
    rows[3]["extra"]["knowledge"] = {"changes": [change("replaced", 4, "fence", OLD, NEW), change("added", 4, "door", new="south"),
                                                  change("refused", 4, "x", reason="full")], "recall": [], "notice": None}
    rows[4]["extra"]["reflection"] = {"trigger": "interval", "reasoning": "ok", "thinking": "", "invalid_reason": None, "latency_s": 1.0,
                                      "changes": [change("deleted", 5, "door", old="south"), change("goals", 5, old=["Leave the house", "Find Oak"], new=["Find Oak"])]}
    rows[6]["extra"]["knowledge"] = {"changes": [change("deleted", 7, "fence", old=NEW)], "recall": [], "notice": None}
    (trial_dir / "turns.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return trial_dir


def test_the_viewer_rebuilds_the_memory_as_it_stood_at_the_chosen_turn(tmp_path):
    view = TrialView(kb_trial(tmp_path))
    memory = lambda i: (view.state_at(i).knowledge["goals"], {e["name"]: e["text"] for e in view.state_at(i).knowledge["entries"]})  # noqa: E731
    assert memory(0) == ([], {})
    assert memory(1) == (["Leave the house", "Find Oak"], {"fence": OLD})
    assert memory(2) == (["Leave the house", "Find Oak"], {"fence": OLD})
    assert memory(3) == (["Leave the house", "Find Oak"], {"fence": NEW, "door": "south"})
    assert memory(4) == (["Find Oak"], {"fence": NEW})  # the look back after turn 5 is part of turn 5
    assert memory(6) == (["Find Oak"], {})
    state = view.state_at(3)
    assert [(c.turn, c.kind) for c in state.memory_changes] == [(2, "goals"), (2, "added"), (4, "replaced"), (4, "added"), (4, "refused")]
    assert state.memory_changes[2].old == OLD and state.memory_changes[2].new == NEW  # in full
    assert state.memory[-3] == f"t4: rewrote 'fence': {NEW} (was: {OLD})" and state.memory[-1] == "t4: refused 'x': full"
    assert state.memory_title == "Memory changes" and state.goals == ["Leave the house", "Find Oak"]
    assert len(view.state_at(1).memory_changes) == 2  # nothing from later turns
    # what the harness read comes from the recorded prompt, and the text seen is the previous turn's
    s = view.state_at(5)
    assert s.facts_text == "Location: Lab turn 6" and s.map_text == MAP and s.explored_text == "lab 6" and s.dialog_text is None
    assert s.seen_text == ["heard on turn 5"] and view.state_at(0).seen_text == []


def test_apply_change_replays_writes_and_prompt_sections_are_read():
    goals, entries = ["x"], {"a": "1"}
    for c in (MemChange(1, "added", "b", None, "2"), MemChange(1, "refused", "c", reason="full"), MemChange(2, "deleted", "a", "1", None),
              MemChange(3, "goals", None, ["x"], ["y", "z"])):
        apply_change(goals, entries, c)
    assert goals == ["y", "z"] and entries == {"b": "2"}
    sections = prompt_sections("=== SYSTEM ===\n## Not this\n\n=== USER ===\n## Facts\nA\nB\n\n## Dialog\n(none)\n")
    assert sections == {"Facts": "A\nB\n", "Dialog": "(none)\n"} or sections == {"Facts": "A\nB", "Dialog": "(none)"}


def test_the_viewer_detail_view_shows_the_memory_at_the_chosen_turn_and_scrolls(tmp_path):
    view = TrialView(kb_trial(tmp_path))
    window = ViewerWindow(view)
    window.goto(3)
    window.handle_key(pygame.K_TAB)
    surf = pygame.Surface(WINDOW_SIZE)
    window.draw(surf, 0.0)
    p = window.painter
    state = view.state_at(3)
    text = squash("\n".join(l.text for l in p.detail_memory_lines(state, p.text_width(p.regions["d_memory"]))))
    assert squash(NEW) in text and squash(OLD) in text and "fence" in text and "door" in text and "refused 'x' (full)" in text
    sees = "\n".join(l.text for l in p.detail_sees_lines(state, p.text_width(p.regions["d_sees"])))
    assert "Location: Lab turn 4" in sees and "heard on turn 3" in sees and "lab 4" in sees
    # the wheel and the motion work here too; moving to another turn shows the newest lines again
    window.handle_motion(p.regions["d_turns"].center)
    window.handle_wheel(2, p.regions["d_turns"].center)
    assert window.panels.scroll_of("d_turns").offset == 6 and window.panels.focus == "d_turns"
    window.handle_key(pygame.K_RIGHT)
    assert window.panels.scroll_of("d_turns").offset == 0 and window.index == 4
    window.handle_key(pygame.K_TAB)
    window.draw(surf, 0.0)
    assert not window.panels.detail and "turns" in p.regions
    window.handle_wheel(1, p.regions["memory"].center)
    assert window.panels.scroll_of("memory").offset == 3


def test_the_viewer_without_knowledge_records_still_shows_notes(tmp_path):
    view = TrialView(synthetic_trial(tmp_path, turns=6))
    state = view.state_at(5)
    assert state.knowledge is None and state.memory_title == "Notes so far" and state.memory == ["t2: note 2", "t4: note 4", "t6: note 6"]
    window = ViewerWindow(view)
    window.panels.detail = True
    window.goto(5)
    window.draw(pygame.Surface(MIN_SIZE), 0.0)
    window.draw(pygame.Surface((1920, 1080)), 0.0)


def find_kb_trial() -> Path | None:
    root = Path(__file__).resolve().parent.parent
    candidates = [root / "runs"]
    if len(root.parents) > 2:
        candidates.append(root.parents[2] / "runs")  # this tree is a worktree under the main checkout's .claude/worktrees
    for runs in candidates:
        for trial in sorted(runs.glob("*s4_pokedex_baseline/trial_1")):
            if (trial / "turns.jsonl").exists() and (trial / "knowledge.json").exists():
                return trial
    return None


def test_the_replayed_memory_of_a_real_trial_ends_as_its_knowledge_file_says():
    trial = find_kb_trial()
    if trial is None:
        pytest.skip("no finished s4_pokedex_baseline trial with knowledge records under runs/")
    view = TrialView(trial)
    final = json.loads((trial / "knowledge.json").read_text())
    last = view.state_at(len(view) - 1).knowledge
    assert last["goals"] == final["goals"]
    assert {e["name"]: e["text"] for e in last["entries"]} == {e["name"]: e["text"] for e in final["entries"]}


# --------------------------------------------------------------------------
# Pictures for a person
# --------------------------------------------------------------------------

PICTURES = ("live_normal_1280.png", "live_normal_1920.png", "live_detail_1920.png", "live_detail_1280.png", "viewer_detail_s4.png")


def picture_window(trial: Path | None) -> LiveWindow:
    window = rich_window()
    s = window.state
    s.memory.extend([f"t19: rewrote 'fence': {NEW} (was: {OLD})", "t20: looking back (interval): The fence blocks the way south."])
    s.apply("model_call", dict(turn=31, attempt=0), 105.0)
    s.apply("reply", dict(turn=31, attempt=0, raw="{}", thinking="The dialog is Oak's greeting. Press A to read on.", latency_s=7.2, invalid_reason=None,
                          reasoning="Oak is speaking in a dialog box, so I press A to read on and then walk to him.", actions="A x3, UP x2",
                          note="Oak is near the table"), 112.0)
    s.paused = False
    if trial is not None:
        window.handle_message(P.FRAME, trial_frame(trial, 44))
    return window


def test_the_fixture_pictures_exist():
    if os.environ.get("UPDATE_LIVE_PICTURES"):
        trial = find_real_trial()
        window = picture_window(trial)
        shrink(draw(window, WINDOW_SIZE, 113.0), FIXTURES / "live_normal_1280.png")
        shrink(draw(window, (1920, 1080), 113.0), FIXTURES / "live_normal_1920.png")
        window.handle_key(pygame.K_TAB)
        window.handle_wheel(-2, (400, 300))
        shrink(draw(window, (1920, 1080), 113.0), FIXTURES / "live_detail_1920.png")
        shrink(draw(window, WINDOW_SIZE, 113.0), FIXTURES / "live_detail_1280.png")
        kb = find_kb_trial()
        assert kb is not None
        viewer = ViewerWindow(TrialView(kb))
        viewer.goto(viewer.view.index_of_turn(105))
        viewer.handle_key(pygame.K_TAB)
        shrink(draw_viewer(viewer, (1920, 1080)), FIXTURES / "viewer_detail_s4.png")
    for name in PICTURES:
        assert (FIXTURES / name).stat().st_size > 5_000


def draw_viewer(viewer, size):
    surf = pygame.Surface(size)
    viewer.draw(surf, 0.0)
    return surf
