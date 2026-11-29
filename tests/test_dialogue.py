"""Dialogue a viewer can read (WP8.8): text boxes reported as they go by, the reading pause, the panel.

The fake-game tests need no ROM: the loop's ``text_box`` events from a corridor game that talks, the
reading pause with an injected clock and sleep (nothing really waits), the window's state and the
viewer. The ``rom`` tests talk to Mom in the real game with auto-advance and show that each box is
reported once and in order, and that holding for it leaves the emulator exactly as without it.
Pictures of the panel are drawn off screen at two sizes (kept in ``tests/fixtures/live/`` with
``UPDATE_LIVE_PICTURES=1``).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
pygame = pytest.importorskip("pygame")
from PIL import Image  # noqa: E402

from harness.core.config import parse_config  # noqa: E402
from harness.core.interfaces import ActResult, Button, Press, Scenario  # noqa: E402
from harness.core.loop import run_trial  # noqa: E402
from harness.core.operator import write_command  # noqa: E402
from harness.core.runlog import RunLog, TurnRecord  # noqa: E402
from harness.emu.watched import (  # noqa: E402
    READ_MAX_S, READ_MIN_S, WatchedBridge, reading_seconds, unread_chars,
)
from harness.live import protocol as P  # noqa: E402
from harness.live.render import MIN_SIZE, WINDOW_SIZE  # noqa: E402
from harness.live.state import LiveState, TextSeen, add_text_seen, join_box  # noqa: E402
from harness.live.viewer import TrialView, ViewerWindow, dialog_message  # noqa: E402
from harness.live.window import LiveWindow  # noqa: E402
from tests.test_live import FIXTURES, rgb_frame, shrink  # noqa: E402
from tests.test_loop import CorridorGame, ScriptedModel, reply  # noqa: E402
from tests.test_watched_bridge import Clock, FakeInner, Sink  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
MOM = ("MOM: …Right.\nAll boys leave home someday.", "All boys leave home someday.\nIt said so on TV.",
       "Oh, yes. PROF. OAK, next door, was\nlooking for you.")
MOM_SEEN = "MOM: …Right.\nAll boys leave home someday.\nIt said so on TV."   # MOM[0] and MOM[1]: one box, scrolled


@pytest.fixture(scope="module", autouse=True)
def _pygame():
    pygame.display.init()
    pygame.font.init()
    yield


# --------------------------------------------------------------------------
# The reading time
# --------------------------------------------------------------------------


def test_reading_time_has_a_floor_a_cap_and_follows_the_speed():
    assert reading_seconds(50, 25, 2.0) == pytest.approx(2.0)
    assert reading_seconds(5, 25, 2.0) == READ_MIN_S == 0.8 and reading_seconds(500, 25, 2.0) == READ_MAX_S == 4.0
    assert reading_seconds(50, 25, 1.0) == reading_seconds(50, 25, 0.5) == pytest.approx(2.0)  # slower: the whole time
    assert reading_seconds(50, 25, 4.0) == pytest.approx(1.0) and reading_seconds(50, 25, 16.0) == pytest.approx(0.25)
    assert reading_seconds(50, 25, 0.0) == 0.0  # "max": no pause at all
    assert reading_seconds(50, 0, 2.0) == 0.0 and reading_seconds(0, 25, 2.0) == 0.0
    assert reading_seconds(50, 10, 2.0) == pytest.approx(4.0)  # a slow reader hits the cap


def test_a_box_that_scrolled_on_counts_only_its_new_line():
    assert unread_chars(None, MOM[1]) == len("All boys leave home someday.") + len("It said so on TV.")
    assert unread_chars(MOM[0], MOM[1]) == len("It said so on TV.")
    assert unread_chars(MOM[1], MOM[2]) == len("Oh, yes. PROF. OAK, next door, was") + len("looking for you.")
    assert unread_chars("x", "") == 0


def watched(speed=2.0, read_speed=25.0, sink=None, should_stop=None):
    clock = Clock()
    inner = FakeInner()
    sink = sink or Sink(speed=speed)
    bridge = WatchedBridge(inner, sink, speed, clock=clock, sleep=clock.sleep, read_speed=read_speed, should_stop=should_stop)
    return bridge, inner, sink, clock


def box(text, *, new=False, advance=True, by="auto"):
    return dict(turn=3, text=text, mode="other", new=new, advance=advance, by=by)


def test_the_hold_comes_only_for_a_box_the_model_or_auto_advance_moves_past():
    bridge, inner, sink, clock = watched()
    bridge.step(10)
    calls = list(inner.calls)
    assert bridge.text_box(box("Hello there! Welcome to the world of POKeMON!", new=True)) == pytest.approx(45 / 25 * 1.0)
    assert bridge.text_box(box("Glad to meet you!", by="model")) == pytest.approx(READ_MIN_S)
    for skipped in (box("A person's own press.", by="operator"), box("Went by on its own.", advance=False, by=None),
                    box("The screen the act ended on.", advance=False, by=None), box("", by="auto")):
        assert bridge.text_box(skipped) == 0.0
    assert inner.calls == calls  # holding never sets a key or steps a frame
    assert bridge.held_s == pytest.approx(45 / 25 + READ_MIN_S)


def test_the_newest_frame_is_on_screen_before_the_hold():
    bridge, inner, sink, clock = watched(speed=0.0)
    bridge.step(30)  # at "max" the rate limit kept the newest frame back
    assert bridge._unsent
    sink._speed = 2.0
    before = len(sink.frames)
    bridge.text_box(box("Look at this box."))
    assert len(sink.frames) == before + 1 and sink.frames[-1][2] == inner.frame().tobytes()


def test_a_scrolled_box_holds_for_its_new_line_only():
    bridge, *_ = watched(read_speed=5.0)
    assert bridge.text_box(box(MOM[0], new=True)) == pytest.approx(READ_MAX_S)
    assert bridge.text_box(box(MOM[1])) == pytest.approx(len("It said so on TV.") / 5.0)
    bridge.text_box(box("Another talk.\nIt said so on TV.", new=True))  # a new conversation: no line was read before it
    assert bridge.text_box(box("It said so on TV.\nAgain!", new=True)) == pytest.approx(READ_MAX_S)


def test_the_hold_follows_the_speed_while_it_runs_and_stops_when_nobody_watches():
    sink = Sink(speed=2.0)
    bridge, inner, _, clock = watched(sink=sink, read_speed=5.0)
    original = clock.sleep
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        original(seconds)
        if len(slept) == 4:
            sink._speed = 16.0  # the person pressed + three times: an eighth of the time is left
    bridge._sleep = sleep
    held = bridge.text_box(box("x" * 100))
    assert held == pytest.approx(READ_MAX_S / 8, abs=0.06) and max(slept) <= 0.05 + 1e-9
    sink._speed = 0.0
    assert bridge.text_box(box("y" * 100)) == 0.0  # "max"
    sink._speed = 2.0

    start = clock.slept

    def die(seconds):
        original(seconds)
        if clock.slept - start > 1.0:
            sink.alive = False  # the window was closed mid-hold
    bridge._sleep = die
    bridge.text_box(box("z" * 100))
    assert clock.slept - start < 1.1
    assert bridge.text_box(box("w" * 100)) == 0.0  # nobody watches: no hold at all


def test_the_hold_ends_when_the_run_is_stopping_and_read_speed_zero_never_holds():
    stop = {"now": False}
    bridge, inner, sink, clock = watched(read_speed=5.0, should_stop=lambda: stop["now"])
    original = clock.sleep

    def sleep(seconds):
        original(seconds)
        stop["now"] = clock.slept > 1.0  # Ctrl-C after a second
    bridge._sleep = sleep
    assert bridge.text_box(box("q" * 100)) == pytest.approx(1.0, abs=0.06)
    assert bridge.text_box(box("r" * 100)) == 0.0
    off, *_ = watched(read_speed=0.0)
    assert off.text_box(box("s" * 100)) == 0.0
    with pytest.raises(ValueError):
        watched(read_speed=-1)


def test_after_a_hold_the_game_is_paced_from_now_and_does_not_race():
    bridge, inner, sink, clock = watched(speed=1.0)
    sink._speed = 1.0
    bridge.step(10)
    bridge.text_box(box("A box of some length to read.", new=True))
    before = clock.slept
    bridge.step(10)
    assert clock.slept - before == pytest.approx(9 / (16_777_216 / 280_896), rel=1e-6)


# --------------------------------------------------------------------------
# The loop passes the boxes on (a fake game that talks)
# --------------------------------------------------------------------------


class TalkingCorridor(CorridorGame):
    """The corridor, with a person at its start: A talks (three boxes, the last two paged by
    auto-advance when it is on), and the box the act ends on is reported too."""

    def __init__(self):
        super().__init__(length=5, seen_text=())
        self.on_text_box = None
        self.set_during: list[bool] = []

    def act(self, presses, *, auto_advance_text=False):
        self.set_during.append(self.on_text_box is not None)
        result = super().act(presses, auto_advance_text=auto_advance_text)
        tell = self.on_text_box or (lambda info: None)
        if any(p.button is Button.A for p in presses):
            tell({"text": "Hi!\nI'm in the way.", "mode": "other", "new": True, "advance": True, "auto": False, "button": "A"})
            if auto_advance_text:
                tell({"text": "I'm in the way.\nGo around me.", "mode": "other", "new": False, "advance": True, "auto": True, "button": "A"})
                tell({"text": "Bye!", "mode": "other", "new": False, "advance": False, "auto": False, "button": None})
        return result


def talk_trial(tmp_path, script, *, auto=True, observer=None, budget=3, paused_presses=()):
    config = parse_config({"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 50},
                           "help": {"preset": "baseline", "auto_advance_text": auto}}, base_dir=tmp_path)
    game = TalkingCorridor()
    trial = RunLog(config).trial(1, seed=5, idle_frames=0)
    for button in paused_presses:
        write_command(trial.turns_path.parent / "operator", "press", button)
    if paused_presses:
        write_command(trial.turns_path.parent / "operator", "resume", "")
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", "reached_end", budget)
    result = run_trial(config, game, ScriptedModel(script), trial, scenario, seed=5, idle_frames=0, sleep=lambda s: None,
                       observer=observer, start_paused=bool(paused_presses))
    return result, game, trial


def test_boxes_reach_the_observer_between_the_reply_and_the_end_of_the_turn(tmp_path):
    events = []
    result, game, _ = talk_trial(tmp_path, [reply([{"button": "A"}]), reply([{"button": "RIGHT"}])],
                                 observer=lambda name, data: events.append((name, data)))
    names = [n for n, _ in events if n in ("reply", "text_box", "turn_end")]
    assert names[:5] == ["reply", "text_box", "text_box", "text_box", "turn_end"]
    boxes = [d for n, d in events if n == "text_box"]
    assert [(d["turn"], d["text"], d["new"], d["advance"], d["by"]) for d in boxes] == [
        (1, "Hi!\nI'm in the way.", True, True, "model"),
        (1, "I'm in the way.\nGo around me.", False, True, "auto"),
        (1, "Bye!", False, False, None),
    ]
    assert boxes[0]["mode"] == "other"
    assert game.set_during[:2] == [True, True] and game.on_text_box is None  # set for the trial, cleared at its end


def test_without_an_observer_the_adapter_is_never_given_a_callback(tmp_path):
    _, game, _ = talk_trial(tmp_path, [reply([{"button": "A"}])], budget=2)
    assert game.set_during == [False, False] and game.on_text_box is None


def test_a_persons_own_press_is_marked_operator(tmp_path):
    events = []
    talk_trial(tmp_path, [reply([{"button": "RIGHT"}])], observer=lambda name, data: events.append((name, data)),
               paused_presses=["A"], budget=2)
    boxes = [d for n, d in events if n == "text_box"]
    assert [(d["turn"], d["by"], d["advance"]) for d in boxes] == [(1, "operator", True)]
    assert [n for n, _ in events].index("text_box") < [n for n, _ in events].index("manual_press")


def test_the_reading_pause_on_the_fake_game_holds_for_the_model_and_auto_advance_only(tmp_path):
    """The run's wiring (``harness.__main__``): every event to the window, then text_box to the bridge's hold."""
    bridge, inner, sink, clock = watched(read_speed=10.0)
    sent = []

    def observer(name, data):
        sent.append(name)
        if name == "text_box":
            bridge.text_box(data)

    held = {}
    script = [reply([{"button": "A"}]), reply([{"button": "RIGHT"}])]
    result_a, game_a, trial_a = talk_trial(tmp_path / "a", script, observer=observer, paused_presses=["A"])
    held["with"] = clock.slept
    result_b, game_b, trial_b = talk_trial(tmp_path / "b", script, paused_presses=["A"])
    # the operator's A: no hold; the model's A: "Hi!" and "I'm in the way." (18 characters at 10 a second) -> 1.8 s;
    # auto-advance: the new line only, "Go around me." (13) -> 1.3 s; "Bye!" is the end of the act: no hold
    assert held["with"] == pytest.approx(1.8 + 1.3)
    assert (result_a.turns, result_a.end_reason, game_a.x) == (result_b.turns, result_b.end_reason, game_b.x)
    a = [json.loads(line) for line in trial_a.turns_path.read_text().splitlines()]
    b = [json.loads(line) for line in trial_b.turns_path.read_text().splitlines()]
    for ra, rb in zip(a, b):
        for key in ("time", "latency_s"):
            ra.pop(key), rb.pop(key)
    assert a == b and inner.calls == []


# --------------------------------------------------------------------------
# The window's state
# --------------------------------------------------------------------------


def test_join_box_joins_a_box_that_scrolled_on_and_skips_a_repeat():
    boxes: list[str] = []
    for text in MOM:
        assert join_box(boxes, text)
    assert boxes == ["MOM: …Right.\nAll boys leave home someday.\nIt said so on TV.", MOM[2]]
    assert not join_box(boxes, MOM[2]) and not join_box(boxes, "")
    record: list[TextSeen] = []
    add_text_seen(record, 4, MOM[0], True)
    first = record[0]
    add_text_seen(record, 4, MOM[1], False)
    add_text_seen(record, 5, MOM[2], False)
    add_text_seen(record, 5, MOM[2], False)
    add_text_seen(record, 9, "Hi!", True)
    assert [(r.turn, r.text, r.new) for r in record] == [(4, boxes[0], True), (5, MOM[2], False), (9, "Hi!", True)]
    assert first.text == MOM[0]  # an entry handed out earlier is not changed


def test_the_window_keeps_the_last_conversation_until_the_next_begins():
    s = LiveState()
    s.apply("trial_start", dict(trial=1, scenario="s2", budget_turns=10, milestones=[]), 0.0)
    for text, new in zip(MOM, (True, False, False)):
        s.apply("text_box", dict(turn=4, text=text, mode="other", new=new, advance=True, by="auto"), 1.0)
    assert s.dialogue == ["MOM: …Right.\nAll boys leave home someday.\nIt said so on TV.", MOM[2]] and s.dialogue_note == "turn 4"
    s.apply("turn_end", dict(turn=4, skipped=False, feedback="x", seen_text=list(MOM)), 2.0)
    s.apply("turn_start", dict(turn=5, mode="overworld", dialog_text=None), 3.0)
    assert len(s.dialogue) == 2  # turns without text keep it on screen
    s.apply("text_box", dict(turn=6, text="PALLET TOWN\nShades of your journey await!", mode="other", new=False), 4.0)
    assert len(s.dialogue) == 3 and s.dialogue_note == "turns 4-6"  # the same conversation (no new flag)
    s.apply("text_box", dict(turn=7, text="RIVAL BLUE\nwould like to battle!", mode="battle", new=True), 5.0)
    assert s.dialogue == ["RIVAL BLUE\nwould like to battle!"] and s.dialogue_note == "turn 7"
    assert [(t.turn, t.new) for t in s.text_seen] == [(4, True), (4, False), (6, False), (7, True)]
    s.apply("text_box", dict(turn=7, text="  ", new=False), 6.0)  # nothing to show: ignored
    s.apply("text_box", dict(turn=7, text=None), 6.0)
    assert len(s.text_seen) == 4
    s.apply("trial_start", dict(trial=2, scenario="s2", budget_turns=10, milestones=[]), 7.0)
    assert s.dialogue == [] and s.dialogue_note == "" and len(s.text_seen) == 0


def test_the_viewer_reads_the_dialog_message_without_menus():
    assert dialog_message("So, RED, you're claiming the\nFIRE POKéMON CHARMANDER?\n> YES\n  NO") == \
        "So, RED, you're claiming the\nFIRE POKéMON CHARMANDER?"
    assert dialog_message("What will CHARMANDER do?\n> FIGHT\n  BAG\n  POKéMON\n  RUN") is None
    assert dialog_message("> POKéDEX\n  POKéMON") is None and dialog_message(None) is None and dialog_message("") is None
    assert dialog_message("It's crammed full of POKéMON\nbooks.") == "It's crammed full of POKéMON\nbooks."


# --------------------------------------------------------------------------
# Pictures
# --------------------------------------------------------------------------


def talking_window() -> LiveWindow:
    """A live window in the middle of the rival's challenge: an earlier talk, then the battle starting."""
    from tests.test_live_layout import rich_window
    window = rich_window(turns=30)
    s = window.state
    for text, new in zip(MOM, (True, False, False)):
        s.apply("text_box", dict(turn=12, text=text, mode="other", new=new, advance=True, by="auto"), 50.0)
    for text, new in (("BLUE: Wait, RED!\nLet's check out our POKéMON!", True), ("Come on, I'll take you on!", False)):
        s.apply("text_box", dict(turn=31, text=text, mode="other", new=new, advance=True, by="auto"), 101.0)
    for text, new in (("RIVAL BLUE\nwould like to battle!", True), ("RIVAL BLUE sent\nout SQUIRTLE!", False),
                      ("Go! CHARMANDER!", False), ("OAK: Oh, for Pete's sake…\nSo pushy, as always.", False)):
        s.apply("text_box", dict(turn=31, text=text, mode="battle", new=new, advance=new is False, by="auto"), 102.0)
    return window


