"""The continuation battery's tools (WP5.11) on the fake corridor: a trial taken up at turn T goes on as the
uninterrupted one did, a replay that leaves the log is refused, ordinary resumes are unchanged; the scorer on made-up
RAM rows; the driver's plan, ledger and report. The real game is in ``test_continue_rom.py``."""
from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import continue_bench as cb  # noqa: E402
import continue_from as cf  # noqa: E402
import continue_score as cs  # noqa: E402

from harness.core.config import parse_config  # noqa: E402
from harness.core.operator import write_command  # noqa: E402
from harness.core.runner import resume_run, run_scenario  # noqa: E402
from harness.core.saves import read_checkpoint  # noqa: E402
from tests.test_loop import ScriptedModel  # noqa: E402
from tests.test_resume import Factory, SaveGame  # noqa: E402

LAST = 40
T = 30


class Walk(SaveGame):
    """The corridor with the player's tile in the facts as the real game has it, and novelty."""

    def observe(self):
        obs = super().observe()
        return replace(obs, facts={"snapshot": {"x": self.x}}, novelty=frozenset({f"stood:{self.x}"}))


class Player:
    """Answers from the seed alone, as a server with a fixed seed would: the same call gives the same reply. Told
    apart by ``call_seed``: tries 0 and 1 play, 100 and 101 (2 and 3 over 7) are a reflection's."""

    def __init__(self):
        self.seeds = []

    def complete(self, messages, *, seed, schema=None, max_tokens=None, thinking=None):
        self.seeds.append(seed)
        turn, attempt = divmod(seed - SEED * 1_000_003, 7)
        if attempt > 1:
            text = json.dumps({"reasoning": "looking back", "goals": [f"goal {seed}"]})
        elif attempt == 0 and turn % 5 == 3:
            text = "no JSON at all"
        else:
            text = json.dumps({"reasoning": f"because {seed}",
                               "actions": [{"button": ("RIGHT", "LEFT", "UP")[(turn * turn + attempt) % 3]}]})
        return ScriptedModel([text]).complete(messages, seed=seed)


SEED = 101


def config(tmp_path, runs="runs", **prompt):
    return parse_config({
        "run": {"runs_dir": str(tmp_path / runs), "scenario": "c1_walk", "trials": 1, "base_seed": SEED - 1,
                "checkpoint_interval": 3, "rom_path": str(tmp_path / "no.gba")},
        "help": {"notes": False, "knowledge_base": True, "reflection": True, "loop_detection": True, "action_feedback": True, "pathfinder": True, "ram_facts": True,
                 "dialog_text": True},
        "prompt": {"history_length": 4, "episode_history_length": 5, "reflection_interval": 9, "reasoning_turns": 2, **prompt},
        "stuck": {"area_turns": 6},
    }, base_dir=tmp_path)


@pytest.fixture
def source(tmp_path):
    """An uninterrupted trial of 40 turns, with two hints and a pinned goal from the operator on the way."""
    def hint(name, data):
        if name == "trial_start":
            hint.dir = Path(data["operator_dir"])
        elif name == "turn_end" and data["turn"] in (12, 25):
            write_command(hint.dir, "hint", f"look at turn {data['turn']}\nturns: 8")
            write_command(hint.dir, "pinned", f"pinned at {data['turn']}")
    out = run_scenario(config(tmp_path), Factory(Walk, 30), Player(), budget_turns=LAST, check_model=False, observer=hint)
    return out.run_dir / "trial_1"


def prompts(trial, first, last):
    return {t: r["prompt"] for t, r in cf.read_turns(trial, first, last).items()}


def test_the_source_has_what_the_replay_must_restore(source):
    records = cf.read_turns(source, 1, LAST)
    assert len(records) == LAST
    extras = [r["extra"] for r in records.values()]
    assert sum(bool(x.get("reflection")) for x in extras) >= 2
    assert any(x["stuck"]["events"] for x in extras) and any(x.get("operator") for x in extras)
    assert any(r["attempts"] for r in records.values())


