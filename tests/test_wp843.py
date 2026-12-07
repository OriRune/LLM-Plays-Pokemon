"""WP8.43: a negative route claim turned into a closed choice whose first option tests it (switch ``claim_test``).

The largest cause of stalled turns in Qwen 4 35B's long game was a false route belief held for hundreds of turns
("Mt. Moon has no Cerulean exit", "Route 4 east blocked at x=20-21"). ``claim_check`` shows the game's record
under such a claim as text, which did not change the model's actions. Here, in a stall window only, one claim
is offered as a test: ``{"test": 1}`` walks the player toward something in the claim's place the game has not
shown yet, through exits the player has gone through, and what that showed is added to the claim's line.

Without the ROM: the config, the reply item, the window, the offer's words, the claim line, and through the loop
with a fake game and scripted models: the offer only in the window, a test sent outside it refused at no cost,
the verdict on the claim's line, the cooldown, a battle that stops a test leaving the offer open, the window
kept by a checkpoint and a resume, the summary, replay, and prompts unchanged until an offer is made. With the
ROM (``rom``): the bench's M2 save (``tests/fixtures/wp843/``, Qwen 4's game at turn 4850 with its memory), the
offer it gives and the test driven through ``act`` to its end.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.claims import (EVIDENCE_OPEN, TEST_AGAIN_TEXT, TEST_UNAVAILABLE_TEXT, ClaimChecker,
                                 candidates_for_test, claim_identity, claim_test_offer_text, strip_claim_lines)
from harness.core.config import PRESETS, ConfigError, HelpConfig, parse_config
from harness.core.interfaces import ActResult, Button, ClaimTest, Observation, Press, Scenario
from harness.core.loop import ResumeFrom, run_trial
from harness.core.memory import KnowledgeBase
from harness.core.reply import (InvalidReply, MemoryWrite, action_from_json, action_json, actions_text, parse_reply,
                                reply_schema)
from harness.core.runlog import RunLog, read_trial
from harness.core.runner import _Metrics, replay_trial
from harness.core.stuck import ClaimTestWindow
from harness.core.switch_info import SWITCH_INFO
from tests.test_knowledge_loop import RoutingModel, kb_reply
from tests.test_loop import CorridorGame, last_user_text

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "wp843"
OFFER = 'Send {"test": 1}'
HELP = {"preset": "full", "notes": False, "knowledge_base": True, "reflection": False, "pathfinder": True,
        "claim_check": True, "claim_test": True}
CLAIM = "The corridor is a dead end, blocked at x=0"


# --- config, reply, window, words ------------------------------------------------------------------------

def test_the_switch_is_opt_in_strong_and_needs_the_claims_the_pathfinder_the_memory_and_the_notices():
    assert all(not values["claim_test"] for values in PRESETS.values())
    assert HelpConfig(**HELP).claim_test
    for missing in ({"claim_check": False}, {"pathfinder": False}, {"exploration_map": False},
                    {"loop_detection": False}):
        with pytest.raises(ConfigError, match="claim_test needs"):
            HelpConfig(**{**HELP, **missing})
    info = SWITCH_INFO["claim_test"]
    assert info.group == "acts" and info.strong
    config = parse_config({})
    assert (config.prompt.claim_test_turns, config.prompt.claim_test_cooldown) == (2, 100)
    with pytest.raises(ConfigError):
        parse_config({"prompt": {"claim_test_cooldown": 0}})


def test_the_reply_item():
    text = json.dumps({"reasoning": "r", "actions": [{"test": 1}, {"button": "A"}]})
    assert parse_reply(text, claim_test=True).presses == (ClaimTest(), Press(Button.A))
    assert parse_reply(json.dumps({"reasoning": "r", "actions": [{"test": True}]}), claim_test=True).presses == (ClaimTest(),)
    with pytest.raises(InvalidReply, match="missing_field"):
        parse_reply(text, pathfinder=True)                                   # switch off: as before
    for bad in (0, 2, "1", None, False):
        with pytest.raises(InvalidReply, match="bad_type"):
            parse_reply(json.dumps({"reasoning": "r", "actions": [{"test": bad}]}), claim_test=True)
    with pytest.raises(InvalidReply, match="extra_field"):
        parse_reply(json.dumps({"reasoning": "r", "actions": [{"test": 1, "button": "A"}]}), claim_test=True)
    assert action_json(ClaimTest()) == {"test": 1} and action_from_json({"test": 1}, "x") == ClaimTest()
    assert actions_text([ClaimTest(), Press(Button.UP, 2)]) == "test, UP x2"
    assert '"test"' in json.dumps(reply_schema(pathfinder=True, claim_test=True))
    assert '"test"' not in json.dumps(reply_schema(pathfinder=True))


def test_the_window_opens_one_offer_per_window_and_keeps_it_over_turns_not_free():
    w = ClaimTestWindow(2, cooldown=10)
    assert w.begin(False, 1) == (False, False)
    w.end(False)
    assert w.begin(True, 2) == (True, True)
    assert w.may_offer("a", 2)
    w.open({"target": {}}, "a", 2)
    assert w.open_now and w.turns_left == 2
    w.end(False)
    assert w.begin(True, 3) == (False, False)          # a notice in the window: no second offer
    assert w.turns_left == 1
    w.end(False, counted=False)                        # a battle turn: the offer is not used up
    assert w.begin(False, 4) == (False, False) and w.turns_left == 1
    w.end(False)
    w.begin(False, 5)
    w.end(False)
    assert not w.open_now and w.offer is None
    for t in range(6, 9):                              # the window closes after notices stop
        w.begin(False, t)
        w.end(False)
    assert w.begin(True, 9) == (True, True)            # a new window
    assert not w.may_offer("a", 9) and w.may_offer("a", 12)   # the cooldown counts from the offer
    w.open({"target": {}}, "b", 9)
    w.end(True)                                        # a test that got there closes the offer
    assert w.offer is None
    w.note_verdict("b", 9, "you reached it.")
    assert w.verdicts(18) == {"b": "Tested on turn 9: you reached it."} and w.verdicts(19) == {}
    copy = ClaimTestWindow(2, cooldown=10)
    copy.load(w.state())
    assert copy.state() == w.state()
    copy.load({"left": True, "tests": "?"})            # unreadable parts: left as they were
    assert copy.tests == w.tests and copy.left == w.left
    copy.load({"tests": {"x": {"turn": "?"}, "y": {"turn": 3, "text": "t"}}})   # unreadable entries dropped
    assert copy.tests == {"y": {"turn": 3, "text": "t"}}


def test_an_offer_waits_over_battles_but_not_for_ever():
    w = ClaimTestWindow(0, cooldown=100)
    w.begin(True, 1)
    w.open({"target": {}}, "a", 1)
    for t in range(2, 2 + ClaimTestWindow.WAIT_TURNS):
        w.end(False, counted=False)
        w.begin(False, t)
    assert w.open_now
    w.end(False, counted=False)
    w.begin(False, 2 + ClaimTestWindow.WAIT_TURNS)
    assert not w.open_now


def test_the_offer_quotes_the_claim_says_what_was_not_shown_and_never_that_it_is_false():
    text = claim_test_offer_text("entry", "route_4_east", "Route 4 east is completely blocked at x=20-21",
                                 "the west side of Mt. Moon - 1F has never been on screen",
                                 "you have reached Mt. Moon - 1F before by exits you went through (1 exit away)", 2)
    assert text == ('Your memory entry "route_4_east" says "Route 4 east is completely blocked at x=20-21". The game '
                    'has not shown that: the west side of Mt. Moon - 1F has never been on screen, and you have reached '
                    'Mt. Moon - 1F before by exits you went through (1 exit away). Send {"test": 1} on this turn or one '
                    'of the next 2 to be walked toward it now, or send your own actions.')
    assert "false" not in text.lower() and "wrong" not in text.lower()
    goal = claim_test_offer_text("goal", "g", "x " * 100, "w", "r", 0)
    assert goal.startswith('Your goal says "x x') and '..."' in goal and "on this turn to be walked" in goal


def test_a_tested_claim_carries_its_result_on_its_line_and_a_copy_is_taken_off():
    class Ask:
        def __call__(self, text, written=None, about=None):
            return {"places": ["Corridor"], "clauses": [{"kind": "open", "place": "Corridor",
                                                         "text": "In Corridor, its east end was never seen."}]}

    chk = ClaimChecker(Ask(), show=True, verdicts={claim_identity("goal", CLAIM, CLAIM, None):
                                                   "Tested on turn 7: you reached the east end."})
    line = chk.line_for(chk.check("goal", CLAIM, CLAIM), "goal 1")
    assert line == (f"({EVIDENCE_OPEN}: In Corridor, its east end was never seen. "
                    "Tested on turn 7: you reached the east end.)")
    other = chk.line_for(chk.check("goal", "Corridor blocked", "Corridor blocked"), "goal 2")
    assert other == "(What the game shows about this is under goal 1 above.)"   # same evidence, no test of its own
    assert strip_claim_lines(f"{CLAIM} (Tested on turn 7: you reached the east end.)") == CLAIM
    off = ClaimChecker(Ask(), show=True)
    assert "Tested" not in off.line_for(off.check("goal", CLAIM, CLAIM), "goal 1")


def test_the_claims_a_test_may_be_offered_for_come_goals_first_then_notes_then_entries_last_written_first(tmp_path):
    kb = KnowledgeBase(max_entries=20, entry_tokens=200)
    kb.apply(["Find a way since Route 4 east is blocked", "Talk to Oak"], [], turn=1, place="Route 3")
    kb.apply(None, [MemoryWrite("old", "Mt. Moon has no exit")], turn=2, place="Mt. Moon - 1F")
    kb.apply(None, [MemoryWrite("new", "Route 2 is a dead end"), MemoryWrite("bats", "Bats live here")],
             turn=5, place="Route 2")
    kb.add_place_note("Route 3", "The east of Route 3 is blocked by rocks.", turn=6)
    kb.add_place_note("Route 2", "Route 2 north needs Cut.", turn=7)
    found = candidates_for_test(kb, "Route 3")
    assert [(c.where, c.key) for c in found] == [("goal", "Find a way since Route 4 east is blocked"),
                                                 ("place_note", "The east of Route 3 is blocked by rocks."),
                                                 ("entry", "new"), ("entry", "old")]
    assert found[2].text == "new: Route 2 is a dead end" and found[2].claim == "Route 2 is a dead end"
    assert found[0].written == "Route 3" and found[1].about == "Route 3"


# --- through the loop, with a fake game ----------------------------------------------------------------

class TestingCorridor(CorridorGame):
    """The corridor (LEFT at x=0 is blocked, so pressing LEFT loops), whose memory says the corridor's east end was
    never seen, and whose test walks 5 tiles right, or is stopped by a "battle" on the acts in ``stop_on``."""

    __test__ = False

    def __init__(self, offers=True, stop_on=()):
        super().__init__(length=20, seen_text=())
        self.offers = offers
        self.stop_on = set(stop_on)
        self.kwargs: list[dict] = []
        self.asked: list[str] = []

    def claim_evidence(self, text, written=None, about=None):
        return {"places": ["Corridor"], "clauses": [{"kind": "open", "place": "Corridor",
                                                     "text": "In Corridor, its east end was never seen."}]}

    def claim_test_offer(self, text, written=None, about=None):
        self.asked.append(text)
        if not self.offers or "corridor" not in text.lower():
            return None
        return {"what": "the east end of Corridor has never been on screen", "reached": "you are in Corridor now",
                "target": {"key": "corridor", "x": self.x + 5}}

    def act(self, presses, *, auto_advance_text=False, **kwargs):
        self.kwargs.append(dict(kwargs))
        executed, info, stop, feedback = [], None, None, []
        for p in presses:
            if isinstance(p, ClaimTest):
                executed.append(p)
                target = kwargs.get("claim_test")
                if not target:
                    info = {"used": False, "done": False, "outcome": "unavailable", "verdict": None}
                    stop, feedback = "test_unavailable", feedback + ["test pressed nothing: no test is offered on this turn."]
                    break
                if len(self.kwargs) in self.stop_on:
                    self.x += 1
                    info = {"used": True, "done": False, "outcome": "stopped",
                            "verdict": "the walk was stopped by a battle before reaching it."}
                    stop, feedback = "mode_changed", feedback + ["Walked toward the east end, then a battle started."]
                    break
                self.x = min(target["x"], self.length)
                info = {"used": True, "done": True, "outcome": "arrived",
                        "verdict": "you reached the east end of Corridor and saw new ground there."}
                feedback.append(f"Walked toward the east end of Corridor to test your claim: walked to x={self.x}.")
                continue
            r = super().act([p], auto_advance_text=auto_advance_text)
            executed += list(r.executed)
            feedback.append(r.feedback)
            if r.stop_event:
                stop = r.stop_event
                break
        return ActResult(tuple(executed), len(presses), stop, " ".join(feedback), frames=24 * len(executed),
                         claim_test=info)

    def save_checkpoint(self, path):
        Path(path).write_text(json.dumps({"x": self.x}))

    def load_checkpoint(self, path):
        self.x = json.loads(Path(path).read_text())["x"]


LEFT = {"button": "LEFT"}
WRITE = kb_reply([LEFT], goals=[CLAIM])
STAY = kb_reply([LEFT])
TEST = kb_reply([{"test": 1}])


def _run(tmp_path, script, *, budget=8, help_=None, prompt=None, game=None, resume=None, trial_no=1,
         json_schema=False):
    data = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 4},
            "help": dict(HELP if help_ is None else help_), "model": {"json_schema": json_schema},
            "prompt": prompt or {}}
    config = parse_config(data, base_dir=tmp_path)
    game = game or TestingCorridor()
    model = RoutingModel(script)
    trial = RunLog(config).trial(trial_no, seed=trial_no, idle_frames=0)
    if resume is not None and resume.keep_memory:
        # as the runner's ``_carry_memory``: the checkpoint's knowledge base goes with a resume that keeps memory
        kb = resume.checkpoint.with_name(resume.checkpoint.name + ".knowledge.json")
        if kb.is_file():
            trial.knowledge_path.write_bytes(kb.read_bytes())
    scenario = Scenario("c", "c", tmp_path / "none.state", None, budget)
    result = run_trial(config, game, model, trial, scenario, seed=trial_no, idle_frames=0, sleep=lambda s: None,
                       resume=resume)
    return result, game, model, trial, scenario


def _turns(model):
    return [last_user_text(c) for c in model.of("turn")]


def _recs(trial):
    return read_trial(trial.turns_path.parent).records


def test_offered_only_in_a_stall_window_for_the_claim_and_never_in_the_rules(tmp_path):
    result, game, model, trial, _ = _run(tmp_path, [WRITE, STAY], budget=8)
    recs = _recs(trial)
    assert [bool(r.extra["stuck"]["events"]) for r in recs][:3] == [False, False, True]
    assert [r.extra["claim_test"]["offered"] for r in recs] == [False, False, True, True, True, False, False, False]
    assert [OFFER in t for t in _turns(model)] == [False, False, True, True, True, False, False, False]
    third = _turns(model)[2]
    notice = third.split("## Notice")[1]
    expected = claim_test_offer_text("goal", CLAIM, CLAIM, "the east end of Corridor has never been on screen",
                                     "you are in Corridor now", 2)
    assert notice.strip().endswith(expected)
    assert all("test" not in c["messages"][0]["content"].lower().replace("latest", "") for c in model.of("turn"))
    assert recs[2].extra["claim_test"]["made"] and recs[2].extra["claim_test"]["claim"] == \
        {"in": "goal", "key": CLAIM, "text": CLAIM}
    assert [k.get("claim_test") for k in game.kwargs][:5] == [False, False, {"key": "corridor", "x": 5},
                                                              {"key": "corridor", "x": 5}, {"key": "corridor", "x": 5}]
    assert result.stuck["claim_test_offers"] == 1


def test_the_schema_names_it_only_while_offered(tmp_path):
    _, _, model, _, _ = _run(tmp_path, [WRITE, STAY], budget=5, json_schema=True)
    assert ['"test"' in json.dumps(c["schema"]) for c in model.of("turn")] == [False, False, True, True, True]


def test_a_test_that_got_there_closes_the_offer_and_its_result_stays_on_the_claim_line(tmp_path):
    result, game, model, trial, _ = _run(tmp_path, [WRITE, STAY, STAY, TEST, STAY], budget=8)
    recs = _recs(trial)
    fourth = recs[3].extra["claim_test"]
    assert fourth["offered"] and fourth["sent"] and fourth["used"] and fourth["done"] and fourth["outcome"] == "arrived"
    assert fourth["verdict"] == "you reached the east end of Corridor and saw new ground there."
    assert recs[3].executed == (ClaimTest(),) and recs[3].stop_event is None
    assert recs[3].feedback == "Walked toward the east end of Corridor to test your claim: walked to x=5."
    assert [r.extra["claim_test"]["offered"] for r in recs[4:]] == [False] * 4
    later = _turns(model)[4]
    assert "Tested on turn 4: you reached the east end of Corridor and saw new ground there." in later
    assert later.count("Tested on turn 4") == 1
    metrics = _Metrics()
    metrics.add(recs)
    ct = metrics.result()["claim_test"]
    assert ct == {"turns_logged": 8, "offers": 1, "turns_offered": 2, "sent_offered": 1, "used": 1, "done": 1,
                  "sent_unavailable": 0}


def test_sent_outside_the_window_costs_no_retry_and_says_when_it_is_offered(tmp_path):
    result, game, model, trial, _ = _run(tmp_path, [kb_reply([{"test": 1}], goals=[CLAIM]), STAY], budget=2)
    recs = _recs(trial)
    assert recs[0].stop_event == "test_unavailable" and not recs[0].skipped and result.invalid_replies == 0
    assert recs[0].extra["claim_test"]["sent"] and not recs[0].extra["claim_test"]["offered"]
    assert TEST_UNAVAILABLE_TEXT in _turns(model)[1] and OFFER not in _turns(model)[1]
    assert recs[0].feedback == "test pressed nothing: no test is offered on this turn."    # the adapter's line


def test_the_same_claim_is_not_offered_again_within_the_cooldown(tmp_path):
    _, game, model, trial, _ = _run(tmp_path, [WRITE, STAY], budget=40, prompt={"claim_test_cooldown": 20})
    recs = _recs(trial)
    made = [r.turn for r in recs if r.extra["claim_test"]["made"]]
    windows = [r.turn for r in recs if r.extra["claim_test"]["opened"]]
    assert made[0] == 3 and len(windows) > len(made)
    assert all(b - a >= 20 for a, b in zip(made, made[1:]))
    long = _run(tmp_path / "long", [WRITE, STAY], budget=40)[3]
    assert [r.turn for r in _recs(long) if r.extra["claim_test"]["made"]] == [3]      # 100 turns by default


def test_a_test_stopped_by_a_battle_leaves_the_offer_open_and_says_so(tmp_path):
    game = TestingCorridor(stop_on={3})
    _, game, model, trial, _ = _run(tmp_path, [WRITE, STAY, TEST, STAY, STAY, STAY], budget=7, game=game)
    recs = _recs(trial)
    third = recs[2].extra["claim_test"]
    assert third["used"] and not third["done"] and third["outcome"] == "stopped"
    assert TEST_AGAIN_TEXT in _turns(model)[3]
    # the stopped test did not use a turn of the offer: it is shown on turns 4, 5 and 6
    assert [r.extra["claim_test"]["offered"] for r in recs] == [False, False, True, True, True, True, False]
    assert "Tested on turn 3: the walk was stopped by a battle before reaching it." in _turns(model)[3]


def test_an_offer_shown_again_is_asked_again_and_closes_when_nothing_is_left(tmp_path):
    class Moving(TestingCorridor):
        __test__ = False

        def claim_test_offer(self, text, written=None, about=None):
            found = super().claim_test_offer(text, written, about)
            n = len(self.asked)
            if found is None or n >= 3:
                return None                        # the third time: examined since
            return {**found, "reached": f"asked {n} times", "target": {**found["target"], "seen": n}}

    _, game, model, trial, _ = _run(tmp_path, [WRITE, STAY], budget=6, game=Moving())
    recs = _recs(trial)
    assert [r.extra["claim_test"]["offered"] for r in recs] == [False, False, True, True, False, False]
    assert recs[4].extra["claim_test"].get("closed") == "nothing_left"
    assert "asked 1 times" in _turns(model)[2] and "asked 2 times" in _turns(model)[3]
    assert recs[3].extra["claim_test"]["target"]["seen"] == 1          # the first answer's baseline is kept


def test_switch_off_changes_nothing_and_no_offer_changes_nothing(tmp_path):
    off = dict(HELP, claim_test=False)
    _, game, model, trial, _ = _run(tmp_path / "off", [WRITE, STAY], budget=5, help_=off)
    assert game.kwargs == [{}] * 5 and not game.asked
    assert all("claim_test" not in r.extra for r in _recs(trial))
    assert not any(OFFER in t for t in _turns(model))
    # with the switch on but nothing to test, every prompt is the same, byte for byte
    _, _, quiet, _, _ = _run(tmp_path / "on", [WRITE, STAY], budget=5, game=TestingCorridor(offers=False))
    assert [c["messages"] for c in quiet.of("turn")] == [c["messages"] for c in model.of("turn")]


def test_the_window_survives_a_checkpoint_and_a_resume(tmp_path):
    _, _, _, trial, _ = _run(tmp_path, [WRITE, STAY], budget=4)
    cp = trial.checkpoint_path(turn=4)
    sidecar = json.loads(cp.with_name(cp.name + ".loop.json").read_text())
    assert sidecar["claim_test"]["offer"]["key"] == CLAIM and sidecar["claim_test"]["left"] == 1
    _, _, model, second, _ = _run(tmp_path, [STAY], budget=2, trial_no=2, resume=ResumeFrom(cp, 4, 0, True))
    assert [OFFER in t for t in _turns(model)] == [True, False]
    _, _, model, _, _ = _run(tmp_path, [STAY], budget=1, trial_no=3, resume=ResumeFrom(cp, 4, 0, False))
    assert [OFFER in t for t in _turns(model)] == [False]                  # fresh memory: no offer


def test_a_trial_with_a_test_replays(tmp_path):
    _, _, _, trial, scenario = _run(tmp_path, [WRITE, kb_reply([{"test": 1}]), STAY, TEST, STAY], budget=8)
    recs = _recs(trial)
    assert {r.extra["claim_test"].get("outcome") for r in recs if r.extra["claim_test"]["sent"]} == {"unavailable", "arrived"}
    replayed = replay_trial(trial.turns_path.parent, TestingCorridor(), scenario, idle_frames=0)
    assert replayed.reproduced, replayed.describe()


# --- on the real game ------------------------------------------------------------------------------------

M2_CLAIM = "all_paths_to_cerulean_blocked"


@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


def _m2(bridge):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
    a.resume(FIX / "m2_moon_memory.state")
    obs = a.observe()
    kb = KnowledgeBase.load(FIX / "m2_moon_memory.state.knowledge.json", 500, 200)
    return a, obs, kb


@pytest.mark.rom
def test_rom_m2_the_cerulean_claim_is_offered_as_mt_moon_b2fs_west_side(bridge):
    """The M2 save: Pewter City, the memory holding "all_paths_to_cerulean_blocked: Confirmed dead ends: ... Mt. Moon
    has no Cerulean exit ...". Of Mt. Moon, B2F's middle part (where the way on is) was reached through used exits
    and its west side never came on screen."""
    a, obs, kb = _m2(bridge)
    assert obs.location == "Pewter City"
    entry = next(c for c in candidates_for_test(kb, obs.location) if c.key == M2_CLAIM)
    offer = a.claim_test_offer(entry.text, written=entry.written, about=entry.about)
    assert offer["what"] == "the west side of Mt. Moon - B2F (middle part) has never been on screen"
    assert offer["reached"] == ("you have reached Mt. Moon - B2F (middle part) before by exits you went through "
                                "(5 exits away, first through the east edge at y=20..22)")
    assert {k: offer["target"][k] for k in ("key", "part", "kind", "ident")} == \
        {"key": "1.3", "part": 1, "kind": "side", "ident": "left"}
    # Route 4's east is a part no used way reaches, and its west has nothing left: no offer
    assert a.claim_test_offer("route_4_east: Route 4 eastern path completely blocked at x=20-21") is None


@pytest.mark.rom
def test_rom_m2_the_test_walks_through_used_exits_and_reaches_the_side(bridge):
    from harness.core.interfaces import Choose
    a, obs, kb = _m2(bridge)
    entry = next(c for c in candidates_for_test(kb, obs.location) if c.key == M2_CLAIM)
    target = a.claim_test_offer(entry.text, written=entry.written, about=entry.about)["target"]
    nothing = a.act([ClaimTest()], auto_advance_text=True, claim_test=False)
    assert nothing.stop_event == "test_unavailable" and nothing.claim_test["outcome"] == "unavailable"
    assert nothing.feedback.startswith("Test pressed nothing: no test is offered on this turn")
    first = a.act([ClaimTest()], auto_advance_text=True, claim_test=target)
    assert first.feedback.startswith(
        "Walked toward the west side of Mt. Moon - B2F (middle part) to test your claim: walked 45 steps and went "
        "through the east edge at y=20..22 into Route 3, then walked 98 steps and went through the north edge at "
        "x=68..75 into Route 4, then walked 21 steps and went through the stairs or entrance (19,5) into Mt. Moon - "
        "1F, then walked 9 of 95 steps toward the stairs or entrance (5,6), then a battle started")
    ct = first.claim_test
    assert ct["used"] and not ct["done"] and ct["outcome"] == "stopped"
    assert ct["entered"] == ["Route 3", "Route 4", "Mt. Moon - 1F"]
    assert ct["verdict"] == "the walk was stopped by a battle before reaching it."
    verdicts = []
    for _ in range(20):
        while a.observe().mode == "battle":
            if a.act([Choose("RUN")], auto_advance_text=True).feedback and a.observe().mode == "battle":
                a.act([Choose("FIGHT"), Choose("WATER GUN")], auto_advance_text=True)
        r = a.act([ClaimTest()], auto_advance_text=True, claim_test=target)
        verdicts.append(r.claim_test["verdict"])
        if r.claim_test["done"]:
            break
    assert verdicts[-1] == "you reached the west side of Mt. Moon - B2F (middle part) and saw new ground there."
    assert "Location: Mt. Moon - B2F (middle part)" in a.observe().facts_text
