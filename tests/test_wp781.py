"""WP7.81: the ``local_ledger`` switch (``localledger.py``): what changed in the current place on this visit, in the
exploration target and the untried list.

The ROM tests resume the fixtures of ``tests/test_wp779.py``: the Luna game of Dec 13, 2026."""
import dataclasses
import json

import pytest

from harness.core.config import ConfigError, HelpConfig
from harness.gen3.explore import TARGET_ACTS, Exit, Explorer, Target
from harness.gen3.goal_menu import target_candidate, untried_candidates
from harness.gen3.lefthere import LeftHere
from harness.gen3.localledger import LEDGER_ACTS
from harness.gen3.pathfind import Distances
from tests.test_loop import RIGHT, CorridorGame, last_user_text, run_game
from tests.test_pathfind import TextTerrain
from tests.test_target import _place
from tests.test_wp779 import _act, _resume, adapter  # noqa: F401

PUSH = ([{"walk_to": [18, 15]}, {"button": "RIGHT"}], [{"walk_to": [20, 14]}, {"button": "DOWN"}])
OPENED = ("Ground opened here 1 turn ago: (12,14..15). Within a walk now and not earlier on this visit: the stairs or "
          "entrance at (3,2) to ")

SHUT = TextTerrain(["#######D#", "#@..#...#", "#...#...#", "#.X.#...#", "#...#...#", "#########"])
OPEN = TextTerrain(["#######D#", "#@......#", "#...#...#", "#.X.#...#", "#...#...#", "#########"])


def _rows(terrain):
    return tuple(tuple(0x400 * (terrain.rows[y][x] == "#") for x in range(terrain.width)) for y in range(terrain.height))


def _hall():
    """A hall of two halves, all seen and walked, the door (7,0) used, a house's mat (2,4), a town not all seen."""
    ex = Explorer()
    hall = _place(ex, "4.1", "Hall", SHUT)
    hall.stood = {(x, y) for y, r in enumerate(SHUT.rows) for x, c in enumerate(r) if c in ".@X"}
    hall.exits = {(2, 3): Exit("mat", "down", True, "Town", None, "3.0"),
                  (7, 0): Exit("door", "up", True, "Attic", None, "4.2")}
    town = _place(ex, "3.0", "Town", SHUT, seen={(x, y) for x in range(9) for y in range(3, 6)})
    town.reach = {(x, y) for x in range(1, 4) for y in range(1, 5)}
    town.stood = set(town.reach)
    hall.visit = 5
    return ex, hall


def _read(ex, terrain, at=(1, 1), act=True):
    """One act ended at ``at``: (the plain target, the ledger's view)."""
    m = ex.maps["4.1"]
    ex.acts += act
    ways = Distances(terrain, at, 3)
    if ex.left is not None:
        ex.left = ("4.1", *at, ex.left[3])
    ex.ledger.note(m, _rows(terrain), ex.acts)
    m.reach, m.reach_visit = (m.reach if m.reach_visit == m.visit else set()) | set(ways.tiles), m.visit
    plain = ex.target("4.1", *at, ways)
    return plain, ex.ledger.view(ex, m, at, ways, plain, True)


def test_ground_opened_names_the_exit_it_gives_access_to_until_it_is_used():
    ex, hall = _hall()
    plain, view = _read(ex, SHUT)
    assert plain.kind == "elsewhere" and view is None
    plain, view = _read(ex, OPEN)
    assert plain.text.startswith("Nothing left here. In Town (")
    t = view["target"]
    assert t.text == ("Ground opened here 1 turn ago: (4,1). Within a walk now and not earlier on this visit: the door at "
                      "(7,0) to Attic, 6 steps from here to (7,1) (east of you), then walk UP into it.")
    assert view["why"] == "opened" and t.kind == "opened" and "(2,3)" not in t.text
    plain_list, shown = ex.untried_text("4.1", 1, 1), ex.untried_text("4.1", 1, 1, None, view)
    assert "Elsewhere" in plain_list and "Elsewhere" not in shown
    assert "The door at (7,0) to Attic is within a walk since ground opened here 1 turn ago." in shown
    hall.exits[(7, 0)].passes = [ex.acts + 1]              # gone through and back: the same ground is no news
    assert _read(ex, OPEN, (6, 4))[1] is None and ex.ledger.opening is None


