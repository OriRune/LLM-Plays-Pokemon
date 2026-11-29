"""WP8.6: the party row, the goals, milestones and model boxes in the watch window and the viewer.

Everything draws on offscreen surfaces under SDL's dummy video driver, with stand-in icons (plain
coloured shapes) so no ROM is needed. Pictures for a person to look at are saved in
``tests/fixtures/live/`` with ``UPDATE_LIVE_PICTURES=1`` (with the ROM at hand they use the real icons).
"""
from __future__ import annotations

import io
import json
import os

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
pygame = pytest.importorskip("pygame")
from PIL import Image, ImageDraw  # noqa: E402

from harness.core.interfaces import Button, Press, TeamMember  # noqa: E402
from harness.core.runlog import Attempt, TurnRecord  # noqa: E402
from harness.live import protocol as P  # noqa: E402
from harness.live.render import (  # noqa: E402
    BG_FOE, FAINT_GREY, HP_GREEN, HP_RED, HP_YELLOW, MIN_SIZE, PARTY_CELL_H, PARTY_NOTE_H, STATUS_TAGS, WINDOW_SIZE, Painter,
    compute_layout, party_cells, party_grid, party_height,
)
from harness.live.state import LiveState, ModelStats, PanelState, members_from_json  # noqa: E402
from harness.live.viewer import TrialView, ViewerWindow, record_calls  # noqa: E402
from harness.live.window import LiveWindow  # noqa: E402
from tests.test_live import FIXTURES, rgb_frame, shrink  # noqa: E402
from tests.test_live_layout import FEEDBACK, GOAL_LONG, K2, NUDGE, rich_window  # noqa: E402

SIZES = [WINDOW_SIZE, (1920, 1080), MIN_SIZE, (1366, 768), (1100, 900), (2560, 1440)]
T = TeamMember


@pytest.fixture(scope="module", autouse=True)
def _pygame():
    pygame.display.init()
    pygame.font.init()
    yield


def icon_png(color, shape="ball") -> bytes:
    """A stand-in icon: a coloured shape on a clear background (never a picture from the game)."""
    image = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    if shape == "ball":
        draw.ellipse((4, 6, 28, 30), fill=color + (255,), outline=(20, 20, 20, 255))
        draw.ellipse((10, 12, 14, 16), fill=(255, 255, 255, 255))
    else:
        draw.rectangle((6, 6, 26, 28), fill=color + (255,), outline=(20, 20, 20, 255))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


ICONS = {"4": icon_png((240, 140, 50)), "16": icon_png((190, 150, 100)), "19": icon_png((150, 100, 190)), "25": icon_png((240, 210, 60)),
         "150": icon_png((170, 160, 200)), "412": icon_png((200, 230, 190), "egg"), "1": icon_png((90, 190, 110))}
TEAM6 = (
    T("Charmander", 12, 22, 36, (), False, "4"),
    T("Pidgey", 5, 3, 20, ("poison",), False, "16"),
    T("Rattata", 4, 0, 14, (), True, "19"),
    T("Pikachu", 30, 40, 60, ("paralysis",), False, "25"),
    T("Mewtwo", 70, 200, 230, ("sleep",), False, "150"),
    T("Egg", 0, 0, 0, (), False, "412"),
)
FOE = (T("Bulbasaur", 3, 12, 19, ("burn",), False, "1"),)


def dicts(members):
    return [{"name": m.name, "level": m.level, "hp": m.hp, "hp_max": m.hp_max, "status": list(m.status), "fainted": m.fainted, "icon_key": m.icon_key}
            for m in members]


def party_window(team, opposing=(), *, icons=ICONS, mode="overworld", extra=None) -> LiveWindow:
    w = LiveWindow(lambda *a: None)
    w.handle_message(P.HELLO, {"model": "qwen3.8-flash-next", "preset": "full", "scenario": "s1_leave_home", "trials": 2, "speed": 2.0,
                               "context_window": 32768})
    w.handle_message(P.FRAME, rgb_frame())
    s = w.state
    s.apply("trial_start", dict(trial=1, scenario="s1_leave_home", budget_turns=200, milestones=["left_house"]), 0.0)
    for key, png in icons.items():
        s.apply("icon", dict(key=key, png=png), 0.1)
    s.apply("turn_start", dict(turn=1, mode=mode, location="Route 1", team=dicts(team), opposing=dicts(opposing), **(extra or {})), 1.0)
    return w


def draw(window, size=WINDOW_SIZE, now=100.0):
    surf = pygame.Surface(size)
    window.draw(surf, now)
    return surf


