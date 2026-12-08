"""WP8.55: the last healing the player saw work, at a heal decision (the ``remedy_record`` switch).

Without the ROM: the record on made-up readings (an item and the game's box, a cure read from RAM out of battle, a
party healed by a person, a white-out never a remedy, a sale and a toss not uses, an item with no effect, a check
that showed nothing only under a goal about healing and never at a person or at open ground), the triggers (a new
goal about healing but not the goals held at a start, the first attempt that did nothing and a status under half HP
once in a stretch of need, a trigger met off a decision screen waiting for one, then running out), the sidecar, the
switch's needs, the prompt (the line at the end of the facts, only under the switch) and the loop (asked with the
goals and the turn, logged always, prompts byte for byte without it). With the ROM: the Qwen 4 game's turn-7350 save
in S.S. Anne 2F Room 4 (``fixtures/wp855/ssanne_turn7350.state``, from ``runs/20261206-165517_*``: Blastoise
10/127 and poisoned, as at T7351) driven through ``act``: a Potion from the bag ("BLASTOISE's HP was restored by 20
point(s)."), a Moon Stone that "won't have any effect", A at a wall under a goal about healing, and the line at the
next free prompt; and the bench's E5 save outside the Viridian City Pokémon Center (``states/bench/e5_heal.state``):
the nurse heals the party.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from harness.core.config import ConfigError, HelpConfig
from harness.gen3.remedies import RemedyRecord, heal_goals
from tests.test_goal_check import KB_ON, RoomsGame, kb, run
from tests.test_knowledge_loop import kb_reply
from tests.test_loop import last_user_text
from tests.test_prompt import build, make_config, observation, section

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "wp855"


def mon(hp=10, top=127, status=(), pp=(25, 25), pid=1, name="BLASTOISE"):
    return {"personality": pid, "nickname": name, "species": "Blastoise", "hp": hp, "max_hp": top,
            "status_names": list(status), "moves": [{"pp": pp[0], "max_pp": pp[1]}]}


def data(party, mode="overworld", detail="free", items=None, money=100, place="S.S. Anne - 2F Room 4", x=3, y=4,
         facing="up"):
    return {"mode": mode, "mode_detail": detail, "location": place, "x": x, "y": y, "facing": facing,
            "party": party, "snapshot": {"money": money, "bag": {"Items": [{"name": n, "quantity": q}
                                                                            for n, q in (items or {}).items()]}}}


def act(rec, start, end, boxes=(), feedback="", presses=(), who=None, readings=None, n=[0]):
    n[0] += 1
    rec.end_act(start, end, readings or [start, end], list(presses), list(boxes), feedback, who, n[0])


def test_an_item_from_its_box_and_a_cure_from_ram():
    rec = RemedyRecord()
    rec.text([], data([mon()]), 100)
    act(rec, data([mon(10, status=["poison"])], items={"Potion": 13}),
        data([mon(30, status=["poison"])], items={"Potion": 12}),
        boxes=["POTION was used on\nBLASTOISE.", "BLASTOISE's HP was restored\nby 20 point(s)."])
    assert rec.remedies[-1] == {"turn": 100, "act": rec.remedies[-1]["act"], "place": "S.S. Anne - 2F Room 4",
                                "kind": "item", "item": "Potion", "who": "BLASTOISE", "hp": 20, "cured": None}
    rec.text([], data([mon()]), 101)
    act(rec, data([mon(30, status=["poison"])], items={"Antidote": 1}), data([mon(30)], items={}))
    assert rec.remedies[-1]["item"] == "Antidote" and rec.remedies[-1]["cured"] == "poison"
    assert rec.line(105)[0] == ("Healing you saw work: Antidote on BLASTOISE cured its poisoning (in S.S. Anne - 2F "
                                "Room 4, 4 turns ago).")


def test_a_party_healed_by_a_person_and_never_by_a_white_out():
    rec = RemedyRecord()
    rec.text([], data([mon()]), 50)
    act(rec, data([mon(127, pp=(23, 25))], detail="yes_no"), data([mon(127)]), who="the woman at (3,5)")
    assert rec.remedies[-1]["kind"] == "party" and rec.remedies[-1]["who"] == "the woman at (3,5)"
    assert rec.line(65)[0] == ("Healing you saw work: the woman at (3,5) fully healed your party (in S.S. Anne - 2F "
                               "Room 4, 15 turns ago).")
    before = len(rec.remedies)
    wiped = data([mon(0)], mode="battle")
    act(rec, wiped, data([mon(127)], place="Viridian City - Pokémon Center 1F"), readings=[wiped])
    assert len(rec.remedies) == before                      # a white-out's healing is no remedy
    act(rec, data([mon(10)], items={"Potion": 2}, money=100), data([mon(10)], items={"Potion": 1}, money=150),
        boxes=["BLASTOISE's HP was restored by 20 point(s)."])
    act(rec, data([mon(10)], items={"Potion": 2}), data([mon(10)], items={"Potion": 1}), boxes=["Threw away 1 POTION."])
    assert len(rec.remedies) == before                      # a sale, a toss


def test_attempts_that_did_nothing():
    rec = RemedyRecord()
    rec.text(["Explore the ship"], data([mon()]), 10)
    act(rec, data([mon(30, status=["poison"])], items={"Moon Stone": 1}),
        data([mon(30, status=["poison"])], items={"Moon Stone": 1}), boxes=["It won't have any effect."],
        feedback="Chose BLASTOISE: a message appeared. Moon Stone was not used: it is still in your bag (x1).")
    assert rec.failed[-1]["kind"] == "item" and rec.failed[-1]["item"] == "Moon Stone"
    hurt = data([mon(30, status=["poison"])])
    act(rec, hurt, hurt, presses=[("A", hurt, {"category": None, "words": None, "ground": "#"})])
    assert len(rec.failed) == 1                              # a check counts only under a goal about healing
    rec.text(["Heal Blastoise at a bed"], hurt, 11)
    act(rec, hurt, hurt, presses=[("A", hurt, {"category": None, "words": None, "ground": "#"})])
    assert rec.failed[-1]["kind"] == "check" and rec.failed[-1]["tile"] == [3, 3]
    act(rec, hurt, hurt, presses=[("A", hurt, {"category": None, "words": None, "ground": "."})])
    act(rec, hurt, hurt, presses=[("A", hurt, {"category": "person", "words": "girl"})])
    act(rec, hurt, hurt, boxes=["A book."], presses=[("A", hurt, None)])
    assert len(rec.failed) == 2                              # open ground, a person, a text: none counts
    assert rec.line(13)[0] == "Tried and did nothing: checking (3,3), which showed nothing (in S.S. Anne - 2F " \
                              "Room 4, 2 turns ago)."


def test_the_triggers():
    rec = RemedyRecord()
    rec.remedies.append({"turn": 5, "act": 1, "place": "Room", "kind": "item", "item": "Potion", "who": "X",
                         "hp": 20, "cured": None})
    hurt = data([mon(100)])
    assert rec.text(["Heal at the Pokémon Center"], hurt, 10) is None     # the goals of a start are not new
    got = rec.text(["Heal at the Pokémon Center", "Cure the poison"], data([mon(100)], detail="bag"), 11)
    assert got["line"] is None and got["why"] == "not_a_decision" and got["trigger"] == ["goal"]
    got = rec.text(["Heal at the Pokémon Center", "Cure the poison"], hurt, 12)
    assert got["line"] == "Healing you saw work: Potion on X restored 20 HP (in Room, 7 turns ago)."
    assert got["goals"] == ["Cure the poison"] and got["turn_fired"] == 11
    assert rec.text(["Heal at the Pokémon Center", "Cure the poison"], hurt, 13) is None
    low = data([mon(40, status=["poison"])])
    assert rec.text([], low, 14)["trigger"] == ["low"]
    assert rec.text([], low, 15) is None                                   # once in a stretch of need
    rec.text([], data([mon(127)]), 16)                                     # whole again: a new stretch
    assert rec.text([], low, 17)["trigger"] == ["low"]
    rec.text(["Heal now"], data([mon(40)], detail="dialog"), 18)
    got = rec.text(["Heal now", "Heal again"], data([mon(40)], detail="dialog"), 19)
    for t in (20, 21):
        assert rec.text(["Heal now", "Heal again"], data([mon(40)], detail="dialog"), t)["why"] == "not_a_decision"
    assert rec.text(["Heal now", "Heal again"], data([mon(40)], detail="dialog"), 23)["why"] == "expired"
    assert heal_goals(["Heal Blastoise immediately", "Go to the Pokémon Center", "Check out the healthy snacks",
                       "Restore Blastoise's HP", "Explore"]) == [
        "Heal Blastoise immediately", "Go to the Pokémon Center", "Restore Blastoise's HP"]


def test_the_sidecar_merges():
    rec = RemedyRecord()
    rec.remedies.append({"turn": 5, "act": 1, "kind": "item"})
    rec.failed.append({"turn": 6, "act": 2, "kind": "check"})
    again = RemedyRecord()
    again.remedies.append({"turn": 9, "act": 3, "kind": "party"})
    again.load_json(json.loads(json.dumps(rec.to_json())))
    assert [e["act"] for e in again.remedies] == [1, 3] and len(again.failed) == 1
    again.load_json(None)
    assert len(again.remedies) == 2


def test_the_switch_needs_the_facts():
    with pytest.raises(ConfigError):
        HelpConfig(remedy_record=True, ram_facts=False, tile_grid=True)
    assert HelpConfig(remedy_record=True).remedy_record
    assert not HelpConfig(preset="full").remedy_record


LINE = "Healing you saw work: Potion on BLASTOISE restored 20 HP (in Room, 2 turns ago)."


def test_the_prompt_ends_the_facts_with_the_line_only_under_the_switch(tmp_path):
    on = build(make_config(remedy_record=True), tmp_path, remedy=LINE)
    assert section(on, "facts") == "## Facts\n" + observation().facts_text + "\n" + LINE
    off = build(make_config(), tmp_path, remedy=LINE)
    assert off.text == build(make_config(), tmp_path).text


class RemedyGame(RoomsGame):
    def __init__(self):
        super().__init__()
        self.asked = []

    def remedy_record(self, words, turn=None):
        self.asked.append((list(words), turn))
        return {"line": LINE, "trigger": ["goal"]} if turn == 2 else None


def test_the_loop_asks_logs_always_and_shows_under_the_switch(tmp_path):
    turns = [kb_reply(goals=["Heal Blastoise"]), kb_reply(), kb_reply()]
    game = RemedyGame()
    model, records = run(tmp_path / "on", game, turns, remedy_record=True)
    assert LINE in last_user_text(model.of("turn")[1]) and LINE not in last_user_text(model.of("turn")[2])
    assert game.asked[1] == (["Heal Blastoise"], 2)
    assert records[1].extra["remedy_record"] == {"line": LINE, "trigger": ["goal"], "shown": True}
    model, records = run(tmp_path / "off", RemedyGame(), turns, remedy_record=False)
    assert LINE not in last_user_text(model.of("turn")[1])
    assert records[1].extra["remedy_record"]["shown"] is False
    off = [r.prompt for r in records]
    model, records = run(tmp_path / "none", RoomsGame(), turns, remedy_record=False)
    assert [r.prompt for r in records] == off and all("remedy_record" not in r.extra for r in records)


# --- on the real game --------------------------------------------------------------------------------------------

def load_bare(bridge, src: Path, tmp_path: Path):
    from harness.gen3.adapter import Gen3Adapter
    state = tmp_path / src.name
    shutil.copy(src, state)
    Path(str(state) + ".adapter.json").write_text(json.dumps(
        {"version": 1, "milestones_at_start": [], "milestones_reached": [], "settled": False, "settle_how": None}))
    ad = Gen3Adapter(bridge, menu_choice=True)
    ad.load_checkpoint(state)
    return ad


@pytest.mark.rom
def test_a_potion_a_moon_stone_and_a_wall_on_the_ship(rom_path, tmp_path):
    from harness.core.interfaces import Button, Choose, Press
    from harness.emu.bridge import MgbaBridge

    ad = load_bare(MgbaBridge(rom_path), FIX / "ssanne_turn7350.state", tmp_path)
    words = ["Explore S.S. Anne thoroughly for items and trainers"]
    out = {}
    turn = 7351

    def play(actions, w=words):
        nonlocal turn
        ad.observe()
        out[turn] = ad.remedy_record(w, turn=turn)
        ad.act(actions, auto_advance_text=True)
        turn += 1

    play([Press(Button.START), Choose("BAG"), Choose("POTION"), Choose("USE"), Choose("BLASTOISE")])
    assert out[7351]["trigger"] == ["low"] and out[7351]["line"] is None      # 10/127 and poisoned: nothing seen yet
    assert ad.remedies.remedies[-1] == {"turn": 7351, "act": ad.remedies.remedies[-1]["act"],
                                        "place": "S.S. Anne - 2F Room 4", "kind": "item", "item": "Potion",
                                        "who": "BLASTOISE", "hp": 20, "cured": None}
    play([Press(Button.B), Press(Button.B)])
    play([Press(Button.START), Choose("BAG"), Choose("MOON STONE"), Choose("USE"), Choose("BLASTOISE")])
    assert ad.remedies.failed[-1]["item"] == "Moon Stone"
    play([Press(Button.B), Press(Button.B)])
    assert out[7354]["trigger"] == ["failed"] and out[7354]["why"] == "not_a_decision"
    play([Press(Button.B)])
    assert out[7355]["line"] == ("Healing you saw work: Potion on BLASTOISE restored 20 HP (in S.S. Anne - 2F Room 4, "
                                 "4 turns ago). Tried and did nothing: using Moon Stone, which the game said would "
                                 "have no effect (in S.S. Anne - 2F Room 4, 2 turns ago).")
    heal = words + ["Heal Blastoise immediately"]
    play([Press(Button.RIGHT), Press(Button.UP), Press(Button.A)], w=heal)   # to (4,4), then A at the wall (4,3)
    assert out[7356]["trigger"] == ["goal"]
    assert ad.remedies.failed[-1]["kind"] == "check" and ad.remedies.failed[-1]["tile"] == [4, 3]


@pytest.mark.rom
def test_the_nurse_heals_the_party(rom_path, tmp_path):
    from harness.core.interfaces import Button, Choose, Press, WalkTo
    from harness.emu.bridge import MgbaBridge

    ad = load_bare(MgbaBridge(rom_path), ROOT / "states" / "bench" / "e5_heal.state", tmp_path)
    words = ["Heal Bulbasaur at the Pokemon Center"]
    turn = 10
    for actions in ([Press(Button.RIGHT), Press(Button.UP)], [WalkTo(7, 4), Press(Button.UP), Press(Button.A)],
                    [Choose("YES")]):
        ad.observe()
        ad.remedy_record(words, turn=turn)
        ad.act(actions, auto_advance_text=True)
        turn += 1
    assert ad.remedies.remedies == [{"turn": 12, "act": ad.remedies.remedies[0]["act"],
                                     "place": "Viridian City - Pokémon Center 1F", "kind": "party",
                                     "who": "the nurse at (7,2)"}]
    assert ad.remedies.line(20)[0] == ("Healing you saw work: the nurse at (7,2) fully healed your party (in Viridian "
                                       "City - Pokémon Center 1F, 8 turns ago).")