def draw(window, size):
    surf = pygame.Surface(size)
    window.draw(surf, 110.0)
    return surf


def region_text_colour(surf, rect, colour, tolerance=40):
    return any(sum(abs(a - b) for a, b in zip(tuple(surf.get_at((x, y)))[:3], colour)) < tolerance
               for x in range(rect.x, rect.right, 2) for y in range(rect.y, rect.bottom, 2))


@pytest.mark.parametrize("size, name", [(WINDOW_SIZE, "live_dialogue_1280.png"), (MIN_SIZE, "live_dialogue_min.png")])
def test_the_dialogue_panel_sits_under_the_party_row_beside_nothing_it_could_cover(tmp_path, size, name):
    window = talking_window()
    surf = draw(window, size)
    L, regions = window.painter.layout, window.painter.regions
    talk = regions["dialogue"]
    assert L.bottom.contains(talk) and talk.right <= L.turns.right and talk.bottom <= regions["turns"].y
    assert not talk.colliderect(L.game) and not talk.colliderect(L.party) and not talk.colliderect(L.panel)
    assert not talk.colliderect(regions["sees"]) and not talk.colliderect(regions["memory"])
    # the newest box is shown in full and bright; the older ones of this conversation are scrolled back (older: Tab)
    p = window.painter
    lines = p.dialogue_lines(window.state, p.text_width(talk))
    shown = [l.text for l in lines[window.view.scroll_of("dialogue").span()[0]:]]
    assert shown[-2:] == ["› OAK: Oh, for Pete's sake…", "  So pushy, as always."] and lines[-1].color != lines[0].color
    assert all("MOM" not in l.text for l in lines)  # the talk before was replaced by this one
    assert region_text_colour(surf, talk, (226, 229, 236))
    save_to = FIXTURES / name if os.environ.get("UPDATE_LIVE_PICTURES") else tmp_path / name
    shrink(surf, save_to)
    assert save_to.stat().st_size > 5_000


