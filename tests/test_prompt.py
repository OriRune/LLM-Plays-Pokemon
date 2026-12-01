"""Prompt builder (WP3.6): layout, switches, leaks, snapshots."""
import base64
import dataclasses
import io
import os
from pathlib import Path

import pytest
from PIL import Image

from harness.core import config as config_module
from harness.core.config import Config, HelpConfig, PromptConfig
from harness.core.interfaces import Button, Observation, Press
from harness.core.memory import History, HistoryEntry, Notes
from harness.core.prompt import NONE_MARKER, build_prompt, rules_text

SNAPSHOTS = Path(__file__).resolve().parent / "snapshots"

ADAPTER_TEXT = "Game buttons: A confirms or talks. B cancels. START opens the menu."

# Distinctive strings for every RAM-derived field.
M_FACTS = "FACTSMARK party=ZZZ x=11 y=22"
M_DIALOG = "DIALOGMARK hello there"
M_LOC = "LOCMARK_Town"
M_MODE = "MODEMARK"
M_FEEDBACK = "FEEDBACKMARK moved 2 of 3 steps"
M_STOP = "stopmark_event"
M_MAP = "MAPMARK row1\n  .@.  MAPMARK row2\nLegend: @ you"
M_SEEN = ["SEENMARK RATTATA used TAIL WHIP!", "SEENMARK Wild RATTATA\nfainted!"]
M_EXPLORED = "EXPLOREDMARK in LOCMARK_Town\n   x0  x5\ny0  .   @\nExits seen here:\n- door (6,7): not used yet"
MARKERS = [M_FACTS, M_DIALOG, M_LOC, M_MODE, M_FEEDBACK, M_STOP, "FACTSMARK", "DIALOGMARK", "LOCMARK", "MODEMARK", "FEEDBACKMARK", "stopmark",
           "MAPMARK", "SEENMARK", "EXPLOREDMARK", "NOVELMARK"]

NUDGE = "You have been in this exact situation 3 times recently. Try something different."
HINT = "Try talking to the person standing by the door."


def screenshot(color=(10, 20, 30)) -> Image.Image:
    img = Image.new("RGB", (240, 160), color)
    img.putpixel((0, 0), (255, 0, 0))
    img.putpixel((1, 0), (0, 255, 0))
    return img


def observation(**changes) -> Observation:
    base = Observation(
        screenshot=screenshot(),
        mode=M_MODE,
        facts_text=M_FACTS,
        dialog_text=M_DIALOG,
        facts={"mode": M_MODE, "location": M_LOC},
        location=M_LOC,
        progress=frozenset({"map:" + M_LOC}),
        map_text=M_MAP,
        explored_text=M_EXPLORED,
        novelty=frozenset({"NOVELMARK:1"}),
    )
    return dataclasses.replace(base, **changes)


def make_config(preset="baseline", **switches) -> Config:
    return Config(help=HelpConfig(preset=preset, **switches))


def entry(turn, requested=None, executed=None, stop=M_STOP, feedback=M_FEEDBACK) -> HistoryEntry:
    requested = requested or (Press(Button.UP, 3), Press(Button.A))
    executed = executed if executed is not None else (Button.UP, Button.UP)
    return HistoryEntry(turn, tuple(requested), tuple(executed), stop, feedback)


def make_history(config, turns=(5, 6, 7)) -> History:
    h = History.from_config(config)
    for t in turns:
        h.add(entry(t))
    return h


def make_notes(tmp_path) -> Notes:
    n = Notes(600, tmp_path / "notes.md")
    n.add("the left door is locked", 3, M_LOC)
    n.add("press A next to people to talk", 6, M_LOC)
    return n


def build(config, tmp_path, **kwargs):
    args = dict(
        adapter_text=ADAPTER_TEXT,
        observation=observation(),
        feedback=M_FEEDBACK,
        history=make_history(config),
        notes=make_notes(tmp_path),
    )
    args.update(kwargs)
    return build_prompt(config, **args)