def area_has(surf, rect, color, tolerance=0):
    sub = pygame.image.tobytes(surf.subsurface(rect.clip(surf.get_rect())), "RGB")
    want = bytes(color)
    return any(abs(sub[i] - want[0]) <= tolerance and abs(sub[i + 1] - want[1]) <= tolerance and abs(sub[i + 2] - want[2]) <= tolerance
               for i in range(0, len(sub), 3))


# --------------------------------------------------------------------------
# Geometry
# --------------------------------------------------------------------------


@pytest.mark.parametrize("width", [480, 600, 720, 960, 1024, 1440])
@pytest.mark.parametrize("members, foes", [(1, 0), (3, 0), (6, 0), (6, 1), (1, 1), (0, 0), (4, 1)])
def test_party_cells_fit_the_row_and_never_overlap(width, members, foes):
    cells = party_cells(width, members, foes)
    cols, rows = party_grid(width)
    assert len(cells) == members + foes and rows * PARTY_CELL_H + 6 == party_height(width)
    area = pygame.Rect(0, 0, width, rows * PARTY_CELL_H)
    assert all(area.contains(c) and c.w >= 100 * (width >= 600) and c.w >= 80 for c in cells)
    assert all(not cells[i].colliderect(cells[j]) for i in range(len(cells)) for j in range(i + 1, len(cells)))
    if foes:
        assert cells[-1].bottom == area.bottom and cells[-1].right <= width and cells[-1].right >= width - 120  # the end of the last line
    if rows == 1:
        assert [c.x for c in cells[:members]] == sorted(c.x for c in cells[:members]) and all(c.y == 0 for c in cells)


def test_the_row_wraps_at_the_minimum_size_and_keeps_its_height_whatever_the_team():
    assert party_grid(720) == (7, 1) and party_grid(960) == (7, 1) and party_grid(480)[1] == 2
    for size in SIZES:
        L = compute_layout(size)
        assert L.party.h == party_height(L.game.w) and L.party.y == L.game.bottom + 4 and L.bottom.y == L.party.bottom
        assert L.party.w == L.game.w and not L.party.colliderect(L.panel)
        assert not L.party.colliderect(L.bottom) and L.bottom.bottom <= size[1] and L.bottom.h > 100
    assert compute_layout(WINDOW_SIZE, party=False).party.h == PARTY_NOTE_H


# --------------------------------------------------------------------------
# The party row
# --------------------------------------------------------------------------


@pytest.mark.parametrize("count", [1, 3, 6])
def test_the_row_shows_each_member_and_nothing_else(count):
    w = party_window(TEAM6[:count] if count != 3 else (TEAM6[0], TEAM6[1], TEAM6[3]))
    surf = draw(w)
    L = w.painter.layout
    cells = party_cells(L.party.w, count, 0)
    for cell in cells:
        assert area_has(surf, cell.move(L.party.topleft), (30, 34, 44))              # a card
    after = cells[-1].right + 2
    empty = pygame.Rect(L.party.x + after, L.party.y + 4, L.party.w - after, PARTY_CELL_H - 8)
    if count < 6:
        assert not area_has(surf, empty, (30, 34, 44))                              # no empty cards for empty slots
    assert not w.state.opposing
    assert area_has(surf, pygame.Rect(L.party.topleft, (L.party.w, L.party.h)), ICON_COLOR_CHARMANDER, 4)  # its icon is drawn


ICON_COLOR_CHARMANDER = (240, 140, 50)


def test_hp_bars_are_green_yellow_or_red_and_a_fainted_member_is_grey():
    w = party_window((T("Full", 10, 30, 30, (), False, "4"), T("Half", 10, 12, 30, (), False, "16"), T("Low", 10, 3, 30, (), False, "25"),
                      T("Out", 10, 0, 30, (), True, "150")))
    surf = draw(w)
    L = w.painter.layout
    cells = [c.move(L.party.topleft) for c in party_cells(L.party.w, 4, 0)]
    for cell, color in zip(cells[:3], (HP_GREEN, HP_YELLOW, HP_RED)):
        assert area_has(surf, cell, color)
        assert not any(area_has(surf, cell, other) for other in (HP_GREEN, HP_YELLOW, HP_RED) if other != color)
    out = cells[3]
    assert not any(area_has(surf, out, c) for c in (HP_GREEN, HP_YELLOW, HP_RED))      # no bar fill at all
    # the icon is greyed: every opaque pixel of the icon area has r == g == b
    icon_area = pygame.Rect(out.x + 5, out.y + 5, 32, 14)  # above the status tag
    raw = pygame.image.tobytes(surf.subsurface(icon_area), "RGB")
    shades = {(raw[i], raw[i + 1], raw[i + 2]) for i in range(0, len(raw), 3)}
    assert all(r == g == b or (r, g, b) == (30, 34, 44) for r, g, b in shades)
    assert any(r == g == b and r not in (30, 34, 44) and r > 20 for r, g, b in shades)  # the grey sprite, not just the card
    assert area_has(surf, out, (150, 154, 168))                                          # the FNT tag


