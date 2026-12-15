"""Tests for harness.core.stuck: the stuck detector, on synthetic turn sequences."""
import json
import random

import pytest

from harness.core.config import ConfigError, StuckConfig
from harness.core.interfaces import Button, Press
from harness.core.stuck import (
    ESCALATION,
    HELP,
    MAX_REPORTED_TOKENS,
    NUDGE,
    RETHINK,
    STATE_VERSION,
    StuckDetector,
)

START = frozenset({"map:1"})  # tokens on the very first turn: that turn is progress


def run(det, fingerprints, *, tokens=None, start=START):
    """Feed fingerprints one per turn. Turn 0 carries ``start`` (progress);
    later turns carry ``tokens[i]`` if given, else the same ``start`` set (seen)."""
    out = []
    for i, fp in enumerate(fingerprints):
        toks = start if tokens is None or i not in tokens else tokens[i]
        out.append(det.observe(i, fp, toks))
    return out


def fired(statuses, event):
    return [s.turn for s in statuses if event in s.events]


# --- level 1 ---------------------------------------------------------------


def test_one_state_loop_nudges_on_third_turn_then_backs_off():
    det = StuckDetector(StuckConfig())
    st = run(det, ["A"] * 25)
    assert fired(st, NUDGE) == [2, 12, 22]  # once per window of 10, not every turn
    assert [s.level for s in st[:4]] == [0, 0, 1, 1]
    assert all(s.level == 1 for s in st[2:])  # still at level 1 between notices
    assert st[2].nudge == "You have been in this exact situation 3 times recently. Try something different."
    assert st[3].nudge is None
    assert st[2].recurrence == 3 and st[5].recurrence == 6


def test_two_step_loop():
    st = run(StuckDetector(StuckConfig()), ["A", "B"] * 6)
    assert fired(st, NUDGE) == [4]  # A at turns 0, 2, 4
    assert st[3].level == 0 and st[4].level == 1


def test_three_step_loop():
    st = run(StuckDetector(StuckConfig()), ["A", "B", "C"] * 5)
    assert fired(st, NUDGE) == [6]  # A at turns 0, 3, 6


def test_four_state_patrol_fits_in_the_default_window():
    # 3 visits to each state need 9 turns, and the window is 10: caught on turn 8 (the 9th).
    st = run(StuckDetector(StuckConfig()), ["A", "B", "C", "D"] * 4)
    assert fired(st, NUDGE) == [8]


def test_five_state_patrol_does_not_fit_in_the_default_window():
    # 3 visits to each need 11 turns; a window of 10 only ever holds 2 of each.
    det = StuckDetector(StuckConfig())
    st = run(det, ["A", "B", "C", "D", "E"] * 12)
    assert fired(st, NUDGE) == []
    assert max(s.level for s in st) == 0 and max(s.recurrence for s in st) == 2
    # With a window of 11 the same patrol is caught on turn 10.
    st = run(StuckDetector(StuckConfig(level1_window=11)), ["A", "B", "C", "D", "E"] * 4)
    assert fired(st, NUDGE) == [10]


def test_patrol_threshold_follows_config():
    # Four-state patrol, 4 in a window of 20 needs 13 turns.
    cfg = StuckConfig(level1_window=20, level1_count=4)
    st = run(StuckDetector(cfg), ["A", "B", "C", "D"] * 6)
    assert fired(st, NUDGE) == [12]


def test_smallest_legal_thresholds():
    cfg = StuckConfig(level1_window=2, level1_count=2, level2_turns=1, level3_turns=2)
    st = run(StuckDetector(cfg), ["A", "A", "A", "A"], start=START)
    assert fired(st, NUDGE) == [1, 3]
    # A B A in a window of 2 is not a repeat.
    cfg = StuckConfig(level1_window=2, level1_count=2)
    assert fired(run(StuckDetector(cfg), ["A", "B"] * 10), NUDGE) == []
    # count == window: the whole window must be the same situation.
    cfg = StuckConfig(level1_window=4, level1_count=4)
    assert fired(run(StuckDetector(cfg), ["A", "A", "A", "B", "A", "A", "A", "A"]), NUDGE) == [7]


def test_largest_count_equal_window_default_style():
    cfg = StuckConfig(level1_window=10, level1_count=10)
    st = run(StuckDetector(cfg), ["A"] * 12)
    assert fired(st, NUDGE) == [9]


def test_progress_turn_never_nudges_and_progress_rearms():
    det = StuckDetector(StuckConfig())
    toks = {3: frozenset({"map:1", "exp:5"})}
    st = run(det, ["A"] * 6, tokens=toks)
    # Nudge on turn 2; turn 3 is progress (no nudge); turn 4 recurs and is told again at once.
    assert fired(st, NUDGE) == [2, 4]
    assert st[3].progress and st[3].level == 0
    assert st[4].nudge.startswith("You have been in this exact situation 5 times")


def test_nudge_names_what_was_already_tried():
    det = StuckDetector(StuckConfig())
    up = [Press(Button.UP, 3)]
    a = [Press(Button.A)]
    # Turn 0 at A; pressed UP x3 and landed in B; pressed A and landed back in A; etc.
    seq = [("A", None), ("B", up), ("A", a), ("B", up), ("A", a)]
    last = None
    for i, (fp, acts) in enumerate(seq):
        last = det.observe(i, fp, START, actions=acts)
    assert last.nudge == (
        "You have been in this exact situation 3 times recently."
        " Already tried from here: UP x3. Try something different."
    )
    # Distinct lists only, most recent first.
    det = StuckDetector(StuckConfig())
    seq = [("A", None), ("A", [Press(Button.LEFT)]), ("A", [Press(Button.A), Press(Button.B, 2)])]
    for i, (fp, acts) in enumerate(seq):
        s = det.observe(i, fp, START, actions=acts)
    assert s.nudge == (
        "You have been in this exact situation 3 times recently."
        " Already tried from here: A, B x2; LEFT. Try something different."
    )


