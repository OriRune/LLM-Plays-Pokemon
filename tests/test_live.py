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
from harness.live.render import GAME_H, GAME_W, PANEL_W, PAD, WINDOW_SIZE, Painter  # noqa: E402
from harness.live.session import PipeSink  # noqa: E402
from harness.live.state import LiveState, PanelState  # noqa: E402
from harness.live.viewer import TrialView, ViewError, ViewerWindow, resolve_trial_dir  # noqa: E402
from harness.live.window import LiveWindow  # noqa: E402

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


def test_the_panel_never_has_more_lines_than_fit_and_reasoning_gets_the_room():
    painter = Painter()
    s = PanelState(model="m", scenario="s1", preset="baseline", turn=3, budget=10, reasoning="word " * 600, actions="A x12",
                   note="n " * 200, thinking="t " * 2000, dialog_text="line\n" * 40, feedback="f " * 100, location="Somewhere",
                   mode="overworld", goals=["g " * 80] * 4, memory=["m " * 50] * 20)
    blocks = painter._blocks(s, 0.0, PANEL_W - 2 * PAD)
    available = 30
    shown = painter.allocate(blocks, available)
    assert sum(len(b) for b in shown) <= available
    by_first = {b.lines[0][0][:6]: len(lines) for b, lines in zip(blocks, shown) if b.lines}
    assert all(len(lines) >= min(b.minimum, len(b.lines)) for b, lines in zip(blocks, shown))
    reasoning_index = next(i for i, b in enumerate(blocks) if b.lines[0][0].startswith("word"))
    assert len(shown[reasoning_index]) > 5 and shown[reasoning_index][-1][0].endswith("…")  # cut with an ellipsis, not silently
    assert by_first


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


def test_keys_pause_speed_and_help():
    sent = []
    window = LiveWindow(lambda kind, payload: sent.append((kind, payload)))
    window.state.speed = 2.0
    assert window.handle_key(pygame.K_SPACE) is False
    assert window.state.paused and sent[-1] == (P.PAUSE, True)
    window.handle_message(P.BLOCKED, True)
    surf = surface()
    window.draw(surf)
    assert window.state.blocked
    window.handle_key(pygame.K_SPACE)
    assert not window.state.paused and not window.state.blocked and sent[-1] == (P.PAUSE, False)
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
    for name in ("viewer_turn_44.png", "live_model_replied.png", "live_invalid_reply_pausing.png"):
        assert (FIXTURES / name).stat().st_size > 5_000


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
