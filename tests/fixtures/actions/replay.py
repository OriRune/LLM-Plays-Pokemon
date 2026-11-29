"""Scripted play through ``Gen3Adapter`` that prints a JSON record of every turn (WP3.4).

    .venv/bin/python tests/fixtures/actions/replay.py <script> <idle_frames>

Scripts are fixed lists of press sequences, or small loops whose choices depend only on
what the game shows, so the same game gives the same presses. The record holds, per act,
everything the runner's replay compares: executed presses, stop event, feedback, frames,
seen text, settle_capped, the facts dict, a digest of the frame and the milestones. Tests
run it in two fresh processes and compare.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.core.interfaces import Button, Press, Scenario  # noqa: E402
from harness.gen3.adapter import Gen3Adapter  # noqa: E402

STATES = ROOT / "states" / "firered"
GRASS = "UP2 DOWN2 UP2 DOWN2 UP2 DOWN2"


def parse(spec: str) -> list[Press]:
    out = []
    for token in spec.split():
        name = token.rstrip("0123456789")
        count = token[len(name):]
        out.append(Press(Button(name), int(count) if count else 1))
    return out


def record(adapter: Gen3Adapter, spec: str, result) -> dict:
    obs = adapter.observe()
    return {
        "spec": spec,
        "executed": [b.value for b in result.executed],
        "stop": result.stop_event,
        "feedback": result.feedback,
        "frames": result.frames,
        "capped": result.settle_capped,
        "seen": list(result.seen_text),
        "mode": obs.mode,
        "facts": hashlib.sha256(json.dumps(obs.facts, sort_keys=True).encode()).hexdigest(),
        "frame": hashlib.sha256(obs.screenshot.tobytes()).hexdigest(),
        "milestones": adapter.milestones(),
        "fingerprint": adapter.fingerprint(),
        "detail": obs.facts["mode_detail"],
        "battle": obs.facts["battle"]["battlers"][1]["species"] if obs.facts["battle"] else None,
    }


def wild(adapter: Gen3Adapter) -> list[dict]:
    """Route 1: walk in the grass until a battle, fight it with A, A, then walk again."""
    out = []

    def act(spec):
        r = adapter.act(parse(spec))
        out.append(record(adapter, spec, r))
        return out[-1]

    for _ in range(15):
        if act(GRASS)["mode"] == "battle":
            break
    for _ in range(15):
        if out[-1]["mode"] != "battle":
            break
        act("A A")
    act("UP2 DOWN2")
    return out


def s1(adapter: Gen3Adapter) -> list[dict]:
    """The bedroom to Pallet Town, walking into furniture on purpose."""
    out = []
    for spec in ("UP3", "RIGHT4 UP4", "LEFT", "DOWN3 LEFT3", "LEFT5", "DOWN4", "A", "LEFT4 DOWN", "DOWN"):
        out.append(record(adapter, spec, adapter.act(parse(spec))))
    return out


def s2_auto(adapter: Gen3Adapter) -> list[dict]:
    """With auto-advancing text (WP7.1): the town sign, Oak's walk-up and the lab scene, the
    Charmander ball, YES, then a wild-free S3 start: one record per act, plus the details."""
    out = []
    for spec in ("RIGHT3 DOWN2 LEFT", "UP2 RIGHT UP6 RIGHT2 UP", "DOWN RIGHT4 UP", "A", "A", "B"):
        result = adapter.act(parse(spec), auto_advance_text=True)
        out.append(record(adapter, spec, result))
        out[-1]["auto"] = adapter.last_details["auto_advance"]
    return out


SCRIPTS = {"wild": ("fx_route1_overworld", wild), "s1": ("s1_bedroom", s1), "s2_auto": ("s2_pallet_outdoors", s2_auto)}


def run(bridge, script: str, idle: int) -> list[dict]:
    state, play = SCRIPTS[script]
    adapter = Gen3Adapter(bridge)
    adapter.start(Scenario(state, state, STATES / f"{state}.state", None, 1), idle)
    out = play(adapter)
    out.append({"state": hashlib.sha256(bridge.state_bytes()).hexdigest()})
    return out


def main(argv: list[str]) -> None:
    import os
    from harness.emu.bridge import MgbaBridge
    bridge = MgbaBridge(os.environ.get("POKEMON_ROM") or ROOT / "Pokemon Fire Red.gba")
    print(json.dumps(run(bridge, argv[0], int(argv[1]))))


if __name__ == "__main__":
    main(sys.argv[1:])
