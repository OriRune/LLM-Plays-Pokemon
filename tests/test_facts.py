"""WP2.6: the facts block, progress tokens and fingerprint (harness/gen3/facts.py).

Without the ROM: the wording table, the bag line, and the fingerprint's rules on made-up facts.

With the ROM (marked ``rom``):

- Every state in ``states/firered/`` and ``tests/fixtures/reader/`` has its facts text pinned in
  ``tests/snapshots/facts/<state>.txt``. Each snapshot was read against the state's screenshot
  when it was written. Regenerate with ``UPDATE_SNAPSHOTS=1`` and review the diff by eye.
- Mid-update reads and half-written frames are made with a bridge wrapper that patches what a
  read returns, since the facts code is read-only and the emulator cannot be told to tear a slot.
- Fingerprint properties are checked on real transitions: the same situation by different routes,
  one change at a time, and idle frames (water, flowers, a Pokémon bobbing) changing nothing.
"""
from __future__ import annotations

import json
import os
import statistics
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from harness.core.interfaces import Button as K
from harness.gen3.facts import (FRAME_CELL, Facts, _MODE_WORDS, _bag_text, _frame_digest, fingerprint,
                                play_panel, read_facts)
from harness.gen3.mode import DETAILS, read_mode
from harness.gen3.profiles import FIRERED_US_V10 as PROFILE

ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"
FIXTURES = ROOT / "tests" / "fixtures" / "reader"
SNAPSHOTS = Path(__file__).resolve().parent / "snapshots" / "facts"


def _all_states() -> list[Path]:
    return sorted(STATES.glob("*.state")) + sorted(FIXTURES.glob("*.state"))


# --------------------------------------------------------------------------------------
# Without the ROM
# --------------------------------------------------------------------------------------


def test_every_mode_detail_has_words():
    assert set(_MODE_WORDS) == set(DETAILS)
    assert all(w == w.strip() and w for w in _MODE_WORDS.values())


def test_bag_line_is_compact_and_capped():
    def stack(name, qty):
        return SimpleNamespace(name=name, quantity=qty)
    snap = SimpleNamespace(bag={"Items": (stack("Potion", 3), stack("Antidote", 1)), "Key Items": (),
                                "Poké Balls": (stack("Poké Ball", 5),)})
    # By pocket, in the game's names for them (WP2.14); empty pockets are left out.
    assert _bag_text(snap) == "ITEMS: Potion x3, Antidote x1; POKé BALLS: Poké Ball x5"
    assert _bag_text(SimpleNamespace(bag={"Items": (), "Key Items": ()})) == "none"
    # The cap is per pocket, so a full pocket never hides another (a choose names an item of any pocket).
    many = SimpleNamespace(bag={"Items": tuple(stack(f"Item{i}", 1) for i in range(24)),
                                "Key Items": (stack("Teachy TV", 1), stack("Town Map", 1))})
    line = _bag_text(many)
    assert line.startswith("ITEMS: Item0 x1") and line.count("Item") == 20
    assert line.endswith("Item19 x1, and 4 more; KEY ITEMS: Teachy TV x1, Town Map x1")


def _fake_facts(detail="free", mode="overworld", text=None, printing=False, battle=None, xy=(6, 8),
                facing="down", map_id=(3, 0), waiting=None, owned=1, progress=(), safari=None):
    mode_state = SimpleNamespace(mode=mode, detail=detail, text=text, text_printing=printing, waiting_for=waiting)
    snapshot = SimpleNamespace(map_group=map_id[0], map_num=map_id[1], x=xy[0], y=xy[1], facing=facing,
                               dex_owned=owned)
    return SimpleNamespace(mode_state=mode_state, snapshot=snapshot, battle=battle,
                           progress=frozenset({"tile:3.0:6,8", *progress}), data={"safari": safari} if safari else {})


def _picture(color=(200, 200, 200)):
    return Image.new("RGB", (240, 160), color)


def _never(*_):
    raise AssertionError("the picture must not be read here")


