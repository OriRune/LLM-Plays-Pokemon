"""Random-ish play through ``Gen3Adapter.act`` with invariant checks (WP3.4).

Each episode loads a state, then sends ``acts`` press sequences picked by a seeded RNG from
what is on screen (directions and A in the field, cursor keys, A and B in menus and text,
START now and then). After every act it checks:

- no exception; ``executed`` is a prefix of the expanded request; a stop event is reported
  exactly when the sequence was cut short; ``frames`` equals the bridge's count;
- the game is settled: the mode reader says idle, or the last settle was ``quiet`` or ``cap``
  (each cap hit is collected with the state and presses that reached it);
- the feedback agrees with RAM: a walk claim moved the player, "Nothing changed" means map,
  tile, facing, mode detail and text are all unchanged.

It collects every ``unknown`` detail met at a settle point and every cap hit, and (with
``validate_quiet``) checks each new kind of quiet point: a press there takes effect, and
600 frames with no input change neither the control signature nor the mode reader's answer.

Run by hand (the full hunt):

    WP34_HUNT=1 .venv/bin/python -m pytest -q tests/test_actions.py -k hunt -s
"""
from __future__ import annotations

import random
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from harness.core.interfaces import Button, Press, Scenario
from harness.gen3.actions import _Signature, auto_stop
from harness.gen3.adapter import Gen3Adapter
from harness.gen3.mode import read_mode

ROOT = Path(__file__).resolve().parents[3]
STATES = ROOT / "states" / "firered"
HUNT_STATES = ("s1_bedroom", "s2_pallet_outdoors", "s3_lab_starter_chosen", "s4_lab_after_rival",
               "s5_viridian_pokedex", "fx_route1_overworld", "fx_yes_no", "fx_wild_battle_menu",
               "fx_rival_battle_menu", "fx_start_menu", "fx_party_menu", "fx_bag_menu", "fx_dialog_open")

_WALK = re.compile(r"^Moved (\d+) (?:of \d+ )?steps? (up|down|left|right)(?:, then blocked at \(\d+,\d+\))?\.$")
DIRS = (Button.UP, Button.DOWN, Button.LEFT, Button.RIGHT)
# Screens auto-advance may press A on: plain text in the field, in battle and on menu screens
# (a party or bag message), the level-up box and a new Pokédex entry's page.
AUTO_PLAIN = frozenset({"dialog", "battle_message", "battle_level_up", "pokedex", "party_menu",
                        "battle_party_menu", "bag", "battle_bag", "summary"})


@dataclass
class HuntReport:
    acts: int = 0
    presses: int = 0
    failures: list = field(default_factory=list)
    unknown: list = field(default_factory=list)       # (state, seed, act, detail, why)
    caps: list = field(default_factory=list)          # (state, seed, act, cap hit)
    quiet: Counter = field(default_factory=Counter)   # detail -> quiet settles
    quiet_checked: list = field(default_factory=list)  # (key, takes_effect, stable)
    stops: Counter = field(default_factory=Counter)
    rows: Counter = field(default_factory=Counter)
    auto: Counter = field(default_factory=Counter)    # auto-advance: how each act's paging ended
    auto_presses: int = 0
    seconds: float = 0.0


def choose(rng: random.Random, facts: dict) -> list[Press]:
    detail = facts["mode_detail"]
    n = rng.choice((1, 1, 2, 3, 4, 6, 12))
    if facts["mode"] == "overworld":
        pool = DIRS * 4 + (Button.A, Button.A, Button.B, Button.START)
    elif detail in ("dialog", "battle_message", "battle_level_up"):
        pool = (Button.A,) * 6 + (Button.B, Button.UP, Button.DOWN)
    else:
        pool = DIRS + (Button.A, Button.A, Button.B, Button.B, Button.SELECT)
    presses: list[Press] = []
    total = 0
    while total < n:
        button = rng.choice(pool)
        count = min(rng.choice((1, 1, 1, 2, 3)), n - total)
        presses.append(Press(button, count))
        total += count
    return presses


def _expand(presses):
    return tuple(b for p in presses for b in [p.button] * p.count)


def _quiet_check(adapter: Gen3Adapter, button: Button) -> tuple[bool, bool]:
    """From a quiet settle point: does a 12-frame ``button`` press change anything within 120
    frames, compared with no press; and do 600 frames with no input leave the control
    signature and the mode reading unchanged? Restores the state."""
    b, profile = adapter.bridge, adapter.profile
    sig = _Signature(b, profile)
    snap = b.state_bytes()
    try:
        m0 = read_mode(b, profile)
        s0 = sig.read(m0)
        stable = True
        for _ in range(600):
            b.step(1)
            m = read_mode(b, profile)
            if sig.read(m) != s0 or (m.mode, m.detail, m.idle) != (m0.mode, m0.detail, m0.idle):
                stable = False
                break
        b.load_state_bytes(snap)
        b.step(120)
        base = (sig.structure(), sig.read(read_mode(b, profile)), b.frame().tobytes())
        b.load_state_bytes(snap)
        b.set_keys([button])
        b.step(12)
        b.set_keys([])
        b.step(108)
        after = (sig.structure(), sig.read(read_mode(b, profile)), b.frame().tobytes())
        return after != base, stable
    finally:
        b.load_state_bytes(snap)