def test_nudge_without_actions_has_no_tried_clause():
    st = run(StuckDetector(StuckConfig()), ["A"] * 3)
    assert "tried" not in st[2].nudge


def test_nudge_actions_are_cut_and_plain_strings_accepted():
    det = StuckDetector(StuckConfig())
    det.observe(0, "A", START)
    det.observe(1, "A", START, actions="x" * 500)
    s = det.observe(2, "A", START, actions=["UP"])
    assert "x" * 60 + ";" in s.nudge or "x" * 60 + "." in s.nudge
    assert "x" * 61 not in s.nudge


# --- long activity without false alarms -------------------------------------


def test_long_battle_never_nudges_or_reaches_level_2():
    det = StuckDetector(StuckConfig())
    tile = "tile:3.0:6,8"
    st = []
    exp = 1000
    for i in range(200):
        # HP changes the fingerprint every turn; experience appears every 4th turn.
        toks = {"map:3.0", tile}
        if i % 4 == 3:
            exp += 7
            toks.add(f"exp:{exp}")
        st.append(det.observe(i, f"3.0|6,8|battle|hp={200 - i}|Tackle!", toks))
    assert fired(st, NUDGE) == [] and fired(st, RETHINK) == [] and fired(st, HELP) == []
    assert max(s.level for s in st) == 0
    assert max(s.turns_since_progress for s in st) <= 4
    assert det.summary()["stuck_events"] == 0 and det.stuck_events_per_100_turns == 0.0


def test_long_battle_with_slow_experience_stays_under_level_2():
    # Experience only every 100 turns: still below the 150 turn rethink threshold.
    det = StuckDetector(StuckConfig())
    st = []
    for i in range(400):
        toks = {"map:3.0", "tile:3.0:6,8"}
        if i % 100 == 99:
            toks.add(f"exp:{i}")
        st.append(det.observe(i, f"battle|{i}", toks))
    assert max(s.turns_since_progress for s in st) == 99
    assert fired(st, RETHINK) == [] and fired(st, NUDGE) == []


# --- levels 2 and 3 ----------------------------------------------------------


def test_wandering_levels_2_and_3_fire_exactly_at_threshold():
    det = StuckDetector(StuckConfig())
    st = run(det, [f"s{i}" for i in range(700)])
    assert st[0].progress and not any(s.progress for s in st[1:])
    # Turn 0 is progress, so the 150th turn without progress is turn 150.
    assert fired(st, RETHINK) == [150, 300, 450]
    assert fired(st, HELP) == [500]
    assert fired(st, NUDGE) == []
    assert st[149].level == 0 and st[150].level == 2 and st[499].level == 2 and st[500].level == 3
    assert st[699].level == 3
    assert st[150].turns_since_progress == 150
    s = det.summary()
    assert (s["nudges"], s["rethinks"], s["help_requests"]) == (0, 3, 1)
    assert s["stuck_events"] == 4
    assert s["stuck_events_per_100_turns"] == pytest.approx(100 * 4 / 700)
    assert s["turns_at_level"] == [150, 0, 350, 200]


def test_thresholds_come_from_config():
    cfg = StuckConfig(level2_turns=5, level3_turns=12)
    st = run(StuckDetector(cfg), [f"s{i}" for i in range(30)])
    assert fired(st, RETHINK) == [5, 10]
    assert fired(st, HELP) == [12]  # no rethink at or after the help threshold
    cfg = StuckConfig(level2_turns=7, level3_turns=14)
    st = run(StuckDetector(cfg), [f"s{i}" for i in range(30)])
    assert fired(st, RETHINK) == [7] and fired(st, HELP) == [14]


def test_smallest_legal_level_thresholds():
    cfg = StuckConfig(level2_turns=1, level3_turns=2)
    st = run(StuckDetector(cfg), [f"s{i}" for i in range(10)])
    assert fired(st, RETHINK) == [1] and fired(st, HELP) == [2]
    assert [s.level for s in st[:4]] == [0, 2, 3, 3]


def test_progress_after_level_2_starts_a_new_episode():
    det = StuckDetector(StuckConfig())
    tokens = {170: frozenset({"map:1", "map:2"})}
    st = run(det, [f"s{i}" for i in range(500)], tokens=tokens)
    assert fired(st, RETHINK) == [150, 320, 470]  # second episode starts at turn 170
    assert st[170].progress and st[170].level == 0 and st[170].turns_since_progress == 0
    assert st[171].level == 0
    assert fired(st, HELP) == []  # 500 - 170 = 330 < 500


def test_help_fires_once_per_episode():
    det = StuckDetector(StuckConfig())
    tokens = {600: frozenset({"map:1", "map:2"})}
    st = run(det, [f"s{i}" for i in range(1200)], tokens=tokens)
    assert fired(st, HELP) == [500, 1100]
    assert fired(st, RETHINK) == [150, 300, 450, 750, 900, 1050]


# --- skipped turns -----------------------------------------------------------


def test_run_of_skipped_turns_is_not_a_loop():
    det = StuckDetector(StuckConfig())
    st = [det.observe(0, "A", START)]
    for i in range(1, 9):
        st.append(det.observe(i, "A", START, skipped=True))
    assert fired(st, NUDGE) == []
    assert all(s.level == 0 for s in st)
    assert [s.skipped_streak for s in st] == [0, 1, 2, 3, 4, 5, 6, 7, 8]
    assert all(s.skipped for s in st[1:])
    assert st[0].recurrence == 1 and st[1].recurrence == 1
    assert det.summary()["skipped_turns"] == 8


def test_skipped_turns_count_as_no_progress():
    det = StuckDetector(StuckConfig())
    st = [det.observe(0, "A", START)]
    st += [det.observe(i, "A", START, skipped=True) for i in range(1, 501)]
    assert fired(st, RETHINK) == [150, 300, 450]
    assert fired(st, HELP) == [500]
    assert st[500].skipped and st[500].level == 3