@pytest.mark.parametrize("turn", (T, T + 1))      # T + 1: a checkpoint stands right before it
def test_a_trial_taken_up_at_t_goes_on_as_the_uninterrupted_one(source, tmp_path, turn):
    live = Player()
    cfg = cf.continuation_config(config(tmp_path), str(tmp_path / "no.gba"), tmp_path / "cont")
    lead = cf.lead_for(cfg)
    order = cf.starts(source, turn, lead)
    assert order[0].how == "replayed" and order[0].turn <= turn - 1 - lead
    assert all(s.how == "logged" and turn - 1 - lead < s.turn < turn for s in order[1:]) and len(order) > 1
    for start in order:
        played = cf.play_from(source, turn, cfg, window=LAST - turn + 1, live=live, factory=lambda c: Walk(30), start=start)
        assert played.diverged is None, (start, played.diverged)
        now, log = cf.read_turns(played.trial, turn, LAST), cf.read_turns(source, turn, LAST)
        assert list(now) == list(range(turn, LAST + 1))
        assert [r["prompt"] for r in now.values()] == [r["prompt"] for r in log.values()], start
        assert [r["extra"]["stuck"] for r in now.values()] == [r["extra"]["stuck"] for r in log.values()], start
        looked = [[(r["extra"].get("reflection") or {}).get("prompt") for r in d.values()] for d in (now, log)]
        assert looked[0] == looked[1] and any(looked[0]), start
        assert played.live_calls[0]["turn"] == turn
    run = json.loads((played.trial.parent / "run.json").read_text())
    assert run["tags"]["continue"]["turn"] == turn


def test_the_logged_replies_from_a_canned_client_give_the_logged_game(source, tmp_path):
    cfg = cf.continuation_config(config(tmp_path), str(tmp_path / "no.gba"), tmp_path / "cont")
    live = cf.CannedLive(cf.read_turns(source, T, LAST), SEED)
    played = cf.play_from(source, T, cfg, window=LAST - T + 1, live=live, factory=lambda c: Walk(30))
    assert played.diverged is None and live.unknown == 0 and played.live_calls
    assert prompts(played.trial, T, LAST) == prompts(source, T, LAST)


def test_a_logged_menu_pick_goes_by_what_it_chose():
    asked = [{"content": "## Pick one\n(a) keep it: \"old\"\n(b) Go north\n(c) Read 2 signs\n(d) write your own\n\n## Question\n"}]
    menu = {"menu": {"a": "keep", "b": "Help her", "c": "Go north", "d": "Read 2 signs", "e": "own"}, "raw": "raw"}
    picks = [json.loads(cf.same_pick(asked, {**menu, "pick": p, "text": t}))
             for p, t in (("a", None), ("d", "Read 2 signs"), ("b", "Help her"), ("e", "My own"))]
    assert picks == [{"pick": "a"}, {"pick": "c"}, {"pick": "d", "own": "Help her"}, {"pick": "d", "own": "My own"}]
    assert cf.same_pick(asked, {**menu, "pick": None}) == "raw"


def test_the_memory_entries_shown_may_change_but_not_the_memory():
    a = {"knowledge": "- A: one\n- B: two", "knowledge_names": "- C"}
    assert cf._selection(a, {"knowledge": "- A: one\n- C: three", "knowledge_names": "- B"})
    assert not cf._selection(a, {"knowledge": "- A: one\n- C: three", "knowledge_names": "- D"})
    assert not cf._selection(a, {"knowledge": "- A: other\n- B: two", "knowledge_names": "- C"})


def test_a_map_row_may_only_open():
    assert cf._opened("y9: blocked x13-17;", "y9: blocked x13; open x14-15; blocked x16-17;")
    assert not cf._opened("y9: open x13-17;", "y9: blocked x13; open x14-17;")
    assert not cf._opened("y9: blocked x13-17;", "y9: blocked x13; open x14-15;")


def test_an_ordinary_resume_is_not_the_same_and_is_unchanged(source, tmp_path):
    """What the tool is for: a plain resume at T has no history; and ``restore=None`` is that plain resume."""
    cp = read_checkpoint(cf.starts(source, T, 100)[-1].checkpoint)
    runs = []
    for k, extra in enumerate(({}, {"restore": None})):
        out = resume_run(config(tmp_path, f"plain{k}"), Factory(Walk, 30), Player(), cp, budget_turns=6, check_model=False,
                         report=lambda line: None, **extra)
        runs.append(prompts(out.run_dir / "trial_1", 1, LAST))
    assert runs[0] == runs[1]
    first = min(runs[0])
    assert runs[0][first] != prompts(source, first, first)[first]


def test_a_replay_that_leaves_the_log_is_refused_before_a_live_call(source, tmp_path):
    cfg = cf.continuation_config(config(tmp_path), str(tmp_path / "no.gba"), tmp_path / "cont")

    class Other(Walk):
        def act(self, presses, **kw):
            result = super().act(presses, **kw)
            self.acts = getattr(self, "acts", 0) + 1
            if self.acts == 3:
                self.x += 1
            return result

    live = Player()
    played = cf.play_from(source, T, cfg, window=3, live=live, factory=lambda c: Other(30))
    first = played.start.turn + 1
    assert played.diverged.startswith(f"turn {first + 3}: snapshot.x") and live.seeds == []


def test_a_logged_side_call_nobody_asks_for_is_named(source, tmp_path):
    cfg = cf.continuation_config(config(tmp_path, reflection_interval=1000), str(tmp_path / "no.gba"), tmp_path / "cont")
    live = Player()
    played = cf.play_from(source, T, cfg, window=3, live=live, factory=lambda c: Walk(30))
    assert "the log holds a reflection call the replay did not make" in played.diverged and live.seeds == []