def hunt(adapter: Gen3Adapter, states=HUNT_STATES, seed: int = 0, episodes_per_state: int = 1,
         acts: int = 20, validate_quiet: bool = False, failures_cap: int = 50,
         auto_advance_text: bool = False) -> HuntReport:
    import time
    t0 = time.time()
    rep = HuntReport()
    checked_keys: set = set()
    b = adapter.bridge
    for state in states:
        for episode in range(episodes_per_state):
            rng = random.Random(f"{seed}:{state}:{episode}")
            adapter.start(Scenario(state, state, STATES / f"{state}.state", None, 1), rng.randrange(0, 60))
            history = []
            for i in range(acts):
                facts = adapter.observe().facts
                presses = choose(rng, facts)
                history.append(" ".join(f"{p.button.value}x{p.count}" for p in presses))
                where = f"{state} seed={seed} ep={episode} act={i} presses={history[-1]!r}"
                before_frames = b.frame_count()
                try:
                    r = adapter.act(presses, auto_advance_text=auto_advance_text)
                except Exception as error:  # noqa: BLE001 - the hunt reports, not raises
                    rep.failures.append(f"{where}: exception {error!r}")
                    break
                d = adapter.last_details
                rep.acts += 1
                rep.presses += len(r.executed)
                rep.stops[r.stop_event] += 1
                rep.rows.update(d["rows"])
                asked = _expand(presses)
                if r.executed != asked[:len(r.executed)] or not r.executed and asked:
                    rep.failures.append(f"{where}: executed {r.executed} not a prefix of {asked}")
                if (r.stop_event is not None) != (len(r.executed) < len(asked)):
                    rep.failures.append(f"{where}: stop {r.stop_event} with {len(r.executed)}/{len(asked)} sent")
                if r.frames != b.frame_count() - before_frames:
                    rep.failures.append(f"{where}: frames {r.frames} != {b.frame_count() - before_frames}")
                if r.settle_capped != bool(d["cap_hits"]):
                    rep.failures.append(f"{where}: settle_capped {r.settle_capped} but cap hits {d['cap_hits']}")
                after = adapter.observe().facts
                m = read_mode(b, adapter.profile)
                how = d["settles"][-1][0]
                if not m.idle and how not in ("quiet", "cap"):
                    rep.failures.append(f"{where}: not settled at the end ({m.detail}, {how})")
                if how == "cap":
                    rep.caps.append((state, seed, episode, i, history[:], d["cap_hits"]))
                if auto_advance_text:
                    aa = d["auto_advance"]
                    rep.auto[aa["ended"]] += 1
                    rep.auto_presses += aa["presses"]
                    if any(on not in AUTO_PLAIN for on in aa["on"]):
                        rep.failures.append(f"{where}: auto-advance pressed A on {aa['on']}")
                    if aa["ended"] != "limit" and auto_stop(m, how, not after["retry_unresolved"]) is None:
                        rep.failures.append(f"{where}: auto-advance ended ({aa['ended']}) on plain text {m.detail}")
                    if (aa["ended"] == "free") != (m.mode == "overworld"):
                        rep.failures.append(f"{where}: auto-advance ended {aa['ended']} in mode {m.mode}")
                if how == "quiet":
                    rep.quiet[after["mode_detail"]] += 1
                    key = (after["mode_detail"], adapter.executor._sig.structure())
                    if validate_quiet and key not in checked_keys:
                        checked_keys.add(key)
                        effect, stable = _quiet_check(adapter, rng.choice((Button.DOWN, Button.A, Button.B)))
                        rep.quiet_checked.append((after["mode_detail"], state, i, history[:], effect, stable))
                if after["mode_detail"] == "unknown" or m.detail == "unknown":
                    rep.unknown.append((state, seed, episode, i, history[:], m.debug.get("why"),
                                        m.debug.get("callback2"), tuple(m.debug.get("tasks", ()))))
                fb = r.feedback
                if fb.startswith("Nothing changed"):
                    keys = ("map", "x", "y", "facing", "mode_detail", "mode_text")
                    if any(facts[k] != after[k] for k in keys):
                        rep.failures.append(f"{where}: said nothing changed but "
                                            + ", ".join(f"{k} {facts[k]!r}->{after[k]!r}" for k in keys if facts[k] != after[k]))
                walk = _WALK.match(fb)
                if walk:
                    n, direction = int(walk.group(1)), walk.group(2)
                    dx, dy = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}[direction]
                    moved = (after["x"] - facts["x"], after["y"] - facts["y"])
                    if after["map"] != facts["map"] or moved != (n * dx, n * dy):
                        rep.failures.append(f"{where}: said {fb!r} but moved {moved}")
                if len(rep.failures) >= failures_cap:
                    rep.seconds = time.time() - t0
                    return rep
    rep.seconds = time.time() - t0
    return rep
