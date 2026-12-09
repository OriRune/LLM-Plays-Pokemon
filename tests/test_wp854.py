"""WP8.54: the menu entry the reasoning named, beside the one the presses chose (the ``said_vs_pressed`` switch).

Without the ROM: the reading of the reasoning on the Qwen 4 game's Magnemite battle (``runs/20261206-190256_*``,
T7801 to 7811, the replies quoted as logged) and on the case Codex's review warned of (T7804, "Using FIGHT then
Bubble": a match), negations, two entries named, no word of choosing; the keeper (the line at the next prompt at a
move decision, "Last turn" or "On turn N", the same Pokémon, the entry still listed, a match clearing it, the wait
running out); the move list's entries and the decision on screen from logged facts; the switch's needs; the loop
(the line added to the result only under the switch, logged always, prompts byte for byte without it). With the
ROM: the bench save B8 (``states/bench/b8_engineer_bernie.state``, that battle at T7804) driven through ``act``:
FIGHT, DOWN, A chose BUBBLE where the reasoning said Water Gun, and a choose of WATER GUN matched.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.core.config import ConfigError, HelpConfig
from harness.core.said_pressed import SaidVsPressed, intended, mismatch_line
from harness.gen3.menupicks import menu_now, move_labels
from tests.test_goal_check import RoomsGame, run
from tests.test_knowledge_loop import kb_reply
from tests.test_loop import last_user_text

ROOT = Path(__file__).resolve().parent.parent
MOVES = ["TACKLE", "WATER GUN", "BUBBLE", "WITHDRAW"]

# The reasoning of each turn of the Magnemite battle that picked a move, as logged, with the move the presses chose.
LOGGED = [
    (7801, "Blastoise is poisoned but has plenty of HP. Nidorino is Lv18 and Water Gun should one-shot it. I'll use "
           "FIGHT then pick Water Gun.", "BUBBLE", "WATER GUN"),
    (7805, "Magnemite is at 3% HP and Blastoise is confused. I'll try using Bubble again - if the confusion makes me "
           "hit myself, I might need to switch or use a different move, but one more attack should finish it.",
     "BUBBLE", "BUBBLE"),
    (7806, "Bubble has no PP left, so I'll use Water Gun instead. The cursor is on Bubble, so I need to move up to "
           "Water Gun and select it.", "TACKLE", "WATER GUN"),
    (7808, "Blastoise is confused and at 63/136 HP with poison. Water Gun has 12 PP and should be super effective "
           "against Magnemite. I'll use Water Gun to finish this quickly.", "BUBBLE", "WATER GUN"),
    (7809, "The cursor is on BUBBLE which has no PP. I need to move UP to WATER GUN and select it.", "TACKLE",
     "WATER GUN"),
    (7810, "Blastoise is at 15/136 HP, confused and poisoned. Water Gun has 12 PP left and is super effective against "
           "Magnemite (Steel type). I'll try Water Gun - if confusion hits again it might hurt itself, but I need to "
           "end this battle.", "BUBBLE", "WATER GUN"),
    (7811, "Blastoise is at 15 HP and confused. Water Gun should still work despite confusion (might hit itself). "
           "Need to move cursor from BUBBLE to WATER GUN (UP) and use it.", "TACKLE", "WATER GUN"),
]


@pytest.mark.parametrize("turn,reasoning,chosen,said", LOGGED)
def test_the_logged_reasonings(turn, reasoning, chosen, said):
    assert intended(reasoning, MOVES) == (said, "chosen")


def test_the_case_the_review_warned_of_is_a_match():
    k = SaidVsPressed()
    out = k.after_act(7804, "Using FIGHT then Bubble (DOWN x2, A)", [pick("BUBBLE")])
    assert out["decisions"][0]["decision"] == "match" and not k.waiting


@pytest.mark.parametrize("reasoning,why", [
    ("I will use Tackle or Water Gun", "several"),
    ("I'll just hope for the best with Bubble or Water Gun.", "several"),   # the 12B's T1895, before: Water Gun
    ("Tackle missed last time.", "no_choice_word"),
    ("Bubble has no PP left.", "no_choice_word"),
    ("", "no_reasoning"),
    ("Run away from this battle.", "none_named"),
    ("Water Gun is better than Tackle here, so I will use Water Gun", "chosen"),
    ("Don't use Tackle", "no_choice_word"),
])
def test_unclear_cases_name_nothing(reasoning, why):
    said, got = intended(reasoning, MOVES)
    assert got == why and (said is None) == (why != "chosen")


def pick(chosen, who=1, labels=MOVES):
    return {"kind": "move", "labels": list(labels), "chosen": chosen, "who": who}


def test_the_keeper_over_the_logged_battle():
    k = SaidVsPressed()
    seen = []
    for turn, reasoning, chosen, _ in LOGGED:
        got = k.before_prompt(turn, {"kind": "move", "labels": MOVES, "who": 1})
        seen.append((turn, got and got.get("line")))
        k.after_act(turn, reasoning, [pick(chosen)])
    assert seen == [(7801, None), (7805, "On turn 7801 you said WATER GUN; the press chose BUBBLE."),
                    (7806, None), (7808, "On turn 7806 you said WATER GUN; the press chose TACKLE."),
                    (7809, "Last turn you said WATER GUN; the press chose BUBBLE."),
                    (7810, "Last turn you said WATER GUN; the press chose TACKLE."),
                    (7811, "Last turn you said WATER GUN; the press chose BUBBLE.")]


def test_the_keeper_waits_for_its_kind_its_chooser_and_the_entry():
    k = SaidVsPressed()
    k.after_act(10, "I'll use Water Gun", [pick("TACKLE")])
    assert k.before_prompt(11, None) is None                                   # no move decision on screen
    assert k.before_prompt(11, {"kind": "move", "labels": MOVES, "who": 2})["why"] == "other_chooser"
    assert k.before_prompt(12, {"kind": "move", "labels": ["TACKLE", "EMBER"], "who": 1})["why"] == "not_listed"
    assert k.before_prompt(13, {"kind": "move", "labels": MOVES, "who": 1})["line"] == mismatch_line(
        "WATER GUN", "TACKLE", 10, 13)
    assert k.before_prompt(14, {"kind": "move", "labels": MOVES, "who": 1}) is None   # shown once
    k.after_act(20, "I'll use Water Gun", [pick("TACKLE")])
    assert k.before_prompt(31, {"kind": "move", "labels": MOVES, "who": 1})["expired"]["turn"] == 20
    k.after_act(40, "I'll use Water Gun", [pick("TACKLE")])
    k.after_act(41, "I'll use Water Gun", [pick("WATER GUN")])              # a match clears it
    assert not k.waiting
    assert k.after_act(42, "I'll use Water Gun", []) is None


def test_the_move_list_and_the_decision_on_screen():
    assert move_labels("  TACKLE    WATER GUN\n> BUBBLE    WITHDRAW\nPP 0/30\nTYPE/WATER") == MOVES
    assert move_labels("  TACKLE    > EMBER\n  -    -\nPP 30/30") == ["TACKLE", "EMBER"]
    mon = {"side": "player", "position": 0, "personality": 7, "moves": [{"name": n.title()} for n in MOVES]}
    data = {"mode": "battle", "mode_detail": "battle_action_menu", "battle": {"battlers": [mon]}}
    assert menu_now(data) == {"kind": "move", "labels": MOVES, "who": 7, "screen": "battle_action_menu"}
    data = {**data, "mode_detail": "battle_move_menu", "mode_text": "  TACKLE    WATER GUN\n> BUBBLE    WITHDRAW\nPP"}
    assert menu_now(data)["labels"] == MOVES
    assert menu_now({**data, "mode_detail": "bag"}) is None
    assert menu_now({"mode": "overworld", "mode_detail": "free"}) is None


def test_the_switch_needs_the_result():
    with pytest.raises(ConfigError):
        HelpConfig(said_vs_pressed=True, action_feedback=False)
    assert HelpConfig(said_vs_pressed=True).said_vs_pressed
    assert not HelpConfig(preset="full").said_vs_pressed


class MenuGame(RoomsGame):
    """A game whose every act picked TACKLE from a move list and whose every screen decides a move."""

    def menu_picks(self):
        return [pick("TACKLE")]

    def menu_now(self):
        return {"kind": "move", "labels": MOVES, "who": 1, "screen": "battle_action_menu"}


SAID = [kb_reply(reasoning="I'll use FIGHT then pick Water Gun."), kb_reply(reasoning="Tackle it."), kb_reply()]
LINE = "Last turn you said WATER GUN; the press chose TACKLE."


def test_the_loop_adds_the_line_to_the_result_only_under_the_switch(tmp_path):
    model, records = run(tmp_path / "on", MenuGame(), SAID, said_vs_pressed=True)
    second = last_user_text(model.of("turn")[1])
    assert f"## Result of your last action\n" in second and LINE in second
    assert records[0].extra["said_vs_pressed"]["act"]["decisions"][0]["decision"] == "mismatch"
    assert records[1].extra["said_vs_pressed"]["prompt"] == {
        "kind": "move", "line": LINE, "waiting": {"turn": 1, "said": "WATER GUN", "chosen": "TACKLE", "who": 1},
        "screen": "battle_action_menu", "shown": True}
    assert records[1].feedback is None or LINE not in records[1].feedback     # the record keeps the adapter's line
    assert LINE not in last_user_text(model.of("turn")[2])                      # shown once
    model, records = run(tmp_path / "off", MenuGame(), SAID, said_vs_pressed=False)
    assert LINE not in last_user_text(model.of("turn")[1])
    assert records[1].extra["said_vs_pressed"]["prompt"]["shown"] is False
    off = [r.prompt for r in records]
    model, records = run(tmp_path / "none", RoomsGame(), SAID, said_vs_pressed=False)
    assert all("said_vs_pressed" not in r.extra for r in records)
    assert [r.prompt for r in records] == off


# --- on the real game --------------------------------------------------------------------------------------------

B8 = ROOT / "states" / "bench" / "b8_engineer_bernie.state"


@pytest.mark.rom
def test_the_b8_battle_driven_through_act(rom_path):
    from harness.core.interfaces import Button, Choose, Press
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter

    bridge = MgbaBridge(rom_path)
    ad = Gen3Adapter(bridge, menu_choice=True)
    ad.load_checkpoint(B8)
    ad.observe()
    now = ad.menu_now()
    assert now["labels"] == MOVES and now["screen"] == "battle_action_menu"
    k = SaidVsPressed()
    r = ad.act([Choose("FIGHT"), Press(Button.DOWN), Press(Button.A)], auto_advance_text=True)
    assert "chose BUBBLE" in r.feedback
    assert ad.menu_picks() == [{"kind": "move", "labels": MOVES, "chosen": "BUBBLE", "who": now["who"],
                                "by": "button"}]
    k.after_act(7804, LOGGED[0][1], ad.menu_picks())
    ad.observe()
    assert k.before_prompt(7805, ad.menu_now())["line"] == "Last turn you said WATER GUN; the press chose BUBBLE."
    ad.load_checkpoint(B8)
    ad.observe()
    ad.act([Choose("FIGHT"), Choose("WATER GUN")], auto_advance_text=True)
    assert [(p["chosen"], p["by"]) for p in ad.menu_picks()] == [("WATER GUN", "choose")]
    assert k.after_act(7804, LOGGED[0][1], ad.menu_picks())["decisions"][0]["decision"] == "match"
    ad.act([Press(Button.B)], auto_advance_text=True)
    assert ad.menu_picks() == []                                   # an act with no pick on the move list


def test_memory_is_matched_without_the_said_line():
    """The user's decision (Dec 8, 2026): the said line must not change which memory entries are shown; the probe
    had found it did on 183 of 194 points, since memory is matched against the result text."""
    from harness.core.memory import History, KnowledgeBase
    from harness.core.prompt import build_prompt
    from tests.test_prompt import make_config, observation as _observation

    cfg = make_config(ram_facts=True, knowledge_base=True, notes=False)
    kb = KnowledgeBase()
    kb.write("water_gun_note", "WATER GUN works well on rock types", 1)
    kb.write("route_note", "The north exit of the route leads to the cave", 1)
    obs = _observation()
    plain = "Pressed A: the turn played out."
    with_line = plain + " Last turn you said WATER GUN; the press chose TACKLE."
    shown = lambda p: "WATER GUN works well" in p.text
    assert shown(build_prompt(cfg, "", obs, with_line, History.from_config(cfg), knowledge=kb))
    assert not shown(build_prompt(cfg, "", obs, with_line, History.from_config(cfg), knowledge=kb,
                                  memory_feedback=plain))
