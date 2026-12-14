"""The record of ground the player opened with a boulder (WP8.60, ``harness/gen3/progress.py``; switch
``progress_record``). The log tests feed real turns (``tests/fixtures/wp860/log.json``) through the rebuild; the ROM tests
play the same turns through ``act`` from ``tools/build_wp860_fixtures.py``'s states and compare."""
import json
import shutil
import sys
from pathlib import Path

import pytest

from harness.core.config import ConfigError, HelpConfig
from harness.gen3.progress import ProgressRecord, Run, region, tiles_words

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import progress_from_log as pl  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "wp860"
WHOLE = "DRRRRRUURRRRRRRUURD"
SHUT = 0x400


class Maps:
    """``RomMaps.of`` from the fixture."""

    def __init__(self, data):
        self.data = {k: ({i: tuple(t) for i, t in homes}, {tuple(t): (v, [tuple(o) for o in opened]) for t, v, opened in sw},
                         tuple(size)) for k, (homes, sw, size) in data.items()}

    def of(self, key):
        return self.data.get(key, ({}, {}, (60, 60)))


@pytest.fixture(scope="module")
def log():
    return json.loads((FIX / "log.json").read_text(encoding="utf-8"))


def _rebuilt(log, name, last=10 ** 9):
    rb = pl.Rebuild(Maps(log["maps"]))
    for r in log[name]:
        if r["turn"] > last:
            rb.see(r)
            break
        rb.feed(r)
    return rb


# ---- a small room by hand: a boulder starts at (2,2), a switch at (4,3) opens (6,1..2) ------------------------------

def _rows(open_=False):
    rows = [[0] * 8 for _ in range(6)]
    for y in (1, 2):
        rows[y][6] = 0 if open_ else SHUT
    return rows


class Room:
    def __init__(self):
        self.p, self.act, self.var, self.key, self.place = ProgressRecord(), 0, 0, "1.39", "Cave - 1F"

    def see(self, tile=(0, 0), wiped=False, field=True, place=None, key=None):
        self.place, self.key = place or self.place, key or self.key
        self.p.see(self.key, self.place, tile, _rows(self.var) if field else None, self.act, lambda v: self.var, wiped)

    def push(self, *path, boulder=5, home=(2, 2)):
        for a, b in zip(path, path[1:]):
            self.act += 1
            if b == (4, 3):
                self.var = 100
            self.see()
            self.p.pushed(boulder, a, b, home, self.act, lambda t: 7 if t == (4, 3) else None)

    def text(self, at=(2, 2), seen=True, reach=lambda t: True):
        return self.p.text(self.key, _rows(self.var) if self.key == "1.39" else [[0]], self.act, reach=reach,
                           boulder=lambda i: (at, seen) if at else None)


WAY = ((2, 2), (3, 2), (4, 2), (4, 3))


def _solved():
    r = Room()
    r.see()
    r.push(*WAY)
    return r


def _closed(r, place="Road 23", wiped=False):
    """Away to ``place``, which sets the switch back, and into the room again."""
    if wiped:
        r.p.wiped()
    r.act += 1
    r.var = 0
    r.see(place=place, key="3.42")
    r.act += 1
    r.see(place="Cave - 1F", key="1.39")
    return r


def test_an_opening_keeps_the_pushes_and_is_told_as_history_once_it_is_blocked_again():
    r = _solved()
    o = r.p.openings["1.39", (4, 3)]
    assert (o.tiles, o.times, [(x.start, x.moves, x.whole) for x in o.runs]) == ([(6, 1), (6, 2)], 1, [((2, 2), "RRD", True)])
    assert r.text()["here"] is None and r.text()["standing"] == \
        "Cave - 1F: (6,1..2) are open since you pushed the boulder onto (4,3) in your last turn."
    r.act += 1
    r.see((6, 1))
    r.see(place="Cave - 2F", key="1.40")
    assert r.text()["standing"].endswith("in your last turn; you have walked through.")
    _closed(r)
    out = r.text()
    assert out["standing"] is None
    assert out["here"] == ("(6,1..2) opened here as you pushed a boulder onto the floor switch at (4,3): once, last 3 turns "
                           "ago, and you went on to Cave - 2F. It took 3 pushes from the boulder's starting tile (2,2): "
                           "standing at (1,2), RIGHT to (4,2); at (4,1), DOWN to (4,3). Blocked now; that boulder is on "
                           "that tile.")