def test_fingerprint_overworld_uses_position_not_the_picture():
    a = fingerprint(_fake_facts(), _never)
    assert a == fingerprint(_fake_facts(), None)
    assert a != fingerprint(_fake_facts(xy=(7, 8)), _never)
    assert a != fingerprint(_fake_facts(facing="left"), _never)
    assert a != fingerprint(_fake_facts(map_id=(3, 1)), _never)


def test_fingerprint_text_screens_use_the_text_and_not_the_picture():
    a = fingerprint(_fake_facts("dialog", "other", text="HELLO"), _never)
    assert a != fingerprint(_fake_facts("dialog", "other", text="HELLO!"), _never)
    assert a != fingerprint(_fake_facts("start_menu", "other", text="HELLO"), _never)  # same text, other screen
    # A half-printed box is not a state: whatever has been drawn so far gives the same fingerprint.
    p1 = fingerprint(_fake_facts("dialog", "other", text="HEL", printing=True), _never)
    p2 = fingerprint(_fake_facts("dialog", "other", text="HELLO WOR", printing=True), _never)
    assert p1 == p2 and p1 != a


def test_fingerprint_without_text_falls_back_to_the_coarse_picture():
    calls = []

    def frame():
        calls.append(1)
        return _picture()
    facts = _fake_facts("bag", "other")
    a = fingerprint(facts, frame)
    assert calls == [1]  # read once, lazily
    assert a == fingerprint(facts, _picture())  # an image or a callable
    assert a != fingerprint(facts, _picture((10, 10, 10)))
    # Transient screens never read it.
    for detail, mode in (("cutscene", "other"), ("transition", "other"), ("battle_busy", "battle")):
        fingerprint(_fake_facts(detail, mode), _never)


def test_frame_digest_ignores_a_small_sprite_but_sees_a_cursor_sized_change():
    base = _picture((250, 250, 250))
    wobble = base.copy()
    wobble.paste((248, 246, 250), (3, 3, 9, 9))  # a few pixels of a bobbing icon, one shade off
    assert _frame_digest(base) == _frame_digest(wobble)
    moved = base.copy()
    moved.paste((20, 20, 20), (32, 32, 32 + FRAME_CELL, 32 + FRAME_CELL))  # a whole cell of a list changed
    assert _frame_digest(base) != _frame_digest(moved)


# --------------------------------------------------------------------------------------
# With the ROM
# --------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def settle(bridge, cap=1800):
    """Step until the game has been idle for two frames in a row (the harness's settling policy)."""
    run = 0
    for _ in range(cap):
        bridge.step(1)
        run = run + 1 if read_mode(bridge, PROFILE).idle else 0
        if run >= 2:
            return
    raise AssertionError(f"never settled within {cap} frames: {read_mode(bridge, PROFILE).detail}")


def tap(bridge, button, then=True):
    bridge.press(button, 12, 12)
    if then:
        settle(bridge)


def hold(bridge, button, frames):
    """Hold a button for ``frames`` frames (a short hold in a new direction only turns)."""
    bridge.press(button, frames, 12)
    settle(bridge)


def facts(bridge) -> Facts:
    return read_facts(bridge, PROFILE)


def fp(bridge) -> str:
    return fingerprint(facts(bridge), bridge.frame)


class Patched:
    """A bridge whose reads return patched bytes, for conditions the emulator cannot be put in."""

    def __init__(self, bridge, patches):
        self._bridge, self._patches = bridge, patches  # [(address, bytes)]

    def __getattr__(self, name):
        return getattr(self._bridge, name)

    def read_range(self, address, length):
        data = bytearray(self._bridge.read_range(address, length))
        for start, new in self._patches:
            lo, hi = max(address, start), min(address + length, start + len(new))
            if lo < hi:
                data[lo - address:hi - address] = new[lo - start:hi - start]
        return bytes(data)

    def read8(self, address):
        return self.read_range(address, 1)[0]

    def read16(self, address):
        return int.from_bytes(self.read_range(address, 2), "little")

    def read32(self, address):
        return int.from_bytes(self.read_range(address, 4), "little")


