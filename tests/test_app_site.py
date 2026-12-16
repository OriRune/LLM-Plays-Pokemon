"""WP8.63: the start page's server side: lists of models, the key, the steps in order, Play. Only stand-ins on free
ports of 127.0.0.1; everything is kept in temp folders."""
from __future__ import annotations

import json
import os
import stat
import time
from pathlib import Path

import pytest

from harness.app import finder
from harness.app.serve import make_server, serve
from harness.app.site import AppError, AppSite
from harness.web.models import KEY_ENV
from tests.fake_models import FakeModels
from tests.test_web import Http, _wait


class Page(Http):
    def json(self, path):
        status, body, _ = self.get(path)
        assert status == 200
        return json.loads(body)

    def post(self, path, body, header=True):
        return super().post("/api/" + path, body, header)


HARNESS = Path(__file__).resolve().parent.parent / "harness"
KEY = "sk-or-test-0123456789"
ENV = {k: v for k, v in os.environ.items() if k != KEY_ENV}


def nothing(url, headers):
    raise AssertionError(f"asked {url}")


def site(tmp_path, **kw):
    kw = {"places": (), "openrouter": "http://127.0.0.1:9/api/v1", "fetch": nothing, "roots": [tmp_path], "environ": ENV,
          "say": lambda text: None, **kw}
    return AppSite(tmp_path / "data", **kw)


# --------------------------------------------------------------------------------------------- the model lists


def test_the_lists_are_only_read_and_sorted_out():
    with FakeModels("ollama", [{"name": "gemma4:latest"}, {"name": "big:cloud", "cloud": True, "vision": False},
                               {"name": "nomic-embed-text", "chat": False}]) as ol, \
            FakeModels("lmstudio", [{"name": "qwen"}, {"name": "bge", "chat": False}]) as lm, \
            FakeModels("llamacpp", [{"name": "strange"}, {"name": "older", "caps": False},
                                    {"name": "words", "vision": False}]) as lc:
        found = finder.look(((lm.port, "LM Studio"), (1, "llama.cpp"), (lc.port, "llama.cpp"), (ol.port, "Ollama")))
        # llama.cpp: "multimodal" among its capabilities says yes; an older list, or none, says nothing
        assert [(f.name, f.program, f.pictures, f.cloud) for f in found] == [
            ("qwen", "LM Studio", True, False), ("strange", "llama.cpp", True, False), ("older", "llama.cpp", None, False),
            ("words", "llama.cpp", None, False), ("gemma4", "Ollama", True, False), ("big:cloud", "Ollama", False, True)]
        assert {m for fake in (ol, lm, lc) for m, _, _ in fake.requests} == {"GET"}


def test_the_usual_places():
    assert [p for p, _ in finder.USUAL] == [1234, 8080, 8081, 11434]


@pytest.mark.parametrize("typed, root", [
    ("127.0.0.1:5000", "http://127.0.0.1:5000"), (" http://localhost:5000/v1/ ", "http://localhost:5000"),
    ("LOCALHOST:5000/v1/chat/completions", "http://localhost:5000"),
])
def test_an_address_of_this_computer(typed, root):
    assert finder.address(typed) == root


@pytest.mark.parametrize("typed, said", [
    ("192.168.1.20:5000", "this computer"), ("example.com:5000", "this computer"), ("http://127.0.0.1.example.com:5000", "this computer"),
    ("http://127.0.0.1@example.com:5000", "this computer"), ("http://me:pw@127.0.0.1:5000", "this computer"),
    ("0.0.0.0:5000", "this computer"), ("127.0.0.2:5000", "this computer"), ("http://[::1]:5000", "this computer"),
    ("file:///etc/passwd", "this computer"), ("https://localhost:5000", "http://"), ("localhost", "number"), ("localhost:99999", "not an address"),
    ("", "Type"), (None, "Type"), ("localhost:0", "number"),
])
def test_any_other_address_is_refused_with_the_reason(typed, said):
    with pytest.raises(finder.AddressError) as err:
        finder.address(typed)
    assert said in str(err.value)