def test_a_long_box_wraps_in_the_panel_and_long_text_never_leaves_it():
    window = talking_window()
    window.state.apply("text_box", dict(turn=32, text="word " * 200, mode="other", new=True), 103.0)
    for size in (WINDOW_SIZE, MIN_SIZE, (1920, 1080)):
        surf_a = draw(window, size)
        talk = window.painter.regions["dialogue"]
        lines = window.painter.dialogue_lines(window.state, window.painter.text_width(talk))
        assert len(lines) > 5 and all(window.painter.width(l.text) <= window.painter.text_width(talk) for l in lines)
        window.state.apply("text_box", dict(turn=32, text="Z" * 500, mode="other", new=False), 104.0)
        surf_b = draw(window, size)
        L = window.painter.layout
        for rect in (L.game, L.panel, window.painter.regions["turns"], L.strip):
            assert pygame.image.tobytes(surf_a.subsurface(rect), "RGB") == pygame.image.tobytes(surf_b.subsurface(rect), "RGB")


def test_the_detail_view_has_the_whole_record_with_turn_numbers(tmp_path):
    window = talking_window()
    window.handle_key(pygame.K_TAB)
    surf = draw(window, WINDOW_SIZE)
    p = window.painter
    text = [l.text for l in p.text_seen_lines(window.state, p.text_width(p.regions["d_text"]))]
    assert text[0].startswith("  12  MOM: …Right.") and "It said so on TV." in "\n".join(text)
    assert any(t.startswith("  31  BLUE: Wait, RED!") for t in text) and "" in text  # a gap between conversations
    assert p.regions["d_text"].y > p.regions["d_turns"].bottom  # under the turn list
    window.handle_wheel(1, p.regions["d_text"].center)
    assert window.view.scroll_of("d_text").offset == 3
    window.handle_motion(p.regions["d_text"].center)
    assert window.view.focus == "d_text"
    save_to = FIXTURES / "live_dialogue_detail_1280.png" if os.environ.get("UPDATE_LIVE_PICTURES") else tmp_path / "detail.png"
    shrink(surf, save_to)
    fresh = LiveWindow(lambda *a: None)
    fresh.handle_message(P.FRAME, rgb_frame())
    surf = draw(fresh, MIN_SIZE)
    assert [l.text for l in fresh.painter.dialogue_lines(fresh.state, 300)] == ["(nothing said yet)"]
    fresh.handle_key(pygame.K_TAB)
    draw(fresh, MIN_SIZE)
    assert [l.text for l in fresh.painter.text_seen_lines(fresh.state, 300)] == ["(no text seen yet)"]