def test_the_text_never_tells_the_chain_as_if_the_boulder_were_at_its_start():
    r = _closed(_solved())
    assert "The boulder is at (4,2) now, where it also stood then; from there it took 1 push: standing at (4,1), DOWN to (4,3)." \
        in r.text((4, 2))["here"]
    assert r.text((5, 2))["here"].endswith("that boulder is at (5,2), where it never stood in those pushes.")
    assert r.text((2, 2), seen=False)["here"].endswith("that boulder is not on the screen.")
    assert r.text(None) == {"here": None, "standing": None, "why_not": ["(4,3): the boulder is gone"]}
    assert r.text(reach=lambda t: False)["why_not"] == ["(4,3): no walk from here to where the pushes began"]
    # on the way, but no walk to the next standing tile: the whole run, with where the boulder is
    assert r.text((4, 2), reach=lambda t: t == (1, 2))["here"].endswith("that boulder is at (4,2).")


def test_a_run_with_a_gap_or_from_elsewhere_is_never_told():
    r = Room()
    r.see()
    r.push((4, 2), (4, 3))                                   # found on its way: not from its starting tile
    _closed(r)
    assert r.text()["here"] is None and r.text()["why_not"] == ["(4,3): no whole run of pushes witnessed"]
    r.push((2, 2), (3, 2))
    r.push((4, 2), (4, 3))                                   # a push between was not seen
    assert r.p.openings["1.39", (4, 3)].times == 2 and not r.p.openings["1.39", (4, 3)].runs


def test_the_shortest_whole_run_is_kept_as_it_was_made_and_two_are_never_joined():
    r = Room()
    r.see()
    r.push((2, 2), (3, 2), (2, 2), (3, 2), (4, 2), (4, 3))   # a detour stays in
    _closed(r)
    assert "It took 5 pushes" in r.text()["here"] and "RIGHT to (3,2); at (4,2), LEFT to (2,2); at (1,2), RIGHT to (4,2)" in r.text()["here"]
    r.push(*WAY)
    _closed(r)
    assert [x.moves for x in r.p.openings["1.39", (4, 3)].runs] == ["RRD", "RLRRD"]
    assert "2 times" in r.text()["here"] and "The shortest took 3 pushes" in r.text()["here"]


def test_losses_are_counted_once_each_by_where_the_player_had_gone():
    r = _closed(_solved())
    r.push(*WAY)
    _closed(r)
    r.push(*WAY)
    _closed(r, wiped=True)                                   # whited out, then came back through the same road: one loss
    r.push(*WAY)
    assert r.p.openings["1.39", (4, 3)].lost == {"Road 23": 2, "*": 1}
    assert r.text()["standing"].endswith("Opened earlier, it was blocked again 2 times after you had gone to Road 23, "
                                         "once after you had whited out.")


def test_nothing_is_said_in_another_region_or_without_a_record():
    assert ProgressRecord().text("1.39", _rows(), 5) is None
    r = _solved()
    r.see(place="Pallet Town", key="3.0")                    # still open, but not here
    assert r.text() is None
    assert region("Victory Road - 2F") == "Victory Road" and tiles_words([(12, 14), (12, 15)]) == "(12,14..15)"


def test_a_switch_whose_ground_opens_a_reading_later_counts_for_that_push():
    r = Room()
    r.see()
    r.push((2, 2), (3, 2), (4, 2))
    r.act += 1
    r.see()
    r.p.pushed(5, (4, 2), (4, 3), (2, 2), r.act, lambda t: 7 if t == (4, 3) else None)
    assert not r.p.openings
    r.var = 100
    r.see()
    assert [x.moves for x in r.p.openings["1.39", (4, 3)].runs] == ["RRD"]


