"""WP8.52, stage 0: the occurrence-level battle evidence feed (``harness.gen3.transcript``).

The proof cases of the design (section 2) are replayed through ``Gen3Adapter.act`` from fixtures rebuilt by
``tools/build_transcript_fixtures.py`` (each the game at the start of one logged turn of a real run, its adapter
sidecar cut to what a load needs) and from ``tests/fixtures/wp759/misty_turn5501.state``:

- T5501 (Misty): both "not very effective" boxes; the second on the foe's WATER PULSE on Wartortle;
- T7962: SHIFT to Blastoise, then Oddish's ABSORB, whose target is Blastoise;
- T2110 and T2111: Metapod knocked out, "BUG CATCHER CHARLIE is about to use CATERPIE.", the change question:
  the foe is Caterpie from the announcement, never RAM's Metapod at 0 HP;
- T7806: "used TACKLE!", "It's not very effective…", "Foe MAGNEMITE fainted!": a knockout;
- T8191: Fury Attack, one use, ``hits:2``;
- T8503: the foe's POISONPOWDER, a ``none`` message on a status move;
- Sonicboom and Seismic Toss written into the Spearow's first move slot: ``flags_cleared``, no message.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.gen3.transcript import (BattleTranscript, MoveTable, _types_in, derive, legal_moves, move_class)

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "transcript"
MISTY = ROOT / "tests" / "fixtures" / "wp759" / "misty_turn5501.state"


# --- no ROM ---------------------------------------------------------------------------------------------

MOVES = MoveTable({"WATER GUN": {"id": 55, "effect": 0, "power": 40, "type": "WATER", "class": "ordinary"},
                   "WATER PULSE": {"id": 352, "effect": 76, "power": 60, "type": "WATER", "class": "ordinary"},
                   "TACKLE": {"id": 33, "effect": 0, "power": 35, "type": "NORMAL", "class": "ordinary"},
                   "WITHDRAW": {"id": 110, "effect": 11, "power": 0, "type": "WATER", "class": "status"},
                   "BUBBLE": {"id": 145, "effect": 70, "power": 20, "type": "WATER", "class": "ordinary"}})
PARTY = {"WARTORTLE": ["Wartortle"], "PIDGEY": ["Pidgey"]}


def occ(*texts, start=0):
    return [{"ordinal": i + start, "text": t, "kind": "kept", "mode": "battle", "detail": "battle_message",
             "delivered": i + start} for i, t in enumerate(texts)]


def entry(act, texts, ctx=None, battle=1):
    return {"id": ["b1", act], "battles": [battle], "ctx": ctx or {}, "occ": occ(*texts)}


MENU_CTX = {"mode": "battle", "detail": "battle_action_menu", "player": {"nickname": "WARTORTLE",
            "species": "Wartortle"}, "foe": {"species": "Starmie"}, "party": PARTY}
BATTLES = {1: {"n": 1, "double": False, "demo": False}}


def test_move_classes_follow_pret():
    assert move_class(87, 1, 69) == "flags_cleared"        # Seismic Toss: EFFECT_LEVEL_DAMAGE
    assert move_class(130, 1, 49) == "flags_cleared"       # Sonicboom
    assert move_class(89, 1, 68) == "typecalc2"            # Counter
    assert move_class(1, 50, 165) == "typeless"            # Struggle
    assert move_class(135, 1, 237) == "shown_as_normal"    # Hidden Power
    assert move_class(11, 0, 110) == "status" and move_class(0, 40, 55) == "ordinary"


def test_a_verdict_is_attached_to_the_use_it_follows():
    uses, state = derive([entry(5501, ["WARTORTLE used\nWATER GUN!", "It's not very effective…",
                                       "Foe STARMIE used\nWATER PULSE!", "It's not very effective…"], MENU_CTX)],
                         BATTLES, MOVES)
    mine, foe = uses
    assert (mine["move"], mine["target"], [m["kind"] for m in mine["messages"]]) == ("WATER GUN", "Starmie", ["weak"])
    assert (foe["move"], foe["side"], foe["target"], [m["kind"] for m in foe["messages"]]) == \
        ("WATER PULSE", "foe", "Wartortle", ["weak"])
    assert all(u["attribution"] == "ok" for u in uses)
    assert state[1]["pending"]["move"] == "WATER PULSE"      # kept open past the act's end


def test_ambiguous_uses_never_count():
    # an actor who is not on the field
    uses, _ = derive([entry(1, ["PIDGEY used\nWATER GUN!", "It's super effective!"], MENU_CTX)], BATTLES, MOVES)
    assert uses[0]["attribution"] == "ambiguous" and uses[0]["reason"] == "actor_not_on_field"
    # a send-out between a use and its verdict
    uses, _ = derive([entry(1, ["WARTORTLE used\nWATER GUN!", "Go! PIDGEY!", "It's super effective!"], MENU_CTX)],
                     BATTLES, MOVES)
    assert uses[0]["reason"] == "send_out_between"
    # two party members with one nickname
    ctx = {**MENU_CTX, "party": {"WARTORTLE": ["Wartortle", "Squirtle"]}}
    uses, _ = derive([entry(1, ["Go! WARTORTLE!", "WARTORTLE used\nWATER GUN!"], ctx)], BATTLES, MOVES)
    assert uses[0]["reason"] == "doubled_nickname"
    # "It doesn't affect X…" naming someone else than the target
    uses, _ = derive([entry(1, ["WARTORTLE used\nWATER GUN!", "It doesn't affect\nFoe ONIX…"], MENU_CTX)],
                     BATTLES, MOVES)
    assert uses[0]["reason"] == "none_names_another"
    # a double battle and a demonstration are excluded whole
    for flag in ("double", "demo"):
        uses, _ = derive([entry(1, ["WARTORTLE used\nWATER GUN!"], MENU_CTX)], {1: {"n": 1, flag: True}}, MOVES)
        assert uses == []


def test_the_change_question_uses_the_announced_foe():
    ctx = {"mode": "battle", "detail": "battle_yes_no", "player": {"nickname": "WARTORTLE", "species": "Wartortle"},
           "foe": {"species": "Metapod"}, "party": PARTY}
    entries = [entry(1, ["WARTORTLE used\nTACKLE!", "Foe METAPOD\nfainted!", "BUG CATCHER is\nabout to use CATERPIE."],
                     MENU_CTX),
               entry(2, ["BUG CATCHER sent\nout CATERPIE!", "Foe CATERPIE used\nTACKLE!"], ctx)]
    uses, state = derive(entries, BATTLES, MOVES)
    assert uses[1]["actor_species"] == "Caterpie" and uses[1]["attribution"] == "ok"
    assert state[1]["foe"] == "Caterpie"


def test_the_book_survives_a_load_twice_and_a_fresh_start_empties_it():
    t = BattleTranscript(MOVES)
    t.see({"mode": "battle", "battle": {"is_trainer": True}, "snapshot": {"last_battle_outcome": "none"}}, 1)
    t.begin_act({"mode": "battle", "mode_detail": "battle_action_menu"})
    t.end_act(occ("WARTORTLE used\nWATER GUN!"), 1)
    saved = t.to_json()
    a, b = BattleTranscript(MOVES), BattleTranscript(MOVES)
    a.load_json(saved)
    b.load_json(saved)
    b.load_json(saved)
    assert a.to_json() == b.to_json() and a.branch == "b2" and a.entries == t.entries
    a.load_json(None)
    assert a.entries == [] and a.branch == "b2"


def test_the_cap_drops_whole_oldest_battles(monkeypatch):
    import harness.gen3.transcript as T
    monkeypatch.setattr(T, "MAX_OCCURRENCES", 5)
    t = BattleTranscript(MOVES)
    for n in (1, 2):
        t.see({"mode": "battle", "battle": {}, "snapshot": {"last_battle_outcome": "none"}}, n)
        t.begin_act({})
        t.end_act(occ("A", "B", "C"), n)
        t.see({"mode": "overworld", "snapshot": {"last_battle_outcome": "won"}}, n)
    assert [e["battles"] for e in t.entries] == [[2]] and t.cap_dropped == 3 and list(t.battles) == [2]


def test_legal_moves_follow_pp_disable_taunt_and_encore():
    data = {"battle": {"battlers": [{"side": "player", "moves": [
        {"id": 33, "name": "Tackle", "pp": 35}, {"id": 55, "name": "Water Gun", "pp": 0},
        {"id": 145, "name": "Bubble", "pp": 30}, {"id": 110, "name": "Withdraw", "pp": 40}]}]}}
    assert legal_moves(data, None, MOVES) == ["TACKLE", "BUBBLE", "WITHDRAW"]
    disable = bytearray(0x1C)
    disable[4:6] = (145).to_bytes(2, "little")      # Bubble disabled
    disable[0x13] = 2                               # taunted: no Withdraw
    assert legal_moves(data, bytes(disable), MOVES) == ["TACKLE"]
    disable = bytearray(0x1C)
    disable[6:8] = (145).to_bytes(2, "little")      # encored into Bubble
    assert legal_moves(data, bytes(disable), MOVES) == ["BUBBLE"]


def test_types_from_the_move_list_text():
    assert _types_in("  TACKLE     > WATER GUN\n  BUBBLE      WITHDRAW\nPP 16/25\nTYPE/WATER") == [("WATER GUN", "WATER")]
    assert ("BUBBLE", "WATER") in _types_in("> TACKLE (PP 35/35, NORMAL)\n  BUBBLE (PP 30/30, WATER)")
    assert _types_in("> TACKLE (PP 35/35)\n  BUBBLE (PP 30/30)") == []


def _book(*acts):
    t = BattleTranscript(MOVES)
    t.see({"mode": "battle", "battle": {"is_trainer": True}, "snapshot": {"last_battle_outcome": "none"}}, 1)
    for n, texts in acts:
        t.begin_act({"mode": "battle", "mode_detail": "battle_action_menu", "party": [],
                     "battle": {"battlers": [{"side": "player", "nickname": "WARTORTLE", "species": "Wartortle"},
                                             {"side": "opponent", "species": "Starmie"}]}})
        t.end_act(occ(*texts), n)
    return t


DECISION = {"mode": "battle", "mode_detail": "battle_action_menu", "battle": {"battlers": [
    {"side": "player", "nickname": "WARTORTLE", "species": "Wartortle"}, {"side": "opponent", "species": "Starmie"}]}}


def test_the_matchup_line_counts_only_what_the_model_was_shown():
    t = _book(*[(n, ["WARTORTLE used\nWATER GUN!", "It's not very effective…"]) for n in range(1, 5)],
              (5, ["WARTORTLE used\nWITHDRAW!"]))
    out = t.matchup(DECISION, ["TACKLE", "WATER GUN", "BUBBLE", "WITHDRAW"], 9)
    assert out["line"] == ("What the game said earlier after your Wartortle's moves hit Starmie, in menu order: "
                           'TACKLE: no use seen. WATER GUN: 4 uses; "It\'s not very effective…" after 4. '
                           "BUBBLE: no use seen. WITHDRAW: 1 use; no effect message.")
    t.types_seen["WATER GUN"] = {"type": "WATER", "channels": {"dialog": ["b1", 3]}}
    assert "WATER GUN (WATER): 4 uses" in t.matchup(DECISION, ["TACKLE", "WATER GUN"], 9, ["dialog"])["line"]
    assert "WATER GUN: 4 uses" in t.matchup(DECISION, ["TACKLE", "WATER GUN"], 9, ["screenshot"])["line"]
    assert "WATER GUN: 4 uses" in t.matchup(DECISION, ["TACKLE", "WATER GUN"], 3, ["dialog"])["line"]   # not before
    # a verdict the model was not shown (cut by the seen-text limit) does not count
    for e in t.entries:
        for o in e["occ"]:
            o["delivered"] = "dropped_limit" if "effective" in o["text"] else o["delivered"]
    t._derived = None
    assert t.matchup(DECISION, ["TACKLE", "WATER GUN"], 9)["why_not"] == "no_effect_message"
    # nothing to say on a legal move: not shown; not at another screen
    t2 = _book((1, ["WARTORTLE used\nTACKLE!"]))
    assert t2.matchup(DECISION, ["TACKLE"], 9)["line"] is None
    assert t2.matchup({**DECISION, "mode_detail": "battle_yes_no"}, ["TACKLE"], 9)["why_not"] == "not_a_decision"


# --- the real game --------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


# turn -> (the logged actions, the logged act's frames, the logged feedback): the replayed act must agree
LOGGED = {
    7962: ([{"choose": "SHIFT"}, {"choose": "FIGHT"}, {"choose": "TACKLE"}], 619,
           'Sent out BLASTOISE in place of DROWZEE, and the turn played out. Your Blastoise HP 133→126/136. The battle menu was open again after SHIFT, so the 2 actions you sent after it were not run: send them again now that the battle menu is open.'),   # WP7.92
    2110: ([{"button": "A", "count": 2}], 752,
           'Pressed A x2: the move list opened, cursor on TACKLE, then chose TACKLE and battle text appeared. The text was advanced for you (7 boxes), and now a question is waiting. Your Caterpie HP 15→17/21, foe Metapod HP 4%→0% (fainted). Caterpie grew to Lv 6.'),
    2111: ([{"button": "DOWN", "count": 1}, {"button": "A", "count": 1}], 245,
           'Pressed DOWN, A: cursor is now on NO, then answered NO.'   # + the trainer's next Pokemon (Dec 8, 2026),
           ' Foe Metapod had fainted, and foe Caterpie came out (HP 100%).'),   # told as fainted since WP2.28
    7806: ([{"button": "UP", "count": 1}, {"button": "A", "count": 1}], 603,
           'Pressed UP, A: cursor is now on TACKLE, then chose TACKLE and battle text appeared. The text was advanced for you (6 boxes), and now a question is waiting. Foe Magnemite HP 3%→0% (fainted).'),
    8191: ([{"choose": "FIGHT"}, {"choose": "FURY ATTACK"}], 707,
           'Chose FIGHT: the move list opened, then chose FURY ATTACK and battle text appeared. The text was advanced for you (4 boxes); along the way the battle ended: you won, and you can move again. Foe Spearow HP 47%→0% (fainted).'),
    8503: ([{"choose": "FIGHT"}, {"choose": "SWEET SCENT"}], 485,
           'Chose FIGHT: the move list opened, then chose SWEET SCENT and the turn played out.'),
}


def _adapter(bridge, state, menu_choice=True):
    from harness.gen3.adapter import Gen3Adapter
    a = Gen3Adapter(bridge, map_style="rays", menu_choice=menu_choice)
    a.resume(state)
    a.observe()
    return a


def _uses(result):
    return [(u["side"], u["move"], u.get("target"), u["attribution"], [m["kind"] for m in u["messages"]])
            for u in result.details["transcript"]["uses"]]


def _play(bridge, name, turns):
    from harness.core.reply import action_from_json
    a = _adapter(bridge, FIX / f"{name}.state")
    out = []
    for t in turns:
        if out:
            a.observe()
        actions, frames, feedback = LOGGED[t]
        r = a.act([action_from_json(x, "action") for x in actions], auto_advance_text=True)
        assert r.feedback == feedback and r.frames == frames
        out.append(r)
    return a, out


def test_t5501_both_verdicts(bridge):
    from harness.core.interfaces import Button, Choose, Press
    a = _adapter(bridge, MISTY)
    r = a.act([Choose("FIGHT"), Press(Button.A)], auto_advance_text=True)
    assert _uses(r) == [("player", "WATER GUN", "Starmie", "ok", ["weak"]),
                        ("foe", "WATER PULSE", "Wartortle", "ok", ["weak"])]
    occs = r.details["transcript"]["occurrences"]
    assert [o["delivered"] for o in occs] == [0, 1, 2, 3, 4, 5]
    a.observe()
    line = a.matchup_line(["dialog"])["line"]
    assert 'WATER GUN: 1 use; "It\'s not very effective…" after 1.' in line


def test_t7962_absorb_hits_the_pokemon_sent_in(bridge):
    _, (r,) = _play(bridge, "absorb_turn7962", [7962])
    assert _uses(r) == [("foe", "ABSORB", "Blastoise", "ok", ["super"])]


def test_t2110_t2111_the_announced_foe(bridge):
    a, (r1, r2) = _play(bridge, "metapod_turn2110", [2110, 2111])
    assert _uses(r1) == [("player", "TACKLE", "Metapod", "ok", ["target_fainted"])]
    assert r1.details["transcript"]["field"]["foe"] == "Caterpie"       # from "is about to use CATERPIE."
    assert r2.details["transcript"]["field"]["foe"] == "Caterpie"


def test_t7806_a_knockout(bridge):
    _, (r,) = _play(bridge, "magnemite_turn7806", [7806])
    assert _uses(r) == [("player", "TACKLE", "Magnemite", "ok", ["weak", "target_fainted"])]


def test_t8191_fury_attack_hit_twice(bridge):
    _, (r,) = _play(bridge, "fury_turn8191", [8191])
    assert _uses(r) == [("player", "FURY ATTACK", "Spearow", "ok", ["hits:2", "target_fainted"])]


def test_t8503_the_foes_status_move_drew_no_effect(bridge):
    _, (r,) = _play(bridge, "powder_turn8503", [8503])
    uses = r.details["transcript"]["uses"]
    assert _uses(r)[1] == ("foe", "POISONPOWDER", "Oddish", "ok", ["none"])
    assert uses[1]["move_class"] == "status" and uses[0]["move_class"] == "status"   # SWEET SCENT too


@pytest.mark.parametrize("move_id,name", [(49, "SONICBOOM"), (69, "SEISMIC TOSS")])
def test_injected_fixed_damage_moves_print_no_verdict(bridge, move_id, name):
    from harness.core.interfaces import Choose
    a = _adapter(bridge, FIX / "fury_turn8191.state")
    base = a.profile.symbol("gBattleMons")
    bridge.write_range(base + 0x0C, move_id.to_bytes(2, "little"))   # BattlePokemon.moves[0]
    bridge.write_range(base + 0x24, bytes([20]))                      # BattlePokemon.pp[0]
    a.observe()
    r = a.act([Choose("FIGHT"), Choose(name)], auto_advance_text=True)
    mine = [u for u in r.details["transcript"]["uses"] if u["side"] == "player"]
    assert mine[0]["move"] == name and mine[0]["move_class"] == "flags_cleared"
    assert not [m for m in mine[0]["messages"] if m["kind"] in ("super", "weak", "none")]


def test_the_hook_observes_only(bridge, monkeypatch):
    """The same act with the occurrences recorded and with recording turned into a no-op: the same seen
    texts, feedback, frames, picture and RAM."""
    import hashlib

    from harness.core.interfaces import Button, Choose, Press
    import harness.gen3.actions as A

    def play():
        a = _adapter(bridge, MISTY)
        r = a.act([Choose("FIGHT"), Press(Button.A)], auto_advance_text=True)
        ram = hashlib.sha1(bridge.read_range(0x02000000, 0x40000) + bridge.read_range(0x03000000, 0x8000)).hexdigest()
        return r.seen_text, r.feedback, r.frames, bridge.frame_count(), ram, bridge.frame().tobytes()

    on = play()
    monkeypatch.setattr(A.TextLog, "_occur", lambda self, *a, **k: None)
    assert play() == on


def test_the_sidecar_carries_the_book_and_loading_twice_is_the_same(bridge, tmp_path):
    from harness.core.interfaces import Button, Choose, Press
    a = _adapter(bridge, MISTY)
    a.act([Choose("FIGHT"), Press(Button.A)], auto_advance_text=True)
    path = tmp_path / "c.state"
    a.save_checkpoint(path)
    saved = json.loads((tmp_path / "c.state.adapter.json").read_text())["transcript"]
    assert saved["entries"] and saved["branches"] == ["b1", "b2"]
    b1, b2 = _adapter(bridge, path), _adapter(bridge, path)
    b2.load_checkpoint(path)
    assert b1.transcript.to_json() == b2.transcript.to_json()
    assert b1.transcript.branch == "b3" and b1.transcript.entries == saved["entries"]
    b1.resume(path, keep_memory=False)
    assert b1.transcript.entries == []


def _resumed_trial(bridge, tmp_path, source, method_on=True, **help_):
    """Three turns of the loop from ``source`` (a save holding a transcript) with a scripted model: FIGHT, then
    WATER GUN, each turn. Returns the records and the model."""
    from harness.core.config import parse_config
    from harness.core.interfaces import Scenario
    from harness.core.loop import ResumeFrom, run_trial
    from harness.core.runlog import RunLog, read_trial
    from harness.gen3.adapter import Gen3Adapter
    from tests.test_knowledge_loop import RoutingModel, kb_reply
    data = {"run": {"runs_dir": str(tmp_path / "runs")},
            "help": {"preset": "full", "notes": False, "knowledge_base": True, "game_knowledge": True, **help_}}
    config = parse_config(data, base_dir=tmp_path)
    turns = [kb_reply([{"choose": "FIGHT"}, {"choose": "WATER GUN"}], goals=["Beat Misty"])] * 3
    model = RoutingModel(turns)
    adapter = Gen3Adapter(bridge, map_style=config.prompt.map_style, menu_choice=True)
    if not method_on:
        adapter.matchup_line = None
    trial = RunLog(config).trial(1, seed=5, idle_frames=0)
    scenario = Scenario("misty", "misty", source, None, 3)
    run_trial(config, adapter, model, trial, scenario, seed=5, idle_frames=0, sleep=lambda s: None,
              resume=ResumeFrom(source, 5501))
    return read_trial(trial.turns_path.parent).records, model


def test_the_switch_off_from_a_save_with_a_transcript(bridge, tmp_path):
    """Resumed from a save whose sidecar holds a transcript: with the switch off every message is byte-identical to
    an adapter with no ``matchup_line``; on, the line is in the facts; the game plays the same either way."""
    from harness.core.interfaces import Button, Choose, Press
    a = _adapter(bridge, MISTY)
    a.act([Choose("FIGHT"), Press(Button.A)], auto_advance_text=True)        # T5501: a weak Water Gun on Starmie
    a.observe()
    source = tmp_path / "src.state"
    a.save_checkpoint(source)
    off, off_model = _resumed_trial(bridge, tmp_path / "off", source)
    none, none_model = _resumed_trial(bridge, tmp_path / "none", source, method_on=False)
    on, on_model = _resumed_trial(bridge, tmp_path / "on", source, matchup_record=True)
    assert off_model.calls == none_model.calls and [r.prompt for r in off] == [r.prompt for r in none]
    assert "matchups" in off[0].extra and "matchups" not in none[0].extra
    line = on[0].extra["matchups"]["line"]
    assert on[0].extra["matchups"]["rendered"] and line in on[0].prompt
    assert 'WATER GUN: 1 use; "It\'s not very effective…" after 1.' in line
    game = [(r.executed, r.feedback, r.extra.get("act_frames"), r.extra.get("seen_text"), r.milestones_new)
            for r in off]
    assert game == [(r.executed, r.feedback, r.extra.get("act_frames"), r.extra.get("seen_text"), r.milestones_new)
                    for r in on]
    assert len(on_model.calls) == len(off_model.calls)