def viewer_trial(tmp_path) -> Path:
    config = parse_config({"run": {"runs_dir": str(tmp_path / "runs"), "scenario": "s2", "trials": 1},
                           "model": {"name": "scripted-model"}, "help": {"preset": "baseline"}}, base_dir=tmp_path)
    trial = RunLog(config).trial(1, seed=1, idle_frames=0)
    turns = [  # (dialog_text at the start, seen_text of the turn)
        (None, []),
        (None, [MOM[0], MOM[1]]),                                    # A, paged by auto-advance; ends on MOM[2]
        (MOM[2], []),                                                # A closes it
        (None, []),                                                  # walking: the talk stays on screen
        ("What will CHARMANDER do?\n> FIGHT\n  BAG\n  POKéMON\n  RUN", ["CHARMANDER used\nSCRATCH!"]),
    ]
    for n, (dialog, seen) in enumerate(turns, 1):
        record = TurnRecord(turn=n, time=f"2026-11-28T10:00:{n:02d}.000+00:00", frame=n * 24, mode="overworld", prompt="PROMPT",
                            reply_raw=reply([{"button": "A"}]), facts={})
        record.actions = (Press(Button.A),)
        record.executed = (Button.A,)
        record.feedback = "Pressed A."
        record.extra = {"seen_text": seen, "dialog_text": dialog}
        trial.log_turn(record, Image.new("RGB", (240, 160), (40, 60 + 30 * n, 80)))
    trial.finalize("budget", turns_played=len(turns))
    return trial.turns_path.parent


