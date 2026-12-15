"""UI phase F (WP8.44): milestone cards and the milestones strip, the story sheet with a book's chapters, the comments
the page queues by its own dwell, the OBS layouts and the phone layout. No browser: the view model, the story sheet's
data and the served pages are checked here; how the page looks is for a person."""
from __future__ import annotations

import json
import re
from pathlib import Path

from harness.core.story import StoryEntry
from harness.web import storybook
from harness.web.view import COMMENTS_KEEP, SECTIONS, ViewState
from tests.test_web import Clock, _bus_run, _wait, ui_on  # noqa: F401 - the fixture

STATIC = Path(__file__).resolve().parent.parent / "harness" / "web" / "static"


def _hud(place, have=()):
    return {"place": place, "badges": [{"name": "Boulder Badge", "have": "Boulder Badge" in have, "icon_key": "badge:0"},
                                       {"name": "Cascade Badge", "have": "Cascade Badge" in have, "icon_key": "badge:1"}],
            "counters": []}


def _view():
    view = ViewState(clock=Clock(), wall=lambda: 0.0)
    view.attached(Path("/tmp/run"), None, None)
    view.handle({"kind": "event", "name": "icon", "data": {"key": "badge:0", "png": None}})
    view.live.icons["badge:0"] = b"png"
    view.live.icons["badge:1"] = b"png"
    view.handle({"kind": "event", "name": "trial_start", "data": {"trial": 1, "milestones": ["left_house"],
                                                                  "operator_dir": "/tmp/run/trial_1/operator"}})
    return view


# ------------------------------------------------------------------------ milestone cards and the strip


def test_milestones_and_badges_become_cards_and_strip_entries_and_replayed_ones_only_entries():
    view = _view()
    view.handle({"kind": "event", "name": "turn_start", "data": {"turn": 10, "hud": _hud("Pewter Gym")}})
    view.handle({"kind": "event", "name": "turn_end", "data": {"turn": 10, "milestones_new": ["starter_obtained"],
                                                               "hud": _hud("Oak's Lab")}})
    assert view.view()["toast"] == []                                  # still the bus's replay of history
    view.handle({"kind": "replay_done"})
    view.handle({"kind": "event", "name": "turn_end", "data": {"turn": 11, "milestones_new": ["boulder_badge"],
                                                               "hud": _hud("Pewter Gym", {"Boulder Badge"})}})
    view.handle({"kind": "event", "name": "turn_end", "data": {"turn": 12, "milestones_new": [],
                                                               "hud": _hud("Cerulean Gym", {"Boulder Badge", "Cascade Badge"})}})
    v = view.view()
    cards = v["toast"]
    assert [(c["title"], c["kind"], c["icon"], c["turn"], c["place"]) for c in cards] == [
        ("Boulder Badge", "badge", "badge:0", 11, "Pewter Gym"),       # the milestone and the badge: one card
        ("Cascade Badge", "badge", "badge:1", 12, "Cerulean Gym")]     # a badge with no milestone: its own card
    assert cards[0]["text"] == "turn 11 · Pewter Gym"
    strip = [(m["name"], m["turn"], m["earlier"]) for m in v["milestones"]]
    assert strip == [("left_house", None, True), ("starter_obtained", 10, False), ("boulder_badge", 11, False),
                     ("badge:Cascade Badge", 12, False)]
    view.handle({"kind": "event", "name": "turn_end", "data": {"turn": 13, "milestones_new": ["boulder_badge"]}})
    assert len(view.view()["milestones"]) == 4                         # a name is listed once


def test_a_badge_the_hud_shows_before_its_milestone_is_one_card():
    view = _view()
    view.handle({"kind": "replay_done"})
    view.handle({"kind": "event", "name": "turn_start", "data": {"turn": 20, "hud": _hud("Gym")}})
    view.handle({"kind": "event", "name": "turn_start", "data": {"turn": 21, "hud": _hud("Gym", {"Boulder Badge"})}})
    view.handle({"kind": "event", "name": "turn_end", "data": {"turn": 21, "milestones_new": ["boulder_badge"]}})
    assert [c["title"] for c in view.view()["toast"]] == ["Boulder Badge"]
    assert [m["name"] for m in view.view()["milestones"]] == ["left_house", "badge:Boulder Badge"]


