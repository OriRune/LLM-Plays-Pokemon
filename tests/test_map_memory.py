"""WP7.13: who the player is, the memory on the text map, a map that needs no counting, the
exploration target, a goal's place, and the door named after it was gone through.

Without the ROM: label renaming, the spans style and marks on made-up maps, the memory's notes and
``place_of`` on the real sidecar of the Gemma run's turn 50 (tests/fixtures/maplabels/), the target on
made-up walks, and ``tools/probe_map.py``'s questions and scoring with a fake model.

With the ROM (marked ``rom``): each item through ``Gen3Adapter.observe`` / ``act`` on real states,
with the lines pinned exactly; every pinned map was compared with the frame by eye.
"""
from __future__ import annotations

import importlib.util
import json
import random
import sys
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, WalkTo
from harness.core.memory import estimate_tokens
from harness.gen3 import tilemap as tmod
from harness.gen3.explore import Exit, Explorer, MapMemory
from harness.gen3.facts import place_label
from harness.gen3.places import PlaceGuide
from harness.gen3.tilemap import MapNotes, PersonNote, Thing, TileMap, render
from tests.test_pathfind import TextTerrain
from tests.test_tilemap import _replay

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "maplabels"
STATES = ROOT / "states" / "firered"


def _memory(name: str = "pallet_turn50") -> Explorer:
    ex = Explorer()
    ex.merge_json(json.loads((FIX / f"{name}.state.adapter.json").read_text())["exploration"])
    return ex


def _tm(rows, player, **extra) -> TileMap:
    return TileMap(map_id=(0, 0), left=0, top=0, rows=tuple(rows), player=player, facing="up",
                   under=extra.pop("under", "."), **extra)


# --- 1. who the player is -------------------------------------------------------------------

def test_place_label_says_your_house_and_renames_old_labels():
    assert place_label("Pallet Town: Player's House 2F") == "Pallet Town - your house 2F"
    assert place_label("Pallet Town - Player's House 1F") == "Pallet Town - your house 1F"     # an old label
    assert place_label("Pallet Town: Rival's House") == "Pallet Town - Rival's House"
    assert place_label("Viridian City") == "Viridian City"


def test_old_memory_loads_with_new_labels_and_old_names_still_resolve():
    raw = json.loads((FIX / "pallet_turn50.state.adapter.json").read_text())["exploration"]
    assert raw["maps"]["4.0"]["name"] == "Pallet Town - Player's House 1F"            # saved before WP7.13
    ex = _memory()
    assert ex.maps["4.0"].name == "Pallet Town - your house 1F"
    assert ex.maps["3.0"].exits[(6, 7)].leads_to == "Pallet Town - your house 1F"
    assert "- door (6,7): leads to your house 1F, used 15 times" in ex.text("3.0", 6, 8)
    guide = PlaceGuide(ex)
    for name in ("Player's House 1F", "player's house 1f", "your house 1F", "Pallet Town - Player's House 2F"):
        r = guide.resolve(name, "3.0")
        assert r.outcome == "go" and r.goal.startswith("Pallet Town - your house"), name


# --- 2. what the memory knows, on the map ---------------------------------------------------

def test_memory_notes_from_a_real_sidecar():
    notes = _memory().map_notes("3.0")
    assert notes.exits[(6, 7)] == ("to your house 1F, used 15 times", "to your house 1F")
    assert notes.exits[(15, 7)] == ("to Rival's House, used 4 times", "to Rival's House")
    assert notes.exits[(16, 13)] == ("not entered yet", "not entered yet")
    assert notes.signs[(4, 7)] == '"RED\'s house"'
    assert notes.signs[(9, 11)] == '"PALLET TOWN Shades of your..."'
    assert notes.signs[(13, 7)] == notes.signs[(5, 14)] == "not read yet"
    assert notes.people[1] == PersonNote(None, None, "not talked to yet")
    quiet = _memory().map_notes("3.0", quotes=False)
    assert quiet.signs[(4, 7)] == "read" and quiet.exits == notes.exits