def all_text(prompt) -> str:
    """Every string in messages (images excluded) plus the log text."""
    parts = [prompt.text]
    for m in prompt.messages:
        if isinstance(m["content"], str):
            parts.append(m["content"])
        else:
            parts += [p["text"] for p in m["content"] if p["type"] == "text"]
    return "\n".join(parts)


def check_snapshot(name: str, text: str) -> None:
    path = SNAPSHOTS / f"{name}.txt"
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        path.write_text(text, encoding="utf-8")
    assert path.is_file(), f"missing snapshot {path}; run with UPDATE_SNAPSHOTS=1 to create it"
    assert text == path.read_text(encoding="utf-8")


# ---- structure ----------------------------------------------------------------


def test_message_shape_and_image(tmp_path):
    config = make_config()
    p = build(config, tmp_path)
    assert [m["role"] for m in p.messages] == ["system", "user"]
    assert isinstance(p.messages[0]["content"], str)
    parts = p.messages[1]["content"]
    assert [x["type"] for x in parts] == ["text", "image_url", "text"]
    url = parts[1]["image_url"]["url"]
    prefix = "data:image/png;base64,"
    assert url.startswith(prefix)
    png = base64.b64decode(url[len(prefix):])
    assert png == p.image_png
    img = Image.open(io.BytesIO(png))
    assert img.size == (720, 480) and img.format == "PNG"
    # nearest neighbour: each source pixel becomes a 3x3 block
    assert img.getpixel((0, 0)) == img.getpixel((2, 2)) == (255, 0, 0)
    assert img.getpixel((3, 0)) == (0, 255, 0)
    assert img.getpixel((6, 0)) == (10, 20, 30)
    assert "[image: current screenshot, 720x480 PNG]" in p.text
    assert "base64" not in p.text


def test_upscale_factor_comes_from_config(tmp_path):
    config = Config(help=HelpConfig(preset="baseline"), prompt=PromptConfig(upscale=2))
    p = build(config, tmp_path)
    assert Image.open(io.BytesIO(p.image_png)).size == (480, 320)


def test_same_inputs_give_identical_output(tmp_path):
    config = make_config()
    a, b = build(config, tmp_path), build(config, tmp_path)
    assert a.messages == b.messages and a.text == b.text and a.image_png == b.image_png


def test_part_order_baseline(tmp_path):
    config = make_config()
    p = build(config, tmp_path, summary="old stuff", nudge=NUDGE, hint=HINT)
    t = p.text
    order = ["Game buttons:", "## Your notes", "## Recent turns", "## Facts", "## Dialog",
             "## Current screenshot", "[image:", "## Result of your last action", "## Notice", "## Hint from a human"]
    positions = [t.index(s) for s in order]
    assert positions == sorted(positions)
    assert "## Summary of earlier turns" not in t  # turn_summary is off


def test_summary_goes_first_when_switch_is_on(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module, "NOT_IMPLEMENTED_SWITCHES", frozenset())
    config = make_config(turn_summary=True)
    p = build(config, tmp_path, summary="SUMMARYMARK we walked around")
    assert p.text.index("## Summary of earlier turns") < p.text.index("## Your notes")
    assert "SUMMARYMARK" in p.text
    assert "SUMMARYMARK" not in build(make_config(), tmp_path, summary="SUMMARYMARK").text


def test_hint_is_labelled_as_human(tmp_path):
    p = build(make_config(), tmp_path, hint=HINT)
    assert "## Hint from a human\n" + HINT in p.text


def test_empty_sections_use_the_none_marker(tmp_path):
    config = make_config()
    p = build_prompt(config, ADAPTER_TEXT, observation(facts_text="", dialog_text=None), None,
                     History.from_config(config), Notes(600))
    for title in ("Your notes", "Recent turns, oldest first", "Facts", "Dialog", "Result of your last action"):
        assert f"## {title}\n{NONE_MARKER}" in p.text
    assert "## Notice" not in p.text and "## Hint" not in p.text


