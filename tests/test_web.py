"""The web viewer (WP8.32): the view model from recorded bus streams, the HTTP and SSE server on a random
port, controls that write the operator queue, a run that ends and one that starts later, and that a trial
with the viewer attached plays exactly as one without. No browser: the page itself is for a person."""
from __future__ import annotations

import base64
import io
import json
import math
import threading
import time
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image

from harness.core.interfaces import Hud, HudBadge, TeamMember
from harness.core.operator import read_commands
from harness.live.bus import INFO_NAME, SOCKET_NAME, BusClient, BusSink
from harness.web.server import UiServer, unserved_runs
from harness.web.view import BUBBLE_MIN_S, SECTIONS, ViewState, clean, first_sentence, milestone_title
from tests.test_loop import ScriptedModel, reply
from tests.test_runner import Game

HARNESS = Path(__file__).resolve().parent.parent / "harness"


def _png(color=(200, 40, 40)) -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", (16, 16), color + (255,)).save(out, format="PNG")
    return out.getvalue()


class HudGame(Game):
    """The corridor with a place panel, a team and pictures, like the FireRed adapter gives."""

    def _hud(self) -> Hud:
        return Hud(place=f"Corridor (tile {self.x})",
                   badges=(HudBadge("First Badge", self.x >= 2, "badge:0"), HudBadge("Second Badge", False, "badge:1")),
                   counters=(("money", f"¥{100 * self.x:,}"), ("party", "1 / 6")))

    def observe(self):
        team = (TeamMember("Walker", 5, 10 + self.x, 20, ("poison",) if self.x == 3 else (), False, "7"),)
        return replace(super().observe(), hud=self._hud(), team=team)

    def hud_now(self):
        return self._hud()

    def icon(self, key):
        return _png() if key in ("7", "badge:0", "badge:1") else None


def _record(tmp_path, monkeypatch, script, *, name="rec", help_toml="", extra=()):
    """A fake-game run with --serve, every bus message recorded by a subscriber attached as the bus opens."""
    from harness.__main__ import main

    got: list[tuple[dict, bytes]] = []
    threads: list[threading.Thread] = []
    original = BusSink._listen

    def listen(bus, run_dir):
        original(bus, run_dir)
        client = BusClient(run_dir / SOCKET_NAME)

        def read():
            while True:
                try:
                    m = client.recv(timeout=30)
                except TimeoutError:
                    return
                if m is None:
                    return
                got.append(m)

        t = threading.Thread(target=read, daemon=True)
        t.start()
        threads.append(t)
        deadline = time.monotonic() + 5
        while bus.subscribers() < 1 and time.monotonic() < deadline:
            time.sleep(0.005)

    monkeypatch.setattr(BusSink, "_listen", listen)
    cfg = tmp_path / f"{name}.toml"
    cfg.write_text(f'[run]\nrom_path = "unused.gba"\nruns_dir = "{tmp_path / name}"\nscenario = "c1_walk"\ntrials = 1\n'
                   f'base_seed = 7\n[model]\nname = "fake-model"\n{help_toml}')
    code = main(["run", str(cfg), "--serve", "--watch-speed", "0", *extra], adapter_factory=lambda c: HudGame(5),
                model_factory=lambda c: ScriptedModel(script))
    for t in threads:
        t.join(10)
    monkeypatch.setattr(BusSink, "_listen", original)
    assert code == 0
    run_dir = next(p for p in (tmp_path / name).iterdir() if p.is_dir())
    return got, run_dir


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


def feed(view: ViewState, messages, clock: Clock, step=0.01):
    for header, blob in messages:
        clock.t += step
        view.handle(header, blob)


# ------------------------------------------------------------------------- view model


