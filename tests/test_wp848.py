"""WP8.48: the adversarial review of goal_tie, battle_record, journey and the R1 to R3 seen texts, each claim
reproduced first, then fixed.

A. goal_tie's grass line names only tall grass the exploration memory has had on screen.
B. Without the pathfinder (go_to not parsed) goal_tie names no go_to; the loop tells the adapter.
C. A goal naming a part this memory does not name gets no whole-place answer.
D. battle_record: a foe that hurt itself in its confusion did not faint "from your own move".
E. battle_record: side goals kept but not shown (side_goals off) do not switch the tally on.
F. tools/clues_from_log.py counts the act clock back record by record (skipped turns, manual bursts).
G. journey_from_here names the next room by the executor's own choice of exit.
H. A go_to whose walk ended for good (moved off its plan, blocked) fails the journey; a battle does not.

ROM tests (``rom``) use the WP8.46 Route 4 and Route 6 saves and the WP7.55 Cerulean City save.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.config import parse_config
from harness.core.interfaces import Scenario
from harness.core.journey import JourneyKeeper
from harness.core.loop import run_trial
from harness.core.memory import KnowledgeBase
from harness.core.runlog import RunLog
from harness.gen3.actions import GoRun, journey_of
from harness.gen3.battlerecord import BattleRecord, bucket
from harness.gen3.goal_tie import tie
from tests.test_knowledge_loop import RoutingModel, kb_reply
from tests.test_wp845 import RecordGame
from tests.test_wp846 import ROUTE4, ROUTE6, ExploredGame, adapter_at, tie4

ROOT = Path(__file__).resolve().parent.parent
CERULEAN = ROOT / "tests" / "fixtures" / "wp755" / "qwen4_cerulean_turn6200.state"


# --- A: the grass line names only grass seen ------------------------------------------------------------------

@pytest.mark.rom
def test_a_the_grass_line_names_only_tall_grass_that_was_on_screen(rom_path):
    from harness.gen3.tilemap import GRASS
    ad = adapter_at(rom_path, ROUTE6)
    ad.observe()
    key, x, y, ways = ad._last_ways
    m = ad.explorer.maps[key]
    assert ad.goal_tie("Catch a new pokemon")["line"] == "Tall grass nearest: (12,15), 8 steps from here."
    # As on arriving: only this screen seen. (12,15) is 9 rows below, off it; before WP8.48 it was named anyway.
    m.seen = {(a, b) for (a, b) in m.seen if abs(a - x) <= 7 and abs(b - y) <= 5}
    assert (12, 15) not in m.seen and ad.goal_tie("Catch a new pokemon") is None
    # a farther patch that was seen is named, never the nearer unseen one
    t = ways.terrain
    grass = sorted((found[0][0], gy, gx) for (gx, gy), found in ways.tiles.items()
                   if found and t.tile(gx, gy, t.elevation(gx, gy))[0] == GRASS)
    steps, fy, fx = grass[-1]
    assert steps > 8
    m.seen |= {(fx, fy)}
    assert ad.goal_tie("Catch a new pokemon")["line"] == f"Tall grass nearest: ({fx},{fy}), {steps} steps from here."


# --- B: no go_to without the pathfinder -----------------------------------------------------------------------

def test_b_without_go_to_the_lines_give_the_exits_only():
    from tests.test_wp846 import route4_memory
    explorer, guide = route4_memory()

    def plain(goal, about=None):
        return tie(explorer, guide, "3.22", (16, 9), None, goal, about, (), go_to=False)

    assert plain("Talk to more NPCs in Pewter City for route hints")["line"] == \
        "Pewter City is 2 exits away by ways you have used."
    assert plain("Explore the unexplored door at (25,4) in Pewter City", "Pewter City")["line"] == \
        "(25,4), the door, in Pewter City, 2 exits away by ways you have used."
    assert plain("Heal at a Pokémon Center before the next battle")["line"] == \
        "the nearest Pokémon Center by ways you have used: Route 4 - Pokémon Center 1F, 1 exit away."
    for goal in ("Talk to more NPCs in Pewter City", "Explore the unexplored door at (25,4) in Pewter City",
                 "Heal at a Pokémon Center"):
        assert "go_to" in tie4(goal, "Pewter City")["line"]       # with the pathfinder: as before


class GoToTieGame(ExploredGame):
    """A goal tie that says whether it may name a go_to."""

    def __init__(self):
        super().__init__()
        self.asked: list[dict] = []

    def goal_tie(self, goal_text, about=None, **kw):
        self.asked.append(kw)
        word = 'go_to "Room" reaches it' if kw.get("go_to", True) else "Room is 1 exit away"
        return {"kind": "place", "line": f"{word}, 1 exit by ways you have used.", "target": {}}


def _run(tmp_path, game, turns, knowledge=None, **help_):
    data = {"run": {"runs_dir": str(tmp_path / "runs")},
            "help": {"preset": "full", "notes": False, "knowledge_base": True, **help_}}
    config = parse_config(data, base_dir=tmp_path)
    model = RoutingModel(turns)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    if knowledge is not None:
        knowledge.save(trial.knowledge_path)
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, len(turns))
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    return model


TURNS = [kb_reply(goals=["Go to the Room"]), kb_reply(), kb_reply()]


def test_b_the_loop_tells_the_adapter_when_go_to_is_not_parsed(tmp_path):
    from tests.test_loop import last_user_text
    game = GoToTieGame()
    model = _run(tmp_path / "off", game, TURNS, goal_tie=True, pathfinder=False)
    assert game.asked and all(kw == {"go_to": False} for kw in game.asked)
    assert "For your goal 1: Room is 1 exit away, 1 exit by ways you have used." in last_user_text(model.of("turn")[1])
    game = GoToTieGame()
    _run(tmp_path / "on", game, TURNS, goal_tie=True, pathfinder=True)
    assert game.asked and all(kw == {} for kw in game.asked)          # with it: asked exactly as before


# --- C: a part this memory does not name ------------------------------------------------------------------------

@pytest.mark.rom
def test_c_a_goal_naming_a_part_not_known_gets_no_whole_place_answer(rom_path):
    ad = adapter_at(rom_path, ROUTE4)
    ad.observe()
    guide = ad.executor.places
    assert [p.word for p in ad.explorer.parts.of("3.20").parts][2] == "east part" and 2 not in guide._known("3.20")
    # before WP8.48 both read 'go_to "Route 2 (north-west part)" reaches it, 3 exits by ways you have used.'
    assert ad.goal_tie("Reach Route 2 (east part)") is None
    assert ad.goal_tie("Reach Route 2 (north part)") is None
    assert ad.goal_tie("Reach Route 2 (south-west part)")["line"] == \
        'go_to "Route 2 (south-west part)" reaches it, 7 exits by ways you have used.'
    # a place of one part: the part word is the model's, and the whole place is the answer
    assert ad.goal_tie("Reach Pewter City (east part)")["line"] == \
        'go_to "Pewter City" reaches it, 2 exits by ways you have used.'


# --- D: confusion ------------------------------------------------------------------------------------------------

def _battle(boxes, player="RED"):
    rec = BattleRecord()
    rec._player = player
    rec.current = {"act": 1, "place": "Route 25", "species": "Oddish", "catching": True, "balls": {}, "ball": None}
    rec.end_act(boxes, 2)
    return rec.current


def test_d_a_foe_that_hurt_itself_in_its_confusion_did_not_faint_from_your_move():
    cur = _battle(["BLASTOISE used SUPERSONIC!", "Wild ODDISH became confused!", "Wild ODDISH is confused!",
                   "It hurt itself in its confusion!", "Wild ODDISH fainted!"])
    assert cur["fainted_after"] == "other" and bucket({**cur, "outcome": "won"}) == "fainted_other"
    # confused, then it acted after all: its own move, as before
    cur = _battle(["BLASTOISE used GROWL!", "Wild ODDISH is confused!", "Wild ODDISH used ABSORB!",
                   "Wild ODDISH fainted!"])
    assert cur["fainted_after"] == "foe"
    # the player's own Pokémon hit itself: what hurt the foe last is not known any more
    cur = _battle(["BLASTOISE used TACKLE!", "BLASTOISE is confused!", "It hurt itself in its confusion!",
                   "Wild ODDISH is hurt by poison!", "Wild ODDISH fainted!"])
    assert cur["fainted_after"] == "other"
    cur = _battle(["BLASTOISE used TACKLE!", "BLASTOISE is confused!", "It hurt itself in its confusion!",
                   "Wild ODDISH fainted!"])
    assert cur["fainted_after"] is None and bucket({**cur, "outcome": "won"}) == "fainted_other"
    # a move of the player's that knocks the foe out is still the player's
    cur = _battle(["BLASTOISE is confused!", "BLASTOISE used WATER GUN!", "Wild ODDISH fainted!"])
    assert cur["fainted_after"] == "you"


@pytest.mark.parametrize("box", ["Wild ODDISH kept going and crashed!", "Wild GASTLY is afflicted by the CURSE!",
                                 "Wild ODDISH is pelted by HAIL!", "Wild GASTLY is locked in a NIGHTMARE!",
                                 "Wild GASTLY cut its own HP and laid a CURSE on BLASTOISE!",
                                 "Wild ODDISH's PERISH count fell to 0!", "BLASTOISE took Wild ODDISH with it!",
                                 "SANDSHREW's ROUGH SKIN hurt Wild ODDISH!"])
def test_d_other_ways_the_foe_is_hurt_are_not_your_move(box):
    assert _battle(["BLASTOISE used TACKLE!", box, "Wild ODDISH fainted!"])["fainted_after"] == "other"


# --- E: hidden side goals ----------------------------------------------------------------------------------------

def test_e_a_side_goal_not_shown_does_not_switch_the_tally_on(tmp_path):
    def memory():
        kb = KnowledgeBase()
        kb.apply(["Go to the Room"], [], turn=1, place="Room", side_goals=["Catch a new Pokémon"])
        return kb

    game = RecordGame()
    _run(tmp_path / "hidden", game, [kb_reply(), kb_reply()], knowledge=memory(), battle_record=True)
    assert game.asked and all(words == ["Go to the Room"] for words in game.asked)
    game = RecordGame()
    _run(tmp_path / "shown", game, [kb_reply(), kb_reply()], knowledge=memory(), battle_record=True, side_goals=True)
    assert game.asked and all(words == ["Go to the Room", "Catch a new Pokémon"] for words in game.asked)


# --- F: the act clock of a rebuilt log ---------------------------------------------------------------------------

def _clues_module():
    from tests.test_bench import bench
    return bench._clues_module()


def test_f_the_act_clock_is_counted_back_record_by_record():
    mod = _clues_module()
    model = {"turn": 0, "prompt": "p"}
    manual = {"intervention": {"kind": "manual", "text": "A, B, A"}, "extra": {"manual": [{}, {}, {}]},
              "actions": ["A", "B", "A"]}
    assert [mod.acts_in(r) for r in (model, {"skipped": True}, manual, {"intervention": {"kind": "hint"}})] == \
        [1, 0, 3, 1]
    recs = [{"turn": 1, "acts": 1}, {"turn": 2, "acts": 0}, {"turn": 3, "acts": 3}, {"turn": 4, "acts": 1},
            {"turn": 5, "acts": 1}]
    # the clock reads 100 after turn 5: one-offset shifting would have put turn 1 at 96
    assert mod.act_clock(recs, 5, 100) == {5: 100, 4: 99, 3: 98, 2: 95, 1: 95}
    assert mod.act_clock(recs, 4, 50) == {4: 50, 3: 49, 2: 46, 1: 46}


@pytest.mark.parametrize("name", ["r1_route25_catch", "r2_route25_catch", "r3_route25_catch"])
def test_f_the_catch_saves_hold_their_texts_on_the_rebuilt_clock(name):
    side = json.loads((ROOT / "states" / "bench" / f"{name}.state.adapter.json").read_text(encoding="utf-8"))
    rows = {r[0][:20]: r for r in side["clues"]["texts"]}
    # Mom at turn 2 and Oak's grass speech at turn 22 of the chain, counted back over its 53 skipped turns (the
    # clock began after turn 1, before the event log existed, so these are negative: 8,295 acts before turn 8350)
    assert rows["MOM: …Right. All boy"][2] == -452 and rows["OAK: Hey! Wait! Don'"][2] == -432
    assert max(r[2] for r in side["clues"]["texts"]) <= side["events"]["acts"]


# --- G: the next room the go_to takes ----------------------------------------------------------------------------

@pytest.mark.rom
def test_g_the_journey_names_the_room_the_go_to_would_enter(rom_path, monkeypatch):
    from harness.gen3 import pathfind
    from harness.gen3.actions import choose_exit
    ad = adapter_at(rom_path, CERULEAN)
    ad.observe()
    places = ad.executor.places
    s = ad._reading[0].snapshot
    res = places.resolve("Route 25", "3.3")
    names = [places.node_name(link.dest_node) for _, link in res.options]
    assert [h for h, _ in res.options] == [2, 2] and names == ["Route 24 (west part)", "Route 24 (middle part)"]
    terrain = pathfind.read_terrain(ad.bridge, ad.profile)
    terrain.soft = pathfind.read_unloaded(ad.bridge, ad.profile)
    best = choose_exit(terrain, (s.x, s.y), terrain.player_elevation, res.options, ())
    assert places.node_name(best[2].dest_node) == "Route 24 (west part)"     # the middle part's edge: no walk
    assert ad.journey_from_here("Route 25")["next"] == "Route 24 (west part)"
    # The same links in the other reading order (the order of a map laid out the other way round): before WP8.48
    # the line named the first, "Route 24 (middle part)", which the go_to cannot reach.
    toward = type(places).toward
    monkeypatch.setattr(type(places), "toward", lambda self, here, goals, **kw: list(reversed(toward(self, here, goals, **kw))))
    assert places.node_name(places.resolve("Route 25", "3.3").options[0][1].dest_node) == "Route 24 (middle part)"
    assert ad.journey_from_here("Route 25") == {"arrived": False, "known": True, "left": 2,
                                                 "next": "Route 24 (west part)"}
    # not free in the field: the walk is not determined, so no next room is named
    ad._target_at = None
    assert ad.journey_from_here("Route 25") == {"arrived": False, "known": True, "left": 2, "next": None}


# --- H: a go_to that ended for good ------------------------------------------------------------------------------

def _go(ended, entered=None, **kw):
    g = GoRun(number=0, run=0, target=(0, 0), place="Goal", sent="Goal", outcome="go", goal="Goal", **kw)
    g.ended, g.entered = ended, entered
    return g


@pytest.mark.parametrize("ended", ["moved_off", "blocked", "no_way"])
def test_h_a_walk_that_ended_for_good_fails_the_journey(ended):
    info = journey_of([_go(ended)])
    assert info["failed"] is True and info["crossed"] is False
    k = JourneyKeeper()
    k.after_turn(1, {"to": "Goal", "crossed": True, "arrived": False, "failed": False, "left": 2, "next": "X"})
    assert k.after_turn(2, info) == [{"change": "ended", "why": "failed", "to": "Goal"}] and k.journey is None


@pytest.mark.parametrize("ended", ["stopped", "not_free", "cap"])
def test_h_a_battle_a_dialog_or_the_step_cap_leave_it_open(ended):
    info = journey_of([_go(ended)])
    assert info["failed"] is False and info["to"] == "Goal"
    k = JourneyKeeper()
    k.after_turn(1, {"to": "Goal", "crossed": True, "arrived": False, "failed": False, "left": 2, "next": "X"})
    assert k.after_turn(2, info) == [] and k.journey is not None and k.journey.since == 1
