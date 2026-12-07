"""Tests for harness.core.runlog."""
import json
import subprocess
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image

from harness.core.config import Config, HelpConfig, ModelConfig, RunConfig, load_config
from harness.core.interfaces import Button, Press
from harness.core.runlog import (
    END_REASONS,
    TRIAL_KEYS,
    TURN_KEYS,
    Attempt,
    Intervention,
    RunLog,
    TurnRecord,
    read_trial,
    read_turns,
    sanitize_component,
)

NOW = datetime(2026, 11, 23, 14, 3, 9)


def make_config(tmp_path: Path, model: str = "qwen3.8-flash-next", preset: str = "baseline", scenario: str = "S1") -> Config:
    return Config(
        model=ModelConfig(name=model),
        help=HelpConfig(preset=preset),
        run=RunConfig(scenario=scenario, runs_dir=tmp_path / "runs", rom_path=Path("Pokemon Fire Red.gba")),
    )


def full_record(turn: int = 7) -> TurnRecord:
    """A record with every field populated, including a retry and an intervention."""
    return TurnRecord(
        turn=turn,
        time="2026-11-23T14:03:09.123+00:00",
        frame=123456,
        mode="overworld",
        facts={"map": "Pallet Town", "pos": [6, 4], "badges": 0, "party": [{"species": "Squirtle", "hp": [20, 20]}], "flag": None},
        prompt="PROMPT\nline two   é",
        reply_raw='{"reasoning": "go", "actions": [{"button": "UP", "count": 3}, {"button": "A"}]}',
        thinking="hmm, up first",
        truncated=False,
        invalid_reason=None,
        attempts=[
            Attempt(
                raw='{"reasoning": "x", "actions": [',
                invalid_reason="truncated",
                thinking="long thought",
                truncated=True,
                latency_s=12.5,
                prompt_tokens=700,
                completion_tokens=300,
            )
        ],
        actions=(Press(Button.UP, 3), Press(Button.A)),
        presses_requested=4,
        executed=(Button.UP, Button.UP, Button.UP, Button.A),
        stop_event="dialog_changed",
        feedback="Moved 3 of 3 steps up. Pressed A: a dialog opened.",
        latency_s=20.25,
        prompt_tokens=1400,
        completion_tokens=450,
        stuck_level=1,
        nudge="You have been in this exact situation 3 times recently. Try something different.",
        intervention=Intervention("hint", "Talk to the man by the door."),
        note="Mom is downstairs.",
        milestones_new=["left_house"],
        skipped=False,
        extra={"model": {"finish_reason": "stop"}, "seen_text": ["RATTATA used TAIL WHIP!"]},
    )


# ---- names -----------------------------------------------------------------


def test_sanitize_component():
    assert sanitize_component("qwen3.8-flash-next") == "qwen3.8-flash-next"
    assert sanitize_component("org/Model Name:9B-q4_K_M") == "org-Model-Name-9B-q4_K_M"
    assert "/" not in sanitize_component("../../etc/passwd")
    assert ".." not in sanitize_component("a..b")
    assert not sanitize_component("..hidden").startswith(".")
    assert sanitize_component("///") == "unknown"
    assert sanitize_component("") == "unknown"
    assert len(sanitize_component("x" * 500)) <= 60


def test_run_folder_naming_and_config(tmp_path):
    cfg = make_config(tmp_path, model="hf.co/Qwen/Qwen3-VL-8B:Q4_K_M", preset="pixels_only", scenario="S2")
    run = RunLog(cfg, provenance={"mgba": "0.10.5", "rom_sha1": "41cb23d8"}, now=NOW)
    assert run.path.parent == tmp_path / "runs"
    assert run.name == "20261123-140309_hf.co-Qwen-Qwen3-VL-8B-Q4_K_M_S2_pixels_only"
    assert run.path.is_dir() and not run.disambiguated
    text = run.config_path.read_text()
    assert "# mgba: 0.10.5" in text and "# rom_sha1: 41cb23d8" in text
    assert "preset = \"pixels_only\"" in text
    # the written config loads back
    assert load_config(run.config_path).model.name == cfg.model.name
    # no ROM copy
    assert [p.name for p in run.path.iterdir()] == ["config.toml"]


