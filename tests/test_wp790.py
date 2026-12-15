"""WP7.90 (fix pack 5, P4): the obstacle record, its contrast sentence, and the truth fix for walks cut by a scripted
battle. The record's lines are reproduced over logged turns of the Luna and Terra games (slices in
``tests/fixtures/wp790/``, built by ``tools/build_wp790_fixtures.py``) and driven through ``act`` on real saves."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from harness.core.config import ConfigError, HelpConfig
from harness.gen3.obstacles import (NOTHING_WORDS, ObstacleRecord, contrast_words, ground_bits, stamp_changes,
                                    stamp_from_parts)

FIX = Path(__file__).parent / "fixtures" / "wp790"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import obstacles_from_log as ofl  # noqa: E402


def stamp(boulders=((5, 5),), moves=("Strength",), keys=("Bicycle",), story="s1", ground=None):
    return stamp_from_parts(story, list(boulders), ground, list(moves), list(keys))


def walk_tries(book, n, *, start=0, tile=(34, 9), part="middle part", st=None, what="(36,17)"):
    for i in range(n):
        act = start + i + 1
        book.begin_act("1.40", tile)
        book.walk_failed("1.40", "Victory Road - 2F", what, part, tile, "closed_off", act, st or stamp())
        book.end_act("1.40", tile, act + 1)
        book.reading("1.40", tile, True, act + 1, lambda: st or stamp())


# ---- the pure record ---------------------------------------------------------------------------------------------------

def test_a_walk_with_no_way_is_shown_from_the_third_ask_with_nothing_changed():
    book = ObstacleRecord()
    walk_tries(book, 2)
    assert book.view("1.40", (34, 9), "middle part", True, 3, stamp()) is None
    walk_tries(book, 1, start=2)
    v = book.view("1.40", (34, 9), "middle part", True, 4, stamp())
    assert v["why"] == "tried" and v["tries"] == [3] and v["dead"] == [2]
    assert v["text"] == ("You have asked for a walk to (36,17) 3 times from the middle part of this place, each time from "
                         "(34,9), where you stand: no way was found each time, the last time in your last turn. Nothing "
                         f"of these changed between your last 3 asks or since: {NOTHING_WORDS}.")
    assert book.view("1.40", (34, 9), "west part", True, 4, stamp()) is None      # another part: never
    assert book.view("1.40", (34, 9), "middle part", False, 4, stamp()) is None   # a walk record only while free


def test_what_changed_since_the_last_ask_is_named_from_the_true_state():
    book = ObstacleRecord()
    walk_tries(book, 3)
    now = stamp(boulders=((4, 5),), keys=("Bicycle", "TM50 Overheat"))
    text = book.view("1.40", (34, 9), "middle part", True, 4, now)["text"]
    assert text.endswith("Since your last ask: a boulder of this place stands elsewhere: at (4,5) now, not at (5,5); "
                         "you hold other key items or TMs: TM50 Overheat now.")
    assert "Nothing of these changed" not in text


def test_each_part_of_the_stamp_is_compared():
    a = stamp(ground=ground_bits([[0, 1], [1, 1]], lambda b: b == 1))
    assert stamp_changes(a, a) == []
    b = stamp(moves=("Strength", "Surf"), story="s2", ground=ground_bits([[0, 0], [1, 1]], lambda b: b == 1))
    words = stamp_changes(a, b)
    assert any(w.startswith("the ground here changed") for w in words)
    assert "your Pokémon know other moves: Surf now" in words
    assert "a flag or var of the game's story changed" in words
    assert stamp_changes(None, a) == []                       # nothing to compare with: nothing claimed


def test_a_walk_that_presses_something_ends_the_record_of_its_target():
    book = ObstacleRecord()
    walk_tries(book, 4)
    book.walk_went("1.40", "(36,17)")
    assert book.view("1.40", (34, 9), "middle part", True, 6, stamp()) is None
    assert book.to_json() == {"obstacles": []}


def test_arriving_and_coming_back_to_a_tile_it_was_asked_from():
    book = ObstacleRecord()
    walk_tries(book, 3)
    book.begin_act("1.40", (34, 9))
    book.end_act("1.41", (5, 5), 5)                          # through the stairs
    book.reading("1.41", (5, 5), True, 5, stamp)
    book.begin_act("1.41", (5, 5))
    book.end_act("1.40", (34, 9), 6)                         # and back
    assert book.view("1.40", (34, 9), "middle part", True, 6, stamp())["why"] == "arrived"
    book.begin_act("1.40", (34, 9))
    book.end_act("1.40", (33, 9), 7)
    assert book.view("1.40", (33, 9), "middle part", True, 7, stamp()) is None    # not a tile it was asked from
    book.begin_act("1.40", (33, 9))
    book.end_act("1.40", (34, 9), 8)
    assert book.view("1.40", (34, 9), "middle part", True, 8, stamp())["why"] == "at"


def stop_cycle(book, act, trigger=(11, 15), back=(11, 14), free_after=True):
    book.begin_act("2.6", back)
    book.stop_met("2.6", "Pokémon Tower - 6F", trigger, back, "Be gone… Intruders…", act)
    book.reading("2.6", trigger, False, act, stamp)          # the scene and the battle it starts
    book.end_act("2.6", trigger, act + 1)
    book.begin_act("2.6", trigger)
    book.reading("2.6", back, True, act + 1, stamp)           # RUN: the game puts the player back
    book.end_act("2.6", back, act + 2)


def test_a_stop_that_puts_the_player_back_counts_once_it_is_over():
    book = ObstacleRecord()
    for i in range(3):
        stop_cycle(book, 1 + 2 * i)
    v = book.view("2.6", (11, 14), None, True, 7, stamp())
    assert v["why"] == "tried" and v["tries"] == [3]
    assert v["text"].startswith('Stepping onto (11,15) showed "Be gone… Intruders…" 3 times, the last time in your last '
                                "turn; each time, once it was over and you could walk again, the game had put you back "
                                "at (11,14).")


def test_a_stop_passed_ends_its_record_and_a_map_change_drops_a_pending_one():
    book = ObstacleRecord()
    for i in range(3):
        stop_cycle(book, 1 + 2 * i)
    book.begin_act("2.6", (11, 14))
    book.stop_met("2.6", "Pokémon Tower - 6F", (11, 15), (11, 14), "Be gone… Intruders…", 8)
    book.reading("2.6", (11, 15), True, 9, stamp)            # free on the trigger: the way was not shut
    assert book.to_json() == {"obstacles": []}
    book.stop_met("2.6", "Pokémon Tower - 6F", (11, 15), (11, 14), "Be gone… Intruders…", 10)
    book.reading("2.5", (18, 10), True, 11, stamp)            # carried to another map: no try
    assert book.to_json() == {"obstacles": []}


def test_while_not_free_only_a_stop_the_last_act_tried_is_shown():
    book = ObstacleRecord()
    for i in range(3):
        stop_cycle(book, 1 + 2 * i)
    walk_tries(book, 3, start=10, tile=(11, 14), part=None)
    book.begin_act("2.6", (11, 14))                           # a step into the scene: the act ends in it
    book.stop_met("2.6", "Pokémon Tower - 6F", (11, 15), (11, 14), "Be gone… Intruders…", 19)
    book.reading("2.6", (11, 15), False, 19, stamp)
    book.end_act("2.6", (11, 15), 20)
    assert book.view("2.6", (11, 15), None, False, 20, stamp()) is None
    # RUN, then the same step: one act completes a try and ends in the scene again
    book.begin_act("2.6", (11, 15))
    book.reading("2.6", (11, 14), True, 20, stamp)
    book.stop_met("2.6", "Pokémon Tower - 6F", (11, 15), (11, 14), "Be gone… Intruders…", 20)
    book.reading("2.6", (11, 15), False, 20, stamp)
    book.end_act("2.6", (11, 15), 21)
    v = book.view("2.6", (11, 15), None, False, 21, stamp())
    assert v["why"] == "tried" and v["tries"] == [4] and len(v["obstacles"]) == 1 and v["contrast"] is None


def test_the_contrast_quotes_only_the_players_own_openings_in_the_region_once_per_visit():
    openings = [{"map": "1.39", "place": "Victory Road - 1F", "switch": [20, 16], "tiles": [[12, 14], [12, 15]],
                 "times": 4, "last": 100},
                {"map": "3.1", "place": "Route 23", "switch": [1, 1], "tiles": [[2, 2]], "times": 1, "last": 120}]
    assert contrast_words(openings, "Victory Road - 2F", 156) == (
        "What has changed such an answer before, in your own record: in Victory Road - 1F, (12,14..15) opened right after "
        "you pushed a boulder onto (20,16) (4 times, the last time 56 turns ago).")
    assert contrast_words(openings, "Pokémon Tower - 6F", 156) is None
    book = ObstacleRecord()
    walk_tries(book, 3)
    first = book.view("1.40", (34, 9), "middle part", True, 4, stamp(), openings)
    again = book.view("1.40", (34, 9), "middle part", True, 4, stamp(), openings)
    assert first["contrast"] and again["contrast"] is None


def test_the_sidecar_round_trip_and_an_old_sidecar():
    book = ObstacleRecord()
    walk_tries(book, 3)
    for i in range(3):
        stop_cycle(book, 10 + 2 * i)
    data = json.loads(json.dumps(book.to_json()))
    back = ObstacleRecord()
    back.load_json(data)
    assert back.to_json() == data
    back.load_json(None)
    assert back.to_json() == {"obstacles": []}


# ---- over the logs -------------------------------------------------------------------------------------------------------

def _views(name):
    return {r["turn"]: r for r in ofl.replay(FIX / name)}


def test_luna_tower_6f_fires_by_T13112_and_is_silent_while_wild_battles_cut_the_walk_to_the_stairs():
    views = _views("luna_tower_13100_13130")
    fired = [t for t in sorted(views) if views[t]["view"]]
    assert fired[0] == 13112 and views[13112]["view"]["why"] == "tried"
    assert views[13112]["view"]["text"].startswith('Stepping onto (11,15) showed "Be gone… Intruders…" 3 times')
    assert "the game had put you back at (11,14)" in views[13112]["view"]["text"]
    assert not any(views[t]["view"] for t in range(13121, 13126))
    assert "or (12,16)" in views[13120]["view"]["text"] and "3 times" not in views[13120]["view"]["text"]


def test_terra_vr2f_is_shown_on_the_asks_and_silent_while_the_pushes_open_the_way():
    views = _views("terra_vr2f_15480_16016")
    assert views[15526]["view"]["text"].startswith("You have asked for a walk to (36,17) 3 times from the middle part")
    assert "(36,17) 4 times" in views[15997]["view"]["text"]
    assert "Between your last two asks: a flag or var of the game's story changed." in views[15997]["view"]["text"]
    assert not any(views[t]["view"] for t in range(16009, 16014))
    assert views[16014]["view"] is None and not any("(36,17)" in json.dumps(r["shown"]) for t, r in views.items()
                                                    if t > 16013)


# ---- config, prompt, loop -------------------------------------------------------------------------------------------------

RECORD = {"text": "You have asked for a walk to (36,17) 3 times in this place: no way was found each time.",
          "contrast": "What has changed such an answer before, in your own record: x.", "why": "tried",
          "obstacles": ["walk|1.40|(36,17)|"], "tries": [3], "dead": [2]}


def test_the_switches_are_opt_in_and_need_their_parents():
    from harness.core.config import OPT_IN_SWITCHES, PRESETS
    from harness.core.switch_info import SWITCH_INFO
    assert {"obstacle_record", "obstacle_contrast"} <= OPT_IN_SWITCHES
    assert not any(v.get("obstacle_record") or v.get("obstacle_contrast") for v in PRESETS.values())
    assert SWITCH_INFO["obstacle_record"].needs == ("ram_facts",)
    assert SWITCH_INFO["obstacle_contrast"].needs == ("obstacle_record",)
    with pytest.raises(ConfigError, match="obstacle_record"):
        HelpConfig(preset="pixels_only", obstacle_record=True)
    with pytest.raises(ConfigError, match="obstacle_contrast"):
        HelpConfig(preset="full", obstacle_contrast=True)


def test_the_section_follows_the_result_only_under_the_switch_and_the_contrast_under_its_own(tmp_path):
    from tests.test_prompt import build, make_config

    def text(obstacles, **on):
        return build(make_config(**on), tmp_path, obstacles=obstacles).text
    off = text(None)
    assert text(RECORD) == off == text(None, obstacle_record=True)
    on = text(RECORD, obstacle_record=True)
    section = "## Tried before here\n" + RECORD["text"]
    assert on.index("## Result of your last action") < on.index(section)
    assert RECORD["contrast"] not in on
    assert on.replace("\n\n" + section, "") == off
    both = text(RECORD, obstacle_record=True, obstacle_contrast=True)
    assert section + " " + RECORD["contrast"] in both


def test_the_loop_logs_the_answer_whatever_the_switch_says(tmp_path):
    from tests.test_goal_check import RoomsGame, run
    from tests.test_knowledge_loop import kb_reply
    from tests.test_loop import last_user_text

    class Game(RoomsGame):
        def obstacle_record(self):
            return dict(RECORD)
    turns = [kb_reply(goals=["Go on"]), kb_reply()]
    model, records = run(tmp_path / "on", Game(), turns, obstacle_record=True)
    assert "## Tried before here" in last_user_text(model.of("turn")[1])
    assert records[1].extra["obstacle_record"] == {**RECORD, "shown": True, "contrast_shown": False}
    model, records = run(tmp_path / "off", Game(), turns)
    assert "Tried before here" not in last_user_text(model.of("turn")[1])
    assert records[1].extra["obstacle_record"]["shown"] is False
    _, records = run(tmp_path / "none", RoomsGame(), turns, obstacle_record=True)
    assert all("obstacle_record" not in r.extra for r in records)


# ---- through act ------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


def _resume(adapter, tmp_path, src: Path):
    state = tmp_path / src.name
    shutil.copy(src, state)
    shutil.copy(f"{src}.adapter.json", f"{state}.adapter.json")
    adapter.resume(state, keep_memory=True)
    adapter.observe()


def _act(adapter, *items):
    from harness.core.interfaces import WalkAround
    from harness.core.reply import _parse_item
    out = adapter.act([y for i, x in enumerate(items) for y in _parse_item(x, i, pathfinder=True, menu_choice=True)],
                      auto_advance_text=True, walk_around=WalkAround())
    adapter.observe()
    return out


@pytest.mark.rom
def test_rom_the_tower_ghost_is_recorded_after_three_returns_and_no_walk_is_told_to_resend(adapter, tmp_path):
    """Luna's T14910 save, in the Marowak ghost's scripted battle (``tests/fixtures/wp775``): before WP7.75 each walk
    the ghost's scene cut read "send the same walk_to again" (889 times on 6F); now no result says so, and from the
    third time the game put the player back the record is shown, also while the act ends in the ghost's battle."""
    _resume(adapter, tmp_path, Path(__file__).parent / "fixtures" / "wp775" / "luna_tower6f_14910.state")
    r = _act(adapter, {"button": "B"}, {"choose": "RUN"})
    assert adapter.obstacle_record() is None
    seen = []
    for i in range(3):
        r = _act(adapter, {"walk_to": [11, 16]})
        assert "cut short" not in r.feedback and "send the same walk_to again" not in r.feedback
        assert "a dialog opened" in r.feedback
        r = _act(adapter, {"choose": "RUN"})
        seen.append(r.details.get("obstacles"))
    assert seen[-1] == {"tries": [["stop|1.93|Be gone… Intruders…|", 3, 2]]}
    v = adapter.obstacle_record()
    assert v["why"] == "tried" and v["text"].startswith('Stepping onto (11,15) showed "Be gone… Intruders…" 3 times')
    assert "the game had put you back at (11,14)" in v["text"] and NOTHING_WORDS in v["text"]
    r = _act(adapter, {"walk_to": [11, 16]}, {"choose": "RUN"})   # the message stops the act before RUN
    assert "was not run" in r.feedback and adapter.obstacle_record() is None
    r = _act(adapter, {"choose": "RUN"}, {"walk_to": [11, 16]})   # a try completed, and the act ends in the scene again
    assert "cut short" not in r.feedback
    v = adapter.obstacle_record()
    assert adapter._reading[0].mode == "battle" and v is not None and "4 times" in v["text"]


