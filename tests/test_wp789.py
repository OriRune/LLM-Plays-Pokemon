"""WP7.89: far leftovers (items 110, 116, 118, 125; the user's decision of Dec 14, 2026).

110, 116: the target line's "Nothing left here. In X (N exits away, ...)" and the untried text's "Elsewhere, nearest
   first" named other places however far: GPT-6 Luna on Victory Road 1F was sent to Route 21 - North, 7 exits away,
   on every prompt on which the stairs to 2F were within a walk (T53904 to 53912; leaving resets the boulders), and
   GPT-6.1 Terra was offered Cinnabar Island's Pokémon Center 2F through 18 exits. Now another place is named only
   within ``explore.NEAR_EXITS`` (3) exits; beyond it the line reads "Nothing left to explore here." and "Elsewhere"
   leaves it out. The goal menu's candidates come from those texts, so it offers no far place either.
118: area notices and escalations fired in the middle of go_to trips across many maps and started the goal menu: the
   quiet of a trip under way (WP8.47) now holds them in every run (``tests/test_wp847.py``).
125: the goal menu called a chase a stall ("Catch Entei", 24 menus in T28095 to 29500 while the Pokédex marked a new
   route for the roaming Entei every few turns): a goal the game keeps showing news about is not asked about
   (``goal_menu.chase_news``).

Without the ROM: made-up places, the chase rule and the loop. With the ROM (marked ``rom``): two checkpoints of those
games, ``tests/fixtures/wp789/`` (``tools/build_wp789_fixtures.py``).
"""
from __future__ import annotations

import dataclasses
import gzip
import json
import shutil
from pathlib import Path

import pytest

import harness.gen3.explore as E
from harness.core.goal_menu import CHASE_TURNS, chase_news, game_texts
from harness.gen3.explore import Exit, Explorer, MapMemory, Person
from tests.test_goal_menu import MenuGame, loop_run, menu_records

FIX = Path(__file__).resolve().parent / "fixtures" / "wp789"
FULL = {"up", "down", "left", "right"}


# ---- 110, 116: the untried text names another place only when near --------------------------------------------------

def _chain(n: int) -> Explorer:
    """Rooms 0 to n in a row, each joined to the next by a door used both ways; a person not talked to in every room
    but the first."""
    ex = Explorer()
    for i in range(n + 1):
        exits = {}
        if i < n:
            exits[(1, 0)] = Exit("door", "up", used=True, leads_to=f"Room {i + 1}", leads_key=f"9.{i + 1}")
        if i > 0:
            exits[(1, 4)] = Exit("door", "down", used=True, leads_to=f"Room {i - 1}", leads_key=f"9.{i - 1}")
        people = {} if i == 0 else {1: Person("boy", "person", 2, 2)}
        ex.maps[f"9.{i}"] = MapMemory(f"9.{i}", f"Room {i}", 5, 5, seen={(1, 1)}, edges=set(FULL), visit=n - i + 1,
                                      exits=exits, people=people)
    return ex


def test_elsewhere_names_places_up_to_near_exits_away():
    ex = _chain(6)
    for i in range(1, 5):            # rooms nearer than 4 exits are named, nearest first; the rest are left out
        ex.maps[f"9.{i}"].people = {}
    assert ex.untried_text("9.0", 1, 2) is None                  # rooms 5 and 6 are 5 and 6 exits away
    ex.maps["9.3"].people = {1: Person("boy", "person", 2, 2)}
    assert ex.untried_text("9.0", 1, 2) == "Elsewhere, nearest first: in Room 3 (through 3 exits): 1 person not talked to."
    E.NEAR_EXITS = 10 ** 6           # the line of before
    try:
        assert ex.untried_text("9.0", 1, 2) == ("Elsewhere, nearest first: in Room 3 (through 3 exits): 1 person not "
                                                "talked to; in Room 5 (through 5 exits): 1 person not talked to; and 1 "
                                                "more place.")
    finally:
        E.NEAR_EXITS = 3


def test_the_nothing_target_is_no_walk():
    from harness.gen3.explore import NOTHING_HERE, _Pick
    t = _Pick(7, None, (4, 5), 0, f"{NOTHING_HERE}.").target("1.2")
    assert t.kind == "nothing" and t.text == "Nothing left to explore here that a walk reaches." and t.tile == (4, 5) and t.steps == 0