def test_existing_run_folder_is_never_reused(tmp_path):
    cfg = make_config(tmp_path)
    first = RunLog(cfg, now=NOW)
    marker = first.path / "marker.txt"
    marker.write_text("keep")
    first.config_path.write_text("original")
    second = RunLog(cfg, now=NOW)
    third = RunLog(cfg, now=NOW)
    assert second.path != first.path and third.path != second.path
    assert second.disambiguated and third.disambiguated
    assert second.name == first.name + "-2" and third.name == first.name + "-3"
    assert second.requested_name == first.name
    assert marker.read_text() == "keep" and first.config_path.read_text() == "original"


def test_trial_folder_refuses_existing(tmp_path):
    run = RunLog(make_config(tmp_path), now=NOW)
    run.trial(1, seed=1, idle_frames=0)
    with pytest.raises(FileExistsError):
        run.trial(1, seed=1, idle_frames=0)


def test_trial_layout(tmp_path):
    run = RunLog(make_config(tmp_path), now=NOW)
    t = run.trial(2, seed=42, idle_frames=311)
    assert t.path == run.path / "trial_2"
    assert t.frames_dir.is_dir() and t.checkpoints_dir.is_dir()
    assert t.checkpoint_path(turn=100) == t.path / "checkpoints" / "turn_000100.state"
    assert t.checkpoint_path(milestone="left_house") == t.path / "checkpoints" / "milestone_left_house.state"
    assert "/" not in t.checkpoint_path(milestone="a/b").name
    with pytest.raises(ValueError):
        t.checkpoint_path()
    with pytest.raises(ValueError):
        t.checkpoint_path(turn=1, milestone="x")
    assert t.notes_path == t.path / "notes.md"
    assert not t.notes_path.exists()  # the memory module writes it


# ---- turn records ----------------------------------------------------------


def test_turn_record_round_trip_every_field():
    rec = full_record()
    obj = rec.to_json()
    assert tuple(obj) == TURN_KEYS
    # plain data only: survives strict JSON without default=
    text = json.dumps(obj, allow_nan=False)
    back = TurnRecord.from_json(json.loads(text))
    assert back == rec
    assert obj["actions"] == [{"button": "UP", "count": 3}, {"button": "A", "count": 1}]
    assert obj["executed"] == ["UP", "UP", "UP", "A"]
    assert obj["attempts"][0]["invalid_reason"] == "truncated"
    assert obj["intervention"] == {"kind": "hint", "detail": "Talk to the man by the door."}
    # every field has a non-default value in the fixture
    assert all(obj[k] not in (None, "", [], {}, 0, False) for k in TURN_KEYS if k not in ("invalid_reason", "skipped", "truncated")), obj


def test_turn_record_defaults_round_trip():
    rec = TurnRecord(turn=1, time="t", frame=0, mode="other", prompt="p", reply_raw="")
    assert TurnRecord.from_json(rec.to_json()) == rec


def test_skipped_record_round_trip():
    rec = replace(
        full_record(),
        skipped=True,
        invalid_reason="too_many_presses",
        actions=(),
        executed=(),
        presses_requested=0,
        stop_event=None,
        intervention=None,
    )
    assert TurnRecord.from_json(rec.to_json()) == rec


def test_every_action_kind_round_trips_requested_and_executed():
    """WP8.42: a requested ``{"type": "RED"}`` (the naming switch) was read as a button and count and raised, so the
    console counted the line as bad and dropped the turn. Every kind the reply can carry reads back."""
    from harness.core.interfaces import Choose, Explore, GoTo, TypeName, WalkTo
    items = (WalkTo(3, 4), GoTo("Viridian City"), Choose("FIGHT"), Explore(), TypeName("RED"), TypeName(""),
             Press(Button.A, 2))
    rec = replace(full_record(), actions=items, executed=items[:-1] + (Button.A, Button.A))
    obj = json.loads(json.dumps(rec.to_json(), allow_nan=False))
    assert obj["actions"][4] == {"type": "RED"}
    assert TurnRecord.from_json(obj) == rec
    with pytest.raises(ValueError, match="actions"):
        TurnRecord.from_json({**obj, "actions": [{"type": "RED", "count": 1}]})
    with pytest.raises(ValueError, match="actions"):
        TurnRecord.from_json({**obj, "actions": [{"button": "A", "count": True}]})
    with pytest.raises(ValueError, match="actions"):
        TurnRecord.from_json({**obj, "actions": ["A"]})            # a requested action is never a bare button


