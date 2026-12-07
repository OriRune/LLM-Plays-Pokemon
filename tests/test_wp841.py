"""WP8.41: fixes from a review of tonight's memory switches (claim_check, recap, intent, game_knowledge).

Each test fails on the code before the package (2003e25) and passes after it:

- claim_check: a way told as "used" only over exits gone through in that direction (an exit known by arriving
  through it is not a way back); the closed lead says what was checked (sides, exits, parts), not "nothing";
  the reflection shows the claims' lines and keeps ``prompt.memory_names``.
- recap: what a shown recap (and the digest a model's recap is written from) repeats is limited by the
  switches; a checkpoint written before its turn's record is logged carries that turn; the offline rebuild
  forgets the previous reading at a checkpoint load and starts again at a fresh-memory resume, as the loop
  does; a recap call's cost is kept per call.
- intent: only turns the adapter says are free count toward a step's expiry (a trainer card has no text).
- game_knowledge: a box left on screen by the last act is not counted again; equal counts render the same
  after a reload.
- ``SECTION_SWITCHES`` names the recap and game-knowledge sections.
"""
from __future__ import annotations

import json

from harness.core.claims import EVIDENCE_CLOSED, ClaimChecker, strip_claim_lines
from harness.core.config import Config, HelpConfig, PromptConfig, parse_config
from harness.core.intent import StepKeeper, parse_step
from harness.core.interfaces import Scenario
from harness.core.loop import SAVE_REQUEST_FILE, run_trial
from harness.core.memory import KnowledgeBase
from harness.core.reply import MemoryWrite
from harness.core.operator import write_command
from harness.core.prompt import SECTION_SWITCHES, ReflectionReason, build_reflection_prompt
from harness.core.recap import RECAP_SUFFIX, RecapKeeper, allowed_views, build_recap, recaps_from_log
from harness.core.runlog import RunLog, TurnRecord, read_trial
from harness.core.runner import resume_run, run_scenario
from harness.core.saves import resolve_source
from harness.core.story import _call_numbers, build_digest
from harness.gen3.claims import claim_evidence
from harness.gen3.explore import Exit, Explorer, MapMemory
from harness.gen3.learned import Learned
from harness.gen3.recap import recap_points
from tests.test_prompt import ADAPTER_TEXT, observation
from tests.test_resume import Factory
from tests.test_story import response
from tests.test_wp833 import act, battle, ledger
from tests.test_wp834 import Model, PointsGame, _gen3, chain_config, section
from tests.test_wp838 import PLACES, Answers


# --- finding 3: a way back known only by arriving through it ------------------------------------------------

def _map(key, name, exits):
    m = MapMemory(key, name, 20, 10, visit=1)
    m.seen = {(0, 0)}
    m.exits = dict(exits)
    return m


def _pallet_then_route_1() -> Explorer:
    """Walked Pallet Town -> Route 1 once and never back: Pallet's north edge is used, Route 1's south edge is
    known only as the one the player came in by."""
    e = Explorer()
    e.maps = {
        "3.0": _map("3.0", "Pallet Town", {(10, 0): Exit("edge", "up", used=True, leads_to="Route 1", leads_key="3.19")}),
        "3.19": _map("3.19", "Route 1", {(10, 9): Exit("edge", "down", came_from="Pallet Town", came_key="3.0")}),
    }
    e.visits = 2
    return e


def test_a_way_back_known_only_by_arriving_is_not_told_as_used():
    e = _pallet_then_route_1()
    back = claim_evidence(e, "3.19", "Route 1: the way back to Pallet Town is blocked.")
    assert back is not None and not any(c["kind"] == "used" for c in back["clauses"])   # was "From Route 1 you have reached Pallet Town."
    on = claim_evidence(e, "3.19", "Pallet Town: the way to Route 1 is blocked.")
    assert on["clauses"][0] == {"kind": "used", "place": None,
                                "text": "Exits you have gone through lead from Pallet Town to Route 1."}


# --- finding 8: the closed lead says what was checked -------------------------------------------------------