def test_differences_are_listed_by_section_and_sentence():
    def rec(a, b):
        return {"prompt": a + b, "extra": {"prompt_sections": [
            {"name": "one", "start": 0, "end": len(a)}, {"name": "two", "start": len(a), "end": len(a + b)}]}}
    got = cf.prompt_differences(rec("A b. C d.\nsame\n", "x\ny\n"), rec("A b. C e. F.\nsame\n", "y\nx\n"))
    assert [(d.section, d.old, d.new) for d in got if d.section == "one"] == [("one", "C d.", "C e. F.")]
    assert {d.cause for d in got if d.section == "two"} == {"order"}


# --------------------------------------------------------------------------------------
# The scorer
# --------------------------------------------------------------------------------------

B1, B2 = "VAR_MAP_SCENE_VICTORY_ROAD_2F_BOULDER1", "VAR_MAP_SCENE_VICTORY_ROAD_2F_BOULDER2"


def row(turn, *readings, before=(), after=None, pushes=(), opened=(), wiped=False):
    return {"turn": turn, "readings": [list(r) if len(r) == 4 else [*r, "overworld"] for r in readings],
            "vars": {v: 100 if v in before else 0 for v in cs.SWITCHES},
            "vars_end": {v: 100 if v in (before if after is None else after) else 0 for v in cs.SWITCHES},
            "pushes": list(pushes), "opened": list(opened), "closed": [], "wiped": wiped}


def rec(turn, mode="overworld", skipped=False):
    return {"turn": turn, "mode": mode, "skipped": skipped}


def test_a_repeat_push_on_a_pressed_switch_is_no_event():
    push = {"from": [3, 19], "to": [2, 19], "fell": False}
    rows = [row(10, (cs.VR2F, 4, 19), after=(B1,), pushes=[push], opened=[[13, 10], [13, 11]]),
            row(11, (cs.VR2F, 4, 19), before=(B1,), pushes=[push])]
    s = cs.score(rows, [rec(10), rec(11)], "vr2f", 10)
    assert s["switches"] == 1 and s["pushes"] == 2 and s["ground_opened"] == 1
    assert s["first_productive"] == {"act": 1, "kind": "switch"} and s["productive"] and not s["quick_return"]


def test_return_before_and_after_the_productive_event():
    back = row(12, (cs.VR2F, 1, 9), (cs.VR1F, 3, 2))
    cross = row(14, (cs.VR2F, 12, 10), (cs.VR2F, 13, 10), (cs.VR2F, 13, 10), (cs.VR2F, 14, 10), before=(B1,))
    s = cs.score([back, cross], [rec(12), rec(14)], "vr2f", 12)
    assert s["quick_return"] and not s["productive"] and s["crossings"] == 1
    assert s["first_return"] == {"act": 1, "map": cs.VR1F} and s["first_productive"]["kind"] == "crossed"
    s = cs.score([row(14, *[r[:3] for r in cross["readings"]]), row(30, (cs.VR2F, 1, 9), (cs.VR1F, 3, 2))], [], "vr2f", 14)
    assert s["productive"] and not s["quick_return"] and s["first_return"]["act"] == 17


def test_next_floor_window_battles_and_white_out():
    rows = [row(5, (cs.VR1F, 20, 14)), row(6, (cs.VR1F, 4, 2), (cs.VR1F, 4, 2, "battle")),
            row(7, (cs.VR1F, 4, 2, "battle"), (cs.VR1F, 4, 2), (cs.VR2F, 1, 9)), row(8, (cs.ROUTE23, 5, 29), wiped=True),
            row(50, (cs.VR2F, 1, 9))]
    s = cs.score(rows, [rec(5), rec(6), rec(7, "battle", skipped=True), rec(8), rec(50)], "vr1f_open", 5, window=10)
    assert s["first_productive"] == {"act": 3, "kind": "next_floor"} and s["productive"] and s["quick_return"]
    assert (s["battles"], s["battle_turns"], s["skipped"], s["white_outs"], s["turns"], s["next_floor"]) == (1, 1, 1, 1, 4, 1)


# --------------------------------------------------------------------------------------
# The driver
# --------------------------------------------------------------------------------------