def test_skipped_turns_occupy_window_slots_and_do_not_hide_real_loops():
    det = StuckDetector(StuckConfig())
    # A, B, then an invalid reply, then A, B, invalid, A: A occurs three times in 10 turns.
    seq = [("A", False), ("B", False), ("B", True), ("A", False), ("B", False), ("B", True), ("A", False)]
    st = [det.observe(i, fp, START, skipped=sk) for i, (fp, sk) in enumerate(seq)]
    assert fired(st, NUDGE) == [6]
    assert st[6].skipped_streak == 0 and not st[6].skipped


def test_skipped_streak_resets_and_skips_age_out_of_the_window():
    det = StuckDetector(StuckConfig())
    st = [det.observe(0, "A", START), det.observe(1, "A", START)]
    st += [det.observe(i, "A", START, skipped=True) for i in range(2, 12)]  # ten blanks push both As out
    st.append(det.observe(12, "A", START))
    assert st[-1].recurrence == 1 and st[-1].skipped_streak == 0
    assert fired(st, NUDGE) == []


# --- interventions -------------------------------------------------------------


def test_hint_clears_loop_memory_and_restarts_the_episode():
    det = StuckDetector(StuckConfig())
    st = run(det, ["A"] * 4)
    assert fired(st, NUDGE) == [2]
    det.intervene("hint")
    s3 = det.observe(4, "A", START)
    assert s3.intervention == "hint"
    assert s3.recurrence == 1 and s3.level == 0 and s3.nudge is None
    assert det.observe(5, "A", START).intervention is None
    s = det.observe(6, "A", START)
    assert NUDGE in s.events and s.recurrence == 3  # told again after a fresh three
    assert det.summary()["interventions"] == 1


def test_intervention_restarts_level_2_and_3_and_keeps_counters():
    det = StuckDetector(StuckConfig())
    st = run(det, [f"s{i}" for i in range(520)])
    assert fired(st, HELP) == [500]
    det.intervene("hint")
    more = [det.observe(520 + i, f"t{i}", START) for i in range(520)]
    assert more[0].level == 0 and more[0].turns_since_progress == 1
    assert fired(more, RETHINK) == [520 + 149, 520 + 299, 520 + 449]
    assert fired(more, HELP) == [520 + 499]
    s = det.summary()
    assert s["help_requests"] == 2 and s["rethinks"] == 6


def test_checkpoint_load_keeps_seen_tokens():
    det = StuckDetector(StuckConfig())
    det.observe(0, "A", {"map:1", "tile:1:0,0"})
    det.observe(1, "B", {"map:1", "tile:1:0,0", "tile:1:0,1"})
    det.observe(2, "C", {"map:1", "tile:1:0,0", "tile:1:0,1", "tile:1:0,2"})
    det.intervene("checkpoint_load")
    # The game is back at A; everything seen so far is still seen.
    s = det.observe(3, "A", {"map:1", "tile:1:0,0"})
    assert s.intervention == "checkpoint_load"
    assert not s.progress and s.turns_since_progress == 1 and s.recurrence == 1
    s = det.observe(4, "B", {"map:1", "tile:1:0,0", "tile:1:0,1", "tile:1:0,3"})
    assert s.progress and s.new_tokens == ("tile:1:0,3",)


def test_unknown_intervention_is_rejected():
    with pytest.raises(ValueError):
        StuckDetector(StuckConfig()).intervene("reset")


# --- statuses and counters -------------------------------------------------------


def test_progress_reports_new_tokens_capped_and_sorted():
    det = StuckDetector(StuckConfig())
    toks = {f"tile:1:{i:02d},0" for i in range(20)}
    s = det.observe(0, "A", toks)
    assert s.progress and s.new_token_count == 20
    assert len(s.new_tokens) == MAX_REPORTED_TOKENS
    assert list(s.new_tokens) == sorted(toks)[:MAX_REPORTED_TOKENS]
    s = det.observe(1, "A", toks | {"exp:1"})
    assert s.new_tokens == ("exp:1",) and s.new_token_count == 1
    s = det.observe(2, "A", set())
    assert not s.progress and s.new_tokens == () and s.new_token_count == 0


def test_status_to_dict_is_json_serialisable():
    det = StuckDetector(StuckConfig())
    for s in run(det, ["A"] * 4):
        json.dumps(s.to_dict())
    assert run(StuckDetector(StuckConfig()), ["A"] * 3)[2].to_dict()["events"] == ["nudge"]


def test_summary_counts_and_rate():
    det = StuckDetector(StuckConfig())
    assert det.summary()["stuck_events_per_100_turns"] == 0.0
    st = run(det, ["A"] * 25)
    s = det.summary()
    assert s["turns"] == 25 and s["nudges"] == 3 and s["stuck_events"] == 3
    assert s["stuck_events_per_100_turns"] == pytest.approx(12.0)
    assert s["turns_at_level"] == [2, 23, 0, 0]
    # A turn firing two events counts two.
    cfg = StuckConfig(level1_window=2, level1_count=2, level2_turns=1, level3_turns=2)
    det = StuckDetector(cfg)
    st = run(det, ["A", "A", "A"])
    assert st[1].events == (NUDGE, RETHINK) and st[2].events == (HELP,)
    assert det.stuck_events == 3


def test_bad_inputs_are_rejected():
    det = StuckDetector(StuckConfig())
    with pytest.raises(TypeError):
        det.observe(0, "A", "map:1")
    with pytest.raises(TypeError):
        det.observe(0, "A", [1])
    with pytest.raises(TypeError):
        det.observe(0, 5, START)


def test_deterministic():
    seq = [f"s{(i * 7) % 5}" for i in range(300)]
    a = [s.to_dict() for s in run(StuckDetector(StuckConfig()), seq)]
    b = [s.to_dict() for s in run(StuckDetector(StuckConfig()), seq)]
    assert a == b


# --- save and restore ----------------------------------------------------------------


