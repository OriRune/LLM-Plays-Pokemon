"""WP8.33: "What you have learned in this game", a section built only from what the player saw happen.

The model's own notes in Qwen 4 35B's long game (245 entries) had no measurable effect when removed, most were
over 1,000 turns old and many false ("Water Gun is super effective vs Flying types (one-shot Pidgey)": the game
never said so). ``harness.gen3.learned.Learned`` keeps what the game said of each move against each foe, what
each item did, where items were got, the badges and where, and the adapter's ``game_knowledge`` renders it
with the exploration memory's places, ranked by the battle, the place and the goals' words.

Without the ROM: the ledger on made-up boxes and readings, the section's budget and ranking, the core's
switch (shown only with it, logged always). With the ROM (``rom``): three checkpoints of that game
(``tests/fixtures/wp833/``: turn 5550 in the fight with Misty's Starmie, 7200 on Route 6 facing a wild
Butterfree, 7350 in the S.S. Anne), each with the ledger rebuilt from the logged turns 5168 on by
``tools/learned_from_log.py`` (every count checked against the records), and live acts from the 5550 save.
"""
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from harness.core.config import ConfigError, HelpConfig
from harness.core.prompt import GAME_KNOWLEDGE_TITLE, ReflectionReason, build_reflection_prompt
from harness.gen3.learned import Got, Learned, Reading, reading_from_data, _goal_words
from tests.test_goal_check import KB_ON, RoomsGame, kb, run
from tests.test_knowledge_loop import kb_reply
from tests.test_loop import last_user_text
from tests.test_prompt import ADAPTER_TEXT, build, make_config, observation, section

FIX = Path(__file__).resolve().parent / "fixtures" / "wp833"

SPECIES = {"STARMIE": "Starmie", "GEODUDE": "Geodude", "PIKACHU": "Pikachu", "RATTATA": "Rattata",
           "ODDISH": "Oddish", "PIDGEY": "Pidgey"}
MOVES = {"WATER GUN": "Water Gun", "BUBBLE": "Bubble", "TACKLE": "Tackle", "RAPID SPIN": "Rapid Spin",
         "QUICK ATTACK": "Quick Attack", "GROWL": "Growl"}
PARTY = {"BLASTOISE": "Blastoise"}


def ledger() -> Learned:
    return Learned(SPECIES, MOVES)


def battle(foe="Starmie", trainer=True, place="Cerulean City - Gym", items=None, money=100, box=None):
    return Reading("battle", place, foe=foe, trainer=trainer, party=dict(PARTY), moves=["Water Gun", "Bubble"],
                   items=dict(items or {"Potion": 3}), money=money, outcome="none", box=box)


def field(place="Cerulean City - Gym", outcome="won", items=None, money=100):
    return Reading("overworld", place, party=dict(PARTY), moves=["Water Gun", "Bubble"],
                   items=dict(items or {"Potion": 3}), money=money, outcome=outcome)


def act(led: Learned, start: Reading, end: Reading, boxes, feedback="", n=1):
    led.see(start, n)
    led.begin_act()
    led.see(end, n)
    led.end_act(boxes, feedback, n)


# --- the battle text -------------------------------------------------------------------------------

def test_a_move_the_game_judged_counts_against_the_foe_on_the_field():
    led = ledger()
    act(led, battle(), battle(), ["BLASTOISE used\nWATER GUN!", "It's not very effective…",
                                  "Foe STARMIE used\nRAPID SPIN!"])
    act(led, battle(), battle(), ["BLASTOISE used\nBUBBLE!", "A critical hit!", "It's not very effective…"], n=2)
    assert led.mine[("Water Gun", "Starmie")].to_json() == [1, 0, 1, 0, 0, 0, 0]
    assert led.mine[("Bubble", "Starmie")].weak == 1            # a critical hit between the move and its result
    assert led.foes["Starmie"].moves["Rapid Spin"].used == 1


