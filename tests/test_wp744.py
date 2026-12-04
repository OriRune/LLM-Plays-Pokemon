"""WP7.44: trainers named as the game names them in battle.

In the Haiku and Gemma games resumed in Pewter Gym after Brock was beaten (Dec 3, 2026), both models
looked for Brock while talking to him again and again: the prompt called him "young man (6,5)" and
never said he was a trainer, beaten, or who he was. His script starts with ``famechecker`` and battles
only second, so the WP7.9 test (a script that starts with ``trainerbattle``) missed him and every gym
leader. Now ``trainers.script_trainer`` walks a script's first commands, and a trainer battled or
beaten is called a trainer and carries the battle text's name ("LEADER BROCK"); before its battle it is
shown as anyone else, "not talked to yet" (the user's decision: the model is never told what it has not
yet discovered in the game).

Without the ROM: the script walk over fake bytes, the name, the labels and the feedback. With the ROM
(marked ``rom``): the run's own start save in Pewter Gym (``tests/fixtures/wp742/pewter_gym_turn454``,
the same file as ``runs/20261203-195752_*/trial_1/start/checkpoint.state``) resumed with fresh memory as
the run was, and a Route 3 save (``tests/fixtures/wp744/route3_turn644``: hosted Qwen3.8 Flash's game,
``runs/20261203-160900_*`` resumed from ``turn_000600`` with ``map_style="rays"``, ``menu_choice``, its
logged actions replayed with ``auto_advance_text`` and ``WalkAround(2.0, 4)``, saved after the observe of
turn 644, before its act) where the bug catcher at (12,6) has not been battled yet.
"""
from __future__ import annotations

import json
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import WalkAround
from harness.core.reply import action_from_json
from harness.gen3.adapter import Gen3Adapter
from harness.gen3.explore import Explorer, MapMemory, Person, Visit, _last_words
from harness.gen3.tilemap import MapNotes, PersonNote, Thing, _thing_text
from harness.gen3.trainers import script_trainer, trainer_name
from tests.test_wp739 import wp739_old_words

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "wp744"
PEWTER_GYM = ROOT / "tests" / "fixtures" / "wp742" / "pewter_gym_turn454.state"


# --- the script walk ----------------------------------------------------------------------------

class _Rom:
    """A bridge over a few bytes of fake ROM at fixed addresses."""

    def __init__(self, blocks: dict[int, bytes]):
        self.blocks = blocks

    def read_range(self, address: int, n: int) -> bytes:
        for start, data in self.blocks.items():
            if start <= address < start + len(data):
                return (data[address - start:] + bytes(n))[:n]
        return bytes(n)


def _cmd(op: int, fmt: str = "", *args) -> bytes:
    return bytes([op]) + struct.pack("<" + fmt, *args)


BATTLE_BROCK = _cmd(0x5C, "BHH", 9, 414, 0)        # trainerbattle_single ..., NO_MUSIC
FAMECHECKER = _cmd(0x16, "HH", 0x8004, 0) + _cmd(0x16, "HH", 0x8005, 0) + _cmd(0x25, "H", 0x99)


def test_a_battle_after_the_famechecker_preamble_is_found():
    a = 0x08100000
    assert script_trainer(_Rom({a: FAMECHECKER + BATTLE_BROCK}), a) == 414
    assert script_trainer(_Rom({a: BATTLE_BROCK}), a) == 414                   # WP7.9's case still holds


def test_the_walk_follows_a_call_and_steps_over_a_branch_it_does_not_take():
    a, b = 0x08100000, 0x08200000
    # lock, faceplayer, checkflag, goto_if, checktrainerflag, goto_if, call B (Miguel on Mt. Moon B2F)
    main = (_cmd(0x6A) + _cmd(0x5A) + _cmd(0x2B, "H", 0x2A0) + _cmd(0x06, "BI", 1, 0x08300000)
            + _cmd(0x60, "H", 170) + _cmd(0x06, "BI", 1, 0x08300000) + _cmd(0x04, "I", b) + _cmd(0x6C) + _cmd(0x02))
    sub = (_cmd(0xC7, "B", 0) + _cmd(0x67, "I", 0x08400000) + _cmd(0x66) + _cmd(0x33, "HB", 0x150, 0) + _cmd(0x6D)
           + _cmd(0x16, "HH", 0x800F, 3) + _cmd(0x5C, "BHH", 3, 170, 0))
    assert script_trainer(_Rom({a: main, b: sub}), a) == 170