def _script(n, seed=7):
    """A deterministic mixed sequence: loops, wandering, skips, bursts of progress."""
    rng = random.Random(seed)
    out = []
    new = 0
    for i in range(n):
        fp = rng.choice(["A", "B", "C", f"w{i}", f"w{i}"])
        skipped = rng.random() < 0.08
        toks = {"map:1"}
        if rng.random() < 0.01:
            new += 1
            toks.add(f"exp:{new}")
        acts = None if i == 0 else [Press(rng.choice(list(Button)), rng.randint(1, 3))]
        out.append((i, fp, frozenset(toks), skipped, acts))
    return out


@pytest.mark.parametrize("cut", [0, 37, 160, 400, 777])
def test_state_roundtrip_mid_episode_gives_identical_output(cut):
    cfg = StuckConfig(level2_turns=40, level3_turns=100)
    script = _script(1000)
    a = StuckDetector(cfg)
    for t in script[:cut]:
        a.observe(t[0], t[1], t[2], skipped=t[3], actions=t[4])
    a.intervene("hint") if cut == 160 else None
    blob = json.dumps(a.state())  # must be plain JSON
    b = StuckDetector.from_state(cfg, json.loads(blob))
    assert b.state() == a.state()
    assert json.dumps(b.state()) == blob
    for t in script[cut:]:
        sa = a.observe(t[0], t[1], t[2], skipped=t[3], actions=t[4])
        sb = b.observe(t[0], t[1], t[2], skipped=t[3], actions=t[4])
        assert sa == sb
    assert a.summary() == b.summary()
    assert a.state() == b.state()


def test_state_roundtrip_with_pending_intervention():
    det = StuckDetector(StuckConfig())
    run(det, ["A"] * 5)
    det.intervene("checkpoint_load")
    twin = StuckDetector.from_state(StuckConfig(), json.loads(json.dumps(det.state())))
    assert det.observe(5, "A", START) == twin.observe(5, "A", START)
    assert twin.state() == det.state()


def test_from_state_rejects_bad_data():
    good = StuckDetector(StuckConfig()).state()
    for bad in (
        {**good, "version": 99},
        {k: v for k, v in good.items() if k != "seen"},
        {**good, "seen": [1]},
        {**good, "tsp": -1},
        {**good, "turns_at_level": [1, 2]},
        {**good, "window": [["x"]]},
        {**good, "pending_intervention": "nope"},
    ):
        with pytest.raises(ValueError):
            StuckDetector.from_state(StuckConfig(), bad)


def test_from_state_with_a_smaller_window_keeps_the_newest_entries():
    det = StuckDetector(StuckConfig(level1_window=10))
    run(det, ["A"] * 9)
    small = StuckDetector.from_state(StuckConfig(level1_window=4, level1_count=4), det.state())
    assert len(small.state()["window"]) == 4


def test_memory_is_bounded_apart_from_seen_tokens():
    cfg = StuckConfig()
    det = StuckDetector(cfg)
    for i in range(5000):
        det.observe(i, f"fp{i % 7}", {"map:1"}, actions=[Press(Button.UP, 3)] * 50)
    st = det.state()
    assert len(st["window"]) == cfg.level1_window
    assert len(st["seen"]) == 1
    assert len(st["stretch"]) == cfg.escalation_turns
    # the level 1 window (10 entries) and the escalation's stretch (30) at their longest actions
    assert len(json.dumps({k: v for k, v in st.items() if k != "seen"})) < 8000


def test_config_errors_are_raised_by_config_not_detector():
    with pytest.raises(ConfigError):
        StuckConfig(level1_window=2, level1_count=3)


# --- area notice (WP7.4, window rule WP4.7) ----------------------------------

AREA_TEXT = ("For the last {n} turns you have met almost nothing new: no new ground, person or text. "
             "What you are doing is not getting you further. Try a different place or a different way, "
             "and consider that the idea behind what you are trying may be wrong.")
PLACE = frozenset({"map:1", "stood:1:0,0"})  # the same corner, turn after turn


def area_run(det, novelty, *, fps=None, skipped=(), progress=START, first=0):
    """One turn per entry of ``novelty`` (a token set); fingerprints all differ unless given."""
    out = []
    for i, toks in enumerate(novelty):
        fp = fps[i] if fps is not None else f"fp{first + i}"
        out.append(det.observe(first + i, fp, progress, skipped=first + i in skipped, novelty=toks))
    return out


def trickle(total, every, *, tag="stood"):
    """``total`` turns in one place; every ``every``-th turn (from turn ``every``) meets one new token."""
    return [PLACE | ({f"{tag}:1:{i},9"} if i and i % every == 0 else set()) for i in range(total)]


def test_area_fires_at_exactly_area_turns_and_repeats():
    det = StuckDetector(StuckConfig(area_turns=20))
    st = area_run(det, [PLACE] * 62)
    # turn 0 meets everything and only arms the window; turns 1..20 fill it, none of them fresh
    assert fired(st, "area") == [20, 40, 60]
    assert st[20].nudge == AREA_TEXT.format(n=20) and st[40].nudge == AREA_TEXT.format(n=20)
    assert st[19].nudge is None and st[21].nudge is None
    assert [s.turns_since_novelty for s in st[:3]] == [0, 1, 2] and st[20].turns_since_novelty == 20
    assert st[0].novel and not st[1].novel and st[20].recent_new == 0
    assert all(s.level == 0 for s in st[1:])   # all fingerprints differ: level 1 never sees a loop
    assert det.summary()["area_notices"] == 3 and det.stuck_events == 3


def test_area_defaults_are_a_window_of_twelve_with_at_most_one_fresh_turn():
    cfg = StuckConfig()
    assert cfg.area_turns == 12 and cfg.area_min_new == 2
    st = area_run(StuckDetector(cfg), [PLACE] * 30)
    assert fired(st, "area") == [12, 24]


def test_area_fires_on_a_trickle_of_new_tokens_that_used_to_reset_the_count():
    # the real run: a new block now and then kept resetting "N turns in a row with nothing new"
    det = StuckDetector(StuckConfig(area_turns=12, area_min_new=2))
    st = area_run(det, trickle(61, 13))
    assert fired(st, "area") == [12, 24, 36, 48, 60]
    assert all(s.recent_new <= 1 for s in st[12:])
    assert max(s.turns_since_novelty for s in st) == 12      # never 20 in a row: the old rule stayed silent
    assert fired(area_run(StuckDetector(StuckConfig(area_turns=12, area_min_new=2)), trickle(60, 8)), "area") == [12, 28, 44]