def test_memory_rendering_of_pallet_town_and_the_plain_map_without_it():
    tm, _ = _replay("pallet_town")                   # s2_pallet_outdoors: the same tile as the run's turn 50
    lines = render(tm, _memory().map_notes("3.0")).splitlines()
    assert lines[-2] == ('On screen: door (6,7) to your house 1F, used 15 times, sign (4,7) "RED\'s house", '
                         'sign (13,7) not read yet, sign (9,11) "PALLET TOWN Shades of your..."')
    assert lines[-1] == ("Next to you: up (6,7) door to your house 1F (walk in), down (6,9) open, left (5,8) open, "
                         "right (7,8) open")
    plain = render(tm)
    assert plain.splitlines()[-2] == "On screen: door (6,7), sign (4,7), sign (13,7), sign (9,11)"
    assert plain.splitlines()[:-2] == lines[:-2]      # the rest is the same text
    for word in ("used", "house", '"', "not entered", "not read"):
        assert word not in plain, word


def test_way_out_and_stairs_carry_where_they_lead():
    tm = _tm(["...", ".@.", ".E."], (1, 1), under="X", press={(1, 1): "down"})
    notes = MapNotes(exits={(1, 1): ("to Pallet Town, used 3 times", "to Pallet Town")})
    assert tmod.neighbour_word(tm, "down", notes) == "way out to Pallet Town (from the exit mat you stand on)"
    assert tmod.neighbour_word(tm, "down") == "way out (from the exit mat you stand on)"
    tm = _tm(["...", ".@.", ".E."], (1, 1))
    notes = MapNotes(exits={(1, 2): ("not entered yet", "not entered yet")})
    assert tmod.neighbour_word(tm, "down", notes) == "stairs or entrance not entered yet"
    tm = _tm(["...", ".@S", "..."], (1, 1), signs={(2, 1): (frozenset(), tmod.ALL_SIDES)})
    notes = MapNotes(signs={(2, 1): '"RED\'s house"'})
    assert tmod.neighbour_word(tm, "right", notes) == 'sign "RED\'s house" (blocked; A reads it)'


# --- 3. a grid that needs no counting -------------------------------------------------------

def test_void_rows_and_columns_are_trimmed():
    tm, _ = _replay("house_1f_from_stairs")
    assert (tm.left, tm.top) == (3, -3) and tm.view == (3, 0, 12, 7)
    assert render(tm).splitlines()[1:3] == ["  3  4  5  6  7  8  9 10 11 12", "0 #  #  #  #  #  #  #  #  #  #"]
    tm, _ = _replay("bedroom")
    assert tm.view == (0, 1, 11, 8)                      # x=-1 and rows 9 to 11 were void
    tm, _ = _replay("viridian_south_entrance")
    assert tm.view is None                               # Route 1 goes on below: nothing trimmed


def test_marks_one_per_person_and_thing_and_fallback():
    people = tuple(Thing(i, 0, f"kid{i}", "person") for i in range(11))
    tm = _tm(["P" * 11 + "O", ".....@......"], (5, 1), things=people + (Thing(11, 0, "rock", "thing"),))
    marked = tmod.marks(tm)
    assert [marked[t] for t in people] == list("123456789PP")
    text = render(tm)
    assert "\n0 1  2  3  4  5  6  7  8  9  P  P  a\n" in text
    assert "1-9: people, one digit each (they block the way)\nP: more people past the ninth (they block the way)\n" in text
    assert "a: an object (blocks the way)\n" + tmod.MARKS_NOTE in text
    assert "On screen: 1 kid0 (0,0), 2 kid1 (1,0)" in text and "P kid10 (10,0), a rock (11,0)" in text
    on_level = _tm(["..", "@."], (0, 1), things=(Thing(1, 0, "girl (on another level)", "person"),))
    assert tmod.marks(on_level) == {} and "On screen: girl (on another level) (1,0)" in render(on_level)


