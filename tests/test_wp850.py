"""WP8.50: a claim's evidence says truthfully how an unseen side can be reached, and a claim's test is about
the place the claim is about.

Found by the audit of bench M2 (local Qwen 4, Dec 7, 2026; ``runs/bench/20261207-035629_*``, turn 4863): under
"route_4_east_blocked_confirmed" the ``claim_check`` line said "(The game shows ways not tried yet: In Route 4,
its east side was never seen (you are there now).)" on 85 to 209 prompts a trial while the player stood in
Route 4's west half, which shares no ground with the east half, and the explored text of the same prompt said
"Not seen yet: how far this place goes to the east (no way found from here)". The model wrote "let me try
exploring the eastern part". Now each unseen side says whether a walk brings it into view.

Second: ``claim_test`` offered tests of places the claim does not make its claim about: "route_2_north_exit:
Route 2 north part ... dead end - only exits are south to Viridian Forest ..." against Viridian Forest's west
side (turn 4909 of ``20261207-063156_*``), and notes on Mt. Moon B2F's south part against the middle part's
west side.

Fixtures (``tests/fixtures/wp850/``): two M2 checkpoints at turn 4950, in Route 4's east half
(``20261207-060349_*``) and in Route 2 (``20261207-063156_*``); the Route 4 west case is driven by go_to from
the M2 start (``tests/fixtures/wp843/m2_moon_memory.state``), as the model went at turns 4855 to 4857.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.claims import EVIDENCE_OPEN, ClaimChecker
from harness.core.interfaces import GoTo

FIX = Path(__file__).resolve().parent / "fixtures" / "wp850"
M2 = Path(__file__).resolve().parent / "fixtures" / "wp843" / "m2_moon_memory.state"

EAST = ("route_4_east_blocked_confirmed: Cannot move right past x=20-21 in the y=5-14 range. Multiple attempts "
        "confirmed blocks at (21,6), (21,9), (21,10), (22,10). Need to find a path around this cluster via north or "
        "south.")
ROUTE_2 = ("route_2_north_exit: Route 2 north part has NO untried exit toward Cerulean. It's a dead end - only exits "
           "are south to Viridian Forest and north to Pewter City. The east path at (11,13) needs Cut.")


# --- which places a claim is about (no ROM) ---------------------------------------------------------------

def _memory(*names):
    from harness.gen3.claims import _subjects
    ex = SimpleNamespace(maps={str(i): SimpleNamespace(name=n, key=str(i)) for i, n in enumerate(names)})
    return ex, _subjects


def test_places_named_as_where_a_way_goes_or_after_only_are_not_what_a_claim_is_about():
    ex, subjects = _memory("Route 2", "Viridian Forest", "Pewter City", "Cerulean City", "Route 4",
                           "Mt. Moon - 1F", "Mt. Moon - B2F", "Route 22", "Route 23", "Viridian City")
    assert subjects(ex, ROUTE_2) == {"Route 2"}
    assert subjects(ex, "Route 4 confirmed: no north exit exists. Only exits are Mt. Moon (south), Pokémon "
                        "Center, and Route 3 (south).") == {"Route 4"}
    assert subjects(ex, "all_paths_to_cerulean_blocked: Confirmed dead ends: Route 2 north needs Cut (tree at "
                        "11,13), Mt. Moon has no Cerulean exit, Route 4 east blocked at x=20-21.") == {
        "Route 2", "Mt. Moon", "Route 4"}
    # a later sentence makes its own claim about a place the first lists as a way that is
    assert subjects(ex, "route_22_dead_end: Route 22 only connects Viridian City (east) to Route 23 (west). Route 23 "
                        "north is blocked by policeman needing Cascade Badge.") == {"Route 22", "Route 23"}
    # " - " inside a label does not end a sentence
    assert subjects(ex, "Mt. Moon - B2F has no exit") == {"Mt. Moon - B2F"}


# --- the game (ROM) ----------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, path):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.resume(path)
    a.observe()
    return a


def _line(adapter, text, written=None, about=None):
    chk = ClaimChecker(adapter.claim_evidence, show=True)
    return chk.line_for(chk.check("entry", "x", text, written=written, about=about), "x")


def _not_seen(adapter):
    return [l for l in (adapter.last_reach_texts[0] or "").splitlines() if l.startswith("Not seen yet")]


@pytest.mark.rom
def test_rom_route_4_east_from_its_west_half_and_from_pewter_city(bridge):
    a = _adapter(bridge, M2)
    assert a.observe().location == "Pewter City"
    # another place: judged from what the planner reached there on the latest visit (before: "... was never
    # seen (last there 34 turns ago).")
    assert _line(a, EAST, written="Route 4") == (
        f"({EVIDENCE_OPEN}: In Route 4, its east side was never seen, with no way found from the ground you "
        "reached there (last there 34 turns ago).)")
    for _ in range(3):
        a.act([GoTo("Route 4")], auto_advance_text=True)
    assert a.observe().location == "Route 4"
    s = a._reading[0].snapshot
    assert (s.x, s.y) == (11, 19)                  # Route 4's west half, as at turn 4863
    assert _not_seen(a) == ["Not seen yet: how far this place goes to the east (beyond anything a walk reaches here)."]
    # before: "(The game shows ways not tried yet: In Route 4, its east side was never seen (you are there now).)"
    assert _line(a, EAST, written="Route 4") == (
        f"({EVIDENCE_OPEN}: In Route 4, its east side was never seen, with no way found from here "
        "(you are there now).)")
    # no test is ever offered toward that side
    assert a.claim_test_offer(EAST, written="Route 4") is None
    assert a.claim_test_offer("Route 4 east needs Cut", written="Route 4") is None


@pytest.mark.rom
def test_rom_route_4_east_from_its_east_half_is_in_view(bridge):
    """Out of Mt. Moon in Route 4's east half the explored text says "Not seen yet: how far this place goes to the
    east." with no mark, and so does the line."""
    a = _adapter(bridge, FIX / "m2_route4_east_turn4950.state")
    assert _not_seen(a) == ["Not seen yet: how far this place goes to the east."]
    assert _line(a, EAST, written="Route 4") == (
        f"({EVIDENCE_OPEN}: In Route 4, its east side was never seen, and a walk from here brings it into view "
        "(you are there now).)")


