"""The live bus (WP8.31): framing, the replay buffer, subscribers that come late, leave or are slow,
``live.json``, an attached window, and that a run with the bus and three subscribers plays exactly as
one without."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

from harness.live import protocol as P  # noqa: E402
from harness.live.bus import (  # noqa: E402
    INFO_NAME,
    SOCKET_NAME,
    BusClient,
    BusSink,
    Decoder,
    NoLiveRun,
    ReplayBuffer,
    TeeSink,
    encode,
    find_live,
)

ROOT = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------------- helpers


def run_folders(tmp_path: Path, name: str = "run1") -> tuple[Path, Path]:
    run_dir = tmp_path / "runs" / name
    trial = run_dir / "trial_1"
    (trial / "operator").mkdir(parents=True)
    return run_dir, trial


def trial_start(trial: Path, **extra) -> dict:
    return {"trial": 1, "scenario": "c1_walk", "budget_turns": 500, "first_turn": 1, "milestones": [],
            "operator_dir": str(trial / "operator"), **extra}


def open_bus(tmp_path: Path, **kwargs) -> tuple[BusSink, Path, Path, list[str]]:
    said: list[str] = []
    bus = BusSink({"model": "m", "preset": "full", "scenario": "c1_walk", "trials": 1, "stream": True},
                  say=said.append, **kwargs)
    run_dir, trial = run_folders(tmp_path)
    bus.observer("trial_start", trial_start(trial))
    return bus, run_dir, trial, said


def read_until(client: BusClient, kind: str, timeout: float = 5.0) -> list[tuple[dict, bytes]]:
    got = []
    deadline = time.monotonic() + timeout
    while True:
        message = client.recv(timeout=max(0.01, deadline - time.monotonic()))
        if message is None:
            raise AssertionError(f"the stream ended before {kind!r}: {[h['kind'] for h, _ in got]}")
        got.append(message)
        if message[0]["kind"] == kind:
            return got


def wait_for(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        time.sleep(0.005)


def turn_events(bus: BusSink, turn: int, size: int = 0) -> None:
    bus.observer("turn_start", {"turn": turn, "goals": [f"goal {turn}"], "facts_text": "x" * size})
    bus.observer("turn_end", {"turn": turn, "feedback": f"moved {turn}"})


# --------------------------------------------------------------------------- framing


def test_messages_round_trip_whatever_the_stream_is_cut_into():
    icon = bytes(range(256))
    blobs = [encode({"kind": "event", "name": "icon", "data": {"key": "4", "png": icon}}),
             encode({"kind": "frame", "width": 2, "height": 1, "format": "rgb"}, b"\x01\x02\x03\x04\x05\x06"),
             encode({"kind": "event", "name": "reply", "data": {"raw": "é ✓ \n", "actions": ("UP", "A")}})]
    stream = b"".join(blobs)
    decoder = Decoder()
    got = []
    for i in range(len(stream)):  # a byte at a time
        got += decoder.feed(stream[i:i + 1])
    assert [h["kind"] for h, _ in got] == ["event", "frame", "event"]
    assert got[0][0]["data"]["png"] == icon  # bytes survive JSON
    assert got[1][1] == b"\x01\x02\x03\x04\x05\x06" and got[1][0]["width"] == 2
    assert got[2][0]["data"] == {"raw": "é ✓ \n", "actions": ["UP", "A"]}
    with pytest.raises(ValueError):
        Decoder(max_message=100).feed(encode({"kind": "x", "pad": "y" * 200}))
    with pytest.raises(ValueError):
        Decoder().feed(b"\x00\x00\x00\x06\x00\x00\x00\x02[]")  # a header that is no object with a kind


# --------------------------------------------------------------------------- replay buffer


def test_the_replay_buffer_keeps_the_last_200_turns_and_the_latest_sticky_events():
    buf = ReplayBuffer(turns=200)
    blob = lambda text: text.encode()  # noqa: E731
    buf.add("trial_start", {"first_turn": 1}, blob("start"))
    buf.add("icon", {"key": "4"}, blob("icon4"))
    buf.add("tips", {"turn": 1}, blob("tips1"))
    buf.add("character", {"turn": 2}, blob("char2"))
    for turn in range(1, 301):
        buf.add("turn_start", {"turn": turn}, blob(f"ts{turn}"))
        if turn == 150:
            buf.add("tips", {"turn": 150}, blob("tips150"))
            buf.add("icon", {"key": "5"}, blob("icon5"))
    names = [b.decode() for b in buf.blobs()]
    assert names[:4] == ["start", "icon4", "char2", "icon5"] or names[:3] == ["start", "icon4", "char2"]
    assert "tips1" not in names and "tips150" in names  # superseded and old: gone; the latest: kept
    assert "ts100" not in names and "ts101" in names and names[-1] == "ts300"
    assert sum(n.startswith("ts") for n in names) == 200
    # a new trial starts afresh
    buf.add("trial_start", {"first_turn": 51}, blob("start2"))
    assert [b.decode() for b in buf.blobs()] == ["start2"] and buf.turn == 50


def test_the_replay_buffer_has_a_byte_limit_and_still_keeps_the_sticky_events():
    buf = ReplayBuffer(turns=200, max_bytes=1000)
    buf.add("trial_start", {"first_turn": 1}, b"s" * 100)
    for turn in range(1, 50):
        buf.add("turn_end", {"turn": turn}, b"t" * 100)
    blobs = buf.blobs()
    assert blobs[0] == b"s" * 100 and buf.bytes <= 1000 and len(blobs) == 10


# --------------------------------------------------------------------------- live.json


def test_live_json_and_the_socket_follow_the_run(tmp_path):
    bus = BusSink({}, say=lambda text: None)
    bus.observer("model_call", {"turn": 0})  # before a trial starts there is nowhere to listen
    assert not list(tmp_path.rglob(INFO_NAME))
    bus, run_dir, trial, said = open_bus(tmp_path)
    sock = run_dir / SOCKET_NAME
    assert stat.S_ISSOCK(sock.stat().st_mode) and stat.S_IMODE(sock.stat().st_mode) == 0o600
    info = json.loads((run_dir / INFO_NAME).read_text())
    assert info["pid"] == os.getpid() and info["socket"] == str(sock) and info["ended"] is None
    assert info["trial_dir"] == str(trial.resolve()) and info["started"]
    assert any("harness watch" in line for line in said)
    assert find_live(run_dir).socket == sock and find_live(trial).run_dir == run_dir
    assert find_live(tmp_path / "runs").run_dir == run_dir  # a folder of runs: the newest live one
    trial2 = run_dir / "trial_2"
    (trial2 / "operator").mkdir(parents=True)
    bus.observer("trial_start", {**trial_start(trial2), "trial": 2})
    assert json.loads((run_dir / INFO_NAME).read_text())["trial_dir"] == str(trial2.resolve())
    bus.finish("done")
    assert not sock.exists()
    info = json.loads((run_dir / INFO_NAME).read_text())
    assert info["ended"]
    with pytest.raises(NoLiveRun, match="ended"):
        find_live(run_dir)
    with pytest.raises(NoLiveRun, match="no live run"):
        find_live(tmp_path / "runs")


def test_a_dead_process_is_not_a_live_run(tmp_path):
    run_dir = tmp_path / "r"
    run_dir.mkdir()
    (run_dir / INFO_NAME).write_text(json.dumps({"pid": 2 ** 22 + 12345, "socket": str(run_dir / SOCKET_NAME), "ended": None}))
    with pytest.raises(NoLiveRun, match="not running"):
        find_live(run_dir)
    with pytest.raises(NoLiveRun, match="no live run"):  # its folder holds only the dead one
        find_live(tmp_path)


def test_a_run_folder_too_long_for_a_socket_address_still_works(tmp_path):
    deep = tmp_path / ("d" * 60) / ("e" * 60)
    bus, run_dir, trial, _ = open_bus(deep)
    assert len(str(run_dir / SOCKET_NAME)) > 108
    client = BusClient(find_live(run_dir).socket)
    assert read_until(client, "replay_done")[0][0]["kind"] == "welcome"
    client.close()
    bus.finish()


# --------------------------------------------------------------------------- subscribers


def test_a_late_subscriber_gets_the_buffer_then_the_live_stream(tmp_path):
    bus, run_dir, trial, _ = open_bus(tmp_path, speed=4.0, read_speed=25.0)
    bus.observer("icon", {"key": "4", "png": b"\x89PNG"})
    for turn in range(1, 4):
        turn_events(bus, turn)
    bus.send_keys(["A"])
    bus.send_frame(2, 1, b"abcdef")
    bus.observer("model_call", {"turn": 4, "attempt": 0})
    bus.send_delta("thinking", "hm")
    bus.send_delta("text", '{"reasoning": "go')
    bus.send_delta("text", ' right"')
    client = BusClient(run_dir / SOCKET_NAME)
    got = read_until(client, "replay_done")
    kinds = [h["kind"] if h["kind"] != "event" else h["name"] for h, _ in got]
    assert kinds == ["welcome", "hello", "trial_start", "icon", "turn_start", "turn_end", "turn_start", "turn_end",
                     "turn_start", "turn_end", "model_call", "delta", "delta", "keys", "replay_done"]
    welcome, hello = got[0][0], got[1][0]["data"]
    assert welcome["accepts"] == ["speed", "read_speed"] and welcome["run_dir"] == str(run_dir.resolve())
    assert hello["model"] == "m" and hello["speed"] == 4.0 and hello["read_speed"] == 25.0
    deltas = [(h["part"], h["text"]) for h, _ in got if h["kind"] == "delta"]
    assert deltas == [("thinking", "hm"), ("text", '{"reasoning": "go right"')]  # the reply so far, joined
    icon = next(h for h, _ in got if h.get("name") == "icon")
    assert icon["data"]["png"] == b"\x89PNG"
    frame = client.recv()  # the newest frame comes right after the buffer
    assert frame[0]["kind"] == "frame" and frame[1] == b"abcdef"
    # live from here
    turn_events(bus, 4)
    bus.send_frame(2, 1, b"ghijkl")
    seen = []
    while len(seen) < 3:
        seen.append(client.recv())
    assert [h.get("name", h["kind"]) for h, _ in seen] == ["turn_start", "turn_end", "frame"] and seen[2][1] == b"ghijkl"
    bus.finish("the report")
    rest = []
    while (m := client.recv()) is not None:
        rest.append(m)
    assert rest[-1][0] == {"kind": "end", "report": "the report"}
    client.close()


def test_three_subscribers_one_leaves_and_comes_back(tmp_path):
    bus, run_dir, trial, _ = open_bus(tmp_path)
    clients = [BusClient(run_dir / SOCKET_NAME) for _ in range(3)]
    for c in clients:
        read_until(c, "replay_done")
    wait_for(lambda: bus.subscribers() == 3)
    clients[1].close()
    wait_for(lambda: bus.subscribers() == 2)
    for turn in range(1, 6):
        turn_events(bus, turn)
    for c in (clients[0], clients[2]):
        got = [c.recv() for _ in range(10)]
        assert [h["data"]["turn"] for h, _ in got] == [1, 1, 2, 2, 3, 3, 4, 4, 5, 5]
    again = BusClient(run_dir / SOCKET_NAME)  # reopened: the buffer again, now with the five turns
    got = read_until(again, "replay_done")
    assert sum(1 for h, _ in got if h.get("name") == "turn_end") == 5
    assert bus.stats["left"] == 1 and bus.stats["attached_total"] == 4
    bus.finish()
    for c in (clients[0], clients[2], again):
        c.close()


def test_a_slow_subscriber_never_blocks_the_run_and_is_dropped(tmp_path):
    bus, run_dir, trial, _ = open_bus(tmp_path, queue_max_bytes=1 << 20)
    slow = BusClient(run_dir / SOCKET_NAME)  # never reads
    fast = BusClient(run_dir / SOCKET_NAME)
    wait_for(lambda: bus.subscribers() == 2)
    received: list[int] = []
    done = threading.Event()

    def reader():
        while (m := fast.recv(timeout=10)) is not None:
            if m[0].get("name") == "turn_end":
                received.append(m[0]["data"]["turn"])
            if m[0]["kind"] == "end":
                break
        done.set()

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    worst = 0.0
    frame = bytes(240 * 160 * 3)
    for turn in range(1, 401):
        start = time.perf_counter()
        turn_events(bus, turn, size=20_000)
        for _ in range(5):
            bus.send_frame(240, 160, frame)
        worst = max(worst, time.perf_counter() - start)
        time.sleep(0.002)  # a real turn takes seconds; this lets the reading subscriber (a thread here) keep up
    assert worst < 0.05  # never waits for a subscriber (8 MB of events went to one that reads nothing)
    wait_for(lambda: bus.stats["dropped_slow"] >= 1, timeout=10)
    assert bus.stats["dropped_slow"] == 1, bus.stats
    bus.finish("end")
    assert done.wait(10)
    assert received == list(range(1, 401))  # the subscriber that keeps up got every event
    assert bus.stats["frames_skipped"] > 0
    slow.close()
    fast.close()


def test_frames_that_were_not_sent_yet_are_replaced_by_newer_ones(tmp_path):
    bus, run_dir, trial, _ = open_bus(tmp_path)
    client = BusClient(run_dir / SOCKET_NAME)
    read_until(client, "replay_done")
    for i in range(200):
        bus.send_frame(240, 160, bytes([i]) * (240 * 160 * 3))
    bus.observer("turn_end", {"turn": 1})
    frames, marker = [], False
    while not marker:
        header, blob = client.recv()
        if header["kind"] == "frame":
            frames.append(blob[0])
        marker = header.get("name") == "turn_end"
    while client.poll(0.3):
        header, blob = client.recv()
        if header["kind"] == "frame":
            frames.append(blob[0])
    assert frames[-1] == 199 and len(frames) < 200 and frames == sorted(frames)
    bus.finish()
    client.close()


def test_subscribers_may_only_change_the_pacing(tmp_path):
    bus, run_dir, trial, _ = open_bus(tmp_path, speed=2.0, read_speed=25.0)
    a, b = BusClient(run_dir / SOCKET_NAME), BusClient(run_dir / SOCKET_NAME)
    read_until(a, "replay_done")
    read_until(b, "replay_done")
    a.send_speed(8)
    wait_for(lambda: bus.desired_speed() == 8.0)
    assert read_until(b, "pacing")[-1][0] == {"kind": "pacing", "speed": 8.0, "read_speed": 25.0}  # the other one is told
    a.send_read_speed(0)
    wait_for(lambda: bus.desired_read_speed() == 0.0)
    for bad in ({"kind": "speed", "speed": -1}, {"kind": "speed", "speed": "fast"}, {"kind": "pause", "pause": True},
                {"kind": "command", "command": "heal"}, {"kind": "speed", "speed": True}):
        a.send(bad)
    wait_for(lambda: bus.stats["ignored_messages"] == 5)
    assert bus.desired_speed() == 8.0 and bus.wait_if_paused() is False and not bus.paused
    assert not list((trial / "operator").iterdir())  # nothing reached the operator queue
    later = BusClient(run_dir / SOCKET_NAME)
    assert read_until(later, "hello")[-1][0]["data"]["speed"] == 8.0  # a new subscriber hears the current pacing
    bus.finish()
    for c in (a, b, later):
        c.close()


def test_the_tee_sink_feeds_the_window_and_the_bus_and_shares_the_pacing(tmp_path):
    class Pipe:
        def __init__(self):
            self.got, self.speed, self.alive, self.pacing = [], 2.0, True, []

        def desired_speed(self):
            return self.speed

        def wait_if_paused(self):
            return False

        def send_frame(self, *a):
            self.got.append(("frame", a))

        def send_keys(self, names):
            self.got.append(("keys", names))

        def send_event(self, name, data):
            self.got.append(("event", name))

        def send_delta(self, kind, text):
            self.got.append(("delta", text))

        def send_pacing(self, speed, read_speed):
            self.speed = speed
            self.pacing.append(speed)

    pipe = Pipe()
    bus, run_dir, trial, _ = open_bus(tmp_path, speed=2.0, read_speed=25.0)
    tee = TeeSink(pipe, bus)
    tee.observer("turn_start", {"turn": 1})
    tee.send_delta("text", "x")
    tee.send_frame(1, 1, b"abc")
    assert [k for k, _ in pipe.got] == ["event", "delta", "frame"]
    pipe.speed = 4.0  # the window's + key
    assert tee.desired_speed() == 4.0 and bus.desired_speed() == 4.0
    bus.set_pacing(speed=0.5)  # a subscriber's
    assert tee.desired_speed() == 0.5 and pipe.pacing == [0.5] and tee.desired_speed() == 0.5
    pipe.alive = False
    assert tee.alive  # the bus still serves
    bus.finish()
    assert not tee.alive


# --------------------------------------------------------------------------- the attached window


def pump(link, window, until) -> None:
    deadline = time.monotonic() + 5
    while not until():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        while link.poll():
            window.handle_message(*link.recv())
        time.sleep(0.002)


def test_an_attached_window_gets_the_buffer_and_live_events_and_its_keys_write_the_inbox(tmp_path):
    pygame = pytest.importorskip("pygame")
    pygame.display.init()
    pygame.font.init()
    from harness.core.operator import read_commands
    from harness.live.attach import BusLink, GONE_REPORT
    from harness.live.window import LiveWindow

    bus, run_dir, trial, _ = open_bus(tmp_path)
    for turn in range(1, 31):
        turn_events(bus, turn)
    bus.send_frame(240, 160, bytes(240 * 160 * 3))
    link = BusLink(BusClient(run_dir / SOCKET_NAME), find_live(run_dir), say=lambda text: None)
    window = LiveWindow(link.send)
    window.attached = True
    pump(link, window, lambda: link.replayed and not link.poll())
    assert window.state.turn == 30 and window.state.operator_dir == str(trial / "operator")
    assert window.state.model == "m" and window._frame is not None
    turn_events(bus, 31)  # live
    pump(link, window, lambda: window.state.turn == 31)
    surface = pygame.Surface((1280, 720))
    window.draw(surface, time.monotonic())
    # the operator keys write the trial's queue
    window.handle_key(pygame.K_SPACE)
    window.handle_key(pygame.K_F5)
    window.handle_key(pygame.K_h)
    for ch in "go north":
        window.handle_key(0, ch)
    window.handle_key(pygame.K_RETURN, "", pygame.KMOD_CTRL)
    kinds = [c.kind for c in read_commands(trial / "operator")]
    assert kinds == ["pause", "hint"] and (trial / "operator" / "save.txt").exists()
    window.handle_key(pygame.K_PLUS)  # the speed goes over the bus
    wait_for(lambda: bus.desired_speed() == 4.0)
    # closing an attached window keeps the pause (the run never waits for it) ...
    window.on_close()
    assert [c.kind for c in read_commands(trial / "operator")] == []
    link.close()
    # ... and it can be opened again: the buffer once more, with the pause it asked for
    bus.observer("paused", {"paused": True, "turn": 32, "why": "request"})
    link2 = BusLink(BusClient(run_dir / SOCKET_NAME), find_live(run_dir), say=lambda text: None)
    window2 = LiveWindow(link2.send)
    window2.attached = True
    pump(link2, window2, lambda: link2.replayed and not link2.poll())
    assert window2.state.turn == 31 and window2.state.paused
    window2.handle_key(pygame.K_F2)  # takes the controls of a paused run, then the window closes
    window2.on_close()
    assert [c.kind for c in read_commands(trial / "operator")] == ["release"]  # given back; the pause stays
    bus.finish("All done.")
    pump(link2, window2, lambda: window2.state.report == "All done.")
    assert not link2.poll() and window2.state.report == "All done."  # the end, and no "went away" after it
    link2.close()
    # a run whose bus goes away without an end says so
    bus3, run3, trial3, _ = open_bus(tmp_path / "other")
    link3 = BusLink(BusClient(run3 / SOCKET_NAME), find_live(run3), say=lambda text: None)
    window3 = LiveWindow(link3.send)
    pump(link3, window3, lambda: link3.replayed)
    bus3.close()
    pump(link3, window3, lambda: window3.state.report == GONE_REPORT)
    link3.close()


def test_the_watch_command_attaches_a_real_window_process_and_closing_it_leaves_the_run(tmp_path):
    pytest.importorskip("pygame")
    bus, run_dir, trial, _ = open_bus(tmp_path)
    for turn in range(1, 6):
        turn_events(bus, turn)
    bus.send_frame(240, 160, bytes([40]) * (240 * 160 * 3))
    snapshot = tmp_path / "attached.png"
    env = {**os.environ, "SDL_VIDEODRIVER": "dummy", "HARNESS_WATCH_SNAPSHOT": str(snapshot), "PYTHONPATH": str(ROOT)}
    proc = subprocess.Popen([sys.executable, "-m", "harness", "watch", str(run_dir)], cwd=str(tmp_path), env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        wait_for(lambda: bus.subscribers() == 1, timeout=30)
        turn_events(bus, 6)
        bus.finish("Finished: 6 turns.")
        wait_for(snapshot.exists, timeout=30)
        assert not (run_dir / SOCKET_NAME).exists()
        proc.terminate()  # SDL turns it into a quit event: the window closes as if the person closed it
        out, err = proc.communicate(timeout=20)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, err
    assert "Watching" in err and "The window is closed." in err
    from PIL import Image

    picture = Image.open(snapshot).convert("RGB")
    assert len(picture.getcolors(1 << 24)) > 20


def test_the_watch_command_says_why_it_cannot_attach(tmp_path, capsys):
    from harness.__main__ import main

    folder = tmp_path / "plain"
    folder.mkdir()
    assert main(["watch", str(folder)]) == 2
    assert "no live run" in capsys.readouterr().err
    bus, run_dir, trial, _ = open_bus(tmp_path)
    bus.finish()
    assert main(["watch", str(run_dir)]) == 2
    assert "harness view" in capsys.readouterr().err


# --------------------------------------------------------------------------- determinism


class Subscribers:
    """Three subscribers attached as soon as the bus opens: two read everything, one never reads."""

    def __init__(self, monkeypatch, n_reading: int = 2):
        self.clients: list[BusClient] = []
        self.kinds: list[list[str]] = [[] for _ in range(n_reading)]
        self.threads: list[threading.Thread] = []
        original = BusSink._listen
        subs = self

        def listen(bus, run_dir):
            original(bus, run_dir)
            for i in range(n_reading + 1):
                client = BusClient(run_dir / SOCKET_NAME)
                subs.clients.append(client)
                if i < n_reading:
                    thread = threading.Thread(target=subs._read, args=(client, subs.kinds[i]), daemon=True)
                    thread.start()
                    subs.threads.append(thread)
            wait_for(lambda: bus.subscribers() == n_reading + 1)

        monkeypatch.setattr(BusSink, "_listen", listen)

    @staticmethod
    def _read(client, kinds):
        while True:
            try:
                m = client.recv(timeout=30)
            except TimeoutError:
                return
            if m is None:
                return
            kinds.append(m[0].get("name") or m[0]["kind"])

    def join(self):
        for thread in self.threads:
            thread.join(10)
        for client in self.clients:
            client.close()


def test_a_fake_game_run_with_the_bus_and_three_subscribers_is_the_same_as_without(tmp_path, monkeypatch, capsys):
    from harness.__main__ import main
    from harness.core.runlog import read_trial
    from tests.test_loop import RIGHT, ScriptedModel
    from tests.test_runner import Game

    def cli_run(name, extra):
        cfg = tmp_path / f"{name}.toml"
        cfg.write_text(f'[run]\nrom_path = "unused.gba"\nruns_dir = "{tmp_path / name}"\nscenario = "c1_walk"\ntrials = 1\nbase_seed = 7\n')
        code = main(["run", str(cfg)] + extra, adapter_factory=lambda config: Game(5),
                    model_factory=lambda cfg: ScriptedModel([RIGHT]))
        return code, next(p for p in (tmp_path / name).iterdir() if p.is_dir())

    code_a, run_a = cli_run("plain", [])
    subs = Subscribers(monkeypatch)
    code_b, run_b = cli_run("served", ["--serve", "--watch-speed", "0"])
    subs.join()
    out, err = capsys.readouterr()
    assert code_a == code_b == 0 and "Live bus: watch with" in err
    a, b = read_trial(run_a / "trial_1"), read_trial(run_b / "trial_1")
    assert a.trial["end_reason"] == b.trial["end_reason"] == "passed"
    assert [r.reply_raw for r in a.records] == [r.reply_raw for r in b.records]
    assert [r.feedback for r in a.records] == [r.feedback for r in b.records]
    assert [r.executed for r in a.records] == [r.executed for r in b.records]
    for kinds in subs.kinds:
        assert kinds[0] == "welcome" and kinds[-1] == "end" and "trial_end" in kinds and kinds.count("turn_end") == len(b.records)
    info = json.loads((run_b / INFO_NAME).read_text())
    assert info["ended"] and not (run_b / SOCKET_NAME).exists()
    assert "--serve" in out.split("To continue:")[-1]  # the closing lines' continue command keeps it


@pytest.mark.rom
def test_a_real_game_trial_with_the_bus_and_three_subscribers_ends_byte_identical(tmp_path, rom_path, monkeypatch):
    from harness.core.config import parse_config
    from harness.core.loop import run_trial
    from harness.core.runlog import RunLog, read_trial
    from harness.emu.bridge import MgbaBridge
    from harness.emu.watched import WatchedBridge
    from harness.gen3.adapter import Gen3Adapter
    from tests.test_loop import ScriptedModel, reply
    from tests.test_watched_bridge import _comparable

    script = [
        reply([{"button": "UP", "count": 3}, {"button": "RIGHT", "count": 2}], note="stairs?"),
        reply([{"button": "A"}, {"button": "START"}, {"button": "B"}]),
        reply([{"button": "DOWN", "count": 4}, {"button": "LEFT", "count": 5}]),
        "not json at all",
        reply([{"button": "UP", "count": 12}]),
        reply([{"button": "RIGHT", "count": 2}, {"button": "A", "count": 3}]),
    ]

    def trial_with(bridge, name, observer=None):
        config = parse_config({"run": {"runs_dir": str(tmp_path / name), "checkpoint_interval": 50},
                               "help": {"preset": "baseline", "auto_advance_text": False}}, base_dir=tmp_path)
        adapter = Gen3Adapter(bridge)
        scenario = adapter.scenarios()["s1_leave_home"]
        trial = RunLog(config).trial(1, seed=21, idle_frames=37)
        result = run_trial(config, adapter, ScriptedModel(script), trial, replace(scenario, budget_turns=7),
                           seed=21, idle_frames=37, sleep=lambda s: None, observer=observer)
        return result, read_trial(trial.turns_path.parent), trial

    plain = MgbaBridge(rom_path)
    result_a, data_a, trial_a = trial_with(plain, "plain")

    subs = Subscribers(monkeypatch)
    bus = BusSink({"model": "scripted"}, speed=0, read_speed=25.0, say=lambda text: None)
    inner = MgbaBridge(rom_path)
    watched = WatchedBridge(inner, bus, 0, read_speed=25.0)

    def observer(name, data):
        bus.observer(name, data)
        if name == "text_box":
            watched.text_box(data)

    result_b, data_b, trial_b = trial_with(watched, "served", observer)
    bus.finish("done")
    subs.join()
    assert result_a.turns == result_b.turns == 7 and result_a.end_reason == result_b.end_reason
    assert plain.frame_count() == inner.frame_count()
    assert plain.state_bytes() == inner.state_bytes()  # the whole emulator state, byte for byte
    assert plain.frame().tobytes() == inner.frame().tobytes()
    assert [_comparable(r) for r in data_a.records] == [_comparable(r) for r in data_b.records]
    for turn in range(1, 8):
        assert trial_a.frame_path(turn).read_bytes() == trial_b.frame_path(turn).read_bytes()
    for kinds in subs.kinds:
        assert kinds.count("frame") > 10 and kinds.count("turn_end") == 7 and kinds[-1] == "end"


def test_watch_and_serve_together_feed_the_window_and_the_bus(tmp_path, monkeypatch, capsys):
    pytest.importorskip("pygame")
    from harness.core.runlog import read_trial
    from tests.test_live import watched_cli_run

    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    subs = Subscribers(monkeypatch, n_reading=1)
    from harness import __main__ as cli

    real_main = cli.main  # watched_cli_run imports main when called: give it --serve as well as --watch
    monkeypatch.setattr(cli, "main", lambda args, **kw: real_main(list(args) + ["--serve"], **kw))
    code, run_dir, snapshot = watched_cli_run(tmp_path, monkeypatch, watch=True, name="both")
    subs.join()
    err = capsys.readouterr().err
    assert code == 0 and "not watched" not in err and "without it" not in err and "Live bus" in err
    assert snapshot.exists()  # the window drew the end
    kinds = subs.kinds[0]
    records = read_trial(run_dir / "trial_1").records
    assert kinds[0] == "welcome" and kinds[-1] == "end" and kinds.count("turn_end") == len(records)
