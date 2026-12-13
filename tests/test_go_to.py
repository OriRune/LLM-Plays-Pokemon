"""WP7.8: ``go_to``, a walk to a place the model knows by name; the reminder that the walk
actions exist after being blocked often; the line under the side goals after a turn that showed text.

Without the ROM: the reply parser and its forms in the history and the log, the name matching and
the exit-chain search on a made-up memory, the exit choice on a map drawn as text (a ledge in the
way), the old sidecar format and the real one from a run, the reminder rule and its place in the
loop and the summary, the prompt lines (snapshots) and that nothing changes with the switch off.

With the ROM (``rom``): walks through ``Gen3Adapter.act`` from a checkpoint of a real run
(``tests/fixtures/places/``, Viridian City after about 1,900 turns): to the Pokémon Center and the
Mart, to Viridian Forest and back to the Center over Route 2 in several acts, a name never visited,
an exit no walk can reach, a walk cut by wild battles and sent again; the memory learning the way
from a fresh state; and a trial with go_to items that ``python -m harness replay`` reproduces.
"""
from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path

import pytest

from harness.core.interfaces import ActResult, Button, GoTo, Press, WalkTo
from harness.core.memory import History, HistoryEntry, KnowledgeBase
from harness.core.prompt import EXPLORED_WALK_LINE, SIDE_GOALS_DONE_LINE, build_prompt, rules_text, walk_reminder_text
from harness.core.reply import (
    REPLY_SCHEMA,
    InvalidReply,
    action_from_json,
    action_json,
    actions_text,
    parse_reply,
    reply_schema,
    retry_message,
)
from harness.core.runlog import TurnRecord, read_trial
from harness.core.stuck import WalkReminder
from harness.gen3.actions import GoRun, _go_phrase, choose_exit
from harness.gen3.explore import Exit, Explorer, MapMemory
from harness.gen3.places import Link, PlaceGuide, fold
from tests.test_knowledge import build_kb, kb_config, sample_kb
from tests.test_loop import ScriptedModel, reply, run
from tests.test_pathfind import TextTerrain
from tests.test_prompt import ADAPTER_TEXT, build, check_snapshot, make_config, observation

ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"
PLACES = ROOT / "tests" / "fixtures" / "places"
RUN_STATE = PLACES / "viridian_run.state"


def body(actions):
    return json.dumps({"reasoning": "go", "actions": actions})


# --- The reply ----------------------------------------------------------------------------

def test_go_to_is_parsed_only_with_the_pathfinder_and_counts_as_one_press():
    parsed = parse_reply(body([{"go_to": "  Pokémon   Center 1F "}, {"button": "A"}]), pathfinder=True)
    assert parsed.presses == (GoTo("Pokémon Center 1F"), Press(Button.A))
    with pytest.raises(InvalidReply) as err:
        parse_reply(body([{"go_to": "Mart"}]))
    assert err.value.reason == "missing_field"
    for bad in ("", "   ", 3, None, ["Mart"]):
        with pytest.raises(InvalidReply) as err:
            parse_reply(body([{"go_to": bad}]), pathfinder=True)
        assert err.value.reason == "bad_type" and "go_to must be the name of a place" in err.value.message
    with pytest.raises(InvalidReply) as err:
        parse_reply(body([{"go_to": "Mart", "count": 2}]), pathfinder=True)
    assert err.value.reason == "extra_field"
    ok = [{"button": "UP", "count": 11}, {"go_to": "Mart"}]
    assert len(parse_reply(body(ok), pathfinder=True).presses) == 2
    over = parse_reply(body(ok + [{"go_to": "Mart"}]), pathfinder=True)  # 13: the last go_to is left out (WP8.15)
    assert len(over.presses) == 2 and over.presses_cut == (13, 12)


def test_schema_and_retry_message_name_go_to_only_with_the_switch():
    assert reply_schema(pathfinder=False) is REPLY_SCHEMA
    items = reply_schema(pathfinder=True)["properties"]["actions"]["items"]["anyOf"]
    assert items[2]["required"] == ["go_to"] and items[2]["properties"]["go_to"]["type"] == "string"
    error = InvalidReply("not_json", "x")
    assert '{"go_to": "name"}' in retry_message(error, pathfinder=True) and "go_to" not in retry_message(error)