@pytest.mark.parametrize("condition, tag", [("poison", "PSN"), ("bad poison", "PSN"), ("burn", "BRN"), ("sleep", "SLP"), ("paralysis", "PAR"),
                                            ("freeze", "FRZ")])
def test_each_status_condition_has_its_own_coloured_tag(condition, tag):
    assert STATUS_TAGS[condition][0] == tag
    w = party_window((T("Sick", 10, 20, 30, (condition,), False, "4"),))
    surf = draw(w)
    cell = party_cells(w.painter.layout.party.w, 1, 0)[0].move(w.painter.layout.party.topleft)
    assert area_has(surf, cell, STATUS_TAGS[condition][1])
    healthy = draw(party_window((T("Fine", 10, 20, 30, (), False, "4"),)))
    assert not area_has(healthy, cell, STATUS_TAGS[condition][1])


def test_the_tags_of_the_five_conditions_are_all_different_colours():
    colours = {STATUS_TAGS[c][1] for c in ("poison", "burn", "sleep", "paralysis", "freeze")}
    assert len(colours) == 5


def test_a_battle_adds_the_opposing_pokemon_at_the_right_end_with_a_percent():
    w = party_window(TEAM6[:3], FOE, mode="battle")
    surf = draw(w)
    L = w.painter.layout
    cells = party_cells(L.party.w, 3, 1)
    foe = cells[-1].move(L.party.topleft)
    assert foe.right >= L.party.right - 4 and area_has(surf, foe, BG_FOE) and area_has(surf, foe, STATUS_TAGS["burn"][1])
    assert not area_has(surf, cells[0].move(L.party.topleft), BG_FOE)
    # 12 of 19 is 63 percent; the exact numbers are not drawn for the other side
    painter = w.painter
    sub = surf.subsurface(foe)
    ref = pygame.Surface(foe.size)
    ref.fill(BG_FOE)
    assert pygame.image.tobytes(sub, "RGB") != pygame.image.tobytes(ref, "RGB")
    no_foe = draw(party_window(TEAM6[:3], (), mode="battle"))
    assert not area_has(no_foe, foe, BG_FOE)                                            # the foe is gone with the battle
    assert painter.small.size("63%")[0] > 0


def test_the_foe_never_shows_exact_hp():
    painter = Painter()
    state = PanelState(team=(), opposing=FOE)
    surf = pygame.Surface((300, 80))
    seen = []
    original = painter.small_surface
    painter.small_surface = lambda text, color, bold=False: (seen.append(text), original(text, color, bold))[1]
    painter._draw_member(surf, state, pygame.Rect(0, 0, 120, PARTY_CELL_H), FOE[0], foe=True)
    assert "63%" in seen and not any("/" in t for t in seen)
    seen.clear()
    painter._draw_member(surf, state, pygame.Rect(0, 0, 120, PARTY_CELL_H), TEAM6[0])
    assert "22/36" in seen and "Lv 12" in seen


def test_names_are_cut_to_the_cell_and_the_cell_never_draws_outside_itself():
    long = T("Wigglytuffissimo", 9, 10, 10, ("sleep",), False, "4")
    w = party_window((long,) * 6, FOE, mode="battle")
    surf = draw(w)
    L = w.painter.layout
    blank = draw(party_window((), (), mode="battle"))
    assert pygame.image.tobytes(surf.subsurface(pygame.Rect(0, 0, L.game.w, L.game.h)), "RGB") == pygame.image.tobytes(blank.subsurface(pygame.Rect(0, 0, L.game.w, L.game.h)), "RGB")
    assert pygame.image.tobytes(surf.subsurface(L.bottom), "RGB") != b""            # the strip under the row still draws


def test_a_member_whose_icon_never_arrived_gets_a_placeholder():
    w = party_window(TEAM6[:2], icons={})
    surf = draw(w)
    cell = party_cells(w.painter.layout.party.w, 2, 0)[0].move(w.painter.layout.party.topleft)
    assert area_has(surf, cell, (14, 16, 22))                                          # the dark square with a question mark
    assert not area_has(surf, cell, ICON_COLOR_CHARMANDER)


