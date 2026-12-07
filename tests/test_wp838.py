"""WP8.38: the model's negative route claims, checked against what the game showed (switch ``claim_check``).

In Qwen 4 35B's long game (Dec 5 to 6, 2026) the largest cause of stalls was a false belief about the way on,
kept in the model's own memory: "Mt. Moon has no Cerulean exit" was still in the prompt at turn 5028, and
"cerulean_east_blocked: ... Cannot proceed south to Vermilion without HM01 Cut" after the player had walked from
Cerulean City to Vermilion City. ``harness.core.claims`` finds such claims in the texts a prompt shows and puts
under each the adapter's record of the place it is about (``harness.gen3.claims``).

Without the ROM: the detector, the checker and the prompt with a stand-in adapter. With the ROM (marked
``rom``): the game's turn-5000 and turn-7700 checkpoints (``tests/fixtures/wp838/``).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.core.claims import (
    AS_ABOVE, EVIDENCE_CLOSED, EVIDENCE_OPEN, EVIDENCE_USED, SAME_AS, ClaimChecker, evidence_line, negative_cue,
)
from harness.core.config import Config, ConfigError, HelpConfig, PromptConfig
from harness.core.memory import KnowledgeBase
from harness.core.reply import MemoryWrite
from harness.core.prompt import MEMORY_NAMES_COUNT, build_prompt
from tests.test_prompt import ADAPTER_TEXT, make_history, observation

FIX = Path(__file__).resolve().parent / "fixtures" / "wp838"


# --- detection --------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "Mt. Moon has no Cerulean exit",
    "Mt. Moon 1F has NO north exit to Cerulean",
    "Route 4 east needs Cut",
    "Need Cut to pass the tree",
    "Route 23 needs Cascade Badge",
    "all_paths_to_cerulean_blocked",
    "route_2_north_exit: It's a dead end",
    "This route does not lead to Cerulean",
    "Cannot proceed south to Vermilion",
    "The door cannot be reached",
    "Cut HM is needed to progress",
    "The only exit is the stairs at (17,31)",
    "Confirmed: the gym is locked",
    "B2F south part is bounded by an unreachable ledge",
])
def test_negative_route_claims_are_found(text):
    assert negative_cue(text) is not None


@pytest.mark.parametrize("text", [
    "I need to go north",
    "I need a Potion",
    "Walk north to the cave",
    "Route 4 is not blocked any more",
    "Find Cut HM to unblock paths",
    "In Route 3, cannot move down from (47,11) to (47,12).",    # a blocked step is a fact of the tile
    "No idea where the exit is",
    "the Cerulean exit is at the top of B2F",                   # a belief, but not a negative one
])
def test_other_texts_are_not_claims(text):
    assert negative_cue(text) is None


# --- the checker and its lines --------------------------------------------------------------------------

class Answers:
    """A stand-in for the adapter's ``claim_evidence``: the clauses for each place a text names."""

    def __init__(self, places):
        self.places = places
        self.asked = []

    def __call__(self, text, written=None, about=None):
        self.asked.append((text, written, about))
        hits = [p for p in self.places if p.lower() in text.lower() or p == about]
        if not hits and written in self.places:
            hits = [written]
        if not hits:
            return None
        clauses = [c for p in hits for c in self.places[p]]
        return {"places": hits, "open": any(c["kind"] != "closed" for c in clauses), "clauses": clauses}


CAVE = [{"kind": "open", "place": "Ridge Cave B2F",
         "text": "In Ridge Cave B2F, its south and west sides were never seen (last there 12 turns ago)."}]
TOWN = [{"kind": "closed", "place": "Hill Town", "text": "Hill Town (you are there now)."}]
ROAD = [{"kind": "used", "place": None, "text": "From Ridge Cave you have reached Hill Town, through Road 4."}]
PLACES = {"Ridge Cave": CAVE, "Hill Town": TOWN, "Road": ROAD}


def test_a_line_gives_each_kind_its_lead_in_order():
    chk = ClaimChecker(Answers(PLACES), show=True)
    claim = chk.check("entry", "cave", "cave: Ridge Cave has no exit to Hill Town, the Road is blocked")
    assert claim.cue == "no exit" and claim.evidence.open
    line = chk.line_for(claim, "cave")
    assert line == (f"({EVIDENCE_USED}: {ROAD[0]['text']} {EVIDENCE_OPEN}: {CAVE[0]['text']} "
                    f"{EVIDENCE_CLOSED}: {TOWN[0]['text']})")
    assert "true" not in line.lower() and "false" not in line.lower()


