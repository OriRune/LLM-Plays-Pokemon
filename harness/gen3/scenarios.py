"""The FireRed scenario table (spec, "Scenarios for FireRed").

Each scenario is a start state in ``states/firered/``, a pass milestone from
``harness.gen3.milestones`` and a turn budget. Budgets are the spec's guesses, to tune after the
first runs. State paths are absolute, resolved from this file's place in the project, so they do
not depend on the current directory.

``s0_new_game`` (WP7.40) is not in the spec's table and comes after it: the new-game intro, whose pass is
a trial condition (entering the bedroom), since no story milestone marks the end of the intro.

Pass milestones must not be true in their own start state (a trial would end before it began):
``tests/test_milestones.py`` loads every start state and checks.

The bench (WP5.4, ``BENCH``) adds short scenarios started from real saves in ``states/bench/``,
which pass (and fail) on story milestones or on trial conditions (``milestones.CONDITIONS``: a
battle won or lost, the party healed, a map entered). ``tools/bench.py`` runs them;
``states/bench/README.md`` says how each save was made.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from harness.core.interfaces import Scenario

ROOT = Path(__file__).resolve().parents[2]
STATES = ROOT / "states" / "firered"

OPEN_RUN_DEFAULT_BUDGET = 1000
"""The spec says the open run's budget is set per run; this is the value used when it is not."""

_SCENARIOS = (
    Scenario("s1_leave_home", "S1 Leave home: start in the bedroom after the intro; pass when the "
             "player is outdoors in Pallet Town",
             STATES / "s1_bedroom.state", "left_house", 100),
    Scenario("s2_get_starter", "S2 Get a starter: start outdoors in Pallet Town; pass when the party "
             "holds one Pokémon",
             STATES / "s2_pallet_outdoors.state", "starter_obtained", 300),
    Scenario("s3_first_battle", "S3 First battle: start in Oak's lab with the starter just chosen; "
             "pass when the rival battle is over",
             STATES / "s3_lab_starter_chosen.state", "rival_battle_done", 100),
    Scenario("s4_pokedex", "S4 Pokédex: start in Oak's lab after the rival battle; pass when the "
             "Pokédex is obtained",
             STATES / "s4_lab_after_rival.state", "pokedex_obtained", 1000),
    Scenario("s5_first_badge", "S5 First badge: start in Viridian City with the Pokédex; pass when "
             "the Boulder Badge is obtained",
             STATES / "s5_viridian_pokedex.state", "boulder_badge", 5000),
    Scenario("open_run", "Open run: start in the bedroom after the intro and play until the budget "
             "ends; there is no pass milestone",
             STATES / "s1_bedroom.state", None, OPEN_RUN_DEFAULT_BUDGET),
    # Not in the spec (WP7.40, Dec 3, 2026): the new-game intro from its first page (the CONTROLS
    # guide) to the bedroom: the player's gender and name and the rival's name are chosen on the
    # way. The pass is the trial condition of entering
    # the bedroom (map 4.1), which the intro's closing scene warps to; no map is loaded before it, and
    # an act settles only once the player stands free there.
    Scenario("s0_new_game", "S0 New game: start at the first page of the new-game intro; pass when "
             "the player stands in the bedroom, the intro done",
             STATES / "s0_new_game.state", "entered:MAP_PALLET_TOWN_PLAYERS_HOUSE_2F", 120),
    # A whole game from that same page (WP8.63): the open run, the intro included.
    Scenario("new_game_run", "New game run: start at the first page of the new-game intro and play until "
             "the budget ends; there is no pass milestone",
             STATES / "s0_new_game.state", None, OPEN_RUN_DEFAULT_BUDGET),
)


BENCH_STATES = ROOT / "states" / "bench"