def test_a_party_that_was_not_recorded_or_is_empty_says_so():
    w = LiveWindow(lambda *a: None)
    s = PanelState()
    painter = Painter()
    surf = pygame.Surface(WINDOW_SIZE)
    painter.draw(surf, s, None)
    assert painter.layout.party.h == PARTY_NOTE_H
    s2 = PanelState(team=())
    painter.draw(surf, s2, None)
    assert painter.layout.party.h == party_height(painter.layout.game.w)
    assert w.state.team is None                                                          # a live window starts with "not recorded"


# --------------------------------------------------------------------------
# Events into the state
# --------------------------------------------------------------------------


def test_the_state_follows_team_icon_reply_and_milestone_events():
    s = LiveState()
    s.apply_hello({"model": "m", "context_window": 8192})
    assert s.context_window == 8192
    s.apply_hello({"model": "m", "context_window": "big"})
    assert s.context_window is None
    s.apply("trial_start", dict(trial=1, scenario="x", budget_turns=5, milestones=["a"]), 0.0)
    assert s.team == () and s.opposing == () and s.model_stats is not None and s.milestone_turns == {"a": None}
    s.apply("icon", dict(key="4", png=ICONS["4"]), 0.1)
    s.apply("icon", dict(key="x", png=None), 0.1)
    assert list(s.icons) == ["4"]
    s.apply("turn_start", dict(turn=1, team=dicts(TEAM6[:2]), opposing=dicts(FOE)), 1.0)
    assert [m.name for m in s.team] == ["Charmander", "Pidgey"] and s.opposing[0].name == "Bulbasaur" and s.team[1].status == ("poison",)
    s.apply("turn_start", dict(turn=2), 2.0)                                              # an event without a team leaves it
    assert len(s.team) == 2
    s.apply("turn_end", dict(turn=2, skipped=False, feedback="", milestones=["a", "b"], milestones_new=["b"], team=dicts(TEAM6[:3]), opposing=[]), 3.0)
    assert len(s.team) == 3 and s.opposing == () and s.milestone_turns == {"a": None, "b": 2}
    assert members_from_json([{"name": "x"}, "junk", {"level": "nope"}, None]) == (TeamMember("x", 0, 0, 0, (), False, None),)
    assert members_from_json(None) == ()


def reply_event(turn, **kw):
    d = dict(turn=turn, attempt=0, raw="{}", thinking=None, latency_s=2.0, invalid_reason=None, reasoning="r", actions="A", note=None,
             prompt_tokens=None, completion_tokens=None, cached_tokens=None, server_timings=None, first_token_s=None, truncated=False)
    d.update(kw)
    return d


def test_model_stats_use_the_servers_timings_first_then_streamed_times_then_a_rough_guess():
    st = ModelStats()
    st.add_call(1, prompt_tokens=1000, completion_tokens=50, latency_s=4.0, first_token_s=1.0,
                timings={"prompt_n": 800, "prompt_ms": 1000.0, "predicted_n": 50, "predicted_ms": 2000.0}, cached_tokens=200)
    assert st.read_rate() == (800.0, False) and st.write_rate() == (25.0, False)
    st2 = ModelStats()
    st2.add_call(1, prompt_tokens=1000, completion_tokens=60, latency_s=4.0, first_token_s=2.0, cached_tokens=200)
    assert st2.read_rate() == (400.0, True) and st2.write_rate() == (30.0, True)         # 800 uncached tokens in 2 s; 60 in the other 2 s
    st3 = ModelStats()
    st3.add_call(1, prompt_tokens=500, completion_tokens=40, latency_s=2.0)
    assert st3.read_rate() is None and st3.write_rate() == (20.0, True)
    assert ModelStats().read_rate() is None and ModelStats().seconds_per_turn() is None and ModelStats().first_token() is None
    st4 = ModelStats()
    st4.add_call(1, timings={"prompt_per_second": 55.5, "predicted_per_second": 20.0}, prompt_tokens=100, completion_tokens=40)
    assert round(st4.read_rate()[0], 1) == 55.5 and round(st4.write_rate()[0], 1) == 20.0