def test_the_walk_stops_at_end_an_unknown_command_a_loop_or_a_return_with_no_call():
    a = 0x08100000
    assert script_trainer(_Rom({a: _cmd(0x6A) + _cmd(0x02) + BATTLE_BROCK}), a) is None      # end comes first
    assert script_trainer(_Rom({a: _cmd(0x39, "BBBHH", 0, 0, 0, 0, 0) + BATTLE_BROCK}), a) is None   # warp: unknown
    assert script_trainer(_Rom({a: _cmd(0x05, "I", a)}), a) is None                          # goto itself
    assert script_trainer(_Rom({a: _cmd(0x03)}), a) is None
    assert script_trainer(_Rom({a: _cmd(0x5A) * 30 + BATTLE_BROCK}), a) is None             # past MAX_COMMANDS
    assert script_trainer(_Rom({}), 0x02000000) is None                                      # not in the ROM


# --- the name ------------------------------------------------------------------------------------

def _encode(text: str, n: int) -> bytes:
    from harness.gen3.text import encode
    return (encode(text) + b"\xff" * n)[:n]


def _trainer_rom(klass: int, name: str, class_name: bytes) -> tuple[_Rom, SimpleNamespace]:
    trainers, classes = 0x08500000, 0x08600000
    row = bytes([0, klass, 0, 0]) + _encode(name, 12) + bytes(0x28 - 16)
    rom = _Rom({trainers + 7 * 0x28: row, classes + klass * 13: class_name})
    profile = SimpleNamespace(symbol={"gTrainers": trainers, "gTrainerClassNames": classes}.__getitem__)
    return rom, profile


def test_a_trainer_is_named_by_class_and_name_as_the_battle_text_writes_it():
    from harness.gen3 import trainers
    trainers._CLASS_CACHE.clear()
    rom, profile = _trainer_rom(0x56, "BROCK", _encode("LEADER", 13))
    assert trainer_name(rom, profile, 7) == "LEADER BROCK"
    trainers._CLASS_CACHE.clear()
    rom, profile = _trainer_rom(81, "", _encode("RIVAL", 13))       # TRAINER_CLASS_RIVAL_EARLY: the rival's name
    assert trainer_name(rom, profile, 7, "BLUE") == "RIVAL BLUE"
    trainers._CLASS_CACHE.clear()
    rom, profile = _trainer_rom(0, "ROD", bytes([0x53, 0x54]) + _encode(" TRAINER", 11))   # {PKMN} TRAINER
    assert trainer_name(rom, profile, 7) == "PKMN TRAINER ROD"
    assert trainer_name(rom, profile, 0) is None and trainer_name(rom, profile, 743) is None
    trainers._CLASS_CACHE.clear()


# --- the labels ----------------------------------------------------------------------------------

def test_a_trainers_state_and_name_in_the_people_list():
    brock = Person("young man", "person", 6, 5, talked=True, beaten=True, talks=4, quote="There are all kinds...",
                   trainer=True, name="LEADER BROCK")
    assert brock.label() == 'LEADER BROCK (young man) (6,5) trainer, already beaten, said "There are all kinds..."'
    girl = Person("girl", "person", 19, 9, trainer=True)
    assert girl.label() == "girl (19,9) not talked to yet"         # not battled yet: nothing says trainer
    assert girl.waiting
    lost = Person("youngster", "person", 17, 4, talked=True, trainer=True, name="YOUNGSTER BEN")
    assert lost.label() == "YOUNGSTER BEN (youngster) (17,4) trainer, not beaten yet"
    assert (brock.the, girl.the) == ("LEADER BROCK (young man)", "the girl")
    # a memory saved before WP7.44 (twelve items) loads with neither
    old = Person.from_json(["young man", "person", 6, 5, True, False, False, 1, 1, "x", "So, you're here.", None])
    assert (old.trainer, old.name, old.label()) == (False, None, 'young man (6,5) talked to, said "So, you\'re here."')
    assert Person.from_json(brock.to_json()) == brock


def test_the_on_screen_line_keeps_a_trainers_state_beside_its_quote():
    t = Thing(6, 5, "young man", "person", 1)
    note = PersonNote(None, "There are all kinds...", "trainer, already beaten", name="LEADER BROCK", trainer=True)
    assert _thing_text(t, "1", note, quote=True, again=False) == (
        '1 LEADER BROCK (young man) (6,5) trainer, already beaten, said "There are all kinds..."')
    plain = PersonNote(None, "Hi!", "talked to")
    assert _thing_text(Thing(7, 12, "man", "person", 3), "3", plain, quote=True, again=False) == '3 man (7,12) said "Hi!"'