def test_area_does_not_fire_while_something_new_turns_up_often_enough():
    det = StuckDetector(StuckConfig(area_turns=12, area_min_new=2))
    # a new block every 5th turn: 2 or 3 fresh turns in any window of 12
    assert fired(area_run(det, trickle(80, 5)), "area") == []


def test_area_rearms_after_something_new():
    det = StuckDetector(StuckConfig(area_turns=5, area_min_new=2))
    seq = [PLACE] * 8 + [PLACE | {"text:abc"}, PLACE | {"text:def"}] + [PLACE] * 8
    st = area_run(det, seq)
    # turns 1..5 are quiet (fires at 5); the two new texts at 8 and 9 keep the window at two fresh
    # turns until turn 9 has left it (the window of turn 13 is turns 9..13: one fresh turn)
    assert fired(st, "area") == [5, 13]
    assert st[8].novel and st[8].turns_since_novelty == 0


def test_area_does_not_fire_in_a_battle_that_moves_on():
    det = StuckDetector(StuckConfig(area_turns=5))
    seq = [PLACE | {f"battle:{hp}"} for hp in range(30, 0, -1)]   # HP or PP changes every turn
    assert fired(area_run(det, seq), "area") == []


def test_area_does_not_fire_while_paging_a_long_dialog():
    det = StuckDetector(StuckConfig(area_turns=5))
    seq = [PLACE | {f"text:page{i}"} for i in range(25)]
    assert fired(area_run(det, seq), "area") == []


def test_area_does_not_fire_in_a_trial_that_is_getting_somewhere():
    det = StuckDetector(StuckConfig(area_turns=5))
    # purposeful travel through new ground: a new block every second turn
    seq = [PLACE | {f"stood:1:{i // 2},1"} for i in range(40)]
    assert fired(area_run(det, seq), "area") == []


def test_area_never_fires_without_novelty_tokens():
    det = StuckDetector(StuckConfig(area_turns=3, area_min_new=1))
    st = area_run(det, [frozenset()] * 30)
    assert fired(st, "area") == [] and all(s.turns_since_novelty == 0 and s.recent_new == 0 for s in st)


def test_area_and_nudge_on_one_turn_give_one_combined_text():
    det = StuckDetector(StuckConfig(area_turns=3, area_min_new=1))
    st = area_run(det, [PLACE] * 4, fps=["A", "B", "C", "A"])
    assert st[3].events == ("area",)
    det = StuckDetector(StuckConfig(area_turns=4, area_min_new=1))
    st = area_run(det, [PLACE] * 5, fps=["A", "B", "A", "B", "A"])
    assert st[4].events == (NUDGE, "area")
    assert st[4].nudge == ("You have been in this exact situation 3 times recently. Try something different. "
                           + AREA_TEXT.format(n=4))
    assert det.summary()["nudges"] == 1 and det.summary()["area_notices"] == 1 and det.stuck_events == 2


def test_area_skipped_turns_are_not_in_the_window_and_never_fire():
    det = StuckDetector(StuckConfig(area_turns=5, area_min_new=1))
    st = area_run(det, [PLACE] * 12, skipped={5, 6})
    assert fired(st, "area") == [7]   # turns 1..4 and 7 fill the window; the skipped 5 and 6 are not in it
    assert st[5].events == () and st[6].events == ()
    # a skipped turn that meets something new marks the latest turn fresh, so the notice waits
    det = StuckDetector(StuckConfig(area_turns=5, area_min_new=1))
    seq = [PLACE] * 4 + [PLACE | {"text:x"}] + [PLACE] * 3
    st = area_run(det, seq, skipped={4})
    assert fired(st, "area") == [] and st[4].novel and not st[4].events


def test_area_restarts_on_intervention():
    det = StuckDetector(StuckConfig(area_turns=5, area_min_new=1))
    area_run(det, [PLACE] * 4)
    det.intervene("hint")
    st = area_run(det, [PLACE] * 8, first=4)
    assert [s.turns_since_novelty for s in st][:3] == [1, 2, 3]   # the count restarts too
    assert fired(st, "area") == [8]    # the window is empty again: it needs 5 turns of its own


def test_area_state_roundtrip_and_old_states_load():
    cfg = StuckConfig(area_turns=5, area_min_new=2)
    det = StuckDetector(cfg)
    area_run(det, [PLACE] * 7)
    state = json.loads(json.dumps(det.state()))
    assert state["version"] == STATE_VERSION == 5 and state["area_window"] and "area_next" not in state
    twin = StuckDetector.from_state(cfg, state)
    a = area_run(det, [PLACE] * 6, first=7)
    b = area_run(twin, [PLACE] * 6, first=7)
    assert a == b and fired(a, "area") == [10]
    # version 2 (written before the window rule): the novelty set is kept, the window starts empty
    v2 = {k: v for k, v in state.items() if k not in ("area_window", "area_since")}
    v2.update(version=2, area_next=10)
    restored = StuckDetector.from_state(cfg, v2)
    assert restored.summary()["novelty_tokens"] == 2 and restored.summary()["area_notices"] == 1
    assert fired(area_run(restored, [PLACE] * 6, first=7), "area") == [11]
    # version 1 (before the area notice): no novelty fields at all
    old = {k: v for k, v in StuckDetector(cfg).state().items()
           if k not in ("novel_seen", "tsn", "areas", "area_window", "area_since")}
    old["version"] = 1
    restored = StuckDetector.from_state(cfg, old)
    assert restored.summary()["area_notices"] == 0
    assert fired(area_run(restored, [PLACE] * 7), "area") == [5]   # turn 0 arms it, turns 1..5 fill the window
    with pytest.raises(ValueError):
        StuckDetector.from_state(cfg, {**det.state(), "novel_seen": [3]})
    with pytest.raises(ValueError):
        StuckDetector.from_state(cfg, {k: v for k, v in det.state().items() if k != "tsn"})
    with pytest.raises(ValueError):
        StuckDetector.from_state(cfg, {**det.state(), "area_window": [1, 0]})
    with pytest.raises(ValueError):
        StuckDetector.from_state(cfg, {k: v for k, v in det.state().items() if k != "area_since"})
    with pytest.raises(ValueError):
        StuckDetector.from_state(cfg, {**det.state(), "version": 6})