def test_from_json_is_strict():
    obj = full_record().to_json()
    bad = dict(obj)
    del bad["prompt"]
    with pytest.raises(ValueError, match="prompt"):
        TurnRecord.from_json(bad)
    with pytest.raises(ValueError, match="unknown keys"):
        TurnRecord.from_json({**obj, "surprise": 1})
    with pytest.raises(ValueError, match="turn"):
        TurnRecord.from_json({**obj, "turn": True})
    with pytest.raises(ValueError, match="version"):
        TurnRecord.from_json({**obj, "v": 99})


def test_unserialisable_facts_fail_before_writing(tmp_path):
    t = RunLog(make_config(tmp_path), now=NOW).trial(1, 1, 0)
    rec = replace(full_record(), facts={"bad": object()})
    with pytest.raises(TypeError):
        t.log_turn(rec)
    assert not t.turns_path.exists()


def test_intervention_validates_and_scrubs(monkeypatch, tmp_path):
    with pytest.raises(ValueError):
        Intervention("shout", "x")
    home = tmp_path / "home" / "me"
    monkeypatch.setenv("HOME", str(home))
    assert Intervention("checkpoint_load", home / "runs" / "x" / "turn_000100.state").detail == "turn_000100.state"
    assert Intervention("hint", f"see {home}/notes").detail == "see ~/notes"


# ---- append and flush ------------------------------------------------------


def test_each_turn_is_visible_immediately_to_another_process(tmp_path):
    t = RunLog(make_config(tmp_path), now=NOW).trial(1, 1, 0)
    reader = (
        "import sys; from harness.core.runlog import read_turns; "
        "r = read_turns(sys.argv[1]); print(len(r.records), r.torn_tail is None)"
    )
    for i in range(1, 4):
        t.log_turn(replace(full_record(i), intervention=None))  # the log object stays open: no close, no flush call
        out = subprocess.run(
            [sys.executable, "-c", reader, str(t.turns_path)],
            capture_output=True, text=True, check=True, cwd=Path(__file__).resolve().parent.parent,
        ).stdout.split()
        assert out == [str(i), "True"]
    lines = t.turns_path.read_bytes().split(b"\n")
    assert lines[-1] == b"" and len(lines) == 4
    assert all(json.loads(line)["turn"] == i for i, line in enumerate(lines[:-1], 1))


def test_turn_numbers_must_increase_and_nothing_is_overwritten(tmp_path):
    t = RunLog(make_config(tmp_path), now=NOW).trial(1, 1, 0)
    frame = Image.new("RGB", (240, 160), (1, 2, 3))
    t.log_turn(full_record(5), frame)
    before = t.frame_path(5).read_bytes()
    with pytest.raises(ValueError):
        t.log_turn(full_record(5), Image.new("RGB", (240, 160), (9, 9, 9)))
    assert t.frame_path(5).read_bytes() == before
    assert len(read_turns(t.turns_path).records) == 1


# ---- torn lines ------------------------------------------------------------


def test_torn_last_line(tmp_path):
    t = RunLog(make_config(tmp_path), now=NOW).trial(1, 1, 0)
    for i in (1, 2, 3):
        t.log_turn(replace(full_record(i), intervention=None))
    full = t.turns_path.read_bytes()
    t.turns_path.write_bytes(full + (json.dumps(full_record(4).to_json()).encode()[:200]))  # cut mid-record
    r = read_turns(t.turns_path)
    assert [x.turn for x in r.records] == [1, 2, 3]
    assert r.torn_tail is not None and r.torn_tail.startswith('{"v": 1')
    assert not r.bad_lines and not r.clean


def test_torn_tail_cut_inside_multibyte_char(tmp_path):
    p = tmp_path / "turns.jsonl"
    good = json.dumps(full_record(1).to_json(), ensure_ascii=False).encode()
    bad = json.dumps(full_record(2).to_json(), ensure_ascii=False).encode()
    cut = bad.index("é".encode()) + 1  # half of a two-byte character
    p.write_bytes(good + b"\n" + bad[:cut])
    r = read_turns(p)
    assert [x.turn for x in r.records] == [1] and r.torn_tail is not None


def test_complete_last_line_without_newline_is_kept(tmp_path):
    p = tmp_path / "turns.jsonl"
    p.write_bytes(json.dumps(full_record(1).to_json()).encode())
    r = read_turns(p)
    assert len(r.records) == 1 and r.clean


