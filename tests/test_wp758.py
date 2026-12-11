"""WP7.58: a gift is not a request.

In Qwen 4 35B's games of Dec 6, 2026 (``runs/20261206-190256_*``, ``-205735_*``, ``-215512_*``) the Vermilion
Pokémon Center's "I wanted to battle certain people again over and over, too. So, I've been giving these
away. Please, take one!" (a VS SEEKER) was the asked line on 729 prompts (``Please`` is an asking word, and
an item handed over holds a request up while it is in the bag), and the goal menu offered it as goal 1.
A sentence that only offers the player something for themselves (``events._GIFT``) is no request: the event
log keeps the gift, the asked line and the goal menu's asked candidate never hold it. A request that says
where something goes or what to do (the parcel's "take it to him", the Bike Voucher's "Take that BIKE
VOUCHER to the BIKE SHOP in CERULEAN CITY") still counts.

No ROM: the words; the fake game of ``tests/test_events.py``; the event of the run's checkpoint
(``tests/fixtures/wp758/vs_seeker_events.json``, the 0-turn-old Vs Seeker event of turn 8650's sidecar).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from harness.gen3 import events as ev
from harness.gen3 import goal_menu as gm
from harness.gen3.events import EventLog
from tests.test_events import MART, Game, _act, _start

FIX = Path(__file__).resolve().parent / "fixtures" / "wp758"

VS_SEEKER = ["The urge to battle with someone\nyou've tangled with before…",
             "Have you ever had that urge?\nI'm sure you have.",
             "I wanted to battle certain people\nagain over and over, too.",
             "So, I've been giving these away.\nPlease, take one!",
             "Obtained the VS SEEKER!", "RED put the VS SEEKER\nin the KEY ITEMS POCKET.",
             "Use that device and you'll find\nTRAINERS looking for a rematch.",
             "You have to charge its battery to\nuse it, though."]

GIFTS = ["I wanted to battle certain people again over and over, too. So, I've been giving these away. Please, take one!",
         "Please, take one!", "Please take this.", "Here, take this!", "And here, take this, too.",
         "Thanks for hearing me out! I want you to have this!", "Please, accept this.",
         "OAK: RED and BLUE. Take these with you.", "MAN: Please, take it.", "I'd like you to have this."]
ERRANDS = ["Hey! You came from PALLET TOWN? You know PROF. OAK, right? His order came in. Can I get you to take it to him?",
           "Please, take it to him.", "Please, take this to the BIKE SHOP in CERULEAN CITY.",
           "Take that BIKE VOUCHER to the BIKE SHOP in CERULEAN CITY.", "Please, take this and deliver it to my sister.",
           "Take this to my sister in the next town.", "Please, visit us in VIRIDIAN CITY.",
           "So, I want you two to fulfill my dream for me.", "Get moving, you two.", "I know! Here, come with me!",
           "Please, bring this to the MART.", "Could you take this letter to my friend?"]


def test_an_offer_for_the_player_alone_is_no_request():
    assert [t for t in GIFTS if ev._asks(ev._flat(t))] == []


def test_a_request_that_says_where_it_goes_or_what_to_do_still_asks():
    assert [t for t in ERRANDS if not ev._asks(ev._flat(t))] == []


def test_a_gift_sentence_next_to_a_request_leaves_the_request():
    assert ev._asks("Please, take one! Now, take it to him.")
    assert ev._asks("Here, take this. Can I get you to take it to him?")
    assert not ev._asks("Here, take this. Thanks for coming!")


def test_the_vs_seeker_gift_is_in_the_event_log_but_never_the_asked_line():
    log, game = _start()
    game.location = "Vermilion City - Pokémon Center 1F"
    _act(log, game, VS_SEEKER[:4], lambda: game.say(VS_SEEKER[4]), lambda: game.items.update({450: "Vs Seeker"}))
    _act(log, game, VS_SEEKER[5:], lambda: game.say(None))
    assert [e.facts for e in log.events] == [["the bag gained Vs Seeker"]]
    assert "the bag gained Vs Seeker" in log.text()
    assert log.asked_text() is None
    for _ in range(30):                                     # held for as long as it likes
        _act(log, game, ())
    assert log.asked_text() is None


def test_the_parcel_request_is_unchanged_beside_the_gift():
    log, game = _start()
    game.location = "Vermilion City - Pokémon Center 1F"
    _act(log, game, VS_SEEKER[:4], lambda: game.say(VS_SEEKER[4]), lambda: game.items.update({450: "Vs Seeker"}))
    _act(log, game, VS_SEEKER[5:], lambda: game.say(None))
    game.location = "Viridian City - Mart"
    _act(log, game, MART[:3], lambda: game.say(MART[3]), lambda: game.items.update({349: "Oak's Parcel"}))
    _act(log, game, MART[4:], lambda: game.say(None))
    text = log.asked_text()
    assert text.startswith('2 turns ago, in Viridian City - Mart: "Hey! You came from PALLET TOWN?')
    assert text.endswith("Can I get you to take it to him?\" You were given Oak's Parcel, which is still in your bag.")


def test_the_event_of_the_runs_checkpoint_gives_no_asked_line_and_gave_one_before():
    data = json.loads((FIX / "vs_seeker_events.json").read_text())
    log = EventLog()
    log.load_json(data)
    log._keys.add("Vs Seeker")                          # a reading saw it in the Key Items pocket
    assert [e.facts for e in log.events] == [["the bag gained Vs Seeker"]]
    assert log.asked_text() is None
    # the fault: with the gift rule off the same events hold the line the model was shown for 729 prompts
    real = ev._GIFT
    ev._GIFT = re.compile(r"(?!x)x")
    try:
        old = log.asked_text()
    finally:
        ev._GIFT = real
    assert old is not None and "Please, take one!" in old
    # (it also said "You were given Vs Seeker"; since WP8.57 a key item the box neither names nor asks to carry
    # holds up no request, so even without the gift rule the line would lapse)
    assert "You were given" not in old


def test_the_goal_menu_offers_no_candidate_for_a_gift_and_still_one_for_the_parcel():
    gift = ('489 turns ago, in Vermilion City - Pokémon Center 1F: "I wanted to battle certain people again over and '
            'over, too. So, I\'ve been giving these away. Please, take one!" You were given Vs Seeker, which is still '
            'in your bag.')
    assert gm.asked_candidate(gift) is None
    parcel = ('54 turns ago, in Viridian City - Mart: "Hey! You came from PALLET TOWN? You know PROF. OAK, right? His '
              'order came in. Can I get you to take it to him?" You were given Oak\'s Parcel, which is still in your bag.')
    c = gm.asked_candidate(parcel)
    assert c is not None and "Can I get you to take it to him?" in c["text"]


def test_no_gift_sentence_of_the_game_texts_the_logs_show_flips_a_request():
    """Over every box the Dec 6 runs saw (63,167 of them) only the two gift sentences changed; these are the
    other 'take' boxes of the logs, all judged by hand."""
    not_asks = ["Okay, I'll take your POKéMON for a few seconds.", "Maybe you should take a quick rest.", "Take care!",
                "We'll each take a fossil! No being greedy!", "You can have one. Go on, choose!",
                "OAK: Be patient, BLUE. You can have one, too!", "Wait! Take this with you.", "Here, let me take a look.",
                "BLUE: I'll take this one, then!", "Take this and fish, young friend!", "Take it easy!",
                "If you're aiming to reach LAVENDER TOWN, take ROCK TUNNEL."]
    assert [t for t in not_asks if ev._asks(t)] == []