def test_area_window_longer_than_the_config_keeps_the_latest_turns():
    big = StuckDetector(StuckConfig(area_turns=12))
    area_run(big, [PLACE] * 14)
    small = StuckDetector.from_state(StuckConfig(area_turns=5), json.loads(json.dumps(big.state())))
    assert len(small.state()["area_window"]) == 5


def test_area_status_is_logged_and_novelty_is_checked():
    det = StuckDetector(StuckConfig())
    d = det.observe(0, "a", START, novelty=PLACE).to_dict()
    assert d["turns_since_novelty"] == 0 and d["novel"] is True and d["recent_new"] == 0
    json.dumps(d)
    with pytest.raises(TypeError):
        det.observe(1, "a", START, novelty="map:1")
    with pytest.raises(TypeError):
        det.observe(1, "a", START, novelty=[1])


# --- area notice: turns without a novelty set, never on a fresh turn (WP4.8) -----------

def test_area_turns_without_a_novelty_set_are_not_in_the_window_and_never_fire():
    det = StuckDetector(StuckConfig(area_turns=5, area_min_new=1))
    st = area_run(det, [PLACE] * 3 + [None] * 40 + [PLACE] * 4)
    # turns 1, 2 and 43..45 fill the window: the forty turns in between neither fill it nor fire
    assert fired(st, "area") == [45]
    assert all(not s.area_counted and not s.events and not s.novel for s in st[3:43])
    assert st[2].area_counted and st[43].area_counted
    assert [s.turns_since_novelty for s in (st[2], st[20], st[43])] == [2, 2, 3]   # left as it is
    assert st[20].recent_new == 0 and st[20].to_dict()["area_counted"] is False


def test_area_long_battle_never_fires():
    # the adapter gives no novelty set while a battle is on, however long it lasts and however
    # little moves in it (a model fumbling the bag for 40 turns, T1804 to 1844)
    det = StuckDetector(StuckConfig())
    st = area_run(det, [PLACE] + [None] * 200)
    assert fired(st, "area") == [] and det.summary()["area_notices"] == 0


def test_area_battle_turns_do_not_hide_the_pacing_around_them():
    # grinding: pace the same grass for 3 turns, fight for 4, pace again... The battles used to look
    # fresh on every turn (HP, PP, experience); now they are not counted and the pacing adds up.
    det = StuckDetector(StuckConfig(area_turns=12, area_min_new=2))
    seq = [PLACE] + ([PLACE] * 3 + [None] * 4) * 12
    st = area_run(det, seq)
    pacing = [i for i, toks in enumerate(seq) if toks is not None]
    assert len(pacing) == 37 and fired(st, "area") == [pacing[12], pacing[24], pacing[36]]
    assert all(seq[i] is not None for i in fired(st, "area"))


def test_area_tokens_met_during_uncounted_turns_come_with_the_next_set():
    # what a battle met (a new species) is handed over with the next set by the adapter: one fresh turn
    det = StuckDetector(StuckConfig(area_turns=4, area_min_new=2))
    seq = [PLACE] * 3 + [None, None] + [PLACE | {"foe:16"}] + [PLACE] * 4
    st = area_run(det, seq)
    assert st[5].novel and st[5].recent_new == 1
    assert fired(st, "area") == [6]     # the window is turns 1, 2, 5 and 6: one fresh turn of four


def test_area_never_fires_on_a_turn_that_met_something_new():
    det = StuckDetector(StuckConfig(area_turns=5, area_min_new=2))
    seq = [PLACE] * 5 + [PLACE | {"stood:1:5,5"}] + [PLACE] * 3
    st = area_run(det, seq)
    # turn 5 completes a window with one fresh turn (itself): held back; turn 6 fires instead
    assert st[5].novel and st[5].recent_new == 1 and not st[5].events
    assert fired(st, "area") == [6]


def test_area_skipped_turn_without_a_novelty_set_is_left_out_too():
    det = StuckDetector(StuckConfig(area_turns=3, area_min_new=1))
    st = area_run(det, [PLACE] * 3 + [None] * 2 + [PLACE] * 2, skipped={3, 4})
    assert fired(st, "area") == [5] and st[3].skipped and not st[3].area_counted


def test_area_state_with_uncounted_turns_roundtrips():
    cfg = StuckConfig(area_turns=5, area_min_new=1)
    det = StuckDetector(cfg)
    area_run(det, [PLACE] * 3 + [None] * 3)
    state = json.loads(json.dumps(det.state()))
    assert state["version"] == 5 and state["area_window"] == [False, False]
    twin = StuckDetector.from_state(cfg, state)
    seq = [None, PLACE, PLACE, None, PLACE, PLACE]
    assert area_run(det, seq, first=6) == area_run(twin, seq, first=6)


def test_area_inherited_old_style_tokens_are_harmless():
    # a trial resumed from a save made before WP4.8 inherits tokens no longer made (exp:, partymon:)
    cfg = StuckConfig(area_turns=4, area_min_new=1)
    old = StuckDetector(cfg)
    area_run(old, [PLACE | {"exp:454", "partymon:ab12", "battle:cd34"}])
    det = StuckDetector(cfg)
    det.inherit_seen(old.state())
    st = area_run(det, [PLACE] * 6)
    assert not st[0].novel and fired(st, "area") == [3]


def test_area_config_checks():
    with pytest.raises(ConfigError, match="area_min_new"):
        StuckConfig(area_turns=3, area_min_new=4)
    with pytest.raises(ConfigError):
        StuckConfig(area_min_new=0)


# --- escalation (WP4.9) -----------------------------------------------------