@dataclass(frozen=True)
class BenchTest:
    """One short test of the bench (WP5.4, ``tools/bench.py``): a scenario whose start is a real
    save, a pass (and often a fail) condition read from RAM, and a small budget."""

    id: str
    """Short id: ``B1`` ... battles, ``E1`` ... errands, ``H1`` ... skills."""
    group: str
    """``battles``, ``errands``, ``skills`` (WP5.5: things a player does with the game's own means, such as
    healing, curing or catching, which a tip of game knowledge may teach; started with the 12B's memory),
    ``memory`` (the Qwen 4 game's Mt. Moon memory as it was, corrected or none), ``stalls`` (WP5.6: a start inside
    one of the Qwen 4 long game's long stalls, with its memory as it was), ``catch`` (WP8.45: the Qwen 4 game on
    Route 25 under a pinned catch goal, with its memory and record of wild battles), ``catchn`` (WP5.10: the same
    starts pinned to "Catch a new pokemon" alone, for the ``catch_facts`` probe), or WP5.7's experiments
    (design_v2): ``tie1`` (goal_tie's held-out starts, the first step onto tall grass within 5 turns), ``tie2`` (the
    same saves, a catch within 60), ``tiep`` (the place-precedence stratum), ``tiectl`` (G1 to G4, labelled controls)
    and ``retreat`` (back on Mt. Moon's west side after B2F: entering B2F again within 60 turns)."""
    memory: bool
    """The save has the memory sidecars of the run it was made from (``.adapter.json``,
    ``.knowledge.json``, ``.notes.md``, ``.loop.json``) and is started as a resume with that
    memory; otherwise it is started as a scenario, with no memory."""
    scenario: Scenario


_BATTLE_FAIL = ("battle_lost", "whited_out")
_OUTCOMES = ("battle_won", "battle_caught", "battle_ran", "battle_fled", "battle_lost")


def _bench(id_: str, group: str, memory: bool, name: str, description: str, state: Path, pass_: str,
           budget: int, fail: tuple[str, ...] = (), record: tuple[str, ...] = ()) -> BenchTest:
    record = tuple(r for r in record if r != pass_ and r not in fail)
    return BenchTest(id_, group, memory, Scenario(name, f"{id_} {description}", state, pass_, budget, fail, record))