@pytest.mark.rom
def test_rom_a_side_another_part_shows_names_that_part(bridge):
    """Turn 5000 of the long Qwen 4 game (``tests/fixtures/wp838``): Mt. Moon B2F's south comes into view only from
    its middle part; its west from no part known."""
    a = _adapter(bridge, Path(__file__).resolve().parent / "fixtures" / "wp838" / "qwen4_turn5000.state")
    assert _line(a, "mt_moon_no_cerulean_exit: Mt. Moon has no direct exit to Cerulean City.") == (
        f"({EVIDENCE_OPEN}: In Mt. Moon - B2F, its south side was never seen, but it comes into view from the middle "
        "part, which is 12 exits away by ways you have used; its west side was never seen, with no way found from the "
        "ground you reached there (last there 1218 turns ago).)")


def _old_offer(adapter, text, written=None, about=None):
    """``claim_test_offer`` as it chose places and parts before WP8.50."""
    from harness.gen3 import claims, claimtest, parts
    saved = claimtest.claim_places, claimtest._claim_parts
    claimtest.claim_places = lambda *a, subjects_only=False, **k: claims.claim_places(*a, **k)
    claimtest._claim_parts = lambda ex, o, t, ab: parts.units(ex, o)
    try:
        return adapter.claim_test_offer(text, written=written, about=about)
    finally:
        claimtest.claim_places, claimtest._claim_parts = saved


@pytest.mark.rom
def test_rom_a_test_is_offered_only_for_the_place_and_part_a_claim_is_about(bridge):
    """From Route 2 at turn 4950 of ``20261207-063156_*``: the old choice tested claims about Route 4 and about
    B2F's south part against B2F's middle part, and a claim about Route 22 not at all."""
    from harness.gen3 import claims
    a = _adapter(bridge, FIX / "m2_route2_turn4950.state")
    assert a.observe().location.startswith("Route 2")
    ex = a.explorer
    assert [n for n, _ in claims.claim_places(ex, None, ROUTE_2, "Route 2", subjects_only=True)] == ["Route 2"]
    assert [n for n, _ in claims.claim_places(ex, None, ROUTE_2, "Route 2")] == ["Route 2", "Viridian Forest"]
    middle = "Mt. Moon - B2F (middle part)"
    cases = [
        ("B2F south part is bounded by an unreachable ledge down at y=34; the only exit is the stairs at (17,31) "
         "to B1F.", "Mt. Moon - B2F", "Mt. Moon - B2F"),
        ("team_rocket_grunt_moon_b2f_south: A Team Rocket Grunt at (18,27) in Mt. Moon B2F south part blocks the "
         "way; cannot pass.", "Mt. Moon - B2F", None),
        ("Route 4 confirmed: no north exit exists. Only exits are Mt. Moon (south), Pokémon Center, and Route 3 "
         "(south).", "Route 4", "Route 4"),
    ]
    for text, written, about in cases:
        old = _old_offer(a, text, written, about)
        assert old is not None and old["target"]["place"] == middle, text
        assert a.claim_test_offer(text, written=written, about=about) is None, text
    # a claim that names B2F as a whole is still tested there
    whole = a.claim_test_offer("Mt. Moon has no Cerulean exit", written="Route 2")
    assert whole is not None and whole["target"]["place"] == middle
    # a place a later sentence makes its claim about is one (from Viridian Forest at turn 4900 the test went to
    # Route 23's north; from here Route 23 is too many exits away to be offered)
    text = ("route_22_dead_end: Route 22 only connects Viridian City (east) to Route 23 (west). Route 23 north is "
            "blocked by policeman needing Cascade Badge. Cycling between these wastes turns.")
    assert [n for n, _ in claims.claim_places(ex, None, text, "Route 22", subjects_only=True)] == ["Route 22", "Route 23"]
    assert [n for n, _ in claims.claim_places(ex, None, text, "Route 22")] == ["Route 22", "Viridian City"]