def test_the_view_from_a_recorded_fake_run(tmp_path, monkeypatch, capsys):
    script = [{"text": reply([{"button": "RIGHT"}], reasoning="Walk on. The end is near."), "cost_usd": 0.0025}]
    messages, run_dir = _record(tmp_path, monkeypatch, script)
    kinds = [h["kind"] for h, _ in messages]
    assert kinds[0] == "welcome" and kinds[-1] == "end" and "replay_done" in kinds
    starts = [h["data"] for h, _ in messages if h.get("name") == "turn_start"]
    assert starts and all(s["hud"]["place"].startswith("Corridor") for s in starts)   # the loop sends the hud
    replies = [h["data"] for h, _ in messages if h.get("name") == "reply"]
    assert all(r["cost_usd"] == 0.0025 for r in replies)                                 # and the call's cost
    icons = {h["data"]["key"] for h, _ in messages if h.get("name") == "icon"}
    assert icons == {"7", "badge:0", "badge:1"}                                          # badge pictures go out as icons

    clock = Clock()
    view = ViewState(clock=clock, wall=lambda: 1_000_000.0)
    view.attached(run_dir, "2026-12-06T10:00:00+00:00", None)
    feed(view, messages, clock)
    v = view.view()
    assert set(v) == set(SECTIONS)
    json.dumps(v, allow_nan=False)
    turns = len(starts)
    assert v["top"]["model"] == "fake-model" and v["top"]["where"] == "local" and v["top"]["turn"] == turns
    assert math.isclose(v["top"]["cost_usd"], 0.0025 * len(replies)) and v["top"]["calls"] == len(replies)
    assert v["place"]["place"] == "Corridor (tile 5)"                                    # the hud after the last turn's presses
    assert v["place"]["badges"] == [{"name": "First Badge", "have": True, "icon": "badge:0"},
                                    {"name": "Second Badge", "have": False, "icon": "badge:1"}]
    assert v["place"]["counters"] == [{"label": "money", "text": "¥500"}, {"label": "party", "text": "1 / 6"}]
    assert v["party"]["team"][0]["name"] == "Walker" and v["party"]["team"][0]["icon"] == "7" and v["party"]["foe"] == []
    assert v["now"]["actions"] and v["now"]["reasoning"] == "Walk on. The end is near."
    assert v["now"]["bubble"] == {"text": "Walk on.", "kind": "reasoning", "turn": 1}      # no comments: the first sentence, held
    # WP8.44: the corridor's first badge is won on the way (its hud says so) and the milestone at the end: two cards
    assert [t["title"] for t in v["toast"]] == ["First Badge", "Reached End"]
    badge = v["toast"][0]
    assert badge["kind"] == "badge" and badge["icon"] == "badge:0" and badge["place"].startswith("Corridor")
    assert [(m["title"], m["kind"], m["earlier"]) for m in v["milestones"]] == [("First Badge", "badge", False),
                                                                             ("Reached End", "milestone", False)]
    assert v["milestones"][1]["turn"] == turns and v["comments"][-1]["text"] == "Walk on."
    assert v["end"]["head"] == "PASSED" and "window" not in v["end"]["text"]
    assert v["control"]["can_send"] is False                                              # the trial is over
    assert view.icon("badge:0") == _png()


def test_a_late_subscriber_raises_no_toast_for_old_milestones_and_shows_the_newest_bubble():
    clock = Clock()
    view = ViewState(clock=clock, wall=lambda: 0.0)
    view.attached(Path("/tmp/run"), None, None)
    for i in range(1, 4):
        view.handle({"kind": "event", "name": "reply", "data": {"turn": i, "comment": f"comment {i}", "reasoning": "r"}})
    view.handle({"kind": "event", "name": "turn_end", "data": {"turn": 3, "milestones_new": ["left_house"]}})
    assert view.view()["now"]["bubble"]["text"] == "comment 3" and view.view()["toast"] == []
    view.handle({"kind": "replay_done", "turn": 3})
    view.handle({"kind": "event", "name": "turn_end", "data": {"turn": 4, "milestones_new": ["starter_obtained"]}})
    assert [t["title"] for t in view.view()["toast"]] == ["Starter Obtained"]


