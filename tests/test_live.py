"""The watch window and the trial viewer, with no real display.

Everything draws on offscreen surfaces under SDL's dummy video driver; rendered pictures are
saved as PNG so a person can look at them. The end-to-end tests start the real window
process (also under the dummy driver) and run a whole scripted run through it.
"""
from __future__ import annotations

import multiprocessing
import os
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
pygame = pytest.importorskip("pygame")
from PIL import Image  # noqa: E402

from harness.core.config import parse_config  # noqa: E402
from harness.core.runlog import Attempt, Intervention, RunLog, TurnRecord  # noqa: E402
from harness.live import protocol as P  # noqa: E402
from harness.live.render import GAME_H, GAME_W, PANEL_W, PANEL_X, PAD, TURNS_W, WINDOW_SIZE, LogScroll, Painter  # noqa: E402
from harness.live.session import PipeSink  # noqa: E402
from harness.live.state import LiveState, PanelState, ThoughtEntry  # noqa: E402
from harness.live.stream import StreamBuffer, partial_reply  # noqa: E402
from harness.live.viewer import TrialView, ViewError, ViewerWindow, resolve_trial_dir  # noqa: E402
from harness.live.window import LiveWindow  # noqa: E402

REAL_SEND_DELTA = PipeSink.send_delta  # before any test patches it
FIXTURES = Path(__file__).parent / "fixtures" / "live"
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module", autouse=True)
def _pygame():
    pygame.display.init()
    pygame.font.init()
    yield


def surface():
    return pygame.Surface(WINDOW_SIZE)