def test_the_viewer_shows_each_turns_conversation_from_the_log(tmp_path):
    view = TrialView(viewer_trial(tmp_path))
    joined = "MOM: …Right.\nAll boys leave home someday.\nIt said so on TV."
    assert view.state_at(0).dialogue == [] and view.state_at(0).dialogue_note == ""
    s = view.state_at(1)
    assert s.dialogue == [joined, MOM[2]] and s.dialogue_note == "turn 2"  # it ended on MOM[2]: the next turn's dialog_text
    assert view.state_at(2).dialogue == [MOM[2]] and view.state_at(2).dialogue_note == "turn 3"
    assert view.state_at(3).dialogue == [MOM[2]] and view.state_at(3).dialogue_note == "from turn 3"
    s = view.state_at(4)
    assert s.dialogue == ["CHARMANDER used\nSCRATCH!"]  # the battle menu is not dialogue
    assert [(t.turn, t.text, t.new) for t in s.text_seen] == [(2, joined, True), (2, MOM[2], False),
                                                               (5, "CHARMANDER used\nSCRATCH!", True)]
    assert [(t.turn, t.text) for t in view.state_at(1).text_seen] == [(2, joined), (2, MOM[2])]
    window = ViewerWindow(view)
    window.goto(1)
    surf = pygame.Surface(WINDOW_SIZE)
    window.draw(surf, 0.0)
    assert "dialogue" in window.painter.regions
    save_to = FIXTURES / "viewer_dialogue_1280.png" if os.environ.get("UPDATE_LIVE_PICTURES") else tmp_path / "viewer.png"
    shrink(surf, save_to)