def test_go_to_as_text_and_json_and_in_the_turn_log():
    acts = (GoTo("Mart"), WalkTo(3, 4), Press(Button.UP, 3))
    assert actions_text(acts) == 'go to "Mart", walk to (3,4), UP x3'
    for a in acts + (Button.B,):
        assert action_from_json(json.loads(json.dumps(action_json(a))), "x") == a
    with pytest.raises(ValueError):
        action_from_json({"go_to": 3}, "x")
    record = TurnRecord(turn=1, time="t", frame=0, mode="overworld", prompt="p", reply_raw="{}",
                        actions=(GoTo("Mart"), Press(Button.A)), presses_requested=2,
                        executed=(GoTo("Mart"),), stop_event="map_changed", feedback="f")
    data = json.loads(json.dumps(record.to_json()))
    assert data["actions"] == [{"go_to": "Mart"}, {"button": "A", "count": 1}] and data["executed"] == [{"go_to": "Mart"}]
    back = TurnRecord.from_json(data)
    assert back.actions == record.actions and back.executed == record.executed


def test_history_lines_with_go_to(tmp_path):
    config = make_config("baseline", pathfinder=True)
    h = History.from_config(config)
    h.add(HistoryEntry(1, (GoTo("Pokémon Center 1F"),), (GoTo("Pokémon Center 1F"),), "map_changed",
                       "Walked 23 steps and entered Route 2. On the way to Viridian City - Pokémon Center 1F: next "
                       "through Viridian City. Send the same go_to again to go on."))
    h.add(HistoryEntry(2, (GoTo("Mart"),), (GoTo("Mart"),), None, "Walked 18 steps and entered Viridian City - Mart."))
    lines = dict(build(config, tmp_path, history=h).sections)["history"].splitlines()[1:]
    assert lines[0].startswith('Turn 1: asked go to "Pokémon Center 1F". Ran go to "Pokémon Center 1F", stopped early (map_changed). Result: Walked 23')
    assert lines[1] == 'Turn 2: asked go to "Mart". Ran all of it. Result: Walked 18 steps and entered Viridian City - Mart.'


# --- Names and ways over a made-up memory -------------------------------------------------

def _map(key, name, w=20, h=10, visit=0, exits=None):
    m = MapMemory(key, name, w, h, visit=visit)
    m.seen = {(0, 0)}
    m.exits = dict(exits or {})
    return m


def made_up() -> Explorer:
    """Town (1.0) with a shop door, a west road edge (two tiles, one used) and an unused door; the
    shop (2.0) came in from the town; the road (1.1) came in from the town by an old-style record
    (name only) and has a used edge to a cave (3.0, recorded by name only); the cave has no way
    back that was used; Far Town (4.0) was visited but no exit is known to lead there."""
    e = Explorer()
    e.maps = {
        "1.0": _map("1.0", "Town", visit=5, exits={
            (5, 5): Exit("door", used=True, leads_to="Town - Shop", leads_key="2.0"),
            (0, 3): Exit("edge", "left", used=True, leads_to="Road", leads_key="1.1"),
            (0, 4): Exit("edge", "left"),
            (8, 5): Exit("door"),
        }),
        "2.0": _map("2.0", "Town - Shop", visit=6, exits={(3, 7): Exit("mat", "down", came_from="Town", came_key="1.0")}),
        "1.1": _map("1.1", "Road", visit=3, exits={
            (19, 3): Exit("edge", "right", came_from="Town"),
            (10, 0): Exit("edge", "up", used=True, leads_to="Cave"),
        }),
        "3.0": _map("3.0", "Cave", visit=4, exits={(4, 9): Exit("stairs", "down")}),
        "4.0": _map("4.0", "Far Town - Pokémon Center", visit=1),
    }
    e.visits = 6
    return e