def save(surf, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pygame.image.save(surf, str(path))


def game_frame(shade=(60, 120, 80)):
    return pygame.transform.scale(pygame.Surface((240, 160)), (GAME_W, GAME_H))


def rgb_frame(color=(70, 130, 90)) -> tuple[int, int, bytes]:
    return 240, 160, Image.new("RGB", (240, 160), color).tobytes()


# --------------------------------------------------------------------------
# Protocol
# --------------------------------------------------------------------------


def test_messages_round_trip():
    frame = (240, 160, bytes(range(256)) * 450)
    for kind, payload in [
        (P.FRAME, frame),
        (P.EVENT, ("reply", {"turn": 3, "reasoning": "Ünïcode ok", "actions": "A x3", "note": None})),
        (P.KEYS, ["A", "UP"]),
        (P.BLOCKED, True),
        (P.END, "report"),
    ]:
        assert P.decode(P.encode(kind, payload)) == (kind, payload)
    assert P.decode(P.encode(P.QUIT)) == (P.QUIT, None)


def test_speed_steps():
    assert P.next_speed(2.0, 1) == 4.0 and P.next_speed(2.0, -1) == 1.0
    assert P.next_speed(0.5, -1) == 0.5 and P.next_speed(16.0, 1) == 0.0 and P.next_speed(0.0, 1) == 0.0
    assert P.next_speed(0.0, -1) == 16.0 and P.next_speed(3.0, 1) in (4.0, 8.0)
    assert P.speed_label(0) == "max" and P.speed_label(2.0) == "x2" and P.speed_label(0.5) == "x0.5"


def pipe_sink(**kwargs):
    near, far = multiprocessing.Pipe(duplex=True)
    warnings: list[str] = []
    sink = PipeSink(near, warn=warnings.append, **kwargs)
    return sink, far, warnings


def read_all(conn, n, timeout=5.0):
    out = []
    while len(out) < n:
        assert conn.poll(timeout), f"only {len(out)} of {n} messages arrived"
        out.append(P.decode(conn.recv_bytes()))
    return out


def test_the_sink_delivers_frames_and_events_in_order():
    sink, far, _ = pipe_sink()
    sink.send_hello({"model": "m"})
    sink.send_event("turn_start", {"turn": 1, "location": "Home"})
    sink.send_keys(["A"])
    sink.send_frame(*rgb_frame())
    sink.observer("reply", {"turn": 1, "reasoning": "x"})
    got = read_all(far, 5)
    assert [m[0] for m in got] == [P.HELLO, P.EVENT, P.KEYS, P.FRAME, P.EVENT]
    assert got[1][1] == ("turn_start", {"turn": 1, "location": "Home"})
    assert got[3][1][:2] == (240, 160) and len(got[3][1][2]) == 240 * 160 * 3
    sink.close()


class GatedConn:
    """A connection whose writes wait until the test opens the gate."""

    def __init__(self):
        self.gate = threading.Event()
        self.sent: list[bytes] = []

    def send_bytes(self, blob):
        self.gate.wait()
        self.sent.append(blob)

    def recv_bytes(self):
        threading.Event().wait()


def test_a_queued_frame_is_replaced_by_a_newer_one():
    conn = GatedConn()
    sink = PipeSink(conn, warn=lambda text: None)
    sink.send_event("first", {})  # the writer takes this one and waits at the gate
    time.sleep(0.1)
    for shade in (b"1", b"2", b"3"):
        sink.send_frame(240, 160, shade * 10)
    sink.send_event("after", {})
    sink.send_frame(240, 160, b"4" * 10)
    conn.gate.set()
    sink.close()
    got = [P.decode(blob) for blob in conn.sent]
    assert [m[0] for m in got] == [P.EVENT, P.FRAME, P.EVENT, P.FRAME]  # frames next to each other were merged
    assert got[1][1][2] == b"3" * 10 and got[3][1][2] == b"4" * 10  # and the newest one won


def test_pause_and_speed_requests_come_back_and_block_the_caller():
    sink, far, _ = pipe_sink(speed=2.0)
    assert sink.desired_speed() == 2.0 and sink.wait_if_paused() is False
    far.send_bytes(P.encode(P.SPEED, 4.0))
    far.send_bytes(P.encode(P.PAUSE, True))
    deadline = time.monotonic() + 3
    while not sink.paused and time.monotonic() < deadline:
        time.sleep(0.01)
    assert sink.paused and sink.desired_speed() == 4.0

    blocked = {}

    def run():
        blocked["result"] = sink.wait_if_paused()

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(0.3)
    assert thread.is_alive()  # the run is waiting
    kinds = [m for m in read_all(far, 1)]
    assert kinds[0] == (P.BLOCKED, True)  # and the window is told it is really stopped
    far.send_bytes(P.encode(P.PAUSE, False))
    thread.join(3)
    assert not thread.is_alive() and blocked["result"] is True
    sink.close()


def test_a_closed_window_ends_watching_and_the_run_is_told_once():
    sink, far, warnings = pipe_sink()
    far.send_bytes(P.encode(P.PAUSE, True))  # paused, then the window is closed: the run must not hang
    time.sleep(0.1)
    far.send_bytes(P.encode(P.QUIT))
    far.close()
    deadline = time.monotonic() + 3
    while sink.alive and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not sink.alive and not sink.paused and sink.wait_if_paused() is False
    for _ in range(100):  # sending to nobody is harmless and quiet
        sink.send_frame(*rgb_frame())
        sink.send_event("turn_end", {})
    assert len(warnings) == 1 and "closed" in warnings[0] and "without it" in warnings[0]


def test_a_window_that_dies_without_saying_goodbye_is_noticed():
    sink, far, warnings = pipe_sink()
    far.close()
    deadline = time.monotonic() + 3
    while sink.alive and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not sink.alive and len(warnings) == 1 and "went away" in warnings[0]


def test_a_dead_window_never_blocks_the_sender():
    sink, far, warnings = pipe_sink()
    far.close()
    start = time.monotonic()
    for _ in range(2000):
        sink.send_frame(*rgb_frame())
    assert time.monotonic() - start < 2.0


# --------------------------------------------------------------------------
# The window's state
# --------------------------------------------------------------------------


def play_turn(state: LiveState, turn=7, *, now=100.0, reply_after=7.2):
    state.apply("turn_start", dict(trial=1, turn=turn, mode="overworld", location="Pallet Town", facts_text="...",
                                   dialog_text=None, map_text=None, stuck_level=0, nudge=None, hint=None), now)
    state.apply("model_call", dict(trial=1, turn=turn, attempt=0), now)
    state.apply("reply", dict(trial=1, turn=turn, attempt=0, raw="{}", thinking=None, latency_s=reply_after, invalid_reason=None,
                              reasoning="The door is to the north.", actions="UP x3, A", note="door north"), now + reply_after)


def test_the_model_state_follows_a_scripted_event_sequence():
    s = LiveState()
    s.apply_hello({"model": "qwen", "preset": "baseline", "scenario": "s1", "trials": 3, "speed": 2.0})
    assert (s.model, s.preset, s.trials, s.speed) == ("qwen", "baseline", 3, 2.0)
    s.apply("trial_start", dict(trial=2, scenario="s1_leave_home", budget_turns=50, seed=5, idle_frames=0, milestones=[]), 99.0)
    assert (s.trial, s.budget, s.turn, s.status_kind) == (2, 50, 0, "idle")

    s.apply("turn_start", dict(turn=7, mode="overworld", location="Pallet Town", facts_text="", dialog_text="Hello!", stuck_level=1,
                               nudge="try something else", hint=None), 100.0)
    assert s.status_line(107.2) == "thinking… 7.2 s" and s.turn == 7
    assert (s.location, s.dialog_text, s.stuck_level) == ("Pallet Town", "Hello!", 1)

    s.apply("model_call", dict(turn=7, attempt=0), 100.0)
    s.apply("reply", dict(turn=7, attempt=0, raw="nope", thinking=None, latency_s=3.0, invalid_reason="not json"), 103.0)
    assert s.status_line() == "invalid reply: not json, asking again" and s.status_kind == "invalid"
    assert s.invalid_raw == "nope" and s.reasoning == ""

    s.apply("model_call", dict(turn=7, attempt=1), 103.0)
    assert s.status_line(104.0) == "asking again… 1.0 s"
    s.apply("reply", dict(turn=7, attempt=1, raw="{}", thinking="hmm\nlet me see", latency_s=2.0, invalid_reason=None,
                          reasoning="Go up.", actions="UP x2", note="n"), 105.0)
    assert s.status_line() == "pressing buttons" and s.reasoning == "Go up." and s.actions == "UP x2"
    assert s.note == "n" and s.thinking == "hmm\nlet me see" and s.invalid_reason is None  # shown before any press

    s.apply("turn_end", dict(turn=7, skipped=False, feedback="Moved 2 steps up.", stop_event="blocked", executed=["UP", "UP"],
                             seen_text=[], milestones_new=["left_house"], milestones=["left_house"], frames=24), 106.0)
    assert s.feedback == "Moved 2 steps up." and s.stop_event == "blocked" and s.milestones == ["left_house"]
    assert [(t.turn, t.actions, t.result) for t in s.turns] == [(7, "UP x2", "Moved 2 steps up.")]
    assert "milestone reached: left_house" in s.memory

    play_turn(s, 8)
    s.apply("reply", dict(turn=8, attempt=1, raw="x", thinking=None, latency_s=1, invalid_reason="empty reply"), 130.0)
    s.apply("turn_end", dict(turn=8, skipped=True, feedback="nothing was pressed", stop_event=None, executed=[], seen_text=[],
                             milestones_new=[], milestones=["left_house"], frames=0), 131.0)
    assert s.turns[-1].skipped and s.turns[-1].actions == "(skipped)"

    s.apply("model_error", dict(turn=9, attempt=0, kind="timeout", message="no answer"), 140.0)
    assert s.status_kind == "error" and "timeout" in s.status

    s.apply("trial_end", dict(end_reason="budget", turns=8, error=None), 150.0)
    assert s.ended == "trial ended: budget after 8 turns" and s.status_kind == "done"
    s.tick(200.0)  # the clock stops when the trial ends
    assert s.elapsed_s != 101.0


def test_unknown_events_and_odd_data_are_ignored():
    s = LiveState()
    play_turn(s)
    before = repr(s.__dict__)
    s.apply("some_future_event", {"x": 1}, 1.0)
    s.apply("", {}, 1.0)
    s.apply("__init__", {}, 1.0)  # a name that is not an event handler
    assert repr(s.__dict__) == before
    s.apply("turn_end", None, 1.0)  # data that is not a dict is treated as empty, not as a crash
    s.apply("reply", {"raw": 5, "invalid_reason": 7}, 1.0)


def test_goals_and_knowledge_events():
    s = LiveState()
    s.apply("turn_start", dict(turn=1, goals=["Leave the house", "Find Oak"]), 1.0)
    assert s.goals == ["Leave the house", "Find Oak"]
    s.apply("turn_start", dict(turn=2), 2.0)  # an event without goals leaves them alone
    assert s.goals == ["Leave the house", "Find Oak"]
    s.apply("knowledge", dict(turn=2, changes=["+ the stairs are right of the bed", "- old note"]), 3.0)
    assert s.memory == ["t2: + the stairs are right of the bed", "t2: - old note"]
    s.apply("reflection_call", dict(turn=3, trigger="a battle ended"), 4.0)
    assert s.status == "thinking back: a battle ended" and s.status_kind == "thinking"
    s.apply("reflection", dict(turn=3, trigger="a battle ended", reasoning="The rival is strong.", changes=["+ rival uses Squirtle"],
                               invalid_reason=None, latency_s=2.0), 6.0)
    assert any("The rival is strong." in line for line in s.memory) and s.memory[-1] == "t3: + rival uses Squirtle"
    s.apply("reflection", dict(turn=4, trigger="x", reasoning="", changes=[], invalid_reason="not json", latency_s=1.0), 7.0)
    assert "unusable" in s.memory[-1]


# --------------------------------------------------------------------------
# Drawing
# --------------------------------------------------------------------------


def test_wrap_keeps_every_line_inside_the_width_even_for_long_words():
    painter = Painter()
    width = PANEL_W - 2 * PAD
    text = "I am in my room on 2F. " * 12 + "q" * 200 + "\nsecond paragraph here"
    lines = painter.wrap(text, width, "Prefix: ", "        ")
    assert lines[0].startswith("Prefix: ") and all(painter.width(line) <= width for line in lines)
    assert "second paragraph here" in lines[-1]
    assert "".join(l.strip() for l in lines).replace(" ", "").count("q") == 200  # nothing lost when a word is split
    assert painter.wrap("", width) == [""]


def test_wrap_of_one_giant_word_is_quick_and_loses_nothing():
    import time
    painter = Painter()
    width = PANEL_W - 2 * PAD
    word = "<unused49>" * 2500  # what a broken model server sent as its whole reply (Nov 29, 2026)
    started = time.perf_counter()
    lines = painter.wrap(word, width)
    assert time.perf_counter() - started < 2.0  # measured whole at every step this took minutes
    assert "".join(lines) == word and all(painter.width(line) <= width for line in lines)


def test_the_strip_under_the_game_wraps_everything_and_cuts_nothing():
    painter = Painter()
    s = PanelState(model="m", scenario="s1", preset="baseline", turn=3, budget=10, dialog_text="line\n" * 40, location="Somewhere",
                   mode="overworld", goals=["g " * 80] * 4, memory=["m " * 50] * 20, nudge="n " * 100, stuck_level=2)
    width = GAME_W - TURNS_W - 2 * PAD
    sees = painter.sees_lines(s, width)
    assert all(painter.width(l.text) <= width and not l.text.endswith("…") for l in sees)
    assert sum(l.text.startswith("goal:") for l in sees) == 4 and "".join(l.text for l in sees).count("g") >= 4 * 80  # every goal, whole
    assert sum(l.text.strip() == "line" or l.text.endswith("line") for l in sees) == 40  # and the whole dialog
    assert len(painter.memory_lines(s, width)) >= 20 * 4  # nothing dropped from the memory feed either


def test_a_live_window_shows_the_thought_before_the_buttons_are_pressed(tmp_path):
    sent = []
    window = LiveWindow(lambda kind, payload: sent.append((kind, payload)))
    window.handle_message(P.HELLO, {"model": "qwen3.8-flash-next", "preset": "baseline", "scenario": "s1_leave_home", "trials": 2, "speed": 2.0})
    window.handle_message(P.FRAME, rgb_frame())
    window.handle_message(P.EVENT, ("trial_start", dict(trial=1, scenario="s1_leave_home", budget_turns=200, milestones=[])))
    play_turn(window.state, 1, now=time.monotonic() - 9.0, reply_after=0.0)
    window.state.apply("turn_start", dict(turn=2, mode="other", location="Pallet Town - Professor Oak's Lab",
                                          dialog_text="OAK: Hello there!\nWelcome to the world of POKéMON!", stuck_level=0), time.monotonic() - 7.2)
    window.state.apply("model_call", dict(turn=2, attempt=0), time.monotonic() - 7.2)
    surf = surface()
    window.draw(surf, time.monotonic())
    save(surf, tmp_path / "thinking.png")
    assert window.state.status_line(time.monotonic()).startswith("thinking… 7.")

    window.state.apply("reply", dict(turn=2, attempt=0, raw="{}", thinking="The professor is talking. I should keep pressing A until the box closes.",
                                     latency_s=7.2, invalid_reason=None,
                                     reasoning="Oak is speaking in a dialog box, so I press A to read on and see what he wants. " * 3,
                                     actions="A x3", note="Oak is in the lab"))
    window.handle_message(P.KEYS, ["A"])
    window.draw(surf, time.monotonic())
    save(surf, tmp_path / "pressing.png")
    assert window.state.status_line() == "pressing buttons" and window.state.held == ["A"]
    assert window.state.reasoning.startswith("Oak is speaking")


def test_keys_pause_speed_and_help(tmp_path):
    from harness.core.operator import read_commands

    sent = []
    window = LiveWindow(lambda kind, payload: sent.append((kind, payload)))
    window.state.speed = 2.0
    window.handle_key(pygame.K_SPACE)  # no trial yet: nothing to pause
    assert not window.state.paused and window.state.save_notice == "no trial is running"
    window.state.apply("trial_start", {"operator_dir": str(tmp_path), "budget_turns": 5}, 0.0)
    assert window.handle_key(pygame.K_SPACE) is False
    # Space pauses through the operator folder (the loop holds before its next turn), not the pipe
    assert window.state.paused and [(c.kind, c.text) for c in read_commands(tmp_path)] == [("pause", "")] and sent == []
    window.state.apply("paused", {"paused": True, "turn": 3, "why": "request"}, 1.0)
    surf = surface()
    window.draw(surf)
    assert window.state.blocked
    window.handle_key(pygame.K_SPACE)
    assert not window.state.paused and [c.kind for c in read_commands(tmp_path)] == ["resume"]
    window.state.apply("paused", {"paused": False, "turn": 3, "why": "resume"}, 2.0)
    assert not window.state.blocked
    window.handle_key(pygame.K_PLUS)
    assert sent[-1] == (P.SPEED, 4.0)
    window.handle_key(pygame.K_MINUS)
    window.handle_key(pygame.K_MINUS)
    assert sent[-1] == (P.SPEED, 1.0)
    window.handle_key(pygame.K_F1)
    assert window.show_help
    window.draw(surf)
    assert window.handle_key(pygame.K_ESCAPE) is True


def test_the_final_report_marks_the_run_finished_and_cannot_be_paused():
    sent = []
    window = LiveWindow(lambda kind, payload: sent.append((kind, payload)))
    window.handle_message(P.END, "Passed 1 / 1")
    window.handle_key(pygame.K_SPACE)
    assert sent == [] and window.state.ended and window.state.report == "Passed 1 / 1"
    window.handle_message("from_the_future", 123)  # an unknown message is ignored


# --------------------------------------------------------------------------
# The viewer
# --------------------------------------------------------------------------


def synthetic_trial(tmp_path, turns=12) -> Path:
    config = parse_config({"run": {"runs_dir": str(tmp_path / "runs"), "scenario": "s1", "trials": 1},
                           "model": {"name": "scripted-model"}, "help": {"preset": "baseline"}}, base_dir=tmp_path)
    trial = RunLog(config).trial(1, seed=1, idle_frames=0)
    for turn in range(1, turns + 1):
        skipped = turn == 5
        record = TurnRecord(
            turn=turn, time=f"2026-11-28T10:00:{turn:02d}.000+00:00", frame=turn * 24, mode="overworld", prompt="PROMPT",
            reply_raw="not json" if skipped else f'{{"reasoning": "Reasoning for turn {turn}. " , "actions": [{{"button": "UP", "count": 2}}]}}',
            facts={"mode_detail": "free"}, latency_s=2.5, prompt_tokens=900, completion_tokens=40, skipped=skipped,
            invalid_reason="not json" if skipped else None, feedback="" if skipped else f"Moved 2 steps up on turn {turn}.",
            note=None if turn % 2 else f"note {turn}", thinking="thinking text" if turn == 3 else None,
            milestones_new=["left_house"] if turn == 8 else [],
        )
        if not skipped:
            from harness.core.interfaces import Button, Press

            record.actions = (Press(Button.UP, 2),)
            record.executed = (Button.UP, Button.UP)
            record.presses_requested = 2
        if turn == 6:
            record.attempts = [Attempt(raw="bad", invalid_reason="empty", latency_s=1.0)]
        if turn == 7:
            record.intervention = Intervention("hint", "look left")
        record.extra["location"] = "Pallet Town"
        record.extra["dialog_text"] = "Hello there" if turn == 4 else None
        trial.log_turn(record, Image.new("RGB", (240, 160), (turn * 15 % 255, 90, 120)))
    trial.add_milestone("left_house", 8)
    trial.finalize("budget", turns_played=turns)
    return trial.turns_path.parent


def test_a_trial_folder_is_found_from_a_run_folder_or_the_trial(tmp_path):
    trial_dir = synthetic_trial(tmp_path)
    assert resolve_trial_dir(trial_dir) == trial_dir and resolve_trial_dir(trial_dir.parent) == trial_dir
    with pytest.raises(ViewError):
        resolve_trial_dir(tmp_path / "nowhere")
    with pytest.raises(ViewError):
        resolve_trial_dir(tmp_path)


def test_the_viewer_shows_each_turns_reasoning_actions_note_and_facts(tmp_path):
    view = TrialView(synthetic_trial(tmp_path))
    assert len(view) == 12 and view.model == "scripted-model" and view.preset == "baseline" and view.n == 1
    s = view.state_at(3)  # turn 4
    assert s.turn == 4 and s.reasoning == "Reasoning for turn 4. " and s.actions == "UP x2" and s.note == "note 4"
    assert s.dialog_text == "Hello there" and s.location == "Pallet Town" and s.mode == "overworld/free"
    assert s.feedback == "Moved 2 steps up on turn 4." and "2.5 s" in s.status and "900 tokens" in s.status
    assert [t.turn for t in s.turns] == [1, 2, 3, 4] and s.milestones == []
    skipped = view.state_at(4)
    assert skipped.status_kind == "invalid" and skipped.invalid_reason == "not json" and skipped.turns[-1].skipped
    assert "first reply invalid: empty" in view.state_at(5).status
    assert view.state_at(6).hint == "look left" and view.state_at(2).thinking == "thinking text"
    assert view.state_at(11).milestones == ["left_house"] and view.state_at(7).milestones == ["left_house"]
    assert view.index_of_turn(9) == 8 and view.index_of_turn(99) == 11


def test_the_viewer_keys(tmp_path):
    window = ViewerWindow(TrialView(synthetic_trial(tmp_path)))
    key = window.handle_key
    key(pygame.K_RIGHT)
    key(pygame.K_RIGHT)
    assert window.index == 2
    key(pygame.K_LEFT)
    assert window.index == 1
    key(pygame.K_PAGEDOWN)
    assert window.index == 11  # clamped to the last turn
    key(pygame.K_PAGEUP)
    assert window.index == 1
    key(pygame.K_HOME)
    key(pygame.K_LEFT)
    assert window.index == 0
    key(pygame.K_END)
    assert window.index == 11
    for k in (pygame.K_7, pygame.K_BACKSPACE, pygame.K_KP1, pygame.K_0):
        key(k)
    assert window.typed == "10"
    key(pygame.K_RETURN)
    assert window.index == 9 and window.typed == ""  # turn 10
    key(pygame.K_9); key(pygame.K_9); key(pygame.K_RETURN)
    assert window.index == 11  # past the end: the last turn
    key(pygame.K_3)
    assert key(pygame.K_ESCAPE) is False and window.typed == "" and key(pygame.K_ESCAPE) is True

    window.goto(0)
    now = 100.0
    window.handle_key(pygame.K_SPACE, now)
    assert window.playing
    window.tick(now + 0.5)
    assert window.index == 0
    window.tick(now + 1.0)
    window.tick(now + 2.0)
    assert window.index == 2
    window.goto(10)
    window.tick(now + 3.0)
    window.tick(now + 4.0)
    assert window.index == 11 and not window.playing  # stops at the end


def test_the_viewer_draws_every_turn_including_missing_pictures(tmp_path):
    trial_dir = synthetic_trial(tmp_path)
    (trial_dir / "frames" / "000003.png").unlink()
    window = ViewerWindow(TrialView(trial_dir))
    surf = surface()
    for index in range(len(window.view)):
        window.goto(index)
        window.draw(surf, 0.0)
    window.show_help = True
    window.draw(surf, 0.0)
    save(surf, tmp_path / "help.png")


def find_real_trial() -> Path | None:
    candidates = [ROOT / "runs"]
    if len(ROOT.parents) > 2:
        candidates.append(ROOT.parents[2] / "runs")  # this tree is a worktree under the main checkout's .claude/worktrees
    for runs in candidates:
        for trial in sorted(runs.glob("*/trial_1")):
            turns = trial / "turns.jsonl"
            if turns.exists() and sum(1 for _ in open(turns, "rb")) == 200 and (trial / "frames" / "000200.png").exists():
                return trial
    return None


def test_the_real_200_turn_trial_opens_and_renders_turns_1_44_and_200(tmp_path):
    trial = find_real_trial()
    if trial is None:
        pytest.skip("no finished 200-turn trial under runs/")
    window = ViewerWindow(TrialView(trial))
    assert len(window.view) == 200
    surf = surface()
    for turn in (1, 44, 200):
        window.goto(window.view.index_of_turn(turn))
        window.draw(surf, 0.0)
        save(surf, tmp_path / f"turn_{turn:03d}.png")
        assert window._picture(window.index) is not None
    assert (tmp_path / "turn_044.png").stat().st_size > 10_000


def test_the_fixture_pictures_exist():
    """Three pictures from the window, kept in tests/fixtures/live/ for a person to look at
    (rebuild them with UPDATE_LIVE_PICTURES=1)."""
    if os.environ.get("UPDATE_LIVE_PICTURES"):
        trial = find_real_trial()
        assert trial is not None
        window = ViewerWindow(TrialView(trial))
        surf = surface()
        window.goto(window.view.index_of_turn(44))
        window.draw(surf, 0.0)
        shrink(surf, FIXTURES / "viewer_turn_44.png")

        live = LiveWindow(lambda *a: None)
        live.handle_message(P.HELLO, {"model": "qwen3.8-flash-next", "preset": "baseline", "scenario": "s1_leave_home", "trials": 3, "speed": 2.0})
        live.handle_message(P.FRAME, trial_frame(trial, 44))
        live.state.apply("trial_start", dict(trial=2, scenario="s1_leave_home", budget_turns=200, milestones=["left_house"]), 0.0)
        for turn, (actions, feedback) in enumerate(
            [("UP x3", "Moved 3 steps up."), ("A", "Pressed A: a dialog opened."), ("A x3", "Pressed A: the dialog closed and you can move.")], 41
        ):
            live.state.apply("turn_start", dict(turn=turn, mode="overworld", location="Pallet Town - Professor Oak's Lab", dialog_text=None), 0.0)
            live.state.apply("reply", dict(turn=turn, attempt=0, raw="{}", reasoning="r", actions=actions, note=None, thinking=None, latency_s=1.0, invalid_reason=None), 1.0)
            live.state.apply("turn_end", dict(turn=turn, skipped=False, feedback=feedback, stop_event=None, executed=[], seen_text=[], milestones_new=[],
                                              milestones=["left_house"], frames=0), 2.0)
        live.state.apply("turn_start", dict(turn=44, mode="other", location="Pallet Town - Professor Oak's Lab", stuck_level=0,
                                            dialog_text="It's crammed full of POKéMON\nbooks.", goals=["Find out what Oak wants", "Get a Pokémon"]), 50.0)
        live.state.apply("model_call", dict(turn=44, attempt=0), 50.0)
        live.state.apply("reply", dict(turn=44, attempt=0, raw="{}", latency_s=7.2, invalid_reason=None,
                                       thinking="The text box describes a bookshelf. Nothing to do here but dismiss it.\nPress A to close the box, then talk to Oak.",
                                       reasoning="I am in Oak's Lab and a dialog box is open describing the bookshelves. I need to press A to advance the text, "
                                                 "and then walk over to Professor Oak, who is standing near the table in the middle of the room.",
                                       actions="A x3, UP x2", note="Oak is near the middle table."), 57.2)
        live.state.apply("knowledge", dict(turn=43, changes=["+ the bookshelves only show text", "+ Oak stands by the middle table"]), 57.2)
        live.handle_message(P.KEYS, ["A"])
        live.draw(surf, 58.0)
        shrink(surf, FIXTURES / "live_model_replied.png")

        live.state.apply("turn_start", dict(turn=45, mode="overworld", location="Pallet Town - Professor Oak's Lab", dialog_text=None), 60.0)
        live.state.apply("model_call", dict(turn=45, attempt=0), 60.0)
        live.state.apply("reply", dict(turn=45, attempt=0, raw="I think I should press A", thinking=None, latency_s=1.0, invalid_reason="not json"), 61.0)
        live.state.paused = True
        live.draw(surf, 62.0)
        shrink(surf, FIXTURES / "live_invalid_reply_pausing.png")
        build_thought_log_pictures(trial)
    for name in ("viewer_turn_44.png", "live_model_replied.png", "live_invalid_reply_pausing.png", *THOUGHT_LOG_PICTURES):
        assert (FIXTURES / name).stat().st_size > 5_000


THOUGHT_LOG_PICTURES = ("live_reading_prompt.png", "live_streaming.png", "live_log_several_turns.png", "viewer_thought_log.png")


def build_thought_log_pictures(trial: Path) -> None:
    """The four pictures of the thought log (rebuild with UPDATE_LIVE_PICTURES=1): the wait for the
    prompt, a reply typing out, several turns in the log, and the viewer."""
    surf = surface()
    game = trial_frame(trial, 44)

    def new_window():
        window = stream_window()
        window.handle_message(P.FRAME, game)
        return window

    window = new_window()
    t = play_earlier(window)
    s = window.state
    s.apply("turn_start", dict(turn=44, mode="other", location="Pallet Town - Red's House 2F", dialog_text="It's a TV.\nIt's showing a movie."), t)
    s.apply("model_call", dict(turn=44, attempt=0), t)
    window.draw(surf, t + 6.1)
    shrink(surf, FIXTURES / "live_reading_prompt.png")

    window.handle_message(P.DELTA, ("thinking", "The dialog box says it is only a TV. Nothing to do here. The stairs should be to the left, "
                                                "so close the box first."))
    text = ('{"reasoning": "A dialog box about the TV is open. I will press A to close it, then walk left along the wall toward the '
            'stairs, since the right side was a dead end.')
    for i in range(0, len(text), 13):
        window.handle_message(P.DELTA, ("text", text[i:i + 13]))
    window.draw(surf, t + 11.3)
    shrink(surf, FIXTURES / "live_streaming.png")

    # several turns: a retry after an unusable reply, a look back, memory changes, a long reasoning
    window = new_window()
    s = window.state
    t = play_earlier(window, first=38)
    s.apply("turn_start", dict(turn=41, mode="other", location="Pallet Town - Red's House 2F", dialog_text="It's a TV."), t)
    s.apply("model_call", dict(turn=41, attempt=0), t)
    s.apply("reply", dict(turn=41, attempt=0, raw="I think I should press A", thinking=None, latency_s=6.0, invalid_reason="not_json"), t + 6)
    s.apply("model_call", dict(turn=41, attempt=1), t + 6)
    s.apply("reply", dict(turn=41, attempt=1, raw="{}", thinking=None, latency_s=7.0, invalid_reason=None,
                          reasoning="A box about the TV is open. Press A to close it before I move.", actions="A", note="TVs only show text"), t + 13)
    s.apply("knowledge", dict(turn=41, changes=["wrote 'tv': only shows a message"]), t + 13)
    s.apply("turn_end", dict(turn=41, skipped=False, feedback="Pressed A: the dialog closed and you can move.", stop_event="mode_changed",
                             executed=[], seen_text=[], milestones_new=[], milestones=["left_house"], frames=0), t + 15)
    s.apply("reflection_call", dict(turn=41, trigger="interval"), t + 15)
    s.apply_delta("text", '{"reasoning": "Three turns went into reading the TV and the wall. The stairs are on the left."}', t + 18)
    s.apply("reflection", dict(turn=41, trigger="interval", reasoning="Three turns went into reading the TV and the wall. The stairs are on the left.",
                               changes=["goals: Find the stairs on the left"], invalid_reason=None, latency_s=5.0), t + 20)
    s.apply("turn_start", dict(turn=42, mode="overworld", location="Pallet Town - Red's House 2F", dialog_text=None), t + 20)
    s.apply("model_call", dict(turn=42, attempt=0), t + 20)
    window.handle_message(P.DELTA, ("text", '{"reasoning": "The box is closed. I walk left along the wall'))
    window.draw(surf, t + 24)
    shrink(surf, FIXTURES / "live_log_several_turns.png")

    viewer = ViewerWindow(TrialView(trial))
    viewer.goto(viewer.view.index_of_turn(44))
    viewer.draw(surf, 0.0)
    shrink(surf, FIXTURES / "viewer_thought_log.png")


def trial_frame(trial: Path, turn: int):
    image = Image.open(trial / "frames" / f"{turn:06d}.png").convert("RGB")
    return image.width, image.height, image.tobytes()


def shrink(surf, path: Path) -> None:
    """Save with a small palette: the pictures are flat colours and text, so this costs nothing visible."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = pygame.image.tobytes(surf, "RGB")
    Image.frombytes("RGB", surf.get_size(), raw).quantize(48).save(path, optimize=True)


# --------------------------------------------------------------------------
# The whole thing, with the real window process
# --------------------------------------------------------------------------


def watched_cli_run(tmp_path, monkeypatch, *, watch: bool, name: str):
    from harness.__main__ import main
    from tests.test_loop import RIGHT, ScriptedModel
    from tests.test_runner import Game

    cfg = tmp_path / f"{name}.toml"
    cfg.write_text(f'[run]\nrom_path = "unused.gba"\nruns_dir = "{tmp_path / name}"\nscenario = "c1_walk"\ntrials = 1\nbase_seed = 7\n')
    snapshot = tmp_path / f"{name}.png"
    monkeypatch.setenv("HARNESS_WATCH_SNAPSHOT", str(snapshot))
    args = ["run", str(cfg)] + (["--watch", "--watch-speed", "0"] if watch else [])
    code = main(args, adapter_factory=lambda config: Game(5), model_factory=lambda cfg: ScriptedModel([RIGHT]))
    run_dir = next(p for p in (tmp_path / name).iterdir() if p.is_dir())
    return code, run_dir, snapshot


def test_a_watched_run_through_the_real_window_process_gives_the_same_result(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    code_plain, run_plain, _ = watched_cli_run(tmp_path, monkeypatch, watch=False, name="plain")
    capsys.readouterr()
    code_watched, run_watched, snapshot = watched_cli_run(tmp_path, monkeypatch, watch=True, name="watched")
    err = capsys.readouterr().err
    assert code_plain == code_watched == 0
    assert "not watched" not in err and "without it" not in err
    from harness.core.runlog import read_trial

    a, b = read_trial(run_plain / "trial_1"), read_trial(run_watched / "trial_1")
    assert a.trial["end_reason"] == b.trial["end_reason"] == "passed" and a.trial["milestones"] == b.trial["milestones"]
    assert [r.reply_raw for r in a.records] == [r.reply_raw for r in b.records]
    assert [r.feedback for r in a.records] == [r.feedback for r in b.records]
    # the window got the events: its last picture shows the end of the trial
    assert snapshot.exists()
    picture = Image.open(snapshot).convert("RGB")
    assert picture.size == WINDOW_SIZE and len(picture.getcolors(1 << 24)) > 20
    shutil_copy = tmp_path / "watched_window.png"
    shutil_copy.write_bytes(snapshot.read_bytes())


def test_no_display_means_an_unwatched_run_with_one_warning(tmp_path, monkeypatch, capsys):
    for var in ("DISPLAY", "WAYLAND_DISPLAY", "SDL_VIDEODRIVER"):
        monkeypatch.delenv(var, raising=False)
    from harness.live import session

    monkeypatch.setattr(session.sys, "platform", "linux")
    code, run_dir, _ = watched_cli_run(tmp_path, monkeypatch, watch=True, name="nodisplay")
    err = capsys.readouterr().err
    assert code == 0 and err.count("--watch: no display found") == 1
    assert (run_dir / "summary.json").exists()


def test_watch_speed_without_watch_is_a_usage_error(tmp_path, capsys):
    from harness.__main__ import main

    cfg = tmp_path / "c.toml"
    cfg.write_text('[run]\nrom_path = "x"\n')
    assert main(["run", str(cfg), "--watch-speed", "2"]) == 2
    assert "--watch-speed needs --watch" in capsys.readouterr().err


def test_the_view_command(tmp_path, monkeypatch, capsys):
    from harness.__main__ import main
    from harness.live import viewer

    trial_dir = synthetic_trial(tmp_path)
    opened = []
    monkeypatch.setattr(viewer, "run_viewer", lambda path: opened.append(path))
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    assert main(["view", str(trial_dir.parent)]) == 0 and opened == [trial_dir]
    assert main(["view", str(tmp_path / "nowhere")]) == 2 and "not a folder" in capsys.readouterr().err
    monkeypatch.delenv("SDL_VIDEODRIVER")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    from harness.live import session

    monkeypatch.setattr(session.sys, "platform", "linux")
    assert main(["view", str(trial_dir)]) == 2 and "no display" in capsys.readouterr().err


# --------------------------------------------------------------------------
# Streaming: reading the reasoning out of a reply that is still being written
# --------------------------------------------------------------------------

REPLY_TEXT = ('{"reasoning": "I see \\"Oak\\" waving.\\nThen I walk up \\u00e9 \\ud83d\\ude00 and press A.", '
              '"actions": [{"button": "UP", "count": 3}, {"button": "A"}], "note": "Oak is in the lab"}')
REPLY_REASONING = 'I see "Oak" waving.\nThen I walk up é \U0001f600 and press A.'


@pytest.mark.parametrize(
    "text, reasoning, done, writing",
    [
        ("", None, False, None),
        ("{", None, False, None),
        ('{"reas', None, False, None),
        ('{"reasoning"', None, False, "reasoning"),
        ('{"reasoning":', None, False, "reasoning"),
        ('{"reasoning": "I see', "I see", False, None),
        ('{"reasoning": "a \\"quoted\\" word"', 'a "quoted" word', True, None),
        ('{"reasoning": "line1\\nline2 \\\\ back \\u00e9"}', "line1\nline2 \\ back é", True, None),
        ('{"reasoning": "abc\\', "abc", False, None),  # a backslash with nothing after it yet
        ('{"reasoning": "abc\\u00e', "abc", False, None),  # an escape cut short
        ('{"reasoning": "abc\\u00e9', "abcé", False, None),
        ('{"reasoning": "x\\ud83d', "x", False, None),  # the first half of a pair waits for the second
        ('{"reasoning": "x\\ud83d\\ude', "x", False, None),
        ('{"reasoning": "x\\ud83d\\ude00 y', "x\U0001f600 y", False, None),
        ('{"reasoning": "tab\\there \\/ ok"', "tab\there / ok", True, None),
        ('{"actions": [{"button": "A", "count": 2}], "reasoning": "then', "then", False, None),  # not the first key
        ('{"actions": [{"button": "A"', None, False, "actions"),
        ('{"actions": [{"button": "A"}], "reasoning": "later", "note": "n', "later", True, "note"),
        ('{"reasoning": "done", "actions": [', "done", True, "actions"),
        ('{"reasoning": "done", "actions": [{"button": "A"}], ', "done", True, None),
        ('{"reasoning": "done", "note": 12', "done", True, "note"),  # a number that may still grow
        ('{"reasoning": "done", "note": null, "actions": [', "done", True, "actions"),
        ('{"reasoning": "done", "actions": ["]}", {"button": "A"}', "done", True, "actions"),  # brackets inside a string
        ('```json\n{"reasoning": "fenced', "fenced", False, None),
        ("```", None, False, None),
        ('  \n {"reasoning": "padded"}', "padded", True, None),
    ],
)
def test_partial_reasoning_is_read_out_of_unfinished_json(text, reasoning, done, writing):
    part = partial_reply(text)
    assert (part.reasoning, part.reasoning_done, part.writing) == (reasoning, done, writing)
    assert part.is_json


@pytest.mark.parametrize("text", ["I will press A to continue.", "[1, 2]", "  Sure! Here is my move", '{reasoning: "no quotes"}', '{"a" "b"}'])
def test_a_reply_that_is_not_json_is_shown_as_it_is(text):
    part = partial_reply(text)
    assert not part.is_json and part.reasoning is None and part.plain == text.strip()


def test_the_reasoning_only_ever_grows_while_the_reply_arrives_and_ends_complete():
    previous = ""
    for k in range(len(REPLY_TEXT) + 1):
        part = partial_reply(REPLY_TEXT[:k])
        now = part.reasoning or ""
        assert now.startswith(previous) and "�" not in now, (k, previous, now)
        previous = now
    final = partial_reply(REPLY_TEXT)
    assert final.reasoning == REPLY_REASONING and final.reasoning_done and final.writing is None


def test_the_stream_buffer_separates_thinking_from_the_reply_and_hides_the_json():
    buf = StreamBuffer()
    assert not buf.view().started
    buf.feed("thinking", "The door ")
    buf.feed("thinking", "is north.")
    v = buf.view()
    assert (v.thinking, v.reasoning, v.writing, v.started) == ("The door is north.", "", None, True)
    for piece in ('{"reasoning": "Go ', 'up now", "actions": [{"bu'):
        buf.feed("text", piece)
    v = buf.view()
    assert (v.thinking, v.reasoning, v.writing) == ("The door is north.", "Go up now", "actions")
    assert "{" not in v.reasoning and "button" not in v.reasoning


def test_inline_think_tags_and_plain_prose_in_a_stream():
    buf = StreamBuffer()
    buf.feed("text", "<think>The bed is")
    assert buf.view().thinking == "The bed is" and buf.view().reasoning == ""
    buf.feed("text", " left.</think>")
    buf.feed("text", '{"reasoning": "Left."}')
    assert (buf.view().thinking, buf.view().reasoning) == ("The bed is left.", "Left.")
    prose = StreamBuffer()
    prose.feed("text", "<th")  # the start of a tag: nothing to show yet
    assert prose.view().reasoning == ""
    prose = StreamBuffer()
    prose.feed("text", "I think I should press A")
    assert prose.view().reasoning == "I think I should press A"


def test_a_second_call_streaming_into_the_same_buffer_starts_over():
    buf = StreamBuffer()
    buf.feed("text", '{"reasoning": "first"}')
    buf.feed("text", '{"reasoning": "second", "act')
    assert buf.view().reasoning == "second"
    buf = StreamBuffer()
    buf.feed("thinking", "t1")
    buf.feed("text", '{"reasoning": "r1"}')
    buf.feed("thinking", "t2")  # thinking cannot follow the reply: this is the next call
    assert (buf.view().thinking, buf.view().reasoning) == ("t2", "")


# --------------------------------------------------------------------------
# Streaming: the window's state
# --------------------------------------------------------------------------


def begin_turn(s: LiveState, turn: int, now: float, *, attempt: int = 0) -> None:
    if attempt == 0:
        s.apply("turn_start", dict(turn=turn, mode="overworld", location="Pallet Town", dialog_text=None), now)
    s.apply("model_call", dict(turn=turn, attempt=attempt), now)


def test_a_streamed_turn_fills_its_log_entry_and_the_final_reply_replaces_the_stream():
    s = LiveState()
    s.apply_hello({"model": "m", "stream": True})
    s.apply("trial_start", dict(trial=1, scenario="s1", budget_turns=10, milestones=[]), 0.0)
    begin_turn(s, 5, 100.0)
    assert s.status_line(106.1) == "reading the prompt… 6.1 s" and s.status_kind == "thinking"
    entry = s.log[-1]
    assert (entry.turn, entry.pending, entry.reasoning) == (5, True, "")

    s.apply_delta("thinking", "The door is north.", 107.0)
    assert s.status_line(107.5) == "thinking… 7.5 s"  # the timer runs from the start of the call
    for piece in ('{"reasoning": "I go thr', 'ough the door", "actions": [{"butt'):
        s.apply_delta("text", piece, 108.0)
    assert s.status_line(108.0) == "writing… 8.0 s"
    view = entry.stream.view()
    assert (view.thinking, view.reasoning, view.writing) == ("The door is north.", "I go through the door", "actions")
    assert entry.reasoning == ""  # nothing final yet: the log shows the stream

    s.apply("reply", dict(turn=5, attempt=0, raw="{}", thinking="The door is north.", latency_s=8.4, invalid_reason=None,
                          reasoning="I go through the door.", actions="UP x3", note="door is north"), 108.4)
    assert entry.stream is None and entry.reasoning == "I go through the door." and entry.actions == "UP x3"
    assert entry.note == "door is north" and entry.thinking == "The door is north." and entry.latency_s == 8.4
    assert s.status_line() == "pressing buttons"
    s.apply("knowledge", dict(turn=5, changes=["wrote 'door': north"]), 108.5)
    s.apply("turn_end", dict(turn=5, skipped=False, feedback="Moved 3 steps up.", stop_event="blocked", executed=[], seen_text=[],
                             milestones_new=[], milestones=[], frames=1), 109.0)
    assert (entry.result, entry.stop_event, entry.pending, entry.changes) == ("Moved 3 steps up.", "blocked", False, ["wrote 'door': north"])


def test_without_streaming_the_wait_still_says_thinking():
    s = LiveState()
    begin_turn(s, 1, 10.0)
    assert s.status_line(12.0) == "thinking… 2.0 s"
    begin_turn(s, 1, 20.0, attempt=1)
    assert s.status_line(21.0) == "asking again… 1.0 s"


def test_an_unusable_reply_then_a_good_one_keeps_both_in_the_entry():
    s = LiveState()
    s.apply_hello({"stream": True})
    begin_turn(s, 3, 0.0)
    s.apply_delta("text", "I would press A", 1.0)
    s.apply("reply", dict(turn=3, attempt=0, raw="I would press A", thinking=None, latency_s=1.0, invalid_reason="not_json"), 1.5)
    entry = s.log[-1]
    assert entry.stream is None and entry.problems == ["reply 1 could not be used: not_json"] and entry.invalid_raw == "I would press A"
    begin_turn(s, 3, 1.5, attempt=1)
    assert s.status_line(2.0) == "reading the prompt again… 0.5 s"
    s.apply_delta("text", '{"reasoning": "ok', 2.5)
    assert entry.stream.view().reasoning == "ok"  # a fresh stream, not the old words
    s.apply("reply", dict(turn=3, attempt=1, raw="{}", thinking=None, latency_s=1.0, invalid_reason=None, reasoning="ok.", actions="A", note=None), 3.0)
    assert entry.reasoning == "ok." and len(entry.problems) == 1 and entry.invalid_raw is None
    assert len(s.log) == 1


def test_a_model_error_in_the_middle_of_a_stream_is_noted_and_the_half_reply_dropped():
    s = LiveState()
    s.apply_hello({"stream": True})
    begin_turn(s, 2, 0.0)
    s.apply_delta("thinking", "hmm", 1.0)
    s.apply_delta("text", '{"reasoning": "half', 1.0)
    s.apply("model_error", dict(turn=2, attempt=0, kind="connection", message="the stream dropped"), 2.0)
    entry = s.log[-1]
    assert entry.stream is None and entry.thinking == "hmm" and entry.problems == ["model error (connection): the stream dropped"]
    assert s.status_kind == "error"


def test_a_reflection_gets_its_own_entry_and_streams_into_it():
    s = LiveState()
    s.apply_hello({"stream": True})
    begin_turn(s, 7, 0.0)
    s.apply("reply", dict(turn=7, attempt=0, raw="{}", thinking=None, latency_s=1.0, invalid_reason=None, reasoning="r", actions="A", note=None), 1.0)
    s.apply("turn_end", dict(turn=7, skipped=False, feedback="ok", stop_event=None, executed=[], seen_text=[], milestones_new=[], milestones=[], frames=1), 2.0)
    s.apply("reflection_call", dict(turn=7, trigger="a battle ended"), 2.0)
    assert [(e.kind, e.turn) for e in s.log] == [("turn", 7), ("reflection", 7)] and s.status == "thinking back: a battle ended"
    s.apply_delta("thinking", "The fight is over.", 3.0)
    s.apply_delta("text", '{"reasoning": "We won', 3.1)
    assert s.status == "looking back: writing…" and s.log[-1].stream.view().reasoning == "We won"
    # the second try of a reflection call has no model_call event: the new stream still starts clean
    s.apply_delta("text", '!"}', 3.15)  # the first reply was unusable for some other reason and is complete
    s.apply_delta("text", '{"reasoning": "Again', 3.2)
    assert s.log[-1].stream.view().reasoning == "Again"
    s.apply("reflection", dict(turn=7, trigger="a battle ended", reasoning="We won the battle.", changes=["wrote 'rival': strong"],
                               invalid_reason=None, latency_s=4.0), 5.0)
    entry = s.log[-1]
    assert (entry.reasoning, entry.changes, entry.pending, entry.stream, entry.latency_s) == ("We won the battle.", ["wrote 'rival': strong"], False, None, 4.0)
    assert entry.thinking == ""  # the thinking belonged to the first try, which the second try replaced
    begin_turn(s, 8, 6.0)
    assert [(e.kind, e.turn) for e in s.log] == [("turn", 7), ("reflection", 7), ("turn", 8)] and not s.log[1].pending


def test_a_reflections_thinking_is_kept_from_the_stream_because_its_final_event_does_not_carry_it():
    s = LiveState()
    s.apply_hello({"stream": True})
    s.apply("reflection_call", dict(turn=7, trigger="interval"), 0.0)
    s.apply_delta("thinking", "The fight is over.", 1.0)
    s.apply_delta("text", '{"reasoning": "We won."}', 1.1)
    s.apply("reflection", dict(turn=7, trigger="interval", reasoning="We won.", changes=[], invalid_reason=None, latency_s=2.0), 2.0)
    assert s.log[-1].thinking == "The fight is over." and s.log[-1].reasoning == "We won."


def test_deltas_before_any_turn_and_malformed_deltas_are_ignored_and_a_new_trial_clears_the_log():
    s = LiveState()
    s.apply_delta("text", "early", 0.0)
    s.apply("delta", {}, 0.0)  # not an event: ignored
    begin_turn(s, 1, 1.0)
    s.apply_delta("text", "", 1.0)
    s.apply_delta("nonsense", "x", 1.0)  # an unknown kind counts as text
    assert s.log[-1].stream.text == "x"
    s.apply("trial_start", dict(trial=2, scenario="s1", budget_turns=10, milestones=[]), 2.0)
    assert len(s.log) == 0
    s.apply_delta("text", "late", 2.0)


def test_the_log_keeps_the_last_few_hundred_turns_only():
    from harness.live.state import MAX_LOG_ENTRIES

    s = LiveState()
    for turn in range(1, MAX_LOG_ENTRIES + 41):
        begin_turn(s, turn, float(turn))
    assert len(s.log) == MAX_LOG_ENTRIES and s.log[-1].turn == MAX_LOG_ENTRIES + 40 and s.log[0].turn == 41


# --------------------------------------------------------------------------
# Streaming: the pipe
# --------------------------------------------------------------------------


def test_a_delta_message_round_trips():
    assert P.decode(P.encode(P.DELTA, ("text", "café \U0001f600"))) == (P.DELTA, ("text", "café \U0001f600"))


def test_deltas_waiting_in_the_queue_are_merged_in_order_and_never_across_other_messages():
    conn = GatedConn()
    sink = PipeSink(conn, warn=lambda text: None)
    sink.send_event("first", {})  # the writer takes this one and waits at the gate
    time.sleep(0.1)
    sink.send_delta("thinking", "a")
    sink.send_delta("thinking", "b")
    sink.send_delta("text", "c")  # another kind: a new message
    sink.send_delta("text", "d")
    sink.send_event("model_call", {})
    sink.send_delta("text", "e")  # after an event: a new message, so the order against events is kept
    sink.send_delta("text", "")  # nothing to send
    conn.gate.set()
    sink.close()
    got = [P.decode(blob) for blob in conn.sent]
    assert [m[0] for m in got] == [P.EVENT, P.DELTA, P.DELTA, P.EVENT, P.DELTA]
    assert [m[1] for m in got if m[0] == P.DELTA] == [("thinking", "ab"), ("text", "cd"), ("text", "e")]


def test_deltas_reach_a_real_pipe_and_a_dead_window_never_blocks_the_sender():
    sink, far, warnings = pipe_sink()
    sink.send_delta("text", "hello ")
    sink.send_delta("text", "there")
    got = []
    deadline = time.monotonic() + 3
    while "".join(m[1][1] for m in got) != "hello there" and time.monotonic() < deadline:
        got += read_all(far, 1)
    assert "".join(m[1][1] for m in got) == "hello there"
    far.close()
    start = time.monotonic()
    for _ in range(5000):
        sink.send_delta("text", "x")
    assert time.monotonic() - start < 2.0


# --------------------------------------------------------------------------
# Streaming: the window
# --------------------------------------------------------------------------


def stream_window(**hello):
    window = LiveWindow(lambda *a: None)
    window.handle_message(P.HELLO, {"model": "qwen3.8-flash-next", "preset": "baseline", "scenario": "s1_leave_home", "trials": 3, "speed": 2.0,
                                    "stream": True, **hello})
    window.handle_message(P.FRAME, rgb_frame())
    window.handle_message(P.EVENT, ("trial_start", dict(trial=1, scenario="s1_leave_home", budget_turns=200, milestones=["left_house"])))
    return window


EARLIER = [
    ("I am in my bedroom. The stairs are at the top right, so I walk up and then right.", "UP x3, RIGHT x2", "Stairs are top right",
     "Moved 3 steps up, then 2 right. Blocked by the table."),
    ("Something is in the way. A dialog box opened when I pressed A; I will read on and close it before I move.", "A x3", None,
     "Pressed A: a dialog opened."),
    ("The dialog is closed and I can move again. I walk left along the wall to find the stairs, which should be near the top left.",
     "LEFT x4, UP", "Stairs are top left, not right", "Moved 4 steps left."),
]


def play_earlier(window, first=41, t=100.0):
    for n, (reasoning, actions, note, result) in enumerate(EARLIER, first):
        s = window.state
        s.apply("turn_start", dict(turn=n, mode="overworld", location="Pallet Town - Red's House 2F", dialog_text=None), t)
        s.apply("model_call", dict(turn=n, attempt=0), t)
        s.apply("reply", dict(turn=n, attempt=0, raw="{}", reasoning=reasoning, actions=actions, note=note, thinking=None, latency_s=14.2,
                              invalid_reason=None), t + 14)
        s.apply("turn_end", dict(turn=n, skipped=False, feedback=result, stop_event=None, executed=[], seen_text=[], milestones_new=[],
                                 milestones=["left_house"], frames=0), t + 16)
        t += 17
    return t


def left_half(surf):
    return pygame.image.tobytes(surf.subsurface(pygame.Rect(0, 0, GAME_W, WINDOW_SIZE[1])), "RGB")


def test_the_window_types_the_reasoning_out_as_it_streams_then_the_final_reply_replaces_it(tmp_path):
    window = stream_window()
    t = play_earlier(window)
    s = window.state
    s.apply("turn_start", dict(turn=44, mode="overworld", location="Pallet Town - Red's House 2F", dialog_text="It's a TV.\nIt's showing a movie."), t)
    s.apply("model_call", dict(turn=44, attempt=0), t)
    surf = surface()
    window.draw(surf, t + 6.1)
    save(surf, tmp_path / "reading.png")
    assert s.status_line(t + 6.1) == "reading the prompt… 6.1 s"

    window.handle_message(P.DELTA, ("thinking", "The TV is in front of me, so I should not walk into it."))
    text = '{"reasoning": "I am looking at a TV showing a movie. I will press A to close the box, then walk left toward the \\"stairs\\" and'
    for i in range(0, len(text), 11):
        window.handle_message(P.DELTA, ("text", text[i:i + 11]))
    window.draw(surf, t + 11.3)
    save(surf, tmp_path / "streaming.png")
    assert s.status_line(t + 11.3) == "writing… 11.3 s"
    live = window.painter.entry_lines(s.log[-1], PANEL_W - 2 * PAD - 8)
    texts = [line.text for line in live]
    assert texts[0].startswith("Turn 44") and "Thinking" in texts
    assert any(l.startswith("I am looking at a TV") for l in texts) and any('"stairs" and' in l for l in texts)
    assert not any("{" in l or "reasoning" in l or "button" in l for l in texts)  # never raw JSON

    window.handle_message(P.DELTA, ("text", ' then press A", "actions": [{"button": "A"}]}'))
    texts = [line.text for line in window.painter.entry_lines(s.log[-1], PANEL_W - 2 * PAD - 8)]
    assert not any("{" in l for l in texts) and not any(l.startswith("writing") for l in texts)

    window.handle_message(P.EVENT, ("reply", dict(turn=44, attempt=0, raw="{}", thinking="The TV is in front of me, so I should not walk into it.",
                                                  latency_s=12.0, invalid_reason=None, reasoning="Close the TV box, then go left.",
                                                  actions="A, LEFT x4", note="TV is a dead end")))
    window.draw(surf, t + 12.5)
    save(surf, tmp_path / "replied.png")
    final = [line.text for line in window.painter.entry_lines(s.log[-1], PANEL_W - 2 * PAD - 8)]
    assert "Close the TV box, then go left." in final and "Actions: A, LEFT x4" in final and "Note: TV is a dead end" in final
    assert not any("I am looking at a TV" in l for l in final)  # the streamed text is gone
    assert final[0].startswith("Turn 44") and "12.0 s" in final[0] and "Thinking" in final


def test_the_log_keeps_earlier_turns_in_full_newest_at_the_bottom():
    window = stream_window()
    play_earlier(window)
    painter, surf = window.painter, surface()
    window.draw(surf, 200.0)
    flat = painter.log_lines(list(window.state.log), PANEL_W - 2 * PAD - 8)
    texts = [line.text for line, _ in flat]
    for reasoning, actions, note, result in EARLIER:
        assert all(any(word in t for t in texts) for word in (reasoning.split(".")[0][:25], "Actions: " + actions, f"Result: {result}"[:30]))
    heads = [t for t in texts if t.startswith("Turn ")]
    assert [h.split()[1] for h in heads] == ["41", "42", "43"]
    entries_of_lines = [index for _, index in flat]
    assert entries_of_lines == sorted(entries_of_lines)  # oldest first, newest last
    # everything fits here, so nothing is scrolled
    assert window.scroll.offset == 0 and window.scroll.total == len(flat)


def long_state_window(turns=40):
    window = stream_window()
    s = window.state
    for n in range(1, turns + 1):
        s.apply("turn_start", dict(turn=n, mode="overworld", location="Pallet Town", dialog_text=None), float(n))
        s.apply("model_call", dict(turn=n, attempt=0), float(n))
        s.apply("reply", dict(turn=n, attempt=0, raw="{}", thinking=None, latency_s=3.0, invalid_reason=None,
                              reasoning=f"Reasoning number {n}. " + "I keep walking and checking the map. " * 3, actions="UP x2", note=None), n + 0.5)
        s.apply("turn_end", dict(turn=n, skipped=False, feedback=f"Moved 2 steps up on turn {n}.", stop_event=None, executed=[], seen_text=[],
                                 milestones_new=[], milestones=[], frames=0), n + 0.9)
    return window


def test_the_log_scrolls_back_with_keys_and_the_wheel_and_says_so(tmp_path):
    window = long_state_window()
    surf = surface()
    window.draw(surf, 50.0)
    rows = window.painter.log_rows
    assert window.scroll.total > 3 * rows and window.scroll.offset == 0
    newest = [line.text for line, _ in window.painter.log_lines(list(window.state.log), PANEL_W - 2 * PAD - 8)][-1]
    assert newest == "Result: Moved 2 steps up on turn 40."

    window.handle_key(pygame.K_PAGEUP)
    window.draw(surf, 50.0)
    assert window.scroll.offset == rows - 2
    save(surf, tmp_path / "scrolled.png")
    window.handle_wheel(2)  # two notches up: six lines further back
    assert window.scroll.offset == rows - 2 + 6
    window.handle_key(pygame.K_UP)
    window.handle_key(pygame.K_DOWN)
    window.handle_key(pygame.K_DOWN)
    assert window.scroll.offset == rows - 2 + 6 - 3
    window.handle_key(pygame.K_PAGEDOWN)
    window.handle_key(pygame.K_PAGEDOWN)
    assert window.scroll.offset == 0  # never below the newest
    window.handle_key(pygame.K_HOME)
    window.draw(surf, 50.0)
    assert window.scroll.offset == window.scroll.total - rows  # clamped to the oldest line
    oldest = window.painter.log_lines(list(window.state.log), PANEL_W - 2 * PAD - 8)[0][0].text
    assert oldest.startswith("Turn 1  ")
    window.handle_key(pygame.K_END)
    assert window.scroll.offset == 0


def region_has_text(surf, x0, y0, x1, y1, bg=(24, 27, 35)):
    box = surf.subsurface(pygame.Rect(x0, y0, x1 - x0, y1 - y0))
    return any(color != bg for color in set(tuple(c)[:3] for c in (box.get_at((x, y)) for x in range(0, x1 - x0, 3) for y in range(0, y1 - y0, 2))))


def has_color(surf, rect, color):
    box = surf.subsurface(rect)
    return any(tuple(box.get_at((x, y)))[:3] == color for x in range(0, rect.width, 5) for y in range(0, rect.height, 2))


def test_a_scrolled_back_log_stays_put_when_a_reply_arrives_and_a_following_log_follows(tmp_path):
    window = long_state_window()
    surf = surface()
    window.draw(surf, 50.0)
    rows = window.painter.log_rows
    width = PANEL_W - 2 * PAD - 8

    def visible_texts():
        flat = window.painter.log_lines(list(window.state.log), width)
        end = len(flat) - window.scroll.offset
        return [line.text for line, _ in flat[end - rows:end]]

    # following: a new turn pushes the view up with it
    window.handle_message(P.EVENT, ("turn_start", dict(turn=41, mode="overworld", location="Pallet Town", dialog_text=None)))
    window.draw(surf, 51.0)
    assert window.scroll.offset == 0 and visible_texts()[-1] == "(waiting for the model)"

    # scrolled back: the same lines stay on screen while the turn fills in
    window.handle_key(pygame.K_PAGEUP)
    window.draw(surf, 51.0)
    before = visible_texts()
    marker_before = window.scroll.offset
    window.handle_message(P.EVENT, ("model_call", dict(turn=41, attempt=0)))
    for piece in ('{"reasoning": "A long new thought that wraps over several lines of the log. ', "And it goes on and on for a good while. " * 3):
        window.handle_message(P.DELTA, ("text", piece))
    window.draw(surf, 52.0)
    assert window.scroll.offset > marker_before  # it grew with the new text...
    assert visible_texts() == before  # ...so the reader's place did not move
    save(surf, tmp_path / "scrolled_while_streaming.png")
    assert window.scroll.total > 0
    # the marker is drawn (a warning-coloured tag at the right of the THOUGHTS row)
    assert region_has_text(surf, PANEL_X + 300, 128, PANEL_X + PANEL_W - 10, 146)

    window.handle_key(pygame.K_END)
    window.draw(surf, 53.0)
    assert window.scroll.offset == 0 and visible_texts()[-1].endswith("good while.")


def test_long_text_wraps_and_never_reaches_anything_else_in_the_window(tmp_path):
    def render(reasoning, thinking):
        window = stream_window()
        play_earlier(window)
        s = window.state
        s.apply("turn_start", dict(turn=44, mode="overworld", location="Pallet Town", dialog_text=None), 200.0)
        s.apply("model_call", dict(turn=44, attempt=0), 200.0)
        window.handle_message(P.DELTA, ("thinking", thinking))
        window.handle_message(P.DELTA, ("text", '{"reasoning": ' + json_string(reasoning)))
        surf = surface()
        window.draw(surf, 210.0)
        return window, surf

    import json as _json

    def json_string(text):
        return _json.dumps(text)

    window_a, surf_a = render("short", "brief")
    long_word = "W" * 300
    window_b, surf_b = render(("word " * 400) + long_word + "\n\n" + "More text here. " * 60, ("think " * 500) + long_word)
    save(surf_b, tmp_path / "long.png")
    # the game, the turn list and the harness-sees area do not depend on the log: they are identical
    assert left_half(surf_a) == left_half(surf_b)
    # nor do the header and the status bar above the log (the status text is the same too)
    top = pygame.Rect(PANEL_X, 0, PANEL_W, 120)
    assert pygame.image.tobytes(surf_a.subsurface(top), "RGB") == pygame.image.tobytes(surf_b.subsurface(top), "RGB")
    # every laid-out line fits its column, and the bottom margin of the window stays empty
    width = PANEL_W - 2 * PAD - 8
    entry = window_b.state.log[-1]
    lines = window_b.painter.entry_lines(entry, width)
    assert all(window_b.painter.width(line.text) <= width for line in lines)
    assert not region_has_text(surf_b, PANEL_X + 4, WINDOW_SIZE[1] - 10, WINDOW_SIZE[0], WINDOW_SIZE[1])
    # the live thinking is cut to its end with a leading ellipsis, the reasoning is not cut at all
    texts = [l.text for l in lines]
    assert texts[texts.index("Thinking (the end of it)") + 1].startswith("…")
    assert sum(1 for t in texts if "More text here." in t) >= 8 and "W" * 20 in "".join(texts)


def test_the_status_line_is_above_the_log_and_always_visible(tmp_path):
    window = long_state_window()
    surf = surface()
    window.handle_message(P.EVENT, ("turn_start", dict(turn=41, mode="overworld", location="Pallet Town", dialog_text=None)))
    window.handle_message(P.EVENT, ("model_call", dict(turn=41, attempt=0)))
    window.handle_key(pygame.K_HOME)  # scrolled right back: the status still shows
    window.draw(surf, 100.0)
    assert window.state.status_line(100.0).startswith("reading the prompt")
    assert region_has_text(surf, PANEL_X + 8, 96, PANEL_X + 300, 118, bg=(12, 14, 18))
    save(surf, tmp_path / "home.png")


# --------------------------------------------------------------------------
# The viewer's thought log
# --------------------------------------------------------------------------


def test_the_viewer_log_holds_the_turns_before_the_selected_one_and_highlights_it(tmp_path):
    view = TrialView(synthetic_trial(tmp_path))
    state = view.state_at(5)  # turn 6
    assert [e.turn for e in state.log] == [1, 2, 3, 4, 5, 6]
    last = state.log[-1]
    assert last.reasoning == "Reasoning for turn 6. " and last.actions == "UP x2" and last.result == "Moved 2 steps up on turn 6."
    assert last.problems == ["reply 1 could not be used: empty"]  # turn 6 needed a second try
    skipped = state.log[4]
    assert skipped.skipped and skipped.problems == ["turn skipped: not json"] and skipped.invalid_raw == "not json"
    assert state.log[2].thinking == "thinking text"
    window = ViewerWindow(view)
    window.goto(5)
    surf = surface()
    window.draw(surf, 0.0)
    save(surf, tmp_path / "viewer_log.png")
    # the selected entry is highlighted; a live window (nothing selected) has no such colour
    from harness.live.render import BG_SELECT

    panel = pygame.Rect(PANEL_X, 150, PANEL_W, WINDOW_SIZE[1] - 150)
    assert has_color(surf, panel, BG_SELECT)
    live = stream_window()
    play_earlier(live)
    live_surf = surface()
    live.draw(live_surf, 200.0)
    assert not has_color(live_surf, panel, BG_SELECT)
    painter = window.painter
    flat = painter.log_lines(list(state.log), PANEL_W - 2 * PAD - 8)
    last_lines = [i for i, (_, idx) in enumerate(flat) if idx == len(state.log) - 1]
    assert last_lines and window.scroll.offset == 0
    # the turns before it are readable above it: scroll up to see turn 1
    window.handle_key(pygame.K_UP)
    assert window.scroll.offset == 3
    window.goto(6)  # moving to another turn shows it at the bottom again
    assert window.scroll.offset == 0 and window.index == 6
    window.handle_wheel(1)
    assert window.scroll.offset == 3
    window.handle_key(pygame.K_RIGHT)
    assert window.scroll.offset == 0


def test_the_viewer_shows_reflections_and_knowledge_changes_from_the_records(tmp_path):
    trial_dir = synthetic_trial(tmp_path, turns=3)
    import json as _json

    lines = [_json.loads(l) for l in (trial_dir / "turns.jsonl").read_text().splitlines()]
    lines[1]["extra"] = {"knowledge": {"changes": [{"kind": "added", "turn": 2, "name": "door", "old": None, "new": "is north", "reason": None, "cut": False}],
                                       "recall": [], "notice": None}}
    lines[2]["extra"] = {"reflection": {"trigger": "milestone", "reasoning": "We left the house.", "thinking": "Let me think back.",
                                        "invalid_reason": None, "latency_s": 3.5,
                                        "changes": [{"kind": "goals", "turn": 3, "name": None, "old": [], "new": ["Find Oak"], "reason": None, "cut": False}]}}
    (trial_dir / "turns.jsonl").write_text("".join(_json.dumps(l) + "\n" for l in lines))
    view = TrialView(trial_dir)
    state = view.state_at(2)
    assert [(e.kind, e.turn) for e in state.log] == [("turn", 1), ("turn", 2), ("turn", 3), ("reflection", 3)]
    assert state.log[1].changes == ["wrote 'door': is north"]
    reflection = state.log[3]
    assert (reflection.trigger, reflection.reasoning, reflection.thinking, reflection.changes) == (
        "milestone", "We left the house.", "Let me think back.", ["goals: Find Oak"])
    assert view.state_at(1).log[-1].turn == 2  # before the reflection's turn there is none
    window = ViewerWindow(view)
    window.goto(2)
    texts = [l.text for l, _ in window.painter.log_lines(list(state.log), PANEL_W - 2 * PAD - 8)]
    assert any(t.startswith("Looking back after turn 3  (milestone)") for t in texts) and "Memory: wrote 'door': is north" in texts


# --------------------------------------------------------------------------
# --watch with a model that streams: a fake SSE server on the fake game
# --------------------------------------------------------------------------


def streaming_server():
    from tests.test_loop import RIGHT
    from tests.test_model_client import Fake, Reply, chat, chunk, ev

    def reply_for(record):
        if record["method"] == "GET":
            return Reply(body={"data": [{"id": "fake-model"}]})
        if record["body"]["stream"]:
            pieces = [RIGHT[i:i + 9] for i in range(0, len(RIGHT), 9)]
            events = [ev(chunk(None, thinking="hmm "))] + [ev(chunk(p)) for p in pieces]
            events += [ev(chunk(None, finish="stop")), ev({"choices": [], "usage": {"prompt_tokens": 500, "completion_tokens": 20}}), ev("[DONE]")]
            return Reply(stream=events)
        return Reply(body=chat(RIGHT, reasoning_content="hmm", usage={"prompt_tokens": 500, "completion_tokens": 20}))

    return Fake(reply_for)


def streamed_cli_run(tmp_path, monkeypatch, name, extra_args, deltas):
    from harness.__main__ import main
    from harness.live.session import PipeSink
    from tests.test_runner import Game

    server = streaming_server()
    try:
        cfg = tmp_path / f"{name}.toml"
        cfg.write_text(f'[run]\nrom_path = "unused.gba"\nruns_dir = "{tmp_path / name}"\nscenario = "c1_walk"\ntrials = 1\nbase_seed = 7\n'
                       f'[model]\nbase_url = "{server.url}"\nname = "fake-model"\nconnection_retries = 0\n')
        def recording(self, kind, text):
            deltas.append((kind, text))
            REAL_SEND_DELTA(self, kind, text)

        monkeypatch.setattr(PipeSink, "send_delta", recording)
        monkeypatch.setenv("HARNESS_WATCH_SNAPSHOT", str(tmp_path / f"{name}.png"))
        code = main(["run", str(cfg), *extra_args], adapter_factory=lambda config: Game(5))
    finally:
        server.close()
    run_dir = next(p for p in (tmp_path / name).iterdir() if p.is_dir())
    posts = [r["body"] for r in server.requests if r["method"] == "POST"]
    return code, run_dir, posts


def test_watch_streams_the_reply_into_the_window_and_the_run_ends_the_same(tmp_path, monkeypatch, capsys):
    from harness.core.runlog import read_trial
    from tests.test_loop import RIGHT

    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    plain_deltas, watched_deltas, quiet_deltas = [], [], []
    code_a, run_a, posts_a = streamed_cli_run(tmp_path, monkeypatch, "plain", [], plain_deltas)
    capsys.readouterr()
    code_b, run_b, posts_b = streamed_cli_run(tmp_path, monkeypatch, "watched", ["--watch", "--watch-speed", "0"], watched_deltas)
    err_b = capsys.readouterr().err
    code_c, run_c, posts_c = streamed_cli_run(tmp_path, monkeypatch, "nostream", ["--watch", "--watch-speed", "0", "--no-stream"], quiet_deltas)
    err_c = capsys.readouterr().err
    assert code_a == code_b == code_c == 0
    assert "not watched" not in err_b + err_c and "without it" not in err_b + err_c

    # the saved config says how each run was made, and so does every turn's call record
    assert "stream = false" in (run_a / "config.toml").read_text() and all(p["stream"] is False for p in posts_a)
    assert "stream = true" in (run_b / "config.toml").read_text() and all(p["stream"] is True for p in posts_b) and posts_b
    assert "stream = false" in (run_c / "config.toml").read_text() and all(p["stream"] is False for p in posts_c)
    a, b, c = (read_trial(run / "trial_1") for run in (run_a, run_b, run_c))
    assert a.records[0].extra["model_calls"][0]["request_options"]["stream"] is False
    assert b.records[0].extra["model_calls"][0]["request_options"]["stream"] is True

    # the window was fed the pieces as they came, in order, once per call
    turns = b.trial["turns_played"]
    assert "".join(t for k, t in watched_deltas if k == "text") == RIGHT * turns
    assert "".join(t for k, t in watched_deltas if k == "thinking") == "hmm " * turns
    assert plain_deltas == [] and quiet_deltas == []

    # and the run itself is the same with or without the window, and with or without streaming
    for other in (b, c):
        assert a.trial["end_reason"] == other.trial["end_reason"] == "passed" and a.trial["milestones"] == other.trial["milestones"]
        assert [r.reply_raw for r in a.records] == [r.reply_raw for r in other.records]
        assert [r.thinking for r in a.records] == [r.thinking for r in other.records]
        assert [r.feedback for r in a.records] == [r.feedback for r in other.records]
        assert [r.prompt_tokens for r in a.records] == [r.prompt_tokens for r in other.records]
    picture = Image.open(tmp_path / "watched.png").convert("RGB")
    assert picture.size == WINDOW_SIZE and len(picture.getcolors(1 << 24)) > 20


def test_watch_without_a_display_still_streams_and_records_it(tmp_path, monkeypatch, capsys):
    for var in ("DISPLAY", "WAYLAND_DISPLAY", "SDL_VIDEODRIVER"):
        monkeypatch.delenv(var, raising=False)
    from harness.live import session

    monkeypatch.setattr(session.sys, "platform", "linux")
    deltas = []
    code, run_dir, posts = streamed_cli_run(tmp_path, monkeypatch, "nodisplay", ["--watch"], deltas)
    err = capsys.readouterr().err
    assert code == 0 and err.count("--watch: no display found") == 1
    assert "stream = true" in (run_dir / "config.toml").read_text() and posts and all(p["stream"] is True for p in posts)
    assert deltas == []  # there was no window to send them to