def test_evidence_already_given_points_back_and_a_place_given_is_as_above():
    chk = ClaimChecker(Answers(PLACES), show=True)
    first = chk.line_for(chk.check("goal", "g", "Ridge Cave is a dead end"), "goal 1")
    assert first == f"({EVIDENCE_OPEN}: {CAVE[0]['text']})"
    again = chk.line_for(chk.check("entry", "e", "e: Ridge Cave is a dead end"), "e")
    assert again == SAME_AS.format(ref="goal 1")
    both = chk.line_for(chk.check("entry", "f", "f: Ridge Cave and Hill Town are blocked"), "f")
    assert both == (f"({EVIDENCE_OPEN}: {AS_ABOVE.format(place='Ridge Cave B2F')} {EVIDENCE_CLOSED}: "
                    f"{TOWN[0]['text']})")


def test_claims_are_found_and_logged_with_the_lines_off():
    chk = ClaimChecker(Answers(PLACES))
    claim = chk.check("entry", "cave", "cave: Ridge Cave has no exit", written="Hill Town", turn=40)
    assert chk.line_for(claim, "cave") == "" and claim.line is None
    assert chk.to_json() == [{"in": "entry", "key": "cave", "cue": "no exit", "written": "Hill Town", "turn": 40,
                              "places": ["Ridge Cave"], "open": True,
                              "evidence": f"({EVIDENCE_OPEN}: {CAVE[0]['text']})", "shown": False}]


def test_no_cue_asks_nothing_and_no_answer_shows_nothing():
    answers = Answers(PLACES)
    chk = ClaimChecker(answers, show=True)
    assert chk.check("goal", "g", "Walk to Ridge Cave") is None and answers.asked == []
    claim = chk.check("goal", "g2", "The far marsh is blocked")
    assert claim is not None and claim.evidence is None and chk.line_for(claim, "goal 1") == ""
    assert chk.to_json()[0]["shown"] is False and "evidence" not in chk.to_json()[0]


def test_an_adapter_without_the_method_or_that_fails_gives_no_evidence():
    assert ClaimChecker(None, show=True).check("goal", "g", "all paths blocked").evidence is None

    def broken(text, written=None, about=None):
        raise RuntimeError("no memory")
    assert ClaimChecker(broken, show=True).check("goal", "g", "all paths blocked").evidence is None


def test_an_open_answer_is_one_with_a_used_or_untried_clause():
    from harness.core.claims import Clause, Evidence
    assert not Evidence(("A",), (Clause("closed", "A."),)).open
    assert Evidence(("A",), (Clause("used", "From A you have reached B."),)).open
    assert evidence_line(Evidence(("A",), (Clause("closed", "A (last there 3 turns ago)."),))) == \
        f"({EVIDENCE_CLOSED}: A (last there 3 turns ago).)"


# --- the prompt ----------------------------------------------------------------------------------------

def _config(claim_check=True, **prompt):
    return Config(help=HelpConfig(preset="baseline", notes=False, knowledge_base=True, side_goals=True,
                                  place_notes=True, claim_check=claim_check),
                  prompt=PromptConfig(**prompt))


def _kb():
    k = KnowledgeBase()
    k.apply(["Find a way past Ridge Cave, which is a dead end"], [
        MemoryWrite("ridge cave exits", "Ridge Cave has no exit to Hill Town. The only way is back."),
        MemoryWrite("ridge cave floor", "Ridge Cave floor B2F is blocked by rocks."),
        MemoryWrite("ridge cave bats", "Bats live in Ridge Cave."),
    ], turn=10, side_goals=["Check the blocked Hill Town gate"], place="Hill Town")
    k.add_place_note("Hill Town", "Hill Town: the east road is blocked.", turn=12)
    return k


def _build(config, knowledge, claims):
    obs = observation(facts_text="Location: Hill Town near Ridge Cave", location="Hill Town")
    return build_prompt(config, ADAPTER_TEXT, obs, "Moved 1 step.", make_history(config), knowledge=knowledge,
                        turn=100, claims=claims)


def test_with_the_switch_off_the_prompt_is_unchanged_and_the_claims_are_logged():
    config = _config(claim_check=False)
    plain = _build(config, _kb(), None)
    chk = ClaimChecker(Answers(PLACES))
    checked = _build(config, _kb(), chk)
    assert checked.text == plain.text
    assert not chk.show
    found = {(c["in"], c["key"]) for c in chk.to_json()}
    assert found == {("goal", "Find a way past Ridge Cave, which is a dead end"), ("entry", "ridge cave exits"),
                     ("entry", "ridge cave floor"), ("side_goal", "Check the blocked Hill Town gate"),
                     ("place_note", "Hill Town: the east road is blocked.")}
    assert all(not c["shown"] for c in chk.to_json())


