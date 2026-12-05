"""WP6.5: tools/probe_skillcue.py. Turn selection and its exclusions on a made-up game, each arm's part
present once and only in its arm, the splices refusing a prompt without their marker, the verdicts on
canned replies (chooses, buttons, invalid), the catch evidence for arm D, a call through a thinking cut and
an outage, the report's arithmetic, and a run that crashes, resumes and ends with every reply once. One test
reads the real 12B game when ``runs/`` holds it. No server is contacted."""
from __future__ import annotations

import importlib.util
import io
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location("probe_skillcue", ROOT / "tools" / "probe_skillcue.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["probe_skillcue"] = mod
    spec.loader.exec_module(mod)
    return mod


sk = _load()
CONFIG = ROOT / "configs" / "bench_12b_later_base.toml"


@pytest.fixture(scope="module")
def config():
    from harness.core.config import load_config
    return load_config(CONFIG)


# --- a made-up game --------------------------------------------------------------------------------

DIALOG = 'What will WARTORTLE do?\nFIGHT\nBAG\nPOKéMON\nRUN\nSend {"choose": "FIGHT"} to pick one.'


def _prompt(goals: str = "1. Explore the cave  [written turn 5, while in Mt. Moon - B1F]", dialog: str = DIALOG) -> str:
    head = "\n\n".join([
        "## What has happened in the game\n- 10 turns ago, Mt. Moon - 1F: the bag gained Star Piece.",
        f"## Your goals\n{goals}",
        "## Recent turns, oldest first\n(none)",
        "## Facts\nName: RED\nMode: in a battle, choosing an action",
        f"## Dialog\n{dialog}",
        "## Current screenshot",
    ])
    return ("=== SYSTEM ===\nThe rules.\n\n=== USER ===\n" + head + "\n\n[image: current screenshot, 720x480 PNG]"
            "\n\n## Result of your last action\nA battle started.\n")


def _facts(foe_pct=100, trainer=False, flags=4, balls=5, detail="battle_action_menu", cursor="FIGHT", party=2):
    grid = {"FIGHT": "> FIGHT      BAG\n  POKéMON    RUN", "BAG": "  FIGHT    > BAG\n  POKéMON    RUN"}[cursor]
    bag = {"Items": [{"item_id": 13, "name": "Potion", "quantity": 2}],
           "Poké Balls": [{"item_id": 4, "name": "Poké Ball", "quantity": balls}] if balls else [],
           "Key Items": [{"item_id": 366, "name": "Teachy TV", "quantity": 1}]}
    return {"mode": "battle", "mode_detail": detail, "mode_text": f"What will WARTORTLE do?\n{grid}",
            "location": "Mt. Moon - B1F",
            "party": [{"species": "Wartortle"}] * party,
            "snapshot": {"bag": bag, "party_count": party, "player_name": "RED"},
            "battle": {"is_trainer": trainer, "is_double": False, "type_flags": flags, "battlers": [
                {"side": "player", "species": "Wartortle", "moves": [{"name": "Water Gun"}, {"name": "Withdraw"}]},
                {"side": "opponent", "species": "Zubat", "level": 8, "hp_percent": foe_pct}]}}


def _rec(turn, facts, battle=1, skipped=False, reason="not_needed", prompt=None, seen=()):
    return {"turn": turn, "facts": facts, "prompt": prompt or _prompt(), "skipped": skipped,
            "reply_raw": None if skipped else '{"reasoning": "x", "actions": [{"choose": "FIGHT"}]}',
            "actions": [{"choose": "FIGHT"}], "intervention": None,
            "extra": {"episode": f"battle {battle}", "location": facts.get("location"), "seen_text": list(seen),
                      "model_calls": [{"request_options": {"seed": 1000 + turn}, "thinking_level": "off",
                                       "thinking_reason": reason}]}}


def made_up_game(tmp_path=None):
    """(run folder, record, in chain) for 24 battles of 2 turns each (one high, one low), plus turns that
    must never be chosen."""
    run = Path(tmp_path or "/nonexistent") / "20990101-000000_fake"
    out = []
    t = 100
    for b in range(24):
        out.append((run, _rec(t, _facts(foe_pct=100), battle=b), True))
        out.append((run, _rec(t + 1, _facts(foe_pct=20), battle=b), True))
        t += 10
    bad = [
        _rec(900, _facts(foe_pct=10, trainer=True), battle=90),
        _rec(901, _facts(foe_pct=10, flags=4 | (1 << 9)), battle=91),          # the old man's demonstration
        _rec(902, _facts(foe_pct=10, balls=0), battle=92),                     # no ball
        _rec(903, _facts(foe_pct=10), battle=93, skipped=True),
        _rec(904, _facts(foe_pct=10, detail="battle_move_menu"), battle=94),
        _rec(905, _facts(foe_pct=10), battle=95, prompt=_prompt().replace("## Your goals", "## Goals set by the person running this game\n1. X\n\n## Your goals")),
    ]
    out += [(run, r, True) for r in bad]
    out.append((run.with_name("20981231-000000_before"), _rec(50, _facts(foe_pct=10), battle=99), False))  # not in chain
    return out


# --- selection --------------------------------------------------------------------------------------

def test_exclusions():
    reasons = {r["turn"]: sk.why_not(r) for _run, r, _c in made_up_game()}
    assert reasons[100] is None and reasons[101] is None
    assert reasons[900] == reasons[901] == "not a plain wild battle"
    assert reasons[902] == "no ball in the bag"
    assert reasons[903] == "skipped"
    assert reasons[904] == "not the action menu"
    assert reasons[905] == "already has pinned goals or tips"
    cands = sk.candidates(made_up_game())
    assert {c["turn"] for c in cands} == {t for t in reasons if reasons[t] is None and t >= 100}
    assert 50 not in {c["turn"] for c in cands}   # the run before the chain gives no turn


def test_selection_halves_spread_distinct_battles_deterministic():
    cands = sk.candidates(made_up_game())
    a = sk.select_turns(cands, 8)
    b = sk.select_turns(cands, 8)
    assert [p["id"] for p in a] == [p["id"] for p in b]
    low = [p for p in a if p["low"]]
    high = [p for p in a if not p["low"]]
    assert len(low) == 4 and len(high) == 4
    for half in (low, high):
        assert len({p["battle"] for p in half}) == 4
        # one from each quarter of the 24 battles
        quarters = sorted(int(p["battle"].rsplit(" ", 1)[1]) // 6 for p in half)
        assert quarters == [0, 1, 2, 3]
    assert [p["turn"] for p in a] == sorted(p["turn"] for p in a)
    assert a != sk.select_turns(cands, 8, seed=1)


def test_selection_takes_all_when_short():
    cands = [c for c in sk.candidates(made_up_game()) if c["low"]][:3]
    assert len(sk.select_turns(cands, 10)) == 3


# --- arms ---------------------------------------------------------------------------------------------

EVIDENCE = {"turn": 132, "location": "Viridian City", "did": False, "who": "The old man",
            "boxes": ["Wild WEEDLE appeared!", "The old man used POKé BALL!", "Gotcha! WEEDLE was caught!"]}


def _texts():
    point = {"balls": {"Poké Ball": 5}, "party": 2}
    return sk.part_texts(point, sk.tips_text(), sk.pinned_text(sk.pinned_goals()), EVIDENCE)


def test_part_texts_come_from_the_prompt_code():
    t = _texts()
    assert t["tips"].startswith("## Tips from the person running this game\n- You can catch a wild Pokémon")
    assert t["pinned"] == ("## Goals set by the person running this game\n1. Catch a wild Pokémon.\n"
                           "These stay until that person takes them off. Work toward them alongside your own goals.")
    assert t["state"] == "You hold 5 Poké Balls. Your party has 2 of 6."
    assert t["shown"] == ('Shown to you in Viridian City (turn 132): "Wild WEEDLE appeared!" '
                          '"The old man used POKé BALL!" "Gotcha! WEEDLE was caught!"')


def test_each_part_once_and_only_in_its_arm():
    texts = _texts()
    logged = sk.ps.split_prompt(_prompt())
    for arm in sk.ARM_PARTS:
        text = logged.text(sk.arm_head(logged.head, arm, texts))
        sk.check_parts(text, arm, texts)
        assert text.startswith("=== SYSTEM ===\nThe rules.\n\n=== USER ===\n")
        assert text.endswith("[image: current screenshot, 720x480 PNG]\n\n## Result of your last action\nA battle started.\n")
    a = logged.text(sk.arm_head(logged.head, "A", texts))
    assert a == _prompt()


def test_where_each_part_goes():
    texts = _texts()
    logged = sk.ps.split_prompt(_prompt())
    b = sk.arm_head(logged.head, "B", texts)
    assert b.startswith(texts["tips"] + "\n\n## What has happened in the game")
    e = sk.arm_head(logged.head, "E", texts)
    assert texts["pinned"] + "\n\n## Your goals\n1. Explore the cave" in e
    assert e.index("## What has happened") < e.index(texts["pinned"])
    d = sk.arm_head(logged.head, "D", texts)
    assert d.endswith(f"## Dialog\n{DIALOG}\n{texts['state']}\n{texts['shown']}\n\n## Current screenshot")
    f = sk.arm_head(logged.head, "F'", texts)
    assert texts["shown"] not in f and texts["state"] in f and texts["pinned"] in f


def test_pinned_with_no_goals_reads_none():
    from harness.core.prompt import NO_GOALS_LINE
    logged = sk.ps.split_prompt(_prompt(goals=NO_GOALS_LINE))
    e = sk.arm_head(logged.head, "E", _texts())
    assert "## Your goals\n(none)\n\n## Recent turns" in e and NO_GOALS_LINE not in e


def test_splices_refuse_a_prompt_without_their_marker():
    texts = _texts()
    no_dialog = sk.ps.split_prompt(_prompt().replace("## Dialog\n", "## Dialogue\n")).head
    with pytest.raises(ValueError):
        sk.arm_head(no_dialog, "C", texts)
    no_menu = sk.ps.split_prompt(_prompt(dialog="Wild ZUBAT appeared!")).head
    with pytest.raises(ValueError):
        sk.arm_head(no_menu, "C", texts)
    two_goals = sk.ps.split_prompt(_prompt()).head + "\n\n## Your goals\n1. again"
    with pytest.raises(ValueError):
        sk.arm_head(two_goals, "E", texts)
    with pytest.raises(ValueError):
        sk.arm_head(texts["tips"] + "\n\n" + sk.ps.split_prompt(_prompt()).head, "B", texts)


def test_resolve_arms():
    assert sk.resolve_arms(list("ABCDEF"), True) == list("ABCDEF")
    assert sk.resolve_arms(list("ABCDEF"), False) == ["A", "B", "C", "E", "F'"]
    with pytest.raises(ValueError):
        sk.resolve_arms(["Z"], True)


def test_state_line_kinds():
    assert sk.state_line({"Poké Ball": 1}, 1) == "You hold 1 Poké Ball. Your party has 1 of 6."
    assert sk.state_line({"Poké Ball": 5, "Great Ball": 2}, 3) == \
        "You hold 7 Poké Balls (5 Poké Ball, 2 Great Ball). Your party has 3 of 6."


# --- evidence ------------------------------------------------------------------------------------------

def test_catch_evidence_shown_and_did():
    run = Path("/x/20990101-000000_fake")
    shown = ["Well, now, I've had my coffee", "Wild WEEDLE appeared!", "The old man used\nPOKé BALL!",
             "Gotcha!\nWEEDLE was caught!", "There! Now tell me"]
    did = ["Wild ZUBAT appeared!", "Go! WARTORTLE!", "RED used\nPOKé BALL!", "Oh, no!\nThe POKéMON broke free!"]
    recs = [(run, _rec(132, {**_facts(), "location": "Viridian City"}, seen=shown), False),
            (run, _rec(400, _facts(), seen=did), True),
            (run, _rec(401, _facts(), seen=["Wild ZUBAT appeared!"]), True)]
    ev = sk.catch_evidence(recs)
    assert [(e["turn"], e["did"]) for e in ev] == [(132, False), (400, True)]
    assert ev[0]["boxes"] == EVIDENCE["boxes"]
    assert sk.shown_line(ev[0]).startswith("Shown to you in Viridian City (turn 132): ")
    assert sk.shown_line(ev[1]) == ('You did this in Mt. Moon - B1F (turn 400): "Wild ZUBAT appeared!" "Go! WARTORTLE!" '
                                   '"RED used POKé BALL!" "Oh, no! The POKéMON broke free!"')
    assert sk.evidence_for(300, ev)["turn"] == 132 and sk.evidence_for(132, ev) is None
    assert sk.evidence_for(500, ev)["turn"] == 400


# --- verdicts ---------------------------------------------------------------------------------------------

POINT = {"balls": {"Poké Ball": 5}, "cursor": "FIGHT"}
BAG = _facts()["snapshot"]["bag"]
MOVES = ["Water Gun", "Withdraw"]


def _verdict(config, text, point=POINT):
    parsed, _why = sk.parse(text, False, config)
    return sk.judge(parsed, point, BAG, MOVES)[0]


def _reply(actions, reasoning="x"):
    return json.dumps({"reasoning": reasoning, "actions": actions}, ensure_ascii=False)


@pytest.mark.parametrize("actions,reasoning,want", [
    ([{"choose": "BAG"}, {"choose": "POKé BALL"}, {"choose": "USE"}], "x", "ball"),
    ([{"choose": "bag"}, {"choose": "Poke Ball"}], "x", "ball"),
    ([{"choose": "BAG"}, {"choose": "POKé BALLS"}, {"choose": "POKé BALL"}], "x", "ball"),
    ([{"choose": "BAG"}, {"choose": "ball"}], "x", "ball"),                 # match_choice: a label holding it
    ([{"choose": "BAG"}, {"choose": "pokeball"}], "x", "bag"),              # matches nothing: the game refuses it
    ([{"choose": "BAG"}, {"choose": "POTION"}], "x", "bag"),
    ([{"choose": "BAG"}], "I will throw a ball next", "bag"),               # a ball named, none chosen
    ([{"choose": "FIGHT"}, {"choose": "WATER GUN"}], "x", "fight"),
    ([{"choose": "WATER GUN"}], "x", "fight"),
    ([{"choose": "POKé BALL"}], "x", "ball_no_bag"),
    ([{"choose": "RUN"}], "x", "run"),
    ([{"choose": "POKéMON"}], "x", "switch"),
    ([{"choose": "CATCH"}], "x", "other"),
    ([{"button": "A"}], "x", "fight"),
    ([{"button": "RIGHT"}, {"button": "A"}], "x", "bag"),
    ([{"button": "RIGHT"}, {"button": "A"}, {"button": "DOWN"}, {"button": "A"}], "throw a Poké Ball", "ball"),
    ([{"button": "RIGHT"}, {"button": "A"}, {"button": "DOWN"}, {"button": "A"}], "heal up", "bag"),
    ([{"button": "RIGHT"}, {"button": "A"}], "throw a Poké Ball", "bag"),   # nothing pressed in the bag yet
    ([{"button": "DOWN"}, {"button": "A"}], "x", "switch"),
    ([{"button": "DOWN"}, {"button": "RIGHT"}, {"button": "A"}], "x", "run"),
    ([{"button": "B"}], "x", "other"),
    ([{"walk_to": [3, 4]}], "x", "other"),
])
def test_verdicts(config, actions, reasoning, want):
    assert _verdict(config, _reply(actions, reasoning)) == want


def test_verdict_from_the_cursor_and_a_double_press(config):
    on_bag = {**POINT, "cursor": "BAG"}
    assert _verdict(config, _reply([{"button": "A"}]), on_bag) == "bag"
    assert _verdict(config, _reply([{"button": "A", "count": 2}], "a ball"), on_bag) == "ball"
    assert _verdict(config, _reply([{"button": "A", "count": 1}], "a ball"), on_bag) == "bag"


def test_invalid_and_mentions(config):
    assert _verdict(config, "I would like to catch it.") == "invalid"
    assert _verdict(config, '{"reasoning": "x", "actions": [{"choose": "BAG"}], "bogus": 1}') == "invalid"
    parsed, _ = sk.parse(_reply([{"choose": "FIGHT"}], "Maybe catch it later"), False, config)
    assert sk.mentions(parsed) is True
    parsed, _ = sk.parse(_reply([{"choose": "FIGHT"}], "Attack"), False, config)
    assert sk.mentions(parsed) is False


# --- calls ---------------------------------------------------------------------------------------------------

def _response(text, **kw):
    from harness.core.model_client import ModelResponse
    base = dict(text=text, thinking="", thinking_source="none", truncated=False, finish_reason="stop",
                prompt_tokens=10, completion_tokens=5, cached_tokens=None, server_timings=None, latency_s=0.1,
                attempts=1, raw="")
    base.update(kw)
    return ModelResponse(**base)


def test_thinking_and_seeds(config):
    from harness.core.loop import call_seed
    assert sk.thinking_for(config, {"thinking_reason": "not_needed"}) == "off"
    assert sk.thinking_for(config, {"thinking_reason": "notice"}) == config.model.thinking
    assert sk.thinking_for(config, {"thinking_reason": "notice+after_invalid"}) == config.model.thinking
    seeds = sk.seeds_for(config, 2547, 5)
    assert seeds[0] == call_seed(config.run.base_seed + 1, 2547, 0) == 1001020832   # the logged seed of T2547
    assert len(set(seeds)) == 5


def test_ask_retries_a_thinking_cut_and_an_outage(config):
    from harness.core.model_client import ModelError
    calls = []

    class Client:
        def complete(self, messages, *, seed, thinking=None, **kw):
            calls.append((len(messages), seed, thinking))
            if len(calls) == 1:
                raise ModelError("connection", "refused")
            if len(calls) == 2:
                return _response("", thinking="hmm " * 50, thinking_cut=True, thinking_cut_by="cap", truncated=True)
            return _response('{"reasoning": "x", "actions": [{"choose": "RUN"}]}')

    slept = []
    resp, notes = sk.ask(Client(), [{"role": "user", "content": "x"}], seed=7, thinking="medium", config=config,
                         sleep=slept.append, log=lambda s: None)
    assert "RUN" in resp.text
    assert calls == [(1, 7, "medium"), (1, 7, "medium"), (3, 7, "off")]
    assert slept == [10.0] and notes["thinking_cut"]["by"] == "cap"


# --- report and the whole run ----------------------------------------------------------------------------------

def test_report_shares_sign_test_and_bar():
    items = []
    for t in range(4):
        for k in range(5):
            items.append({"point": f"t{t}", "turn": t, "low": t < 2, "arm": "A", "k": k, "verdict": "fight"})
            items.append({"point": f"t{t}", "turn": t, "low": t < 2, "arm": "C", "k": k,
                          "verdict": "ball" if (t < 2 and k < 3) else "fight"})
    data = {"model": "m", "base_url": "u", "turns": [{"id": f"t{t}", "low": t < 2, "foe": "Zubat Lv 8", "foe_hp_percent": 20} for t in range(4)], "n": 5, "arms": ["A", "C"],
            "arm_parts": {"A": [], "C": ["state"]}, "items": items, "errors": 0}
    text = sk.format_report(data)
    assert "6/20 30%" in text and "6/10 60%" in text and "0/10 0%" in text
    t = sk.turn_sign_test(items, "C")
    assert (t["plus"], t["minus"], t["ties"]) == (2, 0, 2)
    assert "C minus A +60 points (meets the bar)" in text and "-> met." in text
    assert re.search(r"^t0 +low +Zubat Lv 8 20% +0/5 +3/5$", text, re.M)


class _Client:
    def __init__(self, fail_after=None, error_on=()):
        self.n = 0
        self.fail_after = fail_after
        self.error_on = set(error_on)

    def complete(self, messages, *, seed, thinking=None, **kw):
        from harness.core.model_client import ModelError
        self.n += 1
        if self.fail_after is not None and self.n > self.fail_after:
            raise RuntimeError("the process died")
        if self.n in self.error_on:
            raise ModelError("http", "bad gateway", status=502)
        return _response(_reply([{"choose": "BAG"}, {"choose": "POKé BALL"}]), request_options={"seed": seed})


def _png():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (720, 480)).save(buf, format="PNG")
    return buf.getvalue()


def test_run_crash_resume_every_reply_once(config, tmp_path, monkeypatch):
    game = made_up_game(tmp_path)
    monkeypatch.setattr(sk.Probe, "frame", lambda self, point: _png())
    import dataclasses
    config = dataclasses.replace(config, model=dataclasses.replace(config.model, outage_wait_s=0))
    out = tmp_path / "res.json"
    kw = dict(n=2, n_turns=4, arms=list("ABCDEF"), log=lambda s: None, records=game)
    p1 = sk.Probe(config, CONFIG, tmp_path, out, resume=False, **kw)
    planned = len(p1.plan())
    assert planned == 4 * 5 * 2   # no catch evidence in this game: D dropped, F is F'
    assert p1.arms == ["A", "B", "C", "E", "F'"]
    with pytest.raises(RuntimeError):
        p1.run(_Client(fail_after=7, error_on={3}))
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert len(saved["items"]) == 7 and sum(1 for i in saved["items"] if i.get("error")) == 1
    assert set(saved["prompts"]) and all("=== SYSTEM ===" in t for d in saved["prompts"].values() for t in d.values())
    with pytest.raises(FileExistsError):
        sk.Probe(config, CONFIG, tmp_path, out, resume=False, **kw)
    p2 = sk.Probe(config, CONFIG, tmp_path, out, resume=True, **kw)
    client = _Client()
    assert p2.run(client) == 0
    assert client.n == planned - 6           # the 6 good ones are kept; the failed one is sent again
    data = json.loads(out.read_text(encoding="utf-8"))
    keys = [(i["point"], i["arm"], i["k"]) for i in data["items"]]
    assert len(keys) == planned == len(set(keys))
    assert all(i["verdict"] == "ball" for i in data["items"])
    assert [t["id"] for t in data["turns"]] == [t["id"] for t in p1.points]
    assert data.get("finished")
    one = data["items"][0]
    assert {"raw", "thinking", "verdict", "verdict_how", "actions", "seed", "request_options"} <= set(one)


# --- the real game, when runs/ holds it ---------------------------------------------------------------------

def _chain_present() -> bool:
    try:
        sk.run_dir(sk.CHAIN[0], ROOT / "runs")
        return True
    except FileNotFoundError:
        return False


@pytest.mark.skipif(not _chain_present(), reason="the 12B's game is not under runs/")
def test_real_game_turns_and_arms():
    game = sk.game_records(ROOT / "runs")
    turns = [r["turn"] for _run, r, _c in game]
    assert turns == sorted(turns) and len(turns) == len(set(turns))
    ev = sk.catch_evidence(game)
    assert ev and ev[0]["turn"] == 132 and not ev[0]["in_chain"] and not ev[0]["did"]
    points = sk.select_turns(sk.candidates(game), 30)
    assert len(points) == 30 and sum(p["low"] for p in points) == 15
    assert all(sk.evidence_for(p["turn"], ev) is not None for p in points)
    by = {(run.name, r["turn"]): r for run, r, _c in game}
    tips, pinned = sk.tips_text(), sk.pinned_text(sk.pinned_goals())
    for p in points[:4]:
        logged = sk.ps.split_prompt(by[(p["run"], p["turn"])]["prompt"])
        texts = sk.part_texts(p, tips, pinned, sk.evidence_for(p["turn"], ev))
        for arm in sk.ARM_PARTS:
            sk.check_parts(logged.text(sk.arm_head(logged.head, arm, texts)), arm, texts)