def test_a_trainers_next_pokemon_takes_the_next_move_and_a_faint_is_a_knock_out():
    led = ledger()
    act(led, battle(), battle(foe="Geodude"), [
        "BLASTOISE used\nWATER GUN!", "It's not very effective…", "Foe STARMIE\nfainted!",
        "MISTY sent out\nGEODUDE!", "BLASTOISE used\nWATER GUN!", "It's super effective!", "Foe GEODUDE\nfainted!"])
    assert led.mine[("Water Gun", "Starmie")].ko == 1 and led.mine[("Water Gun", "Geodude")].super == 1
    assert led.mine[("Water Gun", "Geodude")].ko == 1


def test_items_and_unknown_names_are_not_moves_and_results_need_a_move_before_them():
    led = ledger()
    act(led, battle(), battle(), ["RED used\nPOTION!", "It's super effective!", "BLASTOISE used\nSURF!",
                                  "It's super effective!"])
    assert not led.mine and not led.foes.get("Starmie")


def test_a_battle_is_counted_once_with_its_place_and_its_outcome():
    """The boxes of the act a battle ended in are read after its last reading: the foe's last move must not open
    a second battle (before the fix each trainer battle that ended in an act was counted twice)."""
    led = ledger()
    act(led, battle(foe="Pikachu", place="S.S. Anne - 2F Room 2"), field(place="S.S. Anne - 2F Room 2"),
        ["Foe PIKACHU used\nQUICK ATTACK!", "BLASTOISE used\nWATER GUN!", "Foe PIKACHU\nfainted!",
         "Player defeated\nGENTLEMAN BROOKS!"])
    act(led, field(place="S.S. Anne - 2F Room 2"), field(place="S.S. Anne - 2F Room 4"), [], n=2)
    assert led.foes["Pikachu"].trainer == {"won": 1}
    assert led.foes["Pikachu"].places == {"S.S. Anne - 2F Room 2": 1}
    assert led.battles == {"wild": {}, "trainer": {"won": 1}}


def test_a_demonstration_is_not_the_players():
    led = ledger()
    demo = dataclasses.replace(battle(foe="Pidgey", trainer=False), demo=True)
    act(led, demo, field(outcome="caught"), ["Wild PIDGEY used\nGROWL!"])
    assert not led.foes and led.battles == {"wild": {}, "trainer": {}}


# --- items ---------------------------------------------------------------------------------------

def test_an_item_that_left_the_bag_with_its_effect_is_a_use():
    led = ledger()
    act(led, battle(items={"Potion": 3}), battle(items={"Potion": 2}),
        ["BLASTOISE's HP was restored\nby 20 point(s).", "Foe STARMIE used\nRAPID SPIN!"])
    act(led, field(items={"Antidote": 1, "Potion": 2}), field(items={"Antidote": 1, "Potion": 2}),
        ["It won't have any effect."], feedback="Chose USE. Antidote was not used: it is still in your bag (x1).", n=2)
    assert led.items["Potion"].used == 1 and led.items["Potion"].hp == [20]
    assert led.items["Antidote"].no_effect == 1 and led.items["Antidote"].used == 0


def test_selling_tossing_and_handing_over_are_no_use():
    led = ledger()
    act(led, field(items={"Nugget": 1}, money=100), field(items={}, money=5100), ["Here you go!"])
    act(led, field(items={"Potion": 3}), field(items={"Potion": 1}), ["Threw away 2 POTIONS."], n=2)
    act(led, field(items={"Oak's Parcel": 1}), field(items={}), ["OAK: Oh, RED! This is my parcel."], n=3)
    assert not led.items


def test_where_items_were_got_and_the_badges_come_from_the_event_log():
    @dataclasses.dataclass
    class E:
        act: int
        place: str
        facts: list
        kinds: list
        texts: list
        bought: list
        open: bool = False

    led = ledger()
    led.take_events([E(5, "Cerulean City - Mart", ["the bag gained Super Potion"], ["item_gained"], [], ["Super Potion"]),
                     E(9, "S.S. Anne - 1F Room 2", ["the bag gained TM31 Brick Break"], ["item_gained"],
                       ["RED found a TM31!"], []),
                     E(12, "Cerulean City - Gym", ["you received the CASCADE BADGE"], ["badge"], [], []),
                     E(13, "Route 9", ["the bag gained Potion"], ["item_gained"], [], [], open=True)])
    assert led.got == {"Super Potion": Got("Cerulean City - Mart", "bought", 5),
                       "TM31 Brick Break": Got("S.S. Anne - 1F Room 2", "found", 9)}
    assert [s.fact for s in led.story] == ["you received the CASCADE BADGE"]