def test_links_follow_recorded_exits_by_key_or_by_a_unique_name():
    g = PlaceGuide(made_up())
    town = g.links_of("1.0")
    assert [(link.dest, link.kind, link.tiles) for link in town] == [("1.1", "edge", ((0, 3), (0, 4))), ("2.0", "door", ((5, 5),))]
    assert town[0].label == "west edge at y=3..4" and town[1].label == "door (5,5)"
    assert [(link.dest, link.tiles) for link in g.links_of("1.1")] == [("3.0", ((10, 0),)), ("1.0", ((19, 3),))]
    assert g.links_of("3.0") == [] and g.links_of("9.9") == []       # never used: never followed
    # a name two maps share is not a known way
    e = made_up()
    e.maps["5.0"] = _map("5.0", "Cave")
    assert [link.dest for link in PlaceGuide(e).links_of("1.1")] == ["1.0"]


def test_names_match_exactly_else_by_a_unique_part():
    g = PlaceGuide(made_up())
    r = g.resolve("SHOP", "1.0")             # the short form in the same town, any case
    assert (r.outcome, r.goal, [(h, link.dest) for h, link in r.options]) == ("go", "Town - Shop", [(1, "2.0")])
    r = g.resolve("town", "2.0")             # exact wins over a part of "Town - Shop"
    assert (r.outcome, r.goal) == ("go", "Town")
    r = g.resolve("cav", "1.0")              # a part, of one name only
    assert (r.outcome, r.goal, [(h, link.dest) for h, link in r.options]) == ("go", "Cave", [(2, "1.1")])
    assert g.resolve("Pokemon", "1.0").goal == "Far Town - Pokémon Center"       # accents do not matter
    assert g.resolve("o", "1.0").outcome == "ambiguous"
    assert g.resolve("o", "1.0").names == ["Far Town - Pokémon Center", "Road", "Town", "Town - Shop"]   # WP7.49
    assert g.resolve("Town", "1.0").outcome == "here"
    assert fold("  Pokémon   CENTER ") == "pokemon center"


def test_unknown_names_list_the_places_that_would_work_nearest_first():
    g = PlaceGuide(made_up())
    r = g.resolve("Lighthouse", "2.0")
    assert r.outcome == "unknown" and r.names == ["Town", "Road", "Cave"]       # Far Town: no known way
    r = g.resolve("Lighthouse", "1.0")
    assert r.names == ["Town - Shop", "Road", "Cave"]     # one exit each, the latest visited first (WP7.49: full)


def test_no_known_way_and_the_chain_of_exits():
    g = PlaceGuide(made_up())
    assert g.resolve("Far Town", "1.0").outcome == "no_route"
    assert g.resolve("Shop", "3.0").outcome == "no_route"                         # nothing used leaves the cave
    r = g.resolve("Cave", "2.0")
    assert [(h, link.dest, link.kind) for h, link in r.options] == [(3, "1.0", "mat")]
    assert g.next_place("1.0", r.goal_keys) == (2, "Road")
    assert g.next_place("1.1", r.goal_keys) == (1, "Cave")
    assert g.next_place("3.0", frozenset({"2.0"})) is None


def test_the_shorter_chain_wins():
    e = made_up()
    e.maps["1.0"].exits[(8, 5)] = Exit("door", used=True, leads_to="Cave", leads_key="3.0")
    r = PlaceGuide(e).resolve("Cave", "1.0")
    assert [(h, link.dest) for h, link in r.options] == [(1, "3.0")]       # never the longer one


def test_exit_records_of_old_memories_still_load():
    old = Exit.from_json(["door", None, True, "Viridian City - Mart", None])
    assert (old.leads_to, old.leads_key, old.came_key) == ("Viridian City - Mart", None, None)
    new = Exit("edge", "up", True, "Route 2", "Route 2", "3.20", "3.20")
    assert Exit.from_json(json.loads(json.dumps(new.to_json()))) == new


