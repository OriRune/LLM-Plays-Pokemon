"""WP2.30 (fix pack 3, Dec 13, 2026): screens the harness could not read.

Each test reproduces a fault found in the Dec 12 to 13 audits of the Terra, Luna and small-model games. The frames of
every screen driven here were compared with the text by eye while it was written."""
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Choose, Press, WalkAround, WalkTo
from harness.gen3 import boxes
from harness.gen3.actions import match_choice
from harness.gen3.mode import Choice, read_mode

FIX = Path(__file__).parent / "fixtures" / "wp230"


@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


class Game:
    """A fixture played through ``act``: "A", "DOWN*3", and "@NAME" for a choose."""

    def __init__(self, bridge, name: str, **kw):
        from harness.gen3.adapter import Gen3Adapter
        from harness.gen3.scenarios import find_scenario
        kw.setdefault("menu_choice", True)
        self.bridge = bridge
        self.a = Gen3Adapter(bridge, map_style="rays", **kw)
        self.a.start(dataclasses.replace(find_scenario("S5"), state_path=FIX / f"{name}.state"), 0)
        self.obs = self.a.observe()

    def act(self, *items, auto=True):
        out = []
        for i in items:
            if not isinstance(i, str):
                out.append(i)
            elif i.startswith("@"):
                out.append(Choose(i[1:]))
            else:
                name, _, n = i.partition("*")
                out.append(Press(Button[name], int(n or 1)))
        self.r = self.a.act(out, auto_advance_text=auto, walk_around=WalkAround())
        self.obs = self.a.observe()
        return self.r.feedback

    @property
    def text(self) -> str:
        return self.obs.dialog_text or ""

    @property
    def mode(self):
        return read_mode(self.bridge, self.a.profile)


# --- 1: the PC's box screens -------------------------------------------------------------------------

def test_toward_reaches_every_place_of_the_box_screen():
    """The presses ``toward`` names, followed by the game's cursor rules (HandleInput_InBox_Normal and the others)."""
    def press(at, button):
        a, p = at
        if a == boxes.IN_BOX:
            if button == "START":
                return boxes.BOX_TITLE, 0
            return boxes.IN_BOX, p + {"UP": -6, "DOWN": 6, "LEFT": -1, "RIGHT": 1}[button]
        if a == boxes.BOX_TITLE:
            return (boxes.BUTTONS, 0) if button == "UP" else (boxes.IN_BOX, 2)
        return (boxes.BOX_TITLE, 0) if button == "DOWN" else (boxes.BUTTONS, 1 - p)

    places = [(boxes.IN_BOX, i) for i in range(30)] + [(boxes.BOX_TITLE, 0), (boxes.BUTTONS, 0), (boxes.BUTTONS, 1)]
    for start in places:
        for goal in places:
            at, n = start, 0
            while at != goal:
                at, n = press(at, boxes.toward(at, goal)), n + 1
                assert n < 14, (start, goal)
            assert boxes.toward(at, goal) is None


def test_yes_and_no_are_never_part_of_a_name():
    mons = [Choice("VENONAT", "Lv24 (row 2, column 1)"), Choice("CANCEL")]
    assert match_choice(mons, "NO") == ("unknown", [])
    assert match_choice(mons, "a") == ("unknown", [])
    assert match_choice(mons, "venonat") == ("found", [0])


def box_game(bridge, *first) -> Game:
    g = Game(bridge, "terra_pc_17800")
    g.act("A")
    g.act("@BILL'S PC")
    g.act(*first)
    return g