def test_a_comment_stays_at_least_six_seconds_and_older_waiting_ones_are_skipped():
    clock = Clock()
    view = ViewState(clock=clock, wall=lambda: 0.0)
    view.handle({"kind": "replay_done"})

    def say(turn, text, at):
        clock.t = at
        view.handle({"kind": "event", "name": "reply", "data": {"turn": turn, "comment": text, "reasoning": "x"}})
        view.tick()

    say(1, "first", 100.0)
    say(2, "second", 101.0)
    say(3, "third", 102.0)
    assert view.view()["now"]["bubble"]["text"] == "first"
    clock.t = 100.0 + BUBBLE_MIN_S - 0.1
    view.tick()
    assert view.view()["now"]["bubble"]["text"] == "first"
    clock.t = 100.0 + BUBBLE_MIN_S
    view.tick()
    assert view.view()["now"]["bubble"]["text"] == "third"                                # "second" was never shown
    say(4, "", 120.0)
    assert view.view()["now"]["bubble"]["text"] == "third"                                # comments on: reasoning never replaces one


def test_hints_say_how_many_turns_they_have_left_and_tips_show_when_shown():
    view = ViewState(clock=Clock(), wall=lambda: 0.0)
    view.handle({"kind": "event", "name": "operator", "data": {"kind": "hint", "text": "Go north.", "turn": 5}})
    assert view.view()["goals"]["hint"] == {"text": "Go north.", "left": None, "queued": True}
    view.handle({"kind": "event", "name": "turn_start", "data": {
        "turn": 5, "hint": "Go north.", "hints": [{"turn": 5, "text": "Go north.", "nth": 1, "of": 7}],
        "tips": [{"id": 1, "text": "Mt. Moon goes east.", "on": True, "shown_now": True},
                 {"id": 2, "text": "Not here.", "on": True, "shown_now": False}],
        "knowledge": {"goals": ["Find Oak"], "entries": [], "pinned": ["Catch one"], "side_goals": ["Heal"]},
        "goals": ["Find Oak"], "side_goals": ["Heal"]}})
    g = view.view()["goals"]
    assert g["hint"] == {"text": "Go north.", "left": 6, "queued": False}
    assert g["tips"] == ["Mt. Moon goes east."] and g["pinned"] == ["Catch one"] and g["goals"] == ["Find Oak"]
    assert g["side_goals"] == ["Heal"]


def test_values_json_cannot_carry_are_cleaned():
    assert clean({"a": float("nan"), "b": [float("inf"), 1.5], "c": b"x", 3: (1, 2)}) == {"a": None, "b": [None, 1.5], "c": None, "3": [1, 2]}
    view = ViewState(clock=Clock(), wall=lambda: 0.0)
    view.handle({"kind": "event", "name": "reply", "data": {"turn": 1, "cost_usd": float("nan"), "latency_s": float("inf")}})
    json.dumps(view.view(), allow_nan=False)
    assert first_sentence("One. Two.") == "One." and first_sentence("no stop at all") == "no stop at all"
    assert milestone_title("boulder_badge") == "Boulder Badge" and milestone_title("entered:MAP_X") == "entered:MAP_X"


# ----------------------------------------------------------------------- the server


def _bus_run(tmp_path: Path, name: str, **kw) -> tuple[BusSink, Path, Path]:
    run_dir = tmp_path / "runs" / name
    trial = run_dir / "trial_1"
    (trial / "operator").mkdir(parents=True)
    bus = BusSink({"model": "m", "where": "hosted", "preset": "full", "scenario": "c1", "trials": 1, "stream": True},
                  speed=2.0, say=lambda text: None, **kw)
    bus.observer("trial_start", {"trial": 1, "scenario": "c1", "budget_turns": 50, "first_turn": 1, "milestones": [],
                                 "operator_dir": str(trial / "operator")})
    return bus, run_dir, trial