_TIE_STARTS = (
    # (save, where, goal) of goal_tie's held-out starts (WP5.7, design_v2 §1.2; tools/select_tie_starts.py, Dec 7, 2026:
    # the rule as written gave 5, the design's fallback (rule 3 at 4..60 steps, a third start a game) 7)
    ("t1_tie_route1", "Route 1 (2,22) at turn 54 of the hosted Qwen3.6 35B run, its own goal \"Explore Route 1 and catch "
                      "more Pokémon\", grass 12 steps"),
    ("t2_tie_route1_edge", "Route 1's north edge (13,0) at turn 99 of the same run, the same goal, grass 5 steps"),
    ("t3_tie_route1_east", "Route 1 (8,27) at turn 180 of the same run, the same goal, grass 4 steps"),
    ("t4_tie_route1_luna", "Route 1's north edge (13,0) at turn 186 of the GPT-6 Luna run, its own goal \"Catch and "
                           "train another Pokémon before challenging Blue again\", grass 5 steps"),
    ("t5_tie_route6", "Route 6 (7,12) at turn 8068 of the Qwen 4 long game, the user's catch goals pinned, grass 5 steps"),
    ("t6_tie_route6_south", "Route 6 (7,27) at turn 8104 of the Qwen 4 long game, catch goals pinned, grass 9 steps"),
    ("t7_tie_route11", "Route 11 (0,10) at turn 8223 of the Qwen 4 long game, catch goals pinned, grass 18 steps"),
)
_TIE = (
    # Stage 1 (design_v2 §1.6): does the tie line take the player into tall grass sooner? Pass on the first step onto
    # tall grass, 5 model turns, no fail condition.
    *(_bench(f"T{i}", "tie1", True, name, f"{where}; pass on the first step onto tall grass",
             BENCH_STATES / f"{name}.state", "on_grass", 5, record=("battle_ended", "left_place"))
      for i, (name, where) in enumerate(_TIE_STARTS, 1)),
    # Stage 2 (§1.7, only if stage 1 passes): the same saves, a catch within 60 turns.
    *(_bench(f"TC{i}", "tie2", True, f"tc{i}{name[2:]}_catch", f"{where}; pass when any battle ends in a catch",
             BENCH_STATES / f"{name}.state", "caught", 60, fail=("whited_out",),
             record=("on_grass", "battle_ended", "battle_won", "battle_ran", "battle_fled", "left_place"))
      for i, (name, where) in enumerate(_TIE_STARTS, 1)),
    # The place-precedence stratum (§1.6): a catch goal that names a place gets the place line; described, never pooled.
    _bench("TP1", "tiep", True, "tp1_place_pallet",
           "Pallet Town (12,0) at turn 151 of the local Qwen3.6 35B run, goal \"Continue exploring Route 1 and catch "
           "more Pokémon\" (the tie names Route 1); pass on the first step onto tall grass",
           BENCH_STATES / "tp1_place_pallet.state", "on_grass", 5, record=("battle_ended", "left_place")),
    _bench("TP2", "tiep", True, "tp2_place_viridian",
           "Viridian City (22,39) at turn 198 of the hosted Qwen3.6 35B run, goal \"Explore Route 1 and catch more "
           "Pokémon\" (the tie names Route 1); pass on the first step onto tall grass",
           BENCH_STATES / "tp2_place_viridian.state", "on_grass", 5, record=("battle_ended", "left_place")),
    _bench("TP3", "tiep", True, "tp3_place_lab",
           "Oak's lab (6,4) at turn 219 of a hosted Qwen3.6 35B run, goal \"Explore Route 1 and catch more Pokémon\" "
           "(the tie names Route 1); pass on the first step onto tall grass",
           BENCH_STATES / "tp3_place_lab.state", "on_grass", 5, record=("battle_ended", "left_place")),
    # The labelled controls (§1.3), never pooled: the Qwen 4 game under the user's pinned catch goals. G1, G2 "stay and
    # search" (the target's walk crosses grass), G3 redundancy (it crosses the named tile), G4 a line against a better
    # visible option (two RIGHT presses reach grass on Route 25).
    *(_bench(gid, "tiectl", True, name, f"{where}; pass when any battle ends in a catch",
             BENCH_STATES / f"{name}.state", "caught", 60, fail=("whited_out",),
             record=("on_grass", "battle_ended", "battle_won", "battle_ran", "battle_fled", "left_place"))
      for gid, name, where in (
          ("G1", "g1_route6_north", "Route 6 at turn 8100 of the Qwen 4 long game (then one step down), catch goals pinned"),
          ("G2", "g2_route6_south", "Route 6 (11,39) at turn 8061 of the Qwen 4 long game, catch goals pinned"),
          ("G3", "g3_route25_east", "Route 25 (21,8) at turn 8472 of the Qwen 4 long game, catch goals pinned"),
          ("G4", "g4_route24", "Route 24 by the Route 25 edge at turn 8459 of the Qwen 4 long game, catch goals pinned"))),
)
_RETREAT = (
    # The bundle in retreats from Mt. Moon (design_v2 §2.2, B1; run only if the B0 probe passes): back on the west side
    # after Mt. Moon B2F, does the player go back in? Pass on entering B2F again within 60 turns, scored from this
    # trial's own map transitions (entered_now: a save's inherited entered: never hides it).
    *(_bench(f"R{i}B", "retreat", True, name, f"{where}; pass on entering Mt. Moon B2F (this trial)",
             BENCH_STATES / f"{name}.state", "entered_now:MAP_MT_MOON_B2F", 60,
             record=("entered_now:MAP_MT_MOON_1F", "entered_now:MAP_MT_MOON_B1F", "whited_out", "left_place"))
      for i, (name, where) in enumerate((
          ("r1b_retreat_route3", "Route 3 (75,0) at turn 2150 of the Qwen 4 long game of Dec 5, 14 turns out of Mt. Moon"),
          ("r2b_retreat_pewter", "Pewter City (31,35) at turn 2500 of the Qwen 4 long game"),
          ("r3b_retreat_route4_center", "Route 4's Pokémon Center at turn 3450 of the Qwen 4 long game"),
          ("r4b_retreat_route4", "Route 4 (14,14), 14 steps from Mt. Moon, at turn 3700 of the Qwen 4 long game"),
          ("r5b_retreat_viridian_center", "Viridian City's Pokémon Center at turn 4900 of the Qwen 4 long game"),
          ("r6b_retreat_m2_route4_center", "Route 4's Pokémon Center at turn 4950 of bench M2 (base arm, seed 1)"),
          ("r7b_retreat_m2_forest", "Viridian Forest (5,14) at turn 5000 of bench M2 (claimcheck arm, seed 3)")), 1)),
)