def test_the_opening_is_of_this_visit_and_its_count_ends():
    ex, hall = _hall()
    _read(ex, SHUT)
    for i in range(LEDGER_ACTS):
        assert _read(ex, OPEN)[1]["why"] == "opened", i
    assert _read(ex, OPEN)[1] is None
    again = Explorer()
    again.merge_json(json.loads(json.dumps(ex.to_json())))
    assert again.ledger.quiet == LEDGER_ACTS and again.ledger.opening == ex.ledger.opening
    _read(ex, SHUT)                                        # shut and open once more: seen before on this visit
    assert _read(ex, OPEN)[1] is None
    hall.visit = 9                                         # another visit: what opened on the last one is not told
    assert _read(ex, OPEN)[1] is None and ex.ledger.opening is None and "ledger" not in ex.to_json()


def test_a_way_out_not_used_comes_first_and_so_does_the_ground_shut_again():
    ex, hall = _hall()
    _read(ex, SHUT)
    hall.exits[(6, 1)] = Exit("stairs", None)
    plain, view = _read(ex, OPEN)
    assert plain.kind == "exit" and view is None
    del hall.exits[(6, 1)]
    assert _read(ex, OPEN)[1]["why"] == "opened"
    ways = Distances(OPEN, (1, 1), 3)                      # Terra T17087, Silph Co. 2F: the room behind the door is new ground
    behind, before = Target("", "4.1", (6, 2), 6), Target("", "4.1", (3, 4), 5)
    assert ex.ledger.view(ex, hall, (1, 1), ways, behind, True) is None
    assert ex.ledger.view(ex, hall, (1, 1), ways, before, True)["why"] == "opened"
    assert _read(ex, SHUT)[1] is None


def test_without_an_exit_the_ground_walked_before_is_named_until_it_is_stood_on():
    ex, hall = _hall()
    del hall.exits[(7, 0)]
    wide = [TextTerrain([r[:-1].replace("D", "#") + e for r, e in zip(t.rows, ("###", "..#", "..#", "..#", "..#", "###"))]) for t in (SHUT, OPEN)]
    stairs = hall.exits
    hall = _place(ex, "4.1", "Hall", wide[0])
    hall.exits, hall.visit = stairs, 5
    hall.stood = {(x, y) for y, r in enumerate(wide[0].rows) for x, c in enumerate(r) if c in ".@X"}
    _read(ex, wide[0])
    view = _read(ex, wide[1])[1]
    assert view["target"].text == ("Ground opened here 1 turn ago: (4,1). Within a walk now and not earlier on this visit: "
                                   "ground you walked before, (5,1), 4 steps from here (east of you).")
    assert _read(ex, wide[1], (5, 1))[1] is None and ex.ledger.opening is None


def test_what_is_left_is_named_on_every_visit_for_the_ledgers_count():
    ex, hall = _hall()
    left = LeftHere(switches=(((3, 1), None, ()),), closed=(), until=None, state=1, tile=(3, 1))
    ex.left = ("4.1", 1, 1, left)
    for i in range(LEDGER_ACTS):
        plain, view = _read(ex, SHUT)
        assert (plain.kind, view is None) == (("left_here", True) if i < TARGET_ACTS else ("elsewhere", False)), i
    assert "Apart from that, nothing left here. In Town (" in plain.text
    assert view["target"].text == "Left here: the floor switch at (3,1) is not pressed."
    shown = ex.untried_text("4.1", 1, 1, None, view)
    assert "Elsewhere" in ex.untried_text("4.1", 1, 1) and "Elsewhere" not in shown and "floor switch at (3,1)" in shown
    assert _read(ex, SHUT)[1] is None
    hall.visit = 9                                         # the next visit: the plain line has it set aside for good
    plain, view = _read(ex, SHUT)
    assert plain.kind == "elsewhere" and view["why"] == "left"


def test_the_goal_menu_offers_the_exit_and_no_other_place():
    line = OPENED + "Victory Road - 2F (west part), 56 steps from here to (4,2) (north-west of you), then step LEFT onto it."
    c = target_candidate(line, "Victory Road - 1F (south part)")
    assert c["text"] == "Go through the stairs or entrance at (3,2) in Victory Road - 1F (south part) to Victory Road - 2F (west part)"
    assert c["coord"] == "(3,2)"
    ground = line[:line.index("the stairs")] + "ground you walked before, (5,1), 4 steps from here (east of you)."
    assert target_candidate(ground, "Hall")["text"] == "Go to (5,1) in Hall: ground you walked before"
    untried = "The stairs or entrance at (3,2) to Victory Road - 2F is within a walk since ground opened here 1 turn ago."
    assert untried_candidates(untried, "Victory Road - 1F") == []