def test_milestones_older_than_the_replay_are_looked_up_from_the_checkpoints(tmp_path):
    trial = tmp_path / "runs" / "r1" / "trial_1"
    cps = trial / "checkpoints"
    cps.mkdir(parents=True)
    (cps / "milestone_left_house.state.loop.json").write_text(json.dumps({"turn": 7, "game": {"location": "Pallet Town"}}))
    (cps / "milestone_entered-MAP_X.state.loop.json").write_text(json.dumps({"turn": 40, "game": {}}))
    view = ViewState(clock=Clock(), wall=lambda: 0.0)
    view.attached(trial.parent, None, None)
    view.handle({"kind": "event", "name": "trial_start", "data": {"trial": 1, "milestones": [],
                                                                  "operator_dir": str(trial / "operator")}})
    view.handle({"kind": "event", "name": "turn_end", "data": {"turn": 300, "milestones": ["left_house", "entered:MAP_X"]}})
    trial_dir, names = view.earlier_wanted()
    assert trial_dir == trial and names == ["left_house", "entered:MAP_X"] and view.earlier_wanted() is None  # asked once
    view.set_earlier(storybook.earlier_milestones(trial_dir, names))
    assert [(m["name"], m["turn"], m["place"]) for m in view.view()["milestones"]] == [
        ("left_house", 7, "Pallet Town"), ("entered:MAP_X", 40, None)]


# ------------------------------------------------------------------------------- comments for the page


def test_every_comment_reaches_the_page_queue_even_those_the_server_bubble_skips():
    clock = Clock()
    view = ViewState(clock=clock, wall=lambda: 0.0)
    view.attached(Path("/tmp/run"), None, None)                       # a late subscriber: the bus replays first
    view.handle({"kind": "event", "name": "reply", "data": {"turn": 1, "comment": "old one", "reasoning": "r"}})
    view.handle({"kind": "replay_done"})
    for i, text in enumerate(("first", "second", "third"), start=2):
        clock.t += 1
        view.handle({"kind": "event", "name": "reply", "data": {"turn": i, "comment": text, "reasoning": "r"}})
    v = view.view()
    assert v["now"]["bubble"]["text"] == "old one"                     # the server's own dwell, unchanged: the rest wait
    assert [(c["text"], c["seq"], c["replay"]) for c in v["comments"]] == [
        ("old one", 1, True), ("first", 2, False), ("second", 3, False), ("third", 4, False)]
    for i in range(COMMENTS_KEEP + 5):
        view.handle({"kind": "event", "name": "reply", "data": {"turn": 10 + i, "comment": f"c{i}", "reasoning": "r"}})
    comments = view.view()["comments"]
    assert len(comments) == COMMENTS_KEEP and comments[-1]["seq"] == 4 + COMMENTS_KEEP + 5
    view.handle({"kind": "event", "name": "trial_start", "data": {"trial": 2}})
    view.handle({"kind": "event", "name": "reply", "data": {"turn": 1, "comment": "next trial", "reasoning": "r"}})
    assert view.view()["comments"][-1]["seq"] == 4 + COMMENTS_KEEP + 6  # never restarts: the page shows each once
    assert "milestones" in SECTIONS and "comments" in SECTIONS


def test_the_page_keeps_its_dwell_settings_safely_and_takes_them_from_the_address():
    js = (STATIC / "display.js").read_text()
    uses = [m.start() for m in re.finditer(r"localStorage\.", js)]
    assert len(uses) == 2
    for at in uses:                                                    # each read and write inside a try
        line = js[js.rfind("\n", 0, at): js.find("\n", at)]
        assert "try {" in line and "catch" in line, line
    for key in ("dwell_min", "dwell_max", "cps", "wait", "card_s", "typing", "cards"):
        assert f'url: "{key}"' in js
    assert "dwellMs" in js and "waiting.shift()" in js


# ------------------------------------------------------------------------------------ the story sheet


def _book(folder: Path, source: Path, written: bool = True) -> None:
    folder.mkdir(parents=True)
    (folder / "chapters.json").write_text(json.dumps({
        "v": 1, "source": str(source), "model": "m", "first_turn": 1, "last_turn": 200,
        "chapters": [
            {"number": 1, "first": 1, "last": 100, "gist": "Home and the lab.", "places": ["Pallet Town"],
             "milestones": ["turn 7: left_house"], "digest": "chapter_01.md", "written": "chapter_01.written.md"},
            {"number": 2, "first": 101, "last": 200, "gist": "Route 1.", "places": ["Route 1"], "milestones": [],
             "digest": "chapter_02.md", "written": "chapter_02.written.md"},
            {"number": 3, "first": 201, "last": 300, "gist": "Sneaky.", "written": "../../secret.md"},
        ]}))
    if written:
        (folder / "chapter_01.written.md").write_text("```\n## Out of the house\n\nI walked *out* the door.\n\nThen the lab.\n\n"
                                                      "---\nSummary: RED left home.\n\nTurns used:\n- Paragraph 1: turns 1-7\n```\n")