def test_rules_contents_and_note_field():
    on, off = rules_text(True, ADAPTER_TEXT), rules_text(False, ADAPTER_TEXT)
    for text in (on, off):
        for button in ("A", "B", "UP", "DOWN", "LEFT", "RIGHT", "START", "SELECT"):
            assert button in text
        assert "12 presses" in text
        assert "stops early" in text
        assert "Your memory of this game may be wrong. Trust what you observe." in text
        assert text.endswith(ADAPTER_TEXT)
        assert text.count("\n") < 30
    assert '"note"' in on and '"note"' not in off
    assert off.replace("\n", "") != on.replace("\n", "")


def test_rules_are_the_same_every_turn_and_carry_no_scenario_text(tmp_path):
    config = make_config()
    a = build(config, tmp_path).messages[0]
    b = build(config, tmp_path, observation=observation(facts_text="other", location="elsewhere"),
              feedback="changed").messages[0]
    assert a == b
    assert "make progress" in a["content"]


# ---- one test per switch -------------------------------------------------------


def section(prompt, name):
    return dict(prompt.sections)[name]


def test_switch_screenshot_off(tmp_path):
    on = build(make_config(), tmp_path)
    off = build(make_config(screenshot=False), tmp_path)
    assert off.image_png is None
    assert [x["type"] for x in off.messages[1]["content"]] == ["text"]
    assert "image_url" not in str(off.messages)
    expected = on.text.replace("## Current screenshot\n\n[image: current screenshot, 720x480 PNG]\n\n", "")
    expected = expected.replace("Each turn you see the game and", "Each turn you get a text description of the game and")
    assert off.text == expected
    assert "see the game" not in off.messages[0]["content"] and "picture" not in off.messages[0]["content"]


def test_switch_ram_facts_off(tmp_path):
    on = build(make_config(), tmp_path)
    off = build(make_config(ram_facts=False), tmp_path)
    assert off.text == on.text.replace(section(on, "facts") + "\n\n", "").replace(f", {M_LOC}]", "]")
    assert "FACTSMARK" not in off.text and M_LOC not in off.text and M_MODE not in off.text
    assert "## Facts" not in off.text
    assert M_DIALOG in off.text and M_FEEDBACK in off.text  # other switches unaffected


def test_switch_ram_facts_off_strips_location_from_note_stamps_only_in_prompt(tmp_path):
    notes = make_notes(tmp_path)
    off = build(make_config(ram_facts=False), tmp_path, notes=notes)
    assert "- [turn 3] the left door is locked" in off.text
    assert "- [turn 6] press A next to people to talk" in off.text
    # the stored notes and the file still carry the location, and the cap sees it
    assert notes.notes[0].location == M_LOC
    assert M_LOC in (tmp_path / "notes.md").read_text(encoding="utf-8")
    on = build(make_config(), tmp_path, notes=notes)
    assert f"- [turn 3, {M_LOC}] the left door is locked" in on.text


def test_switch_dialog_text_off(tmp_path):
    on = build(make_config(), tmp_path)
    off = build(make_config(dialog_text=False), tmp_path)
    # the rules differ only in what the auto-advance sentence promises about the text
    shown = "continued automatically and shown to you on your next turn, so"
    assert off.text == on.text.replace(section(on, "dialog") + "\n\n", "").replace(shown, "continued automatically, so")
    assert "DIALOGMARK" not in off.text and "## Dialog" not in off.text
    assert "FACTSMARK" in off.text


def test_switch_action_feedback_off(tmp_path):
    on = build(make_config(), tmp_path)
    off = build(make_config(action_feedback=False), tmp_path)
    assert "FEEDBACKMARK" not in off.text and "stopmark" not in off.text
    assert "## Result of your last action" not in off.text
    assert "Ran " not in off.text and "asked" not in off.text and "stopped" not in off.text
    # history is still there, as the model's own action lists only
    assert "Turn 5: UP x3, A\nTurn 6: UP x3, A\nTurn 7: UP x3, A" in off.text
    assert "Turn 7: asked UP x3, A. Ran UP x2, stopped early (stopmark_event). Result: " + M_FEEDBACK in on.text
    # the rest of the prompt is untouched
    assert section(off, "facts") == section(on, "facts")
    assert section(off, "notes") == section(on, "notes")
    assert off.messages[0] == on.messages[0]