# --------------------------------------------------------------------------
# The real game
# --------------------------------------------------------------------------


def _start(rom_path, bridge):
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(bridge)
    adapter.start(Scenario("s2", "s2", ROOT / "states" / "firered" / "s2_pallet_outdoors.state", None, 1), 0)
    for spec in ([Press(Button.UP)], [Press(Button.RIGHT, 3), Press(Button.UP, 2), Press(Button.RIGHT), Press(Button.UP, 2)]):
        adapter.act(spec, auto_advance_text=True)  # into the house, below Mom, facing her
    return adapter


@pytest.mark.rom
def test_a_talk_with_auto_advance_reports_each_box_once_in_order_and_the_hold_changes_nothing(rom_path):
    from harness.emu.bridge import MgbaBridge

    plain = _start(rom_path, MgbaBridge(rom_path))
    r_plain = plain.act([Press(Button.A)], auto_advance_text=True)

    clock = Clock()
    sink = Sink(speed=2.0)
    inner = MgbaBridge(rom_path)
    bridge = WatchedBridge(inner, sink, 2.0, clock=clock, sleep=clock.sleep, read_speed=25.0)
    adapter = _start(rom_path, bridge)
    got = []

    def on_box(info):
        got.append((inner.frame_count(), info))
        bridge.text_box({**info, "by": None if not info["advance"] else ("auto" if info["auto"] else "model")})
    adapter.on_text_box = on_box
    slept_before = clock.slept
    r = adapter.act([Press(Button.A)], auto_advance_text=True)

    assert [info["text"] for _, info in got] == list(MOM)
    assert r.seen_text == (MOM_SEEN, MOM[2])     # the log keeps a scrolled box whole (WP2.14)
    assert [(info["new"], info["advance"], info["auto"], info["button"]) for _, info in got] == [
        (True, True, True, "A"), (False, True, True, "A"), (False, True, True, "A")]
    assert [f for f, _ in got] == sorted(f for f, _ in got) and len({f for f, _ in got}) == 3
    # three holds: the first box whole (40 characters, 1.6 s), the new line of the second (17: the 0.8 s floor), the third (50: 2 s)
    assert [unread_chars(None, MOM[0]), unread_chars(MOM[0], MOM[1]), unread_chars(MOM[1], MOM[2])] == [40, 17, 50]
    assert bridge.held_s == pytest.approx(1.6 + READ_MIN_S + 2.0) and clock.slept - slept_before >= bridge.held_s
    # the same game, frame for frame
    assert r == r_plain and inner.frame_count() == plain.bridge.frame_count()
    assert inner.state_bytes() == plain.bridge.state_bytes() and inner.frame().tobytes() == plain.bridge.frame().tobytes()
    # the next act reports nothing again: the talk is over, and the player walks
    got.clear()
    adapter.act([Press(Button.DOWN)], auto_advance_text=True)
    assert got == []