def test_the_sidecar_round_trip_the_merge_and_an_old_sidecar():
    r = _closed(_solved())
    r.push((2, 2), (3, 2))
    data = json.loads(json.dumps(r.p.to_json()))
    q = ProgressRecord()
    q.load_json(data)
    assert q.to_json() == data
    r.p = q                                                  # the run going on goes on after a load
    r.push((3, 2), (4, 2), (4, 3))
    assert r.p.openings["1.39", (4, 3)].times == 2 and r.p.openings["1.39", (4, 3)].standing
    r.p.load_json(data)                                      # an earlier save: what stands is the save's, what was learned stays
    o = r.p.openings["1.39", (4, 3)]
    assert o.standing is None and o.times == 2
    r.p.load_json(None)                                      # a sidecar from before WP8.60
    assert r.p.openings["1.39", (4, 3)].times == 2 and not r.p.run
    r.p.reset()
    assert r.p.to_json() == ProgressRecord().to_json()


# ---- the rebuild from logs --------------------------------------------------------------------------------------------

def test_the_logged_openings_rebuild_into_whole_contiguous_runs(log):
    rb = _rebuilt(log, "luna_1f")
    assert [(o["turn"], o["moves"], o["whole"], o["tiles"]) for o in rb.openings] == [(40402, WHOLE, True, "(12,14..15)")]
    assert not rb.gaps and not rb.unlike
    rb = _rebuilt(log, "luna_2f")                            # T36842: the push, a walk and a battle in one act
    assert [(o["turn"], o["moves"], o["whole"]) for o in rb.openings] == [(36842, "DLLDLL", True)]
    assert rb.record.openings["1.40", (2, 19)].on == {"Victory Road - 3F": 1}
    for o in rb.openings:
        assert Run(0, tuple(o["from"]), o["moves"]).tiles[-1] == tuple(o["switch"])


def test_pushes_a_result_line_left_out_are_put_back_and_counted(log):
    rb = _rebuilt(log, "terra_1f")
    assert "then ..., then" in next(r for r in log["terra_1f"] if r["turn"] == 7534)["feedback"]
    assert rb.filled == 3 and rb.openings[0]["moves"] == WHOLE and rb.openings[0]["whole"]


def test_a_gap_the_log_does_not_settle_starts_a_run_that_is_not_whole(log):
    turns = [r for r in log["luna_1f"] if r["turn"] != 40394]             # (12,17) to (15,17) missing
    rb = _rebuilt({**log, "cut": turns}, "cut")
    assert [g["turn"] for g in rb.gaps] == [40396] and not rb.openings[0]["whole"]
    assert not rb.record.openings["1.39", (20, 16)].runs


def test_the_rebuild_takes_nothing_from_after_the_turn(log):
    assert not _rebuilt(log, "luna_1f", last=40401).record.openings
    assert _rebuilt(log, "luna_1f", last=40402).record.openings


def test_the_committed_records_are_whole_and_belong_to_the_points_starts():
    data = json.loads(pl.RECORDS.read_text(encoding="utf-8"))["records"]
    points = json.loads(pl.POINTS.read_text(encoding="utf-8"))["points"]
    for p in points:
        if p.get("start"):
            assert pl.record_for(ROOT / p["trial"], p["start"]["turn"]) is not None, p["id"]
    for entry in data.values():
        for o in entry["openings"]:
            for r in o["runs"]:
                assert r["whole"] and Run.from_json(r).tiles[-1] == tuple(o["switch"])
    assert pl.record_for(Path("nowhere/trial_1"), 1) is None


def test_a_continuation_start_without_a_record_is_given_the_rebuilt_one(tmp_path):
    from types import SimpleNamespace
    import continue_from as cf
    p = next(q for q in json.loads(pl.POINTS.read_text(encoding="utf-8"))["points"] if q["id"] == "L36279")
    state = tmp_path / "x.state"
    side = tmp_path / "x.state.adapter.json"
    start = cf.Start(state, p["start"]["turn"], "replayed")
    side.write_text(json.dumps({"progress": {"openings": []}}), encoding="utf-8")
    game = SimpleNamespace(progress=ProgressRecord())
    cf.give_progress(game, ROOT / p["trial"], start)
    assert not game.progress.openings                        # the save has its own
    side.write_text("{}", encoding="utf-8")
    cf.give_progress(game, ROOT / p["trial"], start)
    assert game.progress.openings["1.40", (2, 19)].times == 2
    cf.give_progress(SimpleNamespace(), ROOT / p["trial"], start)                # a game without the record


