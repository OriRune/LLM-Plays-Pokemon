"""The web console (WP8.35): each tab's view model against a real trial folder (five turns of the Qwen 4 game of
Dec 6, 2026, resumed with its memory: ``tests/fixtures/console/qwen4_run``), the turn picker reading
``turns.jsonl`` from disk as it grows, the trial path restriction, the new operator controls writing the queue,
``extra["prompt_sections"]`` tiling the prompt with the snapshots unchanged, the page and its script, and a trial
played with the console polling it the same as one without. No browser."""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

import pytest

from harness.core.operator import read_commands
from harness.core.prompt import SECTION_SWITCHES
from harness.core.runlog import read_trial
from harness.live.records import record_changes
from harness.web.console import (
    TABS, ConsoleError, IndexBook, TrialIndex, build_tab, list_trials, resolve_trial, split_prompt, text_record,
)
from harness.web.server import UiServer
from tests.test_web import Http, HudGame, _bus_run, _wait, hold_until_watched, ui_on  # noqa: F401 - ui_on is a fixture

HARNESS = Path(__file__).resolve().parent.parent / "harness"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "console"
TRIAL = FIXTURE / "qwen4_run" / "trial_1"
TURNS = [8144, 8145, 8146, 8147, 8148]
BLOCK_KINDS = {"heading", "kv", "text", "pre", "json", "section", "table", "list", "changes", "image", "actions", "tips",
               "command", "checkpoints", "look", "cards"}


@pytest.fixture
def runs(tmp_path) -> Path:
    """A copy of the fixture as a folder of runs (the operator tests write into it)."""
    root = tmp_path / "runs"
    shutil.copytree(FIXTURE, root)
    return root


# ------------------------------------------------------------------------------- the tabs


def test_every_tab_of_every_turn_is_plain_data_of_known_blocks():
    index = TrialIndex(TRIAL)
    assert index.turns == TURNS and index.bad_lines == 0
    for turn in TURNS:
        for tab in TABS:
            out = build_tab(index, tab, turn)
            assert out["tab"] == tab and out["turn"] == turn
            json.dumps(out, allow_nan=False)
            kinds = {b["kind"] for b in out["blocks"]}
            assert kinds <= BLOCK_KINDS, kinds - BLOCK_KINDS
    with pytest.raises(ConsoleError):
        build_tab(index, "nothing", None)
    assert build_tab(index, "turn", None)["turn"] == 8148                       # no turn: the newest
    assert build_tab(index, "turn", 9999)["turn"] == 8148 and build_tab(index, "turn", 1)["turn"] == 8144


