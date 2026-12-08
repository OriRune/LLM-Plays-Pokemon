"""WP8.45: the player's own record of wild battles fought while trying to catch (the ``battle_record`` switch).

Without the ROM: the catch-goal reading, the record on made-up readings and boxes (a win by the player's move, a
catch with the ball that made it, running, a foe's Teleport, a trainer battle, a battle under no catch goal, the
battle screen the game returns to after a nickname), the lines and where they go in the facts, the sidecar, the
record rebuilt from the Qwen 4 game's logged turns 8240 to 8350 (``fixtures/wp845/route25_log.json``: the bench's
R1 record, each battle checked against the log by hand), the switch's dependencies and the core (shown only with
the switch, logged always, prompts unchanged without it). With the ROM (``rom``): the R1 bench save driven through
``act`` into wild battles on Route 25.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.core.config import ConfigError, HelpConfig
from harness.gen3.battlerecord import (BattleRecord, bucket, catch_goal, catch_line, from_log, goals_in_prompt,
                                       tally_line, with_lines)
from tests.test_goal_check import KB_ON, RoomsGame, kb, run
from tests.test_knowledge_loop import kb_reply
from tests.test_loop import last_user_text
from tests.test_prompt import build, make_config, observation, section

FIX = Path(__file__).resolve().parent / "fixtures" / "wp845"
ROOT = Path(__file__).resolve().parent.parent


# --- the catch goal ------------------------------------------------------------------------------------

@pytest.mark.parametrize("goal", ["Catch a new pokemon", "catch pokemon until you have a full party",
                                  "Catch an abra before it teleports away", "Capture a Pidgey",
                                  "Find a new Pokémon in the grass", "Throw a Poké Ball at a weak foe",
                                  "Use a Great Ball on Abra", "Keep catching Pokémon"])
def test_goals_about_catching(goal):
    assert catch_goal(["Go to Cerulean City", goal]) == goal


@pytest.mark.parametrize("goal", ["Check the item ball at (24,6)", "Catch up with the rival on Route 22",
                                  "Go to Cerulean City", "Train Magikarp until it gains a level",
                                  "Pick up the item ball near the gate", ""])
def test_goals_not_about_catching(goal):
    assert catch_goal([goal]) is None


# --- the record on made-up readings ----------------------------------------------------------------------

def reading(mode, outcome="none", foe=None, balls=None, trainer=False, demo=False, place="Route 25"):
    battle = None
    if mode == "battle" and foe is not None:
        battle = {"is_trainer": trainer, "type_flags": (1 << 9) if demo else 4,
                  "battlers": [{"side": "player", "species": "Spearow", "absent": False},
                               {"side": "opponent", "species": foe, "absent": False}]}
    return {"mode": mode, "location": place, "battle": battle,
            "snapshot": {"last_battle_outcome": outcome, "player_name": "RED",
                         "bag": {"Poké Balls": [{"name": n, "quantity": q} for n, q in (balls or {"Poké Ball": 10}).items()]}}}


class Play:
    """Drives a record the way the adapter does: readings within acts, a text call before each act."""

    def __init__(self, words=("Catch a new pokemon",)):
        self.rec = BattleRecord()
        self.act = 100
        self.words = list(words)

    def turn(self, *readings, boxes=()):
        lines = self.rec.text(self.words, self.act)
        self.act += 1
        for r in readings:
            self.rec.see(r, self.act)
        self.rec.end_act(boxes, self.act)
        return lines

    def battle(self, foe, outcome, boxes, balls=(10, 10), trainer=False, demo=False, walk_in="won"):
        self.turn(reading("overworld", walk_in), reading("battle", walk_in), reading("battle", "none", foe,
                                                                                 {"Poké Ball": balls[0]}, trainer, demo),
                  boxes=[f"Wild {foe.upper()}\nappeared!"])
        self.turn(reading("battle", "none", foe, {"Poké Ball": balls[1]}, trainer, demo),
                  reading("battle", outcome, foe, {"Poké Ball": balls[1]}, trainer, demo),
                  reading("overworld", outcome, balls={"Poké Ball": balls[1]}), boxes=boxes)


def test_a_wild_battle_record_and_its_lines():
    p = Play()
    p.battle("Oddish", "won", ["SPEAROW used\nPECK!", "It's super effective!", "Wild ODDISH\nfainted!"])
    p.battle("Abra", "teleported", ["RED used\nPOKé BALL!", "Shoot!\nIt was so close, too!",
                                    "Wild ABRA used\nTELEPORT!", "Wild ABRA fled from\nbattle!"], balls=(10, 9))
    p.battle("Caterpie", "ran", ["Got away safely!"], walk_in="teleported")
    p.battle("Weedle", "won", ["RED used\nPOKé BALL!", "Oh, no!\nThe POKéMON broke free!",
                               "Wild WEEDLE is hurt\nby poison!", "Wild WEEDLE\nfainted!"], balls=(9, 8))
    p.battle("Pidgey", "caught", ["RED used\nPOKé BALL!", "Gotcha!\nPIDGEY was caught!"], balls=(8, 7), walk_in="ran")
    assert [bucket(e) for e in p.rec.battles] == ["fainted_own", "away", "ran", "fainted_other", "caught"]
    assert p.rec.last_catch["species"] == "Pidgey" and p.rec.last_catch["ball"] == "Poké Ball"
    # the next wild battle, under the goal: the lines, right after the opponent and active lines
    p.turn(reading("overworld", "caught"), reading("battle", "none", "Rattata"))
    lines = p.turn()
    assert lines == ([
        "Your last 5 wild battles while trying to catch: 1 caught; 1 time the foe fainted from your own move; "
        "1 time it fled or teleported away; 1 time you ran; 1 time the foe fainted otherwise.",
        "Your last catch: in the Pidgey battle 2 turns ago, in Route 25, you threw a Poké Ball and caught it."],
        "Catch a new pokemon")
    assert p.rec.current["catching"] is True


def test_nothing_without_a_catch_goal_outside_battle_or_in_a_trainer_battle():
    p = Play()
    p.battle("Oddish", "won", ["SPEAROW used\nPECK!", "Wild ODDISH\nfainted!"])
    assert p.turn() == ([], "Catch a new pokemon")                          # in the field
    p.battle("Lass", "won", ["SPEAROW used\nPECK!", "Foe PIDGEY\nfainted!"], trainer=True)
    assert len(p.rec.battles) == 1                                          # a trainer battle is not kept
    p.turn(reading("battle", "none", "Pidgey", trainer=True))
    assert p.turn()[0] == []                                                # nor shown in one
    p.turn(reading("overworld", "won"), reading("battle", "none", "Spearow"))
    assert p.turn()[0][0].startswith("Your last wild battle while trying to catch: 0 caught; 1 time the foe")
    p.words = ["Go to Cerulean City", "Check the item ball at (24,6)"]
    assert p.turn() == ([], None)                                           # no catch goal: nothing


def test_a_battle_begun_without_a_catch_goal_is_not_counted():
    p = Play(words=["Go to Cerulean City"])
    p.battle("Oddish", "won", ["SPEAROW used\nPECK!", "Wild ODDISH\nfainted!"])
    assert p.rec.battles[0]["catching"] is False
    p.words = ["Catch a new pokemon"]
    p.turn(reading("overworld", "won"), reading("battle", "none", "Pidgey"))
    assert p.turn()[0] == []                                                # no battle fought while catching yet


def test_the_tail_of_a_caught_battle_and_a_transition_open_no_battle():
    p = Play()
    p.battle("Pidgey", "caught", ["RED used\nPOKé BALL!", "Gotcha!\nPIDGEY was caught!"], balls=(5, 4))
    # the naming screen (mode other), then the battle screen again with the outcome still "caught"
    p.turn(reading("other", "caught"), reading("battle", "caught", "Pidgey"), reading("overworld", "caught"))
    assert len(p.rec.battles) == 1 and p.rec.current is None
    # a new battle's transition still shows the last outcome: it opens only once the game has cleared it
    p.turn(reading("battle", "caught"))
    assert p.rec.current is None
    p.turn(reading("battle", "none", "Weedle"))
    assert p.rec.current is not None and p.rec.current["species"] == "Weedle"


def test_demonstrations_are_not_kept():
    p = Play()
    p.battle("Weedle", "caught", ["OLD MAN used\nPOKé BALL!"], demo=True)
    assert p.rec.battles == [] and p.rec.last_catch is None


def test_two_ball_kinds_at_once_name_no_ball():
    rec = BattleRecord()
    rec.see(reading("battle", "none", "Abra", {"Poké Ball": 5, "Great Ball": 3}), 1)
    rec.see(reading("battle", "none", "Abra", {"Poké Ball": 4, "Great Ball": 2}), 2)
    rec.see(reading("overworld", "caught", balls={"Poké Ball": 4, "Great Ball": 2}), 2)
    assert rec.last_catch["ball"] is None
    assert catch_line(rec.last_catch, 4) == ("Your last catch: in the Abra battle 3 turns ago, in Route 25, you "
                                              "threw a ball and caught it.")


def test_the_tally_counts_the_last_five():
    entries = [{"outcome": "won", "fainted_after": "you", "catching": True}] * 7 + [{"outcome": "lost"}]
    assert tally_line(entries[-5:]) == ("Your last 5 wild battles while trying to catch: 0 caught; 4 times the foe "
                                        "fainted from your own move; 0 times it fled or teleported away; 0 times you "
                                        "ran; 1 time you lost.")
    assert tally_line([]) is None


def test_the_lines_go_after_the_battle_lines():
    facts = "Name: RED\nMode: in a battle\nOpponent (wild): Pidgey Lv 11, HP 100%\nYour active Pokémon: Spearow\nParty:\n1. x"
    assert with_lines(facts, ["A.", "B."]).split("\n")[4:6] == ["A.", "B."]
    assert with_lines("Name: RED", ["A."]) == "Name: RED\nA."


def test_the_sidecar_round_trip_and_merge():
    p = Play()
    p.battle("Oddish", "won", ["SPEAROW used\nPECK!", "Wild ODDISH\nfainted!"])
    p.battle("Pidgey", "caught", ["Gotcha!\nPIDGEY was caught!"], balls=(5, 4))
    saved = json.loads(json.dumps(p.rec.to_json()))
    fresh = BattleRecord()
    fresh.load_json(saved)
    assert fresh.battles == p.rec.battles and fresh.last_catch == p.rec.last_catch
    fresh.load_json(saved)                                  # loading the same again adds nothing
    assert len(fresh.battles) == 2
    old = BattleRecord()
    old.load_json(None)                                     # a sidecar from before WP8.45
    assert old.battles == [] and old.current is None


# --- the record rebuilt from the log --------------------------------------------------------------------

def test_the_record_from_the_logged_turns_of_the_route25_game():
    data = json.loads((FIX / "route25_log.json").read_text(encoding="utf-8"))
    records = data["records"]
    acts, clock = {}, 7843                                  # the turn-8350 checkpoint's act clock
    for r in sorted(records, key=lambda r: -r["turn"]):
        if not r.get("skipped") and r.get("actions"):
            acts[r["turn"]] = clock
            clock -= 1
    rec = from_log(records, acts)
    got = [(e["species"], e["outcome"], bucket(e)) for e in rec.battles]
    assert got == [("Oddish", "won", "fainted_own"), ("Caterpie", "ran", "ran"), ("Oddish", "won", "fainted_own"),
                   ("Oddish", "won", "fainted_own"), ("Oddish", "caught", "caught"), ("Weedle", "won", "fainted_own"),
                   ("Abra", "ran", "ran"), ("Oddish", "won", "fainted_own")]
    assert all(e["catching"] for e in rec.battles)          # the pinned "Catch a new pokemon" throughout
    assert rec.last_catch["ball"] == "Poké Ball"
    assert tally_line([e for e in rec.battles if e["catching"]][-5:]) == (
        "Your last 5 wild battles while trying to catch: 1 caught; 3 times the foe fainted from your own move; "
        "0 times it fled or teleported away; 1 time you ran.")
    assert catch_line(rec.last_catch, 7843) == ("Your last catch: in the Oddish battle 59 turns ago, in Route 25, "
                                               "you threw a Poké Ball and caught it.")


def test_goal_lines_of_a_prompt():
    prompt = ("## Facts\nName: RED\n\n## Goals set by the person running this game\n- Catch a new pokemon\n\n"
              "## Your goals\n1. Go to Cerulean City\n\n## Map of the screen\n...")
    assert goals_in_prompt(prompt) == ["- Catch a new pokemon", "1. Go to Cerulean City"]


# --- the switch and the core -----------------------------------------------------------------------------

def test_the_switch_needs_the_facts_and_the_knowledge_base():
    with pytest.raises(ConfigError):
        HelpConfig(battle_record=True)                      # no knowledge base in the default preset
    with pytest.raises(ConfigError):
        HelpConfig(battle_record=True, notes=False, knowledge_base=True, ram_facts=False)
    assert HelpConfig(battle_record=True, notes=False, knowledge_base=True).battle_record
    assert not HelpConfig(preset="full").battle_record


RECORD_FACTS = "Name: RED\nOpponent (wild): Pidgey Lv 11, HP 100%\nYour last catch: in the Oddish battle 9 turns ago."


def test_the_facts_with_the_record_only_with_the_switch(tmp_path):
    on = build(make_config(**KB_ON, battle_record=True), tmp_path, knowledge=kb(), battle_record=RECORD_FACTS)
    assert section(on, "facts") == "## Facts\n" + RECORD_FACTS
    off = build(make_config(**KB_ON, battle_record=False), tmp_path, knowledge=kb(), battle_record=RECORD_FACTS)
    assert off.text == build(make_config(**KB_ON, battle_record=False), tmp_path, knowledge=kb()).text  # byte for byte
    assert section(off, "facts") == "## Facts\n" + observation().facts_text
    none = build(make_config(**KB_ON, battle_record=True), tmp_path, knowledge=kb())
    assert none.text == build(make_config(**KB_ON, battle_record=False), tmp_path, knowledge=kb()).text


LINES = ["Your last wild battle while trying to catch: 1 caught; 0 times the foe fainted from your own move; "
         "0 times it fled or teleported away; 0 times you ran."]


class RecordGame(RoomsGame):
    def __init__(self):
        super().__init__()
        self.asked: list[list[str]] = []

    def battle_record(self, words):
        self.asked.append(list(words))
        facts = self.observe().facts_text
        return {"lines": LINES, "goal": "Catch a new pokemon", "facts_text": facts + "\n" + LINES[0]}


TURNS = [kb_reply(goals=["Catch a new pokemon"]), kb_reply(), kb_reply()]


def test_the_loop_asks_with_the_goals_logs_always_and_shows_under_the_switch(tmp_path):
    game = RecordGame()
    model, records = run(tmp_path / "on", game, TURNS, battle_record=True)
    assert LINES[0] in last_user_text(model.of("turn")[1])
    assert game.asked[1] == ["Catch a new pokemon"]
    assert all(r.extra["battle_record"] == {"lines": LINES, "goal": "Catch a new pokemon", "shown": True}
               for r in records)
    model, records = run(tmp_path / "off", RecordGame(), TURNS, battle_record=False)
    assert LINES[0] not in last_user_text(model.of("turn")[1])
    assert records[1].extra["battle_record"]["shown"] is False
    off_prompts = [r.prompt for r in records]
    model, records = run(tmp_path / "none", RoomsGame(), TURNS, battle_record=False)
    assert all("battle_record" not in r.extra for r in records)
    assert [r.prompt for r in records] == off_prompts     # the switch off: prompts as without the method


# --- on the real game ------------------------------------------------------------------------------------

R1 = ROOT / "states" / "bench" / "r1_route25_catch.state"


@pytest.mark.rom
def test_the_r1_save_driven_into_wild_battles(rom_path, tmp_path):
    from harness.core.interfaces import Button, Choose, Press
    from harness.gen3.adapter import Gen3Adapter
    from harness.emu.bridge import MgbaBridge

    if not R1.is_file():
        pytest.skip("the R1 bench save is not built")
    words = json.loads(Path(str(R1) + ".knowledge.json").read_text(encoding="utf-8"))["pinned"]
    bridge = MgbaBridge(rom_path)
    ad = Gen3Adapter(bridge, menu_choice=True)
    ad.resume(R1, keep_memory=True)
    ad.observe()
    assert ad.battle_record(words) is None                  # in the field: nothing
    for step in range(80):
        obs = ad.observe()
        ad.battle_record(words)
        if obs.mode == "battle":
            break
        ad.act([Press(Button.RIGHT if step % 2 == 0 else Button.LEFT)], auto_advance_text=True)
    assert obs.mode == "battle", "no wild battle in 80 steps"
    rec = ad.battle_record(words)
    assert rec["lines"] == [
        "Your last 5 wild battles while trying to catch: 1 caught; 3 times the foe fainted from your own move; "
        "0 times it fled or teleported away; 1 time you ran.",
        rec["lines"][1]]
    assert rec["lines"][1].startswith("Your last catch: in the Oddish battle ") and rec["lines"][1].endswith(
        " turns ago, in Route 25, you threw a Poké Ball and caught it.")
    facts = rec["facts_text"].split("\n")
    at = facts.index(rec["lines"][0])
    assert facts[at - 1].startswith("Your active Pokémon:") and facts[at - 2].startswith("Opponent (wild):")
    assert rec["facts_text"].replace("\n" + "\n".join(rec["lines"]), "") == obs.facts_text
    assert ad.battle_record(["Go to Cerulean City"]) is None
    foe = obs.facts["battle"]["battlers"][1]["species"]
    for _ in range(12):                                     # throw balls until the battle is over
        obs = ad.observe()
        ad.battle_record(words)
        if obs.mode != "battle":
            break
        detail = obs.facts.get("mode_detail")
        if detail == "battle_action_menu":
            ad.act([Choose("BAG"), Choose("POKé BALL"), Choose("USE")], auto_advance_text=True)
        elif detail in ("battle_yes_no", "yes_no"):
            ad.act([Choose("NO")], auto_advance_text=True)
        else:
            ad.act([Press(Button.B)], auto_advance_text=True)
    assert ad.observe().mode != "battle"
    last = ad.wild_record.battles[-1]
    assert last["species"] == foe and last["catching"] is True
    if last["outcome"] == "caught":
        assert ad.wild_record.last_catch is last and last["ball"] == "Poké Ball"
    # the record goes with a checkpoint
    path = tmp_path / "cp.state"
    ad.save_checkpoint(path)
    again = Gen3Adapter(bridge, menu_choice=True)
    again.load_checkpoint(path)
    assert again.wild_record.battles == ad.wild_record.battles
    assert again.wild_record.last_catch == ad.wild_record.last_catch


@pytest.mark.rom
@pytest.mark.parametrize("test_id", ["R1", "R2", "R3"])
def test_the_catch_tests_start_through_the_runner_with_the_record(tmp_path, rom_path, test_id):
    from harness.core.runlog import read_trial
    from tests.test_bench import _config, _say, bench
    from tests.test_loop import ScriptedModel

    cfg = _config(tmp_path, rom_path, "battle_record = true\n")
    job = bench.plan([str(cfg)], bench.pick_tests(test_id, None), 1)[0]
    runs = tmp_path / "runs"
    reason = bench.run_job(job, runs, model=ScriptedModel([_say(["B"])]), report=lambda line: None, budget_turns=1)
    run = next(p for p in runs.iterdir() if p.is_dir() and not p.name.startswith("."))
    data = read_trial(run / "trial_1")
    assert reason == "budget" and not data.trial["assisted"], data.trial
    rec = data.records[0]
    assert rec.facts["mode_detail"] == "free" and "battle_record" not in rec.extra      # nothing outside battle
    assert "## Goals set by the person running this game\n1. Catch a new pokemon" in rec.prompt
    side = json.loads((run / "trial_1" / "start" / "checkpoint.state.adapter.json").read_text(encoding="utf-8"))
    assert len(side["battle_record"]["battles"]) >= 30 and side["battle_record"]["last_catch"]["species"] == "Oddish"