def test_the_ledger_round_trips_and_a_load_keeps_the_larger_counts():
    led = ledger()
    act(led, battle(), battle(), ["BLASTOISE used\nWATER GUN!", "It's not very effective…"])
    saved = led.to_json()
    act(led, battle(), battle(), ["BLASTOISE used\nWATER GUN!", "It's not very effective…"], n=2)
    led.load_json(saved)                                        # a checkpoint load in a running trial
    assert led.mine[("Water Gun", "Starmie")].weak == 2
    fresh = ledger()
    fresh.load_json(saved)
    assert fresh.to_json() == saved


def test_a_reading_from_a_logged_turn():
    data = {"mode": "battle", "location": "Route 6", "mode_text": "What will BLASTOISE do?\n> FIGHT  BAG",
            "mode_detail": "battle_action_menu", "money": 3954,
            "party": [{"state": "ok", "species": "Blastoise", "nickname": "BLASTOISE", "hp": 30, "max_hp": 127,
                       "moves": [{"name": "Water Gun"}, {"name": "Tackle"}]}],
            "battle": {"is_trainer": False, "battlers": [
                {"side": "player", "nickname": "BLASTOISE", "species": "Blastoise", "absent": False},
                {"side": "opponent", "nickname": "BUTTERFREE", "species": "Butterfree", "absent": False}]},
            "snapshot": {"bag": {"Items": [{"item_id": 13, "name": "Potion", "quantity": 14}]},
                         "last_battle_outcome": "none", "player_name": "RED"}}
    r = reading_from_data(data)
    assert (r.foe, r.trainer, r.low, r.items, r.moves) == ("Butterfree", False, True, {"Potion": 14},
                                                          ["Water Gun", "Tackle"])
    assert r.box is None                                     # a menu is no message box
    msg = reading_from_data({**data, "mode_detail": "battle_message", "mode_text": "Wild BUTTERFREE\nappeared!"})
    assert msg.box == "Wild BUTTERFREE\nappeared!" and reading_from_data({"intro": True}) is None


# --- the text ------------------------------------------------------------------------------------

