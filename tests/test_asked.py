"""WP7.30: what the game last asked (``EventLog.asked_text``, ``Observation.asked_text``).

Without the ROM, on the fake game of ``tests/test_events.py``: the parcel request stands while the
parcel is in the bag and Oak's request replaces it once it is delivered; a request that handed nothing
over lapses (a newer request, or an event ``LAPSE_ACTS`` acts later); no line from a wild battle, an
item found, a purchase, a battle with a trainer or plain chatter; the line's form and length; the
state's round trip, with a scene that was open at the save going on after the load.

With the ROM (marked ``rom``): the clerk's scene through ``act`` gives the line; a save taken right
after the scene, and one taken box by box with the request on screen before the parcel was handed
over, both resumed into a fresh adapter, give the line; Oak's Pokédex scene ends the parcel's line
and gives Oak's; buying a new kind of item in the Mart gives none.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.core.interfaces import Button, Press, Scenario, WalkTo
from harness.gen3 import events as ev
from harness.gen3.events import EventLog
from tests.test_events import MART, OAK_DEX, Game, _act, _battle, _start

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "events"
READER = ROOT / "tests" / "fixtures" / "reader"
STATES = ROOT / "states" / "firered"

GRASS = ["OAK: Hey! Wait!\nDon't go out!", "OAK: It's unsafe! Wild POKéMON live\nin tall grass!",
         "You need your own POKéMON for\nyour protection.", "I know!\nHere, come with me!"]
"""Oak in the grass (the boxes as ``act`` collected them in the Nov 29 12B run)."""


def _mart(log: EventLog, game: Game) -> None:
    game.location = "Viridian City - Mart"
    _act(log, game, MART[:3], lambda: game.say(MART[3]), lambda: game.items.update({349: "Oak's Parcel"}))
    _act(log, game, MART[4:], lambda: game.say(None))


def _idle(log: EventLog, game: Game, n: int) -> None:
    for _ in range(n):
        _act(log, game, ())


def test_the_parcel_stands_while_held_and_oaks_request_replaces_it_when_it_is_delivered():
    log, game = _start()
    assert log.asked_text() is None
    _mart(log, game)
    text = log.asked_text()
    assert text == ('2 turns ago, in Viridian City - Mart: "Hey! You came from PALLET TOWN? You know PROF. OAK, right? '
                    'His order came in. Can I get you to take it to him?" You were given Oak\'s Parcel, which is still '
                    'in your bag.')
    assert ev._tokens(text) <= 60
    game.location = "Route 1"
    _idle(log, game, 60)                                    # a long walk: nothing ends it
    _battle(log, game, "won", trainer=True)                 # nor a later event
    game.location = "Pallet Town"
    _act(log, game, (), lambda: game.items.update({13: "Potion"}))
    assert log.asked_text().startswith("64 turns ago, in Viridian City - Mart:")
    _act(log, game, (), lambda: game.items.pop(4))         # the Poké Ball the game started with is gone
    game.location = "Pallet Town - Professor Oak's Lab"

    def deliver():
        game.say(OAK_DEX[4])
        game.items.pop(349)
    _act(log, game, OAK_DEX[:4], deliver)
    _act(log, game, OAK_DEX[5:18], lambda: game.say(OAK_DEX[18]), lambda: game.items.update({4: "Poké Ball"}))
    _act(log, game, OAK_DEX[19:], lambda: game.say(None))
    text = log.asked_text()
    assert text == ("3 turns ago, in Pallet Town - Professor Oak's Lab: \"But, I'm too old. I can't get the job done. "
                    "So, I want you two to fulfill my dream for me. Get moving, you two.\"")
    # the Poké Balls are given to be used, not delivered: they hold nothing up (Dec 8, 2026; the Codex Sol game
    # showed this line, with "You were given Poké Ball, which is still in your bag.", on 330 prompts)
    for _ in range(ev.LAPSE_ACTS):
        _act(log, game, ())
    _act(log, game, (), lambda: game.items.update({14: "Antidote"}))        # any event LAPSE_ACTS later
    assert log.asked_text() is None                         # it lapses as a request that handed nothing over


CLERK_R1 = ["Hi! I work at a POKéMON MART.", "It's part of a convenient chain\nselling all sorts of items.",
            "Please, visit us in VIRIDIAN CITY.", "I know, I'll give you a sample.\nHere you go!", "Obtained the POTION!",
            "RED put the POTION away in the\nBAG's ITEMS POCKET."]
"""The Route 1 clerk's sample, as the Nov 30 Ornith 9B run's replay collected it."""


def test_the_route_1_clerks_sample_is_a_request_until_a_newer_one_hands_something_over():
    log, game = _start()
    game.location = "Route 1"
    _act(log, game, CLERK_R1[:4], lambda: game.say(CLERK_R1[4]), lambda: game.items.update({13: "Potion"}))
    _act(log, game, CLERK_R1[5:], lambda: game.say(None))
    assert log.asked_text() == ("2 turns ago, in Route 1: \"Hi! I work at a POKéMON MART. It's part of a convenient chain "
                                "selling all sorts of items. Please, visit us in VIRIDIAN CITY.\"")   # a sample to use
    _mart(log, game)
    assert "Can I get you to take it to him?" in log.asked_text()
    _act(log, game, (), lambda: game.items.pop(349))       # (not how it is delivered: no request with it)
    assert log.asked_text() is None                         # the clerk's sample does not come back


def test_the_poke_balls_already_held_are_not_handed_over_and_the_request_then_lapses():
    log, game = _start()                                    # the fake game starts with a Poké Ball
    _mart(log, game)
    game.location = "Pallet Town - Professor Oak's Lab"

    def deliver():
        game.say(OAK_DEX[4])
        game.items.pop(349)
    _act(log, game, OAK_DEX[:4], deliver)
    _act(log, game, OAK_DEX[5:], lambda: game.say(None))
    assert "Get moving, you two." in log.asked_text()
    assert "You were given" not in log.asked_text()
    _idle(log, game, ev.LAPSE_ACTS + 5)
    assert "Get moving, you two." in log.asked_text()       # no event since: it still stands
    game.location = "Viridian City"
    _act(log, game, (), lambda: game.milestones.add("reached_viridian_city"))
    assert log.asked_text() is None


def test_a_request_that_handed_nothing_over_lapses_at_an_event_long_enough_after_it():
    log, game = _start()
    game.location = "Pallet Town"

    def grass():
        game.say(GRASS[0])
        game.vars[2] = 1
    _act(log, game, (), grass)
    _act(log, game, GRASS[1:], lambda: game.say(None))
    assert log.asked_text() == '2 turns ago, in Pallet Town: "OAK: Hey! Wait! Don\'t go out! ... I know! Here, come with me!"' \
        or log.asked_text().endswith('I know! Here, come with me!"')
    _act(log, game, ("RED received the CHARMANDER!",), lambda: game.party.update({222: "Charmander"}))
    assert log.asked_text().endswith('Here, come with me!"')            # too soon after it to end it
    _idle(log, game, ev.LAPSE_ACTS)
    _act(log, game, ("RED got ¥80 for winning!",), lambda: game.flags.__setitem__(3, 1) or game.say("Smell ya!"))
    _act(log, game, (), lambda: game.say(None))
    assert log.events[-1].facts == [ev.FACT_SCENE]
    assert log.asked_text() is None


def test_a_newer_request_replaces_one_that_handed_nothing_over_and_an_item_request_comes_back():
    log, game = _start()
    _mart(log, game)
    game.location = "Pallet Town"

    def grass():
        game.say(GRASS[-1])                             # still on screen: no more of the scene yet (WP7.86)
        game.vars[2] = 1
    _act(log, game, GRASS[:-1], grass)
    assert log.asked_text().endswith('Here, come with me!"')       # newer, though the parcel is held
    _act(log, game, (), lambda: game.say(None))
    _idle(log, game, ev.LAPSE_ACTS)
    _act(log, game, (), lambda: game.party.update({222: "Pidgey"}))
    assert "Can I get you to take it to him?" in log.asked_text()   # the parcel is still held


def test_no_line_from_a_wild_battle_an_item_found_a_purchase_a_trainer_battle_or_chatter():
    log, game = _start()
    _battle(log, game, "won")                                              # a wild battle
    _act(log, game, ("RED found a POTION!", "RED put the POTION\nin the ITEMS POCKET."),
         lambda: game.items.update({13: "Potion"}))                         # an item ball
    _act(log, game, ("Hi! I like shorts! They're comfy and\neasy to wear!",), lambda: game.say("Come on!"))
    _act(log, game, (), lambda: game.say(None))                            # chatter: no change, no event
    assert log.asked_text() is None and len(log.events) == 1

    def buy():
        game.say("ANTIDOTE? Certainly.\nHow many would you like?", "quantity")
        game.items[14] = "Antidote"

    def pay():
        game.money = 2900
    game.money = 3000
    _act(log, game, ("Please come again!",), buy, pay, lambda: game.say(None))
    assert log.events[-1].bought == ["Antidote"] and log.asked_text() is None
    log2, game2 = _start()
    _act(log2, game2, ("BLUE: Come on, RED!\nTake me on!",), lambda: None)
    _battle(log2, game2, "won", trainer=True)
    assert log2.events[-1].kinds == ["trainer"] and log2.asked_text() is None

    def leader():                                       # a challenge, the battle, a badge and an item after it
        game2.mode, game2.detail, game2.trainer, game2.text = "battle", "battle_action_menu", True, "What will?"

    def won():
        game2.mode, game2.detail, game2.text, game2.outcome = "overworld", "dialog", "Wait! Take this with you.", "won"
        game2.badges[0] = True
        game2.items[289] = "TM39"
    _act(log2, game2, ("Fine, then!\nShow me your best!", "Player defeated\nLEADER BROCK!",
                       "RED received the BOULDERBADGE!"), leader, won)
    _act(log2, game2, ("RED received TM39.",), lambda: game2.say(None))
    assert {"trainer", "badge", "item_gained"} <= set(log2.events[-1].kinds) and log2.asked_text() is None


def test_the_asking_words_are_language_not_scenes():
    asks = ["His order came in.\nCan I get you to take it to him?", "So, I want you two to fulfill my\ndream for me.",
            "Get moving, you two.", "I know!\nHere, come with me!", "Please, visit us in VIRIDIAN CITY.",
            "Bring it back to me!", "Take this to my sister in the next town."]
    not_asks = ["Go! CHARMANDER!", "CATERPIE, that's enough! Come back!", "Take care!", "Please come again!",
                "You must be talented as a POKéMON\nTRAINER.", "POTION? Certainly.\nHow many would you like?",
                "Do you want to give a nickname to\nthis BULBASAUR?", "BLUE: I'll take this one, then!",
                "Go on, choose!", "Maybe you should take a quick rest.", "OAK: RED and BLUE.\nTake these with you.",
                "Wait! Take this with you.", "And here, take this, too."]
    assert [a for a in asks if not ev._ASKS.search(ev._flat(a))] == []
    assert [a for a in not_asks if ev._ASKS.search(ev._flat(a))] == []


def test_the_line_round_trips_and_a_scene_open_at_the_save_goes_on_after_the_load():
    log, game = _start()
    _mart(log, game)
    saved = log.to_json()
    fresh = EventLog()
    fresh.load_json(saved)
    game.see(fresh)
    assert fresh.asked_text() == log.asked_text()
    log, game = _start()                                    # box by box: the save comes before the parcel
    game.location = "Viridian City - Mart"
    _act(log, game, (), lambda: game.say(MART[0]))
    _act(log, game, (), lambda: game.say(MART[1]))
    _act(log, game, (), lambda: game.say(MART[2]))
    saved = log.to_json()
    assert saved["recent"][-1][1] == [MART[2]]
    fresh = EventLog()
    fresh.load_json(saved)
    _act(fresh, game, (), lambda: game.say(MART[3]), lambda: game.items.update({349: "Oak's Parcel"}))
    _act(fresh, game, (), lambda: game.say(None))
    assert "Can I get you to take it to him?" in fresh.asked_text()
    log, game = _start()                                    # the save in the middle of an open scene
    _act(log, game, (), lambda: game.say(OAK_DEX[4]), lambda: game.items.pop(4))
    assert log.events[-1].open
    fresh = EventLog()
    fresh.load_json(log.to_json())
    assert fresh.events[-1].open
    _act(fresh, game, OAK_DEX[5:], lambda: game.say(None))
    assert "Get moving, you two." in fresh.asked_text()
    old = {"acts": 3, "events": [{"act": 2, "place": "Viridian City - Mart", "facts": ["the bag gained Oak's Parcel"],
                                  "kinds": ["item_gained"], "texts": MART, "open": False}]}   # before WP7.30
    fresh = EventLog()
    fresh.load_json(old)
    assert "Can I get you to take it to him?" in fresh.asked_text()


def test_a_request_is_kept_when_the_log_is_full():
    log, game = _start()
    _mart(log, game)
    for i in range(ev.KEPT + 5):
        _act(log, game, (), lambda i=i: game.party.update({1000 + i: f"Mon{i}"}))
    assert len(log.events) == ev.KEPT
    assert "Can I get you to take it to him?" in log.asked_text()


# --- the real game -------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


def _fresh(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


def _begin(adapter, path: Path):
    adapter.start(Scenario(path.stem, path.stem, path, None, 1), 0)
    return adapter.observe()


CLERK = "Can I get you to take it to him?\" You were given Oak's Parcel, which is still in your bag."


@pytest.mark.rom
def test_rom_the_clerks_request_after_the_scene_and_after_a_resume_into_a_fresh_adapter(adapter, rom_path, tmp_path):
    assert _begin(adapter, FIX / "viridian_mart_door.state").asked_text is None
    adapter.act([Press(Button.UP)], auto_advance_text=True)
    o = adapter.observe()
    assert o.asked_text.startswith('1 turn ago, in Viridian City - Mart: "') and o.asked_text.endswith(CLERK)
    save = tmp_path / "turn_000310.state"
    adapter.save_checkpoint(save)
    fresh = _fresh(rom_path)
    fresh.resume(save)
    assert fresh.observe().asked_text == o.asked_text
    fresh.act([Press(Button.DOWN)])
    assert fresh.observe().asked_text.startswith("2 turns ago, in Viridian City - Mart:")
    fresh.resume(save, keep_memory=False)
    assert fresh.observe().asked_text is None


@pytest.mark.rom
def test_rom_a_save_with_the_request_on_screen_before_the_parcel_still_gives_the_line(adapter, rom_path, tmp_path):
    _begin(adapter, FIX / "viridian_mart_door.state")
    adapter.act([Press(Button.UP)])
    for _ in range(6):
        if "Can I get you to take it to him?" in (adapter.observe().dialog_text or ""):
            break
        adapter.act([Press(Button.A)])
    o = adapter.observe()
    assert "Can I get you to take it to him?" in o.dialog_text and o.asked_text is None
    assert adapter.events.events == []                          # nothing handed over yet
    save = tmp_path / "request_on_screen.state"
    adapter.save_checkpoint(save)
    fresh = _fresh(rom_path)
    fresh.resume(save)
    for _ in range(6):
        fresh.act([Press(Button.A)])
        if fresh.observe().facts["mode_detail"] == "free":
            break
    assert fresh.observe().asked_text.endswith(CLERK)


@pytest.mark.rom
def test_rom_oaks_scene_ends_the_parcels_line_and_gives_oaks(adapter):
    _begin(adapter, READER / "lab_with_parcel.state")
    adapter.events.load_json({"acts": 1, "events": [{"act": 1, "place": "Viridian City - Mart", "texts": MART,
                                                     "facts": ["the bag gained Oak's Parcel"], "kinds": ["item_gained"]}]})
    assert adapter.observe().asked_text.endswith(CLERK)
    adapter.act([WalkTo(6, 3), Press(Button.A)], auto_advance_text=True)
    text = adapter.observe().asked_text
    assert text.startswith("1 turn ago, in Pallet Town - Professor Oak's Lab: \"")
    assert "So, I want you two to fulfill my dream for me. Get moving, you two.\"" in text
    assert text.endswith('Get moving, you two."')               # the Poké Balls hold nothing up


@pytest.mark.rom
def test_rom_buying_a_new_kind_of_item_asks_nothing(adapter):
    """"Please come again!" ends the purchase's scene: without ``bought`` it would read as a request."""
    _begin(adapter, READER / "viridian_pokedex.state")
    adapter.act([WalkTo(36, 19)])                               # into the Mart
    adapter.act([WalkTo(4, 3)])
    # LEFT faces the clerk; A: BUY / SELL / SEE YA!; A: BUY; DOWN DOWN: ANTIDOTE; A: x01; A: YES;
    # A: "Here you are!"; A: the list again; B: "anything else?"; B: "Please come again!"; B: closed
    for b in "LEFT A A DOWN DOWN A A A A B B B".split():
        adapter.act([Press(Button(b))])                         # one press a turn: each opens something
    o = adapter.observe()
    assert o.facts["mode_detail"] == "free" and o.facts["money"] == 2980
    (e,) = adapter.events.events
    assert e.facts == ["the bag gained Antidote"] and e.bought == ["Antidote"]
    assert "Please come again!" in e.texts and o.asked_text is None
