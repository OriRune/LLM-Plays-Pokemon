"""WP7.27: the event log (``harness/gen3/events.py``) and ``Observation.events_text``.

Without the ROM: each kind of event from fake readings, what is never an event, a scene over several
acts, the cut of a long scene's words, the window of six events, and the state's round trip.

With the ROM (marked ``rom``): the Viridian Mart clerk's parcel scene (in one act with auto-advance
and box by box without it) and Oak's Pokédex scene, driven through ``act``, each holding the sentence
that says what the player is asked to do; the starter joining the party; a wild battle won, steps and
money giving nothing; an operator's item and badge; the sidecar round trip, a checkpoint load that
goes back in time, and ``resume(keep_memory=False)``. ``tests/fixtures/events/README.md`` says where
the state comes from.

WP7.28: what a loss says (and a white out from ``mode_low_hp_battle``, the Rattata checked on the
frame), no left-house event, and which events ``text`` shows and with how many words.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import Button, Press, Scenario, WalkTo
from harness.gen3 import events as ev
from harness.gen3.events import EventLog, quote
from harness.gen3.mode import DEMONSTRATION_TYPES, ModeState
from harness.gen3.reader import ItemStack

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "events"
STATES = ROOT / "states" / "firered"
READER = ROOT / "tests" / "fixtures" / "reader"

MART = ['Hey!\nYou came from PALLET TOWN?', 'You know PROF. OAK, right?',
        'His order came in.\nCan I get you to take it to him?',
        "RED received OAK'S PARCEL\nfrom the POKéMON MART clerk.", "RED put the OAK'S PARCEL\nin the KEY ITEMS POCKET."]
OAK_DEX = ['OAK: Oh, RED!\nHow is my old POKéMON?', 'Well, it seems to be growing more\nattached to you.',
           'You must be talented as a POKéMON\nTRAINER.', "What's that?\nYou have something for me?",
           "RED delivered OAK'S PARCEL.", "Ah! \nIt's the custom POKé BALL!", 'I had it on order.\nThank you!',
           'BLUE: Gramps!', 'BLUE: I almost forgot!\nWhat did you call me for?',
           'OAK: Oh, right!\nI have a request for you two.', 'On the desk there is my invention,\nthe POKéDEX!',
           "It automatically records data on\nPOKéMON you've seen or caught.", "It's a high-tech encyclopedia!",
           'OAK: RED and BLUE.\nTake these with you.', 'RED received the POKéDEX\nfrom PROF. OAK.',
           "OAK: You can't get detailed data\non POKéMON by just seeing them.",
           'You must catch them to obtain\ncomplete data.', 'So, here are some tools for\ncatching wild POKéMON.',
           'RED received five POKé BALLS.', 'RED put the POKé BALLS\nin the POKé BALLS POCKET.',
           "When a wild POKéMON appears,\nit's fair game.", 'Just throw a POKé BALL at it and\ntry to catch it!',
           "This won't always work, however.", 'A healthy POKéMON can escape.\nYou have to be lucky!',
           'To make a complete guide on all\nthe POKéMON in the world…', 'That was my dream!',
           "But, I'm too old.\nI can't get the job done.", 'So, I want you two to fulfill my\ndream for me.',
           'Get moving, you two.', 'This is a great undertaking in\nPOKéMON history!',
           'BLUE: All right, Gramps!\nLeave it all to me!', "RED, I hate to say it, but you\nwon't be necessary for this.",
           "I know! I'll borrow a TOWN MAP\nfrom my sis!", "I'll tell her not to lend you one,\nRED! Hahaha!",
           "Don't bother coming around to\nmy place after this!"]
"""The boxes of the two scenes as ``act`` collected them (checked against the ROM below)."""


# --- fake readings -------------------------------------------------------------------------------

class Game:
    """A fake game for ``EventLog.see``: change the fields, then ``see``."""

    def __init__(self) -> None:
        self.mode, self.detail, self.text = "overworld", "free", None
        self.items = {4: "Poké Ball"}
        self.party = {111: "Charmander"}
        self.badges = [False] * 8
        self.milestones = {"left_house"}
        self.outcome = "none"
        self.trainer = False
        self.demo = False
        self.location = "Pallet Town"
        self.flags = bytearray(8)
        self.vars = bytearray(8)
        self.hp: dict[int, int] = {}
        """By personality; 20 when not set."""
        self.foes: list[tuple[str, int]] = [("Pidgey", 3)]
        self.money = 3000

    def facts(self):
        ms = ModeState(self.mode, self.detail, True, None, self.text, False,
                       {"battle_type": DEMONSTRATION_TYPES if self.demo else 0})
        key = lambda i: 259 <= i <= 288 or 349 <= i <= 374        # FireRed's key item ids (Oak's Parcel is 349)
        bag = {"Items": tuple(ItemStack(i, n, 1) for i, n in self.items.items() if not key(i)),
               "Key Items": tuple(ItemStack(i, n, 1) for i, n in self.items.items() if key(i))}
        party = tuple(SimpleNamespace(state="ok", species=s, personality=p, hp=self.hp.get(p, 20))
                      for p, s in self.party.items())
        snap = SimpleNamespace(bag=bag, badges=tuple(self.badges), last_battle_outcome=self.outcome, money=self.money)
        opponents = tuple(SimpleNamespace(absent=False, species=s, level=lv) for s, lv in self.foes)
        battle = SimpleNamespace(is_trainer=self.trainer, opponents=opponents) if self.mode == "battle" else None
        return SimpleNamespace(mode=self.mode, mode_state=ms, snapshot=snap, party=party, battle=battle,
                               milestones_now=frozenset(self.milestones), location=self.location)

    def see(self, log: EventLog):
        return log.see(self.facts(), bytes(self.flags), bytes(self.vars))

    def say(self, text: str | None, detail: str = "dialog", mode: str = "other") -> None:
        self.text, self.detail, self.mode = text, ("free" if text is None else detail), \
            ("overworld" if text is None else mode)


def _act(log: EventLog, game: Game, seen=(), *changes) -> None:
    """One act: the readings after each change, then its end."""
    log.begin_act()
    for change in changes:
        change()
        game.see(log)
    log.end_act(seen)


def _start() -> tuple[EventLog, Game]:
    log, game = EventLog(), Game()
    game.see(log)                       # the first reading is the base
    return log, game


def test_the_first_reading_is_the_base_and_nothing_happens_without_a_change():
    log, game = _start()
    _act(log, game, (), lambda: None)
    assert log.events == [] and log.text() is None


def test_an_item_kind_entering_and_leaving_the_bag():
    log, game = _start()
    _act(log, game, (), lambda: game.items.update({13: "Potion"}))
    _act(log, game, (), lambda: game.items.pop(13))
    assert [e.facts for e in log.events] == [["the bag gained Potion"], ["the bag no longer holds Potion"]]
    assert [e.kinds for e in log.events] == [["item_gained"], ["item_lost"]]


def test_the_party_growing_a_species_changing_and_a_member_leaving():
    log, game = _start()
    _act(log, game, (), lambda: game.party.update({222: "Pidgey"}))
    _act(log, game, (), lambda: game.party.update({111: "Charmeleon"}))
    _act(log, game, (), lambda: game.party.pop(222))
    assert [e.facts for e in log.events] == [["Pidgey joined your party"], ["your Charmander is now Charmeleon"],
                                             ["Pidgey left your party"]]


def test_a_badge_and_a_milestone_only_the_first_time():
    log, game = _start()
    _act(log, game, (), lambda: game.badges.__setitem__(0, True))
    game.milestones.add("reached_pewter_city")     # held because of the badge, from Pallet Town: said by nothing
    game.location = "Viridian City"
    _act(log, game, (), lambda: game.milestones.add("reached_viridian_city"))
    game.location = "Route 1"
    _act(log, game, (), lambda: game.milestones.discard("reached_viridian_city"))
    game.location = "Viridian City - Mart"
    _act(log, game, (), lambda: game.milestones.add("reached_viridian_city"))    # back in the city
    assert [e.facts for e in log.events] == [["you received the BOULDER BADGE"],
                                             ["you reached Viridian City for the first time"]]


def test_milestones_true_at_the_start_or_with_a_fact_of_their_own_say_nothing_more():
    log, game = EventLog(), Game()
    game.milestones.add("reached_viridian_city")
    game.see(log)
    _act(log, game, (), lambda: game.milestones.discard("reached_viridian_city"),
         lambda: game.milestones.add("reached_viridian_city"))
    _act(log, game, (), lambda: game.milestones.add("starter_obtained"))   # the party says it
    assert log.events == []


def _battle(log, game, outcome, trainer=False, demo=False):
    def begin():
        game.mode, game.detail, game.trainer, game.demo = "battle", "battle_action_menu", trainer, demo
        game.text = "What will CHARMANDER do?"

    def end():
        game.mode, game.detail, game.text, game.outcome = "overworld", "free", None, outcome
    _act(log, game, ("Wild PIDGEY fainted!",), begin, end)


def test_battles_lost_and_won_against_a_trainer_are_events_and_a_wild_battle_won_is_not():
    log, game = _start()
    _battle(log, game, "won")
    _battle(log, game, "ran")
    _battle(log, game, "won", demo=True)            # the old man's demonstration
    assert log.events == []
    _battle(log, game, "won", trainer=True)
    _battle(log, game, "lost")
    assert [e.facts for e in log.events] == [["you won a battle with a trainer"], ["you lost a battle against a wild Pidgey Lv 3"]]


def test_steps_money_hp_and_quantities_are_never_events():
    log, game = _start()
    facts = game.facts()
    facts.snapshot.money = 9999                     # not read at all
    log.begin_act()
    log.see(facts, bytes(game.flags), bytes(game.vars))
    game.location = "Route 1"
    game.see(log)
    log.end_act(())
    assert log.events == []


def test_a_story_flag_changed_by_a_script_with_words_is_a_scene_and_a_free_or_bookkeeping_change_is_not():
    log, game = _start()
    _act(log, game, (), lambda: game.flags.__setitem__(1, 1))       # a flag while free (a first visit)
    assert log.events == [] and log.quiet

    def oak():
        game.say("OAK: Hey! Wait!\nDon't go out!")
        game.vars[2] = 1
    _act(log, game, (), oak)
    assert [e.facts for e in log.events] == [["a scene played"]]
    assert log.events[0].texts == ["OAK: Hey! Wait!\nDon't go out!"]


def test_a_scene_over_several_acts_keeps_the_words_before_and_after_the_change_until_the_player_is_free():
    log, game = _start()
    _act(log, game, (), lambda: game.say(MART[0]))
    _act(log, game, (), lambda: game.say(MART[1]))
    _act(log, game, (), lambda: game.say(MART[2]))
    _act(log, game, (MART[3],), lambda: game.say(MART[4]), lambda: game.items.update({349: "Oak's Parcel"}))
    assert len(log.events) == 1 and log.events[0].open
    _act(log, game, (), lambda: game.say("Okay, thanks! Please say hi to\nPROF. OAK for me, too."))
    _act(log, game, (), lambda: game.say(None))
    e = log.events[0]
    assert not e.open and e.texts[:5] == MART and e.texts[-1].startswith("Okay, thanks!")
    _act(log, game, (), lambda: game.say("A sign."))       # after a free moment: not the same scene
    assert log.events[0].texts[-1].startswith("Okay, thanks!")


def test_a_change_in_an_open_scene_joins_its_event():
    log, game = _start()

    def deliver():
        game.say(OAK_DEX[4])
        game.items.pop(4)
    _act(log, game, OAK_DEX[:4], deliver)
    _act(log, game, OAK_DEX[5:14], lambda: game.say(OAK_DEX[14]), lambda: game.milestones.add("pokedex_obtained"))
    _act(log, game, OAK_DEX[15:18], lambda: game.say(OAK_DEX[18]), lambda: game.items.update({4: "Poké Ball"}))
    _act(log, game, OAK_DEX[19:], lambda: game.say(None))
    assert len(log.events) == 1
    assert log.events[0].facts == ["the bag no longer holds Poké Ball", "you received the POKéDEX",
                                   "the bag gained Poké Ball"]
    assert log.events[0].texts == OAK_DEX


def test_the_cut_keeps_the_request_of_each_scene_within_the_budget():
    q = quote(MART, MART[4])
    assert "Can I get you to take it to him?" in q and ev._tokens(q) <= ev.QUOTE_TOKENS + 5
    q = quote(OAK_DEX, OAK_DEX[4])
    assert "So, I want you two to fulfill my dream for me." in q and "Get moving, you two." in q
    assert ev._tokens(q) <= ev.QUOTE_TOKENS + 5
    short = quote(MART, MART[4], ev.SHORT_QUOTE_TOKENS)
    assert "Can I get you to take it to him?" in short and ev._tokens(short) <= ev.SHORT_QUOTE_TOKENS + 5
    assert quote(["Wild PIDGEY fainted!", "Player defeated\nRIVAL BLUE!", "RED got ¥80\nfor winning!"], None, 10) \
        == "... Player defeated RIVAL BLUE! ..."
    assert quote(["a " * 200], None, 20).endswith("a")             # one box over the budget: its end
    assert quote([]) == ""


def test_the_text_shows_the_last_six_events_oldest_first_within_the_budget():
    log, game = _start()
    for i in range(8):
        _act(log, game, MART[:3], lambda i=i: game.items.update({100 + i: f"Item{i}"}))
        _act(log, game, ())
    text = log.text()
    lines = text.split("\n")
    assert lines[0] == "(2 other events are not shown.)"
    assert [ln.split(": ", 1)[1].split(".")[0] for ln in lines[1:]] == [f"the bag gained Item{i}" for i in range(2, 8)]
    assert lines[-1].startswith("- 2 turns ago, Pallet Town: the bag gained Item7. \"")
    assert lines[1].startswith("- 12 turns ago, Pallet Town: the bag gained Item2.")
    assert ev._tokens(text) <= ev.TEXT_TOKENS + 10
    assert "you should" not in text.lower()


def test_the_state_round_trips_and_a_load_adds_the_saved_events_to_the_live_ones():
    log, game = _start()
    _act(log, game, MART, lambda: game.items.update({349: "Oak's Parcel"}))
    saved = log.to_json()
    fresh = EventLog()
    fresh.load_json(saved)
    assert fresh.text() == log.text() and fresh.acts == log.acts and fresh.milestones == log.milestones
    _act(log, game, (), lambda: game.items.update({13: "Potion"}))
    log.load_json(saved)                       # back to the checkpoint: nothing is taken back
    assert [e.facts for e in log.events] == [["the bag gained Oak's Parcel"], ["the bag gained Potion"]]
    game.items.pop(349)                        # the loaded game differs: the jump is not a change
    game.see(log)
    assert len(log.events) == 2
    log.load_json(None)                        # a sidecar from before WP7.27
    assert len(log.events) == 2


# --- WP7.28: what is shown first, and what a loss says ----------------------------------------------

def test_a_lost_battle_names_the_foe_the_fainted_and_where_it_was():
    log, game = EventLog(), Game()
    game.party[222] = "Pidgey"
    game.see(log)
    game.location = "Route 1"

    def begin():
        game.mode, game.detail, game.text = "battle", "battle_action_menu", "What will CHARMANDER do?"
        game.foes = [("Rattata", 3)]
        game.hp = {111: 1, 222: 1}

    def faint_one():
        game.hp[111] = 0

    def faint_both():
        game.hp[222] = 0

    def white_out():
        game.location = "Viridian City - Pokémon Center 1F"     # where the white out took the player
        game.mode, game.detail, game.text, game.outcome = "overworld", "free", None, "lost"
        game.hp = {111: 20, 222: 20}                                 # healed
    _act(log, game, ("RED is out of\nusable POKéMON!", "RED whited out!"), begin, faint_one, faint_both, white_out)
    (e,) = log.events
    assert e.facts == ["you lost a battle against a wild Rattata Lv 3: your Charmander and Pidgey fainted"]
    assert e.place == "Route 1"
    log2, game2 = EventLog(), Game()            # a trainer's two Pokémon; a member fainted before is not named
    game2.party[222] = "Pidgey"
    game2.hp = {222: 0}
    game2.see(log2)

    def trainer():
        game2.mode, game2.detail, game2.trainer, game2.text = "battle", "battle_action_menu", True, "What will?"
        game2.foes = [("Pidgey", 9)]

    def second():
        game2.foes = [("Rattata", 8)]
        game2.hp[111] = 0
    _act(log2, game2, (), trainer, second, lambda: setattr(game2, "outcome", "lost") or game2.say(None))
    assert log2.events[0].facts == ["you lost a battle against a trainer's Pidgey Lv 9 and Rattata Lv 8 (Rattata Lv 8 "
                                    "was on the field at the end): your Charmander fainted"]


def test_leaving_the_house_is_no_event_and_a_saved_one_is_not_shown():
    log, game = EventLog(), Game()
    game.milestones = set()
    game.see(log)
    _act(log, game, (), lambda: game.milestones.add("left_house"))
    assert log.events == [] and "left_house" in log.milestones
    log.load_json({"acts": 5, "events": [{"act": 1, "place": "Pallet Town", "facts": [ev.LEFT_HOUSE],
                                          "kinds": ["milestone"]}]})
    assert len(log.events) == 1 and log.text() is None
    game.see(log)                               # the base after the load
    _act(log, game, (), lambda: game.items.update({13: "Potion"}))
    assert log.text() == "- 1 turn ago, Pallet Town: the bag gained Potion."


def _history(log, game, n):
    """``n`` events that ask nothing and leave nothing in the bag: Pokémon joining (with words)."""
    for i in range(n):
        _act(log, game, (f"RED received the POKéMON number {i}!", "It looks happy."),
             lambda i=i: game.party.update({1000 + i: f"Mon{i}"}))
        _act(log, game, ())


def test_a_request_and_an_item_still_held_are_kept_ahead_of_history_and_keep_their_words():
    log, game = _start()
    game.location = "Viridian City - Mart"
    _act(log, game, MART[:3], lambda: game.items.update({349: "Oak's Parcel"}))
    game.location = "Route 1"
    _act(log, game, (), lambda: game.items.update({13: "Potion"}))          # held, no words
    game.location = "Pallet Town"
    _history(log, game, 7)
    lines = log.text().split("\n")
    assert lines[0] == "(3 other events are not shown.)"
    assert "Can I get you to take it to him?" in lines[1] and lines[1].startswith("- 16 turns ago, Viridian City - Mart")
    assert lines[2] == "- 15 turns ago, Route 1: the bag gained Potion."
    assert [ln.split(": ", 1)[1].split(".")[0] for ln in lines[3:]] == ["Mon3 joined your party", "Mon4 joined your party",
                                                                       "Mon5 joined your party", "Mon6 joined your party"]
    assert lines[-1].endswith('"RED received the POKéMON number 6! It looks happy."')   # the latest keeps its words
    assert lines[3].endswith('"... It looks happy."')               # history: about one box
    _act(log, game, (), lambda: game.items.pop(13))                  # used up: one line, the latest
    text = log.text()
    assert "the bag gained Potion" not in text
    assert text.endswith("- 1 turn ago, Pallet Town: the bag no longer holds Potion (gained 16 turns ago in Route 1).")


def test_an_item_gained_and_gone_again_is_one_line():
    log, game = _start()
    game.location = "Viridian City - Mart"
    _act(log, game, MART[:3], lambda: game.items.update({349: "Oak's Parcel"}))
    game.location = "Pallet Town - Professor Oak's Lab"

    def deliver():
        game.say(OAK_DEX[4])
        game.items.pop(349)
    _act(log, game, OAK_DEX[:4], deliver)
    _act(log, game, OAK_DEX[5:], lambda: game.say(None))
    lines = log.text().split("\n")
    assert len(lines) == 1
    assert lines[0].startswith("- 2 turns ago, Pallet Town - Professor Oak's Lab: the bag no longer holds Oak's Parcel "
                               "(gained 3 turns ago in Viridian City - Mart). \"")


def test_over_the_budget_history_loses_its_words_then_its_place_before_a_request_loses_its_words():
    log, game = _start()
    long_box = "Please take this to the old man in the house north of here and tell him I sent you. " * 2
    for i in range(3):                               # three requests, each with an item still held
        game.location = f"Place {i}"
        _act(log, game, (long_box, f"RED received ITEM {i}!"), lambda i=i: game.items.update({200 + i: f"Item{i}"}))
    game.location = "Pallet Town"
    _history(log, game, 4)
    text = log.text()
    lines = text.split("\n")
    assert ev._tokens(text) <= ev.TEXT_TOKENS
    assert sum("Please take this" in ln for ln in lines) == 3       # every request keeps (short) words
    assert lines[-1].startswith("- 2 turns ago, Pallet Town: Mon3 joined your party.")
    assert lines[0].startswith("(")                                  # some history left out


# --- the real game -------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


def _begin(adapter, path: Path):
    adapter.start(Scenario(path.stem, path.stem, path, None, 1), 0)
    return adapter.observe()


@pytest.mark.rom
def test_rom_the_parcel_scene_in_one_act_holds_the_clerks_request(adapter):
    assert _begin(adapter, FIX / "viridian_mart_door.state").events_text is None
    r = adapter.act([Press(Button.UP)], auto_advance_text=True)
    assert r.seen_text == tuple(MART)
    o = adapter.observe()
    assert [e.facts for e in adapter.events.events] == [["the bag gained Oak's Parcel"]]
    assert o.events_text.startswith("- 1 turn ago, Viridian City - Mart: the bag gained Oak's Parcel. \"")
    assert "His order came in. Can I get you to take it to him?" in o.events_text


@pytest.mark.rom
def test_rom_the_parcel_scene_box_by_box_is_one_event_over_several_acts(adapter):
    _begin(adapter, FIX / "viridian_mart_door.state")
    adapter.act([Press(Button.UP)])
    for _ in range(6):
        adapter.act([Press(Button.A)])
        if adapter.observe().facts["mode_detail"] == "free":
            break
    events = adapter.events.events
    assert len(events) == 1 and not events[0].open
    assert [t for t in MART if t in events[0].texts] == MART
    assert "Can I get you to take it to him?" in adapter.observe().events_text


@pytest.mark.rom
def test_rom_oaks_pokedex_scene_holds_what_oak_asks(adapter):
    _begin(adapter, READER / "lab_with_parcel.state")
    r = adapter.act([WalkTo(6, 3), Press(Button.A)], auto_advance_text=True)
    assert r.seen_text == tuple(OAK_DEX)
    (e,) = adapter.events.events
    assert e.facts == ["the bag no longer holds Oak's Parcel", "you received the POKéDEX", "the bag gained Poké Ball"]
    text = adapter.observe().events_text
    assert text.startswith("- 1 turn ago, Pallet Town - Professor Oak's Lab: the bag no longer holds Oak's Parcel; ")
    assert "So, I want you two to fulfill my dream for me." in text


@pytest.mark.rom
def test_rom_the_starter_joins_the_party(adapter):
    _begin(adapter, STATES / "fx_yes_no.state")
    adapter.act([Press(Button.A)], auto_advance_text=True)
    (e,) = adapter.events.events
    assert e.facts == ["Charmander joined your party"]
    assert "RED received the CHARMANDER from PROF. OAK!" in e.quote


@pytest.mark.rom
def test_rom_a_wild_battle_won_steps_and_money_are_not_events_and_an_item_and_a_badge_are(adapter):
    _begin(adapter, STATES / "fx_wild_battle_menu.state")
    for _ in range(12):
        adapter.act([Press(Button.A), Press(Button.A)], auto_advance_text=True)
        if adapter.observe().mode != "battle":
            break
    assert adapter.observe().mode == "overworld"
    assert adapter.events.events == []
    _begin(adapter, STATES / "s2_pallet_outdoors.state")
    adapter.act([Press(Button.LEFT), Press(Button.RIGHT), Press(Button.DOWN)])
    adapter.operator_command("money +500")
    adapter.observe()
    assert adapter.events.events == []
    adapter.operator_command("give POTION 2")
    adapter.observe()
    adapter.operator_command("flag FLAG_BADGE01_GET on")
    adapter.observe()
    assert [e.facts for e in adapter.events.events] == [["the bag gained Potion"], ["you received the BOULDER BADGE"]]
    assert adapter.observe().events_text.split("\n") == [
        "- 1 turn ago, Pallet Town: the bag gained Potion.", "- 1 turn ago, Pallet Town: you received the BOULDER BADGE."]


@pytest.mark.rom
def test_rom_the_sidecar_keeps_the_events_and_a_load_back_in_time_adds_none(adapter, tmp_path):
    _begin(adapter, FIX / "viridian_mart_door.state")
    before = tmp_path / "before.state"
    adapter.save_checkpoint(before)
    adapter.act([Press(Button.UP)], auto_advance_text=True)
    adapter.observe()
    after = tmp_path / "after.state"
    adapter.save_checkpoint(after)
    text = adapter.observe().events_text
    adapter.load_checkpoint(before)            # the parcel is not in this game's bag
    o = adapter.observe()
    assert [e.facts for e in adapter.events.events] == [["the bag gained Oak's Parcel"]]
    assert o.events_text == text
    adapter.start(Scenario("s", "s", STATES / "s2_pallet_outdoors.state", None, 1), 0)
    assert adapter.events.events == []
    adapter.resume(after)
    assert adapter.observe().events_text == text
    adapter.resume(after, keep_memory=False)
    assert adapter.observe().events_text is None and adapter.events.events == []
    adapter.act([Press(Button.DOWN)])          # the parcel in the bag is the base, not a change
    assert adapter.events.events == []


@pytest.mark.rom
def test_rom_a_white_out_names_the_foe_and_the_fainted_where_the_battle_was(adapter):
    """``mode_low_hp_battle``: Charmander and Pidgey at 1 HP against a wild Rattata Lv 3 (checked on the
    frame) on Route 1; GROWL until both faint, and the white out takes the player to the Pokémon
    Center."""
    from tests.test_battles import MODE_FIXTURES, _low_hp_driver, begin, fight
    begin(adapter, "mode_low_hp_battle", MODE_FIXTURES)
    fight(adapter, _low_hp_driver(adapter, heal_and_run=False))
    o = adapter.observe()
    assert o.location == "Viridian City - Pokémon Center 1F"
    (e,) = adapter.events.events
    assert e.facts == ["you lost a battle against a wild Rattata Lv 3: your Charmander and Pidgey fainted"]
    assert o.events_text.startswith("- 8 turns ago, Route 1: you lost a battle against a wild Rattata Lv 3: "
                                    "your Charmander and Pidgey fainted. \"RED is out of usable POKéMON!")


def test_an_item_gained_twice_before_one_loss_folds_once_and_does_not_crash():
    """Dec 8, 2026: the Codex Astra game's event log held "the bag gained Potion" at acts 21 and 211 and one
    "the bag no longer holds Potion" at 474; ``text`` raised ValueError and ended the trial."""
    from harness.gen3 import events as ev
    log = ev.EventLog()
    log.events = [ev.Event(act=21, place="Route 1", facts=["the bag gained Potion"], kinds=["item_gained"], texts=[], open=False),
                  ev.Event(act=211, place="Route 3", facts=["the bag gained Potion"], kinds=["item_gained"], texts=[], open=False),
                  ev.Event(act=474, place="Cerulean City", facts=["the bag no longer holds Potion"], kinds=["lost"], texts=[],
                           open=False)]
    log.acts = 480
    text = log.text()
    assert text.count("(gained ") == 1 and "the bag no longer holds Potion (gained 460 turns ago in Route 1)" in text
    assert "Route 3: the bag gained Potion" in text