def test_with_the_switch_on_each_claim_gets_its_line_in_its_own_section():
    chk = ClaimChecker(Answers(PLACES))
    p = _build(_config(), _kb(), chk)
    sections = dict(p.sections)
    goals = sections["goals"]
    assert ("1. Find a way past Ridge Cave, which is a dead end  [written turn 10, while in Hill Town]\n"
            f"     ({EVIDENCE_OPEN}: {CAVE[0]['text']})") in goals
    assert sections["knowledge"] == (
        "## What you know that matches now\n"
        "- ridge cave exits: Ridge Cave has no exit to Hill Town. The only way is back. (written in Hill Town, turn 10)\n"
        f"  ({EVIDENCE_OPEN}: Ridge Cave B2F: as above. {EVIDENCE_CLOSED}: Hill Town: as above.)\n"
        "- ridge cave bats: Bats live in Ridge Cave. (written in Hill Town, turn 10)\n"        # no claim, no line
        "- ridge cave floor: Ridge Cave floor B2F is blocked by rocks. (written in Hill Town, turn 10)\n"
        f"  {SAME_AS.format(ref='goal 1')}")
    assert sections["side_goals"].endswith(
        f"- Check the blocked Hill Town gate  [written turn 10, while in Hill Town]\n     ({EVIDENCE_CLOSED}: {TOWN[0]['text']})")
    assert sections["place_notes"].endswith(
        f"1. Hill Town: the east road is blocked. (turn 12)\n   ({EVIDENCE_USED}: {ROAD[0]['text']} {EVIDENCE_CLOSED}: "
        "Hill Town: as above.)")
    assert all(c["shown"] for c in chk.to_json())


def test_the_switch_needs_the_knowledge_base_and_the_facts():
    with pytest.raises(ConfigError, match="claim_check needs"):
        HelpConfig(preset="baseline", notes=False, knowledge_base=False, claim_check=True)
    with pytest.raises(ConfigError, match="claim_check needs"):
        HelpConfig(preset="baseline", notes=False, knowledge_base=True, ram_facts=False, claim_check=True)
    assert not HelpConfig(preset="full", notes=False, knowledge_base=True).claim_check   # in no preset


def test_old_entries_whose_claim_has_an_open_line_leave_the_matched_section():
    chk = ClaimChecker(Answers(PLACES))
    p = _build(_config(claim_expiry_turns=50), _kb(), chk)
    sections = dict(p.sections)
    assert "ridge cave exits:" not in sections["knowledge"] and "ridge cave floor:" not in sections["knowledge"]
    assert "- ridge cave exits" in sections["knowledge_names"]           # still in memory, by name
    assert "- ridge cave bats: Bats live in Ridge Cave." in sections["knowledge"]
    hidden = [c for c in chk.to_json() if c.get("hidden")]
    assert {c["key"] for c in hidden} == {"ridge cave exits", "ridge cave floor"}
    # younger than the limit: kept
    chk = ClaimChecker(Answers(PLACES))
    p = _build(_config(claim_expiry_turns=200), _kb(), chk)
    assert "ridge cave exits:" in dict(p.sections)["knowledge"]
    # the expiry does nothing while the lines are not shown
    chk = ClaimChecker(Answers(PLACES))
    p = _build(_config(claim_check=False, claim_expiry_turns=50), _kb(), chk)
    assert "ridge cave exits:" in dict(p.sections)["knowledge"]


def test_memory_names_off_counts_the_other_entries():
    k = _kb()
    for i in range(3):
        k.apply(None, [MemoryWrite(f"unrelated {i}", "Something about the sea.")], turn=20)
    config = _config(claim_check=False, memory_names=False)
    p = _build(config, k, None)
    names = dict(p.sections)["knowledge_names"]
    assert names == "## Other things you know\n" + MEMORY_NAMES_COUNT.format(n=3, things="things", are="are")
    assert "unrelated 0" not in p.text
    default = _build(_config(claim_check=False), k, None)
    assert "## Other things you know (names only)\n- unrelated 0" in default.text


# --- the loop ------------------------------------------------------------------------------------------

def test_the_loop_logs_the_claims_whatever_the_switch(tmp_path):
    from tests.test_knowledge_loop import kb_reply, kb_run, records
    from tests.test_loop import CorridorGame

    class Game(CorridorGame):
        def claim_evidence(self, text, written=None, about=None):
            return {"places": ["Corridor"], "open": True,
                    "clauses": [{"kind": "open", "place": "Corridor", "text": "In Corridor, its east end was never seen."}]}

    turns = [kb_reply(goals=["The corridor is a dead end"]), kb_reply(), kb_reply()]
    _, _, _, trial = kb_run(tmp_path, turns, reflection=False, game=Game(20), budget=3)
    recs = records(trial)
    assert "claims" not in recs[0].extra                 # no goal yet
    claims = recs[1].extra["claims"]
    assert claims == [{"in": "goal", "key": "The corridor is a dead end", "cue": "dead end", "written": "Corridor", "turn": 1,
                       "places": ["Corridor"], "open": True,
                       "evidence": f"({EVIDENCE_OPEN}: In Corridor, its east end was never seen.)", "shown": False}]
    assert "never seen" not in recs[1].prompt            # kb_run's config has no claim_check: nothing shown