def _wait(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        time.sleep(0.01)


class Http:
    def __init__(self, ui: UiServer):
        self.ui = ui
        self.base = f"http://127.0.0.1:{ui.port}"

    def get(self, path, token=True, headers=None):
        url = self.base + path + ((("&" if "?" in path else "?") + "token=" + self.ui.token) if token else "")
        req = urllib.request.Request(url, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)

    def post(self, path, body, header=True, query=False):
        url = self.base + path + (f"?token={self.ui.token}" if query else "")
        headers = {"Content-Type": "application/json"}
        if header:
            headers["X-Token"] = self.ui.token
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def view(self):
        status, body, _ = self.get("/api/view")
        assert status == 200
        return json.loads(body)


@pytest.fixture
def ui_on(tmp_path):
    servers: list[UiServer] = []

    def start(path):
        ui = UiServer(path, poll_s=0.05, say=lambda text: None).start()
        servers.append(ui)
        return ui, Http(ui)

    yield start
    for ui in servers:
        ui.stop()


def _events(http: Http, until, timeout=5.0, after_view=None):
    """Read the SSE stream until ``until(events)`` holds; the events as (name, data). ``after_view`` is
    called once the first (whole) view has arrived."""
    req = urllib.request.Request(f"{http.base}/events?token={http.ui.token}")
    out: list[tuple[str, str]] = []
    with urllib.request.urlopen(req, timeout=timeout) as r:
        assert r.headers["Content-Type"].startswith("text/event-stream")
        name, data = None, []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            line = r.readline().decode().rstrip("\n")
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                data.append(line[6:])
            elif line == "" and name:
                out.append((name, "\n".join(data)))
                if name == "view" and after_view is not None:
                    after_view()
                    after_view = None
                name, data = None, []
                if until(out):
                    return out
    raise AssertionError(f"the stream did not get there: {[n for n, _ in out]}")


def test_the_token_and_the_host_are_checked(tmp_path, ui_on):
    bus, run_dir, trial = _bus_run(tmp_path, "run1")
    ui, http = ui_on(tmp_path / "runs")
    assert ui.url.startswith("http://127.0.0.1:") and f"token={ui.token}" in ui.url
    assert http.get("/api/view", token=False)[0] == 403
    assert http.get("/display?token=wrong", token=False)[0] == 403
    status, body, headers = http.get("/display")
    assert status == 200 and ui.token.encode() in body and "HttpOnly" in headers["Set-Cookie"]
    cookie = headers["Set-Cookie"].split(";")[0]
    assert http.get("/static/display.css", token=False, headers={"Cookie": cookie})[0] == 200   # assets with the cookie
    assert http.get("/static/fonts/PressStart2P-OFL.txt")[0] == 200
    assert http.get("/static/../server.py")[0] == 404
    assert http.get("/api/view", headers={"Host": "evil.example:80"})[0] == 403                # DNS rebinding
    assert http.post("/api/pause", {}, header=False, query=True)[0] == 403                     # a POST needs the header
    bus.close()


def test_a_frame_goes_round_trip_through_png_and_sse(tmp_path, ui_on):
    bus, run_dir, trial = _bus_run(tmp_path, "run1")
    ui, http = ui_on(tmp_path / "runs")
    _wait(lambda: http.view()["link"]["state"] == "attached")
    rgb = bytes((x * 7 + y * 3) % 256 for y in range(160) for x in range(240) for _ in range(3))
    bus.send_frame(240, 160, rgb)
    _wait(lambda: http.get("/api/frame.png")[0] == 200)
    status, png, headers = http.get("/api/frame.png")
    assert headers["Content-Type"] == "image/png"
    assert Image.open(io.BytesIO(png)).convert("RGB").tobytes() == rgb
    events = _events(http, lambda ev: any(n == "frame" for n, _ in ev))
    assert events[0][0] == "view" and json.loads(events[0][1])["link"]["state"] == "attached"
    frame = next(d for n, d in events if n == "frame")
    assert Image.open(io.BytesIO(base64.b64decode(frame))).convert("RGB").tobytes() == rgb
    # a patch follows a change, carrying only the sections that changed
    events = _events(http, lambda ev: any(n == "patch" and "place" in json.loads(d) for n, d in ev),
                     after_view=lambda: bus.observer("turn_start", {"turn": 1, "location": "Lab",
                                                                    "hud": {"place": "Lab", "badges": [], "counters": []}}))
    patch = json.loads(next(d for n, d in events if n == "patch" and "place" in json.loads(d)))
    assert patch["place"]["place"] == "Lab" and "story" not in patch
    bus.close()


def test_controls_write_the_operator_queue(tmp_path, ui_on):
    bus, run_dir, trial = _bus_run(tmp_path, "run1")
    ui, http = ui_on(tmp_path / "runs")
    _wait(lambda: http.view()["control"]["can_send"])
    op = trial / "operator"
    assert http.post("/api/hint", {"text": "Go  north\nnow.", "turns": 7})[0] == 200
    assert http.post("/api/hint", {"text": "x", "turns": 0})[0] == 400
    assert http.post("/api/pause", {})[0] == 200
    assert http.view()["control"]["paused"] is True
    assert http.post("/api/resume", {})[0] == 200
    assert http.post("/api/goals", {"goals": ["Find Oak", " ", "Get a starter"]})[0] == 200
    assert http.post("/api/pinned", {"goals": [f"g{i}" for i in range(7)]})[0] == 200
    assert http.post("/api/goals", {"goals": "not a list"})[0] == 400
    assert http.post("/api/press", {"button": "UP"})[0] == 400                                 # not playing yet
    assert http.post("/api/control", {"mode": "play"})[0] == 200
    assert http.view()["control"]["playing"] is True
    assert http.post("/api/press", {"button": "up"})[0] == 200
    assert http.post("/api/press", {"button": "L"})[0] == 400
    assert http.post("/api/control", {"mode": "release"})[0] == 200
    assert http.post("/api/nothing", {})[0] == 404
    got = [(c.kind, c.text) for c in read_commands(op)]
    assert got == [("hint", "Go north now.\nturns: 7"), ("pause", ""), ("resume", ""),
                   ("goals", "Find Oak\nGet a starter"), ("pinned", "g0\ng1\ng2\ng3\ng4"),
                   ("pause", ""), ("press", "UP"), ("release", ""), ("resume", "")]
    # the speed is the bus's own message, not the queue's
    assert http.post("/api/speed", {"speed": 4})[0] == 200
    _wait(lambda: bus.desired_speed() == 4.0)
    assert http.post("/api/speed", {"speed": -1})[0] == 400
    _wait(lambda: http.view()["top"]["speed"] == 4.0)
    bus.close()


def test_the_server_outlives_a_run_and_attaches_to_the_next(tmp_path, ui_on):
    (tmp_path / "runs").mkdir()
    ui, http = ui_on(tmp_path / "runs")
    _wait(lambda: http.view()["link"]["state"] == "waiting")
    assert "no live run" in http.view()["link"]["message"]
    bus, run_dir, trial = _bus_run(tmp_path, "run1")
    _wait(lambda: http.view()["link"]["state"] == "attached")
    bus.observer("turn_start", {"turn": 1, "location": "A"})
    bus.observer("trial_end", {"end_reason": "budget", "turns": 1, "last_turn": 1, "saved_turn": 1})
    bus.finish("the report")
    _wait(lambda: http.view()["link"]["state"] == "ended")
    v = http.view()
    assert v["end"]["head"] == "BUDGET REACHED" and v["top"]["turn"] == 1 and v["control"]["can_send"] is False
    assert http.post("/api/pause", {})[0] == 409                                               # no trial to send it to
    time.sleep(0.3)
    assert http.view()["link"]["state"] == "ended"                                             # it does not attach to the ended run again
    bus2, run2, trial2 = _bus_run(tmp_path, "run2")
    _wait(lambda: http.view()["link"].get("run") == "run2")
    v = http.view()
    assert v["link"]["state"] == "attached" and v["end"] is None and v["top"]["where"] == "hosted"
    bus2.close()
    _wait(lambda: http.view()["link"]["state"] in ("ended", "gone"))


def test_a_run_without_a_bus_is_named(tmp_path):
    run = tmp_path / "runs" / "watched_only"
    (run / "trial_1").mkdir(parents=True)
    (run / "trial_1" / "turns.jsonl").write_text("{}\n")
    assert unserved_runs(tmp_path / "runs") == [run]
    ui = UiServer(tmp_path / "runs", poll_s=0.05, say=lambda text: None)
    ui._waiting("no live run in runs")
    assert "without --serve" in ui.view.view()["link"]["message"]
    ui.httpd.server_close()


def test_the_ui_command_refuses_a_bad_port(capsys):
    from harness.__main__ import main

    assert main(["ui", "x", "--port", "70000"]) == 2


def test_the_web_viewer_knows_no_game_no_emulator_and_no_window():
    from tests.test_boundary import _is, _violations

    assert not _violations("web", lambda n: _is(n, "harness.gen3") or _is(n, "harness.emu") or _is(n, "mgba") or _is(n, "pygame")
                           or n in ("harness.live.render", "harness.live.window", "harness.live.viewer"))


def test_the_fonts_are_bundled_with_their_licences():
    fonts = HARNESS / "web" / "static" / "fonts"
    for font, licence in (("PressStart2P-Regular.ttf", "PressStart2P-OFL.txt"), ("VT323-Regular.ttf", "VT323-OFL.txt"),
                          ("PixelifySans.ttf", "PixelifySans-OFL.txt")):
        assert (fonts / font).stat().st_size > 10_000
        assert "SIL Open Font License" in (fonts / licence).read_text()
    css = (HARNESS / "web" / "static" / "display.css").read_text()
    html = (HARNESS / "web" / "static" / "display.html").read_text()
    assert "http" not in css.replace("https://", "") and "googleapis" not in html and "cdn" not in html   # works offline


# ---------------------------------------------------------------------- determinism


def hold_until_watched(monkeypatch):
    """Hold the trial at its start until a viewer has attached (once ``live.json`` names the bus), so the
    viewer sees every turn live."""
    original = BusSink._write_info

    def write_info(bus, ended=None):
        original(bus, ended)
        if ended is None:
            _wait(lambda: bus.subscribers() >= 1)

    monkeypatch.setattr(BusSink, "_write_info", write_info)


def test_a_fake_game_run_with_the_viewer_attached_is_the_same_as_without(tmp_path, monkeypatch, capsys):
    from harness.__main__ import main
    from harness.core.runlog import read_trial

    def cli_run(name, extra):
        cfg = tmp_path / f"{name}.toml"
        cfg.write_text(f'[run]\nrom_path = "unused.gba"\nruns_dir = "{tmp_path / name}"\nscenario = "c1_walk"\ntrials = 1\nbase_seed = 7\n')
        code = main(["run", str(cfg)] + extra, adapter_factory=lambda config: HudGame(5),
                    model_factory=lambda cfg: ScriptedModel([reply([{"button": "RIGHT"}])]))
        return code, next(p for p in (tmp_path / name).iterdir() if p.is_dir())

    code_a, run_a = cli_run("plain", [])
    (tmp_path / "served").mkdir()
    ui = UiServer(tmp_path / "served", poll_s=0.01, say=lambda text: None).start()
    http = Http(ui)
    hold_until_watched(monkeypatch)
    try:
        code_b, run_b = cli_run("served", ["--serve", "--watch-speed", "0"])
        _wait(lambda: http.view()["link"]["state"] == "ended")
        v = http.view()
    finally:
        ui.stop()
    a, b = read_trial(run_a / "trial_1"), read_trial(run_b / "trial_1")
    assert code_a == code_b == 0 and a.trial["end_reason"] == b.trial["end_reason"] == "passed"
    assert [(r.reply_raw, r.feedback, r.executed, r.prompt, r.extra["hud"]) for r in a.records] == \
           [(r.reply_raw, r.feedback, r.executed, r.prompt, r.extra["hud"]) for r in b.records]
    assert all("Corridor" not in json.dumps(r.prompt) for r in a.records)                    # the hud is never in the prompt
    assert v["top"]["turn"] == len(b.records) and v["end"]["head"] == "PASSED"
    assert json.loads((run_b / INFO_NAME).read_text())["ended"]


@pytest.mark.rom
def test_a_real_game_trial_with_the_viewer_attached_is_byte_identical_and_shows_the_place(tmp_path, rom_path, monkeypatch):
    from harness.core.config import parse_config
    from harness.core.loop import run_trial
    from harness.core.runlog import RunLog, read_trial
    from harness.emu.bridge import MgbaBridge
    from harness.emu.watched import WatchedBridge
    from harness.gen3.adapter import Gen3Adapter
    from tests.test_watched_bridge import _comparable

    script = [reply([{"button": "UP", "count": 3}, {"button": "RIGHT", "count": 2}]),
              reply([{"button": "A"}, {"button": "START"}, {"button": "B"}]),
              reply([{"button": "DOWN", "count": 4}, {"button": "LEFT", "count": 5}])]

    def trial_with(bridge, name, observer=None):
        config = parse_config({"run": {"runs_dir": str(tmp_path / name), "checkpoint_interval": 50},
                               "help": {"preset": "baseline", "auto_advance_text": False}}, base_dir=tmp_path)
        adapter = Gen3Adapter(bridge)
        scenario = adapter.scenarios()["s3_first_battle"]
        trial = RunLog(config).trial(1, seed=21, idle_frames=37)
        result = run_trial(config, adapter, ScriptedModel(script), trial, replace(scenario, budget_turns=3),
                           seed=21, idle_frames=37, sleep=lambda s: None, observer=observer)
        return result, read_trial(trial.turns_path.parent), trial

    plain = MgbaBridge(rom_path)
    result_a, data_a, trial_a = trial_with(plain, "plain")

    (tmp_path / "served").mkdir()
    ui = UiServer(tmp_path / "served", poll_s=0.01, say=lambda text: None).start()
    http = Http(ui)
    hold_until_watched(monkeypatch)
    bus = BusSink({"model": "scripted"}, speed=0, read_speed=25.0, say=lambda text: None)
    inner = MgbaBridge(rom_path)
    watched = WatchedBridge(inner, bus, 0, read_speed=25.0)

    def observer(name, data):
        bus.observer(name, data)
        if name == "text_box":
            watched.text_box(data)

    try:
        result_b, data_b, trial_b = trial_with(watched, "served", observer)
        bus.finish("done")
        _wait(lambda: http.view()["link"]["state"] == "ended")
        v = http.view()
        _, png, _ = http.get("/api/frame.png")
        badge = http.get("/icon/badge:0")
    finally:
        ui.stop()
    assert result_a.turns == result_b.turns == 3
    assert plain.state_bytes() == inner.state_bytes() and plain.frame().tobytes() == inner.frame().tobytes()
    assert [_comparable(r) for r in data_a.records] == [_comparable(r) for r in data_b.records]
    hud = data_b.records[-1].extra["hud"]
    assert hud["place"].startswith("Pallet Town") and len(hud["badges"]) == 8 and not any(b["have"] for b in hud["badges"])
    assert [c["label"] for c in hud["counters"]][:3] == ["money", "badges", "party"]
    assert v["place"]["place"] == hud["place"] or v["place"]["place"].startswith("Pallet Town")
    assert [b["icon"] for b in v["place"]["badges"]] == [f"badge:{i}" for i in range(8)]
    assert v["party"]["team"][0]["name"] == "Charmander" and v["party"]["team"][0]["icon"]
    assert badge[0] == 200 and Image.open(io.BytesIO(badge[1])).size == (16, 16)
    assert Image.open(io.BytesIO(png)).convert("RGB").tobytes() == inner.frame().convert("RGB").tobytes()


@pytest.mark.rom
def test_the_fire_red_place_panel_and_the_badge_pictures_from_the_rom(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    from harness.gen3.icons import badge_indices, lz77_decompress

    bridge = MgbaBridge(rom_path)
    adapter = Gen3Adapter(bridge)
    adapter.start(adapter.scenarios()["s5_first_badge"], 0)
    hud = adapter.observe().hud
    assert hud.place == "Viridian City" and [b.name for b in hud.badges][:2] == ["Boulder Badge", "Cascade Badge"]
    assert not any(b.have for b in hud.badges) and [b.icon_key for b in hud.badges] == [f"badge:{i}" for i in range(8)]
    counters = dict(hud.counters)
    assert counters["money"] == "¥3,080" and counters["badges"] == "0 / 8" and counters["party"] == "1 / 6"
    assert counters["Pokédex"].endswith("seen") and "game clock" in counters
    assert adapter.hud_now() == hud                                                        # nothing has moved
    png = adapter.icon("badge:0")
    image = Image.open(io.BytesIO(png))
    assert image.size == (16, 16) and image.mode == "RGBA"
    assert sum(1 for p in image.convert("RGBA").tobytes()[3::4] if p) > 100                                  # a picture, not an empty square
    assert adapter.icon("badge:8") is None and adapter.icon("badge:x") is None
    ref = Path(__file__).resolve().parent.parent / "vendor/pret/pokefirered/graphics/trainer_card/badges.png"
    if ref.exists():  # the ROM's tiles, decoded, are pret's picture index for index
        profile = adapter.profile
        sheet = lz77_decompress(bridge.read_range(profile.symbol("sKantoTrainerCardBadges_Gfx"),
                                                  profile.symbol_size("sKantoTrainerCardBadges_Gfx")))
        px = Image.open(ref).load()
        for i in range(8):
            rows = badge_indices(sheet, i)
            assert all(rows[y][x] == px[16 * i + x, y] for y in range(16) for x in range(16))


def test_lz77_decompression():
    from harness.gen3.icons import lz77_decompress

    # 'ab' literal, then copy 4 bytes from 2 back: "ababab"
    data = bytes([0x10, 6, 0, 0, 0b00100000, ord("a"), ord("b"), 0x10, 0x01])
    assert lz77_decompress(data) == b"ababab"
    with pytest.raises(ValueError):
        lz77_decompress(b"\x11\x00\x00\x00")
    with pytest.raises(ValueError):
        lz77_decompress(bytes([0x10, 6, 0, 0, 0b10000000, 0x10, 0x05]))   # a copy from before the start


def test_an_operator_folder_named_relative_to_the_run_is_found_from_here():
    view = ViewState(clock=Clock(), wall=lambda: 0.0)
    view.attached(Path("/somewhere/runs/r1"), None, Path("/somewhere"))
    view.handle({"kind": "event", "name": "trial_start", "data": {"trial": 1, "operator_dir": "runs/r1/trial_1/operator"}})
    assert view.operator_dir == "/somewhere/runs/r1/trial_1/operator"


def test_every_element_the_page_script_uses_is_in_the_page():
    import re

    static = HARNESS / "web" / "static"
    js, html = (static / "display.js").read_text(), (static / "display.html").read_text()
    ids = set(re.findall(r'"#([A-Za-z]+)"', js))
    missing = sorted(i for i in ids if f'id="{i}"' not in html)
    assert ids and not missing, missing
    assert "{{TOKEN}}" in html and 'href="/static/display.css"' in html and 'src="/static/display.js"' in html
    assert ".textContent" in js and "innerHTML" not in js                                   # text from the run is never parsed as HTML