def test_the_real_sidecar_of_a_long_run_loads_and_names_its_ways():
    data = json.loads((PLACES / "viridian_run.state.adapter.json").read_text(encoding="utf-8"))
    e = Explorer()
    e.merge_json(data["exploration"])
    g = PlaceGuide(e)
    assert all(ex.leads_key is None and ex.came_key is None for m in e.maps.values() for ex in m.exits.values())
    r = g.resolve("pokemon center", "3.1")
    assert (r.outcome, r.goal, r.options[0][1].tiles) == ("go", "Viridian City - Pokémon Center 1F", ((26, 26),))
    r = g.resolve("Viridian Forest", "5.4")              # from inside the Center
    assert [h for h, _ in r.options] == [4] and g.next_place("3.1", r.goal_keys) == (3, "Route 2")
    assert g.resolve("Cerulean City", "3.1").outcome == "unknown"
    # saved again, the memory is the same
    again = Explorer()
    again.merge_json(e.to_json())
    assert again.to_json() == e.to_json()


# --- The exit to walk to ------------------------------------------------------------------

def _link(dest, kind, tiles, direction=None):
    return Link("0.0", dest, kind, direction, tuple(tiles), kind)


def test_an_exit_behind_a_ledge_is_never_walked_to_and_another_way_is_taken():
    # the door at the top can only be reached by climbing the ledge row: no walk goes up a ledge
    t = TextTerrain(["#D###",
                     "#...#",
                     "#vvv#",
                     "#.@.#",
                     "#...#"])
    up = _link("1.0", "door", [(1, 0)])
    assert choose_exit(t, t.start(), 3, [(1, up)]) is None
    # a longer chain whose exit can be reached is taken instead
    side = _link("2.0", "edge", [(3, 4), (1, 4)], "down")
    hops, steps, link, tile = choose_exit(t, t.start(), 3, [(1, up), (2, side)])
    assert (hops, link.dest, tile) == (2, "2.0", (3, 4)) and steps == 2
    # an edge tile with someone standing on it is not one to stand on
    t = TextTerrain(["#.#",
                     "#@#",
                     "#P#"])
    assert choose_exit(t, t.start(), 3, [(1, _link("2.0", "edge", [(1, 2)], "down"))]) is None


def test_phrases_for_the_refusals():
    def phrase(**fields):
        return _go_phrase(GoRun(0, 0, None, place="Mart", ended="refused", **fields))
    assert phrase(outcome="unknown", names=["Shop", "Road"]) == '"Mart" is not a place you have been to; places you can go to: Shop, Road'
    assert phrase(outcome="ambiguous", names=["Route 1", "Route 2", "Route 22"]) == '"Mart" could mean Route 1, Route 2 or Route 22; send one of these names'
    assert phrase(outcome="no_route", goal="Mart") == "no way to Mart is known from here: go_to only follows exits whose other end you know (ones you went through or came out of) and the ground between them"
    assert phrase(outcome="no_route", goal="Mart", route_why="no exits you have used join this place to Mart: you went "
                  "between them some other way, such as Fly or a boat, and go_to only follows exits and the ground "
                  "between them").endswith("such as Fly or a boat, and go_to only follows exits and the ground between them")
    assert phrase(outcome="no_places") == 'could not go to "Mart": no places are known here'


# --- The prompt ---------------------------------------------------------------------------

def test_rules_explain_go_to_next_to_walk_to_and_the_example_is_valid():
    on = rules_text(False, ADAPTER_TEXT, pathfinder=True)
    assert on.index('{"walk_to": [x, y]}') < on.index('{"go_to": "name"}')
    example = next(line for line in on.splitlines() if line.startswith("{") and '"go_to"' in line)
    assert parse_reply(example, pathfinder=True).presses == (GoTo("Inn"),)
    assert "go_to" not in rules_text(False, ADAPTER_TEXT)


def test_the_explored_area_says_places_and_tiles_can_be_walked_to(tmp_path):
    p = build(make_config("full", pathfinder=True), tmp_path)
    explored = dict(p.sections)["explored"]
    assert explored.endswith("\n" + EXPLORED_WALK_LINE)
    assert EXPLORED_WALK_LINE not in build(make_config("full"), tmp_path).text
    none = build(make_config("full", pathfinder=True), tmp_path, observation=observation(explored_text=None))
    assert dict(none.sections)["explored"] == "## Explored so far\n(none)"
    check_snapshot("go_to_full", p.text)