def test_the_last_conversation_of_a_visit_names_the_trainer():
    v = Visit("6.2", 0, last=[1, "person", "young man", None, "There are all kinds...", "LEADER BROCK"])
    assert _last_words(v, 45) == '; the last, LEADER BROCK (young man), said "There are all kinds..."'
    v.last = v.last[:5]                                            # before WP7.44, or no name
    assert _last_words(v, 45) == '; the last, the young man, said "There are all kinds..."'


def test_the_feedback_names_who_a_dialog_was_with():
    ex = Explorer()
    m = ex.maps["6.2"] = MapMemory("6.2", "Pewter City - Gym", 13, 15)
    m.people[1] = Person("young man", "person", 6, 5, trainer=True, beaten=True, name="LEADER BROCK")
    m.people[3] = Person("man", "person", 7, 12)
    m.people[4] = Person("spiky-haired boy", "person", 2, 2, speaker="BLUE")
    talk = SimpleNamespace(explorer=ex)
    ex.talks_begun = [("6.2", 1)]
    fb = Gen3Adapter._talk_feedback(talk, "Moved 1 step down, then a dialog opened. The text was advanced for you.")
    assert fb == ("Moved 1 step down, then a dialog opened with LEADER BROCK (young man) at (6,5). The text was "
                  "advanced for you.")
    assert wp739_old_words(fb) == "Moved 1 step down, then a dialog opened. The text was advanced for you."
    assert Gen3Adapter._talk_feedback(talk, "A dialog opened.") == "A dialog opened with LEADER BROCK (young man) at (6,5)."
    ex.talks_begun = [("6.2", 4)]
    assert Gen3Adapter._talk_feedback(talk, "Pressed A: a dialog opened.") == \
        'Pressed A: a dialog opened with the spiky-haired boy "BLUE" at (2,2).'
    ex.talks_begun = [("6.2", 3)]                                   # nobody the memory has a name for
    assert Gen3Adapter._talk_feedback(talk, "Pressed A: a dialog opened.") == "Pressed A: a dialog opened."


# --- On the real game -----------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True, choice_types=False)


def _act(adapter, actions):
    return adapter.act([action_from_json(x, "actions") for x in actions], auto_advance_text=True,
                       walk_around=WalkAround(2.0, 4))


def _line(text: str, start: str) -> str:
    return next(ln for ln in text.splitlines() if ln.startswith(start))


@pytest.mark.rom
def test_rom_brock_is_named_a_trainer_and_beaten_t455(adapter):
    adapter.resume(PEWTER_GYM, keep_memory=False)          # the run resumed with fresh memory
    adapter.observe()
    r = _act(adapter, [{"button": "A", "count": 1}])
    # logged (T455): "Pressed A: a dialog opened. The text was advanced for you (4 boxes), and you can move again."
    assert r.feedback.startswith("Pressed A: a dialog opened with LEADER BROCK (young man) at (6,5). The text was "
                                 "advanced for you (4 boxes)")
    o = adapter.observe()
    # T469 logged: 'On screen: 1 young man (6,5) said "There are all kinds of TRAINERS in this huge...", 2 camper
    # (5,8) trainer, already beaten'
    assert _line(o.map_memory_text, "On screen: ") == (
        'On screen: 1 LEADER BROCK (young man) (6,5) trainer, already beaten, said "There are all kinds of TRAINERS '
        'in this huge...", 2 CAMPER LIAM (camper) (5,8) trainer, already beaten')
    assert "up: 1 LEADER BROCK (young man) 1 step away (6,5)" in o.map_memory_text      # the player is at (6,6)
    assert "up (6,5) 1 LEADER BROCK (young man)" in _line(o.map_memory_text, "Next to you: ")
    assert ('People seen here (where last seen), nearest first: LEADER BROCK (young man) (6,5) trainer, already '
            'beaten, said "There are all kinds of TRAINERS in this huge..."; CAMPER LIAM (camper) (5,8) trainer, '
            'already beaten') in o.explored_text
    assert "1 young man (6,5)" in _line(o.map_text, "On screen: ")       # the plain map is the screen only
    r = _act(adapter, [{"button": "UP", "count": 1}])
    assert r.blocked_note.startswith("LEADER BROCK (young man) is in the way at (6,5).")
    for _ in range(3):
        adapter.observe()
        r = _act(adapter, [{"button": "A", "count": 1}])
    assert "LEADER BROCK (young man) at (6,5) said the same as the last 3 times." in r.blocked_note


