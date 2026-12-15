"""WP8.47: a go_to trip that survives interruptions (``journey``). Fake game and scripted models; no ROM.

Bench M2 (Dec 7, 2026): a Mt. Moon trip needs 4 to 8 go_to sends, an encounter interrupts each, and the local
Qwen 4 broke its plan at the re-decisions, with an area notice and reflection firing mid-trip. The switch keeps
the trip, shows one line at the decision, and holds the area notice and the escalation while it moves on.
"""
import json
from pathlib import Path

from PIL import Image

from harness.core.config import ConfigError, parse_config
from harness.core.interfaces import ActResult, Button, GoTo, Observation, Press, Scenario
from harness.core.journey import JourneyKeeper, journey_line
from harness.core.loop import run_trial
from harness.core.runlog import RunLog, read_trial
from harness.core.stuck import StuckDetector
from harness.core.config import StuckConfig
from tests.test_loop import ScriptedModel, reply

import pytest

PLACES = ("Start", "Hall", "Cave 1F", "Cave B1F", "Goal")


class TripGame:
    """Five places in a row. ``{"go_to": NAME}`` goes through one exit toward it per act and says so in
    ``ActResult.journey``; after the acts listed in ``battles`` a battle is on (mode battle, not free, no novelty
    set) until the next press. Every free turn has the same novelty token: nothing new is ever met."""

    def __init__(self, battles=(), report=True):
        self.i = 0
        self.battle = False
        self.acts = 0
        self.battles = set(battles)
        self.report = report      # False: the adapter says nothing of its go_tos (ActResult.journey None)
        self.checkpoints: dict[str, tuple[int, bool]] = {}

    def observe(self):
        return Observation(
            screenshot=Image.new("RGB", (240, 160), (self.i * 40, 0, 0)),
            mode="battle" if self.battle else "overworld",
            facts_text=f"In {PLACES[self.i]}",
            dialog_text="A wild ZUBAT appeared!" if self.battle else None,
            facts={"i": self.i},
            location=PLACES[self.i],
            progress=frozenset({"p"}),
            novelty=None if self.battle else frozenset({"seen"}),
            episode="battle 1" if self.battle else None,
            free=not self.battle,
            explored_text="EXPLORED",
        )

    def act(self, presses, *, auto_advance_text=False, **kwargs):
        self.acts += 1
        if self.battle:
            self.battle = False
            pressed = tuple(p.button if hasattr(p, "button") else p for p in presses)
            return ActResult(pressed, len(presses), None, "The battle ended: you won.", 24)
        for p in presses:
            if not isinstance(p, GoTo):
                continue
            if p.place not in PLACES:
                return self._go(p, "walk_failed", f'"{p.place}" is not a place you have been to.',
                                {"to": None, "crossed": False, "arrived": False, "failed": True, "left": None,
                                 "next": None})
            target = PLACES.index(p.place)
            if target == self.i:
                return self._go(p, None, f"You are already in {p.place}.",
                                {"to": p.place, "crossed": False, "arrived": True, "failed": False, "left": 0,
                                 "next": None})
            self.i += 1 if target > self.i else -1
            left = abs(target - self.i)
            if self.acts in self.battles:
                self.battle = True
            line = f"Entered {PLACES[self.i]}."
            if left > 1:
                line += f" On the way to {p.place}: next through {PLACES[self.i + 1]}. Send the same go_to again to go on."
            elif left == 1:
                line += f" {p.place} is through the next exit: send the same go_to again to go on."
            return self._go(p, "map_changed" if left else None, line,
                            {"to": p.place, "crossed": True, "arrived": left == 0, "failed": False, "left": left,
                             "next": PLACES[self.i + 1] if left > 1 else None})
        pressed = tuple(p.button if hasattr(p, "button") else p for p in presses)
        return ActResult(pressed, len(presses), None, "Nothing happened.", 24)

    def _go(self, p, stop, line, journey):
        return ActResult((p,), 1, stop, line, 48, journey=journey if self.report else None)

    def fingerprint(self):
        return f"trip|{self.i}|{self.battle}"

    def milestones(self):
        return []

    def prompt_text(self):
        return "go_to walks to a place."

    def scenarios(self):
        return {}

    def start(self, scenario, idle_frames):
        self.i, self.battle, self.acts = 0, False, 0

    def save_checkpoint(self, path):
        Path(path).write_bytes(b"state")
        self.checkpoints[Path(path).name] = (self.i, self.battle)

    def load_checkpoint(self, path):
        self.i, self.battle = self.checkpoints[Path(path).name]

    def describe(self):
        return {"game": "trip"}


