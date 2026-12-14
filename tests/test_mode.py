"""Game mode, idle detection and on-screen text (WP2.4, harness/gen3/mode.py).

Three layers:

- Pure tests: the message-box model (page breaks and scrolls) and the symbol generator's
  alias-by-address extension.
- Replay tests (no ROM needed): ``tests/fixtures/mode/moments.json`` holds, for each of the
  19 states in ``states/firered`` and for moments reached by scripting from them, every
  memory range ``read_mode`` read there, captured from the emulator. ``read_mode`` must give
  the same answer from the recording. See ``tests/fixtures/mode/README.md``.
- ``rom`` tests: every state asserted in the emulator, and traced sequences (walking, the
  stairs and door warps, a sign, the Oak escort cutscene, start/party/bag/option/save menus
  and the trainer card, the party submenu and summary screen, reordering moves in battle, a
  wild battle, the rival battle with its level-up box, both answers of a yes/no prompt; and
  from WP2.4b the Mart (buying and selling), the Pokémon Center's choice box, the bag
  (moving, tossing, pockets, submenus), the Pokédex, the starter's nickname on the naming
  screen, a catch with the summary and bag in battle, the Pokédex page and the nickname, a
  faint with the next-Pokémon question, the forced switch and a white out, and learning a
  fifth move). The last three start from states in ``tests/fixtures/mode/`` made by
  ``build_mode_states.py``. On every frame of every trace the reader's output must be consistent
  (never idle while text prints, waiting_for set exactly when idle, a known detail, no
  ``unknown``), and at the first frame of every idle stretch a one-frame press of a suitable
  button must change the outcome (otherwise the game was not really waiting).

Regenerate the recordings with ``UPDATE_MODE_FIXTURES=1 .venv/bin/python -m pytest
tests/test_mode.py -k capture`` after a deliberate change, and review the diff.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

import pytest

from harness.core.interfaces import Button
from harness.gen3 import text as gtext
from harness.gen3.actions import cursor_label
from harness.gen3.mode import DETAILS, DEX_LIST_KEYS, NAMING_LABELS, PARTY_MENU_KEYS, read_mode, visible_box_text
from harness.gen3.profiles import FIRERED_US_V10 as PROFILE

ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "mode"
MOMENTS = FIXTURES / "moments.json"

A, B, START = Button.A, Button.B, Button.START
UP, DOWN, LEFT, RIGHT = Button.UP, Button.DOWN, Button.LEFT, Button.RIGHT

# Expected output for every state in states/firered:
# (mode, detail, idle, waiting_for, text, text_printing). Checked against each screenshot.
# The action and move menus are two rows of two on screen, and the text keeps that layout.
CHOOSE_ACTION = "What will CHARMANDER do?\n> FIGHT      BAG\n  POKéMON    RUN\nFIGHT opens the move list with the cursor on SCRATCH"
STATE_EXPECT = {
    # WP7.40: the new-game intro's first page (the CONTROLS guide), a page of text waiting for A
    "s0_new_game": ("other", "dialog", True, "advance_text",
                    "CONTROLS    [A]NEXT\nThe various buttons will be explained in\nthe order of their importance.", False),
    "s1_bedroom": ("overworld", "free", True, "movement", None, False),
    "s2_pallet_outdoors": ("overworld", "free", True, "movement", None, False),
    "s3_lab_starter_chosen": ("overworld", "free", True, "movement", None, False),
    "s4_lab_after_rival": ("overworld", "free", True, "movement", None, False),
    "s5_viridian_pokedex": ("overworld", "free", True, "movement", None, False),
    "fx_route1_overworld": ("overworld", "free", True, "movement", None, False),
    "fx_mid_step": ("overworld", "walking", False, None, None, False),
    "fx_door_transition": ("other", "transition", False, None, None, False),
    "fx_cutscene_escort": ("other", "cutscene", False, None, None, False),
    # The screenshot shows 'PALLET TOWN' only: the picture is a frame behind RAM, and the
    # printer has already drawn the 'S' into the window buffer.
    "fx_dialog_printing": ("other", "dialog", False, None, "PALLET TOWN\nS", True),
    "fx_dialog_open": ("other", "dialog", True, "advance_text",
                       "PALLET TOWN\nShades of your journey await!", False),
    "fx_yes_no": ("other", "yes_no", True, "menu",
                  "So, RED, you're claiming the\nFIRE POKéMON CHARMANDER?\n> YES\n  NO", False),
    "fx_start_menu": ("other", "start_menu", True, "menu",
                      "  POKéMON\n  BAG\n  RED\n> SAVE\n  OPTION\n  EXIT", False),
    "fx_party_menu": ("other", "party_menu", True, "menu",
                      "> CHARMANDER Lv7 HP 9/24\n                            CANCEL", False),
    "fx_bag_menu": ("other", "bag", True, "menu", "Bag pocket: ITEMS >\nLEFT and RIGHT change the pocket.\n> CANCEL\nCANCEL: CLOSE BAG", False),
    "fx_rival_battle_menu": ("battle", "battle_action_menu", True, "menu", CHOOSE_ACTION, False),
    "fx_wild_battle_menu": ("battle", "battle_action_menu", True, "menu", CHOOSE_ACTION, False),
    "fx_battle_move_menu": ("battle", "battle_move_menu", True, "menu",
                            "> SCRATCH    GROWL\n  -          -\nPP 35/35\nTYPE/NORMAL", False),
    "fx_wild_battle_message": ("battle", "battle_message", True, "advance_text", "Wild RATTATA appeared!", False),
}


def summary(m):
    return (m.mode, m.detail, m.idle, m.waiting_for, m.text, m.text_printing)


# ---------------------------------------------------------------------------
# Pure: the message box model
# ---------------------------------------------------------------------------

def enc(s: str) -> bytes:
    """Encode test text; '|' is a scroll (0xFA) and '#' a page break (0xFB)."""
    out = bytearray()
    for part in s.replace("|", "\x00|\x00").replace("#", "\x00#\x00").split("\x00"):
        if part == "|":
            out.append(gtext.CHAR_SCROLL)
        elif part == "#":
            out.append(gtext.CHAR_PAGE)
        elif part:
            out += gtext.encode(part, terminate=False)
    return bytes(out)


@pytest.mark.parametrize("consumed, waiting, shown", [
    ("PALLET TOWN\nS", False, "PALLET TOWN\nS"),
    ("Line one\nLine two|Line three", False, "Line two\nLine three"),
    ("Line one\nLine two|Line three|Line four", False, "Line three\nLine four"),
    # waiting at the scroll prompt: the scroll has not happened yet
    ("Line one\nLine two|", True, "Line one\nLine two"),
    # waiting at a page break: the old page is still shown
    ("Page one\nmore#", True, "Page one\nmore"),
    # after the page break was acknowledged: the box was cleared
    ("Page one\nmore#Pa", False, "Pa"),
    ("Page one#Page two\nfoo|bar", False, "foo\nbar"),
])
def test_visible_box_text(consumed, waiting, shown):
    assert visible_box_text(enc(consumed), waiting=waiting) == shown


def test_grid_layout():
    from harness.gen3.mode import grid
    assert grid([["FIGHT", "BAG"], ["POKéMON", "RUN"]], (0, 1)) == "  FIGHT    > BAG\n  POKéMON    RUN"
    assert grid([["FIGHT", "BAG"], ["POKéMON", "RUN"]], (1, 0)) == "  FIGHT      BAG\n> POKéMON    RUN"
    # an empty place keeps the columns aligned; every line starts with "> " or two spaces
    assert grid([["CHARMANDER Lv5", None], [None, "CANCEL"]], (1, 1)) == "  CHARMANDER Lv5\n                  > CANCEL"
    assert grid([["A"]], None) == "  A"


def test_visible_box_text_skips_control_code_arguments():
    # FC 01 <colour>: the argument 0xFB must not count as a page break.
    data = bytes([0xFC, 0x01, 0xFB]) + gtext.encode("Hi", terminate=False)
    assert visible_box_text(data) == "Hi"


# ---------------------------------------------------------------------------
# Pure: tools/gen_symbols.py alias-by-address
# ---------------------------------------------------------------------------

def _gen_symbols():
    spec = importlib.util.spec_from_file_location("gen_symbols", ROOT / "tools" / "gen_symbols.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SYM_TABLE = {
    "gMain": [(0x030030F0, 0x43C, "g")],
    "HandleInputChooseAction": [(0x0802E438, 0x206, "l"), (0x080E763C, 0x206, "l")],
}


def test_gen_symbols_ambiguous_name_without_address_fails():
    gen = _gen_symbols()
    entries, problems = gen.resolve([("HandleInputChooseAction", "HandleInputChooseAction", None)], SYM_TABLE)
    assert entries == [] and "ambiguous" in problems[0] and "0x0802E438" in problems[0]


def test_gen_symbols_alias_by_address():
    gen = _gen_symbols()
    requests = [("gMain", "gMain", None),
                ("HandleInputChooseAction_Oak", "HandleInputChooseAction", 0x080E763C)]
    entries, problems = gen.resolve(requests, SYM_TABLE)
    assert problems == []
    assert entries == [("gMain", 0x030030F0, 0x43C, "g", None),
                       ("HandleInputChooseAction_Oak", 0x080E763C, 0x206, "l", "HandleInputChooseAction")]
    text = gen.render(entries, "x.sym", "0" * 40, "1" * 40, None, "BPRE", 0, "2" * 40, "label")
    assert '"HandleInputChooseAction_Oak":' in text and "# l HandleInputChooseAction" in text


@pytest.mark.parametrize("request_, words", [
    (("Alias", "HandleInputChooseAction", 0x08000000), "no entry at 0x08000000"),
    (("gMain", "HandleInputChooseAction", 0x0802E438), "alias is itself a name"),
    (("X", "gNope", 0x08000000), "missing"),
])
def test_gen_symbols_bad_alias_fails(request_, words):
    gen = _gen_symbols()
    entries, problems = gen.resolve([request_], SYM_TABLE)
    assert entries == [] and words in " ".join(problems)


def test_gen_symbols_reads_alias_lines(tmp_path):
    gen = _gen_symbols()
    names = tmp_path / "names.txt"
    names.write_text("gMain  # comment\nOak = HandleInputChooseAction@0x080E763C  # alias\n")
    assert gen.read_names(str(names)) == [("gMain", "gMain", None), ("Oak", "HandleInputChooseAction", 0x080E763C)]
    names.write_text("Oak = HandleInputChooseAction@nope\n")
    with pytest.raises(ValueError):
        gen.read_names(str(names))


def test_generated_symbol_table_is_up_to_date():
    sym = ROOT / "vendor" / "pret" / "pokefirered-symbols" / "pokefirered.sym"
    if not sym.is_file():
        pytest.skip("pret symbol file not present")
    gen = _gen_symbols()
    from harness.gen3.profiles import firered_us_v10_symbols as module
    entries, problems = gen.resolve(gen.read_names(str(ROOT / "tools" / "symbols_firered.txt")), gen.parse_sym(str(sym)))
    assert problems == []
    text = gen.render(entries, sym.name, gen.sha1_of(str(sym)), module.PRET_COMMIT, module.PRET_SOURCE_COMMIT,
                      module.GAME_CODE, module.REVISION, module.ROM_SHA1, "Pokemon FireRed (US) v1.0")
    path = ROOT / "harness" / "gen3" / "profiles" / "firered_us_v10_symbols.py"
    assert path.read_text(encoding="utf-8") == text, "re-run tools/gen_symbols.py (command in its docstring)"


# ---------------------------------------------------------------------------
# Replay bridge: read_mode from recorded memory
# ---------------------------------------------------------------------------

class RecordingBridge:
    """Wraps a bridge and records every range read_mode reads."""

    def __init__(self, bridge):
        self.bridge = bridge
        self.reads: dict[int, bytes] = {}

    def read_range(self, address, length):
        data = self.bridge.read_range(address, length)
        if length and len(self.reads.get(address, b"")) < length:
            self.reads[address] = data
        return data

    def read8(self, address):
        return self.read_range(address, 1)[0]

    def read16(self, address):
        return int.from_bytes(self.read_range(address, 2), "little")

    def read32(self, address):
        return int.from_bytes(self.read_range(address, 4), "little")


class ReplayBridge:
    """Serves reads from a recording; a read outside it is an error, not a zero."""

    def __init__(self, reads: dict[int, bytes]):
        self.reads = reads

    def read_range(self, address, length):
        if length == 0:
            return b""
        for start, data in self.reads.items():
            if start <= address and address + length <= start + len(data):
                return data[address - start:address - start + length]
        raise AssertionError(f"read of {length} bytes at {address:#010x} is not in the recording")

    def read8(self, address):
        return self.read_range(address, 1)[0]

    def read16(self, address):
        return int.from_bytes(self.read_range(address, 2), "little")

    def read32(self, address):
        return int.from_bytes(self.read_range(address, 4), "little")


def _load_moments():
    if not MOMENTS.is_file():
        pytest.skip("no recorded moments; run the capture test")
    return json.loads(MOMENTS.read_text(encoding="utf-8"))


def _moment_names():
    if not MOMENTS.is_file():
        return []
    return sorted(json.loads(MOMENTS.read_text(encoding="utf-8")))


@pytest.mark.parametrize("name", _moment_names())
def test_replay_moment(name):
    moment = _load_moments()[name]
    reads = {int(k, 16): bytes.fromhex(v) for k, v in moment["reads"].items()}
    m = read_mode(ReplayBridge(reads), PROFILE)
    assert list(summary(m)) == moment["expect"]
    if name in STATE_EXPECT:
        assert summary(m) == STATE_EXPECT[name]


def test_replay_covers_every_state():
    assert set(STATE_EXPECT) <= set(_load_moments())


# ---------------------------------------------------------------------------
# ROM: states and traced sequences
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


@pytest.mark.rom
def test_state_list_matches_the_readme():
    assert {p.stem for p in STATES.glob("*.state")} == set(STATE_EXPECT)


@pytest.mark.rom
@pytest.mark.parametrize("state", sorted(STATE_EXPECT))
def test_state(bridge, state):
    bridge.load_state(STATES / f"{state}.state")
    m = read_mode(bridge, PROFILE)
    assert summary(m) == STATE_EXPECT[state], m.debug
    assert bridge.frame_count() == 0, "read_mode must not step the emulator"


@pytest.mark.rom
def test_read_mode_never_steps_or_changes_memory(bridge):
    bridge.load_state(STATES / "fx_dialog_printing.state")
    before = bridge.state_bytes()
    for _ in range(3):
        read_mode(bridge, PROFILE)
    assert bridge.frame_count() == 0 and bridge.state_bytes() == before


_FACING_PROBE = {1: LEFT, 2: LEFT, 3: UP, 4: UP}   # DIR_SOUTH/NORTH/WEST/EAST -> a different direction


def _fingerprint(m):
    debug = dict(m.debug)
    return (m.mode, m.detail, m.idle, m.text, repr(debug))


def _probe_buttons(m):
    if m.waiting_for == "movement":
        return [_FACING_PROBE.get(m.debug["player"][2], UP)]
    if m.waiting_for == "advance_text":
        return [A]
    if m.text and "> " in m.text:
        return [DOWN, UP, RIGHT, LEFT, B]
    return [B]


def press_takes_effect(bridge, m, hold=1, after=40) -> bool:
    """From an idle frame: does a ``hold``-frame press of a suitable button change what
    read_mode reports ``after`` frames later, compared with no press? Restores the state."""
    snap = bridge.state_bytes()
    bridge.step(after)
    base = _fingerprint(read_mode(bridge, PROFILE))
    try:
        for button in _probe_buttons(m):
            bridge.load_state_bytes(snap)
            bridge.set_keys([button])
            bridge.step(hold)
            bridge.set_keys([])
            bridge.step(after - hold)
            if _fingerprint(read_mode(bridge, PROFILE)) != base:
                return True
        return False
    finally:
        bridge.load_state_bytes(snap)


class Trace:
    """Drives the game like the harness will (press, then wait for idle) and records
    read_mode on every frame. Optionally probes the first frame of every idle stretch."""

    def __init__(self, bridge, state, probe=True, record=None):
        self.b = bridge
        bridge.load_state((FIXTURES if state.startswith("mode_") else STATES) / f"{state}.state")
        self.rows = [((), read_mode(bridge, PROFILE))]
        self.stops = []          # (detail, waiting_for, text) where the driver pressed
        self.probe = probe
        self.ignored = []        # idle frames where a press did nothing
        self.record = record     # callback(label, bridge) for capturing moments
        self._idle_run = 0

    @property
    def now(self):
        return self.rows[-1][1]

    def step(self, n=1, keys=()):
        for _ in range(n):
            m = self.now
            fresh_idle = m.idle and (len(self.rows) < 2 or not self.rows[-2][1].idle)
            if self.probe and fresh_idle and not keys and not self.rows[-1][0]:
                if not press_takes_effect(self.b, m):
                    self.ignored.append((len(self.rows) - 1, m.detail, m.debug["why"]))
            self.b.set_keys(list(keys))
            self.b.step(1)
            self.rows.append((tuple(keys), read_mode(self.b, PROFILE)))
            if self.record is not None:
                self.record(self.b, self.now)
        self.b.set_keys([])

    def press(self, button):
        self.step(12, [button])
        self.step(12)

    def settle(self, cap=1800, k=2):
        run = 0
        for _ in range(cap):
            run = run + 1 if self.now.idle else 0
            if run >= k:
                return self.now
            self.step()
        raise AssertionError(f"not idle within {cap} frames: {summary(self.now)} {self.now.debug}")

    def act(self, *buttons):
        for button in buttons:
            m = self.settle()
            self.stops.append((m.detail, m.waiting_for, m.text))
            self.press(button)

    def walk(self, path):
        d = {"U": UP, "D": DOWN, "L": LEFT, "R": RIGHT}
        for leg in path.split():
            self.act(*[d[leg[0]]] * int(leg[1:] or 1))

    def a_until(self, done, cap=200):
        for _ in range(cap):
            m = self.settle()
            if done(m):
                return
            self.act(B if m.detail == "yes_no" else A)
        raise AssertionError("condition never reached")

    def segments(self):
        """Consecutive frames with the same (mode, detail, idle), as a list."""
        out = []
        for _, m in self.rows:
            key = (m.mode, m.detail, m.idle)
            if not out or out[-1] != key:
                out.append(key)
        return out

    def check_invariants(self):
        for i, (keys, m) in enumerate(self.rows):
            where = f"frame {i}: {summary(m)} {m.debug.get('why')}"
            assert m.mode in ("battle", "overworld", "other"), where
            assert m.detail in DETAILS and m.detail != "unknown", where
            assert (m.waiting_for is not None) == m.idle, where
            if m.idle:
                printing = [p for p in m.debug["printers"].values() if p["state"] not in (1, 2, 3)]
                assert not printing and not m.text_printing, "idle while text prints: " + where
                assert not m.debug["lag"], where
            if m.mode == "overworld":
                assert m.detail in ("free", "walking"), where
            if m.text_printing:
                assert not m.idle, where
        assert not self.ignored, f"idle but a press was ignored at {self.ignored}"


# --- the scenarios ------------------------------------------------------------------------

def scenario_bedroom_stairs(t):
    t.walk("R4 U4 L1")       # the stairs at (10,2) warp when walked into from the side
    t.settle()


def scenario_sign_and_oak(t):
    t.walk("R3 D2")          # the Pallet Town sign opens when walked into
    t.act(A)
    t.walk("U2 R1 U6 R2 U1")  # (12,1) is Oak's trigger
    t.a_until(lambda m: m.detail == "free")


def scenario_menus(t):
    t.act(START, UP, UP, UP, A)      # start menu (cursor on SAVE) -> POKEMON -> party menu
    t.act(DOWN, UP, B)               # party cursor to CANCEL and back; out to the start menu
    t.act(DOWN, A, B)                # BAG, and back
    t.act(DOWN, DOWN, DOWN, A)       # OPTION
    t.act(DOWN, B)                   # cursor down, leave
    t.act(UP, A, B)                  # SAVE, answer NO
    t.act(A, A)                      # SAVE, answer YES: the game saves
    t.act(START, UP, A, A, B, B)     # RED: trainer card, flip it, flip back, close
    t.act(START, B)
    t.settle()


def scenario_wild_battle(t):
    t.walk("U2")
    for _ in range(40):
        y = t.now.debug["player"][1]
        t.act(UP if y == 37 else DOWN)
        m = t.settle()
        if m.mode == "battle":
            break
    assert t.now.mode == "battle"
    t.a_until(lambda m: m.mode == "overworld")


def scenario_rival_battle(t):
    t.a_until(lambda m: m.mode == "overworld")


def scenario_yes(t):
    t.act(A)
    t.a_until(lambda m: m.mode == "overworld")


def scenario_no(t):
    t.act(DOWN, A)
    t.settle()


def scenario_leave_lab(t):
    t.walk("D4 L1 D1")
    t.settle()


def scenario_enter_house(t):
    t.walk("U1")
    t.settle()


def scenario_party_summary(t):
    t.act(A)                         # Charmander: the SUMMARY/SWITCH/ITEM/CANCEL box
    t.act(DOWN, UP, A)               # SUMMARY
    t.act(RIGHT, RIGHT, A, B, LEFT, LEFT, DOWN, B)   # info, skills, moves, move details, back, out
    t.act(B)
    t.settle()


def scenario_move_switch(t):
    t.act(Button.SELECT, RIGHT, Button.SELECT)       # pick SCRATCH up, move to GROWL, swap
    t.act(B, B)                                      # back to the action menu
    t.settle()


def _start_menu_to(t, label):
    t.act(START)
    for _ in range(9):
        if t.settle().text and "> " + label in t.settle().text:
            return
        t.act(DOWN)
    raise AssertionError(f"no {label} in the start menu")


def scenario_mart(t):
    t.walk("R10 U8 U1 U4 L1")          # to the Viridian Mart clerk (the counter blocks the step)
    t.act(A)                           # "Hi, there! May I help you?" BUY / SELL / SEE YA!
    t.act(A, DOWN, A, UP, A)           # BUY, POTION, quantity 2, "That will be ¥600. Okay?"
    t.act(A, A, B)                     # YES, "Here you are!", back to BUY / SELL / SEE YA!
    t.act(DOWN, A, A, UP, A)           # SELL, POTION, quantity 2, "I can pay ¥300."
    t.act(A, A, B, B)                  # YES, "Turned over ...", out of the bag, SEE YA!
    t.a_until(lambda m: m.detail == "free")


def scenario_pokemon_center(t):
    t.walk("U2 U4")
    t.act(A)
    t.a_until(lambda m: m.detail == "multichoice")
    t.act(DOWN, UP)                    # NO and back to YES (HEAL)
    t.a_until(lambda m: m.detail == "free")


def scenario_field_bag(t):
    _start_menu_to(t, "BAG")
    t.act(A, Button.SELECT, DOWN, B)   # the bag; SELECT picks POTION up to move it, B puts it back
    t.act(A, DOWN, DOWN, A)            # the item submenu, TOSS: "Throw away 1 of this item?"
    t.act(B, A, DOWN, DOWN, A, A, A)   # NO; TOSS again, YES: "Threw away 1 POTION." and back
    t.act(RIGHT, RIGHT, A, B)          # KEY ITEMS, POKé BALLS; the POKé BALL submenu and out
    t.act(B, B)
    t.settle()


def scenario_starter_nickname(t):
    t.act(A)                           # YES to Charmander
    t.a_until(lambda m: m.detail == "yes_no")
    t.act(A, LEFT, DOWN, A)            # YES to a nickname: the naming screen; LEFT wraps to the buttons, BACK
    t.act(RIGHT, A, START, A)          # a letter, START moves to OK, OK
    t.a_until(lambda m: m.detail == "free")


def scenario_pokedex(t):
    _start_menu_to(t, "POKéDEX")
    t.act(A, DOWN, A, A, A, B, B, B)   # the top menu, Grassland: PIDGEY's entry and area map, back out
    t.act(UP, A, DOWN, DOWN, DOWN, A, DOWN, B, B)   # NUMERICAL MODE: CHARMANDER's page, the next one, out
    t.act(B, B, B)
    t.settle()


def _battle_driver(t, choose, cap=80):
    """Press what ``choose(m)`` returns at each settle point until the overworld is back."""
    for _ in range(cap):
        m = t.settle()
        if m.mode == "overworld":
            return
        t.act(choose(m))
    raise AssertionError("the battle did not end")


def scenario_catch_and_name(t):
    t.act(DOWN, A, A, A, RIGHT, B, B, B)   # POKéMON, CHARMANDER, SUMMARY (in battle), SKILLS, back out
    t.act(UP, RIGHT, A, RIGHT, RIGHT, A, DOWN, UP, B, B)   # BAG, POKé BALLS, the submenu, and back out
    t.act(LEFT, A, A)                      # SCRATCH once, so that a ball is likely to hold

    def choose(m):
        if m.detail == "battle_action_menu":
            return A if "> BAG" in m.text else RIGHT
        if m.detail == "battle_bag" and "POKé BALLS" not in m.text:
            return RIGHT
        if m.detail == "naming_screen":    # RIGHT to B, type it, START (cursor to OK) and A
            if "> OK" in m.text:
                return A
            if "(empty)" in m.text:
                return RIGHT if cursor_label(m.text) == "A" else A
            return START
        return A                           # USE the ball; text; the Pokédex page; YES to a nickname
    _battle_driver(t, choose)


def scenario_faint_and_whiteout(t):
    def choose(m):
        if m.detail == "battle_move_menu" and "> GROWL" not in m.text and "> TACKLE" not in m.text:
            return RIGHT                   # GROWL: no damage, so the foe gets its turns
        if m.detail == "battle_party_menu" and "> CHARMANDER" in m.text:
            return DOWN                    # the forced switch: PIDGEY
        return A
    _battle_driver(t, choose)              # Charmander faints, "Use next POKéMON?", Pidgey faints, white out
    t.a_until(lambda m: m.detail == "free")


def scenario_learn_move(t):
    def choose(m):
        if m.detail == "forget_move" and "> GROWL" not in m.text:
            return DOWN
        return A
    _battle_driver(t, choose)              # level 13, the stats box, METAL CLAW: forget GROWL


SCENARIOS = {
    "bedroom_stairs": ("s1_bedroom", scenario_bedroom_stairs),
    "sign_and_oak": ("s2_pallet_outdoors", scenario_sign_and_oak),
    "menus": ("fx_route1_overworld", scenario_menus),
    "wild_battle": ("fx_route1_overworld", scenario_wild_battle),
    "rival_battle": ("fx_rival_battle_menu", scenario_rival_battle),
    "yes_no_yes": ("fx_yes_no", scenario_yes),
    "yes_no_no": ("fx_yes_no", scenario_no),
    "leave_lab": ("s4_lab_after_rival", scenario_leave_lab),
    "enter_house": ("s2_pallet_outdoors", scenario_enter_house),
    "party_summary": ("fx_party_menu", scenario_party_summary),
    "move_switch": ("fx_battle_move_menu", scenario_move_switch),
    "mart": ("s5_viridian_pokedex", scenario_mart),
    "pokemon_center": ("s5_viridian_pokedex", scenario_pokemon_center),
    "field_bag": ("s5_viridian_pokedex", scenario_field_bag),
    "pokedex": ("s5_viridian_pokedex", scenario_pokedex),
    "starter_nickname": ("fx_yes_no", scenario_starter_nickname),
    "catch_and_name": ("mode_wild_pidgey", scenario_catch_and_name),
    "faint_and_whiteout": ("mode_low_hp_battle", scenario_faint_and_whiteout),
    "learn_move": ("mode_learn_move_battle", scenario_learn_move),
}

SEQUENCES = FIXTURES / "sequences.json"


def _run(bridge, name, probe=True, record=None):
    state, script = SCENARIOS[name]
    t = Trace(bridge, state, probe=probe, record=record)
    script(t)
    return t


@pytest.mark.rom
@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_sequence(bridge, name):
    t = _run(bridge, name)
    t.check_invariants()
    expected = json.loads(SEQUENCES.read_text(encoding="utf-8"))[name]
    assert [list(s) for s in t.segments()] == expected["segments"]
    assert [list(s) for s in t.stops] == expected["stops"]


# Hand-checked facts about the sequences (each looked at in the frames; see the WP2.4 report).

@pytest.mark.rom
def test_sign_sequence_facts(bridge):
    t = _run(bridge, "sign_and_oak", probe=False)
    stops = t.stops
    assert ("dialog", "advance_text", "PALLET TOWN\nShades of your journey await!") in stops
    texts = [s[2] for s in stops if s[0] == "dialog"]
    assert "OAK: It's unsafe!\nWild POKéMON live in tall grass!" in texts
    assert "I know!\nHere, come with me!" in texts
    assert "BLUE: Gramps!\nI'm fed up with waiting!" in texts
    # printing frames come before the idle box and hold a prefix of its text
    sign = [m for _, m in t.rows if m.text and m.text.startswith("PALLET TOWN")]
    printing = [m for m in sign if m.text_printing]
    assert printing and all(not m.idle for m in printing)
    assert all("PALLET TOWN\nShades of your journey await!".startswith(m.text) for m in printing)
    # the escort is a cutscene, and no frame of it is idle
    assert ("other", "cutscene", False) in t.segments()


@pytest.mark.rom
def test_battle_sequence_facts(bridge):
    t = _run(bridge, "wild_battle", probe=False)
    segs = t.segments()
    i = segs.index(("battle", "battle_transition", False))
    assert segs[i - 1] == ("overworld", "walking", False)        # the grass step, then the transition
    assert segs[-1] == ("overworld", "free", True)
    assert segs[-2] == ("battle", "battle_transition", False)    # the fade back into the field
    stops = [s for s in t.stops if s[0].startswith("battle")]
    details = [s[0] for s in stops]
    assert stops[0] == ("battle_message", "advance_text", "Wild RATTATA appeared!")
    assert ("battle_action_menu", "menu", CHOOSE_ACTION) in stops
    assert ("battle_move_menu", "menu", "> SCRATCH    GROWL\n  -          -\nPP 35/35\nTYPE/NORMAL") in stops
    texts = [s[2] for s in stops]
    assert "Wild RATTATA\nfainted!" in texts
    assert any(x and "EXP. Points!" in x for x in texts)


@pytest.mark.rom
def test_rival_battle_level_up_box(bridge):
    t = _run(bridge, "rival_battle", probe=False)
    details = [s[0] for s in t.stops]
    assert details.count("battle_level_up") == 2                # two pages, each waits for a key
    assert ("battle_message", "advance_text", "CHARMANDER grew to\nLV. 6!") in t.stops
    assert any(s[2] and s[2].startswith("OAK: Inflicting damage") for s in t.stops)   # Oak's window (printer 24)


# WP2.4b: what the new screens say, each compared with the frame on screen at that stop.
WP24B_STOPS = {
    "mart": [
        ("multichoice", "menu", "Hi, there!\nMay I help you?\n> BUY\n  SELL\n  SEE YA!"),
        ("shop_list", "menu", "  POKé BALL ¥200\n> POTION ¥300\n  ANTIDOTE ¥100\n  PARLYZ HEAL ¥200\n  CANCEL"
         "\nPOTION: A spray-type wound medicine. It restores the HP of one POKéMON by 20 points."),
        ("quantity", "menu", "POTION? Certainly.\nHow many would you like?\nQuantity: x02, ¥600"
         "\nUP and DOWN change the amount by 1, RIGHT and LEFT by 10 (from 1 to 10). A chooses it, B cancels."),
        ("yes_no", "menu", "POTION, and you want 2.\nThat will be ¥600. Okay?\n> YES\n  NO"),
        ("dialog", "advance_text", "Here you are!\nThank you!"),
        ("quantity", "menu", "POTION?\nHow many would you like to sell?\nQuantity: x02, ¥300"
         "\nUP and DOWN change the amount by 1, RIGHT and LEFT by 10 (from 1 to 3). A chooses it, B cancels."),
        ("yes_no", "menu", "I can pay ¥300.\nWould that be okay?\n> YES\n  NO"),
        ("dialog", "advance_text", "Turned over the POTION(S)\nworth ¥300."),
    ],
    "pokedex": [
        ("pokedex", "menu", "POKéDEX\n  POKéMON LIST\n> NUMERICAL MODE\n  POKéMON HABITATS\n  Grassland POKéMON\n"
                            "  Forest POKéMON\n  Water's-edge POKéMON\n  Sea POKéMON\n  Cave POKéMON\n"
                            "  Mountain POKéMON\n(more below)"),
        # WP7.84: each entry's number, the habitat's page, and the data page and the AREA page apart
        ("pokedex", "menu", "POKéDEX habitat page: Grassland POKéMON, PAGE 1/1\n> No. 019 RATTATA\n"
                            "LEFT and RIGHT pick, and at the ends turn the page (past the first or the last page the "
                            "habitat closes). A: CHECK. B: CANCEL."),
        ("pokedex", "menu", "POKéDEX data page: No. 019 RATTATA\n??????????? POKéMON\nHT ??'??\"\nWT ????.? lbs.\n"
                            "START: CRY. A: NEXT DATA (its AREA page). B: CANCEL (back to the habitat's page)."),
        ("pokedex", "menu", "POKéDEX AREA page: No. 019 RATTATA\nMarked on the map: POKéMON MANSION, ROUTE 1, ROUTE 2, "
                            "ROUTE 4, ROUTE 9, ROUTE 16, ROUTE 17, ROUTE 18, ROUTE 22\n"
                            "START: CRY. A: CANCEL (back to the habitat's page). B: PREVIOUS DATA (the data page)."),
        ("pokedex", "menu", "POKéDEX\n  No. 001 -----\n  No. 002 -----\n  No. 003 -----\n> No. 004 CHARMANDER (caught)\n"
                            "  No. 005 -----\n  No. 006 -----\n  No. 007 SQUIRTLE\n  No. 008 -----\n  No. 009 -----\n"
                            "(more below)\n" + DEX_LIST_KEYS),
        ("pokedex", "menu", "POKéDEX data page: No. 004 CHARMANDER\nLIZARD POKéMON\nHT 2'00\"\nWT 18.7 lbs.\n"
                            "From the time it is born, a flame burns\nat the tip of its tail. Its life would end\n"
                            "if the flame were to go out.\nSTART: CRY. A: NEXT DATA (its AREA page). B: CANCEL (back to "
                            "the list). UP and DOWN turn to the Pokémon seen before and after it."),
    ],
    "starter_nickname": [
        ("naming_screen", "menu", "CHARMANDER's nickname?\nName so far: (empty) (0 of 10 letters)\nKeyboard: UPPER\n"
                                  "  A    B    C    D    E    F    space    .      > page button (to lower)\n"
                                  "  G    H    I    J    K    L    space    ,        BACK button\n"
                                  "  M    N    O    P    Q    R    S        space    OK button\n"
                                  "  T    U    V    W    X    Y    Z        space\n" + NAMING_LABELS),
    ],
    "pokemon_center": [
        ("multichoice", "menu", "Would you like me to heal your\nPOKéMON back to perfect health?\n  YES\n> NO"),
    ],
    "field_bag": [
        ("bag", "menu", "Bag pocket: ITEMS >\nLEFT and RIGHT change the pocket.\nMoving POTION: choose where to put it\n  POTION x1\n> CANCEL"),
        ("bag_submenu", "menu", "POTION is selected.\n  USE\n  GIVE\n> TOSS\n  CANCEL"),
        ("yes_no", "menu", "Throw away 1 of\nthis item?\n> YES\n  NO"),
        ("dialog", "advance_text", "Threw away 1\nPOTION(s)."),
        ("bag", "menu", "Bag pocket: < KEY ITEMS >\nLEFT and RIGHT change the pocket.\n> CANCEL\nCANCEL: CLOSE BAG"),
        ("bag", "menu", "Bag pocket: < POKé BALLS\nLEFT and RIGHT change the pocket.\n> POKé BALL x5\n  CANCEL"
                "\nPOKé BALL: A BALL thrown to catch a wild POKéMON. It is designed in a capsule style."),
    ],
    "catch_and_name": [
        ("party_submenu", "menu", "CHARMANDER Lv8 HP 26/26\n> SUMMARY\n  CANCEL"),
        ("summary", "menu", "CHARMANDER Lv8\nPOKéMON SKILLS\nHP 26/26, ATTACK 13, DEFENSE 10, SP. ATK 15, SP. DEF 14, SPEED 17\n"
         "LEFT and RIGHT turn the page. B goes back."),
        ("bag_submenu", "menu", "POKé BALL is selected.\n> USE\n  CANCEL"),
        ("pokedex", "advance_text", "POKéDEX data page: No. 016 PIDGEY (new entry)\nTINY POKéMON\nHT 1'00\"\n"
                                     "WT 4.0 lbs.\nDoes not like to fight. It hides in\ntall grass and so on, "
                                     "foraging for food\nsuch as small bugs.\nA: NEXT."),
        ("battle_yes_no", "menu", "Give a nickname to the\ncaptured PIDGEY?\n> YES\n  NO"),
        ("naming_screen", "menu", "PIDGEY's nickname?\nName so far: B (1 of 10 letters)\nKeyboard: UPPER\n"
                                  "  A    B    C    D    E    F    space    .        page button (to lower)\n"
                                  "  G    H    I    J    K    L    space    ,        BACK button\n"
                                  "  M    N    O    P    Q    R    S        space  > OK button\n"
                                  "  T    U    V    W    X    Y    Z        space\n" + NAMING_LABELS),
        ("battle_bag", "menu", "Bag pocket: < KEY ITEMS >\nLEFT and RIGHT change the pocket.\n> CANCEL\nCANCEL: CLOSE BAG"),
        ("battle_move_menu", "menu", "> SCRATCH    GROWL\n  EMBER      -\nPP 35/35\nTYPE/NORMAL"),
    ],
    "faint_and_whiteout": [
        ("battle_yes_no", "menu", "Use next POKéMON?\n> YES\n  NO"),
        ("battle_party_menu", "menu", "> CHARMANDER Lv8 HP 0/26    PIDGEY Lv2 HP 1/14\n                            CANCEL\n"
         + PARTY_MENU_KEYS),
        ("battle_party_menu", "menu", "  CHARMANDER Lv8 HP 0/26  > PIDGEY Lv2 HP 1/14\n                            CANCEL\n"
         + PARTY_MENU_KEYS),
        ("battle_move_menu", "menu", "> TACKLE    -\n  -         -\nPP 33/35\nTYPE/NORMAL"),
        ("party_submenu", "menu", "PIDGEY Lv2 HP 1/14\n> SEND OUT\n  SUMMARY\n  CANCEL"),
        ("dialog", "advance_text", "RED scurried to a POKéMON CENTER,\nprotecting the exhausted and fainted\n"
                                   "POKéMON from further harm…"),
    ],
    "learn_move": [
        ("battle_level_up", "advance_text", "MAX. HP +10\nATTACK +5\nDEFENSE +5\nSP. ATK +7\nSP. DEF +6\nSPEED +8"),
        ("battle_level_up", "advance_text", "MAX. HP 36\nATTACK 18\nDEFENSE 15\nSP. ATK 22\nSP. DEF 20\nSPEED 25"),
        ("battle_yes_no", "menu", "Delete a move to make\nroom for METAL CLAW?\n> YES\n  NO"),
        ("forget_move", "menu", "CHARMANDER Lv13: choose a move to forget\n  SCRATCH\n> GROWL\n  EMBER\n  TACKLE\n"
                                "  METAL CLAW (new)"),
    ],
}


@pytest.mark.rom
@pytest.mark.parametrize("name", sorted(WP24B_STOPS))
def test_wp24b_screen_texts(bridge, name):
    t = _run(bridge, name, probe=False)
    for stop in WP24B_STOPS[name]:
        assert stop in t.stops, stop


# WP2.11: the battle action and move menus are two rows of two on screen. The cursor was put on
# each of the four places and the text compared with the frame (FIGHT BAG / POKéMON RUN; the
# moves with the PP and TYPE box; "Switch which?" while reordering).
GRID_STEPS = {
    "fx_wild_battle_menu": [
        ((), "What will CHARMANDER do?\n> FIGHT      BAG\n  POKéMON    RUN\nFIGHT opens the move list with the cursor on SCRATCH"),
        ((RIGHT,), "What will CHARMANDER do?\n  FIGHT    > BAG\n  POKéMON    RUN\nFIGHT opens the move list with the cursor on SCRATCH"),
        ((DOWN,), "What will CHARMANDER do?\n  FIGHT      BAG\n  POKéMON  > RUN\nFIGHT opens the move list with the cursor on SCRATCH"),
        ((LEFT,), "What will CHARMANDER do?\n  FIGHT      BAG\n> POKéMON    RUN\nFIGHT opens the move list with the cursor on SCRATCH"),
        ((UP, A), "> SCRATCH    GROWL\n  -          -\nPP 35/35\nTYPE/NORMAL"),
        ((RIGHT,), "  SCRATCH  > GROWL\n  -          -\nPP 40/40\nTYPE/NORMAL"),
        ((DOWN,), "  SCRATCH  > GROWL\n  -          -\nPP 40/40\nTYPE/NORMAL"),   # no move below: no change
    ],
    "mode_learn_move_battle": [
        ((A,), "> SCRATCH    GROWL\n  EMBER      TACKLE\nPP 35/35\nTYPE/NORMAL"),
        ((RIGHT,), "  SCRATCH  > GROWL\n  EMBER      TACKLE\nPP 40/40\nTYPE/NORMAL"),
        ((DOWN,), "  SCRATCH    GROWL\n  EMBER    > TACKLE\nPP 35/35\nTYPE/NORMAL"),
        ((LEFT,), "  SCRATCH    GROWL\n> EMBER      TACKLE\nPP 25/25\nTYPE/FIRE"),
        ((Button.SELECT,), "> SCRATCH    GROWL\n  *EMBER     TACKLE\nSwitch which?"),
    ],
}


@pytest.mark.rom
@pytest.mark.parametrize("state", sorted(GRID_STEPS))
def test_battle_menu_grids(bridge, state):
    t = Trace(bridge, state, probe=False)
    for buttons, text in GRID_STEPS[state]:
        t.act(*buttons)
        assert t.settle().text == text, (buttons, t.settle().text)


# ---------------------------------------------------------------------------
# Capturing the recordings (run on purpose with UPDATE_MODE_FIXTURES=1)
# ---------------------------------------------------------------------------

@pytest.mark.rom
@pytest.mark.skipif(not os.environ.get("UPDATE_MODE_FIXTURES"), reason="set UPDATE_MODE_FIXTURES=1 to regenerate")
def test_capture(bridge):
    moments = {}

    def capture(name, b):
        rec = RecordingBridge(b)
        m = read_mode(rec, PROFILE)
        moments[name] = {"expect": list(summary(m)),
                         "reads": {"%08x" % k: v.hex() for k, v in sorted(rec.reads.items())}}

    for state in sorted(STATE_EXPECT):
        bridge.load_state(STATES / f"{state}.state")
        capture(state, bridge)

    sequences = {}
    for name in sorted(SCENARIOS):
        seen = set()

        def record(b, m, name=name, seen=seen):
            key = (m.mode, m.detail, m.idle, m.debug.get("lag"))
            if key not in seen:
                seen.add(key)
                capture(f"{name}:{m.detail}:{'idle' if m.idle else 'busy'}{':lag' if m.debug.get('lag') else ''}", b)

        t = _run(bridge, name, probe=False, record=record)
        sequences[name] = {"segments": [list(s) for s in t.segments()], "stops": [list(s) for s in t.stops]}

    FIXTURES.mkdir(parents=True, exist_ok=True)
    MOMENTS.write_text(json.dumps(moments, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    SEQUENCES.write_text(json.dumps(sequences, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