def test_a_closed_place_is_never_said_to_have_nothing_left_untried():
    e = _pallet_then_route_1()
    town = e.maps["3.0"]
    town.edges = {"up", "down", "left", "right"}          # every side seen, its one exit used
    from harness.gen3.explore import Person
    town.people = {1: Person("man", "person", 5, 5)}                       # a person never talked to: not checked by the claim
    found = claim_evidence(e, "3.0", "Pallet Town is a dead end.")
    assert [c["kind"] for c in found["clauses"]] == ["closed"]
    chk = ClaimChecker(lambda text, written=None, about=None: found, show=True)
    line = chk.line_for(chk.check("goal", "g", "Pallet Town is a dead end."), "goal 1")
    assert line.startswith(f"({EVIDENCE_CLOSED}: Pallet Town") and "Nothing is left untried" not in line
    assert EVIDENCE_CLOSED.startswith("No side, exit or part")
    # a copy of the old lead in what the model writes is still taken off
    assert strip_claim_lines("Gate blocked (Nothing is left untried there as far as the game shows: X.)") == "Gate blocked"


# --- finding 7: the reflection shows the claims and keeps memory_names --------------------------------------

def _config(**prompt):
    return Config(help=HelpConfig(preset="baseline", notes=False, knowledge_base=True, side_goals=True, reflection=True,
                                  place_notes=True, claim_check=True),
                  prompt=PromptConfig(**prompt))


def _kb():
    k = KnowledgeBase()
    k.apply(["Find a way past Ridge Cave, which is a dead end"], [
        MemoryWrite("ridge cave exits", "Ridge Cave has no exit to Hill Town. The only way is back."),
    ], turn=10, side_goals=["Check the blocked Hill Town gate"], place="Hill Town")
    for i in range(3):
        k.apply(None, [MemoryWrite(f"unrelated {i}", "Something about the sea.")], turn=20)
    k.add_place_note("Hill Town", "Hill Town: the east road is blocked.", turn=12)
    return k


def _reflection(config, claims):
    obs = observation(facts_text="Location: Hill Town near Ridge Cave", location="Hill Town")
    return build_reflection_prompt(config, ADAPTER_TEXT, obs, _kb(), [], ReflectionReason(turns=4), turn=100,
                                   claims=claims)


def test_the_reflection_shows_the_claims_lines():
    chk = ClaimChecker(Answers(PLACES))
    p = _reflection(_config(), chk)
    sections = dict(p.sections)
    assert "(The game shows ways not tried yet: In Ridge Cave B2F" in sections["goals"]
    assert f"({EVIDENCE_CLOSED}: Hill Town (you are there now).)" in sections["side_goals"]
    assert "(By ways you have used:" in sections["place_notes"]
    assert {c["in"] for c in chk.to_json()} == {"goal", "side_goal", "entry", "place_note"}
    # the switch off: nothing shown, the prompt as without a checker
    plain = Config(help=HelpConfig(preset="baseline", notes=False, knowledge_base=True, side_goals=True,
                                   reflection=True, place_notes=True), prompt=PromptConfig())
    assert _reflection(plain, ClaimChecker(Answers(PLACES))).text == _reflection(plain, None).text


def test_the_review_shows_the_claims_lines_too():
    config = Config(help=HelpConfig(preset="baseline", notes=False, knowledge_base=True, side_goals=True,
                                    reflection=True, goal_review=True, claim_check=True), prompt=PromptConfig())
    chk = ClaimChecker(Answers(PLACES))
    p = _reflection(config, chk)
    goals = dict(p.sections)["goals"]
    assert "Goal 1: Find a way past Ridge Cave" in goals and "(The game shows ways not tried yet:" in goals


def test_memory_names_off_holds_in_the_reflection():
    k = _kb()
    obs = observation(facts_text="Location: Hill Town", location="Hill Town")
    config = Config(help=HelpConfig(preset="baseline", notes=False, knowledge_base=True, reflection=True),
                    prompt=PromptConfig(memory_names=False, reflection_knowledge_tokens=40))
    p = build_reflection_prompt(config, ADAPTER_TEXT, obs, k, [], ReflectionReason(turns=4), turn=100)
    names = dict(p.sections).get("knowledge_names", "")
    assert names.startswith("## Other things you know\n") and "unrelated 0" not in names


# --- finding 5: a shown recap repeats only what the switches show --------------------------------------------