def test_spans_style():
    tm = _tm(["##..P.D", ".@.,,O.", "~~vvX.S"], (1, 1), press={(4, 2): "down"},
             things=(Thing(4, 0, "boy", "person"), Thing(5, 1, "item ball", "thing")),
             signs={(6, 2): (tmod.SIGN_WALK_DEFAULT, tmod.ALL_SIDES)})
    lines = render(tm, style="spans").splitlines()
    assert lines[0] == "Map of the screen, one line per row y, each run of tiles with its x. You are @ at x=1, y=1, facing up."
    assert lines[1:4] == ["y0: blocked x0-1; open x2-3; 1 x4; open x5; door x6",
                          "y1: open x0; you x1; open x2; grass x3-4; a x5; open x6",
                          "y2: water x0-1; ledge down x2-3; exit mat x4; open x5; sign x6"]
    assert lines[4:9] == ["ledge down: jump down over it from above; blocked from other sides",
                          "door: walk up into it",
                          "sign: " + tmod._SIGN_LEGEND.split(": ", 1)[1],
                          "exit mat: stand on it and press DOWN",
                          "1: a person (blocks the way)"]
    assert lines[-2].startswith("On screen: 1 boy (4,0), a item ball (5,1), door (6,0), exit mat (4,2), sign (6,2)")
    assert lines[-2:] == render(tm).splitlines()[-2:]   # the lines under the map are the grid's
    with pytest.raises(ValueError):
        render(tm, style="table")


# --- 4. the exploration target --------------------------------------------------------------

class _Ways:
    """What ``Explorer.target`` reads of ``pathfind.Distances``."""

    def __init__(self, steps: dict, terrain=None, start=(0, 0)):
        self.tiles = {t: [(n, 3)] for t, n in steps.items()}
        self.terrain, self.start, self.elevation = terrain, start, 3


def test_target_nearest_ground_not_walked_by_walk():
    ex = Explorer()
    m = ex.maps["1.1"] = MapMemory("1.1", "Town", 20, 20)
    m.seen = {(x, y) for x in range(20) for y in range(10)}
    m.stood = {(1, 1), (6, 1)}                            # blocks (0,0) and (1,0) walked
    ways = _Ways({(1, 1): 0, (4, 1): 3, (11, 1): 10, (10, 6): 14, (14, 3): 13, (1, 12): 2})
    t = ex.target("1.1", 1, 1, ways)
    assert t.text == "Nearest ground you have not walked: (11,1), 10 steps (east of you)."
    assert t.tile == (11, 1) and t.steps == 10 and m.reach == set(ways.tiles)
    m.stood.add((11, 1))
    assert ex.target("1.1", 1, 1, ways).text == ("Nearest ground you have not walked: (10,6), 14 steps "
                                                 "(south-east of you).")     # (14,3)'s block is walked now
    m.stood.add((10, 6))
    assert ex.target("1.1", 1, 1, ways) is None             # (1,12) was never seen; (11,1) is walked
    m.exits[(11, 0)] = Exit("edge", "up")                   # an edge that leads on, never stood on
    ways.tiles[(11, 0)] = [(11, 3)]
    assert ex.target("1.1", 1, 1, ways).text == "Nearest ground you have not walked: (11,0), 11 steps (east of you)."
    m.exits[(11, 0)].used = True
    assert ex.target("1.1", 1, 1, ways) is None


def test_target_elsewhere_and_bearing_words():
    ex = _memory()                                         # turn 50: Pallet Town, both houses
    pallet = ex.maps["3.0"]
    pallet.reach = {(20, 15), (3, 15), (16, 14)}
    rival = ex.maps["4.2"]
    rival.stood = {(x, y) for x in range(rival.width) for y in range(rival.height)}
    t = ex.target("4.2", 4, 8, _Ways({(4, 8): 0}))
    assert t.text == "In Pallet Town (through 1 exit): ground not walked near (16,14)." and t.steps is None
    assert ex.target("4.2", 4, 8, None) is None
    from harness.gen3.explore import _bearing
    assert [_bearing(*d) for d in ((0, -5), (3, -3), (-6, 2), (1, 9))] == ["north", "north-east", "west", "south"]