def test_a_program_that_is_not_listed_is_found_by_its_address_and_remembered(tmp_path):
    app = site(tmp_path)
    with FakeModels("llamacpp", [{"name": "strange"}]) as plain, FakeModels("ollama", [{"name": "gemma4:12b"}]) as ol:
        found = app.post("ai/address", {"address": f"localhost:{plain.port}"})["found"]
        assert [(f["name"], f["program"]) for f in found] == [("strange", "llama.cpp")]
        found = app.post("ai/address", {"address": f"127.0.0.1:{ol.port}/v1"})["found"]
        assert {(f["name"], f["program"]) for f in found} == {("strange", "llama.cpp"), ("gemma4:12b", "Ollama")}
        assert {r[0] for r in plain.requests + ol.requests} == {"GET"}
        assert len(site(tmp_path).post("ai/look", {})["found"]) == 2  # still known the next time
    with pytest.raises(AppError) as err:
        app.post("ai/address", {"address": f"127.0.0.1:{plain.port}"})
    assert err.value.title == "We found no model there"
    with pytest.raises(AppError) as err:
        app.post("ai/address", {"address": "http://example.com:5000"})
    assert "this computer" in err.value.text
    assert app.post("ai/look", {})["found"] == []
    app._keep(others=["http://example.com:80", f"http://127.0.0.1:{plain.port}"])  # a changed file opens no way out
    assert app._others() == [f"http://127.0.0.1:{plain.port}"]


