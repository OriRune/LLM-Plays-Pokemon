"""WP7.45: ``go_to`` the plain name of a place of several parts goes to the part the ways used reach.

Met in the hosted Haiku 5.5 game of Dec 3, 2026 (``runs/20261203-205358_*``, turn 491): in Pewter City's
Museum 2F the model sent ``{"go_to": "Museum 1F"}``. Nothing was pressed: the name was "ambiguous", listing
the west part (1 exit away) and the east part (no way used reaches it). The model's next comment: "Museum 1F
twice, and the game can't tell which part I mean."

Without the ROM: the made-up cave of ``test_parts``. With the ROM (marked ``rom``): the checkpoint of that
run at turn 500 (``tests/fixtures/wp745/``; the turn-490 save was not kept), from which the player is taken
into the Museum and up to 2F by ``go_to`` and sends the same name.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from harness.gen3.places import PlaceGuide
from tests.test_parts import _cave_parts, _memory

FIX = Path(__file__).resolve().parent / "fixtures" / "wp745"


def _guide_from_b1f(*stairs: tuple[int, int]) -> PlaceGuide:
    """The cave of ``test_parts``, the player on B1F ("1.2") having used only the stairs in ``stairs``
    ((1,1) leads to B2F's north part, (4,1) to its middle part; the south part is reached by neither)."""
    ex = _memory()
    ex._last = ("1.2", 3, 2)
    for t in [(1, 1), (4, 1)]:
        if t not in stairs:
            del ex.maps["1.2"].exits[t]
    return PlaceGuide(ex)


def test_rule1_one_part_is_reached_so_the_plain_name_goes_there():
    g = _guide_from_b1f((4, 1))
    res = g.resolve("Cave - B2F", "1.2")
    assert res.outcome == "go" and res.goal == "Cave - B2F (middle part)"
    assert [(n, link.tiles) for n, link in res.options] == [(1, ((4, 1),))]
    assert res.note == ("Cave - B2F has other parts: the north part (no way you have used reaches it), "
                        "the south part (no way you have used reaches it)")


def test_rule2_several_parts_reached_goes_to_the_nearest_and_names_the_others():
    # Both stairs are one exit away: the part with more tiles wins, then the name.
    g = _guide_from_b1f((1, 1), (4, 1))
    mp = g.explorer.parts.of("1.3")
    res = g.resolve("Cave - B2F", "1.2")
    best = min((0, 1), key=lambda i: (-len(mp.parts[i].tiles), mp.parts[i].word))
    assert res.outcome == "go" and res.goal == f"Cave - B2F ({mp.parts[best].word})"
    assert "the south part (no way you have used reaches it)" in res.note
    assert f"the {mp.parts[1 - best].word} (1 exit away)" in res.note
    # Only the north stairs used: the middle part is reached over the ledges from the north part, still 1.
    assert _guide_from_b1f((1, 1)).resolve("Cave - B2F", "1.2").outcome == "go"

    # Fewer exits beat more tiles: with the north part 1 exit away and the middle part 2, the north part,
    # though the middle part is the larger; and the other way round.
    class Far(PlaceGuide):
        far = ("1.3", 1)

        def node_hops_from(self, start):
            hops = super().node_hops_from(start)
            hops[self.far] = 2
            return hops

    far = Far(g.explorer)
    assert len(mp.parts[1].tiles) >= len(mp.parts[0].tiles)
    assert far.resolve("Cave - B2F", "1.2").goal == "Cave - B2F (north part)"
    Far.far = ("1.3", 0)
    assert Far(g.explorer).resolve("Cave - B2F", "1.2").goal == "Cave - B2F (middle part)"


def test_rule3_no_part_reached_keeps_the_listing():
    g = _guide_from_b1f()
    res = g.resolve("Cave - B2F", "1.2")
    assert res.outcome == "ambiguous" and res.note == ""
    assert res.names == ["Cave - B2F (north part: no way you have used reaches it)",      # WP7.49: full labels
                         "Cave - B2F (middle part: no way you have used reaches it)",
                         "Cave - B2F (south part: no way you have used reaches it)"]


def test_rule4_a_name_with_the_part_is_as_before():
    g = _guide_from_b1f((4, 1))
    res = g.resolve("Cave - B2F (north part)", "1.2")
    assert res.outcome == "no_route" and res.note == ""
    res = g.resolve("B2F (middle part: 1 exit away)", "1.2")            # sent back with the listing's words
    assert res.outcome == "go" and res.goal == "Cave - B2F (middle part)" and res.note == ""
    assert g.resolve("middle part", "1.2").outcome == "go"


def test_rule5_the_plain_name_of_the_map_the_player_is_in_says_the_part_and_the_others():
    g = PlaceGuide(_memory())
    res = g.resolve("Cave - B2F", "1.3")
    assert res.outcome == "here" and res.goal == "Cave - B2F (middle part)"
    assert res.note == ("Cave - B2F has other parts: the north part (2 exits away), "
                        "the south part (no way you have used reaches it)")


def test_the_feedback_words_of_a_go_to_and_a_here():
    from harness.gen3.actions import GoRun, _go_phrase
    w = GoRun(0, 0, (0, 0), place="Museum 1F", outcome="here", goal="Pewter City - Museum 1F (west part)",
              short=lambda n: n.replace("Pewter City - ", ""),
              note="Museum 1F has another part, the east part, that no way you have used reaches")
    assert _go_phrase(w) == ("you are already in Museum 1F (west part). Museum 1F has another part, the east part, "
                             "that no way you have used reaches")
    w.note = ""
    assert _go_phrase(w) == "you are already in Museum 1F (west part)"


@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _location(a) -> str:
    return re.search(r"Location: [^\n]*", a.observe().facts_text).group(0)


@pytest.mark.rom
def test_rom_museum_2f_go_to_museum_1f_walks_to_the_west_part(bridge):
    """The turn-491 situation, reached by play from the turn-500 save: Museum 2F, the east part of 1F never
    reached by a way used."""
    from harness.core.interfaces import Choose, GoTo
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge)
    a.resume(FIX / "haiku_turn500.state")
    assert _location(a) == "Location: Pewter City - House 1"
    a.act([GoTo("Pewter City")], auto_advance_text=True)
    r = a.act([GoTo("Museum 1F")], auto_advance_text=True)
    assert r.feedback == ("Walked 21 steps and entered Pewter City - Museum 1F (west part). Pewter City - Museum 1F "
                          "has another part, the east part, that no way you have used reaches.")    # WP7.49
    r = a.act([GoTo("Museum 2F")], auto_advance_text=True)             # the entrance fee question
    assert "a question is waiting" in r.feedback
    a.act([Choose("YES")], auto_advance_text=True)
    a.act([GoTo("Museum 2F")], auto_advance_text=True)
    assert _location(a) == "Location: Pewter City - Museum 2F"
    r = a.act([GoTo("Museum 1F")], auto_advance_text=True)
    assert r.stop_event != "walk_failed"
    assert r.feedback == ("Entered Pewter City - Museum 1F (west part). Pewter City - Museum 1F has another part, "
                          "the east part, that no way you have used reaches.")       # WP7.49: full labels
    assert _location(a) == "Location: Pewter City - Museum 1F (west part)"
    r = a.act([GoTo("Museum 1F")], auto_advance_text=True)              # rule 5
    assert r.feedback.startswith("You are already in Pewter City - Museum 1F (west part). Pewter City - Museum 1F has "
                                 "another part")
    r = a.act([GoTo("Museum 1F (east part)")], auto_advance_text=True)  # rule 4: as before
    assert "No way to Pewter City - Museum 1F (east part) is known from here" in r.feedback
