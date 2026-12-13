"""Fix pack 3, messages, notices, replies and the goal menu (WP8.59; the audits of Dec 12 to 13, 2026).

States and records are built by ``tools/build_wp859_fixtures.py`` from the Terra, Luna and small-model games."""
import json
import shutil
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from harness.core.config import StuckConfig
from harness.core.interfaces import Choose, WalkAround
from harness.core.stuck import StuckDetector
from harness.gen3.facts import fingerprint

FIX = Path(__file__).parent / "fixtures" / "wp859"


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


def _resume(adapter, tmp_path, name):
    state = tmp_path / f"{name}.state"
    shutil.copy(FIX / f"{name}.state", state)
    shutil.copy(FIX / f"{name}.state.adapter.json", f"{state}.adapter.json")
    adapter.resume(state, keep_memory=True)
    return adapter.observe()


def _act(adapter, actions):
    from harness.core.reply import _parse_item
    items = [y for i, x in enumerate(actions)
             for y in _parse_item(x, i, pathfinder=True, menu_choice=True, explore=True, naming=True)]
    return adapter.act(items, auto_advance_text=True, walk_around=WalkAround())


# ---- items 38 and 39: a repeat that changed something is no repeat ---------------------------------------------------

def _facts_of(r):
    """The facts ``fingerprint`` reads, from a record of ``safari_records.json``."""
    battle = None if r["battlers"] is None else NS(battlers=[
        NS(**{k: b[k] for k in ("side", "battler", "species_id", "level", "hp", "max_hp", "status")},
           moves=[NS(pp=n) for n in b["pp"]]) for b in r["battlers"]])
    return NS(mode_state=NS(mode=r["mode"], detail=r["detail"], text=r["text"], text_printing=False,
                            waiting_for=r["waiting_for"]),
              snapshot=NS(map_group=r["map"][0], map_num=r["map"][1], x=r["x"], y=r["y"], facing=r["facing"],
                          dex_owned=r["owned"]),
              battle=battle, progress=frozenset(r["progress"]), data={"safari": r["safari"]} if r["safari"] else {})


def _replay(records):
    det, last, out = StuckDetector(StuckConfig()), None, []
    for r in records:
        s = det.observe(r["turn"], fingerprint(_facts_of(r)), r["progress"], actions=last, novelty=None,
                        place=r["location"])
        last = [json.dumps(r["actions"])]
        out.append(s)
    return out


def test_safari_balls_thrown_are_no_stuck_repeat():
    """Terra T17485 and T17490: the third ball at a Parasect at full HP was told "You have been in this exact
    situation 3 times recently ... Try something different", and the model threw a rock."""
    records = json.loads((FIX / "safari_records.json").read_text())
    assert [r["turn"] for r in records if r["nudge"]] == [17485, 17490]     # as the run was told
    assert not any(s.nudge for s in _replay(records))
    # the same menu with no ball thrown between is still one
    same = [dict(records[7], turn=i) for i in range(1, 4)]
    assert [bool(s.nudge) for s in _replay(same)] == [False, False, True]


def _overworld(**kw):
    r = dict(map=[3, 19], x=5, y=5, facing="up", mode="overworld", detail="free", text=None, waiting_for="free",
             battlers=None, progress=["exp:100", "bag:a", "tile:3.19:5,5"], owned=3, safari=None)
    r.update(kw)
    return fingerprint(_facts_of(r))


def test_the_situation_holds_what_a_repeat_can_have_changed():
    base = _overworld()
    assert base == _overworld()
    assert base != _overworld(progress=["exp:120", "bag:a", "tile:3.19:5,5"])      # a battle won
    assert base != _overworld(progress=["exp:100", "bag:b", "tile:3.19:5,5"])      # an item used
    assert base != _overworld(owned=4)
    a, b = (_overworld(safari={"balls": 20, "steps": n}) for n in (400, 392))
    assert a != b
    # money, flags and vars are not part of it: the Strength flag is set and cleared at every boulder
    assert base == _overworld(progress=["exp:100", "bag:a", "tile:3.19:5,5", "flags:9", "money:1", "vars:x"])


def test_a_menu_the_reader_cannot_list_is_told_apart_by_its_picture():
    """Terra T21657: the ferry's list in the island harbours reads only its question, on every page of the list."""
    from PIL import Image
    r = dict(map=[32, 5], x=8, y=6, facing="up", mode="overworld", detail="multichoice", waiting_for="menu",
             text="Ahoy, there!\nWhere do you want to sail?", battlers=None, progress=["exp:1"], owned=3, safari=None)
    one, two = (Image.new("RGB", (240, 160), c) for c in ((0, 0, 0), (200, 200, 200)))
    assert fingerprint(_facts_of(r), one) != fingerprint(_facts_of(r), two)
    r["text"] += "\n> SEVEN ISLAND\n  OTHER"
    assert fingerprint(_facts_of(r), one) == fingerprint(_facts_of(r), two)


def _walk(places):
    """The detector over a walk through ``places`` (a name per turn; each place one situation)."""
    det = StuckDetector(StuckConfig())
    return [bool(det.observe(i, p, {"p"}, actions=["A"], novelty=None, place=p).nudge)
            for i, p in enumerate(places, 1)]


def test_trips_to_different_places_are_no_repeat_but_a_door_is():
    assert _walk(["hall", "room 1", "hall", "room 2", "hall", "room 3", "hall"])[:7] == [False] * 7
    # in and out of one door: told on the fifth turn, as before
    assert _walk(["lab", "town"] * 3) == [False, False, False, False, True, False]
    assert _walk(["hall", "hall", "room 1", "hall"])[3]     # stayed once, left once: three times the same


def test_the_windows_places_survive_a_save():
    det = StuckDetector(StuckConfig())
    for i, p in enumerate(["hall", "room 1", "hall", "room 2"], 1):
        det.observe(i, p, {"p"}, novelty=None, place=p)
    state = json.loads(json.dumps(det.state()))
    assert not StuckDetector.from_state(StuckConfig(), state).observe(5, "hall", {"p"}, place="hall").nudge
    del state["window_places"]          # a save from before WP8.59
    old = StuckDetector.from_state(StuckConfig(), state)
    assert old.observe(5, "hall", {"p"}, place="hall").nudge


def test_a_species_newly_owned_is_something_new():
    from harness.gen3.explore import novelty_tokens
    from tests.test_explore import _facts
    assert novelty_tokens(_facts(owned=45), None, None) - novelty_tokens(_facts(owned=44), None, None) == {"owned:45"}


@pytest.mark.rom
def test_rom_a_ball_thrown_changes_the_situation(adapter, tmp_path):
    _resume(adapter, tmp_path, "terra_safari_17484")
    before = adapter.fingerprint()
    assert before == adapter.fingerprint()
    r = _act(adapter, [{"choose": "BALL"}])
    facts, _ = adapter.executor.facts()
    if facts.battle is None:
        pytest.skip("the ball held: " + r.feedback)
    assert "25," in adapter.fingerprint().split("safari:")[1]
    assert before != adapter.fingerprint()