def test_a_local_program_cannot_send_us_elsewhere():
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    class Away(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{target.port}{self.path}")
            self.end_headers()

        def log_message(self, *a):
            pass

    with FakeModels("llamacpp", [{"name": "strange"}]) as target:
        server = HTTPServer(("127.0.0.1", 0), Away)
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            assert finder.look_at(server.server_address[1], finder.OTHER) == [] and target.requests == []
        finally:
            server.shutdown()
            server.server_close()


def test_more_room_makes_a_second_entry_with_a_larger_context():
    with FakeModels("ollama", [{"name": "gemma4:12b", "room": 4096}]) as fake:
        made = finder.more_room(f"{fake.root}/v1", "gemma4:12b")
        posts = [(path, body) for method, path, body in fake.requests if method == "POST"]
        assert len(posts) == 1 and posts[0][0] == "/api/create"
        assert posts[0][1]["from"] == "gemma4:12b" and posts[0][1]["parameters"] == {"num_ctx": 32768}
        assert posts[0][1]["model"] == made != "gemma4:12b"
        with pytest.raises(finder.RoomError) as err:
            finder.more_room(f"{fake.root}/v1", "nope")
        assert "HTTP" not in str(err.value) and "num_ctx" not in str(err.value)


# --------------------------------------------------------------------------------------------- the key


def test_the_key_is_kept_for_its_owner_and_never_shown(tmp_path):
    with FakeModels("openrouter", [{"name": "anthropic/claude-haiku-5.5", "title": "Claude Haiku 5.5"}, {"name": "a/small", "room": 8192},
                                   {"name": "a/free", "prompt": "0", "completion": "0"}, {"name": "a/odd", "prompt": "-1"}], key=KEY) as fake:
        from harness.web.models import http_json

        s = site(tmp_path, openrouter=f"{fake.root}/api/v1", fetch=http_json)
        for bad in ("", "short", "two words that are long enough", "sk-or-wrong-000000000", "é" * 30):
            with pytest.raises(AppError) as err:
                s.post("key/save", {"key": bad})
            assert not bad or bad not in json.dumps(err.value.public())
        assert s.keys.read() is None
        assert s.post("key/save", {"key": f"  {KEY}\n"}) == {"ok": True, "credit": 4.0}
        assert stat.S_IMODE(s.keys.path.stat().st_mode) == 0o600 and stat.S_IMODE(s.data.stat().st_mode) == 0o700
        assert s.launcher.environ[KEY_ENV] == KEY and KEY_ENV not in s.base_environ
        models = s.post("online/models", {})["models"]
        assert [m["id"] for m in models] == ["anthropic/claude-haiku-5.5", "a/free"]  # no small room, no unknown price
        assert models[0]["pick"] == 0 and models[0]["per_100"] == pytest.approx(0.06) and models[1]["per_100"] == 0
        asked = len(fake.requests)
        s.post("online/models", {})
        assert len(fake.requests) == asked  # once a day
        assert KEY not in json.dumps(s.state()) and s.state()["key"] is True
        assert [p for p in s.data.rglob("*") if p.is_file() and KEY.encode() in p.read_bytes()] == [s.keys.path]
        s.post("key/forget", {})
        assert s.keys.read() is None and KEY_ENV not in s.launcher.environ and s.state()["credit"] is None


def test_a_key_of_the_environment_is_not_taken_as_the_persons(tmp_path):
    s = site(tmp_path, environ={**ENV, KEY_ENV: "sk-or-someone-elses-key"})
    assert s.state()["key"] is False
    with pytest.raises(AppError):
        s.try_out({"way": "online", "id": "x"})


# --------------------------------------------------------------------------------------------- the steps


def test_nothing_is_open_before_the_game_file(tmp_path):
    s = site(tmp_path)
    state = s.state()
    assert state["game"] is None and state["points"] == {"state": "none"} and state["ai"] is None
    assert state["chosen"] == {"level": "full", "start": "beginning", "monologue": "high", "limit": 1.0}
    assert [lv["key"] for lv in state["levels"]] == ["own", "some", "full"]
    for what, body in (("points/make", {}), ("ai/try", {"way": "here", "id": "x"}), ("play", {}), ("ai/more-room", {})):
        with pytest.raises(AppError) as err:
            s.post(what, body)
        assert err.value.title
    with pytest.raises(KeyError):
        s.post("nothing", {})
    (tmp_path / "x.gba").write_bytes(b"no")
    assert s.post("game/check", {"path": str(tmp_path / "x.gba")})["game"]["ok"] is False
    assert s.state()["game"] is None and s.points is None  # a wrong file is not remembered


def test_how_much_it_talks_is_kept_and_an_older_choice_is_read(tmp_path):
    """state.json kept ``character`` (a bool) before Dec 15, 2026: on is High, off is Off; ``monologue`` wins."""
    from harness.app.site import _monologue_of

    for kept, shown in (({"character": False}, "off"), ({"character": True}, "high"), ({}, "high"),
                        ({"character": True, "monologue": "always"}, "always"), ({"monologue": "loud"}, "high")):
        (tmp_path / "data").mkdir(exist_ok=True)
        (tmp_path / "data" / "state.json").write_text(json.dumps(kept))
        assert site(tmp_path).state()["chosen"]["monologue"] == shown, kept
    assert [_monologue_of(b) for b in ({}, {"character": True}, {"character": False}, {"monologue": "low"},
                                       {"monologue": "off"}, {"monologue": "moments"}, {"character": "yes"})] == \
        ["high", "high", "off", "low", "off", None, None]


def test_the_page_and_its_token(tmp_path):
    ui = make_server(tmp_path / "data", places=(), fetch=nothing, roots=[tmp_path], environ=ENV, say=lambda text: None)
    ui.start()
    try:
        http = Page(ui)
        status, page, _ = http.get("/start")
        assert status == 200 and b"start.js" in page
        assert http.get("/static/start.js")[0] == 200 and http.get("/static/start.css")[0] == 200
        status, about, _ = http.get("/static/help.html")
        assert status == 200 and b"help.js" in about and http.get("/static/help.js")[0] == 200
        state = http.json("/api/app/state")
        assert len(state["steps"]) == 8 and state["tested"] and all(g["more"] for g in state["gets"])
        assert http.json("/api/app/state")["ok"]
        assert http.get("/api/app/state", token=False)[0] == 403
        assert http.get("/api/app/nope")[0] == 404
        assert http.post("app/game/check", {"path": "/nope.gba"}, header=False)[0] == 403
        status, body = http.post("app/ai/try", {"way": "here", "id": "x"})
        assert status == 409 and body["title"] == "First choose your game file"
        status, body = http.post("app/game/browse", {"folder": "/etc"})
        assert status == 403 and body["ok"] is False
        ui.app.look = lambda: 1 / 0
        status, body = http.post("app/ai/look", {})
        assert status == 500 and "division" not in json.dumps(body)
    finally:
        ui.app.close()
        ui.stop()


def test_the_watch_page_knows_who_serves_it(tmp_path):
    """The app's watch page is the viewer's own page with one mark on it; what is new in it is hidden without the mark."""
    import re

    from harness.web.server import UiServer

    def page(ui, at="/display"):
        ui.start()
        try:
            status, body, _ = Page(ui).get(at)
            assert status == 200
            return body.decode().replace(ui.token, "TOKEN")
        finally:
            if ui.app is not None:
                ui.app.close()
            ui.stop()

    ours = page(make_server(tmp_path / "data", places=(), fetch=nothing, roots=[tmp_path], environ=ENV, say=lambda text: None))
    usual = page(UiServer(tmp_path))
    mark = '<meta name="llmplays-app" content="%s">'
    assert mark % "1" in ours and mark % "" in usual and ours.replace(mark % "1", mark % "") == usual
    for part in ("myGames", "quitBtn", "nogameLinks", "endLink"):
        assert re.search(rf'id="{part}"[^>]*hidden', usual), part
    assert re.search(r'data-act="experts" hidden', usual)
    js = (HARNESS / "web" / "static" / "display.js").read_text()
    assert '"llmplays-app"' in js and "&& !OBS" in js   # a stream layout keeps its look
    plain = " ".join(re.findall(r'W\([^()]*?"[^"]*", "([^"]*)"\)', js)).lower()
    assert len(plain) > 400
    for word in ("run", "model", "checkpoint", "prompt", "trial", "budget", "config", "viewer", "[story]"):
        assert not re.search(rf"(?<!\w){re.escape(word)}(?!\w)", plain), word


def test_the_usual_viewer_has_no_start_page(tmp_path):
    from harness.web.server import UiServer

    ui = UiServer(tmp_path)
    ui.start()
    try:
        http = Page(ui)
        assert http.get("/start")[0] == 404 and http.get("/api/app/state")[0] == 404
        assert http.post("app/play", {})[0] in (400, 404)
    finally:
        ui.stop()


def test_the_command_opens_the_browser_unless_told_not_to(tmp_path, monkeypatch):
    def stop(seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr("harness.app.serve.time.sleep", stop)
    opened, said = [], []
    assert serve(tmp_path / "a", opener=lambda url: opened.append(url) or True, out=said.append, say=said.append) == 0
    assert len(opened) == 1 and "/start?token=" in opened[0]
    assert serve(tmp_path / "b", browser=False, opener=lambda url: 1 / 0, out=said.append, say=said.append) == 0
    from harness.__main__ import main

    assert main(["app", "--data", str(tmp_path / "c"), "--no-browser"]) == 0
    assert (tmp_path / "c" / "runs").is_dir()


def test_no_jargon_on_the_page():
    """What the page can show: its texts, the levels' and the failures' words."""
    import ast
    import re

    from harness.app import finder, gamefile, games, keys, levels, practice
    from harness.app import site as site_module

    static = Path(__file__).resolve().parents[1] / "harness" / "web" / "static"
    shown = re.findall(r'"((?:[^"\\]|\\.)*)"|`([^`]*)`', (static / "start.js").read_text(encoding="utf-8"))
    texts = [a or b for a, b in shown if " " in (a or b) and re.match(r"[A-Z]", a or b)]
    assert len(texts) > 60
    about = re.findall(r'"((?:[^"\\]|\\.)*)"|`([^`]*)`', (static / "help.js").read_text(encoding="utf-8"))
    texts += [a or b for a, b in about if " " in (a or b) and re.match(r"[A-Z]", a or b)]
    texts.append(re.sub(r"<[^>]+>", " ", (static / "help.html").read_text(encoding="utf-8")))  # the page "About the help"
    for module in (levels, practice, gamefile, games, finder, site_module, keys):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        about = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}  # docstrings
        texts += [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                  and id(n) not in about and re.match(r"[A-Z][^ ]* ", n.value)]
    for text in texts:
        assert not re.search(r"\b(harness|config|preset|tokens?|ROM|SHA|JSON|HTTP|endpoint|num_ctx|context window|toml|"
                             r"milestones?|emulator core|API|localhost)\b", text), text


# --------------------------------------------------------------------------------------------- a whole game


@pytest.mark.rom
def test_from_the_game_file_to_a_game_that_is_going_on(tmp_path, rom_path):
    """The whole way, with the real game and a stand-in for Ollama: the file, an AI with too little room, more room,
    Play, the display, save and stop."""
    before = os.stat(rom_path)
    said = []
    with FakeModels("ollama", [{"name": "gemma4:12b", "room": 4096, "thinks": "reasoning_effort"}]) as fake:
        ui = make_server(tmp_path / "data", places=((fake.port, "Ollama"),), fetch=nothing, roots=[tmp_path], environ=ENV,
                         say=said.append)
        ui.start()
        try:
            http = Page(ui)

            def state():
                return http.json("/api/app/state")

            assert http.post("app/game/check", {"path": str(rom_path)})[1]["game"]["ok"]
            _wait(lambda: state()["points"]["state"] == "ready", 90)
            found = http.post("app/ai/look", {})[1]["found"]
            assert [f["name"] for f in found] == ["gemma4:12b"]
            assert http.post("app/ai/try", {"way": "here", "id": found[0]["id"]})[0] == 200
            assert http.post("app/ai/try", {"way": "here", "id": found[0]["id"]})[0] == 409
            _wait(lambda: state()["practice"] is None, 60)
            assert state()["ai"]["result"]["problems"][0]["kind"] == "room" and state()["ai"]["result"]["more_room"]
            assert http.post("app/play", {})[0] == 409  # it cannot play yet
            assert http.post("app/ai/more-room", {})[0] == 200
            _wait(lambda: state()["practice"] is None, 90)
            assert state()["ai"]["result"]["ok"], state()["ai"]
            assert http.post("app/play", {"level": "nonsense"})[0] == 400
            assert http.post("app/play", {"level": "full", "start": "bedroom", "limit": 1.0})[0] == 200  # a personality by default
            _wait(lambda: state()["playing"].get("state") == "running", 60)
            assert http.post("app/play", {})[1]["title"] == "A game is going on already"
            run = next(p for p in (tmp_path / "data" / "runs").iterdir() if p.is_dir() and not p.name.startswith("."))
            _wait(lambda: (run / "trial_1" / "turns.jsonl").is_file(), 60)
            _wait(lambda: http.post("quit", {"confirm": True})[0] == 200, 60)
            _wait(lambda: not state()["playing"]["going"], 60)
            assert json.loads((run / "trial_1" / "trial.json").read_text())["end_reason"] == "stopped"
            written = list((tmp_path / "data" / "configs").glob("*.toml"))
            assert len(written) == 1 and "thinking_on_demand = false" in written[0].read_text()  # thinking off (Dec 15)
            assert "character = true" in written[0].read_text() and (run / "trial_1" / "character.jsonl").is_file()
            # My games: the same game goes on, from its newest save and with its config
            games = http.json("/api/app/games")["games"]
            assert [(g["ai"]["name"], g["level"], g["why"]) for g in games] == [("gemma4-12b-for-games", "full", "You stopped it.")]
            turn, runs = games[0]["turn"], tmp_path / "data" / "runs"

            def go_on(**how):
                known = {p.name for p in runs.iterdir()}
                status, body, *_ = http.post("app/games/continue", {"id": games[0]["id"], **how})
                assert status == 200, body
                _wait(lambda: any(p.name not in known for p in runs.iterdir()), 60)
                new = next(p for p in runs.iterdir() if p.name not in known)
                _wait(lambda: (new / "trial_1" / "turns.jsonl").is_file(), 90)
                _wait(lambda: http.post("quit", {"confirm": True})[0] == 200, 60)
                _wait(lambda: not state()["playing"]["going"], 60)
                return new

            second = go_on()
            first_turn = json.loads((second / "trial_1" / "turns.jsonl").read_text().splitlines()[0])["turn"]
            source = json.loads((second / "run.json").read_text())
            assert first_turn == turn + 1 and source["resumed_from"]["run"] == run.name and "changed_from" not in source
            third = go_on(level="some")
            source = json.loads((third / "run.json").read_text())
            assert source["resumed_from"]["run"] == second.name and source["changed_from"]
            after = http.json("/api/app/games")["games"]
            assert len(after) == 1 and after[0]["id"] == games[0]["id"] and after[0]["level"] == "some" and after[0]["turn"] > first_turn
        finally:
            ui.app.close()
            ui.stop()
            for launch in ui.launcher.launches.values():
                if launch.proc is not None and launch.proc.poll() is None:
                    launch.proc.terminate()
    assert os.stat(rom_path).st_mtime_ns == before.st_mtime_ns
    assert not [p for p in (tmp_path / "data").rglob("*") if p.is_file() and p.stat().st_size == before.st_size]  # no copy of it