def _gen3_records():
    seq = [
        _gen3(1, bag={"Potion": 3}),
        _gen3(2, bag={"Potion": 2}, feedback="Moved 1 step down, then turned left but could not move from (8,6) into (7,6).",
              note="A person (fat man) is in the way at (7,6)."),
        _gen3(3, bag={"Potion": 2}, feedback="Moved 1 step down, then turned left but could not move from (8,6) into (7,6).",
              note="A person (fat man) is in the way at (7,6)."),
        _gen3(4, place="Route 7", bag={"Potion": 2}, feedback="Pressed A: a dialog opened. The game moved you to (36,13).",
              seen=["I'm on guard duty.\nGee, I'm thirsty, though!"]),
        _gen3(5, place="Route 7", bag={"Potion": 2}, feedback="Pressed A: a dialog opened. The game moved you to (36,13).",
              seen=["I'm on guard duty.\nGee, I'm thirsty, though!"]),
    ]
    out = []
    for rec in seq:
        r = TurnRecord(turn=rec["turn"], time="t", frame=0, mode=rec["facts"]["mode"], prompt="", reply_raw="",
                       facts=rec["facts"], feedback=rec["feedback"])
        r.extra = rec["extra"]
        out.append(r)
    return out


def test_a_shown_recap_repeats_only_what_the_switches_show():
    full = RecapKeeper(10, 500, recap_points)
    only_results = RecapKeeper(10, 500, recap_points, allow=frozenset({"feedback"}))
    for r in _gen3_records():
        full.add_record(r)
        only_results.add_record(r)
    logged = build_recap(full.tracker.take_open(), 500)
    shown = build_recap(only_results.tracker.take_open(), 500, only_results.allow)
    for word in ("Route 6", "Route 7", "fat man", "guard duty", "Potion"):
        assert word in logged and word not in shown, word
    assert "Blocked moving into (2 times): (7,6) x2." in shown and "Stopped by a message (2 times): a message x2." in shown
    assert shown.startswith("Turns 1-5.")
    # with every view allowed the shown recap is the logged one
    assert allowed_views(HelpConfig(preset="full", notes=False, knowledge_base=True)) >= {"facts", "feedback", "text"}


def test_the_keeper_logs_the_full_recap_and_shows_the_screened_one():
    keeper = RecapKeeper(5, 500, recap_points, allow=frozenset({"feedback", "text"}))
    for r in _gen3_records():
        keeper.add_record(r)
    recap = keeper.recaps[0]
    assert "Route 6" in recap.harness and recap.screened is not None and "Route 6" not in recap.screened
    assert recap.text("harness") == recap.screened and "guard duty" in recap.screened
    logged = keeper.take_unlogged()[0]
    assert logged["harness"] == recap.harness and logged["screened"] == recap.screened


