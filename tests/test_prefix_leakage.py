"""WP5.7: the recaps and the ledger of a bench start are rebuilt from a prefix of the log only.

``recap.recap_prefix`` and ``tools/learned_from_log.learned_prefix`` read the records of turns before a cut, on
the branch of the chain the trial descends from; changing, shuffling or dropping every later record (and the
records of the earlier run past the turn it was resumed at) leaves their output byte-identical, while changing
an earlier record does not. A fake game and handmade records only: no ROM, no server.
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

from harness.core.recap import RECAP_SUFFIX, allowed_views, prefix_dicts, recap_prefix, strip_bench_labels, strip_labels
from harness.core.runner import resume_run, run_scenario
from harness.core.saves import resolve_source
from harness.gen3.milestones import MILESTONES
from tests.test_resume import Factory
from tests.test_wp834 import Model, PointsGame, chain_config, corridor_points

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import learned_from_log  # noqa: E402


def _rewrite(path: Path, change) -> None:
    """Rewrite ``turns.jsonl`` at ``path`` record by record with ``change(record) -> record | None`` (None drops it)."""
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            r = change(json.loads(line))
        except ValueError:          # a damaged line a test wrote: dropped
            continue
        if r is not None:
            out.append(json.dumps(r))
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def _scramble(r: dict) -> dict:
    r = json.loads(json.dumps(r))
    r["feedback"] = "".join(reversed(r.get("feedback") or "")) + " Something else entirely."
    r["stop_event"] = "blocked"
    r["facts"] = {**(r.get("facts") or {}), "x": 999, "y": -3, "location": "Elsewhere", "mode": "battle"}
    extra = r.setdefault("extra", {})
    extra["location"] = "Nowhere at all"
    extra["seen_text"] = ["A text that was never on screen.", "Foe STARMIE\nfainted!"]
    r["milestones_new"] = ["boulder_badge", "entered:MAP_CERULEAN_CITY"]
    return r


def _corridor_chain(tmp_path):
    """Run A: turns 1..8 (checkpoints every 2); run B resumed from A's turn 4: turns 5..12."""
    source = run_scenario(chain_config(tmp_path), Factory(cls=PointsGame, length=30), Model(), budget_turns=8,
                          check_model=False)
    config = chain_config(tmp_path)
    cp = source.run_dir / "trial_1" / "checkpoints" / "turn_000004.state"
    assert cp.is_file()
    resumed = resume_run(config, Factory(cls=PointsGame, length=30), Model(), resolve_source(cp, config.run.saves_dir),
                         budget_turns=8, check_model=False)
    return config, source.run_dir / "trial_1", resumed.run_dir / "trial_1"


def test_the_recap_prefix_reads_nothing_at_or_after_the_cut(tmp_path):
    config, trial_a, trial_b = _corridor_chain(tmp_path)
    kw = dict(interval=config.prompt.recap_turns, budget_tokens=config.prompt.recap_tokens,
              points_fn=corridor_points, allow=allowed_views(config.help))

    def out(cut=9):
        state, notes = recap_prefix(trial_b, cut, **kw)
        return json.dumps(state, sort_keys=True)

    base = out()
    state = json.loads(base)
    assert [b["turn"] for b in state["open"]] and max(b["turn"] for b in state["open"]) == 8
    assert all(r["last_turn"] <= 8 for r in state["recaps"]) and state["points_state"] == {"seen": 8}
    assert [r["turn"] for r in prefix_dicts(trial_b, 9)[0]] == list(range(1, 9))   # A's 1..4, then B's 5..8
    # as the live run saved it beside its own checkpoint of turn 8
    live = json.loads((trial_b / "checkpoints" / ("turn_000008.state" + RECAP_SUFFIX)).read_text())
    assert json.dumps(live, sort_keys=True) == base
    assert out(10) != base                                           # the cut is felt

    later = lambda r: _scramble(r) if r["turn"] >= 9 else r          # noqa: E731
    _rewrite(trial_b / "turns.jsonl", later)
    assert out() == base
    other_branch = lambda r: _scramble(r) if r["turn"] > 4 else r    # A's turns past the resume point  # noqa: E731
    _rewrite(trial_a / "turns.jsonl", other_branch)
    assert out() == base
    _rewrite(trial_b / "turns.jsonl", lambda r: r if r["turn"] < 9 else None)
    assert out() == base
    with (trial_b / "turns.jsonl").open("a") as fh:
        fh.write('{"turn": 9, "broken\n{not json at all\n')
    assert out() == base
    _rewrite(trial_b / "turns.jsonl", lambda r: _scramble(r) if r["turn"] == 7 else r)
    assert out() != base                                             # an earlier record is felt


SPECIES = types.SimpleNamespace(species_rom_names={1: "STARMIE", 2: "BLASTOISE"}, species_names={1: "Starmie", 2: "Blastoise"},
                                move_rom_names={1: "WATER GUN"}, move_names={1: "Water Gun"})


