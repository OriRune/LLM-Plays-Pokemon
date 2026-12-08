"""WP8.52: the P1 tooling (``tools/probe_matchups.py``) without a model: the arms' prompts, the sound-execution
rule, the one-sided sign test and the power simulation; and, on the real logs when they are here, the design's
example line at Misty, T5490, rebuilt from the log before that turn."""
from __future__ import annotations

import dataclasses
import glob
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import probe_matchups as pmu  # noqa: E402
import transcript_from_log as tl  # noqa: E402

from tests.test_matchup_record import ANCHOR, FACTS, LINE  # noqa: E402


def test_arm_b_is_arm_a_with_the_line_after_the_battle_rows(tmp_path):
    from tests.test_prompt import build, make_config, observation
    prompt = build(make_config(), tmp_path, observation=dataclasses.replace(observation(), facts_text=FACTS))
    heads = pmu.arm_heads({"prompt": prompt.text, "extra": {}}, {"line": LINE})
    assert heads["A"] in prompt.text
    assert heads["B"] == heads["A"].replace(ANCHOR + "\n", ANCHOR + "\n" + LINE + "\n", 1)
    record = ["Your last catch: in the Oddish battle 9 turns ago."]
    with_record = dataclasses.replace(observation(), facts_text=FACTS.replace(ANCHOR, ANCHOR + "\n" + record[0]))
    prompt = build(make_config(), tmp_path, observation=with_record)
    heads = pmu.arm_heads({"prompt": prompt.text, "extra": {"battle_record": {"lines": record, "shown": True}}},
                          {"line": LINE})
    assert f"{record[0]}\n{LINE}\nParty:" in heads["B"]
    with pytest.raises(ValueError):
        pmu.arm_heads({"prompt": "not a logged prompt", "extra": {}}, {"line": LINE})


def test_sound_execution():
    counts = {"WATER GUN": {"uses": 4, "weak": {"n": 4}}, "BUBBLE": {"uses": 2, "super": {"n": 2}}}
    assert pmu.sound("S", "BUBBLE", counts, ["TACKLE", "WATER GUN", "BUBBLE"])
    assert not pmu.sound("S", "TACKLE", counts, ["TACKLE", "WATER GUN", "BUBBLE"])
    assert pmu.sound("W", "TACKLE", counts, ["TACKLE", "WATER GUN"])
    assert not pmu.sound("W", "WATER GUN", counts, ["TACKLE", "WATER GUN"])
    assert not pmu.sound("W", "WITHDRAW", counts, ["TACKLE", "WATER GUN"])      # not a damaging move
    assert not pmu.sound("W", None, counts, ["TACKLE"])                         # nothing executed is never sound


def test_the_sign_test_and_the_simulation():
    assert pmu.one_sided_sign(0, 0) == 1.0
    assert pmu.one_sided_sign(5, 0) == pytest.approx(1 / 32)
    assert pmu.simulate(0.5, 60, sims=200) == pmu.simulate(0.5, 60, sims=200)     # seeded
    assert pmu.simulate(0.5, 60, effect=0.0, sims=200) < 0.2 < pmu.simulate(0.5, 60, effect=0.3, sims=200)


def test_run_needs_a_config(tmp_path, capsys):
    assert pmu.main(["run", "--out", str(tmp_path)]) == 2


def test_the_chains_leave_out_the_pinned_evening():
    names = {p.parent.name[:15] for p in pmu.chains("runs/2026*")}
    assert all(n < pmu.BEFORE for n in names)


COUNTS = {"WATER GUN": {"uses": 4, "weak": {"n": 4}}, "BUBBLE": {"uses": 2, "super": {"n": 2}}}
STARTS = {"w1": {"stratum": "W", "counts": COUNTS, "damaging": ["TACKLE", "WATER GUN"]},
          "w2": {"stratum": "W", "counts": COUNTS, "damaging": ["TACKLE", "WATER GUN"]},
          "s1": {"stratum": "S", "counts": COUNTS, "damaging": ["TACKLE", "BUBBLE"]}}


def item(start, arm, k, outcome, move=None):
    return {"start": start, "arm": arm, "k": k, "outcome": outcome, "move": move, "calls": [{"cost_usd": 0.0003}]}


def test_the_score_follows_the_preregistration():
    items = []
    for k in range(3):
        items += [item("w1", "A", k, "move", "WATER GUN"), item("w1", "B", k, "move", "TACKLE"),      # +100
                  item("w2", "A", k, "move", "TACKLE"), item("w2", "B", k, "deferred"),               # -100
                  item("s1", "A", k, "move", "TACKLE"), item("s1", "B", k, "move", "BUBBLE")]          # +100
    sc = pmu.score(items, STARTS)
    assert sc["pooled"] == {"battles": 3, "mean_points": 33.3, "plus": 2, "minus": 1, "ties": 0,
                            "p_one_sided": 0.5}
    assert sc["S"]["mean_points"] == 100.0 and sc["W"]["mean_points"] == 0.0
    assert sc["outcomes"]["B"] == {"move": 6, "forced": 0, "non_attack": 0, "deferred": 3, "invalid": 0}
    assert sc["guardrails"]["S_ok"] and not sc["guardrails"]["deferred_invalid_ok"]    # +33 points of deferred
    assert not sc["bar_met"] and not sc["passed"]
    # a battle with an arm unfinished is left out; an errored sample is not counted
    sc = pmu.score(items[:-1] + [{**item("s1", "B", 2, "invalid"), "error": "boom"}], STARTS)
    assert sc["pooled"]["battles"] == 3 and sc["outcomes"]["B"]["invalid"] == 0