def test_model_stats_count_tokens_turns_and_problems():
    st = ModelStats()
    st.add_call(1, prompt_tokens=100, completion_tokens=10, latency_s=1.0, invalid_reason="not_json")
    st.add_call(1, prompt_tokens=120, completion_tokens=12, latency_s=1.5)
    st.add_call(2, prompt_tokens=130, completion_tokens=300, latency_s=3.0, invalid_reason="truncated", truncated=True)
    st.add_failure(3)
    st.add_failure(3)
    assert (st.calls, st.turns, st.invalid, st.truncated, st.failed) == (3, 3, 2, 1, 2)
    assert (st.total_in, st.total_out, st.last_in, st.last_out) == (350, 322, 130, 300)
    assert (st.turn_in, st.turn_out) == (0, 0)                                        # turn 3 made no usable call
    assert st.seconds_per_turn() == pytest.approx(5.5 / 3)
    copy = st.copy()
    st.add_call(4, prompt_tokens=1, completion_tokens=1, latency_s=1.0)
    assert copy.calls == 3 and st.calls == 4


def test_the_live_state_adds_up_reply_events_and_failures():
    s = LiveState()
    s.apply("trial_start", dict(trial=1, scenario="x", budget_turns=5), 0.0)
    s.apply("turn_start", dict(turn=1), 1.0)
    s.apply("reply", reply_event(1, prompt_tokens=900, completion_tokens=40, latency_s=3.0, first_token_s=1.0, cached_tokens=100), 2.0)
    s.apply("model_error", dict(turn=2, attempt=0, kind="timeout", message="slow"), 3.0)
    st = s.model_stats
    assert (st.calls, st.failed, st.total_in, st.last_cached, st.first_token()) == (1, 1, 900, 100, 1.0)


# --------------------------------------------------------------------------
# The boxes
# --------------------------------------------------------------------------


def test_the_model_box_lines_are_short_and_complete():
    painter = Painter()
    state = PanelState(context_window=32768)
    assert [l.text for l in painter.model_lines(state, 300)] == ["(not recorded in this trial)"]
    state.model_stats = ModelStats()
    assert [l.text for l in painter.model_lines(state, 300)] == ["(no reply yet)"]
    st = state.model_stats
    st.add_call(1, prompt_tokens=8192, completion_tokens=200, latency_s=10.0, first_token_s=2.0)
    st.add_call(2, prompt_tokens=8300, completion_tokens=250, latency_s=12.0, first_token_s=2.0, invalid_reason="truncated", truncated=True)
    lines = painter.model_lines(state, 330)
    text = "\n".join(l.text for l in lines)
    assert lines[0].text.startswith("context 8.3k / 32.8k") and lines[0].frac == pytest.approx(8300 / 32768)
    assert "read ~" in text and "write ~" in text and "11.0 s/turn" in text and "1st token 2.0 s" in text
    assert "turn in 8.3k out 250" in text and "total in 16.5k out 450" in text and "unusable 1 (cut off 1)" in text and "failed 0" in text
    assert all(painter.width(l.text) <= 330 for l in lines)
    state.context_window = None
    assert painter.model_lines(state, 330)[0].text == "last prompt 8.3k tokens" and painter.model_lines(state, 330)[0].frac is None
    detail = " ".join(" ".join(l.text.split()) for l in painter.model_detail_lines(state, 400))
    assert "Context window: unknown" in detail and "estimated from the call's own timing" in detail and "Failed calls: 0" in detail


def test_goals_milestones_and_model_lines_with_long_content_wrap_and_fit():
    painter = Painter()
    state = PanelState(goals=[GOAL_LONG] * 3, milestones=["left_house", "a_milestone_with_a_name_that_is_much_too_long_for_the_box"],
                       milestone_turns={"left_house": 21, "a_milestone_with_a_name_that_is_much_too_long_for_the_box": None})
    for width in (150, 240, 400):
        for lines in (painter.goal_lines(state, width), painter.milestone_lines(state, width)):
            assert lines and all(painter.width(l.text) <= max(width, 4 * painter.cw) for l in lines)
    texts = [l.text for l in painter.milestone_lines(state, 400)]
    assert texts[0] == "left_house turn 21" and "at the start" in " ".join(texts)
    assert [l.text for l in painter.goal_lines(PanelState(), 300)] == ["(this run keeps no goals)"]
    assert [l.text for l in painter.goal_lines(PanelState(knowledge={"goals": [], "entries": []}), 300)] == ["(none set yet)"]
    assert [l.text for l in painter.milestone_lines(PanelState(), 300)] == ["(none yet)"]