def test_a_burst_of_notices_escalates_once_then_needs_fresh_evidence_and_is_numbered():
    det = StuckDetector(StuckConfig())               # 3 notices in 30 turns
    st = run(det, ["A"] * 53)
    assert fired(st, NUDGE) == [2, 12, 22, 32, 42, 52]
    assert fired(st, ESCALATION) == [22, 52]          # every third notice, not every notice after the third
    first, second = st[22].escalation, st[52].escalation
    assert (first.number, first.notices, first.span) == (1, 3, 21)
    assert (second.number, second.notices, second.span) == (2, 3, 21)
    assert st[12].escalation is None and st[22].series_notices == 0 and st[32].series_notices == 1
    assert st[22].nudge.startswith("You have been in this exact situation")   # the detector's own text is kept
    assert st[22].to_dict()["escalation"]["number"] == 1 and st[21].to_dict()["escalation"] is None
    s = det.summary()
    assert s["escalations"] == 2 and s["stuck_events"] == 6    # an escalation is not a stuck event of its own


def test_notices_further_apart_than_the_window_never_escalate():
    det = StuckDetector(StuckConfig(escalation_notices=3, escalation_turns=15))
    st = run(det, ["A"] * 60)
    assert fired(st, NUDGE) == [2, 12, 22, 32, 42, 52] and fired(st, ESCALATION) == []


def test_a_nudge_and_an_area_notice_on_one_turn_are_one_notice():
    det = StuckDetector(StuckConfig(area_turns=2, area_min_new=1, escalation_notices=2))
    st = area_run(det, [PLACE] * 3, fps=["A"] * 3)       # turn 2 fires both at once
    assert fired(st, NUDGE) == [2] and fired(st, "area") == [2] and fired(st, ESCALATION) == []
    assert st[2].series_notices == 1
    st = area_run(det, [PLACE] * 2, fps=["A"] * 2, first=3)   # turn 4: the area notice again, the 2nd notice
    assert fired(st, "area") == [4] and fired(st, ESCALATION) == [4]


def test_an_intervention_ends_the_series():
    det = StuckDetector(StuckConfig())
    st = run(det, ["A"] * 23)
    assert fired(st, ESCALATION) == [22]
    det.intervene("hint")
    st = [det.observe(23 + i, "A", START) for i in range(40)]
    assert fired(st, NUDGE) == [25, 35, 45, 55]
    assert fired(st, ESCALATION) == [45] and st[45 - 23].escalation.number == 1   # numbered from 1 again
    det.observe(63, "A", START)
    det.intervene("checkpoint_load")
    assert det.state()["notices"] == [] and det.state()["stretch"] == [] and det.state()["series"] == 0


def test_meeting_new_things_for_a_full_window_ends_the_series():
    cfg = StuckConfig(area_turns=5, area_min_new=2)
    # control: the pacing goes on, the second escalation is the 2nd
    det = StuckDetector(cfg)
    st = area_run(det, [PLACE] * 31)
    assert fired(st, "area") == [5, 10, 15, 20, 25, 30] and fired(st, ESCALATION) == [15, 30]
    assert st[30].escalation.number == 2
    # eight turns that each meet something new in between: the pacing after them starts a new series
    fresh = [PLACE | {f"stood:1:{i},5"} for i in range(8)]
    det = StuckDetector(cfg)
    st = area_run(det, [PLACE] * 16 + fresh + [PLACE] * 20)
    esc = [s for s in st if s.escalation is not None]
    assert [s.turn for s in esc] == [15, 37] and [s.escalation.number for s in esc] == [1, 1]


def test_a_whole_window_without_a_notice_ends_the_series():
    det = StuckDetector(StuckConfig())
    st = run(det, ["A"] * 23)
    assert fired(st, ESCALATION) == [22]
    # 35 turns that each make progress (no nudge; no novelty set at all), then the loop again
    st = [det.observe(23 + i, f"walk{i}", {f"tile:{i}"}) for i in range(35)]
    st += [det.observe(58 + i, "A", START) for i in range(25)]
    esc = [s for s in st if s.escalation is not None]
    assert len(esc) == 1 and esc[0].escalation.number == 1


def test_the_escalation_counts_situations_places_and_actions_over_the_stretch():
    det = StuckDetector(StuckConfig(escalation_notices=2, escalation_turns=12))
    out = []
    for i in range(16):   # in and out of a door: two situations, two places, UP and DOWN by turns
        inside = i % 2 == 1
        out.append(det.observe(i, "inside" if inside else "outside", START,
                               actions=None if i == 0 else [Press(Button.UP if inside else Button.DOWN)],
                               place="  The Lab " if inside else "Town"))
    [e] = [s.escalation for s in out if s.escalation is not None]
    assert fired(out, NUDGE) == [4, 14] and fired(out, ESCALATION) == [14]
    assert (e.turns, e.same_turns, e.situations) == (12, 12, 2)
    assert e.places == ("The Lab", "Town") and e.place_changes == 11   # a tie: the one seen first (turn 3)
    assert e.actions == (("UP", 6), ("DOWN", 6))
    d = e.to_dict()
    assert d.pop("repeats") == [r.to_dict() for r in e.repeats]
    assert d == {"number": 1, "notices": 2, "span": 11, "turns": 12, "same_turns": 12, "situations": 2,
                 "places": ["The Lab", "Town"], "place_changes": 11, "actions": [["UP", 6], ["DOWN", 6]],
                 "place": "Town"}
    # no results were given: the mirror still names the pairs, with no result and no novelty verdict
    assert [(r.actions, len(r.turns), r.result, r.known) for r in e.repeats] == [("UP", 6, None, 0), ("DOWN", 6, None, 0)]  # no novelty seen: no verdict
    # since WP7.93 the pair sent from where the player is now comes first; each says where it was sent from
    assert [r.place for r in e.repeats] == ["Town", "The Lab"]


# --- the mirror (WP4.10) -----------------------------------------------------