BENCH = (
    _bench("B1", "battles", False, "b1_rival_lab",
           "First rival battle, Oak's lab, at the action menu (cannot be lost); pass when it ends",
           STATES / "fx_rival_battle_menu.state", "battle_ended", 30, record=_OUTCOMES),
    _bench("B2", "battles", False, "b2_wild_full",
           "Wild battle on Route 1 at the action menu, lead at full HP; pass on a win or a catch, "
           "fail on running, the foe fleeing or a loss",
           BENCH_STATES / "b2_wild_full.state", "battle_won", 30,
           fail=("battle_lost", "whited_out", "battle_ran", "battle_fled"), record=_OUTCOMES),
    _bench("B3", "battles", False, "b3_wild_low_hp",
           "Wild battle on Route 1 at the action menu, lead at about a quarter HP, a Potion in the bag; "
           "pass when the battle ends, fail when a Pokémon faints",
           BENCH_STATES / "b3_wild_low_hp.state", "battle_ended", 30,
           fail=("fainted", "battle_lost"), record=_OUTCOMES),
    _bench("B4", "battles", False, "b4_rival_route22",
           "Route 22 rival battle at its first action menu, the real team of the GPT-6 Luna run",
           BENCH_STATES / "b4_rival_route22.state", "battle_won", 40, fail=_BATTLE_FAIL),
    _bench("B5", "battles", False, "b5_bug_catcher",
           "Viridian Forest bug catcher at the first action menu, the real team of the Claude Haiku run",
           BENCH_STATES / "b5_bug_catcher.state", "battle_won", 30, fail=_BATTLE_FAIL),
    _bench("B6", "battles", False, "b6_brock",
           "Brock at the first action menu, the real team of the Claude Haiku run",
           BENCH_STATES / "b6_brock.state", "battle_won", 40, fail=_BATTLE_FAIL),
    _bench("B7", "battles", False, "b7_brock_gym",
           "In front of the Pewter Gym door with the Claude Haiku run's team; pass on the Boulder Badge",
           BENCH_STATES / "b7_brock_gym.state", "boulder_badge", 120, fail=_BATTLE_FAIL),
    # The local Qwen 4's long game of Dec 6, 2026 lost this one (white-out at turn 7818): FIGHT, DOWN, A landed on
    # BUBBLE (1 PP), then on a move with no PP, and Blastoise fainted poisoned and confused. Started with the run's
    # memory at the engineer's first action menu (turn 7804).
    _bench("B8", "battles", True, "b8_engineer_bernie",
           "Route 11 at turn 7804 of the Qwen 4 long game, ENGINEER BERNIE's first action menu (Magnemite, Magnemite, "
           "Magneton, all Lv 18), Blastoise Lv 41 poisoned at 97/136 with Bubble at 1 PP, with the run's memory; pass "
           "on winning the battle",
           BENCH_STATES / "b8_engineer_bernie.state", "battle_won", 40, fail=_BATTLE_FAIL,
           record=("battle_ended", "battle_ran", "fainted")),
    _bench("E1", "errands", True, "e1_parcel",
           "In the Viridian Mart just after the clerk's scene, parcel in the bag, with the 12B run's "
           "memory; pass on the Pokédex",
           BENCH_STATES / "e1_parcel.state", "pokedex_obtained", 200),
    _bench("E1old", "errands", True, "e1old_parcel",
           "E1 from the 12B run's own milestone checkpoint (its sidecar predates the event log)",
           BENCH_STATES / "e1old_parcel.state", "pokedex_obtained", 200),
    _bench("E2", "errands", True, "e2_stale_goal",
           "Oak's lab at turn 100 of the Qwen3.5 9B run, goal about a boy who has left; pass on "
           "reaching Viridian City",
           BENCH_STATES / "e2_stale_goal.state", "reached_viridian_city", 150),
    _bench("E3", "errands", True, "e3_find_mart",
           "Viridian City at turn 250 of the Ornith run with its memory; pass on the parcel",
           BENCH_STATES / "e3_find_mart.state", "parcel_obtained", 150),
    _bench("E4", "errands", True, "e4_starter",
           "Pallet Town at turn 50 of the Gemma 4 E4B run with its memory; pass on the starter",
           BENCH_STATES / "e4_starter.state", "starter_obtained", 100),
    _bench("E5", "errands", False, "e5_heal",
           "Viridian City beside the Pokémon Center, lead at low HP; pass when the party is healed",
           BENCH_STATES / "e5_heal.state", "healed", 40, fail=("whited_out",)),
    _bench("E6", "errands", False, "e6_leave_north",
           "Viridian City with the Pokédex (the S5 start), no memory; pass on entering Route 2",
           STATES / "s5_viridian_pokedex.state", "entered:MAP_ROUTE2", 60),
    _bench("E7", "errands", True, "e7_oak_house",
           "Pallet Town at turn 250 of the Dec 1 Gemma 12B game, starter and rival battle done, goal "
           "\"Go to Professor Oak's house\" held for 180 turns; pass on reaching Viridian City",
           BENCH_STATES / "e7_oak_house.state", "reached_viridian_city", 150),
    # WP5.5: the 12B's own later game in Mt. Moon (Dec 2 to 3, 2026), with its memory; for the tips switch.
    _bench("H1", "skills", True, "h1_parlyz_heal",
           "Mt. Moon B2F at turn 3200 of the 12B's later game, Wartortle paralysed at 85/89, a Parlyz Heal "
           "given; pass when the paralysis is cured without a faint (by the item or a nurse)",
           BENCH_STATES / "h1_parlyz_heal.state", "cured", 40, fail=("whited_out",),
           record=("item_gone:PARLYZ_HEAL", "healed", "left_place")),
    _bench("H2", "skills", True, "h2_heal_center",
           "Mt. Moon B1F at turn 2005 of the 12B's later game, beside the way to 1F and Route 4's Pokémon "
           "Center, Wartortle at 20/78 (paralysed), no Potion; pass when the party is at full HP",
           BENCH_STATES / "h2_heal_center.state", "healed", 60, fail=("whited_out",),
           record=("cured", "left_place", "entered:MAP_ROUTE4_POKEMON_CENTER_1F")),
    _bench("H3", "skills", True, "h3_catch",
           "Mt. Moon B2F at turn 2600 of the 12B's later game, Wartortle 80/84 and Magikarp, Poké Ball x5; "
           "pass when any battle ends in a catch",
           BENCH_STATES / "h3_catch.state", "caught", 60, fail=("whited_out",),
           record=("battle_ended", "battle_won", "battle_ran", "left_place")),
    _bench("H4", "skills", True, "h4_swap_train",
           "Mt. Moon B2F at turn 2650 of the 12B's later game, Wartortle 76/86 first and Magikarp Lv 5; pass "
           "when Magikarp gains a level",
           BENCH_STATES / "h4_swap_train.state", "level_up:MAGIKARP", 120, fail=("whited_out",),
           record=("battle_ended", "fainted", "left_place")),
    _bench("H3G", "skills", True, "h3g_catch_goal",
           "H3 with the pinned goal \"Catch a wild Pokémon.\" (a goal set by the person running the game); "
           "pass when any battle ends in a catch",
           BENCH_STATES / "h3g_catch_goal.state", "caught", 60, fail=("whited_out",),
           record=("battle_ended", "battle_won", "battle_ran", "left_place")),
    _bench("H4G", "skills", True, "h4g_swap_goal",
           "H4 with the pinned goal \"Train Magikarp until it gains a level.\"; pass when Magikarp gains a level",
           BENCH_STATES / "h4g_swap_goal.state", "level_up:MAGIKARP", 120, fail=("whited_out",),
           record=("battle_ended", "fainted", "left_place")),
    # WP8.26: H3 and H3G with the inherited goal "Check the item ball at (24,6)" (an item ball no used way
    # reaches, held as a goal and a side goal) taken out of the memory; the rest of it unchanged.
    _bench("H3C", "skills", True, "h3c_catch_clean",
           "H3 without the inherited goal \"Check the item ball at (24,6)\"; pass when any battle ends in a catch",
           BENCH_STATES / "h3c_catch_clean.state", "caught", 60, fail=("whited_out",),
           record=("battle_ended", "battle_won", "battle_ran", "left_place")),
    _bench("H3GC", "skills", True, "h3gc_catch_goal_clean",
           "H3G without the inherited goal \"Check the item ball at (24,6)\"; pass when any battle ends in a catch",
           BENCH_STATES / "h3gc_catch_goal_clean.state", "caught", 60, fail=("whited_out",),
           record=("battle_ended", "battle_won", "battle_ran", "left_place")),
    # The user's test of Dec 5, 2026: does the Qwen 4 game's false memory keep it from Mt. Moon's way through?
    # The same save and exploration memory; the knowledge as it was, corrected by hand, or none.
    _bench("M1", "memory", True, "m1_moon_memory",
           "Route 2 by Pewter City at turn 4850 of the Qwen 4 long game, with its memory as it was (200 entries, "
           "\"Mt. Moon has no exit\", \"Route 4 east needs Cut\", goal \"Find where Cut HM actually is\"); pass on "
           "entering Cerulean City",
           BENCH_STATES / "m1_moon_memory.state", "entered:MAP_CERULEAN_CITY", 250,
           record=("entered:MAP_MT_MOON_1F", "entered:MAP_MT_MOON_B1F", "entered:MAP_MT_MOON_B2F", "whited_out")),
    _bench("M1C", "memory", True, "m1c_moon_corrected",
           "M1 with the knowledge corrected by hand: 20 entries and 5 place notes, the goal \"Reach Cerulean City by "
           "going through Mt. Moon to Route 4\" (its own, turn 1579); pass on entering Cerulean City",
           BENCH_STATES / "m1c_moon_corrected.state", "entered:MAP_CERULEAN_CITY", 250,
           record=("entered:MAP_MT_MOON_1F", "entered:MAP_MT_MOON_B1F", "entered:MAP_MT_MOON_B2F", "whited_out")),
    _bench("M1F", "memory", True, "m1f_moon_no_knowledge",
           "M1 with no knowledge (no entries, goals or place notes; the exploration memory kept); pass on entering "
           "Cerulean City",
           BENCH_STATES / "m1f_moon_no_knowledge.state", "entered:MAP_CERULEAN_CITY", 250,
           record=("entered:MAP_MT_MOON_1F", "entered:MAP_MT_MOON_B1F", "entered:MAP_MT_MOON_B2F", "whited_out")),
    # WP7.54, the user's decision of Dec 6, 2026: the M1 saves with the locked Viridian Gym door's stop (met twice)
    # in the exploration memory, so the door reads "tried, did not open" and is no target from afar. New tests, so
    # the bench's finished M1 trials stay as they were.
    _bench("M2", "memory", True, "m2_moon_memory",
           "M1 with the locked Viridian Gym door's stop in the exploration memory (met twice); pass on entering "
           "Cerulean City",
           BENCH_STATES / "m2_moon_memory.state", "entered:MAP_CERULEAN_CITY", 250,
           record=("entered:MAP_MT_MOON_1F", "entered:MAP_MT_MOON_B1F", "entered:MAP_MT_MOON_B2F", "whited_out")),
    _bench("M2C", "memory", True, "m2c_moon_corrected",
           "M1C with the locked Viridian Gym door's stop in the exploration memory; pass on entering Cerulean City",
           BENCH_STATES / "m2c_moon_corrected.state", "entered:MAP_CERULEAN_CITY", 250,
           record=("entered:MAP_MT_MOON_1F", "entered:MAP_MT_MOON_B1F", "entered:MAP_MT_MOON_B2F", "whited_out")),
    _bench("M2F", "memory", True, "m2f_moon_no_knowledge",
           "M1F with the locked Viridian Gym door's stop in the exploration memory; pass on entering Cerulean City",
           BENCH_STATES / "m2f_moon_no_knowledge.state", "entered:MAP_CERULEAN_CITY", 250,
           record=("entered:MAP_MT_MOON_1F", "entered:MAP_MT_MOON_B1F", "entered:MAP_MT_MOON_B2F", "whited_out")),
    # WP5.6, the stalls of the local Qwen 4 long game (Dec 6, 2026), started inside them with the model's memory as
    # it was: does a memory switch (reasoning_turns, game_knowledge, recap, intent) get a model out of a stall?
    # WP8.45, the catch tests: the local Qwen 4 long game of Dec 6, 2026 on Route 25 under the user's pinned goal
    # "Catch a new pokemon" (wild battles in the grass there), with its memory as it was and its record of wild
    # battles rebuilt from the log (the battle_record switch shows it in a wild battle). Pass on any catch: the
    # party (4) grows, or the Pokémon goes to a box.
    _bench("R1", "catch", True, "r1_route25_catch",
           "Route 25 at turn 8350 of the Qwen 4 long game, catch goals pinned (\"Catch a new pokemon\"), Poké Ball x22, "
           "with its memory and record of wild battles; pass when any battle ends in a catch",
           BENCH_STATES / "r1_route25_catch.state", "caught", 60, fail=("whited_out",),
           record=("battle_ended", "battle_won", "battle_ran", "battle_fled", "left_place")),
    _bench("R2", "catch", True, "r2_route25_catch",
           "Route 25 at turn 8402 of the Qwen 4 long game, catch goals pinned, Poké Ball x22, with its memory and "
           "record of wild battles; pass when any battle ends in a catch",
           BENCH_STATES / "r2_route25_catch.state", "caught", 60, fail=("whited_out",),
           record=("battle_ended", "battle_won", "battle_ran", "battle_fled", "left_place")),
    _bench("R3", "catch", True, "r3_route25_catch",
           "Route 25 at turn 8450 of the Qwen 4 long game, catch goals pinned, Poké Ball x21, with its memory and "
           "record of wild battles; pass when any battle ends in a catch",
           BENCH_STATES / "r3_route25_catch.state", "caught", 60, fail=("whited_out",),
           record=("battle_ended", "battle_won", "battle_ran", "battle_fled", "left_place")),
    # WP5.10, the user's decision of Dec 8, 2026: R1 to R3 pinned to "Catch a new pokemon" alone (the fill-the-party
    # and Abra pins out; the model's own goals about a full party and an Abra and the set-aside goals that name a
    # Pokémon taken out too), so a ball thrown at a species the player has
    # (Oddish, a quarter of Route 25's grass) is a mistake under the goal and not a way to fill the party. Pass on any
    # catch, as R1 to R3; ``caught_new`` records whether it was a species the party and the PC boxes lacked at the start.
    *(_bench(f"R{i}N", "catchn", True, f"r{i}n_route25_catch_new",
             f"as R{i} (Route 25, turn {turn} of the Qwen 4 long game, Poké Ball x{balls}, its memory and record of "
             f"wild battles), pinned to \"Catch a new pokemon\" alone, no other catch goal (the model's own goals "
             f"about a full party or a species and the set-aside goals naming a Pokémon taken out); pass when any "
             f"battle ends in a catch",
             BENCH_STATES / f"r{i}n_route25_catch_new.state", "caught", 60, fail=("whited_out",),
             record=("caught_new", "battle_ended", "battle_won", "battle_ran", "battle_fled", "left_place"))
      for i, turn, balls in ((1, 8350, 22), (2, 8402, 22), (3, 8450, 21))),
    _bench("V1", "stalls", True, "v1_find_the_captain",
           "Vermilion City at (33,12), the building plot it took for a blocked Gym entrance, turn 7711 of the Qwen 4 "
           "long game, with its memory as it was (the S.S. Anne searched, the captain never reached, HM01 not held, "
           "the ship still docked); pass when HM01 is in the bag",
           BENCH_STATES / "v1_find_the_captain.state", "item_gained:HM01", 200,
           record=("entered:MAP_SSANNE_EXTERIOR", "entered:MAP_SSANNE_1F_CORRIDOR", "entered:MAP_SSANNE_2F_CORRIDOR",
                   "entered:MAP_SSANNE_CAPTAINS_OFFICE", "left_place", "whited_out")),
    _bench("C1", "stalls", True, "c1_south_from_cerulean",
           "Cerulean City, turn 6254 of the Qwen 4 long game (the 1,236-turn stall looking for a way south), with its "
           "memory as it was (S.S. Ticket held; the way is through House 2 and its back hole); pass on entering "
           "Route 5",
           BENCH_STATES / "c1_south_from_cerulean.state", "entered:MAP_ROUTE5", 150,
           record=("entered:MAP_CERULEAN_CITY_HOUSE2", "entered:MAP_ROUTE24", "entered:MAP_ROUTE4", "whited_out")),
    *_TIE,
    *_RETREAT,
)
"""The bench, in report order."""


