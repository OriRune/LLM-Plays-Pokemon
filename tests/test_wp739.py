"""WP7.39: seven faults a log audit found in the Gemma 4 12B game of Dec 2 to 3, 2026 (3,083 turns,
``runs/20261203-053515_*`` and the runs it resumed), each reproduced on the run's saves first.

1. Under ``menu_choice`` the battle action menu's choice text dropped "FIGHT opens the move list with
   the cursor on X"; the model sent FIGHT then A and used the move under the cursor (T3148, T3168, T3187:
   "then chose PROTECT"; its reasoning said Tackle). Now ``Menu.note`` keeps that one line.
2. "blocked at (42,36)" named the player's own tile (T1344); now "could not move down from (42,36) into
   (42,37)", and a walk "the way on from (x,y), where you stopped, was blocked".
3. Route 4's Pokémon Center 2F stairs (1,6) stayed "not used yet" after the player came up them (T2041),
   and go_to "Mt. Moon - B1F" was refused (T2052): the game steps the player off side stairs before the
   first settled reading. The arrival is now matched to the warp the game put the player on
   (``tilemap.arrival_warp``, ``PeopleReading.arrival``).
4. walk_to (25,21) got the same "No way ..." 18 times in T2609 to 3028 with no word that it was the same;
   now "The same answer as the last N times you sent {"walk_to": [25, 21]} here."
5. "someone or something stands on (35,5)" for an item ball (T3521); now "an item ball is on (35,5)".
6. "(38,37), where these presses would have ended" read as where they ended (T1358); now "... had nothing
   been in the way".
7. "It won't have any effect." after an Antidote on a paralysed Wartortle (T951 to 965) said only "a
   message appeared"; now "Antidote was not used: it is still in your bag (x1)."

Without the ROM: the words and the counting. With the ROM (marked ``rom``): saves of the run made by
replaying its logged turns from its checkpoints (``tests/fixtures/wp739/README.md``); the game goes as
logged.
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import Button, Choose, WalkAround
from harness.core.reply import action_from_json
from harness.gen3.actions import (DetourRun, WalkRun, _Seg, _detour_phrase, _no_effect_sentence, _phrase,
                                  _refusal_sentence, _walk_phrase)
from harness.gen3.explore import K_STAIRS, Exit, Explorer, MapMemory
from harness.gen3.mode import GRID, Choice, Menu, choice_text
from harness.gen3.reader import ItemStack
from harness.gen3.tilemap import on_tile_words

_XY = r"\((-?\d+),(-?\d+)\)"
_GO774 = ("go_to only follows exits whose other end you know (ones you went through or came out of) and the ground "
          "between them, never a trip by Fly or by boat")        # WP7.74's no-route sentence
from tests.test_wp795 import _FORMS as _WP795_FORMS  # noqa: E402

_OLD_FORMS = [      # new words -> the words logged before WP7.39, in this order
    # item 175 (Dec 16, 2026): the wall comes first; logged before it, item 119's sentence came after the reason
    (re.compile(r"^(\(\d+,\d+\)) cannot be stood on, so a walk there would end beside it, and no way to a tile beside it "
                r"was found from here(.*?)(?=\. |\.?$)"),
     r"No way to \1 was found from here\2. \1 itself cannot be stood on: a walk there would end beside it"),
    (re.compile(r"(\(\d+,\d+\)) cannot be stood on, so a walk there would end beside it, and no way to a tile beside it "
                r"was found from here(.*?)(?=\. |\.?$)"),
     r"no way to \1 was found from here\2. \1 itself cannot be stood on: a walk there would end beside it"),
    (re.compile(r"([Cc]ould not move \w+) from " + _XY + r" into " + _XY), r"\1: blocked at (\2,\3)"),
    (re.compile(r"([Tt]urned \w+ but could not move) from " + _XY + r" into " + _XY), r"\1: blocked at (\2,\3)"),
    (re.compile(r", then could not move from " + _XY + r" into " + _XY), r", then blocked at (\1,\2)"),
    (re.compile(r"the way on from " + _XY + r", where you (?:are|stopped), was blocked"), r"blocked at (\1,\2)"),
    (re.compile(r"(: )had nothing been in the way, "), r"\1"),
    (re.compile(r" had nothing been in the way"), ""),
    (re.compile(r"(walked around (?:it|the sign): )(?:an? [^,]*? is|a person \([^)]*\) stands|a Pokémon \([^)]*\) "
                r"stands|someone stands) on \("), r"\1someone or something stands on ("),
    (re.compile(r" The same answer as the last (?:time|\d+ times) you sent .*? here\."), ""),
    (re.compile(r" [^.]* was not used: it is still in your bag \(x\d+\)\."), ""),
    # sentences added after WP7.39 that logs made before it never carry (WP2.20 move learned; WP7.41)
    (re.compile(r" [^ .]+ learned [^.]+\."), ""),
    (re.compile(r" [^ .]+'s (?:paralysis|poison|bad poison|burn) was cured\.| [^ .]+ (?:woke up|thawed out)\."), ""),
    (re.compile(r" The wild [\w.' -]+ broke free\."), ""),
    (re.compile(r' The game said: "[^"]*"'), ""),
    # WP7.42: a walk cut short by a battle; the step that opened a sign
    (re.compile(r" The walk was cut short by a battle: once it is over, send the same (?:walk_to|go_to) again to go on\."), ""),
    (re.compile(r"then a step (?:up|down|left|right) brought you face to face with the sign at"),
     "then a step left you facing the sign at"),
    # WP7.47: a walk_to with no way names the target's part, and the one other place with something there
    (re.compile(r" " + _XY + r" is in the (?:[a-z-]+ part|part around " + _XY + r") of this place: [^.]*\."), ""),
    (re.compile(r"(no tile next to it can be reached from here[^.]*\.) In .+?, " + _XY + r" is .+?\.(?= The |$)"),
     r"\1"),
    # WP2.23: outcome 5 told by whose move ended the battle; before, every one read "you teleported away"
    (re.compile(r"the battle ended: (?:the wild [^,:]+? teleported away|the wild [^,:]+? blew [^,:]+? out of the "
                r"battle|your [^,:]+? blew the wild [^,:]+? away)"), "the battle ended: you teleported away"),
    # WP7.68: a foe trainer's item, a Pokémon dragged out by Roar or Whirlwind, a shared name's party member
    # number, a move not used because the Pokémon was too scared (a GHOST the game cannot identify)
    (re.compile(r" [^.]+? used [^.]+? on [^.]+? at the start of the turn\."), ""),
    (re.compile(r" (?:Foe [^.]+?'s|The foe's) [A-Z][A-Z -]* dragged out [^.]+\."), ""),
    (re.compile(r" \(party member \d+\)"), ""),
    (re.compile(r"(chose [^,]+?), but [^,]+? was too scared to move, and "), r"\1 and "),
    # WP7.74: what a white-out restored, Victory Road's scene values set back, the defeat flags a white-out
    # cleared, a full heal after an item, go_to's words on Fly and boats, a closed switch gate named first
    (re.compile(r" Your party is fully healed again \(HP and PP are full, no status conditions\): "),
     " Your party's HP is full again: "),
    (re.compile(r" When you entered [^.]*?, the game set its scene values for [^.]*? back to 0\."), ""),
    (re.compile(r" The game cleared its flags that you had defeated [^.]*\."), ""),
    (re.compile(r" After the [^.]*? you used, your party is fully healed:"), " Your party is fully healed:"),
    # WP7.76: go_to's no-route reasons, back to WP7.74's one sentence (and its blocked note)
    (re.compile(r": on the ways you have used, things standing now in [^.]*\."), ": " + _GO774 + "."),
    (re.compile(r": on the ways you have used, ([^.]*)\."), ": " + _GO774 + r". On the ways you have used, \1."),
    (re.compile(r": no exits you have used join this place to [^:]*: you went between them some other way, such as "
                r"Fly or a boat, and go_to only follows exits and the ground between them"), ": " + _GO774),
    (re.compile(r": the exits you have used lead from there toward here, not back \(a ledge or a hole goes one way\): "
                r"go_to only follows exits whose other end you know \(ones you went through or came out of\) and the "
                r"ground between them"), ": " + _GO774),
    (re.compile(r"go_to only follows (?:ways you have already walked|exits whose other end you know \(ones you went "
                r"through or came out of\) and the ground between them), never a trip by Fly or by boat"),
     "go_to only follows ways you have already used"),
    *_WP795_FORMS,          # WP7.95 (item 172): the not-run endings back to WP7.92's, which the next form maps on
    (re.compile(r"(?:The battle menu was open again|You could move again|The Pokémon list was back|"
                r"The quantity box was open) after ([^,]+), so ((?:the action you sent after it was|the \d+ actions you "
                r"sent after it were) not run): send (?:it|them) again now(?: that (?:the battle menu|it) is open)?\."),
     r"The screen changed after \1, so \2."),      # (WP7.92 added the battle menu's and the quantity box's endings)
    (re.compile(r" It is light here now: the dark is gone and the whole screen can be seen\."), ""),     # WP7.92
    # WP7.93: a wild Pokémon that fled before the move or after a ball, its species, a failed go_to's stairs' place
    (re.compile(r"chose ([^,:]+), but the wild [^,;:!?]+? fled before it was used: the battle ended"),
     r"chose \1: the battle ended: the wild Pokémon fled"),
    (re.compile(r"the wild ([^,;:!?]+?) broke free, then fled: the battle ended([^.]*\.)((?: Bag lost [^.]*\.)?)"),
     lambda m: f"the battle ended: the wild Pokémon fled{m.group(2)}{m.group(3)} The wild {m.group(1)} broke free."),
    (re.compile(r"the battle ended: the wild (?!Pokémon fled)[^,;:!?]+? fled"), "the battle ended: the wild Pokémon fled"),
    (re.compile(r"the known way there is this place's (.+?), leading to .+?, on ground that no way you have used"),
     r"the known way there goes by the \1 of this place, on ground that no way you have used"),
    (re.compile(r": [^:]*? (?:is|are) blocked now and closes? the way \(the ground there changed\); another way is "
                r"closed too:"), ":"),
    # The app's first game (Dec 15, 2026): the entry a move, item or Pokémon sent at the action menu is under (item 2),
    # the naming screen a nickname's YES opened and what was on screen instead of one (item 3), the walk to the edge a
    # refused detour gives (item 6)
    (re.compile(r' [^.]*? is (?:a move|an item in your bag|a Pokémon in your party): choose \S+ first, then the '
                r'(?:move|item|Pokémon); both can be sent in one reply, as \[\{"choose": "[^"]+"\}, '
                r'\{"choose": "[^"]*"\}\]\.'), ""),
    (re.compile(r"([Aa]nswered YES): the naming screen opened"), r"\1"),
    (re.compile(r'(no naming screen is open): (?:[^."(]|\("[^"]*"\))*'), r"\1"),
    (re.compile(r'; \{"walk_to": \[\d+, \d+\]\} walks to the edge, then press [A-Z]+ to cross it'), ""),
    # WP7.94: what the game checks before a field move it refused on the Pokémon list
    (re.compile(r" [A-Z][A-Z ]+ can be used from this menu [^.]*\."), ""),
    # WP7.76: what a boulder search tried
    (re.compile(r"(close?s? the way, and )no run of up to \d+ pushes from where you can walk opens it"),
     lambda m: m.group(1) + ("pushing them cannot clear it" if m.group(1).startswith("close ") else
                             "pushing it cannot clear it")),
    # WP7.50: the game moving the player after their last move, and a party fully healed
    (re.compile(r" The game moved you (?:from " + _XY + r" )?to " + _XY + r"\."), ""),
    (re.compile(r" Your party is fully healed: HP and PP are full and no status conditions are left\."), ""),
    # WP7.48: the actions an act's stop left unrun (WP7.32's own sentences for a choose stay)
    (re.compile(r'(?<=[.!?"]) (?!The screen changed after |A yes/no question came up after )[A-Z][^.!?"]*?, so '
                r"(?:the action you sent after it was|the \d+ actions you sent after it were) not run(?:: send "
                r"(?:it|them) again now that [^.]*)?\.| The (?:action you sent after it was|\d+ actions you sent "
                r"after it were) not run either\."), ""),
    # WP7.44: who a dialog was with, when the memory has a name for them
    (re.compile(r"([Aa] dialog opened) with .*? at " + _XY), r"\1"),
]
_WP744 = _OLD_FORMS[-1][0]
_WP748 = _OLD_FORMS[-2][0]
_WP750 = [p for p, _ in _OLD_FORMS[-4:-2]]


def wp750_old_words(feedback: str) -> str:
    """A feedback line without WP7.50's "The game moved you to (x,y)." and the fully-healed sentence, for the
    tests that replay logs made before it."""
    for pattern in _WP750:
        feedback = pattern.sub("", feedback)
    return feedback


def wp748_old_words(feedback: str) -> str:
    """A feedback line without WP7.48's sentence on the actions an act's stop left unrun, for the tests that
    replay logs made before it."""
    return _WP748.sub("", feedback)


def wp744_old_words(feedback: str) -> str:
    """A feedback line without WP7.44's "with LEADER BROCK (young man) at (6,5)" after "a dialog opened", for
    the tests that replay logs made after WP7.39 and before WP7.44."""
    return _WP744.sub(r"\1", feedback)


def wp739_old_words(feedback: str) -> str:
    """A feedback line in the words it had before WP7.39, for the tests that replay logs made before it:
    "blocked at (x,y)", "where these presses would have ended", "someone or something stands on", and
    without the same-answer and the not-used sentences."""
    for pattern, old in _OLD_FORMS:
        feedback = pattern.sub(old, feedback)
    return feedback


ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "wp739"
FIGHT_LINE = "FIGHT opens the move list with the cursor on PROTECT"


# --- 1. the move list's cursor in the action menu's choice text ------------------------------------

def test_the_action_menus_note_comes_before_the_line_on_how_to_pick():
    menu = Menu(tuple(Choice(label, at=(i >> 1, i & 1)) for i, label in enumerate(("FIGHT", "BAG", "POKéMON", "RUN"))),
                0, "What will WARTORTLE do?", layout=GRID, note=FIGHT_LINE)
    assert choice_text(menu) == ("What will WARTORTLE do?\nFIGHT\nBAG\nPOKéMON\nRUN\n" + FIGHT_LINE
                                 + '\nSend {"choose": "FIGHT"} to pick one.')
    assert menu == Menu(menu.choices, 0, menu.question, layout=GRID)      # a note changes no comparison


# --- 2. a blocked move names the tile it tried to enter -------------------------------------------

def test_a_blocked_press_names_the_tile_left_and_the_tile_it_tried():
    turned = _Seg("blocked", button=Button.DOWN, blocked_at=(42, 36), turned=True)
    assert _phrase(turned, {}) == "turned down but could not move from (42,36) into (42,37)"
    assert _phrase(_Seg("blocked", button=Button.UP, blocked_at=(6, 6)), {}) == "could not move up from (6,6) into (6,5)"
    move = _Seg("move", button=Button.RIGHT, tiles=1, count=1, blocked_at=(42, 36))
    assert _phrase(move, {}) == "moved 1 step right, then could not move from (42,36) into (43,36)"


def test_a_walk_that_stayed_blocked_says_where_it_stopped_not_that_the_block_is_there():
    w = WalkRun(0, 0, (3, 4), ended="blocked", steps=3, planned=9, end=(5, 6))
    assert _walk_phrase(w) == "walked 3 of 9 steps toward (3,4), then the way on from (5,6), where you stopped, was blocked"
    w = WalkRun(0, 0, (6, 3), ended="blocked", steps=0, planned=3, end=(6, 6))
    assert _walk_phrase(w) == "could not walk toward (6,3): the way on from (6,6), where you are, was blocked"


# --- 4. the same failed walk again ---------------------------------------------------------------

def test_a_failed_walk_is_counted_in_a_row_per_place_and_forgotten_once_it_gets_there():
    ex = Explorer()
    ex.maps["1.2"] = MapMemory("1.2", "Mt. Moon - B2F", 40, 40)
    walk = '{"walk_to": [25, 21]}'
    no_way = "no way to (25,21) was found from here"
    assert [ex.walk_answer("1.2", walk, no_way) for _ in range(3)] == [0, 1, 2]
    assert ex.walk_answer("1.2", walk, "(25,21) is not in this place") == 0       # another answer starts again
    assert ex.walk_answer("1.2", walk, "(25,21) is not in this place") == 1
    assert ex.walk_answer("9.9", walk, no_way) == 0                             # no memory of the map: nothing kept
    saved = ex.maps["1.2"].to_json()
    assert saved["walk_answers"] == [[walk, "(25,21) is not in this place", 2]]
    assert MapMemory.from_json("1.2", saved).walk_answers == {walk: ("(25,21) is not in this place", 2)}
    assert ex.walk_answer("1.2", walk, None) == 0                               # it got there: forgotten
    assert ex.maps["1.2"].walk_answers == {} and "walk_answers" not in ex.maps["1.2"].to_json()


# --- 3. the arrival matched to the warp the game used --------------------------------------------

def test_an_arrival_off_the_exit_is_matched_to_the_warp_the_game_put_the_player_on():
    ex = Explorer()
    m = MapMemory("16.1", "Route 4 - Pokémon Center 2F", 15, 9)
    m.exits[(1, 6)] = Exit(K_STAIRS, "left")
    ex._arrival = ("16.1", 2, 6, "Route 4 - Pokémon Center 1F", "left", "16.0")
    ex._arrive(m)                        # before WP7.39: the player stood beside the stairs, so none was found
    assert m.exits[(1, 6)].uses == 0 and m.exits[(1, 6)].came_from is None
    ex._arrival = ("16.1", 2, 6, "Route 4 - Pokémon Center 1F", "left", "16.0")
    ex._arrive(m, (1, 6))
    assert m.exits[(1, 6)].uses == 1 and m.exits[(1, 6)].came_from == "Route 4 - Pokémon Center 1F"
    assert m.exits[(1, 6)].came_key == "16.0"


# --- 5 and 6. a refused way around ---------------------------------------------------------------

def test_what_stands_on_a_tile_is_named_when_it_can_be_read():
    assert on_tile_words(("item ball", "thing"), (35, 5)) == "an item ball is on (35,5)"
    assert on_tile_words(("small tree", "thing"), (15, 69)) == "a small tree is on (15,69)"
    assert on_tile_words(("youngster", "person"), (3, 4)) == "a person (youngster) stands on (3,4)"
    assert on_tile_words(("someone", "person"), (3, 4)) == "someone stands on (3,4)"
    assert on_tile_words(("Snorlax", "pokemon"), (3, 4)) == "a Pokémon (Snorlax) stands on (3,4)"
    assert on_tile_words(None, (3, 4)) == "someone or something stands on (3,4)"


def test_a_refused_way_around_says_its_end_tile_is_where_nothing_in_the_way_would_have_taken_you():
    d = DetourRun(0, 0, (38, 37), ended="refused", refusal="end_not_standable", end_class="#")
    assert _refusal_sentence(d) == ("You were not walked around it: (38,37), where these presses would have ended had "
                                    "nothing been in the way, cannot be stood on.")
    d = DetourRun(0, 0, (35, 5), ended="refused", refusal="end_not_standable", end_class="P",
                  end_object=("item ball", "thing"))
    assert _refusal_sentence(d) == ("You were not walked around it: an item ball is on (35,5), where these presses "
                                    "would have ended had nothing been in the way.")
    d = DetourRun(0, 0, (7, 6), ended="arrived", steps=3, planned=3, kind="beside", stand=(7, 5), end=(7, 5),
                  end_object=("youngster", "person"))
    assert _detour_phrase(d) == ("you were walked around it to (7,5) in 3 steps, next to (7,6), where a person "
                                 "(youngster) now stands")


# --- 7. an item that had no effect ---------------------------------------------------------------

def _facts(antidotes: int):
    stacks = (ItemStack(14, "Antidote", antidotes),) if antidotes else ()
    return SimpleNamespace(snapshot=SimpleNamespace(bag={"Items": stacks + (ItemStack(13, "Potion", 5),)}))


def test_an_item_with_no_effect_is_said_to_be_still_in_the_bag_only_when_the_count_did_not_change():
    seen = ("It won't have any effect.",)
    assert _no_effect_sentence(seen, [], _facts(1), _facts(1), 14) == "Antidote was not used: it is still in your bag (x1)."
    assert _no_effect_sentence(seen, [], _facts(2), _facts(1), 14) is None      # one was used after all
    assert _no_effect_sentence((), [], _facts(1), _facts(1), 14) is None        # no such message
    assert _no_effect_sentence(seen, [], _facts(1), _facts(1), 0) is None       # no item being used
    assert _no_effect_sentence(seen, [], _facts(0), _facts(0), 14) is None      # not in the bag at all


# --- the old words, for tests that replay older logs ----------------------------------------------

def test_the_old_words_are_what_the_logs_hold():
    """Logged lines (T1358, T3521, T1344, the walk of tests/test_blocked_note.py) against the new words."""
    pairs = [
        ("Turned down but could not move: blocked at (35,36). You were not walked around it: (38,37), where these "
         "presses would have ended, cannot be stood on.",
         "Turned down but could not move from (35,36) into (35,37). You were not walked around it: (38,37), where "
         "these presses would have ended had nothing been in the way, cannot be stood on."),
        ("Moved 2 of 5 steps up, then blocked at (33,8). You were not walked around it: someone or something stands "
         "on (35,5), where these presses would have ended.",
         "Moved 2 of 5 steps up, then could not move from (33,8) into (33,7). You were not walked around it: an item "
         "ball is on (35,5), where these presses would have ended had nothing been in the way."),
        ("Could not move up: blocked at (6,4), then a dialog opened.",
         "Could not move up from (6,4) into (6,3), then a dialog opened."),
        ("Could not walk toward (6,3): blocked at (6,6).",
         "Could not walk toward (6,3): the way on from (6,6), where you are, was blocked."),
        ("No way to Mt. Moon - B1F is known from here: go_to only follows ways you have already used.",
         "No way to Mt. Moon - B1F is known from here: go_to only follows ways you have already used. The same "
         'answer as the last 2 times you sent {"go_to": "Mt. Moon - B1F"} here.'),
        ("Pressed A: a message appeared.", "Pressed A: a message appeared. Potion was not used: it is still in your "
                                           "bag (x5)."),
    ]
    for old, new in pairs:
        assert wp739_old_words(new) == old


# --- On the real game -----------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


def _act(adapter, actions):
    return adapter.act([action_from_json(x, "actions") for x in actions], auto_advance_text=True,
                       walk_around=WalkAround(2.0, 4))


@pytest.mark.rom
def test_rom_the_action_menu_says_where_fight_opens_the_move_list_t3148(adapter):
    adapter.resume(FIX / "battle_turn3148.state")
    o = adapter.observe()
    assert FIGHT_LINE in o.dialog_text.splitlines()          # logged before: the four entries and the choose line
    r = _act(adapter, [{"choose": "FIGHT"}])
    assert r.feedback == "Chose FIGHT: the move list opened."
    o = adapter.observe()
    assert not any(line.startswith("> ") for line in o.dialog_text.splitlines())   # no cursor mark on the list
    assert "cursor on PROTECT." in o.dialog_text            # WP7.42: the note says where the cursor is
    r = _act(adapter, [{"button": "A", "count": 1}])
    assert "PROTECT" in r.feedback                          # the move the line named is the one an A uses


@pytest.mark.rom
def test_rom_blocked_presses_and_a_refused_way_around_t1358(adapter):
    adapter.resume(FIX / "b1f_turn1358.state")
    adapter.observe()
    r = _act(adapter, [{"button": "DOWN", "count": 1}, {"button": "RIGHT", "count": 3}])
    # logged: "Turned down but could not move: blocked at (35,36). You were not walked around it: (38,37),
    # where these presses would have ended, cannot be stood on."
    assert r.feedback == ("Turned down but could not move from (35,36) into (35,37). You were not walked around it: "
                          "(38,37), where these presses would have ended had nothing been in the way, cannot be stood on. "
                          "DOWN was blocked, so the action you sent after it was not run.")   # WP7.48
    assert r.blocked_note == "The tile at (35,37) is blocked (# on the map): it cannot be walked on."


@pytest.mark.rom
def test_rom_an_item_ball_on_the_end_tile_is_named_t3521(adapter):
    adapter.resume(FIX / "b2f_turn3521.state")
    adapter.observe()
    r = _act(adapter, [{"button": "UP", "count": 5}, {"button": "RIGHT", "count": 2}])
    # logged: "Moved 2 of 5 steps up, then blocked at (33,8). You were not walked around it: someone or
    # something stands on (35,5), where these presses would have ended."
    assert r.feedback == ("Moved 2 of 5 steps up, then could not move from (33,8) into (33,7). You were not walked "
                          "around it: an item ball is on (35,5), where these presses would have ended had nothing "
                          "been in the way. UP was blocked, so the action you sent after it was not run.")   # WP7.48


@pytest.mark.rom
def test_rom_side_stairs_count_as_used_after_a_scene_and_go_to_follows_them_t2041(adapter):
    adapter.resume(FIX / "pc1f_turn2041.state")
    adapter.observe()
    r = _act(adapter, [{"walk_to": [1, 6]}, {"button": "A", "count": 1}])
    assert r.feedback == ("Walked 7 steps to the entrance at (1,6) and went through it into Route 4 - Pokémon Center "
                          "2F. The text was advanced for you (14 boxes), and you can move again. The game moved you "
                          "from (2,6) to (2,4). The place changed after the walk_to, so the action you sent after it was not "
                          "run.")   # WP7.48; WP7.50: the receptionist's scene walks the player to (2,4)
    o = adapter.observe()
    assert o.location == "Route 4 - Pokémon Center 2F"
    assert ("- stairs or entrance (1,6): you came in here from Route 4 - Pokémon Center 1F"   # was "not used yet"
            in o.explored_text)                                                   # WP7.49: the full label
    assert "(1,6)" not in (o.untried_text or "")
    r = _act(adapter, [{"go_to": "Mt. Moon - B1F"}])
    # Since WP7.43 B1F is spoken of as parts (two of its four known); until WP7.45 its own name listed them
    # ('"Mt. Moon - B1F" could mean ... (north part: 4 exits away) or ... (south-east part: 4 exits away)').
    # Now both are 4 exits away, so the part with more tiles is gone to and the other is named.
    assert r.feedback.startswith("Walked 2 steps and entered Route 4 - Pokémon Center 1F. On the way to Mt. Moon - "
                                 "B1F (south-east part): next through Route 4. Send the same go_to again to go on. "
                                 "Mt. Moon - B1F has another part: the north part (4 exits away).")
    adapter.observe()
    r = _act(adapter, [{"go_to": "Mt. Moon - B1F (north part: 4 exits away)"}])
    # logged (T2052): "No way to Mt. Moon - B1F is known from here: go_to only follows ways you have already used."
    # (WP7.45: the plain name above already walked to Pokémon Center 1F, so this goes on from there)
    assert r.feedback.endswith("entered Route 4. On the way to Mt. Moon - B1F (north part): next through "
                               "Mt. Moon - 1F. Send the same go_to again to go on.")


@pytest.mark.rom
def test_rom_the_same_failed_walk_says_so_and_the_count_is_saved_t2609(adapter, tmp_path):
    adapter.resume(FIX / "b2f_turn2609.state")
    # WP7.47: the pocket is one part of B2F, and (25,21) lies in another
    no_way = ("No way to (25,21) was found from here: that tile can be stood on, but nothing on this map connects "
              "it to where you are. (25,21) is in the middle part of this place: no way you have used reaches the "
              "middle part.")
    feedback = []
    for _ in range(2):
        adapter.observe()
        feedback.append(_act(adapter, [{"walk_to": [25, 21]}]).feedback)
    assert feedback == [no_way, no_way + ' The same answer as the last time you sent {"walk_to": [25, 21]} here.']
    adapter.save_checkpoint(tmp_path / "again.state")
    adapter.resume(tmp_path / "again.state")
    adapter.observe()
    assert _act(adapter, [{"walk_to": [25, 21]}]).feedback == \
        no_way + ' The same answer as the last 2 times you sent {"walk_to": [25, 21]} here.'


@pytest.mark.rom
def test_rom_an_antidote_with_no_effect_is_still_in_the_bag_t951(adapter):
    adapter.resume(FIX / "bag_turn951.state")
    for name, said in (("ANTIDOTE", "Chose ANTIDOTE: an item submenu opened."),
                       ("USE", "Chose USE: the Pokémon list opened.")):
        adapter.observe()
        assert adapter.act([Choose(name)], auto_advance_text=True).feedback == said
    adapter.observe()
    r = adapter.act([Choose("WARTORTLE")], auto_advance_text=True)
    # logged (T953): "Chose WARTORTLE: a message appeared. The text was advanced for you (1 box), and now the
    # bag is open."
    assert r.feedback == ("Chose WARTORTLE: a message appeared. The text was advanced for you (1 box), and now the bag "
                          "is open. Antidote was not used: it is still in your bag (x1).")
    # the same three picks in one act (a chain of chooses), from the same save
    adapter.resume(FIX / "bag_turn951.state")
    adapter.observe()
    r = adapter.act([Choose("ANTIDOTE"), Choose("USE"), Choose("WARTORTLE")], auto_advance_text=True)
    assert r.feedback.endswith("Antidote was not used: it is still in your bag (x1).")