def door_loop(det, turns, *, outside="Pressed UP: entered the House, the place you just left.",
              inside="Pressed DOWN: entered Town.", novelty=frozenset({"stood:town"})):
    """In and out of a door with results: from turn 1 the actions that led here and their result line."""
    out = []
    for i in range(turns):
        here_inside = i % 2 == 1
        out.append(det.observe(
            i, "inside" if here_inside else "outside", START,
            actions=None if i == 0 else [Press(Button.UP if here_inside else Button.DOWN)],
            result=None if i == 0 else (outside if here_inside else inside),
            novelty=novelty, place="House" if here_inside else "Town",
        ))
    return out


def test_the_mirror_names_the_pairs_their_result_and_what_they_met():
    det = StuckDetector(StuckConfig(escalation_notices=2, escalation_turns=12))
    out = door_loop(det, 16)
    [e] = [s.escalation for s in out if s.escalation is not None]
    up, down = e.repeats      # a tie; since WP7.93 the one sent from where the player is now (Town) first
    assert (up.place, down.place, e.place) == ("Town", "House", "Town")
    assert (up.actions, up.result, up.exact, up.met_new, up.known) == (
        "UP", "Pressed UP: entered the House, the place you just left", True, 0, 6)
    assert down.result == "Pressed DOWN: entered Town" and len(down.turns) == 6
    assert up.turns == (0, 2, 4, 6, 8, 10) and down.turns == (1, 3, 5, 7, 9, 11)   # the turns they were sent on


def test_results_with_a_note_or_other_numbers_count_as_one_and_the_shortest_is_quoted():
    entries = [
        ("d", None, "UP", "out", "Pressed UP: entered House 1F.", False, 1),
        ("d", None, "UP", "out", "Pressed UP: entered House 1F, the place you just left.", False, 3),
        ("d", None, "UP", "out", "Pressed UP: entered House 1F. You have gone through this door 3 times.", None, 5),
        ("d", None, "UP", "out", "Pressed UP: entered House 1F, the place you just left.", True, 7),
        # another outcome, not a note: kept apart
        ("d", None, "UP", "out", "Pressed UP: entered House 1F - Kitchen.", False, 9),
        ("d", None, "RIGHT", "out", "Moved 2 steps right.", False, 2),
        ("d", None, "RIGHT", "out", "Moved 3 steps right.", False, 4),
        ("d", None, "RIGHT", "elsewhere", "Moved 3 steps right.", False, 6),   # another situation
    ]
    from harness.core.stuck import find_repeats
    first, second = find_repeats(entries)
    assert (first.result, first.exact, first.turns, first.met_new, first.known) == (
        "Pressed UP: entered House 1F", True, (1, 3, 5, 7), 1, 3)
    assert (second.actions, second.result, second.exact, second.turns) == ("RIGHT", "Moved 3 steps right", False, (2, 4))
    assert find_repeats(entries, limit=1) == (first,)


def test_a_version_4_stretch_loads_and_has_no_repeats():
    cfg = StuckConfig(escalation_notices=2, escalation_turns=12)
    det = StuckDetector(cfg)
    door_loop(det, 5)
    v5 = json.loads(json.dumps(det.state()))
    assert len(v5["stretch"][0]) == 7 and v5["last_digest"]
    v4 = {**{k: v for k, v in v5.items() if k != "last_digest"}, "version": 4,
          "stretch": [e[:3] for e in v5["stretch"]]}
    old = StuckDetector.from_state(cfg, v4)
    assert all(e[3:] == (None, None, None, None) for e in old._stretch)
    twin = StuckDetector.from_state(cfg, v5)
    assert twin.state() == v5


def test_an_escalation_without_places_or_actions_has_empty_counts():
    det = StuckDetector(StuckConfig(escalation_notices=2, escalation_turns=12))
    st = run(det, ["A"] * 13)
    [e] = [s.escalation for s in st if s.escalation is not None]
    assert st[12].turn == 12 and e.places == () and e.place_changes == 0 and e.actions == ()
    assert (e.same_turns, e.situations) == (12, 1)


def test_escalation_state_round_trip_mid_series():
    cfg = StuckConfig()
    det = StuckDetector(cfg)
    run(det, ["A"] * 15)                             # nudges at 2 and 12: two notices of three
    state = json.loads(json.dumps(det.state()))
    assert state["version"] == STATE_VERSION == 5 and state["notices"] == [2, 12] and len(state["stretch"]) == 15
    twin = StuckDetector.from_state(cfg, state)
    a = [det.observe(15 + i, "A", START, place="Lab") for i in range(40)]
    b = [twin.observe(15 + i, "A", START, place="Lab") for i in range(40)]
    assert a == b and fired(a, ESCALATION) == [22, 52] and a[52 - 15].escalation.number == 2
    assert twin.summary()["escalations"] == det.summary()["escalations"] == 2
    with pytest.raises(ValueError):
        StuckDetector.from_state(cfg, {**state, "stretch": [[1, None, None]]})
    with pytest.raises(ValueError):
        StuckDetector.from_state(cfg, {k: v for k, v in state.items() if k != "series"})


def test_a_version_3_state_loads_with_no_series():
    cfg = StuckConfig()
    det = StuckDetector(cfg)
    run(det, ["A"] * 15)
    v3 = {k: v for k, v in det.state().items()
          if k not in ("notices", "series", "calm", "last_notice", "escalations", "stretch")}
    v3["version"] = 3
    old = StuckDetector.from_state(cfg, v3)
    assert old.summary()["escalations"] == 0 and old.state()["notices"] == []
    st = [old.observe(15 + i, "A", START) for i in range(40)]
    assert fired(st, NUDGE) == [22, 32, 42, 52] and fired(st, ESCALATION) == [42]   # three new notices


def test_escalation_config_checks():
    assert (StuckConfig().escalation_notices, StuckConfig().escalation_turns) == (3, 30)
    with pytest.raises(ConfigError, match="escalation_notices"):
        StuckConfig(escalation_notices=5, escalation_turns=4)
    with pytest.raises(ConfigError):
        StuckConfig(escalation_notices=1)