def test_without_the_facts_the_recap_section_and_the_model_digest_name_no_place(tmp_path):
    def config(source):
        return parse_config({"run": {"runs_dir": str(tmp_path / source / "runs"), "checkpoint_interval": 4},
                             "help": {"notes": False, "knowledge_base": True, "recap": True, "ram_facts": False},
                             "prompt": {"recap_turns": 5, "recap_source": source}}, base_dir=tmp_path)
    for source in ("harness", "model"):
        cfg = config(source)
        model = Model()
        trial = RunLog(cfg).trial(1, seed=11, idle_frames=30)
        scenario = Scenario("corridor", "walk", tmp_path / "none.state", None, 12)
        run_trial(cfg, PointsGame(40), model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
        records = {r.turn: r for r in read_trial(trial.path).records}
        built = records[6].extra["recap"]["built"][0]
        assert built["harness"].startswith("Turns 1-5: all in Corridor.")           # the log keeps it whole
        if source == "harness":
            assert section(records[6].prompt) is not None and "Corridor" not in section(records[6].prompt)
        else:
            assert "Corridor" not in model.recap_calls[0]["messages"][1]["content"]


def test_the_digest_without_text_or_results_leaves_them_out():
    from harness.core.recap import screen_stretch
    keeper = RecapKeeper(10, 500, recap_points)
    for r in _gen3_records():
        keeper.add_record(r)
    stretch = keeper.tracker.take_open()
    full = build_digest(stretch).text
    assert "guard duty" in full and "moved you to (36,13)" in full
    screened = build_digest(screen_stretch(stretch, frozenset({"facts"}))).text
    assert "guard duty" not in screened and "(36,13)" not in screened and "Route 6" in screened


# --- finding 6: a checkpoint written before its turn's record is logged --------------------------------------

def _run(tmp_path, cfg_extra=None, *, model=None, budget=6, before=None):
    data = {"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 4},
            "help": {"notes": False, "knowledge_base": True, "recap": True},
            "prompt": {"recap_turns": 5}}
    for k, v in (cfg_extra or {}).items():
        data.setdefault(k, {}).update(v)
    cfg = parse_config(data, base_dir=tmp_path)
    trial = RunLog(cfg).trial(1, seed=11, idle_frames=30)
    if before is not None:
        before(trial)
    scenario = Scenario("corridor", "walk", tmp_path / "none.state", None, budget)
    run_trial(cfg, PointsGame(40), model or Model(), trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    return trial


def test_an_operator_save_during_a_turn_carries_that_turn_into_the_recaps(tmp_path):
    def ask_save(trial):
        op = trial.path / "operator"
        op.mkdir(parents=True, exist_ok=True)
        (op / SAVE_REQUEST_FILE).write_text("", encoding="utf-8")
    trial = _run(tmp_path, before=ask_save, budget=3)
    state = json.loads((trial.path / "checkpoints" / ("manual_000001.state" + RECAP_SUFFIX)).read_text())
    assert [b["turn"] for b in state["open"]] == [1]          # was []: turn 1 was saved before it was logged


def test_a_checkpoint_on_a_turn_held_for_its_reflection_carries_that_turn(tmp_path):
    trial = _run(tmp_path, {"help": {"reflection": True}, "prompt": {"reflection_interval": 4}}, budget=6)
    state = json.loads((trial.path / "checkpoints" / ("turn_000004.state" + RECAP_SUFFIX)).read_text())
    assert [b["turn"] for b in state["open"]] == [1, 2, 3, 4]   # was [1, 2, 3]: turn 4 waited for its reflection
    # the live recaps are the same as before: the keeper itself was not fed twice
    built = [b for r in read_trial(trial.path).records for b in (r.extra.get("recap") or {}).get("built", [])]
    assert [(b["first_turn"], b["last_turn"]) for b in built] == [(1, 5)]


# --- finding 14: the offline rebuild matches the loop ------------------------------------------------------

class StepGame(PointsGame):
    """Points that depend on the record before (where the player was): a checkpoint load must forget it."""

    def recap_points(self, record, state=None):
        x = (record.get("facts") or {}).get("x")
        points = [{"cat": "Moved", "text": f"{state['x']} to {x}", "rank": 2}] if state and state.get("x") != x else []
        return points, {"x": x}


def test_the_rebuild_forgets_the_reading_at_a_checkpoint_load_as_the_loop_does(tmp_path):
    class LoadingModel(Model):
        def complete(self, messages, *, seed, schema=None, max_tokens=None, **_):
            if len(self.play_calls) == 6:          # after turn 6: load the turn-4 checkpoint
                write_command(self.trial.path / "operator", "checkpoint_load",
                              str(self.trial.path / "checkpoints" / "turn_000004.state"))
            return super().complete(messages, seed=seed, schema=schema, max_tokens=max_tokens)

    cfg = parse_config({"run": {"runs_dir": str(tmp_path / "runs"), "checkpoint_interval": 4},
                        "help": {"notes": False, "knowledge_base": True, "recap": True},
                        "prompt": {"recap_turns": 10}}, base_dir=tmp_path)
    trial = RunLog(cfg).trial(1, seed=11, idle_frames=30)
    model = LoadingModel()
    model.trial = trial
    game = StepGame(40)
    run_trial(cfg, game, model, trial, Scenario("corridor", "walk", tmp_path / "none.state", None, 12),
              seed=11, idle_frames=30, sleep=lambda s: None)
    records = read_trial(trial.path).records
    assert any(op.get("kind") == "checkpoint_load" for r in records for op in r.extra.get("operator") or [])
    live = [b["harness"] for r in records for b in (r.extra.get("recap") or {}).get("built", [])]
    rebuilt, _ = recaps_from_log(trial.path, interval=10, points_fn=game.recap_points)
    assert live and live == [r.harness for r in rebuilt]


def test_the_rebuild_starts_again_at_a_fresh_memory_resume(tmp_path):
    source = run_scenario(chain_config(tmp_path), Factory(cls=PointsGame, length=30), Model(), budget_turns=5,
                          check_model=False)
    config = chain_config(tmp_path)
    cp = resolve_source(source.run_dir, config.run.saves_dir)
    fresh = resume_run(config, Factory(cls=PointsGame, length=30), Model(), cp, budget_turns=4, check_model=False,
                       fresh_memory=True)
    trial = fresh.run_dir / "trial_1"
    live = [(b["first_turn"], b["last_turn"]) for r in read_trial(trial).records
            for b in (r.extra.get("recap") or {}).get("built", [])]
    rebuilt, _ = recaps_from_log(trial, interval=3, points_fn=PointsGame(30).recap_points)
    assert live == [(r.first_turn, r.last_turn) for r in rebuilt] == [(6, 8)]


# --- finding 13: a recap call's cost ----------------------------------------------------------------------

def test_a_story_or_recap_call_keeps_its_cost():
    r = response("You walked.", cost_usd=0.00042)
    assert _call_numbers(r)["cost_usd"] == 0.00042


# --- finding 9: a free turn is one the adapter says is free --------------------------------------------------

def test_a_textless_menu_does_not_count_toward_the_steps_expiry():
    kb = KnowledgeBase()
    kb.apply(["Reach the cave"], [], turn=1)
    keeper = StepKeeper.from_kb(kb, 2)
    keeper.apply(parse_step({"goal": 1, "do": "walk north", "until": "in the cave", "status": "new"})[0], 1)
    for turn in (2, 3, 4, 5):     # the trainer card: no episode, no text, not free
        assert keeper.observe(turn, episode=None, dialog=None, free=False) == []
    assert keeper.step is not None and keeper.step.shown == 0
    for turn in (6, 7):
        keeper.observe(turn, episode=None, dialog=None, free=True)
    assert keeper.step is not None
    changes = keeper.observe(8, episode=None, dialog=None, free=True)
    assert keeper.step is None and changes[-1]["status"] == "expired"
    # an adapter that does not say keeps the old rule
    keeper2 = StepKeeper.from_kb(kb, 1)
    keeper2.apply(parse_step({"goal": 1, "do": "walk east", "status": "new"})[0], 10)
    keeper2.observe(11, episode=None, dialog=None)
    assert keeper2.step is not None and keeper2.step.shown == 1


# --- finding 10: a box left on screen is counted once ----------------------------------------------------

def test_a_move_box_left_on_screen_is_counted_once():
    led = ledger()
    used = "BLASTOISE used\nWATER GUN!"
    act(led, battle(), battle(box=used), [used], n=1)
    act(led, battle(box=used), battle(box=used), [], n=2)          # a press that left the same box up
    act(led, battle(box=used), battle(box=used), [used], n=3)
    assert led.mine[("Water Gun", "Starmie")].used == 1           # was 3
    # a new box with the same words after other text is a new use
    act(led, battle(box=used), battle(box=used), ["It's not very effective…", "Foe STARMIE used\nTACKLE!", used], n=4)
    assert led.mine[("Water Gun", "Starmie")].used == 2


# --- finding 11: equal counts render the same after a reload -------------------------------------------------

def test_equal_counts_render_the_same_live_and_after_a_reload():
    led = ledger()
    act(led, battle(), battle(), ["BLASTOISE used\nWATER GUN!", "Foe STARMIE used\nTACKLE!"], n=1)
    act(led, battle(), battle(), ["BLASTOISE used\nBUBBLE!", "Foe STARMIE used\nGROWL!"], n=2)
    again = Learned(led._species, led._moves)
    again.load_json(json.loads(json.dumps(led.to_json())))
    again._last = led._last
    assert led.text(None, None, 3) == again.text(None, None, 3)
    line = next(l for l in led.text(None, None, 3).splitlines() if "Now against Starmie" in l)
    assert line.index("Bubble") < line.index("Water Gun") and line.index("Growl") < line.index("Tackle")


# --- finding 16: every switch's section is named ----------------------------------------------------------

def test_the_recap_and_game_knowledge_sections_name_their_switches():
    assert SECTION_SWITCHES["recap"] == "recap" and SECTION_SWITCHES["game_knowledge"] == "game_knowledge"
