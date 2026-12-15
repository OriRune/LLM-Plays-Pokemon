"""WP8.19: five faults of the 1,006-turn Gemma 4 12B game of Dec 2, 2026
(``runs/20261202-130225_gemma-4-12b-it-qat-q4_0_resume_full``), which carried Oak's Parcel in Viridian City
and never went south to Pallet Town. Each case is rebuilt from that run's checkpoints
(``tests/fixtures/wp819/``, see its README) and checked against the text the run logged.

1. The "Other places you have been" line named 5 places and counted the rest, so Pallet Town and Route 1
   were never named while the next line offered go_to for "any place named here".
2. A go_to of an unknown name listed 8 places with no count, and nothing said that "OAK POKÉMON RESEARCH
   LAB" was a sign the player had read in Pallet Town.
3. A goal's coordinates written in another place were described as the current place's tiles (ROM).
4. The goal ladder's "blocked?" evidence offered a door used 37 times and a scripted stop away from the
   goal.
5. A waiting goal the model sent again was refused every time (39 times in the game).
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness.core.memory import KnowledgeBase
from harness.gen3 import places as places_mod
from harness.gen3.actions import GoRun, _go_phrase
from harness.gen3.evidence import _blocks, _places
from harness.gen3.explore import MAX_OTHER_NAMES, Explorer, MapMemory
from harness.gen3.places import PlaceGuide

FX = Path(__file__).resolve().parent / "fixtures" / "wp819"


def explorer(turn: str) -> Explorer:
    data = json.loads((FX / f"gemma12_long_turn_{turn}.state.adapter.json").read_text())
    ex = Explorer()
    ex.merge_json(data["exploration"])
    return ex


def go_phrase(res, query: str) -> str:
    return _go_phrase(GoRun(0, 0, None, place=query, outcome=res.outcome, names=res.names, more=res.more,
                            signs=res.signs))


# ---- 1. the places line ---------------------------------------------------------------------------------


def test_the_other_places_line_names_every_place():
    text = explorer("000850").text("3.1", 36, 20)
    line = text.splitlines()[-1]
    # logged at turn 864: "...; School (none); House (none); and 8 more."
    assert line.endswith("House (none); and 8 more: Route 22, Route 22 - North Entrance, Route 1, Pallet Town, "
                         "Pallet Town - your house 1F, Pallet Town - Professor Oak's Lab, Pallet Town - Rival's House, "
                         "Pallet Town - your house 2F.")
    # from inside Pallet Town too every place has its full label (WP7.49; until then the town's own places lost
    # the town's name)
    assert ("Route 1, Pallet Town, Pallet Town - your house 1F, Pallet Town - Rival's House, Pallet Town - your "
            "house 2F.") in explorer("000850").text("4.3", 6, 6)


def test_a_long_places_line_is_cut_with_a_count():
    ex = Explorer()
    for i in range(MAX_OTHER_NAMES + 9):
        m = MapMemory(f"1.{i}", f"Place {i}", 10, 10, seen={(0, 0)}, visit=i)
        ex.maps[m.key] = m
    line = ex.text("1.0", 0, 0).splitlines()[-1]
    rest = MAX_OTHER_NAMES + 8 - 5
    assert f"; and {rest} more: Place 23, Place 22, " in line
    assert line.endswith(f"Place 4; the other {rest - MAX_OTHER_NAMES} are not named here.")   # WP7.93


# ---- 2. go_to an unknown name ---------------------------------------------------------------------------


def test_an_unknown_go_to_names_more_places_and_the_sign_that_holds_the_name():
    guide = PlaceGuide(explorer("000850"))
    res = guide.resolve("OAK POKÉMON RESEARCH LAB", "3.1")
    assert res.outcome == "unknown" and res.more == 0
    assert "Pallet Town" in res.names and "Pallet Town - Professor Oak's Lab" in res.names
    assert res.signs == [("Pallet Town", 16, 16, "OAK POKéMON RESEARCH LAB")]
    # logged at turn 865: '... places you can go to: Mart, Pokémon Center 1F, School, House, Route 22, Route 1,
    # Pokémon Center 2F, Route 22 - North Entrance.'
    assert go_phrase(res, "OAK POKÉMON RESEARCH LAB").endswith(
        "Pallet Town - Professor Oak's Lab, Pallet Town - Rival's House, Pallet Town - your house 2F. "
        'A sign you read in Pallet Town, at (16,16), says "OAK POKéMON RESEARCH LAB"')
    # a short name is not looked for in the signs; one no sign holds gets none
    assert guide.resolve("Lab X", "3.1").signs == [] and guide.resolve("Cerulean City", "3.1").signs == []


def test_a_cut_suggestion_list_says_how_many_more(monkeypatch):
    monkeypatch.setattr(places_mod, "MAX_SUGGESTIONS", 3)
    res = PlaceGuide(explorer("000850")).resolve("Cerulean City", "3.1")
    assert len(res.names) == 3 and res.more == 10
    assert go_phrase(res, "Cerulean City").endswith(", and 10 more")


# ---- 4. the ladder's "blocked?" evidence ----------------------------------------------------------------


def fake_adapter(turn: str, map_id: tuple[int, int]):
    return SimpleNamespace(explorer=explorer(turn), _flags=SimpleNamespace(map_id=lambda: map_id))


def blocks(adapter, goal: str, about=None) -> list[str]:
    keys, places = _places(adapter, goal, about)
    return _blocks(adapter, keys, goal, places)


def test_a_door_used_again_and_again_is_never_a_block():
    # turn 671 (save of turn 650, on Route 22): "You went through the door at (16,13) in Pallet Town 37 times,
    # between Pallet Town and Pallet Town - Professor Oak's Lab." was offered, taken, and the goal parked
    a = fake_adapter("000650", (3, 41))
    assert blocks(a, "Find Professor Oak's Lab in Pallet Town") == []
    assert not any("went through" in b for b in blocks(a, "Go into Professor Oak's Lab"))


def test_a_scripted_stop_is_offered_only_for_a_goal_where_it_is():
    a = fake_adapter("000850", (3, 1))           # Viridian City
    stop = ('At (22,11) in Viridian City a step stopped you by "I absolutely forbid you from going through '
            'here!" (2 times, last 70 turns ago).')
    # turn 348: the stop was offered for the parcel goal, taken, and the goal waited for hundreds of turns
    assert stop not in blocks(a, "Deliver Oak's Parcel to Professor Oak")
    assert stop not in blocks(a, "Find Professor Oak's Lab in Pallet Town")
    # the goal names the stop's place, or its coordinates point there
    assert stop in blocks(a, "Explore the north of Viridian City")
    assert stop in blocks(a, "Talk to the old man at (34,11)", about="Viridian City")


def test_a_stop_that_stands_before_the_goal_place_is_offered():
    from harness.gen3.evidence import _stop_leads_to
    a = fake_adapter("000850", (3, 1))
    ex = a.explorer
    m = ex.maps["3.1"]
    info = m.stop_info[(22, 11)]
    pallet = {"3.0"}
    assert (36, 11) in info.behind and m.exits[(36, 10)].kind == "door"
    assert not _stop_leads_to(ex, m, info, pallet)
    # as if the door past the stop, at (36,10), had been used and led to Pallet Town
    e = m.exits[(36, 10)]
    e.used, e.leads_to, e.leads_key = True, "Pallet Town", "3.0"
    assert _stop_leads_to(ex, m, info, pallet)
    a.explorer = ex
    assert any(b.startswith("At (22,11) in Viridian City") for b in blocks(a, "Go back to Pallet Town"))
    # a door this side of the stop is not past it
    house = m.exits[(25, 11)]
    assert house.leads_key == "5.0" and not _stop_leads_to(ex, m, info, {"5.0"})


# ---- 5. a waiting goal sent again -----------------------------------------------------------------------


def test_a_waiting_goal_sent_again_on_a_later_turn_comes_back(tmp_path):
    kb = KnowledgeBase.load(FX / "gemma12_long_turn_000350.state.knowledge.json")
    kb.path = tmp_path / "knowledge.json"
    parcel = "Deliver Oak's Parcel to Professor Oak"
    assert kb.goals == () and [w.text for w in kb.waiting] == [parcel]
    # turn 355 as logged: refused, with the notice the model saw (and now how to get it back)
    first = kb.apply([parcel], [], turn=355)
    assert [(c.kind, c.reason) for c in first] == [("refused", "waiting")]
    assert first[0].notice.startswith(f'"{parcel}" is waiting for something in the game to change (since turn '
                                      "348) and was not taken back")
    assert first[0].notice.endswith("send it again on a later turn: the second time it comes back.")
    assert kb.goals == () and kb.waiting[0].refused == 355
    assert json.loads(kb.path.read_text())["waiting"][0]["refused"] == 355
    # the same turn again (a reflection, say) is still refused
    assert [c.reason for c in kb.apply([parcel], [], turn=355)] == ["waiting"]
    # turn 356 as logged sent it again and was refused; now it comes back
    second = kb.apply([parcel], [], turn=356)
    assert kb.goals == (parcel,) and kb.waiting == ()
    back = next(c for c in second if c.kind == "waiting")
    assert back.reason == "sent_again"
    assert back.notice == f'"{parcel}" was waiting since turn 348; you sent it again, so it is one of your goals again.'
    stamp = kb.goal_stamp(parcel)
    assert stamp.turn == 311 and stamp.place == "Viridian City - Mart"
    assert kb.goal_ladder(parcel).ladders == 1 and kb.goal_ladder(parcel).last == 356
    reloaded = KnowledgeBase.load(kb.path)
    assert reloaded.goals == (parcel,) and reloaded.waiting == ()


def test_a_reworded_send_counts_and_a_side_goal_too(tmp_path):
    kb = KnowledgeBase.load(FX / "gemma12_long_turn_000350.state.knowledge.json")
    kb.path = tmp_path / "knowledge.json"
    kb.apply(["Deliver Oak's Parcel to Prof. Oak"], [], turn=360)
    assert kb.waiting and kb.waiting[0].refused == 360
    kb.apply(None, [], turn=361, side_goals=["Deliver Oak's Parcel to Prof. Oak", *kb.side_goals])
    assert kb.waiting == () and kb.side_goals[0] == "Deliver Oak's Parcel to Prof. Oak"
    assert kb.side_goal_stamp("Deliver Oak's Parcel to Prof. Oak").turn == 311


def test_a_goal_made_to_wait_again_starts_the_count_again(tmp_path):
    kb = KnowledgeBase.load(FX / "gemma12_long_turn_000350.state.knowledge.json")
    kb.path = tmp_path / "knowledge.json"
    parcel = "Deliver Oak's Parcel to Professor Oak"
    kb.apply([parcel], [], turn=355)
    kb.apply([parcel], [], turn=356)
    kb.ladder_wait(parcel, 400, "too_early", "too early", "m")
    assert kb.waiting[0].refused is None
    assert [c.reason for c in kb.apply([parcel], [], turn=401)] == ["waiting"]
    kb.apply([parcel], [], turn=402)
    assert kb.goals == (parcel,) and kb.waiting == ()


# ---- 3. a goal's coordinates written in another place (ROM) ---------------------------------------------


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


@pytest.mark.rom
def test_coordinates_written_in_another_place_are_not_this_place(adapter):
    adapter.resume(FX / "gemma12_long_turn_000850.state", keep_memory=True)
    adapter.observe()
    lab = "Pallet Town - Professor Oak's Lab"
    fat_man = "Talk to the fat man at (13,17)"
    # turn 339 as logged, and today without the place it was written in
    assert adapter.spot_of(fat_man) == "Here in Viridian City, (13,17) is off screen now."
    assert adapter.spot_of(fat_man, about=None, written=lab) == (
        "(13,17) was written while you were in Pallet Town - Professor Oak's Lab; you are in Viridian City now.")
    # something here at the coordinates is still said
    assert adapter.spot_of("Go to the door at (36,19)", about=None, written=lab) == (
        "(36,19) was written while you were in Pallet Town - Professor Oak's Lab. Here in Viridian City, (36,19) "
        "is off screen; it is a door to Viridian City - Mart, used 34 times.")
    # the goal names this place, or was written here: as before
    boy = "Talk to the boy at (17,22) in Viridian City"
    assert adapter.spot_of(boy, about=None, written=lab) == adapter.spot_of(boy)
    assert adapter.spot_of(fat_man, about=None, written="Viridian City") == adapter.spot_of(fat_man)
    # the place it was written in holds something there: that place is described
    assert adapter.spot_of("Read the sign at (16,16)", about=None, written="Pallet Town") == (
        'In Pallet Town, (16,16) is a sign that says "OAK POKéMON RESEARCH LAB". You are in Viridian City now.')