@pytest.mark.rom
def test_box_screen_is_read_and_a_pokemon_moves_in_one_reply(bridge):
    """Terra T17804 to T17829: "little visible change", "the screen changed", and choose said no menu was open."""
    g = box_game(bridge)
    assert g.act("@MOVE POKéMON") == ("Chose MOVE POKéMON: the Pokémon storage boxes opened: BOX4, 4 of 30 slots taken.")
    assert g.text == (
        "POKéMON storage boxes, opened for MOVE POKéMON.\n"
        "BOX4: 4 of 30 slots taken, 5 rows of 6. Each Pokémon is after its column's number:\n"
        "Row 1: 1 EXEGGCUTE Lv24, 2 KANGASKHAN Lv25, 3 NIDORINA Lv31, 4 NIDORINO Lv33\n"
        "Rows 2 to 5 are empty.\n"
        "The cursor is on row 1, column 1 (EXEGGCUTE Lv24).\n"
        "Above row 1 is the box's name (LEFT and RIGHT there show another box, A opens the box's menu); below row 5 "
        "are the buttons PARTY POKéMON and CLOSE BOX.\n"
        'Send {"choose": "EXEGGCUTE"} to pick one.')
    assert "storage boxes are open" in g.obs.facts_text and "not read" not in g.obs.facts_text
    assert g.act("DOWN", "A") == "Pressed DOWN, A: cursor is now on row 2, column 1 (empty), then nothing changed."
    assert g.act("START", "RIGHT") == ("Pressed START, RIGHT: cursor is now on the box's name, BOX4, then the box shown "
                                       "is now BOX5, 10 of 30 slots taken.")
    assert g.act("@BOX5", "@JUMP", "@BOX7").endswith(
        "then the game asks which box, showing BOX5, 10/30, then chose BOX7: the box shown is now BOX7, 19 of 30 slots "
        "taken.")
    assert g.act("@PIKACHU", "@MOVE") == ("Chose PIKACHU: the choices for PIKACHU Lv3 opened, then chose MOVE: picked up "
                                          "PIKACHU Lv3 from BOX7 (row 2, column 3).")
    assert "In hand: PIKACHU Lv3." in g.text
    assert g.act("DOWN", "A").endswith("then the choices for PIKACHU Lv3 opened, cursor on PLACE.")
    fb = g.act("@PLACE")                      # T17826: "Exeggcute joined your Pokémon and was sent to the PC ..."
    assert fb == "Chose PLACE: put PIKACHU Lv3 down in BOX7 (row 3, column 3)."
    assert g.a.last_details["settles"][-1][0] == "idle"


@pytest.mark.rom
def test_deposit_withdraw_and_release(bridge):
    g = box_game(bridge, "@DEPOSIT POKéMON")
    assert "Party (its column is open): 1 ARBOK Lv22, 2 BEEDRILL Lv13" in g.text
    assert g.act("@arbok", "@STORE", "@BOX3").endswith("then chose BOX3: stored ARBOK Lv22 in BOX3 (row 1, column 1).")
    g.act("@BEEDRILL", "@STORE", "@BOX1")     # full: the box stays to be chosen
    assert g.r.seen_text == ("The BOX is full.",) and g.mode.detail == "pc_which_box"
    g.act("B")
    assert g.act("B") == "Pressed B: a yes/no question appeared."
    g.act("@NO")
    g.act("@WITHDRAW POKéMON")
    g.act("START", "LEFT")
    fb = g.act("@ARBOK", "@WITHDRAW")
    assert fb.endswith("then chose WITHDRAW: withdrew ARBOK Lv22 from BOX3: it is now party member 6.")
    assert "6. Arbok Lv 22" in g.obs.facts_text       # the game counts the party only as the boxes close
    g.act("@CLOSE BOX")
    assert "joined" not in g.act("@YES")
    g.act("@MOVE POKéMON")
    fb = g.act("@PARTY POKéMON", "@ARBOK", "@RELEASE", "@YES")      # the yes/no always stops the act
    assert "a yes/no question appeared" in fb and "answer it yourself" in fb
    assert g.text.startswith("Release this POKéMON?\nThe Pokémon shown is ARBOK Lv22.")
    assert g.act("@YES").startswith("Answered YES: released ARBOK Lv22.")
    assert g.r.seen_text == ("ARBOK was released.", "Bye-bye, ARBOK!")


