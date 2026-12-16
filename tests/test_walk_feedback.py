"""What a walk did, said truthfully, and a map text that is harder to misread (WP2.13).

Without the ROM: the wording of each case on made-up presses and tile maps: a step counted in
the press that also started a battle, opened a dialog, read a sign or crossed into another
place; a turn that started a battle; the walk away from a sign; the presses a door used; the
place just left; how signs are read (``predict_step`` says ``read``); the "Next to you" line
agrees with ``predict_step`` for every kind of tile; doors, exits and signs listed with their
tiles; the note for an A that did nothing; the way back through a door just used.

With the ROM (``rom``): each of these through ``Gen3Adapter.act`` on real states.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.interfaces import Button, Press, WalkTo
from harness.gen3 import actions as act_mod
from harness.gen3 import tilemap as tmod
from harness.gen3.mode import ModeState
from harness.gen3.tilemap import (ALL_SIDES, SIGN_WALK_DEFAULT, TileMap, Thing, neighbour_word, predict_step,
                                  render)

ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"
READER = ROOT / "tests" / "fixtures" / "reader"
PLACES = ROOT / "tests" / "fixtures" / "places"

U, D, L, R, A = Button.UP, Button.DOWN, Button.LEFT, Button.RIGHT, Button.A

FREE = ModeState("overworld", "free", True, "movement", None)
DIALOG = ModeState("other", "dialog", True, "advance_text", "Some text.")
BATTLE = ModeState("battle", "battle_message", True, "advance_text", "Wild PIDGEY appeared!")


# --- Feedback from made-up presses -----------------------------------------------------------

def facts(x, y, facing="up", mode=FREE, where=(3, 0), location="Pallet Town"):
    snap = SimpleNamespace(map_group=where[0], map_num=where[1], x=x, y=y, facing=facing, money=0, bag={},
                           last_battle_outcome=None)
    return SimpleNamespace(mode_state=mode, mode=mode.mode, snapshot=snap, location=location, battle=None,
                           party=())


def rec(index, button, run, before, after, *, stop=None, **extra):
    r = act_mod.PressRecord(index, button, run, before, after, act_mod.Settle("idle", 0, after.mode_state),
                            False, False, "changed", stop, 0)
    for k, v in extra.items():
        setattr(r, k, v)
    return r


def line(records, presses):
    buttons = [(Button(p.button), i) for i, p in enumerate(presses) for _ in range(p.count)]
    first = act_mod.Settle("already", 0, FREE)
    return act_mod.describe(records, buttons, presses, records[0].before, records[-1].after, first)


def walk(button, start, n, *, then=None, run=0, facing=None):
    """``n`` plain steps of ``button`` from ``start``; ``then`` is the (after facts, extra) of one
    more press of the same button that ends the act."""
    dx, dy = act_mod.DIRECTIONS[button]
    word = act_mod._DIR_WORD[button]
    out, (x, y) = [], start
    for i in range(n):
        out.append(rec(len(out), button, run, facts(x, y, facing or word), facts(x + dx, y + dy, word)))
        x, y = x + dx, y + dy
    if then is not None:
        after, extra = then
        out.append(rec(len(out), button, run, facts(x, y, word), after, **extra))
    return out


def test_the_step_that_started_a_battle_is_counted():
    # T111: four steps left, the fourth started a battle (old line: "Moved 3 of 4 steps left").
    records = walk(L, (13, 32), 3, then=(facts(9, 32, "left", BATTLE), {"stop": "mode_changed"}))
    assert line(records, [Press(L, 4), Press(U, 5)]) == "Moved 4 steps left, then a battle started."
    # T590: four left, then one step down of five before the battle.
    records = walk(L, (16, 35), 4) + walk(D, (12, 35), 0, run=1, then=(facts(12, 36, "down", BATTLE), {}))
    for i, r in enumerate(records):
        r.index = i
    assert line(records, [Press(L, 4), Press(D, 5)]) == \
        "Moved 4 steps left, then 1 of 5 steps down, then a battle started."


def test_a_turn_that_started_a_battle_is_said():
    # T1555: facing up in grass, LEFT: the turn ended and the encounter began before any step.
    r = rec(0, L, 0, facts(19, 43, "up"), facts(19, 43, "left", BATTLE), stop="mode_changed")
    assert line([r], [Press(L, 6), Press(U, 4)]) == "Pressed LEFT: turned left, then a battle started."
    # facing that way already: no turn to tell
    r = rec(0, L, 0, facts(19, 43, "left"), facts(19, 43, "left", BATTLE), stop="mode_changed")
    assert line([r], [Press(L, 1)]) == "Pressed LEFT: a battle started."


def test_a_step_then_a_dialog_and_a_sign():
    # T8: one step down onto the tile in front of a sign, which opens: the step and the sign.
    r = rec(0, D, 0, facts(16, 14, "down"), facts(16, 15, "down", DIALOG), sign=(16, 16))
    assert line([r], [Press(D, 3)]) == "Moved 1 of 3 steps down, then read the sign at (16,16) by walking into it."
    # a step and then a dialog that is not a sign (someone's scene)
    r = rec(0, D, 0, facts(16, 14, "down"), facts(16, 15, "down", DIALOG))
    assert line([r], [Press(D, 3)]) == "Moved 1 of 3 steps down, then a dialog opened."
    # standing below a sign and pressing up into it
    r = rec(0, U, 0, facts(24, 27, "left"), facts(24, 27, "up", DIALOG), sign=(24, 26))
    assert line([r], [Press(U, 1)]) == "Pressed UP: walked into the sign at (24,26) and read it, without moving."


def test_walking_away_from_a_sign_closes_it_and_moves():
    r = rec(0, L, 0, facts(9, 12, "up", DIALOG), facts(8, 12, "left"), stop="mode_changed")
    assert line([r], [Press(L, 2)]) == "Pressed LEFT: the dialog closed and you can move, then moved 1 of 2 steps left."


def test_a_step_over_the_edge_is_a_step_into_the_next_place():
    r = rec(0, D, 0, facts(23, 39, "down", where=(3, 1)), facts(11, 0, "down", where=(3, 19), location="Route 1"),
            off_edge=True)
    assert line([r], [Press(D, 4)]) == "Moved 1 of 4 steps down, crossing into Route 1."
    records = walk(D, (23, 37), 2) + [rec(2, D, 0, facts(23, 39, "down", where=(3, 1)),
                                         facts(11, 0, "down", where=(3, 19), location="Route 1"), off_edge=True)]
    assert line(records, [Press(D, 3)]) == "Moved 3 steps down, crossing into Route 1."


def test_the_press_into_a_door_is_spent_and_the_place_just_left_is_named():
    inside = facts(7, 8, "up", where=(5, 4), location="Viridian City - Pokémon Center 1F")
    records = walk(U, (26, 29), 2, then=(inside, {"stop": "map_changed"}))
    assert line(records, [Press(U, 3)]) == "Moved 2 steps up, then entered Viridian City - Pokémon Center 1F."
    assert line(records, [Press(U, 5)]) == \
        "Moved 2 of 5 steps up, then entered Viridian City - Pokémon Center 1F."
    out = rec(0, D, 0, inside, facts(26, 27, "down", where=(3, 1), location="Viridian City"), back=True)
    assert line([out], [Press(D, 1)]) == "Pressed DOWN: entered Viridian City, the place you just left."


# --- Signs, the neighbours line, the On screen line (made-up tile maps) -----------------------

def tilemap(rows, player, *, facing="up", under=".", **extra):
    return TileMap(map_id=(3, 0), left=0, top=0, rows=tuple(rows), player=player, facing=facing, under=under, **extra)


def test_predict_step_reads_a_sign_from_the_sides_that_work():
    signs = {(1, 0): (SIGN_WALK_DEFAULT, ALL_SIDES), (0, 1): (frozenset({"below"}), frozenset({"below"}))}
    tm = tilemap(["#S#", "S@.", "..."], (1, 1), signs=signs)
    assert predict_step(tm, "up") == "read"           # from below
    assert predict_step(tm, "left") == "blocked"      # from the side: pressing toward it only bumps
    tm = tilemap(["...", ".@.", ".S."], (1, 1), signs={(1, 2): (frozenset({"below"}), frozenset({"below"}))})
    assert predict_step(tm, "down") == "blocked"      # a Pokémon Center sign from above
    tm = tilemap(["...", ".@.", ".S."], (1, 1), signs={(1, 2): (SIGN_WALK_DEFAULT, ALL_SIDES)})
    assert predict_step(tm, "down") == "read"


def test_the_legend_says_how_signs_are_read_and_on_screen_names_the_exceptions():
    signs = {(0, 0): (SIGN_WALK_DEFAULT, ALL_SIDES)}
    text = render(tilemap(["S..", ".@.", "..."], (1, 1), signs=signs))
    assert ("S sign: cannot be walked onto; walking into it from below or above reads it, and so does A while "
            "facing it\n") in text + "\n"
    assert "On screen: sign (0,0)\n" in text
    signs[(2, 0)] = (frozenset({"below"}), frozenset({"below"}))
    text = render(tilemap(["S.S", ".@.", "..."], (1, 1), signs=signs))
    assert "(On screen names the sides other signs are read from)" in text
    assert "On screen: sign (0,0), sign (2,0) read from below" in text
    # the other wordings
    rule = tmod._sign_rule
    tm = tilemap(["S"], (5, 5), signs={(0, 0): (SIGN_WALK_DEFAULT, frozenset({"below"}))})
    assert rule(tm, (0, 0)) == "read by walking into it from below or above, or with A from below"
    tm = tilemap(["S"], (5, 5), signs={(0, 0): (frozenset(), frozenset())})
    assert rule(tm, (0, 0)) == "with nothing to read"                       # WP7.11: was "cannot be read"
    tm = tilemap(["S"], (5, 5), signs={(0, 0): (frozenset(), frozenset())}, beyond=frozenset({(0, 0)}))
    assert rule(tm, (0, 0)) == "in the next place, read it from there"      # past the map's edge
    tm = tilemap(["S"], (5, 5), signs={(0, 0): (frozenset(), frozenset({"left", "right"}))})
    assert rule(tm, (0, 0)) == "read only with A, from the left or the right"


def test_on_screen_lists_doors_exits_and_signs_after_people():
    tm = tilemap(["D.E", ".@X", "PSO"], (1, 1), press={(2, 1): "down"}, stairs=frozenset(),
                 things=(Thing(0, 2, "old man", "person"), Thing(2, 2, "small tree", "thing")),
                 signs={(1, 2): (SIGN_WALK_DEFAULT, ALL_SIDES)})
    text = render(tm)
    assert ("On screen: 1 old man (0,2), a small tree (2,2), door (0,0), stairs or entrance (2,0), exit mat (2,1), "
            "sign (1,2)") in text
    assert text.splitlines()[-1] == \
        "Next to you: up (1,0) open, down (1,2) sign (walking into it reads it), left (0,1) open, right (2,1) exit mat"


def test_next_to_you_agrees_with_predict_step_for_every_kind_of_tile():
    cells = ".#,~vD^<>EXSCPO"
    things = (Thing(1, 0, "boy", "person"),)
    words_that_move = {"open", "tall grass", "exit mat", "stairs", "water (you can swim)"}
    for cell in cells:
        for direction, (dx, dy) in tmod.DIRECTIONS.items():
            rows = [list("...") for _ in range(3)]
            rows[1 + dy][1 + dx] = cell
            rows[1][1] = "@"
            target = (1 + dx, 1 + dy)
            tm = tilemap(["".join(r) for r in rows], (1, 1), press={target: "down"} if cell == "X" else {},
                         things=(Thing(*target, "boy", "person"),) if cell in "PO" else (),
                         signs={target: (SIGN_WALK_DEFAULT, ALL_SIDES)} if cell == "S" else {})
            word, outcome = neighbour_word(tm, direction), predict_step(tm, direction)
            assert word is not None
            if outcome == "move":
                assert word in words_that_move, (cell, direction, word)
            elif outcome == "jump":
                assert word == "ledge (jump over it)"
            elif outcome == "warp":
                assert word in ("door (walk in)", "stairs or entrance"), (cell, direction, word)
            elif outcome == "read":
                assert word == "sign (walking into it reads it)"
            else:
                assert word in ("blocked", "water", "ledge (blocked this way)", "door (blocked this way)",
                                "sign (blocked; A reads it)", "sign (blocked)", "counter", "boy"), (cell, direction, word)
    # a wall between two open tiles, and standing on an exit mat
    tm = tilemap(["...", ".@.", "..."], (1, 1), walls=frozenset({((1, 0), (1, 1))}))
    assert neighbour_word(tm, "up") == "wall" and predict_step(tm, "up") == "blocked"
    tm = tilemap(["...", ".@.", "###"], (1, 1), under="X", press={(1, 1): "down"})
    assert neighbour_word(tm, "down") == "way out (from the exit mat you stand on)" and predict_step(tm, "down") == "warp"


# --- Notes on the map: A that did nothing, the way back (made-up tile maps) -------------------

def _patch(monkeypatch, tm, dests=None):
    monkeypatch.setattr(tmod, "read_tilemap", lambda bridge, profile, mode_state=None: tm)
    monkeypatch.setattr(tmod, "warp_destinations", lambda bridge, header: dests or {})
    monkeypatch.setattr(tmod, "FieldGrid", lambda *a: SimpleNamespace(off_map_edge=lambda x, y: False))
    return SimpleNamespace(symbol=lambda name: 0)


def test_an_a_that_did_nothing_names_the_tile_in_front(monkeypatch):
    # T488: below a ledge row, an old man beyond it
    tm = tilemap(["P", "v", "@"], (0, 2), facing="up", things=(Thing(0, 0, "old man", "person"),))
    profile = _patch(monkeypatch, tm)
    assert tmod.facing_note(None, profile) == "Nothing to interact with: the tile in front of you, (0,1), is a ledge."
    tm = tilemap([".", "S", "@"], (0, 2), facing="up", signs={(0, 1): (frozenset(), frozenset())})
    profile = _patch(monkeypatch, tm)
    assert tmod.facing_note(None, profile) == \
        "Nothing to interact with: the tile in front of you, (0,1), is a sign with nothing to read."
    tm = tilemap(["#", ",", "@"], (0, 2), facing="up")
    profile = _patch(monkeypatch, tm)
    assert tmod.facing_note(None, profile).endswith("(0,1), is tall grass.")


def test_the_way_back_through_the_door_just_used(monkeypatch):
    tm = tilemap(["#D#", ".@."], (1, 1), facing="down")
    profile = _patch(monkeypatch, tm, {(1, 0): (0, 5, 3)})
    assert tmod.way_back(None, profile, (5, 3), "Viridian City - Mart") == \
        "You are right outside the door of Viridian City - Mart: UP goes back in."
    assert tmod.way_back(None, profile, (5, 4), "Somewhere else") is None     # that door leads elsewhere
    tm = tilemap(["...", ".@.", "###"], (1, 1), under="X", press={(1, 1): "down"})
    profile = _patch(monkeypatch, tm, {(1, 1): (0, 3, 1)})
    assert tmod.way_back(None, profile, (3, 1), "Viridian City") == \
        "You are on the exit mat back to Viridian City: DOWN goes back there."


# --- On the real game ---------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


def load(adapter, state: Path):
    adapter.bridge.load_state(state)
    ex = adapter.executor
    ex.settled, ex.last_settle = False, None
    ex.forget_text_boxes()


def where(adapter):
    f, _ = adapter.executor.facts()
    return f.snapshot.x, f.snapshot.y, f.snapshot.facing, f.mode


@pytest.mark.rom
def test_rom_steps_before_a_battle_are_counted_and_turns_are_said(adapter):
    """In the grass of Route 1: the steps the feedback counts are the steps the position moved,
    and somewhere a turn alone starts a battle (``checkStandardWildEncounter`` is set at the end
    of a turn too: src/field_control_avatar.c), which the feedback says."""
    turned = steps = 0
    for start in [(7, 33), (8, 33), (6, 34), (9, 33)]:
        for first in (U, D, L, R):
            load(adapter, READER / "r1_potion.state")
            adapter.act([WalkTo(*start)])
            for i in range(8):
                x, y, facing, _ = where(adapter)
                order = [first, R, U, L, D]
                btn = next(b for b in order[i % 5:] + order if b.value.lower() != facing)
                count = 1 + (i % 3)
                r = adapter.act([Press(btn, count)])
                x2, y2, facing2, mode = where(adapter)
                if mode != "battle":
                    continue
                moved = abs(x2 - x) + abs(y2 - y)
                if moved == 0 and facing2 != facing:
                    assert r.feedback.startswith(f"Pressed {btn.value}: turned {facing2}, then a battle started"), r.feedback
                    turned += 1
                else:
                    word = act_mod._DIR_WORD[btn]
                    said = f"{moved} step " if moved == 1 else f"{moved} steps "
                    said_of = f"{moved} of {count} steps "
                    assert r.feedback.startswith((f"Moved {said}{word}", f"Moved {said_of}{word}")), r.feedback
                    assert "then a battle started" in r.feedback
                    steps += 1
                break
    assert turned >= 1 and steps >= 1


@pytest.mark.rom
def test_rom_signs_read_by_walking_into_them(adapter):
    load(adapter, STATES / "s2_pallet_outdoors.state")
    adapter.act([WalkTo(9, 12)])                              # below the town sign at (9,11)
    tm = tmod.read_tilemap(adapter.bridge, adapter.profile)
    assert predict_step(tm, "up") == "read" and "up (9,11) sign (walking into it reads it)" in render(tm)
    r = adapter.act([Press(U)])
    assert r.feedback == "Pressed UP: walked into the sign at (9,11) and read it, without moving."
    assert where(adapter)[:2] == (9, 12) and adapter.observe().dialog_text == "PALLET TOWN\nShades of your journey await!"
    r = adapter.act([Press(L, 2)])                            # the game lets the player walk away from a sign
    assert r.feedback == "Pressed LEFT: the dialog closed and you can move, then moved 1 of 2 steps left."
    adapter.act([WalkTo(10, 11)])                             # beside it: pressing toward it only bumps
    tm = tmod.read_tilemap(adapter.bridge, adapter.profile)
    assert predict_step(tm, "left") == "blocked" and "left (9,11) sign (blocked; A reads it)" in render(tm)
    r = adapter.act([Press(L)])
    assert r.blocked_note == ("A sign is in the way at (9,11): signs cannot be walked onto. "
                              'You have read it: "PALLET TOWN Shades of your journey await!".')
    r = adapter.act([Press(A)])
    assert r.feedback == "Pressed A: a dialog opened."


@pytest.mark.rom
def test_rom_the_pokemon_center_sign_is_read_from_below_only(adapter):
    load(adapter, STATES / "s5_viridian_pokedex.state")
    tm = tmod.read_tilemap(adapter.bridge, adapter.profile)
    assert "sign (24,26) read from below, sign (25,26) read from below" in render(tm)
    adapter.act([WalkTo(24, 27)])
    r = adapter.act([Press(U)], auto_advance_text=True)
    assert r.feedback.startswith("Pressed UP: walked into the sign at (24,26) and read it, without moving.")


@pytest.mark.rom
def test_rom_the_door_just_left_and_the_place_just_left(adapter):
    load(adapter, STATES / "s5_viridian_pokedex.state")      # two tiles below the Pokémon Center door
    r = adapter.act([Press(U, 2)])
    assert r.feedback == "Moved 1 step up, then entered Viridian City - Pokémon Center 1F."
    assert r.blocked_note == "You are on the exit mat back to Viridian City: DOWN goes back there."
    r = adapter.act([Press(D)])
    assert r.feedback == "Pressed DOWN: entered Viridian City, the place you just left."
    assert r.blocked_note == "You are right outside the door of Viridian City - Pokémon Center 1F: UP goes back in."
    assert where(adapter)[:2] == (26, 27)
    r = adapter.act([Press(D)])                               # moved on: nothing more to say
    assert r.blocked_note is None
    r = adapter.act([Press(U, 3)])
    assert r.feedback == ("Moved 1 of 3 steps up, then entered Viridian City - Pokémon Center 1F, "
                          "the place you just left.")


@pytest.mark.rom
def test_rom_the_mart_door_in_a_real_mid_game_state(adapter):
    load(adapter, PLACES / "viridian_run.state")
    adapter.act([WalkTo(36, 19)])                             # into the Mart
    r = adapter.act([Press(D)])
    assert r.feedback == "Pressed DOWN: entered Viridian City, the place you just left."
    assert r.blocked_note == "You are right outside the door of Viridian City - Mart: UP goes back in."


@pytest.mark.rom
def test_rom_an_a_that_did_nothing_at_a_ledge(adapter):
    """T488: the old man is two tiles up, past a ledge."""
    load(adapter, PLACES / "viridian_run.state")
    adapter.act([WalkTo(34, 13)])
    adapter.act([Press(U)])
    r = adapter.act([Press(A)])
    assert r.feedback == "Nothing changed after A."
    assert r.blocked_note == "Nothing to interact with: the tile in front of you, (34,12), is a ledge."
    tm = tmod.read_tilemap(adapter.bridge, adapter.profile)
    assert tm.at(34, 12) == "v" and tm.at(34, 11) == "P"


@pytest.mark.rom
def test_rom_an_object_can_be_checked(adapter):
    load(adapter, STATES / "s3_lab_starter_chosen.state")
    adapter.act([WalkTo(8, 5)])
    r = adapter.act([Press(U)])
    assert r.blocked_note == "An object (item ball) is in the way at (8,4): face it and press A to check it."
    r = adapter.act([Press(A)])
    assert r.feedback == "Pressed A: a dialog opened."


@pytest.mark.rom
def test_rom_a_step_over_the_edge(adapter):
    load(adapter, READER / "viridian_pokedex.state")
    r = adapter.act([Press(D, 4)])
    assert r.feedback == "Moved 1 of 4 steps down, crossing into Route 1."
    r = adapter.act([Press(U, 2)])
    assert r.feedback == "Moved 1 of 2 steps up, crossing into Viridian City, the place you just left."


# --- WP7.11: the A note agrees with "Next to you", a walk passing a sign, walk counts, signs of
# --- the next place -----------------------------------------------------------------------

def test_the_a_note_agrees_with_next_to_you(monkeypatch):
    """Wherever the "Next to you" line says a press of the facing direction uses the tile (leaves
    by the mat underfoot, walks in a door, steps onto stairs, jumps a ledge, reads a sign by walking
    into it), the note after an A that did nothing says so too, with the press."""
    uses = {"ledge (jump over it)": "to jump over it", "door (walk in)": "to walk in",
            "stairs or entrance": "to step onto it", "sign (walking into it reads it)": "into it does"}
    walk_only = (SIGN_WALK_DEFAULT, frozenset())          # read by walking into it, A does nothing
    for cell in ".#,~vD^<>EXSCPO":
        for direction, (dx, dy) in tmod.DIRECTIONS.items():
            rows = [list("...") for _ in range(3)]
            rows[1 + dy][1 + dx] = cell
            rows[1][1] = "@"
            target = (1 + dx, 1 + dy)
            tm = tilemap(["".join(r) for r in rows], (1, 1), facing=direction,
                         press={target: "down"} if cell == "X" else {},
                         things=(Thing(*target, "boy", "person"),) if cell in "PO" else (),
                         signs={target: walk_only} if cell == "S" else {})
            word = neighbour_word(tm, direction)
            note = tmod.facing_note(None, _patch(monkeypatch, tm))
            assert note.startswith("Nothing to interact with: "), (cell, direction, note)
            if word in uses:
                assert uses[word] in note and direction.upper() in note, (cell, direction, word, note)
            elif cell == "X":       # its legend's words (WP8.59)
                assert "stand on it and press DOWN" in note, (cell, direction, word, note)
            else:
                assert "press" not in note, (cell, direction, word, note)
    # T2152: on the exit mat (30,62) of Viridian Forest, facing its way out
    tm = tilemap(["...", ".@.", "###"], (1, 1), facing="down", under="X", press={(1, 1): "down"})
    assert neighbour_word(tm, "down") == "way out (from the exit mat you stand on)"
    assert tmod.facing_note(None, _patch(monkeypatch, tm)) == (
        "Nothing to interact with: you stand on an exit mat, and the tile in front of you, (1,2), is the way out: "
        "press DOWN to leave (A is not needed).")
    tm = tilemap(["...", ".@.", "..."], (1, 1), facing="up", walls=frozenset({((1, 0), (1, 1))}))
    assert neighbour_word(tm, "up") == "wall"
    assert tmod.facing_note(None, _patch(monkeypatch, tm)) == \
        "Nothing to interact with: a wall stands between you and the tile in front of you, (1,0)."


def test_signs_nothing_reads_say_why():
    """A sign past the map's edge belongs to the next place; one on this map with no bg event has
    nothing to read. Both used to be "cannot be read"."""
    none = (frozenset(), frozenset())
    tm = tilemap(["...", ".@.", ".S."], (1, 1), signs={(1, 2): none}, beyond=frozenset({(1, 2)}))
    text = render(tm)
    assert "On screen: sign (1,2) in the next place, read it from there\n" in text
    assert "down (1,2) sign (blocked; read it from the next place)" in text
    assert tmod._sign_clause(tm, (1, 2), "above") == " It belongs to the next place: read it from there."
    tm = tilemap(["...", ".@.", ".S."], (1, 1), signs={(1, 2): none})
    text = render(tm)
    assert "On screen: sign (1,2) with nothing to read\n" in text and "down (1,2) sign (blocked; nothing to read)" in text
    assert tmod._sign_clause(tm, (1, 2), "above") == " It has nothing to read."


def _walk(target, records, **kw):
    w = act_mod.WalkRun(0, 0, target, records=records, **kw)
    w.end = (records[-1].after.snapshot.x, records[-1].after.snapshot.y) if records else None
    return w


def test_a_walk_that_passed_a_sign_says_so():
    # T2150: heading left past the sign at (39,59), the step down to (39,58) left the player facing it
    r = rec(0, D, 0, facts(39, 57, "down"), facts(39, 58, "down", DIALOG), sign=(39, 59))
    w = _walk((30, 62), [r], ended="stopped", event="mode_changed", steps=46, planned=59, kind="warp")
    assert act_mod._walk_phrase(w) == ("walked 46 of 59 steps toward (30,62), then a step down brought you face to face "
                                       "with the sign at (39,59), and the game opened it")
    # the turn toward a sign at the end of a walk to it reads it without a step: as before
    r = rec(0, U, 0, facts(9, 12, "left"), facts(9, 12, "up", DIALOG), sign=(9, 11))
    w = _walk((9, 11), [r], ended="arrived", event="mode_changed", steps=3, planned=3, kind="beside", stand=(9, 12))
    assert act_mod._walk_phrase(w) == "walked 3 steps to (9,12), next to (9,11), then walked into the sign at (9,11) and read it"


def test_the_press_through_an_exit_is_not_a_step():
    out = facts(5, 52, "down", where=(3, 20), location="Route 2")
    r = rec(0, D, 0, facts(7, 10, "down", where=(23, 0)), out, stop="map_changed")
    w = _walk((7, 10), [r], ended="arrived", event="map_changed", steps=0, planned=0, kind="warp")
    assert act_mod._walk_phrase(w) == "went through (7,10), then entered Route 2"
    go = act_mod.GoRun(0, 0, (7, 10), place="Route 2", outcome="go", goal="Route 2", toward="Route 2",
                       entered="Route 2", reached=True, ended="arrived", steps=0, records=[r])
    assert act_mod._go_phrase(go) == "entered Route 2"
    go.steps = 8
    assert act_mod._go_phrase(go) == "walked 8 steps and entered Route 2"


def _sign_terrain(rows):
    """``TextTerrain`` whose ``S`` tiles open when a step ends below or above them."""
    from tests.test_pathfind import TextTerrain

    class SignTerrain(TextTerrain):
        def walk_in_sign(self, tile, side, level):
            x, y = tile
            return self.inside(x, y) and self.rows[y][x] == "S" and side in ("below", "above")
    return SignTerrain(rows)


def test_the_planner_does_not_end_a_step_facing_a_sign_it_can_avoid():
    """Pallet Town in small: from (1,3) to (0,1) the old tie-break went UP, UP (facing the sign at
    (1,0), which opens) then LEFT; the walk of the same length that never faces it wins now. A
    walk to the tile below the sign still goes there, and no walk gets longer."""
    from harness.gen3 import pathfind
    from tests.test_pathfind import TextTerrain
    rows = ["#S#.",
            "....",
            "....",
            ".@.."]
    old = pathfind.plan(TextTerrain(rows), (1, 3), 3, (0, 1))
    new = pathfind.plan(_sign_terrain(rows), (1, 3), 3, (0, 1))
    assert "".join(s.direction[0].upper() for s in old.steps) == "UUL"
    assert len(new.steps) == 3 and (1, 1) not in [s.to for s in new.steps]
    assert len(pathfind.plan(_sign_terrain(rows), (1, 3), 3, (1, 1)).steps) == 2


@pytest.mark.rom
def test_rom_the_a_note_on_the_forest_exit_mat(adapter):
    """T2152: on the exit mat (30,62) of Viridian Forest, facing down, an A that did nothing
    (``forest_run.state`` is turn 2150 of the Nov 29 run, at (39,58))."""
    load(adapter, PLACES / "forest_run.state")
    r = adapter.act([WalkTo(30, 61)])
    assert r.feedback == "Walked 12 steps to (30,61)."
    r = adapter.act([Press(D), Press(A)])
    assert r.feedback == "Moved 1 step down, then nothing changed."
    assert r.blocked_note == ("Nothing to interact with: you stand on an exit mat, and the tile in front of you, "
                              "(30,63), is the way out: press DOWN to leave (A is not needed).")
    tm = tmod.read_tilemap(adapter.bridge, adapter.profile)
    assert "down (30,63) way out (from the exit mat you stand on)" in render(tm)
    # T2154: through the gatehouse, eight tiles and the mat (the walk used to say 9 steps)
    r = adapter.act([Press(D)])
    assert r.feedback == "Pressed DOWN: entered Route 2 - Viridian Forest South Entrance."
    r = adapter.act([WalkTo(7, 10)])
    assert r.feedback == "Walked 8 steps to the exit at (7,10) and went through it into Route 2."
    assert r.details["walks"][0]["steps"] == 8 and r.details["walks"][0]["presses"] == 9


@pytest.mark.rom
def test_rom_a_walk_past_the_pallet_sign(adapter, monkeypatch):
    """The planner goes round the step that faces the town sign (9,11); with the old tie-break
    (``walk_in_sign`` off) that step opens it, and the feedback says how."""
    from harness.gen3 import pathfind

    def from_below():
        load(adapter, STATES / "s2_pallet_outdoors.state")
        adapter.act([WalkTo(9, 14)])
        assert where(adapter)[:2] == (9, 14)

    from_below()
    r = adapter.act([WalkTo(8, 12)])
    assert r.feedback == "Walked 3 steps to (8,12)." and r.details["walks"][0]["paths"] == ["ULU"]
    from_below()
    r = adapter.act([WalkTo(9, 12)])                          # to the tile below it: unavoidable
    assert r.feedback == ("Walked 2 steps to (9,12), then a step up brought you face to face with the sign at (9,11), "
                          "and the game opened it.")
    from_below()
    monkeypatch.setattr(pathfind.GridTerrain, "walk_in_sign", lambda self, tile, side, level: False)
    r = adapter.act([WalkTo(8, 12)])
    assert r.details["walks"][0]["paths"] == ["UUL"]
    assert r.feedback == ("Walked 2 of 3 steps toward (8,12), then a step up brought you face to face with the sign at (9,11), "
                          "and the game opened it.")


@pytest.mark.rom
def test_rom_the_route_2_sign_belongs_to_viridian_city(adapter):
    """T1973, T1976: Route 2 shows a sign at (11,81), two tiles past its south edge (Route 2 is 80
    tall). It is Viridian City's TRAINER TIPS sign at (23,1): Route 2 has no bg event there, and the
    game reads it once the player is in Viridian City."""
    load(adapter, PLACES / "viridian_run.state")
    adapter.act([WalkTo(23, 0)])
    assert where(adapter)[:2] == (23, 0)
    r = adapter.act([Press(U)])
    assert r.feedback == "Moved 1 step up, crossing into Route 2 (south-west part)."     # parts: WP7.55
    tm = tmod.read_tilemap(adapter.bridge, adapter.profile)
    assert tm.beyond == frozenset({(11, 81)})
    assert "sign (11,81) in the next place, read it from there" in render(tm)
    r = adapter.act([Press(D)])                               # back into Viridian City, facing it: it opens
    assert r.feedback.startswith("Moved 1 step down, crossing into Viridian City")
    assert where(adapter)[:2] == (23, 0) and adapter.observe().dialog_text.startswith("TRAINER TIPS")
    adapter.act([Press(A)], auto_advance_text=True)
    r = adapter.act([Press(A)])
    assert r.feedback == "Pressed A: a dialog opened."
    tm = tmod.read_tilemap(adapter.bridge, adapter.profile)
    assert "sign (23,1)" in render(tm) and not tm.beyond