def test_follow_up_reads_the_changed_sections_again():
    head = "## Goals\nx\n\n## Facts\nold facts\n\n## Dialog\nold dialog"
    assert pmu._replace_section(head, "Dialog", "new") == "## Goals\nx\n\n## Facts\nold facts\n\n## Dialog\nnew"
    assert pmu._replace_section(head, "Text shown during your last action", "boxes", before="Dialog") == \
        "## Goals\nx\n\n## Facts\nold facts\n\n## Text shown during your last action\nboxes\n\n## Dialog\nold dialog"
    assert pmu._replace_section(head, "Facts", None) == "## Goals\nx\n\n## Dialog\nold dialog"
    assert pmu._replace_section(head, "Goals", "y").startswith("## Goals\ny\n\n## Facts")


MISTY_RUN = "20261206-070609_Qwen4-35B-A3B-UD-Q4_K_M_resume_full"


def _misty_book(rom_path):
    trial = glob.glob(str(ROOT / "runs" / "20261206-070609_*" / "trial_1"))
    if not trial:
        pytest.skip("the run's log is not here (runs/ is not committed)")
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.profiles import profile_for
    from harness.gen3.transcript import MoveTable, legal_moves
    bridge = MgbaBridge(rom_path)
    moves = MoveTable.from_rom(bridge, profile_for(bridge))
    book, _ = tl.transcript_prefix(Path(trial[0]), 5490, moves)
    rec = next(json.loads(line) for line in open(Path(trial[0]) / "turns.jsonl", encoding="utf-8")
               if json.loads(line)["turn"] == 5490)
    book.see(rec["facts"], 5490)
    legal = legal_moves(rec["facts"], None, moves)
    return book.matchup(rec["facts"], legal, 5490), legal, [m for m in legal if (moves.power(m) or 0) > 0]


@pytest.mark.rom
def test_the_design_example_at_misty(rom_path):
    m, _, _ = _misty_book(rom_path)
    assert m["line"] == ("What the game said earlier after your Wartortle's moves hit Starmie, in menu order: TACKLE: "
                         'no use seen. WATER GUN: 4 uses; "It\'s not very effective…" after 4. BUBBLE: no use seen. '
                         "WITHDRAW: 1 use; no effect message.")


class FakeClient:
    """Answers as a model would, by arm: with the line, TACKLE; without it, FIGHT alone first (the act ends on the
    move list: a second call), then WATER GUN. Never a server."""

    def __init__(self, line):
        self.line = line
        self.calls = []

    def complete(self, messages, *, seed, schema=None, max_tokens=None, thinking=None):
        from harness.core.model_client import ModelResponse
        text = " ".join(c["text"] for c in messages[1]["content"] if c.get("type") == "text")
        self.calls.append({"seed": seed, "text": text, "messages": messages})
        dialog = text.split("## Dialog\n", 1)[-1].split("\n\n## ", 1)[0]
        if self.line in text:
            actions = [{"choose": "FIGHT"}, {"choose": "TACKLE"}]
        elif "BUBBLE" in dialog:        # the move list lists every move; the action menu names only the cursor's
            actions = [{"choose": "WATER GUN"}]
        else:
            actions = [{"choose": "FIGHT"}]
        reply = json.dumps({"reasoning": "scripted", "actions": actions})
        return ModelResponse(text=reply, thinking="", thinking_source="none", truncated=False, finish_reason="stop",
                             prompt_tokens=100, completion_tokens=20, cached_tokens=None, server_timings=None,
                             latency_s=0.1, attempts=1, raw="{}")


@pytest.mark.rom
def test_a_run_with_a_fake_client_resume_and_report(rom_path, tmp_path, monkeypatch):
    m, legal, damaging = _misty_book(rom_path)
    monkeypatch.setenv("POKEMON_ROM", str(rom_path))
    point = {"run": MISTY_RUN, "turn": 5490, "id": "misty_t5490", "stratum": "W", "line": m["line"],
             "counts": m["counts"], "legal": legal, "damaging": damaging, "foe": m["foe"], "active": m["active"],
             "chain": MISTY_RUN, "battle": 1}
    manifest = {"funnel": {}, "sampled": [point], "power": None, "baseline_sound": None}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    data = pmu.make_starts(tmp_path, str(rom_path), log=lambda s: None)
    assert [s["id"] for s in data["starts"]] == ["misty_t5490"], data["dropped"]
    client = FakeClient(m["line"])
    cfg = str(ROOT / "configs" / "bench_or_qwen4_later_base.toml")
    assert pmu.main(["run", "--config", cfg, "--samples", "2", "--out", str(tmp_path)], client=client) == 0
    results = json.loads((tmp_path / "results.json").read_text())
    by = {(i["arm"], i["k"]): i for i in results["items"]}
    assert len(by) == 4
    for k in range(2):
        a, b = by[("A", k)], by[("B", k)]
        assert (b["outcome"], b["move"], len(b["calls"])) == ("move", "TACKLE", 1)
        assert (a["outcome"], a["move"], len(a["calls"])) == ("move", "WATER GUN", 2)    # FIGHT, then the move
        assert a["calls"][0]["exec"]["detail_after"] == "battle_move_menu"
        assert a["seed"] == b["seed"]                                                   # the same seeds per arm
    assert m["line"] not in "".join(c["prompt_user"] for c in by[("A", 0)]["calls"])
    text = (tmp_path / "results_report.txt").read_text()
    assert "S and W pooled: 1 battles, mean B - A +100.0 points" in text
    # --resume with nothing left sends nothing more
    n = len(client.calls)
    assert pmu.main(["run", "--config", cfg, "--resume", "--out", str(tmp_path)], client=client) == 0
    assert len(client.calls) == n
    assert pmu.main(["run", "--config", cfg, "--out", str(tmp_path)], client=client) == 2   # exists: needs --resume