def _facts(foe: str | None = "Starmie", mode: str = "battle") -> dict:
    party = [{"state": "ok", "species": "Blastoise", "nickname": "BLASTOISE", "hp": 100, "max_hp": 120,
              "moves": [{"name": "Water Gun"}]}]
    battle = {"is_trainer": True, "battlers": [{"side": "player", "nickname": "BLASTOISE", "species": "Blastoise"},
                                               {"side": "opponent", "species": foe}]} if foe else None
    return {"mode": mode, "location": "Cerulean City - Gym", "party": party, "battle": battle,
            "snapshot": {"bag": {}, "last_battle_outcome": "none"}, "money": 100}


def _record(turn: int, boxes: list[str], **over) -> dict:
    r = {"turn": turn, "facts": _facts(), "feedback": "chose WATER GUN and the turn played out", "skipped": False,
         "actions": [{"button": "A", "count": 1}], "extra": {"seen_text": boxes}}
    r.update(over)
    return r


def _ledger_chain(tmp_path) -> Path:
    """Run A: turns 1..9; run B, resumed from A's turn 6: turns 7..12 (a skipped turn and a manual burst in it)."""
    hit = ["BLASTOISE used\nWATER GUN!", "It's super effective!"]
    a = tmp_path / "runA" / "trial_1"
    b = tmp_path / "runB" / "trial_1"
    for d in (a, b):
        d.mkdir(parents=True)
    (a / "turns.jsonl").write_text("".join(json.dumps(_record(t, hit)) + "\n" for t in range(1, 10)))
    rows = [_record(7, hit), _record(8, [], skipped=True),
            _record(9, hit, intervention={"kind": "manual"}, extra={"seen_text": hit, "manual": [{}, {}]}),
            _record(10, hit), _record(11, hit + ["Foe STARMIE\nfainted!"]), _record(12, hit)]
    (b / "turns.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (b / "trial.json").write_text(json.dumps({"resumed_from": {"run": "runA", "trial": "trial_1", "turn": 6}}))
    return b


def test_the_ledger_prefix_reads_nothing_at_or_after_the_cut(tmp_path):
    trial_b = _ledger_chain(tmp_path)
    final = _facts()

    def out(cut=11, end_act=40):
        learned, _notes = learned_from_log.learned_prefix(trial_b, cut, final, end_act, SPECIES)
        return json.dumps(learned.to_json(), sort_keys=True)

    base = out()
    mine = json.loads(base)
    assert "Water Gun" in base and "fainted" not in base.lower()
    assert out(12) != base                     # turn 11's knock-out is felt once it is before the cut
    _rewrite(trial_b / "turns.jsonl", lambda r: _scramble(r) if r["turn"] >= 11 else r)
    assert out() == base
    _rewrite(trial_b.parent.parent / "runA" / "trial_1" / "turns.jsonl", lambda r: _scramble(r) if r["turn"] > 6 else r)
    assert out() == base
    _rewrite(trial_b / "turns.jsonl", lambda r: r if r["turn"] < 11 else None)
    assert out() == base
    _rewrite(trial_b / "turns.jsonl", lambda r: _scramble(r) if r["turn"] == 10 else r)
    assert out() != base
    assert mine                                 # the ledger holds something


def test_the_act_clock_counts_skipped_turns_and_manual_bursts():
    recs = [_record(1, []), _record(2, [], skipped=True), _record(3, [], intervention={"kind": "manual"},
                                                                  extra={"seen_text": [], "manual": [{}, {}, {}]})]
    seen = []

    class Probe:
        def see(self, reading, act):
            seen.append(act)

        def begin_act(self):
            pass

        def end_act(self, boxes, feedback, act):
            seen.append(("end", act))

    learned_from_log.replay_prefix(recs, Probe(), 10, _facts())
    assert seen == [6, 7, ("end", 7), 7, 7, 10, ("end", 10)]


def test_bench_labels_are_taken_out_of_carried_recaps():
    story = set(MILESTONES).__contains__
    text = ("Turns 4851-4860: Pewter City (3 turns). Milestones reached: entered:MAP_MT_MOON_1F. "
            "Back and forth between: Pewter City and Route 3 x3.")
    assert strip_labels(text, story) == "Turns 4851-4860: Pewter City (3 turns). Back and forth between: Pewter City and Route 3 x3."
    mixed = "Turns 1-5: all in Pallet Town. Milestones reached: left_house; entered:MAP_ROUTE1."
    assert strip_labels(mixed, story) == "Turns 1-5: all in Pallet Town. Milestones reached: left_house."
    state = {"recaps": [{"harness": text, "screened": text}], "open": [{"turn": 9, "milestones": ["entered:MAP_X", "boulder_badge"]}]}
    out, gone = strip_bench_labels(state, story)
    assert "entered:" not in json.dumps(out) and out["open"][0]["milestones"] == ["boulder_badge"] and gone == 3
    assert "entered:" in json.dumps(state)      # the input is left as it was