def test_with_the_switch_off_nothing_of_this_is_built(tmp_path):
    for preset in ("baseline", "full"):
        config = make_config(preset)
        plain = build(config, tmp_path)
        assert plain.text == build(config, tmp_path, blocked_turns=(4, 5)).text
        assert "go_to" not in plain.text and "walk_to" not in plain.text
    with pytest.raises(InvalidReply):
        parse_reply(body([{"go_to": "Mart"}]))


def test_the_walk_reminder_is_a_notice_with_the_pathfinder_and_loop_detection(tmp_path):
    config = make_config("baseline", pathfinder=True)
    p = build(config, tmp_path, blocked_turns=(3, 5))
    line = walk_reminder_text(3, 5)
    assert line == ('You were blocked on 3 of your last 5 turns. A walk finds the way around by itself: '
                    '{"walk_to": [x, y]} for a tile, {"go_to": "name"} for a place you know.')
    assert dict(p.sections)["nudge"] == "## Notice\n" + line
    both = build(config, tmp_path, blocked_turns=(4, 5), nudge="You have been here before.")
    assert dict(both.sections)["nudge"] == "## Notice\nYou have been here before. " + walk_reminder_text(4, 5)
    quiet = make_config("baseline", pathfinder=True, loop_detection=False)
    assert "nudge" not in dict(build(quiet, tmp_path, blocked_turns=(3, 5)).sections)


def test_the_side_goal_line_after_a_turn_that_showed_text():
    config = kb_config(side_goals=True)
    kb = sample_kb()
    kb.apply(None, [], turn=10, side_goals=["Read the sign at (28,44)"])
    shown = build_kb(config, None, knowledge=kb, seen_text=("ANTIDOTE cures poison.",))
    section = dict(shown.sections)["side_goals"]
    assert section.endswith("- Read the sign at (28,44)\n" + SIDE_GOALS_DONE_LINE)
    assert SIDE_GOALS_DONE_LINE == 'If your last action finished one of these, send "side_goals" again without it.'
    assert SIDE_GOALS_DONE_LINE not in build_kb(config, None, knowledge=kb).text                 # no text: no line
    assert SIDE_GOALS_DONE_LINE not in build_kb(config, None, knowledge=sample_kb(), seen_text=("x",)).text   # empty list
    assert SIDE_GOALS_DONE_LINE not in build_kb(kb_config(), None, knowledge=kb, seen_text=("x",)).text  # switch off
    check_snapshot("side_goals_done", shown.text)


# --- The reminder rule --------------------------------------------------------------------

def test_the_reminder_rule():
    w = WalkReminder()
    fired = []
    events = ["blocked", None, "blocked", "blocked", "blocked", "blocked", "blocked", "blocked", "blocked", None, None,
              None, None, "blocked"]
    for turn, event in enumerate(events, start=1):
        got = w.check(turn)
        if got:
            fired.append((turn, got))
        w.played(event)
    # turn 5 is the first with 3 of the last 4 blocked; then every 5 turns while it holds
    assert fired == [(5, (3, 4)), (10, (5, 5))]
    assert w.fired == 2


def test_the_loop_reminds_logs_and_counts_it(tmp_path):
    left = reply([{"button": "LEFT"}])                   # the corridor's wall: every turn ends blocked
    overrides = {"help": {"preset": "baseline", "pathfinder": True}}
    result, _, model, trial = run(tmp_path, [left], budget=9, pass_milestone=None, overrides=overrides)
    records = read_trial(trial.turns_path.parent).records
    assert [r.turn for r in records if "walk_reminder" in r.extra] == [4, 9]
    assert records[3].extra["walk_reminder"] == {"blocked": 3, "of": 3, "shown": True}
    assert walk_reminder_text(3, 3) in records[3].prompt and walk_reminder_text(3, 3) not in records[2].prompt
    assert result.stuck["walk_reminders"] == 2
    # without the pathfinder the rule still runs and is logged, but nothing is shown
    result, _, _, trial = run(tmp_path / "off", [left], budget=5, pass_milestone=None)
    records = read_trial(trial.turns_path.parent).records
    assert records[3].extra["walk_reminder"]["shown"] is False and "A walk finds the way" not in records[3].prompt
    assert result.stuck["walk_reminders"] == 0


