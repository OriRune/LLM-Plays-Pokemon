"""tools/probe_conditions.py: names, conditions, goal lists over a log, talks, the replay and reply parsing.
No model and no emulator; the checks on the real Dec 1 logs skip when runs/ is missing."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

import probe_conditions as pc  # noqa: E402

H2 = "Pallet Town - your house 2F"
LAB = "Pallet Town - Professor Oak's Lab"
PLACES = [H2, "Pallet Town - your house 1F", "Pallet Town", "Pallet Town - Rival's House", LAB, "Route 1"]


def rec(turn, location="Pallet Town", x=5, y=5, facing="up", party=0, bag=(), changes=(), refl=(), seen=(),
        feedback="", prompt="", reply="", detail="free"):
    facts = {"location": location, "x": x, "y": y, "facing": facing, "mode_detail": detail,
             "party": [{}] * party,
             "snapshot": {"party_count": party, "bag": {"Items": [{"name": b, "quantity": 1} for b in bag]}}}
    extra = {"location": location, "knowledge": {"changes": list(changes)}, "seen_text": list(seen)}
    if refl:
        extra["reflection"] = {"changes": list(refl), "prompt": "", "raw": ""}
    return {"turn": turn, "facts": facts, "extra": extra, "feedback": feedback, "prompt": prompt, "reply_raw": reply}


def goals_change(turn, old, new, kind="goals", reason=None, place="Pallet Town"):
    return {"kind": kind, "turn": turn, "old": list(old), "new": list(new), "reason": reason, "place": place}


# --- names -------------------------------------------------------------------------------------------

def test_resolve_place_exact_short_part_and_refusals():
    assert pc.resolve_place("Pallet Town", PLACES) == ("Pallet Town", "ok")
    assert pc.resolve_place("professor oak's lab", PLACES) == (LAB, "ok")
    assert pc.resolve_place("Oak’s Lab", PLACES) == (LAB, "ok")          # a curly quote is the same
    assert pc.resolve_place("Rival", PLACES) == ("Pallet Town - Rival's House", "ok")
    assert pc.resolve_place("Professor Oak's house", PLACES) == (None, "unknown_place")
    assert pc.resolve_place("house", PLACES) == (None, "ambiguous")
    assert pc.resolve_place(3, PLACES) == (None, "not_a_name")


def test_known_names_town_from_a_label_exits_and_items_in_text():
    p1 = "Exits seen here:\n- north edge at x=12..13: leads to Route 1; 18 steps from here\n"
    recs = [rec(1, H2), rec(2, "Pallet Town", prompt=p1, seen=["Those are POKé BALLS.\nThey contain POKéMON!"]),
            rec(3, "Pallet Town", bag=["Potion"])]
    k1 = pc.known_names(recs, 1, ["Poké Ball", "Potion"])
    assert k1.places == [H2, "Pallet Town"] and k1.items == []
    k3 = pc.known_names(recs, 3, ["Poké Ball", "Potion"])
    assert "Route 1" in k3.places                      # named as where an exit leads, never entered
    assert set(k3.items) == {"Potion", "Poké Ball"}    # held; named (in the plural) in text shown
    # a place note that says "leads to" is not an exit line
    assert "the outside" not in pc.known_names([rec(1, prompt="1. The stairs leads to the outside.")], 1).places


# --- conditions ----------------------------------------------------------------------------------------

def test_check_condition_forms_and_faults():
    k = pc.Known(PLACES, ["Potion"])
    assert pc.check_condition({"in": "Route 1"}, k) == (True, "ok")
    assert pc.check_condition({"at": [16, 13], "in": "Pallet Town"}, k) == (True, "ok")
    assert pc.check_condition({"talked": [5, 4], "in": "Oak's Lab"}, k) == (True, "ok")
    assert pc.check_condition({"have": "POTION"}, k) == (True, "ok")
    assert pc.check_condition({"gone": "Potions"}, k) == (True, "ok")
    assert pc.check_condition({"party": 2}, k) == (True, "ok")
    assert pc.check_condition({"in": "Viridian City"}, k) == (False, "unknown_place")
    assert pc.check_condition({"have": "Oak's Parcel"}, k) == (False, "unknown_item")
    assert pc.check_condition({"talked": [5, "4"], "in": LAB}, k) == (False, "bad_tile")
    assert pc.check_condition({"at": [1, 2]}, k) == (False, "unknown_form")
    assert pc.check_condition({"party": 0}, k) == (False, "bad_number")
    assert pc.check_condition("Route 1", k) == (False, "not_an_object")


def test_same_condition():
    assert pc.same_condition({"in": "Oak's Lab"}, {"in": LAB}, PLACES)
    assert pc.same_condition({"at": [16, 13], "in": "Pallet Town"}, {"at": [16, 14], "in": "Pallet Town"}, PLACES)
    assert not pc.same_condition({"talked": [16, 13], "in": "Pallet Town"}, {"talked": [16, 14], "in": "Pallet Town"}, PLACES)
    assert not pc.same_condition({"in": "Pallet Town"}, {"in": LAB}, PLACES)
    assert pc.same_condition({"have": "Potions"}, {"have": "potion"}, PLACES)
    assert not pc.same_condition({"party": 1}, {"in": "Pallet Town"}, PLACES)


def test_holds_on_facts():
    f = rec(1, "Pallet Town", x=16, y=14, party=1, bag=["Potion"])["facts"]
    assert pc.holds({"in": "Pallet Town"}, f, PLACES) is True
    assert pc.holds({"in": LAB}, f, PLACES) is False
    assert pc.holds({"at": [16, 13], "in": "Pallet Town"}, f, PLACES) is True     # next to it
    assert pc.holds({"at": [17, 13], "in": "Pallet Town"}, f, PLACES) is False    # diagonal is not next to
    assert pc.holds({"have": "Potion"}, f, PLACES) is True
    assert pc.holds({"gone": "Potion"}, f, PLACES) is False
    assert pc.holds({"party": 1}, f, PLACES) is True and pc.holds({"party": 2}, f, PLACES) is False
    assert pc.holds({"in": "Pallet Town"}, {}, PLACES) is None


# --- goal lists over a log ----------------------------------------------------------------------------------

def game():
    """Turn 1 writes a goal and a side goal; a reflection logged in turn 2 adds a goal; turn 4 takes the first off
    with done; the player enters Route 1 at turn 4 and reads the sign at (3,3) during turn 5's act."""
    return [
        rec(1, H2, changes=[goals_change(1, [], ["Go to Route 1"]), goals_change(1, [], ["Read the sign at (3,3)"], kind="side_goals")]),
        rec(2, "Pallet Town", refl=[goals_change(2, ["Go to Route 1"], ["Go to Route 1", "Get a Pokémon"])]),
        rec(3, "Pallet Town"),
        rec(4, "Route 1", changes=[goals_change(4, ["Go to Route 1", "Get a Pokémon"], ["Get a Pokémon"], reason="done")]),
        rec(5, "Route 1", x=3, y=4, seen=["ROUTE 1"], feedback="Walked into the sign at (3,3) and read it."),
        rec(6, "Route 1", x=3, y=4, facing="up", party=1),
        rec(7, "Route 1", x=3, y=4, facing="up", party=1),
    ]