GO = reply([{"go_to": "Goal"}])
FIGHT = reply([{"button": "A"}])
UP = reply([{"button": "UP"}])
SCRIPT = [UP, UP, GO, FIGHT, GO, GO, FIGHT, GO, UP]
"""T1, T2 presses (nothing new), T3 go_to (into Hall, then a battle), T4 fight, T5 go_to (Cave 1F), T6 go_to (Cave
B1F, then a battle), T7 fight, T8 go_to (arrives), T9 a press."""


def _run(tmp_path, *, journey=True, report=True, extra_help=None, stuck=None, budget=9, script=SCRIPT):
    help_ = {"preset": "full", "pathfinder": True, **({"journey": True} if journey else {}), **(extra_help or {})}
    data = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 4}, "help": help_,
            "stuck": {"area_turns": 3, "area_min_new": 1, **(stuck or {})}}
    config = parse_config(data, base_dir=tmp_path)
    game = TripGame(battles=(3, 6), report=report)
    model = ScriptedModel(script)
    trial = RunLog(config).trial(1, seed=11, idle_frames=0)
    scenario = Scenario("trip", "go to the goal", tmp_path / "none.state", None, budget)
    result = run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, sleep=lambda s: None)
    return result, game, model, read_trial(trial.turns_path.parent).records, trial


# --- the keeper ---------------------------------------------------------------------------------


def test_the_line_names_the_place_the_turn_the_exits_left_and_the_next_step():
    assert journey_line("Mt. Moon - B2F (middle part)", 4980, 3, "Mt. Moon - B1F (north part)") == (
        'You are on the way to Mt. Moon - B2F (middle part) (go_to sent on turn 4980, 3 exits left; next through '
        'Mt. Moon - B1F (north part)). Send {"go_to": "Mt. Moon - B2F (middle part)"} to go on, or send something '
        'else to change plan.')
    assert "1 exit left)" in journey_line("Goal", 7, 1, None)


def crossed(to="Goal", left=2, nxt="X", arrived=False, failed=False):
    return {"to": to, "crossed": True, "arrived": arrived, "failed": failed, "left": left, "next": nxt}


def test_a_journey_opens_only_when_a_go_to_crossed_an_exit_and_did_not_arrive():
    k = JourneyKeeper()
    k.after_turn(1, {"to": "Goal", "crossed": False, "arrived": False, "failed": False})   # cut short first
    assert k.journey is None
    k.after_turn(2, crossed(left=0, arrived=True))
    assert k.journey is None
    k.after_turn(3, crossed())
    assert k.journey is not None and k.journey.turn == 3 and k.crossed_last and k.quiet()
    assert k.shown_now(True)                  # right after a crossing too (the coordinator, Dec 7)
    k.after_turn(4, None)                     # a battle press
    assert k.shown_now(True) and not k.shown_now(False) and k.shown_now(None)


@pytest.mark.parametrize("info,why", [
    ({"to": None, "crossed": False, "arrived": False, "failed": True}, "failed"),
    (crossed(to="Elsewhere"), "other_place"),
    (crossed(left=0, arrived=True), "arrived"),
    ({"to": "Goal", "crossed": False, "arrived": True, "failed": False}, "arrived"),
])
def test_a_journey_ends_on_failure_another_place_or_arrival(info, why):
    k = JourneyKeeper()
    k.after_turn(1, crossed())
    changes = k.after_turn(2, info)
    assert changes[0] == {"change": "ended", "why": why, "to": "Goal"}
    if why == "other_place":   # the go_to elsewhere crossed and did not arrive: its own journey opens
        assert k.journey is not None and k.journey.to == "Elsewhere"
    else:
        assert k.journey is None


