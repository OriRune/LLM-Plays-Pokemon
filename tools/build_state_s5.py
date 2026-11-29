"""Build the official S5 start state, states/firered/s5_viridian_pokedex.state.

    .venv/bin/python tools/build_state_s5.py
        Write the state into states/firered/ and add (or replace) its entry in
        manifest.json and README.md there. Run it after tools/build_states.py.
    .venv/bin/python tools/build_state_s5.py --out DIR
        The same into DIR (registering only if DIR already has a manifest.json);
        prints the entry, so two runs can be compared.
    .venv/bin/python tools/build_state_s5.py --rebuild-chain
        Replay the whole candidate chain even though the candidate state exists.

S5 ("First badge") starts in Viridian City with the Pokedex. The candidate,
tests/fixtures/reader/viridian_pokedex.state, was reached by fighting wild battles
on the way and has a damaged Charmander, which would be an unfair start. This script
loads the candidate (or, if it is missing or --rebuild-chain is given, replays the
stages of tests/fixtures/reader/build_reader_states.py that make it, from the states
in states/firered/), walks into the Viridian City Pokemon Center, lets the nurse heal
the party, walks out and one tile down the street, and saves there.

Navigation and the heal are the helpers of build_reader_states.py and build_states.py,
imported and not copied. Everything is deterministic: two runs give identical game
memory and frames.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
READER_FIXTURES = ROOT / "tests" / "fixtures" / "reader"
for path in (ROOT, ROOT / "tools", READER_FIXTURES):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import build_reader_states as brs  # noqa: E402  (navigation, talk, a_through, the candidate stages)
import build_states as bs  # noqa: E402  (Game, digests, manifest and README formats)
from harness.core.interfaces import Button as K  # noqa: E402

NAME = "s5_viridian_pokedex"
SHOWS = ("S5 start: Viridian City, standing free a step outside the Pokemon Center door, facing "
         "down, with the Pokedex; Charmander Lv8 healed to full by the nurse; bag Potion x1 and "
         "Poke Ball x5")
CANDIDATE = READER_FIXTURES / "viridian_pokedex.state"
CHAIN = brs.STAGES[:brs.STAGES.index(brs.stage_viridian_pokedex) + 1]  # r1_potion .. viridian_pokedex

VIRIDIAN = (3, 1)
POKECENTER = (5, 4)
CENTER_DOOR_OUTSIDE = (26, 27)  # the tile the player enters the Center from and leaves it onto
CENTER_COUNTER = (7, 4)  # the nurse is across the counter, to the north
CENTER_MAT = (7, 8)  # the doormat inside; pressing down on it leaves
FINAL = (26, 28)  # one tile south of the tile the player leaves the Center onto; the ledge row is a tile further


def load_candidate(bridge, out: Path, rebuild: bool):
    """Put the bridge on the candidate state: the fixture file, or a replay of the chain."""
    if CANDIDATE.exists() and not rebuild:
        bridge.load_state(CANDIDATE)
        return
    with tempfile.TemporaryDirectory() as scratch:  # the stages save their states; keep those out of the fixtures
        game = bs.Game(bridge, Path(scratch))
        for stage in CHAIN:
            game.stage = stage.__name__.removeprefix("stage_")
            print(f"stage {game.stage}", flush=True)
            stage(game)


def stage_heal_and_step_out(g: bs.Game):
    """Candidate -> the Pokemon Center -> healed -> one tile outside."""
    g.stage = "s5_heal"
    g.expect(*VIRIDIAN, (23, 39), party=1)
    level, hp, max_hp = g.party()[0]
    g.check(hp < max_hp, "the candidate is expected to be damaged")
    brs.go(g, CENTER_DOOR_OUTSIDE)
    brs.leave(g, K.UP, *POKECENTER)
    brs.go(g, CENTER_COUNTER)
    g.press(K.UP)  # face the nurse across the counter
    g.wait(g.free, 60, "turn to the nurse")
    g.press(K.A)
    brs.a_through(g)  # "Welcome... heal your POKEMON?" YES by default, the jingle, "We hope to see you again!"
    g.check(all(hp == max_hp for _, hp, max_hp in g.party()), f"not healed: {g.party()}")
    brs.go(g, CENTER_MAT)
    brs.leave(g, K.DOWN, *VIRIDIAN)
    g.expect(*VIRIDIAN, CENTER_DOOR_OUTSIDE)
    g.wait(lambda: not g.has_task(bs.TASK_MAP_NAME_POPUP), 300, "the map name popup to go")
    brs.go(g, FINAL)  # a plain walk down the street: one step south, facing down
    g.wait(g.free, 120, "control outside the Center")
    g.expect(*VIRIDIAN, FINAL, party=1)
    g.save(NAME, SHOWS)


def entry_for(game: bs.Game, bridge, out: Path) -> dict:
    """The manifest entry, with the after-load digest taken the way build_states.py does."""
    saved = game.saved
    bs.after_digests(saved, out)
    s = saved[-1]
    return {"map": [s.pos[2], s.pos[3]], "pos": [s.pos[0], s.pos[1]], "party": [list(p) for p in s.party],
            "shows": s.shows, "frame_sha256": s.frame_sha256, "ram_sha256": s.ram_sha256,
            "after_sha256": s.after_sha256, "builder": "tools/build_state_s5.py"}


def register(out: Path, entry: dict):
    """Add or replace the S5 entry in out/manifest.json and out/README.md."""
    manifest_path, readme_path = out / "manifest.json", out / "README.md"
    manifest = json.loads(manifest_path.read_text())
    manifest["states"][NAME] = entry
    manifest_path.write_text(json.dumps(manifest, indent=1) + "\n")
    row = bs.readme_row(NAME, entry)
    lines = [l for l in readme_path.read_text().splitlines(keepends=True) if not l.startswith(f"| `{NAME}`")]
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    readme_path.write_text("".join(lines) + row)


def run(out: Path, rebuild_chain: bool = False) -> dict:
    from harness.emu.bridge import MgbaBridge
    out.mkdir(parents=True, exist_ok=True)
    bridge = MgbaBridge(bs.ROM)
    load_candidate(bridge, out, rebuild_chain)
    game = bs.Game(bridge, out)
    stage_heal_and_step_out(game)
    entry = entry_for(game, bridge, out)
    if (out / "manifest.json").exists():
        register(out, entry)
    return entry


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=bs.OUT, help="output folder (default states/firered)")
    parser.add_argument("--rebuild-chain", action="store_true", help="replay the candidate chain")
    args = parser.parse_args(argv)
    try:
        entry = run(args.out, args.rebuild_chain)
    except bs.StageError as error:
        raise SystemExit(f"FAILED {error}")
    print(json.dumps({NAME: entry}, indent=1))


if __name__ == "__main__":
    main()