def test_timeline_shown_writes_removals():
    shown, writes, removals = pc.timeline(game())
    assert shown[1]["goals"] == [] and shown[2]["goals"] == ["Go to Route 1"]
    assert shown[3]["goals"] == ["Go to Route 1", "Get a Pokémon"]
    assert shown[5]["goals"] == ["Get a Pokémon"]
    assert [(w.turn, w.source, w.list, w.text) for w in writes] == [
        (1, "play", "goals", "Go to Route 1"), (1, "play", "side_goals", "Read the sign at (3,3)"),
        (2, "reflection", "goals", "Get a Pokémon")]
    assert removals == [{"turn": 4, "source": "play", "list": "goals", "text": "Go to Route 1", "how": "done"}]


def test_prompt_goals_and_check_timeline():
    p = ("## Your goals\n1. Go to Route 1  [written turn 1, while in Pallet Town]\n2. Get a Pokémon\n\n"
         "## Side goals: things to look at when you are near them\n- Read the sign at (3,3)  [written turn 1]\n\n## Facts\n")
    assert pc.prompt_goals(p) == {"goals": ["Go to Route 1", "Get a Pokémon"], "side_goals": ["Read the sign at (3,3)"]}
    recs = game()
    recs[2]["prompt"] = p
    assert pc.check_timeline(recs) == []
    recs[3]["prompt"] = p            # turn 4's prompt still shows both goals: right (taken off by turn 4's reply)
    assert pc.check_timeline(recs) == []
    recs[4]["prompt"] = p            # turn 5's prompt must not show the goal taken off
    assert pc.check_timeline(recs) == [5]


def test_talks_of_uses_the_faced_tile_and_named_tiles():
    t = pc.talks_of(game())
    assert t[5] == [("Route 1", (3, 3))]
    assert 4 not in t                # nothing was read in turn 4's act