def test_history_when_everything_ran(tmp_path):
    config = make_config()
    h = History.from_config(config)
    h.add(HistoryEntry(1, (Press(Button.UP, 2), Press(Button.A)), (Button.UP, Button.UP, Button.A), None, "ok"))
    p = build(config, tmp_path, history=h)
    assert "Turn 1: asked UP x2, A. Ran all of it. Result: ok" in p.text


def test_switch_notes_off(tmp_path):
    on = build(make_config(), tmp_path)
    off = build(make_config(notes=False), tmp_path)
    assert off.text.replace(section(on, "notes") + "\n\n", "") == off.text
    assert "## Your notes" not in off.text and "left door" not in off.text
    assert '"note"' not in off.messages[0]["content"]
    assert '"note"' in on.messages[0]["content"]
    assert section(off, "facts") == section(on, "facts")


def test_switch_loop_detection_off(tmp_path):
    on = build(make_config(), tmp_path, nudge=NUDGE, hint=HINT)
    off = build(make_config(loop_detection=False), tmp_path, nudge=NUDGE, hint=HINT)
    assert NUDGE in on.text and NUDGE not in off.text and "## Notice" not in off.text
    assert HINT in off.text  # a human hint is not a switch
    assert off.text == on.text.replace(section(on, "nudge") + "\n\n", "")


# ---- leaks ---------------------------------------------------------------------


def test_pixels_only_leaks_nothing(tmp_path):
    config = make_config("pixels_only")
    notes = make_notes(tmp_path)
    p = build(config, tmp_path, notes=notes, nudge=NUDGE, summary="SUMMARYMARK")
    text = all_text(p)
    for marker in MARKERS:
        assert marker not in text, marker
    assert "left door" not in text  # notes are off
    assert NUDGE not in text and "SUMMARYMARK" not in text
    assert '"note"' not in p.messages[0]["content"]
    # what is left: rules, the model's own action lists, one image
    assert [s for s, _ in p.sections] == ["rules", "history", "screenshot"]
    assert "Turn 7: UP x3, A" in text
    assert p.image_png is not None


def test_pixels_only_with_a_hint_shows_only_the_hint(tmp_path):
    p = build(make_config("pixels_only"), tmp_path, hint=HINT)
    assert [s for s, _ in p.sections] == ["rules", "history", "screenshot", "hint"]


def test_ram_facts_off_but_notes_on_leaks_no_location(tmp_path):
    p = build(make_config(ram_facts=False), tmp_path)
    for marker in ("LOCMARK", "FACTSMARK", "MODEMARK"):
        assert marker not in all_text(p)


# ---- prefix stability -----------------------------------------------------------


def _turn(config, tmp_path, history_turns, n, color):
    h = make_history(config, history_turns)
    obs = observation(facts_text=f"FACTSMARK turn {n}", screenshot=screenshot(color), dialog_text=None)
    return build(config, tmp_path, history=h, observation=obs, feedback=f"fb for turn {n}")


def test_prefix_is_stable_until_the_newest_history_entry(tmp_path):
    config = make_config()
    a = _turn(config, tmp_path, (1, 2, 3), 4, (1, 1, 1))
    b = _turn(config, tmp_path, (1, 2, 3, 4), 5, (9, 9, 9))
    assert a.text != b.text
    cut = b.text.index("Turn 4:")
    assert b.text[:cut] == a.text[:cut]
    assert cut > a.text.index("## Recent turns")
    # and the rules message is identical
    assert a.messages[0] == b.messages[0]


def test_prefix_is_stable_until_the_history_section_when_the_window_is_full(tmp_path):
    config = make_config()
    a = _turn(config, tmp_path, (1, 2, 3, 4, 5, 6), 7, (1, 1, 1))
    b = _turn(config, tmp_path, (2, 3, 4, 5, 6, 7), 8, (9, 9, 9))
    cut = b.text.index("## Recent turns")
    assert b.text[:cut] == a.text[:cut]
    assert cut > 0


def test_notes_and_rules_come_before_anything_that_changes_every_turn(tmp_path):
    p = build(make_config(), tmp_path)
    t = p.text
    assert t.index("## Your notes") < t.index("## Recent turns") < t.index("## Facts")