# --- On the real game ---------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


def from_run(adapter, tmp_path):
    """The real run's checkpoint (Viridian City, (25,15)), with its exploration memory and the
    party healed (it was poisoned at 10 HP: walks would faint it)."""
    shutil.copy(RUN_STATE, tmp_path / "run.state")
    shutil.copy(PLACES / "viridian_run.state.adapter.json", tmp_path / "run.state.adapter.json")
    adapter.explorer.reset()
    adapter.load_checkpoint(tmp_path / "run.state")
    adapter.observe()
    adapter.operator_command("heal")


def where(adapter):
    facts, _ = adapter.executor.facts()
    return facts.location, (facts.snapshot.x, facts.snapshot.y), facts.mode


def run_away(adapter):
    for _ in range(10):
        if where(adapter)[2] != "battle":
            return
        adapter.act([Press(Button.RIGHT), Press(Button.DOWN), Press(Button.A)], auto_advance_text=True)


@pytest.mark.rom
def test_rom_to_the_center_and_the_mart(adapter, tmp_path):
    from_run(adapter, tmp_path)
    r = adapter.act([GoTo("Pokemon Center")])
    assert r.feedback == "Walked 19 steps and entered Viridian City - Pokémon Center 1F."
    assert r.stop_event is None and r.executed == (GoTo("Pokemon Center"),) and r.requested == 1
    assert where(adapter) == ("Viridian City - Pokémon Center 1F", (7, 8), "overworld")
    (w,) = r.details["walks"]
    assert (w["exit"], w["reached"], w["steps"], w["presses"]) == ("door (26,26)", True, 19, 20)   # the door press is no step
    r = adapter.act([GoTo("Viridian City"), Press(Button.UP)])
    assert r.feedback == ("Entered Viridian City. The place changed after the go_to, so the action you sent after it "
                          "was not run.") and r.stop_event == "map_changed"   # WP7.48
    assert r.executed == (GoTo("Viridian City"),)            # a new place: the UP after it is not run
    r = adapter.act([GoTo("mart")])
    assert r.feedback == "Walked 17 steps and entered Viridian City - Mart."
    assert where(adapter)[:2] == ("Viridian City - Mart", (4, 7))
    # the memory now records the keys with the names
    assert adapter.explorer.maps["3.1"].exits[(36, 19)].leads_key == "5.3"


@pytest.mark.rom
def test_rom_to_the_forest_and_back_over_route_2(adapter, tmp_path):
    from_run(adapter, tmp_path)
    lines = []
    for _ in range(3):
        r = adapter.act([GoTo("Viridian Forest")], auto_advance_text=True)
        lines.append((r.feedback, r.stop_event))
    assert lines == [
        # WP7.55: Route 2 is spoken of as parts once the strip behind its Cut trees has been seen
        ("Walked 19 steps and entered Route 2 (south-west part). On the way to Viridian Forest: next through Route 2 - "
         "Viridian Forest South Entrance. Send the same go_to again to go on.", "map_changed"),   # WP7.49: the full label
        # 43 since WP7.20: the plan keeps off people not yet loaded (51 before: it ran into one and planned again)
        ("Walked 43 steps and entered Route 2 - Viridian Forest South Entrance. Viridian Forest is through the next "
         "exit: send the same go_to again to go on.", "map_changed"),
        ("Walked 8 steps and entered Viridian Forest.", None),
    ]
    assert where(adapter) == ("Viridian Forest", (29, 62), "overworld")
    lines = []
    for _ in range(4):
        r = adapter.act([GoTo("Pokémon Center")], auto_advance_text=True)
        lines.append((r.feedback, r.stop_event))
    assert lines == [
        ("Entered Route 2 - Viridian Forest South Entrance. On the way to Viridian City - Pokémon "
         "Center 1F: next through Route 2 (south-west part). Send the same go_to again to go on.", "map_changed"),
        ("Walked 8 steps and entered Route 2 (south-west part). On the way to Viridian City - Pokémon Center 1F: next through Viridian "
         "City. Send the same go_to again to go on.", "map_changed"),
        # WP7.34: a walk says which ledges it jumped (Route 2's, going south)
        ("Walked 28 steps and entered Viridian City. Viridian City - Pokémon Center 1F is through the next exit: send "
         "the same go_to "
         "again to go on. On the way you jumped down the ledges at (5,55) and (5,70) in Route 2: a ledge can only be jumped "
         "down from above.", "map_changed"),
        ("Walked 34 steps and entered Viridian City - Pokémon Center 1F.", None),
    ]