def test_standing_in_the_place_ends_it_and_so_does_time():
    k = JourneyKeeper(max_turns=3, quiet_turns=2)
    k.after_turn(1, crossed())
    k.begin("Goal")
    assert k.journey is None and k.ended == "arrived"
    k.after_turn(2, crossed())
    assert k.quiet()
    k.after_turn(3, None)
    assert k.quiet()             # crossed one model turn ago
    k.after_turn(4, None)
    assert not k.quiet() and k.journey is not None
    assert k.after_turn(5, None) == [{"change": "ended", "why": "timeout", "to": "Goal"}]


def test_the_adapters_view_from_here_keeps_the_line_true():
    k = JourneyKeeper()
    k.after_turn(1, crossed(left=3, nxt="Cave 1F"))
    k.begin("Route 3", {"arrived": False, "known": True, "left": 5, "next": "Route 4"})   # walked off by itself
    assert k.journey.left == 5 and "(go_to sent on turn 1, 5 exits left; next through Route 4)" in k.line()
    k.begin("Route 3", None)                                                              # not known: kept
    assert k.journey.left == 5
    k.begin("Route 3", {"arrived": False, "known": False, "left": None, "next": None})
    assert k.journey is None and k.ended == "no_way"
    k.after_turn(2, crossed())
    k.begin("Cave B2F", {"arrived": True, "known": True, "left": 0, "next": None})        # a part of a place
    assert k.journey is None and k.ended == "arrived"


def test_the_state_round_trips_and_garbage_loads_as_none():
    k = JourneyKeeper()
    assert k.state() is None
    k.after_turn(9, crossed(left=3, nxt="Cave 1F"))
    other = JourneyKeeper()
    other.load(json.loads(json.dumps(k.state())))
    assert other.journey == k.journey and other.crossed_last
    other.load({"journey": {"to": ""}})
    assert other.journey is None
    other.load("nonsense")
    assert other.journey is None


# --- the detector ---------------------------------------------------------------------------------


def _feed(det, turns, quiet_on=()):
    out = []
    for t in range(1, turns + 1):
        kw = {"quiet": True} if t in quiet_on else {}
        out.append(det.observe(t, "same", {"p"}, actions=["UP"], novelty={"seen"}, place="P", result="Moved.", **kw))
    return out


def test_quiet_false_is_the_detector_as_it_was():
    cfg = StuckConfig(area_turns=3, area_min_new=1)
    a, b = StuckDetector(cfg), StuckDetector(cfg)
    sa = [s.to_dict() for s in _feed(a, 20)]
    sb = []
    for t in range(1, 21):
        sb.append(b.observe(t, "same", {"p"}, actions=["UP"], novelty={"seen"}, place="P", result="Moved.",
                            quiet=False).to_dict())
    assert sa == sb and a.state() == b.state()
    assert all("quiet" not in s and "held" not in s for s in sa)


def test_a_quiet_turn_holds_the_area_notice_and_the_escalation_but_not_the_nudge():
    cfg = StuckConfig(area_turns=3, area_min_new=1)
    plain = _feed(StuckDetector(cfg), 8)
    assert "area" in plain[3].events                       # turn 4: the window of turns 2 to 4 is full
    quiet = _feed(StuckDetector(cfg), 10, quiet_on={4, 5, 6})
    assert "area" not in quiet[3].events and quiet[3].held == ("area",) and quiet[3].quiet
    assert quiet[3].to_dict()["held"] == ["area"] and quiet[3].area_counted is False
    assert "nudge" in quiet[2].events or "nudge" in quiet[3].events or "nudge" in quiet[4].events
    # since WP7.93 the window starts again after the trip: the notice needs 3 counting turns of its own (7 to 9)
    assert not any("area" in s.events for s in quiet[6:8]) and "area" in quiet[8].events
    # nudges on quiet turns are not the escalation's notices
    det = StuckDetector(StuckConfig(level1_window=3, level1_count=2, area_turns=3, area_min_new=1,
                                    escalation_notices=3, escalation_turns=30))
    held = _feed(det, 12, quiet_on=set(range(5, 13)))
    assert "nudge" in held[1].events and "area" in held[3].events      # two notices before the quiet turns
    assert "nudge" in held[4].events and held[4].held == ("escalation",)   # the third: held, the nudge shown
    assert not any("escalation" in s.events for s in held)