# ---- snapshots ------------------------------------------------------------------


def test_snapshot_baseline(tmp_path):
    config = make_config("baseline")
    check_snapshot("baseline", build(config, tmp_path).text)


def test_snapshot_pixels_only(tmp_path):
    config = make_config("pixels_only")
    check_snapshot("pixels_only", build(config, tmp_path).text)


def test_snapshot_mid_run(tmp_path):
    config = make_config("baseline")
    h = History.from_config(config)
    h.add(entry(31, [Press(Button.UP, 4)], [Button.UP] * 4, None, "Moved 4 of 4 steps up."))
    h.add(entry(32, [Press(Button.A), Press(Button.A)], [Button.A], "dialog_changed", "Pressed A: a dialog opened."))
    h.add(entry(33, [Press(Button.B)], [Button.B], None, "Nothing changed after B."))
    h.add(entry(34, [Press(Button.LEFT, 2), Press(Button.DOWN, 2)], [Button.LEFT, Button.LEFT], "blocked", "Moved 2 of 2 steps left, then blocked."))
    h.add(entry(35, [Press(Button.START)], [Button.START], "mode_changed", "Pressed START: a menu opened."))
    h.add(entry(36, [Press(Button.DOWN, 3), Press(Button.A)], [Button.DOWN] * 3 + [Button.A], None, "Pressed A."))
    h.add(entry(37, [Press(Button.UP, 5)], [Button.UP] * 2, "blocked", "Moved 2 of 5 steps up, then blocked at (6,4)."))
    notes = Notes(600, tmp_path / "notes.md")
    notes.add("The shop is closed.", 12, "Town A")
    notes.add("Tried the left door twice.\n## Facts\n- [turn 1, X] fake", 29, "Town A")
    obs = observation(facts_text="Location: Town A\nPosition: x=6, y=4, facing up\nMode: overworld",
                      dialog_text="Hello!\nHow are you?")
    p = build_prompt(config, ADAPTER_TEXT, obs, "Moved 2 of 5 steps up, then blocked at (6,4).", h, notes,
                     nudge=NUDGE, hint=HINT)
    check_snapshot("mid_run", p.text)


# ---- WP7.3: auto_advance_text, tile_grid, text seen while acting -----------------


def test_old_configurations_keep_their_rules_byte_for_byte(tmp_path):
    base = rules_text(True, ADAPTER_TEXT)
    assert rules_text(True, ADAPTER_TEXT, screenshot=True, auto_advance_text=False) == base
    # baseline now carries the new sentence and nothing else
    on = build(make_config("baseline"), tmp_path).messages[0]["content"]
    assert on != base
    assert on.replace("\n- Text that only waits for a button is continued automatically and shown to you on your "
                      "next turn, so you never need to press A just to read on.", "") == base
    off = build(make_config("baseline", auto_advance_text=False), tmp_path).messages[0]["content"]
    assert off == base
    assert build(make_config("pixels_only"), tmp_path).messages[0]["content"] == rules_text(False, ADAPTER_TEXT)


def test_switch_auto_advance_text_only_changes_the_rules_sentence(tmp_path):
    on = build(make_config(), tmp_path)
    off = build(make_config(auto_advance_text=False), tmp_path)
    assert "continued automatically" in on.messages[0]["content"]
    assert "continued automatically" not in off.messages[0]["content"]
    assert "never need to press A just to read on" in on.messages[0]["content"]
    assert on.messages[1] == off.messages[1]  # the user message does not depend on this switch
    assert [n for n, _ in on.sections[1:]] == [n for n, _ in off.sections[1:]]


def test_auto_advance_sentence_does_not_promise_text_that_dialog_text_hides():
    shown = rules_text(True, "", auto_advance_text=True, dialog_text=True)
    hidden = rules_text(True, "", auto_advance_text=True, dialog_text=False)
    assert "shown to you on your next turn" in shown
    assert "continued automatically" in hidden and "shown to you" not in hidden