# -- snapshots -------------------------------------------------------------------------


@pytest.mark.rom
@pytest.mark.parametrize("path", _all_states(), ids=lambda p: p.stem)
def test_facts_text_snapshot(bridge, path):
    bridge.load_state(path)
    f = facts(bridge)
    snapshot = SNAPSHOTS / f"{path.stem}.txt"
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        SNAPSHOTS.mkdir(parents=True, exist_ok=True)
        snapshot.write_text(f.text + "\n", encoding="utf-8")
    assert snapshot.is_file(), f"missing snapshot {snapshot}; run with UPDATE_SNAPSHOTS=1 and review it"
    assert f.text + "\n" == snapshot.read_text(encoding="utf-8")


@pytest.mark.rom
@pytest.mark.parametrize("path", _all_states(), ids=lambda p: p.stem)
def test_every_state_facts_are_consistent(bridge, path):
    bridge.load_state(path)
    before = bridge.frame_count()
    f = facts(bridge)
    assert bridge.frame_count() == before  # read-only
    if f.data.get("intro"):
        # WP7.40: before any map is loaded (the new-game intro) there is no place, party or bag yet, and no
        # name until the player chooses one: three lines, the same labels first.
        assert [line.split(":")[0] for line in f.text.splitlines()] == ["Name", "Location", "Mode"]
        assert f.text.startswith("Name: (not chosen yet)\nLocation: none yet") and not f.milestones_now
        assert f"map:{f.snapshot.map_group}.{f.snapshot.map_num}" in f.progress and not f.retry_advised
        return
    assert f.text.splitlines()[0] == f"Name: {f.snapshot.player_name}"      # WP7.13: who the player is
    assert f.text.splitlines()[1].startswith("Location: ")
    assert "Player's House" not in f.text and "Player's House" not in f.location
    # The layout never jitters: these lines are always there, in this order.
    labels = [line.split(":")[0] for line in f.text.splitlines() if not line[0].isdigit()]
    fixed = [x for x in labels if x in ("Name", "Location", "Position", "Mode", "Party", "Badges", "Money", "Bag",
                                        "Has Pokédex", "Has a Pokémon")]
    assert fixed == ["Name", "Location", "Position", "Mode", "Party", "Badges", "Money", "Bag", "Has Pokédex",
                     "Has a Pokémon"]
    # Dialog text is shown under its own switch, so it is never inside the facts text.
    if f.dialog_text:
        for line in f.dialog_text.splitlines():
            assert line.strip(" >") not in f.text.replace("\n", " ") or len(line.strip(" >")) < 4
    assert f.mode == f.mode_state.mode == f.data["mode"]
    json.dumps(f.data)  # serialisable
    assert {"mode_detail", "idle", "waiting_for", "snapshot", "party", "battle"} <= set(f.data)
    assert f.data["snapshot"]["map_group"] == f.snapshot.map_group
    assert len(f.text) / 4 < 200
    assert f"map:{f.snapshot.map_group}.{f.snapshot.map_num}" in f.progress
    assert not f.retry_advised


@pytest.mark.rom
def test_dialog_text_is_separate_from_the_facts_text(bridge):
    bridge.load_state(STATES / "fx_dialog_open.state")
    f = facts(bridge)
    assert f.dialog_text == "PALLET TOWN\nShades of your journey await!"
    assert "Shades" not in f.text and "Mode: a dialog box is open" in f.text
    bridge.load_state(STATES / "s2_pallet_outdoors.state")
    assert facts(bridge).dialog_text is None


