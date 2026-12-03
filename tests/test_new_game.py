"""WP7.40: the new-game start (S0, ``states/firered/s0_new_game.state``) and its intro, read and played.

S0 is the first frame of the intro that takes keys: the CONTROLS guide's page 1
(``tools/build_state_s0.py``). From there every screen of the intro is read (``mode._new_game``):
the CONTROLS pages and the pages of text over Pikachu as pages of text (detail ``dialog``), Oak's
speech as text boxes, "Are you a boy? Or are you a girl?" and the rival's list of names as menus a
``choose`` picks from (``multichoice``), "So your name is X." and "...Er, was it X?" as yes/no
questions, the naming keyboards (``naming_screen``) and the closing scene (``cutscene``) until the
player stands in the bedroom. Before that no map is loaded, and the facts say so
(``facts.INTRO_LOCATION``) instead of naming the Battle Colosseum, whose number the empty save block
holds; no story milestone is true there.

Played through ``act`` twice, as the brief asked: a girl named with ``type`` whose rival is named on
his naming screen, then refused and named from the preset list; and a boy by buttons alone (FireRed
gives the player no list of names: an empty name keeps the random preset the game chose, KENE here).
Every frame of a third run from S0 to the bedroom is read, and none is ``unknown``.
``WP740_FRAMES=DIR`` saves the frames each step checks.

Without the ROM: the mode reader on the memory it read at each screen of the girl's run
(``tests/fixtures/wp740/intro_moments.json``, as ``tests/fixtures/mode/moments.json`` is made; rewritten
on purpose with ``UPDATE_WP740_FIXTURES=1``).
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

from harness.core.interfaces import Button, Choose, Press, Scenario, TypeName

ROOT = Path(__file__).resolve().parent.parent
MOMENTS = ROOT / "tests" / "fixtures" / "wp740" / "intro_moments.json"
STATES = ROOT / "states" / "firered"
S0 = STATES / "s0_new_game.state"
PASS = "entered:MAP_PALLET_TOWN_PLAYERS_HOUSE_2F"

INTRO_FACTS = "Name: {}\nLocation: none yet: this is the new game's introduction, before the game world\nMode: {}"
PAGE_1 = "CONTROLS    [A]NEXT\nThe various buttons will be explained in\nthe order of their importance."
PAGE_2 = ("[A]NEXT [B]BACK\n"
          "+Control Pad: Moves the main character. Also used to choose various data headings.\n"
          "A Button: Used to confirm a choice, check things, chat, and scroll text.\n"
          "B Button: Used to exit, cancel a choice, and cancel a mode.")
PAGE_3 = ("[A]NEXT [B]BACK\n"
          "START Button: Press this button to open the MENU.\n"
          "SELECT Button: Used to shift items and to use a registered item.\n"
          "L Button and R Button: If you need help playing the game, or on how to do things, press the L or R Button.")
PIKACHU_1 = ("[A]NEXT\nIn the world which you are about to\nenter, you will embark on a grand\nadventure with you as "
             "the hero.\n\nSpeak to people and check things\nwherever you go, be it towns, roads,\nor caves. Gather "
             "information and\nhints from every source.")
PIKACHU_2 = ("[A]NEXT [B]BACK\nNew paths will open to you by helping\npeople in need, overcoming challenges,\nand "
             "solving mysteries.\n\nAt times, you will be challenged by\nothers and attacked by wild creatures.\nBe "
             "brave and keep pushing on.")
PIKACHU_3 = ("[A]NEXT [B]BACK\nThrough your adventure, we hope\nthat you will interact with all sorts\nof people and "
             "achieve personal growth.\nThat is our biggest objective.\n\nPress the A Button, and let your\nadventure "
             "begin!")
OAK = ("Hello, there!\nGlad to meet you!", "Welcome to the world of POKéMON!", "My name is OAK.",
       "People affectionately refer to me\nas the POKéMON PROFESSOR.", "This world…",
       "…is inhabited far and wide by\ncreatures called POKéMON.", "For some people, POKéMON are pets.\nOthers use them for battling.",
       "As for myself…", "I study POKéMON as a profession.", "But first, tell me a little about\nyourself.")
GENDER = "Now tell me. Are you a boy?\nOr are you a girl?"
KEYBOARD = ("Name so far: {} ({} of 7 letters)\nKeyboard: UPPER\n"
            "{}A    B    C    D    E    F    space    .        page button (to lower)\n"
            "  G    H    I    J    K    L    space    ,        BACK button\n"
            "  M    N    O    P    Q    R    S        space    OK button\n"
            "  T    U    V    W    X    Y    Z        space\n"
            'Labels on the screen: "+MOVE  A OK  B BACK" along the top; SELECT under the page button, '
            "B BUTTON under BACK, START under OK.")
NAMES = ("NEW NAME", "GREEN", "GARY", "KAZ", "TORU")


def choices(question: str, entries, first: str | None = None) -> str:
    return "\n".join([question, *entries, 'Send {"choose": "%s"} to pick one.' % (first or entries[0])])


def cursor_list(question: str, entries, at: int) -> str:
    return "\n".join([question, *(("> " if i == at else "  ") + e for i, e in enumerate(entries))])


@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, menu_choice: bool):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, menu_choice=menu_choice)
    a.start(Scenario("s0_new_game", "S0", S0, PASS, 120), 0)
    a.watch_milestones([PASS])
    return a


class Play:
    """Acts and observations, each checked: settled without the cap or the quiet rule, never ``unknown``.
    ``record``: called with a name and the bridge at each observation (the moments' capture)."""

    def __init__(self, adapter, name: str, record=None):
        self.a, self.name, self.n, self.record = adapter, name, 0, record
        self.o = self.observe()

    def observe(self):
        if self.record is not None:
            self.record(f"{self.name}_{self.n:02d}", self.a.bridge)
        o = self.a.observe()
        assert o.facts["mode_detail"] != "unknown", o.facts
        out = os.environ.get("WP740_FRAMES")
        if out:
            Path(out).mkdir(parents=True, exist_ok=True)
            o.screenshot.save(Path(out) / f"{self.name}_{self.n:02d}.png")
        self.n += 1
        return o

    def act(self, *actions, auto: bool = True):
        actions = [Press(a) if isinstance(a, Button) else a for a in actions]
        r = self.a.act(actions, auto_advance_text=auto)
        assert not r.details["cap_hits"] and not r.details["quiet"], r.details
        assert not r.settle_capped
        self.o = self.observe()
        return r


@pytest.mark.rom
def test_s0_is_where_the_brief_says(bridge):
    from harness.gen3.facts import read_facts
    from harness.gen3.mode import read_mode
    from harness.gen3.profiles import profile_for
    bridge.load_state(S0)
    profile = profile_for(bridge)
    ms = read_mode(bridge, profile)
    assert (ms.mode, ms.detail, ms.idle, ms.waiting_for, ms.text) == ("other", "dialog", True, "advance_text", PAGE_1)
    assert ms.debug["tasks"] == ["Task_ControlsGuide_HandleInput"] and not ms.debug["fade"]
    facts = read_facts(bridge, profile)
    assert facts.text == INTRO_FACTS.format("(not chosen yet)", "a page of text is shown")
    assert facts.location == "the new game's introduction" and set(facts.milestones_now) == set()


@pytest.mark.rom
def test_s0_rebuilds_identical(tmp_path):
    spec = importlib.util.spec_from_file_location("build_state_s0", ROOT / "tools" / "build_state_s0.py")
    s0 = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("build_state_s0", s0)
    spec.loader.exec_module(s0)
    assert s0.run(tmp_path) == json.loads((STATES / "manifest.json").read_text())["states"]["s0_new_game"]


@pytest.mark.rom
def test_every_page_reads_forward_and_back(bridge):
    """Without auto-advance: the CONTROLS pages and the Pikachu pages one press at a time, B back."""
    p = Play(_adapter(bridge, menu_choice=False), "pages")
    assert p.o.dialog_text == PAGE_1
    for buttons, text in ((["A"], PAGE_2), (["A"], PAGE_3), (["B"], PAGE_2), (["A", "A"], PIKACHU_1),
                          (["A"], PIKACHU_2), (["B"], PIKACHU_1), (["A"], PIKACHU_2), (["A"], PIKACHU_3)):
        p.act(*[Button(b) for b in buttons], auto=False)
        assert p.o.dialog_text == text, buttons
        assert p.o.facts_text == INTRO_FACTS.format("(not chosen yet)", "a page of text is shown")
    for text in OAK:
        if text == "This world…":      # it waits for no press: Nidoran comes out of its ball after it
            continue
        r = p.act(Button.A, auto=False)
        assert p.o.dialog_text == text
        assert r.seen_text == (("This world…",) if text.startswith("…is inhabited") else ())
        assert p.o.facts_text == INTRO_FACTS.format("(not chosen yet)", "a dialog box is open")
    r = p.act(Button.A, auto=False)
    assert p.o.dialog_text == cursor_list(GENDER, ["BOY", "GIRL"], 0)
    assert r.feedback == "Pressed A: a choice menu appeared."


@pytest.mark.rom
def test_a_girl_named_by_type_and_her_rival_from_the_list(bridge, record=None):
    p = Play(_adapter(bridge, menu_choice=True), "girl", record)
    assert p.o.dialog_text == PAGE_1
    r = p.act(Button.A)
    assert r.seen_text == (PAGE_2, PAGE_3, PIKACHU_1, PIKACHU_2, PIKACHU_3, *OAK)
    assert r.feedback == ("Pressed A: advanced the text. The text was advanced for you (15 boxes), and now a "
                          "question is waiting.")
    assert p.o.dialog_text == choices(GENDER, ["BOY", "GIRL"])
    assert p.o.facts_text == INTRO_FACTS.format("(not chosen yet)", "a choice menu is open")

    r = p.act(Choose("GIRL"))
    assert r.feedback == ("Chose GIRL: a message appeared. The text was advanced for you (1 box), and now the "
                          "naming screen is open.")
    assert r.seen_text == ("Let's begin with your name.\nWhat is it?",)
    assert p.o.dialog_text == "YOUR NAME?\n" + KEYBOARD.format("(empty)", 0, "> ")
    assert p.o.facts_text == INTRO_FACTS.format("(not chosen yet)", "the naming screen is open")

    r = p.act(TypeName("Ada"))
    assert r.feedback == 'Typed "Ada": the naming screen closed with the name "Ada".'
    assert p.o.dialog_text == choices("Right…\nSo your name is Ada.", ["YES", "NO"])
    assert p.o.facts["mode_detail"] == "yes_no"

    r = p.act(Choose("YES"))
    assert r.seen_text == ("This is my grandson.", "He's been your rival since you both\nwere babies.")
    assert p.o.dialog_text == choices("…Erm, what was his name now?", NAMES)
    assert p.o.facts_text == INTRO_FACTS.format("Ada", "a choice menu is open")

    r = p.act(Choose("NEW NAME"))
    assert r.feedback == "Chose NEW NAME: the naming screen opened."
    assert p.o.dialog_text == "RIVAL's NAME?\n" + KEYBOARD.format("(empty)", 0, "> ")
    r = p.act(TypeName("Rex"))
    assert r.feedback == 'Typed "Rex": the naming screen closed with the name "Rex".'
    assert p.o.dialog_text == choices("…Er, was it Rex?", ["YES", "NO"])

    r = p.act(Choose("NO"))                   # Oak asks again, with the list
    assert r.feedback == "Chose NO: answered NO, then a choice menu appeared."
    assert p.o.dialog_text == choices("Your rival's name, what was it now?", NAMES)
    r = p.act(Choose("GARY"))
    assert r.feedback == "Chose GARY: a yes/no question appeared."
    assert p.o.dialog_text == choices("…Er, was it GARY?", ["YES", "NO"])

    assert p.a.milestones() == []
    r = p.act(Choose("YES"))
    assert r.seen_text == ("That's right! I remember now!\nHis name is GARY!", "Ada!",
                           "Your very own POKéMON legend is\nabout to unfold!",
                           "A world of dreams and adventures\nwith POKéMON awaits! Let's go!")
    assert r.feedback == ("Answered YES. The text was advanced for you (4 boxes); along the way entered Pallet Town - "
                          "your house 2F, and you can move again.")
    assert p.o.facts["mode_detail"] == "free" and p.o.location == "Pallet Town - your house 2F"
    assert p.o.facts_text.startswith("Name: Ada\nLocation: Pallet Town - your house 2F\nPosition: x=6, y=6, facing up\n"
                                     "Mode: free to move\nParty: none\nBadges: 0\nMoney: 3000\n")
    assert p.a.milestones() == [PASS]
    snap = p.a.executor.facts()[0].snapshot
    assert (snap.player_name, snap.gender, snap.rival_name) == ("Ada", "girl", "GARY")


@pytest.mark.rom
def test_a_boy_by_buttons_alone(bridge):
    p = Play(_adapter(bridge, menu_choice=False), "boy")
    p.act(Button.A)
    assert p.o.dialog_text == cursor_list(GENDER, ["BOY", "GIRL"], 0)
    r = p.act(Button.A)
    assert r.feedback == ("Pressed A: answered BOY. The text was advanced for you (1 box), and now the naming "
                          "screen is open.")
    r = p.act(Button.START, Button.A)       # no letter typed: the game keeps the preset it picked
    assert r.feedback == ("Pressed START, A: cursor is now on OK button, then chose OK: the naming screen closed "
                          "with no name typed, then a yes/no question appeared.")
    assert p.o.dialog_text == cursor_list("Right…\nSo your name is KENE.", ["YES", "NO"], 0)
    p.act(Button.A)
    assert p.o.dialog_text == cursor_list("…Erm, what was his name now?", NAMES, 0)
    assert p.o.facts_text == INTRO_FACTS.format("KENE", "a choice menu is open")
    r = p.act(Button.DOWN, Button.DOWN, Button.DOWN, Button.A)
    assert r.feedback == "Pressed DOWN x3, A: cursor is now on KAZ, then answered KAZ, then a yes/no question appeared."
    assert p.o.dialog_text == cursor_list("…Er, was it KAZ?", ["YES", "NO"], 0)
    r = p.act(Button.A)
    assert r.feedback == ("Pressed A: answered YES. The text was advanced for you (4 boxes); along the way entered "
                          "Pallet Town - your house 2F, and you can move again.")
    assert p.a.milestones() == [PASS]
    snap = p.a.executor.facts()[0].snapshot
    assert (snap.player_name, snap.gender, snap.rival_name) == ("KENE", "boy", "KAZ")


@pytest.mark.rom
def test_no_frame_of_the_intro_is_unknown(bridge):
    """Every frame from S0 to the bedroom, the game played by pressing what each idle screen asks for."""
    from harness.gen3.mode import read_mode
    from harness.gen3.profiles import profile_for
    bridge.load_state(S0)
    profile = profile_for(bridge)
    seen, frames, idle_run = set(), 0, 0
    while True:
        ms = read_mode(bridge, profile)
        seen.add(ms.detail)
        assert ms.detail != "unknown", (frames, ms.debug)
        if ms.mode == "overworld" and ms.detail == "free" and ms.idle:
            break
        idle_run = idle_run + 1 if ms.idle else 0
        if idle_run >= 2:
            buttons = [Button.START, Button.A] if ms.detail == "naming_screen" else [Button.A]
            for b in buttons:
                bridge.press(b)
                frames += 24
            idle_run = 0
            continue
        bridge.step()
        frames += 1
        assert frames < 20000
    assert seen == {"dialog", "cutscene", "multichoice", "naming_screen", "transition", "yes_no", "free"}


# --- the recorded moments -----------------------------------------------------------------------

def _moments() -> dict:
    return json.loads(MOMENTS.read_text(encoding="utf-8")) if MOMENTS.is_file() else {}


@pytest.mark.parametrize("name", sorted(_moments()))
def test_replay_intro_moment(name):
    """The reader on the memory it read at that screen, with and without the menu (menu_choice)."""
    from harness.gen3.mode import read_mode
    from tests.test_mode import PROFILE, ReplayBridge, summary
    moment = _moments()[name]
    reads = {int(k, 16): bytes.fromhex(v) for k, v in moment["reads"].items()}
    m = read_mode(ReplayBridge(reads), PROFILE, menu=True)
    assert list(summary(m)) == moment["expect"]
    assert m.detail != "unknown"
    menu = [c.label for c in m.menu.choices] if m.menu is not None else None
    assert menu == moment["menu"]


def test_the_moments_cover_every_kind_of_screen():
    seen = {tuple(m["expect"][:2]) for m in _moments().values()}
    assert {("other", "dialog"), ("other", "multichoice"), ("other", "yes_no"), ("other", "naming_screen"),
            ("overworld", "free")} <= seen


@pytest.mark.rom
@pytest.mark.skipif(not os.environ.get("UPDATE_WP740_FIXTURES"), reason="set UPDATE_WP740_FIXTURES=1 to regenerate")
def test_capture_intro_moments(bridge):
    from harness.gen3.mode import read_mode
    from tests.test_mode import PROFILE, RecordingBridge, summary
    moments = {}

    def record(name, b):
        rec = RecordingBridge(b)
        m = read_mode(rec, PROFILE, menu=True)
        moments[name] = {"expect": list(summary(m)), "menu": [c.label for c in m.menu.choices] if m.menu else None,
                         "reads": {"%08x" % k: v.hex() for k, v in sorted(rec.reads.items())}}

    test_a_girl_named_by_type_and_her_rival_from_the_list(bridge, record)
    MOMENTS.parent.mkdir(parents=True, exist_ok=True)
    MOMENTS.write_text(json.dumps(moments, indent=0, sort_keys=True) + "\n", encoding="utf-8")