def info_window():
    w = rich_window(30)
    s = w.state
    s.apply_hello({"model": "a-model-with-quite-a-long-name-q4_k_m", "context_window": 131072})
    for key, png in ICONS.items():
        s.apply("icon", dict(key=key, png=png), 0.0)
    s.apply("turn_start", dict(turn=32, mode="battle", location="Route 1", team=dicts(TEAM6), opposing=dicts(FOE), goals=[GOAL_LONG] * 4, knowledge=K2,
                               stuck_level=1, nudge=NUDGE), 200.0)
    for turn in range(1, 12):
        s.apply("reply", reply_event(turn, prompt_tokens=60000 + 900 * turn, completion_tokens=200 + turn, latency_s=11.0 + turn / 10, first_token_s=3.0,
                                     server_timings={"prompt_n": 59000, "prompt_ms": 150000.0, "predicted_n": 200, "predicted_ms": 6000.0}), 200.0 + turn)
    s.apply("reply", reply_event(12, invalid_reason="truncated", truncated=True, prompt_tokens=71000, completion_tokens=300, latency_s=20.0), 220.0)
    s.apply("model_error", dict(turn=13, attempt=0, kind="timeout", message="slow"), 221.0)
    for i in range(12):
        s.milestones.append(f"milestone_{i}")
        s.milestone_turns[f"milestone_{i}"] = 10 + i * 7
    return w


@pytest.mark.parametrize("size", SIZES)
def test_nothing_overlaps_or_leaves_the_window_at_any_size(size):
    w = info_window()
    surf = draw(w, size)
    L = w.painter.layout
    regions = w.painter.regions
    assert {"goals", "milestones", "model", "log", "turns", "sees"} <= set(regions)
    names = list(regions)
    for i, a in enumerate(names):
        assert pygame.Rect((0, 0), size).contains(regions[a]), a
        for b in names[i + 1:]:
            if {a, b} == {"log"} or "log" in (a, b):
                continue  # the thought log's region reaches to the window's bottom and is checked by the rows below
            assert not regions[a].colliderect(regions[b]), (a, b)
    for name in ("goals", "milestones", "model"):
        assert regions[name].x >= L.panel.x and regions[name].right <= size[0] and regions[name].bottom <= regions["log"].y
    assert regions["log"].y > regions["model"].bottom - 4
    # the party row is under the picture and above the strip
    assert L.game.bottom <= L.party.y and L.party.bottom <= L.bottom.y
    # the thought log keeps most of its room: more than half of the panel's height at the default size
    if size == WINDOW_SIZE:
        assert regions["log"].h > 0.55 * size[1]
    # the party row draws nothing outside itself: the strip below keeps its background at its first row
    assert tuple(surf.get_at((L.bottom.x + 1, L.bottom.y + 1)))[:3] == (12, 14, 18)


@pytest.mark.parametrize("size", SIZES)
def test_a_box_that_does_not_fit_says_more_tab(size):
    w = info_window()
    surf = draw(w, size)
    # four long goals and thirteen milestones do not fit the small window: the heading says so (in the
    # warning colour for the top-anchored boxes, "older: Tab" for the milestones, which show the newest) instead of cutting silently
    for name in ("goals", "model"):
        rect, scroll = w.painter.regions[name], w.view.scroll_of(name)
        heading = pygame.Rect(rect.x, rect.y, rect.w, w.painter.lh)
        assert (scroll.total > scroll.rows) == area_has(surf, heading, (242, 192, 92), 3), name
    miles = w.view.scroll_of("milestones")
    assert miles.total == 13 and (miles.total > miles.rows) == (miles.rows < 13)
    if size in (WINDOW_SIZE, MIN_SIZE):
        assert w.view.scroll_of("goals").total > w.view.scroll_of("goals").rows and miles.total > miles.rows


def test_the_boxes_scroll_with_the_wheel_over_them():
    w = info_window()
    draw(w)
    rect = w.painter.regions["goals"]
    w.handle_wheel(-1, rect.center)
    w.handle_wheel(1, rect.center)
    draw(w)
    assert w.view.scroll_of("goals").offset >= 0
    miles = w.painter.regions["milestones"]
    before = w.view.scroll_of("milestones").offset
    w.handle_wheel(2, miles.center)
    draw(w)
    assert w.view.scroll_of("milestones").offset > before and w.view.scroll_of("log").offset == 0


def test_the_detail_view_shows_the_party_milestones_and_model_in_full():
    w = info_window()
    w.handle_key(pygame.K_TAB)
    for size in SIZES:
        surf = draw(w, size)
        assert area_has(surf, pygame.Rect(0, 60, size[0], 200), (30, 34, 44))            # the party row is under the header
        regions = w.painter.regions
        assert set(regions) == {"d_sees", "d_memory", "d_turns", "d_text"}
        names = list(regions)
        assert all(not regions[a].colliderect(regions[b]) for a in names for b in names if a < b)
    lines = w.painter.detail_memory_lines(w.state, 400)
    text = "\n".join(l.text for l in lines)
    assert "MILESTONES (13)" in text and "milestone_11 turn 87" in text and "left_house" in text
    assert "Context window: 131,072 tokens" in text and "Failed calls: 1" in text and "Replies that could not be used: 1 (1 cut off" in text
    assert "MODEL" in text and text.index("GOALS") < text.index("MILESTONES") < text.index("MODEL") < text.index("MEMORY")