def test_the_text_says_nothing_before_anything_is_known_and_keeps_to_its_budget():
    led = ledger()
    assert led.text(None, None, 1) is None
    for n in range(40):
        act(led, battle(foe="Geodude"), battle(foe="Geodude"),
            ["BLASTOISE used\nWATER GUN!", "It's super effective!"], n=n)
    led.got = {f"Item {i}": Got(f"Place {i}", "found", i) for i in range(30)}
    led._last.items.update({f"Item {i}": 1 for i in range(30)})
    text = led.text(None, None, 50, tokens=120)
    assert -(-len(text) // 4) <= 120
    assert text.startswith("Battles:\n- Now against Geodude: your moves on it: Water Gun used 40 times, "
                           "super effective 40 times.")
    assert "more" in text


def test_places_next_to_here_the_centers_and_the_stops_that_hold():
    from harness.gen3.explore import Exit, Explorer, MapMemory, Person
    ex = Explorer()
    ex.maps["3.0"] = MapMemory("3.0", "Pallet Town", 24, 20)
    ex.maps["4.5"] = MapMemory("4.5", "Viridian City - Pokémon Center 1F", 14, 9)
    road = ex.maps["3.19"] = MapMemory("3.19", "Route 1", 24, 40)
    road.exits = {(10, 0): Exit("edge", "up", True, "Viridian City", None, "3.1"),
                  (10, 39): Exit("edge", "down", False, None, "Pallet Town", None, "3.0")}
    road.people = {1: Person("man", "person", 3, 4, True, quote="The ledges only go one way. > YES NO"),
                   2: Person("girl", "person", 8, 8, False)}
    road.signs = {(6, 30): "ROUTE 1 PALLET TOWN - VIRIDIAN CITY"}
    ex.record_stop("3.19", (5, 5), "Hey! Wait! Don't go out!", 2)
    led = ledger()
    led.see(field(place="Pallet Town"), 1)
    text = led.text(ex, "3.0", 10, ["Get to the forest"], 400, {"3.19": 1, "4.5": 3}, stop_words=ex.stop_words)
    assert "- Pokémon Centers you have been in, nearest first: Viridian City (3 exits away)." in text
    assert ('- Route 1 (1 exit away): ways out lead to Viridian City (north edge at x=10), Pallet Town (south edge '
            'at x=10); man (3,4) '
            'said "The ledges only go one way."; sign (6,30) "ROUTE 1 PALLET TOWN - VIRIDIAN CITY".') in text
    assert '- The way was stopped, and still is: in Route 1 at (5,5), by "Hey! Wait! Don\'t go out!"' in text
    assert "girl" not in text                               # nobody talked to: nothing to tell of her
    assert text.endswith("(in all: 3 places been in.)")


def test_goal_words_leave_out_the_words_every_goal_has():
    assert _goal_words(["Find the captain on the top floor of S.S. Anne",
                        "Check if there's a way south from Cerulean that I haven't found"]) == {"captain", "anne",
                                                                                               "cerulean"}


# --- the core: the switch ----------------------------------------------------------------------------

KNOWN = "Battles:\n- Water Gun: the game said it was super effective against Geodude (twice)."


def test_the_section_comes_before_the_goals_only_with_the_switch(tmp_path):
    on = build(make_config(**KB_ON, game_knowledge=True), tmp_path, knowledge=kb(), game_knowledge=KNOWN)
    names = [name for name, _ in on.sections]
    assert section(on, "game_knowledge") == f"## {GAME_KNOWLEDGE_TITLE}\n{KNOWN}"
    assert names.index("game_knowledge") < names.index("goals")
    off = build(make_config(**KB_ON), tmp_path, knowledge=kb(), game_knowledge=KNOWN)
    assert off.text == build(make_config(**KB_ON), tmp_path, knowledge=kb()).text      # byte for byte
    assert "game_knowledge" not in dict(build(make_config(game_knowledge=True), tmp_path).sections)   # nothing yet
    reason = ReflectionReason(turns=4)
    config = make_config(**KB_ON, reflection=True, game_knowledge=True)
    refl = build_reflection_prompt(config, ADAPTER_TEXT, observation(), kb(), [], reason, turn=9, game_knowledge=KNOWN)
    assert KNOWN in dict(refl.sections)["game_knowledge"]


def test_the_switch_needs_the_facts():
    with pytest.raises(ConfigError):
        HelpConfig(game_knowledge=True, ram_facts=False)
    assert HelpConfig(game_knowledge=True).game_knowledge


class KnowingGame(RoomsGame):
    def __init__(self):
        super().__init__()
        self.asked: list[tuple[list[str], int]] = []

    def game_knowledge(self, words, tokens):
        self.asked.append((list(words), tokens))
        return KNOWN


TURNS = [kb_reply(goals=["Read the sign at (5,14)"]), kb_reply(), kb_reply()]


def test_the_loop_asks_with_the_goals_logs_always_and_shows_under_the_switch(tmp_path):
    game = KnowingGame()
    model, records = run(tmp_path / "on", game, TURNS, game_knowledge=True)
    assert f"## {GAME_KNOWLEDGE_TITLE}\n{KNOWN}" in last_user_text(model.of("turn")[1])
    assert game.asked[1] == (["Read the sign at (5,14)"], 400)
    assert all(r.extra["game_knowledge"] == KNOWN for r in records)
    model, records = run(tmp_path / "off", KnowingGame(), TURNS)
    assert GAME_KNOWLEDGE_TITLE not in last_user_text(model.of("turn")[1])
    assert records[1].extra["game_knowledge"] == KNOWN
    model, records = run(tmp_path / "none", RoomsGame(), TURNS, game_knowledge=True)
    assert all("game_knowledge" not in r.extra for r in records)


# --- on the real game ----------------------------------------------------------------------------

GOALS = {
    5550: ["Beat Misty to obtain HM01 Cut", "Explore Cerulean City for items and NPCs",
           "Visit the Bike Shop in Cerulean City"],
    7200: ["Find a way to reach Vermilion City without Cut", "Explore Route 4 middle part for NPCs, signs, and items"],
    7350: ["Heal Blastoise's poison and HP at a Pokémon Center or bed", "Find the captain on the top floor of S.S. Anne",
           "Battle the Vermilion City Gym Leader (Lt. Surge)"],
}


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True, choice_types=False)