@pytest.mark.rom
def test_battle_lines_only_while_a_battle_runs(bridge):
    from harness.gen3.party import read_battlers
    bridge.load_state(STATES / "fx_wild_battle_menu.state")
    text = facts(bridge).text
    assert "Opponent (wild): Rattata Lv 3, HP 100%" in text
    # The active Pokémon is party member 1 with the same line: said once (WP2.14).
    assert "Your active Pokémon: Charmander (party member 1, below)\nParty:\n" \
           "1. Charmander Lv 6, HP 22/22, Scratch 35/35, Growl 40/40" in text
    bridge.load_state(STATES / "fx_rival_battle_menu.state")
    assert "Opponent (trainer): Squirtle Lv 5" in facts(bridge).text
    # After the rival battle the structures still hold the pre-heal Charmander and the Squirtle; the
    # facts must not show them (AGENTS.md: battle structures are stale, not zeroed, outside battle).
    for name in ("s4_lab_after_rival.state", "fx_route1_overworld.state", "fx_start_menu.state"):
        bridge.load_state(STATES / name)
        assert read_battlers(bridge, PROFILE).battlers, name  # stale data is really there
        f = facts(bridge)
        assert "Opponent" not in f.text and "active" not in f.text and f.battle is None
    bridge.load_state(FIXTURES / "rival_lost.state")
    assert read_battlers(bridge, PROFILE).battlers
    assert "Opponent" not in facts(bridge).text


@pytest.mark.rom
def test_battle_data_is_not_shown_until_it_matches_this_battle(bridge):
    """gBattleMons is rewritten a few frames into a battle; until then it is the last battle's."""
    bridge.load_state(STATES / "fx_wild_battle_menu.state")
    enemy = PROFILE.symbol("gEnemyParty")
    stale = Patched(bridge, [(enemy, b"\x01\x02\x03\x04")])  # the enemy party is another individual
    f = read_facts(stale, PROFILE)
    assert f.mode == "battle" and f.battle is None
    assert "Opponent: not available yet" in f.text and "Your active Pokémon: not available yet" in f.text
    assert "Rattata" not in f.text


@pytest.mark.rom
def test_a_torn_party_slot_is_called_unreadable_and_retry_is_advised(bridge):
    bridge.load_state(STATES / "s4_lab_after_rival.state")
    clean = facts(bridge)
    party = PROFILE.symbol("gPlayerParty")
    torn = Patched(bridge, [(party + 0x1C, bytes([0x34, 0x12]))])  # the stored checksum no longer matches
    f = read_facts(torn, PROFILE)
    assert f.party[0].state == "bad_checksum"
    assert f.retry_advised and not clean.retry_advised
    assert "1. unreadable just now" in f.text and "Charmander" not in f.text
    assert len(f.text.splitlines()) == len(clean.text.splitlines())
    # No made-up numbers: experience and level tokens are left out rather than shown as a partial total.
    assert not any(t.startswith(("exp:", "level:")) for t in f.progress)
    assert any(t.startswith("exp:") for t in clean.progress)
    assert f.progress - clean.progress == frozenset()  # and nothing new that could look like progress


@pytest.mark.rom
def test_a_lag_frame_is_not_trusted_for_progress(bridge):
    bridge.load_state(STATES / "s4_lab_after_rival.state")
    clean = facts(bridge)
    intr_check = PROFILE.symbol("gMain") + 0x1C
    lagging = read_facts(Patched(bridge, [(intr_check, bytes([1, 0]))]), PROFILE)
    assert lagging.retry_advised and lagging.progress == frozenset() and lagging.milestones_now == frozenset()
    assert lagging.text == clean.text  # the text is still the best reading there is
    assert clean.progress and not clean.retry_advised


@pytest.mark.rom
def test_position_mid_step_says_it_is_the_destination(bridge):
    bridge.load_state(STATES / "fx_mid_step.state")
    f = facts(bridge)
    assert f.mode_state.detail == "walking" and not f.mode_state.idle
    assert "Position: x=9, y=8, facing right (the tile being walked to, the step is not finished)" in f.text