def test_a_book_of_this_game_gives_chapters_with_the_runs_entries_under_them(tmp_path):
    runs = tmp_path / "runs"
    trial = runs / "r1" / "trial_1"
    trial.mkdir(parents=True)
    (tmp_path / "secret.md").write_text("never read")
    _book(runs / ".books" / "game1", runs / "r1")
    _book(runs / ".books" / "other", runs / "r9")
    folder = storybook.find_book([runs / ".books"], trial)
    assert folder == runs / ".books" / "game1"
    assert storybook.find_book([runs / ".books"], runs / "r2" / "trial_1") is None
    book = storybook.read_book(folder)
    ch1 = book["chapters"][0]
    assert ch1["written"] == {"title": "Out of the house", "body": "I walked *out* the door.\n\nThen the lab.",
                              "summary": "RED left home."}
    assert book["chapters"][1]["written"] is None and book["chapters"][2]["written"] is None  # a bad name is not read
    entries = [StoryEntry(1, 50, ["Pallet Town"], "a", ""), StoryEntry(51, 100, [], "b", ""),
               StoryEntry(151, 200, [], "c", ""), StoryEntry(351, 400, [], "d", "")]
    secs = storybook.sections(entries, book)
    assert [(s["title"], [e["text"] for e in s["entries"]]) for s in secs] == [
        ("Chapter 1: Out of the house", ["a", "b"]), ("Chapter 2", ["c"]), ("Chapter 3", []), ("After the book", ["d"])]
    assert storybook.chapter_of(book, 160) == {"number": 2, "title": ""} and storybook.chapter_of(book, 999) is None


def test_without_a_book_the_story_is_cut_at_the_milestones():
    entries = [StoryEntry(1, 50, [], "a", ""), StoryEntry(51, 100, [], "b", ""), StoryEntry(101, 150, [], "c", "")]
    miles = [{"title": "Left House", "turn": 7}, {"title": "Starter Obtained", "turn": 60}, {"title": "Old", "turn": None}]
    secs = storybook.sections(entries, None, miles)
    assert [(s["title"], [e["text"] for e in s["entries"]]) for s in secs] == [
        ("Up to Left House (turn 7)", ["a"]), ("Up to Starter Obtained (turn 60)", ["b"]),
        ("Since Starter Obtained", ["c"])]
    assert [s["title"] for s in storybook.sections(entries, None, [])] == ["The story so far"]


def test_the_story_endpoint_gives_the_sheet_and_the_pages_layouts_are_served(tmp_path, ui_on):
    bus, run_dir, trial = _bus_run(tmp_path, "run1")
    (trial / "story.jsonl").write_text(json.dumps({"v": 1, "kind": "entry", "first_turn": 1, "last_turn": 50,
                                                   "places": ["Pallet Town"], "text": "I woke up.", "written_at": ""}) + "\n")
    _book(tmp_path / "runs" / ".books" / "b", run_dir)
    ui, http = ui_on(tmp_path / "runs")
    _wait(lambda: http.view()["link"]["state"] == "attached")
    _wait(lambda: http.view()["control"]["can_send"])
    status, body, _ = http.get("/api/story")
    data = json.loads(body)
    assert status == 200 and data["entries"][0]["text"] == "I woke up."
    assert data["book"]["name"] == "b" and data["book"]["chapters"] == 3
    assert [s["title"] for s in data["sections"]][:2] == ["Chapter 1: Out of the house", "Chapter 2"]
    assert data["sections"][0]["entries"][0]["text"] == "I woke up."
    assert data["latest_chapter"] == {"number": 1, "title": "Out of the house"}
    for layout in ("obs", "obs-game", "obs-chat", "stream"):
        status, page, _ = http.get(f"/display?layout={layout}&bg=transparent")
        assert status == 200 and b'id="mcard"' in page and b'id="milesList"' in page
    js = http.get("/static/display.js")[1].decode()
    css = http.get("/static/display.css")[1].decode()
    for layout in ("obs", "obs-game", "obs-chat"):
        assert f'"{layout}"' in js and f"layout-{layout} " in css
    assert "@media (max-width: 620px)" in css and "body.layout-obs { width: 1920px; height: 1080px; }" in css
    bus.close()


def test_the_server_fills_in_the_turns_of_milestones_the_trial_began_with(tmp_path, ui_on):
    bus, run_dir, trial = _bus_run(tmp_path, "run2")
    (trial / "checkpoints").mkdir()
    (trial / "checkpoints" / "milestone_left_house.state.loop.json").write_text(
        json.dumps({"turn": 3, "game": {"location": "Pallet Town"}}))
    bus.observer("turn_end", {"turn": 9, "milestones": ["left_house"], "milestones_new": []})
    ui, http = ui_on(tmp_path / "runs")
    _wait(lambda: any(m["turn"] == 3 for m in http.view()["milestones"]))
    assert http.view()["milestones"] == [{"name": "left_house", "title": "Left House", "turn": 3, "place": "Pallet Town",
                                          "kind": "milestone", "icon": None, "earlier": True}]
    bus.close()