def _resume(adapter, turn):
    adapter.resume(FIX / f"qwen4_turn{turn}.state")
    adapter.observe()
    return adapter.game_knowledge(GOALS[turn], 400)


@pytest.mark.rom
def test_rom_in_the_fight_with_starmie(adapter):
    text = _resume(adapter, 5550)
    assert -(-len(text) // 4) <= 400
    assert text.startswith(
        "Battles:\n- Now against Starmie: your moves on it: Water Gun used 20 times, not very effective 20 times; "
        "Withdraw used 18 times; Bubble used once, not very effective once; its moves seen: Water Pulse (used 20 "
        "times, not very effective 7 times), Recover, Swift, Rapid Spin.\n- Water Gun: the game said it was super "
        "effective against Geodude (4 times); not very effective against Starmie (20 times)")
    assert "- Super Potion (you hold 6): used 5 times: restored 25 to 50 HP." in text
    assert "Cerulean City (here), LEADER MISTY not beaten yet" in text
    assert "Cerulean City - Bike Shop (2 exits away): ways out lead to Cerulean City (west part) (5,8)" in text


@pytest.mark.rom
def test_rom_live_acts_add_to_the_ledger(adapter):
    from harness.core.interfaces import WalkAround
    from harness.core.reply import action_from_json
    _resume(adapter, 5550)

    def do(*items):
        return adapter.act([action_from_json(x, "actions") for x in items], auto_advance_text=True,
                           walk_around=WalkAround(2.0, 4))

    r = do({"choose": "FIGHT"}, {"choose": "BUBBLE"})
    assert "It's not very effective…" in r.seen_text
    assert adapter.learned.mine[("Bubble", "Starmie")].weak == 2
    r = do({"choose": "BAG"}, {"choose": "POTION"}, {"choose": "USE"}, {"choose": "WARTORTLE"})
    assert "Bag lost Potion x1" in r.feedback
    assert adapter.learned.items["Potion"].used == 4 and adapter.learned.items["Potion"].hp == [20]
    adapter.observe()
    assert "Bubble used twice, not very effective twice" in adapter.game_knowledge(GOALS[5550], 400)


@pytest.mark.rom
def test_rom_on_route_6_and_in_the_ship(adapter):
    text = _resume(adapter, 7200)
    assert "Now against" not in text                     # a wild Butterfree, never met before: nothing to say
    assert "- Met in battle in Route 6: Oddish (twice)." in text
    assert ('Route 5 (part around (18,18)) (4 exits away): sign (32,32) "UNDERGROUND PATH CERULEAN CITY - '
            'VERMILION CITY".') in text                  # "Vermilion" of a goal, on one sign only
    text = _resume(adapter, 7350)
    assert "- Met in battle in S.S. Anne - 2F Room 4: Pikachu (once); Rattata (once)." in text
    assert "Battles counted so far: 37 wild (23 won, 14 ran); 31 with trainers (31 won)." in text
    assert "- S.S. Anne - 2F Corridor (1 exit away): ways out lead to 1F Corridor (2,2), 2F Room 1 (6,10)" in text
    assert "Pidgey" not in text.split("Items:")[0].split("Water Gun:")[1].split("not very")[0]   # never "super" vs Pidgey