# ---- the switch and the prompt ----------------------------------------------------------------------------------------

PROGRESS = {"here": "H line.", "standing": "S line.", "why_not": ["x"]}


def test_the_switch_needs_ram_facts_and_is_opt_in():
    from harness.core.config import OPT_IN_SWITCHES
    from harness.core.switch_info import SWITCH_INFO
    assert "progress_record" in OPT_IN_SWITCHES and SWITCH_INFO["progress_record"].needs == ("ram_facts",)
    with pytest.raises(ConfigError, match="progress_record"):
        HelpConfig(preset="pixels_only", progress_record=True)


SECTIONS = "## What you did here before\nH line.\n\n## Standing now because of what you did\nS line."


@pytest.mark.parametrize("kb", [True, False])
def test_two_sections_after_the_goals_only_under_the_switch(kb, tmp_path):
    from harness.core.memory import KnowledgeBase
    from tests.test_prompt import build, make_config
    knowledge = KnowledgeBase()
    knowledge.apply(["go on"], [], turn=1)
    base = {"knowledge_base": True, "notes": False} if kb else {}

    def text(on, progress):
        config = make_config(**base, **({"progress_record": True} if on else {}))
        return build(config, tmp_path, progress=progress, **({"knowledge": knowledge} if kb else {})).text
    nothing = {**PROGRESS, "here": None, "standing": None}
    assert text(False, PROGRESS) == text(False, None) == text(True, None) == text(True, nothing)
    on = text(True, PROGRESS)
    at = on.index(SECTIONS)
    assert at < on.index("## Recent turns") and (not kb or on.index("## Your goals") < at)
    assert on.replace(SECTIONS + "\n\n", "") == text(False, None)


def test_the_reflection_shows_them_too_under_the_switch():
    from harness.core.prompt import ReflectionReason, build_reflection_prompt
    from tests.test_knowledge import refl_config, sample_kb, transcript
    from tests.test_prompt import ADAPTER_TEXT, observation

    def text(progress, **switches):
        return build_reflection_prompt(refl_config(**switches), ADAPTER_TEXT, observation(), sample_kb(), transcript(),
                                       ReflectionReason(event="a battle ended", turns=3, first=False), progress=progress).text
    assert text(PROGRESS) == text(None) == text(None, progress_record=True)
    on = text(PROGRESS, progress_record=True)
    assert on.index("## Your goals") < on.index(SECTIONS)


def test_the_loop_logs_the_answer_whatever_the_switch_says(tmp_path):
    from tests.test_goal_check import RoomsGame, run
    from tests.test_knowledge_loop import kb_reply
    from tests.test_loop import last_user_text

    class Game(RoomsGame):
        def progress_record(self):
            return dict(PROGRESS)
    turns = [kb_reply(goals=["Go on"]), kb_reply()]
    model, records = run(tmp_path / "on", Game(), turns, progress_record=True)
    assert SECTIONS in last_user_text(model.of("turn")[1])
    assert records[1].extra["progress_record"] == {**PROGRESS, "shown": True}
    model, records = run(tmp_path / "off", Game(), turns)
    assert "What you did here before" not in last_user_text(model.of("turn")[1])
    assert records[1].extra["progress_record"] == {**PROGRESS, "shown": False}
    _, records = run(tmp_path / "none", RoomsGame(), turns, progress_record=True)
    assert all("progress_record" not in r.extra for r in records)


# ---- through act ------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), menu_choice=True)


def _resume(adapter, tmp_path, name):
    for end in (".state", ".state.adapter.json"):
        shutil.copy(FIX / (name + end), tmp_path / (name + end))
    adapter.resume(tmp_path / f"{name}.state", keep_memory=True)
    adapter.observe()


def _act(adapter, *items):
    from harness.core.interfaces import WalkAround
    from harness.core.reply import _parse_item
    out = adapter.act([y for i, x in enumerate(items) for y in _parse_item(x, i, pathfinder=True, menu_choice=True)],
                      auto_advance_text=True, walk_around=WalkAround())
    adapter.observe()
    return out


