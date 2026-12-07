"""WP8.49: fixes to the claim's test (``claim_test``, WP8.43) from an adversarial review, each reproduced first.

A. Only claims the prompt can show are offered: a side goal or a place note kept in a memory saved while
   ``side_goals`` / ``place_notes`` were on is not offered after a resume with them off, and an open offer
   restored from ``.loop.json`` for such a claim is ended.
B. The test stands where an unused exit is used from and never goes through it: the walk onto an exit mat or
   side stairs ends before the press that warps (on the real game: the bedroom's stairs, the house's mat).
C. Only a claim line as the harness writes it is taken off what the model writes: "Route 4 (Tested on turn 7)
   check the east door" is kept whole, in a write and after a resume, with ``claim_test`` off.
D. An offer, its cooldown and what a test showed are bound to the claim's identity (where it is, its key, its
   words, its place): an entry rewritten under the same name does not inherit the old result, and an open
   offer whose claim changed is ended instead of quoting the old words.
E. A side whose edge line was mostly on screen (WP7.31) is not "never on screen" in the player's own place,
   as it was not in another place.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.claims import ClaimChecker, candidates_for_test, claim_identity, strip_claim_lines
from harness.core.interfaces import ClaimTest, Scenario, WalkTo
from harness.core.loop import ResumeFrom
from harness.core.memory import KnowledgeBase, clean_goal
from harness.core.reply import MemoryWrite
from tests.test_knowledge_loop import kb_reply
from tests.test_wp843 import HELP, LEFT, OFFER, STAY, TEST, TestingCorridor, _recs, _run, _turns

ROOT = Path(__file__).resolve().parent.parent
STATES = ROOT / "states" / "firered"

SIDE = "The corridor east is blocked by a rock"
NOTE = "The corridor is a dead end past here"
BOTH = dict(HELP, side_goals=True, place_notes=True)
NEITHER = dict(HELP, side_goals=False, place_notes=False)


# --- A: only what the switches show ------------------------------------------------------------------

def test_candidates_leave_out_side_goals_and_notes_whose_switch_is_off():
    kb = KnowledgeBase(max_entries=20, entry_tokens=200)
    kb.apply(["Talk to Oak"], [], turn=1, place="Route 4", side_goals=["Route 4 is blocked"])
    kb.add_place_note("Route 4", "Route 4 is blocked east of here.", turn=2)
    on = candidates_for_test(kb, "Route 4")
    assert [c.where for c in on] == ["side_goal", "place_note"]
    assert candidates_for_test(kb, "Route 4", side_goals=False, place_notes=False) == []
    assert [c.where for c in candidates_for_test(kb, "Route 4", side_goals=False)] == ["place_note"]


def _first_trial(tmp_path, offers):
    script = [kb_reply([LEFT], side_goals=[SIDE], place_note=NOTE), STAY]
    _, _, _, trial, _ = _run(tmp_path, script, budget=4, help_=BOTH, game=TestingCorridor(offers=offers))
    cp = trial.checkpoint_path(turn=4)
    kb = KnowledgeBase.load(cp.with_name(cp.name + ".knowledge.json"), 50, 200)
    assert kb.side_goals == (SIDE,) and [n.text for n in kb.place_notes("Corridor")] == [NOTE]
    return trial, cp


def test_a_resume_with_side_goals_and_place_notes_off_offers_neither(tmp_path):
    _, cp = _first_trial(tmp_path / "a", offers=False)         # no offer made before the checkpoint
    game = TestingCorridor()
    _, game, model, second, _ = _run(tmp_path / "a", [STAY], budget=12, trial_no=2, help_=NEITHER, game=game,
                                     resume=ResumeFrom(cp, 4, 0, True))
    assert not any(OFFER in t for t in _turns(model))
    assert SIDE not in " ".join(game.asked) and NOTE not in " ".join(game.asked)
    assert not any(SIDE in t or NOTE in t for t in _turns(model))
    # the same resume with both switches on offers the side goal (the control)
    _, game, model, _, _ = _run(tmp_path / "a", [STAY], budget=12, trial_no=3, help_=BOTH, game=TestingCorridor(),
                                resume=ResumeFrom(cp, 4, 0, True))
    assert any(f'Your side goal says "{SIDE}"' in t for t in _turns(model))


def test_an_open_offer_restored_for_a_claim_the_switches_now_hide_is_ended(tmp_path):
    trial, cp = _first_trial(tmp_path / "b", offers=True)
    offer = json.loads(cp.with_name(cp.name + ".loop.json").read_text())["claim_test"]["offer"]
    assert offer["where"] == "side_goal" and offer["claim"] == SIDE
    _, _, model, second, _ = _run(tmp_path / "b", [STAY], budget=2, trial_no=2, help_=NEITHER,
                                  resume=ResumeFrom(cp, 4, 0, True))
    assert not any(OFFER in t or SIDE in t for t in _turns(model))
    assert _recs(second)[0].extra["claim_test"]["closed"] == "claim_changed"
    _, _, model, _, _ = _run(tmp_path / "b", [STAY], budget=2, trial_no=3, help_=BOTH,
                             resume=ResumeFrom(cp, 4, 0, True))
    assert [OFFER in t for t in _turns(model)] == [True, False]   # with the switches on it is still open


# --- C: only a line the harness wrote is taken off ----------------------------------------------------

ODD = "Route 4 (Tested on turn 7) check the east door"


def test_words_that_only_look_like_a_verdict_are_kept():
    assert clean_goal(ODD) == ODD
    assert clean_goal("Visit the shop (by ways you have used before) then rest") == \
        "Visit the shop (by ways you have used before) then rest"
    assert clean_goal("Go north (what the game shows about this is under goal 1 later) ok") == \
        "Go north (what the game shows about this is under goal 1 later) ok"
    # the lines the harness writes are still taken off
    for line in ("(Tested on turn 12: you reached the west side of X and saw new ground there.)",
                 "(The game shows ways not tried yet: In Route 4, its east side was never seen. Tested on turn 3: x.)",
                 "(What the game shows about this is under goal 1 above.)",
                 "(Nothing is left untried there as far as the game shows: X.)"):
        assert strip_claim_lines(f"Gate blocked {line}") == "Gate blocked"
    kb = KnowledgeBase(max_entries=20, entry_tokens=200)
    kb.apply([ODD], [MemoryWrite("door", ODD)], turn=1, place="Route 4")
    kb.add_place_note("Route 4", ODD, turn=2)
    assert kb.goals == (ODD,) and kb.entries[0].text == ODD and kb.place_notes("Route 4")[0].text == ODD


def test_a_goal_that_holds_the_words_survives_a_write_and_a_resume_with_the_switch_off(tmp_path):
    off = dict(BOTH, claim_test=False)
    _, _, model, trial, _ = _run(tmp_path, [kb_reply([LEFT], goals=[ODD]), STAY], budget=4, help_=off)
    assert ODD in _turns(model)[1]
    cp = trial.checkpoint_path(turn=4)
    assert KnowledgeBase.load(cp.with_name(cp.name + ".knowledge.json"), 50, 200).goals == (ODD,)
    _, _, model, _, _ = _run(tmp_path, [STAY], budget=1, trial_no=2, help_=off, resume=ResumeFrom(cp, 4, 0, True))
    assert ODD in _turns(model)[0]


# --- D: bound to the claim's identity -----------------------------------------------------------------

def test_a_verdict_is_shown_only_under_the_claim_it_was_found_for():
    class Ask:
        def __call__(self, text, written=None, about=None):
            return {"places": ["Mt. Moon"], "clauses": [{"kind": "open", "place": "Mt. Moon",
                                                         "text": "In Mt. Moon, its west side was never seen."}]}

    old = "exit: Mt. Moon has no exit to Cerulean"
    new = "exit: Route 25 is blocked"
    verdict = {claim_identity("entry", "exit", old, "Mt. Moon - 1F"): "Tested on turn 7: you reached it."}
    chk = ClaimChecker(Ask(), show=True, verdicts=dict(verdict))
    assert "Tested on turn 7" in chk.line_for(chk.check("entry", "exit", old, "Mt. Moon - 1F"), "exit")
    for text, place in ((new, "Mt. Moon - 1F"), (old, "Route 25")):     # other words, or another place
        chk = ClaimChecker(Ask(), show=True, verdicts=dict(verdict))
        assert "Tested" not in chk.line_for(chk.check("entry", "exit", text, place), "exit")


DEAD = "The corridor is a dead end"
OTHER = "The corridor is impassable at x=0"


def _remember(text):
    return kb_reply([LEFT], remember=[{"name": "exit", "text": text}])


def test_an_entry_rewritten_under_its_name_does_not_inherit_the_old_test(tmp_path):
    # control: the entry kept, its test's result shown under it after the test
    _, _, model, trial, _ = _run(tmp_path / "kept", [_remember(DEAD), STAY, STAY, TEST, STAY], budget=7)
    assert _recs(trial)[2].extra["claim_test"]["claim"] == {"in": "entry", "key": "exit", "text": DEAD}
    assert f"exit: {DEAD}" in _turns(model)[4] and "Tested on turn 4" in _turns(model)[4]
    # the entry rewritten with another claim in the reply that sent the test: no result under it
    test_and_rewrite = kb_reply([{"test": 1}], remember=[{"name": "exit", "text": OTHER}])
    _, _, model, trial, _ = _run(tmp_path / "new", [_remember(DEAD), STAY, STAY, test_and_rewrite, STAY], budget=7)
    assert _recs(trial)[3].extra["claim_test"]["outcome"] == "arrived"
    assert f"exit: {OTHER}" in _turns(model)[4] and "Tested on turn 4" not in _turns(model)[4]


def test_an_open_offer_whose_entry_changed_is_ended_not_quoted_from_its_old_words(tmp_path):
    _, _, model, trial, _ = _run(tmp_path, [_remember(DEAD), STAY, _remember(OTHER), STAY], budget=5)
    recs = _recs(trial)
    assert recs[2].extra["claim_test"]["made"] and f'"exit" says "{DEAD}"' in _turns(model)[2]
    assert recs[3].extra["claim_test"]["closed"] == "claim_changed"
    assert not any(f'says "{DEAD}"' in t for t in _turns(model)[3:])


# --- E: a side seen but for its corners ------------------------------------------------------------

def test_a_side_seen_but_for_its_corners_is_not_offered_as_never_on_screen():
    """The Dec 1 12B game at turn 150 (``tests/fixtures/target/gemma12_names_turn150``): the player had crossed
    Pallet Town's north edge into Route 1 and back; 15 corner tiles of the north were left. Before WP8.49 the
    offer read "the north side of Pallet Town has never been on screen"."""
    from harness.gen3 import claimtest
    from harness.gen3.explore import SIDES, _edge_seen
    from tests.test_target import _Reach
    from tests.test_target_corners import _memory

    ex = _memory("gemma12_names_turn150")
    m = ex.maps["3.0"]
    assert all(_edge_seen(m, s) for s in SIDES)
    assert any(e.kind == "edge" and e.direction == "up" and e.used for e in m.exits.values())
    ways = _Reach(m.reach, (12, 0))
    assert claimtest._local(ex, m, (12, 0), ways) is None
    offer = claimtest.offer(ex, "3.0", (12, 0), ways, "Pallet Town is a dead end", written="Pallet Town")
    assert offer is None or "never been on screen" not in offer["what"]


# --- B: on the real game: up to an exit, never through it ---------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _where(a):
    s = a._reading[0].snapshot
    return a.observe().location, (s.x, s.y)


@pytest.mark.rom
def test_rom_a_test_of_side_stairs_and_an_exit_mat_stops_on_them_and_stays_in_the_place(bridge):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.start(Scenario("s1", "s1", STATES / "s1_bedroom.state", None, 10), 0)
    here = a.observe().location
    assert here == "Pallet Town - your house 2F"
    offer = a.claim_test_offer(f"{here} is a dead end", written=here, about=here)
    assert offer["what"] == "the stairs at (10,2) in Pallet Town - your house 2F has never been used"
    assert offer["target"]["kind"] == "exit" and offer["target"]["ident"] == [10, 2]
    r = a.act([ClaimTest()], auto_advance_text=True, claim_test=offer["target"])
    # before WP8.49: "walked 8 steps to the stairs at (10,2) and went through it into Pallet Town - your house 1F"
    assert r.stop_event is None and r.claim_test["outcome"] == "arrived" and r.claim_test["entered"] == []
    assert _where(a) == (here, (10, 2))
    assert "went through" not in r.feedback
    # down the stairs by a walk_to of the model's, then the house's exit mat
    a.act([WalkTo(10, 2)], auto_advance_text=True)
    below = a.observe().location
    assert below == "Pallet Town - your house 1F"
    for _ in range(4):
        a.observe()                      # the offer is judged from the walks the last observe read
        offer = a.claim_test_offer(f"{below} is a dead end", written=below, about=below)
        assert offer is not None
        if offer["target"]["kind"] == "exit":
            break
        a.act([ClaimTest()], auto_advance_text=True, claim_test=offer["target"])   # its sides first
    assert offer["what"] == "the exit mat at (4,8) in Pallet Town - your house 1F has never been used"
    r = a.act([ClaimTest()], auto_advance_text=True, claim_test=offer["target"])
    assert r.stop_event is None and r.claim_test["outcome"] == "arrived" and r.claim_test["entered"] == []
    assert _where(a) == (below, (4, 8))
    last = r.details["walks"][-1]        # the planned press DOWN off the mat is left out of the walk
    assert last["kind"] == "arrive" and last["end"] == [4, 8] and last["paths"] == ["DDDDDLLLLL"]