@pytest.mark.rom
def test_rom_names_that_cannot_be_used_press_nothing(adapter, tmp_path):
    from_run(adapter, tmp_path)
    before = adapter.bridge.state_bytes()
    r = adapter.act([GoTo("Cerulean City"), Press(Button.A)])
    # up to 20 names since WP8.19 (8 before, which left out Pallet Town and the lab)
    assert r.feedback == ('"Cerulean City" is not a place you have been to; places you can go to: Route 2, Viridian City - '
                          'Pokémon Center 1F, Viridian City - House, Viridian City - School, Viridian City - Mart, Route 1, '
                          'Route 22, Route 2 - Viridian Forest South Entrance, Pallet Town, '
                          "Viridian Forest, Pallet Town - Professor Oak's Lab, Pallet Town - Rival's House. "
                          "The action you sent after it was not run either.")   # WP7.48; WP7.49: full labels
    assert r.stop_event == "walk_failed" and r.executed == (GoTo("Cerulean City"),)
    r = adapter.act([GoTo("Route")])
    assert r.feedback == ('"Route" could mean Route 1, Route 2, Route 2 (south-east part), Route 2 (south-west part), '
                          'Route 2 - Viridian Forest South Entrance or Route 22; send one of these names.')   # parts: WP7.55
    assert r.stop_event == "walk_failed" and r.details["walks"][0]["presses"] == 0
    r = adapter.act([GoTo("viridian city"), Press(Button.A)])
    assert r.feedback.startswith("You are already in Viridian City, then ") and r.executed == (GoTo("viridian city"), Button.A)
    assert where(adapter)[1] == (25, 15)
    assert len(before) > 0


@pytest.mark.rom
def test_rom_an_exit_no_walk_can_reach(adapter, tmp_path):
    # Route 1 from its south end; the memory says (as if seen from the far side) that the west
    # edge at (5,37), which no walk from here reaches, leads to a hidden place
    adapter.bridge.load_state(STATES / "fx_route1_overworld.state")
    adapter.explorer.reset()
    adapter.explorer.forget_position()
    adapter.executor.settled, adapter.executor.last_settle = False, None
    adapter.observe()
    adapter.explorer.maps["3.19"].exits[(5, 37)] = Exit("edge", "left", True, "Hidden Place", None, "99.0")
    adapter.explorer.maps["99.0"] = _map("99.0", "Hidden Place")
    r = adapter.act([GoTo("Hidden Place")])
    assert r.feedback == ("No way was found from here to the west edge at y=37, toward Hidden Place: nothing on this "
                          "map connects it to where you are.")
    assert r.stop_event == "walk_failed" and where(adapter)[1] == (12, 39) and r.details["walks"][0]["presses"] == 0