# ---- 125: a chase is not a stall ---------------------------------------------------------------------------------------

def _area(route: str, turn: int) -> dict:
    page = f"POKéDEX AREA page: No. 244 ENTEI\nMarked on the map: {route}\nSTART: CRY. A: CANCEL (back to the list)."
    return {"turn": turn, **game_texts(page, [], [], [{"name": "Lapras"}])}


def test_a_map_that_marks_another_place_is_news_and_one_read_again_is_not():
    log = [_area("ROUTE 3", 10), {"turn": 11, "texts": [], "foes": []}]
    assert chase_news("Catch Entei", 20, log) == {"turn": 10, "name": "entei", "text": log[0]["texts"][0][0][:120]}
    assert chase_news("Catch Entei", 10 + CHASE_TURNS, log) is None              # out of the window
    log.append(_area("ROUTE 3", 45))                                              # the same page again
    assert chase_news("Catch Entei", 50, log) is None
    log.append(_area("ROUTE 11", 46))                                             # Entei has moved on
    assert chase_news("Catch Entei", 50, log)["turn"] == 46
    assert chase_news("Go to Route 11", 50, log)["name"] == "route_11"
    assert chase_news("Find the Silph Scope", 50, log) is None


def test_a_battle_begun_with_a_foe_the_goal_names_is_news():
    log = [{"turn": t, **game_texts("What will LAPRAS do?", [], [{"name": "Entei"}] if t in (5, 6) else [],
                                    [{"name": "Lapras"}])} for t in range(1, 10)]
    assert chase_news("Catch Entei", 9, log) == {"turn": 5, "name": "entei", "battle": True}
    assert chase_news("Catch Entei", 40, log) is None


def test_own_team_lists_and_screen_words_are_no_news():
    own = game_texts(None, ["LAPRAS used SURF!"], [], [{"name": "Lapras"}])
    assert own["texts"] == []                        # a team member's line is the player's own action
    assert chase_news("Train Lapras on Route 21", 3, [{"turn": 1, **own}]) is None
    assert chase_news("Teach SURF to Lapras", 3, [{"turn": 1, **own}]) is None
    listing = "\n".join(f"{n}: a medicine." for n in ("POTION", "SUPER POTION", "ANTIDOTE", "PARLYZ HEAL", "AWAKENING",
                                                       "ICE HEAL", "BURN HEAL", "FULL HEAL", "REVIVE"))
    assert game_texts(listing, [], [], [])["texts"] == []
    assert game_texts("FIGHT\nBAG\nPOKéMON\nRUN", [], [], [])["texts"] == []


def test_what_the_players_own_picks_did_is_no_news():
    """Luna's Victory Road stall (T41795, T41847, T43672, T47174, T48207): "VENUSAUR used STRENGTH!", the party
    menu and the TM Case's menu, "RED used the / SUPER REPEL." and "REPEL's effect wore off..." had held the menu."""
    team = [{"name": "Venusaur"}]
    log = [{"turn": 1, **game_texts('SUPER REPEL is selected.\nUSE\nTOSS\nCANCEL\nSend {"choose": "USE"} to pick one.',
                                    ["RED used the\nSUPER REPEL."], [], team, [{"choose": "SUPER REPEL"}])},
           {"turn": 20, **game_texts(None, ["REPEL's effect wore off..."], [], team, [])},
           {"turn": 21, **game_texts(None, ["VENUSAUR used STRENGTH!"], [], team, [{"choose": "STRENGTH"}])}]
    assert chase_news("Use a Super Repel in Victory Road", 25, log) is None
    assert chase_news("Push the boulder with Strength", 25, log) is None
    # a pick from a list (POKéDEX, then ENTEI) does not hide what the page says of it
    log = [{"turn": 1, **game_texts(None, [], [], team, [{"choose": "POKéDEX"}, {"choose": "ENTEI"}])},
           {"turn": 2, **game_texts("POKéDEX AREA page: No. 244 ENTEI\nMarked on the map: ROUTE 3", [], [], team, [])}]
    assert chase_news("Catch Entei", 10, log)["turn"] == 2


class ChaseGame(MenuGame):
    """The corridor whose screen names the guard on another row every turn (a chase), or the same text every turn."""

    def __init__(self, moving=True, **kw):
        super().__init__(**kw)
        self.moving, self.n = moving, 0

    def observe(self):
        self.n += 1
        row = self.n if self.moving else 1
        return dataclasses.replace(super().observe(), dialog_text=f"The GUARD went to ROW {row}.")