def test_target_avoids_a_tile_that_turned_the_player_back():
    # The player at (1,1). Row 1 is the short way east; (3,1) started a message by itself and the
    # game walked the player back, so no tile a shortest walk could reach over it is named for
    # STOP_ACTS acts; the long way round by row 3 is fine.
    from harness.gen3.explore import STOP_ACTS
    from harness.gen3.pathfind import Distances
    terrain = TextTerrain(["############",
                           "#.........##",
                           "#.#######..#",
                           "#.........##",
                           "############"])
    ex = Explorer()
    m = ex.maps["1.1"] = MapMemory("1.1", "Room", 12, 5)
    m.seen = {(x, y) for x in range(12) for y in range(5)}
    m.stood = {(1, 1)}
    ways = Distances(terrain, (1, 1), 3)
    assert ex.target("1.1", 1, 1, ways).text == "Nearest ground you have not walked: (5,1), 4 steps (east of you)."
    ex.acts, m.stops = 10, {(3, 1): 9}
    assert ex.target("1.1", 1, 1, ways).text == "Nearest ground you have not walked: (5,3), 6 steps (east of you)."
    ex.acts = 9 + STOP_ACTS                                   # long ago: the script may be over
    assert ex.target("1.1", 1, 1, ways).tile == (5, 1)
    saved = Explorer()
    saved.merge_json(json.loads(json.dumps(ex.to_json())))
    assert saved.maps["1.1"].stops == {(3, 1): 9} and saved.maps["1.1"].reach == m.reach


def test_place_of_a_goal_on_a_real_sidecar():
    ex = _memory()
    assert ex.place_of("4.2", "Read the sign at (5,14)") == "Pallet Town"          # inside the rival's house
    assert ex.place_of("3.0", "Read the sign at (5,14) first") == "Pallet Town"
    assert ex.place_of("4.2", "talk to Mom at 8,4") == "Pallet Town - your house 1F"
    assert ex.place_of("3.0", "Go up the stairs at (10,2)") is None              # stairs in both floors
    assert ex.place_of("4.1", "Go up the stairs at (10,2)") == "Pallet Town - your house 2F"   # here first
    assert ex.place_of("3.0", "Explore the town") is None
    assert ex.place_of("3.0", "go to (99,99)") is None
    assert ex.place_of("3.0", "turn 3, 4 times") is None                         # not a coordinate


# --- tools/probe_map.py ---------------------------------------------------------------------

