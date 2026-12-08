"""WP8.53: what the player has and has caught, beside a wild battle under a catch goal (the ``catch_facts`` switch),
and the battle record's "N turns ago" counted in turns, not acts.

Without the ROM: the goal cases (the Dec 6 game's three pinned catch goals: a species named, a full party, a new
species), the lines on made-up readings (party size, the transfer to BILL'S PC from the closing act's boxes, the
foe against the party and the catches seen, the species a goal names, only at the battle's first prompt and the
action menu, never in a trainer battle), the record's ages by turn with acts that no prompt saw in between (the
manual presses of T8776 to 8782), the sidecar, the record rebuilt from the logged turns, the switch's needs, the
prompt (shown only under the switch, after the record's lines when those are shown, byte for byte without it) and
the loop (asked with the goals and the turn, logged always). With the ROM: the Dec 6 game's turn-8650 save on
Route 25 (``fixtures/wp853/route25_turn8650.state``, from ``runs/20261206-215512_*``), a ball thrown with six in
the party, the game's "CATERPIE was transferred to BILL'S PC.", and the next wild battle's lines.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from harness.core.config import ConfigError, HelpConfig
from harness.gen3.battlerecord import BattleRecord, catch_line, from_log
from harness.gen3.catchfacts import goal_cases, lines
from tests.test_goal_check import KB_ON, RoomsGame, kb, run
from tests.test_knowledge_loop import kb_reply
from tests.test_loop import last_user_text
from tests.test_prompt import build, make_config, observation, section
from tests.test_wp845 import Play, reading

FIX = Path(__file__).resolve().parent / "fixtures"
SPECIES = ["Abra", "Oddish", "Caterpie", "Weedle", "Pidgey", "Spearow", "Blastoise", "Ekans", "Kakuna", "Mew"]
PINNED = ["Catch a new pokemon", "catch pokemon until you have a full party", "Catch an abra before it teleports away"]


# --- the goal cases --------------------------------------------------------------------------------------

def test_the_three_pinned_goals_are_three_cases():
    cases = {g["goal"]: g["cases"] for g in goal_cases(["Go to Cerulean City", *PINNED], SPECIES)}
    assert cases == {"Catch a new pokemon": ["new"], "catch pokemon until you have a full party": ["fill"],
                     "Catch an abra before it teleports away": ["species"]}
    assert goal_cases(["Keep catching Pokémon"], SPECIES)[0]["cases"] == ["any"]
    assert goal_cases(["Catch an Oddish I don't have"], SPECIES)[0] == {
        "goal": "Catch an Oddish I don't have", "cases": ["species", "new"], "species": ["Oddish"]}
    assert goal_cases(["Check the item ball at (24,6)", "Train Spearow"], SPECIES) == []
    assert goal_cases(["Catch something to fill the party"], SPECIES)[0]["cases"] == ["fill"]


# --- the lines on made-up readings -------------------------------------------------------------------------

def battle_data(foe="Oddish", detail="battle_action_menu", party=("Blastoise", "Spearow", "Oddish"), trainer=False):
    data = reading("battle", "none", foe, trainer=trainer)
    data["mode_detail"] = detail
    data["party"] = [{"species": p, "hp": 10, "max_hp": 10} for p in party]
    return data


def caught_battle(play: Play, foe: str, sent=True):
    boxes = [f"Gotcha!\n{foe.upper()} was caught!"]
    if sent:
        boxes += [f"{foe.upper()} was transferred to\nBILL'S PC.", "It was placed in \nBOX “BOX1.”"]
    play.battle(foe, "caught", boxes, balls=(10, 9))


def test_the_lines_for_each_case():
    play = Play(words=PINNED)
    play.rec.text(PINNED, play.act, turn=8600)
    caught_battle(play, "Oddish")
    play.turn(reading("overworld", "caught"), reading("battle", "caught"), reading("battle", "none", "Abra"))
    play.rec.text(PINNED, play.act, turn=8610)
    party = ("Blastoise", "Spearow", "Oddish", "Ekans", "Caterpie", "Oddish")
    got = lines(battle_data("Abra", party=party), play.rec, PINNED, SPECIES, play.act, 8610, first=True)
    assert got["cases"] == ["species", "fill", "new"]
    assert got["lines"] == [
        "Party: 6 of 6. The game said your last catch, Oddish (10 turns ago), was transferred to BILL'S PC.",
        "This foe, Abra: none in your party; not caught since turn 8600.",
        "This foe is Abra, the species your goal names."]
    odd = lines(battle_data("Oddish", party=party), play.rec, ["Catch a new pokemon"], SPECIES, play.act, 8610, True)
    assert odd["lines"][1:] == ["This foe, Oddish: 2 in your party; caught 1 time since turn 8600."]
    named = lines(battle_data("Oddish", party=party), play.rec, ["Catch an abra"], SPECIES, play.act, 8610, True)
    assert named["lines"][1:] == ["This foe, Oddish: 2 in your party; caught 1 time since turn 8600.",
                                  "This foe is Oddish; your goal names Abra."]
    fill = lines(battle_data("Oddish", party=party[:5]), play.rec, ["Catch Pokémon to fill up the party"], SPECIES, play.act, 8610, True)
    assert fill["lines"] == ["Party: 5 of 6. The game said your last catch, Oddish (10 turns ago), was transferred "
                             "to BILL'S PC."]


def test_only_at_the_first_prompt_and_the_action_menu_and_never_in_a_trainer_battle():
    play = Play(words=PINNED)
    play.turn(reading("overworld", "won"), reading("battle", "won"), reading("battle", "none", "Abra"))
    play.rec.text(PINNED, play.act, turn=10)
    assert lines(battle_data("Abra", "battle_move_menu"), play.rec, PINNED, SPECIES, play.act, 10, first=False) is None
    assert lines(battle_data("Abra", "battle_move_menu"), play.rec, PINNED, SPECIES, play.act, 10, first=True)
    assert lines(battle_data("Abra"), play.rec, PINNED, SPECIES, play.act, 10, first=False)
    assert lines(battle_data("Abra"), play.rec, ["Go to Cerulean City"], SPECIES, play.act, 10, first=True) is None
    field = reading("overworld", "won")
    assert lines(field, play.rec, PINNED, SPECIES, play.act, 10, first=True) is None
    trainer = Play(words=PINNED)
    trainer.turn(reading("battle", "none", "Abra", trainer=True))
    assert lines(battle_data("Abra", trainer=True), trainer.rec, PINNED, SPECIES, trainer.act, 10, True) is None


def test_no_transfer_clause_when_the_catch_joined_the_party():
    play = Play(words=PINNED)
    play.rec.text(PINNED, play.act, turn=5)
    caught_battle(play, "Caterpie", sent=False)
    play.turn(reading("overworld", "caught"), reading("battle", "caught"), reading("battle", "none", "Pidgey"))
    got = lines(battle_data("Pidgey"), play.rec, PINNED, SPECIES, play.act, 9, first=True)
    assert got["lines"][0] == "Party: 3 of 6."
    assert play.rec.catches[-1]["species"] == "Caterpie" and "sent_to" not in play.rec.catches[-1]


# --- the battle record's ages count turns (the fix) -------------------------------------------------------------

def test_turns_ago_counts_turns_not_the_acts_of_manual_presses():
    play = Play(words=PINNED)
    play.rec.text(PINNED, play.act, turn=8677)
    caught_battle(play, "Oddish")
    entry = play.rec.last_catch
    assert entry["closed_turn"] == 8677
    play.act += 76 + 70                       # 7 manual turns of 76 presses and 70 model turns: acts no text call saw
    assert catch_line(entry, play.act, 8831) == ("Your last catch: in the Oddish battle 154 turns ago, in Route 25, "
                                                  "you threw a Poké Ball and caught it.")
    old = dict(entry)
    del old["closed_turn"]                    # a sidecar from before: by the act clock, as before
    assert "turns ago" in catch_line(old, play.act, 8831) and "154 turns" not in catch_line(old, play.act, 8831)


def test_the_record_rebuilt_from_the_log_has_turns():
    data = json.loads((FIX / "wp845" / "route25_log.json").read_text(encoding="utf-8"))
    records = data["records"]
    acts, clock = {}, 7843                                  # as in test_wp845: the turn-8350 checkpoint's act clock
    for r in sorted(records, key=lambda r: -r["turn"]):
        if not r.get("skipped") and r.get("actions"):
            acts[r["turn"]] = clock
            clock -= 1
    rec = from_log(records, acts)
    assert rec.battles and all(isinstance(e.get("closed_turn"), int) for e in rec.battles)
    assert rec.since_turn == records[0]["turn"]
    assert rec.catches and rec.catches[-1] is rec.last_catch


def test_the_sidecar_keeps_the_catches_and_an_old_one_derives_them():
    play = Play(words=PINNED)
    play.rec.text(PINNED, play.act, turn=40)
    caught_battle(play, "Oddish")
    saved = json.loads(json.dumps(play.rec.to_json()))
    again = BattleRecord()
    again.load_json(saved)
    assert again.catches == saved["catches"] and again.since_turn == 40
    old = {k: v for k, v in saved.items() if k not in ("catches", "since_turn", "turn")}
    third = BattleRecord()
    third.load_json(old)
    assert [c["species"] for c in third.catches] == ["Oddish"] and third.since_turn is None


# --- switch, prompt, loop ---------------------------------------------------------------------------------------

def test_the_switch_needs_the_facts_and_the_knowledge_base():
    with pytest.raises(ConfigError):
        HelpConfig(catch_facts=True)
    with pytest.raises(ConfigError):
        HelpConfig(catch_facts=True, notes=False, knowledge_base=True, ram_facts=False)
    assert HelpConfig(catch_facts=True, notes=False, knowledge_base=True).catch_facts
    assert not HelpConfig(preset="full").catch_facts


CATCH = {"lines": ["Party: 6 of 6."], "facts_text": observation().facts_text + "\nParty: 6 of 6.",
         "facts_text_record": observation().facts_text + "\nYour last catch: x.\nParty: 6 of 6."}


def test_the_prompt_shows_the_lines_only_under_the_switch(tmp_path):
    on = build(make_config(**KB_ON, catch_facts=True, battle_record=False), tmp_path, knowledge=kb(),
               catch_facts=CATCH)
    assert section(on, "facts") == "## Facts\n" + CATCH["facts_text"]
    both = build(make_config(**KB_ON, catch_facts=True, battle_record=True), tmp_path, knowledge=kb(),
                 catch_facts=CATCH, battle_record=observation().facts_text + "\nYour last catch: x.")
    assert section(both, "facts") == "## Facts\n" + CATCH["facts_text_record"]
    off = build(make_config(**KB_ON, catch_facts=False, battle_record=False), tmp_path, knowledge=kb(),
                catch_facts=CATCH)
    plain = build(make_config(**KB_ON, battle_record=False), tmp_path, knowledge=kb())
    assert off.text == plain.text                                   # byte for byte


class CatchGame(RoomsGame):
    def __init__(self):
        super().__init__()
        self.asked: list[tuple[list[str], int]] = []

    def catch_facts(self, words, turn=None):
        self.asked.append((list(words), turn))
        facts = self.observe().facts_text
        return {"lines": ["Party: 6 of 6."], "cases": ["new"], "goals": ["Catch a new pokemon"], "foe": "Abra",
                "party": 6, "screen": "first", "facts_text": facts + "\nParty: 6 of 6.",
                "facts_text_record": facts + "\nParty: 6 of 6."}


TURNS = [kb_reply(goals=["Catch a new pokemon"]), kb_reply(), kb_reply()]


def test_the_loop_asks_with_goals_and_turn_logs_always_and_shows_under_the_switch(tmp_path):
    game = CatchGame()
    model, records = run(tmp_path / "on", game, TURNS, catch_facts=True)
    assert "Party: 6 of 6." in last_user_text(model.of("turn")[1])
    assert game.asked[1] == (["Catch a new pokemon"], 2)
    assert records[1].extra["catch_facts"]["shown"] is True and records[1].extra["catch_facts"]["cases"] == ["new"]
    model, records = run(tmp_path / "off", CatchGame(), TURNS, catch_facts=False)
    assert "Party: 6 of 6." not in last_user_text(model.of("turn")[1])
    assert records[1].extra["catch_facts"]["shown"] is False
    off = [r.prompt for r in records]
    model, records = run(tmp_path / "none", RoomsGame(), TURNS, catch_facts=False)
    assert all("catch_facts" not in r.extra for r in records)
    assert [r.prompt for r in records] == off


# --- on the real game --------------------------------------------------------------------------------------------

def load_bare(bridge, src: Path, tmp_path: Path, **kw):
    """An adapter on ``src`` with no memory (a sidecar with nothing in it)."""
    from harness.gen3.adapter import Gen3Adapter
    state = tmp_path / src.name
    shutil.copy(src, state)
    Path(str(state) + ".adapter.json").write_text(json.dumps(
        {"version": 1, "milestones_at_start": [], "milestones_reached": [], "settled": False, "settle_how": None}))
    ad = Gen3Adapter(bridge, menu_choice=True, **kw)
    ad.load_checkpoint(state)
    return ad


@pytest.mark.rom
def test_a_catch_with_six_in_the_party_and_the_next_battle(rom_path, tmp_path):
    from harness.core.interfaces import Button, Choose, Press
    from harness.emu.bridge import MgbaBridge

    ad = load_bare(MgbaBridge(rom_path), FIX / "wp853" / "route25_turn8650.state", tmp_path)
    turn, shown = 8650, []
    for step in range(60):
        obs = ad.observe()
        ad.battle_record(PINNED, turn=turn)
        got = ad.catch_facts(PINNED, turn=turn)
        if got:
            shown.append((turn, obs.facts.get("mode_detail"), got["lines"]))
            assert got["facts_text"].replace("\n" + "\n".join(got["lines"]), "") == obs.facts_text
        if any("transferred" in line for _, _, ls in shown for line in ls):
            break
        if obs.mode == "battle":
            d = obs.facts.get("mode_detail")
            act = ([Choose("BAG"), Choose("POKé BALL"), Choose("USE")] if d == "battle_action_menu"
                   else [Choose("NO")] if d in ("battle_yes_no", "yes_no") else [Press(Button.B)])
        else:
            act = [Press(Button.RIGHT if step % 2 == 0 else Button.LEFT)]
        ad.act(act, auto_advance_text=True)
        turn += 1
    assert shown[0] == (8650, "battle_action_menu", [
        "Party: 6 of 6.", "This foe, Caterpie: 1 in your party; not caught since turn 8650.",
        "This foe is Caterpie; your goal names Abra."])
    catch = ad.wild_record.catches[-1]
    assert catch["species"] == "Caterpie" and catch["sent_to"] == "BILL'S PC" and catch["closed_turn"] == 8652
    last = shown[-1]
    assert last[1] == "battle_action_menu" and last[2][0] == (
        f"Party: 6 of 6. The game said your last catch, Caterpie ({last[0] - 8652} turns ago), was transferred to "
        "BILL'S PC.")
    assert ad.battle_record(PINNED, turn=last[0])["lines"][-1].startswith(
        f"Your last catch: in the Caterpie battle {last[0] - 8652} turns ago, in Route 25")