@pytest.mark.rom
def test_moving_held_items_and_the_marks(bridge):
    g = box_game(bridge, "@MOVE ITEMS")
    fb = g.act("@PARTY POKéMON", "@LAPRAS", "@TAKE")
    assert fb.endswith("then chose TAKE: LAPRAS Lv54 no longer holds Quick Claw.")
    assert "In hand: the item Quick Claw." in g.text
    assert "ARBOK Lv22 now holds Quick Claw" in g.act("@ARBOK", "@GIVE")
    g.act("B", "B")
    g.act("@NO")
    g.act("@MOVE POKéMON")
    g.act("@EXEGGCUTE", "@MARK")
    assert "circle: off" in g.text
    assert g.act("DOWN", "A") == "Pressed DOWN, A: cursor is now on square: off, then square is now on."
    assert "square: on" in g.text


# --- 2 (item 49): the Seagallop harbours' list --------------------------------------------------------

@pytest.mark.rom
def test_ferry_list_is_read_on_both_pages(bridge):
    """Terra T21622 to T21625: "Where do you want to sail?" alone, choose refused, and "Nothing changed after DOWN x4, A"
    when OTHER had turned the page."""
    g = Game(bridge, "terra_ferry_21621")
    g.act(WalkTo(8, 6), "A")
    assert [c.label for c in read_mode(bridge, g.a.profile, menu=True).menu.choices] == [
        "VERMILION", "ONE ISLAND", "TWO ISLAND", "THREE ISLAND", "OTHER", "EXIT"]       # SIX ISLAND is here
    assert g.text.startswith("Ahoy, there!\nWhere do you want to sail?\nVERMILION\nONE ISLAND\n")
    fb = g.act("DOWN*4", "A", "A")
    assert fb.startswith("Pressed DOWN x4, A: cursor is now on OTHER, then the list changed, now with FOUR ISLAND, FIVE "
                         "ISLAND, SEVEN ISLAND, OTHER, EXIT; cursor on FOUR ISLAND.")
    assert len(g.r.executed) == 5 and g.r.stop_event == "dialog_changed"     # the second A was for the old list
    assert g.act("@OTHER").startswith("Chose OTHER: the list changed, now with VERMILION,")
    assert "entered Four Island - Harbor" in g.act("@OTHER", "@FOUR ISLAND")


# --- 3 (items 33 and 56): the Pokédex's contents and the caught marks -----------------------------------

@pytest.mark.rom
def test_pokedex_contents_take_choose_and_lists_show_the_caught_mark(bridge):
    """Terra T16645 and seven more: "> NUMERICAL MODE" on screen, and choose said the entries cannot be chosen."""
    g = Game(bridge, "terra_pc_17800")
    g.act("START", "@POKéDEX")
    assert g.text.startswith("POKéDEX\nNUMERICAL MODE\nGrassland POKéMON\n") and "\nCLOSE POKéDEX\n" in g.text
    assert "POKéMON LIST" not in g.text                            # a heading is no entry
    assert g.act("@NUMERICAL MODE") == "Chose NUMERICAL MODE: the Pokémon list opened."     # WP7.84
    assert g.text.startswith("POKéDEX\n> No. 001 BULBASAUR (caught)\n  No. 002 IVYSAUR (caught)\n  No. 003 VENUSAUR (caught)\n"
                             "  No. 004 CHARMANDER\n")
    g.act("B")
    assert g.act("@A TO Z MODE") == "Chose A TO Z MODE: the Pokémon list opened."
    assert g.text.startswith("POKéDEX\n> No. 063 ABRA (caught)\n")
    g.act("B")
    assert g.act("@CLOSE POKéDEX") == "Chose CLOSE POKéDEX: went back to the start menu."