# --- the loop -------------------------------------------------------------------------------------


def test_the_line_shows_after_an_interruption_and_the_notice_is_held(tmp_path):
    result, game, model, records, trial = _run(tmp_path, budget=11)
    assert game.i == 4    # arrived at Goal on turn 8
    prompts = [r.prompt for r in records]
    line5 = ('## Where you are going\nYou are on the way to Goal (go_to sent on turn 3, 3 exits left; next through '
             'Cave 1F). Send {"go_to": "Goal"} to go on, or send something else to change plan.')
    assert line5 in prompts[4]
    assert not any("## Where you are going" in prompts[i] for i in (0, 1, 2))   # nothing open yet
    assert "## Where you are going" not in prompts[3]                     # in battle: not free
    assert '(go_to sent on turn 3, 2 exits left; next through Cave B1F)' in prompts[5]   # right after crossing too
    assert "(go_to sent on turn 3, 1 exit left)" in prompts[7]            # after the second battle
    assert "## Where you are going" not in prompts[8]                     # arrived on turn 8
    j = [r.extra["journey"] for r in records]
    assert j[0] == {"open": False, "shown": False, "quiet": False, "held_notice": None}
    assert j[2]["after"] == [{"change": "opened", "to": "Goal", "left": 3}]
    assert j[4]["open"] and j[4]["shown"] and j[4]["left"] == 3 and j[4]["to"] == "Goal" and j[4]["turn"] == 3
    assert j[7]["after"] == [{"change": "ended", "why": "arrived", "to": "Goal"}]
    assert j[5]["shown"] and j[5]["since"] == 0   # the turn right after a crossing shows the line too
    # turn 5 would have been the third turn the area rule counts (2, 3, 5): the notice is held, said once
    assert j[4]["quiet"] and j[4]["held_notice"] == ["area"] and records[4].extra["stuck"]["held"] == ["area"]
    assert "area" not in records[4].extra["stuck"]["events"]
    assert all(j[i]["quiet"] and j[i]["held_notice"] is None for i in (5, 7))
    assert not any("For the last 3 turns" in p for p in prompts[:8])
    # after arriving the turns count again, and since WP7.93 the window starts again after the trip: the notice
    # comes on the third counting turn after it (turn 11), not on the first
    assert not j[8]["quiet"] and not any("area" in records[i].extra["stuck"]["events"] for i in (8, 9))
    assert "area" in records[10].extra["stuck"]["events"] and "For the last 3 turns" in prompts[10]
    assert result.stuck["journey_held"] == 1
    # the journey open at the turn-4 checkpoint is in its sidecar
    side = json.loads((trial.path / "checkpoints" / "turn_000004.state.loop.json").read_text())
    assert side["journey"]["journey"]["to"] == "Goal" and side["journey"]["crossed_last"] is False
    restored = JourneyKeeper()
    restored.load(side["journey"])
    assert restored.journey.left == 3 and restored.journey.turn == 3 and restored.journey.next == "Cave 1F"
    assert "journey" not in json.loads((trial.path / "checkpoints" / "turn_000008.state.loop.json").read_text())


def test_the_line_sits_after_the_asked_line_and_right_before_the_goals(tmp_path):
    _, _, _, records, _ = _run(tmp_path, extra_help={"knowledge_base": True, "notes": False})
    prompt = records[4].prompt
    assert prompt.index("## Where you are going") < prompt.index("## Your goals")
    names = [s["name"] for s in records[4].extra["prompt_sections"]]
    assert names[names.index("journey") + 1] == "goals"
    assert next(s for s in records[4].extra["prompt_sections"] if s["name"] == "journey")["switch"] == "journey"