def test_the_switch_needs_the_walks_and_refuses_the_explore_action():
    on = dict(local_ledger=True, exploration_map=True, pathfinder=True, ram_facts=True)
    assert HelpConfig(**on).local_ledger and not HelpConfig(preset="full").local_ledger
    for off in ("exploration_map", "pathfinder"):
        with pytest.raises(ConfigError, match="local_ledger"):
            HelpConfig(**{**on, off: False})
    with pytest.raises(ConfigError, match="local_ledger and help.explore_action"):
        HelpConfig(**on, explore_action=True, loop_detection=True)


@pytest.mark.rom
def test_rom_the_barrier_opened_names_the_stairs_behind_it(adapter, tmp_path):  # noqa: F811
    """Luna T47431: the boulder goes onto (20,16) and (12,14..15) open."""
    o = _resume(adapter, tmp_path, "vroad1f_47429")
    assert o.ledger is None
    _act(adapter, *PUSH[0])
    r, o = _act(adapter, *PUSH[1])
    assert "(12,14..15) are open now" in r.feedback
    assert o.target_text.startswith("Nothing left here. In ") and "Elsewhere" in o.untried_reach_text
    assert o.ledger["why"] == "opened" and o.ledger["target_text"].startswith(OPENED), o.ledger
    assert "Elsewhere" not in o.ledger["untried_reach_text"] + o.ledger["untried_text"]
    saved = tmp_path / "after.state"
    adapter.save_checkpoint(saved)
    adapter.resume(saved, keep_memory=True)                # a checkpoint keeps it
    assert adapter.observe().ledger["target_text"].startswith(OPENED)
    for _ in range(12):                                    # a walker that follows the line, running from wild battles
        o = adapter.observe()
        if o.mode == "battle":
            _act(adapter, {"choose": "RUN"})
        elif o.location.startswith("Victory Road - 2F"):
            break
        else:
            assert o.ledger is None or "(3,2)" in o.ledger["target_text"]
            _act(adapter, {"walk_to": [3, 2]})
    assert o.location.startswith("Victory Road - 2F")
    assert o.ledger is None or "Ground opened" not in (o.ledger["target_text"] or "")


@pytest.mark.rom
def test_rom_the_plain_texts_do_not_know_the_ledger(adapter, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr("harness.gen3.explore.NEAR_EXITS", 10 ** 6)   # WP7.89: far places named, as when written
    o = _resume(adapter, tmp_path, "vroad1f_47450")        # resumed after the opening: an older sidecar tells nothing
    assert o.ledger is None and o.target_text.startswith("Nothing left here. In Route 21 - North (")


@pytest.mark.parametrize("on", (False, True))
def test_the_loop_shows_the_ledger_only_under_the_switch_and_always_logs_it(tmp_path, on):
    ledger = {"why": "opened", "target_text": "LEDGERLINE", "untried_text": "U", "untried_reach_text": "R"}

    class Game(CorridorGame):
        def observe(self):
            return dataclasses.replace(super().observe(), explored_text="EXPLORED", target_text="PLAINLINE",
                                       untried_text="P", untried_reach_text="P", ledger=ledger if self.x else None)

    help_ = {"exploration_map": True, "pathfinder": True, "explore_target": True, "local_ledger": on}
    model, trial = run_game(tmp_path, Game(20), [RIGHT], budget=2, overrides={"help": help_})
    texts = [last_user_text(c) for c in model.calls]
    assert "PLAINLINE" in texts[0] and ("LEDGERLINE" in texts[1], "PLAINLINE" in texts[1]) == (on, not on)
    rows = [json.loads(x) for x in trial.turns_path.read_text().splitlines()]
    assert "ledger" not in rows[0]["extra"]
    assert rows[1]["extra"]["ledger"] == {"why": "opened", "shown": on, "target_text": "LEDGERLINE",
                                          "plain": {"target_text": "PLAINLINE"}}
    assert rows[1]["extra"]["target_text"] == ("LEDGERLINE" if on else "PLAINLINE")     # what the goal menu reads