@pytest.mark.rom
def test_a_wild_foe_caught_before_is_said(bridge):
    g = Game(bridge, "terra_zubat_16900")
    line, = (x for x in g.obs.facts_text.split("\n") if x.startswith("Opponent"))
    assert line == "Opponent (wild): Zubat Lv 9, HP 4%, already caught (the ball by its name)"
    g = Game(bridge, "terra_exeggcute_17500")
    assert "Opponent (wild): Exeggcute Lv 24, HP 100%\n" in g.obs.facts_text


# --- 4 (item 57): the summary pages say how to leave ---------------------------------------------------

@pytest.mark.rom
def test_the_summary_says_b_goes_back(bridge):
    """Qwen3.5 9B (small2), T52 to T129 on "POKéMON INFO" with nothing said of B."""
    g = Game(bridge, "terra_pc_17800")
    g.act("START", "@POKéMON")
    g.act("A")
    g.act("@SUMMARY")
    assert g.text == "ARBOK Lv22\nPOKéMON INFO\nLEFT and RIGHT turn the page. B goes back."
    assert g.act("@CANCEL") == ('Could not choose "CANCEL" because there is nothing to choose on this screen: '
                                "B goes back.")
    g.act("RIGHT*2", "A")
    assert "\n  CANCEL\n" in g.text and "B, or A on CANCEL, goes back" in g.text and "> GLARE" in g.text     # WP7.86
    g.act("B")
    assert g.act("B") == "Pressed B: went back to the Pokémon submenu, cursor on SUMMARY."


# --- 5 (item 52): the rod's texts ----------------------------------------------------------------------

@pytest.mark.rom
def test_fishing_texts_are_read(bridge):
    """Terra T18275 (and T2930-2935, Luna T18738): "a message appeared" and no text, then START "the screen
    changed" and "text is on the screen"."""
    cast = ("START", "@BAG", "@KEY ITEMS", "@SUPER ROD", "@USE")
    g = Game(bridge, "terra_fishing_18274")
    seen = []
    for _ in range(12):                                            # the bite is the game's chance
        g.act(*cast, auto=False)
        assert g.mode.detail == "dialog"
        seen.append(g.text)
        if g.text != "Not even a nibble…":
            break
        g.act("A")
    assert len(seen) > 1 and seen[-1] == "A POKéMON's on the hook!"
    assert g.act("START", auto=False) == "Nothing changed after START: a text box was still on the screen."
    assert g.act("A").startswith("Pressed A: a battle started (wild ")


# --- 6 (items 65 and 67): an egg and its hatching ------------------------------------------------------

@pytest.mark.rom
def test_an_egg_is_an_egg(bridge):
    """Terra T19579 read "タマゴ (Togepi) joined the party."."""
    g = Game(bridge, "terra_egg_19578")
    assert g.act("@RUN", WalkTo(14, 11), "A").endswith("An Egg joined the party.")
    assert "\n6. Egg\n" in g.obs.facts_text
    assert "an Egg joined your party" in g.obs.events_text and "Togepi" not in g.obs.events_text
    g.act("B")                                                     # nothing new of the egg on the next act
    assert "hatched" not in g.obs.events_text
    g.act("START", "@POKéMON")
    assert "\nEGG\nCANCEL\n" in g.text
    g.act("@EGG")
    assert g.text.startswith("EGG\nSUMMARY\n")
    g.act("@SUMMARY")
    assert g.text == "EGG\nPOKéMON INFO\nB goes back."


@pytest.mark.rom
def test_an_egg_hatches(bridge):
    """Terra T19923 to T19932: ten turns of blind A, B and START on "a screen the harness cannot read"."""
    g = Game(bridge, "terra_hatch_19922")
    r = g.act(WalkTo(8, 6))
    assert r.endswith("and now a question is waiting. The Egg hatched: it is a Togepi.")
    assert g.r.seen_text == ("Huh?", "TOGEPI hatched from the EGG!")
    assert g.mode.detail == "yes_no"
    assert g.text.startswith("Would you like to nickname the newly\nhatched TOGEPI?\nYES\nNO")
    assert g.act("@NO") == "Chose NO: the dialog closed and you can move."
    g = Game(bridge, "terra_hatch_19922")
    g.act(WalkTo(8, 6))
    assert g.act("@YES") == "Answered YES: the naming screen opened."
    assert g.mode.detail == "naming_screen" and g.text.startswith("TOGEPI's nickname?")