def _probe():
    spec = importlib.util.spec_from_file_location("probe_map", ROOT / "tools" / "probe_map.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["probe_map"] = module
    spec.loader.exec_module(module)
    return module


def test_probe_questions_have_the_right_answers():
    probe = _probe()
    tm, _ = _replay("lab_after_rival")
    qs = probe.make_questions(tm, 3, random.Random(1))
    assert {q.kind for q in qs} == set(probe.KINDS)
    for q in qs:
        if q.kind == "where_is":
            x, y = map(int, q.answer.split(","))
            assert any(t.word in q.text and (t.x, t.y) == (x, y) for t in tm.things)
        elif q.kind == "what_at":
            x, y = map(int, q.text[q.text.index("(") + 1:q.text.index(")")].split(","))
            assert q.answer == probe.tile_word(tm, x, y)
        elif q.kind == "is_open":
            x, y = map(int, q.text[q.text.index("(") + 1:q.text.index(")")].split(","))
            assert (q.answer == "yes") == (tm.at(x, y) in ".,")
    assert probe.steps_to_blocked(tm, "right") == 1 and probe.steps_to_blocked(tm, "left") == 3
    assert probe.steps_to_blocked(tm, "up") is None and probe.steps_to_blocked(tm, "down") == 5   # y=2: not shown
    assert probe.make_questions(tm, 3, random.Random(1)) == qs                    # one seed, one set
    assert probe.tile_word(tm, 6, 3) == "professor" and probe.tile_word(tm, 6, 12) == "exit mat"


def test_probe_scoring():
    probe = _probe()
    Q = probe.Question
    assert probe.score(Q("where_is", "", "6,3"), "It is at (6, 3).")
    assert not probe.score(Q("where_is", "", "6,3"), "(3,6)")
    assert probe.score(Q("is_open", "", "yes"), "Yes.") and not probe.score(Q("is_open", "", "yes"), "No")
    assert not probe.score(Q("is_open", "", "no"), "yes or no")
    assert probe.score(Q("steps_to_blocked", "", "3"), "3 steps") and not probe.score(Q("steps_to_blocked", "", "3"), "2")
    assert probe.score(Q("what_at", "", "open"), "open ground")
    assert probe.score(Q("what_at", "", "spiky-haired boy"), "A boy (person 1).")
    assert not probe.score(Q("what_at", "", "door"), "a blocked tile")
    assert probe.score(Q("what_at", "", "blocked"), "Blocked (#)")


def test_probe_run_with_a_fake_model():
    probe = _probe()

    class Fake:
        """Answers every question right from the map text it is shown for the grid, wrong for spans."""

        def __init__(self, answers):
            self.answers, self.calls = answers, []

        def complete(self, messages, *, seed):
            user = messages[-1]["content"]
            self.calls.append((user, seed))
            q = user.rsplit("Question: ", 1)[1]
            right = user.startswith("Map of the screen (x across")
            answer = self.answers[(user.split("\n", 1)[0], q)] if right else "I do not know"
            return type("R", (), {"text": answer, "prompt_tokens": 400})()

    maps = {name: _replay(name)[0] for name in ("lab_after_rival", "pallet_town")}
    answers = {}
    for name, tm in maps.items():
        for q in probe.make_questions(tm, 2, random.Random(f"0:{name}")):
            answers[(render(tm).split("\n", 1)[0], q.text)] = \
                q.answer.replace(",", ", ") if q.kind == "where_is" else q.answer
    fake = Fake(answers)
    report = probe.run_probe(fake, maps, ["grid", "spans"], 2)
    grid = [r for r in report.results if r.style == "grid"]
    spans = [r for r in report.results if r.style == "spans"]
    assert grid and not any(r.right for r in spans)
    assert all(r.right for r in grid), [(r.question, r.reply) for r in grid if not r.right]
    assert report.map_tokens[("pallet_town", "grid")] == estimate_tokens(render(maps["pallet_town"]))
    table = probe.format_table(report)
    assert table.splitlines()[1].startswith("grid") and f"{len(grid)}/{len(grid)}" in table.splitlines()[1]
    assert "0/" in table.splitlines()[2]


# --- the real game --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, state="pallet_turn50"):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge)
    a.resume(FIX / f"{state}.state")
    return a


@pytest.mark.rom
def test_rom_name_line_reads_the_save_block_every_time(bridge):
    from harness.gen3.facts import read_facts
    from harness.gen3.profiles import profile_for
    from harness.gen3.reader import SB2_PLAYER_NAME, Reader
    from harness.gen3.text import encode
    profile = profile_for(bridge)
    bridge.load_state(STATES / "fx_start_menu.state")
    f = read_facts(bridge, profile)
    assert f.text.splitlines()[0] == "Name: RED"
    assert "RED" in f.dialog_text.split()             # the start menu shows the same name
    bridge.write_range(Reader(bridge, profile).sb2() + SB2_PLAYER_NAME, encode("BOB").ljust(8, b"\xff"))
    assert read_facts(bridge, profile).text.splitlines()[0] == "Name: BOB"


@pytest.mark.rom
def test_rom_memory_map_in_pallet_town_and_the_house(bridge):
    a = _adapter(bridge)
    o = a.observe()
    assert o.facts_text.splitlines()[:2] == ["Name: RED", "Location: Pallet Town"]
    memory = a.last_map_memory_text.splitlines()
    assert memory[-2] == ('On screen: door (6,7) to your house 1F, used 15 times, sign (4,7) "RED\'s house", '
                          'sign (13,7) not read yet, sign (9,11) "PALLET TOWN Shades of your..."')
    assert memory[-1].startswith("Next to you: up (6,7) door to your house 1F (walk in), ")
    for word in ("used", "your house", '"', "not entered", "not read"):     # the plain map: the screen only
        assert word not in o.map_text, word
    assert o.map_text.splitlines()[:-2] == memory[:-2]
    r = a.act([Press(Button.UP)], auto_advance_text=True)
    o = a.observe()
    assert o.location == "Pallet Town - your house 1F"
    assert r.feedback == "Pressed UP: entered Pallet Town - your house 1F."
    memory = a.last_map_memory_text.splitlines()
    assert memory[1:3] == ["  0  1  2  3  4  5  6  7  8  9 10 11", "3 #  .  .  .  .  .  .  .  .  .  .  ."]
    assert memory[-2] == 'On screen: 1 woman "MOM" (8,4) said "…Right. All boys leave home someday."'
    assert memory[-1] == ("Next to you: up (4,7) open, down (4,9) way out to Pallet Town (from the exit mat you "
                          "stand on), left (3,8) open, right (5,8) open")
    assert "On screen: 1 woman (8,4)\n" in o.map_text + "\n" and "MOM" not in o.map_text


@pytest.mark.rom
def test_rom_door_note_names_the_door_both_ways(bridge):
    a = _adapter(bridge)
    notes = []
    for button in (Button.UP, Button.DOWN, Button.UP):
        notes.append(a.act([Press(button)], auto_advance_text=True).blocked_note)
    assert notes == [
        "You have gone through this door 7 times in the last 14 turns; it leads to Pallet Town and back.",
        "You have gone through this door 8 times in the last 15 turns; it leads to Pallet Town - your house 1F and back.",
        "You have gone through this door 9 times in the last 16 turns; it leads to Pallet Town and back.",
    ]


@pytest.mark.rom
def test_rom_target_and_a_walker_that_follows_only_it(bridge):
    a = _adapter(bridge)
    a.observe()
    assert a.target_text == "Nearest ground you have not walked: (10,10), 6 steps (east of you)."
    tiles = []
    for _ in range(25):
        a.observe()
        t = a.last_target
        if t is None or t.steps is None:
            break
        tiles.append(t.tile)
        assert tiles.count(t.tile) <= 2, f"the target came back to {t.tile}"
        a.act([WalkTo(*t.tile)], auto_advance_text=True)
        if a.observe().location != "Pallet Town":
            break
    # 12 walks over the town, then the walk to the north edge meets Oak, who takes the player to his lab
    assert len(tiles) == 12 and tiles[-1] == (13, 0)
    assert a.observe().location == "Pallet Town - Professor Oak's Lab"
    for _ in range(10):
        a.observe()
        if a.last_target is None:
            break
        a.act([WalkTo(*a.last_target.tile)], auto_advance_text=True)
    lab = a.explorer.maps["4.3"]
    assert list(lab.stops) == [(7, 8)]                     # "Hey! Don't go away yet!": not offered again
    assert a.observe() and a.last_target is None


@pytest.mark.rom
def test_rom_place_of_from_inside_the_rivals_house(bridge):
    a = _adapter(bridge)
    r = a.act([WalkTo(15, 7)], auto_advance_text=True)
    assert a.observe().location == "Pallet Town - Rival's House", r.feedback
    assert a.place_of("Read the sign at (5,14)") == "Pallet Town"
    assert a.place_of("Check the map at (6,4)") == "Pallet Town - Rival's House"      # the map is here
    assert a.place_of("Find the next town") is None
    assert 'On screen: 1 young woman "DAISY" (5,4) said "Hi, RED!", a map (6,4) checked' in a.last_map_memory_text


@pytest.mark.rom
def test_rom_token_costs(bridge, capsys):
    """Not a limit: the numbers for the report (map tokens before and after, per style)."""
    from harness.gen3.profiles import profile_for
    profile = profile_for(bridge)
    rows = []
    for name, state in (("pallet", FIX / "pallet_turn50.state"), ("lab", STATES / "s4_lab_after_rival.state"),
                        ("house", FIX / "house_turn70.state")):
        a = _adapter(bridge, state.stem) if state.parent == FIX else None
        if a is None:
            bridge.load_state(state)
        tm = tmod.read_tilemap(bridge, profile)
        notes = a.explorer.map_notes(f"{tm.map_id[0]}.{tm.map_id[1]}") if a is not None else MapNotes()
        rows.append((name, estimate_tokens(render(tm)), estimate_tokens(render(tm, style="spans")),
                     estimate_tokens(render(tm, notes))))
    with capsys.disabled():
        print("\nmap tokens (grid, spans, memory):", rows)
    assert all(r[1] > 0 for r in rows)