@pytest.mark.rom
def test_the_opening_of_T40402_is_recorded_at_the_press_and_told(adapter, tmp_path, log):
    _resume(adapter, tmp_path, "luna_vr1f_40401")
    had = adapter.progress.openings["1.39", (20, 16)].times
    here = adapter.progress_record()["here"]                 # the first prompt after a load has it already
    assert "The boulder is at (19,15) now, where it also stood one of those times; from there it took 2 pushes: standing at " \
           "(18,15), RIGHT to (20,15); at (20,14), DOWN to (20,16)." in here
    act = _act(adapter, {"walk_to": [18, 15]}, {"button": "RIGHT", "count": 1})
    assert act.details["progress"] == {"pushes": [[5, 19, 15, 20, 15]]}
    act = _act(adapter, {"walk_to": [20, 14]}, {"button": "DOWN", "count": 1})
    assert act.details["progress"] == {"pushes": [[5, 20, 15, 20, 16]], "opened": [["1.39", 20, 16]]}
    o = adapter.progress.openings["1.39", (20, 16)]
    assert o.times == had + 1 and o.standing and o.var == adapter.profile.var_id("VAR_MAP_SCENE_VICTORY_ROAD_1F")
    rebuilt = _rebuilt(log, "luna_1f").record.openings["1.39", (20, 16)].runs[0]
    assert WHOLE in [r.moves for r in o.runs] and (rebuilt.start, rebuilt.moves) == ((7, 18), WHOLE)
    out = adapter.progress_record()
    assert out["here"] is None and out["standing"].startswith(
        "Victory Road - 1F: (12,14..15) are open since you pushed the boulder onto (20,16) in your last turn.")


@pytest.mark.rom
def test_an_opening_in_an_act_that_ends_in_a_battle_is_kept_and_the_sidecar_carries_it(adapter, tmp_path, log):
    _resume(adapter, tmp_path, "luna_vr2f_36840")
    had = adapter.progress.openings["1.40", (2, 19)].times
    pushes = []
    for r, items in ((36840, [{"button": "DOWN", "count": 1}, {"walk_to": [7, 18]}, {"button": "LEFT", "count": 3}]),
                     (36841, [{"walk_to": [4, 17]}, {"button": "DOWN", "count": 1}, {"walk_to": [5, 19]},
                              {"button": "LEFT", "count": 2}]),
                     (36842, [{"button": "LEFT", "count": 1}, {"walk_to": [34, 9]}])):
        act = _act(adapter, *items)
        pushes += act.details["progress"]["pushes"]
    assert "battle" in act.feedback and "The ground changed" not in next(
        r for r in log["luna_2f"] if r["turn"] == 36842)["feedback"]
    assert act.details["progress"]["opened"] == [["1.40", 2, 19]]
    assert Run(11, (6, 17), "DLLDLL").tiles == [tuple(pushes[0][1:3])] + [tuple(p[3:]) for p in pushes]
    assert adapter.progress_record() is None                 # nothing in battle
    o = adapter.progress.openings["1.40", (2, 19)]
    assert o.times == had + 1 and o.standing
    saved = adapter.progress.to_json()
    adapter.save_checkpoint(tmp_path / "later.state")
    adapter.resume(tmp_path / "later.state", keep_memory=True)
    assert adapter.progress.to_json() == saved
    adapter.resume(tmp_path / "later.state", keep_memory=False)
    assert not adapter.progress.openings


@pytest.mark.rom
def test_a_look_around_leaves_the_record_as_it_was(adapter, tmp_path):
    _resume(adapter, tmp_path, "luna_vr1f_40401")
    before = adapter.progress.to_json()
    snap = adapter.snapshot()
    _act(adapter, {"walk_to": [18, 15]}, {"button": "RIGHT", "count": 1})
    assert adapter.progress.to_json() != before
    adapter.restore(snap)
    assert adapter.progress.to_json() == before
    _act(adapter, {"walk_to": [18, 15]}, {"button": "RIGHT", "count": 1})      # pushes still reach this record
    assert adapter.progress.run[5].moves == WHOLE[:-1]