# --- 7 (item 53): Braille ------------------------------------------------------------------------------

BRAILLE = "(A text written in Braille: page {} of it is open. {}.)"
MORE, LAST = "A goes on to the next page", "A closes it"


@pytest.mark.rom
def test_braille_is_said_to_be_braille_and_never_a_stale_text(bridge):
    """Terra T18872: the wall of Braille read "RED put the RUBY in the KEY ITEMS POCKET.", the text before it."""
    g = Game(bridge, "terra_ruby_18871")
    r = g.act(WalkTo(7, 2), "A")
    assert r == "Walked 5 steps to (7,3), next to (7,2), facing up, then a dialog opened from looking at the tile (7,2), where no person stands."
    assert g.text == BRAILLE.format(1, MORE) and g.r.seen_text == ()     # not paged: the dots are in the picture only
    g.act("A*7")
    assert g.text == BRAILLE.format(8, LAST) and g.r.seen_text == ()
    assert g.act("A") == "Pressed A: the dialog closed and you can move."


@pytest.mark.rom
def test_sixteen_braille_pages_are_counted(bridge):
    """Terra T21551 to T21568: 17 presses each answered "the screen changed", with no text."""
    g = Game(bridge, "terra_braille_21550")
    g.act(WalkTo(7, 2), "A")
    assert g.act("A*2") == "Pressed A x2: advanced the text twice."
    assert g.text == BRAILLE.format(3, MORE)
    g.act("B*12")
    assert g.text == BRAILLE.format(15, MORE)
    g.act("A")
    assert g.text == BRAILLE.format(16, LAST)


# --- 8 (item 51): the Pokémon blown out of the battle --------------------------------------------------

@pytest.mark.rom
def test_the_pokemon_blown_away_is_the_one_that_was_out(bridge):
    """Terra T18257: Lapras had come out in the same turn, and the result said "blew your Pidgeotto"."""
    g = Game(bridge, "terra_blown_18256")
    r = g.act("@POKéMON", "@LAPRAS", "@SHIFT")
    assert g.r.seen_text[-1] == "Wild PIDGEY used\nWHIRLWIND!"
    assert "the battle ended: the wild Pidgey blew your Lapras out of the battle" in r


# --- 9: a person on other ground, and dolls ------------------------------------------------------------

@pytest.mark.rom
def test_a_person_on_another_level_is_out_of_reach(bridge):
    """Terra T20051: "Nothing to interact with: the tile in front of you, (14,10), is a person (hiker)."."""
    g = Game(bridge, "terra_hiker_20050")
    g.act(WalkTo(14, 10))                                          # cut short by a wild battle, as T20050 was
    g.act("@RUN")
    g.act(WalkTo(14, 10), "A")
    assert g.r.blocked_note == ("Nothing to interact with from here: a person (hiker) is at (14,10), but on another "
                                "level (higher or lower ground) than you, and A does not reach across.")


@pytest.mark.rom
def test_dolls_are_things_not_people(bridge):
    """Terra's prompts from T20653: "Lorelei's House (none; 5 people not talked to)": five stuffed Pokémon."""
    g = Game(bridge, "terra_dolls_20648")
    g.act(WalkTo(6, 4), "A")
    assert g.r.seen_text == ("Stuffed POKéMON dolls galore!",)
    said = g.obs.explored_text
    assert 'Psyduck (6,4) checked, showed "Stuffed POKéMON dolls galore!"' in said and "talked to" not in said
    g.act(WalkTo(4, 7), "DOWN")
    assert "Lorelei's House (none)" in g.obs.explored_text and "people not talked to" not in g.obs.explored_text.split(
        "Lorelei's House")[1].split(")")[0]