def test_goal_entries_and_first_hold():
    recs = game()
    es = {(e["list"], e["text"]): e for e in pc.goal_entries("g1", recs)}
    route = es[("goals", "Go to Route 1")]
    assert route["shown_spans"] == [[2, 4]] and route["left"] == [[4, "play", "done"]] and not route["at_end"]
    route["condition"] = {"in": "Route 1"}
    assert pc.first_hold(route, recs) == 4
    sign = es[("side_goals", "Read the sign at (3,3)")]
    sign["condition"] = {"talked": [3, 3], "in": "Route 1"}
    assert pc.first_hold(sign, recs) == 6           # read in turn 5's act: off before prompt 6
    mon = es[("goals", "Get a Pokémon")]
    mon["condition"] = {"party": 1}
    assert mon["source"] == "reflection" and pc.first_hold(mon, recs) == 6


def test_replay_counts_with_and_without_the_check():
    recs = game()
    entries = pc.goal_entries("g1", recs)
    for e in entries:
        e["condition"] = {"Go to Route 1": {"in": "Route 1"}, "Get a Pokémon": {"party": 1}}.get(e["text"])
        e["finished_turn"] = 6 if e["text"] == "Read the sign at (3,3)" else None
    rows = {r["text"]: r for r in pc.replay_game("g1", entries, recs)["rows"]}
    assert rows["Go to Route 1"]["shown_finished"] == 1 and rows["Go to Route 1"]["shown_finished_with_check"] == 0
    assert rows["Get a Pokémon"]["shown_finished"] == 2 and rows["Get a Pokémon"]["first_goal_finished"] == 2
    assert rows["Get a Pokémon"]["shown_finished_with_check"] == 0
    # no condition, finished by hand at 6: shown at 6 and 7 with or without the check
    assert rows["Read the sign at (3,3)"]["shown_finished"] == 2
    assert rows["Read the sign at (3,3)"]["shown_finished_with_check"] == 2


def test_replay_marks_a_literal_unknown_place_as_refused():
    recs = game()
    entries = pc.goal_entries("g1", recs)
    for e in entries:
        e["condition"] = None
        if e["text"] == "Go to Route 1":
            e["literal"] = {"in": "Professor Oak's house"}
    rows = {r["text"]: r for r in pc.replay_game("g1", entries, recs)["rows"]}
    assert rows["Go to Route 1"]["refused_at_write"] is True
    assert rows["Get a Pokémon"]["refused_at_write"] is False


def test_merge_annotations_keeps_hand_fields():
    new = [{"game": "g1", "list": "goals", "text": "A", "turn": 3}, {"game": "g1", "list": "goals", "text": "B", "turn": 4}]
    old = [{"game": "g1", "list": "goals", "text": "A", "turn": 9, "condition": {"party": 1}, "reason": "r", "form": "party"}]
    out = pc.merge_annotations(new, old)
    assert out[0]["condition"] == {"party": 1} and out[0]["turn"] == 3 and "condition" not in out[1]


def test_goal_shares():
    es = [{"list": "goals", "text": "a", "condition": {"party": 1}, "form": "party", "shown_turns": 10, "reason": "x"},
          {"list": "goals", "text": "b", "condition": None, "form": None, "shown_turns": 30, "reason": "exploring; y"},
          {"list": "side_goals", "text": "c", "condition": None, "form": "talked", "shown_turns": 5, "reason": "no tile"}]
    s = pc.goal_shares(es)
    assert s["all"] == {"n": 3, "condition": 1, "form": 2, "shown": 45, "shown_condition": 10}
    assert s["goals"]["n"] == 2 and s["side_goals"]["condition"] == 0
    assert s["why_none"] == {"exploring": 1, "no tile": 1}


# --- step 2: prompts and replies ---------------------------------------------------------------------------

def test_add_rules_goes_after_the_side_goals_field():
    system = ('=== SYSTEM ===\nAnswer.\n- "goals": optional. Your goals.\n- "side_goals": optional. A second list.\n'
              '- "done": optional.\n\n=== USER ===\nhi\n')
    out = pc.add_rules(system)
    assert out.count(pc.RULES_TEXT) == 1
    assert out.index('- "side_goals"') < out.index(pc.RULES_TEXT) < out.index('- "done"')
    only_goals = '=== SYSTEM ===\n- "goals": optional. Your goals.\n- "remember": optional.\n'
    out2 = pc.add_rules(only_goals)
    assert out2.index('- "goals"') < out2.index(pc.RULES_TEXT) < out2.index('- "remember"')
    with pytest.raises(ValueError):
        pc.add_rules("=== SYSTEM ===\nnothing\n")