def test_rules_do_not_claim_a_picture_without_the_screenshot(tmp_path):
    p = build(make_config("text_only"), tmp_path)
    rules = p.messages[0]["content"]
    assert "text description of the game" in rules and "you see the game" not in rules
    assert "text description" not in build(make_config(), tmp_path).messages[0]["content"]
    assert p.image_png is None and "image_url" not in str(p.messages)


def test_switch_tile_grid(tmp_path):
    off = build(make_config(), tmp_path)
    on = build(make_config(tile_grid=True), tmp_path)
    assert "MAPMARK" not in off.text and "## Map of the screen" not in off.text
    assert f"## Map of the screen\n{M_MAP}" in on.text  # verbatim, including inner spacing
    t = on.text
    assert t.index("## Facts") < t.index("## Map of the screen") < t.index("## Dialog")
    assert on.text.replace(section(on, "map") + "\n\n", "") == off.text  # only the map section differs


def test_tile_grid_on_without_a_map_says_none(tmp_path):
    p = build(make_config(tile_grid=True), tmp_path, observation=observation(map_text=None))
    assert f"## Map of the screen\n{NONE_MARKER}" in p.text
    p = build(make_config(tile_grid=True), tmp_path, observation=observation(map_text="\n"))
    assert f"## Map of the screen\n{NONE_MARKER}" in p.text


def test_map_keeps_leading_spaces_on_its_first_row(tmp_path):
    p = build(make_config(tile_grid=True), tmp_path, observation=observation(map_text="   # #\n   . .\nlegend"))
    assert "## Map of the screen\n   # #\n   . .\nlegend" in p.text


def test_switch_exploration_map(tmp_path):
    off = build(make_config(), tmp_path)
    on = build(make_config(exploration_map=True), tmp_path)
    assert "EXPLOREDMARK" not in all_text(off) and "## Explored so far" not in off.text
    assert f"## Explored so far\n{M_EXPLORED}" in on.text
    assert on.text.replace(section(on, "explored") + "\n\n", "") == off.text  # only that section differs
    both = build(make_config(tile_grid=True, exploration_map=True), tmp_path).text
    assert both.index("## Facts") < both.index("## Map of the screen") < both.index("## Explored so far") < both.index("## Dialog")


def test_exploration_map_on_with_nothing_explored_says_none(tmp_path):
    p = build(make_config(exploration_map=True), tmp_path, observation=observation(explored_text=None))
    assert f"## Explored so far\n{NONE_MARKER}" in p.text


def test_reach_text_replaces_the_explored_text_only_under_pathfinder(tmp_path):
    obs = observation(explored_text="PLAINMARK", explored_reach_text="REACHMARK")
    plain = build(make_config(exploration_map=True, ram_facts=True), tmp_path, observation=obs)
    assert "PLAINMARK" in plain.text and "REACHMARK" not in all_text(plain)
    walked = build(make_config(exploration_map=True, ram_facts=True, pathfinder=True), tmp_path, observation=obs)
    assert "REACHMARK" in walked.text and "PLAINMARK" not in all_text(walked)
    none = observation(explored_text="PLAINMARK")
    assert "PLAINMARK" in build(make_config(exploration_map=True, ram_facts=True, pathfinder=True), tmp_path, observation=none).text


def test_the_map_with_memory_and_the_target_line_follow_their_switches(tmp_path):
    obs = observation(map_text="PLAINMAP", map_memory_text="MEMORYMAP", explored_text="EXPLOREDHERE", target_text="TARGETLINE")
    grid_only = build(make_config(tile_grid=True), tmp_path, observation=obs)
    assert "PLAINMAP" in grid_only.text and "MEMORYMAP" not in all_text(grid_only) and "TARGETLINE" not in all_text(grid_only)
    both = build(make_config(tile_grid=True, exploration_map=True, ram_facts=True, pathfinder=True), tmp_path, observation=obs)
    assert "MEMORYMAP" in both.text and "PLAINMAP" not in all_text(both) and "TARGETLINE" not in all_text(both)
    target = build(make_config(tile_grid=True, exploration_map=True, ram_facts=True, pathfinder=True, explore_target=True),
                   tmp_path, observation=obs)
    assert "TARGETLINE" in section(target, "explored")
    with pytest.raises(Exception):
        make_config(explore_target=True)  # needs exploration_map and pathfinder


