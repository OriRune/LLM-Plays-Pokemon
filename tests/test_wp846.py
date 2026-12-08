"""WP8.46: one line tying the first goal to something reachable (the ``goal_tie`` switch).

Without the ROM: which seen texts tie wild Pokémon to grass; the place, thing and heal kinds on the exploration
memory of the Qwen 4 game's turn-2350 Route 4 save (``fixtures/wp846/route4_turn2350``, no walks: no ROM); where
the line goes in the prompt (after the target line, at the end of the explored section with no target, in the
goals under ``prompt.target_with_goals``), byte-identical prompts with the switch off; the switch's dependencies;
the loop (goal 1, or the first pinned goal with its own words, logged always, shown under the switch). With the
ROM (``rom``): the Route 6 save of the Dec 6 game (``route6_walked``: its turn-8100 checkpoint walked out of the
North Entrance, its seen texts rebuilt from the log with ``tools/clues_from_log.py --into-sidecar``), the bench's
R1 save, and the Route 4 save, through the adapter, each line checked by walking it.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from harness.core.config import ConfigError, HelpConfig, parse_config
from harness.core.interfaces import Scenario
from harness.core.loop import Operator, run_trial
from harness.core.operator import write_command
from harness.core.prompt import GOAL_TIE_OWN, GOAL_TIE_PINNED
from harness.core.runlog import RunLog, read_trial
from harness.core.switch_info import SWITCH_INFO
from harness.gen3.explore import Explorer
from harness.gen3.goal_tie import grass_text, tie
from harness.gen3.places import PlaceGuide
from tests.test_goal_upkeep import RoomsGame
from tests.test_knowledge_loop import RoutingModel, kb_reply
from tests.test_loop import last_user_text
from tests.test_prompt import build, make_config, observation, section

FIX = Path(__file__).resolve().parent / "fixtures" / "wp846"
ROOT = Path(__file__).resolve().parent.parent
ROUTE4 = FIX / "route4_turn2350.state"
ROUTE6 = FIX / "route6_walked.state"
R1 = ROOT / "states" / "bench" / "r1_route25_catch.state"

OAK = ("OAK: Hey! Wait! Don't go out! OAK: It's unsafe! Wild POKéMON live in tall grass! You need your own POKéMON "
       "for your protection.")


# --- the texts that tie wild Pokémon to grass ------------------------------------------------------------

def test_which_seen_texts_tie_wild_pokemon_to_grass():
    assert grass_text(["MOM: …Right. All boys leave home someday.", OAK]) == OAK
    assert grass_text(["Wild POKéMON appear in grass."]) is not None
    assert grass_text(["TRAINER TIPS If your POKéMON are weak and you want to avoid battles, stay away from "
                       "grassy areas!",                                         # no "wild", and "grassy"
                       "Go into every patch of grass you see and look for POKéMON!",      # no "wild"
                       "Wild ones are tough. You can drain their water with GRASS-type POKéMON.",   # a type
                       "Grass and caves handled easily! BIKE SHOP"]) is None
    assert grass_text([]) is None


# --- the kinds on a real memory, without walks ------------------------------------------------------------

def route4_memory():
    data = json.loads(Path(str(ROUTE4) + ".adapter.json").read_text(encoding="utf-8"))
    explorer = Explorer()
    explorer.merge_json(data["exploration"])
    return explorer, PlaceGuide(explorer)


def tie4(goal, about=None, seen=()):
    explorer, guide = route4_memory()
    return tie(explorer, guide, "3.22", (16, 9), None, goal, about, seen)


def test_a_place_the_memory_holds_and_its_exits():
    got = tie4("Talk to more NPCs in Pewter City for route hints")
    assert got["kind"] == "place"
    assert got["line"] == 'go_to "Pewter City" reaches it, 2 exits by ways you have used.'
    assert got["target"]["exits"] == 2 and got["target"]["place"] == "Pewter City"
    # the floor and the " - " may be left out; a name inside a longer one is that one
    assert tie4("Heal Wartortle's paralysis at Route 4 Pokémon Center")["line"] == \
        'go_to "Route 4 - Pokémon Center 1F" reaches it, 1 exit by ways you have used.'
    # the place the player is in is no place to go to; "Route 2" is not "Route 22"
    assert tie4("Explore Route 4 western edge systematically for alternate paths") is None
    assert tie4("Find a way to Cerulean City") is None                     # not in the memory: nothing


def test_a_coordinate_of_the_place_the_goal_names_or_its_tag():
    got = tie4("Explore the unexplored door at (25,4) in Pewter City", about="Pewter City")
    assert got["kind"] == "thing"
    assert got["line"] == '(25,4), the door, in Pewter City; go_to "Pewter City" reaches it, 2 exits by ways you have used.'
    # the tag names the place when the text does not
    got = tie4("Check the small tree at (30,5) that can be CUT down", about="Pewter City")
    assert got["line"].startswith("(30,5), the small tree, in Pewter City; go_to \"Pewter City\"")
    # no tag: the coordinates are the current place's, where nothing is at (30,5)
    assert tie4("Check the small tree at (30,5) that can be CUT down") is None
    # here, with no walks read (no ROM): the planner's mark
    assert tie4("Talk to the boy at (15,14)")["line"] == "(15,14), the boy, no way found from here."


def test_a_healing_goal_and_the_nearest_center_the_player_has_been_in():
    got = tie4("Heal at a Pokémon Center before the next battle")
    assert got["kind"] == "heal"
    assert got["line"] == ('the nearest Pokémon Center by ways you have used: go_to "Route 4 - Pokémon Center 1F" '
                           "reaches it, 1 exit.")
    assert tie4("Restore health of the party") is None                      # "health" is no "heal"


def test_a_catch_goal_needs_a_seen_text_and_walks():
    assert tie4("Catch a new pokemon") is None                              # no text seen
    assert tie4("Catch a new pokemon", seen=[OAK]) is None                  # no walks read: no grass to name
    assert tie4("Go to Cerulean City", seen=[OAK]) is None


# --- the prompt --------------------------------------------------------------------------------------------

TIE = f'{GOAL_TIE_OWN} go_to "Pewter City" reaches it, 2 exits by ways you have used.'
TARGET = "Ground you have not walked: (7,27), 31 steps from here (south of you)."
ON = dict(preset="full", notes=False, knowledge_base=True, pathfinder=True, goal_tie=True)


def test_the_line_comes_right_after_the_target_line_only_with_the_switch(tmp_path):
    obs = observation(target_text=TARGET)
    on = build(make_config(**ON, explore_target=True), tmp_path, observation=obs, goal_tie=TIE)
    assert section(on, "explored").endswith(f"\n{TARGET}\n{TIE}")
    # no target line shown: where it would be, at the end of the explored section
    alone = build(make_config(**ON), tmp_path, observation=obs, goal_tie=TIE)
    assert section(alone, "explored").endswith(f"\n{TIE}") and TARGET not in alone.text
    # the switch off: byte for byte the prompt without a line
    off = make_config(**{**ON, "goal_tie": False}, explore_target=True)
    assert build(off, tmp_path, observation=obs, goal_tie=TIE).text == build(off, tmp_path, observation=obs).text
    assert TIE not in build(off, tmp_path, observation=obs, goal_tie=TIE).text


def test_with_the_target_in_the_goals_the_line_follows_it_there(tmp_path):
    from harness.core.config import Config, PromptConfig
    from harness.core.memory import KnowledgeBase
    kb = KnowledgeBase()
    kb.apply(["Go to Pewter City"], [], turn=3, place="Route 4")
    config = Config(help=HelpConfig(**ON, explore_target=True), prompt=PromptConfig(target_with_goals=True))
    got = build(config, tmp_path, observation=observation(target_text=TARGET), goal_tie=TIE, knowledge=kb)
    assert section(got, "goals").endswith(f"\n{TARGET}\n{TIE}") and TIE not in section(got, "explored")


def test_the_switch_needs_the_map_the_memory_and_the_facts():
    for off in ("exploration_map", "knowledge_base", "ram_facts"):
        with pytest.raises(ConfigError, match="goal_tie"):
            HelpConfig(**{**ON, off: False})
    assert HelpConfig(**ON).goal_tie is True and not HelpConfig(preset="full").goal_tie
    info = SWITCH_INFO["goal_tie"]
    assert info.group == "memory" and not info.strong and "a text the player saw" in info.meaning and "been in one" in info.meaning


# --- the loop ----------------------------------------------------------------------------------------------

class ExploredGame(RoomsGame):
    """The rooms, with an explored section and a target line."""

    def observe(self):
        return dataclasses.replace(super().observe(), explored_text="EXPLORED", target_text=TARGET)


class TieGame(ExploredGame):
    """And a goal tie for any goal that names the room."""

    def __init__(self):
        super().__init__()
        self.asked: list[tuple[str, str | None]] = []

    def goal_tie(self, goal_text, about=None):
        self.asked.append((goal_text, about))
        if "Room" not in goal_text:
            return None
        return {"kind": "place", "line": 'go_to "Room" reaches it,\n1 exit by ways you have used.',
                "target": {"place": "Room", "exits": 1}}


TURNS = [kb_reply(goals=["Go to the Room", "Be kind"]), kb_reply(), kb_reply()]


def run(tmp_path, game, turns, pinned=(), **help_):
    data = {"run": {"runs_dir": str(tmp_path / "runs")},
            "help": {"preset": "full", "notes": False, "knowledge_base": True, "pathfinder": True, "explore_target": True,
                     **help_}}
    config = parse_config(data, base_dir=tmp_path)
    model = RoutingModel(turns)
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    op = None
    if pinned:
        op = Operator(trial)
        write_command(op.dir, "pinned", "\n".join(pinned))
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, 3)
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None, operator=op)
    return model, read_trial(trial.turns_path.parent).records


def test_the_loop_asks_for_goal_1_logs_always_and_shows_under_the_switch(tmp_path):
    game = TieGame()
    model, records = run(tmp_path / "on", game, TURNS, goal_tie=True)
    line = f'{GOAL_TIE_OWN} go_to "Room" reaches it, 1 exit by ways you have used.'
    assert "goal_tie" not in records[0].extra                     # no goal yet on the first prompt
    assert game.asked[0] == ("Go to the Room", None)               # goal 1 only, with its tag's place
    assert f"{TARGET}\n{line}" in last_user_text(model.of("turn")[1])
    assert records[1].extra["goal_tie"] == {"kind": "place", "line": line, "target": {"place": "Room", "exits": 1},
                                            "goal": "Go to the Room", "source": "own", "shown": True}
    model, records = run(tmp_path / "off", TieGame(), TURNS)
    assert line not in last_user_text(model.of("turn")[1]) and records[1].extra["goal_tie"]["shown"] is False
    off_prompts = [r.prompt for r in records]
    _, records = run(tmp_path / "none", ExploredGame(), TURNS)
    assert all("goal_tie" not in r.extra for r in records)
    assert [r.prompt for r in records] == off_prompts       # the switch off: prompts as without the method


def test_the_first_pinned_goal_comes_before_goal_1_with_its_own_words(tmp_path):
    game = TieGame()
    model, records = run(tmp_path, game, TURNS, pinned=["Reach the Room"], goal_tie=True)
    assert game.asked[0] == ("Reach the Room", None)
    line = f'{GOAL_TIE_PINNED} go_to "Room" reaches it, 1 exit by ways you have used.'
    assert records[0].extra["goal_tie"]["source"] == "pinned" and line in last_user_text(model.of("turn")[0])


class BrokenTieGame(TieGame):
    def goal_tie(self, goal_text, about=None):
        raise RuntimeError("no walks read")


def test_a_broken_tie_costs_nothing(tmp_path):
    _, records = run(tmp_path, BrokenTieGame(), TURNS, goal_tie=True)
    assert len(records) == 3 and all("goal_tie" not in r.extra for r in records)


# --- on the real game ----------------------------------------------------------------------------------------

def adapter_at(rom_path, state):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    ad = Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)
    ad.resume(state, keep_memory=True)
    return ad


@pytest.mark.rom
def test_route6_a_catch_goal_names_the_nearest_tall_grass_and_the_walk_ends_on_it(rom_path):
    from harness.core.interfaces import WalkTo
    from harness.gen3.tilemap import GRASS
    ad = adapter_at(rom_path, ROUTE6)
    obs = ad.observe()
    assert obs.location == "Route 6" and obs.target_text == TARGET
    got = ad.goal_tie("Catch a new pokemon")                 # the game's first pinned goal there
    assert got["line"] == "Tall grass nearest: (12,15), 8 steps from here."
    assert "Wild POKéMON live in tall grass!" in got["text"]
    assert ad.goal_tie("Go to Route 6 - North Entrance: 1 exit not tried, 1 person not talked to")["line"] == \
        'go_to "Route 6 - North Entrance" reaches it, 1 exit by ways you have used.'
    assert ad.goal_tie("Explore the north part of Route 6") is None      # here, and Route 6 has no parts
    result = ad.act([WalkTo(12, 15)])
    assert result.feedback.startswith("Walked 8 steps to (12,15).")
    obs = ad.observe()
    terrain = ad._last_ways[3].terrain
    assert terrain.tile(12, 15, terrain.elevation(12, 15))[0] == GRASS and "on tall grass" in obs.map_text
    # no text seen that ties wild Pokémon to grass: no line
    ad.clues.texts = {k: v for k, v in ad.clues.texts.items() if "grass" not in v[0].lower()}
    assert ad.goal_tie("Catch a new pokemon") is None


@pytest.mark.rom
@pytest.mark.parametrize("name,line", [("r1_route25_catch", "Tall grass nearest: (2,3), 1 step from here."),
                                       ("r2_route25_catch", "Tall grass nearest: (3,3), 1 step from here."),
                                       ("r3_route25_catch", "Tall grass nearest: (7,3), 1 step from here.")])
def test_the_catch_bench_saves_hold_the_seen_texts_and_give_the_grass_line(rom_path, name, line):
    state = ROOT / "states" / "bench" / f"{name}.state"
    if not state.is_file():
        pytest.skip(f"the {name} bench save is not built")
    ad = adapter_at(rom_path, state)
    ad.observe()
    # the build rebuilt the texts the game showed from its log (Recipe.seen_texts_from_log), Oak's among them
    assert len(ad.clues.texts) > 400 and any("Wild POKéMON live in tall grass!" in r[0] for r in ad.clues.rows())
    assert ad.goal_tie("Catch a new pokemon")["line"] == line
    ad.clues.reset()                                            # no text seen that ties wild Pokémon to grass
    assert ad.goal_tie("Catch a new pokemon") is None
    ad.clues.add(OAK, "Pallet Town", 1)
    assert ad.goal_tie("Catch a new pokemon")["line"] == line


def test_the_catch_recipes_rebuild_the_seen_texts():
    from tests.test_bench import bench
    assert all(bench.RECIPES[f"r{i}_route25_catch"].seen_texts_from_log for i in (1, 2, 3))
    # since WP5.7 the goal_tie experiment's starts (t*, tp*, g*) rebuild them too; no other recipe does
    tie = ("t", "g")
    assert not any(r.seen_texts_from_log for k, r in bench.RECIPES.items()
                   if not k.startswith("r") and not k.startswith(tie))


@pytest.mark.rom
def test_route4_lines_through_the_adapter_and_none_while_not_free(rom_path):
    from harness.core.interfaces import Button, Press, WalkTo
    ad = adapter_at(rom_path, ROUTE4)
    obs = ad.observe()
    assert obs.location == "Route 4"
    assert ad.goal_tie("Explore the unexplored door at (25,4) in Pewter City", "Pewter City")["line"] == \
        '(25,4), the door, in Pewter City; go_to "Pewter City" reaches it, 2 exits by ways you have used.'
    # people wander (the boy's tile is where he was last seen), so the walk is checked on a sign
    assert ad.goal_tie("Talk to the boy at (15,14)")["line"] == "(15,14), the boy, 11 steps from here."
    sign = ad.goal_tie("Read the sign at (18,7)")
    assert sign["line"] == f"(18,7), the sign, {sign['target']['steps']} steps from here."
    assert ad.goal_tie("Heal at a Pokémon Center")["line"] == \
        'the nearest Pokémon Center by ways you have used: go_to "Route 4 - Pokémon Center 1F" reaches it, 1 exit.'
    result = ad.act([WalkTo(18, 7)])
    assert result.feedback.startswith(f"Walked {sign['target']['steps']} steps")
    ad.act([Press(Button.START)])
    obs = ad.observe()
    assert obs.facts.get("mode_detail") == "start_menu" and ad.goal_tie("Talk to more NPCs in Pewter City") is None