def test_with_the_switch_off_there_is_no_line_and_the_detector_still_holds_mid_trip(tmp_path):
    """Since WP7.89 (item 118) the quiet of a trip under way holds the area notice and the escalation in every run;
    the switch decides only the line. ``stuck.journey_quiet_turns = 0`` gives the detector of before."""
    _, _, model_off, off, _ = _run(tmp_path / "off", journey=False)
    _, _, model_none, none, _ = _run(tmp_path / "none", journey=False, report=False)
    _, _, _, zero, _ = _run(tmp_path / "zero", journey=False, stuck={"journey_quiet_turns": 0})
    assert "area" not in off[4].extra["stuck"]["events"] and "For the last 3 turns" not in off[4].prompt
    assert off[4].extra["journey"]["quiet"] and off[4].extra["journey"]["held_notice"] == ["area"]
    assert off[4].extra["stuck"]["held"] == ["area"]
    assert off[4].extra["journey"]["open"] and not off[4].extra["journey"]["shown"]
    assert not any("Where you are going" in r.prompt for r in off)
    assert "would_hold" not in off[4].extra["journey"]
    # an adapter that says nothing of its go_tos opens no journey: the detector as before
    assert none[4].extra["journey"] == {"open": False, "shown": False, "quiet": False, "held_notice": None}
    assert "area" in none[4].extra["stuck"]["events"] and "For the last 3 turns" in none[4].prompt
    assert [r.extra["stuck"] for r in zero] == [r.extra["stuck"] for r in none]
    assert [r.prompt for r in zero] == [r.prompt for r in none]
    assert [c["messages"] for c in model_off.calls] != [c["messages"] for c in model_none.calls]


def test_the_switch_needs_the_pathfinder_and_the_exploration_map(tmp_path):
    with pytest.raises(ConfigError, match="help.journey needs"):
        parse_config({"help": {"preset": "full", "journey": True}}, base_dir=tmp_path)
    with pytest.raises(ConfigError, match="help.journey needs"):
        parse_config({"help": {"preset": "full", "pathfinder": True, "exploration_map": False, "journey": True}},
                     base_dir=tmp_path)
    cfg = parse_config({"help": {"preset": "full", "pathfinder": True, "journey": True},
                        "prompt": {"journey_turns": 12}, "stuck": {"journey_quiet_turns": 0}}, base_dir=tmp_path)
    assert cfg.help.journey and cfg.prompt.journey_turns == 12 and cfg.stuck.journey_quiet_turns == 0


def test_a_checkpoint_load_ends_the_journey(tmp_path):
    k = JourneyKeeper()
    k.after_turn(1, crossed())
    assert k.clear("checkpoint_load") == {"change": "ended", "why": "checkpoint_load", "to": "Goal"}
    assert k.journey is None and k.clear("again") is None


# --- the Gen 3 adapter (ROM) ------------------------------------------------------------------------


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


@pytest.mark.rom
def test_rom_each_go_to_says_how_far_and_the_view_from_here_agrees(adapter, tmp_path):
    from tests.test_go_to import from_run
    from_run(adapter, tmp_path)    # Viridian City, a real run's memory (WP7.8's fixture)
    assert adapter.journey_from_here("Viridian Forest") == {
        "arrived": False, "known": True, "left": 3, "next": "Route 2 (south-west part)"}
    r = adapter.act([GoTo("Viridian Forest")], auto_advance_text=True)
    assert "next through Route 2 - Viridian Forest South Entrance" in r.feedback
    assert r.details["walks"][0]["go_to"] == "Viridian Forest"   # the name sent, not the place the walk began
    assert r.journey == {"to": "Viridian Forest", "crossed": True, "arrived": False,
                         "failed": False, "left": 2, "next": "Route 2 - Viridian Forest South Entrance",
                         "walk": "arrived"}
    adapter.observe()
    assert adapter.journey_from_here("Viridian Forest") == {
        "arrived": False, "known": True, "left": 2, "next": "Route 2 - Viridian Forest South Entrance"}
    r = adapter.act([GoTo("Viridian Forest")], auto_advance_text=True)
    assert r.journey["crossed"] and r.journey["left"] == 1 and r.journey["next"] is None
    r = adapter.act([GoTo("Viridian Forest")], auto_advance_text=True)
    assert r.journey["arrived"] and r.journey["left"] == 0
    adapter.observe()
    assert adapter.journey_from_here("Viridian Forest")["arrived"] is True
    r = adapter.act([GoTo("Atlantis")])
    assert r.journey["failed"] and r.journey["to"] is None and not r.journey["crossed"]
    assert adapter.journey_from_here("Atlantis") == {"arrived": False, "known": False, "left": None, "next": None}
    r = adapter.act([Press(Button.UP)])
    assert r.journey is None