@pytest.mark.rom
def test_rom_vr2f_asks_are_recorded_and_a_change_is_named(adapter, tmp_path):
    """Terra's T15996 save on Victory Road 2F (``tests/fixtures/wp790``): three walk_to (36,17) with no way give the
    record; a TM put in the bag between asks is named as what changed, from RAM."""
    _resume(adapter, tmp_path, FIX / "terra_vr2f_15996.state")
    for i in range(3):
        r = _act(adapter, {"walk_to": [36, 17]})
        assert r.feedback.startswith("No way to (36,17)")
    v = adapter.obstacle_record()
    assert v["why"] == "tried" and v["text"].startswith(
        "You have asked for a walk to (36,17) 3 times from the middle part of this place, each time from (34,19)")
    assert NOTHING_WORDS in v["text"]
    adapter.operator_command("give TM01")
    adapter.observe()
    _act(adapter, {"button": "LEFT"})
    _act(adapter, {"button": "RIGHT"})
    v = adapter.obstacle_record()
    assert v["why"] == "at" and "Since your last ask: you hold other key items or TMs: TM01" in v["text"]
    saved = tmp_path / "after.state"
    adapter.save_checkpoint(saved)
    side = json.loads(Path(f"{saved}.adapter.json").read_text(encoding="utf-8"))
    assert [o["tries"] for o in side["obstacles"]["obstacles"]] == [3]
