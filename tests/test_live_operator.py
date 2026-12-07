"""The operator console in the watch window (WP8.7): keys, editors, the banner and the inspector.

Everything draws on offscreen surfaces under SDL's dummy video driver. The commands the window
sends are read back from the trial's operator folder, the way the loop reads them. Pictures for a
person to look at are written to tests/fixtures/live/ with UPDATE_LIVE_PICTURES=1.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
pygame = pytest.importorskip("pygame")

from harness.core.loop import Operator, run_trial  # noqa: E402
from harness.core.operator import read_commands, write_command  # noqa: E402
from harness.live import protocol as P  # noqa: E402
from harness.live.render import MIN_SIZE, WINDOW_SIZE, compute_layout  # noqa: E402
from harness.live.viewer import TrialView, ViewerWindow  # noqa: E402
from harness.live.window import BAR_TEXTS, GAME_KEYS, LiveWindow, last_record  # noqa: E402
from tests.test_live import FIXTURES, rgb_frame, shrink  # noqa: E402
from tests.test_live_layout import draw, region_bytes, rich_window  # noqa: E402
from tests.test_loop import RIGHT, reply, setup  # noqa: E402

SIZES = [WINDOW_SIZE, (1920, 1080)]


@pytest.fixture(scope="module", autouse=True)
def _pygame():
    pygame.display.init()
    pygame.font.init()
    yield


def console(tmp_path) -> tuple[LiveWindow, Path]:
    """A rich live window watching a trial whose operator folder is under ``tmp_path``."""
    window = rich_window()
    op = tmp_path / "trial_1" / "operator"
    op.mkdir(parents=True)
    window.state.operator_dir = str(op)
    return window, op


def sent(op: Path) -> list[tuple[str, str]]:
    return [(c.kind, c.text) for c in read_commands(op)]


def key(window, k, text="", mod=0):
    return window.handle_key(k, text, mod)


def type_text(window, text):
    for ch in text:
        if ch == "\n":
            key(window, pygame.K_RETURN)
        else:
            key(window, ord(ch.lower()) if ch.isalpha() else pygame.K_UNKNOWN, ch)


def game_band(window, surf):
    """The top of the game picture, where the banner goes."""
    area = window.painter.layout.game
    return region_bytes(surf, pygame.Rect(area.x, area.y, area.w, 90))


# --------------------------------------------------------------------------
# keys
# --------------------------------------------------------------------------


def test_f2_takes_the_controls_and_gives_them_back(tmp_path):
    window, op = console(tmp_path)
    key(window, pygame.K_F2)
    assert window.state.control and window.state.paused and sent(op) == [("pause", "")]
    for k in (pygame.K_UP, pygame.K_z, pygame.K_x, pygame.K_RETURN, pygame.K_BACKSPACE, pygame.K_LEFT):
        key(window, k)
    assert sent(op) == [("press", "UP"), ("press", "A"), ("press", "B"), ("press", "START"), ("press", "SELECT"), ("press", "LEFT")]
    assert window.view.scroll_of("log").offset == 0  # the arrows went to the game, not to the scrolling
    key(window, pygame.K_F2)  # the run was running before: give back and resume
    assert not window.state.control and not window.state.paused and sent(op) == [("release", ""), ("resume", "")]
    key(window, pygame.K_UP)
    assert sent(op) == []  # no longer a game key


def test_taking_the_controls_of_a_paused_run_leaves_it_paused(tmp_path):
    window, op = console(tmp_path)
    window.state.apply("paused", {"paused": True, "turn": 31, "why": "request"}, 1.0)
    key(window, pygame.K_F2)
    assert sent(op) == []  # already paused
    key(window, pygame.K_z)
    key(window, pygame.K_F2)
    assert sent(op) == [("press", "A"), ("release", "")] and window.state.paused
    key(window, pygame.K_F2)
    key(window, pygame.K_SPACE)  # Space while playing: give back and play on
    assert sent(op) == [("release", ""), ("resume", "")] and not window.state.control


def test_esc_while_playing_gives_back_and_closing_the_window_never_leaves_the_run_paused(tmp_path):
    window, op = console(tmp_path)
    key(window, pygame.K_F2)
    assert key(window, pygame.K_ESCAPE) is False and not window.state.control
    assert sent(op) == [("pause", ""), ("release", ""), ("resume", "")]
    key(window, pygame.K_SPACE)
    window.state.apply("paused", {"paused": True, "turn": 31, "why": "request"}, 1.0)
    key(window, pygame.K_F2)
    sent(op)
    assert key(window, pygame.K_ESCAPE) is False  # gives back; the run stays paused (it was paused before)
    assert key(window, pygame.K_ESCAPE) is True  # now it closes the window...
    window.on_close()  # ...and the child process calls this first
    assert sent(op) == [("release", ""), ("resume", "")] and not window.state.paused


def test_n_steps_only_a_paused_run(tmp_path):
    window, op = console(tmp_path)
    key(window, pygame.K_n)
    assert sent(op) == [] and "pause first" in window.state.status_line()
    window.state.apply("paused", {"paused": True, "turn": 31, "why": "start"}, 1.0)
    key(window, pygame.K_n)
    assert sent(op) == [("step", "")] and window.state.stepping
    window.state.apply("paused", {"paused": False, "turn": 31, "why": "step"}, 2.0)
    assert window.state.paused and window.state.stepping and not window.state.blocked
    window.state.apply("paused", {"paused": True, "turn": 32, "why": "step_done"}, 3.0)
    assert window.state.blocked and not window.state.stepping


def test_the_goals_editor_is_prefilled_and_keys_are_text_while_it_is_open(tmp_path):
    window, op = console(tmp_path)
    key(window, pygame.K_g)
    assert window.editor is not None and window.editor.text == "\n".join(window.state.knowledge["goals"])
    window.editor.text = ""
    type_text(window, "walk north\nnext")
    for k, ch in ((pygame.K_SPACE, " "), (pygame.K_n, "n"), (pygame.K_TAB, "\t"), (pygame.K_F2, "")):
        key(window, k, ch)  # none of these act as window keys while the editor is open
    assert not window.view.detail and not window.state.control and sent(op) == []
    assert window.editor.text == "walk north\nnext n"
    key(window, pygame.K_BACKSPACE)
    key(window, pygame.K_BACKSPACE)
    key(window, pygame.K_RETURN, mod=pygame.KMOD_LCTRL)  # Ctrl+Enter saves
    assert window.editor is None and sent(op) == [("goals", "walk north\nnext")]
    key(window, pygame.K_g)
    key(window, pygame.K_ESCAPE)  # Esc cancels: nothing is sent and the window stays open
    assert window.editor is None and sent(op) == []
    key(window, pygame.K_g)
    window.editor.text = ""
    key(window, pygame.K_s, "s", pygame.KMOD_LCTRL)  # Ctrl+S saves too; empty clears the goals
    assert sent(op) == [("goals", "")]


def test_the_hint_editor_takes_a_turns_line_and_sends_with_ctrl_enter(tmp_path):
    window, op = console(tmp_path)
    key(window, pygame.K_h)
    type_text(window, "try the door")
    key(window, pygame.K_RETURN)  # a new line, as in the goals and tips editors
    type_text(window, "turns: 15")
    assert window.editor is not None and sent(op) == []
    key(window, pygame.K_RETURN, mod=pygame.KMOD_LCTRL)
    assert window.editor is None and sent(op) == [("hint", "try the door\nturns: 15")]
    key(window, pygame.K_h)
    key(window, pygame.K_RETURN, mod=pygame.KMOD_LCTRL)  # an empty hint is not sent
    assert window.editor is None and sent(op) == []


def test_the_command_editor_shows_the_answer(tmp_path):
    window, op = console(tmp_path)
    key(window, pygame.K_c)
    type_text(window, "give potion")
    key(window, pygame.K_RETURN)
    assert sent(op) == [("command", "give potion")] and window.editor is not None
    assert "waiting" in window.editor.view(window.state.command_result).result[0]
    window.state.apply("operator", {"turn": 32, "kind": "command", "text": "give potion", "result": ["gave 1 Potion"], "refused": None}, 5.0)
    assert window.editor.view(window.state.command_result).result == ["gave 1 Potion"]
    assert "command: gave 1 Potion" in window.state.status_line(5.0)
    type_text(window, "x")  # typing again starts a new command
    assert window.editor.text == "x"
    window.state.apply("operator", {"turn": 32, "kind": "command", "text": "x", "result": [], "refused": "unknown command"}, 6.0)
    assert window.state.command_result == ["refused: unknown command"]
    key(window, pygame.K_ESCAPE)
    assert window.editor is None


def test_operator_events_update_the_goals_and_the_turn_list(tmp_path):
    window, _ = console(tmp_path)
    s = window.state
    before = {"goals": list(s.knowledge["goals"]), "entries": list(s.knowledge["entries"])}
    after = {"goals": ["Go north"], "entries": before["entries"]}
    s.apply("operator", {"turn": 31, "kind": "goals", "text": "Go north", "result": ["operator goals: Go north"],
                         "refused": None, "before": before, "after": after}, 1.0)
    assert s.goals == ["Go north"] and s.knowledge["goals"] == ["Go north"]
    assert s.memory_changes[-1].new == ["Go north"] and "operator goals: Go north" in s.memory[-1]
    s.apply("turn_start", {"turn": 31, "knowledge": after}, 2.0)  # the next turn sees no new write
    assert not any("Go north" in m and not m.startswith("t31: operator") for m in s.memory)
    s.apply("manual_press", {"turn": 32, "button": "A", "feedback": "Pressed A: nothing happened."}, 3.0)
    assert "you pressed A" in s.status_line()
    s.apply("manual_turn", {"turn": 32, "buttons": ["A", "UP"], "executed": ["A", "UP"], "feedback": "Moved up.",
                            "stop_event": None, "milestones": [], "milestones_new": []}, 4.0)
    assert s.turns[-1].actions == "human: A, UP" and s.log[-1].kind == "manual" and s.turn == 32


# --------------------------------------------------------------------------
# pictures: the banner, the editors, the inspector
# --------------------------------------------------------------------------


@pytest.mark.parametrize("size", SIZES)
def test_the_banner_says_paused_or_you_are_playing(tmp_path, size):
    window, _ = console(tmp_path)
    plain = draw(window, size)
    band_plain = game_band(window, plain)
    window.state.paused = True
    pausing = game_band(window, draw(window, size))
    window.state.apply("paused", {"paused": True, "turn": 31, "why": "request"}, 1.0)
    paused_surf = draw(window, size)
    paused = game_band(window, paused_surf)
    window.state.control = True
    playing_surf = draw(window, size)
    playing = game_band(window, playing_surf)
    assert len({band_plain, pausing, paused, playing}) == 4  # four different bands
    L = window.painter.layout
    # the banner stays on the picture: the panels at the right are the same with and without it
    assert region_bytes(paused_surf, L.panel) == region_bytes(playing_surf, L.panel)
    assert window.painter.banner(window.state)[0] == "YOU ARE PLAYING"
    window.state.control = False
    assert window.painter.banner(window.state)[0] == "PAUSED"
    shrink(paused_surf, tmp_path / "paused.png")
    shrink(playing_surf, tmp_path / "playing.png")


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("kind", ["goals", "hint", "command"])
def test_each_editor_draws_inside_the_window_and_grows_with_its_text(tmp_path, size, kind):
    window, _ = console(tmp_path)
    key(window, {"goals": pygame.K_g, "hint": pygame.K_h, "command": pygame.K_c}[kind])
    base = draw(window, size)
    window.editor.text = "x"
    one = draw(window, size)
    window.editor.text = ("a long line of text " * 30) + ("\nanother goal" if kind == "goals" else "")
    long = draw(window, size)
    assert base.get_size() == long.get_size() == size
    assert region_bytes(base, pygame.Rect(0, 0, *size)) != region_bytes(one, pygame.Rect(0, 0, *size))
    lines = window.painter.editor_lines(window.editor.view([]), 500)
    assert len(lines) > 2 and all(window.painter.width(line.text) <= 500 for line in lines)
    # nothing is drawn far outside the box: the bottom edge of the window is the same as without an editor
    edge = pygame.Rect(0, size[1] - 4, size[0], 4)
    window.editor = None
    assert region_bytes(long, edge) == region_bytes(draw(window, size), edge)
    shrink(long, tmp_path / f"editor_{kind}.png")


def trial_with_turns(tmp_path) -> Path:
    """A real trial folder from the fake game: a model turn, a manual turn, a model turn."""
    config, game, model, trial, scenario = setup(tmp_path, [reply([{"button": "RIGHT", "count": 2}], reasoning="go east " * 40), RIGHT],
                                                 budget=3, pass_milestone=None, length=20)
    operator = Operator(trial)
    batches = [[("step", "")], [("press", "RIGHT LEFT")], [("resume", "")]]

    def sleep(seconds):
        for kind, text in batches.pop(0) if batches else [("resume", "")]:
            write_command(operator.dir, kind, text)

    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, operator=operator, sleep=sleep, start_paused=True)
    return trial.path


def test_last_record_reads_the_end_of_a_long_file(tmp_path):
    path = tmp_path / "turns.jsonl"
    assert last_record(path) is None
    path.write_text("".join(json.dumps({"turn": n, "pad": "x" * 50_000}) + "\n" for n in range(1, 9)) + '{"turn": 9, "torn')
    assert last_record(path, chunk=1000)["turn"] == 8  # a torn last line is skipped


@pytest.mark.parametrize("size", SIZES)
def test_the_inspector_shows_the_last_turn_in_full(tmp_path, size):
    trial = trial_with_turns(tmp_path)
    window = rich_window()
    window.state.operator_dir = str(trial / "operator")
    window.handle_message(P.FRAME, rgb_frame())
    key(window, pygame.K_i)
    assert window.view.inspect
    surf = draw(window, size)
    record = window.inspected()
    assert record["turn"] == 3 and record["prompt"].startswith("=== SYSTEM ===")
    painter = window.painter
    prompt_rect, details_rect = painter.regions["i_prompt"], painter.regions["i_details"]
    assert not prompt_rect.colliderect(details_rect) and pygame.Rect(0, 0, *size).contains(prompt_rect.union(details_rect))
    prompt, details = painter.inspect_lines(record, 600, 600)
    text = "\n".join(line.text for line in details)
    for part in ("REPLY (raw)", "THINKING", "MODEL CALLS", "STUCK DETECTOR", "ACTIONS AND RESULT", "PRESS DETAILS",
                 "total: 100 tokens in, 20 out, 0.5 s", "turns_since_progress"):
        assert part in text, part
    assert "=== USER ===" in "\n".join(line.text for line in prompt)
    assert "a human took the controls and pressed RIGHT, LEFT" in " ".join(line.text for line in prompt)
    # the wheel scrolls the column under the pointer, and only that one
    window.handle_wheel(-3, details_rect.center)
    assert window.view.scroll_of("i_details").offset == 9 and window.view.scroll_of("i_prompt").offset == 0
    shrink(surf, tmp_path / "inspector.png")
    # the manual turn: its presses, one by one
    manual = json.loads((trial / "turns.jsonl").read_text().splitlines()[1])
    _, details = painter.inspect_lines(manual, 600, 600)
    text = "\n".join(line.text for line in details)
    assert "EACH PRESS (the operator's)" in text and "press 2: LEFT" in text and "REPLY (raw)" not in text
    key(window, pygame.K_i)
    assert not window.view.inspect


def test_the_viewer_inspects_the_chosen_turn_and_marks_manual_turns(tmp_path):
    trial = trial_with_turns(tmp_path)
    viewer = ViewerWindow(TrialView(trial))
    state = viewer.view.state_at(1)
    assert state.status.startswith("a human played this turn: RIGHT, LEFT")
    assert state.turns[-1].actions == "human: RIGHT, LEFT" and state.log[-1].kind == "manual"
    viewer.goto(1)
    viewer.handle_key(pygame.K_i)
    for size in SIZES:
        surf = pygame.Surface(size)
        viewer.draw(surf, 0.0)
        assert "i_details" in viewer.painter.regions
    assert viewer._record(1)["intervention"]["kind"] == "manual"
    viewer.handle_key(pygame.K_ESCAPE)
    assert not viewer.panels.inspect


def test_the_bar_names_the_console_keys():
    assert all(word in BAR_TEXTS[0] for word in ("Space", "N step", "F2", "G goals", "H hint", "C cmd", "I inspect", "F5"))
    assert set(GAME_KEYS.values()) >= {"UP", "DOWN", "LEFT", "RIGHT", "A", "B", "START", "SELECT"}


def test_the_fixture_pictures_of_the_console():
    """Pictures for a person: the banner, the goals editor and the inspector at 1280x720."""
    names = ("console_paused_1280.png", "console_playing_1280.png", "console_goals_editor_1280.png",
             "console_command_editor_1280.png", "console_inspector_1280.png", "console_inspector_1920.png")
    if os.environ.get("UPDATE_LIVE_PICTURES"):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            window, _ = console(Path(tmp))
            window.state.apply("paused", {"paused": True, "turn": 31, "why": "request"}, 1.0)
            shrink(draw(window), FIXTURES / names[0])
            window.state.control = True
            window.state.apply("manual_press", {"turn": 31, "button": "A", "feedback": "Pressed A: a dialog opened."}, 2.0)
            shrink(draw(window), FIXTURES / names[1])
            window.state.control = False
            key(window, pygame.K_g)
            shrink(draw(window), FIXTURES / names[2])
            key(window, pygame.K_ESCAPE)
            key(window, pygame.K_c)
            type_text(window, "give potion")
            key(window, pygame.K_RETURN)
            window.state.apply("operator", {"turn": 31, "kind": "command", "text": "give potion",
                                            "result": ["gave 1 Potion; the bag has 2 now"], "refused": None}, 3.0)
            shrink(draw(window), FIXTURES / names[3])
            key(window, pygame.K_ESCAPE)
            trial = trial_with_turns(Path(tmp))
            window.state.operator_dir = str(trial / "operator")
            window._record_stale = True
            key(window, pygame.K_i)
            shrink(draw(window), FIXTURES / names[4])
            shrink(draw(window, (1920, 1080)), FIXTURES / names[5])
    for name in names:
        assert (FIXTURES / name).stat().st_size > 5_000


def test_min_size_still_draws_every_console_view(tmp_path):
    window, _ = console(tmp_path)
    window.state.apply("paused", {"paused": True, "turn": 31, "why": "request"}, 1.0)
    window.state.control = True
    for setup_view in (lambda: None, lambda: key(window, pygame.K_g), lambda: (key(window, pygame.K_ESCAPE), key(window, pygame.K_i))):
        setup_view()
        assert draw(window, MIN_SIZE).get_size() == MIN_SIZE
    assert compute_layout(MIN_SIZE).game.w > 0