# ------------------------------------------------------------------- the Now column: turns and thinking


def _turn(view, turn, *, thinking="", comment="", stream=True):
    """One played turn: its thinking streamed piece by piece (when ``stream``), then the reply and the result."""
    ev = lambda name, data: view.handle({"kind": "event", "name": name, "data": data})  # noqa: E731
    ev("turn_start", {"turn": turn})
    ev("model_call", {"turn": turn, "attempt": 0})
    if thinking and stream:
        for word in thinking.split(" "):
            view.handle({"kind": "delta", "part": "thinking", "text": word + " "})
    ev("reply", {"turn": turn, "thinking": thinking, "comment": comment, "reasoning": f"reasoning {turn}",
                 "actions": "RIGHT", "latency_s": 2.0})
    ev("turn_end", {"turn": turn, "feedback": f"Now at x={turn}."})


def test_the_turns_go_to_the_page_newest_first_with_their_thinking_kept_for_the_newest_few():
    from harness.web import view as view_module

    view = _view()
    assert "turns" in SECTIONS and "thinking" in SECTIONS
    for n in range(1, 16):
        _turn(view, n, thinking=f"thought number {n} " * 5 if n % 2 else "", comment="Onward!" if n == 15 else "")
    turns = view.view()["turns"]
    assert len(turns) == view_module.TURNS_KEEP and [t["turn"] for t in turns][:3] == [15, 14, 13]
    first = turns[0]
    assert first["comment"] == "Onward!" and first["reasoning"] == "reasoning 15" and first["actions"] == "RIGHT"
    assert first["result"] == "Now at x=15." and not first["pending"] and first["key"] == "turn:15:"
    with_text = [t["turn"] for t in turns if t["thinking"]]
    assert with_text == [15, 13, 11]                                      # the newest THINKING_TURNS with any
    assert all(t["thinking_words"] == 15 for t in turns if t["turn"] % 2)  # older ones still say how long it was
    assert all(t["thinking_words"] == 0 for t in turns if t["turn"] % 2 == 0)
    assert view.view()["thinking"] is None                                # nothing is streaming


def test_the_thinking_streams_into_its_own_section_and_long_thinking_is_capped():
    from harness.web import view as view_module

    view = _view()
    view.handle({"kind": "event", "name": "turn_start", "data": {"turn": 3}})
    view.handle({"kind": "event", "name": "model_call", "data": {"turn": 3, "attempt": 0}})
    for word in ("Okay,", "let", "me", "look.\n\nWait,", "the", "sign."):
        view.handle({"kind": "delta", "part": "thinking", "text": word + " "})
    live = view.view()["thinking"]
    assert live["turn"] == 3 and live["kind"] == "turn" and live["words"] == 7 and not live["cut"]
    assert live["text"].startswith("Okay, let me look.\n\nWait,")         # lines kept: the page shows it as a block
    assert view.view()["turns"][0]["thinking"] == ""                      # not twice while it streams
    view.handle({"kind": "delta", "part": "thinking", "text": "x" * view_module.THINKING_LIVE_CHARS})
    live = view.view()["thinking"]
    assert live["cut"] and len(live["text"]) == view_module.THINKING_LIVE_CHARS and live["text"].endswith("xxx")
    long = "word " * (view_module.THINKING_CHARS // 4)
    view.handle({"kind": "event", "name": "reply", "data": {"turn": 3, "thinking": long, "reasoning": "go", "actions": "A"}})
    assert view.view()["thinking"] is None                                # the reply came: the thinking is the turn's now
    entry = view.view()["turns"][0]
    assert entry["thinking_cut"] and len(entry["thinking"]) == view_module.THINKING_CHARS
    assert entry["thinking_words"] == view_module.THINKING_CHARS // 4


def test_the_page_draws_the_turns_and_the_thinking_and_keeps_the_obs_screens_as_they_were():
    js, html, css = ((STATIC / f"display.{x}").read_text() for x in ("js", "html", "css"))
    assert "turns: renderFeed" in js and "thinking: renderLiveThinking" in js
    for part in ('id="feed"', 'id="thinkLive"', 'id="thinkLiveText"', 'id="thinkFollow"', 'class="latest"'):
        assert part in html, part
    assert "body.obs #feed, body.obs #thinkLive { display: none !important; }" in css      # nothing scrolls there
    assert "body:not(.obs) .now .latest { display: none; }" in css
    assert "Thinking (${words(t.thinking_words)})" in js                                   # the fold under each turn