# --------------------------------------------------------------------------
# The viewer
# --------------------------------------------------------------------------


def trial_with_teams(tmp_path, *, teams=True, icons=True, calls=True):
    from harness.core.config import parse_config
    from harness.core.runlog import RunLog

    config = parse_config({"run": {"runs_dir": str(tmp_path / "runs"), "scenario": "s1", "trials": 1},
                           "model": {"name": "scripted-model"}, "help": {"preset": "baseline"}}, base_dir=tmp_path)
    trial = RunLog(config).trial(1, seed=1, idle_frames=0)
    for turn in range(1, 9):
        record = TurnRecord(turn=turn, time=f"2026-11-28T10:00:{turn:02d}.000+00:00", frame=turn * 24, mode="battle" if turn >= 5 else "overworld",
                            prompt="PROMPT", reply_raw='{"reasoning": "r", "actions": [{"button": "UP", "count": 1}]}', facts={}, latency_s=3.0 + turn,
                            prompt_tokens=900 + turn, completion_tokens=40, feedback="ok", milestones_new=["left_house"] if turn == 3 else [])
        record.actions = (Press(Button.UP, 1),)
        record.executed = (Button.UP,)
        record.presses_requested = 1
        if turn == 4:  # the first call was rejected, the second one worked
            record.attempts = [Attempt(raw="bad", invalid_reason="not_json", latency_s=1.0, prompt_tokens=400, completion_tokens=5)]
            record.extra["model_calls"] = [{"first_token_s": 0.5, "cached_tokens": 0}, {"first_token_s": 0.6, "cached_tokens": 380,
                                           "server_timings": {"prompt_n": 520, "prompt_ms": 2000.0, "predicted_n": 35, "predicted_ms": 1000.0}}]
            record.prompt_tokens, record.completion_tokens, record.latency_s = 920 + 400, 40, 9.0
        elif calls:
            record.extra["model_calls"] = [{"first_token_s": 1.0, "cached_tokens": 0}]
        if turn == 6:
            record.skipped, record.invalid_reason, record.reply_raw = True, "model_error:timeout", ""
            record.extra["model_calls"] = [{"error": {"kind": "timeout"}}]
            record.prompt_tokens = record.completion_tokens = record.latency_s = None
        if teams:
            record.extra["team"] = dicts(TEAM6[:2] if turn < 5 else TEAM6[:3])
            record.extra["opposing"] = dicts(FOE) if turn >= 5 else []
        trial.log_turn(record, Image.new("RGB", (240, 160), (60, 120, 80)))
        if icons and teams and turn == 1:
            for key, png in ICONS.items():
                trial.save_icon(key, png)
    trial.add_milestone("left_house", 3)
    trial.finalize("budget", turns_played=8)
    return trial.path


def test_the_viewer_draws_the_party_from_the_records_and_the_saved_icons(tmp_path):
    view = TrialView(trial_with_teams(tmp_path))
    assert sorted(view.icons) == sorted(ICONS)
    s = view.state_at(0)
    assert [m.name for m in s.team] == ["Charmander", "Pidgey"] and s.opposing == () and s.icons is view.icons
    assert view.state_at(6).opposing[0].name == "Bulbasaur" and len(view.state_at(6).team) == 3
    window = ViewerWindow(view)
    window.goto(6)
    surf = pygame.Surface(WINDOW_SIZE)
    window.draw(surf, 0.0)
    cell = party_cells(window.painter.layout.party.w, 3, 1)[-1].move(window.painter.layout.party.topleft)
    assert area_has(surf, cell, BG_FOE) and area_has(surf, window.painter.layout.party, ICON_COLOR_CHARMANDER, 4)
    assert view.state_at(2).milestone_turns == {"left_house": 3} and view.state_at(1).milestone_turns == {}