def test_rules_text_is_generic_and_short():
    assert pc.estimate_tokens(pc.RULES_TEXT) <= 120
    for word in ("Pallet", "Oak", "Route", "Viridian", "Parcel", "Potion"):
        assert word not in pc.RULES_TEXT          # rule 8: no game knowledge
    for form in pc.FORMS:
        assert f'"{form}"' in pc.RULES_TEXT


def test_reply_object_and_goal_items():
    raw = ('```json\n{"reasoning": "r", "actions": [], "goals": ["Plain", {"text": "Go", "until": {"in": "Route 1"}}, '
           '{"until": {"party": 1}}, 3], "side_goals": [{"text": "S"}]}\n```')
    obj = pc.reply_object(raw)
    items = pc.goal_items(obj)
    assert [(i["list"], i["text"], i["has_until"], i["shape"]) for i in items] == [
        ("goals", "Plain", False, "text"), ("goals", "Go", True, "object"), ("goals", None, True, "object_no_text"),
        ("goals", None, False, "other"), ("side_goals", "S", False, "object")]
    assert pc.reply_object('I think so. {"reasoning": "x", "goals": []} done') == {"reasoning": "x", "goals": []}
    assert pc.reply_object("no json") is None


def test_judge_reply_valid_and_faithful_from_the_annotation():
    annotated = [{"game": "g1", "list": "goals", "text": "Go to the lab", "condition": {"in": LAB}},
                 {"game": "g1", "list": "goals", "text": "Explore", "condition": None}]
    raw = json.dumps({"reasoning": "r", "goals": [
        {"text": "Go to the lab", "until": {"in": "Oak's Lab"}},
        {"text": "Explore", "until": {"in": "Pallet Town"}},
        {"text": "New", "until": {"in": "Viridian City"}},
        "Go to the lab  [written turn 5, while in Pallet Town]"]})
    out = pc.judge_reply(raw, {"game": "g1"}, pc.Known(PLACES, []), annotated, PLACES)
    a, b, c, d = out["items"]
    assert a["valid"] and a["faithful"] and a["could_have"]
    assert b["valid"] and b["faithful"] is False and b["could_have"] is False
    assert not c["valid"] and c["why"] == "unknown_place" and c["faithful"] is None
    assert not d["has_until"] and d["could_have"] is True
    assert (out["n_until"], out["n_valid"], out["n_valid_faithful"]) == (3, 2, 1)


def test_sample_counts_the_bar():
    res = {"items": [
        {"point": "c01", "json": True, "n_items": 2, "n_until": 1, "prompt_tokens": 1100,
         "items": [{"text": "A", "until": {"party": 1}, "has_until": True, "valid": True, "faithful": True, "could_have": True},
                   {"text": "B", "until": None, "has_until": False, "could_have": True}]},
        {"point": "c01", "error": "down"}],
        "points": [{"id": "c01", "logged_prompt_tokens": 1000}]}
    c = pc.sample_counts(res)
    assert (c["replies"], c["errors"], c["could"], c["could_valid_faithful"], c["prompt_tokens_added"]) == (1, 1, 2, 1, 100.0)


# --- the real Dec 1 logs (read-only; skipped without them) ---------------------------------------------------

def _have_logs() -> bool:
    return all((ROOT / run / "trial_1" / "turns.jsonl").exists() for run in pc.GAMES.values())


@pytest.mark.skipif(not _have_logs(), reason="the Dec 1 game logs are not under runs/")
def test_real_logs_lists_rebuild_and_choice_is_frozen():
    for g in pc.GAMES:
        assert pc.check_timeline(pc.game_records(g)) == [], g
    assert pc.chosen_ok()
    assert len(pc.CHOSEN) == 30


@pytest.mark.skipif(not _have_logs(), reason="the Dec 1 game logs are not under runs/")
def test_real_logs_goal_file_covers_every_goal_and_hand_conditions_are_valid():
    data = json.loads(pc.GOALS_FILE.read_text(encoding="utf-8"))["goals"]
    have = {(e["game"], e["list"], e["text"]) for e in data}
    for g in pc.GAMES:
        for e in pc.goal_entries(g, pc.game_records(g)):
            assert (g, e["list"], e["text"]) in have
    assert all("condition" in e and e.get("reason") for e in data)
    assert pc.check_hand(data) == []