def test_bad_middle_line_is_reported_not_raised(tmp_path):
    p = tmp_path / "turns.jsonl"
    a, c = (json.dumps(full_record(i).to_json()).encode() for i in (1, 3))
    p.write_bytes(a + b"\n{not json}\n" + b'{"v": 1}\n' + c + b"\n")
    r = read_turns(p)
    assert [x.turn for x in r.records] == [1, 3]
    assert [n for n, _ in r.bad_lines] == [2, 3]
    assert r.torn_tail is None


def test_missing_turns_file_is_empty(tmp_path):
    r = read_turns(tmp_path / "nope.jsonl")
    assert r.records == [] and r.clean


def test_separator_characters_inside_text_do_not_split_lines(tmp_path):
    t = RunLog(make_config(tmp_path), now=NOW).trial(1, 1, 0)
    rec = replace(full_record(1), prompt="a b\x0bc\x0cd\x85e f", intervention=None)
    t.log_turn(rec)
    r = read_turns(t.turns_path)
    assert r.clean and r.records[0].prompt == rec.prompt


def test_lone_surrogate_does_not_crash_logging(tmp_path):
    t = RunLog(make_config(tmp_path), now=NOW).trial(1, 1, 0)
    rec = replace(full_record(1), reply_raw="bad \ud800 text", intervention=None)
    t.log_turn(rec)
    assert read_turns(t.turns_path).records[0].reply_raw == "bad \ud800 text"


# ---- frames ----------------------------------------------------------------


def _png_bytes(path: Path, colour) -> bytes:
    Image.new("RGB", (240, 160), colour).save(path)
    return path.read_bytes()


def test_frames_written_with_padded_names_and_identical_bytes(tmp_path):
    t = RunLog(make_config(tmp_path), now=NOW).trial(1, 1, 0)
    raw = _png_bytes(tmp_path / "src.png", (10, 20, 30))
    img = Image.new("RGB", (240, 160), (200, 100, 50))
    t.log_turn(replace(full_record(1), intervention=None), raw)
    t.log_turn(replace(full_record(412), intervention=None), img)
    assert sorted(p.name for p in t.frames_dir.iterdir()) == ["000001.png", "000412.png"]
    assert t.frame_path(1).read_bytes() == raw  # PNG bytes stored verbatim
    with Image.open(t.frame_path(412)) as got:
        assert got.size == (240, 160) and got.convert("RGB").tobytes() == img.tobytes()
    # no temp files left behind
    assert not [p for p in t.frames_dir.iterdir() if p.name.startswith(".")]


def test_frame_must_be_png(tmp_path):
    t = RunLog(make_config(tmp_path), now=NOW).trial(1, 1, 0)
    with pytest.raises(ValueError):
        t.write_frame(1, b"not a png")
    with pytest.raises(TypeError):
        t.write_frame(1, "frame.png")  # type: ignore[arg-type]


# ---- interventions and trial.json ------------------------------------------


def test_interventions_logged_once(tmp_path):
    t = RunLog(make_config(tmp_path), now=NOW).trial(1, 1, 0)
    t.log_intervention(3, "hint", "try the door")
    t.log_turn(replace(full_record(3), intervention=Intervention("hint", "try the door")))  # same one: not doubled
    t.log_turn(replace(full_record(4), intervention=Intervention("checkpoint_load", "turn_000100.state")))
    lines = [json.loads(x) for x in t.interventions_path.read_text().splitlines()]
    assert [(x["turn"], x["kind"], x["detail"]) for x in lines] == [
        (3, "hint", "try the door"),
        (4, "checkpoint_load", "turn_000100.state"),
    ]
    assert set(lines[0]) == {"turn", "time", "kind", "detail"}
    assert t.intervention_count == 2


def test_finalize_trial_json(tmp_path):
    t = RunLog(make_config(tmp_path), now=NOW).trial(3, seed=1234, idle_frames=77)
    t.log_turn(replace(full_record(1), intervention=None, milestones_new=[]))
    t.log_turn(replace(full_record(2), intervention=None, milestones_new=["left_house"]))
    t.log_turn(replace(full_record(3), intervention=None, milestones_new=["left_house", "starter"]))  # repeat ignored
    data = t.finalize("passed", ended_at="2026-11-23T15:00:00.000+00:00")
    on_disk = json.loads(t.trial_json_path.read_text())
    assert on_disk == data
    assert tuple(on_disk) == TRIAL_KEYS
    assert on_disk["trial"] == 3 and on_disk["seed"] == 1234 and on_disk["idle_frames"] == 77
    assert on_disk["turns_played"] == 3
    assert on_disk["passed"] is True and on_disk["end_reason"] == "passed" and on_disk["error"] is None
    assert on_disk["milestones"] == {"left_house": 2, "starter": 3}
    assert on_disk["assisted"] is False and on_disk["intervention_count"] == 0