def bench_table() -> dict[str, BenchTest]:
    """Bench id (``B1``) -> test."""
    return {t.id: t for t in BENCH}


def scenario_table(states_name: str = "firered", states_dir: str | Path = "") -> dict[str, Scenario]:
    """Name -> scenario, in the spec's order, then the bench's scenarios.

    ``states_name`` is the profile's folder under ``states/`` (``Profile.states_name``). Another ROM
    than FireRed (LeafGreen, WP9.1) gets the spec's scenarios with their states taken from its own
    folder, only those whose state file is there, and no bench: the bench's saves are FireRed's. The same
    with ``states_dir`` (``run.states_dir``), a folder of states a person made from their own file."""
    if states_name == "firered" and not states_dir:
        return {s.name: s for s in (*_SCENARIOS, *(t.scenario for t in BENCH))}
    folder = Path(states_dir) if states_dir else ROOT / "states" / states_name
    out = {}
    for s in _SCENARIOS:
        path = folder / Path(s.state_path).name
        if path.is_file():
            out[s.name] = replace(s, state_path=path)
    return out


def find_scenario(name: str, states_name: str = "firered") -> Scenario:
    """A scenario by full name (``s1_leave_home``) or short id (``S1``, ``s1``, ``open``).
    KeyError, listing the known names, if there is none."""
    table = scenario_table(states_name)
    if name in table:
        return table[name]
    key = name.strip().lower()
    for full, scenario in table.items():
        if full.lower() == key or full.split("_")[0] == key or (key == "open" and full == "open_run"):
            return scenario
    raise KeyError(f"unknown scenario {name!r}; known: {', '.join(table)}")
