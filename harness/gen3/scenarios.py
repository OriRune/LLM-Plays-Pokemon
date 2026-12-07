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

from dataclasses import dataclass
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
    one of the Qwen 4 long game's long stalls, with its memory as it was) or ``catch`` (WP8.45: the Qwen 4 game on
    Route 25 under a pinned catch goal, with its memory and record of wild battles)."""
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
)
"""The bench, in report order."""


def bench_table() -> dict[str, BenchTest]:
    """Bench id (``B1``) -> test."""
    return {t.id: t for t in BENCH}


def scenario_table() -> dict[str, Scenario]:
    """Name -> scenario, in the spec's order, then the bench's scenarios."""
    return {s.name: s for s in (*_SCENARIOS, *(t.scenario for t in BENCH))}


def find_scenario(name: str) -> Scenario:
    """A scenario by full name (``s1_leave_home``) or short id (``S1``, ``s1``, ``open``).
    KeyError, listing the known names, if there is none."""
    table = scenario_table()
    if name in table:
        return table[name]
    key = name.strip().lower()
    for full, scenario in table.items():
        if full.lower() == key or full.split("_")[0] == key or (key == "open" and full == "open_run"):
            return scenario
    raise KeyError(f"unknown scenario {name!r}; known: {', '.join(table)}")