def test_assisted_flag(tmp_path):
    t = RunLog(make_config(tmp_path), now=NOW).trial(1, 1, 0)
    t.log_intervention(5, "hint", "x")
    data = t.finalize("budget")
    assert data["assisted"] is True and data["intervention_count"] == 1 and data["passed"] is False


def test_finalize_rejects_unknown_reason_and_can_repeat(tmp_path):
    t = RunLog(make_config(tmp_path), now=NOW).trial(1, 1, 0)
    with pytest.raises(ValueError):
        t.finalize("won")
    assert not t.trial_json_path.exists()
    t.finalize("error", error="boom")
    t.finalize("stopped")
    assert json.loads(t.trial_json_path.read_text())["end_reason"] == "stopped"
    assert set(END_REASONS) == {"passed", "failed", "budget", "error", "stopped"}


def test_trial_json_write_is_atomic(tmp_path, monkeypatch):
    import harness.core.runlog as rl

    t = RunLog(make_config(tmp_path), now=NOW).trial(1, 1, 0)
    t.finalize("budget")
    original = t.trial_json_path.read_bytes()

    # crash while the replacement is being written: the old file must survive intact
    def boom(src, dst):
        raise OSError("simulated crash before rename")

    monkeypatch.setattr(rl.os, "replace", boom)
    with pytest.raises(OSError):
        t.finalize("passed")
    assert t.trial_json_path.read_bytes() == original
    assert json.loads(original)["end_reason"] == "budget"
    monkeypatch.undo()
    t.finalize("passed")  # the stale temp file does not get in the way
    assert json.loads(t.trial_json_path.read_text())["end_reason"] == "passed"
    assert not [p for p in t.path.iterdir() if p.name.endswith(".tmp")]


def test_no_home_paths_in_logs(tmp_path, monkeypatch):
    home = tmp_path / "home" / "me"
    monkeypatch.setenv("HOME", str(home))
    t = RunLog(make_config(tmp_path), now=NOW).trial(1, 1, 0)
    t.log_turn(replace(full_record(1), intervention=Intervention("checkpoint_load", home / "x" / "turn_000100.state")))
    t.finalize("error", error=f"FileNotFoundError: {home}/Pokemon Fire Red.gba")
    for name in ("turns.jsonl", "interventions.jsonl", "trial.json"):
        assert str(home) not in (t.path / name).read_text()
    assert "~/Pokemon Fire Red.gba" in t.trial_json_path.read_text()


# ---- read_trial ------------------------------------------------------------


def test_read_trial(tmp_path):
    t = RunLog(make_config(tmp_path), now=NOW).trial(1, 9, 5)
    recs = [replace(full_record(i), intervention=None) for i in (1, 2, 3)]
    for r in recs:
        t.log_turn(r)
    t.log_intervention(2, "hint", "go left")
    data = t.finalize("budget")
    got = read_trial(t.path)
    assert got.finished and got.trial == data and got.trial_error is None
    assert got.records == recs
    assert got.torn_tail is None and got.bad_lines == []
    assert [x["detail"] for x in got.interventions] == ["go left"]


def test_read_trial_after_crash(tmp_path):
    """No trial.json and a torn last line: the first turns are still readable."""
    t = RunLog(make_config(tmp_path), now=NOW).trial(1, 9, 5)
    for i in range(1, 6):
        t.log_turn(replace(full_record(i), intervention=None))
    with open(t.turns_path, "ab") as fh:
        fh.write(b'{"v": 1, "turn": 6, "ti')
    got = read_trial(t.path)
    assert not got.finished and got.trial is None
    assert [r.turn for r in got.records] == [1, 2, 3, 4, 5]
    assert got.torn_tail == '{"v": 1, "turn": 6, "ti'


def test_read_trial_reports_unreadable_trial_json(tmp_path):
    t = RunLog(make_config(tmp_path), now=NOW).trial(1, 9, 5)
    t.trial_json_path.write_text('{"v": 1, "tri')
    got = read_trial(t.path)
    assert got.trial is None and got.trial_error and "unreadable" in got.trial_error