# --- the game (ROM) --------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _adapter(bridge, name):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.resume(FIX / name)
    a.observe()
    return a


def _line(adapter, text, written=None, about=None):
    chk = ClaimChecker(adapter.claim_evidence, show=True)
    return chk.line_for(chk.check("entry", "x", text, written=written, about=about), "x")


@pytest.mark.rom
def test_rom_turn_5000_mt_moon_and_route_4_were_never_seen_to_their_ends(bridge):
    """Turn 5000 (Route 22): "Mt. Moon has no Cerulean exit" and "Route 4 east needs Cut" were in the prompt; the
    explored texts the model was shown in those places (turns 3776 and 4864) said the same as these lines."""
    a = _adapter(bridge, "qwen4_turn5000.state")
    assert _line(a, "mt_moon_no_cerulean_exit: Mt. Moon has no direct exit to Cerulean City.") == (
        f"({EVIDENCE_OPEN}: In Mt. Moon - B2F, its south side was never seen, but it comes into view from the middle "
        "part, which is 12 exits away by ways you have used; its west side was never seen, with no way found from the "
        "ground you reached there (last there 1218 turns ago).)")       # how each side is reached: WP8.50
    assert _line(a, "Route 4 east needs Cut") == (
        f"({EVIDENCE_OPEN}: In Route 4, its east side was never seen, with no way found from the ground you reached "
        "there (last there 136 turns ago).)")
    assert _line(a, "route_22_dead_end: Route 22 only connects Viridian City (east) to Route 23 (west).") == (
        f"({EVIDENCE_CLOSED}: Route 22 (you are there now). Viridian City, where \"VIRIDIAN GYM's doors are "
        "locked…\" still stops the way at (36,11) (last there 2 turns ago).)")
    assert _line(a, "The fat man is blocked") == ""          # no place named, none written: nothing
    # a text that names no place is about where it was written
    assert _line(a, "Everything here is a dead end.", written="Route 4 (west part)").startswith(
        f"({EVIDENCE_OPEN}: In Route 4, its east side was never seen")


@pytest.mark.rom
def test_rom_turn_7700_ways_used_answer_the_claims_the_player_disproved(bridge):
    """Turn 7700 (Vermilion City): the player walked Cerulean City - Route 5 - the Underground Path - Route 6 -
    Vermilion City on turns 7167 to 7215, and went through Mt. Moon to Cerulean City on turns 5310 to 5360."""
    a = _adapter(bridge, "qwen4_turn7700.state")
    line = _line(a, "cerulean_east_blocked: Cerulean City east part south exit at y=32 is blocked by Cut trees. "
                    "Cannot proceed south to Vermilion without HM01 Cut.")
    assert line.startswith(f"({EVIDENCE_USED}: Exits you have gone through lead from Cerulean City to Vermilion City, through Route 5 "
                           "(part around (18,18)), Underground Path - North Entrance, Underground Path - North South "
                           f"Tunnel and 2 more places. {EVIDENCE_OPEN}: In Cerulean City, its east side was never seen, and ground "
                           "you reached there brings it into view;")
    line = _line(a, "mt_moon_no_cerulean_exit: Mt. Moon has no direct exit to Cerulean City.")
    assert line.startswith(f"({EVIDENCE_USED}: Exits you have gone through lead from Mt. Moon to Cerulean City, through Route 4.")
    assert f"{EVIDENCE_CLOSED}: Mt. Moon (last there 2354 turns ago).)" in line
    # a place only listed as a way that is ("only exits ... to X") gives no way used
    assert EVIDENCE_USED not in _line(a, "Route 3: the only exits are to Pewter City, the east is blocked.")


def test_a_claim_line_the_model_copies_into_its_memory_is_taken_off():
    k = KnowledgeBase()
    k.apply(["Route 4 east needs Cut  (The game shows ways not tried yet: In Route 4, its east side was never seen.)"],
            [MemoryWrite("cave", "Ridge Cave is a dead end (What the game shows about this is under goal 1 above.)")],
            turn=3, side_goals=["Gate blocked (Nothing is left untried there as far as the game shows: Hill Town.)"])
    k.add_place_note("Hill Town", "East road blocked (By ways you have used: From A you have reached B.)", turn=4)
    assert list(k.goals) == ["Route 4 east needs Cut"]
    assert list(k.side_goals) == ["Gate blocked"]
    assert k.get("cave").text == "Ridge Cave is a dead end"
    assert [n.text for n in k.place_notes("Hill Town")] == ["East road blocked"]