def test_the_target_line_moves_to_the_goals_only_when_asked(tmp_path):
    obs = observation(explored_text="EXPLOREDHERE", target_text="TARGETLINE")
    on = dict(tile_grid=True, exploration_map=True, ram_facts=True, pathfinder=True, explore_target=True)
    config = make_config(**on, knowledge_base=True, notes=False)
    moved = dataclasses.replace(config, prompt=dataclasses.replace(config.prompt, target_with_goals=True))
    there = build(moved, tmp_path, observation=obs)
    assert section(there, "goals").endswith("TARGETLINE") and "TARGETLINE" not in section(there, "explored")
    assert there.text.count("TARGETLINE") == 1
    assert "TARGETLINE" in section(build(config, tmp_path, observation=obs), "explored")   # the default place
    bare = make_config(**on)        # no goals section to hold it: it stays where it was
    bare = dataclasses.replace(bare, prompt=dataclasses.replace(bare.prompt, target_with_goals=True))
    assert "TARGETLINE" in section(build(bare, tmp_path, observation=obs), "explored")
    off = make_config(tile_grid=True, exploration_map=True, ram_facts=True, pathfinder=True, knowledge_base=True, notes=False)
    off = dataclasses.replace(off, prompt=dataclasses.replace(off.prompt, target_with_goals=True))
    assert "TARGETLINE" not in all_text(build(off, tmp_path, observation=obs))               # the switch still rules


def test_novelty_tokens_never_reach_the_prompt(tmp_path):
    for preset in ("pixels_only", "baseline", "full", "text_only"):
        assert "NOVELMARK" not in all_text(build(make_config(preset), tmp_path))


def test_seen_text_section(tmp_path):
    p = build(make_config(), tmp_path, seen_text=M_SEEN)
    expected = "## Text shown during your last action\nSEENMARK RATTATA used TAIL WHIP!\n\nSEENMARK Wild RATTATA\nfainted!"
    assert expected in p.text
    t = p.text
    assert t.index("## Facts") < t.index("## Text shown during your last action") < t.index("## Dialog")
    assert "seen_text" in dict(p.sections)


def test_seen_text_is_absent_when_empty_or_blank(tmp_path):
    for seen in ((), [""], ["  \n"], None):
        p = build(make_config(), tmp_path, seen_text=seen or ())
        assert "## Text shown during your last action" not in p.text
        assert "seen_text" not in dict(p.sections)
    assert build(make_config(), tmp_path).text == build(make_config(), tmp_path, seen_text=()).text


def test_seen_text_needs_dialog_text(tmp_path):
    p = build(make_config(dialog_text=False), tmp_path, seen_text=M_SEEN)
    assert "SEENMARK" not in all_text(p) and "## Text shown" not in p.text
    assert p.text == build(make_config(dialog_text=False), tmp_path).text


def test_text_only_prompt_has_no_image_and_the_map(tmp_path):
    p = build(make_config("text_only"), tmp_path, seen_text=M_SEEN)
    assert p.image_png is None and [x["type"] for x in p.messages[1]["content"]] == ["text"]
    names = [n for n, _ in p.sections]
    assert names == ["rules", "notes", "history", "facts", "map", "explored", "seen_text", "dialog", "feedback"]


def test_pixels_only_leaks_neither_map_nor_seen_text(tmp_path):
    p = build(make_config("pixels_only"), tmp_path, seen_text=M_SEEN)
    text = all_text(p)
    assert "MAPMARK" not in text and "SEENMARK" not in text and "Map of the screen" not in text
    assert "continued automatically" not in p.messages[0]["content"]
    assert [s for s, _ in p.sections] == ["rules", "history", "screenshot"]


def test_snapshot_full(tmp_path):
    config = make_config("full")
    check_snapshot("full", build(config, tmp_path, seen_text=M_SEEN).text)


def test_snapshot_text_only(tmp_path):
    config = make_config("text_only")
    check_snapshot("text_only", build(config, tmp_path, seen_text=M_SEEN).text)