@pytest.mark.rom
def test_fainted_pokemon_is_labelled(bridge):
    """A party member at 0 HP says so (no state of the game has one, so the line comes from a patched read)."""
    bridge.load_state(STATES / "s3_lab_starter_chosen.state")
    party = PROFILE.symbol("gPlayerParty")
    f = read_facts(Patched(bridge, [(party + 0x56, bytes([0, 0]))]), PROFILE)
    assert "1. Charmander Lv 5, HP 0/20, fainted, Scratch 35/35" in f.text


@pytest.mark.rom
def test_token_sizes(bridge):
    """About 200 tokens was the budget (characters / 4): measured on an early and a rich state."""
    sizes = {}
    for name in ("s1_bedroom", "fx_wild_battle_menu", "viridian_mart_shopping"):
        path = next(p for p in _all_states() if p.stem == name)
        bridge.load_state(path)
        sizes[name] = len(facts(bridge).text) / 4
    assert max(sizes.values()) < 120, sizes
    print("facts size, tokens ~ chars/4:", sizes)


@pytest.mark.rom
def test_read_facts_cost(bridge):
    bridge.load_state(STATES / "fx_wild_battle_menu.state")
    times = []
    for _ in range(200):
        t = time.perf_counter()
        read_facts(bridge, PROFILE)
        times.append(time.perf_counter() - t)
    median_ms = statistics.median(times) * 1000
    print(f"read_facts median {median_ms:.2f} ms (battle)")
    assert median_ms < 5  # a button press costs 15 ms of emulation


# -- progress tokens ---------------------------------------------------------------------


@pytest.mark.rom
def test_token_kinds(bridge):
    bridge.load_state(FIXTURES / "viridian_mart_shopping.state")
    kinds = {t.split(":")[0] for t in facts(bridge).progress}
    assert kinds == {"map", "tile", "party", "milestone", "exp", "level", "money", "bag", "flags", "vars"}


@pytest.mark.rom
def test_a_battle_turn_changes_hp_and_pp_but_makes_no_progress(bridge):
    """HP going down and PP being spent are not progress."""
    bridge.load_state(STATES / "fx_wild_battle_menu.state")
    before = facts(bridge)
    tap(bridge, K.A)  # FIGHT
    tap(bridge, K.RIGHT)  # GROWL: nothing dies, nothing is earned
    tap(bridge, K.A)
    for _ in range(40):  # through the turn's messages, back to the action menu
        if read_mode(bridge, PROFILE).detail == "battle_action_menu":
            break
        tap(bridge, K.A)
    after = facts(bridge)
    assert after.mode_state.detail == "battle_action_menu"
    assert after.battle.player[0].moves[1].pp == before.battle.player[0].moves[1].pp - 1  # PP was spent
    assert after.progress == before.progress
    assert fingerprint(after, bridge.frame) != fingerprint(before, bridge.frame)


@pytest.mark.rom
def test_progress_ignores_the_encryption_key_moving(bridge):
    """The key is renewed after a battle, so raw money and bag bytes change with nothing happening."""
    from harness.gen3.reader import Reader
    bridge.load_state(STATES / "fx_wild_battle_menu.state")
    reader = Reader(bridge, PROFILE)
    key = reader.encryption_key()
    before = facts(bridge)
    for _ in range(200):  # FIGHT, SCRATCH, and through the messages until the field is back
        m = read_mode(bridge, PROFILE)
        if m.mode == "overworld" and m.idle:
            break
        tap(bridge, K.A, then=False)
    settle(bridge)
    after = facts(bridge)
    assert reader.encryption_key() != key, "the battle did not move the save blocks"

    def kind(f, name):
        return {t for t in f.progress if t.startswith(name + ":")}
    for name in ("money", "bag", "flags", "vars", "party", "map", "tile"):
        assert kind(after, name) == kind(before, name), name
    assert kind(after, "exp") != kind(before, "exp")  # what the battle did earn is seen


# -- the fingerprint ----------------------------------------------------------------------