def test_the_menu_asks_about_a_goal_that_is_not_chased(tmp_path):
    _, _, recs, _ = loop_run(tmp_path, ['{"pick": "a"}'])
    info = menu_records(recs)[0].extra["goal_menu"]
    assert info["offered"] and info["goal"] == "Find the exit" and "chased" not in info
    _, _, recs, _ = loop_run(tmp_path / "chase", ['{"pick": "a"}'], game=ChaseGame())
    info = menu_records(recs)[0].extra["goal_menu"]
    assert info["chased"][0]["goal"] == "Talk to the guard" and info["chased"][0]["name"] == "guard"
    assert info["offered"] and info["goal"] == "Find the exit"
    _, _, recs, _ = loop_run(tmp_path / "still", ['{"pick": "a"}'], game=ChaseGame(moving=False))
    # the first reading is news; the same text on every turn after it is not: the news stays that first turn's
    news = [c["turn"] for r in menu_records(recs) for c in r.extra["goal_menu"].get("chased", ())]
    assert news and set(news) == {recs[0].turn}


def test_every_goal_chased_asks_nothing(tmp_path):
    turns = (json.dumps({"reasoning": "go", "actions": [{"button": "LEFT"}], "goals": ["Follow the guard"]}),
             json.dumps({"reasoning": "go", "actions": [{"button": "LEFT"}]}))
    model, _, recs, _ = loop_run(tmp_path, ['{"pick": "a"}'], game=ChaseGame(), turns=turns)
    info = menu_records(recs)[0].extra["goal_menu"]
    assert info["why_not"] == "chase" and not info["offered"] and not model.of("menu")
    assert "reflection" in menu_records(recs)[0].extra


# ---- on the game -------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


@pytest.fixture
def play(bridge, tmp_path):
    def start(name):
        from harness.gen3.adapter import Gen3Adapter
        adapter = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
        state = tmp_path / f"{name}.state"
        shutil.copy(FIX / f"{name}.state", state)
        Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / f"{name}.state.adapter.json.gz").read_bytes()))
        adapter.resume(state, keep_memory=True)
        return adapter, adapter.observe()
    return start


@pytest.mark.rom
def test_rom_victory_road_names_no_place_seven_exits_away(play):
    # T53904 as logged: "Nothing left here. In Route 21 - North (7 exits away, first through the exit mat at (11,20),
    # 15 steps from here (south-west of you), then press DOWN; walk_to goes through): ground not walked near (6,22)."
    E.NEAR_EXITS = 10 ** 6
    try:
        a, o = play("vroad_53904")
        assert a.target_text.startswith("Nothing left here. In Route 21 - North (7 exits away, first through the exit "
                                        "mat at (11,20), 15 steps from here")
        assert "Elsewhere, nearest first: in Pallet Town (through 6 exits)" in a.last_reach_texts[1]
    finally:
        E.NEAR_EXITS = 3
    a, o = play("vroad_53904")
    assert o.location == "Victory Road - 1F"
    assert a.target_text == "Nothing left to explore here that a walk reaches."
    assert a.last_reach_texts[1] == "1 thing not checked yet cannot be reached from where you are."
    from harness.gen3.goal_menu import goal_candidates
    assert goal_candidates(target=a.target_text, asked=None, untried=a.last_reach_texts[1], location=o.location,
                           prompt_text="", reach_text=True) == []
    # an explore finds nothing to walk to, and presses nothing
    from harness.core.interfaces import Explore
    r = a.act([Explore()], auto_advance_text=True, explore=True)
    assert r.feedback.startswith("Explore found nothing left to explore") and r.stop_event == "walk_failed"


@pytest.mark.rom
def test_rom_route_13_lists_no_place_eighteen_exits_away(play):
    E.NEAR_EXITS = 10 ** 6
    try:
        a, o = play("route13_27006")
        assert a.last_reach_texts[1].startswith("Elsewhere, nearest first: in Cinnabar Island - Pokémon Center 2F "
                                                "(through 18 exits): 1 person not talked to; in Pallet Town (through "
                                                "19 exits)")
    finally:
        E.NEAR_EXITS = 3
    a, o = play("route13_27006")
    assert o.location == "Route 13" and a.last_reach_texts[1] is None and a.target_text is None