@pytest.fixture
def bench(source, tmp_path, monkeypatch):
    """Two points on the fake trial, two arms of one model and one that differs in a key."""
    starts = cf.starts(source, T, cf.lead_for(config(tmp_path)))
    point = {"set": "vr2f", "trial": str(source), "turn": T, "admitted": True,
             "start": {"checkpoint": str(starts[0].checkpoint.relative_to(source)), "turn": starts[0].turn, "how": starts[0].how}}
    points = tmp_path / "points.json"
    points.write_text(json.dumps({"points": [{**point, "id": "a"}, {**point, "id": "b"}, {**point, "id": "c", "admitted": False}]}))
    for name, more in (("a", ""), ("b", ""), ("c", "[prompt]\nreflection_interval = 11\n")):
        (tmp_path / f"{name}.toml").write_text('[model]\nname = "canned"\nbase_url = "http://127.0.0.1:9/v1"\n' + more)
    monkeypatch.setenv("POKEMON_ROM", str(tmp_path / "no.gba"))

    def plan(*arms, **kw):
        return cb.make_plan(**{"name": "t", "arms": [(a, tmp_path / f"{a}.toml") for a in arms], "points_file": points,
                               "points": cb.load_points(points), "samples": 2, "window": 4, "seed": 1, "aa": False,
                               "expect_diff": None, "shown": "Position", "rom": str(tmp_path / "no.gba"), **kw})
    return plan


def test_the_plan_refuses_what_was_not_said(bench):
    assert bench("a", "b", aa=True)["diff"] == {"b": []}
    with pytest.raises(cb.BenchError, match="prompt.reflection_interval"):
        bench("a", "c", aa=True)
    with pytest.raises(cb.BenchError, match="1 keys, not 2"):
        bench("a", "c", expect_diff=2)
    with pytest.raises(cb.BenchError, match="--expect-diff"):
        bench("a", "c")
    plan = bench("a", "c", expect_diff=1)
    assert plan["diff"] == {"c": ["prompt.reflection_interval"]} and list(plan["points"]) == ["a", "b"]
    assert len(plan["jobs"]) == 8 and "8 continuations, 32 play calls" in cb.describe(plan)
    assert plan["jobs"] == bench("a", "c", expect_diff=1)["jobs"]


def test_an_a_a_run_goes_on_after_a_stop_and_reports(bench, tmp_path, monkeypatch):
    plan = bench("a", "b", aa=True)
    live, root, said = Player(), tmp_path / "cont", []
    monkeypatch.setattr(cs, "read_rows", lambda trial: [row(t, (cs.VR2F, 1, 9)) for t in range(T, T + 4)])

    def play(plan, job, root, stop):
        return cb.play_job(plan, job, root, live=live, factory=lambda c: Walk(30), stop=stop, rom=str(tmp_path / "no.gba"))

    common = dict(play=play, health=lambda c: {"ok": True}, say=said.append)
    assert cb.run(root, plan, max_jobs=3, **common) == 0
    assert len(cb.bp.read_ledger(root)) == 3
    assert "to play: 5 continuations" in cb.describe(plan, cb.bp.read_ledger(root))
    assert cb.run(root, plan, **common) == 0
    rows = cb.bp.read_ledger(root)
    assert [r["job"] for r in rows] == [j["id"] for j in plan["jobs"]] and {r["outcome"] for r in rows} == {"finished"}
    assert all(r["live_calls"] >= 4 and r["score"]["shown_turns"] == 4 for r in rows), rows
    assert len(set(live.seeds)) == len(live.seeds)      # another draw for every arm, point and sample
    text = cb.format_report(plan, cb.analyse(plan, rows))
    assert "A/A" in text and "| a | 4 | 0/4" in text and "b minus a, paired" in text


def test_two_failures_stop_the_driver(bench, tmp_path):
    plan = bench("a", "b", aa=True)
    common = dict(play=lambda *a, **k: {"outcome": "failed", "end_reason": "diverged"}, health=lambda c: {"ok": True},
                  say=lambda line: None)
    assert cb.run(tmp_path / "cont", plan, **common) == 3
    assert len(cb.bp.read_ledger(tmp_path / "cont")) == 2
    assert cb.run(tmp_path / "cont", plan, ack_audit="read", max_jobs=1, **common) == 0


def test_paired_statistics_count_starts_and_pairs(bench):
    plan = bench("a", "c", expect_diff=1)
    ledger = []
    for j in plan["jobs"]:
        good = j["arm"] == "c" and j["test"] == "a"
        s = cs.score([row(T, (cs.VR2F, 1, 9), after=(B1,) if good else ())], [rec(T)], "vr2f", T, 4)
        ledger.append({"kind": "attempt", "stage": cb.STAGE, "job": j["id"], "outcome": "finished", "end_reason": "budget",
                       "score": s})
    got = cb.analyse(plan, ledger)["sets"]["vr2f"]
    p = got["paired"]["c"]["productive"]
    assert (p["pairs"]["plus"], p["pairs"]["same"], p["starts"]["plus"], p["starts"]["same"]) == (2, 2, 1, 1)
    assert got["arms"]["c"]["productive"]["k"] == 2 and got["arms"]["a"]["productive"]["k"] == 0 and p["mean"] == 0.5