@pytest.mark.rom
def test_rom_a_walk_cut_by_battles_is_sent_again(adapter, tmp_path):
    from_run(adapter, tmp_path)
    lines = []
    for _ in range(8):
        r = adapter.act([GoTo("Pallet Town")], auto_advance_text=True)
        lines.append((r.feedback, r.stop_event))
        if r.details["walks"][0]["reached"]:
            break
        run_away(adapter)
    assert lines[0] == ("Walked 28 steps and entered Route 1. Pallet Town is through the next exit: send the same "
                        "go_to again to go on.", "map_changed")
    battles = [line for line in lines if "then a battle started" in line[0]]
    assert battles and all(event == "mode_changed" for _, event in battles)
    assert battles[0][0].startswith("Walked 27 of 39 steps toward Pallet Town, then a battle started (wild Pidgey Lv 3).")
    assert lines[-1] == ("Walked 12 steps and entered Pallet Town. On the way you jumped down the ledge at (12,31) in Route 1: "
                         "it can only be jumped down from above.", None)
    assert where(adapter)[0] == "Pallet Town"


@pytest.mark.rom
def test_rom_a_fresh_memory_learns_the_way_and_uses_it(adapter):
    adapter.bridge.load_state(STATES / "s5_viridian_pokedex.state")
    adapter.explorer.reset()
    adapter.explorer.forget_position()
    adapter.executor.settled, adapter.executor.last_settle = False, None
    adapter.observe()
    r = adapter.act([GoTo("Pokémon Center")])
    assert r.feedback.startswith('"Pokémon Center" is not a place you have been to') and r.stop_event == "walk_failed"
    r = adapter.act([Press(Button.UP, 2)])                  # two tiles south of the door: in
    assert where(adapter)[0] == "Viridian City - Pokémon Center 1F"
    assert adapter.explorer.maps["3.1"].exits[(26, 26)].leads_key == "5.4"
    r = adapter.act([GoTo("Viridian City")])
    assert r.feedback == "Entered Viridian City."
    assert adapter.explorer.maps["5.4"].exits[(7, 8)].leads_key == "3.1"
    r = adapter.act([WalkTo(30, 30)])
    r = adapter.act([GoTo("center")])
    assert r.feedback.endswith("and entered Viridian City - Pokémon Center 1F.") and r.stop_event is None


def _turn(actions):
    return json.dumps({"reasoning": "scripted", "actions": actions})


@pytest.mark.rom
def test_rom_a_trial_with_go_to_replays(tmp_path, rom_path, capsys):
    from harness.__main__ import main

    cfg = tmp_path / "cfg.toml"
    cfg.write_text(
        f'[model]\nname = "goer"\n'
        f'[run]\nrom_path = "{rom_path}"\nruns_dir = "{tmp_path / "runs"}"\nscenario = "s5"\ntrials = 1\n'
        'base_seed = 3\nmax_idle_frames = 0\ncheckpoint_interval = 50\n'
        '[help]\npreset = "full"\npathfinder = true\n'
    )
    script = [
        _turn([{"go_to": "Pokemon Center"}]),
        _turn([{"button": "UP", "count": 2}]),
        _turn([{"go_to": "Viridian City"}]),
        _turn([{"walk_to": [30, 30]}]),
        _turn([{"go_to": "Center"}, {"button": "A"}]),
        _turn([{"go_to": "Nowhere"}]),
    ]
    model = ScriptedModel(script)
    assert main(["run", str(cfg), "--budget", "6"], model_factory=lambda c: model) == 0, capsys.readouterr().err
    run_dir = max((p for p in (tmp_path / "runs").iterdir() if p.is_dir()), key=lambda p: p.name)
    recs = read_trial(run_dir / "trial_1").records
    assert recs[0].stop_event == "walk_failed" and recs[0].executed == (GoTo("Pokemon Center"),)
    assert recs[2].feedback == "Entered Viridian City."
    assert recs[4].stop_event == "map_changed" and recs[4].executed == (GoTo("Center"),)
    assert recs[5].feedback.startswith('"Nowhere" is not a place you have been to; places you can go to: Viridian City')
    assert EXPLORED_WALK_LINE in recs[3].prompt and '{"go_to": "name"}' in recs[0].prompt
    capsys.readouterr()
    assert main(["replay", str(run_dir / "trial_1")]) == 0
    assert "Trial reproduces: 6 turns replayed" in capsys.readouterr().out