@pytest.mark.rom
def test_fingerprint_overworld_changes_with_tile_and_turn_but_not_with_time(bridge):
    bridge.load_state(STATES / "s2_pallet_outdoors.state")
    start = fp(bridge)
    pictures = set()
    for _ in range(80):  # water and flowers animate; the situation does not change
        bridge.step(1)
        pictures.add(bridge.frame().tobytes())
        assert fp(bridge) == start
    assert len(pictures) > 1, "the test needs an animated screen"
    # one tile
    tap(bridge, K.RIGHT)
    moved = fp(bridge)
    assert moved != start
    # turning only (a short hold in a new direction)
    hold(bridge, K.UP, 4)
    turned = fp(bridge)
    assert turned != moved and facts(bridge).snapshot.facing == "up"
    assert (facts(bridge).snapshot.x, facts(bridge).snapshot.y) == (7, 8)


@pytest.mark.rom
def test_fingerprint_same_overworld_situation_by_two_routes(bridge):
    bridge.load_state(STATES / "s2_pallet_outdoors.state")
    for _ in range(3):
        tap(bridge, K.RIGHT)
    tap(bridge, K.LEFT)
    a = facts(bridge)
    fa = fingerprint(a, bridge.frame)
    bridge.load_state(STATES / "s2_pallet_outdoors.state")
    bridge.step(97)  # a different number of idle frames first
    for _ in range(4):
        tap(bridge, K.RIGHT)
    tap(bridge, K.LEFT)
    tap(bridge, K.LEFT)
    b = facts(bridge)
    assert (a.snapshot.x, a.snapshot.y, a.snapshot.facing) == (b.snapshot.x, b.snapshot.y, b.snapshot.facing)
    assert fingerprint(b, bridge.frame) == fa


@pytest.mark.rom
def test_fingerprint_menu_cursor_and_the_same_menu_by_two_routes(bridge):
    bridge.load_state(STATES / "fx_start_menu.state")
    base = fp(bridge)
    tap(bridge, K.DOWN)  # the cursor moves
    down = fp(bridge)
    assert down != base
    tap(bridge, K.UP)
    assert fp(bridge) == base  # back on the same entry
    tap(bridge, K.B)  # close the menu...
    assert facts(bridge).mode_state.detail == "free"
    tap(bridge, K.START)  # ...and open it again: the game remembers the cursor
    assert facts(bridge).mode_state.detail == "start_menu"
    assert fp(bridge) == base


@pytest.mark.rom
def test_fingerprint_dialog_page_and_closing(bridge):
    bridge.load_state(STATES / "fx_wild_battle_message.state")
    first = fp(bridge)
    assert facts(bridge).dialog_text == "Wild RATTATA appeared!"
    tap(bridge, K.A, then=False)
    for _ in range(300):  # next page of battle text, once it has finished printing
        bridge.step(1)
        m = read_mode(bridge, PROFILE)
        if m.idle and m.text and m.text != "Wild RATTATA appeared!":
            break
    assert facts(bridge).dialog_text != "Wild RATTATA appeared!"
    assert fp(bridge) != first
    bridge.load_state(STATES / "fx_dialog_open.state")
    box = fp(bridge)
    tap(bridge, K.A)
    assert facts(bridge).mode_state.detail == "free" and fp(bridge) != box


@pytest.mark.rom
def test_fingerprint_battle_menu_steady_and_turn_changes_it(bridge):
    bridge.load_state(STATES / "fx_wild_battle_menu.state")
    menu = fp(bridge)
    pictures = set()
    for _ in range(120):  # the Pokémon bob in the battle menu
        bridge.step(1)
        pictures.add(bridge.frame().tobytes())
        assert fp(bridge) == menu
    assert len(pictures) > 1, "the test needs an animated screen"
    # Same situation by another route: into the move list and back out.
    tap(bridge, K.A)
    assert facts(bridge).mode_state.detail == "battle_move_menu"
    assert fp(bridge) != menu
    tap(bridge, K.B)
    assert facts(bridge).mode_state.detail == "battle_action_menu"
    assert fp(bridge) == menu
    # Spend a turn.
    tap(bridge, K.A)
    tap(bridge, K.A)  # SCRATCH
    for _ in range(40):
        if read_mode(bridge, PROFILE).detail == "battle_action_menu":
            break
        tap(bridge, K.A)
    after = fp(bridge)
    assert facts(bridge).mode_state.detail == "battle_action_menu"
    assert after != menu