@pytest.mark.rom
def test_without_auto_advance_the_models_own_presses_are_held_and_the_box_it_ends_on_is_told_once(rom_path):
    from harness.emu.bridge import MgbaBridge

    adapter = _start(rom_path, MgbaBridge(rom_path))
    got = []
    adapter.on_text_box = got.append
    adapter.act([Press(Button.A)])           # Mom's first box opens: the act ends on it
    adapter.act([Press(Button.A)])           # the model reads on: no second report of the first box
    adapter.act([Press(Button.B, 2), Press(Button.A, 2)])   # B on the second, B on the third (it closes)
    assert [(g["text"], g["advance"], g["auto"], g["button"]) for g in got] == [
        (MOM[0], False, False, None), (MOM[1], False, False, None), (MOM[2], True, False, "B")]
    assert [g["new"] for g in got] == [True, False, False]
    adapter.on_text_box = None


@pytest.mark.rom
def test_battle_messages_that_advance_by_themselves_are_told_after_they_went_by(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter

    adapter = Gen3Adapter(MgbaBridge(rom_path))
    adapter.start(Scenario("fx", "fx", ROOT / "states" / "firered" / "fx_rival_battle_menu.state", None, 1), 0)
    got = []
    adapter.on_text_box = got.append
    r = adapter.act([Press(Button.A), Press(Button.A)], auto_advance_text=True)   # FIGHT, SCRATCH
    assert [g["text"] for g in got] == list(r.seen_text)
    assert got[0] == {"text": "CHARMANDER used\nSCRATCH!", "mode": "battle", "new": True, "advance": False, "auto": False,
                      "button": None}
    assert any(g["advance"] and g["auto"] for g in got)  # Oak's tutorial box waits for A


@pytest.mark.rom
def test_a_real_run_with_watch_holds_for_each_box_and_ends_as_without(tmp_path, monkeypatch, capsys, rom_path):
    """The real FireRed adapter, auto-advance on, a scripted model that talks to Mom, and the real window process."""
    from harness.__main__ import main
    from harness.core.runlog import read_trial

    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    holds = []
    original = WatchedBridge.text_box

    def recording(self, event):
        held = original(self, event)
        holds.append((event.get("text"), event.get("by"), held))
        return held
    monkeypatch.setattr(WatchedBridge, "text_box", recording)
    script = [reply([{"button": "UP"}]), reply([{"button": "RIGHT", "count": 3}, {"button": "UP", "count": 2},
                                                 {"button": "RIGHT"}, {"button": "UP", "count": 2}]),
              reply([{"button": "A"}])]
    records = {}
    for name, extra in (("plain", []), ("watched", ["--watch", "--watch-speed", "16"])):
        cfg = tmp_path / f"{name}.toml"
        cfg.write_text(
            f'[run]\nrom_path = "{rom_path}"\nruns_dir = "{tmp_path / name}"\nscenario = "s2"\ntrials = 1\nbase_seed = 3\n'
            '[help]\npreset = "baseline"\nauto_advance_text = true\n'
        )
        monkeypatch.setenv("HARNESS_WATCH_SNAPSHOT", str(tmp_path / f"{name}.png"))
        code = main(["run", str(cfg), "--budget", "3", *extra], model_factory=lambda cfg: ScriptedModel(script))
        assert code == 0, capsys.readouterr().err
        run_dir = next(p for p in (tmp_path / name).iterdir() if p.is_dir())
        records[name] = read_trial(run_dir / "trial_1")
    assert "not watched" not in capsys.readouterr().err
    assert [(t, by) for t, by, _ in holds] == [(text, "auto") for text in MOM]
    assert all(0.09 < held < 0.6 for _, _, held in holds)  # x16: an eighth of each reading time
    plain, watched_run = records["plain"], records["watched"]
    for a, b in zip(plain.records, watched_run.records):
        assert (a.executed, a.stop_event, a.feedback, a.frame, a.facts, a.prompt, a.extra.get("seen_text")) == (
            b.executed, b.stop_event, b.feedback, b.frame, b.facts, b.prompt, b.extra.get("seen_text"))
    assert plain.records[-1].extra["seen_text"] == [MOM_SEEN, MOM[2]]
    for turn in range(1, 4):
        assert (plain.path / "frames" / f"{turn:06d}.png").read_bytes() == (watched_run.path / "frames" / f"{turn:06d}.png").read_bytes()
    picture = Image.open(tmp_path / "watched.png").convert("RGB")  # the window's last picture, with Mom's words in the panel
    assert picture.size == WINDOW_SIZE