@pytest.mark.rom
def test_rom_brock_in_the_grid_style(rom_path):
    from harness.emu.bridge import MgbaBridge
    a = Gen3Adapter(MgbaBridge(rom_path), map_style="grid", menu_choice=True, choice_types=False)
    a.resume(PEWTER_GYM, keep_memory=False)
    a.observe()
    _act(a, [{"button": "A", "count": 1}])
    o = a.observe()
    assert _line(o.map_memory_text, "On screen: ").startswith(
        "On screen: 1 LEADER BROCK (young man) (6,5) trainer, already beaten, said")
    assert _line(o.map_memory_text, "Next to you: ") == ("Next to you: up (6,5) 1 LEADER BROCK (young man), down (6,7) "
                                                         "open, left (5,6) open, right (7,6) open")


BATTLE_T645_649 = [[{"choose": "FIGHT"}, {"choose": "TACKLE"}]] * 5


@pytest.mark.rom
def test_rom_a_route_3_bug_catcher_is_only_a_trainer_until_battled_then_named_t644(adapter):
    adapter.resume(FIX / "route3_turn644.state")
    o = adapter.observe()
    # logged the same: nothing says trainer before a battle (the user's rule)
    assert _line(o.map_memory_text, "On screen: ") == ("On screen: 1 youngster (17,4) not talked to yet, 2 bug catcher "
                                                       "(12,6) not talked to yet, 3 girl (19,9) not talked to yet")
    assert "trainer" not in o.explored_text and "COLTON" not in o.map_memory_text
    assert o.untried_text.startswith("The bug catcher at (12,6), the girl at (19,9) and 1 more have not been talked to.")
    r = _act(adapter, [{"walk_to": [12, 6]}, {"button": "A", "count": 1}])
    assert ("then a trainer saw you and walked over to you, then a dialog opened with BUG CATCHER COLTON (bug "
            "catcher) at (14,6).") in r.feedback
    # the name is the one the game printed when the battle started
    assert any("BUG CATCHER COLTON" in t and "battle" in t for t in r.seen_text), r.seen_text
    for actions in BATTLE_T645_649:
        adapter.observe()
        r = _act(adapter, actions)
    assert "the battle ended: you won" in r.feedback
    o = adapter.observe()
    assert ('2 BUG CATCHER COLTON (bug catcher) (14,6) trainer, already beaten, said "Hey! I saw you in VIRIDIAN '
            'FOREST!"') in _line(o.map_memory_text, "On screen: ")
    assert "3 girl (19,9) not talked to yet" in _line(o.map_memory_text, "On screen: ")      # still not battled
    saved = adapter.explorer.to_json()
    again = Explorer()
    again.merge_json(json.loads(json.dumps(saved)))
    assert again.names("3.21") == adapter.explorer.names("3.21") == {8: "BUG CATCHER COLTON"}


@pytest.mark.rom
def test_rom_the_objects_up_to_cerulean_that_the_script_walk_makes_trainers(rom_path):
    """Every object of every map whose trainer differs from WP7.9's first-command test (checked against
    pret's sources over all 425 maps when this package was written: the walk agrees with pret's main path
    on every object)."""
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.profiles import profile_for
    bridge = MgbaBridge(rom_path)
    bridge.step(30)
    profile = profile_for(bridge)
    groups = profile.symbol("gMapGroups")
    changed = {}
    for g, n in sorted(profile.maps):
        header = bridge.read32(bridge.read32(groups + 4 * g) + 4 * n)
        events = bridge.read32(header + 4)
        objects = bridge.read32(events + 4)
        for i in range(bridge.read8(events)):
            script = bridge.read32(objects + i * 0x18 + 0x10)
            if not script:
                continue
            head = bridge.read_range(script, 4)
            old = struct.unpack_from("<H", head, 2)[0] if head[0] == 0x5C else None
            new = script_trainer(bridge, script)
            if new != old:
                changed[(g, n, i + 1)] = trainer_name(bridge, profile, new, "BLUE")
    early = {k: v for k, v in changed.items() if k[:2] in {(1, 3), (3, 3), (3, 43), (5, 1), (6, 2), (7, 5)}}
    assert early == {(1, 3, 3): "SUPER NERD MIGUEL", (3, 3, 2): "TEAM ROCKET GRUNT", (3, 43, 1): "TEAM ROCKET GRUNT",
                     (5, 1, 8): "LEADER GIOVANNI", (6, 2, 1): "LEADER BROCK", (7, 5, 3): "LEADER MISTY"}
    assert sorted(changed.values()) == sorted(list(early.values()) + [
        "BOSS GIOVANNI", "LEADER BLAINE", "LEADER ERIKA", "LEADER KOGA", "LEADER LT. SURGE", "LEADER SABRINA"])
