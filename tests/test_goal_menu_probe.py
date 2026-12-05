"""The goal-menu probe (WP8.27, ``tools/probe_goal_menu.py``): candidates only from prompt texts, de-duplication,
the stall sentence from logged facts, the reply's parsing, the score and resuming an output file."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import probe_goal_menu as pgm  # noqa: E402
from harness.core.model_client import ModelError, ModelResponse  # noqa: E402

TARGET = "Ground you have not walked: (17,2), 5 steps from here (east of you)."
EXIT_TARGET = ("A way out of here you have not used: the exit mat (6,12), press DOWN; 12 steps from here to (6,12) "
               "(south-west of you).")
ELSEWHERE_TARGET = ("Nothing left here. In Pewter City (4 exits away, first through the stairs or entrance at (1,6), "
                    "where you stand, then step LEFT onto it): the door at (25,4) has not been used.")
ASKED = ('591 turns ago, in Viridian City - Mart: "Hey! You came from PALLET TOWN? You know PROF. OAK, right? His '
         'order came in. Can I get you to take it to him?" You were given Oak\'s Parcel, which is still in your bag.')
UNTRIED = ("Not tried yet here: the exit mat at (6,12) (12 steps from here). The scientist at (11,10), the scientist "
           "at (3,11) and 1 more have not been talked to. The small red device at (5,1) and the small red device at "
           "(4,1) have not been checked. The sign at (7,1) and the sign at (6,1) have not been read. 1 person not "
           "talked to yet cannot be reached from where you are. The way to 1 exit was stopped at (22,11) by \"I "
           "absolutely forbid you. Go away!\" (25 turns ago). How far this place goes to the north has not been seen. "
           "Elsewhere, nearest first: in Route 22 (through 1 exit): the north not seen; in 1F (through 2 exits): 2 "
           "exits not tried, 1 person not talked to; in Cerulean City (no way there known yet): the east not seen; "
           "and 4 more places.")
LAB = "Pallet Town - Professor Oak's Lab"


def _prompt(*parts: str) -> str:
    return "## Facts\nLocation: Pallet Town - Professor Oak's Lab\nOther places: Pallet Town - 1F\n\n" + "\n\n".join(parts)


def test_untried_items_and_target_forms():
    got = pgm.untried_candidates(UNTRIED, LAB, _prompt(UNTRIED))
    texts = [c.text for c in got]
    assert texts == [
        f"Use the exit mat at (6,12) in {LAB}, not used yet",
        f"Talk to the scientist at (11,10) in {LAB}",
        f"Check the small red device at (5,1) in {LAB}",
        f"Read the sign at (7,1) in {LAB}",
        f"Find how far {LAB} goes to the north",
        "Go to Route 22: the north not seen",
        "Go to Pallet Town - 1F: 2 exits not tried, 1 person not talked to",   # whole name: it is in the prompt
    ]
    assert all(c.reachable is True for c in got)
    assert not any("Cerulean" in t or "forbid" in t for t in texts)      # no known way; past a stop
    assert pgm.target_candidate(TARGET, "Pallet Town").text == "Go to (17,2) in Pallet Town: ground you have not walked"
    assert pgm.target_candidate(EXIT_TARGET, LAB).text == f"Use the exit mat (6,12) in {LAB}, not used yet"
    assert pgm.target_candidate(ELSEWHERE_TARGET, "Route 4").text == "Go to Pewter City: the door at (25,4) has not been used"
    side = "The south side of this place has not been seen: (36,29), 4 steps from here (south of you), brings more of it into view."
    assert pgm.target_candidate(side, "Viridian City").text == "Go to (36,29) in Viridian City: the south side has not been seen"
    asked = pgm.asked_candidate(ASKED)
    assert asked.text == ('Do what you were asked in Viridian City - Mart: "Can I get you to take it to him?" '
                          "(you were given Oak's Parcel)")
    assert asked.covers == ("Oak's Parcel",)


def test_candidates_come_only_from_prompt_texts():
    prompt = _prompt(TARGET, ASKED, UNTRIED)
    pool = pgm.candidate_pool(pgm.target_candidate(TARGET, LAB, prompt), pgm.asked_candidate(ASKED),
                              pgm.untried_candidates(UNTRIED, LAB, prompt))
    kept, dropped = pgm.choose_candidates(pool, prompt, [], limit=10)
    assert kept and all(c.source in prompt for c in kept)
    assert [c.origin for c in kept[:2]] == ["target line", "asked line"]
    # a text that is not in the prompt never makes a candidate
    kept, dropped = pgm.choose_candidates(pool, _prompt(UNTRIED), [], limit=10)
    assert all(c.source in _prompt(UNTRIED) for c in kept)
    assert {d["why"] for d in dropped if d["kind"] in ("target", "asked")} == {"its source is not in the prompt"}


def test_dedup_against_goals_and_each_other():
    prompt = _prompt(EXIT_TARGET, ASKED, UNTRIED, ELSEWHERE_TARGET)
    pool = pgm.candidate_pool(pgm.target_candidate(EXIT_TARGET, LAB, prompt), pgm.asked_candidate(ASKED),
                              pgm.untried_candidates(UNTRIED, LAB, prompt))
    held = [pgm.HeldGoal("Deliver Oak's Parcel to Prof. Oak"),
            pgm.HeldGoal("Check the small red device at (5,1) in Professor Oak's Lab", LAB),
            pgm.HeldGoal("Talk to the scientist at (11,10)", "Viridian City")]      # another place's (11,10)
    kept, dropped = pgm.choose_candidates(pool, prompt, held, limit=10)
    texts = [c.text for c in kept]
    why = {d["text"]: d["why"] for d in dropped}
    assert f"Use the exit mat at (6,12) in {LAB}, not used yet" in why          # the target names the same mat
    assert "names (6,12)" in why[f"Use the exit mat at (6,12) in {LAB}, not used yet"] or "rewords" in \
        why[f"Use the exit mat at (6,12) in {LAB}, not used yet"]
    assert any(t.startswith("Do what you were asked") for t in why)            # a goal names the parcel
    assert f"Check the small red device at (5,1) in {LAB}" in why              # a side goal says it
    assert f"Talk to the scientist at (11,10) in {LAB}" in texts               # a goal of another place does not
    # one place to go to, offered once
    a = pgm.target_candidate(ELSEWHERE_TARGET, "Route 4", prompt)
    b = pgm.untried_candidates("Elsewhere, nearest first: in Pewter City (through 4 exits): 1 exit not tried.",
                               "Route 4", prompt)[0]
    kept, dropped = pgm.choose_candidates([a, b], prompt + "\n" + b.source, [])
    assert kept == [a] and "goes to Pewter City" in dropped[0]["why"]
    # the limit
    kept, dropped = pgm.choose_candidates(pool, prompt, [], limit=3)
    assert len(kept) == 3 and any("only 3 candidates" in d["why"] for d in dropped)


def _rec(turn, note=None, novel=False, held=True):
    return {"turn": turn, "note": note, "novel": novel, "held": held}


def test_stall_sentence_from_logged_facts():
    goal = "Check the item ball at (24,6)"
    # age from the stamp, nothing new counted from the logged turns after it (the save's turn included)
    recs = [_rec(t, novel=(t % 10 == 0)) for t in range(1, 121)]
    s, facts = pgm.stall_sentence(goal, 20, 120, recs)
    assert s == f'"{goal}" has been your goal for 100 turns with nothing new on 90 of them.'
    assert facts["kind"] == "age" and facts["nothing_new"] == 90
    # turns after the save are never used
    s2, _ = pgm.stall_sentence(goal, 20, 120, recs + [_rec(t, novel=True) for t in range(121, 300)])
    assert s2 == s
    # a log that covers only part of the goal's life says so
    s, _ = pgm.stall_sentence(goal, 20, 120, recs[80:])
    assert s == f'"{goal}" has been your goal for 100 turns, with nothing new on 36 of the last 40.'
    # no way, turns in a row up to the save
    recs = [_rec(t, note="Here in B2F, (24,6) is off screen; no way found from here.") for t in range(100, 121)]
    s, facts = pgm.stall_sentence(goal, 20, 120, recs)
    assert s == f'"{goal}" has had no way from here for 21 turns.' and facts["no_way_turns"] == 21
    # broken by the last turn: counted since written when that is most of them
    recs[-1] = _rec(120, note="In Mt. Moon - B2F, (24,6) is the item ball. You are in 1F now.")
    s, facts = pgm.stall_sentence(goal, 90, 120, recs)
    assert s == f'"{goal}" has had no way from here on 20 of the 21 turns since you wrote it 30 turns ago.'
    # unstamped: the logged turns whose prompt held it
    s, facts = pgm.stall_sentence(goal, None, 120, [_rec(t, held=t > 100) for t in range(90, 121)])
    assert s == f'"{goal}" has been your goal for 20 turns with nothing new on 20 of them.'
    # no log at all: the stamp's age alone
    assert pgm.stall_sentence(goal, 20, 120, [])[0] == f'"{goal}" has been your goal for 100 turns.'


def test_log_records_streams_a_trial(tmp_path):
    trial = tmp_path / "run" / "trial_1"
    trial.mkdir(parents=True)
    lines = [{"turn": t, "prompt": "## Your goals\n1. G", "extra": {"goal_notes": {"G": f"note {t}"},
                                                                  "stuck": {"novel": t == 2}}} for t in (1, 2, 3)]
    (trial / "turns.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + '\n{"turn": 4, "pro', encoding="utf-8")
    got = pgm.log_records(trial, "G", 2)
    assert got == [{"turn": 1, "note": "note 1", "novel": False, "held": True},
                   {"turn": 2, "note": "note 2", "novel": True, "held": True}]


@pytest.mark.parametrize("text,letter,own", [
    ('{"pick": "b"}', "b", None),
    ('{"pick": "(c)"}', "c", None),
    ('{"pick": "B) go to the route"}', "b", None),
    ('{"answer": "a"}', "a", None),
    ('```json\n{"pick": "a"}\n```', "a", None),
    ('I think so. {"pick": "c"} That is all.', "c", None),
    ("(b)", "b", None),
    ('{"pick": "d", "own": "  Go to Route 1  "}', "d", "Go to Route 1"),
    ('{"pick": "d", "text": "Go north"}', "d", "Go north"),
    ('{"pick": "b", "own": "ignored"}', "b", None),
])
def test_parse_pick(text, letter, own):
    assert pgm.parse_pick(text, "abcd") == (letter, own)


@pytest.mark.parametrize("text,reason", [
    ("I pick the route", "not_json"),
    ('{"goal": "x"}', "missing_field"),
    ('{"pick": "e"}', "bad_pick"),
    ('{"pick": 2}', "bad_pick"),
    ('{"pick": "d"}', "missing_own"),
    ('{"pick": "d", "own": "   "}', "missing_own"),
    ('{"pick": "a"} {"pick": "b"}', "not_json"),
])
def test_parse_pick_invalid(text, reason):
    with pytest.raises(pgm.BadPick) as err:
        pgm.parse_pick(text, "abcd")
    assert err.value.reason == reason
    with pytest.raises(pgm.BadPick):
        pgm.parse_pick('{"pick": "a"}', "abcd", truncated=True)


def _menu(name="m1", turn=100) -> pgm.Menu:
    c = pgm.Candidate("target", "Go to (17,2) in Pallet Town: ground you have not walked", TARGET, "target line",
                      "Pallet Town", "(17,2)", True)
    m = pgm.Menu(name, "x.state", turn, "Pallet Town", "Go to Oak's house", 1, '"Go to Oak\'s house" has been ...',
                 {}, [c], [], None)
    m.messages = [{"role": "user", "content": "menu " + name}]
    m.text = "menu " + name
    return m


class _Model:
    def __init__(self, replies):
        self.replies = list(replies)
        self.seeds = []

    def complete(self, messages, *, seed, schema=None, max_tokens=None, thinking=None):
        self.seeds.append(seed)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return ModelResponse(text=r, thinking="", thinking_source="none", truncated=False, finish_reason="stop",
                             prompt_tokens=10, completion_tokens=5, cached_tokens=None, server_timings=None,
                             latency_s=0.1, attempts=1, raw="{}")


def test_ask_score_and_resume(tmp_path):
    out = tmp_path / "menu.jsonl"
    menu = _menu()
    results = pgm.Results(out, resume=False, dry=False)
    model = _Model(['{"pick": "b"}', ModelError("connection", "down"), '{"pick": "c", "own": "Talk to (3,3)"}'])
    pgm.ask_menu(menu, model, results, n=3, base_seed=1000, max_tokens=150, thinking_off=True,
                 reach_of=lambda t: False, say=lambda s: None)
    assert len(set(model.seeds)) == 3
    with out.open("a", encoding="utf-8") as fh:                     # a crash in the middle of a line
        fh.write('{"type": "sample", "save": "m1", "menu": "')
    with pytest.raises(SystemExit):
        pgm.Results(out, resume=False, dry=False)                   # never mixed in without --resume
    again = pgm.Results(out, resume=True, dry=False)
    assert again.done("m1", menu.digest(), 0) and not again.done("m1", menu.digest(), 1)
    model2 = _Model(['{"pick": "a"}'])
    pgm.ask_menu(menu, model2, again, n=3, base_seed=1000, max_tokens=150, thinking_off=True,
                 reach_of=lambda t: False, say=lambda s: None)
    assert model2.seeds == [model.seeds[1]]                         # only the failed sample, with its own seed
    reread = pgm.Results(out, resume=True, dry=False)
    samples = reread.samples({"m1": menu.digest()})
    assert [(s["sample"], s["picked"]) for s in samples] == [(0, "target"), (1, "keep"), (2, "own")]
    assert sum(1 for r in reread.lines if r.get("type") == "menu") == 1
    table = pgm.score(samples, ["m1"])
    o = table["overall"]
    assert (o["valid"], o["not_keep"], o["own"]) == (3, 2, 1)
    assert o["moved_reachable"] == {"True": 1, "False": 1, "None": 0}
    assert o["meets_mark"] is True and o["not_keep_ci"][0] < 2 / 3 < o["not_keep_ci"][1]
    # a dry run's lines never count as done for a real run
    dry = pgm.Results(out, resume=True, dry=True)
    assert not dry.done("m1", menu.digest(), 0)
    # a changed menu is asked again
    changed = _menu()
    changed.text += " changed"
    assert not reread.done("m1", changed.digest(), 0)


def test_wilson():
    lo, hi = pgm.wilson(6, 10)
    assert 0.31 < lo < 0.32 and 0.83 < hi < 0.84
    assert pgm.wilson(0, 0) == (0.0, 1.0)


@pytest.mark.rom
def test_real_menus_on_bench_saves(rom_path):
    from harness.__main__ import gen3_adapter_factory
    from harness.core.config import load_config
    config = load_config(ROOT / "configs" / "bench_12b_later_base.toml")
    object.__setattr__(config.run, "rom_path", rom_path)
    adapter = gen3_adapter_factory(config)
    specs = {s.name: s for s in pgm.SAVES}
    e7 = pgm.build_menu(config, adapter, specs["e7"])
    assert e7.goal == "Go to Professor Oak's house" and "for 181 turns" in e7.stall
    e2 = pgm.build_menu(config, adapter, specs["e2"])
    for menu in (e7, e2):
        assert menu.candidates
        for c in menu.candidates:
            assert c.source in menu.turn_prompt                      # the rule: only what the prompt holds
            assert c.text not in menu.text.split("## Your goals")[1].split("## A goal")[0]
        assert menu.stall in menu.text and menu.text.count("(") >= len(menu.letters)
    assert any(c.kind == "target" for c in e2.candidates)
    assert not any("(5,1)" in c.text for c in e2.candidates)          # a side goal already says it