def test_the_turn_tab_splits_the_prompt_and_shows_the_reply():
    index = TrialIndex(TRIAL)
    out = build_tab(index, "turn", 8144)
    record = index.record(0)
    titles = [b["title"] for b in out["blocks"] if b["kind"] == "section"]
    assert titles[0] == "rules" and titles == ["rules"] + re.findall(r"^## (.+)$", record.prompt.split("=== USER ===", 1)[1], re.M)
    sections, measured = split_prompt(record)
    assert not measured                                                          # a record older than prompt_sections
    assert all(s["tokens"] == -(-len(s["text"]) // 4) for s in sections)
    head = next(b for b in out["blocks"] if b["kind"] == "heading")
    assert "split by headings" in head["note"] and f"{record.prompt_tokens:,}" in head["note"]
    by_title = {b.get("title"): b for b in out["blocks"]}
    assert "Earlier reply 1, not used: thinking_cut" in by_title                 # the retried call
    assert by_title["Raw reply"]["text"] == record.reply_raw
    assert any(b["kind"] == "image" and b["turn"] == 8144 for b in out["blocks"])
    happened = dict(by_title["What happened"]["rows"])
    assert happened["feedback"] == record.feedback and happened["executed"].startswith("walk to")
    notices = dict(by_title["Notices and help in this prompt"]["rows"])
    assert notices["notice shown"] == record.nudge and notices["tip"].startswith("#2 ")
    hint = dict(next(b for b in build_tab(index, "turn", 8146)["blocks"] if b.get("title") == "Turn")["rows"])
    assert hint["intervention"].startswith("hint: try catching it")


def test_the_memory_tab_replays_the_writes_as_the_finished_trial_viewer_does():
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    pytest.importorskip("pygame")
    from harness.live.viewer import TrialView

    view = TrialView(TRIAL)
    index = TrialIndex(TRIAL)
    for i, turn in enumerate(TURNS):
        mem = index.memory_at(i)
        known = view.state_at(i).knowledge
        assert mem["goals"] == known["goals"] and mem["side_goals"] == known["side_goals"]
        assert mem["pinned"] == known.get("pinned", [])
        assert [a.get("text") for a in mem["set_aside"]] == [a.get("text") for a in known.get("set_aside", [])]
        assert mem["entries"] == {e["name"]: e["text"] for e in known["entries"]}
        out = build_tab(index, "memory", turn)
        blocks = {b.get("title"): b for b in out["blocks"]}
        written = blocks["Written on this turn"]["items"]
        assert [c["line"] for c in written] == [c.line() for c in record_changes(index.record(i))]
        goals = blocks["Goals"]["items"]
        assert [g.split("  [written")[0] for g in goals] == mem["goals"]
        assert blocks[f"Entries ({len(mem['entries'])})"]["kind"] == "table"
    newest = {b.get("title"): b for b in build_tab(index, "memory", 8148)["blocks"]}
    rows = newest[next(t for t in newest if t and t.startswith("Entries"))]["rows"]
    assert any(r[2] for r in rows)                                               # basis and place from knowledge.json now
    # the text record is the viewer's, box for box
    for i in range(len(TURNS)):
        count, _ = view._text_marks[i]
        assert [b["text"] for b in text_record(index.infos, i)] == [t.text for t in view._text_flat[:count]]


def test_the_model_stuck_operator_run_and_story_tabs():
    index = TrialIndex(TRIAL)
    model = {b.get("title"): b for b in build_tab(index, "model", 8144)["blocks"]}
    calls = model["Calls on turn 8144"]
    assert [r[1] for r in calls["rows"]] == ["play (not used)", "play", "reflection"]
    # WP8.58: the record's totals hold the reflection's tokens too; the play row no longer counts them again.
    rec = index.record(0)
    assert calls["rows"][1][2] == str(rec.prompt_tokens - (rec.attempts[0].prompt_tokens or 0)
                                      - rec.extra["reflection"]["prompt_tokens"])
    assert sum(int(r[2] or 0) for r in calls["rows"]) == rec.prompt_tokens
    totals = dict(model["The whole trial so far"]["rows"])
    assert totals["turns"] == "5" and totals["play calls"] == str(sum(len(t.calls) for t in index.infos))
    stuck = {b.get("title"): b for b in build_tab(index, "stuck", 8144)["blocks"]}
    assert stuck["Goal menu"]["value"] == index.record(0).extra["goal_menu"] and "Notice shown (level 0)" in stuck
    assert stuck["Notices up to this turn (1)"]["turns"] == [8144]
    op = {b.get("title"): b for b in build_tab(index, "operator", 8148)["blocks"]}
    assert op["Interventions (2)"]["rows"][0][2] == "hint" and op["Controls"]["kind"] == "text"   # not live: no controls
    assert op["What the operator did before each turn"]["rows"] == [["8146", "hint", "try catching it!"]]
    run = {b.get("title"): b for b in build_tab(index, "run", 8148)["blocks"]}
    assert dict(run["This trial"]["rows"])["model"] == "Qwen4-35B-A3B-UD-Q4_K_M" and "[model]" in run["config.toml"]["text"]
    assert run["trial.json"]["value"]["end_reason"] == "stopped"
    story = build_tab(index, "story", 8148)["blocks"]
    assert story and all(b["kind"] == "text" for b in story)
    text = {b.get("title"): b for b in build_tab(index, "text", 8145)["blocks"]}
    assert text["On turn 8145"]["kind"] == "list"


# ------------------------------------------------------------------------ the picker


def test_the_turn_picker_reads_turns_from_disk_as_the_log_grows(tmp_path):
    lines = (TRIAL / "turns.jsonl").read_bytes().split(b"\n")[:-1]
    trial = tmp_path / "run" / "trial_1"
    trial.mkdir(parents=True)
    log = trial / "turns.jsonl"
    log.write_bytes(lines[0] + b"\n" + lines[1] + b"\n")
    index = TrialIndex(trial)
    assert index.turns == [8144, 8145]
    with open(log, "ab") as fh:
        fh.write(lines[2] + b"\n" + lines[3][:500])                                 # a line still being written
    assert index.refresh() == 1 and index.turns == [8144, 8145, 8146]
    with open(log, "ab") as fh:
        fh.write(lines[3][500:] + b"\n" + lines[4] + b"\n")
    assert index.refresh() == 2 and index.turns == TURNS and index.refresh() == 0
    full = read_trial(TRIAL).records
    assert [index.record(i).to_json() for i in range(5)] == [r.to_json() for r in full]   # whole records on demand
    assert index.index_of_turn(8147) == 3 and index.index_of_turn(9000) == 4 and index.index_of_turn(10) == 0
    rows = index.turn_rows(3)
    assert [r["turn"] for r in rows] == [8147, 8148] and all(set(r) == {"turn", "actions", "feedback", "stop", "marks", "skipped"} for r in rows)
    assert "goal menu" in index.turn_rows()[0]["marks"]
    log.write_bytes(lines[0] + b"\n")                                               # replaced by a shorter file
    index.refresh()
    assert index.turns == [8144]
    book = IndexBook(size=2)
    assert book.get(trial) is book.get(trial / ".." / "trial_1")


# --------------------------------------------------------------------- the restriction


def test_a_trial_outside_the_runs_folder_is_refused(runs, tmp_path, ui_on):
    assert resolve_trial(runs, "qwen4_run/trial_1") == (runs / "qwen4_run" / "trial_1").resolve()
    assert resolve_trial(runs, "qwen4_run") == (runs / "qwen4_run" / "trial_1").resolve()   # a run of one trial
    outside = tmp_path / "elsewhere" / "trial_1"
    shutil.copytree(TRIAL, outside)
    (runs / "link").symlink_to(tmp_path / "elsewhere")
    for bad in ("..", "../elsewhere/trial_1", str(outside), "link/trial_1", "qwen4_run/../../elsewhere/trial_1", "/etc"):
        with pytest.raises(ConsoleError) as exc:
            resolve_trial(runs, bad)
        assert exc.value.status == 403, bad
    with pytest.raises(ConsoleError) as exc:
        resolve_trial(runs, "qwen4_run/trial_9")
    assert exc.value.status == 404
    assert [t["path"] for t in list_trials(runs)] == ["qwen4_run/trial_1"]          # the link out is not listed
    ui, http = ui_on(runs)
    for bad in ("..", "../elsewhere/trial_1", str(outside), "link/trial_1"):
        q = bad.replace("/", "%2F")
        assert http.get(f"/api/console/tab?trial={q}&tab=turn")[0] == 403
        assert http.get(f"/api/console/frame?trial={q}&turn=8144")[0] == 403
        assert http.get(f"/api/console/index?trial={q}")[0] == 403
    assert http.get("/api/console/tab?trial=qwen4_run&tab=turn", token=False)[0] == 403   # and the token, as everywhere
    status, body, headers = http.get("/api/console/frame?trial=qwen4_run&turn=8146")
    assert status == 200 and headers["Content-Type"] == "image/png" and body == (TRIAL / "frames" / "008146.png").read_bytes()
    status, body, _ = http.get("/api/console/index?trial=qwen4_run%2Ftrial_1&since=3")
    data = json.loads(body)
    assert status == 200 and data["live"] is False and [r["turn"] for r in data["rows"]] == [8147, 8148]
    assert http.get("/api/console/index?trial=qwen4_run&since=x")[0] == 400
    for tab in TABS:
        status, body, _ = http.get(f"/api/console/tab?trial=qwen4_run&tab={tab}&turn=8145")
        assert status == 200 and json.loads(body)["turn"] == 8145
    assert http.get("/api/console/tab?trial=live&tab=turn")[0] == 404                 # no live trial
    trials = json.loads(http.get("/api/console/trials")[1])
    assert trials["live"] is None and [t["path"] for t in trials["trials"]] == ["qwen4_run/trial_1"]
    status, body, headers = http.get("/console")
    assert status == 200 and ui.token.encode() in body and "HttpOnly" in headers["Set-Cookie"]


def test_a_naming_turn_is_listed_not_dropped(tmp_path):
    """WP8.42: a turn whose requested action is ``{"type": ...}`` was counted as a bad line and left out."""
    lines = (TRIAL / "turns.jsonl").read_bytes().split(b"\n")[:-1]
    obj = json.loads(lines[1])
    obj["actions"], obj["executed"] = [{"type": "RED"}], [{"type": "RED"}]
    trial = tmp_path / "run" / "trial_1"
    trial.mkdir(parents=True)
    (trial / "turns.jsonl").write_bytes(lines[0] + b"\n" + json.dumps(obj).encode() + b"\n")
    index = TrialIndex(trial)
    assert index.bad_lines == 0 and index.turns == TURNS[:2]
    assert "RED" in index.turn_rows()[1]["actions"]
    assert build_tab(index, "turn", TURNS[1])["turn"] == TURNS[1]


def test_files_inside_a_trial_that_lead_out_of_the_runs_are_not_read(runs, tmp_path, ui_on):
    """WP8.42: the boundary is checked for every file, not only for the trial folder: a ``frames`` link out of
    the runs and a ``start`` path in ``trial.json`` that points outside are not read. A ``runs`` that is itself a
    link (a worktree's) still works."""
    secret = tmp_path / "secret"
    (secret / "frames").mkdir(parents=True)
    (secret / "frames" / "008146.png").write_bytes(b"SECRET PICTURE")
    (secret / "x.state.knowledge.json").write_text(json.dumps({"goals": ["SECRET GOAL"]}), encoding="utf-8")
    (secret / "config.toml").write_text('[model]\nname = "SECRET MODEL"\n', encoding="utf-8")
    trial = runs / "qwen4_run" / "trial_1"
    shutil.rmtree(trial / "frames")
    (trial / "frames").symlink_to(secret / "frames")
    info = json.loads((trial / "trial.json").read_text(encoding="utf-8"))
    info["resumed_from"]["start"] = str(secret / "x.state")
    (trial / "trial.json").write_text(json.dumps(info), encoding="utf-8")
    (runs / "qwen4_run" / "config.toml").unlink()
    (runs / "qwen4_run" / "config.toml").symlink_to(secret / "config.toml")
    index = TrialIndex(trial, runs)
    assert index.carried["goals"] == [] and index.config == {}
    assert index.turns == TURNS                                                      # the log itself is read
    assert "SECRET" not in json.dumps([build_tab(index, tab, 8146) for tab in TABS])
    ui, http = ui_on(runs)
    status, body, _ = http.get("/api/console/frame?trial=qwen4_run&turn=8146")
    assert status == 403 and b"SECRET" not in body
    for tab in TABS:
        status, body, _ = http.get(f"/api/console/tab?trial=qwen4_run&tab={tab}&turn=8146")
        assert status == 200 and b"SECRET" not in body, tab
    # the root itself a link: followed, and the trial's own files under it read as before
    plain = tmp_path / "plain"
    shutil.copytree(FIXTURE, plain)
    link = tmp_path / "runs_link"
    link.symlink_to(plain)
    linked = TrialIndex(link / "qwen4_run" / "trial_1", link)
    assert linked.carried["goals"] == TrialIndex(TRIAL).carried["goals"] != []
    assert linked.safe(link / "qwen4_run" / "trial_1" / "frames" / "008146.png") is not None


# ------------------------------------------------------------------------ the controls


def test_the_new_controls_write_the_operator_queue(tmp_path, ui_on):
    bus, run_dir, trial = _bus_run(tmp_path, "run1")
    (trial / "checkpoints").mkdir()
    (trial / "checkpoints" / "turn_000050.state").write_bytes(b"x")
    ui, http = ui_on(tmp_path / "runs")
    _wait(lambda: http.view()["control"]["can_send"])
    op = trial / "operator"
    assert http.post("/api/save", {})[0] == 200 and (op / "save.txt").exists()
    assert http.post("/api/quit", {})[0] == 400                                       # the page's confirm step is asked for
    assert http.post("/api/step", {})[0] == 200
    assert http.post("/api/command", {"text": "  give  Potion 3 "})[0] == 200
    assert http.post("/api/command", {"text": " "})[0] == 400
    assert http.post("/api/tip", {"text": "Mt. Moon goes  east.", "places": "Mt. Moon, Route 4", "turns": 20})[0] == 200
    assert http.post("/api/tip", {"text": ""})[0] == 400
    assert http.post("/api/tip", {"text": "x", "turns": 0})[0] == 400
    assert http.post("/api/tip_edit", {"id": 2, "text": "Go east.", "places": []})[0] == 200
    assert http.post("/api/tip_edit", {"id": "two", "text": "Go east."})[0] == 400
    assert http.post("/api/tip_off", {"id": 2})[0] == 200 and http.post("/api/tip_on", {"id": "#2"})[0] == 200
    assert http.post("/api/tip_remove", {"id": "all"})[0] == 200 and http.post("/api/tip_off", {"id": "all"})[0] == 400
    assert http.post("/api/checkpoint_load", {"file": "turn_000050.state"})[0] == 400  # no confirm
    assert http.post("/api/checkpoint_load", {"file": "../trial_1/turn_000050.state", "confirm": True})[0] == 400
    assert http.post("/api/checkpoint_load", {"file": "nothing.state", "confirm": True})[0] == 400
    assert http.post("/api/checkpoint_load", {"file": "turn_000050.state", "confirm": True})[0] == 200
    assert http.post("/api/quit", {"confirm": True})[0] == 200
    got = [(c.kind, c.text) for c in read_commands(op)]
    assert got == [("step", ""), ("command", "give Potion 3"),
                   ("tip", json.dumps({"text": "Mt. Moon goes east.", "places": ["Mt. Moon", "Route 4"], "turns": 20})),
                   ("tip_edit", "2\n" + json.dumps({"text": "Go east."})), ("tip_off", "2"), ("tip_on", "2"),
                   ("tip_remove", "all"), ("checkpoint_load", "turn_000050.state"), ("quit", "")]
    # what only the live trial has comes to the console: the tip book and a command's answer, from the events
    bus.observer("tips", {"turn": 3, "tips": [{"id": 1, "text": "Go east.", "source": "operator", "on": True, "places": [],
                                              "turns": None, "turns_left": None, "shown": 0, "shown_now": True}]})
    bus.observer("operator", {"turn": 3, "kind": "command", "text": "bag", "result": ["Potion x3"], "refused": None})
    bus.observer("turn_start", {"turn": 3, "hints": [{"turn": 3, "text": "Go north.", "nth": 1, "of": 3}]})

    def live():
        return json.loads(http.get("/api/console/live")[1])
    _wait(lambda: live()["command_result"] == ["Potion x3"])
    data = live()
    assert data["tips"][0]["text"] == "Go east." and data["hints"] == [{"text": "Go north.", "left": 2}]
    assert data["quit_requested"] is True and data["can_send"] is True and data["trial"] == "run1/trial_1"
    assert any(item["name"] for item in data["library"])                              # the project's tips/ folder
    # the operator tab of the live trial carries the controls
    (trial / "turns.jsonl").write_bytes((TRIAL / "turns.jsonl").read_bytes())
    status, body, _ = http.get("/api/console/tab?trial=live&tab=operator")
    blocks = {b["kind"]: b for b in json.loads(body)["blocks"]}
    assert status == 200 and blocks["actions"]["can_send"] and blocks["tips"]["items"][0]["id"] == 1
    assert blocks["command"]["result"] == ["Potion x3"] and blocks["checkpoints"]["items"][0]["file"] == "turn_000050.state"
    bus.close()


# ------------------------------------------------------------------- prompt sections


def test_prompt_sections_tile_the_prompt_and_change_no_snapshot(tmp_path):
    from tests.test_prompt import M_SEEN, build, check_snapshot, make_config

    for preset in ("baseline", "pixels_only", "full", "text_only"):
        config = make_config(preset)
        prompt = build(config, tmp_path, seen_text=M_SEEN) if preset in ("full", "text_only") else build(config, tmp_path)
        check_snapshot(preset, prompt.text)                                           # byte for byte as before
        _check_spans(prompt.text, [dict(s) for s in prompt.spans])
        assert [s["name"] for s in prompt.spans] == [name for name, _ in prompt.sections]
    tail = build(make_config("full"), tmp_path, nudge="You seem stuck.", hint="Try the door.")
    _check_spans(tail.text, [dict(s) for s in tail.spans])
    assert [s["name"] for s in tail.spans][-2:] == ["nudge", "hint"]


def _check_spans(text: str, spans: list[dict]) -> None:
    assert spans[0]["start"] == 0 and spans[-1]["end"] == len(text)
    assert sum(s["chars"] for s in spans) == len(text)
    for a, b in zip(spans, spans[1:]):
        assert a["end"] == b["start"]
    for s in spans:
        assert s["switch"] is None or s["switch"] in SECTION_SWITCHES.values()
        part = text[s["start"]:s["end"]]
        if s["name"] == "rules":
            assert part.startswith("=== SYSTEM ===\n") and part.endswith("=== USER ===\n")
        else:
            assert part.startswith(f"## {s['title']}")
            assert s["tokens"] <= -(-len(part) // 4)


def test_the_loop_logs_the_parts_and_the_console_uses_them(tmp_path, monkeypatch, capsys):
    from harness.__main__ import main
    from tests.test_loop import ScriptedModel, reply

    cfg = tmp_path / "c.toml"
    cfg.write_text(f'[run]\nrom_path = "unused.gba"\nruns_dir = "{tmp_path / "runs"}"\nscenario = "c1_walk"\ntrials = 1\nbase_seed = 7\n')
    assert main(["run", str(cfg)], adapter_factory=lambda c: HudGame(5), model_factory=lambda c: ScriptedModel([reply([{"button": "RIGHT"}])])) == 0
    trial = next((tmp_path / "runs").iterdir()) / "trial_1"
    records = read_trial(trial).records
    assert records and all(r.extra.get("prompt_sections") for r in records)
    for r in records:
        _check_spans(r.prompt, r.extra["prompt_sections"])
    index = TrialIndex(trial)
    sections, measured = split_prompt(index.record(0))
    assert measured and "".join(s["text"] for s in sections).replace("\n", "") == records[0].prompt.replace("\n", "")
    head = next(b for b in build_tab(index, "turn", None)["blocks"] if b["kind"] == "heading")
    assert "as the loop recorded them" in head["note"]
    assert any(b["kind"] == "section" and b["switch"] == "action_feedback" for b in build_tab(index, "turn", None)["blocks"])


# ---------------------------------------------------------------------- the page


def test_every_element_the_console_script_uses_is_in_its_page():
    static = HARNESS / "web" / "static"
    js, html = (static / "console.js").read_text(), (static / "console.html").read_text()
    ids = set(re.findall(r'"#([A-Za-z]+)"', js))
    missing = sorted(i for i in ids if f'id="{i}"' not in html)
    assert ids and not missing, missing
    assert "{{TOKEN}}" in html and 'href="/static/display.css"' in html and 'href="/static/console.css"' in html
    assert 'src="/static/console.js"' in html
    assert ".textContent" in js and "innerHTML" not in js                                   # text from the run is never parsed as HTML
    tabs = re.findall(r'data-tab="([a-z]+)"', html)
    assert tabs == list(TABS) and re.search(r"const TABS = \[([^\]]+)\]", js).group(1).replace('"', "").replace(" ", "").split(",") == list(TABS)
    drawn = set(re.findall(r"^    ([a-z]+)\(b\) \{", js, re.M))
    assert drawn == BLOCK_KINDS, drawn ^ BLOCK_KINDS                                    # a renderer for every kind of block
    display = (static / "display.html").read_text()
    assert 'id="stepBtn"' in display and 'data-act="save"' in display and 'data-act="quit"' in display
    assert re.search(r'data-act="console"[^>]*>', display) and "disabled" not in re.search(r'data-act="console"[^>]*>', display).group(0)


def test_the_console_knows_no_game_no_emulator_and_no_window():
    from tests.test_boundary import _is, _violations

    assert not _violations("web", lambda n: _is(n, "harness.gen3") or _is(n, "harness.emu") or _is(n, "mgba") or _is(n, "pygame")
                           or n in ("harness.live.render", "harness.live.window", "harness.live.viewer"))
    from tests.test_boundary import _imports

    records_imports = _imports(HARNESS / "live" / "records.py")                     # the viewer's helpers, without pygame
    assert records_imports and not any(_is(n, "pygame") or _is(n, "harness.live.render") for n in records_imports)


# ---------------------------------------------------------------------- determinism


def test_a_trial_with_the_console_polling_it_is_the_same_as_without(tmp_path, monkeypatch, capsys):
    """The console reads only files and the bus: a fake-game run with the console asking for every tab of the
    live trial as it plays ends the same, record for record, as one with nobody watching."""
    from harness.__main__ import main
    from tests.test_loop import ScriptedModel, reply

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
    asked: list[int] = []
    stop = threading.Event()

    def console():
        while not stop.is_set():
            for path in ["/api/console/live", "/api/console/index?trial=live", "/api/console/trials"] + \
                        [f"/api/console/tab?trial=live&tab={t}" for t in TABS]:
                asked.append(http.get(path)[0])

    reader = threading.Thread(target=console, daemon=True)
    reader.start()
    try:
        code_b, run_b = cli_run("served", ["--serve", "--watch-speed", "0"])
        _wait(lambda: http.view()["link"]["state"] == "ended")
        stop.set()
        reader.join(10)
        status, body, _ = http.get(f"/api/console/tab?trial={run_b.name}&tab=turn")
    finally:
        stop.set()
        ui.stop()
    a, b = read_trial(run_a / "trial_1"), read_trial(run_b / "trial_1")
    assert code_a == code_b == 0 and a.trial["end_reason"] == b.trial["end_reason"] == "passed"
    keep = lambda r: (r.reply_raw, r.feedback, r.executed, r.prompt, r.extra["hud"], r.extra["prompt_sections"])  # noqa: E731
    assert [keep(r) for r in a.records] == [keep(r) for r in b.records]
    assert 200 in asked and status == 200 and json.loads(body)["turn"] == b.records[-1].turn