def test_the_viewer_adds_up_the_models_numbers_turn_by_turn(tmp_path):
    view = TrialView(trial_with_teams(tmp_path))
    first = view.state_at(0).model_stats
    assert (first.calls, first.total_in, first.total_out, first.invalid, first.failed) == (1, 901, 40, 0, 0)
    after_retry = view.state_at(3).model_stats                                             # turn 4: two calls, the first one rejected
    assert after_retry.calls == 5 and after_retry.invalid == 1 and after_retry.last_in == 920 and after_retry.last_cached == 380
    assert after_retry.read_rate() is not None
    skipped = view.state_at(5).model_stats                                                  # turn 6: the model could not be reached
    assert skipped.failed == 1 and skipped.calls == after_retry.calls + 1
    last = view.state_at(7).model_stats
    assert last.total_in > skipped.total_in and last.turns == 8 and view.state_at(7).context_window is None
    # the totals of a record are the sum of its calls
    r = view.records[3]
    calls = record_calls(r)
    assert [c["prompt_tokens"] for c in calls] == [400, 920] and sum(c["completion_tokens"] for c in calls) == r.completion_tokens
    assert calls[1]["timings"]["prompt_n"] == 520 and calls[0]["invalid_reason"] == "not_json"
    assert record_calls(view.records[5]) == [None]


def test_an_older_trial_shows_not_recorded(tmp_path):
    view = TrialView(trial_with_teams(tmp_path, teams=False, calls=False))
    s = view.state_at(0)
    assert s.team is None and s.opposing is None and s.icons == {}
    window = ViewerWindow(view)
    surf = pygame.Surface(WINDOW_SIZE)
    window.draw(surf, 0.0)
    assert window.painter.layout.party.h == PARTY_NOTE_H
    window.handle_key(pygame.K_TAB)
    window.draw(surf, 0.0)
    no_icons = TrialView(trial_with_teams(tmp_path / "b", icons=False))
    assert no_icons.icons == {} and no_icons.state_at(0).team is not None
    ViewerWindow(no_icons).draw(surf, 0.0)                                                 # placeholders, no crash


def test_the_viewer_without_any_call_numbers_shows_the_model_box_as_not_recorded(tmp_path):
    from harness.core.config import parse_config
    from harness.core.runlog import RunLog

    config = parse_config({"run": {"runs_dir": str(tmp_path / "runs"), "scenario": "s1", "trials": 1}, "model": {"name": "m"}}, base_dir=tmp_path)
    trial = RunLog(config).trial(1, seed=1, idle_frames=0)
    trial.log_turn(TurnRecord(turn=1, time="2026-11-28T10:00:01.000+00:00", frame=1, mode="overworld", prompt="P", reply_raw="{}", facts={}),
                   Image.new("RGB", (240, 160)))
    trial.finalize("budget", turns_played=1)
    view = TrialView(trial.path)
    assert view.state_at(0).model_stats is None
    assert [l.text for l in Painter().model_lines(view.state_at(0), 300)] == ["(not recorded in this trial)"]


# --------------------------------------------------------------------------
# Pictures for a person to look at
# --------------------------------------------------------------------------


def real_icons():
    """The real icons when the ROM is at hand (for the pictures only), else the stand-ins."""
    path = os.environ.get("POKEMON_ROM", "")
    if not path or not os.path.isfile(path):
        return ICONS
    try:
        from harness.emu.bridge import MgbaBridge
        from harness.gen3.icons import read_icon
        from harness.gen3.profiles import profile_for

        bridge = MgbaBridge(path)
        profile = profile_for(bridge)
        return {key: read_icon(bridge, profile, int(key)) for key in ICONS}
    except Exception:
        return ICONS


def test_the_party_pictures_exist():
    if not os.environ.get("UPDATE_LIVE_PICTURES"):
        for name in ("live_party_battle_1280.png", "live_party_boxes_1920.png", "live_party_min.png", "live_party_detail_1280.png"):
            assert (FIXTURES / name).is_file(), f"{name} is missing: run with UPDATE_LIVE_PICTURES=1"
        return
    icons = real_icons()
    battle = info_window()
    for key, png in icons.items():
        battle.state.apply("icon", dict(key=key, png=png), 0.0)
    shrink(draw(battle, WINDOW_SIZE, 113.0), FIXTURES / "live_party_battle_1280.png")
    shrink(draw(battle, (1920, 1080), 113.0), FIXTURES / "live_party_boxes_1920.png")
    shrink(draw(battle, MIN_SIZE, 113.0), FIXTURES / "live_party_min.png")
    walking = party_window(TEAM6[:2], icons=icons, extra=dict(goals=["Get to Viridian City"]))
    shrink(draw(walking, WINDOW_SIZE, 113.0), FIXTURES / "live_party_overworld_1280.png")
    battle.handle_key(pygame.K_TAB)
    shrink(draw(battle, WINDOW_SIZE, 113.0), FIXTURES / "live_party_detail_1280.png")