@pytest.mark.rom
def test_fingerprint_picture_fallback_is_stable_on_screens_without_text(bridge):
    """Bag, summary screen and trainer card have no text from the mode reader. Measured: their
    coarse picture digest did not change over 240 idle frames, although the raw frames did
    (the bag sways, the badges shimmer)."""
    def sweep(setup, name, frames=240):
        setup()
        digests, raw = {fp(bridge)}, {bridge.frame().tobytes()}
        for _ in range(frames):
            bridge.step(1)
            if facts(bridge).retry_advised:
                continue    # a lag frame: no bag and experience to compare (the adapter reads again a frame later)
            digests.add(fp(bridge))
            raw.add(bridge.frame().tobytes())
        return name, len(digests), len(raw)

    def bag():
        bridge.load_state(STATES / "fx_bag_menu.state")

    def summary():
        bridge.load_state(STATES / "fx_party_menu.state")
        tap(bridge, K.A)
        tap(bridge, K.A)

    def trainer_card():
        bridge.load_state(STATES / "fx_start_menu.state")
        tap(bridge, K.UP)
        tap(bridge, K.A)
        for _ in range(120):
            bridge.step(1)

    results = [sweep(bag, "bag"), sweep(summary, "summary"), sweep(trainer_card, "trainer card")]
    print("fallback digest stability (distinct fingerprints, distinct raw frames):", results)
    for name, distinct, raw in results:
        assert distinct == 1, (name, distinct, raw)
    assert results[0][2] > 1  # the bag really does animate

    # The same screen by another route, and a different one by a cursor move.
    bridge.load_state(STATES / "fx_bag_menu.state")
    loaded = fp(bridge)
    bridge.load_state(STATES / "fx_start_menu.state")
    tap(bridge, K.UP)
    tap(bridge, K.UP)  # BAG is the second entry; the cursor was on SAVE
    tap(bridge, K.A)
    assert facts(bridge).mode_state.detail == "bag"
    assert fp(bridge) == loaded


# -- the manual-play panel ------------------------------------------------------------------


@pytest.mark.rom
def test_play_panel_is_read_only_and_complete(bridge):
    for name in ("fx_wild_battle_menu", "fx_dialog_open", "s1_bedroom"):
        bridge.load_state(STATES / f"{name}.state")
        before = bridge.frame_count()
        lines = play_panel(bridge)
        assert bridge.frame_count() == before
        text = "\n".join(lines)
        for needle in ("--- facts", "Location:", "--- dialog text", "idle=", "wait=", "retry=",
                       "milestones:", "fp:"):
            assert needle in text, (name, needle)
        assert all(isinstance(line, str) and "\n" not in line for line in lines)
        assert max(len(line) for line in lines) <= 44  # the side panel clips longer lines
    bridge.load_state(STATES / "fx_dialog_open.state")
    assert "Shades of your journey await!" in "\n".join(play_panel(bridge))


@pytest.mark.rom
def test_play_panel_loads_through_the_play_tool(bridge):
    """The provider is found, called and checked for stepping by tools/play.py's own wrapper."""
    pytest.importorskip("pygame")
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location("play_tool_for_facts", ROOT / "tools" / "play.py")
    play = importlib.util.module_from_spec(spec)
    sys.modules["play_tool_for_facts"] = play
    spec.loader.exec_module(play)
    provider = play.load_provider("harness.gen3.facts:play_panel")
    bridge.load_state(STATES / "fx_wild_battle_menu.state")
    lines = play.safe_facts(provider, bridge)
    assert lines[0].startswith("--- facts") and not any("ERROR" in x or "WARNING" in x for x in lines)
    print("\n".join(lines))
